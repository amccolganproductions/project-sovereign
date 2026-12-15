"""Physical Ledger & Muster Roll items, non-live Book Balance, bounced-bill
shortfall discovery, and monthly chest count (Epic 2.5 Wave 3a).
State lives in `GameState.statecraft_books` (post-commit JSON only; Kuzu Laws #4/#10/#13)."""
import datetime, json, uuid
from db import finance_model as fm, keys as K, treasury_chest as tc

BOOK_BONUS = BOOK_KIND = "statecraft_book"
BOOK_TYPES = ("ledger", "muster_roll")
VISUAL_KINDS = {"ledger": "ledger_book", "muster_roll": "muster_roll", "hidden_tally": "hidden_tally", "rival_copy": "rival_copy"}
DISCOVERED_CAP, REPLACE_COST_D, _PURSE_SEEN_CAP, _PURSE_KEEP_DAYS = 8, 24, 40, 30
_ROOM_PREF = {"ledger": ("steward_room", "counting", "muniment_room", "solar", "lord_chamber", "great_hall"),
              "muster_roll": ("war_room", "guard_room", "council", "solar", "lord_chamber", "great_hall")}
_NAME_PREF = {"ledger": ("steward", "counting", "exchequer", "muniment", "solar"),
              "muster_roll": ("war room", "guard", "council", "solar")}
_BAL_KEYS = ("bal_d", "reconciled_day", "shortfall_known_d", "shortfall_day", "shortfall_note", "concealed_d")

def _today_ord(conn):
    r = K._one(conn, "MATCH (g:GameState) RETURN g.current_date ORDER BY g.id LIMIT 1")
    d = r[0] if r and r[0] else datetime.date(1066, 1, 1)
    return (d.date() if hasattr(d, "date") else d).toordinal()
def actual_title_gold(conn, tid):
    r = K._one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0) ORDER BY t.id LIMIT 1", {"t": str(tid)})
    return max(0, int(r[0] or 0)) if r else 0
def _set_owner(conn, iid, owner):
    conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": str(iid)})
    if owner: conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": str(owner), "i": str(iid)})
