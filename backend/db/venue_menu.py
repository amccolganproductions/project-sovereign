"""
venue_menu.py — what a house sells the player at its board, and the coin that
buys it (Living Inn epic, phase H).

Until now "A cup of wine" and "Eat at the board" were free, fixed-text deeds
(act_engine._act_consume -> consume). In a VENUE — an alehouse, inn, coaching
inn or great tavern (db/venues) — the cup and the bite now cost what the house
asks, and the coin goes to the keeper's till. Everywhere else (the castle, the
lord's own house, a camp, the open road) nothing changes: the cup stays free
and the line stays as it was.

ONE module owns the answers:

    venue_here(conn, room_id)            -> (structure_id, profile) | (None, None)
    keeper_of(conn, sid, ...)            -> the resident staff soul who takes the coin
    gentry_for(...)                      -> does the house take the guest for gentry?
    menu_for_room(conn, pid, room_id)    -> the /api/room `venue_menu` rows, or None
    order(conn, pid, room_id, act, item) -> a priced cup or bite: None outside a
                                            venue (free, as ever), else {ok, ...}
    refund(conn, pid, bill)              -> give the coin back (the deed failed)
    toast_company / toast                -> a round for the company, one payment

PRICE is venue_facts.price (place AND quality: the county, the quarter, the
house's grade) and the GENTRY mark: when the keeper SEES the lord for what he
is, the house charges dearer. That question belongs to db/recognition
(`sees_lord(conn, keeper_cid, player_cid, room_id)`), another builder's module;
it is imported lazily and an absent module reads as "not gentry".

COIN goes through db/lodging.pay_till — the shop is opened FIRST (trade_engine.
shop_of seeds the till) and the context dropped before purse.pay writes it (see
purse.py: a held shop_of ctxt must never straddle a till write). A purse that
cannot cover the price refuses BEFORE anything moves: no coin, no fill.

THE FILL is the needs module's own: needs.drink (a dram counts two cups) and
needs.eat. Nothing here writes a bar directly except the toast's small social
fill, which goes through needs.fill(social=...) exactly as a talk or a shared
board does.

No LLM, no `random`, no schema. The lines here are the factual beats a witness
reads and the plain narration the player sees — never a spoken word.
"""
from db import finance_model as fm
from db import purse
from db import trade_catalog as tc
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

DRINKS = ("ale_cup", "wine_cup", "mead_cup", "dram")
MEALS = ("pottage", "roast", "supper")
MENU_ORDER = DRINKS + MEALS
KIND = {**{k: "drink" for k in DRINKS}, **{k: "eat" for k in MEALS}}
# Cups a serving counts for in the rolling tally (needs.drink): a dram of
# strong drink is two.
CUPS = {"dram": 2}
# What a bare `drink` / `eat` with no item asks for inside a venue: exactly
# what the old chips said ("A cup of wine", "Eat at the board" — bread and
# broth), so a stale client's label and its price agree.
DEFAULT_ITEM = {"drink": "wine_cup", "eat": "pottage"}

# (second-person narration, third-person beat a witness reads). Plain facts.
LINES = {
    "ale_cup": ("You drink a cup of ale.", "{who} drinks a cup of ale."),
    "wine_cup": ("You drink a cup of wine.", "{who} drinks a cup of wine."),
    "mead_cup": ("You drink a cup of mead.", "{who} drinks a cup of mead."),
    "dram": ("You toss back a dram of strong drink.",
             "{who} tosses back a dram of strong drink."),
    "pottage": ("You eat a bowl of pottage.", "{who} eats a bowl of pottage."),
    "roast": ("You eat roast meat.", "{who} eats roast meat."),
    "supper": ("You sit to your supper.", "{who} sits to supper."),
}

