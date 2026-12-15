"""The Python reference for the studio model: Anny 0.6 itself, on the hybrid
mesh (hybrid.py), with the face operators (face_ops.py), in the contract's
frame. The exporter writes what this evaluates; the parity test compares the
browser module against it.

    person = {"gender": g, "age": a}      Anny's own parameters
    pheno  = {"muscle", "weight", "height", "proportions", "cupsize", "firmness"}
    local  = {anny local label: signed value}   (both sides of a pair given)
"""
from __future__ import annotations

import numpy as np
import torch

import face_ops
import hybrid
from common import C, JOINTS

PHENO_KEYS = ["muscle", "weight", "height", "proportions", "cupsize", "firmness"]
RACE = 1.0 / 3.0            # no race field exists in the sheet; the spike keeps the mixture neutral


class Reference:
    def __init__(self):
        self.ref, self.lod = hybrid.load_models()
        assert self.ref.local_change_labels == self.lod.local_change_labels
        assert torch.equal(self.ref.stacked_phenotype_blend_shapes_mask.cpu(),
                           self.lod.stacked_phenotype_blend_shapes_mask.cpu())
        self.labels = list(self.lod.local_change_labels)
        self.topo = hybrid.build_topology()
        self.faces = self.topo["faces"]
        self.nb = self.topo["n_body"]
        self.lod_index = self.topo["lod_index"]
        self.head_tri = self.topo["head_tri"]
        self.head_bary = self.topo["head_bary"]
        mags = hybrid.target_magnitudes(self.ref, ["ear", "eye", "eyebrows", "nose", "mouth"])
        self.head_mags = {k: (self.head_bary * m[self.head_tri]).sum(axis=1) for k, m in mags.items()}
        self.ops, self.regions = face_ops.build_ops(self.topo, self.head_mags)
        labels = self.lod.bone_labels
        self.bone_order = [labels.index(a) for a, _ in JOINTS]
        self.i_hips = labels.index("root")

    # --- Anny -------------------------------------------------------------
    def coeffs(self, person, pheno=None, local=None):
        pheno = pheno or {}
        kw = {k: float(pheno.get(k, 0.5)) for k in PHENO_KEYS}
        with torch.no_grad():
            return self.lod.get_phenotype_blendshape_coefficients(
                gender=float(person["gender"]), age=float(person["age"]), **kw,
                african=RACE, asian=RACE, caucasian=RACE,
                local_changes={k: float(v) for k, v in (local or {}).items()})

    def rest_anny(self, c):
        """Hybrid rest vertices in Anny's frame (float64)."""
        with torch.no_grad():
            lv = self.lod.get_rest_vertices(c)[0].double().cpu().numpy()
            rv = self.ref.get_rest_vertices(c)[0].double().cpu().numpy()
        head = (self.head_bary[:, :, None] * rv[self.head_tri]).sum(axis=1)
        return np.vstack([lv[self.lod_index], head])

    def joints_anny(self, c):
        from anny.skinning.skinning import apply_linear_blendshape
        with torch.no_grad():
            h = apply_linear_blendshape(self.lod.template_bone_heads, self.lod.bone_heads_blendshapes, c)
        return h[0].double().cpu().numpy()

    # --- contract frame -----------------------------------------------------
    def to_contract(self, Va, J, face=None):
        """Anny frame -> glTF (Y-up, +Z forward), face operator applied, feet on
        y = 0, the hips joint on x = z = 0. Returns (V, joints in GLB order 1..20)."""
        if face is not None:
            Va = self.ops[face] @ Va
        V = Va @ C.T
        Jg = J @ C.T
        hips = Jg[self.i_hips]
        off = np.array([-hips[0], -V[:, 1].min(), -hips[2]])
        return V + off, Jg[self.bone_order] + off

    def build(self, person, pheno=None, local=None, face="blank"):
        c = self.coeffs(person, pheno, local)
        return self.to_contract(self.rest_anny(c), self.joints_anny(c), face)


def age_param(years):
    import mapping
    return mapping.age_param(years)
