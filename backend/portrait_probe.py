"""
Portrait probe — the regression test for the composer that SHIPS.

Everything it exercises (prompt composition, the seed, face detection, the crop,
the Z-Image graph) lives in db/portrait.py and is imported, not copied — so a drift
in the shipped composer breaks this probe, which is the entire point of having
built the prove-out first.

It casts real souls out of the live world, paints them, and writes a contact
sheet whose LAST cell is the acceptance test: the avatar at its true 34px,
circle-masked and nearest-upscaled, so you judge the pixels the HUD will actually
show rather than a kinder resample. If that circle reads as a specific person,
the feature works.

    powershell -ExecutionPolicy Bypass -File backend\\db\\run_portrait_probe.ps1
    ... --backdrop both --limit 2 --use-prose

The wrapper copies the world to a throwaway dir, so the live world is never
opened. Images land OUTSIDE that copy, in backend/test_outputs/portraits/<ts>/.

Requires ComfyUI up on :8188 with Z-Image's weights (see db/portrait.py).
"""
import argparse
import datetime
import io
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import httpx  # noqa: E402
import kuzu  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from db import world_paths  # noqa: E402
from db.physique import ensure_physique  # noqa: E402
from db.portrait import (  # noqa: E402
    AVATAR_PX,
    BBOX_HEAD,
    BBOX_TORSO,
    PORTRAIT_FIELDS,
    PORTRAIT_RETURN,
    age_of,
    avatar_box,
    compose,
    crop_avatar,
    face_of,
    graph_zimage,
    portrait_seed,
    skin_fraction,
)

COMFY = "http://127.0.0.1:8188"
CLERGY_WORDS = ("chaplain", "priest", "monk", "nun", "abbot", "bishop", "friar")

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label} {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# ComfyUI
# ---------------------------------------------------------------------------

class Comfy:
    def __init__(self, base=COMFY):
        self.cli = httpx.Client(base_url=base, timeout=30.0)
        self.base = base

    def up(self):
        try:
            return self.cli.get("/system_stats").status_code == 200
        except Exception:
            return False

    def run(self, graph, save_node, timeout=600):
        r = self.cli.post("/prompt", json={"prompt": graph})
        if r.status_code != 200:
            raise RuntimeError(f"/prompt {r.status_code}: {r.text[:600]}")
        pid = r.json()["prompt_id"]
        t0 = time.time()
        while time.time() - t0 < timeout:
            h = self.cli.get(f"/history/{pid}").json()
            if pid in h:
                st = h[pid].get("status", {})
                if st.get("status_str") == "error":
                    raise RuntimeError(f"exec error: {json.dumps(st.get('messages'))[:700]}")
                imgs = h[pid].get("outputs", {}).get(str(save_node), {}).get("images") or []
                if imgs:
                    im = imgs[0]
                    raw = self.cli.get("/view", params={
                        "filename": im["filename"], "subfolder": im.get("subfolder", ""),
                        "type": im.get("type", "output")}).content
                    return Image.open(io.BytesIO(raw)).convert("RGB"), time.time() - t0
            time.sleep(1.0)
        raise TimeoutError(f"comfy did not finish in {timeout}s")

    def free(self):
        try:
            self.cli.post("/free", json={"unload_models": True, "free_memory": True})
        except Exception:
            pass


# ---------------------------------------------------------------------------
# casting — real souls out of the live world
# ---------------------------------------------------------------------------

def cast(conn):
    # The boot backfill: adds the physique column if this world predates it and
    # rolls a body for anyone lacking one. Safe — we are on a throwaway copy.
    ensure_physique(conn)

    today = rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
    # is_dead is a lazily-ALTERed column — an old world lacks it entirely.
    try:
        raw = rows(conn, "MATCH (c:Character) WHERE c.is_placeholder = false AND "
                         "(c.is_dead IS NULL OR c.is_dead = false) "
                         f"RETURN {PORTRAIT_RETURN} LIMIT 3000")
    except Exception:
        raw = rows(conn, "MATCH (c:Character) WHERE c.is_placeholder = false "
                         f"RETURN {PORTRAIT_RETURN} LIMIT 3000")

    pool = []
    for r in raw:
        rec = dict(zip(PORTRAIT_FIELDS, r))
        rec["_age"] = age_of(rec.get("dob"), today)
        rec["_titles"] = [t[0] for t in rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "WHERE c.id = $i RETURN t.name", {"i": rec["id"]})]
        rec["_roles"] = " ".join(str(x).lower() for x in (rec.get("roles") or []))
        pool.append(rec)
    pool.sort(key=lambda r: r["id"])

    taken = set()

    def pick(pred):
        for r in pool:
            if r["id"] not in taken and pred(r):
                taken.add(r["id"])
                return r
        return None

    slots = [
        ("player", lambda r: "player" in r["_roles"]),
        ("noblewoman", lambda r: r.get("is_noble") and
            str(r.get("gender", "")).lower().startswith("f") and 16 <= r["_age"] <= 25),
        ("old_knight", lambda r: "knight" in r["_roles"] and r["_age"] >= 45),
        ("peasant", lambda r: not r.get("is_noble") and not r["_titles"] and
            25 <= r["_age"] <= 55),
        ("child", lambda r: r["_age"] <= 11),
        ("chaplain", lambda r: any(w in r["_roles"] for w in CLERGY_WORDS)),
    ]
    out = []
    for label, pred in slots:
        r = pick(pred)
        if r:
            out.append((label, r))
        else:
            print(f"  (no soul matched slot '{label}')")
    return out, len(pool)


