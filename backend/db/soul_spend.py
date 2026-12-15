"""soul_spend.py - people spend by station and save toward goals (scarcity v2.14 #4, v2.15 I; phase 5).

THE RULE (user, 2026-10-25): "a living breathing world, with every person full of their own concerns
and wants and goals and needs." Balance comes from who pays whom, never a cap. Phases 3 and 4 fill the
purses (wages_pay: councillors, knights, servants; portions: the kin of a house); nothing yet made them
SPEND, so coin would pool in courtiers and traders as it pooled in merchants (s8: 0 -> 204k, 22% of
all coin). Once a month, after the wages and portions are settled, every living soul with a purse
above a small floor does five things, in this order:

  1. WANTS. A station's monthly wants, each paid to a REAL recipient:
       cloth, drink (ale; wine for the gentle), arms (men of war) - goods bought out of the county store
         he lives in at the store's price; the goods LEAVE the store (one take per good per county) and
         the coin goes to the county's Count title (the market);
       services (a tailor, an alehouse, a groom) - the county's folk_d;
       alms - the county's church_d (by piety);
       gifts - to a lover or a friend, purse to purse, and a small opinion change follows;
       dice - coin moves between souls who share a roof (one keyed pairing a month): the world is
         unchanged, only its distribution moves.
     The sum of a station's wants is 40-70% of its usual monthly income (see WANTS and INCOME_D) and
     is measured against the wage or portion the soul actually received this month (scale).
  2. GRIEVANCE and CONTENTMENT. A want that went unmet for want of GOODS (the store was empty) is a
     grievance: a little stress, and a little fall in his opinion of his lord. A want unmet for want of
     COIN is his own thrift and costs nothing. Every want met is a small contentment. A soul who would
     drink wine and finds none makes do with ale: the dossier says so, but it is no grievance.
  3. SAVING toward ONE goal, kept in finance_state["soul_goals"][cid] = [kind, target, saved, aux,
     done, seen]: a quarter of what stands in the purse above a reserve (two months of his income)
     and the coin already set aside is earmarked each month. The earmark STAYS in the purse (it is
     what the soul has put by, not a second store), so coin is never created or hidden:
       horse    a younger son or landless knight's horse and harness to seek service -> the county's folk_d
       dowry    a mother's chest for her daughter -> the daughter's dowry when she is betrothed (the
                receiving house's chest, with the house-to-house dowry frozen in sinks["bet"]); else her
                purse when the chest is full
       armour   a knight's armour -> arms_crate out of the county store, the coin to its title
       house    a burgess or merchant's house in town -> the county's folk_d (the builders)
       pilgrimage  a pious soul's pilgrimage -> the coin LEAVES the map (a real exit, v2.14 #7)
       hoard    a miser's. He runs the wants at a greed-reduced share, buys display if he is vain, now and then
                lays out a lump sum weighed against the hoard (a manor, a feast, a hunt, the church; v2.19 P3,
                MISERS SPEND below) and hoards the rest. A dead miser's hoard may be LOST (hoard_lost:
                an exit, keyed); otherwise the estate rules carry it.
     When the goal completes the coin goes to its recipient, a fixed-narration memory is kept (no model
     call) and the soul takes a new goal. Saving draws on what is left after wants. A goal can also FAIL
     (GOAL_STALL_MONTHS without progress, GOAL_BLOCKED_MONTHS of a full purse waiting for goods, a station
     that changed under it): a fixed memory, another goal, the coin stays in his purse. A mother's dowry
     chest keeps growing while her daughter is betrothed and is paid out when she WEDS (to her new house),
     or settled on her if she passes the age unwed; a pilgrimage vowed for penance absolves the sin.
  4. OPEN-HANDEDNESS. A soul richer than his reserve and his earmark gives a small share of the excess
     to the folk and the church each month, so a fortune the goals cannot spend does not pool.
  5. The month's figures are left in finance_state["soul_spend_last"] and each soul's last unmet wants
     in finance_state["soul_unmet"], for the household view and the dossier ("concerns").

MERCHANTS (Merchant / Shipmaster / Carter). merchant_purse.py keeps the trader's HOUSEHOLD line (4% of the
excess over the working stake, half to the town's folk, half dues to the lord). This module gives them
only their PERSONAL wants (cloth, drink from the store, alms, gifts, dice) and their goals, and takes
the same working stake as their reserve, so the two never charge the same line twice.

The module reads in bulk (five set reads: the souls, the counties of their homes, their temperaments,
their lovers and friends, the daughters of the mothers), plans the whole month in memory, mutates
nothing until the plan is whole, and hands back ONE batched write for the purses, the titles and the
stress; the opinion moves and the exits follow the commit. Everything is a function of the graph, the
finance state and the month, so a jump and a day-by-day run agree. No random, no model call.
"""
import datetime
import json
import math
import time

from db.temperament import h01, vanity_of

# --- who spends ----------------------------------------------------------------------------------
FLOOR_D = 2                 # a soul with less than this in his purse (and none coming) spends nothing
MIN_AGE = 12                # a child under this has no purse worth the name
# --- stations: the usual monthly income each is sized against (the code's own rates) -------------
# servant: finance_model.WAGE_BY_RANK["low"] 10; skilled 20; garrison 15; officer 40; a household knight 30
# (WAGE_BY_ROLE); a noble kinsman's portion is portions.EXPECTED_D (a younger son 24). A trader has no
# wage (his reserve is merchant_purse.SPEND_STAKE_D); a clergyman is kept by the church.
INCOME_D = {"servant": 10, "skilled": 20, "garrison": 15, "officer": 40, "knight": 30,
            "noble": 24, "merchant": 0, "clergy": 0, "commoner": 8}
# A soul's wants are scaled by the income he actually received this month over his station's usual one,
# kept between these (a lump of back wages is no spree; a month unpaid is no famine).
SCALE_MIN, SCALE_MAX = 0.5, 3.0
# WANTS: line -> pence a month at the station's usual income (scarcity v2.14 #4: "modest; 40-70% of income").
# cloth/drink/arms are goods out of the county store; services go to folk_d; alms to church_d.
WANTS = {
    "servant":  {"cloth": 1.2, "drink": 1.8, "services": 0.4, "alms": 0.3, "gifts": 0.4, "dice": 0.4},
    "skilled":  {"cloth": 2.5, "drink": 3.0, "services": 1.5, "alms": 0.6, "gifts": 0.8, "dice": 0.8},
    "garrison": {"cloth": 1.5, "drink": 3.0, "arms": 0.5, "services": 1.0, "alms": 0.4, "gifts": 0.5, "dice": 1.0},
    "officer":  {"cloth": 5.0, "drink": 4.0, "services": 4.0, "alms": 1.5, "gifts": 1.5, "dice": 1.0},
    "knight":   {"cloth": 3.5, "drink": 3.5, "arms": 3.0, "services": 3.0, "alms": 1.0, "gifts": 1.0, "dice": 1.5},
    "noble":    {"cloth": 5.0, "drink": 4.0, "services": 3.0, "alms": 1.2, "gifts": 1.5, "dice": 0.5},
    # personal wants only: the household, crew and dues are merchant_purse's line (no double charge)
    "merchant": {"cloth": 4.0, "drink": 4.0, "alms": 2.0, "gifts": 1.5, "dice": 1.0},
    "clergy":   {"cloth": 1.0, "drink": 1.5, "alms": 1.0},
    "commoner": {"cloth": 1.0, "drink": 1.5, "services": 0.5, "alms": 0.3},
}
GENTLE = ("noble", "officer", "knight", "merchant")      # drink wine when the store has it, else ale
GOODS_LINES = {"cloth": "cloth_bolt", "arms": "arms_crate"}   # drink is ale_cask or wine_cask
WINE, ALE = "wine_cask", "ale_cask"
FILL_MIN = 0.5               # a goods want filled less than this share is "went without" (a grievance)
SOUL_STORE_SHARE = 0.25      # the souls never strip more than this share of a good from the store between them
                             # (the court takes half, COURT_STORE_SHARE; the folk keep the rest)
# temperament moves a line, never a rule (axes are -100..100, temperament.AXES)
ALMS_ZEAL_DIV, ALMS_VIRTUE_DIV = 50.0, 200.0   # alms x (1 + zeal/50 + (compassion - greed)/200)
ALMS_MIN, ALMS_MAX = 0.2, 3.0
DRINK_RAT_DIV = 200.0        # a hasty, unreasoning soul drinks more: x (1 - rationality/200), 0.7..1.5
GIFT_SOC_DIV = 100.0         # gifts x (1 + (sociability - greed)/100), 0..2
DICE_LEAN = 40               # boldness - rationality at or over this plays at dice
MISER_GREED = 45             # greed at or over this is a miser: he hoards (v2.19 P3: and spends a greed-reduced share, below)
PIOUS_ZEAL = 40              # zeal at or over this may vow a pilgrimage for devotion alone, once in his life
PIOUS_DEVOUT = 70            # ... and at or over this, again after PILGRIM_DEVOUT_MONTHS
PILGRIM_DEVOUT_MONTHS = 120
# A PILGRIMAGE IS VOWED FOR A REASON (2026-10-25, user): s9 sent ~50 souls a month, because the vow was
# the goal every soul fell back on and the only one that repeated. Now each reason is answered once:
# penance for a grave unabsolved deed he did, grief for a parent, child or spouse dead within the year,
# healing while he is sick or wounded, or devotion alone for the zealous. No reason, no vow.
PILGRIM_REASON_W = {"penance": 3.0, "grief": 2.0, "healing": 2.0, "devotion": 3.0}
PILGRIM_GRAVE_SEVERITY = 6   # a deed this severe or worse weighs on the soul (virtues.SEVERITY_BOOST_AT)
PILGRIM_GRAVE_CRIMES = ("murder", "poison", "child_wrong", "incest", "heresy", "apostasy", "adultery")
PILGRIM_GRIEF_DAYS = 365
PILGRIM_HEAL_MONTHS = 60     # a soul vows for his healing at most once in five years
PILGRIM_FRAIL_HEALTH = 40    # health under this is a sickness that sends a man to a shrine
# THE PILGRIM GOES SOMEWHERE (plan v2.18 B, user-approved 10-25): to the nearest holy site of his own faith
# (holy_sites; a grave penance to the faith's great church), and what he spends on the road is the site
# county's: offerings to its church, bed and bread and guides to its folk. Only a faith with no site in the
# world sends him to its far holy city, and that coin leaves the map.
PILGRIM_CHURCH_SHARE = 0.6
PILGRIM_MEMORY_AT = "I have gone on pilgrimage to {place}, as I vowed."
# --- gifts and dice -------------------------------------------------------------------------------
GIFT_LOVER_P, GIFT_FRIEND_P = 0.6, 0.2    # the month's chance of a gift to a lover / to a friend (keyed)
GIFT_OPINION = 1             # the receiver's opinion of the giver, per gift
DICE_PURSE_MULT = 4          # a gambler needs this many stakes in hand to play
# --- grievance and contentment (scarcity v2.14 #4, 5) -----------------------------------------------
GRIEVANCE_STRESS = 2         # stress added in a month a want went unmet for want of goods
GRIEVANCE_OPINION = -1       # his opinion of his lord (the holder of the county he lives in, else the lord he serves)
GRIEVANCE_OPINION_P = 0.5    # ... in half the months it stands (keyed)
CONTENT_STRESS = -1          # stress eased in a month every want was met
CONTENT_OPINION = 1
CONTENT_OPINION_P = 1.0 / 6.0
# --- saving and goals -------------------------------------------------------------------------------
RESERVE_MONTHS = 2           # a soul keeps this many months of his usual income in hand before he sets aside
SAVE_RATE = 0.25             # of what stands above the reserve and his earmark, set aside each month
OPEN_HAND_RATE = 0.04        # of the excess over reserve + earmark, given to the folk (70%) and the church (30%) -
                             # the rate of merchant_purse's household line, so a fortune's tail is thinned by both
