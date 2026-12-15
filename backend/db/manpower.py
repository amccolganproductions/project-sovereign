"""Military options, module A — the people of a county (db/manpower.py).

The ONE door for a county's manpower. The state is the JSON column
GameState.manpower_state (one writer, no county-blob race), read-modify-write
per call, the war_state / finance_state pattern:

    {"counties": {county_loc_id: people}, "last_week": int, "last_month": "YYYY-MM"}
    people = {total (= working adults + children), cap (the land's carrying capacity, display
              only), jobs{fields,crafts,trade,arms} (the WORKING ADULTS),
              cohorts [14 yearly child counts, age 0..13], birth_rem / child_death_rem /
              adult_death_rem / flight_rem / settle_rem (fractional carries), cohort_year,
              target{...} (PERCENT, always summing to 100), companies: [],
              last_month}

TitleNode.military_strength stays a FACADE the weekly sweep recomputes
(levy pool minus banners away with an active host), so every war-engine READ
is unchanged. Only the DEAD leave the people (record_losses); the muster's own
deduction and demobilize's restore are the war engine's.

Terrain factor: the county blob carries has_river / has_sea / has_mountain
(poi_generator.py:2685), so river or sea gives +15 %, mountain -20 %; a blob
without the keys gets 1.0.

Randomness: none is needed; h01 is here only for the codebase's keyed
discipline. No wall clock is ever read.
"""
import json
import math
import zlib

from db import schema as _schema
from db import pass_memo as _pass_memo

VILLAGE_PEOPLE, TOWN_PEOPLE, CITY_PEOPLE = 80, 600, 1800
CAP_FACTOR = 1.25     # legacy cap = total x this; now only the fallback when no arable is known
# Arable land (scarcity v2.1, F01): each county gets a fixed number of field hands the land
# can use at full yield; hands above it yield a quarter. `cap` is what that land feeds.
ARABLE_SHARE = 0.60   # share of the seed people who work the fields (= the default fields target)
LAND_MULT_PLAINS, LAND_MULT_RIVER, LAND_MULT_MOUNTAIN = 1.25, 1.10, 0.85
SACKS_PER_FIELD_HAND = 20.0   # = econ_catalog.HARVEST_SACKS_PER_WORKER (kept literal: no import cycle)
GRAIN_PD_PER_SACK = 25.0      # food person-days a sack of grain feeds
NEED_PD_PER_YEAR = 182.5      # 0.5 person-days a soul a day
POOLS = ("fields", "crafts", "trade", "arms")
DEFAULT_TARGET = {"fields": 60, "crafts": 20, "trade": 10, "arms": 10}
DRIFT_RATE = 0.05
# Demography (F5): children are counted apart from the working adults. All rates are ANNUAL,
# applied a twelfth a month with fractional carries, and sim-tuned.
COHORT_YEARS = 14             # a child works after 14 Januaries (cohorts = counts at age 0..13)
CHILD_FOOD_SHARE = 0.6        # a child eats this share of an adult's board (S2, sim-tuned)
CHILD_HAND_FROM = 7           # from this age a child helps in the fields (econ_step.week_step)
CHILD_FIELD_HAND = 0.5        # ... as half a hand (10-28 county harness: decliners 12 -> 3 of 99)
CHILD_SHARE_SEED = 0.6        # children = adults x this (~37% of people under 14, a medieval age structure; user 10-28, was 0.4)
BIRTH_RATE = {"plenty": 0.040, "enough": 0.035, "lean": 0.025, "dearth": 0.015, "famine": 0.005}
LAND_BIRTH_BONUS = 0.03       # extra births a year x the unworked share of the arable, enough/plenty only: empty land refills faster after wars (user 10-28, was 0.015)
COMFORT_BIRTH_BONUS = 0.005   # extra births a year while the comforts are met (enough/plenty only)
DEATH_ADULT = 0.0235          # ordinary deaths a year among working adults (sim-tuned: enough ~ +0.5%/yr)
DEATH_CHILD = 0.008           # ordinary deaths a year among children
HUNGER_DEATH = {"lean": 0.0, "dearth": 0.03, "famine": 0.12}   # extra deaths a year by band
HUNGER_CHILD_X, HUNGER_ADULT_X = 1.6, 0.8   # hunger falls hardest on the children (the old sit in the adults)
# infants die most: weights over ages 0..13 average exactly 1.0 (2.0 + 4 x 1.2 + 9 x 0.8 = 14)
CHILD_AGE_WEIGHT = tuple([2.0] + [1.2] * 4 + [0.8] * 9)
FLIGHT_RATE = {"dearth": 0.003, "famine": 0.010}   # of a hungry county's people a month who walk to a fed neighbour
SETTLE_RATE = 0.05            # of a fed county's unworked arable a month that settlers take up (S4, sim-tuned)
MIGRATE_MIN_WEEKS = 12.0      # a destination's food surplus is reckoned over at least this many weeks
HOUSEHOLD_KNIGHT_BANNERS = 10
LANCE_REF = 7.0               # typical lance (seasoned knight + 3 men + squire)
HOUSEHOLD_PEOPLE_SHARE = 0.02
REALM_TIERS = ("Duke", "King", "Emperor")
# Standing household retinue banners for higher-tier lieges (funded by feudal dues).
# Erodes gradually as monthly wages go unpaid (0, 1, 2, 3+ missed wage months) rather
# than vanishing the instant coffers touch 0d.
TIER_RETINUE_BANNERS = {
    "Duke": 140,
    "King": 320,
    "Emperor": 560,
}
TIER_RETINUE_EROSION = (1.0, 0.70, 0.35, 0.0)
MATERIAL_ARREARS_ROW_MIN_D = 15
MATERIAL_ARREARS_TOTAL_MIN_D = 60
_TIER_RANK = {"Baron": 0, "Count": 1, "Duke": 2, "King": 3, "Emperor": 4}

_ready = {"done": False}


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_manpower"):
        return
    try:
        _schema.ensure_migrations(conn)
    except Exception:
        pass
    _ready["done"] = True
    conn.__dict__["_sov_ddl_manpower"] = True


def load_state(conn):
    ensure_schema(conn)
    row = _one(conn, "MATCH (g:GameState) RETURN g.manpower_state")
    st = {}
    if row and row[0]:
        try:
            st = json.loads(row[0])
        except Exception:
            st = {}
    if not isinstance(st, dict):
        st = {}
    st.setdefault("counties", {})
    st.setdefault("last_week", -1)
    st.setdefault("last_month", "")
    return st


def save_state(conn, state):
    clean = dict(state)
    if isinstance(clean.get("counties"), dict):
        clean["counties"] = {
            cid: {k: v for k, v in p.items() if not str(k).startswith("_")}
            if isinstance(p, dict) else p
            for cid, p in clean["counties"].items()
        }
    conn.execute("MATCH (g:GameState) SET g.manpower_state = $s",
                 {"s": json.dumps(clean)})


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------

def county_of_title(conn, title_id):
    """A Count title's county; for a realm title (Duke/King/Emperor) its SEAT
    county (see realm_seat_county). Realm capitals are Duchy/Kingdom nodes,
    which hold no people, so the plain CAPITAL_LOCATION county read is None."""
    r = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                   "(l:LocationNode) WHERE l.type = 'County' RETURN l.id",
             {"t": title_id})
    if r:
        return r[0]
    return realm_seat_county(conn, title_id)


def realm_seat_county(conn, title_id):
    """The seat county of a realm title whose CAPITAL_LOCATION is a Duchy or
    Kingdom node: the county (CONTAINS, up to two levels -- LOCATED_IN does
    not nest, CONTAINS does) of the capital that the holder also holds as a
    Count title if any, else the capital's first county by id."""
    return realm_seat_counties(conn, [title_id]).get(title_id)


