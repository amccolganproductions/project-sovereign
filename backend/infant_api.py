"""infant_api.py — HTTP API and narrow prompt/room helpers for the Babies Epic."""
from __future__ import annotations
import datetime, json
from typing import Optional
from fastapi import APIRouter
from pydantic import BaseModel
import mainref
from db.ages import ADULT_AGE, is_infant

router = APIRouter()
_conn = None

def configure(conn): global _conn; _conn = conn
def _c(): m = mainref.live_main(); return m.conn if (m and getattr(m, "conn", None) is not None) else _conn
def _locs(): return getattr(mainref.live_main(), "character_locations", None) or {}
def _one(conn, q, p=None): r = conn.execute(q, p or {}); return r.get_next() if r.has_next() else None
def _rows(conn, q, p=None):
    r, out = conn.execute(q, p or {}), []
    while r.has_next(): out.append(r.get_next())
    return out

def _clock(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not row or not row[0]: return 0, 0, None
    d = datetime.date.fromisoformat(row[0][:10]) if isinstance(row[0], str) else row[0]
    return d.toordinal(), int(row[1] or 0), d

def _age_on(dob, today):
    if not dob or not today: return None
    d = datetime.date.fromisoformat(dob[:10]) if isinstance(dob, str) else dob
    return today.year - d.year - ((today.month, today.day) < (d.month, d.day))

def _player_id(conn): r = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1"); return r[0] if r else None
def _ic():
    try: from db import infant_care; return infant_care
    except Exception: return None
def _parents_of(conn, child_id: str, extra: set[str] | None = None) -> set[str]:
    out = set(extra or ())
    for q in ("MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character {id: $k}) RETURN p.id",
              "MATCH (k:Character {id: $k})-[:IS_CHILD_OF]->(p:Character) RETURN p.id"):
        out.update(r[0] for r in _rows(conn, q, {"k": child_id}) if r and r[0])
    return out

def mint_infant_met(conn, pid: str, infant_id: str) -> None:
    if not conn or not pid or not infant_id or pid == infant_id: return
    m, (d_ord, m_cur, _) = mainref.live_main(), _clock(conn)
    for fn in (lambda: m and hasattr(m, "ensure_has_met") and m.ensure_has_met(conn, pid, infant_id),
               lambda: __import__("db.name_knowledge", fromlist=["ensure_knows_name"]).ensure_knows_name(conn, pid, infant_id, "met", d_ord * 1440 + m_cur),
               lambda: __import__("portrait_engine").enqueue(conn, infant_id)):
        try: fn()
        except Exception: pass

def _carry_blocked_reason(conn, pid: str, room_id: Optional[str], day_ord: int = 0, minute: int = 0) -> Optional[str]:
    checks = (
        (lambda: __import__("db.fight", fromlist=["current"]).current(conn) is not None,
         "You cannot hold a babe while fighting."),
        (lambda: pid and (__import__("db.pose_book", fromlist=["peek"]).peek(conn, pid, day_ord * 1440 + minute) or {}).get("verb") in ("lie", "sleep"),
         "Rise before taking the babe into your arms."),
        (lambda: room_id and '"column"' in str((_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": room_id}) or [""])[0] or ""),
         "You cannot carry a babe on horseback in the riding column."),
    )
    for pred, msg in checks:
        try:
            if pred(): return msg
        except Exception: pass
    return None

def sync_carried_move(conn, carrier_id: str, new_room: Optional[str], locs: dict) -> Optional[str]:
    ic = _ic()
    try:
        if ic and conn and carrier_id and new_room and (iid := ic.carried_by(conn, carrier_id)):
            locs[iid] = new_room; return iid
    except Exception: pass
    return None

def settle_player_carried_if_needed(conn, pid: str, reason: str, locs: dict) -> Optional[dict]:
    ic = _ic()
    try:
        if ic and conn and pid and (iid := ic.carried_by(conn, pid)):
            res = ic.settle_carried(conn, pid, reason=reason)
            if isinstance(res, dict) and res.get("room_id"): locs[iid] = res["room_id"]
            return res
    except Exception: pass
    return None

def eligible_godparent_options(conn, pid: str, child_id: str) -> list[dict]:
    if not conn or not pid or not child_id: return []
    _d, _m, today = _clock(conn)
    parents = _parents_of(conn, child_id, {pid})
    phome = (_one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.home_id, '')", {"p": pid}) or [""])[0]
    out, seen = [], set()
    for cid, name, dob, roles, home_id, council_of in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND coalesce(c.is_placeholder, false) = false "
              "RETURN c.id, c.name, c.dob, c.roles, coalesce(c.home_id, ''), coalesce(c.council_of, '') ORDER BY c.name, c.id"):
        age = _age_on(dob, today)
        if not cid or not name or cid in parents or cid == child_id or cid in seen or age is None or age < ADULT_AGE: continue
        if phome and home_id != phome and council_of != pid: continue
        seen.add(cid)
        rlist = [r for r in (roles or []) if r not in ("Resident", "Player", "Shadow", "Contact")]
        out.append({"id": cid, "name": name, "role": rlist[0] if rlist else "Courtier"})
        if len(out) >= 24: break
    return out

def godparent_asks_for_talk(conn, pid: str, members: list[str]) -> dict:
    _d, _m, today = _clock(conn) if conn and pid and members else (0, 0, None)
    if not today: return {}
    kids, seen_k = [], set()
    for q in ("MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(k:Character) WHERE coalesce(k.is_dead, false) = false RETURN k.id, k.name, k.dob ORDER BY k.dob DESC, k.id",
              "MATCH (k:Character)-[:IS_CHILD_OF]->(p:Character {id: $p}) WHERE coalesce(k.is_dead, false) = false RETURN k.id, k.name, k.dob ORDER BY k.dob DESC, k.id"):
        for kid, kname, kdob in _rows(conn, q, {"p": pid}):
            if kid not in seen_k and is_infant(_age_on(kdob, today)): seen_k.add(kid); kids.append((kid, kname or "your child"))
    try: from db import town_rites as _tr
    except Exception: _tr = None
    target = None
    for kid, kname in kids:
        if _tr and _tr.godparents_of(conn, kid): continue
        ev = _one(conn, "MATCH (e:EventNode) WHERE e.detail CONTAINS $k AND e.detail CONTAINS 'godparent' RETURN e.detail ORDER BY e.id LIMIT 1", {"k": kid})
        try:
            if ev and ev[0] and json.loads(ev[0]).get("godparent"): continue
        except Exception: pass
        target = (kid, kname); break
    if not target: return {}
    kid, kname = target; parents = _parents_of(conn, kid, {pid})
    rel = _one(conn, "MATCH (c:Character {id: $k})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.id ORDER BY r.id LIMIT 1", {"k": kid})
    rite_word = _tr.rite_noun("baptism", rel[0] if rel else "") if _tr else "baptism"
    out = {}
    for cid in sorted(members):
        if cid in parents or cid == kid: continue
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, coalesce(c.is_dead, false)", {"c": cid})
        if row and not row[1] and (_age_on(row[0], today) is None or _age_on(row[0], today) >= ADULT_AGE):
            out[cid] = {"child_id": kid, "child_name": kname, "rite": rite_word}
    return out

def enrich_room_infants(conn, pid: str, room_id: str, infants: list[dict], locs: dict) -> None:
    if not infants or not conn: return
    ic, (day_ord, minute, _), pending_ids = _ic(), _clock(conn), set()
    try:
        from db import lifecycle_engine as _le
        if hasattr(_le, "list_pending_namings"):
            pending_ids = {str(p.get("child_id") or "") for p in (_le.list_pending_namings(conn, heard_only=False) or [])}
        if hasattr(_le, "mark_naming_heard"):
            for inf in infants:
                if inf["id"] in pending_ids:
                    _le.mark_naming_heard(conn, inf["id"])
                    mint_infant_met(conn, pid, inf["id"])
    except Exception: pass
    meta = {r[0]: (bool(r[1]), r[2] or "") for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.is_noble, false), coalesce(c.physique, '')",
        {"ids": [inf["id"] for inf in infants]})}
    for inf in infants:
        iid = inf["id"]; is_noble, phys_raw = meta.get(iid, (False, ""))
        carrier = ic.carrier_of(conn, iid) if ic else None
        pal = ic.infant_visual_palette(iid, is_noble, phys_raw, inf.get("gender") or "") if ic and hasattr(ic, "infant_visual_palette") else {}
        inf.update({"carrier_id": carrier, "mood": ic.infant_mood(conn, iid, day_ord, minute) if ic else "sleeping",
                    "is_noble": is_noble, "unnamed": iid in pending_ids,
                    "carer_options": ic.eligible_carers_in_room(conn, iid, room_id, exclude_cid=pid) if ic and room_id else [],
                    **{k: pal[k] for k in ("complexion", "hair_colour", "swaddle_hex", "band_hex", "bonnet_hex") if k in pal}})
        if carrier: inf["station_id"] = None

