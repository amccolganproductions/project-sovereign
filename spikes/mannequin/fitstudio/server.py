"""The Fit Studio's dresser: the REAL fit pipeline behind a small local server.

    python fitstudio/server.py [--port 5193]

(Anny venv, from spikes/mannequin/. fitstudio/serve.mjs starts this and the
page together; you rarely run it by hand.)

The studio page sends a body, an outfit and a set of tweaks (garments/
tune.py); this dresses that one figure exactly as the bake does
(ship/dress_wardrobe.assemble) and hands back the GLB with some tape
measures. Nothing is written into out/ship_bake or out/ship_wardrobe; the
only file it ever writes is spikes/mannequin/fit_tweaks.json, on Save.

    GET  /fit/state              people, outfits, knobs, poses, the saved tweaks
    POST /fit/dress              {cid, outfit, tweaks, hair} -> {id, ms, garments, tape, counts}
    GET  /fit/glb/<id>.glb       the dressed figure
    POST /fit/save               {tweaks} -> writes fit_tweaks.json

Bodies: the eight sample souls and the neutral (out/ship_bake/), plus the 30
sample people and the body-type grid when fitstudio/bake_people.py has been
run (out/studio_bake/).
"""
from __future__ import annotations

import atexit
import json
import pathlib
import shutil
import sys
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE / "ship"))

import numpy as np  # noqa: E402

import dress_wardrobe as dw  # noqa: E402  (sets MANNEQUIN_OUT to the ship bake)
from garments import base, coverkit, tune  # noqa: E402

STUDIO_BAKE = SPIKE / "out" / "studio_bake"
LOCK = threading.Lock()
GLBS: dict = {}          # id -> bytes (the last few)
KEEP = 16
TMP = pathlib.Path(tempfile.mkdtemp(prefix="fitstudio_"))
atexit.register(shutil.rmtree, TMP, ignore_errors=True)      # nothing of a session is left on disk


# ---------------------------------------------------------------------------
# bodies
# ---------------------------------------------------------------------------
def _words(ph):
    return {k: ph.get(k) for k in ("body_fat", "body_shape", "shoulders", "chest", "arms", "waist", "hips", "bust")}


def load_people():
    """-> ({cid: (Body, bake_dir)}, [person info], neutral Body, {cid: soul record})."""
    bodies, souls = dw.load()
    neutral = bodies["neutral"]
    neutral.bmi = tune.NEUTRAL_BMI
    where = {c: (b, dw.BAKE) for c, b in bodies.items()}
    people, recs = [], {}
    for s in souls:
        ph = s.get("physique") or {}
        recs[s["cid"]] = s
        people.append({
            "cid": s["cid"], "name": s["name"], "category": "neutral" if s["cid"] == "neutral" else "soul",
            "sex": "f" if str(s.get("gender", "")).lower().startswith("f") else "m",
            "age": s.get("age"), "height_cm": ph.get("height_cm"), "weight_kg": ph.get("weight_kg"),
            "bmi": round(float((s.get("fit") or {}).get("bmi") or tune.NEUTRAL_BMI), 1),
            "traits": s.get("physical_traits") or [], "pregnant": bool(s.get("pregnant")),
            "words": _words(ph), "describe": s.get("why", ""), "complexion": ph.get("complexion"),
            "own_outfit": s["cid"] != "neutral",
        })
    if (STUDIO_BAKE / "bodies_cache.npz").exists() and (STUDIO_BAKE / "people.json").exists():
        cache = np.load(STUDIO_BAKE / "bodies_cache.npz")
        extra = json.loads((STUDIO_BAKE / "people.json").read_text(encoding="utf-8"))
        idx = {str(c): i for i, c in enumerate(cache["cids"])}
        for p in extra:
            if p["cid"] in where or p["cid"] not in idx:
                continue
            b = base.Body(cache, idx[p["cid"]])
            b.bmi = float(p["bmi"])
            where[p["cid"]] = (b, STUDIO_BAKE)
            people.append(dict(p, own_outfit=False))
    for p in people:
        p["build"] = tune.build_of(p["bmi"])
    return where, people, neutral, recs


