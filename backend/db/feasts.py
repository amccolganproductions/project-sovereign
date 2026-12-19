"""
feasts — the ONE feast mechanic, and the weddings and dowries that ride on it
(scarcity P4, plan v2.6 / v2.10: "feasts and marriages majorly expensive ... a
great money and food sink").

TIERS - modest / customary / grand / lavish. The host picks. A feast costs
COIN (TIER_COIN, spent for good: cooks, singers, cloth, candles) AND FOOD out of
the seat county's store (heads x person-days a head x the tier's table, a share
of it ale; a grand or lavish feast opens its board to the county, and wine and
spices are drawn from the store when it holds them, else bought at 1.5 x base
and added to the coin). A tier the chest or the store cannot meet is REFUSED
with the highest tier that can be (`max_tier`); an NPC host, and the Span, step
down instead.

THE PAYOFF is not a new prestige system (user, 10-24): it is
  * the guests' (the fort's household and the nobles present), the vassal
    rulers' and, at a wedding, the other house's OPINION of the host, scaling
    with the tier;
  * RANK EXPECTATIONS - each rank expects a tier (EXPECTED: a count customary,
    a duke and a king grand, an emperor lavish, a knight or a landless noble
    modest). Below it is an insult (negative opinion, never diminished), at it
    is +, above it ++;
  * grand and lavish open the board to the county: the folk eat, unrest falls;
  * the DEED, minted through life_deeds and judged by every guest through the one
    door (virtues.judge, via DEED_VIRTUES): the generous (and the proud) approve
    lavishness, the temperate and the pious frown. A feast while a demesne county
    is in dearth or famine is `feast_in_dearth` instead: unrest +5 there, and the
    compassionate and the temperate hold it against him;
  * the OCCASION flavours it (a holy day: the host's piety and the clergy; a
    victory: the marshal's men; a knighting: the knights; an honoured guest).
DIMINISHING RETURNS: each feast of the same host inside DIM_DAYS gives less
opinion (halved, then quartered) and less relief, but a lord may always feast an
occasion. An insult is not diminished.

WEDDINGS - the wedding feast is a feast of the host's chosen tier through this
module; the host is the house that pays the dowry. A DOWRY is named in the match
offer, frozen at the betrothal (state["sinks"]["bet"]), and paid house to house
at the wedding with purse.transfer (never minted); a short purse pays what it
has and the receiving house takes a slight (-15 opinion, -5 esteem through
virtues.judge). World-gen and village betrothals carry no dowry.

STATE lives in finance_state["sinks"] (this module and npc_sinks are its only
writers): {"bet": {"a|b": terms}, "hist": {host: [[day, occasion, tier], ..]},
"month": int}. Replay safety: the monthly step has a monotonic month cursor, a
feast the same host holds the same day for the same occasion is refused, and
every coin movement carries a keyed ledger id.

NO CANNED VOICE: every line here is narration (the ledger, the tidings), never a
soul's spoken word. Constants are starting values for the balance sim.
"""
import math
import os
import zlib

from db import econ_catalog as ec
from db import pass_memo
from db import purse as purse_mod

TIERS = ("modest", "customary", "grand", "lavish")
TIER_COIN = {"modest": 120, "customary": 360, "grand": 960, "lavish": 2400}   # scarcity v2.6, pence a feast
TIER_PD = {"modest": 1, "customary": 2, "grand": 3, "lavish": 5}              # food person-days a head at the hall
ALE_SHARE = 0.25                 # of the food drawn, asked first as ale casks (the rest in the eating order)
OPEN_SHARE = {"grand": 0.25, "lavish": 0.60}      # of the seat county's folk fed at a grand / lavish board
OPEN_PD = {"grand": 1.0, "lavish": 2.0}           # person-days a head for those folk
WINE_PER_HEAD = {"grand": 0.08, "lavish": 0.2}   # casks of wine a hall head
SPICE_PER_HEAD = {"lavish": 0.05}                # boxes of spice a hall head
FOOD_CAP_SHARE = 0.15            # a feast may take at most this share of the seat store's food ...
FOOD_CAP_DEARTH = 0.05           # ... and this in a county that is in dearth or famine
HEADS_FLOOR = {"Count": 14, "Duke": 30, "King": 60, "Emperor": 100, "Noble": 6}   # a hall is never fewer
GUEST_CAP = 40                   # souls of the fort counted as guests (the rest are the household's servants)
OPINION_CAP = 24                 # guests whose opinion/esteem is moved (deterministic, sorted)
VASSAL_CAP = 12                  # vassal rulers whose opinion is moved
KNOWER_CAP_NPC = 12              # an NPC feast's deed is told to this many guests

EXPECTED = {"Count": 1, "Duke": 2, "King": 2, "Emperor": 3}    # v2.10 rank expectations (tier index); else 0
TIER_OPINION = (1, 3, 6, 10)     # opinion a guest gains at the tier before diminishing and the rank step
INSULT_STEP = 4                  # opinion lost a step BELOW the rank's expected tier
OVER_STEP = 2                    # extra opinion a step ABOVE it
OTHER_HOUSE_MULT = 2             # the other house at a wedding feels it twice over
FLAVOUR_BONUS = 3                # an occasion's own people (knights at a knighting, ...)
GUEST_OF_HONOUR_BONUS = 5
DIM_DAYS = 90                    # v2.10 #2: a feast within ~3 months of the last gives less
DIM_MULT = (1.0, 0.5, 0.25)      # opinion multiplier for the 1st, 2nd, 3rd+ feast in the window
UNREST_OPEN = {"grand": -2, "lavish": -4}    # the seat county's unrest, folk fed at the board
UNREST_DEARTH = 5                # a feast in a hungry county (v2.6)
PIETY_HOLY = (1, 2, 3, 4)        # host piety a holy-day feast gives, by tier
HIST_KEEP = 8

OCCASIONS = ("feast", "holy_day", "victory", "knighting", "guest", "wedding", "coronation", "span")
PICKER_OCCASIONS = ("feast", "holy_day", "victory", "knighting", "guest")
FEAST_DEEDS = {"modest": "feast_modest", "customary": "feast", "grand": "feast_grand",
               "lavish": "feast_lavish"}
DEARTH_DEED = "feast_in_dearth"
_WHAT = {"modest": "a plain supper", "customary": "a feast", "grand": "a great feast",
         "lavish": "a lavish feast"}
_WHAT_WEDDING = {"modest": "a plain wedding supper", "customary": "a wedding feast",
                 "grand": "a great wedding feast", "lavish": "a lavish wedding feast"}
_WHAT_CORONATION = {"modest": "a plain coronation supper", "customary": "a coronation feast",
                    "grand": "a great coronation feast", "lavish": "a lavish coronation feast"}

# --- dowries (v2.10 #4) ------------------------------------------------------
DOWRY_MONTHS = 3                 # the suggested dowry: this many months of the paying house's income
TIER_INCOME = {"Count": 650, "Duke": 1800, "King": 4000, "Emperor": 9000, "Noble": 150}   # a month's intake when none is recorded
DOWRY_SLIGHT_OPINION = -15       # the receiving house, when a dowry is not paid in full
DOWRY_SLIGHT_ESTEEM_W = 0.85     # judge() weight: ESTEEM_STEP 6 x 0.85 = 5
DOWRY_SLIGHT_ESTEEM = -5
DOWRY_TERM_LO, DOWRY_TERM_HI = -0.15, 0.20   # the acceptance term's range (a dowry of 0 .. ~2.3 x the expected)
DOWRY_TERM_K = 0.15
DOWRY_ASK_HI = 1.0               # the worst the acceptance term can be when the receiver is asked to pay
DOWRY_PLAYER_ASK_CAP = 0.6       # an AI never asks (or offers) more than this share of the payer's chest
WEDDING_DEFAULT_SHARE = 0.25     # an unchosen wedding tier costs at most this share of the player's chest
WEDDING_NOTICE_DAYS = 45         # the lord is told of a wedding this many days ahead

# The bisect switch for the balance sim ("total coin should fall relative to the run
# without sinks"): NPC feasts, endowments, AI dowries and wedding feasts are all off.
# Never set in play. The player's own feasts and endowments are his choice and stay.
SINKS_OFF = os.environ.get("SOVEREIGN_SINKS_OFF", "0") == "1"

_TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}


def h01(key):
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def tier_index(tier):
    try:
        return TIERS.index(tier)
    except ValueError:
        return 1


