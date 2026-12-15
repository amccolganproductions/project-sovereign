"""town_welcome.py - THE ARRIVAL WELCOME in a town of the lord's own (inn-arrival W7; Living Towns
section 2 "Arrive and be met", 9.8: promised, never built).

When the lord rides into one of HIS towns or villages by day, and rides in looking like a lord, the
head of the place (db/reeves: the reeve; a city's mayor) comes out to meet him at the arrival point,
and may offer the hall's guest chamber. The user, 2026-11-12: "if I arrive in plain clothes, no-one
comes out to greet me or react to me."

WHO COMES (welcome_gate, every clause must hold):
  * a Settlement or Village whose county is one of the lord's own (recognition.seat_counties);
  * not already done in this town today (the WELCOME NODE below: a second ride-in the same day, or a
    reload, does not repeat it);
  * the head is alive and WRITTEN (not a placeholder: "a thin soul does not greet you at the door",
    the accost's law - minting a sheet here would block the tick on a model);
  * the head is IN TOWN (his live room, else his anchor, lies inside the place) and AWAKE (not the
    household's night, and his own schedule does not have him abed: at 01:21 nobody comes);
  * the ARRIVAL IS CONSPICUOUS to him: recognition.causes(head, lord, the town, party=the column)
    holds "garments" (he wears a rank's clothes) or "retinue" (two or more ride with him). "met" and
    "seat" alone do not send for the reeve: those are what a soul sees with his own eyes, and the
    reeve is indoors - a plain traveller riding in alone is not news anyone carries to the hall.

HOW HE COMES: the castle gate welcome's own lane (tick_engine._gate_welcome): his live position is
set to the town's street (move_engine.set_npc_live) and an NPC-initiated walk-up is staged through
idle_engine._stage_arrival - mute, urgent, cordial; the opener writer gives him his words late,
off `TOWN_WELCOME_WHY` (PROMPT TEXT: the orchestrator's; None until it is written, and the writer
then has no reason to give). NO CANNED LINE. The beat's flags carry `town_welcome` {settlement_id,
offer, offer_label, spot, facts} for the parley's chip ("Accept the hall's hospitality" ->
POST /api/arrivals/town_hall) and for the prompt builder (`facts`: DATA only).

THE WELCOME NODE: one EventNode per (town, day), type 'town_welcome', id
`town_welcome|<settlement>|<day ordinal>` - the one store (guests_state's blob is rewritten whole by
other writers; an EventNode is not). Its detail: {settlement_id, head, came_from, spot, offer,
staged, at}.

THE SUPPER (schedule_supper): when he lodges at the hall (arrivals.book_town_hall_chamber), an
evening meal is laid there at SUPPER_MINUTE with the head and reeves.first_families who are alive
and in town - an appointment_engine 'appointment' node with detail kind 'town_supper', its
invitees pre-answered yes (they are sent for half an hour before, like any appointment, and the
parley is seated by main's /api/room when he is in the hall with them). Attending
(supper_attend, called by appointment_engine._advance_node) fills hunger, company, comfort and
purpose ONCE (the node's `fed` latch: once per town per day, since the node is) and lifts each
diner's regard of him by SUPPER_REGARD. Not there by SUPPER_MINUTE + the grace: it goes ahead
without him - the head alone takes a small slight (SUPPER_SLIGHT; no deed: no existing 'snub' deed
kind fits), and nobody else is punished (appointment_engine._finish defers to supper_lapsed).
"""
import json

from db import drama_engine as de

WELCOME_TYPE = "town_welcome"
CONSPICUOUS = ("garments", "retinue")
OFFER_HALL = "town_hall_chamber"
OFFER_HOUSE = "reeve_house"
OFFER_LABEL = "Accept the hall's hospitality"   # UI chip text (narration/UI, not a voice)

# PROMPT TEXT (the orchestrator's, 11-12): why the head walked out to meet him.
# Facts, never a sample line: what he says is his own.
TOWN_WELCOME_WHY = (
    "The lord of this town has just ridden in with his company, and you have come "
    "out to meet him where the road comes in, as its {office}. {offer}")
TOWN_WELCOME_OFFER = {
    OFFER_HALL: "The town hall's guest chamber is his for tonight if he will take it, "
                "and a place at your table at supper.",
    OFFER_HOUSE: "Your own house can give him a bed tonight if he will take it, "
                 "and a place at your table at supper.",
}
SUPPER_PURPOSE = "supper with the lord at the hall's table, the first families of the town beside him"


