"""Shape v2: every body is SOLVED to measurements, never set from slider tables.

The September mapping turned each sheet word into a fixed slider value
("narrow waist" = -0.6) and then let the mass solver push the same sliders
again. Nothing measured the result, so a thin woman kept a wide waist and
"wide hips" meant the same absolute nudge on every frame.

Here the sheet becomes TARGET GIRTHS, each relative to the person's own
frame (height, BMI, sex), and the solver moves Anny's macros and local
controls until the mesh measures that way:

    height, mass                         (as before)
    waist, hips, chest/bust girth        (convex-hull tape at fixed vertex rings)
    shoulder breadth                     (between the upper-arm joints)
    upper arm, forearm, thigh, calf, neck girth

Baselines are anchored to Anny's own neutral man and woman (so "average"
is the model's artist-made average), slopes per BMI point come from
population anthropometry, and the sheet's words multiply the result.

    python fit2.py            # the 30 studio people + the proportion grid
Writes out/shape2/fit.npz (rest vertices on the full mesh, glTF frame) and
out/shape2/report.json.
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

import numpy as np
import torch
from scipy.spatial import ConvexHull

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import common  # noqa: E402
import mapping  # noqa: E402

DEV = common.DEV
OUT = common.OUT / "shape2"
OUT.mkdir(parents=True, exist_ok=True)

GIRTHS = ("waist", "hips", "chest", "shoulder", "upperarm", "forearm", "thigh", "thigh_low", "calf", "neck")

# cm of girth per BMI point at the reference height, (male, female)
SLOPE = {"waist": (2.15, 2.05), "hips": (1.45, 1.65), "chest": (1.85, 1.75),
         "shoulder": (0.12, 0.10), "upperarm": (0.95, 0.92), "forearm": (0.62, 0.58),
         "thigh": (1.40, 1.40), "thigh_low": (0.90, 0.85), "calf": (0.75, 0.76), "neck": (0.55, 0.50)}
H_REF = (1.76, 1.63)

# the sheet's words, as multipliers on that person's own baseline
W_WAIST = {"narrow": 0.93, "trim": 0.965, "average": 1.0, "thick": 1.05, "heavy": 1.10}
# a man's hips answer the word half as far (HIP_SEX): at the first pass's 1.07
# "wide hips" grew a shelf on every frame, worst on the men
W_HIPS = {"narrow": 0.955, "average": 1.0, "wide": 1.05}
HIP_SEX = (0.5, 1.0)
W_SHOULDER = {"sloped": 0.96, "narrow": 0.93, "average": 1.0, "broad": 1.07, "massive": 1.13}
W_CHEST = {"flat": 0.95, "average": 1.0, "deep": 1.05, "barrel": 1.10}
W_ARMS = {"thin": 0.88, "average": 1.0, "sinewy": 0.97, "thick": 1.10, "brawny": 1.16}
BUST_CM = {"flat": -5.0, "small": -2.5, "modest": 0.0, "full": 3.5, "ample": 7.0}
W_SHAPE = {"slight": 0.975, "lean": 0.99, "average": 1.0, "stocky": 1.025, "stout": 1.02, "broad": 1.04}
COMP = {"gaunt": -1.0, "lean": -0.5, "average": 0.0, "soft": 0.5, "stout-fat": 1.0}

# Anny's local controls the solver may move (l-/r- pairs are tied)
SOLVED_G = ["measure-waist-circ-incr", "measure-hips-circ-incr", "hip-scale-horiz-incr",
            "hip-scale-depth-incr", "buttocks-volume-incr", "measure-bust-circ-incr",
            "torso-scale-horiz-incr", "torso-scale-depth-incr", "measure-shoulder-dist-incr",
            "torso-vshape-incr", "measure-upperarm-circ-incr", "measure-thigh-circ-incr",
            "measure-calf-circ-incr", "measure-neck-circ-incr", "stomach-tone-incr"]
SOLVED_LR = ["upperarm-fat-incr", "lowerarm-fat-incr", "upperleg-fat-incr", "lowerleg-fat-incr",
             "upperarm-muscle-incr", "lowerarm-muscle-incr"]
BOUND = 1.5
PREGNANT_GAIN = 1.25             # full term (pregnant=1.0) -> ~11 cm belly projection, readable through cloth
DWARF_FLOOR_CM = (156, 146)      # (male, female): the shortest stature solved unscaled
# Skeleton-width controls are a last resort: left cheap, the solver reached a
# hip tape by widening the pelvis band alone (saddlebags on a stocky girl) and
# a bust tape by deepening the whole ribcage (a barrel). For real men,
# measure-bust-circ-incr is gated off, torso-scale-depth-incr is capped
# (MALE_DEPTH_CAP) so Anny's depth target never cones the nipples forward, and
# torso-scale-horiz-incr takes lower regularization so chest girth widens the
# ribcage horizontally instead.
REG_HEAVY = {"hip-scale-horiz-incr": 12.0, "hip-scale-depth-incr": 12.0,
             "torso-scale-horiz-incr": 8.0, "torso-scale-depth-incr": 12.0,
             "buttocks-volume-incr": 3.0, "upperleg-fat-incr": 6.0}
REG_MALE_TORSO = {"torso-scale-horiz-incr": 1.5}
# Real men use a restrained pectoral tone gain and a cap on forward torso depth
# (NEUTRAL and females keep the original values so garment bindings never shift).
MALE_PEC_TONE = 0.12
MALE_DEPTH_CAP = 0.40


# ---------------------------------------------------------------------------
# measuring
# ---------------------------------------------------------------------------
class Tape:
    """Fixed vertex rings, chosen once on the neutral body, measured on any."""

    def __init__(self, ref, neutral_rv, neutral_heads):
        labels = ref.bone_labels
        self.bi = {l: i for i, l in enumerate(labels)}
        vbi = ref.vertex_bone_indices.cpu().numpy()
        vbw = ref.vertex_bone_weights.cpu().numpy()
        nV = vbi.shape[0]
        dense = np.zeros((nV, len(labels)))
        np.add.at(dense, (np.repeat(np.arange(nV), vbi.shape[1]), vbi.ravel()), vbw.ravel())
        dom = dense.argmax(1)
        V, Hd = neutral_rv, neutral_heads
        arm = np.isin(dom, [self.bi[x] for x in labels if "arm" in x or "wrist" in x or "clavicle" in x])
        torso = np.isin(dom, [self.bi[x] for x in ("root", "spine05", "spine03", "spine01")])
        legs = np.isin(dom, [self.bi[x] for x in labels if "upperleg" in x])
        z = V[:, 2]

        def perim(sel):
            return ConvexHull(V[sel][:, :2]).area if sel.sum() >= 8 else None

        def scan(lo, hi, mask, want):
            best = None
            for zz in np.arange(lo, hi, 0.004):
                sel = mask & (np.abs(z - zz) < 0.012)
                p = perim(sel)
                if p is None:
                    continue
                if best is None or (p < best[0] if want == "min" else p > best[0]):
                    best = (p, zz)
            return best[1]

        z_root = Hd[self.bi["root"], 2]
        z_s01 = Hd[self.bi["spine01"], 2]
        z_arm = Hd[self.bi["upperarm01.L"], 2]
        z_waist = scan(z_root + 0.08, z_s01 - 0.04, torso, "min")
        z_hips = scan(z_root - 0.06, z_waist - 0.06, torso | legs, "max")
        z_chest = scan(z_waist + 0.08, z_arm - 0.07, torso, "max")
        self.z = dict(waist=z_waist, hips=z_hips, chest=z_chest)
        self.rings = {
            "waist": np.where(torso & (np.abs(z - z_waist) < 0.012))[0],
            "hips": np.where((torso | legs) & (np.abs(z - z_hips) < 0.012))[0],
            "chest": np.where(torso & ~arm & (np.abs(z - z_chest) < 0.012))[0],
        }
        # limb rings: (bone, child bone, t0, t1) along the bone
        self.limbs = {}
        for name, bone, child, t0, t1 in (
                ("upperarm", "upperarm01.L", "lowerarm01.L", 0.42, 0.58),
                ("forearm", "lowerarm01.L", "wrist.L", 0.18, 0.34),
                ("thigh", "upperleg01.L", "lowerleg01.L", 0.26, 0.38),
                # the first pass had no tape below mid-thigh, and the mass the
                # other tapes refused settled there as a roll above the knee
                ("thigh_low", "upperleg01.L", "lowerleg01.L", 0.62, 0.76),
                ("calf", "lowerleg01.L", "foot.L", 0.24, 0.38),
                ("neck", "neck01", "head", 0.30, 0.70)):
            a, b = Hd[self.bi[bone]], Hd[self.bi[child]]
            ax = (b - a) / np.linalg.norm(b - a)
            t = ((V - a) @ ax) / np.linalg.norm(b - a)
            sel = (dom == self.bi[bone]) & (t > t0) & (t < t1)
            self.limbs[name] = (np.where(sel)[0], self.bi[bone], self.bi[child])
        self.t = {k: torch.as_tensor(v, device=DEV) for k, v in self.rings.items()}
        self.tl = {k: torch.as_tensor(v[0], device=DEV) for k, v in self.limbs.items()}

    @staticmethod
    def _hull_perimeter(P2, P):
        """P2 (n,2) picks the hull order; the length is taken on P (n,2 or n,3)."""
        idx = ConvexHull(P2.detach().cpu().numpy()).vertices
        idx = torch.as_tensor(np.ascontiguousarray(idx), device=P.device, dtype=torch.long)
        Q = P[idx]
        return (Q - torch.roll(Q, 1, 0)).norm(dim=-1).sum()

    def measure(self, rv, heads):
        """rv (B,V,3), heads (B,J,3) in Anny's frame -> {name: (B,) metres}."""
        B = rv.shape[0]
        out = {k: [] for k in GIRTHS}
        for b in range(B):
            for k in ("waist", "hips", "chest"):
                P = rv[b, self.t[k]][:, :2]
                out[k].append(self._hull_perimeter(P, P))
            out["shoulder"].append((heads[b, self.bi["upperarm01.L"]] - heads[b, self.bi["upperarm01.R"]]).norm())
            for k, (_, bone, child) in self.limbs.items():
                a, c = heads[b, bone], heads[b, child]
                ax = (c - a) / (c - a).norm()
                P = rv[b, self.tl[k]] - a
                P = P - (P @ ax)[:, None] * ax
                # any 2D basis of the plane, for the hull order only
                u = torch.linalg.cross(ax, torch.tensor([0.0, 1.0, 0.0], device=P.device, dtype=ax.dtype))
                u = u / u.norm()
                v = torch.linalg.cross(ax, u)
                out[k].append(self._hull_perimeter(torch.stack([P @ u, P @ v], 1), P))
        return {k: torch.stack(v) for k, v in out.items()}


