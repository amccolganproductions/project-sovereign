"""
Towns endpoint (Living Towns) - the Towns book's data (db/towns_book.py). Reads only.

Wire-up (main.py, beside finance_api; and in the reopen list):
    import towns_api
    towns_api.configure(conn)
    app.include_router(towns_api.router)
"""
from fastapi import APIRouter, HTTPException

router = APIRouter()

_conn = None


def configure(conn):
    global _conn
    _conn = conn


def _player_id():
    res = _conn.execute(
        "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    if res.has_next():
        return res.get_next()[0]
    raise HTTPException(status_code=404, detail="No player character")


@router.get("/api/towns/book")
def get_towns_book():
    """The seat county's towns and villages, their heads, and each one's last REPORTED render."""
    from db import towns_book
    return towns_book.view(_conn, _player_id())


@router.get("/api/towns/place/{place_id}")
def get_towns_place(place_id: str):
    """One place of the seat county opened in the book (B10): its head's circle, its signed
    buildings, its open matters, its works. 404 for a place the book does not cover. The work
    order itself is the Economy book's own POST /api/finance/work/start."""
    from db import towns_book
    pid = _player_id()
    # The shared connection (second review B10): matters._member_docket keeps a module dict
    # keyed by id(conn) and is not thread-safe, and a second Connection on the live read-write
    # Database is not read-only anyway. The page costs ~1.2 s on it; that is accepted.
    out = towns_book.place_view(_conn, pid, place_id)
    if out is None:
        raise HTTPException(status_code=404, detail="Not a town or village of your seat county")
    return out
