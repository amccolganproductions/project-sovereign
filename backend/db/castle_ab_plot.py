"""Castle A/B plan-view pictures (P2, rewritten for P4c C7).

Usage:
    backend/.venv/Scripts/python.exe backend/db/castle_ab_plot.py <out_dir>          # the 20 fixture pairs
    backend/.venv/Scripts/python.exe backend/db/castle_ab_plot.py --survey           # list every fixture fort
    backend/.venv/Scripts/python.exe backend/db/castle_ab_plot.py <out_dir> --pairs 4b9b3333,v14   # chosen forts

The pairs come from the COMMITTED fixtures (`castle_fixtures.load()`): BEFORE is the same fort planned with no
site (today's flat castle), AFTER the fort on its ground. Every block is drawn as the client draws it: the keep's
massing as `keep_dims.serve_keep` serves it (true oriented outlines, not axis-aligned bounds), the curtain's
runs, towers and gate, the moat (water, or an open dry ditch), the river channel, the grounds' path tree, a
joined castle's town junctions, all over the site's ground (hillshade, contours, water). North is up (the
compass: bearing 0 is -z, as castle_site reads it).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import os
import sys
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):    # (E1 review: no temp dir made, and left, when the caller set one)
    os.environ["SOVEREIGN_WORLD_DIR"] = tempfile.mkdtemp(prefix="castle_ab_")

from db import castle_envelope as ce  # noqa: E402
from db import castle_fixtures as cfx  # noqa: E402
from db import castle_grounds as cg  # noqa: E402
from db import castle_moat as cm  # noqa: E402
from db import castle_plan as cp  # noqa: E402
from db import castle_site as cs  # noqa: E402
from db import keep_dims as kd  # noqa: E402
from db.castle_grammar.curtain import RING_ARCHES, is_curtain_room  # noqa: E402

# the 20 pairs: fort-id suffixes from the fixtures (forts) or "v<i>" for a water variant, chosen by --survey
PAIRS: tuple[str, ...] = (
    # unwalled keep: ridge, scarp, spur (joined), river, flat with and without water, flat beside its town, scarp beside its town
    "4b9b3333", "0eae5f92", "00c0de6b", "v14", "04f8514e", "9e4bd7ad", "6faaa941", "3d7fd080",
    # walled at birth: flat wet moat / dry, river wet + channel / dry, coast, scarp x2, spur ditch, in a town x2
    "274c536c", "0a4c07f1", "af85b325", "v18", "v16", "v7", "b869378f", "v12", "c6c438f2", "42e903bf", "69600946",
    # ring castle (the one the fixtures hold), beside its town
    "98c7fb3a",
)

BG = (232, 230, 220)
FLAT_GROUND = (206, 214, 184)
TEXT = (34, 32, 30)
KEEP_FILL, KEEP_OUT = (150, 140, 132), (46, 40, 36)
WALL_FILL, TOWER_FILL, GATE_FILL = (96, 90, 86), (74, 68, 64), (150, 66, 50)
RANGE_FILL = (170, 158, 146)
ROAD_KINGS, ROAD_TRACK, ROAD_APPROACH = (176, 82, 54), (150, 104, 56), (196, 120, 44)
WATER = (64, 116, 178)
DITCH = (96, 64, 40)
OUTBLD_FILL, OUTBLD_OUT = (190, 154, 112), (96, 70, 44)
GARDEN_FILL = (138, 178, 108)
RESERVED = (168, 96, 28)
JUNCTION = (200, 30, 120)


def _font(sz):
    for name in ("arialbd.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, sz)
        except OSError:
            continue
    return ImageFont.load_default()


def _dashed(draw, pts, color, width=2, closed=True, dash=10.0, gap=6.0):
    n = len(pts)
    for i in range(n if closed else n - 1):
        (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % n]
        d = math.hypot(x1 - x0, y1 - y0)
        pos = 0.0
        while d > 1e-6 and pos < d:
            e = min(d, pos + dash)
            draw.line([(x0 + (x1 - x0) * pos / d, y0 + (y1 - y0) * pos / d),
                       (x0 + (x1 - x0) * e / d, y0 + (y1 - y0) * e / d)], fill=color, width=width)
            pos += dash + gap


def _ground_image(hf, wet, px):
    """Hillshaded, tinted, contoured ground (and its water) as an RGB px x px image; z runs down the page."""
    S = hf.shape[0]
    z = ndimage.zoom(hf.astype(np.float64), px / S, order=1)
    lo, hi = float(z.min()), float(z.max())
    t = (z - lo) / max(1e-6, hi - lo)
    low, high = np.array([180, 200, 150]), np.array([222, 204, 164])
    rgb = low[None, None, :] * (1 - t[..., None]) + high[None, None, :] * t[..., None]
    gy, gx = np.gradient(z, S / px)
    n = np.sqrt(gx ** 2 + gy ** 2 + 1.0)
    shade = np.clip(((gx * 0.5 + gy * 0.5 + 0.7) / n) * 1.0, 0.0, 1.4)       # light from the north-west
    rgb = np.clip(rgb * (0.55 + 0.45 * shade[..., None] / 0.9), 0, 255)
    span = hi - lo
    step = 1.0 if span <= 8 else 2.0 if span <= 18 else 5.0 if span <= 45 else 10.0
    lvl = np.floor(z / step)
    edge = np.zeros(z.shape, dtype=bool)
    edge[:, 1:] |= lvl[:, 1:] != lvl[:, :-1]
    edge[1:, :] |= lvl[1:, :] != lvl[:-1, :]
    idx = edge & (np.floor(z / (step * 5.0)) != np.roll(np.floor(z / (step * 5.0)), 1, axis=0))
    rgb[edge] = rgb[edge] * 0.62 + np.array([110, 84, 52]) * 0.38
    rgb[idx & edge] = np.array([96, 66, 38])
    if wet is not None and wet.any():
        w = np.asarray(Image.fromarray((wet * 255).astype(np.uint8)).resize((px, px), Image.NEAREST)) > 127
        rgb[w] = rgb[w] * 0.35 + np.array(WATER) * 0.65
    return Image.fromarray(rgb.astype(np.uint8)), (lo, hi, step)


def _shape_polys(g):
    return [g] if g.geom_type == "Polygon" else list(getattr(g, "geoms", []))


def render(case, out_path, title, lines, px=900, view=None):
    """case: {layout, plan, hf, wet, massing}. The picture is px wide, px + header tall. `view` (m): the square drawn,
    shared by a pair so BEFORE and AFTER are at ONE scale about the keep (the grounds' sizes differ)."""
    layout, plan = case["layout"], case["plan"]
    S = float(layout.get("size") or 100.0)
    head, pad = 112, 14
    img = Image.new("RGB", (px, px + head + 56), BG)
    draw = ImageDraw.Draw(img)
    f_t, f_s, f_l = _font(20), _font(14), _font(11)
    m_px = px - 2 * pad
    view = float(view or S)
    k = m_px / view
    ox, oy = pad, head
    gx0, gy0, gm = ox + (view - S) / 2.0 * k, oy + (view - S) / 2.0 * k, int(round(S * k))

    def P(x, z):
        return (gx0 + x * k, gy0 + z * k)

    if case["hf"] is not None:
        gimg, (zlo, zhi, zstep) = _ground_image(case["hf"], case["wet"], gm)
        img.paste(gimg, (int(gx0), int(gy0)))
        gnote = f"ground {zlo:.1f}..{zhi:.1f} m, contour {zstep:g} m"
    else:
        draw.rectangle([gx0, gy0, gx0 + gm, gy0 + gm], fill=FLAT_GROUND)
        gnote = "flat template ground (no site)"
    gnote += f"; grounds {S:.0f} m square (outlined)"
    draw.rectangle([gx0, gy0, gx0 + gm, gy0 + gm], outline=(90, 90, 80), width=2)

    def poly(g, fill=None, outline=None, width=1):
        for pg in _shape_polys(g):
            if pg.is_empty:
                continue
            draw.polygon([P(*q) for q in pg.exterior.coords], fill=fill, outline=outline)

    def water_poly(g, color):
        m = Image.new("L", img.size, 0)
        md = ImageDraw.Draw(m)
        for pg in _shape_polys(g):
            if pg.is_empty:
                continue
            md.polygon([P(*q) for q in pg.exterior.coords], fill=255)
            for h in pg.interiors:
                md.polygon([P(*q) for q in h.coords], fill=0)
        img.paste(Image.new("RGB", img.size, color), (0, 0), m.point(lambda v: int(v * 0.8)))

    # the reserved would-be curtain (an unwalled keep): tinted band, dashed
    rc = layout.get("reserved_curtain")
    if isinstance(rc, dict) and not plan.get("curtain"):
        c0 = S / 2.0
        for ring in rc.get("outlines") or ():
            pts = [P(c0 + float(q[0]), c0 + float(q[1])) for q in ring]
            if len(pts) >= 3:
                _dashed(draw, pts, RESERVED, 2)
    # the moat, the river channel
    moat = layout.get("moat")
    if moat:
        if moat.get("source") == "ditch":
            _dashed(draw, [P(*q) for q in moat["line"]], DITCH, max(3, int(moat["width"] * k)), closed=bool(moat.get("closed")), dash=14, gap=4)
        else:
            water_poly(cm.water_shape(moat), WATER)
        ch = moat.get("channel_to_river")
        if ch:
            draw.line([P(ch["x1"], ch["z1"]), P(ch["x2"], ch["z2"])], fill=WATER, width=max(2, int(ch["w"] * k)))
        for br in moat.get("bridges") or ():
            draw.line([P(br["x1"], br["z1"]), P(br["x2"], br["z2"])], fill=(120, 84, 48), width=max(3, int(br["w"] * k)))
    # the paths
    for seg in layout.get("roads") or []:
        kr = seg.get("type") == "kings_road"
        w = max(2, int(round((4.0 if kr else 2.2) * k)))
        draw.line([P(seg["x1"], seg["z1"]), P(seg["x2"], seg["z2"])], fill=ROAD_KINGS if kr else ROAD_TRACK, width=w)
    # the lots (outbuildings, gardens, the template ring), oriented
    keep_lot = None
    for b in layout.get("buildings") or []:
        if b.get("name") == "Keep":
            keep_lot = b
            continue
        sh, cx, cz = b.get("shape"), float(b["x"]), float(b["z"])
        if sh == "moat":
            continue
        if sh in ("well", "tower") and sh != "tower":
            r = max(3.0, b["w"] / 2.0 * k)
            c = P(cx, cz)
            draw.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], fill=WATER, outline=KEEP_OUT)
            continue
        if sh == "tower":
            r = b["w"] / 2.0 * k
            c = P(cx, cz)
            draw.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], fill=TOWER_FILL, outline=KEEP_OUT, width=2)
            continue
        g = cg._lot_poly(b, 0.0)
        fill = {"garden": GARDEN_FILL, "wall": WALL_FILL, "gate": GATE_FILL}.get(sh, OUTBLD_FILL)
        poly(g, fill=fill, outline=KEEP_OUT if sh in ("wall", "gate") else OUTBLD_OUT)
        if sh not in ("garden", "wall", "gate"):
            lb = str(b.get("name") or "")[:11]
            if lb:
                c = P(cx, cz)
                draw.text((c[0] - 22, c[1] - 6), lb, fill=TEXT, font=f_l)
    # the keep's massing: true oriented blocks (the served massing: serve_keep), the curtain's runs
    if keep_lot is not None:
        massing = case["massing"]
        if massing:
            walls = [m for m in massing if m.get("kind") == "wall"]
            for a, b, T, _h in cm.wall_runs(walls):
                s = cm._run_shape(a, b, T, foot=False)
                if s is not None:
                    poly(cm._to_layout(s, keep_lot), fill=WALL_FILL, outline=KEEP_OUT)
            order = {"range": 0, "keep": 1, "tower": 2, "gate": 3}
            for m in sorted((m for m in massing if m.get("kind") != "wall"), key=lambda m: order.get(m.get("kind"), 0)):
                s = cm._block_shape(m, foot=False)
                if s is None or s.is_empty:
                    continue
                kind = m.get("kind")
                fill = (TOWER_FILL if kind == "tower" else GATE_FILL if kind == "gate"
                        else KEEP_FILL if kind == "keep" else RANGE_FILL)
                poly(cm._to_layout(s, keep_lot), fill=fill, outline=KEEP_OUT)
        else:
            poly(cg._lot_poly(keep_lot, 0.0), fill=KEEP_FILL, outline=KEEP_OUT)
        c = P(float(keep_lot["x"]), float(keep_lot["z"]))
        draw.text((c[0] - 14, c[1] - 6), "Keep", fill=(250, 248, 242), font=f_l)
    # a joined castle's town junctions and gate (hard vertices of the curtain)
    st = plan.get("site") or {}
    jt, sh = st.get("joint") or {}, st.get("shift") or [0.0, 0.0]
    beyond = []
    for q in list(jt.get("junctions") or []) + ([jt["gate"]] if jt.get("gate") else []):
        gx, gz = float(q[0]) + sh[0], float(q[1]) + sh[1]
        if not (S / 2.0 - view / 2.0 <= gx <= S / 2.0 + view / 2.0 and S / 2.0 - view / 2.0 <= gz <= S / 2.0 + view / 2.0):
            beyond.append(f"({gx:.0f}, {gz:.0f})")
            continue
        c = P(gx, gz)
        draw.ellipse([c[0] - 6, c[1] - 6, c[0] + 6, c[1] + 6], fill=JUNCTION, outline=(255, 255, 255), width=2)
    # header, compass, scale bar, legend (what ran past the grounds' square is wiped: it is not drawn)
    draw.rectangle([0, 0, px, oy - 1], fill=BG)
    draw.rectangle([0, oy + m_px + 1, px, img.size[1]], fill=BG)
    draw.rectangle([0, oy, ox - 1, oy + m_px], fill=BG)
    draw.rectangle([ox + m_px + 1, oy, px, oy + m_px], fill=BG)
    draw.rectangle([ox, oy, ox + m_px, oy + m_px], outline=(150, 150, 140), width=1)
    draw.rectangle([gx0, gy0, gx0 + gm, gy0 + gm], outline=(90, 90, 80), width=2)
    if beyond:
        lines = list(lines) + ["town junctions beyond the view (not drawn): " + " ".join(beyond)]
    draw.text((16, 8), title, fill=TEXT, font=f_t)
    for i, ln in enumerate(lines):
        draw.text((16, 36 + 18 * i), ln, fill=(70, 66, 60), font=f_s)
    draw.text((px - 70, head + 8), "N ^", fill=TEXT, font=f_s)
    by = head + m_px + 22
    draw.line([(ox, by), (ox + 20 * k, by)], fill=TEXT, width=3)
    draw.text((ox + 20 * k + 6, by - 8), "20 m", fill=TEXT, font=f_l)
    draw.text((ox + 20 * k + 50, by - 8), gnote, fill=(70, 66, 60), font=f_l)
    draw.text((ox, by + 12), "blue = water   dark brown dashes = dry rock-cut ditch   red = king's road   brown = paths   magenta = town junction"
              "   dark grey = curtain and towers", fill=(70, 66, 60), font=f_l)
    draw.text((ox, by + 26), "thin dashed orange = the line a curtain would take if one is built (no wall stands there yet)",
              fill=(70, 66, 60), font=f_l)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    img.save(out_path, "PNG")


