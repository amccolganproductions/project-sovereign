"""Seat towns WITH their FITTED castles (PLAN_FIT FIT-7: the review page that is the acceptance gauge).

    backend/.venv/Scripts/python.exe backend/db/castle_town_page.py <out_dir> [--seats 20]

Reads db/fixtures/castle_fit_fixtures.json (castle_fixtures.load_fit): per seat the castle plan -> grounds ->
castle_envelope.castle_fit (fit_probe_kit.measure) -> the town planned with the fit, with the real castle drawn
over it and measured (measure() below, the gauge); the same blob without the fit draws the old square
('before'). Writes <out_dir>/index.html + PNGs. Changes nothing in the game.
"""
import argparse
import contextlib
import html
import io
import math
import os
import sys
import tempfile

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

WANT = 20
LEGEND = ("Each seat: BEFORE (the old square reserved for the castle) beside AFTER (the town planned round the castle's fitted footprint), "
          "then the castle on its own ground. The castle is drawn for real: dark grey = curtain wall, red = gate, blue = moat, brown = castle paths, "
          "tan = outbuildings, magenta dots = the town's gate and the points where the town wall meets castle towers, orange dashes = the footprint "
          "the town reserved; red houses = standing on the castle. The town's wall and the gate street should end at the castle's towers and gate. "
          "North is up.")


def ground_of(st):
    r, c = st.get("river") or {}, st.get("coast") or {}
    if r.get("through"):
        return "river"
    if c and c.get("dist") is not None and c["dist"] < 0.8 * st.get("map_radius", 1e9):
        return "coast"
    return "hill" if st.get("on_hills") else "flat"


def plan_seat(s, fit):
    """One fixture seat as a candidate record: the town planned with `fit` (None = the old square, drawn from the same blob)."""
    import json
    from db import town_layout
    from db import town_plan as tp
    n, f = s["town"], s["fort"]
    blob = json.loads(json.dumps(n["blob"]))
    blob["setting"]["castle"].pop("fit", None)
    if fit is not None:
        blob["setting"]["castle"]["fit"] = fit
    blob = json.loads(json.dumps(blob))
    kind = town_layout.kind_for(n["type"], blob, n.get("name", ""))
    with contextlib.redirect_stdout(io.StringIO()):
        lay, hf = town_layout.plan_v2(n["id"], kind, blob, heightfield=True)
    w = lay.get("walls") or {}
    return {"seed": "-", "town": n, "fort": {"id": f["id"], "blob": {"setting": f["setting"], "envelope": f.get("envelope")}},
            "kind": kind, "lay": lay, "hf": hf, "errs": [], "tj": tp.town_joint(lay),
            "walled": bool(w.get("form")) and w.get("built", True), "line": bool(w.get("form")) and not w.get("built", True),
            "ground": ground_of(blob["setting"]), "form": s["form"]}


LEFTOVERS = ("b27315a0", "c6a022ab", "55a23274")      # the known open ends / doubled tower (NIGHT_NOTES FIT-5)


def pick(seats, want=WANT):
    """The leftovers, the citadels (up to 3), then joined seats spread evenly: at most `want`."""
    out = [s for s in seats if any(t in s["town"]["id"] or t in s["fort"]["id"] for t in LEFTOVERS)]
    out += [s for s in seats if s["form"] == "citadel" and s not in out][:3]
    rest = [s for s in seats if s not in out and s["form"] != "citadel"]
    k = max(0, want - len(out))
    return out + [rest[int(i * len(rest) / k)] for i in range(k)]



def castle_case(c):
    """castle_ab_plot.build_case on a one-fort fixture: the fort's own setting, the seat town's
    joint and its heightfield cropped round the castle (the forge's crop logic)."""
    from db import castle_ab_plot as ab
    from db import castle_fixtures as cfx
    from db import town_plan as tp
    jt, f = c["tj"], c["fort"]
    half = int(round(max(float(f["blob"]["setting"]["grounds_m"]), float(jt.get("grounds_m") or 0.0)) * 0.75)) + cfx.CROP_MARGIN_M
    cx, cz = (int(round(float(v))) for v in jt["centre"])
    thf = c["hf"] * tp.HEIGHT_SCALE
    x0, z0 = max(0, cx - half), max(0, cz - half)
    x1, z1 = min(thf.shape[1], cx + half + 1), min(thf.shape[0], cz + half + 1)
    fid = f["id"]
    fx = {"town_crops": {fid: dict(cfx._pack(thf[z0:z1, x0:x1]), origin=[x0, z0])}}
    fort = {"id": fid, "setting": f["blob"]["setting"], "envelope": f["blob"].get("envelope"), "town_joint": jt}
    return ab, ab.build_case(fx, fort, True)


