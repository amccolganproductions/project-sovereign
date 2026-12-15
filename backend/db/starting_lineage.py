"""Starting wife and concubine natal lineage & founding alliances (#15)."""
import datetime, json, random, zlib

from db import ages, alliances, generate_rulers as gr, houses, name_knowledge
from db import physique as ph, placeholder_generator as pg, religion
from db import religion_mechanics as rm, temperament, world_params

CONCUBINE_NOBLE_CHANCE = 0.35


def _given_name(full_name, old_dyn, player_dyn):
    s = (full_name or "").strip()
    if not s:
        return "Gyda"
    for suffix in (old_dyn, player_dyn, houses.house_from_name(s)):
        suf = (suffix or "").strip()
        if suf and s.endswith(" " + suf) and s[: -len(suf) - 1].strip():
            return s[: -len(suf) - 1].strip()
    parts = s.split()
    return parts[0] if len(parts) > 1 else s


def _quiet(fn, *args):
    try:
        fn(*args)
    except Exception:
        pass


def _ensure_matrilineal(conn, player_id, spouse_id):
    _quiet(conn.execute, "ALTER TABLE MARRIED_TO ADD matrilineal BOOLEAN DEFAULT false")
    for a, b in ((player_id, spouse_id), (spouse_id, player_id)):
        conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) SET r.matrilineal = true", {"a": a, "b": b})


def _link_parent(conn, parent_id, child_id):
    if not gr._one(conn, "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(c:Character {id: $c}) RETURN p.id ORDER BY p.id LIMIT 1", {"p": parent_id, "c": child_id}):
        conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": parent_id, "c": child_id})
    if not gr._one(conn, "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(p:Character {id: $p}) RETURN c.id ORDER BY c.id LIMIT 1", {"p": parent_id, "c": child_id}):
        conn.execute("MATCH (c:Character {id: $c}), (p:Character {id: $p}) CREATE (c)-[:IS_CHILD_OF]->(p)", {"p": parent_id, "c": child_id})


def _mint_elder_parents(conn, ruler, wife_age, today, house_dyn, seat_id, r_faith):
    lo, max_mother = max(ruler["age"], wife_age) + ages.ROMANCE_MIN, min(ruler["age"], wife_age) + 45
    style_m, style_f = world_params.TIER_STYLE.get(ruler["tier"], ("Lord", "Lady"))
    specs = [("Male", max(lo, max(ruler["age"], wife_age) + 24), style_m, pg.MALE_NAMES)]
    if lo <= max_mother:
        specs.append(("Female", max(lo, min(max_mother, max(ruler["age"], wife_age) + 22)), style_f, pg.FEMALE_NAMES))
    out = []
    for p_gender, p_age, style, pool in specs:
        seed = f"start_elder|{ruler['id']}|{p_gender}"
        pid = f"ch_{zlib.crc32(seed.encode()) & 0xFFFFFFFF:08x}"
        dob = pg.generate_dob(p_age, today, rng=random.Random(seed))
        if not gr._one(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": pid}):
            first = pool[int(religion.h01(f"{seed}|name") * len(pool)) % len(pool)]
            pg.insert_placeholder_char(conn, pid, f"{style} {first} {house_dyn}".strip(), dob, p_gender, is_noble=True,
                                       roles=["Resident", "Elder"], religion_id=r_faith or ph.SECULAR, dynasty=house_dyn)
            temperament.roll_for(conn, pid, p_age)
            if seat_id:
                gr._anchor(conn, pid, seat_id)
                _quiet(conn.execute, "MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": pid, "h": seat_id})
            if r_faith:
                _quiet(gr._follow_religion, conn, pid, r_faith)
        _link_parent(conn, pid, ruler["id"])
        out.append((pid, dob, p_gender))
    if len(out) == 2 and not gr._one(
        conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]-(b:Character {id: $b}) RETURN a.id ORDER BY a.id LIMIT 1",
        {"a": out[0][0], "b": out[1][0]},
    ):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)",
                     {"a": out[0][0], "b": out[1][0]})
    return out


