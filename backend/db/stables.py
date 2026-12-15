"""THE STABLES AS A PLACE (Living Towns, town services II): a horse bought, sold, and kept for the night.

A horse already exists as a thing: `trade_catalog` sells a `riding_horse` at every Stables counter
(and the Stables buy livestock back), through the ordinary folio trade panel - the buyer's ItemNode
is owned by him with blob `good_key: riding_horse`, the seller's is dissolved into the shelf. So
BUYING and SELLING need nothing here beyond the counter being reachable INSIDE the stables (the
client puts "See the horses" on the stalls); this module adds the third use, LIVERY:

  STABLE   The lord leaves a horse of his with the stablemaster for the night: `STABLE_PENCE`
           (4d) paid to the stablemaster's own purse (purse.transfer, a real payee) up front. The
           horse ItemNode passes out of his hands into the stablemaster's keeping (OWNS_ITEM by the
           keeper, never ITEM_AT a room: a floor item is a pick-up in the room's list), stamped in
           its own blob `livery: {owner, sid, since_day}`. No new store, no schema.
  COLLECT  He takes it back at the same stables. The first night is paid; every night after it is
           owed - `STABLE_PENCE` a night, paid to the keeper (else the county's folk) at the
           collecting; the stablemaster does not give it up for less (a short purse refuses,
           nothing moves). Left for a month it costs a month: the keeper's patience is the price,
           not a cap.
  WHERE    A town's Stables structure (charter subcategory "Stables") with its Stablemaster; where
           the town has no Stables, its Inn's ostler (the innkeeper) takes the horse in the same
           way. Both gated on the lord's LIVE presence inside (the caller passes his room).

Horses do not yet change a journey (the planner offers a horse to every lord): see OPEN_ITEMS.
"""
import datetime
import json
import re
import uuid
import zlib

from db import purse
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

STABLES_SUBCAT = "Stables"
INN_SUBCAT = "Inn"
STABLE_PENCE = 4             # a night's keep for one horse
PORT_LIVERY_CAP_DAYS = 14    # cap accrued nights on foreign port livery
HIRE_DEPOSIT_D = 60          # refundable security deposit to hire a mount
HIRE_RATE_D = 8              # daily rate for a hired mount
HORSE_GOODS = ("riding_horse",)
COATS = ("bay", "chestnut", "dark bay", "grey", "black")
BREEDS = {
    "rouncy":   {"label": "Rouncy",   "speed_mult": 1.00, "price": 240, "days": 3, "gloss": "a sturdy everyday riding horse"},
    "palfrey":  {"label": "Palfrey",  "speed_mult": 1.10, "price": 420, "days": 5, "gloss": "an easy-gaited noble saddle horse"},
    "courser":  {"label": "Courser",  "speed_mult": 1.18, "price": 660, "days": 7, "gloss": "a swift, long-winded road horse"},
    "destrier": {"label": "Destrier", "speed_mult": 1.06, "price": 960, "days": 10, "gloss": "a heavy warhorse of great stature"},
}


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _blob(raw):
    try:
        b = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return b if isinstance(b, dict) else {}


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0] if row else None
    if d is None:
        return 0
    d = d.date() if hasattr(d, "date") else d
    return d.toordinal()


# ---------------------------------------------------------------------------
# Where, and who keeps it
# ---------------------------------------------------------------------------

def _town_of(conn, sid):
    return _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $s}) "
                      "WHERE p.type IN ['Settlement', 'Village'] "
                      "RETURN p.id, coalesce(p.name, '') ORDER BY p.id LIMIT 1", {"s": sid})


def _town_has_stables(conn, town_id):
    for (_sid, raw) in _rows(conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                                   "WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id",
                             {"p": town_id}):
        if _blob(raw).get("charter_subcategory") == STABLES_SUBCAT:
            return True
    return False


def _keeper_in(conn, sid, role):
    """The living soul holding `role` on the Structure, lowest id: WORKS_AT first, else
    LOCATED_IN on the node or in a room of it (Kuzu law 3)."""
    if _wp is not None:
        for w in _wp.workers_at(conn, sid):
            if role in (w.get("roles") or ()):
                return w["id"]
    row = _one(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                     "WHERE coalesce(c.is_dead, false) = false AND $r IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1", {"s": sid, "r": role})
    if row:
        return row[0]
    for pattern in ("(s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)",
                    "(s:LocationNode {id: $s})-[:CONTAINS]->(:LocationNode)"
                    "-[:CONTAINS]->(r:LocationNode)"):
        row = _one(conn, f"MATCH {pattern}<-[:LOCATED_IN]-(c:Character) "
                         "WHERE coalesce(c.is_dead, false) = false AND $r IN c.roles "
                         "RETURN c.id ORDER BY c.id LIMIT 1", {"s": sid, "r": role})
        if row:
            return row[0]
    return None