DIRS = ("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")


def _dir(p, cen):
    """Compass word of point p seen from cen (the town's z grows southward)."""
    return DIRS[int(((math.degrees(math.atan2(p.x - cen.x, -(p.y - cen.y))) % 360.0) + 22.5) // 45) % 8]


def castle_geom(case, jt):
    """The castle's REAL shapes (curtain runs, towers, gates, keep massing, moat, ward, roads, outbuildings) in the TOWN's frame.
    Transform (castle_site._local_joint + scene_ground): the grounds' centre (S/2, S/2) is the joint's centre moved by the
    site's shift, so grounds = town + (S/2 - centre + shift), no rotation."""
    from shapely import affinity
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
    from db import castle_grounds as cg
    from db import castle_moat as cm
    lay, plan, ms = case["layout"], case["plan"], case["massing"]
    S = float(lay["size"])
    sh = (plan.get("site") or {}).get("shift") or [0.0, 0.0]
    off = (S / 2 - float(jt["centre"][0]) + float(sh[0]), S / 2 - float(jt["centre"][1]) + float(sh[1]))
    kl = next((b for b in lay.get("buildings") or [] if b.get("name") == "Keep"), None)
    cur, tow, gat, keep, out = [], [], [], [], []
    if kl is not None and ms:
        for a, b, T, _h in cm.wall_runs([m for m in ms if m.get("kind") == "wall"]):
            s = cm._run_shape(a, b, T, foot=False)
            if s is not None:
                cur.append(cm._to_layout(s, kl))
        for m in ms:
            s = None if m.get("kind") == "wall" else cm._block_shape(m, foot=False)
            if s is not None and not s.is_empty:
                {"tower": tow, "gate": gat}.get(m.get("kind"), keep).append(cm._to_layout(s, kl))
    elif kl is not None:
        keep.append(cg._lot_poly(kl, 0.0))
    for b in lay.get("buildings") or []:
        k_ = b.get("shape")
        if b is kl or k_ in ("moat", "well"):
            continue
        if k_ == "tower":
            tow.append(Point(float(b["x"]), float(b["z"])).buffer(float(b["w"]) / 2.0))
        else:
            {"wall": cur, "gate": gat}.get(k_, out).append(cg._lot_poly(b, 0.0))
    parts = cur + tow + gat
    ward = cm._enclosure(parts)
    if ward is None:         # an unwalled keep: its would-be curtain (castle_site.scene_ground's own fallback)
        rc = [Polygon([(x + S / 2, z + S / 2) for x, z in r]).buffer(0) for r in ((lay.get("reserved_curtain") or {}).get("outlines") or [])]
        ward = unary_union(rc) if rc else None
    mo, moat = lay.get("moat"), None
    if mo:
        moat = LineString(mo["line"]).buffer(float(mo["width"]) / 2.0) if mo.get("source") == "ditch" else cm.water_shape(mo)
    roads = [(LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]), r.get("type") == "kings_road") for r in lay.get("roads") or []]

    def tr(g):
        return affinity.translate(g, -off[0], -off[1])
    return {"off": off, "S": S, "walled": bool(plan.get("curtain")), "cur": [tr(g) for g in cur], "tow": [tr(g) for g in tow],
            "gat": [tr(g) for g in gat], "keep": [tr(g) for g in keep], "out": [tr(g) for g in out],
            "moat": tr(moat) if moat is not None else None, "ward": tr(ward) if ward is not None else None,
            "roads": [(tr(g), kg) for g, kg in roads], "ditch": bool(mo and mo.get("source") == "ditch")}


