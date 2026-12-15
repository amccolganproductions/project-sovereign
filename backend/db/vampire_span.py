"""Span & off-bubble vampire autonomy and Week-1 blood-madness (OI-4858).
Deterministic (crc32), zero LLM, Kuzu-safe (no EXISTS{}, ORDER BY on every LIMIT 1,
DDL guarded against open txns, persisted in GameState.vampire_span_state)."""
from datetime import date as _date
import json, zlib
from db import (ages, crime_actions, drama_engine, dungeon, handshake, journey_runtime,
                keys as K, location_chain, needs, noble_travel, post_engine, roster,
                schedule_model, vampire, vampire_balance, verb_law, word)
from db.household_generator import role_key_of

CATCHUP_MAX_DAYS, CLAMOUR_COOLDOWN_DAYS, PENDING_WAKES_CAP = 14, 2, 32
HOUSE_ARREST_PREY_ROLES = frozenset({
    "guard", "guard_sergeant", "chambermaid", "hall_servant", "handmaid",
    "page", "steward", "chamberlain", "butler", "laundress",
})
_FEED_CRUEL = frozenset({"Callous", "Cruel", "Sadistic"})
_FEED_GENTLE = frozenset({"Compassionate", "Kind"})
_BEARER_ROLES = frozenset({"guard_sergeant", "guard", "gaoler", "chamberlain", "butler"})
_WATCH_ROLES = frozenset({"guard", "guard_sergeant", "porter", "gaoler"})

def _h(key): return zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF
def _h01(key): return (_h(key) % 100_000) / 100_000.0
def _night_min(cid, d, *, sleeper=False, lo_min=0, hi_min=None):
    b = (int(d) - 1) * 1440
    start = max(b + (22 * 60 if sleeper else 19 * 60), int(lo_min or 0))
    base_hi = int(d) * 1440 + 5 * 60
    end = base_hi if hi_min is None else min(base_hi, int(hi_min))
    if end <= start: return None
    return start + _h(f"{'vspan_sl' if sleeper else 'vspan_t'}|{cid}|{d}") % (end - start)
def _age_on(dob, day_ord):
    if dob is None: return None
    try:
        dob = _date.fromisoformat(dob[:10]) if isinstance(dob, str) else (dob.date() if hasattr(dob, "date") else dob)
        cur = _date.fromordinal(int(day_ord))
        return cur.year - dob.year - ((cur.month, cur.day) < (dob.month, dob.day))
    except Exception: return None

def ensure_schema(conn):
    """Idempotently ensure GameState.vampire_span_state exists outside any txn."""
    if conn is None or conn.__dict__.get("_sov_ddl_vampire_span"): return
    try:
        if "vampire_span_state" not in {r[1] for r in K._rows(conn, "CALL table_info('GameState') RETURN *")}:
            try:
                import kuzu_stmt_cache as _ksc
                if _ksc.in_transaction(conn): return
            except Exception: pass
            conn.execute("ALTER TABLE GameState ADD vampire_span_state STRING DEFAULT ''")
            conn.__dict__.pop("_sov_cols", None)
        conn.__dict__["_sov_ddl_vampire_span"] = True
    except Exception as exc: print(f"[vampire_span] ensure_schema skipped: {exc}")

def _norm_state(raw):
    d = dict(raw) if isinstance(raw, dict) else dict(K._blob(raw))
    cl, pw = d.get("clamour_day"), d.get("pending_wakes")
    return {"v": 1, "last_day": int(d.get("last_day") or 0),
            "clamour_day": {str(k): int(v) for k, v in (cl.items() if isinstance(cl, dict) else ()) if k},
            "pending_wakes": [w for w in (pw if isinstance(pw, list) else ()) if isinstance(w, dict)][-PENDING_WAKES_CAP:]}
def _load_state(conn):
    ensure_schema(conn)
    try: r = K._one(conn, "MATCH (g:GameState) RETURN coalesce(g.vampire_span_state, '') ORDER BY g.id LIMIT 1"); return _norm_state(r[0] if r else "")
    except Exception as exc: print(f"[vampire_span] state load skipped: {exc}"); return _norm_state({})
