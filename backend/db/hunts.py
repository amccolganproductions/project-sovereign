"""Playable Hunts Engine, Open-Air Hunting Camp & Local/Grand Hunt Lifecycle (OI-2615, OI-4677).
ONE store: `GameState.hunt_state` STRING DEFAULT '' (Kuzu Laws #4/#10/#13; never `Structure.blob`).
Zero new deed kinds — reuses `"hunt"`, Epic 4 `"theft"`/`"trespass"`, and `"concealment"`.
"""
import datetime, json, zlib
from db import (affect, case_trail, conditions, death_engine as de, deeds, diplomacy, drama_engine, dungeon,
                earshot, econ, estate_yields, feasts, guests, herald, jealousy_heat, location_chain, outfit_store,
                open_country as oc, plots, purse, skills, virtues, wild_verbs)

GRAND_HUNT_COIN_D = 240
HUNT_PHASES = ("muster", "track", "split_or_drive", "quarry", "aftermath", "done")
_LETHAL_AIMS = frozenset({"blade", "poison", "kill", "murder"})
_rows, _one, _jloads, _crc, _today_ord = wild_verbs._rows, wild_verbs._one, wild_verbs._jloads, wild_verbs._crc, wild_verbs._today_ord
_h01 = lambda *p: (zlib.crc32("|".join(str(x) for x in p).encode("utf-8")) % 100_000) / 100_000.0
_err = lambda reason, **kw: {"ok": False, "reason": reason, **kw}
_gdate = lambda d: datetime.date.fromordinal(max(1, int(d or 1)))
_BANNERS = {"muster": "Hounds and riders gather at the camp.", "track": "The hounds are casting for spoor.",
            "split_or_drive": "The quarry moves through the brake ahead.",
            "quarry": "The quarry stands at bay in the clearing.", "aftermath": "The horns sound the mort at camp."}