def place_at(conn, loc_id):
    """The stabling the lord stands at: {"kind": "stables"|"inn", sid, town_id, town_name, name,
    keeper} for a Stables structure (or a room of it), or an Inn's where its town keeps no Stables;
    else None. `keeper` is the Stablemaster / the innkeeper or None."""
    if not loc_id:
        return None
    from db import town_services as ts
    sid, blob, _lt, name = ts._structure_of(conn, loc_id)
    sub = blob.get("charter_subcategory") if sid else None
    if sub not in (STABLES_SUBCAT, INN_SUBCAT):
        return None
    town = _town_of(conn, sid)
    if not town:
        return None
    if sub == INN_SUBCAT and _town_has_stables(conn, town[0]):
        return None
    srow = _one(conn, "MATCH (s:LocationNode {id: $s}) RETURN coalesce(s.name, '')", {"s": sid})
    role = "Stablemaster" if sub == STABLES_SUBCAT else "Innkeeper"
    return {"kind": "stables" if sub == STABLES_SUBCAT else "inn", "sid": sid, "town_id": town[0],
            "town_name": town[1], "name": (srow[0] if srow else "") or name or "the stables",
            "keeper": _keeper_in(conn, sid, role)}


def _closed_word(conn, place):
    """A sentence when the stabling is shut (a stables: the household abed or the holy day; an inn
    keeps its door at night, only the holy office shuts it - trade_engine's own rule)."""
    import world_clock
    from db import trade_engine
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if place["kind"] == "stables" and row and row[0] is not None:
        d = row[0].date() if hasattr(row[0], "date") else row[0]
        minute = 480 if row[1] is None else int(row[1])
        if world_clock.household_night(d, minute):
            return "The stables are shut for the night."
    shut = trade_engine._holy_shut(conn, {"subcat": STABLES_SUBCAT if place["kind"] == "stables"
                                          else INN_SUBCAT,
                                          "master": {"cid": place["keeper"]},
                                          "structure_id": place["sid"],
                                          "name": place["name"]})
    return shut or ""


def open_place(conn, loc_id):
    """(place, "") when the lord stands at a stabling with its keeper present and the door open, else
    (None, reason)."""
    place = place_at(conn, loc_id)
    if not place:
        return None, "There are no stables here."
    if not place["keeper"]:
        return None, ("No stablemaster is about." if place["kind"] == "stables"
                      else "The innkeeper is not about to see to a horse.")
    shut = _closed_word(conn, place)
    if shut:
        return None, shut
    return place, ""


# ---------------------------------------------------------------------------
# Horses
# ---------------------------------------------------------------------------

def _is_horse(blob):
    return blob.get("good_key") in HORSE_GOODS


def _horse_hash(item_id, salt):
    return zlib.crc32(f"{salt}:{item_id}".encode("utf-8")) & 0xFFFFFFFF


def _norm_hired(h):
    return ({"sid": str(h.get("sid") or ""), "town": str(h.get("town") or ""),
             "rate_d": int(h.get("rate_d") or HIRE_RATE_D), "since_day": int(h.get("since_day") or 0)}
            if isinstance(h, dict) else None)


def _move_owner(conn, iid, cid=None):
    conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": iid})
    if cid:
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                     {"c": cid, "i": iid})


def stamp_horse_blob(blob, item_id, *, breed=None, given_name="", primary=False, hired=None):
    """Deterministically stamp `blob["horse"]` while preserving existing horse fields."""
    b = blob if isinstance(blob, dict) else _blob(blob)
    if not _is_horse(b): b["good_key"] = "riding_horse"
    prev = b.get("horse") if isinstance(b.get("horse"), dict) else {}
    iid, req_b = str(item_id or ""), (str(breed).strip().lower() if breed is not None else "")
    b_key = req_b if req_b in BREEDS else (prev.get("breed") if prev.get("breed") in BREEDS else "rouncy")
    coat = prev.get("coat") if prev.get("coat") in COATS else COATS[_horse_hash(iid, "coat") % len(COATS)]
    pt, ps = prev.get("tint"), prev.get("speed_mult")
    tint = (round(float(pt), 3) if isinstance(pt, (int, float)) and 0.5 <= float(pt) <= 1.5
            else round(0.94 + 0.12 * ((_horse_hash(iid, "tint") % 1000) / 1000.0), 3))
    spd = (float(BREEDS[b_key]["speed_mult"]) if req_b in BREEDS
           else (round(float(ps), 3) if isinstance(ps, (int, float)) and float(ps) > 0 else float(BREEDS[b_key]["speed_mult"])))
    b["horse"] = {
        "breed": b_key, "coat": coat, "tint": tint, "speed_mult": spd,
        "lame_until_day": max(0, int(prev.get("lame_until_day") or 0)),
        "primary": bool(primary) or bool(prev.get("primary")),
        "given_name": str(given_name or "").strip() or str(prev.get("given_name") or "").strip(),
        "hired": _norm_hired(hired) if hired is not None else _norm_hired(prev.get("hired")),
    }
    return b