_SEAT_DEPS = r"CAPITAL_LOCATION|CONTAINS|HOLDS_TITLE|home_id|\btype\b|\btier\b|\broles\b"


@_pass_memo.snapshot("titles.cap_locs", r"CAPITAL_LOCATION|\btier\b|LocationNode|\btype\b")
def _cap_locs_all(conn):
    return tuple(_rows(
        conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
              "RETURN t.id, t.tier, l.id, l.type ORDER BY t.id, l.id"))


def _build_realm_seats(conn, tree):
    parents_of, children_of, type_of = tree
    cont, count_county = {}, {}
    cap_rows = _cap_locs_all(conn)
    if cap_rows is None:
        cap_rows = _rows(
            conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) RETURN t.id, t.tier, l.id, l.type")
    for tid, tier, lid, ltype in cap_rows:
        if not tid or not lid:
            continue
        if tier == "Count" and ltype == "County":
            count_county.setdefault(tid, set()).add(lid)
        if ltype != "County":
            cs = {x for c1 in children_of.get(lid, ())
                  for x in ((c1,) + children_of.get(c1, ())) if type_of.get(x) == "County"}
            if cs:
                cont.setdefault(tid, set()).update(cs)
    if not cont:
        return {}
    cont = {tid: sorted(cs) for tid, cs in cont.items()}
    held, home, player, by_h = {}, {}, set(), {}
    for hid, tid, hid_home, roles in _rows(
            conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) RETURN h.id, t.id, h.home_id, h.roles"):
        if hid and tid:
            by_h.setdefault(hid, ([], hid_home or "", "Player" in (roles or ())))[0].append(tid)
    for tids, hid_home, is_pl in by_h.values():
        my_c = {k for ct in tids for k in count_county.get(ct, ())}
        if is_pl:
            player.update(my_c)
        hc = ({x for p1 in parents_of.get(hid_home, ())
               for x in ((p1,) + parents_of.get(p1, ())) if type_of.get(x) == "County"} if hid_home else set())
        for tid in tids:
            if tid in cont:
                held.setdefault(tid, set()).update(my_c)
                home.setdefault(tid, set()).update(hc)
    return {tid: ([c for c in cs if c in held.get(tid, ())]
                  or [c for c in cs if c in home.get(tid, ())]
                  or [c for c in cs if c not in player] or cs)[0]
            for tid, cs in cont.items()}


@_pass_memo.snapshot("manpower.realm_seat_all", _SEAT_DEPS)
def _realm_seat_all(conn):
    from db import word
    tree = word.loc_tree(conn)
    return _build_realm_seats(conn, tree) if tree is not None else None


@_pass_memo.snapshot("titles.capital_fort_map", _SEAT_DEPS)
def capital_fort_map(conn):
    """{title_id: (fort_or_None, cap_id, cap_type)} for all titles with CAPITAL_LOCATION."""
    from db import word
    tree = word.loc_tree(conn)
    if tree is None:
        return None
    _p, children_of, type_of = tree
    caps = {}
    cap_rows = _cap_locs_all(conn)
    if cap_rows is not None:
        for tid, _tier, cid, ctype in cap_rows:
            if tid and cid:
                caps.setdefault(tid, []).append((cid, ctype or ""))
    else:
        for tid, cid, ctype in _rows(
                conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(cap:LocationNode) RETURN t.id, cap.id, cap.type ORDER BY t.id, cap.id"):
            if tid and cid:
                caps.setdefault(tid, []).append((cid, ctype or ""))
    seats = _realm_seat_all(conn) or {}
    fu = lambda nid: [x for x in children_of.get(nid, ()) if type_of.get(x) == "Fortification"]
    out = {}
    for tid, clist in caps.items():
        cap_id, cap_type = clist[0]
        df = [c for c, ct in clist if ct == "Fortification"]
        cf = [] if df else [f for c, _ in clist for f in fu(c)]
        if df or cf:
            out[tid] = (df[0] if df else min(cf), cap_id, cap_type)
            continue
        fort = None
        if cap_type != "County":
            sf = fu(seats[tid]) if tid in seats else []
            c2 = [] if sf else [f for c in children_of.get(cap_id, ()) for f in fu(c)]
            c3 = [] if (sf or c2) else [f for d in children_of.get(cap_id, ()) for c in children_of.get(d, ()) for f in fu(c)]
            fort = sf[0] if sf else (min(c2) if c2 else (min(c3) if c3 else None))
        out[tid] = (fort, cap_id, cap_type)
    return out


def _two_hop_counties(conn, seed_tids, up=False):
    pat = ("(c:LocationNode)-[:CONTAINS]->(l:LocationNode)" if up
           else "(l:LocationNode)-[:CONTAINS]->(c:LocationNode)")
    out, mid = {}, {}
    for lid, cid, ctype in _rows(conn, f"MATCH {pat} WHERE l.id IN $ids RETURN l.id, c.id, c.type", {"ids": sorted(seed_tids)}):
        if lid and cid:
            if ctype == "County":
                for tid in seed_tids[lid]: out.setdefault(tid, set()).add(cid)
            mid.setdefault(cid, set()).update(seed_tids[lid])
    if mid:
        for m, cid in _rows(conn, f"MATCH {pat} WHERE l.id IN $ids AND c.type = 'County' RETURN l.id, c.id", {"ids": sorted(mid)}):
            if m and cid:
                for tid in mid[m]: out.setdefault(tid, set()).add(cid)
    return out


def _realm_seat_subset(conn, ids):
    """Fast $ids-filtered fallback when pass_memo is inactive (fixed 1-2 hop queries, no full scan)."""
    caps = {}
    for tid, lid in _rows(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                                "WHERE t.id IN $ids AND coalesce(l.type, '') <> 'County' RETURN t.id, l.id", {"ids": ids}):
        if tid and lid: caps.setdefault(lid, set()).add(tid)
    cont = {tid: sorted(cs) for tid, cs in _two_hop_counties(conn, caps).items()} if caps else {}
    if not cont:
        return {}
    h_tids, home_tids = {}, {}
    for tid, hid, hhome in _rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                       "WHERE t.id IN $tids RETURN t.id, h.id, h.home_id", {"tids": sorted(cont)}):
        if tid and hid:
            h_tids.setdefault(hid, set()).add(tid)
            if hhome: home_tids.setdefault(hhome, set()).add(tid)
    held = {}
    if h_tids:
        for hid, cid in _rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(ct:TitleNode)-[:CAPITAL_LOCATION]->"
                                    "(k:LocationNode) WHERE h.id IN $hids AND ct.tier = 'Count' AND k.type = 'County' "
                                    "RETURN h.id, k.id", {"hids": sorted(h_tids)}):
            if hid and cid:
                for tid in h_tids[hid]: held.setdefault(tid, set()).add(cid)
    out = {tid: mine[0] for tid, cs in cont.items() for mine in ([c for c in cs if c in held.get(tid, ())],) if mine}
    need = {tid for tid in cont if tid not in out}
    if not need:
        return out
    need_homes = {hm: tids & need for hm, tids in home_tids.items() if tids & need}
    home = _two_hop_counties(conn, need_homes, up=True) if need_homes else {}
    for tid in list(need):
        lives = [c for c in cont[tid] if c in home.get(tid, ())]
        if lives: out[tid] = lives[0]; need.discard(tid)
    if not need:
        return out
    player = {r[0] for r in _rows(conn, "MATCH (p:Character)-[:HOLDS_TITLE]->(ct:TitleNode)-[:CAPITAL_LOCATION]->"
                                        "(k:LocationNode) WHERE 'Player' IN p.roles AND ct.tier = 'Count' "
                                        "AND k.type = 'County' RETURN k.id") if r[0]}
    for tid in need:
        out[tid] = ([c for c in cont[tid] if c not in player] or cont[tid])[0]
    return out


