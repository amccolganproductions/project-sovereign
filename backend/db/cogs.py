"""cogs — merchant cogs, outland cogs, and the lord's own cog (Wave 2 B2).

Sails on `db/sea_lanes.py` itineraries (`by_sea: True`, kinds `"cog_run"` and
`"cog_return"`). All economy state lives in `GameState.econ_state` (`cogs`,
`ship_masters`, `wrecks`, `cog_log`, `blockade`) and is mutated in memory when
passed in by the weekly/daily caller. Old worlds with < 2 ports are a quiet
no-op.
"""
import datetime
import json
import math
import sys
import zlib

from db import econ, econ_catalog as ec, finance_model as fm, graft, placeholder_generator as pg, purse, sea_lanes, tolls
from db.travel_model import eta_wall_minutes

KIND = "cog_run"
RETURN_KIND = "cog_return"
COG_KINDS = frozenset({KIND, RETURN_KIND})

COG_DEPART_MINUTE = 7 * 60          # 07:00 set sail
COG_COST_D = 6500           # = finance_works.WORKS['cog']['cost_d'] (scarcity v2.4; the work is the price)
COG_UPKEEP_D = 40
COG_CAP = 3
DUES_DIVISOR = 12
# Balance of trade (user, 2026-10-27, D5): domestic cogs move coin between on-map purses — a
# merchant shipmaster BUYS his cargo from the origin county's folk out of his own purse and the
# destination's folk buy it from him, each county's Count taking his customs out of the price
# (v2.19 B: the market belongs to its folk; dues and stakes never mint). On a foreign cog,
# luxuries bought by the port's folk take coin off the map, and real surplus goods sold abroad
# (above the county's target and food need) bring foreign silver in at catalog base price; only
# real goods leaving the map (and a new shipmaster's one-time working stake) add coin.
SHIPMASTER_STAKE_D = 2400       # a merchant shipmaster's working stake when first seated at a port. TUNE.
SHIPMASTER_RUIN_D = 200         # a shipmaster at home holding less is ruined and leaves the port's roster
COG_SALE_KEEP_D = 240           # a merchant buying a lord's cog keeps a pound back (comb f12)
COG_LOG_KEEP = 40
TIDINGS_KEEP = 6
LOG_KEEP = 40

TOWN_MASTER_CAP = 2
CITY_MASTER_CAP = 3

# Scarcity v2.10 point 3 - a foreign ship fills a MAP-WIDE shortage. A good is scarce across the
# whole map when the MEDIAN county holds its stored price multiplier at this or above (2.5x is a
# stock under about a fifth of target in more than half the counties - never a local dearth).
LIFELINE_MEDIAN_MULT = 2.5
LIFELINE_PRICE_MULT = 2.5       # the foreign ship sells it at this x the catalog base price
LIFELINE_LOTS = 8               # lots of the scarce good one outland cog carries (tuning 2: was 4)
LIFELINE_PER_MONTH = 10         # such cargoes a month, whole map: a lifeline, not a substitute
                                # (tuning 2, was 3: the untapped map held no salt, cloth or tools)
LIFELINE_ROT_MAX = 0.05         # goods that rot this fast a week do not keep a voyage
# The steward asks first (scarcity v2.12, user 10-24): a cargo bound for a PLAYER's county is held as
# an offer, not charged. It stands this many days; refused or lapsed, the cog sails on to the next
# needy port that is not the lord's. NPC counties keep the automatic purchase.
LIFELINE_OFFER_DAYS = 5
# Economy round 2 (S3/R1): a good steward haggles the foreign ship up on what it BUYS from the port -
# new coin from outside the map for real goods (cogs credit folk_d and foreign_in_d with the same sum),
# never a transfer from the county's own folk. x (1 + HAGGLE * eff/20); no steward = 0 = base price.
HAGGLE = 0.10
LIFELINE_OFFER_KEEP_DAYS = 30   # a settled offer is remembered this long (the book's record), then dropped

# Scarcity tuning 2 (10-25 s2 sim: 197 shipmasters drowned in five years - a ten-day winter voyage
# at 4% a day lost a third of the cogs): an eighth of the old odds, so a winter voyage is a ~5%
# hazard, a summer one well under 1%.
STORM_PROB_WINTER = 0.005
STORM_PROB_SHOULDER = 0.0025
STORM_PROB_CALM = 0.0006
PIRATE_PROB = 0.03

_TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}


def _mt():
    """db.merchant_travel, imported late (it is the shared home of the trade-pays-its-way
    primitives: settle_goods, pay_origin, return_unsold, buying_power, note_trade)."""
    from db import merchant_travel as mt
    return mt


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _loads(raw):
    if not raw:
        return {}
    try:
        v = json.loads(raw) if isinstance(raw, str) else raw
        return v if isinstance(v, dict) else {}
    except (TypeError, ValueError):
        return {}


def _ensure_fin(state):
    if not isinstance(state, dict):
        state = {}
    state.setdefault("train_log", [])
    state.setdefault("train_dues", [])
    state.setdefault("tidings", [])
    return state


def _load_fin_state(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.finance_state")
    return _ensure_fin(_loads(row[0] if row else None))


def _save_fin_state(conn, state):
    conn.execute("MATCH (g:GameState) SET g.finance_state = $s",
                 {"s": json.dumps(state)})


def _active_fin_state(conn, state=None):
    if isinstance(state, dict):
        return _ensure_fin(state), False, None
    try:
        f = sys._getframe(1)
        for _ in range(8):
            if f is None:
                break
            if f.f_code.co_name in ("daily_step", "daily", "daily_pass", "weekly", "_run_month"):
                cand = f.f_locals.get("fin_state") if isinstance(f.f_locals.get("fin_state"), dict) else f.f_locals.get("state")
                d_ord = f.f_locals.get("day_ord") or f.f_locals.get("d_ord")
                if isinstance(cand, dict):
                    return _ensure_fin(cand), False, (int(d_ord) if d_ord is not None else None)
            f = f.f_back
    except Exception:
        pass
    st = _load_fin_state(conn)
    return st, True, None


def _active_econ(conn, econ_st=None):
    if isinstance(econ_st, dict):
        if not int(econ_st.get("seeded_day") or 0) or not econ_st.get("counties"):
            econ.ensure_seeded(conn, econ_st)
        econ._fill_defaults(econ_st)
        return econ_st, False
    try:
        f = sys._getframe(1)
        for _ in range(10):
            if f is None:
                break
            if f.f_code.co_name in ("daily_pass", "weekly", "daily", "_run_month", "daily_step"):
                cand = f.f_locals.get("econ_st") if isinstance(f.f_locals.get("econ_st"), dict) else f.f_locals.get("econ")
                if isinstance(cand, dict) and "counties" in cand:
                    if not int(cand.get("seeded_day") or 0) or not cand.get("counties"):
                        econ.ensure_seeded(conn, cand)
                    econ._fill_defaults(cand)
                    return cand, False
            f = f.f_back
    except Exception:
        pass
    st = econ.load(conn)
    if not int(st.get("seeded_day") or 0) or not st.get("counties"):
        econ.ensure_seeded(conn, st)
        econ.save(conn, st)
    return st, True


def _clock(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(d, "date"):
        d = d.date()
    return d.toordinal(), int((row[1] if row else 0) or 0)


def _journeys(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.journeys, '')")
    try:
        out = json.loads(row[0]) if row and row[0] else []
    except (TypeError, ValueError):
        return []
    return out if isinstance(out, list) else []


def _save_journeys(conn, journeys):
    conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                 {"j": json.dumps(journeys)})


def _tell(state, text):
    if not text or not isinstance(state, dict):
        return
    t = state.setdefault("tidings", [])
    s = str(text)
    if not t or t[-1] != s:
        t.append(s)
    del t[:-TIDINGS_KEEP]


def _cargo_map(*lots):
    """{good: units} of everything aboard, the dicts summed, zeros left out (the cog_log's `goods`;
    `good`/`units` stay beside it for old readers)."""
    out = {}
    for d in lots:
        for g, u in (d or {}).items():
            try:
                f = float(u or 0.0)
            except (TypeError, ValueError):
                continue
            if f > 0:
                out[g] = round(out.get(g, 0.0) + f, 2)
    return dict(sorted(out.items()))


def _log_cog(econ_st, entry):
    lg = econ_st.setdefault("cog_log", [])
    lg.append(entry)
    del lg[:-COG_LOG_KEEP]


def _good_word(good):
    # econ_catalog.GOODS values are tuples (name, base, food, rot, class)
    return str(ec.good_name(good) if good in ec.GOODS else good).lower()


def _live_locations():
    try:
        import mainref
        M = mainref.live_main()
        locs = getattr(M, "character_locations", None) if M is not None else None
        return locs if isinstance(locs, dict) else None
    except Exception:
        return None


def _set_live_loc(cid, loc_id):
    if not cid or not loc_id:
        return
    locs = _live_locations()
    if locs is not None:
        locs[cid] = loc_id
    try:
        import tick_engine
        tlocs = tick_engine._get_locations()
        if isinstance(tlocs, dict):
            tlocs[cid] = loc_id
    except Exception:
        pass


def _is_sea_node(conn, loc_id):
    if not loc_id:
        return False
    try:
        w = sea_lanes._world(conn)
        if loc_id in (w.get("seas") or {}):
            return True
    except Exception:
        pass
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type ORDER BY l.id LIMIT 1",
               {"id": loc_id})
    return bool(row and row[0] == "Sea")


def _move_char_to(conn, cid, loc_id):
    """Place `cid` LOCATED_IN `loc_id`, refusing ever to place a soul in a Sea node."""
    if not cid or not loc_id:
        return
    if _is_sea_node(conn, loc_id):
        return
    _set_live_loc(cid, loc_id)
    try:
        cur = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                         "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
        if cur and cur[0] == loc_id:
            return
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                     {"id": cid})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": loc_id})
    except Exception:
        pass


def _is_prisoner(conn, cid):
    if not cid:
        return False
    try:
        return bool(_one(
            conn, "MATCH (c:Character {id: $id})-[:PRISONER_OF]->(:TitleNode) "
                  "RETURN c.id ORDER BY c.id LIMIT 1", {"id": cid}))
    except Exception:
        return False


def _char_status(conn, cid, today_ord=None):
    """Return `(alive, available, name)` for `cid`."""
    if not cid:
        return False, False, ""
    if today_ord is None:
        today_ord = _clock(conn)[0]
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN c.name, coalesce(c.is_dead, false), "
        "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false) "
        "ORDER BY c.id LIMIT 1",
        {"id": cid},
    )
    if not row:
        return False, False, ""
    alive = not bool(row[1])
    if not alive:
        return False, False, str(row[0] or "Shipmaster")
    avail = (
        int(row[2] or 0) <= int(today_ord)
        and not bool(row[3])
        and not _is_prisoner(conn, cid)
    )
    return True, avail, str(row[0] or "Shipmaster")


def _home_target(conn, cid, port_sid):
    from db import workplace
    return workplace.home_loc_of(conn, cid, fallback_sid=port_sid or "")


def _seat_shipmaster_home(conn, cid, port_sid, key=""):
    from db import workplace
    house_id, _ = workplace.pick_residential_house(
        conn, port_sid, prefer_empty=False, seed_key=key or f"ship|{cid}"
    )
    home_loc = house_id or port_sid
    workplace.anchor_home(conn, cid, home_loc, assign_bed=bool(house_id))
    wp = workplace.find_workplace_in(conn, port_sid, ("Docks",)) or port_sid
    workplace.set_workplace(conn, cid, wp, role="Shipmaster")
    _set_live_loc(cid, home_loc)
    return home_loc


def _mint_shipmaster(conn, port_sid, key):
    _, cur_date = econ.world_date(conn)
    cid = pg.mint_master(conn, port_sid, "Shipmaster", key, current_date=cur_date)
    try:
        from db import temperament
        temperament.roll_for(conn, cid, temperament.age_of(conn, cid))
    except Exception:
        pass
    _seat_shipmaster_home(conn, cid, port_sid, key)
    _alive, _avail, name = _char_status(conn, cid)
    return cid, (name or "Shipmaster")


def _port_master_entry(econ_st, port_sid):
    sm = econ_st.setdefault("ship_masters", {})
    ent = sm.get(port_sid)
    if isinstance(ent, list):
        ent = {"merchant": list(ent), "outland": ""}
        sm[port_sid] = ent
    elif not isinstance(ent, dict):
        ent = {"merchant": [], "outland": ""}
        sm[port_sid] = ent
    else:
        if not isinstance(ent.get("merchant"), list):
            ent["merchant"] = []
        if not isinstance(ent.get("outland"), str):
            ent["outland"] = str(ent.get("outland") or "")
    return ent


def _away_cids(conn, extra=None):
    from db import journey_runtime
    all_js = _journeys(conn)
    away = set(extra or ()) | journey_runtime.travelling_cids(all_js) | {
        str(j.get("char_id") or "") for j in all_js if j.get("char_id")
    }
    return away


def ensure_merchant_master(conn, econ_st, port_sid, away_cids=None, day_ord=None, min_gold=0):
    """Return `(cid, name)` of an available living merchant Shipmaster at `port_sid` whose purse
    holds at least `min_gold` (he buys his cargo himself). `day_ord` is the SIMULATED day (the
    weekly step's), never the live clock: a catch-up runs its weeks with the clock already at the
    end, and judging who is sick or wounded by that date picked other masters than a daily run did
    (probe_finances' daily == jump). A master at home holding under SHIPMASTER_RUIN_D is ruined and
    leaves the roster for good; a master first seated is given his working stake (once)."""
    if not port_sid:
        return None, None
    ports_map = sea_lanes.ports(conn)
    pinfo = ports_map.get(port_sid) or {}
    cap = CITY_MASTER_CAP if pinfo.get("rank") == "City" else TOWN_MASTER_CAP
    ent = _port_master_entry(econ_st, port_sid)
    away = _away_cids(conn, away_cids)
    today_ord = int(day_ord) if day_ord is not None else _clock(conn)[0]
    retired = econ_st.setdefault("shipmasters_retired", [])
    staked = econ_st.setdefault("shipmasters_staked", [])

    def _stake(cid):
        if cid in staked:
            return
        staked.append(cid)
        bal = purse.balance(conn, (purse.CHAR, cid))
        if bal < SHIPMASTER_STAKE_D:
            purse.transfer(conn, None, (purse.CHAR, cid), SHIPMASTER_STAKE_D - bal, "shipmaster_stake")

    alive_list = []
    avail_list = []
    names = {}
    for cid in list(ent.get("merchant") or []):
        if not cid or cid in alive_list:
            continue
        alive, avail, name = _char_status(conn, cid, today_ord)
        if alive:
            if cid in staked and cid not in away and purse.balance(conn, (purse.CHAR, cid)) < SHIPMASTER_RUIN_D:
                if cid not in retired:
                    retired.append(cid)       # ruined: off the sea, the slot is freed
                continue
            alive_list.append(cid)
            names[cid] = name
            if avail:
                avail_list.append(cid)
    ent["merchant"] = alive_list

    for cid in avail_list:
        if cid not in away:
            _stake(cid)
            if purse.balance(conn, (purse.CHAR, cid)) >= int(min_gold or 0):
                _move_char_to(conn, cid, _home_target(conn, cid, port_sid))
                return cid, names[cid]

    if len(alive_list) >= cap:
        return None, None

    for slot in range(cap + 16 + len(retired)):
        key = f"shipmaster|{port_sid}|{slot}"
        cand_id = f"ch_{zlib.crc32(f'master|{port_sid}|Shipmaster|{key}'.encode()):08x}"
        if cand_id in alive_list or cand_id in away or cand_id in retired:
            continue
        cid, name = _mint_shipmaster(conn, port_sid, key)
        alive, avail, name = _char_status(conn, cid, today_ord)
        if alive and avail:
            alive_list.append(cid)
            ent["merchant"] = alive_list
            _stake(cid)
            if purse.balance(conn, (purse.CHAR, cid)) < int(min_gold or 0):
                return None, None
            return cid, name
    return None, None


