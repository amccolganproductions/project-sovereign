"""Trip planning — the pure logic behind the solar's map table.

Plan-time math only: retinue caps by title tier, provisions, carriage rules,
the itinerary builder (day legs with inn/camp overnight stops), realm-border
detection, and the deterministic plan token. No writes; callers pass the live
conn / RouteEngine. Runtime state lives in journey blobs (journey_runtime).
"""
import datetime
import json
import math
import zlib

from db import tolls as _tolls

# ---------------------------------------------------------------------------
# Caps & constants
# ---------------------------------------------------------------------------

# Who may ride out with a lord, by title tier T1..T5 (mirrors the
# ROLE_CATALOG counts-tuple style in household_generator).
RETINUE_CAPS = {
    "guards":     (2, 4, 8, 12, 16),
    "companions": (2, 3, 4, 6, 8),
    "carriages":  (0, 1, 1, 2, 3),
}

# TitleNode.tier strings -> numeric tier. Tier 1 = landless.
TIER_BY_TITLE = {"Count": 2, "Duke": 3, "King": 4, "Emperor": 5}

# Provision carry capacity in person-days, by travel mode.
MODE_CARRY = {"foot": 4, "horse": 6, "carriage": 12}
CARRIAGE_CARGO_BONUS = 10       # flat extra person-days in the boot
PROVISION_FREE_DAYS = 3         # per head, free from the castle larder
PROVISION_GOLD_PER_DAY = 1      # beyond the larder share
INN_SUPPER_GOLD = 2             # per head, buys supper + beds for a night

RIDING_MINUTES_PER_DAY = 480    # 8 honest hours in the saddle
# TODO(room-lighting epic): the march keeps this FIXED clock (WAKE 06:00 /
# DUSK 20:00) by decision; world_clock.rising/is_dark could season it later.
WAKE_MINUTE = 6 * 60            # the camp is AWAKE at 06:00 (riding an hour later)
# The riding day is laid over the wall clock like a real one (playtest
# 2026-09-17). Eight saddle hours straight off a 06:00 wake ended the day at
# two in the afternoon, and the runtime announced "Dusk." to a lord squinting
# into a high sun. Camp takes an hour to strike and the horses stand through
# midday, so 07:00 + 8h + 2h = a halt at 17:00, which in January IS dusk.
BREAK_CAMP_MIN = 60             # tents down, horses fed: awake 06:00, riding 07:00
NOON_MINUTE = 12 * 60           # when the noon rest falls
NOON_REST_MIN = 120             # the horses stand through the noon hour, once per leg
DUSK_MINUTE = 20 * 60           # the party halts by 20:00; a late start rides a short first day (playtest 2026-09-17)
# RIDE HARD (2026-09-22): a night's halt may be pushed past the usual one to
# reach an inn or the gate that lies just out of a day's reach — the player's
# pick only, never the auto rule (NPC ledger trips and unchosen nights keep
# the honest day). Up to three more hours in the saddle, and never a halt
# after 21:00 on the leg's knowable clock (its start, the noon rest, the last
# stop's detour). Road events and the empty-sack forage hours are NOT
# knowable at plan time and still push the halt later (the forage's two
# hours on a full hard day land it near 23:00), exactly as they already push
# an ordinary day; the cap leaves them that much room before midnight.
RIDE_HARD_EXTRA_MIN = 180
RIDE_HARD_LATEST = DUSK_MINUTE + 60
# Generous provisions: spare days left in the sacks after a supper eaten from
# them (the night's share gone, every night still ahead covered). Lean/
# Standard/Generous pack N/N+1/N+2 days for N legs, which leaves 1/2/3 — so
# only Generous sups well, and bandits, traders and inn suppers move it
# honestly.
WELL_FED_SPARE_DAYS = 3
INN_SNAP_DIST = 12.0            # overworld units (6 km) off the route
INN_SNAP_WINDOW = (330, 480)    # auto-stop early at an inn, late at a camp
STOP_WINDOW_MIN = 240           # no lord calls a halt before mid-afternoon
SETTLEMENT_STOP_TYPES = {"Settlement", "Village", "Town", "City"}
TOLL_SNAP_DIST = 15.0           # a PASS tollgate this near the route bars the way
TOLL_MIN_MINUTE = 0.5           # a toll house at a route's first yards still halts it

# Route-engine mode string per planner mode.
ROUTE_MODE = {"foot": "foot", "horse": "mounted", "carriage": "carriage"}


