"""Toll houses (Atlas epic, phase 4, 2026-09-26) — the ONE place for toll
kinds, rates and where the toll houses stand.

Three kinds of toll bar the roads:

  'pass'    the old "Mountain Pass Tollgate" (every world since the pass
            roads). An old world's is recognised by its EXACT name, 2d a
            head, found by the planner's 15-unit proximity snap, as it always
            was; a new world's two gates are "<County> Mountain Pass
            Tollgate" (no two places share a name) and carry blob.toll.kind
            'pass' (pass_gate_blob), which toll_kind reads first.
  'bridge'  "<Crossing> Bridge Toll House": where a road crosses a river.
  'road'    "<Crossing> March Toll House": where the King's Road crosses a
            duchy or kingdom border.
  'ferry'   "<Crossing> Ferry Toll House": a ferry's fare, where a road meets a
            river too wide to bridge (PLAN_CT2 X1, crossing rule 2 worlds only;
            db/crossings.crossing_kind; a ford takes no toll).

The new kinds exist in NEW worlds only (poi_generator calls plan_toll_sites
at the end of Pass 3). Each stands inside a "Crossing" LocationNode under its
county — County -> Crossing -> Structure, the same shape as County -> Highland
Pass -> Tollgate, because household_generator._fort_around and the county
endpoint's two-hop structure scan both need a parent between the county and
the house. The house's blob records the road edge it bars and its rate:

    {"kind": "Toll House", "charter_subcategory": "Toll House",
     "toll": {"kind", "per_head", "edge": [from_id, to_id], "county"}}

`charter_subcategory` is what makes its keeper a Toll Keeper
(placeholder_generator.OCCUPATIONS["Toll House"]) and keeps the interior
builder off name matches — a county called "Kingsmarket" must not raise a
market hall at its bridge.

THE RULES (phase 4b, every kind, the pass gates included): everyone pays —
no rank to assert, no king's exemption — except inside his own lands: a toll
whose county he holds, or holds a title above in its liege chain, is `own`
and never halts him (mark_own). A toll halts a player journey until it is
settled; "Speak with the keeper" settles it in a real parley at the bar, and
the flag that parley leaves (next_outcome, settle_payment) decides what is
left to choose. NPC trains pay and ride on.

Money is SILVER PENCE throughout (finance_model).
"""
import json
import math
try:
    from db import workplace as _wp
except ImportError:
    _wp = None
import uuid
import zlib

from db import purse

PASS_GATE_NAME = "Mountain Pass Tollgate"
TOLL_HOUSE_SUBCATEGORY = "Toll House"
CROSSING_TYPE = "Crossing"
_BRIDGE_SUFFIX = " Bridge Toll House"
_MARCH_SUFFIX = " March Toll House"
_FERRY_SUFFIX = " Ferry Toll House"

# Pence a head: the kind's base, raised by the county's wealth band, capped.
# A pass gate is 2d flat, as it always was.
KIND_BASE = {"pass": 2, "bridge": 1, "road": 2, "ferry": 1}
KIND_CAP = {"pass": 2, "bridge": 3, "road": 4, "ferry": 3}


def pass_gate_blob(county_id=None):
    """The blob of a NEW world's pass tollgate (the old ones have none): the
    canonical kind and the rate it charges. Two gates stand in a world and no
    two places share a name, so each is "<County> Mountain Pass Tollgate" --
    recognised by this stored toll kind first, by its name's tail second."""
    toll = {"kind": "pass", "per_head": KIND_BASE["pass"]}
    if county_id:
        toll["county"] = county_id
    return {"kind": PASS_GATE_NAME, "charter_subcategory": PASS_GATE_NAME, "toll": toll}


def toll_kind(name, blob=None):
    """'pass' | 'bridge' | 'road' | 'ferry' | None. A NEW world's toll stores its kind
    (`blob.toll.kind`) and that is read FIRST; an old world's has no blob and
    is told by its name: the pass gate's exact name (a new world's pass gate
    is "<County> " + that name), a bridge's or a march's suffix."""
    if isinstance(blob, str):
        try:
            blob = json.loads(blob) if blob else None
        except (TypeError, ValueError):
            blob = None
    stored = (blob.get("toll") or {}).get("kind") if isinstance(blob, dict) and isinstance(blob.get("toll"), dict) else None
    if stored in KIND_BASE:
        return stored
    if not name:
        return None
    if name == PASS_GATE_NAME or name.endswith(" " + PASS_GATE_NAME):
        return "pass"
    if name.endswith(_BRIDGE_SUFFIX):
        return "bridge"
    if name.endswith(_MARCH_SUFFIX):
        return "road"
    if name.endswith(_FERRY_SUFFIX):
        return "ferry"
    return None


