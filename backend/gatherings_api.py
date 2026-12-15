"""gatherings_api.py — HTTP router & bridge for Wave 3 Playable Hunts & Tournaments (OI-2615, OI-4677)."""
import importlib, inspect
from typing import List, Optional
from fastapi import APIRouter
from pydantic import BaseModel
import mainref

router, _conn = APIRouter(), None
GATHERING_VERBS = frozenset({"bestow_favour", "challenge_tilt", "propose_wager", "propose_slip_away", "warn_accident"})

def configure(conn):
    global _conn; _conn = conn

def _c():
    m = mainref.live_main()
    if m is not None and getattr(m, "conn", None) is not None: return m.conn
    try:
        import war_api; return getattr(war_api, "_conn", None) or _conn
    except Exception: return _conn

def _one(conn, q, p=None):
    if conn is None: return None
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None

def _pid(conn, m=None):
    m = m or mainref.live_main()
    try:
        p = m._moot_player_id() if (m is not None and hasattr(m, "_moot_player_id")) else None
        if p: return p
    except Exception: pass
    r = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    return str(r[0]) if r and r[0] else ""

def _locs(m=None):
    m = m or mainref.live_main()
    locs = getattr(m, "character_locations", None) if m is not None else None
    return locs if isinstance(locs, dict) else None

def _today_ord(conn):
    try: from db import drama_engine as de; return int(de.now_abs(conn)) // 1440
    except Exception:
        r = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        return r[0].toordinal() if r and r[0] else 0

def _mod(name: str):
    try: return importlib.import_module(f"db.{name}")
    except ImportError: return None

def _call(fn, conn, *pos, **kw):
    ps = list(inspect.signature(fn).parameters.values())
    hv, al = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in ps), {p.name for p in ps}
    return fn(conn, *pos, **{k: v for k, v in kw.items() if hv or k in al})

def is_alive(conn, cid: str) -> bool:
    if not conn or not cid: return False
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": str(cid)})
    return bool(r) and not bool(r[0])

def is_captive(conn, cid: str) -> bool:
    if not conn or not cid: return False
    try:
        from db import dungeon
        if dungeon.held(conn, cid) or dungeon.edge_of(conn, cid): return True
    except Exception: pass
    try:
        r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gaoled_until_day, 0)", {"c": str(cid)})
        return bool(r and int(r[0] or 0) > _today_ord(conn))
    except Exception: return False

def _guard_char(conn, cid: str, *, self_role: bool = True) -> str:
    if not cid: return "No player soul." if self_role else "Missing character."
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": str(cid)})
    if not r: return "No such soul."
    if r[0]: return "The dead cannot take part."
    if is_captive(conn, cid): return "You are held captive and cannot take part." if self_role else "That person is held captive."
    return ""

def _char_room(conn, cid: str, locs=None) -> str:
    if isinstance(locs, dict) and locs.get(cid): return str(locs[cid])
    r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(cid)})
    return str(r[0]) if r and r[0] else ""

def _fort_of(conn, loc_id: str) -> str:
    cur = str(loc_id or "")
    for _ in range(6):
        if not cur: return ""
        t = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.type", {"i": cur})
        if t and t[0] in ("Fortification", "Settlement"): return cur
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $i}) RETURN p.id ORDER BY p.id LIMIT 1", {"i": cur})
        cur = str(up[0]) if up and up[0] else ""
    return ""

def _same_or_inside(conn, child_id: str, parent_id: str) -> bool:
    if not child_id or not parent_id: return False
    if child_id == parent_id: return True
    cur = str(child_id)
    for _ in range(4):
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $i}) RETURN p.id ORDER BY p.id LIMIT 1", {"i": cur})
        cur = str(up[0]) if up and up[0] else ""
        if not cur: return False
        if cur == parent_id: return True
    return False

def _tourney_loc_err(conn, tm, pid: str, locs, tid: str = "") -> str:
    try:
        st = tm.state_for_player(conn, pid) or {}
        folio = st.get("folio") if isinstance(st.get("folio"), dict) else {}
        st_tid = str(st.get("tourney_id") or folio.get("tourney_id") or "")
        bid, tf = "", ""
        if tid and tid != st_tid and hasattr(tm, "_load"):
            rec = (tm._load(conn).get("tourneys") or {}).get(tid) or {}
            bid, tf = str(rec.get("building_id") or ""), str(rec.get("fort_id") or "")
        else:
            bid = str(st.get("building_id") or folio.get("building_id") or "")
            tf = str(st.get("fort_id") or folio.get("fort_id") or (_fort_of(conn, bid) if bid else ""))
        proom = _char_room(conn, pid, locs)
        if not proom or (bid and _same_or_inside(conn, proom, bid)): return ""
        if tf and _fort_of(conn, proom) != tf:
            return "You must be at the tournament grounds to do that."
    except Exception: pass
    return ""

