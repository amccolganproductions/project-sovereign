"""render_day.py — RENDER DAY AT THE KEEP (Living Towns P3).

On the month's account day the heads of the towns and villages whose render
rode to the keep (db/render_ride.py: `riding_heads`) stand in the keep's hall
from 08:00 to 17:00 so the lord can speak to them, then go home. They are not
visitors: only their live position (`character_locations`) moves; their
durable `LOCATED_IN` edge and `home_id` stay in their settlement.

State lives under key `"render_day"` in `GameState.justice_state` (the same
state blob and load/save helpers `shire_session.kin_tick` uses for `kin_away`):
    {"day": d_ord, "placed": {cid: prior_live_location_or_empty}}
A module-level memo caches the last clock day checked so ordinary days pay at
most one state read per clock day.

WHAT THE HALL DOES NOT OWN (review 2026-11-10). A head is BROUGHT to the hall
once; after that he is the lord's to move like anyone under his roof. So:
  * a head the lord has led to another room, set to follow him, or had seized
    is not walked back to the hall on the next tick (he is sent again only
    when his live location is no longer in the keep at all: a game loaded
    mid-day rebuilds the locations from the anchors);
  * a head in the lord's talk is not sent home at 17:00 mid-sentence: he goes
    on the first tick after the talk;
  * a head the lord has put in a cell stays in it: render day lets go of him
    and never moves him;
  * the record is closed only when every head is truly out of the keep (a walk
    out that is cut short is tried again), never merely because a walk began.
"""

RENDER_DAY_KEY = "render_day"
# The day's word-state in the same blob: {"day", "heard": the lord stood in the keep between 08:00
# and 17:00, "sent": the evening account has been settled (sent, or not owed)}.
DIGEST_KEY = "render_day_word"
IN_HOUR = 8
HOME_HOUR = 17

_MEMO = {
    "day": None,
    "cast": {},
    "cast_hour": None,
    "open": False,
    "rec_day": None,
    "record": None,
    "wd": None,
}


def reset_memo():
    """Clear the per-day in-memory cache of saved state."""
    _MEMO.clear()
    _MEMO.update({
        "day": None,
        "cast": {},
        "cast_hour": None,
        "open": False,
        "rec_day": None,
        "record": None,
        "wd": None,
    })


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _alive_cids(conn, cids):
    cids = [c for c in dict.fromkeys(cids or []) if c]
    if not cids:
        return set()
    return {
        r[0]
        for r in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"ids": cids},
        )
    }


def _seat_fort(conn):
    """The player's seat fortification via `word.seat_of(conn, pid)`."""
    from db import moot_session as ms
    from db import word

    pid = ms._player_id(conn)
    if not pid:
        return None
    return word.seat_of(conn, pid)


def _in_keep(conn, loc_id, fort_id=None):
    if not loc_id:
        return False
    if fort_id and loc_id == fort_id:
        return True
    from db import idle_engine as ie

    f = ie.fort_of_room(conn, loc_id)
    return bool(f) and (not fort_id or f == fort_id)


def _walking_to(ie, cid, dest_room):
    if not dest_room or cid not in ie.walking_cids():
        return False
    if ie.goto_dest_of(cid) == dest_room:
        return True
    g = (getattr(ie, "_notes", {}).get(cid) or {}).get("goto") or {}
    return dest_room in (g.get("dest"), g.get("final"))


def _in_lords_talk(cid):
    try:
        from db import council_session as cs
        return bool(cs.in_the_lords_talk(cid))
    except Exception:
        return False


def _confined(conn, cid):
    """In the lord's cells (dungeon.edge_of): the gaol owns him, not render day."""
    try:
        from db import dungeon
        return bool(dungeon.edge_of(conn, cid))
    except Exception:
        return False


def _others_have_him(ie, cid):
    """Following someone, hunting someone, or already walking: another lane has his feet."""
    try:
        return (cid in ie.active_followers() or cid in ie.active_searchers()
                or cid in ie.walking_cids())
    except Exception:
        return False


def cast(conn, d_ord):
    """{head cid: place id} for today's ride (living souls only), or {}."""
    try:
        from db import finance_engine as fe
        from db import render_ride

        state = fe._load_state(conn)
        rides = (state or {}).get("render_rides") or {}
        if rides.get("day") != int(d_ord):
            return {}
        heads = render_ride.riding_heads(state)
        if not heads:
            return {}
        alive = _alive_cids(conn, list(heads.keys()))
        return {cid: sid for cid, sid in heads.items() if cid in alive}
    except Exception as exc:
        print(f"[render-day] cast unread: {exc}")
        return {}