def measure(c, G):
    """Numbers: town houses and lots on the castle's curtain (+2 m), moat or ward; curtain outside the reserved footprint; wall ends."""
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
    from db import castle_grounds as cg
    lay, jt = c["lay"], c["tj"]
    allp = G["cur"] + G["tow"] + G["gat"] + G["keep"]       # all the castle's masonry: curtain, towers, gate, keep and ranges
    cur = unary_union(allp) if allp else None
    G["curU"] = cur
    zones = [("curtain", cur.buffer(2.0) if cur is not None else None), ("moat", G["moat"]),
             ("ward", G["ward"].difference(cur.buffer(2.0)) if G["ward"] is not None and cur is not None else G["ward"])]
    cen = Point(jt["centre"])
    houses = [(b, cg._lot_poly(b, 0.0)) for b in lay["buildings"] if b.get("plot_state") != "spare"]
    hit, lots = {}, 0
    for b, g in houses:
        z = next((n for n, zg in zones if zg is not None and g.intersects(zg)), None)
        if z:
            hit.setdefault(z, []).append((b, g))
    res = Polygon(jt["reserved"]) if jt.get("reserved") else None
    lots = sum(1 for p in lay["plots"] if p.get("state") == "built" and len(p["poly"]) > 2 and
               any(zg is not None and Polygon(p["poly"]).buffer(0).intersects(zg) for _n, zg in zones))
    m = {"hit": {k: len(v) for k, v in hit.items()}, "hitg": hit, "lots": lots, "cur_area": cur.area if cur is not None else 0.0}
    m["out_area"] = cur.difference(res).area if cur is not None and res is not None else 0.0
    wl = lay.get("walls") or {}
    lines = [LineString(l) for l in (wl.get("lines") or ([wl["line"]] if wl.get("line") else [])) if len(l) > 1]
    ends = []
    for l in lines:
        c0 = list(l.coords)
        if c0[0] == c0[-1]:
            continue
        for e in (c0[0], c0[-1]):
            if Point(e).distance(cen) < 130.0 and cur is not None and all(Point(e).distance(q) > 1.0 for q, _d, _t in ends):
                tw = min([g.distance(Point(e)) for g in G["tow"]] or [999.0])
                ends.append((Point(e), cur.distance(Point(e)), tw))
    m["ends"], m["lines"] = ends, lines
    m["wall_cur"] = min([l.distance(cur) for l in lines], default=None) if cur is not None else None
    m["wall_cross"] = any(l.intersects(cur) for l in lines) if cur is not None else False
    # residuals: the castle's own gate and junction towers against the town plan's gate and junctions
    gc = [g.centroid for g in G["gat"]]
    wd = G["walled"]         # (an unwalled keep has no curtain gate or junction towers to compare)
    gcen = min(gc, key=lambda g: g.distance(Point(jt["gate"]))) if gc and jt.get("gate") else None
    m["gate_res"] = gcen.distance(Point(jt["gate"])) if gcen is not None else None
    tc = [g.centroid for g in G["tow"]]
    m["junc_res"] = [min((t.distance(Point(q)) for t in tc), default=None) for q in jt.get("junctions") or []] if wd else []
    roads = [LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]) for r in lay.get("roads") or []]
    m["street_gap"] = min((r.distance(gcen) for r in roads), default=None) if gcen is not None else None
    cr = unary_union([g for g, _k in G["roads"]]) if G["roads"] else None
    m["path_gap"] = min((r.distance(cr) for r in roads), default=None) if cr is not None else None
    m["cen"] = cen
    return m


def words(c, m, G):
    """Plain-language captions of the measurements (the player's eye)."""
    jt, cen, L = c["tj"], m["cen"], []
    parts = []
    for z, noun in (("curtain", "on the castle's stone (curtain, towers, keep; 2 m margin)"), ("moat", "in the castle's moat or ditch"),
                    ("ward", "inside the castle's ward")):
        h = m["hitg"].get(z)
        if h:
            d = {}
            for _b, g in h:
                w = _dir(g.centroid, cen)
                d[w] = d.get(w, 0) + 1
            parts.append("%d house%s stand%s %s: %s" % (len(h), "" if len(h) == 1 else "s", "s" if len(h) == 1 else "", noun,
                                                        ", ".join("%d %s" % (v, k) for k, v in d.items())))
    L.append("; ".join(parts) + "." if parts else "No town house touches the castle's curtain, moat or ward.")
    if G["walled"]:
        L.append("Castle stone %.0f m2; %.0f m2 (%.0f%%) lies outside the reserved footprint (dashed)." %
                 (m["cur_area"], m["out_area"], 100.0 * m["out_area"] / max(1.0, m["cur_area"])))
    else:
        L.append("No curtain is built (the castle is a keep with towers, %.0f m2 of stone, %.0f m2 outside the reserve): the shaded ward is its would-be line, "
                 "and the town wall's ends meet no castle wall." % (m["cur_area"], m["out_area"]))
    wl = c["lay"].get("walls") or {}
    tag = "" if wl.get("built", True) else "dormant (unbuilt) "
    if not m["lines"]:
        L.append("The town has no wall.")
    elif m["ends"]:
        L.append("%swall ends at the castle: " % tag.capitalize() + "; ".join(
            "%.1f m from the castle's stone, %.1f m from the nearest tower (%s)" % (d, t, "meets it" if d <= 3.0 else
                                                                                   "a GAP a raider walks through" if G["walled"] else "no castle wall there yet")
            for _p, d, t in m["ends"]) + ".")
    elif m["wall_cross"]:
        L.append("The %swall line runs through the castle's curtain." % tag)
    else:
        L.append("The %swall does not end at the castle (nearest approach %s m)." % (tag, "%.0f" % m["wall_cur"] if m["wall_cur"] is not None else "?"))
    if m["gate_res"] is not None:
        L.append("Gate street: the plan's gate point is %.0f m from the castle's own gate; the nearest town street is %.0f m from that gate; "
                 "the castle's paths come within %s m of a town street." % (m["gate_res"], m["street_gap"], "%.0f" % m["path_gap"] if m["path_gap"] is not None else "?"))
    return L


