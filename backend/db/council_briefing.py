"""Fortnightly 'Reports of the Table' & per-office council briefing slate (<= 2 sentences/office; known state only)."""
import datetime
from db.world_start import START_DATE

REPORT_PERIOD_DAYS, OFFICE_BRIEF_CAP = 14, 2
_OFFICE_ORDER = ("marshal", "steward", "chaplain", "chancellor", "spymaster")
_TRIP_SRCS = ("patrol", "marshal", "steward", "chancellor", "chaplain", "spymaster", "courier", "eyre")

def _day_ord(d): return d.date().toordinal() if isinstance(d, datetime.datetime) else (d.toordinal() if isinstance(d, datetime.date) else int(d))
def is_report_sitting(day_ord) -> bool:
    d_ord = _day_ord(day_ord)
    return datetime.date.fromordinal(d_ord).weekday() == 0 and (d_ord - START_DATE.toordinal() + START_DATE.weekday()) % REPORT_PERIOD_DAYS == 0

def _cap(lines, cap=OFFICE_BRIEF_CAP):
    out = []
    for raw in lines or ():
        s = " ".join(str(raw or "").split()).strip()
        if s and not s.endswith((".", "!", "?")): s += "."
        if s and s not in out: out.append(s)
        if len(out) >= cap: break
    return out

def _act_line(actions, office):
    mine = [a for a in (actions or ()) if isinstance(a, dict) and str(a.get("office") or "").lower() == office]
    if not mine: return ""
    tot, bits = sum(int(a.get("pence") or 0) for a in mine), [str(a.get("summary") or a.get("kind") or "").strip().rstrip(".") for a in mine[-2:] if a.get("summary") or a.get("kind")]
    head = f"Discretionary outlays ({tot}d)" if tot > 0 else "Discretionary work"
    return f"{head}: {'; '.join(bits)}." if bits else f"{head}: {len(mine)} action(s) logged."

def fresh_trip_reports(conn, player_id, day_ord, since_days=7):
    if conn is None or not player_id: return []
    d_ord, pid_s, out = _day_ord(day_ord), str(player_id), []
    in_w = lambda e: isinstance(e, dict) and e.get("summary") and d_ord - since_days <= int(e.get("day") or 0) <= d_ord
    try:
        from db import poi_reports as pr
        if callable(getattr(pr, "county_debriefs", None)): out += [str(r["summary"]) for r in (pr.county_debriefs(conn, pid_s, max_age_days=since_days, today_ord=d_ord) or ()) if r.get("summary")]
        mine = (pr.load_reports(conn) or {}).get(pid_s) or {}
        out += [str(e["summary"]) for k, e in sorted(mine.items()) if not k.startswith("_") and in_w(e) and str(e.get("source") or "") in _TRIP_SRCS]
        out += [str(e["summary"]) for _k, e in sorted(((mine.get("_war") or {}).get("sightings") or {}).items()) if in_w(e)]
    except Exception: pass
    try:
        from db import finance_engine as fe; st = fe._load_state(conn)
        out += [str(e["summary"]) for k in ("patrol_debriefs", "office_actions") for e in (st.get(k) or ()) if in_w(e)]
    except Exception: pass
    return list(dict.fromkeys(out))

def _seat_county(conn, pid, counties):
    if not counties: return None
    try:
        from db import poi_reports as pr
        if sc := pr.seat_county_of(conn, pid):
            for row in counties:
                if row[1] == sc: return row
    except Exception: pass
    return counties[0]

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_CHAPLAIN_MISSIONS = ("convert_county", "convert_court", "sanctify_cause", "pastoral_visitation")
_CHURCH_W = ("church", "chapel", "cathedral", "temple", "mosque", "synagogue", "shrine")

def _faith_line(conn, tid, cid, cname, with_levers=False):
    from db import faith_policy as fp, realm_knowledge as rk, religion as rel
    rel_id = fp.official_faith(conn, tid) or rel.religion_of_char(conn, fp.holder_of(conn, tid)) or ""
    pol, lev = fp.get_policy(conn, tid), (f"; levers: {'/'.join(fp.allowed_policies(rel_id))}" if with_levers else "")
    if (folk := rk.folk_faith(conn, cid)) and (sh := folk.get("shares")):
        minor = f", {round(sh[1][2] * 100)}% {sh[1][1]}" if len(sh) > 1 and sh[1][2] >= 0.05 else ""
        return rel_id, f"Faith in {cname}: {round(sh[0][2] * 100)}% {sh[0][1]}{minor} (fervour {folk['fervour']}, policy {pol}{lev})."
    return rel_id, (f"Faith in {cname}: policy {pol}{lev}." if with_levers else "")