def away_cids(conn):
    """Set of head cids in today's `render_day` record (empty when none).

    Asked several times a tick by the town side (tick_engine._feet_held, the town pass,
    move_engine.seed_street), so it answers from the memo `on_tick` keeps (the tick's own first
    call fills it) and reads the saved state only before any tick has run."""
    if _MEMO.get("day") is not None:
        rec = _MEMO.get("record") if _MEMO.get("open") else None
        return set((rec or {}).get("placed") or {})
    try:
        from db import justice_engine as je

        rec = je._load_state(conn).get(RENDER_DAY_KEY) or {}
        placed = rec.get("placed") if isinstance(rec, dict) else None
        return set(placed.keys()) if isinstance(placed, dict) else set()
    except Exception:
        return set()


def _save_record(conn, je, d_ord, placed):
    """Write (or clear, when `placed` is empty) the saved record and the memo together."""
    jstate = je._load_state(conn)
    if placed:
        jstate[RENDER_DAY_KEY] = {"day": int(d_ord), "placed": dict(placed)}
    else:
        jstate.pop(RENDER_DAY_KEY, None)
    je._save_state(conn, jstate)
    _MEMO["open"] = bool(placed)
    _MEMO["rec_day"] = int(d_ord) if placed else None
    _MEMO["record"] = {"day": int(d_ord), "placed": dict(placed)} if placed else None


def _hear_accounts(conn, day_cast, locations, now_min, d_ord):
    """THE LORD'S PURPOSE (inn-arrival W9b): the lord himself standing in the keep with a riding head
    is hearing that town's account. Fills once per (day, town) (db/town_purpose latch); a stand-in or
    an absent lord fills nothing. Cheap: one live-map read per head unless the lord shares his room."""
    try:
        import player_needs
        pid = player_needs.player_cid(conn)
        lord_room = locations.get(pid) if pid else None
        if not lord_room:
            return
        mates = [(cid, sid) for cid, sid in sorted(day_cast.items()) if locations.get(cid) == lord_room]
        if not mates or not _in_keep(conn, lord_room):
            return
        from db import town_purpose
        for cid, sid in mates:
            town_purpose.fill_for_lord(conn, "render", sid, pid, now_min,
                                       why="heard the reeve's account")
    except Exception as exc:
        print(f"[render-day] account hearing skipped: {exc}")


def _save_wd(conn, je, wd):
    jstate = je._load_state(conn)
    jstate[DIGEST_KEY] = {"day": wd["day"], "heard": bool(wd.get("heard")),
                          "sent": bool(wd.get("sent"))}
    je._save_state(conn, jstate)