# ---------------------------------------------------------------------------
# targets
# ---------------------------------------------------------------------------
def female_of(rec):
    return str(rec.get("gender") or "")[:1].lower() == "f"


def targets(rec, neutral):
    """Target girths in metres. `neutral` = {"h","bmi",girths...} measured on
    Anny's own neutral body OF THIS PERSON'S AGE AND SEX. (Anchored on one
    25-year-old, a woman of 64 was asked for a young woman's thighs on an old
    frame, and the solver obliged with fat above the knee.)"""
    p = rec["physique"]
    f = 1 if female_of(rec) else 0
    n = neutral
    t = mapping.targets(rec)
    h, kg = t["height_m"], t["mass_kg"]
    bmi = kg / h ** 2
    shape = W_SHAPE.get(p.get("body_shape"), 1.0)
    comp = COMP.get(p.get("body_fat"), 0.0)
    arms = W_ARMS.get(p.get("arms"), 1.0)
    hipw = 1 + HIP_SEX[f] * (W_HIPS.get(p.get("hips"), 1.0) - 1)
    mult = {
        "waist": W_WAIST.get(p.get("waist"), 1.0) * (1 + 0.03 * comp),
        "hips": hipw * (1 + 0.4 * (shape - 1)),
        "chest": W_CHEST.get(p.get("chest"), 1.0) * (1 + 0.6 * (shape - 1)),
        "shoulder": W_SHOULDER.get(p.get("shoulders"), 1.0) * shape,
        "upperarm": arms, "forearm": 1 + 0.7 * (arms - 1),
        "thigh": 1 + 0.15 * (arms - 1) + 0.4 * (hipw - 1),
        "thigh_low": 1 + 0.15 * (arms - 1) + 0.15 * (hipw - 1),
        "calf": 1 + 0.35 * (arms - 1), "neck": 1 + 0.3 * (shape - 1),
    }
    out = {}
    for g in GIRTHS:
        base = n[g] / n["h"] + SLOPE[g][f] * 0.01 * (bmi - n["bmi"]) / H_REF[f]
        out[g] = base * h * mult[g]
    if f and p.get("bust"):
        out["chest"] += BUST_CM.get(p["bust"], 0.0) * 0.01 * h / H_REF[1]
    age = rec["age"] if rec["age"] is not None else 30
    return out, float(np.clip((age - 10) / 7.0, 0.0, 1.0)), h, kg


