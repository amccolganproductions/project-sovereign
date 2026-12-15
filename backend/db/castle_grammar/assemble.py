"""The assembler: roll, lay, finish, audit, retry.

``solve(fort_id, manifest, names, faith_id)`` is what ``castle_plan.solve_plan``
calls. It picks an archetype for the tier, seeds ONE ``random.Random`` from the
plan seed, lets the archetype lay its rooms in its own local frame, and then
finishes the plan under the grammar's laws:

1. mirror east-west when the archetype rolled it (the gate stays south);
2. centre the frame on the rooms' bbox (validate_plan's bounds, emit's rotation);
3. stamp ``windows``/``outer`` on every room from geometry (courts at every z,
   shared, outer — exclusive and ordered);
4. ``_audit``: the invariants ``validate_plan`` is blind to — every door on a
   shared span, every stair pair stacked, every court within the nav cap,
   every ``outer`` a letter, every essential role present (or waived by the
   archetype), the name laws, the reserved plan keys;
5. ``validate_plan`` itself, untouched.

Any failure re-rolls with ``seed ^ (k << 20)`` for k = 0..RETRIES in STRICT
order — determinism across boots is a contract, not a nicety: two boots of the
same world must agree on what a castle looks like. The winning seed is what
``plan["seed"]`` stores and what emit's furnishing keys on. Only after every
attempt fails does ``castle_plan.build_castle_plan`` fall back to the legacy
synthetic tower, and it also catches EXCEPTIONS from here (an exception used
to reach generate_on_demand and turn the castle into a generic house).
"""
from __future__ import annotations

import copy
import functools
import math
import random
import zlib
from typing import Callable

from . import geometry as G
from . import arch_tower
from . import doors
from . import strips

RETRIES = 6
COURT_CAP_M = 40.0
GROUNDS_FACTOR = 2.2
NAME_LAW_WORDS = ("Solar", "Council", "Gaol", "Great Hall", "Chapel", "Courtyard")
RESERVED_PLAN_KEYS = ("solar", "courtyard", "great_hall", "kitchen", "gate_passage", "council")

Archetype = Callable[..., dict]

# The registry by tier: (name, weight, module) — each module is a file of its
# own under db/castle_grammar exposing ``solve(fort_id, manifest, names, rng,
# seed, faith_id=None) -> plan``. Modules are imported lazily and a missing one
# is skipped with one warning, so archetypes can be authored in parallel
# without anyone editing this file. Tiers with no registered archetype fall to
# the legacy solvers in castle_plan (the quadrangle at 3+ until D/F and G/H).
REGISTRY: dict[int, list[tuple[str, float, str]]] = {
    1: [("tower", 1.0, "arch_tower")],
    2: [("tower", 1.0, "arch_tower"),
        ("hall_tower", 1.0, "arch_hall_tower"),
        ("manor", 1.0, "arch_manor"),
        ("long_house", 0.8, "arch_long_house")],
    3: [("courtyard_house", 1.0, "arch_courtyard"),
        ("h_plan", 1.0, "arch_hplan"),
        ("double_court", 1.0, "arch_double_court"),
        ("enclosure", 1.2, "arch_enclosure"),
        ("long_house", 0.8, "arch_long_house")],
    4: [("multi_ward", 1.0, "arch_multi_ward"),
        ("palace", 1.0, "arch_palace"),
        ("enclosure", 1.0, "arch_enclosure")],
    5: [("multi_ward", 1.0, "arch_multi_ward"),
        ("palace", 1.0, "arch_palace"),
        ("enclosure", 1.0, "arch_enclosure")],
}
_warned: set[str] = set()


def archetypes_for(tier: int) -> list[tuple[str, float, Archetype]]:
    import importlib
    out = []
    for name, weight, module in REGISTRY.get(tier, []):
        try:
            mod = importlib.import_module(f"db.castle_grammar.{module}")
            out.append((name, weight, mod.solve))
        except Exception as exc:
            if module not in _warned:
                _warned.add(module)
                print(f"[castle_plan] archetype {name} unavailable ({exc!r}); skipped")
    return out


def handles(tier: int) -> bool:
    return bool(archetypes_for(int(tier)))


def _seed_for(fort_id: str, attempt: int) -> int:
    from db.castle_plan import PLAN_SEED_VERSION
    base = zlib.crc32(f"{fort_id}|plan|{PLAN_SEED_VERSION}".encode()) & 0xFFFFFFFF
    return (base ^ (attempt << 20)) & 0xFFFFFFFF


