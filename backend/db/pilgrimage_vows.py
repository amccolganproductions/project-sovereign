"""pilgrimage_vows.py — Official 10-faith player pilgrimages, shrine relics & sponsorship (Epic 2 W1B).

ONE store: `GameState.pilgrimage_vows` JSON dict (never Structure.blob; Kuzu Law #13):
  {"vows": {pid: {...}}, "history": {pid: [...]}, "completed_count": {pid: n},
   "sponsored": {pid: [...]}, "companions": {pid: {...}}}
"""
import datetime, json, zlib
from db import church_court, deeds, holy_sites, location_chain, outfit_store, purse
from db import religion, religion_catalog as catalog, room_items, sneak_state, virtues, wardrobe

VOW_DAYS, VALID_KINDS, VALID_STYLES = 365, ("devotional", "penitential"), ("humble", "retinue")
PIETY_BASE = {"devotional": 12, "penitential": 16}
HUMBLE_PIETY_BONUS, ALMS_PIETY_CAP, BROKEN_VOW_PIETY, RELIC_THEFT_PIETY, RELIC_VALUE_D = 4, 10, -8, -20, 480
BADGE_SLOT, BADGE_GID, _HISTORY_CAP, _WITNESS_CAP = "hanging", "pilgrim_badge", 20, 12
_GRAVE_CRIMES = ("murder", "poison", "child_wrong", "incest", "heresy", "apostasy", "adultery")

def _crc(key): return f"{zlib.crc32(str(key).encode('utf-8')) & 0xFFFFFFFF:08x}"

def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out

def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None

def _jloads(raw):
    try: v = json.loads(raw) if raw else {}
    except (TypeError, ValueError): return {}
    return v if isinstance(v, dict) else {}

def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    return (d.date() if hasattr(d, "date") else d).toordinal()

def _has_col(conn, create=False):
    if conn is None: return False
    if conn.__dict__.get("_sov_ddl_pilgrimage_vows"): return True
    try:
        if "pilgrimage_vows" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            if not create: return False
            conn.execute("ALTER TABLE GameState ADD pilgrimage_vows STRING DEFAULT ''")
        conn.__dict__["_sov_ddl_pilgrimage_vows"] = True; return True
    except Exception: return False

def configure(conn):
    """Ensure `GameState.pilgrimage_vows STRING DEFAULT ''` exists outside any txn (Kuzu #4/#10/#13)."""
    _has_col(conn, create=True)

def _load(conn):
    base = {k: {} for k in ("vows", "history", "completed_count", "sponsored", "companions")}
    if not _has_col(conn, create=False): return base
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.pilgrimage_vows, '')")
    st = _jloads(row[0] if row else "")
    for k in base:
        if not isinstance(st.get(k), dict): st[k] = {}
    return st

def _save(conn, st):
    configure(conn)
    conn.execute("MATCH (g:GameState) SET g.pilgrimage_vows = $s", {"s": json.dumps(st)})

def _char_loc(conn, cid, locations=None):
    if isinstance(locations, dict) and locations.get(cid): return str(locations[cid])
    try:
        from db import merchant_travel as mt
        locs = mt._live_locations()
        if locs and locs.get(cid): return str(locs[cid])
    except Exception: pass
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
               {"c": str(cid)})
    return str(row[0] or "") if row else ""

def _is_at_site(conn, cid, site_loc_id, locations=None):
    cur = _char_loc(conn, cid, locations=locations) if (cid and site_loc_id) else ""
    return bool(cur and (cur == str(site_loc_id) or str(site_loc_id) in {n for n, _ in location_chain._chain(conn, cur)}))

def _resolve_faith(conn, pid, locations=None):
    """(faith_id, reason) across all 10 faiths; secret-only `rel_atheism` resolves public/county faith or refuses."""
    pub_raw, _ = religion.religion_of(conn, pid)
    pub = catalog.resolve_id(pub_raw) if pub_raw else ""
    if pub:
        ent = catalog.CATALOG.get(pub) or {}
        if ent.get("secret_only") or not ent.get("buildings"):
            return "", "Your professed disbelief keeps no holy shrine to vow a pilgrimage to."
        return pub, ""
    loc = _char_loc(conn, pid, locations=locations)
    cty = catalog.resolve_id(religion.county_faith(conn, loc)) if loc else ""
    ent = catalog.CATALOG.get(cty) or {}
    if cty and not ent.get("secret_only") and ent.get("buildings"): return cty, ""
    return "", "No faith with holy shrines is kept here."

