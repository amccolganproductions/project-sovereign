"""
Appointments (calendar epic P3) - "a trip that goes nowhere".

The lord names invitees, a venue and an hour; each invitee is ASKED through the
idle summons lane (kind 'appointment'), exactly as a ride is (travel_api.
invite_riders / on_ride_answer / _resolve_ride_answers); bound servants and
guards obey with no model call. ONE store: an EventNode (type 'appointment').

  scheduled -> gathering (the call, CALL_LEAD_MIN before the hour)
            -> open (the lord in the venue, an attendee present, the parley
                     seeded by main's /api/room block)
            -> resolved | lapsed | cancelled

Detail JSON (the calendar reads these exact shapes - db/calendar_view.py):
  invitees [cid], answers {cid: 'yes'|'no'}, answer_lines {cid: line},
  answered_at {cid: abs_min}, word_at {cid: abs_min}, arrived {cid: abs_min},
  purpose, door, obeys [cid], names {cid: shown name}, venue {...}, called
  {cid: abs_min}, skipped {cid: why}, absent {cid: why}.

LAWS KEPT HERE
  * An answer is a DELAYED REVEAL, never a toast (on_ride_answer's contract):
    nothing is appended to the event feed when she decides; word_at says when
    the word reaches the lord.
  * HOLD without LEGS teleports: call_due issues give_order AND send_to (with
    the instant first step) together, CALL_LEAD_MIN before the hour.
  * Prose never changes the world: the purpose is flavour.
  * Background LLM jobs never touch Kuzu: summons_ask is conn-free and reads
    only the note the lane already carries.
  * order_engine's leaf lock: nothing else is acquired while it is held; this
    module's own lock is never held across a call into order_engine.
"""
import datetime as _dt
import json
import threading
import uuid
import zlib

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from db import drama_engine as de

APPT_CALL_LEAD_MIN = 30     # the council's CALL_LEAD_MIN precedent
APPT_GRACE_MIN = 30         # how long a gathering waits for the lord
KNIGHTING_GRACE_MIN = 120   # how long a dubbing ceremony waits for the lord
APPT_HORIZON_DAYS = 28


def _grace_of(node):
    if isinstance(node, dict) and node.get("type") in ("knighting", "swearing", "coronation"):
        return KNIGHTING_GRACE_MIN
    if isinstance(node, dict) and (node.get("detail") or {}).get("kind") == "town_supper":
        # (review 2026-11-12) the town's supper waits for the lord as long as it RUNS
        # (19:00-20:30): a 30-minute grace dismissed the diners an hour early, or lapsed
        # the board into a slight on a lord who walked in at 19:35
        return int(node.get("dur") or APPT_GRACE_MIN)
    return APPT_GRACE_MIN


def _settle_supper(conn, node, now, locs):
    """A town supper's attendance, settled before the meeting is resolved or opened as a
    parley: the clock is frozen once the talk opens, so _advance_node's own call may never
    come (review 2026-11-12). Returns the node re-read, so a following _finish never writes
    back a stale detail over the latch."""
    try:
        if (node.get("detail") or {}).get("kind") == "town_supper":
            from db import town_welcome as _tw
            _tw.supper_attend(conn, node, int(now), locs)
            return _node(conn, node["id"]) or node
    except Exception as exc:
        print(f"[appointment] town supper settle skipped: {exc}")
    return node
APPT_PURPOSE_MAX = 140
APPT_MAX_INVITEES = 12
NOSHOW_OPINION = -3
RUNNER_HOPS_MIN = 2
RUNNER_HOPS_CAP = 30
LIVE_STATES = ("scheduled", "gathering", "open")

# Rooms that are working or passage spaces, never a place to receive guests.
_NOT_VENUES = {"gaol", "cell", "stairs", "mural_passage", "garderobe", "undercroft",
               "well_chamber", "wardrobe"}
_NOT_VENUE_NAMES = ("stairs", "landing", "passage", "storage", "attic",
                    "undercroft", "pantry", "garderobe", "wardrobe")
_PUBLIC_SUBS = {"Inn": "inn", "Tavern": "inn", "Church": "church",
                "Cathedral": "church", "Market": "market",
                "Town Hall": "hall"}

router = APIRouter()
_conn = None
_LOCK = threading.RLock()


def configure(conn):
    global _conn
    _conn = conn


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id")
    return row[0] if row else None


def _name_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $i}) RETURN c.name", {"i": cid})
    return (row[0] if row else None) or "someone"


def _locations():
    try:
        import tick_engine
        return tick_engine._get_locations() or {}
    except Exception:
        return {}


def _jload(s):
    try:
        v = json.loads(s or "{}")
        return v if isinstance(v, dict) else {}
    except (TypeError, ValueError):
        return {}


def _blob(s):
    return _jload(s)


def _up(conn, node_id):
    row = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode "
                     "{id: $i}) RETURN p.id ORDER BY p.id", {"i": node_id})
    return row[0] if row else None


def _type_of(conn, node_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.type",
               {"i": node_id})
    return row[0] if row else None


def _anchor_of(conn, node_id):
    """First Fortification / Settlement / Village at-or-above a node."""
    cur = node_id
    for _ in range(8):
        if not cur:
            return None
        t = _type_of(conn, cur)
        if t in ("Fortification", "Settlement", "Village"):
            return cur
        cur = _up(conn, cur)
    return None


def _fort_of(conn, room):
    from db import idle_engine as ie
    return ie.fort_of_room(conn, room) if room else None


def _node(conn, appt_id):
    row = _one(conn, "MATCH (e:EventNode {id: $i}) "
                     "WHERE e.type IN ['appointment', 'knighting', 'swearing', 'coronation'] "
                     "RETURN e.id, e.state, e.abs_minute, e.duration_min, "
                     "e.room_id, e.room_name, e.fort_id, e.subject_id, "
                     "e.detail, e.description, e.type, e.target_id", {"i": appt_id})
    if not row:
        return None
    return {"id": row[0], "state": row[1] or "", "abs": int(row[2] or 0),
            "dur": int(row[3] or 60), "room_id": row[4] or "",
            "room_name": row[5] or "", "fort_id": row[6] or "",
            "subject": row[7] or "", "detail": _jload(row[8]),
            "desc": row[9] or "", "type": row[10] or "appointment",
            "target": row[11] or ""}