# ---------------------------------------------------------------------------
# tone
# ---------------------------------------------------------------------------
# The sheet has no muscle value, and the September mapping guessed one from two
# words that landed near the middle for almost everyone: a world of soft people
# (user, 11-11: "everyone in the game looks very soft"). Tone is read from
# everything the sheet and the role DO say, on a baseline that assumes a life
# of physical work.
_TONE_ARMS = {"thin": -0.12, "average": 0.0, "sinewy": 0.12, "thick": 0.04, "brawny": 0.20}
_TONE_FAT = {"gaunt": -0.10, "lean": 0.06, "average": 0.0, "soft": -0.08, "stout-fat": -0.12}
_TONE_CHEST = {"flat": -0.04, "average": 0.0, "deep": 0.05, "barrel": 0.05}
_WORK = ("knight", "marshal", "captain", "guard", "soldier", "man-at-arms", "smith", "mason", "miller",
         "farmer", "sawyer", "thatcher", "fisher", "shepherd", "carter", "tanner", "labour", "huntsman",
         "forester", "groom", "squire")


def tone_of(rec):
    """0 = wasted, 0.5 = ordinary, 1 = an athlete."""
    p = rec["physique"]
    age = rec["age"] if rec["age"] is not None else 30
    traits = set(rec.get("physical_traits") or [])
    roles = " ".join(str(x) for x in (rec.get("roles") or [])).lower()
    work = any(w in roles for w in _WORK)
    t = 0.58
    if rec.get("is_noble") and not work:
        t -= 0.08
    if work:
        t += 0.10
    t += _TONE_ARMS.get(p.get("arms"), 0.0) + _TONE_FAT.get(p.get("body_fat"), 0.0) + _TONE_CHEST.get(p.get("chest"), 0.0)
    if "Strong" in traits:
        t += 0.20
    if "Frail" in traits:
        t -= 0.30
    if age > 60:
        t -= 0.10 * min(1.0, (age - 60) / 15.0)
    return float(np.clip(t, 0.12, 0.96))


