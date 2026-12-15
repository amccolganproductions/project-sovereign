"""Castle envelope, wall decision, and built-plan footprint contract (Package P2).

At world forge, only `{"county_wealth": float, "v": 2}` is stamped onto each
Fortification's `blob["envelope"]` via `stamp` (`read` retrieves it).

Once a castle's archetype is chosen during plan generation, `wall_decision`
decides deterministically whether the castle starts walled at birth:
  - ring archetypes (`RING_ARCHES`) are always walled (`True`);
  - open archetypes roll against `walled_chance(tier, county_wealth, archetype)`
    using `SEED_LABEL`.

Once a `CastlePlan` has been built, `footprint(plan)` computes its true outer
geometry from the built plan itself:
  - `grounds_size`: the plan's own `grounds_size`;
  - `walled_at_birth`: the plan's curtain flag (`True` for ring archetypes);
  - `gate_side`: `"N" | "E" | "S" | "W"` from the plan's entrance;
  - `reserved_curtain`: `None` when walled at birth, else the geometry of the
    curtain this plan WOULD have built (`curtain.would_be_curtain`);
  - `terrace`: `{"half": grounds_size / 2.0, "apron": TERRACE_APRON_M}`.

`curtain_built(fort_blob, works_built)` is the single source of truth for
whether a castle's curtain wall currently stands: `True` when walled at birth,
or `works_built` carries `"walls"`, or no envelope exists (legacy worlds).
"""
from __future__ import annotations

import copy
import json
import zlib
from typing import Any

from db.castle_grammar.curtain import RING_ARCHES

ENVELOPE_VERSION: int = 2

# Starting base chance of starting walled by fortification tier (1..5).
BASE_BY_TIER: dict[int, float] = {
    1: 0.20,
    2: 0.33,
    3: 0.60,
    4: 0.75,
    5: 0.90,
}

# County wealth (`County.blob["wealth"]` / `c["wealth_mult"]` at forge):
# ordinary counties span 0.8 (landlocked mountain) to 2.0 (coastal + river),
# median ~1.4; duchy/kingdom capitals sit higher and clamp at WALLED_CHANCE_MAX.
WEALTH_RANGE: tuple[float, float] = (0.8, 2.0)
WEALTH_MID: float = 1.4
WEALTH_SLOPE: float = 0.42
WALLED_CHANCE_MIN: float = 0.05
WALLED_CHANCE_MAX: float = 0.95

GATE_SIDES: tuple[str, ...] = ("N", "E", "S", "W")
DEFAULT_GATE_SIDE: str = "S"
TERRACE_APRON_M: float = 8.0

SEED_LABEL: str = "castle_envelope:walled_at_birth"


def _crc(fort_id: str, label: str = SEED_LABEL) -> int:
    """Deterministic 32-bit hash isolated to its own label stream."""
    return zlib.crc32(f"{fort_id}|{label}".encode("utf-8")) & 0xFFFFFFFF


def _seeded_unit(fort_id: str, label: str = SEED_LABEL) -> float:
    """Deterministic uniform draw in [0.0, 1.0) from `fort_id` and `label`."""
    return (_crc(fort_id, label) % 1_000_000) / 1_000_000.0


def walled_chance(tier: int, county_wealth: float, archetype: str | None = None) -> float:
    """Probability in [0.05, 0.95] (or 1.0 for a ring archetype) of starting walled."""
    if archetype in RING_ARCHES:
        return 1.0
    t = max(1, min(5, int(tier)))
    base = float(BASE_BY_TIER[t])
    w = float(WEALTH_MID if county_wealth is None else county_wealth)
    p = base + WEALTH_SLOPE * (w - WEALTH_MID)
    return max(WALLED_CHANCE_MIN, min(WALLED_CHANCE_MAX, p))


def wall_decision(
    fort_id: str,
    tier: int,
    county_wealth: float,
    archetype: str | None = None,
) -> bool:
    """Pure, deterministic decision of whether `fort_id` starts walled at birth."""
    if archetype in RING_ARCHES:
        return True
    p = walled_chance(tier, county_wealth, archetype=archetype)
    return bool(_seeded_unit(str(fort_id), SEED_LABEL) < p)