def _align_parent_physiques(conn, partner_id, partner_raw, partner_gender, partner_age, parent_ids, today):
    """Align placeholder natal parents BEFORE harmonise_skin_lines_db so partner's sheet/tastes never drift."""
    ws = ph.get_physique(partner_raw)
    if not isinstance(ws, dict) or not parent_ids:
        return []
    par_sorted = sorted(set(parent_ids))
    gp_ids = sorted({gp for (gp,) in gr._rows(conn, "MATCH (g:Character)-[:IS_PARENT_OF]->(p:Character) WHERE p.id IN $ids RETURN g.id", {"ids": par_sorted}) if gp not in par_sorted})
    prows = {}
    for cid, raw, sex, dob, ptr, is_ph, pdesc in gr._rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.physique, c.gender, c.dob, c.physical_traits, "
              "coalesce(c.is_placeholder, true), coalesce(c.physical_description, '')", {"ids": par_sorted + gp_ids},
    ):
        ps = ph.get_physique(raw)
        if isinstance(ps, dict) and is_ph and not pdesc and not ps.get(ph.PICKED_KEY):
            prows[cid] = (ps, sex or "Male", gr._age_on(dob, today) or 45, list(ptr or []))
    avail_par, avail_gp = [p for p in par_sorted if p in prows], [g for g in gp_ids if g in prows]
    w_line, touched = (ph._forced_line(ws) or ph.skin_line_of(ws)), set()
    tan_targets = ({avail_par[0]} if avail_par else set()) | ({avail_gp[0]} if avail_gp else set())
    for cid, (ps, _sex, _age, _ptr) in prows.items():
        if w_line == ph.SKIN_LIGHT and (ps.get(ph.SKIN_LINE_KEY) != ph.SKIN_LIGHT or ps.get("complexion") == "tanned"):
            ps[ph.SKIN_LINE_KEY] = ph.SKIN_LIGHT
            if ps.get("complexion") == "tanned":
                ps["complexion"] = "fair"
            touched.add(cid)
        elif w_line == ph.SKIN_TANNED and cid in tan_targets:
            ps[ph.SKIN_LINE_KEY], ps["complexion"] = ph.SKIN_TANNED, "tanned"
            touched.add(cid)
    if avail_par:
        primary = avail_par[0]
        ps0, sex0, age0, ptr0 = prows[primary]
        z_w, z_p = ph._height_z(ws.get("height_cm"), partner_gender, partner_age), ph._height_z(ps0.get("height_cm"), sex0, age0)
        if z_w is not None and z_p is not None and abs(z_p - z_w) > 1.0 and not ph._stature_trait(ptr0):
            ps0["height_cm"] = ph._height_of_z(z_w, sex0, age0, 0)
            touched.add(primary)
        for f in ph.RESEMBLE_ORDINALS:
            wv, scale = ws.get(f), ph.ORDINAL_SCALES.get(f, ())
            if wv in scale and f not in ph._locked_fields(ptr0) and ps0.get(f) in scale:
                wi = scale.index(wv)
                if abs(scale.index(ps0[f]) - wi) > 1:
                    in_band = [v for v in ph._allowed_values(ps0, f, sex0, age0, ptr0, False) if v in scale and abs(scale.index(v) - wi) <= 1]
                    pick = wv if wv in in_band else (min(in_band, key=lambda v: abs(scale.index(v) - wi)) if in_band else None)
                    if pick:
                        ps0[f] = pick
                        touched.add(primary)
        cat_targets = [(f, ph._field_parent(f, par_sorted)) for f, _ in ph.RESEMBLE_CATEGORICAL] + [
            (f, ph._face_parent(partner_id, par_sorted)) for f in ph.DYNASTY_FACE_FIELDS
        ]
        for f, fp in cat_targets:
            if fp in prows and ws.get(f):
                fps, fsex, fage, fptr = prows[fp]
                if f not in ph._locked_fields(fptr):
                    if f == "hair_colour" and fps.get("hair_colour") in ph._AGED_HAIR:
                        if fps.get("hair_colour") == "grey" and ws["hair_colour"] in ph.BASE_HAIR_COLOURS:
                            fps["hair_base"] = ws["hair_colour"]
                            touched.add(fp)
                    elif ws[f] in ph._allowed_values(fps, f, fsex, fage, fptr, True):
                        fps[f] = ws[f]
                        touched.add(fp)
    for cid in sorted(touched):
        ps, sex, age, ptr = prows[cid]
        ph.reconcile(ps, sex, age, ptr, cid)
        conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p", {"id": cid, "p": json.dumps(ps)})
    return sorted(touched)


def _skin_of(raw):
    ps = ph.get_physique(raw)
    return (ph._forced_line(ps) or ph.skin_line_of(ps)) if isinstance(ps, dict) else None


