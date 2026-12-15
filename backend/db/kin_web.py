"""Organic cross-house / cross-settlement / cross-county / cross-kingdom commoner kin web.
Plain IS_PARENT_OF / IS_CHILD_OF / MARRIED_TO + HAS_MET edges only; zero DDL; dead bridges via placeholder_generator.
"""
import datetime, json, random, zlib
from db import acquaintance, kin, placeholder_generator as pg, workplace
STAMP_KEY, STAMP_VERSION = "kin_web_v", 1
_REL_PRIO = {"spouse": 0, "parent": 1, "child": 2, "sibling": 3}
_FARM_BIOMES = frozenset({"Plains", "Scrubland"})
_PLACES = frozenset({"Settlement", "Village", "Hamlet", "Fortification"}) | _FARM_BIOMES
_CAUSES = ("a winter fever", "the bloody flux", "a wasting sickness", "a fall from horseback", "a hunting mishap", "an old wound gone bad")
_rows = workplace._rows
_h = lambda k: zlib.crc32(str(k).encode("utf-8")) & 0xFFFFFFFF
_h01 = lambda k: _h(k) / 4294967296.0
_date = lambda v, fb=None: v.date() if isinstance(v, datetime.datetime) else (v if isinstance(v, datetime.date) else (fb or datetime.date(1066, 1, 1)))
_age = lambda dob, td: 30 if not dob else max(0, td.year - (d := _date(dob, td)).year - ((td.month, td.day) < (d.month, d.day)))

def _is_stamped(conn):
    try:
        from db import econ
        if isinstance(st := econ.live_get(conn, "econ"), dict): return int(st.get(STAMP_KEY) or 0) >= STAMP_VERSION
        r = _rows(conn, "MATCH (g:GameState) RETURN g.econ_state ORDER BY g.id LIMIT 1")
        raw = r[0][0] if r and r[0] else ""
        return bool(raw) and f'"{STAMP_KEY}"' in raw and int((json.loads(raw) or {}).get(STAMP_KEY) or 0) >= STAMP_VERSION
    except Exception: return False

def _write_stamp(conn):
    from db import econ
    st = econ.load(conn); st[STAMP_KEY] = STAMP_VERSION; econ.save(conn, st)

def _batch_edges(conn, rel, pairs):
    for i in range(0, len(pairs), 500):
        ch = pairs[i:i + 500]
        try: conn.execute(f"UNWIND $rows AS r MATCH (a:Character {{id: r.a}}), (b:Character {{id: r.b}}) CREATE (a)-[:{rel}]->(b)", {"rows": ch})
        except Exception:
            for r in ch:
                try: conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) CREATE (a)-[:{rel}]->(b)", r)
                except Exception: pass

