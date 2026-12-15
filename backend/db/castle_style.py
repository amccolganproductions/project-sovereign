"""How a castle LOOKS — one resolver for its stone, its masonry, its roofs,
its weathering and its banner, shared by every tier that draws it.

    castle_style(conn, fort_id, plan) -> dict

The settlement tier (world_api.world_settlement) attaches the result to the
Keep lot as `style` at SERVE time; the interior tier's building payload
(world_api.world_building) is meant to carry the same dict, so a castle looks
the same inside and out. It is never written into a cached layout: grounds
layouts are cached per world and the lots in the cache must stay
byte-identical (castle_grounds.py's small-keep identity law), and attaching at
serve time is also what gives existing worlds the new look with no doctor.

PURE AND CHEAP. Deterministic from what the world already holds, with no rng
state: the same fort answers the same dict on every call, on every boot. Seven
small queries anchored on an id (no scans, no correlated EXISTS, no ANY(), no
*0.. paths, no LIMIT) plus arithmetic: about 12 ms warm with the plan in hand
(the border check's fixed four-hop chain is 5 of them), and castle_tier()'s
three more when there is no plan. Once per settlement request.

What decides what:

- RANK (`plan["tier"]`, the tier the castle was DESIGNED for — castle_tier()
  at plan time, so it always agrees with the massing on screen; castle_tier()
  itself when there is no plan). castle_tier() adds one for a fort christened
  "... Castle", the generator's wealth marker (poi_generator promotes the seat
  of a county whose wealth_mult reached 2.0); that step is taken back off here
  and read as WEALTH instead, so rank is the title's own.
- WEALTH: "... Castle" is rich. Poor is a county the generator docked and never
  paid back — it borders a mountain and has neither sea nor river
  (poi_generator: mountain -0.2, sea +0.5, river +0.5). Treasury gold is NOT
  read: it moves with play, and a wall's masonry must not change when a
  lord's coffers do.
- BORDER: the fort's county borders a county of another kingdom (the map's
  own CONTAINS chain Kingdom > Duchy > County).
- REGION, from where the castle actually stands: grey granite in the uplands
  (county elevation above 0.6 — poi_generator's own "has mountain" line, safe
  below every world's mountain threshold — or a county against the mountains
  above 0.3); pale limestone on the coast (the fort within COAST_PX of the edge
  of a sea its county borders); red sandstone in the low river vales; warm
  sandstone in the rest of the lowland. Neighbouring castles stand on
  neighbouring ground and share a stone, so a region reads as a place. The
  plan's 1-of-3 `style.tint` survives only as a small shade within the stone.

Masonry: crisp ashlar for kings and dukes (and emperors); squared rubble with
ashlar dressings for counts — full dressings for a rich one; rough rubble with
little dressing for the landless, a poor count and a count's border keep. A
minority of castles (deterministic per fort) are limewashed, white or ochre,
with the dressings left as stone.

WINDOW ARCH (`window_arch`, 2026-09-24): 'round' — Romanesque, the heads of
most castles' windows in 1066 — or 'pointed', the new work of a grander
builder (the user: a mix per castle, mostly round, pointed on the grander
ones). Rolled per fort by crc32 (never the plan's rng), pointed the likelier
the higher the rank (WINDOW_POINTED_P) and the richer the castle; about a
third of a world's castles, counts being most of them, come out pointed.
Every window of the castle takes it (db/castle_windows.py serves the crown
height; the client draws the arch).

TOWER FORM (`tower_form`, 2026-09-25): 'smooth' or 'faceted' — how the
settlement tier and roof view draw a keep's round tower (a served polygon of
12+ sides); the user liked smooth better and asked each castle to roll its
own; rolled per fort by crc32, smooth about 7 in 10 (TOWER_SMOOTH_P); an
eight-sided curtain tower is always faceted (the client's rule).

GROUP ROUND (`group_round`, 2026-09-25): how a round-arched castle draws a
group of crowded windows outside, 'arcade' or 'frame'; the user saw both and
wanted both; rolled per fort by crc32, about half each (GROUP_ARCADE_P); a
pointed castle ignores it.

BANNER. The world keeps no house colours: Character.dynasty is a name and
nothing more, and there is no heraldry anywhere in the data. So the banner
falls back to the realm's MAP colour — the political overlay's
(game/src/world/PoliticalOverlay.ts realmColor, mirrored below; the probe
checks the palette against the TS source). The field is the colour of the
realm at the lord's rank (his county for a count, his duchy for a duke, the
kingdom for a king), the charge the colour of the kingdom it lies in, or a
metal when that would be the same colour or too close to read.
"""
import json
import math
import zlib

