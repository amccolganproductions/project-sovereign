"""
town_court.py - THE LORD HOLDS COURT IN TOWN (Living Towns, plan 7c, 2026-11-12).

WHAT THIS IS
------------
The lord's moot sits at his keep, weekly, in the Great Hall (db/moot_session.py). This is the same court
held in the HALL of a town of his own county - the Town Hall / City Hall the town hall plan raised
(db/town_hall_plan.py: a dais with the reeve's chair, benches for the petitioners) - when HE chooses, by
standing in that Hall. It is the shire's cousin (db/shire_session.py: an on-demand sitting in a town's Town
Hall, minted when the lord opens it) with the moot's cast: the REEVE chairs (as the Chancellor does at the
keep), the lord JUDGES, the town's folk with a matter come, and the hearing itself is the moot's own
(main.py's court strip: /api/moot/proceed, /api/moot/doom, /api/moot/adjourn - nothing here re-implements it).

  1. THE SITTING. `open_sitting` mints a `town_court_sitting` EventNode (one per town and day, up to
     SITTINGS_PER_DAY): the county docket's cases that BELONG to this town (a party who lives here, or the
     deed done here) split heard / read as the moot splits them; the cast (the reeve in the chair, the
     accusers, the accused, the witnesses) is set at the Hall's door and walked in, exactly as the shire's
     is (ss.place_outsiders - a KEPT PLACEMENT, recorded and undone at the rise). Unlike the keep's moot and
     the shire the Hall is NOT cleared: the town sits on the benches, and that is the point (3).
  2. WALK-UP PETITIONERS (`pass_`). While the lord stands in a Hall of his own county's town - during the
     reeve's office hours (13:00-17:00, schedule_model's 'Hearing the town's complaints') or while his court
     sits - the town's WRITTEN souls with a real grievance come to him there: the petitions machinery's own
     sources (petitions._candidates: a wrong the soul knows of and has not pressed; a debt owed to the lord),
     with the town's souls as the pool, in person (no letter: she is standing in his Hall). One at a time, by
     petitions._stage (the elbow's own walk-up), answered by the same grant / refuse chips. A soul placed in
     the Hall's entrance room IS arriving by the street door (the entrance room is the threshold); a petitioner
     whose approach does not land is withdrawn, not left to lapse on a lord who never saw her.
  3. PRESENCE MULTIPLIES A DEED (`witness_judgement`). A doom the lord gives from the chair of a court held in
     a town's Hall is a public `judgement` deed whose WITNESSES are the written souls standing in that Hall:
     each learns it first-hand and judges him by his own values (deeds.learn -> virtues.judge). The same doom
     given at the keep reaches no one but the parties. The rest of the town hears it as any public deed is
     heard - through the Word, not by a toast.

WHAT IS DELIBERATELY NOT HERE
-----------------------------
 * The castle moot and the shire are untouched. A town court's sitting is its OWN event type, so neither
   machinery ever sees it; the hearing endpoints are shared, with one rising and one deed hook in main.py.
 * No calendar entry: the moot is a fixed weekly slot, a town court is opened by the lord's presence, so
   there is nothing to schedule.
 * No prompt text, no canned voice: every spoken line is the model's, through the moot's turn.
"""
import datetime
import json
import time

from db import justice_engine as je
from db import justice_model as jm
from db import moot_session as ms
from db import shire_session as ss

EVENT_TYPE = "town_court_sitting"
EV_PREFIX = "ev_towncourt_"

SITTINGS_PER_DAY = 3            # a lord who has sat three times in one Hall in a day has sat enough
COURT_MIN = 240                 # a sitting's window: four hours from the moment he opens it
COURT_FROM_HOUR = 7             # the Hall is shut to the town at night
COURT_TO_HOUR = 20
OFFICE_FROM_HOUR = 13           # the reeve's office hours (schedule_model: 'Hearing the town's complaints')
OFFICE_TO_HOUR = 17
PETITION_FROM_HOUR = 8          # a petitioner walks up in the day
PETITION_TO_HOUR = 19
ROLL_EVERY_MIN = {"court": 60, "office": 180}      # at most one new petitioner per town per window
COURT_DIE_MULT = 2.0            # a court day widens the petitions' own dice (the town comes to a lord who sits)
SWEEP_EVERY_MIN = 15
OFFER_TTL_S = 20.0

_STRUCTS = {}                   # struct id -> the static facts of a Town Hall, or None (a building does not move)
_ROLLED = {}                    # (sid, mode, window) -> True: this window's roll was taken
_SWEPT = {"min": -10 ** 9}
_OFFERS = {}                    # sid -> (monotonic time, minute bucket, (heard, read))


def reset_memo():
    _STRUCTS.clear()
    _ROLLED.clear()
    _OFFERS.clear()
    _SWEPT["min"] = -10 ** 9


_rows = je._rows
_one = je._one


# ---------------------------------------------------------------------------
# where: the Hall of a town of the lord's own county
# ---------------------------------------------------------------------------

_INTERIOR = ["Structure", "Room", "Window", "AssetPoint"]