def _room_ok(conn, rid):
    return bool(rid and K._one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.id ORDER BY r.id LIMIT 1", {"r": str(rid)}))
def book_id(book_type, title_id): return f"{'ledger' if book_type == 'ledger' else 'muster'}_{title_id}"
def _pub(e): return {k: (str(e.get(k) or "") if k == "shortfall_note" else int(e.get(k) or 0)) for k in _BAL_KEYS}

def ensure_schema(conn):
    """Idempotently ensure GameState.statecraft_books exists (never inside an open txn)."""
    if conn is None or conn.__dict__.get("_sov_ddl_statecraft_books"): return
    try:
        if "statecraft_books" not in {r[1] for r in K._rows(conn, "CALL table_info('GameState') RETURN *")}:
            conn.execute("ALTER TABLE GameState ADD statecraft_books STRING DEFAULT ''")
            conn.__dict__.pop("_sov_cols", None)
    except Exception as exc: print(f"[statecraft_books] ensure_schema skipped: {exc}")
    conn.__dict__["_sov_ddl_statecraft_books"] = True

def _norm(raw):
    st = dict(K._blob(raw))
    if not isinstance(st.get("book_bal"), dict): st["book_bal"] = {}
    if not isinstance(st.get("discovered_recent"), list): st["discovered_recent"] = []
    if not isinstance(st.get("stolen_notice"), dict): st["stolen_notice"] = {}
    return st
def load_state(conn):
    ensure_schema(conn)
    try:
        r = K._one(conn, "MATCH (g:GameState) RETURN coalesce(g.statecraft_books, '') ORDER BY g.id LIMIT 1")
        return _norm(r[0] if r else "")
    except Exception: return _norm({})
def save_state(conn, state):
    """Post-commit write of GameState.statecraft_books (Kuzu Laws #4/#10)."""
    ensure_schema(conn); st = _norm(state); st["discovered_recent"] = list(st["discovered_recent"])[-DISCOVERED_CAP:]
    conn.execute("MATCH (g:GameState) SET g.statecraft_books = $s", {"s": json.dumps(st, separators=(",", ":"))})
def record_discovery(conn, kind, tid, amount_d, note, *, day_ord=None, state=None):
    st = state if isinstance(state, dict) else load_state(conn)
    rec = {"kind": str(kind), "tid": str(tid), "day": (int(day_ord) if day_ord is not None else _today_ord(conn)),
           "amount_d": int(amount_d or 0), "note": str(note or "")}
    lst = st.setdefault("discovered_recent", []); lst.append(rec); del lst[:-DISCOVERED_CAP]
    if state is None: save_state(conn, st)
    return rec
def add_stolen_notice(conn, pid, note):
    if not pid or not note: return
    st = load_state(conn); b = st["stolen_notice"].setdefault(str(pid), [])
    b.append(str(note)); del b[:-DISCOVERED_CAP]; save_state(conn, st)
def pop_stolen_notices(conn, pid):
    if not pid: return []
    st = load_state(conn); notes = list(st["stolen_notice"].pop(str(pid), ()) or ())
    if notes: save_state(conn, st)
    return notes

def _seat_room(conn, title_id, book_type, *, holder_cid=None, fort_id=None):
    from db import knights
    fort = str(fort_id or "") or str(knights.seat_fort_of(conn, title_id, holder_cid=holder_cid) or "")
    rooms = tc._fort_rooms(conn, fort) if (fort and book_type in _ROOM_PREF) else []
    if not rooms: return fort, ""
    by_role = {}
    for rid, _nm, b in rooms:
        for tag in (b.get("room_role"), b.get("plan_key"), b.get("kind")):
            if tag: by_role.setdefault(str(tag), rid)
    for tag in _ROOM_PREF[book_type]:
        if tag in by_role: return fort, by_role[tag]
    for w in _NAME_PREF[book_type]:
        for rid, nm, _b in rooms:
            if w in nm.lower(): return fort, rid
    return fort, ""

def _mint_book(conn, iid, book_type, title_id, tname, fort_id, room_id, holder_cid):
    label = f"Ledger of {tname}" if book_type == "ledger" else f"Muster Roll of {tname}"
    blob = {"kind": BOOK_KIND, "book_type": str(book_type), "visual_kind": VISUAL_KINDS[book_type],
            "title_id": str(title_id), "title_name": str(tname), "fort_id": str(fort_id), "room_id": str(room_id),
            "unsellable": True, "kept": str(room_id), "carrier": None,
            "placed": {"room": str(room_id), "spot": "table", "x": None, "z": None, "by_cid": str(holder_cid or ""), "at_min": 0}}
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: 0, bonus: $bn, blob: $b})",
                 {"id": str(iid), "n": label, "bn": BOOK_BONUS, "b": json.dumps(blob, separators=(",", ":"))})
    if holder_cid: _set_owner(conn, iid, holder_cid)
    blob["id"] = str(iid); return blob

def ensure_book(conn, title_id, book_type, *, holder_cid=None, fort_id=None):
    """Idempotently ensure `ledger_<tid>` or `muster_<tid>` exists for a ruled title with a seat keep."""
    if book_type not in BOOK_TYPES or not title_id: return None
    holder = str(holder_cid or "") or str(tc._holder(conn, title_id) or "")
    if not holder: return None
    iid = book_id(book_type, title_id)
    row = K._one(conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) "
                       "RETURN i.blob, o.id, coalesce(o.is_dead, false) ORDER BY o.id LIMIT 1", {"i": iid})
    if row:
        b, ow, ow_dead = dict(K._blob(row[0])), str(row[1] or ""), bool(row[2])
        pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
        if pl is None and ow and not ow_dead: return {**b, "id": iid, "_status": "existing"}
        changed = False
        if pl is not None and ow != holder: _set_owner(conn, iid, holder); pl["by_cid"] = holder; changed = True
        if pl is None or not _room_ok(conn, pl.get("room")):
            fort, room = _seat_room(conn, title_id, book_type, holder_cid=holder, fort_id=fort_id)
            if room:
                b.update({"placed": {"room": room, "spot": "table", "x": None, "z": None, "by_cid": holder, "at_min": 0},
                          "room_id": room, "fort_id": fort, "kept": room, "carrier": None})
                if pl is None: _set_owner(conn, iid, holder)
                changed = True
        if changed: conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": json.dumps(b, separators=(",", ":"))})
        return {**b, "id": iid, "_status": "existing"}
    fort, room = _seat_room(conn, title_id, book_type, holder_cid=holder, fort_id=fort_id)
    if not room: return None
    out = _mint_book(conn, iid, book_type, title_id, tc._name_of(conn, title_id), fort, room, holder)
    out["_status"] = "minted"; return out

