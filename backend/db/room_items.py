"""Unified 3D physical room-items store (Phase C): ONE store in `ItemNode.blob["placed"]`."""
import json
from db import dressing, outfit_store, wardrobe

VALID_SPOTS = frozenset({"floor", "table", "bedside"})
_NON_FLOOR_ROLES = frozenset({"camp", "column", "deck", "wild"})
_STASH_WILD_KINDS = frozenset({
    "Overgrown Ruins", "Watchtower Ruin", "Cave Entrance",
    "Burial Mound", "Ancient Battlefield", "Griffon's Peak",
})
_PRIMARY_SLOTS = ("outer", "over", "body", "shirt", "legs", "head")
_STAIN_KINDS = frozenset({"blood", "intimacy"})
_WITCH_VISUALS = {"hex_poppet": "hex_poppet", "ward_charm": "ward_charm"}
_WITCH_LABELS = {"hex_poppet": "Wax poppet", "ward_charm": "Herb ward", "witch_phial": "Glass phial"}
_BOTTLE_LABELS = {
    "wine_bottle": "Bottle of wine",
    "spiced_wine": "Spiced wine",
    "honey_mead": "Bottle of mead",
    "strong_cordial": "Cordial flask",
}
_BOOK_VISUALS = frozenset({"ledger_book", "muster_roll", "hidden_tally", "rival_copy"})
_BOOK_LABELS = {"ledger_book": "Realm ledger", "muster_roll": "Muster roll",
                "hidden_tally": "Hidden tally", "rival_copy": "Copied ledger"}
_rows = outfit_store._rows


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _dump_blob(b):
    return json.dumps({"kind": b["kind"], **{k: v for k, v in b.items() if k != "kind"}}) if "kind" in b else json.dumps(b)


def _norm_ids(item_ids):
    return ([item_ids] if item_ids else []) if isinstance(item_ids, str) else list(dict.fromkeys(str(x) for x in (item_ids or ()) if x))


def _stain_of(b):
    st = b.get("stain") if isinstance(b, dict) else None
    return st["kind"] if isinstance(st, dict) and st.get("kind") in _STAIN_KINDS else None


def _cancel_station_job(conn, b, iid):
    in_st = b.get("in_station") if isinstance(b, dict) else None
    if isinstance(in_st, dict) and in_st.get("room"):
        try:
            from db import station_jobs
            station_jobs.cancel_job(conn, in_st["room"], job_id=in_st.get("job_id"), item_id=iid)
        except Exception:
            pass


def _strip_worn(conn, cid, id_set, off_kept):
    rec = outfit_store.load_outfit(conn, cid) or {}
    worn = rec.get("worn") if isinstance(rec.get("worn"), dict) else {}
    if worn and any((i or {}).get("item_id") in id_set for i in worn.values()):
        outfit_store.wear(conn, cid, {s: dict(i) for s, i in worn.items() if i and i.get("item_id") not in id_set},
                          station=rec.get("station"), tag=rec.get("tag"), band=rec.get("band"), off_kept=str(off_kept))


def _steal_item(conn, taker_cid, owner_cid, room_id, iid, b, now_min, locations, evs):
    """Theft witness check BEFORE directed OWNS_ITEM transfer; preserves stain & taken_from."""
    ev = None
    try:
        from db import sneak_state as sn
        ev = sn.theft_witness_check(conn, dressing._fort_of_room(conn, room_id), locations or {},
                                    taker_cid, room_id, iid, int(now_min or 0), evs)
    except Exception:
        pass
    conn.execute("MATCH (c:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": iid})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": taker_cid, "i": iid})
    b.setdefault("taken_from", owner_cid)
    b["prov"] = {"taken": str(room_id), "day": int(now_min or 0) // 1440, "public": bool(ev)}
    return ev


def is_floor_room(conn, room_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob", {"id": str(room_id)}) if (conn and room_id) else None
    return bool(row and str(row[0] or "").strip().lower() == "room"
                and str((wardrobe._parse_blob(row[1]) or {}).get("room_role") or "").strip().lower() not in _NON_FLOOR_ROLES)


def is_stash_room(conn, room_id):
    """True for floor rooms OR clandestine unpeopled wild rooms (leaves _NON_FLOOR_ROLES untouched)."""
    if not conn or not room_id:
        return False
    if is_floor_room(conn, room_id):
        return True
    row = _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) "
                     "WHERE r.type = 'Room' AND s.type = 'Structure' "
                     "RETURN r.blob, s.name, s.blob ORDER BY s.id LIMIT 1", {"id": str(room_id)})
    if not row:
        return False
    rb = wardrobe._parse_blob(row[0]) or {}
    if str(rb.get("room_role") or "").strip().lower() != "wild":
        return False
    sb = wardrobe._parse_blob(row[2]) or {}
    from db import open_country as _oc
    kind = str(sb.get("kind") or sb.get("charter_subcategory") or "").strip() or (_oc.kind_of(sb, str(row[1] or "")) or "")
    return kind in _STASH_WILD_KINDS


