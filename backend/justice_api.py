"""
Justice endpoints (justice epic M1; the moot, Crimes & Punishment C5a) —
the Moot Roll panel's data.

The server composes the sentences; the client renders rows. Dooms are
spoken at the lord's weekly moot (a scene: the court parley), never through
this API. The roll shows what the NEXT sitting will do: the most severe
matters HEARD before the judge, the rest READ out and doomed by the
Chancellor; matters bound over to the SHIRE (the hundred is folded into the
moot); and the dooms lately spoken.

The player's DEEDS (Crimes & Punishment C5b) are here too: /api/justice/deeds
is the Journal's Deeds section (what he knows, what was done to him and his,
what he has done and who saw it), and `deeds_for_dossier` is the block a
character's dossier carries (player_api). Every sentence is the server's:
deeds.render_known / render_secret / render_charge; the client only lays
rows out.

Wire-up (main.py, after justice_engine.configure):
    import justice_api
    justice_api.configure(conn)
    app.include_router(justice_api.router)
"""
import datetime

from fastapi import APIRouter, HTTPException

from db import justice_engine, justice_model, plots

router = APIRouter()

_conn = None


def configure(conn):
    global _conn
    _conn = conn


def _player_id():
    res = _conn.execute(
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id ORDER BY c.id LIMIT 1")
    if res.has_next():
        return res.get_next()[0]
    raise HTTPException(status_code=404, detail="No player character")


def _name_of(cid):
    if not cid:
        return ""
    res = _conn.execute("MATCH (c:Character {id: $id}) RETURN c.name",
                        {"id": cid})
    return (res.get_next()[0] or "") if res.has_next() else ""


_DOOM_LINES = {
    "bot": "doomed to pay bot to the wronged",
    "wite": "doomed to pay a wite to the hall",
    "gaol": "doomed to the cells",
    "wergild": "doomed to pay the blood-price",
    "bind_over": "bound over to the shire",
    "pardon": "pardoned before the hall",
    "acquitted": "cleared by the court",
    "acquitted_by_oath": "sworn clear",
    "ordeal_clean": "cleared by the iron",
    "guilty": "found guilty: bot and wite",
    "guilty_wergild": "found guilty: the blood-price",
    "executed": "hanged",
    "condemned": "condemned, held for the rope",
    "outlawed": "outlawed",
    # Crimes & Punishment C9 — the dooms that mark
    "stocks": "a day in the stocks",
    "flog": "flogged before the moot",
    "brand": "branded a thief",
    "banish": "banished from the county",
    # Church court dooms
    "penance": "doomed to penance",
    "public_penance": "doomed to public penance",
    "excommunicated": "excommunicated",
    "absolved": "absolved by the church",
    "pardoned": "pardoned before the hall",
    "moot": "beyond the doom of men",
    # CASES C1: an inquiry closed with nobody charged (justice_engine.close_inquiry)
    "no_fault": "closed: no fault found",
}


def _severity_word(sev):
    sev = int(sev or 0)
    if sev >= 8:
        return "a grievous matter"
    if sev >= 5:
        return "a serious matter"
    if sev >= 3:
        return "a lesser matter"
    return "a small matter"


def _row(case):
    # an occurrence inquiry (shortfall, found_dead...) has no entry in the
    # doom book: it must never read as a theft (classify's fallback)
    spec = justice_model.spec_or_none(case["crime"])
    word = (justice_model.case_word(case["crime"]) if spec
            else str(case["crime"] or "matter").replace("_", " "))
    accused = _name_of(case["accused_id"])
    if not accused and not (case.get("detail_obj") or {}).get("inquiry"):
        accused = "a soul unknown"
    doom = (case.get("detail_obj") or {}).get("doom") or {}
    doom_line = ""
    if doom and doom.get("by") == "inquiry":
        doom_line = "closed: no fault found"
    elif doom:
        by = {"steward": "the steward's", "lord": "my lord's",
              "moot": "the moot's", "shire": "the shire's"}.get(
                  doom.get("by"), "the court's")
        doom_line = (f"{_DOOM_LINES.get(doom.get('kind'), 'doomed')}, "
                     f"by {by} word")
        if doom.get("owed") and spec:
            doom_line += f" — {justice_model.classify(case['crime'])['word']}"
    line = f"The matter of the {word}" + (f": {accused}" if accused else "")
    victim = _name_of(case["victim_id"])
    if victim:
        line += f", against {victim}"
    # THE LORD'S OWN PRESS (2026-10-12): a case he laid, still open, may be
    # withdrawn before it is heard (POST /api/justice/withdraw). The server
    # refuses a called sitting's case; this only says the button may show.
    pressed_by_you = False
    pid = ""
    try:
        pid = _player_id()
        pressed_by_you = bool(case.get("accuser_id")) and case.get("accuser_id") == pid
    except Exception:
        pressed_by_you = False
    can_withdraw = (pressed_by_you
                    and case["state"] in ("accused", "bound_over")
                    and not doom)
    pardonable_staged, pardon_label = False, ""
    if (_conn is not None and pid and case.get("state") == "settled"
            and doom.get("kind") in ("condemned", "stocks", "flog")):
        try:
            import cases_api
            pardonable_staged, pardon_label, _pk = cases_api.pardon_status(_conn, pid, case)
        except Exception:
            pardonable_staged, pardon_label = False, ""
    return {
        "id": case["id"],
        "state": case["state"],
        "crime": case["crime"],
        "word": word,
        "line": line,
        "doom_line": doom_line,
        "day": int(case.get("minted_minute") or 0) // 1440,
        "court": case["court"],
        "severity": (int(spec["severity"]) if spec else 0),
        "pressed_by_you": pressed_by_you,
        "can_withdraw": bool(can_withdraw),
        "pardonable_staged": bool(pardonable_staged),
        "pardon_label": pardon_label,
    }


def _now_abs():
    try:
        from db import drama_engine
        return int(drama_engine.now_abs(_conn))
    except Exception:
        return 0


def _today_ord():
    res = _conn.execute("MATCH (g:GameState) RETURN g.current_date")
    row = res.get_next() if res.has_next() else None
    return row[0].toordinal() if row and row[0] else 0


def _next_moot_day(today, now_abs):
    """The next sitting's day: today until the moot has risen, else the next
    moot day."""
    start = today
    if justice_model.is_moot_day(today) and now_abs >= (
            today * 1440 + justice_model.MOOT_HOUR * 60
            + justice_model.MOOT_DURATION_MIN):
        start = today + 1
    return justice_model.next_moot_day(start)


def _next_shire_day(today, now_abs=None):
    """The next quarter day whose sitting has not yet risen (shire_session.next_sitting_day);
    by the day alone when the minute is not given."""
    if now_abs is not None:
        try:
            from db import shire_session as _ss
            return int(_ss.next_sitting_day(int(now_abs)))
        except Exception as exc:
            print(f"[justice] the shire's day unread: {exc}")
    for d in range(today, today + 400):
        if justice_model.is_shire_day(d):
            return d
    return today


def _shire_case_line(case, today, now_abs):
    """'The shire sits in 82 days, on Lady Day, 25 March.' for one bound case: the day that will
    HEAR it (shire_session.hearing_day - the same rule as the case file and the charge line)."""
    try:
        from db import shire_session as _ss
        stake = _ss.player_stake(_conn, case)
        cty, kid = case.get("county_id") or "", case.get("id") or ""
        day = _ss.hearing_day(_conn, now_abs, cty, stake=stake, case_id=kid)
        words = _ss.sitting_words(_conn, now_abs, cty, stake=stake, case_id=kid)
        return (f"The shire sits {_days_phrase(day - today)}"
                + (f", on {words}." if day > today and words else "."))
    except Exception as exc:
        print(f"[justice] the shire's day for {case.get('id')} unread: {exc}")
        return f"The shire sits {_days_phrase(_next_shire_day(today, now_abs) - today)}."


def _days_phrase(n):
    return "today" if n <= 0 else ("tomorrow" if n == 1 else f"in {n} days")


def _player_counties(pid, conn=None):
    """(places, counties): the ids of the ground the player holds - his
    seats' capitals and forts, and the counties above them. The moot hears
    every hall case in the counties he holds."""
    conn = conn or _conn
    from db import council_session as _cs_pc
    def _load():
        places, counties = [], []
        res = conn.execute(
            "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
            "-[:CAPITAL_LOCATION]->(cap:LocationNode) "
            "OPTIONAL MATCH (cap)-[:CONTAINS]->"
            "(f:LocationNode {type: 'Fortification'}) "
            "RETURN cap.id, cap.type, f.id ORDER BY cap.id, f.id", {"p": pid})
        while res.has_next():
            cap, cap_type, fort = res.get_next()
            for x in (cap, fort):
                if x and x not in places:
                    places.append(x)
            county = cap if cap_type == "County" else (
                justice_engine.county_of(conn, cap) if cap else "")
            if county and county not in counties:
                counties.append(county)
        return (places, counties)
    p, c = _cs_pc.memo(("player_counties", id(conn), pid), _load)
    return list(p), list(c)


# ---------------------------------------------------------------------------
# The player's deeds (Crimes & Punishment C5b) - the Journal's Deeds section,
# the Moot Roll's "against you" rows and the dossier's Deeds block. Every
# sentence below is composed by deeds.render_* (the server's renderers); the
# client lays rows out and never writes a deed's prose.
# ---------------------------------------------------------------------------

# deeds.render_known appends the deed's STATUS to its sentence ("; it stands
# before the court"). The row carries the status as its own field, so the
# sentence is cut where the renderer's status tail begins.
_STATUS_TAILS = ("; it has been answered for", "; the doom spoken on it:",
                 "; it stands before the court", "; it is bound over to the shire court")


def _clean_sentence(text):
    text = text or ""
    cut = [text.find(t) for t in _STATUS_TAILS if t in text]
    if cut:
        text = text[:min(cut)] + "."
    return text


def _date_label(minute, since_year=0, today=None):
    """'12 October' for a minute stamp (the deed's own day), with the year
    ('12 October 1061') when it is not the current game year (`today`, a day
    ordinal); 'since 1180' for a state kept hidden with a stated start year
    (a concealment - world-gen gives it a stand-in minute inside that year, a
    precision it never had) or with no day of its own."""
    if since_year:
        return f"since {int(since_year)}"
    if not minute or int(minute) < 1440:
        return ""
    try:
        d = datetime.date.fromordinal(int(minute) // 1440)
        label = f"{d.day} {d.strftime('%B')}"
        if today:
            if d.year != datetime.date.fromordinal(int(today)).year:
                label += f" {d.year}"
        return label
    except Exception:
        return ""


def _day_label(day_ord, today):
    if day_ord - today <= 0:
        return "today"
    d = datetime.date.fromordinal(day_ord)
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B')}"


def _doomed_label(kind_or_text):
    line = _DOOM_LINES.get(kind_or_text) or str(kind_or_text or "")
    if line.startswith("doomed to "):
        return "Doomed: " + line[len("doomed to "):]
    return (line[:1].upper() + line[1:]) if line else "Doomed"


def _case_of_deed(conn, deed_id, ctx=None):
    if ctx is not None and deed_id in ctx["inv"]:
        if "case_obj" in ctx:
            return ctx["case_obj"].get(deed_id)
        kid = ctx["case_id"].get(deed_id)
        return justice_engine.case_of(conn, kid) if kid else None
    res = conn.execute("MATCH (k:CaseNode) WHERE k.deed_id = $d "
                       "RETURN k.id ORDER BY k.id", {"d": deed_id})
    if res.has_next():
        return justice_engine.case_of(conn, res.get_next()[0])
    return None


def _deed_status(deed, case, next_moot, today):
    """(status_key, label) - where the deed stands in the law. key is one of
    unpressed | pressed | church | shire | doomed | absolved | moot | none."""
    if deed.get("absolved"):
        return "absolved", "Absolved"
    if case:
        st, court = case.get("state"), case.get("court")
        if st == "settled":
            kind = ((case.get("detail_obj") or {}).get("doom") or {}).get(
                "kind") or deed.get("punishment") or ""
            return "doomed", _doomed_label(kind)
        if st == "moot":
            return "moot", "No soul stands to answer it"
        if st == "inquiry":
            return "unpressed", "Under inquiry"
        if st in ("grievance", "lapsed"):
            return "unpressed", "Unpressed"
        if court == "church":
            return "church", "Before the church court"
        if court == "shire" or st in ("bound_over", "tried"):
            return "shire", "Before the shire"
        if st == "accused":
            when = _day_label(next_moot, today)
            return "pressed", ("Pressed — before the moot "
                               + ("today" if when == "today"
                                  else f"on {when}"))
    if deed.get("punishment"):
        return "doomed", _doomed_label(deed["punishment"])
    if deed.get("crime_key"):
        return "unpressed", "Unpressed"
    return "none", ""


# The states a case carries information in. grievance / lapsed say only "nothing
# done" (the old status already reads them "Unpressed") and are never passed.
_INFO_STATES = ("inquiry", "accused", "bound_over", "tried", "settled", "moot")
_CLEARED_DOOMS = ("acquitted", "acquitted_by_oath", "ordeal_clean", "no_fault")
_FORGIVEN_DOOMS = ("pardon", "pardoned", "penance", "public_penance")


def outcome_known(conn, pid, case, spots=None):
    """Does the lord know how this SETTLED (or moot-closed) case ended? case_view's gate, shared with
    moot_past: word of the case reached him, he was a party or its inquirer, his own court doomed it
    (`spots` = his places and counties), or he holds the doom itself (the judgement deed)."""
    from db import case_trail, deeds as _dd_cv
    det = case.get("detail_obj") or {}
    if spots is None:
        places, counties = _player_counties(pid, conn)
        spots = set(places) | set(counties)
    _own_doom = ((det.get("doom") or {}).get("by") == "lord"
                 and (case.get("fort_id") in spots or case.get("county_id") in spots))
    return bool(
        _own_doom or
        det.get("lord_told") or case.get("accused_id") == pid
        or case.get("accuser_id") == pid
        or (det.get("inquiry") or {}).get("by") == pid
        or pid in case_trail._inquiry_circle(det)
        or _dd_cv.via_of(conn, pid, f"deed_judgement_{case['id']}"))


def case_view(conn, pid, case, spots=None, namer=None):
    """(case or None, hidden): the lord's view of the raw `case` on a deed he
    holds. KNOWLEDGE GATE (deeds book P1.1): the case is passed ONLY when the
    lord knows it by cases_api._known_row's rule (inquiry / charged states),
    or, for a settled or moot one, when justice_engine.lord_told holds. A
    covert inquiry by another soul, or a charge he was never told of, is None
    and `hidden` True: nothing about the row may then show the law's hand,
    its recorded doom included. A grievance or a lapsed case is None, not
    hidden (it holds nothing to hide)."""
    if not case or case.get("state") not in _INFO_STATES:
        return None, False
    try:
        if case["state"] in ("settled", "moot"):
            # NOT justice_engine.lord_told: its deed-holding branch is true for every deed this
            # window renders, so a covert inquiry closed "no fault", or a doom in another county
            # he was never told of, would show its end on his row (review 11-26). He knows the
            # outcome when word of the case reached him, when he was a party or its inquirer, or
            # when he holds the doom itself (the judgement deed, deeds book P7).
            known = outcome_known(conn, pid, case, spots)
        else:
            import cases_api
            if spots is None:
                places, counties = _player_counties(pid, conn)
                spots = set(places) | set(counties)
            if namer is None:           # _known_row words its label through the namer
                from db import deeds as _dd_nm
                namer = _dd_nm.viewer_namer(conn, pid)
            known = bool(cases_api._known_row(
                conn, pid, case["id"], spots, namer))
    except Exception as exc:
        print(f"[justice_api] case view skipped: {exc}")
        known = False
    return (case, False) if known else (None, True)


def standing(deed, case, *, pid="", hidden=False, looking=0, next_moot=0,
             today=0):
    """Where a deed stands in the law, as the LORD may know it (deeds book P1.2):
    {"looked": 0|1|2, "charged": 0|1|2, "end": ""|"doomed"|"cleared"|"forgiven",
    "label": str}, derived from the same facts _deed_status reads and worded
    with its words. `case` is a case_view's KNOWN case (None when there is none
    or he does not know it); `hidden` that a case exists he does not know, so
    the deed's own recorded doom / absolution is not his to read either;
    `looking` the lord's own look-into of the deed (0 | 1 under way | 2 done).
    looked: 1 an inquiry stands (or his own spymaster is at it), 2 it was and
    he took part (opened it, or it reached him: case_trail._inquiry_circle -
    never the mere fact that someone once looked, which a charge he was told
    of must not reveal). charged: 1 someone stands charged and unheard
    (accused / bound_over), 2 heard (tried, or doomed with a soul accused).
    label: the court / doom phrase, "" when nothing has been done."""
    out = {"looked": int(looking or 0), "charged": 0, "end": "", "label": ""}
    d = dict(deed or {})
    case = case or None
    st = (case or {}).get("state") or ""
    det = (case or {}).get("detail_obj") or {}
    doom = det.get("doom") or {}
    if hidden:
        d["punishment"], d["absolved"] = "", False
    if st == "inquiry":
        out["looked"] = 1
    elif case and not out["looked"] and pid:
        from db import case_trail
        if (det.get("inquiry") or {}).get("by") == pid \
                or pid in case_trail._inquiry_circle(det):
            out["looked"] = 2
    if st in ("accused", "bound_over"):
        out["charged"] = 1
    elif st == "tried" or (st == "settled" and case.get("accused_id")
                           and doom.get("by") != "inquiry"
                           and doom.get("kind") != "no_fault"):
        out["charged"] = 2
    ended = st == "settled" or (not case and (d.get("punishment")
                                              or d.get("absolved")))
    if ended:
        kind = doom.get("kind") or d.get("punishment") or ""
        if kind in _CLEARED_DOOMS:
            out["end"] = "cleared"
        elif kind in _FORGIVEN_DOOMS or (not kind and d.get("absolved")) \
                or d.get("absolved_by") in ("pardon", "penance", "recant", "lord"):
            out["end"] = "forgiven"
        else:
            out["end"] = "doomed"
        out["label"] = (_doomed_label(kind) if kind else
                        ("Absolved" if out["end"] == "forgiven" else "Doomed"))
        return out
    d["punishment"], d["absolved"] = "", False     # an open matter: only the court's hand
    key, label = _deed_status(d, case, next_moot, today)
    out["label"] = "" if (key in ("unpressed", "none")
                          and label in ("", "Unpressed")) else label
    if not out["label"] and out["looked"]:
        out["label"] = "Under inquiry" if out["looked"] == 1 else "Looked into"
    return out


def _player_kin(conn, pid):
    """The player, his spouse(s) and his children - 'you or yours'."""
    kin = {pid}
    for q in ("MATCH (a:Character {id: $p})-[:MARRIED_TO]-(b:Character) "
              "RETURN DISTINCT b.id",
              "MATCH (a:Character {id: $p})-[:IS_PARENT_OF]->(b:Character) "
              "RETURN DISTINCT b.id"):
        res = conn.execute(q, {"p": pid})
        while res.has_next():
            kin.add(res.get_next()[0])
    return kin


def _own_words(conn, pid, deed, now):
    """The lord's own sentence about a deed of his: the words he holds about
    it himself (world-gen's secrets: INVOLVED_IN.text, first person), else
    deeds.render_secret, else the court's neutral charge."""
    from db import deeds
    res = conn.execute(
        "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
        "RETURN r.text ORDER BY r.seq, r.role", {"c": pid, "d": deed["id"]})
    while res.has_next():
        t = (res.get_next()[0] or "").strip()
        if t:
            return t
    text = deeds.render_secret(conn, pid, deed)
    if text:
        return _clean_sentence(text)
    text = _clean_sentence(deeds.render_charge(conn, deed, now, viewer=pid))
    for lead in ("You know that ", "You were told that "):
        if text.startswith(lead):
            text = text[len(lead):]
            text = text[:1].upper() + text[1:]
    return text


def _deed_roles(conn, deed_id, inv=None):
    """(actors, doers, victims): doers = actor | partner | turner."""
    from db import deeds
    if inv is None:
        inv = deeds.involved(conn, deed_id)
    return ([c for c, r in inv if r == "actor"],
            [c for c, r in inv if r in ("actor", "partner", "turner")],
            [c for c, r in inv if r == "victim"])


def _deed_row(conn, deed, text, next_moot, today, extra=None, ctx=None):
    case = _case_of_deed(conn, deed["id"], ctx)
    key, label = _deed_status(deed, case, next_moot, today)
    row = {
        "id": deed["id"], "kind": deed.get("kind") or "", "text": text,
        "minute": int(deed.get("minute") or 0),
        # A world-gen concealment with no year has only a stand-in day in
        # 1065: show none rather than an exact date its own words contradict
        # (bug inbox 10-20, "three years ago" shown as 4 March 1065).
        "date": ("" if (deed.get("origin") == "worldgen"
                        and deed.get("kind") == "concealment"
                        and not deed.get("since_year"))
                 else _date_label(deed.get("minute"), deed.get("since_year"),
                                  today)),
        "origin": deed.get("origin") or "",
        "severity": int(deed.get("severity") or 0),
        "status": key, "status_label": label,
        "case_id": case["id"] if case else "",
    }
    row.update(extra or {})
    return row


def _tidy_names(names):
    names = [n for n in names if n]
    if len(names) <= 1:
        return names[0] if names else ""
    return ", ".join(names[:-1]) + " and " + names[-1]


def _saw_phrase(conn, deed, now, pname, pid=''):
    """'<doer> <verb> ...' - the deed after 'saw', in the renderer's own
    words, with the player's own name turned to 'you'. '' when the deed has
    no sentence."""
    from db import deeds
    line = _clean_sentence(deeds.render_known(conn, "", deed, "saw", now,
                                                    when=False, viewer=pid))
    lead = "You saw "
    if not line.startswith(lead):
        return ""
    line = line[len(lead):].rstrip(".")
    if pname and line.startswith(pname + " "):
        line = "you" + line[len(pname):]
    return line


def player_deeds(conn, pid, limit=300):
    """The Journal's Deeds section: three ordered groups.
      done_to_you  deeds where the player, his spouse or a child is the
                   victim (or the betrayed spouse), newest first;
      witnessed    deeds he saw or was told, grouped by the doer, groups by
                   their gravest deed, deeds by recency;
      yours        his own deeds, each with WHO SAW IT - deeds.seen_by only
                   (the souls the deed's own record names as having seen it;
                   what he has separately learned of an eye on him is not
                   kept anywhere else yet)."""
    from db import deeds
    from db import matters as _mt
    now = _now_abs()
    today = _today_ord()
    next_moot = _next_moot_day(today, now)
    kin = _player_kin(conn, pid)
    names = {}
    pname = _name_of(pid)
    namer = deeds.viewer_namer(conn, pid)

    def nm(cid):
        if cid not in names:
            names[cid] = namer(cid) or "someone"
        return names[cid]

    own = deeds.deeds_of(conn, pid, roles=("actor", "partner", "turner"),
                         limit=limit)
    mine_ids = {d["id"] for d in own}
    by_id = {d["id"]: d for d in deeds.known_by(conn, pid, limit=limit)}
    for d in own:
        by_id.setdefault(d["id"], d)

    done_to_you, witnessed, yours = [], {}, []
    ctx = deeds.render_ctx(conn, list(by_id.values()))
    namer.prefetch({c for inv in ctx["inv"].values() for c, _r in inv}
                   | {d["victim_id"] for d in by_id.values()
                      if d.get("victim_id")})
    for deed in by_id.values():
        actors, doers, victims = _deed_roles(conn, deed["id"],
                                             ctx["inv"].get(deed["id"]))
        victim_ids = set(victims) | ({deed["victim_id"]}
                                     if deed.get("victim_id") else set())
        if deed["id"] in mine_ids:
            text = _own_words(conn, pid, deed, now)
            if not text:
                continue
            seers = [c for c in deeds.seen_by(conn, deed["id"]) if c != pid]
            yours.append(_deed_row(conn, deed, text, next_moot, today, {
                "seen_by": [{"id": c, "name": nm(c)} for c in seers],
                "seen_line": (f"Seen by {_tidy_names([nm(c) for c in seers])}."
                              if seers else
                              "No soul is known to have seen it."),
            }, ctx))
            continue
        # FR11 N14: a deed he holds, as he holds it - the deed's own cast (a tale's alleged, a
        # true deed's own) and only the doers his via shows (never INVOLVED_IN under an unknown via)
        _cast = deeds.cast_of(conn, deed)
        victims = [c for c, r in _cast if r == "victim"]
        victim_ids = set(victims) | ({deed["victim_id"]} if deed.get("victim_id") else set())
        doers = _mt._shown_doers(conn, pid, deed["id"])
        actors = doers[:1]
        text = _clean_sentence(deeds.render_known(
            conn, pid, deed, deed.get("via") or "told", now, names,
            when=False, namer=namer, inv=_cast))
        if not text:
            continue
        betrayed = (not victim_ids and deed.get("kind") in
                    ("intimacy", "tenderness")
                    and "married_other" in (deed.get("facts") or [])
                    and any(c in kin for c in doers))
        if victim_ids & kin or betrayed:
            done_to_you.append(_deed_row(conn, deed, text, next_moot, today, {
                "betrayed": bool(betrayed and not victim_ids & kin),
            }, ctx))
            continue
        doer = actors[0] if actors else ""
        g = witnessed.setdefault(doer, {
            "doer_id": doer, "doer": (nm(doer)[:1].upper() + nm(doer)[1:]) if doer
            else "Someone unknown",
            "deeds": []})
        g["deeds"].append(_deed_row(conn, deed, text, next_moot, today,
                                    ctx=ctx))

    newest = lambda r: (-r["minute"], r["id"])
    done_to_you.sort(key=newest)
    yours.sort(key=newest)
    groups = []
    for g in witnessed.values():
        g["deeds"].sort(key=newest)
        g["severity"] = max(r["severity"] for r in g["deeds"])
        groups.append(g)
    groups.sort(key=lambda g: (-g["severity"], g["doer"], g["doer_id"]))
    return {"done_to_you": done_to_you, "witnessed": groups, "yours": yours,
            "count": (len(done_to_you) + len(yours)
                      + sum(len(g["deeds"]) for g in groups))}


def deeds_for_dossier(conn, pid, cid, per_side=6):
    """The dossier's Deeds block for soul `cid`, from the player's side:
      theirs  deeds the player KNOWS that `cid` did ('What you know of them');
      yours   deeds the player did that `cid` SAW ('What they know of you' -
              seen_by only, as in the Journal).
    Empty dict when there is nothing to say (the dossier then carries no
    `deeds` key at all). Never raises into the dossier."""
    if not cid or cid == pid:
        return {}
    try:
        from db import deeds
        now = _now_abs()
        today = _today_ord()
        next_moot = _next_moot_day(today, now)
        names = {}
        namer = deeds.viewer_namer(conn, pid)
        theirs, yours = [], []
        doer_roles = ["actor", "partner", "turner"]
        wc = deeds.has_word_cols(conn)
        b_cut = "AND coalesce(k.belief, '') <> 'disbelieved' " if wc else ""
        # what the lord knows that THIS soul did: one query, not a walk of
        # everything he knows (a dossier opens often)
        res = conn.execute(
            "MATCH (p:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed)"
            "<-[r:INVOLVED_IN]-(c:Character {id: $c}) "
            f"WHERE r.role IN $roles AND k.via <> 'did' {b_cut}"
            "RETURN DISTINCT d.id, k.via ORDER BY d.id",
            {"p": pid, "c": cid, "roles": doer_roles})
        known_by_id = {}
        while res.has_next():
            did, via = res.get_next()
            known_by_id.setdefault(did, via)
        if wc and deeds.has_alleged_in(conn):
            res2 = conn.execute(
                "MATCH (p:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed)"
                "<-[r:ALLEGED_IN]-(c:Character {id: $c}) "
                "WHERE r.role IN $roles AND k.via <> 'did' "
                "AND coalesce(k.belief, '') <> 'disbelieved' "
                "RETURN DISTINCT d.id, k.via ORDER BY d.id",
                {"p": pid, "c": cid, "roles": doer_roles})
            while res2.has_next():
                did, via = res2.get_next()
                known_by_id.setdefault(did, via)
        # FR11 N14: only where the lord's own holding shows `cid` as a doer (an unknown-doer via
        # not pressed, or a hidden role, names no one - the true culprit's dossier would say so)
        from db import matters as _mt
        known = sorted((d_, v_) for d_, v_ in known_by_id.items()
                       if cid in _mt._shown_doers(conn, pid, d_))
        for did, via in known:
            deed = deeds.get(conn, did)
            if not deed:
                continue
            text = _clean_sentence(deeds.render_known(
                conn, pid, deed, via or "told", now, names,
                when=False, namer=namer, inv=deeds.cast_of(conn, deed)))
            if text:
                theirs.append(_deed_row(conn, deed, text, next_moot, today))
        # what THIS soul saw of the lord's own deeds (seen_by)
        res = conn.execute(
            "MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed)"
            "<-[r:INVOLVED_IN]-(p:Character {id: $p}) "
            "WHERE r.role IN $roles AND k.via = 'saw' "
            "RETURN DISTINCT d.id ORDER BY d.id",
            {"p": pid, "c": cid, "roles": doer_roles})
        saw = []
        while res.has_next():
            saw.append(res.get_next()[0])
        for did in saw:
            deed = deeds.get(conn, did)
            if not deed:
                continue
            text = _own_words(conn, pid, deed, now)
            if text:
                yours.append(_deed_row(conn, deed, text, next_moot, today))
        newest = lambda r: (-r["minute"], r["id"])
        theirs.sort(key=newest)
        yours.sort(key=newest)
        # FROM THE RECORD (Past as Deeds): the milestones of this soul's life
        # the lord knows of (KNOWS_DEED) or shared in — births, weddings,
        # hunts, burials — as dated record lines, the newest eight, oldest
        # first. Record kinds only (db/deed_record renders nothing else).
        record = []
        try:
            from db import deed_record as _drec
            def _ids(q, params):
                r = conn.execute(q, params)
                out_ = set()
                while r.has_next():
                    out_.add(r.get_next()[0])
                return out_
            theirs_ids = _ids("MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) "
                              "RETURN DISTINCT d.id", {"c": cid})
            if wc and deeds.has_alleged_in(conn):
                theirs_ids |= _ids(
                    "MATCH (p:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed)"
                    "<-[:ALLEGED_IN]-(c:Character {id: $c}) "
                    "WHERE coalesce(k.belief, '') <> 'disbelieved' "
                    "RETURN DISTINCT d.id", {"p": pid, "c": cid})
            if theirs_ids:
                ids = sorted(theirs_ids)
                seen_ids = (
                    _ids("MATCH (p:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed) "
                         f"WHERE d.id IN $ids {b_cut}RETURN DISTINCT d.id",
                         {"p": pid, "ids": ids})
                    | _ids("MATCH (p:Character {id: $p})-[:INVOLVED_IN]->(d:Deed) "
                           "WHERE d.id IN $ids RETURN DISTINCT d.id", {"p": pid, "ids": ids}))
                record = _drec.lines(conn, pid, sorted(seen_ids), limit=8,
                                    milestones_only=True)
        except Exception as _e_rec:
            print(f"[dossier] record skipped for {cid}: {_e_rec}")
        if not theirs and not yours and not record:
            return {}
        out = {"theirs": theirs[:per_side], "yours": yours[:per_side]}
        if record:
            out["record"] = record
        return out
    except Exception as exc:
        print(f"[justice] dossier deeds skipped: {exc}")
        return {}


def _cases_against(pid, skip_id, shire_away, today, now_abs):
    """Every open case against the player but the shire matter `mine` already
    shows: an unpressed GRIEVANCE (a witnessed deed nobody has brought to
    court), a pressed accusation before the moot, the church court or the
    shire."""
    from db import deeds
    rows = []
    res = _conn.execute(
        "MATCH (k:CaseNode) WHERE k.accused_id = $p AND k.state IN "
        "['grievance', 'accused', 'bound_over', 'tried'] "
        "RETURN k.id, k.deed_id ORDER BY k.minted_minute, k.id", {"p": pid})
    found = []
    while res.has_next():
        found.append(res.get_next())
    pname = _name_of(pid)
    namer = deeds.viewer_namer(_conn, pid)
    for cid, did in found:
        if cid == skip_id:
            continue
        case = justice_engine.case_of(_conn, cid)
        if not case:
            continue
        r = _row(case)
        deed = deeds.get(_conn, did) if did else None
        court = case.get("court")
        if case["state"] == "grievance":
            saw = ""
            if deed:
                seers = [namer(c) or "someone"
                         for c in deeds.seen_by(_conn, did) if c != pid]
                if not seers and case.get("accuser_id"):
                    seers = [namer(case["accuser_id"]) or "someone"]
                phrase = _saw_phrase(_conn, deed, now_abs, pname, pid)
                if phrase and seers:
                    saw = f"{_tidy_names(seers)} saw {phrase}"
            r["line"] = ("A grievance stands against you: "
                         + (saw or f"the matter of the {r['word']}") + ".")
            r["court_line"] = ("Unpressed — no one has yet brought it "
                               "to court.")
            r["kind"] = "grievance"
        else:
            where = ("the church court" if court == "church"
                     else "the moot" if court == "hall" else "the shire")
            r["line"] = (f"You stand accused before {where}: "
                         f"the matter of the {r['word']}.")
            if court == "hall":
                away = _next_moot_day(today, now_abs) - today
                r["court_line"] = f"The moot sits {_days_phrase(away)}."
            elif court == "church":
                r["court_line"] = "Before the church court."
            else:
                r["court_line"] = _shire_case_line(case, today, now_abs)
            r["kind"] = "accused"
        rows.append(r)
    return rows


# ---------------------------------------------------------------------------
# THE LORD ACCUSES, FACE TO FACE (user, 2026-10-12)
# ---------------------------------------------------------------------------
# In a parley the lord may press a deed he SAW or was TOLD of against the soul
# who did it, standing before him. These are the deeds that offer: a crime,
# known to him by sight or telling, its doer (the actor) a member of the talk,
# alive and not himself, not pressed by him already, its case (if any) only a
# grievance or lapsed.

ACCUSE_VIAS = ("saw", "told", "letter", "confessed", "evidence")
# crime words that stand without an article ("of heresy", "of incest")
_NO_ARTICLE = ("incest", "adultery", "fornication", "heresy", "apostasy",
               "perjury", "false stewardship", "poisoning", "treason",
               "unnatural vice", "slander", "housebreaking", "bribery of an officer",
               "forestalling", "false measure", "smuggling", "extortion",
               "unholy blood-drinking")
COURT_PHRASE = {"hall": "his moot", "shire": "the shire court",
                "church": "the church court"}


def matter_of(crime_key):
    """The accusation's matter, lower-cased with its article: 'a theft', 'an
    assault', 'incest' (the crime's period word, justice_model.case_word)."""
    word = (justice_model.case_word(crime_key) or "a wrong").strip().lower()
    if word.startswith(("a ", "an ", "the ")) or word in _NO_ARTICLE:
        return word
    return ("an " if word[:1] in "aeiou" else "a ") + word


def accusable_deeds(conn, pid, member_ids, only_id=None):
    """The deeds the lord may press against the souls of this talk ->
    [{deed_id, doer_id, doer, text, matter, pressable}], newest first. `text`
    is the sentence the journal's rows use (deeds.render_known); `matter` the
    accusation's phrase (matter_of). `only_id`: judge that ONE deed by the same
    rules outside the 300-deed slice (accuse() - a deed older than the 300th
    he knows must still be pressable; the whole known set still decides
    whether an affair he holds whole yields it, as in tellable_deeds).

    Past as Deeds D5 (R16): a private act the lord WITNESSED (saw, or pieced
    together) is listed even with no crime key - for either lover of the talk
    - with pressable False and `why_not` (a kiss is no crime the law can
    name); `accuse` refuses it. An act whose affair he holds whole yields to
    the affair."""
    from db import deeds, deed_witness
    members = {m for m in (member_ids or ()) if m and m != pid}
    if not pid or not members:
        return []
    try:
        justice_engine._reopen_acquitted(conn)   # a same-day acquittal is an inquiry again
    except Exception as exc:
        print(f"[justice_api] inquiry reopen skipped: {exc}")
    import cases_api

    def _seen_case_rows(did_):
        """FR13 N8: _case_rows of only the cases the lord KNOWS (case_view) - a hidden charge or a
        covert inquiry must not shape his list."""
        rows_ = []
        for (kid_,) in deeds._rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id "
                                        "ORDER BY k.id", {"d": did_}):
            k_ = justice_engine.case_of(conn, kid_)
            if k_ and case_view(conn, pid, k_)[0]:
                rows_.append((k_.get("accused_id") or "", k_.get("state") or ""))
        return rows_
    now = _now_abs()
    namer = deeds.viewer_namer(conn, pid)
    riding_acc = {}
    try:
        from db import matter_post
        # per (deed, doer): on a plot deed one accusal riding leaves the other conspirators pressable
        riding_acc = {(str((r.get("args") or {}).get("deed_id") or ""), str((r.get("args") or {}).get("doer_id") or "")): r
                      for r in matter_post.live_riding_orders(conn).values() if r.get("kind") == "accuse"}
    except Exception as exc:
        print(f"[justice_api] riding orders skipped: {exc}")
    out = []
    # crime-flow C2.4: belief gates nothing the player may do - a deed he disbelieves is still
    # his to press; the row carries his belief. A tale's cast is its ALLEGED (deeds.cast_of),
    # never INVOLVED_IN (cases C5g-1)
    if only_id:
        every = deeds.known_by(conn, pid, limit=None, include_disbelieved=True)
        held = {d["id"] for d in every}
        known = [d for d in every if d["id"] == only_id]
    else:
        known = deeds.known_by(conn, pid, limit=300, include_disbelieved=True)
        held = {d["id"] for d in known}
    rbel = _beliefs_of(conn, pid, {d["id"] for d in known})
    for d in known:
        if d.get("via") in ("saw", "pieced") and not d.get("crime_key") \
                and (d.get("kind") or "") in deeds.ABETTABLE_KINDS \
                and deeds.is_shameful(d) and not d.get("pressed") \
                and not d.get("absolved") \
                and not (d.get("part_of") and d["part_of"] in held):
            doers = [c for c, r in deeds.involved(conn, d["id"])
                     if r in ("actor", "partner")]
            who = next((c for c in doers if c in members), "")
            if not who or pid in doers or not deed_witness.is_alive(conn, who):
                continue
            text = _clean_sentence(deeds.render_known(
                conn, pid, d, d.get("via") or "saw", now, when=False,
                namer=namer))
            out.append({"deed_id": d["id"], "doer_id": who,
                        "doer": namer(who) or "someone",
                        "text": text or "A private matter you witnessed.",
                        "matter": "", "pressable": False,
                        "why_not": "It is no crime the law can name here.",
                        "minute": int(d.get("minute") or 0)})
            continue
        crime_key = deeds.effective_crime_key(d)
        rum = bool(d.get("rumour"))
        if d.get("via") not in (*ACCUSE_VIAS, "pieced", *(("did",) if rum else ())) \
                or not crime_key:
            continue
        # FR13 N8: an acquittal made out of his sight (a covert "no fault") is none to him
        if d.get("absolved") and cases_api.settled_shown(conn, pid, d):
            continue
        belief = deeds.belief_of(d.get("via") or "", rbel.get(d["id"], ""))
        # An act whose affair he holds whole yields to the affair; a doer is
        # the actor AND the partner (either lover of the talk may be
        # accused), never the lord himself (review fix 3). A 'pledged' plot
        # deed exposes only its supporter, never the hidden leader (ring
        # compartmentalisation, plots.exposed_doers_of_deed).
        if d.get("part_of") and d["part_of"] in held:
            continue
        if rum:
            doers = [c for c, r in deeds.cast_of(conn, d) if r in ("actor", "partner")]
        else:
            doers = plots.exposed_doers_of_deed(conn, d, deeds.involved(conn, d["id"]))
        if pid in doers:
            continue
        # A deed pressed against one doer stays open against a second exposed
        # conspirator only once a case really stands on it (a bare
        # set_pressed with no case still closes it: lord_press_probe B5).
        if d.get("pressed") and (len(doers) <= 1 or not _seen_case_rows(d["id"])):
            continue
        todo = [c for c in doers if c in members]
        if len(doers) > 1:
            charged = {k[0] for k in _seen_case_rows(d["id"])
                       if k[1] not in ("grievance", "lapsed", "inquiry")}
            if "" in charged:
                continue
            todo = [c for c in todo if c not in charged]
        for doer in todo:
            if not deed_witness.is_alive(conn, doer):
                continue
            if len(doers) <= 1:
                case = _case_of_deed(conn, d["id"])
                if case and not case_view(conn, pid, case)[0]:
                    case = None             # FR13 N8: a case he does not know stands nowhere for him
                if case and case.get("state") not in ("grievance", "lapsed", "inquiry"):
                    continue
            text = _clean_sentence(deeds.render_known(
                conn, pid, d, d.get("via") or "told", now, when=False,
                namer=namer))
            rord = riding_acc.get((d["id"], doer))
            why_r = ""
            if rord:
                to_c = str(rord.get("to") or "")
                to_nm = (namer(to_c) if to_c and namer.knows(to_c) else "") or "someone"
                why_r = f"That order is already on its way to {to_nm}."
            out.append({"deed_id": d["id"], "doer_id": doer,
                        "doer": namer(doer) or "someone",
                        "text": text or matter_of(crime_key),
                        "matter": matter_of(crime_key),
                        "pressable": not bool(rord),
                        **({"why_not": why_r} if rord else {}),
                        "belief": belief,
                        "minute": int(d.get("minute") or 0)})
    out.sort(key=lambda r: (-r["minute"], r["deed_id"], r["doer_id"]))
    return out


def _case_rows(conn, deed_id):
    """[(accused_id, state)] of the cases standing on a deed (a conspiracy
    deed may carry one case per exposed doer)."""
    try:
        res = conn.execute(
            "MATCH (k:CaseNode) WHERE k.deed_id = $d "
            "RETURN coalesce(k.accused_id, ''), k.state ORDER BY k.id",
            {"d": deed_id})
        rows = []
        while res.has_next():
            a, st = res.get_next()
            rows.append((a or "", st or ""))
        return rows
    except Exception:
        return []


def _beliefs_of(conn, pid, ids):
    """{deed_id: raw KNOWS_DEED belief} (known_by never carries it)."""
    from db import deeds
    out = {}
    if ids and deeds.has_word_cols(conn):
        try:
            res = conn.execute(
                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
                "WHERE d.id IN $ids RETURN d.id, coalesce(r.belief, '')",
                {"c": pid, "ids": sorted(ids)})
            while res.has_next():
                did_, bel_ = res.get_next()
                out[did_] = bel_ or ""
        except Exception:
            pass
    return out


def confrontable_deeds(conn, pid, member_ids, cap=None):
    """The deeds the lord may PUT TO a soul of this talk, even 1-on-1: tellable
    needs a listener who does not know the deed, and a plotter knows his own
    - so it was always empty for the one person who could answer. -> [{deed_id,
    doer_id, doer, text, kind, is_plot, belief, minute}], newest first, at most
    TELLABLE_CAP (`cap=0`: every one - the talk's list, talk_deeds, judges each
    row by this same rule). A deed he only saw an unknown doer do, or holds disbelieved,
    or did himself, is left out."""
    from db import deeds, deed_witness
    members = {m for m in (member_ids or ()) if m and m != pid}
    if not pid or not members:
        return []
    now = _now_abs()
    namer = deeds.viewer_namer(conn, pid)
    known = deeds.known_by(conn, pid, limit=300, include_disbelieved=True)   # C2.4: row carries belief
    bel = _beliefs_of(conn, pid, {d["id"] for d in known})
    out = []
    for d in known:
        via = d.get("via") or ""
        if via in ("", "did", "saw_unknown", "told_unknown", "pieced_unknown"):
            continue
        belief = deeds.belief_of(via, bel.get(d["id"], ""))
        if d.get("rumour"):
            doers = [c for c, r in deeds.cast_of(conn, d)
                     if r in ("actor", "partner")]
        else:
            doers = plots.exposed_doers_of_deed(
                conn, d, deeds.involved(conn, d["id"]))
        for doer in doers:
            if doer not in members or doer == pid                     or not deed_witness.is_alive(conn, doer):
                continue
            text = _clean_sentence(deeds.render_known(
                conn, pid, d, via, now, when=False, namer=namer))
            if not text:
                continue
            out.append({"deed_id": d["id"], "doer_id": doer,
                        "doer": namer(doer) or "someone", "text": text,
                        "kind": d.get("kind") or "",
                        "is_plot": (d.get("kind") or "") in plots.PLOT_DEED_KINDS,
                        "belief": belief, "via": via,
                        "minute": int(d.get("minute") or 0)})
    out.sort(key=lambda r: (-r["minute"], r["deed_id"], r["doer_id"]))
    return out if cap == 0 else out[:TELLABLE_CAP]


TELLABLE_CAP = 30

# render_known's leads for a told view that render_charge does not cut
# (a concealment reads "You know that ..."; Argon review 10-19).
_SECOND_PERSON_LEADS = ("You were told that ", "You know that ",
                        "You saw ", "You learnt that ")


def deed_sentence(conn, deed, viewer, now=None, namer=None, inv=None, ctx=None):
    """The deed in neutral words AS `viewer` would name its people (their own
    KNOWS_NAME: a soul they do not know by name stays a description). Used
    for the lord's chips (viewer = the lord) and for what a listener or a
    letter's reader is told (viewer = them), so no one hears a name they do
    not know."""
    from db import deeds, deed_record
    if isinstance(deed, str):
        deed = deeds.get(conn, deed)
        if not deed:
            return ""
    # namer / inv / ctx: a loop (tellable_deeds) shares what it already holds
    raw = deeds.render_charge(conn, deed, now, viewer=viewer,
                              namer=namer, inv=inv, ctx=ctx)
    if not raw:
        rec = deed_record.render(
            deed, inv if inv is not None else deeds.cast_of(conn, deed),
            nm=namer if namer is not None else deeds.viewer_namer(conn, viewer),
            viewer=viewer or None, secret_ok=True)
        if deed_record.SEP in rec:
            rec = rec.split(deed_record.SEP, 1)[1]
        raw = rec
    line = _clean_sentence(raw)
    for lead in _SECOND_PERSON_LEADS:
        if line.startswith(lead):
            rest = line[len(lead):]
            line = rest[:1].upper() + rest[1:]
            break
    return line


def tellable_deeds(conn, pid, member_ids=None, only_id=None, cap=None):
    """The deeds the lord knows that may be TOLD (a talk's Tell chip, a
    letter's "make known") -> [{deed_id, text, doers, matter, fresh, belief,
    told_by, minute}], newest first, at most TELLABLE_CAP. `text` is the
    NEUTRAL third-person sentence (deeds.render_charge's renderer, falling back
    to deed_record.render; names as the lord may use them), never the lord's
    own "You saw..." view. Left out: a deed whose doer he never saw
    (saw_unknown), a deed he holds as 'disbelieved', an occurrence whose affair
    he holds whole, and - with `member_ids` (a talk) - a deed every listener
    already knows or did. `fresh` is how many listeners would learn it (0
    without member_ids: no talk to count). `only_id`: judge that ONE deed by the same rules,
    outside the chip list's cap (tell() - the player's own claim is never refused because he
    learned 30 newer deeds). `cap=0`: every one, uncut (talk_deeds flags each row of the
    talk's list by this same rule)."""
    from db import deeds
    if not pid:
        return []
    listeners = None
    if member_ids is not None:
        listeners = {m for m in member_ids if m and m != pid}
    if listeners is not None and not listeners:
        return []       # nobody to tell: every deed is skipped below at `if not listeners`
    now = _now_abs()
    # crime-flow C2.4: a deed he disbelieves is still his to tell; the row carries his belief
    if only_id:
        known = [d for d in deeds.known_by(conn, pid, limit=None, include_disbelieved=True)
                 if d["id"] == only_id]
    else:
        known = deeds.known_by(conn, pid, limit=300, include_disbelieved=True)
    held = {d["id"] for d in known}
    word_by_did = {}
    if held and deeds.has_word_cols(conn):
        try:
            res = conn.execute(
                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
                "WHERE d.id IN $ids "
                "RETURN d.id, coalesce(r.belief, ''), coalesce(r.source, ''), "
                "coalesce(r.sources, '')",
                {"c": pid, "ids": sorted(held)})
            while res.has_next():
                did_, bel_, src_, srcs_ = res.get_next()
                word_by_did[did_] = (bel_ or "", src_ or "", srcs_ or "")
        except Exception:
            pass
    # ONE read of what render_known needs per deed (cast, places) and one
    # namer for the whole pass; cast_bulk's rows are ctx["inv"]
    ctx = deeds.render_ctx(conn, known) if held else {"inv": {}}
    cast_by = ctx["inv"]
    namer = deeds.viewer_namer(conn, pid)
    # FR13 N10: ONE read of which listeners' edges name the lord as a source (was _told_by per
    # row x listener); the same rule as _told_by
    told_pairs = set()
    if listeners and held and deeds.has_word_cols(conn):
        try:
            res = conn.execute(
                "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                "WHERE c.id IN $m AND d.id IN $dids "
                "RETURN c.id, d.id, coalesce(r.source, ''), coalesce(r.sources, '')",
                {"m": sorted(listeners), "dids": sorted(held)})
            while res.has_next():
                c_, d_, s_, ss_ = res.get_next()
                if s_ == pid or pid in (ss_ or "").split(","):
                    told_pairs.add((c_, d_))
        except Exception as exc:
            print(f"[tell] told-by read skipped: {exc}")
    _pre = set()
    for d in known:
        _pre.add(d.get("victim_id"))
        _pre.update(c for c, _r in cast_by.get(d["id"], ()))
        _w = word_by_did.get(d["id"])
        if _w:
            _pre.add(_w[1])
            _pre.update(x for x in (_w[2] or "").split(",") if x)
    namer.prefetch(_pre)
    # newest first BEFORE the loop (the final sort's own key), so the cap can
    # stop it: deeds past TELLABLE_CAP rendered rows are never shown anyway
    known = sorted(known, key=lambda d: (-int(d.get("minute") or 0), d["id"]))
    out = []
    for d in known:
        if not only_id and cap != 0 and len(out) >= TELLABLE_CAP:
            break
        via = d.get("via") or ""
        if via in deeds.UNKNOWN_DOER_VIAS:
            continue
        raw_bel, raw_src, raw_srcs = word_by_did.get(d["id"], ("", "", ""))
        belief = deeds.belief_of(via, raw_bel)
        if d.get("part_of") and d["part_of"] in held:
            continue
        inv = cast_by.get(d["id"]) if d["id"] in cast_by else deeds.cast_of(conn, d)
        # FR11 N11: only the cast HIS knowledge names (deeds_api._party_shown: never a hidden
        # turner / beneficiary / arranger / plotter) - raw exposed_cast keeps those
        _shown = [(c, r) for c, r in plots.exposed_cast(d, inv)
                  if r in ("actor", "partner", "victim", "subject") or (r == "turner" and c == pid)]
        doers = [c for c, r in _shown if r in ("actor", "partner")]
        # a deed whose people he can name none of is not his to tell (bf1104c W3: 'if I
        # don't know the names, I'm not supposed to get told the deeds'), as tell()
        # already filters its cast
        _cast_ids = [c for c, r in _shown            # FR13 N3: never a hidden turner
                     if c and c != pid and r in ("actor", "partner", "turner", "victim")]
        if _cast_ids and not any(namer.knows(c) for c in _cast_ids):
            continue
        fresh = 0
        if listeners is not None:
            if not listeners:
                continue
            # FR11 N11: only knowers HE can know of - those who told him, and those he told
            # (their edge names him as a source); never raw deeds.knowers (a secret eyewitness,
            # a tale's maker). A secret knower told again learns nothing (tell(): learn no-ops).
            knowers = {s for s in [raw_src] + (raw_srcs or "").split(",") if s}
            knowers |= {m for m in listeners if (m, d["id"]) in told_pairs}
            # Nobody in the deed's CAST he can name (the victim and every shown member,
            # not only the doers) is told it: news about themselves from the
            # lord's own mouth or pen is no news (report 20261103-234112).
            in_cast = {c for c, _r in _shown}
            fresh = len([m for m in listeners
                         if m not in doers and m not in in_cast
                         and m not in knowers])
            if fresh == 0:
                continue
        try:
            text = deed_sentence(conn, d, pid, now, namer=namer,
                                 inv=inv, ctx=ctx)
        except Exception as exc:
            print(f"[tell] deed {d.get('id')} unrendered, skipped: {exc}")
            continue
        if not text:
            continue
        if via in ("saw", "did"):
            told_by = ""
        else:
            first_src = raw_src or next(
                (s for s in (raw_srcs or "").split(",") if s), "")
            told_by = (namer(first_src) or "") if first_src else ""
        out.append({"deed_id": d["id"], "text": text, "doers": doers,
                    "matter": matter_of(d["crime_key"])
                    if d.get("crime_key") else "",
                    "fresh": fresh, "belief": belief, "told_by": told_by,
                    "via": via,
                    "minute": int(d.get("minute") or 0)})
    out.sort(key=lambda r: (-r["minute"], r["deed_id"]))
    return out if only_id or cap == 0 else out[:TELLABLE_CAP]    # one deed judged: never cut by the cap


def _told_by(conn, cid, deed_id, pid):
    """FR11 N11: does `cid`'s own KNOWS_DEED edge name `pid` as its source (he told them)?"""
    from db import deeds
    if not deeds.has_word_cols(conn):
        return False
    row = deeds._one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                           "RETURN coalesce(r.source, ''), coalesce(r.sources, '')",
                     {"c": cid, "d": deed_id})
    return bool(row) and (row[0] == pid or pid in (row[1] or "").split(","))


