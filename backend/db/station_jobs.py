"""Reusable station job-queue engine (Phase C: Working Hands & Room Items).

Stores all station queues in `GameState.station_queues` JSON dict (never on
`Structure.blob`, which `trade_engine` rewrites whole from cache).
"""
import json
import uuid

from db import location_chain, roster, workplace

QUEUE_CAP = 24
COMMISSION_WORK_DAY_MIN = 480  # 8 working shift-hours per day (08:00-16:00)

COMMISSION_SHOP_ROLES = {
    "Blacksmith": ("blacksmith", "smith", "armorer", "armourer"),
    "Smithy": ("blacksmith", "smith", "armorer", "armourer"),
    "Tailor": ("tailor", "seamstress"),
    "Draper": ("draper", "tailor"),
    "Mercer": ("mercer", "draper"),
    "Jeweler": ("jeweler", "jeweller", "goldsmith", "silversmith"),
    "Scribe": ("scribe", "scrivener", "clerk", "copyist"),
}

# Declarative station registry. Phase D plug-in shapes (registered when built):
#   "bakery":  {"room_roles": ("bakehouse", "kitchen"), "worker_roles": ("baker",), "work_min": 30, "shift": (4, 14)}
#   "brewery": {"room_roles": ("brewhouse", "buttery"), "worker_roles": ("brewer",), "work_min": 60, "shift": (7, 17)}
#   "kitchen": {"room_roles": ("kitchen",), "worker_roles": ("cook", "under_cook", "kitchen_boy"), "work_min": 20, "shift": (6, 20)}
#   "dairy":   {"room_roles": ("dairy", "larder", "kitchen"), "worker_roles": ("dairymaid", "cook"), "work_min": 25, "shift": (6, 14)}
STATION_REGISTRY = {
    "laundry": {
        "room_roles": ("laundry", "bathhouse", "well_chamber", "courtyard", "kitchen"),
        "worker_roles": ("laundress", "keeper_of_linen"), "work_min": 10,
        "collect_roles": ("chambermaid", "handmaid", "page"), "shift": (8, 16),
    },
    "commission": {
        "room_roles": (), "worker_roles": (), "work_min": COMMISSION_WORK_DAY_MIN,
        "collect_roles": (), "shop_kinds": tuple(COMMISSION_SHOP_ROLES), "shift": (8, 16),
    },
    "witchcraft": {
        "room_roles": ("still_room", "kitchen", "hut"),
        "worker_roles": ("wise_woman", "herbalist", "alchemist", "witch"),
        "work_min": 30, "collect_roles": (), "shift": (0, 24),
    },
    "construction": {
        "room_roles": (), "worker_roles": ("master_of_works", "mason", "carpenter", "labourer", "quarryman", "woodcutter"),
        "work_min": 600, "collect_roles": (), "shift": (7, 17),
    },
    "scriptorium": {
        "room_roles": ("scriptorium",),
        "worker_roles": ("abbot", "monk", "nun", "scribe", "copyist", "hegumen", "madrasa_master",
                         "rosh_yeshiva", "scholar", "dervish", "perfect", "perfecta", "elder_sister", "sister"),
        "work_min": 540, "collect_roles": (), "shift": (8, 17), "hook_mod": "monastery_life",
    },
}

_HOOKS = {}  # kind -> {"on_complete": fn | None, "on_intercept": fn | None, "on_stall": fn | None}
_DEFAULT_HOOK_MODS = {"commission": "db.commissions", "laundry": "db.laundry_engine", "witchcraft": "db.witch_craft", "construction": "db.construction_jobs", "scriptorium": "db.monastery_life"}
_NAMESPACED_KINDS = ("witchcraft", "construction", "scriptorium")


def _rows(conn, q, p=None): return workplace._rows(conn, q, p)
def _jdict(raw): return raw if isinstance(raw, dict) else workplace._blob(raw)


def queue_key(station_id, kind=None):
    """Queue storage key: namespace `witchcraft`/`construction` separately from `laundry`/`commission`."""
    sid = str(station_id or "")
    if not sid:
        return ""
    if "|" in sid:
        return sid
    k = str(kind or "")
    return f"{sid}|{k}" if k in _NAMESPACED_KINDS else sid


def base_station_id(key):
    """Underlying room/structure id from a possibly namespaced queue key."""
    s = str(key or "")
    return s.split("|", 1)[0] if "|" in s else s


