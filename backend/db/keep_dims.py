"""How TALL a keep's blocks stand — one helper both tiers draw from.

    keep_dims(plan)      -> {"version", "grade", "blocks": [...], "open_roof",
                             "unhoused"}
    shell_massing(plan)  -> the plan's massing with each block's `h` the
                            height both tiers draw (and `h_plan` beside it
                            when that is not the plan's own), then the
                            derived blocks (see EVERY ROOFED ROOM below)
    serve_keep(plan)     -> {"dims", "massing", "windows", "plan_windows",
                             "facade_windows"} — world_api's one call
    facade_windows(...)  -> the fill: lights where no room behind a face
                            decided (see THE FACADE FILL)

THE EXTERIOR IS THE REFERENCE. The settlement tier draws each massing block
of a keep from the plan's `h` (render/settlementBuildings.ts keepMassing): a
range's wall head or a gate's walk at `h`, a box tower's at `h + 1.2`, a drum
tower's parapet walk at `h + 1.2 + 1.35`. The interior tier stacks its
storeys by a different rule (InteriorTier.ts: 3.4 m a storey, 5.4 m for a
storey that holds a hall or a chapel), so a block's rooms and the exterior
drawn round them disagree. The castle look (2026-09-23) settled which one
gives way: the exterior keeps its heights, and the interior's shell rises to
them. The ONE exception may only GROW a block: where the rooms inside it need
more height than the exterior shows — the roof deck over its top storey, or
the floor of the wall walk on it, above the exterior's wall head or walk — the
block grows to fit, in both tiers, because both draw from this helper.

COMPUTED AT SERVE TIME from the cached plan (like castle_style), never baked
into it: the plan and layout caches stay byte-identical, and worlds built
before this helper get it with no doctor. world_api attaches the shell massing
to the settlement payload's Keep lot and to the keep's building payload.

The interior's storey rule is MIRRORED here, not imported (the probe pins the
constants against InteriorTier.ts, as castle_style_probe pins the palette):

- a storey is WALL_HEIGHT (3.0) of wall plus LEVEL_HEIGHT - WALL_HEIGHT (0.4)
  of floor, or TALL_WALL (5.0) plus 0.4 when a room on it is a great hall or
  a chapel (InteriorTier via interiorStyles.isTallRoom): its plan role (the
  room's `kind`, which emit_interior writes into its blob as `room_role`) is
  one of TALL_ROLES — or, for a room with no role, its name says great hall,
  chapel or chantry (TALL_NAME). NOT the style kind: room_style's DEFAULT kind is
  'hall', and read as height it made nearly every storey of a keep tall;
- a tall room on its block's TOP storey (no storey above it in that block:
  a hall range's single-storey great hall, a manor's upper-floor chapel) does
  NOT make its storey tall: it OPENS INTO ITS ROOF instead — its walls rise
  to the eaves line the exterior already has and its ceiling is the roof
  (InteriorTier draws the gables and the roof's underside over it). So it
  contributes a normal storey to the stack, and keep_dims ships it
  (`open_roof`: plan key, block, eaves) for the interior to draw;
- grade is the entrance room's storey; heights are measured from its floor.

WHICH BLOCK A ROOM STANDS IN: the block whose footprint holds the room's
centroid (a drum: its inscribed circle), the smallest when several do; a
curtain block (kind `wall`) holds only wall walks, and a walk counts for
every curtain block it lies across, so a curtain run never splits in height.
Open courts belong to no block — by the interior's own style kind, which
since 2026-09-24 takes a court's plan ROLE before its name (a yard named
"Middle Ward" is a court; poi_generator _ROLE_STYLE_RULES).

A STANDALONE block is exterior with no interior at all: no room stands in it
and rooms of any kind (courts included) cover less than STANDALONE_COVER of
its footprint — an entrance porch, a gate tower, a forebuilding. The interior
tier stands those as solid blocks among its storeys, drawn by the settlement
tier's builder. A roomless block the rooms DO cover (a plan whose massing and
rooms disagree — an enclosure's range across its courtyard) is not: inside,
the rooms are the truth, and it is drawn only in the roof view.

EVERY ROOFED ROOM STANDS IN A BLOCK. Each archetype writes its massing
separately from its rooms, and a room the author forgot to cover had no
outside at all: both tiers draw a keep's exterior ONLY from its massing, so
an h_plan's gate range (guard room, gaol, porter's lodge, barracks) stood as
bunks on a bare floor in the open court either side of a lone gate tower (the
user, 2026-09-24: "if there is a wing with only one floor, it doesn't render
correctly in any of the external views"). derived_blocks() finds the roofed
rooms at or above grade that no block holds — by assign_rooms' own test, so
the two can never disagree — and stands them in DERIVED blocks, appended
AFTER the authored massing (every authored index, and so every piece's shade
and window roll, stays where it was) and marked `derived: true`:

- rooms that overlap (across storeys) or share a wall are merged, pair by
  pair, while their union fills at least DERIVED_FILL of its bounding
  rectangle; a room that joins nothing is a group of its own;
- a block is its rooms' bounding rectangle. A polygonal room squared to the
  plan's axes (a long house's canted bay) stands in its shape's bounds. A
  room TURNED off them (a `yaw`, or a polygon whose minimum rectangle is
  turned) more than DERIVED_SKEW stands in a TURNED block (since v3): rooms
  turned alike (within TURN_TOL, a quarter turn apart alike) are grouped in
  their own frame by the same rules, and the block carries `yaw`, `centre`,
  `length` and `depth` with x1..y2 its envelope. They come after every
  square derived block, so those keep their order. An authored block built
  from its turned rooms' LOCAL rects (arch_enclosure's ranges, which stood in
  the wrong place) is re-placed onto them instead (authored_outlines), and
  holds them;
- kind `range`, height the roof deck over its top storey by the storey rule
  above (level_y(top_z + 1): a one-storey range stands one storey), a gable
  roof — a hipped one when the block is near square (the builder turns that
  into a pyramid);
- a court is never roofed: a room whose PLAN role is open air (the
  grammar's courts, castle_tier.OUTDOOR_ROLES — a ward named "Middle Ward"
  styles as a hall by its name, but it is a yard) is left out, as are the
  style kinds assign_rooms leaves out;
- a block STANDS ON THE GROUND, so it is derived only for a group with a
  room AT GRADE. A group that is all upper storey — a long house's oriel
  bays, a garderobe or wardrobe jettied over a yard, a gallery bridging two
  ranges — would stand as a full-height pier from the ground where the
  interior has open ground or a court under it (the A/B of 2026-09-24: the
  long house's bays came out as pale towers). Those are `unhoused` too:
  the massing has no base height, and their outside waits for a corbelled
  form;
- a cellar (below grade) has no outside and gets no block; nor does a wall
  walk no curtain block holds — a walk is open air on a curtain, and a
  derived roofed range under it would be wrong (counted by orphan_rooms);
- a derived block never grows, never opens a room into its roof (a tall
  room in one stays a tall storey, as the interior draws it) and is never
  standalone (it has rooms).

THE PLAN IS THE CASTLE (v3, shell_massing). The massing is written as
axis-aligned boxes and 'cyl' drums whose edges sit EXACTLY on the rooms'
outline, while the storey views follow the rooms: they stand every outer and
court wall CENTRED on its room edge (since 2026-09-24: a tall castle's outer
wall 1.0 m thick, its face 0.5 out; a court wall 0.6, its face 0.3 out; a
turret's 0.6 — see THE SHELL'S FACES), stand a round tower as the
room polygon it is (twelve sides, eight on a curtain), and turn a range with
its rooms. So each solid block is served with its OUTLINE as the rooms make
it (the curtain's `wall` boxes are served as they are, their face is the
wall walk's edge in both views):

- a tower whose rooms make a regular polygon: `sides`, `centre`, `radius`
  (its circumradius, grown), `radius_plan` (the rooms'), `rot` (the first
  corner's bearing, degrees). A drum cut by a stair cell, a chord or a bite
  is drawn as its whole parent polygon where the drum always drawn for it was
  that parent's inscribed circle, or where the part cut away is buried in
  other blocks; any other drum is drawn as ever;
- a range or gate whose rooms are all turned alike: `yaw` (degrees),
  `centre`, `length` (along the yaw) and `depth` — the least rectangle round
  them at their turn; a block re-placed onto the turned rooms it was built
  from carries `replaced: true`;
- FACES grown to the storey views' outward wall faces: each face samples the
  storey views' own classification (InteriorTier classifyAt: open air =
  OUTER_FACE, a court or open air over one = COURT_FACE, another room = 0;
  TURRET_FACE either way where the room reaching the face is a turret room,
  is_turret_room) wherever a room of the block reaches it, at every storey; a
  face grows to the furthest of what it saw (a face partly open air grows as
  open air: its visible part carries the facade). A face no room reaches (a
  porch, a gate tower) is judged by what stands beyond it. `grow` lists them
  (a box: +X, -X, +Y, -Y of its own frame; a polygon or drum: one, it grows
  evenly), `plan_rect`
  keeps the authored footprint, and x1..y2 are the grown outline's ENVELOPE
  (every reader of the old boxes still has one);
- `floors`: the block's storey floors over grade by the storey rule above,
  grade first, for its string courses and its windows' sills; `deck` the
  roof deck over its top storey (above it the block is exterior only).

Heights are not touched (grow-only, above). The Keep lot's `windows`
(served_windows) are db/castle_windows.py's list with, for each, the block
face it sits on and how far out that face stands (`off`). Its
`facade_windows` (facade_windows, 2026-09-25) light the stretches of the
grown faces no room behind decided — the bands above the rooms' deck, a
block deeper or longer than a storey's rooms, a room whose wall is not along
the face — in the rooms' own columns, ON the face (`off` 0), `fill: true`:
the settlement tier's rolled rows retire on a served keep. A separate list,
never in `windows` (the storey views pair that list with the building
payload's rows index for index).

PURE: no conn, no rng, no I/O. Deterministic from the plan alone.
"""
import math
import re
from collections import OrderedDict

KEEP_DIMS_VERSION = 3   # 2: derived blocks for the rooms no block held; 3: outlines, turned blocks

# ---- MIRROR: game/src/tiers/InteriorTier.ts ----------------------------------
LEVEL_HEIGHT = 3.4      # const LEVEL_HEIGHT — default storey pitch
WALL_HEIGHT = 3.0       # const WALL_HEIGHT — a room's wall head
TALL_WALL = 5.0         # const TALL_WALL — a hall's or chapel's wall head
# interiorStyles.ts TALL_ROLES / TALL_NAME (isTallRoom)
# (grounds_chapel, sanctuary: a house of worship's nave and its holy rooms, db/religious_plan.py, bug batch 11-21 P10)
TALL_ROLES = ("great_hall", "chapel", "chapel_second", "grounds_chapel", "sanctuary")
TALL_NAME = r"\bgreat hall\b|\bchapel\b|\bchantry\b"
OPEN_KINDS = ("plaza", "courtyard", "battlements", "inner_court")  # isOpenAirKind
WALK_KINDS = ("battlements",)

# ---- MIRROR: game/src/render/settlementBuildings.ts ---------------------------
TOWER_LIFT = 1.2        # keepBlock/keepMassing: a tower's body is b.h + 1.2
DRUM_WALK = 0.4 + 0.95  # drumTower: parapet ring from H + 0.4, 0.95 tall; its top is the walk

# A walk this far under the exterior's is the same walk (the rooms and the
# exterior were never going to agree to the centimetre).
EPS = 0.01
# A roomless block rooms cover less than this share of is standalone.
STANDALONE_COVER = 0.25
# DERIVED BLOCKS (derived_blocks): rooms merge into one block while their
# union fills this share of its bounding rectangle; two rooms join only when
# they overlap (a storey over a storey) or share at least DERIVED_SHARE metres
# of wall, within DERIVED_TOUCH (a wall's slack — a corner touch is no join).
DERIVED_FILL = 0.9
DERIVED_TOUCH = 0.05
DERIVED_SHARE = 1.0
# A derived block this close to square takes a hipped roof (keepBlock draws
# 'hip' as a pyramid above 0.8 and as a gable below — the same line).
DERIVED_HIP = 0.8
# A room turned more than this many degrees off the plan's axes is not
# housed by an axis-aligned block (see the module docstring).
DERIVED_SKEW = 1.0


def _room_kind(r):
    """The room's style kind as the interior resolves it (interiorStyles
    resolveRoomStyle): its open-air plan ROLE first, then its name."""
    from db.poi_generator import room_style
    return room_style(r.get("name") or "Chamber", "Keep", r.get("z", 0), r.get("kind"))["kind"]


def is_tall_room(r):
    """A plan room that makes its storey tall (interiorStyles.isTallRoom)."""
    role = r.get("kind")
    if isinstance(role, str) and role:
        return role in TALL_ROLES
    return re.search(TALL_NAME, r.get("name") or "", re.I) is not None


def open_roof_rooms(plan, rooms_of=None):
    """{plan key: block index} of the tall rooms that open into their roof:
    a great hall or chapel on the TOP storey of the block it stands in (see
    the module docstring). A tall room in no block stays a tall storey."""
    rooms_of = rooms_of if rooms_of is not None else assign_rooms(plan)
    out = {}
    for i, rs in sorted(rooms_of.items()):
        if not rs:
            continue
        top_z = max(r.get("z", 0) for r, _k in rs)
        for r, _k in rs:
            if r.get("z", 0) == top_z and is_tall_room(r) and r.get("key") and r["key"] not in out:
                out[r["key"]] = i
    return out


def storey_heights(plan, open_keys=None):
    """(level_y, grade): level_y(z) is storey z's floor height measured from
    the GRADE floor (the entrance room's storey), by the interior's rule. A
    room in `open_keys` (open_roof_rooms) does not make its storey tall."""
    rooms = plan.get("rooms") or []
    open_keys = open_keys or {}
    tall = {r.get("z", 0) for r in rooms if is_tall_room(r) and r.get("key") not in open_keys}

    def pitch(z):
        return (TALL_WALL if z in tall else WALL_HEIGHT) + (LEVEL_HEIGHT - WALL_HEIGHT)

    def abs_y(z):
        y = 0.0
        if z >= 0:
            for k in range(z):
                y += pitch(k)
        else:
            for k in range(z, 0):
                y -= pitch(k)
        return y

    ent = (plan.get("entrance") or {}).get("room")
    grade = next((r.get("z", 0) for r in rooms if r.get("key") == ent), 0)
    g0 = abs_y(grade)
    return (lambda z: abs_y(z) - g0), grade