def _save_detail(conn, appt_id, det):
    conn.execute("MATCH (e:EventNode {id: $i}) SET e.detail = $d",
                 {"i": appt_id, "d": json.dumps(det)})


def _set_state(conn, appt_id, state):
    conn.execute("MATCH (e:EventNode {id: $i}) SET e.state = $s",
                 {"i": appt_id, "s": state})
    try:
        from db import matters as _m
        _m.bump_epoch()
    except Exception:
        pass


def _live_ids(conn):
    return [r[0] for r in _rows(
        conn, "MATCH (e:EventNode) WHERE e.type IN ['appointment', 'knighting', 'swearing', 'coronation'] AND "
              "e.state IN ['scheduled', 'gathering', 'open'] "
              "RETURN e.id ORDER BY e.id")]


_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
             "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")


def _ordinal(n):
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}" + {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def when_text(abs_min, now_abs):
    d = de.date_of_abs(abs_min)
    m = abs_min % 1440
    delta = d.toordinal() - (now_abs // 1440)
    rel = {0: "today", 1: "tomorrow"}.get(delta)
    day = (f"{rel}, {_WEEKDAYS[d.weekday()]}" if rel
           else f"{_WEEKDAYS[d.weekday()]} the {_ordinal(d.day)} of "
                f"{_MONTHS[d.month - 1]}")
    return f"{day}, at {m // 60:02d}:{m % 60:02d}"


# ---------------------------------------------------------------------------
# venues
# ---------------------------------------------------------------------------

def list_venues(conn):
    """[{id, name, kind, structure, structure_name, group, own, council}].
    Rooms of the structure the lord stands in (barred chambers only when they
    are his own) + the entrance room of the seat town's public structures."""
    from db import door_locks
    pid = _player_id(conn)
    locs = _locations()
    lord_room = locs.get(pid)
    out, seen = [], set()
    if lord_room:
        from db import idle_engine as ie
        struct = ie._room_struct(conn, lord_room)
        if not struct:
            from db import knights, location_chain
            fid = location_chain.fort_of_location(conn, lord_room)
            struct = knights.keep_of_fort(conn, fid) if fid else None
        if struct:
            srow = _one(conn, "MATCH (s:LocationNode {id: $i}) RETURN s.name",
                        {"i": struct})
            sname = (srow[0] if srow else "") or ""
            for rid, rname, rblob in _rows(
                    conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->"
                          "(r:LocationNode) WHERE r.type = 'Room' "
                          "RETURN r.id, r.name, r.blob ORDER BY r.name, r.id",
                    {"s": struct}):
                b = _blob(rblob)
                role = b.get("room_role") or ""
                own = pid in (b.get("owner_cids") or [])
                if role in _NOT_VENUES:
                    continue
                if role in door_locks.BARRED_KINDS and not own:
                    continue
                low = (rname or "").lower()
                if not role and any(low.startswith(w) for w in _NOT_VENUE_NAMES):
                    continue
                out.append({"id": rid, "name": rname, "kind": "room",
                            "structure": struct, "structure_name": sname,
                            "group": "here", "own": own,
                            "council": role == "council"})
                seen.add(rid)
    # the seat town's public venues
    try:
        from db import clergy_gen, location_chain as _lc_v
        anchor = lord_room or locs.get(pid)
        county = ((_lc_v.county_of_location(conn, anchor)
                   or clergy_gen._county_above(conn, anchor))
                  if anchor else None)
        town = clergy_gen._county_town(conn, county) if county else None
        if town:
            subs = clergy_gen._structures_of(conn, town[0])
            for sub, kind in _PUBLIC_SUBS.items():
                for sid in subs.get(sub, []):
                    ent = _entrance(conn, sid)
                    if not ent or ent[0] in seen:
                        continue
                    srow = _one(conn, "MATCH (s:LocationNode {id: $i}) "
                                      "RETURN s.name", {"i": sid})
                    sname = (srow[0] if srow else "") or sub
                    out.append({"id": ent[0], "name": f"{sname}: {ent[1]}",
                                "kind": kind, "structure": sid,
                                "structure_name": sname, "group": "town",
                                "own": False, "council": False})
                    seen.add(ent[0])
    except Exception as exc:
        print(f"[appointment] town venues skipped: {exc}")
    return out


def _entrance(conn, struct_id):
    """(room id, room name) of a structure's entrance room."""
    try:
        import move_engine
        rid = move_engine.entrance_room_of(struct_id)
    except Exception:
        rid = None
    if not rid:
        row = _one(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->"
                         "(r:LocationNode) WHERE r.type = 'Room' "
                         "RETURN r.id ORDER BY r.z_level, r.id",
                   {"s": struct_id})
        rid = row[0] if row else None
    if not rid:
        return None
    nrow = _one(conn, "MATCH (r:LocationNode {id: $i}) RETURN r.name",
                {"i": rid})
    return rid, (nrow[0] if nrow else "") or ""


# ---------------------------------------------------------------------------
# invitees
# ---------------------------------------------------------------------------

def _is_guard(roles):
    return any(str(r).lower() in ("guard", "guard sergeant", "gate guard",
                                  "captain of the guard", "watch sergeant")
               for r in (roles or []))


def list_invitees(conn):
    """The souls the lord KNOWS (the PagePicker's own circles, 'court' and
    'known', through the same server query) who stand where he does."""
    import player_api
    from db import location_chain, valet_engine
    pid = _player_id(conn)
    locs = _locations()
    lord_room = locs.get(pid)
    lord_anchor = (location_chain.place_of_location(conn, lord_room)
                   if lord_room else None)
    rows, order = {}, []
    for group in ("court", "known", "council"):
        try:
            payload = player_api.player_circle(group)
        except Exception as exc:
            print(f"[appointment] circle {group} skipped: {exc}")
            continue
        for r in payload.get("rows") or []:
            cid = r.get("id")
            if not cid or cid == pid or r.get("deceased"):
                continue
            if cid not in rows:
                rows[cid] = r
                order.append(cid)
    councillors = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
              "RETURN c.id", {"p": pid})}
    lodged_cids = set()
    _lodged_anchors = (location_chain.drama_forts(conn, lord_room)
                       if lord_room else ([lord_anchor] if lord_anchor else ()))
    if _lodged_anchors:
        try:
            from db import guests as _guests
            for _anch in _lodged_anchors:
                for g in _guests.lodged_at(conn, _anch) or ():
                    gcid = g.get("cid") if isinstance(g, dict) else str(g or "")
                    if not gcid or gcid == pid:
                        continue
                    lodged_cids.add(gcid)
                    if gcid not in rows:
                        grow = _one(conn, "MATCH (c:Character {id: $i}) "
                                          "WHERE coalesce(c.is_dead, false) = false "
                                          "RETURN c.name, c.roles", {"i": gcid})
                        if grow:
                            rows[gcid] = {"id": gcid, "name": grow[0] or "someone",
                                          "roles": list(grow[1] or [])}
                            order.append(gcid)
        except Exception:
            pass
    try:
        bound = valet_engine.bound_servants_of(conn, order, pid)
    except Exception:
        bound = set()
    from db import lieges as _lieges
    _tiers = _lieges.top_tiers_of(conn, order)
    _same_place = {}
    out = []
    for cid in sorted(order, key=lambda c: (rows[c].get("name") or "", c)):
        r = rows[cid]
        loc = locs.get(cid)
        if not loc:
            lrow = _one(conn, "MATCH (c:Character {id: $i})-[:LOCATED_IN]->"
                              "(l:LocationNode) RETURN l.id ORDER BY l.id",
                        {"i": cid})
            loc = lrow[0] if lrow else None
        if cid not in lodged_cids:
            if not loc or not lord_room:
                continue
            if loc not in _same_place:
                _same_place[loc] = location_chain.with_each_other(conn, loc, lord_room)
            if not _same_place[loc]:
                continue
        guard = _is_guard(r.get("roles"))
        out.append({"id": cid, "name": r.get("name") or "someone",
                    "roles": (["Ruler", _tiers[cid]] if _tiers.get(cid) else [])
                             + _lieges.strip_title_roles(r.get("roles") or []),
                    "obeys": cid in bound or guard,
                    "councillor": cid in councillors})
    return out


