"""Witchcraft 8-craft brewing, delivery, room wards/poppets, daily hex tick & divination."""
import datetime, json, uuid, zlib
import world_clock
from db import (
    affect, challenge, conditions, death_engine, deeds, location_chain,
    memory_gen, needs, outfit_store, plots, religion, religion_catalog,
    room_items as RI, sneak_state, temp_traits_engine as tte, wardrobe,
)

FULL_MOON_ILLUM = 0.85
STRICT_FAITH_DARK_STRESS, STRICT_FAITH_DARK_PIETY = 6, 6
BREW_ROOM_ROLES = frozenset({"still_room", "kitchen", "hut"})
BREW_PROPS = ("cauldron", "still", "alembic")
DIVINATION_SITES = ("standing stone", "burial mound", "overgrown ruins", "ruins", "swamp witch", "hut")
CORDIAL_MOD, CORDIAL_DURATION_MIN, CORDIAL_CTYPES = 12, 60, ("persuasion", "extraction")
HEX_ILL_LUCK_PENALTY = -10
_DECOY_OMENS = ("a whisper of secret malice", "a shadowed loyalty", "a concealed grief", "a hidden sickness")
_ING_ALIASES = {"wild_simples": ("wild_simples", "wild simples", "simples"), "herbs": ("herbs", "wild herbs", "bunch of herbs"), "fen_nightshade": ("fen_nightshade", "fen nightshade", "nightshade"), "grave_moss": ("grave_moss", "grave moss")}
CRAFTS = {
    "herbal_remedy": {"name": "Herbal Remedy", "tier": "white", "work_min": 30, "ingredients": (("wild_simples", "herbs"),), "energy": 6, "stress": 0, "piety": 0, "value": 12, "visual_kind": "witch_phial"},
    "sleep_draught": {"name": "Sleep Draught", "tier": "grey", "work_min": 30, "ingredients": (("wild_simples", "herbs"), ("fen_nightshade",)), "energy": 8, "stress": 0, "piety": 0, "value": 16, "visual_kind": "witch_phial"},
    "moon_tea": {"name": "Moon Tea", "tier": "grey", "work_min": 30, "ingredients": (("wild_simples", "herbs"),), "energy": 6, "stress": 0, "piety": 0, "value": 14, "visual_kind": "witch_phial"},
    "ward_charm": {"name": "Woven Herb Ward", "tier": "white", "work_min": 45, "ingredients": (("wild_simples", "herbs"),), "energy": 10, "stress": 0, "piety": 0, "value": 18, "visual_kind": "ward_charm"},
    "slow_poison": {"name": "Slow Poison Phial", "tier": "dark", "work_min": 60, "ingredients": (("fen_nightshade",), ("fen_nightshade",)), "energy": 16, "stress": 10, "piety": 8, "value": 40, "visual_kind": "witch_phial"},
    "hex_poppet": {"name": "Wax Hex Poppet", "tier": "dark", "work_min": 60, "ingredients": (("grave_moss",),), "energy": 18, "stress": 12, "piety": 10, "value": 35, "visual_kind": "hex_poppet"},
    "loose_tongue_cordial": {"name": "Loose-Tongue Cordial", "tier": "dark", "work_min": 45, "ingredients": (("wild_simples", "herbs"), ("fen_nightshade",)), "energy": 14, "stress": 8, "piety": 6, "value": 28, "visual_kind": "witch_phial"},
    "moonlit_divination": {"name": "Moonlit Divination", "tier": "dark", "work_min": 60, "ingredients": (("grave_moss",),), "energy": 14, "stress": 8, "piety": 6, "value": 0, "visual_kind": ""},
}
WHITE_GREY_CRAFTS = tuple(k for k, v in CRAFTS.items() if v["tier"] != "dark")
DARK_CRAFTS = tuple(k for k, v in CRAFTS.items() if v["tier"] == "dark")
_STATE_KEYS = ("hideouts", "covens", "cordials", "hex_penalties", "lethal_hexes", "moon_tea", "poisons", "study")
_HOOKS_DONE, _rows, _one, _h01 = [False], RI._rows, RI._one, challenge.h01
_jdict = lambda raw: dict(raw) if isinstance(raw, dict) else (wardrobe._parse_blob(raw) or {})  # noqa: E731

def _station_jobs():
    try: from db import station_jobs as sj
    except Exception: return None
    if not _HOOKS_DONE[0] and hasattr(sj, "register_hook"):
        sj.register_hook("witchcraft", on_complete=on_complete); _HOOKS_DONE[0] = True
    return sj

def register_hooks(): return _station_jobs() is not None

def configure(conn):
    """Ensure GameState.witch_state exists outside any txn (cached per conn)."""
    if conn is None or conn.__dict__.get("_sov_ddl_witch_state"): return
    try:
        if "witch_state" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            conn.execute("ALTER TABLE GameState ADD witch_state STRING DEFAULT ''")
    except Exception as exc: print(f"[witch_craft] configure skipped: {exc}")
    conn.__dict__["_sov_ddl_witch_state"] = True

def load_witch_state(conn):
    configure(conn)
    row = _one(conn, "MATCH (g:GameState) RETURN g.witch_state")
    data = _jdict(row[0] if row else ""); data.setdefault("v", 1)
    for k in _STATE_KEYS:
        if not isinstance(data.get(k), dict): data[k] = {}
    return data

def save_witch_state(conn, data):
    configure(conn)
    conn.execute("MATCH (g:GameState) SET g.witch_state = $s", {"s": json.dumps(data if isinstance(data, dict) else {}, separators=(",", ":"))})

