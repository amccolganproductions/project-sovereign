"""Active councillors: domestic inspections, autonomous rotation, patrol debriefs,
coin-conserving discretionary office purses, and away status."""
import json
from db import econ, finance_roads, finance_works as fw, graft, poi_reports as pr, purse

DOMESTIC_KINDS = ("inspect_county", "inspect_garrison", "border_recon", "circuit_eyre", "pastoral_visitation", "covert_outing")
OFFICE_DEFAULT_KIND = {"steward": "inspect_county", "marshal": "inspect_garrison", "chancellor": "circuit_eyre", "chaplain": "pastoral_visitation", "spymaster": "covert_outing"}
OFFICE_CAPS_D = {"steward": 120, "marshal": 96, "chaplain": 72, "spymaster": 84, "chancellor": 84}
OFFICE_ACTIONS_ALLOWED = {"steward": frozenset({"urgent_repair", "bargain_stores", "scout_clerk"}), "marshal": frozenset({"watch_supplies", "scout_guard"}),
                          "chaplain": frozenset({"emergency_alms", "scout_clergy"}), "spymaster": frozenset({"informant_coin"}), "chancellor": frozenset({"scout_envoy"})}
ROTATION_STALE_DAYS, COOLDOWN_DAYS, RESERVE_FLOOR_D, ACTIONS_KEEP, DEBRIEFS_KEEP, MAX_CONCURRENT_AUTO = 45, 21, 120, 48, 12, 1
_MOTIVATED = frozenset({"diligent", "just", "ambitious", "zealous", "brave"})
_rows, _one, _jdict = pr._rows, pr._one, pr._jdict

def _short_place(name):
    s = str(name or "").strip()
    return next((s[len(p):].strip() for p in ("County of ", "Duchy of ", "Kingdom of ", "Barony of ") if s.startswith(p)), s) or "the county"
def _county_name(conn, cid):
    r = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": str(cid)}) if (conn and cid) else None
    return _short_place(r[0] if r and r[0] else cid)
def county_dest_for(conn, county_id, home_fort=""):
    cid = str(county_id or "")
    if not conn or not cid: return ""
    for (f,) in _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) RETURN f.id ORDER BY f.id", {"c": cid}):
        if f and str(f) != home_fort: return str(f)
    r = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.type, s.id LIMIT 1", {"c": cid})
    return str(r[0]) if r and r[0] else cid

def _county_town_issues(conn, st, cid, day_ord):
    from db import town_growth as tg
    out = []
    for sid, nm, raw in _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.name, s.blob ORDER BY s.id", {"c": str(cid)}):
        nm, blob = str(nm or sid), _jdict(raw)
        if lines := tg.news_lines(st, sid, nm, day_ord): out.extend(lines); continue
        bits = (["burnt quarters"] if (blob.get("burnt_quarter") or blob.get("ravaged")) else []) + ([f"{len(u)} unhoused camped outside"] if (u := tg.unhoused(conn, sid, blob)) else [])
        if bits: out.append(f"In {nm}: {', '.join(bits)}.")
    return out

def _scan_and_log_hosts(conn, pid, cid, day_ord, source):
    out = []
    try:
        from db import host_orders as ho, war_engine as we
        watch = {str(cid)} | {str(r[0]) for r in _rows(conn, "MATCH (c:LocationNode {id: $c})-[:BORDERS]-(n:LocationNode {type: 'County'}) RETURN DISTINCT n.id ORDER BY n.id", {"c": str(cid)}) if r and r[0]}
        for w in we.active_wars(conn):
            if w.get("status") not in ("herald", "raging"): continue
            pside, det = we.player_war_side(conn, w), we._det(w.get("detail"))
            for h in sorted((we._hosts_of(conn, w["id"]) or {}).values(), key=lambda x: x.get("id", "")):
                if h.get("state") == "disbanded" or int(h.get("banners") or 0) <= 0 or (pside and str(h.get("side") or "") == pside): continue
                if (h_cid := str(ho.host_county_live(conn, h, day_ord=day_ord) or "")) not in watch: continue
                h_loc = str(h.get("loc_id") or we._fort_in_county(conn, h_cid) or h_cid)
                h_nm = we._strip(det.get("atk_name" if h.get("side") == "attacker" else "def_name") or "A hostile host")
                h_sum = f"Hostile host of {h_nm} near {_county_name(conn, h_cid)}."
                pr.record_war_sighting(conn, pid, h_loc, source, "host", h_sum, day_ord=day_ord, war_id=w["id"], county_id=h_cid, label=f"Host of {h_nm}")
                out.append(h_sum)
    except Exception as exc: print(f"[inspections] border host scan skipped: {exc}")
    return out