def horse_meta(blob_or_row, item_id="", *, name="", today_ord=None, stable_town=""):
    """Read-only normalized horse metadata dict (lazily normalizes legacy riding_horse blobs)."""
    r_iid, r_name, r_town, raw = "", "", "", blob_or_row
    if isinstance(blob_or_row, (tuple, list)):
        if len(blob_or_row) >= 3: r_iid, r_name, raw = blob_or_row[0], blob_or_row[1], blob_or_row[2]
        elif len(blob_or_row) == 2: r_name, raw = blob_or_row[0], blob_or_row[1]
        elif len(blob_or_row) == 1: raw = blob_or_row[0]
    elif isinstance(blob_or_row, dict) and "blob" in blob_or_row and "good_key" not in blob_or_row:
        r_iid = blob_or_row.get("item_id") or blob_or_row.get("id") or ""
        r_name, r_town, raw = blob_or_row.get("name") or "", blob_or_row.get("stable_town") or blob_or_row.get("town") or "", blob_or_row.get("blob")
    b = dict(raw) if isinstance(raw, dict) else _blob(raw)
    iid = str(item_id or r_iid or "")
    h = stamp_horse_blob(b, iid)["horse"]
    lv = b.get("livery") if isinstance(b.get("livery"), dict) else None
    gname, lame_day = str(h.get("given_name") or ""), int(h.get("lame_until_day") or 0)
    return {
        "item_id": iid, "name": str(name or r_name or gname or "A riding horse"), "given_name": gname,
        "breed": h["breed"], "breed_label": BREEDS[h["breed"]]["label"],
        "coat": h["coat"], "tint": float(h["tint"]), "speed_mult": float(h["speed_mult"]),
        "lame_until_day": lame_day, "is_lame": bool((lame_day > int(today_ord)) if today_ord is not None else (lame_day > 0)),
        "primary": bool(h.get("primary")), "hired": dict(h["hired"]) if isinstance(h.get("hired"), dict) else None,
        "stabled": bool(lv), "stable_sid": str(lv.get("sid") or "") if lv else "",
        "stable_town": str(stable_town or r_town or (lv.get("town") if lv else "") or ""),
    }


def _livery_town(conn, lv):
    if not isinstance(lv, dict): return ""
    if lv.get("town"): return str(lv["town"])
    sid = str(lv.get("sid") or "")
    if not sid: return ""
    t = _town_of(conn, sid)
    if t and t[1]: return str(t[1])
    row = _one(conn, "MATCH (p:LocationNode {id: $s}) WHERE p.type IN ['Settlement', 'Village'] "
                     "RETURN coalesce(p.name, '') ORDER BY p.id LIMIT 1", {"s": sid})
    return str(row[0]) if row else ""


def horses_of(conn, pid, today_ord=None):
    """The horses in the lord's own keeping, enriched with horse_meta, ordered by id."""
    today, out = (_today_ord(conn) if today_ord is None else int(today_ord)), []
    for iid, name, raw in _rows(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode) "
                                      "RETURN i.id, i.name, i.blob ORDER BY i.id", {"p": pid}):
        b = _blob(raw)
        if _is_horse(b) and not b.get("livery"):
            out.append(horse_meta(b, iid, name=name or "A riding horse", today_ord=today))
    return out


def _livery_fee(lv, today_ord):
    """-> (billed_nights, owed_d): honors rate_d=0 / home_return and caps port livery at PORT_LIVERY_CAP_DAYS."""
    if not isinstance(lv, dict): return 0, 0
    raw_n = nights_owed(lv.get("since_day") or 0, today_ord)
    rate = 0 if lv.get("home_return") else (STABLE_PENCE if lv.get("rate_d") is None else max(0, int(lv.get("rate_d"))))
    n = min(raw_n, PORT_LIVERY_CAP_DAYS) if (lv.get("port_livery") or lv.get("port_hold")) else raw_n
    return n, n * rate


def livery_of(conn, pid, today_ord=None):
    """The lord's horses in a stablemaster's keeping, anywhere, enriched with horse_meta."""
    today, out = (_today_ord(conn) if today_ord is None else int(today_ord)), []
    for iid, name, raw in _rows(conn, "MATCH (i:ItemNode) WHERE i.blob CONTAINS 'livery' "
                                      "RETURN i.id, i.name, i.blob ORDER BY i.id"):
        b = _blob(raw); lv = b.get("livery")
        if _is_horse(b) and isinstance(lv, dict) and lv.get("owner") == pid:
            n, owed = _livery_fee(lv, today)
            m = horse_meta(b, iid, name=name or "A riding horse", today_ord=today, stable_town=_livery_town(conn, lv))
            m.update({"sid": str(lv.get("sid") or ""), "since_day": int(lv.get("since_day") or 0),
                      "nights": n, "owed": owed, "collect_cost_d": owed})
            if lv.get("port_hold"): m["port_hold"] = True
            if lv.get("home_return"): m["home_return"] = True
            out.append(m)
    return out


def stabled_in_place(conn, pid, place_id, today_ord=None):
    """Horses of `pid` currently in livery at `place_id` (matching sid or town), with `collect_cost_d` & `sid`."""
    if not place_id: return []
    today = _today_ord(conn) if today_ord is None else int(today_ord)
    town_id, town_name = _resolve_port_town(conn, place_id)
    out = []
    for h in livery_of(conn, pid, today_ord=today):
        sid = h.get("sid") or ""
        sid_town = _resolve_port_town(conn, sid)[0] if sid else ""
        if sid in (place_id, town_id) or (sid_town and sid_town == town_id) or (not sid_town and town_name and h.get("stable_town") == town_name):
            out.append(h)
    out.sort(key=lambda m: (not m["primary"], -float(m["speed_mult"]), m["item_id"]))
    return out


