"""The chair's letter after a sitting the lord did not stay for (council
sits without you, plan D3; user 2026-10-21: "they make a decision, but present
it to me to be approved. Maybe in a letter form, giving a summary of the
council session").

Two halves, the steward's account letter's own pattern (db/account_cover.py):

- THE MINUTES are a FORM (letter blob `form`, kind 'minutes'): who sat, where,
  and for each matter what was moved, how the table divided and who stood
  where - the code's own record, fixed words, drawn by the client as a
  document. They are not anyone's voice, and they are a whole letter on their
  own.
- THE CHAIR'S NOTE above them is MODEL-WRITTEN or there is none (no canned
  voice): `queue` asks the model on the ambient slot after the letter is
  minted; `drain` (called from instrument_cover.drain, which the post engine's
  passes already call) lays it on the letter while it is still unread.

The verbs are not in the letter: the docket (Before You) carries each
recommendation's Seal / Refuse there, overlaid on the matter's own card.
"""
import json
import threading

_LOCK = threading.Lock()
_pending = []          # [(letter_id, chair_name, parts|None, ev_id)]

NOTE_MAX = 1400

_VERDICT_WORDS = {"carried": "carried", "rejected": "turned down",
                  "tied": "evenly divided"}

# What a carried press_case comes to once the lord seals it (bug inbox 10-30):
# the court only - the minutes wait on his seal, and a sitting day named now
# could be past by the time he reads them. Fixed narration (the clerk's form).
_SEALED_COURT = {
    "hall": "If sealed: the accused answers before the next sitting of your moot.",
    "shire": "If sealed: the accused is bound over to the next shire quarter-day.",
    "church": "If sealed: the matter is referred to the next sitting of the court of the faith.",
}


def sealed_effect(it):
    """The fixed line of what sealing a carried item does ('' for most)."""
    if (it.get("verdict") or "") != "carried":
        return ""
    return _SEALED_COURT.get(str(it.get("court") or ""), "")


def form_of(facts, d, month_names, house=""):
    """The minutes as a form: {kind, title, house, day, month, year, sat,
    chair, items: [{matter, motion, verdict, for, against, abstained}]}."""
    items = []
    for it in facts.get("items") or []:
        items.append({
            "matter": str(it.get("matter") or ""),
            "motion": str(it.get("motion") or ""),
            "verdict": str(it.get("verdict") or ""),
            "for": [str(n) for n in it.get("for") or []],
            "against": [str(n) for n in it.get("against") or []],
            "abstained": [str(n) for n in it.get("abstained") or []],
            "effect": sealed_effect(it),
        })
    return {"kind": "minutes", "title": str(facts.get("room") or "the council"),
            "house": house,
            "day": int(d.day) if d else 0,
            "month": month_names[d.month - 1] if d else "",
            "year": int(d.year) if d else 0,
            "chair": str((facts.get("chair") or {}).get("name") or ""),
            "sat": [str(s.get("name") or "") for s in facts.get("seated") or []
                    if s.get("name")],
            "minutes": facts.get("sat_minutes"),
            "items": items}


def body_of(form):
    """The minutes in words, for every reader that has no form drawer (the
    letter's plain body until the chair's note lands)."""
    out = [f"The minutes of the council in {form.get('title') or 'the hall'}"
           + (f", {form['day']} {form['month']} {form['year']}"
              if form.get("day") else "") + "."]
    if form.get("sat"):
        out.append("Sat: " + ", ".join(form["sat"]) + ".")
    for it in form.get("items") or []:
        v = _VERDICT_WORDS.get(it.get("verdict"), it.get("verdict") or "")
        line = it.get("motion") or it.get("matter") or "a question"
        out.append(f"{line} - {v} ({len(it.get('for') or [])} for, "
                   f"{len(it.get('against') or [])} against).")
        if it.get("effect"):
            out.append(it["effect"])
    out.append("The table's advice waits on your seal.")
    return "\n\n".join(out)