def _site_allowed(pf, sf):
    pf, sf = catalog.resolve_id(pf), catalog.resolve_id(sf)
    return bool(pf and sf and (pf == sf or catalog.tolerance(pf, sf) >= catalog.TOL_TOLERATED))

def _local_witnesses(conn, actor_cid, place_id, locations=None):
    if not place_id: return []
    targets = {str(place_id)}
    for nid, typ in location_chain._chain(conn, place_id):
        if typ in ("Room", "Structure", "Settlement", "Village", "Fortification"):
            targets.add(nid)
            if typ != "Room": break
    cids = {str(c) for c, lid in (locations or {}).items()
            if c and c != actor_cid and str(lid) in targets} if isinstance(locations, dict) else set()
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $t AND c.id <> $a "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles RETURN DISTINCT c.id ORDER BY c.id",
        "MATCH (p:LocationNode)-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE p.id IN $t "
        "AND c.id <> $a AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles RETURN DISTINCT c.id ORDER BY c.id",
    ):
        cids.update(str(r[0]) for r in _rows(conn, q, {"t": sorted(targets), "a": str(actor_cid)}))
    return sorted(cids)[:_WITNESS_CAP]

def equip_pilgrim_badge(conn, cid, faith_id="", site_loc_id=""):
    """Mint (if needed) and wear a faith-agnostic `pilgrim_badge` on `hanging` via wardrobe + outfit_store."""
    if not conn or not cid or not outfit_store.outfit_ready(conn): return ""
    outfit_store.ensure_dressed(conn, cid)
    rec = outfit_store.load_outfit(conn, cid) or {}
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": str(cid)})
    if row and "Player" in (row[0] or ()) and not rec.get("minted"):
        wardrobe.ensure(conn, cid)
        rec = outfit_store.load_outfit(conn, cid) or rec
    iid = f"gar_{cid}_pilg_{_crc(site_loc_id or faith_id or 'shrine')}"
    worn = dict(rec.get("worn") or {})
    cur = worn.get(BADGE_SLOT) or {}
    if cur.get("g") == BADGE_GID and cur.get("item_id") == iid: return iid
    inst = {"g": BADGE_GID, "slot": BADGE_SLOT, "fabric": "linen", "pattern": "plain", "item_id": iid}
    worn[BADGE_SLOT] = inst
    if outfit_store.has_column(conn, "ItemNode", "blob") and not rec.get("minted") and iid not in wardrobe._existing(conn, [iid]):
        wardrobe._create(conn, cid, inst, outfit_store.WORN, cid)
    outfit_store.wear(conn, cid, worn, station=rec.get("station"), tag=rec.get("tag"), band=rec.get("band"))
    return iid

def has_pilgrim_badge(conn, cid):
    rec = outfit_store.load_outfit(conn, cid) if outfit_store.outfit_ready(conn) else None
    if isinstance(rec, dict) and ((rec.get("worn") or {}).get(BADGE_SLOT) or {}).get("g") == BADGE_GID: return True
    if outfit_store.has_column(conn, "ItemNode", "blob"):
        return bool(_one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                               "WHERE coalesce(i.blob, '') CONTAINS '\"pilgrim_badge\"' RETURN i.id ORDER BY i.id LIMIT 1",
                         {"c": str(cid)}))
    return False

def pilgrim_badge_regard_bonus(conn, viewer_cid, target_cid) -> int:
    """Subtle pious regard bonus when `target_cid` wears a pilgrim badge before compatible clergy/Zealous `viewer_cid`."""
    v, t = str(viewer_cid or ""), str(target_cid or "")
    if not conn or not v or not t or v == t or not has_pilgrim_badge(conn, t): return 0
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), coalesce(c.visible_traits, []), coalesce(c.values, []), coalesce(c.roles, [])", {"c": v})
    if not row or bool(row[0]): return 0
    vf, tf = catalog.resolve_id(religion.religion_of(conn, v)[0] or ""), catalog.resolve_id(religion.religion_of(conn, t)[0] or "")
    if vf and tf and not _site_allowed(vf, tf): return 0
    from db import religion_mechanics as _rm_b
    clergy = bool(vf and _rm_b.is_faith_clergy(conn, v, vf)) or bool(set(row[3] or ()) & set(catalog.all_clergy_titles()))
    zeal = "Zealous" in (set(row[1] or ()) | set(row[2] or ()))
    return (6 if (clergy and zeal) else 4) if (clergy or zeal) else 0