def _save_state(conn, state):
    ensure_schema(conn); st = _norm_state(state)
    if st["last_day"] > 0: st["clamour_day"] = {k: v for k, v in st["clamour_day"].items() if st["last_day"] - v <= 30}
    try: conn.execute("MATCH (g:GameState) SET g.vampire_span_state = $s", {"s": json.dumps(st, separators=(",", ":"))})
    except Exception as exc: print(f"[vampire_span] state save skipped: {exc}")
def _push_wake(st, stats, *, day, cid, ref, hard, stage, text):
    st["pending_wakes"].append({"day": int(day), "cid": str(cid), "ref": str(ref), "kind": "fledgling_frenzy", "hard": bool(hard), "stage": str(stage), "text": str(text)})
    stats["wakes"] += 1
def drain_pending_wakes(conn, day_ord, *, hard=None) -> list[dict]:
    """Drain queued wakes up to `day_ord` (optional `hard` bool filter)."""
    st = _load_state(conn); pw = st.get("pending_wakes") or []
    if not pw: return []
    cut = None if day_ord is None else int(day_ord); out, keep = [], []
    for w in pw:
        (out if (cut is None or int(w.get("day") or 0) <= cut) and (hard is None or bool(w.get("hard")) == bool(hard)) else keep).append(dict(w))
    if len(keep) != len(pw): st["pending_wakes"] = keep; _save_state(conn, st)
    return out
def clear_pending_wakes(conn) -> None:
    """Clear all queued fledgling wakes (called on Span begin / finish)."""
    st = _load_state(conn)
    if st.get("pending_wakes"): st["pending_wakes"] = []; _save_state(conn, st)
def player_knows_fledgling(conn, pid, cid, sire_id, *, player_is_vamp=None) -> bool:
    """True only if player is the sire or a vampire who knows `cid` is one."""
    if not pid or not cid: return False
    if sire_id and str(sire_id) == str(pid): return True
    if player_is_vamp is None:
        r = K._one(conn, "MATCH (c:Character {id: $id}) RETURN c.hidden_traits ORDER BY c.id LIMIT 1", {"id": str(pid)})
        player_is_vamp = bool(r and vampire.is_vampire(r[0]))
    if not player_is_vamp: return False
    try: return bool(handshake.knows_vampire(conn, str(pid), str(cid)))
    except Exception: return False

def _journey_riders(conn):
    out = set()
    try:
        r = K._one(conn, "MATCH (g:GameState) RETURN coalesce(g.journeys, '') ORDER BY g.id LIMIT 1")
        for j in (json.loads(r[0]) if r and r[0] else ()):
            if isinstance(j, dict) and (j.get("char_id") or (j.get("party") or {}).get("leader")):
                out.update(str(c) for c in journey_runtime.party_cids(j) if c)
    except Exception as exc: print(f"[vampire_span] journeys read skipped: {exc}")
    return out
def _fort_of_vamp(conn, cid, is_held, rec):
    fort = str(rec.get("fort") or "") if is_held else ""
    if not fort:
        try: fort = str(post_engine.place_of_char(conn, cid) or "")
        except Exception: fort = ""
    if not fort:
        try:
            r = K._one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
            if r and r[0]: fort = str(location_chain.fort_of_location(conn, r[0]) or "")
        except Exception: pass
    return fort
def _build_fort_ctx(conn, fort_id, cache):
    if fort_id in cache: return cache[fort_id]
    by_id = {}
    for m in roster.fort_roster(conn, fort_id, include_dead=False, exclude_player=False, with_beds=True, with_casting=True, deep=True):
        mid = str(m.get("id") or "")
        if mid and mid not in by_id: by_id[mid] = m
    try: by_role, chambers = schedule_model.build_castle_pools(conn, fort_id)
    except Exception: by_role, chambers = {"__fort__": [fort_id]}, []
    real = sorted({r for k, p in by_role.items() if k != "__fort__" for r in p if r})
    fb = ((by_role.get("great_hall") or [])[:1] or chambers[:1] or real[:1] or [fort_id])[0]
    ctx = {"members": [by_id[k] for k in sorted(by_id)], "by_id": by_id, "by_role": by_role, "chambers": chambers,
           "has_rooms": bool(real), "fallback": fb, "overrides": dungeon.room_overrides(conn, fort_id)}
    cache[fort_id] = ctx; return ctx
