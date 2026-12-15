"""
clothes_shop.py - buying clothes (Living Towns; the user, 2026-09-28: "buying next epic";
docs/OPEN_ITEMS.md "Buying clothes").

The ready-made half. The clothiers (Weaver, Tanner, Tailor, and the city's Draper and Mercer) keep
a SHELF of concrete garments: every week a handful of instances is rolled from the shop's pool
(trade_catalog.SHOP_GARMENT_SHELVES) by the roller the wardrobe already uses
(outfit_values.roll_instance), seeded by the structure and the week, so a shelf is the same for
anyone who looks and turns over on the week's change. It is stored on the structure blob's
"clothes" key, a SIBLING of blob["shop"] and never inside it (econ_counter_probe pins
blob["shop"] to its four keys).

BUYING goes through the existing counter's rules: the coin leaves the buyer's purse and enters
the shop's till exactly as trade_engine.buy moves it, the garment is minted as a carried
ItemNode by wardrobe._create under a `gar_buy_<hex>` id (never `gar_<cid>_...`:
outfit_store.redress_for_age deletes that prefix when a soul crosses an age band), after
wardrobe.ensure so the dressing menu can see it. A garment bought off the shelf has no
`good_key`, so it is not a ware and a counter will not buy it back (the existing rule).

THE SUMPTUARY LAW is a ceiling on the cloth, never a floor on the station: a garment is refused
when any of its fabric / dye / trim / pattern tiers (outfit_values.instance_tiers) is above what
the buyer's stations may wear (outfit_values.caps_for(outfit_values.stations_of(soul))). A noble
may buy a plain tunic; a lord who is not royal is refused a cloth-of-gold piece on the Mercer's
shelf, and is SHOWN it with the plain reason.

A garment is the buyer's own to carry: he may buy a gown for his wife as easily as a doublet for
himself (the counter does not filter by his sex or age); dressing others is the household's
business, not this module's.
"""
import json
import random
import uuid

from db import finance_model as fm
from db import outfit_catalogue as OC
from db import outfit_store
from db import outfit_values as OV
from db import purse as coin
from db import trade_catalog as tc

SHELF_PREFIX = "sg_"
_AXIS_WORDS = (("fabric", "cloth"), ("dye", "dye"), ("trim", "trim"), ("pattern", "weave"))


# ---------------------------------------------------------------------------
# The sumptuary law, for one buyer
# ---------------------------------------------------------------------------

def buyer_caps(conn, pid):
    """The most fabric / dye / trim / pattern this buyer may wear: the dearest ceiling of every
    station he holds (outfit_values.stations_of), so a noble in orders keeps his noble cloth."""
    soul = outfit_store.soul_of(conn, pid)
    if not soul:
        return OV.caps_for(("commoner",))
    _primary, allowed = OV.stations_of(soul)
    return OV.caps_for(allowed)


def refusal(inst, caps):
    """The plain reason a garment is above this buyer's station, else None."""
    tiers = OV.instance_tiers(inst)
    for axis, word in _AXIS_WORDS:
        if tiers[axis] > int(caps.get(axis, 0)):
            return f"the sumptuary law forbids you {word} of that rank"
    return None


# ---------------------------------------------------------------------------
# The weekly shelf
# ---------------------------------------------------------------------------

def _roll_ctx(gid, stations, seed):
    """The roller's context for a shelf garment: the shop's own law (never the buyer's), the
    garment's own sex (a gown is rolled as a woman's piece), an adult cut."""
    g = OC.CATALOGUE[gid]
    return {
        "cid": seed, "sex": g["sex"] if g["sex"] in ("m", "f") else "m", "band": "adult",
        "stations": set(stations), "primary": stations[0], "faith": None, "roles": [],
        "homeless": False, "dress": None, "traits": [],
        "cut_rng": random.Random(f"cut:{seed}"), "fit_rng": random.Random(f"fit:{seed}"),
    }


def jewel_caps(wealth_mult):
    """The metal / stone tier a jeweller's weekly shelf reaches, by the county's wealth: a poor
    town's holds pewter and bronze, glass and jet; a prosperous one's silver, gilt, amber and
    garnet; only a city's (wealth 2+, the Town/City boundary) gold and the great stones."""
    w = float(wealth_mult or 1.0)
    return 3 if w >= 1.8 else 2 if w >= 1.0 else 1


