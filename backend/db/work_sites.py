"""work_sites.py — Package P5b: where a county work stands (R1-R5, D4-D6).

Resolves any catalogue work key (`finance_works.WORKS`) to its county site
(`kind="site"`), settlement (`kind="town"`), seat fortification (`kind="castle"`),
or none (`"cog"` -> `kind="none"`). Asked after the work's own `needs` passed so
legacy refusal tokens stay intact.
"""
from db import econ_catalog as ec
from db import sites

EXTRACTIVE_KEYS = {
    "mine_works": "mine", "ind:mine": "mine", "ind:quarry": "quarry",
    "ind:woodcutter": "woodcutter", "ind:saltern": "saltern",
    "ind:shepherds": "shepherds", "ind:hunting_lodge": "hunting_lodge",
    "ind:kiln": "kiln", "ind:fishery": "fishery", "ind:vineyard": "vineyard",
}
TOWN_KEYS = frozenset({
    "mill", "ind:mill", "granary", "harbour",
    "ind:bakery", "ind:brewery", "ind:smith", "ind:weaver", "ind:salter",
    "muster_yard", "market_charter", "town_walls",
})
# works a Town raises for itself, level by level: the county-wide works["built"] key never refuses them
# (and the toll house, PLAN_CT2 X2: one at each crossing; its needs say when none is left)
PER_PLACE_KEYS = frozenset({"town_walls", "toll_house"})


def per_place(key) -> bool:
    return key in PER_PLACE_KEYS
CASTLE_KEYS = frozenset({"walls", "barracks", "armoury", "stables"})


def _res(ok, reason=None, kind="none", site_id=None, place_id=None,
         place_name="", slot_index=None, where_text="", deepen=False) -> dict:
    return {
        "ok": bool(ok), "reason": reason, "kind": kind,
        "site_id": site_id, "place_id": place_id,
        "place_name": str(place_name or ""), "slot_index": slot_index,
        "where_text": str(where_text or ""), "deepen": bool(deepen),
    }


def _names_of(conn, ids) -> dict:
    clean = sorted({str(x) for x in (ids or ()) if x})
    if conn is None or not clean:
        return {}
    pc = sites._pass(conn)          # a name does not change inside a monthly pass: read each id once
    memo = pc.setdefault("names", {}) if pc is not None else {}
    need = [i for i in clean if i not in memo]
    if need:
        res = conn.execute(
            "MATCH (n:LocationNode) WHERE n.id IN $ids RETURN n.id, n.name ORDER BY n.id",
            {"ids": need},
        )
        while res.has_next():
            nid, nname = res.get_next()
            memo[str(nid)] = str(nname or "")
    return {i: memo[i] for i in clean if i in memo}


def _site_ind_kind(site_entry: dict) -> str:
    sk = site_entry.get("kind") or ""
    return "mine" if sk in ("Mine", "Iron Bog") else ec.FACE_TO_KIND.get(sk, "")


def _county_places(conn, fw, county_id: str) -> list:
    if conn is None or not county_id:
        return []
    pc = sites._pass(conn)          # H7: read once per county in a monthly pass
    if pc is not None and county_id in pc["places"]:
        return pc["places"][county_id]
    try:
        wealth_mult = float(fw._county_blob(conn, county_id).get("wealth_mult") or 1.0)
    except (TypeError, ValueError):
        wealth_mult = 1.0
    mill_parents = set()
    for pid, ptype, _sid, sname, raw_sb in sites.county_structure_rows(conn, county_id):
        if ptype not in ("Settlement", "Village"):
            continue
        sb = fw._blob_of(raw_sb)
        words = " ".join(str(x).lower() for x in (sname, sb.get("kind"), sb.get("charter_subcategory")))
        if any(w in words for w in fw._MILL_WORDS):
            mill_parents.add(str(pid))
    out = []
    p_children = pc.get("county_children") if pc is not None else None
    if isinstance(p_children, dict) and county_id in p_children:
        place_rows = [(nid, ntype, nname, raw_b)
                      for nid, ntype, nname, raw_b in p_children[county_id]
                      if ntype in ("Settlement", "Village")]
    else:
        place_rows = fw._rows(
            conn,
            "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id, s.type, s.name, s.blob ORDER BY s.id",
            {"c": county_id},
        )
    for sid, stype, sname, raw_b in place_rows:
        b = fw._blob_of(raw_b)
        is_town = (stype == "Settlement") and fw._is_town(sname, b, wealth_mult)
        setting = b.get("setting") if isinstance(b.get("setting"), dict) else {}
        out.append({
            "id": str(sid), "type": str(stype), "name": str(sname or ""), "blob": b,
            "is_town": is_town, "rank_n": 0 if stype == "Village" else (1 if is_town else 2),
            "seat": bool(stype == "Settlement" and (b.get("seat") or setting.get("seat"))),
            "has_mill_struct": str(sid) in mill_parents,
        })
    if pc is not None:
        pc["places"][county_id] = out
    return out