def _bump_matters():
    try: from db import matters; matters.bump_epoch()
    except Exception: pass

def _norm_state(res, kind: str) -> dict:
    out = dict(res) if isinstance(res, dict) else {}
    live = bool(out.get("live") if "live" in out else out.get("active", False))
    out["live"] = out["active"] = live
    out.setdefault("kind", kind); out.setdefault("phase", "none" if not live else "open")
    return out

def active_gathering_context(conn, cid: str, room_id: str = "") -> Optional[dict]:
    if not conn or not cid: return None
    for kind, mod_name in (("tournament", "tournaments"), ("hunt", "hunts")):
        mod = _mod(mod_name)
        if mod is None or not hasattr(mod, "active_context_for"): continue
        try: ctx = mod.active_context_for(conn, cid, room_id or _char_room(conn, cid))
        except Exception as exc:
            print(f"[gatherings] {mod_name}.active_context_for skipped: {exc}"); ctx = None
        if isinstance(ctx, dict) and ctx:
            out = dict(ctx); out.setdefault("kind", kind); return out
    return None

def room_gathering_view(conn, pid: str, room_id: str) -> Optional[dict]:
    ctx = active_gathering_context(conn, pid, room_id)
    if not ctx: return None
    kind = str(ctx.get("kind") or "tournament")
    gid = str(ctx.get("id") or ctx.get("gathering_id") or ctx.get("tourney_id") or ctx.get("hunt_id") or "")
    title = str(ctx.get("title") or ("Tournament at the Lists" if kind == "tournament" else "Hunting Party"))
    cap = is_captive(conn, pid)
    return {"kind": kind, "id": gid, "title": title, "phase": str(ctx.get("phase") or ""),
            "building_id": str(ctx.get("building_id") or room_id or ""),
            "can_join": bool(ctx.get("can_join", True)) and (not cap) and is_alive(conn, pid),
            "prompt_text": str(ctx.get("prompt_text") or (f"{title} is under way at the lists." if kind == "tournament" else f"{title} is gathering here.")),
            "captive": cap}

def chip_menu_block(conn, pid: str, open_cids, room_id: str, name_fn) -> Optional[dict]:
    if not conn or not pid or not open_cids or is_captive(conn, pid) or not is_alive(conn, pid): return None
    from db import deed_menu as _dm_gp
    g = _dm_gp.gathering_parley_options(conn, pid, open_cids, room_id=room_id or "")
    if not isinstance(g, dict) or g.get("kind") not in ("tournament", "hunt"): return None
    mk = lambda ids: [{"cid": c, "name": name_fn(c) or "them"} for c in (ids or ())]
    return {"kind": g["kind"], "gathering_id": g["gathering_id"],
            "tourney_id": g["gathering_id"] if g["kind"] == "tournament" else "", "phase": g["phase"],
            "plot_clue": bool(g.get("plot_clue")), "favour_targets": mk(g.get("favour_targets")),
            "tilt_targets": mk(g.get("tilt_targets")), "wager_targets": mk(g.get("wager_picks")),
            "slip_targets": mk(g.get("slip_targets") if "slip_targets" in g else (open_cids if g.get("can_slip_away") else ())),
            "warn_targets": mk(g.get("warn_targets"))}

def dispatch_gathering_act(conn, speaker_cid: str, act: dict, *, player_id: str = "", locations=None) -> dict:
    verb = str((act or {}).get("verb") or "")
    gid = str((act or {}).get("gathering_id") or (act or {}).get("tourney_id") or (act or {}).get("hunt_id") or "")
    tid = str((act or {}).get("target_id") or (act or {}).get("target") or "")
    tm, hm = _mod("tournaments"), _mod("hunts")
    if verb == "bestow_favour" and tm and tid: return dict(tm.bestow_favour(conn, speaker_cid, tid, gid) or {})
    if verb == "challenge_tilt" and tm and tid: return dict(tm.challenge_tilt(conn, speaker_cid, tid, gid, outrance=bool(act.get("outrance"))) or {})
    if verb == "propose_wager" and tm:
        pick, opp, amt = str(act.get("pick_id") or act.get("pick") or ""), str(act.get("opponent_cid") or player_id or ""), int(act.get("amount") or 0)
        if pick and opp and amt >= 1: return dict(tm.place_wager(conn, speaker_cid, opp, pick, amt, gid) or {})
    if verb == "propose_slip_away" and hm:
        partner = str(act.get("partner_cid") or tid or player_id or "")
        if partner: return dict(_call(hm.slip_away, conn, speaker_cid, partner, locations=locations) or {})
    if verb == "warn_accident" and tid:
        if act.get("gathering_kind") == "hunt":
            fn = getattr(hm, "warn_accident", None) if hm else None
        else:
            fn = getattr(tm, "warn_accident", None) if tm else None
        if fn: return dict(fn(conn, speaker_cid, tid, gid) or {})
    return {"ok": False, "reason": "gathering unavailable"}

