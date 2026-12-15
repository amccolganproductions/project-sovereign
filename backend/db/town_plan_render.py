"""Draw a layout v2 dict (db/town_plan.py) to a PNG plan (town-layout epic, phase B1).

    render_plan(layout, path, heightfield=None, px=1400, title=None)

North is up (layout -z at the top), x to the right, as the county map. Drawn at twice the size
and scaled down, PIL only (the venv has no matplotlib). Pure: reads the dict, writes one file.
"""
from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont

KIND_TINT = {"Village": (184, 206, 146), "Town": (190, 204, 150), "City": (194, 202, 156)}
TOFT = (214, 214, 170)
GROUND_TINT = {"grass": (0, 0, 0), "heath": (18, -6, -10), "rock": (8, -8, 2),
               "forest": (-25, -8, -25), "mud": (10, -5, -20), "sand": (25, 15, -10)}
PATCH = {"woods": (92, 128, 74), "fields": (222, 214, 158), "mud": (170, 156, 118),
         "sand": (232, 220, 170), "rock": (165, 160, 150), "scarp": (158, 150, 138)}
DISTRICT_COLORS = {"Temple": (150, 92, 190), "Commercial": (214, 160, 52), "Industrial": (160, 98, 52),
                   "Port": (52, 120, 190), "Residential": (190, 90, 70)}
ROAD_STYLE = {   # (fill, casing, width m)
    "kings_road": ((176, 64, 44), (90, 30, 20), 10.0),
    "arterial": ((232, 196, 120), (120, 90, 50), 8.0),
    "street": ((240, 222, 170), (130, 105, 70), 6.0),
    "lane": ((236, 226, 196), (150, 130, 100), 4.0),
    "track": ((214, 196, 150), (150, 130, 100), 3.0),
}
WATER = (110, 160, 205)
WATER_EDGE = (60, 100, 150)