def _pick_place(cands: list):
    if not cands:
        return None
    return min(cands, key=lambda p: (
        0 if p["seat"] else 1, -p["rank_n"],
        -float(p["blob"].get("size_mult") or 1.0),
        -float((p["blob"].get("setting") or {}).get("map_radius") or 0.0
               if isinstance(p["blob"].get("setting"), dict) else 0.0),
        p["id"],
    ))


def _spare_slot_index(sid: str, sblob: dict, key: str):
    if not sid:
        return None
    try:
        from db.generate_on_demand import load_cached_layout
        from db import town_layout, town_plots
        lay = load_cached_layout(sid)
        if not isinstance(lay, dict):
            return None
        overrides = town_plots.states_of_blob(sblob)
        for idx, b in enumerate(lay.get("buildings") or ()):
            if not isinstance(b, dict) or b.get("work_key") != key:
                continue
            ov = overrides.get(idx)
            st = ov["state"] if isinstance(ov, dict) and ov.get("state") else town_layout.slot_state(b)
            if st == "spare":
                return idx
    except Exception:
        return None
    return None


def _resolve_vineyard(conn, fw, inds: list, county_id: str, place_id) -> dict:
    if not inds:
        return _res(False, "no_site", "site")
    req = str(place_id or "").strip()
    unworked = [r for r in inds if int(r.get("level") or 0) <= 0]
    deep_rows = [r for r in inds if 0 < int(r.get("level") or 0) < 3]
    if unworked:
        row = next((r for r in unworked if req and str(r.get("settlement_id") or "") == req), unworked[0])
        deepen = False
    elif deep_rows and sum(int(r.get("level") or 0) for r in inds) < fw._track_cap("vineyard", inds):
        row = next((r for r in deep_rows if req and str(r.get("settlement_id") or "") == req), deep_rows[0])
        deepen = True
    else:
        return _res(False, "already_built", "site")
    sid = str(row.get("settlement_id") or "").strip() or None
    sname = (_names_of(conn, [sid] if sid else {}).get(sid or "", "")
             or (fw._county_name(conn, county_id) if conn is not None else (sid or county_id)))
    return _res(True, None, "site", place_id=sid, place_name=sname,
                where_text=f"in {sname}" if sname else "", deepen=deepen)


def _row_fallback(conn, fw, county_id: str, ind_kind: str, inds, place_id) -> dict:
    """No site of this kind the lord can see. The work may still stand where the county's own row of the
    kind already stands: a row in a SETTLEMENT (a stonecutter's yard, a charcoal kiln in town) is deepened
    in its town; and in a world forged before sites existed (no flags anywhere) every row is legacy and the
    work is today's - it raises the county's row of the kind (the testbed and old saves; caught 11-15 by
    works_materials_probe: ind:kiln refused `no_site` on every old world). Never invents a site (R2)."""
    legacy = not sites.world_has_forged_sites(conn)
    # a forged world (P5 fix H3): only a settlement row ALREADY WORKED (level 1-2) is deepened in its
    # town; a level-0 untagged row is seeding's potential, not a place to build
    rows = [r for r in inds if not r.get("site_id") and (
        legacy or (r.get("settlement_id") and 0 < int(r.get("level") or 0) < 3))]
    if not rows and not legacy:
        return _res(False, "no_site", "site")
    req = str(place_id or "").strip()
    rows = sorted(rows, key=lambda r: (str(r.get("settlement_id") or "") != req,
                                       int(r.get("level") or 0), str(r.get("id") or "")))
    sid = str(rows[0].get("settlement_id") or "") if rows else ""
    pname = _names_of(conn, [sid]).get(sid, "") if sid else ""
    cname = fw._county_name(conn, county_id) or county_id
    return _res(True, None, "town" if sid else "none", site_id=None, place_id=sid or None,
                place_name=pname or cname, where_text=f"in {pname or cname}",
                deepen=bool(rows) and any(int(r.get("level") or 0) > 0 for r in rows))