def is_full_moon(conn, d_ord=None):
    d = world_clock.read_clock(conn)[0] if d_ord is None else (d_ord if isinstance(d_ord, datetime.date) else datetime.date.fromordinal(max(1, int(d_ord))))
    return bool(d is not None and world_clock.moon_illum(d) >= FULL_MOON_ILLUM)

def is_strict_faith(conn, cid):
    rid, _ = religion.religion_of(conn, cid)
    return bool(rid and religion_catalog.get(rid).get("group") in ("christian", "abrahamic"))

def craft_toll(conn, cid, craft_id):
    spec = CRAFTS.get(str(craft_id or "")) or {}
    strict = (spec.get("tier") == "dark") and is_strict_faith(conn, cid)
    return {"energy": int(spec.get("energy") or 0), "stress": int(spec.get("stress") or 0) + (STRICT_FAITH_DARK_STRESS if strict else 0),
            "piety": int(spec.get("piety") or 0) + (STRICT_FAITH_DARK_PIETY if strict else 0), "strict_faith": strict}

def _apply_toll(conn, cid, craft_id, now_min):
    toll = craft_toll(conn, cid, craft_id)
    if toll["energy"] > 0: needs.spend_energy(conn, cid, int(now_min), toll["energy"], why=f"witchcraft:{craft_id}")
    if toll["stress"] > 0: affect.feel(conn, cid, stress=toll["stress"], now_min=int(now_min), tag="witch_craft", why=str(craft_id))
    if toll["piety"] > 0: religion.grant_piety(conn, cid, -toll["piety"], reason=f"witchcraft:{craft_id}")
    return toll

def _room_parent_id(conn, room_id):
    row = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) RETURN p.id ORDER BY p.id LIMIT 1", {"r": str(room_id)})
    return str(row[0]) if row and row[0] else ""

def _room_assets(conn, rid):
    return [str(a[0] or "") for a in _rows(conn, "MATCH (:LocationNode {id: $id})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' RETURN a.name ORDER BY a.id", {"id": rid})]