def build_babes_prompt_line(conn, speaker: dict, player: Optional[dict], locs: dict) -> str:
    room_id = locs.get(speaker.get("id")) if conn and speaker else None
    day_ord, minute, today = _clock(conn) if room_id else (0, 0, None)
    here = sorted(cid for cid, r in locs.items() if r == room_id) if room_id and today else []
    babes = [(c, n or "the babe") for c, n, dob in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.dob ORDER BY c.name, c.id",
        {"ids": here}) if is_infant(_age_on(dob, today))] if here else []
    if not babes: return ""
    ic, sid, pid, cache = _ic(), speaker.get("id"), (player or {}).get("id"), {}
    _who = lambda c: "you" if c == sid else ((player or {}).get("name") or "the lord") if c == pid else cache.setdefault(
        c, (_one(conn, "MATCH (x:Character {id: $c}) RETURN x.name", {"c": c}) or ["someone"])[0] or "someone")
    has_cradle = any("cradle" in str(r[0] or "").lower() for r in _rows(
        conn, "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' RETURN a.name", {"r": room_id}))
    rest_phrase = "lies in a cradle here" if has_cradle else "lies nearby"
    bits = [f"you carry the infant {nm} ({m})" if car == sid else f"{_who(car)} holds the infant {nm} ({m})" if car
            else f"the infant {nm} {rest_phrase} ({m})"
            for iid, nm in babes[:3] for m, car in [((ic.infant_mood(conn, iid, day_ord, minute) if ic else "sleeping"),
                                                     (ic.carrier_of(conn, iid) if ic else None))]]
    import dialogue_dynamic_prompts as ddp
    s = "; ".join(bits)
    return "\n" + ddp.fill(ddp.DYN_INFANTS_IN_ROOM, summary=s[0].upper() + s[1:]) + "\n"