def tell(conn, pid, deed_id, member_ids, minute=None):
    """The lord's Tell chip: every listener in earshot who is not a doer of
    the deed and does not know it learns it ('told'; deeds.learn moves a
    told knower's regard as it would any other's). Validates against
    tellable_deeds, so a stale chip is refused -> {'ok', 'text', 'learners',
    'doers'} or {'ok': False, 'reason'}. `doers` are those of them in the
    talk; the caller addresses the notes."""
    from db import deeds
    members = [m for m in (member_ids or ()) if m and m != pid]
    row = next((r for r in tellable_deeds(conn, pid, members, only_id=deed_id)
                if r["deed_id"] == deed_id), None)
    if not row:
        return {"ok": False, "reason": "there is nothing new in that to tell"}
    learners = []
    cast_rows = deeds.cast_bulk(conn, [deed_id]).get(deed_id, [])
    cast_rows = plots.exposed_cast(deeds.get(conn, deed_id), cast_rows)
    victims = {c for c, r in cast_rows if r == "victim"}
    for cid in sorted(members):
        if cid in row["doers"]:
            continue
        if deeds.learn(conn, cid, deed_id, "told", minute, source=pid):
            learners.append(cid)
            # The WRONGED, told by the lord, may act on it as a witness
            # would (press, confront, keep silent: deed_witness). No one
            # else is roused - the word stops with those who heard it.
            if cid in victims:
                try:
                    from db import idle_engine
                    idle_engine.queue_deed_witness(conn, cid, deed_id, minute)
                except Exception as exc:
                    print(f"[tell] victim's turn not queued: {exc}")
    if learners:
        try:
            from db import word_spread
            now_m = int(minute if minute is not None else _now_abs())
            p_namer = deeds.viewer_namer(conn, pid)
            known_cast = [(c, r) for c, r in cast_rows
                          if c and p_namer.knows(c)]
            if known_cast:
                cast_ids = sorted({c for c, _r in known_cast})
                knows_name = set()
                res_kn = conn.execute(
                    "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
                    "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id",
                    {"a": learners, "b": cast_ids})
                while res_kn.has_next():
                    ka, kb = res_kn.get_next()
                    if ka and kb:
                        knows_name.add((ka, kb))
                name_todo = []
                for cid in learners:
                    word_spread._queue_cast_names(cid, known_cast,
                                                  knows_name, name_todo)
                word_spread._flush_names(conn, name_todo, now_m)
            word_spread.on_told_by(conn, pid, deed_id, now_m)
        except Exception as exc:
            print(f"[tell] names/confidence hook skipped: {exc}")
    if learners:
        # EPIC C7: a deed he swore silence on, told aloud, is a broken word
        # (blackmail records ONE broken_confidence; the blackmailer's
        # retaliation waits on his learning it - no omniscient reprisal).
        try:
            from db import blackmail
            blackmail.on_silence_broken(
                conn, pid, deed_id,
                int(minute if minute is not None else _now_abs()))
        except Exception as exc:
            print(f"[tell] broken-silence hook skipped: {exc}")
    doers_here = [c for c in row["doers"] if c in members]
    # Each hears it in their own knowledge of names (deed_sentence).
    texts = {}
    deed = None
    try:
        deed = deeds.get(conn, deed_id)
    except Exception as exc:
        print(f"[tell] deed reload skipped: {exc}")
    for cid in learners + doers_here:
        try:
            texts[cid] = (deed_sentence(conn, deed, cid, minute) if deed
                          else row["text"]) or row["text"]
        except Exception as exc:
            print(f"[tell] sentence for {cid} skipped: {exc}")
            texts[cid] = row["text"]
    return {"ok": True, "text": row["text"], "learners": learners,
            "doers": doers_here, "texts": texts}


