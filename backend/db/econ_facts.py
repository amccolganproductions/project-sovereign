"""
econ_facts — what a soul knows of the county's stores and of its own trade, as
FACTS lines for the dialogue prompt (Commodities, Wave 1). Facts, never speech:
the model voices them in the soul's own words.

Prompt law (AGENTS.md): no example lines, no quoted phrasing. A judgement a soul
is dealt ("short", "dear") is drawn per subject from a small set of plain
wordings, so no one phrase floods every mouth in the county.

Who knows what:
- anyone living in a county: how its stores stand against the harvest, and what
  is dear or cheap at its market (the price of bread is everybody's business);
- the master of a works (miller, smith, ...): what his works did last week and
  what it is short of; the apprentice whose master is gone: that the works stands
  cold and that it falls to him;
- a merchant: his own last run and how the roads are;
- the market warden: the board of his market, what came in lately, and which of
  the town's merchants are home or on the road;
- the player's steward, seneschal, chamberlain or chancellor, in the lord's own
  county: its stores, the lord's barn, the focus the lord set, what it lacks.
Every producer fails open to [] — a missing fact is silence, never an error.
"""
import datetime
import json
import zlib

from db import econ_catalog as ec

STORE_OFFICERS = {"steward", "seneschal", "chamberlain"}
LEDGER_OFFICERS = {"chancellor"}
DEAR_AT, CHEAP_AT = 1.6, 0.7


def _h(key):
    return zlib.crc32(key.encode()) % 100_000


def _pick(options, key):
    return options[_h(key) % len(options)]


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _today(conn):
    r = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = r[0][0] if r and r[0][0] else datetime.date(1066, 1, 1)
    return d.date() if hasattr(d, "date") else d


def county_of(conn, cid):
    """The county a soul lives in (CONTAINS nests; LOCATED_IN does not)."""
    r = _rows(conn,
              "MATCH (county:LocationNode {type:'County'})-[:CONTAINS*1..6]->"
              "(l:LocationNode)<-[:LOCATED_IN]-(c:Character {id: $id}) "
              "RETURN county.id ORDER BY county.id LIMIT 1", {"id": cid})
    return r[0][0] if r else None


def _roles(conn, cid):
    r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    return [str(x) for x in ((r[0][0] if r else None) or [])]


def _goods_list(keys):
    names = [ec.good_name(k) for k in keys if k in ec.GOODS]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


# --- the county's stores -------------------------------------------------------

_BAND = {
    ec.BAND_PLENTY: ("the barns are full and the market is well supplied",
                     "there is more food in store than the county can eat before harvest",
                     "the county has grain to spare this year"),
    ec.BAND_ENOUGH: ("the stores should carry the county to the harvest",
                     "there is food enough in store to see out the year",
                     "the county is fed, with nothing much to spare"),
    ec.BAND_LEAN: ("the stores are running thin ahead of the harvest",
                   "food will be tight before the harvest comes in",
                   "households are already eking out what they have"),
    ec.BAND_DEARTH: ("food is short in the county and many families are cutting their meals",
                     "grain is scarce and dear, and the poor go without",
                     "the stores are nearly spent and hunger has begun"),
    ec.BAND_FAMINE: ("there is famine in the county; people are going hungry",
                     "the stores are empty and the poor are starving",
                     "the county is starving; the weakest are dying"),
}


def _harvest_phrase(d):
    w = ec.weeks_to_harvest(d)
    if w <= 3:
        return "the harvest is about to come in"
    if w >= 48:
        return "the harvest is newly in"
    if w <= 10:
        return "the harvest is a few weeks off"
    return "the harvest is months away"


def _market_words(cty):
    """(dear goods, cheap goods) by the county's stored price multipliers."""
    price = cty.get("price") or {}
    dear = sorted((g for g, m in price.items()
                   if g in ec.GOODS and float(m or 1) >= DEAR_AT),
                  key=lambda g: (-float(price[g]), g))
    cheap = sorted((g for g, m in price.items()
                    if g in ec.GOODS and float(m or 1) <= CHEAP_AT),
                   key=lambda g: (float(price[g]), g))
    return dear, cheap


