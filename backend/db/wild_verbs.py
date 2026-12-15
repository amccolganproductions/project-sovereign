"""Wilderness & rural POI action verbs (Epic 4 W1B): Extractive, Frontier/Crossing, Barter & Clandestine.
ONE store: `GameState.wild_verbs_state` (Kuzu Laws #4/#10/#13; never Structure.blob or weather_state).
"""
import json, zlib
from db import (affect, carts, deeds, earshot, econ, econ_catalog as ec, finance_works as fw, graft,
                justice_engine as je, location_chain, market_crimes, merchant_travel as mt, needs,
                open_country as oc, outlaw_sites, purse, room_items, sites, temperament, tolls,
                virtues, weather, workplace)

EXTRACTIVE_KINDS = frozenset({"Mine", "Mine Shaft", "Quarry", "Logging Camp", "Iron Bog", "Charcoal Burner's Kiln", "Salt Pans", "Vineyard"})
FRONTIER_KINDS = frozenset({"Hunter's Cabin", "Ranger's Outpost", "Ferry Crossing", "Crossing", "Fishing Shack", "Alpine Cabin"})
BARTER_KINDS = frozenset({"Nomad Camp", "Scavenger's Tent", "Pearl Diver's Camp", "Farmstead"})
CLANDESTINE_KINDS = frozenset({"Overgrown Ruins", "Watchtower Ruin", "Cave Entrance", "Burial Mound", "Ancient Battlefield", "Griffon's Peak"})
_ALL_KINDS = EXTRACTIVE_KINDS | FRONTIER_KINDS | BARTER_KINDS | CLANDESTINE_KINDS
_NAME_KINDS = tuple(sorted(_ALL_KINDS - {"Mine", "Crossing"}, key=len, reverse=True))
_HUNT_KINDS, _CROSSING_KINDS = frozenset({"Hunter's Cabin", "Ranger's Outpost", "Alpine Cabin"}), frozenset({"Ferry Crossing", "Crossing"})
_SHELTER_KINDS, _DISHONEST_TRAITS = CLANDESTINE_KINDS | FRONTIER_KINDS, frozenset({"deceitful", "greedy", "arbitrary"})
_DAY_KEYS = ("tally_day", "hunt_day", "shelter_day", "rendezvous_day")
REQUISITION_GOODS = {
    "Mine": ("iron_bar", "ore_load", "stone_load"), "Mine Shaft": ("iron_bar", "ore_load", "stone_load"),
    "Iron Bog": ("iron_bar", "ore_load"), "Quarry": ("stone_load",), "Logging Camp": ("timber_load",),
    "Charcoal Burner's Kiln": ("charcoal_load", "timber_load"), "Salt Pans": ("salt_sack",), "Vineyard": ("wine_cask",),
}
_BARTER_RAW = {
    "Nomad Camp": (("nomad_saddle", "Stitched nomad saddle & tack", 28, "saddle", "barter_ware"), ("nomad_bridle", "Braided horse bridle", 12, "hide", "barter_ware"), ("road_news", "Road tidings & trail notes", 4, "", "road_news")),
    "Scavenger's Tent": (("battlefield_curio", "Silver-inlaid pommel curio", 18, "amber_brooch", "barter_curio"), ("wreck_compass", "Salvaged brass astrolabe shard", 22, "glass_cup", "barter_curio"), ("salvage_knife", "Reforged campaign knife", 14, "knife", "barter_curio")),
    "Pearl Diver's Camp": (("river_pearl", "Freshwater river pearl", 32, "silver_ring", "barter_pearl"), ("sea_pearl_clasp", "Lustrous sea-pearl clasp", 48, "amber_brooch", "barter_pearl"), ("dried_kelp_salt", "Bundle of sea-salt & shells", 6, "salt_fish", "barter_ware")),
    "Farmstead": (("farm_eggs", "Basket of fresh farm eggs", 2, "loaf", "farm_produce"), ("farm_cheese", "Wheel of farmhouse cheese", 4, "cheese_wheel", "farm_produce"), ("farm_honey", "Earthenware pot of heather honey", 5, "honey_pot", "farm_produce")),
}
_SALVAGE_TABLE = {
    "Overgrown Ruins": ("Carved stone signet fragment", 16, "amber_brooch"), "Watchtower Ruin": ("Weathered iron signal-horn", 14, "knife"),
    "Cave Entrance": ("Old iron-bound travel casket", 18, "iron_pot"), "Burial Mound": ("Ancient silver burial arm-ring", 45, "arm_ring"),
    "Ancient Battlefield": ("Notched campaign blade", 24, "sword"), "Griffon's Peak": ("Gilded hawk-bell relic", 28, "silver_ring"),
}
_rows, _one, _jloads, _crc, _today_ord = outlaw_sites._rows, outlaw_sites._one, outlaw_sites._jloads, outlaw_sites._crc, outlaw_sites._today_ord
_h01 = lambda *p: (zlib.crc32("|".join(str(x) for x in p).encode("utf-8")) % 100_000) / 100_000.0
_err = lambda reason, **kw: {"ok": False, "reason": reason, **kw}
_arch = lambda k: "extractive" if k in EXTRACTIVE_KINDS else "frontier" if k in FRONTIER_KINDS else "barter" if k in BARTER_KINDS else "clandestine" if k in CLANDESTINE_KINDS else ""

def _now_min(conn, day_ord: int) -> int:
    r = _one(conn, "MATCH (g:GameState) RETURN g.current_time ORDER BY g.id LIMIT 1") if conn is not None else None
    return max(1, int(day_ord)) * 1440 + (int(r[0]) % 1440 if (r and r[0] is not None) else 720)
def _has_col(conn, create: bool = False) -> bool:
    if conn is None: return False
    if conn.__dict__.get("_sov_ddl_wild_verbs_state"): return True
    try:
        if "wild_verbs_state" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            if not create: return False
            conn.execute("ALTER TABLE GameState ADD wild_verbs_state STRING DEFAULT ''")
        conn.__dict__["_sov_ddl_wild_verbs_state"] = True; return True
    except Exception as exc:
        if create: print(f"[wild_verbs] configure skipped: {exc}")
        return False
