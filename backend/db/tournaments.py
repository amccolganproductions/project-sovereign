"""Playable Tournaments Engine (OI-2615, OI-4677): lists venue, archery, joust, melee, favours, wagers & parity."""
from __future__ import annotations
import datetime, json, math, zlib
from db import case_trail, challenge as CH, conditions, death_engine, diplomacy as DP, feasts, fight as FIGHT
from db import guests as G, herald, jealousy_heat as JH, life_deeds, plots as PLOTS, purse as P, skills, stables, war_engine as WE, war_field as WF
TIERS = {"local": {"prize_d": 240, "fee_d": 120, "slots": 4, "title": "Local Tourney"},
         "grand": {"prize_d": 720, "fee_d": 360, "slots": 8, "title": "Grand Tournament"},
         "royal": {"prize_d": 1800, "fee_d": 960, "slots": 8, "title": "Royal Tournament"}}
TIER_ORDER, HORSE_BONUS, FAVOUR_BONUS = ("local", "grand", "royal"), {"destrier": 10, "courser": 6, "palfrey": 3, "rouncy": 1}, 6
_LETHAL_AIMS, _LETHAL_KINDS = frozenset({"kill", "murder", "assassinate"}), frozenset({"murder", "assassination", "poison_plot", "feud"})
_DIPLO_REG, h01, _one, _rows = False, CH.h01, G._one, G._rows
_alive, _pid, _name = (lambda c, cid: bool(cid and c is not None and not G._is_dead_or_missing(c, str(cid)))), (lambda c: str(feasts._player_id(c) or "")), (lambda c, cid: G._char_name(c, str(cid)) if cid else "")
def _gaoled(c, cid):
    try:
        r = _one(c, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gaoled_until_day, 0) ORDER BY c.id LIMIT 1", {"c": str(cid)})
        return bool(r and int(r[0] or 0) > int(G._today_ord(c)))
    except Exception: return False
_elig = lambda c, cid: _alive(c, cid) and not G._is_captive(c, str(cid)) and not _gaoled(c, cid)
_now_min = lambda c, d=None: (int(d) if d is not None else int(G._today_ord(c))) * 1440 + int(G._time_min(c))
_ek, _ebal = (lambda tid: f"tourney_{tid}"), (lambda c, tid: int(P.balance(c, (P.BOX, f"tourney_{tid}"))))
_martial = lambda c, cid: int(skills.skill_of(c, cid, "martial") or 8)
_horse = lambda c, cid, d: max((HORSE_BONUS.get(str(m.get("breed") or "").lower(), 0) for m in (stables.available_mounts(c, cid, today_ord=int(d)) or ())), default=0)
_loc_of = lambda c, cid: str((r[0] if (r := _one(c, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})) else "") or "")
_save, _set_ev = (lambda c, st: c.execute("MATCH (g:GameState) SET g.tourney_state = $s", {"s": json.dumps(st)})), (lambda c, eid, state: c.execute("MATCH (e:EventNode {id: $id}) SET e.state = $s", {"id": eid, "s": state}))
_err, lists_struct_id, lists_room_id = (lambda r, **kw: {"ok": False, "reason": r, **kw}), (lambda f: f"loc_tourney_{f}"), (lambda f: f"loc_tourney_{f}_lists")
def _ensure_fight_hook() -> None: FIGHT.add_end_hook(on_melee_ended)
def ensure_schema(conn) -> None:
    global _DIPLO_REG
    _ensure_fight_hook()
    if not _DIPLO_REG:
        DP.register_kind("tourney_invite", narrate=lambda c, i: f"{(i.get('payload') or {}).get('host_name', 'A lord')} proclaims {(i.get('payload') or {}).get('title', 'a tournament')} at {(i.get('payload') or {}).get('fort_name', 'their seat')} and bids you to the lists.", answers=("accept", "decline"), on_answer=lambda c, i, a, d: (answer_invite(c, i.get("to_cid") or "", (i.get("payload") or {}).get("tourney_id") or "", a == "accept"), [])[1])
        _DIPLO_REG = True
    if conn is not None and not conn.__dict__.get("_sov_ddl_tournaments"):
        try: conn.execute("ALTER TABLE GameState ADD tourney_state STRING DEFAULT ''")
        except Exception: pass
        conn.__dict__["_sov_ddl_tournaments"] = True
configure = ensure_schema
def _load(conn) -> dict:
    ensure_schema(conn)
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.tourney_state, '')")
    try: st = json.loads(str(row[0] or "")) if (row and str(row[0] or "").strip()) else {}
    except Exception: st = {}
    return st if (isinstance(st, dict) and isinstance(st.setdefault("tourneys", {}), dict)) else {"tourneys": {}}
def _at_war(conn, host_cid: str) -> bool:
    held = {r[0] for r in _rows(conn, "MATCH (:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"c": host_cid})}
    return bool(held) and any(held & ({w.get("attacker_title"), w.get("defender_title")} | set((WE._det(w.get("detail")).get("allies") or {}).get("attacker") or ()) | set((WE._det(w.get("detail")).get("allies") or {}).get("defender") or ())) for w in WE.active_wars(conn))
def _ensure_escrow(conn, tid: str) -> str:
    ek, bid = _ek(tid), f"box_{_ek(tid)}"
    if not _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": bid}):
        conn.execute("CREATE (i:ItemNode {id: $id, name: 'Tournament Prize Chest', value: 0, bonus: 'strongbox', blob: $b})", {"id": bid, "b": json.dumps({"kind": "strongbox", "owner": ek, "coin": 0, "unsellable": True, "tourney_escrow": True})})
    return ek
def _safe_ep(conn, cid: str):
    if _alive(conn, cid): return (P.CHAR, cid)
    try:
        from db import justice_engine as je
        kin = je.eldest_kin(conn, cid) if cid else None
        return (P.CHAR, kin) if (kin and _alive(conn, kin)) else None
    except Exception: return None
def _refund_escrow(conn, rec: dict, day_ord: int) -> int:
    ek, moved = _ek(rec["id"]), 0
    for w in (w for w in (rec.get("wagers") or []) if not w.get("settled")):
        for s in ("bettor", "opponent"):
            if int(w.get("stake_d") or 0) > 0 and (dst := _safe_ep(conn, w.get(s) or "")):
                moved += P.transfer(conn, (P.BOX, ek), dst, int(w["stake_d"]), "tournament wager refund", partial=True, key=f"trw_ref|{rec['id']}|{w['id']}|{s}", day_ord=day_ord)
        w["settled"], w["outcome"] = True, "refunded"
    rem = _ebal(conn, rec["id"])
    for idx, (k, ident, orig) in enumerate(rec.get("funding") or []):
        if rem > 0 and int(orig or 0) > 0 and (dst := ((k, ident) if k == P.TITLE else _safe_ep(conn, ident))):
            got = P.transfer(conn, (P.BOX, ek), dst, min(rem, int(orig)), "tournament prize refund", partial=True, key=f"trp_ref|{rec['id']}|{idx}", day_ord=day_ord)
            moved, rem = moved + got, rem - got
    if rem > 0 and (dst := (_safe_ep(conn, rec.get("host_cid") or "") or ((P.FOLK, rec["county_id"]) if rec.get("county_id") else None))):
        moved += P.transfer(conn, (P.BOX, ek), dst, rem, "tournament prize refund", partial=True, key=f"trp_ref_t|{rec['id']}", day_ord=day_ord)
    return moved
def _mk_loc(conn, lid: str, name: str, ltype: str, cx: float, cy: float, w: float, h: float, poly: str, blob: dict, parent: str = "") -> None:
    conn.execute("CREATE (n:LocationNode {id: $id, name: $n, type: $t, x: 0.0, y: 0.0, elevation: 0.0, local_x: $cx, local_y: $cy, width: $w, height: $h, z_level: 0, polygon: $p, blob: $b, footprint: '', visual_buildings: '', visual_roads: ''})", {"id": lid, "n": name, "t": ltype, "cx": cx, "cy": cy, "w": w, "h": h, "p": poly, "b": json.dumps(blob)})
    if parent and _one(conn, "MATCH (p:LocationNode {id: $p}) RETURN p.id", {"p": parent}):
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})
def ensure_lists_ground(conn, rec: dict) -> tuple[str, str]:
    fid, cid = str(rec.get("fort_id") or ""), str(rec.get("county_id") or "")
    sid, rid = lists_struct_id(fid), lists_room_id(fid)
    bg = WF.select_battleground(conn, {"id": "", "detail": "{}", "goal_title": ""}, county_id=cid) if cid else None
    sblob = {"tourney_lists": True, "tourney_id": rec["id"], "fort_id": fid, "terrain": str((bg or {}).get("terrain") or "meadow"), "heraldry": {"host_cid": rec["host_cid"], "host_name": rec["host_name"], "tier": rec["tier"], "title": rec["title"]}}
    if _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": sid}):
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": sid, "b": json.dumps(sblob)}); return sid, rid
    cx, cy, w, h = 50.0, 50.0, 42.0, 26.0
    poly = json.dumps([[[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2], [cx + w / 2, cy + h / 2], [cx - w / 2, cy + h / 2], [cx - w / 2, cy - h / 2]]])
    _mk_loc(conn, sid, f"The Lists at {G._place_name(conn, fid)}", "Structure", cx, cy, w, h, "[]", sblob, cid or fid)
    _mk_loc(conn, rid, "The Tilt-Lists", "Room", cx, cy, 0.0, 0.0, poly, {"style": {"kind": "courtyard", "floor": "grass", "wall": "timber", "tourney_lists": True}, "room_role": "tourney_lists", "privacy": 0}, sid)
    for idx, (an, ax, ay) in enumerate((("Lists Barrier", cx, cy), ("Royal Pavilion", cx, cy - 10.0), ("Pavilion", cx - 14.0, cy + 8.0), ("Pavilion", cx + 14.0, cy + 8.0), ("Archery Butts", cx + 16.0, cy - 4.0))):
        _mk_loc(conn, f"{sid}_ap_{idx}", an, "AssetPoint", ax, ay, 0.0, 0.0, "[]", {"yaw": math.pi}, rid)
    return sid, rid
