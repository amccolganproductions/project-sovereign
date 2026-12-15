"""
arrivals_api.py — Court Arrivals & Great Hall Reception API (/api/arrivals/*).

GET  /api/arrivals/state     - pure read-only Great Hall reception & player_visit state
POST /api/arrivals/hall      - {room_id}: trigger Great Hall entry cries & host decision
POST /api/arrivals/receive   - {arrival_id}: 'Receive them' in the Great Hall -> audience parley
POST /api/arrivals/delegate  - {arrival_id}: 'Leave to the steward'
"""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/arrivals", tags=["arrivals"])
_conn = None


def configure(conn):
    global _conn
    _conn = conn


def _live():
    try:
        import war_api
        if getattr(war_api, "_conn", None) is not None:
            return war_api._conn
    except Exception:
        pass
    if _conn is not None:
        return _conn
    try:
        import mainref
        m = mainref.live_main()
        if m is not None and getattr(m, "conn", None) is not None:
            return m.conn
    except Exception:
        pass
    return None


class HallBody(BaseModel):
    room_id: Optional[str] = None


class ArrivalActBody(BaseModel):
    arrival_id: str


@router.get("/state")
def arrivals_state(room_id: str = ""):
    conn = _live()
    if conn is None:
        return {
            "in_player_great_hall": False,
            "in_host_great_hall": False,
            "receptions": [],
            "player_visit": None,
        }
    from db import arrivals
    pid = arrivals._player_id(conn)
    return arrivals.get_arrivals_state(conn, pid=pid, room_id=room_id)


@router.post("/hall")
def arrivals_hall(req: HallBody):
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=503, detail="World connection unavailable.")
    from db import arrivals, drama_engine

    pid = arrivals._player_id(conn)
    if not pid:
        raise HTTPException(status_code=400, detail="Player character not found.")
    now_min = int(drama_engine.now_abs(conn) or 0)
    rid = req.room_id or ""
    with arrivals.hall_lock():       # the threshold also wakes the pulse's pump
        cry_res = arrivals.on_hall_entry(conn, pid, rid, now_min)
    state = arrivals.get_arrivals_state(conn, pid=pid, room_id=rid)
    state["cried_player"] = bool(cry_res.get("cried_player"))
    state["cried_visitors"] = list(cry_res.get("cried_visitors") or [])
    return state


@router.post("/receive")
def arrivals_receive(req: ArrivalActBody):
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=503, detail="World connection unavailable.")
    from db import arrivals, drama_engine

    pid = arrivals._player_id(conn)
    if not pid:
        raise HTTPException(status_code=400, detail="Player character not found.")
    now_min = int(drama_engine.now_abs(conn) or 0)
    res = arrivals.receive_visitor(conn, pid, req.arrival_id, now_min)
    if not res.get("ok"):
        raise HTTPException(
            status_code=int(res.get("status") or 400),
            detail=str(res.get("error") or "Cannot receive visitor."),
        )
    return res


@router.post("/delegate")
def arrivals_delegate(req: ArrivalActBody):
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=503, detail="World connection unavailable.")
    from db import arrivals, drama_engine

    pid = arrivals._player_id(conn)
    if not pid:
        raise HTTPException(status_code=400, detail="Player character not found.")
    now_min = int(drama_engine.now_abs(conn) or 0)
    res = arrivals.delegate_visitor(conn, pid, req.arrival_id, now_min)
    if not res.get("ok"):
        raise HTTPException(
            status_code=int(res.get("status") or 400),
            detail=str(res.get("error") or "Cannot delegate visitor."),
        )
    return res


class TownHallBody(BaseModel):
    settlement_id: Optional[str] = None


# PROMPT TEXT - orchestrator owns wording
# Hospitality acceptance beats filed into session_history & witnessed_history
# when the lord accepts the town head's offer mid-talk (P3.4 G#31 (2)).
# Keyed by (offer, supper_laid): offer in ("town_hall", "reeve_house"),
# supper_laid in (True, False). Format args: {lord}, {lodging}, {offer}.
HOSPITALITY_BEAT_TEMPLATES: dict[tuple[str, bool], str] = {
    ("town_hall", True): "*{lord} accepts the hall's hospitality: its guest chamber is {poss} tonight, and a supper is laid for {obj}.*",
    ("town_hall", False): "*{lord} accepts the hall's hospitality: its guest chamber is {poss} tonight.*",
    ("reeve_house", True): "*{lord} accepts the hospitality of {poss_adj} host's own house: a bed under that roof tonight, and a supper laid for {obj}.*",
    ("reeve_house", False): "*{lord} accepts the hospitality of {poss_adj} host's own house: a bed under that roof tonight.*",
}


