"""
treasury_chest.py - the player's treasury has a CHEST, and the chest has KEYS (cases C2a).

Until now a title's coin was only `TitleNode.gold`; NPCs invented key-holders in play.
Now each player-held title with a seat keep owns one ItemNode (blob kind 'treasury_chest',
title_id, lock_epoch, offices) placed ITEM_AT a room of the seat keep, and one key ItemNode
per office named in `offices` (default steward + chancellor) carried by that office's
holder. The keys are ordinary keys (db/keys.py: mint_key / give / take, kind 'key'): door
(chest id, title id), issuer 'treasury' (NOT 'office': castle_keys.reconcile sweeps office keys
of doors no longer locked, and a chest is no door), so key_deeds' ring theft, giving, demand and
smith copying treat them like any door key.

THE CHEST'S LOCK EPOCH IS ITS OWN (`lock_epoch` on the chest blob, `rekey` bumps it). Its keys carry
room_id = the chest id (no room, so the room's door lock cannot touch them) and a `lock_epoch` cut
for the chest's epoch; changing the room's door lock must not kill treasury keys.

THE RECONCILER (the castle_keys pattern, not a hook at every office change): `reconcile`
hands each office-holder the key he lacks and takes back the key of one who no longer holds
the office (dismissed, dead). A key in another hand (stolen, given) is never taken here; only
OFFICE (issuer treasury) keys are managed, a smith-cut copy counts as a holder but is left alone.
A title the player no longer holds: `retire_lost` takes its office keys back and retires the chest.
ONE CHEST PER TITLE: a duke with several titles on one seat keep has a chest (named after its title)
and a key for each.

CHEST ROOM RULE: the seat keep's room whose role/plan key is steward_room, else treasury, else
muniment_room, else counting; else a room NAMED like counting / treasury / steward; else the solar;
else none (no chest).
"""
import json

from db import keys as K

ISSUER_TREASURY = "treasury"
CHEST_KIND = "treasury_chest"
DEFAULT_OFFICES = ("steward", "chancellor")
_ROOM_PREF = ("treasury", "counting", "steward_room", "muniment_room")
_NAME_PREF = ("counting", "treasury", "steward")
# the bonus values of the two coin containers: never a loose floor item (main.py's room-items query
# and the item-take refusal read this; both blobs also carry unsellable: True)
CONTAINER_BONUSES = ("chest", "strongbox")


def chest_id(title_id):
    return f"chest_{title_id}"


def _chest(conn, title_id):
    row = K._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": chest_id(title_id)})
    return K._blob(row[0]) if row else None


def _holder(conn, title_id):
    row = K._one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                       "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
                 {"t": title_id})
    return row[0] if row else None


def _name_of(conn, title_id):
    row = K._one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": title_id})
    return (row[0] if row and row[0] else "") or title_id


def _room_for(conn, fort_id):
    """The keep room the chest stands in (rule in the module docstring)."""
    by_role, names = {}, []
    for rid, name, raw in K._rows(
            conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..4]->(r:LocationNode) "
                  "WHERE r.type = 'Room' RETURN DISTINCT r.id, r.name, r.blob ORDER BY r.id",
            {"f": fort_id}):
        b = K._blob(raw)
        names.append((rid, (name or "").lower()))
        for tag in (b.get("room_role"), b.get("plan_key")):
            if tag:
                by_role.setdefault(str(tag), (rid, name or ""))
    for tag in _ROOM_PREF:
        if tag in by_role:
            return by_role[tag][0]
    for word in _NAME_PREF:
        for rid, nm in names:
            if word in nm:
                return rid
    return by_role["solar"][0] if "solar" in by_role else ""


def _canonical_title_id(conn, title_id):
    """Unified Realm Treasury: resolve any held title to its living ruler's top title."""
    if not title_id:
        return ""
    holder = _holder(conn, title_id)
    if not holder:
        return title_id
    from db import finance_engine as fe
    return fe.top_title_id(conn, holder) or title_id


def _retire_chest_item(conn, iid):
    for _h, kid, _b in _keys_of_chest(conn, iid):
        K.take(conn, kid)
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})
    K.forget_memos()


