"""The romance arc — courtship and affair as ONE thing: a run of dates.

Where the player can see, romance is no longer four staged beats and a keyed
coin-flip. It is the thing itself: the courter crosses the keep to find the one
they want (the idle league's seek machinery), a private NPC↔NPC parley opens
(npc_scene), the two of them actually TALK — asymmetric prompts, the courter
pressing their suit, the courtee weighing it — and when the scene closes the
arc is settled off what they actually DID. Up to DATE_MAX meetings; the
courtee ends it with sex (lovers, and a child may come of it), refusal, or
"not yet" (another date). Courtship and affair are the SAME arc — the only
difference the situation itself: someone married elsewhere makes it an affair,
and the courtee is told exactly what that costs. (Discovery consequences stay
with the drama engine's affair exposure machinery for now — deferred.)

WHERE THIS SITS (the actor-loop pattern, drama D5): the seeded courtship/affair
THREADS remain the deterministic understudy — away-forts, catch-up, and
SOVEREIGN_NO_LLM still get glances, tokens and a keyed answer, because dates
need the idle pump and the model. In the bubble fort, on a live day, genesis
routes HERE instead.

NO REFEREE (marriage-under-strain P2): a date is not scored by a model reading
the transcript. The pair's own turns move their feelings as they go; an accepted
be_intimate / lie_together makes them lovers; the last meeting without one is
answered by courtship_accept_p, keyed. The closing line is fixed narration.

BOUNDARY NOTE: matchmaking.py (marriage, betrothal, concubinage) is a separate
pairing system — banns and faith, not attraction. An arc here neither consults
nor blocks it; IS_LOVER beside a betrothal is a story, not a bug.

Arcs are EventNode rows (type='romance_arc') — pins, never replayed, same as
willed threads. One active arc per soul: a heart does one courting at a time.
"""
import json

from db.drama_engine import (
    _one, _rows, h01, now_abs, date_of_abs, feel_between, courtship_accept_p,
    _spouse_of,
)

DATE_MAX = 4                    # on the fourth, no "undecided"
DATE_MIN_LINES = 4              # fewer spoken lines than this is not a date
DATE_RETRY_MIN = 180            # a meeting that never happened: try again soon
DATE_GAP_MIN = (1440, 2880)     # undecided: the next date comes in 1-2 days
REBUFF_STRESS = 10              # mirrors the seeded culmination's cost
DATE_LOVE = 15                  # an evening spent courting, on both love bars
ABSENCE_WAIT_MIN = 360          # one of the pair is off the roster: ask again in six hours
ABSENCE_RETIRE_MIN = 3 * 1440   # ...and past three game days away, the arc is let go
DATE_HOLD_MARGIN = 30           # a live date holds its arc this far past SCENE_MAX_MIN


# ---------------------------------------------------------------------------
# Arc state
# ---------------------------------------------------------------------------

def _detail(row):
    try:
        return json.loads(row or "{}")
    except Exception:
        return {}


def _load_arcs(conn, fort_id=None, state="active"):
    q = ("MATCH (e:EventNode) WHERE e.type = 'romance_arc' "
         + ("AND e.fort_id = $f " if fort_id else "")
         + ("AND e.state = $s " if state else "")
         + "RETURN e.id, e.fort_id, e.subject_id, e.target_id, e.state, e.detail")
    params = {}
    if fort_id:
        params["f"] = fort_id
    if state:
        params["s"] = state
    out = []
    for r in _rows(conn, q, params):
        d = _detail(r[5])
        out.append({"id": r[0], "fort_id": r[1], "courter": r[2],
                    "courtee": r[3], "state": r[4], **{"detail": d}})
    out.sort(key=lambda a: a["id"])
    return out


def _save_detail(conn, arc):
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": arc["id"], "d": json.dumps(arc["detail"])})


def _set_state(conn, arc, state):
    arc["state"] = state
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = $s",
                 {"id": arc["id"], "s": state})


def arc_for_pair(conn, a_cid, b_cid):
    """The active arc between these two, either direction, or None."""
    for arc in _load_arcs(conn):
        if {arc["courter"], arc["courtee"]} == {a_cid, b_cid}:
            return arc
    return None


def _retire(conn, arc, outcome, why):
    """Let an arc go: state 'culminated' (the one state begin_arc's busy test
    does not read) with the outcome written down. An ACTIVE arc keeps both
    souls 'busy' for any other courtship for the rest of the game, so an arc
    that can never run again MUST be retired, not skipped."""
    arc["detail"]["outcome"] = outcome
    _save_detail(conn, arc)
    _set_state(conn, arc, "culminated")
    print(f"[romance] {arc['detail'].get('courter_name')} and "
          f"{arc['detail'].get('courtee_name')}: arc retired ({outcome}) - "
          f"{why}")


