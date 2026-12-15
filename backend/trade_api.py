"""
Trade endpoints (finances epic M2) — the counter the TradePanel talks to.

Wire-up (main.py, after finance_api):
    import trade_api
    trade_api.configure(conn)
    app.include_router(trade_api.router)
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from db import finance_engine, finance_model, lodging, trade_engine

router = APIRouter()

_conn = None


def configure(conn):
    global _conn
    _conn = conn
    lodging.configure(conn)     # the inn ledger's default connection


def _player_id():
    from db import passage
    pid = passage.player_id(_conn)
    if pid:
        return pid
    res = _conn.execute(
        "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    if res.has_next():
        return res.get_next()[0]
    raise HTTPException(status_code=404, detail="No player character")


IN_SHOP_REASON = "You must be in the shop."


def _lord_spot(pid):
    """The node the lord stands at: the live room map first (what the pulse and the tiers move him
    on), else his LOCATED_IN edge (player_api._lord_spot's rule)."""
    loc = (_live_locations() or {}).get(pid)
    if loc:
        return loc
    try:
        res = _conn.execute("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                            "RETURN l.id ORDER BY l.id LIMIT 1", {"id": pid})
        return res.get_next()[0] if res.has_next() else None
    except Exception:
        return None


def _refused_outside(pid, structure_id):
    """SHOPPING HAPPENS INSIDE THE SHOP (user 11-11): None when the lord stands in this shop (the
    structure or a room it contains; a Market's street too, for its stalls), else the refusal
    envelope. The HTTP layer's gate only: trade_engine and the probes that call it directly stand
    outside it."""
    if trade_engine.lord_at_counter(_conn, structure_id, _lord_spot(pid)):
        return None
    return {"ok": False, "reason": IN_SHOP_REASON, "not_here": True}


@router.get("/api/trade/shop/{structure_id}")
def get_shop(structure_id: str, stall_id: str | None = None, keeper_cid: str | None = None):
    pid = _player_id()
    return _refused_outside(pid, structure_id) or trade_engine.counter_view(
        _conn, pid, structure_id, stall_id=stall_id, keeper_cid=keeper_cid)


class BuyBody(BaseModel):
    structure_id: str
    good_key: str
    stall_id: str | None = None
    keeper_cid: str | None = None


class SellBody(BaseModel):
    structure_id: str
    item_id: str
    stall_id: str | None = None
    keeper_cid: str | None = None


class InspectMeasuresBody(BaseModel):
    structure_id: str
    stall_id: str
    keeper_cid: str | None = None


def _stow_provisions(pid, units=1):
    """A bought person-day of provisions goes to the active journey's sacks,
    else the home larder. Returns a note, or None when there is nowhere."""
    try:
        import tick_engine
        journeys = tick_engine._load_journeys()
        for j in journeys:
            if j.get("v") == 2 and j.get("is_player"):
                cap = int(j.get("provision_cap", 0) or 0)
                have = int(j.get("provisions", 0) or 0)
                j["provisions"] = min(have + units, cap) if cap else have + units
                tick_engine._save_journeys(journeys)
                return "packed into the road sacks"
    except Exception as exc:
        print(f"[trade] journey stow skipped: {exc}")
    try:
        row = _conn.execute(
            "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id, t.tier ORDER BY t.id LIMIT 1", {"p": pid})
        if row.has_next():
            tid, tier = row.get_next()
            seat = finance_engine._seat_fort(_conn, tid)
            if seat:
                from db import econ
                tier_n = finance_model.HOUSEHOLD_TIER.get(tier, 2)
                with econ.mutate(_conn) as st:
                    finance_engine.larder_of(_conn, seat, tier_n, econ=st)
                    econ.barn_give(st, seat, "grain_sack", float(units) / 25.0, conn=_conn)
                return "sent to the castle larder"
    except Exception as exc:
        print(f"[trade] larder stow skipped: {exc}")
    return None


@router.post("/api/trade/buy")
def post_buy(body: BuyBody):
    no = _refused_outside(_player_id(), body.structure_id)
    if no:
        return no
    r = trade_engine.buy(_conn, _player_id(), body.structure_id, body.good_key,
                         stall_id=body.stall_id, keeper_cid=body.keeper_cid)
    if r.get("ok") and body.good_key == "provisions_day":
        note = _stow_provisions(_player_id(), 1)
        r["note"] = f"One person-day of provisions — {note}." if note else \
            "Provisions bought — though with no journey and no larder, they ride in the satchel as goodwill."
    return r


@router.post("/api/trade/sell")
def post_sell(body: SellBody):
    no = _refused_outside(_player_id(), body.structure_id)
    if no:
        return no
    return trade_engine.sell(_conn, _player_id(), body.structure_id, body.item_id,
                             stall_id=body.stall_id, keeper_cid=body.keeper_cid)


@router.post("/api/trade/inspect_measures")
def post_inspect_measures(body: InspectMeasuresBody):
    """Test a market stall's weights & measures (gated on live proximity and standing)."""
    from db import market_crimes
    pid = _player_id()
    no = _refused_outside(pid, body.structure_id)
    if no:
        return {**no, "found": False, "deed": None, "case": None}
    return market_crimes.inspect_stall_measures(
        _conn, pid, body.structure_id, body.stall_id, body.keeper_cid, locations=_live_locations())


@router.get("/api/trade/market_board/{settlement_id}")
def get_market_board(settlement_id: str):
    """Market cross notice board & wholesale bulk lots for `settlement_id`."""
    from db import market_stalls
    res = market_stalls.market_board_view(_conn, _player_id(), settlement_id)
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("reason") or "not found")
    return res


class CommissionBody(BaseModel):
    """`sid` (the design's name) or `structure_id` (what buy and sell send): either names the shop.
    `spec`: a cloth order {g, fabric?, pattern?, dye?, dye2?, trim?, params?}; a smith's order is {g}.
    `quote` true prices the order and moves nothing."""
    sid: str | None = None
    structure_id: str | None = None
    spec: dict = {}
    quote: bool = False


class CollectBody(BaseModel):
    sid: str | None = None
    structure_id: str | None = None
    order_id: str


def _shop_id(body):
    return body.sid or body.structure_id or ""


@router.post("/api/trade/commission")
def post_commission(body: CommissionBody):
    """Order a garment made to measure (db/commissions.py): half is paid now into the shop's till,
    half on collection. -> {ok, order_id, price, price_s, paid, paid_s, balance, due_day, due_date,
    phrase} | {ok: false, reason}; with `quote` the same without an order id and with nothing moved."""
    from db import commissions
    no = _refused_outside(_player_id(), _shop_id(body))
    if no:
        return no
    return commissions.commission(_conn, _player_id(), _shop_id(body), body.spec, quote=body.quote)


@router.post("/api/trade/collect")
def post_collect(body: CollectBody):
    """Collect a ready order: -> {ok, item_id, paid, paid_s, name} | {ok: false, reason}."""
    from db import commissions
    no = _refused_outside(_player_id(), _shop_id(body))
    if no:
        return no
    return commissions.collect(_conn, _player_id(), _shop_id(body), body.order_id)


class RoundBody(BaseModel):
    structure_id: str


@router.post("/api/trade/round")
def post_round(body: RoundBody):
    """Stand the taproom a round — coin into goodwill, witnessed (M5)."""
    no = _refused_outside(_player_id(), body.structure_id)
    if no:
        return no
    return trade_engine.stand_round(_conn, _player_id(), body.structure_id)


class VenueRoomBody(BaseModel):
    structure_id: str
    # One of db.lodging.LODGINGS ("loft" | "lord_private" | "all_private" |
    # "best"), or the name of a room ("Common Loft", "Best Chamber", "The Rose
    # Chamber"). A room name wins when both are sent.
    lodging: str | None = None
    room_name: str | None = None
    # {cid: room_name}: where each of his party sleeps (the lord's own room
    # among them). Omitted: the company is placed by rank (lodging.default_placement).
    placement: dict[str, str] | None = None


@router.get("/api/venue/rooms/{structure_id}")
def get_venue_rooms(structure_id: str):
    """What the counter's room picker shows (Living Inn, the client's "Take a
    room..."): every bed a guest may rent at this house tonight — the Common
    Loft, each guest chamber, the Best Chamber — at the house's own price
    (lodging.unit_prices: place and quality) and at the rate THIS keeper asks
    of him (lodging.gentry_for, the same read POST /api/venue/room prices by,
    so the quote is what the till takes); whether each is free, whether the
    player already holds it, and his purse. Read-only; the booking itself
    is POST /api/venue/room. 404 when the structure is no inn."""
    facts = lodging.inn_facts(_conn, structure_id)
    if not facts:
        raise HTTPException(status_code=404, detail="no such inn")
    pid = _player_id()
    # (review 2026-11-12) the SAME footing place_company charges: a booking he
    # already holds here fixes it (change_stay's rule); else the keeper's read of
    # him with his company counted as the train that rides in with him
    own_bk = [b for b in lodging.bookings_for(structure_id, conn=_conn)
              if b.get("renter_cid") == pid]
    if own_bk:
        gentry = any(b.get("gentry") for b in own_bk)
    else:
        gentry = bool(lodging.gentry_for(
            _conn, structure_id, pid,
            party=[pid] + list(lodging.company_here(_conn, pid, structure_id)),
            locations=_live_locations()))
    unit = lodging.unit_prices(_conn, structure_id, facts["grade_mult"], gentry)
    mine = {b["room_name"] for b in lodging.stays_of(structure_id, pid, conn=_conn)}
    held = set(facts["held"])
    rooms = facts["rooms"]
    out = []

    def row(name, kind, service):
        price = int(unit[service])
        out.append({"name": name, "kind": kind, "price": price,
                    "price_s": lodging.money(price),
                    # the loft lets beds, not the room: never "taken"
                    "free": kind == "loft" or name not in held or name in mine,
                    "mine": name in mine})

    if rooms["loft"]:
        row(rooms["loft"], "loft", "bed_loft")
    for name in rooms["private"]:
        row(name, "chamber", "room_private")
    if rooms["best"]:
        row(rooms["best"], "best", "room_best")
    bal = int(lodging.purse.balance(_conn, (lodging.purse.CHAR, pid)) or 0)
    try:
        party = lodging.party_view(_conn, pid, structure_id, facts, unit)
    except Exception as exc:
        print(f"[trade_api] party view skipped for {structure_id}: {exc}")
        party = []
    return {"ok": True, "structure_id": structure_id, "kind": facts["kind"],
            "sign_name": facts["sign_name"],
            "sign_known": bool(lodging.sign_known(_conn, pid, structure_id=structure_id)),
            "rooms": out, "gentry": gentry,
            "purse": bal, "purse_s": lodging.money(bal), "until": "noon",
            "party": party}


@router.post("/api/venue/room")
def post_venue_room(body: VenueRoomBody):
    """Take a room at an inn, on foot, at the counter (Living Inn epic, phase
    G): books the PLAYER from now to the next noon at the house's price (place
    and quality) and pays the innkeeper's till. Returns the booking and the
    room. 403 when he does not stand inside that venue, 409 when the room is
    held, 402 when the purse cannot meet the price, 404 for no such inn."""
    res = lodging.rent_at_counter(
        _conn, _player_id(), body.structure_id,
        lodging=body.lodging, room_name=body.room_name, placement=body.placement,
        locations=_live_locations())
    if not res.get("ok"):
        raise HTTPException(status_code=int(res.get("code") or 409), detail={
            "reason": "refused", "message": res.get("reason")})
    return res


class DiceBody(BaseModel):
    opponent_cid: str
    stake: int
    # Loaded dice are the COVERT lane (a cheat that may be found out), never a
    # challenge: see db/dice.py.
    loaded: bool = False


@router.post("/api/venue/dice")
def post_venue_dice(body: DiceBody):
    """Hazard at a tavern table (Living Inn epic, phase H): three throws of 2d6
    each against a patron or the house's staff in the lord's own venue room,
    for a stake bounded by BOTH purses. Always HTTP 200 with the game's own
    envelope — a refusal (not at a table, a child, the lord's own household,
    a purse too short, an opponent with nothing to stake: `declined`) is
    {ok: false, reason, max_stake?} and moved nothing.

    Played: {ok, throws_you, throws_them (lists of [d1, d2]), total_you,
    total_them, rethrow, winner "you"|"them"|"push", stake, moved (pence that
    changed hands), net (signed, the lord's side), loaded, noticed, caught
    (the confrontation's EntryEvent when loaded dice were found out — the
    stake is forfeit — else null), reason, narration, opponent {cid, name},
    minutes, current_date, current_time, events}. The factual outcome is
    recorded into the room's transcript (db/dice.record)."""
    import mainref
    from db import dice
    pid = _player_id()
    locs = _live_locations()
    res = dice.hazard(_conn, pid, body.opponent_cid, body.stake,
                      bool(body.loaded), locations=locs)
    if res.get("ok"):
        dice.finish(_conn, mainref.live_main(), pid, res, locations=locs)
    return res


# ---------------------------------------------------------------------------
# The stables as a place (Living Towns, db/stables.py): a horse kept for the night. Buying and
# selling a horse are the ordinary counter (/api/trade/buy|sell); these are the livery.
# ---------------------------------------------------------------------------

class StableBody(BaseModel):
    item_id: str = ""


def _coin_of(pid):
    r = _conn.execute("MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)", {"id": pid})
    return int(r.get_next()[0]) if r.has_next() else 0


@router.get("/api/stables/state")
def get_stables_state():
    """What the stabling he stands in offers: {here, open, reason, town, name, fee, horses, kept,
    elsewhere, purse}."""
    from db import stables
    pid = _player_id()
    return stables.state_for(_conn, pid, _lord_spot(pid))


@router.post("/api/stables/stable")
def post_stables_stable(body: StableBody):
    """Leave a horse of his with the stablemaster for the night (4d to his purse)."""
    from db import stables
    pid = _player_id()
    r = stables.stable_horse(_conn, pid, _lord_spot(pid), body.item_id)
    return {**r, "coin": _coin_of(pid)}


@router.post("/api/stables/collect")
def post_stables_collect(body: StableBody):
    """Take a stabled horse back, the nights beyond the first paid to the stablemaster."""
    from db import stables
    pid = _player_id()
    r = stables.collect_horse(_conn, pid, _lord_spot(pid), body.item_id)
    return {**r, "coin": _coin_of(pid)}


class StableRenameBody(BaseModel):
    item_id: str = ""
    name: str = ""
    new_name: str = ""


@router.post("/api/stables/rename")
def post_stables_rename(body: StableRenameBody):
    from db import stables
    iid = (body.item_id or "").strip()
    return stables.rename_horse(_conn, _player_id(), iid, body.name or body.new_name) if iid else {"ok": False, "reason": "Choose a horse to rename."}


@router.post("/api/stables/primary")
def post_stables_primary(body: StableBody):
    from db import stables
    iid = (body.item_id or "").strip()
    return stables.set_primary_mount(_conn, _player_id(), iid) if iid else {"ok": False, "reason": "Choose a horse to make your primary mount."}


@router.post("/api/stables/hire")
def post_stables_hire():
    from db import stables
    pid = _player_id()
    return {**stables.hire_horse(_conn, pid, _lord_spot(pid)), "coin": _coin_of(pid)}


@router.post("/api/stables/return_hired")
def post_stables_return_hired(body: StableBody):
    from db import stables
    pid, iid = _player_id(), (body.item_id or "").strip()
    r = stables.return_hired_horse(_conn, pid, iid, _lord_spot(pid)) if iid else {"ok": False, "reason": "Choose a hired horse to return."}
    return {**r, "coin": _coin_of(pid)}


# ---------------------------------------------------------------------------
# The mill measure (Living Towns M2, db/mill_counter.py): watch the miller's
# scales once per mill per game day. Flour buying/selling uses /api/trade/*.
# ---------------------------------------------------------------------------

class MillMeasureBody(BaseModel):
    structure_id: str | None = None
    sid: str | None = None


@router.get("/api/mill/state")
def get_mill_state(structure_id: str | None = None, sid: str | None = None):
    """Whether the lord can watch the mill's measure right now, and why not."""
    from db import mill_counter
    pid = _player_id()
    target = (structure_id or sid or "").strip()
    if not target:
        spot = _lord_spot(pid)
        target = (trade_engine._structure_of_room(_conn, spot) or "") if spot else ""
    no = _refused_outside(pid, target)
    if no:
        return {**no, "here": False, "can_watch": False}
    return mill_counter.state_for(_conn, pid, target, locations=_live_locations())


@router.post("/api/mill/measure")
def post_mill_measure(body: MillMeasureBody | None = None):
    """Watch the measure inside this mill (once per mill per game day)."""
    from db import mill_counter
    pid = _player_id()
    target = ((body.structure_id or body.sid or "") if body else "").strip()
    if not target:
        spot = _lord_spot(pid)
        target = (trade_engine._structure_of_room(_conn, spot) or "") if spot else ""
    no = _refused_outside(pid, target)
    if no:
        return {
            **no,
            "found": False,
            "deed": None,
            "case": None,
            "own_county": False,
        }
    return mill_counter.watch_measure(_conn, pid, target, locations=_live_locations())


class WorkSiteBody(BaseModel):
    site_id: str | None = None
    county_id: str | None = None
    choice: str = ""

class WorkAbandonedBody(BaseModel):
    county_id: str
    index: int = 0
    action: str

def _site_locations(pid):
    locs = _live_locations()
    if isinstance(locs, dict) and locs.get(pid): return locs
    spot = _lord_spot(pid)
    return {pid: spot} if spot else (locs if isinstance(locs, dict) else {})

@router.get("/api/works/site/state")
def get_works_site_state(site_id: str = "", county_id: str = ""):
    from db import construction_jobs
    pid = _player_id()
    locs = _site_locations(pid)
    sid, cid = (site_id or "").strip(), (county_id or "").strip()
    return construction_jobs.site_state(_conn, pid, sid or cid or (locs.get(pid) or ""), locations=locs, county_id=cid)

@router.post("/api/works/site/inspect")
def post_works_site_inspect(body: WorkSiteBody | None = None):
    from db import construction_jobs, poi_reports
    pid = _player_id()
    locs = _site_locations(pid)
    raw_sid = (body.site_id or "").strip() if body else ""
    raw_cid = (body.county_id or "").strip() if body else ""
    target = raw_sid or raw_cid or (locs.get(pid) or "")
    res = construction_jobs.inspect_site(_conn, pid, target, locations=locs, county_id=raw_cid)
    if res.get("ok"):
        try:
            st = construction_jobs.site_state(_conn, pid, target, locations=locs, county_id=raw_cid)
            cid = str(st.get("county_id") or "")
            vloc = next((x for x in (raw_sid, st.get("site_id"), st.get("place_id"), locs.get(pid)) if x and str(x) != cid), "")
            if vloc: poi_reports.record_self_visit(_conn, pid, vloc)
        except Exception as exc: print(f"[poi_reports] site inspect visit skipped: {exc}")
    return res

@router.post("/api/works/site/injury")
def post_works_site_injury(body: WorkSiteBody):
    from db import construction_jobs
    pid = _player_id()
    raw_sid, raw_cid = (body.site_id or "").strip(), (body.county_id or "").strip()
    target = raw_sid or raw_cid or (_lord_spot(pid) or "")
    return construction_jobs.resolve_injury(_conn, pid, target, body.choice, county_id=raw_cid)

@router.post("/api/works/site/abandoned")
def post_works_site_abandoned(body: WorkAbandonedBody):
    from db import construction_jobs, finance_facts as ff, finance_works as fw
    pid, cid, act, idx = _player_id(), str(body.county_id or "").strip(), str(body.action or "").strip().lower(), int(body.index or 0)
    if act == "salvage": return construction_jobs.salvage_abandoned(_conn, pid, cid, index=idx)
    if act != "resume": return {"ok": False, "reason": "Choose salvage or resume."}
    ab = [a for a in (((fw._county_blob(_conn, cid) or {}).get("works") or {}).get("abandoned") or ()) if isinstance(a, dict)]
    if not (0 <= idx < len(ab)): return {"ok": False, "reason": "no_abandoned"}
    ent = ab[idx]
    r = _conn.execute("MATCH (h:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode {id: $c}) RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid, "c": cid})
    tid = r.get_next()[0] if r.has_next() else next((t for t, c, _n, _b in ff._held_counties(_conn, pid) if str(c) == cid), "")
    if not tid: return {"ok": False, "reason": "not_yours"}
    place_arg = ent.get("place_id") or ent.get("site_id") or None
    return fw.start_work(_conn, pid, tid, cid, str(ent.get("key") or ""), place_id=(None if place_arg == cid else place_arg), resume_index=idx)


class ReadBookBody(BaseModel):
    item_id: str


@router.get("/api/books")
def get_books():
    """The books the lord may read now, with progress (db/books.py): {ok, books: [{item_id,
    book_key, name, skill, subject, sittings, done, state: unread|started|read, can_read, reason}]}."""
    from db import books
    return {"ok": True, "books": books.readable_books(_conn, _player_id())}


@router.post("/api/books/read")
def post_books_read(body: ReadBookBody):
    """Sit to a book for one sitting (db/books.read_sitting): hours on the clock, no coin, the lesson
    on the last sitting once per title. {ok, reason?, item_id, name, sitting, sittings, finished,
    minutes, lesson: {skill, word, slug, rose, line} | null, line, clock}."""
    from db import books
    return books.read_sitting(_conn, _player_id(), body.item_id)


class PilgrimBody(BaseModel):
    site_id: str = ""; kind: str = "devotional"; style: str = "humble"; alms_d: int = 0; seek_absolution: bool = False; room_id: str = ""
class MonasteryBody(BaseModel):
    sid: str = ""; book_key: str = ""; job_id: str = ""; alms_d: int = 0; kin_cid: str = ""; act: str = ""; deed_id: str = ""; house_id: str = ""
class FranchiseBody(BaseModel):
    sid: str = ""; candidate_cid: str = ""; waive: bool = False

def _resolve_holy_site(pid, raw_site_id, locs):
    from db import holy_sites, location_chain
    hs, raw = holy_sites.sites_of(_conn) or {}, str(raw_site_id or "").strip()
    if raw in hs: return raw
    spot = raw or (locs or {}).get(pid) or ""
    return next((n for n, _t in location_chain._chain(_conn, spot) if n in hs), raw) if spot else ""

@router.get("/api/pilgrimage/state")
def get_pilgrimage_state(site_id: str = ""):
    from db import pilgrimage_vows as pv
    pid = _player_id(); locs = _site_locations(pid); sid = _resolve_holy_site(pid, site_id, locs)
    v = pv.vow_state_view(_conn, pid, site_loc_id=sid or None, locations=locs)
    avail = [{**s, "site_id": s["loc"], "county_id": s["county"]} for s in (v.get("available_sites") or ())]
    return {"ok": True, **v, "available_sites": avail, "site_id": sid or str((v.get("active_vow") or {}).get("site_loc_id") or "")}
@router.post("/api/pilgrimage/swear")
def post_pilgrimage_swear(body: PilgrimBody):
    from db import pilgrimage_vows as pv; pid = _player_id()
    return pv.swear_vow(_conn, pid, _resolve_holy_site(pid, body.site_id, _site_locations(pid)), kind=body.kind, style=body.style)
@router.post("/api/pilgrimage/complete")
def post_pilgrimage_complete(body: PilgrimBody):
    from db import pilgrimage_vows as pv; pid = _player_id(); locs = _site_locations(pid)
    return pv.complete_pilgrimage(_conn, pid, _resolve_holy_site(pid, body.site_id, locs), alms_d=int(body.alms_d or 0), seek_absolution=bool(body.seek_absolution), locations=locs)
@router.post("/api/pilgrimage/abandon")
def post_pilgrimage_abandon(body: PilgrimBody | None = None):
    from db import pilgrimage_vows as pv; pid = _player_id(); return pv.break_vow(_conn, pid, reason="abandoned", locations=_site_locations(pid))
@router.post("/api/pilgrimage/relic/steal")
def post_pilgrimage_relic_steal(body: PilgrimBody):
    from db import pilgrimage_vows as pv; pid = _player_id(); locs = _site_locations(pid)
    return pv.steal_shrine_relic(_conn, pid, _resolve_holy_site(pid, body.site_id, locs), (body.room_id or "").strip() or (locs.get(pid) or ""), locations=locs)

def _eligible_vow_kin(pid, m_faith):
    from db import death_engine, kin as _kin, monastery_life as ml, religion, religion_catalog as rc
    clergy = (rc.get(m_faith) or {}).get("clergy") or {}
    if rc.resolve_id(religion.religion_of(_conn, pid)[0] or "") != m_faith or not (clergy.get("monk") or clergy.get("nun")): return []
    cids = sorted(_kin.close_kin(_conn, pid, include_self=False))
    if not cids: return []
    vowed = lambda c: any(str(r).lower() in ml._VOW_ROLES for r in ((ml._one(_conn, "MATCH (x:Character {id: $c}) RETURN x.roles", {"c": str(c)}) or [()])[0] or ()))
    held = ml._rows(_conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, coalesce(t.succession_law, 'primogeniture') ORDER BY t.id", {"p": str(pid)})
    sole = {ln[0] for _t, law in held if len(ln := [c for c in death_engine.line_of_succession(_conn, str(pid), law) if not vowed(c)]) == 1}
    ruled = {str(r[0]) for r in ml._rows(_conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": cids})}
    wed = {str(r[0]) for r in ml._rows(_conn, "MATCH (c:Character)-[:MARRIED_TO]-(s:Character) WHERE c.id IN $ids AND coalesce(s.is_dead, false) = false RETURN DISTINCT c.id", {"ids": cids})}
    kids, sibs, pars, out, d_ord = _kin.children_of(_conn, pid), _kin.siblings_of(_conn, pid), _kin.parents_of(_conn, pid), [], ml._now(_conn)[1]
    for kcid, knm, kdead, kgen, kroles in ml._rows(_conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.name, ''), coalesce(c.is_dead, false), coalesce(c.gender, ''), c.roles ORDER BY c.id", {"ids": cids}):
        kcid, rlist = str(kcid), list(kroles or [])
        if kdead or "Player" in rlist or kcid in ruled or kcid in sole or kcid in wed or (set(rlist) & ml._RULER_ROLES) or any(str(r).lower() in ml._VOW_ROLES for r in rlist) or rc.resolve_id(religion.religion_of(_conn, kcid)[0] or "") != m_faith or ml._is_captive_or_minor(_conn, kcid, d_ord): continue
        if vrole := (clergy.get("nun") if str(kgen).lower().startswith("f") else clergy.get("monk")):
            out.append({"cid": kcid, "name": str(knm or kcid), "relation": "child" if kcid in kids else ("sibling" if kcid in sibs else ("parent" if kcid in pars else "kin")), "role": str(vrole)})
    return out

@router.get("/api/monastery/state")
def get_monastery_state(sid: str = ""):
    from db import monastery_life as ml
    pid = _player_id(); locs = _site_locations(pid)
    v = ml.monastery_state_view(_conn, pid, (sid or "").strip() or (locs.get(pid) or ""), locations=locs)
    if not v.get("ok"): return v
    sc = v.get("scriptorium") or {}
    sbooks = [{"key": c["book_key"], "label": c["title"], "price_d": c["price"], "days": c["days"]} for c in (v.get("catalog") or ())]
    orders = [{"id": str(it.get("id") or ""), "book_key": str((it.get("meta") or {}).get("book_key") or ""), "label": str((it.get("meta") or {}).get("title") or it.get("name") or ""),
               "status": "stalled" if sc.get("stalled") else str(it.get("state") or "queued"), "progress": round(min(1.0, int(it.get("done_min") or 0) / max(1, int(it.get("work_min") or 1))), 3)} for it in (sc.get("items") or ())]
    lbooks = [{"key": b["book_key"], "label": b["name"], "read": b.get("state") == "read", "done": b.get("done", 0), "sittings": b.get("sittings", 1)} for b in (v.get("library") or ())]
    return {**v, "sid": v["monastery_id"], "scriptorium_books": sbooks, "active_orders": orders, "library_books": lbooks, "can_hospitality": bool(v.get("present")), "eligible_kin": _eligible_vow_kin(pid, v["faith"])}
@router.post("/api/monastery/scriptorium/order")
def post_monastery_scriptorium_order(body: MonasteryBody):
    from db import monastery_life as ml; pid = _player_id()
    return ml.queue_scriptorium_copy(_conn, pid, body.sid, body.book_key, locations=_site_locations(pid))
@router.post("/api/monastery/scriptorium/cancel")
def post_monastery_scriptorium_cancel(body: MonasteryBody): from db import monastery_life as ml; return ml.cancel_scriptorium_copy(_conn, _player_id(), body.sid, job_id=body.job_id)
@router.post("/api/monastery/library/study")
def post_monastery_library_study(body: MonasteryBody):
    from db import monastery_life as ml; pid = _player_id()
    return ml.study_in_library(_conn, pid, body.sid, body.book_key, locations=_site_locations(pid))
@router.post("/api/monastery/hospitality")
def post_monastery_hospitality(body: MonasteryBody):
    from db import monastery_life as ml; pid = _player_id()
    return ml.monastery_hospitality(_conn, pid, body.sid, alms_d=int(body.alms_d or 0), locations=_site_locations(pid))
@router.post("/api/monastery/vows")
def post_monastery_vows(body: MonasteryBody):
    from db import monastery_life as ml; pid = _player_id()
    return ml.send_kin_to_vows(_conn, pid, body.kin_cid, body.house_id or body.sid, locations=_site_locations(pid))

@router.get("/api/hermitage/state")
def get_hermitage_state(sid: str = ""):
    from db import monastery_life as ml; pid = _player_id(); locs = _site_locations(pid)
    v = ml.hermitage_state_view(_conn, pid, (sid or "").strip() or (locs.get(pid) or ""), locations=locs)
    if not v.get("ok"): return v
    h = v.get("hermit") or {}; return {**v, "sid": v["hermitage_id"], "hermit_cid": h.get("id") or None, "hermit_name": h.get("name") or None}
@router.post("/api/hermitage/act")
def post_hermitage_act(body: MonasteryBody):
    from db import monastery_life as ml; pid = _player_id(); locs = _site_locations(pid)
    if body.act == "confession" and body.deed_id:
        try:
            return ml.hermitage_act(_conn, pid, body.sid, body.act, alms_d=int(body.alms_d or 0), locations=locs, deed_id=body.deed_id)
        except TypeError:
            pass
    return ml.hermitage_act(_conn, pid, body.sid, body.act, alms_d=int(body.alms_d or 0), locations=locs)

@router.get("/api/franchise/state")
def get_franchise_state(sid: str = "", county_id: str = ""):
    from db import keeper_franchises as kf, sites; pid = _player_id(); held = set(sites.counties_held(_conn, pid))
    v = kf.franchise_state_view(_conn, pid, struct_id=(sid or "").strip() or None, county_id=(county_id or "").strip() or None)
    _norm = lambda r: ({**r, "sid": r["struct_id"], "own_county": bool(r.get("county_id") and r["county_id"] in held), "candidates": [{**c, "fine_d": int(c.get("entry_fine_d") or 0)} for c in (r.get("candidates") or ())]} if isinstance(r, dict) and "struct_id" in r else r)
    return {**v, "vacancies": [_norm(x) for x in (v.get("vacancies") or ())]} if "vacancies" in v else _norm(v)
@router.post("/api/franchise/claim")
def post_franchise_claim(body: FranchiseBody):
    from db import keeper_franchises as kf; pid = _player_id()
    return kf.claim_marginal_poi(_conn, pid, body.sid, locations=_site_locations(pid))
@router.post("/api/franchise/appoint")
def post_franchise_appoint(body: FranchiseBody):
    from db import keeper_franchises as kf, sites, workplace; pid = _player_id(); meta = kf._struct_meta(_conn, body.sid)
    if not meta: return {"ok": False, "reason": "No structure stands there."}
    if not body.candidate_cid or body.candidate_cid == pid: return {"ok": False, "reason": "Choose a living subject to appoint."}
    if not meta["county_id"] or meta["county_id"] not in set(sites.counties_held(_conn, pid)): return {"ok": False, "reason": "Only the county's lord may appoint a keeper."}
    if meta["tier"] not in (1, 2) or meta["blob"].get("charter_category") == "Residential" or meta["kind"] in workplace.RESIDENTIAL_SUBCATS or meta["kind"] in ("Keep", "") or kf.is_religious_structure(meta["blob"], meta["kind"]):
        return {"ok": False, "reason": "This building cannot be granted as a secular keeper post."}
    if not kf.is_structure_vacant(_conn, meta["sid"]): return {"ok": False, "reason": "This site already has a living keeper."}
    cand = next((c for c in kf.list_candidates(_conn, meta["county_id"], meta["sid"], meta["kind"], meta["role"], limit=12) if c["cid"] == body.candidate_cid), None)
    if cand is None: return {"ok": False, "reason": "That soul is not an eligible local candidate for this post."}
    fine_d = 0 if (body.waive or meta["tier"] != 1) else int(cand["entry_fine_d"])
    res = kf.apply_franchise_grant(_conn, pid, meta["sid"], body.candidate_cid, fine_d=fine_d, waive=bool(body.waive or meta["tier"] != 1))
    return {**res, "paid": int(res.get("paid_d") or 0), "fine_d": fine_d} if res.get("ok") else res


class OutlawBody(BaseModel):
    sid: str = ""; mode: str = ""; pence: int = 0; action: str = ""; item_id: str = ""; county_id: str = ""
class LighthouseBody(BaseModel):
    sid: str = ""; days: int | None = 14; order_keeper: bool = False
class ShipwreckBody(BaseModel):
    poi_id: str = ""; wid: str = ""; action: str = ""

def _resolve_struct_sid(raw_sid, pid, locs):
    from db import location_chain
    s = str(raw_sid or "").strip() or str((locs or {}).get(pid) or "")
    if not s: return ""
    return next((n for n, t in location_chain._chain(_conn, s) if t == "Structure" and not str(n).endswith("_scene")), s)

@router.get("/api/outlaw/state")
def get_outlaw_state(sid: str = ""):
    from db import outlaw_sites as os_mod
    pid = _player_id(); locs = _site_locations(pid)
    return os_mod.outlaw_site_view(_conn, pid, _resolve_struct_sid(sid, pid, locs), locations=locs)
@router.post("/api/outlaw/raid")
def post_outlaw_raid(body: OutlawBody):
    from db import outlaw_sites as os_mod
    pid = _player_id(); locs = _site_locations(pid)
    res = os_mod.raid_and_clear(_conn, pid, _resolve_struct_sid(body.sid, pid, locs), os_mod._today_ord(_conn), locations=locs)
    return {**res, "cleared": True, "dispersed_cids": list(res.get("dispersed") or ()), "dispersed": len(res.get("dispersed") or ())} if res.get("ok") else res
@router.post("/api/outlaw/parley")
def post_outlaw_parley(body: OutlawBody):
    from db import outlaw_sites as os_mod
    pid = _player_id(); locs = _site_locations(pid)
    res = os_mod.parley_bribe_or_extort(_conn, pid, _resolve_struct_sid(body.sid, pid, locs), body.mode, int(body.pence or 0), os_mod._today_ord(_conn), locations=locs)
    if not res.get("ok"): return res
    p = int(res.get("pence") or 0)
    return {**res, **({"paid": p} if res.get("mode") == "bribe" else {"collected": p})}
@router.post("/api/outlaw/fence")
def post_outlaw_fence(body: OutlawBody):
    from db import outlaw_sites as os_mod
    pid = _player_id(); locs = _site_locations(pid)
    res = os_mod.fence_trade(_conn, pid, _resolve_struct_sid(body.sid, pid, locs), body.action, body.item_id, int(body.pence or 0), os_mod._today_ord(_conn), locations=locs)
    return {**res, "paid": int(res.get("pence") or 0)} if res.get("ok") else res
@router.post("/api/outlaw/sweep")
def post_outlaw_sweep(body: OutlawBody):
    from db import outlaw_sites as os_mod
    pid = _player_id()
    return os_mod.reveal_via_marshal_sweep(_conn, pid, (body.county_id or "").strip(), os_mod._today_ord(_conn))

@router.get("/api/lighthouse/state")
def get_lighthouse_state(sid: str = ""):
    from db import maritime_pois as mp
    pid = _player_id(); locs = _site_locations(pid)
    return mp.lighthouse_state(_conn, (sid or "").strip() or (locs.get(pid) or ""), pid=pid, locations=locs)
@router.post("/api/lighthouse/supply")
def post_lighthouse_supply(body: LighthouseBody):
    from db import maritime_pois as mp
    pid = _player_id(); locs = _site_locations(pid)
    days = 14 if body.days is None else int(body.days)
    res = mp.supply_lighthouse(_conn, pid, (body.sid or "").strip() or (locs.get(pid) or ""), days=days, day_ord=mp._today_ord(_conn), locations=locs)
    return {**res, "paid": int(res.get("paid_d") or 0)} if res.get("ok") else res
@router.post("/api/lighthouse/douse")
def post_lighthouse_douse(body: LighthouseBody):
    from db import maritime_pois as mp
    pid = _player_id(); locs = _site_locations(pid)
    return mp.douse_lighthouse(_conn, pid, (body.sid or "").strip() or (locs.get(pid) or ""), order_keeper=bool(body.order_keeper), day_ord=mp._today_ord(_conn), locations=locs)
@router.post("/api/lighthouse/log")
def post_lighthouse_log(body: LighthouseBody):
    from db import maritime_pois as mp
    pid = _player_id(); locs = _site_locations(pid)
    res = mp.read_log_desk(_conn, pid, (body.sid or "").strip() or (locs.get(pid) or ""), day_ord=mp._today_ord(_conn), locations=locs)
    if not res.get("ok"): return res
    rc = list(res.get("revealed_coves") or ())
    crow = mp._one(_conn, "MATCH (l:LocationNode {id: $i}) RETURN coalesce(l.name, '') ORDER BY l.id LIMIT 1", {"i": rc[0]}) if rc else None
    cname = str(crow[0] or "") if crow else ""
    return {**res, "log_entries": res["entries"], "cove_revealed": bool(rc), "revealed_cove": (rc[0] if rc else None), "revealed_cove_name": (cname or None)}

@router.get("/api/shipwreck/state")
def get_shipwreck_state(poi_id: str = ""):
    from db import maritime_pois as mp
    pid = _player_id(); locs = _site_locations(pid)
    res = mp.shipwreck_state(_conn, pid, (poi_id or "").strip() or (locs.get(pid) or ""), locations=locs)
    if not res.get("ok"): return res
    wrecks = [{**w, "wid": w["wreck_id"], "county": w["county_id"]} for w in (res.get("wrecks") or ())]
    cargo = [{**c, "id": c["item_id"]} for c in (res.get("cargo") or ())]
    corpse = res.get("corpse")
    corpse_name = (str(corpse.get("name") or "") or None) if isinstance(corpse, dict) else None
    return {**res, "wrecks": wrecks, "cargo": cargo, "corpse_name": corpse_name}
@router.post("/api/shipwreck/act")
def post_shipwreck_act(body: ShipwreckBody):
    from db import maritime_pois as mp
    pid = _player_id(); locs = _site_locations(pid)
    return mp.resolve_shipwreck_on_site(_conn, pid, (body.poi_id or "").strip() or (locs.get(pid) or ""), (body.wid or "").strip(), (body.action or "").strip(), day_ord=mp._today_ord(_conn), locations=locs)


class WildVerbBody(BaseModel):
    sid: str = ""; good: str = ""; qty: int = 1; companion_cid: str | None = None
    act: str = ""; bribe_d: int | None = 0; item_key: str = ""
    action: str = ""; item_id: str = ""; partner_cid: str = ""
class EstateBody(BaseModel):
    fort_id: str = ""; feature: str = ""; companion_cid: str | None = None

def _resolve_wild_sid(raw_sid, pid, locs):
    from db import location_chain
    s = str(raw_sid or "").strip() or str((locs or {}).get(pid) or "")
    if not s: return ""
    chain = location_chain._chain(_conn, s)
    if s.endswith("_scene"):
        return next((n for n, t in chain if t in ("Crossing", "Mine")), s[:-6])
    if chain and chain[0][1] == "Room":
        for n, t in chain[1:]:
            if (t == "Structure" and not str(n).endswith("_scene")) or t in ("Crossing", "Mine"): return n
    return s

def _wild_resp(res):
    if not isinstance(res, dict) or not res.get("ok"): return res
    out = dict(res)
    if "sightings" in out:
        from db import econ_catalog as _ec_s
        raw = list(out.get("sightings") or ())
        out["sightings_raw"] = raw
        def _glabel(g): return _ec_s.good_name(g) if g in _ec_s.GOODS else str(g)
        out["sightings"] = [s if isinstance(s, str) else f"{s.get('name') or 'Traveller'} ({s.get('kind') or 'traveller'}{', ' + _glabel(s['good']) if s.get('good') else ''})" for s in raw if isinstance(s, (str, dict))]
    if "pence" in out: out.setdefault("paid_d", out["pence"]); out.setdefault("paid", out["pence"])
    if "poaching" in out: out.setdefault("poached", bool(out["poaching"]))
    for k in ("narration", "summary", "reason"):
        if out.get(k): out.setdefault("note", str(out[k])); break
    return out

@router.get("/api/wild/verbs/state")
def get_wild_verbs_state(sid: str = ""):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid)
    return wv.wild_verbs_view(_conn, pid, _resolve_wild_sid(sid, pid, locs), locations=locs)
@router.post("/api/wild/verbs/inspect")
def post_wild_verbs_inspect(body: WildVerbBody):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid)
    return _wild_resp(wv.inspect_extractive_tally(_conn, pid, _resolve_wild_sid(body.sid, pid, locs), wv._today_ord(_conn), locations=locs))
@router.post("/api/wild/verbs/requisition")
def post_wild_verbs_requisition(body: WildVerbBody):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid)
    return _wild_resp(wv.requisition_materials(_conn, pid, _resolve_wild_sid(body.sid, pid, locs), body.good, int(body.qty or 1), wv._today_ord(_conn), locations=locs))
@router.post("/api/wild/verbs/hunt")
def post_wild_verbs_hunt(body: WildVerbBody):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid)
    return _wild_resp(wv.wild_hunt(_conn, pid, _resolve_wild_sid(body.sid, pid, locs), companion_cid=body.companion_cid, day_ord=wv._today_ord(_conn), locations=locs))
@router.post("/api/wild/verbs/ranger")
def post_wild_verbs_ranger(body: WildVerbBody):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid)
    return _wild_resp(wv.ranger_intel(_conn, pid, _resolve_wild_sid(body.sid, pid, locs), wv._today_ord(_conn), locations=locs))
