"""Guests ride in (Knights epic, Phase P2v).

Cross-castle guest invitations, road errands, guest-chamber lodging, and
homeward departure for knighting ceremonies and feasts.

Laws:
  * Invitations ride as `'feast_invite'` instruments in `db/diplomacy.py`.
    The rules verdict refuses any guest who is dead, a captive (`db/dungeon.py`),
    a commander in the field (`db/war_engine.py`), or an enemy at war with the
    host (Edge Guard 4).
  * Lead time: courier there + answer + ride: `min_lead_days = 2 * road_days + 1`
    for the farthest guest. A guest whose ride exceeds the lead time is refused
    at invite (Edge Guard 3).
  * An accepted guest departs on `event_day - 1 - road_days` so he arrives the
    day before the ceremony via `noble_travel.start_errand`.
  * On arrival, `noble_travel.on_arrival` assigns a bed in `guest_chamber`
    (`SLEEPS_AT`), falling back to `knights.assign_bed_for` when all guest
    chambers are occupied; `guests.tick` places the guest in
    `character_locations` so the schedule pass walks him through the hall and
    notifies the lord via `word.send_word`.
  * If war breaks out (or the guest is taken / enters the field) before the
    ceremony closes, `guests.tick` cancels that guest and calls `end_errand`
    (or `drop_errand` when dead/captive).
  * `guests.close(conn, event_id, today_ord, why="")` ends the errand for every
    guest of `event_id` still on the road or lodged so they ride home and
    recover their own beds.
"""
import datetime
import json
import math


_ALTERS = [
    "ALTER TABLE GameState ADD guests_state STRING DEFAULT ''",
]


def _ensure_schema(conn):
    if conn is None or conn.__dict__.get("_sov_ddl_guests"):
        return
    try:
        from db import outfit_store
        if outfit_store.has_column(conn, "GameState", "guests_state"):
            conn.__dict__["_sov_ddl_guests"] = True
            return
    except Exception:
        pass
    ok = True
    for stmt in _ALTERS:
        try:
            conn.execute(stmt)
        except Exception as exc:
            msg = str(exc).lower()
            if "already exists" not in msg and "already has property" not in msg:
                ok = False
    if ok:
        conn.__dict__["_sov_ddl_guests"] = True


def _one(conn, query, params=None):
    res = conn.execute(query, params or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _ensure_noble_travel(conn):
    """Make sure `noble_travel` and `tick_engine` have `conn` and a RouteEngine
    bound, even when called from an offline probe without full server boot."""
    if conn is None:
        return None
    _ensure_schema(conn)
    try:
        import tick_engine
        if getattr(tick_engine, "_conn", None) is None:
            tick_engine._conn = conn
    except Exception:
        pass
    from db import noble_travel
    eng = getattr(noble_travel, "_engine", None)
    if eng is None:
        try:
            from db import diplomacy
            eng = diplomacy._route_engine(conn)
        except Exception:
            eng = None
    if getattr(noble_travel, "_conn", None) is not conn or (
            eng is not None and getattr(noble_travel, "_engine", None) is None):
        noble_travel.configure(conn, eng)
    return eng


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    if not row or not row[0]:
        return datetime.date(1066, 9, 15).toordinal()
    val = row[0]
    if hasattr(val, "toordinal"):
        return int(val.toordinal())
    try:
        return datetime.date.fromisoformat(str(val)[:10]).toordinal()
    except Exception:
        return datetime.date(1066, 9, 15).toordinal()


def _time_min(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_time")
    if not row or row[0] is None:
        return 480
    return int(row[0])


def load_state(conn):
    _ensure_schema(conn)
    row = _one(conn, "MATCH (g:GameState) RETURN g.guests_state")
    raw = row[0] if row and row[0] else ""
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                data.setdefault("guests", {})
                return data
        except (TypeError, ValueError):
            pass
    return {"guests": {}}


def save_state(conn, state):
    _ensure_schema(conn)
    out = dict(state or {})
    auth = bool(out.pop("_arrivals_authoritative", False))
    if not auth:
        cur = load_state(conn)
        for k in ("player_visit", "court_arrivals", "arrivals_cursor_day"):
            if k in cur:
                out[k] = cur[k]
    conn.execute(
        "MATCH (g:GameState) SET g.guests_state = $s",
        {"s": json.dumps(out, separators=(",", ":"), sort_keys=True)},
    )


def _mission_id(event_id, cid):
    return f"guest_{event_id}_{cid}"


def _char_name(conn, cid):
    if not cid:
        return "a guest"
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN c.name ORDER BY c.id LIMIT 1",
        {"id": cid},
    )
    return (row[0] if row and row[0] else None) or cid


def _is_dead_or_missing(conn, cid):
    if not cid:
        return True
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN coalesce(c.is_dead, false) ORDER BY c.id LIMIT 1",
        {"id": cid},
    )
    if not row:
        return True
    return bool(row[0])


def _fort_of_char(conn, cid):
    """Resolve the home/current Fortification id for `cid`."""
    if not cid or conn is None:
        return None
    try:
        from db.household_generator import _fort_around
        fort = _fort_around(conn, cid)
        if fort:
            return fort
    except Exception:
        pass
    try:
        from db import knights
        fort = knights.seat_fort_of(conn, cid)
        if fort:
            return fort
    except Exception:
        pass
    for edge in ("SLEEPS_AT", "LOCATED_IN"):
        row = _one(
            conn,
            f"MATCH (:Character {{id: $id}})-[:{edge}]->(l:LocationNode) "
            "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
            {"id": cid},
        )
        if row and row[0]:
            try:
                from db import knights
                fort = knights.fort_of_node(conn, row[0])
                if fort:
                    return fort
            except Exception:
                pass
            if row[1] == "County":
                frow = _one(
                    conn,
                    "MATCH (:LocationNode {id: $cid})-[:CONTAINS]->(f:LocationNode) "
                    "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                    {"cid": row[0]},
                )
                if frow and frow[0]:
                    return frow[0]
    try:
        from db import post_engine, knights
        pl = post_engine.place_of_char(conn, cid)
        if pl:
            fort = knights.fort_of_node(conn, pl)
            if fort:
                return fort
    except Exception:
        pass
    return None


def _normalize_fort(conn, fort_or_loc_id):
    if not fort_or_loc_id:
        return None
    try:
        from db import knights
        return knights.fort_of_node(conn, fort_or_loc_id) or fort_or_loc_id
    except Exception:
        return fort_or_loc_id


def _event_fort(conn, host_id, event_id):
    if event_id:
        try:
            row = _one(
                conn,
                "MATCH (e:EventNode {id: $eid}) RETURN e.fort_id ORDER BY e.id LIMIT 1",
                {"eid": str(event_id)},
            )
            if row and row[0]:
                return _normalize_fort(conn, row[0])
        except Exception:
            pass
    return _fort_of_char(conn, host_id)


def _is_captive(conn, cid):
    if not cid:
        return False
    try:
        from db import dungeon
        if dungeon.edge_of(conn, cid) is not None:
            return True
    except Exception:
        pass
    try:
        row = _one(
            conn,
            "MATCH (:Character {id: $id})-[r:PRISONER_OF]->() "
            "RETURN r.since_day ORDER BY r.since_day LIMIT 1",
            {"id": cid},
        )
        if row is not None:
            return True
    except Exception:
        pass
    return False


