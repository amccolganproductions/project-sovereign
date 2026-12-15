"""Shop plan bench (P8, 2026-11-14): plan-view pictures of town shop interiors, old against new, and the review page.

    <MAIN>/backend/.venv/Scripts/python.exe <checkout>/game/tools/shop_plan_bench.py --out <dir>

Draws, from THIS checkout's backend, every interior it is asked for as a plan (each storey side by side: the rooms by
kind, their doors and the street door, the windows, every piece's footprint, the signature pieces named), from the very
nodes the game stores (generate_house_interior's emission: Room polygons, Window quads, AssetPoints, CONNECTS_TO), so
what is drawn is what the client is sent. Three columns:

  old template  the generic two-floor kit (poi_generator.generate_house_interior at --old-rev, default town-layout:
                the shop branch did not exist there)
  look branch   db/town_shop_plan.py at --look-rev (the unmerged shop-interiors look branch: one skeleton, 11 trades)
  new forms     this checkout's db/town_shop_plan.py (the five forms)

then rows of one trade in many towns (new forms only), and writes <out>/review.html with every image clickable and a
comment box per image ("Copy all comments"; the bench-page convention of logs/townlay/mkpage.py). Pure: no world, no
server, no database. The old revisions are read with `git show` into a temp dir and imported under other names.
"""
import argparse
import html
import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
BACKEND = os.path.join(ROOT, "backend")
sys.path.insert(0, BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from db import landmark_zones as lz  # noqa: E402
from db import room_catalog as rc  # noqa: E402
from db import town_shop_plan as ts  # noqa: E402

PX = 34                       # pixels a metre
PAD = 46
GAP = 40
FILL = {"workshop": (226, 205, 168), "storage": (205, 196, 180), "kitchen": (236, 190, 150), "hall": (240, 226, 170),
        "bedroom": (196, 214, 232), "stair": (190, 190, 190), "passage": (222, 218, 208)}
SIGNATURE = {"Counter": (150, 40, 30), "Forge Hearth": (120, 20, 10), "Bread Oven": (120, 20, 10),
             "Hearth": (150, 60, 20), "Anvil": (60, 60, 70), "Loom": (90, 60, 30), "Still": (70, 100, 60),
             "Steam Box": (100, 70, 40), "Skinning Bench": (100, 70, 40), "Workbench": (110, 80, 40),
             "Table": (120, 85, 50), "Counting Table": (120, 85, 50), "Dough Table": (120, 85, 50),
             "Refectory Table": (120, 85, 50), "Bed": (60, 90, 150), "Cot": (60, 90, 150),
             "Straw Pallet": (60, 90, 150), "Bedroll": (60, 90, 150), "Apothecary Table": (120, 85, 50)}
LABELS = ("Counter", "Forge Hearth", "Bread Oven", "Hearth", "Anvil", "Loom", "Still", "Steam Box", "Skinning Bench",
          "Workbench", "Dough Table", "Counting Table", "Bed", "Cot", "Straw Pallet", "Bedroll")
FLATS = set(lz.WALL_FLAT) | set(rc._WALL_HUNG) | {"Banner", "Tapestry"}


def _font(sz):
    for f in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(f, sz)
        except OSError:
            continue
    return ImageFont.load_default()


F_ROOM, F_PIECE, F_TITLE = _font(13), _font(10), _font(15)


def _load_rev(rev, path, modname, tmp):
    src = subprocess.run(["git", "-C", ROOT, "show", f"{rev}:{path}"], capture_output=True, check=True).stdout
    fp = os.path.join(tmp, modname + ".py")
    with open(fp, "wb") as f:
        f.write(src)
    spec = importlib.util.spec_from_file_location(modname, fp)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def emit_new(sub, w, l, town, lot, tier, x=100.0, y=200.0):
    nodes, edges = [], []
    made = ts.emit(nodes, edges, "bench", sub, x, y, w, l, 0.0, 0.0, town, wealth=tier, lot=lot)
    return nodes, edges, (made or {}).get("form")


def emit_look(mod, sub, w, l, town, tier, x=100.0, y=200.0):
    nodes, edges = [], []
    mod.emit(nodes, edges, "bench", sub, x, y, w, l, 0.0, 0.0, town, wealth=tier)
    return nodes, edges


def emit_old(mod, sub, w, l, town, x=100.0, y=200.0):
    nodes, edges = [], []
    mod.generate_house_interior(nodes, edges, "bench", sub, x, y, w, l, 0.0, 0.0, town)
    return nodes, edges


def _yawface(blob):
    yaw = (blob or {}).get("yaw")
    return (math.sin(yaw), math.cos(yaw)) if yaw is not None else None


def render(nodes, edges, title, sub_title, path, town="town"):
    rooms = [n for n in nodes if n["type"] == "Room"]
    if not rooms:
        return False
    polys = {r["id"]: json.loads(r["polygon"])[0] for r in rooms}
    xs = [p[0] for pts in polys.values() for p in pts]
    ys = [p[1] for pts in polys.values() for p in pts]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    zs = sorted({int(r.get("z_level") or 0) for r in rooms})
    W = int((maxx - minx) * PX)
    H = int((maxy - miny) * PX)
    img = Image.new("RGB", (PAD * 2 + len(zs) * W + (len(zs) - 1) * GAP, PAD * 2 + H + 40), (250, 248, 242))
    d = ImageDraw.Draw(img)
    d.text((PAD, 8), title, fill=(30, 25, 20), font=F_TITLE)
    d.text((PAD, 26), sub_title, fill=(100, 90, 80), font=F_ROOM)
    room_of = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
    zof = {r["id"]: int(r.get("z_level") or 0) for r in rooms}

    def P(z, x, y):
        ox = PAD + zs.index(z) * (W + GAP)
        return ox + (x - minx) * PX, PAD + 20 + (maxy - y) * PX

    for z in zs:
        lx, ly = P(z, minx, miny)
        d.text((lx, ly + 6), "ground floor (street below)" if z == 0 else f"storey {z}", fill=(90, 80, 70), font=F_ROOM)
    for r in rooms:
        z = zof[r["id"]]
        blob = r.get("blob") or {}
        kind = (blob.get("style") or {}).get("kind") or "workshop"
        pts = [P(z, x, y) for x, y in polys[r["id"]]]
        d.polygon(pts, fill=FILL.get(kind, (220, 220, 220)), outline=(60, 50, 40))
        d.line(pts + [pts[0]], fill=(60, 50, 40), width=3)
    # the windows
    for n in nodes:
        if n["type"] == "Window":
            pts = json.loads(n["polygon"])[0]
            z = int(n.get("z_level") or 0)
            if z in zs:
                d.polygon([P(z, x, y) for x, y in pts], fill=(120, 170, 220))
    # the doors (a gap in the wall), the street door red
    seen = set()
    for e in edges:
        if e["type"] != "CONNECTS_TO" or not e.get("path"):
            continue
        a, b = e["from"], e["to"]
        if (b, a) in seen:
            continue
        seen.add((a, b))
        (px, py), = json.loads(e["path"])
        street = a == town or b == town
        rid = b if a == town else a
        if rid not in zof:
            continue
        z = zof[rid]
        hw = {"small": 0.5, "normal": 0.75, "grand": 1.1}.get(e.get("kind") or "normal", 0.75)
        cx, cy = P(z, px, py)
        rad = hw * PX
        d.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=(200, 30, 30) if street else (250, 248, 242),
                  outline=(200, 30, 30) if street else (60, 50, 40), width=2)
        if street:
            d.text((cx - 20, cy + 6), "street door", fill=(200, 30, 30), font=F_PIECE)
        elif (e.get("kind") or "") == "grand":
            d.text((cx - 10, cy - 14), "arch", fill=(120, 60, 20), font=F_PIECE)
        _ = rad
    # the pieces
    for n in nodes:
        if n["type"] != "AssetPoint":
            continue
        rid = room_of.get(n["id"])
        if rid not in zof:
            continue
        z = zof[rid]
        blob = n.get("blob") or {}
        name = n["name"]
        try:
            s = lz.foot(name, n["local_x"], n["local_y"], _yawface(blob))
        except Exception:
            continue
        col = SIGNATURE.get(name, (140, 120, 95))
        flat = name in FLATS or blob.get("hang")
        if s.r is not None:
            cx, cy = P(z, s.cx, s.cy)
            rr = s.r * PX
            d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=col, width=2,
                      fill=None if flat else tuple(min(255, c + 70) for c in col))
        else:
            pts = []
            for a_, b_ in ((s.hd, s.hw), (s.hd, -s.hw), (-s.hd, -s.hw), (-s.hd, s.hw)):
                pts.append(P(z, s.cx + a_ * s.ux - b_ * s.uy, s.cy + a_ * s.uy + b_ * s.ux))
            if flat:
                d.line(pts + [pts[0]], fill=col, width=1)
            else:
                d.polygon(pts, fill=tuple(min(255, c + 70) for c in col), outline=col)
        if name in LABELS:
            cx, cy = P(z, s.cx, s.cy)
            d.text((cx - 18, cy - 6), name, fill=(20, 15, 10), font=F_PIECE)
    for r in rooms:
        z = zof[r["id"]]
        pts = polys[r["id"]]
        cx = sum(p[0] for p in pts[:-1]) / max(1, len(pts) - 1)
        top = max(p[1] for p in pts)
        x, y = P(z, cx, top)
        tw = d.textlength(r["name"], font=F_ROOM)
        d.text((x - tw / 2, y + 3), r["name"], fill=(30, 25, 20), font=F_ROOM)
    img.save(path)
    return True


