"""
HTTP endpoints for baked 3D character bodies (People in the Game, phase P2 / B1).

Routes (see spikes/mannequin/gamemap/GAME_INTERFACE.md):
  GET /api/body/status?ids=<cid>,<cid>,...   (at most 64 ids; raises met jobs to priority 1)
  GET /api/body/{cid}/{key}                  (packed .glb, immutable cache)

Wire-up (main.py, beside world_api, and in rebind_conn):
    import body_api
    body_api.configure(conn)
    app.include_router(body_api.router)
"""
from __future__ import annotations

import os
import re
import sys

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

import world_manager
from db import body_bake
from db.bulk_reads import met_set

router = APIRouter()

_conn = None

_CID_RE = re.compile(r"^[0-9A-Za-z_-]{8,64}$")
_KEY_RE = re.compile(r"^[0-9a-f]{16}$")
_IMMUTABLE_CACHE = {"Cache-Control": "public, max-age=31536000, immutable"}


def configure(conn) -> None:
    """Called from main.py (and rebind_conn) with the shared KuzuDB connection."""
    global _conn
    _conn = conn


def bind(conn) -> None:
    """Alias for configure(conn)."""
    configure(conn)


def _live_conn():
    if _conn is not None:
        return _conn
    w = sys.modules.get("world_api")
    if w is not None and getattr(w, "_conn", None) is not None:
        return w._conn
    return None


def _player_id(conn) -> str | None:
    res = conn.execute(
        "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1"
    )
    return res.get_next()[0] if res.has_next() else None


@router.get("/api/body/status")
def body_status(ids: str = ""):
    if not ids:
        raise HTTPException(status_code=400, detail="Bad character ids")
    raw_ids = ids.split(",")
    if len(raw_ids) > 64 or any(not _CID_RE.match(cid) for cid in raw_ids):
        raise HTTPException(status_code=400, detail="Bad character ids")

    unique_ids = list(dict.fromkeys(raw_ids))
    if not body_bake.enabled():
        return {"bodies": {cid: None for cid in unique_ids}}

    conn = _live_conn()
    if conn is None or world_manager.maintenance.is_set():
        raise HTTPException(status_code=503, detail="World maintenance in progress")

    pid = _player_id(conn)
    if not pid:
        return {"bodies": {cid: None for cid in unique_ids}}

    others = [cid for cid in unique_ids if cid != pid]
    met = met_set(conn, pid, others) if others else set()
    allowed = met | {pid}
    allowed_ids = [cid for cid in unique_ids if cid in allowed]
    baked = body_bake.status(conn, allowed_ids) if allowed_ids else {}
    return {"bodies": {cid: (baked.get(cid) if cid in allowed else None) for cid in unique_ids}}


@router.get("/api/body/{cid}/{key}")
def get_body_glb(cid: str, key: str):
    if not _CID_RE.match(cid) or not _KEY_RE.match(key):
        raise HTTPException(status_code=400, detail="Bad body id or key")
    if not body_bake.enabled():
        raise HTTPException(status_code=404, detail="Body bake service disabled")
    bdir = body_bake.bodies_dir()
    if not bdir:
        raise HTTPException(status_code=404, detail="No body for this soul")
    path = os.path.join(bdir, cid, f"{key}.glb")
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="No body for this soul")
    return FileResponse(path, media_type="model/gltf-binary", headers=_IMMUTABLE_CACHE)