# ---------------------------------------------------------------------------
# outfits: named sets any body can try on
# ---------------------------------------------------------------------------
def outfits():
    I = dw.item
    hose, shoes = I("hose", "russet"), I("shoes", "walnut brown")
    boots = I("boots", "tawny", len="calf")
    cote = I("cote", "madder red", len="knee", sleeve="tight")
    coteh = I("cotehardie", "azure", "wool", len="knee", slot="body")
    mail = I("hauberk", "undyed grey", "mail", sleeve="tight")
    belt = I("buckle_belt", "leather", "leather", params={"at": "waist"}, trim="brass")
    O = [
        ("shirt_overtunic", "Shirt and overtunic, belted (Thorstein's)", dw.outfit(dw.THORSTEIN)),
        ("shirt", "Shirt alone", [hose, shoes, I("shirt", "bleached linen", "linen")]),
        ("overtunic", "Overtunic over a shirt, unbelted",
         [hose, shoes, I("shirt", "bleached linen", "linen"), I("overtunic", "woad blue", "wool", params={"len": "knee"})]),
        ("placket_tunic", "Placket tunic, belted (Vali's)", dw.outfit(dw.VALI)),
        ("cote", "Cote, tight sleeves", [hose, shoes, cote]),
        ("cote_belted", "Cote, belted", [hose, shoes, cote, belt]),
        ("cote_wide", "Long cote, wide sleeves", [hose, shoes, I("cote", "deep green", len="ankle", sleeve="wide")]),
        ("cotehardie", "Man's cotehardie", [hose, boots, coteh, I("hip_belt", "black")]),
        ("king", "Cotehardie, fur mantle and chain (King Harald's)", dw.outfit(dw.HARALD)),
        ("mantle", "Mantle over a cote", [hose, shoes, cote, I("mantle", "woad blue", len="calf")]),
        ("houppelande", "Houppelande", [hose, shoes, I("houppelande", "crimson", "velvet", len="knee")]),
        ("habit", "Monk's habit and cord (Odo's)", dw.outfit(dw.ODO)),
        ("kirtle", "Kirtle", [shoes, I("kirtle", "slate blue")]),
        ("gown_plain", "Plain gown, belted (Svanhild's)", dw.outfit(dw.SVANHILD)),
        ("gown", "Fitted gown, pointed waist",
         [shoes, I("gown", "madder red", "wool", params={"sleeve": "tight", "waist": "pointed"},
                   trim="bleached linen", lining="unbleached linen")]),
        ("lady", "Gown with hanging sleeves, fur collar, girdle (Bethoc's)", dw.outfit(dw.BETHOC)),
        ("cotehardie_lady", "Lady's cotehardie over a kirtle",
         [shoes, I("kirtle", "bleached linen"), I("cotehardie", "murrey", "velvet", len="floor", slot="over")]),
        ("surcoat", "Sideless surcoat over a kirtle",
         [shoes, I("kirtle", "bleached linen"), I("surcoat_sideless", "deep green", "wool", len="floor")]),
        ("mail", "Mail and jupon", [hose, boots, mail, I("jupon", "azure", "wool")]),
        ("knight", "Plate over mail, sword (Sir Baldwin's)", dw.outfit("ch_719b2718915a")),
        ("body", "No clothes (the bare body)", []),
    ]
    return [(k, label, [x for x in spec if x[0] in dw.REGISTRY]) for k, label, spec in O]


# ---------------------------------------------------------------------------
# tape measures
# ---------------------------------------------------------------------------
ARMS = ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")


def _girth(xz):
    from scipy.spatial import ConvexHull
    if len(xz) < 8:
        return None
    H = xz[ConvexHull(xz).vertices]
    return float(np.linalg.norm(H - np.roll(H, -1, axis=0), axis=1).sum())


