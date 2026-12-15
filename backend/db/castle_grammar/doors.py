"""Door kinds: the ONE table the backend and the client agree on.

A door's ``kind`` is decided in ``assemble.finish`` (never by an archetype)
from the two rooms it joins and the span they share, persisted on the
CONNECTS_TO edge, and drawn by the client from ``DOOR_PROFILES`` in
``game/src/tiers/InteriorTier.ts`` — the numbers there MUST match these.

* ``portal`` — the gate arch: the entrance and the gate passage's door onto
  the court. An open arch with a portcullis hung raised in the head; no leaves.
* ``grand``  — a great hall, chapel, council or state door on a long wall.
* ``normal`` — most doors.
* ``small``  — garderobes, closets, passages, stairs, service stores, and any
  door on a short shared span.
* ``gate``   — LEGACY, untouched: the locked grille on a gaol / treasury /
  cellar (``castle_plan.emit_interior`` hangs the "Prison Cell Door" asset on
  it). ``finish`` never reassigns an explicit ``gate``.

``HALF_W`` is half the opening; ``JAMB_H`` the jamb height; ``CLEAR_R`` the
radius kept clear of furniture and windows around the door point
(half opening + a window's half width 0.75 + 0.15).
"""
from __future__ import annotations

KINDS = ("small", "normal", "grand", "portal")

HALF_W = {"small": 0.50, "normal": 0.75, "grand": 1.10, "portal": 1.60, "gate": 0.75}
JAMB_H = {"small": 2.10, "normal": 2.34, "grand": 3.00, "portal": 3.80, "gate": 2.34}
CLEAR_R = {"small": 1.0, "normal": 1.3, "grand": 2.0, "portal": 2.5, "gate": 1.3}

# A grand or portal opening needs this much wall beyond the opening on both
# sides, or the kind is downgraded (portal -> grand -> normal): a 3.2 m
# opening in a 3.4 m screens wall deletes the wall.
JAMB_MARGIN = 0.30

# Kinds that make a door "grand" when the shared span allows it and the room
# is big enough (>= GRAND_MIN_AREA m^2) that the widened keep-clear cannot
# starve its furnishing.
GRAND_KINDS = frozenset({"great_hall", "chapel", "council", "presence",
                         "state_chamber", "great_chamber"})
GRAND_MIN_SPAN = 3.0
GRAND_MIN_AREA = 40.0

# A door into a garderobe or closet is always small. A door is also small
# when BOTH its rooms are passage / stair / store kinds (a gallery into a
# stair turret), or when the shared span is under SMALL_MAX_SPAN. A chamber
# off a gallery is NOT small: the gallery is a mural_passage, but the chamber
# door is the household's ordinary door.
SMALL_ALWAYS = frozenset({"garderobe", "closet"})
SMALL_KINDS = frozenset({"garderobe", "closet", "mural_passage", "stairs",
                         "pantry", "larder", "buttery"})
SMALL_MAX_SPAN = 2.0

# Off-centre placement: never on a span shorter than this, never for portal
# or grand, never at a corridor end (see assemble.finish).
OFFSET_MIN_SPAN = 3.6
OFFSET_EXTRA_MARGIN = 0.5   # margin from the wall corner = HALF_W + this


def half_w(kind: str) -> float:
    return HALF_W.get(kind, HALF_W["normal"])


def clear_r(kind: str) -> float:
    return CLEAR_R.get(kind, CLEAR_R["normal"])


def downgrade(kind: str, span: float) -> str:
    """The widest kind the shared span can carry, walking portal -> grand ->
    normal; ``gate`` and ``small`` pass through."""
    order = ("portal", "grand", "normal")
    if kind not in order:
        return kind
    i = order.index(kind)
    while i < len(order) - 1 and 2 * HALF_W[order[i]] + 2 * JAMB_MARGIN > span:
        i += 1
    return order[i]
