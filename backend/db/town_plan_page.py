"""The second town-blueprints review page (town-layout epic, C6).

    backend/.venv/Scripts/python.exe backend/db/town_plan_page.py \
        <settings.json> <showcase.json> <old_blueprints_dir> <out_dir>

  settings.json        the world's places (logs/townlay/settings_greyrockgard.json)
  showcase.json        a list of bench entries ({id, name, kind, seat, setting} plus optional
                       "archetype", "label", "section", "note", "section_intro"); see
                       backend/db/town_plan_showcase.json
  old_blueprints_dir   the first page (its index.json lists the places drawn then, and the PNGs)
  out_dir              receives review.html, before/*.png (copies of the old pictures), after/*.png

Section "Before and after": every place of the old page on hill ground, with a river or coast, or
walled, drawn again by the CURRENT generator and shown beside its old picture. Then the showcase
entries, grouped by their "section" (River loops, Walls by cause, Hill and valley). An entry whose
archetype the generator does not know (or that crashes it) is skipped with a printed warning.

review.html is one self-contained file set: open it from disk, click a picture for full size, type
comments (kept in this browser), "Copy all comments" puts them on the clipboard.
No world DB, no Kuzu, no server: only <out_dir> is written.
"""
import html
import json
import os
import re
import shutil
import sys

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import town_plan as tp  # noqa: E402
from db import town_plan_bench as bench  # noqa: E402
from db.town_plan_render import render_plan  # noqa: E402

BEFORE_AFTER = "Before and after"
SECTION_ORDER = [BEFORE_AFTER, "River loops", "Walls by cause", "Hill and valley"]
INTRO = {
    BEFORE_AFTER: "Places from the first page that stand on hill ground, by a river or the coast, or behind a wall, "
                  "drawn again by the new generator. The old picture is on the left, the new one on the right.",
    "River loops": "Towns and cities built inside the bend of a river, with bridges where the loop is narrow.",
    "Walls by cause": "What is each wall for? Where water or a cliff already defends the place, the stone stops there.",
    "Hill and valley": "Slope shapes the town: lanes follow the contour, cliffs are left bare, the market takes the level ground.",
}


def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")


def facts_line(p):
    f = bench.facts(p)
    out = []
    rd = f.get("roads") or []
    out.append("%d road(s): " % len(rd) + ", ".join("%s at %d°" % (c, round(b)) for b, c in rd))
    r = f.get("river")
    if r:
        out.append("river %s, about %d m wide" % ("through" if r.get("through") else "nearby", round(r.get("width_m") or 0)))
    c = f.get("coast")
    if c:
        out.append("coast" + (" (%s)" % c.get("kind") if isinstance(c, dict) and c.get("kind") else ""))
    rel = f.get("relief") or {}
    out.append(("hill ground" if f.get("on_hills") else "low ground") + ", slope %s" % rel.get("slope"))
    if f.get("woods"):
        out.append("woods %d%%" % round(100 * f["woods"]))
    if f.get("mountains"):
        out.append("mountains near")
    if f.get("seat"):
        out.append("the county seat")
    return "; ".join(out)


def stat_line(c):
    return ", ".join("%s %s" % (k.replace("_", " "), v) for k, v in c.items()
                     if isinstance(v, (int, float, str)) and v is not None)


def draw(p, out_png, label=None):
    """Generate p with the current generator, validate, draw. Returns (layout, breaches)."""
    st = bench.setting_of(p)
    roster = tp.charter_roster(p["id"], p["kind"], st)
    arch = p.get("archetype")
    lay, hf = tp.generate_town_layout(p["id"], p["kind"], st, roster, heightfield=True, archetype=arch)
    errs = tp.validate_layout(lay, st, roster)
    sub = "%s | %s | %s | %d roads%s" % (p["kind"], lay["archetype"], lay["archetype_why"],
                                         len(st.get("roads") or []),
                                         " | KING'S ROAD through" if st.get("kings_road") == "through" else "")
    title = p["name"] + ("  [%s]" % label if label else "")
    render_plan(lay, out_png, hf, title=title, subtitle=sub)
    return lay, errs


def old_picture(old_dir, it):
    cand = "%s_%s.png" % (it["kind"].lower(), slug(it["name"]))
    path = os.path.join(old_dir, cand)
    if os.path.exists(path):
        return path
    pth = it.get("png")
    return pth if pth and os.path.exists(pth) else None