@router.post("/api/wild/verbs/crossing")
def post_wild_verbs_crossing(body: WildVerbBody):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid)
    return _wild_resp(wv.ferry_or_crossing_act(_conn, pid, _resolve_wild_sid(body.sid, pid, locs), body.act, bribe_d=int(body.bribe_d or 0), day_ord=wv._today_ord(_conn), locations=locs))
@router.post("/api/wild/verbs/barter")
def post_wild_verbs_barter(body: WildVerbBody):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid)
    return _wild_resp(wv.barter_buy(_conn, pid, _resolve_wild_sid(body.sid, pid, locs), body.item_key, wv._today_ord(_conn), locations=locs))
@router.post("/api/wild/verbs/stash")
def post_wild_verbs_stash(body: WildVerbBody):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid); sid = _resolve_wild_sid(body.sid, pid, locs)
    act = str(body.action or "").strip().lower()
    if act == "deposit": return _wild_resp(wv.stash_deposit(_conn, pid, sid, body.item_id, locations=locs))
    if act == "take": return _wild_resp(wv.stash_take(_conn, pid, sid, body.item_id, locations=locs))
    return {"ok": False, "reason": f"Unknown stash action: {body.action}."}
@router.post("/api/wild/verbs/rendezvous")
def post_wild_verbs_rendezvous(body: WildVerbBody):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid)
    return _wild_resp(wv.clandestine_rendezvous(_conn, pid, body.partner_cid, _resolve_wild_sid(body.sid, pid, locs), wv._today_ord(_conn), locations=locs))
