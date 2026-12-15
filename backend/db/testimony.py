"""TESTIMONY (cases epic C5c, plan ~/.claude/plans/cases-and-evidence.md section 10g).

The lord asks a soul a TOPIC question about an open case ("Where were you at that hour?"). The soul
answers by choosing one id from a short MENU the game can hold him to; the id is validated, recorded
as a `testified` Deed, and shown to the lord as a dim record line. No option is marked true or false
anywhere: the soul knows his own truth from his other blocks, and whether he lied is read later from
the case (C5d), never from a flag.

    menu(conn, cid, case, topic)   -> [{id, kind, refs}]       partitioned by the soul's state
    topics_for(conn, case)         -> [{id, label}]            what the case's trail can answer
    block(conn, cid, case, topic, options, lord)  -> prompt text (DYN_TESTIFY_*, all in ddx)
    for_menu(conn, cid, case_id, topic, lord)     -> {case_id, topic, options, block} | None
    record(conn, cid, case, topic, opt, ears)     -> the testified deed id | None
    payload(conn, cid, case, topic, opt)          -> the turn result's `testimony`

THE PARTITION (plan 4f.6): HONEST soul = what he truly holds on the topic (or dont_know) + refuse;
HUSHED soul (a hush still holding on the case's deed) = holds + his prepared covers + dont_know + refuse;
DOER (a real INVOLVED_IN doer role on a deed that is no rumour) = covers + dont_know + deny + refuse
+ confess (on the PUBLIC topics keys / the_record he also has his true holds). NO ORACLE: the kind of
a negative answer never marks a liar - dont_know, deny and refuse are open to EVERY soul (confess is the doer's only).
A refs dict holds RAW ids/words: place (location id), who / doer (cid lists), source (cid),
descriptor, record, story (text). Everything is fail-soft: a menu that will not build is no menu.
"""
import json
import zlib

TOPIC_IDS = ("what_saw", "whereabouts", "who_with", "keys", "the_record")
TOPIC_LABELS = {
    "what_saw": "What did you see?",
    "whereabouts": "Where were you at that hour?",
    "who_with": "Who was with you then?",
    "keys": "Who holds the keys?",
    "the_record": "What does the roll say?",
}
_TOPIC_CONST = {"what_saw": "DYN_TESTIFY_TOPIC_SAW", "whereabouts": "DYN_TESTIFY_TOPIC_WHERE",
                "who_with": "DYN_TESTIFY_TOPIC_WITH", "keys": "DYN_TESTIFY_TOPIC_KEYS",
                "the_record": "DYN_TESTIFY_TOPIC_RECORD"}
_CLAIM_CONST = {"at": "DYN_TESTIFY_CLAIM_AT", "elsewhere": "DYN_TESTIFY_CLAIM_ELSEWHERE",
                "with": "DYN_TESTIFY_CLAIM_WITH", "saw": "DYN_TESTIFY_CLAIM_SAW",
                "saw_unknown": "DYN_TESTIFY_CLAIM_SAW_UNKNOWN", "told": "DYN_TESTIFY_CLAIM_TOLD",
                "keys": "DYN_TESTIFY_CLAIM_KEYS", "record": "DYN_TESTIFY_CLAIM_RECORD",
                "cover": "DYN_TESTIFY_CLAIM_COVER", "dont_know": "DYN_TESTIFY_CLAIM_DONT_KNOW",
                "deny": "DYN_TESTIFY_CLAIM_DENY", "refuse": "DYN_TESTIFY_CLAIM_REFUSE",
                "confess": "DYN_TESTIFY_CLAIM_CONFESS"}
_HUSH_HOLDING = ("threatened", "asked", "paid", "seal")   # as case_trail: a hush still holding
WHO_CAP = 4


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _detail(case):
    d = (case or {}).get("detail_obj")
    return d if isinstance(d, dict) else {}


# ------------------------------------------------------------------ the info stake (cases C6a)

INFO_PREFIX = "info"


def info_key(soul, kind, aid):
    """The scene-state key of a won info attempt (parley_session.challenge_rolls dies with the talk)."""
    return f"{INFO_PREFIX}|{soul}|{kind}|{aid}"


