"""Wild POI witching network: Swamp Witch's Hut population/vacancy, claimable
wild hideouts, biome/POI witching simples, and dusk/full-moon rites (W1B).
"""
import datetime, json, random, zlib
from db import challenge, open_country as oc, trade_catalog as tc, workplace

RUIN_REFIT_COST = 60
RUIN_HIDEOUT_KINDS = frozenset({"Overgrown Ruins", "Watchtower Ruin", "Cave Entrance"})
CABIN_HIDEOUT_KINDS = frozenset({"Hunter's Cabin", "Shepherd's Hut", "Alpine Cabin", "Fishing Shack"})
MOONLIT_RITE_KINDS = ("Burial Mound", "Overgrown Ruins", "Swamp Witch's Hut")
WITCH_SIMPLES = ("wild_simples", "fen_nightshade", "grave_moss")
SIMPLE_BY_KIND = {
    "Swamp Witch's Hut": ("fen_nightshade",), "Peat Bog": ("fen_nightshade",),
    "Burial Mound": ("grave_moss",), "Ancient Battlefield": ("grave_moss",),
    "Overgrown Ruins": ("grave_moss", "wild_simples"),
    "Cave Entrance": ("wild_simples",), "Hunter's Cabin": ("wild_simples",),
}
SIMPLE_BY_BIOME = {"Wetlands": ("fen_nightshade",), "Forest": ("wild_simples",)}
_STARTER_CRAFTS = (("herbal_remedy", "Herbal Remedy", 8), ("ward_charm", "Ward Charm", 10))

def _rows(conn, q, p=None): return workplace._rows(conn, q, p)
def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None
def _blob(raw): return raw if isinstance(raw, dict) else workplace._blob(raw)
def _crc(key): return zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF
def _has_witch(traits): return any(str(t).strip().lower() == "witch" for t in (traits or ()))

def configure(conn):
    """Ensure GameState.witch_state exists outside any txn (cached per conn)."""
    if conn is None or conn.__dict__.get("_sov_ddl_witch_state"): return
    try:
        if "witch_state" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            conn.execute("ALTER TABLE GameState ADD witch_state STRING DEFAULT ''")
    except Exception as exc: print(f"[witch_pois] configure skipped: {exc}")
    conn.__dict__["_sov_ddl_witch_state"] = True

def load_witch_state(conn):
    configure(conn)
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.witch_state")
        return _blob(row[0]) if row else {}
    except Exception: return {}

def save_witch_state(conn, data):
    configure(conn)
    conn.execute("MATCH (g:GameState) SET g.witch_state = $s",
                 {"s": json.dumps(data if isinstance(data, dict) else {}, separators=(",", ":"))})

def _char_info(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.hidden_traits, []), "
                   "coalesce(c.roles, []), coalesce(c.is_dead, false), coalesce(c.gold, 0)", {"id": str(cid)})
    return None if not r else {"hidden": [str(x) for x in (r[0] or [])], "roles": [str(x) for x in (r[1] or [])],
                               "dead": bool(r[2]), "gold": int(r[3] or 0)}

def is_witch_character(conn, cid):
    info = _char_info(conn, cid)
    return bool(info and not info["dead"] and _has_witch(info["hidden"]))

def _mint_item(conn, cid, iid, name, value, blob):
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                 {"id": str(iid), "n": str(name), "v": int(value), "b": json.dumps(blob if isinstance(blob, dict) else {}, separators=(",", ":"))})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": str(cid), "i": str(iid)})

def _pick_station_room(conn, sid):
    rooms = _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.z_level, r.blob ORDER BY r.z_level, r.id", {"id": str(sid)})
    indoor = [str(r[0]) for r in rooms if _blob(r[2]).get("room_role") != "wild"]
    return indoor[0] if indoor else (str(rooms[0][0]) if rooms else "")

def _non_player_occ(conn, sid):
    return [w for w in workplace.workers_or_located(conn, sid) if "Player" not in (w.get("roles") or ())]