def _resolve_extractive(conn, state, fw, county_id: str, key: str, ind_kind: str, lord_cid, place_id) -> dict:
    econ_st = fw._get_econ_for_needs(conn, state)
    c_rec = ((econ_st or {}).get("counties") or {}).get(county_id) if isinstance(econ_st, dict) else None
    inds = [i for i in ((c_rec or {}).get("industries") or []) if i.get("kind") == ind_kind]
    if ind_kind == "vineyard":
        return _resolve_vineyard(conn, fw, inds, county_id, place_id)
    if conn is None:
        return _res(False, "no_site", "site")
    works = fw.works_of(fw._county_blob(conn, county_id))
    built_sites = {str(x).strip() for x in (works.get("built_sites") or ()) if x}
    known = sites.known_ids(state, lord_cid)
    worked = sites.worked_ids(conn, state if isinstance(state, dict) else None)
    vis_sites = [s for s in sites.county_sites(conn, county_id)
                 if _site_ind_kind(s) == ind_kind and sites.is_visible(s["blob"], s["id"], known, worked)]
    if not vis_sites:
        return _row_fallback(conn, fw, county_id, ind_kind, inds, place_id)
    req = str(place_id or "").strip()
    if req and req not in {p["id"] for p in _county_places(conn, fw, county_id)}:
        vis_sites = [s for s in vis_sites if s["id"] == req or s.get("point_id") == req]
        if not vis_sites:
            return _res(False, "no_site", "site")
    by_site = {str(r.get("site_id") or "").strip(): r for r in inds if r.get("site_id")}
    untagged = [r for r in inds if not r.get("site_id")]
    bkey = "mine_works" if key == "ind:mine" else key
    unworked, deep_cands, maxed = [], [], False
    for s in vis_sites:
        sid = s["id"]
        ore_sc = fw._ORE_WORTH.get(str(s.get("ore") or "").lower(), 1.0) * (
            1.0 + float((s.get("blob") or {}).get("richness") or 0.0))
        row = by_site.get(sid)
        if row is not None:
            lvl = int(row.get("level") or 0)
            if sid not in built_sites and lvl <= 0:
                unworked.append((-ore_sc, sid, s))
            elif 0 < lvl < 3:
                deep_cands.append((lvl, -ore_sc, sid, s))
            else:
                maxed = True
        elif untagged:
            if (sid not in built_sites and any(int(r.get("level") or 0) <= 0 for r in untagged)
                    and not (ind_kind == "mine" and bkey in works["built"])):
                unworked.append((-ore_sc, sid, s))
                continue
            low = [int(r.get("level") or 0) for r in untagged if 0 < int(r.get("level") or 0) < 3]
            if low:
                deep_cands.append((min(low), -ore_sc, sid, s))
            elif all(int(r.get("level") or 0) >= 3 for r in untagged):
                maxed = True
        elif sid not in built_sites and bkey not in works["built"]:
            unworked.append((-ore_sc, sid, s))
        else:
            maxed = True
    if unworked:
        picked, deepen = min(unworked)[2], False
    elif deep_cands and (not inds or sum(int(r.get("level") or 0) for r in inds) < fw._track_cap(ind_kind, inds)):
        picked, deepen = min(deep_cands)[3], True
    else:
        return _res(False, "already_built" if (maxed or deep_cands) else "no_site", "site")
    names = _names_of(conn, [picked["id"], picked.get("point_id")])
    sname, pname = names.get(picked["id"], ""), names.get(picked.get("point_id") or "", "")
    if picked.get("point_id"):
        where_text = f"at the {picked['kind']} by {pname}" if pname else f"at the {sname or picked['kind']}"
        out_pid, out_pname = picked["point_id"], pname or sname or picked["kind"]
    else:
        label = sname or (f"{picked['ore']} Mine" if picked.get("ore") else "Mine")
        where_text = f"at {sname}" if sname else f"at the {label}"
        out_pid, out_pname = picked["id"], label
    return _res(True, None, "site", site_id=picked["id"], place_id=out_pid,
                place_name=out_pname, where_text=where_text, deepen=deepen)