def _in_field(conn, cid):
    if not cid:
        return False
    try:
        from db import war_engine
        if cid in war_engine.away_cids(conn):
            return True
    except Exception:
        pass
    try:
        row = _one(
            conn,
            "MATCH (h:HostNode {commander_cid: $id}) "
            "WHERE h.state <> 'disbanded' RETURN h.id ORDER BY h.id LIMIT 1",
            {"id": cid},
        )
        if row is not None:
            return True
    except Exception:
        pass
    return False


def _home_fort_of_char(conn, cid):
    """Resolve the permanent home Fortification id for `cid` (unaffected by a
    temporary guest visit at another hall)."""
    if not cid or conn is None:
        return None
    try:
        from db import knights
        fort = knights.seat_fort_of(conn, cid)
        if fort:
            return fort
    except Exception:
        pass
    try:
        from db import noble_travel
        if getattr(noble_travel, "_conn", None) is not None:
            for v in noble_travel._load_visits():
                if v.get("leader") == cid and v.get("home"):
                    return v["home"]
    except Exception:
        pass
    try:
        st = load_state(conn)
        for g in (st.get("guests") or {}).values():
            if g.get("cid") == cid and g.get("home_fort") and g.get("status") in (
                "invited", "accepted", "riding", "arrived"
            ):
                return g["home_fort"]
    except Exception:
        pass
    return _fort_of_char(conn, cid)


def _allegiance_cids(conn, cid):
    """`cid` plus any liege / employer / fort ruler whose realm banners speak
    for an unlanded knight, courtier, or kin member."""
    out = []
    seen = set()

    def _add(x):
        if x and x not in seen:
            seen.add(x)
            out.append(x)

    _add(cid)
    try:
        from db import lieges
        _add(lieges.liege_of(conn, cid))
        _add(lieges.ruler_of_subject(conn, cid))
    except Exception:
        pass
    fort = _home_fort_of_char(conn, cid)
    if fort:
        try:
            for (rcid,) in _rows(
                conn,
                "MATCH (cnt:LocationNode)-[:CONTAINS]->(:LocationNode {id: $fid}), "
                "(t:TitleNode)-[:CAPITAL_LOCATION]->(cnt), "
                "(r:Character)-[:HOLDS_TITLE]->(t) "
                "WHERE coalesce(r.is_dead, false) = false "
                "RETURN r.id ORDER BY r.id",
                {"fid": fort},
            ):
                _add(rcid)
        except Exception:
            pass
    return out


def _at_war_with(conn, host_id, guest_cid):
    """True when `host_id` (or his liege/realm) and `guest_cid` (or his
    liege/realm) stand on opposing sides of an active war."""
    if not host_id or not guest_cid or host_id == guest_cid:
        return False
    try:
        from db import war_engine
        wars = war_engine.active_wars(conn)
        if not wars:
            return False
        ctx = war_engine.WarContext(conn, _today_ord(conn))
        host_cids = _allegiance_cids(conn, host_id)
        guest_cids = _allegiance_cids(conn, guest_cid)
        for w in wars:
            atk_tops = war_engine.side_tops(w, "attacker")
            def_tops = war_engine.side_tops(w, "defender")
            h_atk = any(ctx.char_in_realm(hc, t) for hc in host_cids for t in atk_tops)
            h_def = any(ctx.char_in_realm(hc, t) for hc in host_cids for t in def_tops)
            g_atk = any(ctx.char_in_realm(gc, t) for gc in guest_cids for t in atk_tops)
            g_def = any(ctx.char_in_realm(gc, t) for gc in guest_cids for t in def_tops)
            if (h_atk and g_def) or (h_def and g_atk):
                return True
    except Exception as exc:
        print(f"[guests] war check skipped: {exc}")
    return False


_TIER_RANK = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
_SEVERE_ILL_TRAITS = {
    "bedridden",
    "dying",
    "gravely wounded",
    "severely wounded",
    "incapacitated",
    "infirm",
    "maimed",
}
_REASON_PHRASES = {
    "dead": "he is no longer among the living",
    "captive": "he is held in captivity",
    "in_field": "he rides with a war host in the field",
    "at_war": "open war stands between your houses",
    "too_far": "the road is too long for the notice given",
    "ill_health": "sickness or wounds keep him to his chamber",
    "extreme_age": "his years forbid so long a ride",
    "low_regard": "coldness toward your house",
    "rank_gap": "affairs of his high seat keep him at court",
    "event_over": "the appointed day has already passed",
}


def _reason_phrase(why):
    return _REASON_PHRASES.get(str(why or ""), str(why or "he cannot come"))


def _tier_rank_of(conn, cid):
    if not cid or conn is None:
        return 0
    best = 0
    try:
        for (tier,) in _rows(
            conn,
            "MATCH (:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.tier ORDER BY t.id",
            {"id": cid},
        ):
            r = _TIER_RANK.get(str(tier or ""), 0)
            if r > best:
                best = r
    except Exception:
        pass
    return best


def _opinion_of(conn, from_cid, to_cid):
    if not from_cid or not to_cid or conn is None:
        return 0
    try:
        row = _one(
            conn,
            "MATCH (:Character {id: $a})-[r:OPINION_OF]->(:Character {id: $b}) "
            "RETURN r.score ORDER BY r.score LIMIT 1",
            {"a": from_cid, "b": to_cid},
        )
        if row and row[0] is not None:
            return int(row[0])
    except Exception:
        pass
    return 0


def _char_health_and_age(conn, cid):
    """Return `(ill: bool, extreme_age: bool)` for `cid`."""
    if not cid or conn is None:
        return False, False
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $id}) "
            "RETURN c.health, c.dob, c.physical_traits, c.visible_traits "
            "ORDER BY c.id LIMIT 1",
            {"id": cid},
        )
    except Exception:
        return False, False
    if not row:
        return False, False
    health, dob, p_traits, v_traits = row[0], row[1], row[2] or [], row[3] or []
    if health is not None and int(health) <= 25:
        return True, False
    for tr in list(p_traits) + list(v_traits):
        if str(tr or "").strip().lower() in _SEVERE_ILL_TRAITS:
            return True, False
    if dob is not None:
        try:
            today_d = datetime.date.fromordinal(_today_ord(conn))
            if not hasattr(dob, "year"):
                dob = datetime.date.fromisoformat(str(dob)[:10])
            age = today_d.year - dob.year - (
                (today_d.month, today_d.day) < (dob.month, dob.day)
            )
            if age < 12 or age >= 75:
                return False, True
        except Exception:
            pass
    return False, False


def _rules_verdict(conn, host_id, guest_cid, on_arrival=True):
    """Return `(accepted: bool, reason: str)` for `guest_cid` invited by
    `host_id` under Edge Guard 4 and the arrival rules factors (regard,
    health/wounds, extreme age, and rank gap)."""
    if _is_dead_or_missing(conn, guest_cid):
        return False, "dead"
    if _is_captive(conn, guest_cid):
        return False, "captive"
    if _in_field(conn, guest_cid):
        return False, "in_field"
    if _at_war_with(conn, host_id, guest_cid):
        return False, "at_war"
    if not on_arrival:
        return True, ""
    ill, extreme_age = _char_health_and_age(conn, guest_cid)
    if ill:
        return False, "ill_health"
    if extreme_age:
        return False, "extreme_age"
    opinion = _opinion_of(conn, guest_cid, host_id)
    if opinion < -15:
        return False, "low_regard"
    host_rank = _tier_rank_of(conn, host_id)
    guest_rank = _tier_rank_of(conn, guest_cid)
    rank_gap = max(0, guest_rank - host_rank)
    if rank_gap >= 2 and opinion < 10:
        return False, "rank_gap"
    if rank_gap == 1 and opinion < 0:
        return False, "rank_gap"
    return True, ""