def _county_clergy(conn, cid, rel_id):
    """Public own-county clergy (Bishop vs Priest rank across Settlement/Structure/Room hops)."""
    from db import clergy_gen as cg, finance_facts as ff, religion_catalog as cat
    pt = (cat.clergy_title(rel_id, "parish") if rel_id else None) or "Priest"
    bt = (cat.clergy_title(rel_id, "prelate") if rel_id else None) or "Bishop"
    head_cid, town = cg.church_head_of(conn, cid), cg._county_town(conn, cid)
    bish_cid = cg.bishop_of(conn, town[0]) if (town and town[2] == "City") else None
    head_nm, bish_nm, priests, seen = (ff._char_name(conn, head_cid) if head_cid else ""), (ff._char_name(conn, bish_cid) if bish_cid else ""), [], set()
    p_toks, b_toks = {pt.lower(), "priest", "parish priest", "vicar", "curate", "rector", "imam", "rabbi", "volkhv", "godi"}, {bt.lower(), "bishop", "metropolitan", "archbishop"}
    for pat, bcols in (("-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(b:LocationNode {type: 'Structure'})-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-", "b.name, b.blob"),
                       ("-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(b:LocationNode {type: 'Structure'})<-[:LOCATED_IN]-", "b.name, b.blob"),
                       ("-[:CONTAINS]->(s:LocationNode)<-[:LOCATED_IN]-", "s.name AS bn, s.blob")):
        for ch_id, ch_nm, roles, b_nm, b_raw, s_nm in ff._rows(conn, f"MATCH (c:LocationNode {{id: $c}}){pat}(ch:Character) WHERE s.type IN ['Settlement', 'Village'] AND coalesce(ch.is_dead, false) = false RETURN ch.id, ch.name, ch.roles, {bcols}, s.name ORDER BY ch.id", {"c": cid}):
            if not ch_id or ch_id in seen: continue
            rset = {str(r).strip().lower() for r in (roles or ()) if r}
            is_b = (ch_id == bish_cid) or bool(rset & b_toks)
            is_p = (ch_id == head_cid) or bool(rset & p_toks) or ("church head" in rset and any(w in f"{b_nm or ''} {b_raw or ''}".lower() for w in _CHURCH_W))
            if not (is_b or is_p): continue
            seen.add(ch_id)
            if is_b and not bish_nm: bish_nm = ch_nm or ""
            p_rank = "Priest" if "priest" in rset else pt
            priests.append(f"{ch_nm or 'unnamed'} ({bt if is_b else (f'{p_rank}, county church head' if ch_id == head_cid else p_rank)}{f', {s_nm}' if s_nm else ''})")
    return bish_nm, head_nm, priests[:4], pt, bt

def _liturgical_line(rel_id, d_ord, cname, bish_nm, head_nm, pt, bt):
    from db import religion_catalog as cat
    dt, rid = datetime.date.fromordinal(max(1, int(d_ord or 1))), (cat.resolve_id(rel_id) if rel_id else "")
    hd = (cat.CATALOG.get(rid) or {}).get("holy_days") or {}
    wk_s = f"{_DAYS[int(hd['weekly_day'])]} {int(hd.get('service_hour') or 9):02d}:00" if hd.get("weekly_day") is not None else "no weekly service"
    best = min((((datetime.date(dt.year + (1 if datetime.date(dt.year, int(f["month"]), int(f["day"])) < dt else 0), int(f["month"]), int(f["day"])) - dt).days, f"{f['name']} ({int(f['day'])} {datetime.date(dt.year, int(f['month']), 1).strftime('%b')})")
                for f in (hd.get("festivals") or ()) if f.get("month") and f.get("day")), default=None)
    bish_s = f"{bt} {bish_nm}" if bish_nm else f"no resident {bt} in {cname}" + (f" (county church head: {head_nm}, {pt})" if head_nm else "")
    return f"Calendar: {_DAYS[dt.weekday()]}, {dt.day} {dt.strftime('%B %Y')}; weekly office {wk_s}{'; church court Sunday 11:00' if (rid and cat.church_forum(rid)) else ''}{f'; next feast {best[1]}' if best else ''}; {bish_s}."