HEAD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Town Blueprints 2</title>
<style>
:root { --bg:#f6f3ec; --fg:#2a2620; --mut:#6d6559; --card:#fffdf8; --line:#ddd5c6; --acc:#8a5a1c; }
@media (prefers-color-scheme: dark) { :root { --bg:#1c1a17; --fg:#ece6da; --mut:#a59b8b; --card:#25221e; --line:#3b362f; --acc:#d9a35a; } }
body { background:var(--bg); color:var(--fg); font:15px/1.5 Georgia, 'Times New Roman', serif; margin:0; padding:24px 16px 80px; }
main { max-width:1500px; margin:0 auto; }
h1 { font-size:26px; margin:0 0 6px; } h2 { font-size:20px; margin:36px 0 10px; border-bottom:1px solid var(--line); padding-bottom:6px; }
h3 { font-size:17px; margin:0 0 2px; } .arch { color:var(--acc); } .syn { color:#b03a2e; font-size:13px; letter-spacing:.04em; }
.lede, .note { color:var(--mut); margin:2px 0 10px; max-width:1000px; }
.grid { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
.shot.pair { grid-column:1 / -1; }
.duo { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
.cap { font:12px/1.4 ui-monospace, Consolas, monospace; color:var(--mut); margin:0 0 3px; text-transform:uppercase; letter-spacing:.05em; }
@media (max-width:1000px) { .grid, .duo { grid-template-columns:1fr; } }
.shot { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:14px; }
img { width:100%; height:auto; border-radius:4px; border:1px solid var(--line); display:block; cursor:zoom-in; }
.stat { font:12px/1.4 ui-monospace, Consolas, monospace; color:var(--mut); margin:4px 0; }
textarea { width:100%; box-sizing:border-box; min-height:54px; margin-top:6px; font:14px/1.4 inherit; background:var(--bg); color:var(--fg); border:1px solid var(--line); border-radius:4px; padding:6px; }
.bar { position:sticky; top:0; background:var(--bg); padding:8px 0; z-index:2; display:flex; gap:10px; align-items:center; border-bottom:1px solid var(--line); }
button { font:inherit; padding:6px 14px; border-radius:6px; border:1px solid var(--acc); background:var(--acc); color:#fff; cursor:pointer; }
#copied { color:var(--mut); }
</style></head><body><main>
<h1>Town blueprints, second round</h1>
<p class=lede>More plans from the changed generator: hills, river loops and wall shapes. Nothing here is in the game yet. Red is the king's road, pale is a local road or lane, dashed plots are spare (not yet built on), a heavy line is a wall (a dashed one a ditch) with gates marked G, grey hatching is bare cliff, and every fifth contour line is drawn heavier. Places marked SYNTHETIC are invented settings, used where the world has no real place of that kind. Click any plan for full size. Comments are kept in this browser; "Copy all comments" puts them on the clipboard to paste back.</p>
<div class=bar><button id=copy>Copy all comments</button><span id=copied></span></div>
<div class=shot><h3>Overall</h3><p class=note>Anything about the direction as a whole.</p><textarea data-id="overall" placeholder="Overall verdict"></textarea></div>
"""

TAIL = """<script>
const KEY = 'town-blueprints2-1113:';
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


def img_html(rel, alt):
    return '<a href="%s" target="_blank"><img src="%s" alt="%s" loading="lazy"></a>' % (rel, rel, html.escape(alt))


def main(argv):
    if len(argv) < 5:
        print(__doc__)
        return 2
    settings_p, show_p, old_dir, out = argv[1:5]
    for d in ("before", "after"):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    places = {p["id"]: p for p in json.load(open(settings_p, encoding="utf-8"))}
    old_idx = json.load(open(os.path.join(old_dir, "index.json"), encoding="utf-8"))["places"]
    show = json.load(open(show_p, encoding="utf-8"))
    if isinstance(show, dict):          # {"entries": [...]} is accepted too
        show = show.get("entries") or []

    sections = {s: [] for s in SECTION_ORDER}
    intros = dict(INTRO)
    skipped = []

    # (a) before and after
    order = {"Village": 0, "Town": 1, "City": 2}
    for it in sorted(old_idx, key=lambda i: (order.get(i["kind"], 9), i["name"])):
        p = places.get(it["id"])
        if not p:
            print("WARNING: old place %s is not in the settings file; skipped" % it["name"])
            continue
        tg = bench.tags_of(p)
        walled = bool((it.get("counts") or {}).get("walls"))
        if not (tg & {"hills", "river", "coast"} or walled):
            continue
        old_png = old_picture(old_dir, it)
        if not old_png:
            print("WARNING: no old picture for %s; skipped" % it["name"])
            continue
        bpath = os.path.join(out, "before", os.path.basename(old_png))
        shutil.copyfile(old_png, bpath)
        fn = "%s_%s.png" % (p["kind"].lower(), slug(p["name"]))
        try:
            lay, errs = draw(p, os.path.join(out, "after", fn))
        except Exception as ex:
            print("WARNING: %s crashed the generator (%r); skipped" % (p["name"], ex))
            skipped.append(p["name"])
            continue
        why = [x for x in ("hills" if "hills" in tg else "", "river" if "river" in tg else "",
                           "coast" if "coast" in tg else "", "walled" if walled else "") if x]
        sections[BEFORE_AFTER].append({
            "name": p["name"], "kind": p["kind"], "pair": True, "old": "before/" + os.path.basename(old_png),
            "new": "after/" + fn, "old_arch": it["archetype"], "arch": lay["archetype"],
            "note": "On the first page because: %s. %s" % (", ".join(why), facts_line(p)),
            "stat": stat_line(bench.counts(lay)), "errs": errs, "label": None})
        print("  before/after %-28s %s -> %s%s" % (p["name"], it["archetype"], lay["archetype"],
                                                  "  BREACH x%d" % len(errs) if errs else ""))

    # (b) the showcase
    for e in show:
        sec = e.get("section") or "Hill and valley"
        if e.get("section_intro"):
            intros[sec] = e["section_intro"]
        arch = e.get("archetype")
        if arch and arch not in tp.ARCHETYPES.get(e["kind"], ()):
            print("WARNING: %s asks for archetype %r, which the generator does not know for a %s; skipped"
                  % (e["name"], arch, e["kind"]))
            skipped.append(e["name"])
            continue
        fn = "show_%s_%s.png" % (slug(e["name"]), arch or "auto")
        try:
            lay, errs = draw(e, os.path.join(out, "after", fn), e.get("label"))
        except Exception as ex:
            print("WARNING: %s crashed the generator (%r); skipped" % (e["name"], ex))
            skipped.append(e["name"])
            continue
        note = e.get("note") or ""
        if arch and lay["archetype"] != arch:
            note += " (Asked for %s; the site could not take it, so the generator drew %s.)" % (
                arch.replace("_", " "), lay["archetype"].replace("_", " "))
        p = e if "seat" in e else dict(e, seat=None)
        sections.setdefault(sec, []).append({
            "name": e["name"], "kind": e["kind"], "pair": False, "new": "after/" + fn,
            "arch": lay["archetype"], "note": (note + " " + facts_line(p)).strip(),
            "stat": stat_line(bench.counts(lay)), "errs": errs, "label": e.get("label")})
        print("  showcase     %-28s %-16s %s%s" % (e["name"], lay["archetype"], e.get("label") or "real",
                                                  "  BREACH x%d" % len(errs) if errs else ""))

    P = [HEAD]
    n = 0
    for sec in list(SECTION_ORDER) + [s for s in sections if s not in SECTION_ORDER]:
        items = sections.get(sec) or []
        if not items:
            continue
        P.append("<h2>%s</h2>" % html.escape(sec))
        if intros.get(sec):
            P.append("<p class=lede>%s</p>" % html.escape(intros[sec]))
        P.append("<div class=grid>")
        for it in items:
            n += 1
            nm = html.escape(it["name"])
            ar = html.escape(it["arch"])
            syn = ' <span class=syn>%s</span>' % html.escape(it["label"]) if it["label"] else ""
            dom = "%s (%s)" % (it["name"], it["arch"]) + (" [%s]" % it["label"] if it["label"] else "")
            if it["pair"]:
                dom = "%s (before %s, after %s)" % (it["name"], it["old_arch"], it["arch"])
                ar_h = html.escape(it["old_arch"].replace("_", " ")) + " &rarr; " + ar.replace("_", " ")
                body = ('<div class=duo><div><p class=cap>Before</p>%s</div><div><p class=cap>After</p>%s</div></div>'
                        % (img_html(it["old"], nm + " before"), img_html(it["new"], nm + " after")))
                cls = "shot pair"
            else:
                ar_h = ar.replace("_", " ")
                body = img_html(it["new"], nm + " plan")
                cls = "shot"
            warn = ("<div class=stat>INVARIANT BREACHES: %s</div>" % html.escape("; ".join(it["errs"][:3]))) if it["errs"] else ""
            P.append('<div class="%s"><h3>%s <span class=arch>%s</span>%s</h3>\n<p class=note>%s</p>\n%s\n'
                     '<div class=stat>%s</div>%s\n<textarea data-id="%s" placeholder="Comment on %s"></textarea></div>'
                     % (cls, nm, ar_h, syn, html.escape(it["note"]), body, html.escape(it["stat"]), warn,
                        html.escape(dom, quote=True), nm))
        P.append("</div>")
    P.append(TAIL)
    with open(os.path.join(out, "review.html"), "w", encoding="utf-8", newline="") as f:
        f.write("\n".join(P))
    print("written %d items to %s%s" % (n, os.path.join(out, "review.html"),
                                        ("; skipped: " + ", ".join(skipped)) if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
