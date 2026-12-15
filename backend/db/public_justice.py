"""
public_justice.py - PUBLIC JUSTICE SEEN IN THE TOWN (Living Towns P6, plan sections 7c and 9).

punishments.py (C9) is the law's body: the stocks, the lash, the rope. Until now the stocks set
a soul on the green the minute the doom was spoken, the lash fell at the moot, and every soul of
the county town LEARNED the deed whether or not they were there. This module makes the
punishment a thing that HAPPENS in a place, at an hour, before the people who are there:

  WHEN   the stocks and the lash: NOON ON THE TOWN'S NEXT MARKET DAY (the day the square is
         full; schedule_model._is_market_day, the town's own weekday). The rope: the next DAWN
         (punishments.next_dawn, as before). The lord's chair and the SHIRE (the sheriff's
         court) now both defer the rope to the dawn; the arithmetic courts' rope is unchanged.
  WHERE  the county town's green: the town node (the open ground), drawn at the Market lot by
         the street (spot()); a town with no Market lot draws it at its middle.
  WHO    the condemned stands there (schedule_subject: "In the stocks" for the term, kneeling
         for the lash), and THE CROWD: a share of the town's own people come to watch for the
         hour (schedule_watch: the schedule's answer, so seed_street stands them on the street,
         the street sweep leaves them there and the life endpoint paints them round the spot).
  SEEN   the witnesses are the WRITTEN souls who are there: the crowd the schedule drew at that
         minute (resolve_schedule with the clock set to the hour, so a day-pass catch-up agrees
         with what a live tick would have shown) and whoever stands on the town's street in the
         live map, the lord too. Each learns the public `public_punishment` deed ('saw': the
         judge as its actor, the condemned its victim) and so judges whoever ordered it by his
         own values (virtues.judge through deeds.learn; virtues.deed_virtues_for reads the doom
         from the deed's facts); the crime itself is cried to them ('moot'). The rest of the
         county hears of it by the Word (word_spread), never by an omniscient lesson.
  TOLD   the lord knows a public punishment when HE ordered it, when he is told (a staging in
         his own county: the sheriff writes, else his steward brings word: word.send_word with
         the spectacle's own EventNode, so delivery marks it seen), or when he stands there.
         The calendar shows it once he knows (calendar_entries).

ONE STORE. The spectacle is an EventNode (type 'public_justice' for the stocks and the lash;
the rope keeps punishments' 'public_execution'), its detail JSON the case, the doom, the town,
the judge and the witnesses. Nothing else is stored; no column is added.

KEPT PLACEMENTS (the walk-only law's exceptions, by design, as punishments' own): the stocks
set the soul on the green by a LOCATED_IN edge and a goto order (punishments._stocks); the lash
holds the soul on the green for FLOG_HOLD_MIN by the live map and a goto order (no anchor moves).
"""
import datetime
import json
import math
import zlib

SPECTACLE_TYPE = "public_justice"      # the stocks and the lash, staged (EventNode.type)
EXEC_TYPE = "public_execution"         # punishments.EXEC_TYPE: the rope at dawn
SPECTACLE_HOUR = 12                    # noon of the town's next market day
FLOG_HOLD_MIN = 30                     # the lashed soul kneels on the green this long
CROWD_MIN = 60                         # the crowd stands for the hour
HANG_GATHER_MIN = 30                   # ...and gathers this long before a dawn
HANG_WALKOUT_MIN = 20                  # condemned is escorted to the gallows this long before dawn
# Market/dishonesty crimes put in the stocks automatically stand in the pillory (no new doom verb).
PILLORY_CRIMES = frozenset({"false_measure", "forestalling", "smuggling", "cheating", "bribery"})
# The share of a town's people who come to watch (each soul's own keyed die, as every share
# in schedule_model is): a market-day noon fills the square; fewer rise for a dawn.
CROWD_SHARE = {"stocks": 0.5, "flog": 0.5, "hang": 0.4}
STAGED_DOOMS = ("stocks", "flog")      # the rope is punishments.condemn's
PUBLIC = True                          # False: the stocks and the lash at once, as before (a
                                       # probe of the body's own effects sets it)
DEED_KIND = "public_punishment"
DEED_SEVERITY = {"stocks": 4, "flog": 5, "hang": 7}
WITNESS_POOL_CAP = 2000                # a bound on the read, not a share: a city holds ~1000

# PROMPT TEXT - orchestrator owns wording: the schedule's activity lines (the dialogue prompt
# states a soul's activity to whoever talks to her).
SUBJECT_ACTS = {"stocks": "In the stocks on the green",
                "pillory": "In the pillory on the green",
                "flog": "Brought to the lash on the green",
                "hang": "Led to the gallows on the green"}
WATCH_ACTS = {"stocks": "Watching the stocks on the green",
              "flog": "Watching the flogging on the green",
              "hang": "Watching the hanging on the green"}