def available_mounts(conn, pid, today_ord=None):
    """Un-stabled, non-lame owned/hired mounts, sorted primary desc, speed_mult desc, item_id asc."""
    today = _today_ord(conn) if today_ord is None else int(today_ord)
    out = [m for m in horses_of(conn, pid, today_ord=today) if not m["is_lame"]]
    out.sort(key=lambda m: (not m["primary"], -float(m["speed_mult"]), m["item_id"]))
    return out


def mount_status(conn, pid, today_ord=None):
    """Mounted readiness summary: {available, lame, stabled, primary, blocked_reason}."""
    today = _today_ord(conn) if today_ord is None else int(today_ord)
    carried = horses_of(conn, pid, today_ord=today)
    avail = sorted((m for m in carried if not m["is_lame"]), key=lambda m: (not m["primary"], -float(m["speed_mult"]), m["item_id"]))
    lame = sorted((m for m in carried if m["is_lame"]), key=lambda m: (not m["primary"], m["lame_until_day"], m["item_id"]))
    stabled = sorted(livery_of(conn, pid, today_ord=today), key=lambda m: (not m["primary"], m["item_id"]))
    if avail: reason = ""
    elif lame: reason = f"{lame[0]['name']} is lame until {datetime.date.fromordinal(max(1, int(lame[0]['lame_until_day']))).isoformat()}."
    elif stabled: reason = f"{stabled[0]['name']} is stabled in {stabled[0]['stable_town'] or 'the stables'}."
    else: reason = "You have no horse to ride — walk on foot, or buy or hire a mount at a stables."
    return {"available": avail, "lame": lame, "stabled": stabled, "primary": avail[0] if avail else None, "blocked_reason": reason}


def _owned_horse_row(conn, pid, item_id):
    row = _one(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.name, i.blob", {"p": pid, "i": item_id})
    if row and _is_horse(b := _blob(row[1])) and not b.get("livery"):
        return row[0] or "A riding horse", b, False
    row = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.name, i.blob", {"i": item_id})
    if row and _is_horse(b := _blob(row[1])) and isinstance(b.get("livery"), dict) and b["livery"].get("owner") == pid:
        return row[0] or "A riding horse", b, True
    return None, None, False


def rename_horse(conn, pid, item_id, new_name):
    """Rename an owned/hired horse (2-32 sanitized chars), writing ItemNode.name & blob.horse.given_name."""
    clean = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]+", " ", str(new_name or ""))).strip()
    if len(clean) < 2 or len(clean) > 32 or not any(ch.isalnum() for ch in clean):
        return {"ok": False, "reason": "A horse's name must be 2 to 32 characters."}
    _nm, blob, is_lv = _owned_horse_row(conn, pid, item_id)
    if blob is None: return {"ok": False, "reason": "You hold no such horse."}
    stamp_horse_blob(blob, item_id, given_name=clean)
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.name = $n, i.blob = $b", {"i": item_id, "n": clean, "b": json.dumps(blob)})
    return {"ok": True, "reason": "", "item_id": item_id, "name": clean,
            "horse": horse_meta(blob, item_id, name=clean, today_ord=_today_ord(conn),
                                stable_town=_livery_town(conn, blob.get("livery")) if is_lv else "")}


def set_primary_mount(conn, pid, item_id):
    """Mark one owned/hired horse `primary=True` and clear `primary` on all other horses of `pid`."""
    nm, blob, is_lv = _owned_horse_row(conn, pid, item_id)
    if blob is None: return {"ok": False, "reason": "You hold no such horse."}
    today, target_blob = _today_ord(conn), blob
    all_ids = [h["item_id"] for h in horses_of(conn, pid, today_ord=today)] + [h["item_id"] for h in livery_of(conn, pid, today_ord=today)]
    for iid in dict.fromkeys(all_ids):
        row = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})
        if not row: continue
        b = stamp_horse_blob(_blob(row[0]), iid)
        want = (iid == item_id)
        if b["horse"].get("primary") != want or want:
            b["horse"]["primary"] = want; _set_blob(conn, iid, b)
        if want: target_blob = b
    return {"ok": True, "reason": "", "item_id": item_id,
            "horse": horse_meta(target_blob, item_id, name=nm, today_ord=today,
                                stable_town=_livery_town(conn, target_blob.get("livery")) if is_lv else "")}


def mark_horse_lame(conn, item_id, until_day):
    """Stamp `lame_until_day` on a horse ItemNode (0 clears lameness). Returns True if updated."""
    row = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": item_id})
    if not row or not _is_horse(blob := _blob(row[0])): return False
    stamp_horse_blob(blob, item_id)["horse"]["lame_until_day"] = max(0, int(until_day or 0))
    _set_blob(conn, item_id, blob)
    return True


def _docks_hire_place(conn, loc_id):
    """Fallback hire/return spot at a coastal port's Docks when the town has neither Stables nor Inn."""
    if not loc_id: return None
    town_id, town_name = _resolve_port_town(conn, loc_id)
    if not town_id or _find_town_stabling(conn, town_id, allow_inn=True)[0] is not None: return None
    dsid, dname, cur = None, "", str(loc_id)
    for _ in range(3):
        row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.type, coalesce(l.name, ''), l.blob", {"i": cur})
        if row and row[0] == "Structure" and _blob(row[2]).get("charter_subcategory") == "Docks":
            dsid, dname = cur, str(row[1] or ""); break
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $i}) RETURN p.id ORDER BY p.id LIMIT 1", {"i": cur})
        cur = up[0] if up else ""
        if not cur: break
    if not dsid:
        for s, sn, raw in _rows(conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                                      "WHERE s.type = 'Structure' RETURN s.id, coalesce(s.name, ''), s.blob ORDER BY s.id", {"p": town_id}):
            if _blob(raw).get("charter_subcategory") == "Docks":
                dsid, dname = s, str(sn or ""); break
    return ({"kind": "docks", "sid": dsid, "town_id": town_id, "town_name": town_name,
             "name": dname or "the harbour", "keeper": None} if dsid else None)


