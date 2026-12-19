"""
span_engine.py — The Span engine (plans/the-span.md, Phase 1).

One store: GameState.span_state (JSON), written only by this module, once per
endpoint call AFTER every transaction has committed, and kept under 16 KB.
All dice are keyed (zlib.crc32 h01). No prompt text and no model calls live in
Phase 1.
"""
import datetime
import json
import threading
import zlib

SPANS = [1, 3, 7, 14, 30, 90]
SLOTS_FOR_DAYS = {1: 1, 3: 1, 7: 2, 14: 2, 30: 3, 90: 3}
DEFAULT_WAKES = {
    "letter": True,
    "summons": True,
    "war": True,
    "appointment": True,
    "council": True,
    "moot": True,
    "kin": True,
    "health": True,
    "famine": True,
    "dungeon": True,
}
# What the Span book shows beside each new wake switch (the intent payload
# carries them as `wake_labels`).
WAKE_LABELS = {
    "council": "Stop for a council sitting",
    "moot": "Stop for the moot",
    "dungeon": "Dungeon overcrowding & breakouts",
}
# A sitting or appointment wake lands this long before the hour, so the
# table is called and walking in, and the lord can still attend.
ENGAGEMENT_LEAD_MIN = 30
_DONE_STATES = ("resolved", "closed", "cancelled", "missed")
HEADLINE_CAP = 40
HISTORY_CAP = 8
MAX_STATE_BYTES = 16000
_UNREAD_STATES = ("delivered_hand", "delivered_room", "collected")
_LAST_CONN = {"conn": None}
_FALLBACK_LOCATIONS = {}


def h01(key):
    """Keyed deterministic roll in [0.0, 1.0)."""
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _crc(s):
    return zlib.crc32(str(s).encode("utf-8")) & 0xFFFFFFFF


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def ensure_schema(conn):
    """DDL: never call inside a transaction."""
    if conn is None or conn.__dict__.get("_sov_ddl_span_engine"):
        return
    try:
        from db import schema
        schema.ensure_migrations(conn)
    except Exception as exc:
        print(f"[span] ensure_schema migrations skipped: {exc}")
    try:
        gs_cols = {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}
        # ONLY the span's own column. Other modules' columns are theirs to
        # create, with their own types — never guessed here.
        if "span_state" not in gs_cols:
            conn.execute("ALTER TABLE GameState ADD span_state STRING DEFAULT ''")
    except Exception as exc:
        print(f"[span] ensure_schema GameState skipped: {exc}")
    conn.__dict__["_sov_ddl_span_engine"] = True


def _bind_conn(conn, force_reset=False):
    """Ensure tick_engine and its daily sub-engines point at `conn`.

    When an offline probe switches from one world copy to another in the same
    process, module-level _conn holders and per-process day cursors must follow
    the new handle or the second copy would read a closed DB or skip day passes.
    Pass `force_reset=True` when the caller already rebound `tick_engine._conn`
    and `_LAST_CONN` (e.g. `main._rebind_conn`) for a fresh world copy.
    """
    if conn is None:
        return
    ensure_schema(conn)
    import tick_engine
    was_bound = _LAST_CONN["conn"]
    changed = bool(force_reset) or (tick_engine._conn is not conn) or (
        was_bound is not None and was_bound is not conn
    )
    _LAST_CONN["conn"] = conn
    # A module may set tick_engine._conn alone (heir_travel._ensure_travel_wired
    # does); the locations hook must still be wired, or the day pass dies on it.
    if tick_engine._conn is not conn or tick_engine._get_locations is None:
        loc_fn = tick_engine._get_locations or (lambda: _FALLBACK_LOCATIONS)
        tick_engine.configure(conn, getattr(tick_engine, "_ai_client", None), loc_fn)
    if changed:
        _FALLBACK_LOCATIONS.clear()
        try:
            from db import needs
            needs._PASS_ORD = None
        except Exception as exc:
            print(f"[span] _bind_conn needs skipped: {exc}")
        try:
            from db import affect
            affect._DECAY_ORD = None
            affect.reset_memo()
        except Exception as exc:
            print(f"[span] _bind_conn affect skipped: {exc}")
        try:
            from db import lifecycle_engine
            lifecycle_engine._CATCHUP_ORD = None
        except Exception as exc:
            print(f"[span] _bind_conn lifecycle_engine skipped: {exc}")
        try:
            tick_engine._GAOL_ROUND_DAY.clear()
        except Exception as exc:
            print(f"[span] _bind_conn gaol_round skipped: {exc}")
        try:
            from db import vampire_sun
            vampire_sun._LAST_HOUR["h"] = None
            vampire_sun.clear_open_sky_cache(conn)
        except Exception as exc:
            print(f"[span] _bind_conn vampire_sun skipped: {exc}")
        try:
            from db import post_engine
            post_engine._round_state["last"] = -10**9
        except Exception as exc:
            print(f"[span] _bind_conn post_engine skipped: {exc}")
        try:
            from db import word
            word._far_last["min"] = -10**9
            word._hold["min"] = -10**9
            word._hold["tick"] = -10**9
            word._carrying.clear()
            word._retry_ticks.clear()
            word._plot_retry.clear()
            word._index["conn"] = None
            word._index["ids"].clear()
        except Exception as exc:
            print(f"[span] _bind_conn word skipped: {exc}")
        try:
            from db import conditions as _cond_bc
            _cond_bc._DEP_PASS_MEMO.clear()
        except Exception as exc:
            print(f"[span] _bind_conn conditions skipped: {exc}")
        try:
            from db import war_engine as _we_bc, war_leaguer as _wl_bc
            _we_bc._EVAL_CACHE.clear()
            _we_bc._clear_siege_cache()
            _wl_bc.clear_besieged_cache()
        except Exception as exc:
            print(f"[span] _bind_conn war caches skipped: {exc}")
        try:
            from db import econ as _econ_bc
            _econ_bc._PEOPLE_CACHE.clear()
            _econ_bc._HEADS_CACHE.clear()
        except Exception as exc:
            print(f"[span] _bind_conn econ caches skipped: {exc}")
        try:
            from db import jealousy_heat as _jh_bc
            _jh_bc._SCARRED.clear()
        except Exception as exc:
            print(f"[span] _bind_conn jealousy_heat skipped: {exc}")
        try:
            from db import render_day as _rd_bc
            _rd_bc.reset_memo()
        except Exception as exc:
            print(f"[span] _bind_conn render_day skipped: {exc}")
        try:
            from db import keep_errands as _ke_bc
            _ke_bc.reset_memo()
        except Exception as exc:
            print(f"[span] _bind_conn keep_errands skipped: {exc}")
        try:
            from db import drama_engine
            drama_engine._attendance_sweep["last"] = -10**9
            drama_engine._evidence_sweep["last"] = -10**9
            drama_engine._drift_memo.clear()
            drama_engine._rumors_about_cache.clear()
            drama_engine._events_cache["key"] = None
            drama_engine._events_cache["rows"] = []
        except Exception as exc:
            print(f"[span] _bind_conn drama_engine skipped: {exc}")
        try:
            from db import idle_engine
            idle_engine._last_star_sweep["day"] = -1
            idle_engine._last_sight_sweep["min"] = -1
            idle_engine._last_sight_sweep["tick"] = -1
            idle_engine._pulse_tick["n"] = 0
            idle_engine._departure_prev.clear()
            idle_engine._sighted_by_lord.clear()
        except Exception as exc:
            print(f"[span] _bind_conn idle_engine skipped: {exc}")
        try:
            from db import venue_life
            venue_life._PLACED.clear()
        except Exception as exc:
            print(f"[span] _bind_conn venue_life skipped: {exc}")
        for mod_name in ("db.noble_travel", "db.errand_engine",
                         "db.appointment_engine", "db.lodging",
                         "db.pastime_engine", "db.valet_engine",
                         "db.peace_terms",
                         "travel_api", "player_api", "war_api"):
            try:
                mod = __import__(mod_name, fromlist=["_conn"])
                if hasattr(mod, "_conn"):
                    mod._conn = conn
            except Exception as exc:
                print(f"[span] _bind_conn {mod_name} skipped: {exc}")


def player_id(conn):
    from db import word
    return word.player_id(conn)


def _clock(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not row or row[0] is None:
        return datetime.date(1066, 9, 15), 840
    d = row[0]
    if hasattr(d, "date"):
        d = d.date()
    return d, int(row[1] if row[1] is not None else 840)


def _name(conn, cid):
    if not cid:
        return ""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "") or ""


def _loc_name(conn, lid):
    if not lid:
        return ""
    row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": lid})
    return (row[0] if row and row[0] else "") or ""


# ---------------------------------------------------------------------------
# State: load / save / is_open
# ---------------------------------------------------------------------------

def load(conn):
    """Read GameState.span_state. Never mutates."""
    ensure_schema(conn)
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.span_state")
    except Exception as exc:
        print(f"[span] load query skipped: {exc}")
        row = None
    st = {}
    if row and row[0]:
        try:
            st = json.loads(row[0])
        except Exception as exc:
            print(f"[span] load json skipped: {exc}")
            st = {}
    if not isinstance(st, dict):
        st = {}
    if "open_span" not in st or not isinstance(st.get("open_span"), dict):
        st["open_span"] = None
    if not isinstance(st.get("history"), list):
        st["history"] = []
    _mirror_open(st)
    return st


def _mirror_open(st):
    """Tell tick_engine whether a span is open (it grants background model work a
    second lane only then). Mirrors the saved state, so a reload mid-span restores
    it and a finished span clears it."""
    try:
        import tick_engine
        op = st.get("open_span")
        tick_engine.set_span_open(
            isinstance(op, dict) and op.get("status") == "open")
    except Exception as exc:
        print(f"[span] mirror open flag skipped: {exc}")


def _fit_under_limit(st):
    """Ensure the serialized span_state JSON stays strictly under 16 KB."""
    st["history"] = list(st.get("history") or [])[-HISTORY_CAP:]
    for h in st["history"]:
        if isinstance(h, dict):
            if isinstance(h.get("headlines"), list):
                h["headlines"] = h["headlines"][-HEADLINE_CAP:]
                for item in h["headlines"]:
                    if isinstance(item, dict) and isinstance(item.get("text"), str):
                        item["text"] = item["text"][:160]
            for sec in ("pursuits", "house", "toward_you", "realm", "world"):
                if isinstance(h.get(sec), list):
                    h[sec] = [str(x)[:160] for x in h[sec][-20:]]
            if isinstance(h.get("toward_asks"), list):
                h["toward_asks"] = h["toward_asks"][-8:]
            if isinstance(h.get("conceptions"), list):
                h["conceptions"] = h["conceptions"][-20:]
            if isinstance(h.get("paragraph"), str):
                h["paragraph"] = h["paragraph"][:800]
            if isinstance(h.get("rolls"), list):
                h["rolls"] = h["rolls"][-ROLLS_PER_SPAN_CAP:]
    op = st.get("open_span")
    if isinstance(op, dict):
        if isinstance(op.get("headlines"), list):
            op["headlines"] = op["headlines"][-HEADLINE_CAP:]
            for item in op["headlines"]:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    item["text"] = item["text"][:160]
        if isinstance(op.get("beat_log"), list):
            op["beat_log"] = op["beat_log"][-60:]
        if isinstance(op.get("news"), list):
            op["news"] = op["news"][-NEWS_CAP:]
    raw = json.dumps(st, separators=(",", ":"))
    # rolls are the first thing to go (oldest span first), before any whole history entry
    for h in st["history"]:
        if len(raw.encode("utf-8")) < MAX_STATE_BYTES:
            break
        if isinstance(h, dict) and h.get("rolls"):
            h["rolls"] = []
            raw = json.dumps(st, separators=(",", ":"))
    for h in st["history"]:
        if len(raw.encode("utf-8")) < MAX_STATE_BYTES:
            break
        if isinstance(h, dict) and h.get("house_lines"):
            h["house_lines"] = []       # debug only: the first thing to go
            raw = json.dumps(st, separators=(",", ":"))
    for h in st["history"]:
        if len(raw.encode("utf-8")) < MAX_STATE_BYTES:
            break
        if isinstance(h, dict) and h.get("conceptions"):
            h["conceptions"] = []       # debug only, like the house lines
            raw = json.dumps(st, separators=(",", ":"))
    for h in st["history"]:
        if len(raw.encode("utf-8")) < MAX_STATE_BYTES:
            break
        if isinstance(h, dict) and h.get("pursuit_lines"):
            h["pursuit_lines"] = []
            raw = json.dumps(st, separators=(",", ":"))
    while len(raw.encode("utf-8")) >= MAX_STATE_BYTES and st["history"]:
        st["history"].pop(0)
        raw = json.dumps(st, separators=(",", ":"))
    while len(raw.encode("utf-8")) >= MAX_STATE_BYTES and isinstance(op, dict) and op.get("news"):
        op["news"].pop(0)
        raw = json.dumps(st, separators=(",", ":"))
    while len(raw.encode("utf-8")) >= MAX_STATE_BYTES and isinstance(op, dict) and op.get("headlines"):
        op["headlines"].pop(0)
        raw = json.dumps(st, separators=(",", ":"))
    while len(raw.encode("utf-8")) >= MAX_STATE_BYTES and isinstance(op, dict) and op.get("beat_log"):
        op["beat_log"].pop(0)
        raw = json.dumps(st, separators=(",", ":"))
    return raw


def save(conn, st):
    """Write GameState.span_state once, post-commit."""
    ensure_schema(conn)
    raw = _fit_under_limit(st)
    conn.execute("MATCH (g:GameState) SET g.span_state = $s", {"s": raw})
    _mirror_open(st)


def is_open(conn):
    op = load(conn).get("open_span")
    return bool(isinstance(op, dict) and op.get("status") == "open")


# ---------------------------------------------------------------------------
# Guard & prisoner check
# ---------------------------------------------------------------------------

def _locations(conn):
    try:
        import tick_engine
        if tick_engine._get_locations:
            locs = tick_engine._get_locations()
            if isinstance(locs, dict):
                return locs
    except Exception as exc:
        print(f"[span] _locations tick_engine skipped: {exc}")
    try:
        import mainref
        m = mainref.live_main()
        if m is not None and isinstance(getattr(m, "character_locations", None), dict):
            return m.character_locations
    except Exception as exc:
        print(f"[span] _locations mainref skipped: {exc}")
    return _FALLBACK_LOCATIONS


def _player_room(conn, pid):
    locs = _locations(conn)
    if pid in locs and locs[pid]:
        return locs[pid]
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id LIMIT 1", {"c": pid})
    return row[0] if row else None


def _is_prisoner(conn, pid):
    if not pid:
        return False
    try:
        from db import dungeon, war_engine as we
        we.ensure_schema(conn)
        dungeon.ensure_schema(conn)
        if dungeon.held(conn, pid):
            return True
    except Exception as exc:
        print(f"[span] _is_prisoner dungeon.held skipped: {exc}")
    try:
        from db import war_engine as we, war_field
        we.ensure_schema(conn)
        if war_field.captivity_state(conn):
            return True
    except Exception as exc:
        print(f"[span] _is_prisoner captivity_state skipped: {exc}")
    try:
        from db import door_locks
        room = _player_room(conn, pid)
        if room:
            row = door_locks._room_row(conn, room)
            if row and (row.get("blob") or {}).get("room_role") in door_locks.GAOL_ROLES:
                return True
    except Exception as exc:
        print(f"[span] _is_prisoner lockup room skipped: {exc}")
    return False


def _on_road_journey(conn, pid):
    if not pid:
        return False
    ensure_schema(conn)
    try:
        from db.schedule_model import _journey_of
        if _journey_of(conn, pid) is not None:
            return True
    except Exception as exc:
        print(f"[span] _on_road_journey _journey_of skipped: {exc}")
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
        journeys = json.loads(row[0]) if row and row[0] else []
        for j in journeys if isinstance(journeys, list) else []:
            if not isinstance(j, dict):
                continue
            if j.get("is_player") or j.get("char_id") == pid:
                return True
            party = j.get("party") or {}
            if party.get("leader") == pid or pid in (party.get("companions") or []):
                return True
    except Exception as exc:
        print(f"[span] _on_road_journey GameState.journeys skipped: {exc}")
    return False



def _upcoming_appointments(conn, now_min, horizon_min):
    """The lord's live appointments falling in (now, now + horizon], read
    through appointment_engine's own helpers (appointments are the lord's
    meetings): [{id, abs, room_name, when, with_name}], soonest first."""
    from db import appointment_engine as ae
    out = []
    for aid in ae._live_ids(conn):
        node = ae._node(conn, aid)
        if not node:
            continue
        at = int(node.get("abs") or 0)
        if not (int(now_min) < at <= int(now_min) + int(horizon_min)):
            continue
        out.append({"id": aid, "abs": at,
                    "room_name": node.get("room_name") or "",
                    "when": ae.when_text(at, int(now_min)),
                    "with_name": node.get("desc") or ""})
    out.sort(key=lambda a: (a["abs"], a["id"]))
    return out

def _in_active_parley(conn, pid):
    try:
        import parley_session
        if parley_session.player_parley_busy():
            return True
    except Exception as exc:
        print(f"[span] _in_active_parley parley_session skipped: {exc}")
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_mode")
        if row and str(row[0] or "").strip().lower() == "parley":
            return True
    except Exception as exc:
        print(f"[span] _in_active_parley current_mode skipped: {exc}")
    return False


def _in_formal_session():
    try:
        import parley_session
        if parley_session.formal_live():
            mode = (parley_session.formal_state() or {}).get("mode")
            return "moot" if mode == "court" else "council"
    except Exception as exc:
        print(f"[span] _in_formal_session skipped: {exc}")
    return None


def _in_war_field_scene(conn):
    try:
        from db import war_engine as we, war_field
        we.ensure_schema(conn)
        fs = war_field._session(conn)
        if isinstance(fs, dict) and fs and not fs.get("done"):
            return True
    except Exception as exc:
        print(f"[span] _in_war_field_scene war_field skipped: {exc}")
    try:
        from db import war_engine as we, war_leaguer
        we.ensure_schema(conn)
        ls = war_leaguer._session(conn)
        if isinstance(ls, dict) and ls and not ls.get("done"):
            return True
    except Exception as exc:
        print(f"[span] _in_war_field_scene war_leaguer skipped: {exc}")
    return False


def _vampire_outdoors(conn, pid):
    try:
        from db import vampire, vampire_sun
        if not vampire.is_vampire_cid(conn, pid):
            return False
        node = _player_room(conn, pid)
        if node and vampire_sun.open_sky(conn, node):
            return True
    except Exception as exc:
        print(f"[span] _vampire_outdoors skipped: {exc}")
    return False