def realm_seat_counties(conn, title_ids):
    """{realm title id: seat county id} for many titles."""
    ids = [t for t in title_ids if t]
    if not ids:
        return {}
    m = _realm_seat_all(conn)
    if m is not None:
        return {t: m[t] for t in ids if t in m}
    return _realm_seat_subset(conn, list(dict.fromkeys(ids)))


def title_of_county(conn, county_id):
    rs = _rows(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->"
                     "(l:LocationNode {id: $c}) WHERE t.tier = 'Count' "
                     "RETURN t.id ORDER BY t.id", {"c": county_id})
    return rs[0][0] if rs else None


# ---------------------------------------------------------------------------
# The people
# ---------------------------------------------------------------------------

def _norm_target(t):
    """A target of four non-negative numbers, scaled to sum exactly 100."""
    vals = {p: max(0.0, min(100.0, float(t.get(p, 0) or 0))) for p in POOLS}
    s = sum(vals.values())
    if s <= 0:
        return dict(DEFAULT_TARGET)
    out = {p: int(round(vals[p] * 100.0 / s)) for p in POOLS}
    diff = 100 - sum(out.values())
    if diff:  # the rounding remainder lands on the largest pool
        big = max(POOLS, key=lambda p: (out[p], p))
        out[big] += diff
    return out


def _split_by_target(total, target):
    jobs = {p: int(total * target[p] / 100) for p in POOLS}
    rem = total - sum(jobs.values())
    for p in sorted(POOLS, key=lambda q: (-target[q], q)):
        if rem <= 0:
            break
        jobs[p] += 1
        rem -= 1
    return jobs


def _terrain_factor(blob):
    f = 1.0
    if blob.get("has_river") or blob.get("has_sea"):
        f += 0.15
    if blob.get("has_mountain"):
        f -= 0.20
    return f


def land_mult(cblob, settlement_blobs=()):
    """Arable land multiplier of a county (scarcity v2.1): plains 1.25, else river 1.10,
    else mountain 0.85, else 1.0. `has_plains` lives on the settlement blobs; the county
    blob carries has_river / has_mountain."""
    cb = cblob if isinstance(cblob, dict) else {}
    if any(isinstance(b, dict) and b.get("has_plains") for b in (settlement_blobs or ()))             or cb.get("has_plains"):
        return LAND_MULT_PLAINS
    if cb.get("has_river"):
        return LAND_MULT_RIVER
    if cb.get("has_mountain"):
        return LAND_MULT_MOUNTAIN
    return 1.0


def arable_for(total, mult=1.0):
    """Field hands the county's land works at full yield: round(total x 0.60 x land_mult)."""
    return int(round(max(0, int(total or 0)) * ARABLE_SHARE * float(mult)))


def cap_for_arable(arable):
    """The people the arable feeds: arable x sacks x 25 pd / 182.5 pd a soul a year."""
    return int(round(float(arable) * SACKS_PER_FIELD_HAND * GRAIN_PD_PER_SACK / NEED_PD_PER_YEAR))


def _county_terrain(conn, county_id):
    """(total people from the settlements, land multiplier) - one read of the county blob
    and its settlements."""
    row = _one(conn, "MATCH (c:LocationNode {id: $i}) RETURN c.blob", {"i": county_id})
    try:
        cblob = json.loads(row[0]) if row and row[0] else {}
    except Exception:
        cblob = {}
    base = 0
    sblobs = []
    for sid, typ, sb in _rows(
            conn, "MATCH (c:LocationNode {id: $i})-[:CONTAINS]->(s:LocationNode) "
                  "WHERE s.type IN ['Settlement','Village'] "
                  "RETURN s.id, s.type, s.blob ORDER BY s.id", {"i": county_id}):
        try:
            sbd = json.loads(sb) if sb else {}
        except Exception:
            sbd = {}
        sblobs.append(sbd if isinstance(sbd, dict) else {})
        if typ == "Village":
            base += VILLAGE_PEOPLE
            continue
        base += CITY_PEOPLE if sblobs[-1].get("kind") == "City" else TOWN_PEOPLE
    return (int(round(base * _terrain_factor(cblob))), land_mult(cblob, sblobs))


def _compute_total(conn, county_id):
    return _county_terrain(conn, county_id)[0]


def _land_mult_of(conn, county_id):
    """The county's land multiplier, read once per connection (it never changes)."""
    if conn is None:
        return 1.0
    cache = conn.__dict__.setdefault("_sov_land_mult", {})
    if county_id not in cache:
        try:
            cache[county_id] = _county_terrain(conn, county_id)[1]
        except Exception:
            return 1.0
    return cache[county_id]


def ensure_arable(conn, p, county_id):
    """The county's arable_fields, set lazily on first touch of an already-booted world from
    its CURRENT total (and `cap` re-based on it, the existing growth code reading cap as ever).
    Returns the arable count; a people record without a total yields 0."""
    if not isinstance(p, dict):
        return 0
    a = p.get("arable_fields")
    if a is not None:
        return int(a)
    ad = adults_of(p) or int(p.get("total") or 0)   # arable is sized for the working adults
    a = arable_for(ad, _land_mult_of(conn, county_id))
    p["arable_fields"] = a
    p["cap"] = max(ad, cap_for_arable(a))   # never below the people already there
    return a


def ensure_people(conn, state, county_id):
    """The county's people, computed from its settlements if absent."""
    counties = state.setdefault("counties", {})
    p = counties.get(county_id)
    if p:
        if p.get("arable_fields") is None:      # an old world: set it on first touch
            ensure_arable(conn, p, county_id)
        else:
            # OI-2172: re-base stored cap when SACKS_PER_FIELD_HAND increased (14 -> 20)
            want_cap = max(adults_of(p), cap_for_arable(p["arable_fields"]))
            if int(p.get("cap") or 0) < want_cap:
                p["cap"] = want_cap
        if p.get("cohorts") is None:            # an old world: children on top of the adults (F5)
            ensure_cohorts(p)
        return p
    total, mult = _county_terrain(conn, county_id)
    target = dict(DEFAULT_TARGET)
    arable = arable_for(total, mult)
    p = {"total": total, "cap": max(total, cap_for_arable(arable)), "arable_fields": arable,
         "jobs": _split_by_target(total, target), "target": target,
         "companies": [], "last_month": ""}
    ensure_cohorts(p)
    counties[county_id] = p
    return p


# ---------------------------------------------------------------------------
# Children (F5): `jobs` is the split of WORKING ADULTS, `cohorts` the yearly counts of the
# children (age 0..13), and total = adults + children through ONE helper (sync_total).
# ---------------------------------------------------------------------------

_CARRY_KEYS = ("birth_rem", "child_death_rem", "adult_death_rem", "flight_rem", "settle_rem")


def adults_of(p):
    """Working adults: the four pools."""
    jobs = p.get("jobs") or {}
    return sum(max(0, int(jobs.get(q, 0) or 0)) for q in POOLS)


def children_of(p):
    return sum(max(0, int(c or 0)) for c in (p.get("cohorts") or ()))


def sync_total(p):
    """The ONE place total is written: working adults + children."""
    p["total"] = adults_of(p) + children_of(p)
    return p["total"]


