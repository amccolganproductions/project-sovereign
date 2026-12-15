"""
matters_api.py - the docket's two endpoints (Matters epic P1; db/matters.py).

GET  /api/matters       {matters, agenda, council, notes, today}: every open
                        matter (a view over each source's own store), the lord's
                        agenda in order, when the council next sits.
POST /api/matters/act   {matter_id, verb, args}: table {choice?} | untable |
                        reorder {ids} | defer {until_day?} | undefer |
                        decree {choice?} | answer {choice} | hear | delegate |
                        release. Re-validated against a fresh docket on every
                        call; every refusal is ok:false with a reason. A
                        DECISION on a matter whose person is not before the
                        lord returns reason 'by_letter' (open the composer:
                        letter_to, prefill) or 'by_pending' (statecraft:
                        inst_id) - nothing has happened (db/matter_post.py).

These are the ONLY two doors that build the full docket (it is expensive); the
pulse carries matters.summary(). Shares war_api's live connection like
statecraft_api and dungeon_api.
"""
from typing import Any, Optional

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()
_conn = None   # fallback only: the live handle is war_api's


def configure(conn):
    global _conn
    _conn = conn


def _live():
    import war_api
    return war_api._conn or _conn


class MatterActBody(BaseModel):
    matter_id: str = ""
    verb: str
    args: Optional[dict[str, Any]] = None


@router.get("/api/matters")
def get_matters():
    from db import matters
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world", "matters": [], "agenda": [],
                "council": {"next_day": None}, "notes": []}
    try:
        out = matters.view(conn)
        out["ok"] = True
        return out
    except Exception as exc:
        print(f"[matters] view failed: {exc}")
        return {"ok": False, "reason": "the clerks cannot find the docket",
                "matters": [], "agenda": [], "council": {"next_day": None},
                "notes": []}


@router.post("/api/matters/act")
def post_matter_act(body: MatterActBody):
    from db import matters
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world", "lines": []}
    try:
        # by_letter: a decision for a soul not before the lord is not taken
        # here - it comes back {ok:false, reason:'by_letter'|'by_pending',
        # letter_to, prefill} and the answer rides in a letter (bug inbox
        # 11-04, db/matter_post.py; POST /api/letter/send `matters`)
        res = matters.act(conn, None, body.matter_id, body.verb, body.args or {},
                          by_letter=True)
    except Exception as exc:
        print(f"[matters] act {body.verb} on {body.matter_id} failed: {exc}")
        return {"ok": False, "reason": "it could not be done", "lines": []}
    if res.get("ok"):
        matters.bump_epoch()
    res.setdefault("lines", [])
    return res