def _event_is_terminal(conn, event_id):
    """True when `EventNode {id: event_id}` exists and is already in a terminal
    state (`resolved`, `lapsed`, or `cancelled`)."""
    if conn is None or not event_id:
        return False
    try:
        row = _one(
            conn,
            "MATCH (e:EventNode {id: $id}) RETURN e.state ORDER BY e.id LIMIT 1",
            {"id": str(event_id)},
        )
        if row and str(row[0] or "") in ("resolved", "lapsed", "cancelled"):
            return True
    except Exception:
        pass
    return False


def _record_event_answer(conn, event_id, cid, verdict, word_min=None, reason=""):
    """Update `EventNode.detail['answers'][cid]` and `detail['word_at'][cid]`
    (or clear them when `verdict is None` so overland guests remain unanswered
    until their `'feast_reply'` arrives)."""
    if conn is None or not event_id or not cid:
        return False
    try:
        row = _one(
            conn,
            "MATCH (e:EventNode {id: $id}) RETURN e.detail ORDER BY e.id LIMIT 1",
            {"id": str(event_id)},
        )
    except Exception:
        return False
    if not row:
        return False
    try:
        det = json.loads(row[0] or "{}")
        if not isinstance(det, dict):
            det = {}
    except (TypeError, ValueError):
        det = {}
    answers = det.setdefault("answers", {})
    answered_at = det.setdefault("answered_at", {})
    word_at = det.setdefault("word_at", {})
    if verdict is None:
        answers.pop(cid, None)
        answered_at.pop(cid, None)
        word_at.pop(cid, None)
        if isinstance(det.get("obeys"), list) and cid in det["obeys"]:
            det["obeys"] = [x for x in det["obeys"] if x != cid]
    else:
        w_min = int(
            word_min
            if word_min is not None
            else (_today_ord(conn) * 1440 + _time_min(conn))
        )
        answers[cid] = "yes" if verdict == "yes" else "no"
        answered_at[cid] = w_min
        word_at[cid] = w_min
        if verdict != "yes" and reason:
            det.setdefault("absent", {})[cid] = str(reason)
    try:
        conn.execute(
            "MATCH (e:EventNode {id: $id}) SET e.detail = $d",
            {"id": str(event_id), "d": json.dumps(det)},
        )
    except Exception:
        return False
    try:
        from db import matters as _m
        _m.bump_epoch()
    except Exception:
        pass
    return True


def _player_id(conn):
    row = _one(
        conn,
        "MATCH (p:Character) WHERE 'Player' IN p.roles "
        "AND coalesce(p.is_dead, false) = false RETURN p.id ORDER BY p.id LIMIT 1",
    )
    return str(row[0]) if row and row[0] else ""


def _player_relevant(conn, host_id, cid, host_fort):
    """True only when the player is the host, the guest, or resides in host_fort."""
    pid = _player_id(conn)
    if not pid:
        return False
    if pid in (str(host_id or ""), str(cid or "")):
        return True
    hf = _normalize_fort(conn, host_fort) if host_fort else ""
    if not hf:
        return False
    for fort in (_fort_of_char(conn, pid), _home_fort_of_char(conn, pid)):
        if fort and _normalize_fort(conn, fort) == hf:
            return True
    return False


def _notify_refusal_or_cancel(conn, g, why, now_abs=None, kind="guest_refused"):
    """Send word via `word.send_word` when an invitation is refused upfront or
    a guest is cancelled mid-ride (only when relevant to the player)."""
    host_id = (g or {}).get("host_id") or ""
    cid = (g or {}).get("cid") or ""
    event_id = (g or {}).get("event_id") or ""
    if not host_id or not cid:
        return
    try:
        from db import word
        host_fort = (
            g.get("host_fort_id")
            or _event_fort(conn, host_id, event_id)
            or _fort_of_char(conn, host_id)
            or ""
        )
        if not _player_relevant(conn, host_id, cid, host_fort):
            return
        fort_name = _place_name(conn, host_fort) if host_fort else "the keep"
        bearer = word.steward_of(conn, host_fort) if host_fort else None
        word.send_word(
            conn,
            facts=[
                f"{word.tok(cid)} will not come to {fort_name} for the dubbing ({_reason_phrase(why)})."
            ],
            subjects=[cid],
            origin_id=host_fort or "",
            scope=word.HOUSEHOLD,
            kind=kind,
            bearer=bearer,
            at_minute=int(now_abs) if now_abs else None,
        )
    except Exception as exc:
        print(f"[guests] word.send_word on {kind} skipped for {cid}: {exc}")


# ---------------------------------------------------------------------------
# Public interface (knights-wave2-v2.md SHARED INTERFACES)
# ---------------------------------------------------------------------------

def road_days(conn, guest_cid, host_fort_id) -> int:
    """Horse itinerary legs via `travel_model.build_itinerary(engine, route,
    'horse', g_time)` from `guest_cid`'s fort to `host_fort_id`."""
    if conn is None or not guest_cid or not host_fort_id:
        return 0
    dest_fort = _normalize_fort(conn, host_fort_id)
    guest_fort = _fort_of_char(conn, guest_cid)
    if not guest_fort or not dest_fort or guest_fort == dest_fort:
        return 0
    eng = _ensure_noble_travel(conn)
    if eng is not None:
        try:
            from db import travel_model
            route = eng.get_route_between(guest_fort, dest_fort, mode="mounted")
            if route and (route.get("total_time_minutes") or 0) > 0:
                itin = travel_model.build_itinerary(
                    eng, route, "horse", travel_model.WAKE_MINUTE
                )
                legs = (itin or {}).get("legs") or []
                if legs:
                    return max(1, len(legs))
                return max(
                    1,
                    int(math.ceil(float(route["total_time_minutes"]) / 480.0)),
                )
        except Exception as exc:
            print(f"[guests] road_days route fallback for {guest_cid}: {exc}")
    try:
        from db import diplomacy
        return max(1, int(diplomacy.courier_days(conn, guest_fort, dest_fort)))
    except Exception:
        return 1


def min_lead_days(conn, host_fort_id, guest_ids) -> int:
    """Lead time required for `schedule_ceremony`: courier there + answer +
    ride (`2 * road_days + 1` for the farthest guest; 0 when no guests)."""
    cids = [c for c in (guest_ids or []) if c]
    if not cids:
        return 0
    farthest = max((road_days(conn, cid, host_fort_id) for cid in cids), default=0)
    return 2 * int(farthest) + 1


