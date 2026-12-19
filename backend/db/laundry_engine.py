"""Laundry cycle, laundress memory, jealousy & trait-driven Word (Phase C)."""
from db import dressing, jealousy_heat, outfit_store, room_items as RI, wardrobe

STALL_CAP, ENSURE_CAP_PER_DAY, WORK_MIN = 12, 3, 10
_LAUNDRY_ROLES = ("laundry", "bathhouse", "well_chamber", "courtyard", "kitchen")
_LAUNDRESS_WORDS = ("laundress", "keeper of the linen", "keeper_of_linen")
_VIOLENT_CRIMES = frozenset({"murder", "slaying", "bite", "vampire_bite", "assault"})
_COLLECTED_DAY, _HOOKS_DONE, _rows = {}, [False], outfit_store._rows


def reset_cache():
    _COLLECTED_DAY.clear()


def _station_jobs():
    try:
        from db import station_jobs as sj
    except Exception:
        return None
    if not _HOOKS_DONE[0] and hasattr(sj, "register_hook"):
        try:
            sj.register_hook("laundry", on_complete=on_complete, on_intercept=on_intercept, on_stall=on_stall)
            _HOOKS_DONE[0] = True
        except Exception:
            pass
    return sj


def register_hooks():
    return _station_jobs() is not None


def _fort_context(conn, fort_id, locations=None):
    c1 = _rows(conn, "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) RETURN s.id, s.type ORDER BY s.id", {"f": fort_id})
    rooms = {r[0] for r in c1 if r[1] == "Room"}
    if c1:
        rooms.update(r[0] for r in _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE s.id IN $ids AND r.type = 'Room' RETURN r.id ORDER BY r.id", {"ids": [r[0] for r in c1]}))
    sj, station_room = _station_jobs(), None
    if sj is not None and hasattr(sj, "resolve_station_room"):
        try:
            station_room = sj.resolve_station_room(conn, fort_id, "laundry")
        except Exception:
            pass
    if not station_room and rooms:
        by_r = {}
        for rid, raw in _rows(conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.blob ORDER BY l.id", {"ids": sorted(rooms)}):
            role = str((wardrobe._parse_blob(raw) or {}).get("room_role") or "").strip().lower()
            if role in _LAUNDRY_ROLES:
                by_r.setdefault(role, rid)
        station_room = next((by_r[r] for r in _LAUNDRY_ROLES if r in by_r), None)
    cids = {c for c, loc in (locations or {}).items() if loc in rooms}
    try:
        from db import captain
        cids.update(r[0] for r in captain._seat_residents(conn, fort_id) if r and r[0])
    except Exception:
        pass
    for rel in (("SLEEPS_AT", "LOCATED_IN") if rooms else ()):
        cids.update(r[0] for r in _rows(conn, f"MATCH (c:Character)-[:{rel}]->(r:LocationNode) WHERE r.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id", {"ids": sorted(rooms)}))
    res = [r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"ids": sorted(cids)})] if cids else []
    return rooms, station_room, res


def _queue_garment(conn, station_room, iid, owner_cid, return_room, from_room, b, item_name, now_min):
    sj, job_id = _station_jobs(), f"laundry_{iid}_{int(now_min or 0)}"
    if sj is not None and hasattr(sj, "enqueue"):
        try:
            job = sj.enqueue(conn, station_room, "laundry", item_id=iid, owner_cid=owner_cid, return_room=return_room,
                             from_room=from_room, work_min=WORK_MIN, now_min=int(now_min or 0),
                             meta={"name": item_name, "stain": b.get("stain"), "stain_kind": RI._stain_of(b), "slot": (b.get("values") or {}).get("slot")})
        except Exception:
            return None
        if not isinstance(job, dict) or not job.get("id"):
            return None
        job_id = str(job["id"])
    b["kept"], b["carrier"] = str(station_room), None
    b.pop("placed", None)
    b["in_station"] = {"room": str(station_room), "job_id": job_id,
                       "return_room": str(return_room or outfit_store.CARRIED), "from_room": str(from_room or "")}
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": RI._dump_blob(b)})
    return job_id


