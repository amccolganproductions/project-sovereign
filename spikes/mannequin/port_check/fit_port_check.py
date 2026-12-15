"""Prove the port: re-run the August spike's height/mass solve on its own 24
bodies (20 Deepford souls + 4 synthetic extremes) under Anny 0.6, and report
the error. The spike (Anny 0.5) reported 0.00 cm / 0.00 kg abs-mean.

    python port_check/fit_port_check.py
"""
import json, pathlib, sys, time
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import numpy as np
import common
from demo_bodies import DEMOS

chars = json.loads((HERE / "spike_chars.json").read_text(encoding="utf-8"))
n_real = len(chars)
recs = chars + DEMOS
t = time.perf_counter()
ref = common.build_model(common.REF_TOPOLOGY)
print(f"reference model: {ref.template_vertices.shape[0]} v, {ref.faces.shape[0]} t, "
      f"{len(ref.bone_labels)} bones, {len(ref.local_change_labels)} local controls "
      f"({time.perf_counter()-t:.1f}s)")
t = time.perf_counter()
fit = common.Fit(ref, recs)
print(f"solve: {len(recs)} bodies x 400 steps in {time.perf_counter()-t:.1f}s\n")
rows = fit.report_rows()
print(f"{'name':26s} {'age':>4s} {'tgt cm':>7s} {'got cm':>8s} {'d cm':>7s} {'tgt kg':>7s} {'got kg':>8s} {'d kg':>7s} {'BMI':>5s}")
for i, r in enumerate(rows):
    if i == n_real:
        print("-- synthetic extremes " + "-" * 60)
    print(f"{r['name'][:26]:26s} {str(r['age']):>4s} {r['target_cm']:7.1f} {r['got_cm']:8.2f} {r['d_cm']:+7.3f} "
          f"{r['target_kg']:7.2f} {r['got_kg']:8.3f} {r['d_kg']:+7.3f} {r['bmi']:5.1f}  "
          f"h={r['h_param']:+.2f} w={r['w_param']:+.2f} fat={r['adiposity']:+.2f}")
dh = np.array([r["d_cm"] for r in rows]); dm = np.array([r["d_kg"] for r in rows])
summary = dict(bodies=len(rows),
               height_abs_mean_cm=float(np.abs(dh).mean()), height_abs_max_cm=float(np.abs(dh).max()),
               mass_abs_mean_kg=float(np.abs(dm).mean()), mass_abs_max_kg=float(np.abs(dm).max()))
print("\n", json.dumps(summary, indent=1))
(common.OUT / "port_check.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1))