def effective_mouths(people):
    """The food denominator (S2): adults + CHILD_FOOD_SHARE x children, for a county record (or a
    bare head count, taken as all adults). Read from `total`, so a record whose cohorts are not
    seeded yet counts everyone as an adult."""
    if not isinstance(people, dict):
        return max(0, int(people or 0))
    total = max(0, int(people.get("total") or 0))
    ch = min(total, children_of(people))
    return int(round((total - ch) + CHILD_FOOD_SHARE * ch))


def _spread(n, k):
    base, r = divmod(max(0, int(n)), k)
    return [base + (1 if i < r else 0) for i in range(k)]


def ensure_cohorts(p):
    """An old world's county gets its children ADDED on top of its adults (S1: no adult moves
    out), once: children = round(adults x CHILD_SHARE_SEED) spread evenly over the 14 cohorts.
    Returns True when it seeded."""
    c = p.get("cohorts")
    if isinstance(c, list) and len(c) == COHORT_YEARS:
        for k in _CARRY_KEYS:
            p.setdefault(k, 0.0)
        return False
    adults = adults_of(p)
    if adults <= 0 and int(p.get("total") or 0) > 0:     # a record with a total but no pools
        p["jobs"] = _split_by_target(int(p["total"]), p.get("target") or DEFAULT_TARGET)
        adults = adults_of(p)
    p["cohorts"] = _spread(int(round(adults * CHILD_SHARE_SEED)), COHORT_YEARS)
    for k in _CARRY_KEYS:
        p[k] = 0.0
    sync_total(p)
    return True


def _far_pool(p):
    adults = adults_of(p)
    return min(POOLS, key=lambda q: (p["jobs"][q] - adults * p["target"][q] / 100.0, q))


def _join_adults(p, n):
    """`n` people join the working pools, each to the pool furthest below its target share."""
    for _ in range(max(0, int(n))):
        p["jobs"][_far_pool(p)] += 1


def age_cohorts(p, year):
    """Each January the children age a year and the oldest cohort joins the working pools.
    Keyed on `cohort_year`, so a month run twice, or a jump over a year line, ages exactly once
    per year crossed. The first call only stamps the year. Returns the number who came of age."""
    cy = int(p.get("cohort_year") or 0)
    year = int(year)
    if cy <= 0:
        p["cohort_year"] = year
        return 0
    steps = min(COHORT_YEARS, max(0, year - cy))
    p["cohort_year"] = max(cy, year)
    came = 0
    for _ in range(steps):
        co = list(p["cohorts"])
        grads = int(co[-1])
        p["cohorts"] = [0] + co[:-1]
        if grads:
            _join_adults(p, grads)
            came += grads
    sync_total(p)
    return came


def _take_largest(weights, n, caps):
    """Spread an integer `n` over slots by the weights, largest remainder first, no slot above its
    cap (the count it holds); what a capped slot cannot give goes to the rest. Deterministic
    (ties to the lowest slot). The caller guarantees n <= sum(caps)."""
    out = [0] * len(weights)
    left = max(0, int(n))
    while left > 0:
        live = [i for i in range(len(weights)) if out[i] < caps[i] and weights[i] > 0]
        if live:
            w = {i: float(weights[i]) for i in live}
        else:
            live = [i for i in range(len(weights)) if out[i] < caps[i]]
            if not live:
                break
            w = {i: 1.0 for i in live}
        tot = sum(w.values())
        raw = {i: w[i] * left / tot for i in live}
        got = {i: min(int(raw[i]), caps[i] - out[i]) for i in live}
        rest = left - sum(got.values())
        for i in sorted(live, key=lambda i: (-(raw[i] - int(raw[i])), i)):
            if rest <= 0:
                break
            if got[i] < caps[i] - out[i]:
                got[i] += 1
                rest -= 1
        spent = sum(got.values())
        if spent <= 0:
            break
        for i in live:
            out[i] += got[i]
        left -= spent
    return out


def demography_month(p, band, month_key, comforts=False, vacancy=0.0):
    """The people's year, a twelfth at a time (F5), replacing the old band growth and shrink:
    births (a rate of the working adults, by food band) enter cohort 0; ordinary deaths plus
    hunger deaths (heaviest on the children) leave; January's graduates join the pools. Every
    flow is a rate x a count PLUS a fractional carry, so a small county or a single cohort never
    rounds to nothing. Idempotent on `demo_month`. Returns {born, child_died, adult_died, came}.
    `vacancy` (0..1, econ_step.month_people) is the share of the arable no field hand works: empty
    holdings let young couples marry sooner, so a FED county (enough/plenty) births a little more
    the emptier its land is; a full county gets nothing extra (economy round 2, B)."""
    out = {"born": 0, "child_died": 0, "adult_died": 0, "came": 0}
    if (p.get("demo_month") or "") >= month_key:
        return out
    ensure_cohorts(p)
    try:
        year = int(month_key[:4])
    except Exception:
        year = 0
    if year:
        out["came"] = age_cohorts(p, year)
    band = band if band in BIRTH_RATE else "enough"
    adults = adults_of(p)
    rate = BIRTH_RATE[band] + (COMFORT_BIRTH_BONUS if (comforts and band in ("enough", "plenty")) else 0.0)
    if band in ("enough", "plenty"):
        rate += LAND_BIRTH_BONUS * max(0.0, min(1.0, float(vacancy or 0.0)))
    x = adults * rate / 12.0 + float(p.get("birth_rem") or 0.0)
    born = int(math.floor(x + 1e-9))
    p["birth_rem"] = round(x - born, 6)
    hunger = HUNGER_DEATH.get(band, 0.0)
    co = p["cohorts"]
    e_ch = [co[i] * (DEATH_CHILD + hunger * HUNGER_CHILD_X) * CHILD_AGE_WEIGHT[i] / 12.0
            for i in range(COHORT_YEARS)]
    xc = sum(e_ch) + float(p.get("child_death_rem") or 0.0)
    n_c = min(sum(co), int(math.floor(xc + 1e-9)))
    p["child_death_rem"] = round(xc - n_c, 6)
    cut = _take_largest(e_ch, n_c, [int(c) for c in co])
    for i in range(COHORT_YEARS):
        co[i] = max(0, int(co[i]) - min(cut[i], int(co[i])))
    out["child_died"] = n_c
    xa = adults * (DEATH_ADULT + hunger * HUNGER_ADULT_X) / 12.0 + float(p.get("adult_death_rem") or 0.0)
    n_a = min(adults, int(math.floor(xa + 1e-9)))
    p["adult_death_rem"] = round(xa - n_a, 6)
    if n_a > 0:
        for q, k in zip(POOLS, _take_largest([float(p["jobs"][q]) for q in POOLS], n_a,
                                             [int(p["jobs"][q]) for q in POOLS])):
            p["jobs"][q] = int(p["jobs"][q]) - k
    out["adult_died"] = n_a
    co[0] += born
    out["born"] = born
    p["demo_month"] = month_key
    sync_total(p)
    return out


def ensure_all(conn, state):
    for (cid,) in _rows(conn, "MATCH (l:LocationNode) WHERE l.type = 'County' "
                              "RETURN l.id ORDER BY l.id"):
        ensure_people(conn, state, cid)
    return state


def levy_pool(people, company_men=0):
    return max(0, int(people["jobs"]["arms"]) - int(company_men or 0))


def away_banners(conn):
    """{title_id: banners away with a live host} (cf. war_engine._replenish_week)."""
    away = {}
    for r in _rows(conn, "MATCH (h:HostNode) WHERE h.state <> 'disbanded' "
                         "RETURN h.contributions"):
        try:
            con = json.loads(r[0] or "{}")
        except Exception:
            continue
        for t, n in con.items():
            try:
                away[t] = away.get(t, 0) + int(n)
            except Exception:
                away[t] = away.get(t, 0)
    return away