def configure(conn) -> None: _has_col(conn, create=True)
def load_state(conn) -> dict:
    base = {**{k: {} for k in (*_DAY_KEYS, "req_week", "salvaged")}, "seq": 0}
    if not _has_col(conn, create=False): return base
    st = _jloads((_one(conn, "MATCH (g:GameState) RETURN coalesce(g.wild_verbs_state, '') ORDER BY g.id LIMIT 1") or [""])[0])
    for k in (*_DAY_KEYS, "req_week", "salvaged"):
        if not isinstance(st.get(k), dict): st[k] = {}
    st["seq"] = int(st.get("seq") or 0); return st
def save_state(conn, data: dict, day_ord: int = 0) -> None:
    if conn is None or not isinstance(data, dict): return
    configure(conn)
    if day_ord > 7:
        for k in _DAY_KEYS:
            if isinstance(data.get(k), dict): data[k] = {mk: int(v) for mk, v in data[k].items() if int(v or 0) >= int(day_ord) - 7}
    conn.execute("MATCH (g:GameState) SET g.wild_verbs_state = $s", {"s": json.dumps(data, separators=(",", ":"))})
def _read_econ_ro(conn) -> dict:
    try:
        if conn is None or "econ_state" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}: return {}
        return _jloads((_one(conn, "MATCH (g:GameState) RETURN coalesce(g.econ_state, '') ORDER BY g.id LIMIT 1") or [""])[0])
    except Exception: return {}
def _site_meta(conn, sid: str) -> dict | None:
    s_id = str(sid or "").strip()
    if conn is None or not s_id or s_id.endswith("_scene"): return None
    if not (row := _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name, l.type, l.blob", {"id": s_id})): return None
    name, ltype, blob = str(row[0] or ""), str(row[1] or ""), _jloads(row[2])
    if ltype == "Room":
        if not (up := _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) WHERE s.type = 'Structure' RETURN s.id, s.name, s.type, s.blob ORDER BY s.id LIMIT 1", {"id": s_id})): return None
        s_id, name, ltype, blob = str(up[0]), str(up[1] or ""), str(up[2] or ""), _jloads(up[3])
    parent_poi, kind = "", (ltype if ltype in ("Mine", "Crossing") else "")
    if ltype == "Structure":
        lp = blob.get("landmark_plan") if isinstance(blob.get("landmark_plan"), dict) else {}
        kind = next((c.strip() for c in (blob.get("kind"), blob.get("charter_subcategory"), lp.get("kind"), oc.kind_of(blob, name)) if isinstance(c, str) and c.strip() in _ALL_KINDS), "")
        if (par := _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) WHERE p.type IN ['Mine', 'Crossing'] RETURN p.id, p.type ORDER BY p.id LIMIT 1", {"id": s_id})):
            parent_poi, kind = str(par[0] or ""), (kind or str(par[1] or ""))
        if not kind and not (blob.get("kind") or blob.get("charter_subcategory")): kind = next((k for k in _NAME_KINDS if k.lower() in name.lower()), "")
    elif not kind: return None
    return {"id": s_id, "name": name, "type": ltype, "kind": kind, "archetype": arch, "blob": blob, "parent_poi_id": parent_poi, "county_id": location_chain.county_of_location(conn, s_id) or ""} if (arch := _arch(kind)) else None
def _char_loc(conn, cid: str, locations=None) -> str:
    if not (c_id := str(cid or "").strip()): return ""
    if isinstance(locations, dict) and locations.get(c_id): return str(locations[c_id])
    r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": c_id})
    return str(r[0] or "") if r else ""
def _is_present(conn, cid: str, meta: dict, locations=None) -> bool:
    if not (loc := _char_loc(conn, cid, locations=locations) if (cid and meta) else ""): return False
    targets = {meta["id"]} | ({meta["parent_poi_id"]} if meta.get("parent_poi_id") else set())
    return loc in targets or bool(targets & {n for n, _ in location_chain._chain(conn, loc)})
def _owns_county(conn, pid: str, county_id: str) -> bool:
    p_id, cid = str(pid or ""), str(county_id or "")
    if conn is None or not p_id or not cid: return False
    return cid in set(sites.counties_held(conn, p_id) or ()) or bool((tid := tolls.county_title(conn, cid)) and _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id ORDER BY t.id LIMIT 1", {"p": p_id, "t": str(tid)}))
def _is_hidden_site(conn, p_id: str, meta: dict) -> bool:
    if conn is None or not meta: return False
    hid = sites.hidden_ids(conn, viewer_cid=p_id) | sites.hidden_secret_pois(conn, viewer_cid=p_id)
    return bool(meta["id"] in hid or (meta.get("parent_poi_id") and meta["parent_poi_id"] in hid))
def _gate(conn, pid, sid, allow, msg, *, locations=None, own=False):
    p_id, meta = str(pid or ""), _site_meta(conn, sid)
    if not p_id or not meta or not ((meta["archetype"] == allow) if isinstance(allow, str) else (meta["kind"] in allow)): return "", None, _err(msg)
    if not _is_present(conn, p_id, meta, locations=locations):
        if _is_hidden_site(conn, p_id, meta): return "", None, _err(msg)
        return "", None, _err("You must stand at the site in person.")
    if own and not _owns_county(conn, p_id, meta["county_id"]): return "", None, _err("Only the lord of this county may give that order.")
    return p_id, meta, None
def _site_nodes(conn, meta: dict) -> set[str]:
    nodes = {meta["id"]} | ({meta["parent_poi_id"]} if meta.get("parent_poi_id") else set())
    for hop in ("", "-[:CONTAINS]->(:LocationNode)"):
        nodes.update(str(r[0]) for r in _rows(conn, f"MATCH (s:LocationNode {{id: $s}}){hop}-[:CONTAINS]->(r:LocationNode) RETURN r.id ORDER BY r.id", {"s": meta["id"]}) if r and r[0])
    return nodes
def _site_staff(conn, meta: dict) -> list[dict]:
    sids = [meta["id"]] + ([str(r[0]) for r in _rows(conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) RETURN s.id ORDER BY s.id", {"p": meta["id"]}) if r and r[0]] if meta["type"] in ("Mine", "Crossing") else [])
    prim = {w["id"]: w for sid in sids for w in workplace.workers_at(conn, sid) if "Player" not in (w.get("roles") or ())}
    rest = {w["id"]: w for sid in sids for w in workplace.workers_or_located(conn, sid) if w["id"] not in prim and "Player" not in (w.get("roles") or ())}
    return [prim[k] for k in sorted(prim)] + [rest[k] for k in sorted(rest)]
def _witnesses_at(conn, actor_cid: str, meta: dict, locations=None, exclude=()) -> list[str]:
    nodes, excl = _site_nodes(conn, meta), {str(actor_cid)} | {str(x) for x in (exclude or ()) if x}
    wits = {str(c) for c, lid in (locations or {}).items() if c and str(c) not in excl and str(lid or "") in nodes} if isinstance(locations, dict) else set()
    wits.update(cid for r in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ns AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles RETURN DISTINCT c.id ORDER BY c.id", {"ns": sorted(nodes)})
                if (cid := str(r[0] or "")) and cid not in excl and not (isinstance(locations, dict) and cid in locations and str(locations[cid] or "") not in nodes))
    return sorted(wits)[:12]
def _mint_item(conn, owner_cid: str, iid: str, name: str, value_d: int, blob: dict) -> str:
    if _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.id", {"id": str(iid)}) is None:
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})", {"id": str(iid), "n": str(name or "Item"), "v": max(1, int(value_d or 1)), "b": json.dumps(blob if isinstance(blob, dict) else {})})
    conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": str(iid)})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": str(owner_cid), "i": str(iid)})
    return str(iid)