def _clear_premature_event_answer(conn, event_id, cid):
    """Ensure an overland guest (`rd > 0`) is not telepathically pre-marked
    `'yes'` in `EventNode.detail['answers']` before `'feast_reply'` arrives."""
    if not event_id or not cid:
        return
    try:
        row = _one(
            conn,
            "MATCH (e:EventNode {id: $id}) RETURN e.detail ORDER BY e.id LIMIT 1",
            {"id": str(event_id)},
        )
        if not row or not row[0]:
            return
        det = json.loads(row[0]) if isinstance(row[0], str) else (row[0] or {})
        if not isinstance(det, dict):
            return
        changed = False
        for key in ("answers", "word_at", "answered_at"):
            sub = det.get(key)
            if isinstance(sub, dict) and cid in sub:
                sub.pop(cid, None)
                changed = True
        obeys = det.get("obeys")
        if isinstance(obeys, dict) and obeys.get(cid):
            obeys[cid] = False
            changed = True
        if changed:
            conn.execute(
                "MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                {"id": str(event_id), "d": json.dumps(det, separators=(",", ":"))},
            )
    except Exception as exc:
        print(f"[guests] _clear_premature_event_answer skipped for {cid}: {exc}")


def invite(conn, host_id, event_id, guest_ids, event_day_ord, today_ord=None) -> list:
    """Dispatch `diplomacy.send(conn, 'feast_invite', ...)` per accepted guest.
    Returns `[{cid, status: 'invited'|'refused', reason}]`."""
    _ensure_noble_travel(conn)
    register_kinds()
    if today_ord is None:
        today_ord = _today_ord(conn)
    today_ord = int(today_ord)
    event_day_ord = int(event_day_ord)
    lead_days = event_day_ord - today_ord
    host_fort_id = _event_fort(conn, host_id, event_id)
    now_abs = today_ord * 1440 + _time_min(conn)

    state = load_state(conn)
    guests_map = state.setdefault("guests", {})
    results = []
    seen = set()

    from db import diplomacy

    for cid in guest_ids or []:
        if not cid or cid in seen:
            continue
        seen.add(cid)
        if cid == host_id:
            results.append({"cid": cid, "status": "refused", "reason": "self"})
            continue

        ok, why = _rules_verdict(conn, host_id, cid, on_arrival=True)
        if not ok:
            mid = _mission_id(event_id, cid)
            g_rec = {
                "mission_id": mid,
                "event_id": str(event_id),
                "host_id": str(host_id),
                "host_fort_id": str(host_fort_id or ""),
                "cid": str(cid),
                "name": _char_name(conn, cid),
                "home_fort": str(_fort_of_char(conn, cid) or ""),
                "road_days": 0,
                "invite_day": today_ord,
                "depart_day": event_day_ord,
                "arrive_target_day": event_day_ord - 1,
                "event_day_ord": event_day_ord,
                "inst_id": "",
                "status": "refused",
                "reason": why,
                "word_sent": True,
            }
            guests_map[mid] = g_rec
            save_state(conn, state)
            _notify_refusal_or_cancel(conn, g_rec, why, now_abs)
            results.append({"cid": cid, "status": "refused", "reason": why})
            continue

        rd = road_days(conn, cid, host_fort_id) if host_fort_id else 0
        # Edge Guard 3: a guest whose ride is longer than the lead time is
        # refused at invite (must be able to depart on or after today_ord and
        # arrive by event_day_ord - 1).
        depart_day = event_day_ord - 1 - rd
        if lead_days < 1 or depart_day < today_ord:
            mid = _mission_id(event_id, cid)
            g_rec = {
                "mission_id": mid,
                "event_id": str(event_id),
                "host_id": str(host_id),
                "host_fort_id": str(host_fort_id or ""),
                "cid": str(cid),
                "name": _char_name(conn, cid),
                "home_fort": str(_fort_of_char(conn, cid) or ""),
                "road_days": int(rd),
                "invite_day": today_ord,
                "depart_day": int(depart_day),
                "arrive_target_day": event_day_ord - 1,
                "event_day_ord": event_day_ord,
                "inst_id": "",
                "status": "refused",
                "reason": "too_far",
                "word_sent": True,
            }
            guests_map[mid] = g_rec
            save_state(conn, state)
            _notify_refusal_or_cancel(conn, g_rec, "too_far", now_abs)
            results.append({"cid": cid, "status": "refused", "reason": "too_far"})
            continue

        home_fort = _home_fort_of_char(conn, cid) or host_fort_id or ""
        g_name = _char_name(conn, cid)
        mid = _mission_id(event_id, cid)
        existing = guests_map.get(mid)
        if existing and existing.get("status") in ("invited", "accepted", "riding", "arrived"):
            if int(existing.get("event_day_ord") or 0) == event_day_ord:
                results.append({"cid": cid, "status": "invited", "reason": ""})
                continue
            if existing.get("inst_id"):
                _void_instrument(conn, existing.get("inst_id"), today_ord, "rescheduled")
        payload = {
            "event_id": str(event_id),
            "mission_id": mid,
            "host_id": str(host_id),
            "host_fort_id": str(host_fort_id or ""),
            "guest_cid": str(cid),
            "event_day_ord": int(event_day_ord),
            "road_days": int(rd),
            "depart_day": int(depart_day),
        }
        # Pre-seed the guest record before diplomacy.send so an immediate
        # arrival hook sees the entry in state.
        guests_map[mid] = {
            "mission_id": mid,
            "event_id": str(event_id),
            "host_id": str(host_id),
            "host_fort_id": str(host_fort_id or ""),
            "cid": str(cid),
            "name": g_name,
            "home_fort": str(home_fort),
            "road_days": int(rd),
            "invite_day": today_ord,
            "depart_day": int(depart_day),
            "arrive_target_day": event_day_ord - 1,
            "event_day_ord": event_day_ord,
            "inst_id": "",
            "status": "accepted" if rd == 0 else "invited",
            "reason": "",
            "word_sent": False,
            "road_built": False,
        }
        save_state(conn, state)

        if rd > 0 and depart_day > today_ord:
            _clear_premature_event_answer(conn, event_id, cid)

        inst = diplomacy.send(
            conn,
            "feast_invite",
            host_id,
            cid,
            payload,
            today_ord,
            immediate=(rd == 0 or depart_day == today_ord),
            to_kind="place" if home_fort else "soul",
            to_ident=home_fort if home_fort else cid,
        )
        inst_id = (inst or {}).get("id") or ""
        # Ensure courier arrival never lags behind the guest's departure day
        # when a caller schedules at `min_lead_days`.
        if inst_id and rd > 0 and depart_day > today_ord:
            target_arrive = min(
                int(inst.get("arrive_day") or (today_ord + rd)),
                today_ord + max(1, int(rd)),
                int(depart_day),
            )
            target_arrive = max(today_ord + 1, target_arrive)
            if target_arrive != int(inst.get("arrive_day") or 0):
                def _set_arrive(inst_dict, _st):
                    inst_dict["arrive_day"] = target_arrive
                    return True
                diplomacy.edit_instrument(conn, inst_id, _set_arrive)
                inst["arrive_day"] = target_arrive
        try:
            if (inst or {}).get("letters"):
                diplomacy.after_commit(conn, inst["letters"])
        except Exception as exc:
            print(f"[guests] feast_invite letter commit skipped: {exc}")

        state = load_state(conn)
        guests_map = state.setdefault("guests", {})
        if mid in guests_map:
            guests_map[mid]["inst_id"] = inst_id
        save_state(conn, state)
        results.append({"cid": cid, "status": "invited", "reason": ""})

    return results


