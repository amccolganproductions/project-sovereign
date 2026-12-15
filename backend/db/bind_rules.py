"""The bind table — what a change of body does to a lasting two-body hold.

THE USER-APPROVED TABLE (2026-09-27), as DATA. A change by EITHER partner
(player or NPC, any lane) while in a bind:

  both     the partner comes along automatically (no ask; the partner may let
           go afterwards)
  solo     only the mover changes and the hold continues
  ends     the hold breaks
  blocked  not offered while held (greyed out client-side, refused here)

MIRROR: game/src/core/bindRules.ts carries the same TABLE; db/sync_check.py
asserts the two stay equal. Change both or neither.

The change vocabulary (CHANGES):

  sit, lie, kneel, stand   the postures (a sit/lie/kneel names a furnishing
                           or, for kneel/stand, the floor)
  face_away, face_toward   the `face` act (turn away / face them)
  use_station              warm / gaze / work (a hearth, a window, a desk)
  walk                     walking off: approach someone else, withdraw to
                           the door, go somewhere
  strike                   a blow, struck or dealt
  leave                    leaving the room

Cells the approved table does not name are filled here and marked `# unlisted`
— every one is reported to the orchestrator:
  * face_toward is the undo of a turn away: solo everywhere (it clears a
    from_behind / spin variant), never ends a hold.
  * use_station ends every hold but arm-in-arm's (where it ends too — the
    hearth takes both hands).
  * dance + stand, arm + stand, lie_beside + lie: the body already holds
    that posture — solo (a no-op for the hold).
  * arm + face_away: BLOCKED (one cannot turn one's back on the arm one
    walks on) — the table's only "—".
  * hold_hands + walk / leave: SOLO as arm's (walk-together P1, 2026-10-11:
    the two WALKING HOLDS walk; every other hold stays stationary).
  * arm + walk / leave: SOLO — "walking is the hold itself": the follow note
    carries the partner along (the idle pump's follow lane), so the Always
    row's "leaving the room ends any hold" does not apply to arm.

THE NATURE OF THE HOLD (the user's design change, 2026-09-27; it supersedes
the old "Lie with / Be intimate" rows). Intimacy is a LAYER on a bind, never
a pose of its own: idle_engine._held_poses[cid]["nature"] is one of

  tender     an ordinary embrace, kiss, dance... (the default)
  intimate   an accepted be_intimate: fooling around
  coupling   an accepted lie_together: intercourse (the child deed)

While the nature is intimate OR coupling:
  * a POSTURE change (sit / lie / kneel / stand / face_away / face_toward)
    NEVER ends the hold: a `both` or `solo` cell stands as written, and an
    `ends` cell for one of those changes becomes `solo` (no variant);
  * use_station, walk, strike and leave still END it, and so does let_go.
A COUPLING's end takes a choice (let_go `finish`: withdraw | finish) — the
child roll rides a finish (db/bind_gate.end_coupling).

THE PAIR POSES (PAIR_POSES, data). A posture change measured against the
partner's stance:
  sit, partner LIES     intimate -> the mover sits ASTRIDE the partner (solo,
                        variant `astride`, no furnishing claimed); tender ->
                        the mover sits up on the bed beside them (solo)
  kneel, partner SEATED intimate -> `kneel_before_seated`: the kneeler kneels
                        at the seated partner's feet, facing them (solo)
  kneel, partner STANDS intimate -> `kneel_before_standing` (the tender form
                        is the table's embrace+kneel `waist`)
  sit, partner KNEELS   intimate -> `kneel_before_seated`, the PARTNER the
                        kneeler (the pair formed the other way round)
These belong to the intimate nature (fooling around): they never make a
coupling and never roll. A tender hold keeps the table's cells.

THE SHIFT (one act for positional variants). `shift` with a `do` valid in the
hold's CONTEXT (shift_context), refused otherwise. The positions are DATA —
the VARIANTS table below, {context: [(do, variant, by), ...]}, the first the
default — so adding a position is one line (and one in bindRules.ts). `by` is
who becomes `variant_by` (the body in the shape's role 0): "mover" or
"partner" (the mover steps BEHIND the partner and holds them: the partner is
the held one). The mover is recorded apart, as `moved_by`.
  lap       sideways | facing | away          -> lap_sideways / lap_facing /
                                                 lap_away
  lying     beside | behind | front | on | under
                                              -> lying / spoon (mover curls
                                                 behind) / spoon (mover in
                                                 front) / on_top / underneath
  standing  front | behind | away | beside    -> (none) / from_behind (the
                                                 mover holds) / from_behind
                                                 (the mover is held) / side
  kneeling  facing | forward | behind         -> kneeling / kneeling_forward
                                                 (mover on all fours) /
                                                 kneeling_forward (the partner
                                                 is, the mover kneels behind)
`facing` is still accepted for the standing `front`.
The `face` act maps onto the same variants within a context: on a lap it
turns between the lap variants (face_toward goes away -> sideways -> facing,
face_away goes facing -> sideways -> away); kneeling together, face_away is
`forward` and face_toward `facing`; a standing embrace's own row already
gives face_away -> from_behind (the shift `away`); lying, face_away turns
the lying embrace into the spoon (the mover in front) and face_toward the
spoon back into it; any other lying shape (and astride) keeps its shape.

NATURE GATING (the user, 2026-10-09). NATURE_MIN marks the shapes only an
intimate (or coupling) hold may take — kneel_before_standing,
kneel_before_seated, kneeling_forward, on_top, underneath, astride,
lap_facing; every other shape is open to any hold. allowed(variant, nature)
reads it; shift_dos offers only what is allowed, shift refuses the rest, and
a turn (`face`) never takes a hold into a shape above its nature.

`variant` names the SHAPE the hold takes after the change (B3 renders it);
`variant_by` is the body in the shape's role 0 (VARIANT_ROLES) and `moved_by`
the body whose change made it (the same, unless the row's `by` is "partner"):

  lap_sideways the partner sits ACROSS the sitter's lap (no station of her
               own), facing 90 degrees to the sitter
  lap_facing   on the lap, facing the sitter
  lap_away     on the lap, facing the same way as the sitter
  lying        both lie on the two places of one bed, side by side
  on_top       lying, variant_by on top of the other
  underneath   lying, variant_by beneath the other
  astride      variant_by sits astride the other, who lies
  kneeling     both kneel together, facing
  kneeling_forward  both kneel; variant_by bent forward, the partner close
               behind
  waist        the mover kneels holding the other's waist (tender)
  kneel_before_seated    variant_by kneels at the seated other's feet,
               facing them (intimate)
  kneel_before_standing  variant_by kneels before the standing other
               (intimate; the tender form is `waist`)
  from_behind  variant_by is held from behind by the other, who stands close
                behind them: the mover turned their back (variant_by = mover)
                or stepped behind and holds (variant_by = partner)
  side         standing side by side, an arm about the waist
  spoon        both lie; variant_by in front, the other curled close behind
  spin         the mover turned under the partner's arm (a dance)
  beside       side by side on the one furnishing (the adjacent place)
"""