# THE TOAST. One cup of ale a head, paid once; every drinker drinks it through
# needs.drink and takes company comfort through affect.comfort.
TOAST_ITEM = "ale_cup"
TOAST_SOCIAL = 10
TOAST_COMPANY_CAP = 12
# The lord raises a cup himself: he pays for his own and drinks it (so two
# toasts make him Tipsy, as two cups do). Flip to False for a round he only
# stands.
PLAYER_DRINKS = True

# Fractional macro stock drawn per paid serving: (commodity_or_None_for_food_pd, amount).
SERVICE_DRAIN = {
    "ale_cup": ("ale_cask", 0.02), "mead_cup": ("ale_cask", 0.02),
    "wine_cup": ("wine_cask", 0.02), "dram": ("wine_cask", 0.04),
    "pottage": (None, 0.5), "roast": (None, 0.5), "supper": (None, 0.5),
}


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def money(pence):
    return fm.fmt_lsd(int(pence))


# ---------------------------------------------------------------------------
# where, who, how much
# ---------------------------------------------------------------------------

def venue_here(conn, room_id):
    """(structure_id, profile) of the venue a room belongs to, or (None, None).
    The castle, the lord's own house, a camp and the open road are no venue."""
    if not room_id:
        return None, None
    try:
        from db import lodging, venues
        sid = lodging.structure_of_room(conn, room_id)
        if not sid:
            return None, None
        prof = venues.venue_of(conn, sid)
        return (sid, prof) if prof else (None, None)
    except Exception as exc:
        print(f"[venue_menu] venue lookup skipped: {exc}")
        return None, None


def keeper_of(conn, sid, prof=None, room_id=None, locations=None):
    """The resident staff soul who takes the player's coin: a living soul in the
    building (or one of its rooms) carrying one of the profile's staff roles.
    One standing in `room_id` is preferred; otherwise the lowest cid, so the
    answer is stable. None when the house has no keeper."""
    if prof is None:
        from db import venues
        prof = venues.venue_of(conn, sid) or {}
    staff = set(prof.get("staff_roles") or ())
    if not staff:
        return None
    found = set()
    if _wp is not None:
        try:
            for w in _wp.workers_at(conn, sid):
                if staff & set(w.get("roles") or []):
                    found.add(w["id"])
        except Exception as exc:
            print(f"[venue_menu] workplace keeper query skipped: {exc}")
    for q in ("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) "
              "WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.roles",
              "MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode)"
              "<-[:LOCATED_IN]-(c:Character) "
              "WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.roles"):
        try:
            for cid, roles in _rows(conn, q, {"b": sid}):
                if staff & set(roles or []):
                    found.add(cid)
        except Exception as exc:
            print(f"[venue_menu] keeper query skipped: {exc}")
    if not found:
        return None
    here = locations or {}
    return sorted(found, key=lambda c: (here.get(c) != room_id, c))[0]


def gentry_for(conn, keeper_cid, player_cid, room_id, locations=None):
    """Does the house take the guest for gentry? db/recognition.sees_lord is the
    judge (another builder's module): imported lazily, and a missing module, a
    missing function or any throw reads as False — the common price. The live
    room map rides along (`locations=`) when sees_lord accepts it, so its
    retinue test can count the lord's own people standing in the room."""
    if not keeper_cid:
        return False
    try:
        from db import recognition
    except ImportError:
        return False
    fn = getattr(recognition, "sees_lord", None)
    if fn is None:
        return False
    try:
        import inspect
        takes_locs = "locations" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        takes_locs = False
    try:
        if takes_locs and locations:
            return bool(fn(conn, keeper_cid, player_cid, room_id,
                           locations=locations))
        return bool(fn(conn, keeper_cid, player_cid, room_id))
    except Exception as exc:
        print(f"[venue_menu] recognition skipped: {exc}")
        return False


def _gentry(conn, sid, prof, player_cid, room_id, locations):
    return gentry_for(conn, keeper_of(conn, sid, prof, room_id, locations),
                      player_cid, room_id, locations)


