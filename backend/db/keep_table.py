"""Keep table state, cellar wine bottles, drink sources & pouring (Epic S1b-A)."""
import json, math, uuid, zlib
from db import econ, outfit_store, room_items, trade_catalog as tc, wardrobe

BOTTLE_GOODS, BOTTLE_CUPS = tc.BOTTLE_GOODS, tc.BOTTLE_CUPS
CUP_CASK_DRAIN, STASH_CASK_DRAIN = 0.02, round(1.0 / 12.0, 2)
DINING_ROLES = frozenset({"great_hall", "servants_hall", "dining", "dining_room", "dining_hall", "banquet_hall", "refectory", "hall"})
CELLAR_ROLES = frozenset({"wine_cellar", "buttery", "cellar_store", "cellar", "brewhouse"})
_DINING_WORDS = ("great hall", "servants' hall", "servants hall", "dining", "banquet", "refectory")
_MEAL_EXTRA_ROLES = frozenset({"tavern", "taproom", "common_room", "inn", "alehouse", "kitchen", "mess", "cottage", "guard_room", "guardhouse", "barracks", "quarters"})
_MEAL_EXTRA_WORDS = ("tavern", "taproom", "common room", "alehouse", "inn", "kitchen", "mess", "cottage", "guard room", "guardhouse", "barracks", "quarters")
_SACRED_WORDS = ("chapel", "nave", "church", "sanctuary", "crypt", "oratory", "shrine", "altar")
_DISHES = {
    "feast": ("roast venison, white bread", "roast capon, manchet bread", "spiced boar, fine pies", "glazed duck, honeyed bread"),
    "normal": ("roast venison, dark bread", "mutton stew, dark bread", "salted herring, rye bread", "roast pork, oat bread"),
    "rations": ("thin pottage, barley bread", "oat gruel, stale bread", "turnip broth, coarse bread"),
}
_CELLAR_WORDS = ("wine cellar", "buttery", "cellar", "brewhouse")
_CELLAR_PREF = ("wine_cellar", "buttery", "cellar_store", "cellar")
_SEED_KINDS = ("wine_bottle", "spiced_wine", "honey_mead", "strong_cordial")
_TABLE_LABELS = {"empty": "Bare board", "rations": "Lean rations", "normal": "Laid board", "feast": "Feast board"}
_rows = outfit_store._rows

def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None

def _now_min(conn, now_min=None):
    if now_min is not None and int(now_min) > 0: return int(now_min)
    try:
        from db import drama_engine as de
        return int(de.now_abs(conn) or 0)
    except Exception: return 0

def _fort_of_room(conn, room_id):
    try:
        from db import location_chain
        return str(location_chain.fort_of_location(conn, str(room_id)) or "") if (conn and room_id) else ""
    except Exception: return ""

def _room_info(conn, room_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.name, ''), coalesce(l.blob, '')", {"id": str(room_id)}) if (conn and room_id) else None
    if not row: return "", "", ""
    return str(row[0] or "").strip().lower(), str((wardrobe._parse_blob(row[1]) or {}).get("room_role") or "").strip().lower(), _fort_of_room(conn, room_id)

def is_dining_room(conn, room_id):
    nm, role, _ = _room_info(conn, room_id)
    return bool(role in DINING_ROLES or any(w in nm for w in _DINING_WORDS))

def room_allows_meal(conn, room_id):
    """True only in dining halls, kitchens, taverns/common rooms — never chapels, naves, or chambers."""
    if not conn or not room_id: return True
    nm, role, _ = _room_info(conn, room_id)
    if not nm and not role: return True
    if any(w in nm or w in role for w in _SACRED_WORDS): return False
    if role in DINING_ROLES or role in _MEAL_EXTRA_ROLES or any(w in nm for w in _DINING_WORDS + _MEAL_EXTRA_WORDS): return True
    try:
        from db import venue_menu as vm
        return bool(vm.venue_here(conn, str(room_id))[0])
    except Exception: return False