def _public_faith_summary(conn, cid):
    """PUBLIC FOLLOWS_RELIGION & church-court backlog ONLY (Six Truth Oracles: never hidden traits)."""
    cid, counts, seen = str(cid), {}, set()
    for hops in ("-[:CONTAINS]->", "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->", "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"):
        for ch_id, rname in _rows(conn, f"MATCH (co:LocationNode {{id: $c}}){hops}(l:LocationNode)<-[:LOCATED_IN]-(ch:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) WHERE coalesce(ch.is_dead, false) = false RETURN ch.id, r.name ORDER BY ch.id", {"c": cid}):
            if ch_id and ch_id not in seen: seen.add(ch_id); counts[str(rname or "Unstated")] = counts.get(str(rname or "Unstated"), 0) + 1
    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:2]
    try: backlog = int((_one(conn, "MATCH (k:CaseNode) WHERE k.county_id = $c AND k.court = 'church' AND k.state = 'accused' RETURN count(k)", {"c": cid}) or [0])[0] or 0)
    except Exception: backlog = 0
    alms = int((((econ.load(conn).get("counties") or {}).get(cid) or {}).get("church_d")) or 0)
    return f"Public parishes in {_county_name(conn, cid)}: {', '.join(f'{n} ({k})' for n, k in top) if top else 'parishes quiet'}; church-court backlog {backlog}, parish purse {alms}d."

def _works_brief(cblob):
    w = fw.works_of(cblob)
    if isinstance(act := w.get("active"), dict):
        wn = str((fw.WORKS.get(act.get("key")) or {}).get("name") or act.get("key") or "Work")
        st = "stalled" if (int(act.get("stalled") or 0) > 0 or int(act.get("due_d") or 0) > 0 or act.get("no_worker")) else "rising"
        return f"{wn} {st} ({int(act.get('weeks_done') or 0)}/{max(1, int(act.get('weeks') or 1))} wk)"
    bad = sorted((int(e.get("condition", 100)), k) for k, e in (w.get("built") or {}).items() if isinstance(e, dict) and int(e.get("condition", 100)) < pr.DECAY_REPORT_AT)
    return f"{str((fw.WORKS.get(bad[0][1]) or {}).get('name') or bad[0][1])} in poor repair ({bad[0][0]}%)" if bad else ""