def _entrance_room(conn, struct):
    """The room the street door opens into (move_engine.entrance_room_of's own query): the Hall, where the
    reeve's office hours and the sheriff's post stand them."""
    row = _one(conn,
               "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}), "
               "(p)-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s) "
               "WHERE NOT p.type IN $interior AND r.type = 'Room' "
               "RETURN DISTINCT r.id ORDER BY r.id LIMIT 1",
               {"id": struct, "interior": _INTERIOR})
    return row[0] if row else ""


def _struct_facts(conn, struct):
    if struct in _STRUCTS:
        return _STRUCTS[struct]
    info = None
    try:
        row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": struct})
        try:
            blob = json.loads((row or ["{}"])[0] or "{}") or {}
        except (TypeError, ValueError):
            blob = {}
        if blob.get("charter_subcategory") in ss.HALL_SUBCATS:
            up = _one(conn, "MATCH (t:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
                            "WHERE t.type IN ['Settlement', 'Village'] RETURN t.id, t.name "
                            "ORDER BY t.id", {"id": struct})
            if up:
                from db import clergy_gen
                county = clergy_gen._county_above(conn, up[0])
                room = _entrance_room(conn, struct)
                if county and room:
                    rrow = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.name", {"r": room})
                    info = {"structure_id": struct, "settlement_id": up[0], "town_name": up[1] or "",
                            "county_id": county, "room_id": room,
                            "room_name": (rrow[0] if rrow else "") or "Hall",
                            "subcategory": blob.get("charter_subcategory")}
    except Exception as exc:
        print(f"[town-court] hall facts unread for {struct}: {exc}")
        return None                      # not memoised: try again
    _STRUCTS[struct] = info
    return info


def hall_at_room(conn, room_id):
    """The Town Hall / City Hall whose HALL (the street door's room) is `room_id`:
    {structure_id, settlement_id, town_name, county_id, room_id, room_name, subcategory, ruler_id,
    title_id, is_player}, or None. `is_player` says the county's lord is the player (only his court sits)."""
    if not room_id:
        return None
    from db import idle_engine as ie
    struct = ie._room_struct(conn, room_id)
    if not struct:
        return None
    info = _struct_facts(conn, struct)
    if not info or info["room_id"] != room_id:
        return None
    lord, title, is_player, _liege = je._county_lord(conn, info["county_id"])
    return dict(info, ruler_id=lord or "", title_id=title or "", is_player=bool(is_player))


def is_town_ev(ev_id):
    return str(ev_id or "").startswith(EV_PREFIX)


def is_moot_ev(ev_id):
    return str(ev_id or "").startswith("ev_moot_")


def event_id(settlement_id, d_ord, n=1):
    return f"{EV_PREFIX}{settlement_id}_{int(d_ord)}_{int(n)}"


# ---------------------------------------------------------------------------
# the sitting as an EventNode
# ---------------------------------------------------------------------------

_COLS = ("e.id, e.fort_id, e.abs_minute, e.duration_min, e.room_id, "
         "e.room_name, e.state, e.detail")


def _as_sitting(row):
    eid, fort_id, abs_min, dur, rid, rname, state, detail = row
    try:
        det = json.loads(detail or "{}")
    except (TypeError, ValueError):
        det = {}
    if not isinstance(det, dict):
        det = {}
    return {"id": eid, "fort_id": fort_id or "", "abs_minute": int(abs_min),
            "duration": int(dur or 0), "ends_abs": int(abs_min) + int(dur or 0),
            "room_id": rid or "", "room_name": rname or "", "state": state, "detail": det}


def sitting_of(conn, ev_id):
    row = _one(conn, f"MATCH (e:EventNode {{id: $id}}) WHERE e.type = '{EVENT_TYPE}' "
                     f"RETURN {_COLS}", {"id": ev_id})
    return _as_sitting(row) if row else None


def sittings_of(conn, settlement_id=None, state="scheduled"):
    where = f"e.type = '{EVENT_TYPE}' AND e.state = $s"
    params = {"s": state}
    if settlement_id:
        where += " AND e.fort_id = $f"
        params["f"] = settlement_id
    return [_as_sitting(r) for r in _rows(
        conn, f"MATCH (e:EventNode) WHERE {where} RETURN {_COLS} "
              f"ORDER BY e.abs_minute, e.id", params)]


def live_sitting(conn, settlement_id, now_min):
    """The sitting of this town whose window holds `now_min`, or None."""
    for s in sittings_of(conn, settlement_id):
        if s["abs_minute"] <= now_min < s["ends_abs"]:
            return s
    return None


def _save_detail(conn, ev_id, det):
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": ev_id, "d": json.dumps(det)})


def _sittings_today(conn, settlement_id, d_ord):
    return len(_rows(conn, f"MATCH (e:EventNode) WHERE e.type = '{EVENT_TYPE}' AND e.fort_id = $f "
                           f"AND e.abs_minute >= $lo AND e.abs_minute < $hi RETURN e.id ORDER BY e.id",
                     {"f": settlement_id, "lo": int(d_ord) * 1440, "hi": (int(d_ord) + 1) * 1440}))


# ---------------------------------------------------------------------------
# the docket: the county's cases that belong to this town
# ---------------------------------------------------------------------------