def _gone_soul(conn, cid):
    """'dead' | 'missing' | None. A soul with no Character row at all is as gone
    as a dead one for an arc's purposes."""
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.is_dead, false)", {"id": cid})
    if row is None:
        return "missing"
    return "dead" if row[0] else None


def retire_if_widowed(conn, arc):
    """THE DEAD PARTNER (10-06): an arc whose courter or courtee has died (or
    been struck from the world) can never hold another date, and the survivor
    would stay 'busy' for any other courtship for ever. Retired the moment it
    is noticed. Returns True when it retired the arc."""
    for who in (arc["courter"], arc["courtee"]):
        gone = _gone_soul(conn, who)
        if gone:
            name = (arc["detail"].get("courter_name")
                    if who == arc["courter"]
                    else arc["detail"].get("courtee_name")) or who
            if gone == "dead":
                _retire(conn, arc, "ended_by_death", f"{name} is dead")
            else:
                _retire(conn, arc, "abandoned",
                        f"{name} is gone from the world")
            return True
    return False


def retire_widowed_arcs(conn):
    """Every active arc with a dead or vanished party, retired. begin_arc runs
    this first, so a survivor is never held 'busy' by the dead."""
    n = 0
    for arc in _load_arcs(conn):
        if retire_if_widowed(conn, arc):
            n += 1
    return n


def note_absence(conn, arc, now_min):
    """One of the pair is off the roster (travelling, away, gone). A short
    absence waits (ABSENCE_WAIT_MIN); the dead, or an absence past
    ABSENCE_RETIRE_MIN game days, RETIRES the arc ('ended_by_death' /
    'abandoned') - it used to be re-deferred for ever, the arc staying active
    and the survivor busy for the rest of the game. The first sight of an
    absence is stamped on the arc so the three days are counted from it.
    Returns 'retired' or 'waiting'."""
    if retire_if_widowed(conn, arc):
        return "retired"
    d = arc["detail"]
    since = d.get("absent_since_min")
    if since is None:
        d["absent_since_min"] = int(now_min)
        since = int(now_min)
    if int(now_min) - int(since) >= ABSENCE_RETIRE_MIN:
        _retire(conn, arc, "abandoned",
                f"one of them has been away {(int(now_min) - int(since)) // 1440}"
                " game days")
        return "retired"
    defer_date(conn, arc, now_min, ABSENCE_WAIT_MIN)   # saves the stamp too
    return "waiting"


def note_present(conn, arc):
    """Both are on the roster again: the absence stamp is forgotten, so a
    later absence is counted from its own start."""
    if arc["detail"].get("absent_since_min") is not None:
        arc["detail"].pop("absent_since_min", None)
        _save_detail(conn, arc)


def _bound_elsewhere(conn, cid, other):
    """A licit bond to a THIRD party — marriage or concubinage. Bound to each
    other would be lawful bedchamber business, not an affair."""
    return any(r[0] != other for r in _rows(
        conn, "MATCH (c:Character {id: $x})-[:MARRIED_TO|CONCUBINE_OF]-(s:Character) "
              "RETURN s.id", {"x": cid}))


def _char_facts(conn, cid):
    row = _one(conn,
               "MATCH (c:Character {id: $id}) RETURN c.name, c.roles, c.dob, "
               "coalesce(c.is_dead, false), c.visible_traits, c.hidden_traits, "
               "c.is_noble", {"id": cid})
    if not row:
        return None
    return {"cid": cid, "name": row[0], "roles": list(row[1] or []),
            "dob": row[2], "dead": bool(row[3]),
            "traits": set((row[4] or []) + (row[5] or [])),
            "noble": bool(row[6])}


def _age_of(conn, dob, now_min):
    """A soul's age from a birthday, 30 when there is none. NOT a fence:
    begin_arc's age test is _pair_barred (a missing birthday is not grown);
    this default is for readers (romance_probe) that only want a number."""
    if not dob:
        return 30
    g = date_of_abs(now_min)
    return g.year - dob.year - ((g.month, g.day) < (dob.month, dob.day))


