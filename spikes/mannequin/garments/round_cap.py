"""round_cap -- the lane-P1 hat kit (2026-12-10, wardrobe variety). Not registered.

Two things live here:

  * `lathe`: the ring-of-rings mesh every carved hat is made of (bycocket, straw_hat,
    feather_hat and kam_hat each carry the same loop): a pole at the top, rows of
    columns round the head's axis, top to bottom, the last row the inner lip rolling
    from the band (rim_src). Rows may carry a TRIM flag (a fur brim, painted
    extras.trim_hex).
  * `round_cap`: the close round cap of fulled felt, its edge rolled up into a fat
    brim (felt_cap.py), and the physician's and scholar's pileus -- the same close
    cap with a slim rolled band and a short stalk at the crown (doctors_cap.py).

The skull frame (`_skull_frame`, `_dome_min_r`, `_pts`) is bycocket's own, imported
as it stands: a hat sits ~14 mm off the skull at its band and its crown clears the
skull dome (head_plan cuts the hair inside the crown at the module's BAND_H).
"""
from __future__ import annotations

import numpy as np

from . import hairkit, tailor
from . import headkit as hk
from .bycocket import _dome_min_r, _pts, _skull_frame  # noqa: F401  (re-exported for the P1 hats)
from .headkit import Z_SCALP

# where the close caps sit: just above the brow, lower behind (head-% by azimuth)
CAP_BAND_H = [(0, 0.71), (60, 0.68), (120, 0.655), (180, 0.645)]


def lathe(rows, apex, trims=None):
    """rows: list of (n_cols, 3) rings, top to bottom (the last one the inner lip, which
    rolls from the ring before it); apex: the top pole point. trims: one 0/1 per row
    (default 0). -> tailor.Mesh with the faces wound outward (the top fan faces up)."""
    trims = trims or [0.0] * len(rows)
    m = tailor.Mesh()
    pole = int(m.add(np.asarray(apex, float)[None], Z_SCALP, trim=float(trims[0]))[0])
    ring_ids = []
    for k, (Rpts, tr) in enumerate(zip(rows, trims)):
        src = ring_ids[-1] if k == len(rows) - 1 else None
        ring_ids.append(m.add(Rpts, Z_SCALP, src=src, trim=float(tr)))
    n_cols = len(rows[0])
    F = [(pole, int(ring_ids[0][c]), int(ring_ids[0][(c + 1) % n_cols])) for c in range(n_cols)]
    for r0, r1 in zip(ring_ids[:-1], ring_ids[1:]):
        for c in range(n_cols):
            c2 = (c + 1) % n_cols
            a_, b_, c_, d_ = int(r0[c]), int(r0[c2]), int(r1[c]), int(r1[c2])
            F += [(a_, c_, b_), (b_, c_, d_)]
    F = np.array(F, np.int64)
    fn = np.cross(m.V[F[:n_cols, 1]] - m.V[F[:n_cols, 0]], m.V[F[:n_cols, 2]] - m.V[F[:n_cols, 0]])
    if fn[:, 1].mean() < 0:
        F = F[:, [0, 2, 1]]
    m.faces(F)
    return m


def roll_rows(head, alphas, r_in, y_band, R, thetas=(118.0, 72.0, 24.0, -26.0, -76.0, -128.0)):
    """A fat rolled brim round the band: points round a circle of radius R (per column)
    centred R outside the band and R above it, from the crown's side over the top, out,
    down and back under to the band. -> list of rings (the band ring and lip not included)."""
    rc, yc = r_in + R, y_band + R
    out = []
    for th in np.radians(thetas):
        out.append(_pts(head, alphas, rc + R * np.cos(th), yc + R * np.sin(th)))
    return out


def brim_rows(head, alphas, r_g, y_g, r_in, y_band, L, phi_in, phi_out, t, split=0.4, tip=0.45):
    """A solid two-sided brim (>= 12 mm, like the bycocket's) leaving the crown at the gutter
    (r_g, y_g) and returning underneath to the band (r_in, y_band): an inner run of
    split*L at angle phi_in, then the rest at phi_out (radians, per column; up is +), so a
    brim can lie flat by the crown and turn up toward its edge. The edge is rounded
    (tip: how far the rounding sits out, x t). -> list of rings (band and lip not included)."""
    ci, si = np.cos(phi_in), np.sin(phi_in)
    co, so = np.cos(phi_out), np.sin(phi_out)
    rM, yM = r_g + split * L * ci, y_g + split * L * si
    rT, yT = rM + (1.0 - split) * L * co, yM + (1.0 - split) * L * so
    # the outward-and-down normal of each run (u_dn = (sin phi, -cos phi))
    pm = 0.5 * (phi_in + phi_out)
    rows = [
        (rM, yM),
        (rT - 0.25 * t * co, yT - 0.25 * t * so),
        (rT + tip * t * so + 0.18 * t * co, yT - tip * t * co + 0.18 * t * so),     # the rounded edge
        (rT + t * so - 0.25 * t * co, yT - t * co - 0.25 * t * so),
        (rM + t * np.sin(pm), yM - t * np.cos(pm)),
        (0.5 * (rM + t * np.sin(pm) + r_in), 0.5 * (yM - t * np.cos(pm) + y_band) - 0.15 * t),
    ]
    return [_pts(head, alphas, r, y) for r, y in rows]