def hire_horse(conn, pid, loc_id, today_ord=None):
    """Lease a riding horse from an open Stables/Inn, or Docks at a small port with neither."""
    place, why = open_place(conn, loc_id)
    if not place:
        place = _docks_hire_place(conn, loc_id)
        if not place: return {"ok": False, "reason": why}
    if purse.balance(conn, (purse.CHAR, pid)) < HIRE_DEPOSIT_D:
        return {"ok": False, "reason": f"Hiring a mount takes a {HIRE_DEPOSIT_D}d deposit ({HIRE_RATE_D}d a day), and your purse is short."}
    if purse.transfer(conn, (purse.CHAR, pid), None, HIRE_DEPOSIT_D, "a hired horse's deposit") != HIRE_DEPOSIT_D:
        return {"ok": False, "reason": "The stablemaster could not take your deposit."}
    day = _today_ord(conn) if today_ord is None else int(today_ord)
    item_id = f"item_hire_horse_{uuid.uuid4().hex[:10]}"
    has_pri = any(h.get("primary") for h in (horses_of(conn, pid, today_ord=day) + livery_of(conn, pid, today_ord=day)))
    blob = stamp_horse_blob(
        {"good_key": "riding_horse", "unsellable": True,
         "prov": {"hired": place["sid"], "day": day, "deposit_d": HIRE_DEPOSIT_D, "keeper": place["keeper"] or ""}},
        item_id, breed="rouncy", primary=not has_pri,
        hired={"sid": place["sid"], "town": place["town_name"], "rate_d": HIRE_RATE_D, "since_day": day},
    )
    item_name = f"Hired {blob['horse']['coat']} rouncy"
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                 {"id": item_id, "n": item_name, "v": BREEDS["rouncy"]["price"], "b": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"p": pid, "i": item_id})
    return {"ok": True, "reason": "", "item_id": item_id, "name": item_name, "paid": HIRE_DEPOSIT_D,
            "deposit": HIRE_DEPOSIT_D, "rate_d": HIRE_RATE_D, "keeper": place["keeper"],
            "horse": horse_meta(blob, item_id, name=item_name, today_ord=day)}


def return_hired_horse(conn, pid, item_id, loc_id, today_ord=None):
    """Return a hired mount at any open Stables/Inn (or small-port Docks), settling deposit vs days * rate_d."""
    place, why = open_place(conn, loc_id)
    if not place:
        place = _docks_hire_place(conn, loc_id)
        if not place: return {"ok": False, "reason": why}
    row = _one(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.name, i.blob", {"p": pid, "i": item_id})
    if not row:
        _nm, lvb, is_lv = _owned_horse_row(conn, pid, item_id)
        if is_lv and isinstance((lvb.get("horse") or {}).get("hired"), dict):
            return {"ok": False, "reason": "Collect the hired horse from livery before returning it."}
        return {"ok": False, "reason": "You hold no such horse."}
    blob = _blob(row[1])
    hired = (blob.get("horse") or {}).get("hired") if _is_horse(blob) else None
    if not isinstance(hired, dict): return {"ok": False, "reason": "That horse is yours, not a hired mount."}
    day = _today_ord(conn) if today_ord is None else int(today_ord)
    days = max(1, day - int(hired.get("since_day") or day))
    deposit = int((blob.get("prov") or {}).get("deposit_d") or HIRE_DEPOSIT_D)
    fee = days * int(hired.get("rate_d") or HIRE_RATE_D)
    refund, extra = max(0, deposit - fee), max(0, fee - deposit)
    k_ep = (purse.CHAR, place["keeper"]) if place["keeper"] else None
    if extra > 0:
        if purse.balance(conn, (purse.CHAR, pid)) < extra:
            return {"ok": False, "reason": f"{days} days' hire owes {extra}d beyond your {deposit}d deposit, and your purse is short."}
        if purse.transfer(conn, (purse.CHAR, pid), k_ep, extra, "hired horse daily balance") != extra:
            return {"ok": False, "reason": "The stablemaster could not take your coin."}
        if deposit > 0 and k_ep: purse.transfer(conn, None, k_ep, deposit, "hired horse deposit settled")
    else:
        if refund > 0: purse.transfer(conn, None, (purse.CHAR, pid), refund, "hired horse deposit returned")
        if fee > 0 and k_ep: purse.transfer(conn, None, k_ep, fee, "hired horse daily fee")
    _move_owner(conn, item_id)
    conn.execute("MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (i)-[r:ITEM_AT]->() DELETE r, i", {"i": item_id})
    return {"ok": True, "reason": "", "item_id": item_id, "name": row[0] or "A riding horse",
            "days": days, "fee": fee, "deposit": deposit, "refund": refund, "paid": extra, "keeper": place["keeper"]}


def _find_town_stabling(conn, town_id, allow_inn=False):
    seen, frontier, inn_sid = set(), [town_id or ""], None
    for _lvl in range(3):
        nxt = []
        for par in frontier:
            for (s, ty, raw) in _rows(conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                                            "RETURN s.id, s.type, s.blob ORDER BY s.id", {"p": par}):
                if s in seen: continue
                seen.add(s)
                if ty == "Structure":
                    sub = _blob(raw).get("charter_subcategory")
                    if sub == STABLES_SUBCAT: return s, "stables"
                    if allow_inn and sub == INN_SUBCAT and inn_sid is None: inn_sid = s
                elif ty not in ("Fortification", "AssetPoint"): nxt.append(s)
        frontier = nxt
    return (inn_sid, "inn") if inn_sid else (None, None)


def _resolve_port_town(conn, port_loc_id):
    cur = str(port_loc_id or "")
    for _ in range(5):
        if not cur: break
        row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.type, coalesce(l.name, '')", {"i": cur})
        if row and row[0] in ("Settlement", "Village"): return cur, str(row[1] or "")
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $i}) RETURN p.id ORDER BY p.id LIMIT 1", {"i": cur})
        cur = up[0] if up else ""
    row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN coalesce(l.name, '')", {"i": str(port_loc_id or "")})
    return str(port_loc_id or ""), str(row[0] if row else "")