def _placeholder_component(conn, seeds):
    comp, cur = set(), sorted({s for s in seeds if s})
    while cur:
        rows = gr._rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.is_placeholder, true), "
                              "coalesce(c.physical_description, '')", {"ids": cur})
        add = [cid for cid, is_ph, pdesc in rows if cid not in comp and is_ph and not pdesc]
        if not add:
            break
        comp.update(add)
        nbrs = {nid for q in ("MATCH (a:Character)-[:IS_PARENT_OF]->(b:Character) WHERE a.id IN $ids RETURN b.id",
                              "MATCH (a:Character)<-[:IS_PARENT_OF]-(b:Character) WHERE a.id IN $ids RETURN b.id")
                for (nid,) in gr._rows(conn, q, {"ids": add})}
        cur = sorted(nbrs - comp)
    return sorted(comp)


def _pick_parents_for_house(r, w_age, w_skin, today, consorts_by_r, parents_by_r, bad_kids):
    r_age, r_id, r_gen = r["age"], r["id"], r.get("gender") or "Male"
    max_gap = 45 if r_gen == "Female" else 65
    existing = parents_by_r.get(r_id) or []
    r_kid_bad = bool(w_skin and r["skin_line"] != w_skin and (bad_kids.get(r_id, set()) - {w_skin}))
    if (r.get("locked_skin") and w_skin and r["locked_skin"] != w_skin) or r_kid_bad:
        return None, None, False
    par_lock_bad = any(plock and w_skin and plock != w_skin for _, _, _, plock, _ in existing)
    if not par_lock_bad and ages.ROMANCE_MIN <= (r_age - w_age) <= max_gap:
        pars, con = [r_id], consorts_by_r.get(r_id)
        if con:
            c_age = gr._age_on(con[1], today) or 25
            c_kid_bad = bool(w_skin and con[4] != w_skin and (bad_kids.get(con[0], set()) - {w_skin}))
            if (c_age - w_age >= ages.ROMANCE_MIN and (con[2] != "Female" or c_age - w_age <= 45)
                    and not (con[3] and w_skin and con[3] != w_skin) and not c_kid_bad):
                pars.append(con[0])
        return "daughter", pars, True
    if existing:
        ok_pars = [
            pid for pid, pdob, pgen, plock, pskin in existing
            if (gr._age_on(pdob, today) or 50) - w_age >= ages.ROMANCE_MIN
            and ((pgen or "Male") != "Female" or (gr._age_on(pdob, today) or 50) - w_age <= 45)
            and not (plock and w_skin and plock != w_skin)
            and not (w_skin and pskin != w_skin and (bad_kids.get(pid, set()) - {w_skin}))
        ]
        return ("sibling", ok_pars, True) if ok_pars else ("sibling", None, False)
    return "sibling", None, (abs(r_age - w_age) <= 27 and max(r_age, w_age) <= 58)