# ---------------------------------------------------------------------------
# the cases
# ---------------------------------------------------------------------------

def forts(fx):
    """Every fixture fort, then every water variant (a fort of its base's envelope and joint)."""
    base = {f["id"]: f for f in fx["forts"]}
    out = list(fx["forts"])
    for i, v in enumerate(fx["variants"]):
        b = base[v["base"]]
        out.append({"id": v["id"], "setting": v["setting"], "envelope": b["envelope"], "town_joint": b["town_joint"],
                    "variant": i, "base": v["base"]})
    return out


def at_tier(f, tier):
    """(PLAN_CT2 P0) The fixture fort as a castle of another tier (every fixture is tier 2): same ground, same envelope,
    its setting's tier replaced, so ~6 forts solve at tier 3, 4 and 5 (`--tier N`). tier None: the fort itself."""
    if tier is None:
        return f
    return dict(f, setting=dict(f["setting"], tier=int(tier)))


def build_case(fx, f, site, plan=None):
    st, jt = f["setting"], f["town_joint"]
    env = dict(f["envelope"])
    with contextlib.redirect_stdout(io.StringIO()):
        p = plan or cp.solve_plan(f["id"], cp.synthetic_manifest(int(st["tier"])), {}, envelope=env,
                          site_src={"setting": st, "joint": jt} if site else None)
        # (PLAN_T W2) as play builds it (generate_on_demand.ensure_poi_grounds_layout): a joined castle's lots
        # read its town's natural ground (the fixture's crop, the joint moved into the crop's frame; none
        # kept: its own site's, the ground drawn below); then the scene ground and the moat's ring are
        # stamped on the layout BEFORE it is served, so the served moat is play's (T4)
        on_site = bool(site and isinstance(p.get("site"), dict))
        crop = cfx.town_crop(fx, f["id"]) if (on_site and jt) else None
        jt2 = thf = ground = None
        if crop is not None:
            thf, (ox, oz) = crop
            jt2 = dict(jt, centre=[float(jt["centre"][0]) - ox, float(jt["centre"][1]) - oz],
                       junctions=[[q[0] - ox, q[1] - oz] for q in jt["junctions"]],
                       gate=([jt["gate"][0] - ox, jt["gate"][1] - oz] if jt.get("gate") else None))
        if on_site and jt:
            got = cs.natural_ground(f["id"], st, p, int(round(float(p["grounds_size"]))), jt2, thf)
            ground = got[0] if got else None
        lay0 = cg.build_castle_grounds_layout(f["id"], f["id"], 0.0, 0.0, plan=p, envelope=env, ground=ground)
        hf = wet = None
        if on_site:
            hf, ter = cs.scene_ground(f["id"], st, p, lay0, jt2, thf)
            if ter:
                lay0["terrace"] = ter
                cm.stamp_ring(lay0, p, f["id"], st, jt2, thf)
            if crop is None:
                win = (p.get("site") or {}).get("window")      # (site-window: the square its plan was cut at)
                P, _ = cs.build(f["id"], st, int(round(float(lay0["size"]))), window=bool(win), at=(win or {}).get("origin"))
                wet = np.asarray(P.wet, dtype=bool)
                sh = (p.get("site") or {}).get("shift") or [0.0, 0.0]
                if max(abs(float(v)) for v in sh) > 3.0:      # (a castle on its brink: the scene's window moved)
                    c_ = P.c
                    wet = ndimage.shift(wet.astype(float), (sh[1] / c_, sh[0] / c_), order=0, mode="nearest") > 0.5
        keep = next(b for b in lay0["buildings"] if b["name"] == "Keep")
        srv = kd.serve_keep(p)       # (the plan the client is served: true blocks, never the lot's bounds)
        massing = srv["massing"] if srv else keep.get("massing")
        # (S10) the keep's door as world_api._serve_castle_grounds finds it
        ent, kdoor = keep.get("entrance"), None
        if isinstance(ent, (list, tuple)) and len(ent) == 2:
            off = cg.keep_exterior_door((float(ent[0]), float(ent[1])), massing)
            if off is not None:
                th = math.radians(keep.get("angle", 0.0) or 0.0)
                kdoor = [keep["x"] + off[0] * math.cos(th) - off[1] * math.sin(th),
                         keep["z"] + off[0] * math.sin(th) + off[1] * math.cos(th)]
        lay = cg.serve_grounds_layout(lay0, p, massing, kdoor, f["id"])
    return {"plan": p, "layout": lay, "massing": massing, "hf": hf, "wet": wet}