def _vampire_thirst_info(conn, pid, now_min):
    """Vampire blood-thirst level & days until THIRST_DANGER_AT, or None for mortals."""
    if not conn or not pid:
        return None
    try:
        from db import needs, vampire
        if not vampire.is_vampire_cid(conn, pid):
            return None
        full_hours = float(getattr(needs, "THIRST_FULL_HOURS", 720) or 720)
        danger_at = float(getattr(needs, "THIRST_DANGER_AT", 25) or 25)
        rate_hr = 100.0 / full_hours
        lvl = None
        if hasattr(needs, "THIRST_FULL_HOURS"):
            lvl = needs.thirst_level(conn, pid, int(now_min))
        if lvl is None:
            row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.need_thirst, 100), "
                             "coalesce(c.need_thirst_at, 0)", {"c": pid})
            if not row:
                return None
            stored, at = float(row[0] if row[0] is not None else 100), int(row[1] or 0)
            elapsed_hr = max(0.0, (int(now_min) - at) / 60.0) if at > 0 else 0.0
            lvl = max(0.0, min(100.0, stored - elapsed_hr * rate_hr))
        lvl_f = float(lvl)
        safe_days = int(max(0.0, lvl_f - danger_at) / (rate_hr * 24.0))
        return {"level": round(lvl_f, 1), "danger_at": danger_at,
                "safe_days": safe_days, "full_hours": full_hours}
    except Exception as exc:
        print(f"[span] _vampire_thirst_info skipped: {exc}")
        return None


def _vampire_thirst_warning(info, days=None):
    """Return (vampire_thirst_warning, vampire_safe_days) for /api/span/intent."""
    if not isinstance(info, dict):
        return None, None
    safe = int(info.get("safe_days") or 0)
    if safe <= 0:
        return ("Your blood-thirst is already urgent; a span will wake you at once "
                "so you must hunt in person."), 0
    limit = int(days) if days is not None else max(SPANS)
    if limit > safe:
        unit = "day" if safe == 1 else "days"
        phrase = "this span" if days is not None else "a longer span"
        return (f"Your blood will hold for about {safe} {unit}; {phrase} will wake "
                f"you early so you may hunt in person."), safe
    return None, safe


def _is_lord_dead(conn, pid):
    """True if the lord is dead on Character (is_dead, died_on, health <= 0),
    is no longer the current 'Player', or GameState.game_over has been
    triggered by death_engine.kill."""
    if not pid:
        return True
    row = _one(conn,
               "MATCH (c:Character {id: $c}) "
               "RETURN coalesce(c.is_dead, false), c.died_on, "
               "coalesce(c.health, 60), 'Player' IN c.roles",
               {"c": pid})
    if not row:
        return True
    if (bool(row[0]) or row[1] is not None
            or int(row[2] if row[2] is not None else 60) <= 0
            or not bool(row[3])):
        return True
    if player_id(conn) != pid:
        return True
    try:
        has_go = getattr(conn, "_sov_gs_has_game_over", False)
        if not has_go:
            gs_cols = {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}
            has_go = "game_over" in gs_cols
            if has_go:
                try:
                    setattr(conn, "_sov_gs_has_game_over", True)
                except Exception:
                    pass
        if has_go:
            grow = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.game_over, false)")
            if grow and bool(grow[0]):
                return True
    except Exception as exc:
        print(f"[span] _is_lord_dead game_over skipped: {exc}")
    return False


def guard(conn, pid):
    """Return a refusal reason string if the lord cannot open a span, else None.

    An imprisoned lord IS allowed (prisoner: true is recorded on the span).
    """
    ensure_schema(conn)
    if not pid:
        pid = player_id(conn)
    if not pid:
        return "no player soul"

    d, t = _clock(conn)
    now_min = d.toordinal() * 1440 + t
    if _is_lord_dead(conn, pid):
        return "you are no longer among the living"
    row = _one(conn,
               "MATCH (c:Character {id: $c}) "
               "RETURN coalesce(c.collapsed_until, 0)",
               {"c": pid})
    if row and int(row[0] or 0) > now_min:
        return "you have collapsed and cannot keep a span"

    formal = _in_formal_session()
    if formal == "moot":
        return "the moot is sitting"
    if formal == "council":
        return "the council is sitting"

    if _in_active_parley(conn, pid):
        return "you are in parley"

    if _on_road_journey(conn, pid):
        return "you are on the road"

    if _in_war_field_scene(conn):
        return "the field holds you"

    if _vampire_outdoors(conn, pid):
        return "step under a roof before keeping a span"

    return None


# ---------------------------------------------------------------------------
# Seen-set & "while you are away" helpers
# ---------------------------------------------------------------------------

def _unread_letters_for(conn, pid):
    """Sorted list of unread letter ids addressed to `pid`."""
    if not pid:
        return []
    try:
        from db import post_engine as pe
        ids = [l["id"] for l in pe.all_letters(conn)
               if l.get("recipient_cid") == pid
               and l.get("state") in _UNREAD_STATES]
        return sorted(ids)
    except Exception as exc:
        print(f"[span] _unread_letters_for skipped: {exc}")
        return []


def _lord_title_ids(conn, pid):
    """(top_war_title, set_of_relevant_titles) for the lord's realm."""
    held = {r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN t.id ORDER BY t.id", {"c": pid})} if pid else set()
    top = None
    try:
        from db import war_engine as we
        we.ensure_schema(conn)
        _p, war_top, _k = we._player_war_title(conn)
        top = war_top
        if war_top:
            held.add(war_top)
            ctx = we.WarContext(conn, 0)
            rtop = ctx.realm_top(war_top)
            if rtop:
                held.add(rtop)
    except Exception as exc:
        print(f"[span] _lord_title_ids skipped: {exc}")
    return top, held


def _wars_for_lord(conn, pid):
    """{war_id: war_summary} for active wars involving the lord's realm or titles."""
    top, titles = _lord_title_ids(conn, pid)
    if not titles:
        return {}
    # "On me" is the lord's OWN titles and the title he fights under — never
    # his liege's realm top, which `titles` also carries so that the liege's
    # wars still wake him (as a declinable 'war', not the must-attend kind).
    own = {r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN t.id ORDER BY t.id", {"c": pid})} if pid else set()
    if top:
        own.add(top)
    out = {}
    try:
        from db import war_engine as we
        we.ensure_schema(conn)
        for w in we.active_wars(conn):
            atk = w.get("attacker_title")
            dfn = w.get("defender_title")
            goal = w.get("goal_title")
            if atk in titles or dfn in titles or goal in titles:
                det = we._det(w.get("detail"))
                a_name = we._collapse_name(det.get("atk_name") or atk or "")
                d_name = we._collapse_name(det.get("def_name") or dfn or "")
                cb_name = det.get("cb_name") or w.get("cb") or "a grievance"
                out[w["id"]] = {
                    "id": w["id"],
                    "cb": w.get("cb") or "",
                    "attacker_title": atk or "",
                    "defender_title": dfn or "",
                    "goal_title": goal or "",
                    "status": w.get("status") or "",
                    "started_day": int(w.get("started_day") or 0),
                    "declared_on_me": bool(dfn in own or goal in own),
                    # the herald's day (war_engine): word of a war reaches a lord three days after
                    "delivery_day": int(det.get("delivery_day") or 0),
                    "line": f"{a_name} wars upon {d_name} — {cb_name}.",
                }
    except Exception as exc:
        print(f"[span] _wars_for_lord skipped: {exc}")
    return out


def _lands_attacked_for_lord(conn, pid, day_ord):
    """{attack_key: summary} for any hostile host entering or besieging a county
    the lord holds on `day_ord`."""
    if not pid:
        return {}
    out = {}
    try:
        from db import war_engine as we
        we.ensure_schema(conn)
        own_titles = {r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.id ORDER BY t.id", {"c": pid})}
        _p, war_top, _k = we._player_war_title(conn)
        if not own_titles and war_top:
            own_titles.add(war_top)

        own_counties = {}
        for cid, cname in _rows(
                conn,
                "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode)"
                "-[:CAPITAL_LOCATION]->(l:LocationNode) "
                "WHERE l.type = 'County' "
                "RETURN l.id, l.name ORDER BY l.id",
                {"c": pid}):
            if cid:
                own_counties[cid] = cname or cid
        for tid in sorted(own_titles):
            fort = we._county_fort(conn, tid)
            cid = we._county_of(conn, fort) if fort else None
            if cid and cid not in own_counties:
                r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                         {"id": cid})
                own_counties[cid] = (r[0] if r and r[0] else cid)
        if not own_counties:
            fort = _player_fort(conn, pid)
            cid = we._county_of(conn, fort) if fort else None
            if cid:
                r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                         {"id": cid})
                own_counties[cid] = (r[0] if r and r[0] else cid)
        if not own_counties and not own_titles:
            return {}

        checked_hosts = set()
        for w in we.active_wars(conn):
            wid = str(w.get("id") or "")
            atk = w.get("attacker_title") or ""
            dfn = w.get("defender_title") or ""
            goal = w.get("goal_title") or ""
            lord_is_atk = bool(own_titles & {atk})
            lord_is_def = bool(own_titles & {dfn, goal})

            sg = we.siege_state(w)
            sg_active = bool(
                isinstance(sg, dict) and sg and not sg.get("fallen_day")
                and int(sg.get("invest_day") or 0) <= int(day_ord)
            )
            sg_county = we._county_of(conn, sg.get("target_loc")) if sg_active else None
            sg_title = (sg.get("target_title") or goal or "") if sg_active else ""
            if sg_active and atk not in own_titles and (
                (sg_county and sg_county in own_counties)
                or (sg_title and sg_title in own_titles)
                or bool(sg.get("player"))
            ):
                cid = sg_county if (sg_county and sg_county in own_counties) else (
                    next(iter(own_counties.keys())) if own_counties else (sg_county or "")
                )
                cname = own_counties.get(cid) or sg.get("fort_name") or cid or "your lands"
                ref_id = str(sg.get("host_id") or wid or cid)
                key = f"siege|{wid or ref_id}|{cid}"
                out[key] = {
                    "key": key,
                    "ref": ref_id,
                    "county_id": cid,
                    "besieged": True,
                    "line": f"A hostile host has laid siege to {cname}.",
                }

            # _hosts_of returns {side: host_row} — iterate the rows, not the keys.
            for h in (we._hosts_of(conn, wid) or {}).values():
                hid = str(h.get("id") or "")
                if hid:
                    checked_hosts.add(hid)
                if h.get("state") == "disbanded":
                    continue
                owner_t = h.get("owner_title") or ""
                if owner_t in own_titles:
                    continue
                side = h.get("side") or ""
                if lord_is_atk and side == "attacker":
                    continue
                if lord_is_def and side == "defender":
                    continue
                h_county = we.host_county_on(conn, h, day_ord) or we._county_of(conn, h.get("loc_id"))
                if not h_county or h_county not in own_counties:
                    continue
                cname = own_counties.get(h_county) or h_county
                is_besieging = (h.get("state") == "besieging") or bool(
                    sg_active and (sg_county == h_county or sg_title in own_titles)
                )
                if is_besieging:
                    key = f"siege|{wid or hid}|{h_county}"
                    out[key] = {
                        "key": key,
                        "ref": hid or wid or h_county,
                        "county_id": h_county,
                        "besieged": True,
                        "line": f"A hostile host has laid siege to {cname}.",
                    }
                else:
                    key = f"enter|{hid}|{h_county}"
                    out[key] = {
                        "key": key,
                        "ref": hid or wid or h_county,
                        "county_id": h_county,
                        "besieged": False,
                        "line": f"A hostile host has entered {cname}.",
                    }

        for (hid,) in _rows(conn,
                            "MATCH (h:HostNode) WHERE h.state <> 'disbanded' "
                            "RETURN h.id ORDER BY h.id"):
            if not hid or hid in checked_hosts:
                continue
            # war_engine has no _host_row (a phantom; the AttributeError ended the
            # whole scan in the except below); host_orders loads one host by id.
            from db import host_orders as _ho
            h = _ho._host_by_id(conn, hid)
            if not h:
                continue
            owner_t = h.get("owner_title") or ""
            if owner_t in own_titles:
                continue
            h_county = we.host_county_on(conn, h, day_ord) or we._county_of(conn, h.get("loc_id"))
            if not h_county or h_county not in own_counties:
                continue
            cname = own_counties.get(h_county) or h_county
            is_besieging = (h.get("state") == "besieging")
            if is_besieging:
                key = f"siege|{hid}|{h_county}"
                out[key] = {
                    "key": key,
                    "ref": str(hid),
                    "county_id": h_county,
                    "besieged": True,
                    "line": f"A hostile host has laid siege to {cname}.",
                }
            else:
                key = f"enter|{hid}|{h_county}"
                out[key] = {
                    "key": key,
                    "ref": str(hid),
                    "county_id": h_county,
                    "besieged": False,
                    "line": f"A hostile host has entered {cname}.",
                }
    except Exception as exc:
        print(f"[span] _lands_attacked_for_lord skipped: {exc}")
    return out


def _living_close_kin(conn, pid):
    """Sorted list of living close kin (spouse, parent, child, sibling) cids."""
    if not pid:
        return []
    ensure_schema(conn)
    kin = set()
    for r in _rows(conn,
                   "MATCH (p:Character {id: $p})-[:MARRIED_TO|IS_PARENT_OF|IS_CHILD_OF]-"
                   "(k:Character) WHERE k.id <> $p AND coalesce(k.is_dead, false) = false "
                   "RETURN DISTINCT k.id ORDER BY k.id",
                   {"p": pid}):
        kin.add(r[0])
    for r in _rows(conn,
                   "MATCH (p:Character {id: $p})<-[:IS_PARENT_OF]-(:Character)"
                   "-[:IS_PARENT_OF]->(k:Character) "
                   "WHERE k.id <> $p AND coalesce(k.is_dead, false) = false "
                   "RETURN DISTINCT k.id ORDER BY k.id",
                   {"p": pid}):
        kin.add(r[0])
    return sorted(kin)


def _sick_until_of(conn, pid):
    if not pid:
        return 0
    ensure_schema(conn)
    try:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.sick_until_day, 0)",
                   {"c": pid})
        return int(row[0] or 0) if row else 0
    except Exception as exc:
        print(f"[span] _sick_until_of skipped: {exc}")
        return 0


def _held_famine_counties(conn, pid, econ_st=None):
    """List of county_ids held by pid that are currently in Famine."""
    if not pid:
        return []
    try:
        from db import econ, econ_catalog as ec
        if econ_st is None:
            econ_st = econ.load(conn)
        famine = []
        for tid, cid, cname in _rows(
                conn,
                "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
                "-[:CAPITAL_LOCATION]->(l:LocationNode) "
                "WHERE l.type = 'County' "
                "RETURN t.id, l.id, l.name ORDER BY l.id",
                {"p": pid}):
            band = econ.band_of(econ_st, cid)
            if not band or band == ec.BAND_ENOUGH:
                raw_b = str(((econ_st.get("counties") or {}).get(cid) or {}).get("band") or "")
                if raw_b == ec.BAND_FAMINE:
                    band = raw_b
            if band == ec.BAND_FAMINE:
                famine.append(cid)
        return sorted(famine)
    except Exception as exc:
        print(f"[span] _held_famine_counties skipped: {exc}")
        return []


