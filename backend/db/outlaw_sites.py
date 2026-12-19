"""Fog-gated, finite-population Bandit Hideout & Smuggler's Cove (Epic 3 W1A).

Mutable state lives ONLY in `GameState.outlaw_sites` (Kuzu Laws #4/#10/#13; never Structure.blob).
Zero magic spawning and zero coin minting/burning: living outlaws sit via `LOCATED_IN`, stashed
loot lives as physical `ItemNode`s via `room_items` (or pending stash until rooms materialise),
and every coin transfer runs via `purse.transfer`.
"""
import datetime, json, zlib
from db import ages, deeds, econ_catalog as ec, location_chain, outfit_store
from db import purse, room_items, sites, virtues, wardrobe, workplace

SECRET_POI_KINDS = frozenset({"Bandit Hideout", "Smuggler's Cove"})
HIGH_BANDITRY_SEED, TRUCE_DAYS, _PENDING_CAP, _WITNESS_CAP = 25, 30, 24, 12
_HUMBLE_ROLES = frozenset({"Resident", "Servant", "Labourer", "Peasant", "Farmer", "Hand", "Apprentice"})
_CREW_ROOMS = {"Bandit Hideout": ("den", "lookout"), "Smuggler's Cove": ("cave landing", "landing", "smugglers' store", "store")}
_STASH_ROOMS = {"Bandit Hideout": ("den", "store"), "Smuggler's Cove": ("hidden chamber", "chamber", "smugglers' store", "store")}
_rows, _jloads = workplace._rows, lambda raw: raw if isinstance(raw, dict) else workplace._blob(raw)
_one = lambda conn, q, p=None: r[0] if (r := _rows(conn, q, p)) else None
_crc = lambda key: f"{zlib.crc32(str(key).encode('utf-8')) & 0xFFFFFFFF:08x}"

def _today_ord(conn, day_ord=0) -> int:
    if int(day_ord or 0) > 0: return int(day_ord)
    r = _one(conn, "MATCH (g:GameState) RETURN g.current_date") if conn is not None else None
    d = r[0] if r and r[0] else datetime.date(1066, 1, 1)
    return int(d.date().toordinal() if hasattr(d, "date") else d.toordinal())
def _has_col(conn, create: bool = False) -> bool:
    if conn is None: return False
    if conn.__dict__.get("_sov_ddl_outlaw_sites"): return True
    try:
        if "outlaw_sites" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            if not create: return False
            conn.execute("ALTER TABLE GameState ADD outlaw_sites STRING DEFAULT ''")
        conn.__dict__["_sov_ddl_outlaw_sites"] = True; return True
    except Exception as exc:
        if create: print(f"[outlaw_sites] configure skipped: {exc}")
        return False
def configure(conn) -> None: _has_col(conn, create=True)
def load_state(conn) -> dict:
    if not _has_col(conn, create=False): return {"sites": {}}
    st = _jloads(r[0]) if (r := _one(conn, "MATCH (g:GameState) RETURN coalesce(g.outlaw_sites, '')")) else {}
    return st if isinstance(st.get("sites"), dict) else {**st, "sites": {}}
def save_state(conn, data: dict) -> None:
    if conn is None: return
    configure(conn)
    conn.execute("MATCH (g:GameState) SET g.outlaw_sites = $s",
                 {"s": json.dumps(data if isinstance(data, dict) else {"sites": {}}, separators=(",", ":"))})
def _site_rec(st: dict, sid: str, kind: str = "", county_id: str = "") -> dict:
    rec = st.setdefault("sites", {}).setdefault(str(sid), {})
    if kind: rec["kind"] = kind
    if county_id: rec["county_id"] = county_id
    rec.setdefault("cleared_day", 0); rec.setdefault("seeded_day", 0)
    if not isinstance(rec.get("truces"), dict): rec["truces"] = {}
    if not isinstance(rec.get("pending_stash"), list): rec["pending_stash"] = []
    return rec
def _site_meta(conn, sid: str) -> dict | None:
    s_id = str(sid or "").strip()
    if conn is None or not s_id or s_id.endswith("_scene"): return None
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.blob", {"id": s_id})
    if not row or row[1] != "Structure": return None
    name, blob = str(row[0] or ""), _jloads(row[2]); kind = sites._secret_poi_kind(name, blob)
    return {"id": s_id, "name": name, "kind": kind, "blob": blob, "county_id": location_chain.county_of_location(conn, s_id) or ""} if kind in SECRET_POI_KINDS else None
def _invalidate_sea(conn, kind: str) -> None:
    if kind == "Smuggler's Cove":
        try:
            from db import sea_lanes
            sea_lanes.invalidate(conn)
        except Exception: pass
def _move_loc(conn, cid: str, dest: str, *, clear_sleep: bool = False) -> None:
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    if clear_sleep: conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
    if dest: conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": dest})
def _set_owner(conn, cid: str, iid: str) -> None:
    conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": iid})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": cid, "i": iid})

def secret_pois_in_county(conn, county_id: str, kind_filter=None) -> list[dict]:
    """Fixed-hop lookup of Bandit Hideout / Smuggler's Cove Structures in `county_id`."""
    cid = str(county_id or "").strip()
    if conn is None or not cid: return []
    want = ({kind_filter} if isinstance(kind_filter, str) else set(kind_filter)) if kind_filter else SECRET_POI_KINDS
    seen, out = set(), []
    for q in (
        "MATCH (c:LocationNode {id: $cid, type: 'County'})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) RETURN s.id, s.name, s.blob ORDER BY s.id",
        "MATCH (c:LocationNode {id: $cid, type: 'County'})-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) RETURN s.id, s.name, s.blob ORDER BY s.id",
    ):
        for sid, sname, raw in _rows(conn, q, {"cid": cid}):
            s_id = str(sid or "")
            if s_id and s_id not in seen and not s_id.endswith("_scene") and (kind := sites._secret_poi_kind(sname, _jloads(raw))) in want:
                seen.add(s_id); out.append({"id": s_id, "name": str(sname or ""), "kind": kind, "county_id": cid})
    return sorted(out, key=lambda x: x["id"])