def _synth_night_locs(conn, fort_id, ctx, t_min, d, *, pid, away, dead):
    hr, dkey = (int(t_min) % 1440) // 60, _date.fromordinal(max(1, int(t_min) // 1440)).isoformat()
    locs, slp, ov = {}, {}, ctx["overrides"]
    for m in ctx["members"]:
        mid = m["id"]
        if mid == pid or mid in dead or mid in away: continue
        slp[mid] = bool(verb_law._asleep(conn, mid, t_min))
        if mid in ov: locs[mid] = ov[mid]; continue
        rk, rm = role_key_of(list(m.get("roles") or ())), None
        if ctx["has_rooms"]:
            try: rm = schedule_model.castle_room_target(mid, rk, hr, dkey, ctx["by_role"], ctx["chambers"], m.get("bed"), overrides=ov, age=_age_on(m.get("dob"), d))
            except Exception: rm = None
        if not rm or rm == fort_id:
            rm = f"{fort_id}:watch" if (not ctx["has_rooms"] and not slp[mid] and rk in _WATCH_ROLES) else (m.get("bed") or ctx["fallback"])
        locs[mid] = rm
    locs.pop(pid, None); return locs, slp
def _filter_prey(conn, members, *, exclude, away, celled, d, t_min, allow_celled=False):
    cands = [m for m in members if m["id"] not in exclude and m["id"] not in away and not m.get("is_placeholder")
             and (allow_celled or m["id"] not in celled) and not vampire.is_vampire(m.get("hidden_traits"))
             and (_age_on(m.get("dob"), d) or -1) >= ages.ADULT_AGE]
    if not cands: return []
    unfit = vampire_balance.unfit_prey(conn, [m["id"] for m in cands], t_min)
    return [m for m in cands if m["id"] not in unfit]
def _sort_prey(pool, cid, locs, slp, d):
    pool.sort(key=lambda m: (not slp.get(m["id"], False),
                             sum(1 for o, r in locs.items() if r == locs.get(m["id"]) and o not in (cid, m["id"]) and not slp.get(o, False)),
                             _h(f"vspan_prey|{cid}|{m['id']}|{d}")))
def _pick_bearer(conn, fort_id, members, *, exclude, held, d, prefer=""):
    ok = lambda c: bool(c and c not in exclude and c not in held)
    if ok(prefer): return prefer
    stew = word.steward_of(conn, fort_id)
    if ok(stew): return stew
    fb = None
    for m in members:
        mid = m["id"]
        if not ok(mid) or m.get("is_placeholder") or ages.is_minor(_age_on(m.get("dob"), d)): continue
        if role_key_of(list(m.get("roles") or ())) in _BEARER_ROLES: return mid
        fb = fb or mid
    return fb
def _resolve_unwilling(conn, cid, tid, kind, room_id, fort_id, t_min, ev_out, base_locs, slp, d, *, dead):
    if room_id == f"{fort_id}:watch": room_id = fort_id
    synth = dict(base_locs); synth[cid] = synth[tid] = room_id; t_slp = bool(slp.get(tid, False))
    awake_other = [c for c, r in synth.items() if r == room_id and c not in (cid, tid) and not slp.get(c, False)]
    if room_id == fort_id and t_slp and not awake_other:
        bres = dict(crime_actions.bite(conn, cid, tid, kind, room_id, t_min, ev_out, willing=False, locations=synth, victim_asleep=True) or {})
        if not bres.get("ok"): return False, False, False
        vampire_balance.note_bite(conn, cid, bres, t_min)
        if bres.get("died"): dead.add(tid)
        return True, False, bool(bres.get("knowers"))
    ares = dict(crime_actions.attempt_bite(conn, cid, tid, kind, room_id, t_min, ev_out, locations=synth, victim_asleep=t_slp, salt=f"vspan|{d}") or {})
    if ares.get("ok"):
        bres = dict(ares.get("result") or {}); vampire_balance.note_bite(conn, cid, bres, t_min)
        if bres.get("died"): dead.add(tid)
        return True, False, bool(bres.get("knowers"))
    return False, bool(ares.get("escalate_fight")), bool(ares.get("identified"))
