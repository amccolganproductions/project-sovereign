"""Diagnostics: where the sharp edges and flipped faces of the ship mesh are."""
import pathlib, sys
import numpy as np
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import apply as ship
import build_ship as bs

z = np.load(bs.FIT_PATH)
cids = [str(c) for c in z["cids"]]
F = ship.FACES
which = sys.argv[1:] or ["neutral"]
for w in which:
    if w == "neutral":
        V = ship.TEMPLATE
        N = None
    else:
        V, N = ship.ship_body(z["V"][cids.index(w)].astype(np.float64))
    d, e = bs.edge_dihedrals(V, F)
    cls = ship.DENSITY_CLASS
    print(w, "edges > 90:", (d > 90).sum(), " > 60:", (d > 60).sum())
    for k in np.unique(cls[e[d > 60][:, 0]]):
        m = cls[e[d > 60][:, 0]] == k
        print(f"   {ship.CLASS_NAMES[k]:10s} >60: {m.sum():4d}  >90: {((d > 90) & (cls[e[:, 0]] == k)).sum():4d}   max {d[d > 60][m].max():.0f}")
    if N is not None:
        fn = bs.face_normals(V, F)
        nf = N[F].mean(axis=1)
        nf /= np.linalg.norm(nf, axis=1, keepdims=True)
        fl = (fn * nf).sum(1) < 0
        for k in np.unique(cls[F[fl, 0]]):
            print(f"   flipped in {ship.CLASS_NAMES[k]}: {(cls[F[fl, 0]] == k).sum()}")
        top = np.argsort(d)[-5:]
        for t in top:
            print("   sharp edge at", V[e[t, 0]].round(3), ship.CLASS_NAMES[cls[e[t, 0]]], round(float(d[t]), 1))