# ---------------------------------------------------------------------------
# hops (the word's journey)
# ---------------------------------------------------------------------------

def _hops(conn, cid, lord_room, appt_id, locations):
    """Rooms between her and the lord, walked with idle_engine._first_step -
    travel_api._hops_to_muster's count, from her room to his. With no door
    path to follow, the same crc32 stagger."""
    from db import idle_engine as ie
    cur = locations.get(cid)
    hops = 0
    reached = bool(cur) and cur == lord_room
    while cur and lord_room and not reached and hops < RUNNER_HOPS_CAP:
        step = ie._first_step(conn, cur, lord_room)
        if not step:
            break
        cur = step
        hops += 1
        reached = cur == lord_room
    if not reached and hops < RUNNER_HOPS_CAP:
        h = zlib.crc32(f"{cid}|{appt_id}|runner".encode())
        hops = 2 + h % 5
    return max(RUNNER_HOPS_MIN, hops)


# ---------------------------------------------------------------------------
# the ask
# ---------------------------------------------------------------------------

def in_place(where):
    """'in the Solar' / 'in The Red Lion' - a venue as a place phrase."""
    where = (where or "").strip()
    if not where:
        return "at a place they named"
    return f"in {where}" if where.lower().startswith("the ") \
        else f"in the {where}"


def summons_ask(s):
    """PROMPT TEXT (orchestrator, 2026-10-11). The idle summons lane's ask
    for an appointment, in the ride ask's register: facts only - who asks,
    where, when, who else is asked, and the matter in the lord's OWN words
    (his input, quoted, never an example line). It does not tell her how to
    answer; IDLE_SUMMONS_STATIC owns that. No conn, no Kuzu: the lane runs
    off-thread on the note `create` wrote."""
    a = s.get("appt") or {}
    who = s.get("principal_name") or "Your lord"
    others = [n for n in (a.get("others") or []) if n]
    ask = (f"{who} asks you to meet them {in_place(a.get('where'))}, "
           f"{a.get('when') or 'at an hour they named'}.")
    if others:
        ask += (f" They have asked {', '.join(others[:-1])} and {others[-1]}"
                if len(others) > 1 else f" They have asked {others[0]}") \
            + " to the same meeting."
    else:
        ask += " You are the only one asked."
    purpose = (a.get("purpose") or "").strip()
    if purpose:
        ask += f" The matter, as they put it: \"{purpose}\""
    return ask


def attendee_line(facts):
    """PROMPT TEXT (orchestrator, 2026-10-11): the volatile line a soul who
    said yes to the lord's meeting carries in every talk from that moment
    until it is over (main.py, beside A WORD YOU GAVE YOURSELF) - so asked
    about it the evening before, she knows what he means. A fact she holds,
    not a stage direction: what she agreed to, where, which day and hour,
    with whom, and the matter in his words. Empty when there is nothing."""
    if not facts:
        return ""
    from scene_context import clock_str
    others = [n for n in (facts.get("others") or []) if n]
    line = (f"AN APPOINTMENT YOU KEEP — you told {facts.get('lord_name') or 'the lord'} "
            f"you would meet them {in_place(facts.get('venue'))} "
            f"{facts.get('day_words') or 'today'} at "
            f"{clock_str(int(facts.get('hour') or 0))}")
    if others:
        line += f", with {', '.join(others)}"
    line += "."
    purpose = (facts.get("purpose") or "").strip()
    if purpose:
        line += f" The matter, as they put it: \"{purpose}\""
    return line + "\n"


# ---------------------------------------------------------------------------
# create / list / cancel
# ---------------------------------------------------------------------------

def _clashes(conn, abs_min, dur, venue, invitee_rows):
    """Warnings, never refusals: the council's hours (Mon/Wed 09:00-11:00),
    the moot (Fri), and the council room itself."""
    from db import council_session as cs
    out = []
    d = de.date_of_abs(abs_min)
    m = abs_min % 1440
    wd = d.weekday()
    end = m + dur
    councillors = [r for r in invitee_rows if r.get("councillor")]
    if wd in cs.COUNCIL_DAYS:
        lo = cs.COUNCIL_HOUR * 60
        hi = lo + cs.COUNCIL_DURATION_MIN
        if m < hi and end > lo:
            if councillors:
                out.append({"kind": "council_sitting",
                            "who": [r["id"] for r in councillors],
                            "message": "The council sits at this hour; "
                                       "councillors asked will be sent for "
                                       "by the council first."})
            if venue.get("council"):
                out.append({"kind": "council_room",
                            "message": "The council sits in this room at "
                                       "this hour."})
    try:
        from db import moot_session as ms
        if wd in cs.MOOT_DAYS:
            lo = ms.MOOT_HOUR * 60
            hi = lo + ms.MOOT_DURATION_MIN
            if m < hi and end > lo:
                if councillors or venue.get("council"):
                    out.append({"kind": "moot",
                                "who": [r["id"] for r in councillors],
                                "message": "The lord's moot sits at this "
                                           "hour."})
    except Exception:
        pass
    return out