def tier_name(i):
    return TIERS[max(0, min(len(TIERS) - 1, int(i)))]


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def sinks_state(fin_state):
    """finance_state["sinks"] (created on first use; never replaced)."""
    s = fin_state.setdefault("sinks", {})
    s.setdefault("bet", {})
    s.setdefault("hist", {})
    s.setdefault("month", 0)
    return s


def pair_key(a, b):
    return "|".join(sorted((str(a), str(b))))


def feasts_recent(fin_state, host, day):
    """Feasts (not weddings/coronations) this host held in the last DIM_DAYS, newest last."""
    rows = (sinks_state(fin_state)["hist"].get(host) or [])
    return [r for r in rows if r[1] not in ("wedding", "coronation") and int(day) - int(r[0]) < DIM_DAYS]


def dim_mult(fin_state, host, day):
    n = len(feasts_recent(fin_state, host, day))
    return DIM_MULT[min(n, len(DIM_MULT) - 1)]


def _remember(fin_state, host, day, occasion, tier):
    rows = sinks_state(fin_state)["hist"].setdefault(host, [])
    rows.append([int(day), str(occasion), str(tier)])
    del rows[:-HIST_KEEP]


# ---------------------------------------------------------------------------
# The house: who pays, where the store is
# ---------------------------------------------------------------------------

def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id")
    return row[0] if row else None


def titles_snapshot(conn):
    """{holder cid: [(title id, tier, gold, capital location id)]} for every held title -
    ONE bulk read for the monthly step."""
    out, seen = {}, set()
    for tid, tier, gold, holder, cap in _rows(
            conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "OPTIONAL MATCH (t)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                  "RETURN t.id, t.tier, coalesce(t.gold, 0), h.id, l.id "
                  "ORDER BY h.id, t.id, l.id"):
        # (a duplicated edge returns a title twice: its chest is counted once - the
        # same guard finance_engine._bulk_world has in its setdefault)
        if (holder, tid) in seen:
            continue
        seen.add((holder, tid))
        out.setdefault(holder, []).append((tid, tier or "Count", int(gold), cap or ""))
    return out


def home_ground(conn, cid):
    """(county id, fort id) a landless soul lives in: his home place, else where he stands, walked up
    CONTAINS (it nests; LOCATED_IN does not). The county is NOT checked against the economy here
    (seat_county does that); the fort is '' when his home is no part of a fortification (a burgess's
    house in a town: he has no hall of peers to seat). Never raises; ('', '') when nothing is found."""
    county, fort = "", ""
    try:
        from db import deeds, knights
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": cid})
        places = [row[0]] if row and row[0] else []
        there = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                           "RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
        if there and there[0]:
            places.append(there[0])
        for p in places:
            if not county:
                county = deeds.county_of_place(conn, p) or ""
            if not fort:
                fort = knights.fort_of_node(conn, p) or ""
            if county and fort:
                break
    except Exception as exc:
        print(f"[feasts] home ground of {cid} unread: {exc}")
    return county, fort


def house_of(conn, cid, snap=None, fin_state=None):
    """The household of ruler `cid` as the feast and the dowry see it:
    {cid, rank ('Count'.. or 'Noble' for a landless soul), top, pool (the chest's
    endpoints, the county titles first - the monthly account's rule), chest_d,
    counties [(title id, county id)], cands (capital ids the seat county is chosen
    from), fort}. A soul who holds no title pays out of his own purse. A landless soul who has bought
    a MANOR (petitions.grant_manor) also carries "manor" - the manor Structure, the place his feast is
    held and its deed is placed; his board of guests stays the household he lives among (the manor has
    no household of its own). `fin_state` is the finance_state a pass already holds (else the saved one
    is read, for a landless soul only)."""
    rows = snap.get(cid) if snap is not None else None
    if rows is None:
        rows = [(r[0], r[1] or "Count", int(r[2]), r[3] or "") for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "OPTIONAL MATCH (t)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                  "RETURN t.id, t.tier, coalesce(t.gold, 0), l.id ORDER BY t.id, l.id", {"c": cid})]
        rows = list({r[0]: r for r in reversed(rows)}.values())      # one row a title (duplicated edges)
        rows.sort(key=lambda r: r[0])
    h = {"cid": cid, "rank": "Noble", "top": "", "pool": [], "chest_d": 0,
         "counties": [], "cands": [], "fort": ""}
    if not rows:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
        h["pool"] = [("char", cid)]
        h["chest_d"] = int(row[0]) if row else 0
        # A landless host (a rich councillor, a miser, a burgess) feasts where he LIVES (v2.19 item 6):
        # his table draws on his home county's store and his peers are the fort's household. Without
        # this his feast was coin only, with no guests, no opinion and no witnesses to the deed.
        county, fort = home_ground(conn, cid)
        h["cands"] = [county] if county else []
        h["fort"] = fort
        h["landless"] = True
        try:
            from db import petitions
            # (without a state in hand, look for a Structure naming him its owner first: the saved state is a big read)
            if fin_state is not None or _one(
                    conn, "MATCH (s:LocationNode) WHERE s.id STARTS WITH 'manor_' AND s.blob CONTAINS $o "
                          "RETURN s.id ORDER BY s.id LIMIT 1", {"o": f'"owner_cid": "{cid}"'}):
                mrec = petitions.manor_of(conn, cid, fin_state)
                if mrec and mrec.get("structure"):
                    h["manor"] = str(mrec["structure"])
        except Exception as exc:
            print(f"[feasts] manor of {cid} unread: {exc}")
        return h
    top = max(rows, key=lambda r: (_TIER_ORDER.get(r[1], 0), r[0]))
    h["rank"] = top[1] if top[1] in _TIER_ORDER else "Count"
    h["top"] = top[0]
    ordered = sorted(rows, key=lambda r: (_TIER_ORDER.get(r[1], 0), r[0]))
    h["pool"] = [("title", r[0]) for r in ordered]
    h["chest_d"] = sum(int(r[2]) for r in rows)
    h["counties"] = [(r[0], r[3]) for r in ordered if r[1] == "Count" and r[3]]
    h["cands"] = [top[3]] + [c for _t, c in h["counties"]]
    return h


def seat_county(h, econ_st):
    """The econ county whose store feeds the host's table: his top title's capital
    when the economy keeps it, else the first of his Count titles' counties."""
    counties = (econ_st or {}).get("counties") or {}
    for c in h.get("cands") or []:
        if c and c in counties:
            return c
    return ""


def pay_county(conn, h, seat, econ_st):
    """The county whose folk a feast's coin reaches: the seat that feeds his table, else - a host
    whose titles name no county the economy keeps (a landless soul; a duke whose capital is a
    duchy) - the county his home lies in, else the one he stands in. "" when none can be found
    (the coin then stays with the host: it is not burned). A landless host's seat county is now his
    home county (house_of, v2.19), so this fallback serves only a host whose home county the
    economy does not keep; quote's `no_store` then still applies."""
    if seat:
        return seat
    counties = (econ_st or {}).get("counties") or {}
    if "home_county" not in h:
        h["home_county"] = ""
        try:
            from db import deeds
            row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')",
                       {"c": h["cid"]})
            places = [row[0]] if row and row[0] else []
            there = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                               "RETURN l.id ORDER BY l.id LIMIT 1", {"c": h["cid"]})
            if there and there[0]:
                places.append(there[0])
            for p in places:
                cty = deeds.county_of_place(conn, p)
                if cty and cty in counties:
                    h["home_county"] = cty
                    break
                if cty and not h["home_county"]:
                    h["home_county"] = cty      # kept for the next call; not in THIS econ state
        except Exception:
            h["home_county"] = ""
    c = h["home_county"]
    return c if c and c in counties else ""


def seat_fort(conn, h):
    if h.get("fort"):
        return h["fort"]
    if h.get("top"):
        try:
            from db import finance_engine as fe
            h["fort"] = fe._seat_fort(conn, h["top"]) or ""
        except Exception:
            h["fort"] = ""
    return h["fort"]


def chest_of(conn, h):
    """Fresh pence across the house's chest (title balances / own purse)."""
    from db import purse
    return sum(purse.balance(conn, ep) for ep in h["pool"])