from db.castle_tier import fort_kind

STYLE_VERSION = 1

# ---- the realm colours: game/src/world/PoliticalOverlay.ts ------------------
# REALM_PALETTE and realmColor(), verbatim. The probe parses the TS file and
# fails if the palette drifts.
REALM_PALETTE = (
    (0.75, 0.29, 0.27),  # crimson
    (0.83, 0.66, 0.25),  # gold
    (0.38, 0.6, 0.32),   # forest
    (0.3, 0.62, 0.61),   # teal
    (0.36, 0.51, 0.75),  # azure
    (0.6, 0.42, 0.72),   # amethyst
    (0.82, 0.51, 0.28),  # amber
    (0.78, 0.45, 0.58),  # rose
    (0.55, 0.6, 0.29),   # olive
    (0.44, 0.36, 0.65),  # indigo
    (0.71, 0.56, 0.42),  # tawny
    (0.35, 0.55, 0.47),  # jade
)


def _to_int32(x):
    x &= 0xFFFFFFFF
    return x - 0x100000000 if x >= 0x80000000 else x


def realm_hash(realm_id):
    """realmColor's hash, bit for bit: FNV-1a over UTF-16 code units, with the
    multiply done in DOUBLE precision as JavaScript does it (`(h ^ c) *
    16777619` overflows 2^53 and rounds before `>>> 0`), not as a uint32."""
    h = 2166136261
    units = realm_id.encode("utf-16-le")
    for i in range(0, len(units), 2):
        c = units[i] | (units[i + 1] << 8)
        x = _to_int32(_to_int32(h) ^ c)
        h = int(float(x) * 16777619.0) % 0x100000000
    return h


def realm_colour(realm_id):
    return list(REALM_PALETTE[realm_hash(realm_id) % len(REALM_PALETTE)])


# ---- the stones, the washes, the roofs ------------------------------------------
# Albedo-like, tuned under the house grade (ACES, exposure 1.45), on the same
# scale as the settlement kit's WALL_TINTS (game/src/render/settlementKit.ts).
# `wall` tints the walling stone; `dress` the dressed freestone of quoins,
# surrounds, string courses and the gate arch — paler and finer.
STONES = {
    "limestone":     {"wall": (0.80, 0.78, 0.70), "dress": (0.86, 0.84, 0.77)},
    "sandstone":     {"wall": (0.80, 0.68, 0.51), "dress": (0.85, 0.75, 0.58)},
    "granite":       {"wall": (0.60, 0.61, 0.60), "dress": (0.70, 0.70, 0.68)},
    "red_sandstone": {"wall": (0.66, 0.47, 0.40), "dress": (0.75, 0.58, 0.49)},
}
REGION_STONE = {"coast": "limestone", "lowland": "sandstone",
                "upland": "granite", "vale": "red_sandstone"}

# Held under ~0.9: a wash at 0.96 goes flat white under the grade (the kit's
# RENDER note).
LIMEWASH = {"white": (0.88, 0.86, 0.80), "ochre": (0.84, 0.71, 0.50)}

ROOF_TINTS = {
    "slate": (0.34, 0.345, 0.35),
    "tile": (0.60, 0.36, 0.26),
    "lead": (0.50, 0.52, 0.53),
    "shingle": (0.48, 0.40, 0.31),
}
# Slate where the stone splits, clay tile where it is fired; the other a
# minority by hash.
REGION_ROOF = {"coast": "slate", "upland": "slate", "lowland": "tile", "vale": "tile"}

# How much weather each country puts on a wall: rain streaks, rising damp,
# moss on the north faces. 0..1, the shader's strengths.
REGION_WEATHER = {
    "coast":   {"streaks": 0.75, "damp": 0.55, "moss": 0.35},
    "upland":  {"streaks": 0.55, "damp": 0.70, "moss": 0.75},
    "lowland": {"streaks": 0.45, "damp": 0.45, "moss": 0.30},
    "vale":    {"streaks": 0.50, "damp": 0.65, "moss": 0.50},
}
MASONRY_WEATHER = {"ashlar": 0.75, "squared_rubble": 1.0, "rough_rubble": 1.25}