def _snapshot(conn, chair_cid, pid, facts):
    from db import word, officer_missions
    r = conn.execute("MATCH (c:Character {id: $id}) RETURN c.name, "
                     "c.personality_description, c.roles", {"id": chair_cid})
    row = r.get_next() if r.has_next() else None
    try:
        styled = word._styled_lord(conn, chair_cid, pid)
    except Exception:
        styled = "my lord"
    try:
        score = officer_missions.rel(conn, chair_cid, pid, "opinion")
    except Exception:
        score = 0
    items = []
    for it in facts.get("items") or []:
        items.append({
            "matter": it.get("matter") or "",
            "moved": it.get("motion") or "",
            "verdict": it.get("verdict") or "",
            "for": it.get("for") or [],
            "against": it.get("against") or [],
            "abstained": it.get("abstained") or [],
            "what_was_said": dict(list((it.get("gist") or {}).items())[:6]),
            **({"if_sealed": sealed_effect(it)} if sealed_effect(it) else {}),
        })
    roles = [str(x) for x in ((row[2] if row else None) or [])
             if str(x) not in ("Resident", "Household")]
    return {
        "name": (row[0] if row else "") or "",
        "office": ", ".join(roles[:2]),
        "nature": ((row[1] if row else "") or "")[:300],
        "lord": styled,
        "room": facts.get("room") or "",
        "sat": [s.get("name") for s in facts.get("seated") or [] if s.get("name")],
        "minutes_sat": facts.get("sat_minutes"),
        "items": items,
        "regard": int(score or 0),
    }


_SYS = None

# The chair's letter about a sitting the lord missed, system message.
# Slot: {letter_parts_rule} (db.letter_form.LETTER_PARTS_RULE).
COUNCIL_COVER_SYS = (
    "You chaired your lord's council in the year 1066. Your lord was "
    "not at the board, and the table took up the business without "
    "them. You write to your lord now, above the minutes of "
    "the sitting. The user message is JSON: your name, office and "
    "nature, how you style your lord, the room, who sat and how long, "
    "and each matter - what was moved, how the table divided, who "
    "stood for and against, and the gist of what was said - and how "
    "you stand with your lord (-100..100).\n"
    "Nothing the table decided has been done: every matter waits on "
    "your lord's seal, and the letter is how it is laid before them. "
    "The minutes are set down beneath your note in the clerk's fixed "
    "form and are final. Do not copy them out; give your lord the "
    "sense of the sitting - what each matter came to, where the table "
    "was hard pressed or of one mind, what you would counsel them to "
    "seal or set aside and why, in the manner your nature and your "
    "standing with them lead you to. Add no matter, no vote, no name "
    "and no event the JSON does not hold. Never say that a thing has "
    "been done.\n"
    "First person, period voice, plain words a letter of 1066 could "
    "hold. The body between 60 and 200 words.\n"
    "{letter_parts_rule}\n"
    'Reply STRICT JSON: {"greeting": "<the opening line>", "body": '
    '"<your letter>", "closing": "<the last words before your name>"}')


def _system():
    """Static on purpose (KV cache); every variable rides the user message.
    No example lines (AGENTS.md)."""
    global _SYS
    if _SYS is None:
        from db.letter_form import LETTER_PARTS_RULE
        from prompt_fill import fill
        _SYS = fill(COUNCIL_COVER_SYS, letter_parts_rule=LETTER_PARTS_RULE)
    return _SYS


def _ask(client, snap):
    try:
        resp = client.chat.completions.create(
            model="default", max_tokens=900, temperature=0.8, timeout=60.0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": _system()},
                      {"role": "user", "content": json.dumps(
                          {k: v for k, v in snap.items() if k != "name"}
                          | {"you": snap["name"]})}],
            extra_body={"thinking_budget_tokens": 0})
        from llm_util import extract_json_block
        data = json.loads(extract_json_block(
            resp.choices[0].message.content or "{}") or "{}")
        from db import letter_form
        g, body, c = letter_form.clean_parts(data, snap["name"])
        if not body:
            return None
        return {"greeting": g, "body": body[:NOTE_MAX], "closing": c}
    except Exception as exc:
        print(f"[council] the chair's note was not written: {exc}")
        return None