def reconcile_ruler(conn, ruler_cid):
    if not ruler_cid: return {}
    out = {}
    for (tid,) in K._rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                "WHERE coalesce(c.is_dead, false) = false RETURN t.id ORDER BY t.id", {"c": str(ruler_cid)}):
        minted = []
        for bt in BOOK_TYPES:
            try:
                res = ensure_book(conn, tid, bt, holder_cid=ruler_cid)
                if res and res.get("_status") == "minted": minted.append(res["id"])
            except Exception as exc: print(f"[statecraft_books] {tid}/{bt} skipped: {exc}")
        if minted: out[tid] = {"minted": minted}
    return out

def retire_lost(conn):
    """Retire core Ledgers/Muster Rolls whose title lacks a living holder (never touches tallies/copies)."""
    n = 0
    for iid, raw in K._rows(conn, "MATCH (i:ItemNode) WHERE i.bonus = $bn RETURN i.id, i.blob ORDER BY i.id", {"bn": BOOK_BONUS}):
        b = K._blob(raw)
        if b.get("kind") != BOOK_KIND or b.get("book_type") not in BOOK_TYPES: continue
        tid = str(b.get("title_id") or "")
        if not tid or not tc._holder(conn, tid):
            conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid}); n += 1
    return n

def reconcile_all(conn):
    try: retire_lost(conn)
    except Exception as exc: print(f"[statecraft_books] retire skipped: {exc}")
    out = {}
    for (cid,) in K._rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                                "WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id ORDER BY c.id"):
        r = reconcile_ruler(conn, cid)
        if r: out.update(r)
    return out

def books_for_title(conn, title_id):
    if not title_id: return []
    holder, ids, out = str(tc._holder(conn, title_id) or ""), [book_id(bt, title_id) for bt in BOOK_TYPES], []
    for iid, name, raw, ow in K._rows(conn, "MATCH (i:ItemNode) WHERE i.id IN $ids OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) "
                                            "RETURN i.id, i.name, i.blob, o.id ORDER BY i.id", {"ids": ids}):
        b, ow_s = K._blob(raw), str(ow or "")
        pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
        status = "placed" if pl is not None else ("stolen" if (b.get("stolen") or (holder and ow_s and ow_s != holder)) else "carried")
        out.append({"id": str(iid), "name": str(name or ""), "book_type": str(b.get("book_type") or ""),
                    "visual_kind": str(b.get("visual_kind") or VISUAL_KINDS.get(b.get("book_type"), "ledger_book")),
                    "title_id": str(b.get("title_id") or title_id), "owner_cid": ow_s, "status": status,
                    "room_id": str((pl or {}).get("room") or b.get("room_id") or ""), "fort_id": str(b.get("fort_id") or ""),
                    "carrier": str(b.get("carrier") or ("" if pl is not None else ow_s)), "spot": str((pl or {}).get("spot") or "")})
    return out

def take_book(conn, pid, item_id, *, room_id=None, now_min=0):
    if not pid or not item_id: return {"ok": False, "reason": "bad_args"}
    row = K._one(conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) "
                       "RETURN i.blob, o.id ORDER BY o.id LIMIT 1", {"i": str(item_id)})
    if not row: return {"ok": False, "reason": "not_found"}
    b, ow = K._blob(row[0]), str(row[1] or "")
    if b.get("kind") != BOOK_KIND: return {"ok": False, "reason": "not_statecraft_book"}
    tid = str(b.get("title_id") or "")
    if ow != str(pid) and (not tid or str(tc._holder(conn, tid) or "") != str(pid)): return {"ok": False, "reason": "not_yours"}
    pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
    if room_id and pl and str(pl.get("room") or "") != str(room_id): return {"ok": False, "reason": "not_in_room", "room_id": str(pl.get("room") or "")}
    from db import room_items
    room_items.unplace_item(conn, str(item_id), kept="carried", carrier=str(pid)); _set_owner(conn, item_id, pid)
    try: conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": str(item_id)})
    except Exception: pass
    return {"ok": True, "item_id": str(item_id), "book_type": str(b.get("book_type") or ""), "title_id": tid, "carried": True}