def _county_and_ancestors(conn, loc_id):
    anc, cur, county = set(), str(loc_id or ""), ""
    for _ in range(6):
        if not cur or cur in anc: break
        anc.add(cur)
        row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.type", {"i": cur})
        if row and row[0] == "County" and not county: county = cur
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $i}) RETURN p.id ORDER BY p.id LIMIT 1", {"i": cur})
        cur = up[0] if up else ""
    return county, anc


def leave_at_port(conn, pid, port_loc_id, today_ord=None, *, free_home_return=False):
    """Stable/hold all carried mounts at the departure port so no horse crosses water."""
    carried = horses_of(conn, pid, today_ord=today_ord)
    if not carried: return []
    day = _today_ord(conn) if today_ord is None else int(today_ord)
    town_id, town_name = _resolve_port_town(conn, port_loc_id)
    sid, kind = _find_town_stabling(conn, town_id, allow_inn=True)
    keeper = _keeper_in(conn, sid, "Stablemaster" if kind == "stables" else "Innkeeper") if sid else None
    county_id = _county_and_ancestors(conn, town_id)[0] if free_home_return else ""
    left = []
    for h in carried:
        iid = h["item_id"]
        row = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.name, i.blob", {"i": iid})
        if not row: continue
        blob = stamp_horse_blob(_blob(row[1]), iid)
        lv = {"owner": pid, "sid": sid or town_id, "town": town_name, "since_day": day, "port_livery": True}
        if not sid: lv["port_hold"] = True
        if free_home_return:
            lv.update({"rate_d": 0, "home_return": True})
            if county_id: lv["county"] = county_id
        blob["livery"] = lv; _set_blob(conn, iid, blob)
        _move_owner(conn, iid, keeper)
        left.append(horse_meta(blob, iid, name=row[0] or "A riding horse", today_ord=day, stable_town=town_name))
    return left


def reclaim_home_horses(conn, pid, loc_id):
    """Auto-return any `home_return` horses to `OWNS_ITEM` for 0d when back in the same held county/keep."""
    if not loc_id or not pid: return []
    from db import sites
    cur_county, anc = _county_and_ancestors(conn, loc_id)
    held = set(sites.counties_held(conn, pid))
    if not ((cur_county and cur_county in held) or (anc & held)):
        return []
    today, out = _today_ord(conn), []
    for iid, name, raw in _rows(conn, "MATCH (i:ItemNode) WHERE i.blob CONTAINS 'home_return' "
                                      "RETURN i.id, i.name, i.blob ORDER BY i.id"):
        b = _blob(raw); lv = b.get("livery")
        if _is_horse(b) and isinstance(lv, dict) and lv.get("owner") == pid and lv.get("home_return"):
            lv_cty = lv.get("county") or ""
            if lv_cty and lv_cty != cur_county and lv_cty not in anc:
                continue
            b.pop("livery", None); _set_blob(conn, iid, b); _move_owner(conn, iid, pid)
            out.append(horse_meta(b, iid, name=name or "A riding horse", today_ord=today))
    return out


def in_livery_of_other(raw_blob, keeper_cid):
    """True when this item blob is a horse in a stablemaster's livery whose OWNER is someone other
    than `keeper_cid` (the keeper holds it on his OWNS_ITEM edge only as the stabling's hand)."""
    if not raw_blob or "livery" not in str(raw_blob):
        return False
    b = _blob(raw_blob)
    lv = b.get("livery")
    return bool(_is_horse(b) and isinstance(lv, dict) and lv.get("owner")
                and lv.get("owner") != keeper_cid)