def _mutate_blob(conn, item_id, fn):
    row = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": item_id}) if (item_id and outfit_store.has_column(conn, "ItemNode", "blob")) else None
    if not row:
        return None, "not_found" if item_id else "not_ready"
    b = wardrobe._parse_blob(row[0]) or {}
    fn(b)
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": item_id, "b": _dump_blob(b)})
    return b, ""


def place_item(conn, item_id, room_id, *, spot="floor", x=None, z=None, by_cid="", now_min=0):
    if not room_id:
        return {"ok": False, "reason": "not_ready"}
    placed = {"room": str(room_id), "spot": spot if spot in VALID_SPOTS else "floor",
              "x": None if x is None else float(x), "z": None if z is None else float(z),
              "by_cid": str(by_cid or ""), "at_min": int(now_min or 0)}
    b, err = _mutate_blob(conn, item_id, lambda d: (d.update(placed=placed, kept=str(room_id), carrier=None), d.pop("in_station", None)))
    return {"ok": True, "item_id": item_id, "room_id": str(room_id), "placed": placed} if b is not None else {"ok": False, "reason": err}


def unplace_item(conn, item_id, *, kept="carried", carrier=None):
    b, err = _mutate_blob(conn, item_id, lambda d: (d.pop("placed", None), d.update(kept=kept, carrier=carrier)))
    return {"ok": True, "item_id": item_id, "kept": kept, "carrier": carrier} if b is not None else {"ok": False, "reason": err}


def destroy_item(conn, item_id):
    """Cancel any station job, strip if worn, and DETACH DELETE `item_id`."""
    iid = str(item_id or "")
    row = _one(conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.blob, o.id", {"i": iid}) if iid else None
    if not row:
        return {"ok": False, "reason": "not_found", "item_id": iid}
    b = wardrobe._parse_blob(row[0]) or {}
    owner = str(row[1] or "")
    _cancel_station_job(conn, b, iid)
    if owner and outfit_store.is_garment(b):
        _strip_worn(conn, owner, {iid}, outfit_store.CARRIED)
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})
    return {"ok": True, "item_id": iid, "owner_cid": owner, "blob": b}


def _owner_label(conn, viewer_cid, owner_cid, cache):
    if not owner_cid or owner_cid in cache:
        return cache.get(owner_cid, "")
    if viewer_cid and viewer_cid != owner_cid:
        try:
            cache[owner_cid] = dressing._person(conn, viewer_cid, owner_cid)["label"]
            return cache[owner_cid]
        except Exception:
            pass
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": owner_cid})
    cache[owner_cid] = (row[0] if row and row[0] else "")
    return cache[owner_cid]


