"""Global server weather — fronts, county climate, temperature, fog and lying snow.

The server is the one weather door (`db/weather.py`):
  - Climate per county (cached per connection by `id(conn)`): centroid (x, y),
    elevation, coastal (`BORDERS` a `'Sea'` node), County-County `BORDERS`
    neighbours, valley and wetland flags, and mean nearest-neighbour distance D.
  - Fronts (`{id, kind, x, y, r, strength, vx, vy, born, life}`): random clumps
    of contiguous counties that spawn mostly on western/coastal counties, drift
    west-to-east at ~D per day over 2..5 days, and move continuously within a
    day (`pos = pos_at_day_start + v * minute / 1440`).
  - Temperature (deg C): seasonal curve by month (cold Jan, warm Jul) minus an
    elevation lapse minus a northward term by map y (north is -y in this
    codebase: smaller y is further north and colder). Under a precipitating
    front, sky is `'snow'` when `temp <= 1.0`, else `'rain'`; snow is
    impossible when `temp > 3.0`.
  - Fair weather & fog: deterministic per-county per-day rolls where no front
    covers a county; dawn fog (`~5:00` fading by `~10:30`, longer coastal haar)
    on calm clear/fair mornings in valleys, wetlands and coasts.
  - Lying snow (`0..1`): updated in `daily_pass`, rising under snowfall and
    melting with warmth and rain (slower on high ground).
  - State: `GameState.weather_state` JSON (`{"cursor", "fronts", "snow"}`),
    written once at the end of `daily_pass`, alone, auto-committed, and kept
    under 1,500 bytes.
"""
import datetime
import json
import math
import zlib

from db import rider_fog

FRONT_KINDS = ("rain", "showers", "snow", "overcast", "storm")
PRECIP_KINDS = frozenset({"rain", "showers", "snow", "storm"})
SKY_KINDS = ("clear", "overcast", "rain", "snow")

MAX_CATCHUP_DAYS = 10
MAX_COVERAGE_FRAC = 0.40
MAX_STATE_BYTES = 1440
SUMMER_CELL = 300

# Keyed on id(conn) (with a live reference check) so span_engine's 30-day
# world reopens invalidate stale handles cleanly.
_CLIMATE_CACHE = {}


def _crc(key) -> int:
    return zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF


def h01(key) -> float:
    """Deterministic roll in [0.0, 1.0) from a string key."""
    return (_crc(key) % 100_000) / 100_000.0


def summer_wetness_at(x: float, y: float, harvest_year: int) -> float:
    """Pure bilinear interpolation of `h01(f"summer|{i}|{j}|{harvest_year}")`
    over a lattice of `SUMMER_CELL` map units in [0.0, 1.0]."""
    gx = float(x) / float(SUMMER_CELL)
    gy = float(y) / float(SUMMER_CELL)
    i = math.floor(gx)
    j = math.floor(gy)
    tx = gx - i
    ty = gy - j
    hy = int(harvest_year)
    v00 = h01(f"summer|{i}|{j}|{hy}")
    v10 = h01(f"summer|{i + 1}|{j}|{hy}")
    v01 = h01(f"summer|{i}|{j + 1}|{hy}")
    v11 = h01(f"summer|{i + 1}|{j + 1}|{hy}")
    v0 = v00 * (1.0 - tx) + v10 * tx
    v1 = v01 * (1.0 - tx) + v11 * tx
    return max(0.0, min(1.0, v0 * (1.0 - ty) + v1 * ty))


def summer_factor(w: float) -> float:
    """Harvest factor (0.93..1.07, mean ~1.00) from summer wetness `w` in [0, 1]."""
    return 1.07 - 0.14 * abs(float(w) - 0.5) * 2.0


# Regional drought runs (scarcity v2.1): a coarse cell of the map goes dry for a harvest year
# (about 12% of years), and a dry year repeats the next at ~35%, so famine is regional and
# moving grain is a business. All keyed hashes of the cell and the harvest year.
DROUGHT_CELL = 2 * SUMMER_CELL      # map units a drought region spans (a few counties)
DROUGHT_FRESH = 0.09                # chance a region starts a drought in a given harvest year
DROUGHT_REPEAT = 0.35               # chance a drought carries into the next year
DROUGHT_MULT = 0.75                 # a dry region's harvest x this


def drought_region(x: float, y: float) -> tuple:
    """The drought cell (i, j) holding map point (x, y)."""
    return (math.floor(float(x) / DROUGHT_CELL), math.floor(float(y) / DROUGHT_CELL))


def drought_at(x: float, y: float, harvest_year: int) -> bool:
    """True when the region at (x, y) is in drought for `harvest_year`: a fresh dry year
    (keyed on the region and the year) or the second year of one that began the year before."""
    i, j = drought_region(x, y)
    hy = int(harvest_year)
    if h01(f"drought|{i}|{j}|{hy}") < DROUGHT_FRESH:
        return True
    return (h01(f"drought|{i}|{j}|{hy - 1}") < DROUGHT_FRESH
            and h01(f"droughtagain|{i}|{j}|{hy}") < DROUGHT_REPEAT)


def drought_factor(x: float, y: float, harvest_year: int) -> float:
    """The harvest multiplier of a drought region: DROUGHT_MULT in a dry year, else 1.0."""
    return DROUGHT_MULT if drought_at(x, y, harvest_year) else 1.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def ensure_schema(conn):
    """Idempotently ensure GameState.weather_state exists. Never called on reads."""
    if conn is None or conn.__dict__.get("_sov_ddl_weather"):
        return
    try:
        from db import schema as _schema
        _schema.ensure_migrations(conn)
    except Exception as exc:
        print(f"[weather] ensure_migrations skipped: {exc}")
    conn.__dict__["_sov_ddl_weather"] = True


# ---------------------------------------------------------------------------
# 1. Climate per county (cached per world, keyed on id(conn))
# ---------------------------------------------------------------------------

def _poly_centroid(poly_raw):
    try:
        rings = json.loads(poly_raw) if poly_raw else None
    except (TypeError, ValueError) as exc:
        print(f"[weather] polygon parse skipped: {exc}")
        rings = None
    pts = [p for r in (rings or []) if r for p in r if isinstance(p, (list, tuple)) and len(p) >= 2]
    if not pts:
        return 500.0, 500.0
    return (
        sum(float(p[0]) for p in pts) / len(pts),
        sum(float(p[1]) for p in pts) / len(pts),
    )