def chaplain_portfolio(conn, pid, day_ord=None, state=None, actions=None):
    """<= 6 terse lines for the Chaplain's THE FAITH & PARISHES portfolio (public state only)."""
    if conn is None or not pid: return []
    from db import finance_facts as ff
    d_ord = _day_ord(day_ord) if day_ord is not None else (ff._today(conn) or START_DATE.toordinal())
    sc, lines, st = _seat_county(conn, pid, ff._held_counties(conn, pid)), [], state
    if not isinstance(st, dict):
        try: from db import finance_engine as fe; st = fe._load_state(conn)
        except Exception: st = {}
    act_s, purse_s = ff._office_mission_purse(st, pid, "chaplain", d_ord, "emergency_alms, scout_clergy")
    if sc:
        tid, cid, cname, _b = sc
        try:
            from db import church_court as cc
            rel_id, fl = _faith_line(conn, tid, cid, cname, with_levers=True)
            if fl: lines.append(fl)
            bish_nm, head_nm, priests, pt, bt = _county_clergy(conn, cid, rel_id)
            dock = cc.church_docket(conn, cid) or []
            her = sum(1 for k in dock if "heresy" in str(k.get("crime") or "").lower())
            lines.append(f"Parishes in {cname}: {', '.join(priests) or f'no parish {pt.lower()} recorded'}; church court {len(dock)} accused{f' ({her} heresy)' if her else ''}; discretionary {purse_s or 'purse 72/72d (emergency_alms, scout_clergy)'}.")
            lines.append(_liturgical_line(rel_id, d_ord, cname, bish_nm, head_nm, pt, bt))
        except Exception as exc:
            print(f"[council_briefing] chaplain_portfolio skipped: {exc}")
    try:
        from db import officer_missions as om
        g = om._graph(conn)
        mbits = [f"{mk} ({', '.join(ff._short_title(t.get('name') or t.get('id')) for t in (om.eligible_targets(conn, pid, mk, day_ord=d_ord, g=g, state=st) or [])[:3] if isinstance(t, dict)) or 'none'})" for mk in _CHAPLAIN_MISSIONS]
        lines.insert(1 if lines else 0, "Missions: " + "; ".join(mbits) + (f"; active: {act_s}" if act_s else "") + ".")
    except Exception: pass
    if a := _act_line(actions, "chaplain"): lines.append(a)
    return _cap(lines, cap=6)

def chaplain_facts(conn, pid, day_ord=None, state=None, actions=None):
    """<= 2 sentences of PUBLIC county faith, fervor, church court, conversions & alms."""
    if conn is None or not pid: return []
    from db import finance_facts as ff
    d_ord, lines = (_day_ord(day_ord) if day_ord is not None else ff._today(conn)), []
    if sc := _seat_county(conn, pid, ff._held_counties(conn, pid)):
        tid, cid, cname, _b = sc
        try:
            from db import church_court as cc
            if fl := _faith_line(conn, tid, cid, cname)[1]: lines.append(fl)
            if dock := cc.church_docket(conn, cid):
                her = sum(1 for k in dock if "heresy" in str(k.get("crime") or "").lower())
                lines.append(f"Church court holds {len(dock)} open case(s) in {cname}" + (f" ({her} heresy)." if her else "."))
        except Exception: pass
    try:
        from db import finance_engine as fe, officer_missions as om
        st = state if isinstance(state, dict) else fe._load_state(conn)
        mv = om.view(st, pid, d_ord); mlist = mv if isinstance(mv, list) else ((mv or {}).get("missions") or [])
        if conv := [m for m in mlist if m.get("state") in om.ACTIVE and m.get("kind") in om.CONVERSION_KINDS]: lines.append(f"Active conversion mission(s): {len(conv)} underway.")
    except Exception: pass
    if a := _act_line(actions, "chaplain"): lines.append(a)
    return _cap(lines)

