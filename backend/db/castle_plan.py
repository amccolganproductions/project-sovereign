"""
CastlePlan â€” one deterministic plan per Fortification, consumed by the
grounds layout, the interior generator, and (later) the exterior massing.

The plan is a plain JSON-cacheable dict:

  {version, fort_id, seed, tier, arch_tier, width, length, grounds_size,
   rooms:  [{key, name, z, rect, kind, windows, beds, owner_cids,
             reserved, privacy, fancy}],
   doors:  [{a, b, x, y, locked, lock_dc, kind}],   # x,y in the LOCAL frame
   stairs: [[a, b], ...],
   entrance: {room, x, y}}

P2 ships the tower-keep solver (architecture tiers 1â€“2, scaled up to house
any roster â€” a royal household gets a White-Tower-scale keep). Quadrangle
architecture (tiers 3â€“5) replaces the cap in later phases.

Floor skeleton above the hall: front chamber strip / central passage /
back chamber strip / corner stair â€” connectivity is correct by
construction (every room doors onto the passage; the passage meets the
stair; stairs chain the floors; the hall owns the front door).

Build-order guarantee: ensure_castle_plan(conn, â€¦) runs from
ensure_poi_grounds_layout and ensure_poi_structures â€” both fire before any
lot materialization â€” so emit_interior can run from the cached plan with
no database connection at all.
"""
import functools
import json
import math
import os
import random
import sys
import zlib


from db import world_paths
from db.castle_tier import BED_ASSET_CAPACITY, castle_tier
from db.room_catalog import (
    ASSET_DEPTH,
    BASE_INNER,
    CHAMBER_MIN_W,
    CHAMBER_PREF_W,
    AISLE,
    ROLL_RACK,
    rack_spot,
    racks_wanted,
    FOOTPRINT,
    SIDE_OPP,
    WALL_CLEAR,
    Fitter,
    Shape,
    _ROW_BED_NAMES,
    bed_positions,
    chamber_decor,
    cradle_positions,
    doors_on_wall,
    keepout_box,
    keepouts_from_avoid,
    side_inset,
    wall_order,
)
from db.castle_grammar import doors

# v10: every castle gains a Council Hall; the War Room is finished (width,
# furnishing, role) instead of being emitted empty; and the tower keep stops
# being the same building in every world (see _solve_tower's jitter block).
# Bumping this is the migration: it invalidates every cached plan JSON
# (load_cached_plan), and castle_grounds.upgrade_legacy_castles razes and
# re-emits every keep interior at boot. It also sits INSIDE the layout seed
# (`f"{fort_id}|plan|{PLAN_VERSION}"`), so a bump re-rolls every castle's RNG
# stream â€” which is wanted here, and is why old worlds get new shapes too.
# v11: the castle grammar (backend/db/castle_grammar) solves tiers 1-2; the
# bump keeps a v10 plan from the OLD tower solver and a plan from the new one
# from ever being confused in the cache (load_cached_plan cannot tell them
# apart otherwise). WORLD_REVISION and the castle-upgrade Doctor are bumped
# only when the whole epic lands, so existing keeps stand until then.
# The room-lighting epic's fittings (2026-09-25) needed NO bump: furniture is
# not in the cached plan — emit_interior furnishes from it when a keep
# materializes — and the plan gains only its `wealth`, stamped in place by
# ensure_castle_plan / stamp_cached_wealth. A bump would re-roll every castle.
# v12 (one castle, inside and out, 2026-11-21): the loft pass (db/castle_lofts)
# — lofts under the exterior's crown where a stair reaches, walks raised to it;
# every other block keeps its authored height (no trims). The layout seed reads PLAN_SEED_VERSION, which stays 11, so every
# castle keeps its v11 layout and only gains its lofts; the bump re-emits the
# materialized keeps (castle_grounds.upgrade_legacy_castles).
PLAN_VERSION = 12
PLAN_SEED_VERSION = 11
MAX_CHAMBER_FLOORS = 3
GROUNDS_SIZE_BY_TIER = {1: 90.0, 2: 110.0, 3: 120.0, 4: 140.0, 5: 150.0}

ASSETS_TIER3_DIR = world_paths.tier3_dir()

# Enough named chambers that a great house never repeats one: the sheets
# showed "The Swan Room" twice in most tier-3 castles with eight themes.
GUEST_THEMES = ("Stag", "Boar", "Falcon", "Rose", "Ivy", "Swan", "Oak", "Lily",
                "Heron", "Hart", "Lion", "Griffin", "Thistle", "Vine", "Elm", "Ash",
                "Hawthorn", "Raven", "Dove", "Star", "Moon", "Sun", "Crown", "Harp")


# ---- cache -------------------------------------------------------------------

def _plan_path(fort_id):
    return os.path.join(ASSETS_TIER3_DIR, f"{fort_id}_plan.json")


