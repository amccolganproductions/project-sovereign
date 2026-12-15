"""
Finance endpoints (finances epic M1) — the Coffers panel's data and the
treasury<->purse valve.

Wire-up (main.py, after finance_engine.configure):
    import finance_api
    finance_api.configure(conn)
    app.include_router(finance_api.router)
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from db import finance_engine

router = APIRouter()

_conn = None


def _post(path):
    """router.post that bumps the docket's epoch after the handler runs (a
    finance write may raise or settle a matter; the pulse count must never be
    stale after the lord's own act - matters epic). A failed handler bumps too:
    the state may have moved before it raised."""
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapped(*a, **kw):
            try:
                res = fn(*a, **kw)
                return _surface_bounced(res)
            except (ValueError, RuntimeError) as exc:
                msg = str(exc)
                if "short of the silver" in msg.lower() or "chest_shortfall" in msg.lower():
                    return {"ok": False, "reason": msg, "error": msg, "shortfall_discovered": True}
                raise
            finally:
                try:
                    from db import matters
                    matters.bump_epoch()
                except Exception as exc:
                    print(f"[matters] epoch bump skipped: {exc}")
        return router.post(path)(wrapped)
    return deco


def configure(conn):
    global _conn
    _conn = conn


def _player_id():
    res = _conn.execute(
        "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    if res.has_next():
        return res.get_next()[0]
    raise HTTPException(status_code=404, detail="No player character")


def _forward_book_fields(out):
    if not isinstance(out, dict): return out
    titles = out.get("titles") or []
    for t in titles:
        if isinstance(t, dict):
            t.setdefault("book_balance_d", int(t.get("treasury_d") or 0)); t.setdefault("book_reconciled_day", 0)
            t.setdefault("shortfall_known_d", 0); t.setdefault("shortfall_note", "")
    if titles and isinstance(titles[0], dict):
        for k in ("book_balance_d", "book_reconciled_day", "shortfall_known_d", "shortfall_note"): out[k] = titles[0].get(k)
    return out


_SHORT_COIN_CUES = ("short", "coffer", "coin", "gold", "silver", "treasury", "afford", "enough", "hold")


def _surface_bounced(res, title_id="", cost_d=0):
    if not isinstance(res, dict) or res.get("ok"): return res
    if res.get("shortfall_discovered") or res.get("reason") == "chest_shortfall":
        msg = str(res.get("error") or res.get("reason") or "The treasury chest is short of the books.")
        return {**res, "ok": False, "reason": msg, "error": msg, "shortfall_discovered": True}
    if title_id and any(c in str(res.get("reason") or res.get("error") or "").lower() for c in _SHORT_COIN_CUES):
        try:
            from db import statecraft_books as _sb
            actual, book_d = _sb.actual_title_gold(_conn, title_id), int(_sb.book_balance_of(_conn, title_id)["bal_d"])
            need = int(cost_d or 0) or book_d
            if actual < need <= book_d:
                chk = finance_engine.check_chest_spend(_conn, title_id, need)
                if chk.get("discovered"):
                    return {**res, "ok": False, "reason": chk["error"], "error": chk["error"],
                            "shortfall_discovered": True, "shortfall_d": int(chk.get("shortfall_d") or 0)}
        except Exception: pass
    return res


@router.get("/api/finance/ledger")
def get_ledger():
    """Purse, held titles' coffers, and the recent monthly accounts."""
    return _forward_book_fields(finance_engine.ledger_view(_conn, _player_id()))


class TreasuryBody(BaseModel):
    title_id: str
    op: str  # "draw" | "deposit"
    amount_d: int


@_post("/api/finance/treasury")
def post_treasury(body: TreasuryBody):
    """The valve — the only bridge between a title's coffers and the purse.
    Always 200; failures ride the ok/reason envelope (the petition pattern)."""
    pid = _player_id()
    res = finance_engine.treasury_move(_conn, pid, body.title_id, body.op, body.amount_d)
    tid = finance_engine.top_title_id(_conn, pid, is_player=True) or body.title_id
    return _surface_bounced(res, tid, body.amount_d if body.op == "draw" else 0)