def meal_dish(conn, fort_id=None, room_id=None, now_min=None) -> str:
    """Concrete ~5-word medieval dish grounded in live table_state_of."""
    ts = table_state_of(conn, fort_id=fort_id, room_id=room_id, now_min=now_min)
    st = ts.get("state") or "normal"
    if st == "empty":
        return "mutton stew, dark bread, and small ale" if (not fort_id and not _fort_of_room(conn, room_id)) else ""
    nm = _now_min(conn, now_min)
    pool = _DISHES.get(st, _DISHES["normal"])
    food = pool[zlib.crc32(f"{fort_id or room_id or ''}|{nm // 1440}|{(nm % 1440) // 360}|{st}".encode()) % len(pool)]
    if st == "feast": drink = "spiced wine" if ts.get("has_wine") else ("small ale" if ts.get("has_ale") else "water")
    elif st == "rations": drink = "small ale" if ts.get("has_ale") else "water"
    else: drink = "small ale" if ts.get("has_ale") else ("table wine" if ts.get("has_wine") else "water")
    return f"{food}, and {drink}"

def room_meal_header(conn, room_id, truths=None, *, now_min=None, fort_id=None) -> str:
    """One compact room-level meal header naming the dish, replacing 8x per-soul repetition."""
    if not room_id or not room_allows_meal(conn, room_id): return ""
    if truths is not None and not any((t.get("state") or {}).get("meal") for t in truths.values()): return ""
    dish = meal_dish(conn, fort_id=fort_id, room_id=room_id, now_min=now_min)
    return f"THE BOARD — laid with {dish}; the room is midway through a meal." if dish else ""

def is_cellar_room(conn, room_id):
    nm, role, _ = _room_info(conn, room_id)
    return bool(role in CELLAR_ROLES or any(w in nm for w in _CELLAR_WORDS))

def _is_bottle(b):
    return isinstance(b, dict) and (b.get("kind") == "drink_bottle" or str(b.get("good_key") or "") in BOTTLE_GOODS)

def _cups_of(b):
    return max(0, int(b["cups_left"])) if (isinstance(b, dict) and b.get("cups_left") is not None) else int(BOTTLE_CUPS.get(str((b or {}).get("good_key") or ""), 4))

def mint_bottle(conn, good_key="wine_bottle", *, owner_cid="", room_id=None, spot="table", now_min=0, name=None, extra=None):
    """Mint a physical ItemNode bottle (all STRING cols set; Kuzu Law #10) and optionally place it."""
    gk, iid = str(good_key or "wine_bottle"), f"btl_{uuid.uuid4().hex[:12]}"
    cups, label = int(BOTTLE_CUPS.get(gk, 4)), str(name or (tc.good_name(gk) if gk in BOTTLE_GOODS else "Jug of ale"))
    blob = {"kind": "drink_bottle", "good_key": gk, "cups_left": cups, "cups_max": cups,
            "kept": str(room_id) if room_id else outfit_store.CARRIED,
            "carrier": None if room_id else (str(owner_cid) if owner_cid else None), **(extra or {})}
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: $bn, blob: $b})",
                 {"id": iid, "n": label, "v": int(tc.good_price(gk) if gk in BOTTLE_GOODS else 2), "bn": gk, "b": json.dumps(blob, separators=(",", ":"))})
    if owner_cid:
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": str(owner_cid), "i": iid})
    if room_id:
        room_items.place_item(conn, iid, str(room_id), spot=spot, by_cid=str(owner_cid or ""), now_min=int(now_min or 0))
    return iid

def table_state_of(conn, fort_id=None, room_id=None, now_min=None) -> dict:
    """Live keep table state from active_feast, besieged_at, barn food/ale/wine & shortfall."""
    fid = str(fort_id or (_fort_of_room(conn, room_id) if room_id else "") or "")
    if conn is None or not fid:
        return {"state": "empty", "has_ale": False, "has_wine": False, "label": _TABLE_LABELS["empty"], "feast_active": False}
    if now_min is not None and int(now_min) >= 1440:
        day_ord = int(now_min) // 1440
    else:
        dr = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        day_ord = dr[0].toordinal() if dr and dr[0] and hasattr(dr[0], "toordinal") else 0
    fin, econ_st, siege = {}, {}, None
    try:
        from db import finance_engine as fe
        fin = fe._load_state(conn) or {}
    except Exception: pass
    try: econ_st = econ.load(conn)
    except Exception: pass
    try:
        from db import war_leaguer as wl
        siege = wl.besieged_at(conn, fid, day_ord=day_ord)
    except Exception: pass
    af = (fin.get("active_feast") or {}).get(fid)
    feast_active = bool(isinstance(af, dict) and int(af.get("day") or -1) == day_ord)
    food_pd, has_ale, has_wine = econ.barn_food_pd(econ_st, fid), econ.barn_has_ale(econ_st, fid), econ.barn_has_wine(econ_st, fid)
    shortfall_pd = int((fin.get("barn_shortfall") or {}).get(fid) or 0)
    shortfall = shortfall_pd > 0 and food_pd < shortfall_pd
    if feast_active: state = "feast"
    elif (siege and (siege.get("larder_empty") or int(siege.get("days_left") or 0) <= 0)) or food_pd <= 0: state = "empty"
    elif (siege and str(siege.get("ration_tier") or "full") in ("half", "scraping")) or shortfall: state = "rations"
    else: state = "normal"
    return {"state": state, "has_ale": bool(has_ale), "has_wine": bool(has_wine), "label": _TABLE_LABELS[state], "feast_active": feast_active}