def _void_instrument(conn, inst_id, today_ord, why):
    if not inst_id:
        return
    try:
        from db import diplomacy
        st = diplomacy.load_state(conn)
        inst = (st.get("instruments") or {}).get(inst_id)
        if inst and inst.get("state") in ("riding", "arrived"):
            inst["state"] = "void"
            inst["void_why"] = str(why or "cancelled")
            inst["answered_day"] = int(today_ord)
            if inst_id in (st.get("pending") or []):
                st["pending"].remove(inst_id)
            diplomacy.save_state(conn, st)
    except Exception as exc:
        print(f"[guests] void instrument {inst_id} skipped: {exc}")


def _settle_due_feast_invites(conn, today_ord):
    """If `guests.tick` is called before `diplomacy.daily_step` on `today_ord`
    (e.g. in an offline probe), settle any `'feast_invite'` or `'feast_reply'`
    instrument whose `arrive_day <= today_ord` without advancing diplomacy's
    global cursor."""
    try:
        from db import diplomacy
        st = diplomacy.load_state(conn)
        all_descs = []
        changed = False
        for _pass in range(2):
            for r_inst in (st.get("instruments") or {}).values():
                if r_inst.get("kind") == "feast_reply" and r_inst.get("state") == "riding":
                    pl = r_inst.get("payload") or {}
                    ev_d = int(pl.get("event_day_ord") or 0)
                    s_d = int(r_inst.get("sent_day") or today_ord)
                    if ev_d > 0 and int(r_inst.get("arrive_day") or 0) > max(s_d + 1, ev_d - 1):
                        r_inst["arrive_day"] = max(s_d + 1, ev_d - 1)
                        changed = True
            due = [
                inst for inst in (st.get("instruments") or {}).values()
                if inst.get("kind") in ("feast_invite", "feast_reply")
                and inst.get("state") == "riding"
                and int(inst.get("arrive_day") or 0) <= int(today_ord)
            ]
            if not due:
                break
            changed = True
            for inst in sorted(due, key=lambda i: (int(i.get("arrive_day") or 0), i["id"])):
                all_descs.extend(
                    diplomacy._arrive(conn, st, inst, int(inst.get("arrive_day") or today_ord))
                )
        if changed:
            diplomacy.save_state(conn, st)
        if all_descs:
            diplomacy.after_commit(conn, all_descs)
    except Exception as exc:
        print(f"[guests] settle due feast_invites skipped: {exc}")


def manor_guest_room(conn, manor_id, exclude=""):
    """The guest chamber of a bought MANOR (petitions.grant_manor, scarcity v2.19): a Structure in a
    county, NOT in a fortification, so the fort walks above (Fortification -> Structure -> Room) never
    find it. Its free guest-chamber Room (nobody but `exclude` sleeps there), else its hall, else
    None. Reads only."""
    if conn is None or not manor_id:
        return None
    rooms = []
    for rid, blob in _rows(
        conn,
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(rm:LocationNode) "
        "WHERE s.type = 'Structure' AND rm.type = 'Room' RETURN rm.id, rm.blob ORDER BY rm.id",
        {"s": manor_id},
    ):
        try:
            role = (json.loads(blob) or {}).get("room_role")
        except (TypeError, ValueError):
            role = None
        rooms.append((rid, role))
    for rid, role in rooms:
        if role != "guest_chamber":
            continue
        if not _one(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) "
                          "WHERE coalesce(c.is_dead, false) = false AND c.id <> $x "
                          "RETURN c.id ORDER BY c.id", {"r": rid, "x": exclude or ""}):
            return rid
    return next((rid for rid, role in rooms if role == "great_hall"), None)


def _guest_keep_room(conn, cid, fort_id):
    """Pick the room inside `fort_id`'s keep where an arrived guest should stand
    in `character_locations` so the schedule pass walks him through the hall."""
    # A bought manor is no fort: its own guest chamber (scarcity v2.19).
    _mrow = _one(conn, "MATCH (s:LocationNode {id: $s}) WHERE s.type = 'Structure' RETURN s.blob",
                 {"s": fort_id})
    if _mrow and '"manor": true' in str(_mrow[0] or ""):
        _mr = manor_guest_room(conn, fort_id, exclude=cid)
        if _mr:
            return _mr
    # Prefer the guest's assigned bed room if it lies inside `fort_id`, or the
    # keep's great hall, or any room of the keep, or the keep structure itself.
    row = _one(
        conn,
        "MATCH (:Character {id: $cid})-[:SLEEPS_AT]->(rm:LocationNode)"
        "<-[:CONTAINS]-(s:LocationNode)<-[:CONTAINS]-(:LocationNode {id: $fid}) "
        "WHERE rm.type = 'Room' RETURN rm.id ORDER BY rm.id LIMIT 1",
        {"cid": cid, "fid": fort_id},
    )
    if row and row[0]:
        return row[0]
    for r_id, blob in _rows(
        conn,
        "MATCH (:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) "
        "WHERE s.type = 'Structure' AND rm.type = 'Room' "
        "RETURN rm.id, rm.blob ORDER BY rm.id",
        {"fid": fort_id},
    ):
        try:
            role = (json.loads(blob) or {}).get("room_role")
        except (TypeError, ValueError):
            role = None
        if role in ("great_hall", "guest_chamber", "entrance_hall"):
            return r_id
    row = _one(
        conn,
        "MATCH (:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) "
        "WHERE s.type = 'Structure' AND rm.type = 'Room' "
        "RETURN rm.id ORDER BY rm.id LIMIT 1",
        {"fid": fort_id},
    )
    if row and row[0]:
        return row[0]
    from db import noble_travel
    return noble_travel._keep_structure(fort_id) or fort_id


def _place_in_character_locations(conn, cid, fort_id):
    """Place `cid` in `tick_engine._get_locations()` (`character_locations`) at
    a room inside `fort_id`'s keep so the castle schedule pass walks him."""
    target_room = _guest_keep_room(conn, cid, fort_id)
    if not target_room:
        return None
    try:
        import tick_engine
        locs = tick_engine._get_locations()
        locs[cid] = target_room
    except Exception as exc:
        print(f"[guests] character_locations placement skipped for {cid}: {exc}")
    try:
        import move_engine
        if getattr(move_engine, "_conn", None) is not None:
            move_engine.set_npc_live(cid, target_room)
    except Exception:
        pass
    return target_room


def _remove_from_character_locations(cid):
    """Pop `cid` from `tick_engine._get_locations()` when a guest departs,
    is cancelled, or completes his stay so he does not linger as a ghost in
    the host's hall."""
    if not cid:
        return
    try:
        import tick_engine
        locs = tick_engine._get_locations()
        if isinstance(locs, dict):
            locs.pop(cid, None)
    except Exception:
        pass


