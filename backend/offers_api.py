"""
offers_api.py — HTTP surface for unified offers (Knights epic, P5a).

Endpoints:
  GET  /api/offers?target_id=<cid>[&channel=parley|letter|military]
       -> {ok: True, target_id, offers: [{kind, ok, label, detail, reason}]}
  POST /api/offer {target_id, kind, detail?, channel?}
       -> offers.make(...) result dict
"""
from typing import Any, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from db import diplomacy as dp, offers

router = APIRouter()
_conn = None


def configure(conn):
    global _conn
    _conn = conn


def _c():
    import war_api
    return war_api._conn or _conn


class OfferBody(BaseModel):
    target_id: str = ""
    kind: str = ""
    detail: Optional[dict[str, Any]] = None
    channel: str = "parley"


@router.get("/api/offers")
def api_get_offers(
    target_id: str = Query(default=""),
    channel: Optional[str] = Query(default=None),
):
    conn = _c()
    pid = dp.player_id(conn)
    if not pid or not target_id:
        return {"ok": True, "target_id": target_id or "", "offers": [], "items": []}
    items = offers.eligible_for(conn, pid, target_id, channel=channel)
    return {
        "ok": True,
        "target_id": target_id,
        "offers": items,
        "items": items,
    }


@router.post("/api/offer")
def api_post_offer(body: OfferBody):
    conn = _c()
    pid = dp.player_id(conn)
    if not pid:
        return {"ok": False, "status": "refused", "reason": "no player", "lines": []}
    res = offers.make(
        conn,
        pid,
        body.target_id,
        body.kind,
        detail=body.detail or {},
        channel=body.channel or "parley",
    )
    if isinstance(res, dict) and res.get("ok"):
        try:
            from db import matters
            matters.bump_epoch()
        except Exception:
            pass
    return res
