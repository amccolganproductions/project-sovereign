"""Phase A2a — Clear the dead player's session state on succession.

When the played character dies and an heir succeeds to the 'Player' role,
every cached player id, per-player in-memory session structure, and dead-man
GameState blob is reset here so nothing from the dead man's session leaks into
the heir's life and nothing continues steering the heir as an NPC.
"""
import json
import sys

_reset_hooks = []


def register_reset(fn):
    """Register a process-level reset hook (used by main.py at module load)."""
    if callable(fn) and fn not in _reset_hooks:
        _reset_hooks.append(fn)
    return fn


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _clear_gamestate_blobs(conn):
    """Clear player-scoped GameState blobs (bed_favourite, address_pref_state,
    pastime_state). Each column may be lazily added by its own engine, so each
    update runs independently."""
    if conn is None:
        return
    for col in ("bed_favourite", "address_pref_state", "pastime_state"):
        try:
            conn.execute(f"MATCH (g:GameState) SET g.{col} = ''")
        except Exception:
            pass


def _stale_appointments(conn, old_pid, locations=None):
    """Stale the dead lord's personal calendar appointments (subj == old_pid)
    and release any summoned NPC."""
    if conn is None or not old_pid:
        return
    try:
        from db import appointment_engine as ae
        from db import drama_engine as de
        now_min = de.now_abs(conn)
        locs = locations if locations is not None else ae._locations()
        rows = _rows(
            conn,
            "MATCH (e:EventNode) WHERE e.type = 'appointment' "
            "AND e.subject_id = $pid "
            "AND NOT coalesce(e.state, '') IN "
            "['stale', 'resolved', 'cancelled', 'lapsed'] "
            "RETURN e.id ORDER BY e.id",
            {"pid": old_pid},
        )
        for (aid,) in rows:
            node = ae._node(conn, aid)
            if not node:
                continue
            det = node.get("detail") or {}
            venue = node.get("room_id")
            ae.finish(conn, node, "stale", now=now_min, locs=locs)
            if venue:
                for cid in set(det.get("invitees") or ()) | set(det.get("called") or ()):
                    if cid:
                        ae._lift(conn, cid, venue, now_min)
    except Exception as exc:
        print(f"[heir] appointment cleanup skipped: {exc}")


def _lapse_hushes(conn, old_pid):
    """Lapse every hush held by the dead man (KNOWS_DEED.hushed_by == old_pid)."""
    if conn is None or not old_pid:
        return
    try:
        from db import deeds
        from db import word_spread as ws
        if not deeds.has_word_cols(conn):
            return
        rows = _rows(
            conn,
            "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
            "WHERE r.hushed_by = $pid "
            "RETURN c.id, d.id, coalesce(r.hush_how, '') "
            "ORDER BY c.id, d.id",
            {"pid": old_pid},
        )
        if not rows:
            return
        todo = []
        for cid, did, how in rows:
            if not cid or not did:
                continue
            old_how = (how or "asked").split(":", 1)[-1] \
                if (how or "").startswith("lapsed:") else (how or "asked")
            if old_how == "seal":
                continue
            ws._lapsed_husher[(cid, did)] = old_pid
            todo.append({"c": cid, "d": did, "how": f"lapsed:{old_how}"})
        if todo:
            try:
                conn.execute(
                    "UNWIND $rows AS u "
                    "MATCH (c:Character {id: u.c})-[r:KNOWS_DEED]->"
                    "(d:Deed {id: u.d}) "
                    "SET r.hushed_by = '', r.hush_how = u.how",
                    {"rows": todo},
                )
            except Exception:
                for u in todo:
                    conn.execute(
                        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                        "(d:Deed {id: $d}) "
                        "SET r.hushed_by = '', r.hush_how = $how",
                        u,
                    )
    except Exception as exc:
        print(f"[heir] hush lapse skipped: {exc}")