class InfantCarryReq(BaseModel):
    action: str; infant_id: str; target_id: Optional[str] = None; station_id: Optional[str] = None
class InfantNameReq(BaseModel): child_id: str; first_name: str; godparent_id: Optional[str] = ""
class InfantGodparentReq(BaseModel): child_id: str; godparent_id: str

@router.post("/api/infant/carry")
def post_infant_carry(req: InfantCarryReq):
    conn, ic, locs = _c(), _ic(), _locs(); pid = _player_id(conn) if conn else None
    if not conn or not pid or not ic: return {"ok": False, "error": "Infant care unavailable."}
    room_id, (day_ord, minute, today) = locs.get(pid), _clock(conn)
    irow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.dob, coalesce(c.is_dead, false)", {"c": req.infant_id})
    if not irow or irow[2] or not is_infant(_age_on(irow[1], today)): return {"ok": False, "error": "That is no babe in arms."}
    iname, act = irow[0] or "the babe", (req.action or "").strip().lower()
    if not room_id or (locs.get(req.infant_id) != room_id and ic.carrier_of(conn, req.infant_id) != pid):
        return {"ok": False, "error": f"{iname} is not at hand."}
    _ok = lambda msg, car, st=None: {"ok": True, "message": msg, "carrier_id": car, "station_id": st,
                                     "mood": ic.infant_mood(conn, req.infant_id, day_ord, minute)}
    if act in ("pick_up", "take_from"):
        cur = ic.carrier_of(conn, req.infant_id)
        if cur == pid: return _ok(f"You already hold {iname}.", pid)
        if blk := _carry_blocked_reason(conn, pid, room_id, day_ord, minute): return {"ok": False, "error": blk}
        if act == "take_from" and req.target_id and cur and cur != req.target_id: return {"ok": False, "error": f"They are not holding {iname}."}
        res = (ic.hand_over(conn, cur, pid, req.infant_id, day=day_ord, minute=minute) if act == "take_from" and cur
               else ic.pick_up(conn, pid, req.infant_id, room_id=room_id, day=day_ord, minute=minute))
        if not res.get("ok"): return {"ok": False, "error": res.get("error") or res.get("reason") or "Cannot pick up the babe."}
        ic.soothe_infant(conn, req.infant_id, pid, day_ord, minute); locs[req.infant_id] = room_id; mint_infant_met(conn, pid, req.infant_id)
        return _ok(f"You take {iname} into your arms.", pid)
    if act == "lay_down":
        res = ic.lay_down(conn, pid, req.infant_id, room_id=room_id, station_id=req.station_id)
        if not res.get("ok"): return {"ok": False, "error": res.get("error") or res.get("reason") or "There is nowhere to lay the babe."}
        locs[req.infant_id] = room_id
        return _ok(f"You lay {iname} gently down.", None, res.get("station_id"))
    if act == "hand_over":
        carers = ic.eligible_carers_in_room(conn, req.infant_id, room_id, exclude_cid=pid)
        to_cid = req.target_id or (carers[0]["id"] if carers else "")
        if not to_cid or not any(c["id"] == to_cid for c in carers): return {"ok": False, "error": "There is no suitable carer here to take the babe."}
        res = ic.hand_over(conn, pid, to_cid, req.infant_id, day=day_ord, minute=minute)
        if not res.get("ok"): return {"ok": False, "error": res.get("error") or res.get("reason") or "Could not hand over the babe."}
        locs[req.infant_id] = room_id; cname = next((c["name"] for c in carers if c["id"] == to_cid), "the carer")
        return _ok(f"You pass {iname} into {cname}'s arms.", to_cid)
    return {"ok": False, "error": f"Unknown infant carry action: {act}"}

