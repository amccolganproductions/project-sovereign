"""
Castle room assignment — everyone in the household sleeps where the plan
put them.

assign_castle_rooms(conn, structure_id) runs where the generic sleep
assignment runs today (on first building serve). For plan-built castle
keeps it:

  1. writes SLEEPS_AT edges from each room's blob.owner_cids (the plan
     already decided who owns which chamber, dorm cot or kitchen pallet);
  2. re-homes household NPCs from the bare Fortification node into the keep
     structure (never the player — his LOCATED_IN doubles as live position);
  3. leaves guest chambers reserved and untouched;
  4. lets the legacy round-robin catch any stragglers afterwards.

Returns True when the structure was a plan-built castle (callers then skip
the bedroll top-up — a plan-built keep by definition sleeps everyone).
"""
import hashlib
import json
import os
import sys

_SIG_VERSION = 4
_TIER_RANK = {"Count": 2, "Duke": 3, "King": 4, "Emperor": 5}
_OPT_TABLES = frozenset({
    "SLEEPS_AT", "LOCATED_IN", "HOLDS_TITLE", "CAPITAL_LOCATION",
    "CONCUBINE_OF", "PRISONER_OF", "MARRIED_TO", "IS_PARENT_OF",
    "IS_CHILD_OF", "HostNode", "GameState",
})
_OPT_CCOLS = frozenset({"dob", "serves_cid", "council_of", "home_id"})
_OPT_GCOLS = frozenset({"current_date", "guests_state", "noble_visits", "diplomacy_state"})


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _jdict(raw):
    try:
        d = json.loads(raw) if raw else {}
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


def _sleeps_with_master(conn, cid, bed_rid, fort_id, keep_room_ids):
    """True only when valet_engine.ensure_pallets would itself put `cid` in
    `bed_rid`: the bed is a room of THIS keep, the soul is the page_of() of a
    master the valet anchors (_fort_nobles incl. ladies-in-waiting), and that
    master sleeps in that room. Anything looser strands an attendant in a
    foreign keep or a palletless chamber."""
    try:
        if not fort_id or bed_rid not in keep_room_ids:
            return False
        from db import noble_lodging, household_generator
        if not noble_lodging._is_bedside_attendant(conn, cid, fort_id):
            return False
        srow = _rows(
            conn, "MATCH (c:Character {id: $cid}) "
            "RETURN coalesce(c.serves_cid, '') ORDER BY c.id LIMIT 1", {"cid": cid})
        master = str(srow[0][0] or "").strip() if srow else ""
        if not master:
            return False
        if master not in household_generator._fort_nobles(
                conn, fort_id, include_ladies_in_waiting=True):
            return False
        if household_generator.page_of(conn, master) != cid:
            return False
        mbed = _rows(
            conn,
            "MATCH (c:Character {id: $cid})-[:SLEEPS_AT]->(r:LocationNode) "
            "RETURN r.id ORDER BY r.id LIMIT 1", {"cid": master})
        return bool(mbed) and mbed[0][0] == bed_rid
    except Exception:
        return False


def _schema_info(conn):
    cached = conn.__dict__.get("_sov_cha_schema")
    if cached is not None:
        return cached
    tables = {str(r[1]) for r in _rows(conn, "CALL show_tables() RETURN *") if len(r) > 1}
    cols = lambda t: ({str(r[1]) for r in _rows(conn, f"CALL table_info('{t}') RETURN *") if len(r) > 1}
                      if t in tables else set())
    ccols, gcols = cols("Character"), cols("GameState")
    info = (tables, ccols, gcols)
    if _OPT_TABLES <= tables and _OPT_CCOLS <= ccols and _OPT_GCOLS <= gcols:
        conn.__dict__["_sov_cha_schema"] = info
    return info


_GS_CACHE = {}


def _gs_cached(key, raw, parse):
    s = raw if isinstance(raw, str) else ""
    hit = _GS_CACHE.get(key)
    if hit is not None and hit[0] == s:
        return hit[1]
    val = parse(s)
    _GS_CACHE[key] = (s, val)
    return val