def _move_loc(conn, cid: str, loc_id: str, locations=None) -> None:
    if cid and loc_id:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc_id})
        if isinstance(locations, dict): locations[cid] = loc_id
def _place_cast(conn, rec: dict, locations=None) -> None:
    rid, pid, stash = rec.get("room_id") or "", _pid(conn), rec.setdefault("stash", {})
    for cid in dict.fromkeys([rec.get("host_cid", "")] + list(rec.get("entrants") or []) + list(rec.get("spectators") or [])):
        if rid and cid and cid != pid and cid not in stash and _elig(conn, cid):
            prev = _loc_of(conn, cid)
            if prev and not prev.startswith("loc_tourney_"): stash[cid] = prev
            _move_loc(conn, cid, rid, locations)
def _unstash_cast(conn, rec: dict, locations=None) -> None:
    for cid, prev in list((rec.get("stash") or {}).items()):
        if prev and _elig(conn, cid): _move_loc(conn, cid, prev, locations)
    rec["stash"], phome, pid = {}, rec.get("player_home") or "", _pid(conn)
    if phome and pid and _elig(conn, pid) and _loc_of(conn, pid).startswith("loc_tourney_"):
        _move_loc(conn, pid, phome, locations)
    rec["player_home"] = ""

def _min_lead(conn, fort_id: str, host_cid: str, guest_ids=()) -> int:
    pid = _pid(conn)
    raw_g = [str(g) for g in dict.fromkeys(guest_ids or ()) if g and str(g) != host_cid and _alive(conn, str(g))]
    npc_g = [g for g in raw_g if g != pid]
    inv_p = bool(pid and pid in raw_g and host_cid != pid and _elig(conn, pid))
    all_g = npc_g + ([pid] if inv_p else [])
    return max(1, int(G.min_lead_days(conn, fort_id, all_g) or 0)) if (fort_id and all_g) else 1

def options(conn, pid: str, guest_ids=()) -> dict:
    ensure_schema(conn); h = feasts.house_of(conn, pid)
    chest, at_w, fort, elig, today = feasts.chest_of(conn, h), _at_war(conn, pid), feasts.seat_fort(conn, h), _elig(conn, pid), int(G._today_ord(conn))
    min_lead = _min_lead(conn, fort, pid, guest_ids)
    return {"ok": bool(fort) and not at_w and elig, "min_lead_days": min_lead, "today_ord": today, "earliest_day_ord": today + min_lead, "chest_d": int(chest), "tiers": [{"tier": t, "title": TIERS[t]["title"], "prize_d": TIERS[t]["prize_d"], "fee_d": TIERS[t]["fee_d"], "coin_d": (n := TIERS[t]["prize_d"] + TIERS[t]["fee_d"]), "food_pd": 0, "slots": TIERS[t]["slots"], "ok": not (w := "unavailable" if not elig else "no_seat" if not fort else "at_war" if at_w else "short_coin" if chest < n else ""), "reason": w} for t in TIER_ORDER]}
def proclaim(conn, host_cid: str, tier: str, *, day_ord: int, guest_ids=(), prize_d=None, econ_st=None, fin_state=None, ai: bool = False) -> dict:
    ensure_schema(conn); day_i, today, pid = int(day_ord or 0), int(G._today_ord(conn)), _pid(conn)
    fail = lambda r, **kw: {**{"ok": False, "reason": r, "tourney_id": "", "event_id": "", "day_ord": day_i, "prize_d": 0, "coin_d": 0, "invited": [], "lines": []}, **kw}
    if tier not in TIERS or not _elig(conn, host_cid) or _at_war(conn, host_cid):
        return fail("bad_tier" if tier not in TIERS else ("at_war" if _at_war(conn, host_cid) else "host_unavailable"))
    h = feasts.house_of(conn, host_cid)
    if not (fort_id := feasts.seat_fort(conn, h)): return fail("no_seat")
    raw_g = [str(g) for g in dict.fromkeys(guest_ids or ()) if g and str(g) != host_cid and _alive(conn, str(g))]
    npc_g, inv_p = [g for g in raw_g if g != pid], bool(pid and pid in raw_g and host_cid != pid and _elig(conn, pid))
    min_lead = _min_lead(conn, fort_id, host_cid, raw_g)
    if day_i <= 0: day_i = today + min_lead
    if day_i - today < min_lead: return fail("lead_time", min_lead_days=min_lead)
    from db import econ as _ec
    sp, prize, own_econ = TIERS[tier], max(60, int(prize_d if prize_d is not None else TIERS[tier]["prize_d"])), (econ_st is None)
    econ_st = _ec.load(conn) if own_econ else econ_st
    seat_cty = feasts.pay_county(conn, h, feasts.seat_county(h, econ_st), econ_st)
    fee = int(sp["fee_d"]) if seat_cty else 0
    if feasts.chest_of(conn, h) < prize + fee: return fail("short_coin")
    tid, st = f"trn_{zlib.crc32(f'{host_cid}|{fort_id}|{day_i}|{tier}'.encode()) & 0xFFFFFFFF:08x}", _load(conn)
    if tid in st["tourneys"] and not st["tourneys"][tid].get("done"): return fail("already_scheduled", tourney_id=tid, event_id=st["tourneys"][tid].get("event_id", ""))
    ek, funding, esc = _ensure_escrow(conn, tid), [], 0
    for idx, ep in enumerate(h["pool"]):
        if esc < prize and (take := min(P.balance(conn, ep), prize - esc)) > 0 and (got := P.transfer(conn, ep, (P.BOX, ek), take, f"tournament prize purse ({tier})", partial=True, key=f"trp_esc|{tid}|{idx}", day_ord=today)) > 0:
            funding.append([ep[0], ep[1], got]); esc += got
    if esc < prize: _refund_escrow(conn, {"id": tid, "host_cid": host_cid, "county_id": seat_cty, "funding": funding, "wagers": []}, today); return fail("short_coin")
    paid_fee = feasts.pay_out(conn, h, fee, f"lists & pavilions ({tier} tourney)", f"tr_fee|{tid}", today, to=(P.FOLK, seat_cty), econ_st=econ_st) if (fee > 0 and seat_cty) else 0
    if own_econ and paid_fee > 0: _ec.save(conn, econ_st)
    hname, fname = _name(conn, host_cid), G._place_name(conn, fort_id)
    title, ev_id = f"{sp['title']} of {fname}", f"ev_tourney_{tid}"
    det = {"v": 1, "tourney_id": tid, "tier": tier, "title": title, "host_cid": host_cid, "host_name": hname, "fort_id": fort_id, "prize_d": esc, "invitees": raw_g, "answers": {g: "pending" for g in raw_g}, "word_at": {}}
    if not _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        conn.execute("CREATE (e:EventNode {id: $id, description: $d, type: 'tournament', fort_id: $f, room_id: $r, room_name: 'The Tilt-Lists', subject_id: $h, target_id: '', thread_id: '', template_key: 'tournament', state: 'scheduled', juiciness: 3, is_public: true, abs_minute: $at, duration_min: 480, created_date: $cd, rumor_t0: -1, detail: $det})", {"id": ev_id, "d": title[:240], "f": fort_id, "r": lists_room_id(fort_id), "h": host_cid, "at": day_i * 1440 + 540, "cd": datetime.date.fromordinal(today), "det": json.dumps(det)})
    invited = G.invite(conn, host_cid, ev_id, npc_g, day_i, today) if npc_g else []
    inv_ok = [str(r["cid"]) for r in invited if r.get("cid") and r.get("status") != "refused"]
    inv_ref = [str(r["cid"]) for r in invited if r.get("cid") and r.get("status") == "refused"]
    if inv_p:
        inst = DP.send(conn, "tourney_invite", host_cid, pid, {"tourney_id": tid, "event_id": ev_id, "title": title, "host_cid": host_cid, "host_name": hname, "fort_id": fort_id, "fort_name": fname, "day_ord": day_i, "tier": tier, "prize_d": esc}, today, immediate=(int(G.road_days(conn, pid, fort_id) or 0) == 0))
        if (inst or {}).get("letters"): DP.after_commit(conn, inst["letters"])
        invited.append({"cid": pid, "status": "invited", "reason": "letter"})
    st["tourneys"][tid] = {"id": tid, "event_id": ev_id, "tier": tier, "title": title, "host_cid": host_cid, "host_name": hname, "fort_id": fort_id, "county_id": seat_cty, "day_ord": day_i, "proclaimed_day": today, "prize_d": esc, "fee_d": paid_fee, "funding": funding, "slots": sp["slots"], "phase": "scheduled", "done": False, "crowned": False, "ai": bool(ai), "invited_npcs": inv_ok, "refused_npcs": inv_ref, "player_invited": inv_p, "player_answer": "yes" if host_cid == pid else ("pending" if inv_p else ""), "accepted": [host_cid], "entrants": [], "spectators": [], "building_id": "", "room_id": "", "stash": {}, "player_home": "", "archery": {}, "bracket": [], "round_idx": 0, "bout_idx": 0, "melee": {}, "favours": {}, "wagers": [], "challenges": [], "active_plots": {}, "thwarted_plots": [], "plot_clue": "", "champion_cid": "", "runner_up_cid": "", "deed_id": ""}
    _save(conn, st); return {"ok": True, "tourney_id": tid, "event_id": ev_id, "day_ord": day_i, "prize_d": esc, "coin_d": esc + paid_fee, "invited": invited, "reason": "", "lines": [f"{hname} proclaims the {title}, with a purse of {esc}d."]}