OPEN_HAND_FOLK = 0.7
OPEN_HAND_IDLE_RATE = 0.15   # ... and a soul with nothing he is saving for spends his excess this freely (gifts, ale,
                             # alms): coin with no purpose is not hoarded by any but a miser
MISER_KEEP_MONTHS = 1        # a miser keeps one month's income in hand and hoards the rest
HORSE_D = 240                # a horse and harness (knights_make.HORSE_AND_HARNESS_COST)
ARMOUR_CRATES = 2            # a knight's armour: mail and helm, two crates of arms
HOUSE_D = {"merchant": 1200}  # a house in town; the rest (burgess, master) a cottage
HOUSE_COTTAGE_D = 480
DOWRY_MONTHS = 12            # a mother's chest: this many months of her income (the code's dowry customs run in months)
DOWRY_MIN_D = 60
DOWRY_CHEST_D = {"merchant": 600}
PILGRIM_D = {"servant": 120, "skilled": 150, "garrison": 120, "commoner": 90, "noble": 300, "officer": 300,
             "knight": 240, "merchant": 480, "clergy": 180}
DAUGHTER_MIN_AGE, DAUGHTER_MAX_AGE = 10, 30     # the daughter a mother saves for
MOTHER_MIN_AGE, MOTHER_MAX_AGE = 24, 62
LANDLESS_MAX_AGE, LANDLESS_MIN_AGE = 35, 16     # the younger son who saves for a horse to seek service
GOAL_FORGET_MONTHS = 12      # a soul unseen this long drops his goal
GOAL_MIN_MONTHS = 6          # a goal is never reached sooner than this after it is taken (a rich man's second
                             # vow is not a monthly one)
GOAL_WEALTH_UNIT = 10        # a house, a pilgrimage or a chest doubles when the soul holds ten times its base spare ...
GOAL_WEALTH_MAX = 4.0        # ... and never costs more than this many times the base
HOARD_LOST_P = 0.35          # a dead miser's hoard is lost (never found) in this share of deaths (keyed)
GOAL_WORDS = {"horse": "a horse and harness to seek service", "dowry": "a dowry chest for her daughter",
              "armour": "good armour", "house": "a house in town", "pilgrimage": "a pilgrimage",
              "hoard": "a hoard laid by"}
GOAL_MEMORY = {
    "horse": "I have put by enough for a horse and harness, and I mean to seek service.",
    "dowry": "I have set a chest by for my daughter's marriage.",
    "armour": "I have bought myself good armour at last.",
    "house": "I have bought a house in town at last.",
    "pilgrimage": "I have gone on my pilgrimage, as I vowed.",
}
GOAL_MEMORY_IMPORTANCE = 3
# A goal can FAIL (review comb f8): savings that have not risen for GOAL_STALL_MONTHS, a full purse that waited
# GOAL_BLOCKED_MONTHS for goods the market never had (armour), or a station that changed under it (a horse for a
# man who now holds land). The soul keeps the coin (the earmark never left his purse), remembers it in a fixed
# first-person line and takes another goal.
GOAL_STALL_MONTHS = 12
GOAL_BLOCKED_MONTHS = 6
GOAL_FAIL_MEMORY = {
    "stalled": "I have given up putting by for {what}; there was never enough to spare.",
    "blocked": "I waited month on month for armour to be had, and there was none; I have given the thought up.",
    "obsolete": {"horse": "I do not mean to seek service now, and I have given up the horse I was saving for.",
                 "armour": "I have no need of the armour I was saving for, and I have given it up.",
                 "house": "I have no need of the house in town I was saving for, and I have given it up."},
}
FAIL_WORDS_OWN = {"dowry": "a dowry chest for my daughter"}     # GOAL_WORDS, as the soul would say it
UNMET_WORDS = {"cloth": "there is no cloth to be had", "drink": "there is no ale to be had",
               "wine": "there is no wine to be had", "arms": "there is no armour to be had"}

# --- MISERS SPEND (scarcity v2.19 P3, Revision 1 item 4) -------------------------------------------------
# A miser no longer spends nothing: coin that only ever went into a hoard pooled (227k in 120 souls). He runs
# the wants at a share that FALLS with his greed (MISER_WANT_AT at the threshold, MISER_WANT_FLOOR at greed
# 100), and now and then, by his temper, lays out a LUMP SUM weighed against his hoard (his purse less his
# reserve): a manor of his lord (the vain and the ambitious), a feast (the sociable and the vain), a hunt, or
# a chantry, window or tomb (the zealous). At most one a month, keyed. Every penny goes to a real recipient.
MISER_WANT_AT = 0.6          # the share of a station's wants a miser at the greed threshold still spends ...
MISER_WANT_FLOOR = 0.15      # ... falling to this at greed 100
OUTLET_P = 0.30              # the month's chance of a lump sum for a miser all of whose inclinations are full
OUTLET_BITE = 0.75           # an outlet costs at most this share of the hoard (he does not empty it at a stroke)
OUTLET_MIN = 0.15            # inclination (0..1) under which he does not think of an outlet at all
HUNT_D = 180                 # a season's hunting in the lord's woods: a third the lord's fee, the rest the keepers' and huntsmen's wage
HUNT_FEE_SHARE = 1.0 / 3.0
PIETY_SHARE = 0.25           # of the hoard, what the zealous man puts into the church at a time
PIETY_MIN_D = 120
PIETY_KINDS = ((900, "chantry"), (400, "window"), (0, "tomb"))   # (the least it costs, what it buys)
PIETY_MEMORY = {"chantry": "I have endowed a chantry, that masses be sung for my soul.",
                "window": "I have paid for a window in the church, and my name is kept there.",
                "tomb": "I have paid for my tomb in the church, that I may lie in good ground."}
HUNT_MEMORY = "I have bought the right to hunt in my lord's woods, and his keepers are paid."
MANOR_MEMORY = "I have bought a manor of my lord, and a name to go with it."
FEAST_TIER_AT = (0.0, 0.2, 0.4, 0.6)   # the inclination a feast tier asks (modest, customary, grand, lavish)
# DISPLAY: the vain buy fine things at market (wine, furs, spices, cloth) out of what they hold above their
# reserve and their earmark; the same goods the wants buy, at the market's price, the coin to the folk and the
# lord's dues.
DISPLAY_GOODS = ("wine_cask", "furs_bale", "spice_box", "cloth_bolt")
DISPLAY_RATE = 0.03          # of the spare coin a month, for a soul of full vanity
DISPLAY_VANITY_BASE = 50     # vanity at or under -50 buys no display; at +50 or over, the full rate

LAST_MONTH = {}              # the last month's figures for the sim and the probes
OFF = False                  # a probe about something else (the wage split, the portions) switches the
                             # souls' spending off so the purses it measures are the ones it paid
                             # (as feasts.SINKS_OFF does); the game never sets it


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _ym(d):
    return d.year * 12 + d.month


def _keyed_round(x, *key):
    """x pence, rounded up with the chance of its fraction (keyed): an unbiased whole-pence outlay."""
    base = int(math.floor(x))
    frac = x - base
    if frac > 1e-9 and h01("|".join(str(k) for k in key)) < frac:
        base += 1
    return base


# ---------------------------------------------------------------------------
# Who is a servant, a knight, a trader ...
# ---------------------------------------------------------------------------

def station_of(roles, noble, council, castellan=False):
    """The station a soul's wants are sized by. First match: clergy, trader, castellan / knight, councillor
    or officer, then the household rank (garrison, skilled, low), a courtier by birth, a noble, else a
    commoner."""
    from db import merchant_purse
    from db.household_generator import ROLE_CATALOG, role_key_of
    from db.schedule_model import CLERGY_ROLES
    rs = {str(r) for r in (roles or [])}
    if rs & CLERGY_ROLES:
        return "clergy"
    if rs & set(merchant_purse.TRADER_ROLES):
        return "merchant"
    key = role_key_of(roles)
    rank = str((ROLE_CATALOG.get(key) or {}).get("rank") or "")
    if castellan or "Knight" in rs or key == "household_knight":
        return "knight"
    if council or rank == "officer":
        return "officer"
    if rank == "garrison":
        return "garrison"
    if rank == "skilled":
        return "skilled"
    if rank == "low":
        return "servant"
    if rank == "courtier":
        return "noble" if noble else "skilled"
    return "noble" if noble else "commoner"


def goal_text(kind):
    return GOAL_WORDS.get(kind, "")


# ---------------------------------------------------------------------------
# The bulk read
# ---------------------------------------------------------------------------

