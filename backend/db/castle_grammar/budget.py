"""The budget: what a roster and a tier demand of a footprint.

The storey trade is NOT "divide the area by the storeys". The great hall, the
council, the chapel, a long gallery and a court cannot be stacked; they set
a floor on the footprint that no storey roll can lower (the Opus review's
worked example: a tier-3 roster at three storeys divides down to a 70 m^2
hall against today's 150). So:

    F      = max(A_stackable / S_pref, F_min)      # F_min from the archetype
    S_eff  = clamp(ceil(A_stackable / F), band)    # the roll is a preference

``A_stackable`` is the chamber demand (strip metres at CHAMBER_PREF_W times a
chamber depth) plus the stackable essentials; circulation is NOT a flat
factor here — galleries cost ``length x 2.2`` per court-facing strip and are
paid in the skeleton where the geometry is (range_z1 spends 2.2 m of every
strip's depth, castle_plan.py:888, which is 1.4-1.5x net room area, not 1.25).
Only what the skeleton cannot know (stairs, garderobes, landings) is a small
additive constant.

The other law from 18d9f22: every room that will be laid must be counted
BEFORE sizing, and the assembler asserts each was instantiated afterwards.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from db.room_catalog import CHAMBER_MIN_W, CHAMBER_PREF_W

CHAMBER_DEPTH = 5.3        # 7.5 m strip less the 2.2 m gallery
FIXED_CIRCULATION = 40.0   # stairs, garderobes, landings per storey-ish, m^2
DORM_MAX = 10
_DORM_ORDINALS = ("Second", "Third", "Fourth", "Fifth", "Sixth",
                  "Seventh", "Eighth", "Ninth", "Tenth")


@dataclass
class Demand:
    tier: int
    lord: dict | None
    chambers: list          # non-lord, non-dorm, non-garrison requirements, sorted
    dorms: list
    garrison: dict | None
    pallets: list
    chamber_run_m: float    # strip metres the chambers + dorms want
    a_chambers: float       # m^2
    n_beds: int


def dorm_beds(n: int) -> list:
    """A dorm of n sleepers takes exactly n // 2 Bunk Beds (capacity 2) plus
    one Cot when n is odd (ceil(n / 2) pieces total), as one merged list."""
    if n <= 0:
        return []
    beds = []
    bunks = n // 2
    if bunks > 0:
        beds.append(["Bunk Bed", bunks])
    if n % 2 == 1:
        beds.append(["Cot", 1])
    return beds


def split_dorms(dorms: list) -> list:
    """Split each dorm requirement into rooms of at most DORM_MAX sleepers,
    with n // 2 Bunk Beds and 1 Cot when n is odd. Idempotent on
    requirements already split by household_manifest."""
    out = []
    for req in dorms:
        owners = list(req.get("owners", []))
        base_label = req.get("label") or "Servants' Dormitory"
        if not owners:
            cap = sum((2 if a == "Bunk Bed" else 1) * int(n)
                      for a, n in req.get("beds", []))
            n_sleep = min(DORM_MAX, max(2, cap)) if cap > 0 else 4
            out.append(dict(req, owners=[], beds=dorm_beds(n_sleep)))
            continue
        for idx, start in enumerate(range(0, len(owners), DORM_MAX)):
            chunk = owners[start:start + DORM_MAX]
            if idx == 0:
                label = base_label
            elif idx - 1 < len(_DORM_ORDINALS):
                label = f"{_DORM_ORDINALS[idx - 1]} {base_label}"
            else:
                label = f"{idx + 1}th {base_label}"
            out.append(dict(req, label=label, owners=chunk,
                            beds=dorm_beds(len(chunk))))
    return out


def demand_of(manifest: dict) -> Demand:
    """What the roster needs, from the manifest alone."""
    from db.castle_plan import _chamber_reqs  # lazy: castle_plan imports us

    lord, chambers, dorms, garrison = _chamber_reqs(manifest)
    chambers = pair_lodgings(chambers)
    dorms = split_dorms(dorms)
    if len(dorms) > 2:
        extra_dorms = dorms[2:]
        dorms = dorms[:2]
        chambers = ([c for c in chambers if c.get("kind") != "guest_chamber"]
                    + extra_dorms
                    + [c for c in chambers if c.get("kind") == "guest_chamber"])
    run = sum(CHAMBER_PREF_W.get(c["kind"], 3.4) for c in chambers)
    run += sum(CHAMBER_PREF_W["servant_dorm"] for _ in dorms)
    if lord is not None:
        run += CHAMBER_PREF_W["lord_chamber"]
    beds = 0
    for r in ([lord] if lord else []) + chambers + dorms + ([garrison] if garrison else []):
        beds += sum(int(n) for _, n in r.get("beds", []))
    for p in manifest.get("pallets", []):
        beds += int(p.get("count", 0))
    return Demand(tier=int(manifest["tier"]), lord=lord, chambers=chambers,
                  dorms=dorms, garrison=garrison,
                  pallets=list(manifest.get("pallets", [])),
                  chamber_run_m=run, a_chambers=run * CHAMBER_DEPTH, n_beds=beds)


def pair_lodgings(chambers: list) -> list:
    """THE LODGING LAW. In a real castle only the family and the officers had
    a chamber each; courtiers and knights shared the lodging cells of a
    lodging range, two to a room (Bolton, Bodiam, Haddon). So consecutive
    lodging_chamber requirements are paired into one requirement with both
    owners and both beds; the pair's ``near`` and ``z`` are the first's.
    Officers, kin and guests are untouched. Every archetype gets this for free
    through ``demand_of``."""
    out = []
    pending = None
    for req in chambers:
        if req.get("kind") != "lodging_chamber":
            out.append(req)
            continue
        if pending is None:
            pending = dict(req, owners=list(req.get("owners", [])),
                           beds=[list(b) for b in req.get("beds", [])], label=None)
            continue
        pending["owners"] = pending["owners"] + list(req.get("owners", []))
        pending["beds"] = pending["beds"] + [list(b) for b in req.get("beds", [])]
        pending["cradles"] = int(pending.get("cradles", 0) or 0) + int(req.get("cradles", 0) or 0)
        out.append(pending)
        pending = None
    if pending is not None:
        out.append(pending)
    return out


def storeys_for(a_stackable: float, footprint: float, band: tuple[int, int],
                s_pref: int) -> int:
    """The storey count the footprint actually needs, inside the band, with
    the roll as a tie-break upward (a lord who wanted a taller keep gets it
    when the footprint is already generous)."""
    lo, hi = band
    need = max(1, math.ceil(a_stackable / max(footprint, 1.0)))
    s = max(need, s_pref)
    return max(lo, min(hi, s))


def floors_for_run(run_m: float, per_floor_m: float, headroom: float = 1.18) -> int:
    """How many chamber floors a strip budget of ``per_floor_m`` metres per
    floor needs to seat ``run_m`` metres of chambers (the tower's
    _floors_needed, with its 18% quantization headroom)."""
    return max(1, math.ceil(run_m * headroom / max(per_floor_m, 1.0)))


def min_w() -> float:
    return CHAMBER_MIN_W