def _while_away_ledger(conn, pid, today_ord, now_min):
    """Read-only 'while you are away' ledger for intent()."""
    ensure_schema(conn)
    missions = []
    try:
        from db import finance_engine as fe, officer_missions as om
        fe.ensure_schema(conn)
        fstate = fe._load_state(conn)
        for m in om.view(fstate, pid, day_ord=today_ord):
            if m.get("state") in om.ACTIVE:
                missions.append({
                    "id": m["id"],
                    "kind": m["kind"],
                    "label": m.get("label") or m["kind"],
                    "officer_cid": m.get("officer_cid") or "",
                    "officer_name": _name(conn, m.get("officer_cid")),
                    "target_tid": m.get("target_tid") or "",
                    "due_day": int(m.get("due_day") or 0),
                    "days_left": int(m.get("days_left") or 0),
                    "state": m.get("state") or "running",
                    "phase": m.get("phase") or "at work",
                })
    except Exception as exc:
        print(f"[span] _while_away_ledger missions skipped: {exc}")

    works = []
    try:
        from db import finance_works as fw
        for tid, cid, cname, blob in _rows(
                conn,
                "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
                "-[:CAPITAL_LOCATION]->(l:LocationNode) "
                "WHERE l.type = 'County' "
                "RETURN t.id, l.id, l.name, l.blob ORDER BY l.id",
                {"p": pid}):
            w = fw.works_of(fw._blob_of(blob))
            act = w.get("active")
            if act and act.get("key") in fw.WORKS:
                spec = fw.WORKS[act["key"]]
                needed = fw._weeks_needed(conn, cid, spec)
                done_w = int(act.get("weeks_done") or 0)
                works.append({
                    "county_id": cid,
                    "county_name": cname or cid,
                    "title_id": tid,
                    "key": act["key"],
                    "name": spec["name"],
                    "weeks_done": done_w,
                    "weeks_needed": needed,
                    "weeks_left": max(0, needed - done_w),
                    "started_day": int(act.get("started_day") or 0),
                })
    except Exception as exc:
        print(f"[span] _while_away_ledger works skipped: {exc}")

    wars = list(_wars_for_lord(conn, pid).values())

    instruments = []
    try:
        from db import diplomacy as dp
        dst = dp.load_state(conn)
        for iid, inst in sorted((dst.get("instruments") or {}).items()):
            if inst.get("state") != "riding":
                continue
            # HIS OWN only: an instrument riding TO him is not in his hands, and
            # he cannot know of it (no omniscience - statecraft_api's letters
            # book and diplomacy.riding_from keep the same rule; bf1104d, report
            # 20261104-213443: "Service riding to you - why do I know it is on
            # the way?")
            if inst.get("from_cid") != pid:
                continue
            arr = int(inst.get("arrive_day") or 0)
            instruments.append({
                "id": iid,
                "kind": inst.get("kind") or "",
                "dir": "out" if inst.get("from_cid") == pid else "in",
                "from_cid": inst.get("from_cid") or "",
                "to_cid": inst.get("to_cid") or "",
                "sent_day": int(inst.get("sent_day") or 0),
                "arrive_day": arr,
                "days_left": max(0, arr - today_ord),
            })
    except Exception as exc:
        print(f"[span] _while_away_ledger instruments skipped: {exc}")

    appointments = []
    try:
        from db import appointment_engine as ae
        appointments = _upcoming_appointments(conn, now_min, 90 * 1440)
    except Exception as exc:
        print(f"[span] _while_away_ledger appointments skipped: {exc}")
        appointments = []

    pending_trip = None
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.pending_trip")
        if row and row[0]:
            pt = json.loads(row[0])
            if isinstance(pt, dict) and pt:
                pending_trip = {
                    "trip_id": pt.get("trip_id") or "",
                    "depart_at": pt.get("depart_at"),
                    "muster": pt.get("muster"),
                }
    except Exception as exc:
        print(f"[span] _while_away_ledger pending_trip skipped: {exc}")
        pending_trip = None

    trains = []
    try:
        from db import econ_catalog as ec
        jrow = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
        jlist = json.loads(jrow[0]) if jrow and jrow[0] else []
        for j in jlist if isinstance(jlist, list) else []:
            if not isinstance(j, dict) or j.get("kind") != "merchant_run":
                continue
            cargo = j.get("cargo") or {}
            if cargo.get("sponsor_cid") != pid:
                continue
            if cargo.get("cart_id") or j.get("cart_id"):
                continue
            good = str(cargo.get("good") or "")
            gname = ec.good_name(good) if good in ec.GOODS else good
            o_cid = str(cargo.get("origin_county") or "")
            d_cid = str(cargo.get("dest_county") or "")
            o_name = _loc_name(conn, o_cid) if o_cid else ""
            d_name = _loc_name(conn, d_cid) if d_cid else ""
            legs = j.get("itinerary") or []
            idx = int(j.get("leg_index", 0) or 0)
            # a train row read raw has no road (scarcity P0 lean rows) but keeps its count
            n_legs = len(legs) or int(j.get("n_legs") or 0)
            trains.append({
                "kind": "sponsored_train",
                "trip_id": str(j.get("trip_id") or ""),
                "good": good,
                "good_name": gname,
                "lots": int(cargo.get("lots") or 0),
                "origin_county": o_cid,
                "origin_name": o_name or o_cid,
                "dest_county": d_cid,
                "dest_name": d_name or d_cid,
                "leg": min(n_legs, idx + 1) if n_legs else 0,
                "legs": n_legs,
                "days_left": max(0, n_legs - idx),
                "line": f"Sponsored {gname} train from {o_name or o_cid} to {d_name or d_cid}",
            })
    except Exception as exc:
        print(f"[span] _while_away_ledger trains skipped: {exc}")
        trains = []

    dearth_counties = []
    carts = []
    cogs = []
    try:
        from db import econ, econ_catalog as ec
        econ_st = econ.load(conn)
        for tid, cid, cname in _rows(
                conn,
                "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
                "-[:CAPITAL_LOCATION]->(l:LocationNode) "
                "WHERE l.type = 'County' "
                "RETURN t.id, l.id, l.name ORDER BY l.id",
                {"p": pid}):
            band = econ.band_of(econ_st, cid)
            if not band or band == ec.BAND_ENOUGH:
                raw_b = str(((econ_st.get("counties") or {}).get(cid) or {}).get("band") or "")
                if raw_b in (ec.BAND_DEARTH, ec.BAND_FAMINE):
                    band = raw_b
            if band in (ec.BAND_DEARTH, ec.BAND_FAMINE):
                dearth_counties.append({
                    "kind": "county_dearth",
                    "county_id": cid,
                    "county_name": cname or cid,
                    "title_id": tid,
                    "band": band,
                    "line": f"{cname or cid} is in {band}",
                })

        # Lord's carts and cog (Wave 2, C2)
        top_tid, lord_titles = _lord_title_ids(conn, pid)
        all_lord_titles = set(lord_titles or ())
        if top_tid:
            all_lord_titles.add(top_tid)

        open_span = None
        try:
            st = load(conn)
            op = st.get("open_span")
            if isinstance(op, dict) and op.get("status") == "open":
                open_span = op
        except Exception:
            open_span = None

        start_day = int(open_span.get("start_day") or 0) if open_span else 0
        start_carts = (open_span.get("start_carts") or {}) if open_span else {}
        start_cogs = (open_span.get("start_cogs") or {}) if open_span else {}

        my_carts = {}
        for cart_id, cart in sorted((econ_st.get("carts") or {}).items()):
            if not isinstance(cart, dict):
                continue
            ot = cart.get("owner_title")
            oc = cart.get("owner_cid")
            if (ot and ot in all_lord_titles) or (oc and oc == pid):
                my_carts[cart_id] = cart

        if my_carts or (open_span and start_carts):
            runs_count = 0
            coin_earned = 0
            losses_count = 0
            for cart_id, cart in sorted(my_carts.items()):
                if open_span and start_carts and cart_id in start_carts:
                    sc = start_carts[cart_id]
                    runs_count += max(0, int(cart.get("runs") or 0) - int(sc.get("runs") or 0))
                    coin_earned += max(0, int(cart.get("earned_d") or 0) - int(sc.get("earned_d") or 0))
                else:
                    runs_count += int(cart.get("runs") or 0)
                    coin_earned += int(cart.get("earned_d") or 0)

                lost_day = int(cart.get("lost_day") or 0)
                if lost_day > 0:
                    if not open_span or lost_day >= start_day:
                        losses_count += 1
                elif (cart.get("last") or {}).get("outcome") in ("lost", "killed", "wrecked", "robbed"):
                    last_day = int((cart.get("last") or {}).get("day") or 0)
                    if not open_span or last_day >= start_day:
                        losses_count += 1

            if open_span and start_carts:
                for sc_id in start_carts:
                    if sc_id not in (econ_st.get("carts") or {}):
                        losses_count += 1

            if losses_count == 0:
                losses_str = "no losses on the road"
            elif losses_count == 1:
                losses_str = "1 lost on the road"
            else:
                losses_str = f"{losses_count} lost on the road"

            cart_label = "The lord's carts" if len(my_carts) != 1 else "The lord's cart"
            cart_line = (
                f"{cart_label}: {runs_count} {'run' if runs_count == 1 else 'runs'} made, "
                f"{coin_earned}d earned, {losses_str}"
            )
            carts.append({
                "kind": "lord_carts",
                "count": len(my_carts),
                "runs": runs_count,
                "earned_d": coin_earned,
                "losses": losses_count,
                "line": cart_line,
            })

        my_cogs = {}
        for cog_id, cog in sorted((econ_st.get("cogs") or {}).items()):
            if not isinstance(cog, dict):
                continue
            ot = cog.get("owner_title")
            oc = cog.get("owner_cid")
            if (ot and ot in all_lord_titles) or (oc and oc == pid):
                my_cogs[cog_id] = cog

        if my_cogs or (open_span and start_cogs):
            cog_runs_count = 0
            cog_coin_earned = 0
            cog_losses_count = 0
            for cog_id, cog in sorted(my_cogs.items()):
                if open_span and start_cogs and cog_id in start_cogs:
                    sc = start_cogs[cog_id]
                    cog_runs_count += max(0, int(cog.get("runs") or 0) - int(sc.get("runs") or 0))
                    cog_coin_earned += max(0, int(cog.get("earned_d") or 0) - int(sc.get("earned_d") or 0))
                else:
                    cog_runs_count += int(cog.get("runs") or 0)
                    cog_coin_earned += int(cog.get("earned_d") or 0)

                lost_day = int(cog.get("lost_day") or 0)
                if lost_day > 0:
                    if not open_span or lost_day >= start_day:
                        cog_losses_count += 1
                elif (cog.get("last") or {}).get("outcome") in ("lost", "wrecked", "pirates"):
                    last_day = int((cog.get("last") or {}).get("day") or 0)
                    if not open_span or last_day >= start_day:
                        cog_losses_count += 1

            if open_span and start_cogs:
                for sc_id in start_cogs:
                    if sc_id not in (econ_st.get("cogs") or {}):
                        cog_losses_count += 1

            if cog_losses_count == 0:
                cog_losses_str = "no losses at sea"
            elif cog_losses_count == 1:
                cog_losses_str = "1 lost at sea"
            else:
                cog_losses_str = f"{cog_losses_count} lost at sea"

            cog_label = "The lord's cogs" if len(my_cogs) > 1 else "The lord's cog"
            cog_line = (
                f"{cog_label}: {cog_runs_count} {'run' if cog_runs_count == 1 else 'runs'} made, "
                f"{cog_coin_earned}d earned, {cog_losses_str}"
            )
            cogs.append({
                "kind": "lord_cogs",
                "count": len(my_cogs),
                "runs": cog_runs_count,
                "earned_d": cog_coin_earned,
                "losses": cog_losses_count,
                "line": cog_line,
            })
    except Exception as exc:
        print(f"[span] _while_away_ledger econ block skipped: {exc}")
        dearth_counties = []
        carts = []
        cogs = []

    lines = ([t["line"] for t in trains]
             + [c["line"] for c in dearth_counties]
             + [c["line"] for c in carts]
             + [c["line"] for c in cogs])

    return {
        "missions": missions,
        "works": works,
        "wars": wars,
        "instruments": instruments,
        "appointments": appointments,
        "pending_trip": pending_trip,
        "trains": trains,
        "sponsored_trains": trains,
        "dearth_counties": dearth_counties,
        "carts": carts,
        "cogs": cogs,
        "lines": lines,
    }


def public_span(span):
    """Return a client-safe shallow copy of a span dict without private `npc_picks`."""
    if not isinstance(span, dict):
        return span
    if "npc_picks" not in span:
        return span
    return {k: v for k, v in span.items() if k != "npc_picks"}


def strip_private_span(payload):
    """Strip private `npc_picks` from any client-facing span response dict."""
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    if "span" in out:
        out["span"] = public_span(out["span"])
    if "open_span" in out:
        out["open_span"] = public_span(out["open_span"])
    if isinstance(out.get("history"), list):
        out["history"] = [public_span(h) for h in out["history"]]
    return out


def intent(conn, pid=None, days=None):
    """Read-only payload for GET /api/span/intent."""
    _bind_conn(conn)
    if not pid:
        pid = player_id(conn)
    d, t = _clock(conn)
    today_ord = d.toordinal()
    now_min = today_ord * 1440 + t
    refusal = guard(conn, pid)
    st = load(conn)
    open_span = st.get("open_span")
    if not (isinstance(open_span, dict) and open_span.get("status") == "open"):
        open_span = None
    ledger = _while_away_ledger(conn, pid, today_ord, now_min) if pid else {
        "missions": [], "works": [], "wars": [], "instruments": [],
        "appointments": [], "pending_trip": None,
        "trains": [], "sponsored_trains": [], "dearth_counties": [],
        "carts": [], "cogs": [], "lines": [],
    }
    pursuits_menu = []
    if pid:
        try:
            from db import span_pursuits
            pursuits_menu = span_pursuits.lord_menu(conn, pid, open_span)
        except Exception as exc:
            print(f"[span] lord_menu skipped: {exc}")
    v_warn, v_safe = _vampire_thirst_warning(_vampire_thirst_info(conn, pid, now_min), days=days)
    return {
        "ok": refusal is None or open_span is not None,
        "spans": list(SPANS),
        "slots": dict(SLOTS_FOR_DAYS),
        "wakes": dict(DEFAULT_WAKES),
        "wake_labels": dict(WAKE_LABELS),
        "refusal": refusal,
        "open_span": public_span(open_span),
        "pursuits": pursuits_menu,
        "vampire_thirst_warning": v_warn,
        "vampire_safe_days": v_safe,
        "prisoner": _is_prisoner(conn, pid),
        "while_away": ledger,
        "ledger": ledger,
        "missions": ledger["missions"],
        "works": ledger["works"],
        "wars": ledger["wars"],
        "instruments": ledger["instruments"],
        "appointments": ledger["appointments"],
        "pending_trip": ledger["pending_trip"],
        "trains": ledger["trains"],
        "sponsored_trains": ledger["sponsored_trains"],
        "dearth_counties": ledger["dearth_counties"],
        "carts": ledger.get("carts") or [],
        "cogs": ledger.get("cogs") or [],
        "lines": ledger["lines"],
        "history": [public_span(h) for h in (st.get("history") or [])],
        "day": today_ord,
        "date": d.isoformat(),
        "time": t,
    }


# ---------------------------------------------------------------------------
# League helpers & begin / step / carry_on / stop / chronicle
# ---------------------------------------------------------------------------

def _player_fort(conn, pid):
    try:
        from db import post_engine as pe
        place = pe.place_of_char(conn, pid)
        if place:
            row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                       {"id": place})
            if row and row[0] == "Fortification":
                return place
    except Exception as exc:
        print(f"[span] _player_fort place_of_char skipped: {exc}")
    try:
        import tick_engine
        settlement = tick_engine._player_settlement(_locations(conn))
        if settlement:
            row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                       {"id": settlement})
            if row and row[0] == "Fortification":
                return settlement
    except Exception as exc:
        print(f"[span] _player_fort _player_settlement skipped: {exc}")
    return None


def _fort_here(conn, pid):
    """The fortification the lord STANDS in now (word.lord_place), else his own
    (_player_fort). Why apart from _player_fort: that is his BED's roof and the
    bed does not move when he lodges at another castle, so anything that offers
    him PEOPLE (league, befriend/flirt targets) would show home's souls while he
    is a guest elsewhere (user 11-05). _player_fort stays for his own lands/seat."""
    try:
        from db import word
        place = word.lord_place(conn, pid)
        if place:
            row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                       {"id": place})
            if row and row[0] == "Fortification":
                return place
    except Exception as exc:
        print(f"[span] _fort_here lord_place skipped: {exc}")
    return _player_fort(conn, pid)


def _lord_abroad(conn, pid):
    """True when the lord stands somewhere other than his own seat. Council and
    moot wake-ups belong to the HOME seat, so they must not wake him abroad."""
    try:
        from db import word
        here = word.lord_place(conn, pid)
        seat = word.seat_of(conn, pid)
        return bool(here and seat and here != seat)
    except Exception as exc:
        print(f"[span] _lord_abroad skipped: {exc}")
        return False


def _prisoner_cids(conn):
    """All Character ids currently holding a PRISONER_OF edge (locked in cells)."""
    try:
        return {
            str(r[0]) for r in _rows(
                conn, "MATCH (c:Character)-[:PRISONER_OF]->() RETURN DISTINCT c.id"
            ) if r and r[0]
        }
    except Exception:
        return set()


def _league_cids(conn, pid, now_min):
    """Current league cids from idle_engine.priority_queue."""
    # _fort_here: the people around him are the castle he is IN (user 11-05)
    fort_id = _fort_here(conn, pid)
    if not fort_id or not pid:
        return []
    try:
        from db import drama_engine as de, idle_engine as ie
        roster = de._load_roster(conn, fort_id)
        locs = _locations(conn)
        pq = ie.priority_queue(conn, fort_id, roster, pid, locs, now_min)
        jailed = _prisoner_cids(conn)
        return [m["cid"] for _score, m, _why in pq if m.get("cid") and m["cid"] not in jailed]
    except Exception as exc:
        print(f"[span] league priority_queue skipped: {exc}")
        return []


def _normalize_wakes(wakes):
    out = dict(DEFAULT_WAKES)
    if isinstance(wakes, dict):
        for k, v in wakes.items():
            out[str(k)] = bool(v)
    return out


def _prepared_items(conn, pid, league, span_like):
    """Every league soul's menu and (system, user) messages, built on the request
    thread (Kuzu reads) so the background job never touches the connection."""
    from db import span_choice
    prepared = {}
    for lcid in league:
        if not lcid or lcid == pid:
            continue
        menu = span_choice.menu_for(
            conn, lcid, span_like, league_cids=league, lord_id=pid
        )
        span_choice._soul_traits_and_roles(conn, lcid)
        ctx = span_choice._snapshot_for_soul(
            conn, lcid, span_like, lord_id=pid
        )
        messages = (
            span_choice.build_messages(conn, lcid, span_like, menu, ctx)
            if ctx is not None else None
        )
        prepared[str(lcid)] = {"menu": menu, "messages": messages}
    return prepared


def prepare_choices(conn, pid, days):
    """The Span book was opened: ask the household what they will set themselves
    to NOW, so the thinking happens while the lord chooses. Nothing is written to
    the world or the span state; the picks wait in span_choice's memory until Go
    (`begin`) adopts them, or `cancel_prepare_choices` throws them away.

    The batch is keyed by the id `begin` would give the span (pid, clock minute,
    history count), so Go finds it by id and nothing is copied; it also carries the
    day count it was asked for, because the prompt names the span's days and dates.
    Idempotent: the same days again while a batch exists starts nothing. Other days
    supersede the old batch (cancelled) with a new one asked for those days."""
    _bind_conn(conn)
    if not pid:
        pid = player_id(conn)
    try:
        days_int = int(days)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "days must be a number"}
    st = load(conn)
    existing = st.get("open_span")
    if isinstance(existing, dict) and existing.get("status") == "open":
        return {"ok": False, "reason": "a span is already open"}
    if days_int < 3 or days_int > 90:
        # a span of 1-2 days asks no one: drop any batch asked for other days
        from db import span_choice
        span_choice.cancel_prepare()
        return {"ok": True, "status": "not_needed", "days": days_int}
    why = guard(conn, pid)
    if why:
        return {"ok": False, "reason": why}

    d, t = _clock(conn)
    start_day = d.toordinal()
    start_min = int(t)
    abs_min = start_day * 1440 + start_min
    league = _league_cids(conn, pid, abs_min)
    npc_league = [c for c in dict.fromkeys(league) if c and c != pid]
    if not npc_league:
        return {"ok": True, "status": "not_needed", "days": days_int}
    hist_count = len(st.get("history") or [])
    span_id = f"spn_{_crc(f'{pid}|{abs_min}|{hist_count}'):08x}"

    from db import span_choice
    # minutes pass while the book is open (the clock is claimed only on Go): a batch
    # asked earlier today for these days and souls is still the one
    span_id = span_choice.find_prepared(days_int, npc_league, start_day) or span_id
    ent = span_choice.prepared_for(span_id, days_int, npc_league)
    if ent is not None:
        return {"ok": True, "status": "already", "token": span_id,
                "days": days_int, "asked": len(npc_league),
                "arrived": len(span_choice.results(span_id))}
    # anything prepared before (other days, other clock) is stale now
    span_choice.cancel_prepare()

    span_like = {
        "id": span_id, "pid": pid, "lord_id": pid,
        "league": list(league), "start_day": start_day,
        "start_min": start_min, "days": days_int, "status": "preparing",
    }
    import tick_engine
    client = getattr(tick_engine, "_ai_client", None)
    prepared = _prepared_items(conn, pid, league, span_like)
    span_choice.start(conn, client, span_like, league, pid,
                      prepared=prepared, as_prepare=True)
    return {"ok": True, "status": "started", "token": span_id,
            "days": days_int, "asked": len(npc_league), "arrived": 0}


def cancel_prepare_choices():
    """The Span book was closed without Go: discard the prepared batch. A model
    call already in flight may finish; its answer is dropped, never written."""
    from db import span_choice
    gone = span_choice.cancel_prepare()
    return {"ok": True, "cancelled": len(gone)}