def knight_banners_of(conn, cids):
    """Total banners for a collection of knight cids (or a numeric knight count):
    round(HOUSEHOLD_KNIGHT_BANNERS * sum(lance_strength) / LANCE_REF), rounded
    once per title/host rather than per knight."""
    if cids is None:
        return 0
    if isinstance(cids, (int, float)):
        return int(round(max(0.0, float(cids)) * HOUSEHOLD_KNIGHT_BANNERS))
    ids = [str(c) for c in (cids or ()) if c]
    if not ids:
        return 0
    if conn is None:
        return int(round(len(ids) * HOUSEHOLD_KNIGHT_BANNERS))
    try:
        from db import knights as _kn
        lmap = _kn.lance_strength_many(conn, ids)
        total = sum(
            (float(lmap[c]) if float(lmap.get(c) or 0.0) > 0.0 else LANCE_REF)
            for c in ids
        )
        return int(round(HOUSEHOLD_KNIGHT_BANNERS * total / LANCE_REF))
    except Exception:
        return int(round(len(ids) * HOUSEHOLD_KNIGHT_BANNERS))


def _player_top_knight_cids(conn, state=None, include_riding=False):
    """(top_title_id, knight_cids, player_title_set) for the player.
    When `include_riding` is False (the default for home strength), sums only over
    knights NOT away in a live host (`war_engine.away_cids`) and not captive, so
    lance losses, top-ups, deaths and growth never drift the books against a
    snapshot. When `include_riding` is True (used for peacetime military_cap),
    includes riding knights and excludes only captives."""
    try:
        from db import knights as _kn, lieges as _lg
        pid = _kn.player_id(conn)
        if not pid:
            return None, [], frozenset()
        top = _lg.top_title(conn, pid)
        p_tids = frozenset(r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.id", {"p": pid}))
        if not top:
            return None, [], p_tids
        away = set()
        if not include_riding:
            try:
                from db import war_engine as _we
                away = set(_we.away_cids(conn))
            except Exception:
                away = set(_kn._riding_cids(conn))
        cids = [k["cid"] for k in _kn.roster(conn, top, state=state)
                if k.get("duty") != "captive"
                and (include_riding or (k.get("duty") != "riding" and k.get("cid") not in away))]
        return top, cids, p_tids
    except Exception:
        return None, [], frozenset()


def _player_top_knights(conn, state=None, include_riding=False):
    """(top_title_id, active_knight_count, player_title_set) for the player."""
    top, cids, p_tids = _player_top_knight_cids(
        conn, state=state, include_riding=include_riding)
    return top, len(cids), p_tids


def _player_top_knight_banners(conn, state=None, include_riding=False):
    """(top_title_id, knight_banners, player_title_set) for the player.
    The player's top title adds HOUSEHOLD_KNIGHT_BANNERS * sum(lance_strength) / LANCE_REF
    rounded once per title, over non-captive knights NOT away in a host
    (unless `include_riding=True` for peacetime military_cap)."""
    top, cids, p_tids = _player_top_knight_cids(
        conn, state=state, include_riding=include_riding)
    return top, knight_banners_of(conn, cids), p_tids


def _seat_owned_by_holder(conn, title_id, seat_county):
    """True when `title_id` (a realm title) and the Count title of `seat_county`
    are held by the same living ruler (OI-2189: avoids counting/draining the
    seat county twice — once on the Count title and again on the Duke/King)."""
    if conn is None or not title_id or not seat_county:
        return False
    hrow = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                      "WHERE coalesce(c.is_dead, false) = false "
                      "RETURN c.id ORDER BY c.id LIMIT 1", {"t": title_id})
    if not hrow or not hrow[0]:
        return False
    seat_t = title_of_county(conn, seat_county)
    if not seat_t:
        return False
    return bool(_one(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
              "RETURN t.id", {"c": hrow[0], "t": seat_t}))


def missed_wage_months(conn, title_id, *, fin_state=None, holder_id=None):
    """Consecutive missed monthly wage count for `title_id` (0 when wages are current).

    Reads `finance_state['arrears'][title_id]`, `npc_debt[title_id]['months_short']`,
    and any unpaid `wage_arrears` owed by the title's holder, so Player and NPC
    lieges follow the same curve.
    """
    if not title_id:
        return 0
    if fin_state is None:
        if conn is None:
            return 0
        try:
            from db import finance_engine as _fe
            fin_state = _fe._load_state(conn)
        except Exception:
            fin_state = {}
    if not isinstance(fin_state, dict):
        return 0
    m = int((fin_state.get("arrears") or {}).get(title_id, 0) or 0)
    nd = fin_state.get("npc_debt")
    if isinstance(nd, dict):
        nrec = nd.get(title_id)
        if isinstance(nrec, dict):
            m = max(m, int(nrec.get("months_short") or 0))
    wa = fin_state.get("wage_arrears")
    if isinstance(wa, dict) and wa:
        hid = holder_id
        if hid is None and conn is not None:
            r = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                           "WHERE coalesce(c.is_dead, false) = false "
                           "RETURN c.id ORDER BY c.id LIMIT 1", {"t": title_id})
            hid = str(r[0]) if r and r[0] else ""
        if hid:
            qual_total = 0
            qual_months = 0
            for rec in wa.values():
                if not isinstance(rec, dict) or str(rec.get("by") or "") != str(hid):
                    continue
                owed = int(rec.get("owed") or 0)
                if owed >= MATERIAL_ARREARS_ROW_MIN_D:
                    qual_total += owed
                    qual_months = max(qual_months, max(1, int(rec.get("months") or 1)))
            if qual_total >= MATERIAL_ARREARS_TOTAL_MIN_D:
                m = max(m, qual_months)
    return max(0, m)


def _is_holder_top_title(conn, title_id, tier):
    """True unless the title's living holder also holds a strictly higher-tier title."""
    if conn is None or not title_id:
        return True
    my_rank = _TIER_RANK.get(str(tier or ""), 0)
    rows = _rows(conn,
                 "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}), "
                 "(c)-[:HOLDS_TITLE]->(o:TitleNode) "
                 "WHERE coalesce(c.is_dead, false) = false AND o.id <> $t "
                 "RETURN o.tier", {"t": title_id})
    return not any(_TIER_RANK.get(str(r[0] or ""), 0) > my_rank for r in rows)


def tier_retinue_banners(conn, title_id, tier, *, fin_state=None, holder_id=None, is_top=None, pct=None):
    """Standing realm retinue banners for Duke/King/Emperor top titles, scaled by
    `tier_retinue_pct` (default 100%) and eroding gradually on missed monthly wages
    (100% -> 70% -> 35% -> 0% at 0/1/2/3+ missed months)."""
    bonus = int(TIER_RETINUE_BANNERS.get(str(tier or ""), 0))
    if bonus <= 0 or not title_id:
        return 0
    if is_top is False or (is_top is None and not _is_holder_top_title(conn, title_id, tier)):
        return 0
    if fin_state is None and conn is not None:
        try:
            from db import finance_engine as _fe
            fin_state = _fe._load_state(conn)
        except Exception:
            fin_state = {}
    if pct is None:
        m = ((fin_state.get("military") or {}).get(title_id)
             if isinstance(fin_state, dict) else None)
        raw_pct = m.get("tier_retinue_pct") if isinstance(m, dict) else None
        pct = 100 if raw_pct is None else int(raw_pct)
    pct = max(0, min(100, int(pct)))
    if pct <= 0:
        return 0
    missed = missed_wage_months(conn, title_id, fin_state=fin_state, holder_id=holder_id)
    mult = TIER_RETINUE_EROSION[min(missed, len(TIER_RETINUE_EROSION) - 1)]
    return int(round(bonus * (pct / 100.0) * mult))