def read_book(conn, state, d, incoming, rulers, castellans, purse_delta=None):
    """One read of the souls that spend this month -> {"souls": [entry], "lovers": {cid: [cid]},
    "friends": {cid: [cid]}, "daughters": {mother: [(daughter, age)]}, "reads": n}. An entry: {cid, name,
    gender, age, noble, roles, home, county, serves, gold (his purse with what he is paid this month),
    income (what he was paid this month), station, vals}. `incoming` is {cid: pence} the month's wages and
    portions put in the purse (still to be written); `rulers` is every titleholder (they spend from the
    chest); `castellans` the keepers of a lord's other castles. `purse_delta` {cid: pence} is what the month has
    already taken OUT of a purse and not yet written (a moneylender's lent principal, queued by the rulers'
    borrowing step): the soul spends from his purse NET of it, so a coin lent is never spent twice (review F1)."""
    reads = 0
    purse_delta = purse_delta or {}
    inc_ids = sorted(c for c, v in incoming.items() if int(v) > 0)
    rows = _rows(conn,
                 "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND coalesce(c.outlawed, false) = false "
                 "AND NOT 'Player' IN c.roles AND (coalesce(c.gold, 0) >= $f OR c.id IN $inc) "
                 "RETURN c.id, c.name, c.gender, c.dob, coalesce(c.is_noble, false), c.roles, "
                 "coalesce(c.home_id, ''), coalesce(c.serves_cid, ''), coalesce(c.council_of, ''), "
                 "coalesce(c.gold, 0) ORDER BY c.id", {"f": int(FLOOR_D), "inc": inc_ids})
    reads += 1
    try:
        from db import errand_journey as _ej_sp
        escrowed = _ej_sp.escrowed_coin(conn)
    except Exception:
        escrowed = {}
    souls = []
    for cid, name, gender, dob, noble, roles, home, serves, council, gold in rows:
        if cid in rulers:
            continue
        age = None
        if dob is not None:
            try:
                age = int((d - (dob.date() if hasattr(dob, "date") else dob)).days // 365.25)
            except Exception:
                age = None
        if age is not None and age < MIN_AGE:
            continue
        inc = int(incoming.get(cid, 0))
        own_gold = max(0, int(gold) - int(escrowed.get(cid, 0)))
        purse = own_gold + inc + int(purse_delta.get(cid, 0))
        if purse < FLOOR_D:
            continue
        roles = [str(r) for r in (roles or [])]
        souls.append({"cid": cid, "name": name or "", "gender": gender or "", "age": age, "noble": bool(noble),
                      "roles": roles, "home": home or "", "county": "", "serves": serves or "",
                      "gold": purse, "income": inc,
                      "station": station_of(roles, bool(noble), bool(council), cid in castellans), "vals": {}})
    book = {"souls": souls, "lovers": {}, "friends": {}, "daughters": {}, "reads": reads}
    if not souls:
        return book
    ids = [s["cid"] for s in souls]
    # the county each soul lives in: his home, else where he stands
    homes = sorted({s["home"] for s in souls if s["home"]})
    county_of = {}
    if homes:
        for loc, co in _rows(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->(l:LocationNode) "
                                   "WHERE l.id IN $l RETURN l.id, co.id ORDER BY l.id, co.id", {"l": homes}):
            county_of.setdefault(loc, co)
        for loc, in _rows(conn, "MATCH (l:LocationNode {type: 'County'}) WHERE l.id IN $l RETURN l.id", {"l": homes}):
            county_of[loc] = loc
        reads += 1
    lost = [s for s in souls if not county_of.get(s["home"])]
    if lost:
        where = {}
        for cid, loc in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $i "
                                    "RETURN c.id, l.id ORDER BY c.id, l.id", {"i": sorted(s["cid"] for s in lost)}):
            where.setdefault(cid, loc)
        locs = sorted(set(where.values()) - set(county_of))
        if locs:
            for loc, co in _rows(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->(l:LocationNode) "
                                       "WHERE l.id IN $l RETURN l.id, co.id ORDER BY l.id, co.id", {"l": locs}):
                county_of.setdefault(loc, co)
            for loc, in _rows(conn, "MATCH (l:LocationNode {type: 'County'}) WHERE l.id IN $l RETURN l.id", {"l": locs}):
                county_of[loc] = loc
        for s in lost:
            s["home"] = s["home"] or where.get(s["cid"], "")
            s["county"] = county_of.get(where.get(s["cid"], ""), "")
        reads += 1
    for s in souls:
        if not s["county"]:
            s["county"] = county_of.get(s["home"], "")
    from db import temperament
    vals = temperament.values_for(conn, ids)
    reads += 1
    for s in souls:
        s["vals"] = vals.get(s["cid"]) or {}
    # lovers and friends (a gift's receivers): one read, living souls other than the player
    idset = set(ids)
    try:
        for a, b, lab in _rows(conn, "MATCH (a:Character)-[r:IS_LOVER|IS_FRIEND]->(b:Character) "
                                     "WHERE a.id IN $i AND coalesce(b.is_dead, false) = false "
                                     "AND NOT 'Player' IN b.roles RETURN a.id, b.id, label(r) ORDER BY a.id, b.id",
                               {"i": ids}):
            book["lovers" if lab == "IS_LOVER" else "friends"].setdefault(a, []).append(b)
        reads += 1
    except Exception as exc:
        print(f"[soul_spend] lovers unread: {exc}")
    # the daughters of the mothers: living, unmarried, young
    # (a mother who has passed MOTHER_MAX_AGE with a dowry chest put by stays in the book while it stands:
    # dropped, her goal was wiped with the daughter still unwed - fix2 E5)
    _dowry_goal = {c for c, g in _goals(state).items()
                   if isinstance(g, list) and len(g) >= 7 and g[0] == "dowry" and g[3]}
    moms = sorted(s["cid"] for s in souls if str(s["gender"]).lower().startswith("f") and s["age"] is not None
                  and (MOTHER_MIN_AGE <= s["age"] <= MOTHER_MAX_AGE
                       or (s["age"] > MOTHER_MAX_AGE and s["cid"] in _dowry_goal)))
    if moms:
        try:
            kids = {}
            for m, dd, dob in _rows(conn, "MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character) WHERE m.id IN $m "
                                          "AND c.gender = 'Female' AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                                          "RETURN m.id, c.id, c.dob ORDER BY m.id, c.id", {"m": moms}):
                if dob is None:
                    continue
                age = int((d - (dob.date() if hasattr(dob, "date") else dob)).days // 365.25)
                if DAUGHTER_MIN_AGE <= age <= DAUGHTER_MAX_AGE:
                    kids.setdefault(m, []).append((dd, age))
            reads += 1
            if kids:
                dids = sorted({k for v in kids.values() for k, _ in v})
                wed = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:MARRIED_TO]-(x:Character) WHERE c.id IN $i "
                                                 "RETURN DISTINCT c.id", {"i": dids})}
                # a daughter widowed before this account is still a wife (death_engine.kill deletes the
                # MARRIED_TO and writes WIDOW_OF): two directed matches, never one undirected multi-label
                wed |= {r[0] for r in _rows(conn, "MATCH (c:Character)-[:WIDOW_OF]->(x:Character) WHERE c.id IN $i "
                                                  "RETURN DISTINCT c.id", {"i": dids})}
                reads += 2
                for m, lst in kids.items():
                    left = [(dd, a) for dd, a in lst if dd not in wed]
                    if left:
                        book["daughters"][m] = sorted(left, key=lambda x: (-x[1], x[0]))   # the eldest unwed first
        except Exception as exc:
            print(f"[soul_spend] daughters unread: {exc}")
    # a mother's chest outlives the day her daughter leaves the list of unwed girls above (review comb b3):
    # she WED (the chest goes to her new house), came to the age limit unwed (it is settled on her) or DIED
    # (the coin never left her mother's purse). book["fates"] {daughter: ("wed", husband | "") | ("aged", "")
    # | ("dead", "")}; a daughter still unwed and in range has none.
    book["fates"] = {}
    try:
        listed = {k for lst in book["daughters"].values() for k, _a in lst}
        want = sorted({g[3] for c, g in _goals(state).items() if c in idset and isinstance(g, list) and len(g) >= 7
                       and g[0] == "dowry" and g[3] and g[3] not in listed})
        if want:
            fates = book["fates"]
            for k, dead, dob in _rows(conn, "MATCH (c:Character) WHERE c.id IN $i "
                                            "RETURN c.id, coalesce(c.is_dead, false), c.dob ORDER BY c.id", {"i": want}):
                if dead:
                    fates[k] = ("dead", "")
                elif dob is not None:
                    age = int((d - (dob.date() if hasattr(dob, "date") else dob)).days // 365.25)
                    if age > DAUGHTER_MAX_AGE:
                        fates[k] = ("aged", "")
            married = {}                       # daughter -> a living husband, else "" (widowed: she is still wed)
            for k, hub, hub_dead in _rows(conn, "MATCH (c:Character)-[:MARRIED_TO]-(x:Character) WHERE c.id IN $i "
                                                "RETURN c.id, x.id, coalesce(x.is_dead, false) ORDER BY c.id, x.id",
                                          {"i": want}):
                if k not in married or (married[k] == "" and not hub_dead):
                    married[k] = "" if hub_dead else hub
            for k, in _rows(conn, "MATCH (c:Character)-[:WIDOW_OF]->(x:Character) WHERE c.id IN $i "
                                  "RETURN DISTINCT c.id ORDER BY c.id", {"i": want}):
                married.setdefault(k, "")      # widowed: she wed, and her husband is gone
            for k, hub in married.items():
                if fates.get(k, ("", ""))[0] != "dead":
                    fates[k] = ("wed", hub)
            reads += 3
    except Exception as exc:
        print(f"[soul_spend] daughters' fates unread: {exc}")
    # why a soul might vow a pilgrimage (PILGRIM_REASON_W): one read per reason over every soul here
    vow = {}
    try:
        for cid, minute in _rows(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(x:Deed) WHERE c.id IN $i "
                                       "AND r.role = 'actor' AND coalesce(x.absolved, false) = false "
                                       "AND (coalesce(x.severity, 0) >= $sev OR x.crime_key IN $grave) "
                                       "RETURN c.id, max(coalesce(x.minute, 0))",
                                 {"i": ids, "sev": PILGRIM_GRAVE_SEVERITY, "grave": list(PILGRIM_GRAVE_CRIMES)}):
            vow.setdefault(cid, {})["penance"] = int(minute or 0)
        reads += 1
    except Exception as exc:
        print(f"[soul_spend] grave deeds unread: {exc}")
    cut = d - datetime.timedelta(days=PILGRIM_GRIEF_DAYS)
    for q in ("MATCH (c:Character)-[:IS_PARENT_OF]-(k:Character) WHERE c.id IN $i "
              "AND coalesce(k.is_dead, false) = true AND k.died_on >= $cut RETURN c.id, max(k.died_on)",
              "MATCH (c:Character)-[:WIDOW_OF]->(k:Character) WHERE c.id IN $i "
              "AND k.died_on >= $cut RETURN c.id, max(k.died_on)"):
        try:
            for cid, died in _rows(conn, q, {"i": ids, "cut": cut}):
                if died is None:
                    continue
                o = (died.date() if hasattr(died, "date") else died).toordinal()
                v = vow.setdefault(cid, {})
                v["grief"] = max(int(v.get("grief") or 0), o)
            reads += 1
        except Exception as exc:
            print(f"[soul_spend] kin deaths unread: {exc}")
    try:
        for cid, in _rows(conn, "MATCH (c:Character) WHERE c.id IN $i AND (coalesce(c.sick_until_day, 0) > $t "
                                "OR coalesce(c.health, 100) < $frail OR c.temp_traits CONTAINS 'Wounded' "
                                "OR c.temp_traits CONTAINS 'Ill') RETURN c.id",
                          {"i": ids, "t": d.toordinal(), "frail": PILGRIM_FRAIL_HEALTH}):
            vow.setdefault(cid, {})["healing"] = 1
        reads += 1
    except Exception as exc:
        print(f"[soul_spend] sickness unread: {exc}")
    for s in souls:
        s["vow"] = vow.get(s["cid"]) or {}
    # the faith each soul keeps (where a pilgrim goes): one read
    faith_of = {}
    try:
        for cid, rid in _rows(conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) WHERE c.id IN $i "
                                    "RETURN c.id, r.id ORDER BY c.id, r.id", {"i": ids}):
            faith_of.setdefault(cid, rid)
        reads += 1
    except Exception as exc:
        print(f"[soul_spend] faiths unread: {exc}")
    for s in souls:
        s["faith"] = faith_of.get(s["cid"], "")
    book["reads"] = reads
    return book


# ---------------------------------------------------------------------------
# Goals
# ---------------------------------------------------------------------------

def _goals(state):
    g = state.get("soul_goals")
    return g if isinstance(g, dict) else {}


def _reserve(s):
    if s["station"] == "merchant":
        from db import merchant_purse
        return int(merchant_purse.SPEND_STAKE_D)
    return RESERVE_MONTHS * max(5, INCOME_D.get(s["station"], 8))