def pay_out(conn, h, amount, why, key, day, partial=False, to=None, econ_st=None):
    """Spend `amount` out of the house's chest. All or nothing unless `partial`. Returns the
    pence actually spent. `to` is where it goes (scarcity v2.15 B): a purse.FOLK or purse.CHURCH
    endpoint ((kind, county_id)) named with the `econ_st` the caller holds - the cooks, the
    purveyors, the minstrels and the vintners are the county's folk; an endowment is the
    church's. With `to` unset, or its county not in `econ_st` (a landless host), the coin leaves
    the map as it always did."""
    from db import purse
    amount = int(amount)
    if amount <= 0:
        return 0
    if to is not None and (not isinstance(econ_st, dict)
                           or to[1] not in (econ_st.get("counties") or {})):
        to = None
    have = chest_of(conn, h)
    if have < amount and not partial:
        return 0
    want = min(amount, have)
    paid = 0
    for i, ep in enumerate(h["pool"]):
        if paid >= want:
            break
        bal = purse.balance(conn, ep)
        take = min(bal, want - paid)
        if take <= 0:
            continue
        paid += purse.transfer(conn, ep, to, take, why, partial=True,
                               key=f"{key}|{i}", day_ord=int(day), econ_st=econ_st)
    h["chest_d"] = max(0, int(h.get("chest_d", 0)) - paid)
    return paid


def pay_house(conn, src_h, dst_h, amount, why, key, day):
    """Move `amount` (or what the payer holds) from one house to another - the
    dowry. Not minted: the sum leaves the payer's titles and lands on the payee's
    first. Returns the pence moved."""
    from db import purse
    amount = int(amount)
    if amount <= 0 or not dst_h.get("pool"):
        return 0
    dst = dst_h["pool"][-1]
    moved = 0
    for i, ep in enumerate(src_h["pool"]):
        if moved >= amount:
            break
        bal = purse.balance(conn, ep)
        take = min(bal, amount - moved)
        if take <= 0:
            continue
        moved += purse.transfer(conn, ep, dst, take, why, partial=True,
                                key=f"{key}|{i}", day_ord=int(day))
    src_h["chest_d"] = max(0, int(src_h.get("chest_d", 0)) - moved)
    dst_h["chest_d"] = int(dst_h.get("chest_d", 0)) + moved
    return moved


def fort_souls(conn, fort_id, exclude=()):
    """The living souls under the fort's roof (sorted, capped GUEST_CAP): the
    household and the nobles present - the default guests."""
    if not fort_id:
        return []
    try:
        from db import span_pursuits as sp
        souls = sp._fort_souls(conn, fort_id)
    except Exception:
        souls = []
    skip = set(exclude)
    return sorted(c for c in souls if c not in skip)[:GUEST_CAP]


def vassal_rulers(conn, top_tid, exclude=()):
    """Holders of titles that are de facto vassals of `top_tid` (sorted, capped)."""
    if not top_tid:
        return []
    skip = set(exclude)
    out = []
    for (cid,) in _rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode {id: $t}) "
                              "MATCH (h:Character)-[:HOLDS_TITLE]->(a) "
                              "WHERE coalesce(h.is_dead, false) = false RETURN DISTINCT h.id "
                              "ORDER BY h.id", {"t": top_tid}):
        if cid not in skip:
            out.append(cid)
    return out[:VASSAL_CAP]


def expected_tier(rank):
    return EXPECTED.get(rank, 0)


def income_estimate(h, fin_state=None):
    """A month's intake of the house, for the dowry's measure: the last three
    months the ruler AI recorded for his top title, else a figure by rank."""
    rec = ((((fin_state or {}).get("ruler_ai") or {}).get("rulers") or {})
           .get(h.get("top") or "") or {})
    hist = [int(x) for x in (rec.get("intake") or [])[-3:] if int(x) > 0]
    if hist:
        return int(sum(hist) / len(hist))
    return TIER_INCOME.get(h.get("rank") or "Noble", TIER_INCOME["Noble"])


# ---------------------------------------------------------------------------
# The quote and the feast
# ---------------------------------------------------------------------------

def _dearth_counties(econ_st, h):
    from db import econ
    out = []
    for ctid, county in h.get("counties") or []:
        if county and econ.band_of(econ_st, county) in (ec.BAND_DEARTH, ec.BAND_FAMINE):
            out.append((ctid, county))
    return out


def _seat_besieged(econ_st, seat, fort=""):
    """True when the seat county or seat fort is under siege (econ siege_cut / siege_forts)."""
    if not isinstance(econ_st, dict):
        return False
    from db import econ
    is_cut = getattr(econ, "is_siege_cut", lambda s, c: bool(c and c in (s.get("siege_cut") or ())))
    is_fort = getattr(econ, "is_fort_besieged", lambda s, f: bool(f and f in (s.get("siege_forts") or ())))
    return bool((seat and is_cut(econ_st, seat)) or (fort and is_fort(econ_st, fort)))


def _wine_spice(stock, heads, tier, barn_stock=None):
    """(wine need, spice need, wine held, spice held, bought pence=0); real barn + store only."""
    wine, spice = int(math.ceil(heads * WINE_PER_HEAD.get(tier, 0.0))), int(math.ceil(heads * SPICE_PER_HEAD.get(tier, 0.0)))
    b, s = (barn_stock if isinstance(barn_stock, dict) else {}), (stock if isinstance(stock, dict) else {})
    w_b, s_b = int(min(wine, math.floor(float(b.get("wine_cask", 0) or 0)))), int(min(spice, math.floor(float(b.get("spice_box", 0) or 0))))
    w_s, s_s = int(min(wine - w_b, math.floor(float(s.get("wine_cask", 0) or 0)))), int(min(spice - s_b, math.floor(float(s.get("spice_box", 0) or 0))))
    return wine, spice, w_b + w_s, s_b + s_s, 0


def quote(conn, h, tier, occasion="feast", *, econ_st, fin_state, day, guests=None,
          other_ranks=(), kind="feast"):
    """What a feast of `tier` would take and give, with nothing touched. `h` is the
    host's house_of(); `guests` the souls at the board (default: the fort's).
    Returns {tier, ok, reason, coin_d, bought_d, total_d, food_pd, heads_hall,
    heads_open, store_pd, chest_d, dearth (counties), expected, below, mult,
    seat, wine, spice, ...}. `ok` is False with `reason` 'siege' | 'chest' | 'store'."""
    from db import econ
    seat = seat_county(h, econ_st)
    fort = "" if h.get("landless") else seat_fort(conn, h)
    besieged = _seat_besieged(econ_st, seat, fort)
    stock = econ.county(econ_st, seat)["stock"] if seat else {}
    barn_stock = ((econ_st or {}).get("barns") or {}).get(fort) if fort else None
    dearth = _dearth_counties(econ_st, h) if econ_st else []
    if guests is None:
        guests = fort_souls(conn, seat_fort(conn, h), exclude=(h["cid"], _player_id(conn)))
    heads_hall = max(len(guests) + 1, HEADS_FLOOR.get(h["rank"], HEADS_FLOOR["Noble"]))
    people = int(econ._county_meta(econ_st, seat)[0]) if seat else 0
    in_dearth = bool(dearth)
    # (a landless host opens no board to the county: that is a lord's right, and his folk's to take)
    heads_open = 0 if (in_dearth or tier not in OPEN_SHARE or h.get("landless")) \
        else int(people * OPEN_SHARE[tier])
    hall_pd = int(math.ceil(heads_hall * TIER_PD[tier]))
    open_pd = int(math.ceil(heads_open * OPEN_PD.get(tier, 0.0)))
    pd = hall_pd + open_pd
    wine, spice, w_held, s_held, bought = _wine_spice(
        {} if besieged else stock, heads_hall, tier, barn_stock=barn_stock)
    coin = TIER_COIN[tier]
    barn_pd = ec.food_pd(barn_stock) if isinstance(barn_stock, dict) else 0
    store_pd = ec.food_pd(stock) if seat else 0
    need_store_pd = max(0, hall_pd - barn_pd) + open_pd
    cap = FOOD_CAP_DEARTH if in_dearth else FOOD_CAP_SHARE
    chest = int(h.get("chest_d", 0))
    exp = expected_tier(h["rank"])
    ti = tier_index(tier)
    mult = 1.0 if (kind == "wedding" or occasion in ("wedding", "coronation")) else dim_mult(fin_state, h["cid"], day)
    out = {"tier": tier, "ok": True, "reason": "", "coin_d": coin, "bought_d": bought,
           "total_d": coin + bought, "food_pd": pd, "hall_pd": hall_pd, "open_pd": open_pd,
           "barn_pd": barn_pd, "fort": fort, "heads_hall": heads_hall,
           "heads_open": heads_open, "store_pd": store_pd, "chest_d": chest,
           "dearth": [c for _t, c in dearth], "dearth_titles": [t for t, _c in dearth],
           "expected": tier_name(exp), "below": ti < exp, "above": ti > exp,
           "mult": mult, "seat": seat, "wine": wine, "spice": spice,
           "wine_held": w_held, "spice_held": s_held, "occasion": occasion,
           "guests": len(guests), "other_ranks": list(other_ranks)}
    if besieged:
        out.update(ok=False, reason="siege")
    elif chest < coin + bought:
        out.update(ok=False, reason="chest")
    elif (wine > w_held or spice > s_held) and (seat or isinstance(barn_stock, dict)):
        out.update(ok=False, reason="store")
    elif seat and need_store_pd > cap * store_pd:
        out.update(ok=False, reason="store")
    elif not seat and pd > 0:
        out["no_store"] = True          # a landless host: no county to feed it - coin only
    return out