@router.post("/town_hall")
def arrivals_town_hall(req: TownHallBody):
    """'Accept the hall's hospitality' (inn-arrival W7): the head of his own town offered the
    hall's guest chamber when he rode in (db/town_welcome); this takes it - free, on the lodging
    ledger, today's inn bed in that town given up and refunded if before nightfall, the supper
    laid. `settlement_id` defaults to the town the lord stands in."""
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=503, detail="World connection unavailable.")
    from db import arrivals, drama_engine, town_welcome

    pid = arrivals._player_id(conn)
    if not pid:
        raise HTTPException(status_code=400, detail="Player character not found.")
    now_min = int(drama_engine.now_abs(conn) or 0)
    locs = arrivals._live_locations(conn)
    sid = req.settlement_id or ""
    if not sid:
        for node in town_welcome._chain(conn, town_welcome.where_of(conn, pid, locs)):
            if town_welcome._type_of(conn, node) in ("Settlement", "Village"):
                sid = node
                break
    if not sid:
        raise HTTPException(status_code=409, detail="You are not in a town.")
    res = town_welcome.accept_hospitality(conn, pid, sid, now_min, locations=locs)
    if not res.get("ok"):
        raise HTTPException(status_code=int(res.get("code") or 400),
                            detail=str(res.get("reason") or "No bed at the hall."))
    # what was really laid, for the client's narration: the hall or the head's house, and
    # whether a supper stands (none is laid once the hour is past)
    res = dict(res)
    res["offer"] = "reeve_house" if res.get("lodging") == arrivals.REEVE_HOUSE_LODGING \
        else "town_hall"
    res["supper_laid"] = bool(res.get("supper_id"))
    if not res.get("already"):
        try:
            import mainref
            m = mainref.live_main()
            if m is not None and getattr(m, "active_parley_members", None):
                tmpl = HOSPITALITY_BEAT_TEMPLATES.get(
                    (res["offer"], res["supper_laid"]), ""
                )
                if tmpl:
                    r_lord = conn.execute(
                        "MATCH (c:Character {id: $id}) "
                        "RETURN coalesce(c.name, ''), coalesce(c.gender, '')",
                        {"id": str(pid)},
                    )
                    _lr = r_lord.get_next() if r_lord.has_next() else ("", "")
                    lord_name = _lr[0] or "The lord"
                    _fem = str(_lr[1] or "").strip().lower().startswith("f")
                    beat = tmpl.format(
                        lord=lord_name,
                        lodging=res.get("lodging") or "",
                        offer=res["offer"],
                        poss="hers" if _fem else "his",
                        poss_adj="her" if _fem else "his",
                        obj="her" if _fem else "him",
                    )
                    m.note_parley_beat(lord_name, beat)
        except Exception as exc:
            print(f"[arrivals] hospitality parley beat skipped: {exc}")
    return res


class WelcomeOpenBody(BaseModel):
    head: str


@router.post("/town_hall/open")
def arrivals_town_hall_open(req: WelcomeOpenBody):
    """The town head's welcome opens a talk server-side (PLAN_opener N1): the
    street client calls this once its box is open, then asks for the head's
    first word (/api/parley/interject {opener}). {opener_turn, roster} or
    {opener_turn: false} when there is no welcome of his to open."""
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=503, detail="World connection unavailable.")
    from db import arrivals
    import mainref
    m = mainref.live_main()
    pid = arrivals._player_id(conn)
    if m is None or not pid:
        return {"opener_turn": False}
    try:
        res = m._open_welcome_parley(conn, str(pid), req.head)
    except Exception as exc:
        print(f"[welcome] talk open skipped for {req.head}: {exc}")
        res = None
    return res or {"opener_turn": False}


@router.get("/town_hall")
def arrivals_town_hall_offer():
    """The hall's open offer, for the parley chip (inn-arrival W7): {offer: {settlement_id,
    head, label} | null}. Open = the head of the town he stands in came out to meet him today and
    he has not yet taken it."""
    conn = _live()
    if conn is None:
        return {"offer": None}
    try:
        from db import arrivals, drama_engine, town_welcome
        pid = arrivals._player_id(conn)
        now_min = int(drama_engine.now_abs(conn) or 0)
        locs = arrivals._live_locations(conn)
        for node in town_welcome._chain(conn, town_welcome.where_of(conn, pid, locs)):
            if town_welcome._type_of(conn, node) not in ("Settlement", "Village"):
                continue
            rec = town_welcome.welcome_today(conn, node, now_min)
            if rec and rec.get("state") != "accepted" and rec.get("head"):
                # `kind`: what the head really offers - the hall's guest chamber
                # ('town_hall') or a bed under his own roof ('reeve_house', a village
                # with no hall) - so the chip and the narration can say it truly
                kind = "reeve_house" if rec.get("offer") == town_welcome.OFFER_HOUSE \
                    else "town_hall"
                # `welcome_pending`: his welcome beat still WAITS to be spoken (the
                # one main._open_welcome_parley opens). Once spent, the street never
                # walks the lord over to a mute reeve again that day (review N3/C3);
                # the offer itself stays open for the chip.
                _wp = conn.execute(
                    "MATCH (e:EventNode) WHERE e.subject_id = $c AND e.template_key = "
                    "'approach_beat' AND e.state = 'scheduled' AND e.abs_minute >= $t "
                    "AND e.detail CONTAINS 'town_welcome' RETURN count(e)",
                    {"c": rec["head"], "t": now_min - 1440})
                pending = bool(_wp.has_next() and int(_wp.get_next()[0] or 0) > 0)
                return {"offer": {"settlement_id": node, "head": rec["head"],
                                  "label": town_welcome.OFFER_LABEL, "kind": kind,
                                  "welcome_pending": pending}}
            break
    except Exception as exc:
        print(f"[welcome] offer read skipped: {exc}")
    return {"offer": None}