CHANGES = ("sit", "lie", "kneel", "stand", "face_away", "face_toward",
           "use_station", "walk", "strike", "leave")
EFFECTS = ("both", "solo", "ends", "blocked")
# THE POSITIONS, AS DATA: context -> [(shift do, variant, by), ...]; the first
# is the context's default. `by` is who becomes `variant_by` (the body in the
# shape's role 0): "mover" | "partner". One line per position. MIRROR:
# bindRules.ts.
VARIANTS = {
    "lap": [("sideways", "lap_sideways", "mover"),
            ("facing", "lap_facing", "mover"),
            ("away", "lap_away", "mover")],
    "lying": [("beside", "lying", "mover"),
              ("behind", "spoon", "partner"),
              ("front", "spoon", "mover"),
              ("on", "on_top", "mover"),
              ("under", "underneath", "mover")],
    "standing": [("front", None, "mover"),
                 ("behind", "from_behind", "partner"),
                 ("away", "from_behind", "mover"),
                 ("beside", "side", "mover")],
    "kneeling": [("facing", "kneeling", "mover"),
                 ("forward", "kneeling_forward", "mover"),
                 ("behind", "kneeling_forward", "partner")],
}
# Old shift names still accepted: (context, do as spoken) -> the table's do.
SHIFT_ALIASES = {("standing", "facing"): "front"}
LAP_VARIANTS = tuple(v for _d, v, _b in VARIANTS["lap"])
LYING_VARIANTS = tuple(dict.fromkeys(v for _d, v, _b in VARIANTS["lying"]))
KNEELING_VARIANTS = tuple(dict.fromkeys(
    v for _d, v, _b in VARIANTS["kneeling"]))