def caption(c):
    lay, tj, n = c["lay"], c["tj"], c["town"]
    tier = c["fort"]["blob"]["setting"].get("tier")
    wf = (lay.get("walls") or {}).get("form")
    walls = ("walled at birth (%s)" % wf if c["walled"] else
             "unwalled: dormant wall line (%s)" % wf if c["line"] else "unwalled, no wall line")
    bits = ["%s (%s)" % (n["name"], c["kind"]), "castle %s, tier %s" % (c["form"], tier), walls, "%s ground" % c["ground"],
            "%d junction tower(s)" % len(tj.get("junctions") or [])]
    br = ("validate_layout breaches: " + "; ".join(c["errs"][:4])) if c["errs"] else "validate_layout: no breaches"
    return "; ".join(bits), br


C_WARD, C_MOAT = (236, 226, 200, 110), (64, 116, 178, 200)


def _pl(dr, g, T, fill, outline=None):
    for pg in ([g] if g.geom_type == "Polygon" else list(getattr(g, "geoms", []))):
        if pg.geom_type == "Polygon" and not pg.is_empty:
            dr.polygon([T(*q) for q in pg.exterior.coords], fill=fill, outline=outline)
            for h in pg.interiors:
                dr.polygon([T(*q) for q in h.coords], fill=(0, 0, 0, 0))


def draw_castle(dr, T, k, G, jt, hits, ab):
    """The real castle on an RGBA layer: T maps town metres to pixels, k = pixels per metre."""
    O = ab.KEEP_OUT
    if G["moat"] is not None:
        _pl(dr, G["moat"], T, ab.DITCH + (200,) if G["ditch"] else C_MOAT)
    if G["ward"] is not None:
        _pl(dr, G["ward"], T, C_WARD)
    if G.get("fc") is not None:                 # the forecourt the fit keeps clear in front of the gate
        _pl(dr, G["fc"], T, (130, 180, 100, 120))
    for g, kg in G["roads"]:
        dr.line([T(*q) for q in g.coords], fill=(ab.ROAD_KINGS if kg else ab.ROAD_TRACK) + (255,), width=max(2, int((4.0 if kg else 2.2) * k)))
    for g in G["out"]:
        _pl(dr, g, T, ab.OUTBLD_FILL + (255,), ab.OUTBLD_OUT)
    for g in G["keep"]:
        _pl(dr, g, T, ab.KEEP_FILL + (255,), O)
    for g in G["cur"]:
        _pl(dr, g, T, ab.WALL_FILL + (255,), O)
    for g in G["tow"]:
        _pl(dr, g, T, ab.TOWER_FILL + (255,), O)
    for g in G["gat"]:
        _pl(dr, g, T, ab.GATE_FILL + (255,), O)
    if jt.get("reserved"):
        ab._dashed(dr, [T(*q) for q in jt["reserved"]], (200, 90, 0, 255), 2, True, 9.0, 5.0)
    for g in [g for v in hits.values() for _b, g in v]:     # a house on the castle: red over everything
        _pl(dr, g, T, (230, 40, 40, 170), (150, 0, 0, 255))
    for q in list(jt.get("junctions") or []) + ([jt["gate"]] if jt.get("gate") else []):
        t = T(*q)
        dr.ellipse([t[0] - 5, t[1] - 5, t[0] + 5, t[1] + 5], fill=ab.JUNCTION + (255,), outline=(255, 255, 255, 255))
    if G.get("appr"):                           # where the gate street should end (the fit's approach)
        t = T(*G["appr"])
        dr.ellipse([t[0] - 6, t[1] - 6, t[0] + 6, t[1] + 6], fill=(30, 150, 60, 255), outline=(255, 255, 255, 255))