def _ensure_default_hooks(kind=None):
    """Lazily register built-in station hooks so offline probes work regardless of import order."""
    kinds = (str(kind),) if kind else tuple(_DEFAULT_HOOK_MODS)
    for k in kinds:
        mod_name = _DEFAULT_HOOK_MODS.get(k)
        if not mod_name or (_HOOKS.get(k) or {}).get("on_complete") is not None:
            continue
        try:
            mod = __import__(mod_name, fromlist=["register_hooks"])
            if hasattr(mod, "register_hooks"):
                mod.register_hooks()
        except Exception:
            pass


def get_hook(kind, name):
    k = str(kind)
    fn = (_HOOKS.get(k) or {}).get(name)
    if fn is None and k in _DEFAULT_HOOK_MODS:
        _ensure_default_hooks(k)
        fn = (_HOOKS.get(k) or {}).get(name)
    return fn


def _now_min(conn):
    try:
        from db import drama_engine
        return int(drama_engine.now_abs(conn))
    except Exception:
        r = _rows(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
        if r and r[0][0] is not None:
            d = r[0][0].date() if hasattr(r[0][0], "date") else r[0][0]
            return d.toordinal() * 1440 + int(r[0][1] or 0)
        return 0


def configure(conn):
    """Ensure GameState.station_queues exists outside any txn (cached per conn)."""
    if conn is None or conn.__dict__.get("_sov_ddl_station_queues"):
        return
    try:
        cols = {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}
        if "station_queues" not in cols:
            conn.execute("ALTER TABLE GameState ADD station_queues STRING DEFAULT ''")
    except Exception as exc:
        print(f"[station_jobs] configure skipped: {exc}")
    conn.__dict__["_sov_ddl_station_queues"] = True


def register_hook(kind, *, on_complete=None, on_intercept=None, on_stall=None):
    """Register lifecycle callbacks for a station kind (breaks import cycles)."""
    slot = _HOOKS.setdefault(str(kind), {"on_complete": None, "on_intercept": None, "on_stall": None})
    if on_complete is not None: slot["on_complete"] = on_complete
    if on_intercept is not None: slot["on_intercept"] = on_intercept
    if on_stall is not None: slot["on_stall"] = on_stall


def _load_all(conn):
    configure(conn)
    try:
        r = _rows(conn, "MATCH (g:GameState) RETURN g.station_queues")
        return _jdict(r[0][0] if r else "")
    except Exception:
        return {}


def _save_all(conn, data):
    configure(conn)
    conn.execute("MATCH (g:GameState) SET g.station_queues = $s",
                 {"s": json.dumps(data if isinstance(data, dict) else {}, separators=(",", ":"))})


def resolve_station_room(conn, fort_id, kind, *, by_role=None):
    """Deterministic station room for `fort_id` (ORDER BY l.id, never great_hall)."""
    chain = (STATION_REGISTRY.get(str(kind)) or {}).get("room_roles") or ()
    if not chain:
        return None
    if by_role is not None:
        return next((min(p) for r in chain if (p := [str(x) for x in (by_role.get(r) or ()) if x])), None)
    if not fort_id or conn is None:
        return None
    rows = _rows(conn, "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(l:LocationNode) "
                       "WHERE b.type = 'Structure' AND l.type = 'Room' RETURN l.id, l.blob ORDER BY l.id", {"fid": str(fort_id)})
    if not rows:
        rows = _rows(conn, "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(l:LocationNode) "
                           "WHERE l.type = 'Room' RETURN l.id, l.blob ORDER BY l.id", {"fid": str(fort_id)})
    pools = {}
    for rid, raw in rows:
        b = _jdict(raw)
        for k in (b.get("room_role"), b.get("plan_key"), b.get("work_role")):
            if k: pools.setdefault(str(k), []).append(str(rid))
        if b.get("room_role") == "inner_court" or b.get("plan_key") == "inner_court":
            pools.setdefault("courtyard", []).append(str(rid))
    return next((pools[r][0] for r in chain if pools.get(r)), None)


def _is_abed_traits(raw):
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
        return any(isinstance(t, dict) and isinstance(t.get("cond"), dict) and bool(t["cond"].get("abed")) for t in (items if isinstance(items, list) else ()))
    except Exception:
        return False


def _filter_free_workers(conn, cands, now_min, *, ignore_sick_cids=None):
    ids = sorted({str(w["cid"]) for w in cands if w.get("cid")})
    if not ids:
        return []
    ignore_sick = {str(x) for x in (ignore_sick_cids or ()) if x}
    cols = conn.__dict__.get("_sov_sj_char_cols")
    if cols is None:
        try: cols = frozenset(r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *"))
        except Exception: cols = frozenset()
        conn.__dict__["_sov_sj_char_cols"] = cols
    day_ord = int(now_min) // 1440
    proj = ", ".join([
        "c.id",
        "coalesce(c.is_dead, false)" if "is_dead" in cols else "false",
        "coalesce(c.gaoled_until_day, 0)" if "gaoled_until_day" in cols else "0",
        "coalesce(c.outlawed, false)" if "outlawed" in cols else "false",
        "coalesce(c.sick_until_day, 0)" if "sick_until_day" in cols else "0",
        "coalesce(c.collapsed_until, 0)" if "collapsed_until" in cols else "0",
        "coalesce(c.temp_traits, '')" if "temp_traits" in cols else "''",
    ])
    blocked, seen = set(), set()
    for cid, dead, gaol_d, outl, sick_d, col_m, raw_tt in _rows(conn, f"MATCH (c:Character) WHERE c.id IN $ids RETURN {proj}", {"ids": ids}):
        cid = str(cid); seen.add(cid)
        sick_block = (cid not in ignore_sick) and (int(sick_d or 0) > day_ord or _is_abed_traits(raw_tt))
        if bool(dead) or bool(outl) or int(gaol_d or 0) > day_ord or sick_block or int(col_m or 0) > int(now_min):
            blocked.add(cid)
    try:
        from db import dungeon
        blocked |= set(dungeon.prisoner_cids(conn, [i for i in ids if i in seen and i not in blocked]))
    except Exception:
        pass
    return sorted([w for w in cands if w["cid"] in seen and w["cid"] not in blocked], key=lambda w: w["cid"])


def _shift_overlap(s0, s1, shift):
    s0, s1, sh0, sh1 = int(s0), int(s1), int(shift[0]) * 60, int(shift[1]) * 60
    if s1 <= s0 or sh1 <= sh0:
        return 0
    d0, m0 = divmod(s0, 1440)
    d1, m1 = divmod(s1, 1440)
    if d0 == d1:
        return max(0, min(m1, sh1) - max(m0, sh0))
    return max(0, sh1 - max(m0, sh0)) + max(0, d1 - d0 - 1) * (sh1 - sh0) + max(0, min(m1, sh1) - sh0)


def _shift_end(s0, need, shift):
    """Advance `s0` by `need` working minutes inside daily `shift` window."""
    d, m = divmod(int(s0), 1440)
    sh0, sh1 = int(shift[0]) * 60, int(shift[1]) * 60
    rem = int(need)
    if sh1 <= sh0 or rem <= 0:
        return int(s0)
    while rem > 0:
        if m < sh0:
            m = sh0
        elif m >= sh1:
            d += 1; m = sh0
        take = min(rem, sh1 - m)
        m += take; rem -= take
        if rem > 0:
            d += 1; m = sh0
    return d * 1440 + m


def eligible_workers(conn, station_id, kind, now_min, locations=None, shop_kind=None):
    """Living, un-gaoled, un-incapacitated workers for `station_id` (`kind`)."""
    cfg = STATION_REGISTRY.get(str(kind))
    if not cfg or not station_id or conn is None:
        return []
    qkey, sid = queue_key(station_id, kind), base_station_id(station_id)
    default_shift, cands, ignore_sick = tuple(cfg.get("shift") or (8, 16)), [], set()
    if kind == "commission":
        sk = str(shop_kind or "")
        if not sk:
            r = _rows(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.name, n.blob", {"id": sid})
            sk = str(_jdict(r[0][1]).get("charter_subcategory") or r[0][0] or "") if r else ""
        ws_ids = {str(w["id"]) for w in workplace.workers_at(conn, sid)}
        toks = COMMISSION_SHOP_ROLES.get(sk) or ((sk.strip().lower(),) if sk else ())
        for w in workplace.workers_or_located(conn, sid):
            cid = str(w["id"])
            if cid in ws_ids or (toks and any(t in str(r).strip().lower() for r in (w.get("roles") or ()) for t in toks)):
                cands.append({"cid": cid, "name": str(w.get("name") or ""), "role": str(w.get("role") or sk), "shift": default_shift})
        valid = {sid} | ({str(r[0]) for r in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) RETURN r.id ORDER BY r.id", {"id": sid})} if locations is not None else set())
    elif kind == "witchcraft":
        all_q = _load_all(conn)
        st = all_q.get(qkey) if isinstance(all_q.get(qkey), dict) else None
        if st is None and isinstance(all_q.get(sid), dict) and all_q[sid].get("kind") == "witchcraft":
            st = all_q[sid]
        st = st or {}
        seen_c = set()
        for it in (st.get("items") or ()):
            oc = str(it.get("owner_cid") or "")
            if oc and oc not in seen_c:
                seen_c.add(oc); ignore_sick.add(oc)
                nrow = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": oc})
                cands.append({"cid": oc, "name": str(nrow[0][0] or "") if nrow else "", "role": "witch", "shift": default_shift})
        prow = _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1", {"id": sid})
        parent_sid = str(prow[0][0]) if (prow and prow[0][0]) else ""
        for wp_target in ([sid, parent_sid] if parent_sid and parent_sid != sid else [sid]):
            for w in workplace.workers_at(conn, wp_target):
                cid = str(w["id"])
                if cid not in seen_c:
                    seen_c.add(cid)
                    cands.append({"cid": cid, "name": str(w.get("name") or ""), "role": str(w.get("role") or "herbalist"), "shift": default_shift})
        valid = {sid} | ({parent_sid} if parent_sid else set())
        if locations is not None:
            valid |= {str(r[0]) for r in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"id": sid})}
    elif kind == "construction":
        all_q = _load_all(conn)
        st = all_q.get(qkey) if isinstance(all_q.get(qkey), dict) else (all_q.get(sid) if isinstance(all_q.get(sid), dict) and all_q[sid].get("kind") == "construction" else {})
        seen_c, crew_ids, owner_cids, valid = set(), [], set(), {sid}
        for it in ((st or {}).get("items") or ()):
            m = it.get("meta") or {}
            valid |= {str(m[k]) for k in ("place_id", "wp_target") if m.get(k)}
            if it.get("owner_cid"): owner_cids.add(str(it["owner_cid"]))
            for c_s in (str(c or "") for c in (m.get("crew_cids") or ())):
                if c_s and c_s not in seen_c: seen_c.add(c_s); crew_ids.append(c_s)
        if crew_ids:
            for c_id, cname, croles in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name, c.roles ORDER BY c.id", {"ids": crew_ids}):
                rlist = [str(r) for r in (croles or ()) if r not in ("Resident", "Household", "Noble", "Player")]
                cands.append({"cid": str(c_id), "name": str(cname or ""), "role": (rlist[0].lower().replace(" ", "_") if rlist else "labourer"), "shift": default_shift})
        if not crew_ids:
            for w in workplace.workers_at(conn, sid):
                wrole = str(w.get("role") or "labourer").strip().lower().replace(" ", "_")
                if str(w["id"]) not in seen_c and wrole not in ("carter", "shipmaster"):
                    seen_c.add(str(w["id"]))
                    cands.append({"cid": str(w["id"]), "name": str(w.get("name") or ""), "role": wrole, "shift": default_shift})
        if not _filter_free_workers(conn, cands, now_min, ignore_sick_cids=ignore_sick):
            return []
        try:
            from db import foreman as _fm_sj
            for oc in sorted(owner_cids):
                fm = _fm_sj.of_lord(conn, oc)
                if fm and fm.get("cid") and str(fm["cid"]) not in seen_c:
                    seen_c.add(str(fm["cid"]))
                    cands.append({"cid": str(fm["cid"]), "name": str(fm.get("name") or ""), "role": "master_of_works", "shift": default_shift})
        except Exception:
            pass
        if locations is not None:
            valid |= {str(r[0]) for r in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) RETURN r.id ORDER BY r.id", {"id": sid})}
    elif kind == "scriptorium":
        prow = _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1", {"id": sid})
        mon_sid = str(prow[0][0]) if (prow and prow[0][0]) else sid
        ws_ids = {str(w["id"]) for w in workplace.workers_at(conn, mon_sid)}
        try:
            from db import religion_catalog as _rc_sj
            ctitles = {t.lower() for t in _rc_sj.all_clergy_titles()}
        except Exception:
            ctitles = set()
        mtoks = ("abbot", "monk", "nun", "hegumen", "madrasa", "yeshiva", "dervish", "scholar", "perfect", "sister", "brother", "novice", "scribe", "copyist", "prior")
        seen_c = set()
        for target in ([mon_sid, sid] if mon_sid != sid else [mon_sid]):
            for w in workplace.workers_or_located(conn, target):
                cid, rlist = str(w["id"]), [str(r) for r in (w.get("roles") or ())]
                if cid in seen_c or "Player" in rlist: continue
                if cid in ws_ids or any(r.lower() in ctitles or any(t in r.lower() for t in mtoks) for r in rlist):
                    seen_c.add(cid)
                    cands.append({"cid": cid, "name": str(w.get("name") or ""), "role": str(w.get("role") or "monk"), "shift": default_shift})
        valid = {sid, mon_sid} | ({str(r[0]) for r in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"id": mon_sid})} if locations is not None else set())
    else:
        want, fort_id = set(cfg.get("worker_roles") or ()), location_chain.fort_of_location(conn, sid)
        if not fort_id or not want:
            return []
        try:
            from db.household_generator import role_key_of as _rk_fn
            from db.schedule_model import CASTLE_DAY as _cday
        except Exception:
            _rk_fn, _cday = None, {}
        for m in roster.fort_roster(conn, fort_id, deep=True):
            roles = m.get("roles") or ()
            rk = (_rk_fn(roles) if _rk_fn else None) or next((str(r).strip().lower().replace(" ", "_") for r in roles if str(r).strip().lower().replace(" ", "_") in want), None)
            if rk in want:
                plan = _cday.get(rk)
                cands.append({"cid": str(m["id"]), "name": str(m.get("name") or ""), "role": rk, "shift": (int(plan[0]), int(plan[1])) if plan else default_shift})
        valid = {sid}
    free = _filter_free_workers(conn, cands, now_min, ignore_sick_cids=ignore_sick)
    if locations is None:
        return free
    hour = (int(now_min) % 1440) // 60
    return [w for w in free if locations.get(w["cid"]) in valid and w["shift"][0] <= hour < w["shift"][1]]


