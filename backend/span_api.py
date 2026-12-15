"""
span_api.py — FastAPI router for The Span (plans/the-span.md, Phase 1).

GET  /api/span/intent          the Span book's data, refusal, open_span, and
                               the "while you are away" ledger
POST /api/span/prepare         {days} -> the book is open: ask the household now
POST /api/span/cancel_prepare  {} -> the book closed without Go: discard the asking
POST /api/span/begin           {days, slots, wakes} -> open a span
POST /api/span/step            advance one day -> {day, date, time,
                               headlines_today, wake, done, span}
POST /api/span/carry_on        resume after a declinable wake
POST /api/span/stop            end the open span at the current day
GET  /api/span/chronicle/{id}  stored summary of a span by id

Shares war_api's live connection like dungeon_api and rulers_api.
"""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()


def configure(conn):
    from db import span_engine
    span_engine.ensure_schema(conn)


def _live():
    import war_api
    if getattr(war_api, "_conn", None) is not None:
        return war_api._conn
    import tick_engine
    return getattr(tick_engine, "_conn", None)


class SpanBeginBody(BaseModel):
    days: int
    slots: Optional[List[Any]] = None
    wakes: Optional[Dict[str, bool]] = None


@router.get("/api/span/intent")
def span_intent(days: Optional[int] = None):
    from db import span_engine
    conn = _live()
    if conn is None:
        return {
            "ok": False,
            "reason": "no world",
            "spans": list(span_engine.SPANS),
            "slots": dict(span_engine.SLOTS_FOR_DAYS),
            "wakes": dict(span_engine.DEFAULT_WAKES),
            "refusal": "no world",
            "open_span": None,
            "pursuits": [],
            "vampire_thirst_warning": None,
            "vampire_safe_days": None,
        }
    try:
        return span_engine.strip_private_span(span_engine.intent(conn, None, days=days))
    except Exception as exc:
        print(f"[span] intent failed: {exc}")
        return {
            "ok": False,
            "reason": "the span book is not to hand",
            "spans": list(span_engine.SPANS),
            "slots": dict(span_engine.SLOTS_FOR_DAYS),
            "wakes": dict(span_engine.DEFAULT_WAKES),
            "refusal": "the span book is not to hand",
            "open_span": None,
            "pursuits": [],
            "vampire_thirst_warning": None,
            "vampire_safe_days": None,
        }


class SpanPrepareBody(BaseModel):
    days: int = 7


@router.post("/api/span/prepare")
def span_prepare(body: SpanPrepareBody):
    """The Span book opened (or its day count changed): start asking the
    household what they will set themselves to. Idempotent; never writes the
    world. Go (/api/span/begin) adopts the picks; /api/span/cancel_prepare drops
    them."""
    from db import span_engine
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world"}
    try:
        return span_engine.prepare_choices(conn, None, body.days)
    except Exception as exc:
        print(f"[span] prepare failed: {exc}")
        return {"ok": False, "reason": "the household could not be asked"}


@router.post("/api/span/cancel_prepare")
def span_cancel_prepare():
    from db import span_engine
    try:
        return span_engine.cancel_prepare_choices()
    except Exception as exc:
        print(f"[span] cancel_prepare failed: {exc}")
        return {"ok": False, "reason": "cancel failed"}


@router.post("/api/span/begin")
def span_begin(body: SpanBeginBody):
    from db import span_engine
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world", "error": "no world"}
    try:
        res = span_engine.begin(conn, None, body.days, body.slots, body.wakes)
    except Exception as exc:
        print(f"[span] begin failed: {exc}")
        res = {"ok": False, "reason": "the span could not be opened"}
    if not res.get("ok"):
        res.setdefault("error", res.get("reason") or "")
    return span_engine.strip_private_span(res)


@router.post("/api/span/step")
def span_step():
    from db import span_engine
    conn = _live()
    if conn is None:
        return {
            "ok": False,
            "reason": "no world",
            "day": 0,
            "date": "",
            "time": 0,
            "headlines_today": [],
            "wake": None,
            "done": True,
            "span": None,
        }
    try:
        res = span_engine.step(conn, None)
    except Exception as exc:
        print(f"[span] step failed: {exc}")
        res = {
            "ok": False,
            "reason": "the day could not advance",
            "day": 0,
            "date": "",
            "time": 0,
            "headlines_today": [],
            "wake": None,
            "done": True,
            "span": None,
        }
    if not res.get("ok"):
        res.setdefault("error", res.get("reason") or "")
    return span_engine.strip_private_span(res)


@router.post("/api/span/carry_on")
def span_carry_on():
    from db import span_engine
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world", "span": None}
    try:
        res = span_engine.carry_on(conn, None)
    except Exception as exc:
        print(f"[span] carry_on failed: {exc}")
        res = {"ok": False, "reason": "could not carry on", "span": None}
    if not res.get("ok"):
        res.setdefault("error", res.get("reason") or "")
    return span_engine.strip_private_span(res)


@router.post("/api/span/stop")
def span_stop():
    from db import span_engine
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world", "done": True, "span": None}
    try:
        res = span_engine.stop(conn, None)
    except Exception as exc:
        print(f"[span] stop failed: {exc}")
        res = {"ok": False, "reason": "could not stop span", "done": True, "span": None}
    if not res.get("ok"):
        res.setdefault("error", res.get("reason") or "")
    return span_engine.strip_private_span(res)


@router.get("/api/span/chronicle/{span_id}")
def span_chronicle(span_id: str):
    from db import span_engine
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world", "chronicle": None}
    try:
        res = span_engine.chronicle(conn, span_id)
    except Exception as exc:
        print(f"[span] chronicle {span_id} failed: {exc}")
        res = {"ok": False, "reason": "no such span", "chronicle": None}
    if not res.get("ok"):
        res.setdefault("error", res.get("reason") or "")
    return span_engine.strip_private_span(res)


class SpanTowardAnswerBody(BaseModel):
    key: str
    choice: str


@router.post("/api/span/toward_answer")
def span_toward_answer(body: SpanTowardAnswerBody):
    """The lord's answer to one 'toward you' ask of a Chronicle (toward_asks): how he took what a
    soul spent the span on him. Applied once; a second answer -> {ok:false, reason:'answered'}."""
    from db import span_engine
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world"}
    try:
        return span_engine.toward_answer(conn, body.key, body.choice)
    except Exception as exc:
        print(f"[span] toward_answer failed: {exc}")
        return {"ok": False, "reason": "the answer could not be taken"}