def _pick_archetype(tier: int, rng: random.Random, env: dict | None = None,
                    log: Callable[[str], None] = print) -> tuple[str, Archetype]:
    """The tier's weighted draw: ONE rng.random(). (PLAN_CT D4, CT-3) an `env` with a `ground` weights the pool
    BEFORE that draw (castle_spot.pick_weight: room on the ground, its affinity, the county's wealth); nothing is
    resized or swapped after it. No ground: today's draw byte for byte."""
    options = archetypes_for(tier)
    if not options:
        raise RuntimeError(f"no archetype available for tier {tier}")
    gr = (env or {}).get("ground")
    if gr:
        from db import castle_spot
        cw = float((env or {}).get("county_wealth", 1.4))
        more = [o for o in archetypes_for(3) if o[0] in castle_spot.BORROW] if int(tier) == 2 else []
        # (PLAN_CT2 P1) + the tier-3 designs a rich flat/river seat may borrow (weight 0 elsewhere, never the fallback)
        heavy = [(n, w * castle_spot.pick_weight(gr, tier, cw, n), fn) for n, w, fn in options + more]
        live = [o for o in heavy if o[1] > 0.0]
        if not live:
            # (PLAN_CT2 T9) nothing the ground holds is drawable (its fits name no house of this tier): the tier's
            # SMALLEST, never the unweighted pool - that drew a 76 x 123 m double_court on a crag, its turn 0
            small = castle_spot.smallest(tier)
            live = [o for o in options if o[0] == small] or options
            log(f"[castle_plan] the ground's fits {sorted(gr.get('fits') or {})} hold no tier-{tier} house: the smallest ({small})")
        options = live
    total = sum(w for _, w, _ in options)
    roll = rng.random() * total
    acc = 0.0
    for name, w, fn in options:
        acc += w
        if roll <= acc:
            return name, fn
    return options[-1][0], options[-1][2]


def ground_of(fort_id: str, tier: int, envelope: dict | None, site_src: dict | None) -> dict | None:
    """(CT-3) The ground a castle's pick reads - one source for solve and the two pre-plan predictors
    (castle_envelope.predicted_walled_at_birth, household_generator._gaoler_quota): the envelope's stamped `ground`
    (a town seat's spot, D9), else the one castle_plan.solve_plan settled on `site_src` before any re-solve, else a
    LONE crown_rule >= 2 fort's own (castle_spot.lone_ground: no town junctions, or a fitted joint, which keeps its
    first build's reserve). None (an old world, rule 1, an envelope-less solve): today's draw."""
    if envelope is None:
        return None
    if envelope.get("ground"):
        return _tier_ground(str(fort_id), int(tier), envelope["ground"], site_src)
    src = site_src or {}
    if "ground" in src:
        return src["ground"]
    st, jt = src.get("setting"), src.get("joint") or {}
    if not isinstance(st, dict) or int(st.get("crown_rule") or 0) < 2 or (jt.get("junctions") and not jt.get("fit")):
        return None
    import json
    import copy
    return copy.deepcopy(_lone_ground(str(fort_id), int(tier), json.dumps(st, sort_keys=True),
                                      json.dumps(jt or None, sort_keys=True)))


_TIER_FITS: dict = {}


def _tier_ground(fort_id, tier, gr, site_src):
    """(PLAN_CT2 T9) A town seat's stamped ground whose `fits` were read for ANOTHER tier (the forge's: the player's own
    Duke or King seat on a Count start, a tier changed since) re-read for this one on the same spot: castle_spot.
    packet_fits on the seat's ground packet (site_src's, else the one kept beside the plan). A ground already read for
    the tier (every seat whose tier held since the forge) is returned as it is; no packet: as it is (the pick then
    takes the tier's smallest, never the unweighted pool)."""
    from db import castle_spot
    if not (gr.get("fits") or {}) or castle_spot.holds(gr["fits"], tier):
        return gr
    pk = (site_src or {}).get("packet")
    pk = pk() if callable(pk) else pk
    if not isinstance(pk, dict):
        from db import castle_site
        pk = castle_site.load_packet(fort_id)
    if not isinstance(pk, dict) or not pk.get("k"):
        return gr
    key = (fort_id, tier, round(float(pk["k"][0]), 1), round(float(pk["k"][1]), 1))
    if key not in _TIER_FITS:
        _TIER_FITS[key] = castle_spot.packet_fits(pk, tier)
        print(f"[castle_plan] {fort_id}: its spot's fits {sorted(gr['fits'])} were read for another tier; "
              f"re-read for tier {tier}: {sorted(_TIER_FITS[key])}")
    return dict(gr, fits=copy.deepcopy(_TIER_FITS[key]))


@functools.lru_cache(maxsize=256)
def _lone_ground(fort_id, tier, st, jt):
    import contextlib
    import io
    import json
    from db import castle_spot
    with contextlib.redirect_stdout(io.StringIO()):
        return castle_spot.lone_ground(fort_id, json.loads(st), json.loads(jt), tier)


def _ground_or_none(fort_id, tier, envelope, site_src, log=print):
    try:
        return ground_of(fort_id, tier, envelope, site_src)
    except Exception as exc:  # noqa: BLE001  (a ground that cannot be read costs the castle its weighting only)
        log(f"[castle_plan] {fort_id}: the castle's ground could not be read ({exc!r}); the tier's draw")
        return None


def first_pick(fort_id: str, tier: int, envelope: dict | None = None, site_src: dict | None = None) -> str:
    """The archetype the grammar's first attempt draws (_seed_for(fort_id, 0)) on the castle's ground, as solve does."""
    gr = _ground_or_none(fort_id, tier, envelope, site_src, lambda _m: None)
    env = {"county_wealth": (envelope or {}).get("county_wealth", 1.4), "ground": gr} if gr else None
    return _pick_archetype(int(tier), random.Random(_seed_for(str(fort_id), 0)), env, lambda _m: None)[0]