# THE PAIR POSES, AS DATA: (the mover's change, the partner's stance NOW,
# intimate?) -> (variant, whose variant it is: "mover" | "partner"). A row
# with variant None is a plain solo (the hold keeps no shape). Checked before
# the TABLE; a change with no row here falls to the TABLE. One line per pose.
# MIRROR: bindRules.ts.
PAIR_POSES = {
    ("sit", "rest", True): ("astride", "mover"),
    ("sit", "rest", False): (None, "mover"),       # sitting up beside her
    ("kneel", "seat", True): ("kneel_before_seated", "mover"),
    ("kneel", "stand", True): ("kneel_before_standing", "mover"),
    ("sit", "kneel", True): ("kneel_before_seated", "partner"),
    # Kneeling up beside one who LIES keeps the hold as it is (no standing
    # waist hug over a body abed - Carbon diff review #5).
    ("kneel", "rest", True): (None, "mover"),
    ("kneel", "rest", False): (None, "mover"),
    # Sitting onto the very furnishing the partner already sits on (rev_bed
    # R12(3), bed-council B1.5) - bind_gate.plan names her stance from it:
    # "seat_full" when no place beside her is free (her single chair): the
    # mover sits on her LAP, she the host (it was refused as taken, or the
    # table's embrace pulled her off it onto his); "seat_shared" when one is
    # (a bench, a bed's edge): the mover sits down beside her, she stays.
    ("sit", "seat_full", False): ("lap_sideways", "partner"),
    ("sit", "seat_full", True): ("lap_sideways", "partner"),
    ("sit", "seat_shared", False): ("beside", "partner"),
    ("sit", "seat_shared", True): ("beside", "partner"),
}

# Every shape a hold can take (the context tables, the pair poses and the
# table's own).
ALL_VARIANTS = tuple(sorted(
    {v for rows in VARIANTS.values() for _d, v, _b in rows if v}
    | {v for v, _w in PAIR_POSES.values() if v}
    | {"waist", "from_behind", "spin", "beside"}))

# Who is who in each shape: variant -> (variant_by's role, the other's role).
# body_truth reports each body's role, so the prompt can say who kneels
# before whom, who sits on whose lap. MIRROR: bindRules.ts.
VARIANT_ROLES = {
    "lap_sideways": ("lap_host", "on_lap"),
    "lap_facing": ("lap_host", "on_lap"),
    "lap_away": ("lap_host", "on_lap"),
    "lying": ("beside", "beside"),
    "on_top": ("on_top", "beneath"),
    "underneath": ("beneath", "on_top"),
    "astride": ("astride", "beneath"),
    "kneeling": ("kneeling", "kneeling"),
    "kneeling_forward": ("kneeling_forward", "kneeling_behind"),
    "waist": ("kneeling_at_waist", "held_at_waist"),
    "kneel_before_seated": ("kneeling_before", "seated"),
    "kneel_before_standing": ("kneeling_before", "standing"),
    "from_behind": ("held_from_behind", "holding_from_behind"),
    "spin": ("spinning", "turning"),
    "beside": ("beside", "beside"),
    "side": ("at_side", "at_side"),
    "spoon": ("spooned_front", "spooned_behind"),
}

# NATURE GATING (the user, 2026-10-09): the least nature of hold a shape
# needs. A shape not named here is open to any hold (tender included); the
# named ones are for an intimate or coupling hold only. MIRROR: bindRules.ts.
NATURE_MIN = {
    "kneel_before_standing": "intimate",
    "kneel_before_seated": "intimate",
    "kneeling_forward": "intimate",
    "on_top": "intimate",
    "underneath": "intimate",
    "astride": "intimate",
    "lap_facing": "intimate",
}
_NATURE_RANK = {"tender": 0, "intimate": 1, "coupling": 2}


def allowed(variant, nature):
    """May a hold of this `nature` take this shape? A shape with no NATURE_MIN
    entry (and None, the face-to-face default) is open to any hold; intimate
    and coupling both satisfy "intimate". An unknown nature counts as the
    lowest, so a read that cannot tell fails closed."""
    need = NATURE_MIN.get(variant)
    if need is None:
        return True
    return (_NATURE_RANK.get(nature or "tender", 0)
            >= _NATURE_RANK.get(need, 99))


def variant_for(context, do):
    """The shape the `do` takes in `context`'s table, or None (the face-to-face
    default and an unknown do alike — use shift() to tell them apart)."""
    return {d: v for d, v, _b in VARIANTS.get(context, ())}.get(do)


def role_of(variant, variant_by, cid):
    """`cid`'s role in a hold of this shape (VARIANT_ROLES), or None."""
    roles = VARIANT_ROLES.get(variant)
    if not roles:
        return None
    return roles[0] if cid == variant_by else roles[1]