def _font(sz):
    for name in ("arialbd.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, sz)
        except OSError:
            continue
    return ImageFont.load_default()


def _wall_lines(wl):
    """The stone actually built: `lines` (open curtains, the v2.1 contract) when the layout has them,
    else `line`. Each is drawn as given; an open curtain is never closed."""
    return wl.get("lines") or wl.get("line") or []


def _tower(t):
    """A tower as (x, z, kind): [x, z], [x, z, kind] or {"x", "z", "kind"}; kind defaults to interval."""
    if isinstance(t, dict):
        return float(t["x"]), float(t["z"]), t.get("kind") or "interval"
    return float(t[0]), float(t[1]), (t[2] if len(t) > 2 and isinstance(t[2], str) else "interval")


def _shift(c, d):
    return tuple(int(max(0, min(255, a + b))) for a, b in zip(c, d))


def _view(layout, S):
    """The square the main panel shows: the whole map, or (when the place fills little of it)
    the built area with a margin - the full map then goes in an overview inset."""
    pts = []
    for p in layout.get("plots") or []:
        pts.extend(p["poly"])
    wl = layout.get("walls")
    if wl:
        for line in _wall_lines(wl):
            pts.extend(line)
    for f in layout.get("features") or []:
        if f.get("kind") == "castle":
            pts.extend(f["poly"])
    if not pts:
        return 0.0, 0.0, S, False
    a = np.array(pts)
    x0, z0 = a.min(axis=0) - 70.0
    x1, z1 = a.max(axis=0) + 70.0
    side = max(x1 - x0, z1 - z0, 380.0)
    if side > 0.66 * S:
        return 0.0, 0.0, S, False
    cx, cz = (x0 + x1) / 2.0, (z0 + z1) / 2.0
    vx = min(max(cx - side / 2.0, 0.0), S - side)
    vz = min(max(cz - side / 2.0, 0.0), S - side)
    return vx, vz, side, True


def render_plan(layout, path, heightfield=None, px=1400, title=None, subtitle=None, zoom=True):
    S = float(layout["size"])
    SS = 2
    head = 74
    extra = []
    if layout.get("landform"):
        extra.append("landform %s" % layout["landform"])
    if (layout.get("walls") or {}).get("form"):
        extra.append(("walls %s" if layout["walls"].get("built", True) else "wall line (unbuilt) %s")
                     % layout["walls"]["form"])
    if extra:
        subtitle = (subtitle + " | " if subtitle else "") + " | ".join(extra)
    W = px * SS
    H = (px + head) * SS
    M = 14 * SS
    oy = head * SS
    vx, vz, vs, zoomed = _view(layout, S) if zoom else (0.0, 0.0, S, False)
    k = (W - 2 * M) / vs

    def P(x, z):
        return (M + (x - vx) * k, oy + M + (z - vz) * k)

    def poly_px(pts):
        return [P(x, z) for x, z in pts]

    kind = layout.get("kind", "Town")
    gk = (layout.get("ground") or {}).get("kind", "grass")
    base = _shift(KIND_TINT.get(kind, (200, 205, 165)), GROUND_TINT.get(gk, (0, 0, 0)))
    img = Image.new("RGB", (W, H), (250, 248, 240))
    # relief shading
    size_px = W - 2 * M
    if heightfield is not None:
        hf_full = np.asarray(heightfield, dtype=np.float32) * 30.0
        hf = hf_full[int(vz):int(vz + vs), int(vx):int(vx + vs)]
        step = max(1, int(round(hf.shape[0] / 700)))
        h = hf[::step, ::step]
        gy, gx = np.gradient(h, step)
        # light from the north-west
        L = np.array([-0.6, -0.6, 0.55])
        L = L / np.linalg.norm(L)
        nrm = np.sqrt(gx * gx + gy * gy + 1.0)
        dot = (-gx * L[0] - gy * L[1] + L[2]) / nrm
        shade = np.clip(1.0 + 1.6 * (dot - L[2]), 0.62, 1.18)
        rgb = np.empty(h.shape + (3,), dtype=np.float32)
        for c in range(3):
            rgb[..., c] = base[c] * shade
        rgb = np.clip(rgb, 0, 255).astype(np.uint8)
        tile = Image.fromarray(rgb, "RGB").resize((int(size_px), int(size_px)), Image.BILINEAR)
        img.paste(tile, (M, oy + M))
    else:
        ImageDraw.Draw(img).rectangle([M, oy + M, M + size_px, oy + M + size_px], fill=base)
    dr = ImageDraw.Draw(img, "RGBA")
    # ground patches
    for p in (layout.get("ground") or {}).get("patches", []):
        col = PATCH.get(p["kind"], (200, 200, 200))
        pts = poly_px(p["poly"])
        if len(pts) < 3:
            continue
        a = 150 if p["kind"] != "fields" else 120
        dr.polygon(pts, fill=col + (a,))
    # field strips
    for p in (layout.get("ground") or {}).get("patches", []):
        if p["kind"] != "fields":
            continue
        _hatch(img, p["poly"], p.get("strip_deg", 0.0), P, k, spacing=14.0)
    dr = ImageDraw.Draw(img, "RGBA")
    # trees in woods
    rnd = np.random.RandomState(int(layout.get("seed", 0)) % (2 ** 31))
    for p in (layout.get("ground") or {}).get("patches", []):
        if p["kind"] != "woods":
            continue
        pts = np.array(p["poly"])
        if len(pts) < 3:
            continue
        from shapely.geometry import Polygon
        g = Polygon(pts)
        if not g.is_valid:
            g = g.buffer(0)
        x0, z0, x1, z1 = g.bounds
        n = int(min(1500, g.area / 260.0))
        xs = rnd.uniform(x0, x1, n * 2)
        zs = rnd.uniform(z0, z1, n * 2)
        import shapely
        inside = shapely.contains_xy(g, xs, zs)
        r = max(2.0, 4.5 * k)
        for x, z in zip(xs[inside][:n], zs[inside][:n]):
            cx, cy = P(x, z)
            dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(60, 96, 52, 190))
    # contours
    if heightfield is not None:
        _contours(img, hf / 30.0, lambda x, z: P(x + int(vx), z + int(vz)), k)
        dr = ImageDraw.Draw(img, "RGBA")
    # scarps: bare rock (the patch tint above) and short hachure ticks down the slope
    for p in (layout.get("ground") or {}).get("patches", []):
        if p["kind"] == "scarp" and len(p["poly"]) >= 3:
            _scarp_ticks(dr, p["poly"], hf_full if heightfield is not None else None, P, k, SS)
    # water
    w = layout.get("water") or {}
    if w.get("coast"):
        dr.polygon(poly_px(w["coast"]["poly"]), fill=WATER + (255,), outline=WATER_EDGE)
    for s in w.get("streams") or []:
        dr.line(poly_px(s["line"]), fill=WATER, width=max(2, int(s["width"] * k)), joint="curve")
    if w.get("river"):
        r = w["river"]
        wpx = max(3, int(r["width"] * k))
        pts = poly_px(r["line"])
        dr.line(pts, fill=WATER_EDGE, width=wpx + 2 * SS, joint="curve")
        dr.line(pts, fill=WATER, width=wpx, joint="curve")
        # flow arrow
        if len(pts) > 10:
            i = len(pts) // 3
            _arrow(dr, pts[i], pts[i + 3], (40, 70, 120), 5 * SS)
    # greens
    has_mk = any(b.get("name") == "Market" for b in layout.get("buildings") or [])
    for g in layout.get("greens") or []:
        if g["kind"] == "market":
            # (fix round C, N8: the market PLACE, drawn whether or not the charter has a hall on it)
            dr.polygon(poly_px(g["poly"]), fill=(226, 206, 150, 235), outline=(150, 115, 60))
            if not has_mk:
                q = poly_px(g["poly"])
                cx = sum(p[0] for p in q[:-1]) / max(1, len(q) - 1)
                cy = sum(p[1] for p in q[:-1]) / max(1, len(q) - 1)
                dr.text((cx, cy), "MARKET", fill=(110, 70, 20), font=_font(12 * SS), anchor="mm")
            continue
        col = (150, 200, 110, 230) if g["kind"] == "green" else (178, 205, 150, 200)
        dr.polygon(poly_px(g["poly"]), fill=col, outline=(90, 140, 70))
    # features (castle, quay, leat)
    for f in layout.get("features") or []:
        if f["kind"] == "castle":
            dr.polygon(poly_px(f["poly"]), fill=(150, 145, 135, 255), outline=(60, 60, 60))
            q = poly_px(f["poly"])
            for c in q:
                dr.ellipse([c[0] - 6 * SS, c[1] - 6 * SS, c[0] + 6 * SS, c[1] + 6 * SS], fill=(90, 88, 84))
            cx, cy = P(f["x"], f["z"])
            dr.text((cx, cy), "CASTLE", fill=(30, 30, 30), font=_font(14 * SS), anchor="mm")
        elif f["kind"] == "leat":
            dr.line(poly_px(f["line"]), fill=WATER, width=max(2, int(2.5 * k)))
        elif f["kind"] in ("jetty", "slip"):
            fill = (139, 101, 64, 255) if f["kind"] == "jetty" else (176, 150, 112, 255)
            dr.polygon(poly_px(f["poly"]), fill=fill, outline=(70, 50, 30))
        elif f["kind"] == "crag":
            cx, cy = P(f["x"], f["z"])
            dr.text((cx, cy - 30 * SS), "crag", fill=(70, 60, 50), font=_font(13 * SS), anchor="mm")
    # plots
    for p in layout.get("plots") or []:
        pts = poly_px(p["poly"])
        if len(pts) < 3:
            continue
        if p["state"] == "spare":
            dr.polygon(pts, fill=(235, 228, 200, 150))
            _dashed(dr, pts + [pts[0]], (140, 120, 90), max(1, SS), 6 * SS)
        else:
            fill = (226, 214, 176, 120) if p["kind"] == "row" else (214, 220, 186, 130)
            dr.polygon(pts, fill=fill, outline=(120, 100, 70))
    # roads: casing then fill, by rank
    order = ["track", "lane", "street", "arterial", "kings_road"]
    segs = layout.get("roads") or []
    for pass_ in ("case", "fill"):
        for t in order:
            fill, case, wm = ROAD_STYLE[t]
            wpx = max(2, int(wm * k)) if t != "track" else max(2, int(wm * k))
            for s in segs:
                if s["type"] != t:
                    continue
                a, b = P(s["x1"], s["z1"]), P(s["x2"], s["z2"])
                if pass_ == "case":
                    dr.line([a, b], fill=case, width=wpx + 2 * SS)
                    r = (wpx + 2 * SS) / 2
                    dr.ellipse([a[0] - r, a[1] - r, a[0] + r, a[1] + r], fill=case)
                else:
                    dr.line([a, b], fill=fill, width=wpx)
                    r = wpx / 2
                    dr.ellipse([a[0] - r, a[1] - r, a[0] + r, a[1] + r], fill=fill)
                    dr.ellipse([b[0] - r, b[1] - r, b[0] + r, b[1] + r], fill=fill)
    # crossings
    for cr in layout.get("crossings") or []:
        a, b = P(*cr["a"]), P(*cr["b"])
        # (fix round C, N7: a crossing plainly visible - the deck carried a few metres onto each
        # bank with dark abutments and parapets, and labelled; B's thin deck vanished under the
        # road drawn over it)
        dx, dy = b[0] - a[0], b[1] - a[1]
        dl = max(1e-6, (dx * dx + dy * dy) ** 0.5)
        ux, uy = dx / dl, dy / dl
        ext = 4.0 * k
        a2, b2 = (a[0] - ux * ext, a[1] - uy * ext), (b[0] + ux * ext, b[1] + uy * ext)
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        if cr["kind"] == "bridge":
            wpx = max(6 * SS, int(cr["width"] * k * 1.25))
            dr.line([a2, b2], fill=(45, 30, 18), width=wpx + 7 * SS)
            dr.line([a2, b2], fill=(196, 160, 112), width=wpx)
            nx, ny = -uy * wpx / 2, ux * wpx / 2
            for sgn in (1, -1):        # parapets
                dr.line([(a2[0] + sgn * nx, a2[1] + sgn * ny), (b2[0] + sgn * nx, b2[1] + sgn * ny)],
                        fill=(80, 55, 30), width=max(2, 2 * SS))
            for e in (a2, b2):         # abutments
                r = wpx / 2 + 3 * SS
                dr.rectangle([e[0] - r, e[1] - r, e[0] + r, e[1] + r], fill=(70, 60, 50))
            dr.text((mx + 16 * SS, my - 16 * SS), "bridge", fill=(40, 25, 10), font=_font(12 * SS), anchor="mm")
        elif cr["kind"] == "ford":
            _dashed(dr, [a2, b2], (150, 120, 80), max(5 * SS, int(cr["width"] * k)), 7 * SS)
            n = max(3, int(dl / (6 * SS)))
            for j in range(n + 1):    # stepping stones
                px_, py_ = a[0] + dx * j / n, a[1] + dy * j / n
                dr.ellipse([px_ - 3 * SS, py_ - 3 * SS, px_ + 3 * SS, py_ + 3 * SS], fill=(110, 100, 90))
            dr.text((mx + 14 * SS, my - 14 * SS), "ford", fill=(40, 25, 10), font=_font(12 * SS), anchor="mm")
        else:
            _dashed(dr, [a, b], (30, 30, 30), 2 * SS, 9 * SS)
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            dr.ellipse([mx - 9 * SS, my - 5 * SS, mx + 9 * SS, my + 5 * SS], fill=(120, 80, 40), outline=(20, 20, 20))
            dr.text((mx, my - 14 * SS), "ferry", fill=(20, 20, 60), font=_font(12 * SS), anchor="mm")
    # buildings
    from shapely.geometry import Polygon
    for b in layout.get("buildings") or []:
        # the lot frame (town_plan._rect: w along (cos a, sin a), the door at local (0, -l/2))
        a = math.radians(b["angle"])
        ex = np.array([math.cos(a), math.sin(a)]) * (b["w"] / 2)
        ez = np.array([-math.sin(a), math.cos(a)]) * (b["l"] / 2)
        c = np.array([b["x"], b["z"]])
        pts = [P(*q) for q in (c - ex - ez, c + ex - ez, c + ex + ez, c - ex + ez)]
        col = DISTRICT_COLORS.get(b["district"], (180, 120, 90))
        if b["plot_state"] == "spare":
            _dashed(dr, pts + [pts[0]], (150, 130, 100), max(1, SS), 4 * SS)
            continue
        if b["name"] == "Market":
            dr.polygon(pts, fill=(238, 214, 150, 255), outline=(150, 110, 50))
            cx, cy = P(b["x"], b["z"])
            dr.text((cx, cy), "MARKET", fill=(110, 70, 20), font=_font(12 * SS), anchor="mm")
            continue
        dr.polygon(pts, fill=col, outline=(50, 35, 25))
        if b["shape"] == "cross":
            cx, cy = P(b["x"], b["z"])
            r = max(3, min(b["w"], b["l"]) * k * 0.25)
            dr.line([cx - r, cy, cx + r, cy], fill=(255, 255, 255), width=SS * 2)
            dr.line([cx, cy - r, cx, cy + r], fill=(255, 255, 255), width=SS * 2)
    # landmark labels
    fnt = _font(11 * SS)
    for b in layout.get("buildings") or []:
        if b.get("role") in ("row", None) or b["plot_state"] != "built" or b["name"] == "Market":
            continue
        cx, cy = P(b["x"], b["z"])
        lab = _short(b["name"])
        dr.text((cx, cy - max(b["l"], b["w"]) * k * 0.5 - 6 * SS), lab, fill=(20, 20, 20), font=fnt,
                anchor="ms", stroke_width=SS * 2, stroke_fill=(255, 255, 255))
    # walls
    wl = layout.get("walls")
    if wl and wl.get("built", True) is False:
        # (P4b) the DORMANT line an unwalled town's wall would take: a faint dash, no towers
        for line in _wall_lines(wl):
            _dashed(dr, poly_px(line), (150, 140, 130), max(2, SS), 6 * SS)
        wl = None
    if wl:
        col = (70, 66, 62) if wl["kind"] == "wall" else (110, 90, 60)
        wid = max(4, int((4.0 if wl["kind"] == "wall" else 3.0) * k)) + 2 * SS
        for line in _wall_lines(wl):
            if wl["kind"] == "wall":
                dr.line(poly_px(line), fill=col, width=wid, joint="curve")
            else:
                _dashed(dr, poly_px(line), col, wid, 10 * SS)
        if wl["kind"] == "wall":
            for t in wl.get("towers") or []:
                x, z, tk = _tower(t)
                cx, cy = P(x, z)
                r = max(4, 3.5 * k) + SS
                if tk in ("end", "corner"):
                    r *= 1.35
                dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)
        for g in wl.get("gates") or []:
            cx, cy = P(g["x"], g["z"])
            r = max(7, 7 * k)
            dr.rectangle([cx - r, cy - r, cx + r, cy + r], fill=(245, 240, 230), outline=(20, 20, 20), width=2 * SS)
            dr.text((cx, cy), "G" if g["kind"] == "gate" else "p", fill=(20, 20, 20), font=_font(10 * SS), anchor="mm")
    # the panel's margins: what was drawn past the panel's edge is cut off
    bg = (250, 248, 240)
    dr.rectangle([0, 0, M - 1, H], fill=bg)
    dr.rectangle([M + size_px + 1, 0, W, H], fill=bg)
    dr.rectangle([0, oy + M + size_px + 1, W, H], fill=bg)
    dr.rectangle([0, 0, W, oy + M - 1], fill=bg)
    # entries (on the overview when the main panel is a close view)
    fe = _font(13 * SS)
    if not zoomed:
        _entries(dr, layout, P, fe, SS)
    else:
        # where each road leaves the close view, its class
        from shapely.geometry import LineString as _LS, box as _box
        frame = _box(vx + 1, vz + 1, vx + vs - 1, vz + vs - 1).exterior
        for s in segs:
            if s["type"] != "kings_road":
                continue
            x = _LS([(s["x1"], s["z1"]), (s["x2"], s["z2"])]).intersection(frame)
            if x.is_empty or x.geom_type != "Point":
                continue
            cx, cy = P(x.x, x.y)
            cx = min(max(cx, M + 40 * SS), W - M - 40 * SS)
            cy = min(max(cy, oy + M + 12 * SS), oy + M + size_px - 12 * SS)
            lab = {"kings_road": "KING'S ROAD"}.get(s["type"], "")
            if lab:
                dr.text((cx, cy), lab, fill=(140, 30, 20), font=_font(12 * SS), anchor="mm",
                        stroke_width=SS * 2, stroke_fill=(255, 255, 255))
    # north arrow + scale
    nx, ny = W - M - 30 * SS, oy + M + 40 * SS
    if zoomed:
        ov = _overview(layout, int(size_px * 0.3), (vx, vz, vs), SS)
        ox, oyy = W - M - ov.size[0] - 8 * SS, oy + M + 8 * SS
        img.paste(ov, (int(ox), int(oyy)))
        dr = ImageDraw.Draw(img, "RGBA")
        dr.rectangle([ox, oyy, ox + ov.size[0], oyy + ov.size[1]], outline=(40, 40, 40), width=2 * SS)
        nx, ny = ox - 24 * SS, oyy + 30 * SS
    dr.polygon([(nx, ny - 26 * SS), (nx - 9 * SS, ny), (nx + 9 * SS, ny)], fill=(20, 20, 20))
    dr.text((nx, ny + 12 * SS), "N", fill=(20, 20, 20), font=_font(16 * SS), anchor="mm")
    bar = 100.0 if vs < 1000 else 200.0
    x0, y0 = M + 20 * SS, oy + M + size_px - 24 * SS
    dr.rectangle([x0, y0, x0 + bar * k, y0 + 6 * SS], fill=(20, 20, 20))
    dr.text((x0 + bar * k / 2, y0 - 10 * SS), "%d m" % bar, fill=(20, 20, 20), font=_font(13 * SS),
            anchor="mm", stroke_width=SS, stroke_fill=(255, 255, 255))
    # title
    ft, fs = _font(26 * SS), _font(15 * SS)
    dr.rectangle([0, 0, W, oy], fill=(245, 240, 228))
    dr.text((M, 10 * SS), title or layout.get("name", ""), fill=(30, 25, 20), font=ft)
    dr.text((M, 44 * SS), subtitle or "", fill=(70, 60, 50), font=fs)
    img = img.resize((px, px + head), Image.LANCZOS)
    img.save(path)
    return path