def county_lines(conn, st, county_id, d, subject=""):
    """<= 4 lines every resident knows: the stores against the harvest, what is
    dear or cheap at the county's market, and (waves 2-5) any order of the lord
    on the county's food, a host stripping it, or a closed coast."""
    cty = (st.get("counties") or {}).get(county_id)
    if not cty:
        return []
    band = cty.get("band") or ec.BAND_ENOUGH
    wk = d.toordinal() // 7
    lines = [f"How the county is fed: {_pick(_BAND.get(band, _BAND[ec.BAND_ENOUGH]), f'{county_id}|{subject}|{wk}')}, "
             f"and {_harvest_phrase(d)}."]
    dear, cheap = _market_words(cty)
    bits = []
    if dear:
        bits.append(f"{_goods_list(dear[:2])} {'is' if len(dear[:2]) == 1 else 'are'} dear at the market")
    if cheap:
        bits.append(f"{_goods_list(cheap[:1])} is cheap")
    if bits:
        lines.append("Prices here this week: " + "; ".join(bits) + ".")
    lines.extend(_order_lines(st, county_id, cty, d)[:2])
    return lines


# Orders of the lord on a county's food (econ_state.edicts, waves 2-5), most
# pressing first. Facts of the order, not words for it.
_EDICT_FACTS = (
    ("forbid_export", "By the lord's order no grain or other food may be carried out of the county "
                      "while the want lasts; the merchants grumble at it."),
    ("assize", "The lord has set the assize of bread: no baker in the county may sell above the "
               "old price, though flour costs more than that now."),
    ("buy_grain", "The lord's steward has sent away for grain to feed the county."),
    ("remit", "The lord has let the county off its render in kind for this hard season."),
)


# How long after a ravaging the county is still spoken of as not recovered: the same quarter that blocks a town's
# growth. MUST equal town_growth.RAVAGE_QUIET_WEEKS (13): change both together.
_RAVAGE_RECOVERY_WEEKS = 13


def _order_lines(st, county_id, cty, d):
    """The lord's food orders in force here, a host stripping the county in the
    last month, and a coast closed by war - <= 2 lines, or []."""
    out = []
    today = d.toordinal()
    try:
        rw = int(cty.get("ravaged_week") or 0)
        if rw and today // 7 - rw <= 4:
            out.append("Soldiers of a hostile host have been stripping the county's barns and "
                       "fields to feed themselves; what they took is gone.")
        elif rw and today // 7 - rw <= _RAVAGE_RECOVERY_WEEKS:
            # weeks 5..13: the host is gone but the county has not recovered - town growth stays blocked for the
            # same quarter (town_growth.RAVAGE_QUIET_WEEKS), so talk must not fall silent while it does
            out.append("A hostile host stripped the county's barns and fields some weeks ago; the county "
                       "has not yet recovered from it.")
        orders = (st.get("edicts") or {}).get(county_id) or {}
        for name, fact in _EDICT_FACTS:
            if int(orders.get(name) or 0) > today:
                out.append(fact)
        if county_id in (st.get("blockade") or []):
            out.append("War has closed the coast: no cog puts in or sails out while enemies hold it.")
    except Exception:
        return []
    return out


# --- a soul's own trade --------------------------------------------------------

def _names(conn, ids, label="LocationNode"):
    ids = sorted({i for i in ids if i})
    if not ids:
        return {}
    return {r[0]: r[1] for r in _rows(
        conn, f"MATCH (l:{label}) WHERE l.id IN $ids RETURN l.id, l.name", {"ids": ids})}


def _kind_cap(cty, kind, has_sea):
    return sum(int(i.get("level") or 0) * ec.industry_cap(kind, has_sea)
               for i in (cty.get("industries") or [])
               if i.get("kind") == kind and not i.get("vacant_since"))


def _made_last_week(cty, kind):
    spec = ec.INDUSTRIES.get(kind) or {}
    outs = set()
    for _ins, o in spec.get("recipes") or ():
        outs.update(o)
    flow = cty.get("flow") or {}
    return sum(float((flow.get(g) or [0, 0])[0] or 0) for g in outs)


def _short_inputs(cty, kind, has_sea):
    spec = ec.INDUSTRIES.get(kind) or {}
    stock = cty.get("stock") or {}
    cap = ec.industry_cap(kind, has_sea)
    short = []
    for ins, _o in spec.get("recipes") or ():
        for g, per in sorted(ins.items()):
            if float(stock.get(g, 0) or 0) < 0.5 * cap * float(per) and g not in short:
                short.append(g)
    return short