def resolve_domestic_inspection(conn, state, m, g, day, pid_player):
    from db import officer_missions as om
    kind, lord, officer, tid = m["kind"], m["owner_pid"], m["officer_cid"], m.get("target_tid") or ""
    cid = str(m.get("county_id") or (g.get("loc") or {}).get(tid) or ((_one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"t": tid}) or [""])[0]))
    if not cid: m["state"], m["result"] = "moot", "no county found"; return "moot"
    cname, cblob, skill, traits, top_tid = _county_name(conn, cid), fw._county_blob(conn, cid), om._skill(conn, officer, om.CONTEST[kind]["skill"]), om._traits_of(conn, officer), om._top_title_of(g, lord)
    snaps, alias = (state.get("steward") or {}), (state.get("steward_top") or {})
    steward_dish = (kind == "inspect_county") and bool(any(isinstance(r, dict) and r.get("honest") is False for k in (tid, top_tid) if k for r in (snaps.get(k) or alias.get(k),)) or ("deceitful" in traits and "honest" not in traits) or pr._steward_is_dishonest(state, tid, top_tid, cblob))
    cnodes = pr._county_nodes(conn, cid)
    was_soft = bool(pr.county_word_status(conn, lord, cid, today_ord=day).get("softened")) or any(isinstance(e, dict) and e.get("softened") for lid, e in (pr.load_reports(conn).get(str(lord)) or {}).items() if lid in cnodes)
    src_role = om.MISSION_KINDS[kind]["role"]
    pr.refresh_from_officer(conn, lord, officer, src_role, day_ord=day, _allow_soften=steward_dish, _force_soften=steward_dish, counties=[cid], visited=True)
    facts, caught_soft, wb = [], False, _works_brief(cblob)
    if kind == "inspect_county":
        if steward_dish: facts.append(f"{pr.SOFTENED_SUMMARY} in {cname}.")
        else:
            est = econ.load(conn)
            facts.append(f"{cname} stores stand {econ.band_of(est, cid) if cid in (est.get('counties') or {}) else 'adequate'}" + (f"; {wb}." if wb else "; works in order."))
            if skill >= 8 and (iss := _county_town_issues(conn, state, cid, day)): facts.append(iss[0])
    elif kind in ("inspect_garrison", "border_recon"):
        band, hosts = int(finance_roads.banditry_of(cblob)), _scan_and_log_hosts(conn, lord, cid, day, "marshal")
        facts.append(f"{cname} garrison watch: {'heavy banditry' if band >= 40 else ('some road banditry' if band >= 20 else 'quiet roads')}" + (f", {wb}." if wb else "."))
        if hosts and (skill >= 8 or kind == "border_recon"): facts.append(hosts[0])
    elif kind == "circuit_eyre":
        unrest, rnote, cracked = int(cblob.get("unrest") or 0), "", 0
        try:
            from db import finance_audit as _fa, render_ride as _rr
            if callable(rr_fn := getattr(_rr, "reeve_receipts", None)) and (recs := rr_fn(state, cid)): rnote = f" ({len(recs)} reeve receipts checked)"
            if callable(cc_fn := getattr(_fa, "cross_check_alibi", None)):
                est_cc = econ.load(conn)
                for chk_tid in dict.fromkeys(t for t in (tid, top_tid) if t):
                    cracked += len((cc_fn(conn, state, chk_tid, officer, day, method="circuit_eyre", county_id=cid, econ_st=est_cc) or {}).get("cracked") or ())
        except Exception: pass
        caught_soft = bool(was_soft or cracked)
        facts.append(f"Circuit eyre in {cname} contradicts the steward's softened report{rnote}; unrest {unrest}." if caught_soft else f"Circuit eyre in {cname}: rolls checked{rnote}, unrest {unrest}" + (f", {wb}." if wb else "."))
    elif kind == "pastoral_visitation": facts.append(_public_faith_summary(conn, cid))
    elif kind == "covert_outing":
        hosts = _scan_and_log_hosts(conn, lord, cid, day, "spymaster")
        facts.append(f"Quiet word from {cname}: unrest {int(cblob.get('unrest') or 0)}, graft {int(graft.corruption_of(cblob))}" + (f"; {hosts[0]}" if hosts else "."))
    summary = " ".join(facts[:2]).strip() or f"Inspection of {cname} completed."
    pr.record_county_word(conn, lord, cid, src_role, summary, day_ord=day, officer_cid=officer, kind=kind, soften=steward_dish, debrief=True, extra={"caught_softening": caught_soft, "softened": steward_dish, "skill": skill})
    m["state"], m["result"] = "done", summary
    m["report"] = {"day": int(day), "county_id": cid, "softened": steward_dish, "caught_softening": caught_soft, "skill": skill, "facts": facts[:3], "summary": summary}
    if lord == pid_player:
        try:
            from db import word
            word.send_word(conn, facts=facts[:3], subjects=[officer], origin_id=word.seat_of(conn, lord) or m.get("home_fort") or "", scope=word.HOUSEHOLD, kind=kind, bearer=officer, at_minute=int(day) * 1440 + 600)
        except Exception as exc: print(f"[inspections] word delivery skipped: {exc}")
    return "done"

def record_patrol_debrief(conn, j, day_ord, st=None):
    from db import knights
    pid, cid = knights.player_id(conn), str((j or {}).get("county_id") or "")
    if not conn or not pid or not cid: return None
    kcid, kname, cname = str(j.get("char_id") or ""), str(j.get("char_name") or "A household knight"), _county_name(conn, cid)
    pr.refresh_from_officer(conn, pid, kcid, "patrol", day_ord=day_ord, _allow_soften=False, counties=[cid], visited=True)
    town_issues, wb, clashes, hosts = _county_town_issues(conn, st or {}, cid, day_ord), _works_brief(fw._county_blob(conn, cid)), list(j.get("bandit_fights") or []), _scan_and_log_hosts(conn, pid, cid, day_ord, "patrol")
    parts = [p for p in (town_issues[0].rstrip(".") if town_issues else "", wb, f"{len(clashes)} bandit clash{'es' if len(clashes) != 1 else ''} on the road" if clashes else "", hosts[0].rstrip(".") if hosts else "") if p]
    summary = f"Patrol of {cname} ({kname}): " + ("; ".join(parts) if parts else "roads quiet and works in order") + "."
    entry = {"day": int(day_ord), "county_id": cid, "county_name": cname, "knight_cid": kcid, "knight_name": kname, "summary": summary, "bandit_clashes": len(clashes), "hostile_hosts": len(hosts), "town_issues": town_issues[:2], "works": wb}
    pr.record_county_word(conn, pid, cid, "patrol", summary, day_ord=day_ord, officer_cid=kcid, kind="knight_patrol", soften=False, debrief=True, extra=entry)
    if isinstance(st, dict): deb = st.setdefault("patrol_debriefs", []); deb.append(entry); del deb[:-DEBRIEFS_KEEP]
    return entry