def _notify_arrival(conn, g, now_abs):
    """Notify the host lord via arrivals.on_visitor_arrival (fallback word.send_word)."""
    host_id = g.get("host_id") or ""
    cid = g.get("cid") or ""
    event_id = str(g.get("event_id") or "")
    reason = str(g.get("reason") or "")
    if reason == "hedge_knight" or event_id.startswith("knight_offer:"):
        return
    if not host_id or not cid:
        return
    host_fort = (
        g.get("host_fort_id")
        or _event_fort(conn, host_id, event_id)
        or _fort_of_char(conn, host_id)
        or ""
    )
    if host_fort:
        try:
            from db import arrivals, drama_engine
            ts = int(now_abs) if now_abs else int(drama_engine.now_abs(conn) or 0)
            arrivals.on_visitor_arrival(conn, cid, host_fort, ts, kind="guest")
            return
        except Exception as exc:
            print(f"[guests] arrivals.on_visitor_arrival fallback for {cid}: {exc}")
    try:
        from db import word
        bearer = word.steward_of(conn, host_fort) if host_fort else None
        word.send_word(
            conn,
            facts=[f"{word.tok(cid)} has ridden in through the gate and taken chambers in the keep."],
            subjects=[cid],
            origin_id=host_fort or "",
            scope=word.HOUSEHOLD,
            kind="guest_arrived",
            bearer=bearer,
            at_minute=int(now_abs) if now_abs else None,
        )
    except Exception as exc:
        print(f"[guests] word.send_word on arrival skipped for {cid}: {exc}")


def tick(conn, abs_minute=None):
    """Advance guest invitations, road departures, mid-ride war checks, and
    arrivals."""
    if conn is None:
        return
    _ensure_noble_travel(conn)
    register_kinds()
    if abs_minute is not None and int(abs_minute) > 0:
        now_abs = int(abs_minute)
        today_ord = now_abs // 1440
    else:
        today_ord = _today_ord(conn)
        now_abs = today_ord * 1440 + _time_min(conn)

    # Settle any feast_invite / feast_reply instruments due by today_ord.
    _settle_due_feast_invites(conn, today_ord)

    from db import noble_travel

    state = load_state(conn)
    guests_map = state.get("guests") or {}
    if not guests_map:
        return
    dirty = False

    for mid in sorted(guests_map):
        g = guests_map[mid]
        status = g.get("status") or ""
        cid = g.get("cid") or ""
        host_id = g.get("host_id") or ""
        host_fort_id = g.get("host_fort_id") or ""
        home_fort = g.get("home_fort") or ""

        # If a closed, cancelled, or refused guest is riding home and enough
        # days have elapsed in a day-stepping probe where _advance_journeys
        # didn't run, complete the return arrival so their bed is restored.
        if status in ("closed", "cancelled", "refused"):
            err = noble_travel.errand_of(mid)
            j = err.get("journey")
            if j is not None and str(j.get("kind")) == "npc_return":
                closed_day = int(g.get("closed_day") or today_ord)
                ret_days = max(1, int(g.get("return_days") or 1))
                if today_ord >= closed_day + ret_days:
                    noble_travel.on_return_arrival(conn, j, [])
                    noble_travel._drop_journey(mid)
                    _remove_from_character_locations(cid)
            continue

        if status not in ("invited", "accepted", "riding", "arrived"):
            continue

        # Auto-close guests once their ceremony day has passed (+1 day grace)
        # or if the ceremony EventNode reached a terminal state without calling
        # guests.close().
        ev_day = int(g.get("event_day_ord") or 0)
        if (ev_day > 0 and today_ord > ev_day + 1) or _event_is_terminal(conn, g.get("event_id")):
            _void_instrument(conn, g.get("inst_id"), today_ord, "event_over")
            if _is_dead_or_missing(conn, cid) or _is_captive(conn, cid):
                noble_travel.drop_errand(mid)
                ret_days = 0
            else:
                ret_days = noble_travel.end_errand(mid, today_ord)
            if not home_fort or home_fort != host_fort_id:
                _remove_from_character_locations(cid)
            g["status"] = "closed"
            g["closed_day"] = today_ord
            g["close_why"] = "event_over"
            g["return_days"] = int(ret_days or 0)
            dirty = True
            continue

        # Edge Guard 4: check dead, captive, commander in field, or newly
        # declared war between guest (or guest's liege/realm) and host.
        ok, why = _rules_verdict(conn, host_id, cid, on_arrival=False)
        if not ok:
            _void_instrument(conn, g.get("inst_id"), today_ord, why)
            if why in ("dead", "captive"):
                noble_travel.drop_errand(mid)
            else:
                ret = noble_travel.end_errand(mid, today_ord)
                g["return_days"] = int(ret or 0)
            if not home_fort or home_fort != host_fort_id:
                _remove_from_character_locations(cid)
            g["status"] = "cancelled"
            g["reason"] = why
            g["closed_day"] = today_ord
            if not g.get("cancel_word_sent"):
                g["cancel_word_sent"] = True
                _notify_refusal_or_cancel(conn, g, why, now_abs)
            dirty = True
            continue

        depart_day = int(g.get("depart_day") or today_ord)
        rd = int(g.get("road_days") or 0)

        # Start the errand on `event_day - 1 - road_days` (never a week early),
        # and only once the guest has accepted the invitation.
        if status == "accepted" and today_ord >= depart_day:
            if not home_fort or home_fort == host_fort_id:
                # Same-fort resident is already home — do not open a visitor
                # bed or send a "ridden in through the gate" message.
                g["status"] = "arrived"
                g["departed_day"] = today_ord
                g["arrived_day"] = today_ord
                g["road_built"] = False
                g["word_sent"] = True
                _place_in_character_locations(conn, cid, host_fort_id)
                dirty = True
                continue
            if rd <= 0:
                noble_travel.open_errand_stay(
                    cid,
                    g.get("name") or _char_name(conn, cid),
                    home_fort or host_fort_id,
                    host_fort_id,
                    mid,
                    today_ord,
                    host_cid=host_id,
                )
                g["status"] = "arrived"
                g["departed_day"] = today_ord
                g["arrived_day"] = today_ord
                g["road_built"] = False
                _place_in_character_locations(conn, cid, host_fort_id)
                if not g.get("word_sent"):
                    g["word_sent"] = True
                    _notify_arrival(conn, g, now_abs)
                dirty = True
                continue
            built_days = noble_travel.start_errand(
                cid,
                g.get("name") or _char_name(conn, cid),
                home_fort,
                host_fort_id,
                mid,
                host_cid=host_id,
            )
            g["departed_day"] = today_ord
            if built_days is None:
                # Road-less fallback: open residency on arrival day.
                g["road_built"] = False
                g["status"] = "riding"
            else:
                g["road_built"] = True
                g["status"] = "riding"
            status = g["status"]
            dirty = True

        if status == "riding":
            err = noble_travel.errand_of(mid)
            visit = err.get("visit")
            journey = err.get("journey")
            departed_day = int(g.get("departed_day") or depart_day)
            due_arrive_day = min(
                int(g.get("arrive_target_day") or (departed_day + max(1, rd))),
                departed_day + max(1, rd),
            )
            if visit is None and today_ord >= due_arrive_day:
                if journey is not None and str(journey.get("kind")) == "npc_visit":
                    noble_travel.on_arrival(conn, journey, [], today_ord)
                    noble_travel._drop_journey(mid)
                else:
                    noble_travel.open_errand_stay(
                        cid,
                        g.get("name") or _char_name(conn, cid),
                        home_fort or host_fort_id,
                        host_fort_id,
                        mid,
                        today_ord,
                        host_cid=host_id,
                    )
                err = noble_travel.errand_of(mid)
                visit = err.get("visit")
            if visit is not None:
                g["status"] = "arrived"
                g["arrived_day"] = today_ord
                _place_in_character_locations(conn, cid, host_fort_id)
                if not g.get("word_sent"):
                    g["word_sent"] = True
                    _notify_arrival(conn, g, now_abs)
                dirty = True

        elif status == "arrived":
            # Ensure arrived guest stays placed in character_locations if the
            # map was reset or reloaded.
            try:
                import tick_engine
                locs = tick_engine._get_locations()
                if cid not in locs or locs.get(cid) == host_fort_id:
                    _place_in_character_locations(conn, cid, host_fort_id)
            except Exception:
                pass
            if not g.get("word_sent") and home_fort and home_fort != host_fort_id:
                g["word_sent"] = True
                _notify_arrival(conn, g, now_abs)
                dirty = True

    if dirty:
        save_state(conn, state)