def _pay_site(conn, p_id: str, meta: dict, amt: int, d_ord: int, why: str) -> tuple[int, str, str]:
    staff = _site_staff(conn, meta); rcid, est = (staff[0]["id"] if staff else ""), None
    if rcid: dst = (purse.CHAR, rcid)
    elif meta["county_id"]: est = econ.load(conn); econ.county(est, meta["county_id"]); dst = (purse.FOLK, meta["county_id"])
    else: return 0, "", "No local keeper stands here to settle coin."
    if purse.balance(conn, (purse.CHAR, p_id)) < amt: return 0, "", "Your purse cannot cover that sum."
    if (moved := purse.transfer(conn, (purse.CHAR, p_id), dst, amt, why, partial=False, day_ord=d_ord, econ_st=est)) < amt: return 0, "", "The coin transfer could not be completed."
    if est is not None: econ.save(conn, est)
    return moved, rcid, ""
def _record_witnessed(conn, kind: str, actor: str, meta: dict, now_min: int, wits: list, *, victim="", partners=(), facts=(), tag="", why="") -> str:
    did = deeds.record(conn, kind, actor, partner_ids=partners, victim_id=victim, place_id=meta["id"], county_id=meta["county_id"], minute=now_min, facts=list(facts), origin="wild_verbs", deed_id=f"deed_{kind}_{_crc(tag)}") or ""
    shows, betrays = virtues.DEED_VIRTUES.get(kind, ((), ()))
    for w in wits:
        if did: deeds.learn(conn, w, did, "saw", now_min, feel=False, queue=False)
        virtues.judge(conn, w, actor, shows, betrays, virtues.W_FIRSTHAND, why or kind, deed_id=did, wronged=(w == victim))
    return did
def _county_rangers(conn, county_id: str, exclude=()) -> list[dict]:
    if conn is None or not county_id: return []
    excl, out, seen = {str(x) for x in (exclude or ()) if x}, [], set()
    for hop in ("-[:CONTAINS]->(:LocationNode)", ""):
        for sid, sname, raw in _rows(conn, f"MATCH (c:LocationNode {{id: $c}}){hop}-[:CONTAINS]->(s:LocationNode {{type: 'Structure'}}) RETURN s.id, s.name, s.blob ORDER BY s.id", {"c": str(county_id)}):
            b = _jloads(raw)
            if sid in seen or str(sid).endswith("_scene") or (str(b.get("kind") or b.get("charter_subcategory") or "") or (oc.kind_of(b, str(sname or "")) or "")) != "Ranger's Outpost": continue
            seen.add(sid)
            for w in (workplace.workers_at(conn, str(sid)) or workplace.workers_or_located(conn, str(sid))):
                if w["id"] not in excl and "Player" not in (w.get("roles") or ()): out.append(w); excl.add(w["id"])
    return sorted(out, key=lambda x: x["id"])
