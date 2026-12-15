"""
venue_facts.py — what the keeper of an inn or tavern knows of their own house
(Living Inn epic). Prompt-facing lines for the dialogue prompt, in the shape
trade_engine.master_facts gives a shop's master: short, clipped, absence the
rule — only a soul who WORKS the venue they stand in gets any of it.

Prompt law (AGENTS.md / the user's rules): these are FACTS, never sample
speech — no example lines, nothing quoted for the model to parrot. Prices come
from trade_catalog.price_of (place AND quality); rooms from the lodging ledger
when it is there; road talk from the neighbouring counties' banditry, which is
common traveller's knowledge (it is NOT the shut NPC-to-NPC gossip lane: no
soul's secret moves, only the state of the roads).
"""
import datetime
import json

from db import finance_model as fm
from db import trade_catalog as tc
from db import venues
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

_CLIP = 140

# Who counts as working the house: the venue's own resident staff.
_STAFF_WORDS = ("innkeeper", "tavern keeper", "apprentice", "keeper", "serving",
                "cook", "ostler", "potboy", "alewife")

_KIND_PHRASE = {
    "alehouse": "an alehouse",
    "inn": "an inn",
    "coaching_inn": "a coaching inn",
    "great_tavern": "a great tavern",
}

# Road-law bands (county blob `banditry`, 0-100) as traveller's talk.
_ROAD_TALK = ((60, "outlaws thick on the roads"),
              (35, "trouble on the roads"))

_DRINKS = (("ale_cup", "ale"), ("wine_cup", "wine"), ("mead_cup", "mead"),
           ("dram", "a dram"))
_MEALS = (("pottage", "pottage"), ("roast", "a roast"), ("supper", "supper"))

SERVICE_PRICE_BACKING = {
    "ale_cup": ("ale_cask",), "mead_cup": ("ale_cask",),
    "wine_cup": ("wine_cask",), "dram": ("wine_cask",),
    "pottage": ("grain_sack", "bread_batch"), "roast": ("grain_sack", "bread_batch"),
    "supper": ("grain_sack", "bread_batch"),
}


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _json(raw):
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}") or {}
    except (TypeError, ValueError):
        return {}


def _structure_of_room(conn, room_id):
    rows = _rows(conn,
                 "MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
                 "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id",
                 {"r": room_id})
    return rows[0][0] if rows else None


def _works_here(conn, cid, structure_id):
    """True when the soul is staff of this structure (WORKS_AT first, fallback
    LOCATED_IN it, with a staff role) — the people placeholder_generator mints."""
    if _wp is not None and _wp.workplace_of(conn, cid) == structure_id:
        rows = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
        if rows and any(w in str(r).lower() for r in (rows[0][0] or []) for w in _STAFF_WORDS):
            return True
    rows = _rows(conn,
                 "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(b:LocationNode {id: $b}) "
                 "RETURN c.roles", {"c": cid, "b": structure_id})
    if not rows:
        return False
    roles = [str(r).lower() for r in (rows[0][0] or [])]
    return any(w in r for r in roles for w in _STAFF_WORDS)


def _county_of(conn, structure_id):
    try:
        from db import rider_fog
        return rider_fog._county_of_place(conn, structure_id)
    except Exception:
        return None


def _today(conn):
    rows = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = rows[0][0] if rows and rows[0][0] else datetime.date(1066, 1, 1)
    return d.date() if hasattr(d, "date") else d


def _wealth_mult(conn, county_id):
    if not county_id:
        return 1.0
    rows = _rows(conn, "MATCH (c:LocationNode {id: $c}) RETURN c.blob", {"c": county_id})
    try:
        return float(_json(rows[0][0]).get("wealth_mult") or 1.0) if rows else 1.0
    except (TypeError, ValueError):
        return 1.0


def _seeded_econ(conn, county_id, econ_st=None):
    """Read-only econ_state when already seeded for `county_id`, else None."""
    if not county_id:
        return None
    if isinstance(econ_st, dict) and county_id in (econ_st.get("counties") or {}):
        return econ_st
    try:
        from db import econ
        st = econ.load(conn) if conn is not None else None
        return st if (isinstance(st, dict) and int(st.get("seeded_day") or 0) > 0 and county_id in (st.get("counties") or {})) else None
    except Exception:
        return None