def _view(conn, node, now_abs, full=False):
    det = node["detail"]
    answers = det.get("answers") or {}
    lines = det.get("answer_lines") or {}
    word = det.get("word_at") or {}
    names = det.get("names") or {}
    raw_obeys = det.get("obeys") or []
    obeys = (
        {k for k, v in raw_obeys.items() if v}
        if isinstance(raw_obeys, dict)
        else set(raw_obeys)
    )
    inv = []
    for cid in det.get("invitees") or []:
        w = word.get(cid)
        known = cid in answers and w is not None and int(w) <= now_abs
        row = {"cid": cid, "name": names.get(cid) or _name_of(conn, cid),
               "obeys": cid in obeys,
               "answer": answers.get(cid) if known else "sent"}
        if known and lines.get(cid):
            row["line"] = lines[cid]
        if full and cid in (det.get("arrived") or {}):
            row["arrived"] = det["arrived"][cid]
        inv.append(row)
    d = de.date_of_abs(node["abs"])
    return {"id": node["id"], "type": node.get("type", "appointment"),
            "state": node["state"],
            "abs_minute": node["abs"], "date": d.isoformat(),
            "minute": node["abs"] % 1440, "duration_min": node["dur"],
            "venue": {"id": node["room_id"], "name": node["room_name"],
                      "structure_name":
                      (det.get("venue") or {}).get("structure_name", "")},
            "purpose": det.get("purpose") or "", "door": det.get("door") or "",
            "invitees": inv}


class CreateBody(BaseModel):
    invitees: list[str]
    venue_id: str
    date: str
    minute: int
    duration_min: int = 60
    purpose: str = Field(default="", max_length=APPT_PURPOSE_MAX)
    door: str = "page"


def _bad(reason, message, code=422):
    raise HTTPException(status_code=code,
                        detail={"reason": reason, "message": message})


def create(conn, body):
    """Validate, mint the node, issue the asks AT ONCE. -> the appointment."""
    import world_clock
    from db import idle_engine as ie
    pid = _player_id(conn)
    if not pid:
        _bad("no_player", "no lord", 404)
    now = de.now_abs(conn)
    try:
        day = _dt.date.fromisoformat(body.date)
    except (TypeError, ValueError):
        _bad("bad_date", "The day is not a date.")
    if not (0 <= int(body.minute) < 1440):
        _bad("bad_minute", "The hour is not an hour of the day.")
    at = day.toordinal() * 1440 + int(body.minute)
    if at <= now:
        _bad("past", "That hour has already gone by.")
    if at > now + APPT_HORIZON_DAYS * 1440:
        _bad("too_far", "That is more than four weeks away.")
    dur = max(15, min(240, int(body.duration_min or 60)))
    if body.door not in ("page", "desk"):
        _bad("bad_door", "The door is the page or the desk.")
    if world_clock.household_night(day, int(body.minute)):
        _bad("household_night", "The household is abed at that hour.")
    ids = list(dict.fromkeys(body.invitees or []))
    if not ids:
        _bad("no_invitees", "Nobody is asked.")
    if len(ids) > APPT_MAX_INVITEES:
        _bad("too_many", "Too many are asked.")
    venues = {v["id"]: v for v in list_venues(conn)}
    venue = venues.get(body.venue_id)
    if not venue:
        _bad("bad_venue", "That is not a place he can receive them.")
    pool = {r["id"]: r for r in list_invitees(conn)}
    missing = [c for c in ids if c not in pool]
    if missing:
        _bad("bad_invitee", "Someone asked is not within reach.")
    rows = [pool[c] for c in ids]
    obeys = [r["id"] for r in rows if r["obeys"]]
    lord_name = _name_of(conn, pid)
    appt_id = f"appt_{uuid.uuid4().hex[:12]}"
    fort = _fort_of(conn, venue["id"]) or _fort_of(
        conn, _locations().get(pid)) or ""
    det = {"invitees": ids, "answers": {}, "answered_at": {},
           "answer_lines": {}, "word_at": {}, "arrived": {},
           "purpose": (body.purpose or "").strip(), "door": body.door,
           "obeys": obeys, "names": {r["id"]: r["name"] for r in rows},
           "councillors": [r["id"] for r in rows if r["councillor"]],
           "venue": {"id": venue["id"], "name": venue["name"],
                     "structure": venue["structure"],
                     "structure_name": venue["structure_name"],
                     "kind": venue["kind"]},
           "called": {}, "skipped": {}, "absent": {}, "created_at": now}
    for cid in obeys:
        det["answers"][cid] = "yes"
        det["answered_at"][cid] = now
        det["word_at"][cid] = now
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $descr, "
        "type: 'appointment', fort_id: $fort, room_id: $room, "
        "room_name: $rn, subject_id: $pid, target_id: '', thread_id: '', "
        "template_key: 'appointment', state: 'scheduled', juiciness: 0, "
        "is_public: false, abs_minute: $at, duration_min: $dur, "
        "created_date: $today, rumor_t0: -1, detail: $detail})",
        {"id": appt_id, "descr": f"The lord's meeting in the "
                                 f"{venue['name']}.",
         "fort": fort, "room": venue["id"], "rn": venue["name"], "pid": pid,
         "at": at, "dur": dur, "today": de.date_of_abs(now),
         "detail": json.dumps(det)})
    when = when_text(at, now)
    for r in rows:
        if r["id"] in obeys:
            continue
        others = [x["name"] for x in rows if x["id"] != r["id"]]
        ie._note(r["id"])["summons"] = {
            "kind": "appointment", "errand_id": None, "principal_cid": pid,
            "principal_name": lord_name, "page_name": None, "line": None,
            "appt": {"id": appt_id, "where": venue["name"], "when": when,
                     "others": others, "purpose": det["purpose"]},
            "asked_min": now}
    out = _view(conn, _node(conn, appt_id), now)
    out["warnings"] = _clashes(conn, at, dur, venue, rows)
    return out