WATCHING = frozenset(WATCH_ACTS.values())
HELD = frozenset(SUBJECT_ACTS.values())
_WATCH_GUARD_ACTS = frozenset({"On watch", "On patrol", "Walking the watch"})

# The calendar's lines (UI text, fixed: a calendar line is no soul's voice).
_CAL_TITLES = {"stocks": "{name} in the stocks at {town}",
               "pillory": "{name} in the pillory at {town}",
               "flog": "{name} to be flogged at {town}",
               "hang": "{name} to be hanged at {town}"}

_EPOCH = {"n": 0}
_ACTIVE_MEMO = {}


def _rows(conn, q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


def _one(conn, q, p=None):
    rows = _rows(conn, q, p)
    return rows[0] if rows else None


def _h01(key):
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _jload(s):
    try:
        d = json.loads(s or "{}")
    except (TypeError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


def bump():
    """A spectacle was staged, done or dropped: the schedule's memo is stale."""
    _EPOCH["n"] += 1
    _ACTIVE_MEMO.clear()


# ---------------------------------------------------------------------------
# when
# ---------------------------------------------------------------------------

def next_market_noon(town_id, after_min):
    """The first noon of the town's market day strictly after `after_min` (a market day keeps
    its weekday, so within a week); a town with no market weekday: the next noon."""
    from db.schedule_model import _is_market_day
    day = int(after_min) // 1440
    for k in range(0, 9):
        d = day + k
        at = d * 1440 + SPECTACLE_HOUR * 60
        if at <= int(after_min):
            continue
        try:
            if _is_market_day(town_id, datetime.date.fromordinal(max(1, d))):
                return at
        except Exception:
            break
    at = day * 1440 + SPECTACLE_HOUR * 60
    return at if at > int(after_min) else at + 1440


def prop_kind_for(doom, crime=""):
    """Visual prop variant for a punishment: market/dishonesty crimes put in the stocks use
    the standing pillory instead of seated stocks (no new sentencing verb)."""
    if doom == "stocks" and str(crime or "") in PILLORY_CRIMES:
        return "pillory"
    return doom


def windows(doom, start, hold_min=0):
    """(crowd_lo, crowd_hi, hold_lo, hold_hi) in game minutes for a spectacle starting at
    `start`. For a hanging, the crowd gathers before dawn, the condemned stands on the
    gallows during [start - HANG_WALKOUT_MIN, start), and the gallows prop lingers until
    start + HANG_GATHER_MIN (see `prop_lo` / `prop_hi` in `_spec_of`)."""
    start = int(start)
    if doom == "hang":
        return start - HANG_GATHER_MIN, start + HANG_GATHER_MIN, start - HANG_WALKOUT_MIN, start
    hold = int(hold_min) or (FLOG_HOLD_MIN if doom == "flog" else 0)
    return start, start + CROWD_MIN, start, start + hold


def _is_held_now(s, now_min):
    """True while `s`'s subject is physically held on the green at `now_min`."""
    m = int(now_min)
    if s["doom"] == "hang":
        return s["state"] == "scheduled" and s["hold_lo"] <= m < s["hold_hi"]
    return (s["doom"] in ("stocks", "flog") and s["state"] == "occurred"
            and s["hold_lo"] <= m < s["hold_hi"])


# ---------------------------------------------------------------------------
# the store: the spectacles as rows
# ---------------------------------------------------------------------------

def _spec_of(row):
    ev_id, typ, state, subj, absm, dur, room, rname, det = row
    d = _jload(det)
    doom = "hang" if typ == EXEC_TYPE else (d.get("doom") or "")
    if doom not in CROWD_SHARE:
        return None
    town = d.get("town") or room or ""
    if not town:
        return None
    hold = int(dur or 0) if doom != "hang" else 0
    lo, hi, hlo, hhi = windows(doom, int(absm or 0), hold)
    pkind = d.get("prop_kind") or prop_kind_for(doom, d.get("crime") or "")
    prop_lo = hlo
    prop_hi = hi if doom == "hang" else hhi
    return {"id": ev_id, "type": typ, "state": state, "doom": doom, "prop_kind": pkind,
            "subject": subj or "", "start": int(absm or 0), "town": town,
            "town_name": rname or "", "county_id": d.get("county_id") or "",
            "case_id": d.get("case_id") or "", "judge_id": d.get("judge_id") or "",
            "by": d.get("by") or "", "crowd_lo": lo, "crowd_hi": hi,
            "hold_lo": hlo, "hold_hi": hhi, "prop_lo": prop_lo, "prop_hi": prop_hi,
            "detail": d}


_SPEC_Q = ("MATCH (e:EventNode) WHERE e.type IN $types AND e.state IN $states "
           "AND e.abs_minute >= $lo AND e.abs_minute <= $hi "
           "RETURN e.id, e.type, e.state, e.subject_id, e.abs_minute, e.duration_min, "
           "e.room_id, e.room_name, e.detail ORDER BY e.abs_minute, e.id")


def spectacles(conn, lo, hi, states=("scheduled", "occurred")):
    out = []
    for row in _rows(conn, _SPEC_Q, {"types": [SPECTACLE_TYPE, EXEC_TYPE],
                                     "states": list(states), "lo": int(lo), "hi": int(hi)}):
        s = _spec_of(row)
        if s:
            out.append(s)
    return out


def get(conn, ev_id):
    row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id, e.type, e.state, "
                     "e.subject_id, e.abs_minute, e.duration_min, e.room_id, e.room_name, "
                     "e.detail", {"id": ev_id})
    return _spec_of(row) if row else None


def active(conn, abs_min):
    """The spectacles whose crowd or hold window holds `abs_min`. Memoised per (conn, 5-minute
    bucket, epoch): resolve_schedule asks it of every soul."""
    key = (id(conn), int(abs_min) // 5, _EPOCH["n"])
    hit = _ACTIVE_MEMO.get(key)
    if hit is None:
        if len(_ACTIVE_MEMO) > 64:
            _ACTIVE_MEMO.clear()
        b0 = (int(abs_min) // 5) * 5
        try:
            # a stocks term is the longest window (punishments' STOCKS_MIN)
            hit = [s for s in spectacles(conn, b0 - 1440, b0 + 20 + HANG_GATHER_MIN)
                   if s["crowd_lo"] - 10 < b0 + 5 and (s["crowd_hi"] + 10 > b0 or s["hold_hi"] > b0)]
        except Exception:
            hit = []
        _ACTIVE_MEMO[key] = hit
    m = int(abs_min)
    return [s for s in hit if (s["crowd_lo"] - 10 <= m < s["crowd_hi"] + 10)
            or (s["hold_lo"] <= m < s["hold_hi"])]


# ---------------------------------------------------------------------------
# the schedule's two questions (schedule_model.resolve_schedule asks them)
# ---------------------------------------------------------------------------

def _abs(g_date, minutes):
    if g_date is None:
        return None
    return g_date.toordinal() * 1440 + int(minutes or 0) % 1440


def schedule_subject(conn, cid, g_date, minutes):
    """(prop_kind, town id) when `cid` is held on a green this minute (the stocks/pillory term,
    the lash's kneel, or the pre-dawn hanging walk-out [start - 20, start)), else None."""
    m = _abs(g_date, minutes)
    if m is None:
        return None
    for s in active(conn, m):
        if s["subject"] == cid and _is_held_now(s, m):
            key = "hang" if s["doom"] == "hang" else s["prop_kind"]
            return key, s["town"]
    return None


def schedule_watch(conn, cid, settlement_id, g_date, minutes):
    """The watching activity when a spectacle's crowd is gathered in this soul's own town and
    her keyed die sends her to it, else None."""
    if not settlement_id:
        return None
    m = _abs(g_date, minutes)
    if m is None:
        return None
    import world_clock
    dk = str(g_date or "")
    for s in active(conn, m):
        if s["town"] != settlement_id or s["subject"] == cid:
            continue
        c_lo = s["crowd_lo"] + world_clock.phase_jitter(cid, dk, f"pj_in|{s['id']}", -8, 12)
        c_hi = s["crowd_hi"] + world_clock.phase_jitter(cid, dk, f"pj_out|{s['id']}", -12, 8)
        if not (c_lo <= m < c_hi):
            continue
        if _h01(f"{cid}|{s['id']}|watch") < CROWD_SHARE[s["doom"]]:
            return WATCH_ACTS[s["doom"]]
    return None


# ---------------------------------------------------------------------------
# staging (punishments.apply_effect / condemn call these)
# ---------------------------------------------------------------------------

def stage(conn, case, doom, sentenced_min, by):
    """Set the stocks or the lash for noon on the county town's next market day. Returns
    {"ok", "staged", "at", "town", "told"} or None when the county has no town (the caller
    then does it at once, as before)."""
    from db import justice_engine as je
    from db import justice_model as jm
    from db import punishments as pun
    if not PUBLIC or doom not in STAGED_DOOMS:
        return None
    accused = case["accused_id"]
    county = pun._county_for(conn, case, accused)
    town = pun._town_of(conn, county)
    if not town:
        return None
    at = next_market_noon(town[0], int(sentenced_min))
    ev_id = f"ev_pj_{case['id']}"
    judge = (pun._player_id(conn) if by == "lord" else "") or je._judge_of(conn, case, by) or ""
    crime = (case or {}).get("crime") or ""
    pkind = prop_kind_for(doom, crime)
    if not _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        name = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": accused})
        what = ("set in the pillory" if pkind == "pillory"
                else "set in the stocks" if doom == "stocks" else "flogged")
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: $descr, "
            "type: $type, fort_id: $fort, room_id: $room, room_name: $rn, "
            "subject_id: $subj, target_id: '', thread_id: '', "
            "template_key: $tmpl, state: 'scheduled', juiciness: 6, "
            "is_public: true, abs_minute: $abs, duration_min: $dur, "
            "created_date: $day, rumor_t0: 0, detail: $detail})",
            {"id": ev_id,
             "descr": f"{(name[0] if name else 'A soul')} is to be {what} on the green.",
             "type": SPECTACLE_TYPE, "fort": case.get("fort_id") or "",
             "room": town[0], "rn": town[1] or "", "subj": accused,
             "tmpl": f"public_{doom}", "abs": int(at),
             "dur": int(jm.STOCKS_MIN if doom == "stocks" else FLOG_HOLD_MIN),
             "day": datetime.date.fromordinal(max(1, int(at) // 1440)),
             "detail": json.dumps({"case_id": case["id"], "doom": doom, "prop_kind": pkind,
                                   "crime": crime, "county_id": county, "town": town[0],
                                   "judge_id": judge, "by": by, "sentenced": int(sentenced_min)})})
    bump()
    # FR4 [5] (P1-5): the lord is told only once the doom's public record (the `judgement` deed) exists,
    # and the word carries it; a doom staged before its record is told by town_court.record_judgement
    told = None
    try:
        from db import deeds as _dd_pj
        from db import town_court as _tc_pj
        _jd = next((d for d in (f"deed_judgement_{case['id']}",
                                f"deed_judgement_{case['id']}_{_tc_pj.canon_doom(doom)}")
                    if _dd_pj.get(conn, d)), None)
    except Exception as exc:
        print(f"[public-justice] judgement lookup skipped: {exc}")
        _jd = None
    if _jd:
        told = tell_lord(conn, ev_id, deed_id=_jd)
    try:
        # THE LORD'S PURPOSE (inn-arrival W9b): only when HE is the judge giving the doom
        from db import town_purpose
        import player_needs
        _pid = player_needs.player_cid(conn)
        if _pid and (judge == _pid or by == _pid):
            town_purpose.fill_for_lord(conn, "justice", town[0], _pid, int(sentenced_min),
                                       why="a public judgement given")
    except Exception as exc:
        print(f"[public-justice] purpose fill skipped: {exc}")
    return {"ok": True, "days": 0, "staged": ev_id, "at": int(at), "town": town[0],
            "told": bool(told)}


def _date_words(minute):
    from db import calendar_view as cv
    return cv.long_date(datetime.date.fromordinal(max(1, int(minute) // 1440)))


def tell_lord(conn, ev_id, deed_id=None):
    """Word of a spectacle to the lord when it is set in HIS county by another's hand (he
    knows his own dooms): the sheriff writes (word.FAR, sender the sheriff), else the steward
    brings it at the seat. The word rides on the spectacle's own EventNode, so when it reaches
    him (a bearer's walk-up, a letter opened) he has seen it (drama_engine.event_seen) and the
    calendar shows it. Returns the word's event id or None."""
    s = get(conn, ev_id)
    if not s or s["state"] != "scheduled":
        return None
    try:
        from db import justice_engine as je
        from db import word
        pid = word._player(conn)
        if not pid or s["judge_id"] == pid or not s["county_id"]:
            return None
        if not je._county_lord_is_player(conn, s["county_id"]):
            return None
        from db import shire_session
        sheriff = shire_session.sheriff_of(conn, s["county_id"], create=False)
        case = je.case_of(conn, s["case_id"]) if s["case_id"] else None
        crime = je.jm.case_word(case["crime"]) if case else "wrong"
        court = je._the_court(s["by"]) if s["by"] in ("shire", "lord", "moot") else "the moot"
        town = s["town_name"] or "the county town"
        when = _date_words(s["start"])
        who = word.tok(s["subject"])
        # PROMPT TEXT - orchestrator owns wording (a word's facts are the model's data)
        if s["doom"] == "hang":
            fact = (f"{who} is to be hanged at dawn on {when}, on the green at {town}, by the "
                    f"doom of {court}, for the {crime}.")
        elif s["doom"] == "stocks":
            where_in = "the pillory" if s["prop_kind"] == "pillory" else "the stocks"
            fact = (f"{who} is to be set in {where_in} at noon on {when}, on the green at "
                    f"{town}, by the doom of {court}, for the {crime}.")
        else:
            fact = (f"{who} is to be flogged at noon on {when}, on the green at {town}, by the "
                    f"doom of {court}, for the {crime}.")
        if sheriff and sheriff != pid:
            return word.send_word(conn, facts=[fact], subjects=[s["subject"]],
                                  origin_id=s["county_id"], scope=word.FAR, kind="public_justice",
                                  ev_id=ev_id, sender=sheriff, until=s["start"], deed_id=deed_id)
        seat = word.seat_of(conn, pid)
        if not seat:
            return None
        # deed_id: the doom's public record (a shire rope, punishments.condemn) - told, he holds it
        return word.send_word(conn, facts=[fact], subjects=[s["subject"]], origin_id=seat,
                              scope=word.HOUSEHOLD, kind="public_justice", ev_id=ev_id,
                              bearer=word.steward_of(conn, seat), until=s["start"], deed_id=deed_id)
    except Exception as exc:
        print(f"[public-justice] word to the lord skipped ({ev_id}): {exc}")
        return None


# ---------------------------------------------------------------------------
# who is there
# ---------------------------------------------------------------------------

def _residents(conn, town_id):
    """The town's living WRITTEN souls, anchored on its node or one CONTAINS hop below (two
    plain queries joined in Python, Kuzu law 1; as move_engine._seed_town_street)."""
    pool = {}
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $sid}) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.roles",
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(l:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.roles",
    ):
        for cid, roles in _rows(conn, q, {"sid": town_id}):
            pool.setdefault(cid, list(roles or []))
    return sorted(pool.items())[:WITNESS_POOL_CAP]


def _written(conn, cids):
    if not cids:
        return set()
    return {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
              "AND coalesce(c.is_placeholder, false) = false RETURN c.id", {"ids": list(cids)})}


def drawn_crowd(conn, s):
    """The town's written souls whose schedule, asked AT the spectacle's minute, has them
    watching it: the crowd the street draws, independent of whether anyone was looking."""
    from db import street_crowd as sc
    from db.schedule_model import resolve_schedule
    pool = _residents(conn, s["town"])
    if not pool:
        return []
    # Sample past arrival phase_jitter (-8..+12m) inside the core crowd window
    # (for "hang" crowd_lo is already start - 30, so start is centered).
    minute = s["start"] + 15 if s["doom"] != "hang" else s["start"]
    ctx = sc.street_ctx(conn, s["town"], [c for c, _r in pool])
    ctx.clock = (datetime.date.fromordinal(max(1, minute // 1440)), minute % 1440)
    out = []
    for cid, roles in pool:
        if cid == s["subject"]:
            continue
        try:
            r = resolve_schedule(conn, cid, roles=roles, ctx=ctx)
        except Exception:
            r = None
        if r and r.get("activity") in WATCHING:
            out.append(cid)
    return out


def present_now(conn, s, locations):
    """Who stands on the town's street in the live map (the lord among them)."""
    if not locations:
        return []
    out = []
    for cid, loc in list(locations.items()):
        if cid == s["subject"] or not loc:
            continue
        if loc == s["town"]:
            out.append(cid)
            continue
        try:
            import move_engine as me
            if me.on_grounds(loc, s["town"]):
                out.append(cid)
        except Exception:
            pass
    return sorted(out)


def witnesses(conn, s, now_min, locations=None):
    """(written witnesses, lord_present). The live street counts only when the firing is live
    (within the crowd's hour); a catch-up from a jump has only the schedule's crowd."""
    if locations is None:
        try:
            from db import punishments as pun
            locations = pun._live_guard()[1]
        except Exception:
            locations = None
    live = []
    if locations and int(now_min) < s["crowd_hi"]:
        live = present_now(conn, s, locations)
    pid = None
    try:
        from db import punishments as pun
        pid = pun._player_id(conn)
    except Exception:
        pid = None
    lord_here = bool(pid and pid in live)
    seen = list(dict.fromkeys(drawn_crowd(conn, s) + [c for c in live if c != pid]))
    seen = sorted(_written(conn, seen) - {s["subject"]})
    return seen, (pid if lord_here else None)


# ---------------------------------------------------------------------------
# the deed and the telling
# ---------------------------------------------------------------------------

def record_seen(conn, s, case, now_min, locations=None):
    """The spectacle has happened: the PUBLIC `public_punishment` deed (the judge its actor,
    the condemned its victim), taught to every witness ('saw'), and the crime cried to them
    ('moot'). The lord, when there, sees it too. Writes the witnesses on the EventNode.
    Returns {"deed_id", "witnesses", "lord"}."""
    from db import deeds
    from db import punishments as pun
    seen, lord = witnesses(conn, s, now_min, locations)
    judge = s["judge_id"]
    did = ""
    if judge:
        crime = (case or {}).get("crime") or ""
        did = deeds.record(conn, DEED_KIND, judge, victim_id=s["subject"],
                           place_id=s["town"], county_id=s["county_id"], minute=s["start"],
                           facts=[f"doom:{s['doom']}", f"crime:{crime}"],
                           ref_id=s["case_id"] or s["id"], origin="play", crime_key="",
                           deed_id=f"deed_pj_{s['case_id'] or s['id']}", witnesses=()) or ""
        if did:
            # severity first: react() reads it (as town_services.record_alms_deed)
            conn.execute("MATCH (d:Deed {id: $d}) SET d.severity = $s",
                         {"d": did, "s": int(DEED_SEVERITY[s["doom"]])})
            sctx = {}
            for w in seen + ([lord] if lord else []):
                if w != judge:
                    deeds.learn(conn, w, did, "saw", s["start"], queue=False, sctx=sctx)
    if case:
        pun._learn_all(conn, case, seen + ([lord] if lord else []), s["start"])
    if lord:
        try:
            from db import drama_engine as de
            de.mark_event_seen(conn, lord, s["id"], s["start"], "eyewitness")
        except Exception:
            pass
    det = dict(s["detail"])
    det.update({"witnesses": seen, "lord_present": bool(lord), "deed_id": did})
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": s["id"], "d": json.dumps(det)})
    return {"deed_id": did, "witnesses": seen, "lord": lord}


# ---------------------------------------------------------------------------
# the clock: the stocks and the lash fall due
# ---------------------------------------------------------------------------

def fire_due(conn, now_min, blocked=None, locations=None):
    """Do every staged stocks / lash whose noon has come. Idempotent (the node's state); a soul
    in a live parley waits for the next call. Returns the fired event ids."""
    from db import justice_engine as je
    from db import punishments as pun
    due = [s for s in spectacles(conn, -10 ** 9, int(now_min), states=("scheduled",))
           if s["type"] == SPECTACLE_TYPE]
    if not due:
        return []
    if blocked is None:
        blocked, live_loc = pun._live_guard()
        locations = locations if locations is not None else live_loc
    out = []
    for s in due:
        cid = s["subject"]
        if cid in (blocked or ()):
            continue
        case = je.case_of(conn, s["case_id"]) if s["case_id"] else None
        if not case or not pun._alive(conn, cid):
            conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'stale'", {"id": s["id"]})
            bump()
            continue
        extra = (s["judge_id"],) if s["judge_id"] else ()
        if s["doom"] == "stocks":
            sres = pun._stocks(conn, case, s["start"], extra, teach=False)
            if (sres or {}).get("prior_loc"):
                s["detail"]["prior_loc"] = sres["prior_loc"]
        else:
            pun._flog(conn, case, s["start"], extra, teach=False)
            if int(now_min) < s["hold_hi"]:
                # the kneel is held only while its hour is on: a lash done by a catch-up (a jump, the
                # midnight pass) left her kneeling nowhere - never pull her from her bed to the green
                _hold_on_green(conn, cid, s, locations)
        if s["doom"] == "stocks" and isinstance(locations, dict):
            locations[cid] = s["town"]       # the live map agrees with the edge just written
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'occurred', e.detail = $d",
                     {"id": s["id"], "d": json.dumps(s["detail"])})
        bump()
        try:
            record_seen(conn, s, case, int(now_min), locations)
        except Exception as exc:
            print(f"[public-justice] the green's witnesses skipped ({s['id']}): {exc}")
        out.append(s["id"])
    return out


def stage_hanging_walkout(conn, now_min, locations=None):
    """During the live pre-dawn window [start - HANG_WALKOUT_MIN, start), escort the
    condemned out of the cell to the county town's green (OI-1067). Multi-day catch-ups
    (now_min >= start) skip walk-out straight to fire_due_executions. Idempotent."""
    from db import punishments as pun
    m = int(now_min)
    due = [s for s in spectacles(conn, m + 1, m + HANG_WALKOUT_MIN, states=("scheduled",))
           if s["type"] == EXEC_TYPE]
    if not due:
        return []
    if locations is None:
        locations = pun._live_guard()[1]
    out = []
    for s in due:
        if s["detail"].get("walked_out"):
            continue
        cid = s["subject"]
        if not cid or not pun._alive(conn, cid):
            continue
        prow = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                          "RETURN l.id, coalesce(l.type, '') ORDER BY l.id LIMIT 1", {"id": cid})
        prior_loc = prow[0] if (prow and prow[0] != s["town"] and prow[1] != "Room") else ""
        try:
            from db import door_locks
            door_locks.let_out(conn, cid, m, locations=locations, by="gaoler")
        except Exception as exc:
            print(f"[public-justice] hanging walkout let_out skipped ({cid}): {exc}")
        pun._set_loc(conn, cid, s["town"])
        if isinstance(locations, dict):
            locations[cid] = s["town"]
        try:
            from db import order_engine
            dur = max(order_engine.MIN_MINUTES, int(s["start"]) - m)
            order_engine.give_order(conn, cid, "goto", s["town"], "the green",
                                    min(dur, order_engine.MAX_MINUTES), m, origin="hang_walkout")
        except Exception as exc:
            print(f"[public-justice] hanging walkout order skipped ({cid}): {exc}")
        det = {**s["detail"], "walked_out": True, "walked_out_at": m}
        if prior_loc and not det.get("prior_loc"):
            det["prior_loc"] = prior_loc
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                     {"id": s["id"], "d": json.dumps(det)})
        pun._bump_epochs()
        out.append(s["id"])
    return out


def _hold_on_green(conn, cid, s, locations):
    """KEPT PLACEMENT: the lashed soul kneels on the green for FLOG_HOLD_MIN (the live map and
    a goto order; the durable anchor is not moved, so her home stays hers)."""
    if isinstance(locations, dict):
        locations[cid] = s["town"]
    try:
        from db import order_engine
        order_engine.give_order(conn, cid, "goto", s["town"], "the green", FLOG_HOLD_MIN,
                                s["start"], origin="flog")
    except Exception as exc:
        print(f"[public-justice] the lash's hold skipped: {exc}")


def on_hanging(conn, ev_row, case, now_min, locations=None):
    """punishments._after_hanging's door: the rope's crowd and its deed. -> record_seen's."""
    s = get(conn, ev_row["id"])
    if not s:
        return {"deed_id": "", "witnesses": [], "lord": None}
    return record_seen(conn, s, case, now_min, locations)


# ---------------------------------------------------------------------------
# the street (world_api.world_settlement_life calls dress_street)
# ---------------------------------------------------------------------------

def spot(plan):
    """Where a town's green is drawn: beside the market cross (the square's middle), else the
    town's middle. Deterministic for the plan."""
    m = getattr(plan, "market", None)
    if m is not None:
        return m.world(min(2.2, max(0.0, m.hw - 1.0)), 0.0)
    if getattr(plan, "village", False):
        # a village's stocks (the manor court's small dooms, db/village_life.py) stand on its green
        g = plan.green()
        return float(g[0]), float(g[1])
    return float(getattr(plan, "cx", 50.0)), float(getattr(plan, "cz", 50.0))


def spot_for_town(town_id):
    """(x, z) of the green's spectacle spot from the cached layout, or None."""
    try:
        from db.generate_on_demand import load_cached_layout
        from db import street_crowd as sc
        layout = load_cached_layout(town_id) if town_id else None
        plan = sc.plan_for(town_id, layout) if layout else None
        return spot(plan) if plan is not None else None
    except Exception:
        return None


def street_view(conn, settlement_id, now_min):
    """The spectacles drawn on this street now, or []."""
    return [s for s in active(conn, int(now_min)) if s["town"] == settlement_id]


def subjects_on(conn, settlement_id, now_min):
    return {s["subject"] for s in street_view(conn, settlement_id, now_min)
            if _is_held_now(s, now_min)}


def keep_held_on_green(conn, settlement_id, locations, now_min):
    """KEPT PLACEMENT: every soul held on this green NOW (stocks/pillory term, lash kneel,
    or a walked-out hanging before dawn) stands on its street in the live map. -> ids put back."""
    if not isinstance(locations, dict):
        return []
    out = []
    for s in street_view(conn, settlement_id, now_min):
        cid = s["subject"]
        if not _is_held_now(s, now_min):
            continue
        if s["doom"] == "hang" and not s["detail"].get("walked_out"):
            continue
        if locations.get(cid) != settlement_id:
            locations[cid] = settlement_id
            out.append(cid)
    return out


def _held_pardon_info(conn, pid, s, now_min):
    """(pardonable: bool, pardon_case_id: str) for a held/condemned street subject."""
    case_id = s.get("case_id") or ""
    if not (pid and case_id):
        return False, ""
    try:
        from db import justice_engine as je, punishments as pun
        if not pun.may_pardon(conn, pid, judge_id=s.get("judge_id") or "",
                              county_id=s.get("county_id") or ""):
            return False, ""
        ok = (s["state"] == "scheduled" if s["doom"] == "hang"
              else bool((k := je.case_of(conn, case_id))
                        and pun.is_pardonable_staged(conn, k, now_min=now_min)))
        return ok, (case_id if ok else "")
    except Exception:
        return False, ""


def dress_street(conn, settlement_id, people, plan, now_min):
    """Stand the condemned on the green and the watchers in a tiered semicircle (r=3.2..9.5m)
    facing the prop. Emits `held` ('stocks'|'pillory'|'flog'|'hang'), `held_spot`, `posture`,
    `pardonable`, and `pardon_case_id` on held/condemned street entries. -> how many dressed."""
    if plan is None or not people:
        return 0
    view = street_view(conn, settlement_id, now_min)
    if not view:
        return 0
    sx, sz = spot(plan)
    m = getattr(plan, "market", None)
    toward = (m.x, m.z) if m is not None else (sx, sz + 4.0)
    if math.hypot(toward[0] - sx, toward[1] - sz) < 0.5:
        toward = (sx, sz + 4.0)
    dx, dz = toward[0] - sx, toward[1] - sz
    dlen = math.hypot(dx, dz) or 1.0
    fx_u, fz_u = dx / dlen, dz / dlen
    px_u, pz_u = -fz_u, fx_u
    base_ang = math.atan2(fz_u, fx_u)
    held = {s["subject"]: s for s in view if _is_held_now(s, now_min)}
    held_order = sorted(held)
    k_held = len(held_order)
    held_idx = {cid: i for i, cid in enumerate(held_order)}
    pid = None
    if held:
        try:
            from db import punishments as pun
            pid = pun._player_id(conn)
        except Exception:
            pid = None
    has_hang = any(s["doom"] == "hang" for s in held.values())
    watchers = [p for p in people if p.get("id") not in held and p.get("activity") in WATCHING]
    watchers.sort(key=lambda p: str(p.get("id") or ""))
    # Tiered semicircle layout (r = 3.2..9.5m) in front of the prop, facing [sx, sz].
    watch_pos, idx_w, tier = {}, 0, 0
    while idx_w < len(watchers):
        row = watchers[idx_w:idx_w + 8 + tier * 3]
        rn = len(row)
        for pos, wp in enumerate(row):
            wcid = wp.get("id")
            frac = 0.0 if rn == 1 else (pos / (rn - 1)) * 2.0 - 1.0
            a = base_ang + frac * (0.58 * math.pi) + (_h01(f"{wcid}|ring|a") - 0.5) * (0.32 if rn == 1 else 0.12)
            r = min(9.5, max(3.2, 3.2 + tier * 1.85 + _h01(f"{wcid}|ring|r") * 0.65))
            watch_pos[wcid] = (float(sx + r * math.cos(a)), float(sz + r * math.sin(a)))
        idx_w += len(row)
        tier += 1
    guards_placed = 0
    n = 0
    for p in people:
        cid = p.get("id")
        if cid in held:
            s = held[cid]
            pkind = "hang" if s["doom"] == "hang" else s["prop_kind"]
            off = (held_idx[cid] - (k_held - 1) / 2.0) * 2.4 if k_held > 1 else 0.0
            hx = float(sx + px_u * off)
            hz = float(sz + pz_u * off)
            p["x"], p["z"] = hx, hz
            p["held_spot"] = [hx, hz]
            p["face"] = [float(hx + dx), float(hz + dz)]
            p["activity"] = SUBJECT_ACTS.get(pkind, SUBJECT_ACTS.get(s["doom"], ""))
            p["held"] = pkind
            p["posture"] = ("kneel" if pkind == "flog"
                            else "seat" if pkind == "stocks" else "stand")
            can_p, p_cid = _held_pardon_info(conn, pid, s, now_min)
            p["pardonable"] = can_p
            p["pardon_case_id"] = p_cid
            n += 1
        elif cid in watch_pos:
            p["x"], p["z"] = watch_pos[cid]
            p["face"] = [float(sx), float(sz)]
            n += 1
        elif has_hang and guards_placed < 2 and p.get("activity") in _WATCH_GUARD_ACTS:
            side = -1.0 if guards_placed == 0 else 1.0
            gx = float(sx + px_u * (side * 2.0) + fx_u * 0.9)
            gz = float(sz + pz_u * (side * 2.0) + fz_u * 0.9)
            p["x"], p["z"] = gx, gz
            p["face"] = [float(gx + dx), float(gz + dz)]
            guards_placed += 1
            n += 1
    return n


# ---------------------------------------------------------------------------
# the calendar (calendar_view._entries_for calls this)
# ---------------------------------------------------------------------------

def lord_knows(conn, pid, s):
    if not pid:
        return False
    if s["judge_id"] == pid:
        return True
    try:
        from db import drama_engine as de
        return bool(de.event_seen(conn, pid, s["id"]))
    except Exception:
        return False


def calendar_entries(conn, pid, d_ord):
    """[(minute, title, place, place_id, who)] of the public punishments set for this day that
    the lord knows of (he ordered it, he was told, or he stood there)."""
    out = []
    lo, hi = int(d_ord) * 1440, int(d_ord) * 1440 + 1439
    try:
        rows = spectacles(conn, lo, hi)
    except Exception:
        return out
    for s in rows:
        if not lord_knows(conn, pid, s):
            continue
        nm = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": s["subject"]})
        name = (nm[0] if nm else None) or "A soul"
        town = s["town_name"] or "the green"
        title = _CAL_TITLES.get(s.get("prop_kind") or s["doom"], _CAL_TITLES[s["doom"]]).format(
            name=name, town=town)
        out.append((s["start"] % 1440, title, town, s["town"],
                    [{"cid": s["subject"], "name": name}]))
    return out