METALS = {"or": (0.86, 0.70, 0.30), "argent": (0.90, 0.89, 0.84)}

RANK_NAMES = {1: "landless", 2: "count", 3: "duke", 4: "king", 5: "emperor"}
_TIER_RANK = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}

# Map pixels (LocationNode x/y; the overworld is 1600 x 900). Forts sit at
# their county's centroid; in the test worlds a sea-bordering county puts its
# fort 7..104 px from the water, and 32 keeps about the nearest third coastal.
COAST_PX = 32.0
UPLAND_ELEV = 0.6          # poi_generator's has-mountain line
UPLAND_ELEV_MOUNTAIN = 0.3  # a county against the mountains, this high
VALE_ELEV = 0.2
LIMEWASH_P = {"coast": 0.2, "lowland": 0.25, "vale": 0.25, "upland": 0.12}
# WINDOW ARCH: the chance a castle's windows are pointed, by rank, then up for
# a rich castle and down for a poor one.
WINDOW_POINTED_P = {1: 0.10, 2: 0.25, 3: 0.50, 4: 0.65, 5: 0.75}
WINDOW_POINTED_RICH = 0.15
WINDOW_POINTED_POOR = -0.10
# TOWER FORM: the share of castles whose round towers are drawn as smooth drums; the rest faceted.
TOWER_SMOOTH_P = 0.7
# GROUP ROUND: the share of round-arched castles whose window groups are arcaded; the rest framed.
GROUP_ARCADE_P = 0.5


def _h(fort_id, salt):
    """A stable 0..1 roll per fort and purpose (never Python's hash())."""
    return (zlib.crc32(f"{fort_id}|style|{salt}".encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _rings(polygon):
    try:
        p = json.loads(polygon) if isinstance(polygon, str) else polygon
    except (TypeError, ValueError):
        return []
    if not p:
        return []
    if isinstance(p[0][0], (int, float)):
        return [p]
    return p


def _dist_to_rings(px, py, rings):
    """Distance from a point to the nearest edge of any ring (map pixels)."""
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - the venv has numpy
        np = None
    if np is not None:
        best = math.inf
        for r in rings:
            a = np.asarray(r, dtype=np.float64)[:, :2]
            if len(a) < 2:
                continue
            b = np.roll(a, -1, axis=0)
            d = b - a
            ll = (d * d).sum(axis=1)
            p = np.array([px, py])
            t = np.clip(((p - a) * d).sum(axis=1) / np.where(ll == 0, 1.0, ll), 0.0, 1.0)
            q = a + d * t[:, None] - p
            best = min(best, float(np.sqrt((q * q).sum(axis=1)).min()))
        return best
    best = math.inf
    for r in rings:
        n = len(r)
        for i in range(n):
            ax, ay = r[i][0], r[i][1]
            bx, by = r[(i + 1) % n][0], r[(i + 1) % n][1]
            dx, dy = bx - ax, by - ay
            ll = dx * dx + dy * dy
            t = 0.0 if ll == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / ll))
            d = math.hypot(px - ax - t * dx, py - ay - t * dy)
            if d < best:
                best = d
    return best


def _parent(conn, child_id, want_type):
    """The container of `want_type` holding `child_id` over CONTAINS, anchored
    on the child's id (the primary-key lookup, never a scan). Several of one
    type (a legacy duplicate) resolve to the lowest id."""
    if not child_id:
        return None
    ids = sorted(pid for pid, ptype in _rows(
        conn,
        "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $id}) RETURN p.id, p.type",
        {"id": child_id},
    ) if ptype == want_type)
    return ids[0] if ids else None