def _stamp_faith(plan: dict, faith_id) -> None:
    """Stamp top-level `plan['faith']` and apply faith-appropriate chapel naming
    once for every grammar archetype (some archetypes only set `style['faith']`
    and leave their chapel room named 'Chapel', causing `castle_plan` to fall
    back to Christian furniture and a Christian room title)."""
    if faith_id is None and isinstance(plan.get("style"), dict):
        faith_id = plan["style"].get("faith")
    plan["faith"] = faith_id
    if isinstance(plan.get("style"), dict) and "faith" not in plan["style"]:
        plan["style"]["faith"] = faith_id
    if not faith_id:
        return
    try:
        from db import religion_catalog as _cat
        chapel_nm = _cat.castle_chapel_name(faith_id)
        grp = _cat.get(faith_id).get("group", "christian")
    except Exception:
        return
    quirks = (plan.get("style") or {}).get("quirks") or ()
    for r in plan.get("rooms", ()):
        if r.get("kind") != "chapel":
            continue
        if (r.get("name") or "") == "Chapel":
            if chapel_nm:
                r["name"] = chapel_nm
            if "relic_chapel" in quirks:
                if grp == "pagan":
                    r["name"] = "The Idol-Hoard"
                elif grp == "christian" and "Chapel" in (r.get("name") or ""):
                    r["name"] = "Chapel of the Relic"
                r["fancy"] = 2


def solve(fort_id: str, manifest: dict, names: dict, faith_id=None,
          log: Callable[[str], None] = print,
          envelope: dict | None = None, site_src: dict | None = None) -> dict:
    """The grammar's solve. Raises RuntimeError with every attempt's reason
    when no attempt survives; never returns an unaudited plan."""
    from db.castle_plan import validate_plan

    tier = int(manifest["tier"])
    reasons = []
    # (CT-3) the ground weights every attempt's pick (an attempt that fails still re-draws among what fits)
    gr = _ground_or_none(fort_id, tier, envelope, site_src, log)
    pick_env = {"county_wealth": envelope.get("county_wealth", 1.4), "ground": gr} if gr else None
    blind_moat = None
    for attempt in range(RETRIES + 1):
        seed = _seed_for(fort_id, attempt)
        rng = random.Random(seed)
        name, fn = _pick_archetype(tier, rng, pick_env, log)
        try:
            plan = fn(fort_id, manifest, names, rng, seed, faith_id=faith_id)
            # THE RANK RULE (ranks.py), every archetype: the council and the
            # solar take the largest spaces on their storey that hold them
            from .ranks import deal as _deal_by_rank
            _deal_by_rank(plan["rooms"], plan["doors"])
            _stamp_faith(plan, faith_id)
            src_a = site_src
            if gr:
                # (D4) a moat site, an island or a spit always comes out wet (the archetype's own roll still drawn);
                # the frame's turn (the house's door bearing on its ground: 0 on a lone castle) rides to the site
                fit_a = (gr.get("fits") or {}).get(name) or {}
                if fit_a.get("moat", gr.get("moat")) and isinstance(plan.get("style"), dict):
                    plan["style"]["moat"] = True
                elif isinstance(plan.get("style"), dict) and not plan["style"].get("moat"):
                    # (terrain-reds) the ground re-weights the HOUSE, never the moat: a castle whose ground-blind solve
                    # (the house it would be without the ground) rolls a moat keeps it whatever house the ground picks
                    # (73a717_w's wet river moat, bbb017a0's ditch: lost with the new house's own roll). The ground
                    # still answers wet or dry (castle_moat)
                    if blind_moat is None:
                        try:
                            blind_moat = bool((solve(fort_id, manifest, names, faith_id, lambda _m: None,
                                                     {k: v for k, v in envelope.items() if k != "ground"},
                                                     {**(site_src or {}), "ground": None}).get("style") or {}).get("moat"))
                        except Exception:  # noqa: BLE001  (no ground-blind house solves: no moat to keep)
                            blind_moat = False
                    if blind_moat:
                        plan["style"].update(moat=True, moat_blind=True)    # (castle_plan: it yields to an outbuilding)
                src_a = {**(site_src or {}), "turn": float(fit_a.get("turn_deg") or 0.0)}
            # THE CELL BLOCK (Realm Statecraft 2.4): the gaol is cut into a
            # passage and its cells here, once, for every archetype. Geometry
            # only, no rng draw. Cells never cost a castle: a carved plan that
            # fails where the plain one passes is taken plain (one gaol room,
            # as every castle had before), and says so.
            import copy
            from . import cells as _cells
            from . import curtain
            env_wrap = envelope
            if envelope is not None and "walled_at_birth" not in envelope:
                from db.castle_envelope import WEALTH_MID, wall_decision
                cw = float(envelope.get("county_wealth", WEALTH_MID))
                env_wrap = {
                    **envelope,
                    "walled_at_birth": wall_decision(fort_id, tier, cw, name),
                }
            plain = copy.deepcopy(plan)
            try:
                n_cells = _cells.carve_plan(plan, name)
            except Exception as exc:     # a carving bug costs the cells only
                log(f"[castle_plan] {fort_id}: {name} cell block skipped ({exc!r})")
                plan, n_cells = copy.deepcopy(plain), 0
            # a castle that is not a ring of its own may stand in a walled
            # bailey (curtain, corner towers, gatehouse, yards); no rng draw
            sited, plan = _site_wrap(fort_id, plan, seed, manifest, env_wrap, src_a, log)
            if not sited:
                curtain.wrap(plan, seed, manifest, envelope=env_wrap)
                finish(plan)
            problems = audit(plan, manifest) + validate_plan(plan)
            if problems and n_cells:
                sited, plain = _site_wrap(fort_id, plain, seed, manifest, env_wrap, src_a, log)
                if not sited:
                    curtain.wrap(plain, seed, manifest, envelope=env_wrap)
                    finish(plain)
                plain_problems = audit(plain, manifest) + validate_plan(plain)
                if not plain_problems:
                    log(f"[castle_plan] {fort_id}: {name} cell block dropped "
                        f"({problems[:2]}); the gaol stands whole")
                    plan, problems = plain, []
            if not problems:
                # THE HOUSEHOLD BEDS: a layout that cannot stand its sleepers' beds
                # fails the attempt and the next is drawn (castle_placement_audit.beds_short)
                from db.castle_placement_audit import beds_short
                problems = beds_short(plan, manifest)
        except Exception as exc:  # an archetype bug is a failed attempt, not a crash
            problems = [f"exception {type(exc).__name__}: {exc}"]
        if not problems:
            _dedupe_names(plan, names)
            plan["attempt"] = attempt
            log(f"[castle_plan] {fort_id}: archetype={name} storeys={plan.get('storeys')} "
                f"{plan['width']}x{plan['length']} attempt={attempt}")
            return plan
        reasons.append(f"attempt {attempt} ({name}): {problems[:3]}")
    raise RuntimeError("; ".join(reasons))


