"""Which step of the fit puts the space between cloth and skin?

    python fitstudio/stages.py <cid|name-start> <outfit> [knob=value ...]

Dresses one studio body in one outfit and prints, for every cut garment,
the cloth's distance off the skin after EACH step of the fit, on three
kinds of surface: where the skin faces UP (shoulder tops, upper chest: the
body carries the cloth there), where it faces OUT (flanks, chest front,
round the arm) and where it faces DOWN (under a bust or belly, the under
side of an arm). Median / 90th percentile, mm. Knobs are applied to every
garment and every build (garments/tune.py).
"""
from __future__ import annotations

import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ship"))
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

import server  # noqa: E402
from garments import REGISTRY, base, tune  # noqa: E402
from garments import fit as gfit  # noqa: E402
from garments import wkit  # noqa: E402

LOG = []
CUR = {}


def measure(P, b, body):
    n = (b["bary"][:, :, None] * body.N[b["tri"]]).sum(1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    surf = np.asarray(b["mode"]) == 0
    used = np.zeros(len(P), bool)
    used[np.asarray(b["faces"]).ravel()] = True
    _, _, _, d = base.closest_points(P, body.V, body.F)
    out = []
    y0, y1 = body.y_hip, float(body.joint("neck")[1])
    yw, yc = y0 + 0.36 * (y1 - y0), y0 + 0.70 * (y1 - y0)
    arm = (b["weights"] * np.isin(b["joints"], [body.J[j] for j in server.ARMS])).sum(1) > 0.3
    band = lambda y: (np.abs(P[:, 1] - y) < 0.05) & ~arm
    sets = (n[:, 1] > 0.55, np.abs(n[:, 1]) <= 0.55,
            band(yc) & (n[:, 2] > 0.5), band(yc) & (n[:, 2] < -0.5),
            band(yw) & (n[:, 2] > 0.5), band(yw) & (n[:, 2] < -0.5), band(yw) & (np.abs(n[:, 0]) > 0.6))
    for m in sets:
        m = m & surf & used
        out.append((np.median(d[m]) * 1000, np.percentile(d[m], 90) * 1000) if m.sum() > 5 else (np.nan, np.nan))
    # skin standing THROUGH the cloth: body vertices outside it (by its own
    # normal at the nearest point), within 2 cm, 1.5 cm clear of its openings
    F = np.asarray(b["faces"])
    f, bc, q, dd = base.closest_points(body.V, P, F)
    Ng = base.vertex_normals(P, F)
    ng = (bc[:, :, None] * Ng[F[f]]).sum(1)
    sd = ((body.V - q) * ng).sum(1)
    bq = (bc * gfit._boundary_distance(P, F)[F[f]]).sum(1)
    through = (sd > 0.0005) & (dd < 0.02) & (bq > 0.015)
    out.append((float(through.sum()), float(sd[through].max() * 1000) if through.any() else 0.0))
    return out


def wrap(mod, name, label=None):
    f = getattr(mod, name)

    def g(P, b, body, *a, **k):
        Q = f(P, b, body, *a, **k)
        if b["meta"].get("slot") in tune.EASE_SLOTS and CUR.get("on"):
            LOG.append((b["meta"]["id"], label or name, measure(Q, b, body)))
        return Q
    setattr(mod, name, g)


def main():
    st = server.Studio()
    working = None
    if sys.argv[1] == "--working":                     # the studio's reported working set (optionally a file)
        import json
        f = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else server.STUDIO_BAKE / "working.json"
        working = json.loads(f.read_text(encoding="utf-8"))
        who, outfit, vals = working["cid"], working["outfit"], {}
    else:
        who, outfit = sys.argv[1], sys.argv[2]
        vals = {k: float(v) for k, v in (a.split("=") for a in sys.argv[3:])}
    p = next(x for x in st.people if x["cid"] == who or x["name"].lower().startswith(who.lower()))
    body, _ = st.where[p["cid"]]

    ab = base.apply_binding

    def apply_binding(b, body_, neutral):
        P = ab(b, body_, neutral)
        if "meta" in b and b["meta"].get("slot") in tune.EASE_SLOTS and CUR.get("on") and hasattr(body_, "dense"):
            LOG.append((b["meta"]["id"], "apply_binding (+cut)", measure(P, b, body_)))
        return P
    base.apply_binding = apply_binding
    tn = gfit.tension

    def tension(P, b, *a, **k):
        Q = tn(P, b, *a, **k)
        if k.get("body") is not None and b["meta"].get("slot") in tune.EASE_SLOTS and CUR.get("on"):
            LOG.append((b["meta"]["id"], "tension (bridges)", measure(Q, b, k["body"])))
        return Q
    gfit.tension = tension
    for n in ("hang", "shoulder_rest", "sleeve_fall", "shoulder_point", "skin_clear",
              "arm_wall", "seam_final"):
        wrap(gfit, n)
    wrap(wkit, "hang_torso")
    for gid, mod in REGISTRY.items():
        for hook in ("post_fit", "fit_over"):
            if hasattr(mod, hook) and getattr(mod, "SLOT", None) in tune.EASE_SLOTS:
                f = getattr(mod, hook)

                def g(P, b, body_, *a, _f=f, _h=hook, **k):
                    Q = _f(P, b, body_, *a, **k)
                    if CUR.get("on"):
                        LOG.append((b["meta"]["id"], f"module {_h} (whole)", measure(Q, b, body_)))
                    return Q
                setattr(mod, hook, g)
    CUR["on"] = True
    res = st.dress(p["cid"], outfit, working["tweaks"] if working else ({"*": {"*": vals}} if vals else {}), hair=False)
    print(f"\n{p['name']} in {outfit}, tweaks {vals or 'none'}: girth {res['tape']}")
    print(f"{'garment':14s} {'after step':24s} {'faces UP':>12s} {'faces OUT':>12s} {'chest FRONT':>12s} {'chest BACK':>12s} {'waist FRONT':>12s} {'waist BACK':>12s} {'waist SIDE':>12s} {'SKIN THROUGH n/max mm':>22s}  (median/p90 mm)")
    last = None
    for gid, step, m in LOG:
        if gid != last:
            print()
            last = gid
        print(f"{gid:14s} {step:24s} " + " ".join(f"{a:5.0f}/{c:4.0f}  " for a, c in m))
    print()
    for g in res["garments"]:
        if g.get("space_mm"):
            print(g["id"], g["space_mm"])


if __name__ == "__main__":
    main()