class GeldBody(BaseModel):
    choice: str  # pay | plead | squeeze | refuse


@_post("/api/finance/geld")
def post_geld(body: GeldBody):
    """Answer the king's standing demand."""
    if body.choice not in ("pay", "plead", "squeeze", "refuse"):
        return {"ok": False, "reason": "no such answer"}
    from db import statecraft_books as _sb
    pre = list(_sb.load_state(_conn).get("discovered_recent") or ())
    res = finance_engine.geld_respond(_conn, body.choice)
    post = list(_sb.load_state(_conn).get("discovered_recent") or ())
    if isinstance(res, dict) and post and post != pre and post[-1].get("kind") == "chest_shortfall":
        d = post[-1]
        res = {**res, "shortfall_discovered": True, "shortfall_d": int(d.get("amount_d") or 0), "shortfall_note": str(d.get("note") or "")}
    return res


@_post("/api/finance/geld/call")
def post_geld_call():
    """The crown's own lever: levy a geld on every vassal county."""
    return finance_engine.geld_call(_conn)


class TaxBody(BaseModel):
    title_id: str
    rate: str  # light | customary | harsh


@_post("/api/finance/tax")
def post_tax(body: TaxBody):
    """Instruct the steward; the rate binds from the next account. The harsh
    rate is the council's (finances II): the steward refuses it here, as he
    does on the policy route."""
    if body.rate == "harsh":
        from db import finance_policy
        return finance_policy.set_policy(_conn, _player_id(), body.title_id, tax="harsh")
    return finance_engine.set_tax(_conn, _player_id(), body.title_id, body.rate)


# ---------------------------------------------------------------------------
# Finances II — the Economy book and every lever on it. Each route is one
# call into a module's own action (plain functions, outside any sweep); the
# council and the book share `apply_decision` as the ONE door for a motion.
# ---------------------------------------------------------------------------
from typing import Optional, Union

from db import finance_sweep as _fsw


def _state():
    return finance_engine._load_state(_conn)


def _title_row(title_id):
    res = _conn.execute("MATCH (t:TitleNode {id: $t}) OPTIONAL MATCH "
                        "(h:Character)-[:HOLDS_TITLE]->(t) RETURN t.id, t.name, "
                        "t.tier, coalesce(t.gold, 0), h.id", {"t": title_id})
    if not res.has_next():
        raise HTTPException(status_code=404, detail="No such title")
    r = res.get_next()
    return {"id": r[0], "name": r[1] or r[0], "tier": r[2] or "Count",
            "gold": int(r[3]), "holder": r[4], "holder_cid": r[4] or ""}


# ---------------------------------------------------------------------------
# The kin of the house (scarcity v2.15 F, G; db/portions.py): the roll, the setting that binds at the
# next account, and a gift that moves at once.
# ---------------------------------------------------------------------------

def _world_date():
    from db import econ
    return econ.world_date(_conn)[1]


@router.get("/api/finance/portions")
def get_portions():
    """The kin roll for the Household tab (the same payload as ledger['portions'])."""
    return finance_engine.ledger_view(_conn, _player_id()).get("portions")


class PortionBody(BaseModel):
    cid: str            # a kinsman's id, or "*" for the whole house
    setting: Union[str, int]     # "cut" | "pin" | "customary" | "generous" | a pence figure a month


@_post("/api/finance/portions")
def post_portions(body: PortionBody):
    """Set a kinsman's portion. It binds from the NEXT account (portions_next), so toggling it is
    no lever; the roll shows both the standing and the queued setting."""
    from db import portions
    state = _state()
    res = portions.set_setting(_conn, state, _player_id(), body.cid, body.setting, _world_date())
    if res.get("ok"):
        finance_engine._save_state(_conn, state)
    return res