def welcome_why(conn, settlement_id, offer):
    """TOWN_WELCOME_WHY filled for this town: the head's office word (reeve or
    mayor, db/reeves.style_of) and the bed he may offer."""
    try:
        from db import reeves
        office = str(reeves.style_of(conn, settlement_id) or "reeve").lower()
    except Exception:
        office = "reeve"
    return TOWN_WELCOME_WHY.format(office=office, offer=TOWN_WELCOME_OFFER.get(offer, "")).strip()

SUPPER_KIND = "town_supper"
SUPPER_MINUTE = 19 * 60
SUPPER_DUR = 90
SUPPER_EARLY_MIN = 15          # at the board this long before the hour counts as attending
SUPPER_REGARD = 2              # each diner's regard of him, once
SUPPER_SLIGHT = -2             # the head's, when the board went ahead without him
SUPPER_SOCIAL = 15             # a board of the town's first men: more company than a meal
SUPPER_FAMILIES = 3


# ---------------------------------------------------------------------------
# reads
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


def _jload(raw):
    try:
        v = json.loads(raw or "{}")
        return v if isinstance(v, dict) else {}
    except (TypeError, ValueError):
        return {}


def _type_of(conn, node_id):
    r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": node_id})
    return r[0] if r else None


def _name_of(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return (r[0] if r else None) or "someone"


def _chain(conn, node_id, hops=8):
    """node_id and every LocationNode above it (CONTAINS upward)."""
    out, cur = [], node_id
    for _ in range(hops):
        if not cur or cur in out:
            break
        out.append(cur)
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up[0] if up else None
    return out


def _anchor(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                   "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
    return r[0] if r else None


def where_of(conn, cid, locations=None):
    """The soul's live room, else his LOCATED_IN anchor."""
    return (locations or {}).get(cid) or _anchor(conn, cid)


def in_town(conn, cid, settlement_id, locations=None):
    loc = where_of(conn, cid, locations)
    return bool(loc) and settlement_id in _chain(conn, loc)


def _alive_written(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false), "
                   "coalesce(c.is_placeholder, false)", {"id": cid})
    if not r:
        return False, False
    return (not r[0]), (not r[1])


def awake(conn, cid, now_min):
    """Not the household's night, and his own day does not have him abed."""
    try:
        import world_clock
        if world_clock.household_night_at(int(now_min)):
            return False
    except Exception as exc:
        print(f"[welcome] night read skipped: {exc}")
    try:
        from db import schedule_model
        sched = schedule_model.resolve_schedule(conn, cid) or {}
        if sched.get("activity") == "Asleep":
            return False
    except Exception as exc:
        print(f"[welcome] schedule read skipped for {cid}: {exc}")
    return True


def own_town(conn, lord, settlement_id):
    """The town's county is one of the lord's own (his titles' capitals, his bed)."""
    try:
        from db import recognition
        seats = recognition.seat_counties(conn, lord)
        return bool(seats) and recognition._county_of(conn, settlement_id) in seats
    except Exception:
        return False


def conspicuous(conn, head, lord, settlement_id, party=None, locations=None):
    """The causes by which word of a LORD's arrival reaches the head (garments, retinue)."""
    try:
        from db import recognition
        got = recognition.causes(conn, head, lord, settlement_id, party=party,
                                 locations=locations)
    except Exception:
        got = []
    return [c for c in got if c in CONSPICUOUS]


def welcome_id(settlement_id, now_min):
    return f"{WELCOME_TYPE}|{settlement_id}|{int(now_min) // 1440}"


def welcome_today(conn, settlement_id, now_min):
    """Today's welcome record in this town ({..detail, state}), or None."""
    r = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail",
             {"id": welcome_id(settlement_id, now_min)})
    if not r:
        return None
    out = _jload(r[1])
    out["state"] = r[0] or ""
    return out


def welcome_gate(conn, lord, settlement_id, now_min, *, party=None, locations=None):
    """(head cid | None, reason). reason 'ok' when the head comes; else why nobody does."""
    if _type_of(conn, settlement_id) not in ("Settlement", "Village"):
        return None, "not_a_town"
    if not own_town(conn, lord, settlement_id):
        return None, "not_his_town"
    if welcome_today(conn, settlement_id, now_min) is not None:
        return None, "done_today"
    try:
        from db import reeves
        head = reeves.reeve_of(conn, settlement_id, create=False)
    except Exception as exc:
        print(f"[welcome] head read skipped for {settlement_id}: {exc}")
        head = None
    if not head or head == lord:
        return None, "no_head"
    alive, written = _alive_written(conn, head)
    if not alive:
        return None, "no_head"
    if not written:
        return head, "thin"
    if not in_town(conn, head, settlement_id, locations):
        return head, "away"
    if not awake(conn, head, now_min):
        return head, "asleep"
    if not conspicuous(conn, head, lord, settlement_id, party=party, locations=locations):
        return head, "unmarked"
    return head, "ok"