def site_facts(conn, fort_id):
    """What the world knows about where the fort stands and whose it is."""
    facts = {"fort_id": fort_id, "name": "", "kind": None, "county": None, "duchy": None, "kingdom": None,
             "elevation": None, "sea_px": None, "mountain": False, "river": False,
             "border": False}
    row = _rows(conn, "MATCH (f:LocationNode {id: $fid}) RETURN f.name, f.x, f.y, f.elevation, f.blob",
                {"fid": fort_id})
    if not row:
        return facts
    name, fx, fy, fel, fblob = row[0]
    facts["name"] = name or ""
    facts["kind"] = fort_kind(fblob)
    facts["elevation"] = fel
    crow = sorted((cid, cel) for cid, ctype, cel in _rows(
        conn,
        "MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}) RETURN c.id, c.type, c.elevation",
        {"fid": fort_id},
    ) if ctype == "County")
    if not crow:
        return facts
    county, cel = crow[0]
    facts["county"] = county
    if cel is not None:
        facts["elevation"] = cel
    facts["duchy"] = _parent(conn, county, "Duchy")
    facts["kingdom"] = _parent(conn, facts["duchy"], "Kingdom")

    # The county's neighbours (both directions of BORDERS), a sea's outline
    # with it.
    rings, types = [], set()
    for ntype, poly in _rows(
        conn,
        "MATCH (c:LocationNode {id: $cid})-[:BORDERS]-(n:LocationNode) "
        "RETURN DISTINCT n.type, CASE WHEN n.type = 'Sea' THEN n.polygon ELSE NULL END",
        {"cid": county},
    ):
        types.add(ntype)
        if ntype == "Sea" and poly:
            rings.extend(_rings(poly))
    facts["mountain"] = "Mountain" in types
    if rings and fx is not None and fy is not None:
        d = _dist_to_rings(float(fx), float(fy), rings)
        facts["sea_px"] = round(d, 2) if math.isfinite(d) else None
    rv = _rows(conn, "MATCH (c:LocationNode {id: $cid})-[:HAS_RIVER]-(r:LocationNode) RETURN count(r)",
               {"cid": county})
    facts["river"] = bool(rv and rv[0][0])

    # A border keep: a neighbouring county lies in another kingdom. One fixed
    # chain from the anchored county (no variable-length path).
    if facts["kingdom"]:
        kings = {k for (k,) in _rows(
            conn,
            "MATCH (c:LocationNode {id: $cid})-[:BORDERS]-(n:LocationNode)<-[:CONTAINS]-"
            "(d:LocationNode)<-[:CONTAINS]-(k:LocationNode) "
            "WHERE n.type = 'County' AND d.type = 'Duchy' AND k.type = 'Kingdom' "
            "RETURN DISTINCT k.id",
            {"cid": county},
        )}
        facts["border"] = bool(kings - {facts["kingdom"]})
    return facts


def rank_of(conn, fort_id, plan, name, kind=None):
    """(rank 1..5, rich). The plan's tier is the one the massing was built
    for; castle_tier()'s "... Castle" step comes back off as wealth. `kind` is
    the fort's stored kind ('Castle' | 'Keep', a new world's blob.kind), read
    before the name; an old world has none and is told by "... Castle"."""
    tier = None
    if isinstance(plan, dict):
        try:
            tier = int(plan.get("tier"))
        except (TypeError, ValueError):
            tier = None
    if tier is None and conn is not None:
        try:
            from db.castle_tier import castle_tier
            tier = castle_tier(conn, fort_id)
        except Exception:
            tier = None
    rich = (kind == "Castle") if kind in ("Castle", "Keep") else (bool(name) and name.endswith("Castle"))
    tier = 2 if tier is None else tier
    rank = tier - 1 if rich and tier > 1 else tier
    return max(1, min(5, rank)), rich


def region_of(facts):
    el = facts.get("elevation")
    el = 0.3 if el is None else float(el)
    sea = facts.get("sea_px")
    if el > UPLAND_ELEV or (facts.get("mountain") and el > UPLAND_ELEV_MOUNTAIN):
        return "upland"
    if sea is not None and sea < COAST_PX:
        return "coast"
    if facts.get("river") or el < VALE_ELEV:
        return "vale"
    return "lowland"


def _mul(t, k):
    return [round(max(0.0, min(0.95, c * k)), 4) for c in t]


def _lerp_tint(t, plan_tint, k):
    """The plan's 1-of-3 tint, kept only as a shade (k of the way)."""
    try:
        pt = [float(v) for v in plan_tint][:3]
    except (TypeError, ValueError):
        return list(t)
    if len(pt) != 3:
        return list(t)
    return [round(max(0.0, min(0.95, c * (1.0 + (p - 1.0) * k))), 4) for c, p in zip(t, pt)]