class PortionGiftBody(BaseModel):
    cid: str
    amount_d: int
    source: str = "purse"     # "purse" | "chest"


@_post("/api/finance/portions/gift")
def post_portions_gift(body: PortionGiftBody):
    """A one-shot gift to a kinsman: the coin moves now, from the lord's purse or his chest."""
    from db import portions
    state = _state()
    res = portions.gift(_conn, state, _player_id(), body.cid, body.amount_d, body.source, _world_date())
    if res.get("ok"):
        finance_engine._save_state(_conn, state)
    return res


# ---------------------------------------------------------------------------
# The castles beyond the player's seat (scarcity v2.17; db/castellans.py): each one's castellan, the souls
# he could name, the garrison; and the appointment. Until he chooses, his steward's pick stands in.
# ---------------------------------------------------------------------------

@router.get("/api/finance/castles")
def get_castles():
    """The castles for the Household tab (the same payload as ledger['castles'])."""
    return finance_engine.ledger_view(_conn, _player_id()).get("castles")


class CastellanBody(BaseModel):
    fort_id: str        # one of the player's castles beyond his seat
    cid: str = ""       # the soul to name castellan; "" lets the steward choose at the next account


@_post("/api/finance/castellan")
def post_castellan(body: CastellanBody):
    """Name the castellan of one of the player's non-seat castles from the candidates the view lists
    (his kin, his knights, his officers). He moves there at once and is paid from the next account."""
    from db import castellans
    state = _state()
    res = castellans.appoint(_conn, state, _player_id(), body.fort_id, body.cid, _world_date())
    if res.get("ok"):
        finance_engine._save_state(_conn, state)
    return res


@router.get("/api/finance/economy")
def get_economy():
    """ledger_view plus every module's view, the tidings, the officers' asks,
    the proposal queue and the decisions log (one payload for the book).
    A title's `proposal` is the front of its matters agenda (the legacy slot
    is migrated away); `agenda` is the whole ordered list."""
    out = _fsw.economy_view(_conn, finance_engine, _player_id())
    try:
        from db import matters
        ctid = matters.council_title_id(_conn, _player_id())
        for t in out.get("titles") or []:
            # ONE agenda, keyed on the council's title (matters.council_title_id)
            ag = matters.agenda(_conn, t["id"]) if t["id"] == ctid else []
            t["proposal"] = ag[0] if ag else None
            t["agenda"] = ag
    except Exception as exc:
        print(f"[matters] economy agenda skipped: {exc}")
    return _forward_book_fields(out)


class WorkBody(BaseModel):
    title_id: str
    county_id: str
    key: str = ""
    place_id: Optional[str] = None
    paid_by: str = "lord"    # P10: "lord" | "shared" | "burgesses" (the town walls only)


@_post("/api/finance/work/start")
def post_work_start(body: WorkBody):
    from db import finance_works
    pid = _player_id()
    res = finance_works.start_work(_conn, pid, body.title_id,
                                   body.county_id, body.key,
                                   place_id=body.place_id or None,
                                   paid_by=body.paid_by or "lord")
    tid = finance_engine.top_title_id(_conn, pid, is_player=True) or body.title_id
    return _surface_bounced(res, tid)


@_post("/api/finance/work/abandon")
def post_work_abandon(body: WorkBody):
    from db import finance_works
    return finance_works.abandon_work(_conn, _player_id(), body.title_id, body.county_id)


class RebuildTimberBody(BaseModel):
    settlement_id: str
    plot: Optional[int] = None      # a layout slot index; none = every burnt house that waits


@_post("/api/town/rebuild/grant")
def post_rebuild_grant(body: RebuildTimberBody):
    """P9: the lord grants timber from his county's stores to the burnt houses of a place (db/raid_burn.grant_timber):
    real timber moved, so the households rebuild in about two months. Always 200; failures ride ok/reason."""
    from db import raid_burn, town_plots
    with town_plots._guard():
        return raid_burn.grant_timber(_conn, _player_id(), body.settlement_id, body.plot)