def tape(body, parts):
    """Girth round the trunk at three heights, bare and dressed (cm), and each
    garment's space off the skin by region (mm, median)."""
    y0, y1 = body.y_hip, float(body.joint("neck")[1])
    lines = {"chest": y0 + 0.70 * (y1 - y0), "waist": y0 + 0.36 * (y1 - y0), "hips": y0 - 0.02 * (y1 - y0)}
    arm_b = body.weight(*ARMS)
    arm_j = [body.J[n] for n in ARMS]
    cloth = []
    for p in parts:
        if p["extras"].get("slot") in tune.EASE_SLOTS:
            aw = (p["weights"] * np.isin(p["joints"], arm_j)).sum(1)
            cloth.append(p["positions"][aw < 0.3])
    girth = {}
    for name, y in lines.items():
        band = 0.012 * body.height / 1.66
        mb = (np.abs(body.V[:, 1] - y) < band) & (arm_b < 0.3)
        bare = _girth(body.V[mb][:, [0, 2]])
        pts = [body.V[mb][:, [0, 2]]] + [c[np.abs(c[:, 1] - y) < band][:, [0, 2]] for c in cloth]
        dressed = _girth(np.vstack(pts))
        if bare and dressed:
            girth[name] = {"bare_cm": round(bare * 100, 1), "dressed_cm": round(dressed * 100, 1)}
    return girth


def space(body, part, binding):
    """One garment's median space off the skin by region of its cut (mm)."""
    R = tune.region_weights(binding, body)
    surf = np.asarray(binding["mode"]) == 0
    _, _, _, d = base.closest_points(part["positions"], body.V, body.F)
    out = {}
    # each vertex counts for the region it mostly belongs to (the shoulders
    # share their skin with the chest and the arm: no vertex is over half theirs)
    top = R.argmax(1)
    for k, r in enumerate(tune.REGION_NAMES):
        m = surf & (top == k)
        if m.sum() >= 8:
            out[r] = round(float(np.median(d[m])) * 1000, 1)
    return out


# ---------------------------------------------------------------------------
# dress
# ---------------------------------------------------------------------------
class Studio:
    def __init__(self):
        t = time.perf_counter()
        self.where, self.people, self.neutral, self.recs = load_people()
        self.outfits = {k: (label, spec) for k, label, spec in outfits()}
        self.poses = json.loads((dw.BAKE / "poses.json").read_text())
        self.serial = 0
        print(f"[fit] {len(self.people)} bodies, {len(self.outfits)} outfits ({time.perf_counter() - t:.1f}s)", flush=True)

    def state(self):
        saved = tune.load()
        return {
            "people": self.people,
            "outfits": [{"id": k, "label": label, "garments": [g for g, _, _ in spec]}
                        for k, (label, spec) in self.outfits.items()],
            "knobs": tune.KNOBS, "builds": [{"name": n, "bmi": a} for n, a in tune.BUILDS],
            "neutral_bmi": tune.NEUTRAL_BMI, "ease_slots": list(tune.EASE_SLOTS),
            "poses": self.poses, "saved": saved, "file": str(tune.FILE),
            "extra_bodies": (STUDIO_BAKE / "people.json").exists(),
            "suggested": tune.clean(json.loads((HERE / "suggested.json").read_text(encoding="utf-8")).get("tweaks", {}))
            if (HERE / "suggested.json").exists() else {},
        }

    def spec_for(self, cid, outfit, hair):
        if outfit == "own":
            spec = dw.outfit(cid)
        else:
            spec = list(self.outfits[outfit][1])
        if hair and cid in self.recs and cid != "neutral":
            s = {}
            spec = spec + dw.head(self.recs[cid], s, spec)
        return spec

    def dress(self, cid, outfit, tweaks, hair=True):
        body, bake = self.where[cid]
        t0 = time.perf_counter()
        tune.use(tweaks)
        coverkit._UNDER_CACHE.clear()
        spec = self.spec_for(cid, outfit, hair)
        items = dw.make_items(spec, self.neutral)
        self.serial += 1
        gid = f"{self.serial:06d}"
        path = TMP / f"{gid}.glb"
        parts = []
        counts = dw.assemble(cid, body, self.neutral, items, path, {"wardrobe": [g for g, _, _ in spec]},
                             bake_dir=bake, parts_out=parts)
        t1 = time.perf_counter()
        garments = []
        for p in parts:
            it = next(i for i in items if i["extras"] is p["extras"])
            m = it["binding"]["meta"]
            g = {"id": m["id"], "slot": m["slot"], "layer": m["layer"],
                 "cut": m["slot"] in tune.EASE_SLOTS}
            if g["cut"]:
                g["space_mm"] = space(body, p, it["binding"])
            garments.append(g)
        GLBS[gid] = path.read_bytes()
        path.unlink(missing_ok=True)
        for old in sorted(GLBS)[:-KEEP]:
            GLBS.pop(old, None)
        return {"id": gid, "ms": round((t1 - t0) * 1000), "measure_ms": round((time.perf_counter() - t1) * 1000),
                "garments": garments, "tape": tape(body, parts),
                "triangles": counts.get("total_triangles"), "primitives": counts.get("primitives")}