def _county_sightings(conn, county_id: str, day_ord: int) -> list[dict]:
    if conn is None or not (cid := str(county_id or "").strip()): return []
    out, seen, w = [], set(), mt.hop_table(conn)
    nc, sc = (w.get("node_county") or {}), (w.get("settlement_county") or {})
    for j in mt._journeys(conn):
        if j.get("dissolved") or j.get("is_player"): continue
        cg, rc = (j.get("cargo") or {}), [str(r[1]) for r in (j.get("route_counties") or ()) if isinstance(r, (list, tuple)) and len(r) >= 2]
        if cid not in (str(cg.get("origin_county") or ""), str(cg.get("dest_county") or ""), str(sc.get(j.get("from")) or nc.get(j.get("from")) or ""), str(sc.get(j.get("to")) or nc.get(j.get("to")) or "")) and cid not in rc: continue
        if (ch_id := str(j.get("char_id") or j.get("trip_id") or "")) and ch_id not in seen:
            seen.add(ch_id); jk = "carter" if mt._is_cart_row(j) else ("merchant" if j.get("kind") in mt.MERCHANT_KINDS else "traveller")
            out.append({"kind": jk, "cid": ch_id, "name": str(j.get("char_name") or jk.title()), "good": str(cg.get("good") or "")})
    for cart_id, cart in sorted((_read_econ_ro(conn).get("carts") or {}).items()):
        if not isinstance(cart, dict): continue
        last = cart.get("last") if isinstance(cart.get("last"), dict) else {}
        lday = max(int(cart.get("last_carter_day") or 0), int(last.get("day") or 0))
        if lday <= 0 or (day_ord > 0 and day_ord - lday > 14) or cid not in (str(last.get("from") or ""), str(last.get("to") or ""), str(cart.get("home_cid") or "")) or (ccid := str(cart.get("carter") or cart_id)) in seen: continue
        seen.add(ccid); nm = str(cart.get("last_carter_name") or "") or (str(r[0] or "") if (cart.get("carter") and (r := _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": str(cart["carter"])}))) else "")
        out.append({"kind": "carter", "cid": ccid, "name": nm or "Carter", "good": str(last.get("good") or ""), "day": lday})
    return out[:12]

# --- 1. Heavy Extractive Governance -----------------------------------------
def inspect_extractive_tally(conn, pid, sid, day_ord, *, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, "extractive", "No extractive works stand here to inspect.", locations=locations, own=True)
    if err: return err
    d_ord, cid = _today_ord(conn, day_ord), meta["county_id"]
    now_min, st, lkey = _now_min(conn, d_ord), load_state(conn), f"{p_id}|{meta['id']}"
    if int(st["tally_day"].get(lkey) or 0) == d_ord: return _err("You have already inspected these tallies today.", already_checked=True)
    staff = _site_staff(conn, meta); keeper = staff[0] if staff else None
    if not keeper:
        for ind in ((_read_econ_ro(conn).get("counties") or {}).get(cid) or {}).get("industries") or ():
            if isinstance(ind, dict) and ind.get("master_cid") and str(ind.get("site_id") or "") in (meta["id"], meta.get("parent_poi_id") or ""):
                if (r := _one(conn, "MATCH (c:Character {id: $id}) WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.name", {"id": str(ind["master_cid"])})):
                    keeper = {"id": str(r[0]), "name": str(r[1] or "")}; break
    corr = graft.corruption_of(_jloads((_one(conn, "MATCH (c:LocationNode {id: $c}) RETURN coalesce(c.blob, '')", {"c": cid}) or [""])[0]))
    st["tally_day"][lkey] = d_ord; save_state(conn, st, d_ord)
    if not keeper: return {"ok": True, "found": False, "caught": False, "crime": "", "culprit_cid": "", "corruption": corr, "deed_id": "", "case_id": "", "site_id": meta["id"], "kind": meta["kind"], "reason": "No keeper stands here to answer for the tallies."}
    kcid, kname = keeper["id"], keeper["name"]
    toks = {str(t).strip().lower() for grp in (_one(conn, "MATCH (c:Character {id: $id}) RETURN c.visible_traits, c.hidden_traits, c.values", {"id": kcid}) or ()) for t in (grp or ())}
    dishonest = bool((toks & _DISHONEST_TRAITS) or int((temperament.values_of(conn, kcid) or {}).get("greed") or 0) >= market_crimes.GREED_THRESHOLD)
    if not (dishonest or corr >= 45 or (corr >= 20 and _h01("ext_tally", meta["id"], kcid, d_ord // 7) < corr / 100.0)):
        return {"ok": True, "found": False, "caught": False, "crime": "", "culprit_cid": kcid, "culprit_name": kname, "corruption": corr, "deed_id": "", "case_id": "", "site_id": meta["id"], "kind": meta["kind"], "reason": "The tallies and weights check true."}
    use_emb = corr >= 45 and meta["kind"] in ("Mine", "Mine Shaft", "Iron Bog")
    crime, tag, did, case_id = ("embezzlement" if use_emb else "false_measure"), f"ext_{_crc(meta['id'])}_d{d_ord}", "", ""
    if not use_emb and (res := market_crimes.record_crime(conn, "false_measure", kcid, cid, d_ord, tag=tag, extra_detail={"site_id": meta["id"], "kind": meta["kind"]})): did, case_id = str(res.get("deed") or ""), str(res.get("case") or "")
    if not did:
        _l, fid = market_crimes._county_soke(conn, cid)
        did = deeds.record(conn, crime, kcid, victim_id=p_id, place_id=meta["id"], fort_id=fid, county_id=cid, minute=now_min, crime_key=crime, origin="extractive_tally", deed_id=f"deed_{crime}_{_crc(f'{meta['id']}|{kcid}|{d_ord}')}") or ""
        case_id = je.mint_case(conn, f"{crime}_{cid}_{kcid}_{tag}", crime, kcid, accuser_id=p_id, victim_id=p_id, fort_id=fid, county_id=cid, minted_minute=now_min, detail={"site_id": meta["id"], "kind": meta["kind"], "corruption": corr}, deed_id=did, state="accused") or ""
    if case_id: je.mark_lord_told(conn, case_id, now_min)
    if did: deeds.learn(conn, p_id, did, "saw", now_min, feel=False, queue=False)
    shows, betrays = virtues.DEED_VIRTUES.get(crime, ((), ("Honest",)))
    for w in _witnesses_at(conn, p_id, meta, locations=locations):
        if w != kcid:
            if did: deeds.learn(conn, w, did, "saw", now_min, feel=False, queue=False)
            virtues.judge(conn, w, kcid, shows, betrays, virtues.W_FIRSTHAND, f"extractive {crime}", deed_id=did)
        virtues.judge(conn, w, p_id, ("Just",), (), virtues.W_FIRSTHAND, "inspected extractive tallies", deed_id=did)
    return {"ok": True, "found": True, "caught": True, "crime": crime, "culprit_cid": kcid, "culprit_name": kname, "corruption": corr, "deed_id": did, "case_id": case_id, "site_id": meta["id"], "kind": meta["kind"], "reason": f"Short tallies caught ({crime.replace('_', ' ')}); entered on your hall roll."}

def requisition_materials(conn, pid, sid, good, qty, day_ord, *, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, "extractive", "No extractive works stand here to requisition from.", locations=locations, own=True)
    if err: return err
    cid, allowed = meta["county_id"], REQUISITION_GOODS.get(meta["kind"], ())
    if not (g := str(good or (allowed[0] if allowed else "")).strip()) or g not in allowed or g not in ec.GOODS: return _err(f"{meta['kind']} cannot supply {g or 'that good'}.")
    d_ord, want = _today_ord(conn, day_ord), max(1, min(3, int(qty or 1)))
    wk, st = d_ord // 7, load_state(conn)
    if int(st["req_week"].get(meta["id"]) or -1) == wk: return _err("This site has already met an emergency requisition this week.", already_requisitioned=True)
    est = econ.load(conn); have = float((econ.county(est, cid).get("stock") or {}).get(g, 0.0) or 0.0)
    if have < 1.0 or (taken := econ.take(est, cid, g, min(float(want), have))) <= 0: return _err(f"County stocks hold no spare {ec.good_name(g)} to requisition.")
    to_works, to_cellar, dest, fort_id, work_key = 0.0, 0.0, "cellar", (fw._seat_fort_of(conn, cid) or ""), ""
    works = fw.works_of(fw._county_blob(conn, cid)); act = works.get("active")
    if isinstance(act, dict) and isinstance(act.get("materials"), dict) and g in act["materials"]:
        got = act.setdefault("got", {})
        if (need_rem := round(max(0.0, float(act["materials"][g] or 0.0) - float(got.get(g) or 0.0)), 2)) > 0:
            to_works = round(min(taken, need_rem), 2); nv = round(float(got.get(g) or 0.0) + to_works, 2)
            got[g] = int(nv) if nv == int(nv) else nv; work_key = str(act.get("key") or "")
            miss = {mg: (int(v) if v == int(v) else v) for mg in sorted(act["materials"]) if (v := round(max(0.0, float(act["materials"][mg] or 0.0) - float(got.get(mg) or 0.0)), 2)) > 0}
            if miss: act["lacks"] = sorted(miss); econ.set_extra_want(est, cid, f"work:{work_key}", miss)
            else: act.pop("lacks", None); act.pop("mat_wait", None); econ.clear_extra_want(est, cid, f"work:{work_key}")
            fw._save_works(conn, cid, works); dest = "works"
    if (rem := round(taken - to_works, 2)) > 0:
        if fort_id and not econ.is_fort_besieged(est, fort_id): econ.barn_give(est, fort_id, g, rem, conn=conn); to_cellar = rem
        elif to_works <= 0:
            econ.give(est, cid, g, taken)
            return _err("Your seat castle is besieged and cannot receive requisitioned stock." if (fort_id and econ.is_fort_besieged(est, fort_id)) else "No active county work or seat castle cellar can receive the requisition.")
        else: econ.give(est, cid, g, rem); taken = to_works
    econ.save(conn, est); st["req_week"][meta["id"]] = wk; save_state(conn, st, d_ord)
    return {"ok": True, "site_id": meta["id"], "kind": meta["kind"], "good": g, "qty": taken, "destination": dest, "to_works": to_works, "to_cellar": to_cellar, "work_key": work_key, "fort_id": fort_id}

# --- 2. Frontier & Crossing Verbs -------------------------------------------
def crossing_weather_status(conn, county_id, node_id=None) -> dict:
    if conn is None: return {"flood": False, "ice": False, "storm": False, "label": "Passable", "sky": "clear", "temp": 12.0, "strength": 0.0, "lying": 0.0}
    w = weather.weather_at(conn, node_id=node_id, county_id=county_id) or {}
    sky, storm, strength = str(w.get("sky") or "clear").lower(), bool(w.get("storm")), float(w.get("strength") or 0.0)
    temp, lying = float(w.get("temp") if w.get("temp") is not None else 12.0), float(w.get("lying") or 0.0)
    flood, ice = bool(sky == "rain" and (storm or strength >= 0.65)), bool(temp <= -2.0 and lying >= 0.35)
    return {"flood": flood, "ice": ice, "storm": storm, "label": ("Flooded" if flood else "Frozen" if ice else "Storm-swept" if storm else "Passable"), "sky": sky, "temp": round(temp, 1), "strength": round(strength, 2), "lying": round(lying, 2)}
def wild_hunt(conn, pid, sid, *, companion_cid=None, day_ord=0, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, _HUNT_KINDS, "This is no hunting lodge or frontier base.", locations=locations)
    if err: return err
    d_ord, cid = _today_ord(conn, day_ord), meta["county_id"]
    now_min, st, lkey = _now_min(conn, d_ord), load_state(conn), f"{p_id}|{meta['id']}"
    if int(st["hunt_day"].get(lkey) or 0) == d_ord: return _err("You have already hunted from this ground today.", already_hunted=True)
    own, lord_cid, staff = _owns_county(conn, p_id, cid), (market_crimes._county_soke(conn, cid)[0] if cid else ""), _site_staff(conn, meta)
    auth = [x for x in (lord_cid, (staff[0]["id"] if staff else "")) if x and x != p_id]
    op = _one(conn, "MATCH (l:Character)-[r:OPINION_OF]->(p:Character {id: $p}) WHERE l.id IN $ls RETURN coalesce(r.score, 0) ORDER BY r.score DESC LIMIT 1", {"ls": auth, "p": p_id}) if auth else None
    permitted = bool(own or not lord_cid or lord_cid == p_id or (op and int(op[0] or 0) >= 60))
    st["hunt_day"][lkey] = d_ord; st["seq"] = int(st.get("seq") or 0) + 1
    iid = _mint_item(conn, p_id, f"venison_{_crc(f'{p_id}|{meta['id']}|{d_ord}|{st['seq']}')}", "Haunch of venison", 4, {"kind": "wild_meat", "good_key": "meat_pie", "source": "hunt", "site_id": meta["id"], "county_id": cid, "kept": "carried", "carrier": p_id})
    save_state(conn, st, d_ord); comp = str(companion_cid or "").strip()
    if permitted:
        partners = ((comp,) if (comp and comp != p_id and _is_present(conn, comp, meta, locations=locations) and _one(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles RETURN c.id", {"c": comp})) else ())
        did = deeds.record(conn, "hunt", p_id, partner_ids=partners, place_id=meta["id"], county_id=cid, minute=now_min, facts=[f"site:{meta['id']}", f"kind:{meta['kind']}"], origin="wild_hunt", deed_id=f"deed_hunt_{_crc(f'{p_id}|{meta['id']}|{d_ord}')}") or ""
        if partners: virtues.judge(conn, partners[0], p_id, ("Brave", "Generous"), (), virtues.W_FIRSTHAND, "shared wild hunt", deed_id=did, graced=True)
        return {"ok": True, "permitted": True, "poaching": False, "witnessed": False, "site_id": meta["id"], "item_id": iid, "deed_kind": "hunt", "deed_id": did, "companion_cid": partners[0] if partners else ""}
    wits = _witnesses_at(conn, p_id, meta, locations=locations)
    if not wits:
        for rg in _county_rangers(conn, cid, exclude=(p_id,)):
            if _h01("poach_ranger", p_id, meta["id"], d_ord) < 0.45: wits.append(rg["id"]); break
    dkind = "theft" if wits else ""
    did = (_record_witnessed(conn, dkind, p_id, meta, now_min, wits, victim=lord_cid, facts=("poaching", f"site:{meta['id']}"), tag=f"poach|{p_id}|{meta['id']}|{d_ord}", why="poaching in foreign woods") if wits else "")
    return {"ok": True, "permitted": False, "poaching": True, "witnessed": bool(wits), "witnesses": wits, "site_id": meta["id"], "item_id": iid, "deed_kind": dkind, "deed_id": did}
def hunt_site_info(conn, pid, sid, *, locations=None) -> dict | None:
    """Read-only lodge validation & permission check for `hunts.py` (preserves `wild_hunt` contract)."""
    meta = _site_meta(conn, sid)
    if not meta or meta["kind"] not in _HUNT_KINDS: return None
    p_id, cid = str(pid or ""), meta["county_id"]
    present = _is_present(conn, p_id, meta, locations=locations) if p_id else False
    if not present and _is_hidden_site(conn, p_id, meta): return None
    own, lord_cid, staff = (_owns_county(conn, p_id, cid) if p_id else False), (market_crimes._county_soke(conn, cid)[0] if cid else ""), _site_staff(conn, meta)
    auth = [x for x in (lord_cid, (staff[0]["id"] if staff else "")) if x and x != p_id]
    op = _one(conn, "MATCH (l:Character)-[r:OPINION_OF]->(p:Character {id: $p}) WHERE l.id IN $ls RETURN coalesce(r.score, 0) ORDER BY r.score DESC LIMIT 1", {"ls": auth, "p": p_id}) if (auth and p_id) else None
    return {"site_id": meta["id"], "name": meta["name"], "kind": meta["kind"], "county_id": cid, "present": present, "own_county": own,
            "lord_cid": lord_cid, "permitted": bool(own or not lord_cid or lord_cid == p_id or (op and int(op[0] or 0) >= 60)), "meta": meta}
def ranger_intel(conn, pid, sid, day_ord, *, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, {"Ranger's Outpost"}, "This is not a Ranger's Outpost.", locations=locations)
    if err: return err
    d_ord, cid, staff = _today_ord(conn, day_ord), meta["county_id"], _site_staff(conn, meta)
    if not staff: return _err("No ranger staffs this outpost.")
    rev = outlaw_sites.reveal_county_secret(conn, p_id, cid, how="ranger", day_ord=d_ord) if cid else {"ok": False, "revealed": False, "site_id": ""}
    return {"ok": True, "site_id": meta["id"], "county_id": cid, "staffed": True, "ranger_cid": staff[0]["id"], "ranger_name": staff[0]["name"], "revealed": bool(rev.get("revealed")), "revealed_site_id": str(rev.get("site_id") or ""), "revealed_name": str(rev.get("name") or ""), "revealed_kind": str(rev.get("kind") or ""), "sightings": _county_sightings(conn, cid, d_ord)}
def _apply_storm_shelter(conn, p_id: str, meta: dict, d_ord: int, allow_flood: bool = False, allow_ice: bool = False) -> dict:
    ws = crossing_weather_status(conn, meta["county_id"], meta["id"])
    if not (ws["storm"] or (allow_flood and ws["flood"]) or (allow_ice and ws["ice"])): return _err("There is no foul weather here to shelter from.", weather_status=ws)
    st, lkey = load_state(conn), f"{p_id}|{meta['id']}"
    if int(st["shelter_day"].get(lkey) or 0) == d_ord: return _err("You have already taken storm shelter here today.", already_sheltered=True, weather_status=ws)
    now_min = _now_min(conn, d_ord)
    try: affect.comfort(conn, p_id, "fire", now_min=now_min)
    except Exception: pass
    lvls = needs.fill(conn, p_id, now_min, why="storm shelter", tag="wild_verbs", energy=15, ease=10)
    st["shelter_day"][lkey] = d_ord; save_state(conn, st, d_ord)
    return {"ok": True, "act": "shelter", "site_id": meta["id"], "kind": meta["kind"], "energy": (lvls or {}).get("energy"), "weather_status": ws, "narration": "You huddle out of the weather until warmth returns."}
def ferry_or_crossing_act(conn, pid, sid, act, *, bribe_d=0, day_ord=0, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, _CROSSING_KINDS, "This is not a ferry or river crossing.", locations=locations)
    if err: return err
    act_k, d_ord, cid = str(act or "").strip().lower(), _today_ord(conn, day_ord), meta["county_id"]
    if act_k not in ("night_bribe", "sightings", "shelter"): return _err(f"Unknown crossing action: {act}.")
    ws = crossing_weather_status(conn, cid, meta["id"])
    if act_k == "sightings": return {"ok": True, "act": "sightings", "site_id": meta["id"], "county_id": cid, "sightings": _county_sightings(conn, cid, d_ord), "weather_status": ws}
    if act_k == "shelter": return _apply_storm_shelter(conn, p_id, meta, d_ord, allow_flood=True, allow_ice=True)
    if (amt := int(bribe_d or 0)) <= 0: return _err("A night-crossing bribe must be positive coin.")
    moved, rcid, perr = _pay_site(conn, p_id, meta, amt, d_ord, f"Night crossing bribe at {meta['name']}")
    if perr: return _err(perr)
    wits = _witnesses_at(conn, p_id, meta, locations=locations, exclude=({rcid} if rcid else ()))
    did = (_record_witnessed(conn, "bribery", p_id, meta, _now_min(conn, d_ord), wits, victim=rcid, facts=(f"site:{meta['id']}", f"pence:{moved}", "night_crossing"), tag=f"bribe|{p_id}|{meta['id']}|{d_ord}", why="night crossing bribe") if wits else "")
    return {"ok": True, "act": "night_bribe", "site_id": meta["id"], "pence": moved, "recipient_cid": rcid, "witnessed": bool(wits), "witnesses": wits, "deed_id": did, "weather_status": ws}

# --- 3. Quirky Barter POIs & Farmstead Produce ------------------------------
def barter_catalog(conn, sid) -> list[dict]:
    meta = _site_meta(conn, sid)
    return ([{"key": k, "name": n, "price_d": p, "good_key": gk, "kind": kd, "poi_kind": meta["kind"]} for k, n, p, gk, kd in _BARTER_RAW.get(meta["kind"], ())] if (meta and meta["archetype"] == "barter") else [])
def barter_buy(conn, pid, sid, item_key, day_ord, *, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, "barter", "No barter camp or farmstead stands here.", locations=locations)
    if err: return err
    ikey = str(item_key or "").strip()
    if not (ware := next((w for w in barter_catalog(conn, meta["id"]) if w["key"] == ikey or w["name"].lower() == ikey.lower()), None)): return _err("No such ware is offered here.")
    d_ord, cid = _today_ord(conn, day_ord), meta["county_id"]
    moved, seller_cid, perr = _pay_site(conn, p_id, meta, int(ware["price_d"]), d_ord, f"Barter at {meta['name']}: {ware['name']}")
    if perr: return _err(perr)
    st = load_state(conn); st["seq"] = int(st.get("seq") or 0) + 1
    iid = _mint_item(conn, p_id, f"barter_{_crc(f'{p_id}|{meta['id']}|{ware['key']}|{d_ord}|{st['seq']}')}", ware["name"], moved, {"kind": ware["kind"], "item_key": ware["key"], "good_key": ware["good_key"], "source": "barter", "site_id": meta["id"], "county_id": cid, "bought_day": d_ord, "kept": "carried", "carrier": p_id})
    save_state(conn, st, d_ord)
    out = {"ok": True, "site_id": meta["id"], "kind": meta["kind"], "item_key": ware["key"], "item_id": iid, "item_name": ware["name"], "pence": moved, "seller_cid": seller_cid}
    if ware["key"] == "road_news": out["sightings"] = _county_sightings(conn, cid, d_ord)
    return out

# --- 4. Shared Clandestine Unpeopled Layer ----------------------------------
def _stash_room(conn, meta: dict, *, create: bool = False) -> str:
    for step in ((False, True) if create else (False,)):
        if step:
            try: oc.mint_scene_room(conn, meta["id"])
            except Exception: pass
        for r in _rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) RETURN r.id ORDER BY r.id", {"s": meta["id"]}):
            if r and r[0] and room_items.is_stash_room(conn, str(r[0])): return str(r[0])
    return ""
def stash_deposit(conn, pid, sid, item_id, *, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, "clandestine", "No clandestine hiding spot stands here.", locations=locations)
    if err or not (iid := str(item_id or "").strip()): return err or _err("No item named to stash.")
    if not (irow := _one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id, coalesce(i.bonus, ''), coalesce(i.blob, '')", {"c": p_id, "i": iid})): return _err("You do not carry that item.")
    bonus, raw_b, ib = str(irow[1] or "").strip().lower(), str(irow[2] or ""), _jloads(irow[2])
    ikind, kept = str(ib.get("kind") or "").strip().lower(), str(ib.get("kept") or "").strip().lower()
    from db import stables as _st_wv
    if (bonus in ("key", "chest", "strongbox", "tinderbox", "light") or ikind in ("key", "keys", "letter", "chest", "strongbox")
            or iid.startswith(("key_", "ltr_")) or ib.get("letter_meta") or ib.get("unsellable") or ib.get("starter_kit")
            or _st_wv.in_livery_of_other(raw_b, p_id)):
        return _err("That item cannot be placed into a dead-drop stash.")
    if (isinstance(ib.get("placed"), dict) or ib.get("in_station") or kept not in ("", "carried", "worn")
            or _one(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(:LocationNode) RETURN i.id ORDER BY i.id LIMIT 1", {"i": iid}) is not None):
        return _err("You must be carrying that item on your person to stash it.")
    if not (sroom := _stash_room(conn, meta, create=True)): return _err("No sheltered recess is ready here to hide a stash.")
    res = room_items.drop_items(conn, p_id, sroom, [iid], _now_min(conn, _today_ord(conn)), spot="floor")
    return ({"ok": True, "action": "deposit", "site_id": meta["id"], "room_id": sroom, "item_id": iid} if res.get("ok") else _err(str(res.get("reason") or "Could not stash item.")))
def stash_take(conn, pid, sid, item_id, *, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, "clandestine", "No clandestine stash stands here.", locations=locations)
    if err or not (iid := str(item_id or "").strip()): return err or _err("No item named to take.")
    if not (sroom := _stash_room(conn, meta, create=False)): return _err("Nothing is hidden here.")
    res = room_items.pickup_items(conn, p_id, sroom, [iid], _now_min(conn, _today_ord(conn)), locations=locations)
    return ({"ok": True, "action": "take", "site_id": meta["id"], "room_id": sroom, "item_id": iid, "stolen": bool(res.get("stolen")), "seen": bool(res.get("seen"))} if res.get("ok") else _err(str(res.get("reason") or "That item is not hidden here.")))
def clandestine_rendezvous(conn, pid, partner_cid, sid, day_ord, *, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, "clandestine", "No clandestine meeting ground stands here.", locations=locations)
    if err or not (part_id := str(partner_cid or "").strip()) or part_id == p_id: return err or _err("Name a living partner for the rendezvous.")
    if not _is_present(conn, part_id, meta, locations=locations) or not _one(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false RETURN c.id", {"c": part_id}): return _err("Your partner must meet you here in person.")
    cur_loc = _char_loc(conn, p_id, locations=locations)
    if earshot.scene_of(conn, cur_loc) is not None or location_chain.fort_of_location(conn, cur_loc) is not None: return _err("Too many ears are near — step away from keep and town grounds.")
    d_ord, cid = _today_ord(conn, day_ord), meta["county_id"]
    now_min, st, lkey = _now_min(conn, d_ord), load_state(conn), f"{p_id}|{meta['id']}"
    if int(st["rendezvous_day"].get(lkey) or 0) == d_ord: return _err("You have already held a secret rendezvous here today.", already_met=True)
    rangers = _county_rangers(conn, cid, exclude=(p_id, part_id))
    spotter = rangers[0] if (rangers and _h01("clandestine_spot", p_id, part_id, meta["id"], d_ord) < 0.35) else None
    did = (_record_witnessed(conn, "concealment", p_id, meta, now_min, [spotter["id"]], partners=(part_id,), facts=(f"site:{meta['id']}", "clandestine_rendezvous", f"spotter:{spotter['id']}"), tag=f"rend|{p_id}|{part_id}|{meta['id']}|{d_ord}", why="spotted clandestine rendezvous") if spotter else "")
    if not spotter:
        for who in (p_id, part_id):
            try: affect.comfort(conn, who, "company", now_min=now_min)
            except Exception: pass
    st["rendezvous_day"][lkey] = d_ord; save_state(conn, st, d_ord)
    return {"ok": True, "site_id": meta["id"], "partner_cid": part_id, "county_id": cid, "out_of_earshot": True, "ranger_post_staffed": bool(rangers), "spotted": bool(spotter), "spotter_cid": spotter["id"] if spotter else "", "spotter_name": spotter["name"] if spotter else "", "deed_id": did}
def clandestine_salvage(conn, pid, sid, day_ord, *, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, "clandestine", "Nothing of the old world stands here to salvage.", locations=locations)
    if err: return err
    d_ord, cid, st = _today_ord(conn, day_ord), meta["county_id"], load_state(conn)
    if meta["id"] in st["salvaged"]: return _err("Nothing worth taking remains here.", already_salvaged=True)
    item_name, val_d, gk = _SALVAGE_TABLE[meta["kind"]]
    iid = _mint_item(conn, p_id, f"salvage_{_crc(f'{meta['id']}|{meta['kind']}')}", item_name, val_d, {"kind": "clandestine_salvage", "good_key": gk, "site_id": meta["id"], "site_kind": meta["kind"], "county_id": cid, "salvaged_day": d_ord, "grave_goods": (meta["kind"] == "Burial Mound"), "kept": "carried", "carrier": p_id})
    st["salvaged"][meta["id"]] = {"day": d_ord, "by": p_id, "item_id": iid}; save_state(conn, st, d_ord)
    did, wits, new_stress = "", [], None
    if meta["kind"] == "Burial Mound":
        now_min, wits = _now_min(conn, d_ord), _witnesses_at(conn, p_id, meta, locations=locations)
        did = _record_witnessed(conn, "church_seized", p_id, meta, now_min, wits, facts=(f"site:{meta['id']}", "sacrilege", "burial_mound"), tag=f"barrow|{p_id}|{meta['id']}", why="disturbed burial mound")
        new_stress = affect.feel(conn, p_id, stress=12, now_min=now_min, why="disturbed a burial mound", tag="wild_verbs")
    return {"ok": True, "site_id": meta["id"], "kind": meta["kind"], "item_id": iid, "item_name": item_name, "value_d": val_d, "sacrilege": (meta["kind"] == "Burial Mound"), "deed_id": did, "witnesses": wits, "stress": new_stress}
def storm_shelter(conn, pid, sid, day_ord, *, locations=None) -> dict:
    p_id, meta, err = _gate(conn, pid, sid, _SHELTER_KINDS, "No wilderness shelter stands here.", locations=locations)
    is_fr = bool(meta and meta["kind"] in FRONTIER_KINDS)
    return err if err else _apply_storm_shelter(conn, p_id, meta, _today_ord(conn, day_ord), allow_flood=is_fr, allow_ice=is_fr)

# --- 5. Read-Only Wave 2 API/UI View ----------------------------------------
def wild_verbs_view(conn, pid, sid, *, locations=None) -> dict:
    empty = {"ok": False, "sid": str(sid or ""), "site_id": str(sid or ""), "name": "", "county_id": "", "archetype": "none", "kind": "", "present": False, "own_county": False, "weather_status": crossing_weather_status(None, ""), "carter_note": None, "barter_items": [], "stash_items": [], "salvaged": False, "actions": [], "requisition_goods": []}
    meta = _site_meta(conn, sid)
    if not meta: return empty
    p_id, s_id, cid, kind, arch = str(pid or ""), meta["id"], meta["county_id"], meta["kind"], meta["archetype"]
    present = _is_present(conn, p_id, meta, locations=locations) if p_id else False
    if not present and _is_hidden_site(conn, p_id, meta): return empty
    d_ord, st = _today_ord(conn), load_state(conn)
    own = _owns_county(conn, p_id, cid) if (p_id and cid) else False
    can_see_local = present or own
    ws = crossing_weather_status(conn, cid, s_id) if can_see_local else crossing_weather_status(None, "")
    stop = carts.last_carter_stopover(conn, _read_econ_ro(conn), cid) if (can_see_local and (arch == "extractive" or kind in _CROSSING_KINDS)) else None
    carter_note = (f"{stop['last_carter_name']} hauled {ec.good_name(stop['good']) if stop['good'] in ec.GOODS else (stop['good'] or 'goods')} (day {stop['last_carter_day']})." if stop else None)
    sroom = _stash_room(conn, meta, create=False) if (arch == "clandestine" and present) else ""
    stash_items = [{"id": it["item_id"], "name": it["name"], "owner_cid": it.get("owner_cid") or ""} for g in (room_items.items_in_room(conn, sroom, viewer_cid=p_id) if sroom else ()) for it in (g.get("items") or ())]
    salvaged, lkey, actions = (bool(s_id in st["salvaged"]) if (arch == "clandestine" and present) else False), f"{p_id}|{s_id}", []
    if present:
        if arch == "extractive" and own:
            if int(st["tally_day"].get(lkey) or 0) != d_ord: actions.append("inspect_tally")
            if int(st["req_week"].get(s_id) or -1) != (d_ord // 7): actions.append("requisition")
        elif arch == "frontier":
            if kind == "Ranger's Outpost": actions.append("ranger_intel")
            if kind in _HUNT_KINDS and int(st["hunt_day"].get(lkey) or 0) != d_ord: actions.append("wild_hunt")
            if kind in _CROSSING_KINDS: actions.extend(("night_bribe", "sightings"))
            if (ws["storm"] or ws["flood"] or ws["ice"]) and int(st["shelter_day"].get(lkey) or 0) != d_ord: actions.append("shelter" if kind in _CROSSING_KINDS else "storm_shelter")
        elif arch == "barter": actions.append("barter_buy")
        elif arch == "clandestine":
            actions.append("stash_deposit")
            if stash_items: actions.append("stash_take")
            if int(st["rendezvous_day"].get(lkey) or 0) != d_ord: actions.append("clandestine_rendezvous")
            if not salvaged: actions.append("clandestine_salvage")
            if ws["storm"] and int(st["shelter_day"].get(lkey) or 0) != d_ord: actions.append("storm_shelter")
    return {"ok": True, "sid": s_id, "site_id": s_id, "name": meta["name"], "county_id": cid, "archetype": arch, "kind": kind, "present": present, "own_county": own, "weather_status": ws, "carter_note": carter_note, "barter_items": barter_catalog(conn, s_id) if arch == "barter" else [], "stash_items": stash_items, "salvaged": salvaged, "actions": actions, "requisition_goods": list(REQUISITION_GOODS.get(kind, ())) if arch == "extractive" else []}