def _build_climate(conn):
    county_rows = _rows(
        conn,
        "MATCH (l:LocationNode) WHERE l.type = 'County' "
        "RETURN l.id, l.x, l.y, l.elevation, l.polygon ORDER BY l.id",
    )
    coastal_ids = {
        r[0]
        for r in _rows(
            conn,
            "MATCH (c:LocationNode)-[:BORDERS]-(s:LocationNode) "
            "WHERE c.type = 'County' AND s.type = 'Sea' "
            "RETURN DISTINCT c.id",
        )
    }
    wet_ids = set()
    try:
        for (wcid,) in _rows(
            conn,
            "MATCH (c:LocationNode)-[:CONTAINS]->(p:LocationNode) "
            "WHERE c.type = 'County' AND p.type IN ['Wetlands', 'Riverbank'] "
            "AND (p.blob IS NULL OR NOT p.blob CONTAINS 'estate_of') "
            "RETURN DISTINCT c.id",
        ):
            wet_ids.add(wcid)
        for (lcid,) in _rows(
            conn,
            "MATCH (c:LocationNode)-[:BORDERS]-(lk:LocationNode) "
            "WHERE c.type = 'County' AND lk.type = 'Lake' "
            "RETURN DISTINCT c.id",
        ):
            wet_ids.add(lcid)
    except Exception as exc:
        print(f"[weather] wetland lookup skipped: {exc}")

    counties = {}
    for cid, x, y, elev, poly in county_rows:
        if x is None or y is None:
            cx, cy = _poly_centroid(poly)
        else:
            cx, cy = float(x), float(y)
        counties[cid] = {
            "id": cid,
            "x": cx,
            "y": cy,
            "elevation": float(elev if elev is not None else 0.0),
            "coastal": bool(cid in coastal_ids),
            "neighbours": [],
            "valley": False,
            "wetland": False,
            "north_frac": 0.5,
            "west_frac": 0.5,
        }

    nbr_sets = {cid: set() for cid in counties}
    for a_id, b_id in _rows(
        conn,
        "MATCH (a:LocationNode)-[:BORDERS]-(b:LocationNode) "
        "WHERE a.type = 'County' AND b.type = 'County' "
        "RETURN a.id, b.id",
    ):
        if a_id != b_id and a_id in nbr_sets and b_id in nbr_sets:
            nbr_sets[a_id].add(b_id)
            nbr_sets[b_id].add(a_id)

    cids = sorted(counties)
    nn_dists = []
    for cid in cids:
        c = counties[cid]
        c["neighbours"] = sorted(nbr_sets[cid])
        best = float("inf")
        for ocid in cids:
            if ocid == cid:
                continue
            o = counties[ocid]
            d = math.hypot(c["x"] - o["x"], c["y"] - o["y"])
            if d < best:
                best = d
        if best < float("inf"):
            nn_dists.append(best)

    mean_d = (sum(nn_dists) / len(nn_dists)) if nn_dists else 50.0
    mean_d = max(1.0, float(mean_d))

    if counties:
        xs = [c["x"] for c in counties.values()]
        ys = [c["y"] for c in counties.values()]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
    else:
        x_min, x_max, y_min, y_max = 0.0, 1000.0, 0.0, 1000.0

    x_span = max(1.0, x_max - x_min)
    y_span = max(1.0, y_max - y_min)

    for cid, c in counties.items():
        # Map y grows downward (south): smaller y is further north.
        c["north_frac"] = max(0.0, min(1.0, (y_max - c["y"]) / y_span))
        c["west_frac"] = max(0.0, min(1.0, (x_max - c["x"]) / x_span))
        nbrs = c["neighbours"]
        if nbrs:
            nbr_elevs = [counties[n]["elevation"] for n in nbrs]
            mean_nbr = sum(nbr_elevs) / len(nbr_elevs)
            max_nbr = max(nbr_elevs)
            c["valley"] = bool(
                c["elevation"] < mean_nbr - 0.02 or c["elevation"] < max_nbr - 0.08
            )
        else:
            c["valley"] = bool(c["elevation"] < 0.20)
        c["wetland"] = bool((cid in wet_ids) or c["elevation"] < 0.12)

    gs = _one(
        conn,
        "MATCH (g:GameState) RETURN g.world_name, g.id ORDER BY g.id LIMIT 1",
    )
    world_seed = str(
        (gs[0] if gs and gs[0] else None)
        or (gs[1] if gs and gs[1] else None)
        or "sovereign"
    )

    return {
        "counties": counties,
        "D": mean_d,
        "x_min": x_min,
        "x_max": x_max,
        "y_min": y_min,
        "y_max": y_max,
        "world_seed": world_seed,
        "place_to_county": {},
    }


def climate_table(conn):
    """Return the cached per-county climate table for `conn`."""
    key = id(conn)
    entry = _CLIMATE_CACHE.get(key)
    if entry is not None and entry.get("conn") is conn:
        return entry["data"]
    if len(_CLIMATE_CACHE) >= 8:
        _CLIMATE_CACHE.clear()
    data = _build_climate(conn)
    _CLIMATE_CACHE[key] = {"conn": conn, "data": data}
    return data


# ---------------------------------------------------------------------------
# 2. Temperature per county (deg C)
# ---------------------------------------------------------------------------

def county_temperature(county, month: int, minute: int = 720) -> float:
    """Temperature (deg C) from month + elevation lapse + northward term + diurnal cycle.

    Seasonal base peaks in July (month 7) and troughs in January (month 1).
    Map y grows downward (south), so `north_frac` is `(y_max - y) / (y_max - y_min)`.
    """
    m = max(1, min(12, int(month or 1)))
    seasonal = 12.5 - 9.0 * math.cos((m - 1) * math.pi / 6.0)
    elev = max(0.0, float(county.get("elevation", 0.0)))
    lapse = 9.0 * elev
    north = 3.5 * float(county.get("north_frac", 0.5))
    min_mod = int(minute if minute is not None else 720) % 1440
    diurnal = -0.8 * math.cos(((min_mod - 300) % 1440) * 2.0 * math.pi / 1440.0)
    return round(seasonal - lapse - north + diurnal, 1)