def answer_invite(conn, pid: str, tourney_id: str, accept: bool) -> dict:
    st = _load(conn)
    if not (rec := st["tourneys"].get(str(tourney_id or ""))) or rec.get("done") or not _elig(conn, pid): return _err("unavailable", status="refused", tourney_id=str(tourney_id or ""))
    rec["player_answer"] = (ans := "yes" if accept else "no")
    if accept and pid not in rec["accepted"]: rec["accepted"].append(pid)
    _save(conn, st)
    if row := _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": rec["event_id"]}):
        det = json.loads(row[0] or "{}"); det.setdefault("answers", {})[pid] = ans
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d", {"id": rec["event_id"], "d": json.dumps(det)})
    return {"ok": True, "status": "accepted" if accept else "declined", "tourney_id": rec["id"]}

def _refused_guests(conn, rec: dict) -> set[str]:
    out = {str(c) for c in (rec.get("refused_npcs") or []) if c}
    ev_id = str(rec.get("event_id") or "")
    if ev_id and conn is not None:
        try:
            for g in (G.load_state(conn).get("guests") or {}).values():
                if isinstance(g, dict) and str(g.get("event_id") or "") == ev_id and g.get("status") in ("refused", "cancelled") and g.get("cid"):
                    out.add(str(g["cid"]))
        except Exception:
            pass
    return out

def _collect_entrants(conn, rec: dict, *, include_pid: str = "") -> None:
    pid, slots, refused = _pid(conn), int(rec.get("slots") or 4), _refused_guests(conn, rec)
    pool = ([include_pid] if (include_pid and _elig(conn, include_pid)) else []) + [c for c in (rec.get("entrants") or []) if _elig(conn, c) and c not in refused]
    if _elig(conn, rec["host_cid"]) and (rec["host_cid"] != pid or include_pid == pid or rec.get("player_answer") == "yes"): pool.append(rec["host_cid"])
    for c in list(rec.get("accepted") or []) + list(rec.get("invited_npcs") or []) + sorted(feasts.fort_souls(conn, rec["fort_id"], exclude=(pid,))):
        if c and c != pid and c not in refused and _elig(conn, c) and not G._char_health_and_age(conn, c)[1]: pool.append(c)
    u = list(dict.fromkeys(pool))
    rec["entrants"], rec["spectators"] = u[:slots], u[slots:slots + 10]
def _scan_plots(conn, rec: dict) -> None:
    found, clue = {}, ""
    for tgt in sorted(set(rec.get("entrants") or [])):
        for p in PLOTS.plots_targeting(conn, tgt, active_only=True):
            if p.get("id") not in (rec.get("thwarted_plots") or []) and (p.get("aim") in _LETHAL_AIMS or p.get("kind") in _LETHAL_KINDS):
                found[tgt] = {"plot_id": p["id"], "leader_id": p.get("leader_id") or "", "target_id": tgt}
                clue = clue or "By the armourer's rack, someone has filed the blunted coronel off a jousting lance."; break
    rec["active_plots"] = found
    if clue and not rec.get("plot_clue"): rec["plot_clue"] = clue
def _pair_bouts(ids: list[str], preset=()) -> list[dict]:
    out = list(preset) + [{"a": ids[i], "b": ids[i + 1], "outrance": False, "winner": "", "line": ""} for i in range(0, len(ids) - 1, 2)]
    if len(ids) % 2: out.append({"a": ids[-1], "b": "", "outrance": False, "winner": ids[-1], "line": "Draws a bye."})
    return out
def _build_bracket(rec: dict) -> None:
    ent = list(rec.get("entrants") or [])
    if len(ent) < 2: rec["bracket"] = []; return
    used, pre = set(), []
    for ch in rec.get("challenges") or []:
        a, b = ch.get("challenger"), ch.get("target")
        if a in ent and b in ent and a not in used and b not in used and a != b:
            pre.append({"a": a, "b": b, "outrance": bool(ch.get("outrance")), "winner": "", "line": ""}); used.update((a, b))
    rec["bracket"], rec["round_idx"], rec["bout_idx"] = [_pair_bouts([c for c in ent if c not in used], pre)], 0, 0