def enqueue(conn, station_id, kind, *, item_id="", owner_cid="", return_room="",
            from_room="", work_min=None, now_min=0, meta=None):
    """Enqueue a job on `station_id`. Idempotent by item_id or meta['comm_id']."""
    kind = str(kind)
    if not station_id or kind not in STATION_REGISTRY:
        return None
    qkey, room_sid = queue_key(station_id, kind), base_station_id(station_id)
    iid, m = str(item_id or ""), dict(meta) if isinstance(meta, dict) else {}
    comm_id, data = str(m.get("comm_id") or ""), _load_all(conn)
    st = data.setdefault(qkey, {"v": 1, "kind": kind, "room_id": room_sid, "last_min": int(now_min or 0), "stalled": False, "stall_reason": "", "items": []})
    items = st.setdefault("items", [])
    for ex in items:
        if (iid and ex.get("item_id") == iid) or (comm_id and (ex.get("meta") or {}).get("comm_id") == comm_id):
            return dict(ex)
    if len(items) >= QUEUE_CAP:
        return None
    if not items:
        st.update(kind=kind, room_id=room_sid, last_min=int(now_min or 0), stalled=False, stall_reason="")
    wmin = int(work_min) if work_min is not None else int(STATION_REGISTRY[kind]["work_min"])
    job = {
        "id": f"job_{uuid.uuid4().hex[:10]}", "kind": kind, "item_id": iid, "owner_cid": str(owner_cid or ""),
        "return_room": str(return_room or ""), "from_room": str(from_room or ""), "work_min": max(1, wmin),
        "done_min": 0, "state": "queued", "enqueued_min": int(now_min or 0), "meta": m,
    }
    items.append(job)
    _save_all(conn, data)
    return dict(job)