def _of_town(conn, case, settlement_id):
    """A case belongs to a town when the deed was done there or a party lives there."""
    if (case.get("fort_id") or "") == settlement_id:
        return True
    from db import post_engine
    for who in (case.get("accused_id"), case.get("accuser_id"), case.get("victim_id")):
        if who and post_engine.place_of_char(conn, who) == settlement_id:
            return True
    return False


def town_docket(conn, hall, now_min=None):
    """The moot's docket (the cases the lord has been told of: lord_view) restricted to this town's."""
    docket = je.moot_docket(conn, hall["county_id"], lord_view=True, now_min=now_min)
    return [k for k in docket if _of_town(conn, k, hall["settlement_id"])]


def _town_split(docket):
    """(heard, read) for the TOWN's own sitting. The lord stands in the Hall: a case of the town's
    own docket is heard before him whatever its severity (the moot's rule that his chancellor
    reads and dooms the lesser ones is for a moot held at the seat, not the town court; else a
    market theft pressed by its victim, taken by the chancellor, would never be heard here and the
    sitting would refuse to sit). The docket is already ordered (marked, severity, age)."""
    n = jm.MOOT_HEARD_PER_SITTING
    heard = list(docket[:n])
    return heard, list(docket[n:])


def _reeve_of(conn, settlement_id):
    from db import reeves
    return reeves.reeve_of(conn, settlement_id, create=True)


# ---------------------------------------------------------------------------
# may the lord hold court here, now? and what /api/room offers
# ---------------------------------------------------------------------------

def _hour(now_min):
    return (int(now_min) % 1440) // 60


def convene_check(conn, room_id, now_min):
    """{'ok': True, 'hall', 'sitting' (the open one, or None), 'd_ord'} or {'ok': False, 'reason'}.
    A town court is held ONLY with the lord standing in the Hall of a town of the county he holds, between
    seven and eight in the evening."""
    hall = hall_at_room(conn, room_id)
    if not hall:
        return {"ok": False, "reason": "No court of yours sits here."}
    if not hall["is_player"]:
        return {"ok": False, "reason": "This town is not in your county."}
    if not COURT_FROM_HOUR <= _hour(now_min) < COURT_TO_HOUR:
        return {"ok": False, "reason": "The Hall is shut; the town is abed."}
    d_ord = int(now_min) // 1440
    live = live_sitting(conn, hall["settlement_id"], now_min)
    if not live and _sittings_today(conn, hall["settlement_id"], d_ord) >= SITTINGS_PER_DAY:
        return {"ok": False, "reason": "You have sat in this Hall enough for one day."}
    return {"ok": True, "hall": hall, "sitting": live, "d_ord": d_ord}


def offer_for(conn, room_id, now_min):
    """The `town_court` field of /api/room: what the lord is shown standing in the Hall of a town of his
    county, or None. Cheap when it is not one (one memoised room -> structure read)."""
    chk = convene_check(conn, room_id, now_min)
    if not chk["ok"]:
        return None
    hall, live = chk["hall"], chk["sitting"]
    sid = hall["settlement_id"]
    now_t = time.monotonic()
    memo = _OFFERS.get(sid)
    bucket = int(now_min) // 5
    if memo and now_t - memo[0] < OFFER_TTL_S and memo[1] == bucket:
        heard, read = memo[2]
    else:
        heard_cases, read_cases = _town_split(town_docket(conn, hall, now_min))
        heard, read = len(heard_cases), len(read_cases)
        _OFFERS[sid] = (now_t, bucket, (heard, read))
    det = (live or {}).get("detail") or {}
    if live and det.get("convened"):
        heard, read = len(det.get("heard") or []), len(det.get("read") or [])
    from db import reeves
    chair = reeves.reeve_of(conn, sid, create=False)      # (a GET mints nobody; the opening does)
    names = ms._names(conn, [chair]) if chair else {}
    return {"ev_id": (live or {}).get("id") or "", "settlement_id": sid, "county_id": hall["county_id"],
            "town_name": hall["town_name"], "room_id": hall["room_id"], "room_name": hall["room_name"],
            "chair_name": names.get(chair, ""), "heard": heard, "read": read,
            "opened": bool(live), "ends_abs": (live or {}).get("ends_abs") or 0}


# ---------------------------------------------------------------------------
# opening the sitting
# ---------------------------------------------------------------------------