# ---------------------------------------------------------------------------
# the welcome
# ---------------------------------------------------------------------------

def offer_kind(conn, settlement_id):
    """What the head can offer: the hall's guest chamber (a town with a hall), else his house."""
    try:
        from db import arrivals
        if arrivals.town_hall_of(conn, settlement_id, build=False):
            return OFFER_HALL
    except Exception:
        pass
    return OFFER_HOUSE


def welcome_facts(conn, lord, head, settlement_id, offer):
    """DATA for the head's prompt (the orchestrator words it): who he is meeting, where, and what
    he may offer. Never a line to speak."""
    r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": settlement_id})
    try:
        from db import reeves
        style = reeves.style_of(conn, settlement_id)
    except Exception:
        style = "Reeve"
    return {"event": "lord_rode_in", "settlement_id": settlement_id,
            "settlement_name": (r[0] if r else "") or "", "head_cid": head,
            "head_office": style, "lord_cid": lord, "came_out_to_meet": True,
            "may_offer": offer}


def _write_welcome(conn, settlement_id, now_min, det, state):
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $descr, type: $type, fort_id: $sid, "
        "room_id: $sid, room_name: '', subject_id: $head, target_id: $lord, thread_id: '', "
        "template_key: $type, state: $state, juiciness: 0, is_public: false, "
        "abs_minute: $at, duration_min: 0, created_date: $day, rumor_t0: -1, detail: $detail})",
        {"id": welcome_id(settlement_id, now_min),
         "descr": "The head of the town came out to meet the lord.",
         "type": WELCOME_TYPE, "sid": settlement_id, "head": det.get("head") or "",
         "lord": det.get("lord") or "", "state": state, "at": int(now_min),
         "day": de.date_of_abs(int(now_min)), "detail": json.dumps(det)})


def on_player_arrival(conn, lord, settlement_id, now_min, *, party=None, locations=None,
                      events=None, spot=None):
    """The head of his own town comes out to meet him (see the module docstring). Returns
    {welcomed, reason, head, res}. Best-effort: never raises."""
    out = {"welcomed": False, "reason": "", "head": None, "res": None}
    try:
        head, reason = welcome_gate(conn, lord, settlement_id, now_min, party=party,
                                    locations=locations)
        out.update(reason=reason, head=head)
        if reason != "ok":
            print(f"[welcome] nobody comes out at {settlement_id}: {reason}")
            return out
        import move_engine
        from db import idle_engine as ie
        locs = locations if locations is not None else move_engine._get_locations()
        offer = offer_kind(conn, settlement_id)
        came_from = locs.get(head) or _anchor(conn, head)
        name = _name_of(conn, head)
        flags = {"welcome": True,
                 "town_welcome": {"settlement_id": settlement_id, "offer": offer,
                                  "offer_label": OFFER_LABEL,
                                  "spot": dict(spot) if isinstance(spot, dict) else None,
                                  "facts": welcome_facts(conn, lord, head, settlement_id, offer)}}
        try:
            from db import door_locks
            if door_locks.sealed_against(conn, head, settlement_id, now_min, locs):
                out["reason"] = "sealed"
                return out
        except Exception as exc:
            print(f"[welcome] sealed check skipped for {head}: {exc}")
        with ie.pump_gate(0.25) as got:
            if not got:
                out["reason"] = "pump_busy"
                print("[welcome] the pump was busy - nobody came out")
                return out
            # LIVE position only, as at a castle's gate: his anchor (and so his home) is untouched;
            # the town's own feet take him back when the talk is done.
            prev = locs.get(head)
            move_engine.set_npc_live(head, settlement_id)
            res = ie._stage_arrival(
                conn, {"cid": head, "name": name, "fort_id": settlement_id},
                {"opening": None, "why": welcome_why(conn, settlement_id, offer), "flags": flags, "urgent": True},
                locs, lord, events, settlement_id, cordial=True, now_min=int(now_min))
            if res != "seek_player":
                # The beat did not land (the lord at his council, in a talk): he stays where he
                # was - the placement was the arrival (petitions._stage's rule).
                if prev is None:
                    locs.pop(head, None)
                else:
                    locs[head] = prev
        out["res"] = res
        if res == "seek_player":
            _write_welcome(conn, settlement_id, now_min,
                           {"settlement_id": settlement_id, "head": head, "lord": lord,
                            "came_from": came_from or "", "spot": flags["town_welcome"]["spot"],
                            "offer": offer, "at": int(now_min)}, "staged")
            out["welcomed"] = True
            # the supper seats WRITTEN souls only: the unwritten first families are
            # queued now, so they can sit down at the board if it is laid later
            out["queued"] = queue_unwritten_guests(conn, settlement_id)
        print(f"[welcome] {name} comes out to meet the lord at {settlement_id} ({res})")
    except Exception as exc:
        print(f"[welcome] skipped at {settlement_id}: {exc}")
    return out