def _parse_guests(raw):
    gmap = _jdict(raw).get("guests")
    return tuple((g.get("cid") if isinstance(g.get("cid"), str) else None,
                  str(g.get("cid") or ""), str(g.get("host_fort_id") or ""))
                 for g in (gmap.values() if isinstance(gmap, dict) else ())
                 if isinstance(g, dict) and g.get("status") == "arrived")


def _parse_visits(raw):
    try:
        visits = json.loads(raw) if raw else ()
    except (TypeError, ValueError):
        return ()
    out = []
    for v in (visits if isinstance(visits, list) else ()):
        if isinstance(v, dict) and v.get("dest") and v.get("dest") != v.get("home"):
            ms = ({v["leader"]} if isinstance(v.get("leader"), str) and v["leader"] else set()) | {
                m for m in (v.get("party") if isinstance(v.get("party"), list) else ()) if isinstance(m, str) and m}
            if ms:
                out.append((v["dest"], frozenset(ms)))
    return tuple(out)


def _parse_wards(raw):
    insts = _jdict(raw).get("instruments")
    out = set()
    for inst in (insts.values() if isinstance(insts, dict) else ()):
        pl = inst.get("payload") if isinstance(inst, dict) else None
        c = pl.get("contract") if isinstance(pl, dict) else None
        if isinstance(c, dict) and (c.get("kind") or pl.get("contract_kind")) == "fosterage" and c.get("state") == "sealed":
            det = c.get("detail") or c.get("terms") or pl
            det = det if isinstance(det, dict) else pl
            w = det.get("child_cid") or det.get("child_id") or det.get("ward") or c.get("theirs") or c.get("ours")
            if isinstance(w, str):
                out.add(w)
    return frozenset(out)


def _filter_gs_blobs(gm, fort_id, cids):
    """Extract only the guests_state, noble_visits and diplomacy_state entries
    touching `fort_id` or `cids`, mirroring noble_lodging._is_lodged_guest and
    noble_lodging._is_ward."""
    fid_s = str(fort_id) if fort_id else ""
    guests_out = {(g_out, host)
                  for g_s, g_out, host in _gs_cached("guests_state", gm.get("guests_state"), _parse_guests)
                  if (fid_s and host == fid_s) or (g_s is not None and g_s in cids)}
    visits_out = {(m, str(dest))
                  for dest, ms in _gs_cached("noble_visits", gm.get("noble_visits"), _parse_visits)
                  for m in (ms if (fort_id and dest == fort_id) else (ms & cids))}
    wards_out = _gs_cached("diplomacy_state", gm.get("diplomacy_state"), _parse_wards) & cids
    return [[list(x) for x in sorted(guests_out)], [list(x) for x in sorted(visits_out)], sorted(wards_out)]


def _load_keep_header(conn, structure_id):
    rows = _rows(
        conn,
        "MATCH (b:LocationNode {id: $id}) "
        "OPTIONAL MATCH (p:LocationNode {type: 'Fortification'})-[:CONTAINS]->(b) "
        "RETURN b.blob, p.id, p.blob ORDER BY p.id LIMIT 1", {"id": structure_id})
    if not rows or not rows[0][0]:
        return None, None, {}
    blob = _jdict(rows[0][0])
    return (blob or None), rows[0][1], _jdict(rows[0][2])