def town_picture(c, G, m, path, title, sub, ab):
    """The town plan as render_plan draws it, then the castle's real shapes over the grey box (3x supersampled)."""
    from PIL import Image, ImageDraw
    from db import town_plan_render as tpr
    # the grey box is not drawn: its feature is renamed for render_plan (which draws only known kinds); _view still counts it
    lay = dict(c["lay"], features=[dict(f, kind="castle_real") if f.get("kind") == "castle" else f for f in c["lay"].get("features") or []])
    orig = tpr._view

    def view(l, S):
        return orig(dict(l, features=[dict(f, kind="castle") if f.get("kind") == "castle_real" else f for f in l["features"]]), S)
    tpr._view = view
    try:
        tpr.render_plan(lay, path, c["hf"], title=title, subtitle=sub, zoom=True)
        vx, vz, vs, _z = tpr._view(lay, float(lay["size"]))
    finally:
        tpr._view = orig
    M, SS = 14, 3
    k = (1400 - 2 * M) / vs
    base = Image.open(path).convert("RGBA")
    big = base.resize((base.width * SS, base.height * SS), Image.BICUBIC)
    ov = Image.new("RGBA", big.size, (0, 0, 0, 0))
    draw_castle(ImageDraw.Draw(ov), lambda x, z: ((M + (x - vx) * k) * SS, (74 + M + (z - vz) * k) * SS), k * SS, G, c["tj"], m["hitg"], ab)
    Image.alpha_composite(big, ov).resize(base.size, Image.LANCZOS).convert("RGB").save(path)


def closeup_overlay(c, G, m, case, path, view, ab):
    """On the castle's own picture: the town's wall and nearby houses (clipped to the view), houses on the castle in red."""
    from PIL import Image, ImageDraw
    px, head, pad = 900, 112, 14
    S, mp = G["S"], px - 28
    k = mp / view
    gx0, gy0 = pad + (view - S) / 2 * k, head + (view - S) / 2 * k
    ox, oz = G["off"]
    SS = 3
    img = Image.open(path).convert("RGBA")
    big = img.resize((img.width * SS, img.height * SS), Image.BICUBIC)
    ov = Image.new("RGBA", big.size, (0, 0, 0, 0))
    dr = ImageDraw.Draw(ov)

    def T(x, z):
        return ((gx0 + (x + ox) * k) * SS, (gy0 + (z + oz) * k) * SS)
    from db import castle_grounds as cg
    bad = {id(b) for v in m["hitg"].values() for b, _g in v}
    for b in c["lay"]["buildings"]:
        if b.get("plot_state") == "spare":
            continue
        g = cg._lot_poly(b, 0.0)
        dr.polygon([T(*q) for q in g.exterior.coords], fill=(230, 40, 40, 190) if id(b) in bad else (214, 170, 96, 170),
                   outline=(150, 0, 0, 255) if id(b) in bad else (110, 70, 30, 255))
    for l in m["lines"]:
        dr.line([T(*q) for q in l.coords], fill=(190, 50, 20, 255), width=max(3, int(4 * k * SS)))
    for t in (c["lay"].get("walls") or {}).get("towers") or []:
        x, z, _kd = (t["x"], t["z"], 0) if isinstance(t, dict) else (t[0], t[1], 0)
        a = T(x, z)
        r = 3.5 * k * SS
        dr.ellipse([a[0] - r, a[1] - r, a[0] + r, a[1] + r], fill=(190, 50, 20, 255), outline=(255, 255, 255, 255))
    mask = Image.new("L", big.size, 0)
    ImageDraw.Draw(mask).rectangle([pad * SS, head * SS, (pad + mp) * SS, (head + mp) * SS], fill=255)
    big.paste(Image.alpha_composite(big, ov), (0, 0), mask)
    out = big.resize(img.size, Image.LANCZOS).convert("RGB")
    ImageDraw.Draw(out).text((pad, head + mp + 62), "orange-red line = the town's wall   tan = town houses   red = a house standing on the castle's curtain, moat or ward",
                             fill=(70, 66, 60), font=ab._font(11))
    out.save(path)