def exterior_walk(b, h=None):
    """The height the settlement tier puts a block's wall head (a pitched
    roof's eaves) or its walk (a flat roof's, a drum's parapet), from `h`."""
    h = float(b.get("h", 0.0)) if h is None else h
    if b.get("kind") == "tower":
        h += TOWER_LIFT
        if b.get("shape") == "cyl":
            h += DRUM_WALK
    return h


def _in_block(b, x, y):
    x1, y1, x2, y2 = (float(b[k]) for k in ("x1", "y1", "x2", "y2"))
    if b.get("kind") == "tower" and b.get("shape") == "cyl":
        r = min(x2 - x1, y2 - y1) / 2.0
        return math.hypot(x - (x1 + x2) / 2.0, y - (y1 + y2) / 2.0) <= r + 1e-6
    return x1 - 1e-6 <= x <= x2 + 1e-6 and y1 - 1e-6 <= y <= y2 + 1e-6


def assign_rooms(plan):
    """{block index: [(room, kind), ...]} — see the module docstring."""
    from shapely.geometry import box
    from db.castle_grammar.geometry import shape_of

    massing = plan.get("massing") or []
    repl_outs, _repl = _replaced_outlines(plan, massing)
    out = {i: [] for i in range(len(massing))}
    area = [max(1e-6, (float(b["x2"]) - float(b["x1"])) * (float(b["y2"]) - float(b["y1"])))
            for b in massing]
    for r in plan.get("rooms") or []:
        kind = _room_kind(r)
        if kind in OPEN_KINDS and kind not in WALK_KINDS:
            continue
        try:
            s = shape_of(r)
        except Exception:
            continue
        c = s.centroid
        if not s.contains(c):
            c = s.representative_point()
        walk = kind in WALK_KINDS
        cands = [i for i, b in enumerate(massing)
                 if (b.get("kind") != "wall" or walk)
                 and (_outline_holds(repl_outs[i], c.x, c.y) if i in repl_outs else _in_block(b, c.x, c.y))]
        if cands:
            best = min(cands, key=lambda i: (area[i], i))
            out[best].append((r, kind))
        if walk:
            # A walk lies across a whole curtain run: every curtain block it
            # covers carries it, so the run keeps one height.
            for i, b in enumerate(massing):
                if b.get("kind") != "wall" or (cands and i == min(cands, key=lambda j: (area[j], j))):
                    continue
                try:
                    ov = s.intersection(box(float(b["x1"]), float(b["y1"]), float(b["x2"]), float(b["y2"]))).area
                except Exception:
                    ov = 0.0
                if ov > 0.25 * min(area[i], s.area):
                    out[i].append((r, kind))
    return out


def _room_cover(plan):
    """block -> the share of its footprint any room (any storey, any kind)
    covers."""
    from shapely.geometry import box
    from shapely.ops import unary_union
    from db.castle_grammar.geometry import shape_of

    massing = plan.get("massing") or []
    repl_outs, _repl = _replaced_outlines(plan, massing)
    repl_by_id = {id(massing[i]): o for i, o in repl_outs.items()}
    repl_by_key = {(massing[i].get("kind"), float(massing[i]["x1"]), float(massing[i]["y1"]),
                    float(massing[i]["x2"]), float(massing[i]["y2"])): o for i, o in repl_outs.items()}
    shapes = []
    for r in plan.get("rooms") or []:
        try:
            shapes.append(shape_of(r))
        except Exception:
            continue
    rooms = unary_union(shapes) if shapes else None

    def cover(b):
        o = repl_by_id.get(id(b))
        if o is None and repl_by_key:
            o = repl_by_key.get((b.get("kind"), float(b["x1"]), float(b["y1"]), float(b["x2"]), float(b["y2"])))
        bb = _outline_shape(o) if o is not None else box(float(b["x1"]), float(b["y1"]), float(b["x2"]), float(b["y2"]))
        if rooms is None or bb is None or bb.area <= 0:
            return 0.0
        return bb.intersection(rooms).area / bb.area
    return cover


def orphan_rooms(plan, rooms_of=None, authored=None):
    """(roofed, walks): the rooms no massing block holds, by assign_rooms'
    own test (a room it placed in no block's list). `roofed` are the rooms
    derived_blocks considers — every storey, cellars and turned rooms
    included (it leaves those out itself); `walks` the wall walks no block
    holds, which it does not (see the module docstring). Open courts are
    neither: the style kinds assign_rooms leaves out, and any room whose
    plan role is a court (castle_tier.OUTDOOR_ROLES). A room whose shape
    cannot be read is skipped, as assign_rooms skips it.

    With `authored` (authored_outlines' answer) a RE-PLACED block holds the
    turned rooms it was built from, and holds a room assign_rooms gave it
    only while that room still stands in it (or in another authored block)."""
    from db.castle_grammar.geometry import shape_of
    from db.castle_tier import OUTDOOR_ROLES

    rooms_of = rooms_of if rooms_of is not None else assign_rooms(plan)
    held = {id(r) for rs in rooms_of.values() for r, _k in rs}
    if authored is not None:
        outs, local = authored
        for i, rs in rooms_of.items():
            if not outs[i].get("replaced"):
                continue
            for r, _k in rs:
                c = _centroid(r)
                if c is not None and not any(_outline_holds(o, c[0], c[1]) for o in outs):
                    held.discard(id(r))
        for rs in local.values():
            held.update(id(r) for r in rs)
    roofed, walks = [], []
    for r in plan.get("rooms") or []:
        if id(r) in held:
            continue
        kind = _room_kind(r)
        walk = kind in WALK_KINDS or r.get("kind") in WALK_KINDS
        if not walk and (kind in OPEN_KINDS or r.get("kind") in OUTDOOR_ROLES):
            continue
        try:
            shape_of(r)
        except Exception:
            continue
        (walks if walk else roofed).append(r)
    return roofed, walks


def skew(r, s=None):
    """Degrees a room is turned off the plan's axes (0..45): its `yaw`, or
    for a polygon the turn of its minimum rectangle; 0 for a plain rect."""
    yaw = float(r.get("yaw", 0.0) or 0.0)
    if abs(yaw) > 1e-9:
        return abs(((yaw + 45.0) % 90.0) - 45.0)
    if not r.get("poly"):
        return 0.0
    from db.castle_grammar.geometry import shape_of

    s = s if s is not None else shape_of(r)
    pts = list(s.minimum_rotated_rectangle.exterior.coords)
    turns = [abs(((math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) + 45.0) % 90.0) - 45.0)
             for p, q in zip(pts, pts[1:]) if math.hypot(q[0] - p[0], q[1] - p[1]) > 1e-6]
    return min(turns) if turns else 0.0


def _joined(a, b):
    """Two room footprints that belong in one block, if their union allows:
    they overlap (a storey stacked on a storey), or share a wall run of at
    least DERIVED_SHARE metres (their DERIVED_TOUCH-buffered overlap, taken
    as a strip 2 * DERIVED_TOUCH wide, is that long)."""
    if a.intersection(b).area > 1e-6:
        return True
    if a.distance(b) > DERIVED_TOUCH:
        return False
    t = DERIVED_TOUCH
    ov = a.buffer(t, join_style=2).intersection(b.buffer(t, join_style=2)).area
    return ov / (2.0 * t) - 2.0 * t >= DERIVED_SHARE


# ---- THE SHELL'S OUTLINES ------------------------------------------------------
#
# The massing is written as axis-aligned boxes and 'cyl' drums whose edges sit
# on the rooms' outline; the storey views stand every wall centred on its room
# edge and follow the rooms' real shapes. These helpers read each block's real
# outline off its rooms (see shell_massing).

def _rot(x, y, deg):
    """(x, y) turned `deg` degrees counter-clockwise about the origin."""
    t = math.radians(deg)
    c, s = math.cos(t), math.sin(t)
    return x * c - y * s, x * s + y * c


def _rect_envelope(cx, cy, deg, hl, hd):
    """The axis-aligned envelope [x1, y1, x2, y2] of a rectangle centred at
    (cx, cy), `hl` half along `deg` and `hd` half across it."""
    ux, uy = _rot(1.0, 0.0, deg)
    ex = abs(ux) * hl + abs(uy) * hd
    ey = abs(uy) * hl + abs(ux) * hd
    return [round(cx - ex, 3), round(cy - ey, 3), round(cx + ex, 3), round(cy + ey, 3)]


def room_turn(r, s=None):
    """The room's orientation in degrees in [0, 90): its yaw, or for a
    polygon its minimum rectangle's (a quarter turn apart is the same); 0 for
    a plain rect."""
    yaw = float(r.get("yaw", 0.0) or 0.0)
    if abs(yaw) > 1e-9:
        t = yaw % 90.0
    elif r.get("poly"):
        from db.castle_grammar.geometry import shape_of
        s = s if s is not None else shape_of(r)
        pts = list(s.minimum_rotated_rectangle.exterior.coords)
        t = 0.0
        for p, q in zip(pts, pts[1:]):
            if math.hypot(q[0] - p[0], q[1] - p[1]) > 1e-6:
                t = math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) % 90.0
                break
    else:
        return 0.0
    return 0.0 if t > 90.0 - 1e-6 else t


def _turn_gap(a, b):
    """Degrees between two orientations taken modulo a quarter turn."""
    d = abs(a - b) % 90.0
    return min(d, 90.0 - d)


# Rooms turned alike within this many degrees stand in one turned block.
TURN_TOL = 0.5


def _centroid(r):
    from db.castle_grammar.geometry import shape_of
    try:
        s = shape_of(r)
    except Exception:
        return None
    c = s.centroid
    if not s.contains(c):
        c = s.representative_point()
    return (c.x, c.y)