def cuff_profile(head, alphas, r_in, y_band, h, depth, flare, lobe):
    """A deep turned-up FUR brim (a cuff) standing round the band: the crown's cloth enters
    it below its top edge, inside a gutter. Profile per column, (r, y) pairs from the inner
    top lip over the top, down the outer face and under to the band:
        h      the cuff's height above the band     depth  its thickness at the top
        flare  how far its top leans out            lobe   (n_cols,) carved fur lumps (m)
    -> (crown_r, crown_y, [(r, y), ...]): where the crown's last row should stop, and the
    cuff's rings (all TRIM), band and lip not included."""
    sc = head.s / 0.225
    r_c = r_in + 0.003 * sc + 0.25 * flare
    y_c = y_band + h - 0.45 * depth
    prof = [
        (r_c + 0.0015 * sc, y_c + 0.0015 * sc),                                   # the gutter's floor (fur)
        (r_in + 0.004 * sc + 0.55 * flare, y_band + h - 0.05 * depth),            # the inner top lip
        (r_in + 0.48 * depth + 0.85 * flare + 0.4 * lobe, y_band + h + 0.10 * depth),   # the rounded top
        (r_in + 0.95 * depth + flare + lobe, y_band + h - 0.30 * depth),          # the outer top
        (r_in + 1.00 * depth + 0.55 * flare + lobe, y_band + 0.52 * h),           # the outer belly
        (r_in + 0.80 * depth + 0.15 * flare + 0.6 * lobe, y_band + 0.18 * depth),  # the bottom roll
        (r_in + 0.40 * depth, y_band + 0.02 * depth),                             # under the roll (never below
    ]                                                                             # the band: hair passes there
    return r_c, y_c, prof


def fur_lobes(alphas, n, amp, phase=0.0):
    """Carved fur lumps round a cuff: n soft lobes (amp metres proud at their tops)."""
    ph = (alphas / (2.0 * np.pi)) * n + phase
    return amp * (np.sin(np.pi * (ph - np.floor(ph))) ** 0.6 - 0.35)


def round_cap(body, kind="felt"):
    """The close round cap. kind "felt": fulled felt, the edge rolled up into a fat brim
    (~10 mm roll). kind "doctor": the pileus -- a slimmer roll, a fuller crown and a short
    stalk ending in a knob at the crown."""
    head = hk.Head(body)
    s = head.s
    sc = s / 0.225
    clear = max(0.0155, 0.069 * s)
    dome_clear = clear + 0.004
    doctor = kind == "doctor"

    alphas = hairkit.column_alphas(30)
    r_in, y_band, r_sk, y_sk = _skull_frame(head, alphas, CAP_BAND_H, clear)

    R = (0.0055 if doctor else 0.0098) * sc          # the rolled brim's radius
    r_cb = r_in + 0.6 * R                           # where the crown meets the top of the roll
    y_cb = y_band + 1.85 * R
    y_top = head.y(1.115 if doctor else 1.10)

    rows = []
    apex = np.array([head.axis[0], y_top, head.axis[1]])
    if doctor:
        # the stalk (the pileus's apex): a short neck ending in a rounded knob
        stalk = [(0.0062, 0.026), (0.0086, 0.020), (0.0070, 0.013), (0.0046, 0.0085), (0.0052, 0.0035)]
        apex = np.array([head.axis[0], y_top + 0.0295 * sc, head.axis[1]])
        for rr, dy in stalk:
            rows.append(_pts(head, alphas, np.full(len(alphas), rr * sc), np.full(len(alphas), y_top + dy * sc)))
        us = (0.12, 0.34, 0.60, 0.84)
    else:
        us = (0.24, 0.52, 0.80)
    for u in us:
        yr = y_top + (y_cb - y_top) * (u ** 1.3)
        # a soft fulled dome, a little fuller just above the roll (the felt eases over it)
        puff = (0.0035 if doctor else 0.0025) * sc * np.sin(np.pi * u) ** 1.5
        rr = r_cb * (np.sin(0.5 * np.pi * u) ** 0.74) + puff
        rr = np.maximum(rr, _dome_min_r(r_sk, y_sk, y_band, yr, dome_clear))
        rows.append(_pts(head, alphas, rr, yr))
    rows.extend(roll_rows(head, alphas, r_in, y_band, R))
    rows.append(_pts(head, alphas, r_in, y_band))
    rows.append(_pts(head, alphas, r_in + 0.002, y_band + 0.008))
    return lathe(rows, apex).arrays()