def seat_record(s, fit, i, out_dir, tag, draw_castle_pic):
    """Plan + draw one seat with `fit` (None = square): (candidate, G, m, lines, case, path)."""
    c = plan_seat(s, fit)
    ab, case = castle_case(c)
    G = castle_geom(case, c["tj"])
    if fit is not None:         # a fit adds what the served castle lacks: its forecourt, approach and (unwalled) its would-be curtain towers
        from shapely.geometry import Point
        from db import fit_probe_kit as kit
        K = c["tj"]["centre"]
        G["fc"], G["appr"] = kit.polys(fit["forecourt"], K), (K[0] + fit["approach"][0], K[1] + fit["approach"][1])
        if not G["walled"]:
            gt = {tuple(t) for t in fit["gate_towers"]}
            for x, z, d in fit["towers"]:
                G["gat" if (x, z, d) in gt else "tow"].append(Point(K[0] + x, K[1] + z).buffer(d / 2.0))
    m = measure(c, G)
    name = "ct_%02d_%s.png" % (i, tag)
    path = os.path.join(out_dir, name)
    title = "%02d %s  [%s castle] - %s" % (i, s["town"]["name"], s["form"], "fitted (after)" if fit is not None else "square (before)")
    town_picture(c, G, m, path, title, "%s | %s" % (c["kind"], c["ground"]), ab)
    return c, G, m, ab, case, name


def build(seats, out_dir):
    from db import fit_probe_kit as kit
    cards, rows = [], []
    for i, s in enumerate(seats, 1):
        n = s["town"]
        row = {"i": i, "name": n["name"], "form": s["form"], "tag": s["town"]["id"][-8:]}
        imgs, lines = [], []
        try:
            r = kit.measure(s, rebuild=False)             # FIT-6's measures: the fit, the fitted town, snapped / open ends
            fit = r["fit"]
            c, G, m, ab, case, a = seat_record(s, fit, i, out_dir, "after", True)
            row.update(ground=c["ground"], walled=G["walled"], dormant=c["line"], houses=m["hit"], out=m["out_area"], cur=m["cur_area"],
                       gate=m["gate_res"], street_end=r["gate_d"], ends=[(round(d, 1), round(t, 1)) for _p, d, t in m["ends"]],
                       nolines=not m["lines"], cross=m["wall_cross"], wall_cur=m["wall_cur"], stone_out=r["stone_out"],
                       reserve=r["reserve_area"], ceiling=r["ceiling_area"], snap_far=r.get("snap_far"), open_end=r.get("open_end"),
                       arcs=r.get("arcs"), court_cut=r.get("court_cut"), house_cut=r.get("house_cut"))
            view = 1.6 * float(case["layout"]["size"])
            b = "ct_%02d_castle.png" % i
            ab.render(case, os.path.join(out_dir, b), "%02d %s: the castle on its ground (fitted)" % (i, n["name"]),
                      ["castle %s, tier %s, %s ground" % (c["form"], c["fort"]["blob"]["setting"].get("tier"), c["ground"]),
                       "%d junction(s) in magenta" % len(c["tj"].get("junctions") or [])], view=view)
            closeup_overlay(c, G, m, case, os.path.join(out_dir, b), view, ab)
            lines = words(c, m, G)
            what, br = caption(c)
            imgs = [a, b]
            try:        # the same blob without the fit: the old square, with the real castle on the square's own joint
                c0, G0, m0, _ab, _case, a0 = seat_record(s, None, i, out_dir, "before", False)
                row.update(sq_houses=sum(m0["hit"].values()), sq_out=m0["out_area"], sq_gate=m0["gate_res"],
                           sq_ends=[(round(d, 1), round(t, 1)) for _p, d, t in m0["ends"]], sq_res=Polygon_area(c0["tj"].get("reserved")))
                imgs.insert(0, a0)
            except Exception as ex:  # noqa: BLE001
                lines.append("(the square 'before' picture failed: %r)" % (ex,))
        except Exception as ex:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            what, br, lines = n["name"], "", ["(this seat could not be built: %r)" % (ex,)]
            row["error"] = repr(ex)
        rows.append(row)
        cards.append((i, n["name"], imgs, what, br, lines))
        print("%02d %-18s %-7s %s" % (i, n["name"], s["form"], " ".join(lines)[:300]), flush=True)
    return cards, rows


def Polygon_area(ring):
    from shapely.geometry import Polygon
    return Polygon(ring).area if ring else 0.0


def _ends(e):
    return "; ".join("%.1f / %.1f" % t for t in e)