def caps_for(tier):
    t = max(1, min(5, int(tier)))
    return {k: v[t - 1] for k, v in RETINUE_CAPS.items()}


def title_tier(conn, char_id):
    """Numeric title tier for a character (1 = landless)."""
    res = conn.execute(
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.tier",
        {"id": char_id},
    )
    best = 1
    while res.has_next():
        best = max(best, TIER_BY_TITLE.get(res.get_next()[0], 1))
    return best


def plan_token(payload):
    """Deterministic token binding a preview to its confirm."""
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return f"pt_{zlib.crc32(canon.encode('utf-8')) & 0xFFFFFFFF:08x}"


# ---------------------------------------------------------------------------
# Provisions
# ---------------------------------------------------------------------------

def first_day_riding_minutes(depart_clock_min):
    """Daylight riding minutes available on day 1 (playtest 2026-09-17)."""
    if depart_clock_min is not None and WAKE_MINUTE <= depart_clock_min < DUSK_MINUTE:
        return max(60, min(RIDING_MINUTES_PER_DAY, DUSK_MINUTE - depart_clock_min))
    return RIDING_MINUTES_PER_DAY


def provisions_needed(party_size, riding_minutes, depart_clock_min=None):
    first_day = first_day_riding_minutes(depart_clock_min)
    if riding_minutes <= first_day:
        days = 1
    else:
        # Day 1 is clamped by departure hour; later days get full riding daylight (playtest 2026-09-17)
        days = 1 + math.ceil((riding_minutes - first_day) / RIDING_MINUTES_PER_DAY)
    days = max(1, days)
    return party_size * days


def provisions_cap(mode, party_size, carriage=False):
    cap = MODE_CARRY.get(mode, 4) * party_size
    if carriage:
        cap += CARRIAGE_CARGO_BONUS
    return cap


def provisions_barn_draw(person_days, party_size, at_seat=True, barn_pd=None):
    """Person-days drawn free from the seat's barn (only when leaving the
    lord's own seat fort and only as far as the barn holds food)."""
    if not at_seat:
        return 0
    free = PROVISION_FREE_DAYS * int(party_size)
    if barn_pd is not None:
        free = min(free, max(0, int(barn_pd)))
    return max(0, min(int(person_days), free))


def provisions_cost(person_days, party_size, at_seat=True, barn_pd=None):
    """Gold cost: up to PROVISION_FREE_DAYS per head come from the castle barn
    when leaving the lord's own seat (`at_seat`), bounded by `barn_pd`."""
    free = provisions_barn_draw(person_days, party_size,
                                at_seat=at_seat, barn_pd=barn_pd)
    return max(0, int(person_days) - free) * PROVISION_GOLD_PER_DAY


# ---------------------------------------------------------------------------
# Itinerary
# ---------------------------------------------------------------------------

def _cum_distances(path_points):
    cum = [0.0]
    for i in range(len(path_points) - 1):
        a, b = path_points[i], path_points[i + 1]
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return cum


def _point_at_fraction(path_points, cum, frac):
    """World point at an arc-length fraction of the polyline."""
    total = cum[-1] or 1.0
    target = max(0.0, min(1.0, frac)) * total
    for i in range(len(cum) - 1):
        if cum[i + 1] >= target:
            seg = cum[i + 1] - cum[i] or 1.0
            t = (target - cum[i]) / seg
            a, b = path_points[i], path_points[i + 1]
            return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]
    return list(path_points[-1])