def info_open_for(sess, soul):
    """-> [(kind, id, level 'full'|'half')]: what `soul` was won over to tell this talk."""
    out = []
    book = getattr(sess, "challenge_rolls", None) or {}
    pre = f"{INFO_PREFIX}|{soul}|"
    for k, v in sorted(book.items()):
        if not str(k).startswith(pre) or not isinstance(v, dict):
            continue
        parts = str(k).split("|", 3)
        if len(parts) == 4 and v.get("level") in ("full", "half"):
            out.append((parts[2], parts[3], v["level"]))
    return out


def about_words(conn, viewer, kind, aid):
    """The subject of an info attempt in words, as `viewer` names it: a case -> its matter (justice_api.matter_of)
    plus ' against ' + the accused when charged; a person -> his name. '' when unknown."""
    try:
        from db import deeds
        namer = deeds.viewer_namer(conn, viewer)
        if kind == "person":
            # known-gated: a name he cannot put to the soul is no subject he can name
            return (namer(aid) or "") if aid and namer.knows(aid) else ""
        if kind == "case":
            import justice_api
            from db import justice_engine as je
            case = je.case_of(conn, aid)
            if not case:
                return ""
            w = justice_api.matter_of(case.get("crime") or "")
            acc = case.get("accused_id") or ""
            if acc and case.get("state") in ("accused", "bound_over", "tried"):
                nm = namer(acc) if namer.knows(acc) else ""
                if nm:
                    w += f" against {nm}"
            return w
    except Exception as exc:
        print(f"[testimony] about words skipped: {exc}")
    return ""


# ------------------------------------------------------------------ topics

MONEY_CRIMES = ("embezzlement", "theft")


def is_money_case(conn, case):
    """FR11a N1: a money crime by the deed's KIND (public: the telling the lord holds), never its hidden trail,
    so a tale and a true deed with the same telling ask, lack and grade alike."""
    from db import deeds
    if not case:
        return False
    d = deeds.get(conn, case.get("deed_id") or "") or {}
    return str(d.get("kind") or case.get("crime") or "") in MONEY_CRIMES


def topics_for(conn, case):
    """The topics this case's KIND can answer, in menu order (FR11a N1: never the hidden trail - a soul
    with nothing on a topic answers dont_know). Money crimes add keys and the roll. [] for no case."""
    if not case:
        return []
    out = ["what_saw", "whereabouts", "who_with"]
    if is_money_case(conn, case):
        out += ["keys", "the_record"]
    return [{"id": t, "label": TOPIC_LABELS[t]} for t in out]


# ------------------------------------------------------------------ the soul's state

def deeds_involved(conn, deed_id):
    from db import deeds
    return deeds.involved(conn, deed_id)


_DOER_ROLES = ("actor", "partner", "turner", "arranger", "plotter")   # = deeds.DOER_ROLES


def _held(conn, cid, deed_id):
    """-> {via, source, hush: (by, how) | None} for the soul's KNOWS_DEED edge ({} when he has none)."""
    from db import deeds
    if not deed_id:
        return {}
    wc = deeds.has_word_cols(conn)
    row = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via"
               + (", coalesce(r.source, ''), coalesce(r.hushed_by, ''), coalesce(r.hush_how, '')"
                  if wc else ""), {"c": cid, "d": deed_id})
    if not row:
        return {}
    hush = (row[2], row[3]) if wc and row[2] and row[3] in _HUSH_HOLDING else None
    return {"via": row[0] or "", "source": (row[1] if wc else "") or "", "hush": hush}


def _is_doer(conn, cid, deed_id):
    """A REAL doer: an INVOLVED_IN doer role on a deed that is no rumour (never cast_of: a rumour's
    alleged cast is not the truth)."""
    from db import deeds
    d = deeds.get(conn, deed_id) if deed_id else None
    if not d or d.get("rumour"):
        return False
    return any(c == cid and r in deeds.DOER_ROLES for c, r in deeds.involved(conn, deed_id))