def close(conn, event_id, today_ord=None, why=""):
    """Call `noble_travel.end_errand` for every guest of `event_id` still on the
    road or lodged (Edge Guard 3)."""
    if conn is None or not event_id:
        return []
    _ensure_noble_travel(conn)
    if today_ord is None:
        today_ord = _today_ord(conn)
    today_ord = int(today_ord)

    from db import noble_travel

    state = load_state(conn)
    guests_map = state.get("guests") or {}
    closed_cids = []
    dirty = False
    event_id_s = str(event_id)

    for mid in sorted(guests_map):
        g = guests_map[mid]
        if str(g.get("event_id") or "") != event_id_s:
            continue
        cid = g.get("cid") or ""
        home_fort = g.get("home_fort") or ""
        host_fort_id = g.get("host_fort_id") or ""
        _void_instrument(conn, g.get("inst_id"), today_ord, why or "event_closed")
        if g.get("status") in ("refused", "cancelled", "closed"):
            continue
        if _is_dead_or_missing(conn, cid) or _is_captive(conn, cid):
            try:
                from db import arrivals as _arr_cl
                _arr_cl.on_visitor_departure(conn, cid, host_fort_id, today_ord, why=why or "dead")
            except Exception as _ax:
                print(f"[guests] on_visitor_departure skipped for {cid}: {_ax}")
            noble_travel.drop_errand(mid)
            ret_days = 0
        else:
            try:
                from db import arrivals as _arr_cl
                _arr_cl.on_visitor_departure(conn, cid, host_fort_id, today_ord, why=why)
            except Exception as _ax:
                print(f"[guests] on_visitor_departure skipped for {cid}: {_ax}")
            ret_days = noble_travel.end_errand(mid, today_ord)
        if not home_fort or home_fort != host_fort_id:
            _remove_from_character_locations(cid)
        g["status"] = "closed"
        g["closed_day"] = today_ord
        g["close_why"] = str(why or "")
        g["return_days"] = int(ret_days or 0)
        closed_cids.append(cid)
        dirty = True

    # Also catch any orphan errand prefixed `guest_<event_id>_` not in guests_map.
    prefix = f"guest_<event_id>_" if not event_id_s else f"guest_{event_id_s}_"
    for v in list(noble_travel._load_visits()):
        vmid = str(v.get("mission_id") or "")
        if vmid.startswith(prefix) and vmid not in guests_map:
            try:
                from db import arrivals as _arr_cl
                _arr_cl.on_visitor_departure(conn, v.get("leader"), v.get("dest"), today_ord, why=why)
            except Exception as _ax:
                print(f"[guests] orphan on_visitor_departure skipped for {vmid}: {_ax}")
            noble_travel.end_errand(vmid, today_ord)
            if v.get("leader"):
                _remove_from_character_locations(v["leader"])
                closed_cids.append(v["leader"])

    if dirty:
        save_state(conn, state)
    return closed_cids


def lodge(conn, fort_id, cid, reason="ceremony", until_day=0, ref_id=""):
    """Immediately open a guest stay for `cid` at `fort_id` under `ref_id`
    (e.g. a hedge knight at the gate or an immediate ceremony guest)."""
    if conn is None or not fort_id or not cid:
        return None
    _ensure_noble_travel(conn)
    today_ord = _today_ord(conn)
    host_fort_id = _normalize_fort(conn, fort_id)
    event_id = str(ref_id or f"{reason}:{cid}")
    mid = _mission_id(event_id, cid)
    home_fort = _home_fort_of_char(conn, cid) or host_fort_id
    g_name = _char_name(conn, cid)

    from db import noble_travel
    noble_travel.open_errand_stay(
        cid, g_name, home_fort, host_fort_id, mid, today_ord, host_cid=""
    )
    _place_in_character_locations(conn, cid, host_fort_id)

    state = load_state(conn)
    guests_map = state.setdefault("guests", {})
    guests_map[mid] = {
        "mission_id": mid,
        "event_id": event_id,
        "host_id": "",
        "host_fort_id": str(host_fort_id),
        "cid": str(cid),
        "name": g_name,
        "home_fort": str(home_fort),
        "road_days": 0,
        "invite_day": today_ord,
        "depart_day": today_ord,
        "arrive_target_day": today_ord,
        "event_day_ord": int(until_day or (today_ord + 3)),
        "inst_id": "",
        "status": "arrived",
        "reason": str(reason or ""),
        "word_sent": True,
        "road_built": False,
    }
    save_state(conn, state)
    if (
        str(reason or "") != "hedge_knight"
        and not event_id.startswith("knight_offer:")
        and str(home_fort) != str(host_fort_id)
    ):
        try:
            from db import arrivals as _arr_lg, drama_engine as _de_lg
            _ts_lg = int(_de_lg.now_abs(conn) or (today_ord * 1440 + 600))
            _arr_lg.on_visitor_arrival(conn, str(cid), str(host_fort_id), _ts_lg, kind="guest")
        except Exception as _lx:
            print(f"[guests] arrivals.on_visitor_arrival on lodge skipped for {cid}: {_lx}")
    return mid


def lodged_at(conn, fort_id) -> set:
    """Return the set of guest character IDs currently in a guest visit at
    `fort_id`."""
    out = set()
    if conn is None or not fort_id:
        return out
    _ensure_noble_travel(conn)
    target_fort = _normalize_fort(conn, fort_id)
    from db import noble_travel

    for v in noble_travel._load_visits():
        dest = _normalize_fort(conn, v.get("dest"))
        leader = v.get("leader")
        if leader and dest == target_fort and not _is_dead_or_missing(conn, leader):
            out.add(leader)

    state = load_state(conn)
    for g in (state.get("guests") or {}).values():
        if g.get("status") != "arrived":
            continue
        g_fort = _normalize_fort(conn, g.get("host_fort_id"))
        cid = g.get("cid")
        if cid and g_fort == target_fort and not _is_dead_or_missing(conn, cid):
            err = noble_travel.errand_of(g.get("mission_id") or "")
            if err.get("visit") is not None or g.get("home_fort") == g.get("host_fort_id"):
                out.add(cid)
    return out


# ---------------------------------------------------------------------------
# Diplomacy instrument registration (`feast_invite`, `feast_reply`)
# ---------------------------------------------------------------------------