def _npc_knight_loss_by_fort(conn):
    """Batched {fort_id: (total_mat, out_mat)} for materialized Household Knights (dead or captive)."""
    if conn is None:
        return {}
    try:
        krows = _rows(conn, "MATCH (c:Character) WHERE 'Household Knight' IN c.roles "
                            "AND coalesce(c.home_id, '') <> '' "
                            "RETURN c.id, c.home_id, coalesce(c.is_dead, false), c.roles")
        if not krows:
            return {}
        caps = {r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
                  "WHERE 'Household Knight' IN c.roles RETURN DISTINCT c.id")}
        filt = [(h, bool(d) or (c in caps)) for c, h, d, rs in krows if "Player" not in (rs or ())]
        if not any(out for _, out in filt):
            return {}
        s2f = {}
        for bid, fid in _rows(
            conn, "MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS]->"
                  "(b:LocationNode {type: 'Structure'}) RETURN b.id, f.id ORDER BY b.id, f.id"):
            if bid and fid and bid not in s2f:
                s2f[bid] = fid
        counts = {}
        for h, out in filt:
            fid = s2f.get(h, h)
            t, o = counts.get(fid, (0, 0))
            counts[fid] = (t + 1, o + int(out))
        return counts
    except Exception:
        return {}


def _npc_knight_banners(conn, title_id, tier, *, fin_state=None, mat_counts=None, cap_cache=None):
    """NPC realm knight banners: `base_retinue_cap(tier) * 10` minus `npc_debt[title_id]['deserted'] * 10`,
    scaled down proportionally if materialized Household Knights at the seat fort are dead/captive."""
    try:
        if cap_cache is not None and tier in cap_cache:
            cap = int(cap_cache[tier])
        else:
            from db import finance_military as _fm
            cap = int(_fm.base_retinue_cap(tier))
            if cap_cache is not None:
                cap_cache[tier] = cap
    except Exception:
        cap = 0
    banners = max(0, cap * HOUSEHOLD_KNIGHT_BANNERS)
    if banners <= 0:
        return 0
    if fin_state is None and conn is not None:
        try:
            from db import finance_engine as _fe
            fin_state = _fe._load_state(conn)
        except Exception:
            fin_state = {}
    nrec = (fin_state.get("npc_debt") or {}).get(title_id) if (isinstance(fin_state, dict) and title_id) else None
    deserted = max(0, int(nrec.get("deserted") or 0)) if isinstance(nrec, dict) else 0
    banners = max(0, banners - deserted * HOUSEHOLD_KNIGHT_BANNERS)
    if banners <= 0:
        return 0
    if mat_counts is None and conn is not None and title_id:
        try:
            from db import knights as _kn
            fid = _kn.seat_fort_of(conn, title_id)
            homes = list(_kn.seat_homes(conn, fid)) if fid else []
            krows = (_rows(conn, "MATCH (c:Character) WHERE c.home_id IN $h "
                                 "AND 'Household Knight' IN c.roles "
                                 "RETURN c.id, coalesce(c.is_dead, false), c.roles", {"h": homes})
                     if homes else [])
            krows = [(c, bool(d)) for c, d, r in krows if "Player" not in (r or ())]
            living = [c for c, d in krows if not d]
            caps = ({r[0] for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
                                               "WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": living})}
                    if living else set())
            mat_counts = (len(krows), sum(1 for c, d in krows if d or c in caps))
        except Exception:
            mat_counts = (0, 0)
    if mat_counts and int(mat_counts[0] or 0) > 0 and int(mat_counts[1] or 0) > 0:
        tot, out = int(mat_counts[0]), int(mat_counts[1])
        banners = int(round(banners * (max(0, tot - out) / float(tot))))
    return max(0, banners)


def household_strength(conn, state, title_id, tier, companies=0, knights=None,
                       include_riding=False):
    """knight_banners + tier_retinue_banners (when solvent) + companies + 2 % of the people of the seat county
    (omitting the 2 % seat-county share when the holder also holds the seat
    Count title, whose levy already counts that county — OI-2189).
    For the player's top title, knight_banners sums HOUSEHOLD_KNIGHT_BANNERS *
    lance_strength / LANCE_REF (rounded per title) over non-captive knights not
    away in a live host (or including riding knights when `include_riding=True`);
    for NPC realm titles it starts from base_retinue_cap(tier) * HOUSEHOLD_KNIGHT_BANNERS
    less npc_debt desertions and materialized dead/captive knight attrition."""
    fin_st = None
    if conn is not None:
        try:
            from db import finance_engine as _fe
            fin_st = _fe._load_state(conn)
        except Exception:
            fin_st = {}
    if knights is None:
        p_top, p_kb, p_tids = _player_top_knight_banners(
            conn, include_riding=include_riding)
        if title_id in p_tids:
            k_banners = p_kb if title_id == p_top else 0
        else:
            k_banners = _npc_knight_banners(conn, title_id, tier, fin_state=fin_st)
    else:
        k_banners = knight_banners_of(conn, knights)
    seat = county_of_title(conn, title_id)
    folk = 0
    if seat and not _seat_owned_by_holder(conn, title_id, seat):
        folk = adults_of(ensure_people(conn, state, seat))   # adults only: children are never household men
    tier_ret = tier_retinue_banners(conn, title_id, tier, fin_state=fin_st)
    return int(k_banners) + int(tier_ret) + int(companies) + int(folk * HOUSEHOLD_PEOPLE_SHARE)


def sync_strength(conn, state, title_id, company_men=0, away=None, knights=None):
    """Write the facade column for one title; returns the value written."""
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": title_id})
    if not row:
        return None
    tier = row[0] or "Count"
    if tier == "Count":
        cid = county_of_title(conn, title_id)
        if not cid:
            return None
        if away is None:
            away = away_banners(conn)
        if knights is not None:
            k_banners = knight_banners_of(conn, knights)
        else:
            p_top, p_kb, _ = _player_top_knight_banners(conn)
            k_banners = p_kb if title_id == p_top else 0
        val = max(0, levy_pool(ensure_people(conn, state, cid), company_men)
                  + k_banners - int(away.get(title_id, 0)))
    elif tier in REALM_TIERS:
        # The household too rides with the host: what is away is not at
        # home, or demobilize would restore survivors onto a full figure
        # (the double-count the plan's review warned of). Levy/household
        # contributions are subtracted via `away`; player knight banners are
        # kept out of HostNode.contributions and summed only over knights not
        # in war_engine.away_cids(conn).
        if away is None:
            away = away_banners(conn)
        val = max(0, household_strength(conn, state, title_id, tier,
                                        companies=company_men, knights=knights)
                  - int(away.get(title_id, 0)))
    else:
        return None
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = $m",
                 {"t": title_id, "m": int(val)})
    return int(val)


def record_losses(conn, state, title_id, n):
    """The dead of a war leave the people: arms first, then the other pools.
    A realm title whose living holder also holds its seat Count title drains
    nothing here (the seat Count title's own losses drain the county once, OI-2189)."""
    trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": title_id})
    tier = (trow[0] if trow else "") or ""
    cid = county_of_title(conn, title_id)
    if not cid:
        return 0
    if tier in REALM_TIERS and _seat_owned_by_holder(conn, title_id, cid):
        return 0
    p = ensure_people(conn, state, cid)
    left = max(0, int(n))
    gone = 0
    for pool in ("arms", "fields", "crafts", "trade"):
        take = min(left, int(p["jobs"][pool]))
        p["jobs"][pool] -= take
        left -= take
        gone += take
        if left <= 0:
            break
    sync_total(p)
    return gone


