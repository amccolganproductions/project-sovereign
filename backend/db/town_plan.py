"""TOWN LAYOUT v2 -- settlements that grew for a reason (town-layout epic, phase B1, 2026-11-13).

Plan: logs/townlay/PLAN_B.md (the "AFTER ARGON revB" section overrides the text above it).

PURE GEOMETRY. numpy, scipy (ndimage + sparse.csgraph) and shapely; no Kuzu, no file IO, no
global random state. Everything is drawn from `random.Random` instances seeded with
`zlib.crc32` of the settlement id and a stage name, so a change to one stage does not ripple
the draws of another, and the same inputs give the identical layout.

    layout = generate_town_layout(settlement_id, kind, setting, roster)
    layout, hf = generate_town_layout(settlement_id, kind, setting, roster, heightfield=True)

THE SITE -> REASON -> SKELETON -> PLOTS -> LANDMARKS -> EDGE pipeline:
  1. SITE: entries at the real road bearings, the river course from its rim crossings, flow and
     width, the coast from its bearing/kind, macro relief from the relief scalars, woods by
     octant, mountains by bearing.
  2. REASON: an archetype chosen by rules from the site (seeded tie-break only among those that
     fit): see ARCHETYPES.
  3. SKELETON: a nucleus by archetype; the through route routed by least cost over slope on a
     coarse grid (4-6 m cells, <= ~300 x 300) so streets bend with the land; a market place
     (town/city) or green (village) beside it with a street round it; back lanes at plot depth
     (towns), a wall, intramural ring lane and a middle ring (cities), a grid (planted towns), a
     quay street (ports), a castle approach (castle-gate towns); then every other entry routed to
     that skeleton (multi-source least cost), so far-bank roads gather to the one crossing and
     city roads gather to the gates.
  4. PLOTS: frontage cut analytically into strips at right angles to the street, founded in
     order of network distance from the nucleus: burgage rows in the core (house at the street
     line touching its neighbours), wider detached plots further out, tofts and crofts at the
     edge and in villages. Plots beyond the present need are SPARE.
  5. LANDMARKS from the charter roster (settlement_charter stays the one source of WHICH
     structures a place has): halls on the market, church/precinct off it, inns/stables/smith at
     the entries, mill and tannery downstream on the bank, docks on the quay, barracks at a gate,
     monastery/hospital on the fringe, woodcutters toward the woods, masons toward the mountains.
  6. EDGE: walls and gates (cities always; towns from the site), woods by octant, open fields.

COORDINATES (identical to layout v1). x and z run 0..size metres; the centre is (size/2,
size/2); `size == round(2 * map_radius / 0.015)` (1 layout unit = 0.015 world units, ~1 m).
COMPASS: bearing 0 = map north = world -y = layout -z, 90 = east = +x, clockwise: a bearing b is
the unit vector (sin b, -cos b) -- the SAME mapping as town_arrival._compass_unit.
BUILDING ANGLE (degrees, as v1 and the client's stamping.ts read it): the footprint's width `w`
runs along (cos a, -sin a) and its length `l` along (sin a, cos a).

THE HEIGHTFIELD (heightfield=True): float32 [size, size], rows = z, cols = x, in the SAME units
as Tier3MapGenerator's `hmap` -- poi_generator exports `hmap * 30.0`, so a value v here is v * 30
metres there. Water surfaces: the sea at 0; a river at `water.river.level` metres (per vertex in
`levels`); river beds and the sea floor lie below them.

SETTING v2 (B2): settlement_setting v 2 now supplies what B1 had to invent -- river `width_m`,
`bearing_deg` for a river that is not through, crossings with `main`/`along` (upstream ->
downstream), roads with `to_type`/`is_seat_fort` (and an `inside` record for a road ending
within the map), `seat`. Each is read when present; the inventions below remain ONLY as the
fallback for a v 1 record (the bench, the synthetic probe settings, and any v 1 caller).

UNITS INVENTED HERE because a v 1 `setting` lacks them:
  * river width: metres = 7 + 12 * (world width - 0.6), clamped 6..60 (world 1.5 -> 18 m,
    2.0 -> 24 m, 2.85 -> 34 m). RIVER_W_M. (The stored width is the atlas's drawn ribbon,
    0.6..3.0 world units = 40..200 m: used raw every river would be a lake.)
  * a river with `through` false has no bearing: it is laid parallel to its flow at `dist` on a
    seeded side (and only when it would show inside the square at all).
  * relief: plan grade = min(0.11, slope * 0.35); hill amplitude 1.5 + relief8 * 4.5 m (FLAT
    ground only since round C: hill ground gets one landform - see choose_landform).

ROUND C (logs/townlay/PLAN_C.md, its AFTER ARGON revC section): the land decides. A landform
(flat | slope | spur | valley | incised_loop) and a SCARP mask; streets routed with a two-slope
grade cost and contour back lanes; every footprint measured (max_grade, h_span on the slot,
checked by validate_layout with the scarp patches); walls an ENCLOSURE (poly) and CURTAINS (lines)
shaped by their cause (walls.form grid | organic | round | water | crest | neck); river loops for
towns and cities (incised on hill ground, a neck wall, crossings[].level).
FIX ROUND C (logs/townlay/FIXES_C.md + NOTES_USER_2.md): contract ADDITIONS only - `landform` may
be 'hill' (round B's lumpy natural hill, dealt by seed beside the crest-with-cliff); `greens[]` kind
'market' (the market place, whether or not the charter has a Market building); `walls.lines`
(= `walls.line`); `crossings[].levels` (deck height at each end). New invariants in
validate_layout: the spare row plots growth needs (max(3, ceil(n * SPARE_FRAC))), no spare plot
founded before a built one, every slot carries max_grade / h_span, a landmark's height span
(LANDMARK_SPAN_GRADE), a town or city has its market place, a wall's enclosure holds the market
place and the siege stores (SIEGE_STORES), crossings through a curtain have a gate, the gorge
bridge allowance only on an incised loop.
  * the seat castle's direction is unknown (`to_type`/`is_seat_fort` are not in setting v1): a
    road flagged `is_seat_fort` wins; else uphill; else the widest gap between roads.
"""
from __future__ import annotations

import bisect
import heapq
import math
import random
import zlib

import numpy as np
import shapely
from scipy import ndimage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from shapely import affinity
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box
from shapely.ops import substring, unary_union

try:
    from db.test_tier3_voronoi import BUILDING_CATALOG
except ImportError:  # script mode from backend/db
    from test_tier3_voronoi import BUILDING_CATALOG

LAYOUT_VERSION = 2
WORLD_PER_M = 0.015
HEIGHT_SCALE = 30.0
DOOR_REACH = 16.0

# Road corridor half-widths (metres) the plan keeps clear; the client paints narrower ribbons.
ROAD_HW = {"kings_road": 6.0, "arterial": 5.0, "street": 3.6, "lane": 2.6, "track": 2.0,
           "bridge": 3.5, "ford": 3.0, "ferry": 2.0}
ROAD_RANK = {"track": 0, "lane": 1, "street": 2, "arterial": 3, "kings_road": 4}
CROSSING_TYPES = ("bridge", "ford", "ferry")
ROAD_TYPES = ("kings_road", "arterial", "street", "lane", "track") + CROSSING_TYPES
CLASS_RANK = {"kings": 3, "border": 2, "pass": 1, "local": 0}

ARCHETYPES = {
    "Village": ("street_village", "green_village", "ford_village", "ferry_village",
                "strand_village", "hillside_village", "valley_string"),
    "Town": ("market_street", "crossroads_market", "bridge_town", "castle_gate",
             "hillside_town", "valley_string", "port_town", "planted_grid", "river_loop",
             "crag_town"),
    "City": ("cathedral_city", "river_city", "port_city", "hill_city", "loop_city"),
}
LOOP_SHARE = 0.4   # a river loop's weight against the sum of a river town's other fits (~1 in 3.5)

# What each roster subcategory is FOR on the plan. Anything not here is a row building.
ROLE = {
    "Market": "market",
    "Town Hall": "civic", "City Hall": "civic", "Guildhall": "civic", "Bank": "civic",
    "Prison": "civic", "County Gaol": "civic", "Great Tavern": "civic", "Wellhouse": "civic",
    "Church": "church", "Cathedral": "cathedral", "Chapel": "chapel", "Shrine": "church",
    "Inn": "entry", "Stables": "entry", "Blacksmith": "entry", "Post House": "entry",
    "Watermill": "mill", "Tanner": "downstream", "Brewery": "downstream",
    "Docks": "quay", "Fish Market": "quay", "Customs House": "quay", "Port Authority": "quay",
    "Boathouse": "quay", "Fishing Pier": "quay", "Dockyard": "quay", "Fisherman's Hut": "quay",
    "Lighthouse": "quay", "Salt Pan": "quay", "Ferry House": "ferry",
    "Barracks": "gate", "Gatehouse": "gate", "Watchtower": "gate", "Armory": "gate",
    "Monastery": "fringe", "Poorhouse": "fringe", "Infirmary": "fringe", "Apiary": "fringe",
    "Windmill": "windmill", "Woodcutter's Cabin": "woods", "Charcoal Kiln": "woods",
    "Hunter's Cabin": "woods", "Stonecutter": "quarry", "Masonry": "quarry",
    "Shepherd's Hut": "upland", "Granary": "middle", "Storehouse": "middle", "Academy": "middle",
    "Bathhouse": "middle",
}
ROW_HOUSES = ("Small House", "Big House", "Large Farm House")
FRINGE_ROLES = ("fringe", "windmill", "woods", "quarry", "upland")
DISTRICT = {
    "Temple": ("Church", "Cathedral", "Chapel", "Shrine", "Monastery", "Infirmary", "Poorhouse",
               "Scribe", "Academy", "Alchemist"),
    "Port": ("Docks", "Fish Market", "Customs House", "Port Authority", "Boathouse",
             "Fishing Pier", "Dockyard", "Fisherman's Hut", "Lighthouse", "Salt Pan",
             "Ferry House"),
    "Industrial": ("Blacksmith", "Tanner", "Watermill", "Windmill", "Brewery", "Cooper",
                   "Carpenter", "Stonecutter", "Masonry", "Charcoal Kiln", "Woodcutter's Cabin",
                   "Hunter's Cabin", "Barracks", "Armory", "Prison", "County Gaol", "Storehouse",
                   "Granary", "Stables", "Gatehouse", "Watchtower", "Glassblower", "Potter",
                   "Fletcher", "Weaver", "Shepherd's Hut", "Apiary"),
}
DEFAULT_FOOTPRINT = (8, 12, 10, 16, "rect")
RIVER_W_M = (7.0, 12.0, 0.6)   # metres = a + b * (world width - c)
RIVER_VALLEY_W_MAX = 36.0      # (R8) a river-rule river carves its valley as a river this wide would (the old widest)

# ROUND C (logs/townlay/PLAN_C.md, "AFTER ARGON revC" overrides): the land decides.
LANDFORMS = ("flat", "hill", "slope", "spur", "valley", "incised_loop")   # 'hill': fix round C
SCARP_GRADE = 0.45        # land grade beyond which ground is a scarp (bare rock, never built on;
                          # a hillside riser under it is steep grass: unbuilt, but walkable)
SCARP_MIN_AREA = 600.0    # m2: a steep patch smaller than this is a bank or a bump, not a scarp
SCARP_COST = 60.0         # routing node cost on a scarp (heavy, never impassable: every entry joins)
SCARP_ENTRY_CLEAR = 20.0  # m round each entry point where the scarp costs nothing (its road must start)
SCARP_STEEP_COST = 1.0e6  # F3-D (the user on Marshton City, 11-15: "is the road off a cliff-face?"): a route
                          # step on the scarp climbing more than a cart's grade (ROAD_CART_GRADE) costs this -
                          # in effect never taken; a road crosses a cliff only at a cart's grade, or (where
                          # there is truly no way round) pays it and leaves a note
CLIFF_WIN = 10.0          # m: (F3-D) a laid road's grade on the scarp is measured over this ...
CLIFF_GRADE_SLACK = 0.01  # ... and may exceed ROAD_CART_GRADE by this (the probe allows a little more)
ROUTE_GRADE_KNEE = 0.12   # routing edge cost: the gentle quadratic up to here ...
ROUTE_STEEP_K = 2500.0    # ... and this much more per (grade - knee)^2 beyond it
PULL_MAX_GRADE = 0.12     # the string-pull may not straighten a chord steeper than this (or the path)
CONTOUR_GRADE = 0.05      # macro grade at the nucleus from which back lanes follow the contour
HOUSE_MAX_GRADE = 0.16    # a building's footprint grade limit (any building)
HOUSE_MAX_SPAN = 2.5      # m: a row house's footprint height span limit
LANDMARK_MAX_GRADE = 0.10  # a landmark's preferred footprint grade (relaxed to HOUSE_MAX_GRADE last)
YARD_MAX_GRADE = 0.30     # a plot's yard may run up to this
SPARE_FRAC = {"Village": 0.3, "Town": 0.26, "City": 0.3}   # spare row plots per roster house
ROUND_WALL_SHARE = 0.12    # the rare regular (round, symmetric) wall on flat open ground (0.2 before;
                           # the user 11-14: symmetric cities "rare", grown lopsided ones the norm)
REGULAR_WALL_SHARE = 0.08  # ... and the share of organic walls on flat ground left centred and regular
# PLAN_CT2 T12 (the user, castle_town3 11-18), a rule-2 castle town's wall only (_t12; old worlds keep theirs):
T12_TOWER_SPAN_M = 65.0    # m: a town wall's towers about this far apart along it (real town walls: every 50-90 m)
T12_TOWER_SPAN_MAX = 90.0  # m: ... never further, between two anchors (towers, gates, a line's ends)
T12_TOWER_MIN_M = 25.0     # m: never two towers nearer (ct05/ct11: "very close together towers"); a gate is its own pair
T12_END_JUNCTION_M = 8.0   # m: ... except a wall's END tower, dropped only this near a junction tower
T12_TOWER_GATE_M = 20.0   # m: ... nor a tower this near a gatehouse
T12_WALK_M = {"wall": 4.0, "ditch": 2.5}   # m: the wall-walk (a palisade's fighting step) over the line's ground
T12_OVERLOOK_BAND_M = 25.0  # m: (ct02) no ground this near outside the line above the walk - T12_OVERLOOK_SLACK_M
T12_OVERLOOK_SLACK_M = 1.0
T12_CREST_OUT_M = 40.0     # m: the line moves at most this far out (up to the crest) ...
T12_CREST_IN_M = 20.0      # m: ... or this far in, to stand where the ground falls away outside it
T12_WALL_HUG = 0.85        # (ct04: "a lot of empty space inside the walls") the reach the wall is drawn round, x
T12_INSIDE_SHARE = 0.9     # ... and the share of the row houses built inside it (0.66 a town, 0.74 a city)
# PLAN_CT2 T14 (the user on ct04: "a lot of empty space inside the walls"), a rule-2 walled town only (_t12):
T14_BURGAGE_D = 80.0       # m: a burgage inside the wall runs back this far at most - to the back lane, the pomerium
T14_BURGAGE_STEP = 3.0     # m: ... or a neighbour's yard (its depth tried down from the most in these steps)
T14_POMERIUM_M = 5.0       # m: the wall's inner lane (the pomerium) no plot takes (obstacles' wall buffer, as before)
T14_ALONGSIDE_M = 12.0     # m: a burgage's yard runs back no further than where a street runs alongside it this near
T14_CROSS_EVERY = 85.0     # m: a cross lane from a back lane to the street it backs about this often inside the wall
T14_CROSS_MIN = 55.0       # m: ... never nearer than this to another way joining the two
T14_GLACIS_M = 35.0        # m: the clear ground (glacis, the castle's green) kept below its grounds inside the wall
T14_OUTER_MIN_M2 = 4000.0  # m2: walled ground beyond the streets' reach worth lanes of its own ...
T14_OUTER_TIERS = 4        # ... laid in at most this many tiers, a block's depth apart
# PLAN_CT2 T13 (the user on ct02: "attackers can just lower themselves in") a rule-2 walled town's APART castle on
# higher ground beside it joins the circuit (Conwy): the wall climbs the slope to its curtain (stand on_wall, CT-6)
T13_CLIMB_REACH_M = 120.0  # m: the castle's ward at most this far off the town wall's line ...
T13_CLIMB_RISE_M = 3.0     # m: ... and its ground on average this much above the line's ground nearest it
CASTLE_TERRACE_APRON = 18.0  # m: a real castle's gate mouth: the least run its way is smoothed over (T1: no terrace now;
                             # castle_envelope.TERRACE_APRON_M is the castle scene's own, 8 m)
CASTLE_WALL_GAP = 19.0     # m: a joined castle's arc of the town wall runs this far off its grounds;
                           # the curtain opens at the same line (P4a fix F7: 16 m sat inside the 18 m
                           # opening, so a curtain ending between the two left a hole or a loop)
CASTLE_TURN_CAP = 120.0    # deg: the most a castle turns off its true bearing, even as a last resort
CASTLE_FIT_TURN_DEG = 30.0  # deg: (PLAN_FIT D3) a fitted castle's gate is sought facing its town within this
CITADEL_FIT_WRAP_M = 12.0  # m: (PLAN_FIT D3) a fitted citadel's enclosure wraps its reserve by this (the square's 27)
CASTLE_SNAP_MAX = 60.0     # m: (PLAN_FIT D3) a town curtain's longest straight leg onto a castle tower (F7's cap)
CT_WALL_OPEN_M = 3.0       # m: (PLAN_CT D7) a rule-2 on_wall castle: the town's curtain stops this far off its ring
CT_JOIN_TOWER_M = 12.0     # m: ... and is taken onto the castle's ring tower this near along the ring, else one stands
CT_LOT_GAP_M = 3.0         # m: ... a town curtain that would cross the castle's lot bends round its hull this far off
CT_APART_GAP_M = 8.0      # m: an APART castle: the town's own enclosure stays this far off its reserve
CASTLE_RAMP_GRADE = 0.08   # the grade the gate mouth is smoothed to where the natural ground is steeper (T1)
CASTLE_RAMP_HW = 7.0       # m: the ramp corridor's half-width
CASTLE_GREEN_M = 15.0      # m: (PLAN_CT D8, user Q2) a rule-2 castle's green: no house plot this near its stone
CASTLE_STEM_STRAIGHT_M = 12.0  # m: (D8) the gate street's last run, straight on the gate's axis, past the reserve
CASTLE_HIGH_WAY = 60.0     # m: (fix round 3) a castle takes the high ground: the natural ground on its
CASTLE_HIGH_RISE = 4.0     # m: gate's way this far toward the town rises at most this above its terrace
CASTLE_RAMP_MAX = 90.0     # m: the longest run the gate mouth is smoothed over (fix round 2, G1; T1:
                           # beyond it the ground is the natural hillside, the street climbs it)
CASTLE_RAMP_FEATHER = 40.0 # m: the most the eased way blends into the ground beside it
CASTLE_WATER_ODDS = 0.75   # (PLAN_CT D2, CT-Tw) a rule-2 seat on FLAT ground seeds a water defence this often
CASTLE_WATER_BAND = 60.0   # deg: ... in the castle's band, the forge's bearing from C +- this
# (PLAN_CT D2, CT-T) a rule-2 seat off flat ground seeds a defensible LAND feature this often, by the county's relief
CASTLE_FEATURE_ODDS = {"mountains": 0.85, "hills": 0.65, "rolling": 0.35}
CASTLE_FEATURE_MAX_M = 40.0  # m: its height at most (8 m on rolling ground); never a mountain the county map lacks
GATE_PASS_DEPTH = 10.0     # m: (castle-ditch G1) the gate passage read for the gate's level: this deep inside the face
CREST_OPEN_BAND = 22.0     # m: a crest wall stands open this near its cliff (the steep band above it)
CREST_BROW_BAND = 44.0     # m: steep unbuildable brow directly upslope of a scarp opened with it (F3-B1)
CREST_MIN_CURTAIN = 45.0   # m: minimum cliff / curtain stretch on a crest wall; shorter ones merge (F3-B1)
QUAY_OFFSET = 26.0      # m: the quay street off the shore (16 before fix round C: no room for the
                           # docks between the street and the water, N6)
# A pier's JETTY and a boathouse's SLIP (the user, 11-15, Morhall: "How is the pier also not going into the water??
# Boathouse also needs water access."): layout features from the building's water side out over the water; lengths
# tried longest first; the far end must lie this far inside the water (so a jetty never reaches the other bank)
JETTY_LENS = (20.0, 16.0, 12.0, 8.0)
JETTY_W = 2.6
SLIP_LENS = (8.0, 6.0, 4.0)
SLIP_W = 4.5
WATERSIDE_END_IN = 1.5     # m the far end lies inside the water
WATERSIDE_LAND = 1.0       # m the deck starts on the bank
BOAT_FIRST = ("Fishing Pier", "Boathouse", "Docks", "Dockyard")   # seated first among quay trades
DECK_TRIES = ((0.0, 0.0), (0.8, 0.0), (-0.8, 0.0), (0.0, 25.0), (0.0, -25.0), (0.8, 25.0), (-0.8, -25.0),
              (0.0, 45.0), (0.0, -45.0))   # (shift along the side as a share of half its width, turn deg)
DECK_MAX_GAP = 40.0        # m from the building to the water at most (a strand beach crossed by the jetty)
# a boat trade where no street runs along the water stands on the bank anyway (_place_shore): bank points every
# SHORE_STEP m, the best SHORE_TRIES by lane length and nearness to the heart, its lane to the street at most
SHORE_STEP = 4.0
SHORE_TRIES = 120
SHORE_LANE_MAX = 40.0
SHORE_ROUTE_MAX = 240.0  # m: (F3-E) where no such lane reaches the water, a lane DOWN to it (straight at a cart's
SHORE_ROUTE_TRIES = 8    # ... grade or a serpentine) up to this long, tried at this many bank sites at most, to
SHORE_ROUTE_SPACING = 25.0   # ... the three nearest street points; sites and street points this far apart
QUAY_MAX_BANK_H = 4.0   # m: maximum bank top height above water for a reachable quay (F3-B2)
SIEGE_STORES = ("Storehouse", "Granary", "Armory", "Bank")   # inside a walled place (fix round C, N12)
# P4b (R10): an unwalled-at-birth Town's DORMANT wall line, drawn round the finished town (walls.built False)
DORMANT_WALLS = True       # (a probe hook: False leaves an unwalled town with no walls record, as before P4b)
DORMANT_WALL_GAP = 12.0    # m: the line stands at least this far outside the buildings and plots of the town's core
DORMANT_WALL_JOIN = 22.0   # m: built pieces nearer than twice this are one town for the line (farther: suburbs)
DORMANT_WALL_PAD = 5.0     # m: a building or plot the line would cross is taken in by this much
DORMANT_CASTLE_PAD = 14.0  # m: the line's arc round a joined castle's (or a citadel's) grounds
# P4b (D4): spare plots kept for the TOWN works the place could host (work_key; work_sites reads them)
WORK_SLOTS = True          # (a probe hook)
WORK_WATER_M = 25.0        # m: a watermill's plot within this of the river, a docks' of the quay
WORK_SLOT_ORDER = (("mill", "Watermill"), ("ind:mill", None), ("harbour", "Docks"), ("granary", "Granary"),
                   ("muster_yard", "Barracks"), ("ind:smith", "Blacksmith"), ("ind:bakery", "Bakery"),
                   ("ind:brewery", "Brewery"), ("ind:weaver", "Weaver"), ("ind:salter", "Salt Pan"),
                   ("market_charter", "Market"))
HALL_SUBS = ("Town Hall", "City Hall")
MARKET_CIVIC_SUBS = ("Guildhall", "Bank", "Prison", "County Gaol")
HALL_MARKET_MAX_DIST = 120.0  # m: walled Town/City hall stands within this distance of the market place
LANDMARK_SPAN_GRADE = 0.08  # a landmark may span this x its longer side in height (fix round C)
UNBUILD_MIN_AREA = 1500.0  # m2: a patch over HOUSE_MAX_GRADE this big is unbuildable ground (fix round C)
UNBUILD_LANE_SHARE = 0.5   # a lane laid with less than this share on buildable ground is not laid
MASK_BUF_OUT = 0.55        # cells: outward round-join buffer on _mask_poly cell union (F3-B1)
MASK_BUF_IN = 0.45         # cells: inward round-join buffer on _mask_poly (keeps +0.10*c margin)
MASK_SIMPLIFY_CELLS = 1.05  # cells: simplify tolerance (> 1 cell step height at any angle)
MASK_CHAIKIN_CAP = 1.1     # cells: max corner-cut reach for _chaikin_ring on _mask_poly rings
WANDER_MIN_LEN = 120.0          # m: straight approach stretch outside core above which it wanders (F3-B3)
WANDER_CHAIN_PIECE_MIN = 55.0   # m: min piece length inside a collinear straight chain > WANDER_MIN_LEN
WANDER_CROSSING_LINK_MAX = 30.0 # m: max short crossing span across which collinear approach pieces link (F3-B3)
WANDER_MAX_BEND_DEG = 4.0       # deg: max interior vertex turn inside a straight stretch (F3-B3)
WANDER_AMP_MIN_FRAC = 0.04      # min lateral wander amplitude as a fraction of stretch length (F3-B3)
WANDER_AMP_MAX_FRAC = 0.06      # max lateral wander amplitude as a fraction of stretch length (F3-B3)
WANDER_AMP_CAP = 45.0           # m: cap on lateral wander amplitude (F3-B3)
WANDER_BEND_SPAN = 250.0        # m: target stretch length per gentle bend (F3-B3)
WANDER_MAX_BENDS = 4            # max gentle bends on one approach stretch; min is 1 (F3-B3)
WANDER_STRAIGHT_MAX = 200.0     # m: max window length allowed to stay nearly straight in a wandered stretch (F3-B3)
WANDER_CORE_PAD = 6.0           # m: clearance outside wall / core before wander begins (F3-B3)
WANDER_ROAD_CLEAR_MIN = 34.0    # m: minimum clearance (plot depth) kept to another road (F3-B3)
WANDER_WATER_CLEAR_MIN = 4.5    # m: minimum clearance kept from moved approach vertices to water (F3-B3)
WANDER_CAUSEWAY_MAX_ROOM = 2.0  # m: max lateral headroom on a hemmed causeway/corridor between obstacles (F3-B3)
ROAD_EDGE_MIN = 1.5             # m: closest a road's non-entry vertices may come to the map border (F3-B3)
ENTRY_STEEP_TRACK_LEN = 30.0    # m: steep entry stretch allowed to run inward without a hairpin (F3-B3)
ROAD_LOOP_MIN_LEN = 25.0        # m: minimum closed or near-closed road loop length (F3-B3)
ROAD_LOOP_END_GAP = 4.0         # m: max end-to-end gap for dropping a short open road loop (F3-B3)
# F3-C hill roads (the user, 11-14/11-15: a road on a steep hill runs ACROSS the slope in long
# legs joined by tight hairpins stacked one above another, never straight down the fall line)
ROAD_CART_GRADE = 0.10          # steepest grade a laden cart takes for long; a steeper climb is a serpentine
SERP_LEG_GRADE = 0.085          # a serpentine leg's target grade (under the cart's limit)
SERP_LEG_GRADE_MIN = 0.05       # F3-C2: the gentlest a leg is laid to keep a stack near-parallel ...
SERP_FAN_DEG = 30.0             # ... deg: the most two successive legs of a stack fan apart (2 asin(g / G))
SERP_DETECT_WIN = 80.0         # m: the road's own grade over this window finds a climb (a shorter pitch is a cart's to take)
SERP_JOIN_GAP = 40.0            # m: two climbs closer than this are laid as one serpentine
LEAN_MIN_G = 0.04               # F3-C2 lean: the land falls at least this (smoothed SERP_BAND_SMOOTH) ...
LEAN_MIN_GRADE = 0.025          # ... the road climbs at least this over 60 m ...
LEAN_CROSS_DEG = 20.0           # ... deg: crossing the contours at more than this ...
LEAN_MIN_LEN = 90.0             # ... m: for this long: it is eased onto the land (_lean_route)
LEAN_K = 900.0                  # m: the climb's weight in the easing (length + LEAN_K dh^2 / length)
LEAN_MODES = 4                  # the easing bows a stretch by this many smooth modes (long bends only)
LEAN_SPACING = 6.0              # m: the eased stretch's point spacing
LEAN_EXT = 20.0                 # m: it leaves the road this far before the climb and rejoins after it
LEAN_MAX_OFF = 60.0             # m: no point slides further than this from the road as routed
LEAN_MIN_OFF = 4.0              # m: an easing that moves the road less than this is not taken
LEAN_STRETCH = 1.3              # the eased stretch is at most this times the routed one's length
LEAN_STEP0 = 16.0               # m: the first bow step (halved as it settles) ...
LEAN_STEP_MIN = 0.5             # ... down to this
LEAN_ITERS = 120                # most easing sweeps
LEAN_CORE_R = {"Village": 55.0, "Town": 110.0, "City": 160.0}   # m: never round the nucleus ...
LEAN_SKEL_CLEAR = 25.0          # ... nor this near the core's own streets
LEAN_ROAD_CLEAR = 18.0          # m: it keeps this clear of every other road away from its ends
SERP_JUNCTION_V_DEG = 35.0      # deg: (F3-C2) a climb ending at a junction leaves the other roads there at
SERP_JUNCTION_SPAN = 25.0       # ... least this (its way over this many m) ...
SERP_JUNCTION_V_COST = 400.0    # ... m: or it pays this (a V-free serpentine wins wherever one fits)
SERP_V_BACK = 30.0              # m: (F3-C2) a road meeting a serpentine in a V is bent over this much of its end
SERP_ATTACH_COST = 250.0       # (F3-C2) a later road joining a serpentine's legs pays this (it joins at the
SERP_ATTACH_FREE = 30.0         # ... foot or the head, within this many m of an end, for free)
SERP_JOIN_ROUND = 12.0        # m: (F3-C2) a serpentine meets the road either side on a curve this far each way
SERP_MIN_CLIMB = 8.0            # m: a steep stretch climbing less than this is a pitch, not a climb
SERP_MIN_EXCESS = 45.0          # m: a climb is laid again only when a cart's road must be this much longer
                                # than the steep one (a shorter excess is a stiff pull, not a hill road)
SERP_HAIRPIN_R = 9.0            # m: minimum hairpin radius (centre line) ...
SERP_HAIRPIN_HW_K = 2.2         # ... and at least this times the road's half-width (F3-C2: at 1.6 a king's
                                # road's inner kerb turned on 3.6 m and the drawn hairpin read as a corner)
SERP_LEG_DEV_DEG = 28.0         # deg: a leg's heading stays within this of its band's direction, so the legs
                                # of one climb lie near-parallel, stacked (F3-C2; the user's photo)
SERP_LEG_BEND_R = 40.0          # m: a leg bends no tighter than this (a crease in the land is not a corner)
SERP_BAND_SMOOTH = 45.0         # m: the land smoothed this much gives a leg's band direction (the hill's lie at
                                # the scale of the stack: neighbouring legs see the same one, so lie parallel)
SERP_MONO_SLACK = 0.6           # m: a climb never gives back more height than this (it never descends to
                                # a hairpin it must then climb away from)
SERP_BAND_W = (260.0, 200.0, 150.0, 115.0, 85.0, 60.0)   # m: leg lengths across the slope tried (longest first)
SERP_HP_STEEP_COST = 120.0      # m: (F3-C2) a hairpin's cost for each 0.1 its turn climbs over the cart's grade
SERP_HAIRPIN_COST = 70.0        # m: a hairpin's cost against length when choosing a serpentine
SERP_MAX_HAIRPINS = 12          # most hairpins on one climb
SERP_EDGE_MARGIN = 10.0         # m: a serpentine keeps this far inside the map (save near its own ends)
SERP_END_FREE = 16.0            # m: round its two ends the margin does not apply (an entry is on the edge)
SERP_END_JOIN_MAX = 30.0        # m: the longest closing step from the last leg to the climb's end
SERP_LEG_MIN = 45.0             # m: shortest leg between two hairpins ...
SERP_END_LEG_MIN = 35.0         # m: ... and before the first / after the last (no jogs)
SERP_EXTEND = 45.0             # m: a climb may start this much before its steep ground (and end after)
SERP_HOME_DIST = 60.0          # m: the last leg heads straight for the climb's end from this near
SERP_KINK_COST = 120.0          # m: cost of a full reversal where the climb meets the road either side
SERP_KINK_MAX_DEG = 110.0       # deg: a sharper turn where the climb meets the road is a spike: refused
SERP_TRACE_SMOOTH = 8.0         # m: the land is smoothed this much to trace a leg along the contour
SERP_GRADE_WAVE = 0.22          # a leg's grade varies this much along it (legs bend gently)
SERP_MAX_CLIMB_SIN = 0.92       # a leg never climbs straighter up the hill than this (sin of its angle)
SERP_EARLY_LOOK = 6.0          # m: (F3-E) a leg turns early where a hairpin this much further on would leave the land
SERP_EARLY_DEV_DEG = (50.0, 90.0)   # deg: (F3-E) ... or where it has left its band's direction by this much
                                    # (the contour turns away; each tried)
SERP_SAW_GAP = 30.0             # m: (F3-E) an early-turning serpentine never has three alternating corners (a
SERP_SAW_DEG = 40.0             # ... same-signed turn of this much) each within this of the next: a sawtooth
SERP_STEEP_SLACK = 12.0         # m: a steep run may exceed a hairpin's arc by this much
ROAD_STEEP_RUN_MAX = 50.0       # m: (probe) longest stretch of a hill road over the cart's grade + 0.02 (a hairpin's arc and its approaches)
# BUILDING_CATALOG tuples are (min_w, min_l, max_w, max_l, shape): _catalog callers historically
# unpacked (mnw, mxw, mnl, mxl, shape), so keep an explicit minimum table for Market, Cathedral and Halls.
LANDMARK_MIN_DIMS = {
    "Market": (float(BUILDING_CATALOG["Market"][0]), float(BUILDING_CATALOG["Market"][1])),
    "Cathedral": (float(BUILDING_CATALOG["Cathedral"][0]), float(BUILDING_CATALOG["Cathedral"][1])),
    "Town Hall": (float(BUILDING_CATALOG["Town Hall"][0]), float(BUILDING_CATALOG["Town Hall"][1])),
    "City Hall": (float(BUILDING_CATALOG["City Hall"][0]), float(BUILDING_CATALOG["City Hall"][1])),
}


# ----------------------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------------------
def _u(b):
    """Compass bearing -> layout unit vector (sin b, -cos b) (town_arrival._compass_unit)."""
    r = math.radians(b)
    return np.array([math.sin(r), -math.cos(r)])


def _brg(dx, dz):
    return math.degrees(math.atan2(dx, -dz)) % 360.0


def _adiff(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _unit(v):
    n = float(np.hypot(v[0], v[1]))
    return v / n if n > 1e-12 else np.array([1.0, 0.0])


def gate_passage_points(F, d):
    """(castle-ditch G1) A joined/citadel castle's gate passage as a 1 m lattice of points (x, z): GATE_PASS_DEPTH
    in from the gate face F along -d (the toward-the-town way), CASTLE_RAMP_HW to either side - all inside the
    castle's grounds, where the town never eases its ground. The GATE LEVEL is the median ground at these
    points: town_plan reads it off its natural ground (the joint's gate_z_m) and the castle scene's gatehouse
    bench takes that number (castle_site; read the same way off the town's ground where an old joint lacks it)."""
    F, d = np.asarray(F, dtype=float), np.asarray(d, dtype=float)
    s = -0.5 - np.arange(int(GATE_PASS_DEPTH))
    t = np.arange(-CASTLE_RAMP_HW + 0.5, CASTLE_RAMP_HW, 1.0)
    S_, T_ = np.meshgrid(s, t, indexing="ij")
    pn = _perp(d)
    return F[None, :] + S_.reshape(-1, 1) * d[None, :] + T_.reshape(-1, 1) * pn[None, :]


def _perp(v):
    return np.array([-v[1], v[0]])


def _castle_fit(cs):
    """(PLAN_FIT D3) setting.castle["fit"] (castle_envelope.castle_fit) when the town fits its castle, else None
    (absent or {"skipped": ...}: today's square, exactly)."""
    f = (cs or {}).get("fit")
    if not (isinstance(f, dict) and not f.get("skipped") and f.get("reserve")):
        return None
    t = float(f.get("turn_deg") or 0.0) % 360.0
    return _fit_turn(f, t) if t else f


def _fit_turn(f, t):
    """(PLAN_CT CT-5, D4/D5) A TURNED castle's fit (castle_envelope.castle_fit: the grounds' frame, relative to the
    placement point) in the town's compass frame: every point turned by t about the placement point, as
    castle_site.to_town turns it, and the facing with it. The town reads only this (_castle_fit), so its placement,
    keep-out, gate, snap and exports are the turned castle's; an unturned fit is returned as it is."""
    a = math.radians(t)
    ca, sa = math.cos(a), math.sin(a)

    def p(q):
        return [round(ca * q[0] - sa * q[1], 2), round(sa * q[0] + ca * q[1], 2)] + list(q[2:])
    out = dict(f, facing_deg=round((float(f["facing_deg"]) + t) % 360.0, 2), gate=p(f["gate"]), approach=p(f["approach"]))
    for k in ("ward", "moat", "reserve", "forecourt", "bound"):
        out[k] = [[[p(q) for q in rg] for rg in poly] for poly in f.get(k) or []]
    for k in ("towers", "gate_towers"):
        out[k] = [p(q) for q in f.get(k) or []]
    return out


def _fit_geom(polys, K=(0.0, 0.0)):
    """A castle_fit geometry field (polygons of rings, exterior first, relative to the castle's placement
    point) as one shapely geometry moved to K, or None."""
    g = unary_union([Polygon(p[0], p[1:]).buffer(0) for p in polys or () if p and len(p[0]) >= 3])
    return None if g.is_empty else affinity.translate(g, float(K[0]), float(K[1]))


def _crc(*parts):
    return zlib.crc32("|".join(str(p) for p in parts).encode("utf-8")) & 0xFFFFFFFF


def _lines_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    if g.geom_type == "LinearRing":
        return [LineString(g.coords)]
    if hasattr(g, "geoms"):
        out = []
        for x in g.geoms:
            out.extend(_lines_of(x))
        return out
    return []


def _polys_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    if hasattr(g, "geoms"):
        out = []
        for x in g.geoms:
            out.extend(_polys_of(x))
        return out
    return []


def _no_holes(g, depth=0):
    """Polygons without interiors covering g: each holed polygon is split along a line through a
    hole (consumers read a patch as one plain ring, so a hole would be painted over)."""
    out = []
    for p in _polys_of(g):
        if not p.interiors or depth > 12:
            out.append(p)
            continue
        hx = p.interiors[0].centroid.x
        x0, z0, x1, z1 = p.bounds
        cut = LineString([(hx, z0 - 1.0), (hx, z1 + 1.0)])
        from shapely.ops import split
        try:
            parts = split(p, cut)
        except Exception:  # noqa: BLE001 - a degenerate cut: keep the polygon as it is
            out.append(p)
            continue
        for q in parts.geoms:
            out.extend(_no_holes(q, depth + 1))
    return out


def _chaikin(pts, it=2, closed=False):
    p = np.asarray(pts, dtype=float)
    for _ in range(it):
        if len(p) < 3:
            return p
        q = 0.75 * p[:-1] + 0.25 * p[1:]
        r = 0.25 * p[:-1] + 0.75 * p[1:]
        mid = np.empty((2 * len(q), 2))
        mid[0::2] = q
        mid[1::2] = r
        if closed:
            p = mid
        else:
            p = np.vstack([p[:1], mid, p[-1:]])
    return p


def _chaikin_ring(coords, cap):
    """One closed Chaikin corner-rounding pass on a polygon ring, capping each corner cut at `cap`
    metres so long simplified cliff edges stay straight instead of losing deep corner triangles."""
    p = np.asarray(coords, dtype=float)
    if len(p) >= 2 and np.hypot(p[0, 0] - p[-1, 0], p[0, 1] - p[-1, 1]) < 1e-6:
        p = p[:-1]
    if len(p) < 3:
        return p
    nxt = np.roll(p, -1, axis=0)
    d = nxt - p
    L = np.hypot(d[:, 0], d[:, 1])
    keep = L > 1e-6
    if np.count_nonzero(keep) < 3:
        return p
    p = p[keep]
    nxt = np.roll(p, -1, axis=0)
    d = nxt - p
    L = np.hypot(d[:, 0], d[:, 1])
    t = np.minimum(0.25, cap / L)[:, None]
    out = np.empty((2 * len(p), 2), dtype=float)
    out[0::2] = p + t * d
    out[1::2] = nxt - t * d
    return out


def _longest_run(mask):
    """Length (in items) of the longest run of True in a 1-d boolean array."""
    m = np.asarray(mask, dtype=bool)
    if not m.any():
        return 0
    d = np.diff(np.concatenate([[0], m.astype(np.int8), [0]]))
    return int(np.max(np.flatnonzero(d == -1) - np.flatnonzero(d == 1)))


def _sawtooth(path, ds=2.0):
    """F3-E: True when a line has three alternating corners (same-signed turns of SERP_SAW_DEG or
    more, sampled every ds m) each within SERP_SAW_GAP of the next - a zigzag, not a hill road."""
    p = np.asarray(path, dtype=float)
    cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
    m = max(2, int(cum[-1] / ds))
    sv = np.linspace(0.0, cum[-1], m + 1)
    d = np.diff(np.column_stack([np.interp(sv, cum, p[:, 0]), np.interp(sv, cum, p[:, 1])]), axis=0)
    tr = (np.diff(np.degrees(np.arctan2(d[:, 1], d[:, 0]))) + 180.0) % 360.0 - 180.0
    step = cum[-1] / m
    corners, k = [], 0
    while k < len(tr):
        if abs(tr[k]) < 2.0:
            k += 1
            continue
        sg, k0, tot = np.sign(tr[k]), k, 0.0
        while k < len(tr) and np.sign(tr[k]) == sg and abs(tr[k]) >= 0.5:
            tot += tr[k]
            k += 1
        if abs(tot) >= SERP_SAW_DEG:
            corners.append((k0 * step, k * step, np.sign(tot)))
    return any(a[2] != b[2] and b[2] != c[2] and b[0] - a[1] < SERP_SAW_GAP and c[0] - b[1] < SERP_SAW_GAP
               for a, b, c in zip(corners, corners[1:], corners[2:]))


def _smooth01(a, b, x):
    t = np.clip((np.asarray(x, dtype=float) - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _rect(cx, cz, w, l, ang_deg):
    """Footprint corners in THE LOT FRAME every consumer uses (town-layout fix round L2,
    2026-11-13): w along (cos a, sin a), l along (-sin a, cos a), the street door at local
    (0, -l/2) = centre + (sin a, -cos a) * l/2. That is poi_generator.generate_house_interior
    (shapely rotate by +a), landmark_plans.emit_landmark_interior, world_api's v1 door formula,
    street_crowd._Rect, InteriorTier's step-outside and the client's building renderer
    (settlementBuildings.ts `new Frame(x, z, -angle * DEG)`). B1 had the mirror frame
    (w along (cos a, -sin a)): the same rectangle at a negated angle, so at any oblique angle
    the rooms the interior laid missed the footprint the plan drew."""
    a = math.radians(ang_deg)
    ex = np.array([math.cos(a), math.sin(a)]) * (w / 2.0)
    ez = np.array([-math.sin(a), math.cos(a)]) * (l / 2.0)
    c = np.array([cx, cz])
    return Polygon([c - ex - ez, c + ex - ez, c + ex + ez, c - ex + ez])


def front_of(cx, cz, l, ang_deg):
    """The lot frame's street door: local (0, -l/2) (see _rect)."""
    a = math.radians(ang_deg)
    return np.array([cx + math.sin(a) * l / 2.0, cz - math.cos(a) * l / 2.0])


def _door_frame(w, l, ang_deg, out):
    """(angle, w, l) of the SAME rectangle turned by the multiple of 90 degrees whose -l/2 face
    looks most along `out` (the way out of the door, toward the street): w and l swap on a
    quarter turn. A rectangle is the same polygon under a half turn, and under a quarter turn
    with w and l swapped, so the footprint never moves; only which face is the front does."""
    best = None
    for k in range(4):
        a = (ang_deg + 90.0 * k) % 360.0
        r = math.radians(a)
        d = math.sin(r) * out[0] - math.cos(r) * out[1]      # (sin a, -cos a) . out
        if best is None or d > best[0] + 1e-9:
            best = (d, a, (w, l) if k % 2 == 0 else (l, w))
    _d, a, (w2, l2) = best
    return a, w2, l2


def _inset(poly, d):
    """A convex polygon pulled in by about d (corners toward the centroid): a cheap negative
    buffer for overlap tests that must let touching neighbours pass."""
    cs = np.asarray(poly.exterior.coords)[:-1]
    v = cs.mean(axis=0) - cs
    L = np.hypot(v[:, 0], v[:, 1])[:, None]
    return Polygon(cs + v / np.maximum(L, 1e-9) * np.minimum(d * 1.41, L * 0.5))


def _inside(inner, outer, tol=0.05):
    """Every corner of convex `inner` (pulled in by tol) lies in convex `outer`."""
    cs = np.asarray(inner.exterior.coords)[:-1]
    v = cs.mean(axis=0) - cs
    L = np.hypot(v[:, 0], v[:, 1])[:, None]
    cs = cs + v / np.maximum(L, 1e-9) * np.minimum(tol, L * 0.5)
    return bool(np.all(shapely.contains_xy(outer, cs[:, 0], cs[:, 1])))


def _angle_for(t):
    """Building angle (deg) whose width runs along the unit vector t (the lot frame, _rect)."""
    return math.degrees(math.atan2(t[1], t[0]))


def _catalog(sub):
    return BUILDING_CATALOG.get(sub, DEFAULT_FOOTPRINT)


def district_of(sub):
    for d, names in DISTRICT.items():
        if sub in names:
            return d
    if sub in ROW_HOUSES:
        return "Residential"
    return "Commercial"


class _Line:
    """A polyline with arc-length queries."""

    __slots__ = ("p", "cum", "L", "_cl", "_px", "_pz")

    def __init__(self, pts):
        p = np.asarray(pts, dtype=float)
        if len(p) >= 2:
            d = np.hypot(*np.diff(p, axis=0).T)
            keep = np.concatenate([[True], d > 1e-6])
            p = p[keep]
        self.p = p
        if len(p) >= 2:
            d = np.hypot(*np.diff(p, axis=0).T)
            self.cum = np.concatenate([[0.0], np.cumsum(d)])
        else:
            self.cum = np.zeros(1)
        self.L = float(self.cum[-1])

    def at(self, s):
        p = self.p
        if len(p) < 2:
            return p[0].copy(), np.array([1.0, 0.0])
        cl = self._cl if hasattr(self, "_cl") else self._lists()
        s = min(max(s, 0.0), self.L)
        k = bisect.bisect_right(cl, s) - 1
        k = min(max(k, 0), len(cl) - 2)
        seg = cl[k + 1] - cl[k]
        t = (s - cl[k]) / seg if seg > 0 else 0.0
        ax, az = self._px[k], self._pz[k]
        dx, dz = self._px[k + 1] - ax, self._pz[k + 1] - az
        n = math.hypot(dx, dz) or 1.0
        return np.array([ax + dx * t, az + dz * t]), np.array([dx / n, dz / n])

    def _lists(self):
        object.__setattr__(self, "_cl", [float(v) for v in self.cum])
        object.__setattr__(self, "_px", [float(v) for v in self.p[:, 0]])
        object.__setattr__(self, "_pz", [float(v) for v in self.p[:, 1]])
        return self._cl

    def pt(self, s):
        return self.at(s)[0]

    def tan(self, s, win=10.0):
        a = self.pt(max(0.0, s - win))
        b = self.pt(min(self.L, s + win))
        if np.hypot(*(b - a)) < 1e-6:
            return self.at(s)[1]
        return _unit(b - a)

    def turn(self, s0, s1):
        """The largest heading change (deg) at a vertex strictly inside (s0, s1)."""
        cum, p = self.cum, self.p
        best = 0.0
        for k in range(1, len(p) - 1):
            if s0 < cum[k] < s1:
                a = _brg(*(p[k] - p[k - 1]))
                b = _brg(*(p[k + 1] - p[k]))
                best = max(best, _adiff(a, b))
        return best


# ----------------------------------------------------------------------------------------
# the roster helper (deterministic charter for a place)
# ----------------------------------------------------------------------------------------
def charter_roster(settlement_id, kind, setting=None, faith_id="rel_catholic"):
    """The charter's buildings for a place: db/town_layout.charter_roster (B2: the ONE roster the
    forge, the lazy raise and the plan share), with the flags from the setting's legacy
    booleans (a new world's blob holds exactly these). The process-global generator is never
    touched."""
    from db import town_layout
    flags = {}
    if isinstance(setting, dict) and setting.get("woods") is not None and "open" in setting:
        from db.settlement_setting import legacy_flags
        flags = legacy_flags(setting)
    return town_layout.charter_roster(settlement_id, kind, flags, faith_id=faith_id)


# ----------------------------------------------------------------------------------------
# the generator
# ----------------------------------------------------------------------------------------
class _Plan:
    def __init__(self, sid, kind, setting, roster, seed):
        self.sid = str(sid)
        self.kind = kind if kind in ("Village", "Town", "City") else "Town"
        self.st = setting if isinstance(setting, dict) else {}
        mr = self.st.get("map_radius")
        if not mr:
            mr = {"Village": 4.6, "Town": 6.0, "City": 11.0}[self.kind]
        self.map_radius = float(mr)
        self.size = int(round(2.0 * self.map_radius / WORLD_PER_M))
        S = self.size
        self.C = np.array([S / 2.0, S / 2.0])
        self.R = S / 2.0
        self.seed = int(seed) if seed is not None else _crc("townplan", self.sid)
        self.notes = []
        self.unplaced = []
        self.features = []
        self.greens = []
        self.roster = self._norm_roster(roster)
        self.mapbox = box(0.0, 0.0, float(S), float(S))
        self.inner_box = box(3.0, 3.0, S - 3.0, S - 3.0)
        self.estate = False      # (PLAN_ESTATES E1) a lone fort's estate (db/estate.py sets it): kind Town, no town

    def _estate_cs(self):
        """(PLAN_ESTATES E1) An estate's castle as _castle_water / _castle_feature read a seat's castle record: no
        town, so no wall reach; its band oriented on the map centre toward the main road in; `lim` the farthest from
        the centre the seat may stand (estate.margin_m). None on any other plan."""
        if not self.estate:
            return None
        from db import estate
        e = max(self.entries, key=lambda e: (CLASS_RANK.get(e["cls"], 0), -float(e["bearing"])))
        tier = int(self.st.get("tier") or 1)
        return {"form": "estate", "fit_rule": 2, "tier": tier, "bearing_deg": float(e["bearing"]) % 360.0,
                "grounds_m": estate.ceiling_m(tier), "lim": self.R - estate.margin_m(tier)}

    def place_estate_castle(self, fit, K):
        """(PLAN_ESTATES E2) An estate's castle placed as place_castle places a rule-2 seat's fitted castle (its
        reserve, ward, forecourt, green, the stem out of the reserve to `gate` and `street_end` the gate mouth), at K
        (the solved plan's site.ground k, estate metres), on the estate's NATURAL ground: no terrace, no ramp (the
        castle was read and solved on this very ground, packet == scene). Then town_castle.lay_castle lays its house
        and decides its moat on the estate's water. Called only by estate.plan (never on a town)."""
        cf = _castle_fit({"fit": fit})
        K = np.asarray(K, dtype=float)
        d, fg, fa = _u(float(cf["facing_deg"])), np.asarray(cf["gate"], dtype=float), np.asarray(cf["approach"], dtype=float)
        R0 = unary_union([_fit_geom(list(cf["reserve"]) + list(cf.get("ward") or []))]
                         + [Point(x, z).buffer(w / 2.0) for x, z, w in cf.get("towers") or []])
        rv = np.array([q for g in _polys_of(R0) for q in g.exterior.coords])
        half = float(max(np.abs(rv @ d).max(), np.abs(rv @ _perp(d)).max()))
        poly = affinity.translate(R0, float(K[0]), float(K[1]))
        self._h_natural = self.h          # (the estate's ground is natural throughout: nothing terraced)
        F = K + fg
        h = self.h
        H = lambda p: ndimage.map_coordinates(h, [p[:, 1] / self.c, p[:, 0] / self.c], order=1, mode="nearest")  # noqa: E731
        gz = float(np.median(H(np.asarray(gate_passage_points(F, d), dtype=float))))
        ward = _fit_geom(cf["ward"], K)
        stone = unary_union([ward] + [Point(K[0] + x, K[1] + z).buffer(w / 2.0) for x, z, w in cf.get("towers") or []])
        L, ko = float(np.hypot(*(fa - fg))) + CASTLE_STEM_STRAIGHT_M, poly.buffer(10.0 + self.c)
        while L < 150.0 and ko.contains(Point(F + d * L)):
            L += 2.0
        self.N = F + d * L
        self.castle = {"centre": K, "toward": d, "bearing": _brg(*(K - self.C)), "poly": poly, "gate": F + d * L,
                       "real": True, "form": "estate", "fort_id": self.sid, "grounds_m": 2.0 * half, "shadow": None,
                       "back": None, "keepout": poly, "true_dist_m": 0.0, "roads_out": [], "roads_out_ids": [],
                       "fit": cf, "face": F, "forecourt": _fit_geom(cf["forecourt"], K), "ward": ward,
                       "moat": _fit_geom(cf["moat"], K), "bound": _fit_geom(cf["bound"], K), "street_end": F,
                       "green": stone.convex_hull.buffer(CASTLE_GREEN_M),
                       "spot": {"stand": "estate", "k": [round(float(K[0]), 2), round(float(K[1]), 2)]},
                       "z": float(H(K[None, :])[0]), "gate_z": gz, "ramp_m": 0.0}
        from db import town_castle
        town_castle.lay_castle(self)

    def _estate_stem(self):
        """(PLAN_ESTATES E2, review B5) The estate castle's stem end on the gate's axis: the nearest point to the placed
        one (`gate`) on the axis's first dry run past the moat - out of the keep-out as lay_castle grew it (its bank and
        the grid's snap on) and 2 m + two cells off the river and the sea, on no wet cell (a stream network bridges) -
        or None (the gate faces its water: estate.plan turns the castle)."""
        c = self.castle
        A, F, d = (np.asarray(c[k], dtype=float) for k in ("gate", "street_end", "toward"))
        ko = c["keepout"].buffer(2.0 + self.c)
        wa = self.water_main.buffer(2.0 + 2.0 * self.c) if self.water_main is not None else None
        L, run = float(np.hypot(*(A - F))), []
        for s in np.arange(0.0, L + 40.0, 1.0):
            p = Point(F + d * s)
            if not run and ko.contains(p):
                continue
            if ko.contains(p) or (wa is not None and wa.contains(p)) or self.wet.flat[self.cell_of(F + d * s)]:
                break
            run.append(float(s))
        if len(run) < 4:
            return None
        A = F + d * min(max(L, run[0]), run[-1])
        # (and joined to the rim's roads on the dry ground the castle's block leaves: not a pocket by the sea)
        blk = self._block_grid([self._estate_block(A).difference(c.get("forecourt") or Point(A))])
        lab = ndimage.label(~self.wet & ~blk)[0].ravel()
        k = lab[self.cell_of(A)]
        return A if not self.entries or (k and k in {lab[self.cell_of(e["pt"])] for e in self.entries}) else None

    def _estate_block(self, A):
        """The estate castle's block: 10 m round its keep-out, opened round the stem's end A (never the moat's bank)."""
        ko = self.castle["keepout"]
        return ko.buffer(10.0).difference(Point(A).buffer(10.0 + 2.0 * self.c).difference(ko.buffer(2.0)))

    def estate_ways(self):
        """(PLAN_ESTATES E2) The estate's roads: the county's roads in from the rim (its entries on the castle's bank of
        any river: no crossing is laid on an estate yet) routed by the town's one planner (route_tree: grade, scarp and
        water costs - a road USED, never painted) to the stem's end, then straight on the gate's axis to the gate mouth
        over the moat's bridge (_castle_street's way). Every route keeps off the castle's reserve and moat but its
        forecourt. The town stages skeleton() runs (market, lanes, walls) are not run: there is no town."""
        c = self.castle
        self.lines, self.blocks, self.market, self.wall = [], [], None, None
        self.crossing_corr = self.crossing_kind = None
        self._gorge_quay_active, self._gorge_quay_pt = False, None
        bank = self.bank_side(c["centre"]) if self.river is not None else None
        own = [e for e in self.entries if bank is None or e.get("bank", 0) == bank]
        self.prim = sorted(own, key=lambda e: (-CLASS_RANK.get(e["cls"], 0), float(e["bearing"])))[:1]
        for e in self.entries:
            if e not in own:
                self.notes.append("estate: the road in at %.0f deg is across the water (no crossing on an estate yet)"
                                  % e["bearing"])
        if not own:
            self.notes.append("estate: every road in is across the water: none reaches the gate (no crossing yet)")
        A, F = (np.asarray(c[k], dtype=float) for k in ("gate", "street_end"))
        A2 = self._estate_stem()
        if A2 is None:
            self.notes.append("estate: the gate faces its water at every turn: no dry ground on its axis for the road")
        elif float(np.hypot(*(A2 - A))) > 1e-6:
            A = c["gate"] = A2
            self.N = A.copy()
            self.notes.append("estate: the stem's end moved off the moat and its water, %.0f m out" % float(np.hypot(*(A - F))))
        c["block"] = self._estate_block(A)
        self.blocks.append(c["block"])
        from db import town_castle
        mw = town_castle._mill_works(self)      # (E7b) the estate mill's races and wheel: no road across them
        if mw is not None:
            self.blocks.append(mw)
        stem = np.vstack([F, A])
        self.make_costs(block=self._block_grid(self._gate_open(self.blocks)))
        self._root_exact = {self.cell_of(A): A.copy()}
        tg = [(self.cell_of(e["pt"]), e["pt"], "kings_road" if e["cls"] == "kings" else "lane") for e in own]
        way, wt = None, "lane"
        for pts, rt in self.route_tree([(self.cell_of(A), 0.0)], tg, smooth=1):
            pts = np.asarray(pts, dtype=float)
            if way is None and len(pts) and min(float(np.hypot(*(pts[0] - A))), float(np.hypot(*(pts[-1] - A)))) < 0.5:
                way, wt = (pts if float(np.hypot(*(pts[0] - A))) < 0.5 else pts[::-1]), rt
            self.lines.append({"coords": pts, "type": rt, "kind": "route"})
        # (the stem the type of the road it joins; the castle's street, mouth first, the stem and that road on: the
        # exported gate_way and lay_floor's kept ground run past the stem's end, as _castle_street's)
        self.lines.append({"coords": stem[::-1].copy(), "type": wt, "kind": "route"})
        c["street"] = LineString(np.vstack([stem, way[1:]]) if way is not None else stem)
        self.main = None

    def _r(self, stage):
        return random.Random(_crc(self.seed, stage))

    @staticmethod
    def _norm_roster(roster):
        out = []
        for i, b in enumerate(roster or []):
            if isinstance(b, str):
                b = {"name": b, "subcategory": b, "category": "Residential" if b in ROW_HOUSES
                     else "Function"}
            sub = b.get("subcategory") or b.get("name") or "Small House"
            out.append({"i": i, "name": b.get("name") or sub, "sub": sub,
                        "cat": b.get("category") or ""})
        return out

    # ------------------------------------------------------------------------------------
    # 1. SITE
    # ------------------------------------------------------------------------------------
    def _rim(self, b, inset=1.0):
        u = _u(b)
        R = self.R - inset
        ts = [R / abs(u[k]) for k in (0, 1) if abs(u[k]) > 1e-9]
        return self.C + u * min(ts)

    def site(self):
        st = self.st
        rel = st.get("relief") or {}
        self.relief8 = float(rel.get("relief8") or 0.0)
        self.slope = float(rel.get("slope") or 0.0)
        self.aspect = rel.get("aspect_deg")
        self.elev = float(rel.get("elevation") or 4.0)
        self.hilltop = bool(rel.get("hilltop"))
        self.on_hills = bool(st.get("on_hills"))
        wd = st.get("woods") or {}
        oc = list(wd.get("by_octant") or [])
        self.woods_oct = [float(x or 0.0) for x in (oc + [0.0] * 8)[:8]]
        self.woods_d = float(wd.get("density") or 0.0)
        mt = st.get("mountains")
        self.mtn = None
        if isinstance(mt, dict) and mt.get("dist") is not None and mt.get("bearing_deg") is not None:
            self.mtn = (float(mt["dist"]), float(mt["bearing_deg"]))
        self.kings_road = st.get("kings_road")
        self.seat = bool(st.get("seat") or self._seat_flag)
        # P4a: a joined or citadel seat town holds its REAL castle (setting['castle']); the
        # roads to the castle itself are its own, not the town's (they end at its gate)
        cst = st.get("castle")
        self.castle_st = (cst if isinstance(cst, dict) and cst.get("form") in ("joined", "citadel")
                          and cst.get("bearing_deg") is not None else None)
        # entries
        roads = [r for r in (st.get("roads") or []) if r.get("bearing_deg") is not None]
        if self.castle_st is not None and self.castle_st.get("fort_id"):
            # (P4a fix F5) only the short local road to the fort: a king's or border road that
            # passes the fort runs on into the country and stays an entry
            roads = [r for r in roads if r.get("to_id") != self.castle_st["fort_id"]
                     or r.get("class") in ("kings", "border")]
        roads = sorted(roads, key=lambda r: (float(r["bearing_deg"]), str(r.get("class")),
                                             str(r.get("to_id"))))
        groups = []
        for r in roads:
            b = float(r["bearing_deg"]) % 360.0
            if groups and _adiff(groups[-1][-1]["_b"], b) < 9.0 and _adiff(groups[-1][0]["_b"], b) < 12.0:
                groups[-1].append(dict(r, _b=b))
            else:
                groups.append([dict(r, _b=b)])
        if (len(groups) > 1 and _adiff(groups[0][0]["_b"], groups[-1][-1]["_b"]) < 9.0
                and _adiff(groups[-1][0]["_b"], groups[0][-1]["_b"]) < 12.0):
            groups[0] = groups.pop() + groups[0]
        self.entries = []
        for g in groups:
            top = max(g, key=lambda r: CLASS_RANK.get(r.get("class"), 0))
            self.entries.append({
                "bearing": top["_b"], "cls": top.get("class") or "local",
                "to_ids": [r.get("to_id") for r in g], "bearings": [r["_b"] for r in g],
                # setting v2 says which road is the seat's castle road (is_seat_fort); a
                # record without the key falls back to "any road to a Fortification"
                "seat_fort": any(bool(r.get("is_seat_fort")) if "is_seat_fort" in r
                                 else r.get("to_type") == "Fortification" for r in g),
                "shift": 0.0})
        if not self.entries:
            b = (float(self.aspect) if self.aspect is not None
                 else self._r("noroad").uniform(0, 360))
            self.entries.append({"bearing": b, "cls": "local", "to_ids": [], "bearings": [],
                                 "seat_fort": False, "shift": 0.0, "invented": True})
            self.notes.append("no road in setting: one track invented toward bearing %.0f" % b)
        n_k = sum(1 for e in self.entries if e["cls"] == "kings")
        self.kings_through = (self.kings_road == "through") or n_k >= 2

    _seat_flag = False

    # ------------------------------------------------------------------------------------
    # 2. REASON
    # ------------------------------------------------------------------------------------
    def coast_facts(self):
        co = self.st.get("coast")
        self.coast = None
        if not isinstance(co, dict) or co.get("dist") is None:
            return
        d = float(co["dist"]) / WORLD_PER_M
        b = co.get("bearing_deg")
        if b is None:
            b = self._r("coastb").uniform(0, 360)
            self.notes.append("coast without a bearing (dist 0): seeded bearing %.0f" % b)
        d = max(d, 70.0)
        if d > 1.36 * self.R:
            return
        self.coast = {"dist": d, "bearing": float(b), "kind": co.get("kind") or "shore",
                      "lake": bool(co.get("lake"))}

    def river_facts(self):
        rv = self.st.get("river")
        self.rv = None
        if not isinstance(rv, dict):
            return
        self.river_rule = int(rv.get("rule") or 0)
        if self.river_rule >= 2:
            # (PLAN_CT2 R8) a river-rule record: as wide as its importance, 10..120 m (settlement_setting.RIVER_W2)
            from db.settlement_setting import RIVER_W2_CLAMP, river_width_m
            W = (float(rv["width_m"]) if rv.get("width_m") is not None
                 else river_width_m(rv.get("width") or 1.5, self.river_rule))
            W = float(min(RIVER_W2_CLAMP[1], max(RIVER_W2_CLAMP[0], W)))
        elif rv.get("width_m") is not None:
            # setting v2 gives the width in metres (settlement_setting.river_width_m, the
            # same formula as below)
            W = float(min(60.0, max(6.0, float(rv["width_m"]))))
        else:
            w = float(rv.get("width") or 1.5)
            a, bb, c = RIVER_W_M
            W = float(min(60.0, max(6.0, a + bb * (w - c))))
        dist = float(rv.get("dist") or 0.0) / WORLD_PER_M
        through = bool(rv.get("through"))
        if not through and dist > 1.38 * self.R:
            return
        crs = [c for c in (rv.get("crossings") or []) if c.get("bearing_deg") is not None]
        self.rv = {"W": W, "dist": dist, "through": through,
                   "flow": rv.get("flow_bearing_deg"),
                   "cross": [float(c["bearing_deg"]) for c in crs],
                   "bearing": (float(rv["bearing_deg"]) if rv.get("bearing_deg") is not None
                               else None)}
        if crs and all("main" in c for c in crs):
            # setting v2: the nearest river's own crossings, upstream -> downstream (`along`
            # negative upstream of the place), and any other river's
            self.rv["main"] = [(float(c["bearing_deg"]), float(c.get("along") or 0.0))
                               for c in crs if c.get("main")]
            self.rv["other"] = [float(c["bearing_deg"]) for c in crs if not c.get("main")]

    def choose_archetype(self):
        rng = self._r("archetype")
        K = self.kind
        rv, co = self.rv, self.coast
        river_through = bool(rv and rv["through"])
        coast_on = bool(co and co["dist"] < 0.78 * self.R)
        hills = self.on_hills or self.relief8 >= 2.2
        steep = self.slope >= 0.13
        mtn_near = bool(self.mtn and self.mtn[0] < 22.0)
        nE = len(self.entries)
        fits = []
        why = []
        if K == "City":
            if river_through:
                # PLAN_C C4 / AFTER ARGON 8: a city may be a loop (Bern, Durham): about one river
                # city in three, on any relief
                fits = [("river_city", 2.0), ("loop_city", 1.0)] if rv["W"] >= 14 else [("river_city", 1.0)]
                why.append("a river runs through")
            elif coast_on:
                fits = [("port_city", 1.0)]
                why.append("the sea is on the plan")
            elif hills:
                fits = [("hill_city", 1.0)]
                why.append("hill ground")
            else:
                fits = [("cathedral_city", 1.0)]
                why.append("open ground")
        elif K == "Town":
            if river_through:
                fits.append(("bridge_town", 3.0))
                why.append("river through")
            if coast_on:
                fits.append(("port_town", 4.0))
                why.append("coast on the plan")
            site_fit = bool(fits)
            if hills or steep:
                fits.append(("hillside_town", 2.0))
                if mtn_near or self.relief8 >= 3.0:
                    fits.append(("crag_town", 0.9))
                if river_through or mtn_near:
                    fits.append(("valley_string", 1.0))
                why.append("hill ground")
                site_fit = True
            if self.seat:
                fits.append(("castle_gate", 1.6))
                why.append("a seat")
            base_w = 0.7 if site_fit else 3.0
            if nE >= 3:
                fits.append(("crossroads_market", base_w))
                if (not hills and self.woods_d < 0.2 and self.kings_through and not river_through
                        and not coast_on):
                    fits.append(("planted_grid", 0.55 if not why else 0.25))
            else:
                fits.append(("market_street", base_w))
            if not why:
                why.append("%d roads on open ground" % nE)
            if river_through and rv["W"] >= 14:
                # PLAN_C C4: the loop is a feature piece but must occur - on any relief (an
                # incised loop on hill ground), about one eligible river town in three or four
                # (B1 gave it 1.0 against ~6 and only on low relief: 0 of 9 river towns)
                fits.append(("river_loop", LOOP_SHARE * sum(w for _, w in fits)))
        else:
            if river_through:
                fits.append(("ford_village", 3.0))
                why.append("river through")
            if coast_on:
                fits.append(("strand_village", 3.0))
                why.append("coast on the plan")
            if hills:
                fits.append(("hillside_village", 1.6))
                if river_through or mtn_near:
                    fits.append(("valley_string", 1.4))
                why.append("hill ground")
            opposite = (nE <= 2 and (nE == 1 or _adiff(self.entries[0]["bearing"],
                                                        self.entries[-1]["bearing"]) > 120))
            bw = 0.8 if fits else 3.0
            if opposite:
                fits.append(("street_village", bw))
                fits.append(("green_village", bw * 0.45))
            else:
                fits.append(("green_village", bw))
                fits.append(("street_village", bw * 0.35))
            if not why:
                why.append("%d roads%s" % (nE, ", opposite" if opposite else ""))
        tot = sum(w for _, w in fits)
        x = rng.uniform(0, tot)
        arch = fits[-1][0]
        for name, w in fits:
            if x < w:
                arch = name
                break
            x -= w
        force = getattr(self, "force_arch", None)
        if force and force in ARCHETYPES[K]:
            arch = force
            why.append("forced (bench/probe)")
        if arch == "ford_village" and rv and rv["W"] > 28.0:
            arch = "ferry_village"
        self.arch = arch
        self.arch_fits = [f[0] for f in fits]
        self.arch_why = "; ".join(why)

    # ------------------------------------------------------------------------------------
    # 3a. WATER GEOMETRY
    # ------------------------------------------------------------------------------------
    def build_water(self):
        R, C = self.R, self.C
        self.river = None
        self.tribs = []
        self.sea = None
        self.coastline = None
        rv = self.rv
        if rv:
            rng = self._r("river")
            flow = rv["flow"]
            if flow is None:
                flow = rng.uniform(0, 360)
                self.notes.append("river without a flow bearing: seeded %.0f" % flow)
            flow = float(flow)
            W = rv["W"]
            if not rv["through"]:
                side = rng.choice((-1.0, 1.0))      # drawn either way: the stream stays the same
                nrm = _perp(_u(flow)) * side
                if rv.get("bearing") is not None:
                    # setting v2: the river lies at its real bearing from the place
                    tb = _u(rv["bearing"])
                    nrm = _perp(_u(flow))
                    if float(np.dot(nrm, tb)) < 0:
                        nrm = -nrm
                    M = C + tb * rv["dist"]
                else:
                    M = C + nrm * rv["dist"]
                    self.notes.append("river not through (dist %.0f m): laid parallel to its flow on a "
                                      "seeded side" % rv["dist"])
                up, dn = M - _u(flow) * 2.2 * R, M + _u(flow) * 2.2 * R
                course = self._meander(up, dn, M, W, rng, amp=0.02, bend_cap=0.5 * (rv["dist"] - W / 2.0))
                form = "edge"
            elif self.arch in ("river_loop", "loop_city"):
                course = self._loop_course(flow, rng)
                form = "loop"
                if course is None:
                    # AFTER ARGON revC 8: a failed loop falls back to the river archetype of its kind
                    self.arch = "river_city" if self.kind == "City" else "bridge_town"
                    self.notes.append("river loop did not fit: %s instead" % self.arch.replace("_", " "))
            if rv["through"] and (self.arch not in ("river_loop", "loop_city") or course is None):
                cr = list(rv["cross"])
                tribs = []
                mains = rv.get("main")
                if mains is not None and len(mains) >= 2:
                    # setting v2: the river enters at its most upstream crossing and leaves at
                    # its most downstream; another river's crossings are its tributaries (a
                    # main crossing between the two is the river looping out and back: not drawn)
                    up_b, dn_b = mains[0][0], mains[-1][0]
                    tribs = list(rv.get("other") or [])
                    if len(mains) > 2:
                        self.notes.append("the river leaves and re-enters the map: %d crossings "
                                          "between its ends not drawn" % (len(mains) - 2))
                elif mains is not None and len(mains) == 1:
                    tribs = list(rv.get("other") or [])
                    if mains[0][1] < 0:
                        up_b, dn_b = mains[0][0], flow
                    else:
                        up_b, dn_b = (flow + 180.0) % 360, mains[0][0]
                    self.notes.append("river with one rim crossing: the other end laid along its flow")
                elif len(cr) >= 2:
                    dn_b = max(cr, key=lambda b: math.cos(math.radians(b - flow)))
                    cr.remove(dn_b)
                    up_b = max(cr, key=lambda b: math.cos(math.radians(b - flow - 180.0)))
                    cr.remove(up_b)
                    tribs = cr
                elif len(cr) == 1:
                    if math.cos(math.radians(cr[0] - flow)) > 0:
                        dn_b, up_b = cr[0], (flow + 180.0) % 360
                    else:
                        up_b, dn_b = cr[0], flow
                    self.notes.append("river with one rim crossing: the other end laid along its flow")
                else:
                    up_b, dn_b = (flow + 180.0) % 360, flow
                    self.notes.append("river through with no crossings: laid along its flow")
                P_up = self._rim(up_b, inset=-40.0)
                P_dn = self._rim(dn_b, inset=-40.0)
                mid = (P_up + P_dn) / 2.0
                toward = mid - C
                if np.hypot(*toward) < 1.0:
                    toward = _perp(P_dn - P_up)
                M = C + _unit(toward) * min(rv["dist"], 0.4 * R)
                form = "meander" if self.relief8 < 1.0 else ("gorge" if self.relief8 > 2.6 else "winding")
                amp = {"meander": 0.075, "winding": 0.045, "gorge": 0.02}[form]
                course = self._meander(P_up, P_dn, M, W, rng, amp=amp)
                for tb in tribs:
                    tc = self._trib_course(tb, course, rng)
                    if tc is not None:
                        # (R8) a river-rule river's tributary is another, lesser river: never past 24 m
                        tw = max(4.0, W * 0.3) if getattr(self, "river_rule", 0) < 2 else min(24.0, max(4.0, W * 0.3))
                        self.tribs.append({"line": tc, "W": tw, "bearing": tb})
            self.river = {"line": course, "W": W, "flow": flow, "form": form,
                          "through": rv["through"]}
        co = self.coast
        if co:
            rng = self._r("coast")
            u = _u(co["bearing"])
            t = _perp(u)
            D = co["dist"]
            ss = np.linspace(-2.2 * R, 2.2 * R, 160)
            amp = {"beach": 0.025, "shore": 0.05, "cliff": 0.045}.get(co["kind"], 0.04) * R
            ph = [rng.uniform(0, 6.283) for _ in range(3)]
            fr = [rng.uniform(0.8, 1.6), rng.uniform(2.2, 3.6), rng.uniform(5.0, 8.0)]
            off = (amp * np.sin(fr[0] * ss / R + ph[0]) + 0.5 * amp * np.sin(fr[1] * ss / R + ph[1])
                   + (0.35 if co["kind"] == "cliff" else 0.15) * amp * np.sin(fr[2] * ss / R + ph[2]))
            # a harbour cove for a port: the shore bends in where the quay stands
            q0 = float(np.dot(self.C - self.C, t))
            if self.arch in ("port_town", "port_city", "strand_village"):
                off = off + 0.10 * R * np.exp(-((ss - q0) / (0.22 * R)) ** 2)
            pts = C[None, :] + (D - off)[:, None] * u[None, :] + ss[:, None] * t[None, :]
            far = [C + u * 3.5 * R + t * 2.2 * R, C + u * 3.5 * R - t * 2.2 * R]
            sea = Polygon(list(map(tuple, pts)) + [tuple(far[0]), tuple(far[1])])
            if not sea.is_valid:
                sea = sea.buffer(0)
            sea = sea.intersection(self.mapbox.buffer(5.0))
            if not sea.is_empty:
                self.sea = sea
                cl = LineString(pts).intersection(self.mapbox)
                self.coast_pts = pts
                self.coastline = cl
                self.coast_u = u
        # polygons
        polys = []
        if self.river:
            ln = LineString(self.river["line"])
            self.river_poly = ln.buffer(self.river["W"] / 2.0, cap_style=2, join_style=1)
            polys.append(self.river_poly)
        else:
            self.river_poly = None
        self.water_main = unary_union(polys + ([self.sea] if self.sea is not None else []))
        if self.water_main.is_empty:
            self.water_main = None
        self._castle_water()     # (CT-Tw: channels only, appended to tribs; rule-2 seats; its own stream)
        if self.tribs:
            sp = [LineString(t["line"]).buffer(t["W"] / 2.0, cap_style=2) for t in self.tribs]
            self.streams = unary_union(sp)
            if self.water_main is not None:
                self.streams = self.streams.difference(self.water_main)
        else:
            self.streams = None
        if self.arch in ("river_loop", "loop_city") and not getattr(self, "loop", None):
            if self.kind == "City":
                self.arch = "river_city" if (self.river and self.river["through"]) else "cathedral_city"
            else:
                self.arch = "bridge_town" if (self.river and self.river["through"]) else "market_street"
            self._note_once("no river to loop: %s instead" % self.arch)
        allw = [g for g in (self.water_main, self.streams) if g is not None and not g.is_empty]
        self.water_all = unary_union(allw) if allw else None
        if self.water_all is not None:
            self.water_all = self.water_all.intersection(self.mapbox.buffer(2.0))
            shapely.prepare(self.water_all)

    def _meander(self, P0, P1, M, W, rng, amp, bend_cap=None):
        R = self.R
        ctrl = 2.0 * M - (P0 + P1) / 2.0
        t = np.linspace(0.0, 1.0, 140)[:, None]
        B = (1 - t) ** 2 * P0 + 2 * (1 - t) * t * ctrl + t ** 2 * P1
        tan = np.gradient(B, axis=0)
        tan = tan / np.maximum(1e-9, np.hypot(tan[:, 0], tan[:, 1]))[:, None]
        nrm = np.stack([-tan[:, 1], tan[:, 0]], axis=1)
        k1, k2 = rng.uniform(1.2, 2.2), rng.uniform(2.8, 4.2)
        if getattr(self, "river_rule", 0) >= 2:
            # (R8) a river-rule river bends as the old widest did (2.2 x its width threw a 110 m river ~240 m about
            # the map), and a river beside the place (not through) never bends more than half way to it: a lone
            # castle 97 m from a 65 m river stood in it
            a1 = max(amp * R, 2.2 * min(W, RIVER_VALLEY_W_MAX)) * rng.uniform(0.7, 1.0)
            if bend_cap is not None:
                a1 = min(a1, max(amp * R, bend_cap))
        else:
            a1 = max(amp * R, 2.2 * W) * rng.uniform(0.7, 1.0)
        a2 = a1 * rng.uniform(0.2, 0.4)
        tt = t[:, 0] - 0.5
        off = a1 * np.sin(2 * math.pi * k1 * tt) + a2 * np.sin(2 * math.pi * k2 * tt)
        return B + nrm * off[:, None]

    def _trib_course(self, b, course, rng, ends=None, via=None, amp=0.035):
        """A tributary from the rim at bearing b to the river `course`; (CT-Tw) or between two given `ends`,
        its middle passing through `via` (a channel round a castle's site), its wiggle amp x R."""
        if ends is None:
            P = self._rim(b, inset=-30.0)
            ln = LineString(course)
            s = ln.project(Point(P))
            s = min(max(s, 0.25 * ln.length), 0.75 * ln.length)
            Q = np.array(ln.interpolate(s).coords[0])
        else:
            P, Q = (np.asarray(e, dtype=float) for e in ends)
        if via is None:
            M = (P + Q) / 2.0 + _perp(_unit(Q - P)) * rng.uniform(-0.12, 0.12) * self.R
        else:
            M = 2.0 * np.asarray(via, dtype=float) - (P + Q) / 2.0
        t = np.linspace(0, 1, 60)[:, None]
        B = (1 - t) ** 2 * P + 2 * (1 - t) * t * M + t ** 2 * Q
        tan = np.gradient(B, axis=0)
        tan = tan / np.maximum(1e-9, np.hypot(tan[:, 0], tan[:, 1]))[:, None]
        nrm = np.stack([-tan[:, 1], tan[:, 0]], axis=1)
        k1, ph = rng.uniform(2.5, 4.5), rng.uniform(0, 6.283)
        off = amp * self.R * np.sin(2 * math.pi * k1 * t[:, 0] + ph) * np.sin(math.pi * t[:, 0])
        return B + nrm * off[:, None]

    def _castle_water(self):
        """(PLAN_CT D2, CT-Tw) A rule-2 seat's water defence on FLAT ground (the user: "on flat, the chances should
        be pretty high to use a water style defensive feature"): one roll at CASTLE_WATER_ODDS on its own stage
        stream, then channels appended to `tribs`, so the carve, stream_cells, water_all and the export are the
        existing code. Sited in the castle's band (the forge's bearing from C +- CASTLE_WATER_BAND), on the town's
        side of any main water, sized from a seeded member of the tier's pool (x 1.0..1.4, room for every turn, the
        bank margin), capped so castle_spot reads the site as a fed moat site:
        - a river by it: an ISLAND - a side channel leaves the river, rounds a tongue of its bank and comes back to
          a causeway on the town's side (two arms; the scorer needs an open approach, so never a full ring);
        - a low coast by it: a SPIT - a creek from the sea rounds a tongue of shore, open on its landward neck;
        - fen ground (the setting's `wetland`): a FEN ISLAND - one channel round 250-300 deg, a causeway side;
        - else (or where neither fits: `fell_back`): a MOATED SITE - a brook from the rim to the rim, passing the
          site's country side; the castle's own wet moat is its ring (D4). No mere: a trib has one width.
        The river's line and the coastline never move. self.castle_water {kind, site, r, open_deg, W, arch,
        fell_back}: castle_spot's one extra water candidate (_castle_spot). No marker: nothing drawn, no note."""
        self.castle_water = None
        cs = self.castle_st if not self.estate else self._estate_cs()
        if (cs is None or int(cs.get("fit_rule") or 0) < 2 or self.relief8 >= 1.0 or self.on_hills
                or self.arch in ("river_loop", "loop_city")):
            return                 # (only flat land: the land features are CT-T's; a loop is its own defence)
        rng = self._r("castle_water")
        if rng.random() >= CASTLE_WATER_ODDS:
            return
        from db import castle_spot as csp
        tier = int(cs.get("tier") or 2)
        pool = csp.pool(tier)
        arch = pool[int(rng.random() * len(pool)) % len(pool)]
        f, off0, dt = rng.uniform(1.0, 1.4), rng.uniform(-CASTLE_WATER_BAND, CASTLE_WATER_BAND), rng.uniform(0.0, 40.0)
        Wc, g, ring = rng.uniform(6.0, 10.0), rng.uniform(25.0, 40.0), rng.uniform(250.0, 300.0)
        a1, a2, va = rng.uniform(45.0, 75.0), rng.uniform(45.0, 75.0), [rng.uniform(0.95, 1.12) for _ in range(2)]
        C, S, c = self.C, float(self.size), max(4.0, self.size / 300.0)
        m, r_f, (ac, al) = csp.margin(c), csp.radius(tier, c), csp.ARCH_ROOM[arch]
        r_dry = min(0.5 * math.hypot(f * ac + 2.0 * m, f * al + 2.0 * m) + csp.BANK_MARGIN_M + c,
                    r_f + csp.MOAT_WATER_M - 3.0 * c)
        gm = float(cs.get("grounds_m") or 120.0)
        if cs["form"] == "estate":
            # (PLAN_ESTATES E1) no town: the site lies toward the road in, 0.3..0.9 of the way to the seat's margin
            rw, t0 = 0.0, cs["lim"] * (0.3 + 0.6 * dt / 40.0)
        else:
            rw = self._wall_reach()
            t0 = rw + 0.2 * gm if cs["form"] == "joined" else max(gm / 2.0 + 45.0, rw - gm / 2.0 - 25.0)
            if float(cs.get("dist") or 0.0) > 0.0:
                t0 = min(t0, max(float(cs["dist"]) / WORLD_PER_M, gm / 2.0 + 45.0))
            t0 += dt
        brg0 = float(cs["bearing_deg"])
        roads = [LineString([C, self._rim(e["bearing"], inset=1.0)]) for e in self.entries]
        old = unary_union([LineString(t["line"]).buffer(t["W"] / 2.0) for t in self.tribs]) if self.tribs else None
        wm = self.water_main
        low = self.sea is not None and self.coast["kind"] != "cliff"
        edge = max(r_dry + Wc + 8.0, 0.72 * gm + 12.0) if cs["form"] != "estate" else self.R - cs["lim"]

        def site_ok(K):
            if not (edge <= K[0] <= S - edge and edge <= K[1] <= S - edge):
                return False
            if any(r_.distance(Point(K)) < r_dry + Wc + 6.0 for r_ in roads):
                return False             # (a road in never crosses the site's water)
            disc = Point(K).buffer(r_dry - c)
            return not ((wm is not None and disc.intersects(wm)) or (old is not None and disc.intersects(old)))

        def arm(K, a, th0, span, end, k):
            # a channel from the opening's end at bearing th0 round `span` deg of K to `end`, at about radius a
            via = K + a * va[k] * _u(th0 + span / 2.0)
            return self._trib_course(None, None, rng, ends=(K + a * _u(th0), end), via=via, amp=0.012)

        def build(kind, K, a, bt):
            # -> the channel lines for a site at K, radius a, its opening toward bearing bt
            if kind == "moat":
                bk = _brg(*(K - C))
                bs = [bk - a1, bk + a2]
                for k in range(2):           # (the brook's rim ends keep off the roads in: no entry moves)
                    for _i in range(30):
                        if not any(_adiff(bs[k], e["bearing"]) < 8.0 for e in self.entries):
                            break
                        bs[k] += 6.0 * (1.0 if k else -1.0)
                ln = self._trib_course(None, None, rng, ends=(self._rim(bs[0], inset=-30.0),
                                                              self._rim(bs[1], inset=-30.0)),
                                       via=K + a * _u(bk), amp=0.012)
                return [ln] if LineString(ln).distance(Point(C)) >= rw else None
            if kind == "fen":
                h = (360.0 - ring) / 2.0
                A = arm(K, a, bt + h, 180.0 - h, K + a * _u(bt + 180.0), 0)
                B = arm(K, a, bt - h, -(180.0 - h), K + a * _u(bt + 180.0), 1)
                return [np.vstack([A, B[::-1][1:]])]
            mw = LineString(self.river["line"]) if kind == "island" else wm
            Bp = np.array(mw.interpolate(mw.project(Point(K))).coords[0]) if kind == "island" else None
            if Bp is None:
                q = shapely.ops.nearest_points(Point(K), wm)[1]
                Bp = K + _unit(np.array(q.coords[0]) - K) * (float(Point(K).distance(wm)) + 15.0)
            bw = _brg(*(Bp - K))
            if _adiff(bw, bt) < g + 30.0:
                return None
            out = []
            for k, sg in enumerate((1.0, -1.0)):
                span = ((bw - (bt + sg * g)) * sg) % 360.0
                if span >= 25.0:
                    out.append(arm(K, a, bt + sg * g, sg * span, Bp, k))
            return out or None

        kinds = ([("island", True)] if self.river_poly is not None else []) + ([("spit", True)] if low else [])
        kinds += [("fen" if self.st.get("wetland") else "moat", False)]
        offs = sorted(range(-int(CASTLE_WATER_BAND), int(CASTLE_WATER_BAND) + 1, 5), key=lambda o: (abs(o - off0), o))
        got = None
        for kind, shore in kinds:
            for o in offs:
                u = _u(brg0 + o)
                if shore:
                    K, q0 = None, C + u * 0.8 * t0      # (the town's own side: a river through C is crossed)
                    for r in np.arange(0.8 * t0, t0 + 260.0, c):
                        q = C + u * r
                        if wm.contains(Point(q0)) or (r > 0.8 * t0 and LineString([q0, q]).intersects(wm)):
                            break
                        if (self.river_poly if kind == "island" else self.sea).distance(Point(q)) <= r_dry:
                            K = q
                            break
                else:
                    K = C + u * t0
                if K is None or not site_ok(K):
                    continue
                bt = _brg(*(C - K))
                for sc in (1.0, 1.1, 1.2):
                    a = (r_dry + Wc / 2.0 + c) * sc
                    if a - Wc / 2.0 > r_f + csp.MOAT_WATER_M - c:
                        break            # (past the scorer's reach of a fed moat site)
                    lines = build(kind, K, a, bt)
                    if not lines:
                        continue
                    ch = unary_union([LineString(l).buffer(Wc / 2.0, cap_style=2) for l in lines])
                    way = LineString([K, K + _u(bt) * (r_f + csp.APPROACH_REACH_M + c)]).buffer(c)
                    if not (Point(K).buffer(r_dry - c).intersects(ch) or way.intersects(ch)
                            or ch.distance(Point(K)) > r_f + csp.MOAT_WATER_M - c):   # (a fed moat site)
                        got = (kind, K, bt, lines)
                        break
                if got:
                    break
            if got:
                break
        if got is None:
            self.notes.append("castle water: rolled, but no site in the band took it")
            return
        kind, K, bt, lines = got
        for ln in lines:
            self.tribs.append({"line": ln, "W": Wc, "bearing": None, "castle": kind})
        fell = kind in ("moat", "fen") and len(kinds) > 1
        self.castle_water = {"kind": kind, "site": [round(float(K[0]), 1), round(float(K[1]), 1)], "r": round(r_dry, 1),
                             "open_deg": round(bt, 1), "W": round(Wc, 1), "arch": arch, "fell_back": fell}
        self.notes.append("castle water: a %s at %.0f deg, %.0f m from the centre%s" % (
            {"island": "river island", "spit": "spit", "fen": "fen island", "moat": "moated site by a brook"}[kind],
            _brg(*(K - C)), float(np.hypot(*(K - C))), " (the river or shore took none: fell back)" if fell else ""))

    def _loop_course(self, flow, rng):
        R, C = self.R, self.C
        cr = list(self.rv["cross"])
        if len(cr) >= 2:
            dn_b = max(cr, key=lambda b: math.cos(math.radians(b - flow)))
            cr.remove(dn_b)
            up_b = max(cr, key=lambda b: math.cos(math.radians(b - flow - 180.0)))
        else:
            up_b, dn_b = (flow + 180.0) % 360, flow
        P_up, P_dn = self._rim(up_b, inset=-40.0), self._rim(dn_b, inset=-40.0)
        L = C.copy()
        # fix round C (item I): the peninsula is sized to the houses the place has (with its
        # spare plots and landmarks), not drawn larger than the roster can fill
        n_rows = sum(1 for b in self.roster if ROLE.get(b["sub"]) is None)
        n_lm = len(self.roster) - n_rows
        city = self.kind == "City"
        need = (n_rows * (1.0 + SPARE_FRAC[self.kind]) * (520.0 if city else 520.0)
                + n_lm * (950.0 if city else 750.0))
        # (plus the bank: half the river, and on hill ground the gorge's side, which is no plot)
        incised = self.on_hills or self.relief8 >= 2.2 or self.slope >= 0.13
        r_need = (1.1 * math.sqrt(need / math.pi) + self.rv["W"] * (0.75 if incised else 0.5)
                  + (22.0 if incised else 6.0))
        rl = float(min(230.0, max(95.0, min(0.42 * R, r_need))))
        if city:
            # AFTER ARGON revC 8: a city's peninsula must hold its close, its market and most of
            # its houses
            rl = float(min(350.0, max(170.0, min(0.42 * R, r_need))))
        # fix round C (the user, N3: "very unnatural"): a natural meander, not a circle on two
        # straight reaches. The course is SINE-GENERATED (the river's heading as a smooth function
        # of the distance along it, as real meanders are): a sinuous reach in, a foot bend, the
        # great bend round the peninsula (its curvature varying, leaning up- or downstream), a foot
        # bend out and a sinuous reach out, then laid from rim to rim. Lopsided by draw: the two
        # feet differ, the neck sits off the middle, one limb is longer. Own streams
        # ("loop_shape<k>"); the river stream keeps its old draws (alpha is still drawn).
        _alpha = rng.uniform(55.0, 75.0)
        D = float(np.hypot(*(P_dn - P_up)))
        ex = _unit(P_dn - P_up)
        ey = _perp(ex)
        W = self.rv["W"]
        ds = 4.0

        def shape(k):
            rs = self._r("loop_shape%d" % k)
            tame = max(0.4, 1.0 - 0.15 * k)
            side = rs.choice((1.0, -1.0))
            th1 = math.radians(rs.uniform(105.0, 135.0)) * tame
            th2 = math.radians(rs.uniform(105.0, 135.0)) * tame
            gam = rs.uniform(0.75, 1.35)                 # the bend leans up- or downstream
            Lb = rl * (th1 + th2) * rs.uniform(0.95, 1.1)
            f1, f2 = rs.uniform(0.6, 1.1) * rl, rs.uniform(0.6, 1.1) * rl
            wl1, wl2 = rs.uniform(220.0, 420.0), rs.uniform(220.0, 420.0)
            wa1, wa2 = math.radians(rs.uniform(6.0, 16.0)), math.radians(rs.uniform(6.0, 16.0))
            wp1, wp2 = rs.uniform(0, 6.283), rs.uniform(0, 6.283)
            share = rs.uniform(0.4, 0.6)

            def course(a1, a2):
                s0 = np.arange(0.0, a1, ds)
                t0 = wa1 * np.sin(2 * math.pi * s0 / wl1 + wp1) * _smooth01(0.0, 120.0, s0) \
                    * (1.0 - _smooth01(a1 - 120.0, a1, s0))
                s1 = np.arange(0.0, f1, ds) / f1
                t1 = th1 * _smooth01(0.0, 1.0, s1)
                s2 = np.arange(0.0, Lb, ds) / Lb
                t2 = th1 - (th1 + th2) * _smooth01(0.0, 1.0, s2 ** gam)
                s3 = np.arange(0.0, f2, ds) / f2
                t3 = -th2 * (1.0 - _smooth01(0.0, 1.0, s3))
                s4 = np.arange(0.0, a2, ds)
                t4 = wa2 * np.sin(2 * math.pi * s4 / wl2 + wp2) * _smooth01(0.0, 120.0, s4) \
                    * (1.0 - _smooth01(a2 - 120.0, a2, s4))
                th = np.concatenate([t0, t1, t2, t3, t4]) * side
                stp = np.stack([np.cos(th), np.sin(th)], axis=1) * ds
                P = np.vstack([[0.0, 0.0], np.cumsum(stp, axis=0)])
                i_b0 = len(t0) + len(t1)
                return P, i_b0, i_b0 + len(t2)

            rest = max(200.0, D - 2.0 * rl)
            a1, a2 = rest * share, rest * (1.0 - share)
            for _it in range(4):
                P, ib0, ib1 = course(max(60.0, a1), max(60.0, a2))
                ch = float(np.hypot(*(P[-1] - P[0])))
                a1 += (D - ch) * share
                a2 += (D - ch) * (1.0 - share)
            if a1 < 60.0 or a2 < 60.0:
                return None
            # laid from P_up to P_dn (a rotation and a scale near 1)
            v = P[-1] - P[0]
            sc = D / max(1.0, float(np.hypot(*v)))
            ang = math.atan2(v[1], v[0])
            ca, sa = math.cos(-ang), math.sin(-ang)
            Q = P @ np.array([[ca, sa], [-sa, ca]]) * sc
            pts = P_up[None, :] + Q[:, 0:1] * ex[None, :] + Q[:, 1:2] * ey[None, :]
            if not LineString(pts).is_simple:
                return None
            # the neck: the nearest pair across the foot bends
            ia = np.arange(max(0, ib0 - int(f1 / ds)), min(len(pts), ib0 + int(0.25 * Lb / ds)))
            ib = np.arange(max(0, ib1 - int(0.25 * Lb / ds)), min(len(pts), ib1 + int(f2 / ds)))
            dd = np.hypot(pts[ia][:, None, 0] - pts[ib][None, :, 0], pts[ia][:, None, 1] - pts[ib][None, :, 1])
            ka, kb = np.unravel_index(int(np.argmin(dd)), dd.shape)
            # (an incised neck keeps a plateau between its two gorges: the road crosses it on the
            # level, Bern's neck - not down one gorge side and up the other)
            neck_min = W + 40.0 + ((2.6 * (0.25 * W + 16.0)) if incised else 0.0)
            if float(dd[ka, kb]) < neck_min:
                return None
            i0, i1 = int(ia[ka]), int(ib[kb])
            body = Polygon(pts[i0:i1 + 1])
            if not body.is_valid or body.area < 0.5 * math.pi * rl * rl:
                return None
            if not box(60.0, 60.0, self.size - 60.0, self.size - 60.0).contains(body):
                return None
            return pts, body, pts[i0], pts[i1]

        got = None
        for k in range(6):
            got = shape(k)
            if got is not None:
                break
        if got is None:
            return None
        pts, body, A, B = got
        thn = _brg(*((A + B) / 2.0 - np.array(body.centroid.coords[0])))
        neck_mid = (A + B) / 2.0
        Lc = np.array(body.centroid.coords[0])
        bc = np.asarray(body.exterior.coords)
        tip = bc[int(np.argmax(np.hypot(bc[:, 0] - neck_mid[0], bc[:, 1] - neck_mid[1])))]
        self.loop = {"centre": Lc, "r": float(math.sqrt(body.area / math.pi)), "neck": neck_mid, "a": A, "b": B, "tip": tip,
                     "neck_bearing": thn}
        return pts

    # ------------------------------------------------------------------------------------
    # 3b. NUCLEUS, TERRAIN, GRID
    # ------------------------------------------------------------------------------------
    def bank_side(self, p):
        """+1 / -1: which side of the river a point lies (0 if no river)."""
        if not self.river:
            return 0
        ln = LineString(self.river["line"])
        s = ln.project(Point(p))
        a = np.array(ln.interpolate(max(0.0, s - 2)).coords[0])
        b = np.array(ln.interpolate(min(ln.length, s + 2)).coords[0])
        t = b - a
        q = np.asarray(p) - a
        return 1 if (t[0] * q[1] - t[1] * q[0]) > 0 else -1

    def entry_points(self):
        for e in self.entries:
            b = e["bearing"]
            p = self._rim(b, inset=1.0)
            # (R8) beside a river-rule river the road comes in clear of its bank by a quarter of its width (a wide
            # river's bank at 8 m left a road end in the map's corner, cut off: Over Ledleigh, Oulland)
            clr = 8.0 if getattr(self, "river_rule", 0) < 2 or self.river is None else 8.0 + 0.25 * self.river["W"]
            if self.water_all is not None and self.water_all.buffer(clr - 2.0).contains(Point(p)):
                best = None
                for k in range(1, 61 if clr == 8.0 else 121):     # (R8: searched to 60 deg)
                    for sg in (1, -1):
                        bb = (b + sg * k * 0.5) % 360
                        q = self._rim(bb, inset=1.0)
                        if not self.water_all.buffer(clr).contains(Point(q)):
                            best = (bb, q)
                            break
                    if best:
                        break
                if best:
                    e["shift"] = round(_adiff(best[0], b), 1)
                    p = best[1]
                    self.notes.append("entry %.0f lay in the water: moved %.1f deg along the rim"
                                      % (b, e["shift"]))
            e["pt"] = p
            e["bank"] = self.bank_side(p)
        self._crossing_archetype_check()

    def _crossing_archetype_check(self):
        """Fix round C (the user, N7: "Bridge town? But I don't see a bridge?"): a place is dealt
        a crossing archetype (bridge town, ford or ferry village, river city) only when its roads
        come from BOTH banks - a river every road stays one side of is crossed by nothing. Else the
        archetype is dealt again from the site's other fits (own stream: 'archetype_nocross')."""
        A = self.arch
        if A not in ("bridge_town", "ford_village", "ferry_village", "river_city") or not self.river:
            return
        if getattr(self, "force_arch", None) == A:
            return                      # (a bench/probe forcing it keeps it, as it always did)
        banks = {e.get("bank") for e in self.entries}
        if 1 in banks and -1 in banks:
            return
        rng = self._r("archetype_nocross")
        crossing = ("bridge_town", "ford_village", "ferry_village", "river_city")
        if self.kind == "City":
            hills = self.on_hills or self.relief8 >= 2.2
            new = "hill_city" if hills else "cathedral_city"
        else:
            pool = [a for a in self.arch_fits if a not in crossing and a not in ("river_loop", "loop_city")]
            if not pool:
                pool = ["street_village"] if self.kind == "Village" else ["market_street"]
            new = pool[int(rng.random() * len(pool)) % len(pool)]
        self.notes.append("every road comes from one bank: no crossing, so a %s rather than a %s"
                          % (new.replace("_", " "), A.replace("_", " ")))
        self.arch = new

    def choose_nucleus(self):
        R, C = self.R, self.C
        rng = self._r("nucleus")
        A = self.arch
        self.castle = None
        self.crossing_site = None
        self.crossing_sites = []
        N = C.copy()
        if self.river and self.river["through"]:
            ln = LineString(self.river["line"])
            s = ln.project(Point(C))
            X = np.array(ln.interpolate(s).coords[0])
            a = np.array(ln.interpolate(max(0, s - 6)).coords[0])
            b = np.array(ln.interpolate(min(ln.length, s + 6)).coords[0])
            nrm = _unit(_perp(b - a))
            banks = [e["bank"] for e in self.entries]
            both = (1 in banks) and (-1 in banks)
            if A in ("river_loop", "loop_city"):
                # the crossing: from the peninsula to the far side, opposite the neck
                L = self.loop["centre"]
                far = L - _unit(self.loop["neck"] - L) * self.loop["r"]
                if self.loop.get("tip") is not None:
                    far = np.asarray(self.loop["tip"], dtype=float)   # (fix round C: a lopsided bend's real tip)
                s = ln.project(Point(far))
                X = np.array(ln.interpolate(s).coords[0])
                a = np.array(ln.interpolate(max(0, s - 6)).coords[0])
                b = np.array(ln.interpolate(min(ln.length, s + 6)).coords[0])
                nrm = _unit(_perp(b - a))
                both = True
            if both or A in ("bridge_town", "ford_village", "ferry_village", "river_city"):
                self.crossing_site = (X, nrm)
                self.crossing_sites = [(X, nrm)]
            if A == "loop_city":
                # AFTER ARGON revC 8: a loop city may have a second bridge, on a side arm of the
                # loop, toward the outer bank that holds more roads (a list of crossing sites, so
                # the second is not dropped as "a route crossed water outside the crossing")
                L = self.loop["centre"]
                u = _unit(self.loop["neck"] - L)
                sides = []
                for sg in (1.0, -1.0):
                    dirn = _perp(u) * sg
                    cntr = sum(1 + CLASS_RANK.get(e["cls"], 0) for e in self.entries
                               if float(np.dot(e["pt"] - L, dirn)) > 0.3 * self.R
                               and e["bank"] != self.bank_side(L))
                    sides.append((cntr, sg))
                pick2 = max(sides)[1] if sides[0][0] != sides[1][0] else self._r("loop2").choice((1.0, -1.0))
                far2 = L + _perp(u) * pick2 * self.loop["r"] - u * 0.15 * self.loop["r"]
                s2 = ln.project(Point(far2))
                X2 = np.array(ln.interpolate(s2).coords[0])
                a2 = np.array(ln.interpolate(max(0, s2 - 6)).coords[0])
                b2 = np.array(ln.interpolate(min(ln.length, s2 + 6)).coords[0])
                self.crossing_sites.append((X2, _unit(_perp(b2 - a2))))
            if A in ("bridge_town", "ford_village", "ferry_village", "river_city"):
                cnt = {1: 0, -1: 0}
                for e in self.entries:
                    cnt[e["bank"]] = cnt.get(e["bank"], 0) + CLASS_RANK.get(e["cls"], 0) + 1
                side_c = self.bank_side(C)
                pick = 1 if cnt[1] > cnt[-1] else (-1 if cnt[-1] > cnt[1] else side_c)
                # nrm points to which bank?
                probe = X + nrm * (self.river["W"] / 2 + 10)
                sgn = 1.0 if self.bank_side(probe) == pick else -1.0
                N = X + nrm * sgn * (self.river["W"] / 2.0 + {"Village": 33.0, "Town": 43.0,
                                                               "City": 58.0}[self.kind])
            elif A in ("river_loop", "loop_city"):
                N = self.loop["centre"].copy()
        if A in ("port_town", "port_city", "strand_village") and self.coastline is not None:
            u = self.coast_u
            q = self._shore_point(C)
            N = q - u * {"Village": 40.0, "Town": 52.0, "City": 64.0}[self.kind]
            self.quay_pt = q
        if A == "castle_gate" and self.castle_st is None:
            thk = None
            for e in self.entries:
                if e.get("seat_fort"):
                    thk = e["bearing"]
            if thk is None and self.aspect is not None and self.slope > 0.03:
                thk = (float(self.aspect) + 180.0) % 360
                self.notes.append("castle direction unknown (no is_seat_fort): uphill")
            if thk is None:
                bs = sorted(e["bearing"] for e in self.entries)
                gaps = [((bs[(k + 1) % len(bs)] - bs[k]) % 360 or 360, bs[k]) for k in range(len(bs))]
                g, b0 = max(gaps)
                thk = (b0 + g / 2.0) % 360
                self.notes.append("castle direction unknown (no is_seat_fort): the widest gap "
                                  "between roads")
            K = C + _u(thk) * 0.42 * R
            if self.water_all is not None and self.water_all.buffer(80).contains(Point(K)):
                K = C + _u(thk) * 0.25 * R
            d = _unit(C - K)
            N = K + d * 120.0
            self.castle = {"centre": K, "toward": d, "bearing": thk}
        if A == "crag_town" or A == "hill_city":
            N = C + _u(rng.uniform(0, 360)) * 0.06 * R
            if self.river and self.river["through"]:
                # PLAN_C C1: the rock stands BESIDE the river, its cliff above the water (a
                # ridge laid across the river was cut in two by its gorge)
                ln = LineString(self.river["line"])
                s = ln.project(Point(C))
                X = np.array(ln.interpolate(s).coords[0])
                a = np.array(ln.interpolate(max(0, s - 6)).coords[0])
                b = np.array(ln.interpolate(min(ln.length, s + 6)).coords[0])
                nrm = _unit(_perp(b - a))
                cnt = {1: 0, -1: 0}
                for e in self.entries:
                    cnt[e["bank"]] = cnt.get(e["bank"], 0) + CLASS_RANK.get(e["cls"], 0) + 1
                pick = 1 if cnt[1] >= cnt[-1] else -1
                probe = X + nrm * (self.river["W"] / 2 + 10)
                sgn = 1.0 if self.bank_side(probe) == pick else -1.0
                N = X + nrm * sgn * (self.river["W"] / 2.0 + (190.0 if self.kind == "City" else 120.0))
            self.crag = {"centre": N.copy(), "cliff": rng.uniform(0, 360),
                         "r": float(min(260.0, max(120.0, 0.3 * R)))}
        else:
            self.crag = None
        N = self._dry_nucleus(N)
        if self.castle_st is not None:
            N = self.place_castle(N)
        self.N = N

    def _wall_reach(self):
        """The town wall's nominal radius (m) from its plot count (_walls; the castle's place)."""
        n_plots = sum(1 for b in self.roster if ROLE.get(b["sub"]) is None) + 20
        frac = 0.7 if self.kind == "City" else 0.6
        area = n_plots * frac * (1150.0 if self.kind == "City" else 900.0)
        rw = math.sqrt(area / math.pi)
        return float(min(max(rw, 120.0 if self.kind != "City" else 165.0), 0.62 * self.R))

    def _castle_shadow(self, K, d, size):
        """A joined castle's country side (D16): the strip behind it to the map's edge."""
        return _rect(*(K - d * (self.R + size / 2.0)), size + 12.0, 2.0 * self.R + size,
                     _angle_for(_perp(d))).intersection(self.mapbox)

    def _rim_shift(self, b0, sh8, wet8, ok=None):
        """(P4a fix F5; fix round 2, G6: the whole circle searched) the rim point nearest bearing
        b0 clear of `sh8` and `wet8` (and passing `ok`): (bearing, point), or None."""
        for k in range(1, 361):
            for sg in (1.0, -1.0):
                b = (b0 + sg * k * 0.5) % 360.0
                q = self._rim(b, inset=1.0)
                if (not sh8.contains(Point(q)) and (wet8 is None or not wet8.contains(Point(q)))
                        and (ok is None or ok(q))):
                    return b, q
        return None

    def _entries_reach(self, N, poly, d, half, joined, want_fn=False, K=None):
        """(P4a fix F5) every road in still reaches the nucleus over land past a castle at `poly`
        (and a joined castle's country strip): a 10 m grid, the river crossed only at the
        crossing sites. (Fix round 2, G3) the castle's block is never a pardon: a nucleus on it,
        or an entry in it, does not reach - save an entry in a joined castle's country strip
        that a rim point round it (where it moves) reaches. want_fn: also the reach test."""
        K = np.array(poly.centroid.coords[0]) if K is None else K     # (a fitted reserve: its own K)
        blk = poly.buffer(25.0)          # (the castle block, 10 m, and room for a street)
        shadow = None
        if joined:
            shadow = self._castle_shadow(K, d, 2.0 * half)
            blk = unary_union([blk, shadow.buffer(25.0)])
        wm = None
        if self.water_main is not None:
            wm = self.water_main
            for X, nrm in self.crossing_sites or []:
                r_ = self.river["W"] / 2.0 + 20.0
                wm = wm.difference(LineString([X - nrm * r_, X + nrm * r_]).buffer(12.0))
        g = np.arange(5.0, self.size, 10.0)
        GX, GZ = np.meshgrid(g, g)

        def labels(geom):
            if geom is None:
                return np.ones(GX.shape, dtype=int)
            return ndimage.label(~shapely.contains_xy(geom, GX.ravel(), GZ.ravel()).reshape(GX.shape))[0]

        def cell(lab, p):
            return lab[min(max(int(p[1] // 10.0), 0), len(g) - 1), min(max(int(p[0] // 10.0), 0), len(g) - 1)]
        lab0 = labels(wm)          # (an entry the river already cuts off is not the castle's doing)
        lab = labels(blk if wm is None else unary_union([blk, wm]))
        n0, m0 = cell(lab, N), cell(lab0, N)

        def reach(q):
            return n0 != 0 and cell(lab, q) == n0
        ok = n0 != 0
        if ok and shadow is not None:
            sh8 = unary_union([poly, shadow]).buffer(16.0)
            wet8 = self.water_all.buffer(8.0) if self.water_all is not None else None
        for e in self.entries if ok else ():
            if cell(lab0, e["pt"]) != m0 or reach(e["pt"]):
                continue
            if not (shadow is not None and shadow.buffer(6.0).contains(Point(e["pt"]))
                    and self._rim_shift(_brg(*(np.asarray(e["pt"], dtype=float) - self.C)), sh8, wet8,
                                        reach) is not None):
                ok = False
                break
        return (ok, reach) if want_fn else ok

    def _castle_ground(self, K, d, half, poly=None, F=None):
        """(P4a fix round 3) how the NATURAL ground (self._h_natural, before any terrace) takes a
        castle at K facing d: 0 the high ground and a gentle way down (or level) to the town, 1 the
        high ground but a steep way (the street switches back), 2 sunk under the ground toward its
        town (its gate face, or the ground within CASTLE_HIGH_WAY of it, or the town's heart more
        than CASTLE_HIGH_RISE above its level, castle["z"]) or natural rock at
        the gate."""
        c, hN = self.c, self._h_natural

        def H(p):
            p = np.asarray(p, dtype=float).reshape(-1, 2)
            return ndimage.map_coordinates(hN, [p[:, 1] / c, p[:, 0] / c], order=1, mode="nearest")
        pn = _perp(d)
        if poly is None:
            uu, tt = np.meshgrid(np.linspace(-half + 4.0, half - 4.0, 9), np.linspace(-half + 4.0, half - 4.0, 9))
            hin = H(K + np.outer(uu.ravel(), d) + np.outer(tt.ravel(), pn))
            fr = uu.ravel() > half - 40.0
            F = K + d * half
        else:
            # (PLAN_FIT D3) a fitted castle: its reserve's own ground, the face at its real gate F
            x0, y0, x1, y1 = poly.bounds
            P = np.stack([a.ravel() for a in np.meshgrid(np.arange(x0 + 2.0, x1, 4.0), np.arange(y0 + 2.0, y1, 4.0))], 1)
            P = P[shapely.contains_xy(poly, P[:, 0], P[:, 1])] if len(P) else P
            P = P if len(P) else np.asarray(K, dtype=float).reshape(1, 2)
            hin, fr = H(P), (P - F) @ d > -40.0
        z0 = float(np.median(hin))
        if fr.any():
            z0 = 0.5 * (z0 + float(np.median(hin[fr])))
        zf = float(np.median(H(F + np.outer(np.linspace(-CASTLE_RAMP_HW, CASTLE_RAMP_HW, 5), pn))))
        if zf - z0 > CASTLE_HIGH_RISE:
            return 2          # (its own ground below its gate face: a castle sunk under its town)
        z0 = max(z0, zf)
        s = np.arange(0.0, CASTLE_HIGH_WAY + 0.1, 4.0)
        way = F + np.outer(s, d)
        hw = H(way)
        if self._g_natural is None:
            gy, gx = np.gradient(hN, c)
            self._g_natural = np.hypot(gx, gy)
        gw = ndimage.map_coordinates(self._g_natural, [way[:, 1] / c, way[:, 0] / c], order=1, mode="nearest")
        if (max(float(hw.max()), float(H(self.N)[0])) - z0 > CASTLE_HIGH_RISE
                or float(gw[s <= 30.0].max()) > SCARP_GRADE):
            return 2          # (under its town's ground, the gate way or the heart higher; or rock)
        return 0 if (z0 - float(hw[-1])) / CASTLE_HIGH_WAY <= ROAD_CART_GRADE and float(gw.max()) <= HOUSE_MAX_GRADE else 1

    def _castle_spot(self, N, cs, t0, brg0, ok):
        """(PLAN_CT D1, CT-1) A rule-2 seat's spot: castle_spot's scorer on this plan's NATURAL ground (its
        measures read now, nothing set on the plan, no rng drawn) - the best named defensible place in reach
        whose town tests pass (`ok`, place_castle's; off the roads in first), else BY THE TOWN on the old t0
        ring toward the forge's bearing (the same order). A stamped spot is never searched again. ->
        ((bearing, K, d, poly), spot), or None (nothing at all: the march). The candidate table stays on the
        plan (castle_spot_rows)."""
        from db import castle_spot as csp
        rw, st = self._wall_reach(), cs.get("spot")
        if isinstance(st, dict) and st.get("k"):
            K = np.asarray(st["k"], dtype=float)
            _why, d, poly = ok(K, st, False)
            return (_brg(*(K - self.C)), K, d, poly), st
        G = csp.Ground(self, self._ground_measures(self._h_natural))
        tier, fid = int(cs.get("tier") or 2), str(cs.get("fort_id") or "")
        reach = rw if cs["form"] == "citadel" else rw + csp.REGION_M.get(self.kind, 300.0)
        cw = getattr(self, "castle_water", None)          # (CT-Tw's seeded water site, once it lands)
        cf = getattr(self, "castle_feature", None)        # (CT-T's seeded land site: a crown or a brink)
        extra = ([cw["site"]] if cw else []) + ([(cf["source"], cf["site"])] if cf else [])
        rows = csp.search(G, N, brg0, tier, fid, reach, rw, extra=extra)

        def first(rs_, strict):
            for row in rs_:
                if row["reject"] is None or (not strict and row["reject"] == "on a road in"):
                    why, d, poly = ok(np.asarray(row["k"], dtype=float), row, strict)
                    if why is None:
                        row["reject"] = None
                        return row, d, poly
                    row["reject"] = why
            return None
        got = first(rows, True) or first(rows, False)
        if got is None:
            town = csp.by_town(G, N, brg0, tier, t0)
            rows += town
            got = first(town, True) or first(town, False)
        self.castle_spot_rows = rows
        if got is None:
            self.notes.append("the castle's spot: no named place and no ground by the town; the march")
            return None
        row, d, poly = got
        spot = csp.spot(G, row, rw)
        self.notes.append("the castle's spot: %s (%s), %.0f m from the nucleus, %s"
                          % (row["source"], row["kind"], row["dist_m"], spot["stand"]))
        K = np.asarray(row["k"], dtype=float)
        return (_brg(*(K - self.C)), K, d, poly), spot

    def place_castle(self, N):
        """P4a: the REAL castle (setting['castle']) in any archetype, at its true bearing from the
        town. JOINED: at the town's edge (its centre a fifth of its grounds past the wall's
        nominal reach, so the curtain meets it), its country side kept open (the `shadow`: no
        street, row or entry behind it, D16). CITADEL: inside the enclosure, which wraps it.
        The grounds are the forge's reservation (grounds_m square), turned so the gate faces the
        town; moved along its bearing, or turned up to 90 degrees, when water or the map's edge is
        in the way. Returns the nucleus (moved off the castle only if it lay on it)."""
        cs = self.castle_st
        size = float(cs.get("grounds_m") or 120.0)
        half = hx = size / 2.0
        cf = _castle_fit(cs)
        if cf is not None:
            # (PLAN_FIT D3) the castle's REAL enclosure (castle_envelope.castle_fit, relative to K, compass-aligned:
            # never turned) for the square: its gate already faces facing_deg, so d is fixed; the square's sizes
            # become the reserve's extents (size its depth along d, half its largest reach from K, hx across d)
            fdeg = float(cf["facing_deg"])
            dg, fg, fa = _u(fdeg), np.asarray(cf["gate"], dtype=float), np.asarray(cf["approach"], dtype=float)
            # (the reserve is simplified 0.5 m: its own ward and towers unioned back, so no stone pokes out of it)
            R0 = unary_union([_fit_geom(list(cf["reserve"]) + list(cf.get("ward") or []))]
                             + [Point(x, z).buffer(w / 2.0) for x, z, w in cf.get("towers") or []])
            rv = np.array([q for g in _polys_of(R0) for q in g.exterior.coords])
            ed, et = rv @ dg, np.abs(rv @ _perp(dg))
            size, half, hx = float(ed.max() - ed.min()), float(max(np.abs(ed).max(), et.max())), float(et.max())

        def shape(K, d):
            # the castle's block at K: (the gate's way, its polygon)
            if cf is not None:
                return dg, affinity.translate(R0, float(K[0]), float(K[1]))
            return d, _rect(K[0], K[1], size, size, _angle_for(_perp(d)))
        brg0 = float(cs["bearing_deg"])
        true_m = float(cs.get("dist") or 0.0) / WORLD_PER_M
        rw = self._wall_reach()
        joined = cs["form"] == "joined"
        t0 = rw + 0.2 * size if joined else max(half + 45.0, rw - half - 25.0)
        if true_m > 0.0:
            t0 = min(t0, max(true_m, half + 45.0))
        fit = self.inner_box.buffer(-8.0)
        wet = self.water_all.buffer(CASTLE_TERRACE_APRON + 6.0) if self.water_all is not None else None
        pick = None
        # (fix round 3) the castle takes the high ground: the natural ground is built now (only a
        # plan with a real castle: no draw moves, each stage keeps its own rng) and build_terrain
        # keeps it; the provisional nucleus stands where the landform is laid round it
        self.N = N
        self._h_natural, self._g_natural = self._natural_terrain(), None
        rank = {}

        def ground(K, d):
            k_ = (round(float(K[0]), 2), round(float(K[1]), 2), round(float(d[0]), 4))
            if k_ not in rank:
                rank[k_] = (self._castle_ground(K, d, half) if cf is None
                            else self._castle_ground(K, d, half, shape(K, d)[1], K + fg))
            return rank[k_]

        def ray(b, r):
            # on the ray from the map's centre (the town's place in the world) at bearing b, the
            # point r from the nucleus (the far one), or the ray's nearest approach to it
            u = _u(b)
            a = float(np.dot(u, N - self.C))
            disc = a * a - (float(np.dot(N - self.C, N - self.C)) - r * r)
            t = a + math.sqrt(disc) if disc >= 0.0 else a
            return self.C + u * t if t > 1.0 else None     # (fix: never the map's centre itself)

        # (P4a fix F1) on a shore the town is the strip between the quay and the land: a castle
        # dead behind the quay's nucleus (within 60 deg of straight inland) takes that strip's
        # depth, so it is first sought on a FLANK, along the shore beside the town; and anywhere
        # it is first sought off the roads in (the line from the nucleus to each entry), so it
        # never stands across a king's road the town grows along
        inland = -self.coast_u if (getattr(self, "quay_pt", None) is not None
                                   and getattr(self, "coast_u", None) is not None) else None
        ways = [LineString([N, e["pt"]]) for e in self.entries if float(np.hypot(*(e["pt"] - N))) > 1.0]
        # (relaxed in turn: off the roads first, then the flank, then the river's side; every
        # road in still reaching the town goes last)
        levels = [(fl, rd, True, True) for fl in ((True, False) if inland is not None else (False,))
                  for rd in (True, False)] + [(False, False, False, True), (False, False, False, False)]
        # (fix round 3) the high ground with a gentle way first, then the high ground, then any
        # ground - each over every level that keeps the roads in reaching the town
        levels = ([lv + (0,) for lv in levels if lv[3]] + [lv + (1,) for lv in levels if lv[3]]
                  + [lv + (2,) for lv in levels])
        # (PLAN_FIT D3) a fitted castle: first every level with its gate facing the town (the nucleus within
        # CASTLE_FIT_TURN_DEG of its fixed way, seen from K + gate), then without (the gate street wraps round)
        levels = [lv + (fc_,) for fc_ in ((True, False) if cf is not None else (False,)) for lv in levels]

        def town_ok(K, row, strict=True):
            # (PLAN_CT CT-1) the town's own tests on a scored spot: on the town's bank, not dead behind a quay,
            # off the roads in (strict), its block inside the map, every road in still reaching the nucleus
            d, poly = shape(K, _u(float(row["approach_deg"])))
            if self.water_main is not None and LineString([N, K]).intersects(self.water_main):
                return "across the water", d, poly
            if inland is not None and float(np.dot(-_unit(N - K), inland)) > 0.5:
                return "behind the quay", d, poly
            if strict and any(w_.distance(Point(K)) < float(row.get("r_m") or 0.0) + 12.0 for w_ in ways):
                return "on a road in", d, poly
            if not fit.contains(poly):
                return "off the map", d, poly
            if not self._entries_reach(N, poly, d, hx, joined, K=K if cf is not None else None):
                return "cuts a road off", d, poly
            return None, d, poly
        spot = None
        if int(cs.get("fit_rule") or 0) >= 2:
            # (PLAN_CT D1) a rule-2 seat takes the scorer's spot (it reads, never draws); the march only if none
            got = self._castle_spot(N, cs, t0, brg0, town_ok)
            if got is not None:
                pick, spot = got
        for flank, roads, dry, reach, high, face in (levels if pick is None else ()):
            if not dry and not joined:
                continue      # (fix round 2, G4: a citadel always stands on the town's bank)
            for off in [0.0] + [s * a for a in range(10, 100, 10) for s in (1.0, -1.0)]:
                for f in (1.0, 0.85, 0.7, 1.2, 0.55, 1.4, 0.4, 0.25):
                    b = (brg0 + off) % 360.0
                    K = ray(b, t0 * f)
                    if K is None:
                        continue
                    d = _unit(N - K)
                    if flank and float(np.dot(-d, inland)) > 0.5:
                        continue
                    if face and _adiff(_brg(*(N - K - fg)), fdeg) > CASTLE_FIT_TURN_DEG:
                        continue
                    d, poly = shape(K, d)
                    if roads and any(w_.distance(poly) < 12.0 for w_ in ways):
                        continue
                    if dry and self.water_main is not None and LineString([N, K]).intersects(self.water_main):
                        continue     # (and on the town's side of the river: its wall can reach it)
                    if fit.contains(poly) and (wet is None or not wet.intersects(poly)):
                        if high < 2 and ground(K, d) > high:
                            continue
                        if reach and not self._entries_reach(N, poly, d, hx, joined, K=K if cf else None):
                            continue
                        pick = (b, K, d, poly)
                        break
                if pick:
                    break
            if pick:
                break
        if pick is None:
            # no clear ground near its bearing (a loop, a crowded shore): the clear spot nearest it
            want = ray(brg0, t0)
            if want is None:
                want = self.C + _u(brg0) * t0
            best = None
            # (fix round 2, G3: past the turn cap only on dry ground, before any fallback into water)
            for cap in (CASTLE_TURN_CAP, 180.0):
                for x in np.arange(half + 12.0, self.size - half - 12.0, 20.0):
                    for z in np.arange(half + 12.0, self.size - half - 12.0, 20.0):
                        K = np.array([x, z])
                        dd = float(np.hypot(*(K - want)))
                        if (best is not None and dd >= best[0]) or float(np.hypot(*(K - N))) < half + 45.0:
                            continue
                        if _adiff(_brg(*(K - self.C)), brg0) > cap:
                            continue     # (P4a fix F9: never on the far side of the town from its fort)
                        if (not joined and self.water_main is not None
                                and LineString([N, K]).intersects(self.water_main)):
                            continue     # (G4: a citadel on the town's bank)
                        d, poly = shape(K, _unit(N - K))
                        if fit.contains(poly) and (wet is None or not wet.intersects(poly)):
                            dd += 1e5 * ground(K, d)      # (fix round 3: the high ground first)
                            if best is None or dd < best[0]:
                                best = (dd, (_brg(*(K - self.C)), K, d, poly))
                if best is not None:
                    if cap > CASTLE_TURN_CAP:
                        self.notes.append("the castle grounds found dry ground only past the turn cap")
                    break
            if best is None:
                K = ray(brg0, 0.5 * t0)
                if K is None:
                    K = self.C + _u(brg0) * 0.5 * t0
                best = (0.0, (brg0, K) + shape(K, _unit(N - K)))
            pick = best[1]
            self.notes.append("the castle grounds found no clear ground by its bearing: the nearest")
        b, K, d, poly = pick
        if ground(K, d) == 2:
            self.notes.append("the castle found no high ground by its bearing: the best-ranked spot")
        if abs(_adiff(b, brg0)) > 0.05:
            self.notes.append("the castle turned %.0f deg off its bearing (water or the map edge)"
                              % _adiff(b, brg0))
        if cf is not None and _adiff(_brg(*(N - K - fg)), fdeg) > CASTLE_FIT_TURN_DEG:
            self.notes.append("the castle's gate faces %.0f deg off its town: the gate street wraps round"
                              % _adiff(_brg(*(N - K - fg)), fdeg))
        keep = poly
        shadow = back = None
        roads_out, roads_out_ids = [], []
        if joined and (spot is None or spot.get("stand") != "inside"):
            # (CT-5) a rule-2 castle INSIDE the town's reach has town all round it: no country strip behind it
            # D16: the country side behind the castle stays open to the map's edge
            ang = _angle_for(_perp(d))
            shadow = self._castle_shadow(K, d, 2.0 * hx)
            if cf is None:
                back = _rect(*(K - d * (self.R + half)), size, 2.0 * self.R + size, ang)
            else:
                # (PLAN_FIT D3) the ward's own width across d, from behind the ward to the map's edge
                wv = np.array([q for g in _polys_of(_fit_geom(cf["ward"])) for q in g.exterior.coords])
                wb, ww = float(max(0.0, -(wv @ d).min())), 2.0 * float(np.abs(wv @ _perp(d)).max())
                back = _rect(*(K - d * (wb + self.R)), ww, 2.0 * self.R, ang)
            keep = unary_union([poly, shadow])
            # (P4a fix F5) a road from the country behind the castle comes round its outer side:
            # its rim entry moves along the rim past the castle's country strip (as an entry in
            # the water does), so the road still reaches the town (fix round 2, G3: a rim point
            # the town is reached from); dropped (it ends at the gate) if no such rim is left
            sh8 = keep.buffer(16.0)      # (clear of the castle's block, keepout + 10 m)
            wet8 = self.water_all.buffer(8.0) if self.water_all is not None else None
            _ok, reach = self._entries_reach(N, poly, d, hx, joined, want_fn=True, K=K if cf else None)
            drop = []
            behind = [e for e in self.entries if shadow.buffer(6.0).contains(Point(e["pt"]))]
            for e in behind:
                b0 = _brg(*(np.asarray(e["pt"], dtype=float) - self.C))
                got = self._rim_shift(b0, sh8, wet8, reach)
                if got is None and (len(behind) == len(self.entries) or spot is not None):
                    # (the town's only roads still come in; CT-5, D8: under rule 2 the castle has one gate, toward the
                    # town, so no road is its own - each comes round its flank to the town)
                    got = self._rim_shift(b0, sh8, wet8)
                if got is None:
                    if spot is None:
                        drop.append(e)
                    continue
                e["pt"], e["shift"] = got[1], round(_adiff(got[0], e["bearing"]), 1)
                e["bank"] = self.bank_side(got[1])
                self.notes.append("entry %.0f lay behind the castle: moved %.1f deg along the rim, "
                                  "round its country side" % (e["bearing"], e["shift"]))
            if drop and len(drop) < len(self.entries):
                roads_out = [float(x) for e in drop for x in (e["bearings"] or [e["bearing"]])]
                roads_out_ids = [str(t) for e in drop for t in (e.get("to_ids") or []) if t]
                gone = {id(e) for e in drop}
                self.entries = [e for e in self.entries if id(e) not in gone]
                self.notes.append("%d road(s) behind the castle are its own: they end at its gate"
                                  % len(drop))
        self.castle = {"centre": K, "toward": d, "bearing": _brg(*(K - self.C)), "poly": poly,
                       "gate": K + d * (half + 14.0), "real": True, "form": cs["form"],
                       "fort_id": cs.get("fort_id") or "", "grounds_m": size, "shadow": shadow, "back": back,
                       "keepout": keep, "true_dist_m": true_m, "roads_out": roads_out,
                       "roads_out_ids": roads_out_ids}
        if spot is not None:
            self.castle["spot"] = spot
        if cf is not None:
            # (PLAN_FIT D3) the town street ends at the castle's own approach (its path, bridge and forecourt run
            # on to the gate); its stone, moat, bound and forecourt in the town's frame
            self.castle.update({"gate": K + fa, "grounds_m": 2.0 * half, "fit": cf, "face": K + fg,
                                "forecourt": _fit_geom(cf["forecourt"], K), "ward": _fit_geom(cf["ward"], K),
                                "moat": _fit_geom(cf["moat"], K), "bound": _fit_geom(cf["bound"], K)})
            if spot is not None:
                # (PLAN_CT CT-5, D8) the gate street runs to the castle's REAL gate mouth: routed to `gate`, the stem's
                # outer end (out of the reserve along the gate's axis and CASTLE_STEM_STRAIGHT_M on, inside the
                # forecourt's corridor), then straight on the axis to the mouth (`street_end`), square to the
                # gatehouse. THE GREEN (user Q2): no house plot within CASTLE_GREEN_M of the castle's stone (the ward
                # line and its towers; an unwalled keep's would-be line), over its hull - an open green round it
                stone = unary_union([self.castle["ward"]] + [Point(K[0] + x, K[1] + z).buffer(w / 2.0)
                                                             for x, z, w in cf.get("towers") or []])
                # (the stem's end clear of the castle's route block, keepout + 10 m and a cell: lots beside the gate's
                # way can reach past the forecourt's corridor and close it into a pocket no street can enter)
                L, ko = float(np.hypot(*(fa - fg))) + CASTLE_STEM_STRAIGHT_M, keep.buffer(10.0 + self.c)
                while L < 150.0 and ko.contains(Point(K + fg + d * L)):
                    L += 2.0
                self.castle.update({"gate": K + fg + d * L, "street_end": K + fg,
                                    "green": stone.convex_hull.buffer(CASTLE_GREEN_M)})
                # (PLAN_CT2 T1, hook (a)) a castle IN its town (T2c: or apart beside it): its solved house placed in
                # town metres and its moat decided from the town's water, before any street or wall (a no-op for a fit
                # without its house)
                from db import town_castle
                town_castle.lay_castle(self)
        if poly.buffer(30.0).contains(Point(N)):
            N = self._dry_nucleus(K + fa + d * 60.0 if cf is not None
                                  else K + d * (half + 60.0))     # (F1: dry again where it moved)
        return N

    def _dry_nucleus(self, N):
        """The nucleus stands on dry ground: 30 m (village) / 40 m (town) / 55 m (city) clear of
        the water, on the bank that holds the most roads, as near the chosen spot as that allows.
        (Fix round 2, G3) never within 20 m of a real castle's keep-out."""
        ko = (self.castle["keepout"].buffer(20.0)
              if self.castle and self.castle.get("real") else None)
        if self.water_all is None and (ko is None or not ko.contains(Point(N))):
            return N
        clear = {"Village": 30.0, "Town": 40.0, "City": 55.0}[self.kind]
        if ((self.water_all is None or self.water_all.distance(Point(N)) >= clear)
                and (ko is None or not ko.contains(Point(N))) and self.inner_box.buffer(-60).contains(Point(N))):
            return N
        want = 0
        if self.river:
            cnt = {1: 0, -1: 0}
            for e in self.entries:
                cnt[e["bank"]] = cnt.get(e["bank"], 0) + 1 + CLASS_RANK.get(e["cls"], 0)
            want = 1 if cnt[1] > cnt[-1] else (-1 if cnt[-1] > cnt[1] else 0)
        best = None
        for r in np.arange(10.0, 0.6 * self.R, 10.0):
            for k in range(24):
                a = 2 * math.pi * k / 24
                q = N + np.array([math.cos(a), math.sin(a)]) * r
                pq = Point(q)
                if not self.inner_box.buffer(-60).contains(pq):
                    continue
                if self.water_all is not None and self.water_all.distance(pq) < clear:
                    continue
                if ko is not None and ko.contains(pq):
                    continue
                pen = 0.0 if (want == 0 or self.bank_side(q) == want) else 80.0
                sc = r + pen
                if best is None or sc < best[0]:
                    best = (sc, q)
            if best is not None and best[0] <= r:
                break
        if best is None:
            return N
        if best[0] > 15:
            self.notes.append("the nucleus moved %.0f m off the water" % float(np.hypot(*(best[1] - N))))
        return best[1]

    def _shore_point(self, p):
        cl = self.coastline
        q = cl.interpolate(cl.project(Point(p)))
        return np.array(q.coords[0])

    def choose_landform(self):
        """The macro form of the site (PLAN_C C1), from the setting and the archetype: flat sites
        keep B1's gentle ground; hill ground gets ONE coherent landform the town can answer."""
        hills = self.on_hills or self.relief8 >= 2.2
        steep = self.slope >= 0.13
        A = self.arch
        lf = "flat"
        if A in ("river_loop", "loop_city"):
            lf = "incised_loop" if (hills or steep) and getattr(self, "loop", None) else "flat"
        elif A == "valley_string":
            lf = "valley"
        elif A in ("crag_town", "hill_city") or (self.hilltop and (hills or steep)):
            lf = "spur"
        elif (hills or steep) and self.river and self.river["through"]:
            # a river through hill ground runs in its valley: the land rises from the river, so
            # the town has a floor to stand on (a hillside laid across a river made two gorges)
            lf = "valley"
        elif hills or steep:
            lf = "slope"
        # fix round C (the user, N2: "keep both types"): a hill city or a hilltop site is dealt by
        # seed either the crest with its cliff or round B's lumpy natural hill ('hill': the B1
        # relief, no landform laid over it); a hillside now and then the lumpy hill too
        deal = self._r("hillkind").random()
        if lf == "spur" and A != "crag_town" and deal < 0.45:
            lf = "hill"
        elif lf == "slope" and deal < 0.25:
            lf = "hill"
        self.landform = lf

    def _landform_field(self, rx, rz):
        """Metres to add for the landform (all >= 0; the B1 base and detail noise stay).
        slope: a hillside falling along the aspect in benches (gentle shelves) and risers, the
        contour bowed in plan so there is a curve of the hill to follow. spur: an elongated ridge,
        a level crest, a cliff on one flank and at the tip, a gentle approach along the ridge line.
        valley: a level floor of real width along the axis, flanks rising. incised_loop: a
        plateau (the gorge is cut in the river block)."""
        rng = self._r("landform")
        R, C, lf, K = self.R, self.C, self.landform, self.kind
        if lf == "slope":
            asp_draw = rng.uniform(0.0, 360.0)
            asp = float(self.aspect) if self.aspect is not None else asp_draw
            if self.aspect is None:
                self.notes.append("hill ground without an aspect: a seeded fall toward %.0f" % asp)
            du = _u(asp)
            u = rx * du[0] + rz * du[1]            # metres downhill from the centre
            v = -rx * du[1] + rz * du[0]           # metres across the fall
            # (fix round C: the mean fall at most 0.12 - the risers carry the extra; at B's 0.15 a
            # hillside was nearly all over the house limit)
            G = float(min(0.12, max(0.05, 0.45 * self.slope + 0.012 * max(0.0, self.relief8 - 2.0))))
            nN = np.asarray(self.N, dtype=float) - C
            F, info = self._natural_hillside(u, v, G, float(nN[0] * du[0] + nN[1] * du[1]),
                                             float(-nN[0] * du[1] + nN[1] * du[0]), self._r("hillside"))
            self.features.append({"kind": "hillside", "fall_bearing_deg": round(asp, 1),
                                  "grade": round(G, 3), "bench_m": round(info["bench_m"], 1),
                                  "riser_m": round(info["riser_m"], 1),
                                  "riser_grade": round(info["riser_grade"], 3),
                                  "benches": info["benches"]})
            return F - float(F.min())
        if lf == "spur":
            Kc = self.crag["centre"] if self.crag else self.N
            pe = self.primary_entries()
            ap = max(pe, key=lambda e: CLASS_RANK.get(e["cls"], 0)) if pe else None
            ax = _unit(ap["pt"] - Kc) if ap is not None else _u(rng.uniform(0, 360))
            if self.castle_st is not None and not (self.river and self.river["through"]):
                # (P4a fix round 3) a castle takes the crag's top: the tip (the cliff end of the
                # crest) points along its bearing and the town runs down the tail behind it
                ax = -_u(float(self.castle_st["bearing_deg"]))
            pn = _perp(ax)
            side = {1: 0, -1: 0}
            for e in self.entries:
                side[1 if float(np.dot(e["pt"] - Kc, pn)) >= 0 else -1] += 1
            tie = rng.choice((1.0, -1.0))
            cs = 1.0 if side[1] < side[-1] else (-1.0 if side[-1] < side[1] else tie)
            if self.river and self.river["through"]:
                # beside a river: the ridge runs along the water, its cliff toward it
                ln = LineString(self.river["line"])
                s = ln.project(Point(Kc))
                X = np.array(ln.interpolate(s).coords[0])
                ta = np.array(ln.interpolate(max(0, s - 20)).coords[0])
                tb = np.array(ln.interpolate(min(ln.length, s + 20)).coords[0])
                ax = _unit(tb - ta)
                if ap is not None and float(np.dot(ap["pt"] - Kc, ax)) < 0:
                    ax = -ax
                pn = _perp(ax)
                cs = 1.0 if float(np.dot(X - Kc, pn)) > 0 else -1.0
            Kh = float(min(58.0, 24.0 + 4.5 * self.relief8))
            dims = ((105.0, 135.0), (170.0, 230.0)) if K == "City" else ((55.0, 75.0), (100.0, 140.0))
            return self._spur_shape(rx, rz, Kc, ax, pn, cs, Kh, dims, rng, self._r("spur_warp"), True)
        if lf == "valley":
            if self.river:
                ax = _u(self.river["flow"])
            else:
                pe = self.primary_entries()
                ax = _unit(pe[0]["pt"] - (pe[1]["pt"] if len(pe) > 1 else C))
            pn = _perp(ax)
            fl = (rng.uniform(30.0, 45.0) if K == "Village" else
                  rng.uniform(40.0, 65.0) if K == "Town" else rng.uniform(70.0, 100.0))
            if self.river and self.river["through"]:
                # the valley follows the river's own course: the floor either side of the water
                dr, _s = self._line_field(self.river["line"])
                fl += self.river["W"] / 2.0
                lean = rng.uniform(-0.35, 0.35)    # one flank a little higher than the other
                side = np.tanh((rx * pn[0] + rz * pn[1] - float(np.dot(self.N - C, pn))) / 120.0)
                # (fix round C: a smooth shoulder - B's hard top edge drew a crease a road ran along)
                rise = 38.0 * _smooth01(0.0, 1.0, np.maximum(0.0, dr - fl) / (0.75 * R))
                Fv = rise * (1.0 + lean * side)
            else:
                dperp = np.abs(rx * pn[0] + rz * pn[1] - float(np.dot(self.N - C, pn)))
                Fv = 38.0 * _smooth01(0.0, 1.0, np.maximum(0.0, dperp - fl) / (0.75 * R))
            self.valley_axis = ax
            self.features.append({"kind": "valley", "bearing_deg": round(_brg(*ax), 1),
                                  "x": round(float(self.N[0]), 2), "z": round(float(self.N[1]), 2),
                                  "floor_m": round(2 * fl, 1)})
            return Fv
        if lf == "incised_loop":
            return np.full(rx.shape, rng.uniform(14.0, 22.0))
        return np.zeros(rx.shape)

    def _spur_shape(self, rx, rz, Kc, ax, pn, cs, Kh, dims, rng, rw_, record, tail=0.08, wk=1.0):
        """The spur's shape (lifted from _landform_field, PLAN_CT S8): an elongated ridge about Kc along ax (+ax the
        gentle approach), a level crest (half-width and half-length drawn from `dims`), a cliff on the flank cs x pn
        and at the tip, Kh high; its edges warped and wandering from `rw_`. `record`: the town's own spur (its
        `landform` / `spur_warp` streams; self.crag, self.spur and self.features written); CT-T's castle feature
        passes its own stream twice and False. `tail` the approach's steepest grade, `wk` the warp's scale."""
        C = self.C
        wc = rng.uniform(*dims[0])
        lc = rng.uniform(*dims[1])
        fwc = 1.5 * Kh / rng.uniform(0.9, 1.6)       # the cliff flank: a scarp
        fwg = 1.5 * Kh / rng.uniform(0.18, 0.26)     # the gentle flank
        ft = 1.5 * Kh / rng.uniform(0.5, 0.9)        # the tip: a scarp
        La = 1.5 * Kh / tail                         # the approach along the ridge line: ~8%
        dx, dz = rx + C[0] - Kc[0], rz + C[1] - Kc[1]
        a = dx * ax[0] + dz * ax[1]
        b = (dx * pn[0] + dz * pn[1]) * cs           # > 0 toward the cliff
        # fix round C (the user, N2: "too 90 degrees and square ... more wonky"): the crest's
        # edge wanders (bays and buttresses), the tip is rounded and lopsided, and in places
        # the cliff dies into a steep slope; the ridge's own coordinates are warped so no edge
        # runs straight and no corner is square
        a = a + self._noise2(rw_, 6, wk * rw_.uniform(14.0, 26.0)) + self._noise2(rw_, 13, wk * rw_.uniform(4.0, 8.0))
        b = b + self._noise2(rw_, 6, wk * rw_.uniform(14.0, 26.0)) + self._noise2(rw_, 13, wk * rw_.uniform(4.0, 8.0))

        def wander(base, amp):
            l1, l2 = rw_.uniform(110.0, 220.0), rw_.uniform(50.0, 95.0)
            p1, p2 = rw_.uniform(0, 6.283), rw_.uniform(0, 6.283)
            return base * (1.0 + amp * np.sin(2 * math.pi * a / l1 + p1)
                           + 0.5 * amp * np.sin(2 * math.pi * a / l2 + p2))

        wcc, wcg = wander(wc, wk * rw_.uniform(0.12, 0.22)), wander(wc, wk * rw_.uniform(0.08, 0.16))
        a0, w0 = rw_.uniform(-0.8, 0.8) * lc, rw_.uniform(35.0, 80.0)
        dies = 1.0 + rw_.uniform(1.5, 3.0) * np.exp(-((a - a0) / w0) ** 2)
        fw = np.where(b > 0, fwc * dies, fwg)
        wcs = np.where(b > 0, wcc, wcg)
        Ab = 1.0 - _smooth01(0.0, 1.0, (np.abs(b) - wcs) / fw)
        lean = rw_.uniform(-0.25, 0.25)
        lct = lc * (1.0 - 0.22 * np.clip(b / wc, -1.5, 1.5) ** 2 + lean * np.clip(b / wc, -1.0, 1.0))
        Ba = np.where(a >= 0, 1.0 - _smooth01(0.0, 1.0, (a - lc) / La),
                      1.0 - _smooth01(0.0, 1.0, (-a - lct) / ft))
        if record:
            if self.crag:
                self.crag["cliff"] = _brg(*(pn * cs))
                self.crag["axis"] = ax
                self.crag["r"] = float(max(wc, lc))
            self.spur = {"centre": np.array(Kc, dtype=float), "axis": ax, "cliff_n": pn * cs,
                         "wc": wc, "lc": lc, "Kh": Kh}
            self.features.append({"kind": "crag", "x": round(float(Kc[0]), 2), "z": round(float(Kc[1]), 2),
                                  "r": round(float(max(wc, lc)), 1),
                                  "cliff_bearing_deg": round(_brg(*(pn * cs)), 1),
                                  "approach_bearing_deg": round(_brg(*ax), 1),
                                  "crest_m": [round(2 * wc, 1), round(2 * lc, 1)], "height_m": round(Kh, 1)})
        return Kh * Ab * Ba

    def _noise2(self, rng, k, amp):
        """A smooth random field over the grid (k x k control values, cubic), scaled to amp."""
        n = self.n
        small = np.array([[rng.uniform(-1, 1) for _ in range(k)] for _ in range(k)])
        return ndimage.zoom(small, (n + 2) / k, order=3)[:n, :n] * amp

    def _natural_hillside(self, u, v, G, uN, vN, rng):
        """Fix round C (the user, N1: "it looks like steps or a wave"): a NATURAL hillside, not a
        staircase. The ground falls along u at grade G; the contours are bent by spurs and
        re-entrants (bumps of a few tens of metres, varied in width, plus a low smooth field), and
        on it lie one or two real BENCHES - a shelf of its own width that begins and ends, fading
        out sideways - with a steeper riser below it. The main bench is where the town sits (about
        the provisional nucleus); a second, smaller one is seeded up or down the hill. Nothing
        repeats at a fixed spacing and nothing runs edge to edge as parallel arcs."""
        R, K = self.R, self.kind
        city = K == "City"
        # the contours bent: spurs (+) and re-entrants (-) across the fall
        warp = np.zeros(v.shape)
        for _ in range(rng.choice((2, 3, 3, 4))):
            vc = rng.uniform(-1.0, 1.0) * R
            wd = rng.uniform(70.0, 220.0)
            amp = rng.choice((1.0, -1.0)) * rng.uniform(20.0, 65.0)
            warp = warp + amp * np.exp(-((v - vc) / wd) ** 2)
        kap = rng.choice((1.0, -1.0)) * rng.uniform(0.1, 0.45) / R      # a gentle bow of the whole hill
        warp = warp - 0.5 * kap * v * v
        warp = warp + self._noise2(rng, 5, rng.uniform(14.0, 26.0))
        uw = u - warp
        lo, hi = float(uw.min()) - 2.0, float(uw.max()) + 2.0
        tt = np.arange(lo, hi + 2.0, 2.0)

        def integral(a, b, e1, e2):
            win = _smooth01(a - e1, a, tt) * (1.0 - _smooth01(b, b + e2, tt))
            return np.interp(uw, tt, np.cumsum(win) * 2.0)

        # the benches' sideways ends wander too (a fade straight down the hill drew a band)
        vwob = v + self._noise2(rng, 6, rng.uniform(35.0, 60.0)) + 0.35 * uw

        def fade(vc, half, soft):
            return 1.0 - _smooth01(half * (1.0 - soft), half, np.abs(vwob - vc))

        flat = np.zeros(u.shape)          # how much of the fall the benches take out
        steep = np.zeros(u.shape)         # how much the risers below them add
        benches = []
        B = (rng.uniform(55.0, 90.0) if K == "Village" else rng.uniform(70.0, 130.0) if not city
             else rng.uniform(110.0, 180.0))
        ub = uN - B * rng.uniform(0.3, 0.6)               # the town's bench: N on it
        half = R * (rng.uniform(0.55, 0.95) if not city else rng.uniform(0.75, 1.1))
        vb = vN + rng.uniform(-0.2, 0.2) * R
        kb = rng.uniform(0.78, 0.92)
        Rw = rng.uniform(30.0, 60.0)
        k2 = rng.uniform(0.5, 1.2)
        fv = fade(vb, half, rng.uniform(0.35, 0.6))
        flat = flat + kb * fv * integral(ub, ub + B, rng.uniform(18.0, 35.0), rng.uniform(12.0, 25.0))
        steep = steep + k2 * fv * integral(ub + B + 8.0, ub + B + 8.0 + Rw, 10.0, rng.uniform(15.0, 35.0))
        benches.append(B)
        if rng.random() < 0.6:
            B2 = B * rng.uniform(0.45, 0.8)
            up = rng.random() < 0.5
            gap = rng.uniform(70.0, 160.0)
            ub2 = ub - gap - B2 if up else ub + B + Rw + gap
            fv2 = fade(vb + rng.uniform(-0.45, 0.45) * R, half * rng.uniform(0.35, 0.7), rng.uniform(0.4, 0.7))
            k22 = rng.uniform(0.6, 0.85)
            flat = flat + k22 * fv2 * integral(ub2, ub2 + B2, rng.uniform(15.0, 30.0), rng.uniform(12.0, 25.0))
            steep = steep + k2 * 0.8 * fv2 * integral(ub2 + B2 + 6.0, ub2 + B2 + 6.0 + Rw * 0.8, 10.0, 20.0)
            benches.append(B2)
        F = -G * (uw - flat + steep)
        return F, {"bench_m": B, "riser_m": Rw, "riser_grade": G * (1.0 + k2), "benches": len(benches)}

    def _castle_feature(self, rx, rz, h):
        """(PLAN_CT D2, CT-T) A rule-2 seat's defensible LAND feature (the user: "there needs to be defensible
        locations seeded into the terrain ... like a good scarp. Higher chances in a hilly/mountainous county"): one
        roll at CASTLE_FEATURE_ODDS by the county's relief on its own stage stream, then a crag spur, a scarp bench
        (a river bluff where a river runs by it: its scarp toward the water) or a knoll, laid in the castle's band
        (the forge's bearing from C +- CASTLE_WATER_BAND, the higher ground first), clear of water, the roads in and
        the provisional nucleus. Its top sized from a seeded member of the tier's pool (ARCH_ROOM + margin, x
        1.0..1.4) with its fall just past the footprint (castle_spot's DEFENDED: cliff within DEFEND_REACH_M, or
        falls all round), the site then found on its top (_feature_top), the way up gentle toward the town and
        ending short of it; its height capped by the county's relief; laid on the carved ground, faded to nothing
        8 m from any water and to nothing inside 0.6 x the wall's reach of the nucleus. Skipped on flat ground (CT-Tw's
        water), where CT-Tw seeded water, and on a spur or a loop (the crag or gorge is there). ->
        metres to add, or None; self.castle_feature {kind, source, site, arch, height_m, crest_m, cliff_deg,
        axis_deg}: castle_spot's seeded land candidate (_castle_spot). No draw from any other stage."""
        self.castle_feature = None
        cs = self.castle_st if not self.estate else self._estate_cs()
        if (cs is None or int(cs.get("fit_rule") or 0) < 2 or getattr(self, "castle_water", None)
                or self.landform in ("spur", "incised_loop") or self.arch in ("river_loop", "loop_city")):
            return None
        r8, near = self.relief8, bool(self.mtn and self.mtn[0] < 22.0)
        cls = ("mountains" if near or r8 >= 3.0 else "hills" if self.on_hills or r8 >= 2.2
               else "rolling" if r8 >= 1.0 else None)
        if cls is None:
            return None                  # (flat ground: CT-Tw's water)
        rng = self._r("castle_feature")
        if rng.random() >= CASTLE_FEATURE_ODDS[cls]:
            return None
        from db import castle_spot as csp
        tier = int(cs.get("tier") or 2)
        pool = csp.pool(tier)
        arch = pool[int(rng.random() * len(pool)) % len(pool)]
        kind = rng.choices(("spur", "bench", "knoll"),
                           weights={"mountains": (5, 4, 1), "hills": (3, 4, 3), "rolling": (0, 3, 7)}[cls])[0]
        cap = min(6.0 + 5.0 * r8 + (6.0 if self.on_hills else 0.0) + (10.0 if near else 0.0), CASTLE_FEATURE_MAX_M)
        cap = min(cap, 8.0) if cls == "rolling" else cap
        # (7 m at least: a ray FALLS at 6 m)
        Hk = 7.0 + (cap - 7.0) * rng.uniform(*{"spur": (0.65, 1.0), "bench": (0.45, 0.8), "knoll": (0.5, 0.85)}[kind])
        f, off0 = rng.uniform(1.0, 1.4), rng.uniform(-CASTLE_WATER_BAND, CASTLE_WATER_BAND)
        dt, tl = rng.uniform(0.0, 60.0), rng.uniform(0.10, 0.15)
        side = rng.choice((1.0, -1.0))
        C, N, c = self.C, np.asarray(self.N, dtype=float), self.c
        m, r_f, (ac, al) = csp.margin(c), csp.radius(tier, c), csp.ARCH_ROOM[arch]
        wc, lc = (ac / 2.0 + m) * f + 10.0, (al / 2.0 + m) * f + 14.0     # the top: its fall just past the footprint
        lc = lc if kind == "knoll" else lc / 0.85      # (a spur's tip leans and tapers in: _feature_top finds the room)
        wide = 1.6 if kind == "bench" else 1.0
        ext = max(wc * wide, lc)
        est = cs["form"] == "estate"
        if est:
            # (PLAN_ESTATES E1) no town: toward the road in, from 0.2 of the seat's margin out (dt and the 40/80 m steps on)
            gm, rw, t0 = float(cs["grounds_m"]), 0.0, 0.2 * cs["lim"]
        else:
            gm, rw = float(cs.get("grounds_m") or 120.0), self._wall_reach()
            t0 = rw + 0.2 * gm if cs["form"] == "joined" else max(gm / 2.0 + 45.0, rw - gm / 2.0 - 25.0)
            if float(cs.get("dist") or 0.0) > 0.0:
                t0 = min(t0, max(float(cs["dist"]) / WORLD_PER_M, gm / 2.0 + 45.0))
        ways = [LineString([N, e["pt"]]) for e in self.entries if float(np.hypot(*(e["pt"] - N))) > 1.0]
        wa, wm, S = self.water_all, self.water_main, float(self.size)
        edge = max(0.72 * gm + 12.0, ext + 20.0) if not est else max(self.R - cs["lim"], ext + 20.0)

        # (E1 review B2) an estate has no town at N = C to keep off or to reach: its hill stands anywhere in the band,
        # reached from a road in on its own side of the water, its way up toward that road (no town ground to spare)
        rims = [self._rim(float(e["bearing"])) for e in self.entries]

        def ok(K):
            return (edge <= K[0] <= S - edge and edge <= K[1] <= S - edge
                    and (est or float(np.hypot(*(K - N))) >= ext + 40.0)
                    and all(w_.distance(Point(K)) >= max(r_f, wc) + 16.0 for w_ in ways)
                    and (wa is None or not Point(K).buffer(ext + 50.0).intersects(wa))
                    and (wm is None or (not LineString([N, K]).intersects(wm) if not est
                                        else any(not LineString([q, K]).intersects(wm) for q in rims))))

        def at(K):
            return float(ndimage.map_coordinates(h, [[K[1] / c], [K[0] / c]], order=1, mode="nearest")[0])
        def need(K):                     # (the way up ends short of the town: it never lifts the town's own ground)
            return 0.0 if est else 1.5 * Hk / max(1.0, float(np.hypot(*(K - N))) - lc - 0.6 * rw)
        cands = [(at(K) - 0.1 * abs(o - off0) - 100.0 * max(0.0, need(K) - 0.2), -abs(o - off0), K)
                 for o in range(-int(CASTLE_WATER_BAND), int(CASTLE_WATER_BAND) + 1, 5) for t in (0.0, 40.0, 80.0)
                 for K in [C + _u(float(cs["bearing_deg"]) + o) * (t0 + dt + t)] if ok(K)]
        if not cands:
            self.notes.append("castle feature: rolled, but no ground in the band took it")
            return None
        K = max(cands, key=lambda q: q[:2])[2]
        tl = min(0.22, max(tl, need(K)))
        ax = _unit(N - K) if not est else _unit(min((q for q in rims if wm is None or not LineString([q, K]).intersects(wm)),
                                                    key=lambda q: float(np.hypot(*(q - K)))) - K)
        pn = _perp(ax)
        rp = self.river_poly
        bluff = kind == "bench" and rp is not None and rp.distance(Point(K)) <= 2.0 * ext + 80.0
        if bluff:                        # (a river bluff: the scarp toward the water)
            q = np.array(shapely.ops.nearest_points(Point(K), rp)[1].coords[0])
            side = 1.0 if float(np.dot(q - K, pn)) >= 0.0 else -1.0
        if kind == "knoll":
            F = self._knoll(rx, rz, K, ax, wc, lc, Hk, tl, rng)
        else:                            # (a bench's site keeps by its scarp: the crest runs back from it)
            Kc = K - pn * side * wc * (wide - 1.0)
            F = self._spur_shape(rx, rz, Kc, ax, pn, side, Hk, ((wc * wide, wc * wide * 1.06), (lc, lc * 1.06)),
                                 rng, rng, False, tail=tl, wk=0.25)
        if wa is not None:
            dw = shapely.distance(wa, shapely.points(self.X.ravel(), self.Z.ravel())).reshape(F.shape)
            F = F * _smooth01(8.0, 50.0, dw)
        if not est:                      # (an estate has no town ground to keep)
            F = F * _smooth01(0.6 * rw, rw, np.hypot(self.X - N[0], self.Z - N[1]))   # (the town's own ground stays)
        K = self._feature_top(F, h + F, K, ax, Hk, ac / 2.0 + m, al / 2.0 + m, r_f, ok)
        kind = "bluff" if bluff else kind
        self.castle_feature = {"kind": kind, "source": "crown" if kind == "knoll" else "brink",
                               "site": [round(float(K[0]), 1), round(float(K[1]), 1)], "arch": arch, "cls": cls,
                               "height_m": round(Hk, 1), "cap_m": round(cap, 1),
                               "crest_m": [round(2.0 * wc * wide, 1), round(2.0 * lc, 1)],
                               "cliff_deg": None if kind == "knoll" else round(_brg(*(pn * side)), 1),
                               "axis_deg": round(_brg(*ax), 1)}
        self.notes.append("castle feature: a %s %.0f m high at %.0f deg, %.0f m from the centre" % (
            {"spur": "crag spur", "bench": "scarp bench", "bluff": "river bluff", "knoll": "knoll"}[kind], Hk,
            _brg(*(K - C)), float(np.hypot(*(K - C)))))
        return F

    def _knoll(self, rx, rz, K, ax, su, sv, Hk, tail, rng):
        """(PLAN_CT CT-T; none existed: the 'hill' landform is whole-grid noise) A KNOLL at K: a level top su across
        x sv along ax, its outline bulged by two seeded lobes (never smaller), its flanks falling Hk at a seeded
        steepness, gentlest (`tail`, the way up) toward +ax. -> metres (>= 0)."""
        dx, dz = rx + self.C[0] - K[0], rz + self.C[1] - K[1]
        u, v = dx * ax[0] + dz * ax[1], -dx * ax[1] + dz * ax[0]
        th = np.arctan2(v, u)
        lob = 1.0
        for k in (2, 3):
            lob = lob + rng.uniform(0.04, 0.22) * 0.5 * (1.0 + np.cos(k * th - rng.uniform(0.0, 6.283)))
        kk = np.hypot(np.cos(th) * su / sv, np.sin(th))          # (metres along a ray from K per unit of rho)
        out = (np.hypot(u * su / sv, v) - su * lob) / np.maximum(kk, 1e-6)
        w = 1.5 * Hk / rng.uniform(0.3, 0.55)
        w = w + (1.5 * Hk / tail - w) * np.maximum(0.0, np.cos(th)) ** 2
        return Hk * (1.0 - _smooth01(0.0, 1.0, out / w))

    def _feature_top(self, F, H, K, ax, Hk, hu, hv, r_f, ok):
        """(PLAN_CT CT-T) The site on a seeded feature's own top, read off its field F and the ground H with it (no
        measure is set yet; the edges wander and the tip leans): of the points round K (+- the house's reach, 2 cells
        apart) where a house hu x hv a side (with its margin, along ax) stands wholly on the level top, on ground
        castle_spot could floor (a 1:8 plane within 5 m, no cell over 0.26, FLOORABLE) and `ok` passes, the one
        whose rays fall 6 m on the most bearings within r_f + 70 m (FALLS_MIN + 4 is enough), then the nearer K.
        None: K."""
        from db import castle_spot as csp
        c, n, pn = self.c, self.n, _perp(ax)
        U, V = np.meshgrid(np.arange(-hu, hu + 0.01, c), np.arange(-hv, hv + 0.01, c))
        U, V = U.ravel(), V.ravel()
        foot, pinv = U[:, None] * pn + V[:, None] * ax, np.linalg.pinv(np.c_[U, V, np.ones(len(U))])
        GR, FL = np.hypot(*np.gradient(H, c)), csp.floor(H, c)[1]      # (castle_spot's grade and FLOORABLE)
        rays = np.arange(2.0, r_f + 70.0, 2.0)[None, :, None] * np.stack([_u(22.5 * k) for k in range(16)])[:, None, :]

        def look(A, P):
            return A[np.clip(np.rint(P[..., 1] / c).astype(int), 0, n - 1), np.clip(np.rint(P[..., 0] / c).astype(int), 0, n - 1)]
        best, R = None, max(hu, hv)
        for du in np.arange(-R, R + 0.01, 2.0 * c):
            for dv in np.arange(-R, R + 0.01, 2.0 * c):
                q = K + du * pn + dv * ax
                hh = look(H, q + foot)
                gu, gv = (pinv @ hh)[:2]
                gr = max(1.0, math.hypot(gu, gv) / 0.125)        # (castle_spot's floor: a 1:8 plane, 3 m either way)
                if (float(look(F, q + foot).min()) < Hk - 1.0 or float(np.ptp(hh - (gu * U + gv * V) / gr)) > 5.0
                        or float(look(GR, q + foot).max()) > 0.26 or not look(FL, q + foot).all() or not ok(q)):
                    continue
                key = (min(csp.FALLS_MIN + 4, int((float(look(H, q)) - look(H, q + rays).min(1) >= 6.0).sum())),
                       -math.hypot(du, dv))
                if best is None or key > best[0]:
                    best = (key, q)
        return K if best is None else best[1]

    def settle_nucleus(self):
        """The nucleus proper (AFTER ARGON 2), after the terrain: on hill ground N moves onto the
        widest gentle shelf near the provisional point (choose_nucleus), off the scarp and dry.
        Flat ground keeps the provisional point; a crossing, quay, castle or loop holds N near it."""
        if self.landform == "flat":
            return
        c, n = self.c, self.n
        anchored = self.arch in ("bridge_town", "ford_village", "ferry_village", "river_city",
                                 "port_town", "port_city", "strand_village", "castle_gate",
                                 "river_loop", "loop_city") or self.castle_st is not None
        rad = 35.0 if anchored else float(min(170.0, 0.22 * self.R))
        size = max(3, int(round(48.0 / c)) | 1)
        gm = ndimage.uniform_filter(self.grade_land, size=size, mode="nearest")
        near_scarp = ndimage.binary_dilation(self.scarp, iterations=max(1, int(math.ceil(20.0 / c))))
        N0 = np.asarray(self.N, dtype=float)
        i0, j0 = int(round(N0[1] / c)), int(round(N0[0] / c))
        k = int(math.ceil(rad / c))
        ii, jj = np.mgrid[max(0, i0 - k):min(n, i0 + k + 1), max(0, j0 - k):min(n, j0 + k + 1)]
        px, pz = jj * c, ii * c
        dist = np.hypot(px - N0[0], pz - N0[1])
        ok = (dist <= rad) & ~near_scarp[ii, jj] & ~self.wet[ii, jj]
        if self.castle and self.castle.get("real"):
            # (fix round 2, G3) never onto the castle's level terrace or its keep-out (+20 m)
            ok &= ~shapely.contains_xy(self.castle["keepout"].buffer(20.0), px, pz)
        lo, hi = 60.0, self.size - 60.0
        ok &= (px > lo) & (pz > lo) & (px < hi) & (pz < hi)
        if self.water_all is not None and ok.any():
            clear = {"Village": 30.0, "Town": 40.0, "City": 55.0}[self.kind]
            cand = np.nonzero(ok)
            d = shapely.distance(self.water_all, shapely.points(px[cand], pz[cand]))
            ok[cand[0][d < clear], cand[1][d < clear]] = False
        if not ok.any():
            return
        # fix round C (item C): the nucleus keeps off unbuildable ground, where any is left
        near_ub = ndimage.binary_dilation(self.unbuild, iterations=max(1, int(math.ceil(15.0 / c))))
        if (ok & ~near_ub[ii, jj]).any():
            ok &= ~near_ub[ii, jj]
        score = np.where(ok, gm[ii, jj] + 0.10 * dist / 100.0, np.inf)
        a = np.unravel_index(int(np.argmin(score)), score.shape)
        q = np.array([float(px[a]), float(pz[a])])
        if float(np.hypot(*(q - N0))) > 4.0:
            self.notes.append("the nucleus moved %.0f m onto a gentle shelf (grade %.2f)"
                              % (float(np.hypot(*(q - N0))), float(gm[ii[a], jj[a]])))
            self.N = q

    def _natural_terrain(self):
        """The natural ground (landform, relief, water carved): the heightfield before any castle
        terrace, with the grid it lies on."""
        S, R, C = self.size, self.R, self.C
        c = max(4.0, S / 300.0)
        n = int(math.ceil(S / c)) + 1
        self.c, self.n = c, n
        xs = np.arange(n) * c
        X, Z = np.meshgrid(xs, xs)
        self.X, self.Z = X, Z
        rng = self._r("terrain")
        self.choose_landform()
        lf = self.landform
        h = np.full((n, n), 8.0 + 1.2 * self.elev)
        rx, rz = X - C[0], Z - C[1]

        def noise(k, amp):
            small = np.array([[rng.uniform(-1, 1) for _ in range(k)] for _ in range(k)])
            z = ndimage.zoom(small, (n + 2) / k, order=3)[:n, :n]
            return z * amp

        if lf in ("flat", "hill"):
            # flat ground keeps the B1 relief exactly (the same draws in the same order); so does
            # 'hill', round B's lumpy natural hill (fix round C: the user kept both hill kinds)
            g = min(0.11 if lf == "flat" else 0.06, self.slope * 0.35)
            if self.aspect is not None and g > 0:
                du = _u(float(self.aspect))
                h -= g * (rx * du[0] + rz * du[1])
            hill_amp = 1.5 + self.relief8 * 4.5 + (4.0 if self.on_hills else 0.0)
            if lf == "hill":
                # (fix round C: round B's lumps, but a town must find ground under its houses'
                # grade limit on them - B's full amplitude left whole villages with no plot)
                hill_amp = min(hill_amp, 0.012 * S)
            h += noise(6, hill_amp)
            h += noise(16, 0.3 + self.relief8 * 0.5)
        else:
            # PLAN_C C1: ONE coherent landform; the random noise demoted to detail (B1's noise on
            # hill ground was ~22 m and swamped the plane: lumps with no crest, bench or scarp)
            h += self._landform_field(rx, rz)
            h += noise(6, min(2.0, 0.5 + 0.2 * self.relief8))
            h += noise(16, min(0.5, 0.15 + 0.05 * self.relief8))
        if self.mtn and self.mtn[0] < 30.0:
            mu = _u(self.mtn[1])
            Mh = 30.0 * (1.0 - self.mtn[0] / 30.0)
            h += Mh * _smooth01(-0.2 * R, 1.3 * R, rx * mu[0] + rz * mu[1])
        if self.castle and not self.castle.get("real"):
            # the legacy castle_gate town's mound (a real castle stands on its terrace, below)
            K = self.castle["centre"]
            dist = np.hypot(X - K[0], Z - K[1])
            h += 6.0 * np.exp(-(dist / 90.0) ** 2)
        h = np.maximum(h, 3.0)
        self.lvl = None
        if self.river:
            W = self.river["W"]
            d, sproj = self._line_field(self.river["line"])
            # river levels along the course: the ground under it, never rising downstream
            P = self.river["line"]
            cum = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
            ph = ndimage.map_coordinates(h, [P[:, 1] / c, P[:, 0] / c], order=1, mode="nearest")
            lev = np.minimum.accumulate(ph) - 2.0
            lev = ndimage.uniform_filter1d(lev, 9, mode="nearest")
            lev = np.minimum.accumulate(lev)
            self.river["levels"] = lev
            self.river["cum"] = cum
            lv = np.interp(sproj, cum, lev)
            # the nearest-point level jumps across the bend's medial axis: smooth it, or the
            # banks fold along a crease
            lv = ndimage.gaussian_filter(lv, sigma=max(2.0, 30.0 / c), mode="nearest")
            if lf == "incised_loop":
                # PLAN_C C4 / AFTER ARGON 7: a plateau on BOTH banks and the river cut DOWN into a
                # narrow gorge (never a dome raised inside the loop): the peninsula stays level,
                # the gorge sides are scarp and a bridge spans rim to rim
                rg = self._r("gorge")
                drop = rg.uniform(12.0, 25.0)
                bank_w = W * 0.25 + rg.uniform(12.0, 20.0)
                # fix round C (the user, N3/N2): the rim is irregular (the gorge's width wanders
                # along the river), and the river ENTERS its gorge: shallow where it comes onto the
                # map upstream, full depth before the bend (a low bank for the boats; the levels
                # still never rise downstream)
                rgs = self._r("gorge_shape")
                l1, l2 = rgs.uniform(160.0, 320.0), rgs.uniform(60.0, 130.0)
                p1, p2 = rgs.uniform(0, 6.283), rgs.uniform(0, 6.283)
                a1, a2 = rgs.uniform(0.2, 0.35), rgs.uniform(0.08, 0.16)

                def bw_at(s_):
                    return bank_w * np.maximum(0.55, 1.0 + a1 * np.sin(2 * math.pi * s_ / l1 + p1)
                                               + a2 * np.sin(2 * math.pi * s_ / l2 + p2))

                sA = float(LineString(self.river["line"]).project(Point(self.loop["a"]))) \
                    if getattr(self, "loop", None) and "a" in self.loop else 0.3 * float(cum[-1])
                tap0 = rgs.uniform(0.15, 0.3)

                def taper(s_):
                    return tap0 + (1.0 - tap0) * _smooth01(0.3 * sA, 0.85 * sA, s_)

                lev = lev - drop * taper(cum)
                self.river["levels"] = lev
                dcell = drop * taper(sproj)
                lv = lv - dcell
                bw = bw_at(sproj)
                hc = lv + 1.0 + (h - lv - 1.0) * _smooth01(W / 2.0, W / 2.0 + bw, d)
                hc = np.where(d < W / 2.0, lv - 1.8, hc)
                h = hc
                self.lvl = np.where(d < W / 2.0 + 2.5 * bw, lv, np.nan)
                gmask = (d < W / 2.0 + bw)
                gp = self._mask_poly(gmask)
                self.gorge = gp.buffer(0) if gp is not None else self.river_poly.buffer(bank_w)
                self.gorge_w = float(bank_w * (1.0 + a1 + a2))
                self._gorge_deep = gmask & (dcell > 6.0)
                self.features.append({"kind": "gorge", "depth_m": round(drop, 1),
                                      "rim_m": round(float(bank_w), 1)})
            else:
                # (in a valley landform the valley is the relief: the river runs on its floor
                # rather than in a second gorge cut into it)
                gorge = self.river["form"] == "gorge" and lf != "valley"
                depth = (2.0 + self.relief8 * 1.5) if not gorge else 9.0
                if lf == "valley":
                    depth = min(depth, 4.0)
                vw = W * 2.0 + 45.0
                if getattr(self, "river_rule", 0) >= 2:
                    # (R8) the carve's valley is the old river's at most: a 100 m river widened it to ~250 m and
                    # its gorge ate the hill a crag town stands on (South Woldstead: 63 houses unplaced)
                    vw = min(W, RIVER_VALLEY_W_MAX) * 2.0 + 45.0
                target = lv + 1.0 + np.maximum(0.0, d - W / 2.0) * (0.03 if not gorge else 0.25)
                near = d < W / 2.0 + vw * 2.5
                hv = np.minimum(h, np.maximum(target, h - depth * np.exp(-(d / vw) ** 2)))
                blend = _smooth01(W / 2.0 + 0.15 * vw, W / 2.0 + 1.3 * vw, d)
                hc = np.where(near, target + (hv - target) * blend, h)
                # a distance field folds along its medial axes: blur the carve, not the land
                delta = ndimage.gaussian_filter(hc - h, sigma=max(1.5, 14.0 / c), mode="nearest")
                hc = h + delta
                hc = np.where((d >= W / 2.0) & (d < W / 2.0 + 12.0), np.maximum(hc, lv + 0.6), hc)
                hc = np.where(d < W / 2.0, lv - 1.8, hc)
                h = hc
                self.lvl = np.where(near, lv, np.nan)
        for tr in self.tribs:
            d, _s = self._line_field(tr["line"])
            h = np.where(d < tr["W"] / 2.0 + 25, np.minimum(h, h - 2.5 * np.exp(-(d / 25.0) ** 2)), h)
        if self.sea is not None:
            insea = shapely.contains_xy(self.sea, X.ravel(), Z.ravel()).reshape(n, n)
            ds, _s = self._line_field(self.coast_pts)
            kind = self.coast["kind"]
            if kind == "cliff":
                ramp = 0.8 + 20.0 * _smooth01(0.0, 30.0, ds) + ds * 0.02
            elif kind == "beach":
                ramp = 0.6 + ds * 0.018
            else:
                ramp = 0.8 + ds * 0.045
            # a smooth minimum: a hard one folds the land where the ramp meets the hills
            kk = 3.0
            r_ = np.maximum(ramp, 0.6)
            soft = -kk * np.logaddexp(-h / kk, -r_ / kk)
            h = np.where(insea, -1.5 - ds * 0.04, np.maximum(soft, 0.6))
            self.insea = insea
        else:
            self.insea = np.zeros((n, n), dtype=bool)
        # (CT-T: rule-2 seats off flat ground, its own stream, None otherwise. Laid on the CARVED ground, full from
        # 50 m off any water and nothing within 8 m of it, so every bank, level and line is the ground's without it:
        # laid before the carve, the river's carve cut 10 m out of a bluff's top and left no room on it)
        Fc = self._castle_feature(rx, rz, h)
        if Fc is not None:
            h = h + Fc
        return h

    def build_terrain(self):
        # (P4a fix round 3) a real castle's placement already built the natural ground (it stands
        # on the height): that ground is kept, so the castle sits where it was judged to stand
        h = self._h_natural if getattr(self, "_h_natural", None) is not None else self._natural_terrain()
        c, n, X, Z = self.c, self.n, self.X, self.Z
        if self.castle and self.castle.get("real"):
            # (PLAN_T T1, user 11-16: "we were building this to utilise the terrain, not flatten
            # it") the castle stands on its REAL ground: no terrace, no apron - the town's natural
            # ground runs on inside its grounds (the castle scene benches each building on it:
            # castle_site). The P4a terrace level survives as self.castle["z"], read by the joint
            # (town_joint z_m) and the high-ground test: the median inside, leaning to the gate
            # side (fix F2), never below the ground at the gate face (fix round 3)
            cp = self.castle["poly"]
            inside = shapely.contains_xy(cp.buffer(c), X.ravel(), Z.ravel()).reshape(n, n)
            core = shapely.contains_xy(cp, X.ravel(), Z.ravel()).reshape(n, n)
            K, d, half = self.castle["centre"], self.castle["toward"], self.castle["grounds_m"] / 2.0
            if self.castle.get("face") is not None:
                # (PLAN_FIT D3) a fitted castle's gate mouth is measured from its REAL gate F (lateral too): the
                # frame's origin moved so that K + d * half = F (the gate may stand off K's line)
                K = self.castle["face"] - d * half
            pn = _perp(d)
            s_ = (X - K[0]) * d[0] + (Z - K[1]) * d[1] - half
            ts = (X - K[0]) * pn[0] + (Z - K[1]) * pn[1]
            t_ = np.abs(ts)
            z0 = float(np.median(h[core])) if core.any() else float(h[inside].mean())
            front = core & (s_ > -40.0)
            if front.any():
                z0 = 0.5 * (z0 + float(np.median(h[front])))
            fm = (np.abs(s_) <= c) & (t_ <= CASTLE_RAMP_HW)
            fi, fj = (min(max(int(round((K[1] + d[1] * half) / c)), 0), n - 1),
                      min(max(int(round((K[0] + d[0] * half) / c)), 0), n - 1))
            zf = float(np.median(h[fm])) if fm.any() else float(h[fi, fj])
            z0 = max(z0, min(zf, float(h[core].max()) if core.any() else zf))

            def H(p):
                p = np.asarray(p, dtype=float).reshape(-1, 2)
                return ndimage.map_coordinates(h, [p[:, 1] / c, p[:, 0] / c], order=1, mode="nearest")
            # (T1, AT3) the gate mouth. The P4a face-step offset (built to meet a level terrace) is
            # gone: on natural ground it would make a cliff at the face. (castle-ditch G1) The one
            # fixed point is the GATE LEVEL, gz: the median natural ground under the gate passage
            # (gate_passage_points), the level the castle benches its gatehouse at. Where the
            # natural ground at the mouth climbs or falls steeper than CASTLE_RAMP_GRADE, or the
            # street at the face stands off gz, it is eased: a straight chord from gz at the gate
            # face out along the gate's way to the natural street, the shortest that keeps to cart
            # grade (else the gentlest within CASTLE_RAMP_MAX, half the way to the nucleus, short
            # of any water), cut or filled along the street's width and feathered into the ground
            # beside it. It meets the gatehouse at its level and the street at its own, so neither
            # end steps; inside the grounds nothing is touched; past it the hillside is the
            # street's own to switch back (route_tree's serpentine)
            F = K + d * half
            gz = float(np.median(H(gate_passage_points(F, d))))
            to_n = float(np.hypot(*(np.asarray(self.N, dtype=float) - F)))
            Lmax = max(CASTLE_TERRACE_APRON, min(CASTLE_RAMP_MAX, 0.5 * to_n))
            sv = np.arange(0.0, Lmax + 0.1, 4.0)
            wa = self.water_all.buffer(12.0) if self.water_all is not None else None
            if wa is not None:
                wet_ = [k_ for k_, s0 in enumerate(sv) if wa.contains(Point(F + d * s0))]
                if wet_:
                    sv = sv[:max(1, wet_[0])]
            prof = H(F + np.outer(sv, d))
            L, fw, off = 0.0, 0.0, None
            mouth = sv <= CASTLE_TERRACE_APRON
            mg = float(np.abs(np.diff(prof[mouth])).max()) / 4.0 if mouth.sum() >= 2 else 0.0
            if mouth.sum() >= 2 and (mg > CASTLE_RAMP_GRADE or abs(float(prof[0]) - gz) > 0.05):
                ok = [k_ for k_ in range(1, len(sv)) if sv[k_] >= CASTLE_TERRACE_APRON - 0.1]
                if ok:
                    # (G1: a ramp from gz is never steeper than the mouth's own nature where that is gentler)
                    gr = {k_: abs(prof[k_] - gz) / sv[k_] for k_ in ok}
                    cart = [k_ for k_ in ok if gr[k_] <= min(CASTLE_RAMP_GRADE, mg + 0.005)]
                    L = float(sv[cart[0] if cart else min(ok, key=lambda k_: gr[k_])])
            if L > 0.0:
                band = (s_ >= 0.0) & (s_ <= L) & (t_ <= CASTLE_RAMP_HW + CASTLE_RAMP_FEATHER) & ~core
                sb, tb = s_[band], ts[band]
                pL = H((F + d * L)[None, :] + np.outer(tb, pn))
                off = np.zeros((n, n))
                off[band] = gz + (pL - gz) * (sb / L) - h[band]
                fw = min(CASTLE_RAMP_FEATHER,
                         max(10.0, float(np.abs(off[t_ <= CASTLE_RAMP_HW]).max()) / HOUSE_MAX_GRADE))
                lat = np.where(s_ >= 0.0, 1.0 - _smooth01(CASTLE_RAMP_HW, CASTLE_RAMP_HW + fw, t_), 0.0)
            # the scarp on the castle's ground is read off the NATURAL ground (_land_measures); the
            # town draws no rock on the castle's own grounds nor at its gate's mouth ("flat", the
            # P4a name kept: it is no longer levelled, it is the castle's to draw)
            self.castle["made"] = inside if off is None else inside | ((lat > 0.02) & (off != 0.0))
            self.castle["flat"] = inside | ((s_ >= 0.0) & (s_ <= CASTLE_TERRACE_APRON) & (t_ <= CASTLE_RAMP_HW))
            self.castle["ramp_m"], self.castle["ramp_feather_m"] = float(L), float(fw)
            self.castle["h_nat"] = h.copy()
            if off is not None:
                h = h + off * lat
            self.castle["z"], self.castle["gate_z"] = z0, gz
        self.h = h
        gy, gx = np.gradient(h, c)
        self.grade = np.hypot(gx, gy)
        for k_, v_ in self._ground_measures(h).items():     # the water on the grid and the land's measures
            setattr(self, k_, v_)

    def _land_measures(self):
        for k_, v_ in self._ground_measures(self.h, self.wet).items():
            setattr(self, k_, v_)

    def _ground_measures(self, h, wet=None):
        """(PLAN_CT CT-1: lifted unchanged from build_terrain and _land_measures, which set what it returns;
        place_castle's spot reads it off the natural ground before they run) with `wet` None the water on the
        grid (wet, stream_cells); the land's own grade (the waterline step removed: a river's bank is not a
        cliff), a macro-smoothed height for contour lanes, and the SCARP mask (PLAN_C C1): ground over
        SCARP_GRADE, contiguous, over SCARP_MIN_AREA - unbuildable, costly to route, drawn as rock,
        written out as ground.patches kind 'scarp'."""
        c, n, X, Z, out = self.c, self.n, self.X, self.Z, {}
        if wet is None:
            if self.water_main is not None:
                wet = shapely.contains_xy(self.water_main, X.ravel(), Z.ravel()).reshape(n, n)
            else:
                wet = np.zeros((n, n), dtype=bool)
            if self.streams is not None:
                sc_ = shapely.contains_xy(self.streams.buffer(c * 0.5), X.ravel(), Z.ravel()).reshape(n, n)
            else:
                sc_ = np.zeros((n, n), dtype=bool)
            out.update(wet=wet, stream_cells=sc_)
        if wet.any():
            dwet, (ii, jj) = ndimage.distance_transform_edt(wet, return_indices=True)
            hl = h[ii, jj]
            dry_d = ndimage.distance_transform_edt(~wet) * c
        else:
            hl = h
            dry_d = np.full(h.shape, 1e4)
        gy, gx = np.gradient(hl, c)
        gl = np.hypot(gx, gy)
        out.update(h_land=hl, grade_land=gl,
                   h_macro=ndimage.gaussian_filter(hl, sigma=max(3.0, 38.0 / c), mode="nearest"))
        gmy, gmx = np.gradient(out["h_macro"], c)
        out.update(gm_x=gmx, gm_z=gmy)
        # fix round C (item C): the band between the house limit and the cliff - too steep for any
        # plot, not rock - is UNBUILDABLE: no lane is laid along it, the nucleus and the crest
        # wall keep off it (it is not drawn: it is steep grass). Measured on the land lightly
        # smoothed (one cell's noise is not a hillside), opened, and only in patches that matter.
        gs = ndimage.gaussian_filter(gl, 1.0, mode="nearest")
        ub = ndimage.binary_opening((gs > HOUSE_MAX_GRADE) & ~wet, iterations=1)
        out["unbuild"] = np.zeros(h.shape, dtype=bool)
        if ub.any():
            lab_u, ku = ndimage.label(ub)
            if ku:
                cu_ = np.bincount(lab_u.ravel())
                keep_u = np.nonzero(cu_ * c * c >= UNBUILD_MIN_AREA)[0]
                keep_u = keep_u[keep_u > 0]
                if len(keep_u):
                    out["unbuild"] = np.isin(lab_u, keep_u)
        m = gl > SCARP_GRADE
        if self.landform != "incised_loop":
            m &= dry_d > 12.0         # the bank's last metres down to the water are a bank
        m &= ~wet
        if self.castle and self.castle.get("made") is not None:
            # (P4a fix F2) on the castle's made ground (terrace, apron, ramp) the scarp is the
            # NATURAL ground's: the apron is never a cliff (no rock at the gate, no curtain opened
            # round it); the terrace and the ramp themselves are never rock
            gny, gnx = np.gradient(self.castle["h_nat"], c)
            nat = (np.hypot(gnx, gny) > SCARP_GRADE) & ~wet
            if self.landform != "incised_loop":
                nat &= dry_d > 12.0
            made = ndimage.binary_dilation(self.castle["made"], iterations=2)
            m = np.where(made, nat & ~ndimage.binary_dilation(self.castle["flat"], iterations=1), m)
        m = ndimage.binary_opening(m, iterations=1)
        out.update(scarp=np.zeros(h.shape, dtype=bool), scarp_poly=None)
        if m.any():
            lab, k = ndimage.label(m, structure=np.ones((3, 3)))
            if k:
                cnt = np.bincount(lab.ravel())
                keep = np.nonzero(cnt * c * c >= SCARP_MIN_AREA)[0]
                keep = keep[keep > 0]
                if len(keep):
                    out["scarp"] = np.isin(lab, keep)
                    g = self._mask_poly(out["scarp"])
                    if g is not None and not g.is_empty:
                        out["scarp_poly"] = g
                        shapely.prepare(out["scarp_poly"])
        return out

    def _mask_poly(self, mask):
        """A boolean grid mask as smooth polygons (F3-B1: diagonal edges straightened, corners
        rounded, and every masked cell centre kept covered)."""
        c = self.c
        boxes = []
        for i in np.nonzero(mask.any(axis=1))[0]:
            d = np.diff(np.concatenate([[0], mask[i].astype(np.int8), [0]]))
            for a, b in zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]):
                boxes.append(box((a - 0.5) * c, (i - 0.5) * c, (b - 0.5) * c, (i + 0.5) * c))
        if not boxes:
            return None
        raw = unary_union(boxes)
        g = raw.buffer(c * MASK_BUF_OUT, quad_segs=4).buffer(-c * MASK_BUF_IN, quad_segs=4)
        g = g.simplify(c * MASK_SIMPLIFY_CELLS, preserve_topology=True)
        polys = []
        for p in _polys_of(g):
            ext = _chaikin_ring(_chaikin_ring(p.exterior.coords, c * MASK_CHAIKIN_CAP),
                                c * (0.5 * MASK_CHAIKIN_CAP))
            if len(ext) < 3:
                continue
            holes = []
            for r in p.interiors:
                hr = _chaikin_ring(_chaikin_ring(r.coords, c * MASK_CHAIKIN_CAP),
                                   c * (0.5 * MASK_CHAIKIN_CAP))
                if len(hr) >= 3:
                    holes.append(hr)
            q = Polygon(ext, holes)
            if not q.is_valid:
                q = q.buffer(0)
            polys.extend(_polys_of(q.simplify(0.15, preserve_topology=True)))
        g = unary_union(polys) if polys else raw.buffer(c * 0.1, quad_segs=4)
        if not g.is_valid:
            g = g.buffer(0)
        ii, jj = np.nonzero(mask)
        cx = jj.astype(float) * c
        cz = ii.astype(float) * c
        miss = ~shapely.contains_xy(g, cx, cz)
        if miss.any():
            need = float(np.max(shapely.distance(g, shapely.points(cx[miss], cz[miss]))))
            g = g.buffer(need + max(0.45, c * 0.12), quad_segs=4).simplify(0.15, preserve_topology=True)
            miss2 = ~shapely.contains_xy(g, cx, cz)
            if miss2.any():
                need2 = float(np.max(shapely.distance(g, shapely.points(cx[miss2], cz[miss2]))))
                g = g.buffer(need2 + 0.3, quad_segs=4)
        g = g.intersection(self.mapbox)
        return g if not g.is_empty else None

    def _sample9(self, poly):
        """(max land grade, height span) over a footprint: its 4 corners, 4 mid-edges and centre,
        by index lookup (AFTER ARGON 10: never rasterise a polygon per candidate)."""
        cs = poly.exterior.coords[:4] if hasattr(poly, "exterior") else poly
        (x0, z0), (x1, z1), (x2, z2), (x3, z3) = [(float(p[0]), float(p[1])) for p in cs]
        xs = (x0, x1, x2, x3, (x0 + x1) * 0.5, (x1 + x2) * 0.5, (x2 + x3) * 0.5, (x3 + x0) * 0.5,
              (x0 + x1 + x2 + x3) * 0.25)
        zs = (z0, z1, z2, z3, (z0 + z1) * 0.5, (z1 + z2) * 0.5, (z2 + z3) * 0.5, (z3 + z0) * 0.5,
              (z0 + z1 + z2 + z3) * 0.25)
        n1, ic = self.n - 1, 1.0 / self.c
        gl, hl, sc = self.grade_land, self.h_land, self.scarp
        gmax, hmin, hmax, scar = 0.0, 1e9, -1e9, False
        for x, z in zip(xs, zs):
            i = int(z * ic + 0.5)
            j = int(x * ic + 0.5)
            i = 0 if i < 0 else (n1 if i > n1 else i)
            j = 0 if j < 0 else (n1 if j > n1 else j)
            g = gl[i, j]
            hv = hl[i, j]
            if g > gmax:
                gmax = g
            if hv < hmin:
                hmin = hv
            if hv > hmax:
                hmax = hv
            if sc[i, j]:
                scar = True
        return float(gmax), float(hmax - hmin), scar

    def _hits_unbuild(self, poly):
        """True when any of the 9 footprint sample points (same grid lookup as _sample9) stands on
        self.unbuild."""
        ub = getattr(self, "unbuild", None)
        if ub is None:
            return False
        cs = poly.exterior.coords[:4] if hasattr(poly, "exterior") else poly
        (x0, z0), (x1, z1), (x2, z2), (x3, z3) = [(float(p[0]), float(p[1])) for p in cs]
        xs = (x0, x1, x2, x3, (x0 + x1) * 0.5, (x1 + x2) * 0.5, (x2 + x3) * 0.5, (x3 + x0) * 0.5,
              (x0 + x1 + x2 + x3) * 0.25)
        zs = (z0, z1, z2, z3, (z0 + z1) * 0.5, (z1 + z2) * 0.5, (z2 + z3) * 0.5, (z3 + z0) * 0.5,
              (z0 + z1 + z2 + z3) * 0.25)
        n1, ic = self.n - 1, 1.0 / self.c
        for x, z in zip(xs, zs):
            i = int(z * ic + 0.5)
            j = int(x * ic + 0.5)
            i = 0 if i < 0 else (n1 if i > n1 else i)
            j = 0 if j < 0 else (n1 if j > n1 else j)
            if ub[i, j]:
                return True
        return False

    def _line_field(self, pts):
        """(distance m, arc position m) from every grid node to a polyline, by a distance
        transform over the polyline's samples (fast; error well under a cell)."""
        n, c = self.n, self.c
        ln = _Line(pts)
        step = c / 3.0
        ss = np.arange(0.0, ln.L + step, step)
        xs = np.interp(ss, ln.cum, ln.p[:, 0])
        zs = np.interp(ss, ln.cum, ln.p[:, 1])
        jj = np.rint(xs / c).astype(int)
        ii = np.rint(zs / c).astype(int)
        ok = (ii >= 0) & (ii < n) & (jj >= 0) & (jj < n)
        if not ok.any():
            # wholly off the grid: measure to the nearest sample directly
            P = np.stack([xs, zs], 1)[:: max(1, len(xs) // 200)]
            d = np.min(np.hypot(self.X[..., None] - P[:, 0], self.Z[..., None] - P[:, 1]), axis=-1)
            return d, np.zeros((n, n))
        mark = np.zeros((n, n), dtype=bool)
        SX = np.zeros((n, n))
        SZ = np.zeros((n, n))
        SS = np.zeros((n, n))
        SX[ii[ok], jj[ok]] = xs[ok]
        SZ[ii[ok], jj[ok]] = zs[ok]
        SS[ii[ok], jj[ok]] = ss[ok]
        mark[ii[ok], jj[ok]] = True
        _d, (ri, rj) = ndimage.distance_transform_edt(~mark, return_indices=True)
        dist = np.hypot(self.X - SX[ri, rj], self.Z - SZ[ri, rj])
        return dist, SS[ri, rj]

    def height_at(self, x, z):
        return float(ndimage.map_coordinates(self.h, [[z / self.c], [x / self.c]], order=1,
                                             mode="nearest")[0])

    # ------------------------------------------------------------------------------------
    # 3c. ROUTING
    # ------------------------------------------------------------------------------------
    def cell_of(self, p):
        i = int(round(min(max(p[1], 0), self.size) / self.c))
        j = int(round(min(max(p[0], 0), self.size) / self.c))
        return min(i, self.n - 1) * self.n + min(j, self.n - 1)

    def cell_xy(self, k):
        i, j = divmod(int(k), self.n)
        return np.array([min(j * self.c, self.size), min(i * self.c, self.size)])

    def make_costs(self, block=None, extra=None):
        n = self.n
        passable = ~self.wet
        if self.crossing_corr is not None:
            passable = passable | self.corr_cells
        if block is not None:
            passable = passable & ~block
        node = 1.0 + 3.0 * self.grade + 0.25 * np.array(self._woods_grid())
        node = node + np.where(self.stream_cells, 4.0, 0.0)
        sc = self.scarp.copy()
        if getattr(self, "gorge", None) is not None:
            # fix round C (N9): a road never runs along a gorge's floor - the gorge band costs as
            # the scarp does (outside the bridge corridor and round the entries)
            if getattr(self, "gorge_cells", None) is None:
                self.gorge_cells = self._gorge_deep & ~self.wet
            sc |= self.gorge_cells
        if sc.any():
            # AFTER ARGON revC 4: the scarp is a heavy COST, never a wall - a rim entry above a
            # cliff must still join (a hard cap left trace() with no route). Free round each entry
            # point (its road starts there) and inside the crossing corridor (the bridge spans it).
            rr = int(math.ceil(SCARP_ENTRY_CLEAR / self.c))
            for e in self.entries:
                i, j = int(round(e["pt"][1] / self.c)), int(round(e["pt"][0] / self.c))
                sc[max(0, i - rr):i + rr + 1, max(0, j - rr):j + rr + 1] = False
            steep_ents, _ent_taper = self._steep_entry_info()
            if steep_ents:
                rr_st = int(math.ceil(ENTRY_STEEP_TRACK_LEN / self.c))
                for ex, ez in steep_ents:
                    i, j = int(round(ez / self.c)), int(round(ex / self.c))
                    sc[max(0, i - rr_st):i + rr_st + 1, max(0, j - rr_st):j + rr_st + 1] = False
            if self.crossing_corr is not None:
                sc &= ~self.corr_cells
            node = node + np.where(sc, SCARP_COST, 0.0)
        self.scarp_route = sc if sc.any() else None    # (F3-D: where a step over a cart's grade is barred)
        if extra is not None:
            node = node + extra
        self.passable = passable
        self.node_cost = node
        return passable, node

    def _steep_entry_info(self):
        if hasattr(self, "_steep_ent_cache"):
            return self._steep_ent_cache
        if self.kind == "Village" or self.landform == "flat" or not self.entries:
            self._steep_ent_cache = ([], None)
            return self._steep_ent_cache
        steep_ents = []
        for e in self.entries:
            ex, ez = float(e["pt"][0]), float(e["pt"][1])
            near = (self.X - ex) ** 2 + (self.Z - ez) ** 2 <= ENTRY_STEEP_TRACK_LEN ** 2
            if near.any() and float(self.grade_land[near].max()) > PULL_MAX_GRADE:
                steep_ents.append((ex, ez))
        if not steep_ents:
            self._steep_ent_cache = ([], None)
            return self._steep_ent_cache
        dmin = np.full((self.n, self.n), 1e9, dtype=float)
        for ex, ez in steep_ents:
            dmin = np.minimum(dmin, np.hypot(self.X - ex, self.Z - ez))
        taper = _smooth01(0.5 * ENTRY_STEEP_TRACK_LEN, ENTRY_STEEP_TRACK_LEN, dmin)
        self._steep_ent_cache = (steep_ents, taper)
        return self._steep_ent_cache

    def _woods_grid(self):
        if not hasattr(self, "_wg"):
            rx, rz = self.X - self.C[0], self.Z - self.C[1]
            b = (np.degrees(np.arctan2(rx, -rz)) % 360.0)
            k = ((b + 22.5) // 45).astype(int) % 8
            w = np.array(self.woods_oct)[k]
            r = np.hypot(rx, rz) / self.R
            self._wg = w * _smooth01(0.3, 0.9, r)
        return self._wg

    def dijkstra(self, sources):
        """sources: list of (cell, offset). Returns (dist, pred, virt) over cells; virt is the
        virtual root index."""
        n = self.n
        Nn = n * n
        idx = np.arange(Nn).reshape(n, n)
        h, P, nc = self.h, self.passable, self.node_cost
        hl = self.h_land
        if getattr(self, "h_deck", None) is not None:
            h = hl = self.h_deck            # an incised loop: the gorge bridge's level deck
        _steep_ents, ent_taper = self._steep_entry_info()
        bdr = None
        if ent_taper is not None:
            bdr = np.zeros((n, n), dtype=bool)
            bdr[0, :] = True
            bdr[-1, :] = True
            bdr[:, 0] = True
            bdr[:, -1] = True
        rows, cols, ws = [], [], []
        c = self.c
        K = 260.0
        scr = getattr(self, "scarp_route", None)
        for di, dj in ((0, 1), (1, 0), (1, 1), (1, -1)):
            i1 = n - di
            j0, j1 = max(0, -dj), n - max(0, dj)
            A = idx[0:i1, j0:j1]
            B = idx[di:i1 + di, j0 + dj:j1 + dj]
            L = c * math.hypot(di, dj)
            dh = h[di:i1 + di, j0 + dj:j1 + dj] - h[0:i1, j0:j1]
            g2 = (dh / L) ** 2
            # PLAN_C C2 / AFTER ARGON 4: two slopes - the gentle quadratic, and beyond the knee a
            # very steep one, so a street takes the diagonal along the hill wherever one exists
            # (no hard cap: an unavoidable short climb still joins)
            # (measured on the LAND height: the waterline step under a bridge is not a climb)
            dhl = hl[di:i1 + di, j0 + dj:j1 + dj] - hl[0:i1, j0:j1]
            gs = np.maximum(0.0, np.abs(dhl) / L - ROUTE_GRADE_KNEE)
            if ent_taper is not None:
                gs = gs * (0.5 * (ent_taper[0:i1, j0:j1] + ent_taper[di:i1 + di, j0 + dj:j1 + dj]))
            w = L * (0.5 * (nc[0:i1, j0:j1] + nc[di:i1 + di, j0 + dj:j1 + dj]) + K * g2
                     + ROUTE_STEEP_K * gs * gs)
            if scr is not None:
                # F3-D: never down a cliff face - a step on the scarp steeper than a cart's grade
                on_sc = scr[0:i1, j0:j1] | scr[di:i1 + di, j0 + dj:j1 + dj]
                w = w + np.where(on_sc & (np.abs(dhl) > ROAD_CART_GRADE * L), SCARP_STEEP_COST, 0.0)
            if bdr is not None:
                both_bdr = bdr[0:i1, j0:j1] & bdr[di:i1 + di, j0 + dj:j1 + dj]
                if both_bdr.any():
                    w = w + np.where(both_bdr, 40.0 * L, 0.0)
            ok = P[0:i1, j0:j1] & P[di:i1 + di, j0 + dj:j1 + dj]
            rows.append(A[ok])
            cols.append(B[ok])
            ws.append(w[ok])
        virt = Nn
        for cell, off in sources:
            rows.append(np.array([virt]))
            cols.append(np.array([cell]))
            ws.append(np.array([max(1e-6, off)]))
        r = np.concatenate(rows)
        cc = np.concatenate(cols)
        ww = np.concatenate(ws)
        M = csr_matrix((ww, (r, cc)), shape=(Nn + 1, Nn + 1))
        dist, pred = dijkstra(M, directed=False, indices=virt, return_predecessors=True)
        return dist, pred, virt

    def trace(self, pred, virt, cell):
        path = [cell]
        guard = 0
        while True:
            p = pred[path[-1]]
            if p < 0:
                return None
            if p == virt:
                return path
            path.append(int(p))
            guard += 1
            if guard > self.n * self.n:
                return None

    def line_cost(self, a, b, gmax=None, scarp_ok=True):
        """The routing cost of the straight chord a -> b (the edge cost of dijkstra). With gmax,
        a chord whose own worst step is steeper than gmax costs inf; with scarp_ok False, so does
        one touching the scarp (PLAN_C C2: pull may not straighten a switchback up the hill)."""
        c = self.c
        L = float(np.hypot(*(b - a)))
        m = max(2, int(math.ceil(L / (c * 0.5))))
        t = np.linspace(0, 1, m + 1)
        xs = a[0] + (b[0] - a[0]) * t
        zs = a[1] + (b[1] - a[1]) * t
        ii = np.clip(np.rint(zs / c).astype(int), 0, self.n - 1)
        jj = np.clip(np.rint(xs / c).astype(int), 0, self.n - 1)
        if not self.passable[ii, jj].all():
            return float("inf")
        if not scarp_ok and self.scarp[ii, jj].any():
            return float("inf")
        hd = getattr(self, "h_deck", None)
        hh = ndimage.map_coordinates(self.h if hd is None else hd, [zs / c, xs / c], order=1, mode="nearest")
        seg = L / m
        dh = np.diff(hh)
        # the steep part on the LAND height (a bridge's waterline step is not a climb)
        hhl = ndimage.map_coordinates(self.h_land if hd is None else hd, [zs / c, xs / c], order=1,
                                      mode="nearest")
        g = np.abs(np.diff(hhl)) / seg
        if gmax is not None and len(g) and float(g.max()) > gmax:
            return float("inf")
        gs = np.maximum(0.0, g - ROUTE_GRADE_KNEE)
        _steep_ents, ent_taper = self._steep_entry_info()
        if ent_taper is not None and len(gs):
            et = ndimage.map_coordinates(ent_taper, [zs / c, xs / c], order=1, mode="nearest")
            gs = gs * (0.5 * (et[:-1] + et[1:]))
        ncs = self.node_cost[ii, jj]
        return float(np.sum(seg * (0.5 * (ncs[:-1] + ncs[1:]) + 260.0 * (dh / seg) ** 2
                                   + ROUTE_STEEP_K * gs * gs)))

    def pull(self, pts, D):
        """String-pull a cell path (pts, cumulative costs D) with its ends fixed. On hill ground a
        chord may not be steeper than PULL_MAX_GRADE (or than the path it replaces), nor touch a
        scarp the path kept off (AFTER ARGON revC 4)."""
        m = len(pts)
        if m <= 2:
            return pts
        hill = self.landform != "flat"
        steep_ents = ()
        if hill:
            c = self.c
            ii = np.clip(np.rint(pts[:, 1] / c).astype(int), 0, self.n - 1)
            jj = np.clip(np.rint(pts[:, 0] / c).astype(int), 0, self.n - 1)
            hp = (self.h_land if getattr(self, "h_deck", None) is None else self.h_deck)[ii, jj]
            sl = np.hypot(*np.diff(pts, axis=0).T)
            stepg = np.abs(np.diff(hp)) / np.maximum(sl, 1e-6)
            onsc = self.scarp[ii, jj]
            steep_ents, _ = self._steep_entry_info()
        out = [0]
        i = 0
        while i < m - 1:
            def ok(j):
                # short legs straighten readily: a switchback a few cells long is grid noise
                L = float(np.hypot(*(pts[j] - pts[i])))
                f = 1.03 if L > 10 * self.c else 1.35
                if hill:
                    gm = max(PULL_MAX_GRADE, float(stepg[i:j].max()) if j > i else 0.0)
                    sc_allow = bool(onsc[i:j + 1].any())
                    if steep_ents and L <= ENTRY_STEEP_TRACK_LEN:
                        if any(math.hypot(pts[i, 0] - ex, pts[i, 1] - ez) <= 2.5
                               or math.hypot(pts[j, 0] - ex, pts[j, 1] - ez) <= 2.5
                               for ex, ez in steep_ents):
                            gm = max(gm, 0.45)
                            sc_allow = True
                    cost = self.line_cost(pts[i], pts[j], gmax=gm + 0.02, scarp_ok=sc_allow)
                else:
                    cost = self.line_cost(pts[i], pts[j])
                return cost <= abs(D[j] - D[i]) * f + 0.6 * self.c
            step, lo = 1, i + 1
            hi = None
            while True:
                j = min(m - 1, i + step)
                if ok(j):
                    lo = j
                    if j == m - 1:
                        break
                    step *= 2
                else:
                    hi = j
                    break
            if hi is not None:
                while hi - lo > 1:
                    mid = (lo + hi) // 2
                    if ok(mid):
                        lo = mid
                    else:
                        hi = mid
            out.append(lo)
            i = lo
        return pts[out]

    def route_tree(self, sources, targets, smooth=1):
        """Least-cost routes from `targets` [(cell, exact_pt, rank_type)] back to the sources.
        Returns polylines [(coords, type)] split into chains between junctions."""
        dist, pred, virt = self.dijkstra(sources)
        parent = {}
        rank = {}
        leaves = []
        exact = {}
        for cell, pt, typ in targets:
            path = self.trace(pred, virt, cell)
            if path is None:
                self.notes.append("no route to a road end at (%.0f, %.0f)" % (pt[0], pt[1]))
                continue
            if dist[cell] >= SCARP_STEEP_COST:
                self._note_once("no way round the cliff: the %s to (%.0f, %.0f) crosses the scarp (F3-D)"
                                % (typ.replace("_", " "), pt[0], pt[1]))
            leaves.append(path[0])
            exact[path[0]] = pt
            rk = ROAD_RANK[typ]
            for k in range(len(path)):
                rank[path[k]] = max(rank.get(path[k], -1), rk)
                if k + 1 < len(path):
                    parent[path[k]] = path[k + 1]
            parent.setdefault(path[-1], None)
        kids = {}
        for ch, pa in parent.items():
            if pa is not None:
                kids[pa] = kids.get(pa, 0) + 1
        roots = [k for k, v in parent.items() if v is None]
        junction = set(roots) | set(leaves) | {k for k, v in kids.items() if v >= 2}
        children = {}
        for ch, pa in sorted(parent.items()):
            if pa is not None:
                children.setdefault(pa, []).append(ch)

        def _jdirs(J, Jpt, skip):
            # (F3-C2: the ways the other roads leave junction J, so a serpentine ending there
            # never meets them in a sharp V)
            dirs = []
            for kd in children.get(J, []):
                if kd == skip:
                    continue
                cur, hops = kd, 0
                while hops < 6 and len(children.get(cur, [])) == 1:
                    cur = children[cur][0]
                    hops += 1
                dirs.append(np.array(self.cell_xy(cur), dtype=float) - Jpt)
            if parent.get(J) is None:
                for L_ in self.lines:
                    lg = LineString(L_["coords"])
                    if lg.length < 5.0 or lg.distance(Point(Jpt)) > 1.5:
                        continue
                    s_ = lg.project(Point(Jpt))
                    for ds_ in (-SERP_JUNCTION_SPAN, SERP_JUNCTION_SPAN):
                        q_ = lg.interpolate(min(max(s_ + ds_, 0.0), lg.length))
                        v_ = np.array([q_.x, q_.y]) - Jpt
                        if float(np.hypot(*v_)) > 3.0:
                            dirs.append(v_)
            return dirs

        out = []
        seen = set()
        for start in sorted(junction):     # (fix round C, item G: never set order)
            if parent.get(start) is None:
                continue
            chain = [start]
            cur = start
            while True:
                nx = parent[cur]
                chain.append(nx)
                if nx in junction or parent.get(nx) is None:
                    break
                cur = nx
            key = (chain[0], chain[-1])
            if key in seen:
                continue
            seen.add(key)
            pts = np.array([self.cell_xy(k) for k in chain])
            if chain[0] in exact:
                pts[0] = exact[chain[0]]
            if chain[-1] in exact:
                pts[-1] = exact[chain[-1]]      # another road's end lay on this one's way
            elif chain[-1] in self._root_exact:
                pts[-1] = self._root_exact[chain[-1]]
            D = dist[np.array(chain)]
            pp = self.pull(pts, D)
            typ = max(rank.get(k, 0) for k in chain[:-1]) if len(chain) > 1 else rank.get(chain[0], 0)
            tname = [t for t, r in ROAD_RANK.items() if r == typ][0]
            # (the way the road runs on past this chain's end, toward the root: F3-C joins a
            # serpentine to it without a kink)
            tail = None
            nxt_k, hops = chain[-1], 0
            while parent.get(nxt_k) is not None and hops < 6:
                nxt_k = parent[nxt_k]
                hops += 1
            if hops >= 2:
                tail = np.array(self.cell_xy(nxt_k)) - pts[-1]
            if self.landform != "flat" and len(pp) > 2:
                # fix round C (the user, N5): long legs along the hill and few tight turns,
                # never a sawtooth of short ones (F3-C: a climb too steep for a cart is laid
                # again as a serpentine, its hairpins sized to the road's width)
                self._relax_serp = False
                avoid = (_jdirs(chain[0], pp[0], None), _jdirs(chain[-1], pp[-1], chain[-2]))
                pp0 = pp
                pp = self._relax_route(pp, hw=ROAD_HW.get(tname, 3.6), tail=tail, avoid=avoid)
                if self._cliff_steep(pp) and not self._cliff_steep(pp0):
                    pp, self._relax_serp = pp0, False     # (F3-D: never eased down a cliff face)
            serp_here = self.landform != "flat" and getattr(self, "_relax_serp", False)
            self._relax_serp = False
            if self.landform != "flat" and len(pp) > 2:
                # F3-C2 (the user: "I don't see how these roads care for the topography at all"):
                # a road climbing straight across the contours of gentle hill ground leans along them
                others = [LineString(L_["coords"]) for L_ in self.lines if len(L_["coords"]) >= 2]
                others += [LineString(o_[0]) for o_ in out if len(o_[0]) >= 2]
                lean = self._lean_route(pp, others)
                if lean is not None and not (self._cliff_steep(lean) and not self._cliff_steep(pp)):
                    pp = lean
                    serp_here = True         # (its curves are kept as laid, like a serpentine's)
            pp_laid = pp
            if len(pp) > 2:
                # cell-sized jogs the pull left are noise, not the lie of the land
                # (on hill ground a lighter hand: a bend there is the lie of the land)
                tol = self.c * (0.8 if self.landform == "flat" else 0.4)
                if serp_here:
                    # F3-C2: a serpentine is laid in ~3 m steps on its own curves; simplified at
                    # the cell's tolerance its hairpins became 70-degree chords (Great Ludbourne's
                    # "Z corners"): only the collinear points go
                    tol = 0.1
                sp = np.array(LineString(pp).simplify(tol).coords)
                if len(sp) >= 2 and self._dry_ok(sp):
                    pp = sp
            if smooth and len(pp) > 2:
                sm = _chaikin(pp, smooth)
                if self._dry_ok(sm):
                    pp = sm
            if len(pp) > 2 and (np.any(pp[1:-1] < ROAD_EDGE_MIN)
                                or np.any(pp[1:-1] > self.size - ROAD_EDGE_MIN)):
                clamped = pp.copy()
                clamped[1:-1] = np.clip(clamped[1:-1], ROAD_EDGE_MIN, self.size - ROAD_EDGE_MIN)
                if self._dry_ok(clamped):
                    pp = clamped
            if len(pp) >= 3:
                pp = self._drop_short_loops(pp)
            if (len(pp) >= 2 and parent.get(chain[-1]) is None and getattr(self, "_serp_paths", None)
                    and any(float(np.min(np.hypot(sp[:, 0] - pp[-1][0], sp[:, 1] - pp[-1][1]))) <= 8.0
                            for sp in self._serp_paths)):
                # F3-C2: a road joining a serpentine meets it square enough, never in a sharp V
                ov = self._open_v(pp, _jdirs(chain[-1], pp[-1], chain[-2] if len(chain) > 1 else None))
                if ov is not None:
                    pp = ov
            if self._cliff_steep(pp) and not self._cliff_steep(pp_laid):
                pp = pp_laid       # (F3-D: the smoothing cut a corner down the cliff face: kept as laid)
            out.append((pp, tname))
        return out

    def _open_v(self, pp, dirs, back=SERP_V_BACK):
        """The polyline with its last `back` metres bent (a quadratic curve) so it arrives at its end
        at SERP_JUNCTION_V_DEG + 35 or more from each of `dirs` (the ways the road it joins leaves
        that point); None when it already does, or the bend leaves the land a road may use."""
        p = np.asarray(pp, dtype=float)
        J = p[-1]
        cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
        if cum[-1] < back + 5.0:
            return None
        sA = cum[-1] - back
        A = np.array([np.interp(sA, cum, p[:, 0]), np.interp(sA, cum, p[:, 1])])
        sv = cum[-1] - SERP_JUNCTION_SPAN
        v = np.array([np.interp(sv, cum, p[:, 0]), np.interp(sv, cum, p[:, 1])]) - J
        v = v / max(1e-9, float(np.hypot(*v)))
        tight = None
        for d in dirs:
            d = np.asarray(d, dtype=float)
            nd = float(np.hypot(*d))
            if nd < 1e-6:
                continue
            d = d / nd
            ang = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(v, d))))))
            if ang < SERP_JUNCTION_V_DEG and (tight is None or ang < tight[0]):
                tight = (ang, d)
        if tight is None:
            return None
        d = tight[1]
        sgn = 1.0 if (d[0] * v[1] - d[1] * v[0]) >= 0 else -1.0
        a = math.radians(SERP_JUNCTION_V_DEG + 35.0) * sgn
        vn = np.array([d[0] * math.cos(a) - d[1] * math.sin(a), d[0] * math.sin(a) + d[1] * math.cos(a)])
        for dd in dirs:
            dd = np.asarray(dd, dtype=float)
            if float(np.dot(vn, dd)) / max(1e-9, float(np.hypot(*dd))) > math.cos(math.radians(SERP_JUNCTION_V_DEG)):
                return None              # (no way in clear of both: leave it)
        C = J + vn * (0.5 * back)
        tt = np.linspace(0.0, 1.0, max(4, int(back / 2.5)) + 1)[:, None]
        curve = (1 - tt) ** 2 * A + 2 * tt * (1 - tt) * C + tt * tt * J
        i0 = int(np.searchsorted(cum, sA, side="right"))
        new = np.vstack([p[:i0], curve])
        c = self.c
        ii = np.clip(np.rint(curve[:, 1] / c).astype(int), 0, self.n - 1)
        jj = np.clip(np.rint(curve[:, 0] / c).astype(int), 0, self.n - 1)
        if not self.passable[ii, jj].all() or not self._dry_ok(new) or not LineString(new).is_simple:
            return None
        return new

    def _drop_short_loops(self, pts):
        """F3-B3: drop any closed self-intersection loop or near-closed knot shorter than
        ROAD_LOOP_MIN_LEN whose two ends lie within ROAD_LOOP_END_GAP, keeping endpoints fixed."""
        p = np.asarray(pts, dtype=float)
        if len(p) < 3:
            return p

        def _hit_xy(g):
            if g is None or g.is_empty:
                return None
            if g.geom_type == "Point":
                return (float(g.x), float(g.y))
            if g.geom_type in ("LineString", "LinearRing"):
                cs = list(g.coords)
                return (float(cs[0][0]), float(cs[0][1])) if cs else None
            for sub in getattr(g, "geoms", ()):
                q = _hit_xy(sub)
                if q is not None:
                    return q
            return None

        hd = getattr(self, "h_deck", None)
        H_grid = self.h_land if hd is None else hd
        c = self.c
        for _pass in range(8):
            if len(p) < 3:
                break
            d_con = np.hypot(*np.diff(p, axis=0).T)
            keep = np.concatenate([[True], d_con > 1e-4])
            keep[-1] = True
            p = p[keep]
            if len(p) >= 3 and float(np.hypot(*(p[-1] - p[-2]))) <= 1e-4:
                p = np.vstack([p[:-2], p[-1:]])
            if len(p) < 3:
                break
            seg = np.hypot(*np.diff(p, axis=0).T)
            cum = np.concatenate([[0.0], np.cumsum(seg)])
            if cum[-1] < 1.0:
                break
            spliced = False
            if not LineString(p).is_simple:
                n_s = len(p) - 1
                for i in range(n_s - 2):
                    s1 = LineString([p[i], p[i + 1]])
                    for j in range(i + 2, n_s):
                        if i == 0 and j == n_s - 1 and float(np.hypot(*(p[-1] - p[0]))) < 1e-4:
                            continue
                        s2 = LineString([p[j], p[j + 1]])
                        if not s1.intersects(s2):
                            continue
                        xy = _hit_xy(s1.intersection(s2))
                        if xy is None:
                            continue
                        sa = float(cum[i]) + math.hypot(xy[0] - p[i, 0], xy[1] - p[i, 1])
                        sb = float(cum[j]) + math.hypot(xy[0] - p[j, 0], xy[1] - p[j, 1])
                        if 0.0 <= sb - sa < ROAD_LOOP_MIN_LEN:
                            cand = np.vstack([p[:i + 1], [[xy[0], xy[1]]], p[j + 1:]])
                            cand[0] = p[0]
                            cand[-1] = p[-1]
                            if self._dry_ok(cand):
                                p = cand
                                spliced = True
                                break
                    if spliced:
                        break
            if spliced:
                continue
            best = None
            nv = len(p)
            brgs = [_brg(float(p[k + 1, 0] - p[k, 0]), float(p[k + 1, 1] - p[k, 1]))
                    for k in range(nv - 1)]
            for a in range(nv - 2):
                for b in range(a + 2, nv):
                    L_loop = float(cum[b] - cum[a])
                    if L_loop >= ROAD_LOOP_MIN_LEN:
                        break
                    gap = float(np.hypot(*(p[b] - p[a])))
                    if gap > ROAD_LOOP_END_GAP or L_loop < max(gap + 3.5, 2.4 * gap):
                        continue
                    if a == 0 and b == nv - 1 and gap < 1e-4:
                        continue
                    tot_turn = 0.0
                    for k in range(a + 1, b):
                        tot_turn += (brgs[k] - brgs[k - 1] + 180.0) % 360.0 - 180.0
                    mid = 0.5 * (p[a] + p[b])
                    ii_m = int(np.clip(round(mid[1] / c), 0, self.n - 1))
                    jj_m = int(np.clip(round(mid[0] / c), 0, self.n - 1))
                    if not self.passable[ii_m, jj_m]:
                        continue
                    near_ent = any(math.hypot(mid[0] - e["pt"][0], mid[1] - e["pt"][1]) <= ENTRY_STEEP_TRACK_LEN
                                   for e in self.entries)
                    hh_ab = ndimage.map_coordinates(H_grid, [[p[a, 1] / c, p[b, 1] / c],
                                                             [p[a, 0] / c, p[b, 0] / c]],
                                                    order=1, mode="nearest")
                    g_ch = abs(float(hh_ab[1] - hh_ab[0])) / max(gap, 1e-6) if gap >= 0.25 else 0.0
                    if not (abs(tot_turn) >= 195.0 or near_ent or g_ch <= PULL_MAX_GRADE + 0.03):
                        continue
                    cand = np.vstack([p[:a + 1], p[b:]])
                    cand[0] = p[0]
                    cand[-1] = p[-1]
                    if len(cand) > 2 and (np.any(cand[1:-1] < ROAD_EDGE_MIN)
                                          or np.any(cand[1:-1] > self.size - ROAD_EDGE_MIN)):
                        continue
                    if not self._dry_ok(cand):
                        continue
                    if best is None or L_loop > best[0]:
                        best = (L_loop, cand)
            if best is not None:
                p = best[1]
            else:
                break
        return p

    def _route_grades(self, pts):
        """(per-segment grade on the land/deck height, per-vertex passable, per-vertex scarp)."""
        c = self.c
        hd = getattr(self, "h_deck", None)
        hh = ndimage.map_coordinates(self.h_land if hd is None else hd, [pts[:, 1] / c, pts[:, 0] / c],
                                     order=1, mode="nearest")
        L = np.maximum(np.hypot(*np.diff(pts, axis=0).T), 1e-6)
        ii = np.clip(np.rint(pts[:, 1] / c).astype(int), 0, self.n - 1)
        jj = np.clip(np.rint(pts[:, 0] / c).astype(int), 0, self.n - 1)
        return np.abs(np.diff(hh)) / L, self.passable[ii, jj], self.scarp[ii, jj]

    def _relax_route(self, pp, hw=3.6, tail=None, avoid=None):
        """Fix round C (the user, N5: "the road zig zags pretty extremely, wouldn't it do more long
        stretches along the contour lines with narrow hairpins?"). A grid route on a hill is a
        sawtooth of cell-sized legs the string-pull may not straighten (each chord is steeper than
        the jogs it replaces). Relax it: resample, then smooth each vertex toward its neighbours,
        a vertex moving only where neither of its legs then climbs steeper than the route's own
        limit (PULL_MAX_GRADE, or what that leg already climbed) and it stays off the water and the
        scarp - so the jogs melt into long legs and a real switchback keeps its turn, rounded.
        Then a coarser simplification under the same grade test. The ends never move."""
        c = self.c
        ln = _Line(pp)
        if ln.L < 6 * c:
            return pp
        m = max(3, int(ln.L / c))
        ss = np.linspace(0.0, ln.L, m + 1)
        pts = np.array([ln.pt(s) for s in ss])
        _g0, ok0, sc0 = self._route_grades(pts)
        hd0 = getattr(self, "h_deck", None)
        if getattr(self, "_h_route", None) is None or self._h_route[0] is not hd0:
            self._h_route = (hd0, ndimage.gaussian_filter(self.h_land if hd0 is None else hd0, 1.0, mode="nearest"))
        hp0 = ndimage.map_coordinates(self._h_route[1], [pts[:, 1] / c, pts[:, 0] / c], order=1, mode="nearest")
        g0 = np.abs(np.diff(hp0)) / np.maximum(np.hypot(*np.diff(pts, axis=0).T), 1e-6)
        cap_base = np.maximum(PULL_MAX_GRADE, np.maximum(np.concatenate([[0.0], g0]), np.concatenate([g0, [0.0]]))) + 0.01
        cap = cap_base.copy()
        if self.kind != "Village" and self.entries:
            s0_c = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
            if any(math.hypot(pts[0, 0] - e["pt"][0], pts[0, 1] - e["pt"][1]) <= 2.5 for e in self.entries):
                m_s = s0_c <= ENTRY_STEEP_TRACK_LEN
                cap[m_s] = np.maximum(cap[m_s], 0.45)
                sc0 = sc0 | m_s
            if any(math.hypot(pts[-1, 0] - e["pt"][0], pts[-1, 1] - e["pt"][1]) <= 2.5 for e in self.entries):
                m_e = (s0_c[-1] - s0_c) <= ENTRY_STEEP_TRACK_LEN
                cap[m_e] = np.maximum(cap[m_e], 0.45)
                sc0 = sc0 | m_e
        hd = getattr(self, "h_deck", None)
        if getattr(self, "_h_route", None) is None or self._h_route[0] is not hd:
            # (the grade measured on the land lightly smoothed: cell noise is not the hill)
            self._h_route = (hd, ndimage.gaussian_filter(self.h_land if hd is None else hd, 1.0, mode="nearest"))
        H = self._h_route[1]

        def hat(p):
            return ndimage.map_coordinates(H, [p[:, 1] / c, p[:, 0] / c], order=1, mode="nearest")

        for _it in range(40):
            new = pts.copy()
            new[1:-1] = 0.5 * pts[1:-1] + 0.25 * (pts[:-2] + pts[2:])
            hp, hn = hat(pts), hat(new[1:-1])
            ga = np.abs(hn - hp[:-2]) / np.maximum(np.hypot(*(new[1:-1] - pts[:-2]).T), 1e-6)
            gb = np.abs(hp[2:] - hn) / np.maximum(np.hypot(*(pts[2:] - new[1:-1]).T), 1e-6)
            ii = np.clip(np.rint(new[1:-1, 1] / c).astype(int), 0, self.n - 1)
            jj = np.clip(np.rint(new[1:-1, 0] / c).astype(int), 0, self.n - 1)
            okv, scv = self.passable[ii, jj], self.scarp[ii, jj]
            old_ed = np.minimum(np.minimum(pts[1:-1, 0], self.size - pts[1:-1, 0]),
                                np.minimum(pts[1:-1, 1], self.size - pts[1:-1, 1]))
            new_ed = np.minimum(np.minimum(new[1:-1, 0], self.size - new[1:-1, 0]),
                                np.minimum(new[1:-1, 1], self.size - new[1:-1, 1]))
            edge_ok = (new_ed >= ROAD_EDGE_MIN) | (new_ed > old_ed)
            # the climb over a few legs either side: a cell-sized jog adds next to no length, so
            # melting it barely steepens the road; a real switchback's length is the climb
            seg = np.hypot(*np.diff(pts, axis=0).T)
            kw = 3
            cs = np.concatenate([[0.0], np.cumsum(seg)])
            lo_ = np.clip(np.arange(1, len(pts) - 1) - kw, 0, len(pts) - 1)
            hi_ = np.clip(np.arange(1, len(pts) - 1) + kw, 0, len(pts) - 1)
            old_len = cs[hi_] - cs[lo_]
            new_len = (old_len - seg[:-1] - seg[1:] + np.hypot(*(new[1:-1] - pts[:-2]).T)
                       + np.hypot(*(pts[2:] - new[1:-1]).T))
            dhw = np.abs(hp[hi_] - hp[lo_])
            g_old_w = dhw / np.maximum(old_len, 1e-6)
            g_new_w = dhw / np.maximum(new_len, 1e-6)
            local = (ga <= np.maximum(cap[1:-1], SCARP_GRADE)) & (gb <= np.maximum(cap[1:-1], SCARP_GRADE))
            acc = ((((ga <= cap[1:-1] + 0.01) & (gb <= cap[1:-1] + 0.01))
                    | ((g_new_w <= np.maximum(PULL_MAX_GRADE, g_old_w) + 0.012) & local))
                   & okv & (~scv | sc0[1:-1]) & edge_ok)
            if not acc.any():
                break
            moved = float(np.max(np.hypot(*(new[1:-1][acc] - pts[1:-1][acc]).T)))
            pts[1:-1][acc] = new[1:-1][acc]
            if moved < 0.05:
                break
        if not self._dry_ok(pts):
            return pp
        pts, serp = self._switchbacks(pts, hat, sc0.any(), hw, tail, avoid)
        self._relax_serp = bool(serp)
        if serp:
            # (F3-C: a serpentine keeps its own curves; the coarse simplification below would cut
            # its hairpins into corners)
            return pts
        sp = np.array(LineString(pts).simplify(1.2 * c).coords)
        if len(sp) >= 2:
            g1, ok1, sc1 = self._route_grades(sp)
            # (the simplified line sampled finely: its chords must keep the grade limit too)
            fine = np.vstack([np.linspace(sp[k], sp[k + 1], max(2, int(np.hypot(*(sp[k + 1] - sp[k])) / c) + 1))[:-1]
                              for k in range(len(sp) - 1)] + [sp[-1:]])
            _gf, okf, scf = self._route_grades(fine)
            hf = hat(fine)
            gf = np.abs(np.diff(hf)) / np.maximum(np.hypot(*np.diff(fine, axis=0).T), 1e-6)
            if (len(gf) and float(gf.max()) <= float(cap_base.max()) + 0.01 and okf.all()
                    and (not scf.any() or sc0.any()) and self._dry_ok(sp)):
                return sp
        return pts

    def _switchbacks(self, pts, hat, scarp_ok, hw=3.6, tail=None, avoid=None):
        """F3-C (the user, 11-14 and 11-15: "long stretches along the contour lines with narrow
        hairpins down the hill"; replaces fix round C's straight-legged `_zigzag`, which left a
        sawtooth where it failed). Where the route's own grade over SERP_DETECT_WIN is steeper
        than a laden cart can take (ROAD_CART_GRADE), the stretch is laid again as a SERPENTINE
        (`_serpentine`): legs traced along the contour at a cart's grade, each following the lie
        of the hill, joined by tight round hairpins stacked one above another. A stretch no
        serpentine fits keeps its route. Returns (pts, changed). `pts` is evenly resampled
        (~c apart); the ends never move."""
        n = len(pts)
        if n < 6:
            return pts, False
        seg = np.hypot(*np.diff(pts, axis=0).T)
        s = np.concatenate([[0.0], np.cumsum(seg)])
        # (P4a fix round 2, G1: the street up to a castle's gate climbs the natural hill from its
        # eased face step: a short one switches back too)
        cg = self.castle["gate"] if (self.castle and self.castle.get("real")) else None
        at_gate = cg is not None and min(math.hypot(*(pts[0] - cg)), math.hypot(*(pts[-1] - cg))) < 1.0
        if s[-1] < (1.0 if at_gate else 2.0) * SERP_DETECT_WIN:
            return pts, False
        hh = hat(pts)
        lo = np.clip(np.searchsorted(s, s - 0.5 * SERP_DETECT_WIN), 0, n - 1)
        hi = np.clip(np.searchsorted(s, s + 0.5 * SERP_DETECT_WIN, side="right") - 1, 0, n - 1)
        g_w = np.abs(hh[hi] - hh[lo]) / np.maximum(s[hi] - s[lo], 1e-6)
        steep = g_w > ROAD_CART_GRADE + 0.01
        if self.entries:
            # (the first stretch in from a steep map edge is the entry's own ramp: F3-B3)
            if any(math.hypot(pts[0, 0] - e["pt"][0], pts[0, 1] - e["pt"][1]) <= 2.5 for e in self.entries):
                steep[s <= ENTRY_STEEP_TRACK_LEN] = False
            if any(math.hypot(pts[-1, 0] - e["pt"][0], pts[-1, 1] - e["pt"][1]) <= 2.5 for e in self.entries):
                steep[(s[-1] - s) <= ENTRY_STEEP_TRACK_LEN] = False
        if not steep.any():
            return pts, False
        # the whole climb is laid again, not just its steepest pitch: the run of road climbing at
        # more than a leg's grade round the steep part, so the serpentine has room for long legs
        soft = g_w > SERP_LEG_GRADE
        runs = []
        k = 0
        while k < n:
            if not soft[k]:
                k += 1
                continue
            k0 = k
            while k < n and soft[k]:
                k += 1
            if runs and s[k0] - s[runs[-1][1]] < SERP_JOIN_GAP:
                runs[-1] = (runs[-1][0], k - 1)
            else:
                runs.append((k0, k - 1))
        runs = [(i0, j0) for i0, j0 in runs if steep[i0:j0 + 1].any()]
        parts = []
        laid = []
        cur = 0
        for ri, (i0, j0) in enumerate(runs):
            if (abs(float(hh[j0] - hh[i0])) < SERP_MIN_CLIMB or j0 - i0 < 3
                    or abs(float(hh[j0] - hh[i0])) <= ROAD_CART_GRADE * float(s[j0] - s[i0])
                    or abs(float(hh[j0] - hh[i0])) / SERP_LEG_GRADE - float(s[j0] - s[i0]) < SERP_MIN_EXCESS):
                continue
            # the climb may begin a little before the steep ground and end a little after it, so
            # its first and last legs can leave and meet the road without a kink
            nxt = runs[ri + 1][0] if ri + 1 < len(runs) else n
            i_opts = [i0]
            ib = int(np.searchsorted(s, s[i0] - SERP_EXTEND))
            if ib < i0 and ib >= cur:
                i_opts.append(ib)
            j_opts = [j0]
            jf = int(np.searchsorted(s, s[j0] + SERP_EXTEND))
            if j0 < jf < nxt:
                j_opts.append(jf)
            best = None
            for i, j in [(i_, j_) for i_ in i_opts for j_ in j_opts]:
                if best is not None and best[4] < 1.0:
                    break            # (the steep stretch itself joined without a kink: done)
                din = pts[i] - pts[i - 1] if i > 0 else None
                dout = pts[j + 1] - pts[j] if j < n - 1 else tail
                av = ((avoid[0] if avoid and i == 0 else None), (avoid[1] if avoid and j == n - 1 else None))
                got = self._serpentine(pts[i], pts[j], hw, False, din, dout, av)
                if got is None and scarp_ok:
                    got = self._serpentine(pts[i], pts[j], hw, True, din, dout, av)
                if got is None:
                    continue
                path, sc_, kpen = got
                sc_ += float(s[i0] - s[i] + s[j] - s[j0])
                if best is not None and sc_ >= best[0]:
                    continue
                trial = np.vstack(parts + [pts[cur:i], path, pts[j + 1:]])
                if not LineString(trial).is_simple or not self._dry_ok(trial):
                    continue
                best = (sc_, path, i, j, kpen)
            if best is None:
                continue
            _sc, path, i, j, _kp = best
            parts += [pts[cur:i], path]
            laid.append(path)
            cur = j + 1
            if getattr(self, "_serp_paths", None) is None:
                self._serp_paths = []
            self._serp_paths.append(path)
        if not parts:
            return pts, False
        res = np.vstack(parts + [pts[cur:]])
        keep = np.concatenate([[True], np.hypot(*np.diff(res, axis=0).T) > 1e-3])
        res = res[keep]
        res[0], res[-1] = pts[0], pts[-1]
        if not self._dry_ok(res):
            return pts, False
        # F3-C2: where a serpentine leaves and meets the routed road the two meet on a curve, not at
        # a corner (the riser town's climb met its street at 56 degrees on a 5 m turn)
        for sp in laid:
            for jp in (sp[0], sp[-1]):
                rr = self._round_join(res, jp)
                if rr is not None and self._dry_ok(rr) and LineString(rr).is_simple:
                    res = rr
        return res, True

    def _lean_route(self, pp, others):
        """F3-C2 (the user on Great Ludbourne: "I don't see how these roads care for the topography
        at all"). A road on hill ground (the land falling LEAN_MIN_G or more, smoothed
        SERP_BAND_SMOOTH) that climbs at least LEAN_MIN_GRADE across the contours for LEAN_MIN_LEN
        or more - but under the cart's grade, so no serpentine was laid - is eased onto the land:
        the stretch is drawn like a string over the hill, each point sliding across the road's way
        to lower the climb (a length plus LEAN_K x height-squared-over-length cost, the router's own
        measure made stricter) while a stiffness keeps its bends long and gentle. It thus slants
        across a steep band of the hill and runs straighter where the land is gentle - a road that
        follows the land, never a ruler line across it. Never in the core (LEAN_CORE_R round the
        nucleus, nor LEAN_SKEL_CLEAR from its streets), never on a serpentine, never across another
        road or within LEAN_ROAD_CLEAR of one away from its ends, never in the water, on the scarp
        (unless the road was) or off the map, never steeper than it was. Returns the new polyline
        or None."""
        c = self.c
        ln = _Line(pp)
        if ln.L < LEAN_MIN_LEN:
            return None
        hd = getattr(self, "h_deck", None)
        f = getattr(self, "_lean_f", None)
        if f is None or f[0] is not hd:
            H = ndimage.gaussian_filter(self.h_land if hd is None else hd, max(1.0, SERP_TRACE_SMOOTH / c),
                                        mode="nearest")
            HB = ndimage.gaussian_filter(H, max(1.0, SERP_BAND_SMOOTH / c), mode="nearest")
            bz, bx = np.gradient(HB, c)
            f = (hd, H, bx, bz)
            self._lean_f = f
        _hd, H, BX, BZ = f

        def samp(A, q):
            q = np.atleast_2d(q)
            return ndimage.map_coordinates(A, [q[:, 1] / c, q[:, 0] / c], order=1, mode="nearest")

        m = max(4, int(ln.L / c))
        ss = np.linspace(0.0, ln.L, m + 1)
        pts = np.array([ln.pt(s) for s in ss])
        ds = ln.L / m
        hh = samp(H, pts)
        gx, gz = samp(BX, pts), samp(BZ, pts)
        G = np.hypot(gx, gz)
        d = np.gradient(pts, axis=0)
        d = d / np.maximum(np.hypot(*d.T)[:, None], 1e-9)
        sin_x = np.abs(d[:, 0] * gx + d[:, 1] * gz) / np.maximum(G, 1e-9)
        w = max(1, int(round(30.0 / ds)))
        lo = np.clip(np.arange(m + 1) - w, 0, m)
        hi = np.clip(np.arange(m + 1) + w, 0, m)
        gw = np.abs(hh[hi] - hh[lo]) / np.maximum((hi - lo) * ds, 1e-6)
        core_r = LEAN_CORE_R.get(self.kind, 110.0)
        far = np.hypot(pts[:, 0] - self.N[0], pts[:, 1] - self.N[1]) > core_r
        skel = [LineString(L_["coords"]) for L_ in self.lines if L_.get("kind") == "skel" and len(L_["coords"]) >= 2]
        if skel:
            _sk_cache = getattr(self, "_lean_sk_cache", None)
            if _sk_cache is None or _sk_cache[0] != len(skel):
                sk = unary_union(skel).buffer(LEAN_SKEL_CLEAR)
                shapely.prepare(sk)
                self._lean_sk_cache = (len(skel), sk)
            else:
                sk = _sk_cache[1]
            far &= ~shapely.contains_xy(sk, pts[:, 0], pts[:, 1])
        if getattr(self, "_serp_paths", None):
            _sz_cache = getattr(self, "_lean_sz_cache", None)
            if _sz_cache is None or _sz_cache[0] != len(self._serp_paths):
                sz = unary_union([LineString(p_).buffer(10.0) for p_ in self._serp_paths])
                shapely.prepare(sz)
                self._lean_sz_cache = (len(self._serp_paths), sz)
            else:
                sz = _sz_cache[1]
            far &= ~shapely.contains_xy(sz, pts[:, 0], pts[:, 1])
        cand = ((G >= LEAN_MIN_G) & (gw >= LEAN_MIN_GRADE) & (gw <= ROAD_CART_GRADE + 0.03)
                & (sin_x >= math.sin(math.radians(LEAN_CROSS_DEG))) & far)
        runs = []
        k = 0
        while k <= m:
            if not cand[k]:
                k += 1
                continue
            k0 = k
            while k <= m and cand[k]:
                k += 1
            if runs and (k0 - runs[-1][1]) * ds < 30.0:
                runs[-1] = (runs[-1][0], k - 1)
            else:
                runs.append((k0, k - 1))
        runs = [(a, b) for a, b in runs if (b - a) * ds >= LEAN_MIN_LEN]
        if not runs:
            return None
        g_old, _ok0, sc_old = self._route_grades(pts)
        res = pts
        changed = False
        for a, b in reversed(runs):            # (from the far end: earlier indices stay valid)
            # (the eased stretch leaves the road a little before the climb and rejoins after it, so
            # the road bends off and back on, never kinks)
            ext = int(round(LEAN_EXT / ds))
            i = a - ext if (a - ext >= 0 and far[max(0, a - ext)]) else a
            j = b + ext if (b + ext <= m and far[min(m, b + ext)]) else b
            if j - i < 4:
                continue
            seg = res[i:j + 1]
            sln = _Line(seg)
            k_n = max(4, int(round(sln.L / LEAN_SPACING)))
            q0 = np.array([sln.pt(s) for s in np.linspace(0.0, sln.L, k_n + 1)])
            q = self._lean_snake(q0, H, samp, bool(sc_old[i:j + 1].any()))
            if q is None:
                continue
            q = _chaikin(q, 2)
            q[0], q[-1] = seg[0], seg[-1]
            off = float(np.max(LineString(seg).distance(shapely.points(q))))
            if off < LEAN_MIN_OFF:
                continue                       # (it was following the land already)
            L_new = float(np.sum(np.hypot(*np.diff(q, axis=0).T)))
            if L_new > LEAN_STRETCH * sln.L:
                continue
            cand_pts = np.vstack([res[:i], q, res[j + 1:]])
            if not LineString(cand_pts).is_simple or not self._dry_ok(cand_pts):
                continue
            # it crosses no other road, and keeps clear of every one away from its two ends
            nl = LineString(q)
            P, Q = seg[0], seg[-1]
            bad = False
            for o in others:
                if o.distance(nl) > LEAN_ROAD_CLEAR:
                    continue
                for q_ in q:
                    if (min(math.hypot(q_[0] - P[0], q_[1] - P[1]), math.hypot(q_[0] - Q[0], q_[1] - Q[1]))
                            > LEAN_ROAD_CLEAR + 20.0 and o.distance(Point(q_)) < LEAN_ROAD_CLEAR):
                        bad = True
                        break
                if bad:
                    break
            if bad:
                continue
            # never steeper than the road was, and never off the land the road may use
            fine = np.array([nl.interpolate(s_).coords[0] for s_ in np.arange(0.0, L_new, max(2.0, 0.5 * c))]
                            + [tuple(q[-1])])
            hf = samp(H, fine)
            gf = np.abs(np.diff(hf)) / np.maximum(np.hypot(*np.diff(fine, axis=0).T), 1e-6)
            g_lim = max(PULL_MAX_GRADE, float(g_old[i:j].max()) if j > i else 0.0) + 0.01
            if len(gf) and float(gf.max()) > g_lim:
                continue
            # (nor a longer pull over the cart's grade than the road had)
            ol = LineString(seg)
            fo = np.array([ol.interpolate(s_).coords[0] for s_ in np.arange(0.0, ol.length, max(2.0, 0.5 * c))]
                          + [tuple(seg[-1])])
            ho = samp(H, fo)
            go = np.abs(np.diff(ho)) / np.maximum(np.hypot(*np.diff(fo, axis=0).T), 1e-6)
            st_new = _longest_run(gf > ROAD_CART_GRADE + 0.02) * max(2.0, 0.5 * c)
            st_old = _longest_run(go > ROAD_CART_GRADE + 0.02) * max(2.0, 0.5 * c)
            if st_new > st_old + 4.0:
                continue
            ii = np.clip(np.rint(fine[:, 1] / c).astype(int), 0, self.n - 1)
            jj = np.clip(np.rint(fine[:, 0] / c).astype(int), 0, self.n - 1)
            if not self.passable[ii, jj].all() or (self.scarp[ii, jj].any() and not sc_old[i:j + 1].any()):
                continue
            res = cand_pts
            changed = True
        if not changed:
            return None
        res[0], res[-1] = pp[0], pp[-1]
        return res

    def _lean_snake(self, q, H, samp, scarp_ok):
        """Ease a stretch onto the hill: the stretch is bowed across its own way by a few smooth
        modes (sin(k pi s / L), k = 1..LEAN_MODES, so the ends stay put and every bend is long),
        their amplitudes searched to lower sum(length + LEAN_K dh^2 / length) - the climb made
        dear, so the road slants across a steep band of the hill rather than climbing it head-on.
        No point moves further than LEAN_MAX_OFF, or onto ground a road may not use. Returns the
        points or None."""
        c, n, S = self.c, self.n, float(self.size)
        k = len(q) - 1
        if k < 3:
            return None
        cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(q, axis=0).T))])
        L = float(cum[-1])
        u = cum / max(L, 1e-9)
        tng = np.gradient(q, axis=0)
        tng = tng / np.maximum(np.hypot(*tng.T)[:, None], 1e-9)
        nrm = np.column_stack([-tng[:, 1], tng[:, 0]])
        modes = np.array([np.sin((m_ + 1) * math.pi * u) for m_ in range(LEAN_MODES)])
        lim_off = min(LEAN_MAX_OFF, 0.25 * L)
        margin = ROAD_EDGE_MIN + 4.0

        def shape(a):
            return q + (a @ modes)[:, None] * nrm

        def cost(a):
            off = a @ modes
            if float(np.max(np.abs(off))) > lim_off:
                return float("inf")
            p = q + off[:, None] * nrm
            # (only the points it moved are judged: the routed road may begin at the map's edge)
            mv = np.abs(off) > 0.5
            if mv.any():
                pm = p[mv]
                ed_new = np.minimum(np.minimum(pm[:, 0], S - pm[:, 0]), np.minimum(pm[:, 1], S - pm[:, 1]))
                ed_old = np.minimum(np.minimum(q[mv, 0], S - q[mv, 0]), np.minimum(q[mv, 1], S - q[mv, 1]))
                if ((ed_new < margin) & (ed_new < ed_old)).any():
                    return float("inf")
                ii = np.clip(np.rint(pm[:, 1] / c).astype(int), 0, n - 1)
                jj = np.clip(np.rint(pm[:, 0] / c).astype(int), 0, n - 1)
                if not self.passable[ii, jj].all() or (not scarp_ok and self.scarp[ii, jj].any()):
                    return float("inf")
            hp = samp(H, p)
            Ls = np.maximum(np.hypot(*np.diff(p, axis=0).T), 1e-6)
            return float(np.sum(Ls + LEAN_K * np.diff(hp) ** 2 / Ls))

        a = np.zeros(LEAN_MODES)
        best = cost(a)
        if not math.isfinite(best):
            return None
        step = LEAN_STEP0
        for _it in range(LEAN_ITERS):
            improved = False
            for m_ in range(LEAN_MODES):
                st_m = step / (m_ + 1)          # (the shorter bows move less: no wiggles)
                for sg in (1.0, -1.0):
                    a2 = a.copy()
                    a2[m_] += sg * st_m
                    c2 = cost(a2)
                    if c2 < best - 1e-3:
                        a, best, improved = a2, c2, True
                        break
            if not improved:
                step *= 0.5
                if step < LEAN_STEP_MIN:
                    break
        if not np.any(a):
            return None
        return shape(a)

    def _on_serp_leg(self, p):
        """True when p lies on a serpentine laid so far, away from its two ends (SERP_ATTACH_FREE)."""
        sps = getattr(self, "_serp_paths", None)
        if not sps:
            return False
        for sp in sps:
            if (math.hypot(p[0] - sp[0][0], p[1] - sp[0][1]) <= SERP_ATTACH_FREE
                    or math.hypot(p[0] - sp[-1][0], p[1] - sp[-1][1]) <= SERP_ATTACH_FREE):
                continue
            d = np.hypot(sp[:, 0] - p[0], sp[:, 1] - p[1])
            if float(d.min()) <= 1.5 * self.c:
                return True
        return False

    def _round_join(self, pts, jp, half=SERP_JOIN_ROUND):
        """The polyline with the corner at the vertex nearest `jp` replaced by a quadratic curve from
        `half` metres before it to `half` after it (None when the corner is within `half` of an end
        or already gentle)."""
        d = np.hypot(pts[:, 0] - jp[0], pts[:, 1] - jp[1])
        k = int(np.argmin(d))
        if d[k] > 1.0 or k == 0 or k == len(pts) - 1:
            return None
        cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
        s0, s1 = cum[k] - half, cum[k] + half
        if s0 <= 0.0 or s1 >= cum[-1]:
            return None
        a = np.array([np.interp(s0, cum, pts[:, 0]), np.interp(s0, cum, pts[:, 1])])
        b = np.array([np.interp(s1, cum, pts[:, 0]), np.interp(s1, cum, pts[:, 1])])
        u, v = pts[k] - a, b - pts[k]
        cosv = float(np.dot(u, v)) / max(1e-9, float(np.hypot(*u) * np.hypot(*v)))
        if cosv > math.cos(math.radians(12.0)):
            return None
        tt = np.linspace(0.0, 1.0, max(4, int(2 * half / 2.5)) + 1)[:, None]
        curve = (1 - tt) ** 2 * a + 2 * tt * (1 - tt) * pts[k] + tt * tt * b
        i0 = int(np.searchsorted(cum, s0, side="right"))
        i1 = int(np.searchsorted(cum, s1, side="left"))
        return np.vstack([pts[:i0], curve, pts[i1:]])

    def _serp_fields(self):
        """The land (or a gorge's level deck) lightly smoothed for tracing a serpentine along the
        contour, with its gradient, as nested lists (the tracer reads them point by point)."""
        hd = getattr(self, "h_deck", None)
        f = getattr(self, "_serp_f", None)
        if f is None or f[0] is not hd:
            H = ndimage.gaussian_filter(self.h_land if hd is None else hd, max(1.0, SERP_TRACE_SMOOTH / self.c),
                                        mode="nearest")
            gz, gx = np.gradient(H, self.c)
            # (F3-C2: the lie of the hill at a leg's scale - the band a leg keeps to)
            HB = ndimage.gaussian_filter(H, max(1.0, SERP_BAND_SMOOTH / self.c), mode="nearest")
            bz, bx = np.gradient(HB, self.c)
            f = (hd, H.tolist(), gx.tolist(), gz.tolist(), self.scarp.tolist(), bx.tolist(), bz.tolist())
            self._serp_f = f
        return f[1], f[2], f[3], f[4]

    def _serp_band_grad(self):
        self._serp_fields()
        return self._serp_f[5], self._serp_f[6]

    def _serpentine(self, P, Q, hw, scarp_ok, din=None, dout=None, avoid=(None, None), early=False):
        """F3-C: the climb P -> Q laid as a hill road - legs ACROSS the slope at a cart's grade
        (SERP_LEG_GRADE), traced along the contour so each leg bends with the hill, joined by
        tight round hairpins (radius >= SERP_HAIRPIN_R and the road's own width) that stand on
        two fixed lines across the slope, so they stack one above another (the user's photo).
        Tries a few band widths (fewest hairpins first), placements and first directions; keeps
        the cheapest (length + SERP_HAIRPIN_COST a hairpin) that stays on the map, dry, off the
        scarp (unless allowed), never crosses or crowds itself and holds the grade outside its
        hairpins. None when nothing fits."""
        P = np.asarray(P, dtype=float)
        Q = np.asarray(Q, dtype=float)
        D = float(np.hypot(*(Q - P)))
        if D < SERP_DETECT_WIN * 0.5:
            return None
        H, GX, GZ, SC = self._serp_fields()
        c, n = self.c, self.n

        def bil(A, x, z):
            fx, fz = x / c, z / c
            j = min(max(int(fx), 0), n - 2)
            i = min(max(int(fz), 0), n - 2)
            tx = min(max(fx - j, 0.0), 1.0)
            tz = min(max(fz - i, 0.0), 1.0)
            r0, r1 = A[i], A[i + 1]
            return ((r0[j] * (1 - tx) + r0[j + 1] * tx) * (1 - tz)
                    + (r1[j] * (1 - tx) + r1[j + 1] * tx) * tz)

        dh = bil(H, Q[0], Q[1]) - bil(H, P[0], P[1])
        if abs(dh) <= SERP_LEG_GRADE * D * 1.05:
            return None
        # the frame: t runs along the hill's mean contour over the stretch
        gm = sum(self._macro_grad(p) for p in (P, 0.5 * (P + Q), Q))
        if float(np.hypot(*gm)) < 1e-6:
            return None
        t = _perp(_unit(gm))
        tauQ = float(np.dot(Q - P, t))
        lo_, hi_ = min(0.0, tauQ), max(0.0, tauQ)
        span = hi_ - lo_
        r = max(SERP_HAIRPIN_R, SERP_HAIRPIN_HW_K * hw)
        min_sep = 2.0 * hw + 2.0
        rng = self._r("serpentine:%.1f,%.1f:%.1f,%.1f" % (P[0], P[1], Q[0], Q[1]))
        wav0 = (rng.uniform(0, 2 * math.pi), rng.uniform(70.0, 130.0))
        widths = sorted({round(max(span, w), 1) for w in SERP_BAND_W}, reverse=True)
        # F3-C2: two legs of a stack climbing at grade g on a slope G fan apart by 2 asin(g / G);
        # on a steep hill the legs climb gentler so they lie near-parallel (the user's photo),
        # never under SERP_LEG_GRADE_MIN (a gentler hill keeps the cart's grade and fans)
        G_hill = float(np.hypot(*gm)) / 3.0
        g_par = min(SERP_LEG_GRADE, max(SERP_LEG_GRADE_MIN, G_hill * math.sin(math.radians(0.5 * SERP_FAN_DEG))))
        grades = (g_par, SERP_LEG_GRADE) if g_par < SERP_LEG_GRADE - 0.004 else (SERP_LEG_GRADE,)
        best = None
        tries = 0
        for W, gL in [(W_, g_) for g_ in grades for W_ in widths]:
            if best is not None and gL != best[5]:
                break            # (the near-parallel stack fitted: the steeper one is not tried)
            wav = wav0 + (gL,)
            extra = W - span
            for frac in (0.5, 0.0, 1.0, 0.25, 0.75):
                E0 = lo_ - extra * frac
                E1 = E0 + W
                for s0 in ((1.0, -1.0) if tauQ >= 0 else (-1.0, 1.0)):
                    tries += 1
                    res = self._serp_trace(P, Q, t, E0, E1, s0, r, scarp_ok, bil, H, GX, GZ, SC, wav, early)
                    if res is None:
                        continue
                    path, nh, hp_g = res
                    L = float(np.sum(np.hypot(*np.diff(path, axis=0).T)))
                    score = L + SERP_HAIRPIN_COST * nh
                    # F3-C2: a hairpin turns where the hill is gentlest (on a spur or a bench), so
                    # the turn is not the steep part of the climb
                    score += SERP_HP_STEEP_COST * sum(max(0.0, g_ - ROAD_CART_GRADE) for g_ in hp_g) / 0.1
                    base_score = score
                    # (the climb joins the road it leaves and the road it meets without a kink)
                    for a_, b_ in ((din, path[min(2, len(path) - 1)] - path[0]),
                                   (path[-1] - path[max(0, len(path) - 3)], dout)):
                        if a_ is None or b_ is None:
                            continue
                        na, nb = float(np.hypot(*a_)), float(np.hypot(*b_))
                        if na < 1e-6 or nb < 1e-6:
                            continue
                        cosv = max(-1.0, min(1.0, float(np.dot(a_, b_)) / (na * nb)))
                        kink = math.degrees(math.acos(cosv))
                        if kink > SERP_KINK_MAX_DEG:
                            score = float("inf")     # (a road doubling back on itself: a spike)
                        score += SERP_KINK_COST * max(0.0, kink - 50.0) / 130.0
                    # F3-C2: where the climb begins or ends at a junction it leaves the other roads
                    # there at SERP_JUNCTION_V_DEG or more (no sharp V of two roads side by side)
                    for end_, dirs_ in ((0, avoid[0]), (1, avoid[1])):
                        if not dirs_ or not math.isfinite(score):
                            continue
                        cum_ = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(path, axis=0).T))])
                        if end_ == 0:
                            k_ = int(np.searchsorted(cum_, SERP_JUNCTION_SPAN))
                            v_ = path[min(k_, len(path) - 1)] - path[0]
                        else:
                            k_ = int(np.searchsorted(cum_, cum_[-1] - SERP_JUNCTION_SPAN))
                            v_ = path[max(0, min(k_, len(path) - 1))] - path[-1]
                        nv_ = float(np.hypot(*v_))
                        for d_ in dirs_:
                            nd_ = float(np.hypot(*d_))
                            if nv_ < 1e-6 or nd_ < 1e-6:
                                continue
                            cosj = float(np.dot(v_, d_)) / (nv_ * nd_)
                            if cosj > math.cos(math.radians(SERP_JUNCTION_V_DEG)):
                                score += SERP_JUNCTION_V_COST
                    if not math.isfinite(score):
                        continue
                    if best is not None and score >= best[0] - 1e-6:
                        continue
                    if not self._serp_ok(path, r, min_sep) or (early and _sawtooth(path)):
                        continue
                    if scarp_ok and self._cliff_steep(path):
                        continue     # (F3-D: across the scarp only as a ramp at a cart's grade)
                    if best is None or score < best[0] - 1e-6:
                        best = (score, path, nh, W, score - base_score, gL)
            if best is not None and best[3] > W + 1e-6 and best[2] <= 1 and best[5] == gL:
                break            # (a wide band already did it with at most one hairpin)
        if best is None and not early:
            # F3-E: no band fits (a spur's nose: one side of every band runs into the cliff or off
            # the hill) - legs that turn where the land ahead stops them (`_serp_trace` early),
            # leaving the contour by each of SERP_EARLY_DEV_DEG at most; the cheapest is kept
            got = [g_ for g_ in (self._serpentine(P, Q, hw, scarp_ok, din, dout, avoid, e_)
                                 for e_ in SERP_EARLY_DEV_DEG) if g_ is not None]
            return min(got, key=lambda g_: g_[1]) if got else None
        return None if best is None else (best[1], best[0], best[4])

    def _serp_trace(self, P, Q, t, E0, E1, s0, r, scarp_ok, bil, H, GX, GZ, SC, wav, early=0.0):
        """One serpentine try: from P, legs run across the slope within the band E0..E1 (measured
        along t from P), each step heading along the contour and climbing at the grade that brings
        the road to Q's height by the time it reaches Q's place across the slope (never steeper
        than SERP_LEG_GRADE, gently varied along a leg); at a band edge a round hairpin turns it
        back. `early` (F3-E, a spur's nose; degrees): a leg long enough also turns where the land
        ahead stops it (the scarp, the map's edge, a fall) or the contour leaves the band by `early`
        degrees, so the hairpins stand along the cliff's rim or the spur's crest rather than on a
        line across a plane slope; its hairpin ends once the road heads back along the contour.
        Returns (points, hairpins) or None."""
        c, n, S = self.c, self.n, float(self.size)
        PS = self.passable
        step = max(2.0, 0.75 * c)
        W = E1 - E0
        tx_, tz_ = float(t[0]), float(t[1])
        px, pz = float(P[0]), float(P[1])
        qx, qz = float(Q[0]), float(Q[1])
        hQ = bil(H, qx, qz)
        h0 = bil(H, px, pz)
        sgn0 = 1.0 if hQ >= h0 else -1.0
        tauQ = (qx - px) * tx_ + (qz - pz) * tz_
        gL = float(wav[2])
        Lplan = abs(hQ - h0) / gL
        max_steps = int((2.5 * Lplan + 3.0 * W + 2.0 * math.hypot(qx - px, qz - pz)) / step) + 40
        margin = SERP_EDGE_MARGIN
        free2 = SERP_END_FREE ** 2

        def ok(x, z):
            if (x - px) ** 2 + (z - pz) ** 2 > free2 and (x - qx) ** 2 + (z - qz) ** 2 > free2:
                if x < margin or z < margin or x > S - margin or z > S - margin:
                    return False
            if x < 0 or z < 0 or x > S or z > S:
                return False
            i = min(max(int(round(z / c)), 0), n - 1)
            j = min(max(int(round(x / c)), 0), n - 1)
            if not PS[i, j]:
                return False
            if not scarp_ok and SC[i][j]:
                return False
            return True

        def arc(x, z, d, gx, gz, up, strict=False, stop_g=None):
            # a hairpin's half circle from (x, z) heading d, its centre up (or down) the hill; None
            # where it leaves the land (`strict`: or touches the scarp at all). With `stop_g` (F3-E,
            # a spur's nose, where the contour has turned) the turn ends, past a quarter, once the
            # road heads back climbing no more than stop_g. Returns (points, heading, angle turned).
            dx, dz = d
            nx_, nz_ = -dz, dx
            if (nx_ * gx + nz_ * gz) * up < 0:
                nx_, nz_ = -nx_, -nz_
            m = max(6, int(math.ceil(math.pi * r / step)))
            out = []
            for q in range(1, m + 1):
                ph_ = math.pi * q / m
                cx_ = x + r * nx_ - r * nx_ * math.cos(ph_) + r * dx * math.sin(ph_)
                cz_ = z + r * nz_ - r * nz_ * math.cos(ph_) + r * dz * math.sin(ph_)
                if not ok(cx_, cz_) or (strict and SC[min(max(int(round(cz_ / c)), 0), n - 1)]
                                                    [min(max(int(round(cx_ / c)), 0), n - 1)]):
                    return None
                out.append((cx_, cz_))
                tgx, tgz = nx_ * math.sin(ph_) + dx * math.cos(ph_), nz_ * math.sin(ph_) + dz * math.cos(ph_)
                if (stop_g is not None and ph_ >= math.pi - math.radians(SERP_FAN_DEG + 10.0)
                        and (tgx * bil(GX, cx_, cz_) + tgz * bil(GZ, cx_, cz_)) * up <= stop_g):
                    break
            return out, (tgx, tgz), ph_

        x, z = px, pz
        s = s0
        path = [(x, z)]
        nh = 0
        leg_s = 0.0
        last_d = None
        stall = 0
        ph, lam = wav[0], wav[1]
        dev = math.radians(SERP_LEG_DEV_DEG)
        BGX, BGZ = self._serp_band_grad()
        dturn = step / SERP_LEG_BEND_R
        h_top = 0.0
        hp_g = []
        for _it in range(max_steps):
            tau = (x - px) * tx_ + (z - pz) * tz_
            rem = hQ - bil(H, x, z)
            gx, gz = bil(GX, x, z), bil(GZ, x, z)
            G = math.hypot(gx, gz)
            edge = E1 if s > 0 else E0
            oth = E0 if s > 0 else E1
            need = abs(rem) - 0.4
            hp_climb = 2.0 * r * G * 0.9
            k_need = None
            Llat = 0.0
            if (tauQ - tau) * s > 0:
                Llat = abs(tauQ - tau)
                if Llat * gL >= need:
                    k_need = 0
            if k_need is None:
                d1 = max(0.0, (edge - tau) * s)
                for k in range(1, SERP_MAX_HAIRPINS - nh + 1):
                    ek = edge if k % 2 == 1 else oth
                    Llat = d1 + (k - 1) * W + abs(tauQ - ek)
                    if Llat * gL + k * hp_climb >= need:
                        k_need = k
                        break
                if k_need is None:
                    return None
            dq = math.hypot(qx - x, qz - z)
            if k_need == 0 and (abs(tauQ - tau) <= step or dq <= step):
                break
            if k_need == 0 and dq <= SERP_HOME_DIST and abs(rem) <= ROAD_CART_GRADE * 0.95 * dq:
                # the last leg comes home: it heads straight for the climb's end once that is
                # within a cart's grade (no closing kink)
                ux, uz = (qx - x) / dq, (qz - z) / dq
                if last_d is None or ux * last_d[0] + uz * last_d[1] > 0.5:
                    # (F3-C2: on a curve leaving the leg's own heading, never a corner)
                    cx0, cz0 = x, z
                    if last_d is not None:
                        cx0, cz0 = x + last_d[0] * 0.45 * dq, z + last_d[1] * 0.45 * dq
                    nsteps = max(1, int(math.ceil(dq / step)))
                    for q in range(1, nsteps):
                        u_ = q / nsteps
                        xx = (1 - u_) ** 2 * x + 2 * u_ * (1 - u_) * cx0 + u_ * u_ * qx
                        zz = (1 - u_) ** 2 * z + 2 * u_ * (1 - u_) * cz0 + u_ * u_ * qz
                        if not ok(xx, zz):
                            return None
                        path.append((xx, zz))
                    leg_s += dq
                    x, z = qx, qz
                    break
            up = 1.0 if rem >= 0 else -1.0
            blocked = False
            if (early and k_need >= 1 and last_d is not None and nh < SERP_MAX_HAIRPINS
                    and leg_s >= (SERP_END_LEG_MIN if nh == 0 else SERP_LEG_MIN)):
                # F3-E: turn at the last place a hairpin fits before the land ahead is barred (the
                # scarp, the map's edge), falls away or turns from the band
                ax_, az_ = x + last_d[0] * SERP_EARLY_LOOK, z + last_d[1] * SERP_EARLY_LOOK
                blocked = (((last_d[0] * tx_ + last_d[1] * tz_) * s < math.cos(math.radians(early))
                            or (bil(H, ax_, az_) - h0) * sgn0 < h_top - SERP_MONO_SLACK
                            or arc(ax_, az_, last_d, bil(GX, ax_, az_), bil(GZ, ax_, az_), up, True) is None)
                           and arc(x, z, last_d, gx, gz, up) is not None)
            if k_need >= 1 and ((tau - edge) * s >= 0 or blocked):
                # the hairpin: a half circle turning back, its centre up (or down) the hill
                if last_d is None or nh >= SERP_MAX_HAIRPINS:
                    return None
                if leg_s < (SERP_END_LEG_MIN if nh == 0 else SERP_LEG_MIN):
                    return None      # (a stub of a leg before a hairpin is a jog, not a hill road)
                dx, dz = last_d
                h_in = bil(H, x, z)
                hp_ = arc(x, z, last_d, gx, gz, up, stop_g=(0.5 * gL if early else None))
                if hp_ is None:
                    return None
                path += hp_[0]
                x, z = path[-1]
                hp_g.append(abs(bil(H, x, z) - h_in) / ((hp_[2] if early else math.pi) * r))
                hs = (bil(H, x, z) - h0) * sgn0
                if hs < h_top - SERP_MONO_SLACK:
                    return None
                h_top = max(h_top, hs)
                s = -s
                nh += 1
                last_d = hp_[1] if early else (-dx, -dz)
                leg_s = 0.0
                continue
            # the climb this leg must hold, gently varied along it (a leg is never ruler-straight)
            g_eff = need / max(Llat, 1e-6) if need > 0 else 0.0
            g_eff *= 1.0 + SERP_GRADE_WAVE * math.sin(ph + 2 * math.pi * leg_s / lam)
            g_eff = min(max(g_eff, 0.0), ROAD_CART_GRADE - 0.008)
            sg = 1.0 if rem >= 0 else -1.0
            if G < 1e-5:
                dx, dz = tx_ * s, tz_ * s
            else:
                ghx, ghz = gx / G, gz / G
                thx, thz = -ghz, ghx
                if (thx * tx_ + thz * tz_) * s < 0:
                    thx, thz = -thx, -thz
                sa = min(SERP_MAX_CLIMB_SIN, g_eff / G) * sg
                ca = math.sqrt(1.0 - sa * sa)
                dx, dz = sa * ghx + ca * thx, sa * ghz + ca * thz
            # F3-C2: the leg keeps to its band's direction (legs stack near-parallel, never fan)
            # and bends no tighter than SERP_LEG_BEND_R (a crease in the land is not a corner)
            bx, bz = tx_ * s, tz_ * s
            mgx, mgz = bil(BGX, x, z), bil(BGZ, x, z)
            MG = math.hypot(mgx, mgz)
            if MG > 1e-4 and not early:
                cbx, cbz = -mgz / MG, mgx / MG
                if cbx * bx + cbz * bz < 0:
                    cbx, cbz = -cbx, -cbz
                if cbx * bx + cbz * bz > 0.34:      # (the hill's lie, unless it has turned back)
                    bx, bz = cbx, cbz
            a_des = math.atan2(bx * dz - bz * dx, bx * dx + bz * dz)
            ang = min(max(a_des, -dev), dev)
            a_l = None
            if last_d is not None:
                a_l = math.atan2(bx * last_d[1] - bz * last_d[0], bx * last_d[0] + bz * last_d[1])
                ang = min(max(ang, a_l - dturn), a_l + dturn)
            if G >= 1e-5 and ((bx * math.cos(ang) - bz * math.sin(ang)) * gx
                              + (bx * math.sin(ang) + bz * math.cos(ang)) * gz) * sg < 0:
                # (held to its band the leg would lose height: it turns toward the hill's own way,
                # as tight as SERP_LEG_BEND_R / 2 - a climb never gives back what it must regain)
                ang = a_des if a_l is None else min(max(a_des, a_l - 2 * dturn), a_l + 2 * dturn)
            ca_, sa_ = math.cos(ang), math.sin(ang)
            dx, dz = bx * ca_ - bz * sa_, bx * sa_ + bz * ca_
            prog = (dx * tx_ + dz * tz_) * s
            stall = stall + 1 if prog < 0.2 else 0
            if stall > 12:
                return None          # (the contour turned back on itself: no leg here)
            x, z = x + dx * step, z + dz * step
            if not ok(x, z):
                return None
            hs = (bil(H, x, z) - h0) * sgn0
            if hs < h_top - SERP_MONO_SLACK:
                return None          # (the leg would give back height it must climb again)
            h_top = max(h_top, hs)
            path.append((x, z))
            last_d = (dx, dz)
            leg_s += step
        else:
            return None
        if math.hypot(qx - x, qz - z) > SERP_END_JOIN_MAX:
            return None
        if nh and leg_s + math.hypot(qx - x, qz - z) < SERP_END_LEG_MIN:
            return None
        dq = math.hypot(qx - x, qz - z)
        if dq > 2.0 and last_d is not None and ((qx - x) * last_d[0] + (qz - z) * last_d[1]) / dq < 0.5:
            return None              # (the closing step would kink back)
        if math.hypot(qx - x, qz - z) > 1e-3:
            path.append((qx, qz))
        return np.array(path), nh, hp_g

    def _serp_ok(self, path, r, min_sep):
        """A serpentine holds the cart's grade outside its hairpins (no steep run longer than a
        hairpin's arc), stays dry, never crosses itself, and no two of its legs crowd each other."""
        if len(path) < 3 or not self._dry_ok(path):
            return False
        ln = LineString(path)
        if not ln.is_simple:
            return False
        c = self.c
        hd = getattr(self, "h_deck", None)
        if getattr(self, "_h_route", None) is None or self._h_route[0] is not hd:
            self._h_route = (hd, ndimage.gaussian_filter(self.h_land if hd is None else hd, 1.0, mode="nearest"))
        cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(path, axis=0).T))])
        L = float(cum[-1])
        m = max(2, int(L / 2.0))
        sv_all = np.linspace(0.0, L, m + 1)
        q = np.column_stack([np.interp(sv_all, cum, path[:, 0]), np.interp(sv_all, cum, path[:, 1])])
        hq = ndimage.map_coordinates(self._h_route[1], [q[:, 1] / c, q[:, 0] / c], order=1, mode="nearest")
        dl = L / m
        g = np.abs(np.diff(hq)) / dl
        if _longest_run(g > ROAD_CART_GRADE + 0.02) * dl > math.pi * r + SERP_STEEP_SLACK:
            return False
        # no two parts of it closer than a road's breadth unless they are next to each other
        # along it (the two sides of a hairpin are 2r apart at the closest)
        sq = q[::2]
        sv = sv_all[::2]
        dd = np.hypot(sq[:, None, 0] - sq[None, :, 0], sq[:, None, 1] - sq[None, :, 1])
        far = np.abs(sv[:, None] - sv[None, :]) > 3.0 * min_sep + math.pi * r
        if np.any(dd[far] < min(min_sep, 1.8 * r)):
            return False
        return True

    def _dry_ok(self, pts):
        if (self.castle and self.castle.get("real")
                and LineString(pts).intersects(self.castle["keepout"])):
            return False         # (P4a fix: a road smoothed or simplified never cuts the castle)
        if self.water_main is None:
            return True
        ln = LineString(pts)
        wet = ln.intersection(self.water_main)
        if wet.is_empty:
            return True
        if self.crossing_corr is None:
            return False
        return self.crossing_corr.buffer(self.c).contains(wet)

    def _cliff_steep(self, pts):
        """F3-D: True when the line, on the scarp (where the router bars it: `scarp_route`), climbs
        more than a cart's grade (+ CLIFF_GRADE_SLACK) over CLIFF_WIN - a road down a cliff face."""
        scr = getattr(self, "scarp_route", None)
        pts = np.asarray(pts, dtype=float)
        if scr is None or len(pts) < 2:
            return False
        cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
        sv = np.linspace(0.0, cum[-1], max(2, int(cum[-1])) + 1)
        q = np.column_stack([np.interp(sv, cum, pts[:, 0]), np.interp(sv, cum, pts[:, 1])])
        ins = scr[np.clip(np.rint(q[:, 1] / self.c).astype(int), 0, self.n - 1),
                  np.clip(np.rint(q[:, 0] / self.c).astype(int), 0, self.n - 1)]
        if not ins.any():
            return False
        hd = getattr(self, "h_deck", None)
        hq = ndimage.map_coordinates(self.h_land if hd is None else hd, [q[:, 1] / self.c, q[:, 0] / self.c],
                                     order=1, mode="nearest")
        k = np.searchsorted(sv, 0.5 * CLIFF_WIN)
        lo = np.clip(np.arange(len(q)) - k, 0, len(q) - 1)
        hi = np.clip(np.arange(len(q)) + k, 0, len(q) - 1)
        g = np.abs(hq[hi] - hq[lo]) / np.maximum(sv[hi] - sv[lo], 1e-6)
        return bool((ins & (g > ROAD_CART_GRADE + CLIFF_GRADE_SLACK)).any())

    # ------------------------------------------------------------------------------------
    # 3d. SKELETON
    # ------------------------------------------------------------------------------------
    def primary_entries(self):
        E = self.entries
        if len(E) <= 1:
            return list(E)
        kings = [e for e in E if e["cls"] == "kings"]
        pool = kings if len(kings) >= 2 else E
        best, bs = None, -1e9
        for a in range(len(pool)):
            for b in range(a + 1, len(pool)):
                ea, eb = pool[a], pool[b]
                sc = _adiff(ea["bearing"], eb["bearing"]) / 180.0 + 0.3 * (
                    CLASS_RANK.get(ea["cls"], 0) + CLASS_RANK.get(eb["cls"], 0))
                if self.crossing_site is not None and ea.get("bank") != eb.get("bank"):
                    sc += 0.9
                if sc > bs:
                    best, bs = (ea, eb), sc
        return list(best)

    def road_type_for(self, e, primary):
        if e["cls"] == "kings":
            return "kings_road"
        if self.kind == "Village":
            return "street" if primary else "track"
        return "arterial"

    def skeleton(self):
        self.lines = []          # dicts: coords, type, kind
        self.blocks = []         # polygons the later routes and plots keep out of
        self.market = None
        self.wall = None         # (set by _walls, after the back lanes)
        self._gorge_quay_active = False
        self._gorge_quay_pt = None
        R, C, N = self.R, self.C, self.N
        c = self.c
        # the crossing corridor
        self.crossing_corr = None
        self.crossing_kind = None
        if self.crossing_site is not None:
            W = self.river["W"]
            # an incised loop's bridge spans its gorge rim to rim (PLAN_C C4)
            reach = W / 2 + 3 * c + (getattr(self, "gorge_w", 0.0) if self.landform == "incised_loop" else 0.0)
            corrs = []
            for X, nrm in (self.crossing_sites or [self.crossing_site]):
                a, b = X - nrm * reach, X + nrm * reach
                corrs.append(LineString([a, b]).buffer(c * 0.8, cap_style=2))
            self.crossing_corr = unary_union(corrs)
            if self.landform == "incised_loop":
                # the routes see the gorge bridge as what it is: a level deck at the rims, so a
                # road crosses there rather than climbing down the cliff somewhere else
                hd = self.h_land.copy()
                for cg in corrs:
                    mk = shapely.contains_xy(cg, self.X.ravel(), self.Z.ravel()).reshape(self.n, self.n)
                    if mk.any():
                        hd[mk] = float(hd[mk].max())
                self.h_deck = hd
            self.corr_cells = shapely.contains_xy(self.crossing_corr, self.X.ravel(),
                                                  self.Z.ravel()).reshape(self.n, self.n)
            if int(self.st.get("crossing_rule") or 0) >= 2 and self.landform != "incised_loop":
                # (PLAN_CT2 X1) the one crossing rule (db/crossings): a town past its bridging width takes a
                # ferry unless it is a seat, a city or on the king's road (an incised loop's gorge deck stays)
                from db.crossings import crossing_kind, plan_kind
                kings = bool(self.kings_road) or any(e["cls"] == "kings" for e in self.entries)
                self.crossing_kind = plan_kind(crossing_kind(W, "kings" if kings else "local",
                                                             self.kind, seat=self.seat))
            elif self.kind == "Village":
                self.crossing_kind = "ford" if W <= 28.0 else "ferry"
            else:
                self.crossing_kind = "bridge"
        self.make_costs()
        # castle block
        if self.castle and self.castle.get("real"):
            # P4a: the real castle's grounds AND its open country side keep every route out
            self.blocks.append(self.castle["keepout"].buffer(10.0))
            if self.castle.get("forecourt") is not None:
                self.castle["block"] = self.blocks[-1]
        elif self.castle:
            K, d = self.castle["centre"], self.castle["toward"]
            ang = _angle_for(_perp(d))
            poly = _rect(K[0], K[1], 120.0, 95.0, ang)
            self.castle["poly"] = poly
            self.castle["gate"] = K + d * 58.0
            self.blocks.append(poly.buffer(4.0))
        # primary route
        prim = self.primary_entries()
        self.prim = prim
        planted = self.arch == "planted_grid" and len(prim) >= 2 and self._planted(prim)
        if not planted:
            if self.arch == "planted_grid":
                self.arch = "crossroads_market"
                self.notes.append("the planted grid did not fit: a crossroads town instead")
            Ncell = self.cell_of(N)
            self._root_exact = {Ncell: N.copy()}
            targets = []
            for e in prim:
                targets.append((self.cell_of(e["pt"]), e["pt"], self.road_type_for(e, True)))
            cstreet = bool(self.castle and self.castle.get("street_end") is not None)
            if self.castle and not cstreet:
                g = self.castle["gate"]
                targets.append((self.cell_of(g), g, "street"))
            blk = self._block_grid(self._gate_open(self.blocks))
            self.make_costs(block=blk)
            routes = self.route_tree([(Ncell, 0.0)], targets, smooth=1)
            for pts, typ in routes:
                self.lines.append({"coords": pts, "type": typ, "kind": "route"})
            if cstreet:
                self._castle_street([N] + [np.array(q_) for pts, _t in routes for q_ in pts])
            # the main street through N (for markets and back lanes)
            self.main = self._main_line(prim)
        # civic heart
        if self.kind == "Village":
            self._green()
        else:
            self._market()
        if self.kind == "City":
            self._precinct()
        if self.arch in ("river_loop", "loop_city") and getattr(self, "loop", None):
            self._loop_spine()
        # town fabric
        self.wall = None
        A = self.arch
        band = None
        if (self.castle and self.castle.get("form") == "citadel"
                and (self.kind == "City" or (self.kind == "Town" and self._town_walled()))):
            # (P4a fix F8) the citadel's wrap is known before the back lanes: no lane is laid
            # across the line its curtain will take (none is cut into stubs by it)
            cw = self._citadel_wrap()
            band = cw.buffer(7.0, join_style=2).difference(cw.buffer(-7.0, join_style=2))
            self.blocks.append(band)
        if self.kind != "Village" and A != "planted_grid":
            self._back_lanes()
        ex = int(getattr(self, "extra_lanes", 0))
        if ex and A != "planted_grid":
            # fix round C (spare plots guaranteed): a place whose streets ran out of frontage for
            # its houses and the spare plots growth needs is laid again with more lanes - a
            # village its back lanes, a town an outer tier - the way a growing place opened them
            if self.kind == "Village":
                self._back_lanes(tiers=tuple(range(1, ex + 1)), contour_tiers=tuple(range(1, ex + 1)))
            else:
                self._back_lanes(tiers=tuple(range(2, ex + 2)), contour_tiers=tuple(range(3, ex + 3)))
        if band is not None:
            self.blocks = [b for b in self.blocks if b is not band]
        if A in ("port_town", "port_city", "strand_village") and self.coastline is not None:
            self._quay()
        # walls (AFTER ARGON revC 3: after the back lanes and the quay, so the organic outline
        # is the core skeleton as it stood; before the rings and the other roads, which gather
        # to its gates)
        if self.kind == "City" or (self.kind == "Town" and self._town_walled()):
            self._walls()
        if self.wall is not None and self._t12() and A != "planted_grid":
            self._t14_cross_lanes()
            self._t14_outer_lanes()
        if self.kind == "City" and self.arch != "loop_city":
            self._rings()         # (a loop city has its long parallel streets instead: PLAN_C C4)
        if len(self.entries) == 1:
            self._end_loop()
        self._water_lane()
        # secondary routes to the skeleton
        rest = [e for e in self.entries if e not in prim]
        rest_k = [e for e in rest if e["cls"] == "kings" and any(L["type"] == "kings_road" for L in self.lines)]
        rest_o = [e for e in rest if e not in rest_k]
        # a further king's road joins the king's road (it stays one continuous royal way)
        if rest_k:
            self._route_rest(rest_k, only=("kings_road",))
        if rest_o:
            self._route_rest(rest_o)
        self._river_gorge_quay()

    def _end_loop(self):
        """A one-road place: the road does not stop dead at the nucleus; it runs on round a loop
        (a close of houses, the way a one-road village gathers round its end)."""
        rng = self._r("endloop")
        e = self.entries[0]
        away = -_u(e["bearing"])
        r = {"Village": rng.uniform(55, 75), "Town": rng.uniform(85, 110), "City": 140.0}[self.kind]
        for turn in (0.0, 35.0, -35.0, 70.0, -70.0):
            d = _u((_brg(*away) + turn) % 360)
            ctr = self.N + d * r * 0.9
            ring = Point(ctr).buffer(r, 24)
            ring = Polygon(_chaikin(np.array(ring.exterior.coords)[:-1] * np.array([1.0, 1.0]), 1, closed=True))
            line = LineString(ring.exterior.coords)
            pieces = [p for p in self._clip_lane(line) if p.length > 60]
            if not pieces:
                continue
            piece = max(pieces, key=lambda p: p.length)
            pts = self._connect(piece, "street", maxlen=r * 0.6)
            typ = "street" if self.kind != "City" else "street"
            self.lines.append({"coords": pts, "type": typ, "kind": "skel"})
            return

    def _water_lane(self):
        """A lane down to the shore or the river bank when the water trades need it and no road
        comes near the water: it ends at a landing (a named feature)."""
        roles = {ROLE.get(b["sub"]) for b in self.roster}
        if not roles & {"quay", "mill", "ferry"}:
            return
        target = None
        if self.sea is not None:
            target = self.sea
        elif self.river_poly is not None:
            target = self.river_poly
        if target is None:
            return
        tb = target.boundary
        q = np.array(tb.interpolate(tb.project(Point(self.N))).coords[0])
        if not self.inner_box.buffer(-20).contains(Point(q)):
            return
        lines = [LineString(L["coords"]) for L in self.lines]
        net = unary_union(lines) if lines else None
        if net is not None and net.distance(Point(q)) < 45.0:
            return
        inland = _unit(self.N - q)
        end = q + inland * 14.0
        if self.sea is None and self.river is not None and "levels" in self.river:
            if (self.landform == "incised_loop"
                    or float(self._river_bank_h_pts([end[0]], [end[1]])[0]) > QUAY_MAX_BANK_H):
                return
        if net is None:
            return
        a = None
        best = None
        for o in _lines_of(net):
            p = o.interpolate(o.project(Point(end)))
            d = p.distance(Point(end))
            if best is None or d < best[0]:
                best = (d, np.array(p.coords[0]))
        a = best[1]
        ln = LineString([a, end])
        if ln.length > 0.7 * self.R:
            return
        if self.water_all is not None and ln.intersects(self.water_all.buffer(4.0)):
            return
        if self.scarp_poly is not None and ln.intersects(self.scarp_poly):
            return
        for b in self.blocks:
            if ln.intersects(b):
                return
        pts = None
        for bow in (6.0, -6.0, 0.0):
            cand_pts = (_chaikin(np.array([a, (a + end) / 2 + _perp(_unit(end - a)) * bow, end]), 1)
                        if bow else np.array([a, end]))
            pln = LineString(cand_pts)
            if self.water_all is not None and pln.intersects(self.water_all.buffer(4.0)):
                continue
            if self.scarp_poly is not None and pln.intersects(self.scarp_poly):
                continue
            if any(pln.intersects(b) for b in self.blocks):
                continue
            pts = cand_pts
            break
        if pts is None:
            return
        self.lines.append({"coords": pts, "type": "lane" if self.kind != "Village" else "track",
                           "kind": "skel"})
        self.features.append({"kind": "landing", "x": round(float(end[0]), 2), "z": round(float(end[1]), 2)})

    def _river_bank_h_pts(self, xs, zs, use_land=True):
        """Height (m) of the land above the local river water level at points (xs, zs)."""
        xs = np.atleast_1d(np.asarray(xs, dtype=float))
        zs = np.atleast_1d(np.asarray(zs, dtype=float))
        if self.river is None or "levels" not in self.river or "cum" not in self.river or not len(xs):
            return np.zeros(len(xs), dtype=float)
        rl = LineString(self.river["line"])
        sp = shapely.line_locate_point(rl, shapely.points(np.stack([xs, zs], axis=1)))
        lv = np.interp(sp, self.river["cum"], self.river["levels"])
        grid = self.h_land if (use_land and getattr(self, "h_land", None) is not None) else self.h
        hv = ndimage.map_coordinates(grid, [zs / self.c, xs / self.c], order=1, mode="nearest")
        return hv - lv

    def _river_gorge_quay(self):
        """F3-B2: in a gorge or wherever the river bank near the town exceeds QUAY_MAX_BANK_H, search
        both upstream and downstream along both banks for the nearest reachable stretch of low bank
        on the map and route a lane to it off the scarp; if no low bank exists anywhere on the map,
        grade a low waterside landing at the foot of the lowest reachable rim point, route a stair
        lane down to it off the scarp, and record feature {'kind': 'quay_stair'}."""
        if self.sea is not None or self.coastline is not None:
            return
        if self.river is None or self.river_poly is None or "levels" not in self.river:
            return
        quay_items = [b for b in self.roster
                      if self._role_of(b) == "quay" and b["sub"] not in ("Lighthouse", "Salt Pan")]
        if not quay_items:
            return
        joined = self._joined_lines() or set(range(len(self.lines)))
        tb = self.river_poly.boundary
        c, n = self.c, self.n
        if self.landform != "incised_loop":
            # Keep non-gorge river layouts untouched when a joined street near the town already
            # fronts a reachable low bank (<= QUAY_MAX_BANK_H).
            has_near_low = False
            for li in sorted(joined):
                L = self.lines[li]
                if L["type"] in CROSSING_TYPES:
                    continue
                gln = LineString(L["coords"])
                if gln.distance(self.river_poly) > 38.0:
                    continue
                ln_ = _Line(L["coords"])
                cnt_ok = 0
                for s_ in np.arange(4.0, max(4.1, ln_.L - 4.0), 8.0):
                    p_ = ln_.pt(float(s_))
                    if float(np.hypot(*(p_ - self.N))) > 0.85 * self.R:
                        continue
                    if self.river_poly.distance(Point(p_)) > 38.0:
                        continue
                    qb = np.array(tb.interpolate(tb.project(Point(p_))).coords[0])
                    pw = qb + _unit(p_ - qb) * 8.0
                    bhs = self._river_bank_h_pts([p_[0], pw[0]], [p_[1], pw[1]])
                    ii = min(max(int(round(pw[1] / c)), 0), n - 1)
                    jj = min(max(int(round(pw[0] / c)), 0), n - 1)
                    if (float(np.max(bhs)) <= QUAY_MAX_BANK_H
                            and not self.scarp[ii, jj]
                            and self.grade_land[ii, jj] <= HOUSE_MAX_GRADE):
                        cnt_ok += 1
                if cnt_ok >= 3:
                    has_near_low = True
                    break
            if has_near_low:
                return
            qN = np.array(tb.interpolate(tb.project(Point(self.N))).coords[0])
            endN = qN + _unit(self.N - qN) * 14.0
            if float(self._river_bank_h_pts([endN[0]], [endN[1]])[0]) <= QUAY_MAX_BANK_H:
                return

        self._gorge_quay_active = True
        rl = LineString(self.river["line"])
        rln = _Line(self.river["line"])
        W = float(self.river["W"])
        if rln.L < 100.0:
            return

        # If an existing joined street elsewhere on the map already runs along a natural low bank,
        # adopt it directly without laying a duplicate parallel lane.
        best_exist = None
        for li in sorted(joined):
            L = self.lines[li]
            if L["type"] in CROSSING_TYPES:
                continue
            gln = LineString(L["coords"])
            if gln.distance(self.river_poly) > 36.0:
                continue
            ln_ = _Line(L["coords"])
            pts_ok = []
            for s_ in np.arange(4.0, max(4.1, ln_.L - 4.0), 8.0):
                p_ = ln_.pt(float(s_))
                dw = self.river_poly.distance(Point(p_))
                if not (12.0 <= dw <= 36.0):
                    pts_ok = []
                    continue
                qb = np.array(tb.interpolate(tb.project(Point(p_))).coords[0])
                pw = qb + _unit(p_ - qb) * 8.0
                bhs = self._river_bank_h_pts([p_[0], pw[0]], [p_[1], pw[1]])
                ii = min(max(int(round(pw[1] / c)), 0), n - 1)
                jj = min(max(int(round(pw[0] / c)), 0), n - 1)
                if (float(np.max(bhs)) <= QUAY_MAX_BANK_H
                        and not self.scarp[ii, jj]
                        and self.grade_land[ii, jj] <= HOUSE_MAX_GRADE):
                    pts_ok.append(p_)
                    if len(pts_ok) >= 7:
                        mid_p = pts_ok[len(pts_ok) // 2]
                        d_n = float(np.hypot(*(mid_p - self.N)))
                        if best_exist is None or d_n < best_exist[0]:
                            best_exist = (d_n, mid_p.copy())
                else:
                    pts_ok = []
        if best_exist is not None:
            self._gorge_quay_pt = best_exist[1]
            return

        gz_keep = None
        if getattr(self, "gorge", None) is not None and self.crossing_corr is not None:
            gz_keep = self.crossing_corr.buffer(self.gorge_w + 30.0)
            shapely.prepare(gz_keep)

        def _setup_route():
            bpolys = list(self.blocks)
            if self.water_all is not None:
                bpolys.append(self.water_all.buffer(max(4.0, c * 0.8)))
            if self.scarp_poly is not None:
                bpolys.append(self.scarp_poly.buffer(max(4.5, c * 1.1)))
            if gz_keep is not None:
                bpolys.append(gz_keep)
            blk = self._block_grid(bpolys)
            if blk is None:
                blk = np.zeros((n, n), dtype=bool)
            blk = blk | ndimage.binary_dilation(self.scarp, iterations=1)
            blk = blk | (self.X < 8.0) | (self.Z < 8.0) | (self.X > self.size - 8.0) | (self.Z > self.size - 8.0)
            src, exact, jlines = [], {}, []
            for li in sorted(joined):
                L = self.lines[li]
                if L["type"] in CROSSING_TYPES:
                    continue
                jlines.append(LineString(L["coords"]))
                off = {"kings_road": 0.0, "arterial": 0.0, "street": 15.0, "lane": 35.0,
                       "track": 20.0}.get(L["type"], 25.0)
                ln_ = _Line(L["coords"])
                for s_ in np.arange(0.0, ln_.L + 0.01, c * 0.7):
                    p_ = ln_.pt(float(s_))
                    if min(p_[0], p_[1], self.size - p_[0], self.size - p_[1]) < 14.0:
                        continue
                    if gz_keep is not None and gz_keep.contains(Point(p_)):
                        continue
                    k_ = self.cell_of(p_)
                    if blk[k_ // n, k_ % n]:
                        continue
                    if k_ not in exact:
                        exact[k_] = p_
                        src.append((k_, off))
            if not src or not jlines:
                return None
            jnet = unary_union(jlines)
            extra = np.where(self.wall_cells, 250.0 / c, 0.0) if self.wall is not None else None
            saved_deck = getattr(self, "h_deck", None)
            try:
                self.h_deck = None
                self.make_costs(block=blk, extra=extra)
                dist, pred, virt = self.dijkstra(src)
            finally:
                self.h_deck = saved_deck
            return dist, pred, virt, src, exact, jnet

        def _emit_quay(sg, s0, s1, off_road, rstate, is_stair):
            dist, pred, virt, src, exact, jnet = rstate
            part = substring(rl, float(s0), float(s1))
            best_off = None
            for osg in (1.0, -1.0):
                off = part.offset_curve(osg * (W / 2.0 + off_road))
                for piece in _lines_of(off):
                    mid = np.array(piece.interpolate(0.5, normalized=True).coords[0])
                    if self.bank_side(mid) == sg and not self.river_poly.contains(Point(mid)):
                        if best_off is None or piece.length > best_off.length:
                            best_off = piece
            if best_off is None:
                us = np.linspace(float(s0), float(s1), max(4, int((s1 - s0) / 8.0) + 1))
                best_off = LineString([rln.pt(float(u)) + _perp(rln.tan(float(u), 10.0)) * sg * (W / 2.0 + off_road)
                                       for u in us])
            pieces = [p for p in self._clip_skel(best_off) if p.length >= 36.0]
            if not pieces:
                return False
            piece = max(pieces, key=lambda p: p.length)
            q_pts = np.asarray(piece.coords, dtype=float)
            if dist[self.cell_of(q_pts[-1])] < dist[self.cell_of(q_pts[0])]:
                q_pts = q_pts[::-1]
            q_start, q_end = q_pts[0].copy(), q_pts[-1].copy()

            best_q = None
            for o in _lines_of(jnet):
                qq = o.interpolate(o.project(Point(q_start)))
                dq = qq.distance(Point(q_start))
                if best_q is None or dq < best_q[0]:
                    best_q = (dq, np.array(qq.coords[0]))
            dq, qv = best_q
            link_segs = []
            if dq < 0.05:
                q_pts[0] = qv
                q_start = qv.copy()
            else:
                direct_ok = False
                if dq <= 32.0:
                    con = LineString([q_start, qv])
                    h_ab = ndimage.map_coordinates(self.h_land, [[q_start[1] / c, qv[1] / c],
                                                                 [q_start[0] / c, qv[0] / c]],
                                                   order=1, mode="nearest")
                    g_con = abs(float(h_ab[1] - h_ab[0])) / max(dq, 1e-6)
                    direct_ok = (
                        g_con <= PULL_MAX_GRADE
                        and (self.water_all is None or not con.intersects(self.water_all.buffer(3.0)))
                        and (self.scarp_poly is None or not con.intersects(self.scarp_poly))
                        and (self.wall is None or not con.intersects(self.wall["geom"]))
                        and (gz_keep is None or not con.intersects(gz_keep))
                        and not any(con.intersects(b) for b in self.blocks)
                    )
                if direct_ok:
                    link_segs = [np.array([q_start, qv])]
                else:
                    k_start = self.cell_of(q_start)
                    path = self.trace(pred, virt, k_start)
                    if path is None:
                        return False
                    if len(path) == 1:
                        rv = exact[path[0]]
                        if float(np.hypot(*(rv - q_start))) < 0.05:
                            q_pts[0] = rv
                            q_start = rv.copy()
                        else:
                            con = LineString([q_start, rv])
                            if ((self.scarp_poly is not None and con.intersects(self.scarp_poly))
                                    or (self.water_all is not None and con.intersects(self.water_all.buffer(0.5)))):
                                return False
                            link_segs = [np.array([q_start, rv])]
                    else:
                        saved_deck = getattr(self, "h_deck", None)
                        saved_exact = getattr(self, "_root_exact", {})
                        try:
                            self.h_deck = None
                            self._root_exact = exact
                            routes = self.route_tree(src, [(k_start, q_start, "lane")], smooth=1)
                        finally:
                            self.h_deck = saved_deck
                            self._root_exact = saved_exact
                        clean_r = bool(routes)
                        for r_pts, _rt in routes:
                            rln_ = LineString(r_pts)
                            if ((self.scarp_poly is not None and rln_.intersects(self.scarp_poly))
                                    or (self.water_all is not None and rln_.intersects(self.water_all.buffer(0.5)))
                                    or (gz_keep is not None and rln_.intersects(gz_keep))):
                                clean_r = False
                                break
                        if clean_r:
                            link_segs = [r_pts for r_pts, _rt in routes]
                        else:
                            raw_pts = np.array([self.cell_xy(ck) for ck in path], dtype=float)
                            raw_pts[0] = q_start
                            raw_pts[-1] = exact[path[-1]]
                            rln_ = LineString(raw_pts)
                            if ((self.scarp_poly is not None and rln_.intersects(self.scarp_poly))
                                    or (self.water_all is not None and rln_.intersects(self.water_all.buffer(0.5)))
                                    or (gz_keep is not None and rln_.intersects(gz_keep))):
                                return False
                            link_segs = [raw_pts]

            self.lines.append({"coords": q_pts, "type": "lane", "kind": "skel"})
            for lpts in link_segs:
                self.lines.append({"coords": lpts, "type": "lane", "kind": "skel"})
            if is_stair:
                self.features.append({"kind": "quay_stair", "x": round(float(q_start[0]), 2),
                                      "z": round(float(q_start[1]), 2)})
            self.features.append({"kind": "landing", "x": round(float(q_end[0]), 2),
                                  "z": round(float(q_end[1]), 2)})
            self._gorge_quay_pt = np.array(LineString(q_pts).interpolate(0.5, normalized=True).coords[0])
            return True

        rstate = _setup_route()
        if rstate is None:
            return
        dist0 = rstate[0]

        clear_parts = [b.buffer(6.0) for b in self.blocks]
        if self.wall is not None:
            clear_parts.append(self.wall["geom"].buffer(12.0))
        if gz_keep is not None:
            clear_parts.append(gz_keep)
        if self.streams is not None:
            clear_parts.append(self.streams.buffer(8.0))
        keep_clear = unary_union(clear_parts) if clear_parts else None
        if keep_clear is not None:
            shapely.prepare(keep_clear)
        wat_buf = self.water_all.buffer(2.0) if self.water_all is not None else None
        if wat_buf is not None:
            shapely.prepare(wat_buf)
        sc_buf = self.scarp_poly.buffer(2.0) if self.scarp_poly is not None else None
        if sc_buf is not None:
            shapely.prepare(sc_buf)

        step_s = 8.0
        ss = np.arange(24.0, rln.L - 24.0, step_s)
        if len(ss) < 8:
            return
        want_w = max(9, int(round(min(176.0, max(72.0, 28.0 * len(quay_items))) / step_s)))
        min_w = 7   # >= 48 m along the bank
        in_box16 = box(16.0, 16.0, self.size - 16.0, self.size - 16.0)

        # Case 1: search both upstream and downstream (both banks) for the nearest natural low bank.
        nat_cands = []
        for off_road in (QUAY_OFFSET, 18.0):
            for sg in (1.0, -1.0):
                p_wat = np.empty((len(ss), 2))
                p_rd = np.empty((len(ss), 2))
                p_in = np.empty((len(ss), 2))
                for idx_s, s_ in enumerate(ss):
                    pt, tan = rln.at(float(s_))
                    nrm = _perp(tan) * sg
                    p_wat[idx_s] = pt + nrm * (W / 2.0 + 8.0)
                    p_rd[idx_s] = pt + nrm * (W / 2.0 + off_road)
                    p_in[idx_s] = pt + nrm * (W / 2.0 + off_road + 14.0)
                ok = (shapely.contains_xy(in_box16, p_wat[:, 0], p_wat[:, 1])
                      & shapely.contains_xy(in_box16, p_rd[:, 0], p_rd[:, 1])
                      & shapely.contains_xy(in_box16, p_in[:, 0], p_in[:, 1]))
                for arr in (p_wat, p_rd, p_in):
                    if wat_buf is not None:
                        ok &= ~shapely.contains_xy(wat_buf, arr[:, 0], arr[:, 1])
                    if keep_clear is not None:
                        ok &= ~shapely.contains_xy(keep_clear, arr[:, 0], arr[:, 1])
                    if sc_buf is not None:
                        ok &= ~shapely.contains_xy(sc_buf, arr[:, 0], arr[:, 1])
                    bh = self._river_bank_h_pts(arr[:, 0], arr[:, 1])
                    ii = np.clip(np.rint(arr[:, 1] / c).astype(int), 0, n - 1)
                    jj = np.clip(np.rint(arr[:, 0] / c).astype(int), 0, n - 1)
                    ok &= (bh <= QUAY_MAX_BANK_H) & ~self.scarp[ii, jj] & (self.grade_land[ii, jj] <= HOUSE_MAX_GRADE)
                rd_cells = np.array([self.cell_of(p) for p in p_rd], dtype=int)
                ok &= np.isfinite(dist0[rd_cells])
                d_change = np.diff(np.concatenate([[0], ok.astype(np.int8), [0]]))
                for a_i, b_i in zip(np.nonzero(d_change == 1)[0], np.nonzero(d_change == -1)[0]):
                    if b_i - a_i < min_w:
                        continue
                    wlen = min(b_i - a_i, want_w)
                    for st_i in range(int(a_i), int(b_i) - wlen + 1, 2):
                        en_i = st_i + wlen - 1
                        d_net = min(float(dist0[rd_cells[st_i]]), float(dist0[rd_cells[en_i]]))
                        mid_p = p_rd[(st_i + en_i) // 2]
                        sc_c = 0.35 * d_net + float(np.hypot(*(mid_p - self.N)))
                        nat_cands.append((sc_c, sg, float(ss[st_i]), float(ss[en_i]), off_road))
            if nat_cands:
                break
        nat_cands.sort(key=lambda x: x[0])
        for _sc, sg, s0, s1, off_road in nat_cands[:8]:
            if _emit_quay(sg, s0, s1, off_road, rstate, is_stair=False):
                return

        # Case 2: no natural low bank exists on the map - place the quay at the foot of the lowest
        # reachable point of the rim, grade a smooth waterside landing + non-scarp hollow up to the
        # plateau, route a stair lane down to it, and record {'kind': 'quay_stair'}.
        off_road = 28.0
        D_shelf = max(68.0, float(getattr(self, "gorge_w", 0.0)) + 16.0)
        d_rim = W / 2.0 + max(30.0, float(getattr(self, "gorge_w", 28.0)) + 4.0)
        d_top = W / 2.0 + D_shelf + 44.0
        in_box18 = box(18.0, 18.0, self.size - 18.0, self.size - 18.0)
        all_lines_buf = (unary_union([LineString(L["coords"]).buffer(12.0) for L in self.lines])
                         if self.lines else None)
        skel_lines = [LineString(L["coords"]).buffer(12.0) for L in self.lines if L.get("kind") == "skel"]
        skel_buf = unary_union(skel_lines) if skel_lines else None

        foot_cands = []
        for road_guard in (all_lines_buf, skel_buf, None):
            if road_guard is not None:
                shapely.prepare(road_guard)
            for win_w in (want_w, 12, 8):
                for sg in (1.0, -1.0):
                    p_wat = np.empty((len(ss), 2))
                    p_rd = np.empty((len(ss), 2))
                    p_rim = np.empty((len(ss), 2))
                    p_top = np.empty((len(ss), 2))
                    for idx_s, s_ in enumerate(ss):
                        pt, tan = rln.at(float(s_))
                        nrm = _perp(tan) * sg
                        p_wat[idx_s] = pt + nrm * (W / 2.0 + 6.0)
                        p_rd[idx_s] = pt + nrm * (W / 2.0 + off_road)
                        p_rim[idx_s] = pt + nrm * d_rim
                        p_top[idx_s] = pt + nrm * d_top
                    ok = (shapely.contains_xy(in_box18, p_wat[:, 0], p_wat[:, 1])
                          & shapely.contains_xy(in_box18, p_rd[:, 0], p_rd[:, 1])
                          & shapely.contains_xy(in_box18, p_top[:, 0], p_top[:, 1]))
                    for arr in (p_wat, p_rd, p_rim, p_top):
                        if wat_buf is not None:
                            ok &= ~shapely.contains_xy(wat_buf, arr[:, 0], arr[:, 1])
                        if keep_clear is not None:
                            ok &= ~shapely.contains_xy(keep_clear, arr[:, 0], arr[:, 1])
                    if road_guard is not None:
                        for arr in (p_wat, p_rd, p_rim):
                            ok &= ~shapely.contains_xy(road_guard, arr[:, 0], arr[:, 1])
                    top_cells = np.array([self.cell_of(p) for p in p_top], dtype=int)
                    ok &= np.isfinite(dist0[top_cells])
                    rim_bh = self._river_bank_h_pts(p_rim[:, 0], p_rim[:, 1])
                    d_change = np.diff(np.concatenate([[0], ok.astype(np.int8), [0]]))
                    for a_i, b_i in zip(np.nonzero(d_change == 1)[0], np.nonzero(d_change == -1)[0]):
                        if b_i - a_i < win_w:
                            continue
                        for st_i in range(int(a_i), int(b_i) - win_w + 1, 2):
                            en_i = st_i + win_w - 1
                            mean_bh = float(np.mean(rim_bh[st_i:en_i + 1]))
                            d_net = float(np.min(dist0[top_cells[st_i:en_i + 1]]))
                            sc_f = mean_bh + 0.004 * d_net
                            foot_cands.append((sc_f, sg, float(ss[st_i]), float(ss[en_i])))
                if foot_cands:
                    break
            if foot_cands:
                break
        if not foot_cands:
            return
        foot_cands.sort(key=lambda x: x[0])
        _scf, sg, s0, s1 = foot_cands[0]

        d, sproj = self._line_field(self.river["line"])
        lv = np.interp(sproj, self.river["cum"], self.river["levels"])
        lv = ndimage.gaussian_filter(lv, sigma=max(2.0, 30.0 / c), mode="nearest")
        rx = np.interp(sproj, rln.cum, rln.p[:, 0])
        rz = np.interp(sproj, rln.cum, rln.p[:, 1])
        tx = (np.interp(np.minimum(rln.L, sproj + 2.0), rln.cum, rln.p[:, 0])
              - np.interp(np.maximum(0.0, sproj - 2.0), rln.cum, rln.p[:, 0]))
        tz = (np.interp(np.minimum(rln.L, sproj + 2.0), rln.cum, rln.p[:, 1])
              - np.interp(np.maximum(0.0, sproj - 2.0), rln.cum, rln.p[:, 1]))
        same_bank = ((self.X - rx) * (-tz) + (self.Z - rz) * tx) * sg > 0.0
        d_bank = d - W / 2.0
        h_shelf = lv + 1.0 + 0.025 * np.clip(d_bank, 0.0, D_shelf)
        zone = same_bank & (d_bank > 0.0) & (d_bank <= D_shelf + 6.0) & (sproj >= s0) & (sproj <= s1)
        dh_max = float(np.max(np.maximum(0.0, self.h[zone] - h_shelf[zone]))) if zone.any() else 8.0
        W_back = min(85.0, max(36.0, 1.5 * dh_max / 0.24))
        W_end = 26.0
        w_d = 1.0 - _smooth01(D_shelf, D_shelf + W_back, d_bank)
        w_s = _smooth01(s0 - W_end, s0, sproj) * (1.0 - _smooth01(s1, s1 + W_end, sproj))
        w = np.where(same_bank & (d_bank > 0.0) & ~self.wet, w_d * w_s, 0.0)
        self.h = np.where(w > 0.0, np.minimum(self.h, (1.0 - w) * self.h + w * h_shelf), self.h)
        if self.lvl is not None:
            upd_lvl = (same_bank & (d_bank >= -2.0) & (d_bank <= D_shelf + W_back)
                       & (sproj >= s0 - W_end) & (sproj <= s1 + W_end))
            self.lvl = np.where(upd_lvl, lv, self.lvl)
        if getattr(self, "_gorge_deep", None) is not None:
            self._gorge_deep = self._gorge_deep & ~(w > 0.15)
            self.gorge_cells = None
        self._h_route = None
        gy, gx = np.gradient(self.h, c)
        self.grade = np.hypot(gx, gy)
        self._land_measures()
        if getattr(self, "h_deck", None) is not None and self.crossing_corr is not None:
            reach_c = (W / 2.0 + 3.0 * c
                       + (getattr(self, "gorge_w", 0.0) if self.landform == "incised_loop" else 0.0))
            hd = self.h_land.copy()
            for Xc, nrm_c in (self.crossing_sites or [self.crossing_site]):
                cg = LineString([Xc - nrm_c * reach_c, Xc + nrm_c * reach_c]).buffer(c * 0.8, cap_style=2)
                mk_c = shapely.contains_xy(cg, self.X.ravel(), self.Z.ravel()).reshape(n, n)
                if mk_c.any():
                    hd[mk_c] = float(hd[mk_c].max())
            self.h_deck = hd

        rstate2 = _setup_route()
        if rstate2 is None:
            return
        _emit_quay(sg, s0, s1, off_road, rstate2, is_stair=True)

    def _joined_lines(self):
        """Indices of the lines joined (through any others) to the line that passes the nucleus:
        a lane the clipping left floating must not be where an entry's road comes to an end."""
        geoms = [LineString(L["coords"]) for L in self.lines]
        if not geoms:
            return set()
        tree = shapely.STRtree(geoms)
        start = min(range(len(geoms)), key=lambda i: geoms[i].distance(Point(self.N)))
        seen = {start}
        todo = [start]
        while todo:
            i = todo.pop()
            for j in tree.query(geoms[i], predicate="dwithin", distance=0.05):
                j = int(j)
                if j not in seen:
                    seen.add(j)
                    todo.append(j)
        return seen

    def _route_rest(self, rest, only=None):
        c = self.c
        joined = self._joined_lines()
        if True:
            src = []
            exact = {}
            for li, L in enumerate(self.lines):
                if only is not None and L["type"] not in only:
                    continue
                if li not in joined:
                    continue
                pts = L["coords"]
                off = {"kings_road": 0.0, "arterial": 0.0, "street": 25.0, "lane": 70.0,
                       "track": 10.0}.get(L["type"], 40.0)
                ln = _Line(pts)
                gz_keep = None
                if getattr(self, "gorge", None) is not None and self.crossing_corr is not None:
                    # fix round C: never join a road where the gorge deck will replace the road
                    # (it was left hanging off the stretch the bridge took over)
                    gz_keep = self.crossing_corr.buffer(self.gorge_w + 30.0)
                    shapely.prepare(gz_keep)
                for s in np.arange(0.0, ln.L + 0.01, c * 0.7):
                    p = ln.pt(s)
                    # never join out at the rim: two roads would run along the map's edge
                    if min(p[0], p[1], self.size - p[0], self.size - p[1]) < 0.14 * self.R:
                        continue
                    if gz_keep is not None and gz_keep.contains_properly(Point(p)):
                        continue
                    k = self.cell_of(p)
                    if k not in exact:
                        exact[k] = p
                        # F3-C2: a road joins a hill road at the foot or the head of its switchbacks,
                        # not on a leg between hairpins (High Morborough's track met a leg in a V)
                        src.append((k, off + (SERP_ATTACH_COST if self._on_serp_leg(p) else 0.0)))
            self._root_exact = exact
            blk = self._block_grid(self.blocks)
            extra = None
            if self.wall is not None:
                extra = np.where(self.wall_cells, 70.0 / c, 0.0)
            self.make_costs(block=blk, extra=extra)
            targets = [(self.cell_of(e["pt"]), e["pt"], self.road_type_for(e, False)) for e in rest]
            routes = self.route_tree(src, targets, smooth=1)
            for pts, typ in routes:
                self.lines.append({"coords": pts, "type": typ, "kind": "route"})

    def _town_walled(self):
        rng = self._r("walled")
        if any(e["cls"] in ("border", "pass") for e in self.entries):
            return rng.random() < 0.55
        if self.arch == "castle_gate":
            return rng.random() < 0.45
        return rng.random() < 0.12

    def _castle_street(self, src):
        """(PLAN_CT CT-5, D8) A rule-2 castle's gate street: routed (by the town's one planner, on the costs as set)
        from the town's streets `src` to the stem's outer end (castle["gate"]), then on in a straight line along the
        gate's axis to the REAL gate mouth (castle["street_end"]), so it meets the gatehouse square-on across the
        green. The way, mouth first, is kept as castle["street"] (walls_out's gate, the exported gate_way)."""
        A, F = (np.asarray(self.castle[k], dtype=float) for k in ("gate", "street_end"))
        self._root_exact = {**self._root_exact, **{self.cell_of(q_): q_ for q_ in src}}
        way = None
        for pts, rt in self.route_tree([(self.cell_of(q_), 0.0) for q_ in src], [(self.cell_of(A), A, "street")],
                                       smooth=1):
            pts = np.asarray(pts, dtype=float)
            if way is None and len(pts) and float(np.hypot(*(pts[0] - A))) < 0.5:
                pts = way = np.vstack([F, pts])
            elif way is None and len(pts) and float(np.hypot(*(pts[-1] - A))) < 0.5:
                pts = np.vstack([pts, F])
                way = pts[::-1]
            self.lines.append({"coords": pts, "type": rt, "kind": "route"})
        if way is None:
            self.notes.append("the castle's gate street found no way to its gate")
        else:
            self.castle["street"] = LineString(way)

    def _castle_exports(self, fit):
        """(CT-5, D8/D9) a rule-2 castle feature's extra keys (town metres): the frame's turn, the spot's stand, the
        gate street's end (the gate mouth) and `gate_way` - the gate street from the mouth out to 20 m past the edge
        of the castle's window (its grounds square, turned and shifted as castle_fit's frame), the castle scene's road."""
        r2 = lambda v: round(float(v), 2)  # noqa: E731
        K, t = np.asarray(self.castle["centre"], dtype=float), float(fit.get("turn_deg") or 0.0)
        S, sh = float(fit["grounds_size"]), fit.get("shift") or [0.0, 0.0]
        win = affinity.translate(affinity.rotate(box(-S / 2.0 - sh[0], -S / 2.0 - sh[1], S / 2.0 - sh[0], S / 2.0 - sh[1]),
                                                 t, origin=(0.0, 0.0)), float(K[0]), float(K[1])).buffer(20.0)
        # (20 m past the square, so a gate by its edge still carries its way: the castle scene clips it, CT-7)
        F, way = self.castle["street_end"], self.castle.get("street")
        gw = []
        if way is not None:
            cut = way.intersection(win)
            part = min(_lines_of(cut), key=lambda g: g.distance(Point(F)), default=None)
            gw = [[r2(x), r2(z)] for x, z in part.coords] if part is not None else []
        # (PLAN_CT2 T13: an apart castle the town wall climbed to is on the wall; its stamped spot keeps "apart")
        stand = getattr(self, "_climb", None) or (self.castle.get("spot") or {}).get("stand") or ""
        return {"turn_deg": r2(t), "stand": stand,
                "street_end": [r2(F[0]), r2(F[1])], "gate_way": gw}

    def _gate_open(self, blocks):
        """(PLAN_FIT D3) `blocks` with a fitted castle's forecourt corridor cut out of its own block, for the
        primary routes only (the gate street reaches `approach`, 1 m off the reserve); every later stage reads
        the uncut block. A square castle: `blocks` itself."""
        fc = (self.castle or {}).get("forecourt")
        if fc is None:
            return blocks
        return [b.difference(fc) if b is self.castle.get("block") else b for b in blocks]

    def _block_grid(self, polys):
        if not polys:
            return None
        u = unary_union(polys)
        return shapely.contains_xy(u, self.X.ravel(), self.Z.ravel()).reshape(self.n, self.n)

    def _main_line(self, prim):
        """The through street as one polyline (entry A -> N -> entry B) for local frames."""
        N = self.N
        key = lambda p: (round(float(p[0]), 1), round(float(p[1]), 1))  # noqa: E731
        adj = {}
        for k, L in enumerate(self.lines):
            a, b = key(L["coords"][0]), key(L["coords"][-1])
            adj.setdefault(a, []).append((b, k, False))
            adj.setdefault(b, []).append((a, k, True))

        def path(src, dst):
            prev = {src: None}
            q = [src]
            while q:
                cur = q.pop(0)
                if cur == dst:
                    break
                for nb, k, rev in adj.get(cur, []):
                    if nb not in prev:
                        prev[nb] = (cur, k, rev)
                        q.append(nb)
            if dst not in prev:
                return None
            segs = []
            cur = dst
            while prev[cur] is not None:
                pc, k, rev = prev[cur]
                c = self.lines[k]["coords"]
                segs.append(c[::-1] if not rev else c)
                cur = pc
            segs = segs[::-1]
            # each seg runs from its start toward dst once reversed properly
            out = []
            for sgm in segs:
                sgm = sgm[::-1]
                out.append(sgm if not out else sgm[1:])
            return np.vstack(out) if out else None

        ends = [key(e["pt"]) for e in prim]
        nk = key(N)
        pts = None
        if len(ends) >= 2:
            a = path(ends[0], nk)
            b = path(nk, ends[1])
            if a is not None and b is not None:
                pts = np.vstack([a, b[1:]])
        elif len(ends) == 1:
            a = path(ends[0], nk)
            if a is not None:
                pts = a
        if pts is None or len(pts) < 2:
            t = _u(prim[0]["bearing"]) if prim else np.array([1.0, 0.0])
            pts = np.array([N - t * 60, N + t * 60])
        if len(prim) == 1:
            # a one-road place: the street runs on a little past the nucleus
            t = _unit(pts[-1] - pts[-2])
            pts = np.vstack([pts, pts[-1] + t * 1.0])
        return _Line(pts)

    def _side_free(self, poly):
        if not self.inner_box.contains(poly):
            return False
        if self.water_all is not None and poly.intersects(self.water_all.buffer(6.0)):
            return False
        for b in self.blocks:
            if poly.intersects(b):
                return False
        return True

    def _frame_at_N(self):
        ml = self.main
        s = float(LineString(ml.p).project(Point(self.N)))
        p = ml.pt(s)
        t = ml.tan(s, 25.0)
        return ml, s, p, t

    def _loop_around(self, poly, gap, typ, hw_main):
        """A street round the three free sides of a place beside the main street."""
        ring = poly.buffer(gap, join_style=2).exterior
        ml = LineString(self.main.p)
        cut = ml.buffer(hw_main + 0.5)
        rest = ring.difference(cut)
        if self.scarp_poly is not None:
            rest = rest.difference(self.scarp_poly.buffer(1.0))    # (fix round C: never over a cliff)
        for piece in _lines_of(rest):
            if piece.length < 15:
                continue
            pts = np.array(piece.coords)
            ends = []
            for e in (pts[0], pts[-1]):
                q = np.array(ml.interpolate(ml.project(Point(e))).coords[0])
                # (an end is never joined to the main street across a cliff or open water)
                over = (float(np.hypot(*(q - e))) > 0.05
                        and ((self.scarp_poly is not None and LineString([e, q]).intersects(self.scarp_poly))
                             or (self.water_all is not None and LineString([e, q]).intersects(self.water_all))))
                ends.append(None if over else q)
            full = np.vstack([x for x in (ends[0][None, :] if ends[0] is not None else None, pts,
                                          ends[1][None, :] if ends[1] is not None else None)
                              if x is not None])
            self.lines.append({"coords": full, "type": typ, "kind": "skel"})

    def _market(self):
        rng = self._r("market")
        ml, s, p, t = self._frame_at_N()
        city = self.kind == "City"
        W = rng.uniform(84, 104) if city else rng.uniform(56, 74)
        D = rng.uniform(56, 68) if city else rng.uniform(34, 44)
        hw = ROAD_HW["kings_road"] if self.kings_through else ROAD_HW["arterial"]
        nrm = _perp(t)
        has_market_bld = any(b["sub"] == "Market" for b in self.roster)
        min_mw, min_ml = LANDMARK_MIN_DIMS["Market"]
        W0, D0 = W, D

        def _build_cands(shifts):
            out = []
            for scale in (1.0, 0.8, 0.65, 0.5, 0.42):   # (fix round C, N8: a small market before none)
                pad = 4.0 if (scale >= 0.5 or has_market_bld) else 2.0
                for sg in (1.0, -1.0):
                    for shift in shifts:
                        W, D = W0 * scale, D0 * scale
                        if has_market_bld:
                            W = max(W, min_mw + pad)
                            D = max(D, min_ml + pad)
                        q = ml.pt(s + shift)
                        tq = ml.tan(s + shift, 25.0)
                        nq = _perp(tq) * sg
                        ctr = q + nq * (hw + 1.0 + D / 2.0)
                        poly = _rect(ctr[0], ctr[1], W, D, _angle_for(tq))
                        cost = abs(shift) / 30.0 + (0 if sg > 0 else 0.01) + (1.0 - scale) * 12.0
                        if self.water_all is not None:
                            cost += 0.5 * float(self.water_all.distance(Point(ctr)) < 80)
                        # PLAN_C C3: the market is a landmark - level ground first, never a scarp
                        g, _sp, sc = self._sample9(poly)
                        cost += 6.0 * max(0.0, g - LANDMARK_MAX_GRADE)
                        # (fix round C, item D: the hall that stands on it keeps the landmark limits)
                        mnw_, mxw_, mnl_, mxl_, _s = _catalog("Market")
                        bw_ = max(min_mw, min(mxw_, W - pad)) if has_market_bld else min(mxw_, W - 4.0)
                        bl_ = max(min_ml, min(mxl_, D - pad)) if has_market_bld else min(mxl_, D - 4.0)
                        fp_b = _rect(ctr[0], ctr[1], bw_, bl_, _angle_for(tq))
                        gb_, spb_, scb_ = self._sample9(fp_b)
                        on_scarp_b = bool(sc or scb_ or (self.scarp_poly is not None
                                                         and fp_b.intersection(self.scarp_poly).area > 0.0))
                        gentle = (not on_scarp_b and g <= HOUSE_MAX_GRADE and gb_ <= HOUSE_MAX_GRADE
                                  and spb_ <= max(HOUSE_MAX_SPAN, LANDMARK_SPAN_GRADE * max(bw_, bl_)))
                        out.append((cost, poly, ctr, tq, nq, W, D, gentle))
            out.sort(key=lambda z: z[0])
            return out

        cands = _build_cands((0.0, 30.0, -30.0, 60.0, -60.0, 95.0, -95.0, 135.0, -135.0))
        if has_market_bld and not any(z[7] and self._side_free(z[1]) and not self._crosses_lines(z[1], shrink=1.0)
                                      for z in cands):
            cands = cands + _build_cands((180.0, -180.0, 230.0, -230.0))
        cands = [z for z in cands if z[7]] + [z for z in cands if not z[7]]
        for cost, poly, ctr, tq, nq, W, D, _gentle in cands:
            if self._side_free(poly) and not self._crosses_lines(poly, shrink=1.0):
                self.market = {"poly": poly, "centre": ctr, "t": tq, "n": nq, "W": W, "D": D}
                self.blocks.append(poly.buffer(2.0))
                # fix round C (the user, N8: "was losing the market intentional?"): the market
                # PLACE rides in the layout whether or not the charter has a Market building (6 of
                # the bench world's 10 city charters have none): greens[] kind "market"
                self.greens.append({"kind": "market", "poly": poly})
                self._loop_around(poly, 1.0 + ROAD_HW["street"], "street", hw)
                self.features.append({"kind": "market_cross", "x": round(float(ctr[0]), 2),
                                      "z": round(float(ctr[1]), 2)})
                return
        self.notes.append("no room for a market place beside the main street")

    def _crosses_lines(self, poly, shrink=0.0):
        g = poly.buffer(-shrink) if shrink else poly
        for L in self.lines:
            if g.intersects(LineString(L["coords"])):
                return True
        return False

    def _green(self):
        rng = self._r("green")
        ml, s, p, t = self._frame_at_N()
        big = self.arch == "green_village"
        W = rng.uniform(70, 105) if big else rng.uniform(30, 42)
        D = rng.uniform(42, 62) if big else rng.uniform(20, 28)
        hw = ROAD_HW["street"]
        for sg in (1.0, -1.0):
            for shift in (0.0, 25.0, -25.0, 50.0, -50.0, 80.0, -80.0):
                q = ml.pt(s + shift)
                tq = ml.tan(s + shift, 25.0)
                nq = _perp(tq) * sg
                ctr = q + nq * (hw + 1.0 + D / 2.0)
                base = _rect(ctr[0], ctr[1], W, D, _angle_for(tq))
                poly = Polygon(_chaikin(np.array(base.exterior.coords)[:-1], 3, closed=True))
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if self._side_free(poly) and not self._crosses_lines(poly, 1.0):
                    self.greens.append({"kind": "green", "poly": poly})
                    self.blocks.append(poly.buffer(1.5))
                    if big:
                        self._loop_around(poly, 1.0 + ROAD_HW["street"], "street", hw)
                    self.features.append({"kind": "well", "x": round(float(ctr[0]), 2),
                                          "z": round(float(ctr[1]), 2)})
                    self.green = {"poly": poly, "centre": ctr, "t": tq, "n": nq}
                    return
        # nowhere beside the street: a small green at the nucleus itself (always one green)
        poly = Point(self.N + _perp(t) * 14).buffer(10.0)
        self.greens.append({"kind": "green", "poly": poly})
        self.blocks.append(poly)
        self.green = {"poly": poly, "centre": self.N, "t": t, "n": _perp(t)}
        self.notes.append("village green squeezed to a small plot")

    def _precinct(self):
        rng = self._r("precinct")
        ml, s, p, t = self._frame_at_N()
        mnw, mxw, mnl, mxl, _ = _catalog("Cathedral")
        cw, cl = rng.uniform((mnw + mxw) / 2, mxw), rng.uniform((mnl + mxl) / 2, mxl)
        self.cath_dims = (cw, cl)
        Wp, Dp = cl + rng.uniform(28, 40), cw + rng.uniform(34, 46)
        hw = ROAD_HW["arterial"]
        cands = []
        msign = 1.0
        if self.market:
            msign = float(np.sign(np.dot(self.market["n"], _perp(t)))) or 1.0
        for shift in (0, 70, -70, 130, -130, 190, -190):
            for sg in (-msign, msign):
                q = ml.pt(s + shift)
                tq = ml.tan(s + shift, 30.0)
                nq = _perp(tq) * sg
                off = hw + 2.0 + Dp / 2.0
                if sg == msign and self.market:
                    off += self.market["D"] + 12
                ctr = q + nq * off
                poly = _rect(ctr[0], ctr[1], Wp, Dp, _angle_for(tq))
                cost = abs(shift) / 70 + (0 if sg != msign else 0.6)
                # PLAN_C C3: the cathedral wants level ground (and C4: toward a loop's tip)
                g, _sp, sc = self._sample9(_rect(ctr[0], ctr[1], cw * 1.1, cl * 1.1, _angle_for(tq)))
                cost += 8.0 * max(0.0, g - LANDMARK_MAX_GRADE) + (50.0 if (sc or g > HOUSE_MAX_GRADE) else 0.0)
                cost += 25.0 if _sp > LANDMARK_SPAN_GRADE * max(cw, cl) else 0.0     # (fix round C, item D)
                cost += self._tip_bonus(ctr)
                cands.append((cost, poly, ctr, tq, nq))
        cands.sort(key=lambda z: z[0])
        for _, poly, ctr, tq, nq in cands:
            if self._side_free(poly) and not self._crosses_lines(poly, 0.5):
                self.precinct = {"poly": poly, "centre": ctr, "t": tq, "n": nq}
                self.blocks.append(poly.buffer(1.0))
                self._loop_around(poly, 1.0 + ROAD_HW["lane"], "lane", hw)
                self.greens.append({"kind": "close", "poly": poly})
                return
        self.precinct = None
        self.notes.append("no room for a cathedral close beside the main street")

    def _loop_spine(self):
        """PLAN_C C4 (Bern): the spine runs from the neck along the peninsula's axis to its tip.
        When no road crosses at the tip, the main street does not reach it: a street carries the
        spine on from the nucleus to the tip's bank (the back lanes then run beside it)."""
        lp = self.loop
        L = np.asarray(lp["centre"], dtype=float)
        u = _unit(L - np.asarray(lp["neck"], dtype=float))         # toward the tip
        tip = L + u * max(40.0, lp["r"] - self.river["W"] / 2.0 - 30.0)
        if lp.get("tip") is not None:
            # (fix round C: a lopsided bend's own tip, short of its bank)
            tp_ = np.asarray(lp["tip"], dtype=float)
            tip = tp_ + _unit(L - tp_) * (self.river["W"] / 2.0 + 30.0)
        if LineString(self.main.p).distance(Point(tip)) < 45.0:
            return
        ln = LineString([self.N, tip])
        for piece in self._clip_skel(ln):
            if piece.length > 40:
                pts = self._connect(piece, "street", maxlen=40)
                self.lines.append({"coords": pts, "type": "street", "kind": "skel"})

    def _tip_bonus(self, p):
        """A loop town's great church stands toward the tip of the peninsula (PLAN_C C4): a cost
        that falls toward the tip (0 for every other archetype)."""
        lp = getattr(self, "loop", None)
        if self.arch not in ("river_loop", "loop_city") or not lp:
            return 0.0
        L = np.asarray(lp["centre"], dtype=float)
        u = _unit(L - np.asarray(lp["neck"], dtype=float))
        p = np.asarray(p, dtype=float)
        if float(np.hypot(*(p - L))) > 0.95 * lp["r"]:
            return 0.6                   # off the peninsula
        return -0.8 * min(1.0, max(0.0, float(np.dot(p - L, u)) / max(1.0, lp["r"])))

    def _walls(self):
        """The town wall (PLAN_C C5 + AFTER ARGON revC 3, 9): an ENCLOSURE and its CURTAINS.
        wall['poly'] is the CLOSED defended core (bounded by curtain, bank, shore or scarp top) for
        everything that asks "inside?"; wall['lines'] is the stone actually built, open where the
        river, the harbour, the gorge or the cliff is the defence, each open curtain ending ON the
        dry bank or the scarp top in an end tower. The outline is shaped by its cause:
          grid     a planted town: a rectangle round the grid, gates mid-side, corner towers
          organic  the default: the core skeleton as it stood, its hull cut to a few straight
                   stretches with a tower at each change of direction
          round    a seeded minority on flat open sites with radial roads: B1's wavy circle
          crest    a spur or a hillside with a scarp: the wall follows the scarp top (no wall
                   along the cliff) and takes the gentle approach with a straight stretch
          neck     a river loop: a curtain across the neck, bank to bank
        plus 'water' where the river or the sea closes a side (form 'water' or 'X+water')."""
        rng = self._r("walls")
        rw = self._wall_reach() * (T12_WALL_HUG if self._t12() else 1.0)
        N = self.N
        ph = [rng.uniform(0, 6.283) for _ in range(3)]
        kind = "wall" if self.kind == "City" else ("wall" if rng.random() < 0.4 else "ditch")
        fr = self._r("wall_form")
        nE = len(self.entries)
        lp = getattr(self, "loop", None)
        if self.arch in ("river_loop", "loop_city") and lp:
            base = "neck"
        elif self.arch == "planted_grid" and getattr(self, "grid_box", None) is not None:
            base = "grid"
        elif self.landform == "spur":
            base = "crest"
        else:
            draw = fr.random()
            water_site = self.arch in ("bridge_town", "river_city", "port_town", "port_city")
            base = ("round" if (self.landform == "flat" and nE >= 3 and not water_site and draw < ROUND_WALL_SHARE)
                    else "organic")
        poly = None
        if base == "neck":
            poly = self._wall_neck()
        elif base == "grid":
            g = getattr(self, "grid_g", 75.0)
            poly = self.grid_box.buffer(0.45 * g, join_style=2, mitre_limit=3.0)
        elif base == "crest":
            poly = self._wall_crest(rw)
        if poly is None or poly.is_empty:
            if base in ("neck", "crest"):
                base = "organic"
            if base == "round":
                poly = self._wall_round(rw, ph)
            else:
                poly = self._wall_organic(rw, fr)
        poly = poly.intersection(self.inner_box.buffer(-25))
        flat_loop = base == "neck" and self.landform != "incised_loop"
        if self.water_main is not None:
            # the enclosure reaches the bank (2.5 m off the water): no curtain stops 9 m short
            poly = poly.difference(self.water_main.buffer(2.5))
        cform = self.castle.get("form") if self.castle else None
        wc = self._fit_cut()
        st = self._ct_stand()
        if st == "apart" and self._t13_climb(poly):
            st = self._climb = "on_wall"       # (PLAN_CT2 T13: from here on _ct_stand says on_wall - the lots, the fit)
        if st is not None:
            # (PLAN_CT CT-6, D7) a rule-2 castle meets the wall by its STAND, never the seat's form: inside it is
            # wrapped as a citadel is; on_wall the enclosure is bridged to its ring; apart the town keeps its own line
            wc, cform = None, ("citadel" if st == "inside" else st)
            poly = self._castle_bridge(poly) if st != "inside" else unary_union([poly, self._citadel_wrap()])
        elif cform == "citadel":
            # P4a (D17, R10): a citadel inside the enclosure is wrapped by it, the wall unbroken
            poly = unary_union([poly, self._citadel_wrap()])
        elif self.castle:
            if cform == "joined":
                # the enclosure reaches its joined castle (a local hull), so the curtains meet it
                # (P4a fix F9: always - the reach grows to the enclosure, so a walled joined
                # town always meets its castle with an arc)
                near = poly.intersection(self.castle["poly"].buffer(
                    max(95.0, poly.distance(self.castle["poly"]) + 40.0)))
                if not near.is_empty and (self.water_main is None or not LineString(
                        [N, self.castle["centre"]]).intersects(self.water_main)):
                    # (fix round 2, G4: never bridged over the main water to a castle across it)
                    hull = unary_union([near, self.castle["poly"].buffer(15.0, join_style=2) if wc is None
                                        else wc]).convex_hull     # (PLAN_FIT D3: its reserve and moat)
                    poly = unary_union([poly, hull])
                    if self.water_main is not None:
                        poly = poly.difference(self.water_main.buffer(2.5))
            poly = poly.difference(self._castle_cut())
        open_scarp = False
        if self.scarp_poly is not None and base != "grid":
            cut = poly.difference(self.scarp_poly.buffer(2.0))
            if not cut.is_empty:
                open_scarp = cut.area < poly.area - 1.0
                poly = cut
        parts = sorted(_polys_of(poly), key=lambda g: -g.area)
        if not parts:
            return
        keep = [g for g in parts if g.area > 0.2 * parts[0].area]
        if base in ("neck", "crest"):
            # (fix round C, N10 + F3-B1: a loop's or crest's enclosure is the one core piece)
            keep = [g for g in parts if g.distance(Point(N)) < 1.0] or parts[:1]
        poly = unary_union(keep)
        if poly.geom_type == "Polygon" and poly.interiors:
            poly = Polygon(poly.exterior)
        poly = self._wall_hold(poly, base)
        if self.scarp_poly is not None and base != "grid":
            core = self._wall_core(poly)
            if core is not None:
                poly = Polygon(core.exterior) if core.interiors else core
        if self._t12() and base in ("organic", "round", "crest"):
            poly = self._wall_on_crest(poly, kind, base)
        if cform == "citadel":
            # (the scarp cut round its terrace or the core piece may have left it out: wrap it again)
            cw = self._citadel_wrap()
            g = unary_union([poly, cw])
            if g.geom_type != "Polygon":
                # (P4a fix F8) the bridge always reaches the enclosure, and stays off the water
                reach = max(150.0, poly.distance(cw) + 60.0)
                g = unary_union([poly, unary_union([poly.intersection(cw.buffer(reach)), cw]).convex_hull])
                if self.water_main is not None:
                    g = g.difference(self.water_main.buffer(2.5))
                # (fix round 2, G4: the town's own core piece is never the one let go)
                g = max(_polys_of(g), key=lambda x: (x.distance(Point(N)) < 1.0, x.intersects(cw), x.area),
                        default=g)
            poly = Polygon(g.exterior) if g.geom_type == "Polygon" else poly
        elif cform == "on_wall":
            # (CT-6: the hold and the scarp cut may have taken the castle's side: bridged again, the core piece kept)
            g = self._castle_bridge(poly)
            g = self._wall_core(g) or g
            poly = Polygon(g.exterior) if g.geom_type == "Polygon" else poly
        lines, ends = [], []
        water_open = False
        crest_spur = base == "crest" or (self.landform == "spur" and base == "organic")
        use_crest = self.scarp_poly is not None and (
            crest_spur or (open_scarp and base in ("organic", "round") and self.landform != "hill")
        )
        # (PLAN_CT2 T12, ct02: "the city wall wouldn't use a slope up, only a slope down, but attackers can just lower
        # themselves in") a scarp RISING from the town is no defence: the curtain is built along its foot
        rise = self._scarp_rising() if (self._t12() and self.scarp_poly is not None) else None
        if rise is not None and poly.geom_type == "Polygon" and not getattr(self, "_climb", None):
            # (T13: a wall climbing to its castle keeps every rising piece built - the slope it climbs is one)
            rise, poly = self._rise_wall(rise, poly, kind)
        if use_crest:
            s_open = self._scarp_open_band(crest_spur)
            if rise is not None:
                s_open = s_open.difference(rise.buffer(CREST_OPEN_BAND + 2.0))
            did_any_scarp = False
            for g in _polys_of(poly):
                ring = LineString(g.exterior.coords)
                other_open = None
                if self.water_all is not None and not flat_loop:
                    w_open = self.water_all.buffer(3.5)
                    if ring.intersects(w_open):
                        water_open = True
                        other_open = w_open
                if self.castle and cform not in ("citadel", "apart"):     # (CT-6: an apart castle: no opening)
                    c_open = self._castle_open()
                    if ring.intersects(c_open):
                        other_open = c_open if other_open is None else unary_union([other_open, c_open])
                if ring.intersects(s_open):
                    c_lines, c_ends, did_open = self._crest_curtains(
                        ring, s_open, other_open, crest_spur, poly
                    )
                    if did_open:
                        did_any_scarp = True
                        lines.extend(c_lines)
                        ends.extend(c_ends)
                        continue
                built = ring.difference(other_open) if other_open is not None else ring
                from shapely.ops import linemerge
                ls = _lines_of(built)
                if len(ls) > 1:
                    ls = _lines_of(linemerge(ls))
                for l in ls:
                    if l.length <= 20:
                        continue
                    if not l.is_ring:
                        l = self._run_on(l, ext=8.0)
                        ends.append(l.coords[0])
                        ends.append(l.coords[-1])
                    lines.append(l)
            if did_any_scarp:
                open_scarp = True
        else:
            for g in _polys_of(poly):
                ring = LineString(g.exterior.coords)
                open_g = None
                if self.water_all is not None and not flat_loop:
                    # (fix round C: ALL water closes a side - a stream too, where the curtain stops
                    # on its bank in an end tower - not only the river and the sea)
                    w_open = self.water_all.buffer(3.5)
                    if ring.intersects(w_open):
                        water_open = True
                        open_g = w_open
                if self.scarp_poly is not None and base != "grid":
                    s_open = self.scarp_poly.buffer(6.0)
                    if rise is not None:
                        s_open = self.scarp_poly.difference(rise).buffer(6.0)
                    if ring.intersects(s_open):
                        open_g = s_open if open_g is None else unary_union([open_g, s_open])
                if self.castle and cform not in ("citadel", "apart"):     # (CT-6: an apart castle: no opening)
                    c_open = self._castle_open()
                    open_g = c_open if open_g is None else unary_union([open_g, c_open])
                built = ring.difference(open_g) if open_g is not None else ring
                from shapely.ops import linemerge
                ls = _lines_of(built)
                if len(ls) > 1:
                    merged = linemerge(ls)
                    ls = _lines_of(merged)
                for l in ls:
                    if l.length <= 20:
                        continue
                    if not l.is_ring and open_scarp and l.length <= 45.0 and l.distance(self.scarp_poly) < 8.0:
                        continue
                    if not l.is_ring:
                        l = self._run_on(l, ext=8.0)
                        ends.append(l.coords[0])
                        ends.append(l.coords[-1])
                    lines.append(l)
        if cform == "citadel" and self.scarp_poly is not None:
            # (P4a fix F8) a citadel on a cliff's brow: a curtain that stops short of the cliff by
            # the castle runs on to its edge (the cliff takes over; no gap beside the castle).
            # (fix round 3) from as far as a crest wall's open band reaches (the brow above the
            # cliff, _scarp_open_band: up to CREST_BROW_BAND + 14 m), now the citadel takes the top
            cp, sstop = self.castle["poly"], self.scarp_poly.buffer(0.5)
            reach_sc = CREST_BROW_BAND + 20.0
            from shapely.ops import nearest_points
            for i, l in enumerate(lines):
                if l.is_ring:
                    continue
                cs = list(l.coords)
                for k in (0, -1):
                    p = Point(cs[k])
                    if cp.distance(p) >= 30.0 or not (6.0 < sstop.distance(p) <= reach_sc) or (
                            self.water_all is not None and self.water_all.distance(p) < 6.0):
                        continue
                    q = nearest_points(p, sstop)[1]
                    if LineString([p, q]).intersects(cp):
                        continue
                    ends[:] = [(q.x, q.y) if np.hypot(e[0] - p.x, e[1] - p.y) < 1e-6 else e for e in ends]
                    cs = [(q.x, q.y)] + cs if k == 0 else cs + [(q.x, q.y)]
                lines[i] = LineString(cs)
        shared = None
        if wc is not None:
            arcs, junctions = self._castle_snap(lines, ends, wc.buffer(1.0))
        elif cform == "on_wall":
            arcs, junctions, shared = self._castle_join(lines, ends, poly)
        else:
            arcs, junctions = self._castle_arc(poly, lines, ends) if cform == "joined" else ([], [])
        if not lines:
            return
        if base in ("grid", "organic", "round"):
            form = "water" if (water_open and base != "grid") else base
            if base == "grid" and water_open:
                form = "grid+water"
            if open_scarp and self.landform != "hill" and form in ("organic", "round"):
                form = "crest"
            elif open_scarp and self.landform != "hill" and form == "water":
                form = "crest+water"
        elif base == "crest":
            form = "crest+water" if water_open else "crest"
        else:
            form = "neck"
        wl = unary_union(lines)
        self.wall = {"poly": poly, "lines": lines, "geom": wl, "kind": kind, "form": form,
                     "ends": [tuple(map(float, e)) for e in ends], "rw": rw}
        if arcs:
            self.wall["castle_arc"] = arcs
        if arcs or junctions:
            self.wall["junctions"] = junctions      # (a fitted walled castle: junctions, no arc)
        if shared:
            self.wall["shared"] = shared            # (PLAN_CT CT-6: the one shared arc, town wall = castle curtain)
        self.wall_cells = shapely.contains_xy(wl.buffer(self.c * 0.9), self.X.ravel(),
                                              self.Z.ravel()).reshape(self.n, self.n)
        self.wall_block = wl.buffer(4.5)
        # back lanes laid before the wall: where a curtain cuts one, the lane stops short of it
        # (as _clip_skel stops every lane laid after the wall)
        keep_lines, cut = [], []
        for L in self.lines:
            # fix round C: every skeleton street laid before the wall (back lanes, the market and
            # close loops, the loop spine, the quay street) stops at a curtain, as the lanes laid
            # after it do; only the through roads (routes, and a grid's arterial axis) pass a
            # curtain, and they get its gates
            if L.get("back") or (L.get("kind") == "skel" and L["type"] not in ("kings_road", "arterial")
                                 and LineString(L["coords"]).intersects(self.wall_block)):
                pieces = self._clip_skel(LineString(L["coords"]))
                if len(pieces) == 1 and abs(pieces[0].length - LineString(L["coords"]).length) < 0.5:
                    keep_lines.append(L)
                    continue
                cut.extend((L, p) for p in pieces if p.length >= 30)
            else:
                keep_lines.append(L)
        self.lines = keep_lines
        for L, piece in cut:
            # a piece the curtain cut loose is joined again to the nearest street on its side
            pts = self._connect(piece, "lane", maxlen=getattr(self, "core_depth", 38.0) + 20.0)
            self.lines.append(dict(L, coords=pts))

    def _castle_cut(self):
        """What the town's enclosure leaves to its castle: the grounds and 15 m round them, and for
        a JOINED castle the strip behind it to the map's edge too, so the castle always stands ON
        the enclosure's edge (a hull round it never closes over it: D16). A fitted castle (PLAN_FIT D3):
        its reserve and moat (_fit_cut), and the strip behind the ward. (PLAN_CT CT-6) a rule-2 castle: apart, its
        reserve + CT_APART_GAP_M; on the wall or inside, nothing (the bridge or the wrap holds it)."""
        st = self._ct_stand()
        if st is not None:
            return self.castle["poly"].buffer(CT_APART_GAP_M) if st == "apart" else Polygon()
        wc = self._fit_cut()
        if wc is not None:
            return wc if self.castle.get("back") is None else unary_union([wc, self.castle["back"]])
        if self.castle.get("back") is not None:
            return unary_union([self.castle["poly"], self.castle["back"]]).buffer(15)
        return self.castle["poly"].buffer(15)

    def _fit_cut(self):
        """(PLAN_FIT D3) what the town wall leaves a fitted JOINED castle: its ward + CASTLE_FIT_MARGIN_M and its
        moat - and its grounds' lots, the whole reserve (FIT-5 measured town curtains through the castle's
        outbuildings on 17 of 59 joined seats with the ward alone). None for the square or a citadel."""
        c = self.castle or {}
        if c.get("fit") is None or c.get("form") != "joined" or c.get("ward") is None:
            return None
        if getattr(self, "_wcut", None) is None:
            self._wcut = unary_union([g for g in (c["poly"], c.get("moat")) if g is not None])
        return self._wcut

    def _castle_open(self):
        """Where the town's curtain opens for its castle (F7's line; a fitted castle: its cut + 1 m; CT-6, a rule-2
        castle on the wall: its own ring + CT_WALL_OPEN_M, so the curtain stops where the enclosure leaves the ring)."""
        if self._ct_stand() == "on_wall":
            return self._castle_body().buffer(CT_WALL_OPEN_M)
        wc = self._fit_cut()
        if wc is not None:
            return wc.buffer(1.0)
        return self.castle["poly"].buffer(CASTLE_WALL_GAP if self.castle.get("form") == "joined" else 18)

    def _citadel_wrap(self):
        """What a citadel's enclosure wraps: its grounds + 27 m, a fitted one's reserve + CITADEL_FIT_WRAP_M."""
        return self.castle["poly"].buffer(CITADEL_FIT_WRAP_M if self.castle.get("fit") is not None else 27.0,
                                          join_style=2)

    def _castle_snap(self, lines, ends, zone):
        """(PLAN_FIT D3) a fitted JOINED castle: each curtain end within 6 m of `zone` (where the wall opened for it;
        an end within 6 m of water or the cliff stays the bank's) is carried onto the castle's nearest perimeter
        tower - never a gate tower; towers distinct and apart by min(20 m, half the ward's width across its way) -
        unless the leg would cross the ward's court, the gate, water, a building or a plot, or run past
        CASTLE_SNAP_MAX: then it stays an end tower and a note says so. A walled castle's own curtain closes the
        country side (no arc); an UNWALLED keep's arc is its reserved line's piece away from the gate between the
        two towers (the town's wall where the curtain will stand). `lines`/`ends` in place; (arcs, junctions)."""
        c = self.castle
        fit, K, ward = c["fit"], np.asarray(c["centre"], dtype=float), c["ward"]
        gt = {tuple(t) for t in fit.get("gate_towers") or []}
        tw = [(K + np.asarray(t[:2], dtype=float), float(t[2])) for t in fit.get("towers") or [] if tuple(t) not in gt]
        wv = np.array([q for g in _polys_of(ward) for q in g.exterior.coords])
        sep = min(20.0, 0.5 * float(np.ptp(wv @ _perp(c["toward"]))))
        from db.castle_envelope import CASTLE_FIT_MARGIN_M, CASTLE_FIT_MOAT_BANK_M
        lots = c["poly"].difference(ward.buffer(CASTLE_FIT_MARGIN_M + 0.5))     # (the grounds' own buildings)
        if c.get("moat") is not None:
            lots = lots.difference(c["moat"].buffer(CASTLE_FIT_MOAT_BANK_M + 0.5))
        bar = unary_union([g for g in (ward.buffer(-1.0), Point(c["face"]).buffer(8.0), self.water_all,
                                       lots.buffer(-0.5).buffer(0.25)) if g is not None])
        # a piece of curtain from the castle back to the castle, hugging it (where the ring wove in and out of the
        # opening), is dropped: the castle (or the unwalled keep's arc) is the defence along it
        hug = zone.buffer(25.0)
        drop = [l for l in lines if not l.is_ring and hug.contains(l)
                and all(zone.distance(Point(l.coords[k])) <= 6.0 for k in (0, -1))]
        for l in drop:
            lines.remove(l)
            ends[:] = [e for e in ends if min(Point(e).distance(Point(l.coords[k])) for k in (0, -1)) > 1e-6]
        things = ([p["poly"] for p in getattr(self, "plots", ()) if not p.get("dead")]     # (none yet for a wall
                  + [_rect(b["x"], b["z"], b["w"], b["l"], b["angle"])                  # laid before the plots)
                     for b in getattr(self, "buildings", ()) if not b.get("dead")])
        tree = shapely.STRtree(things) if things else None
        cand = []
        for i, l in enumerate(lines):
            for k in (() if l.is_ring else (0, -1)):
                p = Point(l.coords[k])
                if zone.distance(p) > 6.0 or any(g is not None and g.distance(p) < 6.0
                                                  for g in (self.water_all, self.scarp_poly)):
                    continue
                cand.append((min((float(np.hypot(*(T - p.coords[0]))) for T, _w in tw), default=1e9), i, k))
        picks = []

        def legs(p, T):
            # straight in; else round the outside of the castle's grounds (the opening's edge, either way) and in
            # at the tower (the grounds' own buildings stood between the opening and the ward on a dozen of 59 seats)
            yield [tuple(T)]
            ring = LineString(min(_polys_of(zone), key=lambda g: g.exterior.distance(Point(p))).exterior.coords)
            s0, s1, L = ring.project(Point(p)), ring.project(Point(T)), ring.length
            yield list(self._ring_arc(ring, s0, (s1 - s0) % L).coords) + [tuple(T)]
            yield list(self._ring_arc(ring, s1, (s0 - s1) % L).coords)[::-1] + [tuple(T)]
        for _d, i, k in sorted(cand):
            p = np.asarray(lines[i].coords[k], dtype=float)
            q = None
            for T, w in sorted(tw, key=lambda t: float(np.hypot(*(t[0] - p)))):
                if any(float(np.hypot(*(T - P))) < max(sep, 0.01) for P, _i in picks):
                    continue
                for path in legs(p, T):
                    leg = LineString([tuple(p)] + path)
                    if (leg.length > CASTLE_SNAP_MAX * (1 if len(path) == 1 else 2)
                            or leg.difference(Point(T).buffer(w / 2.0 + 0.5)).intersects(bar)
                            or (tree is not None and len(tree.query(leg, predicate="intersects")))):
                        continue
                    cs = path[::-1] + list(lines[i].coords) if k == 0 else list(lines[i].coords) + path
                    if LineString(cs).is_simple:
                        q = (T, cs)
                        break
                if q is not None:
                    break
            if q is None:
                self.notes.append("the town wall's end by the castle (%.0f, %.0f) found no castle tower to meet: an "
                                  "end tower" % tuple(p))
                continue
            lines[i] = LineString(q[1])
            picks.append((q[0], i))
            ends[:] = [e for e in ends if np.hypot(e[0] - p[0], e[1] - p[1]) > 1e-6]
        junctions = [tuple(map(float, T)) for T, _i in picks]
        arcs = []
        if not fit.get("walled") and len(junctions) == 2:
            A, B = (Point(j) for j in junctions)
            g = min(_polys_of(ward), key=lambda g: g.exterior.distance(A) + g.exterior.distance(B))
            ring = LineString(g.exterior.coords)
            sA, sB, L = ring.project(A), ring.project(B), ring.length
            # the reserved line's two pieces between the towers: the one away from the gate is the country side
            p1, p2 = self._ring_arc(ring, sA, (sB - sA) % L), self._ring_arc(ring, sB, (sA - sB) % L)
            gp = Point(c["face"])
            arc = [junctions[0]] + list(p1.coords) + [junctions[1]] if p1.distance(gp) > p2.distance(gp) else \
                [junctions[0]] + list(p2.coords)[::-1] + [junctions[1]]
            al = LineString(arc)
            if self.water_all is not None:
                al = al.difference(self.water_all.buffer(3.5))
            arcs = [l for l in _lines_of(al) if l.length > 8.0]
            lines.extend(arcs)
        elif not fit.get("walled") and junctions:
            self.notes.append("the town wall meets the unwalled keep's line at %d tower(s): no arc" % len(junctions))
        return arcs, junctions

    def _t12(self):
        """(PLAN_CT2 T12) the town wall's new rules (tower spacing, the crest, a denser walled town) hold here: a
        rule-2 castle town. Old worlds (rule 1, no castle marker) keep their layouts byte-identical."""
        return self.castle_st is not None and int(self.castle_st.get("fit_rule") or 0) >= 2

    def _ct_stand(self):
        """(PLAN_CT CT-6, D7) a rule-2 FITTED castle's stand off its stamped spot - inside | on_wall | apart - which
        decides how the town's wall meets it; None for rule 1, the square, or no castle. Never bridged over the main
        water: an on_wall castle across it keeps its own ring (apart)."""
        c = self.castle or {}
        st = (c.get("spot") or {}).get("stand") if c.get("fit") is not None and c.get("ward") is not None else None
        if st == "on_wall" and self.water_main is not None and LineString(
                [self.N, c["centre"]]).intersects(self.water_main):
            return "apart"
        if st == "apart" and getattr(self, "_climb", None):
            return "on_wall"        # (PLAN_CT2 T13: the town wall climbed to it, _walls)
        return st if st in ("inside", "on_wall", "apart") else None

    def _castle_body(self):
        """(CT-6) W: the castle's ring in the town's frame - its real curtain, or an unwalled keep's would-be line
        (castle_fit's ward) - with its moat."""
        c = self.castle
        return c["ward"] if c.get("moat") is None else unary_union([c["ward"], c["moat"]])

    def _castle_bridge(self, poly, pad=0.0):
        """(PLAN_CT CT-6, D7/R6) the town's enclosure H meets its rule-2 castle, for the built and the dormant line.
        on_wall: H + convex_hull(near + W), near = H within max(95, dist + 40) m of W (the local-hull bridge), and W's
        own concavities on the hull's outer edge given back to the country, so the enclosure's edge along the castle
        IS the castle's ring; inside: wrapped (its reserve + `pad`, bridged by a local hull if apart from H); apart:
        H keeps its own line, clear of the castle (its reserve + CT_APART_GAP_M, or `pad`)."""
        st, c = self._ct_stand(), self.castle
        if st == "apart":
            return poly.difference(c["poly"].buffer(max(pad, CT_APART_GAP_M), join_style=2))
        W = self._castle_body() if st == "on_wall" else c["poly"].buffer(pad, join_style=2)
        e = unary_union([poly, W])
        if st == "on_wall" or e.geom_type != "Polygon":
            near = poly.intersection(W.buffer(max(95.0, poly.distance(W) + 40.0)))
            if getattr(self, "_climb", None):
                # (PLAN_CT2 T13) the wall climbing to its castle takes the whole slope between: the hull of the town
                # and the castle (a local hull leaves a re-entrant corner at the rise's foot, overlooked - ct02)
                near = poly
            e = unary_union([poly, unary_union([near, W]).convex_hull])
        if st == "on_wall":
            if c.get("back") is not None:
                # (a town whose line ran past the castle: its country strip is left open, so its back is on the line)
                e = e.difference(c["back"].difference(W.buffer(0.5)))
            for p in _polys_of(W.convex_hull.difference(W)):
                if p.boundary.intersection(e.boundary).length > 0.5:
                    e = e.difference(p)      # (a pocket of the ring open to the country stays the country's)
        if self.water_main is not None:
            e = e.difference(self.water_main.buffer(2.5))
        return e

    def _castle_join(self, lines, ends, poly):
        """(PLAN_CT CT-6, D7 - the user's shared-wall rule) a rule-2 castle ON the wall line: the enclosure's edge along
        the castle is its own curtain line W, so the town's curtain stops at W (_castle_open). Each such end is taken
        onto the castle's nearest non-gate ring tower within CT_JOIN_TOWER_M along W - re-aimed from the curtain's last
        corner, never through the ward, its lots, its gate or a plot - else a junction tower stands on W where the
        enclosure leaves it (a moat's lip end stays at the lip: the moat closes it). The SHARED ARC is W's ring between
        the two junctions on the country side (the side on the enclosure's edge), copied vertex for vertex: a walled
        castle's curtain IS it (the castle draws it, the town's lines end on its towers); an unwalled keep's arc is the
        town's own wall on the castle's line until its curtain is built (in `lines`, towers at the would-be points).
        lines/ends in place; -> (arcs, junctions, shared)."""
        c = self.castle
        fit, K, ward = c["fit"], np.asarray(c["centre"], dtype=float), c["ward"]
        ring = LineString(max(_polys_of(ward), key=lambda g: g.area).exterior.coords)
        L = ring.length
        gt = {tuple(t) for t in fit.get("gate_towers") or []}
        tw = [(K + np.asarray(t[:2], dtype=float), float(t[2]), ix) for ix, t in enumerate(fit.get("towers") or [])
              if tuple(t) not in gt and ring.distance(Point(K + np.asarray(t[:2], dtype=float))) <= t[2] / 2.0 + 1.0]
        from db.castle_envelope import CASTLE_FIT_MARGIN_M, CASTLE_FIT_MOAT_BANK_M
        lots = c["poly"].difference(ward.buffer(CASTLE_FIT_MARGIN_M + 0.5))
        if c.get("moat") is not None:     # (T1: the reserve's moat and its bank are no lot, as in _castle_snap)
            lots = lots.difference(c["moat"].buffer(CASTLE_FIT_MOAT_BANK_M + 0.5))
        # (PLAN_CT2 T1, ct47 "moat and city wall overlap?") no leg crosses the castle's moat either
        bar = unary_union([g for g in (ward.buffer(1.0), Point(c["face"]).buffer(8.0), self.water_all,
                                       lots.buffer(-0.5), c.get("moat")) if g is not None and not g.is_empty])     # (no leg hugs W)
        things = ([p["poly"] for p in getattr(self, "plots", ()) if not p.get("dead")]
                  + [_rect(b["x"], b["z"], b["w"], b["l"], b["angle"])
                     for b in getattr(self, "buildings", ()) if not b.get("dead")])
        tree = shapely.STRtree(things) if things else None
        # (T1) the lip reaches the opening's edge (the curtain stops CT_WALL_OPEN_M off W, the moat included), so a
        # moated castle's town wall ends ON the moat's outer lip, never on a leg across it
        zone, lip = self._castle_open().buffer(1.0), (c["moat"].buffer(CT_WALL_OPEN_M + 1.5)
                                                      if c.get("moat") is not None else None)

        def to_lip(i, k, cs, p):
            # the town curtain's end carried onto the moat's outer lip (its end tower there): the moat closes it
            from shapely.ops import nearest_points
            E = nearest_points(Point(p), c["moat"])[1]
            if E.distance(Point(p)) > 0.05:
                lines[i] = LineString([(E.x, E.y)] + cs if k == 0 else cs + [(E.x, E.y)])
                ends[:] = [(E.x, E.y) if np.hypot(e[0] - p[0], e[1] - p[1]) < 1e-6 else e for e in ends]

        def clear(leg, T, w):
            g = leg.difference(Point(T).buffer(w / 2.0 + 0.5))
            return g.is_empty or not (g.intersects(bar) or (tree is not None and len(tree.query(g, predicate="intersects"))))
        # a piece of curtain from the castle back to the castle along it (where the ring wove in and out of the
        # opening over a hollow of W) is dropped: the castle's own line is the wall there
        for l in [l for l in lines if not l.is_ring and zone.buffer(25.0).contains(l)
                  and all(zone.contains(Point(l.coords[k])) for k in (0, -1))]:
            lines.remove(l)
            ends[:] = [e for e in ends if min(Point(e).distance(Point(l.coords[k])) for k in (0, -1)) > 1e-6]
        joins = []      # (ring s, junction point, tower ix; -1 a junction tower stood new, -2 a bank end)
        for i in range(len(lines)):
            for k in (() if lines[i].is_ring else (0, -1)):
                cs = [tuple(map(float, q)) for q in lines[i].coords]
                p = cs[k]
                if not zone.contains(Point(p)):
                    continue
                sP = ring.project(Point(p))
                P = ring.interpolate(sP)
                if lip is not None and lip.contains(Point(p)):
                    # (a moated castle: the town's wall ends at the moat's outer lip, the arc across it)
                    T = min(tw, key=lambda t: Point(t[0]).distance(P), default=None)
                    joins.append((ring.project(Point(T[0])), tuple(T[0]), T[2]) if T else (sP, (P.x, P.y), -1))
                    to_lip(i, k, cs, p)
                    continue
                Q = cs[1] if k == 0 else cs[-2]
                pick = None
                for T, w, ix in sorted(tw, key=lambda t: abs((ring.project(Point(t[0])) - sP + L / 2.0) % L - L / 2.0)):
                    if abs((ring.project(Point(T)) - sP + L / 2.0) % L - L / 2.0) > CT_JOIN_TOWER_M:
                        break
                    if any(float(np.hypot(*(T - np.asarray(j[1])))) < 1.0 for j in joins):
                        continue
                    for a, keep in ((Q, cs[1:] if k == 0 else cs[:-1]), (p, cs)):
                        new = [tuple(T)] + keep if k == 0 else keep + [tuple(T)]
                        if clear(LineString([a, tuple(T)]), T, w) and LineString(new).is_simple:
                            pick = (new, tuple(T), ix)
                            break
                    if pick is not None:
                        break
                if pick is None and c.get("moat") is not None and LineString([p, (P.x, P.y)]).intersects(c["moat"]):
                    # (T1) the junction tower's leg would cross the moat: the wall ends at its outer lip instead
                    joins.append((sP, (P.x, P.y), -1))
                    to_lip(i, k, cs, p)
                    continue
                if pick is None:
                    pick = ([(P.x, P.y)] + cs if k == 0 else cs + [(P.x, P.y)], (P.x, P.y), -1)
                lines[i] = LineString(pick[0])
                joins.append((ring.project(Point(pick[1])), tuple(map(float, pick[1])), pick[2]))
                ends[:] = [e for e in ends if np.hypot(e[0] - p[0], e[1] - p[1]) > 1e-6]
        for old, T, ix in self._lot_detour(lines, lots, unary_union(
                [g for g in (ward.buffer(2.5), Point(c["face"]).buffer(8.0), self.water_all, c.get("moat"))     # (T1)
                 if g is not None]),
                tree, tw, [j[1] for j in joins], None if fit.get("walled") else ring):
            joins[:] = [(ring.project(Point(T)), T, ix) if np.hypot(j[1][0] - old[0], j[1][1] - old[1]) < 1e-6 else j
                        for j in joins]
        junctions = [j[1] for j in joins]
        on_edge = poly.boundary.buffer(CT_WALL_OPEN_M + 0.5)
        if len(joins) == 1:
            # (the enclosure runs on from the castle into water or over the cliff: the arc from its one junction along
            # the ring to the bank nearest the castle, the way that keeps clear of its gate - a bank end, tower_ix -2)
            from shapely.ops import nearest_points
            bank = unary_union([g for g in (self.water_all, self.scarp_poly) if g is not None])
            if not bank.is_empty and bank.distance(ward) < 20.0:
                E, sJ = nearest_points(ring, bank)[0], joins[0][0]
                sE, gp = ring.project(E), Point(c["face"]).buffer(10.0)
                fw, bw = self._ring_arc(ring, sJ, (sE - sJ) % L), self._ring_arc(ring, sE, (sJ - sE) % L)
                if (fw.intersects(gp), fw.length) <= (bw.intersects(gp), bw.length):
                    joins.append((sE, (E.x, E.y), -2))
                else:
                    joins.insert(0, (sE, (E.x, E.y), -2))
        if len(joins) != 2:
            if joins:
                self.notes.append("the town wall meets its castle at %d point(s): no shared arc" % len(joins))
            return [], junctions, None
        (sA, JA, iA), (sB, JB, iB) = joins
        p1, p2 = self._ring_arc(ring, sA, (sB - sA) % L), self._ring_arc(ring, sB, (sA - sB) % L)
        if iA != -2 and iB != -2 and p2.intersection(on_edge).length > p1.intersection(on_edge).length:
            (sA, JA, iA), (sB, JB, iB), p1 = (sB, JB, iB), (sA, JA, iA), p2
        arc = [tuple(map(float, q)) for q in p1.coords]
        r2 = lambda v: round(float(v), 2)  # noqa: E731
        t = math.radians(-float(fit.get("turn_deg") or 0.0))
        ct, st_ = math.cos(t), math.sin(t)
        towers = [[r2(T[0]), r2(T[1]), r2(w), ix] for T, w, ix in tw if p1.distance(Point(T)) <= w / 2.0 + 1.0]
        towers += [[r2(J[0]), r2(J[1]), 0.0, -1] for J, ix in ((JA, iA), (JB, iB)) if ix == -1]
        rf = LineString([(K[0] + q[0], K[1] + q[1]) for q in max(fit["ward"], key=lambda p: Polygon(p[0]).area)[0]])
        shared = {"v": 1, "arc": [[r2(x), r2(z)] for x, z in arc],
                  # (the same run in castle_fit's own frame - relative to the placement point, unturned - and where it
                  # starts and ends along that ward's ring from its first vertex, so CT-8a/8b build and price it once)
                  "local": [[r2(ct * (x - K[0]) - st_ * (z - K[1])), r2(st_ * (x - K[0]) + ct * (z - K[1]))]
                            for x, z in arc],
                  "from_m": r2(rf.project(Point(arc[0]))), "to_m": r2(rf.project(Point(arc[-1]))),
                  "ring_m": r2(rf.length), "len_m": r2(p1.length),
                  "share": round(p1.length / L, 3) if L > 0 else 0.0,
                  "junctions": [[r2(JA[0]), r2(JA[1])], [r2(JB[0]), r2(JB[1])]], "tower_ix": [iA, iB],
                  "towers": towers, "built_by": "castle" if fit.get("walled") else "town"}
        arcs = []
        if not fit.get("walled"):
            arcs = [LineString([JA] + arc + [JB])]      # (the town's wall on the would-be line until it is built)
            lines.extend(arcs)
        return arcs, junctions, shared

    def _lot_detour(self, lines, lots, bar, tree, tw, junctions, ring=None):
        """(CT-6 follow-up, the user: "a wall through a building is wrong", and as little extra wall as can be) a town
        curtain by a rule-2 castle on the wall that would cross one of its grounds' lots (outside the ward) bends round
        the lot's hull with ONE corner instead: the run a..b over the lot (a, b its last vertices clear of the lot's
        footing gap) becomes a -> C -> b, C a corner of the lot's hull + CT_LOT_GAP_M; where the run ends on the
        castle (a junction) it may instead meet another ring tower `tw` beyond the lot (a -> [C] -> T) - the shortest
        way wins, every leg off the lots (1 m), the ward (2.5 m), the gate, water and the plots. lines in place;
        -> [(old junction, new tower point, tower ix)] for the junctions moved. `ring` (an unwalled keep: the arc is town wall
        too): a moved junction also costs its run along the ring."""
        pieces = [g for g in _polys_of(lots.buffer(-0.5)) if g.area > 1.0]
        if not pieces:
            return []
        hit_g, obst = unary_union(pieces), lots.buffer(1.0)
        comps = _polys_of(unary_union([g.buffer(CT_LOT_GAP_M) for g in pieces]))
        isj = lambda q: any(np.hypot(q[0] - j[0], q[1] - j[1]) < 1e-6 for j in junctions)  # noqa: E731
        moved = []

        def ok(run):
            ex = unary_union([Point(run[0]).buffer(8.0), Point(run[-1]).buffer(8.0)])
            return all(not (s.intersects(obst) or s.difference(ex).intersection(bar).length > 0.5 or (
                tree is not None and len(tree.query(s, predicate="intersects"))))
                for s in (LineString(run[k:k + 2]) for k in range(len(run) - 1)))
        for i, l in enumerate(lines):
            if l.is_ring or not l.intersects(hit_g):
                continue
            cs = [tuple(map(float, q)) for q in l.coords]
            for _ in range(4):
                segs = [LineString(cs[k:k + 2]) for k in range(len(cs) - 1)]
                cm = next((cm for cm in comps for s in segs if s.intersects(hit_g.intersection(cm))), None)
                if cm is None:
                    break
                ks = [k for k, s in enumerate(segs) if s.intersects(hit_g.intersection(cm))]
                H = unary_union([g for g in pieces if g.intersects(cm)]).convex_hull.buffer(
                    CT_LOT_GAP_M, join_style=2, mitre_limit=2.0)
                Cs = [tuple(map(float, C)) for C in list(H.exterior.coords)[:-1]]
                runs = []
                for near in (0.0, 8.0):     # (the run's ends clear of the lot; or reaching a junction this near)
                    i0, i1 = ks[0], ks[-1] + 1
                    while i0 > 0 and (cm.contains(Point(cs[i0])) or (isj(cs[0]) and Point(cs[i0]).distance(Point(cs[0])) < near)):
                        i0 -= 1
                    while i1 < len(cs) - 1 and (cm.contains(Point(cs[i1])) or (isj(cs[-1]) and Point(cs[i1]).distance(Point(cs[-1])) < near)):
                        i1 += 1
                    runs += [(i0, i1, [cs[i0], C, cs[i1]], None) for C in Cs]
                    for e, far in ((i1, cs[i0]), (i0, cs[i1])):
                        if e in (0, len(cs) - 1) and isj(cs[e]):
                            for T, w, ix in tw:
                                T = tuple(map(float, T))
                                if np.hypot(T[0] - cs[e][0], T[1] - cs[e][1]) < 40.0 and not isj(T):
                                    for C in [None] + Cs:
                                        r = [far] + ([C] if C else []) + [T]
                                        runs.append((i0, i1, r if e == i1 else r[::-1], (cs[e], T, ix)))
                best = None
                for i0, i1, run, mv in runs:
                    new = cs[:i0] + run + cs[i1 + 1:]
                    d = LineString(new).length + (0.0 if mv is None or ring is None else (lambda u: min(u, ring.length - u))(
                        abs(ring.project(Point(mv[0])) - ring.project(Point(mv[1])))))
                    if (best is None or d < best[0]) and ok(run) and LineString(new).is_simple:
                        best = (d, new, mv)
                if best is None:
                    self.notes.append("a town curtain crosses its castle's lot: no one-corner way round it")
                    break
                cs = best[1]
                if best[2]:
                    moved.append(best[2])
                    junctions = [best[2][1] if np.hypot(j[0] - best[2][0][0], j[1] - best[2][0][1]) < 1e-6 else j
                                 for j in junctions]
            lines[i] = LineString(cs)
        return moved

    def _castle_arc(self, poly, lines, ends):
        """P4a (D17, R10): where the town wall opens for its JOINED castle, the second circuit:
        the arc round the castle's country side, CASTLE_WALL_GAP off its grounds, from joint to
        joint (each end snapped onto the curtain end beside it: a junction tower stands there),
        stopping only on a bank. While the keep is unwalled it is the town's wall (no hole);
        built castle walls take it over as their outer curtain. Appended to `lines`; returns
        (arcs, junctions). P4a fix F7: the arc is the CASTLE_WALL_GAP line round the grounds
        where it runs outside the enclosure, and the curtain opens at that same line, so each
        arc end lies on a curtain end (matched one to one; a gap is closed to the nearest
        curtain end): a junction tower there, never an end tower, never a loop past the gate."""
        cp = self.castle["poly"]
        cb = cp.buffer(CASTLE_WALL_GAP)
        if not any(LineString(g.exterior.coords).intersects(cb) for g in _polys_of(poly)):
            return [], []      # the wall never reached the castle: it stays closed on its own
        from shapely.ops import linemerge
        arc = LineString(cb.exterior.coords).difference(poly)
        if self.water_all is not None:
            arc = arc.difference(self.water_all.buffer(3.5))
        ls = _lines_of(arc)
        if len(ls) > 1:
            ls = _lines_of(linemerge(ls))
        # (fix round 2, G2) pieces the ring left a metre apart (where it grazes the enclosure)
        # are one arc: joined end to end, so no two of its pieces take the same joint
        ls = [list(l.coords) for l in ls]
        k_ = 0
        while k_ < len(ls):
            hit = next(((j, a_, b_) for j in range(k_ + 1, len(ls)) for a_ in (ls[k_], ls[k_][::-1])
                        for b_ in (ls[j], ls[j][::-1])
                        if math.hypot(a_[-1][0] - b_[0][0], a_[-1][1] - b_[0][1]) < 3.0), None)
            if hit is None:
                k_ += 1
                continue
            ls[k_] = hit[1] + hit[2]
            del ls[hit[0]]
        ls = [LineString(c_) for c_ in ls]
        pts = [tuple(map(float, e)) for e in ends]
        free = set(range(len(pts)))
        curt = unary_union(lines) if lines else None
        out, junctions, bank_ends = [], [], []
        from shapely.ops import nearest_points
        # (fix round 2, G2) a joint is short (60 m at most), never crosses the castle's grounds
        # or its gate, and stands apart from the other joint (20 m): an end that cannot join
        # ends on a natural cliff or bank, or the arc is shortened until it can
        bar = unary_union([cp.buffer(1.0), Point(self.castle["gate"]).buffer(10.0)])

        def joint_ok(p, q):
            dq = float(np.hypot(q[0] - p[0], q[1] - p[1]))
            return (dq < 60.0 and all(float(np.hypot(q[0] - j[0], q[1] - j[1])) > 20.0 for j in junctions)
                    and (dq < 0.01 or not LineString([p, q]).intersects(bar)))
        for l in sorted((x for x in ls if x.length > 8.0), key=lambda x: -x.length):
            cs = [tuple(map(float, p)) for p in l.coords]
            for k in (0, -1):
                p = cs[k]
                if self.water_all is not None and self.water_all.distance(Point(p)) < 6.0:
                    bank_ends.append(cs[k])          # it stops on the bank: an end tower
                    continue
                if self.scarp_poly is not None and self.scarp_poly.distance(Point(p)) < 6.0:
                    bank_ends.append(cs[k])          # ... or on the natural cliff's edge
                    continue
                i = next((j for j in sorted(free, key=lambda j: (float(np.hypot(pts[j][0] - p[0],
                                                                                 pts[j][1] - p[1])), j))
                          if joint_ok(p, pts[j])), None)
                q = pts[i] if i is not None else None
                if i is not None:
                    free.discard(i)
                elif curt is not None:
                    lk = LineString(cs if k == -1 else cs[::-1])     # (its end last)
                    for tr in np.arange(0.0, 0.5 * lk.length, 4.0):
                        pk = lk.interpolate(lk.length - tr)
                        g = nearest_points(pk, curt)[1]
                        if joint_ok((pk.x, pk.y), (float(g.x), float(g.y))):
                            q = (float(g.x), float(g.y))
                            cut = [tuple(map(float, x)) for x in substring(lk, 0.0, lk.length - tr).coords]
                            cs = cut if k == -1 else cut[::-1]
                            break
                if q is None:
                    bank_ends.append(cs[k])
                    continue
                if float(np.hypot(q[0] - cs[k][0], q[1] - cs[k][1])) > 0.01:
                    cs = [q] + cs if k == 0 else cs + [q]
                junctions.append(q)
            l = LineString(cs)
            lines.append(l)
            out.append(l)
        # the curtain ends met by the arc are junctions now, not open ends
        ends[:] = [pts[j] for j in sorted(free)] + bank_ends
        return out, junctions

    def _scarp_open_band(self, crest_spur):
        """The open band along the scarp for a crest or scarp-cut wall (F3-B1): CREST_OPEN_BAND
        off the scarp, plus on a spur crest the contiguous steep unbuildable brow directly upslope
        of `self.scarp` (within CREST_BROW_BAND Euclidean metres) so a softened shoulder or notch
        between two lobes of the same cliff never leaves disconnected wall fragments."""
        s_open = self.scarp_poly.buffer(CREST_OPEN_BAND)
        if not crest_spur:
            return s_open
        if self.unbuild.any() and self.scarp.any():
            d_sc = ndimage.distance_transform_edt(~self.scarp) * self.c
            ub_near = self.unbuild & (d_sc <= CREST_BROW_BAND)
            if ub_near.any():
                touch = d_sc <= self.c * 1.6
                lab_b, kb = ndimage.label(ub_near, structure=np.ones((3, 3)))
                if kb:
                    hit = np.unique(lab_b[touch & (lab_b > 0)])
                    if len(hit):
                        brow = self._mask_poly(np.isin(lab_b, hit))
                        if brow is not None:
                            s_open = unary_union([s_open, brow.buffer(14.0)]).intersection(
                                self.scarp_poly.buffer(CREST_BROW_BAND + 14.0))
        return s_open

    @staticmethod
    def _ring_arc(ring, s0, slen):
        L = ring.length
        if slen >= L - 1e-6:
            return LineString(ring.coords)
        s1 = s0 + slen
        if s1 <= L + 1e-6:
            return substring(ring, max(0.0, s0), min(L, s1))
        p1 = substring(ring, max(0.0, s0), L)
        p2 = substring(ring, 0.0, min(L, s1 - L))
        c1, c2 = list(p1.coords), list(p2.coords)
        if not c1:
            return p2
        if not c2:
            return p1
        if math.hypot(c1[-1][0] - c2[0][0], c1[-1][1] - c2[0][1]) < 1e-4:
            return LineString(c1 + c2[1:])
        return LineString(c1 + c2)

    def _crest_curtains(self, ring, s_open, other_open, crest_spur, enc):
        """Classify a closed enclosure boundary into CLIFF (inside `s_open`) vs NOT, merge stretches
        shorter than CREST_MIN_CURTAIN into their neighbours' class, and emit the NOT-cliff stretches
        as continuous curtains running onto the scarp top at each end (F3-B1)."""
        from shapely.ops import linemerge
        rc = np.asarray(ring.coords, dtype=float)
        seg = np.diff(rc, axis=0)
        slen = np.hypot(seg[:, 0], seg[:, 1])
        cum = np.concatenate([[0.0], np.cumsum(slen)])
        L = float(cum[-1])
        if L < 1e-3:
            return [], [], False
        m = max(32, int(math.ceil(L / 2.0)))
        step = L / m
        smid = (np.arange(m) + 0.5) * step
        idx = np.clip(np.searchsorted(cum, smid, side="right") - 1, 0, len(slen) - 1)
        frac = (smid - cum[idx]) / np.maximum(slen[idx], 1e-12)
        pts = rc[idx] + seg[idx] * frac[:, None]
        is_cliff = shapely.contains_xy(s_open, pts[:, 0], pts[:, 1])
        if not is_cliff.any():
            return [], [], False
        # Any primary route crossing the boundary off the rock scarp (and outside water/castle)
        # is a road approach that must carry a curtain and a gate, never an unguarded brow gap.
        gate_s = []
        for Lrec in self.lines:
            if Lrec.get("kind") != "route" and Lrec.get("type") not in ("kings_road", "arterial"):
                continue
            x = ring.intersection(LineString(Lrec["coords"]))
            for g in getattr(x, "geoms", [x]):
                if g.is_empty:
                    continue
                pt = g if g.geom_type == "Point" else g.representative_point()
                if other_open is not None and other_open.contains(pt):
                    continue
                if self.scarp_poly.distance(pt) <= 8.0:
                    continue
                sg = float(ring.project(pt))
                gate_s.append(sg)
                ds = np.abs(smid - sg)
                is_cliff[np.minimum(ds, L - ds) <= 16.0] = False
        if not is_cliff.any():
            return [], [], False
        if is_cliff.all():
            if self.kind != "City":
                return [], [], True
            d_sc = shapely.distance(self.scarp_poly, shapely.points(pts[:, 0], pts[:, 1]))
            win = max(1, min(m - 1, int(math.ceil(max(60.0, 0.25 * L) / step))))
            ext_d = np.concatenate([d_sc, d_sc[:win]])
            csum = np.concatenate([[0.0], np.cumsum(ext_d)])
            best_k = int(np.argmax(csum[win:m + win] - csum[:m]))
            len_not = win * step
            runs = [{"cliff": False, "s": best_k * step, "len": len_not},
                    {"cliff": True, "s": ((best_k + win) % m) * step, "len": L - len_not}]
        else:
            trans = np.nonzero(is_cliff != np.roll(is_cliff, 1))[0]
            k0 = int(trans[0])
            arr = np.roll(is_cliff, -k0)
            changes = np.concatenate([[0], np.nonzero(arr[1:] != arr[:-1])[0] + 1, [m]])
            runs = []
            for a_i, b_i in zip(changes[:-1], changes[1:]):
                s0 = ((k0 + int(a_i)) % m) * step
                runs.append({"cliff": bool(arr[a_i]), "s": s0, "len": float(b_i - a_i) * step})

        def _has_gate(r):
            return any(((sg - r["s"]) % L) <= r["len"] + 1e-6 for sg in gate_s)

        for _ in range(len(runs) * 2 + 4):
            if len(runs) < 2:
                break
            if len(runs) == 2:
                if any(r["cliff"] and r["len"] < CREST_MIN_CURTAIN for r in runs):
                    return [], [], False
                r_not = runs[0] if not runs[0]["cliff"] else runs[1]
                r_cl = runs[1] if not runs[0]["cliff"] else runs[0]
                if (self.kind == "City" or _has_gate(r_not)) and r_not["len"] < CREST_MIN_CURTAIN:
                    if L > CREST_MIN_CURTAIN + 20.0:
                        grow = CREST_MIN_CURTAIN + 4.0 - r_not["len"]
                        r_not["s"] = (r_not["s"] - 0.5 * grow) % L
                        r_not["len"] += grow
                        r_cl["s"] = (r_not["s"] + r_not["len"]) % L
                        r_cl["len"] = L - r_not["len"]
                break
            short = [(r["len"], i) for i, r in enumerate(runs)
                     if r["len"] < CREST_MIN_CURTAIN and (r["cliff"] or not _has_gate(r))]
            if short:
                _, idx_s = min(short)
                rot = (idx_s - 1) % len(runs)
                runs = runs[rot:] + runs[:rot]
                merged = {"cliff": runs[0]["cliff"], "s": runs[0]["s"],
                          "len": runs[0]["len"] + runs[1]["len"] + runs[2]["len"]}
                runs = [merged] + runs[3:]
                continue
            short_g = [i for i, r in enumerate(runs) if not r["cliff"] and r["len"] < CREST_MIN_CURTAIN]
            if not short_g:
                break
            ig = short_g[0]
            ip, inx = (ig - 1) % len(runs), (ig + 1) % len(runs)
            avail = runs[ip]["len"] + runs[inx]["len"] - 8.0
            grow = CREST_MIN_CURTAIN + 4.0 - runs[ig]["len"]
            if avail <= grow:
                break
            gp = grow * (runs[ip]["len"] / max(1e-6, runs[ip]["len"] + runs[inx]["len"]))
            gn = grow - gp
            runs[ip]["len"] -= gp
            runs[ig]["s"] = (runs[ig]["s"] - gp) % L
            runs[ig]["len"] += grow
            runs[inx]["s"] = (runs[ig]["s"] + runs[ig]["len"]) % L
            runs[inx]["len"] -= gn
        if not any(r["cliff"] for r in runs):
            return [], [], False
        ext_sc = (CREST_BROW_BAND + 16.0) if crest_spur else (CREST_OPEN_BAND + 8.0)
        lines, ends = [], []
        for r in runs:
            if r["cliff"]:
                continue
            arc = self._ring_arc(ring, r["s"], r["len"])
            cand_ls = _lines_of(arc)
            if other_open is not None and arc.intersects(other_open):
                ls_ = _lines_of(arc.difference(other_open))
                if len(ls_) > 1:
                    ls_ = _lines_of(linemerge(ls_))
                cand_ls = ls_
            for l in cand_ls:
                if not l.is_ring:
                    l = self._run_on(l, ext=ext_sc, to_scarp=True, enc=enc)
                if l.length < CREST_MIN_CURTAIN:
                    continue
                if not l.is_ring:
                    ends.append(l.coords[0])
                    ends.append(l.coords[-1])
                lines.append(l)
        if not lines and self.kind == "City":
            return [], [], False
        return lines, ends, True

    def _wall_hold(self, poly, base):
        """Fix round C (item E): the enclosure takes in the market place and the cathedral close
        whatever its form (the grid, crest and neck forms never did): where one lies outside, the
        enclosure is widened by a local hull of it and the near part of the enclosure, cut again
        by the water, the castle and the cliff, and the piece holding it kept."""
        extras = [g["poly"] for g in ([self.market] if self.market else [])
                  + ([self.precinct] if getattr(self, "precinct", None) else [])]
        for ex in extras:
            if poly.buffer(1.0).contains(ex):
                continue
            reach = max(90.0, poly.distance(ex) + 45.0) if self.scarp_poly is not None else 90.0
            near = poly.intersection(ex.buffer(reach))
            hull = unary_union([ex.buffer(12.0, join_style=2), near]).convex_hull
            poly = unary_union([poly, hull])
            if self.water_main is not None:
                poly = poly.difference(self.water_main.buffer(2.5))
            if self.castle and self.castle.get("form") != "citadel":
                poly = poly.difference(self._castle_cut())
            if self.scarp_poly is not None and base != "grid":
                poly = poly.difference(self.scarp_poly.buffer(2.0))
            parts = _polys_of(poly)
            if not parts:
                break
            c = ex.representative_point()
            hold = [g for g in parts if g.distance(c) < 1.0]
            big = max(parts, key=lambda g: g.area)
            poly = unary_union(hold + ([big] if not any(big.equals(h) for h in hold) else []))
            if not poly.buffer(1.0).contains(ex):
                # (the castle's or the bank's margin cut into it: the place itself stays inside)
                poly = unary_union([poly, ex.buffer(3.0, join_style=2)])
        out = []
        for g in _polys_of(poly):
            out.append(Polygon(g.exterior) if g.interiors else g)
        return unary_union(out) if out else poly

    def _wall_overlook(self, pts, nrm, walk):
        """(PLAN_CT2 T12) per point: how far (m, 0 none) the ground within T12_OVERLOOK_BAND_M outward along `nrm`
        stands above the point's ground + `walk` - T12_OVERLOOK_SLACK_M (the land, h_land)."""
        ks = np.arange(2.5, T12_OVERLOOK_BAND_M + 0.01, 2.5)
        q = pts[:, None, :] + nrm[:, None, :] * ks[None, :, None]
        c = self.c
        hq = ndimage.map_coordinates(self.h_land, [q[..., 1].ravel() / c, q[..., 0].ravel() / c], order=1,
                                     mode="nearest").reshape(q.shape[:2])
        h0 = ndimage.map_coordinates(self.h_land, [pts[:, 1] / c, pts[:, 0] / c], order=1, mode="nearest")
        return np.maximum(0.0, hq.max(axis=1) - (h0 + walk - T12_OVERLOOK_SLACK_M))

    def _scarp_rising(self):
        """(PLAN_CT2 T12) the scarp's pieces that RISE away from the town - their ground on average over 2 m above the
        nucleus' (a hill's foot: a castle's hill beside the town) - no defence for its wall; None when there are none."""
        c = self.c
        hN = float(ndimage.map_coordinates(self.h_land, [[self.N[1] / c], [self.N[0] / c]], order=1, mode="nearest")[0])
        up = []
        for g in _polys_of(self.scarp_poly):
            q = np.asarray(shapely.segmentize(LineString(g.exterior.coords), 5.0).coords)
            hh = ndimage.map_coordinates(self.h_land, [q[:, 1] / c, q[:, 0] / c], order=1, mode="nearest")
            if float(hh.mean()) > hN + 2.0:
                up.append(g)
        return unary_union(up) if up else None

    def _t13_climb(self, poly):
        """(PLAN_CT2 T13; the user on ct02: "the city wall wouldn't use a slope up, only a slope down, but attackers can
        just lower themselves in") a rule-2 town's APART castle whose ward stands within T13_CLIMB_REACH_M of the
        town wall's enclosure `poly` and on ground T13_CLIMB_RISE_M or more above the line's ground nearest it (its
        hill beside the town): the wall's ends climb the slope to its curtain - the castle joins the circuit, as at
        Conwy - so no curtain stands at the foot of its rise. Never across the main water (_ct_stand's rule)."""
        c = self.castle or {}
        if not (self._t12() and c.get("fit") is not None and c.get("ward") is not None and poly is not None
                and not poly.is_empty and (c.get("spot") or {}).get("stand") == "apart"):
            return False
        if self.water_main is not None and LineString([self.N, c["centre"]]).intersects(self.water_main):
            return False
        W = c["ward"]
        d = float(poly.distance(W))
        if d > T13_CLIMB_REACH_M:
            return False
        from shapely.ops import nearest_points
        q = nearest_points(poly.boundary, W)[0]
        cc = self.c
        inw = shapely.contains_xy(W, self.X, self.Z)
        if not inw.any():
            return False
        hw = float(self.h_land[inw].mean())
        hq = float(ndimage.map_coordinates(self.h_land, [[q.y / cc], [q.x / cc]], order=1, mode="nearest")[0])
        if hw < hq + T13_CLIMB_RISE_M:
            return False
        self.notes.append("the town wall climbs to its castle (its ward %.1f m above the line, %.0f m off): the castle "
                          "joins the circuit" % (hw - hq, d))
        return True

    def _ring_overlook(self, poly, near, walk):
        """(PLAN_CT2 T13) the worst overlook (_wall_overlook, m) of `poly`'s ring where it runs within `near`; 0 none."""
        P = np.asarray(shapely.segmentize(LineString(poly.exterior.coords), 5.0).coords)[:-1]
        T = np.roll(P, -1, axis=0) - np.roll(P, 1, axis=0)
        T /= np.maximum(np.hypot(T[:, 0], T[:, 1]), 1e-9)[:, None]
        nrm = np.c_[T[:, 1], -T[:, 0]] if poly.exterior.is_ccw else np.c_[-T[:, 1], T[:, 0]]   # outward
        m = shapely.contains_xy(near, P[:, 0], P[:, 1])
        return float(self._wall_overlook(P[m], nrm[m], walk).max()) if m.any() else 0.0

    def _rise_wall(self, rise, poly, kind):
        """(PLAN_CT2 T13; the user on ct02: "the city wall wouldn't use a slope up, only a slope down") never a curtain
        at the foot of a rise that overlooks it (T12's rule, kept where its walk clears the ground beyond): along each
        rising piece of the scarp the wall stands at its CREST - the piece taken into the enclosure - where the crest is
        not overlooked, else the scarp is left open as before T12. -> (rise kept, poly)."""
        walk = T12_WALK_M.get(kind, 3.0)
        keep = []
        for g in _polys_of(rise):
            if self._ring_overlook(poly, g.buffer(8.0), walk) <= 0.0:
                keep.append(g)                     # (the foot is high enough: T12's curtain along it)
                continue
            top = unary_union([poly, g.buffer(2.5)])
            if (top.geom_type == "Polygon" and not top.interiors and top.distance(Point(self.N)) < 1.0
                    and self._ring_overlook(top, g.buffer(4.0), walk) <= 0.0):
                poly = top
                keep.append(g)
                self.notes.append("the town wall drawn up the rise to its crest (not at its foot)")
            else:
                self.notes.append("the rise above the town left open: its foot and its crest are both overlooked")
        return (unary_union(keep) if keep else None), poly

    def _wall_on_crest(self, poly, kind, base):
        """(PLAN_CT2 T12, the user on ct02: "the city wall wouldn't use a slope up, only a slope down") the wall's line
        moved toward the CREST: each stretch where the ground within T12_OVERLOOK_BAND_M outside stands above its
        walk - 1 m slides out (up to T12_CREST_OUT_M, taking the rise in) or in (up to T12_CREST_IN_M) to where the
        ground falls away outside, within the town's room (the map's inner box, off the water, the cliff and the
        castle, where the line stays as it was). Neighbouring points move with it so the line stays a few straight
        stretches; kept only when the worst overlook falls. Deterministic (no draw)."""
        if poly.geom_type != "Polygon" or poly.is_empty:
            return poly
        walk = T12_WALK_M.get(kind, 3.0)
        ring = shapely.segmentize(LineString(poly.exterior.coords), 8.0)
        P = np.asarray(ring.coords)[:-1]
        if len(P) < 6:
            return poly
        T = np.roll(P, -1, axis=0) - np.roll(P, 1, axis=0)
        T /= np.maximum(np.hypot(T[:, 0], T[:, 1]), 1e-9)[:, None]
        nrm = np.c_[T[:, 1], -T[:, 0]] if poly.exterior.is_ccw else np.c_[-T[:, 1], T[:, 0]]   # outward
        room = self.inner_box.buffer(-25.0)
        bar = [g for g in (self.water_all.buffer(6.0) if self.water_all is not None else None,
                           self.scarp_poly.buffer(4.0) if self.scarp_poly is not None else None,
                           self.castle["poly"].buffer(10.0) if self.castle else None) if g is not None]
        bar = unary_union(bar) if bar else None
        frz = bar.buffer(20.0) if bar is not None else None
        frozen = np.zeros(len(P), dtype=bool) if frz is None else shapely.contains_xy(frz, P[:, 0], P[:, 1])
        ov0 = self._wall_overlook(P, nrm, walk)
        ov0[frozen] = 0.0         # (by the water, the cliff and the castle the line stays: they are the defence there)
        if float(ov0.max()) <= 0.0:
            return poly
        offs = np.r_[0.0, np.arange(4.0, T12_CREST_OUT_M + 0.01, 4.0), -np.arange(4.0, T12_CREST_IN_M + 0.01, 4.0)]
        best = np.zeros(len(P))
        for v in np.nonzero((ov0 > 0.0) & ~frozen)[0]:
            Q = P[v][None, :] + nrm[v][None, :] * offs[:, None]
            ok = shapely.contains_xy(room, Q[:, 0], Q[:, 1])
            if bar is not None:
                ok &= ~shapely.contains_xy(bar, Q[:, 0], Q[:, 1])
            ok[0] = True
            ov = self._wall_overlook(Q, np.repeat(nrm[v][None, :], len(Q), axis=0), walk)
            # (only a move that CLEARS it: a part-way move only bends the line - a notch, a bulge - for no gain)
            clear = [k for k in range(1, len(Q)) if ok[k] and ov[k] <= 0.0]
            if clear:
                best[v] = offs[min(clear, key=lambda k: (abs(float(offs[k])), k))]
        # (the stretch moves together: the largest move within two points either side, then averaged)
        n = len(P)
        idx = (np.arange(n)[:, None] + np.arange(-2, 3)[None, :]) % n
        win = best[idx]
        dil = win[np.arange(n), np.argmax(np.abs(win), axis=1)]
        sm = dil[idx].mean(axis=1)
        sm[frozen] = 0.0
        new = Polygon(P + nrm * sm[:, None]).buffer(0)
        if new.is_empty:
            return poly
        new = max(_polys_of(new), key=lambda g: (g.distance(Point(self.N)) < 1.0, g.area))
        new = Polygon(new.exterior).simplify(3.0)
        new = self._wall_hold(new, base)
        if new.geom_type != "Polygon" or new.distance(Point(self.N)) >= 1.0:
            return poly
        ring1 = shapely.segmentize(LineString(new.exterior.coords), 8.0)
        P1 = np.asarray(ring1.coords)[:-1]
        T1 = np.roll(P1, -1, axis=0) - np.roll(P1, 1, axis=0)
        T1 /= np.maximum(np.hypot(T1[:, 0], T1[:, 1]), 1e-9)[:, None]
        n1 = np.c_[T1[:, 1], -T1[:, 0]] if new.exterior.is_ccw else np.c_[-T1[:, 1], T1[:, 0]]
        ov1 = self._wall_overlook(P1, n1, walk)
        if frz is not None:
            ov1[shapely.contains_xy(frz, P1[:, 0], P1[:, 1])] = 0.0
        m0, m1, s0, s1 = float(ov0.max()), float(ov1.max()), float(ov0.sum()), float(ov1.sum())
        if not (m1 < m0 - 0.1 and s1 <= s0) and not (s1 < 0.75 * s0 and m1 <= m0 + 0.25):
            return poly           # (no better: the line as it was - the most of it that is overlooked, or the worst)
        self.notes.append("the town wall drawn to the crest: overlooked %.1f m -> %.1f m" % (ov0.max(), ov1.max()))
        return new

    def _wall_core(self, poly):
        """The one enclosure ring walls_out writes (fix round C): the piece holding the market
        place, else the nucleus, else the largest."""
        ps = _polys_of(poly)
        if not ps:
            return None
        for p in ([Point(self.market["centre"])] if self.market else []) + [Point(self.N)]:
            for g in ps:
                if g.distance(p) < 1.0:
                    return g
        return max(ps, key=lambda g: g.area)

    def _run_on(self, l, ext=8.0, to_scarp=False, enc=None):
        """An open curtain runs on past where the enclosure left it, up to `ext` m along its own
        line, to the bank's edge (never into the water: 2.5 m off it) or onto the scarp's edge,
        so its end tower stands where the defence takes over and no road can skirt the end."""
        cs = [np.asarray(p, dtype=float) for p in l.coords]
        stop = []
        scarp_stop = self.scarp_poly.buffer(0.5) if self.scarp_poly is not None else None
        # fix round C (item E): it stops at ALL water (a stream too) and at the cliff's edge, so
        # no curtain or end tower stands in a brook or out over the scarp
        if self.water_all is not None:
            stop.append(self.water_all.buffer(2.5))
        if scarp_stop is not None:
            stop.append(scarp_stop)
        wc = self._fit_cut()
        if self.castle:
            # (P4a fix F7: a joined castle's curtain stops where its arc meets it, no spur past;
            # PLAN_FIT D3: a fitted one's at its reserve, where its leg to a tower starts)
            stop.append(wc if wc is not None else self.castle["poly"].buffer(
                CASTLE_WALL_GAP if self.castle.get("form") == "joined" else 15))
        stop_g = unary_union(stop) if stop else None
        enc_in = enc.buffer(-4.0) if (to_scarp and enc is not None) else None
        out = list(cs)
        for end in (0, -1):
            a = cs[end]
            pa = Point(a)
            b = cs[1] if end == 0 else cs[-2]
            ext_e = ext
            scarp_end = False
            if to_scarp and scarp_stop is not None:
                d_sc = scarp_stop.distance(pa)
                d_wt = self.water_all.distance(pa) if self.water_all is not None else 1e9
                d_ca = (wc.distance(pa) if wc is not None else max(0.0, self.castle["poly"].distance(pa) - (
                    CASTLE_WALL_GAP if self.castle.get("form") == "joined" else 15.0))
                    if self.castle else 1e9)
                if d_sc <= ext and d_sc + 2.0 < min(d_wt, d_ca):
                    scarp_end = True
                    if l.length > 6.0 and np.hypot(*(a - b)) < 2.0:
                        s_in = min(5.0, 0.25 * l.length)
                        b = np.asarray(l.interpolate(s_in if end == 0 else (l.length - s_in)).coords[0])
                    ext_e = min(ext, max(12.0, d_sc * 1.8))
                else:
                    ext_e = 8.0
            d = _unit(a - b)
            seg = LineString([a, a + d * ext_e])
            inward = enc_in is not None and not enc_in.is_empty and seg.intersection(enc_in).length > 1.0
            if scarp_end and (not seg.intersects(scarp_stop) or inward):
                from shapely.ops import nearest_points
                q_sc = nearest_points(pa, scarp_stop)[1]
                dq = _unit(np.array([q_sc.x, q_sc.y]) - a)
                seg = LineString([a, a + dq * (pa.distance(q_sc) + 1.0)])
            if stop_g is not None and seg.intersects(stop_g):
                rest = seg.difference(stop_g)
                pieces = [g for g in _lines_of(rest) if g.distance(pa) < 0.05]
                if not pieces:
                    continue
                seg = pieces[0]
            q = np.asarray(seg.coords[-1] if np.hypot(*(np.asarray(seg.coords[0]) - a)) < 0.05 else seg.coords[0])
            if np.hypot(*(q - a)) < 0.3:
                continue
            cand_out = [q] + out if end == 0 else out + [q]
            if not LineString(cand_out).is_simple:
                continue
            out = cand_out
        return LineString(out)

    def _wall_round(self, rw, ph):
        """B1's form, kept for a seeded minority: a wavy circle hugging the core."""
        N = self.N
        pts = []
        for k in range(72):
            a = 2 * math.pi * k / 72
            r = rw * (1 + 0.07 * math.sin(2 * a + ph[0]) + 0.05 * math.sin(3 * a + ph[1])
                      + 0.03 * math.sin(5 * a + ph[2]))
            pts.append(N + np.array([math.cos(a), math.sin(a)]) * r)
        disc = Polygon(pts)
        # the wall closes round the town as it stood: its streets and their plots, not a disc
        # of empty field (a city keeps a round core for its inner streets as well)
        core = [LineString(L["coords"]).intersection(disc.buffer(rw * 0.25)) for L in self.lines]
        core = [g for g in core if not g.is_empty]
        hug = unary_union([g.buffer(52.0, quad_segs=4) for g in core]) if core else disc
        hug = hug.buffer(30.0, quad_segs=4).buffer(-30.0, quad_segs=4)
        if self.kind == "City":
            hug = unary_union([hug, Point(N).buffer(rw * 0.78)])
        poly = hug.intersection(disc.buffer(rw * (0.12 if self.kind != "City" else 0.04)))
        if poly.is_empty:
            poly = disc
        poly = poly.simplify(4.0)
        return self._wall_take_landmarks(poly)

    def _wall_take_landmarks(self, poly):
        for extra in ([self.market["poly"]] if self.market else []) + (
                [self.precinct["poly"]] if getattr(self, "precinct", None) else []):
            if poly.contains(extra.buffer(20)):
                continue
            # (fix round C, item I: a LOCAL hull of the landmark and the near part of the town -
            # the hull of the whole closed an empty quarter into the walls)
            near = poly.intersection(extra.buffer(90.0))
            poly = unary_union([poly, unary_union([extra.buffer(28.0), near]).convex_hull])
        return poly

    def _wall_organic(self, rw, fr):
        """The core skeleton as it stood (the main street within the core reach, the market, the
        close, the back lanes), buffered by plot depth, its hull cut to 6-12 mostly straight
        stretches. The main street inside the core is unioned in first, so the wall never crosses
        it twice. The reach is an ellipse along the main street (towns grow along their street)."""
        N = self.N
        ml, s, p, t = self._frame_at_N()
        e = fr.uniform(1.15, 1.7)
        nmax = int(fr.choice((6, 7, 8, 9, 10, 11, 12)))
        a, b = rw * math.sqrt(e), rw / math.sqrt(e)
        ang = math.atan2(t[1], t[0])
        ca, sa = math.cos(ang), math.sin(ang)
        # fix round C (the user, N4: "a lot of symmetrical cities ... most cities in the old days
        # had no planner"): the town grew lopsided - its reach is shifted off the nucleus along the
        # street and to one side (away from the water where there is water, else by seed), so the
        # old heart sits off-centre in the walls and one quarter is fuller than the others
        lop = self._r("wall_lop")
        nrm = _perp(t)
        side = lop.choice((1.0, -1.0))
        if self.water_all is not None:
            dw_p = self.water_all.distance(Point(N + nrm * 60.0))
            dw_m = self.water_all.distance(Point(N - nrm * 60.0))
            if abs(dw_p - dw_m) > 10.0:
                side = 1.0 if dw_p > dw_m else -1.0
        shift = t * a * lop.uniform(-0.35, 0.35) + nrm * side * b * lop.uniform(0.2, 0.45)
        # (the user, 11-14: "I don't mind the OCCASIONAL symmetrical city": on flat ground a seeded
        # few keep the regular, centred outline - with the round form, about one walled flat place
        # in eight to ten)
        regular = self.landform == "flat" and self._r("wall_regular").random() < REGULAR_WALL_SHARE
        self._wall_regular = regular
        if regular:
            shift = shift * 0.0
        Ne = N + shift
        ell = Polygon([(Ne[0] + a * math.cos(q) * ca - b * math.sin(q) * sa,
                        Ne[1] + a * math.cos(q) * sa + b * math.sin(q) * ca)
                       for q in np.linspace(0, 2 * math.pi, 48, endpoint=False)])
        depth = getattr(self, "core_depth", 38.0)
        reach = ell.buffer(rw * 0.25)
        core = [LineString(L["coords"]).intersection(reach) for L in self.lines]
        core = [g for g in core if not g.is_empty]
        if self.landform != "flat" and core:
            # on hill ground the town as it stood is the streets on buildable ground: a lane laid
            # across a riser gets no houses, and a wall round it closed in an empty hillside
            pts = []
            for g in core:
                for l in _lines_of(g):
                    for s in np.arange(0.0, l.length + 0.01, 6.0):
                        p = l.interpolate(float(s))
                        i = min(max(int(round(p.y / self.c)), 0), self.n - 1)
                        j = min(max(int(round(p.x / self.c)), 0), self.n - 1)
                        if self.grade_land[i, j] <= HOUSE_MAX_GRADE and not self.scarp[i, j]:
                            pts.append((p.x, p.y))
            if len(pts) >= 3:
                # (the outline is a hull in the end: the hull of the points, not a union of a
                # thousand discs, which cost half a second in a city)
                # (fix round C: a concave hull - the convex one closed in the empty hillside between
                # the arms of a town strung along its benches)
                try:
                    ch_ = shapely.concave_hull(shapely.MultiPoint(pts), ratio=0.35)
                except shapely.errors.GEOSException:
                    ch_ = None      # (GEOS's triangulation can fail on degenerate points: the convex)
                ch_ = ch_ if ch_ is not None else shapely.MultiPoint(pts).convex_hull
                core = [ch_ if ch_.geom_type == "Polygon" else shapely.MultiPoint(pts).convex_hull]
        hug = unary_union([g.buffer(depth + 12.0, quad_segs=4) for g in core]) if core else ell
        mcore = LineString(ml.p).intersection(ell.buffer(rw * 0.1))
        if not mcore.is_empty:
            hug = unary_union([hug, mcore.buffer(18.0)])
        if self.kind == "City":
            hug = unary_union([hug, affinity.scale(ell, 0.55, 0.55, origin=(N[0], N[1]))])
        poly = hug.intersection(ell.buffer(rw * (0.12 if self.kind != "City" else 0.04)))
        if poly.is_empty:
            poly = ell
        # (N4: and a bulge where a suburb along one road out was taken in when the wall was built)
        outs = []
        for L in self.lines:
            if L.get("kind") != "route":
                continue
            seg = LineString(L["coords"]).intersection(ell.buffer(rw * 0.45)).difference(ell)
            for g in _lines_of(seg):
                if g.length > 30.0:
                    outs.append(g)
        if outs and lop.random() < 0.7 and not regular:
            outs.sort(key=lambda g: (round(g.length, 1), round(g.centroid.x, 1), round(g.centroid.y, 1)))
            pick = outs[int(lop.random() * len(outs)) % len(outs)]
            lobe = pick.buffer(depth + 10.0, quad_segs=4)
            if self.water_all is not None:
                lobe = lobe.difference(self.water_all.buffer(6.0))
            if self.scarp_poly is not None:
                lobe = lobe.difference(self.scarp_poly.buffer(4.0))
            poly = unary_union([poly, lobe]).buffer(8.0, join_style=2).buffer(-8.0, join_style=2)
        poly = self._wall_take_landmarks(poly)
        return self._straighten(poly, nmax)

    @staticmethod
    def _straighten(poly, nmax):
        """A hull cut to at most nmax straight stretches that still holds it: Douglas-Peucker on
        the hull at a growing tolerance, then pushed out by that tolerance with mitred corners."""
        # fix round C (item I / N4): the outline of the town as it stood, NOT its convex hull - a
        # hull closed empty fields into the walls between the built arms (Mid Field's empty
        # quarter); re-entrant corners are right (a wall turns where the town did)
        hull = poly.buffer(12.0, join_style=2).buffer(-12.0, join_style=2)
        if hull.geom_type != "Polygon":
            hull = poly.convex_hull
        if hull.geom_type != "Polygon":
            return poly
        hull = Polygon(hull.exterior)
        tol = 3.0
        simp = hull
        for _ in range(16):
            simp = hull.simplify(tol, preserve_topology=True)
            if len(simp.exterior.coords) - 1 <= nmax:
                break
            tol *= 1.3
        # (fix round C, item I: held by the town itself, not pushed out by the whole tolerance -
        # at 30-50 m that ring of empty field was most of an "empty interior")
        out = unary_union([simp, hull.buffer(3.0, join_style=2)]).simplify(4.0)
        out = out.buffer(2.0, join_style=2, mitre_limit=4.0)
        return out if out.geom_type == "Polygon" else hull

    def _wall_crest(self, rw):
        """A spur's crest: the plateau round the nucleus down to a few metres below it, never on
        the scarp, cut straight across the ridge at the gentle approach."""
        sp = getattr(self, "spur", None)
        if sp is None:
            return None
        c, n = self.c, self.n
        i = min(max(int(round(self.N[1] / c)), 0), n - 1)
        j = min(max(int(round(self.N[0] / c)), 0), n - 1)
        # a lightly smoothed height: the macro one (38 m) blurs the cliff's edge 50 m inward and
        # the wall would close short of the scarp top it should stand on
        hs = ndimage.gaussian_filter(self.h_land, sigma=max(1.0, 8.0 / c), mode="nearest")
        top = float(hs[i, j])
        m = (hs >= top - 10.0) & ~self.scarp & ~self.wet
        # (fix round C, item C: the enclosure takes in the crest, not the steep ground below it)
        m2 = m & ~self.unbuild
        if m2[i, j]:
            m = ndimage.binary_closing(m2, iterations=2) & m
        lab, _k = ndimage.label(m)
        if lab[i, j] == 0:
            return None
        reg = self._mask_poly(lab == lab[i, j])
        if reg is None:
            return None
        ax = np.asarray(sp["axis"], dtype=float)
        pn = _perp(ax)
        K = np.asarray(sp["centre"], dtype=float)
        a0 = float(np.dot(self.N - K, ax))
        cut_a = max(sp["lc"], a0 + 0.6 * rw)
        big = 3.0 * self.size
        half = Polygon([K - ax * big - pn * big, K + ax * cut_a - pn * big,
                        K + ax * cut_a + pn * big, K - ax * big + pn * big])
        N = self.N
        ang = math.atan2(ax[1], ax[0])
        ca, sa = math.cos(ang), math.sin(ang)
        A, B = 1.5 * rw, 1.05 * rw
        ell = Polygon([(N[0] + A * math.cos(q) * ca - B * math.sin(q) * sa,
                        N[1] + A * math.cos(q) * sa + B * math.sin(q) * ca)
                       for q in np.linspace(0, 2 * math.pi, 48, endpoint=False)])
        poly = reg.intersection(half).intersection(ell)
        poly = poly.buffer(8.0, join_style=2).buffer(-8.0, join_style=2).simplify(6.0)
        parts = [g for g in _polys_of(poly) if g.contains(Point(N))] or sorted(_polys_of(poly), key=lambda g: -g.area)[:1]
        if not parts:
            return None
        poly = parts[0]
        if poly.area < 0.25 * math.pi * rw * rw:
            return None           # no crest worth the name: an organic wall instead
        return poly

    def _wall_neck(self):
        """A river loop: the peninsula, closed across the neck by a straight curtain bank to bank
        (the river is the rest of the wall)."""
        lp = self.loop
        L = np.asarray(lp["centre"], dtype=float)
        neck = np.asarray(lp["neck"], dtype=float)
        u = _unit(neck - L)
        pn = _perp(u)
        big = 3.0 * self.size
        cut = neck - u * 6.0
        half = Polygon([cut - pn * big, cut - pn * big - u * big, cut + pn * big - u * big, cut + pn * big])
        reg = Point(L).buffer(lp["r"] * 1.7).intersection(half)
        if self.water_main is not None:
            reg = reg.difference(self.water_main.buffer(2.5))
        parts = [g for g in _polys_of(reg) if g.contains(Point(self.N))]
        if not parts:
            parts = sorted(_polys_of(reg), key=lambda g: g.distance(Point(L)))[:1]
        return parts[0] if parts else None

    def _clip_skel(self, ln, keep_inside_wall=None):
        g = ln
        obst = list(self.blocks)
        if self.water_all is not None:
            obst.append(self.water_all.buffer(5.0))
        if self.wall is not None:
            obst.append(self.wall["geom"].buffer(7.0))
        if self.scarp_poly is not None:
            # fix round C: no lane, ring, loop or quay street is laid across a cliff (only the
            # routed roads may climb one, at a heavy cost, where an entry leaves no other way)
            obst.append(self.scarp_poly.buffer(1.0))
        if obst:
            g = g.difference(unary_union(obst))
        g = g.intersection(self.inner_box)
        out = _lines_of(g)
        if keep_inside_wall is not None and self.wall is not None:
            out = [l for l in out if self.wall["poly"].contains(l.interpolate(0.5, normalized=True)) == keep_inside_wall]
        return out

    def _clip_lane(self, ln, keep_inside_wall=None):
        """_clip_skel, then each piece trimmed to buildable ground (fix round C, item C)."""
        out = []
        for p in self._clip_skel(ln, keep_inside_wall):
            q = self._buildable_piece(p)
            if q is not None and not q.is_empty:
                out.extend(_lines_of(q))
        return out

    def _buildable_piece(self, piece):
        """Fix round C (item C): a lane piece trimmed of its ends on unbuildable ground, or None
        when less than UNBUILD_LANE_SHARE of it could ever be fronted by a house (a lane on a
        riser is a lane with no houses). Flat sites have no unbuildable band to speak of."""
        if not self.unbuild.any() or piece.length < 12.0:
            return piece
        ss = np.arange(0.0, piece.length + 0.01, 6.0)
        pts = np.array([piece.interpolate(float(s)).coords[0] for s in ss])
        c, n = self.c, self.n
        ii = np.clip(np.rint(pts[:, 1] / c).astype(int), 0, n - 1)
        jj = np.clip(np.rint(pts[:, 0] / c).astype(int), 0, n - 1)
        ok = ~self.unbuild[ii, jj]
        if ok.mean() < UNBUILD_LANE_SHARE:
            return None
        k0 = int(np.argmax(ok))
        k1 = len(ok) - 1 - int(np.argmax(ok[::-1]))
        if k0 == 0 and k1 == len(ok) - 1:
            return piece
        s0, s1 = float(ss[k0]), min(piece.length, float(ss[k1]))
        if s1 - s0 < 12.0:
            return None
        return substring(piece, s0, s1)

    def _connect(self, piece, typ, maxlen=60.0):
        """Join a lane's two ends to the nearest other road (straight connectors)."""
        pts = np.array(piece.coords)
        others = [LineString(L["coords"]) for L in self.lines]
        if not others:
            return pts
        net = unary_union(others)
        res = [pts]
        for end_i in (0, -1):
            e = pts[end_i]
            q = net.interpolate(net.project(Point(e))) if net.geom_type != "MultiLineString" else None
            if q is None:
                best = None
                for o in _lines_of(net):
                    qq = o.interpolate(o.project(Point(e)))
                    d = qq.distance(Point(e))
                    if best is None or d < best[0]:
                        best = (d, qq)
                q = best[1]
            qv = np.array(q.coords[0])
            d = float(np.hypot(*(qv - e)))
            if 0.05 < d <= maxlen:
                conn = LineString([e, qv])
                ok = True
                if self.water_all is not None and conn.intersects(self.water_all):
                    ok = False
                if self.wall is not None and conn.intersects(self.wall["geom"]):
                    ok = False
                if self.scarp_poly is not None and conn.intersects(self.scarp_poly):
                    ok = False
                for b in self.blocks:
                    if conn.intersects(b.buffer(-1.0)):
                        ok = False
                if ok:
                    if end_i == 0:
                        res = [np.array([qv])] + res
                    else:
                        res = res + [np.array([qv])]
        return np.vstack(res)

    def _back_lanes(self, tiers=(1,), contour_tiers=(1, 2)):
        rng = self._r("backlanes")
        ml = self.main
        mline = LineString(ml.p)
        sN = float(mline.project(Point(self.N)))
        city = self.kind == "City"
        reach = rng.uniform(170, 230) if not city else 260.0
        depth = rng.uniform(36, 44) if not city else rng.uniform(32, 38)
        self.core_depth = depth
        hw = ROAD_HW["kings_road"] if self.kings_through else ROAD_HW["arterial"]
        s0, s1 = max(0.0, sN - reach), min(ml.L, sN + reach)
        if s1 - s0 < 60:
            return
        if self._contour_site():
            # PLAN_C C2 / AFTER ARGON revC 6: on sloping ground the back lanes run with the hill
            self._contour_lanes(mline, s0, s1, hw, depth, contour_tiers)
            return
        seg = substring(mline, s0, s1)
        for sg, tier in [(sg_, t_) for t_ in tiers for sg_ in (1.0, -1.0)]:
            off = seg.offset_curve(sg * tier * (hw + depth + ROAD_HW["lane"]), join_style=1)
            for piece in self._clip_lane(off):
                if piece.length < 55:
                    continue
                pts = self._connect(piece, "lane", maxlen=tier * (depth + hw) + 12)
                self.lines.append({"coords": pts, "type": "lane", "kind": "skel", "back": True})
                # a cross lane through the plots every ~110 m of a long back lane
                L = _Line(pts)
                if L.L > 230:
                    for sm in np.arange(110.0, L.L - 80, 120.0):
                        a = L.pt(sm)
                        q = np.array(mline.interpolate(mline.project(Point(a))).coords[0])
                        cl = LineString([a, q])
                        if cl.length < depth + hw + 10 and self._free_line(cl):
                            self.lines.append({"coords": np.array([a, q]), "type": "lane", "kind": "skel", "back": True})

    def _t14_cross_lanes(self):
        """(PLAN_CT2 T14, the user on ct04: "a lot of empty space inside the walls") inside a rule-2 town's wall the
        blocks are closed: a cross lane from each back lane to the street it backs about every T14_CROSS_EVERY m,
        none within T14_CROSS_MIN m of another way joining the two, so the long yards behind the frontages come in
        blocks with lanes round them, and each block's ends are frontage too. Straight, on free ground, clear of the
        wall's line, the water, the scarp and every block (the market, the castle); deterministic (no draw)."""
        enc = self.wall["poly"].buffer(-(T14_POMERIUM_M + 2.0))
        if enc.is_empty:
            return
        depth = float(getattr(self, "core_depth", 40.0))
        maxlen = depth + ROAD_HW["arterial"] + 15.0
        made = []
        for lane in [L for L in self.lines if L.get("back") and L.get("type") == "lane"]:
            ln = LineString(lane["coords"])
            if ln.length < 2 * T14_CROSS_MIN or not enc.intersects(ln):
                continue
            others = [LineString(L["coords"]) for L in self.lines if L is not lane and len(L["coords"]) >= 2]
            last = None
            for s in np.arange(T14_CROSS_MIN, ln.length - T14_CROSS_MIN + 0.01, 5.0):
                if last is not None and s - last < T14_CROSS_EVERY:
                    continue
                a = np.array(ln.interpolate(float(s)).coords[0])
                if not shapely.contains_xy(enc, a[0], a[1]):
                    continue
                pa = Point(a)
                ds = [o.distance(pa) for o in others]
                k = int(np.argmin(ds))
                q = np.array(others[k].interpolate(others[k].project(pa)).coords[0])
                d = float(np.hypot(*(q - a)))
                if d < 8.0 or d > maxlen:
                    continue
                if min(float(np.hypot(*(q - np.asarray(ln.coords[e])))) for e in (0, -1)) < T14_CROSS_MIN:
                    continue          # (the lane's own end joins the street this near: seat 41, 12 m - its houses
                                      # were dealt anew and 10 went out through the gates)
                t = np.array(ln.interpolate(float(s) + 2.0).coords[0]) - np.array(ln.interpolate(float(s) - 2.0).coords[0])
                if abs(float(np.dot(_unit(t), (q - a) / d))) > 0.5:
                    continue          # (not across the block: the lane's end turning onto its street)
                cl = LineString([a, q])
                mid = LineString([a + (q - a) * 0.08, q - (q - a) * 0.08])
                rest = [o for j, o in enumerate(others) if j != k] + made
                if any(o.distance(ln) < 1.0 and o.distance(pa) < T14_CROSS_MIN for o in rest) \
                        or any(o.intersects(mid) for o in rest):
                    continue          # (another way joins the lane near, or crosses this one)
                if not enc.contains(cl) or not self._free_line(cl):
                    continue
                self.lines.append({"coords": np.array([a, q]), "type": "lane", "kind": "skel", "back": True})
                made.append(cl)
                last = float(s)
        if made:
            self.notes.append("%d cross lane(s) close the blocks inside the wall" % len(made))

    def _t14_outer_lanes(self):
        """(PLAN_CT2 T14, the orchestrator on T13's climbed walls: "the hillside between town and castle is EMPTY
        inside the wall") the walled ground the streets do not reach - the slope T13's wall climbs to its castle, a
        wide wall's far side - gets lanes in tiers: each the line a block's depth beyond the streets and lanes
        already laid (on a slope that runs with the hill, round the town's foot), trimmed to buildable ground inside
        the wall and off the castle's glacis (T14_GLACIS_M clear below its grounds), joined to its tier below by
        links laid where the climb is least (_cross_links: the stepped lanes up the hill). The spare plots, now
        counted inside the wall, front them. Deterministic (no draw)."""
        enc = self.wall["poly"].buffer(-(T14_POMERIUM_M + 2.0))
        if self.castle:
            cg = self.castle.get("keepout", self.castle.get("poly"))
            if cg is not None:
                enc = enc.difference(cg.buffer(T14_GLACIS_M))
        if enc.is_empty:
            return
        depth = float(getattr(self, "core_depth", 40.0))
        off1 = ROAD_HW["lane"] * 2.0 + depth
        ex = unary_union([LineString(L["coords"]) for L in self.lines if len(L["coords"]) >= 2]).intersection(enc)
        if ex.is_empty:
            return
        zone = enc.difference(ex.buffer(off1 * 0.8))
        if zone.area < T14_OUTER_MIN_M2:
            return
        ref, n_made = ex, 0
        for tier in range(1, T14_OUTER_TIERS + 1):
            ring = ex.buffer(tier * off1, join_style=1).boundary.simplify(2.0).intersection(zone)
            made = []
            for g in _lines_of(ring):
                for piece in self._clip_lane(g):
                    if piece.length < 45.0:
                        continue
                    pts = self._connect(piece, "lane", maxlen=off1 + 12.0)
                    self.lines.append({"coords": pts, "type": "lane", "kind": "skel", "back": True})
                    made.append(LineString(pts))
            if not made:
                break
            for lane in made:
                self._cross_links(lane, ref, off1 * 1.7)
            ref, n_made = unary_union(made), n_made + len(made)
        if n_made:
            self.notes.append("%d lane(s) laid on the walled ground the streets did not reach" % n_made)

    def _macro_grad(self, p):
        c, n = self.c, self.n
        i = min(max(int(round(p[1] / c)), 0), n - 1)
        j = min(max(int(round(p[0] / c)), 0), n - 1)
        return np.array([self.gm_x[i, j], self.gm_z[i, j]])

    def _contour_site(self):
        """Back lanes follow the contour where the macro grade at the nucleus is over
        CONTOUR_GRADE on hill ground; on flat ground B1's offsets stay (they are right there)."""
        if self.landform == "flat":
            return False
        return float(np.hypot(*self._macro_grad(self.N))) >= CONTOUR_GRADE

    def _contour_lanes(self, mline, s0, s1, hw, depth, tiers=(1, 2)):
        """Back lanes traced from the SMOOTHED macro height (never raw iso-lines: they fragment
        and loop): each marches in 8 m steps along a blend of the main street's tangent and the
        contour's, up to two tiers on each side, stopping at a scarp, the water, the map's edge or
        where it would close on the street it backs; joined back by cross lanes placed where the
        climb between the two is least."""
        ml = self.main
        sN = float(mline.project(Point(self.N)))
        pN, tN = ml.pt(sN), ml.tan(sN, 25.0)
        nN = _perp(tN)
        off1 = hw + depth + ROAD_HW["lane"]
        tiers = tuple(tiers)
        for sg in (1.0, -1.0):
            refs = [mline]
            for tier in tiers:
                p0 = pN + nN * sg * (tier * off1)
                if not self._lane_pt_ok(p0, refs, off1):
                    break
                fw = self._march(p0, 1.0, mline, s0, s1, refs, off1)
                bw = self._march(p0, -1.0, mline, s0, s1, refs, off1)
                pts = np.vstack([bw[::-1].reshape(-1, 2), p0[None, :], fw.reshape(-1, 2)])
                if len(pts) < 3:
                    break
                pts = _chaikin(pts, 1)
                made = []
                for piece in self._clip_lane(LineString(pts)):
                    if piece.length < 55:
                        continue
                    pp = self._connect(piece, "lane", maxlen=depth + hw + 12)
                    self.lines.append({"coords": pp, "type": "lane", "kind": "skel", "back": True})
                    made.append(LineString(pp))
                if not made:
                    break
                for lane in made:
                    self._cross_links(lane, refs[-1], off1 * 1.7)
                refs.append(unary_union(made))

    def _lane_pt_ok(self, p, refs, off1):
        c, n = self.c, self.n
        if not (25.0 < p[0] < self.size - 25.0 and 25.0 < p[1] < self.size - 25.0):
            return False
        i, j = int(round(p[1] / c)), int(round(p[0] / c))
        if self.scarp[min(i, n - 1), min(j, n - 1)]:
            return False
        if self.unbuild[min(i, n - 1), min(j, n - 1)]:
            return False           # (fix round C: a lane is not laid where no house can front it)
        if self.water_all is not None and self.water_all.distance(Point(p)) < 8.0:
            return False
        for r in refs:
            if r.distance(Point(p)) < 0.6 * off1:
                return False
        return True

    def _march(self, p, dirn, mline, s0, s1, refs, off1):
        ml = self.main
        step = 8.0
        out = []
        p = np.asarray(p, dtype=float).copy()
        for _k in range(int((s1 - s0) / step * 1.3) + 2):
            sm = float(mline.project(Point(p)))
            if (dirn > 0 and sm >= s1) or (dirn < 0 and sm <= s0):
                break
            tm = ml.tan(sm, 20.0) * dirn
            g = self._macro_grad(p)
            gn = float(np.hypot(*g))
            t = tm
            if gn > 0.01:
                tc = np.array([-g[1], g[0]]) / gn
                if float(np.dot(tc, tm)) < 0:
                    tc = -tc
                # the contour's share grows as the street turns across the hill: beside a street
                # that climbs, the back lane keeps its level (0.35 along a level street, 0.75 across)
                wc = 0.35 + 0.4 * (1.0 - float(np.dot(tc, tm)))
                t = _unit((1.0 - wc) * tm + wc * tc)
            q = p + t * step
            if not self._lane_pt_ok(q, refs, off1):
                break
            out.append(q)
            p = q
        return np.array(out) if out else np.zeros((0, 2))

    def _cross_links(self, lane, ref, maxlen):
        """Short links from a contour lane back to the street below/above it, one in each ~120 m
        of lane, each where the climb is least."""
        L = lane.length
        if L < 40:
            return
        for w0 in np.arange(0.0, L, 120.0):
            best = None
            for s in np.arange(max(15.0, w0), min(L - 15.0, w0 + 120.0), 12.0):
                a = np.array(lane.interpolate(s).coords[0])
                q = np.array(ref.interpolate(ref.project(Point(a))).coords[0]) if ref.geom_type == "LineString" else None
                if q is None:
                    best_q = None
                    for o in _lines_of(ref):
                        qq = np.array(o.interpolate(o.project(Point(a))).coords[0])
                        if best_q is None or np.hypot(*(qq - a)) < np.hypot(*(best_q - a)):
                            best_q = qq
                    q = best_q
                if q is None:
                    continue
                d = float(np.hypot(*(q - a)))
                if d < 6.0 or d > maxlen:
                    continue
                m = max(2, int(d / 4.0))
                xs = np.linspace(a[0], q[0], m + 1)
                zs = np.linspace(a[1], q[1], m + 1)
                hh = ndimage.map_coordinates(self.h, [zs / self.c, xs / self.c], order=1, mode="nearest")
                gmax = float(np.max(np.abs(np.diff(hh)))) / (d / m)
                if best is None or gmax < best[0]:
                    best = (gmax, a, q)
            if best is None:
                continue
            ln = LineString([best[1], best[2]])
            if self._free_line(ln) and not (self.scarp_poly is not None and ln.intersects(self.scarp_poly)):
                self.lines.append({"coords": np.array([best[1], best[2]]), "type": "lane", "kind": "skel", "back": True})

    def _free_line(self, ln):
        if self.water_all is not None and ln.intersects(self.water_all.buffer(3)):
            return False
        if self.scarp_poly is not None and ln.intersects(self.scarp_poly):
            return False
        if self.wall is not None and ln.intersects(self.wall["geom"]):
            return False
        for b in self.blocks:
            if ln.intersects(b):
                return False
        return True

    def _planted(self, prim):
        """A planted (chartered) town: a grid laid on the axis between its two main roads, the
        through road running down the grid's central street, the market a block on it. False
        when the grid will not fit the ground."""
        rng = self._r("grid")
        t = _unit(prim[1]["pt"] - prim[0]["pt"])
        nrm = _perp(t)
        g = rng.uniform(70, 84)
        need = sum(1 for b in self.roster if ROLE.get(b["sub"]) is None)
        # fix round C (item I, the user on Tonwood: "very empty"): the grid is sized to the plots
        # the place has (its houses, its spare plots, its landmarks), not drawn three times
        # larger - the smallest grid whose street frontage (both sides, ~10 m a lot, about half of
        # it usable past corners and landmarks) holds them
        n_lm = len(self.roster) - need
        want = need * (1.0 + SPARE_FRAC[self.kind]) + 2.0 * n_lm
        nx, nz = 3, 2
        for nx_, nz_ in ((1, 1), (2, 1), (2, 2), (3, 2)):
            street = (2 * nz_ + 1) * 2 * nx_ * g + (2 * nx_ + 1) * 2 * nz_ * g
            if street * 2.0 / 10.0 * 0.5 >= want:
                nx, nz = nx_, nz_
                break
        N = self.N
        typ = "kings_road" if all(e["cls"] == "kings" for e in prim) else "arterial"
        central = LineString([N - t * (nx * g), N + t * (nx * g)])
        box_ = Polygon([N - t * nx * g - nrm * nz * g, N + t * nx * g - nrm * nz * g,
                        N + t * nx * g + nrm * nz * g, N - t * nx * g + nrm * nz * g])
        if not self.inner_box.buffer(-40).contains(box_):
            return False
        if self.water_all is not None and box_.intersects(self.water_all.buffer(10)):
            return False
        if self.scarp_poly is not None and box_.intersects(self.scarp_poly):
            return False          # (fix round C: a grid street never runs over a cliff)
        if any(box_.intersects(b) for b in self.blocks):
            return False
        segs = []
        for k in range(-nz, nz + 1):
            if k != 0:
                segs.append(LineString([N + nrm * (k * g) - t * (nx * g), N + nrm * (k * g) + t * (nx * g)]))
        for k in range(-nx, nx + 1):
            segs.append(LineString([N + t * (k * g) - nrm * (nz * g), N + t * (k * g) + nrm * (nz * g)]))
        self.lines.append({"coords": np.array(central.coords), "type": typ, "kind": "skel"})
        for sg in segs:
            self.lines.append({"coords": np.array(sg.coords), "type": "street", "kind": "skel"})
        ends = [np.array(central.coords[0]), np.array(central.coords[-1])]
        self._root_exact = {self.cell_of(p): p for p in ends}
        blk = self._block_grid(self._gate_open(self.blocks) + [box_.buffer(-g * 0.25)])
        self.make_costs(block=blk)
        targets = [(self.cell_of(e["pt"]), e["pt"], self.road_type_for(e, True)) for e in prim]
        routes = self.route_tree([(self.cell_of(p), 0.0) for p in ends], targets, smooth=1)
        cstreet = bool(self.castle and self.castle.get("street_end") is not None)
        if self.castle and self.castle.get("real") and not cstreet:
            # (fix round 2, G5) a street to the castle's gate, from the grid's own streets
            g_ = self.castle["gate"]
            src = [np.array(q_) for sg in segs + [central] for q_ in sg.coords]
            self._root_exact = {**self._root_exact, **{self.cell_of(q_): q_ for q_ in src}}
            routes += self.route_tree([(self.cell_of(q_), 0.0) for q_ in src], [(self.cell_of(g_), g_, "street")],
                                      smooth=1)
        for pts, rt in routes:
            self.lines.append({"coords": pts, "type": rt, "kind": "route"})
        if cstreet:
            self._castle_street([np.array(q_) for sg in segs + [central] for q_ in sg.coords])
        self.main = _Line(np.array(central.coords))
        self.grid_box = box_
        self.grid_g = g
        self.features.append({"kind": "planted_grid", "x": round(float(N[0]), 2),
                              "z": round(float(N[1]), 2), "spacing": round(g, 1),
                              "bearing_deg": round(_brg(*t), 1)})
        return True

    def _quay(self):
        rng = self._r("quay")
        cl = self.coastline
        u = self.coast_u
        q = self.quay_pt
        Lq = rng.uniform(220, 320) if self.kind != "Village" else rng.uniform(110, 160)
        sq = cl.project(Point(q))
        part = substring(cl, max(0, sq - Lq / 2), min(cl.length, sq + Lq / 2))
        best = None
        for sg in (1.0, -1.0):
            off = part.offset_curve(sg * QUAY_OFFSET)
            for piece in _lines_of(off):
                mid = np.array(piece.interpolate(0.5, normalized=True).coords[0])
                if self.sea is not None and not self.sea.contains(Point(mid)):
                    if best is None or piece.length > best.length:
                        best = piece
        if best is None:
            return
        for piece in self._clip_skel(best):
            if piece.length < 40:
                continue
            pts = self._connect(piece, "street", maxlen=80)
            self.lines.append({"coords": pts, "type": "street", "kind": "skel"})
        # a link from the nucleus down to the quay
        a = self.N
        link = LineString([a, q - u * QUAY_OFFSET])
        for piece in self._clip_skel(link):
            if piece.length > 10:
                self.lines.append({"coords": np.array(piece.coords), "type": "street", "kind": "skel"})
        self.features.append({"kind": "quay", "line": [[round(x, 2), round(z, 2)] for x, z in
                                                        np.array(part.coords)[::3]]})

    def _rings(self):
        if self.wall is None:
            return
        poly = self.wall["poly"]
        inner = poly.buffer(-9.0, join_style=2)
        # AFTER ARGON revC 3: the intramural lane runs inside the CURTAINS only, never along an
        # open gorge, cliff or bank
        along = self.wall["geom"].buffer(16.0)
        for g in _polys_of(inner):
            ring = LineString(g.exterior.coords).intersection(along)
            for piece in [p for l in _lines_of(ring) for p in self._clip_lane(l)]:
                if piece.length > 60:
                    pts = self._connect(piece, "lane", maxlen=30)
                    self.lines.append({"coords": pts, "type": "lane", "kind": "skel"})
        rw = math.sqrt(poly.area / math.pi)
        if rw > 175:
            if self.wall.get("form") == "round":
                circ = Point(self.N).buffer(rw * 0.56, 48).exterior
            else:
                # the middle ring has the enclosure's own shape, drawn in about N
                mid = affinity.scale(poly if poly.geom_type == "Polygon" else max(_polys_of(poly), key=lambda q: q.area),
                                     0.56, 0.56, origin=(float(self.N[0]), float(self.N[1])))
                circ = mid.exterior
            rl_ = LineString(circ.coords)
            pieces_in = [rl_]
            if self.wall.get("form") != "round" and not getattr(self, "_wall_regular", False):
                # fix round C (N4): a grown town's middle street is no full circle - a broken
                # ring, a seeded stretch of it left unbuilt (the rare round-walled city keeps it)
                rr = self._r("rings_lop")
                Lr = rl_.length
                s0 = rr.uniform(0.0, Lr)
                keep = rr.uniform(0.55, 0.8) * Lr
                if s0 + keep <= Lr:
                    pieces_in = [substring(rl_, s0, s0 + keep)]
                else:
                    pieces_in = [substring(rl_, s0, Lr), substring(rl_, 0.0, s0 + keep - Lr)]
            for piece in [p for g in pieces_in for p in self._clip_lane(g)]:
                if piece.length > 70:
                    pts = self._connect(piece, "street", maxlen=40)
                    self.lines.append({"coords": pts, "type": "street", "kind": "skel"})

    # ------------------------------------------------------------------------------------
    # 4. NETWORK (noding, crossings, components, ways)
    # ------------------------------------------------------------------------------------
    def network(self, lines, protect_pts=()):
        srcs = []      # (geom, type, carries)
        removed_spans = []
        wm = self.water_main
        corr = self.crossing_corr.buffer(self.c * 1.2) if self.crossing_corr is not None else None
        gorges = []
        if wm is not None and corr is not None and getattr(self, "gorge", None) is not None:
            # an incised loop: the bridge is the route's whole span over the gorge in the
            # crossing corridor, rim to rim (its deck at the rim's level), not a deck at the
            # water with the road dropping down the cliff to it (PLAN_C C4)
            for X, nrm in (self.crossing_sites or [self.crossing_site]):
                reach = self.river["W"] / 2 + self.gorge_w + 3 * self.c
                axis = LineString([X - nrm * reach, X + nrm * reach])
                band = axis.buffer(self.c * 2.0, cap_style=2)
                # ONE deck per crossing, rim to rim along the corridor's axis, whichever roads
                # use it (two roads' own chords would overlap and node into slivers)
                span = [g_ for g_ in _lines_of(axis.intersection(self.gorge)) if g_.distance(Point(X)) < 1.0]
                if not span:
                    continue
                gorges.append((self.gorge.intersection(band), span[0]))
        for L in lines:
            ln = LineString(L["coords"]) if not isinstance(L.get("coords"), LineString) else L["coords"]
            if ln.length < (0.003 if L.get("kind") == "way" else 0.3):
                continue
            typ = L["type"]
            if typ in CROSSING_TYPES:
                srcs.append((ln, typ, L.get("carries") or "street"))
                continue
            if L.get("kind") == "way":
                # already clipped and typed by the first pass: re-clipping would nudge the ends
                # that sit exactly on a bank off their crossing's ends
                srcs.append((ln, typ, None))
                continue
            if gorges:
                # a line passing within half a metre of a deck's end passes THROUGH it (a near
                # miss of a few cm nodes into sliver triangles of 'bridge')
                for _gz, dk in gorges:
                    for E in (Point(dk.coords[0]), Point(dk.coords[-1])):
                        dE = ln.distance(E)
                        if 1e-6 < dE < 0.5:
                            t = ln.project(E)
                            cs_ = list(ln.coords)
                            cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(np.asarray(cs_), axis=0).T))])
                            k = int(np.searchsorted(cum, t))
                            ln = LineString(cs_[:k] + [E.coords[0]] + cs_[k:])
            work = [ln]
            if gorges and L.get("kind") == "route":
                for gz, deck in gorges:
                    if ln.intersects(gz) and not ln.intersects(self.water_main):
                        # fix round C (Argon drevC 6): a route that meets the bridge road inside the
                        # gorge band (where the deck replaces the road) is cut at the band and joined
                        # to the nearer rim end of the deck - it was left hanging, unjoined
                        gzb = gz.buffer(1.0)
                        d0, d1 = Point(deck.coords[0]), Point(deck.coords[-1])
                        new = []
                        for g_ in _lines_of(ln.difference(gzb)):
                            if g_.length < 0.3:
                                continue
                            cs_ = list(g_.coords)
                            for end_i in (0, -1):
                                e_ = Point(cs_[end_i])
                                if e_.distance(gzb.exterior if gzb.geom_type == "Polygon" else gzb.boundary) < 0.5:
                                    dk = d0 if e_.distance(d0) <= e_.distance(d1) else d1
                                    if 0.3 < e_.distance(dk) < 60.0:
                                        new.append(LineString([cs_[end_i], dk.coords[0]]))
                            new.append(g_)
                        work = new
                        break
                    if not ln.intersects(gz) or not ln.intersects(self.water_main):
                        continue
                    ss = [ln.project(Point(q)) for g_ in _lines_of(ln.intersection(gz)) for q in g_.coords]
                    if not ss:
                        continue
                    s0, s1 = min(ss), max(ss)
                    pa, pb = ln.interpolate(s0), ln.interpolate(s1)
                    if s1 - s0 < 2.0 or not LineString([pa, pb]).intersects(self.water_main):
                        continue
                    # the deck is the straight span from rim to rim; the road either side of it
                    # goes on as the dry road it is, cut where it passes nearest each rim end and
                    # joined to it (a join across the road, never along the deck)
                    d0, d1 = Point(deck.coords[0]), Point(deck.coords[-1])
                    if pa.distance(d0) + pb.distance(d1) > pa.distance(d1) + pb.distance(d0):
                        d0, d1 = d1, d0
                    t0, t1 = ln.project(d0), ln.project(d1)
                    if t1 <= t0 + 1.0:
                        continue
                    q0, q1 = ln.interpolate(t0), ln.interpolate(t1)
                    srcs.append((deck, self.crossing_kind, typ))
                    removed_spans.append((substring(ln, t0, t1), d0, d1, typ))
                    pre, post = substring(ln, 0.0, t0), substring(ln, t1, ln.length)
                    work = []
                    # a road passing within half a metre of a rim end is snapped onto it (a join of
                    # a few cm would node the deck's end into slivers)
                    if pre.geom_type == "LineString" and pre.length >= 0.3:
                        if q0.distance(d0) < 0.5:
                            pre = LineString(list(pre.coords)[:-1] + [d0.coords[0]])
                        else:
                            work.append(LineString([q0, d0]))
                        work.append(pre)
                    if post.geom_type == "LineString" and post.length >= 0.3:
                        if q1.distance(d1) < 0.5:
                            post = LineString([d1.coords[0]] + list(post.coords)[1:])
                        else:
                            work.append(LineString([d1, q1]))
                        work.append(post)
                    work = [g_ for g_ in work if g_.length >= 0.3]
                    break
            elif gorges:
                # nothing else lands on a gorge deck (a lane across it would node the bridge in two)
                cut_ = unary_union([gz.buffer(1.0) for gz, _d in gorges])
                if ln.intersects(cut_):
                    work = [g_ for g_ in _lines_of(ln.difference(cut_)) if g_.length >= 0.3]
            for ln in work:
                parts = [ln]
                if wm is not None and ln.intersects(wm):
                    dry = ln.difference(wm)
                    wet = ln.intersection(wm)
                    if L.get("kind") == "route":
                        for w in _lines_of(wet):
                            mid = w.interpolate(0.5, normalized=True)
                            if corr is not None and corr.contains(mid):
                                srcs.append((w, self.crossing_kind, typ))
                            else:
                                self.notes.append("a route crossed water outside the crossing; dropped")
                    parts = _lines_of(dry)
                for part in parts:
                    if part.length < 0.3:
                        continue
                    if self.streams is not None and part.intersects(self.streams):
                        for w in _lines_of(part.intersection(self.streams)):
                            srcs.append((w, "ford" if self.kind == "Village" else "bridge", typ))
                        for d in _lines_of(part.difference(self.streams)):
                            srcs.append((d, typ, None))
                    else:
                        srcs.append((part, typ, None))
        # fix round C (Argon drevC 6): a road that met the bridge road on the stretch the gorge deck
        # replaced is joined to the nearer rim end of the deck (it was left hanging, unjoined)
        for span, d0, d1, typ_s in removed_spans:
            for g_, typ_g, _car in list(srcs):
                if typ_g in CROSSING_TYPES or g_.length < 0.3:
                    continue
                for end in (g_.coords[0], g_.coords[-1]):
                    pe = Point(end)
                    if span.distance(pe) < 0.5 and pe.distance(d0) > 0.5 and pe.distance(d1) > 0.5:
                        dk = d0 if pe.distance(d0) <= pe.distance(d1) else d1
                        con = LineString([end, dk.coords[0]])
                        scarp_hit = (typ_g not in ("kings_road", "arterial")
                                     and self.scarp_poly is not None and con.intersects(self.scarp_poly))
                        if con.length < 80.0 and (wm is None or not con.intersects(wm)) and not scarp_hit:
                            srcs.append((con, typ_g, None))
        geoms = [s[0] for s in srcs if s[0].length > 0.003]
        srcs = [s for s in srcs if s[0].length > 0.003]
        if not geoms:
            self.ways, self.edges, self.coords = [], [], {}
            self.entry_nodes = [None] * len(self.entries)
            self.notes.append("no road could be laid at all")
            return
        noded = shapely.unary_union(geoms, grid_size=0.01)
        pieces = [p for p in _lines_of(noded) if p.length > 0.0]
        tree = shapely.STRtree([s[0] for s in srcs])
        recs = []
        for p in pieces:
            mid = p.interpolate(0.5, normalized=True)
            idx = tree.query(mid, predicate="dwithin", distance=0.05)
            best = None
            for i in idx:
                g, typ, car = srcs[int(i)]
                pr = (10 if typ in CROSSING_TYPES else ROAD_RANK.get(typ, 0))
                if best is None or pr > best[0]:
                    best = (pr, typ, car)
            if best is None:
                best = (0, "lane", None)
            recs.append((np.round(np.array(p.coords), 2), best[1], best[2]))
        self._build_graph(recs, protect_pts)

    def _build_graph(self, recs, protect_pts=()):
        nodes = {}
        edges = []
        alias = {}

        def key(pt):
            k = (round(float(pt[0]), 2), round(float(pt[1]), 2))
            while k in alias:
                k = alias[k]
            return k

        # a sliver between two junctions a few cm apart is one junction, not a road
        for pts, typ, car in recs:
            if len(pts) >= 2 and float(np.sum(np.hypot(*np.diff(pts, axis=0).T))) < 0.06:
                a, b = key(pts[0]), key(pts[-1])
                if a != b:
                    alias[b] = a

        def nid(pt):
            k = key(pt)
            if k not in nodes:
                nodes[k] = len(nodes)
            return nodes[k]

        for pts, typ, car in recs:
            if len(pts) < 2:
                continue
            seg_len = float(np.sum(np.hypot(*np.diff(pts, axis=0).T)))
            if seg_len < 0.06:
                continue
            u, v = nid(pts[0]), nid(pts[-1])
            if u == v and (len(pts) < 4 or seg_len < ROAD_LOOP_MIN_LEN):
                continue
            edges.append({"u": u, "v": v, "pts": pts, "type": typ, "carries": car})
        coords = {i: np.array(k) for k, i in nodes.items()}
        for e in edges:
            e["pts"] = np.array(e["pts"], dtype=float)
            e["pts"][0] = coords[e["u"]]
            e["pts"][-1] = coords[e["v"]]
        # components: keep the one holding most entries
        parent = list(range(len(nodes)))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        for e in edges:
            ra, rb = find(e["u"]), find(e["v"])
            if ra != rb:
                parent[ra] = rb
        entry_nodes = []
        for e in self.entries:
            k = (round(float(e["pt"][0]), 2), round(float(e["pt"][1]), 2))
            best = None
            for kk, i in nodes.items():
                d = math.hypot(kk[0] - k[0], kk[1] - k[1])
                if d < 1.5 and (best is None or d < best[0]):
                    best = (d, i)
            entry_nodes.append(best[1] if best else None)
        score = {}
        for i in entry_nodes:
            if i is not None:
                score[find(i)] = score.get(find(i), 0) + 1
        if score:
            main = max(score, key=lambda r: (score[r], -r))
            edges = [e for e in edges if find(e["u"]) == main]
            for e, i in zip(self.entries, entry_nodes):
                if i is None or find(i) != main:
                    self.notes.append("the road from %.0f deg is not joined to the town" % e["bearing"])
        edges = self._drop_short_graph_loops(edges, entry_nodes, coords, protect_pts)
        self.entry_nodes = entry_nodes
        self.edges = edges
        self.coords = coords
        self._merge_ways(protect_pts)

    def _drop_short_graph_loops(self, edges, entry_nodes, coords, protect_pts=()):
        """F3-B3: drop any closed road loop in `edges` shorter than ROAD_LOOP_MIN_LEN while
        preserving connectivity, kings_road rank and door reach."""
        if len(edges) < 2:
            return edges
        elens = [float(np.sum(np.hypot(*np.diff(e["pts"], axis=0).T))) for e in edges]
        if sum(1 for L in elens if L < ROAD_LOOP_MIN_LEN) < 2:
            return edges
        deg0 = {}
        for e in edges:
            deg0[e["u"]] = deg0.get(e["u"], 0) + 1
            deg0[e["v"]] = deg0.get(e["v"], 0) + 1
        orig_deg1 = {n for n, d in deg0.items() if d == 1}
        live_blds = [b for b in getattr(self, "buildings", ()) if not b.get("dead")]
        doors = [Point(float(b["door_x"]), float(b["door_z"])) for b in live_blds]
        egeoms = [LineString(e["pts"]) for e in edges]
        active = [True] * len(edges)

        def _doors_safe(drop_i):
            if not doors or edges[drop_i]["type"] == "ferry":
                return True
            g_drop = egeoms[drop_i]
            near_d = [dp for dp in doors if g_drop.distance(dp) <= DOOR_REACH]
            if not near_d:
                return True
            rem = [egeoms[k] for k in range(len(edges))
                   if k != drop_i and active[k] and edges[k]["type"] != "ferry"]
            if not rem:
                return False
            ru = unary_union(rem)
            return all(ru.distance(dp) <= DOOR_REACH - 1e-3 for dp in near_d)

        for _it in range(len(edges)):
            adj = {}
            for k in range(len(edges)):
                if not active[k] or elens[k] >= ROAD_LOOP_MIN_LEN:
                    continue
                u, v = edges[k]["u"], edges[k]["v"]
                adj.setdefault(u, []).append((v, elens[k], k))
                adj.setdefault(v, []).append((u, elens[k], k))
            cands = [k for k in range(len(edges))
                     if active[k] and elens[k] < ROAD_LOOP_MIN_LEN
                     and edges[k]["type"] not in CROSSING_TYPES]
            cands.sort(key=lambda k: (ROAD_RANK.get(edges[k]["type"], 0), -round(elens[k], 4), k))
            dropped = False
            for ei in cands:
                u0, v0 = edges[ei]["u"], edges[ei]["v"]
                budget = ROAD_LOOP_MIN_LEN - elens[ei]
                if budget <= 1e-6:
                    continue
                dist = {u0: 0.0}
                prev = {}
                pq = [(0.0, u0)]
                hit = False
                while pq:
                    cd, u = heapq.heappop(pq)
                    if cd > dist.get(u, 1e30) + 1e-9:
                        continue
                    if u == v0:
                        hit = True
                        break
                    for v, wlen, ek in adj.get(u, ()):
                        if ek == ei:
                            continue
                        nd = cd + wlen
                        if nd < budget - 1e-6 and nd + 1e-9 < dist.get(v, 1e30):
                            dist[v] = nd
                            prev[v] = (u, ek)
                            heapq.heappush(pq, (nd, v))
                if not hit or not _doors_safe(ei):
                    continue
                alt_e = []
                cur = v0
                while cur in prev:
                    pu, ek = prev[cur]
                    alt_e.append(ek)
                    cur = pu
                rk_d = ROAD_RANK.get(edges[ei]["type"], 0)
                for aek in alt_e:
                    if edges[aek]["type"] in CROSSING_TYPES:
                        car0 = edges[aek].get("carries") or "street"
                        if ROAD_RANK.get(car0, 0) < rk_d:
                            edges[aek]["carries"] = edges[ei]["type"]
                    elif ROAD_RANK.get(edges[aek]["type"], 0) < rk_d:
                        edges[aek]["type"] = edges[ei]["type"]
                active[ei] = False
                dropped = True
                break
            if not dropped:
                break

        if all(active):
            return edges
        prot_nodes = {i for i in entry_nodes if i is not None} | orig_deg1
        fpts = []
        for f in getattr(self, "features", ()):
            if "x" in f:
                fpts.append((float(f["x"]), float(f["z"])))
            if "gate" in f:
                fpts.append((float(f["gate"][0]), float(f["gate"][1])))
        if getattr(self, "castle", None) and self.castle.get("gate") is not None:
            fpts.append((float(self.castle["gate"][0]), float(self.castle["gate"][1])))
        if getattr(self, "castle", None) and self.castle.get("street_end") is not None:
            fpts.append(tuple(float(v) for v in self.castle["street_end"]))     # (CT-5: the street ends at the gate)
        ppts = [(float(p[0]), float(p[1])) for p in (protect_pts or ())]
        for nid_k, xy in coords.items():
            if any(math.hypot(xy[0] - fx, xy[1] - fz) < 8.0 for fx, fz in fpts):
                prot_nodes.add(nid_k)
            elif any(math.hypot(xy[0] - px, xy[1] - pz) < 2.0 for px, pz in ppts):
                prot_nodes.add(nid_k)
        for _peel in range(len(edges)):
            deg = {}
            for k in range(len(edges)):
                if active[k]:
                    deg[edges[k]["u"]] = deg.get(edges[k]["u"], 0) + 1
                    deg[edges[k]["v"]] = deg.get(edges[k]["v"], 0) + 1
            peeled = False
            for k in range(len(edges)):
                if not active[k] or edges[k]["type"] in CROSSING_TYPES or elens[k] >= ROAD_LOOP_MIN_LEN:
                    continue
                u, v = edges[k]["u"], edges[k]["v"]
                if deg.get(u, 0) == 1 and deg.get(v, 0) == 1:
                    continue
                if ((deg.get(u, 0) == 1 and u not in prot_nodes)
                        or (deg.get(v, 0) == 1 and v not in prot_nodes)):
                    if _doors_safe(k):
                        active[k] = False
                        peeled = True
            if not peeled:
                break
        return [e for k, e in enumerate(edges) if active[k]]

    def _merge_ways(self, protect_pts=()):
        edges = self.edges
        adj = {}
        for k, e in enumerate(edges):
            adj.setdefault(e["u"], []).append(k)
            adj.setdefault(e["v"], []).append(k)
        stop = set(i for i in self.entry_nodes if i is not None)
        for i, l in adj.items():
            if len(l) != 2:
                stop.add(i)
            else:
                a, b = edges[l[0]], edges[l[1]]
                if a["type"] != b["type"] or a["carries"] != b["carries"]:
                    stop.add(i)
        used = [False] * len(edges)
        ways = []

        def walk(start, k):
            pts = [edges[k]["pts"] if edges[k]["u"] == start else edges[k]["pts"][::-1]]
            used[k] = True
            cur = edges[k]["v"] if edges[k]["u"] == start else edges[k]["u"]
            while cur not in stop:
                nxt = [q for q in adj[cur] if not used[q]]
                if not nxt:
                    break
                q = nxt[0]
                used[q] = True
                e = edges[q]
                seg = e["pts"] if e["u"] == cur else e["pts"][::-1]
                pts.append(seg[1:])
                cur = e["v"] if e["u"] == cur else e["u"]
            return np.vstack(pts), cur

        for i in sorted(stop):
            for k in adj.get(i, []):
                if not used[k]:
                    pts, end = walk(i, k)
                    ways.append({"pts": pts, "u": i, "v": end, "type": edges[k]["type"],
                                 "carries": edges[k]["carries"]})
        for k in range(len(edges)):
            if not used[k]:
                pts, end = walk(edges[k]["u"], k)
                ways.append({"pts": pts, "u": edges[k]["u"], "v": end, "type": edges[k]["type"],
                             "carries": edges[k]["carries"]})
        for w in ways:
            w["line"] = _Line(w["pts"])
            w["L"] = w["line"].L
        self.ways = ways

    def wander_approaches(self):
        """F3-B3: give long straight approach stretches outside the walls / built core a gentle,
        seeded low-frequency wander (1-2 bends, zero at both ends) without crossing water, scarp,
        unbuildable ground, walls, exceeding PULL_MAX_GRADE, or coming within plot depth of
        another road. Villages and planted-grid towns are untouched."""
        if self.kind == "Village" or self.arch == "planted_grid" or not self.ways:
            return
        if self.wall is not None:
            core_parts = [self.wall["poly"].buffer(WANDER_CORE_PAD),
                          self.wall["geom"].buffer(WANDER_CORE_PAD)]
            if self.castle and self.castle.get("poly") is not None:
                core_parts.append(self.castle["poly"].buffer(WANDER_CORE_PAD))
        else:
            depth = float(getattr(self, "core_depth", 38.0))
            core_parts = [Point(self.N).buffer(85.0)]
            for Lrec in self.lines:
                if Lrec.get("kind") == "skel":
                    core_parts.append(LineString(Lrec["coords"]).buffer(depth + WANDER_CORE_PAD))
            if self.market:
                core_parts.append(self.market["poly"].buffer(depth))
            if getattr(self, "precinct", None):
                core_parts.append(self.precinct["poly"].buffer(depth))
            if self.castle and self.castle.get("poly") is not None:
                core_parts.append(self.castle["poly"].buffer(WANDER_CORE_PAD))
        core_poly = unary_union(core_parts)
        if core_poly.is_empty:
            return
        shapely.prepare(core_poly)
        serp_zone = None
        if getattr(self, "_serp_paths", None):
            serp_zone = unary_union([LineString(p_).buffer(6.0) for p_ in self._serp_paths])
            shapely.prepare(serp_zone)
        core_bnd = core_poly.boundary
        keepout_parts = list(self.blocks)
        if self.wall is not None:
            keepout_parts.append(self.wall["poly"].buffer(2.0))
            keepout_parts.append(self.wall["geom"].buffer(4.5))
        wall_keepout = unary_union(keepout_parts) if keepout_parts else None
        if wall_keepout is not None:
            shapely.prepare(wall_keepout)

        def _geom_pts(g):
            if g is None or g.is_empty:
                return []
            gt = g.geom_type
            if gt == "Point":
                return [(float(g.x), float(g.y))]
            if gt in ("LineString", "LinearRing"):
                cs = list(g.coords)
                return [(float(cs[0][0]), float(cs[0][1])), (float(cs[-1][0]), float(cs[-1][1]))]
            if hasattr(g, "geoms"):
                res_pts = []
                for sub_g in g.geoms:
                    res_pts.extend(_geom_pts(sub_g))
                return res_pts
            return []

        def _max_chord_dev(sub_pts):
            ch = sub_pts[-1] - sub_pts[0]
            cl = float(np.hypot(ch[0], ch[1]))
            if cl < 1e-6:
                return float(np.max(np.hypot(*(sub_pts - sub_pts[0]).T)))
            n_ch = np.array([-ch[1], ch[0]]) / cl
            return float(np.max(np.abs((sub_pts - sub_pts[0]) @ n_ch)))

        way_geoms = [LineString(w["pts"]) for w in self.ways]
        way_splits = {}
        ext_meta = []
        by_vkey = {}
        for wi, w in enumerate(self.ways):
            if w["type"] not in ("kings_road", "arterial", "street"):
                continue
            if w["L"] < WANDER_CHAIN_PIECE_MIN:
                continue
            pts = np.asarray(w["pts"], dtype=float)
            if len(pts) < 2:
                continue
            split_pts = [pts[0].copy()]
            for k in range(len(pts) - 1):
                a, b = pts[k], pts[k + 1]
                slen_ab = float(np.hypot(b[0] - a[0], b[1] - a[1]))
                if slen_ab < 1e-6:
                    continue
                seg_ln = LineString([a, b])
                if seg_ln.intersects(core_bnd):
                    cuts = []
                    for qx, qz in _geom_pts(seg_ln.intersection(core_bnd)):
                        da = math.hypot(qx - a[0], qz - a[1])
                        db = math.hypot(qx - b[0], qz - b[1])
                        if da > 1.0 and db > 1.0:
                            cuts.append((da, np.array([round(qx, 2), round(qz, 2)])))
                    cuts.sort(key=lambda t: t[0])
                    for _da, qpt in cuts:
                        if float(np.hypot(*(qpt - split_pts[-1]))) > 1.0:
                            split_pts.append(qpt)
                if float(np.hypot(*(b - split_pts[-1]))) > 1e-6:
                    split_pts.append(b.copy())
            split_pts[-1] = pts[-1].copy()
            vpts = np.array(split_pts, dtype=float)
            if len(vpts) < 2:
                continue
            mids = 0.5 * (vpts[:-1] + vpts[1:])
            in_core = shapely.contains_xy(core_poly, mids[:, 0], mids[:, 1])
            if serp_zone is not None:
                # (F3-C: a serpentine's legs already lie along the hill; a wander would steepen them)
                in_core = in_core | shapely.contains_xy(serp_zone, mids[:, 0], mids[:, 1])
            if bool(np.all(in_core)):
                continue
            pieces = []
            n_seg = len(vpts) - 1
            k = 0
            while k < n_seg:
                if in_core[k]:
                    k0 = k
                    while k < n_seg and in_core[k]:
                        k += 1
                    pieces.append((vpts[k0:k + 1], False))
                else:
                    r0 = k
                    while k < n_seg and not in_core[k]:
                        k += 1
                    r1 = k
                    dvec = vpts[r0 + 1:r1 + 1] - vpts[r0:r1]
                    slen = np.hypot(dvec[:, 0], dvec[:, 1])
                    sbrg = [(_brg(float(dv[0]), float(dv[1])) if sl > 1e-6 else 0.0)
                            for dv, sl in zip(dvec, slen)]
                    s_start = 0
                    for m in range(1, r1 - r0):
                        bend = _adiff(sbrg[m - 1], sbrg[m])
                        ch_vec = vpts[r0 + m + 1] - vpts[r0 + s_start]
                        ch_len = float(np.hypot(ch_vec[0], ch_vec[1]))
                        ch_brg = (_brg(float(ch_vec[0]), float(ch_vec[1]))
                                  if ch_len > 1e-6 else sbrg[s_start])
                        dev = _max_chord_dev(vpts[r0 + s_start:r0 + m + 2])
                        if ((bend > WANDER_MAX_BEND_DEG and dev >= 1.0)
                                or (_adiff(sbrg[m], ch_brg) > 9.0 and dev >= 1.2)):
                            pieces.append((vpts[r0 + s_start:r0 + m + 1], True))
                            s_start = m
                    pieces.append((vpts[r0 + s_start:r1 + 1], True))
            way_splits[wi] = (pts, pieces)
            for pi, (pc_pts, can_w) in enumerate(pieces):
                if not can_w or len(pc_pts) < 2:
                    continue
                pln = _Line(pc_pts)
                if pln.L < WANDER_CHAIN_PIECE_MIN:
                    continue
                gidx = len(ext_meta)
                ka = (round(float(pc_pts[0, 0]), 1), round(float(pc_pts[0, 1]), 1))
                kb = (round(float(pc_pts[-1, 0]), 1), round(float(pc_pts[-1, 1]), 1))
                out_a = _unit(pc_pts[0] - pln.pt(min(pln.L, 12.0)))
                out_b = _unit(pc_pts[-1] - pln.pt(max(0.0, pln.L - 12.0)))
                ext_meta.append({"wi": wi, "pi": pi, "L": pln.L, "wtype": w["type"],
                                 "ka": ka, "kb": kb, "p0": pc_pts[0].copy(), "p1": pc_pts[-1].copy(),
                                 "out0": out_a, "out1": out_b})
                by_vkey.setdefault(ka, []).append((gidx, 0))
                by_vkey.setdefault(kb, []).append((gidx, 1))

        links = {}
        for vk in sorted(by_vkey.keys()):
            inc = by_vkey[vk]
            if len(inc) < 2:
                continue
            cand_pairs = []
            for ia in range(len(inc)):
                g1, e1 = inc[ia]
                m1 = ext_meta[g1]
                v1 = m1["out0"] if e1 == 0 else m1["out1"]
                b1_in = (_brg(float(-v1[0]), float(-v1[1]))) % 360.0
                for ib in range(ia + 1, len(inc)):
                    g2, e2 = inc[ib]
                    m2 = ext_meta[g2]
                    if m1["wi"] == m2["wi"]:
                        continue
                    tset = {m1["wtype"], m2["wtype"]}
                    if len(tset) > 1 and not tset.issubset({"kings_road", "arterial"}):
                        continue
                    v2 = m2["out0"] if e2 == 0 else m2["out1"]
                    b2_out = _brg(float(v2[0]), float(v2[1]))
                    turn = _adiff(b1_in, b2_out)
                    if turn <= WANDER_MAX_BEND_DEG:
                        cand_pairs.append((turn, g1, e1, g2, e2))
            cand_pairs.sort()
            used_ends = set()
            for _turn, g1, e1, g2, e2 in cand_pairs:
                if (g1, e1) in used_ends or (g2, e2) in used_ends:
                    continue
                used_ends.add((g1, e1))
                used_ends.add((g2, e2))
                links[(g1, e1)] = (g2, e2)
                links[(g2, e2)] = (g1, e1)

        # Link collinear approach pieces across short stream/brook crossings so neither dry half
        # drops below WANDER_MIN_LEN while the bridge endpoints themselves stay fixed at 0.
        cross_cands = []
        for cw in self.ways:
            if cw["type"] not in CROSSING_TYPES or cw["L"] < 0.5 or cw["L"] > WANDER_CROSSING_LINK_MAX:
                continue
            cp0 = np.asarray(cw["pts"][0], dtype=float)
            cp1 = np.asarray(cw["pts"][-1], dtype=float)
            if float(np.hypot(*(cp1 - cp0))) < 1e-6:
                continue
            b_cw01 = _brg(float(cp1[0] - cp0[0]), float(cp1[1] - cp0[1]))
            near0, near1 = [], []
            for g_i, m_i in enumerate(ext_meta):
                for e_i, ep in ((0, m_i["p0"]), (1, m_i["p1"])):
                    if (g_i, e_i) in links:
                        continue
                    if float(np.hypot(*(ep - cp0))) <= 0.5:
                        near0.append((g_i, e_i))
                    if float(np.hypot(*(ep - cp1))) <= 0.5:
                        near1.append((g_i, e_i))
            for g1, e1 in near0:
                m1 = ext_meta[g1]
                v1 = m1["out0"] if e1 == 0 else m1["out1"]
                b_fwd1 = _brg(float(v1[0]), float(v1[1]))
                if _adiff(b_fwd1, b_cw01) > 8.0:
                    continue
                for g2, e2 in near1:
                    if g1 == g2:
                        continue
                    m2 = ext_meta[g2]
                    tset = {m1["wtype"], m2["wtype"]}
                    if len(tset) > 1 and not tset.issubset({"kings_road", "arterial"}):
                        continue
                    v2 = m2["out0"] if e2 == 0 else m2["out1"]
                    b_fwd2 = _brg(float(-v2[0]), float(-v2[1]))
                    turn = _adiff(b_fwd1, b_fwd2)
                    if turn <= WANDER_MAX_BEND_DEG and _adiff(b_fwd2, b_cw01) <= 8.0:
                        cross_cands.append((turn, g1, e1, g2, e2))
        cross_cands.sort()
        for _turn, g1, e1, g2, e2 in cross_cands:
            if (g1, e1) in links or (g2, e2) in links:
                continue
            links[(g1, e1)] = (g2, e2)
            links[(g2, e2)] = (g1, e1)

        chains_list = []
        seen_g = set()
        for g0 in range(len(ext_meta)):
            if g0 in seen_g:
                continue
            # walk to one chain end first (or stay at g0 if cycle)
            cur_g, cur_in_end = g0, 0
            if (g0, 0) in links and (g0, 1) in links:
                for _step_lim in range(len(ext_meta) + 1):
                    nxt = links.get((cur_g, cur_in_end))
                    if nxt is None or nxt[0] == g0:
                        break
                    cur_g, nxt_end = nxt
                    cur_in_end = 1 - nxt_end
            elif (g0, 0) in links:
                cur_g, cur_in_end = g0, 1
            else:
                cur_g, cur_in_end = g0, 0
            # walk forward from (cur_g, cur_in_end)
            chain = []
            cg, in_e = cur_g, cur_in_end
            while cg not in seen_g:
                seen_g.add(cg)
                chain.append((cg, in_e))
                nxt = links.get((cg, 1 - in_e))
                if nxt is None:
                    break
                cg, in_e = nxt[0], nxt[1]
            chain_L = sum(ext_meta[g]["L"] for g, _ie in chain)
            if chain_L <= WANDER_MIN_LEN:
                continue
            m_first = ext_meta[chain[0][0]]
            m_last = ext_meta[chain[-1][0]]
            ca = m_first["ka"] if chain[0][1] == 0 else m_first["kb"]
            cb = m_last["kb"] if chain[-1][1] == 0 else m_last["ka"]
            c_ord = (ca, cb) if ca <= cb else (cb, ca)
            crng = self._r("road_wander_chain:%.1f,%.1f:%.1f,%.1f"
                           % (c_ord[0][0], c_ord[0][1], c_ord[1][0], c_ord[1][1]))
            base_sgn = crng.choice((1.0, -1.0))
            if ca > cb:
                base_sgn = -base_sgn
            chains_list.append((chain, chain_L, base_sgn))

        if self.water_all is not None:
            shapely.prepare(self.water_all)
        if self.scarp_poly is not None:
            shapely.prepare(self.scarp_poly)
        way_bounds = [g.bounds if g is not None else None for g in way_geoms]
        _pad_other = WANDER_AMP_CAP + max(WANDER_ROAD_CLEAR_MIN, float(getattr(self, "core_depth", 38.0))) + 10.0
        cur_way_pieces = {wi: [pc[0] for pc in pieces] for wi, (_pts, pieces) in way_splits.items()}
        changed_ways = set()
        for chain, _chain_L, base_sgn in chains_list:
            next_chain_sgn = base_sgn
            min_piece_len = WANDER_CHAIN_PIECE_MIN if len(chain) >= 2 else WANDER_MIN_LEN
            for cg, in_e in chain:
                mc = ext_meta[cg]
                wi, pi = mc["wi"], mc["pi"]
                cur_pieces = cur_way_pieces[wi]
                seg_pts = cur_pieces[pi]
                if len(seg_pts) < 2:
                    next_chain_sgn = -next_chain_sgn
                    continue
                orient_flip = 1.0 if in_e == 0 else -1.0
                sgn_hint = next_chain_sgn * orient_flip
                sx0 = float(np.min(seg_pts[:, 0])) - _pad_other
                sy0 = float(np.min(seg_pts[:, 1])) - _pad_other
                sx1 = float(np.max(seg_pts[:, 0])) + _pad_other
                sy1 = float(np.max(seg_pts[:, 1])) + _pad_other
                other_lines = [way_geoms[wj] for wj in range(len(self.ways))
                               if wj != wi and self.ways[wj]["type"] != "ferry"
                               and way_bounds[wj] is not None
                               and way_bounds[wj][2] >= sx0 and way_bounds[wj][0] <= sx1
                               and way_bounds[wj][3] >= sy0 and way_bounds[wj][1] <= sy1]
                for pj, pc in enumerate(cur_pieces):
                    if pj != pi and len(pc) >= 2:
                        other_lines.append(LineString(pc))
                other_union = unary_union(other_lines) if other_lines else None
                if other_union is not None:
                    shapely.prepare(other_union)
                displaced = self._wander_stretch(
                    seg_pts, other_union, wall_keepout,
                    min_len=min_piece_len,
                    sign_hint=sgn_hint,
                    sign_at_end=in_e)
                if displaced is not None:
                    cur_pieces[pi] = displaced
                    pts_wi = way_splits[wi][0]
                    new_pts_wi = np.vstack([cur_pieces[0]] + [pc[1:] for pc in cur_pieces[1:]])
                    new_pts_wi[0] = pts_wi[0]
                    new_pts_wi[-1] = pts_wi[-1]
                    way_geoms[wi] = LineString(new_pts_wi)
                    way_bounds[wi] = way_geoms[wi].bounds
                    changed_ways.add(wi)
                    p_enter = seg_pts[0] if in_e == 0 else seg_pts[-1]
                    p_exit = seg_pts[-1] if in_e == 0 else seg_pts[0]
                    n_ch = _perp(_unit(p_exit - p_enter))
                    d_to_exit = np.hypot(displaced[:, 0] - p_exit[0], displaced[:, 1] - p_exit[1])
                    win_mask = (d_to_exit > 1.0) & (d_to_exit <= max(24.0, min(95.0, 0.45 * mc["L"])))
                    if win_mask.any():
                        lats = (displaced[win_mask] - p_exit) @ n_ch
                        idx_pk = int(np.argmax(np.abs(lats)))
                        if abs(float(lats[idx_pk])) > 0.25:
                            next_chain_sgn = -1.0 if float(lats[idx_pk]) > 0.0 else 1.0
                        else:
                            next_chain_sgn = -next_chain_sgn
                    else:
                        next_chain_sgn = -next_chain_sgn
                else:
                    next_chain_sgn = -next_chain_sgn

        for wi in sorted(changed_ways):
            w = self.ways[wi]
            pts_wi = way_splits[wi][0]
            cur_pieces = cur_way_pieces[wi]
            new_pts = np.vstack([cur_pieces[0]] + [pc[1:] for pc in cur_pieces[1:]])
            new_pts[0] = pts_wi[0]
            new_pts[-1] = pts_wi[-1]
            w["pts"] = new_pts
            w["line"] = _Line(new_pts)
            w["L"] = w["line"].L
            way_geoms[wi] = LineString(new_pts)

    def _wander_stretch(self, seg_pts, other_union, wall_keepout, min_len=WANDER_MIN_LEN,
                        sign_hint=None, sign_at_end=0, _sub_pass=False):
        ln = _Line(seg_pts)
        L = ln.L
        if L <= min_len:
            return None
        p0, p1 = seg_pts[0], seg_pts[-1]
        a_key = (round(float(p0[0]), 1), round(float(p0[1]), 1))
        b_key = (round(float(p1[0]), 1), round(float(p1[1]), 1))
        if a_key > b_key:
            a_key, b_key = b_key, a_key
        seed_tag = "road_wander_sub" if _sub_pass else "road_wander"
        rng = self._r("%s:%.1f,%.1f:%.1f,%.1f" % (seed_tag, a_key[0], a_key[1], b_key[0], b_key[1]))
        amp0 = min(WANDER_AMP_CAP, max(3.6, L * rng.uniform(WANDER_AMP_MIN_FRAC, WANDER_AMP_MAX_FRAC)))
        if L < 210.0:
            pref_bends = 1
        else:
            b_raw = L / WANDER_BEND_SPAN + rng.uniform(-0.22, 0.22)
            min_b = min(WANDER_MAX_BENDS, max(1, int(L // 320.0) + (1 if L >= 320.0 else 0)))
            pref_bends = min(WANDER_MAX_BENDS, max(min_b, int(round(b_raw))))
        skew1 = rng.uniform(-0.06, 0.06)
        skew2 = rng.uniform(-0.22, 0.22)
        asym = rng.uniform(-0.24, 0.24)
        ph_warp = rng.uniform(-0.045, 0.045)
        b1_w = rng.uniform(0.38, 0.50)
        b2_w = rng.uniform(-0.30, 0.30)
        rnd_sign = rng.choice((1.0, -1.0))
        first_sign = float(sign_hint) if sign_hint is not None else rnd_sign
        win_chk = WANDER_STRAIGHT_MAX - 15.0

        def _chord_dev_pts(sub_p):
            if len(sub_p) < 3:
                return 0.0
            u = sub_p[-1] - sub_p[0]
            cl = float(math.hypot(u[0], u[1]))
            if cl < 1e-6:
                return float(np.max(np.hypot(*(sub_p - sub_p[0]).T)))
            rel = sub_p - sub_p[0]
            proj = np.clip((rel @ u) / cl, 0.0, cl)
            closest = (u / cl)[None, :] * proj[:, None]
            return float(np.max(np.hypot(*(rel - closest).T)))

        def _min_window_chord_dev(pts_arr, win_len=win_chk):
            pts_arr = np.asarray(pts_arr, dtype=float)
            if len(pts_arr) < 3:
                return 0.0
            seg_d = np.hypot(*np.diff(pts_arr, axis=0).T)
            cum_d = np.concatenate([[0.0], np.cumsum(seg_d)])
            tot = float(cum_d[-1])
            if tot <= win_len + 1e-6:
                return _chord_dev_pts(pts_arr)
            cum_l = [float(v) for v in cum_d]
            s_max = tot - win_len
            starts = list(np.arange(0.0, s_max, 15.0))
            if not starts or s_max - starts[-1] > 1e-3:
                starts.append(s_max)
            wmin = 1e9
            n_seg_p = len(pts_arr) - 1
            for s0 in starts:
                s1 = s0 + win_len
                k0 = min(max(bisect.bisect_right(cum_l, s0) - 1, 0), n_seg_p - 1)
                d0 = cum_l[k0 + 1] - cum_l[k0]
                t0 = (s0 - cum_l[k0]) / d0 if d0 > 1e-9 else 0.0
                pa = pts_arr[k0] + t0 * (pts_arr[k0 + 1] - pts_arr[k0])
                k1 = min(max(bisect.bisect_right(cum_l, s1) - 1, 0), n_seg_p - 1)
                d1 = cum_l[k1 + 1] - cum_l[k1]
                t1 = (s1 - cum_l[k1]) / d1 if d1 > 1e-9 else 0.0
                pb = pts_arr[k1] + t1 * (pts_arr[k1 + 1] - pts_arr[k1])
                mid_slice = pts_arr[k0 + 1:k1 + 1]
                if len(mid_slice) == 0:
                    wmin = 0.0
                    break
                sub_p = np.vstack([pa[None, :], mid_slice, pb[None, :]])
                dv = _chord_dev_pts(sub_p)
                if dv < wmin:
                    wmin = dv
            return wmin

        n_steps = max(16, int(math.ceil(L / 8.0)))
        ss = np.linspace(0.0, L, n_steps + 1)
        t = ss / L
        u_warp = np.clip(t + ph_warp * np.sin(2.0 * np.pi * t), 0.0, 1.0)
        u_warp[0] = 0.0
        u_warp[-1] = 1.0
        e_len = min(max(24.0, 1.15 * amp0), 0.20 * L)
        env = _smooth01(0.0, e_len, ss) * _smooth01(0.0, e_len, L - ss)

        def _make_profile(nb, one_sided=False):
            if one_sided and nb >= 2:
                n_pk = max(2, (nb + 1) // 2)
                wv = (np.sin(np.pi * u_warp)
                      * (0.58 + 0.42 * np.sin(float(2 * n_pk - 1) * np.pi * u_warp))
                      * (1.0 + 0.18 * asym * np.cos(np.pi * u_warp)))
            elif nb == 1:
                wv = (np.sin(np.pi * u_warp)
                      + 0.05 * np.sin(3.0 * np.pi * u_warp)
                      + skew1 * np.sin(2.0 * np.pi * u_warp))
            elif nb == 2:
                th = 2.0 * np.pi * u_warp
                lobe_mod = 1.0 + asym * np.cos(np.pi * u_warp)
                wv = (np.sin(th) - 0.12 * np.sin(2.0 * th)) * lobe_mod + skew2 * np.sin(np.pi * u_warp)
            else:
                th = float(nb) * np.pi * u_warp
                lobe_mod = 1.0 + 0.65 * asym * np.cos(np.pi * u_warp)
                wv = (b1_w * np.sin(np.pi * u_warp)
                      + b2_w * np.sin(2.0 * np.pi * u_warp)
                      + 0.46 * (np.sin(th) - 0.08 * np.sin(2.0 * th)) * lobe_mod)
            prof = env * wv
            prof[0] = 0.0
            prof[-1] = 0.0
            pk = float(np.max(np.abs(prof)))
            return (prof / pk) if pk > 1e-9 else None

        base_pts = np.array([ln.pt(float(s)) for s in ss], dtype=float)
        base_pts[0] = seg_pts[0]
        base_pts[-1] = seg_pts[-1]
        tan_win = max(12.0, 0.6 * amp0)
        nrm = np.array([_perp(ln.tan(float(s), tan_win)) for s in ss], dtype=float)
        int_base = base_pts[1:-1]
        m_int = len(int_base)
        if m_int < 2:
            return None
        b_geom = shapely.points(int_base)
        d_road_base = (shapely.distance(other_union, b_geom)
                       if other_union is not None else np.full(m_int, 1e4))
        d_water_base = (shapely.distance(self.water_all, b_geom)
                        if self.water_all is not None else np.full(m_int, 1e4))
        b_edge = np.minimum(np.minimum(int_base[:, 0], self.size - int_base[:, 0]),
                            np.minimum(int_base[:, 1], self.size - int_base[:, 1]))
        req_edge = np.maximum(ROAD_EDGE_MIN, np.minimum(3.0, b_edge - 0.1))
        road_clear = max(WANDER_ROAD_CLEAR_MIN, float(getattr(self, "core_depth", 38.0)))
        end_dist = np.minimum(ss[1:-1], L - ss[1:-1])
        req_road_mid = np.minimum(road_clear, np.maximum(0.5, d_road_base - 0.25))
        req_road_end = np.minimum(
            road_clear,
            np.maximum(0.5, np.where(d_road_base >= 10.0,
                                     np.maximum(8.5, d_road_base - np.minimum(4.0, 0.22 * d_road_base)),
                                     d_road_base - 0.25)))
        req_road = np.where(end_dist < 28.0, req_road_end, req_road_mid)
        req_water = np.minimum(WANDER_WATER_CLEAR_MIN, np.maximum(0.2, d_water_base - 0.1))
        end0_wet = self.water_all is not None and self.water_all.distance(Point(seg_pts[0])) < 2.0
        end1_wet = self.water_all is not None and self.water_all.distance(Point(seg_pts[-1])) < 2.0
        end_balls = unary_union([Point(seg_pts[0]).buffer(0.5), Point(seg_pts[-1]).buffer(0.5)])
        c, n = self.c, self.n
        hd = getattr(self, "h_deck", None)
        H_grid = self.h_land if hd is None else hd
        sub_t = np.array([0.0, 0.25, 0.5, 0.75])[:, None]
        step_ds = L / float(n_steps)
        max_dsc = max(0.04, 0.24 * step_ds / max(amp0, 1.0))
        min_sc_pos = min(0.12, 1.35 / max(amp0, 1.0))

        def _slew_smooth(sc_in, sc_lim, n_box=3):
            s_ = sc_in.copy()
            for idx_s in range(1, m_int):
                if s_[idx_s] > s_[idx_s - 1] + max_dsc:
                    s_[idx_s] = s_[idx_s - 1] + max_dsc
            for idx_s in range(m_int - 2, -1, -1):
                if s_[idx_s] > s_[idx_s + 1] + max_dsc:
                    s_[idx_s] = s_[idx_s + 1] + max_dsc
            sp = np.concatenate([[s_[0]], s_, [s_[-1]]])
            s_ = np.minimum(sp[:-2], np.minimum(sp[1:-1], sp[2:]))
            for _ in range(n_box):
                p_ = np.concatenate([[s_[0]], s_, [s_[-1]]])
                s_ = np.minimum(sc_lim, 0.25 * p_[:-2] + 0.5 * p_[1:-1] + 0.25 * p_[2:])
            return s_

        def _point_ok(q, idx=None):
            re = req_edge if idx is None else req_edge[idx]
            rw = req_water if idx is None else req_water[idx]
            rr = req_road if idx is None else req_road[idx]
            q_edge = np.minimum(np.minimum(q[:, 0], self.size - q[:, 0]),
                                np.minimum(q[:, 1], self.size - q[:, 1]))
            ok = q_edge >= re
            ii_q = np.clip(np.rint(q[:, 1] / c).astype(int), 0, n - 1)
            jj_q = np.clip(np.rint(q[:, 0] / c).astype(int), 0, n - 1)
            ok &= ~self.wet[ii_q, jj_q] & ~self.scarp[ii_q, jj_q] & ~self.unbuild[ii_q, jj_q]
            if wall_keepout is not None:
                ok &= ~shapely.contains_xy(wall_keepout, q[:, 0], q[:, 1])
            if self.scarp_poly is not None:
                ok &= ~shapely.contains_xy(self.scarp_poly, q[:, 0], q[:, 1])
            if not ok.any():
                return ok
            sub = np.flatnonzero(ok)
            q_pts = shapely.points(q[sub])
            if self.water_all is not None:
                ok_w = shapely.distance(self.water_all, q_pts) >= rw[sub]
                ok[sub] &= ok_w
                if not ok.any():
                    return ok
                sub = np.flatnonzero(ok)
                q_pts = shapely.points(q[sub])
            if other_union is not None:
                ok[sub] &= shapely.distance(other_union, q_pts) >= rr[sub]
            return ok

        def _try_mode(nb, want_sign, one_sided=False):
            prof = _make_profile(nb, one_sided=one_sided)
            if prof is None:
                return None, 0.0, 0.0, False
            sign = want_sign * (-1.0 if (not one_sided and sign_at_end == 1 and (nb % 2 == 0)) else 1.0)
            p_int = prof[1:-1]
            still_ok = np.ones(m_int, dtype=bool)
            sc_best = np.zeros(m_int, dtype=float)
            for sc in (0.05, 0.08, 0.12, 0.18, 0.28, 0.42, 0.60, 0.80, 1.0):
                alive = np.flatnonzero(still_ok)
                if not alive.size:
                    break
                q = int_base[alive] + nrm[1:-1][alive] * (sc * sign * amp0 * p_int[alive])[:, None]
                still_ok[alive] &= _point_ok(q, alive)
                if not still_ok.any():
                    break
                sc_best = np.where(still_ok, sc, sc_best)
            if end0_wet:
                sc_best[0] = 0.0
            if end1_wet:
                sc_best[-1] = 0.0
            if float(np.max(sc_best)) * amp0 < 1.35:
                return None, 0.0, 0.0, False
            sc_s = _slew_smooth(sc_best, sc_best, n_box=3)
            lobe_blocked = False
            if nb >= 2 and m_int >= 2 * nb:
                lobe_maxes = [float(np.max(sc_s[(k_l * m_int) // nb:((k_l + 1) * m_int) // nb]))
                              for k_l in range(nb)]
                lobe_blocked = min(lobe_maxes) < 0.35
            best_m = None
            for mult in (1.0, 0.8, 0.6, 0.45):
                sc_cap = sc_best.copy()
                sc_loc = sc_s.copy()
                cand_raw = None
                moved_v = None
                seg_moved = None
                off = None
                bad_seg = None
                for _g_it in range(5):
                    off = mult * sc_loc * sign * amp0 * p_int
                    if float(np.max(np.abs(off))) < 1.35:
                        cand_raw = None
                        break
                    cand_raw = np.empty_like(base_pts)
                    cand_raw[0] = seg_pts[0]
                    cand_raw[-1] = seg_pts[-1]
                    cand_raw[1:-1] = np.round(int_base + nrm[1:-1] * off[:, None], 2)
                    moved_v = np.hypot(cand_raw[:, 0] - base_pts[:, 0],
                                       cand_raw[:, 1] - base_pts[:, 1]) > 0.05
                    if not moved_v.any():
                        cand_raw = None
                        break
                    fine = (cand_raw[:-1, None, :] * (1.0 - sub_t)
                            + cand_raw[1:, None, :] * sub_t).reshape(-1, 2)
                    fine = np.vstack([fine, cand_raw[-1:]])
                    seg_moved = moved_v[:-1] | moved_v[1:]
                    ii_f = np.clip(np.rint(fine[:, 1] / c).astype(int), 0, n - 1)
                    jj_f = np.clip(np.rint(fine[:, 0] / c).astype(int), 0, n - 1)
                    cell_bad_pt = (self.wet[ii_f, jj_f]
                                   | self.scarp[ii_f, jj_f]
                                   | self.unbuild[ii_f, jj_f])
                    seg_cell_bad = cell_bad_pt[:-1].reshape(n_steps, 4).any(axis=1) | cell_bad_pt[4::4]
                    hh = ndimage.map_coordinates(H_grid, [fine[:, 1] / c, fine[:, 0] / c],
                                                 order=1, mode="nearest")
                    df = np.diff(fine, axis=0)
                    lf = np.maximum(np.hypot(df[:, 0], df[:, 1]), 1e-6)
                    gf = np.abs(np.diff(hh)) / lf
                    bad_seg = seg_moved & (seg_cell_bad | (gf.reshape(n_steps, 4).max(axis=1) > PULL_MAX_GRADE))
                    if not bad_seg.any():
                        break
                    if _g_it < 4:
                        bad_int = bad_seg[:-1] | bad_seg[1:]
                        sc_cap[bad_int] *= 0.35
                        sc_cap[sc_cap < min_sc_pos] = 0.0
                        if float(np.max(sc_cap)) * amp0 < 1.35:
                            cand_raw = None
                            break
                        sc_loc = _slew_smooth(sc_cap, sc_cap, n_box=2)
                if cand_raw is None or bad_seg is None or bad_seg.any():
                    continue
                if not np.all((cand_raw[1:-1][moved_v[1:-1]] >= ROAD_EDGE_MIN)
                              & (cand_raw[1:-1][moved_v[1:-1]] <= self.size - ROAD_EDGE_MIN)):
                    continue
                d_step = np.hypot(*np.diff(cand_raw, axis=0).T)
                keep = np.concatenate([[True], d_step > 0.05])
                keep[-1] = True
                cand_pts = cand_raw[keep]
                if len(cand_pts) >= 3 and float(np.hypot(*(cand_pts[-1] - cand_pts[-2]))) <= 0.05:
                    cand_pts = np.vstack([cand_pts[:-2], cand_pts[-1:]])
                cand_pts[0] = seg_pts[0]
                cand_pts[-1] = seg_pts[-1]
                if len(cand_pts) < 3:
                    continue
                seg_v = np.diff(cand_pts, axis=0)
                seg_l = np.maximum(np.hypot(seg_v[:, 0], seg_v[:, 1]), 1e-6)
                u_v = seg_v / seg_l[:, None]
                if float(np.min(np.sum(u_v[:-1] * u_v[1:], axis=1))) < 0.906:
                    continue
                cand_ln = LineString(cand_pts)
                if not cand_ln.is_simple:
                    continue
                moved_runs = []
                k_r = 0
                while k_r < n_steps:
                    if not seg_moved[k_r]:
                        k_r += 1
                        continue
                    r_start = k_r
                    k_r += 1
                    while k_r < n_steps and seg_moved[k_r]:
                        k_r += 1
                    moved_runs.append(LineString(cand_raw[r_start:k_r + 1]))
                if not moved_runs:
                    continue
                moved_geom = moved_runs[0] if len(moved_runs) == 1 else MultiLineString(moved_runs)
                if self.water_all is not None and moved_geom.intersects(self.water_all):
                    continue
                if self.scarp_poly is not None and moved_geom.intersects(self.scarp_poly):
                    continue
                if wall_keepout is not None and moved_geom.intersects(wall_keepout):
                    continue
                mv_i = moved_v[1:-1]
                if mv_i.any():
                    c_moved_pts = shapely.points(cand_raw[1:-1][mv_i])
                    if self.water_all is not None:
                        if np.any(shapely.distance(self.water_all, c_moved_pts) < req_water[mv_i] - 0.05):
                            continue
                    if other_union is not None:
                        if np.any(shapely.distance(other_union, c_moved_pts) < req_road[mv_i] - 0.1):
                            continue
                        moved_inner = moved_geom.difference(end_balls)
                        if not moved_inner.is_empty and moved_inner.intersects(other_union):
                            continue
                score = float(np.mean(np.abs(off)))
                min_wdev = _min_window_chord_dev(cand_pts, win_chk)
                if min_wdev >= 1.50:
                    return cand_pts, score, min_wdev, lobe_blocked
                if best_m is None or min_wdev > best_m[2] + 1e-6 or (abs(min_wdev - best_m[2]) <= 1e-6 and score > best_m[1]):
                    best_m = (cand_pts, score, min_wdev, lobe_blocked)
            if best_m is not None:
                return best_m
            return None, 0.0, 0.0, lobe_blocked

        cands = []
        need_alt = False
        for sgn in (first_sign, -first_sign):
            c_pts, sc_val, mw_dev, l_blk = _try_mode(pref_bends, sgn)
            if l_blk or mw_dev < 1.50:
                need_alt = True
            if c_pts is not None:
                cands.append((mw_dev >= 1.50, not l_blk, min(mw_dev, 4.0), True, sgn == first_sign, sc_val, mw_dev, c_pts))
            if c_pts is not None and mw_dev >= 1.50 and not l_blk and sc_val >= 0.38 * amp0:
                return c_pts
        alt_bends = (pref_bends - 1) if pref_bends >= 2 else (2 if L >= 175.0 else None)
        if alt_bends is not None and (not any(c[0] and c[1] for c in cands) or need_alt):
            for sgn in (first_sign, -first_sign):
                c_pts, sc_val, mw_dev, l_blk = _try_mode(alt_bends, sgn)
                if c_pts is not None:
                    cands.append((mw_dev >= 1.50, not l_blk, min(mw_dev, 4.0), False, sgn == first_sign, sc_val, mw_dev, c_pts))
        if L >= 200.0 and not any(c[0] for c in cands):
            nb_one = max(2, pref_bends)
            for sgn in (first_sign, -first_sign):
                c_pts, sc_val, mw_dev, l_blk = _try_mode(nb_one, sgn, one_sided=True)
                if c_pts is not None:
                    cands.append((mw_dev >= 1.50, not l_blk, min(mw_dev, 4.0), False, sgn == first_sign, sc_val, mw_dev, c_pts))

        best_pts, best_mw = None, 0.0
        if cands:
            cands.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[5], item[4]), reverse=True)
            best_mw = cands[0][6]
            best_pts = cands[0][7]

        # If part of a stretch is hemmed on both sides while a clear pocket (> 80 m) remains,
        # wander the clear sub-stretch(es) rather than vanishing or leaving a straight stretch.
        sub_min_len = 80.0
        if not _sub_pass and L > 160.0 and best_mw < 1.50:
            if not is_hemmed_causeway(LineString(seg_pts), self.size, water=self.water_all,
                                      wall_keepout=wall_keepout, other_roads=other_union,
                                      scarp=self.scarp_poly, road_clear=road_clear):
                room_pos = _point_ok(int_base + nrm[1:-1] * WANDER_CAUSEWAY_MAX_ROOM)
                room_neg = _point_ok(int_base - nrm[1:-1] * WANDER_CAUSEWAY_MAX_ROOM)
                if end0_wet:
                    room_pos[0] = False
                    room_neg[0] = False
                if end1_wet:
                    room_pos[-1] = False
                    room_neg[-1] = False
                has_room = room_pos | room_neg
                runs = []
                idx_r = 0
                while idx_r < m_int:
                    if not has_room[idx_r]:
                        idx_r += 1
                        continue
                    r0 = idx_r
                    cur_sign_only = (1 if (room_pos[idx_r] and not room_neg[idx_r])
                                     else (-1 if (room_neg[idx_r] and not room_pos[idx_r]) else 0))
                    flipped = False
                    idx_r += 1
                    while idx_r < m_int and has_room[idx_r]:
                        s_only = (1 if (room_pos[idx_r] and not room_neg[idx_r])
                                  else (-1 if (room_neg[idx_r] and not room_pos[idx_r]) else 0))
                        if (cur_sign_only != 0 and s_only == -cur_sign_only
                                and (ss[idx_r + 1] - ss[r0]) > sub_min_len):
                            flipped = True
                            break
                        if cur_sign_only == 0 and s_only != 0:
                            cur_sign_only = s_only
                        idx_r += 1
                    r1 = idx_r - 1
                    if flipped:
                        idx_r += 1
                    i_a, i_b = r0, r1 + 2
                    if float(ss[i_b] - ss[i_a]) > sub_min_len:
                        sh = float(cur_sign_only) if cur_sign_only != 0 else first_sign
                        runs.append((i_a, i_b, sh))
                if runs:
                    seg_chunks = []
                    cursor = 0
                    did_sub = False
                    for i_a, i_b, sh in runs:
                        if i_a < cursor:
                            continue
                        if i_a > cursor:
                            seg_chunks.append(base_pts[cursor:i_a + 1])
                        sub_b = base_pts[i_a:i_b + 1]
                        other_parts = [other_union] if other_union is not None else []
                        if seg_chunks:
                            pref_arr = (seg_chunks[0] if len(seg_chunks) == 1
                                        else np.vstack([seg_chunks[0]] + [ch[1:] for ch in seg_chunks[1:]]))
                            if len(pref_arr) >= 2 and _Line(pref_arr).L > 1.0:
                                other_parts.append(LineString(pref_arr))
                        if i_b < n_steps and float(ss[-1] - ss[i_b]) > 1.0:
                            other_parts.append(LineString(base_pts[i_b:]))
                        sub_other = unary_union(other_parts) if other_parts else None
                        sub_d = self._wander_stretch(
                            sub_b, sub_other, wall_keepout,
                            min_len=sub_min_len, sign_hint=sh, _sub_pass=True)
                        if sub_d is not None:
                            seg_chunks.append(sub_d)
                            did_sub = True
                        else:
                            seg_chunks.append(sub_b)
                        cursor = i_b
                    if cursor < n_steps:
                        seg_chunks.append(base_pts[cursor:])
                    if did_sub and seg_chunks:
                        comp_pts = (seg_chunks[0].copy() if len(seg_chunks) == 1
                                    else np.vstack([seg_chunks[0]] + [ch[1:] for ch in seg_chunks[1:]]))
                        comp_pts[0] = seg_pts[0]
                        comp_pts[-1] = seg_pts[-1]
                        if LineString(comp_pts).is_simple:
                            comp_mw = _min_window_chord_dev(comp_pts, win_chk)
                            if best_pts is None or comp_mw > best_mw + 0.05:
                                best_pts = comp_pts
        return best_pts

    def net_dist(self):
        """Network distance of every node from the nucleus."""
        adj = {}
        for k, w in enumerate(self.ways):
            adj.setdefault(w["u"], []).append((w["v"], w["L"]))
            adj.setdefault(w["v"], []).append((w["u"], w["L"]))
        # the nucleus' way
        Np = Point(self.N)
        best = None
        for k, w in enumerate(self.ways):
            if w["type"] in CROSSING_TYPES:
                continue
            d = LineString(w["pts"]).distance(Np)
            if best is None or d < best[0]:
                best = (d, k)
        dist = {}
        pq = []
        self._nuc_way = None
        if best is not None:
            w = self.ways[best[1]]
            s = LineString(w["pts"]).project(Np)
            heapq.heappush(pq, (s + best[0], w["u"]))
            heapq.heappush(pq, (w["L"] - s + best[0], w["v"]))
            self._nuc_way = (best[1], float(s), float(best[0]))
        while pq:
            d, u = heapq.heappop(pq)
            if u in dist:
                continue
            dist[u] = d
            for v, L in adj.get(u, []):
                if v not in dist:
                    heapq.heappush(pq, (d + L, v))
        self.ndist = dist

    # ------------------------------------------------------------------------------------
    # 5/6. PLOTS AND LANDMARKS
    # ------------------------------------------------------------------------------------
    def obstacles(self):
        parts = []
        for w in self.ways:
            hw = ROAD_HW.get(w["type"], 3.0)
            if w["type"] in CROSSING_TYPES:
                hw = 4.0
            parts.append(LineString(w["pts"]).buffer(hw, cap_style=1))
        if self.wall is not None:
            parts.append(self.wall["geom"].buffer(5.0))
        if self.market:
            parts.append(self.market["poly"])
        for g in self.greens:
            if g["kind"] == "green":
                parts.append(g["poly"])
        if self.castle:
            if self.castle.get("forecourt") is None:
                parts.append(self.castle.get("keepout", self.castle["poly"]).buffer(4.0))
            else:
                # (PLAN_FIT D3) a fitted castle: a full 4 m (+ the 0.3 m _free inset and the arcs' chords), and
                # no plot before its gate
                parts += [self.castle["keepout"].buffer(4.5), self.castle["forecourt"]]
                if self.castle.get("green") is not None:
                    parts.append(self.castle["green"])       # (PLAN_CT CT-5, D8: the castle's green)
        if self.scarp_poly is not None:
            parts.append(self.scarp_poly)        # PLAN_C C3: nothing stands on a scarp, no yard runs onto one
        # (fix round C, N6: the parts but the water kept, for the quay buildings on the waterline)
        self._static_parts = list(parts)
        self._static_q = None
        if self.water_all is not None:
            parts.append(self.water_all.buffer(3.5))
        st = unary_union(parts)
        shapely.prepare(st)
        self.static = st
        self.road_union = unary_union([LineString(w["pts"]) for w in self.ways])
        self.grid_hash = {}
        self.plots = []
        self.buildings = []
        self._plot_rev = 0
        self._plot_tree_cache = {}

    def _hash_keys(self, poly):
        x0, z0, x1, z1 = poly.bounds
        g = 40.0
        for i in range(int(x0 // g), int(x1 // g) + 1):
            for j in range(int(z0 // g), int(z1 // g) + 1):
                yield (i, j)

    def _free(self, poly, ignore=None, allow_spare=False, static=None):
        if not self.inner_box.contains(poly):
            return False
        t = _inset(poly, 0.3)
        if (self.static if static is None else static).intersects(t):
            return False
        seen = set()
        for k in self._hash_keys(t):
            for idx in self.grid_hash.get(k, ()):
                if idx in seen or idx == ignore:
                    continue
                seen.add(idx)
                p = self.plots[idx]
                if p.get("dead") or (allow_spare and self._is_spare_plot(p)):
                    continue
                if p["poly"].intersects(t):
                    return False
        return True

    def _add_plot(self, poly, rec):
        idx = len(self.plots)
        rec["poly"] = poly
        self.plots.append(rec)
        for k in self._hash_keys(poly):
            self.grid_hash.setdefault(k, []).append(idx)
        self._plot_rev = getattr(self, "_plot_rev", 0) + 1
        return idx

    def frontage(self):
        """Anchors every 4 m along every frontage side: arrays for the landmark scoring."""
        rows = []
        for k, w in enumerate(self.ways):
            if w["type"] in CROSSING_TYPES:
                continue
            L = w["line"]
            sarr = np.arange(8.0, max(8.0, L.L - 8.0) + 0.01, 4.0)
            darr = self._way_d(k, sarr)
            if darr is None:
                continue
            hw = ROAD_HW.get(w["type"], 3.0)
            for s, d in zip(sarr, darr):
                p = L.pt(s)
                t = L.tan(s, 8.0)
                d = float(d)
                for sg in (1, -1):
                    rows.append((p[0], p[1], t[0], t[1], sg, k, s, d, hw))
        if not rows:
            self.anch = np.zeros((0, 9))
            return
        A = np.array(rows)
        self.anch = A
        xs, zs = A[:, 0], A[:, 1]
        pts = shapely.points(np.stack([xs, zs], axis=1))
        self.anch_wd = (shapely.distance(self.water_all, pts) if self.water_all is not None
                        else np.full(len(A), 1e4))
        self.anch_h = ndimage.map_coordinates(self.h, [zs / self.c, xs / self.c], order=1, mode="nearest")
        # how much frontage the place needs -> its reach
        need = 0.0
        for b in self.roster:
            if ROLE.get(b["sub"]) is None:
                need += 10.0 if self.kind != "Village" else 24.0
            elif ROLE.get(b["sub"]) != "market":
                need += 22.0
        need *= {"Village": 1.3, "Town": 1.22, "City": 1.14}[self.kind]
        order = np.argsort(A[:, 7])
        fill = np.array([{"kings_road": 0.5, "arterial": 0.5, "street": 0.45, "lane": 0.22,
                          "track": 0.45}.get(self.ways[int(k)]["type"], 0.3) for k in A[:, 5]])
        cum = np.cumsum(4.0 * fill[order])
        k = int(np.searchsorted(cum, need))
        self.Dt = float(A[order[min(k, len(A) - 1)], 7]) if len(A) else 150.0
        self.Dt = float(min(max(self.Dt, 70.0), 1.1 * self.R))

    def _special_cand(self, k, W, D, setback=0.0):
        A = self.anch
        x, z, tx, tz, sg, wk, s, d, hw = A[k]
        t = np.array([tx, tz])
        n = _perp(t) * sg
        p = np.array([x, z])
        front = p + n * (hw + 0.6 + setback)
        ctr = front + n * (D / 2.0)
        return _rect(ctr[0], ctr[1], W, D, _angle_for(t)), t, n, front

    def _landmark_fp_ok(self, fp, w_, l_):
        g_, sp_, sc_ = self._sample9(fp)
        on_scarp = bool(sc_ or (self.scarp_poly is not None and fp.intersection(self.scarp_poly).area > 0.0))
        lim = max(HOUSE_MAX_SPAN, LANDMARK_SPAN_GRADE * max(w_, l_))
        ok = (not on_scarp and round(g_, 3) <= HOUSE_MAX_GRADE and round(sp_, 2) <= lim)
        return ok, g_, sp_, lim

    def place_market(self, defer_on_fail=False):
        min_mw, min_ml = LANDMARK_MIN_DIMS["Market"]
        for b in self.roster:
            if b["sub"] != "Market":
                continue
            m = self.market
            if m is None or m["W"] + 1e-6 < min_mw + 1.0 or m["D"] + 1e-6 < min_ml + 1.0:
                if defer_on_fail:
                    self.deferred.append(b)
                else:
                    self.unplaced.append({"name": b["name"], "subcategory": "Market",
                                          "reason": "no room for a market place"})
                continue
            mnw, mxw, mnl, mxl, _ = _catalog("Market")
            w_ = max(min_mw, min(float(mxw), m["W"] - 4.0))
            l_ = max(min_ml, min(float(mxl), m["D"] - 4.0))
            ctr0 = np.asarray(m["centre"], dtype=float)
            tq = np.asarray(m["t"], dtype=float)
            nq = np.asarray(m["n"], dtype=float)
            ang = _angle_for(tq)
            fp0 = _rect(ctr0[0], ctr0[1], w_, l_, ang)
            ok0, _g0, _sp0, _lim0 = self._landmark_fp_ok(fp0, w_, l_)
            chosen = (ctr0, w_, l_) if ok0 else None
            if chosen is None:
                mp_in = m["poly"].buffer(-0.5)
                best = None
                for wc, lc in ((w_, l_), (min_mw, min_ml)):
                    for du in (0.0, -6.0, 6.0, -12.0, 12.0):
                        for dv in (0.0, -4.0, 4.0, -8.0, 8.0):
                            c_ = ctr0 + tq * du + nq * dv
                            fp = _rect(c_[0], c_[1], wc, lc, ang)
                            if not mp_in.contains(fp):
                                continue
                            ok_c, gc, spc, limc = self._landmark_fp_ok(fp, wc, lc)
                            if not ok_c:
                                continue
                            key = (gc, spc / max(1.0, limc), du * du + dv * dv)
                            if best is None or key < best[0]:
                                best = (key, (c_, wc, lc))
                if best is not None:
                    chosen = best[1]
            if chosen is None:
                if defer_on_fail:
                    self.deferred.append(b)
                else:
                    self.unplaced.append({"name": b["name"], "subcategory": "Market",
                                          "reason": "no off-scarp market site fits catalog minimum"})
                continue
            ctr, w_, l_ = chosen
            rec = self._brec(b, ctr, w_, l_, ang, -nq, "market")
            pidx = self._add_plot(m["poly"], {"kind": "market", "d": 0.0, "role": "market", "way": -1})
            rec["plot"] = pidx
            self.buildings.append(rec)
            self.plots[pidx]["building"] = len(self.buildings) - 1

    def _role_of(self, b):
        role = ROLE.get(b["sub"])
        if self.kind == "Village" and b["sub"] == "Tavern":
            role = "civic"
        if self.kind == "Village" and b["sub"] == "Granary":
            role = "fringe"
        return role

    def _market_net_dist(self, A, mk):
        """Network distance along `self.ways` from every frontage anchor in `A` to the market
        place (`mk` anchors at 0 m; seeded from the nearest way to `self.market` when `mk` is
        empty; falls back to nucleus distance `A[:, 7]` when no market place exists)."""
        if not self.market or len(A) == 0 or not self.ways:
            return A[:, 7].copy()
        adj = {}
        for k, w in enumerate(self.ways):
            adj.setdefault(w["u"], []).append((w["v"], w["L"]))
            adj.setdefault(w["v"], []).append((w["u"], w["L"]))
        pq = []
        mk_seeds = {}
        if mk.any():
            for idx in np.nonzero(mk)[0]:
                wk = int(A[idx, 5])
                s0 = float(A[idx, 6])
                w = self.ways[wk]
                mk_seeds.setdefault(wk, []).append((s0, 0.0))
                heapq.heappush(pq, (s0, w["u"]))
                heapq.heappush(pq, (w["L"] - s0, w["v"]))
        else:
            mp = self.market["poly"]
            mc = Point(self.market["centre"])
            best = None
            for k, w in enumerate(self.ways):
                if w["type"] in CROSSING_TYPES:
                    continue
                ln = LineString(w["pts"])
                d0 = float(ln.distance(mp))
                if d0 < 12.0:
                    s0 = float(ln.project(mc))
                    mk_seeds.setdefault(k, []).append((s0, d0))
                    heapq.heappush(pq, (s0 + d0, w["u"]))
                    heapq.heappush(pq, (w["L"] - s0 + d0, w["v"]))
                if best is None or d0 < best[0]:
                    best = (d0, k)
            if not pq and best is not None:
                d0, k = best
                w = self.ways[k]
                s0 = float(LineString(w["pts"]).project(mc))
                mk_seeds.setdefault(k, []).append((s0, d0))
                heapq.heappush(pq, (s0 + d0, w["u"]))
                heapq.heappush(pq, (w["L"] - s0 + d0, w["v"]))
        mdist = {}
        while pq:
            d, u = heapq.heappop(pq)
            if u in mdist:
                continue
            mdist[u] = d
            for v, L in adj.get(u, ()):
                if v not in mdist:
                    heapq.heappush(pq, (d + L, v))
        du_arr = np.array([mdist.get(w["u"], np.inf) for w in self.ways], dtype=float)
        dv_arr = np.array([mdist.get(w["v"], np.inf) for w in self.ways], dtype=float)
        wL_arr = np.array([w["L"] for w in self.ways], dtype=float)
        wk_arr = A[:, 5].astype(int)
        s_arr = A[:, 6]
        dm = np.minimum(du_arr[wk_arr] + s_arr, dv_arr[wk_arr] + (wL_arr[wk_arr] - s_arr))
        for wk, seeds in mk_seeds.items():
            mw = wk_arr == wk
            if not mw.any():
                continue
            sw = s_arr[mw]
            loc = np.min(np.stack([d0 + np.abs(sw - s0) for s0, d0 in seeds], axis=0), axis=0)
            dm[mw] = np.minimum(dm[mw], loc)
        dm[mk] = 0.0
        bad = ~np.isfinite(dm)
        if bad.any():
            pts_b = shapely.points(np.stack([A[bad, 0], A[bad, 1]], axis=1))
            dm[bad] = shapely.distance(self.market["poly"], pts_b)
        return dm

    def place_specials(self, phase="core"):
        """Landmarks. phase 'core' (before the rows): everything that belongs in or at the edge
        of the town; phase 'fringe' (after them): what stands beyond the last houses - the
        monastery, the hospital, the windmill, the woodmen, the masons - placed against the
        town's real reach rather than an estimate of it."""
        rng = self._r("specials" + ("" if phase == "core" else "_fringe"))
        if phase == "core":
            self.deferred = []
            self.place_market(defer_on_fail=True)
        A = self.anch
        if len(A) == 0:
            for b in self.roster:
                r_ = self._role_of(b)
                if r_ is not None and b["sub"] != "Market" and (r_ in FRINGE_ROLES) == (phase == "fringe"):
                    self.unplaced.append({"name": b["name"], "subcategory": b["sub"],
                                          "reason": "no street frontage"})
            if phase == "fringe":
                for b in getattr(self, "deferred", []):
                    self.unplaced.append({"name": b["name"], "subcategory": b["sub"],
                                          "reason": "no street frontage"})
            return
        Dt = self.Dt
        if phase == "fringe":
            ds = sorted(p["d"] for p in self.plots if p["kind"] == "row")
            if ds:
                Dt = max(60.0, ds[int(0.9 * (len(ds) - 1))])
        dn = A[:, 7] / Dt
        typ = np.array([self.ways[int(k)]["type"] for k in A[:, 5]])
        main = np.isin(typ, ("kings_road", "arterial"))
        if self.kind == "Village":
            main = np.isin(typ, ("street", "kings_road"))
        xs, zs = A[:, 0], A[:, 1]
        # market edge anchors (on the market loop)
        mk = np.zeros(len(A), dtype=bool)
        if self.market:
            mpts = shapely.points(np.stack([xs, zs], axis=1))
            mk = shapely.distance(self.market["poly"], mpts) < 9.0
        dm = self._market_net_dist(A, mk)
        dmn = dm / Dt
        gr = np.zeros(len(A), dtype=bool)
        if self.kind == "Village" and self.greens:
            gpts = shapely.points(np.stack([xs, zs], axis=1))
            gr = shapely.distance(self.greens[0]["poly"], gpts) < 12.0
        bear = (np.degrees(np.arctan2(xs - self.C[0], -(zs - self.C[1]))) % 360.0)
        downstream = np.zeros(len(A))
        if self.river:
            ln = LineString(self.river["line"])
            sp = shapely.line_locate_point(ln, shapely.points(np.stack([xs, zs], axis=1)))
            sN = ln.project(Point(self.N))
            downstream = (sp - sN) / max(1.0, self.Dt)
        gates = []
        if self.wall is not None:
            for w in self.ways:
                if w["type"] in ("kings_road", "arterial"):
                    x = LineString(w["pts"]).intersection(self.wall["geom"])
                    for g in getattr(x, "geoms", [x]):
                        if not g.is_empty and g.geom_type == "Point":
                            gates.append((g.x, g.y))
        gate_d = np.full(len(A), 1e4)
        for gx, gz in gates:
            gate_d = np.minimum(gate_d, np.hypot(xs - gx, zs - gz))
        entry_d = np.full(len(A), 1e4)
        for e in self.entries:
            pass
        placed_by_role = {}
        inside = np.ones(len(A), dtype=bool)
        wall_core = self._wall_core(self.wall["poly"]) if self.wall is not None else None
        wall_core_buf = wall_core.buffer(1.0) if wall_core is not None else None
        if self.wall is not None:
            inside = shapely.contains_xy(self.wall["poly"], xs, zs)
        hmax = float(A.shape[0] and np.max(self.anch_h))
        hmin = float(A.shape[0] and np.min(self.anch_h))
        wo_b = int(np.argmax(self.woods_oct)) * 45.0
        has_q = self.coastline is not None
        # each anchor's street front: an anchor whose front is already taken fits nothing
        nx_ = -A[:, 3] * A[:, 4]
        nz_ = A[:, 2] * A[:, 4]
        fx = xs + nx_ * (A[:, 8] + 2.0)
        fz = zs + nz_ * (A[:, 8] + 2.0)
        in_wall_front = (shapely.contains_xy(wall_core, fx, fz) if wall_core is not None
                         else np.ones(len(A), dtype=bool))
        anch_ok = ~shapely.contains_xy(self.static, fx, fz)
        anch_ok &= (fx > 6) & (fz > 6) & (fx < self.size - 6) & (fz < self.size - 6)
        anch_free = anch_ok.copy()           # ignoring spare plots (for deferred landmarks)
        for p in self.plots:
            if p.get("dead"):
                continue
            inside_p = shapely.contains_xy(p["poly"], fx, fz)
            anch_ok &= ~inside_p
            if not self._is_spare_plot(p):
                anch_free &= ~inside_p
        river_quay_low = None
        if (self.sea is None and self.river is not None and "levels" in self.river
                and (self.landform == "incised_loop" or getattr(self, "_gorge_quay_active", False))):
            anch_bh = self._river_bank_h_pts(xs, zs, use_land=True)
            front_bh = self._river_bank_h_pts(fx, fz, use_land=True)
            river_quay_low = ((anch_bh <= QUAY_MAX_BANK_H + 0.35)
                              & (front_bh <= QUAY_MAX_BANK_H + 0.35)
                              & (self.anch_wd <= 68.0))
        order_roles = ["cathedral", "church", "civic", "quay", "ferry", "mill", "downstream",
                       "gate", "entry", "chapel", "middle", "fringe", "windmill", "woods",
                       "quarry", "upland"]
        items = [b for b in self.roster if self._role_of(b) not in (None, "market")
                 and (self._role_of(b) in FRINGE_ROLES) == (phase == "fringe")]
        # (the user, 11-15, Morhall: a salt pan took the waterline before the pier and left it 30 m inland with no
        # way to the sea): among the waterside trades, those a boat must reach are seated first
        items.sort(key=lambda b: (order_roles.index(self._role_of(b)) if self._role_of(b) in order_roles else 99,
                                  0 if b["sub"] in BOAT_FIRST else 1))
        deferred_ids = set()
        if phase == "fringe":
            # landmarks the core could not seat come back now: they may take spare plots
            for b in getattr(self, "deferred", []):
                items.append(b)
                deferred_ids.add(b["i"])
        for b in items:
            role = self._role_of(b)
            sub = b["sub"]
            take_spare = b["i"] in deferred_ids
            if role == "cathedral" and getattr(self, "precinct", None) and not take_spare:
                if self._place_in_precinct(b, rng, defer_on_fail=True):
                    continue
            mnw, mxw, mnl, mxl, shape = _catalog(sub)
            if sub in LANDMARK_MIN_DIMS:
                min_w0, min_l0 = LANDMARK_MIN_DIMS[sub]
                mnw, mnl = max(float(mnw), min_w0), max(float(mnl), min_l0)
                mxw, mxl = max(float(mxw), mnw), max(float(mxl), mnl)
            big = self.kind == "City" and role in ("civic", "church")
            bw = rng.uniform((mnw + mxw) / 2 if big else mnw, mxw)
            bl = rng.uniform((mnl + mxl) / 2 if big else mnl, mxl)
            if bl < bw and role not in ("church", "cathedral", "chapel"):
                bw, bl = bl, bw
            sb, Wy, Dy = 0.0, bw + 2.0, bl + 6.0
            if role in ("church", "chapel", "cathedral"):
                side = max(bw, bl)
                Wy, Dy = side + (14 if role != "cathedral" else 30), side + (12 if role != "cathedral" else 30)
                sb = 0.0
            elif role == "entry":
                Wy, Dy = bw + 8.0, bl + 16.0
            elif role == "fringe" and sub == "Monastery":
                Wy, Dy = bw + 36.0, bl + 34.0
            elif role in ("woods", "quarry", "upland", "windmill", "fringe"):
                Wy, Dy = bw + 10.0, bl + 12.0
                sb = 3.0
            elif role == "mill":
                Wy, Dy = bw + 8.0, bl + 6.0
            elif role == "quay":
                Wy, Dy = bw + 3.0, bl + 3.0
            # score
            sc = np.zeros(len(A))
            wd = self.anch_wd
            if role in ("civic", "market"):
                if sub in HALL_SUBS:
                    # F3-B2: market frontage first, then inside-the-walls frontage by network
                    # distance to the market place (main street preferred), and only last outside.
                    sc_mk = dn - 0.5 + np.where(gr, -0.6, 0.0) + np.where(main, 0.0, 0.25)
                    sc_in = 100.0 + np.minimum(dmn, 200.0) + np.where(gr, -0.6, 0.0) + np.where(main, 0.0, 0.25)
                    sc_out = 500.0 + np.minimum(dmn, 200.0) + np.where(main, 0.0, 0.25)
                    sc = np.where(in_wall_front, np.where(mk, sc_mk, sc_in), sc_out)
                else:
                    sc = dn + np.where(mk, -0.5, 0.0) + np.where(gr, -0.6, 0.0) + np.where(main, 0.0, 0.25)
                    if self.wall is not None:
                        sc += np.where(inside, 0.0, 2.0)
            elif role in ("church", "chapel", "cathedral"):
                tgt = 0.12 if role != "chapel" else 0.5
                sc = np.abs(dn - tgt) + np.where(main, 0.12, 0.0) + np.where(gr, -0.4, 0.0)
                lp = getattr(self, "loop", None)
                if role != "chapel" and self.arch in ("river_loop", "loop_city") and lp:
                    # PLAN_C C4: a loop town's church stands toward the tip of the peninsula
                    tu = _unit(np.asarray(lp["centre"], dtype=float) - np.asarray(lp["neck"], dtype=float))
                    rr = max(1.0, lp["r"])
                    along = ((xs - lp["centre"][0]) * tu[0] + (zs - lp["centre"][1]) * tu[1]) / rr
                    on_pen = np.hypot(xs - lp["centre"][0], zs - lp["centre"][1]) < 0.95 * rr
                    sc = sc + np.where(on_pen, -0.5 * np.clip(along, 0.0, 1.0), 0.4)
                if role == "chapel":
                    sc += 0.6 * self._near_role(placed_by_role, ("church", "chapel", "cathedral"), xs, zs, 120)
                if self.wall is not None and role != "chapel":
                    sc += np.where(inside, 0.0, 1.0)
            elif role == "entry":
                tgt = 0.8 if self.kind != "Village" else 0.6
                sc = np.abs(dn - tgt) + np.where(main, 0.0, 0.6)
                sc += 0.8 * self._near_role(placed_by_role, ("entry",), xs, zs, 70)
                if self.wall is not None and sub in ("Inn", "Stables"):
                    sc += np.where(gate_d < 90, -0.3, 0.0)
            elif role == "mill":
                if self.river is None and self.streams is None:
                    sc = np.abs(dn - 1.0) + 0.3 * np.where(main, 0, 1)
                else:
                    sc = wd / 30.0 + np.where(wd > hw_of(A) + Dy + 18, 5.0, 0.0) - 0.4 * np.clip(downstream, -1, 1) + 0.3 * np.abs(dn - 0.7)
            elif role == "downstream":
                if self.river is not None:
                    sc = np.abs(dn - 0.85) + wd / 120.0 - 0.5 * np.clip(downstream, -1, 1.5)
                else:
                    sc = np.abs(dn - 1.0)
                sc += 0.5 * self._near_role(placed_by_role, ("downstream",), xs, zs, 40)
            elif role == "quay":
                if has_q or self.river is not None:
                    qpt = getattr(self, "_gorge_quay_pt", None)
                    if qpt is not None and sub not in ("Lighthouse", "Salt Pan"):
                        sc = wd / 25.0 + np.hypot(xs - qpt[0], zs - qpt[1]) / 60.0
                    else:
                        sc = wd / 25.0 + 0.2 * dn
                    if sub == "Lighthouse":
                        sc = wd / 25.0 - 0.6 * np.clip(dn, 0, 2)
                else:
                    sc = np.abs(dn - 1.1) + 0.5 * np.cos(np.radians(bear - (self.coast_bear_any() or 0)))
                    self._note_once("water trades placed at the edge toward the shore: no water on the plan")
                sc += 0.15 * self._near_role(placed_by_role, ("quay",), xs, zs, 30)
                if river_quay_low is not None and sub not in ("Lighthouse", "Salt Pan"):
                    sc = sc + np.where(river_quay_low, 0.0, 200.0)
            elif role == "ferry":
                X = self.crossing_site[0] if self.crossing_site is not None else self.N
                sc = np.hypot(xs - X[0], zs - X[1]) / 50.0
            elif role == "gate":
                if gates:
                    sc = gate_d / 60.0 + np.where(inside, 0.0, 0.6)
                else:
                    sc = np.abs(dn - 0.85) + np.where(main, 0, 0.5)
                sc += 0.5 * self._near_role(placed_by_role, ("gate",), xs, zs, 50)
            elif role == "middle":
                sc = (np.abs(dn - 0.5) + 0.3 * self._near_role(placed_by_role, ("middle",), xs, zs, 50)
                      + np.where(main, 0.45, 0.0) + np.where(mk, 0.6, 0.0))
            elif role == "fringe":
                tgt = 1.15 if sub in ("Monastery", "Infirmary", "Poorhouse") else 1.0
                sc = np.abs(dn - tgt) + 0.5 * self._near_role(placed_by_role, ("fringe",), xs, zs, 80)
                if self.wall is not None:
                    sc += np.where(inside, 1.5, 0.0)
            elif role == "windmill":
                sc = np.abs(dn - 1.05) - 1.2 * (self.anch_h - hmin) / max(1.0, hmax - hmin)
            elif role == "woods":
                sc = np.abs(dn - 1.1) + 0.6 * (1 - np.cos(np.radians(bear - wo_b)))
                sc += 0.3 * self._near_role(placed_by_role, ("woods",), xs, zs, 40)
            elif role == "quarry":
                mb = self.mtn[1] if self.mtn else wo_b + 180
                sc = np.abs(dn - 1.05) + 0.6 * (1 - np.cos(np.radians(bear - mb)))
                sc += 0.3 * self._near_role(placed_by_role, ("quarry",), xs, zs, 40)
            elif role == "upland":
                sc = np.abs(dn - 1.1) - 1.0 * (self.anch_h - hmin) / max(1.0, hmax - hmin)
            else:
                sc = np.abs(dn - 0.5)
            sc = sc + rng.random() * 1e-3
            order = np.argsort(sc)
            ok = False
            tries = 0
            variants = [(Wy, Dy, bw, bl, 1.0), (Wy, Dy, bw, bl, 0.8)]
            if role in ("civic", "market", "entry", "middle", "downstream", "gate", "fringe", "quay"):
                # the long side may front the street instead (a hall broadside to the market)
                variants.append((Dy - 6.0 + 2.0, Wy + 6.0 - 2.0, bl, bw, 1.0))
            if role in ("church", "chapel", "cathedral"):
                side = max(bw, bl)
                variants.append((side + 5.0, side + 5.0, bw, bl, 1.0))      # a tight churchyard
                variants.append((max(bw, bl) + 4.0, min(bw, bl) + 8.0, bw, bl, 1.0))
            else:
                variants.append((bw + 1.0, bl + 2.0, bw, bl, 1.0))          # no yard to speak of
                variants.append((bl + 1.0, bw + 2.0, bl, bw, 1.0))
            # passes: the free frontage; then (after the rows) spare plots too, at the catalogue's
            # smallest as a last resort - spare land is where a later hall would have gone
            base_passes = [False] if phase == "core" else ([True] if take_spare else [False, True])
            wall_on = wall_core is not None
            # fix round C (the user, N12: "wouldn't storehouses always be inside the walls? For the
            # sieges"): in a walled place the stores, the granary, the armoury and the bank are
            # sought INSIDE the enclosure first, on spare plots inside if need be; only then, as a
            # last resort, outside (validate_layout reports that)
            siege = wall_on and sub in SIEGE_STORES
            small = [(mnw + 1.0, mnl + 2.0, mnw, mnl, 1.0), (mnl + 1.0, mnw + 2.0, mnl, mnw, 1.0)]
            if role in ("church", "chapel", "cathedral"):
                small = [(mnl + 3.0, mnw + 3.0, mnw, mnl, 1.0), (mnl + 3.0, mnl + 3.0, mnw, mnl, 1.0)]
            if sub in HALL_SUBS:
                # F3-B2: try smaller yards (and catalog-legal smaller hall sizes, never below
                # BUILDING_CATALOG[sub] minimums) on the market before moving away from the market,
                # and inside the enclosure before any extramural suburb.
                cmin_w, cmin_l = float(mnw), float(mnl)
                mw, ml = 0.5 * (bw + cmin_w), 0.5 * (bl + cmin_l)
                hall_shrunk = [
                    (bw + 0.8, bl + 1.0, bw, bl, 1.0),
                    (bl + 0.8, bw + 1.0, bl, bw, 1.0),
                    (mw + 1.0, ml + 2.0, mw, ml, 1.0),
                    (ml + 1.0, mw + 2.0, ml, mw, 1.0),
                    (mw + 0.8, ml + 1.0, mw, ml, 1.0),
                    (ml + 0.8, mw + 1.0, ml, mw, 1.0),
                    (cmin_w + 2.0, cmin_l + 4.0, cmin_w, cmin_l, 1.0),
                    (cmin_l + 2.0, cmin_w + 4.0, cmin_l, cmin_w, 1.0),
                    (cmin_w + 1.0, cmin_l + 2.0, cmin_w, cmin_l, 1.0),
                    (cmin_l + 1.0, cmin_w + 2.0, cmin_l, cmin_w, 1.0),
                    (cmin_w + 0.8, cmin_l + 1.0, cmin_w, cmin_l, 1.0),
                    (cmin_l + 0.8, cmin_w + 1.0, cmin_l, cmin_w, 1.0),
                ]
                has_mk = bool(mk.any())
                passes = []
                if phase == "core":
                    if has_mk:
                        passes.append((False, wall_on, True, variants, 160))
                        passes.append((False, wall_on, True, hall_shrunk, 160))
                    passes.append((False, wall_on, False, variants, 1200))
                    passes.append((False, wall_on, False, hall_shrunk, 1200))
                else:
                    for p in base_passes:
                        cap_p = 160 if not p else (4000 if take_spare else 700)
                        if has_mk:
                            passes.append((p, wall_on, True, variants + hall_shrunk, cap_p))
                        passes.append((p, wall_on, False, variants + hall_shrunk, cap_p))
                    if wall_on:
                        for p in base_passes:
                            passes.append((p, False, False, variants + hall_shrunk, 4000 if p else 1200))
            elif wall_on and sub in MARKET_CIVIC_SUBS:
                # F3-B2: market-area civic landmarks (Guildhall, Bank, Prison, County Gaol) seek
                # inside-the-walls frontage first, without disturbing any that already fit Pass 1.
                cmin_w, cmin_l = float(mnw), float(mnl)
                civic_shrunk = [
                    (bw + 0.8, bl + 1.0, bw, bl, 1.0),
                    (bl + 0.8, bw + 1.0, bl, bw, 1.0),
                    (cmin_w + 1.0, cmin_l + 2.0, cmin_w, cmin_l, 1.0),
                    (cmin_l + 1.0, cmin_w + 2.0, cmin_l, cmin_w, 1.0),
                    (cmin_w + 0.8, cmin_l + 1.0, cmin_w, cmin_l, 1.0),
                    (cmin_l + 0.8, cmin_w + 1.0, cmin_l, cmin_w, 1.0),
                ]
                if phase == "core":
                    passes = [
                        (False, True, False, variants, 160),
                        (False, True, False, variants, 1200),
                        (False, True, False, civic_shrunk, 1200),
                    ]
                else:
                    passes = (
                        [(p, True, False, variants + (civic_shrunk if p else []),
                          160 if not p else (4000 if take_spare else 700)) for p in base_passes]
                        + [(p, False, False, variants + (civic_shrunk if p else []),
                            160 if not p else (4000 if take_spare else 700)) for p in base_passes]
                    )
            elif siege:
                passes = (
                    [(p, True, False, variants + (small if p else []),
                      160 if not p else (4000 if take_spare else 700)) for p in base_passes]
                    + ([(p, False, False, variants + (small if p else []),
                         160 if not p else (4000 if take_spare else 700)) for p in base_passes]
                       if phase == "fringe" else [])
                )
            elif (role == "quay" and sub not in ("Lighthouse", "Salt Pan")
                  and river_quay_low is not None and river_quay_low.any()):
                cmin_w, cmin_l = float(mnw), float(mnl)
                quay_shrunk = [
                    (bw + 0.8, bl + 1.0, bw, bl, 1.0),
                    (bl + 0.8, bw + 1.0, bl, bw, 1.0),
                    (cmin_w + 1.0, cmin_l + 2.0, cmin_w, cmin_l, 1.0),
                    (cmin_l + 1.0, cmin_w + 2.0, cmin_l, cmin_w, 1.0),
                    (cmin_w + 0.8, cmin_l + 1.0, cmin_w, cmin_l, 1.0),
                    (cmin_l + 0.8, cmin_w + 1.0, cmin_l, cmin_w, 1.0),
                ]
                if phase == "core":
                    passes = [
                        (False, False, False, variants, 400),
                        (False, False, False, quay_shrunk, 400),
                    ]
                else:
                    passes = [(p, False, False, variants + quay_shrunk,
                               400 if not p else 4000) for p in base_passes]
            else:
                passes = [(p, False, False, variants + (small if p else []),
                           160 if not p else (4000 if take_spare else 700)) for p in base_passes]
            low_quay_req = bool(role == "quay" and sub not in ("Lighthouse", "Salt Pan")
                                and river_quay_low is not None and river_quay_low.any())
            use_spare = False
            if role == "quay" and self.water_all is not None and (sub != "Salt Pan" or self.sea is not None):
                # fix round C (the user, N6: "shouldn't the docks almost be in the water?"): the
                # waterside trades stand ON the waterline, their back to the water, door to the
                # street - tried before any site set back from the bank. A Salt Pan (seawater led into
                # a shallow pan) only on the sea's shore, after the boat trades have had their pick
                got = None
                if sub != "Salt Pan":
                    got = self._place_waterfront(b, role, bw, bl, order, anch_free if phase == "fringe" else anch_ok)
                if got is None and getattr(self, "_gorge_quay_active", False) and sub != "Salt Pan":
                    got = self._place_waterfront(b, role, float(mnw), float(mnl), order,
                                                 anch_free if phase == "fringe" else anch_ok)
                if got is None and (sub in BOAT_FIRST or sub == "Salt Pan"):
                    got = self._place_shore(b, role, bw, bl)       # (no street along the water: on the bank)
                if got is not None:
                    k, poly, bld = got
                    ok = True
            for use_spare, inside_only, mk_only, vv, cand_cap in passes:
                if ok:
                    break
                mask = (anch_free if use_spare else anch_ok).copy()
                if inside_only:
                    mask &= in_wall_front
                if mk_only:
                    mask &= mk
                if low_quay_req:
                    mask &= river_quay_low
                # cheap prefilter: the smallest yard's middle must be free ground
                dmin = min(v[1] * v[4] for v in vv)
                cx = xs + nx_ * (A[:, 8] + 0.6 + dmin / 2.0)
                cz = zs + nz_ * (A[:, 8] + 0.6 + dmin / 2.0)
                mask &= ~shapely.contains_xy(self.static, cx, cz)
                # (fix round C: a landmark the core could not seat gets every candidate on its last
                # pass, not the first 700 by score - a full city centre left the City Hall unplaced)
                cand = order[mask[order]][:cand_cap]
                if len(cand) == 0:
                    continue
                # every variant at every candidate tested at once; then the first that holds its
                # building, in score order
                plot_tree = self._live_plot_tree(use_spare)
                good = np.stack([self._yards_free(cand, Wv, Dv * dscale, use_spare, tree=plot_tree)
                                 for Wv, Dv, bwv, blv, dscale in vv], axis=0)
                # PLAN_C C3: one slope measure for rows and landmarks. A landmark (church, hall)
                # wants LANDMARK_MAX_GRADE; the best site that only meets HOUSE_MAX_GRADE is kept
                # as the fallback, so a steep site never loses its church
                strict = role in ("church", "chapel", "cathedral", "civic", "market")
                fallback = None
                n_after = 0
                for ci in np.nonzero(good.any(axis=0))[0]:
                    if fallback is not None:
                        n_after += 1
                        if n_after > 16:
                            break
                    k = int(cand[ci])
                    if sub in HALL_SUBS and fallback is not None and dm[k] - dm[fallback[0]] > 35.0:
                        break
                    for vi in np.nonzero(good[:, ci])[0]:
                        Wv, Dv, bwv, blv, dscale = vv[int(vi)]
                        poly, t, n, front = self._special_cand(k, Wv, Dv * dscale)
                        if not self._free(poly, allow_spare=use_spare):
                            continue          # the vector test is a pre-filter; this one decides
                        gy_, _sp, scy = self._sample9(poly)
                        if scy or gy_ > YARD_MAX_GRADE:
                            continue
                        bld = self._special_building(b, role, poly, t, n, front, bwv, blv, Dv * dscale, sb)
                        if bld is None or bld["max_grade"] > HOUSE_MAX_GRADE or bld["h_span"] > span_limit(bld):
                            continue
                        if low_quay_req and float(self._river_bank_h_pts([bld["x"]], [bld["z"]])[0]) > QUAY_MAX_BANK_H:
                            continue
                        if inside_only and not wall_core_buf.contains(
                                _rect(bld["x"], bld["z"], bld["w"], bld["l"], bld["angle"])):
                            continue
                        if strict and bld["max_grade"] > LANDMARK_MAX_GRADE:
                            if fallback is None:
                                fallback = (k, poly, bld)
                            continue
                        ok = True
                        break
                    if ok:
                        break
                if not ok and fallback is not None:
                    k, poly, bld = fallback
                    ok = True
            if ok:
                if True:
                    if use_spare:
                        self._clear_spare(poly)
                    pidx = self._add_plot(poly, {"kind": "yard", "d": float(A[k, 7]), "role": role,
                                                 "way": int(A[k, 5])})
                    bld["plot"] = pidx
                    self.buildings.append(bld)
                    self.plots[pidx]["building"] = len(self.buildings) - 1
                    placed_by_role.setdefault(role, []).append((bld["x"], bld["z"]))
                    hit = shapely.contains_xy(poly, fx, fz)
                    anch_ok &= ~hit
                    anch_free &= ~hit
                    if role == "mill" and self.river is not None:
                        self._leat(bld)
            if not ok:
                if phase == "core":
                    self.deferred.append(b)
                else:
                    self.unplaced.append({"name": b["name"], "subcategory": sub,
                                          "reason": "no frontage site fits a %.0f x %.0f m yard" % (Wy, Dy)})

    def _place_waterfront(self, b, role, bw, bl, order, mask):
        """A quay building on the waterline (fix round C, N6): an anchor whose street runs along
        the water a building's depth (plus a few metres) off it; the yard runs from the street to
        the water's edge and the building stands at its back, touching the bank, its door on the
        street. On a gorge, only where the bank is low (a boat must reach it). None if no anchor
        fits."""
        A = self.anch
        wd = self.anch_wd
        hw = A[:, 8]
        Dy = wd - hw - 0.6 - 0.6
        bw_, bl_ = min(bw, bl), max(bw, bl)       # the long side along the water
        mxd = max(bw_, float(_catalog(b["sub"])[1]))   # (it may run deeper, to the catalogue's limit)
        sel = order[mask[order] & (Dy[order] >= bw_ + 1.0) & (Dy[order] <= mxd + 8.0)][:200]
        if not len(sel):
            return None
        sel = sel[np.argsort(A[sel, 7], kind="stable")]      # the nearest the town's heart first
        if getattr(self, "_static_q", None) is None:
            parts = list(self._static_parts) + [self.water_all.buffer(0.3)]
            self._static_q = unary_union(parts)
            shapely.prepare(self._static_q)
        # (the cheap tests first, for every candidate at once: the yard's back along the water)
        tx_, tz_, sg_a = A[sel, 2], A[sel, 3], A[sel, 4]
        nx_a, nz_a = -tz_ * sg_a, tx_ * sg_a
        dd = hw[sel] + 0.6 + Dy[sel]
        bx = A[sel, 0] + nx_a * dd
        bz = A[sel, 1] + nz_a * dd
        far = np.zeros(len(sel))
        for f_ in (-0.5, 0.0, 0.5):
            pts_ = shapely.points(np.stack([bx + tx_ * f_ * bl_, bz + tz_ * f_ * bl_], axis=1))
            far = np.maximum(far, shapely.distance(self.water_all, pts_))
        sel = sel[far <= 3.0][:60]
        for k in sel:
            k = int(k)
            D = float(Dy[k])
            bw_ = min(mxd, max(min(bw, bl), D - 6.0))
            yard, t, n, front = self._special_cand(k, bl_ + 2.0, D)
            if not self.inner_box.contains(yard) or self._static_q.intersects(_inset(yard, 0.3)):
                continue
            if not self._free(yard, allow_spare=False, static=self._static_q):
                continue
            ctr = front + n * (D - bw_ / 2.0 - 0.3)
            fp = _rect(ctr[0], ctr[1], bl_, bw_, _angle_for(t))
            back = [front + n * D + t * (sg_ * bl_ / 2.0) for sg_ in (-1.0, 0.0, 1.0)]
            if max(self.water_all.distance(Point(p_)) for p_ in back) > 3.0:
                continue                    # (the bank bends away: its back is not along the water)
            g, sp, sc = self._sample9(fp)
            if sc or g > HOUSE_MAX_GRADE or sp > max(HOUSE_MAX_SPAN, LANDMARK_SPAN_GRADE * bl_):
                continue
            if self.lvl is not None:
                i = min(max(int(round(ctr[1] / self.c)), 0), self.n - 1)
                j = min(max(int(round(ctr[0] / self.c)), 0), self.n - 1)
                lv = self.lvl[i, j]
                if np.isfinite(lv) and self.h_land[i, j] - lv > QUAY_MAX_BANK_H:
                    continue                # (high over a gorge: no boat reaches it)
            if (self.sea is None and self.river is not None and "levels" in self.river
                    and float(self._river_bank_h_pts([ctr[0]], [ctr[1]])[0]) > QUAY_MAX_BANK_H):
                continue
            bld = self._brec(b, ctr, bl_, bw_, _angle_for(t), -n, role)
            return k, yard, bld
        return None

    def _water_x(self):
        """layout_water() of the water the layout exports (cached): the water the client draws and the probes test."""
        if getattr(self, "_wx", None) is None:
            self._wx = layout_water({"water": self._water_out()}) or False
        return self._wx or None

    def _place_shore(self, b, role, bw, bl, routed=False):
        """A BOAT trade where no street runs along the water (the user, 11-15, Morhall: "How is the pier also not going
        into the water?? Boathouse also needs water access."): ON the waterline of a low, buildable bank near the
        streets, its back to the water as _place_waterfront seats it, its door turned inland, and one short straight
        lane from the door to the nearest street - the door spur spurs_and_trim lays, tested here with the same rules
        (no water, cliff, wall or building across it) and kept free meanwhile as part of the yard. `routed` (F3-E, the
        hillside fishing villages whose streets lie 100 m+ from the sea): the lane runs DOWN to the bank, straight
        where that holds a cart's grade, else as a serpentine, at most SHORE_ROUTE_MAX long; it is laid as a lane
        (spurs_and_trim) and kept free of buildings. None if no stretch of bank serves."""
        W = self._water_x()
        ru = self.road_union
        if W is None or ru is None or ru.is_empty:
            return None
        lanes = getattr(self, "_shore_lanes", [])
        if lanes:
            ru = unary_union([ru] + [LineString(l_) for l_ in lanes])   # (a later boat trade may join a shore lane)
        if getattr(self, "_static_q", None) is None:
            self._static_q = unary_union(list(self._static_parts) + [self.water_all.buffer(0.3)])
            shapely.prepare(self._static_q)
        bw_, bl_ = min(bw, bl), max(bw, bl)
        cands = []
        for ln in _lines_of(W.boundary.intersection(self.inner_box.buffer(-4.0))):
            for s in np.arange(2.0, ln.length - 2.0, SHORE_STEP):
                p = np.array(ln.interpolate(s).coords[0])
                t = _unit(np.array(ln.interpolate(s + 2.0).coords[0]) - np.array(ln.interpolate(s - 2.0).coords[0]))
                cands.append((p, t))
        if not cands:
            return None
        P = np.array([c[0] for c in cands])
        d_rd = shapely.distance(ru, shapely.points(P))
        sc = d_rd + 0.15 * np.hypot(P[:, 0] - self.N[0], P[:, 1] - self.N[1])
        A = self.anch
        n_route, tried = 0, []
        for ci in np.argsort(sc, kind="stable")[:SHORE_TRIES]:
            if d_rd[ci] > (SHORE_ROUTE_MAX if routed else SHORE_LANE_MAX) + bw_ or n_route >= SHORE_ROUTE_TRIES:
                break
            p, t = cands[int(ci)]
            n = _perp(t)
            if W.contains(Point(*(p + n * 2.0))):
                n = -n                                   # (n: inland)
            ang = _angle_for(t)
            ctr = p + n * (bw_ / 2.0 + 0.8)
            fp = _rect(ctr[0], ctr[1], bl_, bw_, ang)
            back = [p + t * (sg_ * bl_ / 2.0) for sg_ in (-1.0, 1.0)]
            if max(W.distance(Point(*q_)) for q_ in back) > 3.0 or W.intersects(fp):
                continue                                 # (the bank bends: its back is not along the water)
            yard = _rect(*(ctr + n * 1.0), bl_ + 2.0, bw_ + 2.0, ang)
            if not self._free(yard, allow_spare=False, static=self._static_q):
                continue
            g, sp, scy = self._sample9(fp)
            if scy or g > HOUSE_MAX_GRADE or sp > max(HOUSE_MAX_SPAN, LANDMARK_SPAN_GRADE * bl_):
                continue
            i = min(max(int(round(ctr[1] / self.c)), 0), self.n - 1)
            j = min(max(int(round(ctr[0] / self.c)), 0), self.n - 1)
            lv = self.lvl[i, j] if self.lvl is not None else np.nan
            if np.isfinite(lv):
                bank = float(self.h_land[i, j] - lv)
            elif self.sea is None and self.river is not None and "levels" in self.river:
                bank = float(self._river_bank_h_pts([ctr[0]], [ctr[1]])[0])
            else:
                bank = float(self.h_land[i, j])          # (the sea at 0)
            if bank > QUAY_MAX_BANK_H:
                continue                                 # (a high bank: no boat reaches it)
            bld = self._brec(b, ctr, bl_, bw_, ang, n, role)
            if bld["max_grade"] > HOUSE_MAX_GRADE or bld["h_span"] > span_limit(bld):
                continue
            dp = Point(bld["door_x"], bld["door_z"])
            if routed:
                if any(math.hypot(p[0] - t_[0], p[1] - t_[1]) < SHORE_ROUTE_SPACING for t_ in tried):
                    continue                             # (bank sites for a long lane: spread along the shore)
                tried.append(p)
                n_route += 1
                got_l = self._shore_lane(dp, fp, ru)
                if got_l is None:
                    continue
                lane, q, strip = got_l
                # F3-E: the long lane is kept free of buildings as the streets are (not a part of the yard)
                self._shore_lanes = lanes + [np.array(lane.coords)]
                self._static_parts.append(strip)
                self._static_q = None
                self.static = unary_union([self.static, strip])
                shapely.prepare(self.static)
            else:
                q = min((o.interpolate(o.project(dp)) for o in _lines_of(ru)), key=dp.distance)
                lane = LineString([dp, q])
                if lane.length > SHORE_LANE_MAX or not self._shore_lane_ok(lane, fp):
                    continue
            if not routed and lane.length > 9.0:
                # the lane's strip, short of the street's own margin (ROAD_HW <= 6 m), joins the yard
                strip = LineString([dp, lane.interpolate(lane.length - 7.5)]).buffer(1.3, cap_style=2)
                if not self._free(strip, allow_spare=False, static=self._static_q):
                    continue
                yard = yard.union(strip)
                if yard.geom_type != "Polygon":
                    continue
            k = int(np.argmin(np.hypot(A[:, 0] - q.x, A[:, 1] - q.y)))
            return k, yard, bld
        if not routed:
            got = self._place_shore(b, role, bw, bl, True)
            if got is None:
                self._note_once("%s: no lane down to the water within %.0f m (F3-E)" % (b["sub"], SHORE_ROUTE_MAX))
            return got
        return None

    def _shore_lane_ok(self, lane, fp):
        """A boat trade's lane crosses neither its own building, the water, the scarp nor the town wall."""
        return not (lane.crosses(fp.buffer(-0.2)) or lane.intersects(self.water_all)
                    or (self.scarp_poly is not None and lane.intersects(self.scarp_poly))
                    or (self.wall is not None and lane.intersects(self.wall["geom"])))

    def _shore_lane(self, dp, fp, ru):
        """F3-E: a lane from a boat trade's door on the bank up to a street (its nearest points, SHORE_ROUTE_SPACING
        apart, nearest first) - straight where that holds a cart's grade (over CLIFF_WIN), else a serpentine
        (`_serpentine`, off the scarp), at most SHORE_ROUTE_MAX long, crossing no road on its way and its strip free
        of buildings. (lane, street point, strip) or None."""
        a = np.array([dp.x, dp.y])
        qs = []
        for o in _lines_of(ru):
            for t_ in np.arange(0.0, o.length + 1e-6, 5.0):
                qq = o.interpolate(t_)
                qs.append((dp.distance(qq), qq))
        qs.sort(key=lambda e: e[0])
        tried = []
        hd = getattr(self, "h_deck", None)
        for L, q in qs:
            if L > SHORE_ROUTE_MAX or len(tried) >= 3:
                break
            if L < 1.0 or any(q.distance(t_) < SHORE_ROUTE_SPACING for t_ in tried):
                continue
            tried.append(q)
            b_ = np.array([q.x, q.y])
            pts = a + np.linspace(0.0, 1.0, max(2, int(L / 2.0)) + 1)[:, None] * (b_ - a)
            hq = ndimage.map_coordinates(self.h_land if hd is None else hd, [pts[:, 1] / self.c, pts[:, 0] / self.c],
                                         order=1, mode="nearest")
            k = max(1, int(round(CLIFF_WIN / (L / (len(pts) - 1)))))
            if len(hq) <= k or float(np.max(np.abs(hq[k:] - hq[:-k]))) <= ROAD_CART_GRADE * CLIFF_WIN:
                lane = LineString([a, b_])
            elif abs(float(hq[-1] - hq[0])) / SERP_LEG_GRADE > SHORE_ROUTE_MAX:
                continue             # (no lane at a cart's grade climbs that high within SHORE_ROUTE_MAX)
            else:
                got = self._serpentine(a, b_, ROAD_HW["lane"], False)
                if got is None:
                    continue
                lane = LineString(got[0])
            if (lane.length > SHORE_ROUTE_MAX or not lane.is_simple or not self._dry_ok(np.array(lane.coords))
                    or substring(lane, 0.0, lane.length - 1.5).intersects(ru) or not self._shore_lane_ok(lane, fp)):
                continue
            # (where it joins the street it runs within the street's margin: not tested there)
            strip = substring(lane, 0.0, lane.length - 7.5).buffer(ROAD_HW["lane"], cap_style=2)
            rest = strip.difference(fp.buffer(2.0)).difference(ru.buffer(7.0))
            if all(self._free(g_, allow_spare=False, static=self._static_q) for g_ in getattr(rest, "geoms", [rest])
                   if g_.geom_type == "Polygon" and g_.area > 1.0):
                return lane, q, strip
        return None

    def waterside_decks(self):
        """The last step of the plan: a Fishing Pier gets its JETTY and a Boathouse its SLIP (the user, 11-15, Morhall:
        "How is the pier also not going into the water?? Boathouse also needs water access."). From the footprint's
        nearest point to the water (within DECK_MAX_GAP, across a beach if need be) a deck runs out over the water,
        the longest length whose far end lies WATERSIDE_END_IN inside it and which crosses no other building. A
        layout feature, not a building: nothing new stands in the water, the building keeps its street door."""
        W = self._water_x()      # (the exported water: what the client draws and the probe tests)
        if W is None:
            return
        from shapely.ops import nearest_points
        others = [(i, footprint(bd)) for i, bd in enumerate(self.buildings)]
        for i, bd in enumerate(self.buildings):
            sub = bd.get("name")
            kind = "jetty" if sub == "Fishing Pier" else ("slip" if sub == "Boathouse" else None)
            if kind is None or bd.get("plot_state") != "built":
                continue
            fp = others[i][1]
            pb, pw = nearest_points(fp, W)
            gap = pb.distance(pw)
            if gap > DECK_MAX_GAP:
                self.notes.append("%s: water too far for a %s" % (sub, kind))
                continue
            d = np.array([pw.x - pb.x, pw.y - pb.y])
            if np.hypot(*d) < 0.5:
                d = np.array([pw.x - fp.centroid.x, pw.y - fp.centroid.y])
            nrm = float(np.hypot(*d))
            if nrm < 1e-6:
                continue
            n = d / nrm
            t = np.array([-n[1], n[0]])
            bm = np.array([pb.x, pb.y])
            lens, wid = (JETTY_LENS, JETTY_W) if kind == "jetty" else (SLIP_LENS, SLIP_W)
            done = False
            # straight out first; then along the water-facing side and turned toward the water, so a neighbour on
            # the shore (a salt pan) does not leave a pier without its jetty
            half = 0.5 * min(float(bd["w"]), float(bd["l"]))
            for shift, turn in DECK_TRIES:
                if done:
                    break
                c_, s_ = math.cos(math.radians(turn)), math.sin(math.radians(turn))
                nn = np.array([n[0] * c_ - n[1] * s_, n[0] * s_ + n[1] * c_])
                tt = np.array([-nn[1], nn[0]])
                b0 = bm + t * (shift * half)
                if fp.contains(Point(*(b0 + nn * 0.5))):
                    continue                    # (turned back into its own building)
                g0 = float(Point(*b0).distance(W))
                for over in lens:
                    L = g0 + over
                    ctr = b0 + nn * (L / 2.0 - WATERSIDE_LAND)
                    poly = Polygon(_rect(ctr[0], ctr[1], wid, L, _angle_for(tt)))
                    far = Point(*(b0 + nn * (L - WATERSIDE_LAND)))
                    if not W.contains(far) or W.boundary.distance(far) < WATERSIDE_END_IN:
                        continue
                    if any(j != i and fo.intersects(poly) for j, fo in others):
                        continue
                    self.features.append({"kind": kind, "for": sub,
                                          "poly": [[round(float(x), 2), round(float(z), 2)]
                                                   for x, z in poly.exterior.coords[:-1]]})
                    done = True
                    break
            if not done:
                self.notes.append("%s: no %s fits the bank here" % (sub, kind))

    def _live_plot_tree(self, allow_spare):
        rev = getattr(self, "_plot_rev", len(self.plots))
        cache = getattr(self, "_plot_tree_cache", None)
        if cache is None:
            cache = {}
            self._plot_tree_cache = cache
        key = (rev, bool(allow_spare))
        if key not in cache:
            if cache and next(iter(cache))[0] != rev:
                cache.clear()
            live = [p["poly"] for p in self.plots
                    if not p.get("dead") and not (allow_spare and self._is_spare_plot(p))]
            cache[key] = shapely.STRtree(live) if live else False
        val = cache[key]
        return None if val is False else val

    def _yards_free(self, cand, W, D, allow_spare, tree=None):
        """For anchors `cand`, is the W x D yard at each (pulled in 0.35 m) clear of the static
        obstacles, the map's edge and the plots already laid? Vectorised pre-filter."""
        A = self.anch
        x, z, tx, tz, sg, hw = A[cand, 0], A[cand, 1], A[cand, 2], A[cand, 3], A[cand, 4], A[cand, 8]
        nx, nz = -tz * sg, tx * sg
        f0 = hw + 0.6 + 0.35
        f1 = hw + 0.6 + D - 0.35
        h = W / 2.0 - 0.35
        cs = np.empty((len(cand), 5, 2))
        for j, (u, v) in enumerate(((-h, f0), (h, f0), (h, f1), (-h, f1), (-h, f0))):
            cs[:, j, 0] = x + tx * u + nx * v
            cs[:, j, 1] = z + tz * u + nz * v
        inb = ((cs[:, :, 0].min(axis=1) > 3.0) & (cs[:, :, 1].min(axis=1) > 3.0)
               & (cs[:, :, 0].max(axis=1) < self.size - 3.0) & (cs[:, :, 1].max(axis=1) < self.size - 3.0))
        # (round C: the yard's corners and middle on gentle enough ground, by index lookups - a
        # cheap cut before the exact tests, which a steep site otherwise ran thousands of times)
        n1, c = self.n - 1, self.c
        px = np.concatenate([cs[:, :4, 0], cs[:, :4, 0].mean(axis=1, keepdims=True)], axis=1)
        pz = np.concatenate([cs[:, :4, 1], cs[:, :4, 1].mean(axis=1, keepdims=True)], axis=1)
        ii = np.clip(np.rint(pz / c).astype(int), 0, n1)
        jj = np.clip(np.rint(px / c).astype(int), 0, n1)
        gg = self.grade_land[ii, jj]
        gentle = (gg.max(axis=1) <= YARD_MAX_GRADE) & (gg[:, 4] <= HOUSE_MAX_GRADE) & ~self.scarp[ii, jj].any(axis=1)
        polys = shapely.polygons(cs)
        ok = inb & gentle
        ok[ok] = ~shapely.intersects(self.static, polys[ok])
        if ok.any():
            if tree is None:
                tree = self._live_plot_tree(allow_spare)
            if tree is not None:
                hit = tree.query(polys, predicate="intersects")
                if hit.size:
                    ok[np.unique(hit[0])] = False
        return ok

    def _is_spare_plot(self, p):
        bi = p.get("building")
        return (p.get("kind") == "row" and bi is not None
                and self.buildings[bi]["plot_state"] == "spare")

    def _clear_spare(self, poly):
        """A landmark built on spare plots: those plots (and their would-be houses) go."""
        t = _inset(poly, 0.3)
        cleared = False
        for k in self._hash_keys(t):
            for idx in self.grid_hash.get(k, ()):
                p = self.plots[idx]
                if not p.get("dead") and self._is_spare_plot(p) and p["poly"].intersects(t):
                    p["dead"] = True
                    self.buildings[p["building"]]["dead"] = True
                    cleared = True
        if cleared:
            self._plot_rev = getattr(self, "_plot_rev", 0) + 1

    def coast_bear_any(self):
        co = self.st.get("coast")
        return float(co["bearing_deg"]) if isinstance(co, dict) and co.get("bearing_deg") is not None else None

    def _note_once(self, s):
        if s not in self.notes:
            self.notes.append(s)

    @staticmethod
    def _near_role(placed, roles, xs, zs, rad):
        out = np.zeros(len(xs))
        for r in roles:
            for (x, z) in placed.get(r, []):
                out += (np.hypot(xs - x, zs - z) < rad).astype(float)
        return out

    def _special_building(self, b, role, yard, t, n, front, bw, bl, Dy, sb):
        sub = b["sub"]
        if role in ("church", "chapel", "cathedral"):
            # the church stands east-west in its yard (altar to the east)
            cyard = np.array(yard.centroid.coords[0])
            ctr = front + n * (Dy / 2.0)
            ang = 90.0       # length l runs along (sin a, cos a) = (1, 0): east-west
            w_, l_ = min(bw, bl), max(bw, bl)
            poly = _rect(ctr[0], ctr[1], w_, l_, ang)
            if not _inside(poly, _inset(yard, 1.0)):
                ang = _angle_for(t)
                poly = _rect(ctr[0], ctr[1], l_, w_, ang)
                w_, l_ = l_, w_
                if not _inside(poly, _inset(yard, 0.5)):
                    return None
            # the door on the face that looks to the street (_brec turns the church by the
            # quarter turns that make that face its -l/2 front; the footprint stays put)
            return self._brec(b, ctr, w_, l_, ang, -n, role)
        ctr = front + n * (sb + bl / 2.0)
        ang = _angle_for(t)
        poly = _rect(ctr[0], ctr[1], bw, bl, ang)
        if not _inside(poly, yard):
            return None
        return self._brec(b, ctr, bw, bl, ang, -n, role)

    def _door_toward(self, poly, pt):
        ext = poly.exterior
        q = ext.interpolate(ext.project(Point(pt)))
        return np.array(q.coords[0])

    def _brec(self, b, ctr, w, l, ang, out, role=None, state="built", sub=None):
        """A building record. `out` is the way out of its street door (toward the street it
        fronts): the rectangle (ctr, w, l, ang) is turned by the quarter turns that make its
        -l/2 face the one looking that way (_door_frame; the footprint does not move), and the
        door is that face's middle, local (0, -l/2) - the point generate_house_interior opens
        its entrance on, so the door the plan draws is the door the player walks in by."""
        sub = sub or b["sub"]
        shape = _catalog(sub)[4]
        ang, w, l = _door_frame(w, l, ang, out)
        door = front_of(ctr[0], ctr[1], l, ang)
        # PLAN_C C3 / AFTER ARGON 10: the slope under the footprint rides on the slot, so
        # validate_layout can check it without the heightfield
        g, span, _sc = self._sample9(_rect(ctr[0], ctr[1], w, l, ang))
        return {"x": float(ctr[0]), "z": float(ctr[1]), "w": float(w), "l": float(l),
                "angle": float(ang % 360.0), "name": sub, "label": (b["name"] if b else sub),
                "district": district_of(sub), "shape": shape, "structure_id": "",
                "door_x": float(door[0]), "door_z": float(door[1]),
                "row_touch": {"left": False, "right": False}, "plot_state": state,
                "roster_index": (b["i"] if b else None), "role": role or "row",
                "max_grade": round(g, 3), "h_span": round(span, 2)}

    def _place_in_precinct(self, b, rng, defer_on_fail=False):
        pr = self.precinct
        min_cw, min_cl = LANDMARK_MIN_DIMS["Cathedral"]
        w_, l_ = max(min_cw, float(self.cath_dims[0])), max(min_cl, float(self.cath_dims[1]))
        ctr0 = np.asarray(pr["centre"], dtype=float)
        poly = pr["poly"]
        # the long axis east-west when the close allows it, else along the close
        along = _angle_for(_perp(pr["t"]))
        inner6 = poly.buffer(-6.0)
        for ang in (90.0, along, 90.0, along, 90.0, along):
            fp = _rect(ctr0[0], ctr0[1], w_, l_, ang)
            if inner6.contains(fp):
                # fix round C (item D) + F3-A: the cathedral keeps the slope and scarp limits and
                # never shrinks below its catalog minimum; never fall back onto a scarp or cliff.
                ok_c, _gc, _spc, _limc = self._landmark_fp_ok(fp, w_, l_)
                if ok_c:
                    lane_pt = np.array(poly.exterior.interpolate(poly.exterior.project(Point(ctr0))).coords[0])
                    pidx = self._add_plot(poly, {"kind": "precinct", "d": 0.0, "role": "cathedral", "way": -1})
                    rec = self._brec(b, ctr0, w_, l_, ang, _unit(lane_pt - ctr0), "cathedral")
                    rec["plot"] = pidx
                    self.buildings.append(rec)
                    self.plots[pidx]["building"] = len(self.buildings) - 1
                    return True
            w_, l_ = max(min_cw, w_ * 0.85), max(min_cl, l_ * 0.85)
        # Least-bad off-scarp site inside the close at catalog minimum before giving up on the close.
        inner2 = poly.buffer(-2.0)
        tq = np.asarray(pr["t"], dtype=float)
        nq = _perp(tq)
        best = None
        if not inner2.is_empty:
            for du in (0.0, -10.0, 10.0, -20.0, 20.0, -30.0, 30.0):
                for dv in (0.0, -8.0, 8.0, -16.0, 16.0, -24.0, 24.0):
                    c_ = ctr0 + tq * du + nq * dv
                    for ang in (90.0, along):
                        fp = _rect(c_[0], c_[1], min_cw, min_cl, ang)
                        if not inner2.contains(fp):
                            continue
                        ok_c, gc, spc, limc = self._landmark_fp_ok(fp, min_cw, min_cl)
                        if not ok_c:
                            continue
                        key = (gc, spc / max(1.0, limc), du * du + dv * dv)
                        if best is None or key < best[0]:
                            best = (key, (c_, min_cw, min_cl, ang))
        if best is not None:
            c_, wc, lc, ang = best[1]
            lane_pt = np.array(poly.exterior.interpolate(poly.exterior.project(Point(c_))).coords[0])
            pidx = self._add_plot(poly, {"kind": "precinct", "d": 0.0, "role": "cathedral", "way": -1})
            rec = self._brec(b, c_, wc, lc, ang, _unit(lane_pt - c_), "cathedral")
            rec["plot"] = pidx
            self.buildings.append(rec)
            self.plots[pidx]["building"] = len(self.buildings) - 1
            return True
        if not defer_on_fail:
            self.unplaced.append({"name": b["name"], "subcategory": b["sub"],
                                  "reason": "no off-scarp site in cathedral close"})
        return False

    def _leat(self, bld):
        ln = LineString(self.river["line"])
        p = Point(bld["x"], bld["z"])
        s = ln.project(p)
        a = np.array(ln.interpolate(max(0, s - 70)).coords[0])
        q = np.array(ln.interpolate(s).coords[0])
        self.features.append({"kind": "leat", "line": [[round(a[0], 2), round(a[1], 2)],
                                                        [round(bld["x"], 2), round(bld["z"], 2)],
                                                        [round(q[0], 2), round(q[1], 2)]]})

    # -- the rows --------------------------------------------------------------------------
    def place_rows(self):
        rng = self._r("rows")
        K = self.kind
        # A roster item belongs in the rows by _role_of, the SAME rule place_specials uses: a
        # village Tavern (and Granary) is a landmark there. The raw ROLE test put every
        # village Tavern in the rows as well, so it was built twice (found 11-14 by the
        # "roster_index placed twice" invariant: 192 of 192 villages).
        rows = [b for b in self.roster if self._role_of(b) is None]
        houses_small = [b for b in rows if b["sub"] == "Small House"]
        houses_big = [b for b in rows if b["sub"] == "Big House"]
        farms = [b for b in rows if b["sub"] == "Large Farm House"]
        shops = [b for b in rows if b["sub"] not in ROW_HOUSES]
        frac = SPARE_FRAC[K]
        n_need = len(rows)
        # the spare count keeps the raw row count validate_layout also uses, so a village
        # carries no fewer spare plots than before the Tavern left the rows
        n_raw = sum(1 for b in self.roster if ROLE.get(b["sub"]) is None)
        n_spare = max(3, int(math.ceil(n_raw * frac)))
        target = n_need + n_spare
        # cursors
        prim_ids = set()
        if self.arch in ("street_village", "valley_string", "hillside_village", "strand_village"):
            prim_ids = self._primary_way_ids()

        def make_cursors():
            # fix round C: each cursor walks OUTWARD from the point of its street nearest the
            # nucleus (by the network), so a plot's `d` is its real distance and `founded` grows
            # outward; a street both of whose ends lead back toward the nucleus (the nucleus' own
            # street, a ring, a loop) is walked from its nearest point both ways
            cursors = []
            for k, w in enumerate(self.ways):
                if w["type"] in CROSSING_TYPES:
                    continue
                L = w["L"]
                ss = np.linspace(0.0, L, max(2, int(L / 2.0) + 1))
                f = self._way_d(k, ss)
                if f is None:
                    continue
                im = int(np.argmin(f))
                s_m, d_m = float(ss[im]), float(f[im])
                wt = {"kings_road": 1.0, "arterial": 1.0, "street": 0.95, "lane": 1.25, "track": 1.5}.get(w["type"], 1.3)
                if prim_ids and k not in prim_ids:
                    wt *= 2.4
                if self.kind == "Village" and getattr(self, "green", None) is not None and self.arch == "green_village":
                    if LineString(w["pts"]).distance(self.green["poly"]) < 8.0:
                        wt *= 0.7
                fwd, back = w["line"], _Line(w["pts"][::-1])
                if s_m <= 12.0:
                    starts = [(fwd, 6.0, d_m - s_m)]
                elif s_m >= L - 12.0:
                    starts = [(back, 6.0, d_m - (L - s_m))]
                else:
                    starts = [(fwd, s_m, d_m - s_m), (back, L - s_m, d_m - (L - s_m))]
                for line, s0, d0 in starts:
                    for sg in (1.0, -1.0):
                        cursors.append({"way": k, "line": line, "sg": sg, "s": s0, "d0": d0, "wt": wt,
                                        "fails": 0, "prev": None, "type": w["type"]})
            return cursors

        st = {"made": 0, "inside_n": 0, "pending": None, "counter": 0, "target": target}
        inside_cap = None
        if self.wall is not None:
            # (fix round C, item I: a planted grid is sized to its plots, so it fills before a
            # suburb is laid; elsewhere about a third of the built place lies outside the gates)
            share = 0.85 if self.arch == "planted_grid" else (0.74 if K == "City" else 0.66)
            if self._t12():
                share = max(share, T12_INSIDE_SHARE)    # (PLAN_CT2 T12: the walled town packed, few outside)
            inside_cap = int(target * share) if (self.arch == "planted_grid" or self._t12()) else int(n_need * share)
            # (PLAN_CT2 T14: a rule-2 walled town counts its spare plots too - it grows inside its wall, up the slope)
        st["cap"] = inside_cap
        t12_in = self.wall["poly"] if (self.wall is not None and self._t12()) else None
        q_small, q_big, q_farm, q_shop = list(houses_small), list(houses_big), list(farms), list(shops)
        rng.shuffle(q_shop)

        def run(cursors, cap_fresh, cap_made):
            heap = [((cu["d0"] + cu["s"]) * cu["wt"], i) for i, cu in enumerate(cursors)]
            heapq.heapify(heap)
            while heap and st["made"] < st["target"]:
                pr, ci = heapq.heappop(heap)
                cu = cursors[ci]
                line = cu["line"]
                if st["pending"] is None:
                    st["pending"] = self._next_row_item(q_small, q_big, q_farm, q_shop, st["made"], n_need,
                                                        cu, st["counter"],
                                                        spares_only=bool(st.get("spares_only")))
                    st["counter"] += 1
                item = st["pending"]
                frac_done = st["made"] / max(1, st["target"])
                if st.get("narrow") and item.get("i") is None:
                    frac_done = min(frac_done, 0.6)    # (a further pass: spare lots of middling width)
                if t12_in is not None and K != "Village":
                    q_ = cu["line"].pt(cu["s"] + 3.0)
                    if shapely.contains_xy(t12_in, q_[0], q_[1]):
                        # (PLAN_CT2 T12, ct04) inside a rule-2 town's wall every plot is a narrow burgage in a row
                        frac_done = 0.0
                spec = self._row_spec(item, frac_done, cu, rng,
                                      narrow=bool(st.get("narrow") and item.get("i") is None))
                w = spec["w"]
                s = cu["s"]
                if s + w > line.L - 6.0:
                    continue
                if st["cap"] is not None and st["inside_n"] >= st["cap"]:
                    p_ = line.pt(s + w / 2.0)
                    if shapely.contains_xy(self.wall["poly"], p_[0], p_[1]):
                        # the walled town is full: this cursor walks on through the gate to the
                        # suburb outside (round C: a tighter organic wall left a whole street's
                        # outer half unbuilt when the cursor stopped here)
                        cu.setdefault("skip_from", s)
                        cu["s"] = s + 4.0
                        cu["prev"] = None
                        heapq.heappush(heap, ((cu["d0"] + cu["s"]) * cu["wt"], ci))
                        continue
                if line.turn(s, s + w) > 14.0:
                    cu["s"] = s + 3.0
                    cu["prev"] = None
                    heapq.heappush(heap, ((cu["d0"] + cu["s"]) * cu["wt"], ci))
                    continue
                res = None
                steep = False
                for dsc in (1.0, 0.72, 0.5, 0.36):
                    res = self._row_plot(cu, s, spec, dsc)
                    if isinstance(res, str):  # the front is too steep or a scarp: step on
                        steep = True
                        res = None
                        break
                    if res is False:          # the street front itself is taken: no depth helps
                        res = None
                        break
                    if res is not None:
                        break
                if res is not None and st["cap"] is not None:
                    ins = self.wall["poly"].contains(Point(res[0].centroid))
                    if ins and st["inside_n"] >= st["cap"]:
                        # the walled town is full and this lot still falls inside (its street
                        # point is past the wall, its deep yard is not): the cursor steps on toward
                        # the gate, uncounted (fix round C: B1's `fails = 99` here killed the very
                        # cursor the walk-through above keeps alive, and the suburb went unbuilt)
                        cu.setdefault("skip_from", s)
                        cu["s"] = s + 4.0
                        cu["prev"] = None
                        heapq.heappush(heap, ((cu["d0"] + cu["s"]) * cu["wt"], ci))
                        continue
                if res is None:
                    cu["prev"] = None
                    cu["s"] = s + 4.0
                    if steep and cu["fails"] < 99:
                        # PLAN_C C3 / AFTER ARGON 5: a cursor survives a steep stretch (a gap in
                        # the frontage on steep ground is right); it is not a failure
                        heapq.heappush(heap, ((cu["d0"] + cu["s"]) * cu["wt"], ci))
                        continue
                    cu["fails"] += 1
                    if cu["fails"] < (cap_made if cu.get("made") else cap_fresh):
                        heapq.heappush(heap, ((cu["d0"] + cu["s"]) * cu["wt"], ci))
                    continue
                poly, bld = res
                cu["fails"] = 0
                cu["made"] = cu.get("made", 0) + 1
                if self.wall is not None and self.wall["poly"].contains(Point(poly.centroid)):
                    st["inside_n"] += 1
                made = st["made"]
                spare = bool(st.get("spares_only")) or made >= n_need or item.get("i") is None
                pidx = self._add_plot(poly, {"kind": "row", "d": cu["d0"] + s, "role": "row", "way": cu["way"]})
                sub = item["sub"]
                if spare and sub not in ROW_HOUSES:
                    sub = "Large Farm House" if K == "Village" else "Small House"
                bld["name"] = sub
                bld["district"] = district_of(sub)
                bld["shape"] = _catalog(sub)[4]
                bld["label"] = item["name"] if not spare else ""
                bld["roster_index"] = item.get("i") if not spare else None
                if spare:
                    bld["plot_state"] = "spare"
                bld["plot"] = pidx
                self.buildings.append(bld)
                self.plots[pidx]["building"] = len(self.buildings) - 1
                cu["prev"] = len(self.buildings) - 1
                st["made"] += 1
                st["pending"] = None
                cu["s"] = s + w
                heapq.heappush(heap, ((cu["d0"] + cu["s"]) * cu["wt"], ci))

        cursors = make_cursors()
        run(cursors, 26, 32)
        if st["made"] < target:
            # AFTER ARGON 5: a fallback pass along every street and track, so a steep site still
            # seats every roster house and its spare plots (growth needs them). Fix round C / F3-A:
            # exhaust extramural frontage outward first before rewinding inside the wall.
            self._note_once("a fallback pass sought frontage further out (%d of %d plots)"
                            % (st["made"], target))
            if st["cap"] is not None:
                self._rows_continue_outward(st, cursors)
                run(cursors, 10 ** 6, 10 ** 6)
            if st["made"] < target:
                self._rows_resume(st, cursors)
                run(cursors, 10 ** 6, 10 ** 6)
        self._rows_state = (st, cursors, run)
        made, pending = st["made"], st["pending"]
        if made < n_need:
            left = q_small + q_big + q_farm + q_shop
            if pending is not None and pending.get("i") is not None:
                left = [pending] + left
            for b in left:
                if b is not None and b.get("i") is not None:
                    self.unplaced.append({"name": b["name"], "subcategory": b["sub"],
                                          "reason": "street frontage ran out"})
        q_small.clear()
        q_big.clear()
        q_farm.clear()
        q_shop.clear()
        st["pending"] = None
        self.n_spare_target = n_spare
        self._order_row_spares()

    @staticmethod
    def _rows_continue_outward(st, cursors):
        """Walk cursors on to the ends of their streets outside the wall before lifting the
        intramural cap."""
        st["narrow"] = True
        for cu in cursors:
            cu["fails"] = 0

    @staticmethod
    def _rows_resume(st, cursors):
        """Resume the cursors for a further pass: no failure count, and the walled town's cap
        lifted (it only ever meant "build the suburb too"; when frontage runs short the town
        fills inside its wall before it lacks a plot), each cursor going back to where the cap
        first made it walk on through the wall."""
        st["cap"] = None
        st["narrow"] = True
        for cu in cursors:
            cu["fails"] = 0
            if cu.get("skip_from") is not None:
                cu["s"] = min(cu["s"], cu.pop("skip_from"))
                cu["prev"] = None

    def t14_burgages(self):
        """(PLAN_CT2 T14, the user on ct04: "a lot of empty space inside the walls") inside a rule-2 town's wall each
        built row plot runs back, after every house, landmark and the castle's grounds are placed (so it takes no
        frontage and seats no house elsewhere), as far as the land behind it is free - to the back lane, the
        pomerium, the next yard - up to T14_BURGAGE_D: the long burgage yard behind the house. Its sides keep their
        line; a yard that would run up a cliff stops short. Deterministic (no draw); the houses do not move."""
        if self.wall is None or not self._t12() or self.kind == "Village":
            return
        enc = self.wall["poly"]
        gr = (self.castle or {}).get("grounds") or {}
        guard = [Polygon(l["footprint"]).buffer(1.5) for l in gr.get("lots") or [] if len(l.get("footprint") or []) >= 3]
        guard += [LineString(w["pts"]).buffer(3.0) for w in gr.get("ways") or [] if len(w.get("pts") or []) >= 2]
        guard = unary_union(guard) if guard else None      # (the castle's lots and tracks laid in its green)
        wls = [LineString(w["pts"]) for w in self.ways if w["type"] not in CROSSING_TYPES and len(w["pts"]) >= 2]
        tree = shapely.STRtree(wls) if wls else None

        def alongside(ext, nrm):
            # (a yard never runs along a street: the frontage beside it is a house's, now or as the town grows)
            if tree is None:
                return False
            cp = ext.centroid
            for j in tree.query(ext.buffer(T14_ALONGSIDE_M)):
                wl = wls[int(j)]
                if wl.distance(ext) >= T14_ALONGSIDE_M:
                    continue
                s_ = wl.project(cp)
                t_ = (np.array(wl.interpolate(min(wl.length, s_ + 3.0)).coords[0])
                      - np.array(wl.interpolate(max(0.0, s_ - 3.0)).coords[0]))
                if abs(float(np.dot(_unit(t_), nrm))) > 0.7:
                    return True
            return False
        n_ext = 0
        for idx, p in enumerate(self.plots):
            if p.get("dead") or p.get("kind") != "row" or p.get("building") is None:
                continue
            if self.buildings[p["building"]].get("plot_state") == "spare":
                continue
            P = np.asarray(p["poly"].exterior.coords)[:-1]
            if len(P) != 4 or not shapely.contains_xy(enc, *p["poly"].centroid.coords[0]):
                continue
            a, b, c_, dd = P
            d0 = float(np.hypot(*(dd - a)))
            if d0 < 1.0 or float(np.hypot(*(c_ - b))) < 1.0:
                continue
            n0, n1 = (dd - a) / d0, (c_ - b) / float(np.hypot(*(c_ - b)))
            for d in np.arange(T14_BURGAGE_D, d0 + T14_BURGAGE_STEP, -T14_BURGAGE_STEP):
                poly = Polygon([a, b, b + n1 * d, a + n0 * d])
                if not poly.is_valid or not enc.contains(poly) or (guard is not None and guard.intersects(poly)):
                    continue
                g_, _sp, sc_ = self._sample9(tuple(np.asarray(poly.exterior.coords)[:-1]))
                if sc_ or g_ > YARD_MAX_GRADE or not self._free(poly, ignore=idx):
                    continue
                if alongside(Polygon([a + n0 * d0, b + n1 * d0, b + n1 * d, a + n0 * d]), _unit(n0 + n1)):
                    continue
                p["poly"] = poly
                for k in self._hash_keys(poly):
                    if idx not in self.grid_hash.setdefault(k, []):
                        self.grid_hash[k].append(idx)
                self._plot_rev = getattr(self, "_plot_rev", 0) + 1
                n_ext += 1
                break
        if n_ext:
            self.notes.append("%d burgage(s) inside the wall run back to their lane" % n_ext)

    def _wall_enc(self):
        if self.wall is None:
            return None
        cached = getattr(self, "_wall_enc_cache", None)
        if cached is not None and cached[0] is self.wall:
            return cached[1]
        raw = self._wall_core(self.wall["poly"]) or self.wall["poly"]
        enc = Polygon([[round(float(x), 2), round(float(z), 2)] for x, z in raw.exterior.coords])
        if not enc.is_valid:
            enc = enc.buffer(0)
        shapely.prepare(enc)
        self._wall_enc_cache = (self.wall, enc)
        return enc

    def _in_wall(self, p):
        enc = self._wall_enc()
        if enc is None:
            return True
        bi = p.get("building")
        if bi is not None:
            b = self.buildings[bi]
            return bool(enc.contains(Point(round(float(b["x"]), 3), round(float(b["z"]), 3))))
        c = p["poly"].centroid
        return bool(enc.contains(Point(round(float(c.x), 3), round(float(c.y), 3))))

    def _order_row_spares(self):
        """On a walled place, partition live row plots by (outside_wall, network_distance, index)
        so built row plots fill from the core outward before spare plots."""
        if self.wall is None:
            return
        live_rows = [i for i, p in enumerate(self.plots)
                     if not p.get("dead") and p.get("kind") == "row" and p.get("building") is not None]
        if not live_rows:
            return
        k_sp = sum(1 for i in live_rows if self.buildings[self.plots[i]["building"]]["plot_state"] == "spare")
        if k_sp <= 0 or k_sp >= len(live_rows):
            return
        ordered = sorted(live_rows, key=lambda i: (0 if self._in_wall(self.plots[i]) else 1,
                                                   float(self.plots[i]["d"]), i))
        n_built = len(ordered) - k_sp
        to_build = [i for i in ordered[:n_built]
                    if self.buildings[self.plots[i]["building"]]["plot_state"] == "spare"]
        to_spare = [i for i in ordered[n_built:]
                    if self.buildings[self.plots[i]["building"]]["plot_state"] != "spare"]
        if not to_build or not to_spare:
            return
        keys = ("plot_state", "name", "district", "shape", "label", "roster_index")
        rem_spare = list(to_spare)
        for i_in in to_build:
            b_in = self.buildings[self.plots[i_in]["building"]]
            match_k = next((k for k, i_out in enumerate(rem_spare)
                            if self.buildings[self.plots[i_out]["building"]]["name"] == b_in["name"]), 0)
            i_out = rem_spare.pop(match_k)
            b_out = self.buildings[self.plots[i_out]["building"]]
            for kk in keys:
                b_in[kk], b_out[kk] = b_out[kk], b_in[kk]
        self._plot_rev = getattr(self, "_plot_rev", 0) + 1

    def spare_row_count(self):
        return sum(1 for p in self.plots if not p.get("dead") and self._is_spare_plot(p))

    def top_up_spares(self):
        """Fix round C: the fringe landmarks may take spare plots (_clear_spare); growth needs its
        n_spare_target of them, so the row cursors are resumed (where they stopped, every street
        walked to its end) until the count is made good again."""
        st, cursors, run = getattr(self, "_rows_state", (None, None, None))
        if st is None:
            return
        short = self.n_spare_target - self.spare_row_count()
        if short <= 0:
            self._order_row_spares()
            return
        st["spares_only"] = True
        st["pending"] = None
        st["target"] = st["made"] + short
        if st.get("cap") is not None:
            self._rows_continue_outward(st, cursors)
            run(cursors, 10 ** 6, 10 ** 6)
        short = self.n_spare_target - self.spare_row_count()
        if short > 0:
            st["target"] = st["made"] + short
            self._rows_resume(st, cursors)
            run(cursors, 10 ** 6, 10 ** 6)
        self._order_row_spares()
        if self.spare_row_count() < self.n_spare_target:
            self._note_once("spare plots short of the growth target (%d of %d)"
                            % (self.spare_row_count(), self.n_spare_target))

    def _way_d(self, k, ss):
        """The network distance from the nucleus of the points at arc positions `ss` along way k
        (None when the way is not joined): through either end, or straight along the nucleus'
        own way (net_dist seeds it at the nucleus' foot)."""
        w = self.ways[k]
        du, dv = self.ndist.get(w["u"]), self.ndist.get(w["v"])
        if du is None and dv is None:
            return None
        L = w["L"]
        ss = np.asarray(ss, dtype=float)
        f = np.full(ss.shape, np.inf)
        if du is not None:
            f = np.minimum(f, du + ss)
        if dv is not None:
            f = np.minimum(f, dv + (L - ss))
        nw = getattr(self, "_nuc_way", None)
        if nw is not None and nw[0] == k:
            f = np.minimum(f, nw[2] + np.abs(ss - nw[1]))
        return f

    def _primary_way_ids(self):
        ids = set()
        prim_pts = [e["pt"] for e in self.prim]
        ml = LineString(self.main.p)
        for k, w in enumerate(self.ways):
            if LineString(w["pts"]).within(ml.buffer(0.5)):
                ids.add(k)
        return ids

    def _spare_row_item(self):
        sub = "Large Farm House" if self.kind == "Village" else "Small House"
        return {"i": None, "name": "", "sub": sub, "spare": True}

    def _next_row_item(self, q_small, q_big, q_farm, q_shop, made, n_need, cu, counter, spares_only=False):
        if spares_only or made >= n_need:
            return self._spare_row_item()
        main = cu["type"] in ("kings_road", "arterial", "street")
        if self.kind == "Village":
            if q_shop and counter % 3 == 1:
                return q_shop.pop(0)
            for q in (q_farm, q_shop, q_small, q_big):
                if q:
                    return q.pop(0)
        if q_shop and main and counter % 2 == 0:
            return q_shop.pop(0)
        if q_big and counter % 5 == 1:
            return q_big.pop(0)
        for q in (q_small, q_big, q_shop, q_farm):
            if q:
                return q.pop(0)
        return self._spare_row_item()

    def _row_spec(self, item, f, cu, rng, narrow=False):
        sub = item["sub"]
        mnw, mxw, mnl, mxl, _ = _catalog(sub)
        K = self.kind
        if K == "Village":
            if sub == "Large Farm House":
                w = rng.uniform(20, 30)
            else:
                w = rng.uniform(13, 19)
            d = rng.uniform(48, 80)
            if narrow:
                # (fix round C: a further pass's spare tofts are smaller - cottage plots)
                w, d = min(w, 13.0 + 0.1 * w), min(d, 34.0 + 0.2 * d)
            return {"zone": "toft", "w": w, "d": d, "sb": rng.uniform(3, 8),
                    "row": False, "bw": rng.uniform(mnw, mxw), "bl": rng.uniform(mnl, mxl)}
        core = 0.42 if K == "Town" else 0.5
        if f < core:
            if sub == "Small House":
                w = rng.uniform(5.8, 7.6)
            elif sub == "Big House":
                w = rng.uniform(10.0, 12.5)
            else:
                w = max(mnw + 0.5, rng.uniform(7.0, 9.5))
            d = getattr(self, "core_depth", 40.0) if cu["type"] in ("kings_road", "arterial") else rng.uniform(26, 38)
            return {"zone": "core", "w": w, "d": d, "sb": 0.0, "row": True,
                    "bw": w, "bl": min(rng.uniform(mnl, mxl), d - 8)}
        if f < 0.8:
            w = rng.uniform(9.0, 12.5) if sub != "Big House" else rng.uniform(12.5, 15.5)
            return {"zone": "middle", "w": w, "d": rng.uniform(30, 44), "sb": rng.uniform(0.8, 2.5),
                    "row": False, "bw": min(rng.uniform(mnw, mxw), w - 1.6), "bl": rng.uniform(mnl, mxl)}
        w = rng.uniform(13, 19) if sub != "Big House" else rng.uniform(16, 21)
        return {"zone": "outer", "w": w, "d": rng.uniform(36, 58), "sb": rng.uniform(2.5, 6.0),
                "row": False, "bw": min(rng.uniform(mnw, mxw), w - 3.0), "bl": rng.uniform(mnl, mxl)}

    def _row_plot(self, cu, s, spec, dsc):
        """One plot at station s of a cursor's street at depth scale dsc: (poly, building), or
        None (this depth does not fit: try a shallower one), False (the street front is taken:
        no depth helps), or "steep" (the street front itself is too steep or a scarp: the cursor
        steps on without counting a failure - PLAN_C C3 / AFTER ARGON 5, no plot starvation)."""
        line, sg = cu["line"], cu["sg"]
        w, d = spec["w"], spec["d"] * dsc
        if d < 12:
            return None
        hw = ROAD_HW.get(cu["type"], 3.0) + 0.6
        p0, p1 = line.pt(s), line.pt(s + w)
        n0 = _perp(line.tan(s, 14.0)) * sg
        n1 = _perp(line.tan(s + w, 14.0)) * sg
        a, b = p0 + n0 * hw, p1 + n1 * hw
        if dsc == 1.0:
            strip = Polygon([a, b, b + n1 * 5.0, a + n0 * 5.0])
            if not strip.is_valid:
                return False
            # B1 refused a front over STEEP = 0.42 at one point; round C measures the whole
            # strip against the house limit, the scarp and the unbuildable mask
            strip_pts = (a, b, b + n1 * 5.0, a + n0 * 5.0)
            g, _span, sc = self._sample9(strip_pts)
            if sc or g > HOUSE_MAX_GRADE or self._hits_unbuild(strip_pts):
                return "steep"
            if not self._free(strip):
                return False
        c_, dd = b + n1 * d, a + n0 * d
        poly = Polygon([a, b, c_, dd])
        if not poly.is_valid or poly.area < 0.6 * w * d:
            return None
        gy_, _span, scy = self._sample9((a, b, c_, dd))
        if scy or gy_ > YARD_MAX_GRADE:
            return None               # the yard runs up a cliff: a shallower plot may stop short
        if not self._free(poly):
            return None
        # the house at the street line (row) or set back (detached)
        ch = b - a
        chl = float(np.hypot(*ch))
        if chl < 3.0:
            return None
        t = ch / chl
        nb = _perp(t) * (1.0 if np.dot(_perp(t), n0) > 0 else -1.0)
        bl = min(spec["bl"], d - 4.0)
        if spec["row"]:
            bw = chl
            off = 0.0
        else:
            bw = max(3.5, min(spec["bw"], chl - 1.2))
            off = 0.0
        sb = spec["sb"]
        bld = None
        for attempt in range(5):
            mid = (a + b) / 2.0 + t * off
            ctr = mid + nb * (sb + bl / 2.0)
            ang = _angle_for(t)
            fp = _rect(ctr[0], ctr[1], bw, bl, ang)
            if _inside(fp, poly) and not self._hits_building(fp):
                g, span, sc = self._sample9(fp)
                if sc or g > HOUSE_MAX_GRADE or span > HOUSE_MAX_SPAN or self._hits_unbuild(fp):
                    return None       # too steep or on unbuildable ground: try a shallower plot
                # the door on the street face: out of the house toward the street (-nb); on
                # one side of a street that is the lot frame's -l/2 face, on the other its
                # +l/2 face, which _brec turns into the front by a half turn
                out = -nb
                sub = "Small House" if cu.get("_spare") else None
                bld = (fp, ctr, bw, bl, ang, out)
                break
            bw -= 0.7
            off += 0.35 if sg > 0 else -0.35
            if bw < 3.5:
                break
        if bld is None:
            return None
        fp, ctr, bw, bl, ang, out = bld
        item = None
        return poly, self._row_rec(fp, ctr, bw, bl, ang, out, spec)

    def _row_rec(self, fp, ctr, bw, bl, ang, out, spec):
        rec = self._brec(None, ctr, bw, bl, ang, out, "row", sub="Small House")
        rec["_fp"] = fp
        rec["_zone"] = spec["zone"]
        return rec

    # (B1's STEEP = 0.42 one-point test of a lot's front is replaced by _sample9 over the strip,
    # the yard and the footprint against HOUSE_MAX_GRADE / YARD_MAX_GRADE / the scarp: round C)

    def _hits_building(self, fp):
        t = _inset(fp, 0.003)
        for k in self._hash_keys(t):
            for idx in self.grid_hash.get(k, ()):
                bi = self.plots[idx].get("building")
                if bi is None or self.plots[idx].get("dead"):
                    continue
                o = self._fp(self.buildings[bi])
                if o.intersects(t) and o.intersection(fp).area > 0.01:
                    return True
        return False

    def _fp(self, b):
        fp = b.get("_fp")
        if fp is None:
            fp = _rect(b["x"], b["z"], b["w"], b["l"], b["angle"])
            b["_fp"] = fp
        return fp

    # ------------------------------------------------------------------------------------
    # 7. FINISH
    # ------------------------------------------------------------------------------------
    def spurs_and_trim(self):
        """Door spurs for doors beyond reach; then trim every dead end back to its last door."""
        lines = []
        for w in self.ways:
            lines.append({"coords": w["pts"], "type": w["type"], "kind": "way",
                          "carries": w.get("carries")})
        liveb = [b for b in self.buildings if not b.get("dead")]
        doors = np.array([[b["door_x"], b["door_z"]] for b in liveb]) if liveb else np.zeros((0, 2))
        ru = self.road_union
        lanes = getattr(self, "_shore_lanes", [])
        if lanes:
            # F3-E: the lanes down to the boat trades on the shore (_place_shore), laid as they were tested
            lines += [{"coords": l_, "type": "lane", "kind": "spur"} for l_ in lanes]
            ru = unary_union([ru] + [LineString(l_) for l_ in lanes])
        spur_ends = []
        for b in liveb:
            dp = Point(b["door_x"], b["door_z"])
            d = ru.distance(dp)
            if d > DOOR_REACH - 2.0:
                q = ru.interpolate(ru.project(dp)) if ru.geom_type == "LineString" else None
                if q is None:
                    best = None
                    for o in _lines_of(ru):
                        qq = o.interpolate(o.project(dp))
                        dd = qq.distance(dp)
                        if best is None or dd < best[0]:
                            best = (dd, qq)
                    q = best[1]
                ln = LineString([dp, q])
                fp = self._fp(b)
                bad = ln.crosses(fp.buffer(-0.2)) or (self.water_all is not None and ln.intersects(self.water_all))
                # fix round C: a door path never climbs a cliff or goes through a town wall
                bad = bad or (self.scarp_poly is not None and ln.intersects(self.scarp_poly))
                bad = bad or (self.wall is not None and ln.intersects(self.wall["geom"]))
                if not bad:
                    lines.append({"coords": np.array(ln.coords), "type": "lane", "kind": "spur"})
                    spur_ends.append((b["door_x"], b["door_z"]))
        self.network(lines)
        self.trim(doors)

    def trim(self, doors):
        protect = []
        for e, i in zip(self.entries, self.entry_nodes):
            if i is not None:
                protect.append(i)
        prot = set(protect)
        fpts = []
        for f in self.features:
            if "x" in f:
                fpts.append((f["x"], f["z"]))
            if "gate" in f:
                fpts.append(tuple(f["gate"]))
        if self.castle:
            fpts.append(tuple(self.castle["gate"]))
            if self.castle.get("street_end") is not None:
                fpts.append(tuple(self.castle["street_end"]))     # (CT-5: the gate street's end, at the gate mouth)
        dtree = shapely.STRtree(shapely.points(doors)) if len(doors) else None
        for _ in range(60):
            deg = {}
            for w in self.ways:
                deg[w["u"]] = deg.get(w["u"], 0) + 1
                deg[w["v"]] = deg.get(w["v"], 0) + 1
            changed = False
            keep = []
            for w in self.ways:
                dead = None
                if deg[w["v"]] == 1 and w["v"] not in prot and w["u"] != w["v"]:
                    dead = "v"
                elif deg[w["u"]] == 1 and w["u"] not in prot and w["u"] != w["v"]:
                    dead = "u"
                if dead is None:
                    keep.append(w)
                    continue
                pts = w["pts"] if dead == "v" else w["pts"][::-1]
                endp = pts[-1]
                if any(math.hypot(endp[0] - fx, endp[1] - fz) < 8.0 for fx, fz in fpts):
                    keep.append(w)
                    continue
                ln = LineString(pts)
                smax = -1.0
                if dtree is not None:
                    idx = dtree.query(ln, predicate="dwithin", distance=DOOR_REACH - 1.0)
                    for i in idx:
                        smax = max(smax, ln.project(Point(doors[int(i)])))
                if smax < 0:
                    if deg[w["u"]] == 1 and deg[w["v"]] == 1:
                        keep.append(w)   # an isolated piece: keep (the probe reports it)
                        continue
                    changed = True
                    continue
                if smax + 1.0 < ln.length - 0.3:
                    # stop 1 m past the last door's foot, so the end stays within its reach
                    cut = substring(ln, 0, smax + 1.0)
                    npts = np.round(np.array(cut.coords), 2)
                    w = dict(w)
                    if dead == "v":
                        w["pts"] = npts
                    else:
                        w["pts"] = npts[::-1]
                    key = tuple(np.round(npts[-1], 2))
                    self._nid = getattr(self, "_nid", 1000000) + 1
                    nid = self._nid
                    self.coords[nid] = np.array(key)
                    if dead == "v":
                        w["v"] = nid
                    else:
                        w["u"] = nid
                    prot.add(nid)
                    w["line"] = _Line(w["pts"])
                    w["L"] = w["line"].L
                    changed = True
                keep.append(w)
            self.ways = keep
            if not changed:
                break

    def _crossing_spans(self):
        """The crossing ways as spans: a straight gorge deck that another road meets part-way
        (at a rim) is noded in two ways; it is still one bridge (round C)."""
        cw = [w for w in self.ways if w["type"] in CROSSING_TYPES]
        spans = [{"type": w["type"], "carries": w.get("carries"), "pts": [w["pts"][0], w["pts"][-1]]} for w in cw]
        merged = True
        while merged:
            merged = False
            for i in range(len(spans)):
                for j in range(i + 1, len(spans)):
                    A, B = spans[i], spans[j]
                    if A["type"] != B["type"]:
                        continue
                    car = max((A["carries"] or "street", B["carries"] or "street"),
                              key=lambda t: ROAD_RANK.get(t, 0))
                    for ea in (0, 1):
                        for eb in (0, 1):
                            pa, pb = A["pts"][ea], B["pts"][eb]
                            if abs(pa[0] - pb[0]) > 0.02 or abs(pa[1] - pb[1]) > 0.02:
                                continue
                            oa, ob = A["pts"][1 - ea], B["pts"][1 - eb]
                            if _adiff(_brg(*(pa - oa)), _brg(*(ob - pb))) > 10.0:
                                continue
                            spans[i] = {"type": A["type"], "carries": car, "pts": [oa, ob]}
                            del spans[j]
                            merged = True
                            break
                        if merged:
                            break
                    if merged:
                        break
                if merged:
                    break
        return spans

    def crossings_out(self):
        out = []
        for w in self._crossing_spans():
            if w["type"] in CROSSING_TYPES:
                a, b = w["pts"][0], w["pts"][-1]
                if float(np.hypot(*(np.asarray(b) - np.asarray(a)))) < 1.0:
                    continue          # a noding sliver at a deck's end, not a crossing
                car = w.get("carries") or "street"
                if w["type"] == "ferry":
                    width = float(np.hypot(*(b - a)))
                else:
                    width = 2.0 * ROAD_HW.get(car, 3.0) * 0.75
                out.append({"kind": w["type"], "a": [round(float(a[0]), 2), round(float(a[1]), 2)],
                            "b": [round(float(b[0]), 2), round(float(b[1]), 2)],
                            "width": round(width, 2), "carries": car,
                            "level": round(self._crossing_level(w["type"], a, b), 2),
                            # (fix round C, item F: the deck's height at each end - a bridge
                            # between banks of different height meets each one flush)
                            "levels": [round(v, 2) for v in self._crossing_levels(w["type"], a, b)]})
        return out

    def _crossing_levels(self, kind, a, b):
        """The deck height at end a and at end b: a bridge at each bank (never under the water's
        clearance), a ford or a ferry at the water."""
        c = self.c
        hl = ndimage.map_coordinates(self.h_land, [[a[1] / c, b[1] / c], [a[0] / c, b[0] / c]],
                                     order=1, mode="nearest")
        lvl = self._crossing_level(kind, a, b)
        if kind != "bridge":
            return [lvl, lvl]
        wl = None
        if self.river is not None and "levels" in self.river:
            ln = LineString(self.river["line"])
            mid = Point((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
            if ln.distance(mid) < self.river["W"] + 10.0:
                wl = float(np.interp(ln.project(mid), self.river["cum"], self.river["levels"]))
        lo = (wl + 1.5) if wl is not None else -1e9
        return [max(float(hl[0]), lo), max(float(hl[1]), lo)]

    def _crossing_level(self, kind, a, b):
        """A crossing's deck height (AFTER ARGON revC 7, 11): a bridge at its higher bank (a
        gorge bridge at its rims), a ford or a ferry at the water."""
        c = self.c
        hl = ndimage.map_coordinates(self.h_land, [[a[1] / c, b[1] / c], [a[0] / c, b[0] / c]],
                                     order=1, mode="nearest")
        wl = None
        if self.river is not None and "levels" in self.river:
            ln = LineString(self.river["line"])
            mid = Point((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
            if ln.distance(mid) < self.river["W"] + 10.0:
                wl = float(np.interp(ln.project(mid), self.river["cum"], self.river["levels"]))
        if kind == "bridge":
            lv = float(max(hl))
            return max(lv, wl + 1.5) if wl is not None else lv
        return wl if wl is not None else float(min(hl))

    def walls_out(self):
        if self.wall is None:
            return None
        lines = [LineString(l.coords) for l in self.wall["lines"]]
        geom = unary_union(lines)
        gates = []
        # (PLAN_CT CT-5, D8) a castle standing APART is reached by its gate street through a town GATE, never a postern
        cst = ((self.castle or {}).get("street")
               if ((self.castle or {}).get("spot") or {}).get("stand") == "apart" else None)
        for w in self.ways:
            # (fix round C, item E: a bridge or ford way that passes a curtain gets its gate too -
            # B1 skipped the crossings, and a gorge bridge walked through the stone)
            road_t = (w.get("carries") or "street") if w["type"] in CROSSING_TYPES else w["type"]
            x = LineString(w["pts"]).intersection(geom)
            pts_x = []
            for g in getattr(x, "geoms", [x]):
                if g.is_empty:
                    continue
                if g.geom_type == "Point":
                    pts_x.append(g)
                elif g.geom_type in ("LineString", "MultiPoint"):
                    pts_x.append(g.representative_point() if g.geom_type == "LineString" else g.geoms[0])
            for g in pts_x:
                if any(math.hypot(g.x - q["x"], g.y - q["z"]) < 3 for q in gates):
                    continue
                gates.append({"x": round(g.x, 2), "z": round(g.y, 2), "road_type": road_t,
                              "kind": "gate" if road_t in ("kings_road", "arterial") or (
                                  cst is not None and cst.distance(g) < 1.5) else "postern",
                              "bearing_deg": round(_brg(g.x - self.C[0], g.y - self.C[1]), 1)})
        # PLAN_C C5: a gate at each bridgehead where a bridge over the RIVER lands on the open bank
        # of the town (fix round C, item E: never on a stream's culvert in the middle of the town,
        # nor where the bank is walled)
        poly = self._wall_core(self.wall["poly"]) or self.wall["poly"]
        near = poly.buffer(8.0)
        rbuf = self.river_poly.buffer(4.0) if self.river_poly is not None else None
        for w in self.ways:
            if w["type"] != "bridge" or rbuf is None:
                continue
            if not LineString(w["pts"]).intersects(self.river_poly):
                continue
            for end in (w["pts"][0], w["pts"][-1]):
                pe = Point(float(end[0]), float(end[1]))
                if not near.contains(pe) or poly.exterior.distance(pe) > 8.0 or geom.distance(pe) < 3.0:
                    continue
                if any(math.hypot(pe.x - q["x"], pe.y - q["z"]) < 8 for q in gates):
                    continue
                gates.append({"x": round(pe.x, 2), "z": round(pe.y, 2), "road_type": "bridge",
                              "kind": "gate", "bridgehead": True,
                              "bearing_deg": round(_brg(pe.x - self.C[0], pe.y - self.C[1]), 1)})
        # towers (AFTER ARGON revC 11: towers[].kind): an END tower where an open curtain stops
        # on the bank or the scarp top, a CORNER tower at each change of direction, INTERVAL
        # towers about every 40 m along the stretches between
        towers = []
        t12 = self._t12()

        def far(x, z, d, kinds=None):
            return (all(math.hypot(x - t["x"], z - t["z"]) > d for t in towers
                        if kinds is None or t["kind"] in kinds))

        def gate_far(x, z, d):
            return all(math.hypot(x - g["x"], z - g["z"]) > d for g in gates)

        fit = (self.castle or {}).get("fit")
        for jx, jz in self.wall.get("junctions") or []:
            # (P4a fix F7) where the town curtain meets the castle's arc: always a tower (PLAN_FIT D3: a walled
            # fitted castle's own perimeter tower, which the castle draws)
            towers.append({"x": round(jx, 2), "z": round(jz, 2), "kind": "junction", **({"drum": True} if t12 else {})})
            if fit is not None and fit.get("walled"):
                towers[-1]["castle_tower"] = True
        if fit is not None and not fit.get("walled") and self.wall.get("castle_arc"):
            # (PLAN_FIT D3) the arc on an unwalled keep's reserved line takes its towers where the keep's curtain will
            # stand its own (the would-be towers), so no town tower stands doubled beside one when it is built
            K, arc = self.castle["centre"], unary_union(self.wall["castle_arc"])
            for x, z, _w in fit.get("towers") or []:
                if [x, z, _w] not in (fit.get("gate_towers") or []) and arc.distance(Point(K[0] + x, K[1] + z)) < 3.5 \
                        and far(K[0] + x, K[1] + z, 3.0):
                    towers.append({"x": round(K[0] + x, 2), "z": round(K[1] + z, 2), "kind": "corner",
                                   "castle_line": True})
        for ex, ez in self.wall.get("ends") or []:
            # (PLAN_CT2 T12: an end by the castle's junction tower is that tower - no second one beside it; ct01 "a tower
            # at the end of the castle wall": only T12_END_JUNCTION_M counts as beside, not the 25 m spacing. An end and a
            # junction are drawn as full drums, `drum`)
            if gate_far(ex, ez, 4.0) and far(ex, ez, 3.0) and (
                    not t12 or far(ex, ez, T12_END_JUNCTION_M, kinds=("junction",))):
                towers.append({"x": round(ex, 2), "z": round(ez, 2), "kind": "end", **({"drum": True} if t12 else {})})
        if self.wall.get("shared"):
            # (PLAN_CT CT-6) the shared arc's towers are the castle's own (its would-be points), never town towers
            arcl = {tuple(map(tuple, a.coords)) for a in self.wall.get("castle_arc") or []}
            lines = [l for l in lines if tuple(map(tuple, l.coords)) not in arcl]
        for l in lines:
            cs = np.asarray(l.coords)
            closed = l.is_ring
            idx = range(len(cs) - 1) if closed else range(1, len(cs) - 1)
            for k in idx:
                a = cs[k - 1] if k > 0 else cs[-2]
                b, c2 = cs[k], cs[k + 1]
                if np.hypot(*(b - a)) < 1e-6 or np.hypot(*(c2 - b)) < 1e-6:
                    continue
                if _adiff(_brg(*(b - a)), _brg(*(c2 - b))) > 22.0:
                    x, z = float(b[0]), float(b[1])
                    if (gate_far(x, z, T12_TOWER_GATE_M) and far(x, z, T12_TOWER_MIN_M)) if t12 else (
                            gate_far(x, z, 10.0) and far(x, z, 10.0)):
                        towers.append({"x": round(x, 2), "z": round(z, 2), "kind": "corner"})
        if t12:
            # (PLAN_CT2 T12) towers spaced evenly between the line's anchors - its towers, its gates, its ends - about
            # T12_TOWER_SPAN_M apart and never past T12_TOWER_SPAN_MAX, none within T12_TOWER_MIN_M of another
            for l in lines:
                L = l.length
                anc = sorted({round(l.project(Point(q["x"], q["z"])), 2) for q in towers + gates
                              if l.distance(Point(q["x"], q["z"])) < 4.0} | (set() if l.is_ring else {0.0, round(L, 2)}))
                if not anc:
                    anc = [0.0]
                gaps = list(zip(anc, anc[1:] + ([anc[0] + L] if l.is_ring else [])))
                for s0, s1 in gaps:
                    g = s1 - s0
                    k = max(int(round(g / T12_TOWER_SPAN_M)) - 1, int(math.ceil(g / T12_TOWER_SPAN_MAX)) - 1, 0)
                    for m in range(1, k + 1):
                        p = l.interpolate((s0 + g * m / (k + 1)) % L)
                        if gate_far(p.x, p.y, T12_TOWER_GATE_M) and far(p.x, p.y, T12_TOWER_MIN_M):
                            towers.append({"x": round(p.x, 2), "z": round(p.y, 2), "kind": "interval"})
        for l in lines if not t12 else ():
            for s in np.arange(0.0, l.length, 40.0):
                p = l.interpolate(s)
                if gate_far(p.x, p.y, 14.0) and far(p.x, p.y, 18.0):
                    towers.append({"x": round(p.x, 2), "z": round(p.y, 2), "kind": "interval"})
        cl = [[[round(x, 2), round(z, 2)] for x, z in l.coords] for l in self.wall["lines"]]
        out = {"kind": self.wall["kind"], "form": self.wall.get("form", "round"),
               "line": cl,
               # (fix round C: the planned name of the stone actually built, alongside `line`)
               "lines": [list(map(list, l)) for l in cl],
               "poly": [[round(x, 2), round(z, 2)] for x, z in poly.exterior.coords],
               "gates": gates, "towers": towers}
        if self.wall.get("castle_arc"):
            # P4a (D17): which of `lines` is the arc round the joined castle's country side
            out["castle_arc"] = [[[round(x, 2), round(z, 2)] for x, z in l.coords]
                                 for l in self.wall["castle_arc"]]
        if self.wall.get("castle_arc") or self.wall.get("junctions"):
            out["junctions"] = [[round(x, 2), round(z, 2)] for x, z in self.wall.get("junctions") or []]
        if self.wall.get("castle_arc") and fit is not None and not fit.get("walled"):
            out["castle_arc_on_line"] = True     # (PLAN_FIT D3: the arc stands on the unwalled keep's reserved line)
        if self.wall.get("shared"):
            out["shared"] = self.wall["shared"]  # (PLAN_CT CT-6: the one arc town wall and castle curtain share)
        return out

    def walls_rec(self):
        """The layout's `walls` (P4b, R10): the wall a place was born with (`built` True), or for an
        unwalled-at-birth Town the DORMANT line its wall will take if it is ever raised (`built` False,
        P10 raises it). Every reader that asks "is it walled?" reads `built` (missing = True: old layouts)."""
        if self.wall is not None:
            w = self.walls_out()
            w["built"] = True
            return w
        if self.kind != "Town" or not DORMANT_WALLS:
            return None
        dw = self._dormant_wall()
        if dw is None:
            return None
        keep, self.wall = self.wall, dw
        try:
            w = self.walls_out()
        finally:
            self.wall = keep
        w["built"] = False
        return w

    def _dormant_wall(self):
        """P4b: the line round the FINISHED town - its streets, plots and buildings as they stand, none
        moved - the way walls were raised round towns that already stood: outside every building and
        plot of its core (pieces farther than 2 x DORMANT_WALL_JOIN off it stay outside, as suburbs),
        cut to a few straight stretches (_straighten), taking in any house it would cross; open where
        water or a cliff closes a side; a joined castle or a citadel wrapped by it, its country side
        part of the line (no hole: R10, D17). Its own stage rng. A self.wall-shaped dict, or None."""
        rng = self._r("dormant_wall")
        nmax = int(rng.choice((7, 8, 9, 10, 11, 12)))
        things = [p["poly"] for p in self.plots if not p.get("dead")]
        things += [_rect(b["x"], b["z"], b["w"], b["l"], b["angle"]) for b in self.buildings if not b.get("dead")]
        if not things:
            return None
        J = DORMANT_WALL_JOIN
        parts = _polys_of(unary_union([g.buffer(J, quad_segs=4) for g in things]))
        heart = ([Point(self.market["centre"])] if self.market else []) + [Point(self.N)]
        big = max(g.area for g in parts)
        keep = [g for g in parts if g.area >= 0.2 * big or any(g.distance(h) < 1.0 for h in heart)]
        # (the union of J-discs eroded by J - GAP still holds every GAP-disc: GAP off the core, gaps closed)
        core = unary_union(keep).buffer(-(J - DORMANT_WALL_GAP), quad_segs=4)
        pieces = [self._straighten(Polygon(g.exterior), nmax) for g in _polys_of(core)]
        poly = unary_union(pieces)
        cform = self.castle.get("form") if self.castle else None
        wc = self._fit_cut()
        st = self._ct_stand()
        if st is not None:
            # (PLAN_CT CT-6, D7) a rule-2 castle by its stand: the same bridge, wrap or own line as the built wall's
            wc, poly = None, self._castle_bridge(poly, DORMANT_CASTLE_PAD if st != "on_wall" else 0.0)
        elif cform in ("joined", "citadel"):
            # (PLAN_FIT D3: a fitted joined castle's reserve and moat; a fitted citadel's reserve - its poly)
            cw = (self.castle["poly"] if wc is None else wc).buffer(DORMANT_CASTLE_PAD, join_style=2)
            if self.water_main is not None and LineString([self.N, self.castle["centre"]]).intersects(self.water_main):
                poly = unary_union([poly, cw])      # (across the river: its own ring, never bridged)
                wc = None                           # (... and that ring kept whole)
            else:
                near = poly.intersection(cw.buffer(max(95.0, poly.distance(cw) + 40.0)))
                poly = unary_union([poly, unary_union([near, cw]).convex_hull])
        poly = poly.intersection(self.inner_box)
        if self.water_main is not None:
            poly = poly.difference(self.water_main.buffer(2.5))
        open_g = [self.water_all.buffer(3.5)] if self.water_all is not None else []
        if self.scarp_poly is not None:
            open_g.append(self.scarp_poly.buffer(4.0))   # (an end within 6 m of the cliff: the cliff takes over)
        if wc is not None:
            open_g.append(cw.buffer(1.0))     # (PLAN_FIT D3: open by the castle, its ends taken onto its towers)
        elif st == "on_wall":
            open_g.append(self._castle_open())    # (CT-6: open along the castle's ring, where the arc is)
        open_u = unary_union(open_g) if open_g else None
        tree = shapely.STRtree(things)
        from shapely.ops import linemerge
        lines = []
        for _ in range(40):
            polys = [Polygon(g.exterior) for g in _polys_of(poly) if g.area > 400.0]
            poly = unary_union(polys)
            ring = unary_union([LineString(g.exterior.coords) for g in polys])
            built = ring.difference(open_u) if open_u is not None else ring
            ls = _lines_of(built)
            lines = [l for l in (_lines_of(linemerge(ls)) if len(ls) > 1 else ls) if l.length > 20.0]
            if not lines:
                return None
            hit = [things[i] for i in tree.query(unary_union(lines), predicate="intersects")]
            if not hit:
                break
            poly = unary_union([poly] + [h.buffer(DORMANT_WALL_PAD, join_style=2) for h in hit])
            if self.water_main is not None:
                poly = poly.difference(self.water_main.buffer(2.5))
        ends = [tuple(map(float, c)) for l in lines if not l.is_ring for c in (l.coords[0], l.coords[-1])]
        water_open = self.water_all is not None and ring.intersects(self.water_all.buffer(3.5))
        scarp_open = self.scarp_poly is not None and ring.intersects(self.scarp_poly.buffer(4.0))
        form = "crest+water" if (scarp_open and water_open) else (
            "crest" if scarp_open else ("water" if water_open else "organic"))
        jt = {}
        if wc is not None:
            arcs, junctions = self._castle_snap(lines, ends, cw.buffer(1.0))
            jt = dict({"castle_arc": arcs} if arcs else {}, **({"junctions": junctions} if arcs or junctions else {}))
        elif st == "on_wall":
            arcs, junctions, shared = self._castle_join(lines, ends, poly)
            jt = dict({"castle_arc": arcs} if arcs else {}, **({"junctions": junctions} if junctions else {}),
                      **({"shared": shared} if shared else {}))
        return dict({"poly": poly, "lines": lines, "geom": unary_union(lines), "kind": "wall", "form": form,
                     "ends": ends, "rw": None}, **jt)

    def place_work_slots(self):
        """P4b (D4): a spare plot kept for each TOWN work the place could host, at most one each:
        an EXISTING spare row plot relabelled (no new geometry; never a lived-in building): `work_key`
        and the work's catalogue name, plot_state still spare (work_sites finds it; P5 builds on it).
        A watermill's plot lies within WORK_WATER_M of the river (else no mill slot), a windmill (the
        mill industry where no river plot is left) on any; a docks' within WORK_WATER_M of the quay or
        a landing (else none); the rest any remaining spare plot, nearest the town's heart first; a
        market charter only where there is no market place. Growth keeps at least half its spare
        houses (town_growth builds only on RESIDENTIAL names). No leat for an unbuilt mill."""
        if self.kind not in ("Town", "City") or not WORK_SLOTS:
            return
        spare = sorted((i for i, p in enumerate(self.plots) if not p.get("dead") and self._is_spare_plot(p)
                        and self.buildings[p["building"]]["name"] in ROW_HOUSES
                        and self.buildings[p["building"]].get("roster_index") is None),
                       key=lambda i: (float(self.plots[i]["d"]), i))
        budget = len(spare) // 2
        quay = [LineString(f["line"]) for f in self.features if f.get("kind") == "quay" and len(f["line"]) >= 2]
        quay += [Point(f["x"], f["z"]) for f in self.features if f.get("kind") == "landing"]
        quay_g = unary_union(quay) if quay else None

        def near(i, g):
            b = self.buildings[self.plots[i]["building"]]   # (the building itself by the water)
            return g is not None and g.distance(_rect(b["x"], b["z"], b["w"], b["l"], b["angle"])) <= WORK_WATER_M

        for key, name in WORK_SLOT_ORDER:
            if budget <= 0 or not spare:
                break
            if key == "market_charter" and self.market:
                continue
            pick = None
            if key in ("mill", "ind:mill"):
                pick = next((i for i in spare if near(i, self.river_poly)), None)
                name = "Watermill" if pick is not None else (None if key == "mill" else "Windmill")
                if name == "Windmill":
                    pick = spare[0]
            elif key == "harbour":
                pick = next((i for i in spare if near(i, quay_g)), None)
            else:
                pick = spare[0]
            if pick is None or name is None:
                continue
            spare.remove(pick)
            budget -= 1
            b = self.buildings[self.plots[pick]["building"]]
            # the slot keeps its HOUSE name and shape until the work stands: the client draws a
            # plot by its name, and a spare "Bakery" would read as a bakery that is not there
            # (town_plots.apply swaps the work's in when the slot is set built)
            b.update({"work_key": key, "work_name": name, "work_label": name,
                      "work_district": district_of(name), "work_shape": _catalog(name)[4]})

    def _estate_farm(self):
        """(PLAN_ESTATES E3) An estate's built ground and its centre: the castle's reserve, ward, moat and lots (as they
        stand: estate.dress keeps the fields off them), the point the woods and fields lie about - never the map's empty
        centre. None off an estate."""
        if not (self.estate and self.castle and self.castle.get("poly") is not None):
            return None
        parts = [self.castle["poly"]]
        if self.castle.get("moat") is not None:
            parts.append(self.castle["moat"])
        for lot in (self.castle.get("grounds") or {}).get("lots") or []:
            if len(lot.get("footprint") or ()) >= 3:
                parts.append(Polygon(lot["footprint"]).buffer(0))
        u = unary_union(parts).simplify(1.0)
        return u, np.asarray(self.castle["centre"], float)

    def ground_out(self):
        rng = self._r("ground")
        R, C = self.R, self.C
        base = "grass"
        if self.on_hills and self.woods_d < 0.15:
            base = "heath"
        if self.mtn and self.mtn[0] < 8 and self.on_hills:
            base = "rock"
        if self.woods_d > 0.5:
            base = "forest"
        town = []
        for p in self.plots:
            town.append(p["poly"])
        tu = (unary_union([p.buffer(11.0, quad_segs=2) for p in town]).buffer(11.0, quad_segs=3).simplify(2.0)
              if town else Point(self.N).buffer(60))
        farm = self._estate_farm()      # (PLAN_ESTATES E3) an estate's land is the castle's own, not the map centre's
        if farm is not None:
            tu, C = farm
        roads = (unary_union([LineString(w["pts"]).buffer(7.0, quad_segs=2) for w in self.ways]).simplify(1.0)
                 if self.ways else None)
        patches = []
        reach = max([math.hypot(*(np.array(p["poly"].centroid.coords[0]) - C)) for p in self.plots] + [80.0])
        if farm is not None:
            reach = max(80.0, math.hypot(*(np.array(tu.bounds[2:]) - np.array(tu.bounds[:2]))) / 2.0)
        woods_geo = []
        for k, v in enumerate(self.woods_oct):
            if v < 0.12:
                continue
            r0 = max(reach + 70.0, (1.05 - v * 0.55) * R)
            a0, a1 = k * 45.0 - 22.5, k * 45.0 + 22.5
            pts = []
            for a in np.linspace(a0, a1, 12):
                pts.append(C + _u(a) * (r0 * (1 + 0.08 * math.sin(math.radians(a) * 5 + rng.uniform(0, 6)))))
            for a in np.linspace(a1, a0, 12):
                pts.append(C + _u(a) * (2.2 if farm is None else 3.0) * R)     # (an estate's seat off centre: past every corner)
            woods_geo.append(Polygon(pts))
        if woods_geo:
            wg = unary_union(woods_geo).buffer(15).buffer(-15)
            wg = wg.difference(tu)
            if roads is not None:
                wg = wg.difference(roads)
            if self.water_all is not None:
                wg = wg.difference(self.water_all.buffer(8))
            wg = wg.intersection(self.mapbox)
            for g in _polys_of(wg):
                if g.area > 900:
                    patches.append({"kind": "woods", "poly": g})
        # open fields beyond the crofts
        if True:
            fr0 = tu.buffer(25.0 if farm is None else 6.0)      # (an estate's fields to 6 m off the moat and lots)
            # the open fields lie along the roads out of the place and round it, not in a disc
            reachf = 230.0 if self.kind == "Village" else (260.0 if self.kind == "Town" else 340.0)
            spine = unary_union([LineString(w["pts"]).buffer(reachf * rng.uniform(0.7, 1.1))
                                 for w in self.ways if w["type"] not in CROSSING_TYPES])
            ann = unary_union([spine, tu.buffer(reachf)]).simplify(8.0).difference(fr0)
            for p in patches:
                ann = ann.difference(p["poly"])
            if roads is not None:
                ann = ann.difference(roads)
            if self.water_all is not None:
                ann = ann.difference(self.water_all.buffer(10))
            if self.wall is not None:
                ann = ann.difference(self.wall["poly"].buffer(10))
            if self.castle:
                ann = ann.difference(self.castle["poly"].buffer(20))
            if self.scarp_poly is not None:
                ann = ann.difference(self.scarp_poly)      # nobody ploughs a cliff
            ann = ann.intersection(self.mapbox)
            for g in _polys_of(ann):
                if g.area > 2500:
                    patches.append({"kind": "fields", "poly": g, "strip_deg": round(rng.uniform(0, 180), 1)})
        if self.river is not None:
            mud = self.river_poly.buffer(9.0).difference(self.river_poly).intersection(self.mapbox)
            if roads is not None:
                mud = mud.difference(roads)
            for g in _polys_of(mud):
                if g.area > 50:
                    patches.append({"kind": "mud", "poly": g})
        if self.sea is not None and self.coast["kind"] in ("beach", "shore"):
            sand = self.sea.buffer(26.0 if self.coast["kind"] == "beach" else 10.0).difference(self.sea).intersection(self.mapbox)
            for g in _polys_of(sand):
                if g.area > 50:
                    patches.append({"kind": "sand", "poly": g})
        if self.sea is not None and self.coast["kind"] == "cliff":
            rock = self.sea.buffer(22.0).difference(self.sea).intersection(self.mapbox)
            for g in _polys_of(rock):
                patches.append({"kind": "rock", "poly": g})
        if self.crag and self.scarp_poly is None:
            # B1's painted cliff face, kept only where the land has no real scarp to draw
            K = self.crag["centre"]
            cd = _u(self.crag["cliff"])
            face = Point(K + cd * self.crag["r"] * 0.45).buffer(self.crag["r"] * 0.22)
            face = face.difference(tu.buffer(-15))
            for g in _polys_of(face):
                patches.append({"kind": "rock", "poly": g})
        if self.scarp_poly is not None:
            # PLAN_C C1 / AFTER ARGON 10: the scarp rides in the layout (validate_layout reads it);
            # a patch is a plain ring, so a scarp holding a hole is cut into pieces without one
            for g in _no_holes(self.scarp_poly):
                if g.area >= 1.0:
                    patches.append({"kind": "scarp", "poly": g})
        return {"kind": base, "patches": patches}

    # ------------------------------------------------------------------------------------
    def _water_out(self):
        """The layout's `water` record (output); layout_water() of it is THE water the client draws and the
        probes test, which the deck pass and the shore seating measure against (water_all also holds the sea's
        outlying pieces and islands the export leaves out)."""
        r2 = lambda v: round(float(v), 2)  # noqa: E731
        water = {"river": None, "coast": None, "streams": []}
        if self.river:
            lnc = LineString(self.river["line"]).intersection(self.mapbox.buffer(1.0))
            ln = max(_lines_of(lnc), key=lambda l: l.length) if _lines_of(lnc) else LineString(self.river["line"])
            pts = np.array(ln.coords)
            lv = np.interp(shapely.line_locate_point(LineString(self.river["line"]), shapely.points(pts)),
                           self.river["cum"], self.river["levels"])
            water["river"] = {"line": [[r2(x), r2(z)] for x, z in pts], "width": r2(self.river["W"]),
                              "level": r2(float(np.mean(lv))), "levels": [r2(v) for v in lv],
                              "flow_bearing_deg": r2(self.river["flow"]), "form": self.river["form"],
                              "through": bool(self.river["through"])}
        for t in self.tribs:
            lnc = LineString(t["line"]).intersection(self.mapbox.buffer(1.0))
            for l in _lines_of(lnc):
                water["streams"].append({"line": [[r2(x), r2(z)] for x, z in l.coords], "width": r2(t["W"])})
        if self.sea is not None:
            sea = max(_polys_of(self.sea), key=lambda g: g.area)
            water["coast"] = {"kind": "lake" if self.coast["lake"] else self.coast["kind"],
                              "lake": self.coast["lake"],
                              "bearing_deg": r2(self.coast["bearing"]),
                              "line": [[r2(x), r2(z)] for l in _lines_of(self.coastline) for x, z in l.coords],
                              "poly": [[r2(x), r2(z)] for x, z in sea.exterior.coords], "level": 0.0}
        return water

    def output(self):
        r2 = lambda v: round(float(v), 2)  # noqa: E731
        roads = []
        for w in self.ways:
            p = w["pts"]
            for k in range(len(p) - 1):
                a, b = p[k], p[k + 1]
                if a[0] == b[0] and a[1] == b[1]:
                    continue
                seg = {"x1": r2(a[0]), "z1": r2(a[1]), "x2": r2(b[0]), "z2": r2(b[1]),
                       "type": w["type"], "width": round(2 * ROAD_HW.get(w["type"], 3.0), 1)}
                if w["type"] in CROSSING_TYPES:
                    seg["carries"] = w.get("carries") or "street"
                roads.append(seg)
        # founded order over every plot by network distance
        live = [i for i, p in enumerate(self.plots) if not p.get("dead")]
        pmap = {i: k for k, i in enumerate(live)}
        # (fix round C + F3-A: every built plot is founded before any spare one, and in a walled
        # place intramural plots precede extramural ones before ordering by network distance)
        order = sorted(live, key=lambda i: (1 if self._is_spare_plot(self.plots[i]) else 0,
                                            0 if self._in_wall(self.plots[i]) else 1,
                                            self.plots[i]["d"], i))
        founded = {i: k for k, i in enumerate(order)}
        blds = []
        bidx = {}
        for k, b in enumerate(self.buildings):
            if b.get("dead"):
                continue
            bidx[k] = len(blds)
            rec = {kk: v for kk, v in b.items() if not kk.startswith("_") and kk != "dead"}
            for kk in ("x", "z", "w", "l", "angle", "door_x", "door_z"):
                # 3 decimals: a row's shared side walls rounded to 2 overlap by 0.1-0.2 m2
                rec[kk] = round(float(rec[kk]), 3)
            rec["founded"] = founded.get(b.get("plot"), 0)
            rec["plot"] = pmap.get(b.get("plot"))
            blds.append(rec)
        # row touches
        self._touches(blds)
        plots = []
        for i in live:
            p = self.plots[i]
            bi = p.get("building")
            state = blds[bidx[bi]]["plot_state"] if bi is not None else "spare"
            plots.append({"poly": [[r2(x), r2(z)] for x, z in list(p["poly"].exterior.coords)[:-1]],
                          "founded": founded[i], "state": state, "kind": p["kind"],
                          "building": bidx.get(bi)})
        water = self._water_out()
        entries = []
        for e, i in zip(self.entries, self.entry_nodes):
            entries.append({"bearing_deg": r2(e["bearing"]), "class": e["cls"],
                            "to_ids": e["to_ids"], "bearings": [r2(b) for b in e["bearings"]],
                            "x": r2(e["pt"][0]), "z": r2(e["pt"][1]),
                            "road_type": self.road_type_for(e, e in self.prim),
                            "shifted_deg": e["shift"], "joined": i is not None,
                            "primary": e in self.prim})
        greens = [{"kind": g["kind"], "poly": [[r2(x), r2(z)] for x, z in g["poly"].exterior.coords]}
                  for g in self.greens]
        ground = self.ground_out()
        gpatch = []
        for p in ground["patches"]:
            rec = {"kind": p["kind"], "poly": [[r2(x), r2(z)] for x, z in p["poly"].exterior.coords]}
            if "strip_deg" in p:
                rec["strip_deg"] = p["strip_deg"]
            gpatch.append(rec)
        walls = self.walls_rec()      # (before the castle feature: a dormant line's junctions are its too, review A2)
        feats = list(self.features)
        if self.castle:
            cpo = max(_polys_of(self.castle["poly"]), key=lambda g: g.area)     # (a fitted reserve may be in parts)
            feats.append({"kind": "castle", "poly": [[r2(x), r2(z)] for x, z in cpo.exterior.coords],
                          "gate": [r2(self.castle["gate"][0]), r2(self.castle["gate"][1])],
                          "bearing_deg": r2(self.castle["bearing"]), "x": r2(self.castle["centre"][0]),
                          "z": r2(self.castle["centre"][1])})
            if self.castle.get("real"):
                # P4a: the real castle (setting['castle']): its form and fort, the grounds kept for
                # it, the terrace level (m), the compass way its gate faces (toward the town; the
                # castle plan's gate side turns to it), and the open country side behind it
                cf = feats[-1]
                cf.update({"form": self.castle["form"], "fort_id": self.castle["fort_id"],
                           "grounds_m": r2(self.castle["grounds_m"]),
                           "facing_deg": r2(_brg(*self.castle["toward"])),
                           "z_m": r2(self.castle.get("z", 0.0)),
                           "gate_z_m": r2(self.castle.get("gate_z", self.castle.get("z", 0.0))),
                           "true_dist_m": r2(self.castle["true_dist_m"]),
                           "plan_dist_m": r2(float(np.hypot(*(self.castle["centre"] - self.C)))),
                           "roads_out": [r2(b) for b in self.castle["roads_out"]],
                           "roads_out_ids": list(self.castle.get("roads_out_ids") or [])})
                if self.castle.get("spot") is not None:
                    cf["spot"] = self.castle["spot"]      # (PLAN_CT CT-1) a rule-2 seat's spot (D9's stamp reads it)
                if self.castle.get("shadow") is not None:
                    cf["country"] = [[r2(x), r2(z)] for g in _polys_of(self.castle["shadow"])[:1]
                                     for x, z in g.exterior.coords]
                # (P4a fix F7) the two points where the town curtain meets the castle's arc: the
                # castle plan's curtain passes through them (PLAN_P4C A9)
                cf["junctions"] = [[r2(x), r2(z)] for x, z in (self.wall or walls or {}).get("junctions") or []]
                fit = self.castle.get("fit")
                if fit is not None:
                    # (PLAN_FIT D3) the fitted castle: the facing its first build was given (a rebuild reads the
                    # same), and its enclosure in the town's frame (polygons of rings; towers [x, z, diam])
                    kx, kz = (float(v) for v in self.castle["centre"])

                    def tf(rec):
                        return [[[[r2(x + kx), r2(z + kz)] for x, z in rg] for rg in p] for p in rec or []]
                    cf.update({"fit": True, "facing_deg": r2(fit["facing_deg"]), "walled": bool(fit.get("walled")),
                               "reserve": [[[[r2(x), r2(z)] for x, z in rg.coords] for rg in (g.exterior, *g.interiors)]
                                           for g in _polys_of(self.castle["poly"])],
                               "ward": tf(fit["ward"]), "moat": tf(fit["moat"]),
                               "bound": tf(fit["bound"]), "forecourt": tf(fit["forecourt"]),
                               "gate_mouth": [r2(fit["gate"][0] + kx), r2(fit["gate"][1] + kz)],
                               "towers": [[r2(x + kx), r2(z + kz), r2(w)] for x, z, w in fit.get("towers") or []],
                               "gate_towers": [[r2(x + kx), r2(z + kz), r2(w)]
                                               for x, z, w in fit.get("gate_towers") or []]})
                    if self.castle.get("moat_rec") is not None:
                        # (PLAN_CT2 T1) the town's own moat: its LayoutMoat record (castleMoat.ts's shape, town metres)
                        # and its band as polygons
                        cf.update({"moat": self.castle["moat_rec"],
                                   "moat_band": [[[[r2(x), r2(z)] for x, z in rg.coords] for rg in (g.exterior, *g.interiors)]
                                                 for g in _polys_of(self.castle["moat"])]})
                    if self.castle.get("grounds") is not None:
                        cf.update(self.castle["grounds"])     # (PLAN_CT2 T2: lots, ways, lots_dropped; town metres)
                        # (PLAN_CT2 T3) its floor on the town's ground: the ward, the pads, the graded ways
                        from db import town_castle
                        cf.update(town_castle.lay_floor(self))
                    if self.castle.get("street_end") is not None:
                        cf.update(self._castle_exports(fit))
                    if (walls or {}).get("shared"):
                        cf["shared"] = walls["shared"]     # (PLAN_CT CT-6, D7: town_joint carries it to the fort)
        if self.arch in ("river_loop", "loop_city") and getattr(self, "loop", None):
            feats.append({"kind": "river_loop", "x": r2(self.loop["centre"][0]), "z": r2(self.loop["centre"][1]),
                          "r": r2(self.loop["r"]), "neck": [r2(self.loop["neck"][0]), r2(self.loop["neck"][1])],
                          "incised": self.landform == "incised_loop"})
        if self.market:
            mp = self.market["poly"]
        legacy_coast = bool(self.st.get("coast") and (self.st["coast"].get("dist") or 99) <= 6.0)
        rvs = self.st.get("river") or {}
        legacy_river = bool(rvs and (rvs.get("through") or (rvs.get("dist") or 99) <= 5.0))
        layout = {
            "version": LAYOUT_VERSION,
            "name": f"{self.kind}_{self.sid}",
            "size": self.size,
            "kind": self.kind,
            "elevation_type": "hills" if self.on_hills else "plains",
            "has_coast": legacy_coast,
            "has_river": legacy_river,
            "seed": int(self.seed),
            "archetype": self.arch,
            "archetype_fits": self.arch_fits,
            "archetype_why": self.arch_why,
            "landform": self.landform,
            "nucleus": [r2(self.N[0]), r2(self.N[1])],
            "entries": entries,
            "buildings": blds,
            "roads": roads,
            "plots": plots,
            "water": water,
            "crossings": self.crossings_out(),
            "walls": walls,
            "greens": greens,
            "ground": {"kind": ground["kind"], "patches": gpatch},
            "features": feats,
            "unplaced": self.unplaced,
            "notes": self.notes,
        }
        if self.wall is not None and self._t12():
            # (PLAN_CT2 T14) the scene draws a house's croft as far back as its served plot (the long burgage yard)
            layout["burgages"] = True
        return layout

    def _touches(self, blds):
        """row_touch {left, right} as seen from the street facing the door."""
        fps = [_rect(b["x"], b["z"], b["w"], b["l"], b["angle"]) for b in blds]
        tree = shapely.STRtree(fps)
        for i, b in enumerate(blds):
            if b["plot_state"] != "built" and b["plot_state"] != "spare":
                continue
            ctr = np.array([b["x"], b["z"]])
            door = np.array([b["door_x"], b["door_z"]])
            face = _unit(ctr - door)            # facing the facade from the street
            left = np.array([face[1], -face[0]])
            for j in tree.query(fps[i].buffer(0.08)):
                j = int(j)
                if j == i:
                    continue
                inter = fps[i].buffer(0.06, join_style=2).intersection(fps[j].buffer(0.06, join_style=2))
                # a shared side wall: the 12 cm overlap of the skins runs half a side or more
                if inter.is_empty or inter.area < 0.06 * min(b["l"], blds[j]["l"]):
                    continue
                side = np.dot(np.array([blds[j]["x"], blds[j]["z"]]) - ctr, left)
                if side > 0:
                    b["row_touch"]["left"] = True
                else:
                    b["row_touch"]["right"] = True

    # ------------------------------------------------------------------------------------
    def heightfield(self):
        hf = self._hf_ground()
        if (self.castle or {}).get("grounds") is not None:
            from db import town_castle
            town_castle.lay_floor(self)       # (once: output() has laid it, as a rule)
        fl = (self.castle or {}).get("floor_patch")
        if fl is not None:      # (PLAN_CT2 T3) the castle's floor (town_castle.lay_floor), a window of the ground
            (i0, j0), patch = fl
            hf = hf.copy()
            hf[i0:i0 + patch.shape[0], j0:j0 + patch.shape[1]] = patch
        return (hf / HEIGHT_SCALE).astype(np.float32)

    def _hf_ground(self):
        """The town's 1 m ground in metres (heightfield()'s, before the castle's floor and the scale)."""
        S, c = self.size, self.c
        g = (np.arange(S, dtype=np.float32) + 0.0) / c
        GZ, GX = np.meshgrid(g, g, indexing="ij")
        hf = ndimage.map_coordinates(self.h.astype(np.float32), [GZ, GX], order=1, mode="nearest")
        from PIL import Image, ImageDraw
        if self.river_poly is not None or self.streams is not None:
            img = Image.new("L", (S, S), 0)
            dr = ImageDraw.Draw(img)
            for g_ in _polys_of(self.river_poly) + _polys_of(self.streams):
                dr.polygon([(x, z) for x, z in g_.exterior.coords], fill=255)
            mask = np.array(img) > 0
            band_img = Image.new("L", (S, S), 0)
            bd = ImageDraw.Draw(band_img)
            if self.river_poly is not None:
                for g_ in _polys_of(self.river_poly.buffer(10.0)):
                    bd.polygon([(x, z) for x, z in g_.exterior.coords], fill=255)
            band = np.array(band_img) > 0
            if self.lvl is not None:
                lv = np.nan_to_num(self.lvl, nan=0.0).astype(np.float32)
                lvf = ndimage.map_coordinates(lv, [GZ, GX], order=1, mode="nearest")
                valid = ndimage.map_coordinates(np.isfinite(self.lvl).astype(np.float32), [GZ, GX], order=1) > 0.99
                hf = np.where(mask & valid, np.minimum(hf, lvf - 1.6), hf)
                near = valid & ~mask & band
                hf = np.where(near, np.maximum(hf, lvf + 0.5), hf)
                hf = np.where(mask & ~valid, hf - 2.0, hf)
            else:
                hf = np.where(mask, hf - 2.0, hf)
        if self.sea is not None:
            img = Image.new("L", (S, S), 0)
            dr = ImageDraw.Draw(img)
            for g_ in _polys_of(self.sea):
                dr.polygon([(x, z) for x, z in g_.exterior.coords], fill=255)
            sm = np.array(img) > 0
            hf = np.where(sm, np.minimum(hf, -1.0), np.maximum(hf, 0.4))
        return hf


def hw_of(A):
    return A[:, 8]


def generate_town_layout(settlement_id, kind, setting, roster, *, seed=None, heightfield=False,
                         seat=None, archetype=None):
    """The layout v2 dict for a place (see the module docstring for the contract).

    settlement_id: the place's id (seeds everything). kind: 'Village' | 'Town' | 'City'.
    setting: the settlement_setting record (v1; v2 fields `roads[].is_seat_fort` / `to_type` are
    read when present). roster: the charter's building list ([{name, category, subcategory}]) -
    None draws `charter_roster(settlement_id, kind, setting)`. seed: overrides the id-derived
    seed. heightfield=True returns (layout, heightfield float32 [size, size]). seat: the blob's
    `seat` flag (castle-gate towns); `setting['seat']` is read too. archetype: a bench/probe hook
    forcing one of ARCHETYPES[kind] (a site that cannot take it falls back, with a note); the game
    never passes it.
    """
    if roster is None:
        roster = charter_roster(settlement_id, kind, setting)
    # fix round C: a place whose streets cannot seat its houses and the spare plots growth needs
    # is laid again, deterministically, with more lanes (_Plan.extra_lanes; at most twice)
    cst = (setting or {}).get("castle")
    castled = isinstance(cst, dict) and cst.get("form") in ("joined", "citadel")
    # (P4a fix F1: a castle town's ground is the castle's too: it may open two tiers more)
    for extra in range(5 if castled else 3):
        P = _plan_pass(settlement_id, kind, setting, roster, seed, seat, archetype, extra)
        short = (P.spare_row_count() < P.n_spare_target
                 or any(u.get("reason") == "street frontage ran out" for u in P.unplaced))
        if not short:
            break
    if extra:
        P._note_once("laid again with %d more lane tier%s: the streets ran out of frontage"
                     % (extra, "s" if extra > 1 else ""))
    P.place_work_slots()     # (P4b: labels spare plots only; the dormant wall is drawn in output, last)
    layout = P.output()
    if heightfield:
        return layout, P.heightfield()
    return layout


def _plan_pass(settlement_id, kind, setting, roster, seed, seat, archetype, extra):
    P = _Plan(settlement_id, kind, setting, roster, seed)
    P._seat_flag = bool(seat)
    P.force_arch = archetype
    P.extra_lanes = extra
    P.site()
    P.coast_facts()
    P.river_facts()
    P.choose_archetype()
    P.build_water()
    P.entry_points()
    P.choose_nucleus()       # the anchors and a provisional nucleus (AFTER ARGON revC 2)
    P.build_terrain()
    P.settle_nucleus()       # the nucleus proper, on the land
    P.skeleton()
    P.network(P.lines)
    P.wander_approaches()
    P.net_dist()
    P.obstacles()
    P.frontage()
    P.place_specials("core")
    P.place_rows()
    P.place_specials("fringe")
    P.top_up_spares()        # (fix round C: the fringe may have taken spare plots)
    if P.castle and P.castle.get("house"):
        # (PLAN_CT2 T2, hook (b)) a castle IN its town (T2c: or apart beside it): its outbuildings and ways in town
        # metres, off every street, plot and wall laid above (a no-op for anything T1 did not lay out)
        from db import town_castle
        try:
            town_castle.lay_grounds(P)
        except Exception as exc:      # (the castle's grounds never cost the town its plan: the feature goes without them)
            P.castle.pop("grounds", None)
            P.notes.append("castle grounds failed: %s: %s" % (type(exc).__name__, exc))
    P.t14_burgages()         # (PLAN_CT2 T14: a rule-2 walled town's yards run back; a no-op anywhere else)
    P.spurs_and_trim()
    P.waterside_decks()      # (the user, 11-15: a pier goes into the water, a boathouse has water access)
    return P


# ----------------------------------------------------------------------------------------
# invariants (town_plan_probe and town_plan_bench both run these)
# ----------------------------------------------------------------------------------------
def town_joint(layout):
    """P4a fix F6 (PLAN_P4C A9): the seat town's placement of its joined or citadel castle, as
    the castle plan (P4c) reads it - in the town plan's metres (`size` square, x east, z south):
    the compass way the gate faces (toward the town), the castle's bearing and its distances from
    the town's centre, the terrace level, the reserved grounds square (`reserved`), the gate, and
    the junctions where the town curtain meets the castle's arc (its curtain passes through
    them). Pure on the layout, so the forge (stored on the fort's blob as `town_joint`) and the
    lazy path (town_joint(town_layout.plan_v2(seat id, kind, seat blob))) give the same record.
    None for a town with no real castle."""
    cf = next((f for f in (layout or {}).get("features") or []
               if f.get("kind") == "castle" and f.get("form") in ("joined", "citadel")), None)
    if cf is None:
        return None
    if cf.get("fit"):
        # (PLAN_FIT D3) a fitted castle: `reserved` is its bound (what a rebuild may fill), one ring as before;
        # `bound` whole (polygons of rings), and `fit` keys the rebuild's branches (castle_grammar.curtain).
        # `gate` stays the street's end (where the castle's road meets the town street: castle_grounds reads it so);
        # `gate_mouth` is the castle's own gate in the ward (review A2: a rebuild pins its gate run to it)
        bd = cf.get("bound") or []
        big = max(bd, key=lambda p: Polygon(p[0]).area) if bd else None
        return dict(town_joint(dict(layout, features=[dict(cf, fit=False)])), fit=True, bound=bd,
                    reserved=big[0] if big else cf.get("poly"), gate_mouth=cf.get("gate_mouth"),
                    # (PLAN_CT CT-5, D9) a rule-2 seat: the spot, the frame's turn (castle_site.frame_turn reads it),
                    # the stand, the gate street's end and its way out to the window's edge
                    **{k: cf[k] for k in ("spot", "turn_deg", "stand", "street_end", "gate_way", "shared") if k in cf})
    return {"v": 1, "form": cf["form"], "fort_id": cf.get("fort_id") or "", "size": layout.get("size"),
            "facing_deg": cf.get("facing_deg"), "bearing_deg": cf.get("bearing_deg"),
            "plan_dist_m": cf.get("plan_dist_m"), "true_dist_m": cf.get("true_dist_m"),
            "z_m": cf.get("z_m"), "gate_z_m": cf.get("gate_z_m"),
            "grounds_m": cf.get("grounds_m"), "centre": [cf.get("x"), cf.get("z")],
            "gate": cf.get("gate"), "junctions": cf.get("junctions") or [],
            "reserved": cf.get("poly"), "country": cf.get("country")}


CASTLE_GROUND_PAD_M = 60.0      # (CT-2) the packet's reach past 0.75 x the castle's ceiling grounds (a turned square)


def castle_ground(settlement_id, kind, setting, roster, spot=None, seat=False):
    """(PLAN_CT D5, CT-2) A rule-2 seat castle's GROUND PACKET: the seat town's own plan run through its terrain stages
    (site .. choose_nucleus, so place_castle stands at the stamped spot and lays the natural ground; no terrace, no
    street) and its NATURAL ground cut round the spot - the castle is shaped on the very ground the town is drawn on.
    The town's fit is left out (the natural ground never depends on it: one packet before and after the fit, R1).
    Pure. -> {v, k (the spot, town metres), c, origin + hf (the natural heightfield in METRES, 1 m, the town's own
    heightfield() on the unterraced ground), g_origin + rasters (h_land, grade_land, wet, stream_cells, scarp on the
    town's grid, read off the natural ground as castle_spot read them), water_all, river_poly, sea, scarp_poly,
    streams (whole, town metres), river {line UNCLIPPED, W, cum, levels, ...}, coast_kind, landform, spot,
    toward_deg (the spot to the nucleus)}. castle_site moves it into the castle's frame."""
    st = dict(setting or {})
    cs = {k: v for k, v in (st.get("castle") or {}).items() if k != "fit"}
    if spot is not None:
        cs["spot"] = spot
    st["castle"] = cs
    P = _Plan(settlement_id, kind, st, roster, None)
    P._seat_flag, P.force_arch, P.extra_lanes = bool(seat), None, 0
    for stage in (P.site, P.coast_facts, P.river_facts, P.choose_archetype, P.build_water, P.entry_points,
                  P.choose_nucleus):
        stage()
    if getattr(P, "_h_natural", None) is None or not (P.castle or {}).get("spot"):
        raise ValueError("the town planned no castle at a spot")
    m = P._ground_measures(P._h_natural)
    P.h = P._h_natural
    hf = (P.heightfield() * HEIGHT_SCALE).astype(np.float32)
    K = np.asarray(P.castle["centre"], dtype=float)
    from db.settlement_setting import FORT_GROUNDS_BY_TIER     # (the fort's own ceiling: its grounds may outgrow the town's)
    r = 0.75 * max(float(cs.get("grounds_m") or 0.0),
                   FORT_GROUNDS_BY_TIER[max(1, min(5, int(cs.get("tier") or 2)))]) + CASTLE_GROUND_PAD_M
    x0, z0 = (max(0, int(math.floor(K[i] - r))) for i in (0, 1))
    x1, z1 = (min(P.size, int(math.ceil(K[i] + r)) + 1) for i in (0, 1))
    c = P.c
    j0, i0 = max(0, int(math.floor(x0 / c))), max(0, int(math.floor(z0 / c)))
    j1, i1 = min(P.n, int(math.ceil(x1 / c)) + 1), min(P.n, int(math.ceil(z1 / c)) + 1)
    ras = {k: np.ascontiguousarray(m[k][i0:i1, j0:j1]) for k in ("h_land", "grade_land", "wet", "stream_cells", "scarp")}
    rv = None
    if P.river:
        rv = {k: v for k, v in P.river.items() if k in ("line", "W", "cum", "levels", "flow", "form", "through")}
        rv["line"] = [[float(q[0]), float(q[1])] for q in P.river["line"]]
    return {"v": 1, "town_id": str(settlement_id), "k": [float(K[0]), float(K[1])], "c": float(c),
            "origin": [x0, z0], "hf": np.ascontiguousarray(hf[z0:z1, x0:x1]), "g_origin": [j0 * c, i0 * c],
            "rasters": ras, "water_all": P.water_all, "river_poly": P.river_poly, "sea": P.sea,
            "scarp_poly": m.get("scarp_poly"), "streams": P.streams, "river": rv,
            "coast_kind": (P.coast or {}).get("kind"), "landform": P.landform, "spot": P.castle["spot"],
            "toward_deg": float(_brg(*(np.asarray(P.N, dtype=float) - K)))}


def layout_water(layout):
    polys = []
    w = layout.get("water") or {}
    r = w.get("river")
    if r:
        polys.append(LineString(r["line"]).buffer(r["width"] / 2.0, cap_style=2, join_style=1))
    for s in w.get("streams") or []:
        polys.append(LineString(s["line"]).buffer(s["width"] / 2.0, cap_style=2))
    c = w.get("coast")
    if c:
        p = Polygon(c["poly"])
        polys.append(p if p.is_valid else p.buffer(0))
    return unary_union(polys) if polys else None


def is_hemmed_causeway(sub_ln, size, water=None, wall_keepout=None, other_roads=None, scarp=None,
                       road_clear=WANDER_ROAD_CLEAR_MIN):
    """F3-B3: True when `sub_ln` runs along a hemmed causeway / embankment corridor where water,
    walls, scarps, map border, or adjacent roads on BOTH sides leave less than
    WANDER_CAUSEWAY_MAX_ROOM (2.0 m) of legal lateral room across >= 65% of its interior and leave
    no clear pocket >= 95 m long."""
    if sub_ln is None or sub_ln.is_empty:
        return False
    pts = np.asarray(sub_ln.coords, dtype=float)
    if len(pts) < 2:
        return False
    ln = _Line(pts)
    L = ln.L
    if L <= 36.0:
        return False
    n_st = max(9, int(math.ceil((L - 32.0) / 10.0)) + 1)
    ss = np.linspace(16.0, L - 16.0, n_st)
    base = np.array([ln.pt(float(s)) for s in ss], dtype=float)
    nrm = np.array([_perp(ln.tan(float(s), 12.0)) for s in ss], dtype=float)
    b_pts = shapely.points(base)
    d_water_b = shapely.distance(water, b_pts) if water is not None else np.full(n_st, 1e4)
    d_road_b = shapely.distance(other_roads, b_pts) if other_roads is not None else np.full(n_st, 1e4)
    req_w = np.minimum(WANDER_WATER_CLEAR_MIN, np.maximum(0.5, d_water_b - 0.1))
    req_r = np.minimum(float(road_clear), np.maximum(2.0, d_road_b - 0.25))

    def _side_blocked(sgn):
        q = base + nrm * (sgn * WANDER_CAUSEWAY_MAX_ROOM)
        q_edge = np.minimum(np.minimum(q[:, 0], size - q[:, 0]),
                            np.minimum(q[:, 1], size - q[:, 1]))
        blk = q_edge < ROAD_EDGE_MIN
        q_pts = shapely.points(q)
        if water is not None:
            blk |= shapely.distance(water, q_pts) < req_w
        if scarp is not None:
            blk |= shapely.intersects(scarp, q_pts)
        if wall_keepout is not None:
            blk |= shapely.intersects(wall_keepout, q_pts)
        if other_roads is not None:
            blk |= shapely.distance(other_roads, q_pts) < req_r
        return blk

    both_blk = _side_blocked(1.0) & _side_blocked(-1.0)
    if float(np.mean(both_blk)) < 0.65:
        return False
    ds = float(ss[1] - ss[0]) if len(ss) > 1 else 0.0
    max_clear = 0
    cur_clear = 0
    for b in both_blk:
        if not b:
            cur_clear += 1
            if cur_clear > max_clear:
                max_clear = cur_clear
        else:
            cur_clear = 0
    return (max_clear * ds) < 95.0


def footprint(b):
    return _rect(b["x"], b["z"], b["w"], b["l"], b["angle"])


def span_limit(b):
    """The height a footprint may span (fix round C, item D): a row house HOUSE_MAX_SPAN; a
    landmark, whose floor may step, LANDMARK_SPAN_GRADE of its longer side (never less)."""
    if (b.get("role") or "row") == "row":
        return HOUSE_MAX_SPAN
    return max(HOUSE_MAX_SPAN, LANDMARK_SPAN_GRADE * max(float(b["w"]), float(b["l"])))


def validate_layout(layout, setting=None, roster=None):
    """Every breach of the layout v2 invariants, as strings (empty = clean)."""
    errs = []
    S = layout["size"]
    C = S / 2.0
    if layout.get("version") != LAYOUT_VERSION:
        errs.append("version is not 2")
    if setting and setting.get("map_radius"):
        if S != int(round(2 * float(setting["map_radius"]) / WORLD_PER_M)):
            errs.append("size %s != round(2 * map_radius / 0.015)" % S)
    water = layout_water(layout)
    mapb = box(0, 0, S, S)
    blds = layout["buildings"]
    fps = [footprint(b) for b in blds]
    for i, (b, fp) in enumerate(zip(blds, fps)):
        if not mapb.contains(fp):
            errs.append("building %d (%s) leaves the map" % (i, b["name"]))
        if water is not None and fp.intersection(water).area > 0.5:
            errs.append("building %d (%s) stands in water" % (i, b["name"]))
    # PLAN_C C3 / AFTER ARGON 10: no footprint over the slope limit, none on a scarp - checked
    # from what the layout carries (each slot's max_grade / h_span, the scarp patches), so no
    # heightfield is needed here
    scs = []
    for p in (layout.get("ground") or {}).get("patches") or []:
        if p.get("kind") == "scarp" and len(p.get("poly") or []) >= 3:
            g = Polygon(p["poly"])
            scs.append(g if g.is_valid else g.buffer(0))
    scarp = unary_union(scs) if scs else None
    for i, (b, fp) in enumerate(zip(blds, fps)):
        g = b.get("max_grade")
        if g is None or b.get("h_span") is None:
            # (fix round C: a slot without its slope measure is a breach, not a pass)
            errs.append("building %d (%s) carries no max_grade / h_span" % (i, b["name"]))
        if g is not None and g > HOUSE_MAX_GRADE + 5e-4:
            errs.append("building %d (%s) stands on a %.2f grade (limit %.2f)" % (i, b["name"], g, HOUSE_MAX_GRADE))
        hs = b.get("h_span")
        if hs is not None and hs > span_limit(b) + 5e-3:
            errs.append("building %d (%s) spans %.1f m of height (limit %.1f)" % (i, b["name"], hs, span_limit(b)))
        if scarp is not None and fp.intersection(scarp).area > 0.5:
            errs.append("building %d (%s) stands on a scarp" % (i, b["name"]))
        if b.get("name") in LANDMARK_MIN_DIMS:
            min_a, min_b = sorted(LANDMARK_MIN_DIMS[b["name"]])
            ba, bb = sorted((float(b["w"]), float(b["l"])))
            if ba + 1e-3 < min_a or bb + 1e-3 < min_b:
                errs.append("building %d (%s) is %.1f x %.1f m (catalog minimum %.0f x %.0f m)"
                            % (i, b["name"], b["w"], b["l"], min_a, min_b))
    tree = shapely.STRtree(fps)
    for i, fp in enumerate(fps):
        for j in tree.query(fp, predicate="intersects"):
            j = int(j)
            if j <= i:
                continue
            a = fp.intersection(fps[j]).area
            if a > 0.1:
                errs.append("buildings %d (%s) and %d (%s) overlap by %.2f m2"
                            % (i, blds[i]["name"], j, blds[j]["name"], a))
    segs = layout["roads"]
    for s in segs:
        if s["type"] not in ROAD_TYPES:
            errs.append("road type %r" % s["type"])
    walk = [LineString([(s["x1"], s["z1"]), (s["x2"], s["z2"])]) for s in segs if s["type"] != "ferry"]
    ru = unary_union(walk) if walk else None
    doors = []
    for i, b in enumerate(blds):
        dp = Point(b["door_x"], b["door_z"])
        doors.append((b["door_x"], b["door_z"]))
        if ru is None or ru.distance(dp) > DOOR_REACH:
            errs.append("building %d (%s) door %.1f m from any road" % (
                i, b["name"], ru.distance(dp) if ru is not None else -1))
    # the road graph
    key = lambda x, z: (round(x, 2), round(z, 2))  # noqa: E731
    parent = {}

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    deg = {}
    for s in segs:
        a, b = key(s["x1"], s["z1"]), key(s["x2"], s["z2"])
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    comps = {find(k) for k in deg}
    if len(comps) > 1:
        errs.append("road graph in %d pieces" % len(comps))
    ents = layout.get("entries") or []
    for e in ents:
        k = key(e["x"], e["z"])
        if k not in deg:
            errs.append("entry %.1f has no road end at its rim point" % e["bearing_deg"])
    fpts = []
    for f in layout.get("features") or []:
        if "x" in f:
            fpts.append((f["x"], f["z"]))
        if "gate" in f:
            fpts.append(tuple(f["gate"]))
        if "street_end" in f:
            fpts.append(tuple(f["street_end"]))       # (CT-5: a rule-2 castle's gate street ends at its gate mouth)
    dtree = shapely.STRtree(shapely.points(np.array(doors))) if doors else None
    epts = [(e["x"], e["z"]) for e in ents]
    for k, d in deg.items():
        if d != 1:
            continue
        if any(math.hypot(k[0] - x, k[1] - z) < 1.5 for x, z in epts):
            continue
        if any(math.hypot(k[0] - x, k[1] - z) < 8.0 for x, z in fpts):
            continue
        if dtree is not None and len(dtree.query(Point(k), predicate="dwithin", distance=DOOR_REACH)):
            continue
        errs.append("a road ends nowhere at (%.1f, %.1f)" % k)
    if layout.get("unplaced"):
        errs.append("unplaced: %s" % ", ".join("%s (%s)" % (u["subcategory"], u["reason"])
                                             for u in layout["unplaced"][:6]))
    seen_ri = {}
    for i, b in enumerate(blds):
        ri = b.get("roster_index")
        if ri is not None:
            if ri in seen_ri:
                errs.append("roster_index %s placed twice (buildings %d and %d)" % (ri, seen_ri[ri], i))
            else:
                seen_ri[ri] = i
        if b.get("plot_state") == "spare":
            if ri is not None:
                errs.append("spare building %d (%s) carries roster_index %s" % (i, b["name"], ri))
            if b.get("name") not in ROW_HOUSES and not b.get("work_key"):   # (P4b: a work slot is named for its work)
                errs.append("spare building %d (%s) is not a residential house" % (i, b["name"]))
    if roster is not None:
        have = {b.get("roster_index") for b in blds if b.get("roster_index") is not None}
        miss = [i for i in range(len(roster)) if i not in have]
        if miss and not layout.get("unplaced"):
            errs.append("%d roster items have no building" % len(miss))
        # fix round C: growth (town_growth) fills SPARE row plots: the place carries at least the
        # formula's count of them (place_rows: max(3, ceil(n_need * frac)))
        n_need = sum(1 for b in _Plan._norm_roster(roster) if ROLE.get(b["sub"]) is None)
        frac = SPARE_FRAC.get(layout.get("kind"), 0.26)
        want = max(3, int(math.ceil(n_need * frac)))
        have_sp = sum(1 for b in blds if b.get("plot_state") == "spare" and b.get("role") == "row")
        if have_sp < want:
            errs.append("only %d spare plots (growth needs %d)" % (have_sp, want))
    # fix round C: growth builds outward by `founded`: no spare plot is founded before a built one
    fb = [b.get("founded", 0) for b in blds if b.get("plot_state") == "built"]
    fs = [b.get("founded", 0) for b in blds if b.get("plot_state") == "spare" and not b.get("work_key")]
    if fb and fs and min(fs) < max(fb):
        errs.append("a spare plot is founded (%d) before a built one (%d)" % (min(fs), max(fb)))
    for cr in layout.get("crossings") or []:
        a, b = Point(cr["a"]), Point(cr["b"])
        if water is None:
            errs.append("a %s with no water" % cr["kind"])
            continue
        inner = water.buffer(-0.05)
        mid = LineString([cr["a"], cr["b"]]).interpolate(0.5, normalized=True)
        if inner.contains(a) or inner.contains(b):
            errs.append("a %s end stands in the water" % cr["kind"])
        reach = 2.0
        rv_ = (layout.get("water") or {}).get("river") or {}
        if (cr["kind"] == "bridge" and layout.get("landform") == "incised_loop" and cr.get("level") is not None
                and len(rv_.get("line") or []) >= 2 and rv_.get("levels")):
            # fix round C (item F): a high bridge spans its gorge rim to rim (PLAN_C C4) - only on
            # a gorge site, high over the river's LOCAL level, its two ends on opposite banks
            rl_ = LineString(rv_["line"])
            cum_ = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(np.asarray(rv_["line"]), axis=0).T))])
            loc = float(np.interp(rl_.project(mid), cum_, rv_["levels"]))
            if cr["level"] - loc > 4.0 and LineString([cr["a"], cr["b"]]).intersects(rl_):
                reach = 60.0
        if water.distance(a) > reach or water.distance(b) > reach:
            errs.append("a %s does not reach the bank" % cr["kind"])
        if reach > 2.0:
            if LineString([cr["a"], cr["b"]]).intersection(water).length < 1.0:
                errs.append("a %s does not span water" % cr["kind"])
        elif not water.contains(mid):
            errs.append("a %s does not span water" % cr["kind"])
    # the king's road
    kr = (setting or {}).get("kings_road")
    kents = [e for e in ents if e["class"] == "kings"]
    if kr == "through" or len(kents) >= 2:
        par2 = {}

        def f2(a):
            par2.setdefault(a, a)
            while par2[a] != a:
                par2[a] = par2[par2[a]]
                a = par2[a]
            return a

        for s in segs:
            if s["type"] == "kings_road" or (s["type"] in CROSSING_TYPES and s.get("carries") == "kings_road"):
                ra, rb = f2(key(s["x1"], s["z1"])), f2(key(s["x2"], s["z2"]))
                if ra != rb:
                    par2[ra] = rb
        roots = {f2(key(e["x"], e["z"])) for e in kents}
        if len(kents) >= 2 and len(roots) > 1:
            errs.append("the king's road is broken (%d pieces between its %d entries)" % (len(roots), len(kents)))
    # compass and rim
    for e in ents:
        bb = _brg(e["x"] - C, e["z"] - C)
        if _adiff(bb, e["bearing_deg"]) > 0.6 + float(e.get("shifted_deg") or 0.0):
            errs.append("entry %.1f lies at bearing %.1f from the centre" % (e["bearing_deg"], bb))
        if max(abs(e["x"] - C), abs(e["z"] - C)) < C - 3.0:
            errs.append("entry %.1f is not at the rim" % e["bearing_deg"])
    if setting:
        # P4a: the real castle's own roads end at its gate (to the fort, or behind it)
        cst = setting.get("castle") if isinstance(setting.get("castle"), dict) else {}
        cfeat = next((f for f in layout.get("features") or [] if f.get("kind") == "castle"), {})
        for r in setting.get("roads") or []:
            b = float(r["bearing_deg"])
            if cfeat.get("form") and ((r.get("to_id") == cst.get("fort_id")
                                       and r.get("class") not in ("kings", "border"))
                                      or any(abs(b - x) < 0.06 for x in cfeat.get("roads_out") or [])):
                continue
            if not any(_adiff(b, e["bearing_deg"]) < 12.5 and
                       any(abs(b - x) < 0.06 for x in (e.get("bearings") or [e["bearing_deg"]]))
                       for e in ents):
                errs.append("road at %.1f has no entry" % b)
    kind = layout.get("kind")
    if kind == "Village" and not layout.get("greens"):
        errs.append("a village with no green")
    if kind in ("Town", "City") and not any(g.get("kind") == "market" for g in layout.get("greens") or []):
        # fix round C (N8): the market place is the heart of every town and city plan
        errs.append("a %s with no market place" % kind.lower())
    wl = layout.get("walls")
    if kind == "City" and not (wl and wl.get("gates")):
        errs.append("a city with no walls and gates")
    if wl:
        wg = unary_union([LineString(l) for l in wl["line"] if len(l) >= 2])
        gates = [(g["x"], g["z"]) for g in wl.get("gates") or []]
        enc = Polygon(wl["poly"]) if len(wl.get("poly") or []) >= 3 else None
        if enc is not None and not enc.is_valid:
            enc = enc.buffer(0)
        # fix round C (item E): the enclosure holds the market place (and N12: the stores the town
        # would need through a siege - storehouses, the granary, the armoury, the bank)
        if enc is not None and wl.get("built", True):   # (P4b: a dormant line encloses nothing yet)
            for g in layout.get("greens") or []:
                if g.get("kind") == "market" and len(g.get("poly") or []) >= 3:
                    if not enc.buffer(2.0).contains(Polygon(g["poly"])):
                        errs.append("the market place lies outside the town's enclosure")
            for i, (b, fp) in enumerate(zip(blds, fps)):
                if b["name"] in SIEGE_STORES and b.get("plot_state") == "built":
                    if not enc.buffer(2.0).contains(fp):
                        errs.append("building %d (%s) stands outside the walls" % (i, b["name"]))
            in_enc = [enc.contains(Point(b["x"], b["z"])) for b in blds]
            in_row_f = [b.get("founded", 0) for b, ins in zip(blds, in_enc) if b.get("role") == "row" and ins]
            out_row_f = [b.get("founded", 0) for b, ins in zip(blds, in_enc) if b.get("role") == "row" and not ins]
            if in_row_f and out_row_f and max(in_row_f) > min(out_row_f):
                errs.append("an intramural row plot is founded (%d) after an extramural one (%d)"
                            % (max(in_row_f), min(out_row_f)))
            for st_name in ("built", "spare"):
                in_f = [b.get("founded", 0) for b, ins in zip(blds, in_enc)
                        if b.get("plot_state") == st_name and ins and not b.get("work_key")]
                out_f = [b.get("founded", 0) for b, ins in zip(blds, in_enc)
                         if b.get("plot_state") == st_name and not ins and not b.get("work_key")]
                if in_f and out_f and max(in_f) > min(out_f):
                    errs.append("an intramural %s plot is founded (%d) after an extramural %s one (%d)"
                                % (st_name, max(in_f), st_name, min(out_f)))
        for s in segs:
            # (fix round C: a bridge or ford through a curtain needs its gate as a road does)
            x = LineString([(s["x1"], s["z1"]), (s["x2"], s["z2"])]).intersection(wg)
            for g in getattr(x, "geoms", [x]):
                if g.is_empty or g.geom_type != "Point":
                    continue
                if not any(math.hypot(g.x - gx, g.y - gz) < 4.0 for gx, gz in gates):
                    errs.append("a %s crosses the wall at (%.0f, %.0f) with no gate" % (s["type"], g.x, g.y))
    return errs