def _office_lines(conn, off, cid_off, pid, fort_id, d_ord, state, actions):
    if off == "chaplain": return chaplain_facts(conn, pid, d_ord, state, actions)
    from db import finance_facts as ff
    lines = []
    if off == "marshal":
        try:
            from db import war_engine as we, war_view as wv, war_warning as ww
            if wars := [(w, s) for w in we.active_wars(conn) if w.get("status") in ("herald", "raging") and (s := we.player_war_side(conn, w))]:
                w, side = wars[0]; card, r, sg = wv.card(conn, w, side), we.perceived_side_ratio(conn, w, side), None
                rw = "banners uncounted" if r is None else ("outnumbered" if r < 0.7 else ("evenly matched" if r < 1.35 else "outnumbering them"))
                sg = card.get("siege"); sg_s = (f"; siege ({sg.get('stage') or 'castle'})" + (f" at {sg['town_name']}" if sg.get("town_name") else "")) if isinstance(sg, dict) and not sg.get("fallen") else ""
                calls, clk = len((card.get("calls") or {}).get("pending") or []), ((card.get("clock") or {}).get("line") or "").rstrip(".")
                lines.append(f"Active war ({len(wars)}): {rw}, {card['tide']['tide_line'].rstrip('.')}{sg_s}" + (f"; {calls} ally call(s) pending" if calls else "") + (f"; {clk}" if clk else "") + ".")
            elif th := ww.threats_for_player(conn, pid, d_ord): lines.append(f"War threat: {th[0].get('attacker_name') or 'a neighbour'} ({th[0].get('level') or 'signs'}).")
        except Exception: pass
        try:
            from db import manpower as mp, poi_reports as pr
            counties, bits = ff._held_counties(conn, pid), []
            if sc := _seat_county(conn, pid, counties): bits.append(f"levy readiness {int((mp.view(conn, state, sc[1]) or {}).get('levy_pool') or 0)} men in {sc[2]}")
            deb = [x for x in (state.get("patrol_debriefs") or []) if isinstance(x, dict) and d_ord - 14 <= int(x.get("day") or 0) <= d_ord] or (pr.county_debriefs(conn, pid, max_age_days=14, today_ord=d_ord) if callable(getattr(pr, "county_debriefs", None)) else [])
            if deb and deb[-1].get("summary"): bits.append(f"patrol word: {str(deb[-1]['summary']).rstrip('.')}")
            if bits: lines.append("Arms & patrols: " + "; ".join(bits) + ".")
        except Exception: pass
    elif off == "steward":
        try:
            from db import construction_jobs as cj, econ, estate_yields as ey, poi_reports as pr, town_growth as tg
            if sc := _seat_county(conn, pid, ff._held_counties(conn, pid)):
                _t, cid, cname, _b = sc
                for sid, sname in ff._rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.name ORDER BY s.id", {"c": cid}):
                    if nl := tg.news_lines(state, sid, sname or sid, d_ord): lines.append(nl[0]); break
                sb = cj.site_brief_for_county(conn, cid) or {}
                if sb.get("injury_name"): lines.append(f"Works in {cname}: worker injury ({sb['injury_name']}) awaits attention.")
                elif sb.get("no_worker"): lines.append(f"Works in {cname}: active site stands without crew.")
                elif sb.get("crew_active"): lines.append(f"Works in {cname}: {sb['crew_active']} hand(s) on site.")
                est = econ.live_get(conn, "econ") or econ.load(conn)
                band, feats = ((est.get("counties") or {}).get(cid) or {}).get("food_band"), (ey.feature_labels_of(fort_id) if fort_id else [])
                if band or feats: lines.append("; ".join(x for x in (f"{cname} stores {band}" if band else "", "estate larder disrupted by siege" if fort_id and econ.is_fort_besieged(est, fort_id) else (f"estate yields ({', '.join(feats)}) active" if feats else "")) if x) + ".")
            if callable(getattr(pr, "stale_outlying_counties", None)) and (stale := (pr.stale_outlying_counties(conn, pid, today_ord=d_ord) or [])) and stale[0].get("status"): lines.append(str(stale[0]["status"]))
        except Exception: pass
    elif off == "chancellor":
        try:
            from db import diplomacy as dip
            if titles := ff._player_titles(conn, pid):
                tid = ff._top_title(titles)[0]
                hrow = ff._one(conn, "MATCH (c:Character)-[r:HEIR_TO]->(t:TitleNode {id: $t}) WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.name, r.line_of_succession ORDER BY r.line_of_succession, c.id LIMIT 1", {"t": tid})
                wed = ff._one(conn, "MATCH (p:Character {id: $p})-[:MARRIED_TO]-(s:Character) WHERE coalesce(s.is_dead, false) = false RETURN count(s)", {"p": pid})
                bits = [f"heir stands as {hrow[1]}" if hrow else "no heir stands in the succession"] + (["lord remains unwed"] if not (wed and int(wed[0] or 0) > 0) else [])
                if pend := [p for p in (dip.pending_for(conn, pid, known_only=True) or []) if p.get("kind") in ("betrothal", "marriage", "alliance", "nap")]: bits.append(f"{len(pend)} foreign match/alliance letter(s) pending")
                lines.append("House & diplomacy: " + "; ".join(bits) + "."); lines.extend(ff._chancellor_audit_lines(state, tid, conn)[:1])
        except Exception: pass
    elif off == "spymaster":
        try:
            from db import council_intel as ci, realm_knowledge as rk, spy_staff as ss
            if (titles := ff._player_titles(conn, pid)) and (intents := rk.intents_against(conn, pid, ff._top_title(titles)[0], day=d_ord)): lines.append(f"Foreign ambition sensed: {ff._title_name(conn, intents[0]['attacker_top'])} ({intents[0].get('level') or 'rumour'}).")
            if cid_off:
                held = ci._held(conn, pid)
                top_tids = [t[0] for t in (titles or ()) if t and t[0]]
                if (sp := (ci.realm_view(conn, state, pid, held, d_ord) or {}).get("spymaster") if held else None) and sp.get("at_home"):
                    if (leaks := sp.get("leaks") or []) and leaks[0].get("text"): lines.append(str(leaks[0]["text"]))
                    elif (sp.get("culprit") or {}).get("cid"): lines.append(f"Home watch caught {sp['culprit'].get('name') or 'an officer'} skimming.")
                    elif (mcid := next((ci.culprit_of(state, tid_, "marshal") for tid_ in dict.fromkeys(top_tids + [t_ for t_, _c_, _b_ in held]) if ci.culprit_of(state, tid_, "marshal")), "")):
                        lines.append(f"Home watch caught {ci._known_name(conn, pid, mcid) or 'the marshal'} skimming garrison wages.")
                lines.extend((ss.spymaster_prompt_facts(conn, state, cid_off, d_ord) or [])[:1])
        except Exception: pass
    if a := _act_line(actions, off): lines.append(a)
    return _cap(lines)