@_post("/api/town/rebuild/refuse")
def post_rebuild_refuse(body: RebuildTimberBody):
    """P9: the lord refuses the timber; the houses stay on their slow pace and the county's unrest reflects it."""
    from db import raid_burn, town_plots
    with town_plots._guard():
        return raid_burn.refuse_timber(_conn, _player_id(), body.settlement_id, body.plot)


@router.get("/api/town/rebuild/pending")
def get_rebuild_pending(settlement_id: str):
    """P9: the burnt houses of a place still waiting on the lord's word on timber (what the steward lays before him)."""
    from db import raid_burn, town_plots
    with town_plots._guard():
        return {"settlement_id": settlement_id, "pending": raid_burn.pending_timber(_conn, settlement_id)}


class PolicyBody(BaseModel):
    title_id: str
    table: Optional[str] = None
    repairs: Optional[str] = None
    alms: Optional[str] = None
    wage_cap: Optional[int] = None
    works_auto: Optional[str] = None
    focus: Optional[str] = None
    trade_good: Optional[str] = None
    barn_sales: Optional[str] = None     # keep | surplus_12 | surplus_6 (the standing order on his barns)
    seed_loans: Optional[str] = None     # free | customary | refuse (seed corn lent from his barns, F2)
    tax: Optional[str] = None


@_post("/api/finance/policy")
def post_policy(body: PolicyBody):
    """The steward's envelopes — bind from the next account; harsh tax is
    refused here (the council's)."""
    from db import finance_policy
    changes = {k: v for k, v in body.model_dump().items()
               if k != "title_id" and v is not None}
    return finance_policy.set_policy(_conn, _player_id(), body.title_id, **changes)


class TallageBody(BaseModel):
    title_id: str
    county_id: str


@_post("/api/finance/tallage")
def post_tallage(body: TallageBody):
    """A decree: the book's tallage is the lord's own word (the council's
    motion lands on the same door through apply_decision)."""
    return _fsw.apply_decision(_conn, finance_engine, _player_id(), body.title_id,
                               {"kind": "tallage", "args": {"county_id": body.county_id}},
                               by="decree")


class BarnSellBody(BaseModel):
    title_id: str
    fort_id: str
    good: str
    units: float


@_post("/api/finance/barn/sell")
def post_barn_sell(body: BarnSellBody):
    """The lord sells from one of his barns by hand (v2.19): up to `units` of `good` to the barn's county
    store at the store's price, the folk paying his top title (the Count's dues where another lord holds the
    county). Keyed by day, barn and good: a double click sells once. Always 200; failures ride ok/reason."""
    from db import castellans, finance_policy
    pid = _player_id()
    if not finance_policy._held(_conn, pid, body.title_id):
        return {"ok": False, "reason": "that seal is not yours", "sold_units": 0.0, "paid_d": 0, "dues_d": 0,
                "net_d": 0}
    from db import econ
    return castellans.sell_from_barn(_conn, pid, body.fort_id, body.good, body.units, econ.world_date(_conn)[1])


@router.get("/api/finance/barns")
def get_barns():
    """The Economy view's barns (the same payload as ledger['barns'])."""
    return finance_engine.ledger_view(_conn, _player_id()).get("barns")


@_post("/api/finance/survey")
def post_survey(body: TallageBody):
    """Scarcity v2.19 A: the lord orders his steward to survey a county at the next account - the
    render is reassessed against what its commons can bear (finance_policy.order_survey)."""
    from db import finance_policy
    return finance_policy.order_survey(_conn, _player_id(), body.title_id, body.county_id)


class ProspectBody(BaseModel):
    title_id: str
    county_id: str