def ensure_chest(conn, title_id):
    """ONE seat treasury chest per ruler, on their top-ranked title: created once, kept in the
    same room after; any duplicate subordinate chest is retired. -> chest blob dict or None."""
    from db import knights
    canon = _canonical_title_id(conn, title_id)
    if not canon or not knights.is_player_title(conn, canon):
        return None
    if title_id and title_id != canon and _chest(conn, title_id) is not None:
        _retire_chest_item(conn, chest_id(title_id))
    chest = _chest(conn, canon)
    if chest is not None:
        chest["id"] = chest_id(canon)
        return chest
    holder = _holder(conn, canon)
    fort = knights.seat_fort_of(conn, canon, holder_cid=holder)
    room = _room_for(conn, fort) if fort else ""
    if not room:
        return None
    cid = chest_id(canon)
    # lock_epoch is the CHEST'S OWN (rekey bumps it). unsellable: a chest is never a loose floor
    # item or a trade good.
    blob = {"kind": CHEST_KIND, "title_id": canon, "lock_epoch": 0, "unsellable": True,
            "room_id": room, "fort_id": fort, "offices": list(DEFAULT_OFFICES)}
    # every STRING column non-null (Kuzu law #10); bonus 'chest' so key scans skip it
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: 0, bonus: 'chest', blob: $b})",
                 {"id": cid, "n": f"The treasury chest of {_name_of(conn, canon)}",
                  "b": json.dumps(blob)})
    conn.execute("MATCH (i:ItemNode {id: $i}), (r:LocationNode {id: $r}) "
                 "CREATE (i)-[:ITEM_AT]->(r)", {"i": cid, "r": room})
    blob["id"] = cid
    return blob


def _epoch(chest):
    try:
        return int((chest or {}).get("lock_epoch") or 0)
    except (TypeError, ValueError):
        return 0


def rekey(conn, title_id):
    """The chest's lock is changed: its OWN epoch goes up, every key cut for an older one opens
    nothing (the next reconcile re-cuts the office keys). -> the new epoch (None: no chest)."""
    chest = _chest(conn, title_id)
    if chest is None:
        return None
    chest["lock_epoch"] = _epoch(chest) + 1
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": chest_id(title_id), "b": json.dumps(chest)})
    K.forget_memos()
    return chest["lock_epoch"]


def _keys_of_chest(conn, cid):
    """The OFFICE keys (issuer treasury) of a chest: the only ones `reconcile` manages."""
    return [(h, kid, b) for h, kid, _n, b in K._all_keys(conn, needle=cid)
            if b.get("chest_id") == cid and b.get("issuer") == ISSUER_TREASURY]


def chest_key_holders(conn, title_id):
    """[cid] who CARRY a live key to this title's chest, sorted: office keys AND a smith-cut copy
    (matched by the key's door, as keys.holders_of_door does; stolen or given keys count too)."""
    cid = chest_id(title_id)
    chest = _chest(conn, title_id)
    if chest is None:
        return []
    door, epoch = K._door(cid, title_id), _epoch(chest)
    return sorted({h for h, _k, _n, b in K._all_keys(conn, needle=cid)
                   if b.get("door") == door and int(b.get("lock_epoch") or 0) == epoch})


def secret_copy(conn, title_id, holder_cid, now_min=None):
    """crime-flow H (the forge's opening theft, db/opening_crimes.py): a SECRET smith-cut copy of
    this chest's key in `holder_cid`'s hands, unless he already carries a live key to it. A real key
    (chest_key_holders counts it, so `means.holders` - the truth - names him) but no office key: issuer
    'cut' (key_deeds.ISSUER_CUT), never managed by `reconcile`, never in `office_holders` (the public
    custody a council or a questioning reads), and no `lord_cid` (no lord ordered it cut).
    -> the key id (his own live one, or the new copy), or None (no chest, no such soul)."""
    from db.key_deeds import ISSUER_CUT
    chest = _chest(conn, title_id)
    if chest is None or not holder_cid:
        return None
    cid = chest_id(title_id)
    door, epoch = K._door(cid, title_id), _epoch(chest)
    for h, kid, _n, b in K._all_keys(conn, needle=cid):
        if h == holder_cid and b.get("door") == door and int(b.get("lock_epoch") or 0) == epoch:
            return kid
    src = next((kid for _h, kid, b in _keys_of_chest(conn, cid)
                if int(b.get("lock_epoch") or 0) == epoch), None)
    return K.mint_key(conn, holder_cid, cid, title_id, room_id=cid,
                      label=f"Key to the treasury chest of {_name_of(conn, title_id)}",
                      issuer=ISSUER_CUT, lock_epoch=epoch, cut_from=src,
                      issued_min=int(now_min) if now_min is not None else None)