def _gate_side_of_plan(plan: dict[str, Any]) -> str:
    explicit = plan.get("gate_side")
    if explicit in GATE_SIDES:
        return str(explicit)
    ent = plan.get("entrance")
    if isinstance(ent, dict):
        try:
            ex = float(ent["x"])
            ey = float(ent["y"])
            hw = max(float(plan.get("width") or 1.0) / 2.0, 1.0)
            hl = max(float(plan.get("length") or 1.0) / 2.0, 1.0)
            nx, ny = ex / hw, ey / hl
            if abs(nx) < 1e-6 and abs(ny) < 1e-6:
                ent_key = ent.get("room")
                for r in plan.get("rooms") or ():
                    if r.get("key") == ent_key and r.get("outer") in GATE_SIDES:
                        return str(r["outer"])
                return DEFAULT_GATE_SIDE
            if abs(ny) >= abs(nx):
                return "S" if ny <= 0.0 else "N"
            return "E" if nx > 0.0 else "W"
        except (KeyError, TypeError, ValueError):
            pass
    return DEFAULT_GATE_SIDE


def footprint(plan: dict[str, Any]) -> dict[str, Any]:
    """Compute a castle's outer footprint from its already-built `CastlePlan`."""
    grounds_size = float(plan["grounds_size"])
    walled_at_birth = bool(
        plan.get("curtain") or (plan.get("archetype") in RING_ARCHES)
    )
    gate_side = _gate_side_of_plan(plan)
    if walled_at_birth:
        reserved_curtain = None
    else:
        from db.castle_grammar import curtain as _curtain

        wbc = getattr(_curtain, "would_be_curtain", None)
        reserved_curtain = wbc(plan) if callable(wbc) else None
    terrace = {
        "half": grounds_size / 2.0,
        "apron": float(TERRACE_APRON_M),
    }
    return {
        "grounds_size": grounds_size,
        "walled_at_birth": walled_at_birth,
        "gate_side": gate_side,
        "reserved_curtain": reserved_curtain,
        "terrace": terrace,
    }