def open_sitting(conn, chk, now_min, locations=None):
    """OPEN the lord's court in this Hall (or find it open): mint the EventNode, split the town's docket, name
    the cast (the reeve in the chair, the parties, the witnesses), set the outsiders at the door and call them
    on their feet. A sitting the lord opened but never convened is refreshed (a matter pressed since is
    heard); one already convened is left as it is. Returns the sitting dict."""
    hall, now_min = chk["hall"], int(now_min)
    sid = hall["settlement_id"]
    locations = ms._locations() if locations is None else locations
    pid = ms._player_id(conn)
    live = chk.get("sitting")
    if live and (live["detail"] or {}).get("convened"):
        return live
    docket = town_docket(conn, hall, now_min)
    heard, read = _town_split(docket)
    chair = _reeve_of(conn, sid) or ""
    chair_name = ms._names(conn, [chair]).get(chair, "") if chair else ""
    if live:
        ev_id, det = live["id"], dict(live["detail"])
    else:
        d_ord = chk["d_ord"]
        n = _sittings_today(conn, sid, d_ord) + 1
        ev_id, det = event_id(sid, d_ord, n), {}
    det.update({"county_id": hall["county_id"], "settlement_id": sid, "town": hall["town_name"],
                "ruler_id": pid, "judge_id": pid, "chair_id": chair, "chair_name": chair_name,
                "heard": [c["id"] for c in heard], "read": [c["id"] for c in read],
                "flags": {"moot": True, "town_court": True}, "convened": False})
    room_id, room_name = hall["room_id"], hall["room_name"]
    if not live:
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: $d, type: $type, "
            "fort_id: $f, room_id: $r, room_name: $rn, subject_id: $subj, "
            "target_id: '', thread_id: '', template_key: 'town_court_sitting', "
            "state: 'scheduled', juiciness: 4, is_public: true, abs_minute: $abs, "
            "duration_min: $dur, created_date: $day, rumor_t0: 0, detail: $detail})",
            {"id": ev_id, "type": EVENT_TYPE,
             "d": f"The lord holds his court in the hall at {hall['town_name']}.",
             "f": sid, "r": room_id, "rn": room_name, "subj": chair, "abs": now_min,
             "dur": COURT_MIN, "day": datetime.date.fromordinal(now_min // 1440),
             "detail": json.dumps(det)})
        print(f"[town-court] {ev_id}: the lord holds court at {hall['town_name']}: "
              f"{len(heard)} to be heard, {len(read)} to be read out")
    sitting = {"id": ev_id, "fort_id": sid, "abs_minute": live["abs_minute"] if live else now_min,
               "duration": COURT_MIN, "ends_abs": (live["ends_abs"] if live else now_min + COURT_MIN),
               "room_id": room_id, "room_name": room_name, "state": "scheduled", "detail": det}
    if not det["heard"]:
        # NOTHING TO HEAR (an empty docket, or only the lesser matters the chancellor took, which
        # no town court dooms - /api/town_court/convene answers `no_matters` for it): the Hall is
        # simply OPENED to the town. Nobody is sent for - the cast is always the reeve in the
        # chair, and calling him off the market or his round to an empty bench would lock him
        # under a two-hour goto order for nothing.
        det.setdefault("cast", [])
        det["called"] = now_min
        _save_detail(conn, ev_id, det)
        return sitting_of(conn, ev_id)
    cast = ms.cast_of(conn, sitting)
    cids = [m["cid"] for m in cast]
    try:
        # the court hears these: their cards join the lord's docket (db/bearer.py), as the keep's call does
        from db import bearer
        bearer.release_many(conn, [f"case:{c}" for c in det["heard"] + det["read"]])
    except Exception as exc:
        print(f"[town-court] delivery holds not released: {exc}")
    prisoners = dict(det.get("prisoners") or {})
    prisoners.update(ms.bring_up_prisoners(conn, "", [m for m in cast if m["cid"] not in prisoners],
                                           now_min, locations))
    outs = dict(det.get("outsiders") or {})
    fresh = ss.place_outsiders(conn, [c for c in cids if c not in outs], room_id, now_min, locations)
    for c in prisoners:
        fresh.pop(c, None)      # a prisoner goes back to his cell, not "home" (ms.return_prisoners)
    outs.update(fresh)
    det.update({"prisoners": prisoners, "outsiders": outs, "cast": cids, "called": now_min})
    try:
        from db import council_session as cs
        out = cs.summon(conn, "", cast, room_id, room_name, now_min, locations=locations,
                        minutes=max(cs.MIN_SUMMON_MIN, sitting["ends_abs"] - now_min),
                        respect_parley=False)
        det["stuck"] = list(out.get("stuck") or [])
    except Exception as exc:
        print(f"[town-court] the summons failed: {exc}")
    _save_detail(conn, ev_id, det)
    ms._warm_cast(conn, cids)
    return sitting_of(conn, ev_id)


def mark_convened(conn, ev_id):
    s = sitting_of(conn, ev_id)
    if s:
        det = s["detail"]
        det["convened"] = True
        _save_detail(conn, ev_id, det)


# ---------------------------------------------------------------------------
# the rising
# ---------------------------------------------------------------------------

def rise(conn, sitting, now_min, locations=None, events=None, close_register=True, doom=True):
    """THE LORD'S TOWN COURT RISES. `doom` (a hearing that sat): the moot's own rising - the reeve in the chair
    dooms what the judge left undoomed, the hall's hold on the cast is lifted, the called-in outsiders go
    home. Not `doom` (a sitting the lord opened and never convened, run out its window): nothing is doomed
    behind his back - the matters stay on the docket - the cast simply go home."""
    sitting = sitting if isinstance(sitting, dict) else sitting_of(conn, sitting)
    if not sitting:
        return {"ev_id": "", "doomed": [], "released": 0}
    if doom:
        # ms.rise with the fort blank: the town has no castle roof to send the outsiders home under
        return ms.rise(conn, dict(sitting, fort_id=""), now_min, locations=locations, events=events,
                       close_register=close_register)
    det = sitting["detail"]
    ms.close(conn, sitting["id"], {"closed_abs": int(now_min), "account": "The Hall emptied."},
             now_min, close_register=close_register)
    released = 0
    try:
        from db import council_session as cs
        if sitting["room_id"]:
            released = cs.release_the_hall(conn, sitting["room_id"])
    except Exception as exc:
        print(f"[town-court] the hall was not released: {exc}")
    ms.send_home(conn, "", det.get("outsiders"), now_min, locations)
    ms.return_prisoners(conn, "", det.get("prisoners"), now_min, locations)
    print(f"[town-court] {sitting['id']} ran out its window: {released} orders spent")
    return {"ev_id": sitting["id"], "doomed": [], "released": released}