def describe(f, case):
    p, lay = case["plan"], case["layout"]
    rd = ((p.get("site") or {}).get("reading")) or {}
    arch = p.get("archetype", "legacy")
    fp = ce.footprint(p)
    kind = ("ring castle" if arch in RING_ARCHES else "walled at birth" if fp["walled_at_birth"] else "unwalled keep")
    moat = lay.get("moat")
    mo = ("no moat" if not moat else ("dry ditch across the neck" if rd.get("neck_deg") is not None
                                      else "dry ditch all round" if moat.get("closed") else "dry ditch, open to the drops")
          if moat.get("source") == "ditch"
          else "wet moat joined to the river" if moat.get("channel_to_river") else "wet moat")
    return {"kind": kind, "ground": rd.get("kind", "flat"), "tier": int(f["setting"]["tier"]), "arch": arch,
            "moat": mo, "joined": bool(f["town_joint"]), "curtain": bool(p.get("curtain")),
            "reading": rd}


def house_keys(p):
    """The house's rooms (castle_terrain_probe's own test): the curtain's rooms and the gate passage move with the wall."""
    gates = ("gate_passage", "outer_gate", "barbican_gate")
    return sorted(r["key"] for r in p["rooms"] if not is_curtain_room(r, p.get("archetype"))
                  and not (r["key"] in gates and r["key"] == p["entrance"]["room"]))