def _seat_map(seated_by_office):
    if isinstance(seated_by_office, dict):
        return {str(k).strip().lower(): str(v) for k, v in seated_by_office.items() if k and v}
    from db import finance_facts as ff
    seats = {}
    for m in (seated_by_office or ()):
        if not isinstance(m, dict) or not m.get("cid"): continue
        toks = {str(r).strip().lower().replace(" ", "_") for r in (m.get("roles") or ())} | {str(m.get("seat") or m.get("office") or "").strip().lower().replace(" ", "_")}
        off = ff._resolve_office(toks)
        if off in _OFFICE_ORDER and off not in seats: seats[off] = str(m["cid"]); continue
        raw_s = str(m.get("seat") or m.get("office") or "").lower()
        for cand in _OFFICE_ORDER:
            if cand in raw_s and cand not in seats: seats[cand] = str(m["cid"]); break
    return seats

def build_table_briefing(conn, player_id, fort_id, day_ord, seated_by_office, office_actions=None):
    d_ord, seats = _day_ord(day_ord), _seat_map(seated_by_office)
    try: from db import finance_engine as fe; state = fe._load_state(conn)
    except Exception: state = {}
    acts = list(office_actions) if office_actions is not None else [a for a in (state.get("office_actions") or []) if isinstance(a, dict) and d_ord - REPORT_PERIOD_DAYS <= int(a.get("day") or 0) <= d_ord]
    by_office, lines = {}, []
    for off in _OFFICE_ORDER:
        if off in seats and (got := _cap(_office_lines(conn, off, seats[off], player_id, fort_id, d_ord, state, acts))):
            by_office[off] = got; lines.append(f"{off.capitalize()}: {' '.join(got)}")
    return {"is_report_sitting": is_report_sitting(d_ord), "day_ord": d_ord, "by_office": by_office, "lines": lines, "digest": " ".join(lines)}