def unit_price(conn, sid, key, *, gentry=False, prof=None, county_id=None, econ_st=None):
    from db import venue_facts
    return int(venue_facts.price(conn, sid, key, gentry=gentry, prof=prof,
                                 county_id=county_id, econ_st=econ_st))


def item_available(conn, sid, key, *, econ_st=None, county_id=None, frozen=None):
    """(available, reason) against siege freeze & county econ_state (unseeded stays available)."""
    frozen = tc.trade_frozen(conn, sid) if frozen is None else frozen
    if frozen:
        return False, frozen
    from db import venue_facts
    county_id = county_id or venue_facts._county_of(conn, sid)
    st = venue_facts._seeded_econ(conn, county_id, econ_st)
    if not st:
        return True, None
    from db import econ, econ_catalog as ec
    stock, band = (econ.county(st, county_id).get("stock") or {}), econ.band_of(st, county_id)
    if key in ("wine_cup", "dram") and float(stock.get("wine_cask", 0) or 0) <= 0:
        return False, "The cellar has no wine left."
    if key in ("ale_cup", "mead_cup") and float(stock.get("ale_cask", 0) or 0) <= 0:
        return False, "The ale casks stand dry."
    if key == "roast" and (band in (ec.BAND_DEARTH, ec.BAND_FAMINE) or ec.food_pd(stock) <= 0):
        return False, "There is no roast to be had while the county is in dearth."
    if key in ("pottage", "supper") and ec.food_pd(stock) <= 0:
        return False, "The kitchen larder is empty."
    return True, None


def _deduct_service(conn, sid, key, n=1):
    """Deduct fractional macro stock from the venue's county store on a paid serving."""
    spec = SERVICE_DRAIN.get(key)
    if not spec or not sid or int(n or 0) <= 0:
        return
    try:
        from db import econ, econ_catalog as ec, venue_facts
        cid = venue_facts._county_of(conn, sid)
        with econ.ECON_LOCK:
            st = venue_facts._seeded_econ(conn, cid)
            if not st:
                return
            comm, amt, took = spec[0], float(spec[1]) * max(1, int(n)), 0.0
            if comm is not None:
                took = econ.take(st, cid, comm, amt)
            else:
                rem = amt
                for g in ec.EAT_ORDER:
                    per = float(ec.good_food_pd(g) or 0)
                    if rem <= 1e-6 or per <= 0:
                        continue
                    got = econ.take(st, cid, g, max(0.01, round(rem / per, 2)))
                    took, rem = took + got, max(0.0, rem - got * per)
            if took > 0:
                econ.save(conn, st)
    except Exception as exc:
        print(f"[venue_menu] econ deduct skipped: {exc}")