def find_cellar_room(conn, fort_id):
    rows = _rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode {type: 'Structure'})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) RETURN r.id, r.name, r.blob ORDER BY r.id", {"f": str(fort_id)})
    ranked = []
    for rid, rname, rblob in rows:
        role, nm = str((wardrobe._parse_blob(rblob) or {}).get("room_role") or "").strip().lower(), str(rname or "").strip().lower()
        rk = _CELLAR_PREF.index(role) if role in _CELLAR_PREF else (0 if "wine cellar" in nm else (1 if "buttery" in nm else (2 if "cellar" in nm else None)))
        if rk is not None: ranked.append((rk, str(rid)))
    return min(ranked)[1] if ranked else None

def seed_cellar_bottles(conn, fort_id, now_min=0) -> list[str]:
    """Lazily bottle 1-4 physical wine/cordial bottles in cellar from wine_cask, deducting STASH_CASK_DRAIN per bottle."""
    if conn is None or not fort_id: return []
    room_id = find_cellar_room(conn, fort_id)
    if not room_id: return []
    existing = [it for it in room_items.items_in_room(conn, room_id) if it.get("visual_kind") in BOTTLE_GOODS]
    ids = [it["id"] for it in existing]
    minted_n = 0
    with econ.ECON_LOCK:
        est = econ.load(conn)
        wine_u = econ.barn_stock(est, str(fort_id), "wine_cask")
        if wine_u < STASH_CASK_DRAIN: return ids
        want = min(4, max(1, int(math.ceil(wine_u))))
        need = want - len(ids)
        if need <= 0: return ids
        can_mint = min(need, int(math.floor(wine_u / STASH_CASK_DRAIN + 1e-9)))
        for _ in range(max(0, can_mint)):
            if econ.barn_take(est, str(fort_id), "wine_cask", STASH_CASK_DRAIN, conn=conn) > 0.0:
                minted_n += 1
            else:
                break
        if minted_n <= 0: return ids
        econ.save(conn, est)
    try:
        from db import household_roles
        lord = str(household_roles.lord_of_keep(conn, fort_id) or "")
    except Exception: lord = ""
    have, nm = {it.get("visual_kind") for it in existing}, _now_min(conn, now_min)
    for gk in ([k for k in _SEED_KINDS if k not in have] + list(_SEED_KINDS))[:minted_n]:
        ids.append(mint_bottle(conn, gk, owner_cid=lord, room_id=room_id, spot="table", now_min=nm, extra={"cellar_fort": str(fort_id)}))
    return ids

