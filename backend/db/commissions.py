"""
commissions.py - buying clothes, the made-to-measure half (Living Towns; docs/OPEN_ITEMS.md
"Buying clothes"; the design is logs/towns2/WP-C2.md and Argon's plan review).

A lord orders a garment (or, at the smith's, a better-grade blade or harness) at a counter; it is
made in a number of days by the work; he collects it at the same counter and pays the rest.

WHO TAKES ORDERS: the Tailor (any cloth garment; cloth up to tier 2 in a town, any tier in a
city), the Draper and the Mercer (any cloth garment, any tier; cities), and the Blacksmith /
Smithy (the better grade the off-the-peg counter does not stock: a longsword, a hauberk, a coat
of plates, a breastplate), and the Jeweler (the jeweller, 2026-11-12: a ring, a brooch, a chain,
a circlet or an arm-ring in a chosen metal, with an optional stone and an optional ENGRAVING picked
from the server's own list - none, the arms of his house, a pious word of his faith, or the name
of a soul he can name - never typed; ready in 3-7 days, an inscription a day more; priced by
outfit_values.price x COMMISSION_MULT, so every metal, stone and inscription moves the quote).

THE ORDER is ONE EventNode, type 'commission': subject = the lord, target = the maker (the
keeper), room = the shop, and `detail` = {inst, phrase, shop_sid, shop_title, price, paid,
due_day, ordered_day, kind, ...}. state 'ordered' -> 'ready' (settled lazily when the counter is
read, and by `ready` arithmetic everywhere else) -> 'collected' | 'lapsed'. Every STRING column
of the EventNode is written (Kuzu law 10).

THE COIN goes through the shop's till exactly as trade_engine.buy moves it: HALF (the deposit,
`total // 2`) is paid when the order is placed, the rest (`total - deposit`: the odd penny is in the
second half, so the two always sum to the price shown) when it is collected, both at the price
fixed at the order (the day's haggle is applied ONCE, at the order). A maker who dies before it
is ready: the order passes to the shop's living master; with none the deposit is returned out of
the till (the exact inverse of the order: min(paid, till), the rest is lost to the lord and a
plain line says so) and the order lapses. A dead man's purse is zeroed at his death
(death_engine), so there is no "estate purse" to refund from.

THE SUMPTUARY LAW is the buyer's own ceiling (outfit_values.caps_for(stations_of(soul))) and the
MAKER's trade is another: a town tailor does not keep cloth above tier 2. Both are per axis
(fabric, dye, trim, pattern) on outfit_values.instance_tiers. The menu shows the forbidden rungs
with their reasons so the picker can grey them.

WHAT THE LORD KNOWS: his own order is his own promise to himself; it shows in the calendar on its
due day and on every day it then waits (calendar_view reads `calendar_lines`).
"""
import datetime
import json
import random
import uuid
import zlib

from db import clothes_shop as cs
from db import finance_model as fm
from db import heraldry_store
from db import outfit_catalogue as OC
from db import outfit_store
from db import outfit_values as OV
from db import purse as coin
from db import stables
from db import station_jobs
from db import trade_catalog as tc
from db import trade_engine as te

COMMISSION_MULT = 1.5          # the price of the fitting, over the garment's price
MAX_OPEN_PER_SHOP = 4          # what one maker's bench holds for one lord at a time
LAPSE_SHOWN_DAYS = 14          # a lapsed order stays on the counter's line this long

CLOTH_SHOPS = ("Tailor", "Draper", "Mercer")
ARMS_SHOPS = ("Blacksmith", "Smithy")
JEWEL_SHOPS = ("Jeweler",)          # the jeweller (2026-11-12): rings, brooches, chains, circlets
BOOK_SHOPS = ("Scribe",)            # P2 Scribe commissions: manuscript copies minted as goods items
HORSE_SHOPS = ("Stables",)          # bespoke horse-finding commissions (palfrey, courser, destrier)
HORSE_KINDS = ("palfrey", "courser", "destrier")
COMMISSION_SHOPS = CLOTH_SHOPS + ARMS_SHOPS + JEWEL_SHOPS + BOOK_SHOPS + HORSE_SHOPS
KEY_COPY = "key_copy"                # a key cut from another, at the smith's (inn-arrival W2c)

# Days a jeweller's work takes ("3-7 days by the work"): a plain ring or a pin is quick, a signet
# or a chain slower, a circlet the longest. An inscription adds a day (INSCRIBE_DAYS).
_JEWEL_DAYS = {"plain_ring": 3, "ring_brooch": 3, "dress_pin": 3, "arm_ring": 4, "bracelet": 4,
               "hammer_pendant": 4, "signet_ring": 5, "chain": 5, "pendant": 5,
               "pendant_cross": 5, "circlet": 6}
INSCRIBE_DAYS = 1
JEWEL_NAMES_MAX = 80               # the names of known souls the engraving chip offers

# The better grade the smith makes to measure (arms.py: the catalogue's next grade; the price is
# the off-the-peg good's price x the grade factor, never an invented stat).
ARMS_KINDS = {
    "longsword": ("sword", 1.5, 7),          # great sword: dl 3 against the arming sword's 2
    "hauberk": ("mail_shirt", 1.5, 14),      # protection 3 against the haubergeon's 2
    "coat_of_plates": ("mail_shirt", 1.75, 14),
    "breastplate": ("mail_shirt", 1.75, 14),
}

# Manuscripts a Scribe copies to order (P2: minted as goods ItemNodes, never OC.CATALOGUE garments;
# trade_catalog.GOODS has no book entries, so this short 1066 catalog is the source of truth here).
# Copying takes days by price: one day per 2s (24d) of parchment, ink and hand, at least 3 days.
BOOK_PENCE_PER_DAY = 24
BOOK_KINDS = {
    "book_grammar": {
        "noun": "Latin Grammar of Donatus",
        "price": 96,
        "gloss": "the schoolroom Ars Minor in a plain clerk's hand",
    },
    "book_herbal": {
        "noun": "Book of Simples and Herbs",
        "price": 120,
        "gloss": "roots, simples and physick after Dioscorides",
    },
    "book_boethius": {
        "noun": "Consolation of Philosophy",
        "price": 144,
        "gloss": "Boethius on fortune and wisdom, bound in calfskin",
    },
    "book_laws": {
        "noun": "Book of Dooms and Shire-Law",
        "price": 168,
        "gloss": "the old kings' dooms and customs of the shire",
    },
    "book_bestiary": {
        "noun": "Bestiary",
        "price": 216,
        "gloss": "beasts, birds and their natures in red and black ink",
    },
    "book_chronicle": {
        "noun": "Chronicle of the Kings",
        "price": 240,
        "gloss": "annals of the realm's kings, bishops and great years",
    },
    "book_psalter": {
        "noun": "Latin Psalter",
        "price": 288,
        "gloss": "the Book of Psalms in Latin, with rubricated initials",
    },
    "book_gospels": {
        "noun": "Illuminated Gospel-Book",
        "price": 360,
        "gloss": "the Four Gospels in fair uncial, rubricated and touched with gilt",
    },
}

_CLOTH_SLOTS = ("shirt", "smallclothes", "body", "over", "outer", "legs", "head", "girdle", "purse")
_DAYS_BY_SLOT = {"shirt": 2, "smallclothes": 2, "legs": 2, "head": 2, "girdle": 2, "purse": 2,
                 "outer": 4}
_DAYS_BY_GID = {"houppelande": 6, "mantle": 3, "travel_cloak": 3}
_AXIS_WORDS = (("fabric", "cloth"), ("dye", "dye"), ("trim", "trim"), ("pattern", "weave"))
_TRADE_WORD = {"Tailor": "tailor", "Draper": "draper", "Mercer": "mercer"}


