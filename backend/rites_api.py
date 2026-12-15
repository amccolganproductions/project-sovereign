"""rites_api.py — HTTP surface for Wave 2 staged weddings, graves/crypts & annulment petitions."""
import inspect
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
import mainref

router, _conn = APIRouter(), None
def configure(conn):
    global _conn; _conn = conn
def _c():
    m = mainref.live_main()
    if m is not None and getattr(m, "conn", None) is not None: return m.conn
    try: import war_api; return getattr(war_api, "_conn", None) or _conn
    except Exception: return _conn
def _pid(conn, m=None):
    m = m or mainref.live_main()
    try:
        p = m._moot_player_id() if (m is not None and hasattr(m, "_moot_player_id")) else None
        if p: return p
    except Exception: pass
    if conn is None: return None
    res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    return res.get_next()[0] if res.has_next() else None
def _now(conn):
    try: from db import drama_engine as de; return int(de.now_abs(conn))
    except Exception: return 0
def _room(m, pid):
    locs = getattr(m, "character_locations", None) if m is not None else None
    return locs.get(pid) if (isinstance(locs, dict) and pid) else None
def call_compat(fn, conn, **avail):
    sig = inspect.signature(fn)
    kw = {n: avail[n] for n in list(sig.parameters)[1:] if n in avail and avail[n] is not None}
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()): kw.update({k: v for k, v in avail.items() if v is not None and k not in kw})
    return fn(conn, **kw)
def _mod(name: str):
    try: return __import__(f"db.{name}", fromlist=[name])
    except ImportError: raise HTTPException(status_code=503, detail=f"{name} unavailable")

class WeddingBody(BaseModel): ev_id: Optional[str] = None; force: Optional[bool] = False; choice: Optional[str] = None; reason: Optional[str] = None
class GravePrayBody(BaseModel): cid: str = ""
class AnnulmentBody(BaseModel): spouse_cid: str = ""; spouse_id: Optional[str] = None

def _wedding(action: str, ev_id=None, *, choice=None, reason=None, force=None):
    wc, conn, m = _mod("wedding_ceremony"), _c(), mainref.live_main()
    pid, now = _pid(conn, m), _now(conn); rid = _room(m, pid)
    if not ev_id and rid and pid and hasattr(wc, "offer_for"):
        off = wc.offer_for(conn, rid, pid, now); ev_id = off.get("ev_id") if isinstance(off, dict) else None
    res = call_compat(getattr(wc, action), conn, ev_id=ev_id, pid=pid, player_id=pid, room_id=rid, now_min=now,
                      now_abs=now, choice=choice, reason=reason, force=force,
                      locations=(getattr(m, "character_locations", None) if m is not None else None))
    if m is not None:
        ph = str(res.get("phase") or "") if isinstance(res, dict) else ""
        cl = (action == "close") or not isinstance(res, dict) or (not res.get("ok")) or ph in ("done", "none", "")
        eid = "" if cl else (res.get("ev_id") or ev_id or "")
        obj_ctx = None if cl else ({"ev_id": eid, "objector": res.get("objector"), "groom_name": res.get("groom_name") or "", "bride_name": res.get("bride_name") or ""} if ph == "objection" else None)
        setattr(m, "parley_wedding_objection", obj_ctx)
        setattr(m, "parley_wedding_vows", None if cl else ({"ev_id": eid, "groom_name": res.get("groom_name") or "", "bride_name": res.get("bride_name") or ""} if ph == "vows" else None))
    return res if isinstance(res, dict) else {"ok": False}

@router.get("/api/wedding/state")
def wedding_state(ev_id: Optional[str] = None): return _wedding("state", ev_id)
@router.post("/api/wedding/convene")
def wedding_convene(b: WeddingBody = WeddingBody()): return _wedding("convene", b.ev_id, force=b.force)
@router.post("/api/wedding/proceed")
def wedding_proceed(b: WeddingBody = WeddingBody()): return _wedding("proceed", b.ev_id)
@router.post("/api/wedding/answer")
def wedding_answer(b: WeddingBody): return _wedding("answer", b.ev_id, choice=b.choice or "", reason=b.reason)
@router.post("/api/wedding/close")
def wedding_close(b: WeddingBody = WeddingBody()): return _wedding("close", b.ev_id)
@router.get("/api/graves")
def api_graves(node_id: Optional[str] = None):
    gr, conn, m = _mod("graves"), _c(), mainref.live_main(); pid = _pid(conn, m); nid = node_id or _room(m, pid) or ""
    return {"ok": True, "node_id": nid, "graves": (gr.list_graves(conn, nid, pid=pid) if nid else []) or []}
@router.post("/api/graves/pray")
def api_graves_pray(b: GravePrayBody):
    gr, conn, m = _mod("graves"), _c(), mainref.live_main(); pid = _pid(conn, m)
    if not b.cid or not pid: raise HTTPException(status_code=400, detail="Missing grave subject or player.")
    return gr.pray_at_grave(conn, pid, b.cid, _now(conn))
@router.post("/api/annulment/petition")
def api_annulment_petition(b: AnnulmentBody):
    wc, conn, m = _mod("wedding_ceremony"), _c(), mainref.live_main(); pid, scid = _pid(conn, m), (b.spouse_cid or b.spouse_id or "").strip()
    if not pid or not scid: raise HTTPException(status_code=400, detail="Missing player or spouse id.")
    return wc.press_annulment_petition(conn, pid, scid, _now(conn))