def on_owner_death(conn, dead_cid, heir_cid):
    """The lord died: every horse of his in livery is his heir's now (blob livery.owner), so the
    heir can see it in the stabling's list and collect it (the nights owed are his to pay).
    With NO heir the claim lapses: the livery stamp is struck and the horse is the keeper's (he
    holds the edge), so no horse stays bound to a dead owner for ever.
    -> how many horses changed hands. Never raises."""
    n = 0
    try:
        for iid, _name, raw in _rows(conn, "MATCH (i:ItemNode) WHERE i.blob CONTAINS 'livery' "
                                           "RETURN i.id, i.name, i.blob ORDER BY i.id"):
            b = _blob(raw)
            lv = b.get("livery")
            if _is_horse(b) and isinstance(lv, dict) and lv.get("owner") == dead_cid:
                if heir_cid:
                    lv["owner"] = heir_cid
                    b["livery"] = lv
                else:
                    b.pop("livery", None)
                _set_blob(conn, iid, b)
                n += 1
    except Exception as exc:
        print(f"[stables] livery of {dead_cid} not handed on: {exc}")
    return n


def rehouse_livery(conn, dead_keeper):
    """A stablemaster died holding other men's horses on his edges: the next living keeper of the
    same stabling takes the edge (the claim stays the OWNER's - collect_horse reads the blob), so a
    horse is not left on a corpse. No successor: the edge stays (never lootable, never bequeathed).
    -> how many horses were re-pointed. Never raises."""
    n = 0
    try:
        for iid, raw in _rows(conn, "MATCH (c:Character {id: $k})-[:OWNS_ITEM]->(i:ItemNode) "
                                    "WHERE i.blob CONTAINS 'livery' RETURN i.id, i.blob ORDER BY i.id",
                              {"k": dead_keeper}):
            if not in_livery_of_other(raw, dead_keeper):
                continue
            sid = (_blob(raw).get("livery") or {}).get("sid") or ""
            place = place_at(conn, sid) if sid else None
            nxt = (place or {}).get("keeper")
            if not nxt or nxt == dead_keeper:
                continue
            conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": iid})
            conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                         {"c": nxt, "i": iid})
            n += 1
    except Exception as exc:
        print(f"[stables] livery of {dead_keeper} not re-housed: {exc}")
    return n


def nights_owed(since_day, today_ord):
    """Nights beyond the first (paid at the stabling): left on day D, collected on day T, the nights
    D+1 .. T-1 are owed - none for a morning pick-up."""
    return max(0, int(today_ord) - int(since_day) - 1)


def _set_blob(conn, iid, blob):
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": json.dumps(blob)})


def stable_horse(conn, pid, loc_id, item_id):
    """Leave a horse of his for the night. -> {"ok", "reason", "paid", "name", "keeper"}. Refused,
    nothing moved: no open stabling with its keeper; not his horse (or already kept); a short purse."""
    place, why = open_place(conn, loc_id)
    if not place:
        return {"ok": False, "reason": why}
    row = _one(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                     "RETURN i.name, i.blob", {"p": pid, "i": item_id})
    if not row:
        return {"ok": False, "reason": "You hold no such horse."}
    blob = _blob(row[1])
    if not _is_horse(blob) or blob.get("livery"):
        return {"ok": False, "reason": "That is not a horse of yours to stable."}
    if purse.balance(conn, (purse.CHAR, pid)) < STABLE_PENCE:
        return {"ok": False, "reason": f"A night's keep is {STABLE_PENCE}d, and your purse is short."}
    keeper = place["keeper"]
    moved = purse.transfer(conn, (purse.CHAR, pid), (purse.CHAR, keeper), STABLE_PENCE,
                           "a horse stabled for the night")
    if moved != STABLE_PENCE:
        return {"ok": False, "reason": "The stablemaster could not take your coin."}
    day = _today_ord(conn)
    blob["livery"] = {"owner": pid, "sid": place["sid"], "town": place["town_name"], "since_day": day}
    _set_blob(conn, item_id, blob)
    _move_owner(conn, item_id, keeper)
    return {"ok": True, "reason": "", "paid": STABLE_PENCE, "name": row[0] or "A riding horse",
            "keeper": keeper}


def keep_through_siege(conn, pid, town_id):
    """The lord slips out of a besieged place on foot (PLAN_SALLY, user 11-19): his horses stay. With a Stables
    and its Stablemaster in the town they go into livery there through stable_horse's own record (blob `livery`, the
    keeper's OWNS_ITEM edge) - with NO night's fee paid, none being his to pay at a postern; collect_horse still
    asks the nights owed. Where the town has no Stables and keeper the horses simply stay on his own edges (he can
    collect nothing, nothing is owed): kept, no fee. -> the number put in livery."""
    sid, _kind = _find_town_stabling(conn, town_id, allow_inn=False)
    keeper = _keeper_in(conn, sid, "Stablemaster") if sid else None
    if not keeper:
        return 0
    trow = _one(conn, "MATCH (p:LocationNode {id: $p}) RETURN coalesce(p.name, '')", {"p": town_id or ""})
    town_name = str(trow[0] if trow else "")
    day = _today_ord(conn)
    n = 0
    for h in horses_of(conn, pid, today_ord=day):
        row = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": h["item_id"]})
        blob = _blob(row[0]) if row else {}
        blob["livery"] = {"owner": pid, "sid": sid, "town": town_name, "since_day": day}
        _set_blob(conn, h["item_id"], blob)
        _move_owner(conn, h["item_id"], keeper)
        n += 1
    return n