def _rows(conn, q, p=None):
    return te._rows(conn, q, p)


def _one(conn, q, p=None):
    return te._one(conn, q, p)


# ---------------------------------------------------------------------------
# What a maker can make
# ---------------------------------------------------------------------------

def _is_commissionable(gid):
    g = OC.CATALOGUE[gid]
    return (g["slot"] in _CLOTH_SLOTS and g["roles"] is None and g["faiths"] is None
            and gid not in OV.OCCASION and any(f in OC.FABRICS for f in g["fabrics"]))


def cloth_kinds():
    """Every garment key a clothier will cut to measure, in catalogue order."""
    return [gid for gid in OC.CATALOGUE if _is_commissionable(gid)]


def book_price(gid):
    return int(BOOK_KINDS[gid]["price"])


def book_days(price):
    """Days copying a book takes, scaled by its base price in pence."""
    return max(3, int(price) // BOOK_PENCE_PER_DAY)


def horse_price(breed):
    return int(stables.BREEDS[breed]["price"])


def days_for(gid):
    """Days the work takes (the design: coat or gown 4-6, hose 2, a cloak 3, a sword 7, mail 14,
    a book by its price, a bespoke horse by breed)."""
    if gid in ARMS_KINDS:
        return ARMS_KINDS[gid][2]
    if gid in BOOK_KINDS:
        return book_days(book_price(gid))
    if gid in HORSE_KINDS:
        return int(stables.BREEDS[gid]["days"])
    if gid in _JEWEL_DAYS:
        return _JEWEL_DAYS[gid]
    if gid in _DAYS_BY_GID:
        return _DAYS_BY_GID[gid]
    slot = OC.CATALOGUE[gid]["slot"]
    if slot in ("body", "over"):
        return 4 + zlib.crc32(gid.encode()) % 3
    return _DAYS_BY_SLOT.get(slot, 3)


def maker_caps(ctxt):
    """The cloth the maker's trade works, per axis: a town tailor keeps tier 2, a city's tailor and
    every draper and mercer any tier."""
    sub = ctxt.get("subcat")
    top = 4
    if sub in ("Tailor", "Jeweler") and ctxt.get("settlement_type") != "City":
        top = 2          # a town jeweller works silver and gilt, amber and garnet; gold is a city's
    return {"fabric": top, "dye": top, "trim": top, "pattern": top}


def arms_price(gid):
    good, factor, _days = ARMS_KINDS[gid]
    return max(2, int(round(tc.good_price(good) * factor)))


def _dye_names(gid, fabric):
    g = OC.CATALOGUE[gid]
    if not g["dyeable"]:
        return []
    return list(OV._dye_options(gid, fabric, 4))


def _reason(axis_word, who):
    return (f"the sumptuary law forbids you {axis_word} of that rank" if who == "law"
            else f"nobody here works {axis_word} of that rank")


def _tier_of(axis, key):
    table = {"fabric": None, "dye": OC.DYES, "trim": OC.TRIMS, "pattern": OC.PATTERNS}[axis]
    if axis == "fabric":
        return OV._mat_tier(key)
    if axis == "trim":
        return OV._trim_tier(key)         # cloth trims and jewellers' stones alike
    return int(table[key]["tier"]) if key in table else 0


def _verdict(axis, key, bcaps, mcaps):
    """None when the buyer may wear it and the maker works it, else the plain reason."""
    t = _tier_of(axis, key)
    word = dict(_AXIS_WORDS)[axis]
    if t > int(mcaps[axis]):
        return _reason(word, "maker")
    if t > int(bcaps[axis]):
        return _reason(word, "law")
    return None


# ---------------------------------------------------------------------------
# Building and pricing one order
# ---------------------------------------------------------------------------

def _inst_for_arms(gid, seed):
    from db import arms
    return arms.make_garment_instance(gid, "commission", seed=seed)


def build_cloth(spec, bcaps, mcaps, seed):
    """-> (inst, None) or (None, reason). The lord's choices, validated against the catalogue and
    both ceilings; the cut he did not choose is the maker's (rolled from `seed`)."""
    gid = str(spec.get("g") or "")
    if gid not in OC.CATALOGUE or not _is_commissionable(gid):
        return None, "nobody here makes that"
    g = OC.CATALOGUE[gid]
    fabs = [f for f in g["fabrics"] if f in OC.FABRICS]
    fabric = spec.get("fabric") or min(fabs, key=OV._mat_tier)
    if fabric not in fabs:
        return None, "that cloth does not suit the garment"
    pats = list(g["patterns"])
    pattern = spec.get("pattern") or ("plain" if "plain" in pats else pats[0])
    if pattern not in pats:
        return None, "that weave does not suit the garment"
    inst = {"g": gid, "slot": g["slot"], "fabric": fabric, "pattern": pattern}
    opts = _dye_names(gid, fabric)
    # a colour he did not choose is the plainest the cloth offers within both ceilings
    dye_cap = min(int(bcaps["dye"]), int(mcaps["dye"]))
    by_tier = sorted(opts, key=lambda d: (_tier_of("dye", d), d))
    dye = spec.get("dye")
    if g["dyeable"]:
        if dye is None:
            within = [d for d in by_tier if _tier_of("dye", d) <= dye_cap]
            dye = (within or by_tier or [None])[0]
        if dye is not None:
            if dye not in opts:
                return None, "that dye does not suit the cloth"
            inst["dye"] = dye
        dye2 = spec.get("dye2")
        if pattern == "mi-parti":
            if dye2 is None:
                others = [d for d in by_tier if d != dye]
                within2 = [d for d in others if _tier_of("dye", d) <= dye_cap]
                dye2 = (within2 or others or [None])[0]
            if dye2 is not None:
                if dye2 not in opts:
                    return None, "that dye does not suit the cloth"
                inst["dye2"] = dye2
        elif dye2:
            return None, "a second colour is only for a mi-parti"
    elif dye:
        return None, "that garment is not dyed"
    trim = spec.get("trim")
    if trim:
        if trim not in g["trims"]:
            return None, "that trim does not suit the garment"
        inst["trim"] = trim
    # the cut: what he chose, and the rest the maker's
    ctx = cs._roll_ctx(gid, ("royal",), seed)
    rolled = OV.roll_instance(random.Random(seed), gid, ctx, allow_trim=False) or {}
    params = dict(rolled.get("params") or {})
    chosen = spec.get("params") or {}
    if not isinstance(chosen, dict):
        return None, "the cut is not understood"
    for name, val in chosen.items():
        if name not in g["params"] or val not in g["params"][name]:
            return None, "that cut does not suit the garment"
        params[name] = val
    if params:
        inst["params"] = params
    tiers = OV.instance_tiers(inst)
    for axis, word in _AXIS_WORDS:
        if tiers[axis] > int(mcaps[axis]):
            return None, _reason(word, "maker")
    for axis, word in _AXIS_WORDS:
        if tiers[axis] > int(bcaps[axis]):
            return None, _reason(word, "law")
    return inst, None


def quote_cloth(ctxt, inst):
    base = OV.price(inst)
    total = max(2, int(round(base * COMMISSION_MULT * float(ctxt.get("haggle_buy", 1.0))
                           * float(ctxt.get("gentry_mult", 1.0)))))
    return total


def quote_arms(ctxt, gid):
    return max(2, int(round(arms_price(gid) * float(ctxt.get("haggle_buy", 1.0))
                            * float(ctxt.get("gentry_mult", 1.0)))))


def quote_book(ctxt, gid):
    return max(2, int(round(book_price(gid) * float(ctxt.get("haggle_buy", 1.0))
                            * float(ctxt.get("gentry_mult", 1.0)))))


def quote_horse(ctxt, breed):
    return max(2, int(round(horse_price(breed) * float(ctxt.get("haggle_buy", 1.0))
                            * float(ctxt.get("gentry_mult", 1.0)))))


# ---------------------------------------------------------------------------
# The jeweller's work: the piece, the metal, the stone and an ENGRAVING chosen from a list
# ---------------------------------------------------------------------------

_JEWEL_WORDS = (("fabric", "metal"), ("trim", "stones"))


def _is_jewel(gid):
    return gid in OC.JEWELLERY


def _lord_faith(conn, pid):
    soul = outfit_store.soul_of(conn, pid)
    return OV.faith_key((soul or {}).get("religion_id"))


def jewel_kinds(faith):
    """The jewellery a lord's faith lets him order: every catalogue piece except a faith's own
    that is not his (a cross is not made for a Norse lord, a hammer not for a Catholic)."""
    return [gid for gid, g in OC.JEWELLERY.items()
            if g["faiths"] is None or faith in g["faiths"]]


def engraving_options(conn, pid):
    """The engravings the lord may choose, SERVER-served, never typed: [{kind, label, ...}].
    none; the lord's arms (the arms of his house, if his house has any); a pious word by his
    faith; and the name of a soul he can name (KNOWS_NAME), his own kin first. Each carries
    the text that goes on the piece."""
    out = [{"kind": "none", "label": "No engraving", "text": ""}]
    try:
        arms = heraldry_store.arms_of_characters(conn, [pid]).get(pid)
    except Exception:
        arms = None
    if arms:
        out.append({"kind": "arms", "label": "The arms of your house",
                    "text": f"the arms of {arms['house']}"})
    word = OC.PIOUS_WORDS.get(_lord_faith(conn, pid) or "")
    if word:
        out.append({"kind": "faith", "label": f"A pious word: {word}", "text": f"the words {word}"})
    names = known_names(conn, pid)
    if names:
        out.append({"kind": "name", "label": "A name", "names": names})
    return out


def known_names(conn, pid):
    """[{cid, name}] of the souls the lord can put a name to (KNOWS_NAME), spouse and kin first,
    then by name; at most JEWEL_NAMES_MAX. The dead are named too: a ring for a name is a
    remembrance as often as a gift."""
    kin = set()
    for q in ("MATCH (a:Character {id: $p})-[:MARRIED_TO]-(b:Character) RETURN b.id",
              "MATCH (a:Character {id: $p})-[:IS_PARENT_OF]->(b:Character) RETURN b.id",
              "MATCH (b:Character)-[:IS_PARENT_OF]->(a:Character {id: $p}) RETURN b.id"):
        try:
            kin |= {r[0] for r in _rows(conn, q, {"p": pid})}
        except Exception:
            pass
    rows = _rows(conn, "MATCH (a:Character {id: $p})-[:KNOWS_NAME]->(b:Character) "
                       "WHERE b.id <> $p AND coalesce(b.name, '') <> '' "
                       "RETURN DISTINCT b.id, b.name ORDER BY b.name, b.id", {"p": pid})
    named = [{"cid": r[0], "name": str(r[1])} for r in rows]
    named.sort(key=lambda n: (n["cid"] not in kin, n["name"], n["cid"]))
    return named[:JEWEL_NAMES_MAX]


def _engraving_params(conn, pid, ask):
    """-> (params dict, None) or (None, reason). `ask` is the lord's chip: a dict
    {"kind": none|arms|faith|name, "cid"?}. It is RESOLVED here, from the server's own facts:
    the text never comes from the client."""
    if ask in (None, "", "none") or (isinstance(ask, dict) and ask.get("kind") in (None, "", "none")):
        return {}, None
    if not isinstance(ask, dict):
        return None, "that engraving is not understood"
    kind = ask.get("kind")
    if kind == "arms":
        arms = heraldry_store.arms_of_characters(conn, [pid]).get(pid)
        if not arms:
            return None, "your house has no arms to engrave"
        return {"engraving": f"the arms of {arms['house']}", "engraved_kind": "arms"}, None
    if kind == "faith":
        word = OC.PIOUS_WORDS.get(_lord_faith(conn, pid) or "")
        if not word:
            return None, "your faith has no word to engrave"
        return {"engraving": f"the words {word}", "engraved_kind": "faith"}, None
    if kind == "name":
        cid = str(ask.get("cid") or "")
        row = _one(conn, "MATCH (a:Character {id: $p})-[:KNOWS_NAME]->(b:Character {id: $c}) "
                         "RETURN b.name", {"p": pid, "c": cid}) if cid and cid != pid else None
        if not row or not str(row[0] or "").strip():
            return None, "you cannot put that name to anyone"
        name = str(row[0]).replace(",", "").strip()
        return {"engraving": f"the name {name}", "engraved_kind": "name",
                "engraved_cid": cid}, None
    return None, "that engraving is not understood"


def build_jewellery(conn, pid, spec, bcaps, mcaps):
    """-> (inst, None) or (None, reason). The lord's choices (the piece, the metal, an optional
    stone and an optional engraving), validated against the catalogue, his faith, the sumptuary
    law (`bcaps`) and the jeweller's trade (`mcaps`). Nothing is rolled: a jewel is exactly what
    was ordered."""
    gid = str(spec.get("g") or "")
    if not _is_jewel(gid) or gid not in jewel_kinds(_lord_faith(conn, pid)):
        return None, "nobody here makes that"
    g = OC.CATALOGUE[gid]
    metal = spec.get("fabric") or min(g["fabrics"], key=OV._mat_tier)
    if metal not in g["fabrics"]:
        return None, "that metal does not suit the piece"
    inst = {"g": gid, "slot": g["slot"], "fabric": metal, "pattern": "plain"}
    stone = spec.get("trim")
    if stone:
        if stone not in g["trims"]:
            return None, "that stone does not suit the piece"
        inst["trim"] = stone
    params, why = _engraving_params(conn, pid, spec.get("engraving"))
    if params is None:
        return None, why
    if params:
        inst["params"] = params
    tiers = OV.instance_tiers(inst)
    for axis, word in _JEWEL_WORDS:
        if tiers[axis] > int(mcaps[axis]):
            return None, _reason(word, "maker")
    for axis, word in _JEWEL_WORDS:
        if tiers[axis] > int(bcaps[axis]):
            return None, _reason(word, "law")
    return inst, None


# ---------------------------------------------------------------------------
# The orders (EventNodes)
# ---------------------------------------------------------------------------

def _load(det):
    try:
        d = json.loads(det) if det else {}
    except Exception:
        d = {}
    return d if isinstance(d, dict) else {}


def _orders(conn, pid, structure_id=None, states=("ordered", "ready")):
    out = []
    for (eid, state, target, det, absm) in _rows(
            conn, "MATCH (e:EventNode) WHERE e.type = 'commission' AND e.subject_id = $p "
                  "RETURN e.id, e.state, e.target_id, e.detail, e.abs_minute ORDER BY e.id",
            {"p": pid}):
        d = _load(det)
        if structure_id is not None and d.get("shop_sid") != structure_id:
            continue
        if states is not None and state not in states:
            continue
        out.append({"id": eid, "state": state, "target": target or "", "det": d})
    out.sort(key=lambda o: (int(o["det"].get("due_day") or 0), o["id"]))
    return out


def _set(conn, order_id, state=None, det=None, target=None):
    if det is not None:
        conn.execute("MATCH (e:EventNode {id: $i}) SET e.detail = $d",
                     {"i": order_id, "d": json.dumps(det)})
    if state is not None:
        conn.execute("MATCH (e:EventNode {id: $i}) SET e.state = $s", {"i": order_id, "s": state})
    if target is not None:
        conn.execute("MATCH (e:EventNode {id: $i}) SET e.target_id = $t", {"i": order_id, "t": target})


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not bool(row[0])


def _on_station_complete(conn, job, worker, now_min, events_out=None):
    comm_id = str((job.get("meta") or {}).get("comm_id") or "")
    if not comm_id:
        return
    row = _one(conn, "MATCH (e:EventNode {id: $i}) WHERE e.type = 'commission' "
                     "RETURN e.state, e.target_id", {"i": comm_id})
    if not row or row[0] != "ordered":
        return
    new_target = worker["cid"] if (worker and worker.get("cid") and (not row[1] or not _alive(conn, row[1]))) else None
    _set(conn, comm_id, state="ready", target=new_target)


station_jobs.register_hook("commission", on_complete=_on_station_complete)
station_jobs.COMMISSION_SHOP_ROLES.setdefault("Stables", ("stablemaster", "ostler", "groom", "farrier"))
station_jobs.COMMISSION_SHOP_ROLES.setdefault("Stablemaster", ("stablemaster", "ostler", "groom", "farrier"))


def _prune_shop_jobs(conn, structure_id):
    open_ids = {r[0] for r in _rows(
        conn, "MATCH (e:EventNode) WHERE e.type = 'commission' AND e.room_id = $s "
              "AND e.state = 'ordered' RETURN e.id", {"s": structure_id})}
    station_jobs.prune_station(
        conn, structure_id,
        lambda j: str((j.get("meta") or {}).get("comm_id") or "") in open_ids)


def _enqueue_job(conn, structure_id, subcat, pid, order_id, det, now_min, work_min):
    station_jobs.enqueue(
        conn, structure_id, "commission", owner_cid=pid, work_min=work_min, now_min=now_min,
        meta={"comm_id": order_id, "shop_id": structure_id,
              "shop_kind": "Stablemaster" if subcat in HORSE_SHOPS else subcat,
              "deposit": int(det.get("paid") or 0), "kind": det.get("kind") or "garment",
              "phrase": det.get("phrase") or "", "due_day": int(det.get("due_day") or 0),
              "due_min": int(det.get("due_min") or 0)})


def settle(conn, ctxt, pid, by=None, order_id=None, now_min=None):
    """Bring this lord's open orders at this shop up to date via `station_jobs.tick_station`:
    work advances only while a living free artisan works at the shop; when none exists the order
    stalls (or lapses on a servant errand `by` when the maker is dead) instead of finishing on
    `due_day`. Idempotent."""
    sid = ctxt["structure_id"]
    now = int(now_min) if now_min is not None else _now_min(conn)
    day = (now // 1440) if now_min is not None else int(ctxt["day_ord"])
    tick_now = now if now > 0 else (day * 1440 + 600)
    _prune_shop_jobs(conn, sid)
    st_view = station_jobs.tick_station(conn, sid, tick_now)
    jobs_by_comm = {str((it.get("meta") or {}).get("comm_id") or ""): it for it in (st_view.get("items") or ())}
    workers = st_view.get("workers") or []
    lines = []
    for o in _orders(conn, pid, sid):
        if by is not None and order_id is not None and o["id"] != order_id:
            continue
        d = o["det"]
        job = jobs_by_comm.get(o["id"])
        if o["state"] == "ordered":
            if job is None:
                ready = _key_copy_ready(conn, d, tick_now) if d.get("kind") == KEY_COPY else (day >= int(d.get("due_day") or 0))
                if ready:
                    _set(conn, o["id"], state="ready")
                    o["state"] = "ready"
        if o["target"] and not _alive(conn, o["target"]):
            master = ctxt.get("master")
            repl = (master["cid"] if (master and master.get("cid") and master["cid"] != o["target"])
                    else (workers[0]["cid"] if workers else None))
            if repl:
                _set(conn, o["id"], target=repl)
                o["target"] = repl
            elif by is not None and o["state"] != "ready":
                paid = int(d.get("paid") or 0)
                till = int(ctxt["shop"].get("till", 0))
                back = max(0, min(paid, till))
                if back:
                    ctxt["shop"]["till"] = till - back
                    ctxt["blob"]["shop"] = ctxt["shop"]
                    te._save_blob(conn, sid, ctxt["blob"])
                    coin.transfer(conn, None, ("char", by), back, "commission deposit returned")
                d["refund"] = back
                d["lost"] = paid - back
                d["lapsed_day"] = day
                station_jobs.cancel_job(conn, sid, comm_id=o["id"])
                _set(conn, o["id"], state="lapsed", det=d)
                continue
    for o in _orders(conn, pid, sid, states=("lapsed",)):
        if by is not None and order_id is not None and o["id"] != order_id:
            continue
        d = o["det"]
        if d.get("cancelled"):
            continue
        if day - int(d.get("lapsed_day") or day) <= LAPSE_SHOWN_DAYS:
            back = int(d.get("refund") or 0)
            lost = int(d.get("lost") or 0)
            line = (f"The maker of your {d.get('phrase', 'order')} is dead and the house has no master "
                    f"to finish it: {fm.fmt_lsd(back)} of your deposit was returned")
            line += f", {fm.fmt_lsd(lost)} was lost with the till." if lost else "."
            lines.append(line)
    return lines


def orders_view(conn, pid, ctxt):
    """This lord's open orders at this shop, soonest first: [{id, phrase, due_day, due_date, ready,
    owed, price, paid, days_left, stalled, stall_reason, done_min, work_min, deposit}]."""
    sid = ctxt["structure_id"]
    day = int(ctxt["day_ord"])
    now = _now_min(conn)
    tick_now = now if now > 0 else (day * 1440 + 600)
    _prune_shop_jobs(conn, sid)
    st_view = station_jobs.tick_station(conn, sid, tick_now)
    jobs_by_comm = {str((it.get("meta") or {}).get("comm_id") or ""): it for it in (st_view.get("items") or ())}
    out = []
    for o in _orders(conn, pid, sid):
        d = o["det"]
        due = int(d.get("due_day") or 0)
        price, paid = int(d.get("price") or 0), int(d.get("paid") or 0)
        inst = d.get("inst") if isinstance(d.get("inst"), dict) else None
        short = ""
        if inst:
            try:
                short = OV.garment_phrase(inst, detail=False,
                                          trim=inst.get("slot") in OC.ACCESSORY_SLOTS, neck=False)
            except Exception:
                short = ""
        elif d.get("kind") == "book":
            binfo = BOOK_KINDS.get(str(d.get("book_key") or "")) or {}
            short = binfo.get("noun") or ""
        elif d.get("kind") == "horse":
            hinfo = stables.BREEDS.get(str(d.get("horse_breed") or "")) or {}
            short = hinfo.get("label") or ""
        job = jobs_by_comm.get(o["id"])
        is_kc = d.get("kind") == KEY_COPY
        def_wmin = 60 if is_kc else max(10, max(1, due - int(d.get("ordered_day") or day)) * station_jobs.COMMISSION_WORK_DAY_MIN)
        work_min = int(job["work_min"]) if job else def_wmin
        done_min = int(job["done_min"]) if job else (work_min if o["state"] == "ready" else 0)
        is_stalled = bool(o["state"] == "ordered" and job is not None and (job.get("state") == "stalled" or st_view.get("stalled")))
        stall_reason = (str(st_view.get("stall_reason") or "no_worker") if is_stalled else "")
        is_ready = False if (is_stalled or job is not None) else (o["state"] == "ready" or (_key_copy_ready(conn, d, tick_now) if is_kc else day >= due))
        row = {"id": o["id"], "phrase": d.get("phrase") or "", "short": short or d.get("phrase") or "",
               "due_day": due,
               "due_date": datetime.date.fromordinal(max(1, due)).isoformat(),
               "ready": is_ready,
               "owed": price - paid, "owed_s": fm.fmt_lsd(price - paid),
               "price": price, "paid": paid, "deposit": paid, "days_left": max(0, due - day),
               "state": o["state"], "stalled": is_stalled, "stall_reason": stall_reason,
               "done_min": done_min, "work_min": work_min}
        if d.get("kind") == "book":
            row["kind"] = "book"
        elif d.get("kind") == "horse":
            row["kind"] = "horse"
            row["breed"] = str(d.get("horse_breed") or "")
        if is_kc:
            row.update(kind=KEY_COPY, days_left=0, minutes_left=max(0, int(d.get("due_min") or 0) - tick_now))
        out.append(row)
    return out


def cancel_stalled(conn, comm_id, customer_cid, now_min=None):
    """Cancel a stalled commission and reclaim its deposit from the shop till (coin conserved)."""
    row = _one(conn, "MATCH (e:EventNode {id: $i}) WHERE e.type = 'commission' "
                     "RETURN e.state, e.subject_id, e.room_id, e.detail", {"i": str(comm_id or "")})
    if not row or row[1] != customer_cid:
        return {"ok": False, "reason": "you have no such order"}
    state, _subj, room_id, raw_det = row
    if state == "collected":
        return {"ok": False, "reason": "that order has already been collected"}
    if state in ("lapsed", "cancelled"):
        return {"ok": False, "reason": "that order has already been cancelled"}
    if state == "ready":
        return {"ok": False, "reason": "that order is already finished and ready to collect"}
    det = _load(raw_det)
    sid = str(det.get("shop_sid") or room_id or "")
    now = int(now_min) if now_min is not None else _now_min(conn)
    st_view = station_jobs.tick_station(conn, sid, now)
    cur = _one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.state", {"i": str(comm_id)})
    if cur and cur[0] == "ready":
        return {"ok": False, "reason": "that order is already finished and ready to collect"}
    _, _job = station_jobs.find_job(conn, comm_id=str(comm_id))
    has_workers = bool(st_view.get("workers")) if _job is not None else bool(
        station_jobs.eligible_workers(conn, sid, "commission", now))
    if (not st_view.get("stalled") or _job is None) and has_workers:
        return {"ok": False, "reason": "a craftsman is still working on this order"}
    paid = int(det.get("paid") or 0)
    back = coin.transfer(conn, (coin.TILL, sid), (coin.CHAR, customer_cid),
                         paid, "stalled commission deposit returned", partial=True) if paid > 0 else 0
    lost = max(0, paid - back)
    det.update(refund=back, lost=lost, cancelled=True,
               lapsed_day=(now // 1440) if now > 0 else int(det.get("ordered_day") or 0))
    station_jobs.cancel_job(conn, sid, comm_id=str(comm_id))
    _set(conn, str(comm_id), state="lapsed", det=det)
    phrase = det.get("phrase") or "your order"
    line = f"You cancel the stalled order for {phrase}; {fm.fmt_lsd(back)} of your deposit is returned"
    line += f", {fm.fmt_lsd(lost)} could not be recovered from the till." if lost else "."
    return {"ok": True, "order_id": str(comm_id), "refunded": back,
            "refunded_s": fm.fmt_lsd(back), "lost": lost, "narration": line}


def _keeper_name(conn, pid, master):
    """The maker's name as the lord may say it: his NAME only once he knows it (name_knowledge,
    Q6), before that his trade ("the tailor")."""
    try:
        from db import name_knowledge as _nk
        if _nk.knows_name(conn, pid, master["cid"]):
            return master["name"]
    except Exception:
        pass
    return "the " + str(master.get("title") or "master").lower()


def menu(conn, pid, ctxt):
    """What the order picker needs at this counter, or None where nothing is made to measure.
    {maker, mult, deposit, orders_open, orders_max, forbidden: {axis: {key: reason}},
     kinds: [{g, noun, slot, sex, days, fabrics, patterns, trims, dyeable, dyes: {fabric: [...]},
     params: {name: [...]}, price?}]}. `forbidden` lists every rung of cloth, dye, trim or weave
    this buyer may not wear or this maker does not work (so the picker can grey it); each kind
    lists only what it offers, minus those."""
    sub = ctxt.get("subcat")
    if sub not in COMMISSION_SHOPS:
        return None
    master = ctxt.get("master")
    if sub in ARMS_SHOPS:
        kinds = []
        for gid in ARMS_KINDS:
            g = OC.CATALOGUE[gid]
            price = quote_arms(ctxt, gid)
            kinds.append({"g": gid, "noun": g["noun"], "slot": g["slot"], "sex": g["sex"],
                          "days": days_for(gid), "price": price, "price_s": fm.fmt_lsd(price),
                          "deposit": price // 2, "fabrics": [], "patterns": [], "trims": [],
                          "dyeable": False, "dyes": {}, "params": {}})
        forbidden = {}
    elif sub in BOOK_SHOPS:
        kinds = []
        for gid, b in BOOK_KINDS.items():
            price = quote_book(ctxt, gid)
            kinds.append({"g": gid, "noun": b["noun"], "gloss": b["gloss"], "slot": "", "sex": "u",
                          "days": days_for(gid), "price": price, "price_s": fm.fmt_lsd(price),
                          "deposit": price // 2, "book": True, "fabrics": [], "patterns": [],
                          "trims": [], "dyeable": False, "dyes": {}, "params": {}})
        forbidden = {}
    elif sub in HORSE_SHOPS:
        kinds = []
        for breed in HORSE_KINDS:
            b = stables.BREEDS[breed]
            price = quote_horse(ctxt, breed)
            kinds.append({"g": breed, "noun": b["label"], "gloss": b["gloss"], "slot": "", "sex": "u",
                          "days": days_for(breed), "price": price, "price_s": fm.fmt_lsd(price),
                          "deposit": price // 2, "horse": True, "breed": breed,
                          "speed_mult": float(b["speed_mult"]), "fabrics": [], "patterns": [],
                          "trims": [], "dyeable": False, "dyes": {}, "params": {}})
        forbidden = {}
    elif sub in JEWEL_SHOPS:
        bcaps = cs.buyer_caps(conn, pid)
        mcaps = maker_caps(ctxt)
        forbidden = {"fabric": {}, "dye": {}, "trim": {}, "pattern": {}}
        for axis, table in (("fabric", OC.METALS), ("trim", OC.STONES)):
            for key in table:
                why = _verdict(axis, key, bcaps, mcaps)
                if why:
                    forbidden[axis][key] = why.replace(" cloth ", " metal ") if axis == "fabric" \
                        else why.replace(" trim ", " stones ")
        kinds = []
        for gid in jewel_kinds(_lord_faith(conn, pid)):
            g = OC.CATALOGUE[gid]
            metals = [m for m in g["fabrics"] if m not in forbidden["fabric"]]
            if not metals:
                continue                  # no metal of it this buyer may wear here
            kinds.append({
                "g": gid, "noun": g["noun"], "slot": g["slot"], "sex": g["sex"], "gloss": g["gloss"],
                "days": days_for(gid), "jewel": True, "fabrics": metals,
                "patterns": [], "dyeable": False, "dyes": {}, "params": {},
                "trims": [t for t in g["trims"] if t not in forbidden["trim"]],
                # the pence each rung adds, so the picker can show the cost of every step
                "metal_price": {m: int(OC.PRICE["slot_base"].get(g["slot"], 8))
                                * int(OC.METALS[m]["mult"]) for m in metals},
                "stone_price": {t: int(OC.STONES[t]["price"]) for t in g["trims"]},
            })
    else:
        bcaps = cs.buyer_caps(conn, pid)
        mcaps = maker_caps(ctxt)
        forbidden = {"fabric": {}, "dye": {}, "trim": {}, "pattern": {}}
        for axis, table in (("fabric", OC.FABRICS), ("dye", OC.DYES), ("trim", OC.TRIMS),
                            ("pattern", OC.PATTERNS)):
            for key in table:
                why = _verdict(axis, key, bcaps, mcaps)
                if why:
                    forbidden[axis][key] = why
        kinds = []
        for gid in cloth_kinds():
            g = OC.CATALOGUE[gid]
            fabs = [f for f in g["fabrics"] if f in OC.FABRICS and f not in forbidden["fabric"]]
            if not fabs:
                continue                  # nothing of it this buyer may wear here
            kinds.append({
                "g": gid, "noun": g["noun"], "slot": g["slot"], "sex": g["sex"],
                "days": days_for(gid), "fabrics": fabs,
                "patterns": [p for p in g["patterns"] if p not in forbidden["pattern"]],
                "trims": [t for t in g["trims"] if t not in forbidden["trim"]],
                "dyeable": bool(g["dyeable"]),
                "dyes": {f: [d for d in _dye_names(gid, f) if d not in forbidden["dye"]] for f in fabs},
                "params": {k: list(v) for k, v in g["params"].items()},
            })
    n_open = len(_orders(conn, pid, ctxt["structure_id"]))
    out = {"maker": ({"id": master["cid"], "name": _keeper_name(conn, pid, master)} if master else None),
           "mult": 1.0 if sub in (BOOK_SHOPS + HORSE_SHOPS) else COMMISSION_MULT,
           "deposit": "half now, half on collection",
           "arms": sub in ARMS_SHOPS, "book": sub in BOOK_SHOPS, "horse": sub in HORSE_SHOPS,
           "orders_open": n_open, "orders_max": MAX_OPEN_PER_SHOP,
           "forbidden": forbidden, "kinds": kinds}
    if sub in ARMS_SHOPS:
        # A KEY CUT FROM ANOTHER (W2c): the keys he carries, the fee and the hour it takes. Order it
        # with spec {kind: "key_copy", key_id}.
        from db import key_deeds
        fee = quote_key_copy(ctxt)
        out["key_copy"] = {"fee": fee, "fee_s": fm.fmt_lsd(fee), "deposit": fee // 2,
                           "minutes": key_deeds.COPY_MIN,
                           "keys": [{"key_id": k["key_id"], "label": k["label"], "live": k["live"]}
                                    for k in key_deeds.ring_view(conn, pid)]}
    if sub in JEWEL_SHOPS:
        # the jeweller's picker: the piece, the metal, the stone, then the ENGRAVING chips
        out["jewel"] = True
        out["engraving_fee"] = int(OC.ENGRAVING_FEE)
        out["engravings"] = engraving_options(conn, pid)
    return out


# ---------------------------------------------------------------------------
# Ordering and collecting
# ---------------------------------------------------------------------------

def _gate(conn, structure_id, pid=None):
    """-> (ctxt, None) or (None, refusal) - the same three gates buy and sell keep."""
    ctxt = te.shop_of(conn, structure_id, lord_cid=pid)
    if not ctxt:
        return None, {"ok": False, "reason": "no counter here"}
    if ctxt["frozen"]:
        return None, {"ok": False, "reason": ctxt["frozen"]}
    shut = te._holy_shut(conn, ctxt)
    if shut:
        return None, {"ok": False, "reason": shut}
    return ctxt, None


def _purse(conn, pid):
    row = _one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.gold, 0)", {"p": pid})
    return int(row[0]) if row else 0


def _shop_title(conn, structure_id, fallback):
    row = _one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.title, n.name", {"i": structure_id})
    title = str((row or ["", ""])[0] or "").strip()
    return title or str((row or ["", fallback])[1] or fallback)


def commission(conn, pid, structure_id, spec, quote=False):
    """Place an order: -> {ok, order_id, price, paid, due_day, ...} | {ok: False, reason}.
    With `quote` true nothing moves and the answer is the same shape without an order id."""
    ctxt, bad = _gate(conn, structure_id, pid)
    if bad:
        return bad
    if ctxt["subcat"] not in COMMISSION_SHOPS:
        return {"ok": False, "reason": "nobody here makes to measure"}
    maker = ctxt.get("master")
    if not maker or not maker.get("cid"):
        return {"ok": False, "reason": "there is no master at the counter to take your order"}
    settle(conn, ctxt, pid)
    if len(_orders(conn, pid, structure_id)) >= MAX_OPEN_PER_SHOP:
        return {"ok": False, "reason": "the bench is full of your work; collect something first"}
    spec = spec if isinstance(spec, dict) else {}
    day = int(ctxt["day_ord"])
    if spec.get("kind") == KEY_COPY:
        return _commission_key_copy(conn, pid, structure_id, ctxt, maker, spec, quote)
    seed = f"commission|{pid}|{structure_id}|{day}|{spec.get('g')}"
    if ctxt["subcat"] in ARMS_SHOPS:
        gid = str(spec.get("g") or "")
        if gid not in ARMS_KINDS:
            return {"ok": False, "reason": "the smith does not make that to measure"}
        inst = _inst_for_arms(gid, seed)
        total = quote_arms(ctxt, gid)
        kind = "arms"
    elif ctxt["subcat"] in BOOK_SHOPS:
        gid = str(spec.get("g") or "")
        if gid not in BOOK_KINDS:
            return {"ok": False, "reason": "the scribe does not copy that"}
        inst = None
        total = quote_book(ctxt, gid)
        kind = "book"
    elif ctxt["subcat"] in HORSE_SHOPS:
        gid = str(spec.get("g") or spec.get("breed") or "").strip().lower()
        if gid not in HORSE_KINDS:
            return {"ok": False, "reason": "the stablemaster does not seek that breed"}
        inst = None
        total = quote_horse(ctxt, gid)
        kind = "horse"
    elif ctxt["subcat"] in JEWEL_SHOPS:
        inst, why = build_jewellery(conn, pid, spec, cs.buyer_caps(conn, pid), maker_caps(ctxt))
        if inst is None:
            return {"ok": False, "reason": why}
        total = quote_cloth(ctxt, inst)
        kind = "jewel"
    else:
        inst, why = build_cloth(spec, cs.buyer_caps(conn, pid), maker_caps(ctxt), seed)
        if inst is None:
            return {"ok": False, "reason": why}
        total = quote_cloth(ctxt, inst)
        kind = "garment"
    deposit = total // 2
    due = day + days_for(gid if kind in ("book", "horse") else inst["g"])
    if kind == "jewel" and (inst.get("params") or {}).get("engraving"):
        due += INSCRIBE_DAYS
    phrase = (BOOK_KINDS[gid]["noun"] if kind == "book"
              else f"a {stables.BREEDS[gid]['label'].lower()}" if kind == "horse"
              else OV.garment_phrase(inst, detail=True))
    answer = {"ok": True, "price": total, "price_s": fm.fmt_lsd(total), "paid": deposit,
              "paid_s": fm.fmt_lsd(deposit), "balance": total - deposit, "due_day": due,
              "due_date": datetime.date.fromordinal(due).isoformat(), "phrase": phrase}
    if quote:
        answer["quote"] = True
        return answer
    if _purse(conn, pid) < deposit:
        return {"ok": False, "reason": "your purse cannot meet the deposit"}
    order_id = f"comm_{uuid.uuid4().hex[:12]}"
    title = _shop_title(conn, structure_id, ctxt.get("name") or "the shop")
    det = {"kind": kind, "phrase": phrase,
           "shop_sid": structure_id, "shop_title": title, "settlement": ctxt.get("settlement"),
           "price": total, "paid": deposit, "due_day": due, "ordered_day": day,
           "maker": maker["cid"], "maker_name": maker["name"]}
    if kind == "book":
        det["book_key"] = gid
    elif kind == "horse":
        det["horse_breed"] = gid
    else:
        det["inst"] = {k: v for k, v in inst.items() if k != "item_id"}
    # the deposit: into the till exactly as buy() moves a price
    ctxt["shop"]["till"] = int(ctxt["shop"].get("till", 0)) + deposit
    ctxt["blob"]["shop"] = ctxt["shop"]
    te._save_blob(conn, structure_id, ctxt["blob"])
    coin.transfer(conn, ("char", pid), None, deposit, "commission deposit")
    from db import drama_engine as de
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $descr, type: 'commission', fort_id: '', "
        "room_id: $room, room_name: $rn, subject_id: $pid, target_id: $maker, thread_id: '', "
        "template_key: 'commission', state: 'ordered', juiciness: 0, is_public: false, "
        "abs_minute: $at, duration_min: 0, created_date: $today, rumor_t0: -1, detail: $detail})",
        {"id": order_id, "descr": f"An order of {phrase} at {title}.", "room": structure_id,
         "rn": title, "pid": pid, "maker": maker["cid"], "at": due * 1440 + 540,
         "today": de.date_of_abs(day * 1440), "detail": json.dumps(det)})
    now = _now_min(conn)
    _enqueue_job(conn, structure_id, ctxt["subcat"], pid, order_id, det,
                 now if now > 0 else (day * 1440 + 600),
                 max(10, max(1, due - day) * station_jobs.COMMISSION_WORK_DAY_MIN))
    answer["order_id"] = order_id
    return answer


def quote_key_copy(ctxt):
    from db import key_deeds
    return max(2, int(round(key_deeds.COPY_FEE * float(ctxt.get("haggle_buy", 1.0))
                            * float(ctxt.get("gentry_mult", 1.0)))))


def _now_min(conn):
    from db import drama_engine as de
    return int(de.now_abs(conn))


def _key_copy_ready(conn, det, now=None):
    return (now if now is not None else _now_min(conn)) >= int(det.get("due_min") or 0)


def _commission_key_copy(conn, pid, structure_id, ctxt, maker, spec, quote):
    """A KEY CUT FROM ANOTHER (inn-arrival W2c): at the smith's, a copy of a key the lord CARRIES,
    ready in an hour (key_deeds.COPY_MIN), the common fee key_deeds.COPY_FEE (the day's haggle and
    the gentry price on it, as every quote). The smith takes the impression now: the order holds the
    door and the lock it was cut for, so a lock changed before he collects makes the copy dead.
    Half now, half on collection, through the till like every order."""
    from db import key_deeds
    if ctxt["subcat"] not in ARMS_SHOPS:
        return {"ok": False, "reason": "only a smith cuts keys"}
    kspec, why = key_deeds.copy_spec(conn, pid, str(spec.get("key_id") or ""))
    if kspec is None:
        return {"ok": False, "reason": why}
    total = quote_key_copy(ctxt)
    deposit = total // 2
    now = _now_min(conn)
    due_min = now + key_deeds.COPY_MIN
    due_day = due_min // 1440
    lab = kspec["label"]
    phrase = "a copy of the " + (lab[0].lower() + lab[1:] if lab.startswith("Key ") else "key")
    answer = {"ok": True, "price": total, "price_s": fm.fmt_lsd(total), "paid": deposit,
              "paid_s": fm.fmt_lsd(deposit), "balance": total - deposit, "due_day": due_day,
              "due_date": datetime.date.fromordinal(max(1, due_day)).isoformat(),
              "due_min": due_min, "minutes": key_deeds.COPY_MIN, "phrase": phrase}
    if quote:
        answer["quote"] = True
        return answer
    if _purse(conn, pid) < deposit:
        return {"ok": False, "reason": "your purse cannot meet the deposit"}
    order_id = f"comm_{uuid.uuid4().hex[:12]}"
    title = _shop_title(conn, structure_id, ctxt.get("name") or "the shop")
    det = {"kind": KEY_COPY, "key": kspec, "phrase": phrase, "shop_sid": structure_id,
           "shop_title": title, "settlement": ctxt.get("settlement"), "price": total,
           "paid": deposit, "due_day": due_day, "due_min": due_min,
           "ordered_day": int(ctxt["day_ord"]), "maker": maker["cid"], "maker_name": maker["name"]}
    ctxt["shop"]["till"] = int(ctxt["shop"].get("till", 0)) + deposit
    ctxt["blob"]["shop"] = ctxt["shop"]
    te._save_blob(conn, structure_id, ctxt["blob"])
    coin.transfer(conn, ("char", pid), None, deposit, "commission deposit")
    from db import drama_engine as de
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $descr, type: 'commission', fort_id: '', "
        "room_id: $room, room_name: $rn, subject_id: $pid, target_id: $maker, thread_id: '', "
        "template_key: 'commission', state: 'ordered', juiciness: 0, is_public: false, "
        "abs_minute: $at, duration_min: 0, created_date: $today, rumor_t0: -1, detail: $detail})",
        {"id": order_id, "descr": f"An order of {phrase} at {title}.", "room": structure_id,
         "rn": title, "pid": pid, "maker": maker["cid"], "at": due_min,
         "today": de.date_of_abs(int(ctxt["day_ord"]) * 1440), "detail": json.dumps(det)})
    _enqueue_job(conn, structure_id, ctxt["subcat"], pid, order_id, det,
                 now, max(10, int(key_deeds.COPY_MIN)))
    answer["order_id"] = order_id
    return answer


def _hand_to(conn, item_id, cid):
    """Move an item into `cid`'s keeping (the one OWNS_ITEM edge)."""
    conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": item_id})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"c": cid, "i": item_id})


def collect(conn, pid, structure_id, order_id, by=None, now_min=None):
    """Collect a ready order at its counter: pay the rest, take the garment. -> {ok, item_id, paid,
    name} | {ok: False, reason}. An order the lord does not hold, another shop's, one already
    collected, or one not yet ready is refused; coin short leaves it waiting.
    `by` (None: the lord himself at the counter, exactly as before): a servant sent with the lord's
    coin (db/errand_journey). The ORDER stays the lord's `pid` (his rate, his gentry price) but the
    PAYER of the balance and the keeper of the item is the hand at the counter, `by`."""
    payer = by or pid
    ctxt, bad = _gate(conn, structure_id, pid)
    if bad:
        return bad
    if now_min is not None:
        ctxt["day_ord"] = int(now_min) // 1440
    settle(conn, ctxt, pid, by=by, order_id=str(order_id) if by else None, now_min=now_min)
    row = _one(conn, "MATCH (e:EventNode {id: $i}) WHERE e.type = 'commission' "
                     "RETURN e.state, e.subject_id, e.detail", {"i": str(order_id or "")})
    if not row or row[1] != pid:
        return {"ok": False, "reason": "you have no such order"}
    state, det = row[0], _load(row[2])
    if det.get("shop_sid") != structure_id:
        return {"ok": False, "reason": "that order was placed at another counter"}
    if state == "collected":
        return {"ok": False, "reason": "that order has already been collected"}
    if state == "lapsed":
        return {"ok": False, "reason": "that order lapsed with its maker; your deposit was returned"}
    due = int(det.get("due_day") or 0)
    _, _job = station_jobs.find_job(conn, comm_id=str(order_id))
    if state == "ordered" and _job is not None:
        if _job.get("state") == "stalled":
            return {"ok": False, "reason": "this order is stalled with no craftsman at the bench",
                    "stalled": True, "stall_reason": "no_worker"}
        if det.get("kind") == KEY_COPY:
            cur_now = int(now_min) if now_min is not None else _now_min(conn)
            left = max(1, int(det.get("due_min") or 0) - cur_now)
            return {"ok": False, "reason": f"the smith is still at it: {left} minutes more"}
        return {"ok": False, "reason": f"it will not be ready until "
                                       f"{datetime.date.fromordinal(due).isoformat()}"}
    if det.get("kind") == KEY_COPY:
        # A KEY CUT FROM ANOTHER (W2c): ready by the minute; collecting mints the copy.
        cur_now = int(now_min) if now_min is not None else _now_min(conn)
        if state != "ready" and not _key_copy_ready(conn, det, now=cur_now):
            left = max(1, int(det.get("due_min") or 0) - cur_now)
            return {"ok": False, "reason": f"the smith is still at it: {left} minutes more"}
        owed = int(det.get("price") or 0) - int(det.get("paid") or 0)
        if _purse(conn, payer) < owed:
            return {"ok": False, "reason": "your purse cannot meet it"}
        from db import key_deeds
        item_id = key_deeds.cut_copy(conn, pid, det.get("key") or {})
        if not item_id:
            return {"ok": False, "reason": "the order is spoiled"}
        if by:
            _hand_to(conn, item_id, by)
            try:
                from db import keys as _K
                _K.forget_memos()
            except Exception:
                pass
        ctxt["shop"]["till"] = int(ctxt["shop"].get("till", 0)) + owed
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, structure_id, ctxt["blob"])
        coin.transfer(conn, ("char", payer), None, owed, "commission balance")
        det["collected_day"] = int(ctxt["day_ord"])
        det["item_id"] = item_id
        _set(conn, order_id, state="collected", det=det)
        return {"ok": True, "item_id": item_id, "paid": owed, "paid_s": fm.fmt_lsd(owed),
                "name": det.get("phrase") or "a key", "kind": KEY_COPY}
    if state != "ready" and int(ctxt["day_ord"]) < due:
        return {"ok": False, "reason": f"it will not be ready until "
                                       f"{datetime.date.fromordinal(due).isoformat()}"}
    owed = int(det.get("price") or 0) - int(det.get("paid") or 0)
    if _purse(conn, payer) < owed:
        return {"ok": False, "reason": "your purse cannot meet it"}
    if det.get("kind") == "book":
        gid = str(det.get("book_key") or "")
        if gid not in BOOK_KINDS:
            return {"ok": False, "reason": "the order is spoiled"}
        item_name = BOOK_KINDS[gid]["noun"]
        item_id = f"item_{uuid.uuid4().hex[:12]}"
        blob = {"kind": "book", "book_key": gid,
                "prov": {"commissioned": structure_id, "day": int(ctxt["day_ord"])}}
        ctxt["shop"]["till"] = int(ctxt["shop"].get("till", 0)) + owed
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, structure_id, ctxt["blob"])
        coin.transfer(conn, ("char", payer), None, owed, "commission balance")
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                     {"id": item_id, "n": item_name, "v": book_price(gid), "b": json.dumps(blob)})
        conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) "
                     "CREATE (c)-[:OWNS_ITEM]->(i)",
                     {"p": payer, "i": item_id})
        det["collected_day"] = int(ctxt["day_ord"])
        det["item_id"] = item_id
        _set(conn, order_id, state="collected", det=det)
        return {"ok": True, "item_id": item_id, "paid": owed, "paid_s": fm.fmt_lsd(owed),
                "name": item_name, "kind": "book"}
    if det.get("kind") == "horse":
        breed = str(det.get("horse_breed") or "").strip().lower()
        if breed not in HORSE_KINDS:
            return {"ok": False, "reason": "the order is spoiled"}
        item_id = f"item_{uuid.uuid4().hex[:12]}"
        has_pri = any(h.get("primary") for h in (stables.horses_of(conn, payer)
                                                 + stables.livery_of(conn, payer)))
        blob = stables.stamp_horse_blob(
            {"good_key": "riding_horse",
             "prov": {"commissioned": structure_id, "day": int(ctxt["day_ord"])}},
            item_id, breed=breed, primary=not has_pri,
        )
        item_name = f"A {blob['horse']['coat']} {stables.BREEDS[breed]['label'].lower()}"
        ctxt["shop"]["till"] = int(ctxt["shop"].get("till", 0)) + owed
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, structure_id, ctxt["blob"])
        coin.transfer(conn, ("char", payer), None, owed, "commission balance")
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                     {"id": item_id, "n": item_name, "v": horse_price(breed), "b": json.dumps(blob)})
        conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) "
                     "CREATE (c)-[:OWNS_ITEM]->(i)", {"p": payer, "i": item_id})
        det["collected_day"] = int(ctxt["day_ord"])
        det["item_id"] = item_id
        _set(conn, order_id, state="collected", det=det)
        return {"ok": True, "item_id": item_id, "paid": owed, "paid_s": fm.fmt_lsd(owed),
                "name": item_name, "kind": "horse",
                "horse": stables.horse_meta(blob, item_id, name=item_name, today_ord=int(ctxt["day_ord"]))}
    inst = det.get("inst") or {}
    if inst.get("g") not in OC.CATALOGUE:
        return {"ok": False, "reason": "the order is spoiled"}
    ctxt["shop"]["till"] = int(ctxt["shop"].get("till", 0)) + owed
    ctxt["blob"]["shop"] = ctxt["shop"]
    te._save_blob(conn, structure_id, ctxt["blob"])
    coin.transfer(conn, ("char", payer), None, owed, "commission balance")
    det["collected_day"] = int(ctxt["day_ord"])
    # A commissioned piece of arms is worth its arms price on the ItemNode (the cloth formula
    # gave a 270d longsword 32d, less than the 120d sword off the peg; review B6).
    # (a servant's hand: minted for the lord, whose wardrobe exists and whose id the garment's blob
    # carries, then put into the servant's keeping - cs.mint_for on the servant would ensure a whole
    # wardrobe for him)
    item_id = cs.mint_for(conn, pid, inst,
                          value=arms_price(inst["g"]) if inst.get("g") in ARMS_KINDS else None)
    if by:
        _hand_to(conn, item_id, by)
    det["item_id"] = item_id
    _set(conn, order_id, state="collected", det=det)
    return {"ok": True, "item_id": item_id, "paid": owed, "paid_s": fm.fmt_lsd(owed),
            "name": det.get("phrase") or OV.garment_phrase(inst, detail=True)}


# ---------------------------------------------------------------------------
# The calendar
# ---------------------------------------------------------------------------

def calendar_lines(conn, pid, today_ord):
    """[(ordinal, title)] for the lord's open orders (calendar_view._deadlines): an order shows on its
    due day, and every day after it waits - the calendar has no past, so it shows on today until
    collected. Reads only; the title is a short statement of fact."""
    out = []
    for o in _orders(conn, pid):
        d = o["det"]
        due = int(d.get("due_day") or 0)
        piece = str(d.get("phrase") or "order")
        piece = piece[:1].upper() + piece[1:]
        at = d.get("shop_title") or "the shop"
        _, job = station_jobs.find_job(conn, comm_id=o["id"])
        if job and job.get("state") == "stalled":
            out.append((max(due, int(today_ord)), f"{piece} at {at} (stalled)"))
        elif due >= int(today_ord):
            out.append((due, f"{piece} at {at} ready"))
        else:
            out.append((int(today_ord), f"{piece} waits at {at}"))
    return out