# ---------------------------------------------------------------------------
# outputs
# ---------------------------------------------------------------------------

def emit(img, spec, seed, outdir, tag, steps, cfg, secs):
    stem = f"{spec.cid}_{tag}_{seed}_{spec.digest()}_s{steps}_c{cfg}"
    files = {"full": f"{stem}_full.png", "bbox": f"{stem}_bbox.png",
             "centre": f"{stem}_centre.png", "avatar": f"{stem}_avatar.png"}
    img.save(outdir / files["full"])

    w, h = img.size
    ov = img.copy()
    d = ImageDraw.Draw(ov)
    for bbox, colour in ((BBOX_HEAD, (255, 40, 40)), (BBOX_TORSO, (60, 120, 255))):
        y0, x0, y1, x1 = bbox
        d.rectangle([x0 * w // 1000, y0 * h // 1000, x1 * w // 1000, y1 * h // 1000],
                    outline=colour, width=4)
    # The crop actually TAKEN, next to the bbox that was merely asked for.
    d.rectangle(avatar_box(img), outline=(80, 230, 120), width=5)
    ov.save(outdir / files["bbox"])

    side = min(w, h)
    img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2)) \
        .resize((AVATAR_PX, AVATAR_PX), Image.LANCZOS).save(outdir / files["centre"])

    avatar = crop_avatar(img)
    avatar.save(outdir / files["avatar"])

    return {
        "cid": spec.cid, "name": spec.name, "backend": tag, "seed": seed,
        "age": spec.age, "station": spec.station, "role": spec.role,
        "backdrop": spec.backdrop_kind, "steps": steps, "cfg": cfg,
        "seconds": round(secs, 1),
        "face_found": face_of(img) is not None,
        "skin_fraction": round(skin_fraction(avatar), 3),
        "prompt_text": spec.to_text(), "files": files,
    }, img, avatar


def circle34(avatar):
    """What the HUD actually shows: 34px, circle-masked. Rendered at TRUE size,
    then nearest-upscaled, so we judge the real pixels and not a kind resample."""
    small = avatar.resize((34, 34), Image.LANCZOS)
    mask = Image.new("L", (34, 34), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, 33, 33], fill=255)
    out = Image.new("RGB", (34, 34), (18, 16, 14))
    out.paste(small, (0, 0), mask)
    return out.resize((136, 136), Image.NEAREST)