def _parse_blob(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
            return dict(parsed) if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _normalize_stamped(env_or_wealth: Any) -> dict[str, Any] | None:
    if isinstance(env_or_wealth, (int, float)) and not isinstance(env_or_wealth, bool):
        return {
            "county_wealth": float(env_or_wealth),
            "v": ENVELOPE_VERSION,
        }
    if isinstance(env_or_wealth, dict):
        cw = env_or_wealth.get("county_wealth")
        if cw is None:
            return None
        out = {
            "county_wealth": float(cw),
            "v": ENVELOPE_VERSION,
        }
        if env_or_wealth.get("ground"):
            out["ground"] = copy.deepcopy(env_or_wealth["ground"])   # (CT-3, R2) only when stamped: else as today
        return out
    return None


def _extract_envelope(blob: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(blob, dict):
        return None
    env = blob.get("envelope")
    if isinstance(env, dict) and "county_wealth" in env:
        out = {
            "county_wealth": float(env["county_wealth"]),
            "v": int(env.get("v", ENVELOPE_VERSION)),
        }
        if env.get("ground"):
            # (CT-3, R2) the ground the pick reads (a town seat's spot, D9) reaches the grammar; an envelope without
            # one reads exactly as before, so castle_plan's `plan["envelope"] != env` re-solves no old plan
            out["ground"] = copy.deepcopy(env["ground"])
        return out
    if "county_wealth" in blob and "v" in blob:
        return {
            "county_wealth": float(blob["county_wealth"]),
            "v": int(blob.get("v", ENVELOPE_VERSION)),
        }
    return None


def stamp(conn: Any, fort_id: str, env: Any) -> dict[str, Any]:
    """Stamp `{"county_wealth": float, "v": 2}` onto `Fortification.blob["envelope"]`."""
    stamped = _normalize_stamped(env)
    if not fort_id or stamped is None:
        return {}
    res = conn.execute(
        "MATCH (f:LocationNode {id: $f}) RETURN f.blob",
        {"f": str(fort_id)},
    )
    if not res.has_next():
        return {}
    row = res.get_next()
    blob = _parse_blob(row[0] if row else None)
    blob["envelope"] = copy.deepcopy(stamped)
    conn.execute(
        "MATCH (f:LocationNode {id: $f}) SET f.blob = $b",
        {"f": str(fort_id), "b": json.dumps(blob)},
    )
    return copy.deepcopy(stamped)


def read(conn_or_blob: Any, fort_id: str | None = None) -> dict[str, Any] | None:
    """Return the stamped `{"county_wealth": float, "v": 2}` from `(conn, fort_id)` or a blob."""
    if conn_or_blob is None:
        return None
    if hasattr(conn_or_blob, "execute"):
        if not fort_id:
            return None
        try:
            res = conn_or_blob.execute(
                "MATCH (f:LocationNode {id: $f}) RETURN f.blob",
                {"f": str(fort_id)},
            )
            if not res.has_next():
                return None
            row = res.get_next()
            blob = _parse_blob(row[0] if row else None)
        except Exception:
            return None
        return _extract_envelope(blob)
    blob = _parse_blob(conn_or_blob)
    return _extract_envelope(blob)


def walls_level(works_built: Any) -> int:
    """Return the built castle-walls level from a county `works_built` dict (0 if unbuilt)."""
    if not isinstance(works_built, dict) or "walls" not in works_built:
        return 0
    entry = works_built.get("walls")
    if entry is None or entry is False:
        return 0
    if isinstance(entry, bool):
        return 1 if entry else 0
    if isinstance(entry, (int, float)):
        return max(0, int(entry))
    if isinstance(entry, dict):
        lv = entry.get("level")
        if lv is not None and not isinstance(lv, bool):
            try:
                return max(0, int(lv))
            except (TypeError, ValueError):
                return 1
        return 1
    return 1


def predicted_walled_at_birth(fort_id: str, tier: int, county_wealth: float, envelope: dict | None = None,
                              site_src: dict | None = None) -> bool:
    """The wall decision a castle's plan WILL make before the plan exists (P4b; P11 review BLOCKER 1):
    the archetype the grammar's first attempt picks (assemble._seed_for(fort_id, 0)) and wall_decision
    on it, as assemble.solve does. A plan whose first attempt fails its audit may pick again.
    (CT-3) `envelope` / `site_src` (the fort blob's: castle_plan.site_source's shape): the pick reads the same
    ground the plan's will (assemble.first_pick); without them, the tier's draw."""
    import random
    from db.castle_grammar import assemble
    t = max(1, min(5, int(tier)))
    arch = None
    try:
        if assemble.handles(t):
            arch = (assemble.first_pick(str(fort_id), t, envelope, site_src) if envelope is not None else
                    assemble._pick_archetype(t, random.Random(assemble._seed_for(str(fort_id), 0)))[0])
    except Exception:
        arch = None
    return wall_decision(str(fort_id), t, WEALTH_MID if county_wealth is None else float(county_wealth), arch)


def curtain_built(fort_blob: Any, works_built: Any = None, fort_id: str | None = None,
                  tier: int | None = None) -> bool:
    """True when walled at birth, or `works_built` has `"walls"`, or no envelope exists. A castle
    not yet visited (an envelope with only county_wealth) answers the wall decision its plan will
    make (predicted_walled_at_birth) when its fort id and tier are known (given, or on the blob)."""
    if fort_blob is None:
        return True
    blob = _parse_blob(fort_blob)
    if not blob:
        return True
    if "walled_at_birth" in blob:
        return True if bool(blob["walled_at_birth"]) else (walls_level(works_built) > 0)
    env = blob.get("envelope")
    if isinstance(env, dict):
        if "walled_at_birth" in env:
            return True if bool(env["walled_at_birth"]) else (walls_level(works_built) > 0)
        if "curtain" in blob:
            wab = bool(blob.get("curtain") or (blob.get("archetype") in RING_ARCHES))
            return True if wab else (walls_level(works_built) > 0)
        fid = fort_id or blob.get("id")
        t = tier if tier is not None else blob.get("tier")
        if fid and t is not None and walls_level(works_built) <= 0:
            try:
                src = ({"setting": blob["setting"], "joint": blob.get("town_joint") or blob.get("town_fit_pre")}
                       if isinstance(blob.get("setting"), dict) else None)
                return predicted_walled_at_birth(str(fid), int(t), env.get("county_wealth", WEALTH_MID),
                                                 _extract_envelope(blob), src)
            except (TypeError, ValueError):
                pass
        return walls_level(works_built) > 0
    if "county_wealth" in blob:
        return walls_level(works_built) > 0
    return True


# ---------------------------------------------------------------------------
# castle_fit (PLAN_FIT D2): what the town reserves round a castle
# ---------------------------------------------------------------------------
CASTLE_FIT_MARGIN_M: float = 4.0     # plots keep a further 4 m off the keep-out (8 m stone to the nearest house plot)
CASTLE_FIT_MOAT_BANK_M: float = 2.0  # the moat's lip to a plot: 6 m
CASTLE_GATE_APRON_M: float = 14.0    # the gate stands this far off the square's face today (town_plan.py:1694)
CASTLE_FIT_VERSION: int = 1
_FIT_RAMP_HW: float = 7.0            # = town_plan.CASTLE_RAMP_HW (the forecourt is 2x this wide)


def _fit_polys(g, dx: float, dz: float) -> list:
    """A shapely geometry -> [[ring, hole, ...], ...] (JSON-safe), moved by (-dx, -dz)."""
    if g is None or g.is_empty:
        return []
    ps = [g] if g.geom_type == "Polygon" else [p for p in getattr(g, "geoms", ()) if p.geom_type == "Polygon"]

    def ring(r):
        return [[round(x - dx, 2), round(z - dz, 2)] for x, z in r.coords]
    return [[ring(p.exterior)] + [ring(i) for i in p.interiors] for p in ps if not p.is_empty]


def castle_fit(plan: dict[str, Any], layout: dict[str, Any], massing: Any) -> dict[str, Any]:
    """The castle's real enclosure as the town must reserve it (PLAN_FIT D2). Pure; JSON-safe.

    Every point is RELATIVE to the castle's placement point (town = joint centre + rel;
    grounds = S/2 + shift + rel, no rotation: castle_town_page.castle_geom's transform).
    Geometry fields are lists of polygons, each a list of rings (exterior first)."""
    import math

    from shapely import affinity
    from shapely.geometry import LineString, Point, Polygon, box
    from shapely.ops import linemerge, unary_union

    from db import castle_grounds as cg
    from db import castle_moat as cm

    S = float(layout["size"])
    sh = (plan.get("site") or {}).get("shift") or [0.0, 0.0]
    ox, oz = S / 2.0 + float(sh[0]), S / 2.0 + float(sh[1])
    blds = layout.get("buildings") or []
    keep = next((b for b in blds if b.get("name") == "Keep"), None)
    walled = bool(plan.get("curtain")) or plan.get("archetype") in RING_ARCHES
    towers, gates, ward = [], [], None          # shapes in the layout frame
    if walled and keep is not None and massing:
        ward = cm._enclosure(cm.massing_parts(keep, massing))      # ALL massing: a ring house's outer walls are `range`
        for m in massing:
            s = cm._block_shape(m, foot=False) if m.get("kind") in ("tower", "gate") else None
            if s is not None and not s.is_empty:
                (towers if m["kind"] == "tower" else gates).append(cm._to_layout(s, keep))
    else:
        walled = False
        rc = layout.get("reserved_curtain") or {}        # keep-centred: grounds = S/2 + p
        rings = [Polygon([(x + S / 2.0, z + S / 2.0) for x, z in r]).buffer(0) for r in rc.get("outlines") or []]
        ward = unary_union(rings) if rings else None
        towers = [Point(x + S / 2.0, z + S / 2.0).buffer(d / 2.0) for x, z, d in rc.get("towers") or []]
        gates = [Point(g[0] + S / 2.0, g[1] + S / 2.0).buffer(max(g[2], g[3]) / 2.0) for g in rc.get("gates") or []]
    if ward is None or ward.is_empty:                     # no walls and nothing reserved: the keep's own lot
        ward = cg._lot_poly(keep, 0.0) if keep is not None else Point(S / 2.0, S / 2.0).buffer(8.0)
    ring = ward.exterior if ward.geom_type == "Polygon" else ward.convex_hull.exterior
    on_edge = [t for t in towers if ring.distance(t) <= 2.0]
    gate_tw = [t for t in on_edge if any(t.distance(g) <= 1.5 for g in gates)]

    mo, moat = layout.get("moat"), None
    if mo:
        moat = LineString(mo["line"]).buffer(float(mo["width"]) / 2.0) if mo.get("source") == "ditch" else cm.water_shape(mo)
    lots = [cg._lot_poly(b, 0.0) for b in blds if b.get("shape") != "moat" and "w" in b and "l" in b]
    # (PLAN_CT2 PAL review B3) `moat_extra`: the other ring the town may yet decide on (town_castle.fit_house: the dry
    # ditch, DITCH_OUT_M farther out than the wet ring) - reserved too, so the approach and forecourt clear both
    extra = [LineString(m["line"]).buffer(float(m["width"]) / 2.0).buffer(CASTLE_FIT_MOAT_BANK_M)
             for m in layout.get("moat_extra") or [] if len(m.get("line") or ()) >= 2]
    reserve = unary_union([ward.buffer(CASTLE_FIT_MARGIN_M)] + lots
                          + ([moat.buffer(CASTLE_FIT_MOAT_BANK_M)] if moat is not None else []) + extra)

    # the gate: the OUTER gatehouse - a gate block on the ward's perimeter, never a house gate in the middle of the
    # bailey (review A1: gates[0] was the inner one on a walled hall_tower, 9-20 m off the real gate); of several,
    # the one nearest the joint's gate (a rebuild) or the plan's entrance (the curtain's gate porch)
    jt_ = (plan.get("site") or {}).get("joint") or {}
    hint = jt_.get("gate_mouth") or jt_.get("gate")
    ent = plan.get("entrance") if isinstance(plan.get("entrance"), dict) else {}
    ref = Point(hint) if hint else (cm._to_layout(Point(float(ent["x"]), float(ent["y"])), keep)
                                    if keep is not None and "x" in ent and "y" in ent else None)
    g0 = None
    if gates:
        g0 = min(gates, key=lambda g: (ring.distance(g) > 2.0, g.distance(ref) if ref is not None else ring.distance(g)))
    gp = g0.centroid if g0 is not None else Point(ward.centroid.x, ward.bounds[3])
    gd = ((plan.get("site") or {}).get("reading") or {}).get("gate_deg")
    site_ring = ((plan.get("style") or {}).get("curtain") or {}).get("mode") == "site"
    if not walled and keep is not None and gd is not None:
        gp = Point(float(keep["x"]), float(keep["z"]))     # (no gatehouse: the keep's road leaves along gate_deg)
        ga = cg._reserved_gates(S / 2.0, rc, gd) if isinstance((plan.get("site") or {}).get("ground"), dict) else []
        if ga:
            # (gate-match) a rule-2 town castle (read on its town's ground packet): the mouth is the reserved line's OWN
            # gate - the run curtain._site_ring seated it on (the best-facing one long enough for the gatehouse), which
            # can stand 30-60 deg off gate_deg's ray from the keep; the castle's roads root there (_site_roads), so the
            # town's street must end there too (seats 2/49 of castle_ct_fixtures: 18 m apart). Of several, the one
            # nearest the gate_deg ray's far point; out square to its run
            b_ = math.radians(float(gd))
            far = (gp.x + math.sin(b_) * S, gp.y - math.cos(b_) * S)
            (gx_, gz_), (nx_, nz_) = min(ga, key=lambda g_: math.dist(g_[0], far))
            if (gx_ - S / 2.0) * nx_ + (gz_ - S / 2.0) * nz_ < 0.0:
                nx_, nz_ = -nx_, -nz_
            gp, gd = Point(gx_, gz_), math.degrees(math.atan2(nx_, -nz_))
    piece = ring.intersection(gp.buffer(max(g0.bounds[2] - g0.bounds[0], g0.bounds[3] - g0.bounds[1]) + 4.0)) \
        if g0 is not None and (gd is None or (walled and not site_ring)) else None
    if piece is not None and not piece.is_empty:
        # a curtain NOT laid on the site reading (the legacy rectangle, a ring house): its gate faces where that
        # curtain put it - the ward ring's outward normal AT the gate block, read over a chord across the whole
        # block (a projecting gatehouse's side walls cancel; the nearest edge alone can be one of them)
        piece = linemerge(piece) if piece.geom_type == "MultiLineString" else piece
        piece = min(getattr(piece, "geoms", [piece]), key=lambda l: l.distance(gp))
        (ax, az), (bx, bz) = piece.coords[0], piece.coords[-1]
        ln = math.hypot(bx - ax, bz - az)
        if ln > 1.0:
            nx, nz = (bz - az) / ln, -(bx - ax) / ln
            if ward.contains(Point(gp.x + nx * ln / 2.0, gp.y + nz * ln / 2.0)):
                nx, nz = -nx, -nz
            gd = math.degrees(math.atan2(nx, -nz))
    if gd is not None:
        # the way the castle's gate was AIMED (castle_site reading gate_deg, as curtain._site_ring lays it), or the
        # normal above: the mouth is where that ray from the gate block leaves the ward. (FIT-4 found the nearest
        # ward edge's normal ~90 deg off on 33 of 64 seats: it lands on the projecting gatehouse's side wall.)
        nx, nz = math.sin(math.radians(float(gd))), -math.cos(math.radians(float(gd)))
        s_ = 0.0       # (unwalled: out past any notch of the reserved line, to where the ray leaves it for good)
        while s_ < 200.0 and (ward.contains(Point(gp.x + nx * s_, gp.y + nz * s_)) or not walled and ward.intersects(
                LineString([(gp.x + nx * s_, gp.y + nz * s_), (gp.x + nx * 200.0, gp.y + nz * 200.0)]))):
            s_ += 0.25
        q = Point(gp.x + nx * s_, gp.y + nz * s_)
    else:
        d = ring.project(gp)
        q = ring.interpolate(d)
        a, b = ring.interpolate(d - 1.0), ring.interpolate(d + 1.0)
        tx, tz = b.x - a.x, b.y - a.y
        ln = math.hypot(tx, tz) or 1.0
        nx, nz = tz / ln, -tx / ln
        if ward.contains(Point(q.x + nx * 0.5, q.y + nz * 0.5)):
            nx, nz = -nx, -nz
    t = 0.0
    while t < 200.0 and reserve.contains(Point(q.x + nx * t, q.y + nz * t)):
        t += 0.25
    ap = (q.x + nx * (t + 1.0), q.y + nz * (t + 1.0))
    fc = box(0.0, -_FIT_RAMP_HW, t + 1.0 + CASTLE_GATE_APRON_M, _FIT_RAMP_HW)      # the gate mouth out to the street's end
    fc = affinity.translate(affinity.rotate(fc, math.degrees(math.atan2(nz, nx)), origin=(0, 0)), q.x, q.y).difference(ward)
    reserve = unary_union([reserve.difference(fc), ward]).simplify(0.5, preserve_topology=True)
    pr = [(x * nx + z * nz, -x * nz + z * nx) for p in getattr(reserve, "geoms", [reserve]) for x, z in p.exterior.coords]
    ext = [round((max(p[0] for p in pr) - min(p[0] for p in pr)) / 2.0, 2), round((max(p[1] for p in pr) - min(p[1] for p in pr)) / 2.0, 2)]

    def pt(x, z):
        return [round(x - ox, 2), round(z - oz, 2)]

    def tw(t):
        return [*pt(t.centroid.x, t.centroid.y), round(max(t.bounds[2] - t.bounds[0], t.bounds[3] - t.bounds[1]), 2)]
    return {
        "v": CASTLE_FIT_VERSION, "walled": walled, "grounds_size": S, "shift": [float(sh[0]), float(sh[1])],
        "ward": _fit_polys(ward, ox, oz), "towers": [tw(t) for t in on_edge], "gate_towers": [tw(t) for t in gate_tw],
        "moat": _fit_polys(moat, ox, oz), "gate": pt(q.x, q.y), "approach": pt(*ap),
        "reserve": _fit_polys(reserve, ox, oz), "forecourt": _fit_polys(fc, ox, oz),
        "bound": _fit_polys(ward.buffer(max(2.5, CASTLE_FIT_MARGIN_M / 2.0)), ox, oz),
        "facing_deg": round(math.degrees(math.atan2(nx, -nz)) % 360.0, 2), "extent": ext,
        # (CT-3, D4) the frame's turn on its ground (assemble: fits[arch].turn_deg), only where the plan was given one
        **({"turn_deg": float(plan["site"]["turn_deg"])} if "turn_deg" in (plan.get("site") or {}) else {}),
    }