def wealth_band(wealth):
    """0 / 1 / 2 — the county's wealth over its toll rate. Wealth is the
    POI pass's figure (County blob.wealth on new worlds): 1 for a plain
    county, +0.5 for sea, +0.5 for a river, -0.2 for mountains, +1 for a pass,
    x2 a duchy seat, x6 a kingdom seat."""
    try:
        w = float(wealth)
    except (TypeError, ValueError):
        w = 1.0
    return 0 if w < 1.5 else 1 if w < 2.5 else 2


def toll_rate(kind, wealth):
    """Pence a head for a toll of this kind in a county of this wealth."""
    if kind == "pass":
        return KIND_BASE["pass"]
    base = KIND_BASE.get(kind)
    if base is None:
        return 0
    return min(KIND_CAP[kind], base + wealth_band(wealth))


def per_head(toll):
    """The pence a head a toll charges: its stored rate, else its kind's base
    (which is what a legacy pass gate, or an itinerary row written before the
    rate was stored, charges). `toll` is an itinerary row or a blob's toll
    dict; the kind falls back to the name, then to 'pass'."""
    toll = toll or {}
    try:
        stored = int(toll.get("per_head") or 0)
    except (TypeError, ValueError):
        stored = 0
    if stored > 0:
        return stored
    kind = toll.get("kind") or toll_kind(toll.get("name")) or "pass"
    return KIND_BASE.get(kind, KIND_BASE["pass"])


def route_tolls_d(toll_rows, heads=1):
    """Total pence a party of `heads` pays across itinerary `toll_rows`
    (excluding rows marked `own`)."""
    heads = max(1, int(heads or 1))
    total = 0
    for t in toll_rows or []:
        if isinstance(t, dict) and not t.get("own"):
            total += per_head(t) * heads
    return total


_RATE_WORDS = {1: "a penny", 2: "two pennies", 3: "three pennies", 4: "four pennies"}