def _service_econ_mult(conn, county_id, service_key, econ_st=None):
    comms = SERVICE_PRICE_BACKING.get(service_key)
    st = _seeded_econ(conn, county_id, econ_st) if comms else None
    if not st:
        return 1.0
    from db import econ, econ_catalog as ec
    ratios = [float(econ.price_d(st, county_id, g)) / float(ec.good_base_d(g) or 1) for g in comms if g in ec.GOODS]
    return min(sum(ratios) / len(ratios), ec.SHOP_PRICE_MULT_CAP) if ratios else 1.0


def price(conn, structure_id, service_key, *, gentry=False, prof=None, county_id=None, econ_st=None):
    """The house's price for one service, in pence (place, quality and live scarcity)."""
    prof = prof or venues.venue_of(conn, structure_id) or {}
    county_id = county_id or _county_of(conn, structure_id)
    base = tc.price_of(service_key, county_id or structure_id, tc.price_quarter_key(_today(conn)),
                       _wealth_mult(conn, county_id), float(prof.get("grade_mult") or 1.0), gentry)
    return max(1, int(round(base * _service_econ_mult(conn, county_id, service_key, econ_st))))


def _scarcity_line(conn, sid, county_id, econ_st=None):
    """At most one compact factual line when besieged, in dearth/famine, or dry of wine/ale."""
    if tc.trade_frozen(conn, sid):
        return "HOUSE STATE: The county is under siege and the shutters are barred; you serve no board or tap."
    st = _seeded_econ(conn, county_id, econ_st)
    if not st:
        return None
    from db import econ, econ_catalog as ec
    stock, band, parts = (econ.county(st, county_id).get("stock") or {}), econ.band_of(st, county_id), []
    if band == ec.BAND_FAMINE:
        parts.append("famine grips the county and the board is bare" if ec.food_pd(stock) <= 0
                     else "famine grips the county and the kitchen serves only plain scraps")
    elif band == ec.BAND_DEARTH:
        parts.append("dearth grips the county and there is no roast on the spit")
    no_ale, no_wine = float(stock.get("ale_cask", 0) or 0) <= 0, float(stock.get("wine_cask", 0) or 0) <= 0
    if no_ale and no_wine:
        parts.append("both the ale and wine casks stand dry")
    elif no_ale or no_wine:
        parts.append("the ale casks stand dry" if no_ale else "the cellar has no wine")
    return ("CELLAR AND LARDER: " + "; ".join(parts) + ".") if parts else None


def _road_talk(conn, county_id):
    """The worst of the neighbouring roads, as travellers speak of them."""
    if not county_id:
        return None
    try:
        from db import rider_fog
        near = sorted(rider_fog.neighbours(conn, county_id))
    except Exception:
        return None
    if not near:
        return None
    worst = None
    for r in _rows(conn,
                   "MATCH (c:LocationNode) WHERE c.id IN $ids "
                   "RETURN c.id, c.name, c.blob ORDER BY c.id", {"ids": near}):
        try:
            b = int(_json(r[2]).get("banditry") or 0)
        except (TypeError, ValueError):
            b = 0
        if worst is None or b > worst[0]:
            worst = (b, r[1])
    if not worst:
        return None
    for floor, phrase in _ROAD_TALK:
        if worst[0] >= floor:
            return f"ROAD TALK: travellers lately speak of {phrase} toward {worst[1]}."
    return None


def _keeper_sees_gentry(conn, npc_cid, npc_room):
    """Does this soul of the house take the lord for gentry? db/recognition
    (met, his garments, his retinue, his own county) — a pure read, never an
    edge; False when anything is missing."""
    try:
        rows = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                           "RETURN c.id ORDER BY c.id")
        if not rows:
            return False
        from db import recognition
        return bool(recognition.sees_lord(conn, npc_cid, rows[0][0], npc_room))
    except Exception:
        return False