def _hurt(conn, cid: str, sev: int, now_min: int, detail: str, *, lethal: bool = False, killer: str = "", cause: str = "tourney") -> bool:
    if not _alive(conn, cid): return False
    if lethal: death_engine.kill(conn, cid, cause, at_minute=int(now_min), killer_cid=killer or ""); return True
    if int(sev) >= 3 or conditions.worst_sev(conditions.conditions_of(conn, cid)) < 3:
        conditions.add(conn, cid, "wound", min(3, max(1, int(sev))), int(now_min), source="tourney", detail=detail)
    conditions.note_exertion(conn, cid, int(now_min) // 1440); return False
def _resolve_tilt(conn, rec: dict, bout: dict, ridx: int, bidx: int, p_st: str, pid: str, now_min: int) -> str:
    a, b = bout["a"], bout["b"]
    if not b: bout["winner"], bout["line"] = a, f"{_name(conn, a)} rides unopposed."; return bout["line"]
    sc = lambda c, st: CH.d100(f"tilt|{rec['id']}|{rec['day_ord']}|{ridx}|{bidx}|{c}|{st}") + _martial(conn, c) * 3 + _horse(conn, c, rec["day_ord"]) + (FAVOUR_BONUS if c in (rec.get("favours") or {}) else 0) + {"couched": 4, "helm": 8, "defensive": 2, "outrance": 10}.get(st, 0)
    sa, sb = sc(a, p_st if a == pid else "couched"), sc(b, p_st if b == pid else "couched")
    outr = bool(bout.get("outrance")) or (p_st == "outrance" and pid in (a, b))
    bout["outrance"], (w, l, margin) = outr, ((a, b, sa - sb) if sa >= sb else (b, a, sb - sa))
    for tgt, foe in ((b, a), (a, b)):
        info = (rec.get("active_plots") or {}).get(tgt)
        if info and info["plot_id"] not in (rec.get("thwarted_plots") or []):
            secret_killer = str(info.get("leader_id") or "")
            killed = _hurt(conn, tgt, 3, now_min, "a sharp lance point", lethal=(h01(f"plot_lance|{rec['id']}|{rec['day_ord']}|{info['plot_id']}") < 0.65), killer=secret_killer, cause="slain")
            PLOTS.set_state(conn, info["plot_id"], "succeeded" if killed else "failed", now_min=now_min); rec["thwarted_plots"].append(info["plot_id"])
            crowd = [c for c in dict.fromkeys([rec.get("host_cid", "")] + list(rec.get("entrants") or []) + list(rec.get("spectators") or [])) if c and _alive(conn, c)]
            amb = case_trail.record_gathering_ambush(conn, tgt, secret_killer, killed=killed, means="filed_lance", gathering_id=rec["id"], plot_id=info["plot_id"], place=rec.get("fort_id") or "", room=rec.get("room_id") or "", county=rec.get("county_id") or "", minute=now_min, present=crowd, origin="tournaments")
            if amb.get("case_id") or amb.get("deed_id"): rec.setdefault("ambush_cases", []).append(amb)
            bout["winner"], bout["line"] = foe, f"An unblunted lance pierces {_name(conn, tgt)}'s guard — {_name(conn, tgt)} {'lies dead in the sand' if killed else 'is carried bleeding from the tilt'}!"
            return bout["line"]
    if outr:
        killed = _hurt(conn, l, 3, now_min, "a sharp lance a outrance", lethal=(margin >= 20 and h01(f"outrance|{rec['id']}|{rec['day_ord']}|{ridx}|{bidx}") < 0.45), killer=w)
        bout["winner"], bout["line"] = w, f"Sharp steel meets at full gallop: {_name(conn, w)} strikes {_name(conn, l)} {'dead from the saddle' if killed else 'down with a grievous wound'}."
        return bout["line"]
    if margin >= 18 or p_st == "helm": _hurt(conn, l, 2 if margin >= 25 else 1, now_min, "a bruised rib from the tilt")
    bout["winner"], bout["line"] = w, f"{_name(conn, w)} shatters a blunted ash lance on {_name(conn, l)}'s shield and takes the pass."
    return bout["line"]
def _advance_round(rec: dict) -> bool:
    cur = rec["bracket"][rec["round_idx"]]
    wins = [b["winner"] for b in cur if b.get("winner")]
    if len(wins) <= 1:
        rec["joust_winner"] = wins[0] if wins else (rec["entrants"][0] if rec["entrants"] else "")
        losers = [b["b"] if b["winner"] == b["a"] else b["a"] for b in cur if b.get("b")]
        rec["joust_runner_up"] = losers[-1] if losers else ""; return False
    rec["bracket"].append(_pair_bouts(wins)); rec["round_idx"] += 1; rec["bout_idx"] = 0; return True
def _run_archery(conn, rec: dict, pid: str = "", act_s: str = "off") -> str:
    scores = sorted(((CH.d100(f"archery|{rec['id']}|{rec['day_ord']}|{c}|{act_s if c == pid else 'std'}") + _martial(conn, c) * 2 + (10 if (c == pid and act_s == "shoot_bold") else 6 if (c == pid and act_s == "shoot_steady") else 0), c) for c in (rec.get("entrants") or [])), key=lambda x: (-x[0], x[1]))
    aw = scores[0][1] if scores else rec["host_cid"]
    rec["archery"] = {"winner_cid": aw, "winner_name": _name(conn, aw), "scores": [{"cid": c, "score": s} for s, c in scores]}; return aw
def _melee_fallback(conn, rec: dict, a: str, b: str, tday: int) -> None:
    if a and b:
        sa, sb = CH.d100(f"melee|{rec['id']}|{tday}|{a}") + _martial(conn, a) * 3, CH.d100(f"melee|{rec['id']}|{tday}|{b}") + _martial(conn, b) * 3
        rec["melee"] = {"done": True, "winner_cid": (a if sa >= sb else b), "runner_up_cid": (b if sa >= sb else a), "ended_by": "yield"}
    else: rec["melee"] = {"done": True, "winner_cid": a, "runner_up_cid": "", "ended_by": "walkover"}

def _settle_crowning(conn, rec: dict, day_ord: int, now_min: int, events=None) -> str:
    if rec.get("crowned"): return f"{_name(conn, rec.get('champion_cid') or '')} wears the laurel."
    champ = (rec.get("melee") or {}).get("winner_cid") or rec.get("joust_winner") or (rec["entrants"][0] if rec["entrants"] else rec["host_cid"])
    runner = (rec.get("melee") or {}).get("runner_up_cid") or rec.get("joust_runner_up") or ""
    runner, arch_w = ("" if runner == champ else runner), (rec.get("archery") or {}).get("winner_cid") or ""
    rec["champion_cid"], rec["runner_up_cid"], ek, prize = champ, runner, _ek(rec["id"]), int(rec.get("prize_d") or 0)
    r_sh = int(prize * 0.25) if (runner and _alive(conn, runner)) else 0
    a_sh = int(prize * 0.15) if (arch_w and arch_w not in (champ, runner) and _alive(conn, arch_w)) else 0
    for tag, cid, amt in (("champ", champ, prize - r_sh - a_sh), ("run", runner, r_sh), ("arch", arch_w, a_sh)):
        if amt > 0 and (dst := _safe_ep(conn, cid)): P.transfer(conn, (P.BOX, ek), dst, amt, f"tournament prize ({tag})", partial=True, key=f"tr_pay|{rec['id']}|{tag}", day_ord=day_ord)
    for w in (w for w in (rec.get("wagers") or []) if not w.get("settled")):
        wc = w["bettor"] if w.get("pick") == champ else w["opponent"]
        if int(w.get("stake_d") or 0) > 0 and (dst := _safe_ep(conn, wc)): P.transfer(conn, (P.BOX, ek), dst, 2 * int(w["stake_d"]), "tournament wager", partial=True, key=f"trw_pay|{rec['id']}|{w['id']}", day_ord=day_ord)
        w["settled"], w["winner_cid"] = True, wc
    if _ebal(conn, rec["id"]) > 0: _refund_escrow(conn, rec, day_ord)
    rmap, also = ({rec["host_cid"]: "host"}, []) if rec["host_cid"] != champ else ({}, [(rec["host_cid"], "host")])
    for c in (c for c in (rec.get("entrants") or []) if c and c != champ): (rmap.__setitem__(c, "contender") if c not in rmap else also.append((c, "contender")))
    pid, knowers = _pid(conn), list(dict.fromkeys(list(rec.get("spectators") or []) + life_deeds.household(conn, rec["fort_id"])[:12]))
    rec["deed_id"] = life_deeds.mint(conn, "tournament", champ, minute=now_min, deed_id=f"deed_tourney_{rec['id']}", roles=rmap, also=also, parties=list(dict.fromkeys([champ, rec["host_cid"]] + list(rec.get("entrants") or []))), knowers=knowers, place_id=rec.get("room_id") or lists_room_id(rec["fort_id"]), fort_id=rec["fort_id"], via=life_deeds.SIGHTED_VIA, allow_player=(pid,) if pid else (), feel=True) or ""
    if (hid := herald.herald_of(conn, rec["host_cid"])) and rec["deed_id"]: herald.proclaim(conn, hid, rec["deed_id"], rec["fort_id"], now_min, require_known=False)
    _set_ev(conn, rec["event_id"], "resolved"); G.close(conn, rec["event_id"], day_ord, why="tourney_over"); rec["crowned"] = True
    line = f"{_name(conn, champ)} is crowned champion of the {rec['title']}."
    if isinstance(events, list): events.append(line)
    return line
def cancel_tourney(conn, tourney_id: str, why: str = "cancelled", day_ord: int | None = None) -> dict:
    st = _load(conn)
    if not (rec := st["tourneys"].get(str(tourney_id or ""))) or rec.get("done"): return _err("not_active", refunded_d=0)
    day_i = int(day_ord if day_ord is not None else G._today_ord(conn))
    refunded = _refund_escrow(conn, rec, day_i); _unstash_cast(conn, rec)
    rec["phase"], rec["done"], rec["cancel_why"] = "cancelled", True, str(why or "cancelled")
    _save(conn, st); _set_ev(conn, rec["event_id"], "cancelled"); G.close(conn, rec["event_id"], day_i, why=why)
    return {"ok": True, "refunded_d": refunded, "reason": why}
def _open_rec(conn, tid: str = "", cid: str = "", *, allow_crowned: bool = False):
    st = _load(conn)
    rec = st["tourneys"].get(str(tid)) if tid else next((st["tourneys"][k] for k in sorted(st["tourneys"]) if not st["tourneys"][k].get("done") and (not cid or cid in (st["tourneys"][k].get("entrants") or []) or cid in (st["tourneys"][k].get("accepted") or []) or cid == st["tourneys"][k].get("host_cid"))), None)
    return (st, rec) if (rec and not rec.get("done") and (allow_crowned or not rec.get("crowned"))) else (st, None)
def _lists_present(conn, rec: dict) -> list[str]:
    here = {c for c in ([rec.get("host_cid", "")] + list(rec.get("entrants") or []) + list(rec.get("spectators") or [])) if c and _alive(conn, c)}
    if rid := str(rec.get("room_id") or ""):
        here |= {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"r": rid}) if r and r[0]}
    return sorted(here)