# what tone does to Anny, per unit of (tone - 0.5) * 2; (male, female)
_TONE_LOCALS = {"torso-muscle-pectoral-incr": (0.55, 0.20), "torso-muscle-dorsi-incr": (0.55, 0.40),
                "stomach-tone-incr": (0.65, 0.55)}
_TONE_LOCALS_LR = {"upperarm-muscle-incr": (0.50, 0.38), "lowerarm-muscle-incr": (0.42, 0.32),
                   "upperarm-shoulder-muscle-incr": (0.45, 0.28), "upperleg-muscle-incr": (0.48, 0.40),
                   "lowerleg-muscle-incr": (0.48, 0.42)}


# ---------------------------------------------------------------------------
# the solve
# ---------------------------------------------------------------------------
def _fixed(phenos):
    return {k: torch.tensor([p[k] for p in phenos], dtype=torch.float32, device=DEV)
            for k in phenos[0] if k not in ("height", "weight")}


def neutral_measures(ref):
    """Anny's neutral adult man and woman: the anchor for every baseline. Also
    returns the gender-0.5 body the rings are chosen on."""
    def bodies(gender, age):
        one = torch.ones(len(gender), device=DEV)
        kw = dict(gender=gender, age=age, muscle=one * 0.5, weight=one * 0.5, height=one * 0.4,
                  proportions=one * 0.3, cupsize=one * 0.5, firmness=one * 0.5,
                  african=one / 3, asian=one / 3, caucasian=one / 3)
        with torch.no_grad():
            rm = ref.get_rest_model(ref.get_phenotype_blendshape_coefficients(**kw, local_changes={}))
        return rm["rest_vertices"], rm["rest_bone_heads"]

    rv, hd = bodies(torch.tensor([0.5], device=DEV), torch.tensor([2 / 3], device=DEV))
    tape = Tape(ref, rv[0].cpu().numpy(), hd[0].cpu().numpy())

    def neutral_for(gender, age):
        """Per-record anchors: Anny's average body of that sex at that age."""
        rv, hd = bodies(gender, age)
        with torch.no_grad():
            h, m = common.measure_hm(rv, ref.faces.to(DEV))
            ms = tape.measure(rv, hd)
        out = []
        for b in range(len(gender)):
            d = {k: float(ms[k][b]) for k in GIRTHS}
            d["h"], d["bmi"] = float(h[b]), float(m[b] / h[b] ** 2)
            out.append(d)
        return out

    return tape, neutral_for


