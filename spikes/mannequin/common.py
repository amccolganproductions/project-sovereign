"""Shared plumbing for the mannequin BAKE lane: paths, the reduced rig, the Anny
models, the height/mass solve (ported from spikes/anny/run_experiment.py on branch
worktree-anny-spike) and the Anny -> glTF frame change.

Nothing here touches the game. Run with the OUT-OF-REPO venv:
    C:\\Users\\afoot\\Documents\\sovereign-envs\\anny\\Scripts\\python.exe
"""
from __future__ import annotations

import json
import os
import pathlib

# env first; else the out-of-repo envs folder beside the repo (never one PC's own path)
os.environ.setdefault("ANNY_CACHE_DIR", str(
    pathlib.Path(__file__).resolve().parents[3] / "sovereign-envs" / "anny-cache"))

import numpy as np
import torch

HERE = pathlib.Path(__file__).resolve().parent
# MANNEQUIN_OUT: bake into another folder (ship/bake_ship.py sets it to
# out/ship_bake for the ship mesh). Unset = out/, the September bake.
OUT = pathlib.Path(os.environ["MANNEQUIN_OUT"]) if os.environ.get("MANNEQUIN_OUT") else HERE / "out"
PREVIEW = OUT / "preview"
OUT.mkdir(parents=True, exist_ok=True)
PREVIEW.mkdir(exist_ok=True)

import sys
sys.path.insert(0, str(HERE))
import mapping  # noqa: E402  (ported unchanged from spikes/anny/mapping.py)

DEV = "cuda" if torch.cuda.is_available() else "cpu"
BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe"

REF_TOPOLOGY = "anny"                  # full MakeHuman mesh: solve + segmentation live here
LOD_TOPOLOGY = "notoes_collapse10pc"   # 1,229 v / 2,454 t -- what ships


# ---------------------------------------------------------------------------
# The reduced rig.
#
# Anny 0.6's default "anny" rig has 104 bones. Every bone NOT listed here is
# removed with RigConfig.bones_to_remove, which re-parents children to the
# nearest retained ancestor and hands that ancestor all of its skin weight
# (anny/models/full_model.py::_filter_rig). The retained bones keep Anny's
# cached, shape-stable orientation data -- it is selected BY LABEL
# (model_transforms.apply_anny_cached_orientation), so a subset works.
#
# (anny label, contract name). Parent-before-child order. What folds into each:
#   hips        <- pelvis.L/.R
#   spine_lower <- spine04         spine_mid <- spine02 (+ breast.L/.R)
#   neck        <- neck02, neck03  head      <- eyes, jaw, tongue, facial bones
#   clavicle.X  <- shoulder01.X    upperarm  <- upperarm02 (twist)
#   forearm     <- lowerarm02      hand      <- every finger + metacarpal bone
#   thigh       <- upperleg02      shin      <- lowerleg02
#   foot        <- every toe bone
# ---------------------------------------------------------------------------
JOINTS = [
    ("root", "hips"),
    ("spine05", "spine_lower"),
    ("spine03", "spine_mid"),
    ("spine01", "chest"),
    ("neck01", "neck"),
    ("head", "head"),
    ("clavicle.L", "clavicle.L"),
    ("upperarm01.L", "upperarm.L"),
    ("lowerarm01.L", "forearm.L"),
    ("wrist.L", "hand.L"),
    ("clavicle.R", "clavicle.R"),
    ("upperarm01.R", "upperarm.R"),
    ("lowerarm01.R", "forearm.R"),
    ("wrist.R", "hand.R"),
    ("upperleg01.L", "thigh.L"),
    ("lowerleg01.L", "shin.L"),
    ("foot.L", "foot.L"),
    ("upperleg01.R", "thigh.R"),
    ("lowerleg01.R", "shin.R"),
    ("foot.R", "foot.R"),
]
ANNY_TO_NAME = dict(JOINTS)


def _all_makehuman_bones():
    import anny as _a
    p = pathlib.Path(_a.__file__).parent / "data/mpfb2/rigs/standard/rig.default.json"
    return list(json.loads(p.read_text()).keys())


def rig_config():
    from anny.models.model_data import RigConfig
    keep = {a for a, _ in JOINTS}
    remove = frozenset(b for b in _all_makehuman_bones() if b not in keep)
    return RigConfig(base_rig="anny", bone_orientation="cached",
                     root_identity_orientation=False, bones_to_remove=remove)


def build_model(topology):
    import anny
    return anny.Anny(rig=rig_config(), topology=topology, phenotypes="all",
                     extrapolate_phenotypes=True,
                     local_changes=mapping.LOCAL_LABELS).to(DEV)


# ---------------------------------------------------------------------------
# Anny (Z-up, metres, faces -Y) -> glTF (Y-up, metres, faces +Z), right-handed
# both sides: (x, y, z) -> (x, z, -y). det = +1, so no mirror; Anny's .L side
# stays at +X, which is the figure's own left when it faces +Z.
# ---------------------------------------------------------------------------
C = np.array([[1.0, 0.0, 0.0],
              [0.0, 0.0, 1.0],
              [0.0, -1.0, 0.0]])


def to_gltf(p):
    return np.asarray(p, dtype=np.float64) @ C.T


