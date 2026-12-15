"""A keep's windows — ONE list every view of the castle draws.

    compute_windows(plan, dims=None) -> [window, ...]   (plan frame, deterministic order)
    window_pass(plan, dims=None) -> {"windows", "lines", "pass"}  (+ the facade lines' bays)
    tag_groups(wins) -> the groups (sets group / group_i / group_n on every window)
    layout_window(w, angle, local_x, local_y) -> (ring, cx, cy)
    window_rows(wins, angle, local_x, local_y, prefix, wealth=None) -> building-payload rows
    plan_windows_payload(wins, level_y=None) -> the Keep lot's `windows`
    served_glazing(windows, style) -> that list with `glazing` resolved by the castle's wealth
    resolve_glazing(glazing_class, wealth) -> 'none' | 'leaded' | 'shutter' | 'stained'

A keep is drawn three ways: the settlement tier and the keep's roof view build
it from the plan's massing (render/settlementBuildings.ts, through
render/keepShell.ts), the storey views from its rooms (tiers/InteriorTier.ts).
Every view reads THIS list:

- emit_interior calls compute_windows and writes each one as a Window node
  (its quad, the same transform), room by room;
- world_api serves the list with the Keep lot (plan frame, for the massing
  views) and, for a plan-built keep, IN PLACE OF the Kuzu Window rows in the
  building payload (transformed here exactly as emit_interior transforms
  them) — so a world built before this module draws the same windows in every
  view, with no doctor and no reroll. Window rows are display-only (the
  storey views and render/windowLight.ts read them; nothing in the backend
  does).

FACADES v3 (2026-09-25; the user: "in some cases the windows are too squished
together, in other cases big sections of wall with no windows, whole floors
with no windows" — and the tight great-hall windows "look great from the
INSIDE" and should read from outside as ONE window piece). Every window that
stood before still stands where it stood, its kind, width, sill and head
unchanged (the stone-fit step-down in _cands and _piers is untouched), except
where a piece of furniture now hides it (R6), where its room is a round room
in a drum (R4), or where a half-bay or high light gave way to the new lights
beside it. What changed: every room lights every clear bay (R1), passages and
closets take small lights (R2), a room's mode no longer excludes a wall (R3),
towers are lit by their circumference (R4), close runs are tagged as groups
(R5), furniture hides a light (R6). The rules below carry both passes.

MEDIEVAL WINDOWS (2026-09-24; the user: "they read very modern, and the
placements look worse than the originals ... a lot were rounded at the top,
many much thinner with smaller panels ... MASSIVE windows for the bigger rooms
and halls ... STAINED GLASS for the chapels"). The pass is ROOM-DRIVEN but
FACADE-ALIGNED:

- WHICH WALLS: a room's walls its `windows` mode asks for, "outer" = open air,
  "court" = a court's boundary (a shaped room walks its edges and probes 0.3 m
  out; a plain rect classifies its sides once, geometry.classify_sides, or on
  a pre-grammar plan against the hull and the court lines) — as the old pass
  (_old_edges, the `old` walls). A WIDE room (wide_room: the great hall, the
  chapels, the 'great' and 'two_light' rooms) ignores its mode — the
  archetype's perimeter guess — and windows EVERY wall with open air or a
  court (a plan court or a yard room) beyond any of it, each bay classified by
  its own probe: a free-standing chapel looking only into a ward is never
  left dark. R3 (2026-09-25): a room whose mode is 'outer', 'court' or 'both'
  gets every OTHER wall with open air or a court beyond it too, classified bay
  by bay as a wide room's are (the mode excluded 6% of the blank facade
  metres); 'none' stays none, a cellar (z < 0) has no window wall, and a room
  with no windows (room_rule None: a gate passage, a walk, a court) gains
  none. The old walls keep their old class, so no old window's kind moves.
- THE BAY GRID: every such edge of every storey is grouped by its facade LINE
  (the same outward normal, collinear within LINE_TOL); a line's edges, over
  ALL storeys, merge into RUNS (a gap over RUN_GAP — a tower between two
  ranges — breaks one). A run carries n bays of pitch L/n centred in it, n
  near L / BAY_PITCH (of round(L/3.6) and its neighbours, the one that gives
  the most windowed room edges a bay, pitch >= MIN_PITCH), and every storey
  of that facade uses those same bay centres: windows line up vertically, in
  the regular rhythm the user preferred. The runs are formed from the OLD
  walls, in the old order and scored by the old rooms (_old_wanted: not the
  passages and closets R2 lit), so every old run keeps its grid; a wall R3
  added joins the run it touches, whose grid is carried on past the run's
  ends at its own pitch (_extend: bay ids below 0 on the low side), else it
  forms a run of its own. facade_lines() exports every line's runs and bay
  centres (the facade fill keeps the same columns, keep_dims).
- A ROOM CLAIMS the bays inside its edge, clear of its corners (CORNER_CLEAR,
  or half the window and a jamb), of every door on its storey (doors.clear_r,
  or the door's half opening + half the window + DOOR_JAMB_CLEAR, the wider)
  and of a PORTAL's arch on the storeys it rises into (PORTAL_TOP: a gate
  passage's arch); a blocked bay is dropped, the others never shift. A bay
  whose outside is another (roofed) room of the storey is dropped too.
  Windows on one storey and line keep at least MIN_PIER of wall between them,
  and no two windows' dressed stone meets — on the room edge (_piers) nor,
  since 2026-09-25, pushed out to the massing views' grown face at a
  re-entrant corner (_corners: a light added beside one that stood before
  gives way to it).
  A wall no clear bay falls on may take ONE window on its most central clear
  HALF bay (the midpoints between bays: the same regular sub-rhythm), only
  where it stands a whole bay pitch from every window of its storey's run
  and is in line with, or clear of, every window of the storey over and
  under it (never half over one).
- KIND BY ROOM (room_rule): a great hall -> 'great' in every clear bay; a
  chapel -> ONE great window on the end wall farthest from its door that can
  take one, else (its ends against other rooms) in the middle of its longest
  open wall — the one room a lord glazed whatever the risk: whole where it
  faces the field above grade, set high at grade, never a slit — the other
  bays 'single', all STAINED; solar, great chamber, council and
  their kin (TWO_LIGHT_ROOMS; a family chamber of FAMILY_TWO_LIGHT_AREA m²)
  -> 'two_light' in every bay ('great' on a tall wall). R1 (2026-09-25):
  every other room takes a light in EVERY clear bay too (the one-per-wall
  rule left 7% of the blank metres): a chamber 'single', a service room
  'square', stairs and a garderobe 'slit'. R2: a mural passage and a closet
  (SMALL_LIGHT_ROOMS) take the small upright light, 'square' (a passage left
  whole floors of a range dark); courts, walks and gate passages none. A
  wall no bay falls on keeps the half-bay rule. A room of HIGH_LIGHT_SPAN m
  or more whose every bay was blocked gets ONE high light (HIGH_LIGHT: a
  small light at sill 2.0, over a door's keep-clear but never over its
  opening).
- TOWERS (a polygon room of TOWER_MIN_SIDES or more, round or cut from a
  drum — and, R4, any such polygon standing in a massing TOWER block: a
  round room filling a drum's storey, which was lit on every facet like a
  lantern; a chapel excepted) skip the grid: at most one light per outward
  facet, as many as the room's outward circumference holds at one per
  TOWER_PITCH (at least TOWER_MIN, at most TOWER_MAX, never more than it has
  facets that can take one), SPREAD EVENLY round the outward arc (the lit
  facets in order round the room from the widest gap between them, an even
  share of them centred) — the old cap of 3 at 60 degrees left big drums
  dark; kinds no bigger than 'single'.
- FURNITURE (R6): a window whose opening stands behind a piece standing
  against its wall — a bed with a tester, a bunk, a wardrobe, a shelf, a
  rack, a loom, a hearth, an oven, a counter (PIECES, the client's own prop
  sizes) — that rises more than PIECE_OVER_SILL over its sill is left out;
  low pieces (a chest, a bench, a writing desk) keep the light over them.
  The furniture is castle_plan.furniture_positions: the very pass
  emit_interior furnishes with, from the plan alone. Dropped AFTER the
  piers, so no window kept beside it changes kind — and RAISED where it can
  be: a high light at its own spot (HIGH_LIGHT, sill 2.0: over a bunk, a
  shelf, a rack, a bed's tester) where one clears the furniture and every
  window kept, so a wall lined with bunks keeps its rhythm; a room still
  dark takes a high light on any wall, whatever its span.
- GROUPS (R5, a TAG: nothing moves, nothing changes kind — the stone-fit
  step-down stays exactly as it was): consecutive windows of one room, one
  storey, one line and run, in adjacent whole bays, of kinds GROUP_KINDS
  (mixed allowed: a tall hall's great and two-light share sill and head),
  chained while their DRESSED STONE stands under GROUP_GAP apart; a chain
  over GROUP_MAX splits into balanced groups. Every window carries `group`
  (a stable id, None alone), `group_i`, `group_n`; the outside draws a group
  as ONE composed window over stone that still never meets (tag_groups).
- DEFENCE: an OUTER wall at grade or below gets slits; CURTAIN REALISM below
  makes the field-facing windows of a walled plan's perimeter rooms slits at
  every storey, and gives the windows within the defences their room's own
  kind. In a walled plan that also holds for any room at grade: a hall whose
  outer wall looks into the bailey is not a loophole. In an unwalled plan a
  great room (hall, chapel) at grade keeps its great window SET HIGH
  (DEFENSIVE_SILL) where its wall is tall enough, else slits.
- SIZES (metres over the STOREY FLOOR; `head` is the crown of the arch — the
  client derives the springing from the castle's window_arch): see SIZE.
  Clamped in ONE place (_Pass.size): a normal storey's head keeps the surround's top
  COURSE_GAP under the string course (NORMAL_HEAD_MAX, the storey wall head
  less half a course, a surround band and the gap: 2.65), a tall storey's
  TALL_HEAD_MAX; a room that opens into its roof may rise toward its eaves
  (OPEN_HEAD_MAX), and every room's head keeps TOP_CLEAR under its block's
  top, where the eaves or corbel course runs; a grade storey's sill clears
  the battered plinth (GRADE_SILL). The numbers mirror castleDress.ts
  (COURSE, SURROUND, BATTER) and settlementBuildings.ts (the eaves and corbel
  courses); db/castle_windows_sweep.py pins them.
- GLAZING: this pass is pure (no conn) and cannot know a castle's wealth, so
  it serves a room-driven `glazing_class` ('none' slits, 'stained' chapels,
  'high' hall/solar/great chamber/council, 'low' the rest) and the serve
  layer (world_api, where castle_style is resolved) turns it into `glazing`
  by the castle's wealth (resolve_glazing): glass was rare in 1066.

Each window is recorded ON THE ROOM EDGE — its centre (x, y), its outward
normal (nx, ny) and the direction along its wall (ux, uy), in the plan frame —
with its opening width `w`, `lights`, `sill`, `head`, `transom`,
`glazing_class`, its wall class, its kind, its group tags and its quad (`rect`
for a plain room, `quad` for a shaped one: `w` along the wall, at most 0.24 across, so its
long side is always the wall's). The storey views match a window to a wall
within 0.45 m of that wall's line and cut the wall there: a window must never
be pre-grown to the wall's outward face. The massing views put it on their
own (grown) face themselves.

CURTAIN REALISM (retroactive: every view reads this list). In a WALLED plan
(a curtain was thrown round it, or it is a ring house whose ranges are the
wall), a room ON THE DEFENDED PERIMETER — one with a wall whose outside is the
field beyond the castle — takes a SLIT at every storey on each window whose
outside is the field, and its DOMESTIC kind on every window whose outside is
within the defences: the bailey, a ward, a court, or the roof of a lower
range. "The field" is decided GEOMETRICALLY: a point 1 m out from the window,
not in the DEFENDED REGION — every room of every storey, every court, every
solid massing block (a drum as its inscribed circle; the curtain's own boxes
are left out), with gaps under 2 m closed and holes filled, so a ward that is
not a plan court is still inside. NOT the room's `outer` letter: that is one
compass side chosen for bed placement, wrong on an eight-sided tower, an
attached ward and a faceted run.

Kinds are {'slit', 'square', 'single', 'two_light', 'great'}. The old
{'arrow_slit', 'square_light', 'lancet', 'mullioned'} (LEGACY_KINDS) are only
ever found in Kuzu Window rows written before this pass; the client maps them
(render/castleWindows.ts). Deterministic from the plan alone: no rng, no conn.
"""
from __future__ import annotations

import math