_STINT = (
    (0.85, ("worked its full stint last week", "was kept busy all last week")),
    (0.35, ("worked about half its stint last week", "ran only part of last week")),
    (0.01, ("hardly worked last week", "did little work last week")),
    (-1.0, ("stood idle last week", "made nothing last week")),
)


def _master_lines(conn, st, cid, names):
    lines = []
    for cty_id, cty in sorted((st.get("counties") or {}).items()):
        for ind in cty.get("industries") or []:
            kind = ind.get("kind")
            if kind not in ec.INDUSTRIES:
                continue
            if int(ind.get("level") or 0) <= 0:
                continue   # an unbuilt site is not a works the master keeps (scarcity v2.4, F05)
            spec = ec.INDUSTRIES[kind]
            has_sea = bool(cty.get("has_sea"))
            where = names.get(ind.get("settlement_id") or "", "")
            works = str(spec.get("name") or kind).lower()
            if ind.get("master_cid") == cid and not ind.get("vacant_since"):
                cap = _kind_cap(cty, kind, has_sea)
                made = _made_last_week(cty, kind)
                ratio = (made / cap) if cap else 0.0
                stint = next(p for th, p in _STINT if ratio >= th)
                at = f" at {where}" if where else ""
                lines.append(f"You are master of the {works}{at}. It "
                             f"{_pick(stint, f'{cid}|stint')}.")
                short = _short_inputs(cty, kind, has_sea)
                if short:
                    lines.append(f"The {works} is short of {_goods_list(short[:2])}; "
                                 "without them it cannot work.")
                if kind == "bakery" and _in_force(st, cty_id, "assize"):
                    lines.append("The lord's assize holds the price of bread below what flour now "
                                 "costs you, so you bake less and lose on every batch.")
                return lines
            succ = (st.get("succession") or {}).get(ind.get("id") or "") or {}
            if ind.get("vacant_since") and succ.get("cid") == cid:
                lines.append(f"Your master is gone and the {works} has stood cold since; "
                             "it falls to you to take it on.")
                return lines
    return lines


def _merchant_lines(conn, st, fin_state, cid, journeys):
    home = next((sid for sid, roster in sorted((st.get("merchants") or {}).items())
                 if cid in (roster or [])), None)
    if not home:
        return []
    names = _names(conn, [home])
    lines = [f"You are a merchant of {names.get(home, 'this town')}: you carry goods "
             "by wain between the market towns and live by the difference in price."]
    riding = next((j for j in journeys
                   if j.get("char_id") == cid and str(j.get("kind", "")).startswith("merchant_")), None)
    if riding and riding.get("kind") == "merchant_run":
        cargo = riding.get("cargo") or {}
        if cargo.get("good") in ec.GOODS:
            lines.append(f"You are carrying {ec.good_name(cargo['good'])} to market.")
    log = [e for e in (fin_state.get("train_log") or [])
           if isinstance(e, dict) and cid in {str(v) for v in e.values() if isinstance(v, str)}]
    if log:
        last = log[-1]
        good = last.get("good")
        if good in ec.GOODS:
            taken = "rob" in str(last.get("event") or last.get("kind") or last.get("outcome") or "")
            lines.append(f"Your last run carried {ec.good_name(good)}; "
                         + ("outlaws took it on the road." if taken else "it came safe to market."))
    return lines


def _in_force(st, county_id, name):
    """An order of the lord (econ_state.edicts) still in force today."""
    try:
        return int(((st.get("edicts") or {}).get(county_id) or {}).get(name) or 0) > int(st.get("last_day") or 0)
    except Exception:
        return False


def _run_of(journeys, cid, kinds):
    return next((j for j in journeys
                 if j.get("char_id") == cid and str(j.get("kind", "")) in kinds), None)