def _born_wall_level(p: dict):
    """O(1) born wall level of a v2 Town without running full Shapely layout generation.
    Matches town_plan._Plan._town_walled() + _walls(); returns None only in the rare
    ambiguous case where later geometry could alter `entries` or `arch`."""
    from db import town_layout, town_plan as tp
    blob = p["blob"]
    if not town_layout.is_v2(blob):
        return 0
    kind = town_layout.kind_for("Settlement", blob, p["name"])
    if kind == "City":
        return 2
    if kind != "Town":
        return 0
    P = tp._Plan(p["id"], kind, town_layout.plan_setting(blob), [], None)
    P._seat_flag = bool(blob.get("seat"))
    P.site()
    P.coast_facts()
    P.river_facts()
    P.choose_archetype()
    u = P._r("walled").random()
    if u >= 0.55:
        return 0
    has_bp = any(e["cls"] in ("border", "pass") for e in P.entries)
    if u >= 0.12:
        if P.arch in ("bridge_town", "river_loop", "port_town") and "castle_gate" in P.arch_fits and not has_bp and u < 0.45:
            return None
        cst = P.castle_st
        if has_bp and cst and cst.get("form") == "joined" and u >= (0.45 if P.arch == "castle_gate" else 0.12):
            return None
    thresh = 0.55 if has_bp else (0.45 if P.arch == "castle_gate" else 0.12)
    if u >= thresh:
        return 0
    rw = P._r("walls")
    for _ in range(3):
        rw.uniform(0, 6.283)
    return 2 if rw.random() < 0.4 else 1


def _wall_state(p: dict, slot: bool) -> int:
    """The wall level of one Settlement: the blob's wall_level, else what its layout was born with. The
    layout is the cached file; an uncached v2 Town uses the O(1) born-wall check and only falls back to
    `plan_v2` in the rare ambiguous case when `slot=True`."""
    from db import town_layout, town_plots
    from db.generate_on_demand import load_cached_layout
    own = town_plots.blob_wall_level(p["blob"])
    if own is not None:
        return own
    if not p["is_town"]:
        return 2                                   # a City is walled from birth
    lay = None
    try:
        lay = load_cached_layout(p["id"])
        if not town_layout.is_v2_layout(lay) and town_layout.is_v2(p["blob"]):
            born = _born_wall_level(p)
            if born is not None:
                return born
            if slot:
                lay = town_layout.plan_v2(p["id"], town_layout.kind_for("Settlement", p["blob"], p["name"]), p["blob"])
    except Exception:
        lay = None
    return town_plots.wall_level(p["blob"], lay if isinstance(lay, dict) else None)


def _resolve_town_walls(towns: list, req: str, by_id: dict, slot: bool) -> dict:
    """P10: ONE Town's wall. `req` names it, else the first Town below level 2 (_pick_place's order). A City
    stands at level 2 (already_built); level 1 -> 2 is a deepen. Each Town keeps its own level."""
    if req:
        if req not in by_id or by_id[req]["type"] != "Settlement":
            return _res(False, "no_town", "town")
        cands = [by_id[req]]
    else:
        cands = towns
    if not cands:
        return _res(False, "no_town", "town")
    lv = {p["id"]: _wall_state(p, slot) for p in cands}
    open_ = [p for p in cands if lv[p["id"]] < 2]
    if not open_:
        return _res(False, "already_built", "town")
    low = min(lv[p["id"]] for p in open_)          # a Town with no wall at all before one that is merely deepened
    chosen = _pick_place([p for p in open_ if lv[p["id"]] == low])
    pname = chosen["name"] or chosen["id"]
    return _res(True, None, "town", place_id=chosen["id"], place_name=pname,
                where_text=f"in {pname}", deepen=lv[chosen["id"]] >= 1)


