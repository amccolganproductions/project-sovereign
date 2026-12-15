"""swearing_api.py — HTTP surface and parley bridge for the Swearing of Fealty
and Coronation (Epic A, phase A9).

Mirrors the moot's formal-register handlers in main.py (_moot_run_turn,
/api/moot/convene, /api/moot/proceed, /api/moot/doom, /api/moot/adjourn),
reaching the live main module through mainref.live_main().

Endpoints:
  GET  /api/swearing/state    -> swearing.state(...) + {live}
  POST /api/swearing/convene  -> seat the formal register (mode swearing), admit present swearers
  POST /api/swearing/proceed  -> pop next swearer, voice via oath_directive (or narrate), apply_oath
  POST /api/swearing/answer   -> swearing.answer(choice) + fixed narration
  POST /api/swearing/close    -> swearing.close + CLOSE_NARRATION, end parley & release hall
"""
import functools
import json
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import mainref
import parley_session as ps
import swearing_prompts as sp

router = APIRouter()
_conn = None

WAIT_GRACE_MIN = 30

_CLOSED_STATES = frozenset({"resolved", "lapsed", "closed", "done", "cancelled"})


def configure(conn):
    global _conn
    _conn = conn


def _live_main():
    return mainref.live_main()


def _c():
    m = _live_main()
    if m is not None and getattr(m, "conn", None) is not None:
        return m.conn
    try:
        import war_api
        if getattr(war_api, "_conn", None) is not None:
            return war_api._conn
    except Exception:
        pass
    return _conn


def _player_lane(fn):
    """Player-facing generation door (mirrors main._player_lane)."""
    @functools.wraps(fn)
    def _wrapped(*a, **kw):
        with ps.player_lane():
            return fn(*a, **kw)
    return _wrapped


class SwearingConveneBody(BaseModel):
    force: Optional[bool] = False
    ev_id: Optional[str] = None


class SwearingAnswerBody(BaseModel):
    choice: str = ""
    cid: Optional[str] = None
class CoronationFeastBody(BaseModel):
    tier: str = "grand"; confirm_dearth: Optional[bool] = False
class HomageSwearBody(BaseModel):
    method: str = "court_ride"; liege_cid: Optional[str] = None


# ---------------------------------------------------------------------------
# small graph & main helpers
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    if conn is None:
        return []
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    if conn is None:
        return None
    res = conn.execute(query, params or {})
    return res.get_next() if res.has_next() else None


def _player_id(conn, m=None):
    m = m or _live_main()
    if m is not None and hasattr(m, "_moot_player_id"):
        try:
            pid = m._moot_player_id()
            if pid:
                return pid
        except Exception:
            pass
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def _name_of(conn, cid, masked=False, m=None):
    if not cid:
        return ""
    m = m or _live_main()
    if m is not None and hasattr(m, "_moot_name"):
        try:
            nm = m._moot_name(cid, masked=masked)
            if nm:
                return nm
        except Exception:
            pass
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                   {"id": str(cid)})
        return (row[0] if row and row[0] else "") or "someone"
    except Exception:
        return "someone"


def _now_abs(conn):
    try:
        from db import drama_engine as de
        return int(de.now_abs(conn))
    except Exception:
        return 0


def _locations(m=None):
    m = m or _live_main()
    if m is not None:
        locs = getattr(m, "character_locations", None)
        if isinstance(locs, dict):
            return locs
    return {}


def _narrate(conn, m, fmt):
    """Record one fixed narration line on session_history (true names) and
    return the player-facing line (masked names), mirroring main._moot_narrate."""
    m = m or _live_main()
    if m is not None and hasattr(m, "_moot_narrate"):
        try:
            return m._moot_narrate(fmt)
        except Exception:
            pass
    true_line = fmt(lambda c: _name_of(conn, c, False, m))
    shown = fmt(lambda c: _name_of(conn, c, True, m))
    try:
        if m is not None and hasattr(m, "session_history"):
            m.session_history.append(("The hall", true_line))
    except Exception:
        pass
    return shown


def _parse_detail(raw):
    if isinstance(raw, dict):
        return dict(raw)
    try:
        d = json.loads(raw or "{}")
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


def _event_row(conn, ev_id):
    if not ev_id:
        return None
    row = _one(
        conn,
        "MATCH (e:EventNode {id: $id}) "
        "RETURN e.id, e.type, e.fort_id, e.room_id, e.room_name, "
        "       e.subject_id, e.abs_minute, e.duration_min, e.state, e.detail",
        {"id": str(ev_id)},
    )
    if not row:
        return None
    eid, etype, fort_id, rid, rname, subj, abs_min, dur, state, detail = row
    det = _parse_detail(detail)
    abs_m = int(abs_min or 0)
    dur_m = int(dur or 120)
    return {
        "id": eid,
        "type": etype or "swearing",
        "fort_id": fort_id or "",
        "room_id": rid or det.get("room_id") or (det.get("venue") or {}).get("id") or "",
        "room_name": rname or det.get("room_name") or (det.get("venue") or {}).get("name") or "Great Hall",
        "subject_id": subj or det.get("lord_id") or det.get("ruler_cid") or "",
        "abs_minute": abs_m,
        "duration_min": dur_m,
        "ends_abs": abs_m + dur_m,
        "state": state or "scheduled",
        "detail": det,
    }