def _entries(dr, layout, P, fe, SS):
    for e in layout.get("entries") or []:
        cx, cy = P(e["x"], e["z"])
        dx, dz = math.sin(math.radians(e["bearing_deg"])), -math.cos(math.radians(e["bearing_deg"]))
        tx, ty = cx - dx * 62 * SS, cy - dz * 22 * SS
        cls = {"kings": "KING'S ROAD", "local": "local", "border": "border", "pass": "pass"}.get(e["class"], e["class"])
        lab = "%03.0f° %s" % (e["bearing_deg"], cls)
        if e.get("shifted_deg"):
            lab += " (moved %.0f°)" % e["shifted_deg"]
        if not e.get("joined", True):
            lab += " UNJOINED"
        dr.ellipse([cx - 5 * SS, cy - 5 * SS, cx + 5 * SS, cy + 5 * SS], fill=(20, 20, 20))
        dr.text((tx, ty), lab, fill=(20, 20, 20) if e["class"] != "kings" else (140, 30, 20), font=fe,
                anchor="mm", stroke_width=SS * 2, stroke_fill=(255, 255, 255))


def _overview(layout, side, view, SS):
    """The whole map, small: water, roads by class, the built area, walls, entries labelled,
    and the frame of the close view."""
    S = float(layout["size"])
    k = side / S
    im = Image.new("RGB", (side, side), (214, 220, 176))
    dr = ImageDraw.Draw(im, "RGBA")

    def P(x, z):
        return (x * k, z * k)

    w = layout.get("water") or {}
    if w.get("coast"):
        dr.polygon([P(*q) for q in w["coast"]["poly"]], fill=WATER)
    for s in w.get("streams") or []:
        dr.line([P(*q) for q in s["line"]], fill=WATER, width=max(1, int(s["width"] * k)))
    if w.get("river"):
        dr.line([P(*q) for q in w["river"]["line"]], fill=WATER, width=max(3, int(w["river"]["width"] * k)))
    for p in layout.get("plots") or []:
        dr.polygon([P(*q) for q in p["poly"]], fill=(190, 120, 90, 200))
    for s in layout.get("roads") or []:
        if s["type"] == "ferry":
            continue
        col = ROAD_STYLE.get(s["type"], ((186, 150, 104), None, 3))[0]
        wd = {"kings_road": 3, "arterial": 2}.get(s["type"], 1) * SS
        dr.line([P(s["x1"], s["z1"]), P(s["x2"], s["z2"])], fill=col, width=wd)
    wl = layout.get("walls")
    if wl:
        for line in _wall_lines(wl):
            dr.line([P(*q) for q in line], fill=(60, 60, 60), width=SS)
    vx, vz, vs = view
    dr.rectangle([P(vx, vz), P(vx + vs, vz + vs)], outline=(20, 20, 20), width=SS)
    _entries(dr, layout, P, _font(9 * SS), SS * 0.6)
    return im