def _load(conn, today):
    par_of, ptype = {}, {}
    for pid, pt, cid, ct in _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) RETURN p.id, p.type, c.id, c.type"):
        par_of[str(cid)] = (str(pid), str(pt or "")); ptype[str(pid)], ptype[str(cid)] = str(pt or ""), str(ct or "")
    r_str = {c: p for c, (p, pt) in par_of.items() if ptype.get(c) == "Room" and pt == "Structure"}
    s_pl = {c: p for c, (p, pt) in par_of.items() if ptype.get(c) == "Structure" and pt in _PLACES}
    p_co = {c: p for c, (p, pt) in par_of.items() if ptype.get(c) in _PLACES and pt == "County"}
    c_king = {}
    for cid in set(p_co.values()):
        cur = k = cid
        for _ in range(3):
            if cur not in par_of: break
            cur, ut = par_of[cur]
            if ut in ("Kingdom", "Duchy"): k = cur
            if ut == "Kingdom": break
        c_king[cid] = k
    res_h, nonres, f_manor, f_seat, f_ham, h_fort = {}, set(), {}, {}, {}, {}
    for lid, lt, ln, raw in _rows(conn, "MATCH (l:LocationNode) WHERE l.type IN ['Fortification','Hamlet','Structure'] RETURN l.id, l.type, l.name, coalesce(l.blob, '')"):
        lid, bl = str(lid), workplace._blob(raw)
        if lt == "Structure":
            if not (pl := s_pl.get(lid, "")) or ptype.get(pl) == "Fortification" or bl.get("plot_state") in ("burnt", "fallen"): continue
            if ptype.get(pl) in _FARM_BIOMES:
                if str(bl.get("kind") or bl.get("charter_subcategory") or "") == "Farmstead" or (not bl.get("kind") and not bl.get("charter_subcategory") and "farmstead" in str(ln or "").lower()):
                    res_h[lid] = pl
                continue
            if bl.get("charter_category") == "Residential" or str(bl.get("charter_subcategory") or ln or "") in workplace.RESIDENTIAL_SUBCATS: res_h[lid] = pl
            else: nonres.add(lid)
        elif lt == "Fortification":
            if isinstance(mv := (bl.get("setting") or {}).get("manor_village"), dict) and mv.get("village_id"): f_manor[lid] = str(mv["village_id"])
            if st := ((bl.get("town_joint") or {}).get("seat_town_id") or (bl.get("town_fit_pre") or {}).get("seat_town_id") or bl.get("seat_town_id")): f_seat[lid] = str(st)
        elif lt == "Hamlet" and bl.get("fort_id"): h_fort[lid] = str(bl["fort_id"]); f_ham[str(bl["fort_id"])] = lid
    adj = {}
    for a, b in _rows(conn, "MATCH (a:LocationNode)-[:BORDERS]->(b:LocationNode) WHERE a.type='County' AND b.type='County' RETURN a.id, b.id"):
        adj.setdefault(str(a), set()).add(str(b)); adj.setdefault(str(b), set()).add(str(a))
    living, prot, players = {}, set(), set()
    for cid, nm, dob, gen, nob, ph, roles, hid in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false)=false "
                  "RETURN c.id, c.name, c.dob, c.gender, coalesce(c.is_noble, false), coalesce(c.is_placeholder, false), c.roles, coalesce(c.home_id, '')"):
        cid, rl = str(cid), list(roles or [])
        living[cid] = (str(nm or ""), _date(dob, today) if dob else None, _age(dob, today), str(gen or "Male"), bool(ph), rl, str(hid or ""))
        if nob or "Player" in rl: prot.add(cid)
        if "Player" in rl: players.add(cid)
    prot |= {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE coalesce(c.is_dead, false)=false RETURN DISTINCT c.id")}
    par, chd, sp, pm = {}, {}, {}, {}
    has_dc = pg._has_death_columns(conn); _dcol = ", a.died_on" if has_dc else ""
    for q in (f"MATCH (a:Character)-[:IS_PARENT_OF]->(b:Character) RETURN a.id, b.id, a.dob, a.gender{_dcol}",
              f"MATCH (b:Character)-[:IS_CHILD_OF]->(a:Character) RETURN a.id, b.id, a.dob, a.gender{_dcol}"):
        for r in _rows(conn, q):
            a, b, dob, gen = str(r[0]), str(r[1]), r[2], r[3]
            dod = _date(r[4], None) if (has_dc and len(r) > 4 and r[4]) else None
            par.setdefault(b, set()).add(a); chd.setdefault(a, set()).add(b); pm.setdefault(a, (_age(dob, today), str(gen or "Male"), dod))
    for a, b in _rows(conn, "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) RETURN a.id, b.id"):
        sp.setdefault(str(a), set()).add(str(b)); sp.setdefault(str(b), set()).add(str(a))
    for pid in players:
        ks = chd.get(pid, set())
        prot |= ks | {g for k in ks for g in chd.get(k, ())} | par.get(pid, set()) | {s for p in par.get(pid, ()) for s in chd.get(p, ())} | sp.get(pid, set())
    def _res(lid, lt):
        if lt == "Room": h = r_str.get(lid, lid); pl = s_pl.get(h, ""); return h, pl, ptype.get(pl, "")
        return (lid, s_pl.get(lid, ""), ptype.get(s_pl.get(lid, ""), "")) if lt == "Structure" else (lid, lid, lt)
    loc = {}
    for cid, lid, lt in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE coalesce(c.is_dead, false)=false RETURN c.id, l.id, l.type ORDER BY c.id, l.id"):
        loc.setdefault(str(cid), _res(str(lid), str(lt or "")))
    for cid, info in living.items():
        if (cid not in loc or loc[cid][2] not in _PLACES) and info[6] in ptype: loc[cid] = _res(info[6], ptype[info[6]])
    h_mem, p_houses = {}, {}
    for cid in sorted(living):
        if cid not in prot and (hid := loc.get(cid, ("", "", ""))[0]) in res_h: h_mem.setdefault(hid, []).append(cid)
    for hid, ms in sorted(h_mem.items()):
        if any(living[c][2] >= 15 for c in ms): p_houses.setdefault(res_h[hid], []).append(hid)
    return (ptype, p_co, c_king, nonres, f_manor, f_seat, f_ham, h_fort, adj,
            living, prot, par, chd, sp, pm, loc, h_mem, p_houses, workplace.bulk_workplaces(conn))

def _flush(conn, new_dead, new_pc, new_met):
    if new_dead:
        cids = [r["char_id"] for r, _, _, _ in new_dead]
        have = {str(r[0]) for i in range(0, len(cids), 500) for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id", {"ids": cids[i:i + 500]})}
        if todo_d := [(r, d, c, f) for r, d, c, f in new_dead if r["char_id"] not in have]:
            pg.insert_placeholder_chars(conn, [r for r, _, _, _ in todo_d])
            faith_rows = [{"id": r["char_id"], "rid": f} for r, _, _, f in todo_d if f]
            for i in range(0, len(faith_rows), 500):
                ch = faith_rows[i:i + 500]
                try:
                    conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.id}), (rel:ReligionNode {id: r.rid}) CREATE (c)-[:FOLLOWS_RELIGION]->(rel)", {"rows": ch})
                except Exception:
                    for x in ch:
                        try: conn.execute("MATCH (c:Character {id: $id}), (rel:ReligionNode {id: $rid}) CREATE (c)-[:FOLLOWS_RELIGION]->(rel)", x)
                        except Exception: pass
            has_dc = pg._has_death_columns(conn)
            for i in range(0, len(todo_d), 500):
                ch = [{"id": r["char_id"], "d": d, "cause": c} for r, d, c, _ in todo_d[i:i + 500]]
                if has_dc:
                    try: conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.id}) SET c.is_dead=true, c.died_on=r.d, c.death_cause=r.cause", {"rows": ch}); continue
                    except Exception: pass
                for x in ch: pg.mark_dead_or_defer(conn, x["id"], x["d"], x["cause"])
    if new_pc:
        _batch_edges(conn, "IS_PARENT_OF", [{"a": p, "b": c} for p, c in new_pc])
        _batch_edges(conn, "IS_CHILD_OF", [{"a": c, "b": p} for p, c in new_pc])
    if new_met:
        try:
            ids = sorted({x for pair in new_met for x in pair})
            have_m = {(str(a), str(b)) for i in range(0, len(ids), 500) for a, b in _rows(conn, "MATCH (a:Character)-[:HAS_MET]->(b:Character) WHERE a.id IN $ids RETURN a.id, b.id", {"ids": ids[i:i + 500]})}
            acquaintance._create_edges(conn, [{"x": x, "y": y} for a, b in sorted(new_met) for x, y in ((a, b), (b, a)) if (x, y) not in have_m])
        except Exception: pass


