"""The page's daily word (user, 2026-10-19).

The lord is not to be hunted down all day. Letters go to his desk
(post_engine.desk_room_of) and lie there until he gathers them; and a case
brought before the courts of his ground is INVISIBLE to him (his docket, the
Moot Roll, his sitting - justice_engine.lord_told) until someone tells him.

Once a game day, after the household has risen, his page brings him ONE word
that carries both: how many letters wait on his desk (only when new ones have
come since he was last told), and the charges and grievances laid on his
ground that nobody has told him of. It rides the ordinary word door
(word.send_word, scope household, the page as bearer): the page walks up and
says it in his own words (no canned speech), it waits while the lord is in
talk or away, and if he is away too long his steward writes it instead. On
delivery word.py marks each carried case told (case_ids), and it comes onto
his docket.

LLM-free. Called from db/lord_day.py on the idle pulse.
"""
import threading

# How many charges one visit names; the rest wait for tomorrow's word.
MAX_CASES = 3
# The page speaks between the household's rising + this and DAY_END_H.
AFTER_RISING_MIN = 30
DAY_END_H = 20
# A carried case whose word never landed may be carried again after this.
RESEND_MIN = 1440
# Nothing to say: look again no sooner than this.
RECHECK_MIN = 30

# crime-flow C2.1: an NPC-opened inquiry on his ground is reported too (no silent swallowing)
OPEN_STATES = ["inquiry", "grievance", "accused", "bound_over", "tried"]

_last_check = {"min": -10 ** 9}


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _ground(pid):
    from justice_api import _player_counties
    places, counties = _player_counties(pid)
    return list(dict.fromkeys(list(places) + list(counties)))


def _open_cases(conn, pid, spots):
    """Open cases on the lord's ground, not against him, oldest first."""
    from db import justice_engine as je
    if not spots:
        return []
    out = []
    for (cid,) in _rows(conn,
                        "MATCH (k:CaseNode) WHERE k.state IN $st "
                        "AND (k.fort_id IN $s OR k.county_id IN $s) "
                        "AND (k.accused_id <> '' OR k.state = 'inquiry') "
                        "AND k.accused_id <> $p "
                        "RETURN DISTINCT k.id ORDER BY k.id",
                        {"st": OPEN_STATES, "s": spots, "p": pid}):
        case = je.case_of(conn, cid)
        if case:
            out.append(case)
    out.sort(key=lambda k: (int(k.get("minted_minute") or 0), k["id"]))
    return out


def _official_inquiry(conn, pid, case):
    """crime-flow FR2 [3]: an inquiry the page may report is an OFFICE one on his ground - opened by no
    one (an audit, a found body) or by one of his own seated officers - and never one into a deed the
    lord himself did: a covert NPC inquiry (or one into his own crime) is not the page's to know."""
    from db import deeds
    from db.opening_hook import _seated_council_ids
    by = str(((case.get("detail_obj") or {}).get("inquiry") or {}).get("by") or "")
    if by and by not in _seated_council_ids(conn, pid):
        return False
    did = case.get("deed_id") or ""
    if did and any(c == pid and r in deeds.DOER_ROLES for c, r in deeds.involved(conn, did)):
        return False
    return True


def seed_told(conn, pid, ms):
    """A world that predates this rule: every case already open on his
    ground was already on his docket, so it counts as told. Once."""
    if ms.get("told_seeded"):
        return 0
    from db import justice_engine as je
    from db import word
    now_min = word._now(conn)
    n = 0
    # Unconditionally: until told_seeded is saved the rule is not armed and
    # lord_told answers True for everything, so it cannot pick these out.
    for case in _open_cases(conn, pid, _ground(pid)):
        if case.get("state") == "inquiry":
            continue        # FR2 [3]: a covert inquiry is never stamped told on boot
        if not (case.get("detail_obj") or {}).get("lord_told"):
            je.mark_lord_told(conn, case["id"], now_min)
            n += 1
    ms["told_seeded"] = int(now_min)
    from db import matters as mt
    mt.save_matters_state(conn, ms)
    print(f"[daily_word] seeded: {n} open case(s) already before the lord")
    return n