class Fit2:
    def __init__(self, ref, records, steps=500, verbose=True):
        self.records = records
        B = len(records)
        # A dwarf's stature is far below what Anny's height axis knows: driven
        # there, the whole figure -- skull included -- is crushed (the "alien"
        # head). So a dwarf is solved as a short-legged person at the bottom of
        # the ordinary range and then scaled as a whole to the sheet's height:
        # a small person with a person's head.
        scale = []
        solve_recs = []
        for r in records:
            h = r["physique"]["height_cm"]
            floor = DWARF_FLOOR_CM[1 if female_of(r) else 0]
            if "Dwarf" in (r.get("physical_traits") or []) and h < floor:
                k = h / floor
                ph = dict(r["physique"], height_cm=floor, weight_kg=r["physique"]["weight_kg"] / k ** 3, legs="short")
                solve_recs.append(dict(r, physique=ph))
                scale.append(k)
            else:
                solve_recs.append(r)
                scale.append(1.0)
        self.scale = torch.tensor(scale, dtype=torch.float32, device=DEV)
        records = solve_recs
        self.tape, neutral_for = neutral_measures(ref)
        phenos = [mapping.to_phenotype(r) for r in records]
        tones = []
        for p, r in zip(phenos, records):
            age = r["age"] if r["age"] is not None else 30
            grown = float(np.clip((age - 9) / 7.0, 0.0, 1.0))      # children carry little definition
            t = 0.5 + (tone_of(r) - 0.5) * grown
            tones.append(t)
            p["muscle"] = float(np.clip(0.5 * p["muscle"] + 0.5 * (0.22 + 0.70 * t), 0.0, 1.0))
            p.update(r.get("pheno_override") or {})
        self.tone = tones
        self.fixed = _fixed(phenos)
        self.neutral = neutral_for(self.fixed["gender"], self.fixed["age"])
        # priors: the old tables, as a starting point and a soft anchor only
        pri = []
        for r in records:
            frame, fat = mapping.to_local_changes(r)
            d = dict(frame)
            for k, v in fat.items():
                d[k] = d.get(k, 0.0) + v
            m = (tones[len(pri)] - 0.5) * 2.0
            f = 1 if female_of(r) else 0
            male_real_r = (not female_of(r)) and (not mapping._is_neutral(r))
            for k, v in _TONE_LOCALS.items():
                gain = MALE_PEC_TONE if (k == "torso-muscle-pectoral-incr" and male_real_r) else v[f]
                d[k] = d.get(k, 0.0) + gain * m
            for k, v in _TONE_LOCALS_LR.items():
                for side in ("l", "r"):
                    d[f"{side}-{k}"] = d.get(f"{side}-{k}", 0.0) + v[f] * m
            pri.append(d)
        # Pregnancy (OI-4773): solve her non-pregnant frame first so Adam does not crush
        # measure-waist-circ-incr and weight to fight the bump; apply stomach-pregnant-incr
        # cleanly post-solve below (non-pregnant souls are bit-for-bit unchanged).
        preg_vals = [float(r.get("pregnant") or 0.0) for r in records]
        for d in pri:
            d.pop("stomach-pregnant-incr", None)
        solved = list(SOLVED_G) + [f"{s}-{k}" for k in SOLVED_LR for s in ("l", "r")]
        self.active = [lab for lab in ref.local_change_labels
                       if lab in solved or any(abs(d.get(lab, 0.0)) > 1e-6 for d in pri)]
        self.prior = {lab: torch.tensor([d.get(lab, 0.0) for d in pri], dtype=torch.float32, device=DEV)
                      for lab in self.active}
        tg = [targets(r, n) for r, n in zip(records, self.neutral)]
        self.t_g = {g: torch.tensor([t[0][g] for t in tg], dtype=torch.float32, device=DEV) for g in GIRTHS}
        adult = torch.tensor([t[1] for t in tg], dtype=torch.float32, device=DEV)
        t_h = torch.tensor([t[2] for t in tg], dtype=torch.float32, device=DEV)
        t_m = torch.tensor([t[3] for t in tg], dtype=torch.float32, device=DEV)
        self.t_h, self.t_m = t_h, t_m

        LO, HI = -0.5, 1.5
        inv = lambda v: torch.logit(((v - LO) / (HI - LO)).clamp(.02, .98))
        raw_h = inv(torch.tensor([p["height"] for p in phenos], device=DEV)).requires_grad_(True)
        raw_w = inv(torch.tensor([p["weight"] for p in phenos], device=DEV)).requires_grad_(True)
        sq = lambda t: LO + (HI - LO) * torch.sigmoid(t)
        # one delta per solved control (pairs share theirs)
        keys = list(SOLVED_G) + list(SOLVED_LR)
        delta = {k: torch.zeros(B, device=DEV, requires_grad=True) for k in keys}
        male_real = torch.tensor(
            [not female_of(r) and not mapping._is_neutral(r) for r in records],
            dtype=torch.bool, device=DEV,
        )
        reg_w = {
            k: torch.where(
                male_real,
                torch.full((B,), REG_MALE_TORSO[k], dtype=torch.float32, device=DEV),
                torch.full((B,), REG_HEAVY.get(k, 1.0), dtype=torch.float32, device=DEV),
            ) if k in REG_MALE_TORSO else REG_HEAVY.get(k, 1.0)
            for k in keys
        }

        def locals_of(delta):
            lc = {}
            for lab in self.active:
                stem = lab[2:] if lab[:2] in ("l-", "r-") else lab
                v = self.prior[lab]
                if stem in delta and (lab in SOLVED_G or stem in SOLVED_LR):
                    d_eff = torch.where(male_real, torch.zeros_like(delta[stem]), delta[stem]) \
                        if lab == "measure-bust-circ-incr" else delta[stem]
                    v = v + d_eff
                val = BOUND * torch.tanh(v / BOUND)
                if lab == "torso-scale-depth-incr":
                    val = torch.where(male_real, torch.clamp(val, max=MALE_DEPTH_CAP), val)
                lc[lab] = val
            return lc

        faces = ref.faces.to(DEV)
        opt = torch.optim.Adam([raw_h, raw_w, *delta.values()], lr=0.05)
        t0 = time.perf_counter()
        for step in range(steps):
            opt.zero_grad()
            rm = self._rest(ref, sq(raw_h), sq(raw_w), locals_of(delta))
            h, m = common.measure_hm(rm["rest_vertices"], faces)
            ms = self.tape.measure(rm["rest_vertices"], rm["rest_bone_heads"])
            # the sheet's own numbers come first: at 30 and 6 the girths outvoted them
            # (a man 2.3 cm short and 6.8 kg heavy)
            loss = 400 * ((h - t_h) / t_h) ** 2 + 20 * ((m - t_m) / t_m) ** 2
            for g in GIRTHS:
                loss = loss + 10 * adult * ((ms[g] - self.t_g[g]) / self.t_g[g]) ** 2
            reg = sum(reg_w[k] * (d ** 2) for k, d in delta.items())
            (loss + 0.004 * reg).sum().backward()
            opt.step()
            if verbose and step % 100 == 0:
                print(f"  step {step:3d} loss {float(loss.mean()):.5f}  {time.perf_counter() - t0:.0f}s", flush=True)
        with torch.no_grad():
            self.h_param, self.w_param = sq(raw_h).detach(), sq(raw_w).detach()
            self.locals = {k: v.detach() for k, v in locals_of(delta).items()}
            if any(p > 1e-6 for p in preg_vals) and "stomach-pregnant-incr" in ref.local_change_labels:
                preg_t = torch.tensor(
                    [min(BOUND, max(0.0, p) * PREGNANT_GAIN) for p in preg_vals],
                    dtype=torch.float32, device=DEV,
                )
                if "stomach-pregnant-incr" not in self.active:
                    self.active.append("stomach-pregnant-incr")
                self.prior["stomach-pregnant-incr"] = preg_t
                self.locals["stomach-pregnant-incr"] = preg_t
            rm = self._rest(ref, self.h_param, self.w_param, self.locals)
            self.rest_vertices = rm["rest_vertices"]
            self.heads = rm["rest_bone_heads"]
            self.height_m, self.mass_kg = common.measure_hm(self.rest_vertices, faces)
            self.measured = self.tape.measure(self.rest_vertices, self.heads)
            # everything below is reported and handed on at the SHEET's scale
            k = self.scale
            self.rest_vertices = self.rest_vertices * k[:, None, None]
            self.heads = self.heads * k[:, None, None]
            self.height_m, self.mass_kg = self.height_m * k, self.mass_kg * k ** 3
            self.measured = {g: v * k for g, v in self.measured.items()}
            self.t_g = {g: v * k for g, v in self.t_g.items()}
            self.t_h, self.t_m = self.t_h * k, self.t_m * k ** 3

    def _rest(self, model, hp, wp, lc):
        kw = dict(self.fixed)
        kw["height"], kw["weight"] = hp, wp
        return model.get_rest_model(model.get_phenotype_blendshape_coefficients(**kw, local_changes=lc))

    # --- the interface bodies.py expects of common.Fit, so the September bake
    #     (LOD body, rig, garments) runs on these shapes unchanged
    def rest_model(self, model):
        with torch.no_grad():
            rm = dict(self._rest(model, self.h_param, self.w_param, self.locals))
            k = self.scale.to(rm["rest_vertices"].dtype)
            rm["rest_vertices"] = rm["rest_vertices"] * k[:, None, None]
            rm["rest_bone_heads"] = rm["rest_bone_heads"] * k[:, None, None]
            poses = rm["rest_bone_poses"].clone()
            poses[..., :3, 3] = poses[..., :3, 3] * k[:, None, None]
            rm["rest_bone_poses"] = poses
            return rm

    def rest(self, model):
        return self.rest_model(model)["rest_vertices"]

    def report_rows(self):
        rows = []
        for i, r in enumerate(self.records):
            th, tm = r["physique"]["height_cm"], float(self.t_m[i])
            ah, am = float(self.height_m[i]) * 100, float(self.mass_kg[i])
            rows.append(dict(name=r["name"], age=r["age"], target_cm=th, got_cm=round(ah, 2),
                             d_cm=round(ah - th, 3), target_kg=round(tm, 2), got_kg=round(am, 3),
                             d_kg=round(am - tm, 3), bmi=round(am / (ah / 100) ** 2, 2),
                             h_param=round(float(self.h_param[i]), 3),
                             w_param=round(float(self.w_param[i]), 3),
                             adiposity=None, mass_note=mapping.targets(r)["mass_note"]))
        return rows

    def report(self):
        rows = []
        for i, r in enumerate(self.records):
            row = dict(cid=r["cid"], name=r["name"],
                       cm=[r["physique"]["height_cm"], round(float(self.height_m[i]) * 100, 1)],
                       kg=[round(float(self.t_m[i]), 1), round(float(self.mass_kg[i]), 1)],
                       h_param=round(float(self.h_param[i]), 2), w_param=round(float(self.w_param[i]), 2),
                       tone=round(self.tone[i], 2))
            for g in GIRTHS:
                row[g] = [round(float(self.t_g[g][i]) * 100, 1), round(float(self.measured[g][i]) * 100, 1)]
            row["locals"] = {k: round(float(v[i]), 2) for k, v in self.locals.items()
                             if k in SOLVED_G or k.startswith("l-")}
            rows.append(row)
        return rows