# ---------------------------------------------------------------------------
# 3. Fronts — spawn, drift, strength curve, contiguous BORDERS clumps
# ---------------------------------------------------------------------------

def _front_strength_at_age(fid: str, kind: str, age: int, life: int) -> float:
    """Strength curve over `life` (2..5 days): rising, holding, fading."""
    u = h01(f"{fid}|pk")
    if kind == "storm":
        peak = 0.90 + 0.08 * u
        if life <= 2:
            curve = (0.92, 0.88)
        elif life == 3:
            curve = (0.90, 1.00, 0.88)
        elif life == 4:
            curve = (0.89, 1.00, 0.96, 0.88)
        else:
            curve = (0.88, 0.95, 1.00, 0.94, 0.88)
        idx = max(0, min(len(curve) - 1, int(age)))
        return round(max(0.86, min(1.0, peak * curve[idx])), 2)

    if kind in ("rain", "snow"):
        peak = 0.56 + 0.26 * u
    elif kind == "showers":
        peak = 0.42 + 0.24 * u
    else:
        peak = 0.48 + 0.28 * u

    if life <= 2:
        curve = (0.85, 0.65)
    elif life == 3:
        curve = (0.72, 1.00, 0.62)
    elif life == 4:
        curve = (0.68, 1.00, 0.94, 0.58)
    else:
        curve = (0.65, 0.90, 1.00, 0.85, 0.55)
    idx = max(0, min(len(curve) - 1, int(age)))
    return round(max(0.20, min(0.84, peak * curve[idx])), 2)


def _wobbled_radius(fid: str, r: float, dx: float, dy: float) -> float:
    """Soft noise-wobbled edge radius at direction `(dx, dy)` for front `fid`."""
    theta = math.atan2(dy, dx)
    p1 = h01(f"{fid}|w1") * 2.0 * math.pi
    p2 = h01(f"{fid}|w2") * 2.0 * math.pi
    wobble = 0.14 * math.sin(2.0 * theta + p1) + 0.08 * math.cos(3.0 * theta + p2)
    return r * (1.0 + wobble)


def _front_pos(front, minute: int = 0):
    frac = max(0.0, min(1.0, float(minute or 0) / 1440.0))
    return (
        float(front["x"]) + float(front["vx"]) * frac,
        float(front["y"]) + float(front["vy"]) * frac,
    )


def _front_clump_map(front, climate, minute: int = 0, max_counties: int = 6):
    """Return `{county_id: local_strength}` for the contiguous BORDERS-connected
    clump of counties covered by `front` at `minute`."""
    counties = climate["counties"]
    if not counties:
        return {}
    fx, fy = _front_pos(front, minute)
    r = max(1.0, float(front["r"]))
    fid = str(front.get("id") or "f")
    base_s = float(front.get("strength", 0.6))

    # Find anchor county closest to (fx, fy), preferring counties with >= 1 neighbour.
    connected_cids = [cid for cid, c in counties.items() if c["neighbours"]]
    pool = connected_cids if connected_cids else sorted(counties)
    anchor = min(
        pool,
        key=lambda cid: (
            math.hypot(counties[cid]["x"] - fx, counties[cid]["y"] - fy),
            cid,
        ),
    )

    ratios = {}
    inside = set()
    for cid, c in counties.items():
        dx = c["x"] - fx
        dy = c["y"] - fy
        dist = math.hypot(dx, dy)
        eff_r = max(1.0, _wobbled_radius(fid, r, dx, dy))
        ratio = dist / eff_r
        ratios[cid] = ratio
        if ratio <= 1.0:
            inside.add(cid)

    inside.add(anchor)
    cap = max(2, int(max_counties))

    # Grow a single BORDERS-connected component from `anchor` in order of ratio.
    comp = [anchor]
    in_comp = {anchor}
    while len(comp) < cap:
        candidates = []
        for u_cid in comp:
            for nb in counties[u_cid]["neighbours"]:
                if nb not in in_comp and nb in inside:
                    candidates.append(nb)
        if not candidates:
            break
        best_nb = min(candidates, key=lambda cid: (ratios[cid], cid))
        in_comp.add(best_nb)
        comp.append(best_nb)

    # Guarantee at least one BORDERS-connected pair (>= 2 counties) when possible.
    if len(comp) < 2 and counties[anchor]["neighbours"]:
        best_nb = min(
            counties[anchor]["neighbours"],
            key=lambda cid: (ratios.get(cid, 99.0), cid),
        )
        in_comp.add(best_nb)
        comp.append(best_nb)

    out = {}
    for cid in comp:
        rat = min(1.0, max(0.0, ratios.get(cid, 0.8)))
        falloff = 1.0 if rat <= 0.60 else (1.0 - 0.35 * ((rat - 0.60) / 0.40))
        if front.get("kind") == "storm":
            loc_s = max(0.86, min(1.0, base_s * max(0.92, falloff)))
        else:
            loc_s = max(0.20, min(0.84, base_s * falloff))
        out[cid] = round(loc_s, 2)
    return out


def front_counties(conn, front, minute: int = 0):
    """Return the set of county ids in `front`'s BORDERS-connected clump at `minute`."""
    clim = climate_table(conn)
    n_counties = len(clim["counties"])
    max_per = max(2, min(6, int(n_counties * MAX_COVERAGE_FRAC)))
    return set(_front_clump_map(front, clim, minute=minute, max_counties=max_per))


def _has_connected_pair_within(x: float, y: float, r: float, counties: dict) -> bool:
    """True when at least two BORDERS-connected counties lie within `0.72 * r` of `(x, y)`."""
    limit = 0.72 * r
    close = {
        cid
        for cid, c in counties.items()
        if math.hypot(c["x"] - x, c["y"] - y) <= limit
    }
    for cid in close:
        for nb in counties[cid]["neighbours"]:
            if nb in close:
                return True
    return False


