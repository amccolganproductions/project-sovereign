"""How skinned cloth MOVES: garment-only helper joints (CONTRACT.md, "Cloth
helper joints").

Cloth is skinned, not simulated. Skinned to the legs it failed in motion: a
floor-length hem followed the shins (it flipped up behind and showed its
lining at every step), a kneeling skirt lay along the shins as a slab, a
cloak's lower half split and wrapped round the legs. So cloth that HANGS no
longer takes leg weights at all. After the fit -- nothing here moves a vertex
-- every hanging-cloth weight on a leg joint is handed to a HELPER joint:

    thigh.L / .R  ->  skirt_thigh.L / .R     (skirts, tunic tails, belt ends)
    shin.L  / .R  ->  skirt_shin.L  / .R
    legs + hips   ->  cloak                  (the lower half of a cloak)

The helpers are appended AFTER the 21 body joints, each a child of the joint
it replaces (the cloak of `hips`) with an identity local transform: its bind
matrix is its parent's, so the rest shape is the same by construction, and a
consumer that never drives them gets exactly the old motion. The player
drives them every frame from the body's pose by a fixed rule (no simulation,
no state): game/src/dev/mannequinview/mqCloth.ts.

`apply` also measures what that rule needs to know about THIS figure's
cloth, in the rest pose, and returns it for the file extras (`cloth`).
"""
from __future__ import annotations

import numpy as np

from . import base

# (helper, the body joint it hangs under), in skin order after the body's own
HELPERS = (("skirt_thigh.L", "thigh.L"), ("skirt_shin.L", "shin.L"),
           ("skirt_thigh.R", "thigh.R"), ("skirt_shin.R", "shin.R"),
           ("cloak", "hips"))
SKIRT_HELPERS = 4
CLOAKS = ("mantle", "fur_mantle")
CLOAKS += ("short_cloak", "robe_of_estate")  # 2026-12-10 lane P3
# what is ON the legs or the head stays with the body's own joints
BODY_SLOTS = ("legs", "feet", "head", "hair", "beard", "face")
VERSION = 1


def kind(part):
    """'skirt' | 'cloak' | None for one fitted garment part."""
    from . import REGISTRY
    gid = part["name"].split(":", 1)[1].split("+")[0]
    if gid in CLOAKS:
        return "cloak"
    mod = REGISTRY.get(gid)
    slot = getattr(mod, "SLOT", None) or part.get("extras", {}).get("slot")
    return None if slot in BODY_SLOTS else "skirt"


def _dense(joints, weights, n):
    W = np.zeros((len(joints), n))
    np.add.at(W, (np.repeat(np.arange(len(W)), joints.shape[1]), np.asarray(joints).ravel()),
              np.asarray(weights, float).ravel())
    return W


def _pct(a, q, default=None):
    return float(np.percentile(a, q)) if len(a) else default