def same_rooms(pb, pa):
    """(archetype identical, the house's rooms identical, their count): the site must change neither."""
    kb, ka = house_keys(pb), house_keys(pa)
    return pb.get("archetype") == pa.get("archetype"), kb == ka, len(ka)


# what each AFTER picture shows after the look fix (P4c L1-L4; the renderer's own eye), by pair key
NOTES = {
    "4b9b3333": "The outbuildings stand round the keep inside its would-be curtain (its terrace); the king's road comes in from the east to the keep's door.",
    "0eae5f92": "Outbuildings inside the would-be curtain, backs to its line; the king's road runs straight in from the north to the door. The scarp is far off to the south-east.",
    "00c0de6b": "Outbuildings round the keep on the town's terrace; the king's road leaves for the town to the south-west. The would-be curtain (dashed) still runs past the grounds' square.",
    "v14": "Outbuildings inside the would-be curtain, clear of the river's bank; the road comes in from the south-west to the door.",
    "04f8514e": "One straight bridge from the door over the moat (no tangle). Outbuildings that would not fit inside the dashed line stand close round it. The king's road still winds round the north to reach the bridge: the grounds are small.",
    "9e4bd7ad": "One straight bridge at the door; outbuildings in the ring between moat and would-be curtain. The road comes round the east side to the door.",
    "6faaa941": "Outbuildings inside the would-be curtain; the king's road goes out east toward the town.",
    "3d7fd080": "Outbuildings inside the would-be curtain; the road reaches the town junction (north-west). The town ground drawn here is nearly flat although the reading says scarp.",
    "274c536c": "Stables, smithy, kennels, barracks, chapel and storehouse in the bailey; one bridge at the gate, the road meeting it head on and stopping there.",
    "0a4c07f1": "Stables, smithy, barracks and kennels in the bailey; the storehouse and gardens just outside by the gate; the chapel found no room.",
    "af85b325": "All outbuildings in the bailey; the road stops at the gate on one bridge, head on.",
    "v18": "All outbuildings in the bailey, off the river's bank; one bridge at the gate and the king's road stops there (no road through the ward).",
    "v16": "All outbuildings in the bailey; the road stops at the gate.",
    "v7": "All outbuildings in the bailey, off the shore; the road stops at the gate.",
    "b869378f": "Now on its brink: the north wall runs along the plateau's edge with the drop to the north-east. Outbuildings in the bailey, one garden by the gate. The ground past the read square (top and right edges) is a smoothed continuation, not real terrain.",
    "v12": "The ground is too small for this house (it already stands at its brink): the ward holds the barracks, chapel and storehouse; the rest found no room and were left out.",
    "c6c438f2": "Outbuildings in the bailey; the king's road crosses the neck ditch on one bridge, head on, and stops at the gate.",
    "42e903bf": "Outbuildings in the bailey; the road stops at the gate with the town junction right outside it. No track runs along the wall.",
    "69600946": "The road now reaches the town junction. Stables and storehouse in the bailey, kennels and gardens just outside by the gate; barracks, smithy and chapel found no room beside the tower keep.",
    "98c7fb3a": "The road now reaches the town junction (south-east). The ring house has no bailey: its outbuildings stand round it, near its gate.",
}