def rate_words(n):
    """The keeper's price in words: 1 -> 'a penny', 2 -> 'two pennies'."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = 0
    return _RATE_WORDS.get(n, f"{n}d")


def county_wealth(blob):
    """A County blob's wealth: `wealth` (new worlds, the POI pass's figure),
    else `wealth_mult` (the capital multiplier every world has), else 1."""
    if isinstance(blob, str):
        try:
            blob = json.loads(blob) if blob else {}
        except (TypeError, ValueError):
            blob = {}
    if not isinstance(blob, dict):
        return 1.0
    for key in ("wealth", "wealth_mult"):
        try:
            if blob.get(key) is not None:
                return float(blob[key])
        except (TypeError, ValueError):
            continue
    return 1.0


# ---------------------------------------------------------------------------
# The treasury and the lord's own houses (live conn)
# ---------------------------------------------------------------------------

def credit_treasury(conn, county_id, amount, payer=None):
    """A toll PAID into the county's treasury: the COUNT-tier title whose
    capital is this county. The tier filter matters - a county can also be
    the capital of a duchy or a kingdom (population_engine), and without it
    the coin would reach the wrong treasury.

    `payer` is the purse endpoint that pays - (purse.CHAR, id) or (purse.TITLE,
    id) - and the toll is ONE transfer from it (coin-conservation, 2026-10-25;
    the old form credited the title from nowhere). He pays what he holds, up to
    `amount`: the penniless pass free. The road's banditry and the chain's graft
    (finance_roads.toll_mult x graft.graft_mult, both <= 1) take their share on
    the way: the Count gets the rest and the skimmed part reaches the county's
    folk (the reeves and the road's takers), so the payer is charged the full
    sum he was quoted. payer=None moves NO coin (the safe default for a caller
    not yet converted). No Count title found: the whole sum goes to the county's
    folk (a row with no county, or a county the economy does not keep, moves
    nothing).
    Returns the pence the payer paid."""
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return 0
    if conn is None or amount <= 0 or payer is None:
        return 0
    try:
        paid = min(amount, int(purse.balance(conn, payer)))
        if paid <= 0:
            return 0
        tid = county_title(conn, county_id)
        net = 0
        if tid:
            from db import finance_roads
            res = conn.execute("MATCH (l:LocationNode {id: $county}) RETURN l.blob",
                               {"county": county_id})
            raw = res.get_next()[0] if res.has_next() else None
            try:
                blob = json.loads(raw) if raw else {}
                if not isinstance(blob, dict):
                    blob = {}
            except Exception:
                blob = {}
            from db import graft
            net = int(round(paid * finance_roads.toll_mult(finance_roads.banditry_of(blob))
                            * graft.graft_mult(blob)))
            net = max(0, min(paid, net))
        moved = 0
        if net > 0:
            moved = purse.transfer(conn, payer, (purse.TITLE, tid), net, why="toll", partial=True)
            if moved <= 0:
                return 0
        rest = paid - net
        left = 0
        if rest > 0:
            # The reeves' and bandits' share is people's coin, not the world's: it reaches the
            # county's folk (was: burned). A county the economy does not keep has no folk purse,
            # so nothing moves and the coin stays with the payer.
            left = purse.transfer(conn, payer, (purse.FOLK, county_id), rest,
                                  why="toll skimmed", partial=True)
        return moved + left
    except Exception as e:
        print(f"[tolls] treasury credit skipped ({county_id}): {e}")
        return 0


def _first(conn, q, params):
    res = conn.execute(q, params)
    return res.get_next()[0] if res.has_next() else None


# How far up the liege chain "his own lands" reach: county -> duchy ->
# kingdom -> empire.
LIEGE_HOPS = 3


def county_title(conn, county_id):
    """The Count-tier title whose capital is this county, or None."""
    if conn is None or not county_id:
        return None
    try:
        return _first(conn,
                      "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                      "(c:LocationNode {id: $county}) RETURN t.id ORDER BY t.id LIMIT 1",
                      {"county": county_id})
    except Exception as e:
        print(f"[tolls] county title lookup skipped ({county_id}): {e}")
        return None


def title_chain(conn, county_id):
    """The county's Count title and its lieges, nearest first: at most
    LIEGE_HOPS hops up DE_FACTO_VASSAL_OF, falling back to DE_JURE_VASSAL_OF
    for a title that has no de facto liege. One query per hop, looped here —
    variable-length paths are unreliable in this Kuzu (AGENTS.md)."""
    t = county_title(conn, county_id)
    if not t:
        return []
    chain = [t]
    for _ in range(LIEGE_HOPS):
        nxt = None
        try:
            # lieges.title_liege is None for a title that won its independence
            # (titles.set_independent): a top, so no DE_JURE fallback either.
            from db import lieges as lg
            nxt = lg.title_liege(conn, chain[-1], de_jure_fallback=True)
        except Exception as e:
            print(f"[tolls] liege hop skipped ({chain[-1]}): {e}")
        if not nxt or nxt in chain:
            break
        chain.append(nxt)
    return chain


def held_titles(conn, char_id):
    """Every title this character holds."""
    if conn is None or not char_id:
        return set()
    try:
        res = conn.execute("MATCH (p:Character {id: $pid})-[:HOLDS_TITLE]->(t:TitleNode) "
                           "RETURN t.id", {"pid": char_id})
        out = set()
        while res.has_next():
            out.add(res.get_next()[0])
        return out
    except Exception as e:
        print(f"[tolls] held titles skipped ({char_id}): {e}")
        return set()


def in_own_lands(conn, char_id, county_id, _held=None):
    """True when the toll's county lies in this character's own lands: he
    holds its Count title, or a title above it in its liege chain (a duke
    rides free through his duchy, a king through his kingdom)."""
    if conn is None or not char_id or not county_id:
        return False
    held = held_titles(conn, char_id) if _held is None else _held
    if not held:
        return False
    return any(t in held for t in title_chain(conn, county_id))


def county_lord(conn, county_id):
    """(cid, name) of the living holder of the county's Count title, or
    (None, None)."""
    t = county_title(conn, county_id)
    if not t:
        return None, None
    try:
        res = conn.execute(
            "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
            "WHERE coalesce(p.is_dead, false) = false "
            "RETURN p.id, p.name ORDER BY p.id LIMIT 1", {"t": t})
        if res.has_next():
            row = res.get_next()
            return row[0], row[1]
    except Exception as e:
        print(f"[tolls] county lord lookup skipped ({county_id}): {e}")
    return None, None


def mark_own(conn, toll_rows, leader_id):
    """Stamp `own` on itinerary toll rows: the toll's county lies in the
    leader's own lands (in_own_lands), so its keeper waves him through and
    it never halts him. Every kind, the pass gates included (phase 4b)."""
    held = held_titles(conn, leader_id) if leader_id else set()
    cache = {}
    for row in toll_rows or []:
        county = row.get("county")
        own = False
        if county and held:
            if county not in cache:
                cache[county] = in_own_lands(conn, leader_id, county, _held=held)
            own = cache[county]
        row["own"] = bool(own)
    return toll_rows


# ---------------------------------------------------------------------------
# The keeper at the bar (phase 4b): a real parley settles the toll
# ---------------------------------------------------------------------------

def keeper_of(conn, structure_id):
    """(cid, name, roles) of the toll house's keeper — WORKS_AT first, fallback
    LOCATED_IN — the living staff whose roles name a Toll Keeper, else the first
    living occupant — or None. Read-only: backfill_structure_occupants makes one
    when the house stands empty (travel_api does that before a parley)."""
    if conn is None or not structure_id:
        return None
    try:
        if _wp is not None:
            workers = _wp.workers_or_located(conn, structure_id)
            keeper = next(
                (w for w in workers if any("Toll Keeper" in str(x) for x in (w.get("roles") or []))),
                workers[0] if workers else None,
            )
            return (keeper["id"], keeper.get("name") or "", list(keeper.get("roles") or [])) if keeper else None
        res = conn.execute(
            "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
            "RETURN c.id, c.name, c.roles, coalesce(c.is_dead, false) ORDER BY c.id",
            {"s": structure_id})
        rows = []
        while res.has_next():
            rows.append(res.get_next())
    except Exception as e:
        print(f"[tolls] keeper lookup skipped ({structure_id}): {e}")
        return None
    alive = [r for r in rows if not r[3]]
    keeper = next((r for r in alive if any("Toll Keeper" in str(x) for x in (r[2] or []))),
                  alive[0] if alive else None)
    return (keeper[0], keeper[1], list(keeper[2] or [])) if keeper else None


# The toll flag on pending_event["toll_outcome"] after a keeper parley:
#   refused  the default: pay or wait
#   haggled  pay the agreed (lower) price or wait
#   paid     the coin was handed over in the talk: ride through
#   free     the keeper waived it: ride through
#   bribed   the keeper pocketed a bribe: ride through, the treasury gets nothing
#   fight    PLACEHOLDER — pay double or turn back, and the lord hears of it
# free, bribed, paid and fight are SETTLED: nothing later in the talk moves
# them (a coin handed over after a waiver or a bribe is a gift). Haggling
# only ever lowers the price.
SETTLED_OUTCOMES = ("free", "bribed", "paid", "fight")
_TALK_WINS = ("persuasion", "deception", "seduction", "intimidation")
_GOOD_BANDS = ("success", "partial_success")
HAGGLE_FACTOR = {"success": 0.5, "partial_success": 0.75}


def fresh_outcome(per_head):
    """The flag as a keeper parley opens: refused at the house's rate."""
    return {"outcome": "refused", "base_per_head": int(per_head),
            "per_head": int(per_head), "paid_in": 0}


def owed(state, heads):
    """Pence the whole party owes at the flag's price (a haggled price is
    per head and may be fractional; the total rounds up)."""
    ph = float((state or {}).get("per_head") or 0)
    return max(0, int(math.ceil(ph * max(0, int(heads)) - 1e-9)))


def next_outcome(state, roll=None, violence=False):
    """The flag after one keeper turn's dice (pure). `roll` is the turn's
    challenge {ctype, band, ...} (parley_turn._run_challenge), `violence`
    whether a blow was settled on the keeper."""
    st = dict(state or {})
    if st.get("outcome") in SETTLED_OUTCOMES:
        return st
    ctype = (roll or {}).get("ctype")
    band = (roll or {}).get("band")
    if violence or ctype == "violence":
        st["outcome"] = "fight"
    elif ctype == "intimidation" and band == "full_failure":
        st["outcome"] = "fight"
    elif ctype in _TALK_WINS and band in _GOOD_BANDS:
        st["outcome"] = "free"
    elif ctype == "bribery" and band in _GOOD_BANDS:
        st["outcome"] = "bribed"
    elif ctype == "haggle" and band in _GOOD_BANDS:
        base = float(st.get("base_per_head") or st.get("per_head") or 0)
        agreed = round(base * HAGGLE_FACTOR[band], 2)
        cur = float(st.get("per_head") if st.get("per_head") is not None else base)
        st["per_head"] = min(cur, agreed)
        st["outcome"] = "haggled"
    return st


def settle_payment(state, coin_in, heads):
    """Coin the party handed the keeper this turn, counted toward the toll
    (pure). Returns (state, credit): once what was handed over reaches what
    is owed, the flag is "paid" and `credit` is the toll the keeper must pass
    on to the county's treasury (anything above it is his tip). A coin handed
    over after the toll was settled is a gift: credit 0."""
    st = dict(state or {})
    coin_in = max(0, int(coin_in or 0))
    if st.get("outcome") in SETTLED_OUTCOMES or not coin_in:
        return st, 0
    st["paid_in"] = int(st.get("paid_in") or 0) + coin_in
    due = owed(st, heads)
    if st["paid_in"] >= due:
        st["outcome"] = "paid"
        st["cost"] = due
        return st, due
    return st, 0


# ---------------------------------------------------------------------------
# Where the toll houses stand — pure, deterministic, shared by the world
# forge (poi_generator) and the probe (which mints them into an old world).
# ---------------------------------------------------------------------------

# Chance of a toll house at a site: base + slope x (wealth - 1), clamped.
# The wealth is the county's that holds the site (a bridge) or the richer of
# the two (a march). Starting constants from the plan; see the phase report.
KINGS_BRIDGE_P = (0.50, 0.15, 0.50, 0.95)
LOCAL_BRIDGE_P = (0.15, 0.10, 0.10, 0.50)
MARCH_P = (0.40, 0.15, 0.30, 0.90)

HOUSE_OFF_ROAD = 1.5        # map units: the house stands beside the road, not on it
BRIDGE_SET_BACK = 2.0       # ...at the bridge-end, not on the bridge
MARCH_INSET = 3.0           # ...a little inside the richer county's side of the border
SITE_DEDUP = 4.0            # one bridge is one site, however many roads share it

# Roads touching these carry the mountain pass; the pass has its own gates.
_PASS_TYPES = ("Mountain", "Highland Pass")
_NAME_WORDS = ("Old", "New", "High", "Low", "Upper", "Nether", "Stone", "Mill")
_ID_NS = uuid.uuid5(uuid.NAMESPACE_URL, "sovereign/tolls")


def _crc(s):
    return zlib.crc32(s.encode("utf-8")) & 0xFFFFFFFF


def _roll(key):
    """A deterministic draw in [0, 1) — never `random`: the forge's later
    draws must not move because a toll house was or was not raised."""
    return (_crc(key) % 10000) / 10000.0


def _chance(params, wealth):
    base, slope, lo, hi = params
    try:
        w = float(wealth)
    except (TypeError, ValueError):
        w = 1.0
    return max(lo, min(hi, base + slope * (w - 1.0)))


def _as_path(p):
    if isinstance(p, str):
        try:
            p = json.loads(p) if p else []
        except (TypeError, ValueError):
            return []
    out = []
    for pt in p or []:
        try:
            out.append((float(pt[0]), float(pt[1])))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _as_poly(p):
    if p is None:
        return None
    if hasattr(p, "contains"):
        return p
    from shapely.geometry import Polygon
    try:
        if isinstance(p, str):
            p = json.loads(p)
        ring = p[0] if p and isinstance(p[0][0], (list, tuple)) else p
        poly = Polygon(ring)
        return poly if poly.is_valid else poly.buffer(0)
    except Exception:
        return None


def _cum(path):
    cum = [0.0]
    for (ax, ay), (bx, by) in zip(path, path[1:]):
        cum.append(cum[-1] + math.hypot(bx - ax, by - ay))
    return cum


def _at(path, cum, s):
    """(point, unit tangent) at arc length s along the path."""
    s = max(0.0, min(cum[-1], s))
    for i in range(len(path) - 1):
        if cum[i + 1] >= s or i == len(path) - 2:
            seg = (cum[i + 1] - cum[i]) or 1e-9
            t = max(0.0, min(1.0, (s - cum[i]) / seg))
            (ax, ay), (bx, by) = path[i], path[i + 1]
            L = math.hypot(bx - ax, by - ay) or 1.0
            return (ax + (bx - ax) * t, ay + (by - ay) * t), ((bx - ax) / L, (by - ay) / L)
    (ax, ay) = path[-1]
    return (ax, ay), (1.0, 0.0)


def _beside(path, cum, s, side):
    """A point HOUSE_OFF_ROAD to one side of the road at arc length s."""
    (px, py), (tx, ty) = _at(path, cum, s)
    return px - ty * HOUSE_OFF_ROAD * side, py + tx * HOUSE_OFF_ROAD * side


def raise_toll_house(conn, county_id, token):
    """(PLAN_CT2 X2) The toll-house WORK finished: mint the house at the crossing `token` (crossings.site_token)
    exactly as the forge does - County -> Crossing -> Structure, blob.toll {kind, per_head (toll_rate by the
    county's wealth), edge, county}, "<County> Bridge" / "<County> Ferry" (a name word, then a number, when it
    is taken), the house at the bridge-end on the county's side, beside the road - so the routes, the keeper,
    the narration and the venues read it as any other. Re-checked first: a crossing tolled meanwhile (or a work
    finished twice) raises nothing. Never inside a transaction. Returns the house id, or None."""
    from db import crossings
    site = next((s for s in crossings.toll_sites(conn, county_id)[0] if s["token"] == token), None)
    if site is None:
        print(f"[tolls] toll house at {token} not raised: the crossing is tolled or gone")
        return None
    a, b = site["edge"]
    key = f"toll|built|{county_id}|{token}"
    xid = f"loc_{uuid.uuid5(_ID_NS, 'crossing|' + key)}"
    sid = f"loc_{uuid.uuid5(_ID_NS, 'house|' + key)}"
    if _first(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.id", {"i": sid}):
        return None
    cname, cblob, celev = (conn.execute("MATCH (c:LocationNode {id: $c}) RETURN c.name, c.blob, c.elevation",
                                        {"c": county_id}).get_next())
    path = None
    for u, v in ((a, b), (b, a)):
        p = _first(conn, "MATCH (x:LocationNode {id: $u})-[r:HAS_ROAD]->(y:LocationNode {id: $v}) "
                         "RETURN r.path ORDER BY r.travel_cost LIMIT 1", {"u": u, "v": v})
        if p:
            path = _as_path(p) if u == a else _as_path(p)[::-1]
            break
    x, y = float(site["x"]), float(site["y"])
    if path and len(path) >= 2:
        from shapely.geometry import LineString, Point
        cum = _cum(path)
        s0 = LineString(path).project(Point(x, y))
        ca, cb = (_first(conn, "MATCH (c:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $n}) WHERE c.type = "
                               "'County' RETURN c.id ORDER BY c.id LIMIT 1", {"n": e}) for e in (a, b))
        # the bridge-end on the county's side (the forge's rule); a road within one county: crc-keyed
        toward_b = (cb == county_id) if ca != cb else _crc(key + "|end") % 2 == 0
        s = max(0.0, min(cum[-1], s0 + (BRIDGE_SET_BACK if toward_b else -BRIDGE_SET_BACK)))
        x, y = _beside(path, cum, s, 1 if _crc(key + "|beside") % 2 == 0 else -1)
    noun = "Ferry" if site["toll_kind"] == "ferry" else "Bridge"
    base = cname or "The"
    cands = [f"{base} {noun}"] + [f"{base} {w} {noun}" for w in _NAME_WORDS] + [
        f"{base} {noun} {n}" for n in range(2, 40)]
    taken = {r[0] for r in _rows_of(conn, "MATCH (n:LocationNode) WHERE n.name IN $ns RETURN n.name",
                                    {"ns": cands + [f"{c} Toll House" for c in cands]})}
    name = next((c for c in cands if c not in taken and f"{c} Toll House" not in taken), f"{base} {noun} {sid[-6:]}")
    # (every STRING column written literally in each CREATE: Kuzu law, a NULL string column on CREATE corrupts the
    # column; null_insert_probe reads the statement text, so no shared fragment)
    prm = {"x": float(x), "y": float(y), "e": float(celev or 0.0)}
    house_blob = {"kind": TOLL_HOUSE_SUBCATEGORY, "charter_subcategory": TOLL_HOUSE_SUBCATEGORY,
                  "toll": {"kind": site["toll_kind"], "per_head": toll_rate(site["toll_kind"], county_wealth(cblob)),
                           "edge": [a, b], "county": county_id}}
    conn.execute("CREATE (l:LocationNode {id: $id, name: $n, type: $t, width: 40.0, height: 40.0, blob: '', "
                 "x: $x, y: $y, elevation: $e, local_x: 50.0, local_y: 50.0, z_level: 0, polygon: '', footprint: '', "
                 "visual_buildings: '', visual_roads: ''})", dict(prm, id=xid, n=name, t=CROSSING_TYPE))
    conn.execute("CREATE (l:LocationNode {id: $id, name: $n, type: 'Structure', width: 10.0, height: 10.0, "
                 "blob: $b, x: $x, y: $y, elevation: $e, local_x: 50.0, local_y: 50.0, z_level: 0, polygon: '', "
                 "footprint: '', visual_buildings: '', visual_roads: ''})",
                 dict(prm, id=sid, n=f"{name} Toll House", b=json.dumps(house_blob)))
    for f, t in ((county_id, xid), (xid, sid)):
        conn.execute("MATCH (a:LocationNode {id: $f}), (b:LocationNode {id: $t}) CREATE (a)-[:CONTAINS]->(b)",
                     {"f": f, "t": t})
    try:
        from db import travel_routing
        travel_routing.roads_changed()      # every long-lived route engine reloads its toll edges
    except Exception as exc:
        print(f"[tolls] route engines not told of {sid}: {exc}")
    return sid


def _rows_of(conn, q, params):
    res = conn.execute(q, params)
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def plan_toll_sites(roads, rivers, counties, node_county, node_type,
                    county_duchy=None, duchy_kingdom=None, registry=None, tokens=None,
                    river_net=None, crossing_rule=1):
    """Plan every toll house of a world. Returns (nodes, edges): the Crossing
    and Structure node dicts and their CONTAINS edges, in the forge's own
    shapes (population_engine inserts them like any POI).

    roads         HAS_ROAD edge dicts {from, to, travel_cost, path}; both
                  directions may be given — each unordered pair counts once.
    rivers        river paths ([[x, y], ...] or their JSON).
    counties      {id, name, wealth, polygon, elevation} — polygon a shapely
                  Polygon or its coordinate ring(s).
    node_county   road endpoint id -> county id.
    node_type     road endpoint id -> LocationNode type.
    county_duchy, duchy_kingdom   the de jure nesting, for the marches.

    Draws NOTHING from `random` or `np.random`: every choice is crc32-keyed
    on the road's endpoint ids (and the crossing's index), and ids are uuid5
    of the same keys, so the same world always raises the same houses and the
    forge's later draws never move.

    Sites, in order (one toll house per road at most, one per bridge):
      1. marches — a King's Road (cost 1, Fortification to Fortification of
         two counties) whose counties lie in different duchies or kingdoms:
         the house stands just inside the richer county, MARCH_P by its wealth;
      2. bridges — a road (any but the mountain pass) crossing a river: one
         crossing per road is the candidate (crc-picked when it crosses more
         than once), a bridge another road already put forward is the same
         bridge, and the chance is KINGS_BRIDGE_P / LOCAL_BRIDGE_P by the
         wealth of the county holding the crossing.

    crossing_rule >= 2 (with river_net, a settlement_setting.Rivers; PLAN_CT2 X1): the crossing's kind follows
    db/crossings.crossing_kind by the river's width there and the road's class - a ford is no candidate, a bridge
    keeps the bridge toll, a ferry's house is a 'ferry' fare ("<name> Ferry Toll House"). Without it every
    crossing is a bridge, as every older world's was.
    """
    from db import crossings as _cx
    rule2 = int(crossing_rule or 0) >= 2 and river_net is not None
    from shapely.geometry import LineString, Point

    # tokens: node id -> a stable string (a position) that stands for the id in every sort and crc key,
    # so two forges of one seed (uuid4 ids, minted afresh) raise the same houses. None: the id itself.
    tokens = tokens or {}

    def _t(i):
        return tokens.get(i, i)

    county_duchy = county_duchy or {}
    duchy_kingdom = duchy_kingdom or {}
    cinfo = {}
    for c in counties or []:
        cinfo[c["id"]] = {
            "name": c.get("name") or "The",
            "wealth": float(c.get("wealth") or 1.0),
            "poly": _as_poly(c.get("polygon")),
            "elevation": float(c.get("elevation") or 0.0),
        }

    # Unordered road edges, oriented from the lesser id.
    edges = {}
    for r in roads or []:
        u, v = r.get("from"), r.get("to")
        if not u or not v or u == v:
            continue
        if node_type.get(u) in _PASS_TYPES or node_type.get(v) in _PASS_TYPES:
            continue
        a, b = (u, v) if _t(u) < _t(v) else (v, u)
        try:
            cost = int(r.get("travel_cost") or 1)
        except (TypeError, ValueError):
            cost = 1
        prev = edges.get((a, b))
        if prev is not None and prev["cost"] <= cost:
            continue
        path = _as_path(r.get("path"))
        if len(path) < 2:
            continue
        if u != a:
            path = path[::-1]
        ca, cb = node_county.get(a), node_county.get(b)
        if ca not in cinfo or cb not in cinfo:
            continue
        kings = (cost == 1 and node_type.get(a) == "Fortification"
                 and node_type.get(b) == "Fortification" and ca != cb)
        edges[(a, b)] = {"a": a, "b": b, "cost": cost, "path": path,
                         "ca": ca, "cb": cb, "kings": kings}

    def _dist(cid, x, y):
        poly = cinfo[cid]["poly"]
        if poly is None:
            return float("inf")
        try:
            return 0.0 if poly.contains(Point(x, y)) else poly.distance(Point(x, y))
        except Exception:
            return float("inf")

    def _richer(e, key):
        ca, cb = e["ca"], e["cb"]
        wa, wb = cinfo[ca]["wealth"], cinfo[cb]["wealth"]
        if wa != wb:
            return ca if wa > wb else cb
        return ca if _crc(key) % 2 == 0 else cb

    sites = []          # accepted: {kind, edge, county, x, y, key}
    tolled = set()      # edges that already carry a toll house
    seen_pts = []       # every site put forward (a bridge is rolled once)

    # 1. Marches.
    for (a, b) in sorted(edges, key=lambda k: (_t(k[0]), _t(k[1]))):
        e = edges[(a, b)]
        if not e["kings"]:
            continue
        da, db_ = county_duchy.get(e["ca"]), county_duchy.get(e["cb"])
        ka, kb = duchy_kingdom.get(da), duchy_kingdom.get(db_)
        if not ((da and db_ and da != db_) or (ka and kb and ka != kb)):
            continue
        key = f"toll|march|{_t(a)}|{_t(b)}"
        side_c = _richer(e, key + "|side")
        path, cum = e["path"], _cum(e["path"])
        if cum[-1] <= 0:
            continue
        # Where the road leaves the first county: the first vertex nearer
        # the second county, refined by halving along its segment.
        def _second(pt):
            return _dist(e["cb"], pt[0], pt[1]) < _dist(e["ca"], pt[0], pt[1])
        border_s = cum[-1] / 2.0
        for i in range(1, len(path)):
            if _second(path[i]):
                lo, hi = cum[i - 1], cum[i]
                for _ in range(12):
                    mid = (lo + hi) / 2.0
                    if _second(_at(path, cum, mid)[0]):
                        hi = mid
                    else:
                        lo = mid
                border_s = (lo + hi) / 2.0
                break
        s = border_s + (MARCH_INSET if side_c == e["cb"] else -MARCH_INSET)
        s = max(0.0, min(cum[-1], s))
        side = 1 if _crc(key + "|beside") % 2 == 0 else -1
        x, y = _beside(path, cum, s, side)
        seen_pts.append((x, y))
        if _roll(key) >= _chance(MARCH_P, cinfo[side_c]["wealth"]):
            continue
        sites.append({"kind": "road", "edge": (a, b), "county": side_c,
                      "x": x, "y": y, "key": key})
        tolled.add((a, b))

    # 2. Bridges.
    river_lines = []
    for rp in rivers or []:
        pts = _as_path(rp)
        if len(pts) >= 2:
            line = LineString(pts)
            river_lines.append((line, line.bounds))
    candidates = []
    for (a, b) in sorted(edges, key=lambda k: (0 if edges[k]["kings"] else 1, _t(k[0]), _t(k[1]))):
        e = edges[(a, b)]
        crossings = _cx.road_hits(LineString(e["path"]), river_lines)
        kinds = ["bridge"] * len(crossings)
        if rule2:
            # (X1) the one rule: a ford takes no toll; a ferry's is a fare
            kinds = [_cx.plan_kind(_cx.crossing_kind(_cx.width_at(river_net, x, y) or 0.0,
                                                     "kings" if e["kings"] else "local")) for _s, x, y in crossings]
            keep = [i for i, kd in enumerate(kinds) if kd != "ford"]
            crossings, kinds = [crossings[i] for i in keep], [kinds[i] for i in keep]
        if not crossings:
            continue
        k = _crc(f"toll|bridge-pick|{_t(a)}|{_t(b)}") % len(crossings)
        candidates.append((e, k, crossings[k], kinds[k]))

    for e, k, (s0, bx, by), ckind in candidates:
        a, b = e["a"], e["b"]
        if any(math.hypot(bx - px, by - py) < SITE_DEDUP for px, py in seen_pts):
            continue
        seen_pts.append((bx, by))
        if (a, b) in tolled:
            continue
        key = f"toll|bridge|{_t(a)}|{_t(b)}|{k}"
        # The county holding the crossing: the nearer of the road's two
        # (a crossing on the border itself goes to the richer).
        da_, db_ = _dist(e["ca"], bx, by), _dist(e["cb"], bx, by)
        if e["ca"] == e["cb"] or abs(da_ - db_) < 1e-6:
            holder = _richer(e, key + "|holder")
        else:
            holder = e["ca"] if da_ < db_ else e["cb"]
        chance = _chance(KINGS_BRIDGE_P if e["kings"] else LOCAL_BRIDGE_P,
                         cinfo[holder]["wealth"])
        if _roll(key) >= chance:
            continue
        path, cum = e["path"], _cum(e["path"])
        # The house stands at the bridge-end on the holder's side.
        if e["ca"] == e["cb"]:
            toward_b = _crc(key + "|end") % 2 == 0
        else:
            toward_b = holder == e["cb"]
        s = s0 + (BRIDGE_SET_BACK if toward_b else -BRIDGE_SET_BACK)
        s = max(0.0, min(cum[-1], s))
        side = 1 if _crc(key + "|beside") % 2 == 0 else -1
        x, y = _beside(path, cum, s, side)
        sites.append({"kind": ckind, "edge": (a, b), "county": holder,
                      "x": x, "y": y, "key": key})
        tolled.add((a, b))

    # Names and nodes, in the order the sites were raised. With a place-name
    # registry (a new world's forge, db/place_names.py) a name already taken
    # ANYWHERE in the world is skipped like one used here, and both the
    # crossing's and its house's names are claimed.
    nodes, out_edges, used = [], [], set()

    def _free(nm):
        if nm in used:
            return False
        return registry is None or not (registry.taken(nm) or registry.taken(f"{nm} Toll House"))

    for site in sites:
        c = cinfo[site["county"]]
        noun = {"road": "March", "ferry": "Ferry"}.get(site["kind"], "Bridge")
        name = f"{c['name']} {noun}"
        if not _free(name):
            start = _crc(site["key"] + "|name") % len(_NAME_WORDS)
            name = None
            for j in range(len(_NAME_WORDS)):
                cand = f"{c['name']} {_NAME_WORDS[(start + j) % len(_NAME_WORDS)]} {noun}"
                if _free(cand):
                    name = cand
                    break
            n = 2
            while name is None or not _free(name):
                name = f"{c['name']} {noun} {n}"
                n += 1
        used.add(name)
        if registry is not None:
            registry.reserve(name)
            registry.reserve(f"{name} Toll House")
        xid = f"loc_{uuid.uuid5(_ID_NS, 'crossing|' + site['key'])}"
        sid = f"loc_{uuid.uuid5(_ID_NS, 'house|' + site['key'])}"
        a, b = site["edge"]
        rate = toll_rate(site["kind"], c["wealth"])
        common = {"x": site["x"], "y": site["y"], "elevation": c["elevation"],
                  "local_x": 50.0, "local_y": 50.0, "z_level": 0}
        nodes.append({"id": xid, "name": name, "type": CROSSING_TYPE,
                      "width": 40.0, "height": 40.0, **common})
        nodes.append({"id": sid, "name": f"{name} Toll House", "type": "Structure",
                      "width": 10.0, "height": 10.0, **common,
                      "blob": {"kind": TOLL_HOUSE_SUBCATEGORY,
                               "charter_subcategory": TOLL_HOUSE_SUBCATEGORY,
                               "toll": {"kind": site["kind"], "per_head": rate,
                                        "edge": [a, b], "county": site["county"]}}})
        out_edges.append({"type": "CONTAINS", "from": site["county"], "to": xid})
        out_edges.append({"type": "CONTAINS", "from": xid, "to": sid})
    return nodes, out_edges