def accept_hospitality(conn, lord, settlement_id, now_min, *, locations=None):
    """The lord takes the head's offer (the chip / POST /api/arrivals/town_hall). Only an offer
    made today in this town is taken; the lord must stand in the town. -> book_town_hall_chamber's
    result, or {ok: False, code, reason}."""
    rec = welcome_today(conn, settlement_id, now_min)
    if not rec:
        return {"ok": False, "code": 409, "reason": "No one has offered you the hall's hospitality."}
    if not in_town(conn, lord, settlement_id, locations):
        return {"ok": False, "code": 409, "reason": "You are not in that town."}
    from db import arrivals
    res = arrivals.book_town_hall_chamber(conn, lord, settlement_id, now_min, locations=locations)
    if res.get("ok"):
        try:
            conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'accepted'",
                         {"id": welcome_id(settlement_id, now_min)})
        except Exception as exc:
            print(f"[welcome] accepted mark skipped: {exc}")
    return res


# ---------------------------------------------------------------------------
# the supper
# ---------------------------------------------------------------------------

def supper_id(settlement_id, now_min):
    return f"appt_supper|{settlement_id}|{int(now_min) // 1440}"


def supper_guests(conn, settlement_id, head=None, locations=None, limit=SUPPER_FAMILIES):
    """[cid]: the head, then the heads of the first families - alive and in town."""
    out = []
    try:
        from db import reeves
        head = head or reeves.reeve_of(conn, settlement_id, create=False)
        fams = [c for c, _r, _s in reeves.first_families(conn, settlement_id, limit=limit)]
    except Exception as exc:
        print(f"[supper] guests read skipped: {exc}")
        fams = []
    for cid in [head] + fams:
        if not cid or cid in out:
            continue
        alive, written = _alive_written(conn, cid)
        # (review 2026-11-12) WRITTEN souls only: a placeholder household head has no
        # sheet, voice or backstory, and the supper is a live multi-speaker parley
        if alive and written and in_town(conn, cid, settlement_id, locations):
            out.append(cid)
    return out


def queue_unwritten_guests(conn, settlement_id, limit=SUPPER_FAMILIES):
    """Queue the town's first-family heads who have no sheet yet to be written in the
    background (idle_engine's ARRIVAL rank), so a later supper can seat them. Returns the
    cids queued. Best-effort; a NO_LLM run queues nothing."""
    out = []
    try:
        from db import reeves
        from db import idle_engine as ie
        for c, _r, _s in reeves.first_families(conn, settlement_id, limit=limit):
            alive, written = _alive_written(conn, c)
            if alive and not written:
                try:
                    if ie.enqueue_enrichment(conn, c, why="a first family of the town the lord rode into",
                                             rank=ie.ENRICH_RANK_ARRIVAL):
                        out.append(c)
                except Exception as exc:
                    print(f"[welcome] enqueue skipped for {c}: {exc}")
    except Exception as exc:
        print(f"[welcome] first families read skipped: {exc}")
    return out