def _resolve_town(conn, state, fw, county_id: str, key: str, place_id, slot=True) -> dict:
    places = _county_places(conn, fw, county_id)
    by_id = {p["id"]: p for p in places}
    req = str(place_id or "").strip()
    cname = fw._county_name(conn, county_id) if conn is not None else county_id
    if key == "harbour":
        try:
            from db import sea_lanes
            pot = (sea_lanes.potential_ports(conn) or {}) if conn is not None else {}
            act_ports = (sea_lanes.ports(conn) or {}) if conn is not None else {}
        except Exception:
            return _res(False, "no_port", "town")
        if fw._county_in(act_ports, county_id):
            return _res(False, "already_built", "town")
        cands = [p for p in places if p["id"] in pot or (county_id in pot and p["type"] == "Settlement")]
        if req:
            if req in by_id:
                if by_id[req] not in cands:
                    return _res(False, "no_port", "town")
                chosen = by_id[req]
            elif isinstance(pot.get(req), dict) and (
                pot[req].get("county") == county_id or pot[req].get("county_id") == county_id
            ):
                return _res(True, None, "town", place_id=req, place_name=cname, where_text=f"in {cname}")
            else:
                return _res(False, "no_site", "town")
        else:
            chosen = _pick_place(cands)
            if chosen is None:
                syn = next((sid for sid in sorted(pot) if sid == county_id or (
                    isinstance(pot[sid], dict)
                    and (pot[sid].get("county") == county_id or pot[sid].get("county_id") == county_id)
                )), None)
                if syn is not None:
                    return _res(True, None, "town", place_id=syn, place_name=cname, where_text=f"in {cname}")
                return _res(False, "no_port", "town")
    else:
        if req and req not in by_id:
            return _res(False, "no_site", "town")
        towns = [p for p in places if p["type"] == "Settlement"]
        allow_bare = False
        if key == "town_walls":
            return _resolve_town_walls(towns, req, by_id, slot)
        if key == "market_charter":
            cands, miss = [p for p in towns if p["is_town"]], "no_town"
        elif key == "muster_yard":
            cands, miss = towns, "no_town"
        elif key == "mill":
            river_p = [p for p in places if p["blob"].get("has_river") or p["has_mill_struct"]]
            has_wild = (not river_p and conn is not None
                        and (fw._has_river(conn, county_id) or fw._has_mill_structure(conn, county_id)))
            cands, miss = (river_p, "no_river") if river_p else ((places, "no_river") if has_wild else ([], "no_river"))
            allow_bare = bool(has_wild and not req)
        elif key == "ind:mill":
            mill_p = [p for p in places if p["blob"].get("has_river") or p["blob"].get("has_plains") or p["has_mill_struct"]]
            if mill_p or (conn is not None and (fw._has_river(conn, county_id) or fw._has_mill_structure(conn, county_id))):
                cands, miss = (mill_p or places), "no_river"
            else:
                econ_st = fw._get_econ_for_needs(conn, state)
                c_inds = (((econ_st or {}).get("counties") or {}).get(county_id) or {}).get("industries") or ()
                m_sids = {str(i.get("settlement_id") or "") for i in c_inds if i.get("kind") == "mill"}
                cands = [p for p in places if p["id"] in m_sids or p["seat"]] or (places if not req else [])
                miss = "no_river"
            if req and req in by_id and by_id[req] not in cands:
                # H5: a place that already keeps a seeded mill row may raise it (a village's own mill)
                econ_st = fw._get_econ_for_needs(conn, state)
                c_inds = (((econ_st or {}).get("counties") or {}).get(county_id) or {}).get("industries") or ()
                if any(i.get("kind") == "mill" and str(i.get("settlement_id") or "") == req for i in c_inds):
                    cands = list(cands) + [by_id[req]]
        elif key == "granary":
            cands, miss, allow_bare = places, "no_site", not req and conn is not None
        elif key == "ind:salter":
            water_t = [p for p in towns if p["blob"].get("has_river") or p["blob"].get("has_sea")]
            cands, miss = water_t or towns or (places if not req else []), "no_site"
        else:
            cands, miss = towns or (places if not req else []), ("no_town" if req else "no_site")
        if req:
            if req not in {p["id"] for p in cands}:
                return _res(False, miss, "town")
            chosen = by_id[req]
        else:
            chosen = _pick_place(cands)
            if chosen is None:
                if allow_bare:
                    return _res(True, None, "town", place_id=county_id, place_name=cname, where_text=f"in {cname}")
                return _res(False, miss, "town")
    pname = chosen["name"] or chosen["id"]
    slot_i = _spare_slot_index(chosen["id"], chosen["blob"], key) if slot else None   # H7: no disk in _needs
    return _res(True, None, "town", place_id=chosen["id"], place_name=pname,
                slot_index=slot_i, where_text=f"in {pname}")