def _covers(case, cid, topic):
    """The soul's prepared covers on this topic -> [{kind, refs}]: detail.cover entries keyed to him. A
    STRUCTURED one (C7a: {by, topic, claim: elsewhere|with, place | who}) comes back as the SAME claim kind
    an honest soul gives, so the lord cannot tell it from the truth; a legacy {by, topic?, story} is a
    `cover` claim. Capped at three."""
    cov = _detail(case).get("cover")
    out = []
    items = []
    if isinstance(cov, dict):
        for k, v in cov.items():
            for e in (v if isinstance(v, list) else [v]):
                items.append((str(k), e))
    elif isinstance(cov, list):
        items = [(str((e or {}).get("by") or ""), e) for e in cov if isinstance(e, dict)]
    for by, e in items:
        if by != cid:
            continue
        t = str(e.get("topic") or "") if isinstance(e, dict) else ""
        if t not in ("", topic):
            continue
        claim = str(e.get("claim") or "") if isinstance(e, dict) else ""
        if claim == "elsewhere" and e.get("place"):
            out.append({"kind": "elsewhere", "refs": {}})      # no place ref: an honest "elsewhere" carries none, so the record cannot tell them apart
        elif claim == "with" and e.get("who"):
            out.append({"kind": "with", "refs": {"who": [str(x) for x in e["who"]][:WHO_CAP]}})
        else:
            story = str(e.get("story") if isinstance(e, dict) else e or "").strip()
            if story:
                out.append({"kind": "cover", "refs": {"story": story[:160]}})
    return out[:3]


def _maker(conn, case, cid):
    """Is `cid` the MAKER of the invented / planted tale this case stands on (rumour_by)? He knows it
    false, so he is treated exactly as a bought witness (C5g-2b)."""
    try:
        from db import deeds
        d = deeds.get(conn, case.get("deed_id") or "") if case.get("deed_id") else None
        return bool(d and d.get("rumour") and cid and str(d.get("rumour_by") or "") == cid
                    and str(d.get("rumour_origin") or "").strip() in ("invented", "planted"))
    except Exception:
        return False


def _bought(case, cid, conn=None):
    """Is `cid` a witness the lord's player SUBORNED on this case (detail.sworn[].suborned), or (given
    `conn`) the maker of the tale it stands on? He did not see it; he is offered the sighting an honest
    eyewitness would give, so no one can tell him apart."""
    return any(isinstance(x, dict) and x.get("cid") == cid and x.get("suborned")
               for x in _detail(case).get("sworn") or ()) or (conn is not None and _maker(conn, case, cid))