def schedule_supper(conn, lord, settlement_id, structure_id, now_min, *, locations=None):
    """Lay the evening's board at the hall (or the reeve's house). Idempotent per town per day.
    None when the hour is past (later than the hour + the grace) or nobody can sit down; else
    the appointment id."""
    from db import appointment_engine as ae
    import move_engine
    day0 = (int(now_min) // 1440) * 1440
    at = day0 + SUPPER_MINUTE
    if int(now_min) >= at + ae.APPT_GRACE_MIN:
        return None
    aid = supper_id(settlement_id, now_min)
    if ae._node(conn, aid):
        return aid
    venue = move_engine.entrance_room_of(structure_id)
    if not venue:
        return None
    vrow = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.name", {"r": venue})
    srow = _one(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.name", {"s": structure_id})
    vname = (vrow[0] if vrow else "") or "the hall"
    sname = (srow[0] if srow else "") or "the hall"
    try:
        from db import reeves
        head = reeves.reeve_of(conn, settlement_id, create=False)
    except Exception:
        head = None
    guests = supper_guests(conn, settlement_id, head=head, locations=locations)
    if not guests:
        return None
    names = {c: _name_of(conn, c) for c in guests}
    det = {"kind": SUPPER_KIND, "settlement_id": settlement_id, "head": head or "",
           "invitees": guests, "answers": {c: "yes" for c in guests},
           "answered_at": {c: int(now_min) for c in guests},
           "word_at": {c: int(now_min) for c in guests}, "answer_lines": {}, "arrived": {},
           "purpose": SUPPER_PURPOSE, "door": "page", "obeys": list(guests), "names": names,
           "councillors": [],
           "venue": {"id": venue, "name": vname, "structure": structure_id,
                     "structure_name": sname, "kind": "hall"},
           "called": {}, "skipped": {}, "absent": {}, "created_at": int(now_min)}
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $descr, "
        "type: 'appointment', fort_id: $fort, room_id: $room, "
        "room_name: $rn, subject_id: $pid, target_id: '', thread_id: '', "
        "template_key: 'appointment', state: 'scheduled', juiciness: 0, "
        "is_public: false, abs_minute: $at, duration_min: $dur, "
        "created_date: $today, rumor_t0: -1, detail: $detail})",
        {"id": aid, "descr": f"Supper at {sname} with the town's first families.",
         "fort": settlement_id, "room": venue, "rn": vname, "pid": lord, "at": at,
         "dur": SUPPER_DUR, "today": de.date_of_abs(int(now_min)), "detail": json.dumps(det)})
    print(f"[supper] laid at {sname} for {len(guests)} at 19:00 ({aid})")
    return aid


def supper_attend(conn, node, now, locs):
    """Called by appointment_engine._advance_node for a town supper: the lord at the board (in the
    venue room, from SUPPER_EARLY_MIN before the hour to the end) is fed ONCE - hunger set full,
    company, comfort and purpose filled - and each diner there (or sent for) thinks a little better
    of him. True when it fed him now."""
    det = node.get("detail") or {}
    if det.get("kind") != SUPPER_KIND:
        return False
    if det.get("fed") and det.get("regard") is not None:
        return False
    lord = node.get("subject")
    if not lord or (locs or {}).get(lord) != node.get("room_id"):
        return False
    at, dur = int(node["abs"]), int(node["dur"])
    if not (at - SUPPER_EARLY_MIN <= int(now) <= at + dur):
        return False
    if node.get("state") not in ("scheduled", "gathering", "open"):
        return False
    from db import appointment_engine as ae
    fed_now = False
    if not det.get("fed"):
        det["fed"] = int(now)
        ae._save_detail(conn, node["id"], det)    # the latch is written FIRST: a failed fill
        fed_now = True                            # below never feeds him twice
        try:
            from db import needs
            from db import town_purpose
            needs.set_level(conn, lord, int(now), hunger=100)
            needs.fill(conn, lord, int(now), why="supper at the hall with the town's first families",
                       social=SUPPER_SOCIAL, ease=needs._MEAL_EASE,
                       purpose=town_purpose.PURPOSE_FILL)
        except Exception as exc:
            print(f"[supper] the lord's fill skipped: {exc}")
    # (review 2026-11-12) the diners count only from the hour, AFTER the call has
    # gone out and the undecided have been settled: sat down at 18:45, a notable not
    # yet sent for would be neither in the room nor called, and never think the better
    # of him. Before the hour the regard waits (det['regard'] stays unset).
    if det.get("regard") is None and int(now) >= at:
        diners = [c for c in det.get("invitees") or []
                  if (locs or {}).get(c) == node.get("room_id") or c in (det.get("called") or {})
                  or c in (det.get("arrived") or {})]
        for cid in diners:
            try:
                de._bump_edge(conn, cid, lord, "OPINION_OF", SUPPER_REGARD)
            except Exception as exc:
                print(f"[supper] regard skipped for {cid}: {exc}")
        det["regard"] = diners
        ae._save_detail(conn, node["id"], det)
        print(f"[supper] the lord sat down at the board ({len(diners)} at table)")
    return fed_now


def supper_lapsed(conn, node, det, now):
    """The board went ahead without him: a small slight to the head, nobody else. Not when he
    sat down at it (det['fed'])."""
    if det.get("fed") or det.get("slight"):
        return
    head = det.get("head")
    lord = node.get("subject")
    if not head or not lord:
        return
    try:
        de._bump_edge(conn, head, lord, "OPINION_OF", SUPPER_SLIGHT)
        det["slight"] = {"cid": head, "delta": SUPPER_SLIGHT, "at": int(now)}
    except Exception as exc:
        print(f"[supper] slight skipped: {exc}")