def blackmailable_for_parley(conn, pid, member_ids):
    """GET /api/parley/leverage: who in this talk the lord holds a secret on,
    and what he may demand (blackmail.demand_options), plus the demands open on
    him from those present. An 'approaching' walk-up opens here too (face to
    face). -> {"targets": [{target_cid, target_name, deeds: [deed + options]}],
    "demands_on_you": [blackmail.open_demands_on view]}."""
    from db import blackmail, deeds
    members = {m for m in (member_ids or ()) if m and m != pid}
    now_min = _now_abs()
    try:
        blackmail.activate_face_to_face(conn, members, pid, now_min)
    except Exception as exc:
        print(f"[blackmail] activate skipped: {exc}")
    nm = deeds.viewer_namer(conn, pid)
    targets = []
    for cid in sorted(members):
        rows = []
        for d in blackmail.blackmailable_deeds(conn, pid, cid):
            if d.get("active_demand_id"):
                continue
            rows.append(dict(d, options=blackmail.demand_options(
                conn, pid, cid, d["deed_id"])))
        targets.append({"target_cid": cid, "target_name": nm(cid),
                        "deeds": rows})
    return {"targets": targets,
            "demands_on_you": blackmail.open_demands_on_player_in_parley(
                conn, pid, members)}


def accuse(conn, pid, doer_id, deed_id, minute=None):
    """The lord's Accuse chip: press the deed (deeds.press routes the court)
    -> {'ok', 'case_id', 'court', 'court_phrase', 'matter'} or {'ok': False,
    'reason'}. Validates against accusable_deeds, so a stale chip is refused."""
    from db import deeds
    row = next((r for r in accusable_deeds(conn, pid, [doer_id],
                                           only_id=deed_id)
                if r["deed_id"] == deed_id), None)
    if not row:
        return {"ok": False, "reason": "that deed cannot be pressed now"}
    if not row.get("pressable", True):
        return {"ok": False, "reason": row.get("why_not")
                or "it is no crime the law can name"}
    wit = []
    try:
        from db import matters as _mt
        wit = _mt.press_witnesses(conn, pid, deed_id, accused_id=doer_id)
    except Exception as exc:
        print(f"[accuse] witnesses unread: {exc}")
    case_id = deeds.press(conn, pid, deed_id, minute, against=doer_id, witnesses=wit)
    if not case_id:
        return {"ok": False, "reason": "there is nothing to press"}
    case = justice_engine.case_of(conn, case_id) or {}
    court = case.get("court") or "hall"
    try:
        from db import blackmail      # EPIC C7: pressing a deed he swore silence on
        blackmail.on_silence_broken(
            conn, pid, deed_id,
            int(minute if minute is not None else _now_abs()))
    except Exception as exc:
        print(f"[accuse] broken-silence hook skipped: {exc}")
    try:
        from db import matters
        matters.bump_epoch()      # a pressed deed leaves the grievances on the docket
    except Exception as exc:
        print(f"[matters] epoch bump skipped: {exc}")
    return {"ok": True, "case_id": case_id, "court": court,
            "court_phrase": COURT_PHRASE.get(court, "his moot"),
            "matter": row["matter"], "doer_id": doer_id}


