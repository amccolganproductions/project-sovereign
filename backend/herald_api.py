"""
herald_api.py - the lord's herald (deed-reactions P5; db/herald.py).

GET  /api/herald           - his herald, the souls he could appoint, whether the
                             herald is out on a cry
POST /api/herald/proclaim  - {deed_id, place_id}: send the herald to cry a matter
POST /api/herald/appoint   - {cid}: make a soul of his household the herald

Names only as the lord knows them (diplomacy.label_of). The envelope of a
write is {ok, reason?, lines}, as the other lord's-action endpoints.
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()
_conn = None   # fallback only: the live handle is war_api's


def configure(conn):
    global _conn
    _conn = conn


def _live():
    import war_api
    return war_api._conn or _conn


def _fail(reason):
    return {"ok": False, "reason": reason, "error": reason, "lines": []}


class ProclaimBody(BaseModel):
    deed_id: str
    place_id: str


class AppointBody(BaseModel):
    cid: str


@router.get("/api/herald")
def herald_state():
    conn = _live()
    if conn is None:
        return {"herald": None, "candidates": [], "busy": False}
    try:
        from db import diplomacy as dp
        from db import herald
        pid = dp.player_id(conn)
        hid = herald.herald_of(conn, pid) if pid else None
        out = {"herald": None, "candidates": [], "busy": False, "cry": None,
               "places": [], "wage": 0}
        if hid:
            ok, why = herald._free(conn, hid)
            out["herald"] = {"cid": hid, "name": dp.label_of(conn, pid, hid),
                             "free": bool(ok), "why": why}
            rides = herald.riding(conn, hid)
            out["busy"] = bool(rides)
            if rides:
                out["cry"] = _cry_of(conn, rides[0])
            try:
                out["wage"] = int(herald.seat_wage(conn, pid))
            except Exception:
                pass
        if pid:
            # P6: the household word for each (a courtier, a household knight)
            # so the Council window's list reads like its seats' lists
            out["candidates"] = [
                {"cid": c["cid"], "name": dp.label_of(conn, pid, c["cid"]),
                 "role": (c.get("key") or "").replace("_", " "),
                 # a lodged seeker the lord has heard of (herald.candidates)
                 "seeking_service": bool(c.get("seeking_service"))}
                for c in herald.candidates(conn, pid) if c["cid"] != hid][:20]
            if hid:
                out["places"] = _places(conn, pid)
        return out
    except Exception as exc:
        print(f"[herald] state skipped: {exc}")
        return {"herald": None, "candidates": [], "busy": False, "cry": None,
                "places": [], "wage": 0}


_PLACE_WORD = {"Fortification": "a castle", "Fort": "a fort",
               "Settlement": "a town", "Village": "a village"}
_PLACE_RANK = {"Fortification": 0, "Fort": 0, "Settlement": 1, "Village": 2}


def _cry_of(conn, inst):
    """The cry now riding (deed reactions P6): what, where, and when he is due
    to cry it - so the windows can say a cry is in flight."""
    from db import deeds
    from db import diplomacy as dp
    p = inst.get("payload") or {}
    kind = ""
    try:
        d = deeds.get(conn, p.get("deed_id") or "")
        kind = (d or {}).get("kind") or ""
    except Exception:
        pass
    import deeds_api
    row = deeds._one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name",
                     {"l": p.get("place_id") or ""})
    today = 0
    try:
        today = int(deeds._now(conn) // 1440)
    except Exception:
        pass
    arrive = int(inst.get("arrive_day") or 0)
    return {"deed_id": p.get("deed_id") or "",
            "kind_label": deeds_api.kind_label(kind) if kind else "a matter",
            "place_id": p.get("place_id") or "",
            "place_name": (row[0] if row and row[0] else "") or "the place",
            "arrive_day": arrive, "days": max(0, arrive - today) if today else 0}


def _places(conn, pid):
    """Where the lord may send his herald to cry (deed reactions P6): his own
    seat first, then the castles, towns and villages of the county it stands
    in, then the seats of the titles he holds elsewhere. One read per kind,
    no walk of the whole map. [{id, name, kind, seat}]."""
    from db import herald
    from db import word
    out, seen = [], set()

    def add(lid, name, typ, seat=False):
        if not lid or lid in seen or typ not in herald.PLACE_TYPES:
            return
        seen.add(lid)
        out.append({"id": lid, "name": name or "a place",
                    "kind": _PLACE_WORD.get(typ, "a place"), "seat": seat,
                    "_r": (0 if seat else 1, _PLACE_RANK.get(typ, 3), name or "")})

    seat_room = word.seat_of(conn, pid)
    seat = herald._enclosing(conn, seat_room) if seat_room else None
    county = None
    if seat:
        row = herald._one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name, l.type",
                          {"l": seat})
        if row:
            add(seat, row[0], row[1], seat=True)
        up = herald._one(conn, "MATCH (c:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $l}) "
                               "WHERE c.type = 'County' RETURN c.id ORDER BY c.id", {"l": seat})
        county = up[0] if up else None
    if county:
        for lid, name, typ in herald._rows(
                conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(l:LocationNode) "
                      "WHERE l.type IN $t RETURN l.id, l.name, l.type ORDER BY l.id",
                {"c": county, "t": list(herald.PLACE_TYPES)}):
            add(lid, name, typ)
    for lid, name, typ in herald._rows(
            conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(:TitleNode)"
                  "-[:CAPITAL_LOCATION]->(l:LocationNode) RETURN l.id, l.name, l.type "
                  "ORDER BY l.id", {"p": pid}):
        add(lid, name, typ)
    out.sort(key=lambda x: x["_r"])
    for x in out:
        x.pop("_r", None)
    return out[:24]


@router.post("/api/herald/proclaim")
def herald_proclaim(body: ProclaimBody):
    conn = _live()
    if conn is None:
        return _fail("the world is not ready")
    try:
        from db import diplomacy as dp, herald, matter_post
        pid, did, pl = dp.player_id(conn), (body.deed_id or "").strip(), (body.place_id or "").strip()
        if not pid or not did or not herald._knows(conn, pid, did): return _fail("there is no such matter")
        # WP-TRUTH (11-29): no rumour refusal here - a tale cries the same as a deed, or the
        # Cry button becomes a click-to-oracle (herald.proclaim has no such gate either).
        if not pl or not herald._one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.id", {"l": pl}): return _fail("there is no such place")
        g = matter_post.order_gate(conn, pid, "cry", {"deed_id": did, "place_id": pl})
        if g is not None: return g
        hid = herald.herald_of(conn, pid)
        if not hid: return _fail("you keep no herald")
        res = herald.proclaim(conn, hid, did, pl)
        if (res or {}).get("ok"): matter_post.clear_order_failure(conn, matter_post.order_key("cry", {"deed_id": did}))
        return res
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[herald] proclaim failed: {exc}")
        return _fail("the herald could not be sent")


@router.post("/api/herald/appoint")
def herald_appoint(body: AppointBody):
    conn = _live()
    if conn is None:
        return _fail("the world is not ready")
    try:
        from db import diplomacy as dp
        from db import herald
        pid = dp.player_id(conn)
        if not pid:
            return _fail("there is no lord")
        return herald.appoint(conn, pid, body.cid)
    except Exception as exc:
        print(f"[herald] appoint failed: {exc}")
        return _fail("the herald could not be appointed")