def _site_wrap(fort_id, plan, seed, manifest, env, src, log):
    """``_site_wrap_on``, never raising: a throw on the ground's path (a GEOS TopologyException,
    a bad reading) would fail the whole attempt and so change the archetype - the P2 lesson -
    where the legacy wrap of the same attempt stands. The plan is untouched by a throw (the
    ground's path works on copies), so the legacy ring is taken, with a note."""
    try:
        got = _site_wrap_on(fort_id, plan, seed, manifest, env, src, log)
    except Exception as exc:
        log(f"[castle_plan] {fort_id}: the curtain on its ground threw ({exc!r}); the legacy ring")
        got = (False, plan)
    st = (src or {}).get("setting")
    if not got[0] and isinstance(st, dict) and st.get("crown_rule"):
        # (review B3) a crowned wrap that fails for ANY reason (the curtain cannot follow the crown, the grounds will
        # not settle, the castle would stand off its ground, an audit, a throw) is tried again without its crown:
        # the castle keeps its centre on its own ground rather than falling to the flat legacy ring
        return _site_wrap(fort_id, plan, seed, manifest, env,
                          {**src, "setting": {k: v for k, v in st.items() if k != "crown_rule"}}, log)
    return got


def _site_wrap_on(fort_id, plan, seed, manifest, env, src, log):
    """(P4c C3, A5) ``plan`` walled on its own ground and finished: the castle's site
    (castle_site) read at the pre-wrap grounds size; when finish grows the grounds, read again
    at the grown size and the plan wrapped again from its pre-wrap copy (at most six times),
    so the curtain stands on the reading the scene is drawn from. The site (its reading, no
    heightfield) rides on the plan as ``plan["site"]`` and the grounds size is the site's.
    (False, plan untouched) when there is no site (an old world, no envelope), the shaped plan
    fails the audit, would stand off its ground, or the legacy wrap of the same attempt fails:
    the caller's legacy wrap then runs, so the ground never changes an archetype or a room."""
    import copy
    if not (src and env is not None and isinstance(src.get("setting"), dict)):
        return False, plan
    from db import castle_site
    from db.castle_plan import validate_plan
    from . import curtain
    pre, size = copy.deepcopy(plan), math.ceil(float(plan.get("grounds_size") or 0.0))
    jt0 = src.get("joint") or {}
    pin = 1.0
    if jt0.get("fit") and jt0.get("grounds_size"):
        # (review B1) a fitted castle rebuilt is read at the grounds size its first build settled at (castle_fit.ensure
        # kept it): the ground is drawn per size, so another size is another hill (FIT-2b: loc_44d7's gate moved 37 m).
        # Its ward redrawn on the fitted joint may ask a few metres more (2bf19622: 298 of 296): the size holds unless
        # it asks a tenth more (then the castle has outgrown its fit and is read anew)
        size, pin = max(size, int(round(float(jt0["grounds_size"])))), 1.1
    # (CT-1b) the solved house's bbox: the room a crown_rule >= 2 castle's scored seat must hold (others ignore it)
    hb0 = G.bbox(list(G.shape_of(r).bounds) for r in pre["rooms"] if int(r["z"]) >= 0)
    foot = (hb0[2] - hb0[0], hb0[3] - hb0[1]) if hb0 is not None else None
    jt_s = src.get("joint")
    if src.get("packet") and "turn" in src and isinstance(jt_s, dict):
        # (PLAN_CT D4/S3, CT-5) a rule-2 seat's frame turns to its ground: this attempt's house's `fits` turn rides on
        # the joint, so castle_site.frame_turn turns the whole frame (the door's -z to the turn, the gate's facing
        # approach - turn); a lone castle (no packet) stays unturned
        jt_s = dict(jt_s, turn_deg=round(float(src["turn"]), 1))
    for _ in range(6):        # (fix round (c): three left two of the fixtures unsettled)
        site = castle_site.site(fort_id, src["setting"], size, jt_s, foot, ground=src.get("packet"))
        if site is None:
            return False, pre
        site.pop("hf", None)
        p = copy.deepcopy(pre)
        curtain.wrap(p, seed, manifest, envelope={**env, "site": site})
        finish(p)
        if float(p["grounds_size"]) <= site["grounds_size"] * pin:
            break
        # (the ground is read anew at the grown size, with a little room, and walled again: the
        # curtain stands on the very reading the scene is drawn from)
        size = max(size + 1, math.ceil(1.04 * float(p["grounds_size"])))
    else:
        log(f"[castle_plan] {fort_id}: the grounds would not settle on their ground; the legacy ring")
        return False, pre
    cur = (p.get("style") or {}).get("curtain") or {}
    if (site["reading"].get("crown") and p.get("curtain") and cur.get("mode") != "site"
            and p.get("archetype") not in curtain.RING_ARCHES):
        # (FIT-1a) a curtain that cannot follow its crown's ground: the castle stands where it stood
        log(f"[castle_plan] {fort_id}: the curtain could not follow the crown's ground; the castle keeps its centre")
        return False, pre           # (_site_wrap walls it again without the crown: review B3)
    site["shift"] = [0.0, 0.0]
    kc, half = site["reading"].get("crown"), float(site["grounds_size"]) / 2.0
    # (FIT-1a) a keep with no fitted curtain (unwalled, or a ring house) on a crowned site stands on its crown
    house = (cur.get("house") if cur.get("mode") == "site" else
             [kc[0] - half, kc[1] - half] if kc and (not p.get("curtain") or p.get("archetype") in curtain.RING_ARCHES)
             else None)
    if house is not None:
        # the scene's frame against the reading's: where the house was fitted against where
        # finish's centring put it. A joined castle's junctions fix its outline, so its window
        # onto the town moves instead (castle_site.scene_ground crops the town's ground there);
        # a castle standing apart must land where it was fitted
        hb = G.bbox(list(G.shape_of(r).bounds) for r in p["rooms"]
                    if int(r["z"]) >= 0 and not curtain.is_curtain_room(r, p.get("archetype"))
                    and r["key"] != p["entrance"]["room"])
        if cur.get("mode") != "site":
            # (review B2) an unwalled keep or a ring house on its crown: the house itself inside a joined castle's reserved
            # square (curtain.crown_holds; no wall stands on its clearance), else no crown (_site_wrap walls it again without)
            from shapely.geometry import box
            w2, l2 = (hb[2] - hb[0]) / 2.0, (hb[3] - hb[1]) / 2.0
            if not curtain.crown_holds(site.get("joint") or {}, box(kc[0] - w2, kc[1] - l2, kc[0] + w2, kc[1] + l2)):
                log(f"[castle_plan] {fort_id}: the crowned house leaves its reserved square; the castle keeps its centre")
                return False, pre
        site["shift"] = [round((hb[0] + hb[2]) / 2.0 - house[0], 2),
                         round((hb[1] + hb[3]) / 2.0 - house[1], 2)]
        # (P4c look fix L3: a castle on its brink was walked there - its scene's window follows it)
        # (PLAN_ESTATES E1) an estate castle's ground runs on round it: the scene's window follows the fitted house, as a
        # brink castle's does - (review) only while the moved window stays on the packet cut for it (`box`, on the estate)
        g_, sz = site.get("ground") or {}, float(site["grounds_size"])
        on_pk = bool(g_.get("estate") and g_.get("box") and all(
            g_["box"][i] <= g_["k"][i] - abs(site["shift"][i]) - sz / 2.0 and g_["k"][i] + abs(site["shift"][i]) + sz / 2.0
            <= g_["box"][i + 2] for i in (0, 1)))
        if (cur.get("mode") == "site" and not site.get("joint") and not cur.get("brink")
                and not on_pk and max(map(abs, site["shift"])) > 3.0):
            log(f"[castle_plan] {fort_id}: the curtain would stand {site['shift']} m off its ground; the legacy ring")
            return False, pre
    problems = audit(p, manifest) + validate_plan(p)
    if problems:
        log(f"[castle_plan] {fort_id}: the curtain on its ground fails ({problems[:2]}); the legacy ring")
        return False, pre
    # THE P2 LESSON: the ground never decides an attempt. Where the legacy wrap of this attempt
    # fails its audit the attempt fails here too, so the next archetype is the legacy one's.
    leg = copy.deepcopy(pre)
    curtain.wrap(leg, seed, manifest, envelope=env)
    finish(leg)
    if audit(leg, manifest) + validate_plan(leg) or bool(leg.get("curtain")) != bool(p.get("curtain")):
        return False, pre           # (nor the walled outcome: a ring the legacy could not seat)
    p["site"] = site
    if "turn" in src:
        site["turn_deg"] = round(float(src["turn"]), 1)     # (CT-3, D4: castle_envelope.castle_fit carries it on)
    p["grounds_size"] = float(site["grounds_size"])
    if site["reading"].get("seat") and (p.get("style") or {}).get("moat"):
        try:
            _seat_ditch(fort_id, p, env)
        except Exception as exc:  # noqa: BLE001  (the ditch's check never costs the castle its ground)
            log(f"[castle_plan] {fort_id}: the seat's ditch check threw ({exc!r}); the fuller ditch kept")
    return True, p