def start_inspection(conn, pid, kind, target_tid_or_cid, day_ord=None, *, officer_cid="", autonomous=False, state=None):
    from db import officer_missions as om
    if kind not in DOMESTIC_KINDS: return {"ok": False, "reason": "unknown inspection kind", "line": "unknown inspection kind"}
    day, g, tgt = int(day_ord if day_ord is not None else om._today(conn)), om._graph(conn), str(target_tid_or_cid or "")
    tid = tgt if tgt in g["tier"] else next((t for t, c in g["loc"].items() if c == tgt), "")
    res = om.start_mission(conn, pid, om._top_title_of(g, pid), kind, officer_cid or om.officer_of(conn, pid, kind), tid, day, state=state, g=g)
    if res.get("ok") and autonomous:
        st = state if state is not None else om._fe()._load_state(conn)
        for m in reversed(om._missions(st)):
            if m.get("id") == res.get("id"): m["autonomous"] = True; break
        if state is None: om._fe()._save_state(conn, st)
    return res
def _busy_near_player(conn, player_id):
    """Officers currently in parley, at a door parley, or in/adjacent to the player's room."""
    import sys
    busy = set()
    for mod in (sys.modules.get("main"), sys.modules.get("__main__")):
        if not mod: continue
        if isinstance(ap := getattr(mod, "active_parley_members", None), (set, list, tuple)): busy.update(ap)
        for dp_name in ("door_parley", "_door_parley"):
            if isinstance(dp := getattr(mod, dp_name, None), dict):
                for k in ("cid", "partner"):
                    if v := dp.get(k): busy.add(v.get("id") if isinstance(v, dict) else v)
        if isinstance(locs := getattr(mod, "character_locations", None), dict) and (p_rm := locs.get(player_id)):
            near = {p_rm}
            try:
                from db import door_locks as _dl
                near.update(((_dl._geo(conn, p_rm) or {}).get("nbrs") or {}).keys())
            except Exception: pass
            busy.update(c for c, rm in locs.items() if c and c != player_id and rm in near)
    return busy

def maybe_autonomous_rotation(conn, player_id, day_ord, state=None):
    from db import dungeon, noble_travel, officer_missions as om
    from db.world_start import START_DATE
    if not conn or not player_id: return []
    fe, own_save, day = om._fe(), state is None, int(day_ord)
    st = fe._load_state(conn) if own_save else state
    if int(st.get("insp_rot_day") or -1) >= day: return []
    st["insp_rot_day"] = day
    active_auto = [m for m in om._missions(st) if m.get("owner_pid") == player_id and m.get("autonomous") and (m.get("state") == "running" or om._riding_home(m, day))]
    if len(active_auto) >= MAX_CONCURRENT_AUTO:
        if own_save: fe._save_state(conn, st)
        return []
    away = noble_travel.away_cids(conn) | _busy_near_player(conn, player_id)
    last_map, seat_cid = st.setdefault("insp_last", {}), pr.seat_county_of(conn, player_id)
    stale_out = pr.stale_outlying_counties(conn, player_id, today_ord=day, min_days=ROTATION_STALE_DAYS)
    seat_st = pr.county_word_status(conn, player_id, seat_cid, today_ord=day) if seat_cid else {}
    seat_ref = int(seat_st.get("last_day") or 0) or START_DATE.toordinal()
    started = []
    for office in sorted(OFFICE_DEFAULT_KIND, key=lambda o: om.h01(f"rot|{player_id}|{o}|{day}")):
        ocid = om.seat_holder(conn, player_id, office)
        if not ocid or ocid in away or not om.on_duty(st, ocid, day) or dungeon.edge_of(conn, ocid) or day - int(last_map.get(office) or -9999) < COOLDOWN_DAYS: continue
        traits, kind = om._traits_of(conn, ocid), OFFICE_DEFAULT_KIND[office]
        sk = om._skill(conn, ocid, om.CONTEST[kind]["skill"])
        if "lazy" in traits or (office == "marshal" and "craven" in traits) or (not (traits & _MOTIVATED) and sk < 10): continue
        soft_cid = next((c for c in pr.sites.counties_held(conn, player_id) if c != seat_cid and pr.county_word_status(conn, player_id, c, today_ord=day).get("softened")), "") if office == "chancellor" else ""
        target_cid = soft_cid or (stale_out[0]["county_id"] if stale_out else (seat_cid if seat_cid and day - seat_ref >= ROTATION_STALE_DAYS and ((traits & _MOTIVATED) or sk >= 12) else ""))
        if target_cid and (r := start_inspection(conn, player_id, kind, target_cid, day_ord=day, officer_cid=ocid, autonomous=True, state=st)).get("ok"):
            last_map[office] = day; started.append({"office": office, "officer_cid": ocid, "kind": kind, "county_id": target_cid, "mission_id": r.get("id")}); break
    if own_save: fe._save_state(conn, st)
    return started