def drink_source_in_room(conn, actor_cid, room_id, locations=None):
    """Real drink source: venue -> carried bottle -> placed bottle -> table jug -> cellar cask."""
    rid = str(room_id or ((locations or {}).get(actor_cid) if actor_cid else "") or "")
    if conn is None or not rid: return None
    try:
        from db import venue_menu as vm
        sid, prof = vm.venue_here(conn, rid)
        if sid and (vm.item_available(conn, sid, "ale_cup")[0] or vm.item_available(conn, sid, "wine_cup")[0]):
            return {"source": "venue", "venue_id": sid, "kind": "ale", "label": (prof or {}).get("sign_name") or "the tavern"}
    except Exception: pass
    if actor_cid and outfit_store.has_column(conn, "ItemNode", "blob"):
        for iid, iname, raw in _rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id, i.name, i.blob ORDER BY i.id", {"c": str(actor_cid)}):
            b = wardrobe._parse_blob(raw)
            if _is_bottle(b) and not isinstance(b.get("placed"), dict) and b.get("kept") in (None, "", outfit_store.CARRIED) and _cups_of(b) > 0:
                gk = str(b.get("good_key") or "wine_bottle")
                return {"source": "carried_bottle", "item_id": iid, "good_key": gk, "name": iname or gk, "cups_left": _cups_of(b), "kind": gk}
    placed = [it for it in room_items.items_in_room(conn, rid) if it.get("visual_kind") in BOTTLE_GOODS and int(it.get("cups_left", 1) or 0) > 0]
    if placed:
        it = min(placed, key=lambda e: (e.get("owner_cid") != str(actor_cid or ""), e["id"]))
        gk = str(it.get("good_key") or it.get("visual_kind") or "wine_bottle")
        return {"source": "placed_bottle", "item_id": it["id"], "good_key": gk, "name": it.get("label") or gk,
                "cups_left": int(it.get("cups_left", 1)), "owner_cid": it.get("owner_cid") or "", "kind": gk}
    nm, rrole, fid = _room_info(conn, rid)
    if fid and is_dining_room(conn, rid):
        ts = table_state_of(conn, fid, room_id=rid)
        if ts["has_ale"]: return {"source": "table_jug", "fort_id": fid, "kind": "ale", "good": "ale_cask", "label": "table ale jug", "table_state": ts}
        if ts["feast_active"] and ts["has_wine"]: return {"source": "table_jug", "fort_id": fid, "kind": "wine", "good": "wine_cask", "label": "feast wine flagon", "table_state": ts}
    if fid and (rrole == "kitchen" or "kitchen" in nm):
        est = econ.load(conn)
        if econ.barn_stock(est, fid, "ale_cask") > 0.0:
            return {"source": "kitchen_cask", "fort_id": fid, "kind": "ale", "good": "ale_cask", "label": "kitchen ale jug"}
    if fid and is_cellar_room(conn, rid):
        est = econ.load(conn)
        for cg, dk in ((("wine_cask", "wine"), ("ale_cask", "ale")) if rrole == "wine_cellar" else (("ale_cask", "ale"), ("wine_cask", "wine"))):
            if econ.barn_stock(est, fid, cg) > 0.0: return {"source": "cellar_cask", "fort_id": fid, "kind": dk, "good": cg, "label": f"{dk} cask"}
    return None