def _locate_in_data(data, station_id=None, *, job_id=None, item_id=None, comm_id=None, kind=None):
    if not any((job_id, item_id, comm_id)):
        return None, -1, None
    if station_id:
        if kind:
            sids = [queue_key(station_id, kind)]
        elif "|" in str(station_id):
            sids = [str(station_id)]
        else:
            sids = [str(station_id)] + [f"{station_id}|{nk}" for nk in _NAMESPACED_KINDS]
    else:
        sids = sorted(data)
    for sid in sids:
        st = data.get(sid)
        for idx, j in enumerate((st.get("items") or ()) if isinstance(st, dict) else ()):
            if (job_id and j.get("id") == job_id) or (item_id and j.get("item_id") == item_id) or (comm_id and (j.get("meta") or {}).get("comm_id") == comm_id):
                return sid, idx, j
    return None, -1, None


def cancel_job(conn, station_id=None, *, job_id=None, item_id=None, comm_id=None, kind=None):
    """Remove a queued job by job_id, item_id, or comm_id. Returns popped dict or None."""
    data = _load_all(conn)
    sid, idx, _ = _locate_in_data(data, station_id, job_id=job_id, item_id=item_id, comm_id=comm_id, kind=kind)
    if sid is None:
        return None
    st = data[sid]
    popped = st["items"].pop(idx)
    if not st["items"]:
        st["stalled"], st["stall_reason"] = False, ""
    _save_all(conn, data)
    return popped