@router.post("/api/wild/verbs/salvage")
def post_wild_verbs_salvage(body: WildVerbBody):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid)
    return _wild_resp(wv.clandestine_salvage(_conn, pid, _resolve_wild_sid(body.sid, pid, locs), wv._today_ord(_conn), locations=locs))
@router.post("/api/wild/verbs/shelter")
def post_wild_verbs_shelter(body: WildVerbBody):
    from db import wild_verbs as wv
    pid = _player_id(); locs = _site_locations(pid)
    return _wild_resp(wv.storm_shelter(_conn, pid, _resolve_wild_sid(body.sid, pid, locs), wv._today_ord(_conn), locations=locs))

def _resolve_estate_fort(raw_fort, pid, locs):
    fid = str(raw_fort or "").strip()
    if fid: return fid
    from db import location_chain
    return str(location_chain.fort_of_location(_conn, (locs or {}).get(pid) or "") or "")

@router.get("/api/estate/state")
def get_estate_state(fort_id: str = ""):
    from db import estate_yields as ey
    pid = _player_id(); locs = _site_locations(pid)
    return ey.estate_features_view(_conn, pid, _resolve_estate_fort(fort_id, pid, locs), locations=locs)
@router.post("/api/estate/act")
def post_estate_act(body: EstateBody):
    from db import estate_yields as ey
    pid = _player_id(); locs = _site_locations(pid)
    return _wild_resp(ey.estate_act(_conn, pid, _resolve_estate_fort(body.fort_id, pid, locs), body.feature, companion_cid=body.companion_cid, day_ord=ey._today_ord(_conn), locations=locs))


def _live_locations():
    """The live room map (who stands in which room), or None when the tick
    engine has none — rent_at_counter then reads the LOCATED_IN edge."""
    try:
        import tick_engine
        return tick_engine._get_locations()
    except Exception:
        return None