@router.post("/api/justice/accuse")
def post_accuse(body: dict):
    """Press a known deed (a plot deed from the Deeds sheet) at court, the
    doer being elsewhere: the same door as the parley Accuse chip."""
    from db import matter_post
    b, pid = body or {}, _player_id()
    doer_id, deed_id = str(b.get("doer_id") or ""), str(b.get("deed_id") or "")
    row = next((r for r in accusable_deeds(_conn, pid, [doer_id], only_id=deed_id) if r["deed_id"] == deed_id), None)
    if not row: raise HTTPException(status_code=409, detail="that deed cannot be pressed now")
    if not row.get("pressable", True): raise HTTPException(status_code=409, detail=row.get("why_not") or "it is no crime the law can name")
    g = matter_post.order_gate(_conn, pid, "accuse", {"deed_id": deed_id, "doer_id": doer_id})
    if g is not None: return g
    res = accuse(_conn, pid, doer_id, deed_id)
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("reason") or "cannot press")
    matter_post.clear_order_failure(_conn, matter_post.order_key("accuse", {"deed_id": deed_id, "doer_id": doer_id}))
    return res


def _person_orders(pid, cid):
    """crime-flow G (PLAN §8 D6): the lord's orders on ONE soul, as the dossier's Orders section
    and the Action wheel show them before the click - the same reads the doors use, nothing of
    truth beyond them. here: face to face (matter_post.face_to_face, never from the road);
    servant: a key asked back is handed over at once (key_deeds.is_servant); arrest:
    dungeon.can_arrest as POST /api/dungeon/arrest reads it (out of reach / lawful / tyranny);
    justice: 'appoint' | 'dismiss' | '' by the drama chip's own gate (drama_actions._justice_chip_ok:
    he rules the moot (matter_post.justice_fort), they sit at its table), with `why` when it waits and
    `reach` - how the order goes (G2: an order like the other justice orders - 'here' spoken, 'keep' by
    his page, 'away' by sealed letter; cases_api._reach_fn, the case page's own words)."""
    from db import dungeon, key_deeds, matter_post, moot_session as ms
    from db import drama_actions
    locs = dungeon._live_locations()
    out = {"ok": True, "here": False, "servant": False, "arrest": {"ok": False, "reason": ""},
           "justice": {"can": "", "why": "", "current": "", "reach": ""}}
    if not cid or cid == pid:
        return out
    try:
        out["here"] = bool(matter_post.face_to_face(_conn, pid, cid, locs))
    except Exception as exc:
        print(f"[orders] presence unread: {exc}")
    try:
        out["servant"] = bool(key_deeds.is_servant(_conn, pid, cid))
    except Exception as exc:
        print(f"[orders] servant unread: {exc}")
    try:
        a = dungeon.can_arrest(_conn, pid, cid, locations=locs)
        out["arrest"] = {k: a.get(k) for k in ("ok", "reason", "lawful", "cause", "deed_id", "warning", "court_only")
                         if a.get(k) is not None}
        if a.get("ok") and dungeon._in_parley(cid):
            out["arrest"]["in_talk"] = True    # the talk's own arrest chip is the door (PARLEY_REFUSAL)
    except Exception as exc:
        print(f"[orders] arrest unread: {exc}")
    try:
        cur = ms.justice_of_ruler(_conn, pid) or ""
        out["justice"]["current"] = _name_of(cur) if cur else ""
        fort = matter_post.justice_fort(_conn, pid, locs)
        if cur == cid:
            out["justice"]["can"] = "dismiss"
        elif fort and drama_actions._justice_chip_ok(_conn, "appoint_justice", pid, cid, fort):
            out["justice"]["can"] = "appoint"
        if out["justice"]["can"]:
            # crime-flow G2: an order like the others (matter_post 'appoint'): to their face, by the page, by letter
            import cases_api
            out["justice"]["reach"] = "here" if out["here"] else cases_api._reach_fn(_conn, pid)(cid)
            held = matter_post._riding_rec(matter_post.all_riding_orders(_conn), matter_post.order_key("appoint", {"cid": cid}))
            if held is not None:
                out["justice"]["why"] = f"Your word on it is already on its way to {_name_of(cid)}."
    except Exception as exc:
        print(f"[orders] justice unread: {exc}")
    return out