def _drop_blackmail(conn, old_pid):
    """Drop blackmail leverage held by the dead man (EventNode detail
    blackmail.by == old_pid)."""
    if conn is None or not old_pid:
        return
    # C8: a DEPOSED lord lives on as one of the world's souls - what he knows and holds over others stays his
    # (NPC parity); only a dead man's leverage dies with him.
    try:
        alive = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": old_pid})
        if alive and not alive[0][0]:
            return
    except Exception as exc:
        print(f"[heir] blackmail life check skipped: {exc}")
    # Epic C (C7): the one-store ledger. His open demands lapse, and his holds, bound
    # votes, silence pacts and owed favours die with him (the heir inherits no secret:
    # KNOWS_DEED is per soul).
    try:
        from db import blackmail
        blackmail.on_character_death(conn, old_pid)
    except Exception as exc:
        print(f"[heir] blackmail ledger cleanup skipped: {exc}")
    try:
        rows = _rows(
            conn,
            "MATCH (e:EventNode) "
            "WHERE coalesce(e.detail, '') CONTAINS 'blackmail' "
            "RETURN e.id, e.detail ORDER BY e.id",
        )
        for eid, raw in rows:
            if not raw:
                continue
            try:
                det = json.loads(raw)
            except Exception:
                continue
            if not isinstance(det, dict):
                continue
            bm = det.get("blackmail")
            if not isinstance(bm, dict) or bm.get("by") != old_pid:
                continue
            det.pop("blackmail", None)
            flags = det.get("flags")
            if isinstance(flags, dict):
                flags.pop("blackmailed", None)
            conn.execute(
                "MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                {"id": eid, "d": json.dumps(det)},
            )
    except Exception as exc:
        print(f"[heir] blackmail cleanup skipped: {exc}")


def reset(conn, old_pid, new_pid, *, locations=None, first=True) -> None:
    """Clear cached player ids, per-player in-memory state, and dead-man
    GameState blobs when `new_pid` succeeds `old_pid` as the player.

    `first` False = a PICK on the succession screen (heir.choose): `old_pid`
    is a LIVING candidate the player passed over, so only the caches and the
    session are reset - his own orders, seat, appointments, hushes and
    blackmail are his and stay (Argon R1)."""
    try:
        import move_engine
        move_engine.forget_player()
        if first:   # (PLAN_SALLY D3) the dead man's bailey latch is not the heir's: his own first move sets his
            from db import war_engine as _we_hs
            _st_hs = _we_hs._load_state(conn)
            if _st_hs.get("ward"):
                _st_hs["ward"] = ""
                _we_hs._save_state(conn, _st_hs)
    except Exception as exc:
        print(f"[heir] move_engine reset skipped: {exc}")

    try:
        from db import valet_engine
        valet_engine.forget_player(conn)
    except Exception as exc:
        print(f"[heir] valet_engine reset skipped: {exc}")

    try:
        from db import door_locks
        door_locks.forget_player(old_pid=old_pid)
    except Exception as exc:
        print(f"[heir] door_locks reset skipped: {exc}")

    try:
        from db import order_engine
        order_engine.forget_player(conn, old_pid=old_pid if first else None,
                                   new_pid=new_pid)
    except Exception as exc:
        print(f"[heir] order_engine reset skipped: {exc}")

    if first:
        try:
            from db import pose_book
            pose_book.forget_player(conn, old_pid=old_pid)
        except Exception as exc:
            print(f"[heir] pose_book reset skipped: {exc}")

    hooks = list(_reset_hooks)
    if not hooks:
        m = sys.modules.get("main")
        fn = getattr(m, "_reset_heir_session", None) if m is not None else None
        if callable(fn):
            hooks.append(fn)
    for fn in hooks:
        try:
            fn(conn, old_pid, new_pid)
        except TypeError:
            try:
                fn()
            except Exception as exc:
                print(f"[heir] main reset hook failed: {exc}")
        except Exception as exc:
            print(f"[heir] main reset hook failed: {exc}")

    try:
        from db import idle_engine
        idle_engine.forget_player(conn, old_pid=old_pid, new_pid=new_pid)
    except Exception as exc:
        print(f"[heir] idle_engine reset skipped: {exc}")

    try:
        from db import sightings_store
        sightings_store.forget_player(conn, old_pid=old_pid)
    except Exception as exc:
        print(f"[heir] sightings_store reset skipped: {exc}")

    _clear_gamestate_blobs(conn)
    if first:
        _stale_appointments(conn, old_pid, locations=locations)
        _lapse_hushes(conn, old_pid)
        _drop_blackmail(conn, old_pid)
        # The dead man's company and a Span he left paused on a wake are his:
        # restored on the heir they would reopen his talk, or his Span with
        # "You have died." (Argon R1).
        try:
            conn.execute("MATCH (g:GameState) SET g.scene_company = ''")
        except Exception:
            pass
        try:
            from db import span_engine
            st = span_engine.load(conn)
            op = st.get("open_span") if isinstance(st, dict) else None
            if isinstance(op, dict) and op.get("status") == "open":
                span_engine.stop(conn, pid=op.get("pid") or op.get("lord_id") or old_pid)
        except Exception as exc:
            print(f"[heir] open span not closed: {exc}")