def load_cached_plan(fort_id):
    """Disk-cached plan, or None. Needs no conn â€” lot materialization and
    legacy upgrades read what the grounds/POI step already wrote.

    A plan cached before THE SLEEPERS FIT (no `sleepers_fit` stamp: an
    existing world's castle) is fitted here and written back, once, so that
    emit_interior (the Room blobs and their owners, the furniture) and every
    serve-time reader (serve_keep -> compute_windows -> furniture_positions)
    see the very same fitted plan. Only beds and owners can change; no room,
    door or window outline does (no PLAN_VERSION bump: the castle stands).

    Servant dorm splitting (DORM_MAX = 10), bunk beds and bed walkways do not
    bump PLAN_VERSION or SLEEPERS_FIT: existing castles keep their cached plans
    (do not re-plan a materialised keep); only newly planned castles change."""
    try:
        with open(_plan_path(fort_id), "r", encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        return None
    if plan.get("version") == PLAN_SEED_VERSION and PLAN_VERSION == PLAN_SEED_VERSION + 1:
        # LOFTED IN PLACE (v11 -> v12, 2026-11-21): the loft pass (db/castle_lofts)
        # runs on the CACHED v11 plan, as solve_plan runs it on a fresh one, and the
        # plan is written back once. A re-solve would roll today's household: a
        # castle whose roster grew since its plan was cached (ravenshold's Rookswood,
        # 52 rooms cached, 58 re-solved, a wing longer) would change shape, lose its
        # grounds' Keep lot and with it the storey views' shell and Roof view.
        from db import castle_lofts
        from db.castle_grammar import assemble
        castle_lofts.loft_pass(plan, grammar=assemble.handles(int(plan.get("tier") or 1)))
        plan["version"] = PLAN_VERSION
        _resave_plan(fort_id, plan, "lofted in place")
    if plan.get("version") != PLAN_VERSION:
        return None
    # GAOL LOCK (bugs-1129c): a plan cached before arch_hplan locked the gaol's
    # back door to the West Passage would materialise that door OPEN when its
    # keep is first entered mid-session (the boot doctor saw no rooms yet).
    # Heal the cached plan once, in place; no draw, idempotent.
    _gl = False
    for dd in plan.get("doors") or ():
        if ({dd.get("a"), dd.get("b")} == {"gaol", "passage_w_0"}
                and not dd.get("locked")):
            dd["locked"], dd["lock_dc"] = True, 15
            _gl = True
    if _gl:
        _resave_plan(fort_id, plan, "gaol lock")
    if plan.get("sleepers_fit") != SLEEPERS_FIT:
        import contextlib
        import io as _io
        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            fitted = ensure_sleepers_fit(plan)
        for ln in buf.getvalue().splitlines():
            if "sleepers fitted" in ln or "skipped" in ln:
                print(ln)
        if fitted:
            _resave_plan(fort_id, plan, "sleepers fit")
    return plan


def save_plan(plan):
    _resave_plan(plan["fort_id"], plan, "plan", raise_err=True)


def drop_cached_plan(fort_id):
    try:
        os.remove(_plan_path(fort_id))
    except OSError:
        pass


def _stamp_envelope_meta(plan, fort_id, envelope):
    if plan is None or envelope is None:
        return plan
    import copy
    plan["envelope"] = copy.deepcopy(envelope)
    if "curtain" not in plan:
        if plan.get("court"):
            plan["curtain"] = True
        elif "walled_at_birth" in envelope:
            plan["curtain"] = bool(envelope["walled_at_birth"])
        else:
            from db.castle_envelope import WEALTH_MID, wall_decision
            cw = float(envelope.get("county_wealth", WEALTH_MID))
            t = int(plan.get("tier") or 1)
            plan["curtain"] = wall_decision(str(fort_id), t, cw, plan.get("archetype"))
    return plan


def _stamp_blob_walled_at_birth(conn, fort_id, plan):
    try:
        from db.castle_grammar.curtain import RING_ARCHES
        res = conn.execute(
            "MATCH (f:LocationNode {id: $f}) RETURN f.blob",
            {"f": str(fort_id)},
        )
        if not res.has_next():
            return
        raw = res.get_next()[0]
        blob = json.loads(raw) if isinstance(raw, str) and raw else (dict(raw) if isinstance(raw, dict) else {})
        blob["walled_at_birth"] = bool(plan.get("curtain") or (plan.get("archetype") in RING_ARCHES))
        conn.execute(
            "MATCH (f:LocationNode {id: $f}) SET f.blob = $b",
            {"f": str(fort_id), "b": json.dumps(blob)},
        )
    except Exception as exc:
        print(f"[castle_plan] walled_at_birth write skipped for {fort_id}: {exc}")


def ensure_castle_plan(conn, fort_id):
    from db import castle_envelope as _castle_envelope

    env = _castle_envelope.read(conn, fort_id)
    plan = load_cached_plan(fort_id)
    if plan is not None and env is not None and plan.get("envelope") != env:
        plan = None
    if plan is not None:
        if plan.get("wealth") not in WEALTHS:
            # A plan cached before the room-lighting epic: it gains the
            # castle's wealth (all it lacks) and keeps every other number.
            _resave_with_wealth(conn, fort_id, plan)
        return plan
    plan = build_castle_plan(conn, fort_id, envelope=env, site_src=site_source(conn, fort_id))
    # The furnisher's one fact from the world (it runs from the cached plan
    # with no conn): the wealth castle_style reads, which picks the lights.
    _stamp_wealth(conn, fort_id, plan)
    plan = _dry_run(fort_id, plan, env)
    commit_plan(conn, fort_id, plan, env)
    return plan


def _dry_run(fort_id, plan, env):
    # Dry-run the emit into throwaway lists BEFORE caching: a plan that
    # validates but cannot emit (an `outer` that is not a compass letter
    # KeyErrors in bed_positions) used to be written to disk first and then
    # re-raise on every later attempt — a permanently bricked castle.
    try:
        emit_interior(plan, [], [], "dryrun", 0.0, 0.0, 0.0, 0.0, fort_id)
    except Exception as exc:
        print(f"[castle_plan] {fort_id}: emit dry-run failed ({exc!r}) — minimal fallback")
        wealth = plan.get("wealth")
        plan = _solve_tower(fort_id, synthetic_manifest(plan["tier"]), {})
        from db import castle_lofts
        castle_lofts.loft_pass(plan)
        plan["wealth"] = wealth
        if env is not None:
            _stamp_envelope_meta(plan, fort_id, env)
    return plan


def commit_plan(conn, fort_id, plan, env):
    """A first solve's writes: the plan cached, the county map's footprint, the blob's walled_at_birth."""
    save_plan(plan)
    _write_footprint(conn, fort_id, plan)
    if env is not None:
        _stamp_blob_walled_at_birth(conn, fort_id, plan)


def plan_inputs(conn, fort_id):
    """(PLAN_ESTATES E5c) ensure_castle_plan's DATABASE half, for a solve run where no conn may be read (the estate's
    planning thread): {"plan", "env"} for a cached plan (its wealth stamped as ensure does), else every fact the first
    solve reads - solve_inputs then needs no conn, and commit_plan writes its result."""
    from db import castle_envelope as _castle_envelope
    env = _castle_envelope.read(conn, fort_id)
    plan = load_cached_plan(fort_id)
    if plan is not None and env is not None and plan.get("envelope") != env:
        plan = None
    if plan is not None:
        if plan.get("wealth") not in WEALTHS:
            _resave_with_wealth(conn, fort_id, plan)
        return {"plan": plan, "env": env}
    src = site_source(conn, fort_id)
    if src and callable(src.get("packet")):
        pk = src["packet"]()               # (read now: the lazy packet reads the conn)
        src["packet"] = functools.partial(_const, pk)      # (E5d: picklable - the inputs go to the planner worker)
    manifest, names, faith_id = _plan_reads(conn, fort_id)
    try:                                   # (_stamp_wealth's reading: castle_style reads only the plan's tier of it)
        from db.castle_style import castle_style
        wealth = castle_style(conn, fort_id, {"tier": manifest["tier"]}).get("wealth")
    except Exception as exc:
        print(f"[castle_plan] {fort_id}: no wealth from castle_style ({exc!r}) — middling")
        wealth = None
    return {"env": env, "site_src": src, "manifest": manifest, "names": names, "faith_id": faith_id, "wealth": wealth}


def _const(v):
    return v


def solve_inputs(fort_id, inp):
    """(PLAN_ESTATES E5c) The first solve from plan_inputs' facts. Pure: no conn, nothing written."""
    plan = _plan_from(fort_id, inp["manifest"], inp["names"], inp["faith_id"], inp["env"], inp["site_src"])
    plan["wealth"] = inp["wealth"] if inp["wealth"] in WEALTHS else "middling"
    return _dry_run(fort_id, plan, inp["env"])


def _write_footprint(conn, fort_id, plan):
    """The county map shows the castle's true silhouette: the union of the
    massing blocks (a quadrangle ring with its courtyard as an interior
    hole) or the keep rectangle â€” in the same origin-centered local frame
    as the world-gen footprints."""
    try:
        from shapely.geometry import box
        from shapely.ops import unary_union

        if plan.get("massing"):
            shapes = [box(b["x1"], b["y1"], b["x2"], b["y2"]) for b in plan["massing"]]
        else:
            shapes = [box(-plan["width"] / 2, -plan["length"] / 2,
                          plan["width"] / 2, plan["length"] / 2)]
        merged = unary_union(shapes)
        inner = merged.buffer(-1.0)

        def rings(geom):
            out = []
            if geom.is_empty:
                return out
            polys = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
            for p in polys:
                out.append([list(c) for c in p.exterior.coords])
                for i in p.interiors:
                    out.append([list(c) for c in i.coords])
            return out

        conn.execute(
            "MATCH (f:LocationNode {id: $id}) SET f.footprint = $fp",
            {"id": fort_id,
             "fp": json.dumps({"outer": rings(merged), "inner": rings(inner)})})
    except Exception as exc:
        print(f"[castle_plan] footprint write skipped for {fort_id}: {exc}")


def site_source(conn, fort_id):
    """(P4c C3) {setting, joint} from the fort's blob: the forge setting (C1) and a seat castle's
    town_joint (P4a); None for an old world's fort (no setting: today's flat castle)."""
    try:
        res = conn.execute("MATCH (f:LocationNode {id: $f}) RETURN f.blob", {"f": str(fort_id)})
        raw = res.get_next()[0] if res.has_next() else None
        blob = json.loads(raw) if isinstance(raw, str) and raw else (raw if isinstance(raw, dict) else {})
    except Exception:
        return None
    st = blob.get("setting") if isinstance(blob, dict) else None
    # FIT-2: no fitted town_joint yet on a fit-rule seat -> the pre-joint the forge stamped (town_fit_pre)
    out = ({"setting": st, "joint": blob.get("town_joint") or blob.get("town_fit_pre"),
            "seat_town_id": blob.get("seat_town_id")}
           if isinstance(st, dict) else None)
    pre = blob.get("town_fit_pre") if isinstance(blob, dict) else None
    if out and isinstance(pre, dict) and pre.get("v") == 2 and pre.get("seat_town_id") and (pre.get("spot") or {}).get("k"):
        # (PLAN_CT D5, CT-2; R1) a rule-2 seat: its ground packet, built LAZILY (only a solve reads it: never the
        # household's pick, never a background pass) from the seat town's blob - the one query - and kept beside the plan
        import functools
        out["packet"] = functools.lru_cache(maxsize=1)(lambda: _site_packet(conn, fort_id, pre))
    return out


def _site_packet(conn, fort_id, pre):
    from db import castle_site
    pk = castle_site.load_packet(fort_id)
    if pk is not None and [round(float(v), 1) for v in pk["k"]] == [round(float(v), 1) for v in pre["spot"]["k"]]:
        return pk
    res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.type, s.blob, s.name", {"id": str(pre["seat_town_id"])})
    if not res.has_next():
        return None
    t_, b_, n_ = res.get_next()
    b_ = json.loads(b_) if isinstance(b_, str) and b_ else (b_ if isinstance(b_, dict) else {})
    pk = ground_packet({"id": str(pre["seat_town_id"]), "type": t_, "blob": b_, "name": n_ or ""}, pre["spot"])
    castle_site.save_packet(fort_id, pk)
    return pk


def ground_packet(town, spot):
    """(CT-2) The ground packet of a rule-2 seat's castle: town_plan.castle_ground on the seat town as plan_v2 reads it
    (the same roster, setting and seat flag: the same natural ground). town: {id, type, blob, name}. Pure."""
    from db import town_layout, town_plan
    b = town["blob"]
    kind = town_layout.kind_for(town["type"], b, town.get("name", ""))
    roster = town_layout.plan_roster(town_layout.charter_roster(town["id"], kind, town_layout.flags_of(b)))
    return town_plan.castle_ground(town["id"], kind, town_layout.plan_setting(b), roster, spot, bool(b.get("seat")))


def build_castle_plan(conn, fort_id, envelope=None, site_src=None):
    return _plan_from(fort_id, *_plan_reads(conn, fort_id), envelope, site_src)


def _plan_reads(conn, fort_id):
    from db.household_generator import household_manifest

    manifest = household_manifest(conn, fort_id)
    names = _owner_names(conn, manifest)
    faith_id = None
    try:
        from db import religion as _religion
        faith_id = _religion.fort_faith(conn, fort_id)
    except Exception:
        faith_id = None
    return manifest, names, faith_id


def _plan_from(fort_id, manifest, names, faith_id, envelope, site_src):
    # ANY failure — a validation issue OR an exception — falls back to the
    # minimal synthetic-roster keep. An exception used to escape to
    # generate_on_demand, which caught it and built a generic HOUSE interior
    # for the duke's castle: no roles, no owners, no courtyard, one log line.
    try:
        plan = solve_plan(fort_id, manifest, names, faith_id=faith_id, envelope=envelope,
                          site_src=site_src)
        issues = validate_plan(plan)
    except Exception as exc:
        issues = [f"exception {type(exc).__name__}: {exc}"]
        plan = None
    if issues:
        print(f"[castle_plan] {fort_id}: {str(issues[:4])[:400]} — minimal fallback")
        plan = _solve_tower(fort_id, synthetic_manifest(manifest["tier"]), {}, faith_id=faith_id)
        from db import castle_lofts
        castle_lofts.loft_pass(plan)
        if envelope is not None:
            _stamp_envelope_meta(plan, fort_id, envelope)
    return plan


def _plan_faith(plan):
    """Top-level plan faith, falling back to style['faith'] for cached pre-fix plans."""
    if not isinstance(plan, dict):
        return None
    return plan.get("faith") or (plan.get("style") or {}).get("faith")


def solve_plan(fort_id, manifest, names, faith_id=None, envelope=None, site_src=None):
    """Architecture by tier. The castle grammar (db/castle_grammar) owns every
    tier it has archetypes registered for — rolled kinds, rolled storeys,
    audited and retried; the legacy solvers keep the rest until their
    archetypes land (the quadrangle at tiers 3+ until D and F exist)."""
    from db.castle_grammar import assemble
    tier = int(manifest["tier"])
    if site_src and envelope is not None and "ground" not in site_src and assemble.handles(tier):
        # (CT-3) the ground the pick reads is settled once, before any crown is given up below or re-solved without
        # (_crown_keeps_lots): every plan of the castle draws its archetype from the same ground
        site_src = {**site_src, "ground": assemble._ground_or_none(fort_id, tier, envelope, site_src)}
    jt0 = (site_src or {}).get("joint") or {}
    if jt0.get("fit") and "crown" in jt0 and not jt0.get("crown_rule") and ((site_src or {}).get("setting") or {}).get("crown_rule"):
        # (review B1) a fitted castle rebuilt whose first build stood without its crown (yielded it, or its curtain
        # could not follow it: castle_fit.ensure kept that) is rebuilt without it, as it first stood
        site_src = {**site_src, "setting": {k: v for k, v in site_src["setting"].items() if k != "crown_rule"}}
    if assemble.handles(tier):
        if envelope is None:
            plan = assemble.solve(fort_id, manifest, names, faith_id=faith_id)
        else:
            plan = assemble.solve(
                fort_id, manifest, names, faith_id=faith_id, envelope=envelope,
                site_src=site_src,
            )
    elif tier >= 3:
        plan = _solve_quadrangle(fort_id, manifest, names, faith_id=faith_id)
    else:
        plan = _solve_tower(fort_id, manifest, names, faith_id=faith_id)
    from db import castle_lofts
    castle_lofts.loft_pass(plan, grammar=assemble.handles(tier))
    fit_sleepers(plan)
    if envelope is not None:
        _stamp_envelope_meta(plan, fort_id, envelope)
    if (plan.get("style") or {}).get("moat_blind") and isinstance((plan.get("site") or {}).get("setting"), dict):
        # (terrain-reds) a moat kept from the ground-blind house (assemble.solve) never costs a BUILDING the house stands
        # without it. A planted plot is not a building: the moat defines the castle, so a Kitchen Garden gives way to it
        # (orchestrator 11-17: 4c07f1_w's wet moat kept over its second Kitchen Garden)
        import collections
        dry = {**plan, "style": {**plan["style"], "moat": False}}
        if collections.Counter(_ALL_LOTS) - (got := _lot_names(fort_id, plan, envelope)):
            lost = _lot_names(fort_id, dry, envelope) - got
            if any(nm not in _PLOTS for nm in lost):
                plan["style"]["moat"] = False
    st = (site_src or {}).get("setting") or {}
    if (st.get("crown_rule") and "crown_reach" not in st and (((plan.get("site") or {}).get("reading") or {}).get("crown"))
            and not (jt0.get("fit") and "crown" in jt0)):      # (a rebuild keeps the crown its first build chose)
        plan = _crown_keeps_lots(fort_id, manifest, names, faith_id, envelope, site_src, plan)
    return plan


CROWN_REACH_STEPS = (0.5, 0.4, 0.3, 0.2)    # (FIT-1a fix) the nearer reaches a crown is sought within, in turn
# (review B4) every movable lot castle_grounds' template lays (build_castle_grounds_layout): a crowned plan that
# stands them all has lost none, and is kept without solving the castle again crown-off (a name added there only
# costs that short cut)
_ALL_LOTS = {"Stables": 1, "Kennels": 1, "Barracks": 1, "Smithy": 1, "Chapel": 1, "Storehouse": 1,
             "Courtyard Well": 1, "Kitchen Garden": 2}
_PLOTS = ("Kitchen Garden",)    # planted plots, not buildings: a moat outranks them (orchestrator 11-17)


def _lot_names(fort_id, plan, envelope):
    """The outbuildings the castle's grounds stand (name -> count), as castle_grounds lays them on the site's own
    natural ground (a joined castle's town ground is not known here: its own site's stands in for it)."""
    import collections
    import contextlib
    import io
    from db import castle_grounds, castle_site
    st = plan.get("site") or {}
    with contextlib.redirect_stdout(io.StringIO()):
        nat = (castle_site.natural_ground(fort_id, st["setting"], plan, int(round(float(plan["grounds_size"]))))
               if isinstance(st.get("setting"), dict) else None)
        lay = castle_grounds.build_castle_grounds_layout(fort_id, fort_id, 0.0, 0.0, plan=plan, envelope=dict(envelope),
                                                         ground=nat[0] if nat else None, town=False)
    return collections.Counter(b["name"] for b in lay["buildings"])


def _crown_keeps_lots(fort_id, manifest, names, faith_id, envelope, site_src, plan):
    """(FIT-1a fix) A crowned castle keeps every outbuilding it stands without its crown (its lots go lower where
    they must: castle_site's lot_ground). Where the grounds' window, moved onto the crown, cannot hold them all, the
    crown is sought within a nearer reach (CROWN_REACH_STEPS, the setting's crown_reach), the highest that holds
    them; failing all, the castle keeps its centre (crown_rule off), as a curtain that cannot follow its crown does."""
    import collections
    st = site_src["setting"]
    src = lambda s: {**site_src, "setting": s}
    got = _lot_names(fort_id, plan, envelope)
    if not collections.Counter(_ALL_LOTS) - got:
        return plan                     # (review B4: it stands every lot there is: nothing to keep)
    off = solve_plan(fort_id, manifest, names, faith_id, dict(envelope),
                     src({k: v for k, v in st.items() if k != "crown_rule"}))
    want = _lot_names(fort_id, off, envelope)
    if not want - got:
        return plan
    # (review B4) a nearer reach finds the same crown until it falls inside the crown's own distance: only those
    kc, S2 = plan["site"]["reading"]["crown"], float(plan["site"]["grounds_size"]) / 2.0
    ratio = math.hypot(kc[0] - S2, kc[1] - S2) / S2
    if (plan["site"].get("window") or {}).get("ratio") is not None:
        ratio = float(plan["site"]["window"]["ratio"])      # (site-window: the seat's reach in its window, centred on it)
    for reach in [r for r in CROWN_REACH_STEPS if r < ratio]:
        p = solve_plan(fort_id, manifest, names, faith_id, dict(envelope), src({**st, "crown_reach": reach}))
        site = p.get("site")
        if not isinstance(site, dict) or not site["setting"].get("crown_rule"):
            continue        # (review B3: a flat legacy plan, or the crown-off plan the curtain fell back to: never taken here)
        if not want - _lot_names(fort_id, p, envelope):
            if not site["reading"].get("crown"):
                site["crown_yielded"] = 1  # (no crown in the reach that keeps them: told apart from a curtain's fall-back)
            return p
        if not site["reading"].get("crown"):
            break           # (no crown within this reach: none within a nearer one)
    print(f"[castle_plan] {fort_id}: no crown in reach keeps the castle's outbuildings; the castle keeps its centre")
    if isinstance(off.get("site"), dict):
        off["site"]["crown_yielded"] = 1        # (told apart from a curtain that could not follow its crown)
    return off


# ---- THE SLEEPERS FIT (2026-10-18) ---------------------------------------------
# A room's beds are now their whole footprints (room_catalog THE FOOTPRINT LAW),
# and a dormitory of nineteen cots in a 6 x 5 m room — which the old centre-
# point furnisher laid in a heap of overlapping cots the client then shoved
# about — cannot hold them. A bed that will not fit is never stood in a door or
# on another bed. So the PLAN is fitted to its furniture before anything is
# emitted: each bedroom keeps the beds its floor can hold (and as many of its
# owners as those beds sleep, the first owners first, so a chamber's own
# master keeps it), and every sleeper it cannot bed goes, in order, to a room
# of its own kind with a free bed or the floor for one more, then to the
# servants' hall or the great hall on a straw pallet — where a medieval
# household's overflow slept anyway. Geometry only, no rng draw; the rooms'
# outlines never change, so the archetype's audit and its diversity stand.
_SLEEP_SPILL = {
    # (never a guest chamber or a lodging: every castle keeps its guest rooms
    # free - user, 11-05 - and a servant is not lodged in a noble's room)
    "servant_dorm": ("servant_dorm", "servants_hall", "great_hall"),
    "barracks": ("barracks", "guard_room", "great_hall"),
    "guard_room": ("guard_room", "barracks", "great_hall"),
}
_SLEEP_SPILL_DEFAULT = ("servants_hall", "great_hall")   # after the room's own kind

# THE PRIVATE CHAMBERS (review 2026-10-18). A room the household manifest gives
# a NAMED person -- the solar (the lord's), a wife's or a concubine's chamber,
# the children's, a kinsman's (all family_chamber), an officer's chamber, a
# courtier's lodging -- is that person's. Its overflow never goes into ANOTHER
# such room: the solar had a free place in the Lord's Bed (it takes two; the
# lord sleeps alone, household_manifest) and a spilled child or nursemaid was
# being put in it with him. A private chamber's overflow goes only to a spare
# chamber nobody owns (a guest chamber or an empty lodging) that has a free
# bed standing, else to the servants' hall or the great hall on a straw
# pallet. And its first owner -- its master: the lord, the lady, the officer
# (household_manifest lists him first, his dependants after) -- is never
# moved out: his bed is laid before the room's other beds (_lay_chamber) and
# is never taken off the room's roll. (A guest chamber that has been given
# someone is private from then on.)
PRIVATE_KINDS = frozenset({"family_chamber", "officer_chamber", "lodging"})
_PRIVATE_SPILL = ("guest_chamber", "lodging")       # unowned, a free bed only
# fit_sleepers stamps a plan it has fitted with this: a plan cached before THE
# SLEEPERS FIT has no stamp, and is fitted (and re-saved) the first time it is
# loaded (load_cached_plan), so every reader sees the one fitted plan.
SLEEPERS_FIT = 1


def _is_private(r):
    return (r["key"] == "solar" or r["kind"] in PRIVATE_KINDS
            or (r["kind"] == "guest_chamber" and bool(r.get("owner_cids"))))


def _owner_bed(r):
    """The bed asset of a private chamber's master (the first bed that is not
    a trundle: household_manifest lists the master's bed first), or None."""
    if not r.get("owner_cids") or not _is_private(r):
        return None
    for a, n in r.get("beds") or ():
        if a != "Trundle Bed" and int(n) > 0:
            return a
    return None


# The rooms whose beds are laid in ROWS along the walls (room_catalog THE
# BEDS STAND AGAINST THE WALLS): the dorms, the garrison's rooms and the
# halls and workrooms the overflow sleeps in on pallets.
_ROW_BED_KINDS = frozenset({"barracks", "guard_room", "great_hall", "servants_hall",
                            "kitchen", "bakehouse", "brewhouse", "stables", "kennels",
                            "porter_lodge", "undercroft", "laundry", "dairy"})


def _bed_kind_of(r):
    if r["kind"] == "servant_dorm":
        return "servant_dorm"
    if r["kind"] in _ROW_BED_KINDS:
        return "common"
    return "lord_chamber" if r["key"] == "solar" else "canopy_chamber"


def _map_table_spot(fit, rect):
    """Where the solar's Map Table stands in `fit`: the middle of the room
    unless a doorway or a piece reaches the middle, and then only as far aside
    as that requires; a floor with no room for it there takes it against a
    wall (the one opposite the beds first). (x, y, facing) or None."""
    cx, cy = (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0
    _mt = [("Map Table", cx, cy, (0.0, -1.0))]
    mox, moy, ok = fit.shift(
        _mt, axis="x" if (rect[2] - rect[0]) >= (rect[3] - rect[1]) else "y")
    if ok:
        return cx + mox, cy + moy, (0.0, -1.0)
    mx, my, mf, ok = fit.wall_spot(
        "Map Table", wall_order(SIDE_OPP.get(fit.bed_wall or "N", "S")), 0.5)
    if ok:
        return mx, my, mf
    return None


# THE GUARD'S TABLE KEEPS ITS FLOOR (castle-beds round 3, 11-05). A guard
# room is the watch's day room as well as its bunk room: the table and chair
# the guards sit at are what make it a guard room. Round 2 lined the walls
# with bunks first and laid the table in whatever floor was left, so the
# smaller guard rooms lost it ("nowhere clear for the guard's table") and the
# hall-tower's, with bunks on three walls, kept it in an aisle too narrow to
# pass. So a guard room's bunks are laid only as far as the table and chair
# still stand with a clear AISLE round them (_guard_aisle_halos):
#   1. ONE ROW along one long wall (room_catalog "common_row") when it holds
#      as many bunks as rows on facing walls would: it leaves the whole
#      middle of the room to the table, as the old single-row guard rooms did;
#   2. else rows on facing walls (the dorms' layout), if the table still
#      stands;
#   3. else one bunk fewer, and so on: the bunks a guard room gives up are
#      named (fit.skipped), and THE SLEEPERS FIT moves their guards on to the
#      barracks or the hall (_SLEEP_SPILL), as it does any room's overflow.
# The table is never the piece given up for a bunk. A room too small for the
# table even with no bunks is laid as before (rows, the table dropped).
GUARD_AISLE = AISLE


def _guard_aisle_halos(fit):
    """Each bed standing in `fit`, grown by GUARD_AISLE on every side: laid in
    the ledger while the guard's table and chair are placed, so neither stands
    within an aisle's width of a bunk. (Measuring only; never emitted.)"""
    return [Shape("aisle", s.cx, s.cy, s.ux, s.uy, s.hw + GUARD_AISLE, s.hd + GUARD_AISLE)
            for s in fit.placed if s.name in _ROW_BED_NAMES and s.r is None]


def _guard_table_lattice(fit, rect, step=0.25):
    """Where the guard's table and chair stand in `fit` when no slide of the
    formula's spot takes them: the lattice spot nearest the room's middle,
    the chair at any of the table's four sides. ((Table...), (Chair...)) or
    None."""
    x1, y1, x2, y2 = rect
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    nx, ny = int((x2 - x1) / (2 * step)), int((y2 - y1) / (2 * step))
    spots = sorted(((i * step, j * step) for i in range(-nx, nx + 1) for j in range(-ny, ny + 1)),
                   key=lambda o: (math.hypot(*o), o))
    for ox, oy in spots:
        tx, ty = cx + ox, cy + oy
        if not fit.fits("Table", tx, ty):
            continue
        for sx, sy in ((0.9, 0.5), (-0.9, 0.5), (0.9, -0.5), (-0.9, -0.5)):
            group = (("Table", tx, ty, None), ("Chair", tx + sx, ty + sy, None))
            if fit.group_fits(group):
                return group
    return None


def _guard_table_stands(r, rect, fit, avoid):
    """True when room r's own furnishing (_furnish_fixed's guard room: the
    weapon rack, the table and chair with their aisle, the brazier) lays the
    table AND the chair on the floor `fit` leaves. Tried on a scratch ledger."""
    t = Fitter(fit.rect, fit.keepouts, list(fit.placed))
    got = []
    _furnish_fixed("guard_room", r, rect, r.get("z", 0), None, 0.0, 0.0, _MidDraws(),
                   lambda name, *a, **k: got.append(name), avoid=avoid, quiet=True, fit=t)
    return "Table" in got and "Chair" in got


def _lay_guard_room(r, rect, fit, avoid, beds, outer):
    """A guard room's bunks into `fit` (THE GUARD'S TABLE KEEPS ITS FLOOR,
    above). Returns the beds laid [(asset, x, y, facing)]. Geometry only."""
    flat = []
    for a, n in beds:
        flat.extend([a] * int(n))

    def as_beds(items):
        out = []
        for a in items:
            if out and out[-1][0] == a:
                out[-1][1] += 1
            else:
                out.append([a, 1])
        return out

    for k in range(len(flat), -1, -1):
        # (with no bunks the two layouts are the same floor: tried once)
        for mode in (("common_row", "common") if k else ("common",)):
            trial = Fitter(fit.rect, fit.keepouts, list(fit.placed))
            laid = (bed_positions(mode, rect, as_beds(flat[:k]), outer=outer, avoid=avoid,
                                  fit=trial) if k else [])
            if len(laid) < k or not _guard_table_stands(r, rect, trial, avoid):
                continue
            for p in laid:
                fit.add(*p)
            fit.bed_wall = trial.bed_wall
            fit.skipped.extend(flat[k:])
            return laid
    # not even the empty floor takes the table: the room as round 2 laid it
    return bed_positions("common", rect, beds, outer=outer, avoid=avoid, fit=fit)


def _lay_chamber(r, rect, fit, avoid):
    """A room's beds, its cradles and (the solar) its Map Table, into `fit`.
    Returns (beds [(asset, x, y, facing)], cradles [(x, y, facing)], the map
    table (x, y, facing) or None). Geometry only: not one rng draw.

    THE FLOOR'S CLAIMS, in order (review 2026-10-18): the master's bed (a
    private chamber's first owner keeps his room), the solar's Map Table (the
    trip planner opens from it, so the solar must never lose it), the room's
    cradles, then its other beds. The room is first laid as it always was --
    its beds, then the cradles and the table on the floor the beds leave --
    and when that stands the master's bed, every cradle and the table it is
    kept EXACTLY (the claims are recorded ahead of the beds, which stand where
    they stood). Otherwise the master's bed is laid alone, then the table and
    the cradles, then the rest of the beds around them: the beds that no
    longer fit are what fit_sleepers (through _beds_that_fit, which lays the
    room by this very function) takes off the room and beds elsewhere."""
    beds = [list(b) for b in (r.get("beds") or ())]
    kind_b = _bed_kind_of(r)
    outer = r.get("outer", "N")
    if r["kind"] == "guard_room" and beds:
        return _lay_guard_room(r, rect, fit, avoid, beds, outer), [], None
    n_cr = int(r.get("cradles", 0) or 0)
    wants_map = r["key"] == "solar"
    own = _owner_bed(r)
    if not wants_map and not n_cr and own is None:
        laid = bed_positions(kind_b, rect, beds, outer=outer, avoid=avoid, fit=fit) if beds else []
        return laid, [], None
    # 1. as it was always laid, on a scratch ledger
    trial = Fitter(fit.rect, fit.keepouts, list(fit.placed))
    laid = bed_positions(kind_b, rect, beds, outer=outer, avoid=avoid, fit=trial) if beds else []
    crs = cradle_positions(rect, n_cr, outer=outer, avoid=avoid, fit=trial)
    mt = _map_table_spot(trial, rect) if wants_map else None
    if mt is not None:
        trial.add("Map Table", *mt)
    if ((own is None or any(a == own for a, *_ in laid)) and len(crs) == n_cr
            and (mt is not None or not wants_map)):
        # Every claim stands as the room has always been laid: record them
        # first, then the beds where the trial stood them (the very spots
        # bed_positions picks with the claims already down: each was the first
        # clear spot of its ladder, and the claims are clear of it).
        if mt is not None:
            fit.add("Map Table", *mt)
        for crx, cry, cf in crs:
            fit.add("Cradle", crx, cry, cf)
        for p in laid:
            fit.add(*p)
        fit.bed_wall = trial.bed_wall
        fit.skipped.extend(trial.skipped)
        fit.trimmed.extend(trial.trimmed)
        return laid, crs, mt
    # 2. the master's bed alone, then the table and the cradles, then the rest
    first, rest = [], beds
    if own is not None:
        first = bed_positions(kind_b, rect, [[own, 1]], outer=outer, avoid=avoid, fit=fit)
        rest = []
        took = False
        for a, n in beds:
            n = int(n)
            if a == own and not took:
                took, n = True, n - 1
            if n > 0:
                rest.append([a, n])
    mt = _map_table_spot(fit, rect) if wants_map else None
    if mt is not None:
        fit.add("Map Table", *mt)
    elif wants_map:
        fit.skipped.append("Map Table")
    crs = cradle_positions(rect, n_cr, outer=outer, avoid=avoid, fit=fit)
    bw = fit.bed_wall
    others = bed_positions(kind_b, rect, rest, outer=outer, avoid=avoid, fit=fit) if rest else []
    if first:
        # the master's bed is the room's bed wall (the decor and lights read it)
        fit.bed_wall = bw
    return first + others, crs, mt


def _room_door_pts(r, rect, door_pts_by_room):
    """Room r's doorways (x, y, clear_r) in its furnishers' frame."""
    from db.castle_grammar import geometry as _geo
    pts = list(door_pts_by_room.get(r["key"], ()))
    if _geo.has_shape(r):
        pts = _local_door_points(r, rect, pts)
    return pts


def _beds_that_fit(plan, r, beds, classes, keepouts, door_pts):
    """How many of each bed asset room r's floor actually holds, laid as
    _furnish_rooms lays them (a workroom's own furniture first, then
    _lay_chamber: the master's bed, the solar's Map Table and the cradles
    claim their floor before the other beds)."""
    from collections import Counter as _C
    rect = _furnish_rect(r, r["rect"], classes)
    fit = Fitter(rect, _local_keepouts(r, r["rect"], keepouts.get(r["key"], ())))
    avoid = _room_door_pts(r, rect, door_pts)
    if r["kind"] in FIXED_FIRST_KINDS:
        _furnish_fixed(r["kind"], r, rect, r["z"], None, plan["width"], plan["length"],
                       _MidDraws(), lambda *a, **k: None, faith_id=_plan_faith(plan),
                       avoid=avoid, quiet=True, fit=fit)
    out, _crs, _mt = _lay_chamber(dict(r, beds=beds), rect, fit, avoid)
    return _C(a for a, *_ in out)


def ensure_sleepers_fit(plan):
    """Fit a plan THE SLEEPERS FIT has not seen (no SLEEPERS_FIT stamp: one
    cached before it). True when it was fitted now. Idempotent: a stamped
    plan is returned untouched."""
    if plan is None or plan.get("sleepers_fit") == SLEEPERS_FIT:
        return False
    try:
        fit_sleepers(plan)
    except Exception as exc:
        print(f"[castle_plan] {plan.get('fort_id')}: sleeper fit skipped ({exc!r})")
        return False
    return True


def fit_sleepers(plan, log=None):
    """THE SLEEPERS FIT (above). Mutates plan rooms' `beds` and `owner_cids`;
    returns [(room key, beds lost, sleepers moved, sleepers left unbedded)]."""
    from collections import Counter as _C
    from db.castle_grammar.budget import DORM_MAX, dorm_beds
    try:
        from db.keep_dims import _Classes
        classes = _Classes(plan)
    except Exception:
        classes = None
    keep = _door_keepouts_by_room(plan)
    door_pts = _door_points_by_room(plan)
    report = []
    queue = []

    def cap_of(beds):
        return sum(BED_ASSET_CAPACITY.get(a, 1) * n for a, n in beds)

    for r in plan["rooms"]:
        if not r.get("beds"):
            continue
        new_beds = [list(b) for b in r["beds"]]
        lost = 0
        lost_by = _C()
        if r.get("kind") == "servant_dorm":
            n_own = len(r.get("owner_cids") or ())
            orig_cap = cap_of(new_beds)
            target_s = min(n_own if n_own > 0 else orig_cap, DORM_MAX)
            norm_beds = dorm_beds(target_s) if target_s > 0 else []
            if new_beds != norm_beds:
                r["beds"] = [list(b) for b in norm_beds]
                new_beds = [list(b) for b in norm_beds]
            if n_own > cap_of(norm_beds):
                cut_cap = (n_own - cap_of(norm_beds) + 1) // 2
                lost += cut_cap
                lost_by["Bunk Bed"] += cut_cap
        # (a fewer-bed room is laid out afresh — evenly where it was packed —
        # so the count is fitted again until it stands as it will be laid)
        try:
            for _round in range(6):
                got = _beds_that_fit(plan, r, new_beds, classes, keep, door_pts)
                left = dict(got)
                kept = []
                cut = 0
                for a, n in new_beds:
                    k = min(n, left.get(a, 0))
                    left[a] = left.get(a, 0) - k
                    cut += n - k
                    lost_by[a] += n - k
                    if k > 0:
                        kept.append([a, k])
                new_beds = kept
                lost += cut
                if not cut:
                    break
        except Exception as exc:
            print(f"[castle_plan] {r['key']}: sleeper fit skipped ({exc!r})")
            continue
        own = _owner_bed(r)
        if own is not None and not any(a == own for a, _n in new_beds):
            # A private chamber's master keeps his room even where his bed has
            # no clear floor at all: it stays on the room's roll (named by the
            # furnisher, never laid across a door) and he with it.
            new_beds.insert(0, [own, 1])
        if (not lost or new_beds == [list(b) for b in r["beds"]]) and len(r.get("owner_cids") or ()) <= cap_of(new_beds):
            continue
        r["beds"] = new_beds
        cap = cap_of(new_beds)
        owners = list(r["owner_cids"])
        spill = owners[cap:]
        r["owner_cids"] = owners[:cap]
        report.append([r["key"], lost, 0, 0])
        if spill:
            queue.append((r, spill, report[-1],
                          max(sorted(lost_by), key=lambda a_: lost_by[a_]) if lost_by else "Bunk Bed"))
    by_kind = {}
    for r in plan["rooms"]:
        by_kind.setdefault(r["kind"], []).append(r)
    for src, owners, rec, asset in queue:
        if _is_private(src):
            # (THE PRIVATE CHAMBERS, above: a spare chamber's free bed, then
            # the halls' floor -- never another named person's room)
            spill_kinds = _PRIVATE_SPILL + _SLEEP_SPILL_DEFAULT
        else:
            spill_kinds = _SLEEP_SPILL.get(src["kind"], (src["kind"],) + _SLEEP_SPILL_DEFAULT)
        for kind in spill_kinds:
            for t in by_kind.get(kind, ()):
                if not owners:
                    break
                if t is src and kind == src["kind"] and t["kind"] != "great_hall":
                    continue
                if t["kind"] == "servant_dorm" and len(t["owner_cids"]) >= DORM_MAX:
                    continue
                spare_room = (kind in _PRIVATE_SPILL and kind != src["kind"])
                if spare_room:
                    if t.get("owner_cids"):
                        continue            # somebody's own room
                elif _is_private(t):
                    continue
                # a free bed already standing
                spare = cap_of(t["beds"]) - len(t["owner_cids"])
                if t["kind"] == "servant_dorm":
                    spare = min(spare, DORM_MAX - len(t["owner_cids"]))
                if spare > 0:
                    take, owners = owners[:spare], owners[spare:]
                    t["owner_cids"].extend(take)
                    rec[2] += len(take)
                    if spare_room:
                        t["reserved"] = False   # a guest room no longer
                if not owners:
                    break
                if spare_room:
                    continue                # its own beds only, never more
                # the floor for more beds: the room's own sort, a pallet in a hall
                a = asset if kind == src["kind"] else "Straw Pallet"
                if kind in ("great_hall", "servants_hall"):
                    a = "Straw Pallet"
                elif t["kind"] == "servant_dorm":
                    a = "Bunk Bed"
                per = BED_ASSET_CAPACITY.get(a, 1)
                if t["kind"] == "servant_dorm":
                    room_cap_left = DORM_MAX - max(len(t["owner_cids"]), cap_of(t["beds"]))
                    if room_cap_left <= 0:
                        continue
                    want = -(-min(len(owners), room_cap_left) // per)
                else:
                    want = -(-len(owners) // per)
                base = _C()
                for ba, bn in t["beds"]:
                    base[ba] += bn
                for k in range(want, 0, -1):
                    trial = [list(b) for b in t["beds"]] + [[a, k]]
                    try:
                        g = _beds_that_fit(plan, t, trial, classes, keep, door_pts)
                    except Exception:
                        g = _C()
                    if g[a] >= base[a] + k and all(g[ba] >= bn for ba, bn in base.items()):
                        t["beds"] = trial
                        max_take = k * per
                        if t["kind"] == "servant_dorm":
                            max_take = min(max_take, DORM_MAX - len(t["owner_cids"]))
                        take, owners = owners[:max_take], owners[max_take:]
                        t["owner_cids"].extend(take)
                        rec[2] += len(take)
                        break
            if not owners:
                break
        if owners:
            # Nowhere in the castle has the floor: they stay on their own
            # room's roll, with the beds it was given (validate_plan's
            # owners-within-capacity law), which the furnisher then cannot
            # stand and names — never lays across a door or another bed.
            if src["kind"] == "servant_dorm" and len(src["owner_cids"]) + len(owners) > DORM_MAX:
                hall = (by_kind.get("servants_hall") or by_kind.get("great_hall") or [src])[0]
                if hall is not src:
                    hall["beds"].append(["Straw Pallet", len(owners)])
                    hall["owner_cids"].extend(owners)
                    rec[2] += len(owners)
                    owners = []
            if owners:
                per = BED_ASSET_CAPACITY.get(asset, 1)
                src["beds"].append([asset, -(-len(owners) // per)])
                src["owner_cids"].extend(owners)
                rec[3] += len(owners)
    if report and log is not False:
        bits = ", ".join(f"{k} -{lost} bed(s)" + (f", {mv} moved" if mv else "")
                         + (f", {un} UNBEDDED" if un else "") for k, lost, mv, un in report)
        print(f"[castle_plan] {plan.get('fort_id')}: sleepers fitted: {bits}")
    plan["sleepers_fit"] = SLEEPERS_FIT
    return report


def synthetic_manifest(tier):
    """A conn-less stand-in roster (audits, dry runs, emergency fallback)."""
    reqs = [
        {"kind": "canopy_chamber", "label": "Lord's Bedchamber",
         "owners": [], "beds": [["Lord's Bed", 1]], "near": "solar", "z": "top"},
        {"kind": "officer_chamber", "label": "The Steward's Chamber",
         "owners": [], "beds": [["Bed", 1]], "near": "family", "z": None},
        {"kind": "servant_dorm", "label": "Servants' Dormitory",
         "owners": [], "beds": [["Bunk Bed", (2 + tier + 1) // 2]], "near": "kitchen", "z": None},
        {"kind": "barracks_bunks", "label": None,
         "owners": [], "beds": [["Bunk Bed", 2 + tier]], "near": "gatehouse", "z": None},
    ]
    for _ in range(max(1, tier - 1)):
        reqs.append({"kind": "guest_chamber", "label": None, "owners": [],
                     "beds": [["Bed", 1]], "near": "lodging_range", "z": None})
    return {"fort_id": "synthetic", "tier": tier, "lord": None,
            "requirements": reqs, "pallets": [],
            "workrooms": ["great_hall", "kitchen"]}


def _owner_names(conn, manifest):
    cids = set()
    for r in manifest["requirements"]:
        cids.update(r["owners"])
    if not cids:
        return {}
    names = {}
    res = conn.execute(
        "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name",
        {"ids": list(cids)})
    while res.has_next():
        cid, name = res.get_next()
        names[cid] = name or ""
    return names


def _first_name(full):
    s = (full or "")
    for prefix in ("Sir ", "Dame ", "Lady ", "Lord ", "King ", "Queen ",
                   "Duke ", "Duchess ", "Count ", "Countess ", "Emperor ",
                   "Empress "):
        if s.startswith(prefix):
            s = s[len(prefix):]
            break
    parts = s.split()
    return parts[0] if parts else ""


# ---- the tower-keep solver -----------------------------------------------------

class _Draft:
    """Accumulates rooms/doors while the solver works."""

    def __init__(self):
        self.rooms = []
        self.doors = []
        self.stairs = []
        self.by_key = {}

    def room(self, key, name, z, rect, kind, windows="outer", beds=(), owners=(),
             reserved=False, privacy=0, fancy=0, outer="N", enfilade=False,
             cradles=0):
        r = {
            "key": key, "name": name, "z": int(z),
            "rect": [round(float(v), 3) for v in rect],
            "kind": kind, "windows": windows,
            "beds": [[a, int(n)] for a, n in beds if n > 0],
            # Cradles are furnishings, NOT bed capacity: validate_plan and the
            # bed-shortfall maths must never count one.
            "cradles": int(cradles or 0),
            "owner_cids": list(owners), "reserved": bool(reserved),
            "privacy": int(privacy), "fancy": int(fancy),
            "outer": outer, "enfilade": bool(enfilade),
        }
        self.rooms.append(r)
        self.by_key[key] = r
        return r

    def door(self, a, b, locked=False, dc=0, kind="door"):
        """Door on the shared edge of two already-drafted rooms."""
        ra, rb = self.by_key[a]["rect"], self.by_key[b]["rect"]
        eps = 0.02
        if abs(ra[3] - rb[1]) < eps or abs(rb[3] - ra[1]) < eps:      # horizontal wall
            y = ra[3] if abs(ra[3] - rb[1]) < eps else ra[1]
            x = (max(ra[0], rb[0]) + min(ra[2], rb[2])) / 2.0
        elif abs(ra[2] - rb[0]) < eps or abs(rb[2] - ra[0]) < eps:    # vertical wall
            x = ra[2] if abs(ra[2] - rb[0]) < eps else ra[0]
            y = (max(ra[1], rb[1]) + min(ra[3], rb[3])) / 2.0
        else:  # not edge-adjacent â€” centroid midpoint keeps it usable
            x = (sum(ra[::2]) / 2 + sum(rb[::2]) / 2) / 2.0
            y = (sum(ra[1::2]) / 2 + sum(rb[1::2]) / 2) / 2.0
        self.doors.append({"a": a, "b": b, "x": round(x, 3), "y": round(y, 3),
                           "locked": bool(locked), "lock_dc": int(dc), "kind": kind})


def _chamber_reqs(manifest):
    """(lord_req, other_chambers, dorms, garrison_req) from a manifest."""
    from db.castle_grammar.budget import split_dorms
    lord_req, garrison_req = None, None
    chambers, dorms = [], []
    for r in manifest["requirements"]:
        kind = r["kind"]
        if kind == "canopy_chamber" and lord_req is None and r.get("label") == "Lord's Bedchamber":
            lord_req = r
        elif kind == "barracks_bunks":
            garrison_req = r
        elif kind == "servant_dorm":
            dorms.append(r)
        else:
            chambers.append(r)
    dorms = split_dorms(dorms)
    order = {"canopy_chamber": 0, "officer_chamber": 1, "lodging_chamber": 2,
             "guest_chamber": 3}
    chambers.sort(key=lambda r: order.get(r["kind"], 4))
    return lord_req, chambers, dorms, garrison_req


# THE NOBLE SPILL (castle-beds, 11-05). Every archetype ends by sending the
# owners of the chamber requirements it found no room for to the servants'
# dormitory on a cot (the great hall on a pallet when it has no dorm). For a
# servant that is right; for a noble it is not: the long house put the
# ruling countess's consort, Count Egil, on a dorm bunk, and noble_lodging only
# moved him out on the next serve. house_spilled_nobles takes the nobles out
# of that list before the dorm sees it, WITHOUT touching the plan's geometry
# (no room is added, moved or resized; only who is assigned where):
#   * the ruler's CONSORT (household_manifest marks the requirement `consort`)
#     joins the ruler's solar: spouses share, the Lord's or Canopy Bed takes
#     two, and her own dependants lie on trundles by it;
#   * any other noble takes a SPARE room (an unowned guest chamber or lodging)
#     beyond THE GUEST RESERVE (noble_lodging.GUEST_RESERVE: a castle keeps
#     that many spare rooms free for guests), the room turning a lodging of his;
#   * one no spare room is left for is NOTED on the plan, never bedded in the
#     dorm: LODGED_AT_LOAD on the great hall's plan room lists him, the audit
#     (castle_grammar.assemble.audit) counts him housed, and noble_lodging
#     lodges him when the keep is first served (castle_household_assign ->
#     rehouse_keep: a noble with no bed is badly lodged and goes through lodge).
# Returns the owners the dorm should still take: the servants, in their order.
LODGED_AT_LOAD = "lodged_at_load"
_NOT_NOBLE_REQS = ("servant_dorm", "barracks_bunks", "guest_chamber")


def lodged_at_load(rooms):
    """Every owner a plan's rooms note for noble_lodging (LODGED_AT_LOAD)."""
    out = []
    for r in rooms:
        out.extend(r.get(LODGED_AT_LOAD) or ())
    return out


def house_spilled_nobles(d, spilled, manifest):
    """THE NOBLE SPILL (above). `d` the archetype's _Draft (or anything with
    `rooms` and `by_key`), `spilled` the owners it was about to bed in the
    dorm, `manifest` the household manifest. Returns the owners for the dorm."""
    spilled = list(spilled or ())
    if not spilled or not manifest:
        return spilled
    req_of = {}
    for q in manifest.get("requirements", ()):
        if q.get("kind") in _NOT_NOBLE_REQS:
            continue
        for c in q.get("owners", ()):
            req_of.setdefault(c, q)
    groups = []          # [(req, [owners of it in spilled])], manifest order
    seen = {}
    servants = []
    for c in spilled:
        q = req_of.get(c)
        if q is None:
            servants.append(c)
            continue
        if id(q) not in seen:
            seen[id(q)] = []
            groups.append((q, seen[id(q)]))
        seen[id(q)].append(c)
    if not groups:
        return spilled
    order = {id(q): i for i, q in enumerate(manifest.get("requirements", ()))}
    groups.sort(key=lambda g: order.get(id(g[0]), 0))
    try:
        from db.noble_lodging import GUEST_RESERVE
    except Exception:
        GUEST_RESERVE = 4
    from db.sleep_assign import BED_CAPACITY
    lord = manifest.get("lord")
    solar = next((r for r in d.rooms if lord and lord in (r.get("owner_cids") or ())), None)
    if solar is None:
        solar = d.by_key.get("solar")
    spares = [r for r in d.rooms
              if r["kind"] in ("guest_chamber", "lodging") and not r.get("owner_cids")]
    giveable = spares[GUEST_RESERVE:]
    noted = []
    for q, owners in groups:
        if q.get("consort") and solar is not None:
            have = list(solar.get("owner_cids") or ())
            solar["owner_cids"] = have + [c for c in owners if c not in have]
            cap = sum(BED_CAPACITY.get(a, 1) * int(n) for a, n in solar.get("beds") or ())
            short = len(solar["owner_cids"]) - cap
            if short > 0:
                solar["beds"] = list(solar.get("beds") or []) + [["Trundle Bed", short]]
            solar["cradles"] = int(solar.get("cradles", 0) or 0) + int(q.get("cradles", 0) or 0)
            continue
        if giveable:
            r = giveable.pop(0)
            r["owner_cids"] = list(owners)
            beds = [[a, int(n)] for a, n in q.get("beds", ()) if int(n) > 0]
            cap = sum(BED_CAPACITY.get(a, 1) * n for a, n in beds)
            if cap < len(owners):
                beds.append(["Trundle Bed", len(owners) - cap])
            r["beds"] = beds or [["Bed", len(owners)]]
            r["cradles"] = int(q.get("cradles", 0) or 0)
            if r["kind"] == "guest_chamber":
                r["was_guest_chamber"] = True
            r["kind"] = "lodging"
            r["reserved"] = False
            continue
        noted.extend(owners)
    if noted:
        hall = d.by_key.get("great_hall") or d.rooms[0]
        hall[LODGED_AT_LOAD] = list(hall.get(LODGED_AT_LOAD) or []) + noted
    return servants


def _floors_needed(w, stair_w, chambers, dorms):
    gd_w = 1.9
    per_floor = w + (w - stair_w - gd_w)   # front strip + back strip slice length
    need = sum(CHAMBER_PREF_W.get(c["kind"], 3.4) for c in chambers)
    need += sum(CHAMBER_PREF_W["servant_dorm"] for _ in dorms)
    # Slice quantization and the z1 officer spill eat real space â€” plan with
    # headroom so guest chambers survive at grand courts.
    need *= 1.18
    return max(1, math.ceil(need / max(per_floor, 1.0)))


def _solve_tower(fort_id, manifest, names, faith_id=None):
    tier = int(manifest["tier"])
    arch_tier = min(tier, 2)
    seed = zlib.crc32(f"{fort_id}|plan|{PLAN_SEED_VERSION}".encode()) & 0xFFFFFFFF
    rng = random.Random(seed)

    lord_req, chambers, dorms, garrison_req = _chamber_reqs(manifest)

    # Officer chambers live on the solar floor when they fit; the rest pack
    # onto chamber floors above.
    officers = [c for c in chambers if c["kind"] == "officer_chamber"]
    others = [c for c in chambers if c["kind"] != "officer_chamber"]

    # WHY THIS BLOCK IS SUDDENLY FULL OF rng.
    # _solve_tower made exactly TWO random calls: one for `length`, one to
    # shuffle guest-room names. Every other dimension was a literal or a fixed
    # fraction of one. `base_w` was never random, and the growth loop above it is
    # driven by the roster â€” which is a fixed count per tier â€” so EVERY tier-2
    # keep in EVERY world came out at exactly 18.0 m wide, with the stair turret
    # in the same corner, the same cross-wall, the same room fractions. Roughly
    # nineteen distinct tower keeps existed in the entire game (the 19 rounded
    # values `length` could take), and ~85% of a world's castles are tier 2,
    # because every county gets a Count and TIER_BY_TITLE["Count"] is 2.
    #
    # That is the "every new world spawns the same few castles" complaint, and it
    # is NOT a seed bug: fort_id is a fresh uuid4 per world (poi_generator, and
    # uuid4 draws from os.urandom, so it is immune to the world seed) and has
    # always been the first term of the plan seed. There was simply nothing for
    # the seed to vary.
    #
    # Widening these is safe by construction: every rect in this solver is
    # cursor-walked from the previous one, so no range can produce an overlap and
    # validate_plan's overlap/reachability tests cannot start failing. The only
    # real floor is the 1.2 m minimum axis (and CHAMBER_MIN_W above it), which is
    # what the clamps guard â€” at the worst corner, w=13 with a 4.4 m stair, the
    # turret still leaves xs=2.1 and every strip stays well clear.
    base_w = (14.0 if arch_tier == 1 else 18.0) + rng.choice(
        (-1.5, -0.5, 0.0, 1.5, 3.0))
    w = max(13.0, base_w)
    stair_w = round(rng.uniform(3.0, 4.4), 2)
    while w < 28.0 and _floors_needed(w, stair_w, others, dorms) > MAX_CHAMBER_FLOORS:
        w += 2.0
    length = round(w * rng.uniform(1.15, 1.65), 1)

    yc = round(length * rng.uniform(0.045, 0.075), 3)   # hall cross-wall / passage half-width
    stair_l = min(3.8, max(3.0, length * rng.uniform(0.14, 0.19)))
    xs = round(w / 2 - stair_w, 3)         # stair turret west edge
    ys = round(length / 2 - stair_l, 3)    # stair turret south edge

    # Seeded identity, the same shape the quadrangle has carried all along â€”
    # castle_grounds already reads `style` generically (tint, moat) for ANY plan,
    # so a tower keep gains a stone colour and sometimes a moat for free.
    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88),
                                 (0.86, 0.89, 0.96)))),
        "moat": rng.random() < 0.35,
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.2), ("relic_chapel", 0.2))
                   if rng.random() < p],
        "faith": faith_id,
    }

    d = _Draft()
    themes = list(GUEST_THEMES)
    rng.shuffle(themes)
    theme_i = [0]

    def stair_rect():
        return (xs, ys, w / 2, length / 2)

    # --- z âˆ’1 Â· undercroft ------------------------------------------------------
    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = (len(garrison) + 1) // 2
    d.room("undercroft", "Undercroft Stores", -1, (-w / 2, -length / 2, w / 2, yc),
           "undercroft", "none")
    back_w = xs - (-w / 2)
    cx = -w / 2
    if bunks > 6:
        widths = [back_w * 0.24, back_w * 0.32, back_w * 0.44]
    else:
        widths = [back_w * 0.35, 0.0, back_w * 0.65]
    wc = d.room("well_chamber", "Well Chamber", -1,
                (cx, yc, cx + widths[0], length / 2), "well_chamber", "none")
    cx += widths[0]
    if widths[1]:
        d.room("garrison_quarters", "Garrison Quarters", -1,
               (cx, yc, cx + widths[1], length / 2), "barracks", "none",
               beds=[("Bunk Bed", bunks - 6)], owners=garrison[12:], privacy=1)
        cx += widths[1]
    d.room("guard_room", "Guard Room", -1, (cx, yc, xs, length / 2),
           "guard_room", "none",
           beds=[("Bunk Bed", min(bunks, 6))], owners=garrison[:12], privacy=1)
    d.room("gaol", "Gaol", -1, (xs, yc, w / 2, ys), "gaol", "none", privacy=2)
    d.room("stairs_-1", "Stairs", -1, stair_rect(), "stairs", "none")

    d.door("undercroft", "well_chamber")
    if widths[1]:
        d.door("undercroft", "garrison_quarters")
        d.door("garrison_quarters", "guard_room")
    d.door("undercroft", "guard_room")
    d.door("guard_room", "stairs_-1")
    d.door("guard_room", "gaol", locked=True, dc=15, kind="gate")

    # --- z 0 Â· the great hall (entrance floor) -----------------------------------
    d.room("great_hall", "Great Hall", 0, (-w / 2, -length / 2, w / 2, yc),
           "great_hall", "outer", fancy=2)
    if arch_tier == 1:
        xw = -w * 0.18
        d.room("buttery", "Buttery & Pantry", 0, (-w / 2, yc, xw, length / 2), "buttery")
        d.room("kitchen", "Kitchen", 0, (xw, yc, xs, length / 2), "kitchen")
        z0_back = ["buttery", "kitchen"]
    else:
        span = xs - (-w / 2)
        b1 = -w / 2 + span * rng.uniform(0.20, 0.30)
        b2 = b1 + span * rng.uniform(0.16, 0.26)
        d.room("buttery", "Buttery", 0, (-w / 2, yc, b1, length / 2), "buttery")
        d.room("pantry", "Pantry", 0, (b1, yc, b2, length / 2), "pantry")
        d.room("kitchen", "Kitchen", 0, (b2, yc, xs, length / 2), "kitchen")
        z0_back = ["buttery", "pantry", "kitchen"]
    d.room("servery", "Servery", 0, (xs, yc, w / 2, ys), "servery")
    d.room("stairs_0", "Stairs", 0, stair_rect(), "stairs", "none")

    for key in z0_back:
        d.door("great_hall", key)
    for a, b in zip(z0_back, z0_back[1:]):
        d.door(a, b)
    d.door("great_hall", "servery")
    d.door("kitchen", "servery")
    d.door("servery", "stairs_0")

    # --- residential floors: front strip / passage / back strip / stair ----------
    def chamber_floor(z, front_reqs_in, back_reqs_in, front_fixed=None):
        """front_fixed: list of (key, name, kind, frac, extras) overriding the
        front strip (the solar floor). Returns requirements that didn't fit."""
        d.room(f"passage_{z}", "Passage", z, (-w / 2, -yc, xs, yc),
               "mural_passage", "none")
        d.room(f"stairs_{z}", "Stairs", z, stair_rect(), "stairs", "none")
        d.room(f"landing_{z}", "Landing", z, (xs, -yc, w / 2, ys),
               "mural_passage", "none")
        d.door(f"passage_{z}", f"landing_{z}")
        d.door(f"landing_{z}", f"stairs_{z}")

        spill = []

        def slice_strip(strip, reqs, prefix, outer="N"):
            x1, y1, x2, y2 = strip
            cx_ = x1
            leftover = list(reqs)
            placed = []
            while leftover:
                req = leftover[0]
                want = CHAMBER_PREF_W.get(req["kind"], 3.4)
                remain = x2 - cx_
                if remain < max(CHAMBER_MIN_W, want * 0.65):
                    break
                width = min(want, remain)
                # absorb a trailing sliver into the final chamber
                if remain - width < CHAMBER_MIN_W:
                    width = remain
                key = f"{prefix}_{len(placed)}"
                name = _chamber_name(req, names, themes, theme_i)
                r = d.room(key, name, z, (cx_, y1, cx_ + width, y2),
                           _room_role(req["kind"]), "outer",
                           beds=[tuple(b) for b in req["beds"]],
                           owners=req["owners"],
                           cradles=req.get("cradles", 0),
                           reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                           privacy=3 if req["kind"] == "canopy_chamber" else 2,
                           fancy=2 if req["kind"] == "canopy_chamber" else 1,
                           outer=outer)
                d.door(f"passage_{z}", key)
                placed.append(r)
                leftover.pop(0)
                cx_ += width
            return placed, leftover

        if front_fixed:
            fx = -w / 2
            for key, name, kind, frac, extras in front_fixed:
                rect = (fx, -length / 2, fx + w * frac, -yc)
                d.room(key, name, z, rect, kind, "outer", outer="S", **extras)
                d.door(f"passage_{z}", key)
                fx += w * frac
        else:
            _, spill_f = slice_strip((-w / 2, -length / 2, w / 2, -yc),
                                     front_reqs_in, f"z{z}f", outer="S")
            spill.extend(spill_f)
            front_reqs_in = []

        gd_w = round(rng.uniform(1.7, 2.4), 2)
        d.room(f"garderobe_{z}", "Garderobe", z, (-w / 2, yc, -w / 2 + gd_w, length / 2),
               "garderobe", "none")
        d.door(f"passage_{z}", f"garderobe_{z}")
        back_reqs = (front_reqs_in or []) + list(back_reqs_in)
        _, spill_b = slice_strip((-w / 2 + gd_w, yc, xs, length / 2),
                                 back_reqs, f"z{z}b", outer="N")
        spill.extend(spill_b)
        return spill

    # z1 â€” the solar floor: Solar + Chapel fixed in front; wardrobe + officer
    # chambers behind.
    lord_owners = (lord_req or {}).get("owners", [])
    lord_beds = [tuple(b) for b in (lord_req or {}).get("beds", [["Lord's Bed", 1]])]
    lord_cradles = int((lord_req or {}).get("cradles", 0) or 0)
    lord_name = _first_name(names.get(lord_owners[0], "")) if lord_owners else ""
    solar_name = f"{lord_name}'s Solar" if lord_name else "Solar"
    # The solar floor now seats THREE rooms of state, not two. Every castle owes
    # its lord a council hall, and a tower keep has exactly one strip grand
    # enough to hold one â€” the front of the solar floor, which catches the light
    # and is the only place in the keep a dozen people can stand round a board.
    # The fractions must sum to 1.0 (they are laid end to end across `w`, so any
    # other sum silently overlaps or leaves a gap). At the common w=18 that is
    # roughly: solar 73 mÂ², council 62 mÂ², chapel 48 mÂ² â€” the council second in
    # the keep after the great hall, and the lord's own room still the grandest
    # chamber. The chapel gives up the least it can and stays comfortably clear
    # of CHAMBER_MIN_W at every width the solver can produce.
    # THE ROLE MINIMUM (castle_grammar.strips.role_min): where 0.34 of the
    # width is less run than the council's board and seats need across this
    # strip's depth, the council takes more (up to half), the solar and the
    # chapel giving it up in proportion — so the three still sum to 1.0.
    from db.castle_grammar.strips import role_run
    _c_frac = max(0.34, min(0.50, role_run("council", length / 2 - yc) / w))
    _c_extra = _c_frac - 0.34
    _chapel_name = "Chapel"
    if faith_id:
        try:
            from db import religion_catalog as _cat_t
            _chapel_name = _cat_t.castle_chapel_name(faith_id) or "Chapel"
        except Exception:
            pass
    front_fixed = [
        ("solar", solar_name, "family_chamber", 0.40 - _c_extra * 0.40 / 0.66,
         {"beds": lord_beds, "owners": lord_owners, "privacy": 3, "fancy": 2,
          "cradles": lord_cradles}),
        ("council", "The Council Hall", "council", _c_frac,
         {"privacy": 0, "fancy": 2}),
        ("chapel", _chapel_name, "chapel", 0.26 - _c_extra * 0.26 / 0.66, {"fancy": 1}),
    ]
    wardrobe_req = {"kind": "officer_chamber", "label": "Wardrobe", "owners": [],
                    "beds": [], "near": None, "z": None}
    spill = chamber_floor(1, None, [wardrobe_req] + officers, front_fixed=front_fixed)
    d.by_key["z1b_0"]["kind"] = "wardrobe"
    d.by_key["z1b_0"]["name"] = "Wardrobe"

    # z2.. â€” plain chamber floors for everything left. Dormitories pack
    # before guest rooms: a maid's cot outranks an empty chamber.
    guests = [c for c in others if c["kind"] == "guest_chamber"]
    non_guests = [c for c in others if c["kind"] != "guest_chamber"]
    remaining = ([r for r in spill if r.get("label") != "Wardrobe"]
                 + non_guests + dorms + guests)
    z = 2
    while remaining and z - 2 < MAX_CHAMBER_FLOORS:
        half = max(1, len(remaining) // 2)
        remaining = chamber_floor(z, remaining[:half], remaining[half:])
        z += 1

    # Anyone still unplaced beds down in a dorm (guests just drop).
    spilled_owners = []
    for req in remaining:
        if req["kind"] != "guest_chamber":
            spilled_owners.extend(req["owners"])
    top = z

    # --- battlements --------------------------------------------------------------
    d.room("battlements", "Battlements Walk", top, (-w / 2, -length / 2, w / 2, ys),
           "battlements", "none")
    d.room("north_walk", "North Walk", top, (-w / 2, ys, xs, length / 2),
           "battlements", "none")
    d.room(f"stairs_{top}", "Stairs", top, stair_rect(), "stairs", "none")
    d.door("battlements", "north_walk")
    d.door("battlements", f"stairs_{top}")

    # --- stairs chain ----------------------------------------------------------------
    levels = sorted({r["z"] for r in d.rooms})
    for a, b in zip(levels, levels[1:]):
        ka, kb = f"stairs_{a}", f"stairs_{b}"
        if ka in d.by_key and kb in d.by_key:
            d.stairs.append([ka, kb])

    # --- pallets & spill -----------------------------------------------------------
    for p in manifest.get("pallets", []):
        target = p["room_role"] if p["room_role"] in d.by_key else None
        if target is None:
            target = "kitchen" if p["room_role"] in ("kitchen", "buttery", "pantry") \
                else "great_hall"
        room = d.by_key.get(target) or d.by_key["great_hall"]
        room["beds"].append(["Straw Pallet", int(p["count"])])
        room["owner_cids"].extend(p["owners"])
    # a noble is never bedded in the dorm (castle_plan THE NOBLE SPILL)
    spilled_owners = house_spilled_nobles(d, spilled_owners, manifest)
    if spilled_owners:
        dorm_rooms = [r for r in d.rooms if r["kind"] == "servant_dorm"]
        target = dorm_rooms[0] if dorm_rooms else d.by_key["great_hall"]
        target["beds"].append(["Bunk Bed" if dorm_rooms else "Straw Pallet",
                               (len(spilled_owners) + 1) // 2 if dorm_rooms else len(spilled_owners)])
        target["owner_cids"].extend(spilled_owners)

    # EXTERIOR MASSING â€” the tower keep returned none at all, so
    # castle_grounds fell through to a single undifferentiated box and ~85% of
    # the world's castles were the same grey slab on the horizon. The client
    # already renders arbitrary massing blocks generically (SettlementTier reads
    # kind range|tower|gate, shape box|cyl, roof gable|merlons), and
    # castle_grounds already forwards `massing` and `style.tint` for ANY plan â€”
    # so this is pure gain with no client work and no geometry risk: massing is
    # decorative, and validate_plan does not look at it.
    top_z = max((r["z"] for r in d.rooms), default=2)
    keep_h = 6.0 + 3.4 * (top_z + 1)
    massing = [{"kind": "range", "x1": -w / 2, "y1": -length / 2,
                "x2": w / 2, "y2": length / 2, "h": keep_h, "roof": "merlons"}]
    # The stair turret, standing proud of the keep â€” the silhouette's one
    # asymmetry, and the thing that tells two keeps apart at a distance.
    massing.append({"kind": "tower", "x1": xs, "y1": ys, "x2": w / 2,
                    "y2": length / 2, "h": keep_h + 4.2, "roof": "merlons",
                    "shape": "cyl" if style["tower_shape"] == "round" else "box"})
    # The forebuilding: the covered stair every real keep put over its entrance,
    # because the door of a tower keep is never at ground level.
    massing.append({"kind": "gate", "x1": -2.8, "y1": -length / 2 - 3.2,
                    "x2": 2.8, "y2": -length / 2 + 0.6, "h": 6.5,
                    "roof": "gable"})
    # The chapel apse, projecting from the east end of the solar-floor front.
    _ap1 = -w / 2 + w * 0.74 + 0.9
    _ap2 = w / 2 - 0.9
    if _ap2 - _ap1 >= 1.4:
        massing.append({"kind": "range", "x1": _ap1, "y1": -length / 2 - 2.4,
                        "x2": _ap2, "y2": -length / 2 + 0.4, "h": 5.5,
                        "roof": "gable"})

    return {
        "version": PLAN_VERSION,
        "fort_id": fort_id,
        "seed": seed,
        "tier": tier,
        "arch_tier": arch_tier,
        "faith": faith_id,
        "width": w,
        "length": length,
        "grounds_size": GROUNDS_SIZE_BY_TIER[tier],
        "style": style,
        "massing": massing,
        "rooms": d.rooms,
        "doors": d.doors,
        "stairs": d.stairs,
        "entrance": {"room": "great_hall", "x": 0.0, "y": -length / 2.0, "kind": "portal"},
    }


# ---- the quadrangle solver (Bodiam pattern, tiers 3+) ---------------------------

def _solve_quadrangle(fort_id, manifest, names, faith_id=None):
    """Four residential ranges built INTEGRAL with the curtain walls around
    an open courtyard; corner towers (NE/SW stairs, SE chapel, NW armoury/
    mews); a south gatehouse with porter, guard room and gaol; a lodging
    range along the south front; a crenellated wall-walk circuit on top."""
    tier = int(manifest["tier"])
    arch_tier = min(tier, 4)
    seed = zlib.crc32(f"{fort_id}|plan|{PLAN_SEED_VERSION}".encode()) & 0xFFFFFFFF
    rng = random.Random(seed)

    lord_req, chambers, dorms, garrison_req = _chamber_reqs(manifest)
    officers = [c for c in chambers if c["kind"] == "officer_chamber"]
    others = [c for c in chambers if c["kind"] != "officer_chamber"]
    guests = [c for c in others if c["kind"] == "guest_chamber"]
    non_guests = [c for c in others if c["kind"] != "guest_chamber"]

    # Range depth carries the quadrangle's whole scale: the corner towers are
    # depth x depth, the ranges are depth deep, the courtyard is what is left,
    # and s_side starts at 24 + 2*depth. It was a bare constant, and s_side is
    # otherwise grown only by the roster â€” which is fixed per tier â€” so every
    # tier-3 castle in every world came out 40.0 x 40.0 and every tier-4/5 the
    # same as each other. Measured before this line changed: ONE distinct
    # footprint across fifty seeds at each of tiers 3, 4 and 5. Jittering depth
    # moves the towers, the ranges, the courtyard and the square together, which
    # is the whole silhouette.
    depth = (8.0 if arch_tier == 3 else 9.0) + rng.uniform(-0.6, 1.0)
    tower = depth                      # corner towers are D x D
    garrison = list(garrison_req["owners"]) if garrison_req else []
    bunks = (len(garrison) + 1) // 2

    # Seeded identity: stone tint, a moat (flag â€” grounds consume it), and
    # up to two quirks that mark this castle as nowhere else.
    style = {
        "tint": list(rng.choice(((1.0, 1.0, 1.0), (1.07, 1.0, 0.88),
                                 (0.86, 0.89, 0.96)))),
        "moat": rng.random() < (0.6 if arch_tier == 3 else 0.4),
        "tower_shape": rng.choice(("round", "square")),
        "quirks": [q for q, p in (("haunted_tower", 0.25), ("relic_chapel", 0.25))
                   if rng.random() < p],
        "faith": faith_id,   # the fort's religion â€” chapel names & dressing
    }

    # Grow the square until the z1 ring holds every chamber (z0's south
    # lodging cells absorb lodgings first, two retainers to a shared room â€”
    # wide chambers, not the stall-narrow cells of plan v8). Royal castles
    # give the whole north z1 range to the Long Gallery, so it counts no
    # chambers.
    Z0_LODGE_W = 5.2  # a shared two-bed lodging

    def z0_lodging_len(s):
        used = 4.0 + 3.0 + 3.2 + 2.8 + (5.5 if bunks > 6 else 0.0)
        return max(0.0, (s - 2 * tower) - used)

    def z1_capacity(s):
        run = s - 2 * tower
        north = 0.0 if arch_tier >= 4 else (run - 6.4 - 1.9)
        return north + 3 * (run - 1.9)

    lodgings = [c for c in non_guests if c["kind"] == "lodging_chamber"]
    fam = [c for c in non_guests if c["kind"] != "lodging_chamber"]

    # THE ROOMS OF STATE THAT HEAD THE RING â€” built here, BEFORE the sizing
    # loop, because they have to be counted by it. The War Room and the Great
    # Chamber were inserted at the front of ring_reqs *after* this loop had
    # already grown the square to fit the chambers, so two rooms were pushed in
    # ahead of a ring sized without them and whatever fell off the far end â€”
    # guest chambers, and at a tight tier the last dormitory â€” simply never got
    # built. validate_plan cannot see that; only test_castle_plan's "N owners
    # unhoused" check can. The council hall would have made a third.
    state_reqs = []
    if arch_tier >= 4:
        # A royal court withdraws in state: the Great Chamber heads the ring.
        state_reqs.append({"kind": "great_chamber", "label": "The Great Chamber",
                           "owners": [], "beds": [], "near": "solar", "z": None})
    state_reqs.append({"kind": "council", "label": "The Council Hall",
                       "owners": [], "beds": [], "near": "solar", "z": None})
    if arch_tier >= 3:
        # The War Room (war epic M2b): map table, muster rolls, the marshal's
        # wartime haunt. Quadrangle keeps only.
        state_reqs.append({"kind": "war_room", "label": "The War Room",
                           "owners": [], "beds": [], "near": "solar", "z": None})

    s_side = 24.0 + 2 * depth + rng.choice((0.0, 0.0, 2.0, 4.0))
    while s_side < 64.0:
        z0_seats = int(z0_lodging_len(s_side) / Z0_LODGE_W) * 2
        z1_lodgings = max(0, len(lodgings) - z0_seats)
        need = (sum(CHAMBER_PREF_W.get(c["kind"], 3.4)
                    for c in state_reqs + fam + officers + guests)
                + sum(CHAMBER_PREF_W["servant_dorm"] for _ in dorms)
                + z1_lodgings * CHAMBER_PREF_W["lodging_chamber"]) * 1.15
        if z1_capacity(s_side) >= need:
            break
        s_side += 2.0

    s = s_side
    h = s / 2.0
    run0, run1 = -h + tower, h - tower      # range span between the towers
    court = [-h + depth, -h + depth, h - depth, h - depth]

    d = _Draft()
    themes = list(GUEST_THEMES)
    rng.shuffle(themes)
    theme_i = [0]

    # --- courtyard ---------------------------------------------------------------
    d.room("courtyard", "Courtyard", 0, tuple(court), "courtyard", "none")

    # --- z 0 Â· south range: the gatehouse front -----------------------------------
    sy1, sy2 = -h, -h + depth
    d.room("gate_passage", "Gate Passage", 0, (-2.0, sy1, 2.0, sy2),
           "gate_passage", "none")
    d.room("porter_lodge", "Porter's Lodge", 0, (-5.0, sy1, -2.0, sy2),
           "porter_lodge", "court", outer="S")
    # The gatehouse row must stay clear of the SE tower: a separate barracks
    # only when it fits, otherwise the guard room widens to take every bunk.
    have_barracks = bunks > 6 and (2.0 + 3.2 + 5.5 + 2.8 <= run1)
    guard_w = 3.2 if (bunks <= 6 or have_barracks) else 5.6
    guard_beds = min(bunks, 6) if have_barracks else bunks
    guard_men = garrison[:12] if have_barracks else garrison
    d.room("guard_room", "Guard Room", 0, (2.0, sy1, 2.0 + guard_w, sy2),
           "guard_room", "court", beds=[("Bunk Bed", guard_beds)],
           owners=guard_men, privacy=1, outer="S")
    gx = 2.0 + guard_w
    if have_barracks:
        d.room("barracks", "Barracks", 0, (gx, sy1, gx + 5.5, sy2), "barracks",
               "court", beds=[("Bunk Bed", bunks - 6)], owners=garrison[12:],
               privacy=1, outer="S")
        gx += 5.5
    d.room("gaol", "Gaol", 0, (gx, sy1, gx + 2.8, sy2), "gaol", "none",
           privacy=2, outer="S")
    gaol_x2 = gx + 2.8

    def south_cells(x_from, x_to, prefix, reqs):
        """Shared ground-floor lodgings, two retainers to a chamber â€” real
        ranges housed household men in pairs, in rooms wide enough to live
        in, each with its own door onto the court."""
        cx_ = x_from
        placed = 0
        while reqs and x_to - cx_ >= 3.8:
            pair = [reqs.pop(0)]
            if reqs and x_to - cx_ >= Z0_LODGE_W:
                pair.append(reqs.pop(0))
            width = min(Z0_LODGE_W if len(pair) == 2 else 4.2, x_to - cx_)
            if x_to - cx_ - width < 3.8:
                width = x_to - cx_
            key = f"{prefix}_{placed}"
            beds = []
            owners = []
            cradles = 0
            for rq in pair:
                beds.extend(tuple(b) for b in rq["beds"])
                owners.extend(rq["owners"])
                cradles += int(rq.get("cradles", 0) or 0)
            d.room(key, _shared_lodging_name(pair, names), 0,
                   (cx_, sy1, cx_ + width, sy2), "lodging", "court",
                   beds=beds, owners=owners, privacy=2, outer="S",
                   cradles=cradles)
            d.door("courtyard", key)
            placed += 1
            cx_ += width
        return placed

    south_cells(run0, -5.0, "lodge_w", lodgings)
    south_cells(gaol_x2, run1, "lodge_e", lodgings)

    # --- z 0 Â· north range: the great hall ----------------------------------------
    ny1, ny2 = h - depth, h
    d.room("servery", "Servery", 0, (run0, ny1, run0 + 3.0, ny2), "servery", "court",
           outer="N")
    d.room("screens", "Screens Passage", 0, (run0 + 3.0, ny1, run0 + 5.2, ny2),
           "mural_passage", "none")
    d.room("great_hall", "Great Hall", 0, (run0 + 5.2, ny1, run1, ny2),
           "great_hall", "both", fancy=2, outer="N")

    # --- z 0 Â· west range: kitchen & stores ----------------------------------------
    wx1, wx2 = -h, -h + depth
    w_rooms = [("kitchen", "Kitchen", 5.0), ("buttery", "Buttery", 3.0),
               ("pantry", "Pantry", 3.0), ("larder", "Larder", None)]
    cy = run1
    for key, name, size_ in w_rooms:
        y_next = cy - size_ if size_ else run0
        d.room(key, name, 0, (wx1, y_next, wx2, cy),
               "kitchen" if key == "kitchen" else key, "court", outer="W")
        cy = y_next

    # --- z 0 Â· east range: works & the counting house ------------------------------
    ex1, ex2 = h - depth, h
    e_run = run1 - run0
    e_rooms = [("counting", "Counting Chamber", 3.4), ("laundry", "Laundry", 3.2),
               ("brewhouse", "Brewhouse", (e_run - 6.6) / 2.0),
               ("bakehouse", "Bakehouse", None)]
    cy = run1
    for key, name, size_ in e_rooms:
        y_next = cy - size_ if size_ else run0
        d.room(key, name, 0, (ex1, y_next, ex2, cy), key, "court", outer="E")
        cy = y_next

    # --- corner towers z0 -----------------------------------------------------------
    d.room("stairs_ne_0", "Stairs", 0, (h - tower, h - tower, h, h), "stairs", "none")
    d.room("stairs_sw_0", "Stairs", 0, (-h, -h, -h + tower, -h + tower), "stairs", "none")
    d.room("chapel_0", "Chapel", 0, (h - tower, -h, h, -h + tower), "chapel",
           "outer", fancy=1)
    d.room("armoury", "Armoury", 0, (-h, h - tower, -h + tower, h), "armoury", "none")

    # z0 doors: every range room opens onto the courtyard; work chains inside.
    for key in ("gate_passage", "porter_lodge", "guard_room", "servery",
                "great_hall", "kitchen", "buttery", "pantry", "larder",
                "counting", "laundry", "brewhouse", "bakehouse"):
        d.door("courtyard", key)
    if have_barracks:
        d.door("courtyard", "barracks")
    d.door("gate_passage", "porter_lodge")
    d.door("gate_passage", "guard_room")
    prev = "guard_room"
    if have_barracks:
        d.door("guard_room", "barracks")
        prev = "barracks"
    d.door(prev, "gaol", locked=True, dc=15, kind="gate")
    d.door("great_hall", "screens")
    d.door("screens", "servery")
    d.door("screens", "courtyard")
    d.door("servery", "kitchen")
    d.door("kitchen", "buttery")
    d.door("buttery", "pantry")
    d.door("pantry", "larder")
    d.door("counting", "laundry")
    d.door("laundry", "brewhouse")
    d.door("brewhouse", "bakehouse")
    d.door("great_hall", "stairs_ne_0")
    d.door("larder", "stairs_sw_0")
    d.door("bakehouse", "chapel_0")
    d.door("servery", "armoury")
    d.door("courtyard", "chapel_0")

    # --- z âˆ’1 Â· the wine cellar under the kitchen -----------------------------------
    d.room("wine_cellar", "Wine Cellar", -1, (wx1, run1 - 5.0, wx2, run1),
           "undercroft", "none")
    d.room("undercroft", "Undercroft Stores", -1, (wx1, run1 - 11.0, wx2, run1 - 5.0),
           "undercroft", "none")
    d.door("wine_cellar", "undercroft")
    d.stairs.append(["kitchen", "wine_cellar"])

    # --- z 1 Â· the chamber ring -------------------------------------------------------
    lord_owners = (lord_req or {}).get("owners", [])
    lord_beds = [tuple(b) for b in (lord_req or {}).get("beds", [["Lord's Bed", 1]])]
    lord_cradles = int((lord_req or {}).get("cradles", 0) or 0)
    lord_name = _first_name(names.get(lord_owners[0], "")) if lord_owners else ""
    solar_name = f"{lord_name}'s Solar" if lord_name else "Solar"
    d.room("solar", solar_name, 1, (run1 - 6.4, ny1, run1, ny2), "family_chamber",
           "both", beds=lord_beds, owners=lord_owners, privacy=3, fancy=2,
           outer="N", cradles=lord_cradles)
    d.room("garderobe_n", "Garderobe", 1, (run0, ny1, run0 + 1.9, ny2),
           "garderobe", "none")

    z1_lodgings = list(lodgings)  # whatever z0 could not seat
    # The rooms of state lead, so the ring lays them in the north range beside
    # the solar (or, at royal tiers where the Long Gallery owns the north, in the
    # east range that follows it). They were sized into the square above.
    ring_reqs = list(state_reqs) + fam + officers + dorms + z1_lodgings + guests

    def range_z1(strip, prefix, outer, horizontal, gallery_name):
        """Squarer chambers in the OUTER band of the range; a 2.2 m gallery
        walk along the courtyard side carries every door â€” the pentice
        pattern, so nobody marches through a neighbour's bedchamber. Widths
        jitter so no two chambers match. Returns the gallery key."""
        x1, y1, x2, y2 = strip
        gw = 2.2
        if horizontal:
            if outer == "N":
                g_rect = (x1, y1, x2, y1 + gw)
                c_rect = (x1, y1 + gw, x2, y2)
            else:
                g_rect = (x1, y2 - gw, x2, y2)
                c_rect = (x1, y1, x2, y2 - gw)
        else:
            if outer == "W":
                g_rect = (x2 - gw, y1, x2, y2)
                c_rect = (x1, y1, x2 - gw, y2)
            else:
                g_rect = (x1, y1, x1 + gw, y2)
                c_rect = (x1 + gw, y1, x2, y2)
        gkey = f"{prefix}_gallery"
        d.room(gkey, gallery_name, 1, g_rect, "mural_passage", "court")

        cx1, cy1, cx2, cy2 = c_rect
        placed = 0
        cur = cx1 if horizontal else cy2
        while ring_reqs:
            remain = (cx2 - cur) if horizontal else (cur - cy1)
            if remain < CHAMBER_MIN_W:
                break
            req = ring_reqs[0]
            want = CHAMBER_PREF_W.get(req["kind"], 3.4) * rng.uniform(0.95, 1.2)
            width = min(want, remain)
            if remain - width < CHAMBER_MIN_W:
                width = remain
            rect = ((cur, cy1, cur + width, cy2) if horizontal
                    else (cx1, cur - width, cx2, cur))
            key = f"{prefix}_{placed}"
            d.room(key, _chamber_name(req, names, themes, theme_i), 1,
                   rect, _room_role(req["kind"]), "outer",
                   beds=[tuple(b) for b in req["beds"]], owners=req["owners"],
                   cradles=req.get("cradles", 0),
                   reserved=(req["kind"] == "guest_chamber" and not req["owners"]),
                   privacy=2, outer=outer)
            d.door(gkey, key)
            ring_reqs.pop(0)
            placed += 1
            cur = (cur + width) if horizontal else (cur - width)
        return gkey

    if arch_tier >= 4:
        # The whole north z1 range is one room: the Long Gallery, where the
        # court walks in poor weather and portraits watch back.
        d.room("long_gallery", "The Long Gallery", 1,
               (run0 + 1.9, ny1, run1 - 6.4, ny2), "long_gallery", "both",
               fancy=2, outer="N")
        n_gallery = "long_gallery"
    else:
        n_gallery = range_z1((run0 + 1.9, ny1, run1 - 6.4, ny2), "n1", "N", True,
                             "North Gallery")
    e_gallery = range_z1((ex1, run0, ex2, run1), "e1", "E", False, "East Gallery")
    s_gallery = range_z1((run0, sy1, run1, sy2), "s1", "S", True, "South Gallery")
    w_gallery = range_z1((wx1, run0, wx2, run1), "w1", "W", False, "West Gallery")

    # towers z1 close the ring
    d.room("stairs_ne_1", "Stairs", 1, (h - tower, h - tower, h, h), "stairs", "none")
    d.room("stairs_sw_1", "Stairs", 1, (-h, -h, -h + tower, -h + tower), "stairs", "none")
    d.room("chapel_1", "Chapel Gallery", 1, (h - tower, -h, h, -h + tower),
           "chapel", "outer")
    d.room("mews", "Mews", 1, (-h, h - tower, -h + tower, h), "mews", "outer")

    # The galleries carry the ring: tower to tower, every chamber door
    # opening off them.
    d.door("solar", "stairs_ne_1")
    d.door("garderobe_n", n_gallery)
    d.door(n_gallery, "solar")
    d.door("mews", "garderobe_n")
    d.door("stairs_ne_1", e_gallery)
    d.door(e_gallery, "chapel_1")
    d.door("chapel_1", s_gallery)
    d.door(s_gallery, "stairs_sw_1")
    d.door("stairs_sw_1", w_gallery)
    d.door(w_gallery, "mews")

    # --- z 2 Â· the wall-walk circuit ---------------------------------------------------
    walk = 2.6
    d.room("walk_n", "North Wall-walk", 2, (run0, h - walk, run1, h),
           "battlements", "none")
    d.room("walk_s", "South Wall-walk", 2, (run0, -h, run1, -h + walk),
           "battlements", "none")
    d.room("walk_w", "West Wall-walk", 2, (-h, run0, -h + walk, run1),
           "battlements", "none")
    d.room("walk_e", "East Wall-walk", 2, (h - walk, run0, h, run1),
           "battlements", "none")
    d.room("stairs_ne_2", "Tower Top", 2, (h - tower, h - tower, h, h),
           "battlements", "none")
    d.room("stairs_sw_2", "Tower Top", 2, (-h, -h, -h + tower, -h + tower),
           "battlements", "none")
    d.room("top_se", "Tower Top", 2, (h - tower, -h, h, -h + tower),
           "battlements", "none")
    d.room("top_nw", "Tower Top", 2, (-h, h - tower, -h + tower, h),
           "battlements", "none")
    d.door("walk_n", "stairs_ne_2")
    d.door("walk_e", "stairs_ne_2")
    d.door("walk_e", "top_se")
    d.door("walk_s", "top_se")
    d.door("walk_s", "stairs_sw_2")
    d.door("walk_w", "stairs_sw_2")
    d.door("walk_w", "top_nw")
    d.door("walk_n", "top_nw")

    d.stairs.append(["stairs_ne_0", "stairs_ne_1"])
    d.stairs.append(["stairs_ne_1", "stairs_ne_2"])
    d.stairs.append(["stairs_sw_0", "stairs_sw_1"])
    d.stairs.append(["stairs_sw_1", "stairs_sw_2"])
    d.stairs.append(["chapel_0", "chapel_1"])
    # The service stair: kitchen straight up to the west gallery, so staff
    # circulate without crossing the court.
    d.stairs.append(["kitchen", w_gallery])

    # The fort's faith names its holy room (display only â€” room keys and
    # the 'sacred' style kind are untouched).
    if faith_id:
        try:
            from db import religion_catalog as _cat
            _chapel_name = _cat.castle_chapel_name(faith_id)
            if "chapel_0" in d.by_key:
                d.by_key["chapel_0"]["name"] = _chapel_name
            if "chapel_1" in d.by_key:
                d.by_key["chapel_1"]["name"] = f"{_chapel_name} Gallery"
        except Exception:
            pass

    # Quirks â€” renames and dressing that make this castle SOMEWHERE.
    if "haunted_tower" in style["quirks"]:
        d.by_key["armoury"]["name"] = "The Haunted Tower"
        d.by_key["mews"]["name"] = "The Haunted Tower Loft"
        d.by_key["top_nw"]["name"] = "The Haunted Tower Top"
    if "relic_chapel" in style["quirks"]:
        # Relics are a Christian devotion; the old gods hoard idols, and the
        # scriptural faiths keep their quiet rooms plain (fancy still rises).
        _grp = None
        try:
            from db import religion_catalog as _cat
            _grp = _cat.get(faith_id)["group"] if faith_id else "christian"
        except Exception:
            _grp = "christian"
        if _grp == "christian" or _grp is None:
            d.by_key["chapel_0"]["name"] = "Chapel of the Relic"
            d.by_key["chapel_1"]["name"] = "Relic Gallery"
        elif _grp == "pagan":
            d.by_key["chapel_0"]["name"] = "The Idol-Hoard"
            d.by_key["chapel_1"]["name"] = "Idol Gallery"
        d.by_key["chapel_0"]["fancy"] = 2

    # --- pallets & spill ------------------------------------------------------------
    for p in manifest.get("pallets", []):
        target = p["room_role"] if p["room_role"] in d.by_key else None
        if target is None:
            target = "kitchen" if p["room_role"] in ("kitchen", "buttery", "pantry") \
                else "great_hall"
        room = d.by_key.get(target) or d.by_key["great_hall"]
        room["beds"].append(["Straw Pallet", int(p["count"])])
        room["owner_cids"].extend(p["owners"])
    spilled_owners = []
    for req in ring_reqs:
        if req["kind"] != "guest_chamber":
            spilled_owners.extend(req["owners"])
    # a noble is never bedded in the dorm (castle_plan THE NOBLE SPILL)
    spilled_owners = house_spilled_nobles(d, spilled_owners, manifest)
    if spilled_owners:
        dorm_rooms = [r for r in d.rooms if r["kind"] == "servant_dorm"]
        target = dorm_rooms[0] if dorm_rooms else d.by_key["great_hall"]
        target["beds"].append(["Bunk Bed" if dorm_rooms else "Straw Pallet",
                               (len(spilled_owners) + 1) // 2 if dorm_rooms else len(spilled_owners)])
        target["owner_cids"].extend(spilled_owners)

    # courtyard dressing
    d.by_key["courtyard"]["fancy"] = 1

    massing = []
    for kind_, rect in (("range", (run0, ny1, run1, ny2)),
                        ("range", (run0, sy1, run1, sy2)),
                        ("range", (wx1, run0, wx2, run1)),
                        ("range", (ex1, run0, ex2, run1))):
        massing.append({"kind": kind_, "x1": rect[0], "y1": rect[1],
                        "x2": rect[2], "y2": rect[3], "h": 7.5, "roof": "gable"})
    tower_shape = "cyl" if style["tower_shape"] == "round" else "box"
    for rect in ((h - tower, h - tower, h, h), (-h, -h, -h + tower, -h + tower),
                 (h - tower, -h, h, -h + tower), (-h, h - tower, -h + tower, h)):
        massing.append({"kind": "tower", "x1": rect[0], "y1": rect[1],
                        "x2": rect[2], "y2": rect[3], "h": 11.0,
                        "roof": "merlons", "shape": tower_shape})
    massing.append({"kind": "gate", "x1": -2.0, "y1": -h, "x2": 2.0, "y2": -h + depth,
                    "h": 9.0, "roof": "merlons"})

    return {
        "version": PLAN_VERSION,
        "fort_id": fort_id,
        "seed": seed,
        "tier": tier,
        "arch_tier": arch_tier,
        "faith": faith_id,
        "width": s,
        "length": s,
        "grounds_size": max(GROUNDS_SIZE_BY_TIER[tier], s + 60.0),
        "court": court,
        "style": style,
        "massing": massing,
        "rooms": d.rooms,
        "doors": d.doors,
        "stairs": d.stairs,
        "entrance": {"room": "gate_passage", "x": 0.0, "y": -s / 2.0, "kind": "portal"},
    }


def _room_role(kind):
    return {
        "canopy_chamber": "family_chamber",
        "officer_chamber": "officer_chamber",
        "lodging_chamber": "lodging",
        "guest_chamber": "guest_chamber",
        "servant_dorm": "servant_dorm",
        "great_chamber": "solar",
        "war_room": "war_room",
        "council": "council",
    }.get(kind, "lodging")


def _shared_lodging_name(pair, names):
    """"Odo & Sigrid's Lodging" â€” the pair of retainers who sleep there."""
    firsts = []
    for rq in pair:
        owners = rq.get("owners") or []
        first = _first_name(names.get(owners[0], "")) if owners else ""
        if first:
            firsts.append(first)
    if len(firsts) >= 2:
        return f"{firsts[0]} & {firsts[1]}'s Lodging"
    if len(firsts) == 1:
        return f"{firsts[0]}'s Lodging"
    return "Retainers' Lodging"


def _chamber_name(req, names, themes, theme_i, seen=None):
    """``seen``: a set the caller keeps per plan; a label already used (two
    chaplains at tier 5 both labelled "The Castle Chaplain's Chamber") takes
    the owner's first name instead, or an ordinal."""
    label = req.get("label")
    if label:
        if seen is None or label not in seen:
            if seen is not None:
                seen.add(label)
            return label
        owners = req.get("owners", [])
        first = _first_name(names.get(owners[0], "")) if owners else ""
        alt = f"{first}'s Chamber" if first else f"The Second {label[4:] if label.startswith('The ') else label}"
        seen.add(alt)
        return alt
    if req["kind"] == "guest_chamber":
        theme = themes[theme_i[0] % len(themes)]
        theme_i[0] += 1
        return f"The {theme} Room"
    owners = req.get("owners", [])
    if owners:
        first = _first_name(names.get(owners[0], ""))
        if first:
            suffix = "Lodging" if req["kind"] == "lodging_chamber" else "Chamber"
            return f"{first}'s {suffix}"
    return {"lodging_chamber": "Lodging", "canopy_chamber": "Bedchamber",
            "officer_chamber": "Chamber", "servant_dorm": "Dormitory"}.get(
        req["kind"], "Chamber")


# ---- validation ---------------------------------------------------------------

def _plan_shape(r):
    """A room's plan-frame shapely polygon. Plain rooms are boxes; the castle
    grammar may add ``yaw``/``pivot`` (a rotated rect: an angled wing) or an
    explicit convex ``poly`` (a twelve-sided tower chamber). ``rect`` stays the
    room's LOCAL frame, which is what every furnisher and bed placer reads —
    emit rotates their output, so none of them changes."""
    from db.castle_grammar.geometry import shape_of
    return shape_of(r)


def validate_plan(plan):
    issues = []
    from shapely.geometry import box

    by_z = {}
    for r in plan["rooms"]:
        by_z.setdefault(r["z"], []).append(r)
        x1, y1, x2, y2 = r["rect"]
        if x2 - x1 < 1.2 or y2 - y1 < 1.2:
            issues.append(f"room {r['key']} too small ({x2 - x1:.1f}x{y2 - y1:.1f})")
        bx1, by1, bx2, by2 = _plan_shape(r).bounds
        if bx1 < -plan["width"] / 2 - 0.01 or bx2 > plan["width"] / 2 + 0.01 \
                or by1 < -plan["length"] / 2 - 0.01 or by2 > plan["length"] / 2 + 0.01:
            issues.append(f"room {r['key']} out of bounds")
    for z, rooms in by_z.items():
        shapes = [_plan_shape(r) for r in rooms]
        for i in range(len(rooms)):
            for j in range(i + 1, len(rooms)):
                inter = shapes[i].intersection(shapes[j]).area
                if inter > 0.05:
                    issues.append(f"overlap {rooms[i]['key']}/{rooms[j]['key']} z{z}")

    keys = {r["key"] for r in plan["rooms"]}
    z_of = {r["key"]: r["z"] for r in plan["rooms"]}
    adj = {k: set() for k in keys}
    for dd in plan["doors"]:
        # a door is in one wall of one storey; storeys join only by plan["stairs"]
        if dd["a"] in z_of and dd["b"] in z_of and z_of[dd["a"]] != z_of[dd["b"]]:
            issues.append(f"door {dd['a']}-{dd['b']} joins z{z_of[dd['a']]} to z{z_of[dd['b']]}")
        if dd["a"] in adj and dd["b"] in adj:
            adj[dd["a"]].add(dd["b"])
            adj[dd["b"]].add(dd["a"])
    for a, b in plan["stairs"]:
        if a in adj and b in adj:
            adj[a].add(b)
            adj[b].add(a)
    start = plan["entrance"]["room"]
    seen, frontier = set(), ([start] if start in keys else [])
    while frontier:
        k = frontier.pop()
        if k in seen:
            continue
        seen.add(k)
        frontier.extend(adj[k] - seen)
    unreachable = keys - seen
    if unreachable:
        issues.append(f"unreachable: {sorted(unreachable)[:6]}")

    for r in plan["rooms"]:
        cap = sum(BED_ASSET_CAPACITY.get(a, 1) * n for a, n in r["beds"])
        if len(r["owner_cids"]) > cap:
            issues.append(f"{r['key']}: {len(r['owner_cids'])} owners > capacity {cap}")

    ent = next((r for r in plan["rooms"] if r["key"] == plan["entrance"]["room"]), None)
    if not ent or ent["z"] != 0:
        issues.append("entrance room missing or not on z0")
    return issues


def choose_window_kind(room_kind: str, wall_class: str, z: int) -> str:
    """RETIRED as the window pass's chooser: db/castle_windows.py places every
    window and decides its kind by room, storey, facade and curtain. Kept for
    any caller, in the canonical vocabulary ('slit', 'square', 'single',
    'two_light', 'great' — the old arrow_slit / square_light / lancet /
    mullioned are gone): a slit on an outer wall at grade or below, else the
    kind castle_windows gives the room (castle_windows.base_kind)."""
    if (wall_class == "outer" and z <= 0) or room_kind == "battlements":
        return "slit"
    from db.castle_windows import base_kind
    return base_kind(room_kind)


# ---- interior emission ----------------------------------------------------------

def emit_interior(plan, new_nodes, new_edges, structure_id, local_x, local_y,
                  angle, elevation, parent_id, keep_ids=None):
    """Turn a CastlePlan into Room/Window/AssetPoint nodes and CONTAINS/
    CONNECTS_TO edges â€” the exact shapes _insert_nodes_edges persists and the
    client renders. Mirrors poi_generator's frame conventions.

    `keep_ids` (plan key -> room id): a keep re-emitted on a newer plan of the SAME layout
    (castle_grounds.upgrade_legacy_castles) gives each room back the id it had, so whatever
    names a room by id - a sitting on the calendar, a standing order, a sighting, a key cut
    for a door - still names it after the upgrade. A new room (a loft) mints its own."""
    import uuid
    from shapely import affinity
    from shapely.geometry import Point, box

    from db.poi_generator import room_style

    seed = plan["seed"]
    rng = random.Random(f"{structure_id}:castle_plan:{seed}")
    # THE SLEEPERS FIT (solve_plan runs it on every new plan, and
    # load_cached_plan on every plan cached before it, re-saving it): a plan
    # that reaches here unfitted by any other road is fitted now, so the beds
    # its rooms are written with are the beds its floors can stand — and the
    # same plan furniture_positions (the windows) reads.
    ensure_sleepers_fit(plan)

    def to_layout(px, py):
        p = affinity.translate(
            affinity.rotate(Point(px, py), angle, origin=(0, 0), use_radians=False),
            xoff=local_x, yoff=local_y)
        return [float(p.x), float(p.y)]

    def poly_of(rect):
        b = box(rect[0], rect[1], rect[2], rect[3])
        rotated = affinity.rotate(b, angle, origin=(0, 0), use_radians=False)
        return affinity.translate(rotated, xoff=local_x, yoff=local_y)

    def new_id():
        return f"loc_{uuid.uuid4()}"

    def _emit_add_asset(name, rx, ry, z, room_id, facing=None):
        pt = to_layout(rx, ry)
        node = {
            "id": new_id(), "name": name, "type": "AssetPoint",
            "x": local_x * 0.015, "y": local_y * 0.015, "elevation": elevation,
            "local_x": pt[0], "local_y": pt[1], "width": 0.0, "height": 0.0,
            "z_level": z, "polygon": json.dumps([]),
        }
        if facing is not None:
            th = math.radians(angle)
            fdx = facing[0] * math.cos(th) - facing[1] * math.sin(th)
            fdy = facing[0] * math.sin(th) + facing[1] * math.cos(th)
            node["blob"] = {"yaw": math.atan2(fdx, fdy)}
        new_nodes.append(node)
        new_edges.append({"type": "CONTAINS", "from": room_id, "to": node["id"]})
        return node["id"]

    add_asset = _emit_add_asset

    # THE WINDOWS are db/castle_windows.py's — the ONE list every view of the
    # castle draws (the storey views from these nodes, the massing views from
    # the list world_api serves). Each is written exactly as it always was: its
    # plan-frame quad rotated and translated into the layout frame, room by
    # room right after its room's node.
    from db.castle_windows import compute_windows, layout_window
    windows_by_room = {}
    for win in compute_windows(plan):
        windows_by_room.setdefault(win["room_index"], []).append(win)

    def add_window(win):
        ring, cx_w, cy_w = layout_window(win, angle, local_x, local_y)
        node = {
            "id": new_id(), "name": "Window", "type": "Window",
            "x": local_x * 0.015, "y": local_y * 0.015, "elevation": elevation,
            "local_x": cx_w, "local_y": cy_w,
            "width": 0.0, "height": 0.0, "z_level": win["z"],
            "polygon": json.dumps([ring]),
            "blob": json.dumps({"kind": win["kind"]}),
        }
        new_nodes.append(node)
        new_edges.append({"type": "CONTAINS", "from": structure_id, "to": node["id"]})

    # Doorway points in the plan frame: windows and furniture keep clear â€”
    # a pane floating in a door gap and a bed against a door were the two
    # ugliest artefacts of plan v8.
    # (The windows' keep-clear is castle_windows' own, the same radii.)
    door_pts_by_room = _door_points_by_room(plan)

    room_ids = {}
    from db.castle_grammar import geometry as _geo

    def layout_shape(r):
        rotated = affinity.rotate(_plan_shape(r), angle, origin=(0, 0), use_radians=False)
        return affinity.translate(rotated, xoff=local_x, yoff=local_y)

    _emit_faith = _plan_faith(plan)
    _emit_chapel_nm = None
    if _emit_faith:
        try:
            from db import religion_catalog as _cat_e
            _emit_chapel_nm = _cat_e.castle_chapel_name(_emit_faith)
        except Exception:
            _emit_chapel_nm = None

    for ri, r in enumerate(plan["rooms"]):
        poly = layout_shape(r) if _geo.has_shape(r) else poly_of(r["rect"])
        rname = r["name"] or "Chamber"
        if r.get("kind") == "chapel" and rname == "Chapel" and _emit_chapel_nm:
            rname = _emit_chapel_nm
        style = room_style(rname, "Keep", r["z"])
        rid = (keep_ids or {}).get(r["key"]) or new_id()
        room_ids[r["key"]] = rid
        blob = {
            "style": style,
            "room_role": r["kind"],
            "plan_key": r["key"],
            "privacy": r["privacy"],
        }
        if r["owner_cids"]:
            blob["owner_cids"] = r["owner_cids"]
        if r["reserved"]:
            blob["reserved"] = True
        if r.get("passage"):
            # THE GAOL PASSAGE (the cell block): the lighting model reads it
            # as the windowless passage it is (light_state: `light_role` wins
            # over room_role there and nowhere else), so the gaoler's torch
            # burns while the house is up and as the watch light by night. A
            # gaol built before the cell block has no stamp: class none, dark.
            blob["light_role"] = "mural_passage"
        if r["kind"] == "stairs":
            rw = abs(r["rect"][2] - r["rect"][0])
            rl = abs(r["rect"][3] - r["rect"][1])
            # An archetype may DECLARE the kind: a poly stair is guessed
            # spiral here because most are turret cells, but a wedge of a
            # corner drum cut four metres deep is a real straight flight and
            # only the archetype that cut it knows that.
            declared = r.get("stair_kind")
            if declared in ("spiral", "straight"):
                blob["stair_kind"] = declared
            else:
                is_spiral = (_geo.has_shape(r) or "poly" in r or "yaw" in r
                             or min(rw, rl) <= 3.4)
                blob["stair_kind"] = "spiral" if is_spiral else "straight"
        new_nodes.append({
            "id": rid, "name": rname, "type": "Room",
            "x": local_x * 0.015, "y": local_y * 0.015, "elevation": elevation,
            "local_x": float(poly.centroid.x), "local_y": float(poly.centroid.y),
            "width": 0.0, "height": 0.0, "z_level": r["z"],
            "polygon": json.dumps([list(poly.exterior.coords)]),
            "blob": blob,
        })
        new_edges.append({"type": "CONTAINS", "from": structure_id, "to": rid})

        # Its windows (db/castle_windows.py), right after it as always.
        for win in windows_by_room.get(ri, ()):
            add_window(win)

    # Doors (+ the gaol gate seated in its doorway).
    # The grammar can list one doorway twice (a tower chamber and its gallery,
    # stamped from both sides): 22 same-direction CONNECTS_TO pairs on a
    # castle-grammar keep (e-a-t, 10-03), every one a door the building
    # payload sent twice. One door per room pair per doorway.
    _doors_seen = set()
    for dd in plan["doors"]:
        a, b = room_ids.get(dd["a"]), room_ids.get(dd["b"])
        if not a or not b:
            continue
        path = json.dumps([to_layout(dd["x"], dd["y"])])
        _dkey = (frozenset((a, b)), path)
        if _dkey in _doors_seen:
            continue
        _doors_seen.add(_dkey)
        # The grammar's finish stamps small/normal/grand/portal; the legacy
        # solvers still mint _Draft.door's default "door", which is "normal".
        dkind = dd.get("kind") or "normal"
        if dkind == "door":
            dkind = "normal"
        new_edges.append({"type": "CONNECTS_TO", "from": a, "to": b,
                          "locked": dd["locked"], "lock_dc": dd["lock_dc"], "path": path,
                          "kind": dkind})
        new_edges.append({"type": "CONNECTS_TO", "from": b, "to": a,
                          "locked": False, "lock_dc": 0, "path": path,
                          "kind": dkind})
        if dd["kind"] == "gate":
            ra = next(r for r in plan["rooms"] if r["key"] == dd["b"])
            rx1, ry1, rx2, ry2 = ra["rect"]
            wall_dir = (0.0, 1.0) if abs(dd["x"] - rx1) < 0.05 or abs(dd["x"] - rx2) < 0.05 \
                else (1.0, 0.0)
            add_asset("Prison Cell Door", dd["x"], dd["y"], ra["z"], b,
                      facing=(wall_dir[1], -wall_dir[0]))

    for a, b in plan["stairs"]:
        ka, kb = room_ids.get(a), room_ids.get(b)
        if not ka or not kb:
            continue
        new_edges.append({"type": "CONNECTS_TO", "from": ka, "to": kb,
                          "locked": False, "lock_dc": 0, "path": None, "kind": "normal"})
        new_edges.append({"type": "CONNECTS_TO", "from": kb, "to": ka,
                          "locked": False, "lock_dc": 0, "path": None, "kind": "normal"})

    # The front door: parent â†” great hall at the plan's entrance point.
    ent = plan["entrance"]
    ent_rid = room_ids[ent["room"]]
    ent_path = json.dumps([to_layout(ent["x"], ent["y"])])
    new_edges.append({"type": "CONNECTS_TO", "from": parent_id, "to": ent_rid,
                      "locked": False, "lock_dc": 0, "path": ent_path,
                      "kind": "portal"})
    new_edges.append({"type": "CONNECTS_TO", "from": ent_rid, "to": parent_id,
                      "locked": False, "lock_dc": 0, "path": ent_path,
                      "kind": "portal"})

    # Furnishings: _furnish_rooms (the one pass; furniture_positions runs it
    # too, to tell the windows what stands against their walls). The windows
    # go in so a wall-hung light is never hung across one.
    win_by_key = {}
    for ri_, ws_ in windows_by_room.items():
        win_by_key[plan["rooms"][ri_]["key"]] = [
            (float(w_["x"]), float(w_["y"]), float(w_.get("w") or 0.0) / 2.0) for w_ in ws_]
    _furnish_rooms(plan, lambda k: room_ids[k], door_pts_by_room, _emit_add_asset, rng,
                   windows=win_by_key)


def _door_points_by_room(plan):
    """{plan key: [(x, y, clear_r)]} — every doorway of the plan, the
    entrance included, in the plan frame, at its own door's clear radius:
    what the furnishers keep clear of (emit_interior, furniture_positions)."""
    ent_clear_r = doors.clear_r(plan["entrance"].get("kind", "portal"))
    door_pts_by_room = {}
    for dd in plan["doors"]:
        cr = doors.clear_r(dd.get("kind", "normal"))
        for kk in (dd["a"], dd["b"]):
            door_pts_by_room.setdefault(kk, []).append((dd["x"], dd["y"], cr))
    door_pts_by_room.setdefault(plan["entrance"]["room"], []).append(
        (plan["entrance"]["x"], plan["entrance"]["y"], ent_clear_r))
    return door_pts_by_room


# A doorway's keep-out runs this far either side of the opening itself.
DOOR_KEEPOUT_MARGIN = 0.3
# ... and, from a gaol cell's grille, only this deep into the cell.
CELL_GRILLE_CLEAR = 0.45


def _point_in_poly(x, y, pts):
    inside_ = False
    n = len(pts)
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        if (ay > y) != (by > y):
            xc = ax + (y - ay) * (bx - ax) / (by - ay)
            if x < xc:
                inside_ = not inside_
    return inside_


def _room_outline(r):
    """The room's outline in the PLAN frame as a list of points."""
    from db.castle_grammar import geometry as _geo
    if r.get("poly"):
        return [(float(p[0]), float(p[1])) for p in r["poly"]]
    x1, y1, x2, y2 = (float(v) for v in r["rect"])
    return [_geo.local_to_plan(r, px, py) for px, py in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))]


def _inward_normal(r, x, y):
    """The unit normal, in the plan frame, of the room's wall nearest door
    point (x, y), pointing INTO room r."""
    pts = _room_outline(r)
    best = None
    for i in range(len(pts)):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % len(pts)]
        vx, vy = bx - ax, by - ay
        L2 = vx * vx + vy * vy
        if L2 < 1e-9:
            continue
        t = max(0.0, min(1.0, ((x - ax) * vx + (y - ay) * vy) / L2))
        d = math.hypot(ax + vx * t - x, ay + vy * t - y)
        if best is None or d < best[0]:
            L = math.sqrt(L2)
            best = (d, vx / L, vy / L)
    if best is None:
        return 0.0, 1.0
    _, tx, ty = best
    for nx, ny in ((-ty, tx), (ty, -tx)):
        if _point_in_poly(x + nx * 0.05, y + ny * 0.05, pts):
            return nx, ny
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    nx, ny = -ty, tx
    if nx * (cx - x) + ny * (cy - y) < 0:
        nx, ny = -nx, -ny
    return nx, ny


def _door_keepouts_by_room(plan):
    """{plan key: [(x, y, nx, ny, half_w, clear_r)]} — every doorway of the
    plan, the entrance included, in the PLAN frame, once for each room it
    opens into, with that room's inward normal: what a doorway keeps clear
    of furniture is a RECTANGLE (the opening plus DOOR_KEEPOUT_MARGIN a side,
    the door's own clear radius deep) on that room's side of the wall.

    (_door_points_by_room keeps its (x, y, clear_r) points for the lights,
    the cell and gaol layouts and the probes that unpack them.)"""
    rooms = {r["key"]: r for r in plan["rooms"]}
    out = {}

    def one(key, x, y, kind):
        r = rooms.get(key)
        if r is None:
            return
        nx, ny = _inward_normal(r, float(x), float(y))
        out.setdefault(key, []).append(
            (float(x), float(y), nx, ny, doors.half_w(kind) + DOOR_KEEPOUT_MARGIN,
             doors.clear_r(kind)))

    for dd in plan["doors"]:
        kind = dd.get("kind", "normal")
        for kk in (dd["a"], dd["b"]):
            one(kk, dd["x"], dd["y"], kind)
            r = rooms.get(kk)
            if r is not None and r["kind"] == "cell" and out.get(kk):
                # A gaol CELL is a 2 x 2.5 m lock-up behind its grille: the
                # grille's full clear radius would cover the whole cell and
                # leave the prisoner no straw. Inside a cell the grille keeps
                # only a step's depth clear.
                x_, y_, nx_, ny_, hw_, cr_ = out[kk][-1]
                out[kk][-1] = (x_, y_, nx_, ny_, hw_, min(cr_, CELL_GRILLE_CLEAR))
    ent = plan["entrance"]
    one(ent["room"], ent["x"], ent["y"], ent.get("kind", "portal"))
    return out


def _local_keepouts(r, rect, keepouts):
    """A room's doorway keep-outs as Shapes in the frame its furnishers work
    in: turned back by the room's yaw about its pivot (a turned wing), and —
    for a POLY room (a round or octagonal drum), whose furnishing rect is the
    box inscribed in it while its doors sit out on the polygon's facets —
    reaching from the facet all the way into that box and the door's clear
    radius beyond, or the keep-out would never touch the box at all."""
    out = []
    yaw = float(r.get("yaw", 0.0) or 0.0)
    if abs(yaw) > 1e-9:
        pvx, pvy = r.get("pivot") or ((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)
        th = math.radians(-yaw)
        c, s = math.cos(th), math.sin(th)
    x1, y1, x2, y2 = (float(v) for v in rect)
    for x, y, nx, ny, hw, cr in keepouts:
        if abs(yaw) > 1e-9:
            x, y = (pvx + (x - pvx) * c - (y - pvy) * s, pvy + (x - pvx) * s + (y - pvy) * c)
            nx, ny = nx * c - ny * s, nx * s + ny * c
        depth = cr
        if r.get("poly"):
            # how far along the normal the door point is from the box
            if not (x1 - 0.05 <= x <= x2 + 0.05 and y1 - 0.05 <= y <= y2 + 0.05):
                tmin, tmax = 0.0, float("inf")
                for p, d, lo, hi in ((x, nx, x1, x2), (y, ny, y1, y2)):
                    if abs(d) < 1e-9:
                        if not (lo <= p <= hi):
                            tmin, tmax = 1.0, 0.0
                    else:
                        ta, tb = (lo - p) / d, (hi - p) / d
                        tmin, tmax = max(tmin, min(ta, tb)), min(tmax, max(ta, tb))
                if tmin <= tmax:
                    gap = tmin
                else:
                    gap = math.hypot(max(x1 - x, 0.0, x - x2), max(y1 - y, 0.0, y - y2))
                depth = cr + gap
        out.append(keepout_box(x, y, nx, ny, hw, depth,
                               opening_hw=hw - DOOR_KEEPOUT_MARGIN))
    return out


def _local_door_points(r, rect, pts):
    """(x, y, clear_r) door points in the plan frame, turned back by room r's
    yaw about its pivot into the frame its furnishers work in."""
    yaw_ = float(r.get("yaw", 0.0) or 0.0)
    if abs(yaw_) <= 1e-9:
        return list(pts)
    pvx, pvy = r.get("pivot") or ((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)
    th_ = math.radians(-yaw_)
    c, s = math.cos(th_), math.sin(th_)
    return [(pvx + (dx - pvx) * c - (dy - pvy) * s, pvy + (dx - pvx) * s + (dy - pvy) * c, cr)
            for dx, dy, cr in pts]


# Rooms whose own furniture is laid before the beds (pallets, bunks) they also
# carry: workrooms, where the work has the floor by day (_furnish_rooms).
FIXED_FIRST_KINDS = frozenset({"kitchen", "great_hall", "servants_hall", "stables",
                               "kennels"})


# A measurement hook (castle_placement_audit): when a list, every piece shed
# from its group records (room key, name, gap to its group) here.
SHED_LOG = None


def furniture_positions(plan):
    """Where emit_interior stands every piece of furniture, from the plan
    alone: [{name, x, y, z, room (plan key), facing (x, y) | None}] in the
    PLAN frame, room by room in emit_interior's own order — the very pass
    (_furnish_rooms) with no database, no ids and no layout transform.

    PURE and deterministic, no rng: emit_interior's rng stream is seeded by
    the structure id, which the plan does not hold; here every draw is the
    middle of its range (_MidDraws). Only the pieces that draw on it can
    stand elsewhere in a world than here: a lodging's chest and stool
    (chamber_decor) and a cellar's crate stack — none of them rises above a
    window's sill.
    (db/castle_windows.py reads this to leave a window out where a bed, a
    wardrobe, a shelf or a hearth stands against its wall.)
    The light fittings are listed too, but where they would stand with no
    window to keep clear of: the windows are computed FROM this pass, so only
    emit_interior, which has them, can hand them to it — none of those names
    is a piece the windows look at."""
    out = []

    def emit(name, x, y, z, room_id, facing=None):
        out.append({"name": name, "x": float(x), "y": float(y), "z": z, "room": room_id,
                    "facing": (float(facing[0]), float(facing[1])) if facing is not None else None})
        return None

    # The plan emit_interior furnishes is the FITTED plan (THE SLEEPERS FIT):
    # an unfitted one handed here (a sweep reading cached JSON) is fitted in
    # place first, or the windows would be cut round beds that never stand.
    ensure_sleepers_fit(plan)
    _furnish_rooms(plan, lambda k: k, _door_points_by_room(plan), emit, _MidDraws())
    return out


class _MidDraws:
    """An rng stand-in for furniture_positions: every draw the middle of its
    range (uniform), the first choice (choice), a coin at 0.5 (random)."""

    def uniform(self, a, b):
        return (a + b) / 2.0

    def choice(self, seq):
        return seq[0]

    def random(self):
        return 0.5

    def randint(self, a, b):
        return (a + b) // 2


def _furnish_rooms(plan, rid_of, door_pts_by_room, emit, rng, windows=None,
                   only=None, lights=True, _classes=None):
    """Furnish every room of the plan: each piece through `emit(name, x, y,
    z, room_id, facing=None)` in the PLAN frame, `rid_of(plan key)` the room
    id it is emitted into, `door_pts_by_room` the plan-frame doorways as
    (x, y, clear_r) by plan key, `rng` emit_interior's own stream (only a
    lodging's chest and stool and a cellar's crate stack draw on it).

    emit_interior's furnishing, moved here verbatim so furniture_positions
    can run the very same pass with no database and no ids.

    Furnishings. Each room is furnished inside its walls' INNER faces
    (_furnish_rect): a tall castle's outer and court walls stand centred on
    the outline, half their thickness inside the room.

    THE LIGHTS (`lights`, the room-lighting epic): after each room's own
    furniture, the fittings it is owed (_furnish_lights; the outdoor places'
    from outdoor_light_spots), and a Candle Stand the furnishers stand is
    named for the castle's wealth (_light_variant). Geometry only — not one
    draw on `rng` — so every piece a room had before stands exactly where it
    stood; `lights=False` is the furnishing as it was before the epic.
    `windows` {plan key: [(x, y, half width)]} (emit_interior's own, which
    compute_windows derives from THIS pass and so cannot feed it back) keeps
    a wall fitting off an opening; without them a fitting may stand where a
    window will be. `only`: furnish just these plan keys. `_classes`: the
    plan's keep_dims._Classes when the caller already built it."""
    from db.castle_grammar import geometry as _geo

    w, length = plan["width"], plan["length"]
    wall_classes = _classes
    if wall_classes is None:
        try:
            from db.keep_dims import _Classes
            wall_classes = _Classes(plan)
        except Exception:
            wall_classes = None
    wealth = plan_wealth(plan)
    outdoor = {}
    if lights:
        try:
            for sp in outdoor_light_spots(plan, wealth, _classes=wall_classes):
                if sp["added"]:
                    outdoor.setdefault(sp["room_key"], []).append(sp)
        except Exception as exc:
            print(f"[castle_plan] outdoor lights skipped: {exc!r}")
            outdoor = {}
    plan_faith = _plan_faith(plan)
    faith_grp = _faith_group(plan_faith)
    raw_emit = emit
    keepouts_by_room = _door_keepouts_by_room(plan)
    _room_kinds = {rm.get("kind") for rm in (plan.get("rooms") or ())}
    _fb_laundry_key = None
    if "laundry" not in _room_kinds:
        _sorted_rooms = sorted(plan.get("rooms") or (), key=lambda rm: rm["key"])
        _fb_laundry_key = (
            next((rm["key"] for rm in _sorted_rooms if rm.get("kind") == "well_chamber"), None)
            or next((rm["key"] for rm in _sorted_rooms if rm.get("kind") == "kitchen"), None)
        )
    for r in plan["rooms"]:
        if only is not None and r["key"] not in only:
            continue
        rid = rid_of(r["key"])
        z = r["z"]
        rect = _furnish_rect(r, r["rect"], wall_classes)
        # Every piece this room is given, in the PLAN frame, as (name, x, y,
        # facing): what its light fittings keep clear of. A Candle Stand takes
        # the castle's wealth on its way out (a lord's chamber a candelabrum,
        # a poor keep's rooms a rushlight). Bound to THIS room and to the raw
        # emitter by default arguments — a closure over a loop variable is the
        # shaped-room bug described below.
        placed = []

        def emit_rec(name, x, y, z_, room_id, facing=None, _raw=raw_emit, _r=r,
                     _placed=placed):
            if lights:
                name = _light_variant(name, _r, wealth)
            _placed.append((name, float(x), float(y),
                            None if facing is None else (float(facing[0]), float(facing[1]))))
            return _raw(name, x, y, z_, room_id, facing=facing)
        kind = r["kind"]
        # (x, y, clear_r) triples: the CLEAR RADIUS is the door's own (small
        # 1.0 ... portal 2.5). Dropping it here and letting every furnisher
        # use one blanket radius is what stood a dorm's cots across its
        # doorways and a hall's hearth in a corner door.
        room_doors = list(door_pts_by_room.get(r["key"], ()))
        if _geo.has_shape(r):
            # Furnishers work in the room's LOCAL rect; rotate their output
            # (and facings) into the plan frame here, so no furnisher changes.
            _r = r
            # The RAW emitter, never whatever `add_asset` happens to hold: it
            # holds the PREVIOUS room's wrapper when two shaped rooms follow
            # one another, and the point was then rotated twice — a wardrobe's
            # shelf landed in the doorway of the passage next door, which is
            # why the door-clear test could pass and the asset still sit in a
            # door. Only the `else` arm below ever reset it.
            _base_add = emit_rec

            def add_asset(name, rx, ry, z_, room_id, facing=None, _r=_r, _base=_base_add):
                px_, py_ = _geo.local_to_plan(_r, rx, ry)
                f = _geo.rotate_vec(_r, facing[0], facing[1]) if facing is not None else None
                return _base(name, px_, py_, z_, room_id, facing=f)
            # door points are in the plan frame; furnishers avoid them in the
            # local frame, so bring them back
            room_doors = _local_door_points(r, rect, room_doors)
        else:
            add_asset = emit_rec
        # THE ROOM'S ONE LEDGER (room_catalog.Fitter, THE FOOTPRINT LAW): its
        # doorways' keep-outs in the furnishers' frame and every piece laid
        # so far. The beds, cradles and the solar's map table (_lay_chamber:
        # the master's bed, the table and the cradles claim their floor
        # before the other beds), the fixed furnishing and the chamber's
        # decor all fit against it IN THAT ORDER, so a chest is never laid on
        # a bed and a bed never across a door.
        fit = Fitter(rect, _local_keepouts(r, r["rect"], keepouts_by_room.get(r["key"], ())))
        fit.label = r["key"]
        fit.shed = SHED_LOG
        # A WORKROOM's own furniture goes in before the pallets its workers
        # sleep on (a kitchen's oven and table, a hall's dais and trestles, a
        # guard room's table): the room is for its work by day and the straw
        # is laid where the work leaves floor. A bedroom's beds go first.
        fixed_first = kind in FIXED_FIRST_KINDS
        if fixed_first:
            _furnish_fixed(kind, r, rect, z, rid, w, length, rng, add_asset,
                           faith_id=plan_faith, avoid=room_doors,
                           quiet=only is not None, fit=fit)
        # The beds, the cradles and the solar's map table (_lay_chamber), laid
        # into the ledger together and EMITTED in the order they always were:
        # the beds, the cradles, then the table.
        # Cradles: a babe in arms is LAID in one, she does not sleep in a bed.
        # Emitted from the manifest's cradle count, never from r["beds"] — the
        # bed tables must stay free of "Cradle" or an adult would be dealt one
        # (sleep_assign's round-robin has no age filter) and the bed-shortfall
        # maths would count a cradle as a place to sleep.
        # The lord's map table — journeys are planned here (travel epic; the
        # trip planner opens from it, so the solar must never lose it). It
        # stands in the middle of the solar unless a doorway or a bed reaches
        # the middle, and then only as far aside as that requires; a solar
        # whose floor has no room for it at all takes it against a wall.
        # (No rng draw in any of the three: moving them ahead of the fixed
        # furnishing and the decor moves no draw on `rng`.)
        _beds, _crs, _mt = _lay_chamber(r, rect, fit, room_doors)
        for asset, rx, ry, facing in _beds:
            add_asset(asset, rx, ry, z, rid, facing=facing)
        for crx, cry, cfacing in _crs:
            add_asset("Cradle", crx, cry, z, rid, facing=cfacing)
        if _mt is not None:
            add_asset("Map Table", _mt[0], _mt[1], z, rid, facing=_mt[2])
        if not fixed_first:
            _furnish_fixed(kind, r, rect, z, rid, w, length, rng, add_asset,
                           faith_id=plan_faith, avoid=room_doors,
                           quiet=only is not None, fit=fit)
        if kind in ("family_chamber", "officer_chamber", "lodging", "guest_chamber",
                    "servant_dorm"):
            deco_kind = {"family_chamber": "canopy_chamber",
                         "officer_chamber": "officer_chamber",
                         "lodging": "lodging_chamber",
                         "guest_chamber": "guest_chamber",
                         "servant_dorm": "servant_dorm"}[kind]
            if r["key"] == "solar":
                deco_kind = "lord_chamber"
            # Enfilade chambers chain through their side walls â€” decor keeps
            # to the outer wall there.
            deco_sides = (r["outer"],) if r.get("enfilade") else ("W", "E")
            for asset, rx, ry, facing in chamber_decor(
                    deco_kind, rect, r["fancy"], rng, sides=deco_sides,
                    avoid=room_doors, fit=fit):
                add_asset(asset, rx, ry, z, rid, facing=facing)
        # THE ROLLS ARE PUT AWAY (room_catalog.rack_spot): a room laying two
        # or more straw pallets stands a Roll Rack for them by day, the
        # room's LAST claim (no rng draw: nothing laid before it moves).
        # More rolls than one rack holds stand a second (racks_wanted).
        _n_pallets = sum(1 for s in fit.placed if s.name == "Straw Pallet" and s.r is None)
        for _i in range(racks_wanted(_n_pallets)):
            _rack = rack_spot(fit)
            if _rack is None:
                break
            fit.add(ROLL_RACK, *_rack)
            add_asset(ROLL_RACK, _rack[0], _rack[1], z, rid, facing=_rack[2])
        # Fallback laundry station props (Phase C): keeps lacking a dedicated laundry room
        # stand a Wash Tub + Basket in well_chamber (or kitchen if no well_chamber) — and a
        # Basket in bathhouse — without altering room geometry or RNG streams.
        _extra_laundry = (
            (("Wash Tub", "E", 0.3), ("Basket", "E", 0.7)) if _fb_laundry_key and r["key"] == _fb_laundry_key
            else ((("Basket", "E", 0.35),) if ("laundry" not in _room_kinds and kind == "bathhouse") else ())
        )
        for _la, _lside, _lt in _extra_laundry:
            _lx, _ly, _lf, _lok = fit.wall_spot(_la, wall_order(_lside), _lt)
            if _lok:
                fit.add(_la, _lx, _ly, _lf)
                add_asset(_la, _lx, _ly, z, rid, facing=_lf)
        if "treasury" not in _room_kinds and kind == "counting":
            _wx, _wy, _wf, _wok = fit.wall_spot("Watch Post", wall_order("S"), 0.5)
            if _wok:
                fit.add("Watch Post", _wx, _wy, _wf)
                add_asset("Watch Post", _wx, _wy, z, rid, facing=_wf)
        if (fit.skipped or fit.trimmed) and only is None:
            # (`only`: a second run of a room already furnished and reported —
            # outdoor_light_spots reads a court's or a walk's furniture this way.)
            # A room so small, or so full of doors, that something had nowhere to
            # stand clear, or stood as a smaller set. Named, because a plan that
            # loses its hearth or shortens its council board should say so
            # rather than quietly differ.
            bits = []
            if fit.skipped:
                bits.append("nowhere clear for " + ", ".join(sorted(set(fit.skipped))))
            if fit.trimmed:
                bits.append("reduced: " + ", ".join(sorted(set(fit.trimmed))))
            print(f"[castle_plan] {r.get('key')} ({kind}): " + "; ".join(bits))
        if not lights:
            continue
        # THE LIGHTS, last, in the PLAN frame through the raw emitter (they
        # are placed on the room's true outline, never its furnishing rect).
        if kind in OUTDOOR_LIGHT_ROLES:
            for sp in outdoor.get(r["key"], ()):
                emit_rec(sp["name"], sp["x"], sp["y"], z, rid, facing=sp["facing"])
            continue
        try:
            lr = _LitRoom(r, wall_classes, door_pts_by_room.get(r["key"], ()),
                          (windows or {}).get(r["key"]))
            for name, fx_, fy_, facing in _furnish_lights(r, lr, placed, wealth, faith_grp):
                emit_rec(name, fx_, fy_, z, rid, facing=facing)
        except Exception as exc:
            print(f"[castle_plan] {r.get('key')} ({kind}): lights skipped ({exc!r})")


def _furnish_rect(r, rect, classes):
    """The rect a room is furnished in: its own numbers, carrying on each side
    how much further inside the room that side's wall stands than the depth
    every furnisher's WALL_CLEAR was measured against (room_catalog.WallRect,
    room_catalog.wall_inset).

    The storey views stand a tall castle's outer and court walls CENTRED on
    the room's outline (db/keep_dims.py THE SHELL'S FACES, render/castleDress
    CASTLE_WALL), so such a wall's inner face stands half its thickness inside
    the room — 0.5 m for an outer wall, 0.3 for a court or a turret's — where
    every wall's used to stand 0.17 in. A bed laid WALL_CLEAR + its half-depth
    off that outline stood a third of a metre in the stone. Each side of the
    furnishers' rect (N = y2, S = y1, W = x1, E = x2, in the room's own frame)
    is sampled every quarter metre and classified as the storey views classify
    it (keep_dims._Classes: open air, a court, another room, probed
    CLASS_PROBE out); the side's inset is the most any sample needs.

    THE RECT'S NUMBERS DO NOT CHANGE: every count and every spacing a room is
    furnished by (a hall's tables and rows, a council's board, a stable's
    stalls) is read off the room as it always was — shrinking the rect itself
    cost the halls a row of tables. Only what is laid AGAINST a wall moves
    (room_catalog._wall_spot, shift_group's bound, and the few pieces
    _furnish_fixed lays a fixed step off a wall). A partition, and a room with
    no castle walls, moves nothing. `classes` None: no insets."""
    from db.room_catalog import WallRect, wall_inset
    if classes is None:
        return WallRect(rect)
    from db import keep_dims as kd
    from db.castle_grammar import geometry as _geo
    if kd._room_kind(r) in ("plaza", "courtyard"):
        return WallRect(rect)     # an open court draws no walls
    try:
        turret = kd.is_turret_room(r)
    except Exception:
        turret = False
    shaped = _geo.has_shape(r)
    x1, y1, x2, y2 = rect
    sides = {"N": ((x1, y2), (x2, y2), (0.0, 1.0)), "S": ((x1, y1), (x2, y1), (0.0, -1.0)),
             "W": ((x1, y1), (x1, y2), (-1.0, 0.0)), "E": ((x2, y1), (x2, y2), (1.0, 0.0))}
    extra = {}
    for side, ((ax, ay), (bx, by), (nx, ny)) in sides.items():
        n = max(2, int(math.ceil(math.hypot(bx - ax, by - ay) / 0.25)))
        xs, ys = [], []
        for k in range(n):
            t = (k + 0.5) / n
            px, py = ax + (bx - ax) * t + nx * kd.CLASS_PROBE, ay + (by - ay) * t + ny * kd.CLASS_PROBE
            if shaped:
                px, py = _geo.local_to_plan(r, px, py)
            xs.append(px)
            ys.append(py)
        try:
            cls = {int(c) for c in classes.at(xs, ys, r.get("z", 0))}
        except Exception:
            cls = set()
        extra[side] = max((wall_inset(c, turret) for c in cls), default=0.0)
    # A room too narrow to hold both insets keeps what fits between them (the
    # client's de-clip has the last word on anything left touching a wall).
    for a, b, span in (("W", "E", x2 - x1), ("S", "N", y2 - y1)):
        room_for = max(0.0, span - 1.0)
        if extra[a] + extra[b] > room_for:
            k = room_for / (extra[a] + extra[b])
            extra[a] *= k
            extra[b] *= k
    return WallRect(rect, extra)


def _furnish_fixed(kind, r, rect, z, rid, w, length, rng, add_asset,
                   faith_id=None, avoid=(), quiet=False, fit=None):
    """The non-chamber rooms: halls, services, undercroft, chapel, walls.

    `avoid` carries the room's doorways as (x, y, clear_r) in the SAME frame
    as `rect` (a few layouts read which wall a door is on from it); `fit` is
    the room's room_catalog.Fitter — its doorway KEEP-OUTS and every piece
    already laid in the room — and every piece here is its whole FOOTPRINT
    tested against it: wall-placed pieces through `snug`, free-standing
    groups through `place` (THE FOOTPRINT LAW, room_catalog). Pass 4 made
    doors off-centre (assemble.finish seats them at 0.5, margin/span or
    1 - margin/span), so a wall pick that used to be safe can land in one —
    a great hall's hearth was standing in a corner door.

    **A room whose doors and walls leave its furniture alone is furnished
    exactly as its formula says.** The fitting is a correction applied on
    top, computed from THIS room's rect and keep-outs, taking the smallest
    change that clears them, in this order: a rigid shift of the group; then
    (only where the shape allows it) an end-for-end flip or the council's
    symmetric shortening; then a SMALLER SET for the role (fewer side seats,
    fewer trestles); then the piece is dropped and named. A piece is never
    dealt to whatever free spot the room has left — a piece shed from its
    group stands beside that group or not at all. No new fixed offset assumes
    where a door is, because on every seed it is somewhere else. The room's
    one line of what it could not hold is printed by _furnish_rooms."""
    x1, y1, x2, y2 = rect
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    rw, rl = x2 - x1, y2 - y1
    # The few pieces laid a FIXED step off a wall (a hall's dais and banners,
    # a chapel's altar, a walk's banner) step further in where that wall
    # stands further in (castle_plan._furnish_rect): `_end` for the pieces
    # anchored to a short end, which may flip end for end.
    _end = max(side_inset(rect, "S"), side_inset(rect, "N"))
    avoid = list(avoid)
    if fit is None:
        fit = Fitter(rect, keepouts_from_avoid(avoid))
    _skipped = fit.skipped
    _trimmed = fit.trimmed
    # The room's own long axis — the direction a group slides first, because a
    # room is longer that way and a slide down it disturbs least.
    _long_axis = "x" if rw >= rl else "y"

    def put(asset, px, py, fc=None):
        """Lay one piece: into the room's ledger, then out to the emitter."""
        s = fit.add(asset, px, py, fc)
        add_asset(asset, px, py, z, rid, facing=fc)
        return s

    def group_offset(*items, **kw):
        """The offset `place` would move this group by, without emitting it —
        for the rooms whose pieces must keep the ORDER they go in (a group call
        would emit them together and reshuffle the room's node order), and for
        deciding whether a room needs changing at all: an offset of exactly
        (0, 0) means the arrangement already fits as the formula lays it."""
        axis = kw.get("axis") or _long_axis
        return fit.shift([it for it in items if it], axis=axis)

    def place(*items, **kw):
        """Emit a group of free-standing pieces as ONE rigid body, moved the
        least that stands every footprint where it fits, so a chair stays
        beside its table and a row keeps its spacing. `items` are (asset, x,
        y, facing_or_None) at the positions the room lays out today. When no
        offset takes the whole group, its LAST members are given up one at a
        time until the rest fits, and each piece given up then stands only
        BESIDE what is left of its group (Fitter.near: within SHED_REACH of
        it) or not at all. It is never dealt to whatever free spot the room
        has: a council's chairs dealt "wherever each will stand" is what the
        player saw as tables and chairs spawning in odd places. Whatever is
        lost is named in the room's line. Returns the Shapes laid ([] when
        nothing was)."""
        axis = kw.get("axis") or _long_axis
        label, trim = kw.get("label"), kw.get("trim", True)
        shift_kw = {k: kw[k] for k in ("step", "rings") if k in kw}
        items = [it for it in items if it]
        for k in range(len(items), 0, -1):
            if k < len(items) and not trim:
                return []
            sub = items[:k]
            ox, oy, ok = fit.shift(sub, axis=axis, **shift_kw)
            if not ok:
                continue
            group = [put(asset, px + ox, py + oy, fc) for asset, px, py, fc in sub]
            for it in items[k:]:
                spot = fit.near(it, group, ox, oy)
                if spot is None:
                    _skipped.append(it[0])
                    continue
                group.append(put(it[0], spot[0], spot[1], it[3]))
            return group
        if items:
            _skipped.append(label or "a free-standing group")
        return []

    def beside(item, anchor_item, anchor_shape):
        """Lay `item`, which belongs with `anchor_item` (now standing as
        `anchor_shape`), at its own place relative to it — or, failing that,
        within SHED_REACH of it; else it is named as lost."""
        spot = fit.near(item, [anchor_shape], anchor_shape.cx - anchor_item[1],
                        anchor_shape.cy - anchor_item[2])
        if spot is None:
            _skipped.append(item[0])
            return None
        return put(item[0], spot[0], spot[1], item[3])

    def snug(asset, side, t, facing=None):
        """Place `asset` against wall `side` at t, its back flush. Blocked by a
        doorway or another piece it slides along that wall (room_catalog's own
        t-ladder), then tries the opposite wall and the other two; if no wall
        has room the piece is skipped rather than stood in a doorway. Geometry
        only — no rng draw, so the plan stays reproducible from its seed."""
        rx, ry, face, ok = fit.wall_spot(
            asset, wall_order(side if side in ("N", "S", "E", "W") else "W"),
            t, facing=facing)
        if not ok:
            _skipped.append(asset)
            return None
        return put(asset, rx, ry, facing or face)

    if kind == "great_hall":
        # The high table is END-ANCHORED, and when its own end will not take it
        # the end is read off the doors instead: the short wall carrying the
        # MOST of them is the screens passage, so the dais goes to the other.
        # Both conditions matter. A hall no doorway reaches keeps the S end it
        # has always used and every position it has today — the flip is a
        # repair, never a different arrangement — and a hall whose ends carry
        # equal counts keeps it too, because neither end is the screens end.
        # The dais stands rl * 0.09 off its end wall, but never so near that
        # its own footprint (0.95 deep) runs into that wall, and the throne
        # keeps its place on it.
        _dais_y = max(rl * 0.09, BASE_INNER + FOOTPRINT["Dais"][1] + 0.01)
        _dais = (("Dais", cx, y1 + _dais_y + _end, (0.0, 1.0)),
                 ("Throne", cx, y1 + _dais_y - rl * 0.02 + _end, (0.0, 1.0)))
        _dx, _dy, _dok = group_offset(*_dais, axis="x")
        _hflip = (not (_dok and _dx == 0.0 and _dy == 0.0)
                  and doors_on_wall(rect, "S", avoid)
                  > doors_on_wall(rect, "N", avoid))

        def _hm(item):
            asset, px, py, fc = item
            if not _hflip:
                return item
            return (asset, px, (y1 + y2) - py,
                    None if fc is None else (fc[0], -fc[1]))

        if not place(*[_hm(it) for it in _dais], axis="x", trim=False):
            # No dais anywhere this end will take it: the lord's chair is the
            # one piece of the high end a hall cannot lose, so it stands alone.
            _skipped.append("Dais")
            place(_hm(_dais[1]), axis="x", label="the throne")
        place(_hm(("Banner", x1 + rw * 0.36, y1 + 0.25 + _end, (0.0, 1.0))),
              _hm(("Banner", x1 + rw * 0.64, y1 + 0.25 + _end, (0.0, 1.0))),
              axis="x", label="the hall banners")
        # Trestle rows: both ranks placed as ONE rigid block with >= AISLE
        # between Row 1's north benches and Row 2's south benches, falling back
        # to one rank or whole units (never trim=True shedding stray benches).
        n_tables = max(2, int(rw / 6.5))
        min_pitch = 2.0 * (1.05 + FOOTPRINT["Bench"][1]) + AISLE
        row1 = cy - rl * 0.05
        row_sets = ((row1, max(cy + rl * 0.24, row1 + min_pitch)), (cy + rl * 0.1,)) if rl >= 8 else ((cy + rl * 0.1,),)

        def _unit(tx, ty, left=True, right=True):
            u = [_hm(("Refectory Table", tx, ty, (0.0, 1.0))),
                 _hm(("Bench", tx, ty - 1.05, (0.0, 1.0))),
                 _hm(("Bench", tx, ty + 1.05, (0.0, -1.0)))]
            if left:
                u.append(_hm(("Chair", tx - 1.95, ty, (1.0, 0.0))))
            if right:
                u.append(_hm(("Chair", tx + 1.95, ty, (-1.0, 0.0))))
            return u

        cands = sorted(((len(tys) * n, len(tys), n, tys) for tys in row_sets for n in range(n_tables, 0, -1)),
                       key=lambda c: (-c[0], -c[1], -c[2]))
        _done = False
        for _tot, _rcnt, n, tys in cands:
            xs = [x1 + rw * (i + 1) / (n + 1) for i in range(n)]
            for variant in ("all", "outer", "none"):
                if variant == "outer" and n == 1:
                    continue
                block = [it for ty in tys for i, tx in enumerate(xs) for it in _unit(
                    tx, ty, left=variant == "all" or (variant == "outer" and i == 0),
                    right=variant == "all" or (variant == "outer" and i == n - 1))]
                if place(*block, axis="y", trim=False, step=0.25, rings=24):
                    if len(tys) < len(row_sets[0]) or n < n_tables or variant != "all":
                        _trimmed.append("trestle ranks (%dx%d of %dx%d tables%s)" % (
                            len(tys), n, len(row_sets[0]), n_tables,
                            {"all": "", "outer": ", no chairs between them", "none": ", no end chairs"}[variant]))
                    _done = True
                    break
            if _done:
                break
        if not _done:
            for i in range(n_tables):
                tx = x1 + rw * (i + 1) / (n_tables + 1)
                for left, right in ((True, True), (False, False)):
                    if place(*_unit(tx, cy + rl * 0.1, left=left, right=right), axis="y", trim=False):
                        break
        snug("Hearth", "W", 0.55)
        place(("Brazier", x2 - rw * 0.1, y2 - rl * 0.18, None), label="a brazier")
    elif kind == "council":
        # A long board, the lord's chair at its head, and seats down both sides.
        # THE SEATS ARE THE POINT: posture.FURNITURE_KINDS maps a table to a
        # `stand` station and only chair/bench/pew/throne/stool/dais give a
        # `seat`, so a council hall furnished with a table alone would leave ten
        # officers standing about it like servants waiting on a meal.
        # The board runs along whichever axis is longer â€” a tower keep's council
        # is a deep strip off the passage, a quadrangle's is a wide slice of a
        # range, and the same furnishing has to read in both.
        along_y = rl >= rw
        span = rl if along_y else rw
        cross = rw if along_y else rl
        seat_off = min(1.45, cross * 0.28)
        # The board, its seats and the presiding chair are ONE rigid group,
        # tried in order of how much it disturbs: where it stands, slid down
        # its own axis, the same with the head reversed to the other end, and
        # only then within a shorter span (f) — symmetrically about the room's
        # middle, which is what "the clear span will not hold the board at
        # full length" actually means.
        _a0 = y1 if along_y else x1
        _cmid = cx if along_y else cy
        _axis = "y" if along_y else "x"

        def _apt(a, off):
            return (_cmid + off, a) if along_y else (a, _cmid + off)

        # a seat drawn in to the board's edge (its own depth tucked a hand
        # under it) leaves the floor behind it for the doorways; untucked, it
        # stands a hand clear of the edge, never out on the open floor
        _tucked_off = FOOTPRINT["Refectory Table"][1] + FOOTPRINT["Chair"][1] - 0.1
        _drawn_off = FOOTPRINT["Refectory Table"][1] + FOOTPRINT["Chair"][1] + 0.05
        # ONE BOARD, NOT A ROW OF ISLANDS (bug inbox 20261130-001315: "the
        # placement of these chairs isn't right. They miss the table"). The
        # tables were spread with gaps over the whole span, the side seats
        # spread over that span on their own (so they stood in the gaps and
        # past the ends, 1.45 m off the middle), and the lord's chair stood
        # ON the head table, which the client's de-clip (0.12 m between a
        # throne and a board) then shoved off its seats. Now the tables ABUT,
        # the board is as long as its seats need (council_session.SEAT_CAP
        # sit at it), every side seat stands at its edge within its length,
        # and the lord's chair stands a hand clear of its head.
        from db.council_session import SEAT_CAP
        _tl = 2 * FOOTPRINT["Refectory Table"][0]
        _th = FOOTPRINT["Throne"][1]
        _head_gap = 0.13
        _per_side = (SEAT_CAP + 1) // 2

        # THE ROUND BOARD (user, 2026-11-30: "Drum towers, let the council
        # have a round table"). In a drum (strips.round_council) the council
        # sits round one board: the table centred, the lord's chair on its ring
        # a hand clear of the edge across it from the main door (facing that
        # door over the board), and SEAT_CAP chairs at the same pitch round the
        # rest, each facing the middle - the long board's SEAT_CAP + 1 seats.
        # The table's 1.4 m radius is the pitch: eleven places round it leave a
        # hand between two chairs and between a chair and the throne. A ring
        # that will not stand turns a quarter (the door's zone), then pulls its
        # seats in; then the long board is tried as anywhere else.
        from db.castle_grammar.strips import round_council
        _rr = FOOTPRINT["Round Table"][0]
        _door = max(avoid, key=lambda a: a[2], default=None)
        _ra0 = math.atan2(cy - _door[1], cx - _door[0]) if _door else math.pi / 2

        def _ring(turn, tuck):
            rc_ = _rr + FOOTPRINT["Chair"][1] + (-0.1 if tuck else 0.05)
            n = SEAT_CAP + 1
            grp = [("Round Table", cx, cy, None)]
            for k in list(range(1, n)) + [0]:
                a = _ra0 + turn + 2 * math.pi * k / n
                d_ = rc_ if k else _rr + _head_gap + _th
                grp.append(("Chair" if k else "Throne", cx + d_ * math.cos(a),
                            cy + d_ * math.sin(a), (-math.cos(a), -math.sin(a))))
            return grp

        def _board(f, head_high, seats=True, pitch=1.3, tuck=False, foot=False):
            if pitch == "round":
                return _ring(head_high, tuck)
            room = span * f - 2 * BASE_INNER - 2 * _th - _head_gap
            n_boards = max(1, min(int(room / _tl + 1e-6),
                                  math.ceil(_per_side * pitch / _tl - 1e-6)))
            blen = n_boards * _tl
            n_side = max(1, min(_per_side, int(blen / pitch + 1e-6))) if seats else 0
            s_off = _tucked_off if tuck else max(_tucked_off, min(seat_off, _drawn_off))
            glen = blen + _head_gap + 2 * _th
            sg = 1.0 if head_high else -1.0
            b0 = _a0 + span * 0.5 - sg * glen / 2      # the board's FOOT end
            grp = []
            for i in range(n_boards):
                p = _apt(b0 + sg * (i + 0.5) * _tl, 0.0)
                grp.append(("Refectory Table", p[0], p[1],
                            (1.0, 0.0) if along_y else (0.0, 1.0)))
            for i in range(n_side):
                a = b0 + sg * (i + 0.5) * blen / n_side
                pl, pr = _apt(a, -s_off), _apt(a, s_off)
                if along_y:
                    grp.append(("Chair", pl[0], pl[1], (1.0, 0.0)))
                    grp.append(("Chair", pr[0], pr[1], (-1.0, 0.0)))
                else:
                    grp.append(("Chair", pl[0], pl[1], (0.0, 1.0)))
                    grp.append(("Chair", pr[0], pr[1], (0.0, -1.0)))
            if foot:
                # (a room that lost side seats to its doors: one more drawn
                # up to the board's FOOT, facing the lord down its length)
                p = _apt(b0 - sg * (_tucked_off - FOOTPRINT["Refectory Table"][1]), 0.0)
                grp.append(("Chair", p[0], p[1], (0.0, sg) if along_y else (sg, 0.0)))
            p = _apt(b0 + sg * (glen - _th), 0.0)
            grp.append(("Throne", p[0], p[1], (0.0, -sg) if along_y else (-sg, 0.0)))
            return grp

        # THE SEATS ARE THE POINT (council_probe M1a): the council SEAT_CAP at
        # the board and the lord at its head. Every arrangement is tried in
        # order of how little it disturbs the room's own — full length, then
        # shorter, either head; the side seats at their own generous spacing
        # (1.3 m a seat), then closer (0.95), then shoulder to shoulder (0.8),
        # each set a hand off the edge before tucked under it — and the first
        # that seats the whole council wins:
        #   1. the whole board with every seat, as one rigid body;
        #   2. a SMALLER SET: the board and its head chair as one body, with
        #      as many of their own seats as stand clear exactly where the
        #      board puts them (a seat a doorway or a wall takes is left out,
        #      never moved elsewhere: a small room seats FEWER, never seats
        #      off the board).
        # A room that can seat the council no way at all takes the
        # arrangement that seats the most.
        _want = SEAT_CAP + 1
        _lengths = (1.0, 0.86, 0.72, 0.58, 0.44)
        _configs = [(p_, t_, f_, h_)
                    for p_, t_ in ((1.3, False), (1.3, True), (0.95, False), (0.95, True),
                                   (0.8, False), (0.8, True))
                    for f_ in _lengths for h_ in (True, False)]
        if round_council(r):
            _configs = [("round", t_, 1.0, q_ * math.pi / 2) for t_ in (False, True)
                        for q_ in (0, 1, -1, 2)] + _configs
        _best = None       # (seats, order, config, pieces, ox, oy, n_side)

        def _consider(n_seats, order, cfg, pieces, ox, oy, n_side):
            nonlocal _best
            if _best is None or n_seats > _best[0]:
                _best = (n_seats, order, cfg, pieces, ox, oy, n_side)

        _chosen = None
        for _i, (_p, _tk, _f, _high) in enumerate(_configs):
            _grp = _board(_f, _high, pitch=_p, tuck=_tk)
            _n_side = sum(1 for g in _grp if g[0] == "Chair")
            _ox, _oy, _ok = fit.shift(_grp, axis=_axis)
            if _ok:
                _consider(_n_side + 1, _i, (_p, _tk, _f, _high), _grp, _ox, _oy, _n_side)
                if _n_side + 1 >= _want:
                    _chosen = _best
                    break
        if _chosen is None:
            for _i, (_p, _tk, _f, _high) in enumerate(_configs):
                _grp = _board(_f, _high, pitch=_p, tuck=_tk, foot=True)
                _core = [g for g in _grp if g[0] != "Chair"]
                _n_side = sum(1 for g in _grp if g[0] == "Chair") - (_p != "round")   # bar the foot
                # the board slides as a body with ALL its seats and the foot's,
                # else with the foot seat only, else bare; whatever seats then
                # stand where the board puts them sit at it
                for _body in (_grp, _core + [_grp[-2]], _core):
                    _ox, _oy, _ok = fit.shift(_body, axis=_axis)
                    if not _ok:
                        continue
                    _trial = Fitter(fit.rect, fit.keepouts, list(fit.placed))
                    for _asset, _px, _py, _fc in _core:
                        _trial.add(_asset, _px + _ox, _py + _oy, _fc)
                    _seats = []
                    for _g in _grp:
                        if _g[0] == "Chair" and _trial.fits(_g[0], _g[1] + _ox, _g[2] + _oy, _g[3]):
                            _trial.add(_g[0], _g[1] + _ox, _g[2] + _oy, _g[3])
                            _seats.append(_g)
                    _consider(len(_seats) + 1, _i, (_p, _tk, _f, _high), _core + _seats,
                              _ox, _oy, _n_side)
                    if len(_seats) + 1 >= _want:
                        _chosen = (len(_seats) + 1, _i, (_p, _tk, _f, _high), _core + _seats,
                                   _ox, _oy, _n_side)
                        break
                if _chosen is not None:
                    break
        if _chosen is None:
            _chosen = _best
        if _chosen is not None:
            _n, _i, (_p, _tk, _f, _high), _pieces, _ox, _oy, _n_side = _chosen
            for _asset, _px, _py, _fc in _pieces:
                put(_asset, _px + _ox, _py + _oy, _fc)
            _got = sum(1 for g in _pieces if g[0] == "Chair")
            if _p == "round":
                if _got < _n_side:
                    _trimmed.append("the round council board (%d seats for %d)" % (_got, _n_side))
            elif _f < 1.0 or not _high or _p != 1.3 or _tk or _got < _n_side:
                _trimmed.append(
                    "the council board (%d%% of its length%s%s%s%s)"
                    % (round(_f * 100), "" if _high else ", head reversed",
                       ", seats pulled in" if _tk else "",
                       "" if _p == 1.3 else ", seats drawn up close",
                       "" if _got >= _n_side else ", %d seats for %d" % (_got, _n_side)))
        else:
            # No board stands anywhere in the room: the presiding chair at
            # least (the room is still the council's), and the board is named.
            _skipped.append("the council board")
            place(_board(0.44, True)[-1], axis=_axis, label="the council chair")
        snug("Hearth", "W", 0.5)
        snug("Banner", "N", 0.3)
        snug("Banner", "N", 0.7)
        snug("Candle Stand", "E", 0.25)
    elif kind == "war_room":
        # The room castle_plan has been emitting since the war epic with NOTHING
        # in it â€” no _furnish_fixed branch, no preferred width, absent from
        # ROOM_ROLES â€” while its own comment promised "map table, muster rolls".
        # Made good on here.
        # The map table and the two stools drawn up to it move TOGETHER, or
        # the stools end up on the far side of the room from the map. The
        # offset is taken first and the three are then emitted where they
        # always were in the room's order, the snugs between them.
        _wg = (("Map Table", cx, cy, (0.0, 1.0)),
               ("Stool", cx - 1.6, cy - 1.05, None),
               ("Stool", cx + 1.6, cy - 1.05, None))
        # (The stools are entered in the room's ledger with the table, so the
        # snugs between cannot take their places.)
        _wx, _wy, _wok = group_offset(*_wg)
        _wtab = None
        if _wok:
            for _a, _px, _py, _fc in _wg[1:]:
                fit.add(_a, _px + _wx, _py + _wy, _fc)
            _wtab = put(_wg[0][0], _wg[0][1] + _wx, _wg[0][2] + _wy, _wg[0][3])
        else:
            _wtab = (place(_wg[0], label="the map table") or [None])[0]
        snug("Weapon Rack", "N", 0.3)
        snug("Shelf", "N", 0.7)          # the muster rolls
        snug("Chest", "W", 0.4)
        if _wok:
            for _a, _px, _py, _fc in _wg[1:]:
                add_asset(_a, _px + _wx, _py + _wy, z, rid, facing=_fc)
        elif _wtab is not None:
            # the stools stand by the map, or not at all
            beside(_wg[1], _wg[0], _wtab)
            beside(_wg[2], _wg[0], _wtab)
        else:
            _skipped.append("Stool")
        place(("Brazier", x2 - rw * 0.15, y2 - rl * 0.18, None),
              label="a brazier")
    elif kind == "kitchen":
        # (the oven and the cook's table — the kitchen's work — are fitted
        # before its counter where the floor will not take everything)
        snug("Bread Oven", "N", 0.35)
        place(("Cook's Table", cx, cy - rl * 0.1, (0.0, 1.0)),
              label="the cook's table")
        snug("Counter", "W", 0.45)
        snug("Butcher Block", "E", 0.3)
        place(("Barrel", cx + rw * 0.28, cy + rl * 0.3, None), label="a barrel")
        place(("Hanging Herbs", cx, cy, None), label="the hanging herbs")
    elif kind in ("buttery", "pantry"):
        snug("Beer Barrel" if kind == "buttery" else "Shelf", "W", 0.35)
        snug("Shelf", "N", 0.55)
        place(("Crate", cx, cy + rl * 0.2, None), label="a crate")
    elif kind == "servery":
        snug("Counter", "E", 0.45)
    elif kind == "laundry":
        place(("Wash Tub", cx - rw * 0.15, cy, None),
              ("Wash Tub", cx + rw * 0.2, cy + rl * 0.15, None),
              label="the wash tubs")
        snug("Basket", "N", 0.3)
    elif kind == "bakehouse":
        snug("Bread Oven", "N", 0.4)
        place(("Dough Table", cx, cy, (0.0, 1.0)), label="the dough table")
        snug("Sack Pile", "W", 0.35)
    elif kind == "brewhouse":
        snug("Beer Barrel", "W", 0.3)
        snug("Beer Barrel", "W", 0.55)
        place(("Cauldron", cx, cy, None), label="the cauldron")
    elif kind == "courtyard":
        place(("Well Head", cx - rw * 0.18, cy + rl * 0.12, None),
              label="the well head")
        place(("Training Post", cx + rw * 0.22, cy - rl * 0.2, None),
              ("Training Post", cx + rw * 0.28, cy - rl * 0.14, None),
              label="the training posts")
    elif kind == "gate_passage":
        # A gate passage IS a doorway at both ends, so the watch post steps
        # ACROSS the passage rather than down it: the short axis first.
        place(("Watch Post", cx - rw * 0.25, cy, (0.0, -1.0)),
              axis="y" if rw >= rl else "x", label="the watch post")
    elif kind == "porter_lodge":
        snug("Stool", "W", 0.4)
        place(("Brazier", cx, cy + rl * 0.2, None), label="a brazier")
    elif kind == "mews":
        snug("Shelf", "N", 0.4)
        place(("Basket", cx, cy, None), label="a basket")
    elif kind == "long_gallery":
        n = max(2, int(rw / 8))
        for i in range(n):
            t = (i + 1) / (n + 1)
            snug("Tapestry", "N", t)
            snug("Candle Stand", "S", t)
        snug("Chair", "S", 0.08)
        snug("Chair", "S", 0.92)
    elif kind == "undercroft":
        snug("Barrel", "W", 0.25)
        snug("Barrel", "W", 0.4)
        snug("Crate Stack", "S", rng.choice((0.3, 0.65)))
        place(("Crate", cx + rw * 0.2, cy - rl * 0.15, None),
              ("Sack Pile", cx - rw * 0.15, cy, None), label="the stores")
    elif kind == "cellar_store":
        snug("Barrel", "W", 0.25)
        snug("Barrel", "W", 0.4)
        snug("Crate Stack", "S", rng.choice((0.3, 0.65)))
        place(("Crate", cx + rw * 0.2, cy - rl * 0.15, None), label="a crate")
    elif kind == "well_chamber":
        place(("Well Head", cx, cy, None), label="the well head")
    elif kind == "guard_room":
        snug("Weapon Rack", "N", 0.25)
        # the table and chair keep an aisle clear of the bunks (THE GUARD'S
        # TABLE KEEPS ITS FLOOR: _lay_guard_room laid only the bunks that
        # leave it one)
        halos = _guard_aisle_halos(fit)
        fit.placed.extend(halos)
        try:
            group = (("Table", cx, cy, None), ("Chair", cx + 0.9, cy + 0.5, None))
            _ox, _oy, _ok = fit.shift(group, axis=_long_axis)
            if not _ok:
                # The slide only looks along the axes and the diagonals; a
                # room whose doors and bunk rows leave the table one clear
                # corner of floor off those lines is searched on a lattice,
                # nearest the middle first, the chair at any side of it.
                group = _guard_table_lattice(fit, rect) or group
            place(*group, label="the guard's table and chair")
        finally:
            for h in halos:
                fit.placed.remove(h)
        place(("Brazier", x1 + rw * 0.2, y1 + rl * 0.2, None), label="a brazier")
    elif kind == "cell":
        # A CELL of the cell block (castle_grammar/cells.py): straw to lie on
        # along a side wall with its head to the back wall, a slop bucket in
        # the far corner, an iron ring and chain in the back wall. The grille
        # (a Prison Cell Door) is seated in the doorway by emit_interior. The
        # straw is FURNITURE, never r["beds"]: a bed there would be dealt to a
        # straggler by the sleep pass.
        normal = {"N": (0.0, -1.0), "S": (0.0, 1.0), "E": (-1.0, 0.0), "W": (1.0, 0.0)}
        door = avoid[0] if avoid else None     # a cell has its one grille
        if door is not None:
            dists = {"N": abs(y2 - door[1]), "S": abs(door[1] - y1),
                     "E": abs(x2 - door[0]), "W": abs(door[0] - x1)}
            dside = min(sorted(dists), key=lambda s: dists[s])
        else:
            dside = "S"
        back = {"N": "S", "S": "N", "E": "W", "W": "E"}[dside]
        sides = ("W", "E") if back in ("N", "S") else ("S", "N")
        # the side wall farther from the doorway takes the straw
        if door is not None:
            far = {"W": abs(door[0] - x1), "E": abs(x2 - door[0]),
                   "S": abs(door[1] - y1), "N": abs(y2 - door[1])}
            straw_side = max(sides, key=lambda s: (far[s], s))
        else:
            straw_side = sides[0]
        other_side = sides[1] if straw_side == sides[0] else sides[0]

        def wall_at(side, off):
            """The coordinate `off` in from wall `side`'s inner face."""
            o = WALL_CLEAR + side_inset(rect, side) + off
            return {"N": y2 - o, "S": y1 + o, "E": x2 - o, "W": x1 + o}[side]

        nb = normal[back]
        if back in ("N", "S"):
            px, py = wall_at(straw_side, 0.45), wall_at(back, 0.95)
            bx, by = wall_at(other_side, 0.2), wall_at(back, 0.2)
        else:
            px, py = wall_at(back, 0.95), wall_at(straw_side, 0.45)
            bx, by = wall_at(back, 0.2), wall_at(other_side, 0.2)
        # "Straw Bed": a place to lie (the client's and posture's /bed/ rest
        # station) that is in no sleep table (sleep_assign.BED_ASSETS is
        # exact names) and is not a rollable "pallet" (act_match's mat acts).
        # The straw lies along the side wall, its head to the back wall. A
        # cell too narrow for that (a tower's 2 m cell inside a half-metre
        # outer wall) takes it ALONG the back wall instead, its head tucked
        # under the straw's side wall (a FLAT piece is held to the outline:
        # room_catalog.FLAT_PIECES), which leaves the far corner its bucket.
        # The cell's straw and its bucket are fitted TOGETHER, in order: the
        # straw along its side wall (slid if it must be); along the back wall;
        # along the back wall with its far edge tucked under that wall too (a
        # tower's 2 x 2 m cell inside a half-metre outer wall has 1.3 m of
        # floor across). The first way that stands both wins; failing that,
        # the first that stands the straw.
        if back in ("N", "S"):
            _al = x1 + 0.95 if straw_side == "W" else x2 - 0.95
            _bk = (wall_at(back, 0.46), (y2 - 0.46) if back == "N" else (y1 + 0.46))
            _cands = [(px, py, nb, True)] + [(_al, b_, normal[straw_side], False) for b_ in _bk]
        else:
            _al = y1 + 0.95 if straw_side == "S" else y2 - 0.95
            _bk = (wall_at(back, 0.46), (x2 - 0.46) if back == "E" else (x1 + 0.46))
            _cands = [(px, py, nb, True)] + [(b_, _al, normal[straw_side], False) for b_ in _bk]
        _bucket = ("Slop Bucket", bx, by, None)
        _first = None
        _chosen_cell = None
        for _cx, _cy, _cf, _slide in _cands:
            if _slide:
                _sx, _sy, _sok = fit.shift([("Straw Bed", _cx, _cy, _cf)])
            else:
                _sx, _sy, _sok = 0.0, 0.0, fit.fits("Straw Bed", _cx, _cy, _cf)
            if not _sok:
                continue
            _st = (_cx + _sx, _cy + _sy, _cf)
            if _first is None:
                _first = _st
            _trial = Fitter(fit.rect, fit.keepouts, list(fit.placed))
            _trial.add("Straw Bed", *_st)
            _bx, _by, _bok = _trial.shift([_bucket])
            if _bok:
                _chosen_cell = _st
                break
        if _chosen_cell is None:
            _chosen_cell = _first
        if _chosen_cell is not None:
            put("Straw Bed", *_chosen_cell)
        else:
            _skipped.append("the straw")
        place(_bucket, label="the bucket")
        snug("Wall Shackles", back, 0.5)
    elif kind == "gaol" and r.get("passage"):
        # THE GAOL PASSAGE, the gaoler's lodge (the cell block): his stool by
        # the gate, a torch on the wall, the water bucket. A gaol of a castle
        # built before the cell block has no `passage` stamp and stands bare,
        # exactly as it always did.
        # The torch hangs on the passage's far end wall, the one no doorway
        # is near, above head height: a wall fitting blocks no door, so it is
        # seated directly (a passage between two rows of grilles has no other
        # wall a door-clear search would accept).
        ends = ("W", "E") if rw >= rl else ("S", "N")
        normal_p = {"N": (0.0, -1.0), "S": (0.0, 1.0), "E": (-1.0, 0.0), "W": (1.0, 0.0)}

        def _end_clear(side):
            if not avoid:
                return 0.0
            c = {"W": x1, "E": x2, "S": y1, "N": y2}[side]
            return min(abs((a[0] if side in ("W", "E") else a[1]) - c) for a in avoid)
        far_end = max(ends, key=lambda s: (_end_clear(s), s))
        o = WALL_CLEAR + side_inset(rect, far_end) + ASSET_DEPTH["Torch Bracket"]
        tx, ty = {"W": (x1 + o, cy), "E": (x2 - o, cy),
                  "S": (cx, y1 + o), "N": (cx, y2 - o)}[far_end]
        # A wall fitting blocks no passage, but it may not hang across a
        # doorway's opening (a gaol whose far end carries a door too): then
        # it slides along that wall, or takes the other end or a long wall.
        if fit.fits("Torch Bracket", tx, ty, normal_p[far_end]):
            put("Torch Bracket", tx, ty, normal_p[far_end])
        else:
            snug("Torch Bracket", far_end, 0.5)
        long_side = ("N" if rw >= rl else "E")
        snug("Stool", long_side, 0.12)
        snug("Water Bucket", {"N": "S", "E": "W"}[long_side], 0.85)
    elif kind == "nursery":
        # Dedicated nursery: warmth (brazier/hearth), nursing seat (chair/stool),
        # and a linen chest — all Fitter-checked clear of cradles, beds, and doors.
        if not snug("Chair", "W", 0.35):
            snug("Stool", "W", 0.35)
        snug("Chest", "E", 0.72)
        snug("Brazier", "N", 0.5)
    elif kind == "chapel":
        # The ROOM has been renamed for the faith since the religion epic (a
        # Tengri keep's holy room is a "Sky Alcove") but the FURNITURE never
        # was: every faith got a High Altar and two rows of pews, and the
        # client draws a gold crucifix on anything named "altar". A Tengrist
        # lord was kneeling at a cross. Pews are a congregation's furniture and
        # a church's word; a hof, an ovoo alcove or a masjid has no use for
        # them. The asset NAMES carry the difference so the renderer can pick a
        # mesh without needing to know anything about religion.
        try:
            from db import religion_catalog as _cat_f
            _grp = _cat_f.get(faith_id)["group"] if faith_id else "christian"
        except Exception:
            _grp = "christian"
        # The holy end is end-anchored exactly as the hall's dais is, and read
        # end for end on the same terms: only when the end it has cannot take
        # the altar where it stands, and only then if the S wall carries
        # strictly more doors than the N. The altar and what faces it move as
        # ONE body, so a congregation never ends up behind its own altar.
        if _grp == "christian":
            _citems = (("High Altar", cx, y1 + rl * 0.12 + _end, (0.0, 1.0)),
                       ("Pews Row", cx, cy - rl * 0.05, (0.0, -1.0)),
                       ("Pews Row", cx, cy + rl * 0.18, (0.0, -1.0)))
            _clabel, _cwall = "the altar and its pews", "Candle Stand"
        elif _grp == "abrahamic":
            # No image, no idol: a niche to face and a lamp. Benches, not pews.
            _citems = (("Prayer Niche", cx, y1 + rl * 0.12 + _end, (0.0, 1.0)),
                       ("Bench", cx, cy + rl * 0.10, (0.0, 1.0)))
            _clabel, _cwall = "the prayer niche and its bench", "Hanging Lamp"
        elif _grp == "pagan":
            # A stone and a fire, and room to stand around both.
            _citems = (("Altar Stone", cx, y1 + rl * 0.12 + _end, (0.0, 1.0)),
                       ("Idol Post", cx - rw * 0.22, y1 + rl * 0.16 + _end, (0.0, 1.0)),
                       ("Brazier", cx, cy + rl * 0.06, None))
            _clabel, _cwall = "the altar stone, idol and fire", "Candle Stand"
        else:
            # A faith with no house of worship (atheism) keeps a plain room.
            _citems = (("Table", cx, cy, None),)
            _clabel, _cwall = "a table", "Candle Stand"
        _cx_, _cy_, _cok = group_offset(*_citems, axis="y")
        _cflip = (not (_cok and _cx_ == 0.0 and _cy_ == 0.0)
                  and doors_on_wall(rect, "S", avoid)
                  > doors_on_wall(rect, "N", avoid))

        def _cm(item):
            asset, px, py, fc = item
            if not _cflip:
                return item
            return (asset, px, (y1 + y2) - py,
                    None if fc is None else (fc[0], -fc[1]))

        place(*[_cm(it) for it in _citems], axis="y", label=_clabel)
        snug(_cwall, "W", 0.2)
    elif kind == "loft":
        # THE LOFT (db/castle_lofts): stored goods under the roof and nothing
        # that says anyone works or sleeps here (never a Straw Pallet: a bed)
        snug("Sack Pile", "W", 0.3)
        snug("Crate", "N", 0.6)
        snug("Chest", "E", 0.5)
        snug("Hay Pile", "S", 0.3)
    elif kind == "wardrobe":
        snug("Chest", "W", 0.3)
        snug("Cupboard", "W", 0.7)
        snug("Shelf", "N", 0.4)
    elif kind == "garderobe":
        snug("Washbasin", "W", 0.5)
    elif kind == "counting":
        place(("Counting Table", cx, cy - rl * 0.1, (0.0, 1.0)),
              label="the counting table")
        snug("Shelf", "N", 0.75)
        snug("Chest", "W", 0.4)
    elif kind == "battlements":
        # A wall walk is long and thin, so its fires and its watch post ride
        # ALONG the walk into the stretches between its doors, keeping their
        # spacing because they travel as one body.
        # (along the walk's LONG axis: a walk running north-south had both
        # fires laid across it, side by side, a hand's breadth apart)
        if rw >= rl:
            _bg = (("Brazier", cx - rw * 0.25, cy, None),
                   ("Brazier", cx + rw * 0.25, cy, None),
                   ("Watch Post", cx, cy, None))
        else:
            _bg = (("Brazier", cx, cy - rl * 0.25, None),
                   ("Brazier", cx, cy + rl * 0.25, None),
                   ("Watch Post", cx, cy, None))
        # Its banner hangs ALONG the walk on a long side, facing in: 1.9 m
        # wide, hung across a 2 m walk from its end wall it stood through
        # both parapets (the interior turns an old one the same way).
        if rw >= rl:
            _walk_banner = ("Banner", cx - rw * 0.4, y1 + 0.25 + side_inset(rect, "S"), (0.0, 1.0))
        else:
            _walk_banner = ("Banner", x1 + 0.25 + side_inset(rect, "W"), cy - rl * 0.4, (1.0, 0.0))
        _bx, _by, _bok = group_offset(*_bg)
        if _bok:
            # (all three entered in the ledger first: the banner, laid
            # between them in the room's order, must not take the post's place)
            _a, _px, _py, _fc = _bg[2]
            fit.add(_a, _px + _bx, _py + _by, _fc)
            for _a, _px, _py, _fc in _bg[:2]:
                put(_a, _px + _bx, _py + _by, _fc)
            place(_walk_banner, label="the walk banner")
            _a, _px, _py, _fc = _bg[2]
            add_asset(_a, _px + _bx, _py + _by, z, rid, facing=_fc)
        else:
            # No one stretch of this walk takes all three: each fire and the
            # post then find their own, still in the room's own order.
            place(_bg[0], label="Brazier")
            place(_bg[1], label="Brazier")
            place(_walk_banner, label="the walk banner")
            place(_bg[2], label="Watch Post")
    elif kind == "barracks":
        snug("Weapon Rack", "S", 0.4)
    elif kind in ("parlour", "withdrawing_chamber"):
        # BF 12-02: the four tables below carry a facing in the room's own
        # frame (long side along x, between the chairs). With None a rotated
        # strip's table reached the client un-yawed and snapped to the WORLD
        # axes, skewed against its walls and its own chairs.
        outer = r.get("outer", "N")
        opp = {"N": "S", "S": "N", "E": "W", "W": "E"}.get(outer, "S")
        place(("Table", cx, cy, (0.0, 1.0)),
              ("Chair", cx - 0.85, cy, (1.0, 0.0)),
              ("Chair", cx + 0.85, cy, (-1.0, 0.0)),
              label="the table and its chairs")
        snug("Shelf", outer, 0.4)
        snug("Candle Stand", opp, 0.25)
        snug("Tapestry", opp, 0.5)
    elif kind == "library":
        outer = r.get("outer", "N")
        opp = {"N": "S", "S": "N", "E": "W", "W": "E"}.get(outer, "S")
        place(("Table", cx, cy, (0.0, 1.0)),
              ("Chair", cx - 0.85, cy, (1.0, 0.0)),
              ("Chair", cx + 0.85, cy, (-1.0, 0.0)),
              label="the table and its chairs")
        snug("Shelf", outer, 0.25)
        snug("Shelf", outer, 0.5)
        snug("Shelf", outer, 0.75)
        snug("Lectern", opp, 0.5)
        snug("Candle Stand", opp, 0.25)
    elif kind == "study":
        outer = r.get("outer", "N")
        opp = {"N": "S", "S": "N", "E": "W", "W": "E"}.get(outer, "S")
        place(("Table", cx, cy, (0.0, 1.0)),
              ("Chair", cx - 0.85, cy, (1.0, 0.0)),
              ("Chair", cx + 0.85, cy, (-1.0, 0.0)),
              label="the table and its chairs")
        snug("Writing Desk", outer, 0.35)
        snug("Shelf", outer, 0.7)
        snug("Candle Stand", opp, 0.25)
    elif kind in ("state_chamber", "great_chamber"):
        outer = r.get("outer", "N")
        opp = {"N": "S", "S": "N", "E": "W", "W": "E"}.get(outer, "S")
        flank = ("W", "E") if outer in ("N", "S") else ("N", "S")
        place(("Table", cx, cy, (0.0, 1.0)),
              ("Chair", cx, cy + 1.1, (0.0, -1.0)),
              label="the table and its chair")
        snug("Bench", flank[0], 0.5)
        snug("Bench", flank[1], 0.5)
        snug("Shelf", outer, 0.4)
        snug("Candle Stand", opp, 0.25)
        snug("Tapestry", opp, 0.5)
    elif kind == "antechamber":
        outer = r.get("outer", "N")
        opp = {"N": "S", "S": "N", "E": "W", "W": "E"}.get(outer, "S")
        flank = ("W", "E") if outer in ("N", "S") else ("N", "S")
        snug("Bench", flank[0], 0.5)
        snug("Bench", flank[1], 0.5)
        snug("Candle Stand", opp, 0.25)
    elif kind in ("still_room", "dairy"):
        snug("Workbench", "W", 0.4)
        snug("Shelf", "N", 0.5)
        snug("Barrel", "S", 0.35)
        snug("Barrel", "S", 0.65)
        place(("Hanging Herbs", cx, cy, None), label="the hanging herbs")
    elif kind == "servants_hall":
        place(("Table", cx, cy, None),
              ("Bench", cx, cy - 0.95, (0.0, 1.0)),
              ("Bench", cx, cy + 0.95, (0.0, -1.0)),
              label="the household table and its benches")
        snug("Cupboard", "W", 0.5)
    elif kind == "steward_room":
        place(("Writing Desk", cx, cy, (0.0, 1.0)),
              ("Chair", cx, cy - 0.8, (0.0, 1.0)),
              label="the steward's desk and chair")
        snug("Chest", "W", 0.4)
        snug("Shelf", "N", 0.5)
    elif kind == "smithy":
        snug("Workbench", "W", 0.5)
        place(("Brazier", cx + rw * 0.2, cy, None), label="the forge brazier")
        snug("Barrel", "N", 0.35)
        snug("Barrel", "N", 0.65)
    elif kind == "stables":
        # A horse stands IN its stall (review 2026-10-18): stall and horse are
        # one piece against the wall, both backs to it, the horse its own
        # half-depth off the wall (it is longer than the stall and stands out
        # of its front). They used to be snugged apart, so a stall a doorway
        # slid to the far wall left its horse standing in the open, or the
        # second horse walked into the first stall.
        from db.room_catalog import _t_ladder, _wall_spot, footprint, wall_depth

        def stall(side, t):
            sides = wall_order(side if side in ("N", "S", "E", "W") else "W")
            o_s = WALL_CLEAR + wall_depth("Horse Stall")
            o_h = WALL_CLEAR + wall_depth("Horse")
            for sd in sides:
                for tc in _t_ladder(rect, sd, t):
                    sx, sy, face = _wall_spot(rect, sd, tc, o_s)
                    hx, hy, _f = _wall_spot(rect, sd, tc, o_h)
                    if not fit.fits("Horse Stall", sx, sy, face):
                        continue
                    if not fit.fits("Horse", hx, hy, face,
                                    extra=[footprint("Horse Stall", sx, sy, face)]):
                        continue
                    put("Horse Stall", sx, sy, face)
                    put("Horse", hx, hy, face)
                    return
            _skipped.extend(("Horse Stall", "Horse"))
        stall("W", 0.35)
        stall("W", 0.75)
        if rl >= 8.0 or rw >= 8.0:
            stall("E", 0.5)
        place(("Hay Pile", cx, cy, None), label="the hay pile")
    elif kind == "bathhouse":
        place(("Wash Tub", cx - rw * 0.15, cy, None),
              ("Wash Tub", cx + rw * 0.2, cy + rl * 0.15, None),
              label="the wash tubs")
        snug("Bench", "N", 0.5)
        place(("Brazier", cx, cy - rl * 0.2, None), label="a brazier")
    elif kind == "closet":
        snug("Chest", "W", 0.4)
        snug("Stool", "E", 0.5)
    elif kind == "treasury":
        snug("Chest", "W", 0.3)
        snug("Chest", "W", 0.7)
        snug("Chest", "N", 0.5)
        snug("Candle Stand", "E", 0.4)
        snug("Watch Post", "S", 0.5)
    elif kind == "muniment_room":
        snug("Shelf", "N", 0.35)
        snug("Shelf", "N", 0.7)
        snug("Writing Desk", "W", 0.5)
    elif kind == "kitchen_court":
        place(("Well Head", cx - rw * 0.18, cy + rl * 0.12, None),
              label="the well head")
        place(("Barrel", cx + rw * 0.2, cy - rl * 0.15, None),
              ("Barrel", cx + rw * 0.26, cy - rl * 0.1, None),
              label="the barrels")
    elif kind == "inner_court":
        place(("Well Head", cx - rw * 0.18, cy + rl * 0.12, None),
              label="the well head")
        place(("Bench", cx + rw * 0.2, cy - rl * 0.18, None),
              ("Bench", cx + rw * 0.2, cy + rl * 0.18, None),
              label="the court benches")
    elif kind == "pleasance":
        place(("Bench", cx - rw * 0.18, cy, None),
              ("Bench", cx + rw * 0.18, cy, None), label="the benches")
    elif kind == "bay":
        inner = r.get("inner")
        if not inner:
            outer = r.get("outer")
            if outer:
                inner = {"N": "S", "S": "N", "E": "W", "W": "E"}.get(outer, "S")
            elif r.get("poly") and len(r["poly"]) >= 2:
                p0, p_last = r["poly"][0], r["poly"][-1]
                if abs(p0[0] - p_last[0]) < 0.1:
                    inner = "W" if abs(p0[0] - x1) < abs(p0[0] - x2) else "E"
                elif abs(p0[1] - p_last[1]) < 0.1:
                    inner = "S" if abs(p0[1] - y1) < abs(p0[1] - y2) else "N"
                else:
                    inner = "S"
            else:
                inner = {"N": "S", "S": "N", "E": "W", "W": "E"}.get(r.get("outer", "N"), "S")
        snug("Bench", inner, 0.5)
        snug("Candle Stand", inner, 0.2)



# ---- light fittings (the room-lighting epic, WP-FIT, 2026-09-25) --------------
#
# The user: "I wanted lighting to actually be a thing in rooms, with torches
# and candles and whatever other means of lighting they used to have in the
# old days", "braziers and such outdoors, especially in the courtyards,
# towers", and "you can favour more expensive lights in more rich places".
# The contract is plans/room-lighting-build.md section 4 (and 9, the outdoor
# places). Every fitting here is ADDED after a room's own furniture and none
# that stood before is taken away; all of it is geometry — no draw on
# emit_interior's rng, no hash() — so a room keeps every piece and every roll
# it had. Wall fittings stand on the room's TRUE outline (a drum's facets, an
# L-shaped lobby, a turned wing), never on the rect the furnishers above work
# in, which for a round tower is only the square inscribed in it.

WEALTHS = ("rich", "middling", "poor")

# The schedule classes of the design (section 3), role -> class. The runtime
# copy is light_state's; this one only decides what a room is OWED.
_LIGHT_CLASSES = {
    "hall": ("great_hall", "servants_hall"),
    "common": ("council", "war_room", "long_gallery", "parlour", "withdrawing_chamber",
               "library", "study", "steward_room", "counting", "state_chamber",
               "great_chamber", "antechamber", "kitchen", "bakehouse", "brewhouse",
               "servery", "buttery", "smithy", "bathhouse", "still_room", "dairy",
               "laundry", "forebuilding", "courtyard", "inner_court", "kitchen_court"),
    "chamber": ("solar", "family_chamber", "guest_chamber", "officer_chamber", "lodging",
                "servant_dorm", "barracks", "closet", "lord_chamber", "canopy_chamber"),
    "nursery": ("nursery",),
    "sacred": ("chapel", "chapel_second", "oratory"),
    "watch": ("battlements", "gate_passage", "gatehouse", "porter_lodge", "guard_room"),
    "passage": ("stairs", "mural_passage", "bay"),
    "none": ("pantry", "larder", "cellar_store", "wine_cellar", "undercroft",
             "well_chamber", "wardrobe", "muniment_room", "treasury", "gaol", "cell",
             "garderobe", "stables", "kennels", "mews", "armoury", "pleasance", "loft"),
}
LIGHT_CLASS_OF = {role: cls for cls, roles in _LIGHT_CLASSES.items() for role in roles}

# The chambers whose own candle takes the castle's wealth (section 4's
# "chambers": solar, family, guest, great/state chamber, officer, lodging).
_CHAMBER_CANDLE_ROLES = frozenset({
    "solar", "family_chamber", "guest_chamber", "great_chamber", "state_chamber",
    "officer_chamber", "lodging", "canopy_chamber", "lord_chamber", "closet"})
# The outdoor places (and the gate passage, seen from the road): their lights
# are outdoor_light_spots', a pure function of the plan.
COURT_ROLES = ("courtyard", "inner_court", "kitchen_court")
OUTDOOR_LIGHT_ROLES = COURT_ROLES + ("battlements", "gate_passage")
# A court smaller than this keeps one fire, not two.
SMALL_COURT_M2 = 90.0
# A battlements room no wider than this is a WALK (a keep's 3 m roof strip
# included); a wider one is an open roof, a tower or keep top.
WALK_MAX_W = 4.0
# Beds, by name: what "by the bed" is measured from.
_BED_NAMES = ("Lord's Bed", "Canopy Bed", "Bed", "Cot", "Bunk Bed", "Straw Pallet")
_CANDLES = frozenset({"Candle Stand", "Candelabrum", "Rushlight Holder"})


def light_class(role):
    """A room role's schedule class (design section 3); unknown -> common."""
    return LIGHT_CLASS_OF.get(role, "common")


def plan_wealth(plan):
    """The castle's wealth as stamped into its plan (ensure_castle_plan), or
    'middling' for a plan that has none."""
    w = plan.get("wealth") if isinstance(plan, dict) else None
    return w if w in WEALTHS else "middling"


def _stamp_wealth(conn, fort_id, plan):
    """castle_style's wealth ('rich' / 'middling' / 'poor', from the fort's
    name and where it stands — never its treasury, so it does not move with
    play) written into the plan: the one fact the furnisher needs from the
    world, which it cannot ask for itself (it runs from the cached plan, with
    no conn). A failure is 'middling'."""
    wealth = None
    try:
        from db.castle_style import castle_style
        wealth = castle_style(conn, fort_id, plan).get("wealth")
    except Exception as exc:
        print(f"[castle_plan] {fort_id}: no wealth from castle_style ({exc!r}) — middling")
    plan["wealth"] = wealth if wealth in WEALTHS else "middling"
    return plan["wealth"]


_WEALTH_STAMPED = set()


def stamp_cached_wealth(conn, fort_id):
    """Give a plan cached before the room-lighting epic its wealth, once per
    fort per world per process: keeps materialize LAZILY from the cached plan
    (generate_on_demand._build_slot_nodes, which has no conn), so the grounds
    path calls this before any lot of the keep can be built. A no-op for a
    plan that already has it, and for a fort with no cached plan."""
    k = (ASSETS_TIER3_DIR, fort_id)
    if k in _WEALTH_STAMPED:
        return
    plan = load_cached_plan(fort_id)
    if plan is None:
        # Nothing cached yet: nothing to stamp — and nothing to REMEMBER, or
        # an unstamped plan cached later (restored, copied in) would never be
        # looked at again this process (code review D4).
        return
    if plan.get("wealth") not in WEALTHS:
        if not _resave_with_wealth(conn, fort_id, plan):
            return
    _WEALTH_STAMPED.add(k)


def _resave_with_wealth(conn, fort_id, plan):
    """Stamp a CACHED plan that has no wealth and write it back atomically
    (_resave_plan). The plan's other keys are untouched. False when it could
    not be written (it is stamped in memory all the same)."""
    _stamp_wealth(conn, fort_id, plan)
    return _resave_plan(fort_id, plan, "wealth")


def _resave_plan(fort_id, plan, what, path=None, indent=None, raise_err=False):
    """Write a CACHED plan back atomically (a temp file, then os.replace): the
    settlement tier may be reading that very file on another thread, and a
    torn read loads no plan at all. False when it could not be written."""
    import threading
    path = path or _plan_path(fort_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(plan, f, indent=indent)
        for i in range(6):
            try: os.replace(tmp, path); return True
            except PermissionError:
                if i == 5: raise
                import time; time.sleep(0.1 * (i + 1))
    except BaseException as exc:
        try:
            os.remove(tmp)
        except OSError:
            pass
        if raise_err or not isinstance(exc, OSError): raise
        print(f"[castle_plan] {fort_id}: {what} not cached ({exc})")
        return False


def _faith_group(faith_id):
    """The faith's catalog group, as _furnish_fixed reads it for the chapel."""
    try:
        from db import religion_catalog as _cat_f
        return _cat_f.get(faith_id)["group"] if faith_id else "christian"
    except Exception:
        return "christian"


def _light_variant(name, r, wealth):
    """A Candle Stand the furnishers stand, named for the castle's wealth: a
    chamber's is its CHAMBER_CANDLE (a rich lord's a Candelabrum, a poor
    one's a Rushlight Holder); anywhere else in a poor castle a Rushlight
    Holder — but never at an altar, which keeps its candles. Same spot, same
    facing: only the name changes."""
    if name != "Candle Stand":
        return name
    from db.room_catalog import CHAMBER_CANDLE, RUSHLIGHT
    if r.get("kind") in _CHAMBER_CANDLE_ROLES or r.get("key") == "solar":
        return CHAMBER_CANDLE.get(wealth, name)
    if wealth == "poor" and light_class(r.get("kind")) != "sacred":
        return RUSHLIGHT
    return name


def passage_light_count(length):
    """One light per ~8 m of a passage's length, at least one, at most 3."""
    return max(1, min(3, int(math.ceil(length / 8.0 - 0.25))))


def _seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + dx * t), py - (ay + dy * t))


def _pip(px, py, pts):
    """Point in polygon (even-odd), `pts` a ring without its closing point."""
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > py) != (yj > py):
            xc = xi + (py - yi) * (xj - xi) / (yj - yi)
            if px < xc:
                inside = not inside
        j = i
    return inside


def _ring_ccw(r):
    """The room's true outline in the plan frame, counter-clockwise, with no
    repeated point: [(x, y)] and its shapely polygon."""
    from shapely.geometry.polygon import orient
    shape = orient(_plan_shape(r), 1.0)
    pts = []
    for x, y in list(shape.exterior.coords)[:-1]:
        p = (float(x), float(y))
        if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1e-6:
            pts.append(p)
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-6:
        pts.pop()
    return pts, shape


def _axes(shape):
    """(centre, unit along the long side, long side, short side) of the
    room's minimum rotated rectangle."""
    mrr = shape.minimum_rotated_rectangle
    cs = list(mrr.exterior.coords)
    e1 = (cs[1][0] - cs[0][0], cs[1][1] - cs[0][1])
    e2 = (cs[2][0] - cs[1][0], cs[2][1] - cs[1][1])
    l1, l2 = math.hypot(*e1), math.hypot(*e2)
    c = mrr.centroid
    if l1 >= l2:
        along, L, W = (e1[0] / (l1 or 1.0), e1[1] / (l1 or 1.0)), l1, l2
    else:
        along, L, W = (e2[0] / (l2 or 1.0), e2[1] / (l2 or 1.0)), l2, l1
    return (float(c.x), float(c.y)), along, L, W


class _LitRoom:
    """One room's walls as its light fittings see them, in the PLAN frame:
    the true outline's edges, each with how much further inside the outline
    than room_catalog.BASE_INNER its wall's inner face stands (a tall castle's
    outer and court walls are centred on the outline — _furnish_rect's own
    probe, per edge), its doorways (x, y, clear_r) and its windows (x, y,
    half width). Everything is geometry; nothing draws."""

    def __init__(self, r, classes, doors_pl, windows=None):
        self.r = r
        self.z = r.get("z", 0)
        self.pts, self.shape = _ring_ccw(r)
        n = len(self.pts)
        self.edges = [(self.pts[i], self.pts[(i + 1) % n]) for i in range(n)]
        self.insets = self._insets(classes)
        self.doors = [(float(d[0]), float(d[1]), float(d[2])) for d in doors_pl]
        self.windows = [(float(w[0]), float(w[1]), float(w[2])) for w in (windows or ())]
        self._spots = {}

    def _insets(self, classes):
        from db.room_catalog import wall_inset
        n = len(self.edges)
        if classes is None:
            return [0.0] * n
        from db import keep_dims as kd
        try:
            if kd._room_kind(self.r) in ("plaza", "courtyard"):
                return [0.0] * n      # an open court draws no walls
            turret = kd.is_turret_room(self.r)
        except Exception:
            turret = False
        out = []
        for (ax, ay), (bx, by) in self.edges:
            L = math.hypot(bx - ax, by - ay)
            if L < 1e-6:
                out.append(0.0)
                continue
            nx, ny = (by - ay) / L, -(bx - ax) / L      # outward, a CCW ring
            k = max(2, int(math.ceil(L / 0.25)))
            xs = [ax + (bx - ax) * (i + 0.5) / k + nx * kd.CLASS_PROBE for i in range(k)]
            ys = [ay + (by - ay) * (i + 0.5) / k + ny * kd.CLASS_PROBE for i in range(k)]
            try:
                cls = {int(c) for c in classes.at(xs, ys, self.z)}
            except Exception:
                cls = set()
            out.append(max((wall_inset(c, turret) for c in cls), default=0.0))
        return out

    def wall_spots(self, name):
        """Where fitting `name` may stand against a wall: (x, y, fx, fy, edge
        index, distance along it) every quarter metre along every edge long
        enough to hold it — its back WALL_CLEAR + the edge's inset + its
        ASSET_DEPTH in from the outline (a wall-mounted one ON the wall's inner
        face), facing into the room, inside the outline, and standing off
        every other wall by that wall's own inset and its own half width (a
        corner, a drum's next facet, an L's re-entrant corner)."""
        if name in self._spots:
            return self._spots[name]
        from db.room_catalog import ASSET_DEPTH, FITTING_R
        depth = ASSET_DEPTH.get(name, 0.2)
        half = FITTING_R.get(name, 0.3)
        out = []
        for i, ((ax, ay), (bx, by)) in enumerate(self.edges):
            L = math.hypot(bx - ax, by - ay)
            if L < 2 * (half + 0.15):
                continue
            ux, uy = (bx - ax) / L, (by - ay) / L
            ix, iy = -uy, ux                              # inward
            off = WALL_CLEAR + self.insets[i] + depth
            steps = int((L - 2 * (half + 0.15)) / 0.25 + 1e-9)
            for k in range(steps + 1):
                s = half + 0.15 + k * 0.25
                px, py = ax + ux * s + ix * off, ay + uy * s + iy * off
                ok = True
                for j, ((cx_, cy_), (dx_, dy_)) in enumerate(self.edges):
                    if j != i and _seg_dist(px, py, cx_, cy_, dx_, dy_) < \
                            WALL_CLEAR + self.insets[j] + half - 1e-6:
                        ok = False
                        break
                if ok and _pip(px, py, self.pts):
                    out.append((px, py, ix, iy, i, s))
        self._spots[name] = out
        return out

    def door_gap(self, px, py, relaxed=False):
        """Clearance from every doorway's keep-clear circle (>= 0 is clear).
        `relaxed` (a wall-hung light only): the opening itself and a hand
        beyond its jambs — half the opening is clear_r less 0.9 — which a
        light hung at head height over a door's swing may stand in."""
        g = math.inf
        for dx, dy, cr in self.doors:
            need = cr - 0.25 if relaxed else cr
            g = min(g, math.hypot(px - dx, py - dy) - need)
        return g

    def window_gap(self, px, py, half):
        g = math.inf
        for wx, wy, whw in self.windows:
            g = min(g, math.hypot(px - wx, py - wy) - (whw + half + 0.2))
        return g

    def choose(self, name, pieces, target=None, edges=None, chosen=(), spacing=1.2,
               relax=True):
        """The spot for fitting `name`: clear of every doorway, window and
        piece already in the room (room_catalog.footprint_gap) and `spacing`
        from the other fittings just `chosen`; the nearest such to `target`,
        else the most open. A wall-hung light that finds no spot so is tried
        once more against the doorways' openings only and the TALL pieces
        only (it hangs over a chest or a bench, never through a hanging).
        None when the walls have no room at all."""
        from db.room_catalog import FITTING_R, TALL_PIECES, WALL_MOUNTED, footprint_gap
        half = FITTING_R.get(name, 0.3)
        wall = name in WALL_MOUNTED
        cands = self.wall_spots(name)
        if edges is not None:
            cands = [c for c in cands if c[4] in edges] or cands
        for relaxed in ((False, True) if (wall and relax) else (False,)):
            best, best_key = None, None
            for idx, c in enumerate(cands):
                px, py = c[0], c[1]
                dg = self.door_gap(px, py, relaxed)
                if dg < 0:
                    continue
                wg = self.window_gap(px, py, half)
                if wg < 0:
                    continue
                pg = math.inf
                for p in pieces:
                    if relaxed and p[0] not in TALL_PIECES:
                        continue
                    pg = min(pg, footprint_gap(px, py, p) - half)
                if pg < 0.05:
                    continue
                cg = min((math.hypot(px - q[0], py - q[1]) - spacing for q in chosen),
                         default=math.inf)
                if cg < 0:
                    continue
                if target is not None:
                    key = (round(math.hypot(px - target[0], py - target[1]), 6), idx)
                else:
                    key = (-round(min(dg, wg, pg, cg), 6), idx)
                if best_key is None or key < best_key:
                    best, best_key = c, key
            if best is not None:
                return best
        return None


def _furnish_lights(r, lr, pieces, wealth, faith_grp):
    """The light fittings an INDOOR room is owed (design section 4), as
    [(name, x, y, facing)] in the plan frame. `pieces` is everything the room
    already holds (plan frame, names as emitted) and grows with each fitting
    placed. Only what is missing is added."""
    from db.room_catalog import (CANDELABRUM, CHAMBER_CANDLE, LIGHT_NAME_RE,
                                 RUSHLIGHT, SANCTUARY_LAMP, TORCH_BRACKET,
                                 WALL_SCONCE, ASSET_DEPTH, FOOTPRINT)
    kind = r.get("kind")
    cls = "chamber" if r.get("key") == "solar" else light_class(kind)
    out = []
    if cls == "none":
        return out

    def put(name, target=None, edges=None, spacing=1.2, relax=True):
        c = lr.choose(name, pieces, target=target, edges=edges,
                      chosen=[(o[1], o[2]) for o in out], spacing=spacing, relax=relax)
        if c is None:
            return False
        facing = (c[2], c[3])
        out.append((name, c[0], c[1], facing))
        pieces.append((name, c[0], c[1], facing))
        return True

    def lit():
        return any(LIGHT_NAME_RE.search(p[0]) for p in pieces)

    if kind == "great_hall":
        # A rich lord's high table has a candelabrum at its end (first, so it
        # has the spot by the dais); then 2-4 torch brackets on the LONG
        # walls, spaced down them.
        if wealth == "rich":
            dais = (next((p for p in pieces if p[0] == "Dais" and p[3] is not None), None)
                    or next((p for p in pieces if p[0] == "Throne" and p[3] is not None), None))
            if dais is not None:
                fx, fy = dais[3]
                tx, ty = dais[1] - fx * 1.2 - fy * 2.2, dais[2] - fy * 1.2 + fx * 2.2
                put(CANDELABRUM, target=(tx, ty))
        (cx, cy), (ax_, ay_), L, W = _axes(lr.shape)
        bx_, by_ = -ay_, ax_
        long_edges = set()
        for i, ((px0, py0), (px1, py1)) in enumerate(lr.edges):
            el = math.hypot(px1 - px0, py1 - py0)
            if el >= 0.3 * L and abs(((px1 - px0) * ax_ + (py1 - py0) * ay_) / (el or 1.0)) >= 0.9:
                long_edges.add(i)
        n = 2 if L < 14.0 else 3 if L < 20.0 else 4
        plan_t = {2: ((0.5, 1), (0.5, -1)),
                  3: ((0.3, 1), (0.7, 1), (0.5, -1)),
                  4: ((0.3, 1), (0.7, 1), (0.3, -1), (0.7, -1))}[n]
        for f, sg in plan_t:
            tx = cx + ax_ * (f - 0.5) * L + bx_ * sg * W / 2.0
            ty = cy + ay_ * (f - 0.5) * L + by_ * sg * W / 2.0
            put(TORCH_BRACKET, target=(tx, ty), edges=long_edges, spacing=2.0)
    elif kind in _CHAMBER_CANDLE_ROLES or r.get("key") == "solar":
        # Every chamber has its candle (its wealth's kind), by the bed; a
        # fancy one a wall sconce on the bed's other side.
        bed = next((p for p in pieces if p[0] in _BED_NAMES and p[3] is not None), None)
        sides = [None, None]
        if bed is not None:
            fx, fy = bed[3]
            back = WALL_CLEAR + ASSET_DEPTH.get(bed[0], 1.0)
            hx, hy = bed[1] - fx * back, bed[2] - fy * back
            reach = FOOTPRINT.get(bed[0], (0.55, 1.0))[0] + 0.45
            sides = [(hx - fy * reach, hy + fx * reach), (hx + fy * reach, hy - fx * reach)]
        if not any(p[0] in _CANDLES for p in pieces):
            put(CHAMBER_CANDLE.get(wealth, "Candle Stand"), target=sides[0])
        fancy = int(r.get("fancy") or 0)
        if bed is not None and (fancy >= 2 or (wealth == "rich" and fancy >= 1)):
            cand = [p for p in pieces if p[0] in _CANDLES]

            def far_from_candle(t):
                return -min((math.hypot(t[0] - p[1], t[1] - p[2]) for p in cand), default=0.0)
            put(WALL_SCONCE, target=min(sides, key=far_from_candle))
    elif kind == "servant_dorm":
        if not lit():
            put(WALL_SCONCE if wealth == "rich" else RUSHLIGHT)
    elif kind == "barracks":
        if not lit():
            put(RUSHLIGHT if wealth == "poor" else WALL_SCONCE)
    elif kind == "nursery":
        put(RUSHLIGHT)                      # the night light
    elif kind in ("stairs", "mural_passage"):
        name = TORCH_BRACKET if wealth == "poor" else WALL_SCONCE
        n = 1 if kind == "stairs" else passage_light_count(_axes(lr.shape)[2])
        for _ in range(n):
            if not put(name, spacing=2.5):
                break
    elif kind in ("kitchen", "bakehouse", "brewhouse"):
        put(WALL_SCONCE)                    # the hearth / oven is the light
    elif kind in ("guard_room", "porter_lodge", "gatehouse"):
        put(TORCH_BRACKET)
    elif cls == "sacred" and faith_grp in ("christian", "abrahamic"):
        altar = next((p for p in pieces if p[0] in ("High Altar", "Prayer Niche", "Altar Stone")),
                     None)
        put(SANCTUARY_LAMP, target=(altar[1], altar[2]) if altar else None)

    # A room of a lit class that STILL has no light at all takes its class's
    # plain one (a servery, a counting room, a closet, a still room ...).
    if not lit():
        if cls == "chamber":
            names = (CHAMBER_CANDLE.get(wealth, "Candle Stand"), WALL_SCONCE)
        elif cls == "nursery":
            names = (RUSHLIGHT, WALL_SCONCE)
        elif cls == "watch":
            names = (TORCH_BRACKET,)
        elif cls == "passage":
            names = (TORCH_BRACKET if wealth == "poor" else WALL_SCONCE, WALL_SCONCE)
        elif cls == "sacred":
            names = ("Candle Stand", WALL_SCONCE)
        else:
            names = ((RUSHLIGHT, WALL_SCONCE) if wealth == "poor" else (WALL_SCONCE,))
        for name in names:
            if put(name):
                break
        else:
            print(f"[castle_plan] {r.get('key')} ({kind}): nowhere clear for a light")
    return out


# ---- the outdoor places: a pure function of the plan --------------------------

def outdoor_light_spots(plan, wealth=None, _classes=None):
    """Every light of a castle's OUTDOOR places — its courts (courtyard,
    inner_court, kitchen_court), its wall walks and roofs (battlements) and
    its gate passages — as a PURE function of the plan:

        [{room_key, name, x, y, z_level, facing, yaw, added}]

    in the PLAN frame (the frame emit_interior furnishes in, before a lot's
    rotation and offset). `facing` is the fitting's (x, y) facing or None for
    a free-standing fire; `yaw` is atan2(fx, fy) of it — the client's own
    convention, what emit_interior writes as `blob.yaw` on a lot turned 0
    degrees — or None. `added` is True for the fittings this epic places (a
    court's braziers, a roof's cressets, a gate passage's torch brackets) and
    False for the lights the furnishers already stood there (a wall walk's two
    braziers), which are listed because they are outdoor lights too.

    THE SETTLEMENT TIER'S SERVE PATH CALLS THIS TOO: a keep's exterior is drawn
    from the disk-cached plan with no conn, and its rooms materialize only on
    first entry — so the fires seen from outside a keep nobody has entered are
    this list, and once it materializes _furnish_rooms emits these very spots
    as its AssetPoints (fittings_probe holds the two equal).

    Deterministic: geometry only — no rng, no hash(), no conn, no cache; the
    furniture already in these rooms is read by running their own furnishing
    (_furnish_rooms, `only` these rooms: none of them draws on the rng).
    `wealth` (castle_style's) is accepted so the signature stays put when a
    rich castle's outdoor lights are one day grander: none varies with it
    today. `_classes`: the plan's keep_dims._Classes, when the caller has it."""
    rooms = [r for r in plan.get("rooms") or () if r.get("kind") in OUTDOOR_LIGHT_ROLES]
    if not rooms:
        return []
    wealth = wealth if wealth in WEALTHS else plan_wealth(plan)
    if _classes is None:
        try:
            from db.keep_dims import _Classes
            _classes = _Classes(plan)
        except Exception:
            _classes = None
    door_pts = _door_points_by_room(plan)
    have = {}

    def rec(name, x, y, z, room_key, facing=None):
        have.setdefault(room_key, []).append(
            (name, float(x), float(y),
             None if facing is None else (float(facing[0]), float(facing[1]))))

    _furnish_rooms(plan, lambda k: k, door_pts, rec, _MidDraws(),
                   only={r["key"] for r in rooms}, lights=False, _classes=_classes)
    from db.room_catalog import LIGHT_FITTINGS
    rooms_by_key = {r["key"]: r for r in plan["rooms"]}
    out = []
    for r in rooms:
        key, kind, z = r["key"], r["kind"], r.get("z", 0)
        pieces = list(have.get(key, ()))
        spots = [(n, x, y, f, False) for n, x, y, f in pieces if n in LIGHT_FITTINGS]
        try:
            if kind in COURT_ROLES:
                new = _court_fires(plan, r, pieces, rooms_by_key)
            elif kind == "battlements":
                new = _walk_cressets(r, pieces, door_pts.get(key, ()))
                if not new and not any(p[0] in LIGHT_FITTINGS for p in pieces):
                    # A walk whose fires found no floor clear of its doors (a
                    # short stub between two towers: room_catalog THE
                    # FOOTPRINT LAW) is still lit: a torch on its wall.
                    new = _gate_torches(r, pieces, door_pts.get(key, ()), _classes)[:1]
            else:
                new = _gate_torches(r, pieces, door_pts.get(key, ()), _classes)
        except Exception as exc:
            print(f"[castle_plan] {key} ({kind}): outdoor lights skipped ({exc!r})")
            new = []
        spots.extend((n, x, y, f, True) for n, x, y, f in new)
        for n, x, y, f, added in spots:
            out.append({"room_key": key, "name": n, "x": x, "y": y, "z_level": z,
                        "facing": f, "yaw": None if f is None else math.atan2(f[0], f[1]),
                        "added": added})
    return out


def _court_doors(plan, r, rooms_by_key):
    """A court's doorways: [(x, y, clear_r, half_w, other room's kind, door
    kind)], the plan's entrance too when it opens into this court."""
    key = r["key"]
    out = []
    for dd in plan.get("doors") or ():
        if key not in (dd["a"], dd["b"]):
            continue
        other = dd["b"] if dd["a"] == key else dd["a"]
        dk = dd.get("kind") or "normal"
        if dk == "door":
            dk = "normal"
        out.append((float(dd["x"]), float(dd["y"]), doors.clear_r(dk), doors.half_w(dk),
                    (rooms_by_key.get(other) or {}).get("kind"), dk))
    ent = plan.get("entrance") or {}
    if ent.get("room") == key:
        ek = ent.get("kind", "portal")
        out.append((float(ent["x"]), float(ent["y"]), doors.clear_r(ek), doors.half_w(ek),
                    "outside", ek))
    return out


# The court doors a fire stands by: the keep door (the hall's first) and the
# gate side (the road's).
_KEEP_DOOR_RANK = {"great_hall": 0, "forebuilding": 1, "antechamber": 2, "state_chamber": 3,
                   "council": 3, "chapel": 4, "mural_passage": 5, "servants_hall": 6,
                   "kitchen": 6}
_GATE_RANK = {"outside": 0, "gate_passage": 0, "gatehouse": 1, "porter_lodge": 2}
_DOOR_KIND_RANK = {"portal": 0, "grand": 1, "normal": 2, "small": 3, "gate": 4}


def _court_fires(plan, r, pieces, rooms_by_key):
    """A court's braziers: two — one by the keep door, one on the gate side —
    or one in a small court (under SMALL_COURT_M2; by its gate if it has
    one). Each stands BESIDE its door on open ground: out of every doorway's
    keep-clear circle and off the court's PATHS — the approach before each
    door (its first 3 m into the court, the width of the door and a stride
    either side) and the way from the gate to the keep door — clear of the
    well, the training posts and the benches, off the buildings that ring the
    court, and never within 4 m of the other fire. A door with no such
    ground beside it takes the court's open ground nearest it."""
    from db.room_catalog import BRAZIER, FITTING_R, footprint_gap
    pts, shape = _ring_ccw(r)
    dl = _court_doors(plan, r, rooms_by_key)
    if not dl:
        return []
    gates = [d for d in dl if d[4] in _GATE_RANK]
    gate = (min(gates, key=lambda d: (_GATE_RANK[d[4]], _DOOR_KIND_RANK.get(d[5], 5), d[0], d[1]))
            if gates else None)
    homes = [d for d in dl if d[4] not in _GATE_RANK]
    keep = min(homes, key=lambda d: (_KEEP_DOOR_RANK.get(d[4], 9), _DOOR_KIND_RANK.get(d[5], 5),
                                     d[0], d[1])) if homes else None
    if gate is None and keep is not None:
        rest = [d for d in dl if d is not keep]
        if rest:
            gate = max(rest, key=lambda d: (math.hypot(d[0] - keep[0], d[1] - keep[1]), -d[0], -d[1]))
    if keep is None and gate is not None:
        rest = [d for d in dl if d is not gate]
        if rest:
            keep = max(rest, key=lambda d: (math.hypot(d[0] - gate[0], d[1] - gate[1]), -d[0], -d[1]))
    if shape.area < SMALL_COURT_M2:
        by_doors = [d for d in ((gate, keep) if gates else (keep, gate)) if d is not None]
        want = 1
    else:
        by_doors = [d for d in (keep, gate) if d is not None]
        want = 2
    half = FITTING_R.get(BRAZIER, 0.35)
    boundary = shape.exterior
    from shapely.geometry import Point

    def frame(d):
        """(along the court edge the door is on, into the court)."""
        x, y = d[0], d[1]
        n = len(pts)
        i = min(range(n), key=lambda i: (_seg_dist(x, y, pts[i][0], pts[i][1],
                                                   pts[(i + 1) % n][0], pts[(i + 1) % n][1]), i))
        (ax, ay), (bx, by) = pts[i], pts[(i + 1) % n]
        L = math.hypot(bx - ax, by - ay) or 1.0
        ux, uy = (bx - ax) / L, (by - ay) / L
        return (ux, uy), (-uy, ux)

    frames = [frame(d) for d in dl]
    # the court's paths: each door's approach, and the gate-to-keep way
    lanes = []
    for d, (_u, (ix, iy)) in zip(dl, frames):
        lanes.append((d[0], d[1], d[0] + ix * 3.0, d[1] + iy * 3.0, d[3] + 0.55))
    if keep is not None and gate is not None and keep is not gate:
        lanes.append((keep[0], keep[1], gate[0], gate[1], 1.2))

    def ok(px, py, placed):
        if not _pip(px, py, pts) or boundary.distance(Point(px, py)) < 0.9:
            return False
        for dx, dy, cr, _hw, _k, _dk in dl:
            if math.hypot(px - dx, py - dy) < cr + half:
                return False
        for ax, ay, bx, by, lw in lanes:
            if _seg_dist(px, py, ax, ay, bx, by) < lw + half:
                return False
        for p in pieces:
            if footprint_gap(px, py, p) < half + 0.4:
                return False
        return all(math.hypot(px - q[0], py - q[1]) >= 4.0 for q in placed)

    placed = []
    for d in by_doors:
        if len(placed) >= want:
            break
        x, y, hw = d[0], d[1], d[3]
        (ux, uy), (ix, iy) = frames[dl.index(d)]
        cands = []
        for a in range(8):
            side = hw + 1.0 + 0.5 * a
            for b in range(7):
                inn = 1.3 + 0.5 * b
                for sg in (1.0, -1.0):
                    cost = abs(side - (hw + 1.3)) + abs(inn - 1.8)
                    cands.append((round(cost, 6), 0 if sg > 0 else 1, a, b,
                                  x + ux * side * sg + ix * inn, y + uy * side * sg + iy * inn))
        cands.sort()
        spot = next(((c_[4], c_[5]) for c_ in cands if ok(c_[4], c_[5], placed)), None)
        if spot is None:
            # nowhere beside it: the open ground of the court nearest the door
            bx0, by0, bx1, by1 = shape.bounds
            grid = []
            gx = bx0 + 0.5
            while gx < bx1:
                gy = by0 + 0.5
                while gy < by1:
                    grid.append((round(math.hypot(gx - x, gy - y), 6), gx, gy))
                    gy += 0.5
                gx += 0.5
            grid.sort()
            spot = next(((g[1], g[2]) for g in grid if ok(g[1], g[2], placed)), None)
        if spot is not None:
            placed.append(spot)
    return [(BRAZIER, px, py, None) for px, py in placed]


def _walk_cressets(r, pieces, room_doors):
    """A battlements room's cressets, beside the two braziers it already has:
    one at each CORNER of an open roof (a tower or keep top, wider than
    WALK_MAX_W: a convex turn of 45 degrees or more, pulled a metre in off both
    parapets), one where a WALL WALK turns a corner (a convex turn of 30
    degrees or more between two runs longer than the walk is wide — a walk's
    square end is not a corner — set on the walk's middle line), or, on a
    round tower top with no corner at all, one on its most open ground. A
    straight walk between two towers has none of its own: its two braziers
    light it, and the towers' tops are the settlement tier's. At most four; clear of the stair door, the
    braziers, the watch post, the banner and each other."""
    from db.room_catalog import CRESSET, FITTING_R, footprint_gap
    pts, shape = _ring_ccw(r)
    n = len(pts)
    if n < 3:
        return []
    _c, _a, L, W = _axes(shape)
    thin = W <= WALK_MAX_W
    half = FITTING_R.get(CRESSET, 0.3)
    boundary = shape.exterior
    from shapely.geometry import Point
    doors_ = [(float(d[0]), float(d[1]), float(d[2])) for d in room_doors]

    def ok(px, py, placed):
        if not _pip(px, py, pts) or boundary.distance(Point(px, py)) < 0.55:
            return False
        if any(math.hypot(px - dx, py - dy) < cr + half for dx, dy, cr in doors_):
            return False
        if any(footprint_gap(px, py, p) < half + 0.25 for p in pieces):
            return False
        return all(math.hypot(px - q[0], py - q[1]) >= 2.5 for q in placed)

    corners = []
    for i in range(n):
        (px0, py0), (vx, vy), (px1, py1) = pts[i - 1], pts[i], pts[(i + 1) % n]
        e0 = (vx - px0, vy - py0)
        e1 = (px1 - vx, py1 - vy)
        l0, l1 = math.hypot(*e0), math.hypot(*e1)
        if l0 < 1e-6 or l1 < 1e-6:
            continue
        turn = math.degrees(math.atan2(e0[0] * e1[1] - e0[1] * e1[0], e0[0] * e1[0] + e0[1] * e1[1]))
        if thin:
            # a run, not the walk's end: longer than the walk is wide
            if turn < 30.0 or l0 < W + 0.5 or l1 < W + 0.5:
                continue
            d = W / 2.0
        else:
            if turn < 45.0:
                continue
            d = 1.0
        n0 = (-e0[1] / l0, e0[0] / l0)
        n1 = (-e1[1] / l1, e1[0] / l1)
        bx, by = n0[0] + n1[0], n0[1] + n1[1]
        bl = math.hypot(bx, by)
        if bl < 1e-6:
            continue
        cosh = math.sqrt(max(1e-6, (1.0 + n0[0] * n1[0] + n0[1] * n1[1]) / 2.0))
        t = d / cosh
        corners.append((vx + bx / bl * t, vy + by / bl * t, (bx / bl, by / bl), (e0[0] / l0, e0[1] / l0),
                        (e1[0] / l1, e1[1] / l1)))
    placed = []
    if corners:
        if len(corners) > 4:
            # the four farthest apart: start from the first, then each next
            # the corner farthest from those taken
            take = [corners[0]]
            while len(take) < 4:
                take.append(max((c_ for c_ in corners if c_ not in take),
                                key=lambda c_: min(math.hypot(c_[0] - t_[0], c_[1] - t_[1])
                                                   for t_ in take)))
            corners = [c_ for c_ in corners if c_ in take]
        for cx_, cy_, _bis, u0, u1 in corners:
            if ok(cx_, cy_, placed):
                placed.append((cx_, cy_))
                continue
            # a stair door or a brazier on the corner: slide along either run
            for k in range(1, 9):
                s = 0.4 * k
                hit = next(((cx_ + ux * s * sg, cy_ + uy * s * sg)
                            for ux, uy, sg in ((u1[0], u1[1], 1.0), (u0[0], u0[1], -1.0))
                            if ok(cx_ + ux * s * sg, cy_ + uy * s * sg, placed)), None)
                if hit is not None:
                    placed.append(hit)
                    break
    elif not thin:
        # a round tower top: its most open ground
        bx0, by0, bx1, by1 = shape.bounds
        best, best_key = None, None
        gx = bx0 + 0.25
        while gx < bx1:
            gy = by0 + 0.25
            while gy < by1:
                if ok(gx, gy, placed):
                    clear = min([boundary.distance(Point(gx, gy)) - 0.55]
                                + [math.hypot(gx - dx, gy - dy) - cr for dx, dy, cr in doors_]
                                + [footprint_gap(gx, gy, p) for p in pieces])
                    key = (-round(clear, 6), round(gx, 6), round(gy, 6))
                    if best_key is None or key < best_key:
                        best, best_key = (gx, gy), key
                gy += 0.5
            gx += 0.5
        if best is not None:
            placed.append(best)
    return [(CRESSET, px, py, None) for px, py in placed]


def _gate_torches(r, pieces, room_doors, classes):
    """A gate passage's torch brackets: one per ~8 m of it (at most 3), hung
    on its walls where they stand clearest of the gates at its ends and of
    the watch post. No window is read (the plan's windows are derived from
    the furnishing, and this list must stay a function of the plan alone)."""
    from db.room_catalog import TORCH_BRACKET
    lr = _LitRoom(r, classes, room_doors, None)
    n = passage_light_count(_axes(lr.shape)[2])
    have = list(pieces)
    out = []
    for _ in range(n):
        c = lr.choose(TORCH_BRACKET, have, chosen=[(o[1], o[2]) for o in out], spacing=2.5)
        if c is None:
            break
        out.append((TORCH_BRACKET, c[0], c[1], (c[2], c[3])))
        have.append(out[-1])
    return out


_HALL_DINING = frozenset({"Refectory Table", "Bench", "Chair"})
_HALL_BENCH_GAP_MIN = 0.35


def _asset_shape(name, lx, ly, blob):
    from db.room_catalog import footprint
    yaw = blob.get("yaw") if isinstance(blob, dict) else None
    return footprint(name, float(lx), float(ly), (math.sin(float(yaw)), math.cos(float(yaw))) if yaw is not None else None)


def _hall_needs_bench_heal(assets):
    from db.room_catalog import FIT_TOL, penetration
    bs = [_asset_shape(n, x, y, b) for _i, n, x, y, _z, b in assets if n == "Bench"]
    ts = [_asset_shape(n, x, y, b) for _i, n, x, y, _z, b in assets if n == "Refectory Table"]
    return any(any(penetration(b, t) > FIT_TOL for t in ts) or any(penetration(b, b2) > -_HALL_BENCH_GAP_MIN for b2 in bs[i + 1:]) for i, b in enumerate(bs))


def _hall_from_db(conn, rid, rpoly_s, rz, angle, lx0, ly0, _qrows):
    from shapely import affinity
    from shapely.geometry import Point, Polygon
    try:
        inv = lambda g: affinity.rotate(affinity.translate(g, xoff=-lx0, yoff=-ly0), -angle, origin=(0, 0), use_radians=False)
        poly = inv(Polygon(json.loads(rpoly_s or "[]")[0]))
    except Exception:
        return None
    x1, y1, x2, y2 = poly.bounds
    if x2 - x1 < 4.0 or y2 - y1 < 4.0 or abs(poly.area - (x2 - x1) * (y2 - y1)) > 1.0:
        return None
    dlist, seen = [], set()
    for oid, ep, ek in _qrows(conn, "MATCH (:LocationNode {id: $r})-[e:CONNECTS_TO]->(o:LocationNode) RETURN o.id, e.path, e.kind ORDER BY o.id", {"r": rid}):
        try:
            p = inv(Point(*(float(v) for v in json.loads(ep or "[]")[0][:2])))
        except Exception:
            continue
        k = (round(p.x, 2), round(p.y, 2))
        if k not in seen:
            seen.add(k)
            dlist.append({"a": "great_hall", "b": oid, "x": float(p.x), "y": float(p.y), "kind": ek or "normal"})
    return {"width": x2 - x1, "length": y2 - y1, "entrance": {"room": "", "x": 0.0, "y": 0.0, "kind": "normal"},
            "rooms": [{"key": "great_hall", "name": "Great Hall", "z": int(rz or 0), "rect": [x1, y1, x2, y2], "kind": "great_hall", "beds": []}], "doors": dlist}


def heal_great_hall_benches(conn):
    """Idempotent, geometrically self-detecting repair for materialised Great
    Halls whose benches leapfrogged into tables or crowded back-to-back."""
    import uuid
    from shapely import affinity
    from shapely.geometry import Point, Polygon
    from db.room_catalog import CEILING_HUNG, _WALL_HUNG, pair_allowance, penetration
    from db.noble_lodging import _parse_blob as _pblob, _rows as _qrows
    _special = lambda bd: bool(bd.get("valet") or bd.get("visit_bed") or bd.get("overflow"))
    halls = _qrows(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                   "WHERE f.type = 'Fortification' AND b.type = 'Structure' AND r.type = 'Room' "
                   "AND (r.blob CONTAINS 'great_hall' OR lower(r.name) CONTAINS 'great hall') "
                   "RETURN f.id, b.id, b.local_x, b.local_y, b.elevation, b.blob, b.x, b.y, r.id, r.z_level, r.polygon, r.blob ORDER BY b.id, r.id")
    healed = 0
    for fid, _kid, blx, bly, belev, bblob_s, bx, by, rid, rz, rpoly_s, rblob_s in halls:
        rblob = _pblob(rblob_s)
        plan_key = rblob.get("plan_key") or "great_hall"
        if rblob.get("room_role") != "great_hall" and plan_key != "great_hall":
            continue
        assets = [(a, n, float(x or 0.0), float(y or 0.0), int(z or 0), _pblob(bs)) for a, n, x, y, z, bs in _qrows(
            conn, "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' "
            "RETURN a.id, a.name, a.local_x, a.local_y, a.z_level, a.blob ORDER BY a.id", {"r": rid})]
        if not _hall_needs_bench_heal(assets):
            continue
        bblob = _pblob(bblob_s)
        angle = float(bblob.get("angle", 0.0) or 0.0)
        lx0 = float(blx) if blx is not None and abs(float(blx)) > 1e-6 else float(bblob.get("local_x", 0.0) or 0.0)
        ly0 = float(bly) if bly is not None and abs(float(bly)) > 1e-6 else float(bblob.get("local_y", 0.0) or 0.0)
        elev, wx, wy = float(belev or 0.0), float(bx or lx0 * 0.015), float(by or ly0 * 0.015)
        plan = load_cached_plan(fid)
        pr = next((rm for rm in (plan or {}).get("rooms", []) if rm.get("key") == plan_key), None)
        from_db = pr is None
        if from_db:
            plan, plan_key = _hall_from_db(conn, rid, rpoly_s, rz, angle, lx0, ly0, _qrows), "great_hall"
            if not plan:
                continue
        else:
            try:
                db_poly = Polygon(json.loads(rpoly_s or "[]")[0])
                p_shape = affinity.translate(affinity.rotate(_plan_shape(pr), angle, origin=(0, 0), use_radians=False), xoff=lx0, yoff=ly0)
                if db_poly.centroid.distance(p_shape.centroid) > 0.5 or abs(db_poly.area - p_shape.area) > 1.0:
                    continue
            except Exception:
                continue
        laid, th = [], math.radians(angle)
        ct, st = math.cos(th), math.sin(th)

        def _emit(nm, px, py, z_, _rk, facing=None):
            pt = affinity.translate(affinity.rotate(Point(float(px), float(py)), angle, origin=(0, 0), use_radians=False), xoff=lx0, yoff=ly0)
            bd = {"yaw": math.atan2(float(facing[0]) * ct - float(facing[1]) * st, float(facing[0]) * st + float(facing[1]) * ct)} if facing is not None else {}
            laid.append((nm, float(pt.x), float(pt.y), int(z_), bd))

        _furnish_rooms(plan, lambda k: k, _door_points_by_room(plan), _emit, _MidDraws(), only={plan_key}, lights=False)
        if not (any(nm == "Refectory Table" for nm, *_ in laid) and any(nm == "Bench" for nm, *_ in laid)):
            continue
        new_dining = [_asset_shape(nm, lx, ly, bd) for nm, lx, ly, _z, bd in laid if nm in _HALL_DINING]
        colliding = {nm for _a, nm, lx, ly, _z, bd in assets if nm not in _HALL_DINING and nm not in _WALL_HUNG
                     and nm not in CEILING_HUNG and nm not in ("Banner", "Tapestry", "Dais", "Throne") and not _special(bd)
                     and any(penetration(d, _asset_shape(nm, lx, ly, bd)) > pair_allowance(d, _asset_shape(nm, lx, ly, bd)) for d in new_dining)}
        rep = ({nm for nm, *_ in laid} | colliding) if (colliding and not from_db) else _HALL_DINING
        old_by, new_by, touched = {}, {}, set()
        for aid, nm, _x, _y, _z, bd in assets:
            if nm in rep and not _special(bd):
                old_by.setdefault(nm, []).append(aid)
        for nm, lx, ly, z_, bd in laid:
            if nm in rep:
                new_by.setdefault(nm, []).append((lx, ly, z_, bd))
        for nm in sorted(rep):
            olds, news = old_by.get(nm, []), new_by.get(nm, [])
            for i, (lx, ly, z_, bd) in enumerate(news):
                bj = json.dumps(bd)
                if i < len(olds):
                    conn.execute("MATCH (a:LocationNode {id: $a}) SET a.local_x = $lx, a.local_y = $ly, a.z_level = $z, a.blob = $b",
                                 {"a": olds[i], "lx": lx, "ly": ly, "z": z_, "b": bj})
                    touched.add(olds[i])
                else:
                    aid = f"loc_{uuid.uuid4()}"
                    conn.execute("CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', x: $x, y: $y, elevation: $e, local_x: $lx, local_y: $ly, "
                                 "width: 0.0, height: 0.0, z_level: $z, polygon: '[]', footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
                                 {"id": aid, "n": nm, "x": wx, "y": wy, "e": elev, "lx": lx, "ly": ly, "z": z_, "b": bj})
                    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) CREATE (r)-[:CONTAINS]->(a)", {"r": rid, "a": aid})
            for aid in olds[len(news):]:
                conn.execute("MATCH (a:LocationNode {id: $a}) DETACH DELETE a", {"a": aid})
                touched.add(aid)
        for mname, load, save, hit in (
            ("pose_book", lambda m: m._load(conn), lambda m, d: m._save(conn, d),
             lambda m, rec: rec.get("room") == rid and m.split_slot(rec.get("station"))[0] in touched),
            ("pose_store", lambda m: m.load_poses(conn), lambda m, d: m.save_poses(conn, d),
             lambda _m, p: p.get("ref") == rid and str(p.get("station") or "").split(":", 1)[0] in touched),
        ) if touched else ():
            try:
                mod = __import__(f"db.{mname}", fromlist=[mname])
                data = load(mod)
                drop = [c for c, v in data.items() if isinstance(v, dict) and hit(mod, v)]
                if drop:
                    [data.pop(c, None) for c in drop]
                    save(mod, data)
            except Exception:
                pass
        healed += 1
    return healed