def ensure_starting_lineage(conn):
    """Attach landed player's starting wives and ~35% of concubines to outside AI noble houses."""
    p_row = gr._one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles AND coalesce(p.is_dead, false) = false "
                          "RETURN p.id, p.gender, coalesce(p.dynasty, ''), coalesce(p.is_noble, false) ORDER BY p.id LIMIT 1")
    if not p_row:
        return {"wives": 0, "concubines": 0, "alliances": 0}
    pid, p_gender, p_dyn, p_noble = p_row[0], p_row[1] or "Male", p_row[2], bool(p_row[3])
    held = gr._rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.tier ORDER BY t.id", {"p": pid})
    if not held:
        return {"wives": 0, "concubines": 0, "alliances": 0}
    player_top = max(held, key=lambda r: (gr._TIER_RANK.get(r[1] or "", 0), r[0]))[0]
    g_row = gr._one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = g_row[0] if g_row and g_row[0] else datetime.date(1066, 1, 1)
    start_day = today.toordinal() if hasattr(today, "toordinal") else 717700

    p_cols = "w.id, w.name, w.dob, w.gender, coalesce(w.dynasty, ''), coalesce(w.is_noble, false), coalesce(w.physique, '')"
    wives = gr._rows(conn, f"MATCH (p:Character {{id: $p}})-[:MARRIED_TO]-(w:Character) WHERE w.id <> $p AND coalesce(w.is_dead, false) = false RETURN DISTINCT {p_cols} ORDER BY w.id", {"p": pid})
    try:
        concs = gr._rows(conn, f"MATCH (w:Character)-[:CONCUBINE_OF]->(p:Character {{id: $p}}) WHERE w.id <> $p AND coalesce(w.is_dead, false) = false RETURN DISTINCT {p_cols} ORDER BY w.id", {"p": pid})
    except Exception:
        concs = []
    if not wives and not concs:
        return {"wives": 0, "concubines": 0, "alliances": 0}

    rulers = {}
    for cid, cname, cdob, cgen, cdyn, cphys, cph, cpdesc, tid, tier in gr._rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
              "RETURN c.id, c.name, c.dob, c.gender, coalesce(c.dynasty, ''), coalesce(c.physique, ''), "
              "coalesce(c.is_placeholder, true), coalesce(c.physical_description, ''), t.id, t.tier ORDER BY c.id, t.id", {"p": pid},
    ):
        rank = gr._TIER_RANK.get(tier or "", 0)
        if cid not in rulers or rank > rulers[cid]["rank"]:
            r_skin = _skin_of(cphys)
            rulers[cid] = {"id": cid, "name": cname or "", "dob": cdob, "gender": cgen or "Male", "dynasty": cdyn,
                           "skin_line": r_skin, "locked_skin": r_skin if (not cph and cpdesc) else None,
                           "top_tid": tid, "tier": tier or "Count", "rank": rank}
    if not rulers:
        return {"wives": 0, "concubines": 0, "alliances": 0}

    name_knowledge.ensure_schema(conn)
    if p_gender == "Female":
        _quiet(rm.ensure_schema, conn)
    player_realm = alliances.realm_key(conn, player_top)
    player_faith, _ = religion.religion_of(conn, pid)
    r_ids = sorted(rulers)
    consorts_by_r, parents_by_r, seats_by_r, bad_kids = {}, {}, {}, {}
    for rid, sid, sdob, sgen, sphys, sph, spdesc in gr._rows(
        conn, "MATCH (r:Character)-[:MARRIED_TO]-(s:Character) WHERE r.id IN $ids AND s.id <> r.id AND coalesce(s.is_dead, false) = false "
              "RETURN r.id, s.id, s.dob, s.gender, coalesce(s.physique, ''), coalesce(s.is_placeholder, true), coalesce(s.physical_description, '') ORDER BY r.id, s.id",
        {"ids": r_ids},
    ):
        ss = _skin_of(sphys)
        consorts_by_r.setdefault(rid, (sid, sdob, sgen or "Female", ss if (not sph and spdesc) else None, ss))
    for pid_, pdob, pgen, pphys, pph, ppdesc, rid in gr._rows(
        conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(r:Character) WHERE r.id IN $ids RETURN p.id, p.dob, p.gender, "
              "coalesce(p.physique, ''), coalesce(p.is_placeholder, true), coalesce(p.physical_description, ''), r.id ORDER BY r.id, p.id",
        {"ids": r_ids},
    ):
        ps = _skin_of(pphys)
        parents_by_r.setdefault(rid, []).append((pid_, pdob, pgen or "Male", ps if (not pph and ppdesc) else None, ps))
    all_par_ids = sorted({p[0] for lst in parents_by_r.values() for p in lst} | set(r_ids) | {c[0] for c in consorts_by_r.values()})
    for pid_, kphys in gr._rows(
        conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) WHERE p.id IN $ids AND coalesce(c.is_placeholder, true) = false "
              "AND coalesce(c.physical_description, '') <> '' RETURN p.id, coalesce(c.physique, '')", {"ids": all_par_ids},
    ):
        ks = _skin_of(kphys)
        if ks:
            bad_kids.setdefault(pid_, set()).add(ks)
    for rid, lid in gr._rows(conn, "MATCH (r:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE r.id IN $ids RETURN r.id, l.id ORDER BY r.id, l.id", {"ids": r_ids}):
        seats_by_r.setdefault(rid, lid)
    for rid, r in rulers.items():
        r["age"] = gr._age_on(r["dob"], today) or 35
        r["realm"] = alliances.realm_key(conn, r["top_tid"])
        r["faith"], _ = religion.religion_of(conn, rid)
        r["house"] = houses.house_of_row(r["dynasty"], r["name"], True, True)
        r["seat"] = seats_by_r.get(rid) or gr._seat_for(conn, r["top_tid"])

    has_parents = {c for (c,) in gr._rows(conn, "MATCH (:Character)-[:IS_PARENT_OF]->(c:Character) RETURN DISTINCT c.id")}
    used_rulers, used_realms, touched = set(), set(), set()
    stats = {"wives": 0, "concubines": 0, "alliances": 0}

    def _pick_house(partner_id, w_age, w_skin, want_alliance):
        cands = []
        for r_id, r in rulers.items():
            if not r["house"] or (p_dyn and r["house"] == p_dyn):
                continue
            mode, pars, age_ok = _pick_parents_for_house(r, w_age, w_skin, today, consorts_by_r, parents_by_r, bad_kids)
            if not mode or (pars is None and parents_by_r.get(r_id)):
                continue
            outside = r["realm"] != player_realm and not alliances.related(conn, player_top, r["top_tid"])
            can_ally = bool(want_alliance and outside and not alliances.allied(conn, player_top, r["top_tid"])
                            and not alliances.consent_why(conn, player_top, r["top_tid"]))
            skins = ({r_id: r["skin_line"], **({consorts_by_r[r_id][0]: consorts_by_r[r_id][4]} if r_id in consorts_by_r else {})}
                     if mode == "daughter" else {p[0]: p[4] for p in parents_by_r.get(r_id, [])})
            skin_bad = (1 if (w_skin and ((r["skin_line"] and r["skin_line"] != w_skin)
                        or (pars is not None and any(skins.get(p) not in (None, w_skin) for p in pars)))) else 0)
            locks = {r_id: r["locked_skin"], **({consorts_by_r[r_id][0]: consorts_by_r[r_id][3]} if mode == "daughter" and r_id in consorts_by_r else {}),
                     **({p[0]: p[3] for p in parents_by_r.get(r_id, [])} if mode == "sibling" else {})}
            non_ph = 1 if (r["locked_skin"] or (pars is not None and any(locks.get(p) for p in pars))) else 0
            key = (0 if (not want_alliance or can_ally) else 1, 0 if r["realm"] not in used_realms else 1,
                   0 if r_id not in used_rulers else 1, skin_bad, non_ph, 0 if outside else 1, 0 if age_ok else 1,
                   0 if (player_faith and r["faith"] == player_faith) else 1, 0 if mode == "daughter" else 1,
                   -r["rank"], religion.h01(f"start-house|{partner_id}|{r_id}"), r_id)
            cands.append((key, (r, mode, pars, can_ally)))
        cands.sort(key=lambda x: x[0])
        return cands[0][1] if cands else None

    def _attach_partner(row, is_wife):
        cid, cname, cdob, cgen, cdyn, cnoble, cphys = row
        if cid in has_parents or (is_wife and cdyn and cdyn != p_dyn) or (not is_wife and cnoble):
            return
        if not is_wife and (not p_noble or religion.h01(f"conc-noble|{pid}|{cid}") >= CONCUBINE_NOBLE_CHANCE):
            return
        w_age, w_skin = gr._age_on(cdob, today) or 25, _skin_of(cphys)
        pick = _pick_house(cid, w_age, w_skin, want_alliance=is_wife)
        if not pick:
            return
        r, _mode, pars, can_ally = pick
        if pars is None and parents_by_r.get(r["id"]):
            return
        house_dyn = r["house"]
        conn.execute("MATCH (c:Character {id: $c}) SET c.name = $n, c.dynasty = $d, c.is_noble = true",
                     {"c": cid, "n": f"{_given_name(cname, cdyn, p_dyn)} {house_dyn}".strip(), "d": house_dyn})
        if is_wife and p_gender == "Female":
            _ensure_matrilineal(conn, pid, cid)
        minted_r = pars is None
        if minted_r:
            minted = _mint_elder_parents(conn, r, w_age, today, house_dyn, r["seat"], r["faith"])
            parents_by_r[r["id"]] = [(p_, d_, g_, None, w_skin) for p_, d_, g_ in minted]
            pars = [p[0] for p in minted]
        for p_cid in pars:
            _link_parent(conn, p_cid, cid)
        has_parents.add(cid)
        used_rulers.add(r["id"])
        used_realms.add(r["realm"])
        touched.update(_align_parent_physiques(conn, cid, cphys, cgen or "Female", w_age, pars, today))
        if minted_r:
            touched.update(pars + [r["id"]])
        if cphys:
            touched.update(pars + [cid])
        sibs = {s for (s,) in gr._rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(s:Character) WHERE p.id IN $ps AND s.id <> $c RETURN s.id", {"ps": pars, "c": cid})}
        for k_cid in sorted(set(pars) | {r["id"]} | sibs):
            name_knowledge.ensure_knows_name(conn, pid, k_cid, "marriage", 0)
        if is_wife and can_ally and alliances.consent(conn, player_top, r["top_tid"], start_day, marriage=[pid, cid], deed=False):
            stats["alliances"] += 1
        stats["wives" if is_wife else "concubines"] += 1

    for row, is_wife in [(w, True) for w in wives] + [(k, False) for k in concs]:
        _attach_partner(row, is_wife)
    if touched:
        comp = _placeholder_component(conn, touched)
        if comp:
            ph.harmonise_skin_lines_db(conn, comp)
    if stats["wives"] or stats["concubines"]:
        print(f"[starting_lineage] attached {stats['wives']} wife/wives ({stats['alliances']} alliance(s)), "
              f"{stats['concubines']} noble-born concubine(s)")
    return stats