def digest_pass(conn, je, now_min, locations):
    """THE STEWARD'S ACCOUNT WHEN THE LORD IS AWAY (Towns B11). On the account day, whenever the
    lord stands in his keep between 08:00 and 17:00 he has heard the day for himself (`heard`).
    At the hall's close (HOME_HOUR - checked on ANY tick at or after it, whether or not the hall
    ever opened: a long tick can cross the whole day) a lord who never was there is sent the day's
    account by the steward's letter (bearer.render_digest_letter: routed to the town he is in; on
    the road it waits at the seat), once. The morning's robbery/skim words are folded into it.
    A close tick that never saw the window (a long stride) trusts where the lord stands now.
    Never raises; ordinary days return at the date test, touching nothing."""
    try:
        import datetime
        from db import finance_model as fm
        d_ord = int(now_min) // 1440
        hour = (int(now_min) % 1440) // 60
        stale = False
        if not fm.is_account_day(datetime.date.fromordinal(d_ord)):
            # A stride that crossed out of the 1st (a 12 h road leg, a night at an inn) lands on
            # the 2nd with the 1st's close still owed: it is settled here, on the 1st's own day.
            if not fm.is_account_day(datetime.date.fromordinal(d_ord - 1)):
                return
            d_ord -= 1
            stale = True
        wd = _MEMO.get("wd")
        if not wd or wd.get("day") != d_ord:
            saved = je._load_state(conn).get(DIGEST_KEY) or {}
            wd = (dict(saved) if isinstance(saved, dict) and saved.get("day") == d_ord
                  else {"day": d_ord, "heard": False, "sent": False})
            _MEMO["wd"] = wd
        if wd.get("sent"):
            return
        from db import moot_session as ms
        pid = ms._player_id(conn)
        here = locations.get(pid) if (pid and locations) else None
        if not stale and IN_HOUR <= hour < HOME_HOUR:
            wd["seen_window"] = True
            if not wd.get("heard") and here and _in_keep(conn, here, _seat_fort(conn)):
                wd["heard"] = True
                _save_wd(conn, je, wd)
            return
        if not stale and hour < HOME_HOUR:
            return
        # the hall's close
        if not wd.get("heard") and not wd.get("seen_window") and here \
                and _in_keep(conn, here, _seat_fort(conn)):
            wd["heard"] = True               # the window went by in one stride: he is home now
        fstate = None
        if not wd.get("heard") and pid:
            # The month is struck by the day pass, which can run AFTER this tick when one stride
            # crosses into the 1st: settle only once the ride of THIS day is on the record (else a
            # letter with no facts would be latched and the month's word lost). Asked once an hour.
            if wd.get("_chk") == int(now_min) // 60:
                return
            wd["_chk"] = int(now_min) // 60
            from db import finance_engine as fe
            fstate = fe._load_state(conn)
            if int(((fstate or {}).get("render_rides") or {}).get("day") or 0) != d_ord:
                return
        wd["sent"] = True                    # settled, whatever follows: never a second letter
        if not wd.get("heard") and pid:
            from db import bearer, render_ride
            facts, ev_ids = render_ride.digest_facts(conn, fstate, d_ord, fm)
            if facts:
                lid = bearer.render_digest_letter(conn, pid, facts, ev_ids, now_min)
                if lid:
                    render_ride.fold_words(conn, ev_ids)
        _save_wd(conn, je, wd)
    except Exception as exc:
        print(f"[render-day] digest skipped: {exc}")