def _actor_can_craft(conn, cid, now_min):
    """Return (ok, reason): requires living, un-gaoled, un-collapsed, conscious soul."""
    c_id, now_i = str(cid or ""), int(now_min or 0)
    if not c_id or conn is None:
        return False, "invalid_caster"
    cols = conn.__dict__.get("_sov_wc_char_cols")
    if cols is None:
        try: cols = frozenset(r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *"))
        except Exception: cols = frozenset()
        conn.__dict__["_sov_wc_char_cols"] = cols
    proj = ", ".join([
        "c.id",
        "coalesce(c.is_dead, false)" if "is_dead" in cols else "false",
        "coalesce(c.gaoled_until_day, 0)" if "gaoled_until_day" in cols else "0",
        "coalesce(c.collapsed_until, 0)" if "collapsed_until" in cols else "0",
    ])
    row = _one(conn, f"MATCH (c:Character {{id: $c}}) RETURN {proj}", {"c": c_id})
    if not row or bool(row[1]):
        return False, "invalid_caster"
    day_ord = (now_i // 1440) if now_i >= 1440 else (world_clock.read_clock(conn)[0].toordinal() if world_clock.read_clock(conn)[0] else 0)
    if int(row[2] or 0) > day_ord:
        return False, "gaoled"
    try:
        from db import dungeon
        if c_id in set(dungeon.prisoner_cids(conn, [c_id])):
            return False, "gaoled"
    except Exception:
        pass
    if int(row[3] or 0) > now_i:
        return False, "collapsed"
    try:
        if any(str(t.get("trait") or "") == "Unconscious" for t in tte.get_active_temp_traits(conn, c_id, now_i)):
            return False, "unconscious"
    except Exception:
        pass
    return True, ""

def _is_witch(conn, cid):
    from db import witch_pois as wp
    return bool(wp.is_witch_character(conn, cid))

def player_has_craft_affinity(conn, cid):
    """True if `cid` is a witch, studies book_herbal, or carries simples/herbs/witch_items."""
    c_id = str(cid or "")
    if not c_id or conn is None:
        return False
    from db import witch_pois as wp
    prof = wp.actor_forage_profile(conn, c_id)
    if prof.get("is_witch") or prof.get("has_herbal") or prof.get("has_simples"):
        return True
    st_rec = (load_witch_state(conn).get("study") or {}).get(c_id) or {}
    if int(st_rec.get("study_ticks") or 0) > 0 or st_rec.get("read_herbal"):
        return True
    for _iid, iname, raw in _rows(conn, "MATCH (:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id, i.name, i.blob ORDER BY i.id", {"c": c_id}):
        b = _jdict(raw)
        if b.get("placed") or b.get("in_station"):
            continue
        if b.get("kind") == "witch_item" or any(_item_matches_key(iname, b, k) for k in ("wild_simples", "fen_nightshade", "grave_moss", "herbs")):
            return True
    return False

def is_valid_brew_room(conn, room_id, cid=None):
    rid = str(room_id or "")
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name, l.blob", {"id": rid}) if (rid and conn is not None) else None
    if not row: return False
    blob = _jdict(row[1])
    if any(str(blob.get(k) or "").strip().lower() in BREW_ROOM_ROLES for k in ("room_role", "plan_key", "work_role")): return True
    if any(w in str(p).lower() for p in list(blob.get("props") or ()) + _room_assets(conn, rid) for w in BREW_PROPS): return True
    hideouts, pid = load_witch_state(conn).get("hideouts") or {}, _room_parent_id(conn, rid)
    if (rid in hideouts) or (pid in hideouts) or any(str((v or {}).get("room_id") or "") == rid for v in hideouts.values()):
        return True
    try:
        from db import witch_pois as wp
        return bool(wp.is_hideout_station(conn, rid, cid))
    except Exception:
        return False

def _is_divination_site(conn, room_id):
    rid = str(room_id or "")
    if not rid: return False
    texts = _room_assets(conn, rid)
    for lid in (rid, _room_parent_id(conn, rid)):
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name, l.blob", {"id": lid}) if lid else None
        if row:
            b = _jdict(row[1])
            texts.extend(str(x or "") for x in (row[0], b.get("kind"), b.get("landmark_kind"), b.get("room_role"), b.get("plan_key")))
    return any(s in " ".join(texts).lower() for s in DIVINATION_SITES)

def _can_divine_at(conn, room_id, cid, now_min):
    if _is_divination_site(conn, room_id) or is_valid_brew_room(conn, room_id, cid):
        return True
    try:
        from db import wild_menu as wm
        if wm.place_of(conn, room_id) is not None:
            d, m = world_clock.read_clock(conn)
            if now_min and int(now_min) >= 1440:
                d = datetime.date.fromordinal(int(now_min) // 1440); m = int(now_min) % 1440
            if d is not None and world_clock.is_dark(d, m):
                return True
    except Exception:
        pass
    return False

def _item_matches_key(iname, blob, key):
    if blob.get("kind") == "witch_item" or outfit_store.is_garment(blob): return False
    if str(blob.get("good_key") or blob.get("slug") or "").strip().lower() == key: return True
    nm = str(iname or "").strip().lower()
    return any(a == nm or a in nm for a in _ING_ALIASES.get(key, (key,)))

def _match_ingredients(conn, cid, craft_id, *, bound_garment_id=None, target_cid=None):
    rows = _rows(conn, "MATCH (:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id, i.name, i.blob ORDER BY i.id", {"c": str(cid)})
    avail = [(str(i), str(n or ""), _jdict(raw)) for i, n, raw in rows if not _jdict(raw).get("placed") and not _jdict(raw).get("in_station")]
    used, consumed, missing = set(), [], []
    for choices in CRAFTS[craft_id]["ingredients"]:
        hit = next((iid for iid, nm, b in avail if iid not in used and any(_item_matches_key(nm, b, k) for k in choices)), None)
        if hit is None: missing.append("/".join(choices))
        else: used.add(hit); consumed.append(hit)
    sympathetic, eff_target = False, str(target_cid or "")
    if bound_garment_id and craft_id == "hex_poppet":
        bgid = str(bound_garment_id)
        entry = next(((iid, b) for iid, _n, b in avail if iid == bgid), None)
        if not entry or not outfit_store.is_garment(entry[1]) or bgid in wardrobe.worn_item_ids(conn, cid):
            return None, "invalid_bound_garment", False, eff_target
        b = entry[1]
        taken_from = str(b.get("taken_from") or "")
        eff_target = eff_target or taken_from
        wday, tday = int(b.get("washed_day") or 0), int((b.get("prov") or {}).get("day") or 0)
        sympathetic = bool(eff_target and taken_from == eff_target and (bool(RI._stain_of(b)) or wday == 0 or (tday > 0 and wday <= tday)))
        consumed.append(bgid)
    if missing: return None, f"missing_ingredients:{','.join(missing)}", False, eff_target
    return consumed, "", sympathetic, eff_target

def start_craft(conn, cid, craft_id, room_id, now_min, *, bound_garment_id=None, target_cid=None, deliver_to=None):
    """Validate station & ingredients, deduct Energy/Stress/Piety, and enqueue onto station_jobs."""
    cid, craft_id, room_id, now_i = str(cid or ""), str(craft_id or ""), str(room_id or ""), int(now_min or 0)
    if craft_id not in CRAFTS: return {"ok": False, "reason": "unknown_craft"}
    ok_c, why_c = _actor_can_craft(conn, cid, now_i)
    if not ok_c: return {"ok": False, "reason": why_c}
    spec = CRAFTS[craft_id]
    if spec.get("tier") == "dark" and not _is_witch(conn, cid):
        return {"ok": False, "reason": "requires_witch"}
    if not (_can_divine_at(conn, room_id, cid, now_i) if craft_id == "moonlit_divination" else is_valid_brew_room(conn, room_id, cid)):
        return {"ok": False, "reason": "invalid_station"}
    consumed, err, sympathetic, eff_target = _match_ingredients(conn, cid, craft_id, bound_garment_id=bound_garment_id, target_cid=target_cid)
    if err: return {"ok": False, "reason": err}
    sj, fm = _station_jobs(), is_full_moon(conn, now_i // 1440 if now_i >= 1440 else None)
    if sj is None: return {"ok": False, "reason": "station_jobs_unavailable"}
    job = sj.enqueue(conn, room_id, "witchcraft", item_id=f"wjob_{uuid.uuid4().hex[:10]}", owner_cid=cid, return_room=room_id, from_room=room_id, work_min=spec["work_min"], now_min=now_i,
                     meta={"craft": craft_id, "name": spec["name"], "maker": cid, "deliver_to": str(deliver_to or ""), "target_cid": eff_target, "sympathetic": sympathetic, "full_moon": fm})
    if not isinstance(job, dict): return {"ok": False, "reason": "station_full"}
    for iid in consumed: RI.destroy_item(conn, iid)
    return {"ok": True, "job": job, "craft": craft_id, "room_id": room_id, "consumed": consumed, "sympathetic": sympathetic, "target_cid": eff_target, "full_moon": fm, "toll": _apply_toll(conn, cid, craft_id, now_i)}

def on_complete(conn, job, worker, now_min, events_out=None):
    """station_jobs hook: mint completed witch_item with all STRING columns non-NULL."""
    meta = (job or {}).get("meta") or {}
    craft_id, maker = str(meta.get("craft") or ""), str(meta.get("maker") or (job or {}).get("owner_cid") or "")
    room_id, now_i = str((job or {}).get("return_room") or (job or {}).get("from_room") or ""), int(now_min or 0)
    if craft_id not in CRAFTS or not maker: return {"ok": False, "reason": "bad_job"}
    if craft_id == "moonlit_divination":
        return perform_divination(conn, maker, str(meta.get("target_cid") or ""), room_id, now_i)
    deliver_to = str(meta.get("deliver_to") or "")
    recipient = deliver_to if (deliver_to and _alive_hp(conn, deliver_to)[0]) else maker
    spec, symp = CRAFTS[craft_id], bool(meta.get("sympathetic"))
    fm = bool(meta.get("full_moon")) or is_full_moon(conn, now_i // 1440 if now_i >= 1440 else None)
    potency, iid = round((2.0 if symp else 1.0) * (1.25 if fm else 1.0), 2), f"witch_{uuid.uuid4().hex[:12]}"
    blob = {"kind": "witch_item", "craft": craft_id, "maker": maker, "potency": potency, "bound_to": str(meta.get("target_cid") or ""), "sympathetic": symp, "full_moon": fm, "kept": outfit_store.CARRIED, "carrier": recipient}
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: $bn, blob: $b})",
                 {"id": str(iid), "n": str(spec["name"] or "Witching Item"), "v": int(spec["value"]), "bn": str(craft_id), "b": json.dumps(blob, separators=(",", ":"))})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": recipient, "i": str(iid)})
    return {"ok": True, "item_id": iid, "craft": craft_id, "maker": maker, "owner_cid": recipient, "potency": potency, "blob": blob}

def _char_sheet(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), coalesce(c.physical_traits, [])", {"c": str(cid)})
    return {"id": str(cid), "name": str(row[0] or "someone") if row else "someone", "visible_traits": list(row[1] or []) if row else [], "hidden_traits": list(row[2] or []) if row else [], "physical_traits": list(row[3] or []) if row else []}

def _target_awake(conn, target_cid, now_min):
    if {"Drowsy", "Unconscious"} & {str(t.get("trait") or "") for t in tte.get_active_temp_traits(conn, target_cid, int(now_min))}:
        return False
    m = sneak_state._member(conn, target_cid)
    return not (m and sneak_state._observer_state(m, (int(now_min) % 1440) // 60, datetime.date.fromordinal(max(1, int(now_min) // 1440)).isoformat()).get("asleep"))

def _room_bystander_check(conn, actor_cid, room_id, item_id, locations, now_min, events_out, *, skip=()):
    if not room_id or not locations: return None, False, ""
    now_i, fort_id = int(now_min or 0), location_chain.fort_of_location(conn, room_id) or ""
    sneaks, traits = sneak_state.sneaking_now(conn, fort_id), sneak_state._traits_of(conn, actor_cid)
    hour, dkey, aname = (now_i % 1440) // 60, datetime.date.fromordinal(max(1, now_i // 1440)).isoformat(), _char_sheet(conn, actor_cid)["name"]
    for obs in sorted(sneak_state.glance_roster(conn, locations, room_id), key=lambda m: m["cid"]):
        ocid = obs["cid"]
        if ocid in skip or ocid in sneaks: continue
        st = sneak_state._observer_state(obs, hour, dkey)
        rl = sneak_state.room_level_for(conn, room_id, now_i, st, ocid)
        p = sneak_state.sight_chance(st, traits, hour, entry=True, room_level=rl) * (0.5 if actor_cid in sneaks else 1.0)
        if p > 0 and _h01(f"witchsee|{ocid}|{actor_cid}|{item_id}|{now_i}") < p:
            ident = sneak_state.witness_identifies(conn, ocid, actor_cid, room_id=room_id, now_min=now_i, room_level=rl)
            desc = aname if ident else sneak_state.apparent_descriptor(conn, actor_cid)
            sneak_state.catch_sneaker(conn, fort_id, actor_cid, aname, obs, room_id, now_i, events_out, kind="stealing", item_id=item_id, locations=locations, room_level=rl)
            return ocid, bool(ident), desc
    return None, False, ""

def _covert_slip_check(conn, actor_cid, target_cid, craft_id, item_id, room_id, locations, now_min, events_out):
    now_i, fort_id = int(now_min or 0), location_chain.fort_of_location(conn, room_id) or ""
    rl = sneak_state.room_level_for(conn, room_id, now_i, observer_cid=target_cid)
    hooded, sneaking, awake = sneak_state.wears_hood(conn, actor_cid), sneak_state.is_sneaking(conn, actor_cid), _target_awake(conn, target_cid, now_i)
    tier = "easy" if (not awake or rl in ("dark", "pitch")) else ("average" if (sneaking or rl == "dim") else "hard")
    act_s, tgt_s = _char_sheet(conn, actor_cid), _char_sheet(conn, target_cid)
    roll = challenge.roll_challenge(conn, act_s, tgt_s, "sneak", tier, ctx={"now_abs": now_i, "salt": f"wslip:{craft_id}:{item_id}", "apply": False})
    if awake and roll.get("band") in ("partial_failure", "full_failure"):
        ident = sneak_state.witness_identifies(conn, target_cid, actor_cid, room_id=room_id, now_min=now_i, room_level=rl)
        desc = act_s["name"] if ident else sneak_state.apparent_descriptor(conn, actor_cid)
        obs = sneak_state._member(conn, target_cid) or {"cid": target_cid, "name": tgt_s["name"]}
        sneak_state.raise_suspicion(target_cid, actor_cid, now_i)
        ev_id, _ = sneak_state.catch_sneaker(conn, fort_id, actor_cid, act_s["name"], obs, room_id, now_i, events_out, kind="stealing", item_id=item_id, victim_id=target_cid, locations=locations, room_level=rl)
        return {"caught": True, "witness_cid": target_cid, "identified": bool(ident), "descriptor": desc, "escalate": True, "room_level": rl, "hooded": hooded, "event_id": ev_id, "roll": roll}
    wit, ident, desc = _room_bystander_check(conn, actor_cid, room_id, item_id, locations, now_i, events_out, skip={actor_cid, target_cid})
    return {"caught": False, "witness_cid": wit, "identified": bool(ident), "descriptor": desc, "escalate": False, "room_level": rl, "hooded": hooded, "roll": roll}

def use_or_deliver(conn, actor_cid, item_id, target_cid, room_id, locations, now_min, events_out, *, covert=False, disguised=False):
    """Consume, equip, slip, or place a crafted witch_item with real mechanical hooks."""
    actor_cid, item_id, now_i = str(actor_cid or ""), str(item_id or ""), int(now_min or 0)
    ok_a, why_a = _actor_can_craft(conn, actor_cid, now_i)
    if not ok_a: return {"ok": False, "reason": why_a}
    evs, day_ord = (events_out if events_out is not None else []), max(1, now_i // 1440)
    row = _one(conn, "MATCH (:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.name, i.blob", {"c": actor_cid, "i": item_id})
    blob = _jdict(row[1]) if row else {}
    if not row or blob.get("kind") != "witch_item":
        return {"ok": False, "reason": "not_owned_or_invalid"}
    craft, target = str(blob.get("craft") or ""), str(target_cid or actor_cid)
    if craft == "hex_poppet": return place_witch_item(conn, actor_cid, item_id, room_id, "bedside", locations, now_i, evs)
    if craft == "ward_charm":
        if not target_cid and room_id: return place_witch_item(conn, actor_cid, item_id, room_id, "bedside", locations, now_i, evs)
        if not _alive_hp(conn, target)[0]: return {"ok": False, "reason": "invalid_target"}
        if target != actor_cid:
            conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": item_id})
            conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": target, "i": item_id})
        RI._mutate_blob(conn, item_id, lambda d: (d.pop("placed", None), d.update(active_ward=True, kept=outfit_store.CARRIED, carrier=target)))
        return {"ok": True, "delivered": True, "craft": craft, "item_id": item_id, "mode": "worn", "target_cid": target}
    if not _alive_hp(conn, target)[0]: return {"ok": False, "reason": "invalid_target"}
    eff_covert = bool(covert or (craft == "slow_poison" and not disguised and target != actor_cid))
    chk = _covert_slip_check(conn, actor_cid, target, craft, item_id, room_id, locations, now_i, evs) if (eff_covert and target != actor_cid and craft in ("sleep_draught", "slow_poison", "loose_tongue_cordial")) else {"caught": False, "witness_cid": None, "identified": False}
    if chk["caught"]: return {"ok": False, "delivered": False, "craft": craft, "covert": True, **chk}
    out = {"ok": True, "delivered": True, "craft": craft, "target_cid": target}
    if craft == "herbal_remedy":
        out["remedy"] = conditions.apply_herbal_remedy(conn, target, now_i, cure_bonus=min(0.35, 0.25 * float(blob.get("potency") or 1.0)), healer_cid=actor_cid)
    elif craft == "sleep_draught":
        out["covert"] = bool(eff_covert and target != actor_cid)
        if out["covert"]:
            tte.add_temp_trait(conn, target, "Drowsy", 240, now_i, source="witch_craft", severity=1.0, detail="heavy-lidded drowsiness")
            needs.spend_energy(conn, target, now_i, 25, why="sleep_draught")
            out.update(trait="Drowsy", duration_min=240, witness_cid=chk["witness_cid"], identified=chk["identified"])
        else:
            affect.feel(conn, target, stress=-15, now_min=now_i, tag="witch_craft", why="sleep_draught")
            needs.fill(conn, target, now_i, why="sleep_draught", energy=15); out["stress_delta"] = -15
    elif craft == "moon_tea":
        try: from db import lifecycle_engine as lc; preg = lc.pregnancy_of(conn, target, day_ord=day_ord)
        except Exception: preg = None
        if preg and int(preg.get("months") or 0) < 4:
            conn.execute("MATCH (c:Character {id: $id}) SET c.pregnant_due = NULL, c.pregnant_by = '', c.pregnant_since = NULL", {"id": target})
            affect.feel(conn, target, stress=8, now_min=now_i, tag="witch_craft", why="moon_tea"); needs.spend_energy(conn, target, now_i, 12, why="moon_tea")
            out.update(effect="ended_early_pregnancy", until_day=day_ord)
        else:
            st, until_d = load_witch_state(conn), day_ord + 30
            st["moon_tea"][target] = {"until_day": until_d, "at_min": now_i, "by": actor_cid}
            save_witch_state(conn, st); out.update(effect="prevented_conception", until_day=until_d)
        spouse = _one(conn, "MATCH (:Character {id: $c})-[:MARRIED_TO]-(s:Character) WHERE coalesce(s.is_dead, false) = false RETURN s.id ORDER BY s.id LIMIT 1", {"c": target})
        out["spouse_secret"] = bool(spouse and (covert or not locations or locations.get(spouse[0]) != room_id))
    elif craft == "slow_poison":
        doom_off = 4 + (zlib.crc32(f"doom:{item_id}:{target}:{now_i}".encode()) % 4)
        doom_day = day_ord + doom_off
        conditions.add(conn, target, "poison", 3, now_i, source="witch_poison", detail="a creeping, bitter sickness", by=actor_cid, hp_cost=18, doom_day=doom_day)
        st = load_witch_state(conn)
        st["poisons"][target] = {"maker": str(blob.get("maker") or actor_cid), "by": actor_cid, "item_id": item_id, "doom_day": doom_day, "at_min": now_i, "disguised": bool(disguised)}
        save_witch_state(conn, st); out.update(doom_day=doom_day, doom_offset=doom_off, covert=eff_covert, disguised=bool(disguised), witness_cid=chk["witness_cid"], identified=chk["identified"])
        if chk.get("witness_cid") and chk.get("identified"):
            try:
                from db import witch_law as wl
                wl.record_witch_deed(conn, "witch_craft", actor_cid, victim_cid=target, witnesses=(chk["witness_cid"],), room_id=room_id, facts=("witch", "dark", "slow_poison"), now_min=now_i)
            except Exception: pass
    elif craft == "loose_tongue_cordial":
        st, until_m = load_witch_state(conn), now_i + CORDIAL_DURATION_MIN
        st["cordials"][target] = {"mod": CORDIAL_MOD, "by": actor_cid, "until_min": until_m, "ctypes": list(CORDIAL_CTYPES)}
        save_witch_state(conn, st); out.update(mod=CORDIAL_MOD, until_min=until_m, ctypes=list(CORDIAL_CTYPES), witness_cid=chk["witness_cid"], identified=chk["identified"])
    else: return {"ok": False, "reason": "unsupported_craft"}
    RI.destroy_item(conn, item_id); return out

def place_witch_item(conn, actor_cid, item_id, room_id, spot, locations, now_min, events_out):
    """Place a hex_poppet or ward_charm in `room_id` via room_items.place_item."""
    actor_cid, item_id, room_id, now_i = str(actor_cid or ""), str(item_id or ""), str(room_id or ""), int(now_min or 0)
    ok_a, why_a = _actor_can_craft(conn, actor_cid, now_i)
    if not ok_a: return {"ok": False, "reason": why_a}
    row = _one(conn, "MATCH (:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.blob", {"c": actor_cid, "i": item_id})
    blob = _jdict(row[0]) if row else {}
    if not row or blob.get("kind") != "witch_item": return {"ok": False, "reason": "not_owned_or_invalid"}
    craft = str(blob.get("craft") or "")
    wit, ident, desc = _room_bystander_check(conn, actor_cid, room_id, item_id, locations, now_i, events_out if events_out is not None else [], skip={actor_cid}) if craft == "hex_poppet" else (None, False, "")
    res = RI.place_item(conn, item_id, room_id, spot=(spot or "bedside"), by_cid=actor_cid, now_min=now_i)
    if res.get("ok") and craft == "hex_poppet" and wit and ident:
        try:
            from db import witch_law as wl
            wl.record_witch_deed(conn, "witch_hex", actor_cid, victim_cid=str(blob.get("bound_to") or ""), witnesses=(wit,), room_id=room_id, facts=("witch", "dark", "hex_poppet"), now_min=now_i)
        except Exception: pass
    return {"ok": True, "item_id": item_id, "craft": craft, "room_id": room_id, "spot": res["placed"]["spot"], "seen": bool(wit), "witness_cid": wit, "identified": bool(ident), "descriptor": desc} if res.get("ok") else res

def destroy_witch_item(conn, actor_cid, item_id, now_min):
    """Burn/destroy a witch_item and clear any active hex penalty tied to it."""
    res = RI.destroy_item(conn, item_id)
    if not res.get("ok"): return res
    blob = res.get("blob") if isinstance(res.get("blob"), dict) else {}
    craft, hex_cleared = str(blob.get("craft") or ""), False
    if craft == "hex_poppet":
        st = load_witch_state(conn)
        hp = st.get("hex_penalties") or {}
        for k in [k for k, v in hp.items() if str((v or {}).get("item_id") or "") == str(item_id) or (blob.get("bound_to") and k == str(blob["bound_to"]))]:
            hp.pop(k, None); hex_cleared = True
        if hex_cleared: save_witch_state(conn, st)
    return {"ok": True, "item_id": str(item_id), "craft": craft, "hex_cleared": hex_cleared}

def cordial_mod_for(conn, target_cid, ctype, now_min):
    rec = (load_witch_state(conn).get("cordials") or {}).get(str(target_cid or ""))
    return int(rec.get("mod") or 0) if (isinstance(rec, dict) and int(now_min or 0) < int(rec.get("until_min") or 0) and str(ctype or "").lower() in (rec.get("ctypes") or CORDIAL_CTYPES)) else 0

def hex_penalty_for(conn, target_cid):
    rec = (load_witch_state(conn).get("hex_penalties") or {}).get(str(target_cid or ""))
    return int(rec.get("mod") or 0) if isinstance(rec, dict) else 0

def has_moon_tea_active(conn, cid, day_ord):
    rec = (load_witch_state(conn).get("moon_tea") or {}).get(str(cid or ""))
    return bool(isinstance(rec, dict) and int(day_ord or 0) <= int(rec.get("until_day") or 0))

def _alive_hp(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false RETURN c.id, coalesce(c.health, 100)", {"c": str(cid)})
    return (str(row[0]), int(row[1])) if row else (None, 0)

def _resolve_hex_target(conn, room_id, bound_to):
    if bound_to: return _alive_hp(conn, bound_to)
    row = _one(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id, coalesce(c.health, 100) ORDER BY c.id LIMIT 1", {"r": str(room_id)})
    if row: return str(row[0]), int(row[1])
    rrow = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.blob", {"r": str(room_id)})
    for oc in (_jdict(rrow[0]).get("owner_cids") or ()) if rrow else ():
        tcid, hp = _alive_hp(conn, oc)
        if tcid: return tcid, hp
    return None, 0

def daily_hex_tick(conn, d_ord, now_min, events_out=None):
    """Dawn pass over placed hex_poppets: nightmares, wasting, ill-luck, ward detection, fatal hexes."""
    d_i, now_i, evs = int(d_ord or 0), int(now_min or 0), (events_out if events_out is not None else [])
    fm, st = is_full_moon(conn, d_i), load_witch_state(conn)
    st["cordials"] = {k: v for k, v in st["cordials"].items() if int((v or {}).get("until_min") or 0) > now_i}
    st["moon_tea"] = {k: v for k, v in st["moon_tea"].items() if int((v or {}).get("until_day") or 0) >= d_i}
    poppets, warded_rooms, warded_cids = [], set(), set()
    for iid, _n, raw, ow in _rows(conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') CONTAINS '\"witch_item\"' OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.id, i.name, i.blob, o.id ORDER BY i.id"):
        b = _jdict(raw)
        if b.get("kind") != "witch_item": continue
        pl, craft = b.get("placed"), str(b.get("craft") or "")
        if craft == "ward_charm":
            if isinstance(pl, dict) and pl.get("room"): warded_rooms.add(str(pl["room"]))
            elif ow: warded_cids.add(str(ow))
        elif craft == "hex_poppet" and isinstance(pl, dict) and pl.get("room"):
            poppets.append((str(iid), str(pl["room"]), b))
    active_hexes, affected, spotted, fatal = {}, [], [], []
    prow = _one(conn, "MATCH (c:Character) WHERE 'Player' IN coalesce(c.roles, []) RETURN c.id ORDER BY c.id LIMIT 1") if poppets else None
    player_cid = str(prow[0]) if (prow and prow[0]) else ""
    for iid, room_id, b in poppets:
        tcid, cur_hp = _resolve_hex_target(conn, room_id, str(b.get("bound_to") or ""))
        if not tcid: continue
        r_ward, warded = (room_id in warded_rooms), ((room_id in warded_rooms) or (tcid in warded_cids))
        if warded and _h01(f"ward_spot|{iid}|{tcid}|{d_i}") < (0.35 if r_ward else 0.20):
            spotted.append({"item_id": iid, "room_id": room_id, "target_cid": tcid})
            memory_gen.write_moment(conn, tcid, "The herb ward drew my eye to a hidden wax poppet tucked in the room.", 7, now_i)
            if player_cid and tcid == player_cid:
                evs.append("A warded chamber reveals a hidden wax poppet.")
        eff = (2.0 if b.get("sympathetic") else 1.0) * (1.25 if (b.get("full_moon") or fm) else 1.0) * (0.5 if warded else 1.0)
        stress_hit, energy_hit, hp_hit = max(3, int(round(10 * eff))), max(4, int(round(12 * eff))), max(2, int(round(6 * eff)))
        affect.feel(conn, tcid, stress=stress_hit, now_min=now_i, tag="witch_hex", why="nightmares")
        needs.spend_energy(conn, tcid, now_i, energy_hit, why="hex_wasting")
        new_hp = max(0, cur_hp - hp_hit)
        conn.execute("MATCH (c:Character {id: $c}) SET c.health = $h", {"c": tcid, "h": int(new_hp)})
        active_hexes[tcid] = {"mod": int(round(HEX_ILL_LUCK_PENALTY * (0.5 if warded else 1.0))), "item_id": iid, "room_id": room_id, "potency": round(eff, 3), "day": d_i, "warded": warded}
        affected.append({"target_cid": tcid, "item_id": iid, "potency": round(eff, 3), "stress": stress_hit, "hp_hit": hp_hit, "health": new_hp, "warded": warded})
        if new_hp <= 0:
            maker = str(b.get("maker") or "")
            death_engine.request_death(conn, tcid, "illness", at_minute=now_i)
            st["lethal_hexes"][tcid] = {"maker": maker, "item_id": iid, "room_id": room_id, "day": d_i, "at_min": now_i, "cause": "witch_hex", "death_cause": "illness", "sympathetic": bool(b.get("sympathetic"))}
            fatal.append(tcid)
    st["hex_penalties"] = active_hexes
    save_witch_state(conn, st)
    return {"day": d_i, "full_moon": fm, "affected": affected, "spotted": spotted, "fatal": fatal}

def _divination_label(conn, viewer_cid, target_cid, *, lit=True, target_in_room=False):
    """Masked target label for divination prose/memory (never leaks masked/dark/unmet names)."""
    if str(viewer_cid) == str(target_cid):
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": str(target_cid)})
        return str(row[0] or "yourself") if row else "yourself"
    try:
        from db import dressing as _dr, name_knowledge as _nk
        if (not lit and target_in_room) or _nk.is_masked(str(viewer_cid), str(target_cid)):
            return "a stranger in the dark"
        return str((_dr._person(conn, str(viewer_cid), str(target_cid)) or {}).get("label") or "the stranger")
    except Exception:
        return "the stranger"

def perform_divination(conn, cid, target_cid, room_id, now_min, *, lit=True, target_in_room=False):
    """Fallible moonlit divination: witch-gated, masked target label, keyed roll + MemoryNode."""
    cid, target_cid, room_id, now_i = str(cid or ""), str(target_cid or ""), str(room_id or ""), int(now_min or 0)
    ok_c, why_c = _actor_can_craft(conn, cid, now_i)
    if not ok_c: return {"ok": False, "reason": why_c}
    if not _is_witch(conn, cid): return {"ok": False, "reason": "requires_witch"}
    c_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.hidden_traits, [])", {"c": cid})
    t_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.hidden_traits, [])", {"c": target_cid})
    if not c_row or not t_row: return {"ok": False, "reason": "not_found"}
    tname = _divination_label(conn, cid, target_cid, lit=lit, target_in_room=target_in_room)
    t_hid, day_ord = sorted(str(t) for t in (t_row[1] or []) if t), max(1, now_i // 1440)
    fm, site_b = is_full_moon(conn, day_ord), (15 if _is_divination_site(conn, room_id) else 0)
    try: from db import skills as _sk; lrn = int(_sk.skill_of(conn, cid, "learning"))
    except Exception: lrn = 8
    mod = (15 if fm else 0) + site_b + max(0, (lrn - 6) * 2) + (8 if "Witch" in (c_row[1] or ()) else 0)
    key = f"divination|{cid}|{target_cid}|{day_ord}|{room_id}"
    roll, dc = challenge.d100(key), int(challenge.DC_BY_TIER["hard"])
    margin = dc - (roll + mod)
    band = "success" if margin <= 0 else ("partial_success" if margin <= 10 else ("partial_failure" if margin <= 20 else "full_failure"))
    try: act_plots = plots.plots_of(conn, target_cid, active_only=True)
    except Exception: act_plots = []
    try: sec_deeds = deeds.secrets_of(conn, target_cid, limit=5)
    except Exception: sec_deeds = []
    if act_plots: clue_kind, clue_val, real_text = "plot", str(act_plots[0].get("aim") or act_plots[0].get("kind") or "a hidden scheme"), ""
    elif sec_deeds: clue_kind, clue_val, real_text = "secret_deed", str(sec_deeds[0].get("kind") or "a hidden deed"), ""
    elif t_hid: clue_kind, clue_val, real_text = "hidden_trait", t_hid[zlib.crc32(key.encode()) % len(t_hid)], ""
    else: clue_kind, clue_val, real_text = "clear", "", f"The still water stayed calm and unclouded over {tname}."
    if not real_text:
        real_text = (f"In the dark water I glimpsed {tname} weaving a hidden design of {clue_val}." if clue_kind == "plot" else
                     (f"The glass showed a shadowed deed clinging to {tname}: {clue_val.replace('_', ' ')}." if clue_kind == "secret_deed" else
                      f"Beneath {tname}'s outward face, the moonlit water showed a hidden mark: {clue_val}."))
    if band == "success": accurate, quality, clue_text = True, "clear", real_text
    elif band == "partial_success":
        accurate, quality, clue_text = True, "murky", (f"Smoke clouded the bowl over {tname} — a shadow of concealment hangs there, though its shape would not hold." if clue_kind != "clear" else f"The moonlit water trembled over {tname}, faint and hard to judge.")
    elif band == "partial_failure":
        accurate, quality, clue_kind, clue_val, clue_text = False, "ambiguous", "ambiguous", "", f"The moonlit water rippled into broken shapes over {tname}; nothing certain could be read."
    else:
        decoy = _DECOY_OMENS[zlib.crc32((key + "|decoy").encode()) % len(_DECOY_OMENS)]
        accurate, quality, clue_kind, clue_val, clue_text = False, "misleading", "misleading", decoy, f"The dark glass showed a wavering shadow over {tname} — {decoy} — though the surface trembled."
    mem_id = memory_gen.write_moment(conn, cid, clue_text, 6 if band == "success" else 4, now_i, about_id=target_cid)
    return {"ok": True, "caster_cid": cid, "target_cid": target_cid, "band": band, "roll": roll, "mod": mod, "total": roll + mod, "dc": dc, "full_moon": fm, "site_bonus": site_b, "accurate": accurate, "quality": quality, "clue_kind": clue_kind, "clue_value": clue_val, "clue": clue_text, "memory_id": mem_id}

def cast_divination(conn, cid, target_cid, room_id, now_min, *, lit=True, target_in_room=False):
    """Full paid divination rite: enforces witch, alive/free, valid site, consumes grave_moss & applies toll."""
    cid, target_cid, room_id, now_i = str(cid or ""), str(target_cid or ""), str(room_id or ""), int(now_min or 0)
    ok_c, why_c = _actor_can_craft(conn, cid, now_i)
    if not ok_c: return {"ok": False, "reason": why_c}
    if not _is_witch(conn, cid): return {"ok": False, "reason": "requires_witch"}
    if not _can_divine_at(conn, room_id, cid, now_i): return {"ok": False, "reason": "invalid_station"}
    if not _alive_hp(conn, target_cid)[0]: return {"ok": False, "reason": "invalid_target"}
    consumed, err, _symp, _et = _match_ingredients(conn, cid, "moonlit_divination", target_cid=target_cid)
    if err: return {"ok": False, "reason": err}
    res = perform_divination(conn, cid, target_cid, room_id, now_i, lit=lit, target_in_room=target_in_room)
    if not res.get("ok"): return res
    for iid in consumed: RI.destroy_item(conn, iid)
    return {**res, "consumed": consumed, "toll": _apply_toll(conn, cid, "moonlit_divination", now_i)}

_station_jobs()