def contact_sheet(rowsdata, outdir, title):
    if not rowsdata:
        return
    CW = [300, 300, 136, 136, 136]
    pad, capw = 12, 260
    rh = max(CW[0], 136) + pad
    W = sum(CW) + capw + pad * (len(CW) + 2)
    sheet = Image.new("RGB", (W, rh * len(rowsdata) + pad), (24, 22, 20))
    d = ImageDraw.Draw(sheet)
    for i, (meta, full, avatar) in enumerate(rowsdata):
        y, x = pad + i * rh, pad
        cells = [
            full.resize((300, 300), Image.LANCZOS),
            Image.open(outdir / meta["files"]["bbox"]).resize((300, 300), Image.LANCZOS),
            Image.open(outdir / meta["files"]["centre"]).resize((136, 136), Image.LANCZOS),
            avatar.resize((136, 136), Image.LANCZOS),
            circle34(avatar),
        ]
        for img, cw in zip(cells, CW):
            sheet.paste(img, (x, y))
            x += cw + pad
        d.multiline_text(
            (x, y + 8),
            f"{meta['name']}\n{meta['role'] or meta['station']} · {meta['age']}y\n"
            f"{meta['backend']} · {meta['seconds']}s\nseed {meta['seed']}\n"
            f"face {'Y' if meta['face_found'] else 'N'} · skin {meta['skin_fraction']}",
            fill=(220, 210, 190), spacing=6)
    sheet.save(outdir / f"contact_sheet_{title}.png")
    print(f"  -> contact_sheet_{title}.png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backdrop", default="world", help="world | plain | both")
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--cfg", type=float, default=1.5)
    ap.add_argument("--use-prose", action="store_true",
                    help="A/B: feed the LLM's physical_description, not the body sheet")
    ap.add_argument("--limit", type=int, default=0, help="cap the cast")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    cy = Comfy()
    if not cy.up():
        print(f"FAIL ComfyUI is not answering at {COMFY} — start it first.")
        sys.exit(2)
    check("comfyui up", True)

    dev = (cy.cli.get("/system_stats").json().get("devices") or [{}])[0]
    freegb = round(dev.get("vram_free", 0) / 1e9, 1)
    check(f"vram free {freegb} GB", freegb >= 12,
          "the dialogue LLM holds ~20 GB — stop the game and retry")

    conn = kuzu.Connection(kuzu.Database(world_paths.db_file()))
    souls, npool = cast(conn)
    if args.limit:
        souls = souls[:args.limit]
    check(f"cast {len(souls)} souls from {npool}", len(souls) >= 1)
    for label, r in souls:
        print(f"       {label:12s} {r['name']} ({r['_age']}y, "
              f"{(r.get('roles') or ['-'])[0]})")

    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    outdir = Path(args.outdir or os.path.join(
        world_paths.BACKEND_DIR, "test_outputs", "portraits", ts))
    outdir.mkdir(parents=True, exist_ok=True)
    print(f"\n  -> {outdir}\n")

    backdrops = ["world", "plain"] if args.backdrop == "both" else [args.backdrop]
    manifest, sheet_rows = [], []

    for label, rec in souls:
        for bd in backdrops:
            spec = compose(rec, rec["_age"], rec["_titles"], backdrop=bd,
                           use_prose=args.use_prose)
            seed = portrait_seed(spec.cid)
            graph, save = graph_zimage(spec, seed, steps=args.steps, cfg=args.cfg)
            try:
                img, secs = cy.run(graph, save)
            except Exception as e:
                check(f"{label}/{bd}", False, str(e)[:300])
                continue
            meta, full, avatar = emit(img, spec, seed, outdir, f"zimage-{bd}",
                                      args.steps, args.cfg, secs)
            meta["slot"] = label
            manifest.append(meta)
            sheet_rows.append((meta, full, avatar))

            # A portrait with no findable face is not a portrait. This is the real
            # gate; skin_fraction is a two-sided sanity band around the crop —
            # too little means the framing was missed, too much means the crop
            # landed INSIDE the face.
            sf, found = meta["skin_fraction"], meta["face_found"]
            check(f"{label}/{bd} {secs:.0f}s face={'Y' if found else 'N'} skin={sf}",
                  found and 0.15 <= sf <= 0.80,
                  "no face detected" if not found else
                  "crop is mostly not-face" if sf < 0.15 else "crop is inside the face")

    contact_sheet(sheet_rows, outdir, "zimage")
    cy.free()

    (outdir / "manifest.json").write_text(
        json.dumps({"world": world_paths.active_world_id(), "when": ts,
                    "images": manifest}, indent=2), encoding="utf-8")

    if manifest:
        avg = sum(m["seconds"] for m in manifest) / len(manifest)
        print(f"\n  {len(manifest)} portraits, {avg:.1f}s avg")
    print(f"\n  {PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
