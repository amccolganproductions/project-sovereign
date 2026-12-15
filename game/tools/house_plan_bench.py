"""House plan bench (P8b, 2026-11-15): plan-view pictures of the town houses' interiors, old against new, and the
review page.

    <MAIN>/backend/.venv/Scripts/python.exe <checkout>/game/tools/house_plan_bench.py --out <dir>

Draws (with shop_plan_bench's renderer: every storey side by side, the rooms by kind, the doors and the street door,
the windows, every piece's footprint, the hearths and the beds named) from the very nodes the game stores
(generate_house_interior's emission), so what is drawn is what the client is sent:

  old kit      poi_generator.generate_house_interior at --old-rev (default town-layout: the fixed kits)
  new forms    this checkout's db/town_house_plan.py on the same lot

then, per kind, one house of each form, then the same kind's house on the same lot in six towns (new forms only, the
lot's place in the row and the town's means as each would be in play). Writes <out>/review.html with every image
clickable and a comment box per image ("Copy all comments"). Pure: no world, no server, no database.
"""
import argparse
import html
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import shop_plan_bench as spb  # noqa: E402  (its renderer, its revision loader; it puts the backend on sys.path)

from db import town_hall_plan as th  # noqa: E402
from db import town_house_plan as hp  # noqa: E402

KINDS = ("Small House", "Big House", "Large Farm House")
# the lots of the A/B (old kit | new) per kind: (w, l, lot context, words); the v2 town plan's real lot sizes
AB = {"Small House": [(6.7, 9.5, {"touch_left": True, "touch_right": True}, "mid-row"),
                      (5.2, 8.0, {}, "free-standing")],
      "Big House": [(10.7, 18.8, {"touch_left": True, "touch_right": True}, "mid-row"),
                    (12.4, 17.3, {}, "free-standing")],
      "Large Farm House": [(12.8, 21.2, {}, "free-standing toft"), (15.5, 24.5, {}, "free-standing toft")]}
# the forms gallery's lot per kind (one large enough for every form of the kind)
GALLERY = {"Small House": (7.4, 10.8), "Big House": (12.0, 17.0), "Large Farm House": (14.0, 22.0)}
# the many-towns rows: (town, lot context, tier)
ROW = [("town_01", {"touch_left": True, "touch_right": True, "yard": 6.0}, "middling"),
       ("town_02", {"touch_left": True, "touch_right": False, "yard": 12.0}, "middling"),
       ("town_03", {}, "poor"),
       ("town_04", {}, "rich"),
       ("town_05", {"touch_left": False, "touch_right": True, "yard": 20.0}, "middling"),
       ("town_06", {"touch_left": True, "touch_right": True}, "middling")]
MANY = {"Small House": (6.7, 9.5), "Big House": (11.2, 18.0), "Large Farm House": (12.8, 21.2)}
FORM_WORDS = {
    "cot": "the one-room cottage: the hall and its fire, a ladder to a sleeping loft (over the back, a store or a "
           "bower beside the ladder; or over the street end, the ladder by the door)",
    "two_cell": "the hall and the chamber: the hall at the street and the chamber with the ladder behind, or a "
                "workroom at the street and the hall behind; on a wide lot the chamber beside the hall",
    "two_up": "two-up two-down: the hall at the street, a kitchen or a workroom behind, the stair at the back, by "
              "the door or between the rooms, a chamber over each",
    "jettied": "the townhouse with its hall upstairs over the street: a parlour below, the stair behind it, the "
               "kitchen and the buttery behind that",
    "hall_house": "the hall house: the street door into a screens passage between the parlour and the buttery, the "
                  "hall behind it open to the roof, the kitchen and the stores at the back, chambers over the front",
    "courtyard": "the house round a yard: the hall and the parlour at the street, a wing down one side (the stair, "
                 "the kitchen, the stores), an open yard in the angle",
    "double_pile": "the regular house (rare): a passage from the door to the stair, two rooms either side on both "
                   "floors",
    "longhouse": "hall and byre under one roof: the hall and an inner room at the street, a cross passage, the byre "
                 "with its stalls behind, the barn at the back; a loft over the byre or a chamber over the house",
    "laithe": "the house and the byre side by side: the house's rooms down one side, the byre and the barn down "
              "the other",
    "yard_farm": "the farmhouse round its yard: the hall range at the street, the byre down one side, the barn or "
                 "the stable down the other, the yard between (a barn across the back on a long lot)",
}