_METAL_W = {0: 2.0, 1: 4.0, 2: 3.0, 3: 1.0}      # the commoner pieces are the commoner stock
_STONE_W = {1: 4.0, 2: 3.0, 3: 1.0}


def roll_jewel(rng, gid, cap):
    """One piece of jewellery within a tier `cap` (metal and stone alike): the metal weighted
    toward the common ones, a stone on about a third of the pieces that can take one. Only
    the shop's rng is drawn; no soul's stream."""
    g = OC.CATALOGUE[gid]
    metals = [m for m in g["fabrics"] if OC.METALS[m]["tier"] <= cap]
    if not metals:
        return None
    inst = {"g": gid, "slot": g["slot"], "fabric": rng.choices(
        metals, weights=[_METAL_W.get(OC.METALS[m]["tier"], 1.0) for m in metals], k=1)[0],
        "pattern": "plain"}
    stones = [t for t in g["trims"] if OC.STONES[t]["tier"] <= cap]
    if stones and rng.random() < 0.35:
        inst["trim"] = rng.choices(
            stones, weights=[_STONE_W.get(OC.STONES[t]["tier"], 1.0) for t in stones], k=1)[0]
    return inst


def roll_shelf(structure_id, subcat, week, wealth_mult=1.0):
    """The week's garment shelf of one shop: [{"id": "sg_<week>_<k>", "inst": {...}}], or None
    for a shop that keeps none. Deterministic in (structure, week[, wealth])."""
    spec = tc.SHOP_GARMENT_SHELVES.get(subcat)
    if not spec:
        return None
    rng = random.Random(f"shop_gar|{structure_id}|{week}")
    if spec.get("jewel"):
        cap = jewel_caps(wealth_mult)
        pool = [g for g in spec["pool"] if g in OC.CATALOGUE]
        items = []
        for gid in rng.sample(pool, min(int(spec["n"]), len(pool))) if pool else []:
            inst = roll_jewel(rng, gid, cap)
            if inst:
                items.append({"id": f"{SHELF_PREFIX}{week}_{len(items)}", "inst": inst})
        return items
    items = []
    stations = tuple(spec["stations"])
    pool = [g for g in spec["pool"] if g in OC.CATALOGUE]
    for gid in rng.sample(pool, min(int(spec["n"]), len(pool))) if pool else []:
        inst = OV.roll_instance(rng, gid, _roll_ctx(gid, stations, f"{structure_id}|{week}|{gid}"),
                                allow_trim=bool(spec.get("trim")))
        if isinstance(inst, dict):
            items.append({"id": f"{SHELF_PREFIX}{week}_{len(items)}", "inst": inst})
    show_pool = [g for g in spec.get("showpiece_pool", ()) if g in OC.CATALOGUE
                 and tc.SHOWPIECE_FABRIC in OC.CATALOGUE[g]["fabrics"]]
    for _ in range(int(spec.get("showpieces") or 0) if show_pool else 0):
        gid = rng.choice(show_pool)
        inst = OV.roll_instance(rng, gid, _roll_ctx(gid, stations, f"{structure_id}|{week}|{gid}|show"),
                                allow_trim=True)
        if isinstance(inst, dict):
            inst["fabric"] = tc.SHOWPIECE_FABRIC
            items.append({"id": f"{SHELF_PREFIX}{week}_{len(items)}", "inst": inst})
    return items


def ensure_shelf(blob, structure_id, subcat, week, wealth_mult=1.0):
    """Roll the week's shelf into `blob["clothes"]` when it is not this week's. True when the
    blob changed (the caller saves it). A shop with no garment shelf is left alone."""
    if subcat not in tc.SHOP_GARMENT_SHELVES:
        return False
    cl = blob.get("clothes")
    if isinstance(cl, dict) and int(cl.get("week", -1)) == int(week):
        return False
    blob["clothes"] = {"week": int(week), "items": roll_shelf(structure_id, subcat, week, wealth_mult) or []}
    return True


def _shelf_items(ctxt):
    cl = (ctxt.get("blob") or {}).get("clothes")
    return list(cl.get("items") or []) if isinstance(cl, dict) else []