def reconcile(conn, title_id):
    """Hand each office-holder the chest key he lacks; take back the key of one who no longer holds
    the office (only OFFICE keys: a smith-cut copy is never managed here).
    -> {"minted": n, "taken": n} or {}."""
    title_id = _canonical_title_id(conn, title_id)
    chest = ensure_chest(conn, title_id)
    if not chest:
        return {}
    cid = chest["id"]
    room = chest.get("room_id") or ""
    epoch = _epoch(chest)
    ruler = _holder(conn, title_id)
    from db import officer_missions as om
    offices = {}                    # holder -> the office he holds (one seat_holder read per office)
    for office in chest.get("offices") or ():
        h = om.seat_holder(conn, ruler, office) if ruler else ""
        if h:
            offices.setdefault(h, office)
    want = set(offices)
    minted = taken = 0
    covered = set()
    for holder, kid, b in _keys_of_chest(conn, cid):
        oh = b.get("office_holder") or holder
        if int(b.get("lock_epoch") or 0) != epoch:
            if holder == oh and K.take(conn, kid):      # a dead key, from its own holder only
                taken += 1
        elif oh in want and oh not in covered:
            covered.add(oh)                             # his key, wherever it now is
        elif holder == oh and K.take(conn, kid):        # no longer his office: handed over
            taken += 1
        # else: a stolen / given key stays where it is
    label = f"Key to the treasury chest of {_name_of(conn, title_id)}"
    for h in sorted(want - covered):
        # room_id = the chest: the room's door lock is not this lock (lock_epoch passed to override)
        if K.mint_key(conn, h, cid, title_id, room_id=cid, label=label,
                      issuer=ISSUER_TREASURY, office=offices.get(h, ""), office_holder=h,
                      chest_id=cid, title_id=title_id, fort_id=chest.get("fort_id") or "",
                      seat_room=room, lock_epoch=epoch):
            minted += 1
    if minted or taken:
        K.forget_memos()
        return {"minted": minted, "taken": taken}
    return {}


def retire_lost(conn):
    """Retire chests of titles the player no longer holds AND any duplicate subordinate chests
    (unified Realm Treasury: one seat chest per ruler on their top title). -> chests retired."""
    from db import finance_engine as fe, knights
    pid = knights.player_id(conn)
    top_tid = fe.top_title_id(conn, pid, is_player=True) if pid else ""
    n = 0
    for iid, raw in K._rows(conn, "MATCH (i:ItemNode) WHERE i.bonus = 'chest' RETURN i.id, i.blob "
                                  "ORDER BY i.id"):
        b = K._blob(raw)
        tid = b.get("title_id")
        if b.get("kind") != CHEST_KIND or not tid:
            continue
        if knights.is_player_title(conn, tid) and (not top_tid or tid == top_tid):
            continue
        _retire_chest_item(conn, iid)
        n += 1
    return n


def set_chest_keys(conn, title_id, offices):
    """The lord names which offices carry a key (e.g. ['steward']); the keys
    are reconciled at once. -> the reconcile result ({} when nothing changed)."""
    title_id = _canonical_title_id(conn, title_id)
    chest = ensure_chest(conn, title_id)
    if not chest:
        return {}
    cid = chest.pop("id")
    chest["offices"] = [str(o).strip().lower() for o in offices if str(o).strip()]
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": cid, "b": json.dumps(chest)})
    return reconcile(conn, title_id)


def reconcile_ruler(conn, ruler_cid):
    """After an office or title changes hands: retire any duplicate/lost chests and reconcile
    the single Realm Treasury chest on the ruler's top title."""
    if not ruler_cid:
        return {}
    try:
        retire_lost(conn)
    except Exception as exc:
        print(f"[treasury-chest] retire skipped: {exc}")
    from db import finance_engine as fe
    top_tid = fe.top_title_id(conn, ruler_cid)
    if not top_tid:
        return {}
    try:
        r = reconcile(conn, top_tid)
        return {top_tid: r} if r else {}
    except Exception as exc:
        print(f"[treasury-chest] {top_tid} skipped: {exc}")
        return {}


def reconcile_all(conn):
    """The daily pass: every title the player holds; chests of titles he lost are retired first."""
    from db import knights
    try:
        retire_lost(conn)
    except Exception as exc:
        print(f"[treasury-chest] retire skipped: {exc}")
    pid = knights.player_id(conn)
    return reconcile_ruler(conn, pid) if pid else {}


_TREASURY_ROLE_FALLBACK = ("treasury", "counting", "steward_room", "undercroft", "solar", "lord_chamber")
_TREASURY_NAME_FALLBACK = (("treasury",), ("counting", "exchequer"), ("steward",), ("undercroft", "vault"), ("solar", "lord's chamber"))


def _fort_rooms(conn, fort_id):
    seen, out = set(), []
    for hops in ("", "-[:CONTAINS]->(:LocationNode)", "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)"):
        q = f"MATCH (f:LocationNode {{id: $f}}){hops}-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id"
        for rid, rname, raw in K._rows(conn, q, {"f": fort_id}):
            if rid and rid not in seen:
                seen.add(rid); out.append((str(rid), str(rname or ""), K._blob(raw)))
    return out


