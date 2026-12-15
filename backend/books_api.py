"""Physical Statecraft Books HTTP API (Epic 2.5 Wave 3b — Slice S4)."""
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from db import book_espionage as be, cooked_books as cb, finance_model as fm
from db import keys as K, statecraft_books as sb, treasury_chest as tc

router = APIRouter()
_conn = _get_room = _get_locations = None

_REASON_MSG = {
    "bad_args": "Missing or invalid book parameters.", "not_found": "No such book is here.",
    "not_statecraft_book": "That item is not a statecraft book.", "not_yours": "That book does not belong to your seal.",
    "not_owned": "You are not carrying that book.", "not_in_room": "You must stand in the same room as the book.",
    "no_such_room": "No table or desk stands in that room.", "not_lost": "That book is not missing.",
    "no_seat_room": "You have no seat keep desk to place a replacement upon.",
    "short_coin": "Your coffers do not hold enough silver for the clerks' fee.",
    "own_book": "That book already belongs to your own seal.", "already_carried": "You already carry that book in your satchel.",
    "not_accessible": "You do not have access to that book here.",
}

def configure(conn, get_room=None, get_locations=None):
    global _conn, _get_room, _get_locations
    _conn = conn
    if get_room is not None: _get_room = get_room
    if get_locations is not None: _get_locations = get_locations

def _player_id():
    row = K._one(_conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    if not row or not row[0]: raise HTTPException(status_code=404, detail="No player character")
    return str(row[0])

def _live_room(pid):
    if callable(_get_room):
        try:
            r = _get_room(pid)
            if r: return str(r)
        except Exception: pass
    row = K._one(_conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": str(pid)})
    return str(row[0]) if row and row[0] else ""

def _room_locations(room_id):
    locs = {str(r[0]): str(room_id) for r in K._rows(
        _conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"r": str(room_id)})} if room_id else {}
    if callable(_get_locations):
        try:
            for cid, r in (_get_locations() or {}).items():
                if str(r or "") == str(room_id): locs[str(cid)] = str(room_id)
                elif str(cid) in locs: locs.pop(str(cid), None)
        except Exception: pass
    return locs

def _now_min():
    try: from db import drama_engine; return int(drama_engine.now_abs(_conn))
    except Exception: return sb._today_ord(_conn) * 1440 + 600

def _room_name(room_id):
    row = K._one(_conn, "MATCH (l:LocationNode {id: $r}) RETURN l.name ORDER BY l.id LIMIT 1", {"r": str(room_id)}) if room_id else None
    return str(row[0] or room_id) if row else str(room_id or "")

def _item_row(item_id):
    return K._one(_conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) "
                  "OPTIONAL MATCH (i)-[:ITEM_AT]->(r:LocationNode) RETURN i.name, i.bonus, i.blob, o.id, r.id ORDER BY o.id, r.id LIMIT 1", {"i": str(item_id or "")})

def _book_room(blob, at_room):
    pl = blob.get("placed") if isinstance(blob.get("placed"), dict) else None
    return str((pl.get("room") if pl else "") or at_room or "")

def _is_book(bonus, blob): return bonus == sb.BOOK_BONUS or (isinstance(blob, dict) and blob.get("kind") == sb.BOOK_KIND)
def _err(r, **extra): return {"ok": False, "reason": r, "message": _REASON_MSG.get(r, r), **extra}