def _carter_lines(conn, st, cid, journeys):
    """The lord's carter (econ_state.carts, wave 2): whose wain he drives, what
    it carries now, and how his last run went."""
    cart = next((c for _k, c in sorted((st.get("carts") or {}).items())
                 if isinstance(c, dict) and c.get("carter") == cid), None)
    if not cart:
        return []
    lord = _names(conn, [cart.get("owner_cid") or ""], "Character").get(cart.get("owner_cid") or "", "")
    whose = f"{lord}'s" if lord else "the lord's"
    lines = [f"You are the carter of {whose} wain: you haul goods between his barn, his counties "
             "and the markets wherever his steward sends you."]
    run = _run_of(journeys, cid, ("merchant_run",))
    cargo = (run or {}).get("cargo") or {}
    if run and cargo.get("good") in ec.GOODS:
        lines.append(f"You are on the road now with {ec.good_name(cargo['good'])} aboard.")
    elif _run_of(journeys, cid, ("merchant_return",)):
        lines.append("You are on your way home with the wain empty.")
    last = cart.get("last") or {}
    if last.get("good") in ec.GOODS:
        lost = "rob" in str(last.get("outcome") or "")
        lines.append(f"Your last load was {ec.good_name(last['good'])}; "
                     + ("outlaws took it on the road." if lost else "it came through safe."))
    return lines


_OUTLANDS = ("Flanders", "Norway", "Gascony")


def _shipmaster_lines(conn, st, cid, journeys):
    """A cog's master (wave 3): a merchant master of a home port, a master from
    over the sea, or the master of the lord's own cog."""
    own = next((c for _k, c in sorted((st.get("cogs") or {}).items())
                if isinstance(c, dict) and c.get("master") == cid), None)
    home, outland = None, False
    for sid, rec in sorted((st.get("ship_masters") or {}).items()):
        if isinstance(rec, dict):
            if cid in (rec.get("merchant") or []):
                home = sid
            elif rec.get("outland") == cid:
                home, outland = sid, True
    if not own and not home:
        return []
    port = (own or {}).get("port") or home or ""
    pname = _names(conn, [port]).get(port, "this port")
    if own:
        lines = [f"You are master of the lord's own cog out of {pname}; his steward decides what you "
                 "carry and where."]
    elif outland:
        land = _pick(_OUTLANDS, f"outland|{cid}")
        lines = [f"You are a shipmaster from {land}, trading at {pname}: you bring wine, furs and "
                 "spices from over the sea and carry home wool, salt and grain."]
    else:
        lines = [f"You are master of a merchant cog out of {pname}: you carry cargo by sea between "
                 "the ports and live by the difference in price."]
    run = _run_of(journeys, cid, ("cog_run",))
    cargo = (run or {}).get("cargo") or {}
    if run and cargo.get("good") in ec.GOODS:
        lines.append(f"You are at sea now with {ec.good_name(cargo['good'])} in the hold.")
    elif _run_of(journeys, cid, ("cog_return",)):
        lines.append("You are sailing home.")
    return lines


def _harbour_lines(conn, st, county_id, d):
    """The harbourmaster and the dockmaster (wave 3): what cogs came in lately,
    a wreck on this coast awaiting the lord's word, and a closed harbour."""
    lines = []
    came = [e for e in (st.get("cog_log") or [])
            if isinstance(e, dict) and e.get("port_county") == county_id]
    if came:
        recent = [e for e in came if d.toordinal() - int(e.get("day") or 0) <= 14]
        lines.append(f"{len(recent)} cog{'s' if len(recent) != 1 else ''} put in here in the last fortnight."
                     if recent else "No cog has put in here for some weeks.")
    wreck = next((w for _k, w in sorted((st.get("wrecks") or {}).items())
                  if isinstance(w, dict) and w.get("county") == county_id and w.get("status") == "open"), None)
    if wreck:
        goods = sorted(g for g in (wreck.get("goods") or {}) if g in ec.GOODS)
        lines.append("A cog went down off this coast"
                     + (f" with {_goods_list(goods[:2])} aboard" if goods else "")
                     + "; what washed up waits on the lord's word.")
    if county_id in (st.get("blockade") or []):
        lines.append("The harbour is closed by the war; nothing sails.")
    return lines