def _seat_ditch(fort_id, plan, env):
    """(CT-1b, PLAN_CT S5) A scored seat's fuller ditch (castle_moat._ditch: open only on its defended bearings) keeps
    every outbuilding and every door's road the old rule's ditch keeps on the grounds as laid (castle_plan._lot_names'
    way: the site's own natural ground); else the longest arc about the gate's bearing that does - `ditch_arc` on
    the reading's seat, a half-angle, or "old" (the old rule) where none does."""
    import collections
    import contextlib
    import copy
    import io
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union
    from db import castle_grounds as cg
    from db import castle_plan as cp
    from db import castle_site as cs

    def cost(arc, near=False):
        q = cp._stamp_envelope_meta(copy.deepcopy(plan), fort_id, env)
        if arc is not None:
            q["site"]["reading"]["seat"]["ditch_arc"] = arc
        if near:
            q["site"]["reading"]["seat"]["ditch_near"] = True
        with contextlib.redirect_stdout(io.StringIO()):
            nat = cs.natural_ground(fort_id, q["site"]["setting"], q, int(round(float(q["grounds_size"]))))
            lay = cg.build_castle_grounds_layout(fort_id, fort_id, 0.0, 0.0, plan=q, envelope=dict(env),
                                                 ground=nat[0] if nat else None)
        net = unary_union([LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]) for r in lay.get("roads") or []])
        lost = {b["name"] for b in lay["buildings"] if b.get("shape") == "rect" and b["name"] != "Keep" and (
            net.is_empty or net.distance(Point(b["x"] + math.sin(math.radians(b.get("angle") or 0.0)) * (b["l"] / 2.0 + cg.DOOR_STAND),
                                               b["z"] - math.cos(math.radians(b.get("angle") or 0.0)) * (b["l"] / 2.0 + cg.DOOR_STAND))) > 2.5)}
        return collections.Counter(b["name"] for b in lay["buildings"]), lost
    old = cost("old")
    # (ct2-ct1bp) the whole ring at its unmoved berm (`ditch_near`: castle_moat drops DITCH_OUT_M) before a partial arc of
    # the moved one: the farther ring costing a lot used to narrow the arc, fbf23122 covering 0.75 of its open bearings
    for arc, near in ((None, False), (None, True), (135.0, False), (90.0, False), (55.0, False)):
        got = cost(arc, near)
        if not (old[0] - got[0]) and got[1] <= old[1]:
            break
    else:
        arc, near = "old", False
    if arc is not None:
        plan["site"]["reading"]["seat"]["ditch_arc"] = arc
    if near:
        plan["site"]["reading"]["seat"]["ditch_near"] = True