def ledger_line(conn, npc_cid, sid, at_min=None):
    """The KEEPER's book of tonight's beds at house `sid`, as one prompt line,
    or "" (bug inbox 11-12: the lord took the Dove Chamber at the counter, then
    woke the keeper to ask which room was his, and the keeper — who had never
    been told — invented one). The counter panel books into the house's own
    ledger, so the keeper knows it as he knows a room let in talk. Only the
    keeper (lodging.keeper_of): a pot-boy does not keep the book. Each guest
    is named as THIS keeper knows him (deeds.viewer_namer): a lord who never
    gave his name and goes plainly is a stranger in the book, never his
    title (the omniscience law)."""
    try:
        from db import lodging
        if not npc_cid or lodging.keeper_of(conn, sid) != npc_cid:
            return ""
        live = lodging.bookings_for(sid, at_min, conn=conn)
        if not live:
            return ""
        import dialogue_dynamic_prompts as ddp
        from db import deeds
        nm = deeds.viewer_namer(conn, npc_cid)
        souls = []
        for b in live:
            for c in list(b.get("party") or []) or [b.get("renter_cid")]:
                if c and c not in souls:
                    souls.append(c)
        try:
            nm.prefetch(souls)
        except Exception:
            pass

        # THE LORD AS THIS KEEPER PERCEIVES HIM (diff review 11-12): KNOWS_NAME
        # alone is seeded by station across his own lands, so a plainly dressed
        # lord the keeper never met would be named by his title. Face and name
        # together, or his household, else the clothes (name_knowledge.
        # perceived_player — the same gate the talk itself uses).
        from db import name_knowledge as _nk
        _prow = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                            "RETURN c.id, c.name LIMIT 1")
        _player = {"id": _prow[0][0], "name": _prow[0][1] or ""} if _prow else None

        def called(cid):
            if cid == npc_cid:
                return "you"
            if _player and cid == _player["id"]:
                got = _nk.perceived_player(conn, npc_cid, _player)
                if got.get("known"):
                    return got.get("name") or _player["name"]
                return ddp.fill(ddp.DYN_HOUSE_LEDGER_UNNAMED, who=got.get("name") or "a traveller")
            try:
                if nm.knows(cid):
                    return nm(cid)
            except Exception:
                return nm(cid)
            return ddp.fill(ddp.DYN_HOUSE_LEDGER_UNNAMED, who=nm(cid))

        entries = []
        # The rooms in a steady order (the loft last), each with whom it houses.
        for b in sorted(live, key=lambda b: (b.get("room_name") == lodging.LOFT_NAME,
                                             str(b.get("room_name") or ""))):
            who = [called(c) for c in (list(b.get("party") or []) or [b.get("renter_cid")]) if c]
            if not who:
                continue
            names = who[0] if len(who) == 1 else ", ".join(who[:-1]) + " and " + who[-1]
            verb = "have" if len(who) > 1 else "has"
            room = b.get("room_name") or "a bed"
            if room == lodging.LOFT_NAME:
                entries.append(f"{names} {verb} {'beds' if len(who) > 1 else 'a bed'} in {room}")
            else:
                entries.append(f"{names} {verb} {room}")
        if not entries:
            return ""
        return ddp.fill(ddp.DYN_HOUSE_LEDGER, entries="; ".join(entries))
    except Exception as exc:
        print(f"[venue] ledger line skipped: {exc}")
        return ""