def options(conn, h, occasion, *, econ_st, fin_state, day, guests=None, kind="feast"):
    """The four tiers quoted, the highest that can be held, and the expected tier -
    the player's menu (and the NPC's search)."""
    if guests is None:
        guests = fort_souls(conn, seat_fort(conn, h), exclude=(h["cid"], _player_id(conn)))
    quotes = [quote(conn, h, t, occasion, econ_st=econ_st, fin_state=fin_state, day=day,
                    guests=guests, kind=kind) for t in TIERS]
    ok = [q["tier"] for q in quotes if q["ok"]]
    return {"quotes": quotes, "max_tier": ok[-1] if ok else "",
            "expected": tier_name(expected_tier(h["rank"])),
            "recent": len(feasts_recent(fin_state, h["cid"], day)),
            "mult": quotes[0]["mult"], "chest_d": int(h.get("chest_d", 0))}


def _take_food_loop(take_fn, pd):
    """Shared ale-first + EAT_ORDER food draw returning person-days taken."""
    ale_per = float(ec.good_food_pd("ale_cask"))
    taken = take_fn("ale_cask", (pd * ALE_SHARE) / ale_per) * ale_per
    for g in ec.EAT_ORDER:
        per = float(ec.good_food_pd(g))
        if g != "ale_cask" and taken < pd and per > 0:
            taken += take_fn(g, (pd - taken) / per) * per
    return int(round(taken))


def _draw_barn_food(conn, econ_st, fort, pd):
    """Take up to `pd` person-days of hall food out of `fort`'s castle barn and sync larder."""
    from db import econ
    if not fort or pd <= 0 or not isinstance(econ_st, dict):
        return 0
    taken = _take_food_loop(lambda g, u: econ.barn_take(econ_st, fort, g, u), pd)
    if taken > 0 and conn is not None:
        try:
            sync = getattr(econ, "sync_larder", None)
            (sync(conn, econ_st, fort) if callable(sync) else conn.execute(
                "MATCH (l:LocationNode {id: $f}) SET l.larder = $v", {"f": fort, "v": int(econ.barn_food_pd(econ_st, fort))}))
        except Exception:
            pass
    return taken


def _draw_food(econ_st, seat, pd):
    """Take `pd` person-days of food out of the seat store: ale first, then EAT_ORDER."""
    from db import econ
    return _take_food_loop(lambda g, u: econ.take(econ_st, seat, g, u), pd) if (seat and pd > 0) else 0


def _roles_of(conn, cids):
    if not cids:
        return {}
    out = {}
    for cid, roles in _rows(conn, "MATCH (c:Character) WHERE c.id IN $i RETURN c.id, c.roles",
                            {"i": list(cids)}):
        out[cid] = " ".join(str(r).lower() for r in (roles or []))
    return out


def _flavour_group(conn, occasion, recips, honoured):
    """The souls an occasion especially pleases (a set of cids). An honoured guest has
    his own bonus (GUEST_OF_HONOUR_BONUS), whatever the occasion."""
    if occasion not in ("holy_day", "victory", "knighting", "coronation"):
        return set()
    want = {"holy_day": ("chaplain", "priest", "cleric", "bishop", "monk", "abbot", "imam", "rabbi"),
            "victory": ("marshal", "man-at-arms", "captain", "soldier", "guard", "sergeant"),
            "knighting": ("knight", "squire"),
            "coronation": ("duke", "count", "baron", "bishop", "chaplain", "priest",
                           "chancellor", "marshal", "steward", "knight")}[occasion]
    roles = _roles_of(conn, recips)
    return {c for c, r in roles.items() if any(w in r for w in want)}


def hold(conn, host, tier, occasion="feast", *, day, econ_st, fin_state, kind="feast",
         guests=None, honoured="", downgrade=False, confirm_dearth=True, other_rulers=(),
         ai=False, partial=False, costs_only=False, h=None, deed=True, key_extra=""):
    """HOLD a feast. The one door for the player's route, the NPC step, a wedding
    and the Span. `econ_st` and `fin_state` are mutated (the caller saves them);
    coin, opinions, the deed and piety are written now.

    downgrade  step down to the highest tier that can be held (NPCs, the Span)
               instead of refusing; confirm_dearth False refuses a feast held
               while a demesne county is hungry (the route asks first);
    costs_only pay the coin and the food and record the feast but give no opinion,
               deed or unrest (the Span's own table gives the league its opinion);
    partial    pay what the chest holds (the Span's old clamp).
    Returns {ok, reason, tier, coin_d, food_pd, bought_d, mult, dearth, deed_id,
    opinion, lines, max_tier, needs_confirm}."""
    h = h or house_of(conn, host)
    day = int(day)
    hist = sinks_state(fin_state)["hist"].get(host) or []
    if kind != "wedding" and any(int(r[0]) == day and r[1] == occasion for r in hist):
        return {"ok": False, "reason": "already_today", "lines": [],
                "tier": tier, "needs_confirm": False}
    if guests is None:
        guests = fort_souls(conn, seat_fort(conn, h), exclude=(host, _player_id(conn)))
    other_ranks = []
    for o in other_rulers:
        oh = house_of(conn, o)
        other_ranks.append(oh["rank"])
    want_tier = tier
    q = quote(conn, h, tier, occasion, econ_st=econ_st, fin_state=fin_state, day=day,
              guests=guests, other_ranks=other_ranks, kind=kind)
    if q["reason"] == "siege":
        return {"ok": False, "reason": "siege", "tier": tier, "max_tier": "",
                "lines": [], "needs_confirm": False, "quote": q}
    if not q["ok"] and not partial:
        ok_tiers = [t for t in TIERS[:tier_index(tier)] if quote(
            conn, h, t, occasion, econ_st=econ_st, fin_state=fin_state, day=day,
            guests=guests, kind=kind)["ok"]]
        best = ok_tiers[-1] if ok_tiers else ""
        if not (downgrade and best):
            return {"ok": False, "reason": q["reason"], "tier": tier, "max_tier": best,
                    "lines": [], "needs_confirm": False, "quote": q}
        tier = best
        q = quote(conn, h, tier, occasion, econ_st=econ_st, fin_state=fin_state, day=day,
                  guests=guests, other_ranks=other_ranks, kind=kind)
    if q["dearth"] and not confirm_dearth and not costs_only:
        return {"ok": False, "reason": "dearth", "tier": tier, "needs_confirm": True,
                "lines": [], "quote": q}
    key = f"feast|{host}|{day}|{occasion}|{key_extra}"
    # The feast's coin - fees, cooks, purveyors, minstrels, and the wine and spices bought in
    # from the market's merchants - is spent in the seat county's market: it lands in that
    # county's folk_d, to be spent again (scarcity v2.15 B; was: burned to nowhere).
    # A host with no seat county the economy keeps pays the folk of the county he sits in; with
    # no county to be found at all nobody is paid and the coin stays in his chest (never burned).
    pay_cty = pay_county(conn, h, q.get("seat"), econ_st)
    paid = pay_out(conn, h, q["total_d"], f"a {tier} feast", key, day, partial=partial,
                   to=(purse_mod.FOLK, pay_cty), econ_st=econ_st) if pay_cty else 0
    if pay_cty and paid < q["total_d"] and not partial:
        return {"ok": False, "reason": "chest", "tier": tier, "lines": [], "quote": q,
                "needs_confirm": False}
    seat, fort = q["seat"], q.get("fort") or ""
    hall_pd, open_pd = int(q.get("hall_pd", q["food_pd"])), int(q.get("open_pd", 0))
    from_barn = _draw_barn_food(conn, econ_st, fort, hall_pd) if (fort and hall_pd > 0) else 0
    need_store = max(0, hall_pd - from_barn) + open_pd
    from_store = _draw_food(econ_st, seat, need_store) if (seat and need_store > 0) else 0
    drawn = from_barn + from_store
    if q["wine_held"] + q["spice_held"] > 0:
        from db import econ
        for g_lux, need_lux in (("wine_cask", q["wine_held"]), ("spice_box", q["spice_held"])):
            rem = max(0.0, float(need_lux) - (econ.barn_take(econ_st, fort, g_lux, need_lux) if (fort and need_lux > 0) else 0.0))
            if seat and rem > 0.0:
                econ.take(econ_st, seat, g_lux, rem)
    _remember(fin_state, host, day, occasion, tier)
    seat_f = fort or seat_fort(conn, h)
    if seat_f and not h.get("landless") and not costs_only:
        fin_state.setdefault("active_feast", {})[seat_f] = {
            "day": day, "tier": tier, "occasion": occasion,
            "host_cid": host, "defiant": False,
        }
    res = {"ok": True, "reason": "", "tier": tier, "wanted": want_tier, "coin_d": paid,
           "bought_d": q["bought_d"], "food_pd": drawn, "mult": q["mult"],
           "dearth": q["dearth"], "deed_id": "", "opinion": 0, "needs_confirm": False,
           "expected": q["expected"], "below": q["below"], "above": q["above"],
           "guests": len(guests), "lines": [], "quote": q}
    if not costs_only:
        _payoff(conn, h, host, tier, occasion, q, guests, honoured, other_rulers, other_ranks,
                econ_st, fin_state, day, kind, res, ai, deed)
        try:
            from db import confession as _cf_f
            fasting = {str(e.get("penitent_id") or "") for e in (_cf_f._st(conn).get("penance_fasts") or {}).values() if isinstance(e, dict) and not e.get("broken")}
            hit_cids = [c for c in ([host] + list(guests)) if c in fasting]
            broken_f = [c for c in dict.fromkeys(hit_cids) if _cf_f.break_fast(
                conn, c, day=day, reason="feasted_while_fasting",
                witnesses=([g for g in guests if g != c][:6] if c == host else [host])).get("broke")]
            if broken_f:
                res["fasts_broken"] = broken_f
        except Exception as exc:
            print(f"[feasts] penance fast check skipped: {exc}")
    where = ("the castle barn and county store" if (from_barn and from_store)
             else "the castle barn" if from_barn
             else "the county's store" if seat else "the household's board")
    f_lbl = "wedding feast" if kind == "wedding" else ("coronation feast" if occasion == "coronation" else "feast")
    res["lines"] = [f"A {tier} {f_lbl} was held: "
                    f"{paid} pence spent and {drawn} person-days of food drawn from {where}."]
    if host in (res.get("fasts_broken") or ()):
        res["lines"].append("Feasting at the board broke an active penance fast.")
    if q["dearth"]:
        res["lines"].append("It was held while the folk were hungry.")
    if seat_f and not h.get("landless") and not costs_only:
        try:
            from db import drama_engine as _de_feast
            staged = _de_feast.stage_hall_feast(
                conn, seat_f, host, tier, occasion, day,
                guests=guests, defiant=False, deed_id=res.get("deed_id") or "")
            res["hall_feast"] = staged
            if staged and staged.get("note"):
                res["lines"].append(staged["note"])
        except Exception as exc:
            print(f"[feasts] hall feast staging skipped: {exc}")
    try:
        # the guests staying under his roof have it in their stay's ledger
        from db import visits as _visits_fe
        _visits_fe.on_feast(conn, host, seat_fort(conn, h), day, tier, occasion)
    except Exception as exc:
        print(f"[feasts] visit ledger skipped: {exc}")
    return res