def _find_ceremony_event(conn, *, ev_id=None, room_id=None, fort_id=None,
                         pid=None, now_min=None, today_only=False):
    """Find the active or today's swearing/coronation EventNode."""
    if ev_id:
        ev = _event_row(conn, ev_id)
        if ev:
            return ev
    if ps.formal_is_swearing():
        live_ev_id = ((ps.swearing_state() or {}).get("ev_id")
                      or (ps.formal_state() or {}).get("ev_id"))
        if live_ev_id:
            ev = _event_row(conn, live_ev_id)
            if ev:
                return ev
    try:
        from db import swearing as sw_mod
        types = list(getattr(sw_mod, "TYPES", ("swearing", "coronation")))
    except Exception:
        types = ["swearing", "coronation"]
    rows = _rows(
        conn,
        "MATCH (e:EventNode) WHERE e.type IN $types "
        "RETURN e.id, e.type, e.fort_id, e.room_id, e.room_name, "
        "       e.subject_id, e.abs_minute, e.duration_min, e.state, e.detail "
        "ORDER BY e.abs_minute, e.id",
        {"types": types},
    )
    now = int(now_min if now_min is not None else _now_abs(conn))
    today_ord = now // 1440 if now else None
    candidates = []
    for r in rows:
        ev = _event_row(conn, r[0])
        if not ev:
            continue
        if ev["state"] in _CLOSED_STATES:
            continue
        phase = str((ev["detail"] or {}).get("phase") or "").lower()
        if phase in _CLOSED_STATES:
            continue
        if pid and ev["subject_id"] and ev["subject_id"] != pid:
            continue
        if room_id and ev["room_id"] and ev["room_id"] != room_id:
            continue
        if fort_id and ev["fort_id"] and ev["fort_id"] != fort_id:
            continue
        if today_only and today_ord is not None and ev["abs_minute"]:
            ev_ord = ev["abs_minute"] // 1440
            if ev_ord != today_ord and not (ev["abs_minute"] <= now < ev["ends_abs"]):
                continue
        candidates.append(ev)
    if not candidates:
        return None
    return candidates[0]


def _resolve_person(conn, val, fallback_cid=None):
    """Normalize a lord/regent entry (dict, cid string, or name string) -> (cid, name)."""
    if isinstance(val, dict):
        cid = str(val.get("cid") or val.get("id") or fallback_cid or "")
        name = str(val.get("name") or "") or (_name_of(conn, cid) if cid else "")
        return cid, name
    if isinstance(val, str) and val:
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": val})
        if row and row[0]:
            return val, str(row[0])
        return str(fallback_cid or ""), val
    if fallback_cid:
        return str(fallback_cid), _name_of(conn, fallback_cid)
    return "", ""


def _officiant_name(conn, ev):
    """Name the church head or court chaplain anointing a King at a coronation."""
    det = (ev or {}).get("detail") or {}
    if det.get("officiant_name"):
        return str(det["officiant_name"])
    if det.get("officiant_id") or det.get("officiant"):
        ocid = str(det.get("officiant_id") or det.get("officiant"))
        nm = _name_of(conn, ocid)
        if nm and nm != "someone":
            return nm
    fort_id = (ev or {}).get("fort_id") or ""
    try:
        from db import clergy_gen
        county = clergy_gen._county_above(conn, fort_id) if fort_id else None
        if county:
            town = clergy_gen._county_town(conn, county)
            if town:
                bp = clergy_gen.bishop_of(conn, town[0])
                if bp:
                    return _name_of(conn, bp)
            ch = clergy_gen.church_head_of(conn, county)
            if ch:
                return _name_of(conn, ch)
    except Exception:
        pass
    return "The archbishop"


def _build_state(conn, ev_id=None):
    """Compose the client's SwearingState payload (`swearing.state` + `{live}`)."""
    from db import swearing as sw_mod
    live = bool(ps.formal_is_swearing())
    if not ev_id:
        if live:
            ev_id = ((ps.swearing_state() or {}).get("ev_id")
                     or (ps.formal_state() or {}).get("ev_id"))
        if not ev_id:
            m = _live_main()
            pid = _player_id(conn, m)
            locs = _locations(m)
            proom = locs.get(pid) if pid else None
            ev = _find_ceremony_event(conn, room_id=proom, pid=pid)
            if not ev and pid:
                ev = _find_ceremony_event(conn, pid=pid)
            ev_id = ev["id"] if ev else ""
    if not ev_id:
        return {"live": False}
    try:
        st = dict(sw_mod.state(conn, ev_id) or {})
    except Exception as exc:
        print(f"[swearing] state read failed for {ev_id}: {exc}")
        st = {"ev_id": ev_id}
    if not st:
        return {"live": False}
    ev_live = bool(
        live and ((ps.swearing_state() or {}).get("ev_id") in ("", ev_id))
    )
    st["live"] = ev_live
    st.setdefault("ev_id", ev_id)
    roster = st.get("roster") or []
    if st.get("current") is None and roster:
        for m_item in roster:
            if isinstance(m_item, dict) and m_item.get("verdict") and not m_item.get("answered"):
                st["current"] = m_item.get("cid")
                break
    return st


# ---------------------------------------------------------------------------
# room_view helper (called from main.py's /api/room)
# ---------------------------------------------------------------------------

def _swearing_rise_check(conn, player_room, pid, now):
    """Rise a live swearing ceremony if the EventNode has already closed or the
    lord has left the hall past the 30-min excused grace / end of the window."""
    if not ps.formal_is_swearing():
        return
    try:
        from db import swearing as sw_mod
        f_st = ps.formal_state() or {}
        ev_id = ((ps.swearing_state() or {}).get("ev_id")
                 or f_st.get("ev_id") or "")
        hall_room = f_st.get("room_id") or ""
        ev = _event_row(conn, ev_id) if ev_id else None
        if ev and (ev["state"] in _CLOSED_STATES
                   or str((ev.get("detail") or {}).get("phase") or "").lower() in _CLOSED_STATES):
            if hall_room:
                try:
                    from db import council_session as cs_r
                    cs_r.release_the_hall(conn, hall_room)
                except Exception:
                    pass
            ps.set_formal(False)
            return
        m = _live_main()
        if (not hall_room or not player_room or player_room == hall_room) and (
                ps.lord_at_board(m, pid)
                if (m is not None and pid in getattr(m, "character_locations", {}))
                else bool(hall_room and player_room == hall_room
                          and not ps.excused_in_hall())):
            if ps.formal_excused_at() is not None:
                ps.set_excused(None)
            return
        ex = f_st.get("excused_at")
        if ex is None:
            ps.set_excused(now)
            ex = now
        ends = int(f_st.get("ends_abs") or 0)
        if not ((ends and now >= ends) or now >= int(ex) + WAIT_GRACE_MIN):
            return
        if ev_id:
            try:
                sw_mod.close(conn, ev_id, mechanical=True)
            except Exception:
                pass
        if hall_room:
            try:
                from db import council_session as cs_r
                cs_r.release_the_hall(conn, hall_room)
            except Exception:
                pass
        ps.set_formal(False)
    except Exception as exc:
        print(f"[swearing] rise check skipped: {exc}")