HEAD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>House Interior Forms</title>
<style>
:root { --bg:#f6f3ec; --fg:#2a2620; --mut:#6d6559; --card:#fffdf8; --line:#ddd5c6; --acc:#8a5a1c; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bg:#1c1a17; --fg:#ece6da; --mut:#a59b8b; --card:#25221e; --line:#3b362f; --acc:#d9a35a; } }
:root[data-theme="dark"] { --bg:#1c1a17; --fg:#ece6da; --mut:#a59b8b; --card:#25221e; --line:#3b362f; --acc:#d9a35a; }
body { background:var(--bg); color:var(--fg); font:15px/1.5 Georgia, 'Times New Roman', serif; margin:0; padding:24px 16px 80px; }
main { max-width:1600px; margin:0 auto; }
h1 { font-size:26px; margin:0 0 6px; } h2 { font-size:22px; margin:40px 0 10px; border-bottom:1px solid var(--line); padding-bottom:6px; }
h3 { font-size:16px; margin:0 0 2px; } h4 { font-size:17px; margin:22px 0 6px; }
.lede, .note { color:var(--mut); margin:2px 0 10px; max-width:1100px; }
.ab { display:grid; grid-template-columns:repeat(2, 1fr); gap:14px; }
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
<h1>House interiors: the forms</h1>
<p class=lede>Your words (11-14, on the shops): "they all have the same layout. I would like to see more procedural generation, so the buildings don't look the same every time you visit the same type in a different city!", then "Yes, houses will need an update too". Each picture is a plan of one house, ground floor on the left (the street below it, the street door the red dot), the floor above on the right. Rooms are coloured by use (yellow a hall or parlour, orange a kitchen or dairy, grey-brown a store or barn, tan a byre, stable or workroom, blue a bedroom, grey the stair, pale stone a passage, light grey an open yard); blue bars are windows; the hearths, the tables and the beds are named. Nothing here is merged. Click any plan for full size. Comments stay in this browser; "Copy all comments" puts them on the clipboard.</p>
<p class=note>Every house first takes a FORM its own lot fits (a seeded choice, the poor more often the cottage and the longhouse, a row house more often the two-up or the jettied house, a free-standing lot the hall house), then within the form its own arrangement (where the ladder or stair stands, which room is at the street, the back room, the hall's depth, the order of the back rooms, the wall the fire prefers), then its furnishing by the house's means. The beds are laid for the household the house is built for (a larger family gets bedrolls on the first visit, as before). In a row the side walls are the neighbours' (no windows there, a fire may stand on the shared stack). The street door stays in the middle of the front (the town map draws it there); what moves is the rooms round it.</p>
<div class=bar><button id=copy>Copy all comments</button><span id=copied></span></div>
<div class=shot><h3>Overall</h3><p class=note>Anything about the direction as a whole.</p><textarea data-id="overall" placeholder="Overall verdict"></textarea></div>
"""

TAIL = """<script>
const KEY = 'house-forms-p8b-1115:';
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


def emit_new(sub, w, l, town, lot, tier, x=100.0, y=200.0, form=None):
    """The house as the game emits it (town_house_plan.emit), or a forced form's plan emitted the same way."""
    nodes, edges = [], []
    if form is None:
        made = hp.emit(nodes, edges, "bench", sub, x, y, w, l, 0.0, 0.0, town, wealth=tier, lot=lot)
        return nodes, edges, (made or {}).get("form")
    from db import landmark_plans as lp
    lk = th.lot_key(x, y)
    vkey = f"{town}|{lk}"
    p = hp.plan_town_house(sub, "bench", w, l, mirror_key=lk, town_key=town, wealth=tier, lot=lot, form=form)
    if p is None:
        return nodes, edges, None
    lp.emit_landmark_interior(p, nodes, edges, "bench", x, y, 0.0, 0.0, town, occupant=None,
                              wealth=p["variety"]["wealth"], seed_key=vkey)
    return nodes, edges, p["form"]


def ctx_words(lot):
    if not lot:
        return "free-standing"
    a, b = bool(lot.get("touch_left")), bool(lot.get("touch_right"))
    s = "mid-row" if a and b else ("corner plot" if a != b else "free-standing")
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--old-rev", default="town-layout")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="house_bench_")
    seen = {}
    try:
        old = spb._load_rev(a.old_rev, "backend/db/poi_generator.py", "poi_generator_oldrev", tmp)
        P = [HEAD]
        for sub in KINDS:
            kind = hp.HOUSE_KINDS[sub]
            slug = sub.lower().replace(" ", "_")
            P.append(f"<h2>{sub}</h2>")
            P.append("<h4>Old kit and new, on the same lot</h4>")
            P.append("<p class=note>The same lot of one town: the kit every house of this kind had (left), and the "
                     "house that lot raises now (right).</p>")
            for i, (w, l, lot, words) in enumerate(AB[sub]):
                P.append("<div class=ab>")
                n, e = spb.emit_old(old, sub, w, l, "town_00")
                fn = f"{slug}__old_{i}.png"
                spb.render(n, e, f"{sub}: old kit", f"{w} x {l} m", os.path.join(a.out, fn), "town_00")
                spb.shot(P, fn, f"old kit, {w} x {l} m", "the fixed kit every house of this kind had", f"{sub} old {i}")
                n, e, form = emit_new(sub, w, l, "town_00", lot, "middling")
                fn = f"{slug}__new_{i}.png"
                spb.render(n, e, f"{sub}: new ({form})", f"{w} x {l} m, {words}", os.path.join(a.out, fn), "town_00")
                spb.shot(P, fn, f"new: {form}", f"{w} x {l} m, {words}", f"{sub} new {i}")
                P.append("</div>")
            gw, gl = GALLERY[sub]
            forms = [f for f in hp.KIND_FORMS[kind] if f in hp.forms_for(kind, gw, gl, "middling")]
            P.append(f"<h4>The forms of the {sub.lower()}</h4><p class=note>One house of each form on one "
                     f"{gw} x {gl} m lot (a free-standing lot of one town):</p><ul>")
            for f in hp.KIND_FORMS[kind]:
                P.append(f"<li><b>{f.replace('_', ' ')}</b>: {html.escape(FORM_WORDS[f])}</li>")
            P.append("</ul><div class=many>")
            for f in forms:
                n, e, got = emit_new(sub, gw, gl, "town_00", {}, "middling", form=f)
                if got is None:
                    continue
                fn = f"{slug}__form_{f}.png"
                spb.render(n, e, f"{sub}: {f}", f"{gw} x {gl} m", os.path.join(a.out, fn), "town_00")
                spb.shot(P, fn, f.replace("_", " "), FORM_WORDS[f][:90] + "...", f"{sub} form {f}")
            P.append("</div>")
            mw, ml = MANY[sub]
            P.append(f"<h4>Six {sub.lower()}s in six towns</h4><p class=note>The same {mw} x {ml} m lot in six "
                     f"other towns (new forms only): the lot's place in the row and the town's means as each would be "
                     f"in play. A visitor walking into these should find each one its own.</p><div class=many>")
            for town, lot, tier in ROW:
                n, e, form = emit_new(sub, mw, ml, town, lot, tier)
                seen.setdefault(sub, []).append(form)
                fn = f"{slug}__{town}.png"
                desc = f"{mw} x {ml} m, {ctx_words(lot)}, town's means {tier}"
                spb.render(n, e, f"{sub} in {town}: {form}", desc, os.path.join(a.out, fn), town)
                spb.shot(P, fn, f"{town}: {form}", desc, f"{sub} {town}")
            P.append("</div>")
        P.append(TAIL)
        with open(os.path.join(a.out, "review.html"), "w", encoding="utf-8", newline="") as f:
            f.write("\n".join(P))
        print("forms seen:", json.dumps(seen))
        print("written", os.path.join(a.out, "review.html"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