def _warden_lines(conn, st, fin_state, county_id, journeys, d):
    cty = (st.get("counties") or {}).get(county_id)
    if not cty:
        return []
    lines = []
    dear, cheap = _market_words(cty)
    if dear or cheap:
        part = []
        if dear:
            part.append(f"{_goods_list(dear[:3])} fetch a high price")
        if cheap:
            part.append(f"{_goods_list(cheap[:2])} go cheap")
        lines.append("You keep the market. This week " + ", and ".join(part) + ".")
    came = [e for e in (fin_state.get("train_log") or [])
            if isinstance(e, dict) and county_id in {str(v) for v in e.values() if isinstance(v, str)}
            and "arriv" in str(e.get("event") or e.get("kind") or e.get("outcome") or "")]
    if came and came[-1].get("good") in ec.GOODS:
        lines.append(f"A train of {ec.good_name(came[-1]['good'])} came in lately.")
    away = {j.get("char_id") for j in journeys if str(j.get("kind", "")).startswith("merchant_")}
    towns = {i.get("settlement_id") for i in (cty.get("industries") or []) if i.get("settlement_id")}
    local = []
    for sid, cids in sorted((st.get("merchants") or {}).items()):
        if sid in towns:
            local.extend(cids or [])
    names = _names(conn, local, "Character")
    local = [c for c in local if c in names]
    if local:
        home = [names[c] for c in local if c not in away]
        road = [names[c] for c in local if c in away]
        if home:
            lines.append("Merchants of the town at home: " + ", ".join(home[:3]) + ".")
        if road:
            lines.append("Merchants of the town on the road: " + ", ".join(road[:3]) + ".")
    return lines


def trade_lines(conn, npc_cid, st=None):
    """<= 4 lines about the soul's own trade, or []."""
    try:
        from db import econ
        st = st if st is not None else econ.load(conn)
        if not st.get("counties"):
            return []
        roles = {r.lower() for r in _roles(conn, npc_cid)}
        ids = [i.get("settlement_id") for c in (st.get("counties") or {}).values()
               for i in (c.get("industries") or []) if i.get("master_cid") == npc_cid]
        lines = _master_lines(conn, st, npc_cid, _names(conn, ids))
        if lines:
            return lines[:3]
        # waves 2-5: the lord's carter, a cog's master, the harbour's officers
        on_wain = any(isinstance(c, dict) and c.get("carter") == npc_cid
                      for c in (st.get("carts") or {}).values())
        on_cog = any(isinstance(c, dict) and c.get("master") == npc_cid
                     for c in (st.get("cogs") or {}).values()) or any(
            isinstance(r, dict) and (npc_cid in (r.get("merchant") or []) or r.get("outland") == npc_cid)
            for r in (st.get("ship_masters") or {}).values())
        if on_wain or on_cog:
            jr = _rows(conn, "MATCH (g:GameState) RETURN g.journeys")
            try:
                journeys = json.loads(jr[0][0]) if jr and jr[0][0] else []
            except Exception:
                journeys = []
            lines = _carter_lines(conn, st, npc_cid, journeys) or _shipmaster_lines(conn, st, npc_cid, journeys)
            if lines:
                return lines[:3]
        if roles & {"harbormaster", "harbourmaster", "dockmaster"}:
            cty = county_of(conn, npc_cid)
            return _harbour_lines(conn, st, cty, _today(conn))[:3] if cty else []
        if "merchant" in roles or "market warden" in roles:
            from db import finance_engine as fe
            fin = fe._load_state(conn)
            jr = _rows(conn, "MATCH (g:GameState) RETURN g.journeys")
            try:
                journeys = json.loads(jr[0][0]) if jr and jr[0][0] else []
            except Exception:
                journeys = []
            if "merchant" in roles:
                return _merchant_lines(conn, st, fin, npc_cid, journeys)[:3]
            cty = county_of(conn, npc_cid)
            return _warden_lines(conn, st, fin, cty, journeys, _today(conn))[:4] if cty else []
        return []
    except Exception:
        return []


# --- the lord's officers: the stores -------------------------------------------

_BARN = ((1200, "well stocked"), (500, "adequate"), (150, "running low"), (1, "nearly bare"), (0, "empty"))
_FOCUS = {
    "accounts": "The lord has set you to mind the accounts and the render before all else.",
    "stores": "The lord has set you to keep the barns full before all else, even at the cost of coin.",
    "trade": "The lord has set you to work the trade before all else; the render gets less of your eye.",
}