maybe_autonomous_errand = maybe_autonomous_rotation

def fortnight_spent(state, office, day_ord):
    return sum(int(a.get("pence") or 0) for a in ((state or {}).get("office_actions") or ()) if isinstance(a, dict) and a.get("office") == office and int(a.get("day") or 0) // 14 == int(day_ord) // 14)
def recent_office_actions(state, since_day=None, office=None):
    return [dict(a) for a in ((state or {}).get("office_actions") or ()) if isinstance(a, dict) and (since_day is None or int(a.get("day") or 0) >= int(since_day)) and (not office or a.get("office") == office)]
def execute_discretionary_action(conn, pid, office, kind, county_id, pence, day_ord=None, *, officer_cid="", recipient_cid="", summary="", state=None, econ_st=None):
    from db import dungeon, officer_missions as om
    no = lambda why: {"ok": False, "reason": why, "pence": 0}
    office_l, kind_l, amt = str(office or "").strip().lower(), str(kind or "").strip().lower(), int(pence or 0)
    if office_l not in OFFICE_CAPS_D: return no("unknown office")
    if kind_l not in OFFICE_ACTIONS_ALLOWED[office_l]: return no("requires the lord's seal")
    ocid = officer_cid or om.seat_holder(conn, pid, office_l)
    if amt <= 0 or not ocid or not om._alive(conn, ocid) or dungeon.edge_of(conn, ocid): return no("invalid amount or officer unavailable")
    fe, own_st, own_ec = om._fe(), state is None, econ_st is None
    st, est, day = (fe._load_state(conn) if own_st else state), (econ.load(conn) if own_ec else econ_st), int(day_ord if day_ord is not None else om._today(conn))
    if fortnight_spent(st, office_l, day) + amt > OFFICE_CAPS_D[office_l]: return no(f"fortnightly allowance exhausted ({OFFICE_CAPS_D[office_l]}d cap)")
    top_tid = om._top_title_of(om._graph(conn), pid)
    if not top_tid or purse.balance(conn, (purse.TITLE, top_tid)) < amt + RESERVE_FLOOR_D: return no("treasury reserve too low")
    cid = str(county_id or pr.seat_county_of(conn, pid) or "")
    dest_ep = ((purse.CHAR, str(recipient_cid)) if (recipient_cid and om._alive(conn, recipient_cid)) else ((purse.CHURCH, cid) if (office_l == "chaplain" and kind_l in ("emergency_alms", "scout_clergy")) else (purse.FOLK, cid)) if cid in (est.get("counties") or {}) else None)
    if dest_ep is None: return no("no valid recipient purse")
    seq = int(st.get("office_act_seq") or 0) + 1; st["office_act_seq"] = seq
    skim_d, net_amt, fort_id = 0, amt, str(om._seat_fort(conn, pid) or "")
    try:
        from db import finance_audit as _fa_s
        if callable(sk_fn := getattr(_fa_s, "skim_discretionary_purse", None)):
            sk_res = sk_fn(conn, st, top_tid, ocid, office_l, amt, day, fort_id=fort_id, county_id=cid, lord_cid=pid, execute=False, seq=seq, record=False) or {}
            skim_d, net_amt = max(0, int(sk_res.get("skimmed_d") or 0)), max(0, int(sk_res.get("net_outlay_d") if sk_res.get("net_outlay_d") is not None else amt))
    except Exception: skim_d, net_amt = 0, amt
    why = f"{office_l} discretionary: {kind_l.replace('_', ' ')}"
    moved_net = purse.transfer(conn, (purse.TITLE, top_tid), dest_ep, net_amt, why, key=f"offact|{office_l}|{kind_l}|{day}|{seq}", day_ord=day, econ_st=est) if net_amt > 0 else 0
    moved_skim = purse.transfer(conn, (purse.TITLE, top_tid), (purse.CHAR, ocid), skim_d, why, key=f"offact|{office_l}|{kind_l}|{day}|{seq}|sk", day_ord=day, econ_st=est) if skim_d > 0 else 0
    moved = moved_net + moved_skim
    if moved <= 0: return no("transfer refused")
    if moved_skim > 0:
        try:
            from db import finance_audit as _fa_rec
            if callable(rec_fn := getattr(_fa_rec, "record_discretionary_skim", None)):
                rec_fn(conn, st, top_tid, ocid, office_l, moved, moved_skim, day, fort_id=fort_id, county_id=cid, lord_cid=pid, seq=seq)
        except Exception: pass
    if kind_l == "urgent_repair" and cid:
        cblob = fw._county_blob(conn, cid); works = fw.works_of(cblob)
        if bad := sorted((int(e.get("condition", 100)), k) for k, e in (works.get("built") or {}).items() if isinstance(e, dict) and int(e.get("condition", 100)) < 100):
            works["built"][bad[0][1]]["condition"] = min(100, bad[0][0] + 12); fw._save_works(conn, cid, works, cblob)
    elif kind_l == "bargain_stores" and cid in (est.get("counties") or {}): econ.give(est, cid, "grain_sack", 2.0)
    elif kind_l in ("watch_supplies", "emergency_alms") and cid:
        cblob = fw._county_blob(conn, cid); kf = "banditry" if kind_l == "watch_supplies" else "unrest"
        cblob[kf] = max(0, int(cblob.get(kf) or 0) - 2); conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cid, "b": json.dumps(cblob)})
    entry = {"day": day, "office": office_l, "cid": ocid, "county_id": cid, "kind": kind_l, "pence": int(moved), "summary": str(summary or "").strip() or f"{office_l.capitalize()} spent {moved}d on {kind_l.replace('_', ' ')} in {_county_name(conn, cid)}."}
    acts = st.setdefault("office_actions", []); acts.append(entry); del acts[:-ACTIONS_KEEP]
    if own_ec: econ.save(conn, est)
    if own_st: fe._save_state(conn, st)
    return {"ok": True, "entry": entry, "pence": int(moved)}

