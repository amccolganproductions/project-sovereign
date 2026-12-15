"""
customs_api.py — Port Customs Ledger & Ship Search API (/api/customs/*).

GET  /api/customs/ledger?structure_id=  - cogs landed here lately, cargo & customs paid
POST /api/customs/search                - search one logged landing once
"""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/customs", tags=["customs"])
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


def _live_locations():
    try:
        import mainref
        m = mainref.live_main()
        locs = getattr(m, "character_locations", None) if m is not None else None
        if isinstance(locs, dict):
            return locs
    except Exception:
        pass
    try:
        import tick_engine
        tlocs = tick_engine._get_locations()
        if isinstance(tlocs, dict):
            return tlocs
    except Exception:
        pass
    return None


class CustomsSearchBody(BaseModel):
    structure_id: Optional[str] = ""
    landing_id: Optional[str] = ""
    cog_id: Optional[str] = ""
    day: Optional[int] = None


@router.get("/ledger")
def customs_ledger(structure_id: str = ""):
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=503, detail="World connection unavailable.")
    from db import customs, justice_engine as je

    pid = je._player_cid(conn)
    return customs.ledger(
        conn,
        pid=pid,
        structure_id=structure_id or "",
        locations=_live_locations(),
    )


@router.post("/search")
def customs_search(req: CustomsSearchBody):
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=503, detail="World connection unavailable.")
    from db import customs, justice_engine as je

    pid = je._player_cid(conn)
    if isinstance(req, dict):
        sid = str(req.get("structure_id") or "")
        lid = str(req.get("landing_id") or "")
        cid = str(req.get("cog_id") or "")
        day = req.get("day")
    else:
        sid = str(req.structure_id or "")
        lid = str(req.landing_id or "")
        cid = str(req.cog_id or "")
        day = req.day
    return customs.search_ship(
        conn,
        pid=pid,
        structure_id=sid,
        landing_id=lid,
        cog_id=cid,
        day=day,
        locations=_live_locations(),
    )