def summary_table(rows):
    def f(v, d=1):
        return "-" if v is None else ("%.*f" % (d, v))
    hd = ("#", "town", "form", "wall", "wall-end gap m (stone / tower) before", "wall-end gap m (stone / tower) fitted [0.0 / <=0.5]",
          "gate residual m before (plan gate to castle gate)", "gate residual m fitted (street end to approach) [<=3]", "stone outside reserve m2 before", "stone outside reserve m2 fitted (page's reserved ring / the fit's whole reserve) [0]",
          "houses on castle before", "houses on castle fitted [0]", "reserve m2 (square before)", "reserve m2 fitted / ceiling",
          "snapped far ends / open ends", "notes")
    body, T = [], {"gap": 0.0, "tow": 0.0, "gate": 0.0, "out": 0.0, "hs": 0, "sq_hs": 0, "over": 0, "snap": 0, "open": 0, "n": 0}
    for r in rows:
        if r.get("error"):
            body.append((r["i"], r["name"], r["form"], "error " + r["error"][:80]) + ("",) * 12)
            continue
        T["n"] += 1
        nh = sum((r.get("houses") or {}).values())
        wall = "no wall" if r.get("nolines") else ("dormant" if r.get("dormant") else "walled")
        gap = ("n/a" if r.get("nolines") else _ends(r["ends"]) or ("crosses" if r.get("cross") else "no end here"))
        T["gap"] = max([T["gap"]] + [e[0] for e in r["ends"]])
        T["tow"] = max([T["tow"]] + [e[1] for e in r["ends"]])
        T["gate"] = max(T["gate"], r["street_end"] or 0.0)
        T["out"] += r["stone_out"]
        T["hs"] += nh
        T["sq_hs"] += r.get("sq_houses") or 0
        T["over"] += 1 if r["reserve"] > r["ceiling"] else 0
        T["snap"] += r.get("snap_far") or 0
        T["open"] += r.get("open_end") or 0
        notes = [t for t, on in (("reserve over ceiling", r["reserve"] > r["ceiling"]), ("town wall dormant (not yet built)", r.get("dormant")),
                                 ("wall runs through the castle", r.get("cross") and not r["ends"]), ("court cut by the wall", r.get("court_cut")),
                                 ("house under the wall", r.get("house_cut")), ("street end %.1f m from approach" % (r["street_end"] or 0), (r["street_end"] or 0) > 3.0)) if on]
        body.append((r["i"], r["name"], r["form"], wall, _ends(r.get("sq_ends") or []) or "-", gap, f(r.get("sq_gate")), f(r["street_end"]),
                     f(r.get("sq_out"), 0), "%s / %s" % (f(r["out"], 0), f(r["stone_out"], 0)), r.get("sq_houses", "-"), nh, f(r.get("sq_res"), 0),
                     "%.0f / %.0f" % (r["reserve"], r["ceiling"]), "%s / %s" % (r.get("snap_far", "-"), r.get("open_end", "-")), "; ".join(notes)))
    tot = ("", "TOTALS (%d seats)" % T["n"], "", "", "", "worst: %.1f / %.1f" % (T["gap"], T["tow"]), "", "worst %.1f" % T["gate"], "",
           "%.0f" % T["out"], T["sq_hs"], T["hs"], "", "%d over ceiling" % T["over"], "%d / %d" % (T["snap"], T["open"]), "")
    return hd, body + [tot]