# ---------------------------------------------------------------------------
# The height/mass solve -- ported from run_experiment.py, same three levers
# (height, weight, adiposity direction), same weighting (height 3x mass),
# same bounds ([-0.5, 1.5] soft box, adiposity [-0.9, 1.1]).
# ---------------------------------------------------------------------------
def measure_hm(rv, faces):
    """Stature (m) and mass (kg) off rest vertices. Z is up in Anny."""
    height = rv[..., 2].max(dim=1)[0] - rv[..., 2].min(dim=1)[0]
    v0, v1, v2 = rv[:, faces[:, 0]], rv[:, faces[:, 1]], rv[:, faces[:, 2]]
    vol = ((torch.cross(v0, v1, dim=-1) * v2).sum(-1) / 6.0).sum(-1).abs()
    return height, vol * 980.0          # Anny's own density constant


class Fit:
    """Holds the solved parameters of a batch of records and evaluates any
    model (reference or LOD) with them."""

    def __init__(self, ref, records, steps=400, verbose=True):
        self.records = records
        B = len(records)
        phenos = [mapping.to_phenotype(r) for r in records]
        for p, r in zip(phenos, records):
            # e.g. the neutral garment-authoring body: gender 0.5, which the
            # sheet vocabulary cannot say
            p.update(r.get("pheno_override") or {})
        split = [mapping.to_local_changes(r) for r in records]
        frames = [s[0] for s in split]
        fats = [s[1] for s in split]
        self.targets = [mapping.targets(r) for r in records]
        self.phenos = phenos
        self.fixed = {k: torch.tensor([p[k] for p in phenos], dtype=torch.float32, device=DEV)
                      for k in phenos[0] if k not in ("height", "weight")}

        def col(dicts, lab):
            return torch.tensor([d.get(lab, 0.0) for d in dicts], dtype=torch.float32, device=DEV)

        self.active = [lab for lab in ref.local_change_labels
                       if any(abs(d.get(lab, 0.0)) > 1e-6 for d in frames + fats)
                       or lab in mapping.FAT_DIRECTION]
        self.frame_t = {lab: col(frames, lab) for lab in self.active}
        self.fat_t = {lab: col(fats, lab) for lab in self.active}
        self.dir_t = {lab: torch.full((B,), mapping.FAT_DIRECTION.get(lab, 0.0), device=DEV)
                      for lab in self.active}
        ref_tri = ref.faces.to(DEV)
        t_h = torch.tensor([t["height_m"] for t in self.targets], dtype=torch.float32, device=DEV)
        t_m = torch.tensor([t["mass_kg"] for t in self.targets], dtype=torch.float32, device=DEV)

        LO, HI = -0.5, 1.5
        FLO, FHI = -0.9, 1.1
        inv = lambda v: torch.logit(((v - LO) / (HI - LO)).clamp(.02, .98))
        raw_h = inv(torch.tensor([p["height"] for p in phenos], device=DEV)).requires_grad_(True)
        raw_w = inv(torch.tensor([p["weight"] for p in phenos], device=DEV)).requires_grad_(True)
        raw_f = torch.zeros(B, device=DEV, requires_grad=True)
        squash = lambda t: LO + (HI - LO) * torch.sigmoid(t)
        fsq = lambda t: FLO + (FHI - FLO) * torch.sigmoid(t)
        opt = torch.optim.Adam([raw_h, raw_w, raw_f], lr=0.08)
        W_H, W_M = 3.0, 1.0
        for _ in range(steps):
            opt.zero_grad()
            h, m = measure_hm(self.rest(ref, squash(raw_h), squash(raw_w), fsq(raw_f)), ref_tri)
            (W_H * ((h - t_h) / t_h) ** 2 + W_M * ((m - t_m) / t_m) ** 2).sum().backward()
            opt.step()
        with torch.no_grad():
            self.h_param, self.w_param, self.f_param = squash(raw_h), squash(raw_w), fsq(raw_f)
            self.height_m, self.mass_kg = measure_hm(
                self.rest(ref, self.h_param, self.w_param, self.f_param), ref_tri)
        self.t_h, self.t_m = t_h, t_m

    def coeffs(self, model, hp=None, wp=None, fs=None):
        hp = self.h_param if hp is None else hp
        wp = self.w_param if wp is None else wp
        fs = self.f_param if fs is None else fs
        kw = dict(self.fixed)
        kw["height"] = hp
        kw["weight"] = wp
        lc = {lab: self.frame_t[lab] + self.fat_t[lab] + fs * self.dir_t[lab] for lab in self.active}
        return model.get_phenotype_blendshape_coefficients(**kw, local_changes=lc)

    def rest(self, model, hp=None, wp=None, fs=None):
        return model.get_rest_model(self.coeffs(model, hp, wp, fs))["rest_vertices"]

    def rest_model(self, model):
        with torch.no_grad():
            return model.get_rest_model(self.coeffs(model))

    def report_rows(self):
        rows = []
        for i, r in enumerate(self.records):
            th = r["physique"]["height_cm"]
            tm = self.targets[i]["mass_kg"]
            ah = float(self.height_m[i]) * 100
            am = float(self.mass_kg[i])
            rows.append(dict(name=r["name"], age=r["age"], target_cm=th, got_cm=round(ah, 2),
                             d_cm=round(ah - th, 3), target_kg=tm, got_kg=round(am, 3),
                             d_kg=round(am - tm, 3), bmi=round(am / (ah / 100) ** 2, 2),
                             h_param=round(float(self.h_param[i]), 3),
                             w_param=round(float(self.w_param[i]), 3),
                             adiposity=round(float(self.f_param[i]), 3),
                             mass_note=self.targets[i]["mass_note"]))
        return rows


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3 - 2 * t)