def send(conn, ai_client, facts, chair_cid, pid):
    """Mint the minutes as a letter from the chair to the lord, then ask the
    model for the chair's note. Returns the letter id, or None. Never raises."""
    try:
        if not (facts and facts.get("items") and chair_cid and pid) \
                or chair_cid == pid:
            return None
        from db import post_engine as pe, finance_model as fm, life_facts
        d = life_facts.game_date_of(conn)
        form = form_of(facts, d, fm.MONTH_NAMES)
        lid = pe.create_letter(conn, chair_cid, pid, body_of(form),
                               intent="news", origin="instrument")
        letter = pe.load_letter(conn, lid) if lid else None
        if letter is None:
            return None
        letter["form"] = form
        letter["body_is_form"] = True
        pe.save_letter(conn, letter)
        # THE MOTIONS RIDE THE LETTER (user, 2026-11-04: seal the council's
        # advice from the minutes, as from Before You): the cards the advice
        # overlays, carried or rejected, are stamped on the letter; sealing is
        # the lord's own act and lands at once (matter_post.matters_on_letter
        # keeps their seal verbs).
        try:
            from db import matter_post
            # by the ADVICE's key, not the card's id: an overlaid card's id is its
            # own source's (fiscal:..., deed:...) and a standalone one has none
            # (Argon on bf1104d); matters_on_letter resolves council:<key>
            mids = [f"council:{it.get('key')}" for it in (facts.get("items") or [])
                    if it.get("key") and it.get("verdict") in ("carried", "rejected")]
            if mids:
                matter_post.stamp_letter(conn, lid, list(dict.fromkeys(mids)))
        except Exception as exc:
            print(f"[council] the minutes' matters were not stamped: {exc}")
        print(f"[council] the chair's minutes go to the lord (letter {lid})")
        queue(conn, lid, chair_cid, pid, facts, ai_client)
        return lid
    except Exception as exc:
        print(f"[council] the chair's minutes were not sent: {exc}")
        return None


def queue(conn, lid, chair_cid, pid, facts, client=None):
    """Ask for the chair's note on letter `lid` on the ambient slot. Never
    raises; True when a job was queued. No model: the bare minutes."""
    try:
        if client is None:
            import mainref
            m = mainref.live_main()
            client = getattr(m, "ai_client", None) if m else None
        if client is None:
            return False
        snap = _snapshot(conn, chair_cid, pid, facts)
        if not snap["name"]:
            return False
        import tick_engine

        ev_id = str((facts or {}).get("ev_id") or "")

        def job(_evs):
            parts = _ask(client, snap)
            with _LOCK:
                _pending.append((lid, snap["name"], parts, ev_id))

        ok = bool(tick_engine.queue_background(job))
        if not ok:
            # A busy slot now (the rising's own pump): try again from drain.
            with _LOCK:
                _retry.append((lid, chair_cid, pid, facts))
        return ok
    except Exception as exc:
        print(f"[council] the chair's note was not queued: {exc}")
        return False


_retry = []            # [(lid, chair_cid, pid, facts)] a busy slot put off