def find_hideout_for_county(conn, county_id: str = "") -> str:
    """Return a county Bandit Hideout id (fixed-hop), else deterministic global fallback, else ''."""
    if conn is None: return ""
    if county_id and (hits := secret_pois_in_county(conn, county_id, kind_filter="Bandit Hideout")): return hits[0]["id"]
    for sid, sname, raw in _rows(conn, "MATCH (s:LocationNode {type: 'Structure'}) WHERE coalesce(s.name, '') CONTAINS 'Hideout' OR coalesce(s.blob, '') CONTAINS 'Bandit Hideout' RETURN s.id, s.name, s.blob ORDER BY s.id"):
        if (s_id := str(sid or "")) and not s_id.endswith("_scene") and sites._secret_poi_kind(sname, _jloads(raw)) == "Bandit Hideout": return s_id
    return ""

def _interior_rooms(conn, sid: str) -> list[dict]:
    return [{"id": str(rid), "name": str(rname or ""), "blob": b}
            for rid, rname, raw in _rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id", {"s": str(sid)})
            if rid and not str(rid).endswith("_wild") and str((b := _jloads(raw)).get("room_role") or "").lower() != "wild"]
def _pick_room(conn, sid: str, kind: str, table: dict) -> str:
    rooms = _interior_rooms(conn, sid)
    for needle in (table.get(kind) or ()) if rooms else ():
        for rm in rooms:
            if needle in rm["name"].lower() or needle in rm["id"].lower(): return rm["id"]
    return rooms[0]["id"] if rooms else ""
def _char_loc(conn, cid: str, locations=None) -> str:
    if isinstance(locations, dict) and locations.get(cid): return str(locations[cid])
    try:
        from db import merchant_travel as mt
        if (locs := mt._live_locations()) and locs.get(cid): return str(locs[cid])
    except Exception: pass
    r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(cid)})
    return str(r[0] or "") if r else ""
def _is_at_site(conn, cid: str, sid: str, locations=None) -> bool:
    cur = _char_loc(conn, str(cid), locations=locations) if (cid and sid) else ""
    return bool(cur and (cur == str(sid) or str(sid) in {n for n, _ in location_chain._chain(conn, cur)}))
def _prisoner_ids(conn) -> set:
    try:
        if any("PRISONER_OF" in [str(x) for x in r] for r in _rows(conn, "CALL show_tables() RETURN *")):
            return {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN DISTINCT c.id")}
    except Exception: pass
    return set()

def outlaws_at(conn, sid: str) -> list[dict]:
    """Living non-Player, non-prisoner Character nodes inside `sid` or its rooms (fixed-hop)."""
    s_id = str(sid or "").strip()
    if conn is None or not s_id: return []
    prisoners, found = _prisoner_ids(conn), {}
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles RETURN c.id, c.name, coalesce(c.gold, 0), c.roles, s.id ORDER BY c.id",
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE r.type = 'Room' AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles RETURN c.id, c.name, coalesce(c.gold, 0), c.roles, r.id ORDER BY c.id",
    ):
        for cid, cname, gold, roles, loc_id in _rows(conn, q, {"s": s_id}):
            if (c_id := str(cid or "")) and c_id not in found and c_id not in prisoners:
                rlist = [str(x) for x in (roles or []) if x]
                found[c_id] = {"id": c_id, "cid": c_id, "name": str(cname or c_id), "gold": int(gold or 0), "roles": rlist, "role": rlist[0] if rlist else "Outlaw", "room_id": str(loc_id or s_id)}
    return [found[k] for k in sorted(found)]

def relocate_outlaw_to_hideout(conn, cid: str, hideout_sid: str) -> str:
    """Move living outlaw `cid` into `hideout_sid`'s preferred room (or `hideout_sid`) and clear `cleared`."""
    c_id, s_id = str(cid or "").strip(), str(hideout_sid or "").strip()
    if conn is None or not c_id or not s_id: return ""
    meta = _site_meta(conn, s_id); kind = meta["kind"] if meta else "Bandit Hideout"
    dest = _pick_room(conn, s_id, kind, _CREW_ROOMS) or s_id
    _move_loc(conn, c_id, dest, clear_sleep=True)
    st = load_state(conn); rec = _site_rec(st, s_id, kind=kind, county_id=(meta["county_id"] if meta else ""))
    if rec.get("cleared_day"): rec["cleared_day"] = 0; save_state(conn, st); _invalidate_sea(conn, kind)
    return dest

