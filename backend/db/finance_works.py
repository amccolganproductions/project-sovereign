"""
finance_works.py — Finances II, D1: works, the nodes a lord can invest in.

Doctrine (plans/finances-2-money-means-something.md, D0/D1): a work is a
county project paid as it is built — scarcity v2.4 / F07 made the old two
halves INSTALMENTS: cost // months at the start (months = ceil(weeks / 4.33)),
the same again on each new month the work spans, the remainder on the final
week; a work of under a month is paid in full at the start — that runs in
WEEKS (the x4 pacing rule), may take corvee (the county's
in-kind render is docked in any month the labour was out), and on completion
leaves a durable improvement the monthly render and the military seams read.
One store: everything lives on the county's LocationNode blob under "works"
(no schema, no WORLD_REVISION — works_of() fills defaults on read). The week is
the working beat (week_step: progress, the completion half, the stall clock);
the month settles (month_step: upkeep by the repairs policy, decay, the corvee
dock). Rolls are keyed and sweeps read durable facts only — no positions, no
live opinion.

Not here: the letter lane for the king's licence (state["licence"][county_id]
is only READ), the Economy payload, the wiring into finance_engine's sweeps.
"""
import copy
import datetime
import json
import math
import zlib

from db import econ_catalog as ec
from db import finance_model as fm
from db import purse

# ---------------------------------------------------------------------------
# The catalogue (D1 table)
# ---------------------------------------------------------------------------

MILL_VILLAGE_SHARE = 0.25     # of a village's RENDER_VILLAGE_M, per village
CHARTER_BASE_ADD = 240        # pence a month
MINE_BASE_PER_RICHNESS = 600  # pence a month x the mine's richness (0.1-0.5)

REPAIRS_RATE = {"deferred": 0.0, "customary": 0.0025, "full": 0.005}
DEFERRED_DECAY = 15           # condition lost a month (x4: neglect bites in a quarter)
FULL_MEND = 5                 # condition mended a month under full repairs
EFFECT_INTACT_AT = 40         # below this the effect halves; at 0 it is lost
STALL_LIMIT = 3               # MISSED INSTALMENTS in a row before the work is abandoned (scarcity v2.4: was
                              # failed completion weeks; the unpaid month pauses the work, progress and
                              # delivered materials kept)
WEEKS_PER_MONTH = 4.33        # months of a work = ceil(weeks / this): the instalments' count (scarcity v2.4)
HARBOUR_RETURN_D = 150        # a pence-a-month guess at a new harbour's port dues, for the NPC's payback rank
GRANARY_RETURN_D = {"famine": 400, "dearth": 400, "lean": 150}   # ... a granary's food security, by band
# The share of a new works' output value an NPC ruler guesses comes home as coin, for his payback
# rank only (the output goes to the county store and the Count title earns it when merchants buy
# the surplus; there are no production dues any more - coin-conservation 2026-10-25). No ledger.
RETURN_BAND_OUTPUT_PCT = 0.05
AUTO_RESERVE_MONTHS = 3       # the steward starts nothing that eats this much cover
CORVEE_LARDER_MULT = 0.75     # the in-kind render of a month the labour was out
BARRACKS_LANCE_MEN_ADD = 1    # barracks (K1/R2): extra lance man per knight when intact
BARRACKS_LARDER_SAVE = 4      # barracks (K1/R2): larder person-days saved per lance man a month
MUSTER_YARD_EDGE = 0.25       # levy edge, a town's muster yard (military options)
ARMOURY_EDGE = 0.5            # levy edge, the fort's armoury
ARMOURY_MUSTER_DAYS = -7      # the armoury musters a week faster
STABLES_MARCH_MULT = 1.25     # host march speed with stables
MILITARY_UNREST_WORKS = frozenset({
    "barracks", "walls", "town_walls", "stables", "armoury", "muster_yard",
})
MILITARY_UNREST_STEP = -1     # monthly unrest reduction per intact military/fortification work
MILITARY_UNREST_CAP = -3      # cap on military unrest steadying per county per month

_TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}

_MILL_WORDS = ("watermill", "windmill")
_RIVER_BIOMES = ("Riverbank", "Wetlands")
# Old worlds keep no richness on the mine node; the ore in its name carries
# the same boost poi_generator rolled (the mine_types table).
_ORE_RICHNESS = {"iron": 0.1, "copper": 0.1, "silver": 0.2, "gold": 0.4,
                 "gemstone": 0.5}
_MINE_RICHNESS_FLOOR = 0.1


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _blob_of(raw):
    try:
        b = json.loads(raw) if raw else {}
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


def _pass_memo(fn):
    """P5 perf: a county's STRUCTURE (its mill, river, towns, villages, seat fort, name) does not change
    inside one monthly pass, yet work_sites.resolve asks it once per candidate work. When a pass is open
    (sites.begin_pass, entered and cleared in ruler_ai.month's try/finally) the answer is read once per
    county; outside a pass it is the plain function. Nothing it reads is written by the pass."""
    name = fn.__name__

    def wrapper(conn, county_id):
        p = None
        try:
            from db import sites
            p = sites._pass(conn)
        except Exception:
            p = None
        if p is None:
            return fn(conn, county_id)
        memo = p.setdefault("memo", {})
        k = (name, county_id)
        if k not in memo:
            memo[k] = fn(conn, county_id)
        return memo[k]
    wrapper.__name__ = name
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _pass_dict(conn):
    try:
        from db import sites
        return sites._pass(conn)
    except Exception:
        return None


def _county_blob(conn, county_id):
    p = _pass_dict(conn)
    cb = p.get("county_blobs") if p is not None else None
    if isinstance(cb, dict) and county_id in cb:
        return cb[county_id]
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob",
               {"id": county_id})
    return _blob_of(row[0] if row else None)


@_pass_memo
def _county_name(conn, county_id):
    p = _pass_dict(conn)
    names = p.get("names") if p is not None else None
    if isinstance(names, dict) and county_id in names:
        return names[county_id] or county_id
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
               {"id": county_id})
    return (row[0] if row and row[0] else county_id)


def _structures(conn, county_id):
    """(name, blob) of every Structure one or two CONTAINS hops below the
    county — a biome landmark hangs off its wild node, a village mill off its
    village. Fixed-length hops, never a *0.. path."""
    p = _pass_dict(conn)
    ch = p.get("county_children") if p is not None else None
    sr = p.get("struct_rows") if p is not None else None
    if isinstance(ch, dict) and isinstance(sr, dict) and county_id in ch and county_id in sr:
        out = [(nname or "", _blob_of(raw))
               for _nid, ntype, nname, raw in ch[county_id] if ntype == "Structure"]
        out.extend((sname or "", _blob_of(raw))
                   for _pid, _ptype, _sid, sname, raw in sr[county_id])
        return out
    out = []
    for q in ("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
              "(s:LocationNode {type: 'Structure'}) RETURN s.name, s.blob",
              "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(:LocationNode)"
              "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
              "RETURN s.name, s.blob"):
        for r in _rows(conn, q, {"c": county_id}):
            out.append((r[0] or "", _blob_of(r[1])))
    return out


@_pass_memo
def _has_mill_structure(conn, county_id):
    for name, blob in _structures(conn, county_id):
        if blob.get("estate_of"):
            continue                  # (E7b) an estate's own mill is no county river/mill for town works
        words = " ".join(str(x).lower() for x in
                         (name, blob.get("kind"), blob.get("charter_subcategory")))
        if any(w in words for w in _MILL_WORDS):
            return True
    return False


@_pass_memo
def _has_river(conn, county_id):
    """The county's own flag when it carries one; else a settlement the forge
    flagged on a river, or a riverbank in the county (the forge only rolls
    those biomes in a county with a river)."""
    if _county_blob(conn, county_id).get("has_river"):
        return True
    want_types = ("Settlement", "Village") + _RIVER_BIOMES
    p = _pass_dict(conn)
    ch = p.get("county_children") if p is not None else None
    if isinstance(ch, dict) and county_id in ch:
        r_rows = [(ntype, raw) for _nid, ntype, _nm, raw in ch[county_id] if ntype in want_types]
    else:
        r_rows = _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                             "(s:LocationNode) WHERE s.type IN $types "
                             "RETURN s.type, s.blob",
                       {"c": county_id, "types": list(want_types)})
    for r in r_rows:
        if r[0] in _RIVER_BIOMES and "estate_of" in str(r[1] or ""):
            continue                  # (E7b) an estate mill's Riverbank is no river of the county's
        if r[0] in _RIVER_BIOMES or _blob_of(r[1]).get("has_river"):
            return True
    return False


def _is_town(name, blob, wealth_mult):
    """Town or City — the settlement's own kind first, then its name, then the
    rule finance's _render_month uses (a county of wealth >= 2.0 has a City)."""
    kind = str(blob.get("kind") or "").strip().lower()
    if kind in ("town", "city"):
        return kind == "town"
    n = str(name or "").strip().lower()
    if n.endswith(" town"):
        return True
    if n.endswith(" city"):
        return False
    return wealth_mult < fm.CITY_WEALTH_MULT_MIN


@_pass_memo
def _has_town(conn, county_id):
    try:
        mult = float(_county_blob(conn, county_id).get("wealth_mult") or 1.0)
    except (TypeError, ValueError):
        mult = 1.0
    p = _pass_dict(conn)
    ch = p.get("county_children") if p is not None else None
    if isinstance(ch, dict) and county_id in ch:
        s_rows = [(nname, raw) for _nid, ntype, nname, raw in ch[county_id] if ntype == "Settlement"]
    else:
        s_rows = _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                             "(s:LocationNode {type: 'Settlement'}) RETURN s.name, "
                             "s.blob ORDER BY s.id", {"c": county_id})
    for r in s_rows:
        if _is_town(r[0], _blob_of(r[1]), mult):
            return True
    return False


@_pass_memo
def _has_city(conn, county_id):
    """A City settlement (the muster yard takes a town or a city; _has_town
    answers the Town alone)."""
    try:
        mult = float(_county_blob(conn, county_id).get("wealth_mult") or 1.0)
    except (TypeError, ValueError):
        mult = 1.0
    p = _pass_dict(conn)
    ch = p.get("county_children") if p is not None else None
    if isinstance(ch, dict) and county_id in ch:
        s_rows = [(nname, raw) for _nid, ntype, nname, raw in ch[county_id] if ntype == "Settlement"]
    else:
        s_rows = _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                             "(s:LocationNode {type: 'Settlement'}) RETURN s.name, "
                             "s.blob ORDER BY s.id", {"c": county_id})
    for r in s_rows:
        if not _is_town(r[0], _blob_of(r[1]), mult):
            return True
    return False


@_pass_memo
def _has_village(conn, county_id):
    p = _pass_dict(conn)
    ch = p.get("county_children") if p is not None else None
    if isinstance(ch, dict) and county_id in ch:
        return any(ntype == "Village" for _nid, ntype, _nm, _raw in ch[county_id])
    return bool(_rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                            "(v:LocationNode {type: 'Village'}) RETURN v.id "
                            "ORDER BY v.id", {"c": county_id}))


def _mines(conn, county_id):
    return _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                       "(m:LocationNode {type: 'Mine'}) RETURN m.name, m.blob "
                       "ORDER BY m.id", {"c": county_id})


def mine_richness_of(conn, county_id):
    """The richest mine's richness (0.1-0.5) in the county, 0.0 when it has no
    mine. The orchestrator passes this to render_adders as `mine_richness`
    (the render is pure and holds no connection). A mine node without the
    recorded value reads its ore from its name."""
    best = 0.0
    hid = None
    for mid, name, raw in _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                                      "(m:LocationNode {type: 'Mine'}) RETURN m.id, m.name, m.blob "
                                      "ORDER BY m.id", {"c": county_id}):
        blob = _blob_of(raw)
        if blob.get("hidden_at_forge"):
            # P5 fix H2: a mine still hidden (never found, never opened) adds nothing
            if hid is None:
                from db import sites
                hid = sites.hidden_ids(conn, viewer_cid="")
            if mid in hid:
                continue
        val = blob.get("richness")
        if val is None:
            val = _MINE_RICHNESS_FLOOR
            for ore, rich in _ORE_RICHNESS.items():
                if f" {ore} mine" in f" {str(name or '').lower()}":
                    val = rich
                    break
        best = max(best, float(val))
    return best


@_pass_memo
def _seat_fort_of(conn, county_id):
    p = _pass_dict(conn)
    ch = p.get("county_children") if p is not None else None
    if isinstance(ch, dict) and county_id in ch:
        for nid, ntype, _nm, _raw in ch[county_id]:
            if ntype == "Fortification":
                return nid
        return None
    row = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                     "(f:LocationNode {type: 'Fortification'}) RETURN f.id "
                     "ORDER BY f.id", {"c": county_id})
    return row[0] if row else None


# ---------------------------------------------------------------------------
# needs: (conn, state, county_id) -> None when met, else the reason token
# ---------------------------------------------------------------------------

def _needs_mill(conn, state, county_id):
    if _has_river(conn, county_id) or _has_mill_structure(conn, county_id):
        return None
    return "no_river"


def _needs_charter(conn, state, county_id):
    if not _has_town(conn, county_id):
        return "no_town"
    # The king's licence is a letter the orchestrator wires; until it lands
    # the flag is absent and the book says what is wanted.
    if not (state.get("licence") or {}).get(county_id):
        return "needs_licence"
    return None


def _needs_town(conn, state, county_id):
    """The muster yard: a Town or City settlement in the county (modelled on
    _needs_charter, without the king's licence)."""
    if _has_town(conn, county_id) or _has_city(conn, county_id):
        return None
    return "no_town"


def _needs_fort_or_village(conn, state, county_id):
    if _seat_fort_of(conn, county_id) or _has_village(conn, county_id):
        return None
    return "no_site"


def _has_mine_row(conn, state, county_id):
    """A mine row in the county's econ record (bog iron and hill veins have no Mine POI)."""
    try:
        c = ((_get_econ_for_needs(conn, state) or {}).get("counties") or {}).get(county_id) or {}
    except Exception:
        return False
    return any(i.get("kind") == "mine" for i in (c.get("industries") or []))


def _mine_visible(conn, state, county_id, lord_cid=None):
    """A mine the lord can see (P5 fix H2): a Mine node, or a mine row (bog iron and hill veins have
    no Mine POI), not hidden from him (sites.hidden_ids; `lord_cid` None = the player). A county
    whose only mine is hidden answers as one with no mine."""
    p = _pass_dict(conn)
    pm = p.get("county_mines") if p is not None else None
    if isinstance(pm, dict) and county_id in pm:
        m_ids = [mid for mid, _mn, _mb in pm[county_id]]
    else:
        m_ids = [r[0] for r in _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                                           "(m:LocationNode {type: 'Mine'}) RETURN m.id ORDER BY m.id",
                                     {"c": county_id})]
    try:
        c = ((_get_econ_for_needs(conn, state) or {}).get("counties") or {}).get(county_id) or {}
    except Exception:
        c = {}
    r_sites = [str(i.get("site_id") or "") for i in (c.get("industries") or []) if i.get("kind") == "mine"]
    if not m_ids and not r_sites:
        return False
    from db import sites
    hid = sites.hidden_ids(conn, viewer_cid=lord_cid, state=state if isinstance(state, dict) else None)
    return any(m not in hid for m in m_ids) or any(not s or s not in hid for s in r_sites)


def _needs_mine(conn, state, county_id, lord_cid=None):
    return None if _mine_visible(conn, state, county_id, lord_cid) else "no_mine"


def needs_for(conn, state, county_id, key, lord_cid=None):
    """WORKS[key]["needs"], asked for `lord_cid` where the answer depends on what he can see (a mine)."""
    spec = WORKS[key]
    if key == "mine_works" or str(key).startswith("ind:"):
        return spec["needs"](conn, state, county_id, lord_cid=lord_cid)
    return spec["needs"](conn, state, county_id)


def _county_in(ports, county_id):
    """True when `county_id` has a settlement in a sea_lanes port table ({sid: info}); the key may
    itself be the county id (the older shape)."""
    if county_id in (ports or {}):
        return True
    for p in (ports or {}).values():
        if isinstance(p, dict) and (p.get("county") == county_id or p.get("county_id") == county_id):
            return True
    return False


def _needs_harbour(conn, state, county_id):
    """The harbour work (scarcity v2.4 / F08): a coastal Town or City within port reach
    (sea_lanes.potential_ports) that is not yet an ACTIVE port (a City, or a built harbour). A
    county that is already a port answers already_built."""
    try:
        from db import sea_lanes
        potential = getattr(sea_lanes, "potential_ports", None)
        if potential is None:
            return "no_port"
        pot = potential(conn) or {}
        if not _county_in(pot, county_id):
            return "no_port"
        if _county_in(sea_lanes.ports(conn) or {}, county_id):
            return "already_built"
    except Exception:
        return "no_port"
    return None