PAGE_CSS = """
:root{--bg:#f3f1ea;--fg:#22201c;--mut:#6a665e;--card:#fff;--bd:#d6d1c4;--ac:#7a4a1c}
@media (prefers-color-scheme:dark){:root{--bg:#1d1c19;--fg:#ece8dd;--mut:#a39e90;--card:#27251f;--bd:#3d3a31;--ac:#e0a560}}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,Segoe UI,sans-serif}
main{max-width:1240px;margin:0 auto;padding:20px 16px 60px}
h1{font-size:22px;margin:0 0 6px}.lead{color:var(--mut);max-width:860px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:8px;margin:22px 0;padding:14px}
.card h2{font-size:17px;margin:0 0 2px}.meta{color:var(--mut);font-size:13px;margin-bottom:8px}
.ok{color:#2f7d3a;font-weight:600}.bad{color:#b3261e;font-weight:600}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.pair figure{margin:0}.pair figcaption{font-size:12px;color:var(--mut);margin-bottom:3px}
.pair img{width:100%;height:auto;border:1px solid var(--bd);border-radius:4px;display:block}
.note{font-size:13px;margin:8px 0 0;padding:6px 10px;border-left:3px solid var(--ac)}
textarea{width:100%;box-sizing:border-box;min-height:64px;margin-top:8px;padding:8px;font:inherit;background:var(--bg);color:var(--fg);border:1px solid var(--bd);border-radius:6px}
button{font:inherit;padding:7px 14px;border-radius:6px;border:1px solid var(--ac);background:var(--ac);color:#fff;cursor:pointer}
.bar{position:sticky;top:0;background:var(--bg);padding:8px 0;border-bottom:1px solid var(--bd);z-index:2}
@media(max-width:760px){.pair{grid-template-columns:1fr}}
"""