def begin(conn, pid, days, slots=None, wakes=None):
    """Open a new span and store it in GameState.span_state."""
    _bind_conn(conn)
    if not pid:
        pid = player_id(conn)
    st = load(conn)
    existing = st.get("open_span")
    if isinstance(existing, dict) and existing.get("status") == "open":
        existing_pid = existing.get("pid") or existing.get("lord_id")
        if existing_pid and _is_lord_dead(conn, existing_pid):
            d_ex, t_ex = _clock(conn)
            _finish(conn, existing_pid, st, d_ex.toordinal() * 1440 + int(t_ex))
            save(conn, st)
        else:
            return {"ok": False, "reason": "a span is already open",
                    "open_span": public_span(existing)}

    why = guard(conn, pid)
    if why:
        return {"ok": False, "reason": why}

    try:
        days_int = int(days)
    except (TypeError, ValueError) as exc:
        print(f"[span] begin days parse skipped: {exc}")
        return {"ok": False, "reason": "a span runs between one and ninety days"}
    if days_int < 1 or days_int > 90:
        return {"ok": False, "reason": "a span runs between one and ninety days"}

    _settle_carried_for_span(conn, pid)

    # Validate the lord's pursuit slots against lord_menu.
    from db import span_pursuits
    ok_slots, slot_err, normalized_slots = span_pursuits.validate_lord_slots(
        conn, pid, slots, days_int
    )
    if not ok_slots:
        return {"ok": False, "reason": slot_err or "invalid pursuit slots"}

    # End a running pastime via pastime_engine's own end path.
    try:
        from db import pastime_engine
        if pastime_engine.active(conn):
            pastime_engine.clear(conn)
    except Exception as exc:
        print(f"[span] pastime stop skipped: {exc}")

    # Clear the lord's sneaking.
    try:
        from db import sneak_state
        sneak_state.clear_sneaking(conn, pid, reason="span")
    except Exception as exc:
        print(f"[span] sneak clear skipped: {exc}")

    # Close any live background NPC talk before jumping days so its participants
    # are not left stranded "busy" across spans (deadlocking moots and errands).
    try:
        from db import npc_scene
        if npc_scene.live() is not None:
            npc_scene.close_for_exit("the realm slept")
    except Exception as exc:
        print(f"[span] background scene close skipped: {exc}")

    d, t = _clock(conn)
    start_day = d.toordinal()
    start_min = int(t)
    abs_min = start_day * 1440 + start_min
    _resolve_keep_errands_for_span(conn, abs_min, pid=pid, midnight=False)
    # Anchor an un-stamped vampire blood bar at span start (NEVER auto-feed).
    try:
        from db import vampire as _vamp_b
        if _vamp_b.is_vampire_cid(conn, pid):
            vrow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.need_thirst_at, 0)", {"c": pid})
            if vrow and int(vrow[0] or 0) <= 0:
                conn.execute("MATCH (c:Character {id: $c}) SET c.need_thirst_at = $at",
                             {"c": pid, "at": int(abs_min)})
    except Exception as exc:
        print(f"[span] vampire thirst anchor skipped: {exc}")

    # Clear dangling walk/seek/goto state for every soul in priority_queue
    # using idle_engine.forget (its own reset/forget function).
    league = _league_cids(conn, pid, abs_min)
    for cid in league:
        try:
            from db import idle_engine
            idle_engine.forget(cid)
        except Exception as exc:
            print(f"[span] idle forget {cid} skipped: {exc}")

    from db import diplomacy as dp
    unread_ids = _unread_letters_for(conn, pid)
    pending_ids = [p["inst_id"] for p in dp.pending_for(conn, pid) if not p.get("unread") or (p.get("letter_id") or "") in set(unread_ids)]
    wars_map = _wars_for_lord(conn, pid)
    attacks_map = _lands_attacked_for_lord(conn, pid, start_day)
    kin_ids = _living_close_kin(conn, pid)
    prisoner = _is_prisoner(conn, pid)
    # _fort_here: stored on the span and read by span_pursuits as the target fort,
    # so it must be the castle he stands in, not his bed's (user 11-05)
    fort_id = _fort_here(conn, pid) or ""

    # Snapshot lord's carts, cogs and famine counties at the start of the span
    start_carts = {}
    start_cogs = {}
    seen_famine = []
    try:
        from db import econ
        econ_st = econ.load(conn)
        top_tid, lord_titles = _lord_title_ids(conn, pid)
        all_lord_titles = set(lord_titles or ())
        if top_tid:
            all_lord_titles.add(top_tid)
        for cid, cart in sorted((econ_st.get("carts") or {}).items()):
            if not isinstance(cart, dict):
                continue
            ot = cart.get("owner_title")
            oc = cart.get("owner_cid")
            if (ot and ot in all_lord_titles) or (oc and oc == pid):
                start_carts[cid] = {
                    "runs": int(cart.get("runs") or 0),
                    "earned_d": int(cart.get("earned_d") or 0),
                }
        for cid, cog in sorted((econ_st.get("cogs") or {}).items()):
            if not isinstance(cog, dict):
                continue
            ot = cog.get("owner_title")
            oc = cog.get("owner_cid")
            if (ot and ot in all_lord_titles) or (oc and oc == pid):
                start_cogs[cid] = {
                    "runs": int(cog.get("runs") or 0),
                    "earned_d": int(cog.get("earned_d") or 0),
                }
        seen_famine = _held_famine_counties(conn, pid, econ_st=econ_st)
    except Exception as exc:
        print(f"[span] begin econ snapshot skipped: {exc}")

    hist_count = len(st.get("history") or [])
    span_id = f"spn_{_crc(f'{pid}|{abs_min}|{hist_count}'):08x}"
    # A batch PREPARED when the book opened, for these days and this household, earlier
    # this same game day: the span takes ITS id, so the picks already made (and those
    # still being thought) are this span's (span_choice.find_prepared). Minutes pass
    # between the book opening and Go - the clock is claimed only on Go.
    try:
        from db import span_choice as _sc_prep
        _prep_sid = _sc_prep.find_prepared(
            days_int, [c for c in dict.fromkeys(league or []) if c and c != pid], start_day)
        if _prep_sid and _prep_sid not in {str((h or {}).get("id") or "")
                                           for h in (st.get("history") or [])
                                           if isinstance(h, dict)}:
            span_id = _prep_sid
    except Exception as exc:
        print(f"[span] prepared id lookup skipped: {exc}")
    open_span = {
        "id": span_id,
        "pid": pid,
        "lord_id": pid,
        "fort_id": fort_id,
        "league": list(league),
        "start_day": start_day,
        "start_min": start_min,
        "days": days_int,
        "done": 0,
        "slots": normalized_slots,
        "npc_picks": {},
        "plan_notes_written": [],
        "edge_totals": {},
        "skill_gains": {},
        "beat_log": [],
        "petitions": [],
        "flirt_triumphs": [],
        "home_deeds_count": 0,
        "home_deed_lines": [],
        "wakes": _normalize_wakes(wakes),
        "seen_pending": pending_ids,
        "seen_unread": len(unread_ids),
        "seen_unread_ids": unread_ids,
        "seen_wars": sorted(wars_map.keys()),
        "seen_attacks": sorted(attacks_map.keys()),
        "seen_kin": kin_ids,
        "seen_dead_targets": [],
        "seen_sick_until": _sick_until_of(conn, pid),
        "seen_appointments": [],
        "seen_famine": seen_famine,
        "seen_fledgling_starve": {},
        "start_carts": start_carts,
        "start_cogs": start_cogs,
        "headlines": [],
        "wake": None,
        "status": "open",
        "prisoner": prisoner,
    }

    # Kick off 2A's NPC pursuit choice batch for the idle league when days >= 3.
    # Build every soul's menu and messages on the request thread so the background
    # job never touches the Kuzu connection. Plan notes and persisted picks are
    # written on the request thread in span_engine.step.
    # A batch PREPARED when the lord opened the book (prepare_choices) is adopted
    # as it stands: souls already decided keep their picks, those still thinking
    # land later through the same store. Go never waits on the model.
    adopted = False
    if days_int >= 3 and league:
        try:
            import os
            import tick_engine
            from db import span_choice
            npc_league = [c for c in dict.fromkeys(league) if c and c != pid]
            if span_choice.adopt_prepared(span_id, days_int, npc_league):
                adopted = True
            else:
                client = getattr(tick_engine, "_ai_client", None)
                prepared = _prepared_items(conn, pid, league, open_span)
                span_choice.start(
                    conn, client, open_span, league, pid, prepared=prepared
                )
                if client is None or os.environ.get("SOVEREIGN_NO_LLM") == "1":
                    ev = span_choice._EVENTS.get(span_id)
                    if ev is not None:
                        ev.wait(timeout=5.0)
        except Exception as exc:
            print(f"[span] span_choice.start skipped: {exc}")
    else:
        try:
            from db import span_choice
            span_choice.cancel_prepare()   # a book opened for a span that is not asked
        except Exception as exc:
            print(f"[span] cancel_prepare skipped: {exc}")

    try:
        settle_unanswered(conn, st, abs_min)     # last span's unanswered asks: 'pass'
    except Exception as exc:
        print(f"[span] settle asks skipped: {exc}")
    _clear_vampire_wakes(conn)
    st["open_span"] = open_span
    save(conn, st)
    if days_int >= 3 and league:
        try:
            from db import span_choice
            span_choice.add_helper(span_id)   # the span is open now: a second lane
        except Exception as exc:
            print(f"[span] add_helper skipped: {exc}")
    return {"ok": True, "span": public_span(open_span), "prepared": adopted}


def _engagements_on(conn, ctx, d, now_min):
    """The lord's own engagements on date `d` still to come after `now_min`:
    [{kind, key, ref, at, label}], soonest first. kind is 'appointment',
    'council' or 'moot'. Read through calendar_view's own day gather (rules
    for a future day, the minted sittings for today) so the Span and the
    calendar cannot disagree. A sitting already risen is not an engagement
    (the bug it prevents: a wake for a council that had already sat); a moot
    counts only when cases await it (the lord is not stopped for an empty
    hall)."""
    from db import calendar_view as cv
    d_ord = d.toordinal()
    out = []
    # council and moot are HOME-seat sittings (ctx.seat): abroad they must not wake him
    abroad = _lord_abroad(conn, getattr(ctx, "pid", None))
    node_state = {}
    try:
        for n in ctx.nodes_for(d_ord):
            if n.get("type") in ("council_sitting", "moot_sitting"):
                node_state[n["type"]] = n
    except Exception as exc:
        print(f"[span] engagement nodes skipped: {exc}")
    for e in cv._entries_for(ctx, d, with_birthdays=False):
        kind = e.get("kind")
        if kind not in ("appointment", "council", "moot") or "minute" not in e:
            continue
        at = d_ord * 1440 + int(e["minute"])
        if at <= int(now_min):
            continue
        if kind == "appointment":
            # knightings and swearings are the lord's meetings too
            if str(e.get("state") or "") in _DONE_STATES or not e.get("ref"):
                continue
            out.append({"kind": kind, "key": e["ref"], "ref": e["ref"],
                        "at": at, "label": e.get("title") or "An appointment"})
            continue
        if abroad:
            continue
        node = node_state.get("council_sitting" if kind == "council"
                              else "moot_sitting")
        if node and str(node.get("state") or "") in _DONE_STATES:
            continue
        if not ctx.seat.get("fort_id"):
            continue
        if kind == "moot":
            try:
                from db import moot_session as ms
                seat = ms.seat_of(conn, ctx.seat["fort_id"])
                if not seat or not seat.get("is_player"):
                    continue
                det = (node or {}).get("detail") or {}
                if node:
                    waiting = bool(det.get("heard") or det.get("read"))
                else:
                    heard, read = ms.split_docket(
                        conn, seat["county_id"],
                        before_minute=at + ms.MOOT_DURATION_MIN)
                    waiting = bool(heard or read)
            except Exception as exc:
                print(f"[span] moot docket check skipped: {exc}")
                continue
            if not waiting:
                continue
        out.append({"kind": kind, "key": f"{kind}|{d_ord}",
                    "ref": (node or {}).get("id") or "", "at": at,
                    "label": e.get("title") or kind})
    out.sort(key=lambda x: (x["at"], x["key"]))
    return out