def drain(conn):
    """Lay any landed notes on their (still unread) minutes; re-ask for any
    the slot was too busy to take. A note whose sitting is named (`ev_id`)
    is that sitting's minutes text too, read or unread (WP-MINUTES); and the
    clerk's minutes of a sitting the lord sat land here as well."""
    _drain_minutes(conn)
    with _LOCK:
        batch, _pending[:] = list(_pending), []
        again, _retry[:] = list(_retry), []
    from db import post_engine as pe
    for lid, chair_cid, pid, facts in again:
        letter = pe.load_letter(conn, lid)
        # a named sitting still wants its minutes text once the letter is
        # read (the letter itself is then left as it was - below)
        if (letter and letter.get("body_is_form") and letter.get("state") != "read") \
                or (facts or {}).get("ev_id"):
            queue(conn, lid, chair_cid, pid, facts)
    if not batch:
        return
    from db import post_engine as pe
    from db import letter_form
    for lid, _name, parts, ev_id in batch:
        if not parts:
            continue
        if ev_id:
            lay_minutes_text(conn, ev_id, parts.get("body") or "")
        try:
            letter = pe.load_letter(conn, lid)
            if not letter or letter.get("state") in pe.TERMINAL_STATES \
                    or letter.get("state") == "read":
                continue
            letter["body"] = parts["body"]
            letter.pop("body_is_form", None)
            letter_form.apply_parts(letter, parts.get("greeting") or "",
                                    parts.get("closing") or "")
            pe.save_letter(conn, letter)
            print(f"[council] the chair's note is on letter {lid}")
        except Exception as exc:
            print(f"[council] the chair's note was not laid: {exc}")


# ------------------------------------------- the minutes of the sitting (WP-MINUTES)
#
# Every sitting that rises keeps its own minutes on its EventNode, at
# `detail.resolution.minutes`: {title, day, month, year, chair, sat, items, text}
# - the items the code's own record (who moved what, the verdict, who stood
# where), written at the rising; `text` the clerk's account, written later by
# the model (a sitting the lord sat) or the chair's note above the letter (a
# sitting he did not), '' until it lands or when the model is off. The council
# chamber shows the last one (GET /api/council/minutes).

MINUTES_TEXT_MAX = 1200
MINUTES_WORDS_MAX = 120        # transcript lines the clerk is handed
MINUTES_LINE_MAX = 300         # characters of each

# The clerk's minutes of a sitting that has just risen, system message.
COUNCIL_MINUTES_SYS = (
    "You are the clerk of a lord's council in the year 1066. You set down the "
    "minutes of a sitting that has just risen, for the council's own book. The "
    "user message is JSON: the room and the day, who chaired and who sat, each "
    "matter taken up - what was moved, the verdict, and who stood for, against "
    "and abstained - and the words of the sitting as they were spoken, in order, "
    "each with its speaker.\n"
    "Write what the sitting came to, matter by matter: who brought it, the chief "
    "arguments for and against and who made them, and how it ended. Name a "
    "speaker only by the name the JSON gives. Keep to what was said and decided: "
    "add no matter, vote, name, promise or event the JSON does not hold, and "
    "judge no one. Where the words and the recorded verdict differ, the verdict "
    "stands.\n"
    "Third person, past tense, plain words a clerk of 1066 could write. Between "
    "40 and 160 words; a sitting with nothing decided gets a few lines.\n"
    'Reply STRICT JSON: {"minutes": "<the minutes>"}')

_pending_min = []      # [(ev_id, text|None)] landed clerk's minutes
_retry_min = []        # [(ev_id, payload)] a busy slot put off


def minutes_item(it):
    """One matter of the minutes, in the record's own shape."""
    return {"matter": str(it.get("matter") or ""),
            "motion": str(it.get("motion") or ""),
            "verdict": str(it.get("verdict") or ""),
            "by_lord": bool(it.get("by_lord")),
            # 'lord': an even table he decided by his casting vote (12-02)
            # ('chair': the chancellor's, the lord away - council_absent
            # records it as {"by": "chair", ...})
            "casting": str((it.get("casting") or {}).get("by") or ""
                           if isinstance(it.get("casting"), dict)
                           else (it.get("casting") or "")),
            # weighed without him: the table's advice, waiting on his seal
            "advised": bool(it.get("advised")),
            "for": [str(n) for n in it.get("for") or [] if n],
            "against": [str(n) for n in it.get("against") or [] if n],
            "abstained": [str(n) for n in it.get("abstained") or [] if n]}


