"""Where are the landmarks? Torso hull-perimeter / width / depth against height
for a neutral male and female, plus the bone heads, on the full mesh."""
import sys
import pathlib

import numpy as np
import torch
from scipy.spatial import ConvexHull

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import common  # noqa: E402

ref = common.build_model(common.REF_TOPOLOGY)
print("verts", ref.template_vertices.shape, "faces", ref.faces.shape)
print("bones", ref.bone_labels)
labels = ref.bone_labels
vbi = ref.vertex_bone_indices.cpu().numpy()
vbw = ref.vertex_bone_weights.cpu().numpy()
nV = vbi.shape[0]
dense = np.zeros((nV, len(labels)))
np.add.at(dense, (np.repeat(np.arange(nV), vbi.shape[1]), vbi.ravel()), vbw.ravel())
dom = dense.argmax(1)
for i, l in enumerate(labels):
    print(f"  {l:14s} dominant verts {int((dom == i).sum())}")
TORSO = [labels.index(x) for x in ("root", "spine05", "spine03", "spine01")]
torso_w = dense[:, TORSO].sum(1)

B = 2
kw = dict(gender=torch.tensor([0.0, 1.0]), age=torch.tensor([2 / 3, 2 / 3]),
          muscle=torch.tensor([0.5, 0.5]), weight=torch.tensor([0.5, 0.5]),
          height=torch.tensor([0.4, 0.4]), proportions=torch.tensor([0.3, 0.3]),
          cupsize=torch.tensor([0.5, 0.5]), firmness=torch.tensor([0.5, 0.5]),
          african=torch.tensor([1 / 3] * 2), asian=torch.tensor([1 / 3] * 2),
          caucasian=torch.tensor([1 / 3] * 2))
kw = {k: v.to(common.DEV) for k, v in kw.items()}
with torch.no_grad():
    co = ref.get_phenotype_blendshape_coefficients(**kw, local_changes={})
    rm = ref.get_rest_model(co)
RV = rm["rest_vertices"].cpu().numpy()
H = rm["rest_bone_heads"].cpu().numpy()
print("rest model keys", list(rm.keys()))
h, m = common.measure_hm(rm["rest_vertices"], ref.faces.to(common.DEV))
for b, name in enumerate(("male", "female")):
    V = RV[b]
    z0 = V[:, 2].min()
    print(f"\n== {name}: height {float(h[b]):.3f} m mass {float(m[b]):.1f} kg; x range {V[:,0].min():.3f}..{V[:,0].max():.3f}")
    for i, l in enumerate(labels):
        p = H[b, i]
        print(f"  bone {l:14s} x {p[0]:+.3f} y {p[1]:+.3f} z {p[2]-z0:.3f}")
    print("  z     n   perim  width depth   (torso-weighted verts, 1.5 cm band)")
    for z in np.arange(0.70, 1.50, 0.02):
        sel = (np.abs(V[:, 2] - z0 - z) < 0.015) & (torch_w := torso_w > 0.5)
        if sel.sum() < 8:
            continue
        P = V[sel][:, :2]
        hull = ConvexHull(P)
        print(f"  {z:.2f} {int(sel.sum()):4d} {hull.area*100:6.1f} {np.ptp(P[:,0])*100:5.1f} {np.ptp(P[:,1])*100:5.1f}")