def _note_fast(conn, cid, res, *, now_min=None, reason="drank_while_fasting", witnesses=None):
    if conn and cid and isinstance(res, dict) and res.get("ok"):
        try:
            from db import confession as _cf_kt
            d = (int(now_min) // 1440) if (now_min is not None and int(now_min) >= 1440) else None
            if (brk := _cf_kt.break_fast(conn, cid, day=d, reason=reason, witnesses=witnesses)).get("broke"):
                res.update(fast_broken=True, broken_vow_deed_ids=list(brk["deed_ids"]))
        except Exception: pass
    return res

def record_meal(conn, actor_cid, room_id=None, *, now_min=None, locations=None, witnesses=None) -> dict:
    """Check active penance fasts when `actor_cid` eats at a keep table."""
    return _note_fast(conn, actor_cid, {"ok": True, "actor_cid": str(actor_cid or ""), "room_id": str(room_id or ""), "fast_broken": False, "broken_vow_deed_ids": []}, now_min=_now_min(conn, now_min), reason="ate_while_fasting", witnesses=witnesses)

def _draw_bottle(conn, actor_cid, room_id, item_id):
    row = _one(conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.name, i.blob, o.id", {"i": str(item_id)})
    if not row: return {"ok": False, "reason": "That bottle is gone."}
    iname, b, owner = row[0], wardrobe._parse_blob(row[1]) or {}, str(row[2] or "")
    pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
    if not _is_bottle(b) or not ((pl and pl.get("room") == str(room_id)) or (not pl and owner == str(actor_cid or ""))):
        return {"ok": False, "reason": "That bottle is not at hand."}
    cups, gk = _cups_of(b), str(b.get("good_key") or "wine_bottle")
    if cups <= 0:
        room_items.destroy_item(conn, item_id); return {"ok": False, "reason": "The bottle is empty."}
    rem = cups - 1
    room_items.destroy_item(conn, item_id) if rem <= 0 else room_items._mutate_blob(conn, item_id, lambda d: d.update(cups_left=rem))
    return {"ok": True, "source": "placed_bottle" if pl else "carried_bottle", "item_id": str(item_id), "good_key": gk,
            "name": iname or gk, "kind": "ale" if gk in ("honey_mead", "ale_jug") else "wine",
            "cups_left": rem, "destroyed": rem <= 0, "cups": 2 if gk == "strong_cordial" else 1}

def draw_drink(conn, actor_cid, room_id, kind="ale", item_id=None, locations=None, source_pref=None, *, check_fast=True) -> dict:
    """Draw 1 cup from a real drink source (bottle, table jug, cellar cask, or venue).
    `source_pref` ('table_jug' | 'cellar_cask') pins explicit prop clicks so they never drain carried/placed bottles."""
    rid = str(room_id or ((locations or {}).get(actor_cid) if actor_cid else "") or "")
    if conn is None or not rid: return {"ok": False, "reason": "There is nothing here to drink."}
    if item_id: return _note_fast(conn, actor_cid, _draw_bottle(conn, actor_cid, rid, item_id)) if check_fast else _draw_bottle(conn, actor_cid, rid, item_id)
    src = None
    if source_pref == "table_jug":
        _, _, fid = _room_info(conn, rid)
        if fid and is_dining_room(conn, rid):
            ts = table_state_of(conn, fid, room_id=rid)
            want_w = "wine" in str(kind or "").strip().lower()
            if want_w and ts["feast_active"] and ts["has_wine"]:
                src = {"source": "table_jug", "fort_id": fid, "kind": "wine", "good": "wine_cask", "table_state": ts}
            elif ts["has_ale"]:
                src = {"source": "table_jug", "fort_id": fid, "kind": "ale", "good": "ale_cask", "table_state": ts}
            elif ts["feast_active"] and ts["has_wine"]:
                src = {"source": "table_jug", "fort_id": fid, "kind": "wine", "good": "wine_cask", "table_state": ts}
        if not src: return {"ok": False, "reason": "The jugs on the board stand dry."}
    elif source_pref == "cellar_cask":
        _, rrole, fid = _room_info(conn, rid)
        if fid and is_cellar_room(conn, rid):
            est0 = econ.load(conn)
            order = (("wine_cask", "wine"), ("ale_cask", "ale")) if ("wine" in str(kind or "").lower() or rrole == "wine_cellar") else (("ale_cask", "ale"), ("wine_cask", "wine"))
            for cg, dk in order:
                if econ.barn_stock(est0, fid, cg) > 0.0:
                    src = {"source": "cellar_cask", "fort_id": fid, "kind": dk, "good": cg}; break
        if not src: return {"ok": False, "reason": "The casks stand dry."}
    else:
        src = drink_source_in_room(conn, actor_cid, rid, locations=locations)
    if not src:
        return {"ok": False, "reason": "The jugs on the board stand dry." if is_dining_room(conn, rid) else ("The casks stand dry." if is_cellar_room(conn, rid) else "There is nothing to drink here.")}
    if src["source"] in ("carried_bottle", "placed_bottle"): res = _draw_bottle(conn, actor_cid, rid, src["item_id"])
    elif src["source"] == "venue": res = {"ok": True, "source": "venue", "venue_id": src["venue_id"], "kind": str(kind or "ale"), "cups": 1}
    else:
        fid, want = src["fort_id"], str(kind or src["kind"]).strip().lower()
        pref = "wine_cask" if "wine" in want else ("ale_cask" if "ale" in want else src["good"])
        if src["source"] in ("table_jug", "kitchen_cask") and pref == "wine_cask" and not (src.get("table_state") or {}).get("feast_active"): pref = src["good"]
        with econ.ECON_LOCK:
            est = econ.load(conn)
            good = pref if econ.barn_stock(est, fid, pref) > 0.0 else src["good"]
            took = econ.barn_take(est, fid, good, CUP_CASK_DRAIN, conn=conn)
            if took <= 0.0: return {"ok": False, "reason": "The casks stand dry."}
            econ.save(conn, est)
        dk = "wine" if good == "wine_cask" else "ale"
        res = {"ok": True, "source": src["source"], "fort_id": fid, "good": good, "kind": dk, "name": dk, "taken": took, "cups": 1}
    return _note_fast(conn, actor_cid, res) if check_fast else res

def offer_drink_to(conn, giver_cid, receiver_cid, room_id, item_id=None, locations=None, now_min=None) -> dict:
    """Pour 1 cup from giver's real source in room and serve it to receiver_cid (live & present; venues bill Player)."""
    if not giver_cid or not receiver_cid or giver_cid == receiver_cid: return {"ok": False, "reason": "There is no one to pour a cup for."}
    rid = str(room_id or (locations or {}).get(giver_cid) or (locations or {}).get(receiver_cid) or "")
    if not rid: return {"ok": False, "reason": "There is nowhere to pour a cup here."}
    if locations is not None and str(locations.get(receiver_cid) or "") != rid: return {"ok": False, "reason": "They are not in the room."}
    rr = _one(conn, "MATCH (c:Character {id: $i}) RETURN c.name, coalesce(c.is_dead, false)", {"i": str(receiver_cid)})
    if not rr or bool(rr[1]): return {"ok": False, "reason": "They cannot take a cup."}
    gr = _one(conn, "MATCH (c:Character {id: $i}) RETURN c.name, c.roles", {"i": str(giver_cid)})
    g_is_player = bool(gr and "Player" in (gr[1] or ()))
    drawn = draw_drink(conn, giver_cid, rid, item_id=item_id, locations=locations, check_fast=False)
    if not drawn.get("ok"): return {"ok": False, "reason": drawn.get("reason") or "There is nothing at hand to pour."}
    bill = None
    if drawn.get("source") == "venue" and g_is_player:
        from db import venue_menu as vm
        sid = drawn.get("venue_id")
        cand = ("wine_cup", "ale_cup") if drawn.get("kind") == "wine" else ("ale_cup", "wine_cup")
        vkey = next((k for k in cand if vm.item_available(conn, sid, k)[0]), None)
        if not vkey: return {"ok": False, "reason": "The house is out of drink."}
        bill = vm.charge(conn, giver_cid, rid, vkey, n=1, locations=locations, sid=sid)
        if bill is None or not bill.get("ok"): return {"ok": False, "reason": (bill or {}).get("reason") or "The house refuses the cup."}
        vm._deduct_service(conn, sid, vkey, n=1)
        drawn["kind"] = "wine" if vkey == "wine_cup" else "ale"
    nm = _now_min(conn, now_min)
    from db import affect, needs
    got = needs.drink(conn, receiver_cid, nm, cups=int(drawn.get("cups") or 1), source="offered_drink")
    affect.comfort(conn, receiver_cid, "cup", now_min=nm)
    gname, rname, dw = (gr[0] if gr and gr[0] else "Someone"), (rr[0] or "Someone"), ("wine" if drawn.get("kind") == "wine" else "ale")
    narr = (f"You buy a cup of {dw} for {rname}. The house takes {bill['price_text']}." if bill
            else f"You pour a cup of {dw} and hand it to {rname}.")
    return _note_fast(conn, receiver_cid, {"ok": True, "giver_cid": giver_cid, "receiver_cid": receiver_cid, "source": drawn.get("source"), "kind": dw, "item_id": drawn.get("item_id"),
            "paid": int(bill["paid"]) if bill else 0, "cups": got.get("cups"), "trait": got.get("trait"),
            "narration": narr, "message": narr, "history_line": f"*{gname} pours a cup of {dw} and hands it to {rname}.*"}, now_min=nm, witnesses=[giver_cid])

def stock_solar_stash(conn, lord_cid, room_id, good_key="wine_bottle", now_min=None) -> dict:
    """Draw 1/12 cask from seat barn under ECON_LOCK and mint/place a bottle in room_id."""
    gk = str(good_key or "wine_bottle")
    if gk not in BOTTLE_GOODS: return {"ok": False, "reason": "That is not a bottle to lay up."}
    fid = _fort_of_room(conn, room_id) if room_id else ""
    if not fid and lord_cid:
        try:
            from db import post_engine
            fid = str(post_engine.place_of_char(conn, lord_cid) or "")
        except Exception: fid = ""
    if not fid or not room_id: return {"ok": False, "reason": "You are not in a keep."}
    cask = tc.RETAIL_OF.get(gk, "wine_cask")
    with econ.ECON_LOCK:
        est = econ.load(conn)
        if econ.barn_stock(est, fid, cask) < STASH_CASK_DRAIN:
            return {"ok": False, "reason": "The wine cellar stands dry." if cask == "wine_cask" else "The ale casks stand dry."}
        took = econ.barn_take(est, fid, cask, STASH_CASK_DRAIN, conn=conn)
        if took <= 0.0: return {"ok": False, "reason": "The cellar stands dry."}
        econ.save(conn, est)
    iid = mint_bottle(conn, gk, owner_cid=str(lord_cid or ""), room_id=str(room_id), spot="table", now_min=_now_min(conn, now_min))
    return {"ok": True, "item_id": iid, "good_key": gk, "fort_id": fid, "room_id": str(room_id), "cask": cask, "taken": took,
            "message": f"A {tc.good_name(gk).lower()} is laid up on the table."}