def _pair_barred(conn, a_cid, b_cid):
    """THE MINOR FENCE (2026-10-04): is romance barred between these two —
    either a minor, or of unknown age? contact_engine.romance_barred is the
    ONE test (the graph's dates of birth, unknown = barred); this wraps it
    FAIL CLOSED, so a read that throws begins nothing."""
    try:
        from db import contact_engine as _ce_pb
        return _ce_pb.romance_barred(conn, a_cid, b_cid)
    except Exception as exc:
        print(f"[romance] minor fence failed closed: {exc}")
        return True


def begin_arc(conn, fort_id, courter, courtee, now_min):
    """A heart sets itself on someone: open the arc. Returns its id, or None
    when the world says no. Every gate lives HERE so no caller can forget one:
    no player on either side (his courting is his own parley, and his bed
    answers to the bed referee, never a background scene), both living adults,
    not already lovers, and one arc per soul at a time."""
    a_cid, b_cid = courter["cid"], courtee["cid"]
    if a_cid == b_cid:
        return None
    # A survivor is never held "busy" by the dead (10-06): an arc whose party
    # has died is retired FIRST, before any gate below can turn this attempt
    # away - the one-arc-per-soul test at the end reads only living arcs.
    retire_widowed_arcs(conn)
    fa, fb = _char_facts(conn, a_cid), _char_facts(conn, b_cid)
    if not fa or not fb or fa["dead"] or fb["dead"]:
        return None
    if "Player" in fa["roles"] or "Player" in fb["roles"]:
        return None
    # THE MINOR FENCE (2026-10-04): both adults — by contact_engine's ONE age
    # test, which reads the graph's true dates of birth and treats a MISSING
    # birthday as not grown (the `_age_of` this replaced defaulted one to
    # thirty, which let a soul with no birthday court). Every way an arc is
    # begun passes here: the idle `begin_courtship`, the drama director's
    # routed genesis, the debug endpoint.
    if _pair_barred(conn, a_cid, b_cid):
        print(f"[romance] {fa['name']} cannot court {fb['name']}: a minor "
              f"(or an unknown age) is party to it")
        return None
    if _one(conn, "MATCH (a:Character {id: $a})-[r:IS_LOVER]-(b:Character {id: $b}) "
                  "RETURN r LIMIT 1", {"a": a_cid, "b": b_cid}):
        return None  # already lovers: nothing to court
    try:
        from db.household_generator import _close_kin
        if _close_kin(conn, a_cid, b_cid):
            return None
    except Exception:
        pass
    existing = arc_for_pair(conn, a_cid, b_cid)
    if existing:
        return existing["id"]  # their arc already runs; it is not begun twice
    # Rapport gate (meeting-strangers M5): no NEW arc at a never-spoken
    # stranger. Met is the door; a quarter-hour of talk, a memory of them,
    # or standing regard is the footing — a face that merely draws the eye
    # is a MEETING to make first (the idle engine's stranger-talk lane).
    # Every gate lives HERE so no caller can forget one.
    try:
        met = _one(conn, "MATCH (x:Character {id: $a})-[r:HAS_MET]-"
                         "(y:Character {id: $b}) RETURN r LIMIT 1",
                   {"a": a_cid, "b": b_cid})
        if not met:
            return None
        sp = _one(conn, "MATCH (x:Character {id: $a})-[r:SPOKE_WITH]-"
                        "(y:Character {id: $b}) "
                        "RETURN coalesce(r.minutes, 0)",
                  {"a": a_cid, "b": b_cid})
        spoke = bool(sp and int(sp[0] or 0) >= 15)
        memq = _one(conn, "MATCH (x:Character {id: $a})-[:HAS_MEMORY]->"
                          "(:MemoryNode)-[:ABOUT_CHARACTER]->"
                          "(y:Character {id: $b}) RETURN 1 LIMIT 1",
                    {"a": a_cid, "b": b_cid})
        oprow = _one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                           "(y:Character {id: $b}) RETURN r.score",
                     {"a": a_cid, "b": b_cid})
        if not (spoke or memq or int((oprow[0] if oprow else 0) or 0) >= 20):
            return None
    except Exception:
        pass   # fail-open: the gate must never kill courtship wholesale
    busy = {arc["courter"] for arc in _load_arcs(conn)} \
        | {arc["courtee"] for arc in _load_arcs(conn)}
    if a_cid in busy or b_cid in busy:
        return None

    affair = _bound_elsewhere(conn, a_cid, b_cid) \
        or _bound_elsewhere(conn, b_cid, a_cid)
    day = date_of_abs(now_min)
    arc_id = f"rom_{fort_id}_{a_cid[:8]}_{day.toordinal()}"
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": arc_id}):
        return arc_id
    detail = {"courter_name": fa["name"], "courtee_name": fb["name"],
              "affair": bool(affair), "dates": 0, "next_date_min": now_min,
              "history": [], "outcome": None}
    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr, type: 'romance_arc',
            fort_id: $fort, room_id: '', room_name: '',
            subject_id: $subj, target_id: $targ, thread_id: '',
            template_key: 'romance', state: 'active', juiciness: $j,
            is_public: false, abs_minute: $abs, duration_min: 0,
            created_date: $day, rumor_t0: 0, detail: $detail})
        """,
        {"id": arc_id, "descr": f"arc:romance ({fa['name']} courts {fb['name']})",
         "fort": fort_id, "subj": a_cid, "targ": b_cid,
         "j": 8 if affair else 4, "abs": now_min, "day": day,
         "detail": json.dumps(detail)})
    print(f"[romance] {fa['name']} sets their heart on {fb['name']}"
          f"{' (an affair)' if affair else ''} — {arc_id}")
    return arc_id


def player_knows_either(conn, a_cid, b_cid):
    """Has the player at least MET one of the pair? Live dates (LLM scenes)
    are spent on people the player could care about — the league's
    acquaintance rule, applied to romance genesis. A stranger pair still
    falls in love; it just happens as the seeded pantomime, off the slot."""
    row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
    if not row:
        return False
    return bool(_one(
        conn,
        "MATCH (p:Character {id: $p})-[:HAS_MET]-(c:Character) "
        "WHERE c.id IN [$a, $b] RETURN c.id LIMIT 1",
        {"p": row[0], "a": a_cid, "b": b_cid}))


def date_due(conn, fort_id, now_min, skip=()):
    """The first active arc whose next date has come. The pump's date lane
    checks the SOULS' availability (awake, present, free); this only answers
    whose turn it is. `skip` is the arcs the lane is holding for a moment (a
    live, pulse-counted backoff - see idle_engine._hold_date): they are not
    due yet, and must not starve the arc behind them."""
    for arc in _load_arcs(conn, fort_id):
        if int(arc["detail"].get("next_date_min", 0)) <= now_min:
            if arc["id"] in skip:
                continue
            if retire_if_widowed(conn, arc):
                continue    # the dead hold no dates, and free the survivor
            if _pair_barred(conn, arc["courter"], arc["courtee"]):
                # THE MINOR FENCE (2026-10-04): an arc between a barred pair
                # (a save from before the fence, or a birthday lost) holds no
                # date, and is retired rather than skipped — an active arc
                # keeps both souls "busy" for any other courtship, forever.
                arc["detail"]["outcome"] = "barred"
                _save_detail(conn, arc)
                _set_state(conn, arc, "culminated")
                print(f"[romance] {arc['detail'].get('courter_name')} and "
                      f"{arc['detail'].get('courtee_name')}: arc retired, "
                      f"a minor (or an unknown age) is party to it")
                continue
            # SOURED (OPEN_ITEMS L4038): a pair who have become rivals hold
            # no more dates. Retired, not skipped (an active arc keeps both
            # souls busy for any other courtship).
            if _one(conn, "MATCH (a:Character {id: $a})-[r:IS_RIVAL]-"
                          "(b:Character {id: $b}) RETURN 1 LIMIT 1",
                    {"a": arc["courter"], "b": arc["courtee"]}):
                _retire(conn, arc, "soured", "the pair are rivals now")
                continue
            return arc
    return None


def defer_date(conn, arc, now_min, by_min=60):
    """The moment is not theirs (keep busy, courtee away): try again shortly."""
    arc["detail"]["next_date_min"] = now_min + by_min
    _save_detail(conn, arc)


def defer_arc_id(conn, arc_id, now_min, by_min=DATE_RETRY_MIN):
    """defer_date for a caller that holds only an arc's id (a scene's `date`
    dressing). No verdict, no date spent - the meeting simply did not happen.
    Does nothing for an arc already over. Returns True when it deferred."""
    arc = next((a for a in _load_arcs(conn) if a["id"] == arc_id), None)
    if arc is None or arc["state"] != "active":
        return False
    defer_date(conn, arc, now_min, by_min)
    return True


def defer_pair(conn, a_cid, b_cid, now_min, by_min=DATE_RETRY_MIN):
    """defer_date for the pair's active arc, whichever of them courts. The
    idle engine's failed-hunt ends use it (the search knows only the two
    cids). Returns True when it deferred an arc."""
    arc = arc_for_pair(conn, a_cid, b_cid)
    if arc is None:
        return False
    defer_date(conn, arc, now_min, by_min)
    return True


# ---------------------------------------------------------------------------
# The date itself — the scene's romance dressing
# ---------------------------------------------------------------------------

def _trust_fear(conn, x, y):
    def score(table):
        row = _one(conn, f"MATCH (a:Character {{id: $x}})-[r:{table}]->"
                         f"(b:Character {{id: $y}}) RETURN r.score",
                   {"x": x, "y": y})
        return row[0] if row else None
    return score("TRUST_OF") or 0, score("FEAR_OF") or 0


def _situation_lines(conn, arc):
    """The courtee's situation, as plain clauses — what a person would
    actually weigh (the courtee's prompt)."""
    d = arc["detail"]
    courter, courtee = arc["courter"], arc["courtee"]
    cname = d.get("courter_name", "them")
    lines = []
    their_spouse = _spouse_of(conn, courter)
    if their_spouse and their_spouse["cid"] != courtee:
        lines.append(f"{cname} is bound to {their_spouse['name']} — to take "
                     "this further is adultery, with all it costs when it "
                     "comes out")
    my_spouse = _spouse_of(conn, courtee)
    if my_spouse and my_spouse["cid"] != courter:
        warmth = feel_between(conn, courtee, my_spouse["cid"])["opinion"]
        if warmth >= 25:
            temper = ("a warm one — you would be gambling something real")
        elif warmth <= -10:
            temper = ("a cold, loveless thing — which argues for taking what "
                      "warmth is offered")
        else:
            temper = "neither warm nor cold"
        lines.append(f"you are married to {my_spouse['name']}, and that "
                     f"marriage is {temper}")
    fb = _char_facts(conn, courtee) or {"traits": set(), "noble": False}
    fa = _char_facts(conn, courter) or {"traits": set(), "noble": False}
    for trait, clause in (("Loyal", "you hold loyalty dear — wandering hearts "
                                    "disgust you"),
                          ("Fickle", "your heart has always wandered easily"),
                          ("Chaste", "you prize chastity; your bed is not "
                                     "lightly given"),
                          ("Lustful", "your blood runs hot, and you know it")):
        if trait in fb["traits"]:
            lines.append(clause)
    trust, fear = _trust_fear(conn, courtee, courter)
    if trust >= 40:
        lines.append(f"you trust {cname} deeply")
    elif trust <= -20:
        lines.append(f"you do not trust {cname}")
    if fear >= 25:
        lines.append(f"you are a little afraid of {cname} — weigh whether a "
                     "refusal is safe, and what it might cost you")
    if fa["noble"] and not fb["noble"]:
        lines.append(f"{cname} stands well above your station — this could "
                     "raise you, or ruin you")
    elif fb["noble"] and not fa["noble"]:
        lines.append(f"{cname} stands below your station — stooping has a "
                     "price of its own")
    return lines


# Said to both on every date (10-06): a meeting has a shape, and each turn
# takes it a step - the pair the user watched said one thought eight ways.
_A_MEETING_MOVES = (
    "  * EACH TURN ADDS SOMETHING: the next true thing said or done — a new "
    "question, a confession, a warmer word or a cooler one. A thought already "
    "said needs no saying again in new words. Where you are is a place to "
    "talk, not a place to leave.")


# The courter's line on the LAST meeting (marriage-under-strain P2; Opus's
# text): no chronicler judges the evening any more, so he must know that what
# he leaves unasked is settled without him. The bed itself is already offered
# by the meeting's aim line above.
_LAST_DATE_COURTER_LINE = (
    "  * No later meeting will come. Whatever is left unasked tonight is "
    "settled without you: what passes between you here, in words or in a deed "
    "of two bodies, is all the answer there will be.")


def date_open(conn, a, b, now_min, *, locations=None, fort_id=None,
              room=None, player_id=None, events=None):
    """Called by npc_scene when a scene opens: is this pair's meeting a DATE?
    Returns the scene's romance dressing (roles, ordinal, per-soul prompt
    directives), or None for an ordinary conversation.

    When it IS a date and the caller hands the live room map (`locations`,
    `fort_id`, `room` — npc_scene.open_scene does), the pair's own people are
    SENT OUT of the room before the scene reads who is standing in it
    (send_out.py): a lady's handmaid does not stay for her lady's date. A
    caller without them (a probe) gets the dressing alone, as before.

    A date is a PACED beat: it only opens when the arc says the hour has
    come. A courting pair who merely bump into each other in the buttery the
    same afternoon have an ORDINARY conversation — the reckoning still hears
    it, but no directive dresses it, no verdict scores it, and no date is
    spent. Without this gate every incidental encounter counted, and a keep
    of two idle souls could burn all four dates in a single day."""
    arc = arc_for_pair(conn, a["cid"], b["cid"])
    if not arc:
        return None
    if int(arc["detail"].get("next_date_min", 0)) > now_min:
        return None
    if _pair_barred(conn, a["cid"], b["cid"]):
        # THE MINOR FENCE (2026-10-04): the backstop under date_due, which
        # retires such an arc — no romance dressing for a barred pair, the
        # scene runs as the ordinary talk it is.
        print(f"[romance] no date dressing for {a.get('name') or a['cid']} "
              f"and {b.get('name') or b['cid']}: a minor (or an unknown age) "
              f"is party to it")
        return None
    d = arc["detail"]
    # A DATE IN PROGRESS IS NOT DUE (10-06). Dressing the scene used to leave
    # next_date_min where it was - in the past - so for every pulse the date
    # played, date_due handed the arc back to the pump's date lane, which
    # logged "date due but not the moment: courter-in-parley, courtee-in-parley"
    # (46 times in one date). The hour is held for as long as the scene may
    # last; close_date then sets the real next date (or retires the arc), and a
    # scene that closes without a date to show defers it explicitly.
    from db.npc_scene import SCENE_MAX_MIN
    d["next_date_min"] = int(now_min) + SCENE_MAX_MIN + DATE_HOLD_MARGIN
    _save_detail(conn, arc)
    # THE DATE IS ON: clear the room of the pair's own people. Best-effort —
    # a failure here must never cost the pair their date.
    if locations and room:
        try:
            from db import send_out
            send_out.send_out_pair(
                conn, fort_id, room, a["cid"],
                a.get("name") or arc["detail"].get("courter_name") or "them",
                b["cid"],
                b.get("name") or arc["detail"].get("courtee_name") or "them",
                locations, now_min, player_id, events)
        except Exception as exc:
            print(f"[romance] send-out skipped for the date: {exc}")
    n = int(d.get("dates", 0)) + 1
    last = n >= DATE_MAX
    affair = bool(d.get("affair"))
    courter, courtee = arc["courter"], arc["courtee"]
    cname, ename = d.get("courter_name", "them"), d.get("courtee_name", "them")

    ordinal = {1: "first", 2: "second", 3: "third"}.get(n, f"{n}th")
    courter_lines = [
        f"  * You sought {ename} out because your heart is set on them. This "
        f"is the {ordinal} time you have contrived to be alone together"
        + (" — and you feel it plainly: it is your LAST chance; win them now "
           "or lose them." if last else "."),
        "  * PRESS YOUR SUIT: draw them out and court them as YOU would "
        "— your traits say how (a bold soul is forward, a shy one stumbles "
        "and blushes, a proud one performs). Warmth, small confidences, wit, "
        "a token, a touch of nearness; read how they answer, and press or "
        "ease accordingly.",
    ]
    # WHAT THIS MEETING IS FOR (10-06). Every date used to carry the same
    # "be the one who moves" and nothing else, and the user watched a pair
    # trade metaphors about floods and sturdy boats for eight turns on a
    # bench: a mood with no aim circles. Each date now has an aim of its own,
    # rising: to be known, then nearness (the deeds of two bodies are the
    # handshake's offers - an embrace, a kiss, more - and the other's answer
    # stands), then an answer. Nothing here forces a bed: traits, the place
    # and the other's reply still decide.
    if last:
        courter_lines.append(
            "  * WHAT THIS MEETING IS FOR: an answer. Ask them outright what "
            "they would have between you, and do not part without it. If "
            "their heart is yours and no one is by, you may offer them your "
            "bed; if it is not, hear the refusal.")
    elif n >= 2:
        courter_lines.append(
            "  * WHAT THIS MEETING IS FOR: nearness. Let them feel what you "
            "feel — a touch, a token, a confidence only they hold, words that "
            "say plainly you want them. If the warmth is answered, offer more "
            "with a deed of two bodies (an embrace, a kiss, or more) and let "
            "their answer stand.")
    else:
        courter_lines.append(
            "  * WHAT THIS MEETING IS FOR: to be truly known to each other. "
            "Learn one real thing about them that others do not know, give "
            "one of your own, and part with a reason to meet again.")
    courter_lines.append(_A_MEETING_MOVES)
    if last and _LAST_DATE_COURTER_LINE:
        courter_lines.append(_LAST_DATE_COURTER_LINE)
    if affair:
        courter_lines.append(
            "  * This is no honest courtship — one of you is bound to another. "
            "Discovery hangs over the pair of you: speak low, mind who passes, "
            "and let the danger sharpen you rather than stop you.")

    situation = _situation_lines(conn, arc)
    courtee_lines = [
        f"  * You have begun to see it plainly: {cname} is interested in you — "
        "the way they sought you out just now says as much. This meeting is "
        "them courting you.",
        "  * WEIGH IT AS YOURSELF, not as a flatterer"
        + (": " + "; ".join(situation) + "." if situation else "."),
        "  * Let HOW WELL they woo you matter: a deft, warm suit may move "
        "you; a clumsy or presuming one may cool you. You owe them nothing — "
        "warm to them, hold them off, or refuse outright, as your heart and "
        "your situation direct.",
    ]
    if last:
        courtee_lines.append(
            "  * This dance has gone on long enough — by the end of THIS "
            "meeting, know your own mind, and let your words show it.")
    elif n >= 2:
        courtee_lines.append(
            "  * If you want them nearer, let them come nearer — answer a "
            "touch or an offer as your heart would; if you do not, say so "
            "before it goes further.")
    else:
        courtee_lines.append(
            "  * By the end of this meeting, know whether you would see them "
            "again, and let them know it.")
    courtee_lines.append(_A_MEETING_MOVES)

    head = "SECTION 1.2: THIS MEETING\n"
    return {
        "arc_id": arc["id"], "courter": courter, "courtee": courtee,
        "n": n, "last": last, "affair": affair,
        # the pair's opinion of each other as the date opens: close_date reads
        # the net movement off it for the closing line.
        "mood0": _pair_mood(conn, courter, courtee),
        "directives": {
            courter: head + "\n".join(courter_lines) + "\n\n",
            courtee: head + "\n".join(courtee_lines) + "\n\n",
        },
    }


# ---------------------------------------------------------------------------
# The close - no referee: the pair's own acts are the answer
# ---------------------------------------------------------------------------
# The courtship chronicler (a model that read the transcript and judged
# 'went' / 'choice' / 'narration') is GONE (marriage-under-strain P2, user
# 2026-11-02: an outcome is never decided by a separate model call reading
# someone's words). What a date meant is what the two souls DID in their own
# turns: their `feelings` acts moved the opinion and attraction as they went,
# and an ACCEPTED be_intimate / lie_together between them (the scene's
# sess.bed_rolled_with, set at settle by db/handshake) makes them lovers. The
# LAST meeting that ended with no such act is answered by the one keyed
# acceptance law (courtship_accept_p).

MOOD_WARM = 6      # net opinion the pair moved over a date, both ways summed
MOOD_COLD = -6

# The closing line is NARRATION (the chronicle's, not a soul's voice), so it
# is fixed text, chosen by the outcome and by how the pair's feelings moved.
_CLOSING_LINES = {
    ("lovers", "warm"): "They left together, close and unhurried.",
    ("lovers", "cold"): "They went to bed together, though little warmth "
                        "had passed between them.",
    ("lovers", "flat"): "They left together, and not for the hall.",
    ("rebuffed", "warm"): "They parted kindly, and it was an ending: what "
                          "was asked was refused.",
    ("rebuffed", "cold"): "They parted coldly. What was asked was refused.",
    ("rebuffed", "flat"): "They parted, and it was an ending: the answer "
                          "was no.",
    ("undecided", "warm"): "They parted warmly, and meant to meet again.",
    ("undecided", "cold"): "They parted coldly, nothing settled between "
                           "them.",
    ("undecided", "flat"): "They parted civilly, nothing settled between "
                           "them.",
}


def _pair_mood(conn, a, b):
    """The pair's opinion of each other, summed both ways (the number a
    date's net movement is read off)."""
    return (int(feel_between(conn, a, b)["opinion"])
            + int(feel_between(conn, b, a)["opinion"]))


def closing_line(outcome, moved):
    """The date's fixed closing narration: `outcome` 'lovers' | 'rebuffed' |
    'undecided'; `moved` the net opinion the pair moved over the date."""
    tone = ("warm" if moved >= MOOD_WARM
            else "cold" if moved <= MOOD_COLD else "flat")
    return _CLOSING_LINES[(outcome, tone)]


def close_date(conn, client, date, sess, now_min):
    """The scene is over; now the date COUNTS. Reads what the pair did (no
    model: `client` is accepted for the callers' sake and ignored), applies
    the arc's consequences, and returns what npc_scene must thread into the
    close: {"choice", "outcome", "narration"} - the ending narration (for
    both memories and the transcript's tail). Returns None when the meeting
    never really happened - the arc keeps its turn and tries again."""
    arc = next((a for a in _load_arcs(conn) if a["id"] == date["arc_id"]), None)
    if arc is None or arc["state"] != "active":
        return None
    if len(sess.history) < DATE_MIN_LINES:
        defer_date(conn, arc, now_min, DATE_RETRY_MIN)
        return None

    n, last = date["n"], date["last"]
    a, b = arc["courter"], arc["courtee"]
    # THE DEED IS THE ANSWER: an accepted be_intimate / lie_together was
    # settled mid-scene (handshake._settle_intimacy / _settle_lie_together add
    # the answerer to sess.bed_rolled_with for an NPC pair); the pair's shared
    # intimate hold counts too (a scene closed on a hold already begun).
    done = bool(getattr(sess, "bed_rolled_with", None))
    if not done:
        try:
            from db import handshake as _hs_v
            done = _hs_v.is_intimate_pair(a, b)
        except Exception:
            done = False
    if done:
        choice = "sex"
    elif last:
        # The last meeting ended with no act that answered: the one
        # acceptance law, keyed so a replay answers the same.
        att = feel_between(conn, b, a)["attraction"]
        choice = "sex" if h01(f"{arc['id']}|answer") \
            < courtship_accept_p(att) else "decline"
    else:
        choice = "undecided"

    # How the pair's own feelings moved over the date (their `feelings` acts
    # wrote them live); date_open stamped the starting opinion.
    moved = 0
    if date.get("mood0") is not None:
        try:
            moved = _pair_mood(conn, a, b) - int(date["mood0"])
        except Exception:
            moved = 0

    d = arc["detail"]
    d["dates"] = n
    outcome = {"sex": "lovers", "decline": "rebuffed"}.get(choice, "undecided")
    d["history"].append({"n": n, "choice": choice, "moved": moved,
                         "min": now_min})
    if choice == "sex":
        from db.lifecycle_engine import consummate
        from db import lovers as _lovers
        # lovers.bind is the one writer of a live lover tie (records
        # became_lovers); on_intimacy would, for an unwed pair, only open a
        # one-night matter.
        _lovers.bind(conn, a, b)
        d["outcome"] = "lovers"
        _set_state(conn, arc, "culminated")
        # The scene may already have rolled the act (the talk went THERE);
        # the dice speak once a night, so only roll the close if it did not.
        if not sess.bed_rolled_with:
            consummate(conn, a, b, f"romance|{arc['id']}|{n}")
    elif choice == "decline":
        d["outcome"] = "rebuffed"
        _set_state(conn, arc, "culminated")
        try:
            from db import affect
            affect.feel(conn, a, stress=REBUFF_STRESS,
                        why="their suit was refused", tag="romance/rebuffed")
        except Exception:
            pass
    else:
        lo, hi = DATE_GAP_MIN
        d["next_date_min"] = now_min + lo + int(h01(f"{arc['id']}|gap|{n}")
                                                * (hi - lo))
    # THE LOVE BAR, FOR AN EVENING THAT WAS ACTUALLY SPENT (2026-09-17). A
    # courting date is company of the one kind the social bar cannot stand
    # in for, so both of them are fed for it - unless it ended as a refusal,
    # which is the one evening that feeds nobody. needs is not a module-level
    # import here on purpose: romance is loaded on the world-gen path too,
    # and this must never be what makes a forge fail.
    # A date that ends in bed is paid by the bed: fire_reckoning's intimacy
    # lane fills love 60 for a bed shared right after this close, so the
    # date's own +15 would be a double (2026-09-17). Only a date that stayed
    # a date earns it.
    if choice not in ("decline", "sex"):
        try:
            from db import needs as _needs_rd
            for _who in (a, b):
                _needs_rd.fill(conn, _who, now_min, why="a courting date",
                               social=10, ease=5)  # bf1107 non_intimacy_fills_desire: a date that stayed a date feeds company, not the sex drive (DATE_LOVE unused)
        except Exception as _nde:
            print(f"[needs] date fill skipped: {_nde}")
    _save_detail(conn, arc)
    print(f"[romance] date {n} of {d.get('courter_name')} and "
          f"{d.get('courtee_name')}: moved {moved:+d}, "
          f"{d.get('courtee_name')} answers '{choice}'"
          + (f" - next in {(d['next_date_min'] - now_min) // 60}h"
             if choice == "undecided" else ""))
    return {"choice": choice, "outcome": outcome,
            "narration": closing_line(outcome, moved)}
