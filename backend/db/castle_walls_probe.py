"""
Castle envelope & curtain walls probe (Package P2): verifies db/castle_envelope.py,
db/castle_plan.py, db/castle_grammar/curtain.py, and db/castle_grounds.py.

Pure geometry + deterministic RNG probe (needs no world database); runs standalone
or through run_probes.py:
    backend/.venv/Scripts/python.exe backend/db/castle_walls_probe.py
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe castle_walls_probe

Checks:
  (a) No-envelope identity: plans and grounds built with envelope=None match the
      unchanged call path by stable JSON SHA-256 hash across tiers 1..5.
  (b) Over 98 synthetic forts with the measured tier mix (87 T2, 2 T3, 6 T4, 3 T5)
      and county wealth spread evenly over WEALTH_RANGE, walled-at-birth share lies
      in [0.33, 0.47] and is higher in the richest third than in the poorest third.
  (c) Unwalled keeps (`not curtain_built`) have no ring buildings, carry
      `reserved_curtain`, and have no building, yard/garden, well, or tree inside
      the reserved curtain band (plus fallback `reserved_curtain_fallback: True`
      when `would_be_curtain` returns None).
  (d) `curtain_built` true on an unwalled-at-birth castle draws the ring on the
      reserved curtain outline and stamps `curtain_level` (1 default, or works level).
  (e) No layout ever carries two rings (neither open walled plans nor ring
      archetypes get `_template_ring` on top of their own ring).
  (f) Determinism: two builds produce byte-identical JSON hashes.
  (g) With an envelope, every sample fort across tiers 1..5 has the SAME archetype,
      the same rooms outside the curtain's own rooms, and the same `grounds_size`
      as the legacy plan whose curtain roll is forced to the same outcome.
  (h) Over the 98-fort world, ZERO archetypes differ between the enveloped plan
      and the legacy plan.
  (i) An unwalled keep's `reserved_curtain` equals `curtain_outline` of the same
      fort's forced-walled plan.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import sys
from unittest import mock

from shapely.geometry import LinearRing, LineString, Point, Polygon
from shapely.ops import unary_union

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from db import castle_envelope as ce  # noqa: E402
from db import castle_fixtures as cfx  # noqa: E402
from db import castle_grounds as cg  # noqa: E402
from db import castle_moat as cm  # noqa: E402
from db import castle_plan as cp  # noqa: E402
from db import keep_dims as kd  # noqa: E402
from db.castle_grammar import geometry as G  # noqa: E402
from db.castle_grammar.curtain import (  # noqa: E402
    RING_ARCHES,
    curtain_outline,
    is_curtain_room,
    would_be_curtain,
)

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    suffix = ("  -- " + detail) if (detail and not cond) else ""
    print(("PASS " if cond else "FAIL ") + name + suffix)


def _json_hash(obj) -> str:
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class _MockResult:
    def __init__(self, rows):
        self._rows = list(rows)
        self._idx = 0

    def has_next(self) -> bool:
        return self._idx < len(self._rows)

    def get_next(self):
        row = self._rows[self._idx]
        self._idx += 1
        return row


class _MockConn:
    """Minimal LocationNode blob store for pure stamp/read and build_castle_plan checks."""

    def __init__(self, blobs: dict[str, str] | None = None):
        self.blobs: dict[str, str] = dict(blobs or {})

    def execute(self, query: str, params: dict | None = None):
        p = params or {}
        q = " ".join(query.split())
        if "RETURN f.blob" in q:
            fid = str(p.get("f") or "")
            if fid in self.blobs:
                return _MockResult([[self.blobs[fid]]])
            return _MockResult([])
        if "SET f.blob = $b" in q:
            fid = str(p.get("f") or "")
            self.blobs[fid] = str(p.get("b") or "")
            return _MockResult([])
        return _MockResult([])


def _band_geom_in_layout(rc: dict, c: float):
    parts = []
    for piece in rc.get("band") or ():
        outer = [(c + float(x), c + float(y)) for x, y in (piece.get("outer") or ())]
        if len(outer) < 3:
            continue
        holes = [
            [(c + float(x), c + float(y)) for x, y in h]
            for h in (piece.get("holes") or ())
            if len(h) >= 3
        ]
        poly = Polygon(outer, holes).buffer(0)
        if not poly.is_empty:
            parts.append(poly)
    if not parts:
        return Polygon()
    return unary_union(parts).buffer(0)


def _outlines_geom(rc: dict):
    parts = [
        Polygon([(float(x), float(y)) for x, y in ring]).buffer(0)
        for ring in (rc.get("outlines") or ())
        if len(ring) >= 3
    ]
    return unary_union(parts).buffer(0) if parts else Polygon()


def _nested_close(a_vals, b_vals, tol: float) -> bool:
    if len(a_vals) != len(b_vals):
        return False
    for av, bv in zip(a_vals, b_vals):
        if isinstance(av, (list, tuple)) and isinstance(bv, (list, tuple)):
            if not _nested_close(av, bv, tol):
                return False
        elif abs(float(av) - float(bv)) > tol:
            return False
    return True


def _curtains_match(a: dict | None, b: dict | None, tol: float = 0.02) -> tuple[bool, str]:
    """Compare two curtain_outline dicts, allowing <=2cm rounding from G.centre_plan."""
    if a == b:
        return True, ""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False, f"None/type mismatch: {type(a).__name__} vs {type(b).__name__}"
    if a.get("mode") != b.get("mode"):
        return False, f"mode {a.get('mode')} != {b.get('mode')}"
    if abs(float(a.get("wall_thickness", 0.0)) - float(b.get("wall_thickness", 0.0))) > 1e-6:
        return False, "wall_thickness mismatch"
    for key in ("bbox", "enclosure_bbox", "runs", "towers", "gates"):
        if not _nested_close(a.get(key) or [], b.get(key) or [], tol):
            return False, f"{key} differs beyond {tol}m"
    if len(a.get("outlines") or []) != len(b.get("outlines") or []):
        return False, "outlines count mismatch"
    if len(a.get("band") or []) != len(b.get("band") or []):
        return False, "band count mismatch"
    band_sym = _band_geom_in_layout(a, 0.0).symmetric_difference(_band_geom_in_layout(b, 0.0)).area
    out_sym = _outlines_geom(a).symmetric_difference(_outlines_geom(b)).area
    if band_sym > 0.5 or out_sym > 0.5:
        return False, f"polygon sym_diff band={band_sym:.3f}m2 outlines={out_sym:.3f}m2"
    return True, ""


def _ring_counts(layout: dict, plan: dict | None) -> tuple[bool, bool]:
    blds = layout.get("buildings") or []
    has_template_ring = any(
        b.get("shape") in ("wall", "tower", "gate") for b in blds
    )
    keep = next((b for b in blds if b.get("name") == "Keep"), None)
    massing = (keep or {}).get("massing") or []
    has_plan_ring = bool(
        (plan and plan.get("archetype") in RING_ARCHES)
        or (plan and plan.get("curtain") and any(m.get("kind") == "wall" for m in massing))
    )
    return has_template_ring, has_plan_ring


def main() -> int:
    # --- Stamp / read / legacy curtain_built checks --------------------------
    mconn = _MockConn({"fort_stamp_1": json.dumps({"wealth": 1.4})})
    env_s = {"county_wealth": 1.4, "v": ce.ENVELOPE_VERSION}
    ce.stamp(mconn, "fort_stamp_1", env_s)
    read_back = ce.read(mconn, "fort_stamp_1")
    check("stamp/read round-trips envelope on Fortification blob", read_back == env_s)
    saved_blob = json.loads(mconn.blobs["fort_stamp_1"])
    check("stamp preserves existing Fortification blob keys", saved_blob.get("wealth") == 1.4)
    check(
        "curtain_built with no envelope defaults to True (legacy world)",
        ce.curtain_built(None, None) is True and ce.curtain_built({}, None) is True,
    )

    # --- (a) No-envelope identity across tiers 1..5 --------------------------
    sample_no_env = [
        ("probe_id_t1_a", 1),
        ("probe_id_t2_a", 2),
        ("probe_id_t2_b", 2),
        ("probe_id_t3_a", 3),
        ("probe_id_t4_a", 4),
        ("probe_id_t5_a", 5),
    ]
    all_plan_id = True
    all_grounds_id = True
    for fid, tier in sample_no_env:
        manifest = cp.synthetic_manifest(tier)
        manifest["fort_id"] = fid
        p_def = cp.solve_plan(fid, manifest, {})
        p_none = cp.solve_plan(fid, manifest, {}, envelope=None)
        if _json_hash(p_def) != _json_hash(p_none):
            all_plan_id = False
        with mock.patch("db.household_generator.household_manifest", return_value=manifest):
            bp_def = cp.build_castle_plan(_MockConn(), fid)
            bp_none = cp.build_castle_plan(_MockConn(), fid, envelope=None)
        if _json_hash(bp_def) != _json_hash(bp_none):
            all_plan_id = False
        g_def = cg.build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=p_def)
        g_none = cg.build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=p_none, envelope=None)
        if _json_hash(g_def) != _json_hash(g_none):
            all_grounds_id = False
    check(
        "(a) build_castle_plan / solve_plan with envelope=None equals unchanged path",
        all_plan_id,
    )
    check(
        "(a) build_castle_grounds_layout with envelope=None equals unchanged path",
        all_grounds_id,
    )

    # --- (b) & (h) 98 synthetic forts with measured tier mix & even county wealth
    tiers_98 = ([2] * 87) + ([3] * 2) + ([4] * 6) + ([5] * 3)
    w_lo, w_hi = ce.WEALTH_RANGE
    n_forts = len(tiers_98)
    wealth_grid = [w_lo + (w_hi - w_lo) * i / float(n_forts - 1) for i in range(n_forts)]
    rows_98 = []
    arch_diffs: list[str] = []

    for idx, tier in enumerate(tiers_98):
        w_val = round(wealth_grid[(idx * 37) % n_forts], 4)
        fid = f"syn_world_fort_{idx:03d}"
        env = {"county_wealth": w_val, "v": ce.ENVELOPE_VERSION}
        m_env = cp.synthetic_manifest(tier)
        m_env["fort_id"] = fid
        plan_env = cp.solve_plan(fid, m_env, {}, envelope=env)
        m_leg = cp.synthetic_manifest(tier)
        m_leg["fort_id"] = fid
        # (h) compares like with like: the legacy plan with its curtain roll FORCED to the outcome
        # the envelope chose (the legacy solver may settle on another archetype when its own roll
        # goes the other way, which is not a difference the envelope made).
        _walled_env = bool(plan_env.get("curtain"))
        with mock.patch("db.castle_grammar.curtain._curtain_roll", return_value=_walled_env):
            plan_leg = cp.solve_plan(fid, m_leg, {}, envelope=None)
        if plan_env.get("archetype") != plan_leg.get("archetype"):
            arch_diffs.append(
                f"{fid} (T{tier}): env={plan_env.get('archetype')} vs leg={plan_leg.get('archetype')}"
            )
        wab = bool(plan_env.get("curtain") or (plan_env.get("archetype") in RING_ARCHES))
        rows_98.append((fid, tier, w_val, env, plan_env, plan_leg, wab))

    walled_total = sum(1 for r in rows_98 if r[6])
    share_total = walled_total / float(n_forts)

    by_wealth = sorted(rows_98, key=lambda r: (r[2], r[0]))
    third_a = by_wealth[:33]
    third_b = by_wealth[33:65]
    third_c = by_wealth[65:]
    share_poor = sum(1 for r in third_a if r[6]) / float(len(third_a))
    share_mid = sum(1 for r in third_b if r[6]) / float(len(third_b))
    share_rich = sum(1 for r in third_c if r[6]) / float(len(third_c))

    print("\n--- Walled-at-birth share over 98 synthetic forts ---")
    print(f"  Overall: {walled_total}/{n_forts} = {share_total:.3f}")
    print("  By tier:")
    for t in (2, 3, 4, 5):
        sub = [r for r in rows_98 if r[1] == t]
        w_cnt = sum(1 for r in sub if r[6])
        print(f"    tier {t}: {w_cnt:2d}/{len(sub):2d} ({w_cnt / float(len(sub)):.3f})")
    print("  By county-wealth third:")
    print(f"    poorest third ({third_a[0][2]:.2f}..{third_a[-1][2]:.2f}): "
          f"{sum(1 for r in third_a if r[6]):2d}/{len(third_a)} ({share_poor:.3f})")
    print(f"    middle third  ({third_b[0][2]:.2f}..{third_b[-1][2]:.2f}): "
          f"{sum(1 for r in third_b if r[6]):2d}/{len(third_b)} ({share_mid:.3f})")
    print(f"    richest third ({third_c[0][2]:.2f}..{third_c[-1][2]:.2f}): "
          f"{sum(1 for r in third_c if r[6]):2d}/{len(third_c)} ({share_rich:.3f})\n")

    check(
        "(b) 98-fort world share walled at birth is in [0.33, 0.47]",
        0.33 <= share_total <= 0.47,
        f"got {share_total:.3f}",
    )
    check(
        "(b) richest county third has higher walled share than poorest third",
        share_rich > share_poor,
        f"richest={share_rich:.3f} vs poorest={share_poor:.3f}",
    )
    for r_arch in sorted(RING_ARCHES):
        check(
            f"(b) ring archetype '{r_arch}' wall_decision is always True",
            ce.wall_decision("ring_check_fort", 3, w_lo, archetype=r_arch) is True,
        )

    # --- (c) Unwalled keeps: no ring building, reserved_curtain clear --------
    unwalled_cases: list[tuple[str, int, dict, dict]] = []
    for tier in (1, 2, 3, 4, 5):
        for step in range(80):
            fid = f"unwalled_probe_t{tier}_{step:02d}"
            env = {"county_wealth": 0.8, "v": ce.ENVELOPE_VERSION}
            if ce.wall_decision(fid, tier, 0.8, archetype="tower"):
                continue
            manifest = cp.synthetic_manifest(tier)
            manifest["fort_id"] = fid
            plan = cp.solve_plan(fid, manifest, {}, envelope=env)
            fp = ce.footprint(plan)
            if not fp["walled_at_birth"]:
                unwalled_cases.append((fid, tier, env, plan))
                if sum(1 for _f, t0, _e, _p in unwalled_cases if t0 == tier) >= 2:
                    break

    check(
        "(c) found unwalled sample forts across all tiers 1..5",
        len({t for _f, t, _e, _p in unwalled_cases}) == 5,
    )

    no_ring_ok = True
    band_clear_ok = True
    band_detail = ""
    built_layouts: list[tuple[str, dict, dict | None]] = []

    for fid, tier, env, plan in unwalled_cases:
        lay = cg.build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=plan, envelope=env)
        built_layouts.append((fid, lay, plan))

        has_tmpl, has_plan_r = _ring_counts(lay, plan)
        if has_tmpl or has_plan_r or plan.get("curtain"):
            no_ring_ok = False
            band_detail = f"{fid}: unexpected ring (tmpl={has_tmpl}, plan={has_plan_r})"
        rc = lay.get("reserved_curtain")
        if not isinstance(rc, dict) or not rc.get("band") or not rc.get("outlines"):
            band_clear_ok = False
            band_detail = f"{fid}: missing or empty reserved_curtain"
            continue
        c = float(lay["size"]) / 2.0
        band_poly = _band_geom_in_layout(rc, c)
        if band_poly.is_empty:
            band_clear_ok = False
            band_detail = f"{fid}: empty band polygon"
            continue
        band_strict = band_poly.buffer(-1e-3)
        for b in lay.get("buildings") or []:
            if b.get("name") == "Keep":
                continue
            b_poly = cg._lot_poly(b)
            if b_poly.intersects(band_strict):
                band_clear_ok = False
                band_detail = f"{fid}: {b.get('name')} ({b.get('shape')}) intersects reserved_curtain"
                break
        for r in plan.get("rooms") or []:
            if int(r.get("z", 0)) != 0:
                continue
            from shapely import affinity
            r_poly = affinity.translate(G.shape_of(r), c, c)
            if r_poly.intersection(band_poly).area > 0.35:
                band_clear_ok = False
                band_detail = f"{fid}: Keep room {r.get('key')} overlaps reserved_curtain"
                break
        for tr in lay.get("trees") or []:
            tx = float(tr["x"] if isinstance(tr, dict) else tr[0])
            tz = float(tr["z"] if isinstance(tr, dict) else tr[1])
            tr_r = float(tr.get("r", 1.5)) if isinstance(tr, dict) else 1.5
            if Point(tx, tz).buffer(tr_r).intersects(band_strict):
                band_clear_ok = False
                band_detail = f"{fid}: tree at ({tx}, {tz}) inside reserved_curtain"
                break

    check(
        "(c) unwalled keeps have zero ring buildings and curtain=False",
        no_ring_ok,
        band_detail,
    )
    check(
        "(c) unwalled keeps have reserved_curtain and zero buildings/yards/trees inside it",
        band_clear_ok,
        band_detail,
    )

    # Extend (c) over unwalled keeps (synthetic + the 135 fixture castles on their ground):
    # (1) served moat/ditch does not intersect reserved band; (2) path centreline in band <= 3.0 m.
    fx = cfx.load()
    fx_base = {f["id"]: f for f in fx["forts"]}
    fx_rows = [(f["id"], f["id"][-8:], f["envelope"], f["setting"], f.get("town_joint")) for f in fx["forts"]] + [
        (v["id"], f"v{vi}", fx_base[v["base"]]["envelope"], v["setting"], fx_base[v["base"]].get("town_joint"))
        for vi, v in enumerate(fx["variants"])
    ]
    band_cases: list[tuple[str, str, dict, dict]] = [(fid, fid, plan, lay) for fid, lay, plan in built_layouts if plan is not None]
    with contextlib.redirect_stdout(io.StringIO()):
        for fid, tag, env_fx, st_fx, jt_fx in fx_rows:
            tier_fx = int(st_fx["tier"])
            if ce.wall_decision(fid, tier_fx, float(env_fx["county_wealth"]), archetype="tower"):
                continue
            m_fx = dict(cp.synthetic_manifest(tier_fx), fort_id=fid)
            p_fx = cp.solve_plan(fid, m_fx, {}, envelope=dict(env_fx), site_src={"setting": st_fx, "joint": jt_fx})
            if not ce.footprint(p_fx)["walled_at_birth"]:
                band_cases.append((fid, tag, p_fx, cg.build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=p_fx, envelope=dict(env_fx))))

    moat_scores: list[tuple[float, str]] = []
    road_scores: list[tuple[float, str]] = []
    moat_band_ok = road_band_ok = True
    legacy_roads: list[tuple[float, str]] = []
    site_fx: list[tuple[str, str, dict, dict]] = []
    for fid, tag, p_b, lay_b in band_cases:
        rc_b, c_b = lay_b.get("reserved_curtain"), float(lay_b["size"]) / 2.0
        band_p = _band_geom_in_layout(rc_b, c_b) if (isinstance(rc_b, dict) and rc_b.get("band")) else Polygon()
        if band_p.is_empty:
            continue
        keep_b = next((b for b in (lay_b.get("buildings") or []) if b.get("name") == "Keep"), None)
        ent_b = keep_b.get("entrance") if keep_b else None
        sv_b = kd.serve_keep(p_b)       # (S8: the keep's served massing, as world_api serves it)
        ms_b = sv_b["massing"] if sv_b else keep_b.get("massing")
        doff = cg.keep_exterior_door((float(ent_b[0]), float(ent_b[1])), ms_b) if isinstance(ent_b, (list, tuple)) and len(ent_b) == 2 else None
        kdoor = [float(keep_b["x"]) + doff[0], float(keep_b["z"]) + doff[1]] if doff is not None else None
        with contextlib.redirect_stdout(io.StringIO()):
            served_b = cg.serve_grounds_layout(lay_b, plan=p_b, keep_massing=ms_b if sv_b else None, keep_door=kdoor, poi_id=fid)
        moat_b = served_b.get("moat")
        if isinstance(moat_b, dict) and moat_b.get("line"):
            pts_m = moat_b["line"]
            m_geom = (cm.water_shape(moat_b) if (moat_b.get("wet", True) and moat_b.get("source") != "ditch")
                      else (LinearRing(pts_m) if (moat_b.get("closed") and len(pts_m) >= 3) else LineString(pts_m)).buffer(float(moat_b["width"]) / 2.0))
            hits = m_geom.intersects(band_p.buffer(-1e-3))
            moat_scores.append((max(m_geom.intersection(band_p).area, 1e-4) if hits else 0.0, tag))
            moat_band_ok = moat_band_ok and not hits
        # (S5) a path crosses the line ONLY at a reserved gate: no other crossing is excused. Every case is
        # measured; an old world's fort (no site) keeps the template's road fan by law (its branch is not
        # touched), so only castles on their ground must pass - the old worlds' figure is printed
        g_pts = [Point(c_b + float(g[0]), c_b + float(g[1])) for g in (rc_b.get("gates") or ()) if len(g) >= 2]
        if not g_pts and isinstance(p_b.get("entrance"), dict) and "x" in p_b["entrance"]:
            g_pts = [Point(c_b + float(p_b["entrance"]["x"]), c_b + float(p_b["entrance"]["y"]))]
        band_chk = band_p.difference(unary_union([pt.buffer(cg.PATH_POCKET + 3.0) for pt in g_pts])) if g_pts else band_p
        in_len = sum(LineString([(float(r["x1"]), float(r["z1"])), (float(r["x2"]), float(r["z2"]))]).intersection(band_chk).length
                     for r in (served_b.get("roads") or []) if math.hypot(float(r["x2"]) - float(r["x1"]), float(r["z2"]) - float(r["z1"])) > 1e-6)
        # (and no crossing of the line itself away from a gate, however short its run in the band)
        line_b = unary_union([LinearRing([(c_b + float(x), c_b + float(z)) for x, z in o]) for o in (rc_b.get("outlines") or ()) if len(o) >= 3])
        pocket = unary_union([pt.buffer(cg.PATH_POCKET + 3.0) for pt in g_pts]) if g_pts else Polygon()
        xs_ = [LineString([(float(r["x1"]), float(r["z1"])), (float(r["x2"]), float(r["z2"]))]).intersection(line_b)
               for r in (served_b.get("roads") or []) if math.hypot(float(r["x2"]) - float(r["x1"]), float(r["z2"]) - float(r["z1"])) > 1e-6]
        off_gate = sum(1 for x_ in xs_ for q in getattr(x_, "geoms", [x_]) if not q.is_empty and not pocket.contains(q))
        in_len += 100.0 * off_gate
        if isinstance(p_b.get("site"), dict):
            road_scores.append((in_len, tag))
            road_band_ok = road_band_ok and (in_len <= 3.0)
            site_fx.append((fid, tag, p_b, ms_b))
        else:
            legacy_roads.append((in_len, tag))

    moat_scores.sort(key=lambda e: (-e[0], e[1]))
    road_scores.sort(key=lambda e: (-e[0], e[1]))
    moat_worst = ", ".join(f"{t}:{v:.2f}m2" for v, t in moat_scores[:5]) or "none"
    road_worst = ", ".join(f"{t}:{v:.2f}m" for v, t in road_scores[:5]) or "none"
    print(f"  (c) unwalled band clearance ({len(road_scores)} site forts, {len(moat_scores)} moated/ditched): worst moat={moat_worst}; worst road={road_worst}; "
          f"old worlds' template roads in the band (not asserted): {sorted(legacy_roads, key=lambda e: -e[0])[:3]}")
    check("(c) unwalled keeps' served moat/ditch does not intersect reserved_curtain band", moat_band_ok, f"worst moat/ditch in band: {moat_worst}")
    check("(c) unwalled keeps' paths do not run along reserved_curtain band (<= 3.0 m outside gate pocket) and cross its line only at a gate (+100 m per other crossing)", road_band_ok, f"worst paths in band: {road_worst}")

    # Also verify fallback when would_be_curtain cannot compute a grammar curtain
    fb_manifest = cp.synthetic_manifest(2)
    fb_manifest["fort_id"] = "fallback_tower_probe"
    fb_plan = cp._solve_tower("fallback_tower_probe", fb_manifest, {})
    fb_env = {"county_wealth": 0.8, "v": ce.ENVELOPE_VERSION}
    fb_lay = cg.build_castle_grounds_layout(
        "fallback_tower_probe", "fallback_tower_probe", 0.0, 0.0, plan=fb_plan, envelope=fb_env,
    )
    check(
        "(c) fallback sets reserved_curtain_fallback=True when would_be_curtain is None",
        would_be_curtain(fb_plan) is None
        and fb_lay.get("reserved_curtain_fallback") is True
        and isinstance(fb_lay.get("reserved_curtain"), dict),
    )

    # --- (d) curtain_built true draws the ring on the reserved band ----------
    works_ring_ok = True
    works_detail = ""
    for fid, tier, env, plan in unwalled_cases[:5]:
        lay_unwalled = cg.build_castle_grounds_layout(
            fid, fid, 0.0, 0.0, plan=plan, envelope=env, works_built=None,
        )
        rc = lay_unwalled["reserved_curtain"]
        c = float(lay_unwalled["size"]) / 2.0
        band_poly = _band_geom_in_layout(rc, c)
        band_cover = band_poly.buffer(1.8)
        band_strict = band_poly.buffer(-1e-3)

        lay_w1 = cg.build_castle_grounds_layout(
            fid, fid, 0.0, 0.0, plan=plan, envelope=env,
            works_built={"walls": {"condition": 100}},
        )
        lay_w2 = cg.build_castle_grounds_layout(
            fid, fid, 0.0, 0.0, plan=plan, envelope=env,
            works_built={"walls": {"level": 2, "condition": 100}},
        )
        built_layouts.append((fid + "_w1", lay_w1, plan))
        built_layouts.append((fid + "_w2", lay_w2, plan))

        if lay_w1.get("curtain_level") != 1 or lay_w2.get("curtain_level") != 2:
            works_ring_ok = False
            works_detail = f"{fid}: curtain_level={lay_w1.get('curtain_level')}/{lay_w2.get('curtain_level')}"
            break
        if "reserved_curtain" in lay_w1:
            works_ring_ok = False
            works_detail = f"{fid}: reserved_curtain still present after walls built"
            break
        # only the lots the built wall ADDED: a keep whose own body is a tower has shape "tower" too
        _before = {(b.get("name"), round(float(b.get("x", 0)), 1), round(float(b.get("z", 0)), 1))
                   for b in lay_unwalled["buildings"]}
        ring_lots = [
            b for b in lay_w1["buildings"]
            if b.get("shape") in ("wall", "tower", "gate")
            and (b.get("name"), round(float(b.get("x", 0)), 1), round(float(b.get("z", 0)), 1)) not in _before
        ]
        has_gate = any(b.get("shape") == "gate" for b in ring_lots)
        has_wall = any(b.get("shape") == "wall" for b in ring_lots)
        if not (has_gate and has_wall):
            works_ring_ok = False
            works_detail = f"{fid}: missing gate or wall lots in built ring ({len(ring_lots)} lots)"
            break
        for rb in ring_lots:
            rb_poly = cg._lot_poly(rb)
            # a wall tower is round and wider than the wall: it must be CENTRED on the outline;
            # walls and the gate must lie within it
            if rb.get("shape") == "tower":
                _off = not band_poly.buffer(1.8).contains(rb_poly.centroid)
            else:
                _off = (not rb_poly.intersects(band_poly)) or rb_poly.difference(band_cover).area > 1.5
            if _off:
                works_ring_ok = False
                works_detail = f"{fid}: ring lot {rb['name']} off reserved_curtain outline"
                break
        for ob in lay_w1["buildings"]:
            if ob.get("shape") in ("wall", "tower", "gate") or ob.get("name") == "Keep":
                continue
            ob_poly = cg._lot_poly(ob)
            if ob_poly.intersects(band_strict):
                works_ring_ok = False
                works_detail = f"{fid}: non-ring lot {ob['name']} overlaps reserved band after walls built"
                break

    check(
        "(d) curtain_built via works draws ring on reserved_curtain outline and stamps curtain_level",
        works_ring_ok,
        works_detail,
    )
    # (S6) the fixture castles on their ground, the curtain built as a work and SERVED: the moat keeps
    # its place round the built ring (never the template's box), no water or ditch on the ring's stone,
    # no path through a wall or tower (the gatehouse is the way through)
    built_bad: list[str] = []
    n_built_moat = 0
    for fid, tag, p_b, ms_b in site_fx:
        env_b = dict(next(e for i_, _t, e, _s, _j in fx_rows if i_ == fid))
        with contextlib.redirect_stdout(io.StringIO()):
            lw = cg.build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=p_b, envelope=env_b, works_built={"walls": {"condition": 100}})
            sw = cg.serve_grounds_layout(lw, plan=p_b, keep_massing=ms_b, keep_door=None, poi_id=fid)
        # (the ring's stone as drawn: a run's lot, a drum's round body - never its bounding square)
        ring_w = unary_union([cg._lot_poly(b) if b.get("shape") == "wall" else
                              Point(float(b["x"]), float(b["z"])).buffer((float(b["w"]) + float(b["l"])) / 4.0)
                              for b in lw["buildings"] if b.get("shape") in ("wall", "tower") and b.get("name") != "Keep"])
        mw = sw.get("moat")
        if isinstance(mw, dict) and mw.get("line"):
            n_built_moat += 1
            gw = (cm.water_shape(mw) if mw.get("wet", True) else (LinearRing(mw["line"]) if (mw.get("closed") and len(mw["line"]) >= 3)
                                                               else LineString(mw["line"])).buffer(float(mw["width"]) / 2.0))
            if mw.get("source") == "template":
                built_bad.append(f"{tag}: template box")
            elif gw.intersection(ring_w).area > 0.5:
                built_bad.append(f"{tag}: {mw.get('source')} on the ring {gw.intersection(ring_w).area:.1f}m2")
        ring_w = ring_w.difference(unary_union([cg._lot_poly(b, 1.0) for b in lw["buildings"] if b.get("shape") == "gate"]))   # (the gate's way through)
        thru = sum(LineString([(float(r["x1"]), float(r["z1"])), (float(r["x2"]), float(r["z2"]))]).intersection(ring_w).length
                   for r in sw.get("roads") or [] if math.hypot(float(r["x2"]) - float(r["x1"]), float(r["z2"]) - float(r["z1"])) > 1e-6)
        if thru > 0.5:
            built_bad.append(f"{tag}: path through the ring {thru:.1f}m")
    print(f"  (d) {len(site_fx)} fixture keeps on their ground with the curtain built ({n_built_moat} moated): {built_bad[:6] or 'clean'}")
    check("(d) a curtain built as a work on a castle's ground: its moat round the ring as before (not the template box), "
          "off the ring's stone, and no path through a wall", not built_bad, "; ".join(built_bad[:6]))

    # --- (e) No layout has two rings (including ring archetypes) -------------
    walled_cases: list[tuple[str, int, dict, dict]] = []
    for tier in (1, 2, 3, 4, 5):
        for step in range(60):
            fid = f"walled_probe_t{tier}_{step:02d}"
            env = {"county_wealth": 2.0, "v": ce.ENVELOPE_VERSION}
            if not ce.wall_decision(fid, tier, 2.0, archetype="tower"):
                continue
            manifest = cp.synthetic_manifest(tier)
            manifest["fort_id"] = fid
            plan = cp.solve_plan(fid, manifest, {}, envelope=env)
            lay = cg.build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=plan, envelope=env)
            built_layouts.append((fid, lay, plan))
            walled_cases.append((fid, tier, env, plan))
            break

    import random as _rnd
    from db.castle_grammar import arch_courtyard, arch_enclosure, assemble as _asm, curtain as _curt

    for r_name, r_fn, r_tier in (
        ("courtyard_house", arch_courtyard.solve, 3),
        ("enclosure", arch_enclosure.solve, 4),
    ):
        fid = f"ring_explicit_{r_name}"
        env = {"county_wealth": 0.8, "v": ce.ENVELOPE_VERSION}
        manifest = cp.synthetic_manifest(r_tier)
        manifest["fort_id"] = fid
        seed = 1234567
        plan = r_fn(fid, manifest, {}, _rnd.Random(seed), seed)
        _curt.wrap(plan, seed, manifest, envelope=env)
        _asm.finish(plan)
        cp.fit_sleepers(plan)
        lay = cg.build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=plan, envelope=env)
        built_layouts.append((fid, lay, plan))

    two_rings = []
    for label, lay, plan in built_layouts:
        has_tmpl, has_plan_r = _ring_counts(lay, plan)
        if has_tmpl and has_plan_r:
            two_rings.append(label)
    check(
        f"(e) zero layouts have two rings across {len(built_layouts)} tested layouts",
        len(two_rings) == 0,
        f"double rings in: {two_rings[:5]}",
    )

    # --- (f) Determinism: two builds produce identical JSON hashes -----------
    det_ok = True
    for idx in (0, 17, 52, 88, 95):
        fid, tier, w_val, _, _, _, _ = rows_98[idx]
        e1 = {"county_wealth": w_val, "v": ce.ENVELOPE_VERSION}
        e2 = {"county_wealth": w_val, "v": ce.ENVELOPE_VERSION}
        m1 = cp.synthetic_manifest(tier)
        m1["fort_id"] = fid
        m2 = cp.synthetic_manifest(tier)
        m2["fort_id"] = fid
        p1 = cp.solve_plan(fid, m1, {}, envelope=e1)
        p2 = cp.solve_plan(fid, m2, {}, envelope=e2)
        fp1 = ce.footprint(p1)
        fp2 = ce.footprint(p2)
        g1 = cg.build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=p1, envelope=e1)
        g2 = cg.build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=p2, envelope=e2)
        if (
            _json_hash(p1) != _json_hash(p2)
            or _json_hash(fp1) != _json_hash(fp2)
            or _json_hash(g1) != _json_hash(g2)
        ):
            det_ok = False
            break
    check("(f) determinism: two full builds produce identical JSON hashes", det_ok)

    # --- (g) Enveloped plan matches legacy plan with forced curtain roll -----
    g_samples: list[tuple[str, int, float]] = [
        (fid, tier, float(env["county_wealth"]))
        for fid, tier, env, _p in unwalled_cases[:5]
    ] + [
        (fid, tier, float(env["county_wealth"]))
        for fid, tier, env, _p in walled_cases[:5]
    ]
    g_ok = True
    g_detail = ""
    for fid, tier, w_val in g_samples:
        env = {"county_wealth": w_val, "v": ce.ENVELOPE_VERSION}
        m_e = cp.synthetic_manifest(tier)
        m_e["fort_id"] = fid
        p_env = cp.solve_plan(fid, m_e, {}, envelope=env)
        arch = p_env.get("archetype")
        want = ce.wall_decision(fid, tier, w_val, archetype=arch)
        open_want = ce.wall_decision(fid, tier, w_val, archetype="tower")

        m_f = cp.synthetic_manifest(tier)
        m_f["fort_id"] = fid
        # a ring castle keeps its own seeded ward roll under the envelope (never forced: 11-15), so the legacy
        # comparison uses the REAL roll for ring archetypes and the envelope's decision for the rest
        from db.castle_grammar import curtain as _curtain_mod
        _real_roll = _curtain_mod._curtain_roll
        with mock.patch(
            "db.castle_grammar.curtain._curtain_roll",
            side_effect=lambda _s, rh, _p, _w=open_want, _r=_real_roll: _r(_s, rh, _p) if rh else _w,
        ):
            p_forced = cp.solve_plan(fid, m_f, {}, envelope=None)

        rooms_env = [r for r in p_env["rooms"] if not is_curtain_room(r, arch)]
        rooms_forced = [r for r in p_forced["rooms"] if not is_curtain_room(r, arch)]
        if (
            p_env.get("archetype") != p_forced.get("archetype")
            or p_env.get("grounds_size") != p_forced.get("grounds_size")
            or rooms_env != rooms_forced
        ):
            g_ok = False
            g_detail = (
                f"{fid} (T{tier}, want={want}): arch {p_env.get('archetype')} vs {p_forced.get('archetype')}, "
                f"grounds {p_env.get('grounds_size')} vs {p_forced.get('grounds_size')}, "
                f"house_rooms_eq={rooms_env == rooms_forced}"
            )
            break
    check(
        "(g) enveloped plan matches forced-roll legacy plan in archetype, house rooms, and grounds_size",
        g_ok,
        g_detail,
    )

    # --- (h) Over the 98-fort world, NO archetype differs vs legacy ----------
    check(
        "(h) 0 of 98 synthetic forts differ in archetype between enveloped and legacy plan",
        len(arch_diffs) == 0,
        f"{len(arch_diffs)} differed: {arch_diffs[:5]}",
    )

    # --- (i) Unwalled keep's reserved_curtain equals forced-walled outline ---
    i_ok = True
    i_detail = ""
    for fid, tier, env, plan_unw in unwalled_cases:
        m_fw = cp.synthetic_manifest(tier)
        m_fw["fort_id"] = fid
        with mock.patch("db.castle_grammar.curtain._curtain_roll", return_value=True):
            plan_fw = cp.solve_plan(fid, m_fw, {}, envelope=None)
        expected_outline = curtain_outline(plan_fw)
        fp_unw = ce.footprint(plan_unw)
        lay_unw = cg.build_castle_grounds_layout(fid, fid, 0.0, 0.0, plan=plan_unw, envelope=env)
        match_ok, match_msg = _curtains_match(fp_unw["reserved_curtain"], expected_outline)
        if not match_ok or lay_unw.get("reserved_curtain") != fp_unw["reserved_curtain"]:
            i_ok = False
            i_detail = (
                f"{fid} (T{tier}, arch={plan_unw.get('archetype')}): "
                f"{match_msg or 'layout reserved_curtain != footprint reserved_curtain'}"
            )
            break
    check(
        "(i) unwalled keep reserved_curtain equals curtain_outline of forced-walled plan",
        i_ok,
        i_detail,
    )

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED: " + f)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