def populate_swamp_witch_hut(conn, building_id, current_date=None, *, ensure_ddl=True):
    """Mint a deterministic elder wise-woman for a Swamp Witch's Hut (refuses if vacant)."""
    sid = str(building_id)
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.blob", {"id": sid})
    if not row or _blob(row[1]).get("witch_hut_vacant"): return None
    from db.sleep_assign import ensure_sleep_assignments
    if workplace.is_workplace_occupied(conn, sid):
        ensure_sleep_assignments(conn, sid)
        occ = workplace.workers_or_located(conn, sid)
        return occ[0]["id"] if occ else None
    from db import placeholder_generator as pg, religion, skills
    from db.physique import SECULAR
    if ensure_ddl: skills.ensure_schema(conn); workplace.ensure_schema(conn)
    if current_date is None:
        dr = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        current_date = dr[0] if (dr and dr[0]) else datetime.date(1066, 3, 1)
    if isinstance(current_date, datetime.datetime): current_date = current_date.date()
    rng = random.Random(_crc(f"{sid}|swamp_witch"))
    cid = next((c for s in range(32) if _one(
        conn, "MATCH (c:Character {id: $id}) RETURN c.id",
        {"id": (c := "ch_%08x" % _crc(f"swamp_witch|{sid}" if not s else f"swamp_witch|{sid}|{s}"))}) is None), None)
    if cid is None: return None
    age = 48 + (_crc(f"{sid}|witch_age") % 25)
    dob, name = pg.generate_dob(age, current_date, rng=rng), f"{rng.choice(pg.FEMALE_NAMES)} {rng.choice(pg.PEASANT_SURNAMES)}"
    sheet = pg.landmark_keeper_sheet(sid, age, "Female", current_date)
    if not _has_witch(sheet["hidden_traits"]): sheet["hidden_traits"] = list(sheet["hidden_traits"]) + ["Witch"]
    try: faith = religion.roll_faith(religion.county_faith(conn, sid), f"staff|{sid}", urban=False)
    except Exception: faith = "rel_catholic"
    pg.insert_placeholder_char(conn, cid, name, dob, "Female", roles=["Resident", "Wise Woman", "Herbalist"],
                               religion_id=faith or SECULAR, **sheet)
    if faith: religion.follow(conn, cid, faith)
    target_learn = 12 + (_crc(f"{sid}|witch_learn") % 5)
    if (ensure_ddl or skills._has_new_cols(conn)) and (cur := skills.skill_of(conn, cid, "learning")) < target_learn:
        skills.add_skill(conn, cid, "learning", target_learn - cur, why="swamp_witch")
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)", {"c": cid, "s": sid})
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $s", {"c": cid, "s": sid})
    workplace.set_workplace(conn, cid, sid, role="Wise Woman")
    ensure_sleep_assignments(conn, sid)
    day_ord = current_date.toordinal()
    for gk in WITCH_SIMPLES:
        _mint_item(conn, cid, f"item_sw_{_crc(f'{cid}|{gk}'):08x}", tc.good_name(gk), tc.good_price(gk), {"good_key": gk, "prov": {"found": sid, "day": day_ord}})
    for craft_id, cname, price in _STARTER_CRAFTS:
        _mint_item(conn, cid, f"item_sw_{_crc(f'{cid}|{craft_id}'):08x}", cname, price, {"kind": "witch_item", "craft": craft_id, "maker": cid, "potency": 1.0, "bound_to": "", "sympathetic": False, "full_moon": False})
    return cid