def _pick_treasury_room(rooms):
    by_role = {}
    for rid, rname, b in rooms:
        for tag in (b.get("room_role"), b.get("plan_key"), b.get("kind")):
            if tag: by_role.setdefault(str(tag), (rid, rname or str(tag)))
    for role in _TREASURY_ROLE_FALLBACK:
        if role in by_role: return by_role[role]
    for words in _TREASURY_NAME_FALLBACK:
        for rid, rname, _b in rooms:
            if any(w in rname.lower() for w in words): return rid, rname
    return (rooms[0][0], rooms[0][1]) if rooms else ("", "")


def treasury_room_for_title(conn, pid, title_id) -> dict:
    from db import castle_plan, finance_engine as fe, knights
    if pid and title_id and _holder(conn, title_id) == pid:
        title_id = fe.top_title_id(conn, pid, is_player=True) or title_id
    fort_id = str(fe._seat_fort(conn, title_id) or "")
    if not fort_id and title_id:
        fort_id = str(knights.seat_fort_of(conn, title_id, holder_cid=pid) or "")
    if not fort_id:
        return {"room_id": "", "room_name": "", "fort_id": "", "fort_name": "", "player_here": False}
    frow = K._one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name ORDER BY l.id LIMIT 1", {"id": fort_id})
    fort_name = str((frow[0] if frow and frow[0] else "") or fort_id)
    room_id, room_name = _pick_treasury_room(_fort_rooms(conn, fort_id))
    if not room_name:
        prooms = [("", str(r.get("name") or ""), {"kind": r.get("kind"), "plan_key": r.get("key")})
                  for r in ((castle_plan.load_cached_plan(fort_id) or {}).get("rooms") or ())]
        room_name = _pick_treasury_room(prooms)[1] or "Treasury"
    prow = K._one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": str(pid or "")}) if pid else None
    ploc = str(prow[0]) if prow and prow[0] else ""
    here = bool((room_id and ploc == room_id) or (not room_id and ploc == fort_id))
    return {"room_id": room_id, "room_name": room_name, "fort_id": fort_id, "fort_name": fort_name, "player_here": here}


def compare_and_count(conn, tid, pid, *, day_ord=None) -> dict:
    """Count the physical Treasury Chest coin against the Steward's non-live Book Balance."""
    from db import finance_model as fm, statecraft_books as sb
    actual = sb.actual_title_gold(conn, tid)
    book_before = int(sb.book_balance_of(conn, tid, now_day=day_ord, actual_d=actual)["bal_d"])
    shortfall = max(0, book_before - actual)
    if shortfall > 0:
        sb.note_shortfall_discovered(conn, tid, actual, book_before, day_ord,
                                     source="chest_count", send_word_flag=False)
        summary = (f"Counted {fm.fmt_lsd(actual)} — {fm.fmt_lsd(shortfall)} short of the "
                   f"Steward's books ({fm.fmt_lsd(book_before)})!")
        return {"ok": True, "title_id": str(tid), "actual_d": actual, "book_d_before": book_before,
                "book_d_after": actual, "shortfall_d": shortfall, "discovered_now": True, "summary": summary}
    sb.sync_counted_chest(conn, tid, actual, day_ord=day_ord)
    summary = f"Counted {fm.fmt_lsd(actual)} — tallies with the Steward's books."
    return {"ok": True, "title_id": str(tid), "actual_d": actual, "book_d_before": book_before,
            "book_d_after": actual, "shortfall_d": 0, "discovered_now": False, "summary": summary}


def room_treasury_info(conn, pid, room_id, *, count=False) -> dict:
    if not pid or not room_id: return {"ok": True, "has_treasury_chest": False}
    from db import finance_engine as fe
    ranked = fe.ranked_held_titles(conn, pid)
    if not ranked:
        return {"ok": True, "has_treasury_chest": False}
    tid, tname, _tier, tgold = ranked[0]
    tr = treasury_room_for_title(conn, pid, tid)
    placed_rm = str((_chest(conn, tid) or {}).get("room_id") or "")
    if (tr.get("room_id") and tr["room_id"] == str(room_id)) or (placed_rm and placed_rm == str(room_id)):
        prow = K._one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.gold, 0) ORDER BY c.id LIMIT 1", {"p": pid})
        total_gold = sum(int(r[3]) for r in ranked)
        here = bool(tr.get("player_here"))
        if not here and placed_rm == str(room_id):
            lrow = K._one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": str(pid)})
            here = bool(lrow and str(lrow[0]) == str(room_id))
        out = {"ok": True, "has_treasury_chest": True, "title_id": tid, "title_name": tname, "fort_name": tr["fort_name"],
               "room_id": str(room_id), "room_name": tr["room_name"] or "Treasury", "player_here": here,
               "purse_d": int(prow[0]) if prow else 0, "treasury_d": int(total_gold), "realm_treasury": True}
        if count and here:
            out["chest_count"] = compare_and_count(conn, tid, pid)
        return out
    return {"ok": True, "has_treasury_chest": False}