def sweep(conn, now_min, locations=None, force=False):
    """Close every town sitting whose window has run out (a lord who opened his court and walked away).
    Throttled; never touches the formal register that a hearing in progress holds."""
    now_min = int(now_min)
    if not force and 0 <= now_min - _SWEPT["min"] < SWEEP_EVERY_MIN:
        return []
    _SWEPT["min"] = now_min
    live_ev = ""
    try:
        import parley_session
        if parley_session.formal_is_court():
            live_ev = parley_session.formal_state().get("ev_id") or ""
    except Exception:
        live_ev = ""
    closed = []
    for s in sittings_of(conn):
        if s["ends_abs"] > now_min or s["id"] == live_ev:
            continue
        try:
            rise(conn, s, now_min, locations=locations, close_register=False,
                 doom=bool(s["detail"].get("convened")))
            closed.append(s["id"])
        except Exception as exc:
            print(f"[town-court] {s['id']} could not be closed: {exc}")
    return closed


# ---------------------------------------------------------------------------
# presence multiplies a deed
# ---------------------------------------------------------------------------

_MERCY = ("pardon",)
_CLEARED = ("acquit", "dismiss")
_SEVERE = ("gaol", "hang", "outlaw", "stocks", "flog", "brand", "banish")
_DOOM_CANON = {
    "acquitted": "acquit", "acquitted_by_oath": "acquit",
    "ordeal_clean": "acquit", "dismiss": "acquit",
    "guilty": "bot", "guilty_wergild": "wergild",
    "executed": "hang", "condemned": "hang", "outlawed": "outlaw",
    "heresy_cleared": "acquit",
}
# the church court's own dooms (church_court._settle's kinds; their record line is deeds_api._RECORD_DOOM's)
_CHURCH_PLAIN = ("penance", "heresy_recant", "heresy_fine")
_CHURCH_SEVERE = ("public_penance", "excommunicate", "heresy_gaol", "heresy_exile",
                  "heresy_excommunicate", "heresy_execution")
_CORPORAL_TAUGHT = ("stocks", "flog", "brand")
_UNKNOWN_VIAS = ("", "saw_unknown", "told_unknown", "pieced_unknown")


def canon_doom(doom_key):
    k = str(doom_key or "").strip()
    return _DOOM_CANON.get(k, k)


def reading_of(doom_key):
    """How the Hall reads a doom: 'mercy' / 'cleared' / 'severe' / 'plain', or None for a doom that is no
    judgement (a bind-over sends the matter to the shire; 'hear it next week' decides nothing)."""
    k = canon_doom(doom_key)
    if k in _MERCY:
        return "mercy"
    if k in _CLEARED:
        return "cleared"
    if k in _SEVERE or k in _CHURCH_SEVERE:
        return "severe"
    if k in ("bot", "wite", "wergild") or k in _CHURCH_PLAIN:
        return "plain"
    return None


def witnesses_in(conn, room_id, locations, exclude=()):
    """The WRITTEN, living souls standing in `room_id` on the live map (thin townsfolk hold no deed: the
    Word never runs through them, on purpose)."""
    here = [c for c, r in (locations or {}).items() if room_id and r == room_id and c not in exclude]
    if not here:
        return []
    return [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
              "AND coalesce(c.is_placeholder, false) = false RETURN c.id ORDER BY c.id",
        {"ids": sorted(here)})]


_DOOM_READABLE = {
    "acquit": "acquitted", "acquitted": "acquitted", "pardon": "pardoned", "bot": "compensation (bot)",
    "wite": "fine (wite)", "wergild": "wergild", "gaol": "gaol", "hang": "hanging", "banish": "banishment",
    "outlaw": "outlawry", "stocks": "the stocks", "flog": "flogging", "brand": "branding", "penance": "penance",
    "public_penance": "public penance", "excommunicate": "excommunication", "heresy_recant": "recantation",
    "heresy_fine": "heresy fine", "heresy_gaol": "gaol", "heresy_exile": "exile", "heresy_execution": "execution",
    "heresy_excommunicate": "excommunication", "granted": "petition granted", "refused": "petition refused",
}