def _needs_fort(conn, state, county_id):
    return None if _seat_fort_of(conn, county_id) else "no_fort"


def _needs_toll_house(conn, state, county_id):
    """(PLAN_CT2 X2) A bridge or a ferry the county holds with no toll house yet (crossings.toll_sites): never a
    site minted for the work. A county with none at all has no_crossing (the land's refusal: left out of the
    view, as a mill without a river); one whose every crossing is tolled already has all_tolled (shown, greyed)."""
    from db import crossings
    found, had = crossings.toll_sites(conn, county_id)
    return None if found else ("all_tolled" if had else "no_crossing")


def _needs_granary(conn, state, county_id):
    econ_st = _get_econ_for_needs(conn, state)
    if isinstance(econ_st, dict):
        c = (econ_st.get("counties") or {}).get(county_id)
        if isinstance(c, dict) and int(c.get("granary") or 0) > 0:
            return "already_built"
    return None


def _needs_port(conn, state, county_id):
    """The cog: an ACTIVE port (sea_lanes.ports - a City or a built harbour)."""
    try:
        from db import sea_lanes
        ports = sea_lanes.ports(conn) or {}
    except ImportError:
        return "no_port"
    except Exception:
        return "no_port"
    return None if _county_in(ports, county_id) else "no_port"


# (cost_d, weeks, corvee). Scarcity v2.4 / F07: fixed costs scaled to a typical county's ~650d a
# month of render - camps 2-3 months of it and 4-6 weeks, workshops 4-6 months and 6-8 weeks, the
# great works 8-12 months and 8-16 weeks. Not per county: a rich county pays the same camp.
_IND_SPECS = {
    # camps: 1,300-1,950d, 4-6 weeks
    "woodcutter": (1300, 4, False),
    "shepherds": (1500, 5, False),
    "fishery": (1500, 5, False),
    "kiln": (1700, 5, False),
    "salter": (1700, 5, False),
    "quarry": (1950, 6, True),
    "hunting_lodge": (1500, 5, False),    # the domestic luxuries (scarcity v2.5): furs from the forest
    # workshops: 2,600-3,900d, 6-8 weeks
    "bakery": (2600, 6, False),
    "mill": (2800, 6, True),
    "brewery": (3000, 7, False),
    "saltern": (3000, 7, False),
    "weaver": (3200, 7, False),
    "smith": (3900, 8, False),
    "vineyard": (3000, 8, False),         # wine from warm southern land (scarcity v2.5)
    # the great works: 5,200-7,800d, 8-16 weeks
    "mine": (6500, 12, True),
}

# The first-tier extraction works carry no iron (scarcity v2.2d, F02): timber, stone, charcoal,
# ore and iron could otherwise never be built first - a four-way bootstrap deadlock.
WORK_MATERIALS = {
    "mill": {"stone_load": 20, "timber_load": 30},
    "ind:mill": {"stone_load": 20, "timber_load": 30},
    "ind:bakery": {"stone_load": 15, "timber_load": 10},
    "ind:brewery": {"timber_load": 20},
    "ind:smith": {"stone_load": 15, "timber_load": 15},
    "ind:kiln": {"timber_load": 10, "stone_load": 10},
    "mine_works": {"timber_load": 40, "stone_load": 20},
    "ind:mine": {"timber_load": 40, "stone_load": 20},
    "ind:quarry": {"timber_load": 15},
    "ind:weaver": {"timber_load": 15},
    "ind:fishery": {"timber_load": 25},
    "ind:saltern": {"stone_load": 10, "timber_load": 10},
    "ind:salter": {"timber_load": 15},
    "ind:woodcutter": {},
    "ind:shepherds": {"timber_load": 10},
    "granary": {"stone_load": 40, "timber_load": 30},
    "town_walls": {"stone_load": 40, "timber_load": 30},   # P10
    "harbour": {"timber_load": 60, "stone_load": 40},     # scarcity v2.4 / F08
    "cog": {"timber_load": 120, "iron_bar": 15, "cloth_bolt": 20},
    "toll_house": {"stone_load": 15, "timber_load": 10},  # PLAN_CT2 X2
    "walls": {"stone_load": 50, "timber_load": 25},
    "barracks": {"stone_load": 20, "timber_load": 30},
    "armoury": {"stone_load": 15, "timber_load": 15},
    "stables": {"timber_load": 25},
    "muster_yard": {"timber_load": 20},
}

_STONE_WORK_KEYS = frozenset({
    "walls", "town_walls", "barracks", "armoury", "granary", "toll_house", "mill",
    "ind:mill", "ind:bakery", "ind:smith", "ind:kiln", "mine_works", "ind:mine", "ind:saltern", "harbour",
})

def build_stage_of(act) -> int:
    """0..3 construction stage from weeks_done / max(1, weeks)."""
    if not isinstance(act, dict):
        return 0
    total = max(1, int(act.get("weeks") or (WORKS.get(act.get("key") or "") or {}).get("weeks") or 1))
    return max(0, min(3, (4 * max(0, int(act.get("weeks_done") or 0))) // total))

def is_stone_work(key, act=None) -> bool:
    """True for masonry/stone works slowed by frost; False for wooden L0->L1 palisades & pure-timber works."""
    k = str(key or "")
    if k == "town_walls" and isinstance(act, dict) and not act.get("deepen"):
        return False
    return ("stone_load" in (WORK_MATERIALS.get(k) or {})) or (k in _STONE_WORK_KEYS)

def _is_frost_at(conn, county_id, day_ord=None) -> bool:
    if conn is None or not county_id:
        return False
    try:
        from db import weather as _weather
        if not _weather.has_state(conn):
            return False
        if day_ord is not None:
            cur = int((_weather._load_state(conn) or {}).get("cursor") or 0)
            if cur > 0 and abs(int(day_ord) - cur) > 6:
                return False
        w = _weather.weather_at(conn, county_id=county_id)
        if not isinstance(w, dict):
            return False
        t_val = w.get("temp")
        return (10.0 if t_val is None else float(t_val)) <= 0.0 or float(w.get("lying") or 0.0) >= 0.4
    except Exception:
        return False

_GOOD_ALIASES = {
    "stone_load": "stone",
    "timber_load": "timber",
    "iron_bar": "iron",
    "cloth_bolt": "cloth",
}


def _set_work_extra_want(econ_st, cid, key, wants):
    if not isinstance(econ_st, dict) or not cid:
        return
    from db import econ
    wkey = f"work:{key}"
    if hasattr(econ, "set_extra_want"):
        econ.set_extra_want(econ_st, cid, wkey, dict(wants))
    else:
        c = econ.county(econ_st, cid)
        ew = c.setdefault("extra_want", {})
        if wants:
            ew[wkey] = {g: round(float(u), 2) for g, u in wants.items() if float(u) > 0}
        else:
            ew.pop(wkey, None)


def _clear_work_extra_want(econ_st, cid, key):
    if not isinstance(econ_st, dict) or not cid:
        return
    from db import econ
    wkey = f"work:{key}"
    if hasattr(econ, "clear_extra_want"):
        econ.clear_extra_want(econ_st, cid, wkey)
    else:
        c = econ.county(econ_st, cid)
        (c.get("extra_want") or {}).pop(wkey, None)


def _h01(key):
    return (zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0


def _folk_ep(conn, county_id):
    """Where a work's coin goes (scarcity v2.15 B): the county's common folk - the masons,
    carpenters, carters and quarrymen who do the work and sell the stone and timber - as a
    purse.FOLK endpoint, when the econ state keeps the county. None (the coin leaves, as it
    always did) for a world with no such county."""
    if not county_id or conn is None:
        return None
    st = _get_econ_for_needs(conn)
    if isinstance(st, dict) and county_id in (st.get("counties") or {}):
        return (purse.FOLK, county_id)
    return None


def _get_econ_for_needs(conn, state=None):
    """Return the active in-memory econ state if stashed by a sweep/caller,
    else load once from conn."""
    if isinstance(state, dict) and isinstance(state.get("_econ"), dict):
        return state["_econ"]
    d = getattr(conn, "__dict__", None)
    if isinstance(d, dict):
        if isinstance(d.get("_sov_econ_live"), dict):
            return d["_sov_econ_live"]
        if isinstance(d.get("_sov_last_ctx_econ"), dict):
            return d["_sov_last_ctx_econ"]
    if conn is not None:
        try:
            from db import econ
            return econ.load(conn)
        except Exception:
            return None
    return None


# Raw and first-stage producers: they may be upgraded while they have not yet filled their
# production ceiling, wanted or not (scarcity v2.2c, F04) - a quarry whose stone nobody
# asks for yet is still the only way to get any.
_RAW_PRODUCER_KINDS = ("woodcutter", "quarry", "mine", "shepherds", "kiln", "fishery", "saltern")


def _ind_saturated(econ_st, county_id, kind):
    """True when the county either lacks `kind` (total level == 0) or has demand that the
    existing capacity does not meet (input stock / wanted outputs saturate existing
    capacity). One track per kind, levels 1-3: a kind whose levels already sum to 3 is
    never saturated, so no work can start and no duplicate row is made (F04)."""
    from db import econ
    c = (econ_st.get("counties") or {}).get(county_id)
    if not isinstance(c, dict):
        return False
    inds = [i for i in (c.get("industries") or []) if i.get("kind") == kind]
    total_lvl = sum(int(i.get("level") or 0) for i in inds)
    if total_lvl <= 0:
        return True
    if total_lvl >= _track_cap(kind, inds):
        return False
    spec = ec.INDUSTRIES.get(kind) or {}
    cap = float(spec.get("cap") or 1)
    stock = c.get("stock") or {}
    if kind in _RAW_PRODUCER_KINDS:
        for _inputs, outputs in (spec.get("recipes") or ()):
            if any(float(stock.get(og, 0.0) or 0.0) < econ.prod_ceiling(econ_st, county_id, og)
                   for og in outputs):
                return True
    wanted = set(econ.wanted_goods(econ_st, county_id))
    for inputs, outputs in (spec.get("recipes") or ()):
        if inputs:
            if all(float(stock.get(g, 0.0) or 0.0) >= max(float(amt), total_lvl * cap * float(amt))
                   for g, amt in inputs.items()):
                return True
            if (any(og in wanted for og in outputs)
                    and all(float(stock.get(g, 0.0) or 0.0) >= float(amt)
                            for g, amt in inputs.items())):
                return True
        else:
            if any(og in wanted for og in outputs):
                return True
    return False


def _is_seeded_county(econ_st, county_id):
    if not isinstance(econ_st, dict):
        return False
    c = (econ_st.get("counties") or {}).get(county_id)
    if not isinstance(c, dict):
        return False
    return int(c.get("harvest_year") or 0) > 0 or bool(c.get("stock"))


def _kind_maxed(econ_st, county_id, kind):
    """True when the county's levels of industry `kind` already sum to 3 (one track, F04)."""
    c = (econ_st.get("counties") or {}).get(county_id) if isinstance(econ_st, dict) else None
    if not isinstance(c, dict):
        return False
    rows = [i for i in (c.get("industries") or []) if i.get("kind") == kind]
    return sum(int(i.get("level") or 0) for i in rows) >= _track_cap(kind, rows)


def _track_cap(kind, rows):
    """Levels a county's `kind` can reach: 3 per site (one track of 3 by default, F04) - and for
    mines, each ore deposit row is its own track of 3."""
    if kind == "mine":
        return 3 * max(1, len(rows))
    site_rows = sum(1 for r in (rows or ()) if isinstance(r, dict) and r.get("site_id"))
    return 3 * max(1, site_rows)


def _make_ind_needs(kind):
    def _needs(conn, state, county_id, lord_cid=None):
        if kind == "mine" and not _mine_visible(conn, state, county_id, lord_cid):
            return "no_mine"
        econ_st = _get_econ_for_needs(conn, state)
        if not _is_seeded_county(econ_st, county_id):
            return "not_seeded"
        if kind in ec.SITE_BOUND_KINDS and not any(
                i.get("kind") == kind for i in
                (((econ_st.get("counties") or {}).get(county_id) or {}).get("industries") or ())):
            return "no_site"      # furs need a forest and wine a sunny slope: the land seeds the site (scarcity v2.5)
        if _kind_maxed(econ_st, county_id, kind):
            return "already_built"
        if not _ind_saturated(econ_st, county_id, kind):
            return "not_saturated"
        return None
    return _needs


WORKS = {
    "mill": {"name": "mill", "cost_d": 2800, "weeks": 6, "corvee": True,
             "needs": _needs_mill,
             "effect": {"base_per_village": MILL_VILLAGE_SHARE * fm.RENDER_VILLAGE_M}},
    "market_charter": {"name": "market charter", "cost_d": 5200, "weeks": 8,
                       "corvee": False, "needs": _needs_charter,
                       "effect": {"base_add": CHARTER_BASE_ADD,
                                  "flags": ("wanting_market",)}},
    # ONE work with ind:mine (scarcity v2.4 / F06): either key raises the county's mine row and
    # records `mine_works` built - the key render_adders reads (mark_built folds ind:mine into it).
    "mine_works": {"name": "mine works", "cost_d": 6500, "weeks": 12,
                   "corvee": True, "needs": _needs_mine,
                   "effect": {"base_per_richness": MINE_BASE_PER_RICHNESS,
                              "flags": ("produces_ore",)}},
    "walls": {"name": "walls", "cost_d": 7800, "weeks": 16, "corvee": True,
              "needs": _needs_fort, "effect": {"walls": 1}},
    "barracks": {"name": "barracks", "cost_d": 5200, "weeks": 8,
                 "corvee": False, "needs": _needs_fort,
                 "effect": {"lance_men_add": BARRACKS_LANCE_MEN_ADD,
                            "lance_larder_save": BARRACKS_LARDER_SAVE,
                            "company_slots": 1}},
    # The war works (military options, plans/military-options.md section 4).
    "muster_yard": {"name": "muster yard", "cost_d": 3200, "weeks": 7,
                    "corvee": False, "needs": _needs_town,
                    "effect": {"company_slots": 1,
                               "levy_edge": MUSTER_YARD_EDGE}},
    # P10: a Town's own wall (two levels on its Settlement blob: ditch and palisade, then stone and
    # gates). Each Town keeps its own level, so it never reads the county-wide works["built"] key.
    "town_walls": {"name": "town walls", "cost_d": 6500, "weeks": 14,
                   "corvee": True, "needs": _needs_town,
                   "effect": {"town_walls": 1}},
    "armoury": {"name": "armoury", "cost_d": 5800, "weeks": 10,
                "corvee": True, "needs": _needs_fort,
                "effect": {"levy_edge": ARMOURY_EDGE,
                           "muster_days": ARMOURY_MUSTER_DAYS}},
    "stables": {"name": "stables", "cost_d": 3000, "weeks": 6,
                "corvee": False, "needs": _needs_fort_or_village,
                "effect": {"march_mult": STABLES_MARCH_MULT,
                           "horse": True}},
    "granary": {"name": "granary", "cost_d": 3000, "weeks": 6,
                "corvee": False, "needs": _needs_granary,
                "effect": {"granary": 1}},
    # The harbour (scarcity v2.4 / F08): a coastal town becomes an ACTIVE port - cogs call, the
    # wine and the furs land. Finishing it drops sea_lanes' cached port table (invalidate).
    "harbour": {"name": "harbour", "cost_d": 7000, "weeks": 14,
                "corvee": True, "needs": _needs_harbour,
                "effect": {"harbour": 1}},
    "cog": {"name": "cog", "cost_d": 6500, "weeks": 12,
            "corvee": False, "needs": _needs_port,
            "effect": {"cog": 1}},
    # (PLAN_CT2 X2) a toll house at one of the county's untolled bridges or ferries: a modest stone house (a
    # workshop's price). Finishing it mints the house as the forge does (tolls.raise_toll_house, in after_built);
    # each crossing takes one, so the county-wide built key never refuses another (work_sites.PER_PLACE_KEYS).
    "toll_house": {"name": "toll house", "cost_d": 2600, "weeks": 6,
                   "corvee": False, "needs": _needs_toll_house,
                   "effect": {"toll_house": 1}},
}

for _kind in sorted(ec.INDUSTRIES):
    _cost, _wks, _corv = _IND_SPECS.get(_kind, (1200, 3, False))
    WORKS[f"ind:{_kind}"] = {
        "name": f"{ec.INDUSTRIES[_kind]['name']} works",
        "cost_d": int(_cost),
        "weeks": int(_wks),
        "corvee": bool(_corv),
        "needs": _make_ind_needs(_kind),
        "effect": {"industry": _kind},
    }


def months_of(weeks):
    """The months a work spans, for its instalments: ceil(weeks / 4.33), at least one."""
    return max(1, int(math.ceil(float(weeks) / WEEKS_PER_MONTH - 1e-9)))


# Every work carries its instalment plan: `months` and `inst_d` = cost // months, the sum due at
# the start (a work of under a month is paid in full then) and again on each new month spanned,
# the remainder on the final week (scarcity v2.4 / F07).
for _spec in WORKS.values():
    _spec["months"] = months_of(_spec["weeks"])
    _spec["inst_d"] = int(_spec["cost_d"]) // _spec["months"]


# ---------------------------------------------------------------------------
# State on the county blob
# ---------------------------------------------------------------------------

def works_of(blob):
    """The county's works record with defaults filled, as a COPY — reading
    never writes. {"active": dict|None, "built": {key: {...}}, "corvee_month":
    "YYYY-MM"|None}."""
    raw = (blob or {}).get("works") if isinstance(blob, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    active = raw.get("active")
    out = {
        "active": copy.deepcopy(active) if isinstance(active, dict) and active else None,
        "built": copy.deepcopy(raw["built"]) if isinstance(raw.get("built"), dict) else {},
        "corvee_month": raw.get("corvee_month"),
        # Every month the labour was out and not yet docked — a work that
        # spans two months docks both (the single stamp above is the latest).
        "corvee_months": list(raw.get("corvee_months") or []),
    }
    if isinstance(raw.get("built_sites"), (list, tuple, set, frozenset)):
        out["built_sites"] = [str(x) for x in raw["built_sites"] if x]
    if isinstance(raw.get("abandoned"), list) and raw["abandoned"]:
        out["abandoned"] = copy.deepcopy(raw["abandoned"])
    return out


def _save_works(conn, county_id, works, ctx_blob=None):
    """Write the county's works record: re-read the blob fresh so no other
    key is clobbered, and mirror the record into the sweep's shared blob."""
    blob = _county_blob(conn, county_id)
    blob["works"] = works
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                 {"id": county_id, "b": json.dumps(blob)})
    if isinstance(ctx_blob, dict):
        ctx_blob["works"] = works


def _load_state(conn):
    from db import finance_engine as fe     # lazy: the engine imports this module
    return fe._load_state(conn)


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(d, "date"):
        d = d.date()
    return d.toordinal()


def _month_key(ctx):
    return f"{int(ctx['year']):04d}-{int(ctx['month']):02d}"


def _ctx_blob(conn, ctx, county_id):
    blobs = ctx.setdefault("county_blobs", {})
    if not isinstance(blobs.get(county_id), dict):
        blobs[county_id] = _county_blob(conn, county_id)
    return blobs[county_id]


def _result():
    return {"lines": [], "gold_delta": 0, "stmts": [], "flags": {}, "tidings": []}


# ---------------------------------------------------------------------------
# Who pays
# ---------------------------------------------------------------------------

def _holder_of(conn, title_id):
    row = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                     "RETURN h.id ORDER BY h.id", {"t": title_id})
    return row[0] if row else None


def _payers(conn, holder_cid, title_id, county_id):
    """(county_title, top_title) ids: under Unified Realm Treasury the ruler's single
    top-ranked title pays first (consistent with finance_engine.top_title_id), with the
    county title kept as fallback when a fixture explicitly funds it."""
    held = _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                       "(t:TitleNode) RETURN t.id, t.tier ORDER BY t.id",
                 {"c": holder_cid}) if holder_cid else []
    if not held:
        return None, None
    ids = [r[0] for r in held]
    try:
        from db import finance_engine as _fe_p
        top = _fe_p.top_title_id(conn, holder_cid) or max(held, key=lambda r: _TIER_ORDER.get(r[1], 0))[0]
    except Exception:
        top = max(held, key=lambda r: _TIER_ORDER.get(r[1], 0))[0]
    row = _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                     "(t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode "
                     "{id: $l}) RETURN t.id ORDER BY t.id",
               {"c": holder_cid, "l": county_id})
    county_title = row[0] if row else (title_id if title_id in ids else None)
    return county_title, top