def items_in_room(conn, room_id, *, viewer_cid=None, lit=True):
    """Placed items in `room_id`: cloth_bundle, letter_scroll, small_parcel (`stain_kind` ONLY if `lit`)."""
    if not room_id or not outfit_store.has_column(conn, "ItemNode", "blob"):
        return []
    nc, groups, out = {}, {}, []
    raw_rows = list(_rows(conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') CONTAINS '\"placed\"' AND coalesce(i.blob, '') CONTAINS $r "
                                "OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.id, i.name, i.blob, o.id ORDER BY i.id", {"r": str(room_id)}))
    seen_ids = {str(r[0]) for r in raw_rows}
    for row in _rows(conn, "MATCH (i:ItemNode)-[:ITEM_AT]->(r:LocationNode {id: $r}) WHERE i.bonus = 'statecraft_book' "
                           "OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.id, i.name, i.blob, o.id ORDER BY i.id", {"r": str(room_id)}):
        if str(row[0]) not in seen_ids:
            seen_ids.add(str(row[0]))
            raw_rows.append(row)
    for iid, iname, raw, ow in raw_rows:
        b = wardrobe._parse_blob(raw)
        if not isinstance(b, dict) or b.get("hidden_by"):
            continue
        pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
        if pl is not None:
            if pl.get("room") != str(room_id):
                continue
        elif b.get("kind") == "statecraft_book":
            pl = {"room": str(room_id), "spot": "table", "x": None, "z": None, "by_cid": ""}
        else:
            continue
        ocid, spot, sk = str(ow or pl.get("by_cid") or ""), (pl.get("spot") if pl.get("spot") in VALID_SPOTS else "floor"), (_stain_of(b) if lit else None)
        if outfit_store.is_garment(b):
            groups.setdefault((ocid, spot), []).append((iid, iname or "A garment", b.get("values") or {}, sk, pl))
        else:
            ltr = str(iid).startswith("ltr_") or b.get("kind") == "letter"
            wvk = _WITCH_VISUALS.get(str(b.get("craft") or ""), "witch_phial") if b.get("kind") == "witch_item" else None
            gk = str(b.get("good_key") or "")
            bvk = gk if gk in _BOTTLE_LABELS else ("honey_mead" if b.get("kind") == "drink_bottle" else None)
            sbvk = None
            if b.get("kind") == "statecraft_book":
                cand = str(b.get("visual_kind") or "")
                bt = str(b.get("book_type") or "")
                sbvk = cand if cand in _BOOK_VISUALS else ("ledger_book" if bt == "ledger" else (bt if bt in _BOOK_VISUALS else "ledger_book"))
            vk = sbvk or wvk or bvk or ("letter_scroll" if ltr else "small_parcel")
            lbl = (iname or _BOOK_LABELS[sbvk]) if sbvk else ((iname or _WITCH_LABELS[wvk]) if wvk else ((iname or _BOTTLE_LABELS[bvk]) if bvk else ("Letter" if ltr else (iname or "Small parcel"))))
            st_k = None if (sbvk or ltr or wvk or bvk) else sk
            w_cr = str(b.get("craft") or "") if wvk else ""
            b_ex = ({"good_key": gk or bvk,
                     "cups_left": int(b["cups_left"]) if "cups_left" in b and b["cups_left"] is not None else (6 if bvk == "strong_cordial" else 4)}
                    if bvk else {})
            sb_ex = ({"book_type": str(b.get("book_type") or ""), "title_id": str(b.get("title_id") or "")} if sbvk else {})
            out.append({"id": iid, "visual_kind": vk, "label": lbl, "item_ids": [iid],
                        **({"craft": w_cr} if wvk else {}), **b_ex, **sb_ex,
                        "items": [{"item_id": iid, "name": iname or ("A letter" if ltr else lbl), "stain_kind": st_k, "owner_cid": ocid,
                                   **({"craft": w_cr} if wvk else {}), **b_ex, **sb_ex}],
                        "owner_cid": ocid, "owner_name": _owner_label(conn, viewer_cid, ocid, nc),
                        "dye_hex": None, "stain_kind": st_k, "spot": spot, "x": pl.get("x"), "z": pl.get("z")})
    rank = {s: idx for idx, s in enumerate(_PRIMARY_SLOTS)}
    for (ocid, spot), es in sorted(groups.items()):
        best = min(es, key=lambda e: (rank.get(e[2].get("slot"), 99), e[0]))
        stains = {e[3] for e in es if e[3]}
        ps = ("blood" if "blood" in stains else ("intimacy" if "intimacy" in stains else None)) if lit else None
        out.append({"id": f"pile_{ocid or 'anon'}_{spot}", "visual_kind": "cloth_bundle",
                    "label": "Bloodstained cloth bundle" if ps == "blood" else ("Soiled cloth bundle" if ps == "intimacy" else "Cloth bundle"),
                    "item_ids": [e[0] for e in es], "items": [{"item_id": e[0], "name": e[1], "stain_kind": e[3], "owner_cid": ocid} for e in es],
                    "owner_cid": ocid, "owner_name": _owner_label(conn, viewer_cid, ocid, nc),
                    "dye_hex": dressing._hex(best[2]), "stain_kind": ps, "spot": spot, "x": es[0][4].get("x"), "z": es[0][4].get("z")})
    return sorted(out, key=lambda e: e["id"])