NATURES = ("tender", "intimate", "coupling")
# The let_go choice that ends a coupling.
FINISHES = ("withdraw", "finish")

# The changes intimacy never lets end a hold.
POSTURE_CHANGES = ("sit", "lie", "kneel", "stand", "face_away",
                   "face_toward")

# The binds this table governs. A hug is one turn and has no row; intimacy
# is a flag on one of these, never a bind of its own.
BIND_VERBS = ("embrace", "kiss", "dance", "hold_hands", "arm", "lie_beside")
# The binds that live ON a bed: a posture taken on ANOTHER furnishing is
# leaving the bed (the table's "leaving the bed -> ends"), i.e. `walk`.
BED_BINDS = ("lie_beside",)

# act verb -> change
ACT_CHANGE = {"sit": "sit", "lie": "lie", "kneel": "kneel", "stand": "stand",
              "warm": "use_station", "gaze": "use_station",
              "work": "use_station"}

_B = "both"
_S = "solo"
_E = "ends"
_X = "blocked"

# bind verb -> change -> (effect, variant)
TABLE = {
    "embrace": {
        "sit": (_B, "lap_sideways"),
        "lie": (_B, "lying"),
        "kneel": (_S, "waist"),
        "stand": (_B, None),
        "face_away": (_S, "from_behind"),
        "face_toward": (_S, None),          # unlisted
        "use_station": (_E, None),
        "walk": (_E, None),
        "strike": (_E, None),
        "leave": (_E, None),
    },
    "kiss": {
        # side by side if the furnishing has a free place beside, else lap
        "sit": (_B, "beside"),
        "lie": (_B, "lying"),
        "kneel": (_B, "kneeling"),
        "stand": (_B, None),
        "face_away": (_E, None),
        "face_toward": (_S, None),          # unlisted
        "use_station": (_E, None),          # unlisted
        "walk": (_E, None),
        "strike": (_E, None),
        "leave": (_E, None),
    },
    "dance": {
        "sit": (_E, None),
        "lie": (_E, None),
        "kneel": (_E, None),
        "stand": (_S, None),                # unlisted
        "face_away": (_S, "spin"),
        "face_toward": (_S, None),          # unlisted
        "use_station": (_E, None),          # unlisted
        "walk": (_E, None),
        "strike": (_E, None),
        "leave": (_E, None),
    },
    "hold_hands": {
        "sit": (_B, "beside"),
        "lie": (_B, "beside"),
        "kneel": (_S, None),
        "stand": (_S, None),
        "face_away": (_S, None),
        "face_toward": (_S, None),          # unlisted
        "use_station": (_E, None),          # unlisted
        # WALKING HOLD (plans/walk-together.md law 1, P1): hand in hand walks
        # with the pair like arm-in-arm - a walk/leave is `solo` (the hold
        # continues; idle_engine._advance_poses keeps it while both stand in
        # one room and ends it when they part). Changed from `ends` (the
        # user's 2026-09-27 table) deliberately; the stationary holds keep
        # theirs. A consent gate on WHERE (P2) sits above this table.
        "walk": (_S, None),
        "strike": (_E, None),
        "leave": (_S, None),
    },
    "arm": {
        "sit": (_E, None),
        "lie": (_E, None),
        "kneel": (_E, None),
        "stand": (_S, None),                # unlisted
        "face_away": (_X, None),            # unlisted — the one "—"
        "face_toward": (_S, None),          # unlisted
        "use_station": (_E, None),          # unlisted
        "walk": (_S, None),                 # walking is the hold itself
        "strike": (_E, None),
        "leave": (_S, None),                # unlisted — the follow carries her
    },
    "lie_beside": {
        "sit": (_S, None),                  # sit up
        "lie": (_S, None),                  # unlisted
        "kneel": (_E, None),
        "stand": (_E, None),
        "face_away": (_S, None),            # turn over
        "face_toward": (_S, None),          # unlisted
        "use_station": (_E, None),          # unlisted — leaves the bed
        "walk": (_E, None),
        "strike": (_E, None),
        "leave": (_E, None),
    },
}


# The lap's own turning: (current lap variant, do) -> next lap variant.
LAP_TURN = {
    ("lap_away", "toward"): "lap_sideways",
    ("lap_sideways", "toward"): "lap_facing",
    ("lap_facing", "toward"): "lap_facing",
    ("lap_facing", "away"): "lap_sideways",
    ("lap_sideways", "away"): "lap_away",
    ("lap_away", "away"): "lap_away",
}