def handle_hut_vacancy(conn, vacated_cid, building_id, now_min=0):
    """Promote a living apprentice/witch at the hut, or mark `witch_hut_vacant`."""
    sid, vcid = str(building_id), str(vacated_cid or "")
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.blob", {"id": sid})
    if not row: return {"status": "missing", "successor_cid": None, "vacant": False, "building_id": sid}
    blob = _blob(row[1])
    if vcid and workplace.workplace_of(conn, vcid) == sid: workplace.clear_workplace(conn, vcid)
    for cand in _non_player_occ(conn, sid):
        cid = str(cand["id"])
        if cid == vcid: continue
        info = _char_info(conn, cid)
        rlow = " ".join(info["roles"]).lower() if info else ""
        if info and not info["dead"] and (_has_witch(info["hidden"]) or any(w in rlow for w in ("apprentice", "wise woman", "herbalist"))):
            roles = [r for r in info["roles"] if "apprentice" not in r.lower()]
            roles += [a for a in ("Resident", "Wise Woman", "Herbalist") if a not in roles]
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cid, "r": roles})
            workplace.anchor_home(conn, cid, sid, assign_bed=True)
            workplace.set_workplace(conn, cid, sid, role="Wise Woman")
            if blob.pop("witch_hut_vacant", None) is not None:
                conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": sid, "b": json.dumps(blob)})
            return {"status": "inherited", "successor_cid": cid, "vacant": False, "building_id": sid}
    blob["witch_hut_vacant"], blob["vacated_min"] = True, int(now_min or 0)
    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": sid, "b": json.dumps(blob)})
    return {"status": "vacant", "successor_cid": None, "vacant": True, "building_id": sid}

def can_claim_hideout(conn, cid, struct_id):
    """Check whether witch `cid` may claim `struct_id` as a hidden brew-house."""
    sid, cid = str(struct_id), str(cid)
    fail = lambda msg, kind="", cost=0: {"ok": False, "reason": msg, "cost": cost, "kind": kind, "room_id": ""}
    info = _char_info(conn, cid)
    if not info or info["dead"] or not _has_witch(info["hidden"]): return fail("Only a witch may claim a wild hideout.")
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.blob", {"id": sid})
    if not row or row[1] != "Structure": return fail("There is no shelter here to claim.")
    blob, kind = _blob(row[2]), oc.kind_of(_blob(row[2]), row[0]) or ""
    ex = (load_witch_state(conn).get("hideouts") or {}).get(sid)
    if isinstance(ex, dict) and ex.get("owner_cid"):
        if str(ex["owner_cid"]) == cid: return fail("You have already claimed this shelter.", kind)
        if (oi := _char_info(conn, ex["owner_cid"])) and not oi["dead"]:
            return fail("Another witch already holds this shelter.", kind)
    if kind == "Swamp Witch's Hut":
        if not blob.get("witch_hut_vacant") and _non_player_occ(conn, sid): return fail("This hut still has its mistress.", kind)
        cost = 0
    elif kind in RUIN_HIDEOUT_KINDS: cost = RUIN_REFIT_COST
    elif kind in CABIN_HIDEOUT_KINDS:
        if _non_player_occ(conn, sid): return fail("This cabin is still inhabited.", kind)
        cost = RUIN_REFIT_COST
    else: return fail("This place cannot serve as a witch's hideout.", kind)
    if info["gold"] < cost: return fail(f"Refitting this shelter takes {cost} pence.", kind, cost)
    return {"ok": True, "reason": "", "cost": cost, "kind": kind, "room_id": _pick_station_room(conn, sid)}