def _short(name):
    rep = {"Large Farm House": "Farm", "Fisherman's Hut": "Fisher", "Woodcutter's Cabin": "Woodcutter",
           "Hunter's Cabin": "Hunter", "Shepherd's Hut": "Shepherd", "Charcoal Kiln": "Kiln",
           "Customs House": "Customs", "Port Authority": "Port Office", "Post House": "Post",
           "Town Hall": "Hall", "City Hall": "City Hall", "Fishing Pier": "Pier"}
    return rep.get(name, name)


def _arrow(dr, a, b, col, w):
    dr.line([a, b], fill=col, width=w)
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    L = 4 * w
    for s in (2.6, -2.6):
        dr.line([b, (b[0] - L * math.cos(ang + s * 0.2), b[1] - L * math.sin(ang + s * 0.2))], fill=col, width=w)


def _dashed(dr, pts, col, width, dash):
    for (x0, y0), (x1, y1) in zip(pts[:-1], pts[1:]):
        L = math.hypot(x1 - x0, y1 - y0)
        if L < 1e-6:
            continue
        n = int(L // dash)
        for i in range(0, n + 1, 2):
            t0, t1 = i * dash / L, min(1.0, (i + 1) * dash / L)
            dr.line([(x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0), (x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1)],
                    fill=col, width=width)


def _hatch(img, poly_pts, deg, P, k, spacing=11.0):
    from shapely.geometry import LineString, Polygon
    g = Polygon(poly_pts)
    if not g.is_valid:
        g = g.buffer(0)
    if g.is_empty:
        return
    dr = ImageDraw.Draw(img, "RGBA")
    x0, z0, x1, z1 = g.bounds
    c = np.array([(x0 + x1) / 2, (z0 + z1) / 2])
    r = math.hypot(x1 - x0, z1 - z0) / 2 + 5
    a = math.radians(deg)
    t = np.array([math.cos(a), math.sin(a)])
    n = np.array([-t[1], t[0]])
    for s in np.arange(-r, r, spacing):
        p0, p1 = c + n * s - t * r, c + n * s + t * r
        x = LineString([p0, p1]).intersection(g)
        for seg in getattr(x, "geoms", [x]):
            if seg.is_empty or seg.geom_type != "LineString":
                continue
            dr.line([P(*q) for q in seg.coords], fill=(186, 172, 112, 90), width=2)


def _contours(img, hf, P, k):
    h = np.asarray(hf, dtype=np.float32) * 30.0
    step = max(1, int(round(h.shape[0] / 500)))
    hh = h[::step, ::step]
    rng = float(hh.max() - hh.min())
    if rng < 1.0:
        return
    iv = 1.0 if rng < 12 else (2.0 if rng < 30 else 5.0)
    q = np.floor(hh / iv)
    edge = (q[1:, :-1] != q[:-1, :-1]) | (q[:-1, 1:] != q[:-1, :-1])
    edge &= hh[:-1, :-1] > 0.3
    # every fifth line is an index contour, a little heavier, so the hill form reads at a glance
    q5 = np.floor(hh / (5.0 * iv))
    idx = (q5[1:, :-1] != q5[:-1, :-1]) | (q5[:-1, 1:] != q5[:-1, :-1])
    idx &= edge
    zs, xs = np.nonzero(edge & ~idx)
    dr = ImageDraw.Draw(img, "RGBA")
    rr = 1.2
    for z, x in zip(zs, xs):
        cx, cy = P(x * step + step / 2, z * step + step / 2)
        dr.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(95, 75, 50, 85))
    rr = 2.0
    zs, xs = np.nonzero(idx)
    for z, x in zip(zs, xs):
        cx, cy = P(x * step + step / 2, z * step + step / 2)
        dr.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(85, 62, 38, 150))