def _shared_span(a: dict, b: dict) -> float:
    if G.has_shape(a) or G.has_shape(b):
        try:
            from shapely.geometry import LineString, MultiLineString
            sa, sb = G.shape_of(a), G.shape_of(b)
            inter = sa.boundary.buffer(G.EPS).intersection(sb.boundary)
            if inter.is_empty:
                return 0.0
            lines = []
            if isinstance(inter, LineString):
                lines = [inter]
            elif isinstance(inter, MultiLineString):
                lines = list(inter.geoms)
            else:
                for g in getattr(inter, "geoms", []):
                    if isinstance(g, LineString):
                        lines.append(g)
            if not lines:
                return 0.0
            return float(max(lines, key=lambda l: l.length).length)
        except Exception:
            return 0.0
    se = G.shared_edge(a["rect"], b["rect"])
    if se is None:
        return 0.0
    return float(max(0.0, se[3] - se[2]))


def _is_corridor_end(r: dict, span: float) -> bool:
    w, l = G.w_of(r["rect"]), G.l_of(r["rect"])
    short = min(w, l)
    return abs(span - short) < 0.25 and (r.get("kind") in strips.NARROW_EXEMPT or short < 2.6)


def place_door(d: dict, a: dict, b: dict, seed) -> None:
    """Seat door `d` between rooms `a` and `b` (one storey) on their shared
    span: its kind from the two rooms and the span, its x/y on the span, and
    `span` True/False for the audit. finish's own door pass; db/castle_lofts
    seats the doors it adds with it too."""
    span = _shared_span(a, b)
    if d.get("kind") == "gate":
        kind = "gate"
    else:
        a_k = a.get("kind")
        b_k = b.get("kind")
        a_is_gp = a_k == "gate_passage"
        b_is_gp = b_k == "gate_passage"
        a_is_cy = a_k == "courtyard" or a.get("key") == "courtyard"
        b_is_cy = b_k == "courtyard" or b.get("key") == "courtyard"

        if (a_is_gp and b_is_cy) or (b_is_gp and a_is_cy):
            kind = "portal"
        elif ((a_k in doors.GRAND_KINDS and span >= doors.GRAND_MIN_SPAN and G.area(a["rect"]) >= doors.GRAND_MIN_AREA) or
              (b_k in doors.GRAND_KINDS and span >= doors.GRAND_MIN_SPAN and G.area(b["rect"]) >= doors.GRAND_MIN_AREA)):
            kind = "grand"
        elif (a_k in doors.SMALL_ALWAYS or b_k in doors.SMALL_ALWAYS
              or (a_k in doors.SMALL_KINDS and b_k in doors.SMALL_KINDS)
              or span < doors.SMALL_MAX_SPAN):
            kind = "small"
        else:
            kind = "normal"
        kind = doors.downgrade(kind, span)
        d["kind"] = kind

    if (span < doors.OFFSET_MIN_SPAN
            or kind in ("portal", "grand", "gate")
            or _is_corridor_end(a, span)
            or _is_corridor_end(b, span)):
        at = 0.5
    else:
        margin = doors.half_w(kind) + doors.OFFSET_EXTRA_MARGIN
        choice = zlib.crc32(f"{seed}:{d['a']}:{d['b']}".encode()) % 3
        at = (0.5, margin / span, 1.0 - margin / span)[choice]

    if G.has_shape(a) or G.has_shape(b):
        pt = G.shared_segment_point(a, b, min_span=0.9, at=at)
    else:
        pt = G.door_point(a["rect"], b["rect"], min_span=0.9, at=at)
    if pt:
        d["x"], d["y"] = pt
        d["span"] = True
    else:
        d["span"] = False