def leave_book(conn, pid, item_id, room_id, *, spot="table", now_min=0):
    if not pid or not item_id or not room_id: return {"ok": False, "reason": "bad_args"}
    row = K._one(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.blob ORDER BY i.id LIMIT 1", {"p": str(pid), "i": str(item_id)})
    if not row: return {"ok": False, "reason": "not_owned"}
    if K._blob(row[0]).get("kind") != BOOK_KIND: return {"ok": False, "reason": "not_statecraft_book"}
    if not _room_ok(conn, room_id): return {"ok": False, "reason": "no_such_room"}
    from db import room_items
    res = room_items.place_item(conn, str(item_id), str(room_id), spot=spot, by_cid=str(pid), now_min=now_min)
    if not res.get("ok"): return res
    b2 = dict(K._blob((K._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob ORDER BY i.id LIMIT 1", {"i": str(item_id)}) or [""])[0]))
    b2["room_id"] = str(room_id); conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": str(item_id), "b": json.dumps(b2, separators=(",", ":"))})
    try: conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": str(item_id)})
    except Exception: pass
    return {"ok": True, "item_id": str(item_id), "room_id": str(room_id), "spot": res["placed"]["spot"]}

def replace_lost_book(conn, pid, title_id, book_type, *, day_ord=None, cost_d=None):
    if not pid or not title_id or book_type not in BOOK_TYPES: return {"ok": False, "reason": "bad_args"}
    if str(tc._holder(conn, title_id) or "") != str(pid): return {"ok": False, "reason": "not_yours"}
    iid = book_id(book_type, title_id)
    row = K._one(conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.name, i.blob, o.id ORDER BY o.id LIMIT 1", {"i": iid})
    if row:
        eb, eow = K._blob(row[1]), str(row[2] or "")
        epl = eb.get("placed") if isinstance(eb.get("placed"), dict) else None
        if not eb.get("stolen") and (eow == str(pid) or (epl is not None and _room_ok(conn, epl.get("room")))): return {"ok": False, "reason": "not_lost", "item_id": iid}
    fort, room = _seat_room(conn, title_id, book_type, holder_cid=pid)
    if not room: return {"ok": False, "reason": "no_seat_room"}
    fee, paid = (REPLACE_COST_D if cost_d is None else max(0, int(cost_d))), 0
    if fee > 0:
        chk = check_chest_spend(conn, title_id, fee, day_ord=day_ord)
        if not chk.get("ok"): return chk
        from db import purse
        paid = int(purse.transfer(conn, (purse.TITLE, str(title_id)), None, fee, f"Replacement {book_type.replace('_', ' ')}", day_ord=day_ord) or 0)
        if paid < fee: return {"ok": False, "reason": "short_coin"}
        book_balance_of(conn, title_id, now_day=day_ord)
    if row:
        eow = str(row[2] or "")
        if eow and eow != str(pid):
            copy_id = f"stolen_{book_type}_{title_id}_{uuid.uuid4().hex[:8]}"
            cb = {**K._blob(row[1]), "book_type": "rival_copy", "visual_kind": "rival_copy", "copy_kind": book_type, "source_tid": str(title_id), "stolen": True}
            conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: 0, bonus: $bn, blob: $b})",
                         {"id": copy_id, "n": str(row[0] or f"Stolen {book_type}"), "bn": BOOK_BONUS, "b": json.dumps(cb, separators=(",", ":"))})
            _set_owner(conn, copy_id, eow)
        conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})
    _mint_book(conn, iid, book_type, title_id, tc._name_of(conn, title_id), fort, room, pid)
    return {"ok": True, "item_id": iid, "book_type": book_type, "title_id": str(title_id), "room_id": room, "cost_d": paid, "replaced": True}