def cancel(conn, appt_id):
    node = _node(conn, appt_id)
    if not node:
        _bad("not_found", "No such meeting.", 404)
    if node["state"] not in LIVE_STATES:
        _bad("not_live", "That meeting is over.", 409)
    now = de.now_abs(conn)
    _finish(conn, node, "cancelled", now, _locations())
    return _view(conn, _node(conn, appt_id), now)


# ---------------------------------------------------------------------------
# the answer
# ---------------------------------------------------------------------------

def on_answer(conn, appt_id, cid, accepted, line, now_min, locations=None):
    """An invitee's answer from the summons lane. NO TOAST: nothing is
    appended to any event feed; the answer, its minute, her line and
    word_at = answered + hops are stored on the node."""
    node = _node(conn, appt_id)
    if not node or node["state"] not in LIVE_STATES:
        return False
    with _LOCK:
        node = _node(conn, appt_id)
        det = node["detail"]
        if cid not in (det.get("invitees") or []) \
                or cid in (det.get("answers") or {}):
            return False
        locs = locations if locations is not None else _locations()
        pid = node["subject"]
        hops = _hops(conn, cid, locs.get(pid), appt_id, locs)
        det.setdefault("answers", {})[cid] = "yes" if accepted else "no"
        det.setdefault("answered_at", {})[cid] = int(now_min)
        det.setdefault("word_at", {})[cid] = int(now_min) + hops
        line = (line or "").strip()
        if line:
            det.setdefault("answer_lines", {})[cid] = line
        _save_detail(conn, appt_id, det)
        try:
            from db import idle_engine as ie
            _word_ticks[(appt_id, cid)] = ie._pulse_tick["n"] + hops
        except Exception:
            pass
    return True


# THE WORD ON A FROZEN CLOCK (travel_api._runner_ticks precedent). The clock
# moves only when the lord does; a lord who books a meeting and stands
# reading the calendar would otherwise see "sent for" forever, since
# word_at is a clock minute. Each answer also gets a pulse-tick deadline;
# whichever comes first reveals it. In memory only: on a reload the stored
# word_at stands, which is the clock's honest answer.
_word_ticks = {}            # (appt_id, cid) -> pulse tick the word lands


def settle_words(conn, now_min):
    """Pull word_at back to now for every answer whose pulse deadline has
    passed. Called by the readers (the calendar, the appointment list)."""
    if not _word_ticks:
        return
    try:
        from db import idle_engine as ie
        tick = ie._pulse_tick["n"]
    except Exception:
        return
    due = [k for k, t in list(_word_ticks.items()) if tick >= t]
    for appt_id, cid in due:
        _word_ticks.pop((appt_id, cid), None)
        with _LOCK:
            node = _node(conn, appt_id)
            if not node:
                continue
            det = node["detail"]
            wa = det.get("word_at") or {}
            if cid in wa and int(wa[cid]) > int(now_min):
                wa[cid] = int(now_min)
                _save_detail(conn, appt_id, det)


# ---------------------------------------------------------------------------
# the call, the hour, the lapse
# ---------------------------------------------------------------------------

def _lift(conn, cid, venue, now):
    """Release this soul's order and walk IF they are the appointment's."""
    from db import order_engine as oe
    from db import idle_engine as ie
    try:
        rec = oe.active_order(conn, cid, now)
        if rec and rec.get("room") == venue:
            oe.clear(conn, cid)
    except Exception as exc:
        print(f"[appointment] order not lifted for {cid}: {exc}")
    g = (ie._notes.get(cid) or {}).get("goto")
    if g and venue in (g.get("dest"), g.get("final")):
        ie._notes[cid].pop("goto", None)


def _withdraw_asks(appt_id, ids):
    from db import idle_engine as ie
    for cid in ids:
        s = (ie._notes.get(cid) or {}).get("summons")
        if s and s.get("kind") == "appointment" \
                and (s.get("appt") or {}).get("id") == appt_id:
            ie._notes[cid].pop("summons", None)


def _finish(conn, node, state, now=None, locs=None):
    if isinstance(node, str):
        node = _node(conn, node)
    if not node:
        return
    if now is None:
        now = de.now_abs(conn)
    if locs is None:
        locs = _locations()
    det = node["detail"]
    venue = node["room_id"]
    _withdraw_asks(node["id"], det.get("invitees") or [])
    for cid in list(det.get("called") or {}):
        _lift(conn, cid, venue, now)
    if state == "lapsed" and det.get("kind") == "town_supper":
        # THE TOWN'S SUPPER WENT AHEAD WITHOUT HIM (inn-arrival W7): a small slight to the head,
        # nobody else; none at all when he sat down at it. Not the meeting's no-show law below.
        try:
            from db import town_welcome as _tw
            _tw.supper_lapsed(conn, node, det, now)
        except Exception as exc:
            print(f"[appointment] town supper lapse skipped: {exc}")
    elif state == "lapsed" and node.get("type") not in ("swearing", "coronation"):
        pid = node["subject"]
        came = [c for c in (det.get("invitees") or [])
                if det.get("answers", {}).get(c) == "yes"
                and (c in (det.get("arrived") or {})
                     or locs.get(c) == venue)]
        from db import idle_engine as ie
        # L3435: a servant or guard who OBEYED the call was doing her duty,
        # not keeping a tryst: no slight is recorded for her.
        _raw_ob = det.get("obeys") or []
        _obeyed = ({k for k, v in _raw_ob.items() if v}
                   if isinstance(_raw_ob, dict) else set(_raw_ob))
        for cid in came:
            if cid in _obeyed:
                continue
            try:
                ie._write_event_memory(
                    conn, cid, f"{_name_of(conn, cid)} came to the "
                               f"{node['room_name']} when the lord asked it, "
                               f"and the lord did not come.", now)
                de._bump_edge(conn, cid, pid, "OPINION_OF", NOSHOW_OPINION)
            except Exception as exc:
                print(f"[appointment] no-show not recorded for {cid}: {exc}")
        det["noshow"] = [c for c in came if c not in _obeyed]
        for cid in det.get("invitees") or []:
            if det.get("answers", {}).get(cid) == "yes" and cid not in came:
                det.setdefault("absent", {}).setdefault(
                    cid, (det.get("skipped") or {}).get(cid) or "did not come")
    det.pop("paused_in_room", None)
    det["ended_at"] = now
    _save_detail(conn, node["id"], det)
    _set_state(conn, node["id"], state)
    if node.get("type") == "knighting":
        if state == "lapsed":
            try:
                from db import knights_make as _km
                _km.on_ceremony_lapsed(conn, node, now)
            except Exception as exc:
                print(f"[appointment] knighting lapse hook skipped: {exc}")
        elif state == "cancelled":
            try:
                from db import guests as _guests
                _guests.close(conn, node["id"])
            except Exception:
                pass
    elif node.get("type") in ("swearing", "coronation"):
        if state == "lapsed":
            try:
                from db import swearing as _sw
                _sw.close(conn, node["id"], mechanical=True)
            except Exception as exc:
                print(f"[appointment] swearing lapse hook skipped: {exc}")
        elif state == "cancelled":
            try:
                from db import guests as _guests
                _guests.close(conn, node["id"])
            except Exception:
                pass