# ---- the quad ---------------------------------------------------------------
# castleDress.ts WIN_PLAN_LEN mirrors the LEGACY quad length every window was
# written with (castle_shell_sweep pins the pair). A window's quad is now its
# opening, `w` long; WIN_HALF_DEPTH across the wall, never more than
# QUAD_DEPTH_SHARE of `w` so that a slit's quad keeps its long side along the
# wall (the storey views read the wall's direction off the longest side).
WIN_LEN = 1.5
WIN_HALF_DEPTH = 0.12
QUAD_DEPTH_SHARE = 0.35

# ---- kinds ------------------------------------------------------------------
KINDS = ("slit", "square", "single", "two_light", "great")
LEGACY_KINDS = {"arrow_slit": "slit", "square_light": "square", "lancet": "single",
                "mullioned": "two_light"}
LIGHTS = {"slit": 1, "square": 1, "single": 1, "two_light": 2, "great": 3}
_RANK = {k: i for i, k in enumerate(KINDS)}

# Rooms, by plan role (the room's `kind`).
GREAT_ROOMS = frozenset({"great_hall"})
CHAPEL_ROOMS = frozenset({"chapel", "chapel_second"})
STAINED_ROOMS = frozenset({"chapel", "chapel_second", "oratory"})
TWO_LIGHT_ROOMS = frozenset({"great_chamber", "solar", "council", "state_chamber", "presence",
                             "withdrawing_chamber", "long_gallery", "war_room", "library", "parlour"})
FAMILY_TWO_LIGHT = frozenset({"family_chamber"})
FAMILY_TWO_LIGHT_AREA = 20.0
SERVICE_ROOMS = frozenset({"kitchen", "buttery", "pantry", "larder", "servery", "bakehouse",
                           "brewhouse", "laundry", "dairy", "still_room", "guard_room", "armoury",
                           "stables", "wine_cellar", "kennels", "smithy", "mews", "gaol", "cell", "treasury",
                           "undercroft", "crypt", "well_chamber", "wardrobe"})
SLIT_ROOMS = frozenset({"stairs", "garderobe", "loft"})
# Passages and closets take the small upright light (R2, 2026-09-25: a mural
# passage left whole floors of a range dark from outside).
SMALL_LIGHT_ROOMS = frozenset({"closet", "mural_passage"})
NO_WINDOW_ROOMS = frozenset({"gate_passage", "battlements", "courtyard",
                             "inner_court", "kitchen_court", "pleasance", "plaza"})
# Before 2026-09-25 these had no windows either: the bay grid a facade run
# already had is chosen as it always was (see _Pass._bays), so no window that
# stood before moves.
OLD_NO_WINDOW_ROOMS = NO_WINDOW_ROOMS | SMALL_LIGHT_ROOMS
# glazing_class 'high' (glass in a middling castle too): the review's hall,
# solar, great chamber and council, and the state rooms of the same rank.
HIGH_GLAZING_ROOMS = frozenset({"great_hall", "solar", "great_chamber", "council", "state_chamber",
                                "presence", "withdrawing_chamber"})
# Rooms that are open air to a bay probe (castle_tier.OUTDOOR_ROLES + walks);
# of them, the yards a wall looking into is a COURT wall.
OPEN_ROLES = frozenset({"courtyard", "kitchen_court", "inner_court", "pleasance", "battlements"})
COURT_ROLES = frozenset({"courtyard", "kitchen_court", "inner_court", "pleasance"})
# A WIDE sample along a wide room's wall looks for open air this often (m).
WIDE_SAMPLE = 0.5

# ---- the grid ---------------------------------------------------------------
BAY_PITCH = 3.6         # a facade's bays stand about this far apart
MIN_PITCH = 3.0         # ...never closer (a tall great window is 2.4 + a pier)
LINE_TOL = 0.05         # room edges this close to one line are one facade line
RUN_GAP = 0.3           # a gap wider than this along a line breaks it into runs
MIN_EDGE = 1.0          # a room edge shorter than this carries no window
CORNER_CLEAR = 0.85     # a window's centre this far from its room's corner, at least
JAMB_MIN = 0.3          # ...and its opening this far
MIN_PIER = 0.5          # wall between two openings of one storey and line
ALIGN_TOL = 0.05        # two windows of adjacent storeys this close along a line are in line
BAY_PROBE = 0.3         # a bay whose outside (this far out) is a roofed room is dropped
HIGH_LIGHT_SPAN = 4.0   # a room this long whose bays are all blocked gets a high light
# How far out of its room edge the massing views stand a window's face, by
# its wall class (MIRROR keep_dims OUTER_FACE / COURT_FACE: the grown face;
# castle_windows_sweep pins them) — for the corners' stone test (_corners).
GROWN_OUT = {"outer": 0.5, "court": 0.3}

# ---- towers -----------------------------------------------------------------
TOWER_MIN_SIDES = 6
TOWER_ROUND_TOL = 0.12  # vertices within this share of the mean radius: a regular polygon
TOWER_FACET_MAX = 3.0   # ...or a polygon whose window facets are all shorter (a cut drum)
TOWER_PITCH = 4.5       # a tower room takes one light per this much outward circumference...
TOWER_MIN = 3           # ...at least this many (where it has the facets)...
TOWER_MAX = 8           # ...and at most this many, spread evenly round its outward arc
TOWER_JAMB = 0.25

# ---- groups (a tag: the outside draws a group as ONE composed window) -------
GROUP_KINDS = frozenset({"single", "two_light", "great"})
GROUP_GAP = 1.2         # neighbours whose dressed stone stands closer than this are one group
GROUP_MAX = 4           # a longer chain splits into balanced groups (15 -> 4, 4, 4, 3)

# ---- furniture (R6: no window behind a piece standing against its wall) ------
# MIRROR game/src/tiers/interiorProps.ts SPECS (the prop each castle asset
# name resolves to): (half its width along the wall it backs onto, its top
# over its floor), read off the parts' bounding box. Only the TALL pieces
# that stand against a wall with a body. Hangings (a tapestry, a banner) hang
# on the wall between the lights and are not here; nor are the low pieces the
# review of 2026-09-25 keeps a window over — a chest (0.63), a barrel (0.9),
# a bench, a dresser (1.06), a washbasin (0.99) and a writing desk (its board
# at 0.77; the back rail rises to 1.34, a hand into a light's foot: a desk
# under a window is where a clerk wrote).
PIECES = {
    "Bed": (0.55, 0.895),             # bed: headboard 0.52 + 0.75 / 2
    "Lord's Bed": (0.7, 1.97),        # lordbed: canopy 1.4 wide, top 1.93 + 0.04
    "Canopy Bed": (0.7, 1.97),        # lordbed
    "Bunk Bed": (0.505, 1.5),         # bunkbed: posts 0.75 + 0.75
    "Cupboard": (0.62, 1.97),         # cupboard (the wardrobe)
    "Shelf": (0.595, 1.8),            # shelf: posts at +-0.55
    "Weapon Rack": (0.65, 1.7),       # rack
    "Iron Rack": (0.65, 1.7),         # rack
    "Roll Rack": (0.66, 2.0),         # rollrack: posts at +-0.62, rolls piled on its top to 2.0
    "Loom": (0.75, 1.6),              # loom
    "Hearth": (0.85, 2.325),          # hearth(1.7): the hood's top 1.85 + 0.95 / 2
    "Forge Hearth": (0.85, 2.325),    # hearth
    "Oven": (0.75, 1.325),            # oven: the dome 0.85 + 0.95 / 2
    "Bread Oven": (0.75, 1.325),      # oven
    "Furnace": (0.75, 1.325),         # oven
    "Counter": (1.1, 1.24),           # counter
}
# A piece stands against a wall when it faces away from it (its facing
# within this of the wall's inward normal) and its centre is no further in
# than its snug spot (WALL_CLEAR + its half depth, room_catalog) plus this
# (the thickest castle wall's extra inset, 0.33, and a margin).
PIECE_FACING_COS = 0.7
PIECE_SLACK = 0.45
# ...and hides the opening when it rises this far over the sill: a bed's
# headboard (0.895) a hand over a slit's or a great window's sill (0.8)
# stands under the light, as a bed under a window does.
PIECE_OVER_SILL = 0.15

# ---- doors ------------------------------------------------------------------
DOOR_JAMB_CLEAR = 0.15
# A portal (the entrance, a gate passage's arch) rises into the storey over
# it: the settlement tier's gate arch is at most 3.4 wide and 3.4 / 0.72 tall
# with a 0.45 ring (keepBlock), GATE_ARCH_HALF + GATE_CLEAR its keep-clear.
PORTAL_TOP = 3.4 / 0.72 + 0.45
GATE_ARCH_HALF = 1.7
GATE_CLEAR = 0.6

# ---- sizes (metres over the storey floor) -----------------------------------
# MIRROR (db/castle_windows_sweep.py pins every one against its source):
# game/src/tiers/InteriorTier.ts WALL_HEIGHT, TALL_WALL
WALL_HEIGHT = 3.0
TALL_WALL = 5.0
# game/src/render/castleDress.ts COURSE.h, SURROUND.band, BATTER.rise
COURSE_H = 0.24
SURROUND_BAND = 0.18
BATTER_RISE = 0.85
# game/src/render/settlementBuildings.ts — the lowest dressed stone under a
# block's top: the eaves course (bodyH - 0.45, 0.4 tall) reaches 0.65 under
# it, the corbel courses (yTop - 0.52, 0.24 tall) 0.64.
TOP_COURSE_DROP = 0.65
COURSE_GAP = 0.05
# A surround's top stays COURSE_GAP under the string course over its storey
# (read at the storey's wall head, where the storey views' wall stops).
NORMAL_HEAD_MAX = round(WALL_HEIGHT - COURSE_H / 2 - SURROUND_BAND - COURSE_GAP, 3)   # 2.65
TALL_HEAD = 4.5
TALL_HEAD_MAX = min(TALL_HEAD, round(TALL_WALL - COURSE_H / 2 - SURROUND_BAND - COURSE_GAP, 3))
# ...and under the eaves/corbel course of its block's top (at least 0.4).
TOP_CLEAR = max(0.4, round(TOP_COURSE_DROP + COURSE_GAP + SURROUND_BAND, 3))           # 0.88
OPEN_HEAD_MAX = 6.0     # a hall open to its roof rises toward its eaves, to this
GRADE_SILL = round(BATTER_RISE + 0.10, 3)                                                # 0.95
MIN_OPENING = 0.5
TRANSOM_MIN = 2.8       # a great window this tall has a transom
# kind: (w, sill, head) on a normal storey — w the OPENING
SIZE = {
    "slit": (0.18, 0.8, 2.2),
    "square": (0.45, 1.3, 2.1),        # a small light: narrow and upright
    "single": (0.7, 0.9, 2.5),
    "two_light": (1.4, 0.9, 2.65),     # two 0.55 lights and a 0.3 shaft
    "great": (1.9, 0.8, 2.65),         # three lights
}
GREAT_TALL = (2.4, 1.3, TALL_HEAD)     # a tall wall (tall storey, open roof)
CHAPEL_SINGLE_TALL = (0.7, 1.6, 3.4)   # a chapel's side light on a tall wall
HIGH_LIGHT = (0.45, 2.0, 2.8)
DEFENSIVE_SILL = 2.2                   # an unwalled keep's great window at grade, set high
DEFENSIVE_MIN_OPENING = 1.5
GRADE_GREAT_HIGH = True

# ---- the dressed stone (render/castleWindows.ts windowLayout) -----------------
# A window's STONE — its lights' surrounds, a group's enclosing arch, the sill
# — stands past its opening each side (a tall great window's 2.4 m opening
# carries ~3.25 m of stone). MIRROR game/src/render/castleWindows.ts (LIGHT_BAND,
# HOOD_BAND, HOOD_R_POINTED, RISE, MIN_SHAFT, HOOD_GAP, SILL_PAD, SLIT_JAMB,
# LINTEL_H, SILL_H, SILL_OUT, EMBED and fitWindowSpacing's GAP_BETWEEN;
# db/castle_windows_sweep.py pins them).
CW_BAND = 0.1 + 0.15            # LIGHT_BAND.front + LIGHT_BAND.chamfer
CW_HOOD_BAND = 0.07
CW_HOOD_R_POINTED = 0.62
CW_RISE = {"round": 0.5, "pointed": math.sqrt(3) / 2}
CW_MIN_SHAFT = 0.15
CW_HOOD_GAP = 0.04
CW_SILL_PAD = 0.04
CW_SLIT_JAMB = 0.14
CW_LINTEL_H = 0.18
CW_SILL_H = 0.1
CW_SILL_OUT = 0.3
CW_EMBED = 0.02
STONE_GAP = 0.06                # fitWindowSpacing GAP_BETWEEN
_HOOD_RISE = {"round": 0.5,
              "pointed": math.sqrt(CW_HOOD_R_POINTED ** 2 - (CW_HOOD_R_POINTED - 0.5) ** 2)}
