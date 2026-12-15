"""Capped AI Courts (Pillar 5: OI-2283 + Cases C5g-2b / C7 / C8).

Authoritative scope for NPC-county tales, cover-ups, unrest theft-at-70,
unwitnessed murder inquiries, and arithmetic inquiry closure. Zero-oracle
(never reads Deed.rumour/rumour_origin/rumour_by), never calls player-only
word.send_word for NPC lords, honors charge_names_doer, keyed h01 rolls.
"""
from db import pass_memo

AI_COURTS_CAP = 8
AI_INQ_DAYS = 5                 # cover_up.daily gets a 5-day window before inquiry concludes
AI_INQ_PER_DAY = 2              # max NPC inquiries resolved per day across capped AI courts
AI_INQ_REOPEN_CLOSE_DAYS = 14   # post-acquittal reopened NPC inquiry auto-closes no_fault
AI_BRING_PER_DAY = 1            # max off-screen NPC bring_tale per day
AI_BRING_P = 0.40
AI_MOOT_COURTIERS = 3           # judge + up to 3 courtiers taught capped-court judgement (feel=False)
_LIVE_CACHE = {}                # (id(conn), day, pid, pkey, cap) -> tuple[str, ...]


def invalidate():
    _LIVE_CACHE.clear()


def _player_counties(conn):
    try:
        from db import rumours
        return set(rumours._player_counties(conn) or ())
    except Exception: return set()


def _county_of(conn, loc_id):
    if not loc_id: return ""
    try:
        from db import justice_engine as je
        return je.county_of(conn, loc_id) or ""
    except Exception: return ""