def _sync_purse(conn, tid, entry, day_ord, *, seed_only=False):
    if seed_only:
        fl = int(day_ord)
        try:
            rows = K._rows(conn, "MATCH (l:LedgerNode) WHERE l.title_id = $t AND l.kind = 'purse' AND l.day >= $fl "
                                 "RETURN l.id, l.day ORDER BY l.day, l.id", {"t": str(tid), "fl": fl})
        except Exception: return False
        entry["purse_floor"] = fl
        entry["purse_seen"] = sorted(str(r[0]) for r in rows if r[0])
        return True
    try: from db import opening_hook as _oh; hide_open = not _oh.is_surfaced(_oh._player_county_blob(conn)[2])
    except Exception: hide_open = False
    floor = int(entry.get("purse_floor") or 0)
    try:
        rows = K._rows(conn, "MATCH (l:LedgerNode) WHERE l.title_id = $t AND l.kind = 'purse' AND l.day >= $fl AND l.day <= $td "
                             "RETURN l.id, l.day, l.net ORDER BY l.day, l.id", {"t": str(tid), "fl": floor, "td": int(day_ord)})
    except Exception: return False
    seen, changed, max_day, rdays = set(entry.get("purse_seen") or ()), False, floor, {}
    for lid, lday, net in rows:
        lid_s = str(lid or "")
        if not lid_s or (hide_open and "|opening_" in lid_s): continue
        ld = int(lday or 0); rdays[lid_s] = ld; max_day = max(max_day, ld)
        if lid_s not in seen: entry["bal_d"] = max(0, int(entry.get("bal_d") or 0) + int(net or 0)); seen.add(lid_s); changed = True
    if changed:
        if len(seen) > _PURSE_SEEN_CAP and max_day > _PURSE_KEEP_DAYS:
            nf = max(floor, max_day - _PURSE_KEEP_DAYS)
            seen = {s for s in seen if rdays.get(s, max_day) >= nf}; entry["purse_floor"] = nf
        entry["purse_seen"] = sorted(seen)
    return changed

def _ensure_bal(conn, st, tid, *, now_day=None, actual_d=None, sync_purse=True):
    tid_s, day, entry = str(tid), (int(now_day) if now_day is not None else _today_ord(conn)), st["book_bal"].get(str(tid))
    if not isinstance(entry, dict):
        actual = actual_title_gold(conn, tid_s) if actual_d is None else max(0, int(actual_d))
        entry = {"bal_d": actual, "reconciled_day": day, "shortfall_known_d": 0, "shortfall_day": 0,
                 "shortfall_note": "", "concealed_d": 0, "purse_floor": 0, "purse_seen": []}
        _sync_purse(conn, tid_s, entry, day, seed_only=True); st["book_bal"][tid_s] = entry; return entry, True
    return entry, (_sync_purse(conn, tid_s, entry, day) if sync_purse else False)

def book_balance_of(conn, tid, *, now_day=None, actual_d=None):
    st = load_state(conn); entry, changed = _ensure_bal(conn, st, tid, now_day=now_day, actual_d=actual_d)
    if changed: save_state(conn, st)
    return _pub(entry)

def record_known_delta(conn, tid, delta_d, *, day_ord=None, pre_actual_d=None):
    delta, st, tid_s = int(delta_d or 0), load_state(conn), str(tid)
    if tid_s not in st["book_bal"]:
        entry, _ = _ensure_bal(conn, st, tid_s, now_day=day_ord, actual_d=(int(pre_actual_d) if pre_actual_d is not None else None), sync_purse=False)
        if pre_actual_d is not None: entry["bal_d"] = max(0, int(entry["bal_d"]) + delta)
    else:
        entry, _ = _ensure_bal(conn, st, tid_s, now_day=day_ord, sync_purse=True)
        if delta: entry["bal_d"] = max(0, int(entry["bal_d"]) + delta)
    save_state(conn, st); return _pub(entry)

def sync_counted_chest(conn, tid, actual_d, *, day_ord=None):
    day, actual, st = (int(day_ord) if day_ord is not None else _today_ord(conn)), max(0, int(actual_d)), load_state(conn)
    entry, changed = _ensure_bal(conn, st, tid, now_day=day, actual_d=actual, sync_purse=False)
    prev_seen, prev_fl = list(entry.get("purse_seen") or ()), int(entry.get("purse_floor") or 0)
    _sync_purse(conn, str(tid), entry, day, seed_only=True)
    if (int(entry["bal_d"]) != actual or int(entry.get("reconciled_day") or 0) != day
            or int(entry.get("concealed_d") or 0) or entry["purse_seen"] != prev_seen or entry["purse_floor"] != prev_fl):
        entry["bal_d"], entry["reconciled_day"], entry["concealed_d"] = actual, day, 0; changed = True
    if changed: save_state(conn, st)
    return _pub(entry)