class HuntStartBody(BaseModel):
    mode: str = "local"; site_id: Optional[str] = ""; fort_id: Optional[str] = ""
    companion_cids: List[str] = []; day_ord: Optional[int] = 0; guest_ids: List[str] = []
class GatheringActBody(BaseModel): action: str; words: Optional[str] = ""
class HuntSlipAwayBody(BaseModel): partner_cid: str
class TourneyProclaimBody(BaseModel): tier: str = "local"; day_ord: int = 0; guest_ids: List[str] = []; prize_d: Optional[int] = None
class TourneyEnterBody(BaseModel): tourney_id: str = ""
class TourneyInviteAnswerBody(BaseModel): tourney_id: str; accept: bool
class TourneyFavourBody(BaseModel): contender_cid: str; tourney_id: Optional[str] = ""
class TourneyWagerBody(BaseModel): opponent_cid: str; pick_cid: str; stake_d: int; tourney_id: Optional[str] = ""

@router.get("/api/hunts/state")
def hunts_state():
    conn, hm = _c(), _mod("hunts")
    if conn is None or hm is None: return {"live": False, "active": False, "kind": "hunt", "phase": "none", "reason": "hunts unavailable"}
    pid = _pid(conn)
    return _norm_state(hm.state_for_player(conn, pid), "hunt") if pid else _norm_state({}, "hunt")

@router.get("/api/hunts/options")
def hunts_options(site_id: str = "", fort_id: str = ""):
    conn, hm = _c(), _mod("hunts")
    if conn is None or hm is None: return {"ok": False, "reason": "hunts unavailable"}
    pid = _pid(conn)
    return dict(hm.options(conn, pid, site_id=site_id or "", fort_id=fort_id or "") or {}) if pid else {"ok": False, "reason": "no player soul"}

@router.post("/api/hunts/start")
def hunts_start(body: HuntStartBody):
    conn, m, hm = _c(), mainref.live_main(), _mod("hunts")
    if conn is None or hm is None: return {"ok": False, "reason": "hunts unavailable"}
    pid = _pid(conn, m); err = _guard_char(conn, pid)
    if err: return {"ok": False, "reason": err}
    if body.mode not in ("local", "grand"): return {"ok": False, "reason": "Unknown hunt mode."}
    res = dict(_call(hm.start_hunt, conn, pid, body.mode, site_id=body.site_id or "", fort_id=body.fort_id or "",
                     companion_cids=tuple(body.companion_cids or ()), day_ord=int(body.day_ord or 0),
                     guest_ids=tuple(body.guest_ids or ()), locations=_locs(m)) or {})
    if res.get("ok"): _bump_matters()
    return res

@router.post("/api/hunts/act")
def hunts_act(body: GatheringActBody):
    conn, m, hm = _c(), mainref.live_main(), _mod("hunts")
    if conn is None or hm is None: return {"ok": False, "reason": "hunts unavailable"}
    pid = _pid(conn, m); err = _guard_char(conn, pid)
    if err: return {"ok": False, "reason": err, "line": err}
    return dict(_call(hm.act, conn, pid, body.action, body.words or "", locations=_locs(m)) or {})

@router.post("/api/hunts/slip_away")
def hunts_slip_away(body: HuntSlipAwayBody):
    conn, m, hm = _c(), mainref.live_main(), _mod("hunts")
    if conn is None or hm is None: return {"ok": False, "reason": "hunts unavailable"}
    pid, locs = _pid(conn, m), _locs(m)
    err = _guard_char(conn, pid) or ("Cannot slip away alone." if body.partner_cid == pid else _guard_char(conn, body.partner_cid, self_role=False))
    if err: return {"ok": False, "reason": err}
    pr, tr = _char_room(conn, pid, locs), _char_room(conn, body.partner_cid, locs)
    if pr and tr and pr != tr and not (_same_or_inside(conn, pr, tr) or _same_or_inside(conn, tr, pr)):
        return {"ok": False, "reason": "You must be together on the hunt to slip away."}
    return dict(_call(hm.slip_away, conn, pid, body.partner_cid, locations=locs) or {})

@router.get("/api/tournaments/state")
def tournaments_state():
    conn, tm = _c(), _mod("tournaments")
    if conn is None or tm is None: return {"live": False, "active": False, "kind": "tournament", "phase": "none", "folio": None, "reason": "tournaments unavailable"}
    pid = _pid(conn)
    return _norm_state(tm.state_for_player(conn, pid), "tournament") if pid else _norm_state({"folio": None}, "tournament")