def resolve(conn, state, county_id, key, lord_cid=None, place_id=None, slot=True) -> dict:
    """Resolve `key` in `county_id` for `lord_cid` (and optional `place_id`). `slot=False` skips the
    town plot lookup (a layout file read): for a filter that only asks whether the work can stand."""
    from db import finance_works as fw
    if key in EXTRACTIVE_KEYS:
        return _resolve_extractive(conn, state, fw, county_id, key, EXTRACTIVE_KEYS[key], lord_cid, place_id)
    if key in TOWN_KEYS:
        return _resolve_town(conn, state, fw, county_id, key, place_id, slot=slot)
    if key in CASTLE_KEYS:
        fort_id = fw._seat_fort_of(conn, county_id) if conn is not None else None
        req = str(place_id or "").strip()
        if fort_id:
            if req and req != fort_id:
                return _res(False, "no_fort", "castle")
            fname = _names_of(conn, [fort_id]).get(fort_id, "")
            return _res(True, None, "castle", place_id=fort_id, place_name=fname,
                        where_text=f"at {fname}" if fname else "at the castle")
        if key == "stables":
            vils = [p for p in _county_places(conn, fw, county_id)
                    if p["type"] == "Village" and (not req or p["id"] == req)]
            if vils:
                vname = vils[0]["name"] or vils[0]["id"]
                return _res(True, None, "castle", place_id=vils[0]["id"], place_name=vname,
                            where_text=f"in {vname}")
            return _res(False, "no_site", "castle")
        return _res(False, "no_fort", "castle")
    if key == "toll_house":
        # PLAN_CT2 X2: a real untolled bridge or ferry of the county, the best first (crossings.toll_sites);
        # `place_id` may name one by its token
        from db import crossings
        found, had = crossings.toll_sites(conn, county_id) if conn is not None else ([], False)
        req = str(place_id or "").strip()
        if req:
            found = [s for s in found if s["token"] == req]
            if not found:
                return _res(False, "no_site", "site")
        if not found:
            return _res(False, "all_tolled" if had else "no_crossing", "site")
        s = found[0]
        word = "ferry" if s["toll_kind"] == "ferry" else "bridge"
        return _res(True, None, "site", place_id=s["token"], place_name=f"the {word} by {s['ends'][0]}",
                    where_text=f"at the {word} on the road from {s['ends'][0]} to {s['ends'][1]}")
    if key == "cog":
        why = fw._needs_port(conn, state, county_id)
        if why:
            return _res(False, why, "none")
        # H5: the cog is fitted out at an ACTIVE port settlement of the county, never inland
        try:
            from db import sea_lanes
            ports = (sea_lanes.ports(conn) or {}) if conn is not None else {}
        except Exception:
            ports = {}
        by_id = {p["id"]: p for p in _county_places(conn, fw, county_id)}
        port_ids = sorted(s for s in ports if s in by_id)
        req = str(place_id or "").strip()
        if req and req in by_id:
            if req not in port_ids:
                return _res(False, "no_port", "town")
            port_ids = [req]
        if not port_ids:
            return _res(True, None, "none")      # a port the table keys by its county: no town to name
        pname = by_id[port_ids[0]]["name"] or port_ids[0]
        return _res(True, None, "town", place_id=port_ids[0], place_name=pname, where_text=f"in {pname}")
    return _res(False, "unknown_work", "none")