def ensure_outland_master(conn, econ_st, port_sid, away_cids=None, day_ord=None):
    """Return `(cid, name)` of the single outland Shipmaster for `port_sid`
    (`day_ord`: the simulated day, as ensure_merchant_master)."""
    if not port_sid:
        return None, None
    ent = _port_master_entry(econ_st, port_sid)
    away = _away_cids(conn, away_cids)
    today_ord = int(day_ord) if day_ord is not None else _clock(conn)[0]
    cur = str(ent.get("outland") or "")
    if cur:
        alive, avail, name = _char_status(conn, cur, today_ord)
        if alive:
            if not avail or cur in away:
                return None, None
            _move_char_to(conn, cur, _home_target(conn, cur, port_sid))
            return cur, name
        ent["outland"] = ""

    for slot in range(16):
        key = f"outland_master|{port_sid}|{slot}"
        cand_id = f"ch_{zlib.crc32(f'master|{port_sid}|Shipmaster|{key}'.encode()):08x}"
        if cand_id in away:
            continue
        cid, name = _mint_shipmaster(conn, port_sid, key)
        alive, avail, name = _char_status(conn, cid, today_ord)
        if alive and avail:
            ent["outland"] = cid
            return cid, name
    return None, None


def _master_greed(conn, cid):
    if not cid:
        return 0
    try:
        from db import temperament
        vals = temperament.values_of(conn, cid) or {}
        return int(vals.get("greed", 0) or 0)
    except Exception:
        return 0


def _dest_corruption(conn, dest_cid):
    """The destination county's live corruption (graft.py), 0 when unknown."""
    if not dest_cid:
        return 0
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": str(dest_cid)})
    return graft.corruption_of(_loads(row[0])) if row else 0


def _evades_customs(conn, j, master_cid, day_ord, dest_cid=""):
    """A greedy shipmaster (`greed >= 20`) may evade customs on arrival by an
    `h01` roll."""
    if isinstance(j, dict):
        if j.get("force_evade_customs") is True:
            return True
        if j.get("force_evade_customs") is False:
            return False
    greed = _master_greed(conn, master_cid)
    corr = _dest_corruption(conn, dest_cid)
    if greed < 20 and corr < graft.CUSTOMS_BOUGHT_AT:
        return False
    evade_p = (min(0.85, 0.35 + max(0, greed - 20) / 100.0) if greed >= 20 else 0.35)
    evade_p = min(0.95, evade_p + graft.customs_extra(corr))
    cog_key = str((j or {}).get("cog_id") or (j or {}).get("trip_id") or "")
    return ec.h01(f"cog_evade|{cog_key}|{int(day_ord)}|{master_cid}") < evade_p


def _county_name(conn, cid):
    if not cid:
        return ""
    try:
        from db import merchant_travel as mt
        return mt.hop_table(conn)["counties"].get(cid) or cid
    except Exception:
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name ORDER BY l.id LIMIT 1",
                   {"id": cid})
        return str(row[0] or cid) if row else cid


def _settlement_name(conn, sid):
    if not sid:
        return ""
    try:
        w = sea_lanes._world(conn)
        s = (w.get("settlements") or {}).get(sid) or (w.get("port_meta") or {}).get(sid)
        if s and s.get("name"):
            return str(s["name"])
    except Exception:
        pass
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name ORDER BY l.id LIMIT 1",
               {"id": sid})
    return str(row[0] or sid) if row else sid


def _is_player_concerned(conn, j, *title_ids):
    try:
        from db import merchant_travel as mt
        return mt._mine(conn, j, *title_ids)
    except Exception:
        return False


def _build_cog_row(trip_id, kind, itin, master_cid, master_name, day_ord,
                   cargo=None, cog_id="", outland=False, port_sid=""):
    row = {
        "v": 2,
        "kind": kind,
        "by_sea": True,
        "public": True,
        "trip_id": str(trip_id),
        "cog_id": str(cog_id or ""),
        "char_id": str(master_cid),
        "char_name": str(master_name or "Shipmaster"),
        "is_player": False,
        "mode": "carriage",
        "from": itin["from"],
        "to": itin["to"],
        "via": None,
        "path": itin["path"],
        "node_path": list(itin.get("node_path") or []),
        "sea_nodes": list(itin.get("sea_nodes") or []),
        "itinerary": itin["legs"],
        "borders": [],
        "tolls": [],
        "leg_counties": list(itin.get("leg_counties") or []),
        "leg_index": 0,
        "minutes_done": 0,
        "minutes_total": int(itin["minutes_total"]),
        "eta_wall_minutes": eta_wall_minutes(itin.get("legs") or [], COG_DEPART_MINUTE),
        "depart_minute": COG_DEPART_MINUTE,
        "state": "riding",
        "delay_min": 0,
        "pending_event": None,
        "resolved": [],
        "provisions": max(7, len(itin["legs"]) + 2),
        "auto": True,
        "party": {
            "leader": str(master_cid),
            "companions": [],
            "knights": [],
            "guards": [],
            "wounded": [],
        },
        "visit": None,
        "stash_rooms": {},
        "last_day": int(day_ord),
        "clock_day": -1,
        "clock_min": 0,
        "cargo": dict(cargo or {}),
    }
    if outland:
        row["outland"] = True
    if port_sid:
        row["port_sid"] = str(port_sid)
    return row


def _build_return_row(conn, j, day_ord, export_goods=None, unsold=None):
    """Build the `cog_return` row for an arrived `cog_run`. `unsold`: goods the destination
    could not pay for, carried home (merchant_travel.return_unsold gives them back on arrival)."""
    master_cid = str(j.get("char_id") or "")
    if not master_cid:
        return None
    alive, _avail, master_name = _char_status(conn, master_cid, day_ord)
    if not alive:
        return None
    cargo = j.get("cargo") or {}
    cog_id = str(cargo.get("cog_id") or j.get("cog_id") or "")
    outland = bool(j.get("outland") or cargo.get("outland"))
    port_sid = str(j.get("port_sid") or cargo.get("port_sid") or j.get("to") or "")
    same_day = (
        int(j.get("clock_day", -1)) == int(day_ord)
        or (int(j.get("last_day", -1)) == int(day_ord) and j.get("fallback_day") != int(day_ord) - 1)
    )

    if outland:
        src_sid = port_sid or str(j.get("to") or "")
        itin = sea_lanes.outland_return(conn, src_sid)
        if itin is None:
            return None
        ret_cargo = {
            "cog_type": "outland",
            "outland": True,
            "port_sid": src_sid,
            "cog_id": cog_id,
            "origin_port": src_sid,
            "dest_port": itin["to"],
            "origin_county": str(cargo.get("dest_county") or ""),
            "dest_county": "",
            "goods": dict(export_goods or {}),
        }
        if export_goods:
            first_good = sorted(export_goods.keys())[0]
            tot_u = round(sum(float(v) for v in export_goods.values()), 2)
            ret_cargo["good"] = first_good
            ret_cargo["units"] = tot_u
            ret_cargo["lots"] = max(1, int(round(tot_u / ec.LOT_UNITS)))
        row = _build_cog_row(
            f"{j['trip_id']}_ret", RETURN_KIND, itin,
            master_cid, j.get("char_name") or master_name, day_ord,
            cargo=ret_cargo, cog_id=cog_id, outland=True, port_sid=src_sid,
        )
        if same_day:
            row["clock_day"] = int(day_ord)
            row["clock_min"] = 1440
        return row

    from_sid = str(j.get("to") or cargo.get("dest_port") or "")
    to_sid = str(j.get("from") or cargo.get("origin_port") or "")
    itin = sea_lanes.itinerary(conn, from_sid, to_sid)
    if itin is None:
        return None
    ret_cargo = {}
    if cog_id:
        ret_cargo["cog_id"] = cog_id
    if cargo.get("cog_type"):
        ret_cargo["cog_type"] = cargo["cog_type"]
    if cargo.get("owner_title"):
        ret_cargo["owner_title"] = cargo["owner_title"]
    if cargo.get("sponsor_cid"):
        ret_cargo["sponsor_cid"] = cargo["sponsor_cid"]
    ret_cargo["origin_port"] = from_sid
    ret_cargo["dest_port"] = to_sid
    if unsold:
        ret_cargo["unsold"] = unsold
    row = _build_cog_row(
        f"{j['trip_id']}_ret", RETURN_KIND, itin,
        master_cid, j.get("char_name") or master_name, day_ord,
        cargo=ret_cargo, cog_id=cog_id, outland=False, port_sid=to_sid,
    )
    if same_day:
        row["clock_day"] = int(day_ord)
        row["clock_min"] = 1440
    return row


# ---------------------------------------------------------------------------
# The lifeline: bought by an NPC county outright, offered to the lord's steward first
# ---------------------------------------------------------------------------

def _lifeline_unit_d(good):
    return max(1, int(round(ec.good_base_d(good) * LIFELINE_PRICE_MULT)))