def seed_living_outlaws_if_unseeded(conn, county_id: str, sid: str, day_ord: int = 0) -> list[str]:
    """Draw 1-2 EXISTING living outlawed/destitute unlanded souls from `county_id` (zero spawning)."""
    meta = _site_meta(conn, sid); cid = str(county_id or (meta["county_id"] if meta else "")).strip()
    if not meta or not cid: return []
    st, s_id, kind, d_ord = load_state(conn), meta["id"], meta["kind"], _today_ord(conn, day_ord)
    rec = _site_rec(st, s_id, kind=kind, county_id=cid)
    if rec.get("seeded_day") or rec.get("cleared_day") or outlaws_at(conn, s_id): return []
    from db import finance_roads as fr
    c_row = _one(conn, "MATCH (c:LocationNode {id: $cid}) RETURN c.blob", {"cid": cid})
    has_piracy = kind == "Smuggler's Cove" and bool(_one(conn, "MATCH (c:LocationNode {id: $cid})-[:BORDERS]-(s:LocationNode {type: 'Sea'}) RETURN s.id ORDER BY s.id LIMIT 1", {"cid": cid}))
    if fr.banditry_of(_jloads(c_row[0]) if c_row else {}) < HIGH_BANDITRY_SEED and not has_piracy: return []
    today = datetime.date.fromordinal(d_ord if d_ord >= 300000 else _today_ord(conn, 0))
    ch_cols = {r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *")}
    e_out = "coalesce(ch.outlawed, false)" if "outlawed" in ch_cols else "false"
    e_gaol = "coalesce(ch.gaoled_until_day, 0)" if "gaoled_until_day" in ch_cols else "0"
    e_coun = "coalesce(ch.council_of, '')" if "council_of" in ch_cols else "''"
    tail = f" WHERE coalesce(ch.is_dead, false) = false RETURN ch.id, ch.dob, coalesce(ch.gold, 0), coalesce(ch.is_noble, false), ch.roles, {e_out}, {e_gaol}, {e_coun} ORDER BY ch.id"
    prisoners, titled = _prisoner_ids(conn), {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT c.id")}
    clergy = {"Priest", "Bishop", "Abbot", "Chaplain", "Monk", "Nun", "Hermit"}
    try:
        from db import religion_catalog as rc
        clergy |= set(rc.all_clergy_titles())
    except Exception: pass
    cands = {}
    for hops in (3, 2, 1, 0):
        pat = "MATCH (c:LocationNode {id: $cid})" + "-[:CONTAINS]->(:LocationNode)" * hops + "<-[:LOCATED_IN]-(ch:Character)"
        for r in _rows(conn, pat + tail, {"cid": cid}):
            ch_id = str(r[0] or "")
            if not ch_id or ch_id in cands or ch_id in prisoners or ch_id in titled or bool(r[3]) or int(r[6] or 0) > d_ord or str(r[7] or ""): continue
            rset = {str(x) for x in (r[4] or []) if x}
            if "Player" in rset or "Household Knight" in rset or (rset & clergy): continue
            d0 = (r[1].date() if hasattr(r[1], "date") else r[1]) if r[1] else None
            if ages.is_minor(max(0, today.year - d0.year - ((today.month, today.day) < (d0.month, d0.day))) if d0 else 25): continue
            outl, gold = bool(r[5]), int(r[2] or 0)
            if outl or (gold <= 15 and (not rset or rset <= _HUMBLE_ROLES)): cands[ch_id] = (0 if outl else 1, gold, ch_id)
    if not cands: return []
    try: wed = {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:MARRIED_TO]-(s:Character) WHERE c.id IN $ids AND coalesce(s.is_dead, false) = false RETURN DISTINCT c.id", {"ids": sorted(cands)})}
    except Exception: wed = set()
    wp_map = workplace.bulk_workplaces(conn, sorted(cands)) if workplace.has_table(conn) else {}
    picked = [k for _, _, k in sorted(v for k, v in cands.items() if k not in wed and (v[0] == 0 or not wp_map.get(k)))][:2]
    if not picked: return []
    for ch_id in picked: relocate_outlaw_to_hideout(conn, ch_id, s_id)
    st2 = load_state(conn); _site_rec(st2, s_id, kind=kind, county_id=cid)["seeded_day"] = d_ord; save_state(conn, st2)
    return picked

def is_cove_active(conn, sid: str) -> bool:
    if conn is None or not (s_id := str(sid or "").strip()) or not _has_col(conn, create=False): return True
    rec = (load_state(conn).get("sites") or {}).get(s_id)
    return True if (not isinstance(rec, dict) or not int(rec.get("cleared_day") or 0)) else bool(outlaws_at(conn, s_id))
def has_cleared_hideout(conn, county_id: str) -> bool:
    if conn is None or not (cid := str(county_id or "").strip()) or not _has_col(conn, create=False): return False
    return any(isinstance(r, dict) and r.get("county_id") == cid and r.get("kind") == "Bandit Hideout" and int(r.get("cleared_day") or 0) > 0 and not outlaws_at(conn, sid)
               for sid, r in (load_state(conn).get("sites") or {}).items())
def _create_stash_item(conn, iid: str, name: str, val_d: int, blob: dict, room_id: str, day_ord: int) -> None:
    if _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.id", {"id": str(iid)}) is None:
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})", {"id": str(iid), "n": str(name), "v": int(val_d), "b": json.dumps(blob)})
    if room_id: room_items.place_item(conn, str(iid), room_id, spot="floor", by_cid="", now_min=int(day_ord or 0) * 1440)
def materialize_pending_stash(conn, sid: str) -> list[str]:
    meta = _site_meta(conn, sid)
    if not meta or not _has_col(conn, create=False) or not (room_id := _pick_room(conn, meta["id"], meta["kind"], _STASH_ROOMS)): return []
    st, mid = load_state(conn), meta["id"]; rec = (st.get("sites") or {}).get(mid)
    pending = list(rec.get("pending_stash") or []) if isinstance(rec, dict) else []
    if not pending: return []
    made = []
    for ent in pending:
        iid = str(ent.get("id") or f"loot_{_crc(f'{mid}|{ent}')}")
        _create_stash_item(conn, iid, str(ent.get("name") or "Stolen goods"), int(ent.get("value_d") or 1),
                           {"kind": "outlaw_stash", "source": str(ent.get("source") or "robbery"), "good": str(ent.get("good") or "grain_sack"),
                            "qty": float(ent.get("qty") or 1), "site_id": mid, "county_id": meta["county_id"], "stashed_day": int(ent.get("day") or 0),
                            "owner": "", "kept": room_id, "carrier": None}, room_id, int(ent.get("day") or 0))
        made.append(iid)
    rec["pending_stash"] = []; save_state(conn, st); return made