finish = _finish


def _call_one(conn, node, cid, now, locs):
    """The council's two halves: give_order (HOLD) + send_to (LEGS) with the
    instant first step. -> 'called' | 'retry' | a skip reason string."""
    from db import order_engine as oe
    from db import idle_engine as ie
    venue, vname = node["room_id"], node["room_name"]
    rec = oe.active_order(conn, cid, now)
    if rec and not (rec.get("kind") == "goto" and rec.get("room") == venue) \
            and (not rec.get("by") or rec.get("by") != cid):
        # the council's (no `by`) or another hand's order blocks; her OWN
        # resolve (self-order, by == her) gives way to the lord's meeting
        return "under another order"
    if locs.get(cid) != venue and oe.in_players_parley(cid):
        return "retry"          # the lord's talk comes first
    end = node["abs"] + node["dur"] + _grace_of(node)
    minutes = max(10, end - now)
    try:
        oe.give_order(conn, cid, "goto", venue, vname, minutes, now,
                      by_cid=node["subject"])
    except Exception as exc:
        print(f"[appointment] order failed for {cid}: {exc}")
        return "order failed"
    if locs.get(cid) == venue:
        return "called"
    from db import location_chain
    fort = (node["fort_id"] or _fort_of(conn, venue)
            or location_chain.place_of_location(conn, venue) or "")
    name = _name_of(conn, cid)
    if not ie._PUMP_LOCK.acquire(timeout=0.25):
        oe.clear(conn, cid)
        return "retry"
    try:
        verdict = ie.send_to(conn, fort, cid, name, venue, vname, locs, now,
                             why="the lord's appointment")
        g = (ie._notes.get(cid) or {}).get("goto")
        if g:
            g["last_step_min"] = now - 1
            g["last_step_tick"] = ie._pulse_tick["n"] - 1
            try:
                ie._advance_gotos(conn, fort, locs, [], _player_id(conn), [], now)
            except Exception as exc:
                print(f"[appointment] first step skipped: {exc}")
    finally:
        ie._PUMP_LOCK.release()
    print(f"[appointment] {name} sent for: {verdict}")
    return "called"


def _force_settle(conn, node, det, now):
    """At the hour anyone still weighing the ask answers by the die - the
    same regard-weighted brain the lane's understudy uses."""
    from db import idle_engine as ie
    pid = node["subject"]
    guest_lookup = {}
    if node.get("type") in ("knighting", "swearing", "coronation"):
        try:
            from db import guests as _guests
            gst = (_guests.load_state(conn) or {}).get("guests") or {}
            for g in gst.values():
                if str(g.get("event_id") or "") == str(node["id"]) and g.get("cid"):
                    guest_lookup[str(g["cid"])] = g.get("status") or ""
        except Exception:
            guest_lookup = {}
    for cid in det.get("invitees") or []:
        if cid in (det.get("answers") or {}):
            continue
        if cid in guest_lookup:
            gst_status = guest_lookup[cid]
            yes = gst_status in ("accepted", "riding", "arrived")
        else:
            rel = {"opinion": ie._rel_score(conn, cid, pid, "OPINION_OF"),
                   "trust": ie._rel_score(conn, cid, pid, "TRUST_OF"),
                   "fear": ie._rel_score(conn, cid, pid, "FEAR_OF")}
            yes = ie.summons_answer(rel, cid, f"appt|{node['id']}")
        det.setdefault("answers", {})[cid] = "yes" if yes else "no"
        det.setdefault("answered_at", {})[cid] = now
        det.setdefault("word_at", {})[cid] = now
    _withdraw_asks(node["id"], det.get("invitees") or [])