def write_short_memory(conn, mid, cid, summary, day, tod, *, deed_id="", about_cids=(), room_id="", importance=7):
    """Idempotent Kuzu Law #10-safe short_term MemoryNode writer (all STRING cols populated)."""
    if conn is None or not mid or not cid or _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": mid}):
        return None
    try:
        from db import edge_memory_engine as _eme_tc
        _eme_tc.ensure_memory_node_narrative_column(conn)
    except Exception:
        pass
    conn.execute("CREATE (m:MemoryNode {id: $id, subjective_summary: $s, narrative: '', memory_type: 'short_term', current_date: $d, current_time: $t, importance: $imp, emotional_resonance: $imp, moments: '', deed_id: $did})",
                 {"id": str(mid), "s": str(summary or ""), "d": day, "t": int(tod or 0), "imp": int(importance), "did": str(deed_id or "")})
    conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) CREATE (c)-[:HAS_MEMORY]->(m)", {"c": str(cid), "m": str(mid)})
    for oc in sorted({str(x) for x in (about_cids or ()) if x and str(x) != str(cid)}):
        conn.execute("MATCH (m:MemoryNode {id: $m}), (t:Character {id: $t}) CREATE (m)-[:ABOUT_CHARACTER]->(t)", {"m": str(mid), "t": oc})
    if room_id:
        try: conn.execute("MATCH (m:MemoryNode {id: $m}), (l:LocationNode {id: $l}) CREATE (m)-[:OCCURRED_AT]->(l)", {"m": str(mid), "l": str(room_id)})
        except Exception: pass
    return str(mid)


