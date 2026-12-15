"""Diagnostics: where the ship mesh self-intersects on a body, by density class."""
import pathlib, sys
import numpy as np
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import apply as ship
import build_ship as bs

z = np.load(bs.FIT_PATH)
cids = [str(c) for c in z["cids"]]
for w in sys.argv[1:]:
    V, _ = ship.ship_body(z["V"][cids.index(w)].astype(np.float64))
    X = bs.self_intersections(V, ship.FACES)
    h = V[:, 1].max()
    print(w, len(X), "crossing pairs")
    for a, b in X[:40]:
        ca, cb = ship.DENSITY_CLASS[ship.FACES[a, 0]], ship.DENSITY_CLASS[ship.FACES[b, 0]]
        p = V[ship.FACES[a]].mean(0)
        print(f"   {ship.CLASS_NAMES[ca]:9s} x {ship.CLASS_NAMES[cb]:9s} at {np.round(p, 3)}  (height frac {p[1] / h:.2f})")