def _steer_velocity(
    x: float, y: float, r: float, vx: float, vy: float, climate, seed_key: str
):
    """Ensure `(x + vx, y + vy)` lands over a BORDERS-connected county pair and moves by ~D."""
    counties = climate["counties"]
    D = climate["D"]
    if not counties:
        return round(vx, 1), round(vy, 1)
    nx, ny = x + vx, y + vy
    if (
        _has_connected_pair_within(nx, ny, r, counties)
        and math.hypot(vx, vy) >= 0.40 * D
    ):
        return round(vx, 1), round(vy, 1)

    # Pick a midpoint between two bordering counties ~0.5D..1.8D away (preferring east).
    targets = []
    seen_pairs = set()
    for cid, c in sorted(counties.items()):
        for nb in c["neighbours"]:
            pair = (cid, nb) if cid < nb else (nb, cid)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            o = counties[nb]
            if math.hypot(c["x"] - o["x"], c["y"] - o["y"]) > 1.35 * r:
                continue
            mx = 0.5 * (c["x"] + o["x"])
            my = 0.5 * (c["y"] + o["y"])
            dist = math.hypot(mx - x, my - y)
            if 0.35 * D <= dist <= 2.10 * D:
                targets.append((mx, my, dist))

    if not targets:
        for cid, c in sorted(counties.items()):
            dist = math.hypot(c["x"] - x, c["y"] - y)
            if dist > 1.0:
                targets.append((c["x"], c["y"], dist))
    if not targets:
        return round(vx, 1), round(vy, 1)

    east = [t for t in targets if t[0] > x + 0.10 * D]
    pool = east if east else targets
    mx, my, _dist = pool[_crc(seed_key) % len(pool)]
    dvx = round(mx - x, 1)
    dvy = round(my - y, 1)
    if abs(dvx) < 0.2 and abs(dvy) < 0.2:
        dvx = round(0.6 * D, 1)
    return dvx, dvy


def _pick_front_kind(
    seed_key: str, birth_temp: float, month: int, wetness: float = 0.5
) -> str:
    """Choose front kind (`rain|showers|snow|overcast|storm`), respecting temp rules."""
    u = h01(f"{seed_key}|kind")
    if birth_temp <= 1.0:
        if u < 0.58:
            return "snow"
        if u < 0.74:
            return "overcast"
        if u < 0.88:
            return "showers"
        return "storm"
    # Above 1 C (and strictly when > 3 C), never spawn a 'snow' front.
    if month in (6, 7, 8):
        lean = max(0.0, min(1.0, float(wetness))) - 0.5
        showers_cut = 0.38 + 0.12 * lean
        rain_cut = 0.68 + 0.32 * lean
        overcast_cut = 0.90 - 0.08 * lean
        if u < showers_cut:
            return "showers"
        if u < rain_cut:
            return "rain"
        if u < overcast_cut:
            return "overcast"
        return "storm"
    if u < 0.42:
        return "rain"
    if u < 0.68:
        return "showers"
    if u < 0.88:
        return "overcast"
    return "storm"


def _spawn_front(climate, day_ord: int, slot: int, existing_fronts):
    counties = climate["counties"]
    if not counties:
        return None
    D = climate["D"]
    seed = climate["world_seed"]
    dt = datetime.date.fromordinal(max(1, int(day_ord)))
    month = dt.month
    skey = f"{seed}|spawn|{day_ord}|{slot}"

    # Prefer counties that have a bordering neighbour within 1.75 * D and are not
    # already right under an existing front center.
    def _min_nbr_d(cid):
        c = counties[cid]
        if not c["neighbours"]:
            return float("inf")
        return min(
            math.hypot(c["x"] - counties[nb]["x"], c["y"] - counties[nb]["y"])
            for nb in c["neighbours"]
        )

    cids = [
        cid for cid in sorted(counties)
        if counties[cid]["neighbours"] and _min_nbr_d(cid) <= 1.75 * D
    ]
    if not cids:
        cids = sorted(cid for cid, c in counties.items() if c["neighbours"]) or sorted(counties)

    spaced = [
        cid
        for cid in cids
        if all(
            math.hypot(counties[cid]["x"] - float(f["x"]), counties[cid]["y"] - float(f["y"]))
            >= 1.35 * D
            for f in existing_fronts
        )
    ]
    pool = spaced if spaced else cids

    # In winter, if no existing front is over cold ground (temp <= 1 C), weight
    # cold hill/northern counties on slot 0 so winter hills reliably see snow.
    need_cold_front = month in (12, 1, 2) and not any(
        f.get("kind") == "snow" for f in existing_fronts
    )

    weights = []
    total_w = 0.0
    for cid in pool:
        c = counties[cid]
        w = 0.6 + 1.8 * c["west_frac"] + (1.2 if c["coastal"] else 0.0)
        if need_cold_front and county_temperature(c, month, 720) <= 1.0:
            w += 3.5 + 2.0 * max(0.0, c["elevation"])
        weights.append((cid, w))
        total_w += w

    pick_u = h01(f"{skey}|c") * total_w
    acc = 0.0
    chosen_cid = pool[-1]
    for cid, w in weights:
        acc += w
        if pick_u <= acc:
            chosen_cid = cid
            break

    c0 = counties[chosen_cid]
    fid = f"f{day_ord % 10000}_{slot}"
    life = 2 + (_crc(f"{skey}|life") % 4)  # 2..5 days
    r_mult = 1.10 + 1.25 * h01(f"{skey}|r")  # 1.10..2.35 (within 1.0..2.5)
    nbr_d = _min_nbr_d(chosen_cid)
    if nbr_d < float("inf"):
        r = max(D * r_mult, 1.42 * nbr_d)
    else:
        r = D * r_mult
    r = round(min(2.5 * D, max(1.0 * D, r)), 1)

    t0 = county_temperature(c0, month, 720)
    wetness = (
        summer_wetness_at(c0["x"], c0["y"], dt.year)
        if month in (6, 7, 8)
        else 0.5
    )
    kind = _pick_front_kind(skey, t0, month, wetness=wetness)
    if t0 > 3.0 and kind == "snow":
        kind = "rain"

    raw_vx = D * (0.75 + 0.45 * h01(f"{skey}|vx"))
    raw_vy = D * ((h01(f"{skey}|vy") - 0.5) * 0.65)
    vx, vy = _steer_velocity(
        c0["x"], c0["y"], r, raw_vx, raw_vy, climate, f"{skey}|steer"
    )
    strength = _front_strength_at_age(fid, kind, 0, life)

    return {
        "id": fid,
        "kind": kind,
        "x": round(c0["x"], 1),
        "y": round(c0["y"], 1),
        "r": r,
        "strength": strength,
        "vx": vx,
        "vy": vy,
        "born": int(day_ord),
        "life": int(life),
    }