def _gold_of(conn, title_id):
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
               {"t": title_id})
    return int(row[0]) if row else 0


# The refusals the LAND gives (R3, P5 fix H2): view() leaves every such row out, evenly, so a county
# whose only site is hidden reads exactly as one that has none. can_start still answers them all (D5).
LAND_REASONS = frozenset(("no_river", "no_town", "no_mine", "no_fort", "no_port", "no_site", "not_seeded",
                          "no_crossing"))


# P10 (D13): who pays a work. Only the town walls may be paid by the town: "shared" = the lord half
# (rounded down), the town the rest; "burgesses" = the town all. Every other work is the lord's.
PAYERS = ("lord", "shared", "burgesses")


def cost_split(key, paid_by="lord"):
    """(lord_cost_d, burgess_cost_d) of `key` paid `paid_by`, or None when that payer cannot pay it."""
    spec, pb = WORKS.get(key), paid_by or "lord"
    if not spec or pb not in PAYERS or (pb != "lord" and key != "town_walls"):
        return None
    cost = int(spec["cost_d"])
    lord = cost if pb == "lord" else (cost // 2 if pb == "shared" else 0)
    return lord, cost - lord


def _lord_terms(act, spec):
    """(cost, instalment) the LORD pays on an active work: the whole work's unless it was ordered
    shared or burgess-paid (P10), when the record carries his own part."""
    if act.get("lord_cost_d") is not None:
        return int(act["lord_cost_d"]), int(act.get("lord_inst_d") or 0)
    return int(spec["cost_d"]), int(act.get("inst_d") or spec["inst_d"])


def _have_gold(conn, holder, title, county_id, payers=None):
    if conn is None:
        return int((title or {}).get("gold") or 0)
    county_title, top = _payers(conn, holder, title["id"], county_id) if payers is None else payers
    pool = {t for t in (county_title, top) if t} or {title["id"]}
    return sum(_gold_of(conn, t) for t in pool)


def _eval_start(conn, state, title, county_id, key, works, place_id=None, lord_cid=None,
                paid_by="lord", have_fn=None, slot=True):
    from db import work_sites
    spec = WORKS.get(key)
    if not spec:
        return False, "unknown_work", None
    split = cost_split(key, paid_by)
    if split is None:
        return False, "bad_payer", None
    if works["active"]:
        return False, "already_active", None
    is_ext = key in work_sites.EXTRACTIVE_KEYS
    if key in works["built"] and not key.startswith("ind:") and not is_ext and not work_sites.per_place(key):
        return False, "already_built", None
    holder = (lord_cid or (title or {}).get("holder_cid") or (title or {}).get("holder")
              or (_holder_of(conn, title["id"]) if conn is not None and title and title.get("id") else None))
    why = needs_for(conn, state, county_id, key, holder)
    if why:
        return False, why, None
    where = work_sites.resolve(conn, state, county_id, key, lord_cid=holder, place_id=place_id, slot=slot)
    if key in works["built"] and not key.startswith("ind:") and not work_sites.per_place(key):
        if not (where["ok"] and not where["deepen"]):
            return False, "already_built", where
    if not where["ok"]:
        return False, where["reason"] or "no_site", where
    have = have_fn() if have_fn is not None else _have_gold(conn, holder, title, county_id)
    if have < split[0] // spec["months"]:    # his first instalment (the whole of his part under a month)
        return False, "short_coin", where
    return True, None, where


def can_start(conn, state, title, county_id, key, place_id=None, lord_cid=None, paid_by="lord"):
    """(ok, reason). Reasons are short lowercase tokens the UI maps:
    unknown_work, already_active, already_built, no_river, no_town,
    needs_licence, no_mine, no_fort, no_site, short_coin, bad_payer.
    `paid_by` (PAYERS; the town walls only): the coin check is on the lord's own first instalment."""
    works = works_of(_county_blob(conn, county_id)) if conn is not None else works_of(None)
    ok, reason, _where = _eval_start(conn, state, title, county_id, key, works,
                                     place_id=place_id, lord_cid=lord_cid, paid_by=paid_by)
    return ok, reason


# ---------------------------------------------------------------------------
# Actions (player-facing; they MAY use purse, so never inside a batch)
# ---------------------------------------------------------------------------

def _title_row(conn, title_id):
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.id, t.tier, "
                     "coalesce(t.gold, 0)", {"t": title_id})
    return ({"id": row[0], "tier": row[1], "gold": int(row[2])}
            if row else {"id": title_id, "tier": "Count", "gold": 0})


def _held(conn, pid, title_id):
    return bool(_one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                           "(t:TitleNode {id: $t}) RETURN t.id",
                     {"c": pid, "t": title_id}))


def _month_key_of_ord(day_ord):
    d = datetime.date.fromordinal(int(day_ord))
    return f"{d.year:04d}-{d.month:02d}"


# Economy round 2 (S3/S5, R1/R4): the steward's skill (effective: focus_steward_stat over the monthly
# snapshot of the lord's TOP title; none = 0 = no bonus) shortens a work and saves its materials,
# ONCE, when the work is recorded: a later appointment never changes a work already begun.
WORKS_SOONER = 0.25      # a master steward (20) builds in three quarters of the weeks
WASTE_CUT = 0.20         # ...and wastes a fifth fewer materials


_UNSET = object()


def _eff_skill(conn, state, holder_cid, title_id, county_id, top=_UNSET):
    snap_map = (state or {}).get("steward") or {}
    alias = (state or {}).get("steward_top") or {}     # E1: a duke/king's top title has no snapshot of its own
    if not snap_map and not alias:
        return 0
    if top is _UNSET:
        top = None
        if holder_cid:
            try:
                top = _payers(conn, holder_cid, title_id, county_id)[1]
            except Exception:
                top = None
    snap = snap_map.get(top) or alias.get(top) or snap_map.get(title_id) or alias.get(title_id) or {}
    if not snap.get("cid"):
        return 0
    from db import finance_policy as fpol
    stw = fpol.focus_steward_stat(state, top or title_id, snap.get("stw", 0) or 0)
    # P6-3: for the PLAYER only (D12: NPC lords stay on their steward alone) the works' skill is the
    # steward's and his Master of Works' averaged, equal weights, rounded half up; a vacant post
    # counts 0 for his half. The early return above stays: probes clear the steward to get 0.
    try:
        from db import foreman, knights
        pid = knights.player_id(conn)
        if pid and holder_cid == pid:
            return int((int(stw) + int(foreman.skill_of(conn, holder_cid)) + 1) // 2)
    except Exception:
        pass
    return stw


def work_weeks_for(spec, eff):
    """A work's weeks for a steward of effective skill `eff` (never below one)."""
    return max(1, int(round(int(spec["weeks"]) * (1.0 - WORKS_SOONER * float(eff or 0) / 20.0))))


def work_materials_for(key, eff):
    """The units of each material the work takes for a steward of effective skill `eff`, rounded
    once (a good that is needed stays at least 1)."""
    return {g: max(1, int(round(int(u) * (1.0 - WASTE_CUT * float(eff or 0) / 20.0))))
            for g, u in sorted((WORK_MATERIALS.get(key) or {}).items()) if int(u) > 0}


def _set_work_plot(conn, act, state, *, build_stage=None):
    slot_i, pid = (act.get("slot_index"), act.get("place_id")) if isinstance(act, dict) else (None, None)
    if conn is None or slot_i is None or not pid:
        return
    try:
        from db import town_plots
        kw = ({"work_key": act.get("key"), "build_stage": int(build_stage if build_stage is not None else build_stage_of(act))}
              if state in ("building", "abandoned") else {})
        town_plots.set_plot_state(conn, str(pid), int(slot_i), state, **kw)
    except Exception as exc:
        print(f"[works] plot {pid}#{slot_i} -> {state} skipped: {exc}")

def _release_crew(conn, county_id, act, reason="done"):
    if conn is None:
        return
    try:
        from db import construction_jobs
        construction_jobs.release_site(conn, str(county_id or ""), act, reason=reason)
    except ImportError:
        pass
    except Exception as exc:
        print(f"[works] construction_jobs.release_site skipped ({county_id}): {exc}")

def _record_abandoned(works, act, day_ord):
    wd = int(act.get("weeks_done") or 0) if isinstance(act, dict) else 0
    if wd <= 0:
        return None
    stage = max(1, build_stage_of(act))
    spec = WORKS.get(act.get("key") or "") or {}
    works.setdefault("abandoned", []).append({
        "key": act.get("key"), "place_id": act.get("place_id"), "site_id": act.get("site_id"),
        "slot_index": act.get("slot_index"), "stage": stage, "weeks_done": wd,
        "weeks": int(act.get("weeks") or spec.get("weeks") or 1),
        "got": copy.deepcopy(act.get("got") or {}), "abandoned_day": int(day_ord),
    })
    return stage

def _finish_abandon_side_effects(conn, county_id, act, stage):
    _set_work_plot(conn, act, "abandoned" if stage is not None else "spare", build_stage=stage)
    _release_crew(conn, county_id, act, reason="abandoned")

def release_orphaned_work(conn, county_id, ctx_blob=None, econ_st=None, day_ord=None):
    """Release a player-started active work left on an NPC county (closes OPEN_ITEMS.md:329)."""
    works = works_of(_county_blob(conn, county_id))
    act = works.get("active")
    if not act:
        return False
    works["active"] = None
    stage = _record_abandoned(works, act, int(day_ord) if day_ord is not None else _today_ord(conn))
    _save_works(conn, county_id, works, ctx_blob)
    if act.get("key"):
        try:
            from db import econ as _econ_mod
            target = econ_st if isinstance(econ_st, dict) else _econ_mod.load(conn)
            _clear_work_extra_want(target, county_id, act["key"])
            if not isinstance(econ_st, dict):
                _econ_mod.save(conn, target)
        except Exception as exc:
            print(f"[works] orphan extra_want clear skipped ({county_id}, {act.get('key')}): {exc}")
    _finish_abandon_side_effects(conn, county_id, act, stage)
    return True

def _pop_resumed(works, key, where, resume_index):
    ab_list, idx = list(works.get("abandoned") or []), None
    if resume_index is not None:
        try:
            ri = int(resume_index)
            if 0 <= ri < len(ab_list) and isinstance(ab_list[ri], dict) and ab_list[ri].get("key") == key:
                idx = ri
        except (TypeError, ValueError):
            pass
    else:
        for ri, ab in enumerate(ab_list):
            if (isinstance(ab, dict) and ab.get("key") == key
                    and not (where["place_id"] and ab.get("place_id") and str(ab["place_id"]) != str(where["place_id"]))
                    and not (where["site_id"] and ab.get("site_id") and str(ab["site_id"]) != str(where["site_id"]))):
                idx = ri; break
    if idx is None:
        return None
    resumed = ab_list.pop(idx)
    if ab_list:
        works["abandoned"] = ab_list
    else:
        works.pop("abandoned", None)
    return resumed


def start_work(conn, pid, title_id, county_id, key, econ_st=None, econ=None, place_id=None,
               paid_by="lord", resume_index=None):
    """Pay the first instalment (cost // months; the whole cost for a work of under a month) and
    open the work. The county's title pays; the ruler's highest title tops it up when short (purse
    writes the ledger line on each). Returns {ok, reason?, works}.
    `paid_by` (P10, the town walls only; cost_split): "shared" or "burgesses" - the lord's
    instalments run on his own part (lord_cost_d), and the town's part is gathered ONCE here
    (town_liberties.gather_for_wall: a shortfall is the town's debt to a named lender, "no_lender"
    refuses the order with no coin moved)."""
    from db import work_sites
    if econ_st is None and isinstance(econ, dict):
        econ_st = econ
    state = _load_state(conn)
    title = _title_row(conn, title_id)
    title["holder_cid"] = pid
    title["county_ids"] = [county_id]
    if not _held(conn, pid, title_id):
        return {"ok": False, "reason": "not_yours"}
    cdict = getattr(conn, "__dict__", None)
    had_live = isinstance(cdict, dict) and "_sov_econ_live" in cdict
    prev_live = cdict.get("_sov_econ_live") if had_live else None
    if isinstance(cdict, dict) and isinstance(econ_st, dict):
        cdict["_sov_econ_live"] = econ_st
    try:
        v_ctx = {"econ": econ_st} if isinstance(econ_st, dict) else None
        ok, reason = can_start(conn, state, title, county_id, key, place_id=place_id, lord_cid=pid,
                               paid_by=paid_by)
        if not ok:
            return {"ok": False, "reason": reason, "works": view(conn, state, title, v_ctx)}
        where = work_sites.resolve(conn, state, county_id, key, lord_cid=pid, place_id=place_id)
        if not where["ok"]:
            return {"ok": False, "reason": where["reason"] or "no_site",
                    "works": view(conn, state, title, v_ctx)}
        spec = WORKS[key]
        pb = paid_by or "lord"
        lord_cost, town_cost = cost_split(key, pb)
        half = lord_cost // spec["months"]       # == spec["inst_d"] for the lord's own work
        county_title, top = _payers(conn, pid, title_id, county_id)
        why = f"The {spec['name']}: the first instalment"      # the ledger line the lord reads
        # The instalment is the county's labour: masons, carpenters, carters (was: burned).
        folk = _folk_ep(conn, county_id)
        if town_cost > 0 and folk is None:      # the town's coin would land nowhere: refuse, nothing moved
            return {"ok": False, "reason": "no_site", "works": view(conn, state, title, v_ctx)}
        # Unified Realm Treasury: debit the ruler's top title first, falling back to county_title if short.
        first_tid = top or county_title
        second_tid = county_title if (county_title and county_title != first_tid) else None
        first_take = min(half, _gold_of(conn, first_tid)) if first_tid else 0
        paid = purse.transfer(conn, ("title", first_tid), folk, first_take, why, by=pid) if first_take > 0 else 0
        extra = 0
        if paid < half and second_tid:
            extra = purse.transfer(conn, ("title", second_tid), folk, half - paid, why, by=pid)
        if paid + extra < half:
            # Pre-checked, so only a race lands here: give back what was taken
            # rather than burn coin on a work that never opened.
            if paid > 0:
                purse.transfer(conn, folk, ("title", first_tid), paid, why, partial=True, by=pid)
            if extra > 0:
                purse.transfer(conn, folk, ("title", second_tid), extra, why, partial=True, by=pid)
            return {"ok": False, "reason": "short_coin",
                    "works": view(conn, state, title, v_ctx)}
        paid += extra
        today = _today_ord(conn)
        town = {}
        if town_cost > 0:
            # THE TOWN'S PART, gathered ONCE now (D13): its people's purses, the shortfall borrowed by
            # the town from a named lender; none able to lend -> the order is refused and the lord's
            # instalment given back, so nothing has moved. Each order is counted, so a second one
            # the same day after an abandon is a new gathering, not a replay of the first.
            from db import town_liberties
            cb = _county_blob(conn, county_id)
            n_order = cb["wall_orders"] = int(cb.get("wall_orders") or 0) + 1
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                         {"id": county_id, "b": json.dumps(cb)})
            town = town_liberties.gather_for_wall(conn, where["place_id"], town_cost, county_id, today,
                                                  pid, order=f"{county_id}#{n_order}")
            if not town.get("ok"):
                if paid - extra > 0:
                    purse.transfer(conn, folk, ("title", first_tid), paid - extra, why, partial=True, by=pid)
                if extra > 0:
                    purse.transfer(conn, folk, ("title", second_tid), extra, why, partial=True, by=pid)
                return {"ok": False, "reason": town.get("reason") or "no_lender",
                        "works": view(conn, state, title, v_ctx)}
        eff_s = _eff_skill(conn, state, pid, title_id, county_id)
        mats = work_materials_for(key, eff_s)
        work_weeks = work_weeks_for(spec, eff_s)
        works = works_of(_county_blob(conn, county_id))
        resumed = _pop_resumed(works, key, where, resume_index)
        res_wd = min(max(0, work_weeks - 1), max(0, int(resumed.get("weeks_done") or 0))) if resumed else 0
        res_got = {
            g: (int(v) if v == int(v) else round(v, 2))
            for g, u in ((resumed or {}).get("got") or {}).items()
            if g in mats and float(u or 0) > 0
            for v in (min(float(mats[g]), float(u)),)
        }
        slot_idx = (int(resumed["slot_index"])
                    if (resumed and resumed.get("slot_index") is not None
                        and (not resumed.get("place_id") or not where["place_id"]
                             or str(resumed["place_id"]) == str(where["place_id"])))
                    else where["slot_index"])
        # paid_half is the CUMULATIVE paid (the name is the old two halves'; readers use it).
        # inst_n counts the instalments paid (the start's is the first); inst_month is the last
        # month an instalment fell due (week_step pays the next on a new month).
        act = {"key": key, "paid_half": int(paid), "weeks_done": res_wd,
               "weeks_prog": float(res_wd), "frost_slow": False,
               "stalled": 0, "started_day": today,
               "months": int(spec["months"]), "inst_d": int(half),
               "weeks": work_weeks,
               "inst_n": 1, "inst_month": _month_key_of_ord(today),
               "materials": dict(mats), "got": res_got,
               "site_id": where["site_id"], "place_id": where["place_id"],
               "place_name": where["place_name"], "slot_index": slot_idx,
               "where_text": where["where_text"], "deepen": bool(where["deepen"]),
               "paid_by": pb, "lord_cost_d": int(lord_cost), "burgess_cost_d": int(town_cost),
               "lord_inst_d": int(half)}
        act["build_stage"] = build_stage_of(act)
        works["active"] = act
        if town:
            works["active"].update(town_gathered_d=int(town.get("gathered_d") or 0),
                                   town_borrowed_d=int(town.get("borrowed_d") or 0),
                                   town_creditor_cid=str(town.get("creditor_cid") or ""))
        _save_works(conn, county_id, works)
        _set_work_plot(conn, act, "building", build_stage=act["build_stage"])
        try:
            from db import construction_jobs
            res_site = construction_jobs.open_site(conn, county_id, act, today)
            if isinstance(res_site, dict) and res_site.get("crew_cids") is not None:
                act["crew_cids"] = list(res_site.get("crew_cids") or [])
                _save_works(conn, county_id, works)
        except ImportError:
            pass
        except Exception as exc:
            print(f"[works] construction_jobs.open_site skipped ({county_id}, {key}): {exc}")
        try:
            # works.active now names a site: an open sites pass (finance_sweep.after_commit's titles
            # loop) must not serve its cached worked ids to the next title
            from db import sites as _sites
            _p = _sites._pass(conn)
            if _p is not None:
                _p.pop("worked", None)
        except Exception as exc:
            print(f"[works] sites pass worked-cache drop skipped: {exc}")
        rem_mats = {g: (int(v) if v == int(v) else v) for g, u in mats.items()
                    for v in (round(max(0.0, float(u) - float(res_got.get(g, 0) or 0)), 2),) if v > 0}
        if rem_mats:
            try:
                from db import econ as _econ_mod
                if isinstance(econ_st, dict):
                    _set_work_extra_want(econ_st, county_id, key, rem_mats)
                else:
                    loaded = _econ_mod.load(conn)
                    _set_work_extra_want(loaded, county_id, key, rem_mats)
                    _econ_mod.save(conn, loaded)
                    v_ctx = {"econ": loaded}
            except Exception as exc:
                print(f"[works] extra_want set skipped ({county_id}, {key}): {exc}")
        return {"ok": True, "paid_d": int(paid), "paid_by": pb, "town": dict(town),
                "place_name": where["place_name"] or "",
                "works": view(conn, state, title, v_ctx)}
    finally:
        if isinstance(cdict, dict):
            if had_live:
                cdict["_sov_econ_live"] = prev_live
            else:
                cdict.pop("_sov_econ_live", None)