def _lodging_signature(conn, structure_id, blob, fort_id, fort_blob):
    """Batched SHA-256 signature of everything assign_castle_rooms, rehouse_keep
    and ensure_pallets read. Returns None if any soul is LOCATED_IN the bare
    fort node (which always forces the heal)."""
    from db.ages import is_infant
    from db.noble_lodging import NOBLE_LODGING_VERSION, _COMMON_BED_ROLES
    from db.sleep_assign import BED_CAPACITY

    tables, ccols, gcols = _schema_info(conn)
    has_sl, has_loc = "SLEEPS_AT" in tables, "LOCATED_IN" in tables

    gp_id, tree = None, {structure_id} | ({fort_id} if fort_id else set())
    if fort_id:
        rrows = _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode) "
            "OPTIONAL MATCH (gp:LocationNode)-[:CONTAINS]->(f) "
            "OPTIONAL MATCH (s)-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
            "RETURN gp.id, s.id, r.id, r.name, r.blob ORDER BY s.id, r.id", {"fid": fort_id})
    else:
        rrows = [(None, structure_id, *r) for r in _rows(
            conn, "MATCH (:LocationNode {id: $sid})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
            "RETURN r.id, r.name, r.blob ORDER BY r.id", {"sid": structure_id})]

    keep_rooms, other_common, all_rids, owner_cids = {}, {}, set(), set()
    for gpid, sid, rid, rname, rblob_s in rrows:
        gp_id = gp_id or gpid
        if sid:
            tree.add(sid)
        if not rid:
            continue
        tree.add(rid); all_rids.add(rid)
        rb = _jdict(rblob_s)
        role = str(rb.get("room_role") or "").strip().lower()
        if sid == structure_id:
            owners = sorted(str(x) for x in (rb.get("owner_cids") or []) if x)
            owner_cids.update(owners)
            keep_rooms[rid] = [rid, rname or "", role, str(rb.get("plan_key") or "").strip(),
                               bool(rb.get("reserved")), owners, str(rb.get("lent_to") or ""),
                               sorted(str(x) for x in (rb.get("lent_from") or []) if x)]
        elif role in _COMMON_BED_ROLES:
            other_common[rid] = role

    beds = {}
    if all_rids:
        for rid, aname, ablob_s in _rows(
            conn,
            "MATCH (r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
            "WHERE r.id IN $rids AND a.type = 'AssetPoint' AND a.name IN $beds "
            "RETURN r.id, a.name, a.blob ORDER BY r.id, a.id",
            {"rids": sorted(all_rids), "beds": sorted(BED_CAPACITY)}):
            ab = _jdict(ablob_s)
            k = (rid, aname or "", bool(ab.get("valet")), bool(ab.get("wall")))
            beds[k] = beds.get(k, 0) + 1

    in_tree, sleeps, keep_only_sleepers, all_fort_sleepers = set(), {}, set(), set()
    tree_list = sorted(tree)
    if has_loc and tree_list:
        for cid, lid in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.id IN $tree RETURN c.id, l.id", {"tree": tree_list}):
            if fort_id and lid == fort_id:
                return None  # anyone on the bare fort node ALWAYS forces the heal
            in_tree.add(cid)

    if has_sl and all_rids:
        for rid, cid in _rows(
            conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
            "WHERE r.id IN $rids RETURN r.id, c.id", {"rids": sorted(all_rids)}):
            all_fort_sleepers.add(cid); sleeps.setdefault(cid, set()).add(rid)
            if rid in keep_rooms:
                keep_only_sleepers.add(cid)

    fort_lord, lord_rk, fort_holders = None, -1, []
    cap_targets = sorted({x for x in (fort_id, gp_id) if x})
    has_ht, has_cap = "HOLDS_TITLE" in tables, "CAPITAL_LOCATION" in tables
    if has_ht and has_cap and cap_targets:
        for cid, tier in _rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(cap:LocationNode) "
            "WHERE cap.id IN $caps AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, coalesce(t.tier, '') ORDER BY c.id",
            {"caps": cap_targets}):
            fort_holders.append([cid, str(tier or "")])
            rk = _TIER_RANK.get(tier, 1)
            if rk > lord_rk:
                fort_lord, lord_rk = cid, rk

    if not fort_lord:
        prow = _rows(
            conn,
            "MATCH (c:Character) WHERE 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1")
        if prow:
            fort_lord = prow[0][0]

    seeds = sorted(in_tree | all_fort_sleepers | owner_cids | ({fort_lord} if fort_lord else set()))
    cand_ids = set(seeds)
    if "home_id" in ccols and tree_list:
        for (cid,) in _rows(
            conn, "MATCH (c:Character) WHERE c.home_id IN $tree RETURN c.id",
            {"tree": tree_list}):
            cand_ids.add(cid)
    if "serves_cid" in ccols and seeds:
        for (cid,) in _rows(
            conn, "MATCH (c:Character) WHERE c.serves_cid IN $seeds RETURN c.id",
            {"seeds": seeds}):
            cand_ids.add(cid)

    all_ids = sorted(cand_ids)
    chars, loc_outside, concubines, prisoners = {}, set(), set(), set()
    if all_ids:
        hc, hp = "CONCUBINE_OF" in tables, "PRISONER_OF" in tables
        opts = "".join((
            "OPTIONAL MATCH (c)-[:SLEEPS_AT]->(sr:LocationNode) " if has_sl else "",
            "OPTIONAL MATCH (c)-[:LOCATED_IN]->(lr:LocationNode) " if has_loc else "",
            "OPTIONAL MATCH (c)-[:CONCUBINE_OF]->(pat:Character) " if hc else "",
            "OPTIONAL MATCH (c)-[:PRISONER_OF]->(pt:TitleNode) " if hp else ""))
        rets = ", ".join((
            "c.id", "c.roles", "coalesce(c.is_dead, false)", "coalesce(c.is_noble, false)",
            "coalesce(c.gender, '')", ("c.dob" if "dob" in ccols else "''"),
            ("coalesce(c.serves_cid, '')" if "serves_cid" in ccols else "''"),
            ("coalesce(c.council_of, '')" if "council_of" in ccols else "''"),
            ("coalesce(c.home_id, '')" if "home_id" in ccols else "''"),
            ("sr.id" if has_sl else "''"), ("lr.id" if has_loc else "''"),
            ("pat.id, pat.is_dead" if hc else "'', false"), ("pt.id" if hp else "''")))
        for cid, roles, dead, noble, gender, dob, srv, cnc, hom, srid, lrid, pat_id, pat_dead, pt_id in _rows(
            conn, f"MATCH (c:Character) WHERE c.id IN $ids {opts}RETURN {rets} ORDER BY c.id",
            {"ids": all_ids}):
            srv_s, hom_s = str(srv or "").strip(), str(hom or "")
            if cid not in chars:
                chars[cid] = (sorted(str(x) for x in (roles or []) if x), bool(dead),
                              bool(noble), str(gender or ""), dob, srv_s, str(cnc or "").strip(), hom_s)
            if srid:
                sleeps.setdefault(cid, set()).add(srid)
            if lrid and lrid not in tree:
                loc_outside.add(cid)
            if pat_id and not bool(pat_dead):
                concubines.add(cid)
            if pt_id:
                prisoners.add(cid)

    missing_m = sorted({v[5] for v in chars.values() if v[5] and v[5] not in chars})
    master_dead = ([[m, bool(d)] for m, d in _rows(
        conn, "MATCH (m:Character) WHERE m.id IN $ids RETURN m.id, coalesce(m.is_dead, false) ORDER BY m.id",
        {"ids": missing_m})] if missing_m else [])

    all_cids, all_set = sorted(chars), set(chars)
    gm = {}
    if "GameState" in tables:
        want = [c for c in ("current_date", "guests_state", "noble_visits", "diplomacy_state") if c in gcols]
        grow = _rows(conn, f"MATCH (g:GameState) RETURN {', '.join('g.' + c for c in want)}") if want else []
        if grow:
            gm = dict(zip(want, grow[0]))
    today = gm.get("current_date")
    gs_blobs = _filter_gs_blobs(gm, fort_id, all_set)

    spouses, lord_spouses, spouse_ids = [], set(), set()
    if all_cids and "MARRIED_TO" in tables:
        for a, b in _rows(
            conn, "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) WHERE a.id IN $cids "
            "AND coalesce(b.is_dead, false) = false RETURN DISTINCT a.id, b.id ORDER BY a.id, b.id",
            {"cids": all_cids}):
            if a != b:
                spouses.append([a, b])
                spouse_ids.add(b)
                if a == fort_lord:
                    lord_spouses.add(b)

    titled_caps, titled_spouses = {}, set()
    title_qids = sorted(all_set | spouse_ids)
    if title_qids and has_ht:
        cap_ret = "cap.id" if has_cap else "''"
        for cid, cap_id in _rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE c.id IN $ids "
            + ("OPTIONAL MATCH (t)-[:CAPITAL_LOCATION]->(cap:LocationNode) " if has_cap else "")
            + f"RETURN c.id, {cap_ret} ORDER BY c.id",
            {"ids": title_qids}):
            titled_caps.setdefault(cid, set())
            if cap_id:
                titled_caps[cid].add(cap_id)
        titled_spouses = {b for b in spouse_ids if b in titled_caps}

    fam_edges, fam_ids = set(), sorted(all_set | lord_spouses)
    for rel, flip in (("IS_PARENT_OF", False), ("IS_CHILD_OF", True)):
        if fam_ids and rel in tables:
            for pred in ("a.id IN $ids", "b.id IN $ids"):
                for a, b, ad, bd in _rows(
                    conn, f"MATCH (a:Character)-[:{rel}]->(b:Character) WHERE {pred} "
                    "RETURN a.id, b.id, coalesce(a.is_dead, false), coalesce(b.is_dead, false)",
                    {"ids": fam_ids}):
                    fam_edges.add((b, a, bool(bd), bool(ad)) if flip else (a, b, bool(ad), bool(bd)))

    away_cmd = [cmd for (cmd,) in (
        _rows(conn, "MATCH (h:HostNode) WHERE h.state <> 'disbanded' RETURN DISTINCT h.commander_cid ORDER BY h.commander_cid")
        if all_cids and "HostNode" in tables else ()) if cmd and cmd in all_set]

    def _is_inf(dob):
        return bool(dob and today and hasattr(dob, "year") and hasattr(today, "year") and is_infant(
            today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))))

    payload = [
        [_SIG_VERSION, blob.get("castle_plan_version"), blob.get("noble_lodging_v"), NOBLE_LODGING_VERSION,
         bool(fort_blob.get("knights_staffed_v1") or fort_blob.get("station_rel_v1") or fort_blob.get("staff_bonds_v1"))],
        [keep_rooms[k] for k in sorted(keep_rooms)],
        [[k, other_common[k]] for k in sorted(other_common)],
        [[*k, beds[k]] for k in sorted(beds)],
        [[c, (c in keep_only_sleepers) or (c in in_tree) or (chars[c][7] in tree and c not in loc_outside),
          chars[c][2] and ((c in all_fort_sleepers) or (c in in_tree)),
          chars[c][0], chars[c][1], chars[c][2], chars[c][3],
          _is_inf(chars[c][4]), chars[c][5], chars[c][6], chars[c][7], sorted(sleeps.get(c) or ())] for c in all_cids],
        master_dead, fort_lord or "", sorted(fort_holders),
        [[c, sorted(titled_caps[c])] for c in all_cids if c in titled_caps],
        sorted(titled_spouses), spouses, [list(e) for e in sorted(fam_edges)],
        sorted(concubines), sorted(prisoners), away_cmd, gs_blobs,
    ]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode("utf-8")).hexdigest()