def merge_via_routes(r1, r2):
    """Two chained routes (source→via, via→target) folded into ONE route dict
    whose single synthetic overworld segment build_itinerary can cut — a far
    smaller blast radius than teaching the cutter multi-segment roads (its
    single-overworld assumption also serves NPC ledger trips, stop choices,
    borders and tolls, all of which keep working untouched).

    path_points concatenate (seam point deduped); r2's edge_spans re-base
    onto the joined polyline; minutes simply add. The merged segment is
    'overworld_offroad' if EITHER half went off-road, so the carriage bar
    stays honest. Returns None when either half lacks an overworld segment
    (the via is too near to bend the road)."""
    def _ow(route):
        return next((s for s in route.get("segments", [])
                     if str(s.get("type", "")).startswith("overworld")), None)

    ow1, ow2 = _ow(r1), _ow(r2)
    if not ow1 or not ow2:
        return None
    p1 = list(ow1.get("path_points") or [])
    p2 = list(ow2.get("path_points") or [])
    s1 = [dict(sp) for sp in (ow1.get("edge_spans") or [])]
    s2 = [dict(sp) for sp in (ow2.get("edge_spans") or [])]
    if len(p1) < 2 or len(p2) < 2 or not s1 or not s2:
        return None

    # Dedup the seam: r1 ends where r2 begins (the via's anchor point).
    seam_dup = p1[-1][0] == p2[0][0] and p1[-1][1] == p2[0][1]
    offset = (len(p1) - 1) if seam_dup else len(p1)
    path = p1 + (p2[1:] if seam_dup else p2)
    for sp in s2:
        sp["start_idx"] += offset
        sp["end_idx"] += offset

    minutes = float(ow1.get("time_minutes", 0.0)) + float(ow2.get("time_minutes", 0.0))
    merged = {
        "type": ("overworld_offroad"
                 if "offroad" in (str(ow1.get("type")), str(ow2.get("type")))
                 else "overworld_road"),
        "description": f"{ow1.get('description', '')} — then on — {ow2.get('description', '')}",
        "from_node": ow1.get("from_node"),
        "to_node": ow2.get("to_node"),
        "distance_overworld_units": (float(ow1.get("distance_overworld_units", 0.0))
                                     + float(ow2.get("distance_overworld_units", 0.0))),
        "time_minutes": minutes,
        "time_hours": minutes / 60.0,
        "path_points": path,
        "edge_spans": s1 + s2,
    }
    # Keep any local walk out of the source and into the target; the via's
    # own local legs vanish (the party passes through, it does not call in).
    segments = ([s for s in r1.get("segments", []) if s.get("type") == "local_outward"]
                + [merged]
                + [s for s in r2.get("segments", []) if s.get("type") == "local_inward"])
    return {
        "success": True,
        "source": r1.get("source"),
        "target": r2.get("target"),
        "mode": r1.get("mode"),
        "segments": segments,
        "total_time_minutes": (float(r1.get("total_time_minutes", 0.0))
                               + float(r2.get("total_time_minutes", 0.0))),
    }


def _snapshot_id(engine, node_id):
    """The id the route engine's snapshot of the world knows a node by. A wilderness
    point's scene Structure is minted after that snapshot (db/open_country), so the
    engine does not hold it: it stands where its point stands (the engine's own
    scene_point, which resolve_location answers with too)."""
    point = getattr(engine, "scene_point", None)
    hit = point(node_id) if (point is not None and node_id not in engine.locations) else None
    return hit["id"] if hit else node_id


def kingdom_of(engine, node_id, _cache=None):
    """Walk containment upward to the owning Kingdom node (or None)."""
    if _cache is not None and node_id in _cache:
        return _cache[node_id]
    cur, found = _snapshot_id(engine, node_id), None
    for _ in range(6):
        loc = engine.locations.get(cur)
        if loc is None:
            break
        if loc["type"] == "Kingdom":
            found = cur
            break
        parent = engine.parent_map.get(cur)
        if not parent:
            break
        cur = parent["id"]
    if _cache is not None:
        _cache[node_id] = found
    return found


def duchy_of(engine, node_id, _cache=None):
    """Walk containment upward to the owning Duchy node (or None) — the
    kingdom_of twin (travel epic M7: NPC destination sense)."""
    if _cache is not None and node_id in _cache:
        return _cache[node_id]
    cur, found = _snapshot_id(engine, node_id), None
    for _ in range(6):
        loc = engine.locations.get(cur)
        if loc is None:
            break
        if loc["type"] == "Duchy":
            found = cur
            break
        parent = engine.parent_map.get(cur)
        if not parent:
            break
        cur = parent["id"]
    if _cache is not None:
        _cache[node_id] = found
    return found


def county_of(engine, node_id, _cache=None):
    """Walk containment upward to the owning County node (or None) — for
    reading county road-law (blob.banditry) along a route."""
    if _cache is not None and node_id in _cache:
        return _cache[node_id]
    cur, found = _snapshot_id(engine, node_id), None
    for _ in range(6):
        loc = engine.locations.get(cur)
        if loc is None:
            break
        if loc["type"] == "County":
            found = cur
            break
        parent = engine.parent_map.get(cur)
        if not parent:
            break
        cur = parent["id"]
    if _cache is not None:
        _cache[node_id] = found
    return found