def pilgrim_badge_cue(conn, viewer_cid, target_cid, *, target_name=None) -> str:
    """<= 1 compact sentence of quiet pious regard for a visible pilgrim badge, else ''."""
    if pilgrim_badge_regard_bonus(conn, viewer_cid, target_cid) <= 0: return ""
    nm = str(target_name or "").strip() or (str(nr[0] or "the pilgrim") if (nr := _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": str(target_cid)})) else "the pilgrim")
    import dialogue_dynamic_ext as _ddx_pv
    return _ddx_pv.fill(_ddx_pv.DYN_PILGRIM_BADGE, name=nm)

def swear_vow(conn, pid, site_loc_id, kind="devotional", style="humble", day_ord=0):
    """Swear a devotional or penitential pilgrimage vow to a valid holy site (365-day term)."""
    configure(conn)
    pid, site_loc_id = str(pid or ""), str(site_loc_id or "")
    if kind not in VALID_KINDS: return {"ok": False, "reason": f"Invalid vow kind: {kind}."}
    if style not in VALID_STYLES: return {"ok": False, "reason": f"Invalid pilgrimage style: {style}."}
    faith, err = _resolve_faith(conn, pid)
    if not faith: return {"ok": False, "reason": err}
    st = _load(conn)
    cur = st["vows"].get(pid)
    if isinstance(cur, dict) and cur.get("status") == "active":
        return {"ok": False, "reason": "You already have an active pilgrimage vow."}
    site = (holy_sites.sites_of(conn) or {}).get(site_loc_id)
    if not isinstance(site, dict): return {"ok": False, "reason": "No holy site stands there."}
    s_faith = catalog.resolve_id(site.get("faith") or "")
    if not _site_allowed(faith, s_faith):
        return {"ok": False, "reason": "That shrine belongs to a faith hostile to your own."}
    d_ord = int(day_ord or _today_ord(conn))
    vow = {"id": f"vow_{pid}_{d_ord}_{_crc(f'{pid}|{site_loc_id}|{d_ord}')}", "site_loc_id": site_loc_id,
           "site_name": str(site.get("name") or ""), "relic": str(site.get("relic") or ""), "faith": s_faith,
           "county_id": str(site.get("county") or ""), "kind": kind, "style": style,
           "sworn_day": d_ord, "due_day": d_ord + VOW_DAYS, "status": "active"}
    st["vows"][pid] = vow
    _save(conn, st)
    return {"ok": True, "vow": dict(vow)}

def _absolve_grave_sins(conn, pid):
    n = 0
    try: n += int(church_court.absolve_on_penance(conn, pid) or 0)
    except Exception: pass
    try:
        if outfit_store.has_column(conn, "Character", "excommunicated"):
            conn.execute("MATCH (c:Character {id: $c}) SET c.excommunicated = false, c.excommunicated_day = 0", {"c": str(pid)})
    except Exception: pass
    try:
        rows = _rows(conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) WHERE r.role = 'actor' "
                           "AND (coalesce(d.absolved, false) = false OR (d.punishment = 'excommunicate' AND d.absolved_by = 'penance')) "
                           "AND (coalesce(d.severity, 0) >= 6 OR d.crime_key IN $g OR d.punishment = 'excommunicate') "
                           "RETURN DISTINCT d.id ORDER BY d.id", {"c": str(pid), "g": list(_GRAVE_CRIMES)})
        ids = [r[0] for r in rows if r and r[0]]
        if ids:
            conn.execute("UNWIND $ids AS i MATCH (d:Deed {id: i}) SET d.absolved = true, d.absolved_by = 'pilgrimage'", {"ids": ids})
            n = max(n, len(ids))
    except Exception: pass
    return n

def complete_pilgrimage(conn, pid, site_loc_id, *, alms_d=0, seek_absolution=False, day_ord=0,
                        locations=None, econ_st=None):
    """Verify physical presence at `site_loc_id`, move alms, grant piety, absolve sins, equip badge, record deed."""
    configure(conn)
    pid, site_loc_id = str(pid or ""), str(site_loc_id or "")
    site = (holy_sites.sites_of(conn) or {}).get(site_loc_id)
    if not isinstance(site, dict): return {"ok": False, "reason": "No holy site stands there."}
    faith, err = _resolve_faith(conn, pid, locations=locations)
    if not faith: return {"ok": False, "reason": err}
    if not _site_allowed(faith, site.get("faith") or ""):
        return {"ok": False, "reason": "That shrine belongs to a faith hostile to your own."}
    if not _is_at_site(conn, pid, site_loc_id, locations=locations):
        return {"ok": False, "reason": "You must stand at the holy site in person to complete the pilgrimage."}
    st = _load(conn)
    vow = st["vows"].get(pid)
    has_active = isinstance(vow, dict) and vow.get("status") == "active"
    if not has_active:
        return {"ok": False, "reason": "You have no active pilgrimage vow to complete."}
    if vow.get("site_loc_id") != site_loc_id:
        return {"ok": False, "reason": f"Your vow binds you to {vow.get('site_name') or 'another shrine'}."}
    kind, style = (vow["kind"], vow["style"]) if has_active else ("devotional", "humble")
    alms_req = max(0, int(alms_d or 0))
    if alms_req > 0 and purse.balance(conn, (purse.CHAR, pid)) < alms_req:
        return {"ok": False, "reason": "Your purse cannot cover those alms."}
    county_id = str(site.get("county") or "")
    alms_paid = (purse.transfer(conn, (purse.CHAR, pid), (purse.CHURCH, county_id),
                                alms_req, "Pilgrimage alms", econ_st=econ_st)
                 if (alms_req > 0 and county_id) else 0)
    d_ord = int(day_ord or _today_ord(conn))
    piety_delta = PIETY_BASE.get(kind, 12) + (HUMBLE_PIETY_BONUS if style == "humble" else 0) + min(ALMS_PIETY_CAP, alms_paid // 12)
    new_piety = religion.grant_piety(conn, pid, piety_delta, "pilgrimage")
    absolved_n = _absolve_grave_sins(conn, pid) if (seek_absolution or kind == "penitential") else 0
    badge_id = equip_pilgrim_badge(conn, pid, faith_id=site.get("faith", ""), site_loc_id=site_loc_id)
    wits = _local_witnesses(conn, pid, _char_loc(conn, pid, locations=locations) or site_loc_id, locations=locations)
    facts = [f"what:{site.get('name') or 'a holy shrine'}", f"site:{site_loc_id}", f"style:{style}"]
    deed_key = vow["id"] if has_active else f"{pid}_{site_loc_id}_{d_ord}"
    did = deeds.record(conn, "pilgrimage", pid, place_id=site_loc_id, county_id=county_id,
                       minute=d_ord * 1440 + 600, facts=facts, witnesses=wits, deed_id=f"deed_pilg_{_crc(deed_key)}")
    rec = dict(vow) if has_active else {
        "id": f"pilg_{pid}_{d_ord}_{_crc(site_loc_id)}", "site_loc_id": site_loc_id,
        "site_name": str(site.get("name") or ""), "relic": str(site.get("relic") or ""),
        "faith": catalog.resolve_id(site.get("faith") or ""), "county_id": county_id,
        "kind": kind, "style": style, "sworn_day": d_ord, "due_day": d_ord}
    rec.update(status="completed", completed_day=d_ord, alms_d=alms_paid, deed_id=did or "")
    st["vows"].pop(pid, None)
    st["history"][pid] = (list(st["history"].get(pid) or []) + [rec])[-_HISTORY_CAP:]
    st["completed_count"][pid] = int(st["completed_count"].get(pid) or 0) + 1
    _save(conn, st)
    return {"ok": True, "vow": rec, "alms_d": alms_paid, "piety_delta": piety_delta,
            "piety": new_piety, "absolved_count": absolved_n, "badge_id": badge_id, "deed_id": did}

def break_vow(conn, pid, reason="abandoned", day_ord=0, locations=None):
    """Mark an active vow broken (idempotent per vow), record `broken_vow` deed + `virtues.judge`."""
    configure(conn)
    pid, st = str(pid or ""), _load(conn)
    vow = st["vows"].get(pid)
    if not isinstance(vow, dict) or vow.get("status") != "active":
        return {"ok": False, "reason": "No active pilgrimage vow.", "already": True}
    d_ord = int(day_ord or _today_ord(conn))
    now_min, why = d_ord * 1440 + 600, str(reason or "abandoned")
    vow = dict(vow, status="broken", broken_day=d_ord, broken_reason=why)
    st["vows"].pop(pid, None)
    st["history"][pid] = (list(st["history"].get(pid) or []) + [vow])[-_HISTORY_CAP:]
    _save(conn, st)
    facts = [f"what:{vow.get('site_name') or 'a pilgrimage vow'}", f"reason:{why}"]
    did = deeds.record(conn, "broken_vow", pid, place_id=vow.get("site_loc_id") or "",
                       county_id=vow.get("county_id") or "", minute=now_min, facts=facts,
                       deed_id=f"deed_broken_vow_{_crc(vow['id'])}")
    place_now = _char_loc(conn, pid, locations=locations) or vow.get("site_loc_id") or ""
    for w in _local_witnesses(conn, pid, place_now, locations=locations):
        if did: deeds.learn(conn, w, did, "told", now_min, queue=False)
    religion.grant_piety(conn, pid, BROKEN_VOW_PIETY, "broken_vow")
    return {"ok": True, "vow": vow, "deed_id": did}

def daily_vow_check(conn, day_ord):
    """Expire any active vow past `due_day` cleanly (idempotent)."""
    configure(conn)
    d_ord, st, broken = int(day_ord or _today_ord(conn)), _load(conn), []
    for pid, vow in sorted(list(st["vows"].items())):
        if isinstance(vow, dict) and vow.get("status") == "active" and d_ord > int(vow.get("due_day") or 0):
            res = break_vow(conn, pid, "overdue", d_ord)
            if res.get("ok"): broken.append(res)
    return {"broken": broken}

def _find_relic(conn, site_loc_id):
    row = _one(conn, "MATCH (i:ItemNode) WHERE i.id = $id OR coalesce(i.blob, '') CONTAINS $t "
                     "OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) "
                     "RETURN i.id, i.name, coalesce(i.blob, ''), o.id ORDER BY i.id LIMIT 1",
               {"id": f"relic_{_crc(site_loc_id)}", "t": f"shrine_relic:{site_loc_id}"})
    return {"id": str(row[0]), "name": str(row[1] or ""), "blob": _jloads(row[2]), "owner": str(row[3] or "")} if row else None

def ensure_shrine_relic(conn, site_loc_id, room_id):
    """Ensure the holy site's physical relic exists in `room_items` (idempotent; tag `shrine_relic:<id>`)."""
    site_loc_id, room_id = str(site_loc_id or ""), str(room_id or "")
    tag, found = f"shrine_relic:{site_loc_id}", _find_relic(conn, site_loc_id)
    if found:
        placed = (found["blob"] or {}).get("placed")
        return {"ok": True, "item_id": found["id"], "tag": tag, "name": found["name"], "created": False,
                "present": isinstance(placed, dict) and bool(placed.get("room")) and not found["owner"],
                "stolen": bool(found["owner"])}
    site = (holy_sites.sites_of(conn) or {}).get(site_loc_id)
    if not isinstance(site, dict) or not room_id: return {"ok": False, "reason": "No holy site or room."}
    raw_name = str(site.get("relic") or "holy relic").strip()
    name, iid = (raw_name[0].upper() + raw_name[1:]) if raw_name else "Holy relic", f"relic_{_crc(site_loc_id)}"
    blob = {"kind": "shrine_relic", "tag": tag, "site_loc_id": site_loc_id, "site_name": str(site.get("name") or ""),
            "faith": str(site.get("faith") or ""), "county_id": str(site.get("county") or ""), "kept": room_id, "carrier": None}
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                 {"id": iid, "n": str(name), "v": int(RELIC_VALUE_D), "b": json.dumps(blob)})
    room_items.place_item(conn, iid, room_id, spot="table", by_cid="", now_min=0)
    return {"ok": True, "item_id": iid, "tag": tag, "name": name, "created": True, "present": True, "stolen": False}

def steal_shrine_relic(conn, pid, site_loc_id, room_id, day_ord=0, *, locations=None, events_out=None):
    """Steal a shrine's relic: verify physical room presence, `theft_witness_check`, transfer `OWNS_ITEM`, record deeds."""
    configure(conn)
    pid, site_loc_id, room_id = str(pid or ""), str(site_loc_id or ""), str(room_id or "")
    cur = _char_loc(conn, pid, locations=locations)
    rm_in_site = bool(room_id and (room_id == site_loc_id or site_loc_id in {n for n, _ in location_chain._chain(conn, room_id)}))
    if not (site_loc_id and room_id and rm_in_site and cur == room_id and _is_at_site(conn, pid, site_loc_id, locations=locations)):
        return {"ok": False, "reason": "You must stand beside the shrine in person to take its relic."}
    ens = ensure_shrine_relic(conn, site_loc_id, room_id)
    if not ens.get("ok") or not ens.get("present"): return {"ok": False, "reason": "The relic is no longer on the shrine."}
    iid, found = ens["item_id"], _find_relic(conn, site_loc_id)
    placed_room = ((found or {}).get("blob") or {}).get("placed", {}).get("room")
    if placed_room and str(placed_room) != room_id: return {"ok": False, "reason": "The relic rests in another chamber."}
    d_ord = int(day_ord or _today_ord(conn))
    now_min = d_ord * 1440 + 600
    locs = dict(locations) if isinstance(locations, dict) else {
        str(c): str(l) for c, l in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id, l.id",
            {"r": room_id})}
    evs = events_out if events_out is not None else []
    seen_ev = sneak_state.theft_witness_check(
        conn, location_chain.fort_of_location(conn, room_id) or "", locs, pid, room_id, iid, now_min, evs, kind="stealing")
    room_items.unplace_item(conn, iid, kept=outfit_store.CARRIED, carrier=pid)
    b = dict((found or {}).get("blob") or {})
    b.pop("placed", None)
    b.update(kept=outfit_store.CARRIED, carrier=pid, stolen_from=site_loc_id, stolen_by=pid, stolen_day=d_ord)
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": json.dumps(b)})
    conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": iid})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid, "i": iid})
    site = (holy_sites.sites_of(conn) or {}).get(site_loc_id) or {}
    county_id = str(site.get("county") or b.get("county_id") or "")
    facts = ["sacrilege", f"relic:{site_loc_id}", f"what:{ens.get('name') or 'a shrine relic'}"]
    wits = _local_witnesses(conn, pid, room_id, locations=locs) if seen_ev else []
    d_sac = deeds.record(conn, "church_seized", pid, place_id=room_id, county_id=county_id, minute=now_min,
                         facts=facts, ref_id=iid, witnesses=wits, deed_id=f"deed_relic_sac_{_crc(f'{pid}|{site_loc_id}|{d_ord}')}")
    d_thf = deeds.record(conn, "theft", pid, place_id=room_id, county_id=county_id, minute=now_min,
                         facts=facts, ref_id=iid, witnesses=wits, deed_id=f"deed_relic_thf_{_crc(f'{pid}|{site_loc_id}|{d_ord}')}")
    religion.grant_piety(conn, pid, RELIC_THEFT_PIETY, "relic_theft")
    if isinstance(_load(conn)["vows"].get(pid), dict): break_vow(conn, pid, "sacrilege", d_ord, locations=locs)
    inq_case_id, letter_id, head = "", "", ""
    try:
        from db import case_trail, justice_engine as je, post_engine
        seen_wit = bool(seen_ev and wits)
        if d_sac: case_trail.lay(conn, d_sac, "chamber_theft", place=site_loc_id, room=room_id, minute=now_min, items=[iid], witnesses=[(w, "saw") for w in wits[:2]] if seen_wit else ())
        head = str(church_court.head_of(conn, county_id) or "") if county_id else ""
        if head and head != pid:
            if seen_wit: deeds.learn(conn, head, d_sac, "told", minute=now_min, feel="esteem", queue=False, source=wits[0])
            if d_sac and (inq := je.open_inquiry(conn, d_sac, investigator_cid=head, opened_by=head, minute=now_min)).get("ok"):
                inq_case_id = str(inq.get("case_id") or "")
            lrow = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode {id: $c}) WHERE coalesce(h.is_dead, false) = false RETURN h.id ORDER BY h.id LIMIT 1", {"c": county_id})
            recip = str(lrow[0]) if lrow and lrow[0] else (pid if seen_wit else "")
            if recip and recip != head:
                post_engine.configure(conn)
                sname, rname = str(site.get("name") or "the holy shrine"), str(ens.get("name") or "the shrine relic")
                who = (str((_one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": pid}) or [""])[0] or "a thief") if seen_wit else "an unknown hand")
                gist = f"Furious demand over sacrilege at {sname}: {rname} was seized by {who}."
                letter_id = str(post_engine.create_letter(conn, head, recip, "", intent="demand", origin="instrument", sent_minute=now_min, gist=gist,
                                                          draft={"purpose": "petition", "facts": [f"{rname} was stolen from {sname} by {who}; a sacrilege inquiry is opened and reckoning is demanded."], "deliver": "hand"}) or "")
    except Exception as exc: print(f"[pilgrimage_vows] relic sacrilege inquiry/letter skipped: {exc}")
    return {"ok": True, "item_id": iid, "seen": bool(seen_ev), "event_id": seen_ev,
            "sacrilege_deed_id": d_sac, "theft_deed_id": d_thf, "deed_ids": [x for x in (d_sac, d_thf) if x],
            "inquiry_case_id": inq_case_id, "bishop_letter_id": letter_id, "church_head_cid": head}

def sponsor_pilgrim(conn, pid, npc_cid, pence, day_ord=0, locations=None):
    """Coin-conserving `CHAR -> CHAR` sponsorship for an NPC pilgrim + `virtues.judge` Generous/Zealous."""
    configure(conn)
    pid, npc_cid, amt = str(pid or ""), str(npc_cid or ""), int(pence or 0)
    if not pid or not npc_cid or pid == npc_cid or amt <= 0: return {"ok": False, "reason": "Invalid sponsorship terms."}
    nrow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": npc_cid})
    if not nrow or bool(nrow[0]): return {"ok": False, "reason": "That pilgrim cannot be sponsored."}
    if purse.balance(conn, (purse.CHAR, pid)) < amt: return {"ok": False, "reason": "Your purse cannot cover that sponsorship."}
    moved = purse.transfer(conn, (purse.CHAR, pid), (purse.CHAR, npc_cid), amt, "Pilgrimage sponsorship")
    if moved <= 0: return {"ok": False, "reason": "Transfer failed."}
    d_ord = int(day_ord or _today_ord(conn))
    tag_id = f"pspon_{pid}_{npc_cid}_{d_ord}"
    virtues.judge(conn, npc_cid, pid, ("Generous", "Zealous"), (), virtues.W_FIRSTHAND, "pilgrimage_sponsor", deed_id=tag_id, graced=True)
    for w in _local_witnesses(conn, pid, _char_loc(conn, pid, locations=locations), locations=locations)[:6]:
        if w != npc_cid:
            virtues.judge(conn, w, pid, ("Generous", "Zealous"), (), virtues.W_FIRSTHAND, "pilgrimage_sponsor", deed_id=tag_id)
    try:
        from db import religion_mechanics as rm
        rm._bump_edge(conn, npc_cid, pid, "OPINION_OF", min(10, max(2, moved // 24)))
    except Exception: pass
    religion.grant_piety(conn, pid, min(6, max(1, moved // 30)), "pilgrimage_sponsor")
    st = _load(conn)
    st["sponsored"][pid] = (list(st["sponsored"].get(pid) or []) + [{"npc_cid": npc_cid, "pence": moved, "day": d_ord}])[-_HISTORY_CAP:]
    _save(conn, st)
    return {"ok": True, "npc_cid": npc_cid, "pence": moved, "day": d_ord}

def join_pilgrim(conn, pid, npc_cid):
    """Travel-together hook linking the player with an NPC pilgrim's active journey, stay, or player vow."""
    configure(conn)
    pid, npc_cid = str(pid or ""), str(npc_cid or "")
    if not pid or not npc_cid or pid == npc_cid: return {"ok": False, "reason": "Name a living fellow pilgrim to travel with."}
    nrow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.is_dead, false)", {"c": npc_cid})
    if not nrow or bool(nrow[1]): return {"ok": False, "reason": "That soul cannot travel."}
    from db import merchant_stay as ms, merchant_travel as mt
    st, name, journeys, rec = _load(conn), str(nrow[0] or ""), mt._journeys(conn), None
    for j in journeys:
        if j.get("char_id") == npc_cid and j.get("kind") in (mt.PILGRIM_KIND, mt.PILGRIM_RETURN_KIND):
            meta = j.setdefault("trip_meta", {})
            meta["joined_by"] = pid
            mt._save_journeys(conn, journeys)
            rec = {"npc_cid": npc_cid, "npc_name": name, "trip_id": str(j.get("trip_id") or ""), "mode": "journey",
                   "site_loc_id": str(meta.get("site_loc") or ""), "site_name": str(meta.get("site_name") or ""),
                   "destination": str(j.get("to") or "")}
            break
    if rec is None:
        tstay = ms.travel_stay_of(mt._active_econ(conn)[0], npc_cid)
        if tstay and tstay.get("kind") == mt.PILGRIM_KIND:
            meta = tstay.get("meta") or {}
            rec = {"npc_cid": npc_cid, "npc_name": name, "trip_id": str(tstay.get("trip_id") or ""), "mode": "stay",
                   "site_loc_id": str(meta.get("site_loc") or ""), "site_name": str(meta.get("site_name") or ""),
                   "destination": str(tstay.get("dst_sid") or "")}
        else:
            vow = st["vows"].get(pid)
            if isinstance(vow, dict) and vow.get("status") == "active":
                rec = {"npc_cid": npc_cid, "npc_name": name, "vow_id": vow["id"], "mode": "vow",
                       "site_loc_id": vow["site_loc_id"], "site_name": vow["site_name"]}
    if rec is None: return {"ok": False, "reason": "Neither of you is currently bound on a pilgrimage."}
    st["companions"][pid] = rec
    _save(conn, st)
    return {"ok": True, "companion": rec}

def vow_state_view(conn, pid, site_loc_id=None, locations=None):
    """Wave 2 API/UI view: active_vow, completed_count, available_sites, at_vow_site, has_badge, relic_present."""
    pid, st = str(pid or ""), _load(conn)
    cur = st["vows"].get(pid)
    active = dict(cur) if isinstance(cur, dict) and cur.get("status") == "active" else None
    faith, _ = _resolve_faith(conn, pid, locations=locations)
    sites, avail = holy_sites.sites_of(conn) or {}, []
    if faith:
        for loc, s in sites.items():
            sf = catalog.resolve_id(s.get("faith") or "")
            if _site_allowed(faith, sf):
                avail.append({"loc": loc, "name": s.get("name") or "", "relic": s.get("relic") or "", "faith": sf,
                              "rank": s.get("rank") or "", "county": s.get("county") or "", "x": s.get("x"), "y": s.get("y"),
                              "same_faith": sf == faith})
        avail.sort(key=lambda e: (0 if e["same_faith"] else 1, 0 if e["rank"] == holy_sites.GREAT else 1, e["loc"]))
    here_site = str(site_loc_id or "")
    here_present = bool(here_site and here_site in sites and _is_at_site(conn, pid, here_site, locations=locations))
    found_rel = _find_relic(conn, here_site) if here_present else None
    placed = (found_rel.get("blob") or {}).get("placed") if found_rel else None
    relic_present = bool(here_present and (found_rel is None or (isinstance(placed, dict) and placed.get("room") and not found_rel.get("owner"))))
    return {"active_vow": active, "completed_count": int(st["completed_count"].get(pid) or 0),
            "available_sites": avail, "at_vow_site": bool(active and _is_at_site(conn, pid, active["site_loc_id"], locations=locations)),
            "has_badge": has_pilgrim_badge(conn, pid), "relic_present": relic_present}