@_post("/api/finance/prospect")
def post_prospect(body: ProspectBody):
    """P5d1: the lord sends men to prospect a county for hidden sites (db/prospect.start)."""
    from db import prospect
    return prospect.start(_conn, _player_id(), body.title_id, body.county_id)


@router.get("/api/finance/loan/offers")
def get_loan_offers(title_id: str, for_work_key: str = "", work_county: str = "",
                    work_paid_by: str = "lord"):
    """The lenders and their terms. With `for_work_key` (and optionally the work's `work_county`)
    the offers are PROJECT terms for that work (scarcity v2.7); a work that cannot be raised
    there leaves the ordinary offers and a `work_error` token on every row. `work_paid_by` (P10,
    the town walls) caps a project loan at the lord's own part."""
    from db import finance_loans
    for_work = ({"key": for_work_key, "county": work_county, "paid_by": work_paid_by or "lord"}
                if for_work_key else None)
    return {"creditors": finance_loans.creditors_for(_conn, _state(), _title_row(title_id),
                                                     for_work=for_work)}


class LoanTakeBody(BaseModel):
    title_id: str
    kind: str              # abbey | burgess | neighbour
    principal_d: int
    for_work_key: str = ""   # a PROJECT loan for this finance_works key (scarcity v2.7)
    work_county: str = ""    # the county the work is raised in (default: the seat county)
    work_paid_by: str = "lord"   # P10: who pays the town walls (the loan is capped at the lord's part)


@_post("/api/finance/loan/take")
def post_loan_take(body: LoanTakeBody):
    from db import finance_loans
    return finance_loans.take(_conn, _player_id(), body.title_id, body.kind,
                              int(body.principal_d), body.for_work_key, body.work_county,
                              work_paid_by=body.work_paid_by or "lord")


class LoanRepayBody(BaseModel):
    title_id: str
    loan_key: str
    pence: int


@_post("/api/finance/loan/repay")
def post_loan_repay(body: LoanRepayBody):
    from db import finance_loans
    res = finance_loans.repay(_conn, _player_id(), body.title_id, body.loan_key,
                              int(body.pence))
    return _surface_bounced(res, body.title_id, int(body.pence))


class AuditBody(BaseModel):
    title_id: str
    auditor_cid: str


@_post("/api/finance/audit")
def post_audit(body: AuditBody):
    """FR6a: an audit is an ORDER and travels (matter_post 'audit'): the auditor before him -> it starts now;
    elsewhere in the keep -> the page carries it ({route: 'by_page', line}); away -> {reason: 'by_letter', ...}
    for the composer. The seven days start when the order arrives."""
    from db import finance_audit, matter_post
    pid = _player_id()
    args = {"title_id": str(body.title_id or ""), "auditor_cid": str(body.auditor_cid or "")}
    try:
        g = matter_post.order_gate(_conn, pid, "audit", args)
    except HTTPException as exc:
        return {"ok": False, "reason": str(exc.detail)}
    if g is not None:
        return g
    # FR8a C6: the gate let it through with no carrier (an auditor held in the cells): never across rooms
    # (justice_api.post_appoint's guard)
    if not matter_post.face_to_face(_conn, pid, args["auditor_cid"]):
        return {"ok": False, "reason": "There is no one to carry that order."}
    res = finance_audit.start_audit(_conn, pid, body.title_id, body.auditor_cid)
    if res.get("ok"):
        matter_post.clear_order_failure(_conn, matter_post.order_key("audit", args))
    return res


class ArmsBody(BaseModel):
    title_id: str
    n: Optional[int] = None
    drill: Optional[str] = None
    tier_retinue_pct: Optional[int] = None
    patrol: Optional[int] = None
    escort: Optional[int] = None
    action: Optional[str] = None          # hire_company | disband_company
    kind: Optional[str] = None
    home_loc: Optional[str] = None
    company_id: Optional[str] = None