_HOOD_CROWN = {"round": CW_HOOD_BAND,
               "pointed": math.sqrt((CW_HOOD_R_POINTED + CW_HOOD_BAND) ** 2 - (0.5 - CW_HOOD_R_POINTED) ** 2)
               - math.sqrt(CW_HOOD_R_POINTED ** 2 - (0.5 - CW_HOOD_R_POINTED) ** 2)}
# A light head's extrados over its springing, per metre of width (archCurve
# with the band: round radius 0.5 + band; pointed r = 1 about c = -0.5).
_EXTRADOS = {"round": 0.5 + CW_BAND,
             "pointed": math.sqrt((1.0 + CW_BAND) ** 2 - 0.5 ** 2)}
# Downgrading a window whose stone will not fit (never narrowing it).
DOWNGRADE = {"great": "two_light", "two_light": "single"}


def window_stone_arch(kind, w, sill, head, lights, arch):
    """(stone half-width, stone top over the storey floor) of one window as
    castleWindows.windowLayout lays it for `arch` — stoneHalfWidth (its
    outermost stone and the sill's pad past it) and `top`."""
    if kind in ("slit", "square"):
        half = w / 2 + CW_SLIT_JAMB + 0.03 if kind == "slit" else w * (0.5 + CW_BAND) + 0.03
        return half + CW_SILL_PAD, head + CW_LINTEL_H
    if kind == "single":
        k = CW_RISE[arch]
        lw = max(0.2, min(w, (head - sill - CW_MIN_SHAFT) / k))
        spring = head - lw * k
        return lw * (0.5 + CW_BAND) + CW_SILL_PAD, spring + _EXTRADOS[arch] * lw
    n = 2 if lights == 2 else 3
    per = n + 2 * CW_BAND * (n - 1)
    max_span = (head - sill - CW_MIN_SHAFT) / _HOOD_RISE[arch]

    def span_of(ww):
        return ww + 2 * CW_BAND * (ww / per) + 2 * CW_HOOD_GAP
    if span_of(w) > max_span:
        w = (max_span - 2 * CW_HOOD_GAP) / (1 + (2 * CW_BAND) / per)
    span = span_of(w)
    return span / 2 + CW_HOOD_BAND * span + CW_SILL_PAD, head + _HOOD_CROWN[arch] * span


def window_stone(kind, w, sill, head, lights=None):
    """(half-width, top) of a window's stone, the wider of its round and
    pointed layouts: the pass cannot know the castle's window_arch."""
    lights = lights if lights is not None else LIGHTS.get(kind, 1)
    a = window_stone_arch(kind, w, sill, head, lights, "round")
    b = window_stone_arch(kind, w, sill, head, lights, "pointed")
    return max(a[0], b[0]), max(a[1], b[1])


# ---- curtain realism ----------------------------------------------------------
FIELD_PROBE = 1.0       # how far out from the room edge "outside" is asked
CLOSE_GAPS = 1.0        # gaps narrower than twice this are closed
PERIM_MIN_EDGE = 0.5    # a room edge shorter than this does not make it perimeter
# Which plans are walled: any the curtain module wrapped, and the ring houses
# (their lodgings are the wall — castle_grammar/curtain.py RING_ARCHES).
CURTAIN_RING_HOUSES = True

# ---- glazing ------------------------------------------------------------------
GLAZING_BY_WEALTH = {
    "rich": {"high": "leaded", "low": "leaded"},
    "middling": {"high": "leaded", "low": "shutter"},
    "poor": {"high": "shutter", "low": "shutter"},
}


def normalize_kind(kind):
    """A window kind in the canonical vocabulary (an old one mapped)."""
    return LEGACY_KINDS.get(kind, kind)


def resolve_glazing(glazing_class, wealth=None):
    """castle_style's `wealth` turns a room-driven glazing_class into what the
    window holds: stained stays stained, a slit none; otherwise leaded glass or
    oak shutters by GLAZING_BY_WEALTH (an unknown wealth reads as middling)."""
    if glazing_class in ("none", "stained"):
        return glazing_class
    table = GLAZING_BY_WEALTH.get(wealth) or GLAZING_BY_WEALTH["middling"]
    return table.get(glazing_class, "shutter")


def room_rule(r):
    """(mode, base kind) for a room, or None (no windows): mode 'every' (a
    light in EVERY clear bay of every window wall) or 'chapel' (a great end
    window, singles on the sides). Since 2026-09-25 every room that takes
    windows takes one in every clear bay (R1): the one-per-wall chambers,
    service rooms and stairs left long blank stretches on the facades."""
    k = r.get("kind") or ""
    if k in NO_WINDOW_ROOMS:
        return None
    if k in CHAPEL_ROOMS:
        return ("chapel", "great")
    if k in GREAT_ROOMS:
        return ("every", "great")
    if k == "oratory":
        return ("every", "single")
    if k in TWO_LIGHT_ROOMS:
        return ("every", "two_light")
    if k in FAMILY_TWO_LIGHT:
        try:
            from db.castle_grammar.geometry import shape_of
            if shape_of(r).area >= FAMILY_TWO_LIGHT_AREA:
                return ("every", "two_light")
        except Exception:
            pass
        return ("every", "single")
    if k in SLIT_ROOMS:
        return ("every", "slit")
    if k in SERVICE_ROOMS or k in SMALL_LIGHT_ROOMS:
        return ("every", "square")
    return ("every", "single")


# The old rule's second light on a chamber wall this long (see _old_mode).
_OLD_TWO_SPAN = 6.0


def _old_mode(r):
    """The mode room_rule gave a room before 2026-09-25: 'every', 'chapel',
    'centred' (one light per wall, centred; two on a wall of _OLD_TWO_SPAN),
    'one' (one per room: stairs, a garderobe) or None (no windows: a passage,
    a closet) — which of a room's windows STOOD BEFORE (_Pass._room marks
    them `_old`), so the corners' test (_corners) never takes one of them
    for a light added since."""
    k = r.get("kind") or ""
    if k in OLD_NO_WINDOW_ROOMS:
        return None
    rule = room_rule(r)
    if rule is None:
        return None
    if rule[0] == "chapel" or rule[1] in ("great", "two_light") or k == "oratory":
        return rule[0]
    if k in SLIT_ROOMS:
        return "one"
    return "centred"


def _old_wanted(r):
    """A room the bay grid was scored for before 2026-09-25 (room_rule, less
    the passages and closets that took no windows then): an old run keeps the
    grid it had (_Pass._bays)."""
    return room_rule(r) is not None and (r.get("kind") or "") not in SMALL_LIGHT_ROOMS


def wide_room(r):
    """A room that windows EVERY wall with open air or a court beyond it,
    whatever its `windows` mode (the archetype's perimeter guess, not a
    design intent): the great hall, the chapels, and the rooms whose rule is
    'great' or 'two_light' — a free-standing chapel looking only into a ward
    is never left dark."""
    rule = room_rule(r)
    return rule is not None and (rule[0] == "chapel" or rule[1] in ("great", "two_light"))


def base_kind(room_kind):
    """The kind a room of this plan role shows (room_rule's), 'single' for a
    room with none — castle_plan.choose_window_kind's mapping."""
    rule = room_rule({"kind": room_kind})
    return rule[1] if rule else "single"


def glazing_class(kind, r):
    if kind == "slit":
        return "none"
    k = r.get("kind") or ""
    if k in STAINED_ROOMS:
        return "stained"
    if k in HIGH_GLAZING_ROOMS:
        return "high"
    return "low"


# ---- curtain realism ---------------------------------------------------------

def is_walled(plan):
    """A plan with a curtain: one the curtain module wrapped, or a ring house
    (its ranges are the wall)."""
    if plan.get("curtain"):
        return True
    if not CURTAIN_RING_HOUSES:
        return False
    from db.castle_grammar.curtain import RING_ARCHES
    return plan.get("archetype") in RING_ARCHES


def defended_region(plan):
    """The castle's inside, 2-D: every room (every storey), every court, every
    solid massing block (a drum its inscribed circle; curtain boxes left out),
    gaps under 2 * CLOSE_GAPS closed and holes filled. None when empty."""
    from shapely.geometry import MultiPolygon, Point, Polygon, box
    from shapely.ops import unary_union

    from db.castle_grammar import geometry as _geo

    shapes = []
    for r in plan.get("rooms") or []:
        try:
            shapes.append(_geo.shape_of(r))
        except Exception:
            continue
    for c in plan.get("courts") or []:
        try:
            shapes.append(_geo.court_shape(c))
        except Exception:
            continue
    for b in plan.get("massing") or []:
        if b.get("kind") == "wall":
            continue
        try:
            x1, y1, x2, y2 = (float(b[k]) for k in ("x1", "y1", "x2", "y2"))
        except (KeyError, TypeError, ValueError):
            continue
        if b.get("shape") == "cyl":
            shapes.append(Point((x1 + x2) / 2, (y1 + y2) / 2).buffer(min(x2 - x1, y2 - y1) / 2, 32))
        else:
            shapes.append(box(x1, y1, x2, y2))
    shapes = [s for s in shapes if s.is_valid and not s.is_empty]
    if not shapes:
        return None
    u = unary_union(shapes)
    # A closing: round joins (a mitred one divides by zero on the grammar's
    # doubled corners), which give back every convex corner exactly.
    u = u.buffer(CLOSE_GAPS, quad_segs=4).buffer(-CLOSE_GAPS, quad_segs=4)
    polys = list(u.geoms) if isinstance(u, MultiPolygon) else [u]
    filled = [Polygon(p.exterior) for p in polys if isinstance(p, Polygon) and not p.is_empty]
    return unary_union(filled) if filled else None


def _outward_edges(shp):
    """(mid x, mid y, nx, ny, length) of a shapely polygon's edges, outward."""
    coords = list(shp.exterior.coords)
    ccw = shp.exterior.is_ccw
    for (ax, ay), (bx, by) in zip(coords, coords[1:]):
        ex, ey = bx - ax, by - ay
        ln = math.hypot(ex, ey)
        if ln < 1e-9:
            continue
        nx, ny = ey / ln, -ex / ln
        if not ccw:
            nx, ny = -nx, -ny
        yield (ax + bx) / 2, (ay + by) / 2, nx, ny, ln


# ---- the pass -----------------------------------------------------------------