def minutes_record(conn, room, chair, sat, items, when=None):
    """The mechanical minutes of a sitting: names, not ids. `when` the
    sitting's own date (a span closes yesterday's sitting today); None: today."""
    try:
        from db import finance_model as fm, life_facts
        d = when if when is not None else life_facts.game_date_of(conn)
    except Exception:
        d, fm = None, None
    return {"title": str(room or ""),
            "day": int(d.day) if d else 0,
            "month": fm.MONTH_NAMES[d.month - 1] if d else "",
            "year": int(d.year) if d else 0,
            "chair": str(chair or ""),
            "sat": [str(n) for n in sat or () if n],
            "items": [minutes_item(it) for it in items or () if isinstance(it, dict)],
            "text": ""}


def minutes_from_facts(conn, facts, advised=True, when=None):
    """The mechanical minutes from a chair's letter facts
    (council_absent.letter_facts) - the same items the letter's form holds.
    `advised` False where a regent sealed and enacted them (not advice
    waiting on the lord); `when` the sitting's own date."""
    f = facts or {}
    return minutes_record(conn, f.get("room") or "",
                          (f.get("chair") or {}).get("name") or "",
                          [x.get("name") for x in f.get("seated") or ()],
                          [dict(it, advised=bool(advised)) for it in f.get("items") or ()],
                          when=when)


def _edit_minutes(conn, ev_id, fn):
    """Read the sitting's detail, change its minutes by `fn(resolution)`,
    write it back. An auto-committed write of its own: never inside a
    transaction that may roll back (a rolled-back big string wedges the row).
    Never raises; True when written."""
    if not ev_id:
        return False
    try:
        r = conn.execute("MATCH (e:EventNode {id: $id}) RETURN e.detail",
                         {"id": ev_id})
        if not r.has_next():
            return False
        det = json.loads(r.get_next()[0] or "{}")
        if not isinstance(det, dict):
            return False
        res = det.get("resolution")
        if not isinstance(res, dict):
            res = det["resolution"] = {}
        if fn(res) is False:
            return False
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                     {"id": ev_id, "d": json.dumps(det)})
        return True
    except Exception as exc:
        print(f"[council] the minutes of {ev_id} were not written: {exc}")
        return False


def write_minutes(conn, ev_id, rec):
    """Set the sitting's minutes record (its text, if one already landed,
    is kept)."""
    def fn(res):
        old = res.get("minutes") if isinstance(res.get("minutes"), dict) else {}
        res["minutes"] = dict(rec, text=str(old.get("text") or rec.get("text") or ""))
    return _edit_minutes(conn, ev_id, fn)


def lay_minutes_text(conn, ev_id, text):
    """The clerk's (or the chair's) words onto the sitting's minutes."""
    t = str(text or "").strip()[:MINUTES_TEXT_MAX]
    if not t:
        return False

    def fn(res):
        m = res.get("minutes")
        if not isinstance(m, dict):     # landed before its record: write_minutes keeps it
            m = res["minutes"] = {}
        m["text"] = t
    ok = _edit_minutes(conn, ev_id, fn)
    if ok:
        print(f"[council] the clerk's minutes are on {ev_id}")
    return ok


def minutes_payload(rec, words):
    """The clerk's user message: the record and the sitting's words."""
    out = []
    for w in (words or [])[-MINUTES_WORDS_MAX:]:
        t = str((w or {}).get("text") or "").strip()
        if t:
            out.append({"speaker": str(w.get("speaker") or ""),
                        "text": t[:MINUTES_LINE_MAX]})
    return {"room": rec.get("title") or "",
            "day": (f"{rec['day']} {rec['month']} {rec['year']}"
                    if rec.get("day") else ""),
            "chair": rec.get("chair") or "",
            "sat": list(rec.get("sat") or ()),
            "items": [{"matter": it.get("matter") or "",
                       "moved": it.get("motion") or "",
                       "verdict": (it.get("verdict") or "")
                       + (" by the lord's own word" if it.get("by_lord") else "")
                       + (" on the lord's casting vote, the table even"
                          if it.get("casting") == "lord" else
                          " on the chair's casting vote, the table even"
                          if it.get("casting") == "chair" else "")
                       + (", as the table's advice to the lord" if it.get("advised")
                          else ""),
                       "for": it.get("for") or [],
                       "against": it.get("against") or [],
                       "abstained": it.get("abstained") or []}
                      for it in rec.get("items") or ()],
            "words": out}