def _advance_node(conn, node, now, locs):
    st, at, dur = node["state"], node["abs"], node["dur"]
    grace = _grace_of(node)
    lapse_at = (
        at + dur + grace
        if node.get("type") in ("swearing", "coronation")
        else at + grace
    )
    if now < at - APPT_CALL_LEAD_MIN:
        return None
    if node.get("type") in ("swearing", "coronation"):
        try:
            from db import swearing as _sw
            if _sw.postpone_if_incapable(conn, node["id"], now):
                return {"id": node["id"], "state": "pending"}
        except Exception:
            pass
    if st == "scheduled" and now >= lapse_at:
        _finish(conn, node, "lapsed", now, locs)        # the clock leapt it
        return {"id": node["id"], "state": "lapsed"}
    with _LOCK:
        node = _node(conn, node["id"])
        if not node or node["state"] not in LIVE_STATES:
            return None
        det = node["detail"]
        st = node["state"]
        dirty = False
        if st == "scheduled":
            _set_state(conn, node["id"], "gathering")
            st = "gathering"
            dirty = True
        if now >= at:
            before = dict(det.get("answers") or {})
            _force_settle(conn, node, det, now)
            dirty = dirty or before != det.get("answers")
        # the call: every yes not yet sent for
        to_call = [cid for cid in det.get("invitees") or []
                   if det.get("answers", {}).get(cid) == "yes"
                   and cid not in (det.get("called") or {})]
        if dirty:
            _save_detail(conn, node["id"], det)
    # The lock is NEVER held across a call into order_engine (module law).
    results = [(cid, _call_one(conn, node, cid, now, locs)) for cid in to_call]
    with _LOCK:
        node = _node(conn, node["id"])
        if not node or node["state"] not in LIVE_STATES:
            return None
        det = node["detail"]
        st = node["state"]
        dirty = False
        for cid, res in results:
            if res == "called":
                det.setdefault("called", {})[cid] = now
                (det.get("skipped") or {}).pop(cid, None)
                dirty = True
            elif res != "retry" and det.setdefault("skipped", {}).get(cid) != res:
                det["skipped"][cid] = res
                dirty = True
        for cid in det.get("invitees") or []:
            if det.get("answers", {}).get(cid) == "yes" \
                    and locs.get(cid) == node["room_id"] \
                    and cid not in (det.get("arrived") or {}):
                det.setdefault("arrived", {})[cid] = now
                dirty = True
        if dirty:
            _save_detail(conn, node["id"], det)
    node = _node(conn, node["id"])
    if not node:
        return None
    st = node["state"]
    det = node["detail"]
    if det.get("kind") == "town_supper":
        # THE TOWN'S SUPPER (inn-arrival W7, db/town_welcome): the lord at the board is fed once;
        # a board he sat down at ends resolved at its grace, never lapsed into a slight.
        try:
            from db import town_welcome as _tw
            if _tw.supper_attend(conn, node, now, locs):
                node = _node(conn, node["id"]) or node
                st, det = node["state"], node["detail"]
        except Exception as exc:
            print(f"[appointment] town supper attendance skipped: {exc}")
        if det.get("fed") and st == "gathering" and now >= at + min(grace, dur):
            _finish(conn, node, "resolved", now, locs)
            return {"id": node["id"], "state": "resolved"}
    if node.get("type") == "knighting":
        if det.get("dubbed"):
            if st != "resolved":
                _finish(conn, node, "resolved", now, locs)
            return {"id": node["id"], "state": "resolved"}
        if now >= at + grace:
            _finish(conn, node, "lapsed", now, locs)
            return {"id": node["id"], "state": "lapsed"}
        if locs.get(node["subject"]) != node["room_id"]:
            if det.pop("paused_in_room", None) is not None:
                _save_detail(conn, node["id"], det)
            if st == "open":
                _set_state(conn, node["id"], "gathering")
                return {"id": node["id"], "state": "gathering"}
        return {"id": node["id"], "state": st}
    if node.get("type") in ("swearing", "coronation"):
        if det.get("closed") or det.get("phase") == "done":
            if st != "resolved":
                _finish(conn, node, "resolved", now, locs)
            return {"id": node["id"], "state": "resolved"}
        if now >= at + dur + grace:
            try:
                from db import swearing as _sw
                if _sw.postpone_if_incapable(conn, node["id"], now):
                    return {"id": node["id"], "state": "pending"}
            except Exception:
                pass
            _finish(conn, node, "lapsed", now, locs)
            return {"id": node["id"], "state": "lapsed"}
        return {"id": node["id"], "state": st}
    if st == "open" and now >= at + dur:
        _finish(conn, node, "resolved", now, locs)
        return {"id": node["id"], "state": "resolved"}
    if st == "gathering" and now >= at + min(grace, dur):
        _finish(conn, node, "lapsed", now, locs)
        return {"id": node["id"], "state": "lapsed"}
    return {"id": node["id"], "state": st}


def call_due(conn, now_min, locations=None, events=None):
    """The clock's hook (drama_engine.on_tick, beside the council's call).
    Idempotent: a soul already sent for is not sent again."""
    if conn is None:
        return []
    out = []
    for aid in _live_ids(conn):
        node = _node(conn, aid)
        if not node:
            continue
        locs = locations if locations is not None else _locations()
        try:
            r = _advance_node(conn, node, int(now_min), locs)
            if r:
                out.append(r)
        except Exception as exc:
            print(f"[appointment] {aid} not advanced: {exc}")
    return out


on_tick = call_due


def on_parley_closed(conn, appt_id=None, now_min=None, locations=None, pause_room=None):
    """Handle a parley closing on an open appointment or knighting ceremony.
    Edge Guard 8: an undubbed 'knighting' ceremony within its 2-hour grace
    returns to 'gathering' so re-entering the hall resumes it; past grace it
    lapses. When `pause_room` is given (e.g. from `post_parley_leave`), stamps
    `paused_in_room` so `room_view` does not immediately re-seed the parley
    while the lord stands in that same room."""
    now = int(now_min if now_min is not None else de.now_abs(conn))
    locs = locations if locations is not None else _locations()
    ids = [appt_id] if appt_id else [
        r[0] for r in _rows(
            conn,
            "MATCH (e:EventNode) WHERE e.type IN ['appointment', 'knighting'] "
            "AND e.state = 'open' RETURN e.id ORDER BY e.id",
        )
    ]
    out = None
    for aid in ids:
        node = _node(conn, aid)
        if not node or node["state"] != "open":
            continue
        det = node["detail"]
        if node.get("type") == "knighting" and not det.get("dubbed"):
            if now < node["abs"] + _grace_of(node):
                if pause_room and str(pause_room) == str(node["room_id"]):
                    det["paused_in_room"] = str(pause_room)
                    _save_detail(conn, node["id"], det)
                _set_state(conn, node["id"], "gathering")
                out = {"id": node["id"], "state": "gathering"}
            else:
                _finish(conn, node, "lapsed", now, locs)
                out = {"id": node["id"], "state": "lapsed"}
        else:
            node = _settle_supper(conn, node, now, locs)
            _finish(conn, node, "resolved", now, locs)
            out = {"id": node["id"], "state": "resolved"}
    return out


# ---------------------------------------------------------------------------
# the room: payload, the auto-open, the late arrivals
# ---------------------------------------------------------------------------

def _present(node, locs, room=None):
    det = node["detail"]
    room = room or node["room_id"]
    return [c for c in det.get("invitees") or []
            if det.get("answers", {}).get(c) == "yes"
            and locs.get(c) == room]