def _barn_count(conn, st, seat, pd):
    """' It feeds N mouths, about D days of food; it holds a, b and c.' -- the
    steward's own count of the barn (12-02: he reasoned about the works from a
    single word). '' when the barn's mouths are unread."""
    try:
        from db import castellans, finance_engine as fe
        pid = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
        if not pid:
            return ""
        barns, _top = castellans.player_barns(conn, fe._load_state(conn), pid[0][0])
        heads = next((int(b.get("heads") or 0) for b in barns if b.get("fort") == seat), 0)
        bag = (st.get("barns") or {}).get(seat) or {}
        held = [g for g, u in sorted(bag.items(), key=lambda kv: -float(kv[1] or 0))
                if g in ec.GOODS and float(u or 0) >= 1.0][:4]
        out = ""
        if heads > 0:
            out = f" It feeds {heads} mouths: about {int(pd) // heads} days of food."
        if held:
            out += f" It holds {_goods_list(held)}."
        return out
    except Exception:
        return ""


def stores_lines(conn, npc_cid, st=None):
    """<= 5 lines for the player's steward or chancellor standing in the lord's
    own county, or []."""
    try:
        roles = {r.strip().lower().replace(" ", "_") for r in _roles(conn, npc_cid)}
        store_man = bool(roles & STORE_OFFICERS)
        ledger_man = bool(roles & LEDGER_OFFICERS)
        if not (store_man or ledger_man):
            return []
        row = _rows(conn,
                    "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->"
                    "(c:LocationNode {type: 'County'}) WHERE 'Player' IN p.roles "
                    "RETURN t.id, c.id ORDER BY t.id")
        if not row:
            return []
        here = county_of(conn, npc_cid)
        mine = {r[1]: r[0] for r in row}
        if here not in mine:
            return []
        from db import econ
        st = st if st is not None else econ.load(conn)
        cty = (st.get("counties") or {}).get(here)
        if not cty:
            return []
        d = _today(conn)
        lines = []
        band = cty.get("band") or ec.BAND_ENOUGH
        lines.append(f"The county's stores: {_pick(_BAND.get(band, _BAND[ec.BAND_ENOUGH]), f'{here}|officer|{d.toordinal() // 7}')}; "
                     f"{_harvest_phrase(d)}.")
        short = econ.wanted_goods(st, here)
        if short:
            lines.append(f"The county is short of {_goods_list(short[:3])}.")
        if store_man:
            from db import finance_engine as fe
            seat = fe._seat_fort(conn, mine[here])
            if seat:
                pd = econ.barn_food_pd(st, seat)
                word = next(w for th, w in _BARN if pd >= th)
                lines.append(f"The lord's own barn is {word}.{_barn_count(conn, st, seat, pd)}")
            try:
                from db import finance_policy as pol
                fin = fe._load_state(conn)
                tops = [r[0] for r in row]
                pol_now = {}
                for tid in tops:
                    pol_now = pol.policy_of(fin, tid) or pol_now
                focus = str(pol_now.get("focus") or "")
                if focus in _FOCUS:
                    line = _FOCUS[focus]
                    good = str(pol_now.get("trade_good") or "")
                    if focus == "trade" and good in ec.GOODS:
                        line += f" The lord wants {ec.good_name(good)} dealt in above all."
                    lines.append(line)
            except Exception:
                pass
            # waves 2-3: the wains and the cog the steward routes for the lord,
            # owned by ANY title he holds (a duke's carts ride under his duchy)
            held = {r[0] for r in _rows(
                conn, "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                      "WHERE 'Player' IN p.roles RETURN t.id ORDER BY t.id")}
            wains = [c for _k, c in sorted((st.get("carts") or {}).items())
                     if isinstance(c, dict) and c.get("owner_title") in held]
            cogs = [c for _k, c in sorted((st.get("cogs") or {}).items())
                    if isinstance(c, dict) and c.get("owner_title") in held]
            bits = []
            if wains:
                out_n = sum(1 for c in wains if c.get("trip"))
                bits.append(f"the lord's {len(wains)} wain{'s' if len(wains) != 1 else ''}, "
                            f"{out_n} of them on the road now")
            if cogs:
                bits.append("his cog, " + ("at sea" if any(c.get("trip") for c in cogs) else "at the quay"))
            if bits:
                lines.append("You send out " + " and ".join(bits) + ".")
        # five: the stores, the shortfall, the barn, the first care, the wains
        return lines[:5]
    except Exception:
        return []