def apply(body, body_part, gparts):
    """Hand the hanging cloth of `gparts` (fitted garment parts, changed in
    place: joints / weights only) to the helper joints.

    -> (helpers, cloth): the helper joints this figure needs, as
    [(name, parent name)] in skin order after the body's joints ([] if none),
    and the `cloth` block for the file extras (None if none)."""
    J = body.J
    n0 = len(body.names)
    H = {name: n0 + k for k, (name, _) in enumerate(HELPERS)}
    legs = [J[f"{b}.{s}"] for s in "LR" for b in ("thigh", "shin")]
    used_skirt = used_cloak = False
    skirt_hems, cloak_parts = [], []
    for p in gparts:
        k = kind(p)
        if k is None:
            continue
        W = _dense(p["joints"], p["weights"], n0 + len(HELPERS))
        share = W[:, legs].sum(1)
        if not (share > 1e-6).any():
            continue
        if k == "skirt":
            for s in "LR":
                for b in ("thigh", "shin"):
                    W[:, H[f"skirt_{b}.{s}"]] = W[:, J[f"{b}.{s}"]]
                    W[:, J[f"{b}.{s}"]] = 0.0
            used_skirt = True
            low = W[:, H["skirt_shin.L"]] + W[:, H["skirt_shin.R"]]
            skirt_hems.append(p["positions"][low >= 0.5])
        else:
            # the lower half hangs as ONE piece from the hips' place: the legs'
            # share, and with it the seat's share of the hips
            hips = W[:, J["hips"]] * np.minimum(1.0, share / 0.6)
            W[:, H["cloak"]] = share + hips
            W[:, J["hips"]] -= hips
            W[:, legs] = 0.0
            used_cloak = True
            cloak_parts.append(p["positions"][W[:, H["cloak"]] >= 0.5])
        p["joints"], p["weights"] = base.top4(W)
    if not (used_skirt or used_cloak):
        return [], None
    helpers = list(HELPERS[:SKIRT_HELPERS]) + ([HELPERS[SKIRT_HELPERS]] if used_cloak else [])
    cloth = {"version": VERSION}

    # the body's legs and feet in the rest pose
    BW = _dense(body_part["joints"], body_part["weights"], n0)
    BP = body_part["positions"]
    foot = BP[(BW[:, J["foot.L"]] + BW[:, J["foot.R"]]) > 0.5]
    leg = BP[BW[:, legs].sum(1) + BW[:, J["foot.L"]] + BW[:, J["foot.R"]] > 0.5]
    toe, heel, x_out = float(foot[:, 2].max()), float(foot[:, 2].min()), float(np.abs(foot[:, 0]).max())
    y_ankle = float(body.joint("foot.L")[1])
    z_ankle = float(body.joint("foot.L")[2])
    cloth["foot"] = {"toe": round(toe - z_ankle, 4), "heel": round(z_ankle - heel, 4)}

    # a long skirt: how far its hem stands off the feet (the play the feet
    # have before they must push it). The tightest of the skirts worn.
    fr, bk, sd = [], [], []
    for P in skirt_hems:
        P = P[P[:, 1] < y_ankle + 0.10]
        if len(P) < 8:
            continue
        mid = np.abs(P[:, 0]) <= x_out
        f = _pct(P[mid & (P[:, 2] > toe - 0.05), 2], 10)
        b = _pct(P[mid & (P[:, 2] < heel + 0.05), 2], 90)
        s = _pct(np.abs(P[(P[:, 2] > heel) & (P[:, 2] < toe), 0]), 10)
        if f is not None and b is not None and s is not None:
            fr.append(f - toe)
            bk.append(heel - b)
            sd.append(s - x_out)
    if fr:
        cloth["skirt"] = {"front": round(max(0.0, min(fr) - 0.03), 4), "back": round(max(0.0, min(bk) - 0.03), 4),
                          "side": round(max(0.0, min(sd) - 0.02), 4)}

    # a cloak: how far its back hangs behind the legs, at the knee and at its hem
    if used_cloak:
        P = np.concatenate(cloak_parts)
        if not len(P):
            # 2026-12-10 lane P3: a cloak to the hip (the short cloak) has no vertex mostly on the
            # helper; measure from what of it the helper carries at all
            P = np.concatenate([p["positions"][_dense(p["joints"], p["weights"], n0 + len(HELPERS))[:, H["cloak"]] > 1e-6]
                                for p in gparts if kind(p) == "cloak"])
        y_hips = float(body.joint("hips")[1])
        hem = float(P[:, 1].min())
        clear = []
        for y0, y1 in ((body.y_knee - 0.05, body.y_knee + 0.05), (hem, hem + 0.08)):
            c = P[(P[:, 1] >= y0) & (P[:, 1] <= y1) & (np.abs(P[:, 0]) <= x_out + 0.04) & (P[:, 2] < body.joint("hips")[2])]
            g = leg[(leg[:, 1] >= y0) & (leg[:, 1] <= y1)]
            if len(c) >= 4 and len(g) >= 4:
                clear.append([round(y_hips - 0.5 * (y0 + y1), 4),
                              round(max(0.0, _pct(g[:, 2], 5) - _pct(c[:, 2], 90) - 0.02), 4)])
        cloth["cloak"] = {"hem": round(y_hips - hem, 4), "clear": clear}
    return helpers, cloth


def joints_for(skin_names, skin_parents, worlds, helpers):
    """The joint list for glb.write_glb: the body's joints, then the helpers
    (each at its parent's rest world transform, so its local is identity)."""
    joints = [{"name": n, "parent": skin_parents[k], "world": worlds[k]} for k, n in enumerate(skin_names)]
    for name, parent in helpers:
        k = skin_names.index(parent)
        joints.append({"name": name, "parent": k, "world": worlds[k]})
    return joints