def self_wash_garments(conn, cid, item_ids, room_id, now_min, *, locations=None, events_out=None):
    """Self-wash in place at well/stream (homeless / no laundress); blood witness check if seen."""
    ids = RI._norm_ids(item_ids)
    day_ord, washed, blood_hit = max(1, int(now_min or 0) // 1440), [], []
    for iid, iname, raw in (_rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) WHERE i.id IN $ids RETURN i.id, i.name, i.blob ORDER BY i.id", {"c": cid, "ids": ids}) if (cid and ids) else ()):
        b = wardrobe._parse_blob(raw)
        if not b or not outfit_store.is_garment(b):
            continue
        if RI._stain_of(b) == "blood":
            blood_hit.append((iid, iname or "clothes", int((b.get("stain") or {}).get("at_min") or now_min or 0)))
        b.pop("stain", None); b["washed_day"] = day_ord
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": RI._dump_blob(b)})
        washed.append(iid)
    if washed:
        wardrobe._sync_outfit_items(conn, cid, outfit_store.load_outfit(conn, cid) or {}, washed, drop=False)
    witnesses = []
    if blood_hit and room_id and locations:
        try:
            from db import drama_engine as de, sneak_state as sn
            iid, gname, at_m = blood_hit[0]
            for obs in sorted(sn.glance_roster(conn, locations, room_id), key=lambda m: m["cid"]):
                if obs["cid"] != cid:
                    ident = sn.witness_identifies(conn, obs["cid"], cid, room_id=room_id, now_min=int(now_min or 0))
                    who = dressing._person(conn, obs["cid"], cid)["label"] if ident else sn.apparent_descriptor(conn, cid)
                    de._witness_memory(conn, {"id": f"laundry_self_{iid}_{at_m}", "abs_minute": int(now_min or 0), "juiciness": 7,
                                              "subject_id": cid if ident else "", "target_id": "", "room_id": str(room_id)},
                                       {"cid": obs["cid"]}, f"I saw {who} scrubbing bloodstains out of {gname.lower()} at the water.")
                    witnesses.append(obs["cid"])
        except Exception:
            pass
    return {"ok": bool(washed), "washed": washed, "witnesses": witnesses}


def _station_stalled(conn, station_room, residents, now_min, locations):
    sj = _station_jobs()
    if sj is not None and station_room and hasattr(sj, "station_view"):
        try:
            v = sj.station_view(conn, station_room, kind="laundry", now_min=now_min, locations=locations)
            return bool(v.get("stalled")), len(v.get("items") or [])
        except Exception:
            pass
    queued = len(_rows(conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') CONTAINS '\"in_station\"' AND coalesce(i.blob, '') CONTAINS $r RETURN i.id", {"r": str(station_room)})) if station_room else 0
    has_w = any(any(w in " ".join(str(r).lower() for r in (roles or [])) for w in _LAUNDRESS_WORDS)
                for _c, roles in (_rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles", {"ids": residents}) if residents else ()))
    return (not has_w), queued


def _active_last_ids(conn, cid, cache):
    if not cid:
        return frozenset()
    if cid not in cache:
        rec = outfit_store.load_outfit(conn, cid) or {}
        worn = rec.get("worn") if isinstance(rec.get("worn"), dict) else {}
        last = rec.get("last") if isinstance(rec.get("last"), dict) else {}
        cache[cid] = (frozenset(i.get("item_id") for i in last.values() if isinstance(i, dict) and i.get("item_id"))
                      if (last and not worn) else frozenset())
    return cache[cid]


def morning_collect(conn, fort_id, now_min, locations=None, events_out=None):
    """Active fort bubble daily laundry collection (hour >= 6); idempotent per `(fort_id, day_ord)`."""
    sj = _station_jobs()
    if not fort_id or not wardrobe._ready(conn):
        return {"ok": False, "collected": [], "swapped": [], "self_washed": [], "stalled": False}
    if int(now_min or 0) > 0 and ((int(now_min) % 1440) // 60) < 6:
        return {"ok": True, "reason": "too_early", "fort_id": fort_id, "collected": [], "swapped": [], "self_washed": [], "stalled": False}
    day_ord = max(1, int(now_min or 0) // 1440)
    key = (outfit_store._bare_world_key(conn), str(fort_id), day_ord)
    if key in _COLLECTED_DAY:
        return {"ok": True, "already": True, "fort_id": fort_id, "collected": [], "swapped": [], "self_washed": [], "stalled": False}
    if len(_COLLECTED_DAY) > 512:
        _COLLECTED_DAY.clear()
    _COLLECTED_DAY[key] = True
    fort_rooms, station_room, residents = _fort_context(conn, fort_id, locations)
    stalled, queued = _station_stalled(conn, station_room, residents, now_min, locations)
    qcap = int(getattr(sj, "QUEUE_CAP", 24)) if sj is not None else 24
    collected, swapped, self_washed, homes = [], [], [], {c: outfit_store.wardrobe_home(conn, c) for c in residents}
    for cid in residents:
        if dressing._is_player(conn, cid):
            continue
        if station_room and homes.get(cid) != outfit_store.CARRIED:
            continue
        dirty = [i for i, b in wardrobe._owned_blobs(conn, cid).items() if b.get("stain") or wardrobe.is_soiled(b, cid, (b.get("values") or {}).get("slot"), day_ord)]
        if dirty:
            self_washed.extend(self_wash_garments(conn, cid, dirty, (locations or {}).get(cid) or dressing.room_of(conn, cid, locations), now_min, locations=locations, events_out=events_out).get("washed") or [])
    if not station_room:
        return {"ok": True, "fort_id": fort_id, "station_room": None, "collected": collected, "swapped": swapped, "self_washed": self_washed, "stalled": stalled}
    can_q = lambda st: (queued < qcap) and (bool(st) or (not stalled) or (queued < STALL_CAP))  # noqa: E731
    # Priority 1a: stained or soiled floor piles in keep chambers (never clean/active undressed outfit.last)
    last_cache = {}
    for iid, iname, raw, ow in (_rows(conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') STARTS WITH $p AND coalesce(i.blob, '') CONTAINS '\"placed\"' "
                                            "OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.id, i.name, i.blob, o.id ORDER BY i.id", {"p": outfit_store.GARMENT_PREFIX}) if fort_rooms else ()):
        b = wardrobe._parse_blob(raw); pl, st = (b or {}).get("placed") if isinstance(b, dict) else None, bool(RI._stain_of(b))
        ow_c = str(ow or (pl.get("by_cid") if isinstance(pl, dict) else "") or "")
        slot = ((b or {}).get("values") or {}).get("slot") if isinstance(b, dict) else None
        if (isinstance(pl, dict) and pl.get("room") in fort_rooms
                and iid not in _active_last_ids(conn, ow_c, last_cache)
                and (st or wardrobe.is_soiled(b, ow_c, slot, day_ord)) and can_q(st)):
            if _queue_garment(conn, station_room, iid, ow_c, homes.get(ow_c) or outfit_store.wardrobe_home(conn, ow_c) or pl["room"], pl["room"], b, iname or "", now_min):
                collected.append(iid); queued += 1
    # Priority 1b: unworn stained/soiled garments in bedroom chests (incl. player's) + Priority 2: NPC worn swaps
    ensured = 0
    for cid in residents:
        home = homes.get(cid)
        if not home or home == outfit_store.CARRIED:
            continue
        if home in fort_rooms:
            for iid, iname, raw in _rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) WHERE coalesce(i.blob, '') STARTS WITH $p RETURN i.id, i.name, i.blob ORDER BY i.id", {"c": cid, "p": outfit_store.GARMENT_PREFIX}):
                b = wardrobe._parse_blob(raw); st = bool(RI._stain_of(b))
                if b and b.get("kept") == home and not b.get("placed") and not b.get("in_station") and (st or wardrobe.is_soiled(b, cid, (b.get("values") or {}).get("slot"), day_ord)) and can_q(st):
                    if _queue_garment(conn, station_room, iid, cid, home, home, b, iname or "", now_min):
                        collected.append(iid); queued += 1
        if dressing._is_player(conn, cid) or dressing._in_hold(cid):
            continue
        rec = outfit_store.load_outfit(conn, cid) or {}
        worn = rec.get("worn") if isinstance(rec.get("worn"), dict) else {}
        if not worn or (not rec.get("minted") and ensured >= ENSURE_CAP_PER_DAY):
            continue
        if not rec.get("minted"):
            wardrobe.ensure(conn, cid); ensured += 1
            rec = outfit_store.load_outfit(conn, cid) or rec; worn = rec.get("worn") or worn
        owned, new_worn, to_q = wardrobe._owned_blobs(conn, cid), {s: dict(i) for s, i in worn.items() if i}, []
        for slot, inst in list(worn.items()):
            iid = inst.get("item_id"); b = owned.get(iid) if iid else None; st = bool(RI._stain_of(b))
            if b and (st or wardrobe.is_soiled(b, cid, slot, day_ord)) and can_q(st) and (queued + len(to_q) < qcap):
                sp = next((sid for sid, sb in sorted(owned.items()) if sid != iid and (sb.get("values") or {}).get("slot") == slot
                           and sb.get("kept") in (home, outfit_store.CARRIED) and not sb.get("placed") and not sb.get("in_station")
                           and not RI._stain_of(sb) and not wardrobe.is_soiled(sb, cid, slot, day_ord)), None)
                if sp:
                    new_worn[slot] = dict(owned[sp].get("values") or {}, item_id=sp); to_q.append((iid, b))
        if to_q:
            outfit_store.wear(conn, cid, new_worn, station=rec.get("station"), tag=rec.get("tag"), band=rec.get("band"), off_kept=station_room)
            for iid, b in to_q:
                if _queue_garment(conn, station_room, iid, cid, home, home, b, wardrobe._item_name(b.get("values") or {}), now_min):
                    collected.append(iid); swapped.append(iid); queued += 1
    return {"ok": True, "fort_id": fort_id, "station_room": station_room, "collected": collected,
            "swapped": swapped, "self_washed": self_washed, "stalled": stalled}


def drop_in_laundry(conn, cid, station_room_id, item_ids, now_min):
    sj = _station_jobs(); ids = RI._norm_ids(item_ids)
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) WHERE i.id IN $ids RETURN i.id, i.name, i.blob ORDER BY i.id", {"c": cid, "ids": ids}) if (cid and station_room_id and ids) else []
    garms = [(i, n, b) for i, n, raw in rows for b in (wardrobe._parse_blob(raw),) if b and outfit_store.is_garment(b)]
    if not garms:
        return {"ok": False, "reason": "not_owned" if (cid and station_room_id and ids) else "bad_args", "dropped": []}
    if sj is not None:
        cur_items = (sj._load_all(conn).get(str(station_room_id)) or {}).get("items") or []
        cur_ids = {str(x.get("item_id") or "") for x in cur_items}
        free_slots = max(0, int(getattr(sj, "QUEUE_CAP", 24)) - len(cur_items))
        kept_garms, used = [], 0
        for g in garms:
            if g[0] in cur_ids:
                kept_garms.append(g)
            elif used < free_slots:
                kept_garms.append(g); used += 1
        garms = kept_garms
        if not garms:
            return {"ok": False, "reason": "The laundry basket is full.", "dropped": []}
    RI._strip_worn(conn, cid, {g[0] for g in garms}, station_room_id)
    ret = outfit_store.wardrobe_home(conn, cid) or outfit_store.CARRIED
    dropped = [i for i, n, b in garms if _queue_garment(conn, station_room_id, i, cid, ret, str(station_room_id), b, n or "", now_min)]
    if not dropped:
        return {"ok": False, "reason": "The laundry basket is full.", "dropped": []}
    return {"ok": True, "dropped": dropped, "station_room": str(station_room_id),
            "narration": "You drop the garment into the laundry basket." if len(dropped) == 1 else "You drop the clothes into the laundry basket."}


def take_from_laundry(conn, taker_cid, station_room_id, item_ids, now_min, locations=None, events_out=None):
    _station_jobs(); ids = RI._norm_ids(item_ids)
    if not taker_cid or not station_room_id or not ids:
        return {"ok": False, "reason": "bad_args", "taken": []}
    taken, stolen, seen_ev, evs = [], False, None, (events_out if events_out is not None else [])
    for iid, raw, owner in _rows(conn, "MATCH (i:ItemNode) WHERE i.id IN $ids OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.id, i.blob, o.id ORDER BY i.id", {"ids": ids}):
        b = wardrobe._parse_blob(raw)
        if not isinstance((b or {}).get("in_station"), dict) or b["in_station"].get("room") != str(station_room_id):
            continue
        RI._cancel_station_job(conn, b, iid)
        if owner and owner != taker_cid:
            stolen, seen_ev = True, (seen_ev or RI._steal_item(conn, taker_cid, owner, station_room_id, iid, b, now_min, locations, evs))
        b.pop("in_station", None); b.pop("placed", None); b["kept"], b["carrier"] = outfit_store.CARRIED, taker_cid
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": RI._dump_blob(b)})
        taken.append(iid)
    if not taken:
        return {"ok": False, "reason": "not_here", "taken": []}
    narr = "You pull it from the basket." if len(taken) == 1 else "You pull them from the basket."
    return {"ok": True, "taken": taken, "stolen": stolen, "seen": bool(seen_ev), "event_id": seen_ev,
            "caught": (evs[0] if seen_ev and evs else None), "narration": f"{evs[0]} {narr}" if seen_ev and evs else narr}


def on_intercept(conn, job, taker_cid, now_min, events_out=None):
    iid = (job or {}).get("item_id")
    b, _ = RI._mutate_blob(conn, iid, lambda x: x.pop("in_station", None)) if iid else (None, "")
    return {"ok": b is not None, "item_id": iid}


def on_stall(conn, job, now_min, events_out=None):
    """station_jobs stall hook: notify Steward via `word.send_word` once/day (state in station_queues, never Structure.blob)."""
    sj = _station_jobs()
    if sj is None or conn is None or not isinstance(job, dict): return {"ok": False}
    qkey, _ = sj.find_job(conn, job_id=job.get("id")) if job.get("id") else (None, None)
    room_id, data = (sj.base_station_id(qkey) if qkey else str(job.get("from_room") or "")), sj._load_all(conn)
    st = data.get(qkey or room_id); d_ord = max(1, int(now_min or 0) // 1440)
    if not isinstance(st, dict) or not st.get("stalled") or not st.get("items"): return {"ok": False}
    if int(st.get("stall_word_day") or 0) >= d_ord: return {"ok": True, "already": True, "station_room": room_id}
    fort_id = dressing._fort_of_room(conn, room_id) if room_id else ""
    if not fort_id: return {"ok": True, "skipped": "no_fort"}
    st["stall_word_day"] = d_ord; sj._save_all(conn, data); ev_id = None
    try:
        from db import word
        steward, n = word.steward_of(conn, fort_id), len(st["items"])
        ev_id = word.send_word(conn, facts=[f"The keep laundry has stalled with {n} unwashed garment{'s' if n != 1 else ''} and no laundress on duty."], subjects=[steward] if steward else [], origin_id=fort_id, scope=word.HOUSEHOLD, kind="laundry_stall", bearer=steward or None, at_minute=int(now_min or 0), room_id=room_id)
    except Exception: pass
    return {"ok": True, "station_room": room_id, "fort_id": fort_id, "word_id": ev_id}


def pending_stall_matters(conn, pid, day_ord=0) -> list:
    """Stalled keep laundry Matters for forts belonging to `pid` (Wave 2 Matter helper; read-only)."""
    sj, p_s, forts, word, out = _station_jobs(), str(pid or "").strip(), set(), None, []
    if sj is None or conn is None or not p_s: return []
    try: from db import word as _w; word = _w; forts.update([str(s)] if (s := _w.seat_of(conn, p_s)) else ())
    except Exception: pass
    forts.update(str(r[0]) for r in _rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(:TitleNode)-[:CAPITAL_LOCATION]->(:LocationNode)-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) RETURN DISTINCT f.id ORDER BY f.id", {"p": p_s}) if r and r[0])
    for qk, st in sorted((sj._load_all(conn) or {}).items()):
        if not isinstance(st, dict) or st.get("kind") != "laundry" or not st.get("stalled") or not st.get("items"): continue
        room_id = sj.base_station_id(qk); fort_id = dressing._fort_of_room(conn, room_id) if room_id else ""
        if not fort_id or fort_id not in forts: continue
        steward, n = (word.steward_of(conn, fort_id) if word else None), len(st["items"])
        out.append({"id": f"laundry_stall:{room_id}", "kind": "laundry_stall", "category": "household", "fort_id": fort_id, "station_room": room_id, "queued_count": n,
                    "stall_reason": str(st.get("stall_reason") or "no_worker"), "raised_day": max(1, int((st["items"][0].get("stalled_min") or 0) // 1440)) or int(day_ord or 0),
                    "about": [steward] if steward else [], "title": "Keep laundry stalled (no laundress)",
                    "summary": f"The keep laundry has {n} unwashed garment{'s' if n != 1 else ''} waiting with no laundress able to work.",
                    "choices": [{"id": "hire_laundress", "label": "Have the Steward hire a laundress"}, {"id": "defer", "label": "Leave it for now"}]})
    return out


def _should_spread_word(conn, worker_cid, owner_cid, stain_kind, fort_id, jeal_res):
    if not worker_cid or not owner_cid or worker_cid == owner_cid:
        return False, False
    row = RI._one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits", {"c": worker_cid})
    traits = {str(t).strip().lower() for t in ((row[0] or []) + (row[1] or []))} if row else set()
    if "gossip" in traits or ((jeal_res or {}).get("triggered") and jealousy_heat.jealousy_of(conn, worker_cid) >= 60):
        return True, False
    op = RI._one(conn, "MATCH (:Character {id: $a})-[r:OPINION_OF]->(:Character {id: $b}) RETURN coalesce(r.score, 0) ORDER BY r.score ASC LIMIT 1", {"a": worker_cid, "b": owner_cid})
    if (op and int(op[0] or 0) <= -25) or RI._one(conn, "MATCH (:Character {id: $a})-[:IS_RIVAL]-(:Character {id: $b}) RETURN 1 AS x ORDER BY x LIMIT 1", {"a": worker_cid, "b": owner_cid}):
        return True, False
    if "loyal" in traits and stain_kind == "blood":
        try:
            from db import justice_engine as je
            if any(str(c.get("crime") or "").lower() in _VIOLENT_CRIMES for c in (je.open_inquiries(conn, fort_id=fort_id) or []) + (je.open_cases(conn, fort_id=fort_id) or [])):
                return True, True
        except Exception:
            pass
    return False, False


def on_complete(conn, job, worker, now_min, events_out=None):
    """Clear stain, stamp `washed_day`, restore `kept`, write laundress memory, jealousy & Word."""
    iid = (job or {}).get("item_id") or ""
    row = RI._one(conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.name, i.blob, o.id", {"i": iid}) if iid else None
    b = wardrobe._parse_blob(row[1]) if row else None
    if not row or not b or not outfit_store.is_garment(b):
        return {"ok": False, "reason": "not_found" if not row else "not_a_garment"}
    if not isinstance(b.get("in_station"), dict) or b.get("kept") == outfit_store.WORN:
        return {"ok": False, "reason": "no_longer_in_station"}
    iname, owner_cid = row[0], str(row[2] or (job or {}).get("owner_cid") or "")
    worker_cid = worker.get("cid") or worker.get("id") if isinstance(worker, dict) else str(worker or "")
    in_st = b["in_station"]
    station_room = str((job or {}).get("station_id") or in_st.get("room") or "")
    sk, at_min = RI._stain_of(b), int((b.get("stain") if isinstance(b.get("stain"), dict) else {}).get("at_min") or now_min or 0)
    ret = str((job or {}).get("return_room") or in_st.get("return_room") or "") or (outfit_store.wardrobe_home(conn, owner_cid) if owner_cid else None) or outfit_store.CARRIED
    b.pop("stain", None); b.pop("in_station", None); b.pop("placed", None)
    b["washed_day"], b["kept"], b["carrier"] = max(1, int(now_min or 0) // 1440), ret, (owner_cid if ret == outfit_store.CARRIED else None)
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": RI._dump_blob(b)})
    if owner_cid:
        wardrobe._sync_outfit_items(conn, owner_cid, outfit_store.load_outfit(conn, owner_cid) or {}, [iid], drop=False)
    mem_id, jeal_res, word_ev = None, None, None
    if sk and worker_cid and worker_cid != owner_cid:
        p = dressing._person(conn, worker_cid, owner_cid) if owner_cid else {"label": "someone", "known": False}
        poss, gn = dressing.possessive(p["label"], p["known"]), (iname or wardrobe._item_name(b.get("values") or {}) or "garment").strip().lower()
        text = f"In the wash I scrubbed dark bloodstains out of {poss} {gn}." if sk == "blood" else f"In the wash I found {poss} {gn} rumpled and soiled from a tryst."
        try:
            from db import drama_engine as de
            mem_id = f"mem_laundry_{iid}_{at_min}_{worker_cid}"
            de._witness_memory(conn, {"id": f"laundry_{iid}_{at_min}", "abs_minute": int(now_min or 0), "juiciness": 8 if sk == "blood" else 4,
                                      "subject_id": owner_cid, "target_id": "", "room_id": station_room}, {"cid": worker_cid}, text)
        except Exception:
            pass
        if sk == "intimacy" and owner_cid:
            jeal_res = jealousy_heat.on_laundry_intimacy_stain(conn, worker_cid, owner_cid, now_min, stain_at_min=at_min)
        fort_id = dressing._fort_of_room(conn, station_room) if station_room else None
        spread, urgent_loyal = _should_spread_word(conn, worker_cid, owner_cid, sk, fort_id, jeal_res)
        if spread:
            try:
                from db import word
                fact = f"Bloodstained clothes belonging to {word.tok(owner_cid)} came through the laundry." if sk == "blood" else f"Soiled clothes of {word.tok(owner_cid)} set tongues wagging in the laundry."
                word_ev = word.send_word(conn, facts=[fact], subjects=[owner_cid], origin_id=(fort_id or station_room), scope=word.HOUSEHOLD,
                                         kind="laundry_gossip", bearer=worker_cid, at_minute=int(now_min or 0), room_id=station_room, ask_only=(not urgent_loyal))
            except Exception:
                pass
    return {"ok": True, "item_id": iid, "owner_cid": owner_cid, "stain_kind": sk, "return_room": ret, "memory_id": mem_id, "jealousy": jeal_res, "word_id": word_ev}


_station_jobs()