# How a party beds down at an inn halt: db/lodging.LODGINGS (kept as a literal
# here so this pure module imports nothing from the ledger).
LODGING_KEYS = ("loft", "lord_private", "all_private", "best")
DEFAULT_LODGING = "lord_private"
LODGING_SEP = "#"


def parse_stop_choice(token):
    """A stop choice is a halt id ("inn:<poi>", "node:<loc>", "camp",
    "arrive") optionally carrying the lodging for the night as a composite
    token, "<halt id>#<lodging>" ("inn:abc#all_private"). "#<lodging>" alone
    keeps the auto rule's halt and sets only the lodging. Returns
    (halt id or None, lodging key or None); an unknown lodging is dropped, so
    a stale or hand-made token degrades to the default, never to an error."""
    if not token:
        return None, None
    halt, _sep, lodging = str(token).partition(LODGING_SEP)
    return (halt or None), (lodging if lodging in LODGING_KEYS else None)


def stop_token(choice, stop):
    """The choice AS APPLIED, lodging included — the plan token's and the
    client's echo of a night. Only an inn or settlement halt carries a
    lodging; any other halt is its plain id."""
    lodging = (stop or {}).get("lodging")
    if choice and lodging and (stop or {}).get("type") in ("inn", "settlement"):
        return f"{choice}{LODGING_SEP}{lodging}"
    return choice