def _held_titles(pid):
    return [(str(r[0]), str(r[1] or r[0])) for r in K._rows(
        _conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.name ORDER BY t.id", {"p": str(pid)})]

def _book_entry(iid, name, blob, owner_cid, at_room, pid, title_names, room_cache):
    bt = str(blob.get("book_type") or "ledger")
    vk = str(blob.get("visual_kind") or sb.VISUAL_KINDS.get(bt, "ledger_book"))
    tid = str(blob.get("title_id") or blob.get("source_tid") or "")
    tname = str(blob.get("title_name") or blob.get("source_name") or title_names.get(tid) or (tc._name_of(_conn, tid) if tid else ""))
    pl = blob.get("placed") if isinstance(blob.get("placed"), dict) else None
    rid = str((pl.get("room") if pl else "") or at_room or "")
    stolen = bool(blob.get("stolen")) or (bt in sb.BOOK_TYPES and tid in title_names and bool(owner_cid) and owner_cid != pid and pl is None)
    if stolen: where, carried, lost, rid = "missing", False, True, ""
    elif pl is not None or (at_room and owner_cid != pid): where, carried, lost = "room", False, False
    elif owner_cid == pid: where, carried, lost, rid = "satchel", True, False, ""
    else: where, carried, lost, rid = "missing", False, True, ""
    if rid and rid not in room_cache: room_cache[rid] = _room_name(rid)
    return {"item_id": str(iid), "name": str(name or ""), "book_type": bt, "visual_kind": vk, "title_id": tid,
            "title_name": tname, "where": where, "room_id": rid, "room_name": room_cache.get(rid, ""),
            "carried": carried, "lost": lost, "copied_day": int(blob["copied_day"]) if blob.get("copied_day") else None}

@router.get("/api/books/state")
def get_books_state():
    pid = _player_id(); held = _held_titles(pid)
    title_names, room_cache, seen, books = dict(held), {}, set(), []
    for tid, tname in held:
        for bt in sb.BOOK_TYPES:
            iid = sb.book_id(bt, tid); row = _item_row(iid); seen.add(iid)
            if row:
                books.append(_book_entry(iid, row[0], K._blob(row[2]), str(row[3] or ""), str(row[4] or ""), pid, title_names, room_cache))
            elif sb._seat_room(_conn, tid, bt, holder_cid=pid)[1]:
                lbl = f"Ledger of {tname}" if bt == "ledger" else f"Muster Roll of {tname}"
                books.append({"item_id": iid, "name": lbl, "book_type": bt, "visual_kind": sb.VISUAL_KINDS[bt],
                              "title_id": tid, "title_name": tname, "where": "missing", "room_id": "",
                              "room_name": "", "carried": False, "lost": True, "copied_day": None})
    for iid, name, raw, ow, at_room in K._rows(
        _conn, "MATCH (i:ItemNode) WHERE i.bonus = $bn OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) "
               "OPTIONAL MATCH (i)-[:ITEM_AT]->(r:LocationNode) RETURN i.id, i.name, i.blob, o.id, r.id ORDER BY i.id", {"bn": sb.BOOK_BONUS}):
        iid_s, b, ow_s = str(iid), K._blob(raw), str(ow or "")
        if iid_s in seen or b.get("hidden_by"): continue
        if ow_s != pid and not (b.get("book_type") == "hidden_tally" and str(b.get("title_id") or "") in title_names): continue
        seen.add(iid_s); books.append(_book_entry(iid_s, name, b, ow_s, str(at_room or ""), pid, title_names, room_cache))
    st = sb.load_state(_conn)
    discoveries = [{"kind": str(d.get("kind") or ""), "tid": str(d.get("tid") or ""), "day": int(d.get("day") or 0),
                    "amount_d": int(d.get("amount_d") or 0), "note": str(d.get("note") or "")}
                   for d in (st.get("discovered_recent") or ()) if isinstance(d, dict)]
    return {"ok": True, "books": books, "stolen_notices": list((st.get("stolen_notice") or {}).get(pid) or ()), "recent_discoveries": discoveries}

class TakeBody(BaseModel): item_id: str
class LeaveBody(BaseModel): item_id: str; room_id: Optional[str] = None
class CopyBody(BaseModel): item_id: str; mode: str = "copy"
class ReplaceBody(BaseModel): title_id: str; book_type: str

@router.post("/api/books/take")
def post_books_take(body: TakeBody):
    pid = _player_id(); live_rid, row = _live_room(pid), _item_row(body.item_id)
    if not row: return _err("not_found", item_id=body.item_id)
    iname, bonus, raw, ow, at_room = row; b = K._blob(raw)
    if not _is_book(bonus, b) or b.get("hidden_by"): return _err("not_found", item_id=body.item_id)
    brid = _book_room(b, at_room)
    if not brid and str(ow or "") == pid: return _err("already_carried", item_id=body.item_id)
    if not live_rid or not brid or live_rid != brid: return _err("not_in_room", item_id=body.item_id)
    res = sb.take_book(_conn, pid, body.item_id, room_id=live_rid, now_min=_now_min())
    if not res.get("ok"): return _err(str(res.get("reason") or "bad_args"), item_id=body.item_id)
    return {"ok": True, "item_id": body.item_id, "message": f"You tuck {iname or 'the book'} into your satchel."}

@router.post("/api/books/leave")
def post_books_leave(body: LeaveBody):
    pid = _player_id(); live_rid = _live_room(pid); rid = str(body.room_id or "") or live_rid
    if not rid: return _err("no_such_room", item_id=body.item_id, room_id="")
    if body.room_id and live_rid and str(body.room_id) != live_rid: return _err("not_in_room", item_id=body.item_id, room_id=str(body.room_id))
    row = _item_row(body.item_id); iname = str(row[0] or "the book") if row else "the book"
    res = sb.leave_book(_conn, pid, body.item_id, rid, spot="table", now_min=_now_min())
    if not res.get("ok"): return _err(str(res.get("reason") or "bad_args"), item_id=body.item_id, room_id=rid)
    return {"ok": True, "item_id": body.item_id, "room_id": rid, "message": f"You set {iname} down in {_room_name(rid)}."}

@router.post("/api/books/copy")
def post_books_copy(body: CopyBody):
    pid, mode = _player_id(), str(body.mode or "copy").strip().lower()
    if mode not in ("copy", "steal"): return _err("bad_args", mode=mode, copy_item_id="", caught=False)
    row = _item_row(body.item_id)
    if not row: return _err("not_found", mode=mode, copy_item_id="", caught=False)
    iname, bonus, raw, _ow, at_room = row; b = K._blob(raw)
    if not _is_book(bonus, b) or b.get("hidden_by"): return _err("not_found", mode=mode, copy_item_id="", caught=False)
    live_rid, brid = _live_room(pid), _book_room(b, at_room)
    if not live_rid or not brid or live_rid != brid: return _err("not_in_room", mode=mode, copy_item_id="", caught=False)
    res = be.steal_or_copy_in_room(_conn, pid, body.item_id, mode=mode, day_ord=sb._today_ord(_conn),
                                   room_id=live_rid, locations=_room_locations(live_rid), now_min=_now_min())
    if not res.get("ok"): return _err(str(res.get("reason") or "bad_args"), mode=mode, copy_item_id="", caught=False)
    caught, lbl = bool(res.get("caught")), str(iname or "the book")
    msg = (f"You were spotted {'taking' if mode == 'steal' else 'copying'} {lbl}!" if caught
           else (f"You slip a secret copy of {lbl} into your satchel." if mode == "copy" else f"You take {lbl} into your satchel."))
    return {"ok": True, "mode": mode, "copy_item_id": str(res.get("item_id") or ""), "caught": caught, "message": msg}

def _rival_payload(item_id, iname, stid, sname, copy_kind, copied_day, figures):
    return {"ok": True, "kind": "rival_copy", "item_id": str(item_id), "name": str(iname or ""),
            "source_tid": stid, "source_name": sname, "copy_kind": copy_kind, "copied_day": int(copied_day or 0), "figures": dict(figures or {})}

@router.get("/api/books/inspect/{item_id}")
def get_books_inspect(item_id: str):
    pid, row = _player_id(), _item_row(item_id)
    if not row: return _err("not_found")
    iname, bonus, raw, ow, at_room = row; b = K._blob(raw)
    if not _is_book(bonus, b): return _err("not_statecraft_book")
    bt, live_rid, brid = str(b.get("book_type") or ""), _live_room(pid), _book_room(b, at_room)
    owns, in_room = (str(ow or "") == pid), bool(live_rid and brid and live_rid == brid)
    if bt == "hidden_tally":
        held_ids = {t for t, _ in _held_titles(pid)}
        if (b.get("hidden_by") and not owns) or not (owns or in_room or str(b.get("uncovered_by") or "") == pid or str(b.get("title_id") or "") in held_ids):
            return _err("not_accessible")
        diff = cb.compare_tally(_conn, item_id)
        if not diff: return _err("not_found")
        return {"ok": True, "kind": "hidden_tally", **{k: diff[k] for k in ("item_id", "name", "title_id", "title_name", "steward_cid", "steward_name", "total_real_d", "total_reported_d", "total_skim_d", "rows")}}
    if bt == "rival_copy":
        if not (owns or in_room): return _err("not_accessible")
        stid = str(b.get("source_tid") or b.get("title_id") or "")
        figs = dict(b.get("figures") or {})
        if isinstance(b.get("intent"), dict) and b["intent"] and "intent" not in figs:
            figs["intent"] = b["intent"]
        return _rival_payload(item_id, iname, stid, str(b.get("source_name") or (tc._name_of(_conn, stid) if stid else "")),
                              str(b.get("copy_kind") or "ledger"), b.get("copied_day"), figs)
    if bt in sb.BOOK_TYPES:
        tid, held_map = str(b.get("title_id") or ""), dict(_held_titles(pid))
        if tid not in held_map:
            if owns and b.get("stolen_from"):
                from db import realm_knowledge as rk
                rep = rk.report_of(_conn, pid, tid, sb._today_ord(_conn)) or {}
                return _rival_payload(item_id, iname, tid, tc._name_of(_conn, tid) if tid else "", be._norm_book_type(bt),
                                      rep.get("day") or sb._today_ord(_conn), b.get("figures") or rep.get("figures"))
            return _err("not_yours")
        bb = sb.book_balance_of(_conn, tid, now_day=sb._today_ord(_conn))
        return {"ok": True, "kind": bt, "item_id": str(item_id), "name": str(iname or ""), "title_id": tid,
                "title_name": held_map[tid], "book_balance_d": int(bb.get("bal_d") or 0),
                "book_reconciled_day": int(bb.get("reconciled_day") or 0),
                "shortfall_known_d": int(bb.get("shortfall_known_d") or 0), "shortfall_note": str(bb.get("shortfall_note") or "")}
    return _err("not_statecraft_book")

@router.post("/api/books/replace")
def post_books_replace(body: ReplaceBody):
    pid = _player_id()
    res = sb.replace_lost_book(_conn, pid, body.title_id, body.book_type, day_ord=sb._today_ord(_conn))
    if not res.get("ok"):
        r = str(res.get("reason") or "bad_args")
        out = {"ok": False, "item_id": str(res.get("item_id") or ""), "fee_d": 0, "reason": r, "message": str(res.get("error") or _REASON_MSG.get(r, r))}
        if res.get("discovered"): out.update({"shortfall_discovered": True, "shortfall_d": int(res.get("shortfall_d") or 0)})
        return out
    fee = int(res.get("cost_d") or 0)
    return {"ok": True, "item_id": str(res["item_id"]), "fee_d": fee,
            "message": f"Your clerks draft a fresh {'ledger' if body.book_type == 'ledger' else 'muster roll'} for {fm.fmt_lsd(fee)}."}