def _near(a, b, tol):
    return math.dist(a, b) < tol


# ---- read-only heraldic arms lookup (D3: never mints) -----------------------

def arms_for_title(conn, title_id, *, prefer_holder=True):
    """Read-only ArmsSpec for a title (holder's house arms or title's arms)."""
    if conn is None or not title_id:
        return None
    try:
        from db import heraldry_store as hs
        hrow = _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $tid}) "
                           "WHERE coalesce(c.is_dead, false) = false "
                           "RETURN c.id ORDER BY c.id LIMIT 1", {"tid": title_id})
        ha = (hs.arms_of_characters(conn, [hrow[0][0]]).get(hrow[0][0]) or {}).get("arms") if hrow else None
        ta = hs.title_arms(conn, [title_id]).get(title_id)
        return (ha or ta) if prefer_holder else (ta or ha)
    except Exception as exc:
        print(f"[castle_style] title arms unread for {title_id}: {exc}")
        return None


def _resolve_county_arms(conn, county_id, *, prefer_holder=True, fallback_locs=()):
    """Read-only (ArmsSpec | None, house_name) anchored on `county_id` (and fallbacks)."""
    locs = list(dict.fromkeys(x for x in (county_id, *fallback_locs) if x))
    if conn is None or not locs:
        return None, ""
    try:
        from db import heraldry_store as hs
        loc_idx = {lid: i for i, lid in enumerate(locs)}
        trows = _rows(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                            "WHERE l.id IN $lids "
                            "RETURN t.id, l.id, coalesce(t.tier, '') ORDER BY t.id, l.id", {"lids": locs})
        trows.sort(key=lambda r: (loc_idx.get(r[1], 99), -_TIER_RANK.get(r[2], 0), r[0]))
        tids = list(dict.fromkeys(r[0] for r in trows if r[0]))
        if not tids:
            return None, ""
        holders = {}
        for tid, cid in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                    "WHERE t.id IN $tids AND coalesce(c.is_dead, false) = false "
                                    "RETURN t.id, c.id ORDER BY t.id, c.id", {"tids": tids}):
            holders.setdefault(tid, cid)
        t_arms = hs.title_arms(conn, tids)
        h_arms = hs.arms_of_characters(conn, list(holders.values())) if holders else {}
        for tid in tids:
            got = h_arms.get(holders.get(tid)) or {}
            ha, house, ta = got.get("arms"), str(got.get("house") or ""), t_arms.get(tid)
            spec = (ha or ta) if prefer_holder else (ta or ha)
            if spec:
                return spec, house
    except Exception as exc:
        print(f"[castle_style] county arms unread for {county_id}: {exc}")
    return None, ""


def arms_for_county(conn, county_id, *, prefer_holder=True, fallback_locs=()):
    """Read-only ArmsSpec for a county/realm location (never mints)."""
    return _resolve_county_arms(conn, county_id, prefer_holder=prefer_holder, fallback_locs=fallback_locs)[0]


def fort_arms_info(conn, fort_id, *, facts=None):
    """Read-only (ArmsSpec | None, house_name) for a fort (holder house -> county title)."""
    if conn is None or not fort_id:
        return None, ""
    if facts is None:
        county = _parent(conn, fort_id, "County")
        duchy = _parent(conn, county, "Duchy") if county else None
        kingdom = _parent(conn, duchy, "Kingdom") if duchy else None
    else:
        county, duchy, kingdom = facts.get("county"), facts.get("duchy"), facts.get("kingdom")
    return _resolve_county_arms(conn, county, prefer_holder=True, fallback_locs=(fort_id, duchy, kingdom))


def fort_arms(conn, fort_id, *, facts=None):
    """Read-only ArmsSpec for a fort's banner (holder house -> county/realm title)."""
    return fort_arms_info(conn, fort_id, facts=facts)[0]