def shift_context(bind_verb, variant, mover_posture=None,
                  partner_posture=None):
    """The positional context of a hold, for the `shift` act: a VARIANTS
    key, or None (no shift is valid). A standing embrace — no shape yet, or
    from_behind, or side — is "standing"; spoon, lying, on_top, underneath
    (and a bare lie beside) are "lying"."""
    if variant in LAP_VARIANTS:
        return "lap"
    if variant in LYING_VARIANTS or (bind_verb in BED_BINDS
                                     and variant is None):
        return "lying"
    # A kiss / embrace begun while BOTH lie at rest (bug inbox 20261120-224858,
    # 230135: a legacy hold with no variant) is a lying hold: "on", "under",
    # "front", "beside" are offered. MIRROR: game/src/core/bindRules.ts.
    if bind_verb in ("embrace", "kiss") and variant is None \
            and mover_posture == "rest" and partner_posture == "rest":
        return "lying"
    # Hand in hand abed (variant "beside" since bed-council B2.6, or none) is
    # a lying hold too: its spoon / on / under were never offered (the
    # bind_gate.shift comment assumed they were).
    if bind_verb == "hold_hands" and variant in (None, "beside") \
            and mover_posture == "rest" and partner_posture == "rest":
        return "lying"
    if variant in KNEELING_VARIANTS or (
            variant is None and mover_posture == "kneel"
            and partner_posture == "kneel"):
        return "kneeling"
    if bind_verb == "embrace" and variant in (None, "from_behind", "side") \
            and mover_posture in (None, "stand"):
        return "standing"
    return None


def shift_dos(bind_verb, variant, mover_posture=None, partner_posture=None,
              nature="tender"):
    """The valid `shift` dos for this hold now (empty = none): the context's
    positions, less any whose shape is above the hold's `nature`
    (NATURE_MIN). A nature not given counts as tender: fail closed."""
    ctx = shift_context(bind_verb, variant, mover_posture, partner_posture)
    return [d for d, v, _b in VARIANTS.get(ctx, ()) if allowed(v, nature)]


def shift(bind_verb, variant, do, mover_posture=None, partner_posture=None,
          nature="tender"):
    """-> {"ok": True, "context", "variant", "by": "mover"|"partner"} (`by`
    names who becomes variant_by, the body in role 0), or {"ok": False,
    "context"} when `do` is not valid for the hold's context — or
    {"ok": False, "context", "why": "nature"} when the position is valid but
    its shape is above the hold's `nature` (NATURE_MIN; fails closed)."""
    ctx = shift_context(bind_verb, variant, mover_posture, partner_posture)
    do = SHIFT_ALIASES.get((ctx, do), do)
    for d, v, by in VARIANTS.get(ctx, ()):
        if d == do:
            if not allowed(v, nature):
                return {"ok": False, "context": ctx, "why": "nature"}
            return {"ok": True, "context": ctx, "variant": v, "by": by}
    return {"ok": False, "context": ctx}


def is_intimate(nature):
    return nature in ("intimate", "coupling")