def room_view(conn, player_room, locs, now_min, parley_members):
    """For main's /api/room. -> (payload | None, seed | None, late [cid]).
    `seed` = {id, cids, names} when the meeting should open NOW (the caller
    seeds the parley, then calls mark_open); `late` = attendees to admit to a
    parley already open on this meeting."""
    ids = [r[0] for r in _rows(
        conn, "MATCH (e:EventNode) WHERE e.type IN ['appointment', 'knighting'] AND "
              "e.state IN ['gathering', 'open'] RETURN e.id ORDER BY e.id")]
    found = []      # [(node, payload, seed, late)] - only meetings HERE
    for aid in ids:
        node = _node(conn, aid)
        if not node:
            continue
        det = node["detail"]
        here = node["room_id"] == player_room
        present = _present(node, locs)
        seed, late = None, []
        if node["state"] == "open" and not parley_members:
            if node.get("type") == "knighting" and not det.get("dubbed"):
                if now_min < node["abs"] + _grace_of(node):
                    if here and player_room:
                        det["paused_in_room"] = str(player_room)
                        _save_detail(conn, node["id"], det)
                    _set_state(conn, node["id"], "gathering")
                    node["state"] = "gathering"
                else:
                    _finish(conn, node, "lapsed", now_min, locs)
                    continue
            else:
                node = _settle_supper(conn, node, now_min, locs)
                _finish(conn, node, "resolved", now_min, locs)   # the talk closed
                continue
        if not here:
            if det.pop("paused_in_room", None) is not None:
                _save_detail(conn, node["id"], det)
            continue
        paused = bool(
            node.get("type") == "knighting"
            and det.get("paused_in_room") == player_room
        )
        cand_cid = ""
        if node.get("type") == "knighting":
            cand_cid = str(node.get("target") or det.get("candidate_cid") or "")
        cand_ok = (not cand_cid) or (cand_cid in present)
        if node["state"] == "gathering" and here and not parley_members \
                and not paused \
                and node["abs"] <= now_min < node["abs"] + _grace_of(node) \
                and present and cand_ok:
            ordered = (
                [cand_cid] + [c for c in present if c != cand_cid]
                if cand_cid and cand_cid in present
                else list(present)
            )
            seed = {"id": aid, "type": node["type"], "cids": ordered,
                    "names": [det.get("names", {}).get(c) or _name_of(conn, c)
                              for c in ordered]}
        elif node["state"] == "open" and here and parley_members:
            late = [c for c in present if c not in parley_members]
        word = det.get("word_at") or {}
        ans = det.get("answers") or {}
        payload = {
            "id": aid, "type": node["type"], "here": here, "state": node["state"],
            "opens_abs": node["abs"], "ends_abs": node["abs"] + node["dur"],
            "venue": {"id": node["room_id"], "name": node["room_name"]},
            "attendees": [{"cid": c, "name": det.get("names", {}).get(c) or ""}
                          for c in present],
            "invitees": [
                {"cid": c, "name": det.get("names", {}).get(c) or "",
                 "answer": (ans.get(c) if c in ans and word.get(c) is not None
                            and int(word[c]) <= now_min else "sent")}
                for c in det.get("invitees") or []]}
        found.append((node, payload, seed, late))
    if not found:
        return None, None, []
    # several here: the one whose window holds now, else the earliest
    found.sort(key=lambda f: (
        not (f[0]["abs"] <= now_min <= f[0]["abs"] + f[0]["dur"]),
        f[0]["abs"], f[0]["id"]))
    return found[0][1], found[0][2], found[0][3]


def mark_open(conn, appt_id, now_min):
    node = _node(conn, appt_id)
    if not node or node["state"] != "gathering":
        return False
    det = node["detail"]
    det.pop("paused_in_room", None)
    det["opened_at"] = int(now_min)
    _save_detail(conn, appt_id, det)
    _set_state(conn, appt_id, "open")
    # the supper's payoff: he has walked into the hall and the board opens as a parley;
    # the clock stops there, so settle the attendance now (review 2026-11-12)
    node = _node(conn, appt_id)
    if node:
        _settle_supper(conn, node, int(now_min), _locations())
    return True


def day_words(abs_min, now_abs):
    """'today' / 'tomorrow' / 'on Thursday' (within the week) / 'on Thursday
    the 12th of January' - the day of an hour, as a soul would say it."""
    d = de.date_of_abs(abs_min)
    delta = d.toordinal() - (now_abs // 1440)
    if delta <= 0:
        return "today"
    if delta == 1:
        return "tomorrow"
    if delta < 7:
        return f"on {_WEEKDAYS[d.weekday()]}"
    return (f"on {_WEEKDAYS[d.weekday()]} the {_ordinal(d.day)} of "
            f"{_MONTHS[d.month - 1]}")


def attendee_facts(conn, cid, now_min):
    """The facts a soul who said YES to the lord's meeting holds, from the
    moment she said it until the meeting is over (scheduled, gathering,
    open) - or None. The EARLIEST such meeting if there are several. Her own
    answer is hers at once; word_at only governs when the LORD learns it.
    The orchestrator writes the dialogue line (attendee_line)."""
    for aid in [r[0] for r in _rows(
            conn, "MATCH (e:EventNode) WHERE e.type IN ['appointment', 'knighting', 'swearing', 'coronation'] AND "
                  "e.state IN ['scheduled', 'gathering', 'open'] "
                  "RETURN e.id ORDER BY e.abs_minute, e.id")]:
        node = _node(conn, aid)
        det = node["detail"] if node else {}
        if not node or det.get("answers", {}).get(cid) != "yes":
            continue
        pid = node["subject"]
        return {"appointment_id": aid, "type": node["type"], "state": node["state"],
                "lord_id": pid, "lord_name": _name_of(conn, pid),
                "venue": node["room_name"],
                "when": when_text(node["abs"], now_min),
                "day_words": day_words(node["abs"], now_min),
                "hour": node["abs"] % 1440,
                "others": [det.get("names", {}).get(c) or _name_of(conn, c)
                           for c in det.get("invitees") or [] if c != cid],
                "purpose": det.get("purpose") or ""}
    return None


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

@router.get("/api/appointment/venues")
def api_venues():
    return {"venues": list_venues(_conn)}


@router.get("/api/appointment/invitees")
def api_invitees():
    return {"invitees": list_invitees(_conn)}


@router.post("/api/appointment/create")
def api_create(body: CreateBody):
    return create(_conn, body)


@router.get("/api/appointment/list")
def api_list():
    now = de.now_abs(_conn)
    settle_words(_conn, now)
    pid = _player_id(_conn)
    out = []
    for r in _rows(_conn, "MATCH (e:EventNode) WHERE e.type IN ['appointment', 'knighting', 'swearing', 'coronation'] "
                          "AND e.subject_id = $p AND e.abs_minute >= $lo "
                          "RETURN e.id ORDER BY e.abs_minute, e.id",
                   {"p": pid, "lo": now - 2 * 1440}):
        node = _node(_conn, r[0])
        if node:
            out.append(_view(_conn, node, now, full=True))
    return {"appointments": out}


class CancelBody(BaseModel):
    id: str


@router.post("/api/appointment/cancel")
def api_cancel(body: CancelBody):
    return cancel(_conn, body.id)