class _Pass:
    """One compute_windows call's shared state (see the module docstring)."""

    def __init__(self, plan, dims=None):
        import shapely
        from shapely.geometry import Point

        from db import keep_dims as kd
        from db.castle_grammar import doors as _doors
        from db.castle_grammar import geometry as _geo

        self.plan = plan
        self.rooms = plan["rooms"]
        self._doors = _doors
        self._geo = _geo
        self._Point = Point

        # THE STOREYS: floors over grade, which are tall, which rooms open
        # into their roof (and their eaves), and each room's block top.
        # (Only ever narrows the heads: a plan keep_dims cannot read still
        # gets its windows — emit_interior builds worlds from this pass.)
        massing = plan.get("massing") or []
        try:
            rooms_of = kd.assign_rooms(plan) if massing else {}
            open_keys = kd.open_roof_rooms(plan, rooms_of) if massing else {}
            if massing and dims is None:
                dims = kd.keep_dims(plan)
        except Exception as exc:
            print(f"[castle_windows] no block heights for the windows: {exc}")
            rooms_of, open_keys, dims = {}, {}, None
        # Which block each room stands in (keep_dims.assign_rooms): a round
        # room inside a drum is a tower room (is_tower).
        self.room_block = {}
        for i, rs in sorted(rooms_of.items()):
            for r, _k in rs:
                self.room_block.setdefault(r.get("key"), i)
        self.massing = massing
        self.level_y, self.grade = kd.storey_heights(plan, open_keys)
        self.tall = {r.get("z", 0) for r in self.rooms
                     if kd.is_tall_room(r) and r.get("key") not in open_keys}
        self.eaves, self.top = {}, {}
        if massing and dims:
            n = len(massing)
            for o in dims.get("open_roof") or []:
                self.eaves[o["key"]] = float(o["eaves"])
            for i, rs in rooms_of.items():
                if i >= n or i >= len(dims["blocks"]):
                    continue
                b = massing[i]
                top = kd.exterior_walk(b, dims["blocks"][i]["h"])
                if b.get("kind") == "tower" and b.get("shape") == "cyl":
                    top -= kd.DRUM_WALK
                for r, _k in rs:
                    key = r.get("key")
                    self.top[key] = min(self.top.get(key, math.inf), top)
            for blk in dims["blocks"][n:]:
                for key in blk.get("rooms") or []:
                    self.top[key] = min(self.top.get(key, math.inf), float(blk["h"]))

        # THE DOORS, by storey (a door counts on the storeys of both its rooms);
        # the portals again, for the storeys their arch rises into.
        room_z = {r.get("key"): r.get("z", 0) for r in self.rooms}
        self.room_doors = {}
        self.doors_by_z, self.portals = {}, []
        for dd in plan.get("doors") or []:
            try:
                x, y = float(dd["x"]), float(dd["y"])
            except (KeyError, TypeError, ValueError):
                continue
            kind = dd.get("kind") or "normal"
            for zz in {room_z.get(dd.get("a")), room_z.get(dd.get("b"))} - {None}:
                self.doors_by_z.setdefault(zz, []).append((x, y, kind))
                if kind == "portal":
                    self.portals.append((zz, x, y, kind))
            for k in (dd.get("a"), dd.get("b")):
                self.room_doors.setdefault(k, []).append((x, y))
        ent = plan.get("entrance") or {}
        if "x" in ent and "y" in ent:
            ez = room_z.get(ent.get("room"), self.grade)
            ek = ent.get("kind", "portal")
            self.doors_by_z.setdefault(ez, []).append((float(ent["x"]), float(ent["y"]), ek))
            if ek == "portal":
                self.portals.append((ez, float(ent["x"]), float(ent["y"]), ek))
            self.room_doors.setdefault(ent.get("room"), []).append((float(ent["x"]), float(ent["y"])))

        # THE ROOFED ROOMS of each storey, for the bay probe; and its yards
        # (the open-air rooms a court wall looks into), with the plan's courts.
        by_z, yards_z = {}, {}
        for r in self.rooms:
            try:
                s = _geo.shape_of(r)
            except Exception:
                continue
            k = r.get("kind") or ""
            if k in OPEN_ROLES:
                if k in COURT_ROLES:
                    yards_z.setdefault(r.get("z", 0), []).append(s)
                continue
            by_z.setdefault(r.get("z", 0), []).append((r.get("key"), s))
        self.solid_by_z = by_z
        self.yards_z = yards_z
        self.courts = []
        for c in plan.get("courts") or []:
            try:
                self.courts.append(_geo.court_shape(c))
            except Exception:
                continue
        # A pre-grammar plan's one court rect (edges() classified against it):
        # the walls R3 adds are classified against it too.
        self.legacy_court = None
        if "courts" not in plan and plan.get("court"):
            try:
                from shapely.geometry import box as _box
                self.legacy_court = _box(*(float(v) for v in plan["court"]))
            except Exception:
                self.legacy_court = None

        # THE FURNITURE (R6): what castle_plan stands against each wall.
        self.pieces = {}
        try:
            import contextlib
            import io

            from db.castle_plan import furniture_positions
            # (the furnishers report what they trimmed; emit_interior already
            # said so once, the serve layer need not every request)
            with contextlib.redirect_stdout(io.StringIO()):
                placed = furniture_positions(plan)
            for p in placed:
                if p["name"] in PIECES and p.get("facing") is not None:
                    self.pieces.setdefault(p["room"], []).append(p)
        except Exception as exc:
            print(f"[castle_windows] no furniture for the windows: {exc}")
            self.pieces = {}

        # CURTAIN REALISM: the defended region and the perimeter rooms.
        self.region = None
        self.perim = {}
        if is_walled(plan):
            self.region = defended_region(plan)
            if self.region is not None:
                shapely.prepare(self.region)

    # ---- geometry ----

    def field(self, x, y, nx, ny):
        return not self.region.contains(self._Point(x + nx * FIELD_PROBE, y + ny * FIELD_PROBE))

    def is_perimeter(self, ri):
        if ri not in self.perim:
            try:
                shp = self._geo.shape_of(self.rooms[ri])
                self.perim[ri] = any(ln >= PERIM_MIN_EDGE and self.field(mx, my, nx, ny)
                                     for mx, my, nx, ny, ln in _outward_edges(shp))
            except Exception:
                self.perim[ri] = False
        return self.perim[ri]

    def roofed_beyond(self, r, x, y, nx, ny):
        """A bay whose outside is another roofed room of its storey."""
        p = self._Point(x + nx * BAY_PROBE, y + ny * BAY_PROBE)
        return any(k != r.get("key") and s.contains(p) for k, s in self.solid_by_z.get(r.get("z", 0), ()))

    def bay_class(self, r, x, y, nx, ny):
        """What one spot of a WIDE room's wall looks out on (see wide_room):
        None (another roofed room of its storey — no window there), 'court'
        (a plan court or a yard room: courtyard, inner court, kitchen court,
        pleasance) or 'outer' (open air, a wall walk included)."""
        if self.roofed_beyond(r, x, y, nx, ny):
            return None
        p = self._Point(x + nx * BAY_PROBE, y + ny * BAY_PROBE)
        if any(c.contains(p) for c in self.courts) \
                or any(s.contains(p) for s in self.yards_z.get(r.get("z", 0), ())):
            return "court"
        # (a pre-grammar plan's court, for the walls R3 adds: a wide room's
        # walls are classified as they always were)
        if self.legacy_court is not None and not wide_room(r) and self.legacy_court.contains(p):
            return "court"
        return "outer"

    def edges(self):
        """Every window wall, as dicts {ri, k, z, ax, ay, bx, by, nx, ny,
        len, cls, shaped, [per_bay], old} with the line frame (tx, ty, s0,
        s1, d): first the walls the pass has always windowed (`old` True —
        _old_edges, verbatim), then (R3, 2026-09-25) every other wall of a
        room whose mode is 'outer', 'court' or 'both' with any open air or
        court beyond it, classified bay by bay as a wide room's are: a room's
        mode no longer EXCLUDES a wall; 'none' stays none, cellars stay dark,
        and a room with no windows (room_rule None) gains no wall."""
        out = self._old_edges()
        for e in out:
            e["old"] = True
        seen = {}
        for e in out:
            seen.setdefault(e["ri"], []).append(e)

        def same(e, f):
            return ((abs(e["ax"] - f["ax"]) < 1e-6 and abs(e["ay"] - f["ay"]) < 1e-6
                     and abs(e["bx"] - f["bx"]) < 1e-6 and abs(e["by"] - f["by"]) < 1e-6)
                    or (abs(e["ax"] - f["bx"]) < 1e-6 and abs(e["ay"] - f["by"]) < 1e-6
                        and abs(e["bx"] - f["ax"]) < 1e-6 and abs(e["by"] - f["ay"]) < 1e-6))
        extra = []
        for ri, r in enumerate(self.rooms):
            if r.get("z", 0) < 0 or wide_room(r) or room_rule(r) is None:
                continue
            if r.get("windows") not in ("outer", "court", "both"):
                continue
            mine = seen.get(ri, [])
            for e in self._wide_edges(ri, r):
                if any(same(e, f) for f in mine):
                    continue
                e["old"] = False
                e["k"] += 100          # after the room's old walls in its window order
                extra.append(e)
        for e in extra:
            self._frame(e)
        return out + extra

    @staticmethod
    def _frame(e):
        tx, ty = -e["ny"], e["nx"]
        s0 = tx * e["ax"] + ty * e["ay"]
        s1 = tx * e["bx"] + ty * e["by"]
        e["tx"], e["ty"] = tx, ty
        e["s0"], e["s1"] = min(s0, s1), max(s0, s1)
        e["d"] = e["nx"] * e["ax"] + e["ny"] * e["ay"]

    def _old_edges(self):
        """Every wall a room's `windows` mode asks for, as dicts {ri, k, z,
        ax, ay, bx, by, nx, ny, len, cls, shaped, [per_bay]} — the old
        pass's classification, verbatim; and for a WIDE room (wide_room)
        every wall with any open air or court beyond it, whatever its mode,
        classified bay by bay (`per_bay`)."""
        from shapely.geometry import Point

        plan, geo = self.plan, self._geo
        w, length = plan["width"], plan["length"]
        same_z_shapes = {}
        for r in self.rooms:
            same_z_shapes.setdefault(r["z"], []).append((r["key"], geo.shape_of(r)))
        court_shapes = [geo.court_shape(c) for c in (plan.get("courts") or [])]
        out = []
        for ri, r in enumerate(self.rooms):
            mode = r["windows"]
            if r["z"] < 0:
                continue
            if wide_room(r):
                out += self._wide_edges(ri, r)
                continue
            if mode not in ("outer", "court", "both"):
                continue
            if geo.has_shape(r):
                # A rotated or polygonal room: walk its edges; an edge whose
                # outward probe lands in no same-z room is exterior, in a
                # court is a court wall.
                shp = geo.shape_of(r)
                coords = list(shp.exterior.coords)
                for k, ((ax_, ay_), (bx_, by_)) in enumerate(zip(coords, coords[1:])):
                    ex, ey = bx_ - ax_, by_ - ay_
                    elen = math.hypot(ex, ey)
                    if elen < MIN_EDGE:
                        continue
                    nx, ny = ey / elen, -ex / elen          # outward for a CCW ring
                    if shp.exterior.is_ccw is False:
                        nx, ny = -nx, -ny
                    probe = Point((ax_ + bx_) / 2 + nx * 0.3, (ay_ + by_) / 2 + ny * 0.3)
                    in_room = any(kk != r["key"] and s.contains(probe) for kk, s in same_z_shapes[r["z"]])
                    in_court = any(c.contains(probe) for c in court_shapes)
                    want = (in_court and mode in ("court", "both")) or \
                        (not in_room and not in_court and mode in ("outer", "both"))
                    if not want:
                        continue
                    out.append({"ri": ri, "k": k, "z": r["z"], "ax": ax_, "ay": ay_, "bx": bx_, "by": by_,
                                "nx": nx, "ny": ny, "len": elen, "cls": "court" if in_court else "outer",
                                "shaped": True})
                continue
            x1, y1, x2, y2 = r["rect"]
            eps = 0.05
            sides = []
            if "courts" in plan:
                # A grammar plan: every side is classified ONCE from geometry
                # (court at every z, shared, or outer).
                same_z = [o["rect"] for o in self.rooms if o["z"] == r["z"] and o is not r]
                verdicts = geo.classify_sides(r["rect"], same_z, plan.get("courts") or [])
                for side, verdict in verdicts.items():
                    if ((verdict == "outer" and mode in ("outer", "both"))
                            or (verdict == "court" and mode in ("court", "both"))):
                        sides.append((*geo.side_span(r["rect"], side), verdict))
            else:
                lines = []
                if mode in ("outer", "both"):
                    lines += [("h", -length / 2, "outer"), ("h", length / 2, "outer"),
                              ("v", -w / 2, "outer"), ("v", w / 2, "outer")]
                court = plan.get("court")
                if court and mode in ("court", "both"):
                    lines += [("h", court[1], "court"), ("h", court[3], "court"),
                              ("v", court[0], "court"), ("v", court[2], "court")]
                for axis, at, wclass in lines:
                    if axis == "h" and (abs(y1 - at) < eps or abs(y2 - at) < eps):
                        sides.append(("h", y1 if abs(y1 - at) < eps else y2, x1, x2, wclass))
                    elif axis == "v" and (abs(x1 - at) < eps or abs(x2 - at) < eps):
                        sides.append(("v", x1 if abs(x1 - at) < eps else x2, y1, y2, wclass))
            for k, (axis, at, lo, hi, cls) in enumerate(sides):
                if hi - lo < MIN_EDGE:
                    continue
                if axis == "h":
                    nx, ny = 0.0, (-1.0 if abs(at - y1) <= abs(at - y2) else 1.0)
                    a, b = (lo, at), (hi, at)
                else:
                    nx, ny = (-1.0 if abs(at - x1) <= abs(at - x2) else 1.0), 0.0
                    a, b = (at, lo), (at, hi)
                out.append({"ri": ri, "k": k, "z": r["z"], "ax": a[0], "ay": a[1], "bx": b[0], "by": b[1],
                            "nx": nx, "ny": ny, "len": hi - lo, "cls": cls, "shaped": False})
        for e in out:
            self._frame(e)
        return out

    def _wide_edges(self, ri, r):
        """A WIDE room's walls (wide_room): every edge of its shape, of
        MIN_EDGE or more, with open air or a court beyond it anywhere along it
        (sampled every WIDE_SAMPLE m); its class the middle's (else the first
        open spot's), re-read bay by bay (`per_bay`)."""
        try:
            shp = self._geo.shape_of(r)
        except Exception:
            return []
        shaped = self._geo.has_shape(r)
        coords = list(shp.exterior.coords)
        out = []
        for k, ((ax_, ay_), (bx_, by_)) in enumerate(zip(coords, coords[1:])):
            ex, ey = bx_ - ax_, by_ - ay_
            elen = math.hypot(ex, ey)
            if elen < MIN_EDGE:
                continue
            nx, ny = ey / elen, -ex / elen          # outward for a CCW ring
            if shp.exterior.is_ccw is False:
                nx, ny = -nx, -ny
            n = max(1, int(elen / WIDE_SAMPLE))
            ts = [0.5] + [(i + 0.5) / n for i in range(n)]
            cls = None
            for t in ts:
                cls = self.bay_class(r, ax_ + ex * t, ay_ + ey * t, nx, ny)
                if cls is not None:
                    break
            if cls is None:
                continue
            out.append({"ri": ri, "k": k, "z": r["z"], "ax": ax_, "ay": ay_, "bx": bx_, "by": by_,
                        "nx": nx, "ny": ny, "len": elen, "cls": cls, "shaped": shaped, "per_bay": True})
        return out

    def is_tower(self, r, edges, drum=True):
        """A tower room: a polygon of TOWER_MIN_SIDES or more corners that is
        round (a regular polygon) or cut from a drum (every window facet
        short) — or (2026-09-25, `drum`) any such polygon standing in a TOWER
        block: a round room inside a drum (a family chamber or a council
        filling a drum's storey) lit on every facet read as a lantern."""
        poly = r.get("poly")
        if not poly or len(poly) < TOWER_MIN_SIDES:
            return False
        bi = self.room_block.get(r.get("key"))
        if (drum and bi is not None and bi < len(self.massing) and self.massing[bi].get("kind") == "tower"
                and (r.get("kind") or "") not in CHAPEL_ROOMS):
            # (a chapel keeps its great window and its side lights: the one
            # room a lord glazed whatever the risk)
            return True
        try:
            c = self._geo.shape_of(r).centroid
        except Exception:
            return False
        ds = [math.hypot(float(x) - c.x, float(y) - c.y) for x, y in poly]
        rad = sum(ds) / len(ds)
        if rad > 0 and max(abs(d - rad) for d in ds) <= TOWER_ROUND_TOL * rad:
            return True
        return bool(edges) and all(e["len"] < TOWER_FACET_MAX for e in edges)

    # ---- storey context ----

    def storey(self, r):
        """{tall, open, head_max, grade} for a room's walls."""
        z = r.get("z", 0)
        key = r.get("key")
        fy = self.level_y(z)
        is_open = key in self.eaves
        if is_open:
            wall = self.eaves[key] - fy
            tall = wall >= TALL_WALL
            head_max = min(OPEN_HEAD_MAX, wall - TOP_CLEAR)
        else:
            tall = z in self.tall
            head_max = TALL_HEAD_MAX if tall else NORMAL_HEAD_MAX
        top = self.top.get(key)
        if top is not None and math.isfinite(top):
            head_max = min(head_max, top - fy - TOP_CLEAR)
        return {"z": z, "tall": tall, "open": is_open, "head_max": head_max, "grade": z == self.grade}

    def size(self, kind, st, chapel_side=False, defensive=False, high=False):
        """(w, sill, head, transom) for a kind in its storey, clamped — or
        None when no opening of MIN_OPENING fits."""
        if high:
            w, sill, head = HIGH_LIGHT
            if kind == "slit":
                w = SIZE["slit"][0]
        elif kind == "great" and st["tall"]:
            w, sill, head = GREAT_TALL
            if st["open"]:
                head = OPEN_HEAD_MAX
        elif kind == "single" and chapel_side and st["tall"]:
            w, sill, head = CHAPEL_SINGLE_TALL
        else:
            w, sill, head = SIZE[kind]
        if defensive:
            sill = max(sill, DEFENSIVE_SILL)
        if st["grade"]:
            sill = max(sill, GRADE_SILL)
        head = min(head, st["head_max"])
        if head - sill < (DEFENSIVE_MIN_OPENING if defensive else MIN_OPENING):
            return None
        transom = kind == "great" and head - sill >= TRANSOM_MIN
        return w, round(sill, 3), round(head, 3), transom

    # ---- keep-clear ----

    def door_blocked(self, z, x, y, half, sill, opening_only=False):
        """Inside a door's keep-clear on its storey (a high light only needs
        to clear the opening), or under a portal's arch rising from below.
        `half` is the window's STONE half-width (window_stone): its dressed
        stone, not only its opening, stands clear of the door's."""
        doors = self._doors
        for dx, dy, kind in self.doors_by_z.get(z, ()):
            reach = doors.half_w(kind) + half + DOOR_JAMB_CLEAR
            if not opening_only:
                reach = max(reach, doors.clear_r(kind))
            if math.hypot(x - dx, y - dy) < reach:
                return True
        for pz, dx, dy, kind in self.portals:
            if pz >= z or self.level_y(z) - self.level_y(pz) + sill >= PORTAL_TOP:
                continue
            reach = max(doors.clear_r(kind), GATE_ARCH_HALF + GATE_CLEAR,
                        doors.half_w(kind) + half + DOOR_JAMB_CLEAR)
            if math.hypot(x - dx, y - dy) < reach:
                return True
        return False

    # ---- kinds in context ----

    def context(self, base, r, ri, cls, x, y, nx, ny, glaze=False):
        """(kind, curtain tag, pre-curtain kind, defensive): the room's kind
        on this window, after the defensive rule and curtain realism.
        `glaze` (a chapel's great end window — the one room a lord glazed
        whatever the risk) keeps its kind where the rules would make it a
        slit: whole above grade, set high at grade (`defensive`)."""
        z = r.get("z", 0)
        low_outer = cls == "outer" and z <= 0
        pre = "slit" if low_outer else base
        if self.region is not None:
            fld = self.field(x, y, nx, ny)
            if self.is_perimeter(ri):
                if not fld:
                    return base, "ward", pre, False
                if glaze:
                    return base, "field", pre, z <= 0
                return "slit", "field", pre, False
            if low_outer and fld:
                if glaze:
                    return base, None, pre, True
                return "slit", None, pre, False
            return base, None, pre, False
        if low_outer:
            if base == "great" and (GRADE_GREAT_HIGH or glaze):
                return "great", None, pre, True
            return "slit", None, pre, False
        return base, None, pre, False

    def spot_class(self, r, e, x, y):
        """What a window spot on edge `e` looks out on: its edge's class, or
        (a wide room's `per_bay` edge) its own; None where a roofed room of
        the storey stands beyond it."""
        if e.get("per_bay"):
            return self.bay_class(r, x, y, e["nx"], e["ny"])
        return None if self.roofed_beyond(r, x, y, e["nx"], e["ny"]) else e["cls"]

    # ---- the run ----

    def prepare(self):
        """run()'s first half: the window walls (edges), the tower rooms, the
        facade LINES and their RUNS, each run's bays (see the module
        docstring, THE BAY GRID). Sets self.edges_, by_room, towers, lines.

        A facade's grid is kept where it stood: the runs are formed from the
        walls the pass has always windowed (`old` edges of the rooms that
        were grid rooms), in the same order, and scored as before (_bays,
        _old_wanted), so no window that stood before this pass moves. A wall
        added since (R3) joins the run it touches, whose grid is carried on
        past the run's ends at its own pitch (_extend); the rest form runs
        of their own."""
        edges = self.edges()
        by_room = {}
        for e in edges:
            by_room.setdefault(e["ri"], []).append(e)
        towers, old_towers = set(), set()
        for ri, es in by_room.items():
            old = [e for e in es if e["old"]]
            r = self.rooms[ri]
            if old and self.is_tower(r, old, drum=False):
                old_towers.add(ri)
            if self.is_tower(r, old or es):
                towers.add(ri)
        towers |= old_towers

        # THE LINES (the old walls first, exactly as before, then the new).
        lines = []
        grid_old = [e for e in edges if e["old"] and e["ri"] not in old_towers]
        grid_new = [e for e in edges if not e["old"] and e["ri"] not in towers]
        for e in grid_old + grid_new:
            for li, ln in enumerate(lines):
                if (abs(ln["nx"] - e["nx"]) < 1e-3 and abs(ln["ny"] - e["ny"]) < 1e-3
                        and abs(ln["d"] - e["d"]) <= LINE_TOL):
                    ln["edges"].append(e)
                    e["line"] = li
                    break
            else:
                e["line"] = len(lines)
                lines.append({"nx": e["nx"], "ny": e["ny"], "d": e["d"], "edges": [e]})
        # ...and their RUNS (every storey together), and the bays.
        for ln in lines:
            runs = self._merge_runs([e for e in ln["edges"] if e["old"]])
            for rn in runs:
                rn["bays"] = self._bays(rn, _old_wanted)
            loose = []
            for e in sorted((e for e in ln["edges"] if not e["old"]), key=lambda e: (e["s0"], e["s1"])):
                best = None
                for rn in runs:
                    lo, hi = rn.get("ext_lo", rn["lo"]), rn.get("ext_hi", rn["hi"])
                    if e["s0"] > hi + RUN_GAP or e["s1"] < lo - RUN_GAP:
                        continue
                    ov = min(e["s1"], hi) - max(e["s0"], lo)
                    if best is None or ov > best[0] + 1e-9:
                        best = (ov, rn)
                if best is None:
                    loose.append(e)
                    continue
                rn = best[1]
                rn["edges"].append(e)
                self._extend(rn, e["s0"], e["s1"])
            for rn in self._merge_runs(loose):
                rn["bays"] = self._bays(rn, lambda r: room_rule(r) is not None)
                runs.append(rn)
            for ri_, rn in enumerate(runs):
                for e in rn["edges"]:
                    e["run"] = rn
                    e["run_index"] = ri_
            ln["runs"] = runs
        self.edges_, self.by_room, self.towers, self.lines = edges, by_room, towers, lines

    @staticmethod
    def _merge_runs(edges):
        """Edges of one line merged into runs (a gap over RUN_GAP breaks one)."""
        runs = []
        for e in sorted(edges, key=lambda e: (e["s0"], e["s1"])):
            if runs and e["s0"] <= runs[-1]["hi"] + RUN_GAP:
                runs[-1]["hi"] = max(runs[-1]["hi"], e["s1"])
                runs[-1]["edges"].append(e)
            else:
                runs.append({"lo": e["s0"], "hi": e["s1"], "edges": [e]})
        return runs

    def _extend(self, rn, s0, s1):
        """Carry a run's bay grid on past its ends, at its pitch, to cover
        [s0, s1] (a wall R3 added beside it): the new bays number on from the
        run's own (negative to its low end), its half bays with them; the
        run's `lo`/`hi` (and so its middle, which orders _piers) stay."""
        p = rn["pitch"]
        n_lo = 0
        while rn["bays"][0] - p >= s0 - 1e-6:
            rn["bays"].insert(0, rn["bays"][0] - p)
            n_lo += 1
        while rn["bays"][-1] + p <= s1 + 1e-6:
            rn["bays"].append(rn["bays"][-1] + p)
        rn["bay0"] -= n_lo
        # (the old half bays exactly where they were: lo + i * pitch)
        rn["half"] = [rn["lo"] + (rn["bay0"] + j + 1) * p for j in range(len(rn["bays"]) - 1)]
        rn["ext_lo"] = min(rn.get("ext_lo", rn["lo"]), s0)
        rn["ext_hi"] = max(rn.get("ext_hi", rn["hi"]), s1)

    def candidates(self):
        """Every room's windows by its rule, before the piers (prepare()
        first): the tower rooms by _tower, the rest by _room."""
        out = []
        for ri, r in enumerate(self.rooms):
            es = self.by_room.get(ri)
            if not es:
                continue
            if ri in self.towers:
                out += self._tower(ri, r, es)
            else:
                out += self._room(ri, r, es)
        return out

    def run(self):
        self.prepare()
        out = self._piers(self.candidates())
        out = self._corners(out)
        out = self._furnish(out)
        for w in out:
            for k in ("_prio", "_primary", "_mid", "_half", "_top", "_old"):
                w.pop(k, None)
        out.sort(key=lambda w: (w["room_index"], w["_order"]))
        for w in out:
            del w["_order"]
        tag_groups(out)
        return out

    def _bays(self, rn, wanted_rule=None):
        """The run's bay centres (along the line): n bays of pitch L/n, n near
        L / BAY_PITCH — of round(L/3.6) and its neighbours the one that gives
        the most windowed room edges a bay (`wanted_rule(room)`, room_rule's
        by default), pitch at least MIN_PITCH."""
        L = rn["hi"] - rn["lo"]
        n0 = max(1, int(round(L / BAY_PITCH)))
        if wanted_rule is None:
            wanted_rule = lambda r: room_rule(r) is not None  # noqa: E731
        wanted = [e for e in rn["edges"] if wanted_rule(self.rooms[e["ri"]])]
        best = None
        for n in sorted({max(1, n0 - 1), n0, n0 + 1}):
            pitch = L / n
            if n > 1 and pitch < MIN_PITCH:
                continue
            cs = [rn["lo"] + (i + 0.5) * pitch for i in range(n)]
            score = sum(1 for e in wanted
                        if any(e["s0"] + CORNER_CLEAR - 1e-6 <= c <= e["s1"] - CORNER_CLEAR + 1e-6 for c in cs))
            key = (-score, abs(pitch - BAY_PITCH), n)
            if best is None or key < best[0]:
                best = (key, cs, pitch)
        rn["pitch"] = best[2]
        rn["bay0"] = 0
        # ...and the HALF BAYS between them, for a wall no bay falls on.
        rn["half"] = [rn["lo"] + i * best[2] for i in range(1, len(best[1]))]
        return best[1]

    def _cands(self, ri, r, e, base, st, chapel_side=False, half=False, glaze=False):
        """The clear bays of one room edge for a base kind (its HALF bays
        with `half`): [(dist to the edge's middle, s, window)], the most
        central first."""
        out = []
        mid = (e["s0"] + e["s1"]) / 2
        b0 = e["run"].get("bay0", 0)
        spots = ([(b0 + i + 0.5, s) for i, s in enumerate(e["run"]["half"])] if half
                 else [(b0 + i, s) for i, s in enumerate(e["run"]["bays"])])
        for bi, s in spots:
            if s < e["s0"] - 1e-6 or s > e["s1"] + 1e-6:
                continue
            x = e["d"] * e["nx"] + s * e["tx"]
            y = e["d"] * e["ny"] + s * e["ty"]
            cls = self.spot_class(r, e, x, y)
            if cls is None:
                continue
            kind, tag, pre, defensive = self.context(base, r, ri, cls, x, y, e["nx"], e["ny"], glaze=glaze)
            sz = self.size(kind, st, chapel_side=chapel_side, defensive=defensive)
            if sz is None and defensive:
                kind, defensive = "slit", False
                sz = self.size(kind, st)
            if sz is None:
                continue
            # Its STONE stands inside its room's wall and clear of the doors;
            # a window whose stone will not, steps DOWN (great -> two_light
            # -> single) at the same sill and head — it is never narrowed.
            w, sill, head, transom = sz
            k0 = kind
            while True:
                half_w, _top = window_stone(kind, w, sill, head)
                cc = max(CORNER_CLEAR, w / 2 + JAMB_MIN, half_w)
                if (s - e["s0"] >= cc - 1e-6 and e["s1"] - s >= cc - 1e-6
                        and not self.door_blocked(r.get("z", 0), x, y, half_w, sill)):
                    break
                if kind not in DOWNGRADE:
                    kind = None
                    break
                kind = DOWNGRADE[kind]
                w, transom = SIZE[kind][0], False
            if kind is None:
                continue
            win = self._rec(r, ri, e, x, y, kind, w, sill, head, transom, tag, pre, cls)
            if kind != k0:
                win["downgraded"] = k0
            win["bay"] = bi
            win["line"] = e["line"]
            win["run"] = e["run_index"]
            win["pitch"] = e["run"]["pitch"]
            win["s"] = s
            win["_mid"] = (e["run"]["lo"] + e["run"]["hi"]) / 2
            win["_order"] = (e["k"], s)
            win["_prio"] = 1 if half else 0
            if half:
                win["half"] = True
            out.append((abs(s - mid), s, win))
        out.sort(key=lambda t: (t[0], t[1]))
        return out

    def _room(self, ri, r, es):
        """A grid room's windows by its rule (room_rule). A wall no clear bay
        falls on tries its most central clear HALF bay (one window); a room
        of HIGH_LIGHT_SPAN or more still dark gets one high light."""
        rule = room_rule(r)
        if rule is None:
            return []
        mode, base = rule
        st = self.storey(r)
        if base == "two_light" and st["tall"]:
            base = "great"

        def pick(e, kind, k=None, chapel_side=False, glaze=False):
            c = self._cands(ri, r, e, kind, st, chapel_side=chapel_side, glaze=glaze)
            if not c:
                c = self._cands(ri, r, e, kind, st, chapel_side=chapel_side, half=True, glaze=glaze)[:1]
            got = [t[2] for t in (c if k is None else c[:k])]
            # The most central great window of a wall is its PRIMARY: kept
            # before its neighbours (_piers), so a hall wall that can take a
            # great window keeps one when its neighbours step down.
            greats = [w for w in got if w["kind"] == "great"]
            if greats:
                greats[0]["_primary"] = True
            return got

        out = []
        old_mode = _old_mode(r)
        if mode == "every":
            for e in es:
                got = pick(e, base)
                # the windows the old rule would have put here (see _old_mode)
                if e.get("old") and old_mode == "every":
                    for w in got:
                        w["_old"] = True
                elif e.get("old") and old_mode == "centred":
                    for w in got[:2 if e["len"] >= _OLD_TWO_SPAN else 1]:
                        w["_old"] = True
                out += got
            if old_mode == "one":
                olds = sorted((e for e in es if e.get("old")), key=lambda e: (-e["len"], e["k"]))
                for half in (False, True):
                    hit = None
                    for e in olds:
                        mine = [w for w in out if w["_order"][0] == e["k"] and bool(w.get("half")) == half]
                        if mine:
                            mid = (e["s0"] + e["s1"]) / 2
                            hit = min(mine, key=lambda w: (abs(w["s"] - mid), w["s"]))
                            break
                    if hit is not None:
                        hit["_old"] = True
                        break
        elif mode == "chapel":
            # ONE great end window (stained, glazed whatever faces it — see
            # context), on the end wall farthest from the door that can take
            # one; every other wall single stained lights.
            # A chapel no end wall of which can take one (its ends against
            # other rooms) has it in the middle of its longest open wall.
            end, great = None, None
            for where, walls in (("end", self._chapel_ends(r, es)),
                                 ("side", sorted(es, key=lambda e: (-e["len"], e["k"])))):
                for e in walls:
                    c = [w for w in pick(e, "great", 1, glaze=True) if w["kind"] == "great"]
                    if c:
                        end, great = e, c[0]
                        great["chapel_great"] = where
                        great["_prio"] = -1        # kept before any other window
                        break
                if great is not None:
                    out.append(great)
                    break
            for e in es:
                if e is end and great.get("chapel_great") == "end":
                    continue
                out += [w for w in pick(e, "single", chapel_side=True)
                        if not (e is end and abs(w["s"] - great["s"]) < ALIGN_TOL)]
            for w in out:
                w["_old"] = True           # a chapel's rule is unchanged
        if not out and max(e["len"] for e in es) >= HIGH_LIGHT_SPAN:
            hl = self._high_light(ri, r, es, base, st)
            if hl is not None:
                hl["_old"] = old_mode is not None
                out.append(hl)
        return out

    def _high_light(self, ri, r, es, base, st, accept=None):
        """ONE light set high (HIGH_LIGHT) in a room whose every bay was
        blocked: over the door's keep-clear, never over its opening (and,
        with `accept`, only where accept(window) — R6's fallback)."""
        e = max(es, key=lambda e: (e["len"], -e["k"]))
        mid = (e["s0"] + e["s1"]) / 2
        for s in sorted(e["run"]["bays"], key=lambda s: (abs(s - mid), s)):
            if s - e["s0"] < CORNER_CLEAR - 1e-6 or e["s1"] - s < CORNER_CLEAR - 1e-6:
                continue
            x = e["d"] * e["nx"] + s * e["tx"]
            y = e["d"] * e["ny"] + s * e["ty"]
            cls = self.spot_class(r, e, x, y)
            if cls is None:
                continue
            kind, tag, pre, _d = self.context(base, r, ri, cls, x, y, e["nx"], e["ny"])
            kind = "slit" if kind == "slit" else "square"
            sz = self.size(kind, st, high=True)
            if sz is None:
                return None
            w, sill, head, transom = sz
            if self.door_blocked(r.get("z", 0), x, y, window_stone(kind, w, sill, head)[0], sill,
                                 opening_only=True):
                continue
            win = self._rec(r, ri, e, x, y, kind, w, sill, head, transom, tag, pre, cls)
            win["_mid"] = (e["run"]["lo"] + e["run"]["hi"]) / 2
            win["high"] = True
            win["bay"] = e["run"].get("bay0", 0) + e["run"]["bays"].index(s)
            win["line"] = e["line"]
            win["run"] = e["run_index"]
            win["pitch"] = e["run"]["pitch"]
            win["s"] = s
            win["_order"] = (e["k"], s)
            win["_prio"] = 2
            if accept is not None and not accept(win):
                continue
            return win
        return None

    # ---- the grown faces' corners ----

    def _corners(self, wins):
        """NEIGHBOURS NEVER SHARE STONE ON THE OUTSIDE EITHER. The massing
        views put each window on its block's GROWN face (keep_dims: an outer
        wall's face GROWN_OUT[outer] out of its room edge, a court wall's
        GROWN_OUT[court]), and at a re-entrant corner two windows on
        perpendicular walls — a tower's facet light beside a range's window,
        a passage's light round the corner from a gallery's — come together
        there though their room edges stood clear (_piers tests them where
        they are cut, on the room edge). The client would narrow them
        (fitWindowSpacing). Of any two whose stone meets with each pushed out
        to its grown face, one is left out: never a window that stood before
        this pass (`_old`, see _old_mode) for one added since; of two added,
        the smaller kind (slit, square, single, two_light, great), then a
        tower's light, then the later in the list. Two old windows are left
        as they stood (the v2 audit: the client narrowed none)."""
        CELL = 6.0
        grid = {}
        for i, w in enumerate(wins):
            grid.setdefault((int(math.floor(w["x"] / CELL)), int(math.floor(w["y"] / CELL))), []).append(i)

        def pushed(w):
            g = GROWN_OUT.get(w.get("wall_class"), GROWN_OUT["outer"])
            return {**w, "x": w["x"] + w["nx"] * g, "y": w["y"] + w["ny"] * g}

        def rank(i):
            w = wins[i]
            return (1 if w.get("_old") else 0, _RANK[w["kind"]], 0 if w.get("tower") else 1, -i)
        out_ = set()
        for i, a in enumerate(wins):
            gx, gy = int(math.floor(a["x"] / CELL)), int(math.floor(a["y"] / CELL))
            for ix in (gx - 1, gx, gx + 1):
                for iy in (gy - 1, gy, gy + 1):
                    for j in grid.get((ix, iy), ()):
                        if j <= i or i in out_ or j in out_:
                            continue
                        b = wins[j]
                        if a["nx"] * b["nx"] + a["ny"] * b["ny"] > 0.9 and a.get("line") is not None \
                                and a.get("line") == b.get("line"):
                            continue            # one facade line: _piers' own
                        if a.get("_old") and b.get("_old"):
                            continue            # both stood before: as they stood
                        if stone_meets(pushed(a), pushed(b), self.level_y):
                            out_.add(i if rank(i) < rank(j) else j)
        self.corner_dropped = [wins[i] for i in sorted(out_)]
        return [w for i, w in enumerate(wins) if i not in out_]

    # ---- R6: the furniture ----

    def piece_behind(self, w):
        """The piece of furniture (castle_plan.furniture_positions, PIECES)
        standing against the wall of window `w` in front of its opening and
        rising above its sill (by more than PIECE_OVER_SILL), or None. Against the wall: facing away from it
        (PIECE_FACING_COS), its centre no further in than its snug spot
        (room_catalog WALL_CLEAR + its half depth) plus PIECE_SLACK; in front
        of the opening: its half width and half the opening overlap along
        the wall."""
        from db.room_catalog import ASSET_DEPTH, WALL_CLEAR
        nx, ny = w["nx"], w["ny"]
        ux, uy = w.get("ux", -ny), w.get("uy", nx)
        for p in self.pieces.get(w["room"], ()):
            if p["z"] != w["z"]:
                continue
            fx, fy = p["facing"]
            if fx * nx + fy * ny > -PIECE_FACING_COS:
                continue
            half, top = PIECES[p["name"]]
            if top <= w["sill"] + PIECE_OVER_SILL:
                continue
            dx, dy = p["x"] - w["x"], p["y"] - w["y"]
            d_in = -(dx * nx + dy * ny)
            if not (0.0 < d_in <= WALL_CLEAR + ASSET_DEPTH.get(p["name"], 0.4) + PIECE_SLACK):
                continue
            if abs(dx * ux + dy * uy) < half + w["w"] / 2:
                return p
        return None

    def _furnish(self, wins):
        """R6: a window whose opening stands behind a piece of furniture
        against its wall that rises above its sill (piece_behind) is left
        out — after the piers, so no window kept beside it changes kind —
        and RAISED where it can be: a high light at its own spot (_raised:
        HIGH_LIGHT, sill 2.0, over a bunk, a shelf or a bed's tester) where
        one clears the furniture and every window kept, so a wall lined with
        bunks keeps its rhythm in clerestory lights. A room still left dark
        takes a high light on any wall, the longest first. Sets
        self.furniture_dropped [(window, piece name)] and marks each high
        light so placed `furniture_high`."""
        self.furniture_dropped = []
        if not self.pieces:
            return wins
        kept = []
        for w in wins:
            p = self.piece_behind(w)
            if p is not None:
                self.furniture_dropped.append((w, p["name"]))
                continue
            kept.append(w)
        if not self.furniture_dropped:
            return kept
        CELL = 6.0
        grid = {}

        def add(w):
            w["furniture_high"] = True
            kept.append(w)
            grid.setdefault((int(math.floor(w["x"] / CELL)), int(math.floor(w["y"] / CELL))), []).append(w)
        for w in kept:
            grid.setdefault((int(math.floor(w["x"] / CELL)), int(math.floor(w["y"] / CELL))), []).append(w)

        def ok(w):
            return self.piece_behind(w) is None and self._clear(w, grid, CELL)
        # each light raised over its piece, where one fits...
        for w0, _nm in self.furniture_dropped:
            r = self.rooms[w0["room_index"]]
            cand = self._raised(w0, r, self.storey(r))
            if cand is not None and ok(cand):
                add(cand)
        # ...and a room still dark: a high light on any wall, the longest first
        emptied = {w0["room_index"] for w0, _nm in self.furniture_dropped} - {w["room_index"] for w in kept}
        for ri in sorted(emptied):
            r = self.rooms[ri]
            es = [e for e in self.by_room.get(ri, ()) if e.get("run") is not None]
            rule = room_rule(r)
            if ri in self.towers or not es or rule is None:
                continue
            st = self.storey(r)
            base = "great" if rule[1] == "two_light" and st["tall"] else rule[1]
            for e in sorted(es, key=lambda e: (-e["len"], e["k"])):
                hl = self._high_light(ri, r, [e], base, st, accept=ok)
                if hl is not None:
                    add(hl)
                    break
        return kept

    def _raised(self, w0, r, st):
        """Window `w0` (left out behind a piece) as a HIGH_LIGHT at its own
        spot — a slit stays a slit, anything else a small light — or None
        where one does not fit or would stand over a door's opening."""
        kind = "slit" if w0["kind"] == "slit" else "square"
        sz = self.size(kind, st, high=True)
        if sz is None:
            return None
        w, sill, head, transom = sz
        if self.door_blocked(r.get("z", 0), w0["x"], w0["y"], window_stone(kind, w, sill, head)[0], sill,
                             opening_only=True):
            return None
        out = dict(w0)
        for k in ("_primary", "downgraded", "chapel_great"):
            out.pop(k, None)
        out.update({"kind": kind, "w": w, "lights": LIGHTS[kind], "sill": sill, "head": head,
                    "transom": bool(transom), "glazing_class": glazing_class(kind, r), "high": True, "_prio": 2})
        out["rect"], out["quad"] = _quad(out["x"], out["y"], out["ux"], out["uy"], out["nx"], out["ny"], w,
                                         w0.get("quad") is not None)
        out["_half"], out["_top"] = window_stone(kind, w, sill, head)
        return out

    def _chapel_ends(self, r, es):
        """The chapel's end walls, the likeliest first: of its window walls
        at an END of its long axis (any, when it is near square), the one
        farthest from its doors first."""
        try:
            shp = self._geo.shape_of(r)
            mrr = shp.minimum_rotated_rectangle
            cs = list(mrr.exterior.coords)
            e1 = (cs[1][0] - cs[0][0], cs[1][1] - cs[0][1])
            e2 = (cs[2][0] - cs[1][0], cs[2][1] - cs[1][1])
            l1, l2 = math.hypot(*e1), math.hypot(*e2)
            ax = e1 if l1 >= l2 else e2
            al = math.hypot(*ax) or 1.0
            ax = (ax[0] / al, ax[1] / al)
            square = min(l1, l2) / max(l1, l2, 1e-9) > 0.87
            c = shp.centroid
        except Exception:
            return []
        ends = [e for e in es if square or abs(e["nx"] * ax[0] + e["ny"] * ax[1]) > 0.9]
        dps = self.room_doors.get(r.get("key")) or []

        def far(e):
            mx, my = (e["ax"] + e["bx"]) / 2, (e["ay"] + e["by"]) / 2
            if not dps:
                return (e["nx"] * (mx - c.x) + e["ny"] * (my - c.y), -e["k"])
            return (min(math.hypot(mx - dx, my - dy) for dx, dy in dps), -e["k"])
        return sorted(ends, key=far, reverse=True)

    def _tower(self, ri, r, es):
        """A tower room: at most one light per outward facet, as many as its
        outward circumference holds at one per TOWER_PITCH m (at least
        TOWER_MIN, at most TOWER_MAX, never more than it has facets that can
        take one), SPREAD EVENLY round its outward arc (the facets that can
        take a light, in order round the room from the widest gap between
        them; an even share of them, centred); no kind bigger than 'single'."""
        rule = room_rule(r)
        if rule is None:
            return []
        mode, base = rule
        if _RANK[base] > _RANK["single"]:
            base = "single"
        st = self.storey(r)
        try:
            c = self._geo.shape_of(r).centroid
            rx, ry = c.x, c.y
        except Exception:
            rx, ry = 0.0, 0.0
        chapel_side = (r.get("kind") or "") in STAINED_ROOMS
        lights = []
        for e in es:
            win = self._tower_light(ri, r, e, base, st, chapel_side)
            if win is not None:
                mx, my = (e["ax"] + e["bx"]) / 2, (e["ay"] + e["by"]) / 2
                lights.append((math.atan2(my - ry, mx - rx) % (2 * math.pi), e["k"], win))
        if not lights:
            return []
        # Round the room from the widest gap between the lit facets, so a
        # tower half built into its range spreads its lights over the half
        # that shows.
        lights.sort(key=lambda t: (t[0], t[1]))
        m = len(lights)
        if m > 1:
            gaps = [((lights[(j + 1) % m][0] - lights[j][0]) % (2 * math.pi), j) for j in range(m)]
            start = (max(gaps, key=lambda g: (g[0], -g[1]))[1] + 1) % m
            lights = lights[start:] + lights[:start]
        arc = sum(e["len"] for e in es)
        cap = max(TOWER_MIN, min(TOWER_MAX, int(round(arc / TOWER_PITCH))))
        n = min(cap, m)
        pick = sorted({int((i + 0.5) * m / n) for i in range(n)})
        return [lights[j][2] for j in pick]

    def _tower_light(self, ri, r, e, base, st, chapel_side):
        """One tower facet's light at its middle, or None where it cannot
        take one (see _tower)."""
        s = (e["s0"] + e["s1"]) / 2
        x = e["d"] * e["nx"] + s * e["tx"]
        y = e["d"] * e["ny"] + s * e["ty"]
        cls = self.spot_class(r, e, x, y)
        if cls is None:
            return None
        kind, tag, pre, defensive = self.context(base, r, ri, cls, x, y, e["nx"], e["ny"])
        if defensive:
            kind = "slit"          # a tower at grade is loopholed
        elif _RANK[kind] > _RANK["single"]:
            kind = "single"
        sz = self.size(kind, st, chapel_side=chapel_side and kind == "single")
        if sz is None:
            return None
        w, sill, head, transom = sz
        if e["len"] < w + 2 * TOWER_JAMB:
            return None
        if self.door_blocked(r.get("z", 0), x, y, window_stone(kind, w, sill, head)[0], sill):
            return None
        win = self._rec(r, ri, e, x, y, kind, w, sill, head, transom, tag, pre, cls)
        win["tower"] = True
        win["_prio"] = 0
        win["_order"] = (e["k"], s)
        return win

    def _piers(self, wins):
        """Windows of one storey and line keep MIN_PIER of wall between their
        openings: along each (storey, line), a window too close to the last
        one kept is dropped — a chapel's great window first (never lost to
        its neighbours), the bay windows next, then the half-bay ones (which
        must also stand a whole pitch from every window of their run: never
        two windows closer than a bay), then the high lights. Any window off
        the plain bay grid (a chapel's great, a half bay, a high light) and a
        window of the storey over or under it on the same line are in line
        or clear of each other: never one half over the other.

        NEIGHBOURS NEVER SHARE STONE (castleWindows.fitWindowSpacing's own
        test, stone_meets): two windows whose dressed stone — each its
        window_stone half-width along its face, from the wall to the sill's
        front across it — would meet within STONE_GAP, heights overlapping.
        A window that meets a kept one steps DOWN (great -> two_light ->
        single, same sill and head, never narrowed) until it clears, else it
        is dropped. Each wall's PRIMARY great window goes first, and the
        rest from the middle of their run outward, so a hall keeps its
        middle great windows and the ones between step down."""
        order = sorted(wins, key=lambda w: (w["_prio"], 0 if w.get("_primary") else 1,
                                            abs(w.get("s", 0.0) - w.get("_mid", 0.0)),
                                            w.get("s", 0.0), w["z"], w["room_index"]))
        CELL = 6.0
        grid = {}
        kept = []
        for w in order:
            cand = w
            while cand is not None and not self._clear(cand, grid, CELL):
                nk = DOWNGRADE.get(cand["kind"])
                cand = self._resized(cand, nk) if nk else None
            if cand is None:
                continue
            kept.append(cand)
            gx, gy = int(math.floor(cand["x"] / CELL)), int(math.floor(cand["y"] / CELL))
            grid.setdefault((gx, gy), []).append(cand)
        return kept

    def _clear(self, c, grid, cell):
        """A window clear of every kept one near it (see _piers)."""
        gx, gy = int(math.floor(c["x"] / cell)), int(math.floor(c["y"] / cell))
        for ix in (gx - 1, gx, gx + 1):
            for iy in (gy - 1, gy, gy + 1):
                for k in grid.get((ix, iy), ()):
                    if c.get("line") is not None and c.get("line") == k.get("line"):
                        gap = abs(c["s"] - k["s"])
                        if k["z"] == c["z"]:
                            if gap < (c["w"] + k["w"]) / 2 + MIN_PIER - 1e-6:
                                return False
                            if c["run"] == k["run"] and gap < c["pitch"] - 1e-6:
                                return False
                        elif abs(k["z"] - c["z"]) == 1 and (c["_prio"] != 0 or k["_prio"] != 0):
                            if ALIGN_TOL <= gap < (c["w"] + k["w"]) / 2 + MIN_PIER:
                                return False
                    if stone_meets(c, k, self.level_y):
                        return False
        return True

    def _resized(self, w, kind):
        """A window stepped down to `kind` at its spot, sill and head."""
        out = dict(w)
        out["kind"] = kind
        out["w"] = SIZE[kind][0]
        out["lights"] = LIGHTS[kind]
        out["transom"] = False
        out["downgraded"] = w.get("downgraded", w["kind"])
        out.pop("_primary", None)
        out["rect"], out["quad"] = _quad(out["x"], out["y"], out["ux"], out["uy"], out["nx"], out["ny"],
                                         out["w"], w.get("quad") is not None)
        out["_half"], out["_top"] = window_stone(kind, out["w"], out["sill"], out["head"])
        return out

    def _rec(self, r, ri, e, x, y, kind, w, sill, head, transom, tag, pre, cls):
        nx, ny, ux, uy = e["nx"], e["ny"], e["tx"], e["ty"]
        rect, quad = _quad(x, y, ux, uy, nx, ny, w, e["shaped"])
        half, top = window_stone(kind, w, sill, head)
        rec = {
            "room": r["key"], "room_index": ri, "z": r["z"],
            "x": x, "y": y, "nx": nx, "ny": ny, "ux": ux, "uy": uy,
            "w": w, "wall_class": cls, "kind": kind,
            "lights": LIGHTS[kind], "sill": sill, "head": head, "transom": bool(transom),
            "glazing_class": glazing_class(kind, r),
            "pre_kind": pre,
            "rect": rect, "quad": quad,
            "_half": half, "_top": top,
        }
        if tag is not None:
            rec["curtain"] = tag
        return rec