def drop_items(conn, cid, room_id, item_ids, now_min, *, spot="floor", x=None, z=None):
    ids = _norm_ids(item_ids)
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) WHERE i.id IN $ids RETURN i.id, i.blob ORDER BY i.id",
                 {"c": cid, "ids": ids}) if (cid and room_id and ids) else []
    if not rows:
        return {"ok": False, "reason": "not_owned" if (cid and room_id and ids) else "bad_args", "dropped": []}
    _strip_worn(conn, cid, {r[0] for r in rows}, room_id)
    dropped = [iid for iid, raw in rows if (_cancel_station_job(conn, wardrobe._parse_blob(raw) or {}, iid) or True)
               and place_item(conn, iid, room_id, spot=spot, x=x, z=z, by_cid=cid, now_min=now_min).get("ok")]
    return {"ok": bool(dropped), "dropped": dropped, "room_id": str(room_id),
            "narration": "You set it down." if len(dropped) == 1 else "You set them down."}


def pickup_items(conn, taker_cid, room_id, item_ids, now_min, *, locations=None, events_out=None):
    ids = _norm_ids(item_ids)
    if not taker_cid or not room_id or not ids:
        return {"ok": False, "reason": "bad_args", "picked": []}
    picked, stolen, seen_ev, evs = [], False, None, (events_out if events_out is not None else [])
    rows = _rows(conn, "MATCH (i:ItemNode) WHERE i.id IN $ids OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.id, i.blob, o.id ORDER BY i.id", {"ids": ids})
    from db import post_engine as _pe_ri
    ltr_n = sum(1 for iid, raw, owner in rows if str(iid).startswith("ltr_")
                and isinstance((wardrobe._parse_blob(raw) or {}).get("placed"), dict)
                and (wardrobe._parse_blob(raw) or {})["placed"].get("room") == str(room_id))
    if ltr_n and not _pe_ri.can_carry_letter(conn, taker_cid, count=ltr_n)[0]:
        return {"ok": False, "reason": f"Your satchel already holds {_pe_ri.CARRIED_LETTER_CAP} letters — store some at a desk before taking another.", "picked": []}
    for iid, raw, owner in rows:
        b = wardrobe._parse_blob(raw)
        if not isinstance((b or {}).get("placed"), dict) or b["placed"].get("room") != str(room_id):
            continue
        if owner and owner != taker_cid:
            stolen, seen_ev = True, (seen_ev or _steal_item(conn, taker_cid, owner, room_id, iid, b, now_min, locations, evs))
        b.pop("placed", None); b["kept"], b["carrier"] = outfit_store.CARRIED, taker_cid
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": _dump_blob(b)})
        try:
            conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": iid})
        except Exception:
            pass
        picked.append(iid)
    if not picked:
        return {"ok": False, "reason": "not_here", "picked": []}
    narr = "You take it." if len(picked) == 1 else "You gather them up."
    return {"ok": True, "picked": picked, "stolen": stolen, "seen": bool(seen_ev), "event_id": seen_ev,
            "caught": (evs[0] if seen_ev and evs else None), "narration": f"{evs[0]} {narr}" if seen_ev and evs else narr}