def tonight_bed_line(conn, cid, lord_cid, at_min=None):
    """Where a soul of the lord's company sleeps tonight, as one prompt line,
    or "" (bug inbox 11-12: his sister, lodged in the loft by the counter, did
    not know her bed). Only a soul a live booking houses at the SAME house as
    the lord's own bed; the lord himself gets nothing here."""
    try:
        if not cid or cid == lord_cid:
            return ""
        from db import lodging
        mine = lodging.booked_room_of(conn, cid, at_min)
        lord = lodging.booked_room_of(conn, lord_cid, at_min) if lord_cid else None
        if not mine or not lord or lord[0] != mine[0]:
            return ""
        # Only a bed the LORD took for her (diff review 11-12: a stranger in the
        # same loft is no company of his).
        if not any(b.get("renter_cid") == lord_cid and b.get("room_name") == mine[1]
                   and cid in (b.get("party") or [])
                   for b in lodging.bookings_for(mine[0], at_min, conn=conn)):
            return ""
        import dialogue_dynamic_prompts as ddp
        house = (lodging.inn_facts(conn, mine[0]) or {}).get("sign_name")
        if not house:
            # the town hall or the reeve's house (the hall's hospitality, W7)
            _hn = _rows(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.name", {"s": mine[0]})
            house = (_hn[0][0] if _hn and _hn[0][0] else "") or "the house"
        if lord[1] == mine[1]:
            return ddp.fill(ddp.DYN_ROAD_LODGING_SHARED, room=mine[1], house=house)
        return ddp.fill(ddp.DYN_ROAD_LODGING_APART, room=mine[1], house=house, lord_room=lord[1])
    except Exception as exc:
        print(f"[venue] tonight's-bed line skipped: {exc}")
        return ""


def house_facts(conn, npc_cid, npc_room, *, gentry=None):
    """Lines for the dialogue prompt when the speaker works the inn or tavern
    they stand in. Empty list otherwise. `gentry` prices for a guest the house
    takes for gentry; None (the default) asks db/recognition whether THIS soul
    does (plain travellers pay the common price)."""
    if not npc_room:
        return []
    sid = _structure_of_room(conn, npc_room)
    if not sid:
        return []
    prof = venues.venue_of(conn, sid)
    if not prof or not _works_here(conn, npc_cid, sid):
        return []
    if gentry is None:
        gentry = _keeper_sees_gentry(conn, npc_cid, npc_room)
    county_id = _county_of(conn, sid)
    econ_st = _seeded_econ(conn, county_id)

    def p(key):
        return fm.fmt_lsd(price(conn, sid, key, gentry=gentry, prof=prof, county_id=county_id, econ_st=econ_st))

    kind = _KIND_PHRASE.get(prof.get("kind"), "an inn")
    lines = [f"YOUR HOUSE: You keep {prof.get('sign_name') or 'this house'}, {kind}."]
    lines.append("THE HOUSE'S PRICES: "
                 + "; ".join(f"{n} {p(k)}" for k, n in _DRINKS + _MEALS) + ".")
    beds = [f"a place in the common loft {p('bed_loft')} a head"]
    if int(prof.get("guest_count") or 0) > 0:
        beds.append(f"a chamber {p('room_private')}")
    if prof.get("best_room"):
        beds.append(f"the best chamber {p('room_best')}")
    free_line = ""
    try:
        from db import lodging
        # The REAL chambers (a plan degrades with its footprint, so the
        # profile's guest_count is only an upper bound) against tonight's holds.
        rooms = lodging._rooms_of(conn, sid)
        chambers = list(rooms.get("private") or []) + ([rooms["best"]] if rooms.get("best") else [])
        held = set(lodging.held_rooms(sid, None, conn=conn))
        if chambers:
            free = sum(1 for n in chambers if n not in held)
            free_line = f" {free} of {len(chambers)} chambers are free tonight."
    except Exception:
        free_line = ""
    lines.append(("BEDS: " + "; ".join(beds) + "." + free_line))
    if gentry:
        lines.append("You take this guest for gentry, and the house's prices to such guests run dearer.")
    talk = _road_talk(conn, county_id)
    if talk:
        lines.append(talk)
    scarce = _scarcity_line(conn, sid, county_id, econ_st=econ_st)
    if scarce:
        lines.append(scarce)
    lines.append("Drink, food and rooms are had by ordering and paying, not by talk alone; "
                 "you may name prices, offer a room, or refuse credit.")
    out = [l[:_CLIP] for l in lines]
    # The ledger is NOT clipped: a full house runs past _CLIP, and a guest cut
    # off mid-list is a guest the keeper "forgets" (bug inbox 11-12).
    ledger = ledger_line(conn, npc_cid, sid)
    if ledger:
        out.append(ledger)
    return out