# ---------------------------------------------------------------------------
# who
# ---------------------------------------------------------------------------
def person_record(p):
    return dict(cid=p["cid"], name=p["name"], age=p["age_years"], gender=p["sex"],
                physical_traits=p.get("physical_traits") or [], pregnant=1.0 if p.get("pregnant") else 0.0,
                physique=p["physique"], describe=p.get("describe", ""))


def grid_records():
    """The proportion grid: 3 frames x 3 waist/hip settings, women and men."""
    out = []
    frames = [("thin", 17.0, "gaunt", "slight"), ("average", 22.0, "average", "average"),
              ("heavy", 34.0, "stout-fat", "stout")]
    cols = [("narrow waist, wide hips", "narrow", "wide"), ("average waist and hips", "average", "average"),
            ("thick waist, narrow hips", "thick", "narrow")]
    for sex, h_cm in (("Female", 163), ("Male", 176)):
        for fname, bmi, fat, shape in frames:
            for cname, waist, hips in cols:
                kg = round(bmi * (h_cm / 100) ** 2, 1)
                out.append(dict(
                    cid=f"grid_{sex[0]}_{fname}_{waist}_{hips}", name=f"{sex} {fname}: {cname}",
                    age=30, gender=sex, physical_traits=[], pregnant=0.0,
                    physique=dict(height_cm=h_cm, weight_kg=kg, body_fat=fat, body_shape=shape,
                                  shoulders="average", chest="average", arms="average", waist=waist,
                                  hips=hips, legs="proportionate", feet="average",
                                  bust="modest" if sex == "Female" else None, face_shape="oval")))
    # the tone strip: one man and one woman from frail to strong
    for sex, h_cm, bmi in (("Female", 163, 21.5), ("Male", 176, 23.0)):
        for tname, traits, arms, fat, chest in (("frail", ["Frail"], "thin", "lean", "flat"),
                                               ("ordinary", [], "average", "average", "average"),
                                               ("wiry", [], "sinewy", "lean", "average"),
                                               ("strong", ["Strong"], "brawny", "average", "deep")):
            out.append(dict(
                cid=f"tone_{sex[0]}_{tname}", name=f"{sex} tone: {tname}", age=30, gender=sex,
                physical_traits=traits, pregnant=0.0, roles=["Smith"] if tname == "strong" else [],
                physique=dict(height_cm=h_cm, weight_kg=round(bmi * (h_cm / 100) ** 2 * (1.06 if tname == "strong" else 1.0), 1),
                              body_fat=fat, body_shape="average", shoulders="broad" if tname == "strong" else "average",
                              chest=chest, arms=arms, waist="average", hips="average", legs="proportionate",
                              feet="average", bust="modest" if sex == "Female" else None, face_shape="oval")))
    return out