@router.get("/api/justice/orders")
def get_person_orders(cid: str = ""):
    """crime-flow G: what the lord may order of `cid` (_person_orders)."""
    return _person_orders(_player_id(), str(cid or "").strip())


@router.post("/api/justice/appoint")
def post_appoint(body: dict):
    """crime-flow G: name `cid` the lord's justice (moot_session.appoint_justice), or with
    `dismiss` take the chair back (its twin) - the drama chip's own gate. The talk's own chip
    ("Appoint as justice") stays the door while words pass between them, so the soul answers in
    her own words; this is the dossier's and the wheel's. G2: it TRAVELS like the other justice
    orders (matter_post.order_gate, kind 'appoint'): before him -> done now; elsewhere in the keep
    -> his page carries it; away -> the by_letter answer, sealed in a note to them."""
    from db import matter_post, moot_session as ms
    b, pid = body or {}, _player_id()
    cid = str(b.get("cid") or "").strip()
    dismiss = bool(b.get("dismiss"))
    view = _person_orders(pid, cid)
    j = view["justice"]
    if j["can"] != ("dismiss" if dismiss else "appoint"):
        raise HTTPException(status_code=409, detail=("They are not your justice." if dismiss
                                                     else "They cannot be named your justice here."))
    if j["why"]:
        raise HTTPException(status_code=409, detail=j["why"])
    g = matter_post.order_gate(_conn, pid, "appoint", {"cid": cid, **({"dismiss": "1"} if dismiss else {})})
    if g is not None: return g
    if not view["here"]:        # the gate let it through with no carrier (one held in the cells): never across rooms
        raise HTTPException(status_code=409, detail="There is no one to carry that order.")
    res = ms.dismiss_justice(_conn, pid) if dismiss else ms.appoint_justice(_conn, pid, cid)
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("reason") or "it cannot be done")
    try:
        from db import matters
        matters.bump_epoch()      # who judges the moot is on the docket's cards
    except Exception as exc:
        print(f"[matters] epoch bump skipped: {exc}")
    return {"ok": True, "dismissed": dismiss, "name": _name_of(cid)}