def menu_for_room(conn, player_cid, room_id, locations=None):
    """The `venue_menu` of /api/room: [{key, label, kind, price, price_text, available}]
    when the player stands in a venue room (any room of the house), else None.
    Never raises — a menu that cannot be built is no menu."""
    try:
        sid, prof = venue_here(conn, room_id)
        if not sid:
            return None
        from db import venue_facts
        frozen, county_id = tc.trade_frozen(conn, sid), venue_facts._county_of(conn, sid)
        econ_st = venue_facts._seeded_econ(conn, county_id)
        gentry = _gentry(conn, sid, prof, player_cid, room_id, locations)
        return [{"key": k, "label": tc.service_name(k), "kind": KIND[k],
                 "price": (p := unit_price(conn, sid, k, gentry=gentry, prof=prof, county_id=county_id, econ_st=econ_st)),
                 "price_text": money(p),
                 "available": bool(item_available(conn, sid, k, econ_st=econ_st, county_id=county_id, frozen=frozen)[0])}
                for k in MENU_ORDER]
    except Exception as exc:
        print(f"[venue_menu] menu skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# paying the house
# ---------------------------------------------------------------------------

def charge(conn, player_cid, room_id, key, *, n=1, locations=None, sid=None,
           prof=None, gentry=None):
    """Pay the house for `n` of one service. None outside a venue (nothing
    asked: free). Otherwise {ok, reason?, sid, venue, key, n, price (each),
    total, paid, price_text, gentry}. A purse that cannot meet the total
    refuses BEFORE anything moves."""
    if sid is None:
        sid, prof = venue_here(conn, room_id)
    if not sid:
        return None
    sign = (prof or {}).get("sign_name") or "the house"
    if (frozen := tc.trade_frozen(conn, sid)):
        return {"ok": False, "reason": frozen, "sid": sid, "venue": sign, "key": key,
                "n": int(n), "price": 0, "total": 0, "paid": 0, "price_text": money(0), "gentry": False}
    if gentry is None:
        gentry = _gentry(conn, sid, prof, player_cid, room_id, locations)
    each = unit_price(conn, sid, key, gentry=gentry, prof=prof)
    total = each * max(1, int(n))
    out = {"ok": False, "sid": sid, "venue": sign, "key": key, "n": int(n),
           "price": each, "total": total, "paid": 0,
           "price_text": money(total), "gentry": bool(gentry)}
    if purse.balance(conn, (purse.CHAR, player_cid)) < total:
        out["reason"] = f"Your purse cannot meet the house's {money(total)}."
        return out
    from db import lodging
    paid = lodging.pay_till(conn, player_cid, sid, total,
                            f"{tc.service_name(key).lower()} at {sign}")
    if paid < total:
        out["reason"] = f"Your purse cannot meet the house's {money(total)}."
        return out
    out["ok"] = True
    out["paid"] = int(paid)
    return out


def refund(conn, player_cid, bill):
    """Give a charge's coin back: from the till it went into, else (a house
    with no counter took it out of the world) from nowhere."""
    paid = int((bill or {}).get("paid") or 0)
    if paid <= 0:
        return 0
    why = "a refund at the board"
    back = purse.transfer(conn, (purse.TILL, bill["sid"]),
                          (purse.CHAR, player_cid), paid, why)
    if back <= 0:
        # Only a house with NO till took the coin out of the world, so only then is the refund
        # drawn from the world; a till that has since spent the coin refunds what it holds
        # (coin-conservation 2026-10-25: the fallback used to mint the shortfall).
        if purse._read(conn, (purse.TILL, bill["sid"]))[0]:
            back = purse.transfer(conn, (purse.TILL, bill["sid"]),
                                  (purse.CHAR, player_cid), paid, why, partial=True)
        else:
            back = purse.transfer(conn, None, (purse.CHAR, player_cid), paid, why)
    return back


def order(conn, player_cid, room_id, act, item=None, *, locations=None):
    """The player's cup or bite inside a venue. `act` is "drink" | "eat"; `item`
    one of MENU_ORDER (None = the house's default for the verb).

    None outside a venue — the deed is free and exactly as it always was (an
    item key is ignored there). Inside: a refusal {ok False, reason} for a key
    the house does not serve under that verb or a purse that cannot meet the
    price (nothing moved), else the charge dict plus `cups` (the tally this
    serving counts for) and `lines` (narration, witness beat)."""
    sid, prof = venue_here(conn, room_id)
    if not sid:
        return None
    key = str(item or "").strip().lower() or DEFAULT_ITEM.get(act)
    if KIND.get(key) != act:
        return {"ok": False, "reason": "The house does not serve that."}
    avail, why = item_available(conn, sid, key)
    if not avail:
        return {"ok": False, "reason": why or "The house is out of that."}
    bill = charge(conn, player_cid, room_id, key, locations=locations,
                  sid=sid, prof=prof)
    if bill is None or not bill.get("ok"):
        return bill
    _deduct_service(conn, sid, key, n=1)
    bill["cups"] = CUPS.get(key, 1)
    bill["lines"] = LINES[key]
    return bill


# ---------------------------------------------------------------------------
# the toast
# ---------------------------------------------------------------------------

def party_of_player(conn):
    """The lord's travelling party: the companions and guards of his journey, and
    the last trip's (the road home re-musters the same). Cids only."""
    out = set()
    try:
        import tick_engine
        for j in tick_engine._load_journeys() or []:
            if j.get("v") == 2 and j.get("is_player"):
                p = j.get("party") or {}
                out |= set(p.get("companions") or []) | set(p.get("guards") or [])
    except Exception as exc:
        print(f"[venue_menu] journey party skipped: {exc}")
    try:
        import json
        rows = _rows(conn, "MATCH (g:GameState) RETURN g.last_trip")
        raw = rows[0][0] if rows else None
        lt = json.loads(raw) if raw else {}
        out |= set(lt.get("companions") or []) | set(lt.get("guards") or [])
    except Exception:
        pass        # no column on an old world, or no trip yet
    return {c for c in out if c}


def toast_company(conn, player_cid, room_id, talk_cids=(), locations=None):
    """The souls a toast reaches: those in the lord's talk or travelling party who
    stand in HIS room, alive, and not known to be a child (no ale for a minor;
    an unknown age drinks — the fence there guards romance, not a cup).
    Sorted, capped at TOAST_COMPANY_CAP."""
    locs = locations or {}
    ids = (set(talk_cids or ()) | party_of_player(conn)) - {player_cid}
    ids = {c for c in ids if room_id and locs.get(c) == room_id}
    if not ids:
        return []
    alive = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids "
              "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"ids": sorted(ids)})}
    try:
        from db import ages
        from db import contact_engine
        got = contact_engine.ages_of(conn, alive)
        alive = {c for c in alive if not ages.is_minor(got.get(c))}
    except Exception as exc:
        print(f"[venue_menu] toast ages skipped: {exc}")
    return sorted(alive)[:TOAST_COMPANY_CAP]


def toast(conn, player_cid, room_id, company_cids, now_min, *, locations=None):
    """The lord stands the company a round of ale at a venue: one cup a head
    (the lord's own too, PLAYER_DRINKS), ONE payment to the till, every drinker
    drinks through needs.drink and takes TOAST_SOCIAL through needs.fill.

    -> {ok: False, reason} (no venue, nobody to drink with, a short purse —
    nothing moved), else {ok, venue, item, n, price (each), paid, price_text,
    social, drinkers: [{cid, cups, trait, you}]}."""
    sid, prof = venue_here(conn, room_id)
    if not sid:
        return {"ok": False,
                "reason": "There is no house here to stand a round in."}
    others = [c for c in dict.fromkeys(company_cids or ()) if c != player_cid]
    if not others:
        return {"ok": False, "reason": "There is no one here to drink with."}
    avail, why = item_available(conn, sid, TOAST_ITEM)
    if not avail:
        return {"ok": False, "reason": why or "The ale casks stand dry."}
    heads = ([player_cid] if PLAYER_DRINKS else []) + others
    bill = charge(conn, player_cid, room_id, TOAST_ITEM, n=len(heads),
                  locations=locations, sid=sid, prof=prof)
    if not bill.get("ok"):
        return {"ok": False, "reason": bill["reason"]}
    _deduct_service(conn, sid, TOAST_ITEM, n=len(heads))
    from db import affect, needs
    drinkers = []
    for cid in heads:
        got = needs.drink(conn, cid, int(now_min), cups=1, source="toast") or {}
        affect.comfort(conn, cid, "company", now_min=int(now_min))
        drinkers.append({"cid": cid, "cups": int(got.get("cups") or 0),
                         "trait": got.get("trait"), "you": cid == player_cid})
    return {"ok": True, "venue": bill["venue"], "item": TOAST_ITEM,
            "n": len(heads), "price": bill["price"], "paid": bill["paid"],
            "price_text": bill["price_text"], "social": TOAST_SOCIAL,
            "gentry": bill["gentry"], "drinkers": drinkers}