def room_view(conn, player_room, pid=None, now_min=None):
    """The `swearing` field of /api/room: `{ev_id, type, hour, can_convene}`
    (plus `live` and `room_name`) when today's ceremony stands in `player_room`,
    or None."""
    if not conn or not player_room:
        return None
    m = _live_main()
    pid = pid or _player_id(conn, m)
    now = int(now_min if now_min is not None else _now_abs(conn))
    _swearing_rise_check(conn, player_room, pid, now)
    if ps.formal_is_swearing() and ps.formal_room() == player_room:
        ev_id = ((ps.swearing_state() or {}).get("ev_id")
                 or (ps.formal_state() or {}).get("ev_id") or "")
        ev = _event_row(conn, ev_id) if ev_id else None
        ev_type = (ev or {}).get("type") or "swearing"
        abs_m = int((ev or {}).get("abs_minute") or 0)
        hour = (abs_m % 1440) // 60 if abs_m else 10
        return {
            "ev_id": ev_id,
            "type": ev_type,
            "hour": hour,
            "can_convene": True,
            "live": True,
            "room_name": (ev or {}).get("room_name") or "Great Hall",
        }
    other_formal = bool(ps.formal_live() and not ps.formal_is_swearing())
    try:
        from db import swearing as sw_mod
        if hasattr(sw_mod, "ceremony_at_room"):
            here = sw_mod.ceremony_at_room(conn, player_room, now_min=now)
            if here:
                return {
                    "ev_id": here["ev_id"],
                    "type": here.get("type") or "swearing",
                    "hour": int(here.get("hour") if here.get("hour") is not None else 10),
                    "can_convene": bool(here.get("can_convene") and not other_formal),
                    "live": False,
                    "room_name": here.get("room_name") or "Great Hall",
                }
    except Exception:
        pass
    ev = _find_ceremony_event(
        conn, room_id=player_room, pid=pid, now_min=now, today_only=True
    )
    if not ev:
        return None
    abs_m = int(ev.get("abs_minute") or 0)
    hour = (abs_m % 1440) // 60 if abs_m else 10
    can_convene = bool(now >= (abs_m - 30) and not other_formal)
    return {
        "ev_id": ev["id"],
        "type": ev["type"],
        "hour": hour,
        "can_convene": can_convene,
        "live": False,
        "room_name": ev.get("room_name") or "Great Hall",
    }


# ---------------------------------------------------------------------------
# turn helper (mirrors main._moot_run_turn)
# ---------------------------------------------------------------------------

def _absent_reason(conn, m, cid, hall_room, ceremony_fort=""):
    """'' when `cid` stands in `hall_room` ready to speak; else 'dead', 'asleep',
    'busy', 'walking' (in this fort, on the way), or 'away' (not in the fort)."""
    if not cid:
        return "away"
    m = m or _live_main()
    if m is not None and hasattr(m, "_court_absent_reason"):
        base = m._court_absent_reason(cid, hall_room)
    else:
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.is_dead, false)", {"id": cid})
        if not row or row[0]:
            return "dead"
        locs = _locations(m)
        if locs and hall_room and locs.get(cid) != hall_room:
            base = "away"
        else:
            base = ""
    if not base:
        return ""
    if base in ("dead", "asleep"):
        return base
    locs = _locations(m)
    cur_room = locs.get(cid)
    if not cur_room:
        return "away"
    try:
        from db import dungeon as _dng
        if _dng.edge_of(conn, cid):
            return "away"           # held prisoner: he swears by letter, if ever
    except Exception:
        pass
    try:
        from db import idle_engine as _ie
        if cid in getattr(_ie, "_goto_state", {}):
            return "walking"
        if ceremony_fort and _ie.fort_of_room(conn, cur_room) == ceremony_fort:
            return "walking" if base == "away" else base
    except Exception:
        pass
    return "away"


def _run_swearer_turn(conn, m, cid, scene_note):
    """Run ONE turn for `cid` with `scene_note` on the volatile seam, no bid
    round (mirrors main._moot_run_turn). Returns the chat-shaped payload, or
    None when the model is down or the soul cannot speak."""
    import parley_turn as pt
    m = m or _live_main()
    if m is None:
        return None
    ai_client = getattr(m, "ai_client", None)
    llama_ok = getattr(m, "_llama_answers", None)
    if ai_client is None or (callable(llama_ok) and not llama_ok()):
        return None
    if cid not in getattr(m, "active_parley_members", set()):
        if hasattr(m, "_admit_to_parley"):
            m._admit_to_parley(cid, why="you were called forward to swear fealty")
        else:
            m.active_parley_members.add(cid)
    player, npcs = m._parley_cast(conn)
    winner = next((n for n in npcs if n["id"] == cid), None)
    if winner is None:
        return None
    npc_dict = {n["id"]: n for n in npcs}
    all_chars = [player] + npcs
    turn = pt.resolve_turn(
        m, conn, ai_client, player, npcs, npc_dict,
        all_chars, winner,
        {"bid": 8, "raw_bid": 8, "interrupt": False, "motive": ""},
        actor=None, source_text="", trade_side_effects=False,
        full_brackets=True, scan_prefix="", player_whisper_gate=True,
        sniff_acts=False, tag="swearing", scene_note=scene_note,
    )
    # Keep seated swearers from being evicted by the 7-turn silence counter.
    try:
        for scid in ps.formal_seated() or ():
            m.turns_since_last_speech[scid] = 0
    except Exception:
        pass
    fallback = getattr(m, "FALLBACK_SPEECH", "")
    if fallback and (turn.get("speech") or "").strip() == fallback:
        try:
            hist = getattr(m, "session_history", None)
            if hist and fallback in str(hist[-1][1]):
                hist.pop()
        except Exception:
            pass
        return None
    if hasattr(m, "_moot_turn_payload"):
        return m._moot_turn_payload(player, turn, winner)
    return {"spoke": True, "ended": False, "turn": turn}


# ---------------------------------------------------------------------------
# HTTP endpoints
# ---------------------------------------------------------------------------