@_post("/api/finance/arms")
def post_arms(body: ArmsBody):
    """The placeholder military: the retinue's size, its drill, who is out on
    the roads. Each is its own module action; the last result is the envelope
    and every result rides `steps`."""
    from db import finance_military
    pid = _player_id()
    out, steps = {"ok": True}, []
    if body.action == "hire_company":
        from db import finance_works
        out = finance_military.hire_company(
            _conn, pid, body.title_id, body.kind or "", body.home_loc or "",
            finance_works._today_ord(_conn))
        steps.append(("hire_company", out))
    elif body.action == "disband_company":
        out = finance_military.disband_company(
            _conn, pid, body.title_id, body.company_id or "")
        steps.append(("disband_company", out))
    if body.n is not None:
        out = finance_military.set_retinue(_conn, pid, body.title_id, int(body.n))
        steps.append(("retinue", out))
    if body.drill is not None:
        out = finance_military.set_drill(_conn, pid, body.title_id, body.drill)
        steps.append(("drill", out))
    if body.tier_retinue_pct is not None:
        out = finance_military.set_tier_retinue(_conn, pid, body.title_id, int(body.tier_retinue_pct))
        steps.append(("tier_retinue", out))
    if body.patrol is not None or body.escort is not None:
        m = (_state().get("military") or {}).get(body.title_id) or {}
        out = finance_military.assign(
            _conn, pid, body.title_id,
            int(body.patrol if body.patrol is not None else m.get("patrol", 0)),
            int(body.escort if body.escort is not None else m.get("escort", 0)))
        steps.append(("assign", out))
    out = dict(out)
    if "error" in out and "reason" not in out:
        out["reason"] = out["error"]      # the envelope every other route uses
    out["steps"] = steps
    return out


class SponsorBody(BaseModel):
    market_id: str
    good: str


@_post("/api/finance/train/sponsor")
def post_train_sponsor(body: SponsorBody):
    from db import merchant_travel
    return merchant_travel.sponsor(_conn, _player_id(), body.market_id, body.good)


class EscortBody(BaseModel):
    title_id: str
    trip_id: str
    men: int = 1


@_post("/api/finance/train/escort")
def post_train_escort(body: EscortBody):
    """Men out of the retinue ride with the train: the train records the
    number, the arms book debits the men."""
    from db import merchant_travel, finance_military
    pid = _player_id()
    res = merchant_travel.escort(_conn, pid, body.trip_id, int(body.men))
    if res.get("ok") and res.get("delta"):
        m = (_state().get("military") or {}).get(body.title_id) or {}
        finance_military.assign(_conn, pid, body.title_id, int(m.get("patrol", 0)),
                                int(m.get("escort", 0)) + int(res["delta"]))
    return res


class LotBody(BaseModel):
    structure_id: str
    item_id: str


@_post("/api/finance/lot/sell")
def post_lot_sell(body: LotBody):
    from db import trade_engine
    import trade_api      # the in-shop gate the trade endpoints carry (OPEN_ITEMS L1420)
    pid = _player_id()
    return trade_api._refused_outside(pid, body.structure_id) or \
        trade_engine.sell_lot(_conn, pid, body.structure_id, body.item_id)


class ProposalBody(BaseModel):
    title_id: str
    kind: str
    args: dict = {}
    matter_id: str = ""      # optional: the docket's id for this matter


