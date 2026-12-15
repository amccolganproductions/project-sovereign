"""keys_api.py — the lord's keys, by chip (inn-arrival W2c; db/key_deeds.py holds the rules).

  GET  /api/keys/ring                     -> {keys: [{key_id, label, live, issuer, room_name, inn?}]}
  POST /api/keys/give        {key_id, to} -> {ok, key_id, to, label, gift} | {ok: false, reason}
  POST /api/keys/demand      {key_id, holder}
       -> {ok, handed: true, key_id, label}            his servant hands it over at once
       -> {ok, offer: true, token: {verb: "demand_key", target_cid, key_id}}
          anyone else answers in the talk: the client sends `token` as a parley chip token
       -> {ok: false, reason}
  POST /api/keys/return      {key_id}     -> {ok, key_id, label} | {ok: false, reason}
       an inn's key back to the house, in that inn's town (the muster panel's Return)
  POST /api/keys/change_lock {room_id}    -> {ok, epoch, keys, paid, lock_rooms} | {ok: false, reason}
       a door of his own keep, refitted at once for key_deeds.LOCK_FEE; he must stand at the keep
  GET  /api/keys/held?cid=                -> {keys: [{key_id, label}]} what he may ask back of her
  GET  /api/keys/locks?room_id=           -> {room_id, can_change, reason, fee, doors}
  POST /api/keys/try_door    {a, b}       -> {ring_gone, holds_key, can_change_lock, lock_room_id}
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()

_conn = None


def configure(conn):
    global _conn
    _conn = conn


def _player_id():
    res = _conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    if res.has_next():
        return res.get_next()[0]
    raise HTTPException(status_code=404, detail="No player character")


def _now():
    from db import lodging
    return lodging.now_abs(_conn)


def _company():
    """The souls who ride with him on the pending trip (the muster's party), if any."""
    try:
        import travel_api
        p = travel_api._load_pending()
        return travel_api._trip_company((p or {}).get("row")) if p else []
    except Exception:
        return []


class GiveBody(BaseModel):
    key_id: str
    to: str


class DemandBody(BaseModel):
    key_id: str
    holder: str


class KeyBody(BaseModel):
    key_id: str


class LockBody(BaseModel):
    room_id: str


@router.get("/api/keys/ring")
def get_ring():
    from db import key_deeds
    return {"keys": key_deeds.ring_view(_conn, _player_id())}


@router.post("/api/keys/give")
def post_give(body: GiveBody):
    from db import key_deeds
    return key_deeds.give_key(_conn, _player_id(), body.key_id, body.to, now_min=_now())


@router.post("/api/keys/demand")
def post_demand(body: DemandBody):
    from db import key_deeds
    res = key_deeds.demand_key(_conn, _player_id(), body.holder, body.key_id)
    if res.get("offer"):
        r = res["reach"]
        return {"ok": True, "offer": True,
                "token": {"verb": key_deeds.DEMAND_VERB, "target_cid": r["target_cid"],
                          "key_id": r["key_id"]}}
    return res


@router.post("/api/keys/return")
def post_return(body: KeyBody):
    from db import key_deeds
    return key_deeds.return_inn_key(_conn, _player_id(), body.key_id, _company())


@router.post("/api/keys/change_lock")
def post_change_lock(body: LockBody):
    from db import key_deeds
    return key_deeds.change_lock(_conn, body.room_id, _player_id(), now_min=_now())


@router.get("/api/keys/held")
def get_held(cid: str):
    """The keys `cid` carries that the lord may ask back (key_deeds.claimable, FX-A): one HE
    GAVE her, or one stolen from him whose theft he knows was her hand. Never an officer's
    office key, never a companion's own inn chamber key, never a stranger's stolen pocket
    before he knows it. What an "Ask for a key back" chip may name. [{key_id, label}]."""
    from db import key_deeds, keys
    pid = _player_id()
    out = []
    for k in keys.keys_of(_conn, cid):
        try:
            if key_deeds.claimable(_conn, pid, cid, k.get("blob") or {}):
                out.append({"key_id": k["id"], "label": k.get("name") or "a key"})
        except Exception:
            continue
    return {"keys": out}


@router.get("/api/keys/locks")
def get_locks(room_id: str):
    """The locks of `room_id` the lord may have changed (key_deeds.change_lock_view): a locked
    door of his own keep, he standing at that keep - offered with or WITHOUT a key on him (a cut
    ring, a key given away). -> {room_id, can_change, reason, fee, doors: [{door, lock_room,
    label}]}; POST /api/keys/change_lock {room_id} does it."""
    from db import key_deeds
    return key_deeds.change_lock_view(_conn, _player_id(), room_id)


class DoorBody(BaseModel):
    a: str
    b: str


@router.post("/api/keys/try_door")
def post_try_door(body: DoorBody):
    """He reaches for the key at the locked door between `a` and `b` (the client's own
    locked-door refusal). -> {ring_gone: narration | null (shown once: the theft is now
    NOTICED), holds_key (fresh), can_change_lock, lock_room_id}."""
    from db import key_deeds
    return key_deeds.try_door(_conn, _player_id(), body.a, body.b, _now())