def _emit_frenzy(conn, st, *, d, v, tgt, fort_id, seat, pid, p_vamp, allow_wakes, landed, seen, members, held, stats):
    if fort_id != seat: return
    cid, cname, tid, tname, unseen = v["cid"], v["name"], tgt["id"], str(tgt.get("name") or "someone"), not seen
    bearer = _pick_bearer(conn, fort_id, members, exclude={cid, pid, tid}, held=held, d=d)
    if bearer is None and not unseen: bearer = _pick_bearer(conn, fort_id, members, exclude={cid, pid}, held=held, d=d)
    fact = ((f"{word.tok(tid)} was found pale and marked at the throat in the night." if landed else f"Someone lunged at {word.tok(tid)} in the dark during the night.") if unseen
            else (f"{word.tok(cid)} fell upon {word.tok(tid)} and bit their throat in the night." if landed else f"{word.tok(cid)} lunged wildly at {word.tok(tid)} in the night."))
    try: word.send_word(conn, facts=[fact], subjects=[tid] if unseen else [cid, tid], origin_id=fort_id, scope=word.HOUSEHOLD, kind="vampire_frenzy", bearer=bearer, room_id=None, urgent=True, at_minute=v["t_gen"])
    except Exception as exc: print(f"[vampire_span] frenzy word skipped: {exc}")
    if not allow_wakes: return
    knows = player_knows_fledgling(conn, pid, cid, v["sire"], player_is_vamp=p_vamp)
    if unseen and not knows: ref, text = tid, ("A household soul was found pale and marked at the throat in the night." if landed else "A household soul was set upon in the dark during the night.")
    elif unseen: ref, text = cid, (f"{tname} was found pale and marked at the throat in the night — {cname}'s hunger has broken loose." if landed else f"{tname} was lunged at in the dark during the night — {cname} is losing control.")
    else: ref, text = cid, (f"{cname} fell upon {tname} and bit them in the night." if landed else f"{cname} lunged wildly at {tname} in the night.")
    _push_wake(st, stats, day=d, cid=cid, ref=ref, hard=True, stage="frenzy", text=text)
def _cellmate_rows(conn, dg_p, cid, fort_id, cell_room, ctx, held, dead):
    out = []
    if not cell_room: return out
    for mcid in sorted(dg_p):
        mp = dg_p[mcid]
        if mcid == cid or mcid in dead or mcid not in held or mp.get("fort") != fort_id or mp.get("place") != "cell" or mp.get("room") != cell_room: continue
        m = ctx["by_id"].get(mcid)
        if m is None:
            r = K._one(conn, "MATCH (c:Character {id: $id}) RETURN c.id, c.name, c.roles, coalesce(c.is_placeholder, false), c.dob, c.hidden_traits, coalesce(c.is_dead, false) ORDER BY c.id LIMIT 1", {"id": mcid})
            if not r or bool(r[6]): continue
            m = {"id": r[0], "name": r[1], "roles": r[2] or [], "is_placeholder": bool(r[3]), "dob": r[4], "hidden_traits": r[5], "bed": cell_room}
        out.append(m)
    return out