def _target(kind, s, price_arms=None, spare=0):
    """What a goal costs. A horse and a suit of armour cost what they cost; a house, a pilgrimage and a
    dowry chest grow with the soul's means (his ambition rises with his fortune), up to GOAL_WEALTH_MAX
    times the station's base."""
    st = s["station"]
    if kind == "horse":
        try:
            from db import knights_make
            return int(knights_make.HORSE_AND_HARNESS_COST)
        except Exception:
            return HORSE_D
    if kind == "armour":
        return int(math.ceil(ARMOUR_CRATES * (price_arms or 96)))
    if kind == "dowry":
        base = DOWRY_CHEST_D.get(st) or max(DOWRY_MIN_D, DOWRY_MONTHS * max(INCOME_D.get(st, 8), 5))
    elif kind == "house":
        base = HOUSE_D.get(st, HOUSE_COTTAGE_D)
    elif kind == "pilgrimage":
        base = PILGRIM_D.get(st, 120)
    else:
        return 0
    mult = _clamp(1.0 + max(0, spare) / float(GOAL_WEALTH_UNIT * base), 1.0, GOAL_WEALTH_MAX)
    return int(base * mult)


def _done_has(done, token):
    return token in str(done or "").split(",")


def _vow_reason(s, done, ym):
    """(reason, done-token) of the pilgrimage this soul has cause to vow and has not yet answered, or
    None. The token records what the vow answered (the deed's minute, the death's day, the month), so the
    same sin or grief never sends him twice."""
    v = s.get("vow") or {}
    tok = [t for t in str(done or "").split(",") if t.startswith("p")]

    def last(pre):
        n = [int(t.split(":", 1)[1]) for t in tok if t.startswith(pre + ":") and t.split(":", 1)[1].isdigit()]
        return max(n) if n else None
    zeal = int((s.get("vals") or {}).get("zeal", 0))
    best = []
    m = v.get("penance")
    if m is not None and (last("pp") is None or last("pp") < int(m)):
        best.append(("penance", f"pp:{int(m)}"))
    o = v.get("grief")
    if o and (last("pg") is None or last("pg") < int(o)):
        best.append(("grief", f"pg:{int(o)}"))
    if v.get("healing") and (last("ph") is None or ym - last("ph") >= PILGRIM_HEAL_MONTHS):
        best.append(("healing", f"ph:{ym}"))
    pd = last("pd")
    if zeal >= PIOUS_ZEAL and (pd is None or (zeal >= PIOUS_DEVOUT and ym - pd >= PILGRIM_DEVOUT_MONTHS)):
        best.append(("devotion", f"pd:{ym}"))
    if not best:
        return None
    return max(best, key=lambda r: (PILGRIM_REASON_W[r[0]], r[0]))


def pick_goal(s, done, daughters, mkey, price_arms=None, avoid="", spare=0, ym=0, shun=()):
    """The goal a soul takes next, keyed on the soul and what he has finished: [kind, target, saved=0, aux,
    done, seen=0, since=0, last=0, blocked=0] (last: the month his savings last rose; blocked: the month a
    full purse began to wait for goods). `done` is the comma-joined tokens of what he has finished (h horse,
    a armour, t house, d:<daughter> a chest paid). Misers hoard; otherwise a keyed weighted roll among the
    goals his station and circumstances allow; never the kind he has just finished unless it is a
    pilgrimage or a chest for another daughter, and never a kind in `shun` (a goal he has just given up).
    `spare` is the coin he holds above his reserve (it sizes a house, a pilgrimage, a chest)."""
    v = s["vals"]
    if int(v.get("greed", 0)) >= MISER_GREED:
        return ["hoard", 0, 0, "", done, 0, 0, 0, 0]
    st = s["station"]
    opts = []
    kids = [k for k in (daughters.get(s["cid"]) or []) if not _done_has(done, "d:" + k[0])]
    if kids and st != "clergy":
        opts.append(("dowry", 3.0, kids[0][0]))
    male = str(s["gender"]).lower().startswith("m")
    young = s["age"] is not None and LANDLESS_MIN_AGE <= s["age"] <= LANDLESS_MAX_AGE
    if male and young and st in ("noble", "knight") and not _done_has(done, "h"):
        opts.append(("horse", 3.0, ""))
    if st == "knight" and not _done_has(done, "a"):
        opts.append(("armour", 3.0, ""))
    # a servant or a man-at-arms saves for a cottage of his own, to marry and settle (HOUSE_COTTAGE_D)
    if st in ("merchant", "skilled", "officer", "commoner", "servant", "garrison") and not s["noble"]:
        opts.append(("house", 3.0 if not _done_has(done, "t") else (1.0 if st == "merchant" else 0.0), ""))
    zeal = int(v.get("zeal", 0))
    vow = _vow_reason(s, done, ym)
    if vow is not None:
        # the reason is his; how strongly it moves him to the road is his zeal's
        opts.append(("pilgrimage", PILGRIM_REASON_W[vow[0]] * max(0.25, 1.0 + (zeal - PIOUS_ZEAL) / 40.0), vow[1]))
    opts = [o for o in opts if o[1] > 0]
    opts = [o for o in opts if o[0] != avoid or o[0] in ("pilgrimage", "dowry")]
    opts = [o for o in opts if o[0] not in shun]
    if not opts:
        # nothing he wants: he keeps his reserve and looks again next month (never a vow for want of one)
        return ["keep", 0, 0, "", done, 0, 0, 0, 0]
    total = sum(w for _k, w, _a in opts)
    r = h01(f"goal|{s['cid']}|{done}|{mkey}") * total
    acc = 0.0
    pick = opts[-1]
    for o in opts:
        acc += o[1]
        if r < acc:
            pick = o
            break
    kind, _w, aux = pick
    return [kind, _target(kind, s, price_arms, spare), 0, aux, done, 0, 0, 0, 0]


# ---------------------------------------------------------------------------
# The month
# ---------------------------------------------------------------------------

def new_out():
    return {"debit": {}, "credit": {}, "title": {}, "folk": {}, "church": {}, "exit": [], "absolve": [], "pilgrims": [], "takes": {},
            "opinion": [], "stress": {}, "memories": [], "stats": {}, "unmet": {}, "goals": None,
            "outlets": [],       # the misers' lump sums that need the graph, queued for after the commit (apply_outlets)
            "done": False, "ms": 0.0, "reads": 0, "mkey": ""}


class _Market:
    """The county stores as the souls see them: one price a good a month, a share of each store, and
    the units bought, taken off the store ONCE at the end."""

    def __init__(self, econ):
        self.econ = econ
        self.counties = (econ or {}).get("counties") or {}
        self.price = {}
        self.used = {}

    def known(self, county):
        return bool(county) and county in self.counties

    def price_of(self, county, good):
        k = (county, good)
        if k not in self.price:
            from db import econ as _econ
            self.price[k] = max(1, int(_econ.price_d(self.econ, county, good)))
        return self.price[k]

    def room(self, county, good):
        stock = float(((self.counties.get(county) or {}).get("stock") or {}).get(good) or 0.0)
        return max(0.0, stock * SOUL_STORE_SHARE - self.used.get((county, good), 0.0))

    def buy(self, county, good, budget):
        """Spend up to `budget` pence on `good` -> (cost, filled share 0..1)."""
        if budget <= 0:
            return 0, 1.0
        price = self.price_of(county, good)
        want = budget / price
        room = self.room(county, good)
        units = min(want, room)
        if units <= 1e-9:
            return 0, 0.0
        cost = min(int(budget), max(1, int(round(units * price))))
        self.used[(county, good)] = self.used.get((county, good), 0.0) + units
        return cost, units / want


def _miser_share(v):
    """The share of his station's wants a miser still spends (v2.19 P3): MISER_WANT_AT at the greed
    threshold, falling to MISER_WANT_FLOOR at greed 100. 1.0 for anyone under the threshold."""
    g = int((v or {}).get("greed", 0))
    if g < MISER_GREED:
        return 1.0
    t = _clamp((g - MISER_GREED) / float(max(1, 100 - MISER_GREED)), 0.0, 1.0)
    return MISER_WANT_AT + (MISER_WANT_FLOOR - MISER_WANT_AT) * t


def outlet_inclinations(v, vain, has_manor, lord_ok):
    """How strongly a miser of values `v` and vanity `vain` is drawn to each lump-sum outlet, 0..1 (any
    under OUTLET_MIN is 0): the vain and ambitious to a manor, the sociable and vain to a feast, the
    bold and vain (half as strongly) to a hunt, the zealous to the church. Pure."""
    amb, soc = int(v.get("ambition", 0)), int(v.get("sociability", 0))
    bold, zeal = int(v.get("boldness", 0)), int(v.get("zeal", 0))
    raw = {"manor": (vain + amb) / 200.0 if (lord_ok and not has_manor) else 0.0,
           "feast": (vain + soc) / 200.0,
           "hunt": (bold + vain) / 400.0,
           "piety": zeal / 100.0 if zeal >= PIOUS_ZEAL else 0.0}
    return {k: _clamp(x, 0.0, 1.0) for k, x in raw.items() if x >= OUTLET_MIN}