def _quad(x, y, ux, uy, nx, ny, w, shaped):
    """(rect, quad) of a window's opening on its room edge: `w` along the
    wall, at most 2 * WIN_HALF_DEPTH across (QUAD_DEPTH_SHARE of w)."""
    hd = min(WIN_HALF_DEPTH, QUAD_DEPTH_SHARE * w)
    if shaped:
        return None, [(x - ux * w / 2 - nx * hd, y - uy * w / 2 - ny * hd),
                      (x + ux * w / 2 - nx * hd, y + uy * w / 2 - ny * hd),
                      (x + ux * w / 2 + nx * hd, y + uy * w / 2 + ny * hd),
                      (x - ux * w / 2 + nx * hd, y - uy * w / 2 + ny * hd)]
    if abs(ux) > 0.5:
        return (x - w / 2, y - hd, x + w / 2, y + hd), None
    return (x - hd, y - w / 2, x + hd, y + w / 2), None


def stone_rect(x, y, nx, ny, half):
    """castleWindows.fitWindowSpacing's stone rectangle in plan: centred off
    the wall at the sill's middle, its half extents along the face (half +
    half the gap) and across it (wall to sill front, + half the gap)."""
    ln = math.hypot(nx, ny) or 1.0
    nx, ny = nx / ln, ny / ln
    mid = (CW_SILL_OUT - CW_EMBED) / 2
    return ((x + nx * mid, y + ny * mid), ((-ny, nx), (nx, ny)),
            (half + STONE_GAP / 2, (CW_SILL_OUT + CW_EMBED) / 2 + STONE_GAP / 2))