def _buy_lifeline(conn, econ_st, d_title, d_cid, good, units, key, day_ord, fin_st=None):
    """The county's title buys up to `units` of `good` off the foreign ship at LIFELINE_PRICE_MULT x
    base: whole units it can pay for, the coin LEAVES the map (no recipient: a sink), only what was
    paid for lands. -> (units bought, pence paid); (0.0, 0) when it can pay for none. `key` makes the
    transfer replay-safe. No customs and no shipmaster's margin on it."""
    unit_d = _lifeline_unit_d(good)
    sell = min(float(units), float(purse.balance(conn, (purse.TITLE, d_title)) // unit_d))
    cost = int(round(sell * unit_d))
    if sell < 1.0 or cost <= 0:
        return 0.0, 0
    moved = purse.transfer(conn, (purse.TITLE, d_title), None, cost, "outland_import",
                           key=key, day_ord=day_ord)
    if moved >= cost:
        econ.give(econ_st, d_cid, good, round(sell, 2))
        _mt().note_trade(fin_st, d_title, "in", sell, moved)
        return round(sell, 2), int(moved)
    return 0.0, 0


def _raise_offer(conn, fin_st, j, good, units, d_cid, d_title, d_sid, d_name, day_ord):
    """Hold a lifeline cargo for the lord's steward to put to him (scarcity v2.12): a pending
    offer in finance_state["lifeline_offers"], keyed on the voyage and the good (a replayed
    arrival raises nothing twice), standing LIFELINE_OFFER_DAYS. The steward's word goes to the
    tidings as fixed narration. Returns the offer."""
    offers = fin_st.setdefault("lifeline_offers", {})
    oid = f"lifeline|{j.get('trip_id')}|{good}"
    if oid in offers:
        return offers[oid]
    unit_d = _lifeline_unit_d(good)
    offers[oid] = {"id": oid, "trip_id": str(j.get("trip_id") or ""), "good": good,
                   "units": round(float(units), 2), "unit_d": unit_d, "title_id": d_title,
                   "county_id": d_cid, "county_name": d_name, "port_sid": d_sid,
                   "raised_day": int(day_ord), "expires_day": int(day_ord) + LIFELINE_OFFER_DAYS,
                   "state": "open"}
    _tell(fin_st, f"The steward brings word: a foreign cog at {d_name} offers "
                  f"{int(units)} of {_good_word(good)} at {fm.fmt_lsd(unit_d)} each, and awaits your answer.")
    return offers[oid]


def _holds_title(conn, pid, title_id):
    return bool(pid) and bool(_rows(
        conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id",
        {"p": pid, "t": title_id}))


def _sail_on(conn, econ_st, fin_st, offer, units, day_ord):
    """The cog takes `units` of a refused or lapsed offer to the next needy port of its sea that
    is not the lord's own (his harbours were asked; nobody is asked twice): the dearest of the good
    first, cities on a tie, the first whose title can pay for at least one unit. Bought at once
    (the same sink as any NPC county). -> {"county_id", "units", "paid_d"} or None."""
    good = offer["good"]
    ports_map = sea_lanes.ports(conn)
    comp = (ports_map.get(offer.get("port_sid")) or {}).get("component")
    blockaded = set(econ_st.get("blockade") or ())
    ranked = []
    for sid, info in sorted(ports_map.items()):
        cid = info.get("county")
        if not cid or cid == offer["county_id"] or cid in blockaded or info.get("component") != comp:
            continue
        c = (econ_st.get("counties") or {}).get(cid) or {}
        mult = float((c.get("price") or {}).get(good, 1.0) or 1.0)
        ranked.append((-mult, 0 if info.get("rank") == "City" else 1, sid, cid))
    for _m, _r, _sid, cid in sorted(ranked):
        title = tolls.county_title(conn, cid)
        if not title or _is_player_concerned(conn, {}, title):
            continue
        got, paid = _buy_lifeline(conn, econ_st, title, cid, good, units,
                                  f"{offer['id']}|sail", day_ord, fin_st=fin_st)
        if got > 0:
            return {"county_id": cid, "units": got, "paid_d": paid}
    return None


def _settle_offer(conn, econ_st, fin_st, offer, how, day_ord, units_left=None):
    """Close an offer ('accepted' / 'refused' / 'expired') and send what is left of the cargo on.
    The lord's tiding says where it went. Mutates the offer record."""
    offer["state"], offer["closed_day"] = how, int(day_ord)
    if how == "accepted" and not units_left:
        return None
    left = offer["units"] if units_left is None else units_left
    sail = _sail_on(conn, econ_st, fin_st, offer, left, day_ord)
    name = offer.get("county_name") or offer.get("county_id")
    if sail:
        offer["sailed_to"] = sail["county_id"]
        _tell(fin_st, f"The foreign cog at {name} sails on with its {_good_word(offer['good'])}: "
                      f"{int(sail['units'])} sold at the next port that would buy.")
    else:
        _tell(fin_st, f"The foreign cog at {name} sails on with its {_good_word(offer['good'])}, "
                      "and no port would take it.")
    return sail


def _expire_offers(conn, fin_state, day_ord, econ_arg=None):
    """Daily: an offer whose days have run out lapses (the cog sails on); settled offers older than
    LIFELINE_OFFER_KEEP_DAYS are dropped. Replay-safe: a settled offer is never settled again."""
    fin_st, own_fin, _ = _active_fin_state(conn, fin_state)
    offers = fin_st.get("lifeline_offers")
    if not isinstance(offers, dict) or not offers:
        return
    due = [oid for oid, o in sorted(offers.items())
           if o.get("state") == "open" and int(o.get("expires_day") or 0) < int(day_ord)]
    old = [oid for oid, o in sorted(offers.items())
           if o.get("state") != "open"
           and int(day_ord) - int(o.get("closed_day") or 0) > LIFELINE_OFFER_KEEP_DAYS]
    if not due and not old:
        return
    econ_st, own_econ = _active_econ(conn, econ_arg)
    for oid in due:
        _settle_offer(conn, econ_st, fin_st, offers[oid], "expired", day_ord)
    for oid in old:
        offers.pop(oid, None)
    if own_econ and due:
        econ.save(conn, econ_st)
    if own_fin:
        _save_fin_state(conn, fin_st)


def offers_view(conn, fin_state, title_id):
    """The steward's open offers for one title, for the Economy book: [{"id", "good", "name",
    "units", "unit_d", "total_d", "afford_units", "pay_d", "county_id", "county_name",
    "raised_day", "expires_day", "days_left"}]. `afford_units`/`pay_d` = what the title's chest
    could pay for now (an accept buys no more than that)."""
    offers = (fin_state or {}).get("lifeline_offers") if isinstance(fin_state, dict) else None
    if not offers:
        return []
    today = _clock(conn)[0]
    out = []
    for oid, o in sorted(offers.items()):
        if o.get("state") != "open" or o.get("title_id") != title_id:
            continue
        afford = int(purse.balance(conn, (purse.TITLE, title_id)) // int(o["unit_d"]))
        n = min(int(o["units"]), afford)
        out.append({"id": oid, "good": o["good"], "name": ec.good_name(o["good"]),
                    "units": o["units"], "unit_d": int(o["unit_d"]),
                    "total_d": int(round(o["units"] * o["unit_d"])),
                    "afford_units": n, "pay_d": n * int(o["unit_d"]),
                    "county_id": o["county_id"], "county_name": o.get("county_name") or "",
                    "raised_day": int(o["raised_day"]), "expires_day": int(o["expires_day"]),
                    "days_left": max(0, int(o["expires_day"]) - int(today))})
    return out


def _lifeline_offer(conn, pid, offer_id):
    """(fin_state, offer) for a lord's answer, or (None, error envelope)."""
    fin_st = _load_fin_state(conn)
    o = (fin_st.get("lifeline_offers") or {}).get(offer_id)
    if not o:
        return None, {"ok": False, "reason": "no_such_offer"}
    if not _holds_title(conn, pid, o.get("title_id")):
        return None, {"ok": False, "reason": "not_yours"}
    if o.get("state") != "open":
        return None, {"ok": False, "reason": "settled", "state": o.get("state")}
    return fin_st, o


def accept_lifeline(conn, pid, offer_id):
    """The lord says yes (POST /api/finance/lifeline/accept): the county's title pays for the whole
    units its chest can bear (the coin LEAVES the map) and they land in the county's store. An offer
    already past its days is settled as lapsed (the cog has sailed on). A chest that cannot pay for
    one unit leaves the offer open (he may find coin, or refuse). Units he cannot pay for sail on.
    -> {ok, bought, paid_d, sailed} | {ok: False, reason}"""
    fin_st, o = _lifeline_offer(conn, pid, offer_id)
    if fin_st is None:
        return o
    day_ord = _clock(conn)[0]
    econ_st, _own = _active_econ(conn)
    if int(o["expires_day"]) < day_ord:
        _settle_offer(conn, econ_st, fin_st, o, "expired", day_ord)
        econ.save(conn, econ_st)
        _save_fin_state(conn, fin_st)
        return {"ok": False, "reason": "lapsed"}
    got, paid = _buy_lifeline(conn, econ_st, o["title_id"], o["county_id"], o["good"],
                              o["units"], o["id"], day_ord, fin_st=fin_st)
    if got <= 0:
        return {"ok": False, "reason": "short_coin", "unit_d": int(o["unit_d"])}
    o["bought"], o["paid_d"] = got, paid
    _log_cog(econ_st, {"cog_id": o["trip_id"], "master": "", "port_county": o["county_id"],
                       "port_sid": str(o.get("port_sid") or ""),
                       "good": str(o.get("good") or ""), "units": round(float(got), 2),
                       "customs_d": 0, "day": int(day_ord), "exempt": False,
                       "lifeline_d": int(paid), "offer": o["id"]})
    left = round(float(o["units"]) - got, 2)
    sail = _settle_offer(conn, econ_st, fin_st, o, "accepted", day_ord,
                         units_left=left if left >= 1.0 else 0)
    _tell(fin_st, f"The steward buys {int(got)} of {_good_word(o['good'])} off the foreign cog at "
                  f"{o.get('county_name') or o['county_id']} for {fm.fmt_lsd(paid)}.")
    econ.save(conn, econ_st)
    _save_fin_state(conn, fin_st)
    return {"ok": True, "bought": got, "paid_d": paid, "sailed": bool(sail)}


def refuse_lifeline(conn, pid, offer_id):
    """The lord says no (POST /api/finance/lifeline/refuse): nothing is charged; the cog sails on
    to the next needy port that is not his. -> {ok, sailed_to}"""
    fin_st, o = _lifeline_offer(conn, pid, offer_id)
    if fin_st is None:
        return o
    day_ord = _clock(conn)[0]
    econ_st, _own = _active_econ(conn)
    sail = _settle_offer(conn, econ_st, fin_st, o, "refused", day_ord)
    econ.save(conn, econ_st)
    _save_fin_state(conn, fin_st)
    return {"ok": True, "sailed_to": sail["county_id"] if sail else None}


# ---------------------------------------------------------------------------
# Arrival
# ---------------------------------------------------------------------------

def _owns_unsold(master_cid, owner_title=""):
    """The party who paid for a cargo at the origin and is refunded for what comes home unsold."""
    if owner_title:
        return (purse.TITLE, owner_title)
    return (purse.CHAR, master_cid) if master_cid else None


def on_arrival(conn, j, state=None, day_ord=None, events=None, econ=None):
    """Handle arrival of a `cog_run` or `cog_return` journey.

    Domestic trade pays its way: the destination county's FOLK BUY the cargo (v2.19 B: the market
    is theirs) - they pay the seller (the merchant shipmaster, the lord's title) the price less
    the customs, which their Count's title takes - for as much as they can bear
    (`merchant_travel.settle_goods`); what they cannot pay for sails home on the `cog_return` row
    and is taken back by the origin's folk. On a foreign ship (user, 2026-10-27, D5), luxuries are
    paid for by the port's folk and the coin LEAVES the map; the foreigner buys the county's true
    surplus above its target and food need at catalog base price, bringing silver into the folk's
    purse and customs to the Count (only real goods leaving the map bring coin in; dues and stakes
    never mint).

    Returns the `cog_return` journey row when a `cog_run` arrives, or `None`
    when a `cog_return` finishes."""
    mt = _mt()
    kind = str(j.get("kind") or "")
    master_cid = str(j.get("char_id") or "")
    cargo = j.get("cargo") or {}
    cog_id = str(cargo.get("cog_id") or j.get("cog_id") or "")
    outland = bool(j.get("outland") or cargo.get("outland"))

    if kind == RETURN_KIND:
        econ_st, own_econ = _active_econ(conn, econ)
        if outland:
            # Never leave an outland master in a Sea node: place him back at
            # the port settlement.
            port_sid = str(j.get("port_sid") or cargo.get("port_sid") or j.get("from") or "")
            if port_sid and master_cid:
                _move_char_to(conn, master_cid, _home_target(conn, master_cid, port_sid))
            return None
        home_sid = str(j.get("to") or cargo.get("dest_port") or "")
        unsold = cargo.get("unsold")
        if unsold:
            # the goods the market would not buy come home: the origin takes them back
            fin_st, own_fin, frame_day = _active_fin_state(conn, state)
            d0 = day_ord if day_ord is not None else (frame_day if frame_day is not None else _clock(conn)[0])
            mt.return_unsold(conn, fin_st, econ_st, unsold, d0, j.get("trip_id"))
            if own_fin:
                _save_fin_state(conn, fin_st)
            if own_econ:
                globals()["econ"].save(conn, econ_st)
        if cog_id:
            cog_rec = (econ_st.get("cogs") or {}).get(cog_id)
            if isinstance(cog_rec, dict):
                cog_rec["trip"] = ""
                home_sid = str(cog_rec.get("port") or home_sid)
                if own_econ:
                    globals()["econ"].save(conn, econ_st)
        if home_sid and master_cid:
            _move_char_to(conn, master_cid, _home_target(conn, master_cid, home_sid))
        return None

    fin_st, own_fin, frame_day = _active_fin_state(conn, state)
    if day_ord is None:
        day_ord = frame_day if frame_day is not None else (
            int(j["clock_day"]) if int(j.get("clock_day", -1)) > 0 else _clock(conn)[0]
        )
    econ_st, own_econ = _active_econ(conn, econ)

    d_sid = str(j.get("to") or cargo.get("dest_port") or "")
    ports_map = sea_lanes.ports(conn)
    d_cid = str(cargo.get("dest_county") or (ports_map.get(d_sid) or {}).get("county") or "")
    o_cid = str(cargo.get("origin_county") or "")
    d_title = tolls.county_title(conn, d_cid) if d_cid else None
    d_name = _county_name(conn, d_cid) if d_cid else _settlement_name(conn, d_sid)
    o_name = _county_name(conn, o_cid) if o_cid else "beyond the sea"

    if d_sid and master_cid:
        _move_char_to(conn, master_cid, d_sid)

    cog_type = str(cargo.get("cog_type") or ("outland" if outland else ("lord" if cog_id in (econ_st.get("cogs") or {}) else "merchant")))

    # --- 1. Outland cog arrival ---
    if outland or cog_type == "outland":
        in_goods = dict(cargo.get("goods") or {})
        if not in_goods and cargo.get("good"):
            in_goods = {cargo["good"]: float(cargo.get("units") or (int(cargo.get("lots") or 1) * ec.LOT_UNITS))}
        # the lifeline (v2.10 point 3): a scarce good the foreign ship sells at LIFELINE_PRICE_MULT x
        # base. The county's title is the buyer and pays for the whole units it can afford, the coin LEAVES
        # the map (no recipient: a sink), and only what was paid for lands. No customs on it - the
        # luxuries below pay theirs.
        life_goods = {g: in_goods.pop(g) for g in sorted(cargo.get("lifeline") or {}) if g in in_goods}
        life_in, life_paid = {}, 0
        for g in sorted(life_goods):
            u = float(life_goods[g] or 0.0)
            if u <= 0 or g not in ec.GOODS or not d_cid or not d_title:
                continue
            if _is_player_concerned(conn, j, d_title):
                # the steward asks first (v2.12): nothing is charged until the lord says so
                _raise_offer(conn, fin_st, j, g, u, d_cid, d_title, d_sid, d_name, day_ord)
                continue
            sell, moved = _buy_lifeline(conn, econ_st, d_title, d_cid, g, u,
                                        f"lifeline|{j.get('trip_id')}|{g}", day_ord, fin_st=fin_st)
            if sell > 0:
                life_in[g] = sell
                life_paid += moved

        # The luxuries: the port county's FOLK BUY what they can pay for (wine, furs, spice; v2.19 B:
        # the market is theirs), the Count's title taking the customs out of the price; the rest of
        # the coin LEAVES the map. A smuggler (greed, a corrupt reeve) lands them free of customs and
        # is paid in full.
        evaded = _evades_customs(conn, j, master_cid, day_ord, d_cid)
        items = []
        for g, u in sorted(in_goods.items()):
            fu = float(u or 0.0)
            if fu <= 0 or g not in ec.GOODS or not d_cid:
                continue
            items.append((g, fu, globals()["econ"].price_d(econ_st, d_cid, g)))
        res = mt.settle_goods(conn, fin_st, d_title, items, mt.WORLD,
                              key=f"outland_sale|{j.get('trip_id')}", day_ord=day_ord,
                              why=f"Goods bought at market: foreign wares at {d_name}",
                              dues_div=DUES_DIVISOR, mult=mt.dues_mult(conn, fin_st, d_title, d_cid),
                              free_of_dues=evaded, d_cid=d_cid, econ_st=econ_st)
        for g, u in sorted(res["bought"].items()):
            globals()["econ"].give(econ_st, d_cid, g, u)
        customs_d = int(res["dues_d"])
        lux_paid = int(res["paid_d"])

        # What the foreign ship takes home (user, 2026-10-27, D5): the port county's true surplus
        # wool, salt and grain (up to 30 lots, above its own target and food need), PAID FOR by the
        # foreigner at the catalog base price (never local dearth price) - coin entering the map for
        # real goods leaving it, to the folk whose store it is (v2.19 B), the Count's title taking
        # the customs. Dues and stakes still never mint; a port that exports more than it imports gains silver.
        forbid_food = bool(d_cid and globals()["econ"].edict_active(econ_st, d_cid, "forbid_export", day_ord))
        surplus = set(globals()["econ"].surplus_goods(econ_st, d_cid)) if d_cid else set()
        rem_cap = float(ec.COG_LOTS * ec.LOT_UNITS)
        export_goods = {}
        out_val_d = 0
        if d_cid and d_cid in (econ_st.get("counties") or {}):
            c_rec = globals()["econ"].county(econ_st, d_cid)
            stock = c_rec.get("stock") or {}
            for eg in ("wool_sack", "salt_sack", "grain_sack"):
                if rem_cap < 1.0:
                    break
                if eg in ec.FOOD_GOODS:
                    if forbid_food:
                        continue
                    if globals()["econ"].band_of(econ_st, d_cid) not in (ec.BAND_PLENTY, ec.BAND_ENOUGH):
                        continue
                if eg not in surplus:
                    continue
                stk = float(stock.get(eg, 0.0) or 0.0)
                tgt = globals()["econ"].target_of(econ_st, d_cid, eg)
                spare = max(0.0, round(stk - tgt, 2))
                if eg in ec.FOOD_GOODS:
                    people = int(globals()["econ"]._county_meta(econ_st, d_cid)[0] or 0)
                    cur_d = datetime.date.fromordinal(max(1, int(day_ord)))
                    need_pd = ec.weekly_food_need(people) * max(1.0, ec.weeks_to_harvest(cur_d)) if people > 0 else 0.0
                    pd_per = max(1, ec.good_food_pd(eg))
                    food_spare = math.floor(max(0.0, (float(ec.food_pd(stock)) - need_pd) / float(pd_per)) * 100.0) / 100.0
                    spare = min(spare, food_spare)
                p_eg = max(1, ec.good_base_d(eg))
                p_eg = p_eg * (1.0 + HAGGLE * float((econ_st.get("stw") or {}).get(d_cid, 0) or 0) / 20.0)
                want = min(rem_cap, stk, spare)
                if want <= 0:
                    continue
                taken = globals()["econ"].take(econ_st, d_cid, eg, want)
                if taken > 0:
                    export_goods[eg] = taken
                    cost = int(round(taken * p_eg))
                    out_val_d += cost
                    rem_cap = round(max(0.0, rem_cap - taken), 2)
            if out_val_d > 0:
                ex_dues = (mt.market_dues(out_val_d, mt.dues_mult(conn, fin_st, d_title, d_cid), DUES_DIVISOR)
                           if d_title else 0)
                got = mt.folk_sell(conn, econ_st, d_cid, d_title, out_val_d, ex_dues, None,
                                   key=f"outland_buy|{j.get('trip_id')}", day_ord=day_ord,
                                   why=f"Goods sold abroad: wool, salt and grain to a foreign cog at {d_name}")
                if got > 0:
                    mt.note_market(fin_st, d_title, "out", sum(export_goods.values()), got, ex_dues)
                else:
                    # the ledger said this was already paid (a replay): put the goods back
                    for eg, tu in export_goods.items():
                        globals()["econ"].give(econ_st, d_cid, eg, tu)
                    export_goods, out_val_d = {}, 0
        _log_cog(econ_st, {
            "cog_id": cog_id or str(j.get("trip_id") or ""),
            "master": master_cid,
            "port_county": d_cid,
            "port_sid": d_sid,
            "good": str(
                cargo.get("good")
                or next((g for g, u in sorted(in_goods.items()) if float(u or 0.0) > 0), "")
                or next((g for g, u in sorted(life_goods.items()) if float(u or 0.0) > 0), "")
            ),
            "units": round(
                sum(float(v or 0.0) for v in in_goods.values())
                + sum(float(v or 0.0) for v in life_goods.values()),
                2,
            ),
            # what was really aboard (F23b): a small map beside the old single `good`/`units`
            "goods": _cargo_map(in_goods, life_goods),
            "customs_d": int(customs_d),
            "evaded": bool(evaded),             # F23a: the master slipped the customs (not merely owed 0)
            "day": int(day_ord),
            "exempt": False,
            "paid_d": int(lux_paid),            # what the port's title paid for the foreign wares (left the map)
            "foreign_in_d": int(out_val_d),     # what the foreigner paid for the port's surplus (entered it)
            **({"lifeline_d": int(life_paid)} if life_paid else {}),
        })

        line = f"an outland cog has made port at {d_name} with wine, furs and spice"
        if life_in:
            line += "; the reeve bought " + ", ".join(
                f"{round(u)} of {_good_word(g)}" for g, u in sorted(life_in.items())
            ) + f" dear off her for {fm.fmt_lsd(life_paid)}"
        if _is_player_concerned(conn, j, d_title):
            _tell(fin_st, line)
        if own_econ:
            globals()["econ"].save(conn, econ_st)
        if own_fin:
            _save_fin_state(conn, fin_st)

        ret_row = _build_return_row(conn, j, day_ord, export_goods=export_goods)
        if ret_row is None and d_sid and master_cid:
            _move_char_to(conn, master_cid, d_sid)
        return ret_row

    # --- 2. The lord's own cog arrival ---
    if cog_type == "lord" or (cog_id and cog_id in (econ_st.get("cogs") or {})):
        cog_rec = (econ_st.get("cogs") or {}).get(cog_id)
        owner_title = str(cargo.get("owner_title") or (cog_rec.get("owner_title") if isinstance(cog_rec, dict) else "") or "")
        owner_cid = str(cargo.get("sponsor_cid") or (cog_rec.get("owner_cid") if isinstance(cog_rec, dict) else "") or "")
        if not owner_cid and owner_title:
            owner_cid = _holder_of_title(conn, owner_title)
        good = str(cargo.get("good") or "grain_sack")
        units = float(cargo.get("units") if cargo.get("units") is not None else (int(cargo.get("lots") or 1) * ec.LOT_UNITS))
        to_barn = str(cargo.get("to_barn") or "")
        p_dst = globals()["econ"].price_d(econ_st, d_cid, good) if (d_cid and good in ec.GOODS) else ec.good_base_d(good)

        home_port_sid = str((cog_rec.get("port") if isinstance(cog_rec, dict) else "") or "")
        home_county = str((ports_map.get(home_port_sid) or {}).get("county") or "")
        held_cids = set(_held_counties_of(conn, owner_cid, owner_title, fallback_cid=home_county))
        c_title = _county_own_title(conn, d_cid) if d_cid else ""
        is_own_county = bool(
            (d_cid and d_cid in held_cids)
            or (c_title and (
                c_title == owner_title
                or (owner_cid and _one(
                    conn,
                    "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                    "RETURN t.id ORDER BY t.id LIMIT 1",
                    {"p": owner_cid, "t": c_title},
                ))
            ))
            or (d_title and (
                d_title == owner_title
                or (owner_cid and _one(
                    conn,
                    "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                    "RETURN t.id ORDER BY t.id LIMIT 1",
                    {"p": owner_cid, "t": d_title},
                ))
            ))
        )

        sale_d = 0
        customs_d = 0
        evaded = False
        unsold = None
        if to_barn:
            if good in ec.GOODS and units > 0:
                globals()["econ"].barn_give(econ_st, to_barn, good, units)
                try:
                    conn.execute(
                        "MATCH (l:LocationNode {id: $f}) SET l.larder = $v",
                        {"f": to_barn, "v": int(globals()["econ"].barn_food_pd(econ_st, to_barn))},
                    )
                except Exception:
                    pass
            exempt = True
        else:
            # the port county's FOLK buy the cargo (v2.19 B: the market is theirs) - in his own county
            # as in another lord's; there the customs are his own (`exempt` in the log)
            exempt = is_own_county
            evaded = _evades_customs(conn, j, master_cid, day_ord, d_cid)
            res = mt.settle_goods(
                conn, fin_st, d_title, [(good, units, p_dst)] if (owner_title and units > 0) else [],
                (purse.TITLE, owner_title) if owner_title else None,
                key=f"cog_sale|{j.get('trip_id')}", day_ord=day_ord,
                why=f"Goods bought at market: {_good_word(good)} from {o_name}",
                dues_div=DUES_DIVISOR, mult=mt.dues_mult(conn, fin_st, d_title, d_cid),
                free_of_dues=evaded,
                d_cid=d_cid, econ_st=econ_st)
            got = res["bought"].get(good, 0.0)
            if got > 0 and d_cid and good in ec.GOODS:
                globals()["econ"].give(econ_st, d_cid, good, got)
            # in his own county the customs are his own: none is logged as paid
            sale_d, customs_d = int(res["paid_d"]), (0 if is_own_county else int(res["dues_d"]))
            left = res["unsold"].get(good, 0.0) if owner_title else units
            if left >= 0.01:
                paid_back = int(cargo.get("origin_price_d") or 0) if (
                    int(cargo.get("paid_d") or 0) > 0 and not cargo.get("from_barn")) else 0
                unsold = mt._unsold_payload(good, left, o_cid, paid_back,
                                            _owns_unsold(master_cid, owner_title),
                                            cargo.get("from_barn") or "")

        _log_cog(econ_st, {
            "cog_id": cog_id,
            "master": master_cid,
            "port_county": d_cid,
            "port_sid": d_sid,
            "good": good,
            "units": round(float(units), 2),
            "customs_d": int(customs_d),
            "evaded": bool(evaded and not exempt),   # F23a
            "day": int(day_ord),
            "exempt": bool(exempt),
        })

        ret_row = _build_return_row(conn, j, day_ord, unsold=unsold)
        if unsold and ret_row is None:
            mt.return_unsold(conn, fin_st, econ_st, unsold, day_ord, j.get("trip_id"))
        if isinstance(cog_rec, dict):
            paid_d = int(cargo.get("paid_d") or 0)
            net_d = 0 if to_barn else (sale_d - paid_d)
            cog_rec["runs"] = int(cog_rec.get("runs") or 0) + 1
            cog_rec["earned_d"] = int(cog_rec.get("earned_d") or 0) + max(0, int(net_d))
            cog_rec["last"] = {
                "good": good,
                "units": round(float(units - (unsold or {}).get("units", 0.0)), 2),
                "from": o_cid,
                "to": d_cid,
                "net_d": int(net_d),
                "day": int(day_ord),
                "outcome": "arrived",
            }
            cog_rec["trip"] = str(ret_row["trip_id"]) if ret_row else ""

        g_word = _good_word(good)
        line = f"your {g_word} cog out of {o_name} has made port at {d_name}"
        if _is_player_concerned(conn, j, owner_title, d_title, tolls.county_title(conn, o_cid) if o_cid else None):
            _tell(fin_st, line)

        if own_econ:
            globals()["econ"].save(conn, econ_st)
        if own_fin:
            _save_fin_state(conn, fin_st)

        if ret_row is None and isinstance(cog_rec, dict) and cog_rec.get("port") and master_cid:
            _move_char_to(conn, master_cid, _home_target(conn, master_cid, cog_rec["port"]))
        return ret_row

    # --- 3. Merchant cog arrival ---
    good = str(cargo.get("good") or "grain_sack")
    units = float(cargo.get("units") if cargo.get("units") is not None else (int(cargo.get("lots") or 1) * ec.LOT_UNITS))
    p_src = int(cargo.get("origin_price_d") or (
        globals()["econ"].price_d(econ_st, o_cid, good) if (o_cid and good in ec.GOODS) else ec.good_base_d(good)
    ))
    p_dst = (globals()["econ"].price_d(econ_st, d_cid, good)
             if (d_cid and good in ec.GOODS) else ec.good_base_d(good))

    # the destination's FOLK BUY what they can pay for (v2.19 B), the Count's title taking the
    # customs; the rest sails home
    owner = (purse.CHAR, master_cid) if master_cid else None
    evaded = _evades_customs(conn, j, master_cid, day_ord, d_cid)
    res = mt.settle_goods(
        conn, fin_st, d_title, [(good, units, p_dst)] if units > 0 else [], owner,
        key=f"cog_sale|{j.get('trip_id')}", day_ord=day_ord,
        why=f"Goods bought at market: {_good_word(good)} from {o_name}",
        dues_div=DUES_DIVISOR, mult=mt.dues_mult(conn, fin_st, d_title, d_cid),
        free_of_dues=evaded,
        d_cid=d_cid, econ_st=econ_st)
    got = res["bought"].get(good, 0.0)
    if got > 0 and d_cid and good in ec.GOODS:
        globals()["econ"].give(econ_st, d_cid, good, got)
    customs_d = int(res["dues_d"])
    left = res["unsold"].get(good, 0.0)
    unsold = None
    if left >= 0.01:
        unsold = mt._unsold_payload(good, left, o_cid, p_src if int(cargo.get("paid_d") or 0) > 0 else 0,
                                    owner)

    _log_cog(econ_st, {
        "cog_id": cog_id or str(j.get("trip_id") or ""),
        "master": master_cid,
        "port_county": d_cid,
        "port_sid": d_sid,
        "good": good,
        "units": round(float(units), 2),
        "customs_d": int(customs_d),
        "evaded": bool(evaded),                  # F23a
        "day": int(day_ord),
        "exempt": False,
        "paid_d": int(res["paid_d"]),
    })

    g_word = _good_word(good)
    line = f"the {g_word} cog out of {o_name} has made port at {d_name}"
    if _is_player_concerned(conn, j, d_title, tolls.county_title(conn, o_cid) if o_cid else None):
        _tell(fin_st, line)
    if d_cid:
        try:
            from db import maritime_pois as _mp
            _mp.record_sea_event(conn, d_cid, "passing", f"A {g_word} cog out of {o_name} made port at {d_name}.", int(day_ord))
        except Exception:
            pass

    ret_row = _build_return_row(conn, j, day_ord, unsold=unsold)
    if unsold and ret_row is None:
        mt.return_unsold(conn, fin_st, econ_st, unsold, day_ord, j.get("trip_id"))

    if own_econ:
        globals()["econ"].save(conn, econ_st)
    if own_fin:
        _save_fin_state(conn, fin_st)

    if ret_row is None and j.get("from") and master_cid:
        _move_char_to(conn, master_cid, _home_target(conn, master_cid, j["from"]))
    return ret_row


# ---------------------------------------------------------------------------
# Risk at sea (storms and pirates per sailing day)
# ---------------------------------------------------------------------------

def _storm_prob(day_ord):
    try:
        m = datetime.date.fromordinal(max(1, int(day_ord))).month
    except Exception:
        m = 6
    if m in (12, 1, 2):
        return float(STORM_PROB_WINTER)
    if m in (3, 11):
        return float(STORM_PROB_SHOULDER)
    return float(STORM_PROB_CALM)


def _cargo_goods_map(cargo):
    if not isinstance(cargo, dict):
        return {}
    raw = cargo.get("goods")
    if isinstance(raw, dict) and raw:
        return {g: round(float(u), 2) for g, u in raw.items() if g in ec.GOODS and float(u or 0) > 0}
    g = cargo.get("good")
    u = cargo.get("units")
    if u is None and cargo.get("lots"):
        u = float(cargo["lots"]) * ec.LOT_UNITS
    if g in ec.GOODS and u and float(u) > 0:
        return {g: round(float(u), 2)}
    return {}


def _founder_cog(conn, j, sea_node, s_day, fin_st, econ_st):
    """Founder `j` in a storm on `sea_node`: create a wreck on the first sorted
    coast county of `sea_node`, drown the master with `death_engine.kill(..., 'road')`,
    remove any commissioned cog record, and mark `j['dissolved'] = True`."""
    cargo = j.get("cargo") or {}
    coasts = sea_lanes.coast_counties(conn, sea_node) if sea_node else []
    coast_cid = (
        coasts[0] if coasts else
        str(cargo.get("dest_county") or cargo.get("origin_county") or "")
    )
    goods_map = _cargo_goods_map(cargo)
    cog_id = str(cargo.get("cog_id") or j.get("cog_id") or "")
    owner_title = str(cargo.get("owner_title") or "")
    bound_for = str(cargo.get("dest_port") or j.get("to") or "")
    if _is_sea_node(conn, bound_for):
        bound_for = str(j.get("port_sid") or cargo.get("port_sid") or "")

    wreck_id = ""
    if coast_cid and goods_map:
        wrecks = econ_st.setdefault("wrecks", {})
        base_wid = f"wreck_{j.get('trip_id') or cog_id or s_day}"
        wreck_id = base_wid
        seq = 1
        while wreck_id in wrecks:
            seq += 1
            wreck_id = f"{base_wid}_{seq}"
        wrecks[wreck_id] = {
            "county": coast_cid,
            "goods": goods_map,
            "day": int(s_day),
            "owner_title": owner_title,
            "bound_for": bound_for,
            "status": "open",
        }

    master_cid = str((j.get("party") or {}).get("leader") or j.get("char_id") or "")
    land_loc = (
        str(j.get("port_sid") or cargo.get("origin_port") or cargo.get("dest_port") or "")
        or coast_cid
    )
    if _is_sea_node(conn, land_loc):
        land_loc = coast_cid
    if master_cid:
        if land_loc:
            _move_char_to(conn, master_cid, land_loc)
        try:
            from db import death_engine
            death_engine.kill(conn, master_cid, "road")
        except Exception:
            pass

    coast_title = tolls.county_title(conn, coast_cid) if coast_cid else None
    coast_name = _county_name(conn, coast_cid) if coast_cid else "the coast"
    if coast_cid:
        try:
            from db import maritime_pois as _mp
            if wreck_id:
                _mp.bind_wreck_to_poi(conn, econ_st, wreck_id, coast_cid, master_cid=master_cid, day_ord=int(s_day))
            _mp.record_sea_event(conn, coast_cid, "wreck", f"A cog foundered in a storm off {coast_name}.", int(s_day))
        except Exception:
            pass
    if cog_id and cog_id in (econ_st.get("cogs") or {}):
        cog_rec = (econ_st.get("cogs") or {}).pop(cog_id, None)
        home_port = str(
            (cog_rec.get("port") if isinstance(cog_rec, dict) else "")
            or j.get("port_sid")
            or cargo.get("origin_port")
            or ""
        )
        ports_map = sea_lanes.ports(conn)
        home_county = str(
            (cog_rec.get("county") if isinstance(cog_rec, dict) else "")
            or ((ports_map.get(home_port) or {}).get("county") if home_port else "")
            or cargo.get("origin_county")
            or ""
        )
        if home_county:
            try:
                from db import finance_works as fw
                works = fw.works_of(fw._county_blob(conn, home_county))
                if isinstance(works.get("built"), dict) and "cog" in works["built"]:
                    works["built"].pop("cog", None)
                    fw._save_works(conn, home_county, works)
            except Exception:
                pass
        line = f"your cog foundered in a storm off {coast_name} and its shipmaster was lost"
        if _is_player_concerned(conn, j, owner_title, coast_title):
            _tell(fin_st, line)
    elif wreck_id and _is_player_concerned(conn, j, coast_title, owner_title):
        _tell(fin_st, f"a cog has wrecked in a storm off {coast_name}")

    j["cargo"] = {}
    j["dissolved"] = True
    return wreck_id


def _pirate_cog(conn, j, s_day, fin_st, sea_nodes=None):
    """Pirates take a third of the cargo on a sea in `cove_seas`."""
    cargo = j.get("cargo") or {}
    goods_map = _cargo_goods_map(cargo)
    if not goods_map:
        return False
    new_goods, stolen = {}, {}
    total_rem_u = 0.0
    for g, u in sorted(goods_map.items()):
        lost_u = round(float(u) / 3.0, 2)
        if lost_u > 0:
            stolen[g] = lost_u
        rem_u = round(max(0.0, float(u) - lost_u), 2)
        if rem_u > 0:
            new_goods[g] = rem_u
            total_rem_u += rem_u
    cargo["goods"] = new_goods
    cargo["units"] = round(total_rem_u, 2)
    rem_lots_f = round(total_rem_u / ec.LOT_UNITS, 2)
    cargo["lots"] = int(round(rem_lots_f)) if abs(rem_lots_f - round(rem_lots_f)) < 1e-6 else rem_lots_f
    cur_val = int(cargo.get("value_d") or 0)
    if cur_val > 0:
        lost_v = max(1, int(round(cur_val / 3.0)))
        cargo["value_d"] = max(0, cur_val - lost_v)
    if cargo.get("dest_pay_d"):          # the port owes for the two thirds that are left
        cargo["dest_pay_d"] = int(int(cargo["dest_pay_d"]) * 2 / 3)
    j["pirated_day"] = int(s_day)
    owner_title = str(cargo.get("owner_title") or "")
    d_cid = str(cargo.get("dest_county") or "")
    d_title = tolls.county_title(conn, d_cid) if d_cid else None
    if _is_player_concerned(conn, j, owner_title, d_title):
        _tell(fin_st, "pirates off a smuggler's cove took a third of a cog's cargo")
    cove_cid, cove_sid, found_cove = "", "", False
    for sn in (sea_nodes or j.get("sea_nodes") or ()):
        if found_cove:
            break
        for cc in (sea_lanes.coast_counties(conn, sn) if sn else ()):
            cove_cid = cove_cid or cc
            try:
                from db import maritime_pois as _mp
                active_c = next((s for _, s, _ in _mp._structs_of_kind(conn, "Smuggler's Cove", cc) if _mp._cove_active(conn, s)), "")
                if active_c:
                    cove_cid, cove_sid, found_cove = cc, active_c, True
                    break
            except Exception:
                pass
    cove_cid = cove_cid or d_cid or str(cargo.get("origin_county") or "")
    if cove_cid:
        for g, qty in sorted(stolen.items()):
            try:
                from db import outlaw_sites as _os
                _os.stash_contraband(conn, cove_cid, g, qty, int(s_day), cove_sid=cove_sid or None)
            except Exception:
                pass
        try:
            from db import maritime_pois as _mp
            _mp.record_sea_event(conn, cove_cid, "pirate", "Pirates off a smuggler's cove harried a passing cog.", int(s_day))
        except Exception:
            pass
    return True


def _roll_sea_risk(conn, j, s_day, fin_st=None, econ_st=None):
    """Roll storm and pirate risk for one sailing day `s_day`.
    Returns `('wrecked' | 'pirated' | None)`."""
    j["sea_risk_day"] = int(s_day)
    legs = j.get("itinerary") or []
    idx = max(0, min(len(legs) - 1, int(j.get("leg_index", 0) or 0))) if legs else 0
    leg = legs[idx] if legs else {}
    sea_node = leg.get("sea_node") or ((j.get("sea_nodes") or [None])[0])
    leg_seas = list(leg.get("sea_nodes") or ([sea_node] if sea_node else []))
    trip_id = str(j.get("trip_id") or "")

    storm_p = _storm_prob(s_day)
    try:
        from db import maritime_pois as _mp
        storm_p = min(1.0, max(0.0, storm_p * float(_mp.storm_risk_multiplier(conn, sea_node))))
    except Exception:
        pass
    if bool(j.get("force_storm")) or ec.h01(f"cog_storm|{trip_id}|{int(s_day)}") < storm_p:
        fin_s, own_fin, _ = _active_fin_state(conn, fin_st)
        econ_s, own_econ = _active_econ(conn, econ_st)
        _founder_cog(conn, j, sea_node, s_day, fin_s, econ_s)
        if own_econ:
            globals()["econ"].save(conn, econ_s)
        if own_fin:
            _save_fin_state(conn, fin_s)
        return "wrecked"

    if j.get("kind") == KIND:
        coves = sea_lanes.cove_seas(conn)
        in_cove = bool(j.get("force_pirates")) or any(s in coves for s in leg_seas if s)
        if in_cove and (bool(j.get("force_pirates")) or ec.h01(f"cog_pirate|{trip_id}|{int(s_day)}") < float(PIRATE_PROB)):
            fin_s, own_fin, _ = _active_fin_state(conn, fin_st)
            if _pirate_cog(conn, j, s_day, fin_s, sea_nodes=leg_seas):
                if own_fin:
                    _save_fin_state(conn, fin_s)
                return "pirated"
    return None


# ---------------------------------------------------------------------------
# Daily step
# ---------------------------------------------------------------------------

def daily_step(conn, fin_state, day_ord, econ=None):
    """Advance `cog_run` and `cog_return` rows for `P = day_ord - 1` and roll
    daily sea risks (storms and pirates).
    Returns `{"moved": int, "wrecked": list, "pirated": list, "arrived": list}`."""
    from db import journey_runtime

    # A lifeline offer past its days lapses even when no cog is afloat (v2.12).
    try:
        _expire_offers(conn, fin_state, day_ord, econ)
    except Exception as exc:
        print(f"[cogs] lifeline offers skipped: {exc}")
    journeys = _journeys(conn)
    if not any(isinstance(j, dict) and j.get("kind") in COG_KINDS for j in journeys):
        return {"moved": 0, "wrecked": [], "pirated": [], "arrived": []}

    fin_st, own_fin, _ = _active_fin_state(conn, fin_state)
    econ_st, own_econ = _active_econ(conn, econ)
    clock_end_min = (journey_runtime.WAKE_MINUTE + journey_runtime.BREAK_CAMP_MIN) % 1440

    keep, wrecked, pirated, arrived = [], [], [], []
    moved = 0
    events = []
    P = int(day_ord) - 1

    for j in journeys:
        if j.get("dissolved"):
            continue
        kind = j.get("kind")
        if kind not in COG_KINDS:
            keep.append(j)
            continue

        forced = bool(j.get("force_storm") or j.get("force_pirates"))
        if not forced and (int(j.get("clock_day", -1)) == int(day_ord) or int(j.get("last_day", -1)) >= int(day_ord)):
            keep.append(j)
            continue

        moved_min = int(j.get("clock_min", 0) or 0) if j.get("clock_day") == P else 0
        if not forced and (j.get("fallback_day") == P or moved_min >= 1440):
            keep.append(j)
            continue

        s_day = int(day_ord) if forced and int(j.get("last_day", -1)) >= int(day_ord) else P
        if j.get("sea_risk_day") != s_day or forced:
            j["sea_risk_day"] = s_day
            risk = _roll_sea_risk(conn, j, s_day, fin_st, econ_st)
            if risk == "wrecked" or j.get("dissolved"):
                wrecked.append(j["trip_id"])
                continue
            if risk == "pirated":
                pirated.append(j["trip_id"])

        if j.get("fallback_day") == P or moved_min >= 1440:
            keep.append(j)
            continue

        legs = j.get("itinerary") or []
        idx = int(j.get("leg_index", 0) or 0)
        if idx >= len(legs):
            j["fallback_day"] = P
            j["last_day"] = int(day_ord)
            arrived.append(j)
            continue

        status = journey_runtime.advance_party(
            j, 1440 - moved_min, events, clock_end_min, conn=conn
        )
        j["fallback_day"] = P
        j["last_day"] = int(day_ord)
        if moved_min == 0:
            j["clock_day"] = P
            j["clock_min"] = 1440
        moved += 1
        if status == "dissolved" or j.get("dissolved"):
            continue
        legs = j.get("itinerary") or []
        if status == "arrived" or int(j.get("leg_index", 0) or 0) >= len(legs):
            arrived.append(j)
        else:
            keep.append(j)

    ret_rows = []
    for j in arrived:
        if not (j.get("kind") == RETURN_KIND and (j.get("outland") or (j.get("cargo") or {}).get("outland"))):
            try:
                journey_runtime.arrive_party(conn, j, _set_live_loc, events)
            except Exception:
                pass
        ret = on_arrival(conn, j, state=fin_st, day_ord=day_ord, events=events, econ=econ_st)
        if ret:
            ret_rows.append(ret)
            keep.append(ret)

    if len(keep) != len(journeys) or moved or wrecked or pirated or ret_rows:
        _save_journeys(conn, keep)
    if own_econ and (wrecked or pirated or arrived):
        globals()["econ"].save(conn, econ_st)
    if own_fin and (wrecked or pirated or arrived):
        _save_fin_state(conn, fin_st)

    return {
        "moved": moved,
        "wrecked": wrecked,
        "pirated": pirated,
        "arrived": [j["trip_id"] for j in arrived],
    }


# ---------------------------------------------------------------------------
# The lord's own cog: commissioning, routing, view
# ---------------------------------------------------------------------------

def _best_port_in_county(ports_map, county_id):
    cands = [(sid, info) for sid, info in ports_map.items() if info.get("county") == county_id]
    if not cands:
        return None
    cands.sort(key=lambda item: (
        0 if item[1].get("rank") == "City" else 1,
        float(item[1].get("dist", 0.0)),
        item[0],
    ))
    return cands[0][0]


def _county_own_title(conn, county_id):
    if not conn or not county_id:
        return ""
    row = _one(
        conn,
        "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(l:LocationNode {id: $c}) "
        "RETURN t.id ORDER BY t.id LIMIT 1",
        {"c": county_id},
    )
    if row and row[0]:
        return str(row[0])
    return str(tolls.county_title(conn, county_id) or "")


def _holder_of_title(conn, title_id):
    if not title_id:
        return ""
    row = _one(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
        "RETURN c.id ORDER BY c.id LIMIT 1",
        {"t": title_id},
    )
    return str(row[0] or "") if row else ""


def _held_titles_of(conn, holder_cid: str) -> list:
    if not conn or not holder_cid:
        return []
    return _rows(
        conn,
        "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id, t.tier ORDER BY t.id",
        {"c": holder_cid},
    )


def _top_title_of(conn, holder_cid: str, fallback_tid: str = "") -> str:
    held = _held_titles_of(conn, holder_cid)
    if not held:
        return fallback_tid
    return max(held, key=lambda r: (_TIER_ORDER.get(r[1] or "Count", 1), -held.index(r)))[0]


def _resolve_steward_stw(conn, fin_state: dict, title_id: str,
                         holder_cid: str = "", top_tid: str = "") -> int:
    """Return the steward's 0-20 stewardship via `finance_policy._steward_stw`
    when a steward is on record, or 5 when the lord has no steward."""
    from db import finance_policy as fp

    st = fin_state if isinstance(fin_state, dict) else {}
    stewards = st.get("steward") if isinstance(st.get("steward"), dict) else {}
    snap = stewards.get(title_id) or (stewards.get(top_tid) if top_tid else None)
    if isinstance(snap, dict) and (snap.get("cid") or snap.get("stw") is not None):
        return fp._steward_stw(conn, st, title_id, ctx={"steward": snap})
    if conn is not None and holder_cid:
        try:
            for cid, roles, dead in _rows(
                conn,
                "MATCH (c:Character) WHERE c.council_of = $p "
                "RETURN c.id, c.roles, coalesce(c.is_dead, false) ORDER BY c.id",
                {"p": holder_cid},
            ):
                if bool(dead):
                    continue
                rset = {str(x).strip().lower() for x in (roles or [])}
                if "steward" in rset:
                    return fp._steward_stw(conn, st, title_id, ctx={"steward": {"cid": cid}})
        except Exception:
            pass
    return 5


def _resolve_policy(conn, fin_state: dict, owner_title: str,
                    owner_cid: str = "", top_tid: str = "") -> dict:
    """Resolve the active policy envelope for `owner_title`, falling back to
    `top_tid` (or any held title / `policy_next`) when `owner_title` is at the
    default `'accounts'` focus."""
    from db import finance_policy as fp

    pol = fp.policy_of(fin_state, owner_title)
    if pol.get("focus") not in (None, "", "none", "accounts"):
        return pol
    if top_tid and top_tid != owner_title:
        top_pol = fp.policy_of(fin_state, top_tid)
        if top_pol.get("focus") not in (None, "", "none", "accounts"):
            return top_pol
    if isinstance(fin_state, dict):
        pol_map = fin_state.get("policy") or {}
        if owner_cid and conn is not None:
            for tid, _tier in _held_titles_of(conn, owner_cid):
                if tid in pol_map:
                    cand = fp.policy_of(fin_state, tid)
                    if cand.get("focus") not in (None, "", "none", "accounts"):
                        return cand
        nxt_map = fin_state.get("policy_next") or {}
        for tid in (owner_title, top_tid):
            if tid and isinstance(nxt_map.get(tid), dict):
                cand = {**pol, **nxt_map[tid]}
                if cand.get("focus") in ("trade", "stores"):
                    return cand
    return pol


def _barn_min_food_pd(conn, owner_title: str, top_tid: str = "") -> int:
    """Minimum food person-days to keep in the lord's barn: 8 weeks of the
    household's need (`finance_policy.FOCUS_STORES_WEEKS`)."""
    from db import finance_engine as _fe_mod, finance_policy as fp

    tid = top_tid or owner_title
    tier = "Count"
    if conn is not None and tid:
        row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier ORDER BY t.id LIMIT 1", {"t": tid})
        if row and row[0]:
            tier = str(row[0])
    htier = fm.HOUSEHOLD_TIER.get(tier, 2)
    heads = max(1, int(_fe_mod._wage_quota(htier)[1] or 8))
    return int(round(fp.FOCUS_STORES_WEEKS * heads * (fm.EAT_DAYS_PER_HEAD_M / 4.0)))


def _held_counties_of(conn, owner_cid, owner_title, fallback_cid=""):
    out = []
    if owner_cid:
        for r in _rows(
            conn,
            "MATCH (c:Character {id: $h})-[:HOLDS_TITLE]->(:TitleNode)"
            "-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
            "RETURN DISTINCT l.id ORDER BY l.id",
            {"h": owner_cid},
        ):
            if r and r[0] and r[0] not in out:
                out.append(r[0])
    if owner_title:
        for r in _rows(
            conn,
            "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
            "RETURN DISTINCT l.id ORDER BY l.id",
            {"t": owner_title},
        ):
            if r and r[0] and r[0] not in out:
                out.append(r[0])
    if fallback_cid and fallback_cid not in out:
        out.append(fallback_cid)
    return out


def on_commissioned(conn, econ_st, title_id, county_id, day_ord):
    """Add a commissioned cog record at `county_id`'s best port and mint its
    Shipmaster soul."""
    st, own_econ = _active_econ(conn, econ_st)
    ports_map = sea_lanes.ports(conn)
    port_sid = _best_port_in_county(ports_map, county_id)
    if not port_sid:
        return None
    cogs_map = st.setdefault("cogs", {})
    seq_map = st.setdefault("cog_seq", {})
    slot = max(1, int(seq_map.get(title_id) or 0) + 1)
    while f"cog_{title_id}_{slot}" in cogs_map:
        slot += 1
    seq_map[title_id] = slot
    cog_id = f"cog_{title_id}_{slot}"
    owner_cid = _holder_of_title(conn, title_id)
    master_cid, _name = _mint_shipmaster(conn, port_sid, f"lord_cog_master|{cog_id}|{int(day_ord)}")
    rec = {
        "id": cog_id,
        "owner_title": str(title_id or ""),
        "owner_cid": str(owner_cid or ""),
        "county": str(county_id or ""),
        "port": port_sid,
        "master": str(master_cid or ""),
        "commissioned_day": int(day_ord or 0),
        "trip": "",
        "runs": 0,
        "earned_d": 0,
        "last": {},
    }
    cogs_map[cog_id] = rec
    if own_econ:
        globals()["econ"].save(conn, st)
    return rec


def _cand_of(cands, pick):
    """The candidate dict a rank_trade_runs pick came from (its rows carry
    origin_cid/dest_cid and margins only, not our settlement_id/margin_d)."""
    for c in cands:
        if c.get("origin_cid") == pick.get("origin_cid") and c.get("dest_cid") == pick.get("dest_cid"):
            return c
    return None


def _pick_lord_cog_run(conn, fe, fin_st, econ_st, cog_id, cog_rec, ports_map, blockaded, d_ord):
    """Pick `(src_cid, src_port, dst_cid, dst_port, good, units, from_barn, to_barn)`
    for an idle lord's cog following B1's 4-step duty order across non-blockaded
    ports of its sea component."""
    from db import finance_engine as _fe_mod, finance_policy as fp

    port_sid = str(cog_rec.get("port") or "")
    p_home = ports_map.get(port_sid)
    if not p_home or p_home.get("county") in blockaded:
        return None
    comp = p_home.get("component")
    comp_ports = {
        sid: info for sid, info in ports_map.items()
        if info.get("component") == comp and info.get("county") not in blockaded
    }
    if len(comp_ports) < 2:
        return None

    # Best non-blockaded port per county in this component
    county_port = {}
    for sid, info in sorted(
        comp_ports.items(),
        key=lambda item: (0 if item[1].get("rank") == "City" else 1, float(item[1].get("dist", 0.0)), item[0]),
    ):
        cid = info.get("county")
        if cid and cid not in county_port:
            county_port[cid] = sid
    if p_home["county"] in county_port:
        county_port[p_home["county"]] = port_sid

    owner_title = str(cog_rec.get("owner_title") or "")
    owner_cid = str(cog_rec.get("owner_cid") or _holder_of_title(conn, owner_title) or "")
    top_tid = _top_title_of(conn, owner_cid, fallback_tid=owner_title)
    held_cids = _held_counties_of(conn, owner_cid, owner_title, fallback_cid=p_home["county"])
    held_port_cids = [c for c in held_cids if c in county_port]
    if not held_port_cids:
        held_port_cids = [p_home["county"]]

    cap_cid = held_port_cids[0]
    fe_obj = fe if (fe is not None and hasattr(fe, "_seat_fort")) else _fe_mod
    seat_fort = ""
    try:
        seat_fort = str(
            (fe_obj._seat_fort(conn, owner_title) if owner_title else None)
            or (fe_obj._seat_fort(conn, top_tid) if top_tid else None)
            or ""
        )
    except Exception:
        seat_fort = ""
    if not seat_fort:
        seat_fort = cap_cid

    pol = _resolve_policy(conn, fin_st, owner_title, owner_cid=owner_cid, top_tid=top_tid) if (owner_title or top_tid) else {}
    focus = str(pol.get("focus") or "accounts")
    stw = _resolve_steward_stw(conn, fin_st, owner_title, holder_cid=owner_cid, top_tid=top_tid) if (owner_title or top_tid) else 5
    min_barn_pd = _barn_min_food_pd(conn, owner_title, top_tid)
    bal_d = purse.balance(conn, (purse.TITLE, owner_title)) if owner_title else 0
    max_units = float(ec.COG_LOTS * ec.LOT_UNITS)

    def _can_export(cid, good):
        if good in ec.FOOD_GOODS and globals()["econ"].edict_active(econ_st, cid, "forbid_export", d_ord):
            return False
        return True

    def _avail_in_store(cid, good):
        if not owner_title:
            return 0.0
        stk = float((globals()["econ"].county(econ_st, cid).get("stock") or {}).get(good, 0.0) or 0.0)
        if bal_d <= 0:
            return 0.0
        p_src = max(1, int(globals()["econ"].price_d(econ_st, cid, good)))
        # a county's store sells to him - his own county's too (v2.19 B: the store is its folk's):
        # his chest pays the folk, the Count the dues
        afford = float(bal_d // p_src)
        return round(min(stk, afford), 2)

    def _avail_in_barn(good):
        if not seat_fort:
            return 0.0
        if ec.is_food(good) and focus == "stores":
            return 0.0
        have = float((globals()["econ"].barn(econ_st, seat_fort) or {}).get(good, 0.0) or 0.0)
        if ec.is_food(good):
            pd_per_u = max(1, int(ec.good_food_pd(good)))
            spare_pd = max(0, int(globals()["econ"].barn_food_pd(econ_st, seat_fort)) - min_barn_pd)
            spare_u = math.floor((spare_pd / float(pd_per_u)) * 100.0) / 100.0
            have = min(have, spare_u)
        return round(max(0.0, have), 2)

    # Duty 1: `buy_grain` edict, a held port county Lean or worse, or focus `stores`
    want_food_cids = []
    for c in held_port_cids:
        if (globals()["econ"].edict_active(econ_st, c, "buy_grain", d_ord)
                or globals()["econ"].band_of(econ_st, c) in (ec.BAND_LEAN, ec.BAND_DEARTH, ec.BAND_FAMINE)):
            want_food_cids.append((c, ""))
    if focus == "stores" and cap_cid in county_port:
        want_food_cids.append((cap_cid, seat_fort))

    for dst_cid, to_barn in want_food_cids:
        dst_port = county_port.get(dst_cid)
        if not dst_port:
            continue
        food_sources = []
        for src_cid in sorted(county_port):
            if src_cid == dst_cid:
                continue
            band = globals()["econ"].band_of(econ_st, src_cid)
            if band not in (ec.BAND_PLENTY, ec.BAND_ENOUGH):
                continue
            for fg in ("grain_sack",) + tuple(g for g in ec.EAT_ORDER if g != "grain_sack"):
                if not _can_export(src_cid, fg):
                    continue
                avail = _avail_in_store(src_cid, fg)
                if avail >= ec.LOT_UNITS:
                    food_sources.append((
                        -(1 if band == ec.BAND_PLENTY else 0),
                        globals()["econ"].price_d(econ_st, src_cid, fg),
                        -avail,
                        src_cid,
                        fg,
                        avail,
                    ))
                    break
        if food_sources:
            food_sources.sort()
            _, _, _, src_cid, fg, avail = food_sources[0]
            src_port = county_port[src_cid]
            if sea_lanes.itinerary(conn, src_port, dst_port) is not None:
                return (src_cid, src_port, dst_cid, dst_port, fg, min(max_units, avail), "", to_barn)

    # Duty 2: Held port county's works `extra_want` materials
    for dst_cid in held_port_cids:
        dst_port = county_port.get(dst_cid)
        if not dst_port:
            continue
        ew = globals()["econ"].county(econ_st, dst_cid).get("extra_want") or {}
        if not isinstance(ew, dict) or not ew:
            continue
        mat_needs = {}
        for wmap in ew.values():
            if isinstance(wmap, dict):
                for g, u in sorted(wmap.items()):
                    if g in ec.GOODS and float(u or 0) > 0:
                        mat_needs[g] = mat_needs.get(g, 0.0) + float(u)
        for mat_good in sorted(mat_needs):
            cands = []
            for src_cid in sorted(county_port):
                if src_cid == dst_cid or not _can_export(src_cid, mat_good):
                    continue
                avail = _avail_in_store(src_cid, mat_good)
                if avail >= ec.LOT_UNITS:
                    cands.append((
                        globals()["econ"].price_d(econ_st, src_cid, mat_good),
                        -avail,
                        src_cid,
                        avail,
                    ))
            if cands:
                cands.sort()
                _, _, src_cid, avail = cands[0]
                src_port = county_port[src_cid]
                if sea_lanes.itinerary(conn, src_port, dst_port) is not None:
                    return (src_cid, src_port, dst_cid, dst_port, mat_good, min(max_units, avail), "", "")

    # Duty 3: Focus `trade` with a `trade_good`
    tg = str(pol.get("trade_good") or "")
    if focus == "trade" and tg in ec.GOODS:
        for src_cid in held_port_cids:
            if not _can_export(src_cid, tg):
                continue
            avail = _avail_in_store(src_cid, tg)
            if tg not in globals()["econ"].surplus_goods(econ_st, src_cid) and avail < max_units:
                continue
            if avail < ec.LOT_UNITS:
                continue
            src_port = county_port[src_cid]
            p_src = globals()["econ"].price_d(econ_st, src_cid, tg)
            cands = []
            for dst_cid, dst_port in sorted(county_port.items()):
                if dst_cid == src_cid:
                    continue
                itin = sea_lanes.itinerary(conn, src_port, dst_port)
                if itin is None:
                    continue
                p_dst = globals()["econ"].price_d(econ_st, dst_cid, tg)
                customs_u = (p_dst * _mt().charter_mult(econ_st, dst_cid) / float(DUES_DIVISOR)
                             if dst_cid not in held_cids else 0.0)
                margin = (p_dst - p_src) - customs_u
                if margin > 0:
                    cands.append({
                        "origin_cid": src_cid,
                        "dest_cid": dst_cid,
                        "settlement_id": dst_port,
                        "good": tg,
                        "margin_d": margin,
                        "distance": float(itin.get("distance", 100.0)),
                    })
            ranked = fp.rank_trade_runs(econ_st, tg, src_cid, cands, stw, seed_key=f"cog_t|{cog_id}|{d_ord}")
            if ranked:
                pick = ranked[0]
                c = _cand_of(cands, pick)
                if c:
                    return (src_cid, src_port, pick["dest_cid"], c["settlement_id"], tg, min(max_units, avail), "", "")
        if cap_cid in county_port and tg in globals()["econ"].wanted_goods(econ_st, cap_cid):
            dst_port = county_port[cap_cid]
            cands = []
            for src_cid in sorted(county_port):
                if src_cid == cap_cid or not _can_export(src_cid, tg):
                    continue
                avail = _avail_in_store(src_cid, tg)
                if avail >= ec.LOT_UNITS:
                    cands.append((globals()["econ"].price_d(econ_st, src_cid, tg), -avail, src_cid, avail))
            if cands:
                cands.sort()
                _, _, src_cid, avail = cands[0]
                src_port = county_port[src_cid]
                if sea_lanes.itinerary(conn, src_port, dst_port) is not None:
                    return (src_cid, src_port, cap_cid, dst_port, tg, min(max_units, avail), "", "")

    # Duty 4: Best margin of any good out of a held port county's surplus (or barn)
    best_pick = None
    best_score = -1e9
    for src_cid in held_port_cids:
        src_port = county_port[src_cid]
        surplus = list(globals()["econ"].surplus_goods(econ_st, src_cid))
        b_stock = globals()["econ"].barn(econ_st, seat_fort) if (src_cid == cap_cid and seat_fort) else {}
        for g in sorted((b_stock or {}).keys()):
            if g in ec.GOODS and _avail_in_barn(g) >= ec.LOT_UNITS and g not in surplus:
                surplus.append(g)
        # If no strict surplus (>1.5x target), allow any good with >= 30 lots in store
        if not surplus:
            for g in sorted(ec.GOODS):
                if _avail_in_store(src_cid, g) >= max_units:
                    surplus.append(g)
        for good in surplus:
            if not _can_export(src_cid, good):
                continue
            avail = _avail_in_store(src_cid, good)
            from_barn = ""
            if avail < ec.LOT_UNITS and src_cid == cap_cid and seat_fort:
                b_avail = _avail_in_barn(good)
                if b_avail >= ec.LOT_UNITS:
                    avail = b_avail
                    from_barn = seat_fort
            if avail < ec.LOT_UNITS:
                continue
            p_src = 0 if from_barn else globals()["econ"].price_d(econ_st, src_cid, good)
            cands = []
            for dst_cid, dst_port in sorted(county_port.items()):
                if dst_cid == src_cid:
                    continue
                itin = sea_lanes.itinerary(conn, src_port, dst_port)
                if itin is None:
                    continue
                p_dst = globals()["econ"].price_d(econ_st, dst_cid, good)
                customs_u = (p_dst * _mt().charter_mult(econ_st, dst_cid) / float(DUES_DIVISOR)
                             if dst_cid not in held_cids else 0.0)
                margin = (p_dst - p_src) - customs_u
                if margin > 0:
                    cands.append({
                        "origin_cid": src_cid,
                        "dest_cid": dst_cid,
                        "settlement_id": dst_port,
                        "good": good,
                        "margin_d": margin,
                        "distance": float(itin.get("distance", 100.0)),
                    })
            ranked = fp.rank_trade_runs(econ_st, good, src_cid, cands, stw, seed_key=f"cog_m|{cog_id}|{d_ord}|{good}")
            if ranked:
                top = ranked[0]
                c = _cand_of(cands, top) or {}
                if c and float(c.get("margin_d", 0.0)) > best_score:
                    best_score = float(c.get("margin_d", 0.0))
                    best_pick = (src_cid, src_port, top["dest_cid"], c["settlement_id"], good, min(max_units, avail), from_barn, "")

    return best_pick


# ---------------------------------------------------------------------------
# Weekly pass: lord's cogs, merchant cogs, outland cogs
# ---------------------------------------------------------------------------

def _spawn_merchant_cogs(conn, econ_st, ports_map, blockaded, week, d_ord, journeys, existing_ids, away, fin_st=None):
    """Spawn up to `1 + len(ports) // 8` merchant cogs (active cap `2 + len(ports) // 6`).
    Trade pays its way: the shipmaster BUYS the cargo from the origin county's folk out of his
    own purse (v2.19 B), sized to the whole lots he can pay for and the destination's folk can bear
    (`merchant_travel.buying_power`, less what cogs and trains already on the sea owe it); a
    destination that cannot pay for one lot is no candidate."""
    mt = _mt()
    non_block_ports = {
        sid: info for sid, info in ports_map.items()
        if info.get("county") not in blockaded
    }
    if len(non_block_ports) < 2:
        return []

    active_merch = [
        j for j in journeys
        if j.get("kind") == KIND
        and not j.get("outland")
        and not (j.get("cargo") or {}).get("outland")
        and (j.get("cargo") or {}).get("cog_type") not in ("lord", "outland")
    ]
    active_cap = 2 + len(ports_map) // 6
    budget = min(1 + len(ports_map) // 8, max(0, active_cap - len(active_merch)))
    if budget <= 0:
        return []

    titles = mt.county_titles(conn)
    flying = mt.inflight_pay(journeys)
    room_cache = {}

    def room_of(dc):
        if dc not in room_cache:
            room_cache[dc] = mt.buying_power(conn, fin_st, dc, flying.get(dc, 0), econ_st=econ_st)
        return room_cache[dc]


    # Group non-blockaded ports by component; keep one best port per county per component
    by_comp = {}
    for sid, info in sorted(
        non_block_ports.items(),
        key=lambda item: (0 if item[1].get("rank") == "City" else 1, float(item[1].get("dist", 0.0)), item[0]),
    ):
        comp = info.get("component")
        cid = info.get("county")
        if comp and cid:
            by_comp.setdefault(comp, {}).setdefault(cid, sid)

    candidates = []
    for comp in sorted(by_comp):
        c_ports = by_comp[comp]
        if len(c_ports) < 2:
            continue
        for src_cid, src_sid in sorted(c_ports.items()):
            if src_cid not in titles:
                continue                  # no Count title: nobody to sell the cargo to the shipmaster
            surplus = list(globals()["econ"].surplus_goods(econ_st, src_cid))
            stock = globals()["econ"].county(econ_st, src_cid).get("stock") or {}
            for g in sorted(ec.GOODS):
                if g not in surplus and float(stock.get(g, 0.0) or 0.0) >= ec.MERCHANT_COG_LOTS_MIN * ec.LOT_UNITS:
                    surplus.append(g)
            for good in surplus:
                if good in ec.FOOD_GOODS and globals()["econ"].edict_active(econ_st, src_cid, "forbid_export", d_ord):
                    continue
                have_u = float(stock.get(good, 0.0) or 0.0)
                if have_u < ec.LOT_UNITS:
                    continue
                p_src = globals()["econ"].price_d(econ_st, src_cid, good)
                for dst_cid, dst_sid in sorted(c_ports.items()):
                    if dst_cid == src_cid:
                        continue
                    p_dst = globals()["econ"].price_d(econ_st, dst_cid, good)
                    net_dst = p_dst * (1.0 - mt.charter_mult(econ_st, dst_cid) / float(DUES_DIVISOR))   # what the shipmaster takes a unit, the customs off (a chartered port takes more)
                    margin = net_dst - p_src
                    if margin <= 0:
                        continue
                    if room_of(dst_cid) < ec.LOT_UNITS * p_dst:
                        continue                          # the port's folk cannot pay for even one lot
                    candidates.append((
                        -round(margin, 4),
                        -(1 if float(have_u) >= ec.MERCHANT_COG_LOTS_MIN * ec.LOT_UNITS else 0),
                        src_sid,
                        dst_sid,
                        src_cid,
                        dst_cid,
                        good,
                    ))

    candidates.sort()
    spawned = []
    used_pairs = set()
    for _neg_m, _big, src_sid, dst_sid, src_cid, dst_cid, good in candidates:
        if len(spawned) >= budget:
            break
        if (src_sid, dst_sid, good) in used_pairs:
            continue
        stock = globals()["econ"].county(econ_st, src_cid).get("stock") or {}
        have_u = float(stock.get(good, 0.0) or 0.0)
        avail_lots = int(have_u // ec.LOT_UNITS)
        if avail_lots < 1:
            continue
        itin = sea_lanes.itinerary(conn, src_sid, dst_sid)
        if itin is None:
            continue
        p_src = globals()["econ"].price_d(econ_st, src_cid, good)
        p_dst = globals()["econ"].price_d(econ_st, dst_cid, good)
        net_dst = p_dst * (1.0 - mt.charter_mult(econ_st, dst_cid) / float(DUES_DIVISOR))
        master_cid, master_name = ensure_merchant_master(conn, econ_st, src_sid, away_cids=away,
                                                         day_ord=d_ord, min_gold=ec.LOT_UNITS * p_src)
        if not master_cid:
            continue

        roll_lots = ec.MERCHANT_COG_LOTS_MIN + int(
            ec.h01(f"mcog_lots|{week}|{src_sid}|{dst_sid}|{good}")
            * (ec.MERCHANT_COG_LOTS_MAX - ec.MERCHANT_COG_LOTS_MIN + 1)
        )
        if avail_lots >= ec.MERCHANT_COG_LOTS_MIN:
            lots = min(avail_lots, max(ec.MERCHANT_COG_LOTS_MIN, roll_lots))
        else:
            lots = avail_lots
        # he pays for it: whole lots his purse covers, and the port's folk must be able to pay the price
        lots = min(lots, int(purse.balance(conn, (purse.CHAR, master_cid)) // max(1, ec.LOT_UNITS * p_src)),
                   int(room_of(dst_cid) // max(1.0, ec.LOT_UNITS * p_dst)))
        if lots < 1:
            continue
        want_u = float(lots * ec.LOT_UNITS)

        seq = 1
        trip_id = f"cog_{d_ord}_{src_cid}_{dst_cid}_{good}_{seq}"
        while trip_id in existing_ids:
            seq += 1
            trip_id = f"cog_{d_ord}_{src_cid}_{dst_cid}_{good}_{seq}"

        taken_u = globals()["econ"].take(econ_st, src_cid, good, want_u)
        if taken_u <= 0:
            continue
        paid_d = mt.pay_origin(conn, fin_st, (purse.CHAR, master_cid), titles.get(src_cid), taken_u, p_src,
                               key=f"cog_buy|{trip_id}", day_ord=d_ord,
                               why=f"Goods sold abroad ({_good_word(good)})",
                               o_cid=src_cid, econ_st=econ_st, dues_div=DUES_DIVISOR)
        if paid_d <= 0:
            globals()["econ"].give(econ_st, src_cid, good, taken_u)
            continue
        actual_lots = max(1, int(round(taken_u / ec.LOT_UNITS)))
        dest_pay = int(taken_u * p_dst)

        existing_ids.add(trip_id)
        away.add(master_cid)
        used_pairs.add((src_sid, dst_sid, good))
        room_cache[dst_cid] = room_of(dst_cid) - dest_pay
        flying[dst_cid] = flying.get(dst_cid, 0) + dest_pay

        cargo = {
            "cog_type": "merchant",
            "cog_id": trip_id,
            "good": good,
            "lots": actual_lots,
            "units": round(float(taken_u), 2),
            "goods": {good: round(float(taken_u), 2)},
            "value_d": int(paid_d),           # what the shipmaster paid the origin
            "paid_d": int(paid_d),
            "dest_pay_d": dest_pay,           # what the port is estimated to owe on arrival
            "origin_price_d": p_src,
            "origin_county": src_cid,
            "dest_county": dst_cid,
            "origin_port": src_sid,
            "dest_port": dst_sid,
        }
        row = _build_cog_row(
            trip_id, KIND, itin, master_cid, master_name, d_ord,
            cargo=cargo, cog_id=trip_id, outland=False, port_sid=src_sid,
        )
        journeys.append(row)
        spawned.append(trip_id)
    return spawned


def map_shortages(econ_st):
    """[(median price multiplier, good)] for every good scarce across the whole map, dearest
    first (scarcity v2.10 point 3). Scarce = the MEDIAN county's stored price multiplier is
    LIFELINE_MEDIAN_MULT or more - the stores are empty in most counties at once, which no
    local fix answers. Luxuries are not here (outland cogs already bring them) and neither are
    goods that rot within a voyage. Reads the stored multipliers only: no pricing calls."""
    counties = [c for c in (econ_st.get("counties") or {}).values() if isinstance(c, dict)]
    out = []
    if not counties:
        return out
    for g in sorted(ec.GOODS):
        if g in ec.LUXURY_GOODS or float(ec.GOODS[g][3]) >= LIFELINE_ROT_MAX:
            continue
        mults = sorted(float((c.get("price") or {}).get(g, 1.0) or 1.0) for c in counties)
        med = mults[len(mults) // 2]
        if med >= LIFELINE_MEDIAN_MULT:
            out.append((med, g))
    out.sort(key=lambda x: (-x[0], x[1]))
    return out


def _lifeline_plan(conn, econ_st, comp_ports, mkey):
    """(good, dst_sid, dst_cid, lots) for this component's lifeline cargo, or None. The good
    is the dearest scarce one; the port is the component's NEEDIEST (highest stored price
    multiplier of it in the port's county, cities first on a tie) whose county title can pay
    for at least one lot - the buyer pays, so a county with no purse buys nothing. The
    month's cap (LIFELINE_PER_MONTH, econ_st["lifeline"]) is checked here and counted by the
    caller when the cog is built."""
    lf = econ_st.get("lifeline")
    if isinstance(lf, dict) and lf.get("month") == mkey and int(lf.get("n") or 0) >= LIFELINE_PER_MONTH:
        return None
    short = map_shortages(econ_st)
    if not short:
        return None
    good = short[0][1]
    per_lot = ec.LOT_UNITS * max(1, int(round(ec.good_base_d(good) * LIFELINE_PRICE_MULT)))
    ranked = []
    for sid, info in comp_ports:
        cid = info.get("county")
        c = (econ_st.get("counties") or {}).get(cid) or {}
        mult = float((c.get("price") or {}).get(good, 1.0) or 1.0)
        ranked.append((-mult, 0 if info.get("rank") == "City" else 1, sid, cid))
    for _m, _r, sid, cid in sorted(ranked):
        title = tolls.county_title(conn, cid) if cid else None
        if not title:
            continue
        lots = min(LIFELINE_LOTS, purse.balance(conn, (purse.TITLE, title)) // max(1, per_lot))
        if lots >= 1:
            return good, sid, cid, int(lots)
    return None


def _spawn_outland_cogs(conn, econ_st, ports_map, blockaded, d, week, d_ord, journeys, existing_ids, away, force=False):
    """Spawn outland cogs (none in Dec-Feb; h01 < 0.5 per component with a non-blockaded port)."""
    if not force and int(getattr(d, "month", 6)) in (12, 1, 2):
        return []

    comp_ports = {}
    for sid, info in ports_map.items():
        if info.get("county") in blockaded:
            continue
        comp = info.get("component")
        if comp:
            comp_ports.setdefault(comp, []).append((sid, info))

    spawned = []
    for comp in sorted(comp_ports):
        if not force and ec.h01(f"outland_cog|{week}|{comp}") >= 0.5:
            continue
        # Pick the component's dearest-luxury port
        best = None
        for sid, info in comp_ports[comp]:
            cid = info.get("county")
            lux_sum = sum(globals()["econ"].price_d(econ_st, cid, g) for g in ec.LUXURY_GOODS)
            key = (-lux_sum, 0 if info.get("rank") == "City" else 1, float(info.get("dist", 0.0)), sid)
            if best is None or key < best[0]:
                best = (key, sid, cid)
        if best is None:
            continue
        _k, dst_sid, dst_cid = best
        # a map-wide shortage sends the cog to the neediest harbour that can pay (v2.10 point 3)
        mkey = f"{d.year:04d}-{int(d.month):02d}"
        plan = _lifeline_plan(conn, econ_st, comp_ports[comp], mkey)
        if plan is not None:
            dst_sid, dst_cid = plan[1], plan[2]
        itin = sea_lanes.outland_itinerary(conn, dst_sid)
        if itin is None:
            continue
        master_cid, master_name = ensure_outland_master(conn, econ_st, dst_sid, away_cids=away, day_ord=d_ord)
        if not master_cid:
            continue

        wine_lots = 8 + int(ec.h01(f"outland_wine|{week}|{comp}|{dst_sid}") * 8)
        furs_lots = 2 + int(ec.h01(f"outland_furs|{week}|{comp}|{dst_sid}") * 5)
        spice_lots = 2 + int(ec.h01(f"outland_spice|{week}|{comp}|{dst_sid}") * 5)
        goods = {
            "wine_cask": float(wine_lots * ec.LOT_UNITS),
            "furs_bale": float(furs_lots * ec.LOT_UNITS),
            "spice_box": float(spice_lots * ec.LOT_UNITS),
        }
        tot_lots = wine_lots + furs_lots + spice_lots
        tot_units = sum(goods.values())
        val_d = int(round(sum(u * globals()["econ"].price_d(econ_st, dst_cid, g) for g, u in goods.items())))
        lifeline = {}
        if plan is not None:
            # the scarce good rides in the same hold (pirates take their third of it too);
            # on_arrival splits it off, sells it at LIFELINE_PRICE_MULT x base to the county
            # title and lets the coin leave the map. value_d / lots stay the luxuries'.
            lifeline = {plan[0]: float(plan[3] * ec.LOT_UNITS)}
            goods = dict(goods)
            goods[plan[0]] = lifeline[plan[0]]
            tot_units = sum(goods.values())

        seq = 1
        trip_id = f"outland_cog_{d_ord}_{comp}_{dst_sid}_{seq}"
        while trip_id in existing_ids:
            seq += 1
            trip_id = f"outland_cog_{d_ord}_{comp}_{dst_sid}_{seq}"
        existing_ids.add(trip_id)
        away.add(master_cid)

        cargo = {
            "cog_type": "outland",
            "outland": True,
            "port_sid": dst_sid,
            "cog_id": trip_id,
            "good": "wine_cask",
            "lots": tot_lots,
            "units": round(tot_units, 2),
            "goods": goods,
            "value_d": val_d,
            "origin_county": "",
            "dest_county": dst_cid,
            "origin_port": itin["from"],
            "dest_port": dst_sid,
        }
        if lifeline:
            cargo["lifeline"] = lifeline
            lf = econ_st.get("lifeline")
            if not isinstance(lf, dict) or lf.get("month") != mkey:
                lf = econ_st["lifeline"] = {"month": mkey, "n": 0}
            lf["n"] = int(lf.get("n") or 0) + 1
        row = _build_cog_row(
            trip_id, KIND, itin, master_cid, master_name, d_ord,
            cargo=cargo, cog_id=trip_id, outland=True, port_sid=dst_sid,
        )
        journeys.append(row)
        spawned.append(trip_id)
    return spawned


def weekly(conn, fe, fin_state, d, d_ord, econ):
    """Weekly sea trade step:
      1. Pay upkeep and route each commissioned lord's cog;
      2. Spawn merchant cogs between ports of each component;
      3. Spawn outland cogs (except Dec-Feb).
    Returns `{"lines": list, "gold_delta": int, "tidings": list, "spawned": list}`."""
    fin_st, own_fin, _ = _active_fin_state(conn, fin_state)
    econ_st, own_econ = _active_econ(conn, econ)
    if d is None:
        _, d = globals()["econ"].world_date(conn)
    if d_ord is None:
        d_ord = d.toordinal()
    week = int(d_ord) // 7

    ports_map = sea_lanes.ports(conn)
    blockaded = set(econ_st.get("blockade") or ())
    lines = []
    tidings = []
    gold_delta = 0
    spawned = []

    journeys = _journeys(conn)
    existing_ids = {str(j.get("trip_id") or "") for j in journeys if j.get("trip_id")}
    active_trips = {str(j.get("trip_id") or ""): j for j in journeys if not j.get("dissolved")}
    away = _away_cids(conn)
    c_titles = _mt().county_titles(conn)
    flying = _mt().inflight_pay(journeys)

    # 1. Commissioned lord's cogs
    cogs_map = econ_st.get("cogs") or {}
    for cog_id in sorted(cogs_map):
        cog_rec = cogs_map[cog_id]
        if not isinstance(cog_rec, dict):
            continue
        owner_title = str(cog_rec.get("owner_title") or "")
        owner_cid = _holder_of_title(conn, owner_title) or str(cog_rec.get("owner_cid") or "")
        cog_rec["owner_cid"] = owner_cid
        port_sid = str(cog_rec.get("port") or "")

        # The upkeep (hands, tar, rope, victuals) is the port county's folk's: it reaches their
        # purse (was: burned). A cog whose port county the economy does not keep owes nobody.
        up_cty = str(cog_rec.get("county") or (ports_map.get(port_sid) or {}).get("county") or "")
        if owner_title and up_cty in (econ_st.get("counties") or {}):
            paid_upkeep = purse.transfer(
                conn, (purse.TITLE, owner_title), (purse.FOLK, up_cty), COG_UPKEEP_D,
                "Weekly cog upkeep",
                key=f"cog_upkeep|{cog_id}|{week}", day_ord=d_ord, partial=True,
                econ_st=econ_st,
            )
            if paid_upkeep > 0:
                gold_delta -= int(paid_upkeep)
                lines.append(f"Cog upkeep ({cog_id}): -{fm.fmt_lsd(paid_upkeep)}")

        cur_trip = str(cog_rec.get("trip") or "")
        if cur_trip and cur_trip not in active_trips:
            cog_rec["trip"] = ""
            cur_trip = ""

        master_cid = str(cog_rec.get("master") or "")
        alive, avail, master_name = _char_status(conn, master_cid, d_ord) if master_cid else (False, False, "")
        if not alive or not avail:
            idle_until = int(cog_rec.get("idle_until_day") or 0)
            if idle_until <= 0:
                cog_rec["idle_until_day"] = int(d_ord) + 14
                cog_rec["master"] = ""
                continue
            if int(d_ord) < idle_until:
                continue
            if port_sid:
                new_cid, new_name = _mint_shipmaster(conn, port_sid, f"lord_cog_master|{cog_id}|{int(d_ord)}")
                cog_rec["master"] = new_cid
                cog_rec.pop("idle_until_day", None)
                master_cid, master_name = new_cid, new_name
            else:
                continue

        if cur_trip or not port_sid or port_sid not in ports_map:
            continue

        pick = _pick_lord_cog_run(conn, fe, fin_st, econ_st, cog_id, cog_rec, ports_map, blockaded, d_ord)
        if not pick:
            continue
        src_cid, src_port, dst_cid, dst_port, good, want_u, from_barn, to_barn = pick
        itin = sea_lanes.itinerary(conn, src_port, dst_port)
        if itin is None:
            continue

        mt = _mt()
        p_src = max(1, int(globals()["econ"].price_d(econ_st, src_cid, good)))
        p_dst = globals()["econ"].price_d(econ_st, dst_cid, good)
        # Only his barns are his own (v2.19 B): every county's store - his own counties' too - is its
        # folk's, who sell to him and buy from him, the Count taking the customs.
        own_dst = bool(to_barn)
        if not own_dst:
            # the port's folk buy from him: they must be able to pay the whole price of the load
            room_u = mt.buying_power(conn, fin_st, dst_cid, flying.get(dst_cid, 0), econ_st=econ_st)
            want_u = min(float(want_u), math.floor(room_u / max(1, p_dst) * 100.0) / 100.0)
            if want_u < ec.LOT_UNITS:
                continue
        o_title_w = c_titles.get(src_cid)
        if from_barn:
            taken_u = globals()["econ"].barn_take(econ_st, from_barn, good, want_u)
            if taken_u <= 0:
                continue
            try:
                conn.execute(
                    "MATCH (l:LocationNode {id: $f}) SET l.larder = $v",
                    {"f": from_barn, "v": int(globals()["econ"].barn_food_pd(econ_st, from_barn))},
                )
            except Exception:
                pass
            paid_d = 0
        else:
            if not owner_title:
                continue
            stk_u = float((globals()["econ"].county(econ_st, src_cid).get("stock") or {}).get(good, 0.0) or 0.0)
            bal_d = purse.balance(conn, (purse.TITLE, owner_title))
            afford_u = float(bal_d // p_src)
            buy_u = round(min(float(want_u), stk_u, afford_u), 2)
            if buy_u < ec.LOT_UNITS:
                continue
            # Trade pays its way, and the store is its folk's (v2.19 B): the county - his own too - is
            # PAID for the load out of the lord's chest, its folk the price less the customs, its Count
            # the customs (his own county's customs are his and stay in his chest).
            taken_u = globals()["econ"].take(econ_st, src_cid, good, buy_u)
            if taken_u <= 0:
                continue
            paid_d = mt.pay_origin(
                conn, fin_st, (purse.TITLE, owner_title), o_title_w, taken_u, p_src,
                key=f"cog_buy|{cog_id}|{d_ord}", day_ord=d_ord,
                why=f"Goods bought at market: {_good_word(good)} for a cog",
                o_cid=src_cid, econ_st=econ_st, dues_div=DUES_DIVISOR)
            if paid_d <= 0:
                globals()["econ"].give(econ_st, src_cid, good, taken_u)
                continue

        lots = max(1, int(round(taken_u / ec.LOT_UNITS)))
        val_d = int(round(taken_u * p_dst))
        seq = 1
        trip_id = f"{cog_id}_run_{d_ord}_{seq}"
        while trip_id in existing_ids:
            seq += 1
            trip_id = f"{cog_id}_run_{d_ord}_{seq}"

        cargo = {
            "cog_type": "lord",
            "cog_id": cog_id,
            "owner_title": owner_title,
            "sponsor_cid": owner_cid,
            "good": good,
            "lots": lots,
            "units": round(float(taken_u), 2),
            "goods": {good: round(float(taken_u), 2)},
            "value_d": val_d,
            "origin_price_d": p_src,
            "paid_d": int(paid_d),
            "dest_pay_d": 0 if own_dst else int(taken_u * p_dst),
            "origin_county": src_cid,
            "dest_county": dst_cid,
            "origin_port": src_port,
            "dest_port": dst_port,
            "from_barn": from_barn,
            "to_barn": to_barn,
        }
        row = _build_cog_row(
            trip_id, KIND, itin, master_cid, master_name, d_ord,
            cargo=cargo, cog_id=cog_id, outland=False, port_sid=src_port,
        )
        if row is None:
            if from_barn:
                globals()["econ"].barn_give(econ_st, from_barn, good, taken_u)
                try:
                    conn.execute(
                        "MATCH (l:LocationNode {id: $f}) SET l.larder = $v",
                        {"f": from_barn, "v": int(globals()["econ"].barn_food_pd(econ_st, from_barn))},
                    )
                except Exception:
                    pass
            else:
                globals()["econ"].give(econ_st, src_cid, good, taken_u)
                if paid_d > 0 and owner_title:
                    # the sale is undone: the folk and the Count give back what each was paid
                    r_dues = (mt.market_dues(paid_d, mt.dues_mult(conn, fin_st, o_title_w, src_cid), DUES_DIVISOR)
                              if o_title_w else 0)
                    purse.transfer(conn, (purse.FOLK, src_cid), (purse.TITLE, owner_title), paid_d - r_dues,
                                   f"Refund cog purchase of {_good_word(good)}",
                                   key=f"cog_buy_refund|{cog_id}|{d_ord}", day_ord=d_ord, econ_st=econ_st)
                    if r_dues and o_title_w != owner_title:
                        purse.transfer(conn, (purse.TITLE, o_title_w), (purse.TITLE, owner_title), r_dues,
                                       f"Refund cog purchase of {_good_word(good)}",
                                       key=f"cog_buy_refund_dues|{cog_id}|{d_ord}", day_ord=d_ord)
            continue
        if paid_d > 0:
            gold_delta -= int(paid_d)
        existing_ids.add(trip_id)
        away.add(master_cid)
        cog_rec["trip"] = trip_id
        flying[dst_cid] = flying.get(dst_cid, 0) + int(cargo["dest_pay_d"])
        journeys.append(row)
        spawned.append(trip_id)
        t_line = f"Your cog has set sail from {_county_name(conn, src_cid)} for {_county_name(conn, dst_cid)} with {_good_word(good)}."
        tidings.append(t_line)
        _tell(fin_st, t_line)

    # 2. Merchant cogs & 3. Outland cogs
    if ports_map:
        m_spawned = _spawn_merchant_cogs(
            conn, econ_st, ports_map, blockaded, week, d_ord, journeys, existing_ids, away, fin_st=fin_st
        )
        spawned.extend(m_spawned)
        o_spawned = _spawn_outland_cogs(
            conn, econ_st, ports_map, blockaded, d, week, d_ord, journeys, existing_ids, away
        )
        spawned.extend(o_spawned)

    if spawned:
        _save_journeys(conn, journeys)
    if own_econ:
        globals()["econ"].save(conn, econ_st)
    if own_fin:
        _save_fin_state(conn, fin_st)

    return {
        "lines": lines,
        "gold_delta": gold_delta,
        "tidings": tidings,
        "spawned": spawned,
    }


def view(conn, econ, title_id) -> dict:
    """Trade-tab view of `title_id`'s commissioned cogs (mirrors `carts.view`)."""
    econ_st, _ = _active_econ(conn, econ)
    ports_map = sea_lanes.ports(conn)
    owner_cid = _holder_of_title(conn, title_id)
    held_cids = set(_held_counties_of(conn, owner_cid, title_id))
    journeys_by_trip = {
        str(j.get("trip_id") or ""): j
        for j in _journeys(conn)
        if isinstance(j, dict) and j.get("trip_id") and not j.get("dissolved")
    }

    cogs_out = []
    for cog_id, rec in sorted((econ_st.get("cogs") or {}).items()):
        if not isinstance(rec, dict):
            continue
        if title_id and rec.get("owner_title") != title_id and rec.get("owner_cid") != owner_cid:
            continue
        port_sid = str(rec.get("port") or "")
        port_name = _settlement_name(conn, port_sid) if port_sid else ""
        master_cid = str(rec.get("master") or "")
        alive, avail, master_name = _char_status(conn, master_cid) if master_cid else (False, False, "")
        trip_id = str(rec.get("trip") or "")
        j = journeys_by_trip.get(trip_id) if trip_id else None

        if not alive or not avail or not master_cid:
            state_str = "idle_no_master"
            where_str = port_name
            good_str = ""
            units_val = 0.0
        elif j is not None:
            cg = j.get("cargo") or {}
            if j.get("kind") == RETURN_KIND:
                state_str = "returning"
                where_str = _county_name(conn, (ports_map.get(port_sid) or {}).get("county") or "") or port_name
                good_str = ""
                units_val = 0.0
            else:
                state_str = "out"
                where_str = _county_name(conn, str(cg.get("dest_county") or "")) or _settlement_name(conn, str(j.get("to") or ""))
                good_str = str(cg.get("good") or "")
                units_val = round(float(cg.get("units") or 0.0), 2)
        else:
            state_str = "home"
            where_str = port_name
            good_str = ""
            units_val = 0.0

        cogs_out.append({
            "id": cog_id,
            "port": port_sid,
            "port_name": port_name,
            "master": master_cid if alive else "",
            "master_name": master_name if alive else "",
            "carter": master_cid if alive else "",
            "carter_name": master_name if alive else "",
            "state": state_str,
            "where": where_str,
            "good": good_str,
            "units": units_val,
            "last": dict(rec.get("last") or {}),
            "runs": int(rec.get("runs") or 0),
            "earned_d": int(rec.get("earned_d") or 0),
            # a cog can be sold only at its quay and idle (comb f12): the Trade tab's chip
            "sellable": state_str in ("home", "idle_no_master"),
            "sale_d": COG_COST_D // 2,
        })

    port_counties = {info.get("county") for info in ports_map.values() if info.get("county") in held_cids}
    cap = max(1, len(port_counties)) if port_counties else (COG_CAP if ports_map else 0)
    return {
        "cap": cap,
        "cost_d": COG_COST_D,
        "upkeep_d": COG_UPKEEP_D,
        "cogs": cogs_out,
    }


def sell(conn, pid, title_id, cog_id, econ_st=None):
    """Sell the lord's cog at its quay for half its cost (`COG_COST_D // 2`; comb f12, 10-25) -
    the way `carts.sell` sells a wain, but the buyers are the port county's MERCHANTS: they pay
    out of their own purses (each keeps COG_SALE_KEEP_D), richest first, and only what none of
    them can spare is made up by the county's folk, partially. Real coin through `purse.transfer`
    to the owner's title: nothing is minted, and a poor port simply pays less. Refused while the
    cog is out on a voyage or a return (a cog at sea is not at a quay). The shipmaster stays a
    resident. -> {ok, cog_id, refund_d, from_merchants_d, from_folk_d, cogs} | {ok False, reason,
    error, cogs}. `econ_st` is the caller's econ state when it holds one (a probe), else the saved
    one is loaded and saved here."""
    econ_st, own_econ = _active_econ(conn, econ_st)

    def refused(reason, error):
        return {"ok": False, "reason": reason, "error": error, "cogs": view(conn, econ_st, title_id)}

    rec = (econ_st.get("cogs") or {}).get(cog_id)
    if not isinstance(rec, dict):
        return refused("no_such_cog", "No such cog.")
    owner_title = str(rec.get("owner_title") or "")
    cog_holder = _holder_of_title(conn, owner_title) if owner_title else ""
    if pid:
        mine = bool(cog_holder) and cog_holder == pid
    else:
        holder = _holder_of_title(conn, title_id) if title_id else ""
        mine = bool(cog_holder) and (owner_title == title_id or (bool(holder) and cog_holder == holder))
    if not mine:
        return refused("not_yours", "That cog is not yours.")
    trip_id = str(rec.get("trip") or "")
    live = next((j for j in _journeys(conn)
                 if isinstance(j, dict) and not j.get("dissolved")
                 and ((trip_id and j.get("trip_id") == trip_id)
                      or str(j.get("cog_id") or (j.get("cargo") or {}).get("cog_id") or "") == cog_id)),
                None)
    if trip_id or live is not None:
        return refused("cog_out", "Cannot sell a cog while it is at sea.")

    port_sid = str(rec.get("port") or "")
    county = str(rec.get("county") or (sea_lanes.ports(conn).get(port_sid) or {}).get("county") or "")
    price = COG_COST_D // 2
    key = f"cogsale|{cog_id}|{int(rec.get('commissioned_day') or 0)}"
    day_ord = _clock(conn)[0]
    got_m = got_f = 0
    if owner_title and price > 0:
        from db import ruler_ai
        pool = [(cid, m) for cid, m in ruler_ai._merchant_purses(conn, econ_st).items()
                if county and m.get("county") == county]
        for cid, m in sorted(pool, key=lambda kv: (-int(kv[1]["gold"]), kv[0])):
            give = min(price - got_m, int(m["gold"]) - COG_SALE_KEEP_D)
            if give <= 0:
                continue
            got_m += purse.transfer(conn, (purse.CHAR, cid), (purse.TITLE, owner_title), give,
                                    "Sold cog", partial=True, key=f"{key}|{cid}",
                                    day_ord=day_ord, econ_st=econ_st)
            if got_m >= price:
                break
        if got_m < price and county in (econ_st.get("counties") or {}):
            got_f = purse.transfer(conn, (purse.FOLK, county), (purse.TITLE, owner_title),
                                   price - got_m, "Sold cog", partial=True, key=f"{key}|folk",
                                   day_ord=day_ord, econ_st=econ_st)
    (econ_st.get("cogs") or {}).pop(cog_id, None)
    # The "cog" work stands in the port county's works book while any cog of that county does
    # (finance_works charges its repair upkeep and refuses a second build). A sold cog's work goes
    # with it, as _founder_cog's does (fix2 E3) - unless another cog still sails from that county.
    if county and not any(
            isinstance(o, dict) and str(o.get("county") or (sea_lanes.ports(conn).get(
                str(o.get("port") or "")) or {}).get("county") or "") == county
            for o in (econ_st.get("cogs") or {}).values()):
        try:
            from db import finance_works as fw
            works = fw.works_of(fw._county_blob(conn, county))
            if isinstance(works.get("built"), dict) and "cog" in works["built"]:
                works["built"].pop("cog", None)
                fw._save_works(conn, county, works)
        except Exception:
            pass
    _log_cog(econ_st, {"cog_id": cog_id, "master": str(rec.get("master") or ""), "port_county": county,
                       "port_sid": port_sid, "good": "", "units": 0.0,
                       "sold_d": int(got_m + got_f), "day": int(day_ord)})
    if own_econ:
        econ.save(conn, econ_st)
    return {"ok": True, "cog_id": cog_id, "refund_d": int(got_m + got_f),
            "from_merchants_d": int(got_m), "from_folk_d": int(got_f),
            "cogs": view(conn, econ_st, title_id)}