def settle(conn, state, econ, d, mkey, d_ord, incoming, county_title, county_lord, rulers,
           player_titles=(), castellans=(), book=None, purse_delta=None):
    """Plan the month for every spending soul -> `out`. Reads the graph (never writes it) and changes NOTHING
    in `state` or `econ` until the plan is whole (`commit_plan` does that, so a plan that raises leaves the
    world exactly as it was). `incoming` {cid: pence} is this month's wages and portions, `county_title`
    {county: Count title id}, `county_lord` {county: holder cid}, `rulers` every titleholder.
    A month already struck (state["soul_spend_month"]) plans nothing."""
    out = new_out()
    out["mkey"] = mkey
    if OFF or state.get("soul_spend_month") == mkey:
        return out
    t0 = time.perf_counter()
    if book is None:
        book = read_book(conn, state, d, incoming, rulers, set(castellans), purse_delta=purse_delta)
    out["reads"] = book["reads"]
    souls = book["souls"]
    goals_in = _goals(state)
    goals = {c: list(g) for c, g in goals_in.items() if isinstance(g, list) and len(g) >= 7}
    market = _Market(econ)
    counties = market.counties
    ym = _ym(d)
    bets = ((state.get("sinks") or {}).get("bet") or {}) if isinstance(state.get("sinks"), dict) else {}
    bet_of = {}
    for pk, rec in sorted(bets.items()):
        if isinstance(rec, dict):
            for c in str(pk).split("|"):
                bet_of.setdefault(c, rec)
    by_st = {}
    stats = {"souls": len(souls), "wants_d": 0, "goods_d": 0, "services_d": 0, "alms_d": 0, "gifts_d": 0,
             "dice_d": 0, "open_d": 0, "met": 0, "unmet": 0, "madedo": 0, "goals_done": {}, "pilgrim_d": 0,
             "saved_d": 0, "goal_paid_d": 0, "display_d": 0, "outlets": {}, "outlet_d": 0, "by_station": by_st}
    purse = {s["cid"]: int(s["gold"]) for s in souls}
    left = dict(purse)
    gamblers = {}                  # roof -> [(order key, cid, stake)]
    order = sorted(souls, key=lambda s: (h01(f"spendorder|{s['cid']}|{mkey}"), s["cid"]))

    def pay_folk(county, n):
        if n > 0 and county in counties:
            out["folk"][county] = out["folk"].get(county, 0) + n
            return True
        return False

    def pay_church(county, n):
        if n > 0 and county in counties:
            out["church"][county] = out["church"].get(county, 0) + n
            return True
        return False

    dues_mult_of = {}
    mkt_seen = {}                  # county -> [the month's market takings so far, the dues struck on them]

    def pay_market(county, n):
        """The coin of a goods purchase out of the county's store, which is its FOLK's (v2.19 B: the
        market belongs to its folk): they take the price less the market dues, the county's Count
        title the dues (merchant_travel.market_dues, the one rate); a county with no title, all to
        its folk. The dues are struck on the county's RUNNING takings this month, so a hundred small
        purchases owe what one large one would (a penny floor on each would lose them all). The ONE
        batched write carries both (credit_stmts, the folk via the caller)."""
        from db import merchant_travel as _mtd
        tid = county_title.get(county)
        dues = 0
        if tid:
            if county not in dues_mult_of:
                dues_mult_of[county] = _mtd.dues_mult(conn, state, tid, county)
            seen = mkt_seen.setdefault(county, [0, 0])
            seen[0] += int(n)
            dues = max(0, min(int(n), _mtd.market_dues(seen[0], dues_mult_of[county]) - seen[1]))
            seen[1] += dues
            if dues > 0:
                out["title"][tid] = out["title"].get(tid, 0) + dues
        if not pay_folk(county, n - dues) and tid and n - dues > 0:
            out["title"][tid] = out["title"].get(tid, 0) + n - dues   # a county with no folk purse: its market keeper

    def move(cid, n):
        left[cid] -= n
        out["debit"][cid] = out["debit"].get(cid, 0) + n

    holy = {"holy_sites": {}}
    hops = {}
    try:
        from db import holy_sites as _hs, merchant_travel as _mtv
        holy = {"holy_sites": _hs.sites_of(conn) or {}}
        hops = (_mtv.hop_table(conn) or {}).get("hops") or {}
    except Exception as exc:
        print(f"[soul_spend] holy sites unread (pilgrims go abroad): {exc}")

    def site_for(s, aux):
        """The holy site this pilgrim goes to, or None (his faith has none in the world)."""
        if not s.get("faith") or not holy["holy_sites"]:
            return None
        try:
            from db import holy_sites as _hs
            return _hs.nearest(holy, s["faith"], s["county"], hops.get(s["county"]) or None,
                               prefer="great" if str(aux).startswith("pp:") else None)
        except Exception:
            return None

    for s in order:
        cid, st, county = s["cid"], s["station"], s["county"]
        v = s["vals"]
        miser = int(v.get("greed", 0)) >= MISER_GREED
        usual = INCOME_D.get(st, 8)
        scale = 1.0
        if usual and s["income"] > 0:
            scale = _clamp(s["income"] / float(usual), SCALE_MIN, SCALE_MAX)
        row = by_st.setdefault(st, [0, 0, 0])         # souls, wants spent, income received
        row[0] += 1
        row[2] += s["income"]
        unmet = []
        spent = 0
        bought_any = False
        goal = goals.get(cid)
        done_codes = goal[4] if goal is not None else ""
        wshare = _miser_share(v) if miser else 1.0     # a miser spends a greed-reduced share (v2.19 P3)
        vain = vanity_of(v)
        if wshare > 0:
            base = WANTS.get(st) or {}
            lines = {}
            for line, amt in base.items():
                m = scale * wshare
                if line == "alms":
                    m *= _clamp(1.0 + int(v.get("zeal", 0)) / ALMS_ZEAL_DIV
                                + (int(v.get("compassion", 0)) - int(v.get("greed", 0))) / ALMS_VIRTUE_DIV,
                                ALMS_MIN, ALMS_MAX)
                elif line == "drink":
                    m *= _clamp(1.0 - int(v.get("rationality", 0)) / DRINK_RAT_DIV, 0.7, 1.5)
                elif line == "gifts":
                    m *= _clamp(1.0 + (int(v.get("sociability", 0)) - int(v.get("greed", 0))) / GIFT_SOC_DIV, 0.0, 2.0)
                elif line == "dice":
                    if int(v.get("boldness", 0)) - int(v.get("rationality", 0)) < DICE_LEAN:
                        m = 0.0
                lines[line] = _keyed_round(amt * m, "want", cid, line, mkey)
            has_market = market.known(county)
            # goods: cloth, drink (wine for the gentle, ale otherwise), arms
            for line in ("cloth", "drink", "arms"):
                budget = min(lines.get(line, 0), left[cid])
                if lines.get(line, 0) <= 0 or not has_market:
                    continue
                if budget <= 0:
                    continue                      # his own thrift: a want unmet for want of coin costs nothing
                if line == "drink":
                    # the gentle drink wine when the store has it, else ale (and the dossier says so: no
                    # wine is a thing he notices, not a grievance); anyone with no drink at all goes without
                    cost, f1 = 0, 0.0
                    if st in GENTLE and market.room(county, WINE) > 1e-9:
                        cost, f1 = market.buy(county, WINE, budget)
                    c2, f2 = 0, 0.0
                    if f1 < 1.0 and budget - cost > 0:
                        c2, f2 = market.buy(county, ALE, budget - cost)
                    cost += c2
                    fill = f1 + (1.0 - f1) * f2
                    if st in GENTLE and f1 < FILL_MIN:
                        unmet.append("wine")
                        if c2:
                            stats["madedo"] += 1
                elif line == "cloth":
                    cost, fill = market.buy(county, "cloth_bolt", budget)
                else:
                    cost, fill = market.buy(county, "arms_crate", budget)
                if cost:
                    move(cid, cost)
                    spent += cost
                    pay_market(county, cost)
                    stats["goods_d"] += cost
                    bought_any = True
                if fill < FILL_MIN:
                    unmet.append(line)
            # services (the tailor, the alehouse, the groom) -> the county's folk; alms -> the parish
            sv = min(lines.get("services", 0), left[cid])
            if sv > 0 and pay_folk(county, sv):
                move(cid, sv)
                spent += sv
                stats["services_d"] += sv
            al = min(lines.get("alms", 0), left[cid])
            if al > 0 and pay_church(county, al):
                move(cid, al)
                spent += al
                stats["alms_d"] += al
            # a gift to a lover, else a friend: purse to purse, and a little regard
            gf = min(lines.get("gifts", 0), left[cid])
            if gf > 0:
                rcv = ""
                for pool, p in ((book["lovers"].get(cid) or [], GIFT_LOVER_P),
                                (book["friends"].get(cid) or [], GIFT_FRIEND_P)):
                    for b in pool:
                        if h01(f"gift|{cid}|{b}|{mkey}") < p:
                            rcv = b
                            break
                    if rcv:
                        break
                if rcv:
                    move(cid, gf)
                    spent += gf
                    out["credit"][rcv] = out["credit"].get(rcv, 0) + gf
                    out["opinion"].append((rcv, cid, GIFT_OPINION))
                    stats["gifts_d"] += gf
            dc = lines.get("dice", 0)
            if dc > 0 and s["home"]:
                gamblers.setdefault(s["home"], []).append((h01(f"dice|{cid}|{mkey}"), cid, dc))
            # DISPLAY (v2.19 P3): the vain buy fine things at market out of the coin above their reserve and
            # their earmark - wine, furs, spices, cloth - at the market's price, the coin to the county's folk
            # and the lord's dues. Scaled by spare coin and vanity; a humble soul buys none.
            vfac = _clamp((vain + DISPLAY_VANITY_BASE) / (2.0 * DISPLAY_VANITY_BASE), 0.0, 1.0)
            if vfac > 0 and has_market:
                _res_d = _reserve(s) if not miser else max(5, MISER_KEEP_MONTHS * max(5, usual))
                _ear = (int(goal[2]) if goal is not None and len(goal) > 2 and goal[0] not in ("hoard", "keep") else 0)
                spare_d = left[cid] - _res_d - _ear
                if spare_d > 0:
                    per = DISPLAY_RATE * vfac * spare_d / float(len(DISPLAY_GOODS))
                    for g_ in DISPLAY_GOODS:
                        cost, _fill = market.buy(county, g_, min(left[cid], _keyed_round(per, "display", cid, g_, mkey)))
                        if cost:
                            move(cid, cost)
                            spent += cost
                            pay_market(county, cost)
                            stats["goods_d"] += cost
                            stats["display_d"] += cost
                            bought_any = True
        stats["wants_d"] += spent
        row[1] += spent
        # --- grievance / contentment --------------------------------------------------------------
        real = [u for u in unmet if u != "wine"]
        lord = county_lord.get(county) or s["serves"]
        if lord == cid:
            lord = ""
        if real:
            stats["unmet"] += 1
            out["stress"][cid] = out["stress"].get(cid, 0) + GRIEVANCE_STRESS
            if lord and h01(f"grieve|{cid}|{mkey}") < GRIEVANCE_OPINION_P:
                out["opinion"].append((cid, lord, GRIEVANCE_OPINION))
        elif bought_any and not miser:
            stats["met"] += 1
            out["stress"][cid] = out["stress"].get(cid, 0) + CONTENT_STRESS
            if lord and h01(f"content|{cid}|{mkey}") < CONTENT_OPINION_P:
                out["opinion"].append((cid, lord, CONTENT_OPINION))
        if unmet:
            out["unmet"][cid] = sorted(set(unmet))
        # --- the goal -------------------------------------------------------------------------------
        reserve = _reserve(s) if not miser else max(5, MISER_KEEP_MONTHS * max(5, usual))
        # A MISER'S LUMP SUM (v2.19 P3): at most one a month, keyed, weighed against his hoard (his purse less
        # his reserve) and drawn by his temper. Piety and the hunt are struck here (the coin goes to the
        # parish and the folk in this plan); a manor and a feast write through the graph and so are queued
        # for after the commit (apply_outlets).
        if miser and market.known(county) and left[cid] - reserve > 0:
            hoard = left[cid] - reserve
            lord_o = county_lord.get(county) or s["serves"]
            inc = outlet_inclinations(v, vain, cid in (state.get("manors") or {}),
                                      bool(lord_o) and lord_o != cid)
            tot = sum(inc.values())
            if tot > 0 and h01(f"outlet|{cid}|{mkey}") < OUTLET_P * min(1.0, tot):
                r_o = h01(f"outletpick|{cid}|{mkey}") * tot
                acc_o, kind_o = 0.0, ""
                for k_o in sorted(inc):
                    acc_o += inc[k_o]
                    if r_o < acc_o:
                        kind_o = k_o
                        break
                kind_o = kind_o or sorted(inc)[-1]
                bite = hoard * OUTLET_BITE
                done_o = 0                     # (a manor and a feast are only QUEUED here: apply_outlets counts them when paid)
                if kind_o == "manor":
                    try:
                        from db import petitions as _pet
                        if _pet.MANOR_PRICE_D <= bite:
                            out["outlets"].append({"kind": "manor", "cid": cid, "lord": lord_o, "county": county,
                                                   "day": int(d_ord)})
                    except Exception as exc:
                        print(f"[soul_spend] manor outlet skipped: {exc}")
                elif kind_o == "feast":
                    try:
                        from db import feasts as _fe
                        allowed = [t_ for t_, at_ in zip(_fe.TIERS, FEAST_TIER_AT) if at_ <= inc["feast"]]
                        ctx_o = {}                   # his household and guests read once for all his tiers
                        for tier_o in reversed(allowed):
                            q_o = _fe.soul_feast_cost(conn, cid, tier_o, econ_st=econ, fin_state=state, day=int(d_ord),
                                                      purse_d=left[cid], ctx=ctx_o)
                            if q_o["ok"] and int(q_o["total_d"]) <= bite:
                                out["outlets"].append(_fe.soul_feast_descriptor(cid, tier_o, int(d_ord)))
                                break
                    except Exception as exc:
                        print(f"[soul_spend] feast outlet skipped: {exc}")
                elif kind_o == "hunt":
                    if HUNT_D <= bite:
                        fee_o = int(HUNT_D * HUNT_FEE_SHARE) if county_title.get(county) else 0
                        if pay_folk(county, HUNT_D - fee_o):
                            if fee_o:
                                out["title"][county_title[county]] = out["title"].get(county_title[county], 0) + fee_o
                            move(cid, HUNT_D)
                            out["memories"].append((cid, HUNT_MEMORY, ""))
                            done_o = HUNT_D
                elif kind_o == "piety":
                    price_o = max(PIETY_MIN_D, int(hoard * PIETY_SHARE))
                    if price_o <= bite and pay_church(county, price_o):
                        move(cid, price_o)
                        what_o = next(w_ for floor_, w_ in PIETY_KINDS if price_o >= floor_)
                        out["memories"].append((cid, PIETY_MEMORY[what_o], ""))
                        done_o = price_o
                if done_o:
                    stats["outlets"][kind_o] = stats["outlets"].get(kind_o, 0) + 1
                    stats["outlet_d"] += int(done_o)
        if goal is not None and (goal[0] == "hoard") != miser:
            goal = None                                  # a soul's nature changed: he takes a new goal
        if goal is not None and goal[0] == "keep":
            goal = None                                  # a soul with no goal looks again each month
        fate = None                                      # a dowry goal's daughter, once she has left the unwed list
        if goal is not None and goal[0] == "dowry":
            kids = {k for k, _a in (book["daughters"].get(cid) or [])}
            if goal[3] not in kids:
                # she WED or came to the age limit unwed: the chest put by is paid out below (to her new house,
                # or settled on her). She DIED, or nothing is put by: the goal ends, the coin never left the purse
                fate = (book.get("fates") or {}).get(goal[3])
                if not (fate and fate[0] in ("wed", "aged") and int(goal[2]) > 0 and left[cid] > 0):
                    goal, fate = None, None
        gave_up = ""                                     # the kind of goal that failed this month
        if goal is not None:
            while len(goal) < 9:                         # a goal from before the stall clock gets one now
                goal.append(0)
            if not goal[7]:
                goal[7] = ym
            if goal[0] in ("horse", "armour", "house") and _obsolete(goal[0], s):
                why_f = "obsolete"
            elif (goal[0] not in ("hoard", "keep") and fate is None and int(goal[2]) < int(goal[1])
                  and ym - int(goal[7]) >= GOAL_STALL_MONTHS):
                why_f = "stalled"
            else:
                why_f = ""
            if why_f:
                gave_up = goal[0]
                out["memories"].append((cid, _fail_memory(goal[0], why_f),
                                        goal[3] if goal[0] == "dowry" and len(goal) > 3 and goal[3] else ""))
                goal = None
        if goal is None:
            price_arms = market.price_of(county, "arms_crate") if market.known(county) else None
            goal = pick_goal(s, done_codes, book["daughters"], mkey, price_arms, spare=left[cid] - reserve, ym=ym,
                             shun=(gave_up,) if gave_up else ())
            goal[6] = goal[7] = ym
            goals[cid] = goal
            gave_up = ""                                 # (set again only by the wait for goods below)
        if goal[0] == "hoard":
            goal[2] = max(0, left[cid] - reserve)
            goal[1] = 0
        else:
            if goal[0] == "armour" and market.known(county):
                goal[1] = _target("armour", s, market.price_of(county, "arms_crate"))
            free = left[cid] - goal[2] - reserve
            add = int(SAVE_RATE * free) if free > 0 and fate is None else 0     # (a chest being paid out saves no more)
            new_saved = min(goal[1], goal[2] + add)
            stats["saved_d"] += max(0, new_saved - goal[2])
            was_saved = goal[2]
            goal[2] = min(new_saved, left[cid])
            if goal[2] > was_saved:
                goal[7] = ym                             # he is getting somewhere: the stall clock restarts
            # --- completion ------------------------------------------------------------------------
            kind = goal[0]
            paid = 0
            pilgrim_to = ""
            betrothed = None
            if kind == "dowry":
                betrothed = bet_of.get(goal[3])
            ready = goal[1] > 0 and goal[2] >= goal[1] and ym - int(goal[6] or ym) >= GOAL_MIN_MONTHS
            if kind == "dowry":
                if fate is not None:
                    ready = True                         # she has wed (or passed the age): the chest is paid out now
                elif betrothed is not None:
                    ready = False                        # betrothed: he keeps saving, the chest goes when she WEDS
            if goal[8] and not ready:
                goal[8] = 0                              # the wait for goods is over (or never began)
            if ready:
                sum_d = min(goal[2], left[cid])
                if kind == "horse" or kind == "house":
                    if pay_folk(county, sum_d):
                        paid = sum_d
                        move(cid, sum_d)
                        if kind == "horse":
                            out["outlets"].append({
                                "kind": "seek_fortune", "cid": cid,
                                "lord": county_lord.get(county) or s["serves"] or "",
                                "day": int(d_ord),
                            })
                elif kind == "pilgrimage":
                    site = site_for(s, goal[3])
                    paid = sum_d
                    if site and site.get("county") in counties:
                        ch_p = int(sum_d * PILGRIM_CHURCH_SHARE)
                        pay_church(site["county"], ch_p)
                        pay_folk(site["county"], sum_d - ch_p)
                        move(cid, sum_d)
                        out["pilgrims"].append(cid)
                        stats["pilgrim_site_d"] = stats.get("pilgrim_site_d", 0) + sum_d
                        pilgrim_to = site.get("name") or ""
                        out["outlets"].append({
                            "kind": "pilgrimage_trip", "cid": cid,
                            "site_loc": str(site.get("loc") or ""),
                            "site_county": str(site.get("county") or ""),
                            "site_name": str(pilgrim_to or ""),
                            "origin_county": str(county or ""),
                            "home_loc": str(s.get("home") or ""),
                            "day": int(d_ord),
                            "sum_d": int(sum_d), "church_d": int(ch_p), "folk_d": int(sum_d - ch_p),
                        })
                    else:
                        left[cid] -= sum_d
                        out["exit"].append((cid, sum_d, "pilgrimage"))
                        stats["pilgrim_d"] += sum_d
                        pilgrim_to = ""
                    if str(goal[3]).startswith("pp:") and str(goal[3])[3:].isdigit():
                        out["absolve"].append((cid, int(str(goal[3])[3:])))     # vowed for penance: it answers the sin
                elif kind == "armour":
                    if market.known(county) and market.room(county, "arms_crate") + 1e-9 >= ARMOUR_CRATES:
                        cost = int(math.ceil(ARMOUR_CRATES * market.price_of(county, "arms_crate")))
                        if cost <= left[cid]:
                            market.used[(county, "arms_crate")] = market.used.get((county, "arms_crate"), 0.0) + ARMOUR_CRATES
                            paid = cost
                            move(cid, cost)
                            pay_market(county, cost)
                    else:
                        unmet.append("arms")
                        out["unmet"][cid] = sorted(set(unmet))
                        if not goal[8]:
                            goal[8] = ym                  # a full purse begins to wait for goods the market lacks
                        elif ym - int(goal[8]) >= GOAL_BLOCKED_MONTHS:
                            gave_up = kind                # ... and gives up the wait: the goal is re-rolled below
                elif kind == "dowry":
                    dest = _wed_dest(conn, fate[1]) if fate is not None and fate[0] == "wed" else None
                    if dest is not None and dest[0] == "title":
                        out["title"][dest[1]] = out["title"].get(dest[1], 0) + sum_d
                        paid = sum_d
                        move(cid, sum_d)
                    elif dest is not None and dest[0] == "char" and dest[1] != cid:
                        out["credit"][dest[1]] = out["credit"].get(dest[1], 0) + sum_d
                        paid = sum_d
                        move(cid, sum_d)
                    else:                                  # no betrothal: the full chest is settled on the daughter
                        out["credit"][goal[3]] = out["credit"].get(goal[3], 0) + sum_d
                        paid = sum_d
                        move(cid, sum_d)
                if paid:
                    stats["goal_paid_d"] += paid
                    stats["goals_done"][kind] = stats["goals_done"].get(kind, 0) + 1
                    aux = goal[3]
                    out["memories"].append((cid, PILGRIM_MEMORY_AT.format(place=pilgrim_to)
                                            if kind == "pilgrimage" and pilgrim_to else GOAL_MEMORY.get(kind, ""),
                                            aux if kind == "dowry" else ""))
                    token = {"horse": "h", "armour": "a", "house": "t"}.get(kind) or (
                        "d:" + aux if kind == "dowry" else (aux if kind == "pilgrimage" else ""))
                    if token:
                        done_codes = ",".join(x for x in (str(done_codes).split(",") + [token]) if x)
                    price_arms = market.price_of(county, "arms_crate") if market.known(county) else None
                    goal = pick_goal(s, done_codes, book["daughters"], mkey, price_arms, avoid=kind,
                                     spare=left[cid] - reserve, ym=ym)
                    goal[6] = goal[7] = ym
                    goals[cid] = goal
                elif gave_up:
                    out["memories"].append((cid, _fail_memory(kind, "blocked"), ""))
                    price_arms = market.price_of(county, "arms_crate") if market.known(county) else None
                    goal = pick_goal(s, done_codes, book["daughters"], mkey, price_arms, spare=left[cid] - reserve,
                                     ym=ym, shun=(kind,))
                    goal[6] = goal[7] = ym
                    goals[cid] = goal
        goal[4] = done_codes
        goal[5] = ym
        # --- open-handedness: a fortune the goals cannot spend does not pool -------------------------
        if goal[0] != "hoard":
            excess = left[cid] - goal[2] - reserve
            if excess > 0:
                og = int((OPEN_HAND_IDLE_RATE if goal[0] == "keep" else OPEN_HAND_RATE) * excess)
                if og > 0:
                    fo = int(og * OPEN_HAND_FOLK)
                    ch = og - fo
                    if fo and pay_folk(county, fo):
                        move(cid, fo)
                        stats["open_d"] += fo
                    if ch and pay_church(county, ch):
                        move(cid, ch)
                        stats["open_d"] += ch
    # --- dice: coin moves between souls who share a roof (one keyed pairing a month) ---------------
    for roof in sorted(gamblers):
        pool = sorted(gamblers[roof])
        # a gambler stakes only coin that is his to lose: what he has put by for a goal (the earmark stays in the
        # purse) is not in play (review comb b7)
        pool = [g for g in pool if left[g[1]] - _earmark(goals, g[1]) >= DICE_PURSE_MULT * g[2]]
        for i in range(0, len(pool) - 1, 2):
            (_ka, a, sa), (_kb, b, sb) = pool[i], pool[i + 1]
            stake = min(sa, sb)
            if stake <= 0:
                continue
            win, lose = (a, b) if h01(f"dicewin|{a}|{b}|{mkey}") < 0.5 else (b, a)
            move(lose, stake)
            gl = goals.get(lose)
            if gl is not None and gl[0] != "hoard" and gl[2] > left[lose]:
                gl[2] = max(0, left[lose])               # (never more put by than he holds)
            out["credit"][win] = out["credit"].get(win, 0) + stake
            stats["dice_d"] += stake
    # a soul who has since come into land (a title) is no longer in the book - the rulers spend from the
    # chest - and has no use for a horse to seek service: the goal is given up, with its memory (review f8)
    for c in sorted(goals):
        if c in rulers and goals[c][0] == "horse":
            out["memories"].append((c, _fail_memory("horse", "obsolete"), ""))
            goals.pop(c)
    # the units bought leave the stores once (one take a good a county)
    out["takes"] ={k: round(u, 2) for k, u in sorted(market.used.items()) if u > 0}
    # the goal book: drop the unseen, keep the rest
    for c in sorted(goals):
        if ym - int(goals[c][5] or ym) > GOAL_FORGET_MONTHS:
            goals.pop(c, None)
    out["goals"] = goals
    out["stats"] = stats
    out["ms"] = (time.perf_counter() - t0) * 1000.0
    out["player_titles"] = set(player_titles)
    return out