def shrink_county(state, county_id, n, reserved_arms=None):
    """Shrink a county's population by up to `n`, spreading loss across the
    non-arms pools (fields, crafts, trade) and never touching `arms` reserved
    by away banners and hired companies."""
    p = (state.get("counties") or {}).get(county_id)
    if not p:
        return 0
    want = max(0, int(n))
    if want <= 0:
        return 0
    jobs = p["jobs"]
    civ_pools = ("fields", "crafts", "trade")
    civ_tot = sum(max(0, int(jobs.get(q, 0))) for q in civ_pools)
    take_civ = min(want, civ_tot)
    removed = 0
    if take_civ > 0 and civ_tot > 0:
        cuts = {q: int(take_civ * max(0, int(jobs.get(q, 0))) / civ_tot)
                for q in civ_pools}
        for q in civ_pools:
            c = min(int(jobs.get(q, 0)), cuts[q])
            jobs[q] = int(jobs.get(q, 0)) - c
            removed += c
        rem = take_civ - removed
        for q in sorted(civ_pools, key=lambda k: (-int(jobs.get(k, 0)), k)):
            if rem <= 0:
                break
            avail = max(0, int(jobs.get(q, 0)))
            if avail <= 0:
                continue
            step = min(rem, avail)
            jobs[q] = avail - step
            removed += step
            rem -= step
    # Only if civilian pools are exhausted and an explicit reserved_arms floor
    # leaves unreserved arms may the remainder come out of unreserved arms.
    rem_after_civ = want - removed
    if rem_after_civ > 0 and reserved_arms is not None:
        comp_men = sum(int(c.get("size", 0) if isinstance(c, dict) else c)
                       for c in (p.get("companies") or []))
        floor = max(int(reserved_arms), comp_men)
        free_arms = max(0, int(jobs.get("arms", 0)) - floor)
        take_arms = min(rem_after_civ, free_arms)
        if take_arms > 0:
            jobs["arms"] = int(jobs.get("arms", 0)) - take_arms
            removed += take_arms
    sync_total(p)
    return removed


def migrate(state, src, dst, n, reserved_arms=None, room=None):
    """Move up to `n` PEOPLE from `src` county to `dst` county: working adults and the children
    in proportion (the children keep their ages). `room` (people) is the destination's headroom
    - the caller reckons it from the food surplus so the move does not tip the destination below
    "enough" (S5); None = no clamp. Nothing is clamped to the land cap any more. Keeps
    total = adults + children on both sides."""
    counties = state.get("counties") or {}
    src_p = counties.get(src)
    dst_p = counties.get(dst)
    if not src_p or not dst_p or src == dst:
        return 0
    ensure_cohorts(src_p)
    ensure_cohorts(dst_p)
    want = max(0, int(n))
    if room is not None:
        want = min(want, max(0, int(room)))
    if want <= 0:
        return 0
    s_ch = children_of(src_p)
    s_tot = max(1, adults_of(src_p) + s_ch)
    n_ch = min(s_ch, int(want * s_ch / s_tot))
    moved_ad = shrink_county(state, src, want - n_ch, reserved_arms=reserved_arms)
    if moved_ad <= 0 and n_ch <= 0:
        return 0
    # children leave in proportion to each cohort; their ages go with them
    cuts = _take_largest([float(c) for c in src_p["cohorts"]], n_ch,
                         [int(c) for c in src_p["cohorts"]])
    for i, k in enumerate(cuts):
        src_p["cohorts"][i] = int(src_p["cohorts"][i]) - k
        dst_p["cohorts"][i] = int(dst_p["cohorts"][i]) + k
    civ_pools = ("fields", "crafts", "trade")
    tgt = dst_p.get("target") or DEFAULT_TARGET
    tgt_sum = sum(max(0, int(tgt.get(q, 0))) for q in civ_pools)
    if tgt_sum <= 0:   # arms-100 target: every walker still arrives, on the fields
        tgt = {"fields": 1}
        tgt_sum = 1
    jobs = dst_p["jobs"]
    added = 0
    if tgt_sum > 0:
        for q in civ_pools:
            a = int(moved_ad * max(0, int(tgt.get(q, 0))) / tgt_sum)
            jobs[q] = int(jobs.get(q, 0)) + a
            added += a
    rem = moved_ad - added
    for q in sorted(civ_pools, key=lambda k: (-int(tgt.get(k, 0)), k)):
        if rem <= 0:
            break
        jobs[q] = int(jobs.get(q, 0)) + 1
        rem -= 1
    sync_total(src_p)
    sync_total(dst_p)
    return moved_ad + sum(cuts)


def settle(state, src, dst, n):
    """Move up to `n` working ADULTS from the field hands of `src` to the field hands of `dst`
    (S4: settlers taking up vacant holdings; no children, no other pools). Returns how many."""
    counties = state.get("counties") or {}
    src_p = counties.get(src)
    dst_p = counties.get(dst)
    if not src_p or not dst_p or src == dst:
        return 0
    k = min(max(0, int(n)), max(0, int(src_p["jobs"].get("fields", 0))))
    if k <= 0:
        return 0
    src_p["jobs"]["fields"] = int(src_p["jobs"]["fields"]) - k
    dst_p["jobs"]["fields"] = int(dst_p["jobs"].get("fields", 0)) + k
    sync_total(src_p)
    sync_total(dst_p)
    return k


def set_target(conn, state, county_id, pool, pct):
    if pool not in POOLS:
        return None
    p = ensure_people(conn, state, county_id)
    new = max(0.0, min(100.0, float(pct)))
    old = {q: float(p["target"].get(q, 0)) for q in POOLS}
    rest = sum(v for q, v in old.items() if q != pool)
    t = {pool: new}
    for q in POOLS:
        if q == pool:
            continue
        t[q] = (old[q] * (100.0 - new) / rest) if rest > 0 \
            else (100.0 - new) / 3.0
    p["target"] = _norm_target(t)
    return p["target"]


def shares(people):
    tot = max(1, adults_of(people))      # shares are of the WORKING ADULTS (F5, S1)
    return {p: 100.0 * int(people["jobs"][p]) / tot for p in POOLS}


def multipliers(people):
    sh = shares(people)

    def clamp(x, lo, hi):
        return max(lo, min(hi, x))
    return {"fields": clamp(math.sqrt(sh["fields"] / 60.0), 0.5, 1.15),
            "crafts_weeks": clamp(20.0 / max(sh["crafts"], 0.01), 0.75, 2.0),
            "trade": clamp(sh["trade"] / 10.0, 0.5, 1.5)}


# ---------------------------------------------------------------------------
# Month and week
# ---------------------------------------------------------------------------

def _drift(p):
    """Move at most 5 % of the working adults from pools over target toward pools under."""
    total = adults_of(p)
    want = {q: total * p["target"][q] / 100.0 for q in POOLS}
    jobs = p["jobs"]
    budget = int(total * DRIFT_RATE)
    surplus = {q: jobs[q] - want[q] for q in POOLS if jobs[q] - want[q] >= 1}
    deficit = {q: want[q] - jobs[q] for q in POOLS if want[q] - jobs[q] >= 1}
    moved = 0
    for src in sorted(surplus, key=lambda q: (-surplus[q], q)):
        for dst in sorted(deficit, key=lambda q: (-deficit[q], q)):
            if budget <= 0:
                return moved
            n = int(min(budget, surplus[src], deficit[dst]))
            if n <= 0:
                continue
            jobs[src] -= n
            jobs[dst] += n
            surplus[src] -= n
            deficit[dst] -= n
            budget -= n
            moved += n
    return moved