def rule(bind_verb, change, intimate=False, variant=None,
         partner_posture=None, nature=None):
    """-> {"effect": "both"|"solo"|"ends"|"blocked", "variant": str|None}.

    `intimate` (or `nature` intimate/coupling): a posture change's `ends`
    becomes `solo` (see the module docstring). `variant`: the hold's CURRENT
    shape — a turn on a lap moves between the lap variants, and a turn while
    lying keeps the lying shape; neither ends the hold. `partner_posture`:
    the partner's stance now (posture.py: seat / rest / kneel / stand) —
    a PAIR_POSES row answers first (astride, kneeling before...); its
    result carries `by` ("mover" | "partner"): whose variant it is.

    A verb the table does not govern (a hug, nothing held) or a change
    outside CHANGES answers `solo` with no variant: the mover changes and
    nothing else is touched."""
    if nature is not None:
        intimate = is_intimate(nature)
    # What nature the hold has, for the NATURE_MIN gate on a turn: a hold the
    # caller called intimate (no nature given) counts as intimate.
    _gate = nature if nature is not None else (
        "intimate" if intimate else "tender")
    if change in ("face_away", "face_toward"):
        if variant in LAP_VARIANTS:
            do = "away" if change == "face_away" else "toward"
            nxt = LAP_TURN[(variant, do)]
            # A turn never takes the hold above its nature (lap_facing is
            # for an intimate hold): the body stays as it was.
            return {"effect": _S,
                    "variant": nxt if allowed(nxt, _gate) else variant}
        if variant in KNEELING_VARIANTS:
            nxt = variant_for("kneeling",
                              "forward" if change == "face_away"
                              else "facing")
            return {"effect": _S,
                    "variant": nxt if allowed(nxt, _gate) else variant}
        # A turn while lying (bed-council B2.7): turning away out of each
        # other's arms is the spoon with the mover in FRONT (her back to
        # them, they curled behind: VARIANTS lying/front); turning back from
        # the spoon is the lying embrace again. Any other lying shape (on
        # top, beneath, astride) is kept: a turn there is a glance.
        if variant == "lying" and change == "face_away":
            return {"effect": _S, "variant": "spoon", "by": "mover"}
        if variant == "spoon" and change == "face_toward":
            return {"effect": _S, "variant": "lying", "by": "mover"}
        if variant in LYING_VARIANTS or variant == "astride":
            return {"effect": _S, "variant": variant}
    # Sitting onto HER OWN seat is a shape only for a close hold: her lap
    # (seat_full) for a kiss, an embrace or an intimate hold - never a hand
    # held with a child or a friend (Carbon diff review #0); beside her on
    # a bench (seat_shared) for those and hand in hand too.
    if partner_posture == "seat_full" and not (
            intimate or bind_verb in ("kiss", "embrace")):
        partner_posture = None
    elif partner_posture == "seat_shared" and not (
            intimate or bind_verb in ("kiss", "embrace", "hold_hands")):
        partner_posture = None
    if bind_verb in TABLE and partner_posture is not None:
        hit = PAIR_POSES.get((change, partner_posture, bool(intimate)))
        if hit is not None:
            return {"effect": _S, "variant": hit[0], "by": hit[1]}
    row = TABLE.get(bind_verb) or {}
    eff, var = row.get(change, (_S, None))
    if bind_verb == "hold_hands" and change in ("walk", "leave") and intimate:
        # Intimacy is a layer a WALK still ends (module docstring): the
        # walking hold's solo walk is for the tender hand-in-hand only.
        eff, var = _E, None
    if intimate and eff == _E and change in POSTURE_CHANGES:
        eff, var = _S, None
    return {"effect": eff, "variant": var}


def change_for(act, *, target_id=None, bed_id=None, bind_verb=None):
    """The change a posture act makes. For a BED bind, a sit/lie/kneel on any
    furnishing other than the shared bed is leaving the bed: `walk`."""
    ch = ACT_CHANGE.get(act)
    if ch is None:
        return None
    if bind_verb in BED_BINDS and ch in ("sit", "lie", "kneel") \
            and target_id is not None and bed_id is not None \
            and target_id != bed_id:
        return "walk"
    return ch


# ---------------------------------------------------------------------------
# The lines a bind change leaves in the transcript (the turn's `deeds` list
# and the shared record every soul's next prompt reads). {a} is the MOVER,
# {b} the partner.
# ---------------------------------------------------------------------------

# PROMPT TEXT — orchestrator owns wording.
_VARIANT_LINES = {
    "lap_sideways": "*{b} settles across {a}'s lap, still held.*",
    "lap_facing": "*{a} turns on the lap to face {b}.*",
    "lap_away": "*{a} turns on the lap, back to {b}.*",
    "on_top": "*{a} moves over {b}.*",
    "underneath": "*{a} draws {b} over them.*",
    "astride": "*{a} sits astride {b}.*",
    "kneeling_forward": "*{a} bends forward on their knees, {b} close "
                        "behind.*",
    "kneel_before_seated": "*{a} kneels at {b}'s feet.*",
    "kneel_before_standing": "*{a} kneels before {b}.*",
    "lying": "*{b} lies down beside {a}, still in each other's arms.*",
    "kneeling": "*{b} sinks to their knees with {a}.*",
    "waist": "*{a} kneels, arms about {b}'s waist.*",
    "from_behind": "*{a} turns away; {b} holds them from behind.*",
    "side": "*{a} comes to {b}'s side, an arm about their waist.*",
    # spoon, the mover IN FRONT (variant_by); the mover behind is below.
    "spoon": "*{a} settles back against {b}, who curls close behind.*",
    "spin": "*{a} spins beneath {b}'s arm.*",
    "beside": "*{b} sits down beside {a}.*",
    "beside_lie": "*{b} lies down beside {a}, hand in hand.*",
    # lying already: a turn back out of the spoon (bed-council B2.7)
    "lying_turn": "*{a} turns back into {b}'s arms.*",
}

# The same shapes when the MOVER is not variant_by (the row's `by` is
# "partner": the mover is the one behind / the holder).
_PARTNER_LINES = {
    "from_behind": "*{a} steps behind {b} and draws them close.*",
    "spoon": "*{a} curls close behind {b}.*",
    "kneeling_forward": "*{a} kneels close behind {b}.*",
}