def build_itinerary(engine, route, mode, depart_clock_min, stop_choices=None):
    """Cut the overworld leg of a route into day legs with overnight stops.

    Returns {legs, borders, riding_minutes, path} or None when the route has
    no overworld segment (short local hops need no itinerary).
    Leg: {leg, m0, m1, f0, f1, edges, road, stop, alternatives, choice}.
    Stops: inn | settlement | camp | arrive. Fractions f are arc-length
    fractions of the full path polyline, matching road_point_at() in
    position_model.

    stop_choices: optional per-night picks, indexed by night (leg-1); each
    entry is an alternative id ("inn:<poi>", "node:<loc>", "camp") or None,
    optionally "<id>#<lodging>" (parse_stop_choice) — the lodging lands on the
    inn or settlement stop as stop["lodging"] (default lord_private).
    Unknown/stale ids fall back to the auto rule (nearest inn in the late-day
    window, else camp at the 8-hour mark) — which is also what NPC ledger
    trips get, since they never pass choices.

    RIDE HARD (2026-09-22): each night also offers the inns and settlements
    just PAST the day's usual halt, up to RIDE_HARD_EXTRA_MIN more riding and
    never later than RIDE_HARD_LATEST on the leg's knowable clock, plus
    {"id": "arrive"} when the gate itself lies inside that reach. They carry
    "hard": True and "extra_min" (minutes past the usual halt). Only an
    explicit pick rides one — the auto rule never does — and a hard pick is
    the one pick the day_limit clamp does not cut back. A leg ridden hard
    carries "hard": True and "hard_min"; a hard ARRIVAL makes that leg the
    last one but keeps its alternatives, so the player can take it back.
    """
    ow = next(
        (s for s in route.get("segments", []) if str(s.get("type", "")).startswith("overworld")),
        None,
    )
    if not ow:
        return None
    path = ow.get("path_points") or []
    spans = ow.get("edge_spans") or []
    if len(path) < 2 or not spans:
        return None

    cum = _cum_distances(path)
    total_dist = cum[-1] or 1.0
    riding_total = sum(sp["minutes"] for sp in spans)

    # Minute -> (fraction, span) resolution along the spans.
    span_starts = []
    acc = 0.0
    for sp in spans:
        span_starts.append(acc)
        acc += sp["minutes"]

    def frac_at_minute(m):
        m = max(0.0, min(riding_total, m))
        for sp, start in zip(spans, span_starts):
            if m <= start + sp["minutes"] or sp is spans[-1]:
                local = (m - start) / (sp["minutes"] or 1.0)
                local = max(0.0, min(1.0, local))
                d0, d1 = cum[sp["start_idx"]], cum[sp["end_idx"]]
                return (d0 + (d1 - d0) * local) / total_dist
        return 1.0

    def spans_between(m0, m1):
        out = []
        for sp, start in zip(spans, span_starts):
            if start + sp["minutes"] > m0 and start < m1:
                out.append(sp)
        return out

    def _route_mark(px, py, snap_dist):
        """(riding minute, distance) of a point's closest approach to the
        route, or (None, dist) beyond snap_dist. Path vertices are dense
        enough that nearest-vertex distance stands in for perpendicular."""
        best_d, best_i = float("inf"), 0
        for i, pt in enumerate(path):
            d = math.hypot(pt[0] - (px or 0), pt[1] - (py or 0))
            if d < best_d:
                best_d, best_i = d, i
        if best_d > snap_dist:
            return None, best_d
        minute = None
        for sp, start in zip(spans, span_starts):
            d0, d1 = cum[sp["start_idx"]], cum[sp["end_idx"]]
            if d1 >= cum[best_i] or sp is spans[-1]:
                local = 0.0 if d1 == d0 else (cum[best_i] - d0) / (d1 - d0)
                minute = start + max(0.0, min(1.0, local)) * sp["minutes"]
                break
        return minute, best_d

    def _span_fraction(sp, px, py):
        """0..1: where a point projects onto ONE span's stretch of the path
        (nearest point on its segments, as an arc-length fraction)."""
        i0, i1 = sp["start_idx"], sp["end_idx"]
        best_d, best_s = float("inf"), cum[i0]
        for i in range(i0, i1):
            ax, ay = path[i]
            bx, by = path[i + 1]
            dx, dy = bx - ax, by - ay
            l2 = dx * dx + dy * dy
            t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
            d = math.hypot(px - (ax + dx * t), py - (ay + dy * t))
            if d < best_d:
                best_d, best_s = d, cum[i] + t * (cum[i + 1] - cum[i])
        d0, d1 = cum[i0], cum[i1]
        return 0.0 if d1 <= d0 else max(0.0, min(1.0, (best_s - d0) / (d1 - d0)))

    # Inns near the route, annotated with the riding-minute of their closest
    # approach.
    inn_marks = []
    for inn in getattr(engine, "inns", []):
        minute, dist = _route_mark(inn["x"], inn["y"], INN_SNAP_DIST)
        if minute is None:
            continue
        offroad_speed = {"foot": 6.25, "horse": 18.75, "carriage": 12.5}.get(mode, 6.25) * 0.2
        detour_min = 2.0 * (dist / offroad_speed) * 60.0
        inn_marks.append({
            "id": inn["id"], "name": inn["name"], "x": inn["x"], "y": inn["y"],
            "minute": minute, "dist": dist, "detour_min": round(detour_min),
        })

    # Tollgates the road passes (M3 events): minute-marked like the inns.
    # A pass gate (every world) bars whatever road rides within
    # TOLL_SNAP_DIST of it, exactly as before; its coin now reaches its
    # county's treasury, so the row learns the county. `own` is stamped by
    # the caller, who knows the leader (tolls.mark_own).
    toll_marks = []
    for tg in getattr(engine, "tollgates", []):
        minute, _dist = _route_mark(tg["x"], tg["y"], TOLL_SNAP_DIST)
        if minute is not None:
            toll_marks.append({"minute": round(minute, 1), "name": tg["name"],
                               "x": tg["x"], "y": tg["y"],
                               "id": tg.get("id"), "kind": "pass",
                               "per_head": _tolls.KIND_BASE["pass"],
                               "county": county_of(engine, tg.get("id")) if tg.get("id") else None,
                               "own": False})
    # A toll house (new worlds, db/tolls.py) bars ONE road edge: it is
    # passed only when the route rides that edge, at the minute where the
    # house projects onto the edge's stretch of road. No proximity snap — a
    # parallel road a few units off, or a road that rode around it, pays
    # nothing (Atlas plan review).
    toll_edges = getattr(engine, "toll_edges", None) or {}
    if toll_edges:
        for sp, start in zip(spans, span_starts):
            for house in toll_edges.get((sp.get("from"), sp.get("to")), ()):
                minute = start + _span_fraction(sp, house["x"], house["y"]) * sp["minutes"]
                # A toll at the very first minute would sit behind the
                # interruption test's quarter-minute grace and never be met.
                minute = max(TOLL_MIN_MINUTE, minute)
                toll_marks.append({"minute": round(minute, 1), "name": house["name"],
                                   "x": house["x"], "y": house["y"],
                                   "id": house["id"], "kind": house["kind"],
                                   "per_head": house["per_head"],
                                   "county": house.get("county"), "own": False})
    toll_marks.sort(key=lambda t: t["minute"])

    # Settlements the route rides through, at their riding minute — candidate
    # overnight halts alongside inns and camps.
    sett_marks, _seen = [], set()
    acc = 0.0
    for sp in spans:
        acc += sp["minutes"]
        node = engine.locations.get(sp["to"])
        if (node and node.get("type") in SETTLEMENT_STOP_TYPES
                and sp["to"] not in _seen):
            _seen.add(sp["to"])
            sett_marks.append({"id": sp["to"], "name": node.get("name") or "A settlement",
                               "x": node.get("x") or 0.0, "y": node.get("y") or 0.0,
                               "minute": acc})

    choices = list(stop_choices or [])
    legs = []
    m0 = 0.0
    leg_no = 1
    _county_cache = {}
    # The gate's own name, for a hard ride that reaches it tonight.
    _tgt = route.get("target")
    dest_name = (_tgt.get("name") if isinstance(_tgt, dict) else None) or "Journey's end"

    def _ride_hard_extra(n, day_limit, prev_detour):
        """Riding minutes a hard push may add to leg n: RIDE_HARD_EXTRA_MIN,
        cut so the halt lands no later than RIDE_HARD_LATEST on the leg's
        KNOWABLE clock — the same walk eta_wall_minutes makes (a first day
        starts at the departure hour, or waits for WAKE_MINUTE outside
        daylight; later days strike camp an hour after waking and ride out
        late by the last stop's detour; the noon rest is paid if crossed).
        Road events and the forage hour cannot be known here."""
        if n == 1:
            start = (float(depart_clock_min)
                     if depart_clock_min is not None
                     and WAKE_MINUTE <= depart_clock_min < DUSK_MINUTE
                     else float(WAKE_MINUTE))
        else:
            start = float(WAKE_MINUTE + BREAK_CAMP_MIN) + float(prev_detour or 0)
        end = start + day_limit
        if (NOON_MINUTE - start) % 1440 < day_limit:
            end += NOON_REST_MIN
        return max(0.0, min(float(RIDE_HARD_EXTRA_MIN), float(RIDE_HARD_LATEST) - end))

    def _leg_banditry(leg_spans):
        """The worst county road-law the leg rides through (blob.banditry,
        worldgen) — baked onto the leg so the pure, conn-less event roller
        can tilt its odds. None = pre-banditry world (neutral odds)."""
        worst = None
        for sp in leg_spans:
            for nid in (sp.get("from"), sp.get("to")):
                if not nid:
                    continue
                county = county_of(engine, nid, _county_cache)
                blob = (engine.locations.get(county) or {}).get("blob") if county else None
                if isinstance(blob, dict) and "banditry" in blob:
                    worst = max(worst or 0, int(blob.get("banditry") or 0))
        return worst
    first_day_minutes = first_day_riding_minutes(depart_clock_min)
    prev_detour = 0.0
    while m0 < riding_total - 0.5:
        # Day 1 clamps to available daylight; later days keep full riding daylight (playtest 2026-09-17)
        day_limit = first_day_minutes if leg_no == 1 else RIDING_MINUTES_PER_DAY
        hard_end = min(m0 + day_limit, riding_total)
        m1, stop, choice_id, alternatives = hard_end, None, None, []
        rode_hard = False
        if hard_end >= riding_total - 0.5:
            stop = {"type": "arrive"}
        else:
            # Every halt the party could choose for this night.
            # Stop window scales with day limit so short first days can halt (playtest 2026-09-17)
            scale = day_limit / RIDING_MINUTES_PER_DAY
            lo = m0 + STOP_WINDOW_MIN * scale
            for sm in sett_marks:
                if lo <= sm["minute"] <= hard_end:
                    alternatives.append({
                        "id": f"node:{sm['id']}", "type": "settlement",
                        "name": sm["name"], "minute": round(sm["minute"], 1),
                        "x": sm["x"], "y": sm["y"], "detour_min": 0})
            for im in inn_marks:
                if im["minute"] is not None and lo <= im["minute"] <= hard_end:
                    alternatives.append({
                        "id": f"inn:{im['id']}", "type": "inn",
                        "name": im["name"], "minute": round(im["minute"], 1),
                        "x": im["x"], "y": im["y"], "detour_min": im["detour_min"]})
            pt = _point_at_fraction(path, cum, frac_at_minute(hard_end))
            alternatives.append({
                "id": "camp", "type": "camp", "name": "Roadside camp",
                "minute": round(hard_end, 1), "x": pt[0], "y": pt[1],
                "detour_min": 0})
            # RIDE HARD: the halts just out of the day's reach. A halt AT the
            # road's end is never offered as a night (the loop would end on
            # a leg that is not an arrival) — the gate is the "arrive" pick.
            extra = _ride_hard_extra(leg_no, day_limit, prev_detour)
            reach = min(m0 + day_limit + extra, riding_total)
            if extra > 0:
                for sm in sett_marks:
                    if hard_end < sm["minute"] <= reach and sm["minute"] < riding_total - 0.5:
                        alternatives.append({
                            "id": f"node:{sm['id']}", "type": "settlement",
                            "name": sm["name"], "minute": round(sm["minute"], 1),
                            "x": sm["x"], "y": sm["y"], "detour_min": 0,
                            "hard": True,
                            "extra_min": round(sm["minute"] - hard_end)})
                for im in inn_marks:
                    if (im["minute"] is not None and hard_end < im["minute"] <= reach
                            and im["minute"] < riding_total - 0.5):
                        alternatives.append({
                            "id": f"inn:{im['id']}", "type": "inn",
                            "name": im["name"], "minute": round(im["minute"], 1),
                            "x": im["x"], "y": im["y"],
                            "detour_min": im["detour_min"],
                            "hard": True,
                            "extra_min": round(im["minute"] - hard_end)})
                if reach >= riding_total - 0.5:
                    end_pt = path[-1]
                    alternatives.append({
                        "id": "arrive", "type": "arrive", "name": dest_name,
                        "minute": round(riding_total, 1),
                        "x": end_pt[0], "y": end_pt[1], "detour_min": 0,
                        "hard": True,
                        "extra_min": round(riding_total - hard_end)})
            alternatives.sort(key=lambda a: a["minute"])

            wanted, wanted_lodging = parse_stop_choice(
                choices[leg_no - 1] if leg_no - 1 < len(choices) else None)
            pick = next((a for a in alternatives if wanted and a["id"] == wanted),
                        None)
            if pick is None:
                # Auto rule: an inn in the late-day window beats camping at
                # the strict 8-hour mark.
                w_lo = m0 + INN_SNAP_WINDOW[0] * scale
                w_hi = min(m0 + INN_SNAP_WINDOW[1] * scale, hard_end)
                near = [im for im in inn_marks
                        if im["minute"] is not None and w_lo <= im["minute"] <= w_hi]
                if near:
                    best = min(near, key=lambda im: im["dist"])
                    pick = next((a for a in alternatives
                                 if a["id"] == f"inn:{best['id']}"), None)
                if pick is None:
                    pick = next(a for a in alternatives if a["id"] == "camp")
            choice_id = pick["id"]
            rode_hard = bool(pick.get("hard"))
            if rode_hard:
                # The one pick the day's clamp does not cut back: that is
                # what riding hard IS. A hard arrival rides to the road's end.
                m1 = riding_total if pick["type"] == "arrive" else pick["minute"]
            else:
                m1 = hard_end if pick["type"] == "camp" else min(pick["minute"], hard_end)
            if pick["type"] == "arrive":
                stop = {"type": "arrive"}
            elif pick["type"] == "camp":
                stop = {"type": "camp", "name": pick["name"],
                        "x": pick["x"], "y": pick["y"]}
            else:
                stop = {"type": pick["type"], "poi_id": pick["id"].split(":", 1)[1],
                        "name": pick["name"], "x": pick["x"], "y": pick["y"],
                        "detour_min": pick["detour_min"],
                        # How the party beds down here (db/lodging.py): the
                        # player's pick, else the default. A settlement halt
                        # carries it too — it sleeps at the town's inn when
                        # there is one, and camps when there is not.
                        "lodging": wanted_lodging or DEFAULT_LODGING}
        leg_spans = spans_between(m0, m1)
        roads = {sp["road"] for sp in leg_spans}
        road = (roads.pop() if len(roads) == 1 else
                "mountain" if "mountain" in roads else "mixed")
        legs.append({
            "leg": leg_no,
            "m0": round(m0, 1), "m1": round(m1, 1),
            "f0": round(frac_at_minute(m0), 5), "f1": round(frac_at_minute(m1), 5),
            "edges": [[sp["from"], sp["to"]] for sp in leg_spans],
            "road": road,
            "banditry": _leg_banditry(leg_spans),
            "stop": stop,
            "alternatives": alternatives,
            "choice": choice_id,
            # Ridden hard: past the usual halt by hard_min riding minutes.
            "hard": rode_hard,
            "hard_min": round(m1 - hard_end) if rode_hard else 0,
        })
        prev_detour = float((stop or {}).get("detour_min", 0) or 0)
        m0 = m1
        leg_no += 1

    # Realm borders: where consecutive spans change kingdom.
    borders = []
    kcache = {}
    prev_k = kingdom_of(engine, spans[0]["from"], kcache)
    acc = 0.0
    for sp in spans:
        k = kingdom_of(engine, sp["to"], kcache)
        if k and prev_k and k != prev_k:
            pt = _point_at_fraction(path, cum, frac_at_minute(acc + sp["minutes"]))
            borders.append({
                "minute": round(acc + sp["minutes"], 1),
                "from_realm": prev_k, "to_realm": k,
                "from_name": engine.locations.get(prev_k, {}).get("name"),
                "to_name": engine.locations.get(k, {}).get("name"),
                "x": pt[0], "y": pt[1],
            })
        if k:
            prev_k = k
        acc += sp["minutes"]

    return {
        "legs": legs,
        "borders": borders,
        "tolls": toll_marks,
        "riding_minutes": round(riding_total),
        "path": path,
    }