@router.get("/api/swearing/state")
def swearing_state_ep(ev_id: Optional[str] = None):
    conn = _c()
    return _build_state(conn, ev_id=ev_id)


@router.post("/api/swearing/convene")
@_player_lane
def swearing_convene(req: Optional[SwearingConveneBody] = None):
    """Seat the formal register in mode 'swearing' (queue = roster) and admit
    present swearers in the great hall to the parley."""
    from db import swearing as sw_mod
    conn = _c()
    m = _live_main()
    force = bool(getattr(req, "force", False))
    asked_ev_id = getattr(req, "ev_id", None) or None
    if ps.formal_live() and not ps.formal_is_swearing():
        raise HTTPException(status_code=409,
                            detail="A sitting is already in session.")
    pid = _player_id(conn, m)
    locs = _locations(m)
    proom = locs.get(pid) if pid else None

    # Idempotent resume when a swearing is already live (reload or returning to the hall).
    if ps.formal_is_swearing():
        # read BEFORE the rejoin ends it: an excused lord was in another talk
        _was_excused = ps.formal_excused_at() is not None
        ps.rejoin_board()
        live_ev_id = ((ps.swearing_state() or {}).get("ev_id")
                      or (ps.formal_state() or {}).get("ev_id") or "")
        rid = ps.formal_room() or proom or ""
        seated_cids = list(ps.formal_seated() or ())
        if m is not None:
            present_cids = [c for c in seated_cids if not rid or locs.get(c) == rid]
            _new_sw = set(present_cids) | ({pid} if pid and (not rid or proom == rid) else set())
            if _was_excused or set(m.active_parley_members) != _new_sw \
                    or m.parley_pending_opener or m.parley_seek_context:
                # the swearing takes over another talk: seeded like every other
                # (review N8/C9) - never on an idempotent reload of this one.
                # The same souls are no proof it is the same talk (round 3, N3):
                # a swearer who walked up to the excused lord had a talk of her
                # own, its epoch, its seek state and its entry reasons.
                m.parley_entry_reason.clear()
                m.parley_bystander_note.clear()
                m._reset_parley_round_state()
                for c in present_cids:
                    m.parley_entry_reason[c] = "you were called to the swearing of fealty"
            m.active_parley_members = _new_sw
            for c in seated_cids:
                m.turns_since_last_speech.setdefault(c, 0)
        try:
            conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
        except Exception:
            pass
        st = _build_state(conn, ev_id=live_ev_id)
        roster = st.get("roster") or []
        first_m = next((r for r in roster if not rid or locs.get(r.get("cid")) == rid),
                       roster[0] if roster else None)
        first = ({"cid": first_m["cid"],
                  "name": first_m.get("name") or _name_of(conn, first_m["cid"], False, m)}
                 if first_m else ({"cid": pid, "name": _name_of(conn, pid, False, m)} if pid else None))
        return {
            "convened": True,
            "ev_id": live_ev_id,
            "type": st.get("type") or "swearing",
            "first": first,
            "narrations": [],
            "narration": None,
            "roster": m.parley_roster_payload(pid) if (m is not None and pid and hasattr(m, "parley_roster_payload")) else [],
            "swearing": st,
        }

    fort = None
    if proom:
        try:
            from db import idle_engine as ie_c
            fort = ie_c.fort_of_room(conn, proom)
        except Exception:
            fort = None
    now_min = _now_abs(conn)
    ev = _find_ceremony_event(
        conn,
        ev_id=asked_ev_id,
        room_id=(None if force else proom),
        fort_id=(fort if not asked_ev_id else None),
        pid=pid,
        now_min=now_min,
        today_only=not (force or asked_ev_id),
    )
    if not ev and pid:
        ev = _find_ceremony_event(conn, ev_id=asked_ev_id, pid=pid, now_min=now_min)
    if not ev:
        raise HTTPException(status_code=409,
                            detail="No swearing of fealty is gathering here.")
    ev_id = ev["id"]
    rid = ev["room_id"] or proom or ""
    rname = ev["room_name"] or "Great Hall"
    fort = ev["fort_id"] or fort or ""
    abs_min = int(ev["abs_minute"] or 0)
    ends = int(ev["ends_abs"] or (now_min + 120))
    venue = (ev.get("detail") or {}).get("venue") or {}
    is_cathedral = isinstance(venue, dict) and venue.get("kind") == "cathedral"
    if rid and proom and proom != rid:
        from db import liege_homage as _lh
        if is_cathedral and _lh.matches_cathedral_room(conn, proom, venue):
            rid = proom; conn.execute("MATCH (e:EventNode {id: $i}) SET e.room_id = $r", {"i": ev_id, "r": rid})
        elif not force:
            raise HTTPException(status_code=409, detail=f"Stand in {rname} to receive their oaths.")
    if abs_min and now_min < (abs_min - 30) and not force:
        raise HTTPException(status_code=409,
                            detail="The hour for the swearing has not yet come.")

    roster = list(sw_mod.roster(conn, ev_id) or [])
    st_pre = {}
    try:
        st_pre = dict(sw_mod.state(conn, ev_id) or {})
    except Exception:
        st_pre = {}
    done_verdicts = {
        r["cid"]: r.get("verdict")
        for r in (st_pre.get("roster") or [])
        if isinstance(r, dict) and r.get("cid") and r.get("verdict")
    }
    queue = [r for r in roster if r.get("cid") and r["cid"] not in done_verdicts]

    det = dict(ev.get("detail") or {})
    regent_cid = str(det.get("regent_cid") or st_pre.get("regent_cid") or "")
    regent_name = str(det.get("regent_name") or st_pre.get("regent_name") or "")
    if not regent_cid:
        rcid, rnm = _resolve_person(conn, st_pre.get("regent") or det.get("regent"))
        regent_cid = rcid or ""
        regent_name = regent_name or rnm or ""
    if not regent_cid and pid:
        try:
            from db import regency as reg_mod
            reg_info = reg_mod.regent_of(conn, pid)
            if reg_info and reg_info.get("regent_cid"):
                regent_cid = str(reg_info["regent_cid"])
                regent_name = regent_name or str(reg_info.get("regent_name") or "")
        except Exception:
            pass
    if regent_cid == pid:
        regent_cid = ""
    if regent_cid and not regent_name:
        regent_name = _name_of(conn, regent_cid, False, m)

    officiant_cid = ""
    officiant_name = ""
    if ev["type"] == "coronation" or det.get("officiant_cid") or st_pre.get("officiant_cid"):
        officiant_cid = str(
            det.get("officiant_cid")
            or st_pre.get("officiant_cid")
            or det.get("officiant_id")
            or ""
        )
        officiant_name = str(
            det.get("officiant_name")
            or st_pre.get("officiant_name")
            or ""
        )
        if not officiant_cid:
            ocid, onm = _resolve_person(conn, st_pre.get("officiant") or det.get("officiant"))
            officiant_cid = ocid or ""
            officiant_name = officiant_name or onm or ""
        if not officiant_cid and ev["type"] == "coronation" and pid and hasattr(sw_mod, "officiant_of"):
            try:
                ocid, onm = sw_mod.officiant_of(conn, pid, seat_fort=fort or None, venue=venue)
                officiant_cid = str(ocid or "")
                officiant_name = officiant_name or str(onm or "")
            except Exception:
                pass
        if officiant_cid == pid:
            officiant_cid = ""
        if officiant_cid and not officiant_name:
            officiant_name = _name_of(conn, officiant_cid, False, m)

    summon_roster = list(roster)
    seen_summon_cids = {r["cid"] for r in summon_roster if r.get("cid")}
    if officiant_cid and officiant_cid not in seen_summon_cids:
        summon_roster.append({
            "cid": officiant_cid,
            "name": officiant_name,
            "kind": "officiant",
        })
        seen_summon_cids.add(officiant_cid)
    if regent_cid and regent_cid not in seen_summon_cids:
        summon_roster.append({
            "cid": regent_cid,
            "name": regent_name,
            "kind": "regent",
        })
        seen_summon_cids.add(regent_cid)

    # Summon or place household members ( plus officiant and regent) at the keep who are not yet in the hall.
    present = [r for r in summon_roster if not rid or not locs or locs.get(r["cid"]) == rid]
    absent = [r for r in summon_roster if r not in present]
    if absent and rid and locs and is_cathedral:
        # Cathedral coronations take place outside the keep (in a City Cathedral
        # or realm holy site): place alive, non-captive officiant/regent/swearers
        # directly into the Cathedral Nave so swearing_proceed sees them present.
        for r in list(absent):
            cid_s = str(r.get("cid") or "")
            if cid_s and sw_mod._alive(conn, cid_s) and not sw_mod._is_captive(conn, cid_s):
                locs[cid_s] = rid
                present.append(r)
    elif absent and fort and rid and locs and not is_cathedral:
        try:
            from db import council_session as cs_c
            from db import idle_engine as ie_c
            in_fort_absent = [
                r for r in absent
                if ie_c.fort_of_room(conn, locs.get(r["cid"])) == fort
            ]
            called = {"called": [], "already": [], "stuck": []}
            if in_fort_absent:
                called = cs_c.summon(
                    conn, fort, in_fort_absent, rid, rname, now_min,
                    locations=locs,
                    minutes=max(cs_c.MIN_SUMMON_MIN, ends - now_min),
                    respect_parley=False,
                )
            late = force or (abs_min and (now_min - abs_min) >= 15)
            stranded = set(called.get("stuck") or ())
            for r in in_fort_absent:
                if r["cid"] in stranded or late:
                    sres = ie_c.send_to(
                        conn, fort, r["cid"], r.get("name") or "", rid, rname,
                        locs, now_min, why="swearing_late",
                    )
                    if sres in ("placed", "already"):
                        present.append(r)
        except Exception as exc:
            print(f"[swearing] summon skipped: {exc}")
    walking = [r for r in summon_roster if r not in present]

    if fort and rid and locs and not is_cathedral:
        try:
            from db import council_session as cs_c
            keep_set = {r["cid"] for r in summon_roster if r.get("cid")}
            if pid:
                keep_set.add(pid)
            if regent_cid:
                keep_set.add(regent_cid)
            if officiant_cid:
                keep_set.add(officiant_cid)
            cs_c.clear_the_hall(
                conn, fort, rid, keep_set, now_min,
                locations=locs, minutes=max(1, ends - now_min),
                respect_parley=False,
            )
        except Exception as exc:
            print(f"[swearing] clear_the_hall skipped: {exc}")

    # Mark EventNode open if still scheduled/gathering.
    try:
        if det.get("phase") in (None, "", "scheduled", "gathering"):
            det["phase"] = "open"
        conn.execute(
            "MATCH (e:EventNode {id: $id}) SET e.state = 'open', e.detail = $d",
            {"id": ev_id, "d": json.dumps(det)},
        )
    except Exception:
        pass

    seated_cids = [r["cid"] for r in summon_roster if r.get("cid")]
    if officiant_cid and officiant_cid not in seated_cids:
        seated_cids.append(officiant_cid)
    if regent_cid and regent_cid not in seated_cids:
        seated_cids.append(regent_cid)

    if m is not None:
        try:
            m.session_history.clear()
            m.witnessed_history.clear()
            m.last_reckoned_idx = 0
        except Exception:
            pass
    ps.set_formal(
        True,
        chair_id=pid,
        ev_id=ev_id,
        ends_abs=ends,
        seated=seated_cids,
        room_id=rid,
        mode=ps.MODE_SWEARING,
        judge_id=pid,
    )
    ps.set_swearing(ev_id, queue)

    if m is not None:
        m.active_parley_members = {r["cid"] for r in present if r.get("cid")}
        if pid and (not rid or not locs or locs.get(pid) == rid):
            m.active_parley_members.add(pid)
        if officiant_cid and (not rid or not locs or locs.get(officiant_cid) == rid):
            m.active_parley_members.add(officiant_cid)
        if regent_cid and (not rid or not locs or locs.get(regent_cid) == rid):
            m.active_parley_members.add(regent_cid)
        m.turns_since_last_speech = {c: 0 for c in seated_cids}
        try:
            m.parley_votes.clear()
            m.parley_spoke_count.clear()
            m.pending_join_requests.clear()
            m.parley_entry_reason.clear()
            m.parley_bystander_note.clear()
            m._reset_parley_round_state()
            for c in seated_cids:
                m.parley_entry_reason[c] = "you were called to the swearing of fealty"
        except Exception:
            pass
    try:
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    except Exception:
        pass

    narrations = []
    narration = None
    if ev["type"] == "coronation":
        officiant = (st_pre.get("officiant_name")
                     or st_pre.get("officiant")
                     or _officiant_name(conn, ev))
        v_lbl = venue.get("structure_name") or rname
        narration = _narrate(
            conn, m,
            (lambda nm, _p=pid, _off=officiant, _v=v_lbl: sp.CATHEDRAL_CROWN_NARRATION.format(
                venue=_v, officiant=_off, lord=nm(_p) if _p else "the king"))
            if is_cathedral else
            (lambda nm, _p=pid, _off=officiant: sp.CROWN_NARRATION.format(
                officiant=_off, lord=nm(_p) if _p else "the king")),
        )
        narrations.append(narration)

    st = _build_state(conn, ev_id=ev_id)
    first_m = (present[0] if present else (roster[0] if roster else None))
    first = ({"cid": first_m["cid"],
              "name": first_m.get("name") or _name_of(conn, first_m["cid"], False, m)}
             if first_m else ({"cid": pid, "name": _name_of(conn, pid, False, m)} if pid else None))
    return {
        "convened": True,
        "ev_id": ev_id,
        "type": ev["type"],
        "room": {"id": rid, "name": rname},
        "first": first,
        "seated": [{"cid": r["cid"], "name": r.get("name"), "kind": r.get("kind")} for r in present],
        "walking": [{"cid": r["cid"], "name": r.get("name")} for r in walking],
        "narration": narration,
        "narrations": narrations,
        "roster": (m.parley_roster_payload(pid)
                   if (m is not None and pid and hasattr(m, "parley_roster_payload")) else []),
        "ends_abs": ends,
        "swearing": st,
    }