def _rects_meet(A, B):
    for ax in (*A[1], *B[1]):
        def proj(r):
            return (abs(r[1][0][0] * ax[0] + r[1][0][1] * ax[1]) * r[2][0]
                    + abs(r[1][1][0] * ax[0] + r[1][1][1] * ax[1]) * r[2][1])
        d = abs((B[0][0] - A[0][0]) * ax[0] + (B[0][1] - A[0][1]) * ax[1])
        if d > proj(A) + proj(B):
            return False
    return True


def stone_meets(a, b, level_y):
    """Two windows' dressed stone meets (castleWindows.fitWindowSpacing's
    test: heights overlapping — sill less the sill course to the stone's top
    — and their stone rectangles within STONE_GAP), on their room-edge
    points. Each record carries `_half` / `_top`, or they are computed."""
    ha, ta = (a["_half"], a["_top"]) if "_half" in a else window_stone(a["kind"], a["w"], a["sill"], a["head"])
    hb, tb = (b["_half"], b["_top"]) if "_half" in b else window_stone(b["kind"], b["w"], b["sill"], b["head"])
    if math.hypot(b["x"] - a["x"], b["y"] - a["y"]) > ha + hb + 1.5:
        return False
    fa, fb = level_y(a["z"]), level_y(b["z"])
    if fa + ta <= fb + b["sill"] - CW_SILL_H or fb + tb <= fa + a["sill"] - CW_SILL_H:
        return False
    return _rects_meet(stone_rect(a["x"], a["y"], a["nx"], a["ny"], ha),
                       stone_rect(b["x"], b["y"], b["nx"], b["ny"], hb))