def variant_line(variant, mover_name, partner_name, change=None,
                 by_mover=True):
    """# PROMPT TEXT — orchestrator owns wording.
    The line a `both` or a variant-bearing `solo` change leaves. `by_mover`:
    the mover is variant_by (the body in the shape's role 0); False when the
    mover is the OTHER body (stepped behind and holds, curled behind, knelt
    behind) — only the shapes with a directional form read it."""
    key = variant
    if variant == "beside" and change == "lie":
        key = "beside_lie"
    elif variant == "lying" and change == "face_toward":
        key = "lying_turn"
    tpl = None if by_mover else _PARTNER_LINES.get(key)
    tpl = tpl or _VARIANT_LINES.get(key)
    if not tpl:
        return None
    return tpl.format(a=mover_name or "Someone", b=partner_name or "someone")


# PROMPT TEXT — orchestrator owns wording.
_BOTH_PLAIN = {
    "stand": "*{b} rises with {a}.*",
    "sit": "*{b} sits with {a}.*",
    "lie": "*{b} lies down with {a}.*",
    "kneel": "*{b} kneels with {a}.*",
}


def both_line(change, mover_name, partner_name):
    """# PROMPT TEXT — orchestrator owns wording.
    A `both` change with no variant (the partner simply comes along)."""
    tpl = _BOTH_PLAIN.get(change) or "*{b} moves with {a}.*"
    return tpl.format(a=mover_name or "Someone", b=partner_name or "someone")


# PROMPT TEXT — orchestrator owns wording.
_FACE_LINES = {
    "away": "*{a} turns away from {b}.*",
    "away_none": "*{a} turns away.*",
    "toward": "*{a} turns to face {b}.*",
    "toward_none": "*{a} turns back.*",
}


def face_line(do, mover_name, partner_name=None):
    """# PROMPT TEXT — orchestrator owns wording.
    The turn itself (outside a bind, or a solo turn with no variant)."""
    key = do if partner_name else f"{do}_none"
    tpl = _FACE_LINES.get(key) or _FACE_LINES["away_none"]
    return tpl.format(a=mover_name or "Someone", b=partner_name or "someone")


# THE PLACEMENTS (the wheel's Pose tab, db/bind_gate.place): where one body
# stands or lies in relation to another's. FIXED NARRATION - nobody's spoken
# line. `lying` is the pair lying together (one bed, or the bare floor).
PLACE_DOS = ("front", "behind", "beside")
_PLACE_LINES = {
    (False, "front"): "*{a} steps in front of {b}.*",
    (False, "behind"): "*{a} steps behind {b}.*",
    (False, "beside"): "*{a} comes to stand at {b}'s side.*",
    (True, "front"): "*{a} settles close before {b}, back turned to {b}.*",
    (True, "behind"): "*{a} settles close behind {b}.*",
    (True, "beside"): "*{a} lies at {b}'s side.*",
}


def place_line(do, lying, nm, tnm):
    """The line a placement leaves (standing or lying), `nm` placing
    themselves `do` (front | behind | beside) `tnm`."""
    tpl = _PLACE_LINES.get((bool(lying), do)) or _PLACE_LINES[(False, "beside")]
    return tpl.format(a=nm or "Someone", b=tnm or "someone")


# The placement's refusals: player-facing narration (act_engine._refuse's
# shape - the caller wraps it in asterisks), never a soul's spoken line.
_PLACE_REFUSALS = {
    "held": "Not while you are held.",
    "not_here": "No one by that name stands within reach.",
    # The consent door into someone's bed is the Lie-beside offer; a
    # placement never bypasses it.
    "lying_apart": "They lie abed, and you do not lie with them.",
    "nothing": "Nothing comes of it.",
}


def place_refusal(key):
    """The refusal narration for a placement that cannot be made."""
    return _PLACE_REFUSALS.get(key) or _PLACE_REFUSALS["nothing"]


# PROMPT TEXT — orchestrator owns wording.
_NO_ROOM_LINE = "*There is no place for {b} beside {a}; they let go.*"


def no_room_line(mover_name, partner_name):
    """# PROMPT TEXT — orchestrator owns wording.
    A `both` lie that found no free place for the partner: the hold ends."""
    return _NO_ROOM_LINE.format(a=mover_name or "Someone",
                                b=partner_name or "someone")