PAGE_JS = """
const K='castle_ab2_comments';let saved={};try{saved=JSON.parse(localStorage.getItem(K)||'{}')}catch(e){}
document.querySelectorAll('textarea').forEach(t=>{t.value=saved[t.dataset.k]||'';t.addEventListener('input',()=>{saved[t.dataset.k]=t.value;try{localStorage.setItem(K,JSON.stringify(saved))}catch(e){}})});
document.getElementById('copy').addEventListener('click',async()=>{
 const out=[...document.querySelectorAll('textarea')].filter(t=>t.value.trim()).map(t=>t.dataset.t+'\\n'+t.value.trim()).join('\\n\\n');
 const msg=document.getElementById('msg');
 try{await navigator.clipboard.writeText(out||'(no comments)');msg.textContent='Copied '+(out?out.split('\\n\\n').length:0)+' comment(s).'}
 catch(e){const w=document.createElement('textarea');w.value=out;document.body.appendChild(w);w.select();document.execCommand('copy');w.remove();msg.textContent='Copied.'}
});
"""


def write_page(out_dir, meta):
    import html as H
    cards = []
    for m in meta:
        ok = m["arch_ok"] and m["rooms_ok"]
        ident = (f'<span class="{"ok" if ok else "bad"}">archetype {"identical" if m["arch_ok"] else "CHANGED"}, '
                 f'house rooms {"identical" if m["rooms_ok"] else "CHANGED"} ({m["rooms"]}) before and after</span>')
        note = f'<div class="note"><b>What it shows now:</b> {H.escape(NOTES[m["key"]])}</div>' if m["key"] in NOTES else ""
        title = f'{m["n"]:02d} &middot; {H.escape(m["kind"])} &middot; {H.escape(m["ground"])} ground' + (" &middot; beside its town" if m["joined"] else "")
        cards.append(f"""<section class="card"><h2>{title}</h2>
<div class="meta">tier {m["tier"]} &middot; {H.escape(m["arch"])} &middot; {H.escape(m["moat"])} &middot; fixture {H.escape(m["key"])} &middot; {ident}</div>
<div class="pair">
<figure><figcaption>BEFORE: today's castle, no site (flat template)</figcaption><a href="{m["name"]}_before.png" target="_blank"><img loading="lazy" src="{m["name"]}_before.png" alt="before {m["n"]}"></a></figure>
<figure><figcaption>AFTER: the same castle on its ground</figcaption><a href="{m["name"]}_after.png" target="_blank"><img loading="lazy" src="{m["name"]}_after.png" alt="after {m["n"]}"></a></figure>
</div>{note}
<textarea data-k="{m["name"]}" data-t="{m["n"]:02d} {H.escape(m["key"])} ({H.escape(m["kind"])}, {H.escape(m["ground"])})" placeholder="Your comment on pair {m["n"]:02d}"></textarea></section>""")
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Castle A/B 2</title><style>{PAGE_CSS}</style></head><body><main>
<h1>Castles on their ground: before and after (plan view)</h1>
<p class="lead">Each pair is ONE castle, drawn at one scale about the keep. <b>Before</b> is today's castle, no site (flat ground, the template).
<b>After</b> is the same fort on its ground: its curtain follows the land, the ground is shaded with contour lines (blue is water), the moat or rock-cut ditch
only where the site allows it, the river channel where a moat meets a river, one tree of paths from the gate, and (beside a town) the town's junctions in magenta.
The picture is the plan as the server serves it, every block at its true turned outline. The house (its rooms and archetype) must not change; each pair says so.
<b>Judge:</b> is the castle plausibly on that ground; does the wall follow the land; is the moat only where water would be; do the paths go where a person would walk;
and anything you would not expect in play. Click a picture for full size.</p>
<div class="bar"><button id="copy">Copy all comments</button> <span id="msg" class="meta"></span></div>
{"".join(cards)}</main><script>{PAGE_JS}</script></body></html>"""
    with open(os.path.join(out_dir, "review.html"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(doc)


def survey(fx):
    rows = []
    for f in forts(fx):
        a = build_case(fx, f, True)
        d = describe(f, a)
        rows.append((f, d))
        tag = f"v{f['variant']}" if "variant" in f else f["id"][-8:]
        print(f"{tag:>10} t{d['tier']} {d['kind']:<15} {d['ground']:<6} {d['arch']:<18} {d['moat']:<30} "
              f"{'JOINED' if d['joined'] else ''}")
    return rows


def key_of(f):
    return f"v{f['variant']}" if "variant" in f else f["id"][-8:]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Render castle A/B plan-view pairs from the committed fixtures.")
    ap.add_argument("out_dir", nargs="?")
    ap.add_argument("--survey", action="store_true", help="list every fixture fort and exit")
    ap.add_argument("--pairs", help="comma list of keys (fort id suffix or vN) overriding PAIRS")
    ap.add_argument("--tier", type=int, choices=(1, 2, 3, 4, 5), help="solve every chosen fort at this tier (fixtures are tier 2)")
    args = ap.parse_args(argv)
    fx = cfx.load()
    if args.survey:
        survey(fx)
        return 0
    if not args.out_dir:
        ap.error("provide an output directory")
    want = [s for s in (args.pairs.split(",") if args.pairs else PAIRS) if s]
    by = {key_of(f): f for f in forts(fx)}
    os.makedirs(args.out_dir, exist_ok=True)
    meta = []
    for n, key in enumerate(want, 1):
        f = at_tier(by[key], args.tier)
        b, a = build_case(fx, f, False), build_case(fx, f, True)
        d = describe(f, a)
        arch_ok, rooms_ok, nr = same_rooms(b["plan"], a["plan"])
        ident = (f"archetype {'IDENTICAL' if arch_ok else 'CHANGED'}, house rooms {'IDENTICAL' if rooms_ok else 'CHANGED'} "
                 f"({nr}) before and after")
        name = f"ab_{n:02d}_{key}"
        what = f"{d['kind']} | {d['ground']} ground{' | beside its town' if d['joined'] else ''} | tier {d['tier']} | {d['arch']}"
        view = max(float(b["layout"]["size"]), float(a["layout"]["size"]))
        render(b, os.path.join(args.out_dir, name + "_before.png"), f"{n:02d} {key}  BEFORE (no site, flat)",
               [what, "today's castle: the template on flat ground", ident], view=view)
        render(a, os.path.join(args.out_dir, name + "_after.png"), f"{n:02d} {key}  AFTER (on its ground)",
               [what, f"{d['moat']}", ident], view=view)
        meta.append({"n": n, "key": key, "id": f["id"], "name": name, "kind": d["kind"], "ground": d["ground"],
                     "tier": d["tier"], "arch": d["arch"], "moat": d["moat"], "joined": d["joined"],
                     "arch_ok": arch_ok, "rooms_ok": rooms_ok, "rooms": nr})
        print(f"{name}: {what} | {d['moat']} | {ident}")
    with open(os.path.join(args.out_dir, "pairs.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1)
    write_page(args.out_dir, meta)
    return 0


if __name__ == "__main__":
    sys.exit(main())