def _bed_unbedded_servants(conn, structure_id, keep_room_ids, rehouse_ok):
    """Bed any non-noble keep resident (e.g. a servant or guard's attached
    spouse/child on an already-built keep) still lacking a SLEEPS_AT room."""
    res_rows = _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $sid}) "
        "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "  AND coalesce(c.is_noble, false) = false "
        "RETURN c.id, coalesce(c.gender, 'Male') ORDER BY c.id", {"sid": structure_id})
    if not res_rows:
        return 0
    bedded = {r[0]: r[1] for r in _rows(
        conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
              "WHERE c.id IN $ids RETURN c.id, r.id ORDER BY c.id, r.id",
        {"ids": [r[0] for r in res_rows]})}
    missing = [(c, g) for c, g in res_rows if c not in bedded]
    if not missing:
        return 0
    f_dorms, m_dorms, fallbacks, counts = [], [], [], {}
    for rid, rname, rblob in _rows(
        conn, "MATCH (:LocationNode {id: $sid})-[:CONTAINS]->(r:LocationNode) "
              "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id",
        {"sid": structure_id},
    ):
        role = str(_jdict(rblob).get("room_role") or "").strip().lower()
        if role in ("servant_dorm", "servants_quarters"):
            (f_dorms if "maid" in (rname or "").lower() else m_dorms).append(rid)
        elif role in ("guard_room", "barracks", "garrison_quarters", "great_hall"):
            fallbacks.append(rid)
    all_dorms = f_dorms + m_dorms
    if not all_dorms and not fallbacks:
        return 0
    for (rid,) in _rows(
        conn, "MATCH (:Character)-[:SLEEPS_AT]->(r:LocationNode) WHERE r.id IN $rids RETURN r.id",
        {"rids": sorted(set(all_dorms + fallbacks))},
    ):
        counts[rid] = counts.get(rid, 0) + 1
    from db import sleep_assign as _sa
    infants = _sa._infants_among(conn, [c for c, _ in missing])
    try:
        from db import noble_lodging as _nl
        _is_nl = _nl.is_noble_lodger if rehouse_ok else None
    except Exception:
        _is_nl = None
    placed = 0
    for pass_inf in (False, True):
        for cid, gender in missing:
            if (cid in infants) != pass_inf:
                continue
            if not pass_inf and _is_nl is not None:
                try:
                    if _is_nl(conn, cid): continue
                except Exception:
                    pass
            m_rid = _sa._mother_bed(conn, cid, bedded) if pass_inf else None
            pool = (f_dorms if gender == "Female" else m_dorms) or all_dorms or fallbacks
            target = m_rid if m_rid in keep_room_ids else min(pool, key=lambda r: (counts.get(r, 0), r))
            conn.execute("MATCH (c:Character {id: $cid}), (r:LocationNode {id: $rid}) "
                         "CREATE (c)-[:SLEEPS_AT]->(r)", {"cid": cid, "rid": target})
            bedded[cid], counts[target], placed = target, counts.get(target, 0) + 1, placed + 1
    return placed