def _write_favour_sight(conn, wit: str, giver_cid: str, contender_cid: str, gn: str, cn: str, rec: dict, did: str, now_m: int) -> str:
    mid = f"mem_ev_sight_tourney_favour_{rec['id']}_{giver_cid[:8]}_{contender_cid[:8]}_{wit}"
    if _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": mid}): return mid
    day_d = datetime.date.fromordinal(max(1, int(now_m) // 1440))
    conn.execute("CREATE (m:MemoryNode {id: $id, subjective_summary: $s, memory_type: 'long_term', current_date: $d, current_time: $t, importance: 7, emotional_resonance: 7, moments: '', deed_id: $did})",
                 {"id": mid, "s": f"Saw {gn} tie a silken favour to {cn}'s sleeve at the lists.".replace('"', "'"), "d": day_d, "t": int(now_m) % 1440, "did": str(did or "")})
    conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) CREATE (c)-[:HAS_MEMORY]->(m)", {"c": wit, "m": mid})
    for about in (giver_cid, contender_cid):
        conn.execute("MATCH (m:MemoryNode {id: $m}), (a:Character {id: $a}) CREATE (m)-[:ABOUT_CHARACTER]->(a)", {"m": mid, "a": about})
    if (rid := str(rec.get("room_id") or "")) and _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": rid}):
        conn.execute("MATCH (m:MemoryNode {id: $m}), (l:LocationNode {id: $l}) CREATE (m)-[:OCCURRED_AT]->(l)", {"m": mid, "l": rid})
    return mid
def bestow_favour(conn, giver_cid: str, contender_cid: str, tourney_id: str = "") -> dict:
    if not giver_cid or not contender_cid or giver_cid == contender_cid or not (_elig(conn, giver_cid) and _alive(conn, contender_cid)): return _err("invalid", narration="")
    st, rec = _open_rec(conn, tourney_id, contender_cid)
    if not rec: return _err("no_tourney", narration="")
    gn, cn, pid, now_m = _name(conn, giver_cid), _name(conn, contender_cid), _pid(conn), _now_min(conn, rec.get("day_ord"))
    present = _lists_present(conn, rec)
    did = life_deeds.mint(conn, "favour", giver_cid, minute=now_m, deed_id=f"deed_favour_{rec['id']}_{zlib.crc32(f'{giver_cid}|{contender_cid}'.encode()) & 0xFFFFFFFF:08x}",
                          roles={contender_cid: "receiver"}, parties=[giver_cid, contender_cid],
                          knowers=[c for c in present if c not in (giver_cid, contender_cid)],
                          place_id=rec.get("room_id") or lists_room_id(rec["fort_id"]), fort_id=rec["fort_id"],
                          facts=("tournament_favour", f"tourney:{rec['id']}"), via=life_deeds.SIGHTED_VIA,
                          allow_player=(pid,) if (pid and pid in present) else (), feel=True) or ""
    rec.setdefault("favours", {})[contender_cid] = {"giver_cid": giver_cid, "giver_name": gn, "deed_id": did}; _save(conn, st)
    try: from db import drama_engine as de; de._bump_edge(conn, contender_cid, giver_cid, "OPINION_OF", 5)
    except Exception: pass
    outr_made, extra_lines, ent_set, t_day = [], [], set(rec.get("entrants") or ()), max(int(G._today_ord(conn)), int(rec.get("day_ord") or 0))
    for wit in (c for c in present if c not in (giver_cid, contender_cid) and c != pid):
        bel = {b for b, _k in JH.beloveds(conn, wit)}
        if not (hit := bel & {giver_cid, contender_cid}): continue
        try: _write_favour_sight(conn, wit, giver_cid, contender_cid, gn, cn, rec, did, now_m)
        except Exception as exc: print(f"[tourney] favour sight skipped for {wit}: {exc}")
        rh = JH.rival_heats(conn, wit, beloved_ids=sorted(hit), today=t_day)
        JH.sync_rivals(conn, wit, beloved_ids=sorted(hit), today=t_day, is_player=False)
        for rival in sorted(r for r, hv in rh.items() if hv >= JH.RIVAL_HEAT and r in (giver_cid, contender_cid) and r not in bel):
            if wit in ent_set and rival in ent_set and _elig(conn, wit) and _elig(conn, rival) and not any(ch.get("challenger") == wit and ch.get("target") == rival and ch.get("outrance") for ch in (_load(conn)["tourneys"].get(rec["id"], {}).get("challenges") or [])):
                cr = challenge_tilt(conn, wit, rival, rec["id"], outrance=True)
                if cr.get("ok"): outr_made.append({"challenger": wit, "target": rival, "heat": rh[rival]}); extra_lines.append(cr["narration"])
    fresh_rec = _load(conn)["tourneys"].get(rec["id"]) or rec
    narr = " ".join([f"{gn} ties a silken favour to {cn}'s sleeve."] + extra_lines)
    return {"ok": True, "deed_id": did, "outrance_challenges": outr_made, "folio": _folio(conn, fresh_rec, pid), "narration": narr}
def place_wager(conn, bettor_cid: str, opponent_cid: str, pick_cid: str, stake_d: int, tourney_id: str = "") -> dict:
    stake = int(stake_d or 0)
    if stake <= 0 or not bettor_cid or not opponent_cid or bettor_cid == opponent_cid or not (_elig(conn, bettor_cid) and _elig(conn, opponent_cid)): return _err("invalid", narration="")
    st, rec = _open_rec(conn, tourney_id, pick_cid)
    if not rec: return _err("no_tourney", narration="")
    pid = _pid(conn)
    bet_bal, opp_bal = int(P.balance(conn, (P.CHAR, bettor_cid))), int(P.balance(conn, (P.CHAR, opponent_cid)))
    if bet_bal < stake:
        msg = f"Your purse cannot cover a {stake}d wager." if bettor_cid == pid else f"{_name(conn, bettor_cid)} cannot cover a {stake}d wager."
        return _err("short_coin", short_party="bettor", narration=msg)
    if opp_bal < stake:
        return _err("opponent_short_coin", short_party="opponent", narration=f"{_name(conn, opponent_cid)} cannot cover a {stake}d wager.")
    ek, wid, today = _ensure_escrow(conn, rec["id"]), f"w_{len(rec.get('wagers') or []) + 1}", int(G._today_ord(conn))
    m1 = P.transfer(conn, (P.CHAR, bettor_cid), (P.BOX, ek), stake, "tournament wager", key=f"trw_in|{rec['id']}|{wid}|a", day_ord=today)
    m2 = P.transfer(conn, (P.CHAR, opponent_cid), (P.BOX, ek), stake, "tournament wager", key=f"trw_in|{rec['id']}|{wid}|b", day_ord=today) if m1 >= stake else 0
    if m1 < stake or m2 < stake:
        if m1 > 0: P.transfer(conn, (P.BOX, ek), (P.CHAR, bettor_cid), m1, "tournament wager refund", key=f"trw_rb|{rec['id']}|{wid}", day_ord=today)
        if m1 < stake:
            msg = f"Your purse cannot cover a {stake}d wager." if bettor_cid == pid else f"{_name(conn, bettor_cid)} cannot cover a {stake}d wager."
            return _err("short_coin", short_party="bettor", narration=msg)
        return _err("opponent_short_coin", short_party="opponent", narration=f"{_name(conn, opponent_cid)} cannot cover a {stake}d wager.")
    rec.setdefault("wagers", []).append({"id": wid, "bettor": bettor_cid, "opponent": opponent_cid, "pick": pick_cid, "stake_d": stake, "settled": False}); _save(conn, st)
    return {"ok": True, "wager_id": wid, "folio": _folio(conn, rec, pid), "narration": f"Silver is laid in the lists' chest: {stake}d apiece on {_name(conn, pick_cid)}."}
def challenge_tilt(conn, challenger_cid: str, target_cid: str, tourney_id: str = "", *, outrance: bool = False) -> dict:
    if not challenger_cid or not target_cid or challenger_cid == target_cid or not (_elig(conn, challenger_cid) and _elig(conn, target_cid)): return _err("invalid", outrance=bool(outrance), narration="")
    st, rec = _open_rec(conn, tourney_id, challenger_cid)
    if not rec: return _err("no_tourney", outrance=bool(outrance), narration="")
    rec.setdefault("challenges", []).append({"challenger": challenger_cid, "target": target_cid, "outrance": bool(outrance)})
    for c in (challenger_cid, target_cid):
        if c not in rec["entrants"]: rec["entrants"].append(c)
    for b in (b for rnd in (rec.get("bracket") or []) for b in rnd if not b.get("winner") and {b.get("a"), b.get("b")} == {challenger_cid, target_cid}): b["outrance"] = bool(b.get("outrance")) or bool(outrance)
    _save(conn, st)
    return {"ok": True, "outrance": bool(outrance), "folio": _folio(conn, rec, _pid(conn)), "narration": f"{_name(conn, challenger_cid)} challenges {_name(conn, target_cid)} {'with sharp lances a outrance' if outrance else 'at the tilt'}."}
def warn_accident(conn, speaker_cid: str, target_cid: str, gathering_id: str = "") -> dict:
    if not speaker_cid or not target_cid or not _elig(conn, speaker_cid): return _err("invalid", thwarted=False, narration="")
    st, rec = _open_rec(conn, gathering_id, target_cid, allow_crowned=True)
    if not rec: return _err("no_tourney", thwarted=False, narration="")
    _scan_plots(conn, rec); info = (rec.get("active_plots") or {}).get(target_cid)
    if not info or info["plot_id"] in (rec.get("thwarted_plots") or []): return {"ok": True, "thwarted": False, "narration": f"{_name(conn, speaker_cid)} bids {_name(conn, target_cid)} check their harness."}
    pid_plot = info["plot_id"]; rec.setdefault("thwarted_plots", []).append(pid_plot); rec["active_plots"].pop(target_cid, None); _save(conn, st)
    PLOTS.set_state(conn, pid_plot, "exposed", now_min=_now_min(conn))
    return {"ok": True, "thwarted": True, "plot_id": pid_plot, "narration": f"Forewarned by {_name(conn, speaker_cid)}, the marshals seize the filed lance before the tilt."}

def _at_tourney_place(conn, cid: str, rec: dict, room_id: str = "") -> bool:
    loc = str(room_id or (_loc_of(conn, cid) if cid else "") or "")
    if not loc: return False
    if loc in (rec.get("room_id"), rec.get("building_id"), rec.get("fort_id")): return True
    rf = G._normalize_fort(conn, loc) or ""
    return bool(rf and rf == rec.get("fort_id"))
def _folio(conn, rec: dict, pid: str) -> dict:
    ent, ph, fav_map = bool(pid and pid in (rec.get("entrants") or [])), str(rec.get("phase") or "scheduled"), (rec.get("favours") or {})
    elim = {b["b"] if b.get("winner") == b.get("a") else b.get("a") for rnd in (rec.get("bracket") or []) for b in rnd if b.get("winner") and b.get("b")}
    entrants = [{"cid": c, "name": _name(conn, c), "favour": fav_map.get(c), "favour_from": (fav_map.get(c) or {}).get("giver_cid") or "", "favour_from_name": (fav_map.get(c) or {}).get("giver_name") or "", "champion": bool(rec.get("champion_cid") and c == rec["champion_cid"]), "eliminated": c in elim} for c in (rec.get("entrants") or [])]
    bracket = [[{"a": b.get("a", ""), "b": b.get("b", ""), "a_cid": b.get("a", ""), "a_name": _name(conn, b.get("a", "")) if b.get("a") else "", "b_cid": b.get("b", ""), "b_name": _name(conn, b.get("b", "")) if b.get("b") else "", "outrance": bool(b.get("outrance")), "winner": b.get("winner", ""), "winner_cid": b.get("winner", ""), "winner_name": _name(conn, b.get("winner", "")) if b.get("winner") else "", "line": b.get("line", ""), "note": b.get("line", ""), "status": "done" if b.get("winner") else "pending"} for b in rnd] for rnd in (rec.get("bracket") or [])]
    favours = [{"contender_cid": c, "contender_name": _name(conn, c), "giver_cid": (fv or {}).get("giver_cid") or "", "giver_name": (fv or {}).get("giver_name") or ""} for c, fv in fav_map.items()]
    wagers = [{"wager_id": w.get("id", ""), "bettor_cid": w.get("bettor", ""), "bettor_name": _name(conn, w.get("bettor", "")), "opponent_cid": w.get("opponent", ""), "opponent_name": _name(conn, w.get("opponent", "")), "pick_cid": w.get("pick", ""), "pick_name": _name(conn, w.get("pick", "")), "stake_d": int(w.get("stake_d") or 0), "settled": bool(w.get("settled")), "status": str(w.get("outcome") or ("settled" if w.get("settled") else "open"))} for w in (rec.get("wagers") or [])]
    ra = rec.get("archery") or {}
    archery = {"status": "done" if ra.get("winner_cid") else ("live" if ph == "archery" else "scheduled"), "winner_cid": ra.get("winner_cid") or "", "winner_name": ra.get("winner_name") or "", "scores": [{"cid": s.get("cid", ""), "name": _name(conn, s.get("cid", "")), "score": int(s.get("score") or 0)} for s in (ra.get("scores") or [])]}
    rm, cf = (rec.get("melee") or {}), FIGHT.current(conn)
    act_f = bool(cf and not cf.get("ended") and (cf.get("meta") or {}).get("tourney_id") == rec["id"])
    mw = rm.get("winner_cid") or ""
    melee = {"done": bool(rm.get("done")), "status": "done" if rm.get("done") else ("live" if (act_f or ph == "melee") else "pending"), "winner_cid": mw, "winner_name": _name(conn, mw) if mw else "", "runner_up_cid": rm.get("runner_up_cid") or "", "ended_by": rm.get("ended_by") or "", "active_fight": act_f}
    cap_f = bool(pid and (G._is_captive(conn, pid) or _gaoled(conn, pid)))
    return {"tourney_id": rec["id"], "title": rec["title"], "host_cid": rec["host_cid"], "host_name": rec["host_name"], "fort_id": rec["fort_id"], "tier": rec["tier"], "phase": ph, "day_ord": rec["day_ord"], "prize_d": rec["prize_d"], "entrants": entrants, "bracket": bracket, "archery": archery, "melee": melee, "favours": favours, "wagers": wagers, "entered": ent, "can_enter": bool(pid and not ent and ph in ("scheduled", "opening_pavilion") and _elig(conn, pid)), "invite_pending": bool(pid and rec.get("player_invited") and rec.get("player_answer") == "pending"), "captive": cap_f, "building_id": rec.get("building_id") or lists_struct_id(rec["fort_id"]), "champion_cid": rec.get("champion_cid") or "", "champion_name": _name(conn, rec["champion_cid"]) if rec.get("champion_cid") else "", "runner_up_cid": rec.get("runner_up_cid") or ""}
def _scene_for(conn, rec: dict, pid: str, extra=()) -> dict:
    ph, narr, chips, ent = rec.get("phase") or "opening_pavilion", [x for x in (extra or ()) if x], [], pid in (rec.get("entrants") or [])
    if ph == "opening_pavilion":
        narr = narr or [f"Banners snap above the {rec['title']}. Horses stamp along the rail while marshals call the roll."]
        if rec.get("plot_clue"): narr.append(rec["plot_clue"])
        chips = ([{"id": "enter_lists", "label": "Enter the lists"}] if (not ent and _elig(conn, pid)) else []) + [{"id": "begin_archery", "label": "Sound the horns for the archery"}]
    elif ph == "joust_rounds":
        ridx, bidx = int(rec.get("round_idx") or 0), int(rec.get("bout_idx") or 0)
        bout = rec["bracket"][ridx][bidx] if (ridx < len(rec.get("bracket") or []) and bidx < len(rec["bracket"][ridx])) else None
        if bout and pid in (bout["a"], bout["b"]):
            narr.append(f"At the far end of the tilt sits {_name(conn, bout['b'] if bout['a'] == pid else bout['a'])}, lance upright.")
            chips = [{"id": "tilt_couched", "label": "Aim for the shield"}, {"id": "tilt_helm", "label": "Aim high for the helm"}, {"id": "tilt_defensive", "label": "Hold the saddle"}, {"id": "tilt_outrance", "label": "Demand sharp lances (a outrance — lethal)"}] + ([{"id": "inspect_lances", "label": "Inspect the lances"}] if pid in (rec.get("active_plots") or {}) else [])
        else: chips = [{"id": "run_joust_round", "label": "Watch the passes"}]
    elif cfg := {"archery": ("The butts stand down the meadow; bowmen string yew staves.", [{"id": "shoot_steady", "label": "Draw steady"}, {"id": "shoot_bold", "label": "Loose swift"}] if ent else [{"id": "watch_archery", "label": "Watch the shooting"}]), "melee": ("The marshals clear the sand for the foot melee with blunted steel.", [{"id": "begin_melee", "label": "Step into the melee" if ent else "Watch the melee"}]), "crowning": (f"The herald calls {_name(conn, rec.get('champion_cid') or '')} before the stands.", [{"id": "to_aftermath", "label": "Walk the lists"}]), "aftermath": ("Grooms water the horses while wagers change hands by the pavilions.", [{"id": "leave_lists", "label": "Leave the lists"}])}.get(ph):
        narr, chips = narr or [cfg[0]], cfg[1]
    return {"phase": ph, "title": rec["title"], "narration": narr or ["The lists are quiet."], "chips": chips, "done": ph in ("done", "cancelled")}

def state_for_player(conn, pid: str) -> dict:
    st, today = _load(conn), int(G._today_ord(conn))
    empty = {"active": False, "live": False, "kind": "tournament", "tourney_id": "", "fort_id": "", "building_id": "", "room_id": "", "title": "", "banner_line": "", "chip": None, "chip_label": "", "phase": "none", "scene": None, "folio": None}
    if not pid or not _alive(conn, pid): return empty
    live = [st["tourneys"][k] for k in sorted(st["tourneys"]) if not st["tourneys"][k].get("done") and st["tourneys"][k].get("phase") not in ("scheduled", "done", "cancelled") and (pid == st["tourneys"][k].get("host_cid") or pid in (st["tourneys"][k].get("entrants") or []) or _at_tourney_place(conn, pid, st["tourneys"][k]))]
    rec = next((r for r in live if int(r.get("day_ord") or 0) == today), live[0] if live else None)
    if not rec: return empty
    if not _elig(conn, pid): return {**empty, "tourney_id": rec["id"], "fort_id": rec["fort_id"], "title": rec["title"], "phase": rec["phase"], "folio": _folio(conn, rec, pid)}
    lbl = "Step into the lists" if rec["phase"] == "opening_pavilion" else "Return to the lists"
    return {"active": True, "live": True, "kind": "tournament", "tourney_id": rec["id"], "fort_id": rec["fort_id"], "building_id": rec.get("building_id") or lists_struct_id(rec["fort_id"]), "room_id": rec.get("room_id") or lists_room_id(rec["fort_id"]), "title": rec["title"], "banner_line": f"{rec['title']} is underway at the lists.", "chip": {"id": "resume", "label": lbl}, "chip_label": lbl, "phase": rec["phase"], "scene": _scene_for(conn, rec, pid), "folio": _folio(conn, rec, pid)}
def enter_lists(conn, pid: str, tourney_id: str, *, locations=None) -> dict:
    st, today = _load(conn), int(G._today_ord(conn))
    rec = st["tourneys"].get(str(tourney_id or "")) if tourney_id else next((st["tourneys"][k] for k in sorted(st["tourneys"]) if not st["tourneys"][k].get("done") and st["tourneys"][k].get("phase") == "opening_pavilion" and (pid == st["tourneys"][k].get("host_cid") or _at_tourney_place(conn, pid, st["tourneys"][k]))), None)
    if not _elig(conn, pid) or not rec or rec.get("done") or rec.get("phase") not in ("scheduled", "opening_pavilion"): return _err("unavailable", folio=None, scene=None)
    if rec.get("phase") == "scheduled" and int(rec.get("day_ord") or 0) > today: return _err("not_open_yet", folio=_folio(conn, rec, pid), scene=None)
    rec["building_id"], rec["room_id"] = ensure_lists_ground(conn, rec)
    _collect_entrants(conn, rec, include_pid=pid); _scan_plots(conn, rec); rec["phase"] = "opening_pavilion"
    cur_p = _loc_of(conn, pid)
    if not rec.get("player_home") and cur_p and not cur_p.startswith("loc_tourney_"): rec["player_home"] = cur_p
    _move_loc(conn, pid, rec["room_id"], locations); _place_cast(conn, rec, locations); _save(conn, st)
    return {"ok": True, "building_id": rec["building_id"], "room_id": rec["room_id"], "folio": _folio(conn, rec, pid), "scene": _scene_for(conn, rec, pid)}
def _melee_summary_line(conn, rec: dict) -> str:
    rm = rec.get("melee") or {}
    w, r = str(rm.get("winner_cid") or ""), str(rm.get("runner_up_cid") or "")
    if not w: return ""
    wn, rn = _name(conn, w), (_name(conn, r) if r else "")
    ended = str(rm.get("ended_by") or "")
    if not rn or ended == "walkover": return f"{wn} holds the sand unchallenged in the foot melee."
    if ended == "death": return f"In the foot melee, {wn} cuts {rn} down in the sand."
    return f"In the foot melee, {wn} batters down {rn}'s guard with blunted steel and forces {rn} to yield."

def _leave_lists_line(conn) -> str:
    t = int(G._time_min(conn)) % 1440
    if t < 720: return "The banners come down in the morning light as the crowd disperses from the meadow."
    if t < 1020: return "The banners come down in the afternoon light as the crowd disperses from the meadow."
    if t < 1260: return "The banners come down as evening settles over the meadow."
    return "The banners come down by torchlight as the crowd disperses from the meadow."

def on_melee_ended(conn, outcome: dict, now_min: int, events_out=None, locations=None) -> None:
    meta = (outcome or {}).get("meta") or {}
    if not (tid := str(meta.get("tourney_id") or "")) or conn is None: return
    st = _load(conn)
    if not (rec := st["tourneys"].get(tid)) or rec.get("done"): return
    fs, ws = (outcome or {}).get("fighters") or {}, str((outcome or {}).get("winner_side") or "")
    a0, b0 = next((c for c, f in fs.items() if (f or {}).get("side") == "a"), ""), next((c for c, f in fs.items() if (f or {}).get("side") == "b"), "")
    win = a0 if ws == "a" else (b0 if ws == "b" else (a0 if not (fs.get(a0) or {}).get("dead") else b0))
    rec["melee"] = {"done": True, "winner_cid": win, "runner_up_cid": (b0 if win == a0 else a0), "ended_by": outcome.get("ended_by") or ""}
    if meta.get("plot_id"): PLOTS.set_state(conn, str(meta["plot_id"]), "succeeded" if any((f or {}).get("dead") for f in fs.values()) else "failed", now_min=int(now_min))
    rec["phase"] = "crowning"; _settle_crowning(conn, rec, int(rec["day_ord"]), int(now_min), events=events_out); _save(conn, st)
def act(conn, pid: str, action: str, words: str = "", *, locations=None) -> dict:
    if not _elig(conn, pid): return _err("unavailable", line="You cannot take the lists now.")
    st, rec = _open_rec(conn, cid=pid, allow_crowned=True)
    if not rec: st, rec = _open_rec(conn, allow_crowned=True)
    if not rec: return _err("no_tourney", line="No tournament is underway.")
    a_s, now_m, ph = str(action or "").strip(), _now_min(conn, rec["day_ord"]), rec.get("phase")
    resp = lambda r, lines=(), **kw: {"ok": True, "scene": _scene_for(conn, r, pid, lines), "folio": _folio(conn, r, pid), **kw}
    if a_s in ("resume", "enter_lists"): return resp(rec) if a_s == "resume" else enter_lists(conn, pid, rec["id"], locations=locations)
    if ph == "opening_pavilion" and a_s in ("begin_archery", "watch_from_stands"):
        if not rec.get("entrants"): _collect_entrants(conn, rec)
        _scan_plots(conn, rec); rec["phase"] = "archery"; _save(conn, st); return resp(rec)
    if ph == "archery" and a_s in ("shoot_steady", "shoot_bold", "watch_archery", "skip_archery"):
        aw = _run_archery(conn, rec, pid, a_s); _build_bracket(rec); rec["phase"] = "joust_rounds" if rec.get("bracket") else "melee"; _save(conn, st)
        return resp(rec, [f"{_name(conn, aw)} splits the willow wand to win the archery."])
    if ph == "joust_rounds":
        if a_s == "inspect_lances":
            wr = warn_accident(conn, pid, pid, rec["id"])
            return resp(_load(conn)["tourneys"][rec["id"]], [wr.get("narration") or "The lances are sound."])
        smap = {"tilt_couched": "couched", "tilt_helm": "helm", "tilt_defensive": "defensive", "tilt_outrance": "outrance", "run_joust_round": "couched"}
        if a_s not in smap: return _err("bad_action", line="The marshals wait for the signal.")
        lines, ridx, bidx = [], int(rec.get("round_idx") or 0), int(rec.get("bout_idx") or 0)
        rnd = rec["bracket"][ridx]
        while bidx < len(rnd):
            bout = rnd[bidx]
            if not bout.get("winner"):
                if pid in (bout["a"], bout["b"]) and a_s == "run_joust_round": break
                lines.append(_resolve_tilt(conn, rec, bout, ridx, bidx, smap[a_s], pid, now_m)); bidx += 1
                if pid in (bout["a"], bout["b"]): break
            else: bidx += 1
        rec["bout_idx"] = bidx
        if bidx >= len(rnd) and not _advance_round(rec): rec["phase"] = "melee"
        _save(conn, st); return resp(rec, lines)
    if ph == "melee" and a_s in ("begin_melee", "join_melee"):
        if (cf := FIGHT.current(conn)) and not cf.get("ended") and (cf.get("meta") or {}).get("tourney_id") == rec["id"]:
            return resp(rec, fight=FIGHT._public_state(cf, conn=conn))
        a, rid, fr = (rec.get("joust_winner") or (rec["entrants"][0] if rec["entrants"] else rec["host_cid"])), (rec.get("room_id") or lists_room_id(rec["fort_id"])), {"ok": False}
        b = rec.get("joust_runner_up") or next((c for c in rec["entrants"] if c != a and _alive(conn, c)), "")
        if b and _alive(conn, a) and _alive(conn, b):
            _move_loc(conn, a, rid, locations); _move_loc(conn, b, rid, locations)
            outr = any(ch.get("outrance") and {ch.get("challenger"), ch.get("target")} == {a, b} for ch in (rec.get("challenges") or []))
            plot_id = next((rec["active_plots"][t]["plot_id"] for t in (a, b) if t in (rec.get("active_plots") or {}) and rec["active_plots"][t]["plot_id"] not in (rec.get("thwarted_plots") or [])), "")
            _save(conn, st); aim = "kill" if (outr or plot_id) else "sport"
            fr = FIGHT.start(conn, [a], [b], kind="duel_yield", room_id=rid, now_min=now_m, aims={a: aim, b: aim}, weapons={a: "sword", b: "sword"}, locations=locations, meta={"tourney_id": rec["id"], "bout_id": f"melee_{rec['id']}", "tourney_blunted": True, "outrance": outr, "plot_id": plot_id, "plot_exposed": False})
        if not fr.get("ok"):
            _melee_fallback(conn, rec, a, b if (b and _alive(conn, b)) else "", int(rec["day_ord"]))
            ml = _melee_summary_line(conn, rec)
            rec["phase"] = "crowning"; cl = _settle_crowning(conn, rec, int(rec["day_ord"]), now_m); _save(conn, st)
            return resp(rec, [x for x in (ml, cl) if x])
        rec2 = _load(conn)["tourneys"][rec["id"]]
        if fr.get("interactive"): return resp(rec2, fight=fr["state"])
        ml = _melee_summary_line(conn, rec2)
        cl = f"{_name(conn, rec2.get('champion_cid') or '')} is crowned champion of the {rec2['title']}." if rec2.get("champion_cid") else ""
        return resp(rec2, [x for x in (ml, cl) if x])
    if ph == "crowning" and a_s == "to_aftermath":
        cl = _settle_crowning(conn, rec, int(rec["day_ord"]), now_m); rec["phase"] = "aftermath"; _save(conn, st); return resp(rec, [cl])
    if ph == "aftermath" and a_s == "leave_lists":
        _unstash_cast(conn, rec, locations); rec["phase"], rec["done"] = "done", True; _save(conn, st); return resp(rec, [_leave_lists_line(conn)])
    return _err("stale_action", line="The herald has already called the next pass.")
def arm_today(conn, day_ord: int, events=None) -> list[str]:
    day_i, st, armed = int(day_ord), _load(conn), []
    for tid in sorted(st["tourneys"]):
        rec = st["tourneys"][tid]
        if rec.get("done") or int(rec.get("day_ord") or 0) != day_i: continue
        if not _elig(conn, rec["host_cid"]) or _at_war(conn, rec["host_cid"]): cancel_tourney(conn, tid, why="host_unavailable_or_war", day_ord=day_i); st = _load(conn); continue
        if rec.get("phase") == "scheduled":
            rec["building_id"], rec["room_id"] = ensure_lists_ground(conn, rec); _collect_entrants(conn, rec); _scan_plots(conn, rec); _place_cast(conn, rec)
            rec["phase"] = "opening_pavilion"; _set_ev(conn, rec["event_id"], "open"); armed.append(tid)
            if isinstance(events, list): events.append(f"The horns sound at dawn for the {rec['title']}.")
    if armed: _save(conn, st)
    return armed
def auto_settle_due(conn, day_ord: int, events=None) -> list[dict]:
    day_i, st, settled = int(day_ord), _load(conn), []
    for tid in sorted(st["tourneys"]):
        rec, tday = st["tourneys"][tid], int(st["tourneys"][tid].get("day_ord") or 0)
        if rec.get("done") or tday >= day_i: continue
        if not rec.get("crowned") and (not _elig(conn, rec["host_cid"]) or _at_war(conn, rec["host_cid"])):
            cancel_tourney(conn, tid, why="host_unavailable_or_war", day_ord=tday); st = _load(conn); settled.append({"tourney_id": tid, "status": "cancelled"}); continue
        now_m = tday * 1440 + 720
        if not rec.get("entrants"): _collect_entrants(conn, rec)
        _scan_plots(conn, rec)
        if not rec.get("archery"): _run_archery(conn, rec)
        if not rec.get("bracket"): _build_bracket(rec)
        while rec.get("bracket") and rec.get("round_idx", 0) < len(rec["bracket"]):
            ridx = int(rec["round_idx"])
            for bidx, bout in enumerate(rec["bracket"][ridx]):
                if not bout.get("winner"): _resolve_tilt(conn, rec, bout, ridx, bidx, "couched", "", now_m)
            if not _advance_round(rec): break
        if not (rec.get("melee") or {}).get("done"):
            a = rec.get("joust_winner") or (rec["entrants"][0] if rec["entrants"] else rec["host_cid"])
            _melee_fallback(conn, rec, a, rec.get("joust_runner_up") or next((c for c in rec["entrants"] if c != a), ""), tday)
        _settle_crowning(conn, rec, tday, now_m, events=events); _unstash_cast(conn, rec); rec["phase"], rec["done"] = "done", True
        settled.append({"tourney_id": tid, "status": "done", "champion_cid": rec["champion_cid"], "runner_up_cid": rec["runner_up_cid"]})
    if settled: _save(conn, st)
    return settled
def active_context_for(conn, cid: str, room_id: str) -> dict | None:
    if conn is None or not cid or not room_id: return None
    rf = G._normalize_fort(conn, room_id) or ""
    for tid, rec in sorted(_load(conn)["tourneys"].items()):
        if not rec.get("done") and rec.get("phase") not in ("scheduled", "done", "cancelled") and (room_id in (rec.get("room_id"), rec.get("building_id"), rec.get("fort_id")) or (rf and rf == rec.get("fort_id"))):
            ap = rec.get("active_plots") or {}
            ptgt = next((t for t in sorted(ap) if ap[t].get("plot_id") not in (rec.get("thwarted_plots") or [])), "")
            pclue = {"detail": rec.get("plot_clue") or "a filed jousting lance", "target_cid": ptgt, "target_name": _name(conn, ptgt)} if (ptgt and rec.get("plot_clue")) else ""
            return {"kind": "tournament", "id": tid, "gathering_id": tid, "tourney_id": tid, "fort_id": rec["fort_id"], "title": rec["title"], "host_cid": rec["host_cid"], "phase": rec["phase"], "building_id": rec.get("building_id") or lists_struct_id(rec["fort_id"]), "room_id": rec.get("room_id") or lists_room_id(rec["fort_id"]), "can_join": bool(_elig(conn, cid) and not rec.get("done")), "prompt_text": f"{rec['title']} is underway at the lists.", "plot_clue": pclue, "partners": sorted(c for c in (rec.get("entrants") or []) if c and c != cid and _alive(conn, c))}
    return None