def price_of(ctxt, inst):
    """The shelf price of one garment, in pence: its outfit_values.price, argued by the day's
    haggle like every other price on the counter."""
    return max(1, int(round(OV.price(inst) * float(ctxt.get("haggle_buy", 1.0))
                            * float(ctxt.get("gentry_mult", 1.0)))))


def clothes_rows(conn, pid, ctxt):
    """What counter_view lists under "clothes": [{id, phrase, price, price_s, slot, refused?}].
    A garment above the buyer's station is SHOWN with its reason, never hidden."""
    items = _shelf_items(ctxt)
    if not items:
        return []
    caps = buyer_caps(conn, pid)
    out = []
    for it in items:
        inst = it.get("inst") or {}
        # `name`: the counter's short line (its colour, its cloth and the piece: no cut, no trim);
        # `phrase` the whole of it, shown on hover (user 11-11: the shop menus are "really busy").
        jewel = inst.get("slot") in OC.ACCESSORY_SLOTS
        row = {"id": it["id"], "phrase": OV.garment_phrase(inst, detail=True),
               # a jewel's short name carries its stone (two rings differ by it)
               "name": OV.garment_phrase(inst, detail=False, trim=jewel, neck=False),
               "price": price_of(ctxt, inst), "slot": inst.get("slot"),
               "g": inst.get("g")}
        row["price_s"] = fm.fmt_lsd(row["price"])
        why = refusal(inst, caps)
        if why:
            row["refused"] = why
        out.append(row)
    return out


# ---------------------------------------------------------------------------
# Minting a garment into the buyer's keeping (shelf buys and collected orders)
# ---------------------------------------------------------------------------

def mint_for(conn, pid, inst, value=None):
    """Mint `inst` (an outfit_values instance dict) as a carried garment ItemNode owned by
    `pid`; returns its item id. wardrobe.ensure first, so the soul's own wardrobe exists and the
    dressing menu reaches the new piece; the id is `gar_buy_<hex>`, outside the
    `gar_<cid>_` prefix redress_for_age deletes. `value`: an explicit ItemNode.value (a
    commissioned piece of arms is worth its arms price, not the cloth formula's)."""
    from db import wardrobe
    try:
        wardrobe.ensure(conn, pid)
    except Exception as exc:                  # a world without the wardrobe columns still buys
        print(f"[clothes] wardrobe.ensure skipped: {exc}")
    made = {k: v for k, v in inst.items() if k != "item_id"}
    made["item_id"] = f"gar_buy_{uuid.uuid4().hex[:12]}"
    wardrobe._create(conn, pid, made, outfit_store.CARRIED, pid, value=value)
    return made["item_id"]


def buy_garment(conn, pid, structure_id, shelf_id, ctxt, save_blob):
    """Buy one shelf garment by its instance id. `ctxt` is trade_engine.shop_of's context (the
    caller has already gated it on frozen and holy-shut), `save_blob(conn, sid, blob)` the
    engine's writer. Every pence goes to the till exactly as buy() moves it."""
    items = _shelf_items(ctxt)
    hit = next((it for it in items if it.get("id") == shelf_id), None)
    if hit is None:
        return {"ok": False, "reason": "sold out this week"}
    inst = hit["inst"]
    why = refusal(inst, buyer_caps(conn, pid))
    if why:
        return {"ok": False, "reason": why}
    price = price_of(ctxt, inst)
    row = conn.execute("MATCH (c:Character {id: $p}) RETURN coalesce(c.gold, 0)", {"p": pid})
    purse = int(row.get_next()[0]) if row.has_next() else 0
    if purse < price:
        return {"ok": False, "reason": "your purse cannot meet it"}
    ctxt["blob"]["clothes"]["items"] = [it for it in items if it.get("id") != shelf_id]
    ctxt["shop"]["till"] = int(ctxt["shop"].get("till", 0)) + price
    ctxt["blob"]["shop"] = ctxt["shop"]
    save_blob(conn, structure_id, ctxt["blob"])
    coin.transfer(conn, ("char", pid), None, price, "bought at a counter")
    item_id = mint_for(conn, pid, inst)
    name = OV.garment_phrase(inst, detail=True)
    return {"ok": True, "paid_d": price, "paid_s": fm.fmt_lsd(price), "item_id": item_id,
            "good_key": None, "name": name, "garment": True}