def _weave(conn, current_date=None, only_place=None):
    r_d = _rows(conn, "MATCH (g:GameState) RETURN g.current_date") if current_date is None else None
    today = _date(current_date if current_date is not None else (r_d[0][0] if r_d and r_d[0][0] else None))
    (ptype, p_co, c_king, nonres, f_manor, f_seat, f_ham, h_fort, adj,
     living, prot, par, chd, sp, pm, loc, h_mem, p_houses, wps) = _load(conn, today)
    try:
        faith_of = {str(c): str(r) for c, r in _rows(conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN c.id, r.id")}
        fallback_faith = "rel_catholic" if _rows(conn, "MATCH (r:ReligionNode {id: 'rel_catholic'}) RETURN r.id") else (min(faith_of.values()) if faith_of else "")
    except Exception:
        faith_of, fallback_faith = {}, ""
    from db.household_generator import RECRUITABLE_RANKS, ROLE_CATALOG, role_key_of
    new_dead, new_pc, new_met, woven_h, seen_d, links = [], [], set(), {}, set(), 0
    cnt = {"servants": 0, "workers": 0, "hamlets": 0, "merchants": 0, "cross": 0}
    _lkin = lambda c: {k for k in (par.get(c, set()) | chd.get(c, set()) | sp.get(c, set()) | {s for p in par.get(c, ()) for s in chd.get(p, ())}) if k in living and k != c}
    _out_p = lambda c: {loc[k][1] for k in _lkin(c) if k in loc and loc[k][1] and loc[k][1] != loc.get(c, ("", "", ""))[1] and loc[k][2] != "Fortification"}
    _h_out = lambda hid: any(_out_p(c) for c in h_mem.get(hid, ()))
    _adult = lambda hid: next(iter(sorted((c for c in h_mem.get(hid, ()) if living[c][2] >= 15 and len(par.get(c, ())) < 2),
                                          key=lambda c: (len(par.get(c, ())), -living[c][2], c))), None)
    def _add_pc(p, c):
        if p not in par.get(c, ()): par.setdefault(c, set()).add(p); chd.setdefault(p, set()).add(c); new_pc.append((p, c))
    def _met(a, b):
        if a != b and a in living and b in living: new_met.add((a, b) if a < b else (b, a))
    def _link(a, b, mode="auto"):
        nonlocal links
        if a == b or a in prot or b in prot or loc.get(a, ("",))[0] == loc.get(b, ("",))[0] or b in _lkin(a): return False
        na, da, aa, *_ = living[a]; nb, db_, ab, *_ = living[b]
        if mode == "auto" and not par.get(a) and 16 <= ab - aa <= 48:
            _add_pc(b, a); _met(a, b); bg = living[b][3]
            for s in sorted(sp.get(b, ())):
                if len(par.get(a, ())) >= 2: break
                if s in living and s not in prot and s not in sp.get(a, ()) and living[s][3] != bg and loc.get(s, ("",))[0] == loc.get(b, ("",))[0] and 16 <= living[s][2] - aa <= 48:
                    _add_pc(s, a); _met(a, s)
            for k in sorted(chd.get(b, ())): _met(a, k)
            links += 1; return True
        if abs(aa - ab) > (18 if mode == "auto" else 22) or aa < 15 or ab < 15: return False
        for src, dst in ((b, a), (a, b)):
            if len(par.get(dst, ())) < 2:
                ddob, dgens = living[dst][1], {pm.get(ep, (0, "", None))[1] for ep in par.get(dst, ()) if pm.get(ep, (0, "", None))[1]}
                for p in sorted(par.get(src, ())):
                    pa_p, pg_p, pd_p = pm.get(p, (0, "", None))
                    if (p not in prot and p not in par.get(dst, ()) and p not in sp.get(dst, ())
                            and pa_p >= max(aa, ab) + 15 and (not pg_p or pg_p not in dgens)
                            and (pd_p is None or ddob is None or pd_p >= ddob)):
                        _add_pc(p, dst); _met(dst, p); [_met(dst, s) for s in chd.get(p, ())]; links += 1; return True
        if len(par.get(a, ())) >= 2 or len(par.get(b, ())) >= 2: return False
        x, y = (a, b) if a < b else (b, a); pid = "ch_%08x" % _h(f"kinweb|p|{x}|{y}")
        if pid in seen_d or pid in living or pid in pm: pid = "ch_%08x" % _h(f"kinweb|p2|{x}|{y}")
        ug = {pm.get(p, (0, "", None))[1] for p in (par.get(a, set()) | par.get(b, set()))}
        if ug == {"Male", "Female"}: return False
        seen_d.add(pid); brng = random.Random(_h(f"kinweb|b|{pid}"))
        gen = "Female" if ug == {"Male"} else ("Male" if ug == {"Female"} else brng.choice(["Male", "Female"]))
        pa = max(aa, ab) + brng.randint(20, 33)
        sn = next((n.rsplit(" ", 1)[1] for n in (nb, na) if " " in n.strip()), brng.choice(pg.PEASANT_SURNAMES))
        hi = today - datetime.timedelta(days=1); cd = [d for d in (da, db_) if d]
        lo = min((max(cd) + datetime.timedelta(days=30)) if cd else hi, hi)
        died = lo + datetime.timedelta(days=brng.randint(0, max(0, (hi - lo).days)))
        pf_rid = faith_of.get(a) or faith_of.get(b) or fallback_faith
        row_d = {"char_id": pid, "name": f"{brng.choice(pg.MALE_NAMES if gen == 'Male' else pg.FEMALE_NAMES)} {sn}",
                 "dob": pg.generate_dob(pa, today, rng=brng), "gender": gen, "roles": ["Resident"]}
        if pf_rid: row_d["religion_id"] = pf_rid
        new_dead.append((row_d, died, brng.choice(_CAUSES), pf_rid))
        pm[pid] = (pa, gen, died); _add_pc(pid, a); _add_pc(pid, b); _met(a, b); links += 1; return True
    def _try_h(a, hs, seed, mode="auto", cap=6):
        if not hs: return False
        st = _h(seed) % len(hs)
        for k in range(min(cap, len(hs))):
            hid = hs[(st + k) % len(hs)]; ms = [c for c in h_mem.get(hid, ()) if c != a and c not in prot]
            if mode == "auto" and not par.get(a) and (ps := [c for c in ms if 16 <= living[c][2] - living[a][2] <= 48]) and _link(a, ps[0], "auto"):
                woven_h[hid] = woven_h.get(hid, 0) + 1; return True
            for b in sorted((c for c in ms if living[c][2] >= 15 and len(par.get(c, ())) < 2),
                            key=lambda c: (abs(living[c][2] - living[a][2]), len(par.get(c, ())), c))[:2]:
                if _link(a, b, mode): woven_h[hid] = woven_h.get(hid, 0) + 1; return True
        return False
    only_co = p_co.get(only_place) if only_place else None
    by_co, by_k = {}, {}
    for pid in sorted(p_houses):
        if co := p_co.get(pid): by_co.setdefault(co, []).append(pid); by_k.setdefault(c_king.get(co, co), []).append(pid)
    # (a) Castle servants & (b) commoner workers <-> residential households
    for cid in sorted(living):
        if cid in prot or _lkin(cid): continue
        hid, pid, pt = loc.get(cid, ("", "", ""))
        if pt == "Fortification" and living[cid][4] and (not only_co or p_co.get(pid) == only_co):
            rk = role_key_of(living[cid][5])
            if ((rk and ROLE_CATALOG.get(rk, {}).get("rank") in RECRUITABLE_RANKS) or (not rk and (set(living[cid][5]) & {"Servant", "Household"}))) and _h01(f"kw|a|{cid}") < 0.50:
                pr = [f_ham.get(pid), f_manor.get(pid), f_seat.get(pid)]
                tiers = [p_houses[p] for p in pr if p in p_houses]
                if oth := [h for p in by_co.get(p_co.get(pid), ()) if p not in pr for h in p_houses[p]]: tiers.append(oth)
                for hs in tiers:
                    if _try_h(cid, [h for h in hs if woven_h.get(h, 0) < 3] or hs, f"kw|ah|{cid}"): cnt["servants"] += 1; break
        elif pt in ("Settlement", "Village", "Hamlet") and living[cid][2] >= 15 and (not only_place or pid == only_place) and (cid in wps or hid in nonres) and _h01(f"kw|b|{cid}") < 0.50:
            same = [h for h in p_houses.get(pid, ()) if h != hid]
            near = [h for p in by_co.get(p_co.get(pid), ()) if p != pid for h in p_houses[p]]
            for pool in ((near, same) if (near and _h01(f"kw|bn|{cid}") < 0.20) else (same, near)):
                if _try_h(cid, pool, f"kw|bh|{cid}"): cnt["workers"] += 1; break
    # (c) Hamlet <-> manor_village <-> county town/villages
    for hp in sorted(h_fort):
        if hp not in p_houses or (only_co and p_co.get(hp) != only_co): continue
        mv = f_manor.get(h_fort[hp], ""); mv_hs = p_houses.get(mv, [])
        oth_hs = [h for p in by_co.get(p_co.get(hp), ()) if p not in (hp, mv) and ptype.get(p) in ("Settlement", "Village") for h in p_houses[p]]
        made_h = 0
        for ch in p_houses[hp]:
            if _h_out(ch): made_h += 1; continue
            if (made_h > 0 and _h01(f"kw|c|{ch}") >= 0.65) or not (a := _adult(ch)): continue
            for pool in ((mv_hs, oth_hs) if (mv_hs and (not oth_hs or _h01(f"kw|cm|{ch}") < 0.60)) else (oth_hs, mv_hs)):
                if _try_h(a, pool, f"kw|ch|{ch}", "sibling"): made_h += 1; cnt["hamlets"] += 1; break
        for vh in (mv_hs if (mv_hs and oth_hs) else ()):
            if not _h_out(vh) and _h01(f"kw|cmv|{vh}") < 0.20 and (a := _adult(vh)) and _try_h(a, oth_hs, f"kw|cmvh|{vh}", "sibling"): cnt["hamlets"] += 1
    # (d1) Merchants <-> 1-2 partner towns in other counties/kingdoms
    towns, ext_m = [p for p in sorted(p_houses) if ptype.get(p) == "Settlement"] or sorted(p_houses), 0
    for cid in sorted(living):
        if cid in prot or living[cid][2] < 15 or "Merchant" not in living[cid][5]: continue
        pid = loc.get(cid, ("", "", ""))[1]; mco = p_co.get(pid, ""); mkg = c_king.get(mco, mco)
        if only_place and pid != only_place and (mco == only_co or ext_m >= 4): continue
        want, have = 1 + (_h(f"kw|m|{cid}") & 1), _out_p(cid)
        while len(have) < want:
            if only_place and pid != only_place: cands = [only_place] if (only_place in p_houses and only_place not in have) else []
            else:
                ok_ = [p for p in towns if p != pid and p not in have and c_king.get(p_co.get(p, ""), "") != mkg]
                oc_ = [p for p in towns if p != pid and p not in have and p_co.get(p, "") != mco]
                cands = (ok_ or oc_) if len(have) >= 1 else (oc_ or ok_)
            if not cands: break
            st = _h(f"kw|mp|{cid}|{len(have)}") % len(cands)
            tp = next((t for k in range(min(3, len(cands))) if _try_h(cid, p_houses[t := cands[(st + k) % len(cands)]], f"kw|mh|{cid}|{t}", "sibling", cap=8)), None)
            if not tp: break
            have.add(tp); cnt["merchants"] += 1
            if only_place and pid != only_place: ext_m += 1; break
    # (d2) Cross-settlement / adjacent-county / cross-kingdom residential houses
    for pid in ([only_place] if (only_place and only_place in p_houses) else sorted(p_houses)):
        co = p_co.get(pid, ""); kg = c_king.get(co, co)
        adj_p = [p for c2 in sorted(adj.get(co, ())) for p in by_co.get(c2, ())]
        oth_s, oth_k = [p for p in sorted(p_houses) if p != pid], [p for k2, ps in sorted(by_k.items()) if k2 != kg for p in ps]
        for hid in p_houses[pid]:
            if _h_out(hid) or (u := _h01(f"kw|d|{hid}")) >= 0.085 or not (a := _adult(hid)): continue
            t_pl = oth_k if (u < 0.02 and oth_k) else (adj_p if (adj_p and _h01(f"kw|da|{hid}") < 0.55) else oth_s)
            if not t_pl: continue
            tp = t_pl[_h(f"kw|dp|{hid}") % len(t_pl)]
            if _try_h(a, p_houses[tp], f"kw|dh|{hid}", "sibling", cap=8): cnt["cross"] += 1
    _flush(conn, new_dead, new_pc, new_met)
    return {"linked": links, "dead_bridges": len(new_dead), **cnt, "skipped": False}

def weave_world(conn, *, current_date=None, force=False) -> dict:
    if not force and _is_stamped(conn): return {"linked": 0, "skipped": True}
    out = _weave(conn, current_date=current_date); _write_stamp(conn); return out

def weave_settlement(conn, settlement_id, *, current_date=None) -> int:
    return int(_weave(conn, current_date=current_date, only_place=str(settlement_id)).get("linked") or 0) if settlement_id else 0

def kin_in_place(conn, cid, place_id) -> list[dict]:
    if not cid or not place_id: return []
    cid, pid = str(cid), str(place_id)
    sp = {str(r[0]) for q in ("MATCH (:Character {id: $id})-[:MARRIED_TO]->(k:Character) WHERE coalesce(k.is_dead, false)=false RETURN k.id",
                              "MATCH (k:Character)-[:MARRIED_TO]->(:Character {id: $id}) WHERE coalesce(k.is_dead, false)=false RETURN k.id")
          for r in _rows(conn, q, {"id": cid})}
    rels = {}
    for rel, grp in (("spouse", sp), ("parent", kin.parents_of(conn, cid)), ("child", kin.children_of(conn, cid)), ("sibling", kin.siblings_of(conn, cid))):
        for k in grp:
            if (ks := str(k)) != cid and ks not in rels: rels[ks] = rel
    if not rels: return []
    hits = {}
    q = ("MATCH (k:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE k.id IN $ids AND coalesce(k.is_dead, false)=false "
         "OPTIONAL MATCH (p1:LocationNode)-[:CONTAINS]->(l) OPTIONAL MATCH (p2:LocationNode)-[:CONTAINS]->(p1) "
         "RETURN k.id, k.name, l.id, l.type, p1.id, p2.id ORDER BY k.id, l.id")
    for kid, nm, lid, lt, p1, p2 in _rows(conn, q, {"ids": sorted(rels)}):
        kid, lid, p1s, p2s = str(kid), str(lid or ""), str(p1 or ""), str(p2 or "")
        if hid := (lid if lid == pid else ((p1s if lt == "Room" else lid) if p1s == pid else (p1s if p2s == pid else ""))):
            hits.setdefault(kid, {"cid": kid, "name": str(nm or ""), "rel": rels[kid], "house_id": hid})
    return sorted(hits.values(), key=lambda x: (_REL_PRIO[x["rel"]], x["cid"]))