def claim_hideout(conn, cid, struct_id, now_min=0):
    """Claim an emptied Swamp Witch's Hut or wild ruin/cabin in GameState.witch_state."""
    sid, cid = str(struct_id), str(cid)
    v = can_claim_hideout(conn, cid, sid)
    if not v["ok"]: return {**v, "struct_id": sid}
    room_id = v["room_id"]
    if not room_id:
        from db.generate_on_demand import ensure_structure_interior
        ensure_structure_interior(conn, sid)
        room_id = _pick_station_room(conn, sid)
    cost = int(v["cost"])
    if cost > 0:
        from db import deeds, location_chain, purse
        cty = location_chain.county_of_location(conn, sid) or deeds.county_of_place(conn, sid) or deeds._home_county(conn, cid) or ""
        d_ord = max(1, int(now_min or 0) // 1440) if int(now_min or 0) >= 1440 else None
        moved = purse.transfer(conn, (purse.CHAR, cid), (purse.FOLK, cty), cost, f"refit hideout: {v['kind']}", day_ord=d_ord) if cty else 0
        if moved < cost:
            moved = purse.transfer(conn, (purse.CHAR, cid), None, cost, f"refit hideout: {v['kind']}", day_ord=d_ord)
        if moved < cost:
            return {**v, "ok": False, "reason": f"Refitting this shelter takes {cost} pence.", "struct_id": sid}
    st = load_witch_state(conn)
    st.setdefault("hideouts", {})[sid] = {"owner_cid": cid, "room_id": room_id, "claimed_min": int(now_min or 0), "kind": v["kind"]}
    save_witch_state(conn, st)
    return {"ok": True, "reason": "", "cost": cost, "kind": v["kind"], "struct_id": sid, "room_id": room_id}

def is_hideout_station(conn, room_id, cid=None):
    """True when `room_id` belongs to a Swamp Witch's Hut or claimed hideout."""
    if conn is None or not room_id: return False
    rid, hideouts = str(room_id), load_witch_state(conn).get("hideouts") or {}
    row = _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
                     "WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob ORDER BY s.id LIMIT 1", {"r": rid})
    entry = hideouts.get(str(row[0])) if row else None
    if entry is None:
        entry = next((v for v in hideouts.values() if isinstance(v, dict) and str(v.get("room_id") or "") == rid), None)
    if isinstance(entry, dict) and entry.get("owner_cid"):
        return cid is None or str(entry["owner_cid"]) == str(cid)
    return bool(row and oc.kind_of(_blob(row[2]), row[1]) == "Swamp Witch's Hut")

def forage_simples_for(place):
    kind = (place or {}).get("kind") or ""
    return SIMPLE_BY_KIND[kind] if kind in SIMPLE_BY_KIND else SIMPLE_BY_BIOME.get((place or {}).get("biome") or "", ())

def _owned_blobs(conn, cid):
    return [_blob(r[0]) for r in _rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                                             "WHERE i.blob <> '' RETURN i.blob ORDER BY i.id", {"c": str(cid)})]

def actor_forage_profile(conn, cid):
    info, blobs = _char_info(conn, cid) or {"hidden": []}, _owned_blobs(conn, cid)
    has_h = any(b.get("kind") == "book" and b.get("book_key") == "book_herbal" for b in blobs)
    if not has_h:
        try:
            from db import books
            has_h = "book_herbal" in books.books_read_of(conn, cid) or books.progress_of(conn, cid).get("book_herbal", 0) > 0
        except Exception: pass
    try: from db import skills; learn = int(skills.skill_of(conn, cid, "learning"))
    except Exception: learn = 0
    return {"is_witch": _has_witch(info["hidden"]), "has_herbal": has_h, "learning": learn, "has_simples": any(b.get("good_key") in WITCH_SIMPLES for b in blobs)}

def bonus_forage_items(place, band, key, profile, *, full_moon=False):
    pool = forage_simples_for(place) if band in ("success", "partial_success") else ()
    if not pool: return []
    is_w, has_h = bool(profile.get("is_witch")), bool(profile.get("has_herbal"))
    kind, biome = (place or {}).get("kind") or "", (place or {}).get("biome") or ""
    if not (is_w or has_h):
        if kind not in SIMPLE_BY_KIND and biome != "Wetlands": return []
        prob = 0.50 if kind in ("Swamp Witch's Hut", "Burial Mound") else (0.35 if band == "success" else 0.20)
    else:
        prob = (1.0 if full_moon else 0.85) if band == "success" else (0.85 if full_moon else 0.60)
    if challenge.h01(f"{key}|witch_simple") >= prob: return []
    pick = pool[int(challenge.h01(f"{key}|witch_pick") * len(pool)) % len(pool)]
    return [{"good_key": pick, "bad": False} for _ in range(2 if (is_w and full_moon and band == "success") else 1)]