def finish(plan: dict) -> None:
    """Mirror, centre, stamp edges, tidy. Idempotent on an already-finished plan
    except for the mirror flag, which it consumes."""
    if plan.pop("_mirror", False):
        G.mirror_x_plan(plan)
    w, l = G.centre_plan(plan)
    plan["width"], plan["length"] = w, l
    plan.setdefault("courts", [])
    # legacy single-court readers (emit's window pass until it is rewritten)
    if plan["courts"] and not plan.get("court"):
        plan["court"] = [round(v, 3) for v in G.court_shape(plan["courts"][0]).bounds]
    G.apply_edges(plan)
    for r in plan["rooms"]:
        r.pop("sides", None)
    # every door must sit on a real shared span: recompute from geometry, and
    # let the audit catch the ones that have none
    by_key = {r["key"]: r for r in plan["rooms"]}
    seed = plan.get("seed", 0)
    for d in plan["doors"]:
        a, b = by_key.get(d["a"]), by_key.get(d["b"])
        if a and b and a["z"] == b["z"]:
            place_door(d, a, b, seed)
    if "grounds_size" in plan:
        # 2.2x: the bailey template is PROPORTIONAL (curtain at 0.17-0.83 of size,
        # outbuildings at 0.22-0.78); at 1.8x the side lots have no ground left
        plan["grounds_size"] = max(float(plan["grounds_size"]), GROUNDS_FACTOR * max(w, l))