def _me(conn, cid):
    """-> (roles, council_of) of the soul (as case_trail._case_lines reads `me`)."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.council_of, '')", {"c": cid})
    return ((row[0] or []) if row else []), ((row[1] or "") if row else "")


def _record_text(conn, tr, cid, namer, roles=()):
    """The roll line the soul knows: the SAME gates as case_trail._case_lines (reeve_skim's render for
    the townsfolk who know it, the steward_skim figure only for a chancellor / steward reader, a
    booked_as entry for those who know it)."""
    import dialogue_dynamic_ext as ddx
    from db import finance_model as fm
    from db import case_trail
    from db.household_generator import role_key_of
    rec = tr.get("record") or {}
    if cid not in (rec.get("known_by") or []):
        return ""
    if tr.get("spec") == "reeve_skim" and rec.get("real") is not None:
        row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": tr.get("place") or ""})
        if row and row[0]:
            return ddx.fill(ddx.DYN_CASE_RENDER_PAID, place=row[0], real=fm.fmt_lsd(int(rec["real"])))
    if (tr.get("spec") == "steward_skim" and rec.get("mode") == "short_render"
            and rec.get("entered") is not None
            and any(role_key_of([r]) in case_trail._OFFICE_ROLL_READERS for r in roles or ())):
        return ddx.fill(ddx.DYN_CASE_ROLL_SHORT, entered=fm.fmt_lsd(int(rec["entered"])))
    if rec.get("mode") == "booked_as" and rec.get("ledger_ids"):
        led = _one(conn, "MATCH (l:LedgerNode {id: $i}) RETURN l.day, l.lines", {"i": rec["ledger_ids"][0]})
        try:
            line = (json.loads(led[1] or "[]") or [{}])[0] if led else {}
        except (TypeError, ValueError, IndexError):
            line = {}
        if isinstance(line, dict) and line.get("label") and line.get("by"):
            from db import finance_facts as ff
            return ddx.fill(ddx.DYN_CASE_ROLL_BOOKED, entered=fm.fmt_lsd(int(rec.get("entered") or 0)),
                            when=ff._fmt_day(led[0]), label=str(line["label"]),
                            by=namer(str(line["by"])) or "someone")
    return ""


def _holds(conn, cid, case, topic, tr, held):
    """What he truly holds on the topic -> [{id, kind, refs}] (a single dont_know when nothing)."""
    from db import deeds
    did = case.get("deed_id") or ""
    present = tr.get("present") or []
    via = held.get("via") or ""
    dont = [{"id": "dont_know", "kind": "dont_know", "refs": {}}]
    if topic == "whereabouts":
        place = tr.get("room") or tr.get("place") or ""
        if cid in present and place:
            return [{"id": "at", "kind": "at", "refs": {"place": place}}]
        if present and cid not in present:
            return [{"id": "elsewhere", "kind": "elsewhere", "refs": {}}]
        return dont
    if topic == "who_with":
        if cid not in present:
            return dont
        # only a soul who SAW (identified) the doers may name them as present
        doers = ({c for c, r in deeds.involved(conn, did) if r in deeds.DOER_ROLES}
                 if via != "saw" else set())
        others = [c for c in present if c != cid and c not in doers][:WHO_CAP]
        return [{"id": "with", "kind": "with", "refs": {"who": others}}] if others else dont
    if topic == "what_saw":
        doers = [c for c, r in deeds.involved(conn, did) if r in deeds.DOER_ROLES and c != cid]
        if via == "saw" and doers:
            return [{"id": "saw", "kind": "saw", "refs": {"doer": doers[:2]}}]
        if via == "saw_unknown" and doers:
            from db import officer_missions as om   # a stranger stays a stranger: NEVER his cid
            return [{"id": "saw_unknown", "kind": "saw_unknown",
                     "refs": {"descriptor": om._inq_descriptor(conn, doers[0])}}]
        if held.get("source"):
            return [{"id": "told", "kind": "told", "refs": {"source": held["source"]}}]
        return dont
    if topic == "keys":
        keyed = (tr.get("means") or {}).get("office_holders") or []
        _roles, council = _me(conn, cid)       # as case_trail: an office holder or the victim lord's councillor
        d = deeds.get(conn, did) or {}
        lord_ok = bool(council) and council in (d.get("victim_id"), case.get("victim_id"))
        return ([{"id": "keys", "kind": "keys", "refs": {"who": list(keyed)[:WHO_CAP]}}]
                if (tr.get("means") or {}).get("kind") == "chest" and keyed
                and (cid in keyed or lord_ok) else dont)
    if topic == "the_record":
        from db import deeds as _d
        text = _record_text(conn, tr, cid, _d.viewer_namer(conn, cid), _me(conn, cid)[0])
        return [{"id": "record", "kind": "record", "refs": {"record": text}}] if text else dont
    return dont


def menu(conn, cid, case, topic, info=""):
    """`_menu`, then (cases C5d) a soul the lord has CRACKED on this topic is limited to his truthful
    options: what he holds, or - a doer - confess; never a cover, a denial, a refusal or a dont_know."""
    opts = _menu(conn, cid, case, topic, info)
    try:
        from db import case_board
        if opts and case_board.cracked(conn, cid, case.get("id") or "", topic):
            doer = _is_doer(conn, cid, case.get("deed_id") or "")
            out = [o for o in opts if o["kind"] not in ("cover", "deny", "refuse", "dont_know", "confess")
                   and not str(o.get("id") or "").startswith("cover")      # a broken alibi is gone
                   and not (o["kind"] == "saw" and topic == "what_saw" and _bought(case, cid, conn))]  # his bought sighting is the lie
            if doer:
                out.append({"id": "confess", "kind": "confess", "refs": {}})
            return out or [{"id": "dont_know", "kind": "dont_know", "refs": {}}]
    except Exception as exc:
        print(f"[testimony] crack limit skipped: {exc}")
    return opts


def _half_descriptor(conn, cid):
    """A half-won sighting hides WHO: a role-stripped look (sex, age) - never an office, trade or noble role,
    which would give the man away - else 'a stranger'."""
    try:
        from db import name_knowledge as nk
        from db import officer_missions as om
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender, c.dob", {"c": cid}) if cid else None
        if not row:
            return "a stranger"
        age = None
        if row[1]:
            age = max(0, int(om._today(conn) - row[1].toordinal()) // 365)
        return nk.stranger_descriptor([], row[0], age, False).lower()
    except Exception:
        return "a stranger"


def _menu(conn, cid, case, topic, info=""):
    """The answers open to `cid` on `topic` of `case` -> [{id, kind, refs}], [] when none (fail-soft).
    See the module docstring for the partition."""
    try:
        from db import case_trail
        if topic not in TOPIC_IDS or not case or not cid:
            return []
        did = case.get("deed_id") or ""
        tr = case_trail.trail_of(conn, did)
        held = _held(conn, cid, did)
        doer = _is_doer(conn, cid, did)
        hushed = bool(held.get("hush")) and (held["hush"][1] == "seal" or info != "full")      # C6a: won over fully, the hush breaks (seal never breaks)
        covers = [{"id": f"cover{i + 1}", "kind": o["kind"], "refs": o["refs"]}
                  for i, o in enumerate(_covers(case, cid, topic))]
        deny = {"id": "deny", "kind": "deny", "refs": {}}
        refuse = {"id": "refuse", "kind": "refuse", "refs": {}}
        dont = {"id": "dont_know", "kind": "dont_know", "refs": {}}
        holds = _holds(conn, cid, case, topic, tr, held)
        if info == "half" and topic == "what_saw" and any(o["kind"] == "saw" for o in holds):
            # C6a: half won over, the sighting comes without the name: a descriptor (the same stranger
            # a soul who never learned the doer's name gives), never his cid
            from db import officer_missions as om
            _dr = [c for c, r in deeds_involved(conn, did) if r in _DOER_ROLES and c != cid]
            holds = [({"id": "saw_unknown", "kind": "saw_unknown",
                       "refs": {"descriptor": _half_descriptor(conn, _dr[0] if _dr else "")}}
                      if o["kind"] == "saw" else o) for o in holds]
        real = [o for o in holds if o["kind"] != "dont_know"]
        if doer:    # public facts (the keys, the roll) he may state; never his own whereabouts / sightings
            pub = real if topic in ("keys", "the_record") else []
            return pub + covers + [dont, deny, refuse, {"id": "confess", "kind": "confess", "refs": {}}]
        out = list(holds)
        if topic == "what_saw" and _bought(case, cid, conn):
            from db import go_between, word
            from db import justice_engine as je
            # FR13 N7: the lord who suborned him, and the accused as HE may know it - a tale and a true
            # deed with the same telling give the same `saw` option
            # (the tale's MAKER names whom HE alleged - his own lie, NPC-side; a suborned witness names whom
            # the lord's own telling shows)
            acc = je.accused_shown(case) or go_between._alleged(
                conn, did, case, "" if _maker(conn, case, cid) else word.player_id(conn))
            if acc and acc != cid:     # the SAME option an honest eyewitness gets: a `saw` naming the accused
                out = [{"id": "saw", "kind": "saw", "refs": {"doer": [acc]}}] \
                    + [o for o in out if o["kind"] not in ("saw", "saw_unknown", "dont_know")]
        if hushed or covers or _bought(case, cid, conn):
            out += covers + ([] if any(o["kind"] == "dont_know" for o in out) else [dont])
        return out + [deny, refuse]     # deny is no oracle: every soul may say it, guilty or not
    except Exception as exc:
        print(f"[testimony] menu skipped: {exc}")
        return []


# ------------------------------------------------------------------ the prompt block

def _traits(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits", {"c": cid})
    return {str(t).strip().lower() for t in ((row[0] or []) + (row[1] or []))} if row else set()


def tell_well(conn, cid, lord, case_id):
    """Would a lie of his be well hidden? His deceit (Deceitful +, Schemer +, Honest -, and intrigue)
    against the lord's perception (Perceptive and intrigue), with a small keyed noise: the same soul,
    lord and case always answer the same. True = well hidden."""
    from db import skills
    mine = _traits(conn, cid)
    his = (skills.skill_of(conn, cid, "intrigue") + 3 * ("deceitful" in mine) + 3 * ("schemer" in mine)
           - 3 * ("honest" in mine))
    theirs = skills.skill_of(conn, lord, "intrigue") + 3 * ("perceptive" in _traits(conn, lord)) if lord else 0
    noise = (zlib.crc32(f"{case_id}|{cid}|{lord}|tell".encode()) % 5) - 2
    return his + noise >= theirs


def claim_text(conn, cid, opt, namer=None):
    """One option's prompt claim (DYN_TESTIFY_CLAIM_*), its names through the soul's own namer."""
    import dialogue_dynamic_ext as ddx
    from db import deeds
    namer = namer or deeds.viewer_namer(conn, cid)
    kind, r = opt["kind"], opt.get("refs") or {}

    def nm(c):
        return "you" if c == cid else (namer(c) or "someone")

    def names(cs):
        return ", ".join(nm(c) for c in cs or ()) or "someone"
    slots = {}
    if kind == "at":
        row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": r.get("place") or ""})
        slots = {"place": (row[0] if row and row[0] else "") or "that place"}
    elif kind in ("with", "keys"):
        slots = {"who": names(r.get("who"))}
    elif kind == "saw":
        slots = {"doer": names(r.get("doer"))}
    elif kind == "saw_unknown":
        slots = {"descriptor": r.get("descriptor") or "a stranger"}
    elif kind == "told":
        slots = {"source": nm(r.get("source") or "")}
    elif kind == "record":
        slots = {"record": r.get("record") or ""}
    elif kind == "cover":
        slots = {"story": r.get("story") or ""}
    return ddx.fill(getattr(ddx, _CLAIM_CONST[kind]), **slots)


def court_hall(conn, case_id="", speaker_id=""):
    """CASES C5i: who hears what is said before the court, or None. Only when a formal court sits,
    `case_id` is the court's CALLED case, and the lord and the speaker are both in the hall: the souls
    under the sitting's room - the lord, then the case's parties and witnesses, the chair, the judge,
    then the rest of the room - capped at punishments.AUDIENCE_CAP (the lord always counted). A
    question put outside the hall is no court testimony."""
    try:
        import parley_session as ps
        if not ps.formal_is_court():
            return None
        if not case_id or (ps.court_state() or {}).get("called") != case_id:
            return None
        room = ps.formal_room()
        if not room:
            return None
        from db import moot_session as ms
        from db import punishments
        from db import justice_engine as je
        locs = ms._locations() or {}
        pid = ms._player_id(conn)
        if locs.get(pid) != room or (speaker_id and locs.get(speaker_id) != room):
            return None
        inroom = {c for c, r in locs.items() if r == room and c != pid and ms._alive(conn, c)}
        order = []
        case = je.case_of(conn, case_id) or {}
        cc = ms.case_cast(conn, case)
        for c in ([case.get("accuser_id"), case.get("accused_id"), speaker_id] + list(cc["witnesses"])
                  + [ps.formal_chair(), ps.formal_judge()] + sorted(inroom)):
            if c and c in inroom and c not in order:
                order.append(c)
        return set(order[:punishments.AUDIENCE_CAP]) | {pid}
    except Exception as exc:
        print(f"[testimony] court hall unread: {exc}")
        return None


def block(conn, cid, case, topic, options, lord=""):
    """The testimony block the soul reads (volatile, beside the matter line): header, one line per
    option, and for a doer or a hushed soul the tell line. '' for no options."""
    import dialogue_dynamic_ext as ddx
    import justice_api
    from db import deeds
    if not options:
        return ""
    matter = justice_api.matter_of(case.get("crime") or "")
    topic_words = ddx.fill(getattr(ddx, _TOPIC_CONST[topic]), **({"matter": matter}
                                                                 if topic != "keys" else {}))
    namer = deeds.viewer_namer(conn, cid)
    lines = [ddx.fill(ddx.DYN_TESTIFY_HEADER, topic=topic_words)]
    if court_hall(conn, case.get("id") or "", cid) is not None:        # CASES C5i: asked at a formal court sitting - the hall hears it all
        lines.append(ddx.DYN_TESTIFY_AT_MOOT)
    for o in options:
        lines.append(ddx.fill(ddx.DYN_TESTIFY_OPT, id=o["id"], claim=claim_text(conn, cid, o, namer)))
    did = case.get("deed_id") or ""
    cracked = False
    try:
        from db import case_board
        cracked = case_board.cracked(conn, cid, case.get("id") or "", topic)
    except Exception:
        pass
    # a CRACKED soul has no lie left to hide: no tell line (it would contradict the crack line)
    if not cracked and (_is_doer(conn, cid, did) or _held(conn, cid, did).get("hush")
                        or _covers(case, cid, topic) or _bought(case, cid, conn)):    # never read off "deny" alone
        lines.append(ddx.DYN_TESTIFY_TELL_WELL if tell_well(conn, cid, lord, case.get("id") or "")
                     else ddx.DYN_TESTIFY_TELL_POORLY)
    return "\n".join(lines) + "\n"


def for_menu(conn, cid, case_id, topic, lord="", info=""):
    """What build_deed_menu stores as menu['testimony'] -> {case_id, topic, options, block}, or None
    (no such case or topic, nothing to answer). Fail-soft."""
    try:
        from db import justice_engine as je
        case = je.case_of(conn, case_id) if case_id else None
        if not case or topic not in TOPIC_IDS:
            return None
        opts = menu(conn, cid, case, topic, info)
        if not opts:
            return None
        return {"case_id": case_id, "topic": topic, "options": opts,
                "block": block(conn, cid, case, topic, opts, lord)}
    except Exception as exc:
        print(f"[testimony] block skipped: {exc}")
        return None


def schema_ids(menu_):
    """The ids the turn schema offers as `testify` (empty tuple = no field)."""
    t = (menu_ or {}).get("testimony") or {}
    return tuple(o["id"] for o in t.get("options") or ())


def pick_option(blk, tid):
    """The offered option the soul chose, or None: an id that was not offered is DROPPED (the
    caller logs it), never a failed turn. `blk` = menu['testimony']."""
    return next((o for o in ((blk or {}).get("options") or ()) if o.get("id") == tid), None) \
        if tid else None


# ------------------------------------------------------------------ the record

def _facts(topic, opt):
    f = [f"topic:{topic}", f"claim:{opt['kind']}"]
    r = opt.get("refs") or {}
    if r.get("place"):
        f.append(f"at:{r['place']}")
    for k in ("who", "doer"):
        f += [f"{k}:{c}" for c in r.get(k) or ()]
    if r.get("source"):
        f.append(f"source:{r['source']}")
    for k in ("descriptor", "record", "story"):      # C5e-1: the case file shows what was said
        if r.get(k):
            f.append(f"{k}:{r[k]}")
    if opt.get("coerced") and opt.get("kind") == "confess":    # C6c-1: drawn out by torture (court weighs it half)
        f.append("coerced:1")
    # the facts column is comma-split: a comma inside record / story prose becomes a semicolon (no double spaces)
    return [x.replace(", ", "; ").replace(",", ";") for x in f]


def refs_named_from_facts(conn, viewer, facts, namer=None, places=None):
    """Decode a testified deed's facts for the case file -> (topic, claim kind, refs_named), names
    through `viewer`'s own namer (a stranger stays 'a girl'). Same keys as payload's refs_named.
    `namer` / `places` ({location id: name}) let a caller decoding many rows share one prefetch."""
    from db import deeds
    topic = kind = ""
    got = {"who": [], "doer": []}
    for f in facts or ():
        k, _s, v = str(f).partition(":")
        if k == "topic":
            topic = v
        elif k == "claim":
            kind = v
        elif k in ("who", "doer"):
            got[k].append(v)
        elif k in ("at", "source", "descriptor", "record", "story"):
            got[k] = v
    namer = namer or deeds.viewer_namer(conn, viewer)
    named = {}
    if got.get("at"):
        if places is not None:
            named["place"] = places.get(got["at"]) or ""
        else:
            row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": got["at"]})
            named["place"] = (row[0] if row and row[0] else "") or ""
    if got["who"]:
        named["who"] = ", ".join(namer(c) or "someone" for c in got["who"])
    if got["doer"] and kind == "saw":
        named["doer"] = ", ".join(namer(c) or "someone" for c in got["doer"])
    elif got["doer"]:       # a legacy saw_unknown row stored the stranger's cid: the look, never the name
        from db import officer_missions as om
        named["descriptor"] = ", ".join(om._inq_descriptor(conn, c) or "someone" for c in got["doer"])
    if got.get("source"):
        named["source"] = namer(got["source"]) or "someone"
    for k in ("descriptor", "record", "story"):
        if got.get(k):
            named[k] = got[k]
    return topic, kind, named


def record(conn, cid, case, topic, opt, ears=(), at_court=False):
    """A valid testify -> one `testified` Deed (not a crime; no truth flag): actor = the witness,
    subject = the case's accused when there is one, ref_id = the case id, facts = topic / claim / refs;
    the souls in earshot (the lord among them) hold it via saw. -> deed id or None. Never raises."""
    try:
        from db import deeds
        from db.deeds import h
        now = deeds._now(conn)
        acc = case.get("accused_id") or ""
        key = "|".join((str(case.get("id")), cid, topic, opt["id"], str(now)))
        did = f"deed_testified_{h(key)}"
        # CASES C5i: `at_court` is set by the TALK path only (a turn spoken aloud before the court; never
        # blackmail's _tell_all): then the whole HALL hears it, not the table's ears - when the case is the
        # court's called one and the lord and the speaker both stand in the hall (court_hall)
        hall = court_hall(conn, case.get("id") or "", cid) if at_court else None
        if hall is not None:
            ears = hall
        wit = sorted({str(e) for e in ears or () if e and e != cid})
        out = deeds.record(
            conn, "testified", cid, subject_ids=((acc,) if acc and acc != cid else ()),
            fort_id=case.get("fort_id") or "", county_id=case.get("county_id") or "",
            minute=now, facts=_facts(topic, opt), ref_id=case.get("id") or "",
            witnesses=(() if hall is not None else wit),
            deed_id=did, crime_key="", origin="play")
        sctx = {}               # ONE context for every teaching below (one deed, many hearers)
        if hall is not None and out:
            for h_ in wit:      # they HEARD it said: learned as a sighting, no witness turn queued per hearer
                try:         # a testified deed has no reaction to feel
                    deeds.learn(conn, h_, out, "saw", minute=now, feel=False, queue=False, sctx=sctx)
                except Exception as exc:
                    print(f"[testimony] hall teach skipped: {exc}")
        elif hall is None and out:
            try:
                for w in wit:
                    if w != cid and not deeds._is_player_fast(conn, w):
                        bel = deeds._resolve_word(conn, w, out, "told", source=cid)[2]
                        deeds.set_belief(conn, w, out, bel, feel=False)
            except Exception as exc:
                print(f"[testimony] hearer belief skipped: {exc}")
        if opt.get("kind") == "confess" and case.get("deed_id") and not opt.get("coerced"):
            # (a confess drawn by torture teaches NO true deed, whoever he is: the footprint is the same
            # for a doer and an innocent; the lord holds the `coerced` rumour dungeon minted)
            # a CONFESSION is something every hearer now KNOWS: the case's deed, firsthand, the
            # confessor the source (the lord then holds it as he holds what he saw)
            sctx_c = {}
            for h_ in wit:
                try:
                    deeds.learn(conn, h_, case["deed_id"], "confessed", minute=now, source=cid, sctx=sctx_c)
                except Exception as exc:
                    print(f"[testimony] confess teach skipped: {exc}")
        return out
    except Exception as exc:
        print(f"[testimony] record skipped: {exc}")
        return None


def payload(conn, cid, case, topic, opt, by_name="", lord=""):
    """The turn result's `testimony` {case_id, topic, kind, by, by_name, refs_named} (plan 10g.4);
    names through the LORD's viewer namer (`lord`; the witness's own when none), as the case file does."""
    from db import deeds
    namer = deeds.viewer_namer(conn, lord or cid)
    r = opt.get("refs") or {}
    named = {}
    if r.get("place"):
        row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": r["place"]})
        named["place"] = (row[0] if row and row[0] else "") or ""
    if r.get("who"):
        named["who"] = ", ".join(namer(c) or "someone" for c in r["who"])
    if r.get("doer"):
        named["doer"] = ", ".join(namer(c) or "someone" for c in r["doer"])
    if r.get("descriptor"):     # a stranger: the look, never the name
        named["descriptor"] = r["descriptor"]
    if r.get("source"):
        named["source"] = namer(r["source"]) or "someone"
    if r.get("record"):
        named["record"] = r["record"]
    if r.get("story"):
        named["story"] = r["story"]
    # by_name = the speaker AS THE LORD perceives him (the caller passes the masked name), never c.name
    return {"case_id": case.get("id") or "", "topic": topic, "kind": opt["kind"], "by": cid,
            "by_name": by_name or "", "refs_named": named}