@router.get("/api/infant/pending_namings")
def get_pending_namings():
    conn = _c(); pid = _player_id(conn) if conn else None
    if not conn or not pid: return {"ok": True, "items": []}
    try: from db import lifecycle_engine as _le; raw = list(_le.list_pending_namings(conn, heard_only=True) or []) if hasattr(_le, "list_pending_namings") else []
    except Exception: raw = []
    return {"ok": True, "items": [{
        "child_id": str(r["child_id"]), "gender": r.get("gender") or "", "mother_id": str(r.get("mother_id") or ""),
        "mother_name": r.get("mother_name") or ((_one(conn, "MATCH (c:Character {id: $m}) RETURN c.name", {"m": r.get("mother_id")}) or [""])[0] if r.get("mother_id") else ""),
        "suggested_first": r.get("suggested_first") or "", "house_suffix": r.get("house_suffix") or "",
        "dob": str(r.get("dob") or ""), "godparent_options": eligible_godparent_options(conn, pid, str(r["child_id"])),
    } for r in raw if r.get("child_id")]}

@router.post("/api/infant/name")
def post_infant_name(req: InfantNameReq):
    conn, first = _c(), " ".join((req.first_name or "").split()).strip(); pid = _player_id(conn) if conn else None
    if not conn or not pid or not first or len(first) > 40: return {"ok": False, "error": "Enter a valid given name (1-40 characters)."}
    try:
        from db import lifecycle_engine as _le
        if hasattr(_le, "complete_naming"):
            res = _le.complete_naming(conn, req.child_id, first, godparent_id=(req.godparent_id or "").strip())
            if res.get("ok"): mint_infant_met(conn, pid, req.child_id)
            return res
    except Exception as exc: return {"ok": False, "error": str(exc)}
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": req.child_id})
    if not row: return {"ok": False, "error": "No such child."}
    old = str(row[0] or ""); full = f"{first} of {old.split(' of ', 1)[1]}" if " of " in old else first
    conn.execute("MATCH (c:Character {id: $c}) SET c.name = $n", {"c": req.child_id, "n": full}); mint_infant_met(conn, pid, req.child_id)
    return {"ok": True, "name": full}

@router.post("/api/infant/godparent")
def post_infant_godparent(req: InfantGodparentReq):
    conn = _c()
    if not conn or not req.child_id or not req.godparent_id: return {"ok": False, "error": "Child and godparent are required."}
    try:
        from db import religion_ceremonies as _rc
        if hasattr(_rc, "set_baptism_godparent"): return _rc.set_baptism_godparent(conn, req.child_id, req.godparent_id)
    except Exception as exc: return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "Godparent assignment unavailable."}