@router.post("/api/justice/withdraw")
def post_withdraw(body: dict):
    """Withdraw a case the lord pressed, before it is heard: it lapses and his
    press is undone (justice_engine.withdraw_press)."""
    from db import matter_post
    pid, case_id = _player_id(), str((body or {}).get("case_id") or "")
    seen = matter_post._known_case(_conn, pid, case_id, own_accuser=True)
    if not seen: raise HTTPException(status_code=409, detail="no such matter")
    # crime-flow D8: an inquiry he opened himself (detail.inquiry.by) is his to withdraw too (it lapses)
    mine_inq = seen.get("state") == "inquiry" and ((seen.get("detail_obj") or {}).get("inquiry") or {}).get("by") == pid
    if not pid or (seen.get("accuser_id") != pid and not mine_inq): raise HTTPException(status_code=409, detail="that matter is not yours")
    if seen["state"] not in ("inquiry", "accused", "bound_over"): raise HTTPException(status_code=409, detail="the matter is no longer open to withdraw")
    det = seen.get("detail_obj") or {}
    if seen["state"] != "inquiry" and (det.get("doom_applied") or det.get("doom")): raise HTTPException(status_code=409, detail="the matter is already doomed")
    if seen["state"] != "inquiry" and justice_engine._sitting_holds(_conn, case_id): raise HTTPException(status_code=409, detail="the matter is already before the court")
    g = matter_post.order_gate(_conn, pid, "withdraw", {"case_id": case_id})
    if g is not None: return g
    res = justice_engine.withdraw_press(_conn, case_id, pid)
    if not res["ok"]:
        raise HTTPException(status_code=409, detail=res["reason"])
    if seen["state"] == "inquiry":
        try:
            from db import case_trail as _ct_wd, cover_up as _cu_wd
            _tr_wd = _ct_wd.trail_of(_conn, seen.get("deed_id") or "")
            if (str(seen.get("crime") or "").lower() in _cu_wd._VIOLENT_CRIMES
                    or _tr_wd.get("spec") == "found_slain"
                    or (seen.get("detail_obj") or {}).get("cover_lead")):
                _cu_wd.on_inquiry_buried(_conn, pid, case_id, disposition="no_fault", now_min=_now_abs())
        except Exception as exc:
            print(f"[justice_api] inquiry burial hook skipped: {exc}")
    matter_post.clear_order_failure(_conn, matter_post.order_key("withdraw", {"case_id": case_id}))
    try:
        from db import matters
        matters.bump_epoch()      # a withdrawn press changes the docket
    except Exception as exc:
        print(f"[matters] epoch bump skipped: {exc}")
    return {"ok": True}