def next_engagement(conn, pid, now_min=None, days=14):
    """GET /api/calendar/next_engagement: the lord's next appointment, council
    sitting or moot at his seat, {minute (absolute), label, kind}, or None."""
    from db import calendar_view as cv
    if now_min is None:
        d0, t0 = _clock(conn)
        now_min = d0.toordinal() * 1440 + int(t0)
    ctx = cv._Ctx(conn, pid)
    start = datetime.date.fromordinal(int(now_min) // 1440)
    for i in range(int(days) + 1):
        d = datetime.date.fromordinal(start.toordinal() + i)
        found = _engagements_on(conn, ctx, d, now_min)
        if found:
            e = found[0]
            # minutes_until: the client has no absolute clock of its own (bf1104 'wait until')
            return {"minute": int(e["at"]), "label": e["label"],
                    "kind": e["kind"], "minutes_until": int(e["at"]) - int(now_min)}
    return None


def _wake_engagements(conn, pid, open_span, d, now_min):
    """The engagements on `d` that would raise a wake: switched on, not yet
    raised for this span (carrying on past one must never wake again for
    the same sitting). Soonest first."""
    from db import calendar_view as cv
    wakes = open_span.get("wakes") or DEFAULT_WAKES
    seen = set(open_span.get("seen_engagements") or [])
    seen |= set(open_span.get("seen_appointments") or [])
    try:
        ctx = cv._Ctx(conn, pid)
        found = _engagements_on(conn, ctx, d, now_min)
    except Exception as exc:
        print(f"[span] engagement wake lookup skipped: {exc}")
        return []
    return [e for e in found
            if wakes.get(e["kind"], True) and e["key"] not in seen]


def _engagement_wake(conn, open_span, eng, now_min):
    """Mark `eng` raised and build its wake dict."""
    open_span.setdefault("seen_engagements", []).append(eng["key"])
    if eng["kind"] == "appointment":
        from db import appointment_engine as ae
        open_span.setdefault("seen_appointments", []).append(eng["key"])
        node = ae._node(conn, eng["ref"]) or {}
        with_name = node.get("desc") or "someone"
        room_name = node.get("room_name") or "the appointed place"
        text = (f"Your appointment with {with_name} at {room_name} "
                f"({ae.when_text(int(eng['at']), int(now_min))}) is at hand.")
    elif eng["kind"] == "council":
        text = "The council is about to sit."
    else:
        text = "The lord's moot is about to sit."
    return {"kind": eng["kind"], "ref": eng["ref"], "text": text,
            "may_carry_on": True}


def _deal_span_bars(conn, pid, open_span, landing_min, tag):
    """The lord eats and sleeps through a span: deal his bars (and his
    league's) at every day step and wake, not only in _finish. The bug it
    prevents: needs.read() extrapolates from the last stamp across every
    elapsed day, so a mid-span wake showed Starving and Exhausted."""
    from db import needs
    cids = [c for c in dict.fromkeys(
        ([pid] if pid else []) + list(open_span.get("league") or []))
        if c and not _is_soul_dead(conn, c)]
    if not cids:
        return
    try:
        needs.deal_bars(conn, cids, landing_min,
                        f"{open_span.get('id', 'span')}|{open_span.get('done', 0)}|{tag}")
    except Exception as exc:
        print(f"[span] deal_bars skipped: {exc}")


def _resolve_keep_errands_for_span(conn, now_min, pid=None, *, midnight=False):
    """Cleanly resolve/clear stale keep-local fetch/page errands on Span start or midnight."""
    try:
        from db import errand_engine as ee, idle_engine as ie
        now_i, day_ord = int(now_min), int(now_min) // 1440
        with ee._LOCK:
            for eid, rec in list(ee._errands.items()):
                stage = rec.get("stage")
                if stage == "done":
                    if int(rec.get("done_min") or rec.get("created_min") or 0) // 1440 < day_ord:
                        ee._errands.pop(eid, None)
                    continue
                actor, target = rec.get("actor"), rec.get("target")
                if actor and stage != ee.AWAITING_TARGET: (ie._notes.get(actor) or {}).pop("search", None)
                if target:
                    tn = ie._notes.get(target) or {}
                    tn.pop("summons", None)
                    fl = tn.get("follow") or {}
                    if fl.get("t_cid") == actor or (fl.get("reason") == "summons" and fl.get("t_cid") == rec.get("principal")):
                        ie._end_follow(conn, target, now_i)
                if rec.get("kind") == "word" and stage == "hunt" and (rec.get("order") or rec.get("matter")):
                    dead = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": target}) if target else None
                    if dead and bool(dead[0]):
                        ee._order_failed(conn, rec, "The officer was no longer alive to receive your order."); rec["outcome"] = "lapsed"
                    else:
                        try:
                            from db import matter_post
                            (matter_post.page_order_arrived if rec.get("order") else matter_post.page_matter_arrived)(conn, rec, now_i)
                            rec["outcome"] = "delivered"
                        except Exception:
                            ee._order_failed(conn, rec, "The span passed before the page delivered your order."); rec["outcome"] = "lapsed"
                else:
                    rec["outcome"] = rec.get("outcome") or ("delivered" if rec.get("kind") == "word" else "resolved")
                rec["stage"], rec["done_min"], rec["done_tick"] = "done", now_i, ie._pulse_tick["n"]
                if midnight: ee._errands.pop(eid, None)
    except Exception as exc: print(f"[span] keep errands settle skipped: {exc}")
    if midnight:
        try:
            from db import keep_errands as ke
            if ke._PLACED: ke._sweep_placed(conn, _locations(conn), int(now_min), set(), d_ord=int(now_min) // 1440, minute=int(now_min) % 1440)
        except Exception as exc: print(f"[span] keep_errands placed sweep skipped: {exc}")


def _settle_span_walks(conn, now_min):
    """bf1107 E-IDLE-1: put every in-flight goto at its destination (see
    idle_engine.settle_gotos). Never raises: a span step must not fail on a walker."""
    try:
        from db import idle_engine as _ie
        _ie.settle_gotos(conn, _locations(conn), now_min)
    except Exception as exc:
        print(f"[span] settle walks skipped: {exc}")


def _land_today_before_engagement(conn, pid, open_span, cur_date, cur_time):
    """Step (a): the lord's own engagement still to come TODAY (appointment,
    council, moot) with its wake on. Lands the clock on today at the half
    hour before it (running the schedule pass so the table is seeded and
    called in time) and returns (wake, landing_min), or None. The bug it
    prevents: stepping a whole day first let sit_overdue / sit_without_lord
    close the sitting in absentia before any wake could be raised."""
    import tick_engine
    import world_clock
    from db import needs
    now_min = cur_date.toordinal() * 1440 + int(cur_time)
    found = _wake_engagements(conn, pid, open_span, cur_date, now_min)
    if not found:
        return None
    eng = found[0]
    land = max(now_min, int(eng["at"]) - ENGAGEMENT_LEAD_MIN)
    if land > now_min:
        events = []
        tick_engine.wait_day_passes()     # as _pass_one_day: no background pass under SPAN_SUSPEND
        needs.SPAN_SUSPEND = True
        try:
            _settle_span_walks(conn, now_min)
            world_clock.jump_to(conn, cur_date, land % 1440, reason="span",
                                events=events, day_passes=False)
            # bf1107 E-IDLE-1: walk=False - nobody is armed to walk while the clock jumps
            tick_engine._schedule_pass(
                60, events, dispatch_idle=False, heavy=True, ambience=False,
                walk=False)
            _settle_span_walks(conn, land)
            try:
                from db import appointment_engine as _ae
                _ae.call_due(conn, land, locations=_locations(conn),
                             events=events)
            except Exception as exc:
                print(f"[span] appointment call_due skipped: {exc}")
        finally:
            needs.SPAN_SUSPEND = False
    _deal_span_bars(conn, pid, open_span, land, f"land{eng['key']}")
    return _engagement_wake(conn, open_span, eng, land), land


def _clear_vampire_wakes(conn):
    try:
        from db import vampire_span as _vs
    except ImportError:
        return
    try:
        _vs.clear_pending_wakes(conn)
    except Exception as exc:
        print(f"[span] clear vampire wakes skipped: {exc}")


def _drain_vampire_wakes(conn, day_ord):
    try:
        from db import vampire_span as _vs
    except ImportError:
        return []
    try:
        return list(_vs.drain_pending_wakes(conn, int(day_ord)) or [])
    except Exception as exc:
        print(f"[span] drain vampire wakes skipped: {exc}")
        return []


def _check_wakes_after_day(conn, pid, open_span, new_day_ord, lord_gone=None, landing_min=None):
    """Step (g): check wakes after the day has advanced and update seen-sets."""
    # 0. If the lord died during the day, end the span at once and never step again.
    if (lord_gone if lord_gone is not None else _is_lord_dead(conn, pid)):
        _drain_vampire_wakes(conn, new_day_ord)
        return {
            "kind": "lord_dead",
            "ref": pid or "",
            "text": "You have died.",
            "may_carry_on": False,
        }

    # 0b. Vampire blood-thirst danger: NEVER auto-feed; wake early so player hunts in person.
    check_min = int(landing_min) if landing_min is not None else int(new_day_ord) * 1440 + SPAN_LANDING_MIN
    v_info = _vampire_thirst_info(conn, pid, check_min)
    if v_info is not None and float(v_info["level"]) <= float(v_info["danger_at"]):
        _drain_vampire_wakes(conn, new_day_ord)
        return {
            "kind": "vampire_thirst",
            "ref": pid or "",
            "text": "Your blood-thirst has grown urgent; you must break the span and hunt in person.",
            "may_carry_on": False,
        }

    wakes = open_span.get("wakes") or DEFAULT_WAKES
    found_wake = None

    # 1. Pending diplomatic instruments / war summons (never auto-open or leak unread terms).
    from db import diplomacy as dp
    cur_unread_ids = _unread_letters_for(conn, pid)
    unread_set = set(cur_unread_ids)
    reached = [p for p in dp.pending_for(conn, pid) if not p.get("unread") or (p.get("letter_id") or "") in unread_set]
    seen_pending = set(open_span.get("seen_pending") or [])
    new_pending = [p for p in reached if p.get("inst_id") not in seen_pending]
    open_span["seen_pending"] = [p["inst_id"] for p in reached if p.get("inst_id")]
    for p in new_pending:
        iid, lid = str(p.get("inst_id") or ""), str(p.get("letter_id") or "")
        is_unread = bool(p.get("unread") and lid)
        is_summons = iid.startswith(dp.SUMMONS_PREFIX) or p.get("kind") == "summons"
        if is_summons and wakes.get("summons", True):
            who = p.get("from_name") or "your liege"
            found_wake = ({"kind": "letter", "ref": lid, "urgent": True, "may_carry_on": False,
                           "text": f"A sealed urgent dispatch from {who} has reached your desk."} if is_unread else
                          {"kind": "summons", "ref": iid, "may_carry_on": False,
                           "text": p.get("line") or "A war summons has arrived from your liege."})
            break
        if not is_summons and wakes.get("letter", True):
            who = p.get("from_name") or "another court"
            found_wake = ({"kind": "letter", "ref": lid, "may_carry_on": True,
                           "text": f"A sealed letter from {who} has reached your desk."} if is_unread else
                          {"kind": p.get("kind") or "instrument", "ref": iid, "may_carry_on": True,
                           "text": p.get("line") or f"A courier from {who} awaits your answer."})
            break

    # 2. Unread letter count up.
    prev_unread_count = int(open_span.get("seen_unread") or 0)
    prev_unread_ids = set(open_span.get("seen_unread_ids") or [])
    open_span["seen_unread"] = len(cur_unread_ids)
    open_span["seen_unread_ids"] = cur_unread_ids
    # bf1107 F-LETTER-1 (user 11-06 'I want to see all letters that come in'): every letter that
    # reached the lord's hands or desk today is kept on the span, wake or no wake, and the
    # Chronicle lists it (span_pursuits.build_chronicle_sections reads span['letters_in']).
    new_lids = [lid for lid in cur_unread_ids if lid not in prev_unread_ids]
    if new_lids:
        _log = open_span.setdefault("letters_in", [])
        _have = {str(x.get("id")) for x in _log if isinstance(x, dict)}
        for _lid in new_lids:
            if _lid in _have or len(_log) >= 40:
                continue
            _who = "someone"
            try:
                from db import post_engine as _pe_li
                _l = _pe_li.load_letter(conn, _lid)
                if _l and _l.get("sender_cid"):
                    # bf1107 FX3: an unsigned / unknown hand is named as the post names it
                    _who = _pe_li._sender_label(conn, _l, pid) or "someone"
            except Exception as exc:
                print(f"[span] letters_in sender skipped: {exc}")
            _log.append({"id": _lid, "from": _who, "day": int(new_day_ord)})
    if new_lids and found_wake is None and wakes.get("letter", True):
        ref_lid = new_lids[-1] if new_lids else cur_unread_ids[-1]
        sender_label = "someone"
        try:
            from db import post_engine as pe
            ltr = pe.load_letter(conn, ref_lid)
            if ltr and ltr.get("sender_cid"):
                sender_label = pe._sender_label(conn, ltr, pid)  # bf1107 FX3: no unsigned-sender leak
        except Exception as exc:
            print(f"[span] _check_wakes_after_day letter sender skipped: {exc}")
        found_wake = {
            "kind": "letter",
            "ref": ref_lid,
            "text": f"A letter from {sender_label} has arrived for you.",
            "may_carry_on": True,
        }

    # 3. A new war involving the lord's top title / realm, or a hostile host
    # entering / besieging a county the lord holds.
    cur_wars = _wars_for_lord(conn, pid)
    # NEWS AT THE SPEED OF WORD (user 11-04): a war declared ON him reaches him by its herald;
    # his liege's war (or one his realm is drawn into) stops the days only once word could
    # have reached him - the herald's day + 3, war_engine.context_block's own rule. A war not
    # yet heard is not 'seen' either, so it wakes him on the day it is.
    cur_wars = {k: v for k, v in cur_wars.items()
                if v.get("declared_on_me") or int(v.get("delivery_day") or 0) + 3 <= int(new_day_ord)}
    seen_wars = set(open_span.get("seen_wars") or [])
    new_war_ids = [wid for wid in sorted(cur_wars.keys()) if wid not in seen_wars]
    open_span["seen_wars"] = sorted(cur_wars.keys())
    if new_war_ids and found_wake is None:
        w = cur_wars[new_war_ids[0]]
        declared_on_me = bool(w.get("declared_on_me"))
        kind = "war_declared_on_me" if declared_on_me else "war"
        may_carry_on = not declared_on_me
        if not may_carry_on or wakes.get("war", True):
            found_wake = {
                "kind": kind,
                "ref": w["id"],
                "text": w.get("line") or "War has been declared.",
                "may_carry_on": may_carry_on,
            }

    cur_attacks = _lands_attacked_for_lord(conn, pid, new_day_ord)
    seen_attacks = set(open_span.get("seen_attacks") or [])
    new_attack_keys = [k for k in sorted(cur_attacks.keys()) if k not in seen_attacks]
    open_span["seen_attacks"] = sorted(cur_attacks.keys())
    if new_attack_keys and wakes.get("war", True):
        new_attack_keys.sort(key=lambda k: (0 if cur_attacks[k].get("besieged") else 1, k))
        att = cur_attacks[new_attack_keys[0]]
        besieged = bool(att.get("besieged"))
        if found_wake is None or (besieged and found_wake.get("may_carry_on", True)):
            found_wake = {
                "kind": "lands_attacked",
                "ref": att.get("ref") or att.get("county_id") or "",
                "county_id": att.get("county_id") or "",
                "text": att.get("line") or "A hostile host has entered your lands.",
                "may_carry_on": not besieged,
            }

    # 4. Pursuit target of the lord dying mid-span, or close-kin death / birth.
    seen_dead_targets = set(open_span.get("seen_dead_targets") or [])
    new_dead_targets = []
    for slot in open_span.get("slots") or []:
        if not isinstance(slot, dict):
            continue
        tcid = str(slot.get("target") or "").strip()
        if not tcid or tcid in seen_dead_targets:
            continue
        row = _one(conn,
                   "MATCH (c:Character {id: $c}) "
                   "RETURN coalesce(c.is_dead, false), c.died_on",
                   {"c": tcid})
        if row and (bool(row[0]) or row[1] is not None):
            seen_dead_targets.add(tcid)
            new_dead_targets.append(tcid)
    open_span["seen_dead_targets"] = sorted(seen_dead_targets)
    if new_dead_targets and found_wake is None and wakes.get("kin", True):
        tcid = new_dead_targets[0]
        tname = _name(conn, tcid) or "Your pursuit target"
        found_wake = {
            "kind": "target_dead",
            "ref": tcid,
            "text": f"{tname} has died.",
            "may_carry_on": True,
        }

    cur_kin = set(_living_close_kin(conn, pid))
    prev_kin = set(open_span.get("seen_kin") or [])
    open_span["seen_kin"] = sorted(cur_kin)
    lost_kin = sorted(prev_kin - cur_kin)
    born_kin = sorted(cur_kin - prev_kin)
    if (lost_kin or born_kin) and found_wake is None and wakes.get("kin", True):
        dead_kin = []
        for kcid in lost_kin:
            row = _one(conn,
                       "MATCH (c:Character {id: $c}) "
                       "RETURN coalesce(c.is_dead, false), c.died_on",
                       {"c": kcid})
            if not row or bool(row[0]) or row[1] is not None:
                dead_kin.append(kcid)
        if dead_kin:
            kcid = dead_kin[0]
            kname = _name(conn, kcid) or "A close kinsman"
            found_wake = {
                "kind": "kin_death",
                "ref": kcid,
                "text": f"{kname} has died.",
                "may_carry_on": True,
            }
        elif born_kin:
            kcid = born_kin[0]
            kname = _name(conn, kcid) or "A child"
            found_wake = {
                "kind": "kin_birth",
                "ref": kcid,
                "text": f"{kname} has been born to your house.",
                "may_carry_on": True,
            }

    # 5. The lord himself sickened or imprisoned.
    cur_sick = _sick_until_of(conn, pid)
    prev_sick = int(open_span.get("seen_sick_until") or 0)
    open_span["seen_sick_until"] = cur_sick
    cur_prisoner = _is_prisoner(conn, pid)
    prev_prisoner = bool(open_span.get("prisoner"))
    open_span["prisoner"] = cur_prisoner
    if found_wake is None and wakes.get("health", True):
        if cur_prisoner and not prev_prisoner:
            found_wake = {
                "kind": "imprisoned",
                "ref": pid,
                "text": "You have been taken prisoner.",
                "may_carry_on": True,
            }
        elif cur_sick > new_day_ord and cur_sick > prev_sick:
            found_wake = {
                "kind": "sickened",
                "ref": pid,
                "text": "Illness has taken hold of you.",
                "may_carry_on": True,
            }

    # 6. Held county crossing into Famine during the span.
    # Bands change only weekly (the finance sweep's Wednesday, d_ord % 7 == 3);
    # check only on the span's first day and weekly step days, and only when enabled.
    is_first_day = int(open_span.get("done") or 0) <= 1 or (
        open_span.get("start_day") is not None
        and int(new_day_ord) == int(open_span.get("start_day") or 0) + 1
    )
    is_weekly_step = (int(new_day_ord) % 7 == 3)
    if found_wake is None and wakes.get("famine", True) and (is_first_day or is_weekly_step):
        cur_famine = _held_famine_counties(conn, pid)
        seen_famine_raw = open_span.get("seen_famine")
        if seen_famine_raw is None:
            seen_famine = set(cur_famine) if int(open_span.get("done") or 0) <= 0 else set()
        else:
            seen_famine = set(seen_famine_raw)
        new_famine = [cid for cid in cur_famine if cid not in seen_famine]
        if new_famine:
            fcid = new_famine[0]
            cname = _loc_name(conn, fcid) or fcid
            found_wake = {
                "kind": "famine",
                "ref": fcid,
                "county_id": fcid,
                "text": f"Famine has struck {cname}.",
                "may_carry_on": True,
            }
            seen_famine.add(fcid)
            open_span["seen_famine"] = sorted(seen_famine)

    # 6b. Fledgling blood-madness / starving wakes (always-on, after Sections 1-6 so seen_*
    # and same-day prisoner state are current; drained & discarded if abroad or held).
    v_wakes = _drain_vampire_wakes(conn, new_day_ord)
    abroad_or_held = (
        _is_prisoner(conn, pid)
        or bool(open_span.get("prisoner"))
        or _lord_abroad(conn, pid)
    )
    seen_starve = open_span.get("seen_fledgling_starve")
    if not isinstance(seen_starve, dict):
        seen_starve = {}
        open_span["seen_fledgling_starve"] = seen_starve
    if v_wakes and not abroad_or_held:
        hard_wakes = [w for w in v_wakes if isinstance(w, dict) and w.get("hard")]
        soft_wakes = [w for w in v_wakes if isinstance(w, dict) and not w.get("hard")]
        if hard_wakes and (found_wake is None or found_wake.get("may_carry_on", True)):
            texts = []
            for w in hard_wakes:
                t = str(w.get("text") or "").strip()
                if t and t not in texts:
                    texts.append(t)
            merged_text = (
                " ".join(t if t[-1] in ".!?" else f"{t}." for t in texts)
                if texts else "A night attack has unsettled the keep."
            )
            ref = next((str(w.get("ref") or "") for w in hard_wakes if w.get("ref")), "")
            found_wake = {
                "kind": "fledgling_frenzy",
                "ref": ref,
                "text": merged_text,
                "may_carry_on": False,
            }
        elif found_wake is None and soft_wakes:
            for w in soft_wakes:
                cid = str(w.get("cid") or w.get("ref") or "").strip()
                stage = str(w.get("stage") or "force").strip() or "force"
                if cid:
                    row = _one(
                        conn,
                        "MATCH (c:Character {id: $cid}) RETURN coalesce(c.is_dead, false), c.died_on",
                        {"cid": cid},
                    )
                    if not row or bool(row[0]) or row[1] is not None:
                        continue
                latch_key = f"{cid}:{stage}"
                if latch_key in seen_starve:
                    continue
                seen_starve[latch_key] = int(new_day_ord)
                found_wake = {
                    "kind": "fledgling_frenzy",
                    "ref": str(w.get("ref") or cid),
                    "text": str(w.get("text") or "Your fledgling grows desperate from blood-hunger.").strip(),
                    "may_carry_on": True,
                }
                break

    if found_wake is None and wakes.get("dungeon", True):  # 7. Packed dungeon (7d throttle)
        try:
            from db import dungeon as _dg_wk
            seat_fort = _dg_wk._player_seat_fort(conn, pid)
            cap = _dg_wk.capacity_of(conn, seat_fort, captor=pid, day_ord=int(new_day_ord)) if seat_fort else {}
            if seat_fort and cap.get("status") == "packed" and int(new_day_ord) - int(open_span.get("dungeon_wake_day") or 0) >= 7:
                open_span["dungeon_wake_day"] = int(new_day_ord)
                found_wake = {"kind": "dungeon_overcrowded", "ref": seat_fort, "may_carry_on": True,
                              "text": f"Your cells are packed ({cap['effective']}/{cap['cap']}); captives threaten a breakout."}
        except Exception as exc:
            print(f"[span] dungeon overcrowding wake skipped: {exc}")

    return found_wake


def _clean_headlines(events, conn=None, pid=None):
    """Extract non-empty player-facing event strings from `events`."""
    from db import word as _word_hl
    out = []
    seen = set()
    for ev in events or []:
        if isinstance(ev, str):
            s = ev.strip()
        elif isinstance(ev, dict):
            s = str(ev.get("text") or ev.get("line") or "").strip()
        else:
            continue
        if conn is not None and pid:
            s = _word_hl.polish_lord_text(conn, s, viewer=pid)
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(s[:160])
    return out


def _format_span_dates(start_day_ord, days_done):
    try:
        sd = datetime.date.fromordinal(int(start_day_ord))
        ed = datetime.date.fromordinal(int(start_day_ord) + max(0, int(days_done)))
        return f"{sd.isoformat()} .. {ed.isoformat()}"
    except Exception as exc:
        print(f"[span] _format_span_dates skipped: {exc}")
        return ""


def _queue_flirt_triumph_approach(conn, pid, open_span, landing_min):
    """Queue one live approach after the span for an NPC whose flirt-at-lord triumphed,
    using idle_engine._begin_search (which delegates to idle_engine._stage_arrival)."""
    triumphs = list(open_span.get("flirt_triumphs") or [])
    if not triumphs or not pid:
        return
    fort_id = open_span.get("fort_id") or _fort_here(conn, pid)
    if not fort_id:
        return
    try:
        from db import drama_engine as de, idle_engine as ie
        roster = de._load_roster(conn, fort_id)
        locs = _locations(conn)
        lord_name = _name(conn, pid) or "my lord"
        for actor_cid in triumphs[:1]:
            actor_name = _name(conn, actor_cid)
            if not actor_name:
                continue
            ie._begin_search(
                conn,
                fort_id,
                actor_cid,
                actor_name,
                {"cid": pid, "name": lord_name, "is_player": True},
                {"opening": None, "why": f"{actor_name} sought your company through the days."},
                locs,
                roster,
                pid,
                [],
                landing_min,
                hostile=False,
            )
    except Exception as exc:
        print(f"[span] flirt triumph approach skipped: {exc}")


ROLLS_PER_SPAN_CAP = 12


def _open_toward_you(conn, op):
    """The toward-you lines of a span still open (the chronicle read mid-span)."""
    try:
        from db import span_pursuits
        return span_pursuits.toward_lord_lines(conn, op)
    except Exception as exc:
        print(f"[span] toward-you lines skipped: {exc}")
        return []


def _open_toward_asks(conn, op):
    """The asks of a span still open (unanswered; they are answered once it is over)."""
    try:
        from db import span_pursuits
        return [span_pursuits.public_ask(a) for a in span_pursuits.toward_lord_asks(conn, op)]
    except Exception as exc:
        print(f"[span] toward asks skipped: {exc}")
        return []


def _public_asks(asks):
    return [{k: v for k, v in a.items() if not str(k).startswith("_")}
            for a in (asks or []) if isinstance(a, dict)]


def _lord_rolls(conn, pid, span):
    """The lord's resolved beats as [{pursuit, target, target_name, day, p, die, band}]; the
    target's name is the one the lord knows them by (never a masked soul's real name)."""
    out = []
    try:
        from db import span_pursuits
        fam_ids = span_pursuits._family_ids_of(conn, pid)
        for rec in span.get("beat_log") or []:
            if not isinstance(rec, dict) or rec.get("skipped") or not rec.get("actor_is_lord"):
                continue
            tid = str(rec.get("target") or "")
            try:
                tname = (span_pursuits._lord_perceived_name(conn, pid, tid, fam_ids=fam_ids)
                         if tid else "")
            except Exception:
                tname = ""
            out.append({
                "pursuit": str(rec.get("pursuit") or ""),
                "target": tid,
                "target_name": str(tname)[:60],
                "day": int(rec.get("day") or 0),
                "p": round(float(rec.get("p") or 0.0), 3),
                "die": round(float(rec.get("die") or 0.0), 3),
                "band": str(rec.get("band") or ""),
            })
    except Exception as exc:
        print(f"[span] lord rolls skipped: {exc}")
    return out[-ROLLS_PER_SPAN_CAP:]


def _seat_lord_in_solar(conn, pid, open_span=None):
    """bf1107 G-SPAN-3 (user 11-06 'After a span, I think the player should start in the solar'):
    the lord comes out of a span in his own solar - the solar of his seat that names him an owner,
    else his bedchamber. NOT moved: a dead lord; a lord not at his own seat (a span spent at another
    keep, or on the road); a span closed on an engagement wake (the appointment / council / moot
    brings him where it sits). Never raises. -> the room id he was seated in, or None."""
    try:
        if not pid or _is_soul_dead(conn, pid):
            return None
        wk = (open_span or {}).get("wake")
        if isinstance(wk, dict) and wk.get("kind") in ("appointment", "council", "moot"):
            return None
        from db import word
        from db import post_engine as pe
        seat = pe.place_of_char(conn, pid)
        if not seat or word._lord_travelling(conn, pid):
            return None
        locs = _locations(conn)
        here = word.lord_place(conn, pid, locations=locs)
        if here and here != seat:
            return None
        target = None
        for rid, blob_str in _rows(
                conn,
                "MATCH (p:LocationNode {id: $pid})-[:CONTAINS]->(b:LocationNode)"
                "-[:CONTAINS]->(rm:LocationNode) "
                "WHERE b.type = 'Structure' AND rm.type = 'Room' "
                "RETURN rm.id, rm.blob ORDER BY rm.id", {"pid": seat}):
            try:
                blob = json.loads(blob_str) if blob_str else {}
            except (TypeError, ValueError):
                blob = {}
            if (blob.get("plan_key") == "solar" or blob.get("room_role") == "solar") \
                    and pid in (blob.get("owner_cids") or []):
                target = rid
                break
        if target is None:
            target = pe._bed_of(conn, pid)
        if not target:
            return None
        cur = _rows(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                          "RETURN l.id, l.type", {"p": pid})
        if cur and cur[0][0] == target:
            locs[pid] = target
            return target
        conn.execute("MATCH (c:Character {id: $p})-[loc:LOCATED_IN]->(:LocationNode) DELETE loc",
                     {"p": pid})
        conn.execute("MATCH (c:Character {id: $p}), (r:LocationNode {id: $r}) "
                     "CREATE (c)-[:LOCATED_IN]->(r)", {"p": pid, "r": target})
        locs[pid] = target
        try:
            import mainref
            m = mainref.live_main()
            if m is not None and isinstance(getattr(m, "character_locations", None), dict):
                m.character_locations[pid] = target
        except Exception as exc:
            print(f"[span] live location mirror skipped: {exc}")
        print(f"[span] the lord wakes in his solar -> {target}")
        return target
    except Exception as exc:
        print(f"[span] seat in solar skipped: {exc}")
        return None


def _finish(conn, pid, st, landing_min):
    """Close the open span, write memories, build the chronicle (including
    chronicle_paragraph), queue any post-span approach, deal bars for the lord
    and league souls, and archive the summary into st['history'] (capped at 8)."""
    open_span = st.get("open_span")
    if not isinstance(open_span, dict):
        return None
    from db import needs, span_pursuits

    lord_gone = _is_lord_dead(conn, pid)
    if not lord_gone:
        _seat_lord_in_solar(conn, pid, open_span)

    # Books read during the span are staged ON the span (a span step saves the state it loaded,
    # which would overwrite a top-level write made inside a beat). Fold them into the top level
    # before the span is archived, or a book finished by a span could be read again for a second
    # lesson once the staging is dropped with the span.
    try:
        from db import books as _books
        _books.absorb_span(st, open_span)
    except Exception as exc:
        print(f"[span] books.absorb_span skipped: {exc}")

    # The household's choice workers stop with the span (a second-lane worker holds the
    # DIALOGUE slot; review 11-04): souls still undecided at the close simply were not asked.
    try:
        from db import span_choice as _sc_end
        _sc_end.end_batch(open_span.get("id") or "")
    except Exception as exc:
        print(f"[span] end_batch skipped: {exc}")

    # Write memories (at most 1 per soul per span via memory_gen.write_moment).
    try:
        span_pursuits.write_span_memories(conn, pid, open_span, landing_min)
    except Exception as exc:
        print(f"[span] write_span_memories skipped: {exc}")

    # Secret keep-plot hatching & medieval castle-life events (deterministic, zero LLM).
    castle_events = []
    days_done_ev = int(open_span.get("done") or 0)
    fort_ev = open_span.get("fort_id") or _fort_here(conn, pid) or ""
    if not lord_gone and fort_ev and days_done_ev > 0:
        try:
            from db import span_events as _se
            _se.maybe_hatch_keep_plots(conn, fort_ev, pid, days_done_ev, landing_min)
            castle_events = _se.roll_castle_life_events(
                conn, fort_ev, pid, days_done_ev, landing_min
            )
        except Exception as exc:
            print(f"[span] span_events skipped: {exc}")

    # Build chronicle sections and optional chronicle paragraph.
    sections = span_pursuits.build_chronicle_sections(open_span)
    if castle_events:
        house_sec = sections.setdefault("house", [])
        for cev in castle_events:
            cline = str((cev or {}).get("line") or "").strip()
            if cline and cline not in house_sec:
                house_sec.append(cline)
    paragraph = ""
    try:
        import tick_engine
        client = getattr(tick_engine, "_ai_client", None)
        paragraph = span_pursuits.generate_chronicle_paragraph(
            conn, pid, open_span, sections, client=client
        )
    except Exception as exc:
        print(f"[span] chronicle_paragraph skipped: {exc}")

    # Queue one live approach after the span if an NPC triumphed in flirt -> lord
    # (only when the span's lord is still the living player).
    if not lord_gone:
        _queue_flirt_triumph_approach(conn, pid, open_span, landing_min)

    # Activate and deal bars at landing_min after all span effects have settled.
    active_pid = (player_id(conn) if lord_gone else pid) or None
    if active_pid and not _is_soul_dead(conn, active_pid):
        try:
            needs.activate_player(conn, active_pid, landing_min)
        except Exception as exc:
            print(f"[span] activate_player skipped: {exc}")
    league_now = _league_cids(conn, active_pid or pid, landing_min)
    initial_league = list(open_span.get("league") or [])
    all_league = [
        c for c in dict.fromkeys(league_now + initial_league)
        if c and not _is_soul_dead(conn, c)
    ]
    for lcid in all_league:
        try:
            needs.activate(conn, lcid, landing_min)
        except Exception as exc:
            print(f"[span] activate {lcid} skipped: {exc}")
    cids = [
        c for c in dict.fromkeys(
            ([active_pid] if (active_pid and not _is_soul_dead(conn, active_pid)) else [])
            + all_league
        )
        if c
    ]
    seed = f"{open_span.get('id', 'span')}|{open_span.get('done', 0)}"
    if cids:
        try:
            needs.deal_bars(conn, cids, landing_min, seed)
        except Exception as exc:
            print(f"[span] deal_bars skipped: {exc}")

    start_day_int = int(open_span.get("start_day") or 0)
    days_done_int = int(open_span.get("done") or 0)
    dates_str = _format_span_dates(start_day_int, days_done_int)

    open_span["status"] = "closed"
    open_span["wake"] = None
    open_span["dates"] = dates_str
    open_span["pursuits"] = list(sections.get("pursuits") or [])
    try:
        open_span["pursuit_lines"] = span_pursuits.chronicle_pursuit_lines(
            conn, open_span)
    except Exception as exc:
        print(f"[span] pursuit regard skipped: {exc}")
        open_span["pursuit_lines"] = []
    open_span["house"] = list(sections.get("house") or [])
    try:
        open_span["house_lines"] = span_pursuits.chronicle_house_lines(conn, open_span)
    except Exception as exc:
        print(f"[span] house debug lines skipped: {exc}")
        open_span["house_lines"] = []
    try:
        open_span["conceptions"] = span_pursuits.chronicle_conceptions(conn, open_span)
    except Exception as exc:
        print(f"[span] conceptions debug skipped: {exc}")
        open_span["conceptions"] = []
    try:
        open_span["toward_you"] = span_pursuits.toward_lord_lines(conn, open_span)
    except Exception as exc:
        print(f"[span] toward-you lines skipped: {exc}")
        open_span["toward_you"] = []
    try:
        open_span["toward_asks"] = span_pursuits.toward_lord_asks(conn, open_span)
    except Exception as exc:
        print(f"[span] toward asks skipped: {exc}")
        open_span["toward_asks"] = []
    open_span["realm"] = list(sections.get("realm") or [])
    open_span["world"] = list(sections.get("world") or [])
    open_span["paragraph"] = paragraph

    summary = {
        "id": open_span.get("id") or "",
        "dates": dates_str,
        "start_day": start_day_int,
        "days_done": days_done_int,
        "pursuits": list(sections.get("pursuits") or []),
        "pursuit_lines": list(open_span.get("pursuit_lines") or []),
        "house": list(sections.get("house") or []),
        "house_lines": list(open_span.get("house_lines") or []),
        "conceptions": list(open_span.get("conceptions") or [])[:20],
        "toward_you": list(open_span.get("toward_you") or []),
        "toward_asks": list(open_span.get("toward_asks") or []),
        "mem_owners": list(open_span.get("memories_written") or [])[:30],
        "realm": list(sections.get("realm") or []),
        "world": list(sections.get("world") or []),
        "paragraph": paragraph,
        "headlines": list(open_span.get("headlines") or [])[-HEADLINE_CAP:],
        "petitions": list(open_span.get("petitions") or [])[:2],
        # the dice the lord's own beats were thrown against (the closed span's beat_log is
        # dropped): so a later 'how hard was that?' has an answer. Lord's beats only.
        "rolls": _lord_rolls(conn, pid, open_span),
    }
    hist = [h for h in (st.get("history") or [])
            if isinstance(h, dict) and h.get("id") != summary["id"]]
    hist.append(summary)
    st["history"] = hist[-HISTORY_CAP:]
    st["open_span"] = None
    _clear_vampire_wakes(conn)
    return open_span


def _is_soul_dead(conn, cid):
    if not cid:
        return False
    row = _one(conn,
               "MATCH (c:Character {id: $c}) "
               "RETURN coalesce(c.is_dead, false), c.died_on",
               {"c": str(cid)})
    if not row:
        return False
    return bool(row[0]) or (row[1] is not None)


def _prune_dead_from_span(conn, open_span):
    """Prune dead souls from open_span['league'] and open_span['npc_picks']
    (both dead actors and picks whose target has died)."""
    if not isinstance(open_span, dict):
        return
    league = list(open_span.get("league") or [])
    npc_picks = dict(open_span.get("npc_picks") or {})
    candidates = set(league) | set(npc_picks.keys())
    for p in npc_picks.values():
        if isinstance(p, dict) and p.get("target"):
            candidates.add(str(p["target"]))
    dead = {cid for cid in candidates if cid and _is_soul_dead(conn, cid)}
    jailed = _prisoner_cids(conn)
    drop_actors = dead | jailed
    if not drop_actors:
        return
    open_span["league"] = [c for c in league if c not in drop_actors]
    pruned_picks = {}
    for k, v in npc_picks.items():
        if k in drop_actors:
            continue
        if isinstance(v, dict) and v.get("target") and str(v["target"]) in dead:
            continue
        pruned_picks[k] = v
    open_span["npc_picks"] = pruned_picks


def _harvest_choice_results(conn, open_span, landing_min):
    """Harvest arrived NPC picks from span_choice on the request thread and
    write any model aim plan notes via idle_engine._write_plan_note."""
    from db import idle_engine, span_choice
    span_id = str(open_span.get("id") or "")
    if not span_id:
        return
    try:
        span_choice.add_helper(span_id)   # a second lane for souls still waiting
    except Exception as exc:
        print(f"[span] add_helper skipped: {exc}")
    arrived = span_choice.results(span_id)
    if not arrived:
        return
    league_set = set(open_span.get("league") or [])
    npc_picks = dict(open_span.get("npc_picks") or {})
    notes_written = set(open_span.get("plan_notes_written") or [])
    for k, v in arrived.items():
        cid = str(k)
        if league_set and cid not in league_set:
            continue
        npc_picks[cid] = v
        if cid not in notes_written and isinstance(v, dict):
            notes_written.add(cid)
            aim_str = str(v.get("aim") or "").strip()
            if aim_str and v.get("source") == "model":
                try:
                    idle_engine._write_plan_note(
                        conn, cid, aim_str, landing_min, kind="aim"
                    )
                except Exception as exc:
                    print(f"[span] _write_plan_note {cid} skipped: {exc}")
    open_span["npc_picks"] = npc_picks
    open_span["plan_notes_written"] = sorted(notes_written)


def _resolve_due_beats_and_home_deed(conn, pid, open_span, new_day_ord, landing_min, events):
    """Persist arrived NPC picks from span_choice, resolve any beat due on `done`,
    and run the daily home deed roll."""
    from db import span_choice, span_pursuits

    span_id = str(open_span.get("id") or "")
    days_total = int(open_span.get("days") or 1)
    done_now = int(open_span.get("done") or 0)

    # Prune any souls who died during today's passes before harvesting/resolving.
    _prune_dead_from_span(conn, open_span)

    # 1. Persist any arrived 2A results into open_span["npc_picks"] on the request thread.
    if days_total >= 3 and span_id:
        try:
            _harvest_choice_results(conn, open_span, landing_min)
        except Exception as exc:
            print(f"[span] span_choice.results skipped: {exc}")

    # 2. Beats fire on span_tables.beat_days(days) only. A span stopped before
    # its first beat resolves nothing (that is correct; no partial beat is rolled).
    due_beats = span_pursuits.beat_days(days_total)
    if done_now in due_beats:
        league_cids = list(open_span.get("league") or [])
        if days_total >= 3 and span_id:
            try:
                pend = span_choice.pending(span_id)
                if pend:
                    ev = span_choice._EVENTS.get(span_id)
                    if ev is not None:
                        ev.wait(timeout=60.0)
                _harvest_choice_results(conn, open_span, landing_min)
                npc_picks = dict(open_span.get("npc_picks") or {})
                # Fallback for any living league soul still missing a pick
                for lcid in league_cids:
                    if lcid and lcid not in npc_picks:
                        menu = span_choice.menu_for(
                            conn, lcid, open_span, league_cids=league_cids, lord_id=pid
                        )
                        npc_picks[lcid] = span_choice.fallback_pick(conn, lcid, open_span, menu)
                open_span["npc_picks"] = npc_picks
            except Exception as exc:
                print(f"[span] beat wait/fallback skipped: {exc}")

        _prune_dead_from_span(conn, open_span)
        league_cids = list(open_span.get("league") or [])

        # Resolve the lord's pursuit slots (duplicate pursuits in two slots roll
        # separately via their distinct slot index while sharing EDGE_SPAN_CAP).
        lord_slots = list(open_span.get("slots") or [])
        for idx, slot in enumerate(lord_slots):
            if not isinstance(slot, dict):
                continue
            slot_arg = slot if "slot" in slot else {**slot, "slot": idx}
            rec = span_pursuits.resolve_beat(conn, open_span, pid, slot_arg, done_now)
            if rec.get("visible_to_lord") and rec.get("line"):
                events.append(rec["line"])

        # Resolve NPC pursuits in deterministic league order
        npc_picks = open_span.get("npc_picks") or {}
        ordered_npcs = list(dict.fromkeys(league_cids + sorted(npc_picks.keys())))
        for ncid in ordered_npcs:
            if not ncid or ncid == pid:
                continue
            pick = npc_picks.get(ncid)
            if not isinstance(pick, dict):
                continue
            rec = span_pursuits.resolve_beat(conn, open_span, ncid, pick, done_now)
            span_pursuits.keep_decision(conn, rec, pick)      # the decision ledger (user 11-05)
            if rec.get("visible_to_lord") and rec.get("line"):
                events.append(rec["line"])

    # 3. Run the home deed roll once per span day.
    try:
        hd = span_pursuits.roll_home_deed(conn, pid, open_span, new_day_ord, landing_min)
        if hd and hd.get("lord_knows") and hd.get("line"):
            events.append(hd["line"])
    except Exception as exc:
        print(f"[span] roll_home_deed skipped: {exc}")

    # 4. At the end of each day prune dead souls from league and household picks.
    _prune_dead_from_span(conn, open_span)


# The word told in the current day step (word.span_tell_due), handed to the step's reply
# as `news_today` and kept on the open span as `news` (capped): request-thread only.
_NEWS_TODAY = []
NEWS_CAP = 20
SPAN_LANDING_MIN = 8 * 60       # bf1107 G-SPAN-3: a span lands at 08:00 on its last day


def _pass_one_day(conn, cur_date, cur_time, land_time=None):
    """Advance the world by one calendar day in the Span's day-pass order."""
    del _NEWS_TODAY[:]   # a step that failed part-way leaves none for the next
    import tick_engine
    import world_clock
    from db import needs

    events = []
    new_date = datetime.date.fromordinal(cur_date.toordinal() + 1)
    new_time = int(cur_time if land_time is None else land_time)
    new_day_ord = new_date.toordinal()
    landing_min = new_day_ord * 1440 + new_time

    # A background day pass still running from play (bugs-1121b A) must finish before the Span
    # suspends the needs under it and runs its own days synchronously.
    tick_engine.wait_day_passes()
    from db import pass_memo as _pass_memo
    _pm_owner = _pass_memo.begin_pass()
    needs.SPAN_SUSPEND = True
    try:
        # (b) Move the clock across midnight without running day passes yet.
        # bf1107 E-IDLE-1 (user 11-06 'what are all these walks flooding the idle log'):
        # a walk armed before the jump would be 1440 min old on the next pulse and log
        # 'gave up on the walk' for every walker: settle them where they were going first.
        _settle_span_walks(conn, cur_date.toordinal() * 1440 + int(cur_time))
        world_clock.jump_to(conn, new_date, new_time, reason="span",
                            events=events, day_passes=False)
        _resolve_keep_errands_for_span(conn, landing_min, midnight=True)

        # (c) Advance journeys by 1440m and check pending trip muster.
        # The lord is not on the road during a span, so every road line is some
        # other party's: keep its ARRIVALS (a visitor at the gate is news) and
        # drop the camp / noon-rest / provisions chatter that otherwise floods
        # the Turning and the Chronicle (8+ lines a day, seen on the UI bench).
        _road = []
        tick_engine._advance_journeys(1440, _road)
        # (no arrivals as toasts: the lord is not there - 2026-10-27)
        try:
            import travel_api as _tapi
            _tapi.check_pending_trip(events)
        except Exception as exc:
            print(f"[span] pending trip check skipped: {exc}")

        # (d) Run all daily passes for the new calendar day.
        tick_engine.run_day_passes(new_day_ord, events)

        # (e) One schedule pass at the landing hour, plus any explicit duty
        # named in plan §5 step 3 not covered by that pass.
        # bf1107 E-IDLE-1: walk=False - the pass SETTLES (abstract placement), it arms no
        # goto that the next day's jump would age into a flood of 'too far' lines.
        tick_engine._schedule_pass(
            60, events, dispatch_idle=False, heavy=True, ambience=False,
            walk=False)
        _settle_span_walks(conn, landing_min)

        try:
            from db import station_jobs as _sj_sp
            _sj_sp.daily_span_settle(conn, new_day_ord, landing_min, events_out=events)
        except Exception as exc:
            print(f"[span] station_jobs daily_span_settle skipped: {exc}")
        try:
            from db import witch_craft as _wc_sp, witch_social as _ws_sp
            if int(_wc_sp.load_witch_state(conn).get("last_hex_day") or 0) < int(new_day_ord):
                _wc_sp.daily_hex_tick(conn, new_day_ord, landing_min, events_out=events)
                _wst = _wc_sp.load_witch_state(conn); _wst["last_hex_day"] = int(new_day_ord); _wc_sp.save_witch_state(conn, _wst)
            _ws_sp.daily_witch_pass(conn, new_day_ord, landing_min, events_out=events)
        except Exception as exc: print(f"[span] witchcraft pass skipped: {exc}")

        # The gaoler round needs no call here: the schedule pass above runs
        # it inside tick_engine._castle_pass (~983) for the lord's fort.

        try:
            from db import appointment_engine as _ae
            _ae.call_due(conn, landing_min, locations=_locations(conn),
                         events=events)
        except Exception as exc:
            print(f"[span] appointment on_tick skipped: {exc}")

        # The council sat without the lord in this day step (council_session
        # held the business and the chair's minutes letter went to him).
        try:
            from db import council_session as _cs_sp
            if _cs_sp.SPAN_SAT_WITHOUT:
                events.append("Your council sat without you.")
                del _cs_sp.SPAN_SAT_WITHOUT[:]
        except Exception as exc:
            print(f"[span] council sat-without line skipped: {exc}")

        # THE SPAN'S SERVANTS (user 11-04): nobody walks while the days turn, so the word due
        # today is TOLD now by its bearer (word.span_tell_due) - before deliver_pass, which would
        # only stage a walk-up that never comes. Each matter is a line in the Span window, saying
        # who brought it, and opens to its detail (the client reads _NEWS_TODAY via the step).
        try:
            from db import word as _word_t
            for _n in _word_t.span_tell_due(conn, landing_min):
                events.append(_n["text"])
                _NEWS_TODAY.append(_n)
        except Exception as exc:
            print(f"[span] servants' word skipped: {exc}")

        try:
            from db import word as _word
            _word.deliver_pass(conn, events=events, clock=True)
        except Exception as exc:
            print(f"[span] word deliver_pass skipped: {exc}")

        # (f) death_engine.process_pending_deaths, then player-facing world
        # news (death_narrative & war_engine). finance_elbow.pass_ and
        # petitions.pass_ do NOT run on an intermediate day: they stage a walk-up
        # and spawn model threads, which during the Turning would walk a soul up
        # to a lord who is not there and mark the petition `staged` so it never
        # came to him on landing. They run once, at the landing (below).
        try:
            from db import death_engine as de, war_engine as we, war_field as wf
            we.ensure_schema(conn)
            blocked = set()
            try:
                blocked |= wf.war_field_holds(conn)
            except Exception as exc:
                print(f"[span] war_field_holds skipped: {exc}")
            de.process_pending_deaths(
                conn, locations=_locations(conn), events_out=events,
                blocked=blocked)
        except Exception as exc:
            print(f"[span] pending deaths skipped: {exc}")

        try:
            from db import death_narrative as dn
            for line in dn.world_news_for_player(conn, now_min=landing_min) or []:
                events.append(line)
        except Exception as exc:
            print(f"[span] death news skipped: {exc}")

        try:
            from db import war_engine as we
            we.ensure_schema(conn)
            for line in we.news_for_player(conn, now_min=landing_min) or []:
                events.append(line)
        except Exception as exc:
            print(f"[span] war news skipped: {exc}")

        try:
            from db import word as _word2
            # word minted since the first telling (deaths, wars, the council's hour: step f) is
            # told today too, before this pass stages a walk-up nobody walks (Argon 11-05)
            for _n2 in _word2.span_tell_due(conn, landing_min):
                events.append(_n2["text"])
                _NEWS_TODAY.append(_n2)
            _word2.deliver_pass(conn, events=events, clock=True)
        except Exception as exc:
            print(f"[span] word deliver_pass post-news skipped: {exc}")
    finally:
        needs.SPAN_SUSPEND = False
        _pass_memo.end_pass(_pm_owner)

    return new_date, new_time, new_day_ord, landing_min, events


def step(conn, pid=None):
    """Advance an open span by ONE day in post_tick's order."""
    _bind_conn(conn)
    st = load(conn)
    open_span = st.get("open_span")
    if not isinstance(open_span, dict) or open_span.get("status") != "open":
        d, t = _clock(conn)
        return {
            "ok": False,
            "reason": "no open span",
            "day": d.toordinal(),
            "date": d.isoformat(),
            "time": t,
            "headlines_today": [],
            "wake": None,
            "done": True,
            "span": None,
        }

    span_pid = open_span.get("pid") or open_span.get("lord_id")
    if not pid:
        pid = span_pid or player_id(conn)
    elif span_pid and pid != span_pid:
        pid = span_pid

    # Never step a dead or superseded lord again: end at once.
    if _is_lord_dead(conn, pid):
        d, t = _clock(conn)
        landing_min = d.toordinal() * 1440 + int(t)
        dead_wake = {
            "kind": "lord_dead",
            "ref": pid or "",
            "text": "You have died.",
            "may_carry_on": False,
        }
        closed_span = _finish(conn, pid, st, landing_min)
        if isinstance(closed_span, dict):
            closed_span["wake"] = dead_wake
        save(conn, st)
        return {
            "ok": True,
            "day": d.toordinal(),
            "date": d.isoformat(),
            "time": int(t),
            "headlines_today": [dead_wake["text"]],
            "wake": dead_wake,
            "done": True,
            "span": closed_span,
        }

    # If a mandatory wake is already pending, refuse to step past it.
    prior_wake = open_span.get("wake")
    if isinstance(prior_wake, dict) and not prior_wake.get("may_carry_on", True):
        d, t = _clock(conn)
        return {
            "ok": False,
            "reason": "this wake must be attended",
            "day": d.toordinal(),
            "date": d.isoformat(),
            "time": t,
            "headlines_today": [],
            "wake": prior_wake,
            "done": False,
            "span": open_span,
        }
    open_span["wake"] = None

    cur_date, cur_time = _clock(conn)
    now_min = cur_date.toordinal() * 1440 + int(cur_time)

    # (a) An engagement of the lord's own still to come TODAY (appointment,
    # council, moot; wake on): land on today half an hour before it and wake.
    landed = _land_today_before_engagement(conn, pid, open_span, cur_date,
                                           cur_time)
    if landed is not None:
        appt_wake, land_min = landed
        open_span["wake"] = appt_wake
        save(conn, st)
        d2, t2 = _clock(conn)
        return {
            "ok": True,
            "day": d2.toordinal(),
            "date": d2.isoformat(),
            "time": int(t2),
            "headlines_today": [],
            "wake": appt_wake,
            "done": False,
            "span": open_span,
        }

    # The new day's earliest wake-enabled engagement: the step lands half an
    # hour before it, not at yesterday's hour, BEFORE the schedule pass (else
    # sit_overdue / sit_without_lord close it in absentia).
    new_eng = None
    land_time = None
    try:
        _nd = datetime.date.fromordinal(cur_date.toordinal() + 1)
        _found = _wake_engagements(conn, pid, open_span, _nd,
                                   _nd.toordinal() * 1440 - 1)
        if _found:
            new_eng = _found[0]
            land_time = max(0, int(new_eng["at"]) - ENGAGEMENT_LEAD_MIN
                            - _nd.toordinal() * 1440)
    except Exception as exc:
        print(f"[span] new-day engagement lookup skipped: {exc}")

    # bf1107 G-SPAN-3 (user 11-06 'After a span ... it should be the morning of the day it stops on.
    # That would still count as 7 days'): the LAST day's step lands at SPAN_LANDING_MIN (08:00), not at
    # the start's clock time. Seven steps are still seven turned days (Jan 1 16:23 -> Jan 8 08:00).
    # An engagement wake that lands EARLIER than 08:00 keeps its own time (it wins); one later than
    # 08:00 is simply live on the morning he lands, so its wake is not raised for a span already over.
    if int(open_span.get("done") or 0) + 1 >= int(open_span.get("days") or 1):
        if land_time is None or int(land_time) > SPAN_LANDING_MIN:
            land_time = SPAN_LANDING_MIN
            new_eng = None

    # Before a Wednesday day-pass on a beat-bearing Span (>= 7d), mark Span-active
    # household NPCs full so weekly_offscreen_pass skips them (zero double-counting).
    _next_ord = cur_date.toordinal() + 1
    if int(open_span.get("days") or 0) >= 7 and _next_ord % 7 == 3 and open_span.get("npc_picks"):
        try:
            from db import endeavours as _end_sp
            _sp_wk = _end_sp.week_of(_next_ord)
            for _ncid, _npick in (open_span.get("npc_picks") or {}).items():
                _npur = (_npick.get("pursuit") if isinstance(_npick, dict) else "rest") or "rest"
                _end_sp.mark_full(None, _ncid, _sp_wk, _npur, conn=conn)
        except Exception:
            pass

    new_date, new_time, new_day_ord, landing_min, events = _pass_one_day(
        conn, cur_date, cur_time, land_time=land_time
    )

    open_span["done"] = int(open_span.get("done") or 0) + 1
    # The lord eats and sleeps through the span: bars dealt at every day step.
    _deal_span_bars(conn, pid, open_span, landing_min, "day")

    # When the lord died or the 'Player' role moved during the day's passes,
    # abort the old player's pursuit beats and close the span cleanly.
    lord_gone = _is_lord_dead(conn, pid)
    if not lord_gone:
        # Resolve any pursuit beats due on this day and run the home deed roll.
        _resolve_due_beats_and_home_deed(
            conn, pid, open_span, new_day_ord, landing_min, events
        )
        lord_gone = _is_lord_dead(conn, pid)

    # (g) Wakes, checked after the day.
    wake = _check_wakes_after_day(conn, pid, open_span, new_day_ord,
                                  lord_gone=lord_gone, landing_min=landing_min)
    if wake is None and new_eng is not None and not lord_gone:
        wake = _engagement_wake(conn, open_span, new_eng, landing_min)
    if lord_gone and not (isinstance(wake, dict) and wake.get("kind") == "lord_dead"):
        wake = {
            "kind": "lord_dead",
            "ref": pid or "",
            "text": "You have died.",
            "may_carry_on": False,
        }

    # The landing: the steward and the petitioners who asked during the Span
    # (its own beats mint petitions) come to the lord now, not mid-Turning.
    if not lord_gone and int(open_span["done"]) >= int(open_span.get("days") or 1):
        # bf1107 FX3 (G-SPAN-3, user 11-06 'start in the solar'): the final-day wake is computed
        # BEFORE this landing round and recorded on open_span, and the lord is seated in his solar
        # first, so the steward / petitioners are staged where he stands - and an engagement wake
        # (appointment / council / moot) still keeps him where it sits.
        if isinstance(wake, dict):
            open_span["wake"] = wake
        _seat_lord_in_solar(conn, pid, open_span)
        try:
            from db import finance_elbow
            finance_elbow.pass_(conn, events, landing_min)
        except Exception as exc:
            print(f"[span] finance_elbow skipped: {exc}")
        try:
            from db import petitions
            petitions.pass_(conn, events, landing_min)
        except Exception as exc:
            print(f"[span] petitions pass skipped: {exc}")

    # Female-player pregnancy milestone headlines (day 45 suspected, day 90 certain).
    if not lord_gone and pid:
        try:
            _pr = _one(
                conn,
                "MATCH (c:Character {id: $id}) RETURN c.gender, c.pregnant_due, c.pregnant_since",
                {"id": pid},
            )
            if _pr and (_pr[0] or "") == "Female" and _pr[1]:
                _since_ord = _pr[2].toordinal() if _pr[2] else (_pr[1].toordinal() - 270)
                _prev_d = cur_date.toordinal() - _since_ord
                _now_d = new_day_ord - _since_ord
                if _prev_d < 45 <= _now_d:
                    events.append("You have missed your courses this month and suspect you may be with child.")
                elif _prev_d < 90 <= _now_d:
                    events.append("There is no mistaking it now: you are with child.")
        except Exception as exc:
            print(f"[span] player pregnancy milestone check skipped: {exc}")

    # (h) Append the day's player-facing event strings to headlines (cap 40).
    headlines_today = _clean_headlines(events, conn=conn, pid=pid)
    frenzy_raw = [n.get("text") for n in _NEWS_TODAY
                  if isinstance(n, dict) and n.get("kind") == "vampire_frenzy" and n.get("text")]
    frenzy_texts = set(_clean_headlines(frenzy_raw, conn=conn, pid=pid)) if frenzy_raw else set()
    wake_text = str(wake.get("text") or "").strip()[:160] if isinstance(wake, dict) else ""
    is_frenzy_wake = isinstance(wake, dict) and wake.get("kind") == "fledgling_frenzy"
    if wake_text and wake_text not in headlines_today:
        headlines_today.append(wake_text)
    hl = list(open_span.get("headlines") or [])
    for text in headlines_today:
        entry = {"day": new_day_ord, "text": text}
        if (is_frenzy_wake and text == wake_text) or text in frenzy_texts:
            entry["house"] = True
        hl.append(entry)
    open_span["headlines"] = hl[-HEADLINE_CAP:]
    # the servants' word of the day, structured (who told it; what it opens to)
    news_today = [dict(n, day=new_day_ord) for n in _NEWS_TODAY]
    del _NEWS_TODAY[:]
    if news_today:
        # compact on the open span only (the 16 KB state); the text also rides the headlines
        keep = [{k: (str(n.get(k) or "")[:200] if k == "text" else n.get(k))
                 for k in ("day", "text", "kind", "ev_id", "deed_id", "war_id", "teller", "teller_cid")}
                for n in news_today]
        open_span["news"] = (list(open_span.get("news") or []) + keep)[-NEWS_CAP:]

    done_int = int(open_span["done"])
    days_int = int(open_span.get("days") or 1)
    is_done = done_int >= days_int

    # If the lord died/changed mid-span or the span reached its final day, finish at once.
    if is_done or lord_gone or (isinstance(wake, dict) and wake.get("kind") == "lord_dead"):
        fresh_st = load(conn)
        fresh_op = fresh_st.get("open_span")
        same_open = bool(
            isinstance(fresh_op, dict)
            and fresh_op.get("id") == open_span.get("id")
        )
        if same_open:
            st["history"] = list(fresh_st.get("history") or st.get("history") or [])
            st["open_span"] = open_span
        closed_span = _finish(conn, pid, st, landing_min)
        if isinstance(closed_span, dict) and wake is not None:
            closed_span["wake"] = wake
        if same_open:
            save(conn, st)
        out = {
            "ok": True,
            "day": new_day_ord,
            "date": new_date.isoformat(),
            "time": new_time,
            "headlines_today": headlines_today,
            "news_today": news_today,
            "wake": wake,
            "done": True,
            "span": public_span(closed_span),
        }
        try:
            from db import weather
            viewer_pid = (player_id(conn) if lord_gone else pid) or pid
            _w = weather.viewer_weather(conn, viewer_pid)
            if _w is not None:
                out["weather"] = _w
            _wm_map = weather.weather_map(conn)
            if _wm_map is not None:
                out["weather_map"] = _wm_map
        except Exception as exc:
            print(f"[weather] span_step skipped: {exc}")
        return out

    if wake is not None:
        open_span["wake"] = wake
    save(conn, st)
    if (
        wake is None
        and done_int < days_int
        and done_int > 0
    ):
        # The shared world fold (db/world_fold.py): owed every 30 game days
        # (note_day is fed by run_day_passes); paid here, between span days.
        try:
            import world_manager as _wm
            from db import world_fold as _wfold
            _folded = _wfold.fold_if_owed(f"span day {done_int}", force_retry=True)
            if _folded:
                if _LAST_CONN["conn"] is None or _LAST_CONN["conn"] is conn:
                    _db, live_conn = _wm.get_handles()
                    if live_conn is not None and live_conn is not conn:
                        _bind_conn(live_conn)
                if _LAST_CONN["conn"] is not None and _LAST_CONN["conn"] is not conn:
                    open_span = load(_LAST_CONN["conn"]).get("open_span") or open_span
        except Exception as exc:
            print(f"[span] reopen skipped: {exc}")
    out = {
        "ok": True,
        "day": new_day_ord,
        "date": new_date.isoformat(),
        "time": new_time,
        "headlines_today": headlines_today,
        "news_today": news_today,
        "wake": wake,
        "done": False,
        "span": public_span(open_span),
    }
    try:
        from db import weather
        _c = _LAST_CONN["conn"] if _LAST_CONN["conn"] is not None else conn
        _w = weather.viewer_weather(_c, pid)
        if _w is not None:
            out["weather"] = _w
        _wm_map = weather.weather_map(_c)
        if _wm_map is not None:
            out["weather_map"] = _wm_map
    except Exception as exc:
        print(f"[weather] span_step skipped: {exc}")
    return out


class _DaysPassed(int):
    """An int count of days passed that also supports dict-style .get() / [] lookups."""
    def __new__(cls, days, info=None):
        obj = super().__new__(cls, int(days))
        obj._info = dict(info or {})
        obj._info.setdefault("ok", True)
        obj._info.setdefault("days", int(days))
        obj._info.setdefault("days_passed", int(days))
        return obj

    def get(self, key, default=None):
        return self._info.get(key, default)

    def __getitem__(self, key):
        return self._info[key]

    def __contains__(self, key):
        return key in self._info

    def keys(self):
        return self._info.keys()

    def items(self):
        return self._info.items()

    def values(self):
        return self._info.values()


def _as_date_val(d):
    if d is None:
        return None
    if hasattr(d, "date"):
        return d.date()
    if isinstance(d, datetime.date):
        return d
    if isinstance(d, str):
        try:
            return datetime.date.fromisoformat(d[:10])
        except (TypeError, ValueError):
            return None
    return None


def _age_on_date(dob, today):
    dob = _as_date_val(dob)
    today = _as_date_val(today)
    if not (dob and today):
        return None
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _settle_carried_for_span(conn, pid=None):
    """Lazily settle any carried babes into cradles before a Span starts."""
    try:
        from db import infant_care as _ic_sp
        carriers = set(_ic_sp.all_carried(conn).values())
        if pid:
            carriers.add(pid)
        for car in sorted(carriers):
            _ic_sp.settle_carried(conn, car, reason="span")
    except Exception:
        pass


def _age_months_on_date(dob, today):
    if not (dob and today):
        return 0
    return max(0, (today.year - dob.year) * 12 + (today.month - dob.month)
               - (1 if today.day < dob.day else 0))


def _target_bday_date(dob, target_age):
    try:
        return datetime.date(dob.year + int(target_age), dob.month, dob.day)
    except ValueError:
        return datetime.date(dob.year + int(target_age), 3, 1)


def run_to_birthday(conn, pid, age=2, max_days_chunk=None):
    """Pass game days headless using the Span's day-pass machinery until `pid`
    reaches `age` (default `ages.INFANT_AGE`, 2). When `max_days_chunk` is set
    (OI-2156), runs at most that many days per call and returns chunk progress
    with `done: False` until target age or death, running finalization only
    once `done` is True. Safe to call from the server with no client."""
    from db.ages import INFANT_AGE

    if conn is None:
        return _DaysPassed(0, {"ok": False, "done": True, "reason": "no world", "days": 0})
    _bind_conn(conn)
    if not pid:
        pid = player_id(conn)
    if not pid:
        return _DaysPassed(0, {"ok": False, "done": True, "reason": "no player soul", "days": 0})

    # If a stale open span is still sitting in GameState.span_state, close it
    # cleanly first so it never interferes with or outlives the birthday skip.
    st = load(conn)
    open_span = st.get("open_span")
    if isinstance(open_span, dict) and open_span.get("status") == "open":
        d0, t0 = _clock(conn)
        span_owner = open_span.get("pid") or open_span.get("lord_id") or pid
        _finish(conn, span_owner, st, d0.toordinal() * 1440 + int(t0))
        save(conn, st)

    _settle_carried_for_span(conn, pid)

    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, coalesce(c.is_dead, false), c.died_on", {"c": pid})
    cur_date, cur_time = _clock(conn)
    target_age = int(INFANT_AGE if age is None else age)

    def _bday_res(ok, done, dead, days_p, cur_d, cur_t, cur_a, dob_v, d_done, d_tot, evs=(), extra=None):
        pct = 100.0 if done else round(min(99.9, 100.0 * d_done / max(1, d_tot)), 1)
        pay = {
            "ok": ok, "done": done, "dead": dead, "pid": pid, "age": cur_a,
            "age_months": _age_months_on_date(dob_v, cur_d), "target_age": target_age,
            "days": days_p, "days_passed": days_p, "days_done": d_done, "days_total": d_tot,
            "progress_pct": pct, "events": list(evs),
            "day": cur_d.toordinal(), "date": cur_d.isoformat(), "time": int(cur_t),
        }
        if extra:
            pay.update(extra)
        return _DaysPassed(days_p, pay)

    if not row or bool(row[1]) or row[2] is not None:
        return _bday_res(False, True, True, 0, cur_date, cur_time, None, None, 0, 0, extra={"reason": "dead or missing"})
    dob = _as_date_val(row[0])
    cur_age = _age_on_date(dob, cur_date)
    bday_date = _target_bday_date(dob, target_age) if dob else cur_date
    days_total = max(1, (bday_date - dob).days) if dob else 1
    if dob is None or cur_age is None or cur_age >= target_age:
        return _bday_res(True, True, False, 0, cur_date, cur_time, cur_age, dob, days_total, days_total)

    started_as_player = (player_id(conn) == pid)
    max_days = max(366 * max(1, target_age - cur_age + 2), 1500)
    step_limit = max(1, int(max_days_chunk)) if max_days_chunk is not None else max_days
    days_passed = 0
    chunk_events = []

    while days_passed < step_limit:
        cur_date, cur_time = _clock(conn)
        cur_age = _age_on_date(dob, cur_date)
        if cur_age is not None and cur_age >= target_age:
            break
        if _is_soul_dead(conn, pid):
            break
        if started_as_player and _is_lord_dead(conn, pid):
            break

        cur_date, cur_time, _day_ord, _landing_min, _events = _pass_one_day(
            conn, cur_date, cur_time
        )
        days_passed += 1
        if _events and len(chunk_events) < 6:
            for _ev in _events:
                if isinstance(_ev, str) and _ev.strip() and len(chunk_events) < 6:
                    chunk_events.append(_ev.strip())

        # Pay the shared 30-day world fold when running against the live server handle.
        try:
            import world_manager as _wm
            from db import world_fold as _wfold
            _db, live_before = _wm.get_handles()
            if live_before is conn:
                _folded = _wfold.fold_if_owed(
                    f"birthday span day {days_passed}", force_retry=True
                )
                if _folded:
                    _db2, live_after = _wm.get_handles()
                    if live_after is not None and live_after is not conn:
                        conn = live_after
                        _bind_conn(conn)
        except Exception as exc:
            print(f"[span] run_to_birthday fold skipped: {exc}")

    cur_date, cur_time = _clock(conn)
    final_age = _age_on_date(dob, cur_date)
    landing_min = cur_date.toordinal() * 1440 + int(cur_time)
    soul_dead = _is_soul_dead(conn, pid)
    lord_dead = bool(started_as_player and _is_lord_dead(conn, pid))
    reached = bool(final_age is not None and final_age >= target_age)
    done = bool(soul_dead or lord_dead or reached or (max_days_chunk is None))

    if done and not soul_dead:
        # Ensure the second-birthday level-up has run (idempotent if daily_pass
        # already ran it) and keep the player character non-placeholder.
        if final_age is not None and final_age >= INFANT_AGE:
            try:
                from db.level_up import level_up_child
                trow = _one(
                    conn,
                    "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.roles",
                    {"c": pid},
                )
                if trow and not trow[0]:
                    level_up_child(conn, pid, cur_date.toordinal(), events=None, dress=True)
                if player_id(conn) == pid:
                    conn.execute(
                        "MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
                        {"c": pid},
                    )
            except Exception as exc:
                print(f"[span] run_to_birthday level_up check skipped: {exc}")

    # Bars for whoever is the player now - the infant, or (if he died in the
    # skip and play passed on) his successor - and that soul's league, as
    # _finish does at a Span's landing.
    active_pid = player_id(conn) or pid
    if done and days_passed > 0 and active_pid and not _is_soul_dead(conn, active_pid):
        try:
            from db import needs
            needs.activate_player(conn, active_pid, landing_min)
            league_now = _league_cids(conn, active_pid, landing_min)
            for lcid in league_now:
                if lcid and not _is_soul_dead(conn, lcid):
                    needs.activate(conn, lcid, landing_min)
            cids = [
                c for c in dict.fromkeys([active_pid] + list(league_now))
                if c and not _is_soul_dead(conn, c)
            ]
            if cids:
                needs.deal_bars(conn, cids, landing_min, f"bday|{pid}|{days_passed}")
        except Exception as exc:
            print(f"[span] run_to_birthday needs skipped: {exc}")

    days_done = min(days_total, max(0, (cur_date - dob).days)) if dob else days_passed
    return _bday_res(True, done, soul_dead, days_passed, cur_date, cur_time,
                     final_age, dob, days_done, days_total, chunk_events,
                     extra={"active_pid": active_pid})


def carry_on(conn, pid=None):
    """Resume an open span after a declinable wake."""
    _bind_conn(conn)
    st = load(conn)
    open_span = st.get("open_span")
    if not isinstance(open_span, dict) or open_span.get("status") != "open":
        return {"ok": False, "reason": "no open span", "span": None}
    span_pid = open_span.get("pid") or open_span.get("lord_id")
    if not pid:
        pid = span_pid or player_id(conn)
    elif span_pid and pid != span_pid:
        pid = span_pid
    if _is_lord_dead(conn, pid):
        return {"ok": False, "reason": "you are no longer among the living",
                "span": public_span(open_span)}
    wake = open_span.get("wake")
    if isinstance(wake, dict) and not wake.get("may_carry_on", True):
        return {"ok": False, "reason": "this wake cannot be waved away",
                "span": public_span(open_span)}
    open_span["wake"] = None
    save(conn, st)
    return {"ok": True, "span": public_span(open_span)}


def stop(conn, pid=None):
    """End an open span at the current day (Stop or Attend).

    Beats resolve only on `span_tables.beat_days(days)` during `step()`. A span
    stopped before its first beat resolves nothing (no partial beat is rolled).
    """
    _bind_conn(conn)
    st = load(conn)
    open_span = st.get("open_span")
    if not isinstance(open_span, dict) or open_span.get("status") != "open":
        return {"ok": False, "reason": "no open span", "span": None}
    span_pid = open_span.get("pid") or open_span.get("lord_id")
    if not pid:
        pid = span_pid or player_id(conn)
    elif span_pid and pid != span_pid:
        pid = span_pid
    d, t = _clock(conn)
    landing_min = d.toordinal() * 1440 + int(t)
    closed_span = _finish(conn, pid, st, landing_min)
    save(conn, st)
    return {
        "ok": True,
        "day": d.toordinal(),
        "date": d.isoformat(),
        "time": int(t),
        "done": True,
        "span": public_span(closed_span),
    }


def _open_pursuit_lines(conn, op):
    try:
        from db import span_pursuits
        return span_pursuits.chronicle_pursuit_lines(conn, op)
    except Exception as exc:
        print(f"[span] pursuit regard skipped: {exc}")
        return []


def _open_conceptions(conn, op):
    try:
        from db import span_pursuits
        return span_pursuits.chronicle_conceptions(conn, op)
    except Exception as exc:
        print(f"[span] conceptions debug skipped: {exc}")
        return []


_ANSWER_LOCK = threading.Lock()


def _ask_effects(ask):
    """{choice: [(who_feels, stat, delta)]} for one ask (who = 'lord'|'actor').

    THE LORD (user 11-04) decides how a pursuit aimed at him went, and his answer is the BAND:
    welcome = success, pass = NOTHING (user 11-05), rebuff = failure. The ACTOR's feelings toward the lord move by
    the SAME table the dice use for a pursuit aimed at anyone else (span_tables.PURSUITS, through
    span_tables.scaled with the span's days), ONCE PER BEAT the soul spent on him (ask['_beats'],
    a 4-week span = 4x), the total under EDGE_SPAN_CAP per stat. Which entry: befriend / win_favour
    their own to_actor; flirt / flirt_at_lord / court the flirt's (attraction 6 / -4);
    proselytise has no regard entry, so +3 / -3 opinion a beat.
    The LORD's own feelings toward the actor are NEVER moved (bf1107 G-SPAN-1, user 11-06 'my outward
    regards stats are meant to be zeros': the player's outward regard is zero by law - reckoning drops any
    delta observed by the lord, familiarity.py / edge_memory_engine.py): his answer is the BAND and the
    memory, and only the actor's heart toward him moves."""
    from db import span_pursuits as sp
    from db import span_tables as st_
    pur = ask.get("pursuit")
    romantic = pur in sp.TOWARD_ASK_ROMANTIC
    n = max(1, int(ask.get("_beats") or 1))
    days = max(1, int(ask.get("_days") or 7))
    if romantic:
        src = st_.PURSUITS["flirt"]
    elif pur == "proselytise":
        src = dict(success=dict(to_actor=dict(opinion=3)), failure=dict(to_actor=dict(opinion=-3)))
    else:
        src = st_.PURSUITS.get(pur) or {}
    # PASS IS NEUTRAL (user 11-05: "make the let it pass neutral, zero movement"): letting it
    # pass moves nobody's feelings, as an unanswered ask settled 'pass' never did either.
    bands = {"welcome": ("success", st_.BAND_SUCCESS), "rebuff": ("failure", st_.BAND_FAILURE)}
    out = {"pass": [], "welcome": [], "rebuff": []}
    for choice, (branch, band) in bands.items():
        spec = (src.get(branch) or {}).get("to_actor") or {}
        for stat, raw in spec.items():
            if stat not in ("opinion", "trust", "fear", "attraction"):
                continue    # esteem is judged by deeds (virtues.judge, its one door), not by a
                            # feeling move - apply_felt has no edge for it (Argon 11-05: KeyError)
            one = st_.scaled(int(raw), band, days)
            total = max(-st_.EDGE_SPAN_CAP, min(st_.EDGE_SPAN_CAP, one * n))
            if total:
                out[choice].append(("actor", stat, total))
    # bf1107 G-SPAN-1: no ('lord', ...) moves here - they wrote an OPINION_OF edge on the player's own
    # node (the bug report "Why does this give me opinion +5?"). Do not put them back.
    return out


def _apply_ask_effects(conn, ask, choice):
    """Through dialogue_actions.apply_felt (the one door; turn_cap = the span cap so a per-beat total
    lands whole, the day cap of 25 still holds). The lord is the feeler for his own edges -
    apply_felt takes any character id as observer, the player included."""
    import dialogue_actions
    lord = str(ask.get("_lord") or "")
    actor = str(ask.get("actor") or "")
    moves = []
    for who, stat, delta in _ask_effects(ask).get(choice, []):
        obs, tgt = (lord, actor) if who == "lord" else (actor, lord)
        try:
            # the raw writer moves at most 5 a call (its own bound): a per-beat total goes in
            # chunks of 5; the day's 25 allowance still holds
            moved, left = 0, int(delta)
            while left:
                step = max(-5, min(5, left))
                got, _new = dialogue_actions.apply_felt(conn, obs, tgt, stat, step, turn_cap=5)
                if not got:
                    break
                moved += int(got)
                left -= step
            moves.append({"who": who, "stat": stat, "asked": delta, "moved": int(moved)})
        except Exception as exc:
            print(f"[span] toward feel {who}/{stat} skipped: {exc}")
    return moves


def _find_ask(st, key):
    for h in reversed(st.get("history") or []):
        if not isinstance(h, dict):
            continue
        for a in h.get("toward_asks") or []:
            if isinstance(a, dict) and a.get("key") == key:
                return h, a
    return None, None


def toward_answer(conn, key, choice):
    """The lord's answer to one 'toward you' ask: applied ONCE (a second answer is refused),
    marked on the stored ask BEFORE any effect is written (a double click or a reload can not
    double-apply), then the feelings and the deferred memory. -> {ok, ask} or {ok:false, reason}."""
    _bind_conn(conn)
    if choice not in ("welcome", "pass", "rebuff"):
        return {"ok": False, "reason": "no such answer"}
    key = str(key or "")
    with _ANSWER_LOCK:
        st = load(conn)
        op = st.get("open_span")
        if isinstance(op, dict) and key.startswith(str(op.get("id") or "\0") + "|"):
            return {"ok": False, "reason": "the span is not over"}
        h, ask = _find_ask(st, key)
        if ask is None:
            return {"ok": False, "reason": "no such ask"}
        if ask.get("answered"):
            return {"ok": False, "reason": "answered", "ask": _public_asks([ask])[0]}
        lord = str(ask.get("_lord") or "")
        if lord and (lord != str(player_id(conn) or "") or _is_soul_dead(conn, lord)):
            return {"ok": False, "reason": "that was another lord's span"}
        if _is_soul_dead(conn, ask.get("actor")):
            return {"ok": False, "reason": "they are dead"}
        ask["answered"] = choice
        save(conn, st)
        d, t = _clock(conn)
        now_min = d.toordinal() * 1440 + int(t)
        moves = _apply_ask_effects(conn, ask, choice) or []
        # how they took his answer (user 11-04): the moves AS APPLIED (caps included), worded
        # as the letters' line is; the numbers for debug
        theirs = [m for m in moves if m.get("who") == "actor"]
        mine = [m for m in moves if m.get("who") == "lord"]
        ask["felt"] = {"moves": [{k: m.get(k) for k in ("stat", "asked", "moved")} for m in theirs],
                       "yours": [{k: m.get(k) for k in ("stat", "asked", "moved")} for m in mine]}
        try:
            from db import post_engine as _pe_felt
            ask["felt_line"], ask["felt_tone"] = _pe_felt.felt_words(
                conn, lord or player_id(conn), ask.get("actor"), theirs)
        except Exception as exc:
            print(f"[span] answer felt line skipped: {exc}")
        _ask_memory(conn, h, ask, choice, now_min)
        save(conn, st)
        return {"ok": True, "ask": _public_asks([ask])[0]}


def _ask_memory(conn, h, ask, choice, now_min):
    """Write the deferred memory ONCE PER ASK. Not once per owner: the owner of every ask is
    the lord, and his own pursuits' memory had always taken that one per-span slot already
    (write_span_memories adds him to memories_written), so no answer ever wrote one (review
    11-04). Each ask is its own (who, what, toward whom) group, as the memories reckon them."""
    from db import span_pursuits
    m = ask.get("_mem")
    owner = str((m or {}).get("owner") or "")
    key = f"{owner}|{ask.get('key') or ''}"
    if not owner or key in (h.get("ask_mem_keys") or []):
        return False
    if span_pursuits.write_ask_memory(conn, ask, choice, now_min):
        h.setdefault("ask_mem_keys", []).append(key)
        return True
    return False


def settle_unanswered(conn, st, now_min):
    """A new span begins: every ask still open from earlier spans is settled as 'pass' (its
    memory written at the middling outcome, no feeling moved). A dead actor's gets no memory.
    Mutates `st` (the caller saves)."""
    for h in st.get("history") or []:
        if not isinstance(h, dict):
            continue
        for ask in h.get("toward_asks") or []:
            if isinstance(ask, dict) and not ask.get("answered"):
                ask["answered"] = "pass"
                if not _is_soul_dead(conn, ask.get("actor")):
                    _ask_memory(conn, h, ask, "pass", now_min)


def chronicle(conn, span_id):
    """Return the stored summary of a closed (or open) span by id."""
    _bind_conn(conn)
    st = load(conn)
    op = st.get("open_span")
    if isinstance(op, dict) and op.get("id") == span_id:
        from db import span_pursuits
        sections = span_pursuits.build_chronicle_sections(op)
        start_day_int = int(op.get("start_day") or 0)
        days_done_int = int(op.get("done") or 0)
        return {
            "ok": True,
            "chronicle": {
                "id": op["id"],
                "dates": _format_span_dates(start_day_int, days_done_int),
                "start_day": start_day_int,
                "days_done": days_done_int,
                "pursuits": list(sections.get("pursuits") or []),
                "pursuit_lines": _open_pursuit_lines(conn, op),
                "conceptions": _open_conceptions(conn, op),
                "house": list(sections.get("house") or []),
                "toward_you": _open_toward_you(conn, op),
                "toward_asks": _open_toward_asks(conn, op),
                "realm": list(sections.get("realm") or []),
                "world": list(sections.get("world") or []),
                "paragraph": str(op.get("paragraph") or ""),
                "headlines": list(op.get("headlines") or []),
                "petitions": list(op.get("petitions") or []),
                "status": op.get("status") or "open",
            },
        }
    for h in reversed(st.get("history") or []):
        if isinstance(h, dict) and h.get("id") == span_id:
            start_day_int = int(h.get("start_day") or 0)
            days_done_int = int(h.get("days_done") or 0)
            return {
                "ok": True,
                "chronicle": {
                    "id": h.get("id") or "",
                    "dates": str(h.get("dates") or _format_span_dates(start_day_int, days_done_int)),
                    "start_day": start_day_int,
                    "days_done": days_done_int,
                    "pursuits": list(h.get("pursuits") or []),
                    "pursuit_lines": list(h.get("pursuit_lines") or []),
                    "house": list(h.get("house") or []),
                    "house_lines": list(h.get("house_lines") or []),
                    "conceptions": list(h.get("conceptions") or []),
                    "toward_you": list(h.get("toward_you") or []),
                    "toward_asks": _public_asks(h.get("toward_asks")),
                    "realm": list(h.get("realm") or []),
                    "world": list(h.get("world") or []),
                    "paragraph": str(h.get("paragraph") or ""),
                    "headlines": list(h.get("headlines") or []),
                    "petitions": list(h.get("petitions") or []),
                    "status": "closed",
                },
            }
    return {"ok": False, "reason": "no such span", "chronicle": None}