# PROMPT TEXT — orchestrator owns wording.
_BLOCKED_LINE = "You cannot do that while {held}."
_HELD_WORDS = {
    "embrace": "in an embrace", "kiss": "in a kiss", "dance": "dancing",
    "hold_hands": "hand in hand", "arm": "arm in arm",
    "lie_beside": "lying beside someone",
}


def blocked_line(bind_verb):
    """# PROMPT TEXT — orchestrator owns wording.
    The refusal narration (act_engine._refuse's shape) for a blocked change."""
    return _BLOCKED_LINE.format(held=_HELD_WORDS.get(bind_verb, "held"))


# PROMPT TEXT — orchestrator owns wording.
_LAP_PHRASE = "seated on another's lap"
_ASTRIDE_PHRASE = "seated astride another"


def lap_phrase():
    """# PROMPT TEXT — orchestrator owns wording.
    body_truth's `state.phrase` for a body sitting on a lap (it claims no
    furnishing, so posture.py has no phrase for it)."""
    return _LAP_PHRASE


def on_phrase(variant):
    """# PROMPT TEXT — orchestrator owns wording.
    body_truth's `state.phrase` for a body sitting ON another (a lap,
    astride)."""
    return _ASTRIDE_PHRASE if variant == "astride" else _LAP_PHRASE


# The VARIANT_ROLES whose body KNEELS (body_truth reports them kneeling, not
# standing: a held shape is a posture the prompt and the 3D must agree on).
KNEELING_ROLES = ("kneeling_before", "kneeling_at_waist", "kneeling",
                  "kneeling_forward", "kneeling_behind")
# PROMPT TEXT — orchestrator owns wording.
_KNEEL_PHRASE = "kneeling"


def kneel_phrase():
    """# PROMPT TEXT — orchestrator owns wording.
    body_truth's `state.phrase` for a body kneeling in a held shape."""
    return _KNEEL_PHRASE


# PROMPT TEXT — orchestrator owns wording.
_COUPLING_END_LINES = {
    "withdraw": "*{a} draws back from {b} before the end.*",
    "finish": "*{a} and {b} come to the end together.*",
    "end": "*{a} and {b} come apart.*",
}


def coupling_end_line(how, mover_name, partner_name):
    """# PROMPT TEXT — orchestrator owns wording.
    The line a coupling's end leaves: `withdraw` (a let-go that chose not
    to finish), `finish` (a let-go that did, or a coupling ended by the
    parley closing / leaving together), `end` (broken: a blow, a walk, a
    third soul — no roll)."""
    tpl = _COUPLING_END_LINES.get(how) or _COUPLING_END_LINES["end"]
    return tpl.format(a=mover_name or "Someone", b=partner_name or "someone")


# PROMPT TEXT — orchestrator owns wording.
_NO_SHIFT_LINE = "There is no such shift to make, held as you are."


def no_shift_line():
    """# PROMPT TEXT — orchestrator owns wording.
    The refusal narration for a `shift` the hold's context does not allow."""
    return _NO_SHIFT_LINE


# The shift's refusals by key: player-facing narration, never a soul's spoken
# line. `nature`: the position is valid here but above the hold's nature.
# PROMPT TEXT — orchestrator owns wording.
_SHIFT_REFUSALS = {"nature": "Not in this embrace."}


def shift_refusal(key):
    """# PROMPT TEXT — orchestrator owns wording.
    The refusal narration for a `shift` refused for reason `key`."""
    return _SHIFT_REFUSALS.get(key) or _NO_SHIFT_LINE


def mirror_data():
    """The table and its companions as plain JSON-able data — exactly what
    game/src/core/bindRules.ts carries between its BEGIN/END BIND DATA
    markers. db/sync_check.py asserts the two are equal."""
    return {
        "changes": list(CHANGES),
        "postureChanges": list(POSTURE_CHANGES),
        "bedBinds": list(BED_BINDS),
        "actChange": dict(ACT_CHANGE),
        "table": {v: {c: [e, var] for c, (e, var) in row.items()}
                  for v, row in TABLE.items()},
        "lapTurn": [[v, d, n] for (v, d), n in sorted(LAP_TURN.items())],
        "variants": {ctx: [[d, v, by] for d, v, by in rows]
                     for ctx, rows in VARIANTS.items()},
        "pairPoses": [[c, pp, it, v, by] for (c, pp, it), (v, by)
                      in sorted(PAIR_POSES.items(),
                                key=lambda kv: (kv[0][0], kv[0][1],
                                                kv[0][2]))],
        "variantRoles": {v: list(r) for v, r in VARIANT_ROLES.items()},
        "natureMin": dict(NATURE_MIN),
    }