def _stash_cargo(conn, county_id: str, kind: str, good: str, qty, day_ord: int, source: str, target_sid=None) -> dict:
    qty_f = round(float(qty or 0), 2)
    if conn is None or qty_f <= 0: return {"ok": False, "reason": "bad_qty"}
    sid = str(target_sid or "").strip()
    meta = _site_meta(conn, sid) if sid else (_site_meta(conn, hits[0]["id"]) if (hits := secret_pois_in_county(conn, str(county_id or ""), kind_filter=kind)) else None)
    if not meta or meta["kind"] != kind: return {"ok": False, "reason": "no_site"}
    sid, d_ord, spec = meta["id"], _today_ord(conn, day_ord), ec.GOODS.get(str(good or ""))
    g_label, unit_d = (spec[0], int(spec[1])) if spec else (str(good or "goods").replace("_", " "), 12)
    val_d, q_txt = max(1, int(round(unit_d * max(0.25, qty_f)))), (str(int(round(qty_f))) if abs(qty_f - round(qty_f)) < 1e-6 else f"{qty_f:.1f}")
    name = f"{'Contraband' if source == 'contraband' else 'Stolen'} {g_label} ({q_txt})"
    room_id, st = _pick_room(conn, sid, kind, _STASH_ROOMS), load_state(conn)
    rec = _site_rec(st, sid, kind=kind, county_id=(meta["county_id"] or str(county_id or "")))
    seq = len(rec["pending_stash"]) + len(_placed_stash_items(conn, sid))
    iid = f"loot_{_crc(f'{sid}|{good}|{d_ord}|{seq}|{source}')}"
    if room_id:
        _create_stash_item(conn, iid, name, val_d, {"kind": "outlaw_stash", "source": source, "good": str(good), "qty": qty_f,
                           "site_id": sid, "county_id": rec["county_id"], "stashed_day": d_ord, "owner": "", "kept": room_id, "carrier": None}, room_id, d_ord)
        return {"ok": True, "site_id": sid, "room_id": room_id, "item_id": iid, "materialized": True, "good": str(good), "qty": qty_f, "value_d": val_d}
    rec["pending_stash"] = (rec["pending_stash"] + [{"id": iid, "name": name, "good": str(good), "qty": qty_f, "value_d": val_d, "day": d_ord, "source": source}])[-_PENDING_CAP:]
    save_state(conn, st)
    return {"ok": True, "site_id": sid, "room_id": "", "item_id": iid, "materialized": False, "good": str(good), "qty": qty_f, "value_d": val_d}
def stash_robbed_goods(conn, county_id: str, good: str, qty, day_ord: int = 0) -> dict: return _stash_cargo(conn, county_id, "Bandit Hideout", good, qty, day_ord, "robbery")
def stash_contraband(conn, county_id: str, good: str, qty, day_ord: int = 0, cove_sid=None) -> dict: return _stash_cargo(conn, county_id, "Smuggler's Cove", good, qty, day_ord, "contraband", target_sid=cove_sid)
def _placed_stash_items(conn, sid: str) -> list[dict]:
    rooms = {r["id"] for r in _interior_rooms(conn, sid)}
    if not rooms or not outfit_store.has_column(conn, "ItemNode", "blob"): return []
    out = []
    for iid, iname, val, raw, owner in _rows(
        conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') CONTAINS '\"outlaw_stash\"' AND coalesce(i.blob, '') CONTAINS $s "
              "OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.id, i.name, coalesce(i.value, 0), i.blob, o.id ORDER BY i.id", {"s": str(sid)}):
        b = wardrobe._parse_blob(raw) or {}; pl = b.get("placed") if isinstance(b.get("placed"), dict) else {}
        if not owner and b.get("site_id") == str(sid) and str(pl.get("room") or "") in rooms:
            out.append({"id": str(iid), "item_id": str(iid), "name": str(iname or ""), "good": str(b.get("good") or ""), "qty": float(b.get("qty") or 1),
                        "value_d": int(val or 0), "price_d": int(val or 0), "source": str(b.get("source") or "robbery"), "room_id": str(pl.get("room") or ""), "materialized": True})
    return out
def _room_locked(conn, rid: str) -> bool:
    return bool(rid and _one(conn, "MATCH (:LocationNode)-[e:CONNECTS_TO]->(r:LocationNode {id: $r}) WHERE coalesce(e.locked, false) = true RETURN r.id ORDER BY r.id LIMIT 1", {"r": str(rid)}))
def _stash_items_at(conn, sid: str, *, materialize: bool = False) -> list[dict]:
    if materialize: materialize_pending_stash(conn, sid)
    items = _placed_stash_items(conn, sid)
    if _has_col(conn, create=False):
        items.extend({"id": str(e.get("id") or ""), "item_id": str(e.get("id") or ""), "name": str(e.get("name") or ""), "good": str(e.get("good") or ""), "qty": float(e.get("qty") or 1),
                      "value_d": int(e.get("value_d") or 0), "price_d": int(e.get("value_d") or 0), "source": str(e.get("source") or "robbery"), "room_id": "", "materialized": False}
                     for e in (((load_state(conn).get("sites") or {}).get(str(sid)) or {}).get("pending_stash") or ()))
    return items