def _wed_dest(conn, husband):
    """Where a mother's chest goes when her daughter has WED: her new house's chest (the last of the
    husband's pool - the highest title, else the landless husband's own purse), as the betrothed path
    always sent it to the receiving house. None when the husband is not known (a widow, an unreadable
    house): the chest is then settled on the daughter herself."""
    if not husband:
        return None
    try:
        from db import feasts
        pool = feasts.house_of(conn, husband).get("pool") or []
    except Exception as exc:
        print(f"[soul_spend] dowry house unread: {exc}")
        return None
    return pool[-1] if pool else None


def _earmark(goals, cid):
    """The coin a soul has put by for his goal: it stays in his purse but is not free to spend or stake."""
    g = goals.get(cid)
    return int(g[2]) if g is not None and g[0] != "hoard" else 0


def _obsolete(kind, s):
    """A goal the soul's station no longer fits: a horse to seek service for a man now past the age, or no
    longer a noble or a knight (or who holds land - the rulers are not in the book at all, see settle); armour
    for a man who is no longer a knight; a cottage for one who is now of the blood."""
    st = s["station"]
    if kind == "horse":
        male = str(s["gender"]).lower().startswith("m")
        young = s["age"] is not None and LANDLESS_MIN_AGE <= s["age"] <= LANDLESS_MAX_AGE
        return not (male and young and st in ("noble", "knight"))
    if kind == "armour":
        return st != "knight"
    if kind == "house":
        return bool(s["noble"])
    return False