def note_shortfall_discovered(conn, tid, actual_d, book_d, day_ord=None, *, source="chest_count", send_word_flag=None, bearer_cid=""):
    tid_s, actual, book = str(tid), max(0, int(actual_d)), max(0, int(book_d))
    shortfall, day, tname = max(0, book - actual), (int(day_ord) if day_ord is not None else _today_ord(conn)), tc._name_of(conn, tid_s)
    notes = {"bounced_bill": f"A payment from {tname} bounced: {fm.fmt_lsd(actual)} in the chest against {fm.fmt_lsd(book)} on the books ({fm.fmt_lsd(shortfall)} short).",
             "monthly_count": f"Monthly count found the treasury chest of {tname} {fm.fmt_lsd(shortfall)} short of the books ({fm.fmt_lsd(actual)} against {fm.fmt_lsd(book)})."}
    note = notes.get(source) or f"Counted {fm.fmt_lsd(actual)} in the treasury chest of {tname} — {fm.fmt_lsd(shortfall)} short of the steward's books."
    st = load_state(conn); entry, _ = _ensure_bal(conn, st, tid_s, now_day=day, actual_d=actual, sync_purse=False)
    entry.update({"bal_d": actual, "reconciled_day": day, "shortfall_known_d": shortfall, "shortfall_day": day, "shortfall_note": note, "concealed_d": 0})
    _sync_purse(conn, tid_s, entry, day, seed_only=True)
    if shortfall > 0: record_discovery(conn, "chest_shortfall", tid_s, shortfall, note, day_ord=day, state=st)
    save_state(conn, st)
    case_ids, word_ev_id = [], None
    if shortfall > 0:
        try:
            from db import justice_engine as je
            for did, raw_tr in K._rows(conn, "MATCH (d:Deed) WHERE d.kind IN ['theft', 'embezzlement'] AND coalesce(d.punishment, '') = '' "
                                             "AND coalesce(d.absolved, false) = false AND coalesce(d.trail_data, '') CONTAINS $cid "
                                             "AND coalesce(d.trail_data, '') CONTAINS 'chest_short' RETURN d.id, d.trail_data ORDER BY d.id", {"cid": f"chest_{tid_s}"}):
                if K._blob(raw_tr).get("spec") != "chest_short": continue
                inq = je.open_inquiry(conn, did, investigator_cid=bearer_cid or "", opened_by=bearer_cid or "", minute=day * 1440 + 480)
                if (inq or {}).get("ok") and inq.get("case_id"): case_ids.append(inq["case_id"])
        except Exception: pass
        if (source in ("monthly_count", "bounced_bill")) if send_word_flag is None else bool(send_word_flag):
            try:
                from db import knights, word
                if knights.is_player_title(conn, tid_s):
                    pid = knights.player_id(conn); seat = word.seat_of(conn, pid) if pid else ""
                    fact = f"The treasury chest of {tname} is short of the books by {fm.fmt_lsd(shortfall)}: only {fm.fmt_lsd(actual)} lies in silver where the ledger shows {fm.fmt_lsd(book)}."
                    word_ev_id = word.send_word(conn, facts=[fact], subjects=([bearer_cid] if bearer_cid and bearer_cid != pid else []),
                                                origin_id=seat or "", scope=word.HOUSEHOLD, kind="chest_shortfall",
                                                bearer=bearer_cid or None, at_minute=day * 1440 + 480, case_ids=case_ids or None)
            except Exception as exc: print(f"[statecraft_books] shortfall word skipped: {exc}")
    return {"ok": True, "tid": tid_s, "actual_d": actual, "book_d_before": book, "book_d_after": actual,
            "shortfall_d": shortfall, "day": day, "source": source, "note": note, "case_ids": case_ids, "word_ev_id": word_ev_id}