CSS = """:root{--bg:#f6f3ec;--fg:#2a2620;--mut:#6d6559;--card:#fffdf8;--line:#ddd5c6;--acc:#8a5a1c}
@media (prefers-color-scheme:dark){:root{--bg:#1c1a17;--fg:#ece6da;--mut:#a59b8b;--card:#25221e;--line:#3b362f;--acc:#d9a35a}}
body{background:var(--bg);color:var(--fg);font:15px/1.5 Georgia,serif;margin:0;padding:24px 16px 80px}
main{max-width:1600px;margin:0 auto}h1{font-size:26px;margin:0 0 6px}h2{font-size:18px;margin:0 0 2px}
.lede,.cap{color:var(--mut);max-width:1100px}.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px;margin:18px 0}
.duo{display:grid;grid-template-columns:1fr 1fr;gap:10px}@media(max-width:1000px){.duo{grid-template-columns:1fr}}
img{width:100%;height:auto;border:1px solid var(--line);border-radius:4px;display:block;cursor:zoom-in}
.stat{font:12px/1.4 ui-monospace,Consolas,monospace;color:var(--mut);margin:4px 0}.bad{color:#b03a2e}
textarea{width:100%;box-sizing:border-box;min-height:54px;margin-top:6px;font:14px/1.4 inherit;background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:4px;padding:6px}
.bar{position:sticky;top:0;background:var(--bg);padding:8px 0;z-index:2;display:flex;gap:10px;align-items:center;border-bottom:1px solid var(--line)}
button{font:inherit;padding:6px 14px;border-radius:6px;border:1px solid var(--acc);background:var(--acc);color:#fff;cursor:pointer}"""
JS = """const KEY='castle-town-fit:';const boxes=[...document.querySelectorAll('textarea[data-id]')];
for(const t of boxes){try{t.value=localStorage.getItem(KEY+t.dataset.id)??''}catch(e){}
t.addEventListener('input',()=>{try{localStorage.setItem(KEY+t.dataset.id,t.value)}catch(e){}})}
document.getElementById('copy').addEventListener('click',()=>{
const o={};for(const t of boxes){if(t.value.trim())o[t.dataset.id]=t.value.trim()}
const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(o,null,1)],{type:'application/json'}));
a.download='castle_town_comments.json';document.body.appendChild(a);a.click();a.remove();
document.getElementById('msg').textContent='Exported '+Object.keys(o).length+' comments.'})"""
EYE = ("Player's eye: walking up the gate street, does he reach the castle gate; does the town wall meet the castle wall, or leave "
       "a gap a raider would walk through; does anyone's house stand in a moat or a wall. Red houses are the ones that do.")


def write_page(cards, out_dir, rows):
    hd, body = summary_table(rows)
    tab = ("<table class=sum><tr>%s</tr>%s</table>" % ("".join("<th>%s</th>" % html.escape(h) for h in hd),
           "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % html.escape(str(v)) for v in r) for r in body)))
    P = ["<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
         "<title>Castle Town Fit</title><style>%s.sum{border-collapse:collapse;font:12px/1.3 ui-monospace,Consolas,monospace;display:block;overflow-x:auto}"
         ".sum td,.sum th{border:1px solid var(--line);padding:3px 6px;text-align:left}.trio{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}"
         "@media(max-width:1000px){.trio{grid-template-columns:1fr}}</style></head><body><main><h1>Towns round their fitted castles</h1>" % CSS,
         "<p class=lede>The REAL castle drawn in each town plan. %s</p>" % html.escape(LEGEND),
         "<p class=lede>%s Click a picture for full size; each picture has its own comment box.</p>" % html.escape(EYE),
         "<p class=lede>Table: targets in square brackets. 'before' = the old square reserved for the castle, drawn from the same blob without the fit; "
         "'fitted' = the town planned round the castle's fitted footprint. Wall-end gap is the distance from each town-wall end at the castle to "
         "the castle's stone / to its nearest tower.</p>", tab,
         "<div class=bar><button id=copy>Export comments</button><span id=msg></span></div>"]
    for i, name, imgs, what, br, lines in cards:
        cap = {"before": "BEFORE: the old square", "after": "AFTER: fitted", "castle": "the castle on its own ground (fitted)"}
        figs = ""
        for f_ in imgs:
            k = f_.rsplit("_", 1)[1][:-4]
            figs += ("<figure><a href='%s' target=_blank><img loading=lazy src='%s' alt='%s %s'></a><figcaption class=cap>%s</figcaption>"
                     "<textarea data-id='%s' placeholder='Comment on %s'></textarea></figure>" % (f_, f_, html.escape(name), k, cap.get(k, k), f_, f_))
        P.append("<section class=card><h2>%02d &middot; %s</h2><p class=cap>%s</p><div class=trio>%s</div><ul class=cap>%s</ul></section>"
                 % (i, html.escape(name), html.escape(what), figs, "".join("<li>%s</li>" % html.escape(t) for t in lines)))
    P.append("</main><script>%s</script></body></html>" % JS)
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(P))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--seats", type=int, default=WANT)
    args = ap.parse_args(argv)
    os.makedirs(args.out_dir, exist_ok=True)
    os.environ.setdefault("SOVEREIGN_WORLD_DIR", tempfile.mkdtemp(prefix="castle_town_page_"))
    from db import castle_fixtures as cfx
    seats = pick(cfx.load_fit()["seats"], args.seats)
    cards, rows = build(seats, args.out_dir)
    write_page(cards, args.out_dir, rows)
    hd, body = summary_table(rows)
    print("\t".join(hd))
    for r in body:
        print("\t".join(str(v) for v in r))
    print("wrote %d seats to %s" % (len(cards), os.path.join(args.out_dir, "index.html")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