def _case_fact(conn, case, pid=""):
    """One plain sentence for the page to put in his own words (DATA for the
    model; tok() name slots)."""
    from db import word
    from justice_api import matter_of
    matter = matter_of(case.get("crime") or "")
    det = case.get("detail_obj") or {}
    if case.get("state") == "inquiry":
        # crime-flow C2.1: an inquiry is covert and names no doer (its accused_id is
        # truth the lord does not hold): who opened it, into what, and the wronged soul
        by = (det.get("inquiry") or {}).get("by") or ""
        vic = case.get("victim_id") or ""
        line = (f"{word.tok(by)} has opened an inquiry into {matter}" if by and by != pid
                else f"An inquiry has been opened into {matter}")
        if vic and vic != pid:
            line += f", a wrong done to {word.tok(vic)}"
        return line + "."
    from db import justice_engine as je
    # FR11 N5: a by-face case not yet faced names no doer (as _pass's subjects and the case file)
    accused = "a soul as yet unnamed" if je.face_pending(case) else word.tok(case["accused_id"])
    accuser = case.get("accuser_id") or ""
    if accuser and accuser == pid:
        line = (f"A charge of {matter} has been laid against {accused} in "
                f"the lord's own name, by the law of his land.")
    elif case.get("state") == "grievance":
        if accuser:
            line = (f"{word.tok(accuser)} has a grievance against {accused} "
                    f"- {matter} - that nobody has yet pressed.")
        else:
            line = (f"There is talk of {matter} done by {accused}, and "
                    f"nobody has yet pressed it.")
    elif accuser:
        line = (f"{word.tok(accuser)} has laid a charge of {matter} against "
                f"{accused}.")
    else:
        line = f"A charge of {matter} has been laid against {accused}."
    took = det.get("chancellor_cid") if det.get("chancellor_took") else ""
    if took:
        # crime-flow C2.1 (PLAN §9 Q1): the chancellor's intake is REPORTED, never swallowed
        line += (f" {word.tok(took)}, the chancellor, has taken it up and will put it "
                 f"before the lord's moot.")
    court = case.get("court") or ""
    if court == "shire":
        line += " It goes before the shire court."
    elif court == "church":
        line += " It goes before the church court."
    return line