@_post("/api/finance/proposal")
def post_proposal(body: ProposalBody):
    """A FACADE over the matters agenda (db/matters.py; the one store). A kind
    TABLES the motion at the end of the title's agenda (the chip at the board
    puts it; the matter id is derived unless one is named; a matter already
    there is refused with a reason); kind '' removes the agenda's front item.
    `proposal` in the reply is the agenda's front item or null, so the Economy
    book keeps working unchanged."""
    from db import matters
    if body.kind and body.kind not in _fsw.MOTION_KINDS:
        return {"ok": False, "reason": "no_such_motion"}
    # ONE title for the agenda: whatever the book named, the council hears the
    # lord's own (matters.council_title_id); the named title is the fallback.
    tid = matters.council_title_id(_conn, _player_id()) or body.title_id
    if body.kind:
        res = matters.table(_conn, tid,
                            body.matter_id or matters.matter_id_for(body.kind, body.args),
                            body.kind, dict(body.args or {}))
    else:
        res = matters.untable_front(_conn, tid)
    ag = matters.agenda(_conn, tid)
    out = {"ok": bool(res.get("ok")), "proposal": ag[0] if ag else None,
           "agenda": ag}
    if not res.get("ok"):
        out["reason"] = res.get("reason") or ""
    return out


class DecisionBody(BaseModel):
    title_id: str
    kind: str
    args: dict = {}


@_post("/api/finance/decide")
def post_decide(body: DecisionBody):
    """The lord's own word on a motion kind — the same door the council's
    carried motion uses. Harsh tax and tallage are decrees here, by design:
    the friction is the council's objection, not a lock on the book."""
    if body.kind not in _fsw.MOTION_KINDS:
        return {"ok": False, "reason": "no_such_motion"}
    pid = _player_id()
    if body.kind == "ask_licence":
        from db import matter_post as mp
        cid_c = str((body.args or {}).get("county_id") or "")
        if not (_state().get("licence") or {}).get(cid_c):
            lh = finance_engine._player_top_and_liege(_conn)[3]
            if (to_c := (lh if (lh and lh != pid) else mp._seat(_conn, pid, ("steward", "chancellor")))) and (g := mp.order_gate_env(_conn, pid, "ask_licence", {"title_id": body.title_id, "county_id": cid_c, "to_cid": to_c})) is not None:
                return g
    res = _fsw.apply_decision(_conn, finance_engine, pid, body.title_id,
                              {"kind": body.kind, "args": dict(body.args or {})},
                              by="decree")
    try:
        from db import matters
        if res.get("ok"):
            # the same motion tabled for the council is settled by his word
            matters.settle_on_agenda(_conn, {"kind": body.kind,
                                             "args": dict(body.args or {})})
        matters.bump_epoch()      # a decree may settle a matter on the docket
    except Exception as exc:
        print(f"[matters] epoch bump skipped: {exc}")
    return res


class CartBuyBody(BaseModel):
    title_id: str = ""


@_post("/api/finance/cart/buy")
def post_cart_buy(body: CartBuyBody):
    from db import carts
    return carts.buy(_conn, _player_id(), body.title_id)


class CartSellBody(BaseModel):
    title_id: str = ""
    cart_id: str


@_post("/api/finance/cart/sell")
def post_cart_sell(body: CartSellBody):
    from db import carts
    return carts.sell(_conn, _player_id(), body.title_id, body.cart_id)


class CogSellBody(BaseModel):
    title_id: str = ""
    cog_id: str


@_post("/api/finance/cog/sell")
def post_cog_sell(body: CogSellBody):
    """Sell the lord's cog at its quay for half its cost (comb f12): the port county's merchants buy
    it out of their own purses, the folk make up a shortfall, partially; -> cogs.sell."""
    from db import cogs
    return cogs.sell(_conn, _player_id(), body.title_id, body.cog_id)


class LifelineBody(BaseModel):
    offer_id: str


@_post("/api/finance/lifeline/accept")
def post_lifeline_accept(body: LifelineBody):
    """The steward asked first (scarcity v2.12): the lord buys the foreign cog's cargo for his
    county. Pays what the chest can bear (the coin leaves the map); -> cogs.accept_lifeline."""
    from db import cogs
    return cogs.accept_lifeline(_conn, _player_id(), body.offer_id)