def main():
    people = json.loads((HERE / "people_raw.json").read_text(encoding="utf-8"))
    records = [person_record(p) for p in people] + grid_records()
    ref = common.build_model(common.REF_TOPOLOGY)
    t = time.perf_counter()
    fit = Fit2(ref, records)
    print(f"solved {len(records)} bodies in {time.perf_counter() - t:.0f}s")
    rows = fit.report()
    (OUT / "report.json").write_text(json.dumps({"neutral": fit.neutral, "rows": rows}, indent=1,
                                                ensure_ascii=False), encoding="utf-8")
    RV = common.to_gltf(fit.rest_vertices.cpu().numpy())
    RV[:, :, 1] -= RV[:, :, 1].min(axis=1, keepdims=True)
    np.savez_compressed(OUT / "fit.npz", cids=np.array([r["cid"] for r in records]),
                        V=RV.astype(np.float32), F=ref.faces.cpu().numpy(),
                        heads=common.to_gltf(fit.heads.cpu().numpy()).astype(np.float32))
    print(f"{'name':34s} {'cm':>11s} {'kg':>11s} " + " ".join(f"{g[:8]:>11s}" for g in GIRTHS))
    for r in rows:
        print(f"{r['name'][:34]:34s} {r['cm'][0]:5.0f}/{r['cm'][1]:5.1f} {r['kg'][0]:5.1f}/{r['kg'][1]:5.1f} "
              + " ".join(f"{r[g][0]:5.1f}/{r[g][1]:5.1f}" for g in GIRTHS))


if __name__ == "__main__":
    main()