def check_chest_spend(conn, tid, cost_d, *, day_ord=None):
    cost, actual = int(cost_d or 0), actual_title_gold(conn, tid)
    book_d = int(book_balance_of(conn, tid, now_day=day_ord, actual_d=actual)["bal_d"])
    if cost <= 0 or actual >= cost: return {"ok": True, "actual_d": actual, "book_d": book_d, "discovered": False}
    if actual < cost <= book_d:
        shortfall = book_d - actual
        disc = note_shortfall_discovered(conn, tid, actual, book_d, day_ord, source="bounced_bill", send_word_flag=True)
        msg = f"Your steward went to the chest for {fm.fmt_lsd(cost)} and found only {fm.fmt_lsd(actual)} — the books are {fm.fmt_lsd(shortfall)} short of the silver!"
        return {"ok": False, "reason": "chest_shortfall", "error": msg, "discovered": True, "actual_d": actual,
                "book_d_before": book_d, "book_d_after": actual, "shortfall_d": shortfall, "discovery": disc}
    return {"ok": False, "reason": "short_coin", "error": "the coffers do not hold it", "discovered": False, "actual_d": actual, "book_d": book_d, "shortfall_d": 0}

def monthly_chest_reconcile(conn, tid, day_ord, *, finance_state=None):
    from db import finance_audit as fa, finance_engine as fe, officer_missions as om
    tid_s, day, actual = str(tid), (int(day_ord) if day_ord is not None else _today_ord(conn)), actual_title_gold(conn, tid)
    book_d = int(book_balance_of(conn, tid_s, now_day=day, actual_d=actual)["bal_d"])
    if actual >= book_d:
        sync_counted_chest(conn, tid_s, actual, day_ord=day)
        return {"ok": True, "tid": tid_s, "shortfall_d": 0, "status": "balanced", "concealed": False, "actual_d": actual, "book_d_before": book_d, "book_d_after": actual}
    shortfall, lord_cid = book_d - actual, str(tc._holder(conn, tid_s) or "")
    fstate = finance_state if isinstance(finance_state, dict) else fe._load_state(conn)
    snap = (fstate.get("steward") or {}).get(tid_s) or {}
    stw_cid = str((om.seat_holder(conn, lord_cid, "steward") if lord_cid else "") or snap.get("cid") or "")
    if not stw_cid or stw_cid == lord_cid: is_honest, stw_cid = True, ""
    elif snap.get("cid") == stw_cid and snap.get("honest_cid") == stw_cid and "honest" in snap: is_honest = bool(snap["honest"])
    else: is_honest = bool(fa.honest_of(conn, stw_cid, fe.h01, lord_cid))
    if is_honest:
        disc = note_shortfall_discovered(conn, tid_s, actual, book_d, day, source="monthly_count", send_word_flag=True, bearer_cid=stw_cid)
        return {"ok": True, "tid": tid_s, "shortfall_d": shortfall, "status": "discovered", "concealed": False,
                "actual_d": actual, "book_d_before": book_d, "book_d_after": actual, "word_ev_id": disc.get("word_ev_id"), "note": disc.get("note")}
    st = load_state(conn); entry, _ = _ensure_bal(conn, st, tid_s, now_day=day, actual_d=actual, sync_purse=False)
    entry["concealed_d"] = shortfall; save_state(conn, st)
    return {"ok": True, "tid": tid_s, "shortfall_d": shortfall, "status": "concealed", "concealed": True,
            "concealed_d": shortfall, "actual_d": actual, "book_d_before": book_d, "book_d_after": book_d}

def reconcile_on_audit(conn, tid, day_ord=None):
    actual = actual_title_gold(conn, tid); bb = book_balance_of(conn, tid, now_day=day_ord, actual_d=actual)
    if actual < int(bb["bal_d"]): return note_shortfall_discovered(conn, tid, actual, int(bb["bal_d"]), day_ord, source="audit", send_word_flag=False)
    if bb.get("concealed_d"): sync_counted_chest(conn, tid, actual, day_ord=day_ord)
    return {"ok": True, "tid": str(tid), "actual_d": actual, "book_d_before": int(bb["bal_d"]), "book_d_after": actual, "shortfall_d": 0}