def can_perform_moonlit_rite(conn, cid):
    if conn is None or not cid: return False
    p = actor_forage_profile(conn, cid)
    return bool(p["is_witch"] or p["has_herbal"] or p["learning"] >= 8 or p["has_simples"])

def _witness_awake(conn, cid, room_id, now_min):
    """True when living soul `cid` is conscious/awake (not collapsed, unconscious/drowsy, or asleep in bed)."""
    now_i = int(now_min or 0)
    if now_i <= 0:
        try:
            import world_clock
            d, m = world_clock.read_clock(conn)
            now_i = (d.toordinal() * 1440 + int(m or 0)) if d is not None else 0
        except Exception:
            now_i = 0
    cols = conn.__dict__.get("_sov_wp_char_cols")
    if cols is None:
        try: cols = frozenset(r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *"))
        except Exception: cols = frozenset()
        conn.__dict__["_sov_wp_char_cols"] = cols
    if "collapsed_until" in cols:
        cr = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.collapsed_until, 0)", {"c": str(cid)})
        if cr and int(cr[0] or 0) > now_i:
            return False
    try:
        from db import temp_traits_engine as tte
        if {"Unconscious", "Drowsy"} & {str(t.get("trait") or "") for t in tte.get_active_temp_traits(conn, str(cid), now_i)}:
            return False
    except Exception:
        pass
    try:
        if room_id and _one(conn, "MATCH (:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode {id: $r}) RETURN r.id", {"c": str(cid), "r": str(room_id)}):
            from db import sneak_state
            m = sneak_state._member(conn, str(cid))
            if m and sneak_state._observer_state(m, (now_i % 1440) // 60, datetime.date.fromordinal(max(1, now_i // 1440)).isoformat()).get("asleep"):
                return False
    except Exception:
        pass
    return True

def non_witch_witnesses(conn, cid, room_id, locations, now_min=0):
    if not room_id: return []
    out = []
    for o, r in sorted((locations or {}).items()):
        ocid = str(o)
        if ocid == str(cid) or r != room_id:
            continue
        info = _char_info(conn, ocid)
        if not info or info["dead"] or _has_witch(info["hidden"]):
            continue
        if _witness_awake(conn, ocid, room_id, now_min):
            out.append(ocid)
    return out

def record_moonlit_rite(conn, cid, place, day_ord, full_moon, band, witnesses=(), *, room_id="", now_min=0):
    cid, st = str(cid), load_witch_state(conn)
    rec = st.setdefault("rites", {}).setdefault(cid, {"count": 0, "full_moon": 0, "last_day": 0, "places": []})
    if band in ("success", "partial_success"):
        rec["count"] = int(rec.get("count", 0)) + 1
        rec["full_moon"] = int(rec.get("full_moon", 0)) + (1 if full_moon else 0)
        rec["last_day"] = int(day_ord)
        if place["kind"] not in rec["places"]: rec["places"].append(place["kind"])
        save_witch_state(conn, st)
    wits = [str(w) for w in (witnesses or ()) if w and str(w) != cid]
    deed_id = ""
    if wits:
        try:
            from db import witch_law as wl
            eff_now = int(now_min or 0) or (int(day_ord or 1) * 1440 + 23 * 60)
            eff_rm = str(room_id or (place or {}).get("sid") or "")
            deed_id = wl.record_witch_deed(conn, "witch_craft", cid, witnesses=wits, room_id=eff_rm,
                                           facts=("witch", "dark", "moonlit_rite"), now_min=eff_now) or ""
        except Exception as exc:
            print(f"[witch_pois] moonlit_rite witness deed skipped: {exc}")
    return {"full_moon": bool(full_moon), "band": band, "witnesses": wits, "deed_id": deed_id,
            "rites_completed": int(rec.get("count", 0)), "is_witch": is_witch_character(conn, cid)}