def _witnesses_at(conn, actor_cid: str, sid: str, locations=None, exclude=()) -> list[str]:
    targets, excl = {str(sid)} | {r["id"] for r in _interior_rooms(conn, sid)}, {str(actor_cid)} | {str(x) for x in (exclude or ()) if x}
    wits = {str(c) for c, lid in (locations or {}).items() if c and str(c) not in excl and str(lid) in targets} if isinstance(locations, dict) else set()
    wits.update(o["id"] for o in outlaws_at(conn, sid) if o["id"] not in excl)
    return sorted(wits)[:_WITNESS_CAP]
def _record_deed(conn, kind: str, actor_cid: str, victim_cid: str, sid: str, county_id: str, day_ord: int, facts: list, witnesses: list, tag: str) -> str:
    minute = max(1, int(day_ord)) * 1440 + 720
    did = deeds.record(conn, kind, str(actor_cid), victim_id=str(victim_cid or ""), place_id=str(sid), county_id=str(county_id or ""),
                       minute=minute, facts=facts, origin="outlaw_site", deed_id=f"deed_{kind}_{_crc(tag)}") or ""
    shows, betrays = virtues.DEED_VIRTUES.get(kind, ((), ()))
    for w in sorted({str(x) for x in witnesses if x and str(x) != str(actor_cid)}):
        if did: deeds.learn(conn, w, did, "saw", minute, feel=False, queue=False)
        virtues.judge(conn, w, str(actor_cid), shows, betrays, virtues.W_FIRSTHAND, f"outlaw {kind}", deed_id=did, wronged=(w == str(victim_cid)))
    return did