def collect_horse(conn, pid, loc_id, item_id, *, allow_closed=False):
    """Take a stabled horse back; dead/vacant keeper or small-port hold pays county folk (`to=None`, OI-933)."""
    row = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.name, i.blob", {"i": item_id})
    blob = _blob(row[1]) if row else {}
    lv = blob.get("livery")
    place = place_at(conn, loc_id)
    if not place:
        if (row and _is_horse(blob) and isinstance(lv, dict) and lv.get("owner") == pid
                and lv.get("port_hold") and _resolve_port_town(conn, loc_id)[0] == lv.get("sid")):
            place = {"kind": "docks", "sid": lv["sid"], "town_id": lv["sid"], "keeper": None}
        else:
            return {"ok": False, "reason": "There are no stables here."}
    elif not allow_closed and (shut := _closed_word(conn, place)):
        return {"ok": False, "reason": shut}
    if not row or not _is_horse(blob) or not isinstance(lv, dict) or lv.get("owner") != pid:
        return {"ok": False, "reason": "That is not a horse of yours in this keeping."}
    if lv.get("sid") != place["sid"] and not (lv.get("port_hold") and lv.get("sid") == place["town_id"]):
        return {"ok": False, "reason": "You left that horse at another stabling."}
    nights, owed = _livery_fee(lv, _today_ord(conn))
    if owed:
        if purse.balance(conn, (purse.CHAR, pid)) < owed:
            return {"ok": False, "reason": f"{nights} night{'s' if nights != 1 else ''} are owed, {owed}d, and your purse is short."}
        dst = (purse.CHAR, place["keeper"]) if place["keeper"] else None
        if purse.transfer(conn, (purse.CHAR, pid), dst, owed, "a horse's keep at the stables") != owed:
            return {"ok": False, "reason": "The stablemaster could not take your coin."}
    blob.pop("livery", None); _set_blob(conn, item_id, blob)
    _move_owner(conn, item_id, pid)
    return {"ok": True, "reason": "", "paid": owed, "nights": nights, "name": row[0] or "A riding horse"}


def state_for(conn, pid, loc_id):
    """What the stabling offers, for the client's panel: enriched with horse_meta fields."""
    place = place_at(conn, loc_id)
    docks_only = False
    if not place:
        place = _docks_hire_place(conn, loc_id)
        if not place:
            return {"here": False}
        docks_only = True
    if docks_only:
        closed = ""
        shut = ""
    else:
        closed = _closed_word(conn, place)
        if not place["keeper"]:
            shut = ("No stablemaster is about." if place["kind"] == "stables"
                    else "The innkeeper is not about to see to a horse.")
        else:
            shut = closed
    today = _today_ord(conn)
    kept, away = [], []
    for h in livery_of(conn, pid, today_ord=today):
        if h["sid"] == place["sid"] or (h.get("port_hold") and h["sid"] == place["town_id"]):
            kept.append(h)
        else:
            away.append({**h, "town": h.get("stable_town") or ""})
    is_open = not shut
    return {"here": True, "open": is_open, "can_collect": not bool(closed),
            "can_stable": (is_open and not docks_only), "can_hire": is_open,
            "reason": shut, "town": place["town_name"], "name": place["name"], "kind": place["kind"],
            "fee": STABLE_PENCE, "hire_deposit": HIRE_DEPOSIT_D, "hire_rate": HIRE_RATE_D,
            "horses": horses_of(conn, pid, today_ord=today), "kept": kept, "elsewhere": away,
            "purse": int(purse.balance(conn, (purse.CHAR, pid)))}


def ensure_starter_horse(conn, pid):
    """Idempotently seed 1 physical `riding_horse` ItemNode for a landed living player (latched)."""
    if conn is None or not pid:
        return {"ok": False, "seeded": False, "reason": "missing_player", "item_id": None}
    pid_s = str(pid)
    if not _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                      "WHERE coalesce(c.is_dead, false) = false RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid_s}):
        return {"ok": False, "seeded": False, "reason": "unlanded", "item_id": None}
    from db import finance_engine as fe
    st = fe._load_state(conn)
    granted = st.setdefault("starter_horse_granted", {})
    if pid_s in granted:
        prev = granted.get(pid_s)
        return {"ok": True, "seeded": False, "reason": "already_granted", "item_id": prev if isinstance(prev, str) else None}
    if existing := (horses_of(conn, pid_s) or livery_of(conn, pid_s)):
        granted[pid_s] = existing[0]["item_id"]; fe._save_state(conn, st)
        return {"ok": True, "seeded": False, "reason": "already_has_horse", "item_id": existing[0]["item_id"]}
    item_id = f"item_starter_horse_{pid_s}"
    if _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": item_id}):
        item_id = f"item_starter_horse_{uuid.uuid4().hex[:10]}"
    blob = stamp_horse_blob(
        {"good_key": "riding_horse", "starter_horse": True,
         "prov": {"starter": True, "day": _today_ord(conn)}},
        item_id, breed="rouncy", primary=True,
    )
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                 {"id": item_id, "n": "A riding horse", "v": 240, "b": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"p": pid_s, "i": item_id})
    granted[pid_s] = item_id; fe._save_state(conn, st)
    return {"ok": True, "seeded": True, "reason": "seeded", "item_id": item_id}
