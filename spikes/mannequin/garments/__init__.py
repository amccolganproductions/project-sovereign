"""Garment registry and the build/fit entry points.

ADDING A GARMENT = one new module in this folder + one line in REGISTRY.
A module defines (see kirtle.py for the smallest complete example):

    ID      the catalogue id (outfit_values.CATALOGUE key)
    SLOT    catalogue slot: under / body / over / outer / head / legs / feet / belt
    LAYER   0 = skin, then outward; each layer is pushed a few mm outside
            everything with a lower LAYER when a soul is fitted
    OPAQUE  True if the body under it may be dropped (hide mask)
    BIND    {zone: ("surface", (joint groups...))          cloth ON the body
             zone: ("hang1"|"hang2", (grp, grp, grp))}   cloth hanging clear
            -- see base.py for the two modes; hang1 scales by the hips,
            hang2 by the shoulders
    SKIRT_ZONES  zones that hang below the crotch and take skirt weights
    author(neutral_body, params) -> {"V", "F", "zone"} on the neutral, rest pose
    optional: weights(W_bound, garment, neutral) -> W   (override the default)
    optional: post_fit(P, binding, body) -> P   (a last per-soul shaping step,
              e.g. the mantle keeps every column flaring to the hem)

Everything else -- binding, skin weights, fitting, layering, hide mask,
export -- is shared and lives in base.py / build() / fit() below.
"""
from __future__ import annotations

import numpy as np

from . import base, kirtle, cote, mantle, tune

REGISTRY = {
    "kirtle": kirtle,
    "cote": cote,
    "mantle": mantle,
}

# the CLOTHES lane (body, legs, feet, belts) -- its own block, so the heads
# lane's registry lines merge beside it
from . import hose, shoes, boots, cotehardie, hauberk, jupon, habit  # noqa: E402
from . import hip_belt, waist_belt, girdle, cord, surcoat_sideless, houppelande  # noqa: E402

REGISTRY.update({
    "hose": hose,
    "shoes": shoes,
    "boots": boots,
    "cotehardie": cotehardie,
    "hauberk": hauberk,
    "jupon": jupon,
    "habit": habit,
    "hip_belt": hip_belt,
    "waist_belt": waist_belt,
    "girdle": girdle,
    "cord": cord,
    "surcoat_sideless": surcoat_sideless,
    "houppelande": houppelande,
})


def _targets(mod, body):
    out = {}
    for z, spec in mod.BIND.items():
        kind, groups = spec
        if kind == "surface":
            out[int(z)] = (kind, body.region(list(groups)))
        else:
            out[int(z)] = (kind, [body.region([g]) for g in groups])
    return out


@tune.authoring
def build(gid, params, neutral, force=False):
    """Author `gid` with `params` on the neutral body and store its binding.
    Returns the binding dict (cached on disk under out/garments/)."""
    mod = REGISTRY[gid]
    key = base.binding_key(gid, params)
    path = base.GOUT / f"{key}.npz"
    if path.exists() and not force:
        return base.load_binding(key)
    if mod.SLOT in ("hair", "beard"):
        from . import hairmass
        hairmass.set_locks(gid, params)       # this soul's lock pattern (params["locks"])
    g = mod.author(neutral, params)
    tri, bary, off, mode = base.bind(g, neutral, _targets(mod, neutral))
    b = {"tri": tri, "bary": bary, "offset": off, "mode": mode}
    W = base.bound_weights(b, neutral)
    if hasattr(mod, "weights"):
        W = mod.weights(W, g, neutral)
    elif getattr(mod, "SKIRT_ZONES", ()):
        sk = np.isin(g["zone"], mod.SKIRT_ZONES)
        W2 = base.blend_skirt(W, g["V"], neutral)
        W = np.where(sk[:, None], W2, W)
    joints, weights = base.top4(W)
    data = dict(tri=tri, bary=bary, offset=off, mode=mode, faces=g["F"], zone=g["zone"],
                rim_src=g.get("rim_src", np.full(len(g["V"]), -1)),
                # TRIM band vertices (tailor.edge_band): COLOR_0.B = 0.5 in the GLB
                trim=np.asarray(g.get("trim", np.zeros(len(g["V"]))), float),
                **({"grid_rc": g["grid_rc"]} if "grid_rc" in g else {}),
                joints=joints, weights=weights, neutral_V=g["V"])
    meta = {"id": gid, "slot": mod.SLOT, "layer": mod.LAYER, "opaque": mod.OPAQUE,
            "params": params, "neutral_height": neutral.height,
            "zones": base.ZONE_NAMES, "vertices": int(len(g["V"])),
            "triangles": int(len(g["F"]))}
    base.save_binding(key, data, meta)
    return base.load_binding(key)


# HEAD items (hair, beards, veils, coifs, hoods): the heads lane's modules,
# registered here like any garment (ids like "hair:rolled_bob" and
# "beard:full_beard"); see head_registry.py
from .head_registry import HEAD_REGISTRY  # noqa: E402
REGISTRY.update(HEAD_REGISTRY)