@router.get("/api/justice/deeds")
def get_deeds():
    """The Journal's Deeds section: what the player knows, in order -
    done to him or his; witnessed or told (by the doer); his own, with who
    saw them. Each row: the server's sentence, its day, its legal STATUS."""
    return player_deeds(_conn, _player_id())


@router.get("/api/deeds")
def get_deeds_window(about: str = "", include_gatherings: bool = True):
    """The Deeds window (bug inbox 2026-10-20): every deed the lord KNOWS, in
    three groups; `about=<cid>` keeps the deeds that soul is in and adds what
    they saw of his. The rules are deeds_api's (knowledge law R1-R5)."""
    import deeds_api
    try:
        return deeds_api.window(_conn, _player_id(), (about or "").strip() or None,
                                include_gatherings=bool(include_gatherings))
    except deeds_api.NotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/api/deed/{deed_id}")
def get_deed_sheet(deed_id: str):
    """One deed the lord knows, with everything he knows of it (404 if it is
    not his to know)."""
    import deeds_api
    try:
        return deeds_api.detail(_conn, _player_id(), deed_id)
    except deeds_api.NotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/api/deeds/people")
def get_deeds_people():
    """The Deeds book's People leaf: one row per soul the lord holds a deed
    about, built from the same rows as /api/deeds (so the same fog)."""
    import deeds_api
    return deeds_api.people(_conn, _player_id())


# crime-flow F1: THE TALK'S DEEDS - the docked page's "Deeds you know", filtered, searched and
# sorted on the client. The cap is the known set's own (tellable_deeds scans 300), newest heard.
TALK_DEEDS_CAP = 300
_UNKNOWN_DOER = ("saw_unknown", "told_unknown", "pieced_unknown")


def talk_deeds(conn, pid, member_ids, include_gatherings=False):
    """Every deed the lord knows, as the Deeds book draws it (deeds_api._build: the same text,
    kind mark, stamp, belief - disbelieved too, his note - and standing), newest heard first, at
    most TALK_DEEDS_CAP, each with:
      cast      the souls his knowledge NAMES in it (deeds_api._shown_cast - the book's own rule,
                as matters._shown_doers: a tale's ALLEGED cast, an unseen doer left out, never a
                beneficiary or other hidden role), the lord himself left out;
      tellable  some listener here would learn it (tellable_deeds, uncapped: no 30-row cut);
      tell_why  why not, in the page's words;
      accuse    [{doer_id, doer, pressable, why_not}] (accusable_deeds' own rows);
      confront  [{doer_id, doer}] (confrontable_deeds, uncapped).
    By default excludes mundane worldgen Annals gatherings (salience <= 3 public gatherings)
    so Matters of This Talk surfaces actionable/notable deeds."""
    import deeds_api
    members = [m for m in dict.fromkeys(member_ids or ()) if m and m != pid]
    grouped, _yours, namer = deeds_api._build(conn, pid)
    items = [it for k, _l in deeds_api.GROUPS for it in grouped.get(k, [])
             if include_gatherings or not it["row"].get("mundane_gathering")]
    items.sort(key=lambda it: (-int(it["row"].get("learned_min") or 0), -int(it["minute"] or 0),
                               it["row"]["id"]))
    items = items[:TALK_DEEDS_CAP]
    tell, acc, conf = set(), {}, {}
    if members and items:
        try:
            tell = {r["deed_id"] for r in tellable_deeds(conn, pid, members, cap=0)
                    if r.get("fresh", 0) > 0}
        except Exception as exc:
            print(f"[talk deeds] tellable skipped: {exc}")
        try:
            for r in accusable_deeds(conn, pid, members):
                acc.setdefault(r["deed_id"], []).append({
                    "doer_id": r["doer_id"], "doer": r.get("doer") or "",
                    "pressable": bool(r.get("pressable")), "why_not": r.get("why_not") or ""})
        except Exception as exc:
            print(f"[talk deeds] accusable skipped: {exc}")
        try:
            for r in confrontable_deeds(conn, pid, members, cap=0):
                conf.setdefault(r["deed_id"], []).append(
                    {"doer_id": r["doer_id"], "doer": r.get("doer") or ""})
        except Exception as exc:
            print(f"[talk deeds] confrontable skipped: {exc}")
    rows = []
    for it in items:
        row = dict(it["row"])
        did = row["id"]
        cast, seen = [], set()
        for c, role in deeds_api._shown_cast(it, pid):
            if not c or c == pid or c in seen or namer is None or not namer.knows(c):
                continue                       # a stranger's descriptor is no name to file under
            seen.add(c)
            cast.append({"id": c, "name": (it["names"].get(c) or "").strip() or "someone",
                         "role": role})
        here = [c["name"] for c in cast if c["id"] in members]
        why = ""
        if did not in tell:
            if not members:
                why = "There is no one here to tell."
            elif (row.get("via") or "") in _UNKNOWN_DOER:
                why = "You cannot say who did it."
            elif here:
                why = f"It touches {here[0]}: it is no news to them."
            else:
                why = "No one here would learn it from you."
        row.update({"cast": cast, "tellable": did in tell, "tell_why": why,
                    "accuse": acc.get(did, []), "confront": conf.get(did, [])})
        rows.append(row)
    return {"deeds": rows, "members": members, "total": len(rows)}


def _plain_talk_members(pid):
    """The souls of a PLAIN parley (main's own guard for /api/parley/tellable): [] outside one,
    or in a formal sitting (it has its own chips)."""
    try:
        import mainref
        m = mainref.live_main()
        if m is None or not hasattr(m, "_plain_talk_members"):
            return []
        # FR8c C8: main's own guard - the soul he hailed counts before the first word too
        return sorted(c for c in (m._plain_talk_members(pid) or ()) if c and c != pid)
    except Exception as exc:
        print(f"[talk deeds] members unread: {exc}")
        return []


@router.get("/api/parley/deeds")
def get_parley_deeds(members: str = "", include_gatherings: bool = False):
    """The talk's "Deeds you know" (talk_deeds). `members=<cid,cid>` names the listeners (a
    scenario's); else the live plain parley's own - outside one, every deed with no flags."""
    pid = _player_id()
    ids = [m.strip() for m in (members or "").split(",") if m.strip()] or _plain_talk_members(pid)
    return talk_deeds(_conn, pid, ids, include_gatherings=bool(include_gatherings))


@router.get("/api/deeds/kinds")
def get_deed_kinds():
    """The tales the lord may spread (The Word W6, "Spread word that…")."""
    import deeds_api
    return deeds_api.get_kinds()


@router.post("/api/deeds/look_into")
def post_deed_look_into(body: dict):
    """The spymaster looks into a deed the lord holds (The Word W6b2); 400
    with the reason when he cannot."""
    import deeds_api
    return deeds_api.post_look_into(body)


@router.post("/api/deeds/belief")
def post_deed_belief(body: dict):
    """The lord sets his own belief on a held deed (believed / disbelieved /
    heard); 404 if unheld, 409 if first hand, 400 on invalid belief."""
    import deeds_api
    return deeds_api.post_belief(body)


# PAST CASES (batch-1129b WP-MOOTPAST): the hearing window's list of what THIS
# court has settled - the seat county's 'hall' cases, settled or moot, newest
# settled first. Told-filtered BEFORE the cap (the Moot Roll's LIMIT 12 runs
# first, so untold cases could starve known ones); a doom the shire spoke is
# not this court's. `deed_id` is knowledge-gated: the case's own deed only
# when the lord holds it AND the charge names its doer as the accuser knows it
# (justice_engine.charge_names_doer - else the deed would tell him the real
# culprit, or whether he judged rightly), else the judgement deed he holds,
# else ''.
MOOT_PAST_SHOWN = 12
_MOOT_PAST_SCAN = 80          # told tests at most, newest first


def _moot_past_deed(pid, case):
    from db import deeds
    did = case.get("deed_id") or ""
    try:
        # FR11 N15: the crime deed only when HIS own holding shows the accused as its doer -
        # never charge_names_doer (the accuser's via and the deed's true cast: right vs wrong)
        from db import matters as _mt
        if did and (case.get("accused_id") or "") in _mt._shown_doers(_conn, pid, did):
            return did
        res = _conn.execute(
            "MATCH (c:Character {id: $p})-[:KNOWS_DEED]->(d:Deed) "
            "WHERE d.kind = 'judgement' AND d.ref_id = $k "
            "RETURN d.id ORDER BY d.minute DESC, d.id LIMIT 1",
            {"p": pid, "k": case["id"]})
        if res.has_next():
            return res.get_next()[0] or ""
    except Exception as exc:
        print(f"[justice_api] past-case deed skipped ({case.get('id')}): {exc}")
    return ""


def moot_past(ev_id, county_id=""):
    """{ok, county_id, cases: [_row + settled_day, fort_id, county_id, deed_id]}
    for the moot sitting `ev_id` at a seat the lord holds; with no `ev_id`, the
    lord's own moot of `county_id` (a county he holds) or, with neither, of his
    first county (the Moot Roll's sitting); ok False otherwise."""
    from db import moot_session
    import json as _json
    pid = _player_id()
    sitting = moot_session.sitting_of(_conn, ev_id) if ev_id else None
    seat = moot_session.seat_of(_conn, sitting["fort_id"]) if sitting else None
    town = ""
    if not sitting and ev_id:
        # THE LORD'S TOWN COURT shares the hearing window: its past cases are his hall cases of that town
        from db import town_court
        tsit = town_court.sitting_of(_conn, ev_id) if town_court.is_town_ev(ev_id) else None
        tdet = (tsit or {}).get("detail") or {}
        tcounty = tdet.get("county_id") or ""
        if tcounty and justice_engine._county_lord_is_player(_conn, tcounty):
            seat = {"is_player": True, "county_id": tcounty}
            town = tdet.get("settlement_id") or tsit.get("fort_id") or ""
    if not ev_id:
        # FR4 [2]: no sitting named - his own moot (P1-5: the endpoint took only ?ev_id)
        _pl, _cos = _player_counties(pid)
        _co = county_id or (_cos[0] if _cos else "")
        if _co and _co in _cos:
            seat = {"is_player": True, "county_id": _co}
    if not seat or not seat["is_player"]:
        return {"ok": False, "county_id": "", "cases": []}
    county = seat["county_id"]
    res = _conn.execute(
        "MATCH (k:CaseNode) WHERE k.court = 'hall' AND k.county_id = $c "
        "AND k.state IN ['settled', 'moot'] RETURN k.id, k.state, k.crime, "
        "k.accused_id, k.accuser_id, k.victim_id, k.fort_id, k.county_id, "
        "k.court, k.event_id, k.minted_minute, k.detail, "
        "coalesce(k.deed_id, '')", {"c": county})
    keys = ("id", "state", "crime", "accused_id", "accuser_id", "victim_id",
            "fort_id", "county_id", "court", "event_id", "minted_minute",
            "detail", "deed_id")
    cands = []
    while res.has_next():
        case = dict(zip(keys, res.get_next()))
        try:
            case["detail_obj"] = _json.loads(case["detail"] or "{}") or {}
        except Exception:
            case["detail_obj"] = {}
        doom = case["detail_obj"].get("doom") or {}
        if doom.get("by") == "shire":
            continue            # bound over and doomed there: the shire's, not this court's
        if doom.get("by") == "inquiry" or case["detail_obj"].get("closed"):
            continue            # an inquiry closed uncharged (no fault, culprit dead, merged): never before a court
        minted = int(case.get("minted_minute") or 0)
        if doom.get("day"):
            day = int(doom["day"])
        elif doom.get("minute"):
            day = int(doom["minute"]) // 1440
        else:
            day = minted // 1440
        cands.append((day, minted, case))
    cands.sort(key=lambda t: (-t[0], -t[1], t[2]["id"]))
    out = []
    places, counties = _player_counties(pid)
    spots = set(places) | set(counties)
    for day, _m, case in cands[:_MOOT_PAST_SCAN]:
        if len(out) >= MOOT_PAST_SHOWN:
            break
        # case_view's outcome gate, NOT justice_engine.lord_told: its deed-holding branch would list a
        # doom he was never told of because he holds the crime's deed (review 11-29)
        if not outcome_known(_conn, pid, case, spots):
            continue
        if town:
            from db import town_court
            if not town_court._of_town(_conn, case, town):
                continue        # not done in this town nor touching its folk: not this town court's
        r = _row(case)
        r["settled_day"] = day
        r["fort_id"] = case.get("fort_id") or ""
        r["county_id"] = case.get("county_id") or ""
        r["deed_id"] = _moot_past_deed(pid, case)
        out.append(r)
    return {"ok": True, "county_id": county, "cases": out}