def _payoff(conn, h, host, tier, occasion, q, guests, honoured, other_rulers, other_ranks,
            econ_st, fin_state, day, kind, res, ai, mint_deed):
    """Opinion of the guests, the vassals and the other house; the county's unrest;
    the host's piety; the deed. The rank expectation is the measure."""
    from db import drama_engine as de
    ti = tier_index(tier)
    exp = expected_tier(h["rank"])
    mult = q["mult"]
    recips = list(guests)[:OPINION_CAP]
    vassals = vassal_rulers(conn, h.get("top"), exclude=set(recips) | {host})
    flavour = _flavour_group(conn, occasion, recips, honoured)
    n_op = 0

    def delta_for(expected_i, factor=1):
        diff = ti - expected_i
        if diff < 0:
            return -INSULT_STEP * (-diff) * factor
        base = TIER_OPINION[ti] + OVER_STEP * max(0, diff)
        return int(round(base * mult)) * factor

    d_main = delta_for(exp)
    pid = _player_id(conn)
    for g in recips + vassals:
        if g == host or g == pid:
            continue
        d = d_main
        if g in flavour and d >= 0:
            d += int(round(FLAVOUR_BONUS * mult))
        if honoured and g == honoured:
            d += int(round(GUEST_OF_HONOUR_BONUS * mult))
        if d:
            de._bump_edge(conn, g, host, "OPINION_OF", d)
            n_op += 1
    for o, orank in zip(other_rulers, other_ranks):
        if o == host or o == pid:
            continue
        d = delta_for(expected_tier(orank), OTHER_HOUSE_MULT)
        if d:
            de._bump_edge(conn, o, host, "OPINION_OF", d)
            n_op += 1
    res["opinion"] = d_main
    res["opinion_n"] = n_op
    seat = q["seat"]
    ctitles = {c: t for t, c in h.get("counties") or []}
    unrest = fin_state.setdefault("unrest", {})
    open_d = UNREST_OPEN.get(tier, 0)
    if open_d and seat and q["heads_open"] and seat in ctitles:
        k = ctitles[seat]
        step = int(round(open_d * mult))
        unrest[k] = max(0, min(100, int(unrest.get(k, 0)) + step))
        res["unrest_open"] = step
    for k in q["dearth_titles"]:
        unrest[k] = max(0, min(100, int(unrest.get(k, 0)) + UNREST_DEARTH))
    if occasion == "holy_day":
        try:
            from db import religion
            religion.grant_piety(conn, host, int(round(PIETY_HOLY[ti] * mult)), reason="feast")
        except Exception as exc:
            print(f"[feasts] piety skipped: {exc}")
    if mint_deed:
        res["deed_id"] = _mint_deed(conn, h, host, tier, occasion, q, guests, other_rulers,
                                    day, kind, ai) or ""


def _mint_deed(conn, h, host, tier, occasion, q, guests, other_rulers, day, kind, ai):
    """The feast as a deed: the tier's kind, or feast_in_dearth while a demesne county
    is hungry. Every guest learns it and judges the host by his own values."""
    try:
        from db import life_deeds
        dkind = DEARTH_DEED if q["dearth"] else FEAST_DEEDS[tier]
        told = list(guests) + [o for o in other_rulers if o not in guests]
        if ai:
            told = told[:KNOWER_CAP_NPC]
        what = (_WHAT_WEDDING if kind == "wedding" else (_WHAT_CORONATION if occasion == "coronation" else _WHAT))[tier]
        pid = _player_id(conn)
        tag = zlib.crc32(f"{host}|{day}|{occasion}".encode()) & 0xffffffff
        return life_deeds.mint(
            conn, dkind, host, minute=int(day) * 1440 + 18 * 60,
            deed_id=f"deed_{dkind}_{tag:08x}",
            roles={c: "guest" for c in told if c != host},
            parties=[host], knowers=[c for c in told if c != host],
            place_id=h.get("manor") or seat_fort(conn, h), fort_id=seat_fort(conn, h),
            facts=[f"what:{what}", f"n:{len(told)}", f"tier:{tier}"],
            allow_player=(host,) if host == pid else ())
    except Exception as exc:
        print(f"[feasts] deed skipped: {exc}")
        return ""


