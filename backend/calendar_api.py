"""
Calendar endpoints (calendar epic P1) - the read side only.

  GET /api/calendar?from=<iso>&days=<n>   month/agenda view (days capped at 62)
  GET /api/calendar/day?date=<iso>        the day's order at the lord's seat

All gathering lives in db/calendar_view.py (pure reads, no writes).

Wire-up (main.py):
    try:
        import calendar_api
        calendar_api.configure(conn)
        app.include_router(calendar_api.router)
    except Exception as e:
        print(f"[calendar] api mount skipped: {e}")
"""
import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from db import calendar_view

router = APIRouter()

_conn = None


def configure(conn):
    global _conn
    _conn = conn


def _player_id():
    res = _conn.execute(
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id ORDER BY c.id LIMIT 1")
    if res.has_next():
        return res.get_next()[0]
    raise HTTPException(status_code=404, detail="No player character")


def _settle():
    # An answer to the lord's meeting may land on a frozen clock (pulse
    # ticks, not minutes): reveal it before the calendar reads word_at.
    try:
        from db import appointment_engine, drama_engine
        appointment_engine.settle_words(_conn, drama_engine.now_abs(_conn))
    except Exception:
        pass


def _parse(iso, what):
    try:
        return datetime.date.fromisoformat(str(iso)[:10])
    except ValueError:
        raise HTTPException(status_code=400, detail=f"bad {what}: {iso!r}")


@router.get("/api/calendar")
def get_calendar(from_: Optional[str] = Query(None, alias="from"),
                 days: int = calendar_view.DEFAULT_DAYS):
    start = _parse(from_, "from") if from_ else None
    _settle()
    return calendar_view.month_view(_conn, _player_id(), start, days)


@router.get("/api/calendar/day")
def get_calendar_day(date: Optional[str] = None):
    d = _parse(date, "date") if date else None
    _settle()
    return calendar_view.day_view(_conn, _player_id(), d)


@router.get("/api/calendar/next_engagement")
def get_next_engagement():
    """The lord's next appointment, council sitting or moot at his seat:
    {minute (absolute game minute), label, kind} or null. For the Span's
    'wait until half an hour before' button."""
    from db import span_engine
    _settle()
    return span_engine.next_engagement(_conn, _player_id())