def abandon_work(conn, pid, title_id, county_id, econ_st=None, econ=None):
    """Walk away from the active work: every instalment paid, and the materials delivered, are
    forfeit (the view says so before the lord does it: `paid_d`). A shared or burgess-paid wall's
    town part is NOT refunded, to the lord or to the town: it was the masons' wages, paid to the
    county's folk when the work began, and any debt the town took for it still stands."""
    if econ_st is None and isinstance(econ, dict):
        econ_st = econ
    state = _load_state(conn)
    title = _title_row(conn, title_id)
    title["holder_cid"] = pid
    title["county_ids"] = [county_id]
    if not _held(conn, pid, title_id):
        return {"ok": False, "reason": "not_yours"}
    v_ctx = {"econ": econ_st} if isinstance(econ_st, dict) else None
    works = works_of(_county_blob(conn, county_id))
    act = works["active"]
    if not act:
        return {"ok": False, "reason": "no_active",
                "works": view(conn, state, title, v_ctx)}
    works["active"] = None
    stage = _record_abandoned(works, act, _today_ord(conn))
    _save_works(conn, county_id, works)
    _finish_abandon_side_effects(conn, county_id, act, stage)
    akey = act.get("key")
    if akey:
        try:
            from db import econ as _econ_mod
            if isinstance(econ_st, dict):
                _clear_work_extra_want(econ_st, county_id, akey)
            else:
                loaded = _econ_mod.load(conn)
                _clear_work_extra_want(loaded, county_id, akey)
                _econ_mod.save(conn, loaded)
                v_ctx = {"econ": loaded}
        except Exception as exc:
            print(f"[works] extra_want clear skipped ({county_id}, {akey}): {exc}")
    return {"ok": True, "forfeited_d": int(act.get("paid_half") or 0),
            "works": view(conn, state, title, v_ctx)}


# ---------------------------------------------------------------------------
# The weekly beat
# ---------------------------------------------------------------------------

def _weeks_needed(conn, county_id, spec):
    """A work's weeks, stretched or shortened by the hands in the county's
    crafts (military options: manpower.multipliers['crafts_weeks'], 1.0 at
    the default two in ten). Never below one week."""
    weeks = int(spec["weeks"])
    try:
        from db import manpower
        mst = manpower.load_state(conn)
        people = (mst.get("counties") or {}).get(county_id)
        if people:
            weeks = int(math.ceil(
                weeks * float(manpower.multipliers(people).get("crafts_weeks") or 1.0)))
    except Exception:
        pass
    # THE CITY'S GUILDS HIRE THE HANDS (Living Towns, db/city_life.py): the masters of the building
    # guilds (masons, carpenters and coopers, smiths) of a city of this county are dealt with by one
    # word, so the work goes up sooner. No coin moves for it: the instalments go to the county's folk.
    try:
        from db import city_life
        factor, _names = city_life.works_factor(conn, county_id)
        if factor < 1.0:
            weeks = int(round(weeks * factor))
    except Exception:
        pass
    return max(1, weeks)


def _pay_pool(conn, title, county_title, top, amount, why, key, d_ord, county_id=None, by=""):
    """Pay `amount` for a work out of the ruler's unified top-title Realm Treasury first,
    falling back to `county_title` if short. All or nothing: a purse that cannot cover it
    moves nothing. Returns the pence paid (0 when not paid)."""
    amount = int(amount)
    if amount <= 0:
        return 0
    folk = _folk_ep(conn, county_id)
    first = top or county_title
    second = county_title if (county_title and county_title != first) else None
    g1 = _gold_of(conn, first) if first else 0
    g2 = _gold_of(conn, second) if second else 0
    if g1 + g2 < amount:
        return 0
    paid = 0
    p1 = min(amount, g1) if first else 0
    if p1 > 0:
        paid = purse.transfer(conn, ("title", first), folk, p1, why,
                              key=key, day_ord=d_ord, by=by)
        if paid > 0 and title.get("id") == first and "gold" in title:
            title["gold"] = max(0, int(title["gold"]) - paid)
    if paid < amount and second:
        extra = purse.transfer(conn, ("title", second), folk, amount - paid, why,
                               key=key, day_ord=d_ord, by=by)
        if paid + extra < amount:
            if paid > 0:
                purse.transfer(conn, folk, ("title", first), paid, why, day_ord=d_ord,
                               partial=True, by=by)
                if title.get("id") == first and "gold" in title:
                    title["gold"] = int(title["gold"]) + paid
            if extra > 0:
                purse.transfer(conn, folk, ("title", second), extra, why, day_ord=d_ord,
                               partial=True, by=by)
                if title.get("id") == second and "gold" in title:
                    title["gold"] = int(title["gold"]) + extra
            return 0
        paid += extra
        if extra > 0 and title.get("id") == second and "gold" in title:
            title["gold"] = max(0, int(title["gold"]) - extra)
    return paid if paid >= amount else 0


def _abandon_unpaid(conn, county_id, key, spec, cname, works, econ_st, out, day_ord=None):
    """STALL_LIMIT instalments missed in a row: the work is given up, the instalments paid and the
    materials delivered are lost."""
    act = works.get("active")
    works["active"] = None
    d_ord = int(day_ord) if day_ord is not None else (_today_ord(conn) if conn is not None else 0)
    stage = _record_abandoned(works, act, d_ord)
    if isinstance(econ_st, dict):
        try:
            _clear_work_extra_want(econ_st, county_id, key)
        except Exception as exc:
            print(f"[works] extra_want clear skipped ({county_id}, {key}): {exc}")
    _finish_abandon_side_effects(conn, county_id, act, stage)
    out["flags"].setdefault("works_abandoned", []).append([county_id, key])
    out["tidings"].append(
        f"Work on the {spec['name']} at {cname} is abandoned for want of coin; "
        "everything paid toward it is lost.")


def _invalidate_ports(conn):
    """Drop sea_lanes' cached geo/port table after a harbour is finished, so the port is live
    without a reboot (scarcity v2.4 / F08). Call it AFTER the county blob carrying the new
    `harbour` is written - the cache is rebuilt from that blob."""
    try:
        from db import sea_lanes
        fn = getattr(sea_lanes, "invalidate", None)
        if fn is not None:
            fn(conn)
    except Exception as exc:
        print(f"[works] sea_lanes.invalidate skipped: {exc}")


def _mint_work_deed(conn, county_title, holder, cid, day_ord, wname, key, site_id, place_id):
    """A finished work is a deed the lord can have cried by the herald
    (bugs/triaged/20261120-124656-it-would-be-nice-for-a-building-to-be-a). Only for a
    living holder who holds the county NOW (a work that finishes the week after the county
    passed to an heir is not the old lord's deed). Never raises: the week must go on."""
    try:
        from db import deeds, deed_witness, knights
        # the COUNTY's own title and the player himself (review C13): week_step may run under a higher
        # title whose county has passed to someone else
        if (not holder or knights.player_id(conn) != holder
                or _holder_of(conn, county_title) != holder or not deed_witness.is_alive(conn, holder)):
            return
        pid = str(place_id or "")
        if not pid or not _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": pid}):
            pid = cid        # a toll-house crossing token is no LocationNode
        what = "the " + " ".join(str(wname or key).replace(",", " ").split())
        deeds.record(conn, "work_built", holder, place_id=pid, county_id=cid,
                     facts=(f"what:{what}",), teach_doers=True, minute=int(day_ord) * 1440,
                     deed_id=f"work_built:{cid}:{key}:{site_id or ''}:{int(day_ord)}")
    except Exception as exc:
        print(f"[works] deed skipped: {exc}")