def _outline_corners(o):
    """A box or n-gon outline's corners, counter-clockwise."""
    if o["type"] == "box":
        ux, uy = _rot(1.0, 0.0, o["yaw"])
        vx, vy = -uy, ux
        cx, cy, hl, hd = o["cx"], o["cy"], o["hl"], o["hd"]
        return [(cx + ux * hl * a + vx * hd * b, cy + uy * hl * a + vy * hd * b)
                for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    if o["type"] == "ngon":
        n, R = o["n"], o["R"]
        return [(o["cx"] + R * math.cos(math.radians(o["rot"]) + 2 * math.pi * k / n),
                 o["cy"] + R * math.sin(math.radians(o["rot"]) + 2 * math.pi * k / n)) for k in range(n)]
    return []


def _norm_box(o):
    """A box outline with its yaw taken into [0, 90) (a quarter turn swaps
    its halves), and 0 when it is within a hair of the axes."""
    t = float(o["yaw"]) % 180.0
    if t >= 90.0:
        t -= 90.0
        o["hl"], o["hd"] = o["hd"], o["hl"]
    if t < 1e-6 or t > 90.0 - 1e-6:
        if t > 45.0:
            o["hl"], o["hd"] = o["hd"], o["hl"]
        t = 0.0
    o["yaw"] = t
    return o


def _outline_holds(o, x, y):
    """Is (x, y) inside a solid outline (a wall block holds nothing)?"""
    t = o["type"]
    if t == "box":
        dx, dy = _rot(x - o["cx"], y - o["cy"], -o["yaw"])
        return abs(dx) <= o["hl"] + 1e-6 and abs(dy) <= o["hd"] + 1e-6
    if t == "cyl":
        return math.hypot(x - o["cx"], y - o["cy"]) <= o["r"] + 1e-6
    if t == "ngon":
        # inside every face's half-plane (apothem)
        a = o["R"] * math.cos(math.pi / o["n"])
        for k in range(o["n"]):
            th = math.radians(o["rot"]) + math.pi / o["n"] + 2 * math.pi * k / o["n"]
            if (x - o["cx"]) * math.cos(th) + (y - o["cy"]) * math.sin(th) > a + 1e-6:
                return False
        return True
    return False


def _outline_shape(o):
    from shapely.geometry import Point, Polygon
    if o["type"] in ("box", "ngon"):
        return Polygon(_outline_corners(o))
    if o["type"] == "cyl":
        return Point(o["cx"], o["cy"]).buffer(o["r"], 32)
    return None


# A tower's rooms make a regular polygon when every corner on its circle lies
# within NGON_TOL metres of it and on the polygon's angular grid; they make
# the WHOLE polygon when they cover NGON_FULL of it.
NGON_TOL = 0.03
NGON_FULL = 0.97
# A cut drum (a corner drum, a keep's bitten drum) is drawn as its whole parent
# polygon only when other blocks cover this share of the part cut away (the
# rest of the parent is hidden inside them).
NGON_PARENT_BURIED = 0.9
# ...or when the drum always drawn for it (its bounding box's inscribed
# circle) is the parent's own inscribed circle, to within this.
NGON_SAME_DRUM = 0.15


def _circle_fit(pts):
    """Least-squares circle (cx, cy, R) through points (Kasa), or None."""
    n = len(pts)
    if n < 3:
        return None
    sx = sum(p[0] for p in pts) / n
    sy = sum(p[1] for p in pts) / n
    suu = suv = svv = suuu = svvv = suvv = svuu = 0.0
    for x, y in pts:
        u, v = x - sx, y - sy
        suu += u * u
        svv += v * v
        suv += u * v
        suuu += u * u * u
        svvv += v * v * v
        suvv += u * v * v
        svuu += v * u * u
    det = suu * svv - suv * suv
    if abs(det) < 1e-12:
        return None
    a = 0.5 * (suuu + suvv)
    b = 0.5 * (svvv + svuu)
    uc = (a * svv - b * suv) / det
    vc = (b * suu - a * suv) / det
    R = math.sqrt(uc * uc + vc * vc + (suu + svv) / n)
    return sx + uc, sy + vc, R


def ngon_of(shapes, guess=None):
    """The regular polygon a tower's room shapes make: (n, cx, cy, R, rot_deg,
    cover) — `cover` the share of the polygon the rooms fill — or None. Its
    corners are read off the rooms' own corners that lie on one circle."""
    from shapely.ops import unary_union

    pts = []
    for s in shapes:
        for x, y in list(s.exterior.coords)[:-1]:
            p = (round(x, 3), round(y, 3))
            if p not in pts:
                pts.append(p)
    if len(pts) < 5:
        return None
    u = unary_union(shapes)
    hull = [tuple(p) for p in list(u.convex_hull.exterior.coords)[:-1]]
    cands = []
    for c in (_circle_fit(hull), (guess[0], guess[1], None) if guess else None,
              (u.centroid.x, u.centroid.y, None)):
        if c is not None:
            cands.append(c[:2])
    from shapely.geometry import Polygon

    def attempt(cx, cy):
        for _it in range(3):
            ds = [math.hypot(x - cx, y - cy) for x, y in pts]
            R = max(ds)
            on = [p for p, d in zip(pts, ds) if d >= R - NGON_TOL]
            if len(on) < 4:
                return None
            fit = _circle_fit(on)
            if fit is None:
                return None
            cx, cy = fit[0], fit[1]
        ds = [math.hypot(x - cx, y - cy) for x, y in pts]
        R = max(ds)
        on = [p for p, d in zip(pts, ds) if d >= R - NGON_TOL]
        if len(on) < 4:
            return None
        angs = sorted(math.atan2(y - cy, x - cx) % (2 * math.pi) for x, y in on)
        gaps = [(angs[(i + 1) % len(angs)] - angs[i]) % (2 * math.pi) for i in range(len(angs))]
        gaps = [g for g in gaps if g > 1e-3]
        if not gaps:
            return None
        n = int(round(2 * math.pi / min(gaps)))
        if n < 5 or n > 32:
            return None
        step = 2 * math.pi / n
        rot = angs[0]
        tol = max(0.004, NGON_TOL / max(R, 1e-6))
        for a in angs:
            k = (a - rot) / step
            if abs(k - round(k)) * step > tol:
                return None
        R = sum(math.hypot(x - cx, y - cy) for x, y in on) / len(on)
        poly = Polygon([(cx + R * math.cos(rot + step * k), cy + R * math.sin(rot + step * k))
                        for k in range(n)])
        if u.difference(poly.buffer(NGON_TOL, join_style=2)).area > 0.05:
            return None
        cover = u.intersection(poly).area / poly.area if poly.area > 0 else 0.0
        return len(on), (n, cx, cy, R, math.degrees(rot) % (360.0 / n), cover)

    best = None
    for cx, cy in cands:
        got = attempt(cx, cy)
        if got is not None and (best is None or got[0] > best[0]):
            best = got
    return best[1] if best is not None else None


def _replacements(plan, massing):
    """{block index: (yaw, pivot, rooms)} — the authored blocks built from
    their turned rooms' LOCAL (unturned) rects, which stand in the wrong
    place (arch_enclosure's ranges): the turned rooms of one yaw and pivot
    whose local rects all lie in the block and whose bounding box IS the
    block."""
    groups = {}
    for r in plan.get("rooms") or []:
        # Any turn moves a local rect off its room, a half turn included.
        yaw = float(r.get("yaw", 0.0) or 0.0)
        if abs(((yaw + 180.0) % 360.0) - 180.0) < 1e-6 or not r.get("rect"):
            continue
        pv = r.get("pivot")
        if not pv:
            continue
        groups.setdefault((round(yaw, 3), round(float(pv[0]), 3), round(float(pv[1]), 3)), []).append(r)
    out = {}
    for i, b in enumerate(massing):
        if b.get("kind") in ("wall", "tower"):
            continue
        try:
            x1, y1, x2, y2 = (float(b[k]) for k in ("x1", "y1", "x2", "y2"))
        except (KeyError, TypeError, ValueError):
            continue
        best = None
        for (yaw, px, py), rs in groups.items():
            inside = [r for r in rs if x1 - 0.05 <= r["rect"][0] and r["rect"][2] <= x2 + 0.05
                      and y1 - 0.05 <= r["rect"][1] and r["rect"][3] <= y2 + 0.05]
            if not inside:
                continue
            bx1 = min(r["rect"][0] for r in inside)
            by1 = min(r["rect"][1] for r in inside)
            bx2 = max(r["rect"][2] for r in inside)
            by2 = max(r["rect"][3] for r in inside)
            ix = max(0.0, min(x2, bx2) - max(x1, bx1)) * max(0.0, min(y2, by2) - max(y1, by1))
            un = (x2 - x1) * (y2 - y1) + (bx2 - bx1) * (by2 - by1) - ix
            iou = ix / un if un > 0 else 0.0
            if iou >= 0.9 and (best is None or len(inside) > len(best[2])):
                best = (yaw, (px, py), inside)
        if best is not None:
            out[i] = best
    return out


def _replaced_outlines(plan, massing):
    """(outlines_by_idx, repl) for authored blocks whose raw massing rect is
    their turned rooms' unturned local rect (_replacements). Computed before
    assign_rooms / _room_cover so turned enclosure ranges never test empty air."""
    repl = _replacements(plan, massing)
    outs = {}
    for i, (yaw, (px, py), _inside) in repl.items():
        b = massing[i]
        x1, y1, x2, y2 = (float(b[k]) for k in ("x1", "y1", "x2", "y2"))
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        qx, qy = _rot(cx - px, cy - py, yaw)
        outs[i] = _norm_box({"type": "box", "cx": px + qx, "cy": py + qy, "yaw": yaw,
                             "hl": (x2 - x1) / 2.0, "hd": (y2 - y1) / 2.0, "replaced": True})
    return outs, repl


def authored_outlines(plan, rooms_of=None):
    """(outlines, local): per AUTHORED block its outline as its rooms say —

      {"type": "wall"}                               a curtain box, as it is
      {"type": "box", cx, cy, yaw, hl, hd}           a range, gate or square
                                                     tower (yaw 0: its own box)
      {"type": "ngon", cx, cy, n, R, rot}            a tower whose rooms are a
                                                     regular polygon (R its
                                                     circumradius, rot the
                                                     first corner's angle)
      {"type": "cyl", cx, cy, r}                     a drum the rooms do not
                                                     describe: drawn as ever

    plus "replaced": True on a block RE-PLACED to its rooms (built from their
    local rects), and `local` = {block: [the rooms it was built from]}. The
    shell's outlines only: heights and room assignment are keep_dims' own."""
    from shapely.geometry import box
    from db.castle_grammar.geometry import shape_of

    massing = plan.get("massing") or []
    rooms_of = rooms_of if rooms_of is not None else assign_rooms(plan)
    repl_outs, repl = _replaced_outlines(plan, massing)
    outs, local = [], {}
    solid_boxes = [(j, _outline_shape(repl_outs[j]) if j in repl_outs
                    else box(float(b["x1"]), float(b["y1"]), float(b["x2"]), float(b["y2"])))
                   for j, b in enumerate(massing) if b.get("kind") != "wall"]
    for i, b in enumerate(massing):
        x1, y1, x2, y2 = (float(b[k]) for k in ("x1", "y1", "x2", "y2"))
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        kind = b.get("kind")
        plain = {"type": "box", "cx": cx, "cy": cy, "yaw": 0.0, "hl": (x2 - x1) / 2.0, "hd": (y2 - y1) / 2.0}
        if kind == "wall":
            outs.append({"type": "wall"})
            continue
        rs = [r for r, k in rooms_of.get(i) or [] if k not in OPEN_KINDS]
        if i in repl:
            outs.append(dict(repl_outs[i]))
            local[i] = repl[i][2]
            continue
        shapes = []
        for r in rs:
            try:
                shapes.append(shape_of(r))
            except Exception:
                continue
        if kind == "tower":
            fit = ngon_of(shapes, (cx, cy)) if shapes else None
            if fit is not None:
                n, fcx, fcy, R, rot, cover = fit
                ok = cover >= NGON_FULL
                if not ok and b.get("shape") == "cyl":
                    # A CUT drum (a stair cell let into it, a chord, a bite)
                    # stands as its whole parent where the drum the builder
                    # always drew for it is that parent's own inscribed
                    # circle (the parent only puts back its corners), or
                    # where the part cut away is buried in other blocks.
                    apothem = R * math.cos(math.pi / n)
                    ok = (math.hypot(fcx - cx, fcy - cy) <= NGON_SAME_DRUM
                          and abs(apothem - min(x2 - x1, y2 - y1) / 2.0) <= NGON_SAME_DRUM)
                if not ok:
                    from shapely.geometry import Polygon
                    from shapely.ops import unary_union
                    par = Polygon([(fcx + R * math.cos(math.radians(rot) + 2 * math.pi * k / n),
                                    fcy + R * math.sin(math.radians(rot) + 2 * math.pi * k / n))
                                   for k in range(n)])
                    cut = par.difference(unary_union(shapes))
                    others = unary_union([s for j, s in solid_boxes if j != i])
                    ok = cut.area > 0 and cut.intersection(others).area >= NGON_PARENT_BURIED * cut.area
                if ok:
                    outs.append({"type": "ngon", "cx": fcx, "cy": fcy, "n": n, "R": R, "rot": rot})
                    continue
            if b.get("shape") == "cyl":
                outs.append({"type": "cyl", "cx": cx, "cy": cy, "r": min(x2 - x1, y2 - y1) / 2.0})
            else:
                outs.append(plain)
            continue
        # A range or gate whose rooms are all turned alike stands turned with
        # them: the least rectangle at their turn round all of them.
        turns = [room_turn(r, s) for r, s in zip(rs, shapes)] if len(shapes) == len(rs) else []
        if turns and all(_turn_gap(t, turns[0]) <= TURN_TOL for t in turns) \
                and _turn_gap(turns[0], 0.0) > DERIVED_SKEW:
            from shapely import affinity
            from shapely.ops import unary_union
            t = turns[0]
            u = affinity.rotate(unary_union(shapes), -t, origin=(0, 0))
            u1, v1, u2, v2 = u.bounds
            ccx, ccy = _rot((u1 + u2) / 2.0, (v1 + v2) / 2.0, t)
            outs.append({"type": "box", "cx": ccx, "cy": ccy, "yaw": t,
                         "hl": (u2 - u1) / 2.0, "hd": (v2 - v1) / 2.0})
            continue
        outs.append(plain)
    return outs, local


def derived_blocks(plan, rooms_of=None, level_y=None, grade=None, unhoused=None, authored=None):
    """The blocks the plan's massing forgot (see the module docstring), in a
    fixed order: [{"block": massing dict, "top_z", "rooms": [plan keys]}] —
    the rooms square to the plan's axes first, exactly as before turned rooms
    were housed, then one family of turned rooms after another (a turned
    block carries `yaw`, `centre`, `length` and `depth`; its x1..y2 are its
    envelope). Empty for a plan without massing (the client draws its plain
    keep). The plan keys of the roofed rooms at or above grade it could not
    house (in a group with no room at grade) are appended to `unhoused` when
    a list is given. `authored` is authored_outlines' answer, when the caller
    has it: the rooms a re-placed block houses are not orphans."""
    from shapely import affinity
    from shapely.geometry import box
    from shapely.ops import unary_union
    from db.castle_grammar.geometry import shape_of

    if not (plan or {}).get("massing"):
        return []
    rooms_of = rooms_of if rooms_of is not None else assign_rooms(plan)
    if level_y is None or grade is None:
        level_y, grade = storey_heights(plan, open_roof_rooms(plan, rooms_of))
    authored = authored if authored is not None else authored_outlines(plan, rooms_of)
    roofed, _walks = orphan_rooms(plan, rooms_of, authored)
    families = []   # [(turn, [clusters])], the square family first
    square = []
    for r in roofed:
        # A cellar has no outside: only rooms at or above grade stand in a block.
        if r.get("z", 0) < grade:
            continue
        s = shape_of(r)
        if skew(r, s) <= DERIVED_SKEW:
            square.append({"rooms": [r], "shape": s})
            continue
        # A TURNED room stands in a block turned with it: rooms turned alike
        # (within TURN_TOL degrees, a quarter turn apart being alike) are
        # grouped in that family's own frame, where they are square.
        t = room_turn(r, s)
        fam = next((f for f in families if _turn_gap(f[0], t) <= TURN_TOL), None)
        if fam is None:
            fam = (t, [])
            families.append(fam)
        fam[1].append({"rooms": [r], "shape": affinity.rotate(s, -fam[0], origin=(0, 0))})

    def fill(shape):
        bb = box(*shape.bounds).area
        return shape.area / bb if bb > 0 else 0.0

    def merge(clusters):
        # Merge the best-filling joined pair, again and again (first pair wins
        # a tie, so the order is the plan's): a gate range's rooms either side
        # of the passage become one block each, a stair stack one, an L two.
        while True:
            best = None
            for i in range(len(clusters)):
                for j in range(i + 1, len(clusters)):
                    a, b = clusters[i]["shape"], clusters[j]["shape"]
                    if not _joined(a, b):
                        continue
                    u = unary_union([a, b])
                    fl = fill(u)
                    if fl >= DERIVED_FILL - 1e-9 and (best is None or fl > best[0] + 1e-9):
                        best = (fl, i, j, u)
            if best is None:
                break
            _fl, i, j, u = best
            clusters[i] = {"rooms": clusters[i]["rooms"] + clusters[j]["rooms"], "shape": u}
            del clusters[j]
        return clusters

    out = []
    for turn, clusters in [(0.0, square)] + families:
        for c in merge(clusters):
            # A block stands on the ground: a group with no room at grade (an
            # oriel, a jettied garderobe, a bridging gallery) is not housed.
            if min(r.get("z", 0) for r in c["rooms"]) > grade:
                if unhoused is not None:
                    unhoused.extend(r.get("key") or "" for r in c["rooms"])
                continue
            u1, v1, u2, v2 = c["shape"].bounds
            if u2 - u1 <= 1e-3 or v2 - v1 <= 1e-3:
                continue
            top_z = max(r.get("z", 0) for r in c["rooms"])
            w, l = u2 - u1, v2 - v1
            roof = "hip" if min(w, l) / max(w, l) > DERIVED_HIP else "gable"
            if turn == 0.0:
                blk = {"kind": "range", "x1": round(u1, 3), "y1": round(v1, 3),
                       "x2": round(u2, 3), "y2": round(v2, 3),
                       "h": round(level_y(top_z + 1), 3), "roof": roof, "derived": True}
            else:
                cx, cy = _rot((u1 + u2) / 2.0, (v1 + v2) / 2.0, turn)
                x1, y1, x2, y2 = _rect_envelope(cx, cy, turn, w / 2.0, l / 2.0)
                blk = {"kind": "range", "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                       "h": round(level_y(top_z + 1), 3), "roof": roof, "derived": True,
                       "yaw": round(turn, 4), "centre": [round(cx, 3), round(cy, 3)],
                       "length": round(w, 3), "depth": round(l, 3)}
            out.append({"block": blk, "top_z": top_z,
                        "rooms": sorted(r.get("key") or "" for r in c["rooms"])})
    return out


def keep_dims(plan):
    """Per massing block (in the plan's order, then one per derived block):
    the plan's `h`, the height both tiers draw (`h`), whether it grew, the
    storey on top and what the rooms need. None for a plan without massing."""
    massing = (plan or {}).get("massing") or []
    if not massing:
        return None
    rooms_of = assign_rooms(plan)
    open_keys = open_roof_rooms(plan, rooms_of)
    level_y, grade = storey_heights(plan, open_keys)
    covered = _room_cover(plan)
    blocks = []
    for i, b in enumerate(massing):
        h_plan = float(b.get("h", 0.0))
        rs = rooms_of.get(i) or []
        top_z = max((r.get("z", 0) for r, _k in rs), default=None)
        walk = top_z is not None and any(k in WALK_KINDS and r.get("z", 0) == top_z for r, k in rs)
        need = None
        if top_z is not None:
            # A walk's floor IS the block's roof; any other top storey's roof
            # deck sits a whole storey over its floor.
            need = round(level_y(top_z) if walk else level_y(top_z + 1), 3)
        h = h_plan
        if need is not None and need > exterior_walk(b, h_plan) + EPS:
            h = math.ceil((h_plan + need - exterior_walk(b, h_plan)) * 100.0 - 1e-6) / 100.0
        standalone = (top_z is None and b.get("kind") != "wall"
                      and covered(b) < STANDALONE_COVER)
        # `rooms`: the plan keys assign_rooms gave the block, as a derived
        # block's (additive: the interior's lower wings cover a room by its
        # owning block, game/src/render/keepCover.ts).
        blocks.append({"h_plan": h_plan, "h": h, "grown": h > h_plan, "top_z": top_z,
                       "walk": bool(walk), "need": need, "standalone": standalone,
                       "rooms": sorted(r.get("key") or "" for r, _k in rs)})
    # The blocks the massing forgot, after every authored one: blocks[i]
    # still describes massing[i] for i < len(massing), and shell_massing
    # appends each derived block's footprint in this same order. Its `h` is
    # its rooms' need exactly (nothing to grow from); `block` carries the
    # massing dict shell_massing serves, `rooms` the plan keys it covers.
    unhoused = []
    authored = authored_outlines(plan, rooms_of)
    for dv in derived_blocks(plan, rooms_of, level_y, grade, unhoused, authored):
        h = dv["block"]["h"]
        blocks.append({"h_plan": h, "h": h, "grown": False, "top_z": dv["top_z"],
                       "walk": False, "need": h, "standalone": False,
                       "derived": True, "block": dv["block"], "rooms": dv["rooms"]})
    # The rooms that open into their roof, with the eaves they rise to (the
    # block's wall head as both tiers draw it, over the grade floor).
    open_roof = [{"key": k, "block": i, "eaves": round(exterior_walk(massing[i], blocks[i]["h"]), 3)}
                 for k, i in sorted(open_keys.items())]
    return {"version": KEEP_DIMS_VERSION, "grade": grade, "blocks": blocks, "open_roof": open_roof,
            "unhoused": sorted(unhoused)}


# ---- THE SHELL'S FACES ---------------------------------------------------------
#
# MIRROR: game/src/render/castleDress.ts (CASTLE_WALL, wallFaceOut) and
# game/src/tiers/InteriorTier.ts (WALL_THICKNESS, WALL_INSET, classifyAt). A
# tall castle's storey views stand every OUTER wall (open air beyond it) and
# every COURT wall (a court, or open air over one — classifyAt, probing
# CLASS_PROBE out) CENTRED on its room edge, half its thickness outside the
# room and half inside (the user, 2026-09-24: thinner walls, grown "50% each
# way"): OUTER_WALL, COURT_WALL, or TURRET_WALL for either in a turret room
# (is_turret_room). A partition is WALL_THICKNESS, half on each side, as ever.
# So a wall's outward face stands wall_face(thickness) outside its room edge,
# and that is how far the massing view grows a block's face to meet it.
# castle_shell_sweep.parity pins every number here against its source.
WALL_THICKNESS = 0.22   # const WALL_THICKNESS
WALL_INSET = 0.06       # const WALL_INSET
OUTER_WALL = 1.0        # CASTLE_WALL.outer
COURT_WALL = 0.6        # CASTLE_WALL.court
TURRET_WALL = 0.6       # CASTLE_WALL.turret
TURRET_APOTHEM = 2.0    # CASTLE_WALL.turretApothem
CLASS_PROBE = 0.35      # addWall's classifyAt probe, out from the edge


def wall_face(thickness):
    """How far outside its room's edge a storey-view castle wall of this
    thickness has its outward face (castleDress wallFaceOut): centred, half
    of it."""
    return round(thickness / 2.0, 6)


OUTER_FACE = wall_face(OUTER_WALL)     # 0.5
COURT_FACE = wall_face(COURT_WALL)     # 0.3
TURRET_FACE = wall_face(TURRET_WALL)   # 0.3


def inscribed_radius(shape):
    """The radius of the largest circle a room's shape holds (castleDress
    inscribedRadius): a regular polygon's apothem."""
    import shapely
    try:
        return float(shapely.maximum_inscribed_circle(shape, 0.001).length)
    except Exception:
        return 0.0


def is_turret_room(r, shape=None):
    """A room whose outer and court walls are TURRET_WALL (castleDress
    isTurretRoom): a SMALL stair room — its spiral must turn inside them — or
    a SMALL round or polygon room (more than four corners): its inscribed
    circle under TURRET_APOTHEM, read to the centimetre as the client reads it
    (a stair cell, a stair turret, a small drum, an oriel bay; not a tower
    storey that is one great stair hall). Never an open-air room (a court, a
    wall walk)."""
    if _room_kind(r) in OPEN_KINDS:
        return False
    stair = r.get("kind") == "stairs" or bool(r.get("stair_kind"))
    if shape is None:
        from db.castle_grammar.geometry import shape_of
        try:
            shape = shape_of(r)
        except Exception:
            return False
    if not stair and len(shape.exterior.coords) - 1 <= 4:
        return False
    return round(inscribed_radius(shape), 2) < TURRET_APOTHEM

# Faces are sampled every FACE_STEP metres; a sample counts for storey z when a
# room of the block reaches the face there (a point FACE_REACH inside it is in
# the room).
FACE_STEP = 0.5
FACE_REACH = 0.1
# A window is on its block's face when its room edge lies within this of the
# face's (ungrown) line; else the massing view has no face for it.
WINDOW_ON_FACE = 0.6
# ...and on a drum drawn as ever (not the rooms' own polygon), this much
# further: the drum is round, the rooms are not quite.
WINDOW_ON_DRUM = 0.9
# (Phase W, RW7) a window with no face that near is SNAPPED to one this near.
WINDOW_SNAP = 1.2
# (FW1) ...now along its forward ray to the face it leaves its block by, this
# far at most (a thick wall's depth, a square room inscribed in a drum), that
# face within half a facet of the window or RAY_MIN_DOT (~32 degrees: a stair
# cell's slit splayed through a tower's facet), whichever is the wider; a
# room edge ON a drum within RAY_DRUM_ON (60 degrees).
WINDOW_REACH = 3.0
RAY_MIN_DOT = 0.85
RAY_DRUM_ON = 0.5


class _Classes:
    """InteriorTier's classifyAt, per storey, over every room of the plan:
    0 outer (open air, and over no court below), 1 court (a court of this
    storey, or open air over one below with no room between), 2 shared.
    Each storey's rooms are unioned once (open-air ones apart), and each
    union prepared, so a face's samples are one call per storey."""

    def __init__(self, plan):
        import shapely
        from shapely.ops import unary_union
        from db.castle_grammar.geometry import shape_of
        by_z = {}
        for r in plan.get("rooms") or []:
            try:
                s = shape_of(r)
            except Exception:
                continue
            by_z.setdefault(r.get("z", 0), ([], []))[0 if _room_kind(r) in OPEN_KINDS else 1].append(s)
        self.open, self.solid = {}, {}
        for z, (op, so) in by_z.items():
            for d, ss in ((self.open, op), (self.solid, so)):
                if ss:
                    u = unary_union(ss).buffer(0)
                    shapely.prepare(u)
                    d[z] = u
        self.zs = sorted(by_z)

    def at(self, xs, ys, z):
        import numpy as np
        import shapely
        n = len(xs)
        in_open = shapely.contains_xy(self.open[z], xs, ys) if z in self.open else np.zeros(n, bool)
        in_solid = shapely.contains_xy(self.solid[z], xs, ys) if z in self.solid else np.zeros(n, bool)
        in_any = in_open | in_solid
        over = np.zeros(n, bool)
        lower = [zz for zz in self.zs if zz < z]
        for zc in lower:
            if zc not in self.open:
                continue
            m = shapely.contains_xy(self.open[zc], xs, ys) & ~in_any
            if not m.any():
                continue
            for zb in lower:
                if zb > zc and zb in self.solid:
                    m &= ~shapely.contains_xy(self.solid[zb], xs, ys)
            over |= m
        return np.where(~in_any, np.where(over, 1, 0), np.where(in_open, 1, 2))


def _faces(o):
    """[(ax, ay, bx, by, nx, ny)] of a solid outline, outward normals (a drum
    as a 24-gon)."""
    if o["type"] == "cyl":
        n, R, rot = 24, o["r"] / math.cos(math.pi / 24), 0.0
        pts = [(o["cx"] + R * math.cos(rot + 2 * math.pi * k / n),
                o["cy"] + R * math.sin(rot + 2 * math.pi * k / n)) for k in range(n)]
    else:
        pts = _outline_corners(o)
    out = []
    for k in range(len(pts)):
        (ax, ay), (bx, by) = pts[k], pts[(k + 1) % len(pts)]
        ln = math.hypot(bx - ax, by - ay)
        if ln < 1e-9:
            continue
        out.append((ax, ay, bx, by, (by - ay) / ln, -(bx - ax) / ln))   # corners CCW: right normal
    return out


def _box_face_order(o):
    """A box's faces reordered +u, -u, +v, -v (the builder's FACE_N order,
    +X, -X, +Z, -Z, in the block's own frame)."""
    f = _faces(o)          # CCW from (-hl, -hd): -v, +u, +v, -u
    return [f[1], f[3], f[2], f[0]]


def _grow_faces(o, rooms, others, classes, grade, courts):
    """Each face's growth (see shell_massing): the furthest outward wall face
    the storey views stand along it — OUTER_FACE where a room of the block
    looks over open air there at any storey, COURT_FACE where one looks over a
    court, TURRET_FACE either way where that room is a turret room, else 0 —
    from the storey views' own classification wherever a room of the block
    reaches the face; a face no room reaches (a roomless porch, a gate tower)
    by what stands beyond it."""
    import numpy as np
    import shapely
    from db.castle_grammar.geometry import shape_of

    faces = _box_face_order(o) if o["type"] == "box" else _faces(o)
    by_z = {}
    for r in rooms:
        try:
            s = shape_of(r)
        except Exception:
            continue
        by_z.setdefault(r.get("z", 0), []).append((s, is_turret_room(r, s)))
    out = []
    for ax, ay, bx, by, nx, ny in faces:
        ln = math.hypot(bx - ax, by - ay)
        k = max(2, int(math.ceil(ln / FACE_STEP)))
        t = (np.arange(k) + 0.5) / k
        px, py = ax + (bx - ax) * t, ay + (by - ay) * t
        ix, iy = px - nx * FACE_REACH, py - ny * FACE_REACH
        qx, qy = px + nx * CLASS_PROBE, py + ny * CLASS_PROBE
        seen = set()
        grows = [0.0]
        for z, shapes in by_z.items():
            if z < grade:
                continue
            for s, turret in shapes:
                reach = shapely.contains_xy(s, ix, iy)
                if not reach.any():
                    continue
                cls = {int(c) for c in classes.at(qx[reach], qy[reach], z)}
                seen.update(cls)
                if cls & {0, 1}:
                    grows.append(TURRET_FACE if turret else OUTER_FACE if 0 in cls else COURT_FACE)
        if seen:
            out.append(max(grows))
            continue
        # No room reaches this face: what stands beyond it decides.
        beyond = np.zeros(k, bool)
        for s in others:
            beyond |= shapely.contains_xy(s, qx, qy)
        free = ~beyond
        if free.any():
            cl = classes.at(qx[free], qy[free], grade)
            inc = np.zeros(int(free.sum()), bool)
            for c in courts:
                inc |= shapely.contains_xy(c, qx[free], qy[free])
            seen.update(int(c) for c in np.where(inc, 1, cl))
        else:
            seen.add(2)
        out.append(OUTER_FACE if 0 in seen else COURT_FACE if 1 in seen else 0.0)
    return out


def _grown(o, grow):
    """The outline with its faces moved out by `grow`."""
    g = dict(o)
    if o["type"] == "box":
        gpu, gmu, gpv, gmv = grow
        ux, uy = _rot(1.0, 0.0, o["yaw"])
        vx, vy = -uy, ux
        du, dv = (gpu - gmu) / 2.0, (gpv - gmv) / 2.0
        g["cx"] = o["cx"] + ux * du + vx * dv
        g["cy"] = o["cy"] + uy * du + vy * dv
        g["hl"] = o["hl"] + (gpu + gmu) / 2.0
        g["hd"] = o["hd"] + (gpv + gmv) / 2.0
    elif o["type"] == "ngon":
        g["R"] = o["R"] + max(grow) / math.cos(math.pi / o["n"])
    elif o["type"] == "cyl":
        g["r"] = o["r"] + max(grow)
    return g


def _envelope(o):
    if o["type"] == "box":
        return _rect_envelope(o["cx"], o["cy"], o["yaw"], o["hl"], o["hd"])
    if o["type"] == "cyl":
        return [round(o["cx"] - o["r"], 3), round(o["cy"] - o["r"], 3),
                round(o["cx"] + o["r"], 3), round(o["cy"] + o["r"], 3)]
    pts = _outline_corners(o)
    return [round(min(p[0] for p in pts), 3), round(min(p[1] for p in pts), 3),
            round(max(p[0] for p in pts), 3), round(max(p[1] for p in pts), 3)]


def shell(plan, dims=None):
    """(served massing, info): see shell_massing. `info` carries what the
    windows are placed with — each served block's grown outline and its
    ungrown one, its faces' growth, which block each room stands in, and the
    storey rule — or None for a plan without massing."""
    massing = (plan or {}).get("massing") or []
    dims = dims if dims is not None else keep_dims(plan)
    if not massing or not dims:
        return [dict(b) for b in massing], None
    from db.castle_grammar.geometry import court_shape, shape_of

    rooms_of = assign_rooms(plan)
    open_keys = open_roof_rooms(plan, rooms_of)
    level_y, grade = storey_heights(plan, open_keys)
    outs, local = authored_outlines(plan, rooms_of)
    by_key = {r.get("key"): r for r in plan.get("rooms") or []}
    n = len(massing)
    # Every served block's ungrown outline and its rooms.
    outlines, block_rooms = [], []
    for i, b in enumerate(massing):
        o = outs[i]
        rs = [r for r, k in rooms_of.get(i) or [] if k not in OPEN_KINDS or k in WALK_KINDS]
        if o.get("replaced"):
            keep = []
            for r in rs:
                c = _centroid(r)
                if c is not None and _outline_holds(o, c[0], c[1]):
                    keep.append(r)
            rs = keep + [r for r in local.get(i, []) if r not in keep]
        outlines.append(o)
        block_rooms.append(rs)
    for d in dims["blocks"][n:]:
        blk = d["block"]
        if "yaw" in blk:
            o = _norm_box({"type": "box", "cx": blk["centre"][0], "cy": blk["centre"][1], "yaw": blk["yaw"],
                           "hl": blk["length"] / 2.0, "hd": blk["depth"] / 2.0})
        else:
            o = {"type": "box", "cx": (blk["x1"] + blk["x2"]) / 2.0, "cy": (blk["y1"] + blk["y2"]) / 2.0,
                 "yaw": 0.0, "hl": (blk["x2"] - blk["x1"]) / 2.0, "hd": (blk["y2"] - blk["y1"]) / 2.0}
        outlines.append(o)
        block_rooms.append([by_key[k] for k in d.get("rooms") or [] if k in by_key])
    shapes = [_outline_shape(o) for o in outlines]
    classes = _Classes(plan)
    courts = [court_shape(c) for c in plan.get("courts") or []]
    courts += [shape_of(r) for r in plan.get("rooms") or []
               if r.get("z", 0) == grade and _room_kind(r) in OPEN_KINDS and r.get("kind") not in WALK_KINDS]
    served, grown, grows = [], [], []
    room_block = {}
    for i, o in enumerate(outlines):
        b = massing[i] if i < n else dims["blocks"][i]["block"]
        nb = dict(b)
        # THE HEIGHT BOTH TIERS DRAW (shell_massing's promise): where the
        # rooms needed more than the exterior showed, the grown `h`, with the
        # plan's own beside it as `h_plan`. (f11bd96 folded shell_massing into
        # this pass and dropped the two lines by accident: the settlement tier
        # then drew a grown block at its plan height and cut its top storey's
        # windows off as over the wall head.)
        if i < n and dims["blocks"][i].get("grown"):
            nb["h_plan"] = b.get("h")
            nb["h"] = dims["blocks"][i]["h"]
        if o["type"] == "wall":
            served.append(nb)
            grown.append(o)
            grows.append(None)
            continue
        others = [s for j, s in enumerate(shapes) if j != i and s is not None]
        g = _grow_faces(o, block_rooms[i], others, classes, grade, courts)
        if o["type"] in ("ngon", "cyl"):
            g = [max(g)] if g else [0.0]
        go = _grown(o, g)
        grown.append(go)
        grows.append(g)
        for r in block_rooms[i]:
            room_block.setdefault(r.get("key"), i)
        env = _envelope(go)
        if i < n:
            nb["plan_rect"] = [b["x1"], b["y1"], b["x2"], b["y2"]]
        nb["x1"], nb["y1"], nb["x2"], nb["y2"] = env
        nb["grow"] = [round(v, 3) for v in g]
        if go["type"] == "box" and go["yaw"] != 0.0:
            nb["yaw"] = round(go["yaw"], 4)
            nb["centre"] = [round(go["cx"], 3), round(go["cy"], 3)]
            nb["length"] = round(2.0 * go["hl"], 3)
            nb["depth"] = round(2.0 * go["hd"], 3)
        elif go["type"] == "box":
            for k in ("yaw", "centre", "length", "depth"):
                nb.pop(k, None)
        if go["type"] == "ngon":
            nb["sides"] = go["n"]
            nb["centre"] = [round(go["cx"], 3), round(go["cy"], 3)]
            nb["radius"] = round(go["R"], 3)
            nb["radius_plan"] = round(o["R"], 3)
            nb["rot"] = round(go["rot"], 4)
        if o.get("replaced"):
            nb["replaced"] = True
        storeys = [r.get("z", 0) for r in block_rooms[i]
                   if r.get("z", 0) >= grade and _room_kind(r) not in WALK_KINDS]
        if storeys:
            nb["floors"] = [round(level_y(z), 3) for z in range(grade, max(storeys) + 1)]
            # ...and the deck over its top storey: past it the block is
            # exterior only (its height is the plan's, not its rooms').
            nb["deck"] = round(level_y(max(storeys) + 1), 3)
        served.append(nb)
    info = {"outlines": outlines, "grown": grown, "grow": grows, "room_block": room_block,
            "level_y": level_y, "grade": grade}
    return served, info


def shell_massing(plan, dims=None):
    """The plan's massing as both tiers draw it: fresh dicts (the cached plan
    is never touched), `h` the grown height where one grew, with the plan's
    own beside it as `h_plan` — then the derived blocks (`derived: true`),
    one per keep_dims entry past the authored ones, in that order.

    THE PLAN IS THE CASTLE: each solid block also carries its OUTLINE as the
    storey views draw it round its rooms (a curtain `wall` block is served as
    it is) — see the module docstring, THE SHELL'S OUTLINES — with x1..y2 its
    axis-aligned envelope, so every reader of the old boxes still has one."""
    return shell(plan, dims)[0]


def serve_keep(plan, dims=None, style=None, door=None):
    """Everything world_api serves for a plan-built keep, from ONE pass:
    {"dims": keep_dims, "massing": the shell massing, "windows": THE ONE
    WINDOW LIST both tiers draw (db/window_list.py, Phase W: the plan's
    windows the outside can show and the facade fill, culled, spaced and
    grouped once, each with a stable `id`), "plan_windows": compute_windows'
    list, "plan_rows": the list's non-blind windows as compute_windows
    dicts (their fitted width; world_api _plan_window_rows), "dropped": what
    the list left out and why, "facade_windows": [] (retired into
    `windows`; kept one version so an older client degrades),
    "outdoor_lights": the courts', walks' and gate passages' lights
    (served_outdoor_lights)}. `style` is the castle's (castle_style): its
    window_arch, tower_form and group_round decide the culls and groups;
    `door` (FW8) a town castle's chosen keep door in the plan frame, which the
    list and the fill keep clear in place of the plan entrance's (both key
    the memo). None for a plan without massing.

    Pure in the plan, and the window pass alone (castle_plan's, verbatim)
    costs a few hundred milliseconds on a big keep, which every settlement
    and building payload would pay: the answer is kept per plan CONTENT (a
    checksum of its canonical JSON — the cached file is read afresh each
    request, so its identity says nothing) in a small LRU. Callers must not
    mutate what it returns."""
    import json
    import zlib
    from db.castle_windows import window_pass
    from db.window_list import precull, style_of, window_list

    sty = style_of(style)
    if door is not None:
        door = (round(float(door[0]), 2), round(float(door[1]), 2))
    key = None
    if dims is None:
        try:
            blob = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode("utf-8")
            key = (len(blob), zlib.crc32(blob), zlib.adler32(blob), sty, door)
        except (TypeError, ValueError):
            key = None
        if key is not None and key in _SERVED:
            _SERVED.move_to_end(key)
            return _SERVED[key]
    dims = dims if dims is not None else keep_dims(plan)
    if not dims:
        return None
    sh = shell(plan, dims)
    wp = window_pass(plan, dims)
    wins = wp["windows"]
    served = served_windows(plan, dims, sh, wins)
    # (FW2) culled BEFORE the fill reads which windows are faceless
    K, served = precull(plan, sh, served, sty, door)
    try:
        fill = facade_windows(plan, dims, sh, served, wp, door)
    except Exception as exc:
        # The fill is dressing: a keep whose fill cannot be read keeps its
        # plan windows (and says why in the log).
        print(f"[keep_dims] no facade fill: {type(exc).__name__}: {exc}")
        fill = []
    final, rows, dropped = window_list(plan, sh, served, fill, wins, sty, K)
    out = {"dims": dims, "massing": sh[0], "windows": final, "plan_windows": wins, "plan_rows": rows,
           "dropped": dropped, "facade_windows": [],
           # (the diagnostics' raw lists: served_windows' - index for index
           # with plan_windows - and the fill, before the one list's culls)
           "served_plan": served, "fill": fill}
    # The keep's outdoor lights (served_outdoor_lights): dressing too — a
    # keep whose lights cannot be read keeps everything else.
    try:
        out["outdoor_lights"] = served_outdoor_lights(plan, sh[1])
    except Exception as exc:
        print(f"[keep_dims] no outdoor lights: {type(exc).__name__}: {exc}")
        out["outdoor_lights"] = []
    # ...and its COURTS (PLAN_WILD W6, served_courts): dressing too.
    try:
        out["courts"] = served_courts(plan)
    except Exception as exc:
        print(f"[keep_dims] no courts: {type(exc).__name__}: {exc}")
        out["courts"] = []
    if key is not None:
        _SERVED[key] = out
        while len(_SERVED) > SERVED_CACHE:
            _SERVED.popitem(last=False)
    return out


# serve_keep's memo: the last few keeps served, by plan content.
SERVED_CACHE = 24
_SERVED = OrderedDict()


def served_windows(plan, dims=None, sh=None, wins=None):
    """The Keep lot's `windows`: castle_windows.compute_windows' list in the
    plan frame (each ON ITS ROOM EDGE), each with the storey's floor over grade
    (`fy`), the served block whose face it sits on (`block`: its room's, or
    the block a room overhanging it presents that wall), which face (`face`:
    a box's in +X, -X, +Y, -Y order of its own frame, a polygon's k-th from
    its first corner, 0 on a drum) and how far out along its normal that
    grown face stands (`off`) — `off` None when no block has a face within
    WINDOW_ON_FACE of the room edge (the massing view cannot show it; the
    storey views still cut it). Each carries its room's light class too
    (light_windows: `light_cls`, `light_idx`, a chapel's `light_name`)."""
    from db.castle_windows import compute_windows, plan_windows_payload

    wins = wins if wins is not None else compute_windows(plan, dims)
    if sh is None:
        sh = shell(plan, dims)
    served, info = sh
    if info is None:
        return light_windows(plan, plan_windows_payload(wins))
    out = light_windows(plan, plan_windows_payload(wins, info["level_y"]))
    solid = [i for i, g in enumerate(info["grow"]) if g is not None]

    def face_of(bi, w, own):
        """(|room edge to the face line|, room edge to the GROWN face, face
        index, the drum's radial normal or None) for the face of block `bi`
        the window looks out of, or None. (G4) Only its `own` block's face
        may stand behind the room edge: never snapped backwards onto an
        abutting block."""
        o, go = info["outlines"][bi], info["grown"][bi]
        best = None
        if o["type"] == "cyl":
            # A drum the rooms do not describe is drawn round them as ever:
            # a window of its rooms sits on it at its own bearing.
            dx, dy = w["x"] - o["cx"], w["y"] - o["cy"]
            dist = math.hypot(dx, dy)
            if dist > 1e-6 and (dx * w["nx"] + dy * w["ny"]) / dist > 0.95:
                along = dx * w["nx"] + dy * w["ny"]
                if own or along <= o["r"] + 0.05:
                    best = (max(0.0, abs(o["r"] - along) - WINDOW_ON_DRUM), go["r"] - along, 0, dx / dist, dy / dist)
            return best
        f0 = _box_face_order(o) if o["type"] == "box" else _faces(o)
        f1 = _box_face_order(go) if go["type"] == "box" else _faces(go)
        for k, ((ax, ay, bx, by, nx, ny), (gx, gy, _bx, _by, _nx, _ny)) in enumerate(zip(f0, f1)):
            if nx * w["nx"] + ny * w["ny"] < 0.995:
                continue
            s0 = (ax - w["x"]) * nx + (ay - w["y"]) * ny
            s1 = (gx - w["x"]) * nx + (gy - w["y"]) * ny
            # ...and along the face, within its ends
            ln = math.hypot(bx - ax, by - ay)
            along = ((w["x"] - ax) * (bx - ax) + (w["y"] - ay) * (by - ay)) / (ln or 1.0)
            if along < -0.05 or along > ln + 0.05 or (not own and s0 < -0.05):
                continue
            if best is None or abs(s0) < best[0]:
                best = (abs(s0), s1, k, None, None)
        return best

    def ray_face(bi, w):
        """(FW1) (t to block bi's outline, t to its grown face, face index,
        that face's normal or None where it is the window's) where the
        window's forward ray from its room edge LEAVES the block — None when
        the edge is not inside the block, the exit lies behind it (FW2: never
        snapped backwards onto an abutting block), past WINDOW_REACH, or on a
        face turned too far from the window."""
        o, go = info["outlines"][bi], info["grown"][bi]
        nl = math.hypot(w["nx"], w["ny"]) or 1.0
        nx, ny, x, y = w["nx"] / nl, w["ny"] / nl, w["x"], w["y"]
        if o["type"] == "cyl" and bi == info["room_block"].get(w["room"]):
            # its own drum, which the rooms do not describe: a room corner
            # standing out past the circle is drawn on it at its bearing
            dx, dy = x - o["cx"], y - o["cy"]
            dist = math.hypot(dx, dy) or 1e-9
            if o["r"] < dist <= o["r"] + WINDOW_SNAP and (dx * nx + dy * ny) / dist >= RAY_MIN_DOT:
                # (G4: every drum hit records the drum's radial normal there)
                return 0.0, go["r"] - (dx * nx + dy * ny), 0, dx / dist, dy / dist, None, None, nx, ny
        if not _outline_holds(o, x - nx * 0.05, y - ny * 0.05):
            return None
        if o["type"] == "cyl":
            def exit_t(c):
                dx, dy = x - c["cx"], y - c["cy"]
                b = dx * nx + dy * ny
                disc = b * b - (dx * dx + dy * dy - c["r"] ** 2)
                return None if disc < 0 else -b + math.sqrt(disc)
            t0, t1 = exit_t(o), exit_t(go)
            if t0 is not None and t1 is not None and t0 >= -0.05 and t1 <= WINDOW_REACH:
                hx, hy = x + nx * t0 - o["cx"], y + ny * t0 - o["cy"]
                # (a room edge ON the drum looks out of it at any bearing it can)
                need = RAY_DRUM_ON if t0 <= WINDOW_ON_FACE else RAY_MIN_DOT
                hl = math.hypot(hx, hy) or 1.0
                if (hx * nx + hy * ny) / hl >= need:
                    return t0, t1, 0, hx / hl, hy / hl, None, None, nx, ny
            # ...else straight out to the drum from its centre, where it faces that way
            dx, dy = x - o["cx"], y - o["cy"]
            dist = math.hypot(dx, dy) or 1e-9
            ux, uy = dx / dist, dy / dist
            if ux * nx + uy * ny < RAY_DRUM_ON or go["r"] - dist > WINDOW_REACH:
                return None
            return (o["r"] - dist, go["r"] - dist, 0, ux, uy, o["cx"] + ux * go["r"], o["cy"] + uy * go["r"], ux, uy)
        f0 = _box_face_order(o) if o["type"] == "box" else _faces(o)
        f1 = _box_face_order(go) if go["type"] == "box" else _faces(go)
        best = None
        for k, ((ax, ay, bx, by, fx, fy), (gx, gy, gbx, gby, _fx, _fy)) in enumerate(zip(f0, f1)):
            d = fx * nx + fy * ny
            if d <= 1e-6:
                continue
            t0 = ((ax - x) * fx + (ay - y) * fy) / d
            ln = math.hypot(bx - ax, by - ay) or 1.0
            along = ((x + nx * t0 - ax) * (bx - ax) + (y + ny * t0 - ay) * (by - ay)) / ln
            if t0 < -0.05 or along < -0.05 or along > ln + 0.05:
                continue
            # (G4) ...and where it meets the GROWN facet (an oblique ray runs
            # on past the corner), the window's half width inside its ends
            t1 = ((gx - x) * fx + (gy - y) * fy) / d
            ln1 = math.hypot(gbx - gx, gby - gy) or 1.0
            a1 = ((x + nx * t1 - gx) * (gbx - gx) + (y + ny * t1 - gy) * (gby - gy)) / ln1
            ins = min(float(w.get("w") or 0.0) / 2.0, ln1 / 2.0)
            if d < 0.995 and (a1 < ins - 0.05 or a1 > ln1 - ins + 0.05):
                continue
            if best is None or t0 < best[0]:
                best = (t0, ((gx - x) * fx + (gy - y) * fy) / d, k, fx, fy, d)
        need = RAY_MIN_DOT if o["type"] == "box" else min(RAY_MIN_DOT, math.cos(math.pi / o["n"]) - 0.02)
        if best is not None and best[5] >= need and best[1] <= WINDOW_REACH:
            t0, t1, k, fx, fy, d = best
            return (t0, t1, k) + ((None, None) if d >= 0.995 else (fx, fy)) + (None, None, nx, ny)
        # ...else the facet it squarely faces nearest, straight out from it (a
        # square stair cell in an octagon looking out of the facet it turns
        # to): its foot on that facet is the outside's point (`ox`, `oy`)
        alt = None
        for k, ((ax, ay, bx, by, fx, fy), (gx, gy, _bx, _by, _fx, _fy)) in enumerate(zip(f0, f1)):
            if fx * nx + fy * ny < RAY_DRUM_ON:
                continue
            s0, s1 = (ax - x) * fx + (ay - y) * fy, (gx - x) * fx + (gy - y) * fy
            ln = math.hypot(bx - ax, by - ay) or 1.0
            along = ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / ln
            if s0 >= -0.05 and s1 <= WINDOW_REACH and -0.05 <= along <= ln + 0.05 and (alt is None or s1 < alt[1]):
                alt = (s0, s1, k, fx, fy, x + fx * s1, y + fy * s1, fx, fy)
        return alt

    solid_z = None

    def gap_clear(w, s1, dx=None, dy=None):
        """(Phase W, RW7) the stretch from the room edge out to the face
        (along the window's normal, or (dx, dy)) crosses no OTHER room of the
        storey (a window is never projected across a corridor onto another
        room's wall)."""
        nonlocal solid_z
        if solid_z is None:
            from db.castle_grammar.geometry import shape_of
            solid_z = {}
            for r in plan.get("rooms") or []:
                if _room_kind(r) in WALK_KINDS:     # (FW1: nor across a court)
                    continue
                try:
                    solid_z.setdefault(r.get("z", 0), []).append((r.get("key"), shape_of(r)))
                except Exception:
                    continue
        from shapely.geometry import Point
        if dx is None:
            nl = math.hypot(w["nx"], w["ny"]) or 1.0
            dx, dy = w["nx"] / nl, w["ny"] / nl
        steps = max(3, int(math.ceil(s1 / 0.25)))
        for t in ((i + 0.5) / steps for i in range(steps)):
            p = Point(w["x"] + dx * s1 * t, w["y"] + dy * s1 * t)
            if any(k != w["room"] and s.contains(p) for k, s in solid_z.get(w["z"], ())):
                return False
        return True

    homes = {}

    def home_of(key):
        """(G4) the solid block a room no block was given stands in (its
        representative point inside that outline), or None: its own block
        for the sign test (a room standing a little past its tower's facets
        is on them, not behind an abutting block)."""
        if key not in homes:
            homes[key] = None
            from db.castle_grammar.geometry import shape_of
            rm = next((r for r in plan.get("rooms") or [] if r.get("key") == key), None)
            try:
                p = shape_of(rm).representative_point()
                homes[key] = next((i for i in solid if _outline_holds(info["outlines"][i], p.x, p.y)), None)
            except Exception:
                pass
        return homes[key]

    for rec, w in zip(out, wins):
        host = info["room_block"].get(w["room"])
        rec["block"] = host
        rec["off"] = None
        rec["face"] = None
        # The block its room stands in first; then any block with a face on
        # the window's wall (a room may overhang the block holding it). No
        # face within WINDOW_ON_FACE: SNAPPED (Phase W, FW1/FW2) to the face
        # its forward ray leaves its own block by, within WINDOW_REACH, never
        # backwards, the gap crossing no other room — a square room in a
        # drum, a loft under a round tower's roof, a mural passage or a stair
        # in a thick wall looks out through that masonry (`snapped`; `fnx`,
        # `fny` the face's own normal where it is not the window's).
        order = ([host] if host in solid else []) + [i for i in solid if i != host]
        own = host if host in solid else home_of(w["room"])
        for bi in order:
            f = face_of(bi, w, bi == own)
            if f is not None and f[0] <= WINDOW_ON_FACE:
                rec["block"] = bi
                rec["off"] = round(f[1], 3)
                rec["face"] = f[2]
                if f[3] is not None:
                    rec["fnx"], rec["fny"] = round(f[3], 4), round(f[4], 4)
                break
        if rec["off"] is not None:
            continue
        # (G4) snapped only through its OWN block's masonry: a ray run on into
        # an abutting porch or tower would draw it on that block's far side
        f = ray_face(host, w) if host in solid else None
        if f is not None and (f[1] <= 0 or gap_clear(w, f[1], f[7], f[8])):
            rec.update(block=host, off=round(f[1], 3), face=f[2], snapped=True)
            if f[3] is not None:
                rec["fnx"], rec["fny"] = round(f[3], 4), round(f[4], 4)
            if f[5] is not None:
                rec["ox"], rec["oy"] = round(f[5], 3), round(f[6], 3)
            continue
        # (THE BAR, G3) why it has none: another room or a court stands
        # between its room edge and the face its forward ray leaves its own
        # block by ('buried': dropped from both views, never kept inside);
        # else its ray runs on through that block's masonry, unobstructed —
        # past WINDOW_REACH, or out of a drum at a turn the outside cannot
        # draw it at (a stair cell off a tower's centre) — 'deep': kept
        # inside; a room edge outside its block: no face looks its way
        # ('no_face')
        go = info["grown"][host] if host in solid else None
        if go is not None and _outline_holds(info["outlines"][host], w["x"], w["y"]):
            nl = math.hypot(w["nx"], w["ny"]) or 1.0
            ux, uy = w["nx"] / nl, w["ny"] / nl
            lo, hi = 0.0, WINDOW_REACH
            if _outline_holds(go, w["x"] + ux * hi, w["y"] + uy * hi):
                lo = hi
            else:
                for _ in range(16):         # (convex outlines: its exit by halves)
                    mid = (lo + hi) / 2
                    lo, hi = (mid, hi) if _outline_holds(go, w["x"] + ux * mid, w["y"] + uy * mid) else (lo, mid)
            rec["cull"] = "deep" if gap_clear(w, max(lo, 0.05), ux, uy) else "buried"
    return out


# ---- THE KEEP'S LIGHTS, AS THE SETTLEMENT TIER IS SERVED THEM -------------------
#
# The room-lighting epic, WP-OUT (plans/room-lighting-build.md section 9 and
# review amendment 10). The user: "currently the only light source outside are
# the lit windows and the moon? I think we need to add braziers and such
# outdoors, especially in the courtyards, towers, etc." — and of the windows:
# "if there are light sources in rooms that can be interacted with, then you
# wouldn't have to guess which lights to have glow from the outside."
#
# Both come from the PLAN, never from Kuzu: serve_keep runs on the cached plan
# with no conn, and a keep's rooms materialize only when somebody walks in.
# The outdoor lights are castle_plan.outdoor_light_spots — the very spots the
# furnisher emits as the courts', walks' and gate passages' AssetPoints
# (fittings_probe F7), so the fire seen from the bailey is the fire that
# stands in the court. A window's class is its room's, by light_state's
# schedule_class — the ONE authority; the client lights it by the same
# derived schedule (core/sun.ts scheduledLit) that the room's own fitting
# follows. A hand on a light inside (an override) is not seen from outside:
# documented and accepted (section 9).

# The flame each outdoor fitting burns with (render/flames.ts FlameKind).
_FLAME_KINDS = (
    (re.compile(r"brazier", re.I), "brazier"),
    (re.compile(r"cresset", re.I), "cresset"),
    (re.compile(r"torch", re.I), "torch"),
    (re.compile(r"lantern", re.I), "lantern"),
    (re.compile(r"lamp", re.I), "lamp"),
    (re.compile(r"candle|candelabr|rushlight|taper|sconce", re.I), "candle"),
)


def flame_kind(name):
    """The flame an outdoor fitting is drawn with, by its AssetPoint name
    (anything unknown burns as a brazier: every outdoor light today is a
    Brazier, a Cresset or a Torch Bracket)."""
    for rx, kind in _FLAME_KINDS:
        if name and rx.search(name):
            return kind
    return "brazier"


def served_outdoor_lights(plan, info=None):
    """The Keep lot's `outdoor_lights`: castle_plan.outdoor_light_spots(plan,
    its wealth), in its order, each as

        {x, y, z, fy, kind, name, room, cls, idx, yaw}

    in the PLAN frame, the frame the served `massing` and `windows` are in
    (the client turns them by the lot's angle and carries them to its x, z,
    as it does a window): `z` the storey (z_level), `fy` that storey's floor
    over grade (storey_heights, as a window's; None without a shell), `kind`
    the flame it burns with (flame_kind), `name` the fitting's, `room` its
    plan key, `cls` light_state.schedule_class of the room's role (courts
    common; walks and gate passages watch), `yaw` its facing (the client's
    convention, emit_interior's `blob.yaw` on a lot turned 0) or None for a
    free-standing fire.

    `idx` is the light's rank among its room's lights IN SPOT ORDER. The
    runtime ranks a room's fittings by asset id, and those ids are minted
    when the lot is emitted (new_id), after the plan: there is none to sort
    by here. The schedule only ever distinguishes idx 0 (hall, passage and
    nursery), and no outdoor room is of those classes — so nothing an idx
    here could say differs from the inside's."""
    from db.castle_plan import outdoor_light_spots, plan_wealth
    from db.light_state import schedule_class

    spots = outdoor_light_spots(plan, plan_wealth(plan))
    if not spots:
        return []
    if info is None:
        info = shell(plan)[1]
    level_y = info["level_y"] if info else None
    kind_of = {r.get("key"): r.get("kind") for r in plan.get("rooms") or []}
    rank = {}
    out = []
    for s in spots:
        key = s["room_key"]
        idx = rank.get(key, 0)
        rank[key] = idx + 1
        z = s["z_level"]
        out.append({
            "x": round(s["x"], 3), "y": round(s["y"], 3), "z": z,
            "fy": round(level_y(z), 3) if level_y else None,
            "kind": flame_kind(s["name"]), "name": s["name"], "room": key,
            "cls": schedule_class(kind_of.get(key)), "idx": idx,
            "yaw": None if s["yaw"] is None else round(s["yaw"], 4),
        })
    return out


def served_courts(plan):
    """(PLAN_WILD W6; the user 11-17: "in the interior castle view ... courtyard have a cobblestone look, and
    there are sometimes some furniture too") The Keep lot's `courts`: each grade-level court room of the plan
    (curtain.COURT_KINDS: courtyard, inner_court, kitchen_court, pleasance), as the interior draws it -

        {room, kind, ring: [[x, y], ...], furniture: [{name, x, y, yaw}]}

    in the PLAN frame (as `massing`, `windows`, `outdoor_lights`): `ring` its outline (castle_plan._room_outline,
    the floor the interior lays its open-air stone in), `furniture` the pieces emit_interior stands in it (the
    very furnishing, _furnish_rooms with `only` these rooms and no light fittings - the lights are
    `outdoor_lights`), `yaw` atan2 of the piece's facing (emit_interior's blob.yaw on a lot turned 0) or None.
    Pure in the plan (no court draws on the rng: outdoor_light_spots says so too)."""
    from db.castle_grammar.curtain import COURT_KINDS
    from db.castle_plan import _MidDraws, _door_points_by_room, _furnish_rooms, _room_outline
    from db.room_catalog import LIGHT_FITTINGS

    rooms = [r for r in plan.get("rooms") or () if r.get("kind") in COURT_KINDS and int(r.get("z", 0) or 0) == 0]
    if not rooms:
        return []
    have = {}

    def rec(name, x, y, z, room_key, facing=None):
        if name in LIGHT_FITTINGS:
            return None
        have.setdefault(room_key, []).append({
            "name": name, "x": round(float(x), 3), "y": round(float(y), 3),
            "yaw": None if facing is None else round(math.atan2(float(facing[0]), float(facing[1])), 4)})
        return None

    _furnish_rooms(plan, lambda k: k, _door_points_by_room(plan), rec, _MidDraws(),
                   only={r["key"] for r in rooms}, lights=False)
    return [{"room": r["key"], "kind": r["kind"],
             "ring": [[round(x, 3), round(y, 3)] for x, y in _room_outline(r)],
             "furniture": have.get(r["key"], [])} for r in rooms]


def light_windows(plan, recs):
    """WINDOWS FOLLOW THE ROOMS: each served ROOM window (`recs`, the Keep
    lot's `windows`, plan_windows_payload's dicts) gains `light_cls` — its
    room's schedule class (light_state.schedule_class of the room's role;
    'none' for a store, a cellar, a wardrobe: never lit) — and `light_idx`
    0 (the room's first fitting, the one the schedule keeps burning longest).
    A sacred room of a christian or abrahamic castle, where the furnisher
    stands a Sanctuary Lamp (castle_plan._furnish_lights), also names it
    (`light_name`): the lamp that burns day and night (scheduled_lit's
    sacred rule), so the chapel's window glows the whole night through.
    In place; the facade fill is never passed here (no room behind it)."""
    from db.castle_plan import _faith_group
    from db.light_state import schedule_class

    kind_of = {r.get("key"): r.get("kind") for r in plan.get("rooms") or []}
    lamp = _faith_group(plan.get("faith")) in ("christian", "abrahamic")
    for rec in recs:
        cls = schedule_class(kind_of.get(rec.get("room")))
        rec["light_cls"] = cls
        rec["light_idx"] = 0
        if cls == "sacred" and lamp:
            rec["light_name"] = "Sanctuary Lamp"
    return recs


# ---- THE FACADE FILL -------------------------------------------------------------
#
# The massing views draw the plan's windows on the grown faces; where no room
# stands behind a stretch of a face to decide, the face was blank (the facade
# audit, 2026-09-25: 45% of the blank metres were bands ABOVE the rooms' deck,
# 12% VOID stretches where a block runs deeper or longer than that storey's
# rooms, 4% SHAPE — a room whose wall is not along the face). facade_windows
# lights those, in the rooms' own rhythm.
# A room behind a face is probed up to FILL_REACH in: a window stands on a
# face when its room edge is within WINDOW_ON_FACE of the face's ungrown line,
# and the face grows at most OUTER_FACE, so a room that DID decide a face's
# windows stands at most 1.1 m behind it (the facade audit measured 95% within
# 0.72 m on a box)...
FILL_REACH = 1.2
FILL_REACH_DRUM = 2.0     # ...and on a drum drawn round its rooms' polygon (up to 1.92)
FILL_DEPTHS = (0.1, 0.3, 0.5, 0.7, 0.9, 1.1)
FILL_DEPTHS_DRUM = (0.1, 0.3, 0.5, 0.7, 0.9, 1.1, 1.3, 1.5, 1.7, 1.9)
# Two columns of one face stand no closer than this share of their pitch.
FILL_COLUMN_SHARE = 0.75
FILL_LINE_REACH = 1.2     # a plan facade line this far inside a face gives it its columns
# MIRROR game/src/render/settlementBuildings.ts (keepBlock / servedWindows)
FILL_LADDER = 3.4         # upperLines: storeys every storeyH from the deck...
FILL_LADDER_TOP = 1.5     # ...while under bodyH less this (the string courses)
FILL_BURY_OUT = 0.3       # servedWindows: the point this far out inside a taller block
FILL_DOOR_CLEAR = 2.2     # servedWindows: within this of the keep door...
FILL_DOOR_CLEAR_Y = 3.8   # ...with its sill under this over grade
FILL_GATE_ARCH_W = 3.4    # keepBlock's gate arch: min(3.4, faceLen * 0.62) wide,
FILL_GATE_ARCH_SHARE = 0.62   # min(bodyH * 0.62, aw / 0.72) tall
FILL_GATE_ARCH_RATIO = 0.72
FILL_ARCH_MARGIN = 0.3    # servedWindows' margin round a gate arch


def _body_top(b):
    """A served block's body top over grade, as the settlement tier draws it
    (keepBlock bodyH: a tower's is h + TOWER_LIFT)."""
    return float(b.get("h", 0.0)) + (TOWER_LIFT if b.get("kind") == "tower" else 0.0)


def facade_windows(plan, dims=None, sh=None, served=None, wp=None, door=None):
    """THE FACADE FILL — the Keep lot's `facade_windows`: lights on the
    served blocks' GROWN faces where no room behind the face decided, in the
    shape of a served window (served_windows) plus `ux`, `uy` (along the
    face), `fill: true` and `fill_why` ('above' the rooms' deck, 'void' — no
    room within FILL_REACH behind it at that storey, 'shape' — the room
    behind has no wall along the face, 'no_face' — the room's own window
    there has no face the massing view can show, 'no_rooms' — a block with
    no rooms). `off` is 0: each stands ON its grown face, (x, y) on it.

    BANDS: each solid block's served `floors` (storey z = grade + i), then
    storeys every FILL_LADDER from its `deck` while under the body top less
    FILL_LADDER_TOP (the string courses the settlement tier lays there); a
    block with no rooms from grade the same way. A light's head keeps
    castle_windows.TOP_CLEAR under the body top and NORMAL_HEAD_MAX over its
    band's floor; a band where no light of MIN_OPENING fits has none.

    COLUMNS (a box's faces): the bay centres of the plan's facade lines
    (castle_windows.facade_lines) standing within FILL_LINE_REACH inside the
    face, projected onto it, the grid carried on at each run's pitch across
    the rest of the face; a face no line stands behind takes an even grid,
    round(L / BAY_PITCH) bays (pitch at least MIN_PITCH), centred. A column
    keeps its stone clear of the face's corners. A ROUND block (a served
    polygon or a drum) is lit as a tower room is: one light per facet at
    most, as many as its visible arc holds at one per TOWER_PITCH (TOWER_MIN
    to TOWER_MAX, the plan windows already on that band counted), spread
    evenly.

    NEVER where a room behind decided: a room whose wall runs along the face
    there chose its bays (a door, a corner, a gate arch, a roofed neighbour,
    its mode 'none', a gate passage, the furniture — or a window), a tower
    room was capped (castle_windows R4). Nor within half a pitch of a plan
    window drawn on the face (or where their dressed stone would meet), in
    the keep door's clear (servedWindows' FILL_DOOR_CLEAR below
    FILL_DOOR_CLEAR_Y), a gate block's arch, a door's or a portal arch's
    keep-clear (castle_windows' own), or where the point FILL_BURY_OUT out
    (at the light's middle or either stone edge) stands in another block —
    a curtain run included — whose body top is over its sill. The client
    adds the 3-D test (a lower block's roof rising over its wall head).

    KINDS: 'slit' on a tower or a gate and wherever the defence rules say
    slit (a walled plan's field side — curtain realism's own field test; an
    unwalled plan's outer wall at grade), else 'single'; glazing class
    'low' ('none' a slit), resolved by the serve layer as the plan windows'
    are. Pure and deterministic (plan-frame, no conn)."""
    import numpy as np
    import shapely
    from shapely.geometry import Point

    from db import castle_windows as cw
    from db.castle_grammar import doors as _doors
    from db.castle_grammar.geometry import shape_of

    if wp is None:
        wp = cw.window_pass(plan, dims)
    if sh is None:
        sh = shell(plan, dims)
    massing, info = sh
    P = wp.get("pass")
    if info is None or P is None:
        return []
    if served is None:
        served = served_windows(plan, dims, sh, wp["windows"])
    level_y, grade = info["level_y"], info["grade"]
    rooms = plan.get("rooms") or []

    # THE ROOMS by storey (roofed: open air is never a room behind a face),
    # each with its outward walls.
    rooms_z = {}
    for ri, r in enumerate(rooms):
        if (r.get("kind") or "") in cw.OPEN_ROLES or _room_kind(r) in OPEN_KINDS:
            continue
        try:
            s = shape_of(r)
        except Exception:
            continue
        coords = list(s.exterior.coords)
        ccw = s.exterior.is_ccw
        walls = []
        for (ax, ay), (bx, by) in zip(coords, coords[1:]):
            ln = math.hypot(bx - ax, by - ay)
            if ln < 1e-6:
                continue
            nx, ny = (by - ay) / ln, -(bx - ax) / ln
            if not ccw:
                nx, ny = -nx, -ny
            walls.append((ax, ay, (bx - ax) / ln, (by - ay) / ln, nx, ny, ln))
        shapely.prepare(s)
        rooms_z.setdefault(r.get("z", 0), []).append((ri, s, s.bounds, walls))

    # THE PLAN WINDOWS: drawn ones (on their grown face) and faceless ones.
    from db.window_list import face_xy as _face_xy
    drawn, faceless = [], []
    for w in served:
        nl = math.hypot(w["nx"], w["ny"]) or 1.0
        nx, ny = w["nx"] / nl, w["ny"] / nl
        fy = w.get("fy") or 0.0
        half, stop = cw.window_stone(w["kind"], w["w"], w["sill"], w["head"], w.get("lights"))
        if w.get("off") is None:
            faceless.append((w.get("room"), w["z"], w["x"], w["y"], nx, ny))
            continue
        if w.get("fnx") is not None:
            nx, ny = w["fnx"], w["fny"]
        drawn.append(_face_xy(w) + (nx, ny,
                      fy + w["sill"] - cw.CW_SILL_H, fy + stop, half, w.get("block"), w["z"]))
    room_key = {ri: r.get("key") for ri, r in enumerate(rooms)}

    # THE KEEP DOOR (world_api walks the entrance out through this shell;
    # FW8: a town castle's chosen alternate door when serve_keep is given it).
    ent = {} if door is not None else plan.get("entrance") or {}
    if "x" in ent and "y" in ent:
        try:
            from db.castle_grounds import keep_exterior_door
            door = keep_exterior_door((float(ent["x"]), float(ent["y"])), massing)
        except Exception:
            door = None
        if door is None:
            door = (float(ent["x"]), float(ent["y"]))

    # What covers a face: every other solid block's grown outline, and the
    # curtain's boxes, each with its body top.
    covers = []
    for j, (b, g) in enumerate(zip(massing, info["grow"])):
        if g is not None:
            covers.append((j, info["grown"][j], _body_top(b)))
        else:
            try:
                covers.append((j, {"type": "box", "cx": (float(b["x1"]) + float(b["x2"])) / 2.0,
                                   "cy": (float(b["y1"]) + float(b["y2"])) / 2.0, "yaw": 0.0,
                                   "hl": (float(b["x2"]) - float(b["x1"])) / 2.0,
                                   "hd": (float(b["y2"]) - float(b["y1"])) / 2.0}, _body_top(b)))
            except (KeyError, TypeError, ValueError):
                continue
    courts = list(P.courts) + list(P.yards_z.get(grade, ()))
    if P.legacy_court is not None:
        courts.append(P.legacy_court)

    def buried(bi, x, y, nx, ny, floor_sill, ux, uy, half):
        for dx in (0.0, -half, half):
            qx, qy = x + ux * dx + nx * FILL_BURY_OUT, y + uy * dx + ny * FILL_BURY_OUT
            for j, o, top in covers:
                if j != bi and top > floor_sill and _outline_holds(o, qx, qy):
                    return True
        return False

    def near_plan(x, y, nx, ny, y0, y1, half, pitch):
        for px, py, pnx, pny, py0, py1, phalf, _pb, _pz in drawn:
            if pnx * nx + pny * ny < 0.5 or py1 <= y0 or py0 >= y1:
                continue
            reach = max(FILL_COLUMN_SHARE * pitch, half + phalf + cw.STONE_GAP)
            if abs(px - x) < reach and abs(py - y) < reach and math.hypot(px - x, py - y) < reach:
                return True
        return False

    def door_blocked(x, y, z, fy, sill, half, plan_band):
        if door is not None and math.hypot(x - door[0], y - door[1]) < FILL_DOOR_CLEAR + half \
                and fy + sill < FILL_DOOR_CLEAR_Y:
            return True
        # a door of this storey (its keep-clear, as the rooms keep it: only on
        # a band that IS a plan storey) and a portal's arch rising from a
        # storey below
        for dx, dy, kind in (P.doors_by_z.get(z, ()) if plan_band else ()):
            if math.hypot(x - dx, y - dy) < _doors.clear_r(kind) + half:
                return True
        for pz, dx, dy, kind in P.portals:
            py0 = level_y(pz)
            if fy < py0 - 1e-6 or fy + sill - py0 >= cw.PORTAL_TOP:
                continue
            reach = max(_doors.clear_r(kind), cw.GATE_ARCH_HALF + cw.GATE_CLEAR) + half + FILL_REACH
            if math.hypot(x - dx, y - dy) < reach:
                return True
        return False

    def kind_at(b, x, y, nx, ny, fy):
        """(kind, cls): a tower's or a gate's light is a slit; else the
        defence rules (castle_windows.context: the field side of a walled
        plan, an unwalled plan's outer wall at grade) — else a single."""
        p = Point(x + nx * cw.FIELD_PROBE, y + ny * cw.FIELD_PROBE)
        cls = "court" if any(c.contains(p) for c in courts) else "outer"
        if b.get("kind") in ("tower", "gate"):
            return "slit", cls
        if P.region is not None:
            return ("slit" if P.field(x, y, nx, ny) else "single"), cls
        if fy <= 1e-6 and cls == "outer":
            return "slit", cls
        return "single", cls

    def size(kind, fy, top):
        w, sill, head = cw.SIZE[kind]
        if fy <= 1e-6:
            sill = max(sill, cw.GRADE_SILL)
        head = min(head, cw.NORMAL_HEAD_MAX, top - fy - cw.TOP_CLEAR)
        if head - sill < cw.MIN_OPENING:
            return None
        return w, round(sill, 3), round(head, 3)

    def owners(z, xs, ys, nx, ny, depths):
        """Per point, the room nearest behind it at storey z (probing
        `depths` in), or None: VOID."""
        m = len(xs)
        out = [None] * m
        cand = rooms_z.get(z)
        if not cand or m == 0:
            return out
        d = np.asarray(depths)
        X = (np.asarray(xs)[:, None] - nx * d[None, :]).ravel()
        Y = (np.asarray(ys)[:, None] - ny * d[None, :]).ravel()
        x0, x1, y0, y1 = X.min(), X.max(), Y.min(), Y.max()
        best = np.full(m, len(depths))
        for ri, s, (bx0, by0, bx1, by1), _walls in cand:
            if bx1 < x0 or bx0 > x1 or by1 < y0 or by0 > y1:
                continue
            hit = shapely.contains_xy(s, X, Y).reshape(m, len(depths))
            first = np.where(hit.any(axis=1), hit.argmax(axis=1), len(depths))
            for j in np.nonzero(first < best)[0]:
                best[j] = first[j]
                out[j] = ri
        return out

    walls_of = {ri: walls for zz in rooms_z.values() for ri, _s, _b, walls in zz}

    def why_not(ri, z, x, y, nx, ny, reach, pitch):
        """None where the room behind decided, else why the fill may light:
        'shape' (no wall of it along the face there) or 'no_face' (its
        window there has no face)."""
        if ri in P.towers or cw.room_rule(rooms[ri]) is None:
            return None
        for ax, ay, tx, ty, enx, eny, ln in walls_of.get(ri, ()):
            if enx * nx + eny * ny < 0.995:
                continue
            out_of = (x - ax) * enx + (y - ay) * eny
            along = (x - ax) * tx + (y - ay) * ty
            if -0.1 <= out_of <= reach + 0.3 and -0.1 <= along <= ln + 0.1:
                key = room_key.get(ri)
                for fk, fz, fx, fyy, fnx, fny in faceless:
                    if fk == key and fz == z and fnx * nx + fny * ny > 0.9 \
                            and abs((fx - x) * -ny + (fyy - y) * nx) < pitch / 2.0:
                        return "no_face"
                return None
        return "shape"

    def bands_of(b):
        top = _body_top(b)
        out = []
        floors = b.get("floors")
        if floors:
            for i, fy in enumerate(floors):
                out.append(("plan", grade + i, float(fy)))
            y = float(b["deck"]) if b.get("deck") is not None else top
            k = 0
            while y < top - FILL_LADDER_TOP:
                out.append(("above", grade + len(floors) + k, y))
                y += FILL_LADDER
                k += 1
        else:
            y, k = 0.0, 0
            while y < top - FILL_LADDER_TOP:
                out.append(("no_rooms", grade + k, y))
                y += FILL_LADDER
                k += 1
        return out

    lines = wp.get("lines") or []
    fills = []
    for bi, (b, g) in enumerate(zip(massing, info["grow"])):
        if g is None:
            continue
        go = info["grown"][bi]
        top = _body_top(b)
        bands = bands_of(b)
        if not bands:
            continue
        if go["type"] in ("ngon", "cyl"):
            fills += _fill_round(bi, b, go, top, bands, owners, why_not, buried, near_plan, door_blocked,
                                 kind_at, size, drawn)
            continue
        for k, (ax, ay, bx, by, nx, ny) in enumerate(_box_face_order(go)):
            L = math.hypot(bx - ax, by - ay)
            if L < 1.0:
                continue
            tx, ty = (bx - ax) / L, (by - ay) / L
            cols_of = {}
            for band, z, fy in bands:
                # a storey's own grid (the runs holding its walls); above the
                # deck and on a roomless block, the top storey's
                zsel = z if band == "plan" else None
                if zsel not in cols_of:
                    cols_of[zsel] = _fill_columns(ax, ay, tx, ty, nx, ny, L, lines, zsel)
                cols = cols_of[zsel]
                if not cols:
                    continue
                xs = [ax + tx * u for u, _p in cols]
                ys = [ay + ty * u for u, _p in cols]
                own = owners(z, xs, ys, nx, ny, FILL_DEPTHS) if band == "plan" else [None] * len(cols)
                for (u, pitch), x, y, ri in zip(cols, xs, ys, own):
                    if band == "plan":
                        why = "void" if ri is None else why_not(ri, z, x, y, nx, ny, FILL_REACH, pitch)
                        if why is None:
                            continue
                    else:
                        why = band
                    kind, cls = kind_at(b, x, y, nx, ny, fy)
                    sz = size(kind, fy, top)
                    if sz is None:
                        continue
                    w, sill, head = sz
                    half, stop = cw.window_stone(kind, w, sill, head)
                    cc = max(cw.CORNER_CLEAR, w / 2 + cw.JAMB_MIN, half)
                    if u < cc - 1e-6 or u > L - cc + 1e-6:
                        continue
                    if b.get("kind") == "gate":
                        aw = min(FILL_GATE_ARCH_W, L * FILL_GATE_ARCH_SHARE)
                        ah = min(top * FILL_GATE_ARCH_SHARE, aw / FILL_GATE_ARCH_RATIO)
                        if abs(u - L / 2.0) < aw / 2.0 + half + FILL_ARCH_MARGIN and fy + sill < ah + FILL_ARCH_MARGIN:
                            continue
                    if door_blocked(x, y, z, fy, sill, half, band == "plan"):
                        continue
                    if near_plan(x, y, nx, ny, fy + sill - cw.CW_SILL_H, fy + stop, half, pitch):
                        continue
                    if buried(bi, x, y, nx, ny, fy + sill, tx, ty, half):
                        continue
                    fills.append(_fill_rec(bi, k, z, x, y, nx, ny, tx, ty, kind, cls, w, sill, head, fy, why))
    return fills


def _fill_rec(bi, face, z, x, y, nx, ny, ux, uy, kind, cls, w, sill, head, fy, why):
    """One fill light in the shape of a served window (see facade_windows)."""
    from db.castle_windows import resolve_glazing
    gc = "none" if kind == "slit" else "low"
    return {"room": None, "z": z, "x": round(x, 3), "y": round(y, 3),
            "nx": round(nx, 4), "ny": round(ny, 4), "ux": round(ux, 4), "uy": round(uy, 4),
            "w": round(w, 3), "cls": cls, "kind": kind, "lights": 1, "sill": sill, "head": head,
            "transom": False, "glazing_class": gc, "glazing": resolve_glazing(gc),
            "group": None, "group_i": 0, "group_n": 1,
            "fy": round(fy, 3), "block": bi, "face": face, "off": 0.0, "fill": True, "fill_why": why}


def _fill_columns(ax, ay, tx, ty, nx, ny, L, lines, z=None):
    """A box face's columns [(u along the face from its first corner,
    pitch)] for storey `z` (None: the top storey's): the bays of the plan
    facade lines standing within FILL_LINE_REACH inside the face whose runs
    hold a wall of that storey (else of any storey), projected onto the
    face, each run's grid carried on at its pitch across the rest of the
    face; no two columns nearer than FILL_COLUMN_SHARE of their pitch (the
    first kept, in order along the face). A face no line stands behind
    takes an even grid (see facade_windows)."""
    from db import castle_windows as cw
    f = nx * ax + ny * ay
    matched = []
    for ln in lines:
        if ln["nx"] * nx + ln["ny"] * ny < 0.995:
            continue
        if not (-0.1 <= f - ln["d"] <= FILL_LINE_REACH):
            continue
        lt = (-ln["ny"], ln["nx"])
        for rn in ln["runs"]:
            us = []
            for _bid, s_ in rn["bays"]:
                px, py = ln["d"] * ln["nx"] + s_ * lt[0], ln["d"] * ln["ny"] + s_ * lt[1]
                us.append((px - ax) * tx + (py - ay) * ty)
            # (a run of this line standing beside the face, not behind it,
            # gives it no columns)
            if us and max(us) >= -rn["pitch"] and min(us) <= L + rn["pitch"]:
                matched.append((rn, us))
    if not matched:
        n = max(1, int(round(L / cw.BAY_PITCH)))
        while n > 1 and L / n < cw.MIN_PITCH:
            n -= 1
        return [((i + 0.5) * L / n, L / n) for i in range(n)]
    want = z if z is not None else max(max(rn["zs"]) for rn, _us in matched if rn["zs"])
    sel = [(rn, us) for rn, us in matched if want in rn["zs"]] or matched

    def fits(u, p, cols):
        return all(abs(u - c) >= FILL_COLUMN_SHARE * min(p, cp) for c, cp in cols)
    cols = []
    for u, p in sorted((u, rn["pitch"]) for rn, us in sel for u in us if -0.01 <= u <= L + 0.01):
        if fits(u, p, cols):
            cols.append((u, p))
    for rn, us in sel:
        # the run's grid carried on at its pitch over the whole face
        p = rn["pitch"]
        u0 = min(us)
        for k in range(int(math.ceil((-0.01 - u0) / p)), int(math.floor((L + 0.01 - u0) / p)) + 1):
            u = u0 + k * p
            if fits(u, p, cols):
                cols.append((u, p))
    cols.sort()
    return cols


def _fill_round(bi, b, go, top, bands, owners, why_not, buried, near_plan, door_blocked, kind_at, size, drawn):
    """The fill on a ROUND block (a served polygon, or a drum as a 24-gon):
    per band, the facets whose middle may take a light (as a box face's
    column may), then as many as the visible arc holds at one per
    TOWER_PITCH — TOWER_MIN to TOWER_MAX, less the plan windows drawn on the
    block at that storey — spread evenly round them from the widest gap."""
    from db import castle_windows as cw
    cyl = go["type"] == "cyl"
    facets = _faces(go)
    cx, cy = go["cx"], go["cy"]
    R = go["r"] if cyl else None
    pts = []
    for fa in facets:
        ax, ay, bx, by, nx, ny = fa
        ln = math.hypot(bx - ax, by - ay)
        mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
        if cyl:
            a = math.atan2(my - cy, mx - cx)
            nx, ny = math.cos(a), math.sin(a)
            mx, my = cx + nx * R, cy + ny * R
        pts.append((mx, my, nx, ny, (bx - ax) / ln, (by - ay) / ln, ln))
    depths = FILL_DEPTHS_DRUM if cyl else FILL_DEPTHS
    reach = FILL_REACH_DRUM if cyl else FILL_REACH
    out = []
    for band, z, fy in bands:
        cands, arc = [], 0.0
        for j, (x, y, nx, ny, ux, uy, ln) in enumerate(pts):
            kind, cls = kind_at(b, x, y, nx, ny, fy)
            sz = size(kind, fy, top)
            if sz is None:
                continue
            w, sill, head = sz
            half, stop = cw.window_stone(kind, w, sill, head)
            if buried(bi, x, y, nx, ny, fy + sill, ux, uy, 0.0):
                continue
            arc += ln
            if ln < w + 2 * cw.TOWER_JAMB:
                continue
            if band == "plan":
                ri = owners(z, [x], [y], nx, ny, depths)[0]
                why = "void" if ri is None else why_not(ri, z, x, y, nx, ny, reach, cw.TOWER_PITCH)
                if why is None:
                    continue
            else:
                why = band
            if door_blocked(x, y, z, fy, sill, half, band == "plan"):
                continue
            if near_plan(x, y, nx, ny, fy + sill - cw.CW_SILL_H, fy + stop, half, cw.TOWER_PITCH):
                continue
            cands.append((math.atan2(y - cy, x - cx) % (2 * math.pi), j,
                          _fill_rec(bi, 0 if cyl else j, z, x, y, nx, ny, ux, uy, kind, cls, w, sill, head, fy, why)))
        if not cands:
            continue
        have = sum(1 for d in drawn if d[7] == bi and d[8] == z)
        cap = max(cw.TOWER_MIN, min(cw.TOWER_MAX, int(round(arc / cw.TOWER_PITCH)))) - have
        m = len(cands)
        n = min(cap, m)
        if n <= 0:
            continue
        cands.sort(key=lambda t: (t[0], t[1]))
        if m > 1:
            gaps = [((cands[(i + 1) % m][0] - cands[i][0]) % (2 * math.pi), i) for i in range(m)]
            start = (max(gaps, key=lambda g: (g[0], -g[1]))[1] + 1) % m
            cands = cands[start:] + cands[:start]
        out += [cands[i][2] for i in sorted({int((k + 0.5) * m / n) for k in range(n)})]
    return out


def same_footprints(a, b):
    """Two massing lists describe the same blocks (order and footprint)."""
    if len(a or []) != len(b or []):
        return False
    for p, q in zip(a, b):
        if p.get("kind") != q.get("kind"):
            return False
        for k in ("x1", "y1", "x2", "y2"):
            try:
                if abs(float(p[k]) - float(q[k])) > 1e-3:
                    return False
            except (KeyError, TypeError, ValueError):
                return False
    return True