def on_tick(conn, now_min, locations):
    """Place today's riding heads in the keep's hall from 08:00 to 17:00 and
    send them home at 17:00 (or on any later day if a stale record remained).
    Never raises. Returns `{'in': [cids], 'home': [cids]}`."""
    done = {"in": [], "home": []}
    try:
        if locations is None:
            return done
        now_min = int(now_min)
        d_ord = now_min // 1440
        hour = (now_min % 1440) // 60
        from db import justice_engine as je

        if _MEMO.get("day") != d_ord:
            jstate = je._load_state(conn)
            rec = jstate.get(RENDER_DAY_KEY)
            has_rec = isinstance(rec, dict) and bool(rec.get("placed") or "day" in rec)
            rec_day = (
                int(rec.get("day"))
                if (has_rec and rec.get("day") is not None)
                else None
            )
            day_cast = cast(conn, d_ord)
            _MEMO["day"] = d_ord
            _MEMO["cast_hour"] = hour
            _MEMO["cast"] = dict(day_cast)
            _MEMO["open"] = has_rec
            _MEMO["rec_day"] = rec_day
            _MEMO["record"] = (
                {"day": rec_day, "placed": dict(rec.get("placed") or {})}
                if has_rec
                else None
            )

        digest_pass(conn, je, now_min, locations)

        # HOME: a record exists and (its day is past, or the hall has closed).
        if _MEMO.get("open") and (_MEMO.get("rec_day") != d_ord or hour >= HOME_HOUR):
            rec = _MEMO.get("record") or {}
            placed = dict(rec.get("placed") or {})
            rec_day = _MEMO.get("rec_day")
            stale = rec_day != d_ord
            remaining = {}
            if placed:
                from db import idle_engine as ie
                from db import moot_session as ms

                fort_id = _seat_fort(conn)
                names = ms._names(conn, list(placed.keys()))
                for cid, prior in sorted(placed.items()):
                    cur = locations.get(cid)
                    if not (cur and _in_keep(conn, cur, fort_id)):
                        done["home"].append(cid)            # already out of the keep
                        continue
                    if _confined(conn, cid):
                        # in a cell: the gaol owns him. Render day lets go and moves nothing.
                        done["home"].append(cid)
                        continue
                    if not stale and _in_lords_talk(cid):
                        remaining[cid] = prior              # not mid-sentence: after the talk
                        continue
                    if not stale and cid in ie.walking_cids():
                        remaining[cid] = prior              # on his way already: look again
                        continue
                    res = ie.send_to(
                        conn,
                        fort_id or "",
                        cid,
                        names.get(cid, ""),
                        None,
                        "",
                        locations,
                        now_min,
                        why="render_home",
                        stage="" if stale else None,
                    )
                    if res == "held":
                        # refused at a door the gaol keeps (idle_engine.send_to): leave him be.
                        done["home"].append(cid)
                        continue
                    if res == "walk" and not stale:
                        remaining[cid] = prior              # gone only when the walk ends
                        continue
                    if _in_keep(conn, locations.get(cid), fort_id):
                        if prior and not _in_keep(conn, prior, fort_id):
                            locations[cid] = prior
                        else:
                            from db import idle_engine as _ie_rd
                            _ie_rd._pop_room(conn, locations, cid)
                    done["home"].append(cid)
            if remaining != placed:
                _save_record(conn, je, rec_day if rec_day is not None else d_ord, remaining)

        # THE MONTH MAY BE STRUCK AFTER THE DAY'S FIRST TICK. world_clock.advance runs the
        # schedule pass BEFORE the day passes when a stride crosses midnight, so on the 1st the
        # tick that filled the memo can precede finance_engine._run_month writing the ride: the
        # cast would then read empty for the whole day and no reeve would ever come. The month
        # resets this memo when it is struck (finance_engine._run_month); as a second line, on
        # an account day an empty cast is asked again once per clock hour until the hall closes.
        if not _MEMO.get("cast") and hour < HOME_HOUR and _MEMO.get("cast_hour") != hour:
            _MEMO["cast_hour"] = hour
            try:
                import datetime
                from db import finance_model as fm
                if fm.is_account_day(datetime.date.fromordinal(d_ord)):
                    _MEMO["cast"] = dict(cast(conn, d_ord))
            except Exception as exc:
                print(f"[render-day] cast re-read skipped: {exc}")

        # IN: today's cast, 08:00 to 17:00.
        day_cast = _MEMO.get("cast") or {}
        if day_cast and IN_HOUR <= hour < HOME_HOUR:
            rec = _MEMO.get("record")
            placed = dict(rec.get("placed") or {}) if (isinstance(rec, dict)
                                                       and rec.get("day") == d_ord) else {}
            from db import idle_engine as ie

            # Who needs bringing: one never brought today; or one brought whose live location is
            # no longer in the keep at all (the game was loaded: locations are rebuilt from the
            # anchors) and whom no other lane has. One the lord moved about his own keep is his.
            fort_id = hall = hall_name = None
            need_send = []
            for cid in sorted(day_cast):
                cur = locations.get(cid)
                if cid in placed:
                    if fort_id is None:
                        fort_id = _seat_fort(conn) or ""
                    if cur and _in_keep(conn, cur, fort_id):
                        continue
                    if _others_have_him(ie, cid) or _in_lords_talk(cid) or _confined(conn, cid):
                        continue
                need_send.append(cid)
            if need_send:
                from db import moot_session as ms

                alive = _alive_cids(conn, need_send)
                need_send = [c for c in need_send if c in alive]
                if fort_id is None:
                    fort_id = _seat_fort(conn) or ""
                hall_pair = ms.moot_room(conn, fort_id) if fort_id else None
                if need_send and fort_id and hall_pair and hall_pair[0]:
                    hall, hall_name = hall_pair[0], hall_pair[1] or ""
                    names = ms._names(conn, need_send)
                    rec_changed = False
                    for cid in need_send:
                        if locations.get(cid) == hall or _walking_to(ie, cid, hall):
                            continue
                        prior = locations.get(cid) or ""
                        res = ie.send_to(
                            conn,
                            fort_id,
                            cid,
                            names.get(cid, ""),
                            hall,
                            hall_name,
                            locations,
                            now_min,
                            why="render_day",
                        )
                        if res in ("placed", "walk", "already"):
                            done["in"].append(cid)
                            if cid not in placed:
                                placed[cid] = prior
                                rec_changed = True
                    if rec_changed:
                        _save_record(conn, je, d_ord, placed)
            _hear_accounts(conn, day_cast, locations, now_min, d_ord)
    except Exception as exc:
        print(f"[render-day] tick skipped: {exc}")
    return done