def _balanced(n, most=GROUP_MAX):
    """Sizes of a chain of n split into the fewest groups of at most `most`,
    as even as they go, the larger first: 15 -> 4, 4, 4, 3; 5 -> 3, 2."""
    k = -(-n // most)
    base, extra = divmod(n, k)
    return [base + 1] * extra + [base] * (k - extra)


def tag_groups(wins):
    """R5 GROUPS — a TAG, nothing moves or changes kind: consecutive windows
    of ONE room, ONE storey, ONE facade line and run, in ADJACENT bays
    (whole bays: never a half-bay light, a high light or a tower's), each of
    a kind in GROUP_KINDS (mixed: a tall hall's great and two-light windows
    share sill and head), chained while the gap between their DRESSED STONE
    (window_stone's half-widths, the sill pad included) is under GROUP_GAP;
    a chain over GROUP_MAX splits into balanced groups (_balanced). Sets on
    EVERY window `group` (a stable string id: room, storey, line, run and
    first bay; None alone), `group_i` (0-based along the line) and
    `group_n` (1 alone). The outside draws a group as one composed window;
    the storey views ignore the tags. Returns the groups, [[window, ...]]."""
    for w in wins:
        w["group"], w["group_i"], w["group_n"] = None, 0, 1
    runs = {}
    for w in wins:
        if (w.get("tower") or w.get("high") or w.get("half") or w.get("bay") is None
                or w.get("line") is None or w["kind"] not in GROUP_KINDS):
            continue
        runs.setdefault((w["room"], w["z"], w["line"], w["run"]), []).append(w)
    groups = []
    for key in sorted(runs, key=lambda k: (str(k[0]), k[1], k[2], k[3])):
        ws = sorted(runs[key], key=lambda w: w["s"])
        chains, cur = [], [ws[0]]
        for a, b in zip(ws, ws[1:]):
            gap = ((b["s"] - window_stone(b["kind"], b["w"], b["sill"], b["head"], b.get("lights"))[0])
                   - (a["s"] + window_stone(a["kind"], a["w"], a["sill"], a["head"], a.get("lights"))[0]))
            if abs(float(b["bay"]) - float(a["bay"]) - 1.0) < 1e-9 and gap < GROUP_GAP:
                cur.append(b)
            else:
                chains.append(cur)
                cur = [b]
        chains.append(cur)
        for ch in chains:
            if len(ch) < 2:
                continue
            at = 0
            for size in _balanced(len(ch)):
                g = ch[at:at + size]
                at += size
                if len(g) < 2:
                    continue
                gid = f"{key[0]}|z{key[1]}|l{key[2]}r{key[3]}|b{g[0]['bay']}"
                for i, w in enumerate(g):
                    w["group"], w["group_i"], w["group_n"] = gid, i, len(g)
                groups.append(g)
    return groups


def window_pass(plan, dims=None):
    """compute_windows' pass with what the facade fill needs beside it:
    {"windows": the list, "lines": facade_lines(pass), "pass": the pass
    (its field test, courts and storeys; keep_dims reads it, nothing
    else should)}; an empty list and no pass for a plan without rooms."""
    if not plan or not plan.get("rooms"):
        return {"windows": [], "lines": [], "pass": None}
    P = _Pass(plan, dims)
    wins = P.run()
    return {"windows": wins, "lines": facade_lines(P), "pass": P}


def facade_lines(P):
    """The pass's facade LINES with their RUNS' bay centres, for a fill that
    must keep the rooms' rhythm (keep_dims.facade_windows): [{line, nx, ny,
    d, runs: [{run, lo, hi, pitch, bays: [(bay id, s)], zs: [storeys]}]}] —
    a point of the line at `s` is d * n + s * (-ny, nx)."""
    out = []
    for li, ln in enumerate(P.lines):
        runs = []
        for ri_, rn in enumerate(ln["runs"]):
            b0 = rn.get("bay0", 0)
            runs.append({"run": ri_, "lo": rn.get("ext_lo", rn["lo"]), "hi": rn.get("ext_hi", rn["hi"]),
                         "pitch": rn["pitch"], "bays": [(b0 + i, s) for i, s in enumerate(rn["bays"])],
                         "zs": sorted({e["z"] for e in rn["edges"]})})
        out.append({"line": li, "nx": ln["nx"], "ny": ln["ny"], "d": ln["d"], "runs": runs})
    return out


def compute_windows(plan, dims=None):
    """Every window of the plan, room by room, in the plan frame (see the
    module docstring): [{room, room_index, z, x, y, nx, ny, ux, uy, w,
    wall_class, kind, lights, sill, head, transom, glazing_class, pre_kind,
    rect | quad, [curtain], [bay, line, run, pitch, s] | [tower], [high],
    [half], [chapel_great: 'end' | 'side'], group, group_i, group_n}].
    `dims` is keep_dims(plan) when the caller has it. Pure and
    deterministic."""
    return window_pass(plan, dims)["windows"]


def _window_pass(plan):
    """compute_windows' list with the kinds it had BEFORE curtain realism (a
    low outer wall's slit, the room's own kind elsewhere): the old pass's
    output shape, for db/castle_shell_sweep.py's count of the windows curtain
    realism changed."""
    return [{**w, "kind": w["pre_kind"]} for w in compute_windows(plan)]


# ---- the layout frame --------------------------------------------------------

def layout_window(w, angle, local_x, local_y):
    """A window's quad in the LAYOUT frame, exactly as emit_interior has always
    written it: the plan-frame quad (a plain room's `rect` as a box, a shaped
    room's `quad`) rotated `angle` degrees about the origin, then translated
    by (local_x, local_y). Returns (ring coords, centroid x, centroid y)."""
    from shapely import affinity
    from shapely.geometry import Polygon, box

    if w.get("rect") is not None:
        g = box(*w["rect"])
    else:
        g = Polygon(w["quad"])
    poly = affinity.translate(affinity.rotate(g, angle, origin=(0, 0), use_radians=False),
                              xoff=local_x, yoff=local_y)
    c = poly.centroid
    return [list(p) for p in poly.exterior.coords], float(c.x), float(c.y)


def window_blob(w, wealth=None):
    """A building-payload row's blob: {kind, lights, w, sill, head, glazing,
    transom} (metres; sill and head over the storey floor)."""
    return {
        "kind": w["kind"],
        "lights": w["lights"],
        "w": round(w["w"], 3),
        "sill": w["sill"],
        "head": w["head"],
        "glazing": resolve_glazing(w["glazing_class"], wealth),
        "transom": w["transom"],
    }


def window_rows(wins, angle, local_x, local_y, prefix, wealth=None):
    """The building payload's `windows` for a plan-built keep (`wins` from
    compute_windows), in the shape the Kuzu rows had (world_api
    children_of_type): a deterministic id, the storey, the centroid and the
    polygon in the layout frame, and the blob (window_blob, its glazing
    resolved by the castle's `wealth`)."""
    rows = []
    for i, w in enumerate(wins):
        ring, cx, cy = layout_window(w, angle, local_x, local_y)
        rows.append({
            "id": f"{prefix}:win:{w.get('id', i)}",    # (Phase W: the one list's stable id)
            "name": "Window",
            "z_level": w["z"],
            "local_x": cx,
            "local_y": cy,
            "polygon": [ring],
            "blob": window_blob(w, wealth),
        })
    return rows


def plan_windows_payload(wins, level_y=None):
    """The Keep lot's `windows`: the list in the plan frame, rounded to the
    millimetre, with the storey's floor over grade (`fy`) when `level_y` is
    given (keep_dims.storey_heights). `glazing` is resolved as a middling
    castle's; the serve layer re-resolves it by the castle's wealth
    (served_glazing) from `glazing_class`."""
    out = []
    for w in wins:
        rec = {
            "room": w["room"], "z": w["z"],
            "x": round(w["x"], 3), "y": round(w["y"], 3),
            "nx": round(w["nx"], 4), "ny": round(w["ny"], 4),
            "w": round(w["w"], 3), "cls": w["wall_class"], "kind": w["kind"],
            "lights": w["lights"], "sill": w["sill"], "head": w["head"],
            "transom": w["transom"], "glazing_class": w["glazing_class"],
            "glazing": resolve_glazing(w["glazing_class"]),
            # R5: the window's group (tag_groups) — the outside draws a
            # group as one composed window; alone: None / 0 / 1
            "group": w.get("group"), "group_i": w.get("group_i", 0), "group_n": w.get("group_n", 1),
        }
        if level_y is not None:
            rec["fy"] = round(level_y(w["z"]), 3)
        out.append(rec)
    return out


def served_glazing(windows, style=None):
    """The Keep lot's `windows` (plan_windows_payload's, which serve_keep
    caches — never mutated) as fresh dicts with `glazing` resolved by the
    castle's wealth (castle_style's `wealth`)."""
    wealth = (style or {}).get("wealth") if isinstance(style, dict) else None
    return [{**w, "glazing": resolve_glazing(w.get("glazing_class", "low"), wealth)}
            for w in windows or []]