def daily_pass(conn, day_ord, events=None, *, is_span=False, allow_wakes=False, skip_fort=None) -> dict:
    """Run replay-safe daily vampire Span autonomy, Week-1 frenzy & starvation pass."""
    stats = {"days": 0, "frenzy": 0, "hunts": 0, "shares": 0, "clamour": 0, "starve": 0, "wakes": 0}
    if conn is None or day_ord is None: return stats
    day_ord = int(day_ord); st = _load_state(conn); last_day = int(st.get("last_day") or 0)
    if last_day >= day_ord: return stats
    cursor = (day_ord - 1) if last_day <= 0 else max(last_day, day_ord - CATCHUP_MAX_DAYS)
    ev_out = events if isinstance(events, list) else []
    now_clock = int(drama_engine.now_abs(conn) or 0)
    prow = K._one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id, c.hidden_traits ORDER BY c.id LIMIT 1")
    pid, p_vamp = (str(prow[0]), bool(vampire.is_vampire(prow[1]))) if prow and prow[0] else ("", False)
    seat = str(word.seat_of(conn, pid) or "") if pid else ""
    if pid and not seat:
        try: seat = str(dungeon._player_seat_fort(conn, pid) or "")
        except Exception: seat = ""
    skip_s = str(skip_fort) if skip_fort else ""
    for d in range(cursor + 1, day_ord + 1):
        stats["days"] += 1
        hi_min = min(d * 1440 + 5 * 60, now_clock) if d == day_ord and now_clock >= (d - 1) * 1440 + 19 * 60 else d * 1440 + 5 * 60
        rows = K._rows(conn, "MATCH (c:Character) WHERE 'Vampire' IN coalesce(c.hidden_traits, []) AND coalesce(c.is_dead, false) = false "
                             "RETURN c.id, c.name, c.roles, c.physique, c.visible_traits, coalesce(c.need_thirst, 100), coalesce(c.need_thirst_at, 0), coalesce(c.health, 100) ORDER BY c.id")
        if not rows: continue
        riders, dg_p = _journey_riders(conn), (dungeon.load_state(conn) or {}).get("p") or {}
        held = {str(r[0]) for r in K._rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) WHERE coalesce(c.is_dead, false) = false RETURN c.id")}
        celled = {mc for mc in held if (dg_p.get(mc) or {}).get("place") == "cell"}
        fort_cache, away_cache, dead = {}, {}, set()
        def _away(fid):
            if fid not in away_cache:
                try: away_cache[fid] = set(noble_travel.away_cids(conn, at_fort=fid) or ()) | riders
                except Exception: away_cache[fid] = set(riders)
            return away_cache[fid]
        def _do_frenzy(v, tgt, troom, locs, slp, ctx):
            landed, missed, seen = _resolve_unwilling(conn, v["cid"], tgt["id"], "drain", troom, v["fort"], v["t_gen"], ev_out, locs, slp, d, dead=dead)
            if landed: v["th_at"] = v["t_gen"]
            if landed or missed:
                stats["frenzy"] += 1
                _emit_frenzy(conn, st, d=d, v=v, tgt=tgt, fort_id=v["fort"], seat=seat, pid=pid, p_vamp=p_vamp, allow_wakes=allow_wakes, landed=landed, seen=seen, members=ctx["members"], held=held, stats=stats)
        vamps = []
        for cid, name, roles, raw_phys, vis, _th, th_at, _hp in rows:
            cid = str(cid or "")
            if not cid or cid == pid or "Player" in (roles or ()): continue
            is_held = bool(dungeon.edge_of(conn, cid))
            rec = dungeon.rec_of(conn, cid, adopt=False) if is_held else {}
            place = str(rec.get("place") or "") if is_held else ""
            if is_held: held.add(cid); (celled.add(cid) if place == "cell" else None)
            fid, sheet = _fort_of_vamp(conn, cid, is_held, rec), vampire_balance.sheet_of(raw_phys)
            bm_until, t_day = sheet.get("blood_mad_until"), sheet.get(vampire.TURNED_DAY_KEY)
            mad_start = (int(bm_until) - vampire.BLOOD_MAD_DAYS * 1440) if bm_until else 0
            if t_day is not None and mad_start // 1440 != int(t_day): mad_start = 0
            lo_min = max(int(th_at or 0), mad_start)
            t_gen, t_sl = _night_min(cid, d, lo_min=lo_min, hi_min=hi_min), _night_min(cid, d, sleeper=True, lo_min=lo_min, hi_min=hi_min)
            mad = vampire_balance.is_berserk(sheet, t_gen if t_gen is not None else hi_min)
            vamps.append({"cid": cid, "name": str(name or "someone"), "traits": set(vis or ()), "th_at": int(th_at or 0),
                          "is_held": is_held, "rec": rec, "place": place, "fort": fid, "t_gen": t_gen, "t_sl": t_sl,
                          "away": cid in riders or (bool(fid) and cid in _away(fid)), "mad": mad,
                          "sire": str(sheet.get("true_sire_cid") or sheet.get("sire_cid") or "")})
        vmap = {v["cid"]: v for v in vamps}
        # Step A: Blood-Mad Fledglings
        for v in vamps:
            cid, fid, place, t_gen = v["cid"], v["fort"], v["place"], v["t_gen"]
            if t_gen is None or not v["mad"] or v["away"] or not fid or (skip_s and fid == skip_s) or (v["is_held"] and place not in ("cell", "house")): continue
            thirst = needs.thirst_level(conn, cid, t_gen)
            if thirst is None: continue
            ctx, away_f = _build_fort_ctx(conn, fid, fort_cache), _away(fid)
            if v["is_held"] and place == "cell":
                croom = str(v["rec"].get("room") or "")
                cm_raw = _cellmate_rows(conn, dg_p, cid, fid, croom, ctx, held, dead)
                mates = _filter_prey(conn, cm_raw, exclude={cid, pid} | dead, away=away_f, celled=celled, d=d, t_min=t_gen, allow_celled=True)
                if mates:
                    if _h01(f"vspan_frenzy|{cid}|{d}") < (0.55 + (0.20 if thirst <= 25 else 0.0)):
                        mates.sort(key=lambda m: _h(f"vspan_cm|{cid}|{m['id']}|{d}"))
                        _do_frenzy(v, mates[0], croom, {m["id"]: croom for m in cm_raw if m["id"] != pid}, {m["id"]: bool(verb_law._asleep(conn, m["id"], t_gen)) for m in cm_raw}, ctx)
                else:
                    sire = vmap.get(v["sire"])
                    if sire and sire["cid"] != pid and sire["fort"] == fid and not sire["away"] and sire["place"] != "cell" and not (sire["is_held"] and sire["place"] not in ("cell", "house")) and thirst < 35:
                        t_share = max(t_gen, sire["th_at"])
                        s_th = needs.thirst_level(conn, sire["cid"], t_share) if t_share < hi_min else None
                        if s_th is not None and s_th >= 60:
                            rm = croom or fid
                            if (crime_actions.bite(conn, cid, sire["cid"], "drain", rm, t_share, [], willing=True, locations={cid: rm, sire["cid"]: rm}) or {}).get("ok"):
                                stats["shares"] += 1; sire["th_at"] = v["th_at"] = t_share; thirst = needs.thirst_level(conn, cid, t_share)
                                if thirst is None: continue
                    if fid == seat:
                        last_cl = int(st["clamour_day"].get(cid) or 0)
                        if (not last_cl or d - last_cl >= CLAMOUR_COOLDOWN_DAYS) and _h01(f"vspan_cl|{cid}|{d}") < (0.20 + (0.15 if thirst <= 25 else 0.0)):
                            st["clamour_day"][cid] = d; stats["clamour"] += 1
                            gaoler = str(dungeon._gaoler_of(conn, fid) or "")
                            if gaoler and gaoler != cid and gaoler != pid:
                                try: drama_engine._bump_edge(conn, gaoler, cid, "FEAR_OF", 2)
                                except Exception as exc: print(f"[vampire_span] gaoler fear bump skipped: {exc}")
                            bearer = _pick_bearer(conn, fid, ctx["members"], exclude={cid, pid}, held=held, d=d, prefer=gaoler)
                            try: word.send_word(conn, facts=[f"{word.tok(cid)} threw themselves against the cell bars through the night, raving and clawing at the iron."], subjects=[cid], origin_id=fid, scope=word.HOUSEHOLD, kind="vampire_frenzy", bearer=bearer, room_id=None, at_minute=t_gen)
                            except Exception as exc: print(f"[vampire_span] clamour word skipped: {exc}")
                        if allow_wakes and thirst <= needs.THIRST_FORCE and player_knows_fledgling(conn, pid, cid, v["sire"], player_is_vamp=p_vamp):
                            stage = "empty" if thirst == 0 else "force"
                            _push_wake(st, stats, day=d, cid=cid, ref=cid, hard=False, stage=stage, text=(f"{v['name']} is starving for blood in the cells below and losing all hold on reason." if stage == "empty" else f"{v['name']} is growing desperate for blood in the cells below."))
                continue
            locs, slp = _synth_night_locs(conn, fid, ctx, t_gen, d, pid=pid, away=away_f, dead=dead)
            pool = _filter_prey(conn, ctx["members"], exclude={cid, pid} | dead, away=away_f, celled=celled, d=d, t_min=t_gen)
            if v["is_held"] and place == "house":
                pool = [m for m in pool if role_key_of(list(m.get("roles") or ())) in HOUSE_ARREST_PREY_ROLES]
                p = 0.35 + (0.15 if thirst <= 35 else 0.0)
            else:
                p = 0.55 + (0.20 if thirst <= 35 else 0.0)
                if not pool:
                    if fid == seat and allow_wakes and thirst <= 25:
                        knows = player_knows_fledgling(conn, pid, cid, v["sire"], player_is_vamp=p_vamp)
                        _push_wake(st, stats, day=d, cid=cid, ref=cid if knows else "", hard=True, stage="frenzy", text=(f"{v['name']} is prowling the empty hall in a blood-mad frenzy." if knows else "Wild raving echoed through the empty halls in the night."))
                    continue
            if not pool or _h01(f"vspan_frenzy|{cid}|{d}") >= p: continue
            _sort_prey(pool, cid, locs, slp, d); _do_frenzy(v, pool[0], locs.get(pool[0]["id"]) or ctx["fallback"], locs, slp, ctx)
        # Step B: Settled NPC Vampire Autonomy (#28)
        for v in vamps:
            cid, fid = v["cid"], v["fort"]
            if v["t_sl"] is None or v["mad"] or v["is_held"] or v["away"] or not fid or (skip_s and fid == skip_s) or (fid != seat and v["th_at"] <= 0): continue
            t_sl = max(v["t_sl"], v["th_at"])
            if t_sl >= hi_min: continue
            thirst = needs.thirst_level(conn, cid, t_sl)
            if thirst is None: continue
            heat = vampire_balance.heat_active(conn, cid, fid, t_sl)
            if thirst > (25 if heat else 40): continue
            ctx, away_f = _build_fort_ctx(conn, fid, fort_cache), _away(fid)
            locs, slp = _synth_night_locs(conn, fid, ctx, t_sl, d, pid=pid, away=away_f, dead=dead)
            all_prey = _filter_prey(conn, ctx["members"], exclude={cid, pid} | dead, away=away_f, celled=celled, d=d, t_min=t_sl)
            if v["traits"] & _FEED_GENTLE and all_prey:
                wp = next((m for m in sorted(all_prey, key=lambda m: _h(f"vspan_wp|{cid}|{m['id']}|{d}")) if vampire_balance.willing_partner(conn, cid, m["id"])), None)
                if wp is not None:
                    wrm = locs.get(wp["id"]) or ctx["fallback"]
                    wrm = fid if wrm == f"{fid}:watch" else wrm
                    wlocs = dict(locs); wlocs[cid] = wlocs[wp["id"]] = wrm
                    wres = crime_actions.bite(conn, cid, wp["id"], "drain", wrm, t_sl, ev_out, willing=True, locations=wlocs)
                    if (wres or {}).get("ok"): vampire_balance.note_bite(conn, cid, wres, t_sl); v["th_at"] = t_sl; stats["hunts"] += 1; continue
            if not all_prey:
                if fid != seat and not v["is_held"]: needs.feed(conn, cid, 70, t_sl, kind="drain"); v["th_at"] = t_sl; stats["hunts"] += 1
                continue
            cands = [m for m in all_prey if slp.get(m["id"], False)] if heat else list(all_prey)
            if not cands: continue
            _sort_prey(cands, cid, locs, slp, d); tid = cands[0]["id"]
            reg = vampire_balance.target_regard(conn, cid, tid)
            kind = ("kill" if (thirst < 10 or bool(v["traits"] & _FEED_CRUEL) or bool(reg.get("rival")) or int(reg.get("opinion", 0)) <= vampire_balance.KILL_DISLIKE_OPINION)
                    else ("turn" if (tid != pid and vampire_balance.can_turn_target(reg, biter_traits=v["traits"], berserk=False) is None and _h01(f"vspan_turn|{cid}|{tid}|{d}") < 0.05) else "drain"))
            kind = vampire_balance.guard_kind(conn, cid, fid, kind, t_sl, target_cid=tid, biter_traits=v["traits"])
            landed, _, _ = _resolve_unwilling(conn, cid, tid, kind, locs.get(tid) or ctx["fallback"], fid, t_sl, ev_out, locs, slp, d, dead=dead)
            if landed: v["th_at"] = t_sl; stats["hunts"] += 1
        # Step C: Span Starvation HP Toll
        if is_span:
            for v in vamps:
                cid = v["cid"]
                if cid in dead: continue
                chk = K._one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false), coalesce(c.need_thirst_at, 0) ORDER BY c.id LIMIT 1", {"id": cid})
                if not chk or bool(chk[0]) or int(chk[1] or 0) <= 0: continue
                t_chk = min(hi_min, max(x for x in (v["t_gen"], v["t_sl"], v["th_at"], (d - 1) * 1440 + 19 * 60) if x))
                if needs.thirst_level(conn, cid, t_chk) == 0:
                    needs._health_drop(conn, cid, needs.THIRST_STARVE_HEALTH, now_min=t_chk, fatal_cause="starved of blood"); stats["starve"] += 1
    st["last_day"] = day_ord; _save_state(conn, st)
    return stats