TRADES = ("Bakery", "Blacksmith", "Tailor", "Mercer", "Tanner")
LOT = {"Bakery": (8, 12), "Blacksmith": (9, 14), "Tailor": (7, 12), "Mercer": (8, 13), "Tanner": (14, 19)}
# the many-towns rows: (town, (w, l), lot context, tier)
ROW = [("town_01", None, {"touch_left": True, "touch_right": True, "yard": 3.0}, "middling"),
       ("town_02", None, {"touch_left": True, "touch_right": False, "yard": 0.0}, "middling"),
       ("town_03", "small", {"touch_left": True, "touch_right": True, "yard": 0.0}, "poor"),
       ("town_04", "large", {"touch_left": False, "touch_right": False, "yard": 6.0}, "rich"),
       ("town_05", None, {"touch_left": False, "touch_right": True, "yard": 5.0}, "middling"),
       ("town_06", None, {"touch_left": True, "touch_right": True, "yard": 0.0}, "rich")]
SIZES = {"small": 0.82, "large": 1.22}

HEAD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shop Interior Forms</title>
<style>
:root { --bg:#f6f3ec; --fg:#2a2620; --mut:#6d6559; --card:#fffdf8; --line:#ddd5c6; --acc:#8a5a1c; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bg:#1c1a17; --fg:#ece6da; --mut:#a59b8b; --card:#25221e; --line:#3b362f; --acc:#d9a35a; } }
:root[data-theme="dark"] { --bg:#1c1a17; --fg:#ece6da; --mut:#a59b8b; --card:#25221e; --line:#3b362f; --acc:#d9a35a; }
body { background:var(--bg); color:var(--fg); font:15px/1.5 Georgia, 'Times New Roman', serif; margin:0; padding:24px 16px 80px; }
main { max-width:1600px; margin:0 auto; }
h1 { font-size:26px; margin:0 0 6px; } h2 { font-size:20px; margin:36px 0 10px; border-bottom:1px solid var(--line); padding-bottom:6px; }
h3 { font-size:16px; margin:0 0 2px; } .tag { color:var(--acc); }
.lede, .note { color:var(--mut); margin:2px 0 10px; max-width:1100px; }
.ab { display:grid; grid-template-columns:repeat(3, 1fr); gap:14px; }
.many { display:grid; grid-template-columns:repeat(3, 1fr); gap:14px; margin-top:14px; }
@media (max-width:1100px) { .ab, .many { grid-template-columns:1fr; } }
.shot { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:12px; min-width:0; }
img { width:100%; height:auto; border-radius:4px; border:1px solid var(--line); display:block; cursor:zoom-in; background:#faf8f2; }
textarea { width:100%; box-sizing:border-box; min-height:50px; margin-top:6px; font:14px/1.4 inherit; background:var(--bg); color:var(--fg); border:1px solid var(--line); border-radius:4px; padding:6px; }
.bar { position:sticky; top:0; background:var(--bg); padding:8px 0; z-index:2; display:flex; gap:10px; align-items:center; border-bottom:1px solid var(--line); }
button { font:inherit; padding:6px 14px; border-radius:6px; border:1px solid var(--acc); background:var(--acc); color:#fff; cursor:pointer; }
#copied { color:var(--mut); }
ul { color:var(--mut); max-width:1100px; }
</style></head><body><main>
<h1>Shop interiors: the five forms</h1>
<p class=lede>Your words (11-14): "they all have the same layout. I would like to see more procedural generation, so the buildings don't look the same every time you visit the same type in a different city!" Each picture is a plan of one shop, ground floor on the left (the street below it, the street door the red dot), the floor above on the right. Rooms are coloured by use (tan a work room or shop, grey-brown a store, orange a kitchen, yellow a solar or hall, blue a bedroom, grey the stair, pale stone a passage); blue bars are windows; the named pieces are the counter, the trade's fire and benches, and the beds. Nothing here is merged. Click any plan for full size. Comments stay in this browser; "Copy all comments" puts them on the clipboard.</p>
<ul>
<li><b>burgage</b>: the deep narrow house; the shop across the front, a side passage along one wall to the back, the work room and back rooms off it; the stair at the passage end or in a back room.</li>
<li><b>side entry</b>: the shop takes one hand of the front (the street door off its middle), the trade's work room beside it on the street; on a corner plot, on the open side.</li>
<li><b>stall</b>: the poor one-storey house; the shop and the work room behind it, a ladder in a back corner up to a sleeping loft over the back half.</li>
<li><b>yard</b>: the smith's, tanner's, cooper's or carpenter's wide workshop; a shallow shop open by an arch into a big work room, the trade's yard across the back with no floor over it.</li>
<li><b>townhouse</b>: the merchant's house; the shop (a counting room beside it on a wide lot), the stair straight behind it, the kitchen behind the shop, a hall upstairs.</li>
</ul>
<p class=note>Within a form each building also picks where its stair stands, an open arch or a door into the work room, the counter's wall, the trade's fire on the back or the side wall, and its furnishing by the house's means. In a row the side walls are the neighbours' (no windows there); a corner house has windows on its open side. The street door stays in the middle of the front (the town map draws it there); what moves is the rooms round it.</p>
<div class=bar><button id=copy>Copy all comments</button><span id=copied></span></div>
<div class=shot><h3>Overall</h3><p class=note>Anything about the direction as a whole.</p><textarea data-id="overall" placeholder="Overall verdict"></textarea></div>
"""

TAIL = """<script>
const KEY = 'shop-forms-p8-1114:';
const boxes = [...document.querySelectorAll('textarea[data-id]')];
for (const t of boxes) {
  try { t.value = localStorage.getItem(KEY + t.dataset.id) ?? ''; } catch (e) {}
  t.addEventListener('input', () => { try { localStorage.setItem(KEY + t.dataset.id, t.value); } catch (e) {} });
}
document.getElementById('copy').addEventListener('click', async () => {
  const text = boxes.filter((t) => t.value.trim()).map((t) => t.dataset.id + ': ' + t.value.trim()).join(String.fromCharCode(10, 10));
  const msg = document.getElementById('copied');
  try { await navigator.clipboard.writeText(text || '(no comments)'); msg.textContent = 'Copied.'; }
  catch (e) { const ta = document.createElement('textarea'); ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand('copy'); ta.remove(); msg.textContent = 'Copied.'; }
  setTimeout(() => { msg.textContent = ''; }, 2500);
});
</script></main></body></html>"""


def _ctx_words(lot):
    if not lot:
        return "free-standing"
    a, b = bool(lot.get("touch_left")), bool(lot.get("touch_right"))
    s = "mid-row" if a and b else ("corner plot" if a != b else "free-standing")
    if lot.get("yard"):
        s += f", {lot['yard']:.0f} m yard behind"
    return s


def shot(P, fn, title, note, cid):
    P.append(f'<div class=shot><h3>{html.escape(title)}</h3><p class=note>{html.escape(note)}</p>'
             f'<a href="{fn}" target="_blank"><img src="{fn}" alt="{html.escape(title)}" loading="lazy"></a>'
             f'<textarea data-id="{html.escape(cid)}" placeholder="Comment"></textarea></div>')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--old-rev", default="town-layout")
    ap.add_argument("--look-rev", default="worktree-agent-ab83446c98701887d")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="shop_bench_")
    try:
        old = _load_rev(a.old_rev, "backend/db/poi_generator.py", "poi_generator_oldrev", tmp)
        look = _load_rev(a.look_rev, "backend/db/town_shop_plan.py", "town_shop_plan_lookrev", tmp)
        P = [HEAD]
        seen_forms = {}
        for sub in TRADES:
            w, l = LOT[sub]
            slug = sub.lower()
            P.append(f"<h2>{sub}</h2>")
            P.append(f"<p class=note>The same {w} x {l} m lot in one town, three generations.</p><div class=ab>")
            n, e = emit_old(old, sub, w, l, "town_00")
            render(n, e, f"{sub}: old template", f"{w} x {l} m", os.path.join(a.out, f"{slug}__old.png"), "town_00")
            shot(P, f"{slug}__old.png", "old template", "the generic two-floor kit every shop had", f"{sub} old")
            n, e = emit_look(look, sub, w, l, "town_00", "middling")
            render(n, e, f"{sub}: look branch", f"{w} x {l} m", os.path.join(a.out, f"{slug}__look.png"), "town_00")
            shot(P, f"{slug}__look.png", "look branch", "the themed rooms, one skeleton", f"{sub} look")
            lot0 = {"touch_left": True, "touch_right": True, "yard": 0.0}
            n, e, form = emit_new(sub, w, l, "town_00", lot0, "middling")
            render(n, e, f"{sub}: new ({form})", f"{w} x {l} m, {_ctx_words(lot0)}",
                   os.path.join(a.out, f"{slug}__new.png"), "town_00")
            shot(P, f"{slug}__new.png", f"new forms: {form}", f"{_ctx_words(lot0)}", f"{sub} new")
            P.append("</div>")
            P.append(f"<p class=note>Six {sub.lower()} shops in six other towns (new forms only): the lot's size, its "
                     f"place in the row and the town's means as each would be in play.</p><div class=many>")
            for town, size, lot, tier in ROW:
                k = SIZES.get(size, 1.0)
                ww, ll = round(w * k, 1), round(l * k, 1)
                n, e, form = emit_new(sub, ww, ll, town, lot, tier)
                seen_forms.setdefault(sub, []).append(form)
                fn = f"{slug}__{town}.png"
                desc = f"{ww} x {ll} m, {_ctx_words(lot)}, town's means {tier}"
                render(n, e, f"{sub} in {town}: {form}", desc, os.path.join(a.out, fn), town)
                shot(P, fn, f"{town}: {form}", desc, f"{sub} {town}")
            P.append("</div>")
        P.append(TAIL)
        with open(os.path.join(a.out, "review.html"), "w", encoding="utf-8", newline="") as f:
            f.write("\n".join(P))
        print("forms seen:", json.dumps(seen_forms))
        print("written", os.path.join(a.out, "review.html"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