def week_step(conn, state, title, ctx):
    """Advance each county's active work one week. Runs OUTSIDE any batch: the
    instalments go through purse.transfer, and the county blob is written
    directly. The work is paid as it is built (scarcity v2.4): on a new month it
    spans the next instalment falls due (cost // months, at most months - 1 of
    them with the start's), the remainder on the final week; an instalment the
    purse cannot meet PAUSES the work (progress and delivered materials kept)
    and counts a miss, STALL_LIMIT misses in a row abandon it and the paid
    instalments are lost. state["works_week"][county_id] holds the last week
    processed (day_ord // 7 — the sweep fires on one fixed weekday), so a
    replayed week changes nothing."""
    out = _result()
    wid = int(ctx["day_ord"]) // 7
    cursor = state.setdefault("works_week", {})
    econ_st = (ctx or {}).get("econ")
    cdict = getattr(conn, "__dict__", None)
    had_ctx_econ = isinstance(cdict, dict) and "_sov_last_ctx_econ" in cdict
    prev_ctx_econ = cdict.get("_sov_last_ctx_econ") if had_ctx_econ else None
    if isinstance(cdict, dict) and isinstance(econ_st, dict):
        cdict["_sov_last_ctx_econ"] = econ_st
    try:
        for cid in ctx.get("county_ids") or []:
            blob = _ctx_blob(conn, ctx, cid)
            works = works_of(blob)
            act = works["active"]
            if not act or act.get("key") not in WORKS:
                continue
            if int(cursor.get(cid, -1)) >= wid:
                continue
            key = act["key"]
            spec = WORKS[key]
            ports_changed = False
            just_built = []
            name = _county_name(conn, cid)
            holder = (title.get("holder_cid")
                      or title.get("holder")
                      or (ctx or {}).get("holder_cid")
                      or _holder_of(conn, title["id"]))
            county_title, top = _payers(conn, holder, title["id"], cid)
            if not county_title:
                county_title = title["id"]
            if spec["corvee"] and not act.get("corvee_eased"):
                # The month step docks the larder for any month the labour was out.
                works["corvee_month"] = _month_key(ctx)
                if works["corvee_month"] not in works["corvee_months"]:
                    works["corvee_months"].append(works["corvee_month"])
            weeks_needed = _weeks_needed(conn, cid, dict(spec, weeks=int(act.get("weeks") or spec["weeks"])))
            d_ord = int(ctx["day_ord"])
            mk = _month_key(ctx)
            cname = name or cid
            wname = spec.get("name") or key
            months = int(act.get("months") or spec["months"])
            lord_cost, inst_d = _lord_terms(act, spec)     # his own part on a shared / town-paid wall
            inst_n = int(act["inst_n"]) if act.get("inst_n") is not None else (
                1 if int(act.get("paid_half") or 0) > 0 else 0)
            act["months"], act["inst_d"] = months, inst_d
            if act.get("inst_month") is None:
                act["inst_month"] = mk
            new_month = act["inst_month"] != mk
            fresh_due = False
            if new_month:
                act["inst_month"] = mk
                # a new month spanned: the next instalment falls due - unless one is still
                # owed, or the start's and the middle ones are all paid (the last is the final week's)
                if (int(act.get("due_d") or 0) <= 0 and inst_n < months - 1
                        and int(act["weeks_done"]) < weeks_needed):
                    act["due_d"] = min(inst_d, max(0, lord_cost - int(act["paid_half"])))
                    fresh_due = int(act["due_d"]) > 0
            due = int(act.get("due_d") or 0)
            if due > 0:
                why_i = f"The {wname}: instalment {inst_n + 1} of {months}"
                paid_i = _pay_pool(conn, title, county_title, top, due, why_i,
                                   f"work:{cid}:{key}:inst{inst_n + 1}", d_ord, county_id=cid, by=holder or "")
                if paid_i >= due:
                    act["paid_half"] = int(act["paid_half"]) + paid_i
                    act["inst_n"] = inst_n + 1
                    inst_n += 1
                    act.pop("due_d", None)
                    act["stalled"] = 0
                    act.pop("warned_stall", None)
                    act.pop("warned_last", None)
                    out["tidings"].append(
                        f"The masons at the {wname} in {cname} are paid {fm.fmt_lsd(paid_i)} "
                        f"for the month ({inst_n} of {months} paid).")
                else:
                    # PAUSED: no progress, no materials this week; a miss is counted once a month
                    if fresh_due or new_month:
                        act["stalled"] = int(act.get("stalled") or 0) + 1
                    if int(act["stalled"]) >= STALL_LIMIT:
                        _abandon_unpaid(conn, cid, key, spec, cname, works, econ_st, out, day_ord=d_ord)
                    else:
                        out["flags"].setdefault("works_stalled", []).append([cid, key])
                        rem = STALL_LIMIT - int(act["stalled"])
                        if int(act["stalled"]) >= STALL_LIMIT - 1 and not act.get("warned_last"):
                            act["warned_last"] = True
                            out["tidings"].append(
                                f"The work at {wname} in {cname} will be given up unless "
                                f"{fm.fmt_lsd(due)} is paid before next month's end.")
                        elif not act.get("warned_stall"):
                            act["warned_stall"] = True
                            out["tidings"].append(
                                f"The masons at {wname} in {cname} have downed tools for want of "
                                f"{fm.fmt_lsd(due)}; the work will be given up after {rem} more "
                                "unpaid months.")
                    cursor[cid] = wid
                    _save_works(conn, cid, works, blob)
                    continue
            mats = act.get("materials")
            if isinstance(mats, dict) and mats:
                got = act.setdefault("got", {})
                still_missing = {}
                if isinstance(econ_st, dict):
                    try:
                        from db import econ as _econ_mod
                        c_rec = _econ_mod.county(econ_st, cid)
                        stock = (c_rec.get("stock") or {}) if isinstance(c_rec, dict) else {}
                        ct_gold = _gold_of(conn, county_title) if county_title else 0
                        top_gold = _gold_of(conn, top) if (top and top != county_title) else 0
                        rem_gold = ct_gold + top_gold
                        planned = []
                        total_mat_cost = 0
                        for g in sorted(mats):
                            need_u = float(mats[g] or 0)
                            got_u = float(got.get(g, 0) or 0)
                            miss_u = round(max(0.0, need_u - got_u), 2)
                            if miss_u <= 0:
                                continue
                            alias = _GOOD_ALIASES.get(g)
                            if (float(stock.get(g, 0.0) or 0.0) <= 0.0
                                    and alias
                                    and float(stock.get(alias, 0.0) or 0.0) > 0.0):
                                stock[g] = round(float(stock.pop(alias, 0.0) or 0.0), 2)
                            avail_u = float(stock.get(g, 0.0) or 0.0)
                            if avail_u > 0.0 and rem_gold > 0 and isinstance(c_rec, dict):
                                u_price = max(1, int(_econ_mod.price_d(econ_st, cid, g)))
                                afford_u = float(rem_gold // u_price)
                                buy_u = round(min(miss_u, avail_u, afford_u), 2)
                                cost_g = int(round(buy_u * u_price))
                                if buy_u > 0.0 and cost_g > 0:
                                    planned.append((g, buy_u, u_price, cost_g))
                                    rem_gold = max(0, rem_gold - cost_g)
                                    total_mat_cost += cost_g
                        paid_m = 0
                        if total_mat_cost > 0:
                            why_mat = f"The {spec['name']}: materials for the works"
                            mat_key = f"work:{cid}:{key}:mat:{wid}"
                            d_ord = int(ctx["day_ord"])
                            m_first = county_title or top
                            m_second = top if (top and top != m_first) else None
                            mg1 = ct_gold if m_first == county_title else top_gold
                            mg2 = top_gold if m_second == top else 0
                            p1 = min(total_mat_cost, mg1) if m_first else 0
                            if p1 > 0:
                                paid1 = purse.transfer(
                                    conn, ("title", m_first), _folk_ep(conn, cid), p1,
                                    why_mat, partial=True, key=mat_key, day_ord=d_ord,
                                )
                                paid_m += paid1
                                if paid1 > 0 and title.get("id") == m_first and "gold" in title:
                                    title["gold"] = max(0, int(title["gold"]) - paid1)
                            if paid_m < total_mat_cost and m_second:
                                p2 = min(total_mat_cost - paid_m, mg2)
                                if p2 > 0:
                                    paid2 = purse.transfer(
                                        conn, ("title", m_second), _folk_ep(conn, cid), p2,
                                        why_mat, partial=True, key=mat_key, day_ord=d_ord,
                                    )
                                    paid_m += paid2
                                    if paid2 > 0 and title.get("id") == m_second and "gold" in title:
                                        title["gold"] = max(0, int(title["gold"]) - paid2)
                        paid_left = paid_m
                        for g, buy_u, u_price, cost_g in planned:
                            if paid_left <= 0:
                                break
                            if paid_left >= cost_g:
                                want_u = buy_u
                            else:
                                want_u = round(min(buy_u, float(paid_left // u_price)), 2)
                            if want_u > 0.0:
                                took_u = _econ_mod.take(econ_st, cid, g, want_u)
                                if took_u > 0.0:
                                    spent_g = int(round(took_u * u_price))
                                    paid_left = max(0, paid_left - spent_g)
                                    got_u = round(float(got.get(g, 0) or 0) + took_u, 2)
                                    got[g] = int(got_u) if got_u == int(got_u) else got_u
                        for g in sorted(mats):
                            need_u = float(mats[g] or 0)
                            got_u = float(got.get(g, 0) or 0)
                            rem_u = round(max(0.0, need_u - got_u), 2)
                            if rem_u > 0:
                                still_missing[g] = int(rem_u) if rem_u == int(rem_u) else rem_u
                        if isinstance(c_rec, dict):
                            if still_missing:
                                _set_work_extra_want(econ_st, cid, key, still_missing)
                            else:
                                _clear_work_extra_want(econ_st, cid, key)
                    except Exception as exc:
                        print(f"[works] materials buy skipped ({cid}, {key}): {exc}")
                        for g in sorted(mats):
                            rem_u = round(max(0.0, float(mats[g] or 0) - float(got.get(g, 0) or 0)), 2)
                            if rem_u > 0:
                                still_missing[g] = int(rem_u) if rem_u == int(rem_u) else rem_u
                else:
                    for g in sorted(mats):
                        rem_u = round(max(0.0, float(mats[g] or 0) - float(got.get(g, 0) or 0)), 2)
                        if rem_u > 0:
                            still_missing[g] = int(rem_u) if rem_u == int(rem_u) else rem_u
                if still_missing:
                    act["lacks"] = sorted(still_missing.keys())
                    act["mat_wait"] = int(act.get("mat_wait") or 0) + 1
                    cursor[cid] = wid
                    _save_works(conn, cid, works, blob)
                    continue
                act.pop("lacks", None)
                act.pop("mat_wait", None)
            no_worker = False
            try:
                from db import construction_jobs
                if construction_jobs.site_has_worker(conn, act) is False:
                    no_worker = True
            except ImportError:
                pass
            except Exception as exc:
                print(f"[works] site_has_worker skipped ({cid}, {key}): {exc}")
            if no_worker:
                act["no_worker"] = True
                cursor[cid] = wid
                _save_works(conn, cid, works, blob)
                continue
            act.pop("no_worker", None)
            frost = is_stone_work(key, act) and _is_frost_at(conn, cid, d_ord)
            step = 0.5 if frost else 1.0
            act["frost_slow"] = bool(frost)
            prev_stage = int(act["build_stage"]) if act.get("build_stage") is not None else build_stage_of(act)
            wd = int(act["weeks_done"])
            if wd < weeks_needed:
                prog = round(max(float(wd), float(act.get("weeks_prog") if act.get("weeks_prog") is not None else wd)) + step, 2)
                act["weeks_prog"] = prog
                act["weeks_done"] = min(weeks_needed, int(prog + 1e-9))
            new_stage = act["build_stage"] = build_stage_of(act)
            stage_sync = (new_stage != prev_stage and int(act["weeks_done"]) < weeks_needed)
            if int(act["weeks_done"]) >= weeks_needed:
                # the final week: the remainder of the cost (the last instalment)
                owed = lord_cost - int(act["paid_half"])
                paid = 0
                if owed > 0:
                    paid = _pay_pool(conn, title, county_title, top, owed,
                                     f"The {wname}: the last instalment, on finishing",
                                     f"work:{cid}:{key}:done", d_ord, county_id=cid, by=holder or "")
                if owed <= 0 or paid >= owed:
                    if owed > 0:
                        act["paid_half"] = int(act["paid_half"]) + paid
                    act.pop("due_d", None)
                    works["active"] = None
                    mark_built(works, key, ctx["day_ord"], where=act)
                    if isinstance(econ_st, dict):
                        try:
                            _clear_work_extra_want(econ_st, cid, key)
                        except Exception as exc:
                            print(f"[works] extra_want clear skipped ({cid}, {key}): {exc}")
                    if key != "walls":
                        built_side_effects(
                            state, title["id"], title.get("tier") or "Count", key,
                            npc=False, conn=conn, county_id=cid, econ_st=econ_st,
                            day_ord=d_ord, works=works, site_id=act.get("site_id"),
                            place_id=act.get("place_id"),
                        )
                    if key == "harbour":
                        ports_changed = True
                    just_built.append((key, act.get("site_id"), act.get("place_id"), act.get("slot_index"), cid, act))
                    out["flags"].setdefault("works_built", []).append([cid, key])
                    out["tidings"].append(
                        f"The {spec['name']} at {name} is finished.")
                else:
                    # the last instalment is not in the chest: the finished work waits, paused,
                    # the miss counted now and once for each month it stays unpaid
                    act["due_d"] = owed
                    act["stalled"] = int(act.get("stalled") or 0) + 1
                    if act["stalled"] >= STALL_LIMIT:
                        _abandon_unpaid(conn, cid, key, spec, cname, works, econ_st, out, day_ord=d_ord)
                    else:
                        out["flags"].setdefault("works_stalled", []).append([cid, key])
                        if not act.get("warned_stall"):
                            act["warned_stall"] = True
                            out["tidings"].append(
                                f"The {wname} in {cname} stands finished but for the last "
                                f"{fm.fmt_lsd(owed)}; the masons wait to be paid.")
            cursor[cid] = wid
            _save_works(conn, cid, works, blob)
            if stage_sync and works["active"] is not None:
                _set_work_plot(conn, act, "building", build_stage=new_stage)
            if ports_changed:
                _invalidate_ports(conn)       # after the blob carries `harbour`
            for jb in just_built:
                after_built(conn, *jb)        # after the blob carries the built work
                _mint_work_deed(conn, county_title, holder, cid, d_ord, wname, *jb[:3])
            just_built.clear()
        from db import prospect
        prospect.step(conn, state, title, ctx, out)
        return out
    finally:
        if isinstance(cdict, dict):
            if had_ctx_econ:
                cdict["_sov_last_ctx_econ"] = prev_ctx_econ
            else:
                cdict.pop("_sov_last_ctx_econ", None)


# ---------------------------------------------------------------------------
# Completion — the ONE shape of a finished work (pure)
# ---------------------------------------------------------------------------

def mark_built(works, key, day_ord, where=None):
    """Write a finished work into a works record (works_of's shape) and return
    the record. Pure: no connection, no coin. The player's week_step and the
    ruler AI's month (ruler_ai, Argon F10) both finish a work through here, so
    a built work always carries the fields render_adders and military_adders
    read (condition) and the day it was done. `ind:mine` is the same work as
    `mine_works` (scarcity v2.4 / F06): finishing either records `mine_works`
    built - the one key the render reads and the upkeep is charged on."""
    if key == "ind:mine":
        key = "mine_works"
    entry = {"condition": 100, "day_done": int(day_ord)}
    # P5 fix H6: a work raised again (a second site, a deepening, another town) keeps the FIRST
    # site_id / place_id (the readers of the single fields) and lists every one (site_ids /
    # place_ids, deduplicated): a second quarry or a mill in a second town never clobbers the first
    prev = (works.get("built") or {}).get(key)
    prev = prev if isinstance(prev, dict) else {}
    seen = {}
    for k in ("site_id", "place_id"):
        if prev.get(k) is not None:
            entry[k] = prev[k]
        seen[k] = [x for x in (prev.get(k + "s") or ([prev[k]] if prev.get(k) else [])) if x]
    if isinstance(where, dict):
        for k in ("site_id", "place_id"):
            if where.get(k) is not None:
                entry.setdefault(k, where[k])
                if where[k] and where[k] not in seen[k]:
                    seen[k].append(where[k])
    for k in ("site_id", "place_id"):
        if seen[k]:
            entry[k + "s"] = seen[k]
    if isinstance(where, dict):
        sid = str(where.get("site_id") or "").strip()
        if sid and not bool(where.get("deepen")):
            bs = works.get("built_sites")
            if not isinstance(bs, list):
                bs = [str(x) for x in (bs or ()) if x]
                works["built_sites"] = bs
            if sid not in bs:
                bs.append(sid)
    works.setdefault("built", {})[key] = entry
    return works


def after_built(conn, key, site_id=None, place_id=None, slot_index=None, county_id=None, act=None):
    """P5 fix H6: what a finished work raises in the world, run AFTER its county blob is saved and
    never inside a transaction (the player's week_step; ruler_ai.after_commit for an NPC): mine
    works on a Mine POI -> its Mine Works and their master (ensure_poi_structures: the Mine is now
    worked, so it no longer stands bare), and a town work on a spare plot -> the plot is built
    (town_plots.set_plot_state, the plots' one writer). Each guarded."""
    if conn is None:
        return
    sid = str(site_id or "").strip()
    if key in ("mine_works", "ind:mine") and sid:
        row = _one(conn, "MATCH (m:LocationNode {id: $id}) RETURN m.type", {"id": sid})
        if row and row[0] == "Mine":
            try:
                from db import generate_on_demand
                generate_on_demand.ensure_poi_structures(conn, sid)
            except Exception as exc:
                print(f"[works] mine works at {sid} not raised: {exc}")
    if slot_index is not None and place_id:
        try:
            from db import town_plots
            town_plots.set_plot_state(conn, str(place_id), int(slot_index), "built")
        except Exception as exc:
            print(f"[works] plot {place_id}#{slot_index} not built: {exc}")
    if key == "town_walls" and place_id:
        # P10: the town's wall rises a level; its dormant line becomes the wall (town_plots.raise_wall)
        try:
            from db import town_plots
            town_plots.raise_wall(conn, str(place_id))
        except Exception as exc:
            print(f"[works] town wall at {place_id} not raised: {exc}")
    if key == "walls" and county_id:
        # PLAN_CT2 T4b: a town castle unwalled at birth now stands in its curtain (generate_on_demand.raise_castle_walls)
        try:
            import sys
            from db import generate_on_demand, castle_envelope
            fort = _seat_fort_of(conn, str(county_id))
            row = _one(conn, "MATCH (c:LocationNode {id: $c}) RETURN c.blob", {"c": str(county_id)}) if fort else None
            if row:
                lvl = castle_envelope.walls_level(works_of(_blob_of(row[0])).get("built") or {})
                lk = getattr(sys.modules.get("world_api"), "_generation_lock", None)
                if lk is None or lk.acquire(blocking=False):
                    try:
                        if not generate_on_demand.raise_castle_walls(conn, fort, lvl):
                            generate_on_demand.raise_lone_castle_walls(conn, fort, lvl)
                    finally:
                        lk is not None and lk.release()
        except Exception as exc:
            print(f"[works] castle walls at {county_id} not drawn: {exc}")
    if key == "toll_house" and place_id and county_id:
        # PLAN_CT2 X2: the house stands at its crossing (place_id is crossings.site_token), minted as the forge's
        try:
            from db import tolls
            tolls.raise_toll_house(conn, str(county_id), str(place_id))
        except Exception as exc:
            print(f"[works] toll house at {place_id} not raised: {exc}")
    rel_act = act if isinstance(act, dict) else {
        "key": key, "site_id": site_id, "place_id": place_id, "slot_index": slot_index,
    }
    _release_crew(conn, county_id, rel_act, reason="done")


# Mine ore kinds and what they are worth to a lord's eye, for which row a mine work raises first.
_ORE_WORTH = {"gold": 4.0, "gemstone": 3.0, "silver": 2.0, "copper": 1.2, "iron": 1.0}
_COIN_ORES = ("silver", "gold", "gemstone")      # these add coin to the render; iron and copper make ore


def _mine_rows(econ_st, county_id):
    c = (econ_st.get("counties") or {}).get(county_id) if isinstance(econ_st, dict) else None
    if not isinstance(c, dict):
        return []
    return [i for i in (c.get("industries") or []) if i.get("kind") == "mine"]


def _next_mine_row(econ_st, county_id, site_id=None, skip=()):
    """The mine row the next mine work raises: matching `site_id` when given, else the lowest
    level first (so a second ore is opened before the first is deepened), the most valuable ore on
    a tie. None when every row is at 3 (or the county has no mine row). `skip`: site ids the lord
    cannot see (their rows are passed over)."""
    rows = [r for r in _mine_rows(econ_st, county_id) if int(r.get("level") or 0) < 3
            and not (skip and str(r.get("site_id") or "") in skip)]
    if not rows:
        return None
    sid = str(site_id or "").strip()
    if sid:
        hit = next((r for r in rows if str(r.get("site_id") or "").strip() == sid), None)
        if hit is not None:
            return hit
    return sorted(rows, key=lambda r: (int(r.get("level") or 0),
                                       -_ORE_WORTH.get(str(r.get("ore") or ""), 1.0)
                                       * (1.0 + float(r.get("richness") or 0.0)),
                                       str(r.get("id") or "")))[0]


def mine_coin_richness(econ_st, county_id):
    """The render's mine term: sum of level x richness over the county's silver, gold and gem rows
    (render_adders multiplies it by 600 a month). Iron and copper rows add ore, not coin. Level-0 rows
    add nothing."""
    return round(sum(int(r.get("level") or 0) * float(r.get("richness") or 0.0)
                     for r in _mine_rows(econ_st, county_id)
                     if str(r.get("ore") or "") in _COIN_ORES), 4)


def built_side_effects(state, title_id, tier, key, npc=False, conn=None,
                       county_id=None, econ_st=None, day_ord=None, works=None,
                       site_id=None, place_id=None):
    """What a finished work changes outside the county blob, in the finance
    state: walls raise the title's wall level (finance_military.add_walls, its
    only writer); `ind:<kind>`, `mill` and `mine_works` add a level to that
    industry in `econ_st`; `granary` marks the county granary flag; `cog`
    commissions the lord's cog at that county's port. `ind:mine` and `mine_works`
    are ONE work (scarcity v2.4 / F06): either raises the county's next mine row
    (econ_catalog's level-0 row per ore) and, when the caller passes its `works`
    record, writes the render's coin term onto the built `mine_works` entry
    (`coin_rich`, mine_coin_richness) because render_adders is pure and cannot
    see the economy. `harbour` needs nothing here - sea_lanes reads works.built
    - the caller drops the port cache (_invalidate_ports) once the blob is saved.
    The weekly sweep / week_step applies this for the player's works; the ruler
    AI for its own (npc=True). Returns the keys touched."""
    st = econ_st if isinstance(econ_st, dict) else (
        state.get("_econ") if isinstance(state, dict) and isinstance(state.get("_econ"), dict)
        else None
    )
    if key == "walls":
        try:
            from db import finance_military as mil
            fresh = not isinstance((state.get("military") or {}).get(title_id), dict)
            mil.add_walls(state, title_id, tier or "Count")
            if npc and fresh:
                state["military"][title_id]["retinue"] = 0
            return ["walls"]
        except Exception as exc:
            print(f"[works] walls side effect skipped ({title_id}): {exc}")
    elif (str(key or "").startswith("ind:") or key in ("mill", "mine_works")) and county_id:
        if key == "mill":
            ind_kind = "mill"
        elif key == "mine_works":
            ind_kind = "mine"
        else:
            ind_kind = str(key).split(":", 1)[1]
        try:
            from db import econ
            if isinstance(st, dict):
                b_ent = ((works.get("built") or {}).get("mine_works" if key == "ind:mine" else key)
                         if isinstance(works, dict) else None) or {}
                eff_sid = str((site_id if site_id is not None else b_ent.get("site_id")) or "").strip()
                eff_pid = str((place_id if place_id is not None else b_ent.get("place_id")) or "").strip()
                inds = econ.county(st, county_id).get("industries") or []
                row = (_next_mine_row(st, county_id, site_id=eff_sid) if ind_kind == "mine"
                       else (next((r for r in inds if r.get("kind") == ind_kind
                                   and str(r.get("site_id") or "").strip() == eff_sid
                                   and int(r.get("level") or 0) < 3), None) if eff_sid else None))
                if row is not None and (ind_kind != "mine" or row.get("ore")):
                    row["level"] = min(3, int(row.get("level") or 0) + 1)
                    econ.reprice_county(st, county_id)
                else:
                    s_arg = eff_pid if (ind_kind != "mine" and not eff_sid and eff_pid != county_id) else ""
                    econ.add_industry_level(st, county_id, ind_kind, settlement_id=s_arg)
                if (ind_kind == "mine" and isinstance(works, dict)
                        and any(r.get("ore") for r in _mine_rows(st, county_id))):
                    ent = works.setdefault("built", {}).get("mine_works")
                    if isinstance(ent, dict):
                        ent["coin_rich"] = mine_coin_richness(st, county_id)
                return [key]
        except Exception as exc:
            print(f"[works] ind side effect skipped ({title_id}, {key}): {exc}")
    elif key == "harbour":
        return ["harbour"]
    elif key == "granary" and county_id:
        try:
            from db import econ
            if isinstance(st, dict):
                econ.county(st, county_id)["granary"] = 1
                return ["granary"]
        except Exception as exc:
            print(f"[works] granary side effect skipped ({title_id}): {exc}")
    elif key == "cog" and county_id:
        try:
            from db import cogs
            d_ord = int(day_ord) if day_ord is not None else (
                int((st or {}).get("last_day") or 0) or (_today_ord(conn) if conn is not None else 0)
            )
            cogs.on_commissioned(conn, st, title_id, county_id, d_ord)
            return ["cog"]
        except ImportError as exc:
            print(f"[works] cogs.on_commissioned not yet available ({county_id}): {exc}")
        except Exception as exc:
            print(f"[works] cogs.on_commissioned skipped ({county_id}): {exc}")
    return []


# ---------------------------------------------------------------------------
# The monthly settlement
# ---------------------------------------------------------------------------

def month_step(conn, state, title, ctx):
    """Upkeep, decay and the corvee dock for the title's counties. No writes
    here: the county blobs ride out as stmts, coin as a negative gold_delta in
    the "repairs" waterfall slot. Upkeep IS the repairs line; the policy in
    force is state["policy"][title_id]["repairs"].

    The corvee dock matches state's corvee_month against ctx's year/month, so
    the orchestrator must run week_step for a month with that month's ctx (or
    pass the month being settled)."""
    out = _result()
    out["step"] = "repairs"
    tid = title["id"]
    mode = ((state.get("policy") or {}).get(tid) or {}).get("repairs", "customary")
    rate = REPAIRS_RATE.get(mode, REPAIRS_RATE["customary"])
    # The 1st settles the month just ENDED: the corvée stamp to match is that
    # month's, not the account day's.
    d = ctx.get("date")
    if d is not None and getattr(d, "day", 0) == 1:
        prev = d.replace(day=1) - datetime.timedelta(days=1)
        mkey = f"{prev.year:04d}-{prev.month:02d}"
    else:
        mkey = _month_key(ctx)
    docked = []
    for cid in ctx.get("county_ids") or []:
        blob = _ctx_blob(conn, ctx, cid)
        works = works_of(blob)
        changed = False
        act = works["active"]
        if act and int(act.get("stalled") or 0) >= 1 and act.get("key") in WORKS:
            # an unfinished work that stands unpaid keeps costing upkeep at the repairs policy's
            # rate, like a built one (scarcity v2.4 / plan S5)
            a_up = int(round(WORKS[act["key"]]["cost_d"] * rate))
            if a_up:
                out["lines"].append({"label": f"Upkeep of the unfinished {WORKS[act['key']]['name']} "
                                              f"at {_county_name(conn, cid)}",
                                     "amount": -a_up, "step": "repairs", "county": cid})
                out["gold_delta"] -= a_up
        for key in sorted(works["built"]):
            spec = WORKS.get(key)
            if not spec:
                continue
            entry = works["built"][key]
            cond = int(entry.get("condition", 100))
            upkeep = int(round(spec["cost_d"] * rate))
            name = None
            if upkeep:
                name = _county_name(conn, cid)
                out["lines"].append({"label": f"Upkeep of the {spec['name']} at {name}",
                                     "amount": -upkeep, "step": "repairs", "county": cid})
                out["gold_delta"] -= upkeep
            if mode == "deferred":
                new = max(0, cond - DEFERRED_DECAY)
            elif mode == "full":
                new = min(100, cond + FULL_MEND)
            else:
                new = cond
            if new != cond:
                entry["condition"] = new
                changed = True
                if (cond >= EFFECT_INTACT_AT > new) or (cond > 0 and new == 0):
                    name = name or _county_name(conn, cid)
                    out["tidings"].append(
                        f"The {spec['name']} at {name} has fallen to ruin."
                        if new == 0 else
                        f"The {spec['name']} at {name} is falling into disrepair.")
        if mkey in works["corvee_months"] or works["corvee_month"] == mkey:
            docked.append(cid)
            works["corvee_months"] = [m for m in works["corvee_months"] if m != mkey]
            changed = True
        if changed:
            _save_blob_stmt(out, cid, blob, works)
    if docked:
        out["flags"]["larder_mult"] = CORVEE_LARDER_MULT
        out["flags"]["larder_mult_counties"] = docked
    # P6-3: the steward says when the works want a master (a tiding: a 0-amount line is dropped by
    # finance_sweep.charges_of). Once a month: month_step runs once per title per month.
    try:
        holder = title.get("holder_cid") or title.get("holder") or ""
        if title.get("is_player") and holder:
            from db import foreman
            if not foreman.of_lord(conn, holder) and any(
                    works_of(_ctx_blob(conn, ctx, c))["active"] for c in (ctx.get("county_ids") or [])):
                row = foreman._one(conn, "MATCH (f:LocationNode {id: $f}) RETURN f.name",
                                   {"f": foreman.seat_of(conn, holder)})
                out["tidings"].append("The works want a master: no Master of Works stands at "
                                      f"{(row[0] if row else '') or 'your seat'}.")
    except Exception:
        pass
    return out


def _save_blob_stmt(out, county_id, blob, works):
    """Queue the county's blob write. The shared ctx blob is mutated in place
    so every module's write carries every module's change — the orchestrator
    should keep only the LAST write per county (also listed in
    out["blob_updates"])."""
    blob["works"] = works
    out["stmts"].append(("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                         {"id": county_id, "b": json.dumps(blob)}))
    out.setdefault("blob_updates", {})[county_id] = blob


# ---------------------------------------------------------------------------
# Readers (pure — _render_month and the war seams hold no connection)
# ---------------------------------------------------------------------------

def _effect_factor(entry):
    cond = int(entry.get("condition", 100))
    if cond <= 0:
        return 0.0
    return 1.0 if cond >= EFFECT_INTACT_AT else 0.5


def render_adders(blob, villages, mine_richness=0.0):
    """What the built works add to a county's monthly render base, before the
    wealth, harvest, tax and steward multipliers: {"base_add": int, "flags":
    set}. `mine_richness` (0.1-0.5, from mine_richness_of) is supplied by the
    orchestrator and is read only for a mine work with no `coin_rich` on its entry.
    Below condition 40 an effect halves; at 0 it is lost.
    flags: the built work keys that still give effect, plus "wanting_market"
    (charter) and "produces_ore" (mine works) for D5."""
    built = works_of(blob)["built"]
    base = 0.0
    flags = set()
    for key in sorted(built):
        spec = WORKS.get(key)
        f = _effect_factor(built[key]) if spec else 0.0
        if f <= 0:
            continue
        eff = spec["effect"]
        if key == "mill":
            base += eff["base_per_village"] * int(villages) * f
        elif key == "market_charter":
            base += eff["base_add"] * f
        elif key == "mine_works":
            # the econ rows' coin term when the work was finished on a seeded economy
            # (silver, gold, gems: level x richness; iron and copper add none); the Mine node's
            # richness (mine_richness_of) for a work finished before scarcity v2.4
            coin_rich = built[key].get("coin_rich")
            rich = float(mine_richness) if coin_rich is None else float(coin_rich)
            base += eff["base_per_richness"] * rich * f
        flags.add(key)
        flags.update(eff.get("flags", ()))
    return {"base_add": int(round(base)), "flags": flags}


def military_adders(blob):
    """What the built works give the war seams: {"walls", "lance_men_add",
    "lance_larder_save", "company_slots", "levy_edge", "muster_days",
    "march_mult"}. A damaged work (condition below 40) gives half of each
    additive value, rounded half up; the stables' march_mult and the barracks'
    lance_men_add are all or nothing (1.0 / 0 when damaged or absent).
    A ruined work (0) gives nothing."""
    built = works_of(blob)["built"]
    out = {"walls": 0, "lance_men_add": 0, "lance_larder_save": 0,
           "company_slots": 0, "levy_edge": 0.0, "muster_days": 0,
           "march_mult": 1.0}
    for key in sorted(built):
        spec = WORKS.get(key)
        f = _effect_factor(built[key]) if spec else 0.0
        if f <= 0:
            continue
        eff = spec["effect"]
        for field in ("walls", "lance_larder_save", "company_slots"):
            out[field] += int(eff.get(field, 0) * f + 0.5)
        if eff.get("lance_men_add") and f >= 1.0:
            out["lance_men_add"] += int(eff["lance_men_add"])
        out["levy_edge"] += eff.get("levy_edge", 0.0) * f
        if eff.get("muster_days"):
            out["muster_days"] += int(round(eff["muster_days"] * f))
        if eff.get("march_mult") and f >= 1.0:
            out["march_mult"] = max(out["march_mult"], float(eff["march_mult"]))
    out["levy_edge"] = round(out["levy_edge"], 4)
    return out


def military_unrest_delta(blob):
    """Monthly unrest reduction from intact military/fortification works (-1 each, capped at -3/mo)."""
    built = works_of(blob)["built"]
    n = sum(1 for k in MILITARY_UNREST_WORKS if k in built and _effect_factor(built[k]) >= 1.0)
    return max(MILITARY_UNREST_CAP, n * MILITARY_UNREST_STEP)


# ---------------------------------------------------------------------------
# What the Economy book shows
# ---------------------------------------------------------------------------

def _county_ids_of(conn, title_id):
    return [r[0] for r in _rows(
        conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
              "(l:LocationNode {type: 'County'}) RETURN DISTINCT l.id ORDER BY l.id",
        {"t": title_id})]


def _and(words):
    words = [w for w in words if w]
    return " and ".join(words) if len(words) < 3 else ", ".join(words[:-1]) + " and " + words[-1]


def _industry_lines(kind, rows, has_sea, here_ids=(), cap=None):
    """What one more level of an industry makes, from econ_catalog.INDUSTRIES (its recipes, its weekly
    cap a level, its keeper): econ_step runs level x cap x worked/6 a week, so output is "up to"."""
    spec = ec.INDUSTRIES[kind]
    cap = ec.industry_cap(kind, has_sea=has_sea) if cap is None else cap
    recipes = spec.get("recipes") or ()
    outs, ins_all = {}, []
    for inputs, outputs in recipes:
        for g in outputs:
            ins = _and([ec.good_name(i) for i in inputs])
            outs.setdefault(g, f"{ec.good_name(g)} from {ins}" if ins else ec.good_name(g))
        ins_all += [ec.good_name(i) for i in inputs if ec.good_name(i) not in ins_all]
    if kind == "mine":
        outs = {"ore_load": "ore"}     # one good for every seam; which ore it is, and whether it pays coin, below
    keeper = spec.get("master_role") if spec.get("faces") else ""
    stuff = ("its makings" if len(recipes) > 1 else f"the {_and(ins_all)}") if ins_all else ""
    need = _and([stuff, f"a {keeper} to work it" if keeper else ""])
    verb = "Makes" if ins_all else "Yields"
    lines = [f"{verb} {_and(list(outs.values()))}: up to {max(1, int(round(cap)))} a week at each level"
             + (f", given {need}" if need else "")]
    # A call for one town reads that town only (review N6/C8): never another town's rows "here".
    scoped = [x for x in here_ids if x]
    here = [r for r in rows if any(x in (r.get("settlement_id"), r.get("site_id")) for x in scoped)] if scoped else rows
    if here:
        lines.append(f"Stands at level {sum(int(r.get('level') or 0) for r in here)} of "
                     f"{_track_cap(kind, here)} here")
    return lines


def work_benefits(key, conn=None, county_id=None, econ_st=None, place_id=None, site_id=None, walls_now=None):
    """What a work DOES, in short plain lines for the Economy and Towns books and the council strip
    (bugs/triaged/20261120-120256-it-would-be-good-to-list-the-benefits-of). Every number is one the
    engine itself reads - WORKS[key]['effect'], econ_catalog, finance_military, finance_roads, tolls,
    cogs - never a separate description that can drift. County-aware where the county changes the
    answer (the mill's villages, the seam a mine work opens, the town's wall, the crossing's toll);
    `place_id` is the town or site the work stands in, so each town's page reads its own. Pure but for
    small reads when `conn` is given; never raises."""
    from db import finance_military as mil
    spec = WORKS.get(key)
    if not spec:
        return []
    eff = spec["effect"]
    c = ((econ_st or {}).get("counties") or {}).get(county_id) if isinstance(econ_st, dict) else None
    c = c if isinstance(c, dict) else {}
    inds = [i for i in (c.get("industries") or []) if isinstance(i, dict)]
    has_sea = bool(c.get("has_sea"))
    out = []
    try:
        kind = eff.get("industry") or {"mill": "mill", "mine_works": "mine"}.get(key)
        rows = [i for i in inds if i.get("kind") == kind]
        m_row = None
        if kind == "mine":
            # the seam this work opens: the resolved site's row (never guess a hidden one), else the only one
            m_row = next((r for r in rows if site_id and str(r.get("site_id") or "") == str(site_id)), None)
            m_row = m_row if m_row is not None else (rows[0] if len(rows) == 1 else None)
        if kind in ec.INDUSTRIES:
            out += _industry_lines(kind, rows, has_sea, (place_id, site_id), cap=(
                round(ec.industry_cap("mine") * ec.mine_yield_mult(m_row), 1) if m_row is not None else None))
        if key == "mill":
            n = None
            if conn is not None and county_id:
                row = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(v:LocationNode {type: 'Village'}) "
                                 "RETURN count(v)", {"c": county_id})
                n = int(row[0]) if row else None
            out.append(f"Adds about {int(eff['base_per_village'])}d a month to the render for each village"
                       + (f" ({n} in the county)" if n is not None else ""))
        elif key in ("mine_works", "ind:mine"):
            row = m_row
            ore = str((row or {}).get("ore") or "")
            if ore in _COIN_ORES:
                out.append(f"The {ore} adds about {int(round(MINE_BASE_PER_RICHNESS * float(row.get('richness') or 0.0)))}d"
                           " a month to the render at each level")
            elif ore:
                out.append(f"The seam is {ore}: it makes ore for the smiths, not coin")
            else:
                out.append("Silver, gold and gems add coin to the render; iron and copper make ore, not coin")
        elif key == "market_charter":
            from db import merchant_travel as mt
            out.append(f"Adds about {CHARTER_BASE_ADD}d a month to the render")
            out.append(f"Market dues on the county's trade rise by half again (x{mt.CHARTER_DUES_MULT:g})")
        elif key in ("walls", "town_walls"):
            if key == "walls":
                out.append(f"The castle holds {mil.SUPPLY_PER_WALL} more days under siege and is harder to storm")
                from db import finance_roads as fr
                if fr._WALLS_W:
                    out.append("Fewer bandits on the county's roads")
                if walls_now is not None:
                    out.append(f"Walls now at level {int(walls_now)} of {mil.WALLS_MAX}")
            else:
                out.append(f"Each level holds the town {mil.SUPPLY_PER_WALL} more days under siege and makes it "
                           "harder to storm: a ditch and palisade first, then a stone wall and gates")
                if conn is not None and place_id:
                    from db import town_plots
                    from db.generate_on_demand import load_cached_layout
                    lv = town_plots.wall_level(_county_blob(conn, place_id), load_cached_layout(place_id))
                    out.append(("No wall here yet", "A ditch and palisade here now", "A stone wall here now")[
                        max(0, min(2, int(lv)))] + " (the most is a stone wall)")
        elif key == "granary":
            out.append(("Stored food rots half as fast" if ec.GRANARY_ROT_MULT == 0.5 else "Stored food rots slower")
                       + ", in the county's store and the castle barns")
            out.append(f"Grain keeps up to {ec.STORE_CAP_MONTHS_GRANARY:g} months of the county's need before it "
                       f"spoils fast ({ec.STORE_CAP_MONTHS:g} without)")
        elif key == "harbour":
            out.append("Makes the town a working port: merchant cogs call to buy and sell")
            out.append("Lets you commission a cog of your own")
        elif key == "cog":
            from db import cogs
            out.append(f"Your own cog and shipmaster: carries up to {ec.COG_LOTS * ec.LOT_UNITS} loads of the "
                       "county's goods to other ports to trade")
            out.append(f"Her hands and stores cost {cogs.COG_UPKEEP_D}d a week")
        elif key == "toll_house":
            from db import tolls
            rate = tolls.toll_rate("bridge", tolls.county_wealth(_county_blob(conn, county_id))) if (
                conn is not None and county_id) else tolls.KIND_BASE["bridge"]
            out.append(f"Travellers at the crossing pay {rate}d a head (a bridge or ferry takes at most "
                       f"{tolls.KIND_CAP['bridge']}d)")
        if eff.get("lance_men_add"):
            out.append(f"{int(eff['lance_men_add'])} more man in each knight's lance, and the larder spares "
                       f"{int(eff['lance_larder_save'])} days' keep a month for each lance man")
            out.append(f"Room for {mil.BARRACKS_CAP_BONUS} more household knights")
        if eff.get("levy_edge"):
            out.append("The levy fights better" + (" (a large edge)" if eff["levy_edge"] >= 0.5 else " (an edge)"))
        if eff.get("muster_days"):
            out.append(f"The host musters {-int(eff['muster_days'])} days faster")
        if eff.get("march_mult"):
            out.append(f"Hosts march a {'quarter' if eff['march_mult'] == 1.25 else 'good deal'} faster")
        if key in MILITARY_UNREST_WORKS:
            out.append(f"Steadies the shire ({MILITARY_UNREST_STEP} unrest/month, up to {MILITARY_UNREST_CAP}/month)")
        for ck in sorted(mil.COMPANY_KINDS):
            co = mil.COMPANY_KINDS[ck]
            if key in co["needs_work"]:
                out.append(f"You may raise a company of {co['label']} ({co['size']} men, {co['wage']}d a month)")
    except Exception as exc:
        print(f"[works] benefits of {key} at {county_id} unread: {exc}")
    return out


def work_upkeep(key, mode="customary"):
    """(upkeep_d a month, its line): the repairs line month_step charges on every built work at the
    title's repairs policy, plus the stone and timber econ_step takes in kind each week."""
    spec = WORKS.get(key)
    if not spec:
        return 0, ""
    up = int(round(spec["cost_d"] * REPAIRS_RATE.get(mode, REPAIRS_RATE["customary"])))
    kind_l = ("half a load each of stone and timber" if ec.WORK_UPKEEP_STONE == ec.WORK_UPKEEP_TIMBER == 0.5
              else f"{ec.WORK_UPKEEP_STONE:g} stone and {ec.WORK_UPKEEP_TIMBER:g} timber") + " a week from the county's store"
    return up, (f"Upkeep: {up}d a month in repairs, and {kind_l}" if up else f"Upkeep: {kind_l}")


def _resolve_visit_target(conn, place_id, site_id, place_name=""):
    """Return (visit_id, place_name) where visit_id is a verified routable LocationNode id,
    or None for non-LocationNode tokens (e.g. toll_house 'xing:...' crossing tokens)."""
    pname = str(place_name or "")
    if conn is None:
        return None, pname
    for cand in (place_id, site_id):
        if not cand:
            continue
        cs = str(cand)
        if cs.startswith("xing:"):
            continue
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type ORDER BY l.id LIMIT 1",
                   {"id": cs})
        if row and str(row[2] or "") != "County":
            return str(row[0]), (pname or str(row[1] or ""))
    return None, pname


_BUILDING_BENEFIT = {
    "barracks": "-1 unrest/mo, +1 lance man, +1 company slot",
    "walls": "-1 unrest/mo, +15d siege supply, -5 banditry",
    "town_walls": "-1 unrest/mo, +15d town siege supply",
    "stables": "-1 unrest/mo, +25% march speed",
    "armoury": "-1 unrest/mo, +50% levy edge, -7d muster",
    "muster_yard": "-1 unrest/mo, +25% levy edge, +1 company slot",
    "market_charter": f"+{CHARTER_BASE_ADD}d/mo render, x1.5 market dues",
    "granary": "Half food spoilage, 2x store cap",
    "harbour": "Active port for merchant cogs",
    "cog": "Own merchant cog for sea trade",
    "toll_house": "Bridge/ferry tolls (1-4d/traveller)",
}


def county_buildings_view(conn, county_id, econ_st=None, blob=None):
    """All producing & military buildings in `county_id` (both prebuilt and built) with
    display name, category (`industry` | `military` | `civic`), source (`prebuilt` | `built`),
    level, condition, and a concrete monthly benefit summary."""
    if not county_id:
        return []
    from db import econ as _econ
    cblob = blob if isinstance(blob, dict) else (_county_blob(conn, county_id) if conn is not None else {})
    built = works_of(cblob)["built"]
    est = econ_st if isinstance(econ_st, dict) else _get_econ_for_needs(conn)
    c = ((est or {}).get("counties") or {}).get(county_id) if isinstance(est, dict) else None
    c = c if isinstance(c, dict) else {}
    has_sea = bool(c.get("has_sea"))
    rows_out = []
    seen_kinds = set()
    grouped = {}
    for ind in (c.get("industries") or ()):
        if not isinstance(ind, dict):
            continue
        kind = str(ind.get("kind") or "")
        lvl = int(ind.get("level") or 0)
        if kind not in ec.INDUSTRIES or lvl <= 0:
            continue
        ore = str(ind.get("ore") or "")
        gkey = (kind, ore)
        cur = grouped.get(gkey)
        if cur is None:
            grouped[gkey] = {"kind": kind, "ore": ore, "level": lvl, "richness": float(ind.get("richness") or 0.0), "row": ind}
        else:
            cur["level"] += lvl
            cur["richness"] = max(cur["richness"], float(ind.get("richness") or 0.0))
    for (kind, ore), info in sorted(grouped.items()):
        seen_kinds.add(kind)
        spec = ec.INDUSTRIES[kind]
        lvl = info["level"]
        wkey = "mill" if (kind == "mill" and "mill" in built) else (
            "mine_works" if (kind == "mine" and "mine_works" in built) else f"ind:{kind}")
        is_built = wkey in built
        cond = int(built[wkey].get("condition", 100)) if is_built else 100
        cap = ec.industry_cap(kind, has_sea=has_sea)
        if kind == "mine":
            cap = cap * ec.mine_yield_mult(info["row"])
        recipes = spec.get("recipes") or ()
        og = next((g for _ins, outs in recipes for g in outs), "")
        mo_u = max(1, int(round(lvl * cap * 4.0)))
        if og:
            p_d = int(_econ.price_d(est, county_id, og)) if (isinstance(est, dict) and county_id in (est.get("counties") or {})) else int(ec.good_base_d(og) or 0)
            benefit = f"~{mo_u} {ec.good_name(og)}/mo (~{fm.fmt_lsd_compact(int(round(mo_u * p_d)))})"
        else:
            benefit = f"Up to {mo_u}/mo"
        if kind == "mine" and ore in _COIN_ORES:
            benefit += f", +{int(round(MINE_BASE_PER_RICHNESS * info['richness'] * lvl))}d/mo render"
        elif kind == "mill" and "mill" in built:
            benefit += ", +render"
        name = f"{ore.capitalize()} mine" if (kind == "mine" and ore) else spec["name"].capitalize()
        rows_out.append({
            "key": wkey, "name": name, "category": "industry",
            "source": "built" if is_built else "prebuilt",
            "level": lvl, "condition": cond, "benefit": benefit,
        })
    if "mill" not in seen_kinds and conn is not None and _has_mill_structure(conn, county_id):
        rows_out.append({
            "key": "ind:mill", "name": "Mill", "category": "industry",
            "source": "built" if "mill" in built else "prebuilt",
            "level": 1, "condition": int(built["mill"].get("condition", 100)) if "mill" in built else 100,
            "benefit": "Grinds local grain into flour",
        })
        seen_kinds.add("mill")
    for k, entry in sorted(built.items()):
        if k not in WORKS or k.startswith("ind:") or (k == "mill" and "mill" in seen_kinds) or (k == "mine_works" and "mine" in seen_kinds):
            continue
        cond = int(entry.get("condition", 100)) if isinstance(entry, dict) else 100
        cat = "military" if k in MILITARY_UNREST_WORKS else "civic"
        ben = _BUILDING_BENEFIT.get(k) or "; ".join(work_benefits(k, conn, county_id, est)[:1]) or "Active county work"
        if cond <= 0:
            ben = f"Ruined — {ben}"
        elif cond < EFFECT_INTACT_AT:
            ben = f"Worn (50%) — {ben}"
        rows_out.append({
            "key": k, "name": WORKS[k]["name"].capitalize(), "category": cat,
            "source": "built", "level": 1, "condition": cond, "benefit": ben,
        })
    cat_ord = {"military": 0, "civic": 1, "industry": 2}
    rows_out.sort(key=lambda r: (cat_ord.get(r["category"], 9), r["name"]))
    return rows_out


def view(conn, state, title, ctx=None, *, light=False):
    """Per county: the active work (weeks left, stalled), the built works
    (condition) and every catalogue work with whether it can start and why not.
    Pence are ints; the client formats them. `light=True` keeps only `startable`
    startability/cost/weeks (omitting active/built/benefits/upkeep/materials/prospect)."""
    from db import prospect, work_sites
    cids = title.get("county_ids") or _county_ids_of(conn, title["id"])
    holder_v = title.get("holder_cid") or title.get("holder") or _holder_of(conn, title["id"])
    econ_st = (ctx.get("econ")
               if isinstance(ctx, dict) and isinstance(ctx.get("econ"), dict)
               else _get_econ_for_needs(conn, state))
    cdict = getattr(conn, "__dict__", None)
    had_live = isinstance(cdict, dict) and "_sov_econ_live" in cdict
    prev_live = cdict.get("_sov_econ_live") if had_live else None
    if isinstance(cdict, dict) and isinstance(econ_st, dict):
        cdict["_sov_econ_live"] = econ_st
    # what each work DOES and keeps costing (bugs/triaged/20261120-120256-it-would-be-good-to-list-the-
    # benefits-of): the title's own repairs policy and castle wall level, as month_step and add_walls read them
    st_d = state if isinstance(state, dict) else {}
    r_mode = ((st_d.get("policy") or {}).get(title["id"]) or {}).get("repairs", "customary")
    w_now = ((st_d.get("military") or {}).get(title["id"]) or {}).get("walls")
    has_stw = bool((st_d.get("steward") or {}) or (st_d.get("steward_top") or {}))

    def _does(k, cid, pid=None, sid=None, keep=True):
        up_d, up_l = work_upkeep("mine_works" if k == "ind:mine" else k, r_mode) if keep else (0, "")
        return {"benefits": work_benefits(k, conn, cid, econ_st, place_id=pid, site_id=sid,
                                          walls_now=w_now if isinstance(w_now, int) else None),
                "upkeep_d": up_d, "upkeep": up_l}

    try:
        counties = []
        for cid in cids:
            cblob = _county_blob(conn, cid)
            works = works_of(cblob)
            act = works["active"]
            active = None
            if not light and act and act.get("key") in WORKS:
                spec = WORKS[act["key"]]
                a_months = int(act.get("months") or spec["months"])
                a_lord, a_inst = _lord_terms(act, spec)    # the chest shows HIS part (P10)
                a_n = int(act["inst_n"]) if act.get("inst_n") is not None else (
                    1 if int(act.get("paid_half") or 0) > 0 else 0)
                a_weeks = int(act.get("weeks") or spec["weeks"])
                a_rem = a_lord - int(act["paid_half"])
                due_d = int(act.get("due_d") or 0)
                # what the NEXT payment is, so no monthly instalment surprises the lord:
                # an owed one, else the next month's instalment, else the final week's remainder
                next_d = due_d or (min(a_inst, a_rem) if a_n < a_months - 1 else a_rem)
                if any(k in act for k in ("where_text", "site_id", "place_id")):
                    a_wt, a_sid, a_pid = str(act.get("where_text") or ""), act.get("site_id"), act.get("place_id")
                    a_pname, a_slot = str(act.get("place_name") or ""), act.get("slot_index")
                else:
                    w_a = work_sites.resolve(conn, state, cid, act["key"], lord_cid=holder_v,
                                             slot=(act["key"] == "town_walls"))
                    a_wt = w_a["where_text"] if w_a["ok"] else ""
                    a_sid = w_a["site_id"] if w_a["ok"] else None
                    a_pid = w_a["place_id"] if w_a["ok"] else None
                    a_pname = str(w_a.get("place_name") or "") if w_a["ok"] else ""
                    a_slot = w_a.get("slot_index") if w_a["ok"] else None
                a_visit, a_pname = _resolve_visit_target(conn, a_pid, a_sid, a_pname)
                active = {"key": act["key"], "name": spec["name"],
                          "weeks": a_weeks,
                          "weeks_done": int(act["weeks_done"]),
                          "weeks_left": max(0, a_weeks - int(act["weeks_done"])),
                          "stalled": int(act.get("stalled") or 0),
                          "cost_d": spec["cost_d"],
                          "paid_d": int(act["paid_half"]),
                          "remaining_d": a_rem,
                          "months": a_months, "inst_d": a_inst, "inst_n": a_n,
                          "due_d": due_d, "next_d": max(0, int(next_d)),
                          "next_on": ("owed" if due_d else
                                      "month" if a_n < a_months - 1 else "finish"),
                          "corvee": spec["corvee"],
                          "where_text": a_wt, "site_id": a_sid, "place_id": a_pid,
                          "place_name": a_pname, "visit_id": a_visit,
                          "slot_index": (int(a_slot) if a_slot is not None else None),
                          **_does(act["key"], cid, a_pid, a_sid, keep=("mine_works" if act["key"] == "ind:mine" else act["key"]) not in works["built"])}
                if act.get("paid_by"):
                    active.update({k: act[k] for k in ("paid_by", "lord_cost_d", "burgess_cost_d",
                                                       "town_gathered_d", "town_borrowed_d",
                                                       "town_creditor_cid") if k in act})
                if act.get("lacks") is not None:
                    active["lacks"] = list(act.get("lacks") or [])
                if act.get("mat_wait") is not None:
                    active["mat_wait"] = int(act.get("mat_wait") or 0)
                active["build_stage"] = build_stage_of(act)
                if act.get("frost_slow"):
                    active["frost_slow"] = True
                if act.get("no_worker"):
                    active["no_worker"] = True
            built = ([] if light else
                     [{"key": k, "name": WORKS[k]["name"],
                       "condition": int(v.get("condition", 100)),
                       "effect_intact": int(v.get("condition", 100)) >= EFFECT_INTACT_AT,
                       **_does(k, cid, v.get("place_id") if isinstance(v, dict) else None,
                               v.get("site_id") if isinstance(v, dict) else None)}
                      for k, v in sorted(works["built"].items()) if k in WORKS])
            startable = {}
            _pay_box, _have_box = [], []

            def _get_payers(c=cid):
                if not _pay_box:
                    _pay_box.append(_payers(conn, holder_v, title["id"], c) if conn is not None else (None, None))
                return _pay_box[0]

            def _have(c=cid):
                if not _have_box:
                    _have_box.append(_have_gold(conn, holder_v, title, c, payers=_get_payers(c)))
                return _have_box[0]

            # S3/S5: what a work would take under THIS lord's steward now (the player sees the
            # shorter weeks and smaller materials before he commits; a work begun keeps its own)
            eff_v = _eff_skill(conn, state, holder_v, title["id"], cid,
                               top=_get_payers(cid)[1]) if has_stw else 0
            for key, spec in WORKS.items():
                slot_k = key == "town_walls"
                ok, reason, w_res = _eval_start(
                    conn, state, title, cid, key, works,
                    lord_cid=holder_v, have_fn=_have, slot=slot_k)
                if reason in LAND_REASONS:
                    continue
                if reason == "already_active":
                    is_ext = key in work_sites.EXTRACTIVE_KEYS
                    if not (key in works["built"] and not key.startswith("ind:") and not is_ext
                            and not work_sites.per_place(key)):
                        land_why = needs_for(conn, state, cid, key, holder_v)
                        if land_why in LAND_REASONS:
                            continue
                        if land_why is None:
                            w_res = work_sites.resolve(conn, state, cid, key, lord_cid=holder_v, slot=slot_k)
                            if (not (key in works["built"] and not key.startswith("ind:") and not work_sites.per_place(key))
                                    and not w_res["ok"] and (w_res["reason"] or "no_site") in LAND_REASONS):
                                continue
                if not light and w_res is None and (ok or reason in ("short_coin", "needs_licence")):
                    w_res = work_sites.resolve(conn, state, cid, key, lord_cid=holder_v, slot=slot_k)
                w_ok = bool(w_res and w_res["ok"] and not (
                    key in works["built"] and not key.startswith("ind:") and not work_sites.per_place(key)
                    and w_res["deepen"]))
                # half_d is what is paid NOW, the first instalment: the old name stays for the
                # client (the whole cost for a work of under a month); months / inst_d say how
                # the rest falls due.
                entry = {"name": spec["name"], "cost_d": spec["cost_d"],
                         "half_d": spec["inst_d"], "first_d": spec["inst_d"],
                         "months": spec["months"], "inst_d": spec["inst_d"],
                         "weeks": work_weeks_for(spec, eff_v), "weeks_base": spec["weeks"],
                         "corvee": spec["corvee"],
                         "ok": ok, "reason": reason,
                         "where_text": w_res["where_text"] if w_ok else "",
                         "site_id": w_res["site_id"] if w_ok else None,
                         "place_id": w_res["place_id"] if w_ok else None}
                if not light:
                    entry["materials"] = work_materials_for(key, eff_v)
                    # a second of a work already built adds no upkeep: month_step charges per key
                    entry.update(_does(key, cid, w_res["place_id"] if w_ok else None,
                                       w_res["site_id"] if w_ok else None,
                                       keep=("mine_works" if key == "ind:mine" else key) not in works["built"]))
                startable[key] = entry
            counties.append({"county_id": cid, "name": "" if light else _county_name(conn, cid),
                             "active": active, "built": built,
                             "buildings": [] if light else county_buildings_view(conn, cid, econ_st=econ_st, blob=cblob),
                             "startable": startable,
                             "prospect": None if light else prospect.view_of(conn, state, holder_v, cid)})
        return {"title_id": title["id"], "counties": counties}
    finally:
        if isinstance(cdict, dict):
            if had_live:
                cdict["_sov_econ_live"] = prev_live
            else:
                cdict.pop("_sov_econ_live", None)


def _work_need_score(econ_st, cid, key):
    """Score a work `key` in `cid` by economy need (`econ.wanted_goods` that an
    industry kind would make, inputs present, industry missing or saturated,
    and input goods piling up in the county store)."""
    if not isinstance(econ_st, dict):
        return 0.0
    from db import econ
    kind = None
    if str(key).startswith("ind:"):
        kind = str(key).split(":", 1)[1]
    elif key == "mill":
        kind = "mill"
    elif key == "mine_works":
        kind = "mine"
    if not kind or kind not in ec.INDUSTRIES:
        return 0.0
    c = (econ_st.get("counties") or {}).get(cid)
    if not isinstance(c, dict) or not _ind_saturated(econ_st, cid, kind):
        return 0.0
    inds = [i for i in (c.get("industries") or []) if i.get("kind") == kind]
    total_lvl = sum(int(i.get("level") or 0) for i in inds)
    spec = ec.INDUSTRIES[kind]
    cap = float(spec.get("cap") or 1)
    stock = c.get("stock") or {}
    wanted = set(econ.wanted_goods(econ_st, cid))
    surplus = set(econ.surplus_goods(econ_st, cid))
    best_sc = 0.0
    for inputs, outputs in (spec.get("recipes") or ()):
        if inputs and not all(float(stock.get(g, 0.0) or 0.0) >= float(amt)
                              for g, amt in inputs.items()):
            continue
        want_outs = [og for og in outputs if og in wanted]
        piled_ins = [
            g for g, amt in inputs.items()
            if g in surplus or float(stock.get(g, 0.0) or 0.0) >= max(
                20.0, max(1, total_lvl) * cap * float(amt) * 2.0)
        ]
        if not want_outs and not piled_ins:
            continue
        sc = 0.0
        for og in want_outs:
            tgt = max(1.0, float(econ.target_of(econ_st, cid, og)))
            shortage = max(0.0, 1.0 - float(stock.get(og, 0.0) or 0.0) / tgt)
            sc += 100.0 + shortage * 50.0
        for ig in piled_ins:
            sc += 250.0 + min(250.0, float(stock.get(ig, 0.0) or 0.0))
        if total_lvl == 0:
            sc += 150.0
        if str(key).startswith("ind:"):
            sc += 25.0
        best_sc = max(best_sc, sc)
    return best_sc


def monthly_return_d(econ_st, cid, key, villages=0, hidden=()):
    """What a work would bring its lord in pence a month, for the NPC ruler's payback rank
    (scarcity v2.4): the render a mill or a mine adds (render_adders' own terms), the lord's
    share of the new output (RETURN_BAND_OUTPUT_PCT) that the county's sales bring the title,
    at the county's present prices (so a scarce good pays more and a glutted one next to nothing),
    a flat guess for a harbour, and a granary's food security where the county is in want. 0 for a work that returns coin by
    no road (the war works). Pure on the econ dict."""
    if not isinstance(econ_st, dict):
        return 0.0
    from db import econ
    ret = 0.0
    kind = None
    if str(key).startswith("ind:"):
        kind = str(key).split(":", 1)[1]
    elif key == "mill":
        kind = "mill"
        ret += eff_mill_per_village() * int(villages or 0)
    elif key == "mine_works":
        kind = "mine"
    elif key == "market_charter":
        return float(CHARTER_BASE_ADD)
    elif key == "harbour":
        return float(HARBOUR_RETURN_D)
    elif key == "granary":
        band = econ.band_of(econ_st, cid)
        return float(GRANARY_RETURN_D.get(band, 0))
    if kind and kind in ec.INDUSTRIES:
        spec = ec.INDUSTRIES[kind]
        cap = float(spec.get("cap") or 1)
        pct = RETURN_BAND_OUTPUT_PCT
        best = 0.0
        for _inputs, outputs in (spec.get("recipes") or ()):
            val = 0.0
            for og, amt in outputs.items():
                val += cap * float(amt) * float(econ.price_d(econ_st, cid, og)) * WEEKS_PER_MONTH
            best = max(best, val)
        ret += best * pct
        if kind == "mine":
            row = _next_mine_row(econ_st, cid, skip=hidden)      # H7: no hidden seam he does not know
            if row is not None and str(row.get("ore") or "") in _COIN_ORES:
                ret += round(MINE_BASE_PER_RICHNESS * float(row.get("richness") or 0.0))
    return ret


def eff_mill_per_village():
    """The mill work's render term per village, pence a month."""
    return MILL_VILLAGE_SHARE * fm.RENDER_VILLAGE_M


def _steward_stw(conn, state, tid, ctx):
    snap = (ctx or {}).get("steward") or ((state.get("steward") or {}).get(tid) or {})
    if isinstance(snap, dict) and snap.get("stw") is not None and not snap.get("cid"):
        return max(0, min(20, int(snap["stw"])))
    cid = snap.get("cid") if isinstance(snap, dict) else ""
    if cid and conn is not None:
        try:
            from db import finance_engine as fe
            db_stw = fe.stewardship_of(conn, cid)
            if isinstance(snap, dict) and snap.get("stw") is not None and int(snap["stw"]) != db_stw:
                return max(0, min(20, int(snap["stw"])))
            return max(0, min(20, int(db_stw)))
        except Exception:
            pass
    if isinstance(snap, dict) and snap.get("stw") is not None:
        return max(0, min(20, int(snap["stw"])))
    return 12


def officer_goal(state, title, ctx, conn):
    """The steward's pick (started by finance_sweep under works_auto "pick",
    else his standing ask): ranks startable works whose FULL cost the treasury
    holds beyond three months' estimated expenses by economy NEED
    (econ.wanted_goods that an industry kind would make, inputs present,
    industry missing or saturated), with a stewardship-dependent chance to pick
    the cheapest instead."""
    ctx = ctx or {}
    treasury = int(ctx.get("treasury_start", title.get("gold", 0)) or 0)
    spare = treasury - AUTO_RESERVE_MONTHS * int(ctx.get("expenses_est") or 0)
    econ_st = ctx.get("econ") if isinstance(ctx.get("econ"), dict) else _get_econ_for_needs(conn, state)
    cdict = getattr(conn, "__dict__", None)
    had_live = isinstance(cdict, dict) and "_sov_econ_live" in cdict
    prev_live = cdict.get("_sov_econ_live") if had_live else None
    had_ctx_econ = isinstance(cdict, dict) and "_sov_last_ctx_econ" in cdict
    prev_ctx_econ = cdict.get("_sov_last_ctx_econ") if had_ctx_econ else None
    if isinstance(cdict, dict) and isinstance(econ_st, dict):
        cdict["_sov_econ_live"] = econ_st
        if isinstance(ctx.get("econ"), dict):
            cdict["_sov_last_ctx_econ"] = ctx["econ"]
    try:
        cheapest = None
        best_need = None
        for cid in sorted(ctx.get("county_ids") or []):
            seeded_cid = _is_seeded_county(econ_st, cid)
            for key in sorted(WORKS):
                if key == "granary" and not seeded_cid:
                    continue
                spec = WORKS[key]
                if spec["cost_d"] > spare:
                    continue
                ok, _reason = can_start(conn, state, title, cid, key)
                if not ok:
                    continue
                cheap_cand = (spec["cost_d"], key, cid)
                if cheapest is None or cheap_cand < cheapest:
                    cheapest = cheap_cand
                if isinstance(econ_st, dict):
                    nscore = _work_need_score(econ_st, cid, key)
                    if nscore > 0:
                        need_cand = (-nscore, spec["cost_d"], key, cid)
                        if best_need is None or need_cand < best_need:
                            best_need = need_cand
    finally:
        if isinstance(cdict, dict):
            if had_live:
                cdict["_sov_econ_live"] = prev_live
            else:
                cdict.pop("_sov_econ_live", None)
            if had_ctx_econ:
                cdict["_sov_last_ctx_econ"] = prev_ctx_econ
            else:
                cdict.pop("_sov_last_ctx_econ", None)

    if cheapest is None:
        return None
    if best_need is not None:
        stw = _steward_stw(conn, state, title["id"], ctx)
        cheap_prob = 0.0 if stw >= 8 else (20.0 - float(stw)) / 24.0
        roll_key = (f"works_goal|{title.get('id', '')}|{ctx.get('day_ord', 0)}|"
                    f"{ctx.get('year', 0)}|{ctx.get('month', 0)}|{ctx.get('seed', '')}")
        if cheap_prob <= 0.0 or _h01(roll_key) >= cheap_prob:
            return {"kind": "start_work",
                    "args": {"title_id": title["id"], "county_id": best_need[3],
                             "key": best_need[2]}}
    return {"kind": "start_work",
            "args": {"title_id": title["id"], "county_id": cheapest[2],
                     "key": cheapest[1]}}