@router.post("/api/swearing/proceed")
@_player_lane
def swearing_proceed():
    """Pop the next swearer: absent -> ABSENT_NARRATION; still walking in ->
    WAITING_NARRATION (push front); else ONE turn with oath_directive +
    swearing.apply_oath (or SILENT_NARRATION + apply_oath when model is down)."""
    from db import swearing as sw_mod
    conn = _c()
    m = _live_main()
    if not ps.formal_is_swearing():
        raise HTTPException(status_code=409, detail="No swearing sits.")
    lock = (getattr(m, "_walk_talk", None) or {}).get("lock") if m is not None else None
    if lock is not None and not lock.acquire(blocking=False):
        return {"spoke": False, "busy": True, "swearing": _build_state(conn)}
    try:
        ps.rejoin_board()
        if m is not None and hasattr(m, "_council_absorb"):
            try:
                m._council_absorb()
            except Exception:
                pass
        sw_reg = ps.swearing_state() or {}
        ev_id = sw_reg.get("ev_id") or (ps.formal_state() or {}).get("ev_id") or ""
        ev = _event_row(conn, ev_id) if ev_id else None
        hall = ps.formal_room() or ((ev or {}).get("room_id") or "")
        fort = (ev or {}).get("fort_id") or ""
        ev_type = (ev or {}).get("type") or "swearing"
        hall_name = (ev or {}).get("room_name") or "The great hall"
        pid = _player_id(conn, m)

        roster_by_cid = {}
        try:
            for r in sw_mod.roster(conn, ev_id) or []:
                if isinstance(r, dict) and r.get("cid"):
                    roster_by_cid[r["cid"]] = r
        except Exception:
            pass

        # If a previous swearer spoke and Proceed is called without answering,
        # settle their answer automatically so the queue advances cleanly.
        try:
            st_cur = sw_mod.state(conn, ev_id) or {}
            prev_cur = st_cur.get("current")
            if prev_cur and st_cur.get("awaiting_answer"):
                prev_v = "sworn"
                for r in st_cur.get("roster") or ():
                    if isinstance(r, dict) and r.get("cid") == prev_cur:
                        prev_v = r.get("verdict") or "sworn"
                        break
                sw_mod.answer(
                    conn, ev_id, prev_cur,
                    "release" if prev_v == "refused" else "raise",
                )
        except Exception:
            pass

        narrations = []
        while True:
            item = ps.swearing_pop()
            if item is None:
                return {
                    "spoke": False,
                    "finished": True,
                    "awaiting_answer": None,
                    "narration": narrations[-1] if narrations else None,
                    "narrations": narrations,
                    "swearing": _build_state(conn, ev_id=ev_id),
                }
            if isinstance(item, dict):
                cid = str(item.get("cid") or "")
                kind = str(item.get("kind") or "")
            elif isinstance(item, (list, tuple)):
                cid = str(item[0] if item else "")
                kind = str(item[1]) if len(item) > 1 else ""
            else:
                cid = str(item or "")
                kind = ""
            if not kind and cid in roster_by_cid:
                kind = str(roster_by_cid[cid].get("kind") or "vassal")
            if not kind:
                kind = "vassal"

            reason = _absent_reason(conn, m, cid, hall, ceremony_fort=fort)
            if reason in ("walking", "busy"):
                now_w = _now_abs(conn)
                grace_min = WAIT_GRACE_MIN
                try:
                    from db import justice_model as _jm_w
                    grace_min = int(getattr(_jm_w, "MOOT_WAIT_GRACE_MIN", WAIT_GRACE_MIN))
                except Exception:
                    pass
                opens_abs = int((ev or {}).get("abs_minute") or ((now_w // 1440) * 1440 + 10 * 60))
                if now_w < opens_abs + grace_min:
                    ps.swearing_push_front(item)
                    w_line = _narrate(
                        conn, m,
                        lambda nm, _c=cid: sp.WAITING_NARRATION.format(name=nm(_c)),
                    )
                    narrations.append(w_line)
                    return {
                        "spoke": False,
                        "waiting": True,
                        "awaiting_answer": None,
                        "narration": w_line,
                        "narrations": narrations,
                        "swearing": _build_state(conn, ev_id=ev_id),
                    }
            if reason:
                if hasattr(sw_mod, "mark_absent"):
                    try:
                        sw_mod.mark_absent(conn, ev_id, cid)
                    except Exception:
                        pass
                a_line = _narrate(
                    conn, m,
                    lambda nm, _c=cid: sp.ABSENT_NARRATION.format(name=nm(_c)),
                )
                narrations.append(a_line)
                continue

            v_info = sw_mod.verdict(conn, ev_id, cid) or {}
            v = str(v_info.get("verdict") or "sworn")
            why = list(v_info.get("why") or ())

            st_pre = _build_state(conn, ev_id=ev_id)
            lord_cid, lord_name = _resolve_person(conn, st_pre.get("lord"), fallback_cid=pid)
            _reg_cid, regent_name = _resolve_person(conn, st_pre.get("regent"))
            if not regent_name and (lord_cid or pid):
                try:
                    from db import regency as reg_mod
                    reg_info = reg_mod.regent_of(conn, lord_cid or pid)
                    if reg_info and reg_info.get("regent_cid"):
                        regent_name = _name_of(conn, reg_info["regent_cid"], False, m)
                except Exception:
                    pass
            swearer_name = _name_of(conn, cid, False, m)
            note = sp.oath_directive(
                v,
                swearer=swearer_name,
                lord=lord_name or "your lord",
                hall=hall_name,
                kind=kind,
                why=why,
                regent=regent_name or None,
                coronation=(ev_type == "coronation"),
                cathedral=(((ev or {}).get("detail") or {}).get("venue") or {}).get("kind") == "cathedral",
            )
            out = _run_swearer_turn(conn, m, cid, note)
            sw_mod.apply_oath(conn, ev_id, cid)
            if out is None:
                tmpl = sp.SILENT_NARRATION.get(v, sp.SILENT_NARRATION["sworn"])
                s_line = _narrate(
                    conn, m,
                    lambda nm, _c=cid, _l=(lord_cid or pid), _t=tmpl: _t.format(
                        name=nm(_c), lord=nm(_l) if _l else (lord_name or "the lord")
                    ),
                )
                narrations.append(s_line)
                st_now = _build_state(conn, ev_id=ev_id)
                st_now["current"] = cid
                return {
                    "spoke": False,
                    "voiceless": True,
                    "awaiting_answer": cid,
                    "verdict": v,
                    "narration": s_line,
                    "narrations": narrations,
                    "swearing": st_now,
                }
            st_now = _build_state(conn, ev_id=ev_id)
            st_now["current"] = cid
            out["narrations"] = narrations
            out["awaiting_answer"] = cid
            out["verdict"] = v
            out["swearing"] = st_now
            return out
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[swearing] proceed failed: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        if lock is not None:
            lock.release()


@router.post("/api/swearing/answer")
@_player_lane
def swearing_answer(body: SwearingAnswerBody):
    """The lord's answer chip after an oath: 'raise' | 'seize' | 'release'."""
    from db import swearing as sw_mod
    conn = _c()
    m = _live_main()
    if not ps.formal_is_swearing():
        raise HTTPException(status_code=409, detail="No swearing sits.")
    sw_reg = ps.swearing_state() or {}
    ev_id = sw_reg.get("ev_id") or (ps.formal_state() or {}).get("ev_id") or ""
    st_pre = _build_state(conn, ev_id=ev_id)
    cid = str(body.cid or st_pre.get("current") or "")
    if not cid:
        raise HTTPException(status_code=409,
                            detail="No swearer stands before you to answer.")
    choice = str(body.choice or "").strip().lower()
    if choice not in ("raise", "seize", "release"):
        raise HTTPException(status_code=409,
                            detail="Choose 'raise', 'seize', or 'release'.")
    try:
        res = sw_mod.answer(conn, ev_id, cid, choice)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if isinstance(res, dict) and res.get("ok") is False:
        raise HTTPException(
            status_code=409,
            detail=res.get("reason") or res.get("error") or "That answer does not fit this oath.",
        )
    pid = _player_id(conn, m)
    lord_cid, lord_name = _resolve_person(conn, st_pre.get("lord"), fallback_cid=pid)
    tmpl = {
        "raise": sp.RAISE_NARRATION,
        "seize": sp.SEIZE_NARRATION,
        "release": sp.RELEASE_NARRATION,
    }[choice]
    line = _narrate(
        conn, m,
        lambda nm, _c=cid, _l=(lord_cid or pid), _t=tmpl: _t.format(
            name=nm(_c), lord=nm(_l) if _l else (lord_name or "The lord")
        ),
    )
    if choice in ("seize", "release") and m is not None:
        try:
            m.active_parley_members.discard(cid)
            m._drop_seek_state(cid)  # out of the circle: his seek state goes (review C5)
        except Exception:
            pass
    st_now = _build_state(conn, ev_id=ev_id)
    return {
        "ok": True,
        "spoke": False,
        "choice": choice,
        "cid": cid,
        "narration": line,
        "narrations": [line],
        "roster": (m.parley_roster_payload(pid)
                   if (m is not None and pid and hasattr(m, "parley_roster_payload")) else []),
        "swearing": st_now,
    }


@router.post("/api/swearing/close")
@_player_lane
def swearing_close():
    """Close the swearing ceremony: the rest of the roster swears headless,
    homage to the lord's liege is recorded, the hall is released, and the
    parley ends."""
    from db import swearing as sw_mod
    conn = _c()
    m = _live_main()
    sw_reg = ps.swearing_state() or {}
    f_state = ps.formal_state() or {}
    ev_id = sw_reg.get("ev_id") or f_state.get("ev_id") or ""
    room_id = f_state.get("room_id") or ""
    seated = sorted(f_state.get("seated") or ())
    pid = _player_id(conn, m)
    if not ev_id:
        ev = _find_ceremony_event(conn, pid=pid)
        if ev:
            ev_id = ev["id"]
            room_id = room_id or ev["room_id"]
    if not ev_id:
        raise HTTPException(status_code=409, detail="No swearing sits.")

    res = sw_mod.close(conn, ev_id, mechanical=False) or {}
    st_after = {}
    try:
        st_after = dict(sw_mod.state(conn, ev_id) or {})
    except Exception:
        st_after = {}

    roster_after = st_after.get("roster") or []
    if isinstance(res.get("sworn"), int):
        n_sworn = int(res["sworn"])
    elif isinstance(res.get("sworn"), (list, tuple, set)):
        n_sworn = len(res["sworn"])
    else:
        n_sworn = sum(
            1 for r in roster_after
            if isinstance(r, dict) and r.get("verdict") in ("sworn", "grudging")
        )
    if isinstance(res.get("refused"), int):
        n_refused = int(res["refused"])
    elif isinstance(res.get("refused"), (list, tuple, set)):
        n_refused = len(res["refused"])
    else:
        n_refused = sum(
            1 for r in roster_after
            if isinstance(r, dict) and r.get("verdict") == "refused"
        )
    refused_part = (
        sp.CLOSE_REFUSED_PART.format(refused=n_refused) if n_refused else ""
    )
    lord_cid, lord_name = _resolve_person(conn, st_after.get("lord"), fallback_cid=pid)
    close_line = _narrate(
        conn, m,
        lambda nm, _l=(lord_cid or pid): sp.CLOSE_NARRATION.format(
            sworn=n_sworn,
            lord=nm(_l) if _l else (lord_name or "the lord"),
            refused_part=refused_part,
        ),
    )

    # Settle scene memories & release the hall (mirroring main._rise_the_moot).
    if m is not None:
        # a first line held for a walk-up he never saw end was never said
        # (round 3, C6): out before the memories and the Reckoning read it
        _unfile = getattr(m, "_unfile_unshown_held", None)
        if callable(_unfile):
            try:
                _unfile()
            except Exception:
                pass
        for scid in seated:
            try:
                m.scene_participants.add(scid)
            except Exception:
                pass
        for fn_name, tag in (
            ("close_scene_memories", "swearing"),
            ("fire_reckoning", "reckoning/swearing"),
            ("release_door_lingerers", "swearing"),
        ):
            fn = getattr(m, fn_name, None)
            if callable(fn):
                try:
                    fn(tag=tag)
                except Exception:
                    pass
    if room_id:
        try:
            from db import council_session as cs_r
            cs_r.release_the_hall(conn, room_id)
        except Exception:
            pass
    ps.set_formal(False)
    if m is not None:
        try:
            m.parley_votes.clear()
            m.active_parley_members = set()
            m.turns_since_last_speech = {}
            m.parley_spoke_count.clear()
            m.parley_stances.clear()
            m.parley_poses.clear()
            m.parley_requested_room = None
            # the talk's round state goes with it (round 3, C6): the epoch drops
            # a first word still being written for the sitting, seek state empties
            m.parley_entry_reason.clear()
            m.parley_bystander_note.clear()
            m._reset_parley_round_state()
        except Exception:
            pass
    try:
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    except Exception:
        pass
    out = dict(res) if isinstance(res, dict) else {}
    out.update({
        "ok": True,
        "closed": True,
        "adjourned": True,
        "narration": close_line,
        "narrations": [close_line],
        "swearing": dict(st_after, live=False, ev_id=ev_id),
    })
    return out


@router.post("/api/swearing/coronation_feast")
@_player_lane
def swearing_coronation_feast(body: Optional[CoronationFeastBody] = None):
    """Hold a coronation feast via feasts.hold(..., occasion='coronation')."""
    from db import econ, feasts, finance_engine as fe, finance_sweep as fsw, swearing as sw_mod
    conn = _c(); pid = _player_id(conn); tier = str(getattr(body, "tier", None) or "grand").strip().lower()
    if not conn or not pid or tier not in feasts.TIERS:
        return {"ok": False, "reason": "no_player" if not pid else "no_such_tier", "tier": tier, "coin_d": 0, "food_pd": 0, "lines": [], "hall_feast": None}
    if sw_mod._is_captive(conn, pid):
        return {"ok": False, "reason": "captive", "tier": tier, "coin_d": 0, "food_pd": 0, "lines": [], "hall_feast": None}
    econ_st, fin = econ.load(conn), fe._load_state(conn)
    r = feasts.hold(conn, pid, tier, "coronation", day=sw_mod._today_ord(conn), econ_st=econ_st, fin_state=fin, confirm_dearth=bool(getattr(body, "confirm_dearth", False)))
    r.pop("quote", None)
    if r.get("ok"):
        for ln in r.get("lines") or (): fsw.push_tiding(fin, ln)
        econ.save(conn, econ_st); fe._save_state(conn, fin)
    return dict(r, lines=r.get("lines") or [], hall_feast=r.get("hall_feast"))
@router.post("/api/homage/swear")
@_player_lane
def homage_swear_ep(body: Optional[HomageSwearBody] = None):
    """Settle liege homage via 'court_ride', 'envoy', or 'letter'."""
    from db import liege_homage as lh, lieges
    conn, m = _c(), _live_main(); pid = _player_id(conn, m)
    if not conn or not pid: return {"ok": False, "reason": "no_player", "method": "", "deed_id": "", "opinion_delta": 0, "narration": ""}
    res = lh.settle_homage(conn, pid, getattr(body, "liege_cid", None) or lieges.liege_of(conn, pid), str(getattr(body, "method", None) or "court_ride").strip().lower(), _now_abs(conn), room_id=(_locations(m).get(pid) or ""))
    if res.get("ok") and res.get("narration") and m is not None: _narrate(conn, m, lambda _nm, _s=res["narration"]: _s)
    return res
@router.post("/api/homage/envoy")
@_player_lane
def homage_envoy_ep():
    """Summon/lodge a liege envoy into the player's swearing hall."""
    from db import liege_homage as lh, lieges, swearing as sw_mod
    conn, m = _c(), _live_main(); pid = _player_id(conn, m)
    if not conn or not pid: return {"ok": False, "reason": "no_player", "envoy_cid": "", "envoy_name": ""}
    if sw_mod._is_captive(conn, pid): return {"ok": False, "reason": "captive", "envoy_cid": "", "envoy_name": ""}
    res = lh.dispatch_liege_envoy(conn, pid, lieges.liege_of(conn, pid), swearing_ev_id=sw_mod.active_ceremony_for(conn, pid) or "")
    return dict(res, envoy_cid=res.get("envoy_cid", ""), envoy_name=res.get("envoy_name", ""))