def _scarp_ticks(dr, poly, hf_full, P, k, SS):
    """Hachure ticks across a cliff band: down the height gradient when the heightfield is known,
    else along the band's short axis. Short, evenly spaced, clipped to the band."""
    from shapely.geometry import LineString, Polygon
    g = Polygon(poly)
    if not g.is_valid:
        g = g.buffer(0)
    if g.is_empty or g.geom_type != "Polygon":
        return
    mrr = g.minimum_rotated_rectangle
    c = list(mrr.exterior.coords)
    e0 = np.array(c[1]) - np.array(c[0])
    e1 = np.array(c[2]) - np.array(c[1])
    long_v, short_v = (e0, e1) if np.hypot(*e0) >= np.hypot(*e1) else (e1, e0)
    L = float(np.hypot(*long_v))
    W = float(np.hypot(*short_v))
    if L < 1.0 or W < 1.0:
        return
    lu, su = long_v / L, short_v / W
    ctr = np.array(mrr.centroid.coords[0])
    spacing = 6.0
    for s in np.arange(-L / 2.0 + spacing / 2.0, L / 2.0, spacing):
        base = ctr + lu * s
        cut = LineString([tuple(base - su * W), tuple(base + su * W)]).intersection(g)
        for seg in getattr(cut, "geoms", [cut]):
            if seg.is_empty or seg.geom_type != "LineString":
                continue
            a, b = np.array(seg.coords[0]), np.array(seg.coords[-1])
            m = (a + b) / 2.0
            d = b - a
            n = float(np.hypot(*d))
            if n < 1.0:
                continue
            d = d / n
            if hf_full is not None:
                ix, iz = int(m[0]), int(m[1])
                if 1 <= ix < hf_full.shape[1] - 1 and 1 <= iz < hf_full.shape[0] - 1:
                    gx = float(hf_full[iz, ix + 1] - hf_full[iz, ix - 1])
                    gz = float(hf_full[iz + 1, ix] - hf_full[iz - 1, ix])
                    gn = math.hypot(gx, gz)
                    if gn > 1e-3:
                        d = np.array([-gx, -gz]) / gn
            half = min(n * 0.4, 9.0)
            dr.line([P(*(m - d * half)), P(*(m + d * half))], fill=(88, 78, 66, 190), width=max(1, SS))