def away_status_for(conn, pid, cid, state=None, day=None):
    from db import dungeon, officer_missions as om
    if not conn or not cid: return ""
    st, d = (state if state is not None else om._fe()._load_state(conn)), int(day if day is not None else om._today(conn))
    if dungeon.edge_of(conn, cid): return "Held abroad"
    m = om.active_of(st, cid) or next((x for x in reversed(om._missions(st)) if x.get("officer_cid") == cid and om._riding_home(x, d)), None)
    if m is not None:
        kind = m.get("kind") or ""
        if kind in om.HOME_KINDS: return ""
        if m.get("public") is False or kind in ("covert_outing", "spy_on_realm"): return "Out on business"
        if om.is_travel(m):
            left = max(1, int(m.get("home_day") or m.get("due_day") or d) - d)
            place = _county_name(conn, m["county_id"]) if m.get("county_id") else _short_place((_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": m.get("target_tid") or ""}) or [""])[0])
            return f"Inspecting {place} (~{left}d)" if kind in DOMESTIC_KINDS else f"Abroad at {place} (~{left}d)"
    try:
        from db import errand_journey as ej
        for j in ej._journeys(conn):
            if not isinstance(j, dict) or j.get("char_id") != cid or j.get("dissolved"): continue
            if j.get("public") is False: return "Out on business"
            rem = max(1, (max(0, int(j.get("minutes_total") or 0) - int(j.get("minutes_done") or 0)) + 1439) // 1440)
            return f"Inspecting {_county_name(conn, j.get('county_id') or j.get('to') or '')} (~{rem}d)" if (j.get("visit") or {}).get("reason") == "inspection" else f"Away (~{rem}d)"
    except Exception: pass
    return ""