def _grow(p, band="enough", month_key="", comforts=False):
    """The monthly births and deaths of one county at a food band (F5): demography_month. No
    band is known here without the economy, so the default is "enough"; econ_step.month_people
    passes the real one."""
    return demography_month(p, band, month_key, comforts=comforts)


def month_step(conn, state, day_ord, month_key, band_of=None):
    """The people's month: drift toward the lords' targets, the January coming of age, and - only
    when the caller supplies `band_of` (a {county: band} dict or a callable), as a world with no
    economy pass does - the births and deaths too. With the economy the finance sweep leaves the
    demography to econ_step.month_people, which knows each county's food band."""
    out = {"lines": [], "tidings": [], "flags": {}}
    # Monotonic: a month already passed — THIS one or any later one — is a
    # no-op, so a catch-up that replays an earlier month (the finance probe's
    # daily-equals-jump law) never drifts the people twice. "YYYY-MM" keys
    # compare as strings.
    if (state.get("last_month") or "") >= month_key:
        return out
    ensure_all(conn, state)
    for cid in sorted(state["counties"]):
        p = state["counties"][cid]
        if (p.get("last_month") or "") >= month_key:
            continue
        ensure_cohorts(p)
        _drift(p)
        try:
            age_cohorts(p, int(month_key[:4]))
        except Exception:
            pass
        if band_of is not None:
            b = band_of(cid) if callable(band_of) else band_of.get(cid)
            _grow(p, b or "enough", month_key)
        p["last_month"] = month_key
    state["last_month"] = month_key
    return out


def week_step(conn, state, day_ord, company_men_by_title=None):
    """One sync a week for EVERY title, in one read: (id, tier, seat county,
    strength) for all titles at once, the values computed in Python, and a
    SET only where the facade actually moved. (The first cut called
    sync_strength per title — three or four queries each, a hundred-odd
    titles, five hundred weeks of a probe's decade: it timed the finance
    probe out.)"""
    out = {"tidings": []}
    wk = int(day_ord) // 7
    if state.get("last_week") == wk:
        return out
    ensure_all(conn, state)
    away = away_banners(conn)
    cm = company_men_by_title or {}
    raw = _rows(conn, "MATCH (t:TitleNode) OPTIONAL MATCH (t)-[:CAPITAL_LOCATION]->"
                      "(l:LocationNode) "
                      "RETURN t.id, t.tier, l.id, l.type, coalesce(t.military_strength, 0) "
                      "ORDER BY t.id")
    # A seat is a COUNTY location; a realm title's capital may be its duchy or
    # kingdom node, which holds no people (filtered here, not in the query:
    # a WHERE on an OPTIONAL MATCH could drop the whole row).
    cap_fort = {tid: lid for tid, _tier, lid, ltype, _cur in raw
                if ltype == "Fortification" and lid}
    rows = [(tid, tier, (lid if ltype == "County" else None), cur)
            for tid, tier, lid, ltype, cur in raw]
    try:
        from db import finance_engine as _fe_rc
        fin_st = _fe_rc._load_state(conn)
    except Exception:
        fin_st = {}
    # A realm title's capital is a Duchy/Kingdom node: resolve its seat county.
    realm_ids = [tid for tid, tier, seat, cur in rows
                 if tier in REALM_TIERS and not seat]
    realm_seat = realm_seat_counties(conn, realm_ids)
    rows = [(tid, tier, seat or realm_seat.get(tid), cur)
            for tid, tier, seat, cur in rows]
    seat_people = {}
    count_of_county = {}
    for tid, tier, seat, cur in rows:
        if seat and tid and tier == "Count":
            seat_people[tid] = ensure_people(conn, state, seat)
            count_of_county.setdefault(seat, tid)
    # OI-2189: one batched holder map so realm titles whose holder also holds
    # their seat Count title do not double-count the seat county's folk.
    holder_of = {}
    for hid, tid in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "WHERE coalesce(c.is_dead, false) = false "
                  "RETURN c.id, t.id ORDER BY c.id, t.id"):
        if hid and tid and tid not in holder_of:
            holder_of[tid] = hid
    knights_cache = {}
    mat_by_fort = _npc_knight_loss_by_fort(conn)
    mat_by_county = {}
    out_fids = sorted(fid for fid, (_t, o) in mat_by_fort.items() if o > 0)
    if out_fids:
        for cid, fid in _rows(
                conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->"
                      "(f:LocationNode {type: 'Fortification'}) "
                      "WHERE f.id IN $fids RETURN c.id, f.id ORDER BY c.id, f.id",
                {"fids": out_fids}):
            if cid and fid and cid not in mat_by_county:
                mat_by_county[cid] = mat_by_fort[fid]
    p_top, p_kb, p_tids = _player_top_knight_banners(conn)
    tier_of = {tid: (tier or "Count") for tid, tier, _seat, _cur in rows}
    holder_max_rank = {}
    for _tid_h, _hid_h in holder_of.items():
        rk = _TIER_RANK.get(tier_of.get(_tid_h, "Count"), 0)
        if rk > holder_max_rank.get(_hid_h, -1):
            holder_max_rank[_hid_h] = rk
    for tid, tier, seat, cur in rows:
        tier = tier or "Count"
        men = int(cm.get(tid, 0) or 0)
        if tier == "Count":
            if not seat:
                continue
            k_banners = p_kb if tid == p_top else 0
            val = max(0, levy_pool(seat_people.get(tid) or ensure_people(conn, state, seat), men)
                      + k_banners - int(away.get(tid, 0)))
        elif tier in REALM_TIERS:
            if tid in p_tids:
                k_banners = p_kb if tid == p_top else 0
            else:
                cf = cap_fort.get(tid)
                mc = ((mat_by_fort.get(cf) if cf else None)
                      or (mat_by_county.get(seat) if seat else None) or (0, 0))
                k_banners = _npc_knight_banners(
                    conn, tid, tier, fin_state=fin_st, mat_counts=mc, cap_cache=knights_cache)
            seat_t = count_of_county.get(seat) if seat else None
            h_tid = holder_of.get(tid)
            owns_seat = bool(h_tid and seat_t and holder_of.get(seat_t) == h_tid)
            folk = 0 if (not seat or owns_seat) else adults_of(ensure_people(conn, state, seat))
            is_top_t = (not h_tid) or (_TIER_RANK.get(tier, 0) >= holder_max_rank.get(h_tid, 0))
            tier_ret = tier_retinue_banners(conn, tid, tier, fin_state=fin_st,
                                            holder_id=h_tid or "", is_top=is_top_t)
            val = max(0, k_banners + tier_ret + men
                      + int(folk * HOUSEHOLD_PEOPLE_SHARE) - int(away.get(tid, 0)))
        else:
            continue
        if int(val) != int(cur or 0):
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = $m",
                         {"t": tid, "m": int(val)})
    state["last_week"] = wk
    return out


def view(conn, state, county_id, company_men=0):
    p = ensure_people(conn, state, county_id)
    sh = shares(p)
    pool = levy_pool(p, company_men)
    if sh["arms"] > 25:
        mood = "so many under arms that the fields and workshops feel it"
    else:
        mood = "the county is in balance"
    return {"total": p["total"], "cap": p["cap"], "jobs": dict(p["jobs"]),
            "adults": adults_of(p), "children": children_of(p),
            "target": dict(p["target"]), "shares": sh, "levy_pool": pool,
            "summary": (f"{p['total']} people of a possible {p['cap']}; "
                        f"{pool} could be raised to arms; {mood}.")}