def soul_feast_cost(conn, cid, tier, *, econ_st, fin_state, day, occasion="feast", purse_d=None, ctx=None):
    """What a LANDLESS soul's feast of `tier` would cost and whether he could hold it, with nothing
    touched: {ok, reason, total_d, coin_d, food_pd, seat, guests, chest_d}. For the month's weighing
    (soul_spend, v2.19): a miser asks this before queueing the feast. `purse_d` is the purse the month's
    plan holds for him (his stored one is not yet written), and `ctx` a dict the caller keeps across the
    tiers of ONE soul, so his household and his fort's guests are read once, not once a tier (review F3)."""
    if ctx is None:
        ctx = {}
    if "h" not in ctx:
        ctx["h"] = house_of(conn, cid, fin_state=fin_state)
        ctx["guests"] = fort_souls(conn, seat_fort(conn, ctx["h"]), exclude=(cid, _player_id(conn)))
    h = ctx["h"]
    if purse_d is not None and h.get("landless"):
        h = dict(h, chest_d=int(purse_d))
    q = quote(conn, h, tier, occasion, econ_st=econ_st, fin_state=fin_state, day=int(day), guests=ctx["guests"])
    return {"ok": bool(q["ok"]), "reason": q["reason"], "total_d": int(q["total_d"]),
            "coin_d": int(q["coin_d"]), "food_pd": int(q["food_pd"]), "seat": q["seat"],
            "guests": int(q["guests"]), "chest_d": int(q["chest_d"])}


def soul_feast_descriptor(cid, tier, day, occasion="feast"):
    """A soul's feast QUEUED for after the month's commit (v2.19 item 6). feasts.hold writes through
    purse.transfer directly on the connection, so it cannot run inside the month's batch (it would
    clobber the batch's statements and the econ state the pass holds): the month decides, appends
    this descriptor, and `hold_queued` holds it once the commit is through."""
    return {"kind": "soul_feast", "host": str(cid), "tier": str(tier), "day": int(day),
            "occasion": str(occasion or "feast")}


def hold_queued(conn, descriptors, *, econ_st, fin_state):
    """Hold the queued soul feasts, AFTER the commit, in the econ and finance state the caller holds
    (it saves them: a second load/save here would be clobbered by the pass's own, the 10-25
    catch-up bug). Each is held at the highest tier the host's purse and the county's store allow
    (downgrade), by an NPC's rules (ai=True: the deed is told to a capped circle). A feast the same
    host held the same day for the same occasion is refused by `hold` itself, so a replayed month
    holds nothing twice. Returns the list of hold() results (never raises)."""
    out = []
    for dsc in sorted((d for d in descriptors or () if (d or {}).get("kind") == "soul_feast"),
                      key=lambda d: (int(d.get("day") or 0), str(d.get("host")))):
        try:
            host = dsc["host"]
            h = house_of(conn, host, fin_state=fin_state)
            r = hold(conn, host, dsc["tier"], dsc.get("occasion") or "feast", day=int(dsc["day"]),
                     econ_st=econ_st, fin_state=fin_state, downgrade=True, ai=True, h=h)
            r["host"] = host
            out.append(r)
        except Exception as exc:
            print(f"[feasts] queued feast of {dsc.get('host')} skipped: {exc}")
    return out


def span_feast(conn, lord, day):
    """The Span's feast pursuit (a beat of The Span): the MODEST tier through the
    one mechanic - its coin (the pursuit's own 120d) and its food - clamped to
    what the chest and the store hold, as the old beat cost was; the league's
    opinion is the Span's own table's, scaled by the returned `mult`
    (the diminishing returns: one cannot buy a league by feasting every beat).
    Returns {paid, mult, tier}; never raises."""
    try:
        from db import econ, finance_engine as fe
        econ_st = econ.load(conn)
        fin = fe._load_state(conn)
        h = house_of(conn, lord)
        day = int(day)
        mult = dim_mult(fin, lord, day)
        r = hold(conn, lord, "modest", "span", day=day, econ_st=econ_st, fin_state=fin,
                 h=h, partial=True, costs_only=True, key_extra="span")
        if not r.get("ok"):
            return {"paid": 0, "mult": mult, "tier": "modest", "reason": r.get("reason", "")}
        econ.save(conn, econ_st)
        fe._save_state(conn, fin)
        return {"paid": int(r.get("coin_d") or 0), "mult": mult, "tier": "modest"}
    except Exception as exc:
        print(f"[feasts] span feast skipped: {exc}")
        return {"paid": 0, "mult": 1.0, "tier": "modest"}


# ---------------------------------------------------------------------------
# Dowries (v2.10 #4)
# ---------------------------------------------------------------------------

def dowry_sides(conn, sender, receiver, ours, theirs, matrilineal):
    """Who pays and who receives: the bride's house pays, the groom's when the match
    is matrilineal (the groom joins the bride's house). Returns
    {payer: ruler cid, payee: ruler cid, payer_side: 'ours'|'theirs'} or None when
    the pair is not one man and one woman."""
    ga = _one(conn, "MATCH (c:Character {id: $i}) RETURN c.gender", {"i": ours})
    gb = _one(conn, "MATCH (c:Character {id: $i}) RETURN c.gender", {"i": theirs})
    if not ga or not gb or ga[0] == gb[0] or not ga[0] or not gb[0]:
        return None
    bride_side = "ours" if ga[0] == "Female" else "theirs"
    groom_side = "theirs" if bride_side == "ours" else "ours"
    payer_side = groom_side if matrilineal else bride_side
    payer, payee = (sender, receiver) if payer_side == "ours" else (receiver, sender)
    return {"payer": payer, "payee": payee, "payer_side": payer_side}


def expected_dowry(h, fin_state=None):
    """The dowry a house is expected to pay: DOWRY_MONTHS of its income."""
    return int(DOWRY_MONTHS * income_estimate(h, fin_state))


def dowry_term(dowry_d, expected_d, receiver_is_payee):
    """The acceptance roll's dowry term (matches.acceptance). A dowry the receiving
    house is to GET raises its odds the more it exceeds the expected one and lowers
    them below it; a dowry it is to PAY is the same measure turned round (the more
    it is asked to give, the less it likes the match). 0 when none was named."""
    if dowry_d is None or expected_d <= 0:
        return 0.0
    raw = DOWRY_TERM_K * ((float(dowry_d) / float(expected_d)) - 1.0)
    if receiver_is_payee:
        return max(DOWRY_TERM_LO, min(DOWRY_TERM_HI, raw))
    # asked to PAY: the less the better (+ up to DOWRY_TERM_LO), the more the worse -
    # without the payee-side ceiling, or an ask of ten times the custom would cost only
    # as much as an ask of two (a lord must not be able to milk a house's chest)
    return -max(DOWRY_TERM_LO, min(DOWRY_ASK_HI, raw))


def dowry_terms(conn, sender, receiver, ours, theirs, matrilineal, dowry_d, fin_state=None,
                snap=None):
    """Everything the offer and the composer say about the dowry of a pair:
    {dowry_d (None = none named), payer, payee, payer_side, expected_d, suggested_d,
    payer_chest_d, receiver_is_payee}. None when the pair has no sides."""
    sides = dowry_sides(conn, sender, receiver, ours, theirs, matrilineal)
    if not sides:
        return None
    hp = house_of(conn, sides["payer"], snap)
    exp = expected_dowry(hp, fin_state)
    return {"dowry_d": None if dowry_d is None else max(0, int(dowry_d)),
            "payer": sides["payer"], "payee": sides["payee"],
            "payer_side": sides["payer_side"], "expected_d": exp, "suggested_d": exp,
            "payer_chest_d": int(hp.get("chest_d", 0)),
            "receiver_is_payee": sides["payee"] == receiver}


_ACTIVE = {"state": None}


class active_state:
    """`with feasts.active_state(state):` - matches.daily_step runs inside the finance
    daily pass, which holds finance_state in memory and saves it at the end of the
    pass; a contract sealing there must freeze its dowry INTO that state, not into
    a copy the pass would then overwrite."""

    def __init__(self, state):
        self.state = state if isinstance(state, dict) else None

    def __enter__(self):
        self.prev = _ACTIVE["state"]
        _ACTIVE["state"] = self.state
        return self

    def __exit__(self, *exc):
        _ACTIVE["state"] = self.prev
        return False