def _fail_memory(kind, why):
    """The fixed first-person line a soul keeps of a goal he gave up (no model call)."""
    t = GOAL_FAIL_MEMORY.get(why)
    if isinstance(t, dict):
        return t.get(kind, "")
    # GOAL_WORDS["dowry"] is the dossier's third-person card line ("for her daughter"); the soul's own
    # memory says "my daughter" (fix2 E6)
    what = FAIL_WORDS_OWN.get(kind) or GOAL_WORDS.get(kind, "it")
    return (t or "").format(what=what)


def commit_plan(state, econ, out):
    """The plan is whole: the goal book and the unmet wants go into the finance state, the units bought leave
    the stores (one take a good a county), the month is struck. The folk and church credits are the caller's
    (it holds the folk credit dict and the post-commit econ save)."""
    if out.get("goals") is None:
        return
    from db import econ as _econ
    state["soul_goals"] = out["goals"]
    state["soul_unmet"] = {c: u for c, u in sorted(out["unmet"].items())}
    state["soul_spend_month"] = out["mkey"]
    for (county, good), units in sorted(out["takes"].items()):
        _econ.take(econ, county, good, units)
    st = out["stats"]
    state["soul_spend_last"] = {
        "mkey": out["mkey"], "souls": st["souls"], "wants_d": st["wants_d"], "goods_d": st["goods_d"],
        "services_d": st["services_d"], "alms_d": st["alms_d"], "gifts_d": st["gifts_d"],
        "dice_d": st["dice_d"], "open_d": st["open_d"], "saved_d": st["saved_d"],
        "met": st["met"], "unmet": st["unmet"], "goals_done": dict(sorted(st["goals_done"].items())),
        "goal_paid_d": st["goal_paid_d"], "pilgrim_d": st["pilgrim_d"],
        "display_d": st["display_d"], "outlets": dict(sorted(st["outlets"].items())), "outlet_d": st["outlet_d"]}
    out["done"] = True
    LAST_MONTH.clear()
    LAST_MONTH.update(state["soul_spend_last"])
    LAST_MONTH["ms"] = round(out["ms"], 1)
    LAST_MONTH["reads"] = out["reads"]
    LAST_MONTH["by_station"] = {k: list(v) for k, v in sorted(st["by_station"].items())}


def credit_stmts(out, d_ord):
    """The month's ONE batched write: every soul's purse (what he paid, what a gift or a stake or a
    chest brought him), the market titles, and the stress. A title's ledger line is written only for a
    player's own (the account he reads)."""
    if out.get("goals") is None:
        return []
    stmts = []
    net = {}
    for c, n in out["debit"].items():
        net[c] = net.get(c, 0) - int(n)
    for c, n in out["credit"].items():
        net[c] = net.get(c, 0) + int(n)
    # an exit (a pilgrimage) leaves AFTER the commit (purse.transfer, so the sim counts it); not here
    rows = [{"id": c, "d": n} for c, n in sorted(net.items()) if n]
    if rows:
        stmts.append(("UNWIND $rows AS r MATCH (c:Character {id: r.id}) SET c.gold = "
                      "CASE WHEN coalesce(c.gold, 0) + r.d < 0 THEN 0 ELSE coalesce(c.gold, 0) + r.d END",
                      {"rows": rows}))
    trows = [{"id": t, "d": int(n)} for t, n in sorted(out["title"].items()) if int(n) > 0]
    if trows:
        stmts.append(("UNWIND $rows AS r MATCH (t:TitleNode {id: r.id}) SET t.gold = coalesce(t.gold, 0) + r.d",
                      {"rows": trows}))
        lrows = [{"id": f"led|{r['id']}|{int(d_ord)}|purse|souls_market|{out['mkey']}", "t": r["id"],
                  "d": int(d_ord), "n": r["d"],
                  "l": json.dumps([{"label": "Your share of what the county's folk spent at its market", "amount": r["d"]}])}
                 for r in trows if r["id"] in out.get("player_titles", ())]
        if lrows:
            stmts.append(("UNWIND $rows AS r CREATE (l:LedgerNode {id: r.id, title_id: r.t, day: r.d, kind: 'purse', "
                          "net: r.n, lines: r.l})", {"rows": lrows}))
    srows = [{"id": c, "d": int(n)} for c, n in sorted(out["stress"].items()) if n]
    if srows:
        stmts.append(("UNWIND $rows AS r MATCH (c:Character {id: r.id}) SET c.stress = "
                      "CASE WHEN coalesce(c.stress, 0) + r.d < 0 THEN 0 WHEN coalesce(c.stress, 0) + r.d > 100 THEN 100 "
                      "ELSE coalesce(c.stress, 0) + r.d END", {"rows": srows}))
    return stmts


def apply_econ(econ, out):
    """After the commit: the parish's share of the alms and the open hand reaches church_d (the folk's is
    the caller's folk_credit)."""
    for county, n in sorted(out.get("church", {}).items()):
        c = (econ.get("counties") or {}).get(county)
        if isinstance(c, dict) and int(n) > 0:
            c["church_d"] = int(c.get("church_d") or 0) + int(n)


def apply_after_commit(conn, out, d):
    """After the month's commit, never inside it: the pilgrims' coin leaves the map (purse.transfer, so the
    balance sim counts it), the opinion moves (one read, two batched writes) and the fixed-narration
    memories of the goals reached."""
    if not out.get("done"):
        return
    t0 = time.perf_counter()
    from db import purse
    gone = set()
    for cid, n, why in out["exit"]:
        try:
            if purse.transfer(conn, (purse.CHAR, cid), None, int(n), why, partial=True) > 0:
                gone.add(cid)
        except Exception as exc:
            print(f"[soul_spend] exit of {cid} skipped: {exc}")
    # a pilgrimage vowed for PENANCE answers the sin it was vowed for: the soul's unabsolved grave deeds up to
    # the one he vowed on are absolved, in ONE batched write (the pilgrim who never set out stays unabsolved)
    sins = []
    gone |= set(out.get("pilgrims") or [])         # paid to a holy site in the month's commit: they went
    pilg = [{"c": cid, "m": int(minute)} for cid, minute in out.get("absolve") or [] if cid in gone]
    if pilg:
        # ONE batched read for every pilgrim (a query a pilgrim was a Kuzu round trip each: fix2 E7)
        try:
            for (did,) in _rows(conn, "UNWIND $rows AS r MATCH (c:Character {id: r.c})-[e:INVOLVED_IN]->(x:Deed) "
                                      "WHERE e.role = 'actor' AND coalesce(x.absolved, false) = false "
                                      "AND coalesce(x.minute, 0) <= r.m "
                                      "AND (coalesce(x.severity, 0) >= $sev OR x.crime_key IN $grave) "
                                      "RETURN DISTINCT x.id ORDER BY x.id",
                                {"rows": pilg, "sev": PILGRIM_GRAVE_SEVERITY,
                                 "grave": list(PILGRIM_GRAVE_CRIMES)}):
                sins.append(did)
        except Exception as exc:
            print(f"[soul_spend] sins of the pilgrims unread: {exc}")
    if sins:
        try:
            conn.execute("UNWIND $ids AS i MATCH (x:Deed {id: i}) SET x.absolved = true, x.absolved_by = 'pilgrimage'",
                         {"ids": sorted(set(sins))})
        except Exception as exc:
            print(f"[soul_spend] absolution skipped: {exc}")
    moves = {}
    for a, b, dl in out["opinion"]:
        if a != b:
            moves[(a, b)] = moves.get((a, b), 0) + int(dl)
    moves = {k: v for k, v in moves.items() if v}
    if moves:
        try:
            a_ids = sorted({a for a, _ in moves})
            b_ids = sorted({b for _, b in moves})
            have = {}
            for a, b, sc in _rows(conn, "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) "
                                        "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id, r.score",
                                  {"a": a_ids, "b": b_ids}):
                have[(a, b)] = int(sc or 0)
            upd, new = [], []
            for (a, b), dl in sorted(moves.items()):
                if (a, b) in have:
                    upd.append({"a": a, "b": b, "s": max(-100, min(100, have[(a, b)] + dl))})
                else:
                    new.append({"a": a, "b": b, "s": max(-100, min(100, dl))})
            if upd:
                conn.execute("UNWIND $rows AS r MATCH (a:Character {id: r.a})-[e:OPINION_OF]->"
                             "(b:Character {id: r.b}) SET e.score = r.s", {"rows": upd})
            if new:
                conn.execute("UNWIND $rows AS r MATCH (a:Character {id: r.a}), (b:Character {id: r.b}) "
                             "CREATE (a)-[:OPINION_OF {score: r.s}]->(b)", {"rows": new})
        except Exception as exc:
            print(f"[soul_spend] opinion moves skipped: {exc}")
    if out["memories"]:
        try:
            from db import memory_gen
            now_min = d.toordinal() * 1440 + 480
            for cid, text, about in out["memories"]:
                if text:
                    memory_gen.write_moment(conn, cid, text, GOAL_MEMORY_IMPORTANCE, now_min,
                                            about_id=about or None)
        except Exception as exc:
            print(f"[soul_spend] goal memories skipped: {exc}")
    out["ms"] += (time.perf_counter() - t0) * 1000.0
    if LAST_MONTH:
        LAST_MONTH["ms"] = round(out["ms"], 1)