@router.get("/api/tournaments/options")
def tournaments_options(guest_ids: str = ""):
    conn, tm = _c(), _mod("tournaments")
    if conn is None or tm is None: return {"ok": False, "reason": "tournaments unavailable"}
    pid = _pid(conn)
    gids = [g.strip() for g in (guest_ids or "").split(",") if g.strip()]
    return dict(_call(tm.options, conn, pid, guest_ids=gids) or {}) if pid else {"ok": False, "reason": "no player soul"}

@router.post("/api/tournaments/proclaim")
def tournaments_proclaim(body: TourneyProclaimBody):
    conn, m, tm = _c(), mainref.live_main(), _mod("tournaments")
    if conn is None or tm is None: return {"ok": False, "reason": "tournaments unavailable", "lines": []}
    pid = _pid(conn, m); err = _guard_char(conn, pid)
    if err: return {"ok": False, "reason": err, "lines": []}
    res = dict(_call(tm.proclaim, conn, pid, body.tier, day_ord=int(body.day_ord or 0),
                     guest_ids=tuple(body.guest_ids or ()), prize_d=body.prize_d) or {})
    res.setdefault("lines", [])
    if res.get("ok"): _bump_matters()
    return res

@router.post("/api/tournaments/enter")
def tournaments_enter(body: TourneyEnterBody):
    conn, m, tm = _c(), mainref.live_main(), _mod("tournaments")
    if conn is None or tm is None: return {"ok": False, "reason": "tournaments unavailable"}
    pid, locs = _pid(conn, m), _locs(m)
    err = _guard_char(conn, pid) or _tourney_loc_err(conn, tm, pid, locs, body.tourney_id or "")
    if err: return {"ok": False, "reason": err}
    return dict(_call(tm.enter_lists, conn, pid, body.tourney_id or "", locations=locs) or {})

@router.post("/api/tournaments/invite_answer")
def tournaments_invite_answer(body: TourneyInviteAnswerBody):
    conn, m, tm = _c(), mainref.live_main(), _mod("tournaments")
    if conn is None or tm is None: return {"ok": False, "reason": "tournaments unavailable"}
    pid = _pid(conn, m); err = _guard_char(conn, pid)
    if err: return {"ok": False, "reason": err}
    res = dict(tm.answer_invite(conn, pid, body.tourney_id, bool(body.accept)) or {})
    if res.get("ok"): _bump_matters()
    return res

@router.post("/api/tournaments/act")
def tournaments_act(body: GatheringActBody):
    conn, m, tm = _c(), mainref.live_main(), _mod("tournaments")
    if conn is None or tm is None: return {"ok": False, "reason": "tournaments unavailable"}
    pid, locs = _pid(conn, m), _locs(m)
    err = _guard_char(conn, pid) or _tourney_loc_err(conn, tm, pid, locs)
    if err: return {"ok": False, "reason": err, "line": err}
    return dict(_call(tm.act, conn, pid, body.action, body.words or "", locations=locs) or {})

@router.post("/api/tournaments/favour")
def tournaments_favour(body: TourneyFavourBody):
    conn, m, tm = _c(), mainref.live_main(), _mod("tournaments")
    if conn is None or tm is None: return {"ok": False, "reason": "tournaments unavailable"}
    pid, locs = _pid(conn, m), _locs(m)
    err = _guard_char(conn, pid) or _guard_char(conn, body.contender_cid, self_role=False) or _tourney_loc_err(conn, tm, pid, locs, body.tourney_id or "")
    if err: return {"ok": False, "reason": err}
    return dict(tm.bestow_favour(conn, pid, body.contender_cid, body.tourney_id or "") or {})

@router.post("/api/tournaments/wager")
def tournaments_wager(body: TourneyWagerBody):
    conn, m, tm = _c(), mainref.live_main(), _mod("tournaments")
    if conn is None or tm is None: return {"ok": False, "reason": "tournaments unavailable"}
    pid, locs = _pid(conn, m), _locs(m)
    err = (_guard_char(conn, pid) or ("Cannot wager against yourself." if body.opponent_cid == pid else _guard_char(conn, body.opponent_cid, self_role=False))
           or _guard_char(conn, body.pick_cid, self_role=False) or ("Stake must be at least 1d." if int(body.stake_d or 0) < 1 else "")
           or _tourney_loc_err(conn, tm, pid, locs, body.tourney_id or ""))
    if err: return {"ok": False, "reason": err}
    return dict(tm.place_wager(conn, pid, body.opponent_cid, body.pick_cid, int(body.stake_d), body.tourney_id or "") or {})