def prune_station(conn, station_id, keep_fn, *, kind=None):
    """Drop items from `station_id` where `keep_fn(job)` is False. Returns removed count."""
    sid, data = queue_key(station_id, kind), _load_all(conn) if station_id else {}
    st = data.get(sid)
    if not isinstance(st, dict) or not st.get("items"):
        return 0
    kept = [j for j in st["items"] if keep_fn(j)]
    removed = len(st["items"]) - len(kept)
    if removed:
        st["items"] = kept
        if not kept: st["stalled"], st["stall_reason"] = False, ""
        _save_all(conn, data)
    return removed


def find_job(conn, *, item_id=None, comm_id=None, job_id=None):
    """Locate a queued job across all stations -> (station_id, job) or (None, None)."""
    sid, _, job = _locate_in_data(_load_all(conn), job_id=job_id, item_id=item_id, comm_id=comm_id)
    return (sid, dict(job)) if sid is not None else (None, None)


def _view_payload(conn, sid, st, kind, workers, stalled, stall_reason):
    room_sid = base_station_id(sid)
    items = (st or {}).get("items") or []
    cids = sorted({str(j["owner_cid"]) for j in items if j.get("owner_cid")})
    iids = sorted({str(j["item_id"]) for j in items if j.get("item_id")})
    names = {str(c): str(n or "") for c, n in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name", {"ids": cids})} if cids else {}
    inames = {str(i): str(n or "") for i, n in _rows(conn, "MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id, i.name", {"ids": iids})} if iids else {}
    rrow = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": room_sid})
    enriched = [
        {**j, "name": str((j.get("meta") or {}).get("phrase") or (j.get("meta") or {}).get("name") or inames.get(j.get("item_id", ""), "") or ""),
         "owner_name": names.get(j.get("owner_cid", ""), ""),
         **({"stain_kind": (j.get("meta") or {}).get("stain_kind")} if "stain_kind" in (j.get("meta") or {}) else {})}
        for j in items
    ]
    return {
        "station_id": room_sid, "kind": str(kind), "room_name": str(rrow[0][0] or "") if rrow else "",
        "stalled": bool(stalled), "stall_reason": str(stall_reason or ""),
        "workers": [{"cid": w["cid"], "name": w["name"], "role": w["role"]} for w in workers],
        "items": enriched,
    }


def _suffix_kind(qkey):
    return next((nk for nk in _NAMESPACED_KINDS if str(qkey).endswith(f"|{nk}")), "")


def station_view(conn, station_id, kind=None, now_min=None, locations=None):
    """Read-only view of `station_id` for UI/API (`StationView`)."""
    qkey, data = queue_key(station_id, kind), _load_all(conn)
    st = data.get(qkey) if isinstance(data.get(qkey), dict) else None
    if st is None and kind is None and "|" not in qkey:
        for nk in _NAMESPACED_KINDS:
            alt = f"{qkey}|{nk}"
            if isinstance(data.get(alt), dict) and data[alt].get("items"):
                qkey, st = alt, data[alt]
                break
    eff_kind = str(kind or (st.get("kind") if st else "") or _suffix_kind(qkey) or "laundry")
    now, items = (int(now_min) if now_min is not None else _now_min(conn)), (st.get("items") or []) if st else []
    sk = (items[0].get("meta") or {}).get("shop_kind") if (items and eff_kind == "commission") else None
    free = eligible_workers(conn, qkey, eff_kind, now, locations=None, shop_kind=sk)
    live = eligible_workers(conn, qkey, eff_kind, now, locations=locations, shop_kind=sk) if locations is not None else free
    stalled = (not free) if items else bool(st and st.get("stalled"))
    return _view_payload(conn, qkey, st, eff_kind, live, stalled, "no_worker" if (items and not free) else (str(st.get("stall_reason") or "") if st else ""))


def tick_station(conn, station_id, now_min, locations=None, events_out=None, *, kind=None):
    """Advance `done_min` ONLY while >=1 eligible worker is working; stall if none."""
    qkey, data = queue_key(station_id, kind), _load_all(conn)
    st = data.get(qkey) if isinstance(data.get(qkey), dict) else None
    if (not isinstance(st, dict) or not st.get("items")) and kind is None and "|" not in qkey:
        for nk in _NAMESPACED_KINDS:
            alt = f"{qkey}|{nk}"
            if isinstance(data.get(alt), dict) and data[alt].get("items"):
                qkey, st = alt, data[alt]
                break
    if not isinstance(st, dict) or not st.get("items"):
        return station_view(conn, qkey, kind=kind, now_min=now_min, locations=locations)
    eff_kind, items, now = str(st.get("kind") or _suffix_kind(qkey) or "laundry"), st["items"], int(now_min)
    prev = min(now, int(st.get("last_min") or now))
    delta = max(0, now - prev)
    sk = (items[0].get("meta") or {}).get("shop_kind") if eff_kind == "commission" else None
    free = eligible_workers(conn, qkey, eff_kind, now, locations=None, shop_kind=sk)
    if not free:
        st.update(last_min=now, stalled=True, stall_reason="no_worker")
        for it in items:
            it["state"] = "stalled"
            it.setdefault("stalled_min", now)
        _save_all(conn, data)
        cb_s = get_hook(eff_kind, "on_stall")
        if callable(cb_s):
            for job in list(items):
                try: cb_s(conn, job, now, events_out)
                except Exception as exc: print(f"[station_jobs] on_stall({eff_kind}) failed: {exc}")
            st2 = _load_all(conn).get(qkey)
            if isinstance(st2, dict): st = st2
        return _view_payload(conn, qkey, st, eff_kind, [], bool(st.get("stalled")), str(st.get("stall_reason") or ""))
    live_bubble = locations is not None and delta <= 60
    active = eligible_workers(conn, qkey, eff_kind, now, locations=locations, shop_kind=sk) if live_bubble else free
    worker = active[0] if active else None
    sh = (min(w["shift"][0] for w in free), max(w["shift"][1] for w in free))
    completed = []
    if eff_kind == "commission":
        # Open commissions on a shop bench (capped at MAX_OPEN_PER_SHOP=4, each quoted its own
        # independent due_day) progress concurrently from max(prev, enqueued_min) while a living
        # worker works the bench; every order still stalls together when no free worker remains.
        rem_items = []
        for job in items:
            is_kc = (job.get("meta") or {}).get("kind") == "key_copy"
            j_prev = max(prev, min(now, int(job.get("enqueued_min") or prev)))
            j_delta = max(0, now - j_prev)
            avail = j_delta if is_kc else ((j_delta if active else 0) if live_bubble else _shift_overlap(j_prev, now, sh))
            wmin, done = max(1, int(job.get("work_min") or 1)), int(job.get("done_min") or 0)
            if avail >= max(1, wmin - done):
                job["done_min"] = wmin
                completed.append(job)
            else:
                if avail > 0:
                    job["done_min"] = done + avail
                rem_items.append(job)
        items[:] = rem_items
    else:
        # Serial FIFO with per-job enqueued_min clamp so a newly added item never gets
        # retroactive work from before it entered the basket.
        cursor = prev
        while items:
            job = items[0]
            j_start = max(cursor, min(now, int(job.get("enqueued_min") or cursor)))
            avail = (max(0, now - j_start) if active else 0) if live_bubble else _shift_overlap(j_start, now, sh)
            if avail <= 0:
                break
            wmin, done = max(1, int(job.get("work_min") or 1)), int(job.get("done_min") or 0)
            need = max(1, wmin - done)
            if avail >= need:
                job["done_min"] = wmin
                cursor = (j_start + need) if live_bubble else _shift_end(j_start, need, sh)
                completed.append(items.pop(0))
            else:
                job["done_min"] = done + avail
                break
    st.update(last_min=now, stalled=False, stall_reason="")
    for idx, it in enumerate(items):
        it.pop("stalled_min", None)
        is_kc = eff_kind == "commission" and (it.get("meta") or {}).get("kind") == "key_copy"
        it["state"] = "working" if ((eff_kind == "commission" or idx == 0) and (worker is not None or is_kc)) else "queued"
    _save_all(conn, data)
    if completed:
        if get_hook(eff_kind, "on_complete") is None and eff_kind in ("commission", "laundry"):
            try: __import__("db." + ("commissions" if eff_kind == "commission" else "laundry_engine"))
            except Exception: pass
        cb = get_hook(eff_kind, "on_complete")
        if callable(cb):
            for job in completed:
                try: cb(conn, job, worker or free[0], now, events_out)
                except Exception as exc: print(f"[station_jobs] on_complete({eff_kind}) failed: {exc}")
    return _view_payload(conn, qkey, st, eff_kind, active if live_bubble else free, False, "")


def tick_fort_stations(conn, fort_id, now_min, locations=None, events_out=None):
    """O(1) active fort station tick — touches only stations queued for `fort_id`."""
    data = _load_all(conn) if (fort_id and conn is not None) else {}
    fid = str(fort_id or "")
    return [tick_station(conn, sid, now_min, locations=locations, events_out=events_out)
            for sid in sorted(data)
            if isinstance(data.get(sid), dict) and data[sid].get("items")
            and data[sid].get("kind") != "commission"
            and location_chain.fort_of_location(conn, base_station_id(sid)) == fid]


def tick_scope_witchcraft(conn, scope_id, now_min, locations=None, events_out=None):
    """Tick active witchcraft stations inside `scope_id` (wild structure, venue, or town)."""
    if not scope_id or conn is None:
        return []
    data, sc, out = _load_all(conn), str(scope_id), []
    for qkey in sorted(data):
        st = data.get(qkey)
        if not isinstance(st, dict) or st.get("kind") != "witchcraft" or not st.get("items"):
            continue
        room_sid = base_station_id(qkey)
        if room_sid == sc or any(nid == sc for nid, _t in location_chain._chain(conn, room_sid)):
            out.append(tick_station(conn, qkey, now_min, locations=locations, events_out=events_out, kind="witchcraft"))
    return out


def tick_scope_construction(conn, scope_id, now_min, locations=None, events_out=None):
    """Tick active construction stations inside `scope_id` (site, settlement, fort, or county)."""
    if not scope_id or conn is None: return []
    data, sc, out = _load_all(conn), str(scope_id), []
    for qkey in sorted(data):
        st = data.get(qkey)
        if not isinstance(st, dict) or st.get("kind") != "construction" or not st.get("items"): continue
        room_sid = base_station_id(qkey)
        meta_ids = {str((it.get("meta") or {}).get(k) or "") for it in st["items"] for k in ("place_id", "county_id", "wp_target")}
        if room_sid == sc or sc in meta_ids or any(nid == sc for nid, _t in location_chain._chain(conn, room_sid)):
            out.append(tick_station(conn, qkey, now_min, locations=locations, events_out=events_out, kind="construction"))
    return out


def tick_scope_scriptorium(conn, scope_id, now_min, locations=None, events_out=None):
    """Tick active scriptorium stations inside `scope_id` (monastery, biome point, settlement, or county)."""
    if not scope_id or conn is None: return []
    data, sc, out = _load_all(conn), str(scope_id), []
    for qkey in sorted(data):
        st = data.get(qkey)
        if not isinstance(st, dict) or st.get("kind") != "scriptorium" or not st.get("items"): continue
        room_sid = base_station_id(qkey)
        if room_sid == sc or any(nid == sc for nid, _t in location_chain._chain(conn, room_sid)):
            out.append(tick_station(conn, qkey, now_min, locations=locations, events_out=events_out, kind="scriptorium"))
    return out


def daily_span_settle(conn, day_ord, now_min, events_out=None):
    """During Spans, settle queued stations ONLY where living free workers exist."""
    data = _load_all(conn)
    settled, stalled, has_construction = 0, 0, False
    for sid in sorted(data):
        st = data.get(sid)
        if not isinstance(st, dict) or not st.get("items"): continue
        has_construction = has_construction or st.get("kind") == "construction"
        before = len(st["items"])
        view = tick_station(conn, sid, now_min, locations=None, events_out=events_out)
        stalled += 1 if view.get("stalled") else 0
        settled += max(0, before - len(view.get("items") or ()))
    if has_construction:
        try: from db import construction_jobs as _cj_span; _cj_span.daily_site_pass(conn, day_ord, now_min, events_out=events_out)
        except Exception as exc: print(f"[station_jobs] daily_site_pass skipped: {exc}")
    return {"settled": settled, "stalled": stalled}