def _feast_invite_arrive(conn, inst, day):
    """Rules verdict when a `'feast_invite'` courier reaches the guest.
    Spawns a `'feast_reply'` instrument back to the host for overland guests,
    or updates `EventNode.detail` immediately for same-fort guests."""
    payload = inst.get("payload") or {}
    event_id = str(payload.get("event_id") or "")
    mid = payload.get("mission_id") or _mission_id(
        event_id, inst.get("to_cid") or ""
    )
    host_id = payload.get("host_id") or inst.get("from_cid") or ""
    host_fort_id = payload.get("host_fort_id") or ""
    guest_cid = payload.get("guest_cid") or inst.get("to_cid") or ""
    event_day_ord = int(payload.get("event_day_ord") or 0)
    rd = int(payload.get("road_days") or 0)

    state = load_state(conn)
    guests_map = state.setdefault("guests", {})
    g = guests_map.get(mid)

    if event_day_ord and int(day) >= event_day_ord:
        inst["state"] = "void"
        inst["void_why"] = "event_over"
        inst["answered_day"] = int(day)
        if g and g.get("status") in ("invited", "accepted"):
            g["status"] = "cancelled"
            g["reason"] = "event_over"
            save_state(conn, state)
        return []

    if g and g.get("status") in ("cancelled", "closed", "refused"):
        inst["state"] = "void"
        inst["void_why"] = g.get("reason") or "cancelled"
        inst["answered_day"] = int(day)
        return []

    ok, why = _rules_verdict(conn, host_id, guest_cid, on_arrival=True)
    inst["state"] = "answered"
    inst["answer"] = "accept" if ok else "refuse"
    inst["answered_day"] = int(day)

    if g is not None:
        if ok:
            if g.get("status") == "invited":
                g["status"] = "accepted"
                g["reason"] = ""
        else:
            from db import noble_travel
            noble_travel.end_errand(mid, int(day))
            _remove_from_character_locations(guest_cid)
            g["status"] = "refused"
            g["reason"] = why
        g["answered_day"] = int(day)
        save_state(conn, state)

    verdict = "yes" if ok else "no"
    home_fort = (g or {}).get("home_fort") or _home_fort_of_char(conn, guest_cid) or ""
    if rd <= 0 or (home_fort and home_fort == host_fort_id):
        now_abs = int(day) * 1440 + _time_min(conn)
        _record_event_answer(conn, event_id, guest_cid, verdict, now_abs)
        if not ok and g is not None and not g.get("cancel_word_sent"):
            g["cancel_word_sent"] = True
            save_state(conn, state)
            _notify_refusal_or_cancel(conn, g, why, now_abs)
        return []

    reply_payload = {
        "event_id": event_id,
        "mission_id": mid,
        "host_id": str(host_id),
        "host_fort_id": str(host_fort_id),
        "guest_cid": str(guest_cid),
        "event_day_ord": event_day_ord,
        "verdict": verdict,
        "reason": "" if ok else str(why or "refused"),
    }
    return [
        {
            "spawn": {
                "kind": "feast_reply",
                "from_cid": guest_cid,
                "to_cid": host_id,
                "payload": reply_payload,
                "reply_of": inst.get("id") or "",
                "to_kind": "place" if host_fort_id else "soul",
                "to_ident": host_fort_id if host_fort_id else host_id,
            }
        }
    ]


def _feast_reply_arrive(conn, inst, day):
    """When the guest's `'feast_reply'` courier reaches the host's seat, record
    `detail['answers'][guest_cid]` and `detail['word_at'][guest_cid]` on the
    ceremony `EventNode` (`diplomacy._arrive` delivers the reply letter to the
    player's inbox)."""
    payload = inst.get("payload") or {}
    event_id = str(payload.get("event_id") or "")
    guest_cid = str(payload.get("guest_cid") or inst.get("from_cid") or "")
    verdict = str(payload.get("verdict") or "yes")
    now_abs = int(day) * 1440 + _time_min(conn)
    if event_id and guest_cid:
        _record_event_answer(
            conn,
            event_id,
            guest_cid,
            "yes" if verdict == "yes" else "no",
            now_abs,
        )
    return []


def _place_name(conn, loc_id):
    if not loc_id:
        return ""
    row = _one(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN l.name ORDER BY l.id LIMIT 1",
        {"id": loc_id},
    )
    return (row[0] if row and row[0] else None) or loc_id


def _feast_invite_narrate(conn, inst):
    """Third-person narration for the sealed invitation copy."""
    sender = _char_name(conn, inst.get("from_cid"))
    recip = _char_name(conn, inst.get("to_cid"))
    payload = inst.get("payload") or {}
    host_fort = payload.get("host_fort_id") or ""
    fort_name = _place_name(conn, host_fort) if host_fort else "the keep"
    return (
        f"Sealed under the hand of {sender}: {recip} is bidden to ride to "
        f"{fort_name} to stand as a guest of honour in the great hall."
    )


def _feast_reply_narrate(conn, inst):
    """Third-person narration for the guest's sealed reply to a feast invite."""
    sender = _char_name(conn, inst.get("from_cid"))
    recip = _char_name(conn, inst.get("to_cid"))
    payload = inst.get("payload") or {}
    host_fort = payload.get("host_fort_id") or ""
    fort_name = _place_name(conn, host_fort) if host_fort else "the keep"
    verdict = str(payload.get("verdict") or "yes")
    reason = str(payload.get("reason") or "")
    if verdict == "yes":
        return (
            f"Sealed under the hand of {sender} to {recip}: word that "
            f"{sender} accepts the bidding and shall ride to {fort_name} before "
            f"the appointed day."
        )
    excuse = _REFUSAL_PROSE.get(reason, "cannot make the ride")
    return (
        f"Sealed under the hand of {sender} to {recip}: word that {sender} "
        f"cannot attend at {fort_name}, as {sender} {excuse}."
    )


# Why a guest's reply letter declines (fixed narration of the instrument, never
# a spoken line): keyed by guests._rules_verdict's reasons.
_REFUSAL_PROSE = {
    "dead": "is no longer living",
    "captive": "is held captive",
    "in_field": "is in the field with a host",
    "at_war": "is at war with your house",
    "ill_health": "is too ill to travel",
    "extreme_age": "is too young or too old for the road",
    "low_regard": "bears you too little goodwill",
    "rank_gap": "does not ride to a lesser lord's hall",
    "too_far": "could not arrive in time",
}


def _place_locator(conn, ident):
    return str(ident) if ident else None


def register_kinds():
    """Register `'feast_invite'` and `'feast_reply'` with `db/diplomacy.py`
    (idempotent), and ensure `'place'` locator is registered."""
    try:
        from db import diplomacy
        locs = getattr(diplomacy, "_LOCATORS", None)
        if isinstance(locs, dict) and "place" not in locs:
            diplomacy.register_locator("place", _place_locator)
        kinds = getattr(diplomacy, "_KINDS", {})
        if "feast_invite" not in kinds:
            diplomacy.register_kind(
                "feast_invite",
                arrive=_feast_invite_arrive,
                narrate=_feast_invite_narrate,
            )
        if "feast_reply" not in kinds:
            diplomacy.register_kind(
                "feast_reply",
                arrive=_feast_reply_arrive,
                narrate=_feast_reply_narrate,
            )
    except Exception as exc:
        print(f"[guests] register_kinds skipped: {exc}")


register_kinds()