def write_verdict_memories(conn, case, doom_key, judge_id, now_min, *, court_label="the court", place_id="", deed_id="") -> list:
    """Write a compact 2-line verdict memory (charge, outcome, doom) on both judge and defendant."""
    accused = str((case or {}).get("accused_id") or "")
    if conn is None or not case or not judge_id or not accused: return []
    import zlib
    dkey, raw_k, now_i = canon_doom(doom_key), str(doom_key or "").strip(), int(now_min or 0)
    doom_w = _DOOM_READABLE.get(raw_k) or _DOOM_READABLE.get(dkey) or (raw_k or dkey).replace("_", " ")
    outcome_w = "cleared" if (reading_of(dkey) in ("cleared", "mercy") or raw_k in ("acquitted", "acquit", "granted", "heresy_cleared")) else ("petition refused" if raw_k == "refused" else "found guilty")
    charge = str(case.get("crime") or (case.get("detail_obj") or {}).get("case_kind") or "the matter").replace("_", " ")
    day, tod = (datetime.date.fromordinal(max(1, now_i // 1440)) if now_i >= 1440 else datetime.date(1066, 1, 1)), now_i % 1440
    names, dead = {}, set()
    for cid, nm, is_d in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.name, ''), coalesce(c.is_dead, false) ORDER BY c.id", {"ids": sorted({str(judge_id), accused})}):
        names[cid] = nm or "someone"
        if is_d: dead.add(cid)
    j_nm, a_nm, cid_key, mids = names.get(str(judge_id), "the judge"), names.get(accused, "the accused"), str(case.get("id") or ""), []
    for who, other, summary in (
        (str(judge_id), accused, f"Court ruling ({court_label}): I judged {a_nm} on a charge of {charge}.\nOutcome: {outcome_w}; doom: {doom_w}."),
        (accused, str(judge_id), f"Court ruling ({court_label}): {j_nm} judged me on a charge of {charge}.\nOutcome: {outcome_w}; doom: {doom_w}."),
    ):
        if who and who not in dead and not (who == accused and accused == str(judge_id)):
            try:
                m_id = write_short_memory(conn, f"mem_verdict_{zlib.crc32(f'{cid_key}|{dkey}|{who}'.encode()):08x}", who, summary, day, tod, deed_id=deed_id, about_cids=[other], room_id=place_id)
                if m_id: mids.append(m_id)
            except Exception as exc: print(f"[court] verdict memory skipped for {who}: {exc}")
    return mids


def record_judgement(conn, case, doom_key, actor_id, now_min, court_facts, place_id="",
                     witnesses=(), teach_doers=True, fort_id="", county_id=""):
    """THE ONE MINT of a case's public `judgement` deed (actor the judge, victim the doomed): its id per
    (case, accused, doom) - a second distinct doom (a pardon after the rope) is a second deed, the same doom
    again returns the first - and its facts (reading, doom:, crime:, then `court_facts`, the first `court:`
    one naming the court the record reads). witness_judgement (the chair, the hall watching), the post-doom
    pardon (punishments.pardon_condemned) and the courts the lord does not sit in (justice_engine._settle:
    the shire, another lord's moot - teach_doers=False and no witnesses, so nobody learns it and nobody
    reacts; the lord knows it only when word of the doom reaches him) all mint here. -> deed id or None."""
    dkey = canon_doom(doom_key)
    reading = reading_of(dkey)
    if reading is None or not case or not actor_id:
        return None
    from db import deeds
    accused = case.get("accused_id") or ""
    crime = case.get("crime") or ""
    base_id = f"deed_judgement_{case['id']}"
    existing = deeds.get(conn, base_id)
    if existing and not any(c == accused and r == "victim"
                            for c, r in deeds.involved(conn, base_id)):
        # the inquiry was reopened and ANOTHER soul stands judged: his own deed, never the first's
        import zlib
        did_want = f"{base_id}_{zlib.crc32(accused.encode()):08x}_{dkey}"
    elif existing and f"doom:{dkey}" not in (existing.get("facts") or ()):
        did_want = f"{base_id}_{dkey}"
    else:
        did_want = base_id
    facts = [reading, f"doom:{dkey}"]
    if crime:
        facts.append(f"crime:{crime}")
    facts.extend(f for f in (court_facts or ()) if f)
    fresh = not deeds.get(conn, did_want)
    did = deeds.record(conn, "judgement", actor_id, victim_id=accused, place_id=place_id or "",
                       fort_id=fort_id or "", county_id=county_id or "",
                       minute=int(now_min), crime_key="", origin="play", ref_id=case["id"],
                       facts=facts, deed_id=did_want, witnesses=witnesses,
                       teach_doers=teach_doers)
    if did and fresh:
        try:
            _cl = {"town": "town court", "keep": "keep moot", "church": "church court", "shire": "shire court"}.get(
                next((str(f)[6:] for f in (court_facts or ()) if str(f).startswith("court:")), "moot"), "court")
            write_verdict_memories(conn, case, dkey, actor_id, now_min, court_label=_cl, place_id=place_id, deed_id=did)
        except Exception as exc: print(f"[town-court] verdict memories skipped ({case.get('id')}): {exc}")
        # FR4 [5] (P1-5): a stocks / lash staged on the green BEFORE this record existed was not told the
        # lord (public_justice.stage waits for the judgement deed); the word goes now, carrying it
        try:
            from db import public_justice as _pj_rj
            _sp = _pj_rj.get(conn, f"ev_pj_{case['id']}")
            if _sp and _sp.get("state") == "scheduled" and canon_doom(_sp.get("doom")) == dkey:
                _pj_rj.tell_lord(conn, _sp["id"], deed_id=did)
        except Exception as exc:
            print(f"[town-court] staged doom word skipped ({case.get('id')}): {exc}")
    return did


def witness_judgement(conn, ev_id, case, doom_key, pid, now_min, locations, room_id,
                      *, thin_proof=False):
    """A doom spoken from the chair of the lord's moot (`ev_moot_*`) or a town court (`ev_towncourt_*`):
    record the public `judgement` deed (actor the judge, victim the doomed) and let the written living
    souls standing in that hall SEE it (`via='saw'`), then teach everyone in the hall the case's crime
    deed (`via='moot'`). The accused is not asked on `judgement` `via='saw'` (his own regard of the judge
    moves in justice_engine._bump_regard, preserving town_court_probe.py:325), though he is recorded as
    `victim` and learns the crime deed if standing in the hall. Idempotent per (case, doom): a second
    distinct doom (e.g. pardon after doom) records a second judgement deed; repeating the same doom
    returns the existing deed. Town-only purpose stays town-only. -> {'deed', 'witnesses'} or None."""
    town = is_town_ev(ev_id)
    if not (town or is_moot_ev(ev_id)):
        return None
    dkey = canon_doom(doom_key)
    reading = reading_of(dkey)
    if reading is None or not case or not pid:
        return None
    from db import deeds
    accused = case.get("accused_id") or ""
    hall_present = witnesses_in(conn, room_id, locations)
    witnesses = [w for w in hall_present if w not in (pid, accused)]
    court_facts = ["court:town" if town else "court:keep"]
    if (thin_proof or (case.get("detail_obj") or {}).get("thin_proof_doom")) \
            and dkey not in ("acquit", "pardon", "bind_over"):
        court_facts.append("thin_proof")
    # (a) Record judgement first so hall reactors judge by their prior belief on the crime deed
    did = record_judgement(conn, case, dkey, pid, now_min, court_facts,
                           place_id=room_id or "", witnesses=witnesses)
    if not did:
        return None
    # (b) Teach everyone standing in the hall the case's crime deed via='moot' (modelled on
    # punishments._learn_all); skip already-taught souls on corporal dooms that already taught them.
    # ONLY for a doom that punishes, and ONLY when the charge names the deed's own doer as the
    # accuser knows it (justice_engine.charge_names_doer): an acquittal reads no crime out as
    # true, and a suspect charged from an inquiry is judged on the CHARGE - reading the deed out
    # would hand the hall its real doer (review 11-26). One shared context for the burst.
    crime_did = je._deed_id_of(conn, case)
    if crime_did and hall_present and dkey not in ("acquit", "pardon") \
            and je.charge_names_doer(conn, case):
        _sctx = {}
        for cid in hall_present:
            if dkey in _CORPORAL_TAUGHT and deeds.via_of(conn, cid, crime_did) not in _UNKNOWN_VIAS:
                continue
            deeds.learn(conn, cid, crime_did, "moot", int(now_min), queue=False, sctx=_sctx)
    if town:
        try:
            # THE LORD'S PURPOSE (inn-arrival W9b): a ruling from the chair is the work of his station
            from db import town_purpose
            hall = hall_at_room(conn, room_id)
            town_purpose.fill_for_lord(conn, "court", (hall or {}).get("settlement_id") or room_id, pid,
                                       now_min, why="a doom given in the town hall")
        except Exception as exc:
            print(f"[town-court] purpose fill skipped: {exc}")
    tag = "town-court" if town else "moot"
    print(f"[{tag}] {case['id']} doomed ({dkey}) before {len(witnesses)} written soul(s) in the hall")
    return {"deed": did, "witnesses": witnesses}


# ---------------------------------------------------------------------------
# the walk-up petitioners
# ---------------------------------------------------------------------------

def _pool(conn, hall):
    """The town's written souls who may come asking: not the reeve at the lord's side."""
    from db import reeve_choosing, reeves
    head = reeves.reeve_of(conn, hall["settlement_id"], create=False)
    return [c for c in reeve_choosing.written_souls(conn, hall["settlement_id"]) if c != head]


def _lord_free(conn, pid):
    """The elbow's own guards: not in a sitting, a talk or a pastime."""
    try:
        import parley_session as _ps
        if _ps.multi_live(pid) or _ps.formal_state().get("live") or _ps.player_parley_busy():
            return False
    except Exception as exc:
        print(f"[town-court] parley read skipped: {exc}")
    try:
        from db import pastime_engine as pt
        if pt.active(conn):
            return False
    except Exception as exc:
        print(f"[town-court] pastime read skipped: {exc}")
    return True


def pass_(conn, events, now_min, locations=None):
    """Once per pulse, cheap: close the court days that ran out; and, with the lord in the Hall of a town of his
    county during the reeve's office hours or while his court sits, let the town's folk with a real grievance
    walk up to him - at most one new petitioner per town per ROLL_EVERY_MIN window, one soul per pulse.
    True when a petitioner was staged."""
    now_min = int(now_min)
    if locations is None:
        try:
            import tick_engine
            locations = tick_engine._get_locations()
        except Exception:
            return False
    try:
        sweep(conn, now_min, locations)
    except Exception as exc:
        print(f"[town-court] sweep skipped: {exc}")
    from db import petitions as pt
    mt = pt._m()
    pid = mt.player_id(conn)
    if not pid:
        return False
    p_room = locations.get(pid)
    hall = hall_at_room(conn, p_room) if p_room else None
    if not hall or not hall["is_player"] or hall["ruler_id"] != pid:
        return False
    hour = _hour(now_min)
    if not PETITION_FROM_HOUR <= hour < PETITION_TO_HOUR:
        return False
    sid = hall["settlement_id"]
    sitting = live_sitting(conn, sid, now_min)
    if sitting:
        mode = "court"
    elif OFFICE_FROM_HOUR <= hour < OFFICE_TO_HOUR:
        mode = "office"
    else:
        return False
    try:
        from db import regency
        # (not lord_away: standing in a town of his own county IS away from his seat; the stand-in
        # holds the keep, and the town's folk are his to hear)
        if regency.under_regency(conn, pid):
            return False
    except Exception:
        pass
    if not _lord_free(conn, pid):
        return False
    d_ord = now_min // 1440
    spouses = pt._spouses(conn, pid)
    pool = _pool(conn, hall)
    if not pool:
        return False
    pool_set = set(pool)
    # one OF THIS HALL's minting but never staged (a barred door last time) is tried again first.
    # Only the walk-ups the Hall itself minted (`town_walkup`): an appeal, a khul' leave or a
    # concubine's leave belongs to its own gate and is never picked up here (or dropped below).
    for p in pt.open_petitions(conn):
        if p["cid"] not in pool_set or p.get("staged") or p.get("letter") or not p.get("town_walkup"):
            continue
        if int(p.get("staged_min") or 0) and now_min - int(p["staged_min"]) < pt.RETRY_MIN:
            continue
        if not pt.still_valid(conn, pid, p)[0] or not pt.eligible(
                conn, pid, p["cid"], d_ord, spouses, kind=p.get("kind")):
            continue
        return _stage_or_withdraw(conn, pt, events, now_min, p, pid, sid, p_room, locations)
    window = now_min // ROLL_EVERY_MIN[mode]
    key = (sid, mode, window)
    if key in _ROLLED:
        return False
    if len(_ROLLED) > 400:
        _ROLLED.clear()
    _ROLLED[key] = True
    open_cids = {p["cid"] for p in pt.open_petitions(conn)}
    open_cids |= set(pt._rest_map(conn, d_ord))
    mult = COURT_DIE_MULT if mode == "court" else 1.0
    for _h, cid, kind, extra in pt._candidates(conn, pid, d_ord, open_cids, pool=pool, die_mult=mult):
        kw = {}
        if kind == "redress":
            did, doer, crime = extra["deed"]
            import justice_api
            kw = {"deed_id": did, "target_cid": doer, "target_name": pt._name_of(conn, doer),
                  "matter": justice_api.matter_of(crime)}
        rec = pt.open_petition(conn, kind, cid, d_ord, pid=pid, in_person=True,
                               extra={"town_walkup": True}, **kw)
        if rec:
            return _stage_or_withdraw(conn, pt, events, now_min, rec, pid, sid, p_room, locations)
    return False


def _stage_or_withdraw(conn, pt, events, now_min, p, pid, sid, p_room, locations):
    """Walk her up (petitions._stage - the elbow's own staging, with the town for the fort). A petitioner who
    came to the Hall and could not reach the lord (a barred door) goes home: she does not stay on the docket
    to lapse on a lord who never saw her."""
    landed = pt._stage(conn, events, now_min, p, pid, sid, p_room, locations)
    if not landed and not p.get("staged") and p.get("town_walkup"):
        if pt._drop(conn, [p["id"]]):
            pt._consume_approaches(conn, [p["cid"]])
            print(f"[town-court] {p['id']} could not reach the lord and went home")
    return landed