@_post("/api/finance/lifeline/refuse")
def post_lifeline_refuse(body: LifelineBody):
    """The lord turns the cargo away: nothing is charged and the cog sails on to the next needy
    port that is not his (scarcity v2.12); -> cogs.refuse_lifeline."""
    from db import cogs
    return cogs.refuse_lifeline(_conn, _player_id(), body.offer_id)


@router.get("/api/finance/econ_map")
def get_econ_map():
    """The Economy map mode (commodities wave 2): each county's food band for
    any realm the lord KNOWS (realm_knowledge tier >= 1, bands are words, not
    figures); the luxuries its town craves at KNOWN (met or not at REAL); its chief goods
    and the price of bread only at the REAL tier
    (his own lands and vassals, or a fresh report). Read-only: econ_state is
    loaded, never saved."""
    from db import econ, econ_step, econ_catalog as ec, realm_knowledge as rk
    st = econ.load(_conn)
    tmap = econ_step._county_titles_map(_conn)
    sv = rk.survey_cached(_conn, _player_id())
    out = {}
    for cid in sorted(st.get("counties") or {}):
        tid = tmap.get(cid)
        tier = sv.tier(tid) if tid else rk.UNKNOWN
        if tier < rk.KNOWN:
            continue
        rec = st["counties"][cid]
        ent = {"band": rec.get("band") or econ.band_of(st, cid), "tier": int(tier)}
        # What the town craves (scarcity v2.5): the named luxury wants are words, so KNOWN shows
        # them; whether the town HAS them is a report from inside, so only the REAL tier does.
        wants = [{"good": g, "name": ec.good_name(g)} for g in econ.named_wants_of(rec)]
        if wants:
            if tier >= rk.REAL:
                met = {it["good"]: bool(it["met"]) for it in econ_step.wants_status(rec)["luxuries"]}
                for w in wants:
                    w["met"] = met.get(w["good"], False)
            ent["wants"] = wants
        if tier >= rk.REAL:
            ent["goods"] = [ec.good_name(g) for g in econ.surplus_goods(st, cid)[:3]]
            ent["bread_d"] = int(econ.price_d(st, cid, "bread_batch"))
        out[cid] = ent
    return {"counties": out}


class BatchProposalBody(BaseModel): title_id: str = ""; ops: list[dict] = []
class BatchIdBody(BaseModel): batch_id: str
@router.get("/api/finance/pending_proposals")
def get_finance_pending(): from db import officer_proposals as op; return op.list_pending(_conn, _player_id(), "steward")
@_post("/api/finance/propose_batch")
def post_finance_propose_batch(body: BatchProposalBody): from db import officer_proposals as op; return op.propose_batch(_conn, _player_id(), "steward", body.title_id, body.ops)
@_post("/api/finance/overrule_batch")
def post_finance_overrule_batch(body: BatchIdBody): from db import officer_proposals as op; return op.overrule_batch(_conn, _player_id(), body.batch_id)
@_post("/api/finance/withdraw_batch")
def post_finance_withdraw_batch(body: BatchIdBody): from db import officer_proposals as op; return op.withdraw_batch(_conn, _player_id(), body.batch_id)
@router.get("/api/finance/treasury_chest")
def get_treasury_chest(room_id: str = "", count: int = 0):
    try:
        from db import statecraft_books as _sb, treasury_chest as _tc
        pid = _player_id(); info = _tc.room_treasury_info(_conn, pid, room_id, count=False)
        if count and info.get("has_treasury_chest") and info.get("player_here") and info.get("title_id"):
            c = _tc.compare_and_count(_conn, info["title_id"], pid, day_ord=_sb._today_ord(_conn))
            info["chest_compare"] = {k: (bool(c.get(k)) if k == "discovered_now" else (str(c.get(k) or "") if k == "summary" else int(c.get(k) or 0)))
                                     for k in ("actual_d", "book_d_before", "book_d_after", "shortfall_d", "discovered_now", "summary")}
        return info
    except ImportError: return {"ok": True, "has_treasury_chest": False}