def _target_front_count(num_counties: int) -> int:
    if num_counties <= 0:
        return 0
    return max(1, min(7, int(round(num_counties / 12.0))))


def _step_one_day(climate, state: dict, day_ord: int):
    """Advance fronts and lying snow across calendar day `day_ord`."""
    counties = climate["counties"]
    if not counties:
        state["cursor"] = int(day_ord)
        state["fronts"] = []
        state["snow"] = {}
        return

    D = climate["D"]
    seed = climate["world_seed"]
    month = datetime.date.fromordinal(max(1, int(day_ord))).month
    prev_fronts = state.get("fronts") or []

    # 1. Advance surviving fronts to the start of `day_ord`.
    live_fronts = []
    for f in prev_fronts:
        born = int(f.get("born") or day_ord)
        life = max(2, min(5, int(f.get("life") or 3)))
        age = int(day_ord) - born
        if age < 0 or age >= life:
            continue
        fid = str(f.get("id") or f"f{born}_0")
        r = round(float(f.get("r") or D * 1.4), 1)
        nx = float(f["x"]) + float(f["vx"])
        ny = float(f["y"]) + float(f["vy"])

        # Gentle day-to-day wind wobble, steered to stay over the county graph.
        wvx = D * (0.75 + 0.45 * h01(f"{seed}|vx|{fid}|{day_ord}"))
        wvy = D * ((h01(f"{seed}|vy|{fid}|{day_ord}") - 0.5) * 0.65)
        vx, vy = _steer_velocity(nx, ny, r, wvx, wvy, climate, f"{seed}|st|{fid}|{day_ord}")

        # Update kind if a snow front drifted into warm territory (> 1 C).
        anchor_cid = min(
            counties,
            key=lambda cid: math.hypot(counties[cid]["x"] - nx, counties[cid]["y"] - ny),
        )
        anchor_temp = county_temperature(counties[anchor_cid], month, 720)
        kind = str(f.get("kind") or "rain")
        if kind == "snow" and anchor_temp > 1.0:
            kind = "rain"
        elif kind in ("rain", "showers") and anchor_temp <= 0.5:
            kind = "snow"
        if anchor_temp > 3.0 and kind == "snow":
            kind = "rain"

        strength = _front_strength_at_age(fid, kind, age, life)
        live_fronts.append({
            "id": fid,
            "kind": kind,
            "x": round(nx, 1),
            "y": round(ny, 1),
            "r": round(float(f.get("r") or D * 1.4), 1),
            "strength": strength,
            "vx": vx,
            "vy": vy,
            "born": born,
            "life": life,
        })

    # 2. Spawn new fronts up to ~1 per 12 counties, respecting the 40% county cap.
    target_n = _target_front_count(len(counties))
    max_total_cov = max(2, int(len(counties) * MAX_COVERAGE_FRAC))
    max_per_front = max(2, min(6, max_total_cov // max(1, target_n)))

    covered_now = set()
    for f in live_fronts:
        covered_now.update(_front_clump_map(f, climate, minute=0, max_counties=max_per_front))

    slot = 0
    while len(live_fronts) < target_n and slot < target_n + 3:
        if len(covered_now) + 2 > max_total_cov and len(live_fronts) >= 1:
            break
        nf = _spawn_front(climate, day_ord, slot, live_fronts)
        slot += 1
        if nf is None:
            break
        clump = _front_clump_map(nf, climate, minute=0, max_counties=max_per_front)
        if len(covered_now | set(clump)) > max_total_cov and len(live_fronts) >= 1:
            break
        live_fronts.append(nf)
        covered_now.update(clump)

    # 3. Update lying snow per county across 6 slices of day `day_ord` (4h each).
    snow = {
        cid: float(val)
        for cid, val in (state.get("snow") or {}).items()
        if cid in counties and float(val) > 0.0
    }
    slices = (120, 360, 600, 840, 1080, 1320)
    dt_frac = 1.0 / len(slices)

    snow_add = {cid: 0.0 for cid in counties}
    rain_Load = {cid: 0.0 for cid in counties}

    for m_slice in slices:
        cov_at_m = _all_front_coverage(live_fronts, climate, m_slice)
        for cid, (f, loc_s) in cov_at_m.items():
            f_kind = f.get("kind")
            if f_kind not in PRECIP_KINDS:
                continue
            tc = county_temperature(counties[cid], month, m_slice)
            mult = 0.55 if f_kind == "showers" else (1.20 if f_kind == "storm" else 1.0)
            if tc <= 1.0:
                snow_add[cid] += dt_frac * (0.28 + 0.55 * loc_s) * mult
            else:
                rain_Load[cid] += dt_frac * loc_s * mult

    new_snow = {}
    for cid, c in counties.items():
        cur_s = snow.get(cid, 0.0)
        s_fall = snow_add[cid]
        r_fall = rain_Load[cid]
        if cur_s <= 0.0 and s_fall <= 0.0:
            continue
        t_day = county_temperature(c, month, 840)
        elev = max(0.0, float(c["elevation"]))
        # High ground keeps snow longer (smaller melt factor).
        high_keep = 1.0 / (1.0 + 1.25 * elev)
        if s_fall > 0.0:
            melt = max(0.0, t_day) * 0.025 * high_keep
        else:
            melt = (0.025 + max(0.0, t_day) * 0.050 + 0.22 * r_fall) * high_keep
        val = max(0.0, min(1.0, cur_s + s_fall - melt))
        val = round(val, 3)
        if val >= 0.01:
            new_snow[cid] = val

    state["cursor"] = int(day_ord)
    state["fronts"] = live_fronts
    state["snow"] = new_snow


def _all_front_coverage(fronts, climate, minute: int):
    """Return `{county_id: (front, local_strength)}` across all `fronts` at `minute`,
    capped so at most 40% of counties are under fronts and every front's covered
    counties form a BORDERS-connected clump of >= 2 counties."""
    counties = climate["counties"]
    if not counties or not fronts:
        return {}
    max_total = max(2, int(len(counties) * MAX_COVERAGE_FRAC))
    max_per = max(2, min(6, max_total // max(1, len(fronts))))
    covered = {}
    for f in fronts:
        clump = _front_clump_map(f, climate, minute=minute, max_counties=max_per)
        new_cids = set(clump) - set(covered)
        if len(covered) + len(new_cids) > max_total and covered:
            continue
        for cid, loc_s in clump.items():
            prev = covered.get(cid)
            if prev is None or loc_s > prev[1]:
                covered[cid] = (f, loc_s)
    return covered


# ---------------------------------------------------------------------------
# 4. State load / compact save & daily_pass
# ---------------------------------------------------------------------------

def _load_state(conn) -> dict:
    try:
        row = _one(
            conn,
            "MATCH (g:GameState) RETURN g.weather_state ORDER BY g.id LIMIT 1",
        )
    except Exception as exc:
        print(f"[weather] _load_state query skipped: {exc}")
        return {}
    raw = row[0] if row and row[0] else ""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError) as exc:
        print(f"[weather] _load_state json skipped: {exc}")
        return {}


def has_state(conn) -> bool:
    """True when `GameState.weather_state` has been seeded with a day cursor."""
    st = _load_state(conn)
    return bool(st and int(st.get("cursor") or 0) > 0)


def _pack_state(state: dict) -> str:
    """Round all numbers and enforce the < 1,500-byte budget on `weather_state`."""
    cursor = int(state.get("cursor") or 0)
    fronts = []
    for f in state.get("fronts") or []:
        fronts.append({
            "id": str(f.get("id") or "f0"),
            "kind": str(f.get("kind") or "rain"),
            "x": round(float(f.get("x") or 0.0), 1),
            "y": round(float(f.get("y") or 0.0), 1),
            "r": round(float(f.get("r") or 50.0), 1),
            "strength": round(float(f.get("strength") or 0.5), 2),
            "vx": round(float(f.get("vx") or 0.0), 1),
            "vy": round(float(f.get("vy") or 0.0), 1),
            "born": int(f.get("born") or cursor),
            "life": int(f.get("life") or 3),
        })
    snow_items = [
        (str(cid), round(float(val), 3))
        for cid, val in (state.get("snow") or {}).items()
        if round(float(val), 3) >= 0.01
    ]
    snow_items.sort(key=lambda kv: (-kv[1], kv[0]))

    def _encode(f_list, s_list):
        payload = {
            "cursor": cursor,
            "fronts": f_list,
            "snow": {k: v for k, v in s_list},
        }
        return json.dumps(payload, separators=(",", ":"))

    raw = _encode(fronts, snow_items)
    while len(raw.encode("utf-8")) > MAX_STATE_BYTES and snow_items:
        snow_items.pop()
        raw = _encode(fronts, snow_items)
    while len(raw.encode("utf-8")) > MAX_STATE_BYTES and len(fronts) > 1:
        fronts.pop()
        raw = _encode(fronts, snow_items)
    return raw


def _save_state(conn, state: dict):
    """Write `weather_state` alone in its own auto-committed statement."""
    raw = _pack_state(state)
    conn.execute("MATCH (g:GameState) SET g.weather_state = $s", {"s": raw})


def _today_ord(conn) -> int:
    row = _one(
        conn,
        "MATCH (g:GameState) RETURN g.current_date ORDER BY g.id LIMIT 1",
    )
    if row and row[0] is not None:
        return int(row[0].toordinal())
    return datetime.date(1066, 10, 14).toordinal()


def daily_pass(conn, day_ord, events=None) -> int:
    """Step weather state to `day_ord`.

    - Empty cursor: seed state for `day_ord` (warming up 3 days so fronts have
      natural ages and initial winter snow is laid).
    - `day_ord <= cursor`: no-op (returns 0).
    - `day_ord > cursor`: step day-by-day from `max(cursor + 1, day_ord - 9)`
      to `day_ord` (at most 10 days), then write `weather_state` once, alone,
      auto-committed.
    """
    ensure_schema(conn)
    target_ord = int(day_ord) if day_ord else _today_ord(conn)
    st = _load_state(conn)
    cursor = int(st.get("cursor") or 0)
    if cursor >= target_ord:
        return 0

    clim = climate_table(conn)
    if cursor == 0:
        st = {"cursor": target_ord - 3, "fronts": [], "snow": {}}
        for d in range(target_ord - 2, target_ord + 1):
            _step_one_day(clim, st, d)
        _save_state(conn, st)
        return 1

    start_day = max(cursor + 1, target_ord - (MAX_CATCHUP_DAYS - 1))
    if start_day > cursor + 1:
        # On a large jump (> 10 days): drop fronts that expired before the
        # window (any survivor is stepped by the loop below), and melt lying
        # snow over the skipped days with the quiet-day melt rate, using the
        # temperature of the middle skipped day. In-memory only; the single
        # _save_state below is the one write.
        st["fronts"] = [
            f for f in (st.get("fronts") or [])
            if int(f.get("born") or 0) + int(f.get("life") or 0) > start_day
        ]
        skipped = start_day - (cursor + 1)
        mid = cursor + 1 + skipped // 2
        month = datetime.date.fromordinal(max(1, mid)).month
        melted = {}
        for cid, val in (st.get("snow") or {}).items():
            c = clim["counties"].get(cid)
            if not c:
                continue
            t_day = county_temperature(c, month, 840)
            high_keep = 1.0 / (1.0 + 1.25 * max(0.0, float(c["elevation"])))
            v = round(max(0.0, float(val) - skipped * (0.025 + max(0.0, t_day) * 0.050) * high_keep), 3)
            if v >= 0.01:
                melted[cid] = v
        st["snow"] = melted

    steps = 0
    for d in range(start_day, target_ord + 1):
        _step_one_day(clim, st, d)
        steps += 1

    _save_state(conn, st)
    return steps


# ---------------------------------------------------------------------------
# 5. Pure reads: weather_at, weather_map, viewer_weather
# ---------------------------------------------------------------------------

def _clock_and_state(conn, minute=None):
    """Read `(current_date, current_time, weather_state)` in one query."""
    try:
        row = _one(
            conn,
            "MATCH (g:GameState) "
            "RETURN g.current_date, g.current_time, g.weather_state "
            "ORDER BY g.id LIMIT 1",
        )
    except Exception as exc:
        print(f"[weather] _clock_and_state weather_state read skipped: {exc}")
        row = _one(
            conn,
            "MATCH (g:GameState) RETURN g.current_date, g.current_time "
            "ORDER BY g.id LIMIT 1",
        )
        if row:
            row = (row[0], row[1], "")

    g_date = row[0] if row and row[0] is not None else datetime.date(1066, 10, 14)
    g_time = int(row[1]) if row and row[1] is not None else 480
    raw_st = row[2] if row and len(row) > 2 and row[2] else ""
    try:
        st = json.loads(raw_st) if raw_st else {}
        if not isinstance(st, dict):
            st = {}
    except (TypeError, ValueError) as exc:
        print(f"[weather] _clock_and_state json skipped: {exc}")
        st = {}

    m_of_day = (int(minute) % 1440) if minute is not None else (g_time % 1440)
    cursor = int(st.get("cursor") or 0)
    if cursor > 0:
        day_ord = cursor
        month = datetime.date.fromordinal(day_ord).month
    else:
        day_ord = int(g_date.toordinal())
        month = int(g_date.month)
    return day_ord, month, m_of_day, st


def _unit_vec(vx: float, vy: float):
    mag = math.hypot(vx, vy)
    if mag <= 1e-9:
        return [1.0, 0.0]
    return [round(vx / mag, 3), round(vy / mag, 3)]


def _global_wind(fronts, world_seed: str, day_ord: int):
    if fronts:
        mx = sum(float(f.get("vx") or 0.0) for f in fronts) / len(fronts)
        my = sum(float(f.get("vy") or 0.0) for f in fronts) / len(fronts)
        if math.hypot(mx, my) > 1e-6:
            return _unit_vec(mx, my)
    ang = (h01(f"{world_seed}|wind|{day_ord}") - 0.5) * 0.5
    return [round(math.cos(ang), 3), round(math.sin(ang), 3)]


def _county_weather_entry(
    cid: str,
    county: dict,
    front_hit,
    snow_map: dict,
    world_seed: str,
    day_ord: int,
    month: int,
    m_of_day: int,
    default_wind,
    seeded: bool,
):
    temp = county_temperature(county, month, m_of_day)
    if not seeded:
        return {
            "county": cid,
            "sky": "clear",
            "storm": False,
            "strength": 0.0,
            "cover": 0.0,
            "fog": 0.0,
            "lying": 0.0,
            "temp": temp,
            "wind": list(default_wind),
        }

    lying = round(max(0.0, min(1.0, float(snow_map.get(cid, 0.0)))), 3)

    if front_hit is not None:
        f, loc_s = front_hit
        f_kind = str(f.get("kind") or "rain")
        strength = round(max(0.15, min(1.0, float(loc_s))), 2)
        if f_kind == "overcast":
            sky = "overcast"
            cover = round(max(0.70, min(0.95, 0.65 + 0.30 * strength)), 2)
            strength = round(min(0.80, strength), 2)
        else:
            sky = "snow" if temp <= 1.0 else "rain"
            if temp > 3.0 and sky == "snow":
                sky = "rain"
            if f_kind == "storm":
                strength = round(max(0.86, min(1.0, float(f.get("strength", 0.9)))), 2)
                cover = round(max(0.90, min(1.0, 0.85 + 0.15 * strength)), 2)
            elif f_kind == "showers":
                strength = round(min(0.80, strength), 2)
                cover = round(max(0.55, min(0.85, 0.50 + 0.35 * strength)), 2)
            else:
                strength = round(min(0.84, strength), 2)
                cover = round(max(0.75, min(1.0, 0.70 + 0.30 * strength)), 2)
        storm = bool(sky in ("rain", "snow") and strength > 0.85)
        f_wind = _unit_vec(float(f.get("vx") or 1.0), float(f.get("vy") or 0.0))
        return {
            "county": cid,
            "sky": sky,
            "storm": storm,
            "strength": strength,
            "cover": cover,
            "fog": 0.0,
            "lying": lying,
            "temp": temp,
            "wind": f_wind,
        }

    # Fair weather where no front covers the county: clear, fair, or overcast.
    u_fair = h01(f"{world_seed}|fair|{cid}|{day_ord}")
    u_cov = h01(f"{world_seed}|cov|{cid}|{day_ord}")
    clear_cut = 0.40 if county["coastal"] else 0.55
    fair_cut = 0.78 if county["coastal"] else 0.88
    if u_fair < clear_cut:
        sky = "clear"
        cover = round(0.15 * u_cov, 2)
        strength = 0.0
    elif u_fair < fair_cut:
        sky = "clear"
        cover = round(0.20 + 0.25 * u_cov, 2)
        strength = 0.0
    else:
        sky = "overcast"
        cover = round(0.70 + 0.20 * u_cov, 2)
        strength = round(0.20 + 0.25 * u_cov, 2)

    # Dawn fog on calm clear/fair mornings in valleys, wetlands and coasts.
    fog = 0.0
    if sky == "clear" and (county["valley"] or county["wetland"] or county["coastal"]):
        u_fog = h01(f"{world_seed}|fog|{cid}|{day_ord}")
        if u_fog < 0.45:
            peak = 0.50 + 0.50 * h01(f"{world_seed}|fog_pk|{cid}|{day_ord}")
            haar = bool(
                county["coastal"] and h01(f"{world_seed}|haar|{cid}|{day_ord}") < 0.30
            )
            hold_end = 840.0 if haar else 510.0
            fade_end = 990.0 if haar else 630.0
            if 240 <= m_of_day < 300:
                fog = round(peak * ((m_of_day - 240.0) / 60.0), 2)
            elif 300 <= m_of_day <= hold_end:
                fog = round(peak, 2)
            elif hold_end < m_of_day < fade_end:
                fog = round(
                    peak * ((fade_end - m_of_day) / (fade_end - hold_end)), 2
                )

    return {
        "county": cid,
        "sky": sky,
        "storm": False,
        "strength": strength,
        "cover": cover,
        "fog": fog,
        "lying": lying,
        "temp": temp,
        "wind": list(default_wind),
    }


def _resolve_county(conn, clim, node_id=None, county_id=None):
    counties = clim["counties"]
    if county_id and county_id in counties:
        return county_id
    if not node_id:
        return county_id
    if node_id in counties:
        return node_id
    cache = clim["place_to_county"]
    if node_id in cache:
        return cache[node_id]
    resolved = rider_fog._county_of_place(conn, node_id)
    if resolved:
        cache[node_id] = resolved
    return resolved


def weather_at(conn, node_id=None, minute=None, county_id=None) -> dict:
    """Pure read of the weather at `node_id` or `county_id` at `minute`."""
    clim = climate_table(conn)
    counties = clim["counties"]
    cid = _resolve_county(conn, clim, node_id=node_id, county_id=county_id)
    day_ord, month, m_of_day, st = _clock_and_state(conn, minute=minute)
    seeded = bool(st and int(st.get("cursor") or 0) > 0)
    fronts = (st.get("fronts") or []) if seeded else []
    wind = _global_wind(fronts, clim["world_seed"], day_ord) if seeded else [1.0, 0.0]

    if not cid or cid not in counties:
        return {
            "county": cid,
            "sky": "clear",
            "storm": False,
            "strength": 0.0,
            "cover": 0.0,
            "fog": 0.0,
            "lying": 0.0,
            "temp": 12.0,
            "wind": wind,
        }

    front_hit = None
    if seeded and fronts:
        cov = _all_front_coverage(fronts, clim, m_of_day)
        front_hit = cov.get(cid)

    return _county_weather_entry(
        cid=cid,
        county=counties[cid],
        front_hit=front_hit,
        snow_map=(st.get("snow") or {}) if seeded else {},
        world_seed=clim["world_seed"],
        day_ord=day_ord,
        month=month,
        m_of_day=m_of_day,
        default_wind=wind,
        seeded=seeded,
    )


def weather_map(conn, minute=None) -> dict:
    """Pure read of the whole world's weather and continuous front positions at `minute`."""
    clim = climate_table(conn)
    counties = clim["counties"]
    day_ord, month, m_of_day, st = _clock_and_state(conn, minute=minute)
    seeded = bool(st and int(st.get("cursor") or 0) > 0)
    raw_fronts = (st.get("fronts") or []) if seeded else []
    wind = _global_wind(raw_fronts, clim["world_seed"], day_ord) if seeded else [1.0, 0.0]
    snow_map = (st.get("snow") or {}) if seeded else {}

    cov = _all_front_coverage(raw_fronts, clim, m_of_day) if (seeded and raw_fronts) else {}
    county_out = {}
    for cid, c in counties.items():
        entry = _county_weather_entry(
            cid=cid,
            county=c,
            front_hit=cov.get(cid),
            snow_map=snow_map,
            world_seed=clim["world_seed"],
            day_ord=day_ord,
            month=month,
            m_of_day=m_of_day,
            default_wind=wind,
            seeded=seeded,
        )
        county_out[cid] = {
            "sky": entry["sky"],
            "storm": entry["storm"],
            "strength": entry["strength"],
            "cover": entry["cover"],
            "fog": entry["fog"],
            "lying": entry["lying"],
            "temp": entry["temp"],
        }

    fronts_out = []
    for f in raw_fronts:
        fx, fy = _front_pos(f, m_of_day)
        f_kind = str(f.get("kind") or "rain")
        if counties:
            near_cid = min(
                counties,
                key=lambda cid: math.hypot(counties[cid]["x"] - fx, counties[cid]["y"] - fy),
            )
            if f_kind == "snow" and county_temperature(counties[near_cid], month, m_of_day) > 1.0:
                f_kind = "rain"
        fronts_out.append({
            "id": str(f.get("id") or "f0"),
            "x": round(fx, 1),
            "y": round(fy, 1),
            "r": round(float(f.get("r") or 50.0), 1),
            "kind": f_kind,
            "strength": round(float(f.get("strength") or 0.5), 2),
            "vx": round(float(f.get("vx") or 0.0), 1),
            "vy": round(float(f.get("vy") or 0.0), 1),
        })

    return {
        "minute": m_of_day,
        "wind": wind,
        "counties": county_out,
        "fronts": fronts_out,
    }


def _positioned_rows(conn):
    """Build positioned journey rows for `rider_fog.viewer_county`."""
    try:
        import tick_engine
        if getattr(tick_engine, "_conn", None) is conn:
            return tick_engine._positioned_journeys()
        from db import journey_runtime
        row = _one(
            conn,
            "MATCH (g:GameState) RETURN g.journeys ORDER BY g.id LIMIT 1",
        )
        journeys = json.loads(row[0]) if row and row[0] else []
        # merchant train rows are written without their road (scarcity P0): put it back
        from db import merchant_travel
        journeys = merchant_travel.hydrate_rows(conn, journeys)
        out = []
        for j in journeys:
            if j.get("v") == 2:
                t = journey_runtime.party_frac(j)
            else:
                t = min(1.0, j["minutes_done"] / max(1, j["minutes_total"]))
            pos = tick_engine.road_position(j["from"], j["to"], j["path"], t)
            x, y = tick_engine.road_point_at(j["path"], t)
            out.append({
                "character_id": j["char_id"],
                "position": pos,
                "x": x,
                "y": y,
                "eta_minutes": j["minutes_total"] - j["minutes_done"],
                "is_player": bool(j.get("is_player")),
                "kind": str(j.get("kind", "")),
                "_j": j,
            })
        return out
    except Exception as exc:
        print(f"[weather] positioned journeys lookup skipped: {exc}")
        return []


def viewer_weather(conn, viewer_id=None) -> dict:
    """Weather for the viewer's current county (`rider_fog.viewer_county`, journey-aware)."""
    if viewer_id is None:
        viewer_id = rider_fog.player_id(conn)
    rows = _positioned_rows(conn)
    cid = rider_fog.viewer_county(conn, viewer_id, rows)
    return weather_at(conn, county_id=cid)