def assign_castle_rooms(conn, structure_id, force=False):
    blob, fort_id, fort_blob = _load_keep_header(conn, structure_id)
    if not blob or "castle_plan_version" not in blob:
        return False
    stored_sig = blob.get("lodging_sig")
    if force:
        reason = "forced"
    elif not stored_sig:
        reason = "no sig"
    else:
        try:
            cur_sig = _lodging_signature(conn, structure_id, blob, fort_id, fort_blob)
        except Exception as exc:
            print(f"[lodging] sig check failed for {structure_id}: {exc}")
            cur_sig = None
        if cur_sig is not None and cur_sig == stored_sig:
            return True
        reason = "sig changed"
    print(f"[lodging] heal {structure_id} ran ({reason})")

    # Owner map straight from the plan-authored room blobs; the solar is
    # remembered along the way (it seats the lord on a fresh world).
    owners_by_room = {}
    # castle grammar: many courts/stairs — a varied plan can raise more than
    # one solar, so every one is collected with its owners here and the lord's
    # own is chosen below. Taking the first row Kuzu handed back seated him in
    # an arbitrary solar, differently per world.
    solars = []          # [(room_id, [owner_cid, ...])]
    keep_room_ids = set()
    for rid, blob_str in _rows(
        conn,
        "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.blob", {"id": structure_id},
    ):
        keep_room_ids.add(rid)
        if not blob_str:
            continue
        try:
            r_blob = json.loads(blob_str)
        except (TypeError, ValueError):
            continue
        if (r_blob.get("plan_key") == "solar"
                or r_blob.get("room_role") == "solar"):
            solars.append((rid, list(r_blob.get("owner_cids") or [])))
        cids = r_blob.get("owner_cids") or []
        if cids:
            owners_by_room[rid] = cids

    solars.sort()
    # The lowest room id is the stable fallback when no solar names an owner.
    solar_rid = solars[0][0] if solars else None

    assigned = 0
    for rid, cids in owners_by_room.items():
        for cid in cids:
            existing = _rows(
                conn,
                "MATCH (c:Character {id: $cid})-[:SLEEPS_AT]->(r:LocationNode) "
                "RETURN r.id ORDER BY r.id LIMIT 1", {"cid": cid})
            if existing:
                if existing[0][0] == rid:
                    continue
                # A page/handmaid bound to a living master sleeps AT THE
                # MASTER'S BED (valet_engine.ensure_pallets): the plan only names
                # the servant dorm for them. Pulling them back to the dorm here
                # made ensure_pallets move them out again on every call
                # (menus-perf P3, 5 DELETE+CREATE pairs per GET of a settled
                # keep). Leave one already bedded where the master sleeps.
                if _sleeps_with_master(conn, cid, existing[0][0], fort_id, keep_room_ids):
                    continue
                conn.execute(
                    "MATCH (c:Character {id: $cid})-[s:SLEEPS_AT]->(:LocationNode) "
                    "DELETE s", {"cid": cid})
            conn.execute(
                "MATCH (c:Character {id: $cid}), (r:LocationNode {id: $rid}) "
                "CREATE (c)-[:SLEEPS_AT]->(r)", {"cid": cid, "rid": rid})
            assigned += 1

    # Re-home the fort-anchored household into the keep so rosters,
    # schedules and intrusion logic see them (the player keeps his own
    # LOCATED_IN — it is his live position, not an anchor).
    rehomed = 0
    if fort_id:
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $fid}) "
            "WHERE NOT 'Player' IN c.roles RETURN c.id", {"fid": fort_id},
        ):
            conn.execute(
                "MATCH (c:Character {id: $cid})-[loc:LOCATED_IN]->(:LocationNode) "
                "DELETE loc", {"cid": cid})
            conn.execute(
                "MATCH (c:Character {id: $cid}), (b:LocationNode {id: $sid}) "
                "CREATE (c)-[:LOCATED_IN]->(b)", {"cid": cid, "sid": structure_id})
            rehomed += 1

    # The lord starts under his own roof. A player still parked on the bare
    # Fortification node has never been inside — a fresh world's first
    # materialization — so seat him in his solar instead of leaving him on
    # the grounds (which reads as the town street). A player already in a
    # room, or elsewhere in the world, is never touched.
    if fort_id:
        prow = _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $fid}) "
            "WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1", {"fid": fort_id})
        if prow:
            pid = prow[0][0]
            # castle grammar: many courts/stairs — HIS solar is the one whose
            # blob names him an owner; only when none does is the lowest id
            # taken. Never the arbitrary first row.
            home = next((r for r, owners in solars if pid in owners),
                        solar_rid)
            if home is None:
                bed = _rows(
                    conn,
                    "MATCH (c:Character {id: $cid})-[:SLEEPS_AT]->(r:LocationNode) "
                    "RETURN r.id ORDER BY r.id LIMIT 1", {"cid": pid})
                home = bed[0][0] if bed else None
            if home:
                conn.execute(
                    "MATCH (c:Character {id: $cid})-[loc:LOCATED_IN]->(:LocationNode) "
                    "DELETE loc", {"cid": pid})
                conn.execute(
                    "MATCH (c:Character {id: $cid}), (r:LocationNode {id: $rid}) "
                    "CREATE (c)-[:LOCATED_IN]->(r)", {"cid": pid, "rid": home})
                try:
                    import mainref
                    _m = mainref.live_main()
                    if _m is not None and hasattr(_m, "character_locations"):
                        _m.character_locations[pid] = home
                except Exception:
                    pass
                print(f"[castle] the lord takes his solar: {home}")

    rehouse_ok = True
    try:
        from db import noble_lodging
        rehoused = noble_lodging.rehouse_keep(conn, structure_id)
    except Exception as exc:
        print(f"[castle] noble lodging rehouse skipped for {structure_id}: {exc}")
        rehoused = 0
        rehouse_ok = False

    try:
        assigned += _bed_unbedded_servants(conn, structure_id, keep_room_ids, rehouse_ok)
    except Exception as exc:
        print(f"[castle] servant family bed heal skipped for {structure_id}: {exc}")

    if rehouse_ok:
        try:
            post_blob, _pfid, post_fblob = _load_keep_header(conn, structure_id)
            if post_blob is not None:
                post_sig = _lodging_signature(conn, structure_id, post_blob, fort_id, post_fblob)
                if post_sig is not None and post_sig != post_blob.get("lodging_sig"):
                    post_blob["lodging_sig"] = post_sig
                    conn.execute(
                        "MATCH (b:LocationNode {id: $id}) SET b.blob = $b",
                        {"id": structure_id, "b": json.dumps(post_blob)})
        except Exception as exc:
            print(f"[lodging] sig store failed for {structure_id}: {exc}")

    if assigned or rehomed or rehoused:
        print(f"[castle] {structure_id}: {assigned} beds assigned, "
              f"{rehomed} household re-homed into the keep"
              f"{f', {rehoused} noble(s) rehoused' if rehoused else ''}.")
    return True