def earmark_spent(state, cid, n):
    """A coin of the soul's hoard has been SPENT after the plan was struck (a manor bought, a feast held):
    the hoard goal's earmark falls by it, or a miser who dies later in the month would lose a buried chest
    that is already gone (hoard_lost reads goal[2]). Only the hoard goal is an earmark of his whole purse."""
    g = (state.get("soul_goals") or {}).get(cid)
    if isinstance(g, list) and len(g) >= 3 and g[0] == "hoard" and int(n) > 0:
        g[2] = max(0, int(g[2]) - int(n))


def outlet_booked(state, kind, n):
    """The month's account of the misers' lump sums counts a manor or a feast only once it is PAID
    (the lord may refuse, the player's petition may wait): state["soul_spend_last"]."""
    last = state.get("soul_spend_last")
    if not isinstance(last, dict) or int(n) <= 0:
        return
    outs = last.setdefault("outlets", {})
    outs[kind] = int(outs.get(kind, 0)) + 1
    last["outlet_d"] = int(last.get("outlet_d") or 0) + int(n)
    LAST_MONTH["outlets"] = dict(sorted(outs.items()))
    LAST_MONTH["outlet_d"] = last["outlet_d"]


def apply_outlets(conn, out, d, econ, state):
    """AFTER the commit and the econ save: the misers' lump sums that write through the graph (v2.19 P3).
    A feast is HELD (feasts.hold_queued, in the econ and finance state the pass holds - the caller saves
    both again: a second load/save here would be clobbered by the pass's own). A manor is ASKED of his
    lord (petitions.ask_manor: an NPC lord answers on the spot by temperament, the player is sent a
    petition), with the SAME finance state threaded through (`state=`) so the grant writes its `manors`
    book into the pass's own state, which the caller saves. What is actually paid is counted here (the
    month's account) and comes off the soul's hoard earmark. Never raises; returns [(kind, cid)] for
    what was done."""
    done = []
    descs = list(out.get("outlets") or [])
    if not out.get("done") or not descs:
        return done
    day = d.toordinal() if hasattr(d, "toordinal") else int(d)
    feast_q = [x for x in descs if x.get("kind") == "soul_feast"]
    if feast_q:
        try:
            from db import feasts
            for r in feasts.hold_queued(conn, feast_q, econ_st=econ, fin_state=state):
                if r.get("ok"):
                    done.append(("feast", r.get("host")))
                    paid_f = int(r.get("coin_d") or 0)
                    earmark_spent(state, r.get("host"), paid_f)
                    outlet_booked(state, "feast", paid_f)
        except Exception as exc:
            print(f"[soul_spend] feasts skipped: {exc}")
    manor_q = sorted((x for x in descs if x.get("kind") == "manor"), key=lambda x: str(x.get("cid")))
    if manor_q:
        try:
            from db import petitions
            for x in manor_q:
                res = petitions.ask_manor(conn, x["cid"], x["lord"], day, county=x.get("county") or "", state=state)
                if res.get("how") == "granted":
                    done.append(("manor", x["cid"]))
                    try:
                        from db import memory_gen
                        memory_gen.write_moment(conn, x["cid"], MANOR_MEMORY, GOAL_MEMORY_IMPORTANCE,
                                                day * 1440 + 480)
                    except Exception as exc:
                        print(f"[soul_spend] manor memory skipped: {exc}")
        except Exception as exc:
            print(f"[soul_spend] manors skipped: {exc}")
    seek_q = sorted((x for x in descs if x.get("kind") == "seek_fortune"), key=lambda x: str(x.get("cid")))
    if seek_q:
        try:
            from db import journey_runtime, lieges, merchant_stay, merchant_travel as _mt, seekers
            away = journey_runtime.travelling_cids(_mt._journeys(conn)) | merchant_stay.staying_cids(econ)
            sk_store = (state.get(seekers.STORE_KEY) or {}) if isinstance(state, dict) else {}
            cast_set = {
                str(v.get("cid") if isinstance(v, dict) else v)
                for v in ((state.get("castellans") or {}).values() if isinstance(state, dict) else ())
                if v
            }
            _no_seek_roles = {"Player", merchant_stay.ROLE, "Household Knight", "Heir", "Consort", "Castellan"}
            for x in seek_q:
                scid = str(x.get("cid") or "")
                if not scid or scid in away or scid in cast_set or lieges.is_ruler(conn, scid):
                    continue
                if isinstance(sk_store.get(scid), dict) and not seekers._done(sk_store[scid]):
                    continue
                if seekers.is_active_seeker(conn, scid):
                    continue
                srow = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), "
                                   "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false), c.roles, "
                                   "coalesce(c.council_of, ''), coalesce(c.serves_cid, '')",
                             {"c": scid})
                if not srow:
                    continue
                sdead, sgaol, sout = bool(srow[0][0]), int(srow[0][1] or 0), bool(srow[0][2])
                sroles, scouncil, sserves = list(srow[0][3] or []), str(srow[0][4] or ""), str(srow[0][5] or "")
                if sdead or sgaol > day or sout or scouncil or sserves or (set(sroles) & _no_seek_roles):
                    continue
                if _mt._is_prisoner(conn, scid):
                    continue
                if _rows(conn, "MATCH (:Character {id: $c})-[:MARRIED_TO]-(sp:Character) "
                               "WHERE coalesce(sp.is_dead, false) = false RETURN sp.id ORDER BY sp.id LIMIT 1",
                         {"c": scid}):
                    continue
                if _rows(conn, "MATCH (:Character {id: $c})-[:HEIR_TO]->(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1",
                         {"c": scid}):
                    continue
                try:
                    if _rows(conn, "MATCH (:Character {id: $c})-[:GOVERNS]->(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1",
                             {"c": scid}):
                        continue
                except Exception:
                    pass
                rec = seekers.leave_service(conn, state, scid, x.get("lord") or "", "seek_fortune", day)
                if rec is not None:
                    done.append(("seek_fortune", scid))
        except Exception as exc:
            print(f"[soul_spend] seek_fortune departures skipped: {exc}")
    pilg_q = [x for x in descs if x.get("kind") == "pilgrimage_trip"]
    if pilg_q:
        try:
            from db import merchant_travel as _mt
            in_span = False
            try:
                import tick_engine as _te_sp
                in_span = bool(getattr(_te_sp, "SPAN_OPEN", False))
            except Exception:
                in_span = False
            clk_day = _mt._clock(conn)[0]
            if not in_span and abs(int(clk_day) - int(day)) <= 2:
                for x in _mt.sort_pilgrims(conn, pilg_q):
                    prow = _mt.dispatch_pilgrimage(
                        conn, x["cid"], x.get("site_loc") or "", x.get("site_county") or "",
                        x.get("site_name") or "", x.get("home_loc") or "",
                        x.get("origin_county") or "", day, econ_st=econ,
                        earmark_church_d=int(x.get("church_d") or 0), earmark_folk_d=int(x.get("folk_d") or 0))
                    if prow is not None:
                        done.append(("pilgrimage_trip", x["cid"]))
        except Exception as exc:
            print(f"[soul_spend] pilgrimage trips skipped: {exc}")
    return done


# ---------------------------------------------------------------------------
# A dead miser's hoard
# ---------------------------------------------------------------------------

def hoard_lost(state, cid, gold, mkey=""):
    """The share of a dead soul's purse that is LOST - a miser's buried chest nobody finds (an exit,
    scarcity v2.14 #7). Keyed on the soul; only a soul whose goal is the hoard can lose one, and then in
    HOARD_LOST_P of cases the hoard (what he held above one month of income) is gone and the rest
    passes by the estate rules. Returns pence lost (0 for everyone else). The caller (death_engine's
    estate) takes it off the coin before the heirs are named and sends it to the world."""
    g = (state.get("soul_goals") or {}).get(cid)
    if not (isinstance(g, list) and g and g[0] == "hoard") or int(gold) <= 0:
        return 0
    if h01(f"hoardlost|{cid}") >= HOARD_LOST_P:
        return 0
    return max(0, min(int(gold), int(g[2])))


# ---------------------------------------------------------------------------
# What the player sees
# ---------------------------------------------------------------------------

def concerns_of(state, cid):
    """A soul's concerns for the dossier: the goal he is saving for and what he could not get last
    month. {"goal": {...}, "unmet": [str], "line": str} or None when he has neither. Fixed narration."""
    from db import finance_model as fm
    g = (state.get("soul_goals") or {}).get(cid)
    u = (state.get("soul_unmet") or {}).get(cid) or []
    out = {}
    if isinstance(g, list) and len(g) >= 3 and g[0] in GOAL_WORDS:
        kind, target, saved = g[0], int(g[1] or 0), int(g[2] or 0)
        goal = {"kind": kind, "text": GOAL_WORDS[kind], "saved_d": saved, "saved_s": fm.fmt_lsd(saved)}
        if kind != "hoard" and target > 0:
            goal["target_d"] = target
            goal["target_s"] = fm.fmt_lsd(target)
            goal["pct"] = int(_clamp(100 * saved / float(target), 0, 100))
            goal["line"] = f"Saving for {GOAL_WORDS[kind]} ({goal['pct']}% put by)"
        else:
            goal["line"] = f"Laying by {GOAL_WORDS[kind]}" if kind == "hoard" else f"Saving for {GOAL_WORDS[kind]}"
        out["goal"] = goal
    words = [UNMET_WORDS[x] for x in u if x in UNMET_WORDS]
    if words:
        out["unmet"] = [w[0].upper() + w[1:] for w in words]
    return out or None


def view(state):
    """The last month's figures, for the household view and the sim: {} before the first."""
    last = state.get("soul_spend_last")
    return dict(last) if isinstance(last, dict) else {}