_now_min = lambda conn, d=0: max(1, int(_today_ord(conn, d))) * 1440 + (int(r[0]) % 1440 if (conn and (r := _one(conn, "MATCH (g:GameState) RETURN g.current_time ORDER BY g.id LIMIT 1")) and r[0] is not None) else 600)
_player_id = lambda conn: str(r[0] or "") if (conn and (r := _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1"))) else ""
_char_name = lambda conn, cid: str(r[0] or cid) if (conn and cid and (r := _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": str(cid)}))) else str(cid or "")
_is_dead = lambda conn, cid: (True if not (r := _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": str(cid)})) else bool(r[0])) if (conn and cid) else True

def _safe(fn, default=None):
    try: return fn()
    except Exception: return default
_econ_ro = lambda conn: _safe(lambda: econ.live_get(conn, "econ") or econ.load(conn), {})
def _has_col(conn, create: bool = False) -> bool:
    if conn is None: return False
    if conn.__dict__.get("_sov_ddl_hunt_state"): return True
    try:
        if "hunt_state" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            if not create: return False
            conn.execute("ALTER TABLE GameState ADD hunt_state STRING DEFAULT ''")
        conn.__dict__["_sov_ddl_hunt_state"] = True; return True
    except Exception as exc:
        if create: print(f"[hunts] configure skipped: {exc}")
        return False
def configure(conn) -> None: _has_col(conn, create=True)
def load_state(conn) -> dict:
    if not _has_col(conn, create=False): return {"hunts": {}, "seq": 0, "done_day": {}}
    st = _jloads((_one(conn, "MATCH (g:GameState) RETURN coalesce(g.hunt_state, '') ORDER BY g.id LIMIT 1") or [""])[0])
    return {"hunts": st["hunts"] if isinstance(st.get("hunts"), dict) else {}, "done_day": st["done_day"] if isinstance(st.get("done_day"), dict) else {}, "seq": int(st.get("seq") or 0)}
def save_state(conn, data: dict) -> None:
    if conn is None or not isinstance(data, dict): return
    configure(conn); conn.execute("MATCH (g:GameState) SET g.hunt_state = $s", {"s": json.dumps(data, separators=(",", ":"))})
def _is_captive(conn, cid: str, day_ord: int = 0) -> bool:
    if not conn or not cid: return False
    if _safe(lambda: bool(dungeon.edge_of(conn, str(cid))), False): return True
    return bool(_safe(lambda: outfit_store.has_column(conn, "Character", "gaoled_until_day") and (r := _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gaoled_until_day, 0)", {"c": str(cid)})) and int(r[0] or 0) > _today_ord(conn, day_ord), False))
def _hunter_err(conn, cid: str, day_ord: int) -> dict | None:
    if not cid or _is_dead(conn, cid): return _err("No living hunter named.")
    return _err("You cannot ride to the hunt while held captive.") if _is_captive(conn, cid, day_ord) else None
def _is_frail_or_grave(conn, cid: str, day_ord: int) -> bool:
    if (r := _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, c.physical_traits, c.visible_traits", {"c": str(cid)})):
        dob, tr = r[0], {str(t).strip().lower() for g in (r[1], r[2]) for t in (g or ())}
        if "frail" in tr or "infirm" in tr or (dob and hasattr(dob, "year") and (cur := _gdate(day_ord)).year - dob.year - ((cur.month, cur.day) < (dob.month, dob.day)) >= 65): return True
    return bool(_safe(lambda: any((t.get("cond") or {}).get("kind") == "wound" and int((t.get("cond") or {}).get("sev") or 0) >= 3 for t in conditions.conditions_of(conn, str(cid))), False))
def register_kinds() -> None:
    _narr = lambda conn, inst: f"Sealed under the hand of {_char_name(conn, inst.get('from_cid') or '')}: you are bidden to ride to {(inst.get('payload') or {}).get('fort_name') or 'the estate'} for a grand hunt on {_gdate((inst.get('payload') or {}).get('day_ord')).strftime('%d %B %Y')}."
    _safe(lambda: diplomacy.register_kind("grand_hunt_invite", narrate=_narr) if "grand_hunt_invite" not in getattr(diplomacy, "_KINDS", {}) else None)
register_kinds()

# --- Venue & Cast Staging (`war_field` + `open_country` pattern) ------------
def _mk_loc(conn, lid: str, name: str, ltype: str, lx: float, ly: float, w: float, h: float, poly: str, blob: dict) -> None:
    conn.execute("CREATE (l:LocationNode {id: $id, name: $n, type: $t, x: 0.0, y: 0.0, elevation: 0.0, local_x: $lx, local_y: $ly, width: $w, height: $h, z_level: 0, polygon: $p, footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
                 {"id": str(lid), "n": str(name or ""), "t": str(ltype), "lx": float(lx), "ly": float(ly), "w": float(w), "h": float(h), "p": str(poly or "[]"), "b": json.dumps(blob)})
def ensure_hunt_ground(conn, rec: dict) -> tuple[str, str]:
    """Idempotently mint open-air hunting camp `loc_hunt_<id>` (all LocationNode STRING cols non-NULL)."""
    hid = str(rec["hunt_id"]); sid, rid = f"loc_hunt_{hid}", f"loc_hunt_{hid}_ground"
    if _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": sid}): return sid, rid
    bp = _safe(lambda: oc._biome_parent(conn, str(rec["site_id"])) if rec.get("site_id") else None)
    biome, floor = (bp["type"], oc.BIOMES[bp["type"]]["floor"]) if (bp and bp.get("type") in oc.BIOMES) else ("Forest", "forest_floor")
    cx, cy, w, h = 50.0, 50.0, 48.0, 48.0
    poly = json.dumps([[[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2], [cx + w / 2, cy + h / 2], [cx - w / 2, cy + h / 2], [cx - w / 2, cy - h / 2]]])
    _mk_loc(conn, sid, str(rec.get("title") or "Hunting Camp"), "Structure", cx, cy, w, h, "[]", {"hunt_ground": True, "hunt_id": hid, "mode": rec.get("mode", "local"), "biome": biome})
    _mk_loc(conn, rid, "Hunting Camp Clearing", "Room", cx, cy, 0.0, 0.0, poly, {"style": {"kind": "courtyard", "floor": floor, "wall": "stone", "wild": True, "biome": biome, "hunt_ground": True}, "room_role": "hunt_ground", "privacy": 0})
    conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) CREATE (s)-[:CONTAINS]->(r)", {"s": sid, "r": rid})
    if rec.get("county_id"): conn.execute("MATCH (c:LocationNode {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:CONTAINS]->(s)", {"c": str(rec["county_id"]), "s": sid})
    for i, (an, ax, ay) in enumerate((("Campfire", cx, cy + 5.0), ("Tent", cx - 7.5, cy + 7.0), ("Tent", cx + 7.5, cy + 7.0), ("Log Bench", cx - 2.2, cy + 3.5), ("Cart", cx + 11.0, cy + 8.0))):
        aid = f"{rid}_a{i}"; _mk_loc(conn, aid, an, "AssetPoint", ax, ay, 0.0, 0.0, "[]", {"yaw": 0.0})
        conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) CREATE (r)-[:CONTAINS]->(a)", {"r": rid, "a": aid})
    return sid, rid
def _move_edge(conn, cid: str, room_id: str, locations=None) -> None:
    if not conn or not cid or not room_id: return
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": room_id})
    if isinstance(locations, dict): locations[cid] = room_id
def _place_cast(conn, rec: dict, *, include_player: bool = False, locations=None) -> None:
    if not (rid := str(rec.get("room_id") or "")): return
    pid, stash, day = _player_id(conn), rec.setdefault("stash", {}), int(rec.get("day_ord") or _today_ord(conn))
    for cid in dict.fromkeys(str(c) for c in ([rec.get("host_cid")] + list(rec.get("party") or ())) if c):
        if _is_dead(conn, cid) or _is_captive(conn, cid, day) or (cid == pid and not include_player): continue
        cur = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
        if cid == pid:
            if cur and not str(cur[0] or "").startswith("loc_hunt_"): rec["player_home"] = rec.get("player_home") or str(cur[0] or "")
        elif cid not in stash and cur and not str(cur[0] or "").startswith("loc_hunt_"): stash[cid] = str(cur[0] or "")
        _move_edge(conn, cid, rid, locations=locations)
def _unstash_cast(conn, rec: dict, *, locations=None) -> None:
    day = int(rec.get("day_ord") or _today_ord(conn))
    for cid, home in list((rec.get("stash") or {}).items()):
        if home and not _is_dead(conn, cid) and not _is_captive(conn, cid, day): _safe(lambda c=cid, h=str(home): _move_edge(conn, c, h, locations=locations))
    rec["stash"] = {}; pid, phome = _player_id(conn), str(rec.get("player_home") or ""); rec["player_home"] = ""
    if pid and phome and not _is_dead(conn, pid) and not _is_captive(conn, pid, day) and (cur := _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": pid})) and str(cur[0] or "").startswith("loc_hunt_"):
        try: from db import heir_travel; heir_travel.place_player_headless(conn, pid, phome, locations=locations, reason="hunt_end")
        except Exception: _move_edge(conn, pid, phome, locations=locations)

# --- Permission, Grounds, Plots, Settlement & Scenes ------------------------
def _is_invited_guest(conn, st: dict, pid: str, fort_id: str, county_id: str, day_ord: int) -> bool:
    for r in (st.get("hunts") or {}).values():
        if r.get("mode") == "grand" and r.get("status") in ("scheduled", "armed", "active") and ((fort_id and r.get("fort_id") == fort_id) or (county_id and r.get("county_id") == county_id)) and (pid in (r.get("invitees") or ()) or pid in (r.get("party") or ())):
            if r.get("status") in ("armed", "active") or abs(int(r.get("day_ord") or 0) - int(day_ord)) <= 2: return True
    return bool(fort_id and _safe(lambda: (nf := guests._normalize_fort(conn, fort_id)) and any(g.get("cid") == pid and g.get("status") == "arrived" and str(g.get("event_id") or "").startswith("ghunt_") and guests._normalize_fort(conn, g.get("host_fort_id")) == nf for g in (guests.load_state(conn).get("guests") or {}).values()), False))
def _resolve_ground(conn, st: dict, p_id: str, site_id: str, fort_id: str, day_ord: int, locations=None) -> dict | None:
    if site_id and (si := wild_verbs.hunt_site_info(conn, p_id, site_id, locations=locations)):
        return {"gkey": si["site_id"], "site_id": si["site_id"], "fort_id": "", "county_id": si["county_id"], "lord_cid": si["lord_cid"], "name": si["name"],
                "own": si["own_county"], "present": si["present"], "besieged": False, "permitted": si["permitted"] or _is_invited_guest(conn, st, p_id, "", si["county_id"], day_ord), "meta": si["meta"]}
    if fort_id and (di := estate_yields.deer_park_info(conn, p_id, fort_id, locations=locations)):
        return {"gkey": di["fort_id"], "site_id": "", "fort_id": di["fort_id"], "county_id": di["county_id"], "lord_cid": di["lord_cid"], "name": f"{di['name']} Deer Park",
                "own": di["own_county"], "present": di["present"], "besieged": di["besieged"], "permitted": di["own_county"] or di["lord_cid"] == p_id or _is_invited_guest(conn, st, p_id, di["fort_id"], di["county_id"], day_ord), "meta": None}
    return None
def _new_rec(hid: str, mode: str, status: str, phase: str, day_ord: int, host: str, **kw) -> dict:
    return {"hunt_id": hid, "mode": mode, "status": status, "phase": phase, "day_ord": int(day_ord), "host_cid": host, "site_id": "", "fort_id": "", "county_id": "", "lord_cid": host,
            "title": "The Hunt", "poaching": False, "party": [host], "invitees": [host], "event_id": "", "building_id": "", "room_id": "", "stash": {}, "player_home": "",
            "quarry": "", "stance": "", "plot": None, "plot_guarded": False, "slipped": [], "settled": False, "aftermath_lines": [], "echo": "", **kw}
def _find_active_plot(conn, targets: list[str]) -> dict | None:
    for t in targets:
        for p in plots.plots_targeting(conn, t, active_only=True):
            if str(p.get("kind") or "") == "kill" or str(p.get("aim") or "") in _LETHAL_AIMS:
                return {"plot_id": p["id"], "target_id": t, "leader_id": str(p.get("leader_id") or ""), "aim": str(p.get("aim") or "blade"), "strength": int(p.get("strength") or 30), "clue_shown": False, "clue_text": "", "resolved": False}
    return None
def _credit_venison(conn, rec: dict, hunter_cid: str, day_ord: int, poached: bool = False) -> dict:
    fid = str(rec.get("fort_id") or "")
    barn = estate_yields._barn_credit(conn, fid, "fish_barrel", 1.5 if rec.get("mode") == "grand" else 1.0) if (fid and not poached) else {}
    iid = (wild_verbs._mint_item(conn, hunter_cid, f"venison_h_{_crc(f'{rec['hunt_id']}|{hunter_cid}|{day_ord}')}", "Poached venison" if poached else "Haunch of venison", 4,
                                 {"kind": "wild_meat", "good_key": "meat_pie", "source": "hunt", "hunt_id": rec["hunt_id"], "county_id": rec.get("county_id", ""), "kept": "carried", "carrier": hunter_cid})
           if hunter_cid and (rec.get("site_id") or poached or hunter_cid == _player_id(conn)) else "")
    return {"barn": barn, "item_id": iid}
def _record_hunt_deed(conn, rec: dict, now_min: int, how: str, *, partners_override=None, extra_esteem: bool = False) -> tuple[str, str]:
    host = str(rec["host_cid"])
    partners = [c for c in (partners_override if partners_override is not None else (rec.get("party") or ())) if c and c != host and not _is_dead(conn, c)]
    did = deeds.record(conn, "hunt", host, partner_ids=partners, place_id=str(rec.get("site_id") or rec.get("fort_id") or rec.get("room_id") or ""), fort_id=str(rec.get("fort_id") or ""),
                       county_id=str(rec.get("county_id") or ""), minute=now_min, facts=[f"mode:{rec.get('mode')}", f"quarry:{rec.get('quarry') or 'stag'}", f"how:{how}"],
                       origin="hunts", deed_id=f"deed_hunt_{_crc(f'{rec['hunt_id']}|{rec['day_ord']}')}") or ""
    shows, betrays = virtues.DEED_VIRTUES.get("hunt", ((), ()))
    bon = tuple(dict.fromkeys(shows + (("Brave",) if extra_esteem else ()) + ("Generous",)))
    for comp in partners:
        if did: deeds.learn(conn, comp, did, "saw", now_min, feel=False, queue=False)
        virtues.judge(conn, comp, host, bon, betrays, virtues.W_FIRSTHAND, "shared hunt", deed_id=did, graced=True)
    echo = f"{_char_name(conn, host)}'s grand hunt brought word of {how.replace('_', ' ')}." if (rec.get("mode") == "grand" and did and rec.get("fort_id")) else ""
    if echo: _safe(lambda: (hid := herald.herald_of(conn, host)) and herald.proclaim(conn, hid, did, str(rec["fort_id"]), now_min=now_min, require_known=False))
    return did, echo
def _record_poaching(conn, rec: dict, actor: str, day_ord: int, now_min: int, locations=None) -> dict:
    cid, fid, lord, wits = str(rec.get("county_id") or ""), str(rec.get("fort_id") or ""), str(rec.get("lord_cid") or ""), []
    if rec.get("site_id") and (meta := wild_verbs._site_meta(conn, str(rec["site_id"]))):
        wits = wild_verbs._witnesses_at(conn, actor, meta, locations=locations, exclude=rec.get("party") or ()) or [rg["id"] for rg in wild_verbs._county_rangers(conn, cid, exclude=(actor,))[:1] if _h01("poach_ranger", actor, rec["site_id"], day_ord) < 0.45]
    elif fid: wits = estate_yields._fort_witnesses(conn, actor, fid, locations=locations, exclude=rec.get("party") or ())
    if not wits: return {"witnessed": False, "deed_kind": "", "deed_id": "", "witnesses": []}
    dkind = "theft" if lord else "trespass"
    did = deeds.record(conn, dkind, actor, victim_id=lord, place_id=str(rec.get("site_id") or fid), fort_id=fid, county_id=cid, minute=now_min,
                       facts=["poaching", f"hunt:{rec['hunt_id']}"], origin="hunts", deed_id=f"deed_{dkind}_{_crc(f'poach|{actor}|{rec['hunt_id']}|{day_ord}')}") or ""
    shows, betrays = virtues.DEED_VIRTUES.get(dkind, ((), ()))
    for w in wits:
        if did: deeds.learn(conn, w, did, "saw", now_min, feel=False, queue=False)
        virtues.judge(conn, w, actor, shows, betrays, virtues.W_FIRSTHAND, "poaching in foreign woods", deed_id=did, wronged=(w == lord))
    return {"witnessed": True, "deed_kind": dkind, "deed_id": did, "witnesses": wits}
def _finish_event(conn, rec: dict, ev_state: str, day_ord: int) -> None:
    if not (ev_id := str(rec.get("event_id") or "")): return
    _safe(lambda: conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = $s", {"id": ev_id, "s": ev_state}))
    _safe(lambda: guests.close(conn, ev_id, int(day_ord), why=f"hunt_{ev_state}"))
_scene = lambda ph, title, narr, chips, done=False: {"phase": ph, "title": title, "narration": narr, "chips": chips, "done": done}
def _scene_for(conn, rec: dict) -> dict:
    ph, title, q = str(rec.get("phase") or "muster"), str(rec.get("title") or "The Hunt"), str(rec.get("quarry") or "boar")
    if ph == "muster": return _scene(ph, title, ["Hounds strain beside the hunting tents; beaters wait on your horn.", "You may linger in camp to converse, or blow the horn to ride out."], [{"id": "ride_out", "label": "Blow the horn and ride out"}, {"id": "mingle_camp", "label": "Linger in camp awhile"}, {"id": "call_off", "label": "Call off the hunt"}])
    if ph == "track": return _scene(ph, title, ["Deep beneath the canopy the hounds pick up two fresh trails in the damp leaf-mould."], [{"id": "track_boar", "label": "Follow the heavy boar slot into the brake"}, {"id": "track_stag", "label": "Slip hounds on the great hart's trail"}])
    if ph == "split_or_drive":
        narr, chips, pl = [f"The hounds have the {q} moving through a thorn hollow ahead."], [{"id": "drive_together", "label": "Hold the party together and drive the brake"}, {"id": "split_ridge", "label": "Split along the high ridge to cut it off"}], (rec.get("plot") or {})
        if pl.get("clue_shown") and pl.get("clue_text"): narr.append(pl["clue_text"]); chips.append({"id": "guard_back", "label": "Keep a wary eye on the covert and stay flanked"})
        return _scene(ph, title, narr, chips)
    if ph == "quarry":
        return _scene(ph, title, [f"At bay in a muddy clearing, the {q} turns with lowered head while the hounds bay."],
                      [{"id": "hold_spears", "label": "Hold with the hounds and take the quarry cleanly"},
                       {"id": "charge_alone", "label": ("Charge the cornered boar alone" if q == "boar" else "Spur solo across the ravine"), "note": "Dangerous — charging alone risks a grave or fatal injury, for greater renown"},
                       {"id": "let_quarry_go", "label": "Call off the hounds and let the quarry slip"}])
    if ph == "aftermath": return _scene(ph, title, list(rec.get("aftermath_lines") or ["The horns sound the mort and the party gathers at camp."]), [{"id": "return_home", "label": "Break camp and ride home"}])
    return _scene("done", title, ["The hunting camp is struck and the party rides home."], [], True)

# --- Exported Public API (`#44` §2A) ----------------------------------------
def options(conn, pid, site_id="", fort_id="") -> dict:
    p_id, d_ord = str(pid or "").strip(), _today_ord(conn)
    if (err := _hunter_err(conn, p_id, d_ord)): return err
    st, fid = load_state(conn), str(fort_id or "").strip()
    if not fid and not site_id:
        cur = wild_verbs._char_loc(conn, p_id)
        fid = (location_chain.fort_of_location(conn, cur) if cur else "") or (feasts.seat_fort(conn, feasts.house_of(conn, p_id)) or "")
    gr = _resolve_ground(conn, st, p_id, str(site_id or ""), fid, d_ord)
    modes, own, permitted, county_id = (["local"] if (gr and gr["present"] and not gr["besieged"]) else []), (gr["own"] if gr else False), (gr["permitted"] if gr else True), (gr["county_id"] if gr else "")
    seat_f = fid or (feasts.seat_fort(conn, feasts.house_of(conn, p_id)) or "")
    if seat_f and (sm := estate_yields._fort_meta(conn, p_id, seat_f)) and sm[2] and not econ.is_fort_besieged(_econ_ro(conn), seat_f):
        modes.append("grand")
        if not county_id: county_id, own = sm[1], True
    cids = set(feasts.fort_souls(conn, fid, exclude=(p_id,))) if fid else (set(wild_verbs._witnesses_at(conn, p_id, gr["meta"])) if (gr and gr["meta"]) else set())
    if fid: cids.update(_safe(lambda: guests.lodged_at(conn, fid), ()))
    comps = [{"cid": c, "name": _char_name(conn, c)} for c in sorted(cids) if c and c != p_id and not _is_dead(conn, c) and not _is_captive(conn, c, d_ord)][:16]
    return {"ok": True, "modes": modes, "site_id": gr["site_id"] if gr else "", "fort_id": fid, "own_county": bool(own), "poaching_warn": bool(not permitted), "companions": comps, "grand_cost_d": GRAND_HUNT_COIN_D, "min_lead_days": 1}
def start_hunt(conn, pid, mode="local", *, site_id="", fort_id="", companion_cids=(), day_ord=0, guest_ids=(), locations=None, econ_st=None) -> dict:
    p_id, m, today = str(pid or "").strip(), str(mode or "local").strip().lower(), _today_ord(conn)
    if (err := _hunter_err(conn, p_id, today)): return err
    if m not in ("local", "grand"): return _err(f"Unknown hunt mode: {mode}.")
    st = load_state(conn)
    if m == "local":
        if any(r.get("status") in ("armed", "active") and int(r.get("day_ord") or 0) == today and p_id in (r.get("host_cid"), *(r.get("party") or ())) for r in st["hunts"].values()): return _err("You are already out on a hunt today.")
        if not (gr := _resolve_ground(conn, st, p_id, str(site_id or ""), str(fort_id or ""), today, locations=locations)): return _err("No hunting lodge or deer park stands here.")
        if not gr["present"]: return _err("You must stand at the hunting ground in person.")
        if gr["besieged"]: return _err("The castle is under siege; no one may ride out to hunt.")
        lkey = f"{p_id}|{gr['gkey']}"
        if int(st["done_day"].get(lkey) or 0) == today: return _err("You have already hunted from this ground today.", already_hunted=True)
        party = [p_id] + [cs for c in dict.fromkeys(companion_cids or ()) if (cs := str(c or "").strip()) and cs != p_id and not _is_dead(conn, cs) and not _is_captive(conn, cs, today)]
        st["seq"] += 1; hid = f"hunt_{_crc(f'{p_id}|{gr['gkey']}|{today}|{st['seq']}')}"
        rec = _new_rec(hid, "local", "active", "muster", today, p_id, site_id=gr["site_id"], fort_id=gr["fort_id"], county_id=gr["county_id"], lord_cid=gr["lord_cid"],
                       title=f"Hunt at {gr['name']}", poaching=not gr["permitted"], party=party, invitees=list(party), plot=_find_active_plot(conn, party))
        rec["building_id"], rec["room_id"] = ensure_hunt_ground(conn, rec); _place_cast(conn, rec, include_player=(p_id == _player_id(conn)), locations=locations)
        st["done_day"][lkey], st["hunts"][hid] = today, rec; save_state(conn, st)
        return {"ok": True, "hunt_id": hid, "event_id": "", "building_id": rec["building_id"], "room_id": rec["room_id"], "poaching": rec["poaching"], "scene": _scene_for(conn, rec)}
    h = feasts.house_of(conn, p_id); fid = str(fort_id or feasts.seat_fort(conn, h) or "").strip()
    if not (fmeta := estate_yields._fort_meta(conn, p_id, fid) if fid else None) or not fmeta[2]: return _err("You may only host a grand hunt from your own castle seat.")
    fname, cid, _own = fmeta; caller_est = econ_st if econ_st is not None else econ.live_get(conn, "econ"); est = caller_est if caller_est is not None else econ.load(conn)
    if econ.is_fort_besieged(est, fid): return _err("A besieged castle cannot host a grand hunt.")
    target_day, player_cid = int(day_ord or 0), _player_id(conn)
    clean_g = [str(g) for g in dict.fromkeys(guest_ids or ()) if g and str(g) != p_id and not _is_dead(conn, str(g)) and not _is_captive(conn, str(g), today)]
    npc_g, inv_player = [g for g in clean_g if g != player_cid], bool(player_cid and player_cid in clean_g and player_cid != p_id)
    min_lead = max(1, int(guests.min_lead_days(conn, fid, npc_g) or 0) if npc_g else 0, (2 * int(guests.road_days(conn, player_cid, fid) or 0) + 1) if inv_player else 0)
    if target_day - today < min_lead: return _err(f"Guests need at least {min_lead} days' notice to ride in.", min_lead_days=min_lead)
    pay_cty = feasts.pay_county(conn, h, cid, est) or cid
    if pay_cty: econ.county(est, pay_cty)
    paid = feasts.pay_out(conn, h, GRAND_HUNT_COIN_D, f"grand hunt at {fname}", f"grand_hunt|{p_id}|{target_day}", today, partial=False, to=(purse.FOLK, pay_cty), econ_st=est) if pay_cty else 0
    if pay_cty and paid < GRAND_HUNT_COIN_D: return _err("Your treasury cannot cover the preparation of a grand hunt.")
    if caller_est is None: econ.save(conn, est)
    drama_engine.ensure_schema(conn); st["seq"] += 1
    hid = f"ghunt_{_crc(f'{p_id}|{fid}|{target_day}|{st['seq']}')}"; ev_id = f"ghunt_{fid}_{target_day}_{_crc(hid)[:6]}"
    ev_det = {"v": 1, "hunt_id": hid, "host_cid": p_id, "fort_id": fid, "county_id": cid, "invitees": list(clean_g), "guest_ids": list(clean_g), "cost_d": paid, "answers": {p_id: "yes"}}
    conn.execute("CREATE (e:EventNode {id: $id, description: $descr, type: 'grand_hunt', fort_id: $fort, room_id: '', room_name: $rn, subject_id: $host, target_id: '', thread_id: '', template_key: 'grand_hunt', state: 'scheduled', juiciness: 3, is_public: true, abs_minute: $at, duration_min: 180, created_date: $today, rumor_t0: -1, detail: $det})",
                 {"id": ev_id, "descr": f"Grand Hunt at {fname}"[:240], "fort": fid, "rn": f"{fname} Woods", "host": p_id, "at": target_day * 1440 + 540, "today": _gdate(today), "det": json.dumps(ev_det)})
    inv_res = guests.invite(conn, p_id, ev_id, npc_g, target_day, today) if npc_g else []
    refused = {r["cid"] for r in inv_res if r.get("status") == "refused"}
    if inv_player:
        inst = diplomacy.send(conn, "grand_hunt_invite", p_id, player_cid, {"event_id": ev_id, "hunt_id": hid, "fort_id": fid, "fort_name": fname, "day_ord": target_day}, today, immediate=(int(guests.road_days(conn, player_cid, fid) or 0) == 0))
        if (inst or {}).get("letters"): _safe(lambda: diplomacy.after_commit(conn, inst["letters"]))
    st["hunts"][hid] = _new_rec(hid, "grand", "scheduled", "scheduled", target_day, p_id, fort_id=fid, county_id=cid, title=f"Grand Hunt of {fname}", invitees=[g for g in clean_g if g not in refused], event_id=ev_id, cost_d=paid)
    save_state(conn, st)
    return {"ok": True, "hunt_id": hid, "event_id": ev_id, "building_id": "", "room_id": "", "day_ord": target_day, "cost_d": paid, "coin_d": paid, "invited": inv_res, "player_invited": inv_player, "scene": None}
def _at_hunt_realm(conn, cid: str, rec: dict, locations=None) -> bool:
    if not (cur := wild_verbs._char_loc(conn, cid, locations=locations)): return False
    return (cur in (rec.get("room_id"), rec.get("building_id"))
            or bool(rec.get("fort_id") and estate_yields._is_at_fort(conn, cid, str(rec["fort_id"]), locations=locations))
            or bool(rec.get("county_id") and location_chain.county_of_location(conn, cur) == rec["county_id"]))
def _find_player_hunt(conn, st: dict, pid: str, today: int, locations=None) -> dict | None:
    return next((r for hid in sorted(st.get("hunts") or ()) if (r := st["hunts"][hid]).get("status") in ("armed", "active") and r.get("phase") != "done"
                 and int(r.get("day_ord") or 0) == today and (pid == r.get("host_cid") or pid in (r.get("party") or ()) or (pid in (r.get("invitees") or ()) and _at_hunt_realm(conn, pid, r, locations=locations)))), None)
def state_for_player(conn, pid) -> dict:
    p_id, today = str(pid or "").strip(), _today_ord(conn)
    empty = {"active": False, "live": False, "kind": "hunt", "hunt_id": "", "title": "", "building_id": "", "room_id": "", "banner_line": "", "chip_label": "", "chip": None, "phase": "none", "scene": None}
    if not p_id or _is_dead(conn, p_id) or _is_captive(conn, p_id, today) or not (rec := _find_player_hunt(conn, load_state(conn), p_id, today)): return empty
    ph, joined = str(rec.get("phase") or "muster"), (rec.get("status") == "active" and p_id in (rec.get("party") or ()))
    cid_chip, clbl = ("resume", "Return to the hunt") if joined else ("join_hunt", "Ride out to the hunt")
    return {"active": True, "live": True, "kind": "hunt", "hunt_id": rec["hunt_id"], "title": rec["title"], "building_id": rec.get("building_id") or "", "room_id": rec.get("room_id") or "",
            "banner_line": _BANNERS.get(ph, "The hunt is abroad."), "chip_label": clbl, "chip": {"id": cid_chip, "label": clbl}, "phase": ph, "scene": _scene_for(conn, rec)}
def _kill_hunter(conn, rec: dict, who: str, cause: str, now_min: int, locations=None, killer: str = "") -> bool:
    if (is_p := who == _player_id(conn)): _unstash_cast(conn, rec, locations=locations)
    de.kill(conn, who, cause, at_minute=now_min, locations=locations, killer_cid=killer); return is_p

def _resolve_quarry(conn, rec: dict, actor: str, choice: str, now_min: int, locations=None) -> tuple[list[str], bool]:
    day, hid, q, lines = int(rec["day_ord"]), rec["hunt_id"], str(rec.get("quarry") or "boar"), []
    for c in (rec.get("party") or ()):
        if not _is_dead(conn, c): _safe(lambda cid=c: conditions.note_exertion(conn, cid, day))
    if isinstance(pl := rec.get("plot"), dict) and pl.get("plot_id") and not pl.get("resolved"):
        tgt, ldr, pid_plot = str(pl["target_id"]), str(pl.get("leader_id") or ""), str(pl["plot_id"]); pl["resolved"] = True
        if rec.get("plot_guarded"):
            plots.set_state(conn, pid_plot, "exposed", now_min=now_min); lines.append("A bolt whips past from the covert — your watch exposes the conspiracy.")
        elif _h01("hunt_plot_strike", hid, pid_plot, day) < 0.65:
            p_dead = _kill_hunter(conn, rec, tgt, "slain", now_min, locations, killer=ldr); plots.set_state(conn, pid_plot, "succeeded", now_min=now_min)
            lines.append(f"A stray bolt strikes {_char_name(conn, tgt)} down in the brake — called a hunting accident, though the shaft bears no keeper's fletching.")
            if p_dead: return lines, True
            crowd = [c for c in dict.fromkeys([rec.get("host_cid", "")] + list(rec.get("party") or ())) if c and not _is_dead(conn, c)]
            rec["ambush_case"] = case_trail.record_gathering_ambush(conn, tgt, ldr, killed=True, means="unmarked_fletching", gathering_id=hid, plot_id=pid_plot, place=str(rec.get("fort_id") or rec.get("site_id") or ""), room=str(rec.get("room_id") or ""), county=str(rec.get("county_id") or ""), minute=now_min, present=crowd, origin="hunts")
        else:
            conditions.add(conn, tgt, "wound", 4, now_min, source="hunt", detail="ambush wound during the hunt"); plots.set_state(conn, pid_plot, "failed", now_min=now_min)
            lines.append(f"A bolt from the covert tears into {_char_name(conn, tgt)}'s side, leaving a grave wound.")
            crowd = [c for c in dict.fromkeys([rec.get("host_cid", "")] + list(rec.get("party") or ())) if c and not _is_dead(conn, c)]
            rec["ambush_case"] = case_trail.record_gathering_ambush(conn, tgt, ldr, killed=False, means="unmarked_fletching", gathering_id=hid, plot_id=pid_plot, place=str(rec.get("fort_id") or rec.get("site_id") or ""), room=str(rec.get("room_id") or ""), county=str(rec.get("county_id") or ""), minute=now_min, present=crowd, origin="hunts")
    taken, extra_esteem = False, False
    if choice == "let_quarry_go": lines.append(f"You sound the recall; the {q} vanishes into the wood and no hunter is hurt.")
    else:
        mart, r_q, frail = int(skills.skill_of(conn, actor, "martial") or 5), _h01("hunt_quarry", hid, actor, choice, day), _is_frail_or_grave(conn, actor, day)
        fail_cut = max(0.25, 0.55 - mart * 0.015)
        if choice == "charge_alone":
            if r_q < fail_cut * 0.45:
                p_dead = _kill_hunter(conn, rec, actor, "accident", now_min, locations); lines.append(f"You ride alone onto the cornered {q}; its tusks rip through horse and rider alike.")
                if p_dead: return lines, True
            elif r_q < fail_cut: conditions.add(conn, actor, "wound", 4, now_min, source="hunt", detail=f"gored charging a {q} alone"); lines.append(f"The cornered {q} turns under your spear and lays open a grievous wound.")
            else: taken, extra_esteem = True, True; lines.append(f"You ride straight in alone and drive the spear home; the party cheers as the great {q} falls.")
        else:
            taken = True
            if r_q < 0.15 and frail:
                p_dead = _kill_hunter(conn, rec, actor, "accident", now_min, locations); lines.append(f"A hard fall in the chase proves too much for {_char_name(conn, actor)}'s weakened frame.")
                if p_dead: return lines, True
            elif r_q < 0.35 and frail: conditions.add(conn, actor, "wound", 4, now_min, source="hunt", detail=f"grave fall hunting a {q}"); lines.append("A heavy fall in the brake aggravates old frailty into a grave injury.")
            elif r_q < 0.35: conditions.add(conn, actor, "wound", 1 + int(_h01("hunt_sev", hid, actor, day) * 3) % 3, now_min, source="hunt", detail=f"tusk graze hunting a {q}"); lines.append(f"The {q} is brought down, though its rush leaves you with a sharp cut.")
            else: lines.append(f"Hounds and spears close cleanly; the {q} falls in the clearing.")
    if not rec.get("settled"):
        rec["settled"] = True
        if rec.get("poaching"):
            poach = _record_poaching(conn, rec, actor, day, now_min, locations=locations); rec["poach_result"] = poach
            if taken and not poach["witnessed"]: rec["venison"] = _credit_venison(conn, rec, actor, day, poached=True); lines.append("Unseen among the trees, you pack away fresh venison.")
            elif poach["witnessed"]: lines.append("Keepers spot your party poaching in a foreign lord's woods.")
        else:
            if taken: rec["venison"] = _credit_venison(conn, rec, actor, day, poached=False)
            did, echo = _record_hunt_deed(conn, rec, now_min, "the_kill" if taken else "nothing_taken", extra_esteem=extra_esteem); rec["deed_id"], rec["echo"] = did, echo
            if echo: lines.append(echo)
    return lines, False
def act(conn, pid, action, words="", *, locations=None) -> dict:
    p_id, act_k, today = str(pid or "").strip(), str(action or "").strip(), _today_ord(conn)
    if (err := _hunter_err(conn, p_id, today)): return err
    st = load_state(conn)
    if not (rec := _find_player_hunt(conn, st, p_id, today, locations=locations)): return _err("No active hunt stands before you.", line="The woods are quiet; no hunt is abroad.")
    now_min, ph = _now_min(conn, today), str(rec.get("phase") or "muster")
    if act_k in ("join_hunt", "resume"):
        if p_id not in (rec.get("party") or ()): rec.setdefault("party", []).append(p_id)
        rec["status"] = "active"
        if not rec.get("building_id"): rec["building_id"], rec["room_id"] = ensure_hunt_ground(conn, rec)
        _place_cast(conn, rec, include_player=(p_id == _player_id(conn)), locations=locations); save_state(conn, st); return {"ok": True, "scene": _scene_for(conn, rec)}
    if ph == "muster" and act_k == "mingle_camp": return {"ok": True, "scene": _scene("muster", rec["title"], ["You step back among the tents and hounds to converse in camp."], [{"id": "ride_out", "label": "Blow the horn and ride out"}, {"id": "call_off", "label": "Call off the hunt"}])}
    if ph == "muster" and act_k == "call_off":
        rec["phase"], rec["status"] = "done", "cancelled"; _unstash_cast(conn, rec, locations=locations); _finish_event(conn, rec, "cancelled", today); save_state(conn, st)
        return {"ok": True, "scene": _scene("done", rec["title"], ["You sound the recall and strike the hunting camp."], [], True)}
    if ph == "muster" and act_k == "ride_out":
        rec["phase"], rec["status"] = "track", "active"; rec["plot"] = rec.get("plot") or _find_active_plot(conn, list(rec.get("party") or ()))
    elif ph == "track" and act_k in ("track_boar", "track_stag"):
        rec["quarry"], rec["phase"] = ("boar" if act_k == "track_boar" else "stag"), "split_or_drive"
        if isinstance(pl := rec.get("plot"), dict) and pl.get("plot_id") and not pl.get("clue_shown"):
            pl["clue_shown"], pl["clue_text"] = True, "A sharp-eyed beater whispers that a rider with a braced crossbow slipped behind the brake ahead of the drive."
    elif ph == "split_or_drive" and act_k in ("drive_together", "split_ridge", "guard_back"):
        if act_k == "guard_back" and not (rec.get("plot") or {}).get("clue_shown"): return _err("Nothing in the woods gives cause to guard the covert.", line="The woods show no sign of ambush.")
        rec["stance"], rec["phase"] = ("guard" if act_k == "guard_back" else "drive" if act_k == "drive_together" else "split"), "quarry"
        if act_k == "guard_back": rec["plot_guarded"] = True
    elif ph == "quarry" and act_k in ("hold_spears", "charge_alone", "let_quarry_go"):
        lines, died = _resolve_quarry(conn, rec, p_id, act_k, now_min, locations=locations); rec["aftermath_lines"] = lines
        if died: rec["phase"], rec["status"] = "done", "done"; _finish_event(conn, rec, "resolved", today); save_state(conn, st); return {"ok": True, "scene": _scene("done", rec["title"], lines, [], True)}
        rec["phase"] = "aftermath"
    elif ph == "aftermath" and act_k == "return_home":
        rec["phase"], rec["status"] = "done", "done"; _unstash_cast(conn, rec, locations=locations); _finish_event(conn, rec, "resolved", today)
    else: return _err(f"'{act_k}' is not before you now.", line="The moment has moved on; the hunt does not wait.")
    save_state(conn, st); return {"ok": True, "scene": _scene_for(conn, rec)}
def slip_away(conn, pid, partner_cid, *, locations=None) -> dict:
    p_id, part_id, today = str(pid or "").strip(), str(partner_cid or "").strip(), _today_ord(conn)
    if not p_id or not part_id or p_id == part_id: return _err("Name a living companion to slip away with.")
    if _hunter_err(conn, p_id, today) or _hunter_err(conn, part_id, today): return _err("Neither of you may slip away while dead or held captive.")
    st = load_state(conn); rec = _find_player_hunt(conn, st, p_id, today, locations=locations)
    if not rec or rec.get("phase") not in ("muster", "track", "split_or_drive", "aftermath"): return _err("You are not out at a hunting camp where you can slip away.")
    party = set(rec.get("party") or ()) | set(rec.get("invitees") or ())
    if part_id not in party: return _err("That person is not with this hunting party.")
    pair_key = "|".join(sorted((p_id, part_id)))
    if pair_key in (rec.get("slipped") or ()): return _err("You have already slipped away together on this hunt.")
    now_min, others = _now_min(conn, today), [c for c in sorted(party) if c not in (p_id, part_id) and not _is_dead(conn, c)]
    if isinstance(locations, dict) and rec.get("room_id"): others = sorted(set(others) | (_safe(lambda: earshot.co_present_ids(conn, rec["room_id"], locations), {c for c, l in locations.items() if l == rec["room_id"]}) - {p_id, part_id}))
    bound_w = {b for who in (p_id, part_id) for b, _k in (_safe(lambda w=who: jealousy_heat.beloveds(conn, w), ()) or ())}
    others = sorted(others, key=lambda c: (0 if c in bound_w else 1, c))
    cands = others + [r["id"] for r in wild_verbs._county_rangers(conn, str(rec.get("county_id") or ""), exclude=(p_id, part_id)) if r["id"] not in others]
    spotter, did = (cands[0] if (cands and _h01("hunt_slip_spot", rec["hunt_id"], pair_key, today) < 0.35) else ""), ""
    actor_lbl = "you" if p_id == _player_id(conn) else _char_name(conn, p_id)
    if spotter:
        did = deeds.record(conn, "concealment", p_id, partner_ids=(part_id,), place_id=str(rec.get("room_id") or rec.get("fort_id") or ""), fort_id=str(rec.get("fort_id") or ""),
                           county_id=str(rec.get("county_id") or ""), minute=now_min, facts=(f"hunt:{rec['hunt_id']}", "hunt_slip_away", f"spotter:{spotter}"), origin="hunts",
                           deed_id=f"deed_conceal_{_crc(f'{rec['hunt_id']}|{pair_key}|{today}')}") or ""
        if did: deeds.learn(conn, spotter, did, "saw", now_min, feel=True, queue=True)
        shows, betrays = virtues.DEED_VIRTUES.get("concealment", ((), ("Honest",)))
        virtues.judge(conn, spotter, p_id, shows, betrays, virtues.W_FIRSTHAND, "spotted slipping away on a hunt", deed_id=did)
        narr = f"As {actor_lbl} and {_char_name(conn, part_id)} slip back into camp, {_char_name(conn, spotter)} catches sight of you leaving the covert." if p_id == _player_id(conn) else f"As {actor_lbl} and {_char_name(conn, part_id)} slip back into camp, {_char_name(conn, spotter)} catches sight of them leaving the covert."
    else:
        for who in (p_id, part_id): _safe(lambda w=who: affect.comfort(conn, w, "company", now_min=now_min))
        _safe(lambda: drama_engine._bump_edge(conn, part_id, p_id, "OPINION_OF", 3))
        narr = f"Away from the horns and beaters, {actor_lbl} and {_char_name(conn, part_id)} share quiet words beneath the trees unseen."
    rec.setdefault("slipped", []).append(pair_key); save_state(conn, st)
    return {"ok": True, "spotted": bool(spotter), "spotter_cid": spotter, "spotter_name": _char_name(conn, spotter) if spotter else "", "deed_id": did, "narration": narr}
def warn_accident(conn, speaker_cid: str, target_cid: str, gathering_id: str = "") -> dict:
    s_id, t_id, today = str(speaker_cid or "").strip(), str(target_cid or "").strip(), _today_ord(conn)
    if not s_id or not t_id or _hunter_err(conn, s_id, today): return _err("invalid", thwarted=False, narration="")
    st = load_state(conn)
    rec = (st["hunts"].get(str(gathering_id)) if gathering_id else None) or _find_player_hunt(conn, st, t_id, today) or _find_player_hunt(conn, st, s_id, today)
    if not rec or rec.get("status") not in ("armed", "active") or rec.get("phase") == "done": return _err("no_hunt", thwarted=False, narration="")
    pl = rec.get("plot")
    if not isinstance(pl, dict) or not pl.get("plot_id") or pl.get("resolved") or (pl.get("target_id") and pl.get("target_id") != t_id):
        return {"ok": True, "thwarted": False, "narration": f"{_char_name(conn, s_id)} bids {_char_name(conn, t_id)} keep watch in the woods."}
    pl["resolved"], rec["plot_guarded"] = True, True
    save_state(conn, st); plots.set_state(conn, str(pl["plot_id"]), "exposed", now_min=_now_min(conn, today))
    return {"ok": True, "thwarted": True, "plot_id": str(pl["plot_id"]), "narration": f"Forewarned by {_char_name(conn, s_id)}, the hunters flush the hidden crossbowman from the covert."}
def arm_today(conn, day_ord, events=None) -> list[str]:
    d_ord, st, armed, dirty, est = int(day_ord), load_state(conn), [], False, _econ_ro(conn)
    for hid in sorted(st["hunts"]):
        rec = st["hunts"][hid]
        if rec.get("mode") != "grand" or rec.get("status") != "scheduled" or int(rec.get("day_ord") or 0) != d_ord: continue
        host, fid = str(rec["host_cid"]), str(rec.get("fort_id") or "")
        if _is_dead(conn, host) or _is_captive(conn, host, d_ord) or (fid and econ.is_fort_besieged(est, fid)):
            rec["status"], rec["phase"] = "cancelled", "done"; _finish_event(conn, rec, "cancelled", d_ord); dirty = True; continue
        party = [host] + _safe(lambda: [cg for g in (guests.load_state(conn).get("guests") or {}).values() if str(g.get("event_id") or "") == str(rec.get("event_id") or "") and g.get("status") in ("arrived", "accepted") and (cg := str(g.get("cid") or "")) and cg != host and not _is_dead(conn, cg) and not _is_captive(conn, cg, d_ord)], [])
        rec["party"], rec["status"], rec["phase"] = list(dict.fromkeys(party)), "armed", "muster"
        rec["building_id"], rec["room_id"] = ensure_hunt_ground(conn, rec); rec["plot"] = _find_active_plot(conn, list(dict.fromkeys(rec["party"] + list(rec.get("invitees") or ()))))
        _place_cast(conn, rec, include_player=False)
        if rec.get("event_id"): _safe(lambda eid=rec["event_id"], rm=rec["room_id"]: conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'open', e.room_id = $r", {"id": eid, "r": rm}))
        if isinstance(events, list): events.append(f"Horns sound beyond the gate: {rec['title']} is mustering today.")
        armed.append(hid); dirty = True
    if dirty: save_state(conn, st)
    return armed
def auto_settle_due(conn, day_ord, events=None) -> list[dict]:
    """Deterministically settle past-due hunts (`day_ord < int(day_ord)`). Pure `h01` parity: N daily == N-day jump."""
    d_ord, st, settled, est = int(day_ord), load_state(conn), [], _econ_ro(conn)
    due = sorted((r for r in st["hunts"].values() if r.get("status") in ("scheduled", "armed", "active") and int(r.get("day_ord") or 0) < d_ord), key=lambda r: (int(r.get("day_ord") or 0), str(r.get("hunt_id") or "")))
    if not due: return settled
    for rec in due:
        rday, hid, host, fid = int(rec["day_ord"]), str(rec["hunt_id"]), str(rec["host_cid"]), str(rec.get("fort_id") or "")
        now_min = rday * 1440 + 900; _unstash_cast(conn, rec)
        if rec.get("mode") == "grand" and rec.get("status") == "scheduled" and (fid and econ.is_fort_besieged(est, fid) or _is_dead(conn, host) or _is_captive(conn, host, rday)):
            rec["status"], rec["phase"] = "cancelled", "done"; _finish_event(conn, rec, "cancelled", rday)
            settled.append({"hunt_id": hid, "day_ord": rday, "quarry": "", "deed_id": "", "echo": "", "cancelled": True}); continue
        if not rec.get("settled"):
            rec["settled"] = True; rec["quarry"] = "boar" if _h01("hunt_settle_q", hid, rday) < 0.45 else "stag"; taken = _h01("hunt_settle_hit", hid, rday) < 0.78
            if not _is_dead(conn, host) and not _is_captive(conn, host, rday):
                _safe(lambda h=host, rd=rday: conditions.note_exertion(conn, h, rd))
                if taken and not rec.get("poaching"): rec["venison"] = _credit_venison(conn, rec, host, rday, poached=False)
                off_p = [c for c in sorted(rec.get("invitees") or ()) if c != host and not _is_dead(conn, c) and not _is_captive(conn, c, rday)]
                did, echo = _record_hunt_deed(conn, rec, now_min, "the_kill" if taken else "nothing_taken", partners_override=off_p); rec["deed_id"], rec["echo"] = did, echo
                if echo and isinstance(events, list): events.append(echo)
        rec["status"], rec["phase"] = "done", "done"; _finish_event(conn, rec, "resolved", rday)
        settled.append({"hunt_id": hid, "day_ord": rday, "quarry": rec.get("quarry", ""), "deed_id": rec.get("deed_id", ""), "echo": rec.get("echo", "")})
    save_state(conn, st); return settled
def active_context_for(conn, cid, room_id) -> dict | None:
    """Pure read for dialogue prompt & `deed_menu.py` when `cid` stands at an active/armed hunt."""
    c_id, r_id, today, st = str(cid or "").strip(), str(room_id or "").strip(), _today_ord(conn), load_state(conn)
    for hid in sorted(st.get("hunts") or ()):
        rec = st["hunts"][hid]
        if rec.get("status") not in ("armed", "active") or rec.get("phase") == "done" or int(rec.get("day_ord") or 0) != today: continue
        if (r_id and r_id in (rec.get("room_id"), rec.get("building_id"))) or (c_id and (c_id in (rec.get("host_cid"), *(rec.get("party") or ())) or (c_id in (rec.get("invitees") or ()) and _at_hunt_realm(conn, c_id, rec)))):
            pl = rec.get("plot") or {}
            ptgt = str(pl.get("target_id") or "") if isinstance(pl, dict) else ""
            pclue = {"detail": str(pl.get("clue_text") or ""), "target_cid": ptgt, "target_name": _char_name(conn, ptgt) if ptgt else ""} if (isinstance(pl, dict) and pl.get("clue_shown") and pl.get("clue_text") and not pl.get("resolved")) else ""
            pool = sorted((set(rec.get("party") or ()) | set(rec.get("invitees") or ())) - {c_id})
            return {"kind": "hunt", "gathering_id": hid, "host_cid": rec["host_cid"], "phase": rec["phase"], "title": rec.get("title", ""), "building_id": rec.get("building_id", ""),
                    "plot_clue": pclue, "partners": [c for c in pool if c and not _is_dead(conn, c)]}
    return None