def freeze_dowry(conn, inst, wed_day, day):
    """At the betrothal (matches._seal_promise): freeze the match's dowry and the
    houses on both sides into finance_state["sinks"]["bet"]. A match that named no
    dowry carries 0 but still records its houses (the wedding feast needs them).
    Never raises."""
    try:
        from db import finance_engine as fe
        pl = inst.get("payload") or {}
        ours, theirs = pl.get("ours"), pl.get("theirs")
        if not ours or not theirs:
            return
        sender, receiver = inst.get("from_cid") or "", inst.get("to_cid") or ""
        sides = dowry_sides(conn, sender, receiver, ours, theirs, bool(pl.get("matrilineal")))
        if not sides:
            return
        fin = _ACTIVE["state"]            # inside the finance pass: ITS state, saved by the pass
        own = fin is None
        if own:
            fin = fe._load_state(conn)
        sk = sinks_state(fin)
        hp, hq = house_of(conn, sides["payer"]), house_of(conn, sides["payee"])
        wd = wed_day.toordinal() if hasattr(wed_day, "toordinal") else int(wed_day or 0)
        sk["bet"][pair_key(ours, theirs)] = {
            "dowry_d": max(0, int(pl.get("dowry_d") or 0)),
            "payer": sides["payer"], "payee": sides["payee"],
            "payer_titles": [t for k, t in hp["pool"] if k == "title"],
            "payee_titles": [t for k, t in hq["pool"] if k == "title"],
            "tier": "", "wed_day": wd, "frozen": int(day), "noticed": 0}
        if own:
            fe._save_state(conn, fin)
    except Exception as exc:
        print(f"[feasts] dowry freeze skipped: {exc}")


def _house_from_titles(conn, cid, titles):
    """A house for payment from the TITLES it held at the betrothal (the chest passes
    to whoever holds them now), or the ruler's own house if none are recorded."""
    if not titles:
        return house_of(conn, cid)
    h = house_of(conn, cid)
    h["pool"] = [("title", t) for t in titles]
    from db import purse
    h["chest_d"] = sum(purse.balance(conn, ep) for ep in h["pool"])
    return h


@pass_memo.snapshot("feasts.rulers", r"HOLDS_TITLE")
def _rulers_all(conn):
    return frozenset(r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT c.id") if r[0])


def ruling_house_of(conn, cid, hops=3):
    """The ruler whose house `cid` belongs to: the soul himself if he holds a title,
    else a sibling who does (a ruler's unwed brother or sister), else the first of his
    parents (then theirs, up to `hops` generations) who does; failing those, the nearest
    living titleholder of his line through the dead (portions.house_head_of: an uncle, a
    nephew, a cousin, a wife); '' for a commoner or an ordinary knight's child. Deterministic."""
    from db import kin
    _rset = _rulers_all(conn)

    def rules(c):
        if _rset is not None:
            return c in _rset
        return bool(_one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                               "RETURN t.id ORDER BY t.id", {"c": c}))

    seen, frontier = {cid}, [cid]
    for hop in range(hops):
        nxt = []
        for c in sorted(frontier):
            if rules(c):
                return c
            if hop == 0:
                try:
                    for sib in sorted(kin.siblings_of(conn, c)):
                        if rules(sib):
                            return sib
                except Exception:
                    pass
            try:
                for p in sorted(kin.parents_of(conn, c)):
                    if p not in seen:
                        seen.add(p)
                        nxt.append(p)
            except Exception:
                pass
        frontier = nxt
    # The collaterals the walk above never reaches (an uncle or aunt of a young ruler, a nephew, a
    # cousin through a dead parent, the ruler's wife or a house's widow): the nearest living
    # titleholder of the soul's line, through the dead (db/portions.house_head_of, the ONE walk -
    # scarcity v2.15 F; death_engine._estate_plan shares it).
    try:
        from db import portions
        return portions.house_head_of(conn, cid)[0]
    except Exception as exc:
        print(f"[feasts] house head unread for {cid}: {exc}")
    return ""


def wedding_default_tier(conn, h, *, econ_st, fin_state, day, guests=None):
    """The tier an UNCHOSEN wedding of the player is kept at: the rank's expected
    tier or the highest below it whose total cost is at most WEDDING_DEFAULT_SHARE
    of his chest and which the store can meet (so a wedding arranged years ago can
    never empty him without his say); '' when not even a modest board fits."""
    exp = expected_tier(h["rank"])
    for i in range(exp, -1, -1):
        q = quote(conn, h, tier_name(i), "wedding", econ_st=econ_st, fin_state=fin_state,
                  day=day, guests=guests, kind="wedding")
        if q["ok"] and q["total_d"] <= WEDDING_DEFAULT_SHARE * max(0, int(h.get("chest_d", 0))):
            return tier_name(i)
    return ""


def on_wedding(conn, groom, bride, day, matrilineal, events=None):
    """matchmaking._wedding_scan, right after the couple are wed: the dowry changes
    houses, then the host keeps the wedding feast. The host is the paying house
    (the bride's, or the groom's when matrilineal) and, where nothing was frozen at
    a betrothal, the ruling house of the bride (else the groom). A couple of
    commoners has no host and costs no one anything. Never raises."""
    if SINKS_OFF:
        return
    try:
        _on_wedding(conn, groom, bride, int(day), bool(matrilineal), events)
    except Exception as exc:
        print(f"[feasts] wedding sink skipped: {exc}")


def _stamp_dowry(conn, groom, bride, moved, hp, hq):
    """Record on BOTH directed MARRIED_TO rows the pence pay_house ACTUALLY moved (it may move less than
    was promised) and the two title chests it ran between (payer's top title -> receiver's chest; '' for a
    landless house that paid from a purse), so db/marriage_end.dissolve can send it back. Never raises."""
    try:
        moved = int(moved or 0)
        if moved <= 0:
            return
        frm = hp["pool"][-1][1] if hp.get("pool") and hp["pool"][-1][0] == "title" else ""
        to = hq["pool"][-1][1] if hq.get("pool") and hq["pool"][-1][0] == "title" else ""
        for a, b in ((groom, bride), (bride, groom)):
            conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) "
                         "SET r.dowry = $d, r.dowry_from = $f, r.dowry_to = $t",
                         {"a": a, "b": b, "d": moved, "f": str(frm or ""), "t": str(to or "")})
    except Exception as exc:
        print(f"[feasts] dowry not stamped on the marriage: {exc}")


def _on_wedding(conn, groom, bride, day, matrilineal, events):
    from db import econ, finance_engine as fe
    rb, rg = ruling_house_of(conn, bride), ruling_house_of(conn, groom)
    if not rb and not rg:
        return                  # two commoners (or two knights' children): no house keeps this wedding
    fin = fe._load_state(conn)
    sk = sinks_state(fin)
    pk = pair_key(groom, bride)
    terms = sk["bet"].get(pk)
    pid = _player_id(conn)
    if terms:
        payer, payee = terms["payer"], terms["payee"]
    else:
        payer, payee = (rg, rb) if matrilineal else (rb, rg)
        if not payer:
            payer, payee = payee, ""
        terms = {"dowry_d": 0, "payer": payer, "payee": payee, "payer_titles": [],
                 "payee_titles": [], "tier": ""}
    payer, payee = terms.get("payer") or "", terms.get("payee") or ""
    if not payer:
        sk["bet"].pop(pk, None)
        return
    econ_st = econ.load(conn)
    try:
        from db import feudal_dues
        feudal_dues.on_wedding_aid(conn, payer, bride, groom, day, state=fin, econ_st=econ_st)
    except Exception as exc:
        print(f"[aid] the wedding aid skipped: {exc}")
    hp = _house_from_titles(conn, payer, terms.get("payer_titles"))
    hq = _house_from_titles(conn, payee, terms.get("payee_titles")) if payee else None
    lines = []
    told = []       # the steward's account of the coin, voiced by the Word (no banner)
    # 1) the dowry, house to house
    dowry = int(terms.get("dowry_d") or 0)
    if dowry > 0 and hq is not None and payee != payer:
        moved = pay_house(conn, hp, hq, dowry, "a dowry", f"dowry|{pk}", day)
        _stamp_dowry(conn, groom, bride, moved, hp, hq)
        if moved < dowry:
            _dowry_slight(conn, payee, payer)
            lines.append("The dowry was not paid in full; the receiving house took it as a slight.")
        _log(fin, day, "dowry", ruler=payer, to=payee, owed=dowry, paid=moved, pair=pk,
             npc=payer != pid)
        if pid in (payer, payee):
            told.append(f"A dowry of {moved} pence passed between the houses at the wedding"
                        + ("" if moved >= dowry else f" ({dowry} were promised)") + ".")
    # 2) the wedding feast, kept by the paying house
    tier = terms.get("tier") or ""
    if not tier:
        if payer == pid:
            tier = wedding_default_tier(conn, hp, econ_st=econ_st, fin_state=fin, day=day)
        else:
            from db import npc_sinks
            tier = npc_sinks.wedding_tier(conn, fin, hp, econ_st, day)
    if tier:
        others = [payee] if payee and payee != payer else []
        # the day has come: a tier the chest or the larder can no longer meet steps down
        # (the lord, too - a wedding is never left without a board for want of a tier)
        r = hold(conn, payer, tier, "wedding", day=day, econ_st=econ_st, fin_state=fin,
                 kind="wedding", downgrade=True, other_rulers=others, ai=payer != pid,
                 h=hp, key_extra=pk)
        if r.get("ok"):
            _log(fin, day, "wedding", ruler=payer, tier=r["tier"], wanted=tier, coin_d=r["coin_d"],
                 food_pd=r["food_pd"], pair=pk, npc=payer != pid)
            if pid in (payer, payee):
                told.append(f"The wedding was kept in the {r['tier']} manner "
                            f"({r['coin_d']} pence and {r['food_pd']} person-days of food)"
                            + (f"; the {tier} feast could not be met." if r["tier"] != tier else "."))
        elif payer == pid:
            told.append("The wedding was kept quietly: the coffers or the larder could not "
                        "meet a feast.")
    elif payer == pid:
        told.append("The wedding was kept without a feast; the coffers could not bear one.")
    sk["bet"].pop(pk, None)
    econ.save(conn, econ_st)
    fe._save_state(conn, fin)
    # 2026-10-27: never a toast - the steward gives the lord the account of the
    # coin (the Word; the model voices it).
    if told and pid:
        try:
            from db import word as _word
            seat = _word.seat_of(conn, pid) or ""
            _word.send_word(conn, facts=told, subjects=[groom, bride],
                            origin_id=seat, scope=_word.HOUSEHOLD, kind="wedding_coin",
                            bearer=_word.steward_of(conn, seat))
        except Exception as exc:
            print(f"[feasts] word of the wedding's coin skipped: {exc}")