@pass_memo.memo(
    "ai_courts.static",
    r"HOLDS_TITLE|CAPITAL_LOCATION|CONTAINS|DE_FACTO_VASSAL_OF|BORDERS|"
    r"SLEEPS_AT|finance_state|diplomacy_state|independent_since|roles|is_dead",
)
def _static_tiers(conn, pid, pcounties_key, cap):
    """Tiers 2..5 (liege, vassals, spy/informer/envoy, bordering neighbours), sorted per tier."""
    from db import diplomacy, finance_engine as fe, justice_engine as je, lieges, manpower, recognition
    pcounties, out, seen = set(pcounties_key), [], set()

    def add(cid):
        if cid and cid not in pcounties and cid not in seen and len(out) < cap:
            seen.add(cid)
            out.append(cid)

    def add_seats(rulers):
        for r in rulers:
            for c in sorted(recognition.seat_counties(conn, r) or ()):
                add(c)

    try:  # Tier 2: direct liege's seat counties
        tids = [r[0] for r in je._rows(
            conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id", {"p": pid})]
        add_seats(sorted({lieges.holder_of(conn, lieges.title_liege(conn, t))
                          for t in tids if lieges.title_liege(conn, t)} - {None, "", pid}))
    except Exception: pass
    if len(out) < cap:  # Tier 3: direct vassals' seat counties
        try:
            add_seats([r[0] for r in je._rows(
                conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(pt:TitleNode)<-[:DE_FACTO_VASSAL_OF]-"
                      "(vt:TitleNode)<-[:HOLDS_TITLE]-(vh:Character) WHERE NOT coalesce(vh.is_dead, false) "
                      "AND vh.id <> $p RETURN DISTINCT vh.id ORDER BY vh.id", {"p": pid})])
        except Exception: pass
    if len(out) < cap:  # Tier 4: active player spy agent, informer, or resident envoy
        t4 = set()
        try:
            st = fe._load_state(conn) or {}
            for key, states, fkey in (("spy_agents", ("running", "awaiting_orders"), "dest_fort"),
                                      ("informers", ("active", "paused"), "host_fort")):
                for rec in (st.get(key) or {}).values():
                    if isinstance(rec, dict) and rec.get("owner_pid") == pid and rec.get("state") in states and rec.get(fkey):
                        t4.add(_county_of(conn, rec[fkey]))
        except Exception: pass
        try:
            for e in diplomacy.envoys_of(conn, pid) or ():
                tt = e.get("to_top") or e.get("target_tid") or ""
                t4.add(_county_of(conn, e.get("dest_fort") or "")
                       or (manpower.county_of_title(conn, tt) if tt else ""))
        except Exception: pass
        for c in sorted(t4 - {"", None}):
            add(c)
    if len(out) < cap and pcounties:  # Tier 5: bordering neighbour counties
        try:
            for (nb,) in je._rows(conn, "MATCH (a:LocationNode)-[:BORDERS]-(b:LocationNode) "
                                        "WHERE a.id IN $pc AND b.type = 'County' RETURN DISTINCT b.id ORDER BY b.id",
                                  {"pc": sorted(pcounties)}):
                add(nb)
        except Exception: pass
    return tuple(out[:cap])


def capped_ai_courts(conn, cap=AI_COURTS_CAP):
    """Up to `cap` non-player counties: visited, liege, vassals, spies/envoys, borders."""
    cap = int(cap or 0)
    from db import deeds, justice_engine as je, word
    pid = je._player_cid(conn) if cap > 0 else ""
    if not pid: return ()
    pcounties = _player_counties(conn)
    pkey = tuple(sorted(pcounties))
    if pass_memo.is_active():
        static = _static_tiers(conn, pid, pkey, cap)
    else:
        try: day = int(deeds._now(conn)) // 1440
        except Exception: day = 0
        ck = (id(conn), day, pid, pkey, cap)
        static = _LIVE_CACHE.get(ck)
        if static is None:
            if len(_LIVE_CACHE) > 64: _LIVE_CACHE.clear()
            static = _LIVE_CACHE[ck] = _static_tiers(conn, pid, pkey, cap)
    visited = ""
    try:  # Tier 1: player's currently visited NPC county (always live)
        vco = _county_of(conn, word.lord_place(conn, pid) or "")
        if vco and vco not in pcounties: visited = vco
    except Exception: pass
    return ((visited,) + tuple(c for c in static if c != visited)[:cap - 1]) if visited else tuple(static[:cap])


def active_court_counties(conn, cap=AI_COURTS_CAP):
    """Player counties union capped AI courts."""
    return frozenset(_player_counties(conn)) | frozenset(capped_ai_courts(conn, cap=cap))


def should_record_far_judgement(conn, case):
    """AFK-1129 guard: mint far judgement DeedNodes for active courts, nobles, and player-household cases."""
    county = (case or {}).get("county_id") or ""
    if not case:
        return False
    if county and county in active_court_counties(conn):
        return True
    from db import justice_engine as je, post_engine, word
    pid, acc, vic = je._player_cid(conn), case.get("accused_id") or "", case.get("victim_id") or ""
    if (pid and pid in (acc, vic)) or (acc and je._is_noble(conn, acc)) or (vic and je._is_noble(conn, vic)):
        return True
    seat = word.seat_of(conn, pid) if pid else ""
    return bool(seat and any(c and post_engine.place_of_char(conn, c) == seat for c in (acc, vic)))


def npc_moot_witnesses(conn, case, judge_id, jdid, minute):
    """Teach a capped-AI-court judgement deed to judge, <=3 courtiers, and a visiting player (feel=False)."""
    county = (case or {}).get("county_id") or ""
    if not jdid or not county or county not in capped_ai_courts(conn):
        return []
    from db import deeds, household_roles as hr, justice_engine as je, moot_session, rumours, word
    pid, acc = je._player_cid(conn), case.get("accused_id") or ""
    targets = [judge_id] if (judge_id and judge_id != pid and not je._dead(conn, judge_id)) else []
    fort = case.get("fort_id") or moot_session.seat_fort_of_county(conn, county) or ""
    if pid and pid != acc:  # Spec §6.5: visiting player inside the NPC keep/fort on moot day sees the doom
        lp = word.lord_place(conn, pid) or ""
        if lp and ((fort and lp == fort) or (not fort and _county_of(conn, lp) == county)):
            targets.append(pid)
    rids = sorted(set(hr._fort_resident_ids(conn, fort) or ()) - {pid, acc, judge_id, ""}) if fort else []
    if rids:
        adults = [c for c, dob in je._rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND NOT coalesce(c.is_dead, false) "
                  "AND NOT coalesce(c.is_placeholder, false) AND NOT 'Player' IN c.roles RETURN c.id, c.dob ORDER BY c.id",
            {"ids": rids}) if rumours.is_adult(dob, int(minute))]
        adults.sort(key=lambda c: (je.h01(f"mootwit|{jdid}|{c}"), c))
        targets.extend(adults[:AI_MOOT_COURTIERS])
    return [c for c in targets if deeds.learn(conn, c, jdid, "did" if c == judge_id else "saw", int(minute), feel=False, queue=False)]


def npc_bring_tale_daily(conn, d_ord, ai_counties=None):
    """Off-screen NPC bring_tale across capped AI courts (max 1/day, zero-oracle, no player word)."""
    from db import deeds, idle_engine as ie, justice_engine as je, justice_model as jm, rumours
    cos = sorted(capped_ai_courts(conn) if ai_counties is None else ai_counties)
    now_min, lo_min = int(d_ord) * 1440 + 540, (int(d_ord) - 90) * 1440
    cands = je._rows(
        conn, "MATCH (d:Deed) WHERE d.county_id IN $co AND coalesce(d.crime_key, '') <> '' "
              "AND d.minute >= $lo AND d.minute <= $hi AND NOT coalesce(d.absolved, false) "
              "AND coalesce(d.punishment, '') = '' RETURN d.id, d.county_id, d.crime_key "
              "ORDER BY d.minute DESC, d.id LIMIT 24", {"co": cos, "lo": lo_min, "hi": now_min}) if cos else []
    have = {r[0] for r in je._rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id IN $d RETURN DISTINCT k.deed_id",
                                   {"d": [r[0] for r in cands]})} if cands else set()
    rem = [r for r in cands if r[0] not in have]
    casts = deeds.cast_bulk(conn, [r[0] for r in rem]) if rem else {}
    wc = deeds.has_word_cols(conn)
    bcol = ", coalesce(r.belief, '')" if wc else ""
    for did, county, ck in rem:
        lord, _t, is_p, _l = je._county_lord(conn, county)
        actor = next((c for c, r in casts.get(did, ()) if r == "actor"), "")
        if jm.spec_or_none(ck) is None or is_p or not lord or not actor or actor == lord or je._dead(conn, actor) \
                or je.open_case_for(conn, actor, ck, county) or je.acquitted_of(conn, actor, ck, county):
            continue
        bels = [(r[0], r[1]) for r in je._rows(
            conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) WHERE NOT coalesce(c.is_dead, false) "
                  f"AND NOT coalesce(c.is_placeholder, false) AND NOT 'Player' IN c.roles "
                  f"RETURN c.id, c.dob, coalesce(r.via, ''){bcol} ORDER BY c.id", {"d": did})
            if r[0] != actor and r[2] not in deeds.UNKNOWN_DOER_VIAS
            and deeds.belief_of(r[2], r[3] if wc else "") in ("believed", "certain")]
        elig = [c for c, dob in bels if c != lord and rumours.is_adult(dob, now_min)]
        if len(bels) < 1 + ie.BRING_BELIEVERS or not elig:
            continue
        hostile = ({r[0] for r in je._rows(conn, "MATCH (a:Character)-[o:OPINION_OF]->(b:Character {id: $t}) "
                                                 "WHERE a.id IN $i AND o.score <= $m RETURN a.id",
                                           {"i": elig, "t": actor, "m": int(rumours.TALE_OPINION_MAX)})}
                   | {r[0] for r in je._rows(conn, "MATCH (a:Character)-[:IS_RIVAL]-(b:Character {id: $t}) "
                                                   "WHERE a.id IN $i RETURN a.id", {"i": elig, "t": actor})})
        busy = {r[0] for r in je._rows(conn, "MATCH (k:CaseNode) WHERE k.accuser_id IN $i AND k.state IN $st "
                                             "RETURN k.accuser_id",
                                       {"i": sorted(hostile), "st": list(ie._TALE_STATES_OPEN)})} if hostile else set()
        pool = sorted(hostile - busy, key=lambda c: (je.h01(f"npc_bring_who|{d_ord}|{did}|{c}"), c))
        if pool and je.h01(f"npc_bring|{d_ord}|{did}|{pool[0]}") < AI_BRING_P:
            deeds.learn(conn, lord, did, "told", now_min, source=pool[0], feel=False, queue=False)
            res = je.open_inquiry(conn, did, opened_by=pool[0], minute=now_min)
            if res.get("ok"):
                je.note_asked(conn, res["case_id"], actor); return 1
    return 0


