"""softkit -- small shared helpers for the soft head coverings of the wardrobe
variety lane P2 (2026-12-10): the kerchief, the khimar, the goffered veil, the
mail coif, the boqta and the jewelled crespine. Not a garment; not registered.

Everything here calls the existing kits (headkit, coverkit, hairkit,
hairmass, tailor, fit) as they stand; nothing in them changes.
"""
from __future__ import annotations

import numpy as np

from . import base, coverkit, tailor
from . import headkit as hk

_NEUTRAL = {}


def neutral():
    if "n" not in _NEUTRAL:
        _NEUTRAL["n"] = base.load_bodies()["neutral"]
    return _NEUTRAL["n"]


def keep_carving(P, b, body, lower):
    """fit_over for a carved soft covering (soroka.fit_over's steps): take
    fit.tension's push back out -- it spans every hollow of cloth lying on the
    body, and the carved folds, frills and mail courses are hollows -- then
    clear the skin and the garments under it again (hairmass.clear_again)."""
    from . import fit as gfit, hairmass as hm, tune
    if getattr(body, "mesh", "lod") != "lod" and hasattr(gfit, "tension"):
        try:
            P0 = base.apply_binding(b, body, neutral())
            P0 = gfit.post_smooth(P0, b, getattr(body, "smooth_scale", 1.0))
            T = gfit.tension(P0, b, body=body, max_out=tune.v("hang.bridge", b, body))
            P = P - (T - P0)
        except Exception:
            pass
    return hm.clear_again(P, b, body, lower)


def rigid_map(b, body):
    """The neutral shell carried rigidly into this soul's head frame (the
    kettle hat's post_fit: crown-chin height, brow-back depth, temple / ear
    width), for the parts of a covering that must not bend with the fit."""
    from .kettle_hat import _head_box, _neutral_box
    B0 = _neutral_box(body)
    B1 = _head_box(body)
    sx = max(B1["half_w"] / B0["half_w"], B1["ear_w"] / B0["ear_w"])
    sy = B1["s"] / B0["s"]
    sz = B1["depth"] / B0["depth"]
    return B1["C"] + (b["neutral_V"] - B0["C"]) * np.array([sx, sy, sz])


def ship_coif_fall(head, alphas, y_end, G, thick, n_rows, deg0=95.0, deg1=130.0, clear=0.02):
    """(ship bake) behind the ears a cap is drawn over the hair: from the back
    of the skull it falls straight to its edge instead of following the nape
    in -- coverkit.coif's own blend, for a shell built the same way."""
    from . import hairkit
    if hk.ship_head() is None:
        return G
    paths, _ = hairkit.fall_paths(head, alphas, y_end, lambda h, a: thick(h, a) + 0.004, clear=clear)
    Gf = hk.sample_grid(paths, np.zeros(len(alphas)),
                        np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_end)]), n_rows)
    deg = np.abs(np.degrees(np.angle(np.exp(1j * alphas))))
    w = hk.smoothstep(deg0, deg1, deg)[None, :, None]
    G = G * (1 - w) + Gf * w
    G[0] = G[0].mean(0)
    return G


def outward(head, G):
    """Unit directions out from the head's centre for grid points (rows, cols, 3)."""
    d = G - head.C
    return d / np.maximum(np.linalg.norm(d, axis=-1, keepdims=True), 1e-9)


def open_curve(P, n):
    """An open 3-D polyline resampled evenly to n points."""
    L = hk.arc(P)
    return hk.at_arc(P, np.linspace(0.0, L[-1], n))


def bead_row(m, path, toward, r, zone, trim=0.0, sides=5, open_deg=70.0):
    """A row of carved cloth (a frill, a roll) along an open path: coverkit.tube
    open toward the surface it lies on, its radius per point `r`; trim marks
    the row's vertices TRIM."""
    n0 = len(m.V)
    coverkit.tube(m, path, r, sides=sides, zone=zone, cap=False, toward=toward, open_deg=open_deg)
    if trim:
        m.trim[n0:] = trim
    return np.arange(n0, len(m.V))


def lip_loop(m, loop, roll, depth, zone=None):
    F = np.array(m.F)
    e, n = tailor.edge_directions(m.V, F, loop)
    rr = np.asarray(roll, float).reshape(-1, 1) if np.ndim(roll) else roll
    dd = np.asarray(depth, float).reshape(-1, 1) if np.ndim(depth) else depth
    return tailor.lip(m, loop, e, n, zone, roll=rr, depth=dd)