def _dowry_slight(conn, payee, payer):
    """The receiving house takes a slight: -15 opinion and -5 esteem (judge: the
    payer betrays Honest by his own broken word, weighed by the payee's values)."""
    try:
        from db import drama_engine as de, virtues
        if payee == _player_id(conn):
            return              # the lord keeps no regard-edges of his own (he is told by the tiding)
        de._bump_edge(conn, payee, payer, "OPINION_OF", DOWRY_SLIGHT_OPINION)
        virtues.judge(conn, payee, payer, (), ("Honest",), DOWRY_SLIGHT_ESTEEM_W,
                      "a dowry unpaid")
    except Exception as exc:
        print(f"[feasts] dowry slight skipped: {exc}")


def tally(fin, key, coin=0, food=0):
    """finance_state["sinks"]["tally"][key] = [times, pence, person-days] - the balance
    harness's columns (S10): feasts, weddings, dowries, endowments NPC rulers paid."""
    t = sinks_state(fin).setdefault("tally", {}).setdefault(key, [0, 0, 0])
    t[0] += 1
    t[1] += int(coin or 0)
    t[2] += int(food or 0)


def _log(fin, day, what, **kw):
    """Into npc_ai_log as kind "sinks", what = feast | wedding | dowry | endow (ai_log takes
    `kind` itself, so no extra field may be called kind), and the tally, when an NPC did
    it; a player's act is not logged."""
    if kw.pop("npc", True):
        from db import ruler_ai
        ruler_ai.ai_log(fin, day, "sinks", what=what, **kw)
        tally(fin, what, kw.get("coin_d") or kw.get("paid") or 0, kw.get("food_pd") or 0)


# --- the player's wedding terms ----------------------------------------------

def wedding_terms(conn, pid, fin_state, econ_st, day):
    """The betrothals the lord's house is party to, for the wedding screen:
    [{a, b, wed_day, days_to, dowry_d, payer, payee, you_pay, you_host, tier (chosen
    or ''), default_tier, options (the four quotes, when he hosts)}]."""
    sk = sinks_state(fin_state)
    out = []
    for a, b, wd in _rows(conn, "MATCH (a:Character)-[r:BETROTHED_TO]->(b:Character) "
                                "WHERE a.id < b.id RETURN a.id, b.id, r.wed_day ORDER BY a.id, b.id"):
        pk = pair_key(a, b)
        terms = sk["bet"].get(pk)
        if terms:
            payer, payee = terms["payer"], terms["payee"]
        else:
            payer, payee = ruling_house_of(conn, b) or ruling_house_of(conn, a), ""
        if pid not in (payer, payee):
            continue
        wdo = wd.toordinal() if hasattr(wd, "toordinal") else int(wd or 0)
        nm = {cid: n for cid, n in _rows(conn, "MATCH (c:Character) WHERE c.id IN $i "
                                               "RETURN c.id, c.name ORDER BY c.id", {"i": [a, b]})}
        row = {"a": a, "b": b, "a_name": nm.get(a) or "", "b_name": nm.get(b) or "",
               "wed_day": wdo, "days_to": wdo - int(day),
               "dowry_d": int((terms or {}).get("dowry_d") or 0), "payer": payer,
               "payee": payee, "you_pay": payer == pid, "you_host": payer == pid,
               "tier": (terms or {}).get("tier") or "", "frozen": bool(terms)}
        if payer == pid:
            h = house_of(conn, pid)
            row["options"] = options(conn, h, "wedding", econ_st=econ_st, fin_state=fin_state,
                                     day=day, kind="wedding")
            row["default_tier"] = wedding_default_tier(conn, h, econ_st=econ_st,
                                                       fin_state=fin_state, day=day)
            row["dowry_chest_ok"] = h["chest_d"] >= row["dowry_d"]
        out.append(row)
    return out


def set_wedding_tier(conn, pid, fin_state, a, b, tier):
    """The host sets the wedding's tier before the day. -> (ok, reason)."""
    if tier not in TIERS and tier != "":
        return False, "no such tier"
    pk = pair_key(a, b)
    if not _one(conn, "MATCH (x:Character {id: $a})-[:BETROTHED_TO]->(y:Character {id: $b}) "
                      "RETURN x.id", {"a": a, "b": b}) and not _one(
            conn, "MATCH (x:Character {id: $a})-[:BETROTHED_TO]->(y:Character {id: $b}) "
                  "RETURN x.id", {"a": b, "b": a}):
        return False, "they are not promised"
    sk = sinks_state(fin_state)
    terms = sk["bet"].get(pk)
    if terms is None:
        payer = ruling_house_of(conn, b) or ruling_house_of(conn, a)
        terms = {"dowry_d": 0, "payer": payer, "payee": "", "payer_titles": [],
                 "payee_titles": [], "tier": "", "wed_day": 0, "frozen": 0, "noticed": 0}
        sk["bet"][pk] = terms
    if terms["payer"] != pid:
        return False, "the other house keeps the wedding"
    terms["tier"] = tier
    return True, ""


def wedding_notices(conn, fin_state, d_ord):
    """Monthly: tell the lord, WEDDING_NOTICE_DAYS ahead, of a wedding he hosts or is
    party to, with the dowry and the tier (finance tidings, fixed narration). Once
    per betrothal."""
    pid = _player_id(conn)
    from db import finance_sweep as fsw
    sk = sinks_state(fin_state)
    told = 0
    for pk, t in sorted(sk["bet"].items()):          # (a copy: promises gone are dropped below)
        a, b = pk.split("|", 1)
        row = _one(conn, "MATCH (x:Character {id: $a})-[r:BETROTHED_TO]->(y:Character {id: $b}) "
                         "RETURN r.wed_day", {"a": a, "b": b}) or _one(
            conn, "MATCH (x:Character {id: $a})-[r:BETROTHED_TO]->(y:Character {id: $b}) "
                  "RETURN r.wed_day", {"a": b, "b": a})
        if not row:
            # the promise is gone (broken off, a death): its frozen terms go with it
            if int(d_ord) - int(t.get("frozen") or 0) > 2:
                sk["bet"].pop(pk, None)
            continue
        if t.get("noticed") or pid not in (t.get("payer"), t.get("payee")) or row[0] is None:
            continue
        wd = row[0].toordinal() if hasattr(row[0], "toordinal") else int(row[0])
        days = wd - int(d_ord)
        if days <= 0 or days > WEDDING_NOTICE_DAYS:
            continue
        t["noticed"] = int(d_ord)
        host = "you keep" if t.get("payer") == pid else "the other house keeps"
        dow = int(t.get("dowry_d") or 0)
        fsw.push_tiding(fin_state, f"A wedding falls in about {days} days; {host} the feast"
                        + (f" and a dowry of {dow} pence changes houses" if dow else "")
                        + ". The tier can be chosen before the day.")
        told += 1
    return told