def audit(plan: dict, manifest: dict | None = None) -> list[str]:
    """The invariants validate_plan cannot see. Returns problems (empty = ok).
    With the manifest: every roster owner (requirements AND pallets) must be
    in some room's owner_cids — validate_plan only checks beds >= owners per
    room, so an archetype that never deals a requirement passes it while 19
    servants sleep nowhere (the double court did exactly that)."""
    out: list[str] = []
    rooms = plan["rooms"]
    if manifest is not None:
        want: set = set()
        for r in manifest.get("requirements", []):
            if r.get("kind") != "guest_chamber":
                want.update(r.get("owners", []))
        for x in manifest.get("pallets", []):
            want.update(x.get("owners", []))
        have: set = set()
        for r in rooms:
            have.update(r.get("owner_cids", []))
        # a noble the plan had no room for, noted for noble_lodging to lodge
        # at load (castle_plan THE NOBLE SPILL) — never bedded in the dorm
        from db.castle_plan import lodged_at_load
        have.update(lodged_at_load(rooms))
        if want - have:
            out.append(f"{len(want - have)} owners unhoused")
    by_key = {r["key"]: r for r in rooms}
    # doors on shared spans
    for d in plan["doors"]:
        if d.get("span") is False:
            out.append(f"door {d['a']}-{d['b']} has no shared wall")
        d.pop("span", None)
    # stairs stacked and both of role stairs
    for pair in plan.get("stairs", []):
        a, b = by_key.get(pair[0]), by_key.get(pair[1])
        if not a or not b:
            out.append(f"stairs {pair} names a missing room")
            continue
        if a["kind"] != "stairs" or b["kind"] != "stairs":
            out.append(f"stairs {pair} joins non-stair rooms")
        if abs(a["z"] - b["z"]) != 1:
            out.append(f"stairs {pair} spans {a['z']}->{b['z']}, not one storey")
        if any(abs(float(x) - float(y)) > 0.011 for x, y in zip(a["rect"], b["rect"])) \
                or abs(float(a.get("yaw", 0) or 0) - float(b.get("yaw", 0) or 0)) > 1e-6:
            out.append(f"stairs {pair} not stacked: {a['rect']} vs {b['rect']}")
        if a.get("poly") or b.get("poly"):
            if not (a.get("poly") and b.get("poly")) \
                    or len(a["poly"]) != len(b["poly"]) \
                    or any(math.hypot(float(p[0]) - float(q[0]), float(p[1]) - float(q[1])) > 0.011
                           for p, q in zip(a["poly"], b["poly"])):
                out.append("stairs a/b poly differs")
    # courts within the nav cap, convex rects by construction
    for c in plan.get("courts", []):
        bx1, by1, bx2, by2 = G.court_shape(c).bounds
        if bx2 - bx1 > COURT_CAP_M + 1e-6 or by2 - by1 > COURT_CAP_M + 1e-6:
            out.append(f"court {c[:2]}... exceeds the {COURT_CAP_M} m nav cap")
    # no slivers: a room a body sleeps, works or sits in is at least GRAMMAR_MIN_W
    # on its SHORT side (passages, stairs, closets, garderobes exempt)
    from .strips import GRAMMAR_MIN_W, NARROW_EXEMPT, SMALL_KINDS, SMALL_MIN_W
    for r in rooms:
        if r["kind"] in NARROW_EXEMPT or r["kind"] in ("courtyard", "kitchen_court", "inner_court", "pleasance"):
            continue
        if r.get("passage"):
            continue      # a gaol cut into a cell block is its passage (cells.py)
        floor = SMALL_MIN_W if r["kind"] in SMALL_KINDS else GRAMMAR_MIN_W
        short = min(G.w_of(r["rect"]), G.l_of(r["rect"]))
        if short < floor - 1e-6:
            out.append(f"room {r['key']} ({r['kind']}) is {short:.1f} m wide; minimum {floor}")
    # THE PROPORTION LAW: a chamber on a deep strip that is 3.5 m wide and 9 m
    # deep passes the width law and still reads as a corridor (the user:
    # "these rooms still read quite proportionally skinny"). A living room's
    # short side is at least ASPECT_MIN of its long side; halls, galleries,
    # passages, stairs, dorms and the small service rooms are exempt.
    from .strips import ASPECT_EXEMPT, ASPECT_MIN
    for r in rooms:
        if r["kind"] in ASPECT_EXEMPT or r.get("poly"):
            continue
        w_, l_ = G.w_of(r["rect"]), G.l_of(r["rect"])
        if min(w_, l_) < ASPECT_MIN * max(w_, l_) - 1e-6:
            out.append(f"room {r['key']} ({r['kind']}) is {min(w_, l_):.1f} x {max(w_, l_):.1f}: "
                       f"too skinny (short side under {ASPECT_MIN:.0%} of long)")
    # THE KITCHEN LAW: the kitchen, buttery and pantry serve the hall through
    # the screens, so each must be within three doors of the great hall (the
    # hall-and-tower put the kitchen at the far end of its service range,
    # seven doors away; the user: "surely the kitchen should be next to the
    # great hall?"). Counted over same-storey doors only.
    if "great_hall" in by_key:
        import collections as _c
        adj = _c.defaultdict(set)
        for d in plan["doors"]:
            adj[d["a"]].add(d["b"]); adj[d["b"]].add(d["a"])
        for a_, b_ in plan.get("stairs", []):
            adj[a_].add(b_); adj[b_].add(a_)     # a basement kitchen counts its stair
        dist = {"great_hall": 0}; q = ["great_hall"]
        while q:
            k = q.pop(0)
            for nb in adj[k]:
                if nb not in dist:
                    dist[nb] = dist[k] + 1; q.append(nb)
        for kind in ("kitchen", "buttery", "pantry"):
            keys = [r["key"] for r in rooms if r["kind"] == kind]
            if keys and min((dist.get(k, 99) for k in keys), default=99) > 3:
                out.append(f"{kind} is {min(dist.get(k, 99) for k in keys)} doors from the great hall (max 3)")
    # outer letters
    for r in rooms:
        if r.get("outer") not in ("N", "S", "E", "W"):
            out.append(f"room {r['key']} outer={r.get('outer')!r}")
    # essential roles (archetype may waive)
    try:
        from .catalog import ESSENTIAL_BY_TIER
        need = set(ESSENTIAL_BY_TIER.get(int(plan["tier"]), ()))
    except Exception:
        need = set()
    waived = set(plan.get("_waives", []))
    have = {r["kind"] for r in rooms} | {r["key"] for r in rooms}
    if "treasury" in need and ("counting" in have or "counting" in waived):
        waived.add("treasury")
    # 'solar' is emitted as kind family_chamber with key 'solar'
    for role in sorted(need - waived - have):
        out.append(f"essential role missing: {role}")
    # name laws: each word on exactly one room
    for word in NAME_LAW_WORDS:
        n = sum(1 for r in rooms if word.lower() in (r.get("name") or "").lower())
        if n > 1:
            out.append(f"name law: {n} rooms carry '{word}'")
    # reserved plan keys unique (presence is the essential check's job)
    for key in RESERVED_PLAN_KEYS:
        n = sum(1 for r in rooms if r["key"] == key)
        if n > 1:
            out.append(f"plan key '{key}' used {n} times")
    return out


def _dedupe_names(plan: dict, names: dict) -> None:
    """Two chaplains at tier 5 both got "The Castle Chaplain's Chamber". A
    repeated chamber name takes its owner's first name, else an ordinal."""
    from db.castle_plan import _first_name
    seen: dict[str, int] = {}
    for r in plan["rooms"]:
        nm = r.get("name") or ""
        if r["kind"] not in ("officer_chamber", "family_chamber", "lodging", "guest_chamber"):
            continue
        if nm in seen:
            seen[nm] += 1
            owners = r.get("owner_cids") or []
            first = _first_name(names.get(owners[0], "")) if owners else ""
            base = nm[4:] if nm.startswith("The ") else nm
            r["name"] = f"{first}'s Chamber" if first else f"The Second {base}" if seen[nm] == 2 else f"The {base} {seen[nm]}"
        else:
            seen[nm] = 1