def eta_wall_minutes(legs, depart_clock_min):
    """Wall-clock minutes from departure to arrival: riding + the noon rest +
    overnights, each of which ends with the break-camp hour.

    This walk MUST match journey_runtime.advance_party minute for minute, or
    the map table's "N days, arrive HH:MM" promises an hour the party never
    keeps (playtest 2026-09-17). The party leaving its own gate does NOT pay
    break camp — it slept under a roof and musters at WAKE_MINUTE; only a
    night on the road costs the hour.
    """
    clock = depart_clock_min
    wall = 0.0
    if depart_clock_min is not None and (depart_clock_min < WAKE_MINUTE or depart_clock_min >= DUSK_MINUTE):
        # A late start after dusk or early departure before wake waits until morning (playtest 2026-09-17)
        wait = (WAKE_MINUTE - clock) % 1440 or 1440
        wall += wait
        clock = WAKE_MINUTE
    for leg in legs:
        ride = leg["m1"] - leg["m0"]
        # The noon rest falls in any leg whose riding hours run through
        # midday: strictly INSIDE the span, so a leg that halts exactly at
        # noon rests for the night instead — the same test the runtime makes.
        if (NOON_MINUTE - clock) % 1440 < ride:
            wall += NOON_REST_MIN
            clock = (clock + NOON_REST_MIN) % 1440
        wall += ride
        clock = (clock + ride) % 1440
        if leg["stop"]["type"] != "arrive":
            until_wake = (WAKE_MINUTE - clock) % 1440 or 1440
            wall += until_wake + BREAK_CAMP_MIN
            clock = (WAKE_MINUTE + BREAK_CAMP_MIN) % 1440
    return round(wall)