def resolve_style(fort_id, facts, rank, rich, plan=None, arms=None):
    """The style from the facts alone — no conn (the probe drives it)."""
    region = region_of(facts)
    stone = REGION_STONE[region]
    poor = (not rich and facts.get("mountain") and facts.get("sea_px") is None
            and not facts.get("river"))
    border = bool(facts.get("border"))

    if rank >= 3:
        masonry, dressing = "ashlar", "full"
    elif rank == 2 and rich:
        masonry, dressing = "squared_rubble", "full"
    elif rank == 2 and not poor and not border:
        masonry, dressing = "squared_rubble", "some"
    else:
        masonry, dressing = "rough_rubble", "little"

    plan_tint = ((plan or {}).get("style") or {}).get("tint") if isinstance(plan, dict) else None
    shade = 0.96 + _h(fort_id, "shade") * 0.08
    wall = STONES[stone]["wall"]
    if masonry == "squared_rubble":
        wall = _mul(wall, 0.95)
    elif masonry == "rough_rubble":
        wall = _mul(wall, 0.9)
    stone_tint = _lerp_tint(_mul(wall, shade), plan_tint, 0.25)
    dressing_tint = _lerp_tint(_mul(STONES[stone]["dress"], shade), plan_tint, 0.2)

    limewash = _h(fort_id, "limewash") < LIMEWASH_P[region]
    wash = None
    if limewash:
        wash = list(LIMEWASH["ochre" if _h(fort_id, "wash") < 0.3 else "white"])

    roof = REGION_ROOF[region]
    if _h(fort_id, "roof") < 0.25:
        roof = "tile" if roof == "slate" else "slate"
    if masonry == "ashlar" and _h(fort_id, "cone") < 0.5:
        cone = "lead"
    elif _h(fort_id, "cone") < 0.3:
        cone = "tile" if roof == "slate" else "slate"
    else:
        cone = roof

    p_pointed = (WINDOW_POINTED_P.get(rank, WINDOW_POINTED_P[2])
                 + (WINDOW_POINTED_RICH if rich else WINDOW_POINTED_POOR if poor else 0.0))
    window_arch = "pointed" if _h(fort_id, "window_arch") < p_pointed else "round"
    tower_form = "smooth" if _h(fort_id, "tower_form") < TOWER_SMOOTH_P else "faceted"
    group_round = "arcade" if _h(fort_id, "group_round") < GROUP_ARCADE_P else "frame"

    wx = REGION_WEATHER[region]
    k = MASONRY_WEATHER[masonry] * (0.85 + _h(fort_id, "weather") * 0.3)
    weathering = {key: round(max(0.0, min(1.0, v * k)), 3) for key, v in wx.items()}

    banner = None
    realm_at_rank = {2: facts.get("county"), 3: facts.get("duchy"),
                     4: facts.get("kingdom"), 5: facts.get("kingdom")}.get(rank)
    realm = realm_at_rank or facts.get("county")
    if realm:
        field = realm_colour(realm)
        liege = facts.get("kingdom")
        charge = realm_colour(liege) if liege and liege != realm else None
        if charge is None or _near(field, charge, 0.25):
            metal = "or" if realm_hash(realm) & 1 else "argent"
            charge = list(METALS[metal])
        banner = {"field": field, "charge": charge, "source": "realm_map_colour",
                  "realm": realm, "liege": facts.get("kingdom")}
        if isinstance(arms, dict) and arms.get("field"):
            banner["arms"] = arms

    return {
        "version": STYLE_VERSION,
        "rank": RANK_NAMES.get(rank, "count"),
        "wealth": "rich" if rich else "poor" if poor else "middling",
        "border": border,
        "region": region,
        "stone": stone,
        "masonry": masonry,
        "dressing": dressing,
        "stone_tint": stone_tint,
        "dressing_tint": dressing_tint,
        "limewash": limewash,
        "limewash_tint": wash,
        "roof": roof,
        "roof_tint": list(ROOF_TINTS[roof]),
        "cone": cone,
        "cone_tint": list(ROOF_TINTS[cone]),
        "weathering": weathering,
        "window_arch": window_arch,
        "tower_form": tower_form,
        "group_round": group_round,
        "banner": banner,
        "site": {"elevation": facts.get("elevation"), "sea_px": facts.get("sea_px"),
                 "mountain": bool(facts.get("mountain")), "river": bool(facts.get("river"))},
    }


def castle_style(conn, fort_id, plan=None):
    """The whole style for one fort (see the module docstring)."""
    facts = site_facts(conn, fort_id)
    rank, rich = rank_of(conn, fort_id, plan, facts.get("name"), facts.get("kind"))
    return resolve_style(fort_id, facts, rank, rich, plan, arms=fort_arms(conn, fort_id, facts=facts))