THIN_PROOF_CHIP_WARNING = (
    "Thin proof: no firsthand witness, physical evidence, or confession backs this charge; "
    "the hall will question your justice."
)
THIN_PROOF_HARSH_CHIP_WARNING = (
    "Thin proof: a harsh doom without hard evidence will anger the hall and stir county unrest."
)
_MOOT_PUNISH_VERBS = frozenset({
    "doom_bot", "doom_wite", "doom_gaol", "doom_stocks", "doom_flog",
    "doom_brand", "doom_banish", "doom_wergild", "doom_hang",
})
_MOOT_HARSH_VERBS = frozenset({
    "doom_gaol", "doom_stocks", "doom_flog", "doom_brand", "doom_banish", "doom_hang",
})


def moot_doom_chips(conn, pid, case, open_case=True, present_ids=None):
    """Build the judge's Moot chip menu for `case`, flagging punishing dooms with
    `thin_proof: bool` + concise `warning` when `case_proof_parts()` has zero firsthand,
    physical, or confession proof. Never blocks any doom (tyrant play stays viable)."""
    from db import drama_actions as da_ch
    out = []
    if open_case and case:
        thin = justice_engine.is_thin_proof(conn, pid, case, present_ids=present_ids)
        for verb in justice_engine.dooms_for(case, conn):
            chip = {"verb": verb, "kind": "doom",
                    "label": da_ch.VERB_LABELS.get(verb, verb)}
            if verb in _MOOT_PUNISH_VERBS:
                chip["thin_proof"] = bool(thin)
                if thin:
                    chip["warning"] = (THIN_PROOF_HARSH_CHIP_WARNING
                                       if verb in _MOOT_HARSH_VERBS
                                       else THIN_PROOF_CHIP_WARNING)
            else:
                chip["thin_proof"] = False
            out.append(chip)
        out.append({"verb": "hear_next", "kind": "next_week",
                    "label": "Hear it next week"})
    out.append({"verb": "adjourn", "kind": "adjourn",
                "label": "Adjourn the moot"})
    return out


@router.get("/api/moot/past")
def get_moot_past(ev_id: str = "", county_id: str = ""):
    """PAST CASES of the moot sitting `ev_id` (the hearing window), or with no
    `ev_id` of the lord's own moot (`county_id`, else his first county)."""
    return moot_past(ev_id, county_id)


@router.get("/api/justice/cases")
def get_cases():
    """The Moot Roll: what the next sitting of the lord's moot will do (the
    matters to be HEARD before the judge, and those to be READ out), the
    next sitting's day and judge, matters bound over to the shire, and the
    dooms lately spoken. The player's own matter carries its oath tally."""
    return _get_cases(docket_only=False)


def _get_cases(docket_only=False):
    from db import moot_session
    pid = _player_id()
    places, counties = _player_counties(pid)
    _spots_gc = set(places) | set(counties)

    # the docket of every county he holds: heard vs read, by severity
    heard_rows, read_rows, seen = [], [], set()
    cases_by_id = {}
    for county in counties:
        heard, read = justice_engine.moot_split(
            justice_engine.moot_docket(_conn, county, lord_view=True))
        for case in heard:
            if case["id"] in seen:
                continue
            seen.add(case["id"])
            cases_by_id[case["id"]] = case
            r = _row(case)
            r["docket_line"] = (f"{_severity_word(r['severity']).capitalize()}"
                                f" — to be heard before the judge.")
            det = case.get("detail_obj") or {}
            if det.get("chancellor_took"):
                r["chancellor"] = True
                r["chancellor_name"] = _name_of(str(det.get("chancellor_cid") or ""))
            heard_rows.append(r)
        for case in read:
            if case["id"] in seen:
                continue
            seen.add(case["id"])
            cases_by_id[case["id"]] = case
            r = _row(case)
            r["docket_line"] = (f"{_severity_word(r['severity']).capitalize()}"
                                f" — to be read out; the Chancellor gives "
                                f"doom.")
            det = case.get("detail_obj") or {}
            if det.get("chancellor_took"):
                r["chancellor"] = True
                r["chancellor_name"] = _name_of(str(det.get("chancellor_cid") or ""))
            read_rows.append(r)

    today = _today_ord()
    now_abs = _now_abs()
    shire_away = _next_shire_day(today, now_abs) - today
    my_case = justice_engine.player_bound_case(_conn, pid)
    if my_case:
        cases_by_id[my_case["id"]] = my_case

    # every OPEN case against the player himself (the live test, 2026-10-11:
    # a witnessed deed nobody had pressed was invisible - `mine` showed only
    # the shire's bound-over matter)
    against_rows = _cases_against(pid, my_case["id"] if my_case else "",
                                  shire_away, today, now_abs)

    mine = None
    if my_case:
        spec = justice_model.classify(my_case["crime"])
        detail = my_case.get("detail_obj") or {}
        sworn = len(detail.get("oaths_sworn") or [])
        mine = _row(my_case)
        mine["oaths_sworn"] = sworn
        mine["oaths_needed"] = int(spec["oaths"])
        mine["court_line"] = (
            f"YOU stand accused. {sworn} of {spec['oaths']} oaths pledged; "
            f"the shire sits {_days_phrase(shire_away)}. "
            f"Ask those who love you to swear with you.")

    if docket_only:
        return {"heard": heard_rows, "read": read_rows,
                "mine": mine, "against": against_rows,
                "cases_by_id": cases_by_id}

    # dooms lately spoken (settled/moot), newest first, capped
    settled_rows = []
    for place in places + [c for c in counties if c not in places]:
        res = _conn.execute(
            "MATCH (k:CaseNode) WHERE (k.fort_id = $f OR k.county_id = $f) "
            "AND k.state IN ['settled', 'moot'] "
            "RETURN k.id ORDER BY k.minted_minute DESC, k.id LIMIT 12",
            {"f": place})
        while res.has_next():
            cid = res.get_next()[0]
            if cid in seen:
                continue
            seen.add(cid)
            case = justice_engine.case_of(_conn, cid)
            # The Word W7b: a doom he never heard of (not at his moot, no word
            # of its deed) is not on his roll - the bound-over rule below.
            # crime-flow C2.3: through case_view (outcome_known), never je.lord_told:
            # its deed-holding branch showed a covert inquiry's end
            if case and case_view(_conn, pid, case, _spots_gc)[0]:
                settled_rows.append(_row(case))
    settled_rows.sort(key=lambda r: -r["day"])

    # matters bound over to the shire, anywhere the player holds ground —
    # plus the player's OWN matter with its oath tally (M3)
    shire_line = f"The shire sits {_days_phrase(shire_away)}."
    bound_rows = []
    seen_bound = {my_case["id"]} if my_case else set()
    for place in places + [c for c in counties if c not in places]:
        res = _conn.execute(
            "MATCH (k:CaseNode) WHERE (k.fort_id = $f OR k.county_id = $f) "
            "AND k.state = 'bound_over' RETURN k.id "
            "ORDER BY k.minted_minute, k.id", {"f": place})
        while res.has_next():
            cid = res.get_next()[0]
            if cid in seen_bound:
                continue
            seen_bound.add(cid)
            case = justice_engine.case_of(_conn, cid)
            if not case or not case_view(_conn, pid, case, _spots_gc)[0]:
                continue          # word of it has not reached him (10-19; C2.3: his case gate)
            r = _row(case)
            r["court_line"] = _shire_case_line(case, today, now_abs)
            bound_rows.append(r)

    # matters before the CHURCH court (C4 routes them there: court 'church'),
    # anywhere the player holds ground, and any that name the player
    church_rows, seen_church = [], set()
    for place in places + [c for c in counties if c not in places]:
        res = _conn.execute(
            "MATCH (k:CaseNode) WHERE (k.fort_id = $f OR k.county_id = $f) "
            "AND k.court = 'church' AND k.state IN "
            "['accused', 'bound_over', 'tried'] "
            "RETURN k.id ORDER BY k.minted_minute, k.id", {"f": place})
        while res.has_next():
            cid = res.get_next()[0]
            if cid in seen_church:
                continue
            seen_church.add(cid)
            case = justice_engine.case_of(_conn, cid)
            if case and case["accused_id"] != pid                     and case_view(_conn, pid, case, _spots_gc)[0]:    # C2.3: his case gate
                r = _row(case)
                r["court_line"] = "Before the church court."
                church_rows.append(r)
    bound_rows = [r for r in bound_rows if r["court"] != "church"]

    # the next sitting, its day and its judge
    moot = None
    if counties:
        next_day = _next_moot_day(today, now_abs)
        away = next_day - today
        day_name = datetime.date.fromordinal(next_day).strftime("%A")
        fort = moot_session.seat_fort_of_county(_conn, counties[0])
        judge = moot_session.judge_of(_conn, fort) if fort else None
        judge_is_player = bool(judge) and judge == pid
        judge_name = "" if judge_is_player else _name_of(judge)
        when = "today" if away == 0 else f"on {day_name}"
        who = ("My lord judges." if judge_is_player or not judge_name
               else f"Your justice, {judge_name}, judges in your stead.")
        moot = {
            "next_day": next_day, "days_away": away, "day_name": day_name,
            "hour": justice_model.MOOT_HOUR,
            "judge_id": judge or "", "judge_name": judge_name,
            "judge_is_player": judge_is_player,
            "judge_line": who,
            # the moot morning's margin notice (HUDBar): the server's words
            "morning_line": ("The moot sits at "
                             f"{'nine' if justice_model.MOOT_HOUR == 9 else justice_model.MOOT_HOUR}"
                             f" in the great hall. {who}"),
            "opens_minute": justice_model.MOOT_HOUR * 60,
            "ends_minute": (justice_model.MOOT_HOUR * 60
                            + justice_model.MOOT_DURATION_MIN),
            "heard_per_sitting": justice_model.MOOT_HEARD_PER_SITTING,
            "line": (f"The moot sits {when} at "
                     f"{'nine' if justice_model.MOOT_HOUR == 9 else justice_model.MOOT_HOUR}"
                     f" in the great hall. {who}"),
        }

    # a WITHDRAW order of his for a case rides: its row says so, so the roll shuts the button (one read of the orders)
    try:
        from db import matter_post
        _ob = matter_post.order_book(_conn, pid, None, 0)["case_r"]
        for _r in (heard_rows + read_rows + settled_rows + bound_rows + church_rows + against_rows
                   + ([mine] if mine else [])):
            _w = next((x for x in _ob.get(_r.get("id"), []) if x.get("kind") == "withdraw"), None)
            if _w:
                _r["riding"] = {"kind": "withdraw", "to_name": _w["to_name"]}
    except Exception as exc:
        print(f"[justice_api] riding withdraw marks skipped: {exc}")
    return {"heard": heard_rows, "read": read_rows,
            "settled": settled_rows[:12], "bound": bound_rows[:12],
            "mine": mine, "against": against_rows, "church": church_rows,
            "moot": moot,
            "shire": {"days_away": shire_away, "line": shire_line}}