# ---------------------------------------------------------------------------
# Realm stance — placeholder for the future war/diplomacy system. This is THE
# designated swap-point: replace this function and border behavior follows.
# ---------------------------------------------------------------------------

def season_key(date):
    if date is None:
        return "spring"
    m = date.month
    return ("winter" if m in (12, 1, 2) else "spring" if m in (3, 4, 5)
            else "summer" if m in (6, 7, 8) else "autumn")


_stance_provider = None


def set_stance_provider(fn):
    """THE swap-point, swapped (war epic M4): fn(traveler, foreign, season)
    returns 'open'|'wary'|'closed' or None to fall through to the old roll.
    War closes borders; peace falls back to the season's temper."""
    global _stance_provider
    _stance_provider = fn


def realm_stance(traveler_realm, foreign_realm, season):
    """'open' | 'wary' | 'closed', stable per (realm-pair, season)."""
    if not traveler_realm or not foreign_realm or traveler_realm == foreign_realm:
        return "open"
    if _stance_provider is not None:
        try:
            s = _stance_provider(traveler_realm, foreign_realm, season)
            if s:
                return s
        except Exception:
            pass
    roll = zlib.crc32(f"{traveler_realm}|{foreign_realm}|{season}|stance".encode()) % 100
    if roll < 85:
        return "open"
    if roll < 97:
        return "wary"
    return "closed"