def _ask_minutes(client, payload):
    try:
        resp = client.chat.completions.create(
            model="default", max_tokens=700, temperature=0.5, timeout=60.0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": COUNCIL_MINUTES_SYS},
                      {"role": "user", "content": json.dumps(payload)}],
            extra_body={"thinking_budget_tokens": 0})
        from llm_util import extract_json_block
        data = json.loads(extract_json_block(
            resp.choices[0].message.content or "{}") or "{}")
        from db import when
        text = when.strip_copied_stamp(str((data or {}).get("minutes") or "")).strip()
        return text[:MINUTES_TEXT_MAX] or None
    except Exception as exc:
        print(f"[council] the clerk's minutes were not written: {exc}")
        return None


def queue_minutes(conn, ev_id, payload, client=None):
    """Ask the model for the clerk's minutes of sitting `ev_id` on the
    ambient slot (never on the request thread). Never raises; True when a
    job was queued. No model: the mechanical minutes stand."""
    try:
        import os
        if not ev_id or os.environ.get("SOVEREIGN_NO_LLM") == "1":
            return False
        if client is None:
            import mainref
            m = mainref.live_main()
            client = getattr(m, "ai_client", None) if m else None
        if client is None:
            return False
        import tick_engine

        def job(_evs):
            text = _ask_minutes(client, payload)
            with _LOCK:
                _pending_min.append((ev_id, text))

        ok = bool(tick_engine.queue_background(job))
        if not ok:
            with _LOCK:
                _retry_min.append((ev_id, payload))
        return ok
    except Exception as exc:
        print(f"[council] the clerk's minutes were not queued: {exc}")
        return False


def _drain_minutes(conn):
    with _LOCK:
        batch, _pending_min[:] = list(_pending_min), []
        again, _retry_min[:] = list(_retry_min), []
    for ev_id, payload in again:
        queue_minutes(conn, ev_id, payload)
    for ev_id, text in batch:
        if text:
            lay_minutes_text(conn, ev_id, text)


def last_minutes(conn, fort_id, skip_ev=""):
    """The minutes of the last sitting of this fort's council that has them,
    or None: {ev_id, title, day, month, year, chair, sat, items, text}.
    `skip_ev` (the live sitting) is never it. No fort known: any fort's."""
    try:
        res = conn.execute(
            "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
            + ("AND e.fort_id = $f " if fort_id else "")
            + "AND e.state = 'resolved' "
            "RETURN e.id, e.detail ORDER BY e.abs_minute DESC, e.id DESC LIMIT 40",
            {"f": fort_id} if fort_id else {})
        rows = []
        while res.has_next():
            rows.append(res.get_next())
    except Exception as exc:
        print(f"[council] the minutes were not read: {exc}")
        return None
    best, best_at = None, None
    for eid, detail in rows:
        if eid == skip_ev:
            continue
        try:
            det = json.loads(detail or "{}")
        except (TypeError, ValueError):
            continue
        res_d = det.get("resolution") if isinstance(det, dict) else None
        m = res_d.get("minutes") if isinstance(res_d, dict) else None
        if not isinstance(m, dict):
            continue
        # the minute it ROSE: an early-opened or late-called sitting rises out
        # of its scheduled order
        at = det.get("closed_abs", res_d.get("closed_abs"))
        try:
            at = int(at) if at is not None else -1
        except (TypeError, ValueError):
            at = -1
        if best is None or at > best_at:
            best, best_at = dict(m, ev_id=eid), at
    return best