def raid_and_clear(conn, pid: str, sid: str, day_ord: int = 0, *, locations=None, capture: bool = True, allow_remote: bool = False) -> dict:
    """Confront/disperse outlaws at `sid` (presence required unless dispatched), mark cleared, drop county banditry & sea piracy."""
    pid, meta = str(pid or ""), _site_meta(conn, sid)
    if not pid or not meta: return {"ok": False, "reason": "No outlaw camp stands here."}
    if not allow_remote and not _is_at_site(conn, pid, meta["id"], locations=locations): return {"ok": False, "reason": "You must stand at the site in person to raid it."}
    d_ord, s_id, kind, cid = _today_ord(conn, day_ord), meta["id"], meta["kind"], meta["county_id"]
    crew = outlaws_at(conn, s_id)
    if not crew and int(((load_state(conn).get("sites") or {}).get(s_id) or {}).get("cleared_day") or 0) > 0: return {"ok": False, "reason": "This camp already stands cleared."}
    materialize_pending_stash(conn, s_id); captured, dispersed, captor_top = [], [], ""
    if capture:
        try:
            from db import dungeon
            p_cur, tops = dungeon.player_tops(conn); captor_top = sorted(tops)[0] if (tops and p_cur == pid) else ""
        except Exception: pass
    flee_r = _one(conn, "MATCH (a:LocationNode {id: $c})-[:BORDERS]-(b:LocationNode {type: 'County'}) RETURN b.id ORDER BY b.id LIMIT 1", {"c": cid})
    flee_to, has_outl = (str(flee_r[0]) if flee_r and flee_r[0] else cid), ("outlawed" in {r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *")})
    for o in crew:
        ocid, took = o["id"], False
        if captor_top:
            try:
                from db import dungeon
                took = bool(dungeon.capture(conn, ocid, captor_top, d_ord, "outlaw_raid", locations=locations))
            except Exception: took = False
        if took: captured.append(ocid)
        else:
            if has_outl: conn.execute("MATCH (c:Character {id: $c}) SET c.outlawed = true, c.outlawed_day = $d", {"c": ocid, "d": d_ord})
            _move_loc(conn, ocid, flee_to); dispersed.append(ocid)
            if isinstance(locations, dict) and ocid in locations: locations[ocid] = flee_to or ""
    st = load_state(conn); rec = _site_rec(st, s_id, kind=kind, county_id=cid); rec["cleared_day"], rec["truces"] = d_ord, {}; save_state(conn, st)
    try:
        from db import finance_engine as fe, finance_roads as fr
        fst = fe._load_state(conn)
        if cid: fr.note_ambush_won(fst, cid)
        sites.learn(fst, pid, s_id, how="raid", day=d_ord); fe._save_state(conn, fst)
    except Exception as exc: print(f"[outlaw_sites] raid finance hook skipped: {exc}")
    _invalidate_sea(conn, kind)
    return {"ok": True, "site_id": s_id, "kind": kind, "county_id": cid, "cleared_day": d_ord, "captured": captured, "dispersed": dispersed, "stash_count": len(_stash_items_at(conn, s_id))}

def parley_bribe_or_extort(conn, pid: str, sid: str, mode: str, pence: int, day_ord: int = 0, *, locations=None, econ_st=None, witnesses=None, via_envoy: bool = False) -> dict:
    """Bribe for safe-passage truce or extort real coin from crew leader (zero minting; presence required)."""
    pid, meta, mode, amt = str(pid or ""), _site_meta(conn, sid), str(mode or "").strip().lower(), int(pence or 0)
    if not pid or not meta or mode not in ("bribe", "extort") or amt <= 0: return {"ok": False, "reason": "Invalid parley terms."}
    if not via_envoy and not _is_at_site(conn, pid, meta["id"], locations=locations): return {"ok": False, "reason": "You must stand at the site in person to parley."}
    d_ord, s_id, kind, cid = _today_ord(conn, day_ord), meta["id"], meta["kind"], meta["county_id"]
    crew = outlaws_at(conn, s_id); leader = max(crew, key=lambda o: (o["gold"], o["id"])) if crew else None
    if not crew or not leader: return {"ok": False, "reason": "No living outlaws stand here to parley with."}
    if mode == "bribe":
        dst = (purse.CHAR, leader["id"])
        if purse.balance(conn, (purse.CHAR, pid)) < amt: return {"ok": False, "reason": "Your purse cannot cover that bribe."}
        moved = purse.transfer(conn, (purse.CHAR, pid), dst, amt, f"Outlaw truce at {meta['name']}", partial=False, day_ord=d_ord, econ_st=econ_st)
        if moved < amt: return {"ok": False, "reason": "The bribe transfer could not be completed."}
        st = load_state(conn); _site_rec(st, s_id, kind=kind, county_id=cid)["truces"][pid] = d_ord + TRUCE_DAYS; save_state(conn, st)
        wits = list(witnesses) if witnesses is not None else _witnesses_at(conn, pid, s_id, locations, exclude={o["id"] for o in crew})
        did = _record_deed(conn, "bribery", pid, leader["id"] if leader else "", s_id, cid, d_ord, [f"site:{s_id}", f"pence:{moved}"], wits, f"bribe|{pid}|{s_id}|{d_ord}") if wits else ""
        return {"ok": True, "mode": "bribe", "site_id": s_id, "pence": moved, "truce_until": d_ord + TRUCE_DAYS, "leader_cid": leader["id"] if leader else "", "deed_id": did}
    st_e = load_state(conn)
    if int((((st_e.get("sites") or {}).get(s_id) or {}).get("extort_until") or {}).get(pid) or 0) > d_ord:
        return {"ok": False, "reason": "They have already paid their cut recently."}
    if not leader or (have := purse.balance(conn, (purse.CHAR, leader["id"]))) <= 0: return {"ok": False, "reason": "No outlaw leader here holds coin to extort."}
    moved = purse.transfer(conn, (purse.CHAR, leader["id"]), (purse.CHAR, pid), min(amt, have), f"Tribute extorted at {meta['name']}", partial=False, day_ord=d_ord)
    if moved <= 0: return {"ok": False, "reason": "No coin could be drawn from them."}
    _site_rec(st_e, s_id, kind=kind, county_id=cid).setdefault("extort_until", {})[pid] = d_ord + TRUCE_DAYS; save_state(conn, st_e)
    dkind = "smuggling" if kind == "Smuggler's Cove" else "bribery"
    wits = list(witnesses) if witnesses is not None else _witnesses_at(conn, pid, s_id, locations)
    if leader["id"] not in wits: wits.append(leader["id"])
    did = _record_deed(conn, dkind, pid, leader["id"], s_id, cid, d_ord, [f"site:{s_id}", f"pence:{moved}", "extort"], wits, f"extort|{pid}|{s_id}|{d_ord}")
    return {"ok": True, "mode": "extort", "site_id": s_id, "leader_cid": leader["id"], "pence": moved, "extort_until": d_ord + TRUCE_DAYS, "deed_kind": dkind, "deed_id": did}

def fence_trade(conn, pid: str, sid: str, action: str, item_id_or_good: str, pence: int, day_ord: int = 0, *, locations=None, econ_st=None, witnesses=None) -> dict:
    """Buy stashed contraband or sell player's held item (zero coin minting; presence required)."""
    pid, meta, act, target, amt = str(pid or ""), _site_meta(conn, sid), str(action or "").strip().lower(), str(item_id_or_good or "").strip(), int(pence or 0)
    if not pid or not meta or act not in ("buy", "sell") or not target or amt <= 0: return {"ok": False, "reason": "Invalid fence trade terms."}
    if not _is_at_site(conn, pid, meta["id"], locations=locations): return {"ok": False, "reason": "You must stand at the site in person to trade with the fence."}
    d_ord, s_id, kind, cid = _today_ord(conn, day_ord), meta["id"], meta["kind"], meta["county_id"]
    crew = outlaws_at(conn, s_id); fence = max(crew, key=lambda o: (o["gold"], o["id"])) if crew else None
    if not fence: return {"ok": False, "reason": "No living fence stands here to trade with."}
    wits = list(witnesses) if witnesses is not None else _witnesses_at(conn, pid, s_id, locations, exclude={o["id"] for o in crew})
    if act == "buy":
        hit = next((x for x in _stash_items_at(conn, s_id) if x["item_id"] == target or x["good"] == target or x["name"].lower() == target.lower()), None)
        if not hit: return {"ok": False, "reason": "No such stashed good is here to buy."}
        if amt < max(1, int(hit["price_d"] or 1)): return {"ok": False, "reason": "The fence will not part with it for less."}
        dst = (purse.CHAR, fence["id"])
        if purse.balance(conn, (purse.CHAR, pid)) < amt: return {"ok": False, "reason": "Your purse cannot cover the price."}
        moved = purse.transfer(conn, (purse.CHAR, pid), dst, amt, f"Fenced purchase at {meta['name']}", partial=False, day_ord=d_ord, econ_st=econ_st)
        if moved < amt: return {"ok": False, "reason": "The purchase could not be paid."}
        iid = hit["item_id"]
        if not hit["materialized"]:
            _create_stash_item(conn, iid, hit["name"] or "Contraband", hit["value_d"] or amt,
                               {"kind": "outlaw_stash", "source": hit["source"], "good": hit["good"], "qty": hit["qty"], "site_id": s_id, "county_id": cid,
                                "stashed_day": d_ord, "kept": outfit_store.CARRIED, "carrier": pid}, "", d_ord)
            st = load_state(conn); rec = _site_rec(st, s_id, kind=kind, county_id=cid)
            rec["pending_stash"] = [e for e in rec["pending_stash"] if str(e.get("id") or "") != iid]; save_state(conn, st)
        else: room_items.unplace_item(conn, iid, kept=outfit_store.CARRIED, carrier=pid)
        _set_owner(conn, pid, iid)
        dkind = "smuggling" if (kind == "Smuggler's Cove" or hit["source"] == "contraband") else "theft"
        did = _record_deed(conn, dkind, pid, "", s_id, cid, d_ord, [f"site:{s_id}", f"item:{iid}"], wits, f"fbuy|{pid}|{iid}|{d_ord}") if wits else ""
        return {"ok": True, "action": "buy", "site_id": s_id, "item_id": iid, "pence": moved, "fence_cid": fence["id"], "deed_id": did}
    irow = _one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) WHERE i.id = $t OR i.name = $t RETURN i.id, i.name, coalesce(i.value, 0), coalesce(i.blob, '') ORDER BY i.id LIMIT 1", {"c": pid, "t": target})
    if not irow: return {"ok": False, "reason": "You do not hold that item."}
    iid, val, iblob = str(irow[0]), int(irow[2] or 0), _jloads(irow[3])
    if val <= 0 or iid.startswith("ltr_") or iblob.get("letter_meta") or isinstance(iblob.get("placed"), dict) or iblob.get("kind") in ("key", "keys") or "key" in str(iblob.get("role") or "").lower():
        return {"ok": False, "reason": "The fence has no use for that item."}
    if amt > max(1, int(round(val * 0.75))): return {"ok": False, "reason": "The fence will not pay that much for it."}
    if purse.balance(conn, (purse.CHAR, fence["id"])) < amt: return {"ok": False, "reason": "The fence lacks the coin to buy it."}
    moved = purse.transfer(conn, (purse.CHAR, fence["id"]), (purse.CHAR, pid), amt, f"Fenced sale at {meta['name']}", partial=False, day_ord=d_ord)
    if moved < amt: return {"ok": False, "reason": "The fence could not pay."}
    if outfit_store.is_garment(iblob): room_items._strip_worn(conn, pid, {iid}, outfit_store.CARRIED)
    iblob.pop("placed", None); iblob.update(kept=outfit_store.CARRIED, carrier=fence["id"], fenced_by=pid, fenced_day=d_ord)
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": json.dumps(iblob)})
    _set_owner(conn, fence["id"], iid)
    dkind = "theft" if (iblob.get("taken_from") or iblob.get("stolen_from") or kind == "Bandit Hideout") else "smuggling"
    did = _record_deed(conn, dkind, pid, "", s_id, cid, d_ord, [f"site:{s_id}", f"item:{iid}"], wits, f"fsell|{pid}|{iid}|{d_ord}") if wits else ""
    return {"ok": True, "action": "sell", "site_id": s_id, "item_id": iid, "pence": moved, "fence_cid": fence["id"], "deed_id": did}

def reveal_county_secret(conn, viewer_cid: str, county_id: str, how: str, day_ord: int = 0, *, kind_filter=None, state=None) -> dict:
    """Reveal one undiscovered Bandit Hideout or Smuggler's Cove in `county_id` to `viewer_cid`."""
    vcid, cid = str(viewer_cid or "").strip(), str(county_id or "").strip()
    if conn is None or not vcid or not cid: return {"ok": False, "revealed": False, "site_id": ""}
    if not (pois := secret_pois_in_county(conn, cid, kind_filter=kind_filter)): return {"ok": True, "revealed": False, "site_id": "", "county_id": cid}
    from db import finance_engine as fe
    own = not isinstance(state, dict); st = fe._load_state(conn) if own else state; known, d_ord = sites.known_ids(st, vcid), _today_ord(conn, day_ord)
    for poi in pois:
        if poi["id"] not in known and sites.learn(st, vcid, poi["id"], how=str(how or "scout"), day=d_ord):
            if own: fe._save_state(conn, st)
            return {"ok": True, "revealed": True, "site_id": poi["id"], "kind": poi["kind"], "name": poi["name"], "county_id": cid, "how": str(how or "scout"), "day": d_ord}
    return {"ok": True, "revealed": False, "site_id": "", "county_id": cid}
def reveal_via_marshal_sweep(conn, pid: str, county_id: str, day_ord: int = 0, *, kind_filter=None, state=None) -> dict:
    """Own-county guarded marshal sweep revealing a local Bandit Hideout or Smuggler's Cove."""
    p_id, cid = str(pid or "").strip(), str(county_id or "").strip()
    if conn is None or not p_id or not cid or cid not in set(sites.counties_held(conn, p_id)): return {"ok": False, "revealed": False, "site_id": "", "reason": "Your marshal may only sweep counties you hold."}
    return reveal_county_secret(conn, p_id, cid, how="marshal_sweep", day_ord=day_ord, kind_filter=kind_filter, state=state)
def pending_site_matters(conn, pid: str, day_ord: int = 0, *, state=None) -> list[dict]:
    """Known active Bandit Hideout / Smuggler's Cove sites in counties held by `pid` (Wave 2 Matter helper)."""
    p_id = str(pid or "").strip()
    if conn is None or not p_id: return []
    from db import finance_engine as fe
    fst, ost, d_ord = (state if isinstance(state, dict) else fe._load_state(conn)), load_state(conn), _today_ord(conn, day_ord)
    known, out = sites.known_ids(fst, p_id), []
    for cid in sorted(set(sites.counties_held(conn, p_id) or ())):
        for poi in secret_pois_in_county(conn, cid):
            sid = poi["id"]; rec, crew = (ost.get("sites") or {}).get(sid) or {}, outlaws_at(conn, sid)
            if sid not in known or (int(rec.get("cleared_day") or 0) > 0 and not crew) or int((rec.get("truces") or {}).get(p_id) or 0) > d_ord or int((rec.get("extort_until") or {}).get(p_id) or 0) > d_ord: continue
            out.append({"id": f"outlaw_site:{sid}", "kind": "outlaw_site", "category": "military", "site_id": sid, "site_name": poi["name"], "site_kind": poi["kind"],
                        "county_id": cid, "crew_count": len(crew), "raised_day": int(rec.get("seeded_day") or d_ord), "title": f"{poi['kind']}: {poi['name']}",
                        "summary": f"Outlaws are active at {poi['name']} ({poi['kind']}).",
                        "choices": [{"id": "ride_out", "label": "Ride out in person"}, {"id": "dispatch_marshal", "label": "Dispatch Marshal and knights"}, {"id": "parley_cut", "label": "Parley or take a cut"}]})
    return out

def resolve_site_matter(conn, pid: str, sid: str, choice: str, *, day_ord: int = 0, pence: int = 20, mode: str = "extort", locations=None, econ_st=None, state=None) -> dict:
    """Resolve an outlaw-site Matter: 'ride_out', 'dispatch_marshal', or 'parley_cut' (via parley_bribe_or_extort)."""
    p_id, meta, ch = str(pid or "").strip(), _site_meta(conn, sid), str(choice or "").strip().lower()
    if not p_id or not meta: return {"ok": False, "reason": "No outlaw site found."}
    if meta["county_id"] not in set(sites.counties_held(conn, p_id) or ()): return {"ok": False, "reason": "Not in your county."}
    from db import finance_engine as fe
    if meta["id"] not in sites.known_ids(state if isinstance(state, dict) else fe._load_state(conn), p_id): return {"ok": False, "reason": "Site not yet discovered."}
    d_ord = _today_ord(conn, day_ord)
    if ch == "ride_out":
        if _is_at_site(conn, p_id, meta["id"], locations=locations): return {**raid_and_clear(conn, p_id, meta["id"], day_ord=d_ord, locations=locations), "action": "ride_out"}
        return {"ok": True, "action": "ride_out", "site_id": meta["id"], "county_id": meta["county_id"], "needs_travel": True, "destination": meta["id"], "message": f"Ride out to {meta['name']} to clear the {meta['kind'].lower()} in person."}
    if ch == "dispatch_marshal":
        try: from db import finance_elbow; disp = str(finance_elbow._officer_cid(conn, p_id, "marshal") or "")
        except Exception: disp = ""
        if not disp:
            try: from db import roster, word; seat = word.seat_of(conn, p_id); disp = next((str(m["id"]) for m in (roster.fort_roster(conn, seat, deep=True) if seat else ()) if "Household Knight" in (m.get("roles") or ())), "")
            except Exception: disp = ""
        if not disp: return {"ok": False, "reason": "no_marshal_or_knights"}
        return {**raid_and_clear(conn, p_id, meta["id"], day_ord=d_ord, locations=locations, capture=True, allow_remote=True), "action": "dispatch_marshal", "marshal_cid": disp}
    if ch in ("parley_cut", "parley", "bribe", "extort"):
        eff = ch if ch in ("bribe", "extort") else (str(mode or "extort").strip().lower() if str(mode or "").strip().lower() in ("bribe", "extort") else "extort")
        return {**parley_bribe_or_extort(conn, p_id, meta["id"], eff, max(1, int(pence or 20)), day_ord=d_ord, locations=locations, econ_st=econ_st, via_envoy=True), "action": "parley_cut"}
    return {"ok": False, "reason": "invalid_choice"}

def outlaw_site_view(conn, pid: str, sid: str, *, locations=None, state=None) -> dict:
    """Strictly read-only Wave 2 API/UI view for a Bandit Hideout or Smuggler's Cove."""
    meta = _site_meta(conn, sid)
    empty = {"ok": False, "sid": str(sid or ""), "site_id": str(sid or ""), "kind": "", "present": False, "cleared": False, "crew": [], "stash": [], "can_raid": False, "can_parley": False, "can_fence": False}
    if not meta: return empty
    s_id, p_id = meta["id"], str(pid or "")
    known = s_id not in sites.hidden_secret_pois(conn, viewer_cid=(p_id or None), state=state)
    present = _is_at_site(conn, p_id, s_id, locations=locations) if p_id else False
    if not known and not present: return {**empty, "sid": s_id, "site_id": s_id, "reason": "No known outlaw camp stands here."}
    crew = outlaws_at(conn, s_id) if present else []
    stash = _stash_items_at(conn, s_id, materialize=False) if present else []
    if present and not crew:
        cur_loc = _char_loc(conn, p_id, locations=locations)
        stash = [it for it in stash if (it.get("room_id") and (it["room_id"] == cur_loc or not _room_locked(conn, it["room_id"]))) or (meta["kind"] != "Smuggler's Cove" and not it.get("room_id"))]
    rec = (load_state(conn).get("sites") or {}).get(s_id) or {}; cleared_day = int(rec.get("cleared_day") or 0)
    cleared = bool(cleared_day > 0 and (not crew if present else True))
    return {"ok": True, "sid": s_id, "site_id": s_id, "name": meta["name"], "kind": meta["kind"], "county_id": meta["county_id"], "known": known,
            "present": present, "cleared": cleared, "cleared_day": cleared_day, "truce_until": int((rec.get("truces") or {}).get(p_id) or 0) if p_id else 0,
            "crew": crew, "stash": stash, "can_raid": bool(present and (crew or not cleared)), "can_parley": bool(present and crew), "can_fence": bool(present and crew)}