def _and_list(items):
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _seals_on_desk(conn, pid, since_min, cap=3):
    """The seals a page would know on the outside of the new letters: the
    house or title a TITLED sender seals with ("the seal of the Earldom of
    Aldmere"). A plain soul's seal says nothing, and the page cannot read a
    letter - so no personal name is ever named here."""
    try:
        from db import post_engine as pe
        desk = pe.desk_room_of(conn, pid)
        senders = []
        for l in sorted(pe.all_letters(conn),
                        key=lambda x: (x.get("delivered_minute", 0), x["id"])):
            if l.get("recipient_cid") != pid \
                    or l.get("state") != "delivered_room" \
                    or not desk or l.get("drop_room") != desk \
                    or int(l.get("delivered_minute") or 0) <= since_min:
                continue
            s = l.get("sender_cid") or ""
            if s and s not in senders:
                senders.append(s)
        out = []
        for s in senders:
            r = conn.execute(
                "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                "RETURN t.name ORDER BY t.id LIMIT 1", {"c": s})
            name = r.get_next()[0] if r.has_next() else ""
            if name:
                seal = f"the seal of the {name}" if not name.lower().startswith(
                    "the ") else f"the seal of {name}"
                if seal not in out:
                    out.append(seal)
            if len(out) >= cap:
                break
        return out
    except Exception as exc:
        print(f"[daily_word] seals skipped: {exc}")
        return []


def _mail(conn, pid):
    try:
        from db import post_engine as pe
        return pe.unread_for(conn, pid) or {}
    except Exception as exc:
        print(f"[daily_word] mail count skipped: {exc}")
        return {}


_PASS_LOCK = threading.Lock()


def pass_(conn, events, now_min):
    """Send today's word if it is due and there is something to tell.
    Returns the word's event id, or None. ONE pass at a time (11-24 playtest: three slow
    /api/idle/pulse requests overlapped, each saw daily_word_day unset and recorded the same
    word twice within 2 ms): an overlapping pulse skips, the day's flag is set by the first."""
    if not _PASS_LOCK.acquire(blocking=False):
        return None
    try:
        return _pass(conn, events, now_min)
    finally:
        _PASS_LOCK.release()


def _pass(conn, events, now_min):
    from db import word
    from db import needs
    from db import matters as mt
    from db import justice_engine as je
    if needs.SPAN_SUSPEND:
        return None
    try:
        # BEFORE the span / day / recheck / rising guards: a case pressed after the
        # day's word, overnight or in a span is the chancellor's all the same, so it
        # is on the Roll by Monday's 00:05 seeding (bf1104c W3)
        _pid0 = word._player(conn)
        if _pid0:
            je.chancellor_intake(conn, _pid0, int(now_min))
    except Exception as exc:
        print(f"[daily_word] chancellor intake skipped: {exc}")
    try:
        from db import span_engine
        if span_engine.is_open(conn):
            return None
    except Exception as exc:
        print(f"[daily_word] span test skipped: {exc}")
        return None
    pid = word._player(conn)
    if not pid:
        return None
    ms = mt.load_matters_state(conn)
    seed_told(conn, pid, ms)

    now_min = int(now_min)
    day = now_min // 1440
    from db import opening_pace
    if not opening_pace.gate(conn, now_min):
        return None         # the opening pace: no charge is minted for a day it cannot walk (they wait, undropped)
    if int(ms.get("daily_word_day") or -1) == day:
        return None
    if now_min - _last_check["min"] < RECHECK_MIN:
        return None
    import world_clock
    d, mm = world_clock.split_tick(now_min)
    lo = (world_clock.rising(d) if d is not None else 6 * 60) \
        + AFTER_RISING_MIN
    if not (lo <= mm < DAY_END_H * 60):
        return None
    seat = word.seat_of(conn, pid)
    if not seat:
        return None
    # Away, the word is still sent: the word door holds household word until
    # he is home, and after AWAY_LETTER_MIN his steward writes it to him. The
    # desk's count is only news to a lord standing in his own house.
    at_seat = word.lord_place(conn, pid) == seat \
        and not word._lord_travelling(conn, pid)
    _last_check["min"] = now_min

    facts, subjects, carried = [], [], []
    mail = _mail(conn, pid) if at_seat else {}
    on_desk = int(mail.get("on_desk") or 0)
    newest = int(mail.get("newest_minute") or 0)
    told_mail = int(ms.get("daily_word_mail_min") or 0)
    if on_desk and newest > told_mail:
        facts.append(f"{on_desk} letter{'s' if on_desk != 1 else ''} "
                     f"{'lie' if on_desk != 1 else 'lies'} unread on the "
                     f"lord's desk, waiting for him.")
        seals = _seals_on_desk(conn, pid, told_mail)
        if seals:
            facts.append("The page knows the seals on the new ones: "
                         + _and_list(seals) + ".")

    waiting = []
    carried_open = word.open_case_ids(conn)       # an open daily_word already carries these
    for case in _open_cases(conn, pid, _ground(pid)):
        if case["id"] in carried_open:
            continue
        if case.get("state") == "inquiry":
            # covert: reported unless it has already reached him (his own, told, or in its
            # circle). NOT je.lord_told: holding the deed is not knowing of the inquiry.
            from cases_api import inquiry_reached
            if inquiry_reached(pid, case) or not _official_inquiry(conn, pid, case):
                continue
        elif je.lord_told(conn, pid, case):
            continue
        # a case the chancellor took is REPORTED all the same (crime-flow C2.1, PLAN §9 Q1:
        # no silent swallowing); _case_fact names his taking it up for the moot
        sent = int((case.get("detail_obj") or {}).get("lord_word_min") or 0)
        if sent and now_min - sent < RESEND_MIN:
            continue            # already on its way to him
        waiting.append(case)
    for case in waiting[:MAX_CASES]:
        facts.append(_case_fact(conn, case, pid))
        carried.append(case["id"])
        _det = case.get("detail_obj") or {}
        if case.get("state") == "inquiry":
            _who = ((_det.get("inquiry") or {}).get("by") or "", case.get("victim_id"))
        else:
            # crime-flow FR8b (O1): a by-face case not yet faced names no doer to him
            _who = (case.get("accuser_id"), "" if je.face_pending(case) else case["accused_id"],
                    _det.get("chancellor_cid") if _det.get("chancellor_took") else "")
        subjects.extend(c for c in _who if c and c != pid)
    if len(waiting) > MAX_CASES:
        more = len(waiting) - MAX_CASES
        facts.append(f"{more} more matter{'s' if more != 1 else ''} for the "
                     f"court must wait for another day's telling.")
    if not facts:
        return None

    page = ""
    try:
        from db.household_generator import page_of
        page = page_of(conn, pid) or ""
    except Exception as exc:
        print(f"[daily_word] page lookup skipped: {exc}")
    ev_id = word.send_word(conn, facts=facts,
                           subjects=list(dict.fromkeys(subjects)),
                           origin_id=seat, scope=word.HOUSEHOLD,
                           kind="daily_word", bearer=page or None,
                           at_minute=now_min, case_ids=carried)
    if not ev_id:
        print("[daily_word] the word was not recorded")
        return None
    for cid in carried:
        case = je.case_of(conn, cid)
        if case:
            case["detail_obj"]["lord_word_min"] = now_min
            je._save_case_detail(conn, case)
    ms = mt.load_matters_state(conn)
    ms["daily_word_day"] = day
    if on_desk and newest > told_mail:
        ms["daily_word_mail_min"] = newest
    mt.save_matters_state(conn, ms)
    print(f"[daily_word] the page has word for the lord: "
          f"{on_desk} letter(s) on the desk, {len(carried)} case(s)")
    return ev_id