def npc_inquiries_daily(conn, d_ord, ai_counties=None):
    """Arithmetic solver for NPC-county inquiries (waits AI_INQ_DAYS, max AI_INQ_PER_DAY, zero-oracle)."""
    from db import case_trail, deeds, dungeon, justice_engine as je, justice_model as jm, officer_missions as om
    cos = sorted(capped_ai_courts(conn) if ai_counties is None else ai_counties)
    rows = je._rows(conn, "MATCH (k:CaseNode) WHERE k.state = 'inquiry' AND k.county_id IN $co "
                          "RETURN k.id, coalesce(k.minted_minute, 0), coalesce(k.deed_id, ''), k.county_id "
                          "ORDER BY k.minted_minute, k.id", {"co": cos}) if cos else []
    minute, wc, done = int(d_ord) * 1440 + 540, deeds.has_word_cols(conn), 0
    extra = ", coalesce(r.belief, ''), coalesce(r.hushed_by, ''), coalesce(r.hush_how, '')" if wc else ""
    for kid, minted_min, did, county in rows:
        if done >= AI_INQ_PER_DAY: break
        if int(d_ord) - int(minted_min or 0) // 1440 < AI_INQ_DAYS: continue
        case, (lord, _t, is_p, _l) = je.case_of(conn, kid), je._county_lord(conn, county)
        if not case or case.get("state") != "inquiry" or is_p: continue
        def _close(disp, reason="", cul=""):
            je.close_inquiry(conn, kid, disp, reason=reason, by=lord or "", minute=minute, culprit_cid=cul)
            return 1
        det = case.get("detail_obj") or {}
        acqs = [a for a in (det.get("acquittals") or ()) if isinstance(a, dict)]
        deed = deeds.get(conn, did) if did else None
        if not lord:
            done += _close("withdrawn", "no lord sits"); continue
        if not deed or (acqs and int(d_ord) - max(int(a.get("day") or 0) for a in acqs) >= AI_INQ_REOPEN_CLOSE_DAYS):
            done += _close("no_fault", "no further proof"); continue
        crime = case.get("crime") or deed.get("crime_key") or ""
        officer = om.seat_holder(conn, lord, "spymaster") or om.seat_holder(conn, lord, "chancellor") or lord
        officer = lord if (je._dead(conn, officer) or dungeon.edge_of(conn, officer)) else officer
        actors = [c for c, r in deeds.cast_of(conn, deed) if r in deeds.DOER_ROLES]
        eye, believers = [], []
        for r in je._rows(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) WHERE NOT coalesce(c.is_dead, false) "
                                f"RETURN c.id, coalesce(r.via, ''){extra} ORDER BY c.id", {"d": did}):
            if r[0] in actors or (wc and r[3] and r[4] in ("threatened", "asked", "paid")):
                continue
            if r[1] in ("saw", "evidence", "confessed"):
                eye.append(r[0])
            elif r[1] not in deeds.UNKNOWN_DOER_VIAS and deeds.belief_of(r[1], r[2] if wc else "") in ("believed", "certain"):
                believers.append(r[0])
        tr = case_trail.trail_of(conn, did)
        item_owner = next((r[0] for iid in sorted(str(i) for i in (tr.get("items") or ()) if i)
                           for r in [je._one(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                                                   "WHERE NOT coalesce(c.is_dead, false) RETURN c.id ORDER BY c.id LIMIT 1",
                                             {"i": iid})] if r and r[0] and r[0] != lord), "")
        accuser0 = case.get("accuser_id") or ""
        named = ([item_owner] if item_owner else []) + (
            actors if (eye or believers or (accuser0 and deeds.via_of(conn, accuser0, did) not in ("",) + deeds.UNKNOWN_DOER_VIAS)) else [])
        acq_pairs = {(a.get("cid"), a.get("crime")) for a in acqs}
        suspect = next((c for c in named if c and c != lord and not je._dead(conn, c) and (c, crime) not in acq_pairs), "")
        if not suspect:
            if acqs: continue
            dead_s = next((c for c in named if c and c != lord and je._dead(conn, c)), "")
            done += _close("culprit_dead" if dead_s else "no_fault", "no suspect found", dead_s); continue
        if officer != lord:
            op = je._one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
                         {"a": officer, "b": suspect})
            if (officer == suspect or deeds._kin(conn, officer, suspect) or (op and int(op[0] or 0) >= 40)) \
                    and je.h01(f"ai_inq_bend|{kid}|{officer}") < 0.65:
                done += _close("no_fault", "the inquiry found nothing"); continue
        has_alibi = any(isinstance(e, dict) and e.get("by") == suspect for e in (det.get("cover") or ()))
        intr = max(0, min(20, int(om._skill(conn, officer, "intrigue") or 8)))
        p = max(0.10, min(0.92, 0.25 + 0.30 * min(2, len(eye)) + (0.15 if item_owner == suspect else 0.0)
                          + (0.10 if len(believers) >= 2 else 0.0) + intr / 100.0 - (0.20 if has_alibi else 0.0)))
        if jm.spec_or_none(crime) and je.h01(f"ai_inq_charge|{kid}|{officer}") < p:
            accuser = accuser0 if (accuser0 and accuser0 != suspect) else (eye[0] if eye else lord)
            if accuser == lord and eye:
                deeds.learn(conn, lord, did, "told", minute, source=eye[0], feel=False, queue=False)
            res = je.charge_from_inquiry(conn, kid, suspect, crime, accuser_cid=accuser, bound_by=lord)
            if not res.get("ok"):
                _close("no_fault", res.get("reason") or "could not charge")
        else:
            _close("no_fault", "insufficient proof")
        done += 1
    return done