STUDIO: Studio | None = None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json"):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        try:
            path = self.path.split("?", 1)[0]
            if path == "/fit/state":
                with LOCK:
                    return self._send(200, STUDIO.state())
            if path.startswith("/fit/glb/"):
                data = GLBS.get(path.rsplit("/", 1)[1].split(".")[0])
                if data is None:
                    return self._send(404, {"error": "that figure is no longer kept; dress it again"})
                return self._send(200, data, "model/gltf-binary")
            if path.startswith("/fit/body/"):
                from urllib.parse import unquote
                cid = unquote(path.rsplit("/", 1)[1]).rsplit(".", 1)[0]
                if cid not in STUDIO.where:
                    return self._send(404, {"error": f"no body {cid!r}"})
                return self._send(200, (STUDIO.where[cid][1] / f"body_{cid}.glb").read_bytes(), "model/gltf-binary")
            if path == "/fit/ping":
                return self._send(200, {"ok": True})
            self._send(404, {"error": "not found"})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        try:
            path = self.path.split("?", 1)[0]
            req = self._body()
            if path == "/fit/dress":
                cid, outfit = req.get("cid"), req.get("outfit", "own")
                if cid not in STUDIO.where:
                    return self._send(400, {"error": f"no body {cid!r}"})
                if outfit != "own" and outfit not in STUDIO.outfits:
                    return self._send(400, {"error": f"no outfit {outfit!r}"})
                if outfit == "own" and cid not in STUDIO.recs or (outfit == "own" and cid == "neutral"):
                    return self._send(400, {"error": "this body has no outfit of its own"})
                with LOCK:
                    out = STUDIO.dress(cid, outfit, req.get("tweaks") or {}, bool(req.get("hair", True)))
                print(f"[fit] {cid[:12]:12s} {outfit:16s} {out['ms']} ms (+{out['measure_ms']} measuring)", flush=True)
                return self._send(200, out)
            if path == "/fit/working":
                # the working set as the page has it now (unsaved): kept beside
                # the studio's bodies so a fault the user sees can be reproduced
                # exactly; never read by the bake
                if (STUDIO_BAKE).exists():
                    (STUDIO_BAKE / "working.json").write_text(json.dumps(req, indent=1), encoding="utf-8")
                return self._send(200, {"ok": True})
            if path == "/fit/save":
                with LOCK:
                    p = tune.save(req.get("tweaks") or {})
                print(f"[fit] saved {p}", flush=True)
                return self._send(200, {"ok": True, "file": str(p), "saved": tune.load()})
            self._send(404, {"error": "not found"})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]})


def main():
    global STUDIO
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 5193
    STUDIO = Studio()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[fit] ready on http://127.0.0.1:{port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
