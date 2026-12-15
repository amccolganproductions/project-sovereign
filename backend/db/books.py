"""A COPIED BOOK CAN BE READ (Q3, 11-14).

The Scribe's eight titles (`commissions.BOOK_KINDS`) were only objects: carried, given, sold. This
module makes them readable and keeps the whole rule in one place:

  * every title has a SUBJECT -> one of the five skills (`SUBJECTS`, keyed by book key; commissions.py
    is another builder's and carries no subject) and a number of SITTINGS by its length;
  * `readable_books(conn, pid)` lists the books a reader may sit down to now;
  * `read_sitting(conn, pid, item_id)` spends one sitting's hours on the world clock, records the
    progress, and on the LAST sitting gives the lesson: one step in the mapped skill, ONCE per title per
    reader for ever;
  * the Span "study" pursuit reads an unread book in place of its generic lesson (`span_study`),
    through the SAME latch (`_complete`), so no title ever teaches one reader twice.

THE LATCH (per reader, per TITLE - never per copy): `GameState.span_state["books_read"]` =
{cid: {book_key: day_ordinal}} and `["books_progress"]` = {cid: {book_key: sittings_done}}. No new
column, no DDL (the span store is the existing per-game JSON; Kuzu law 4/10). Selling the book and
buying another copy, or a second copy bought at once, therefore teaches nothing more. The item blob is
stamped as well (`read_by`, `progress`) for the player's eye, never as the authority.

THE SPAN CAVEAT: a Span step loads its own copy of that JSON and saves it after the beats resolve, so
a write made by the study beat itself would be overwritten. The beat therefore ALSO stages its reads on
the open span (`span["books_read"]` / `span["books_progress"]`), which that save keeps, and every read of
the latch here unions the top level with the open span's staging. `absorb_span(st, span)` folds a
closing span's staging into the top level; span_engine._finish should call it (one line, not mine).

THE ANSWER to the player is a FEELING BAND phrase from the skills display path (`skills.skill_word`),
never a number.
"""
import json
import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import commissions as cm
from db import skills

# --- The mapping: book key -> (skill, what the book is about) --------------------------------------
# Proposed from each title's gloss (commissions.BOOK_KINDS); the orchestrator confirms it.
SUBJECTS = {
    "book_grammar":   ("learning",    "Latin letters"),                    # the schoolroom Ars Minor
    "book_herbal":    ("learning",    "physick and simples"),              # Dioscorides
    "book_boethius":  ("diplomacy",   "counsel and composure under fortune"),
    "book_laws":      ("stewardship", "the dooms and customs of the shire"),
    "book_bestiary":  ("martial",     "beasts, and the chase"),
    "book_chronicle": ("intrigue",    "how kings rose and fell"),
    "book_psalter":   ("learning",    "the Psalms in Latin"),
    "book_gospels":   ("diplomacy",   "the Gospels, and the speaking of them"),
}

SITTING_MINUTES = 120           # a sitting is two hours at the desk
PENCE_PER_SITTING = 48          # a title takes one sitting per 4s of its price...
SITTINGS_MIN, SITTINGS_MAX = 2, 7   # ...never fewer than two nor more than seven


def sittings_for(book_key):
    """How many sittings a title takes: by its length (its price), 2..7."""
    price = int(cm.BOOK_KINDS[book_key]["price"])
    return max(SITTINGS_MIN, min(SITTINGS_MAX, price // PENCE_PER_SITTING))


def skill_of_book(book_key):
    return SUBJECTS[book_key][0]


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _blob(raw):
    try:
        b = json.loads(raw) if raw else {}
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


# ---------------------------------------------------------------------------
# The latch: books read and progress, per reader per title
# ---------------------------------------------------------------------------

def _state(conn):
    from db import span_engine
    return span_engine.load(conn)


def _merged(st):
    """({cid: {key: day}}, {cid: {key: n}}): the top level unioned with the open span's staging
    (the Span caveat in the module docstring). Progress takes the larger number."""
    read, prog = {}, {}
    sources = [st]
    op = st.get("open_span")
    if isinstance(op, dict):
        sources.append(op)
    for src in sources:
        for cid, keys in (src.get("books_read") or {}).items():
            if isinstance(keys, dict):
                for k, d in keys.items():
                    read.setdefault(cid, {}).setdefault(k, d)
        for cid, keys in (src.get("books_progress") or {}).items():
            if isinstance(keys, dict):
                for k, n in keys.items():
                    try:
                        n = int(n)
                    except (TypeError, ValueError):
                        continue
                    if n > prog.get(cid, {}).get(k, 0):
                        prog.setdefault(cid, {})[k] = n
    return read, prog


def books_read_of(conn, cid):
    """{book_key: day_ordinal} the reader has read through, for ever."""
    return dict(_merged(_state(conn))[0].get(cid) or {})


def progress_of(conn, cid):
    """{book_key: sittings_done} for the reader (finished titles show their full count)."""
    read, prog = _merged(_state(conn))
    out = dict(prog.get(cid) or {})
    for k in (read.get(cid) or {}):
        out[k] = max(out.get(k, 0), sittings_for(k) if k in cm.BOOK_KINDS else 0)
    return out


def _write(st, cid, book_key, *, progress=None, read_day=None):
    """Mutate `st` (the top level) and the open span's staging alike."""
    targets = [st]
    op = st.get("open_span")
    if isinstance(op, dict):
        targets.append(op)
    for t in targets:
        if progress is not None:
            pb = t.setdefault("books_progress", {}).setdefault(cid, {})
            pb[book_key] = max(int(pb.get(book_key, 0) or 0), int(progress))
        if read_day is not None:
            t.setdefault("books_read", {}).setdefault(cid, {}).setdefault(book_key, int(read_day))


def absorb_span(st, span):
    """Fold a span's staged reads into `st`'s top level (span_engine._finish, before the span is
    archived: the staging does not survive into the history summary)."""
    if not isinstance(st, dict) or not isinstance(span, dict):
        return
    for cid, keys in (span.get("books_read") or {}).items():
        for k, d in (keys or {}).items():
            _write(st, cid, k, read_day=d)
    for cid, keys in (span.get("books_progress") or {}).items():
        for k, n in (keys or {}).items():
            _write(st, cid, k, progress=n)


def _save(conn, st):
    from db import span_engine
    span_engine.save(conn, st)


def _day_ord(conn):
    row = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0][0] if row else None
    if d is not None and hasattr(d, "date"):
        d = d.date()
    return d.toordinal() if d is not None else 0


def _note_herbal_study(conn, pid, book_key):
    if book_key != "book_herbal":
        return
    try:
        from db import witch_social as _ws
        _r = _rows(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
        _d = (_r[0][0].date() if hasattr(_r[0][0], "date") else _r[0][0]) if (_r and _r[0][0] is not None) else None
        _ws.record_herbal_study(conn, pid, (_d.toordinal() * 1440 + int(_r[0][1] or 0)) if _d else 0)
    except Exception as exc:
        print(f"[books] herbal study hook skipped: {exc}")


# ---------------------------------------------------------------------------
# Which books a reader may sit down to
# ---------------------------------------------------------------------------

def _book_items(conn, owner):
    """[(item_id, name, blob)] of the book ItemNodes a character owns, by id."""
    out = []
    for iid, name, raw in _rows(
            conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                  "WHERE i.blob <> '' RETURN i.id, i.name, i.blob ORDER BY i.id", {"c": owner}):
        b = _blob(raw)
        if b.get("kind") == "book" and b.get("book_key") in cm.BOOK_KINDS:
            out.append((iid, name, b))
    return out


def _castle_of(conn, pid):
    try:
        from db import span_engine
        return span_engine._fort_here(conn, pid)
    except Exception:
        return None


def _held_for(conn, pid):
    """[(item_id, name, blob)] of books a household soul HOLDS FOR the reader AT THE CASTLE he stands
    in now: owned by someone else, stamped `held_for: <pid>` on the blob, the holder located in that
    castle (span_pursuits._fort_souls). Nothing in the game stores a book in a room: a book is
    "with him" when he owns it, and "held at his castle" only in this one sense (Q1's servant who
    brings an order home and keeps it for the lord stamps `held_for`)."""
    fort = _castle_of(conn, pid)
    if not fort:
        return []
    try:
        from db import span_pursuits
        souls = [c for c in span_pursuits._fort_souls(conn, fort) if c != pid]
    except Exception:
        return []
    out = []
    for holder in souls:
        for iid, name, b in _book_items(conn, holder):
            if b.get("held_for") == pid:
                out.append((iid, name, b))
    return out


def _travelling(conn, cid):
    try:
        from db import post_engine
        return cid in post_engine._travelling(conn)
    except Exception:
        return False


def _span_open(conn):
    try:
        from db import span_engine
        return span_engine.is_open(conn)
    except Exception:
        return False


def readable_books(conn, pid):
    """The books `pid` may read right now, each with its progress:
    [{item_id, book_key, name, skill, subject, sittings, done, state: unread|started|read,
      can_read, reason}]. Owned by him and with him (OWNS_ITEM), or held for him at the castle he is
    in (`_held_for`). A title he has read through stays listed (`state: read`, `can_read: False`)
    so the player sees why a second copy teaches nothing."""
    read, prog = _merged(_state(conn))
    myread, myprog = read.get(pid) or {}, prog.get(pid) or {}
    away = _travelling(conn, pid)
    out = []
    for iid, name, b in _book_items(conn, pid) + _held_for(conn, pid):
        key = b["book_key"]
        total = sittings_for(key)
        done = total if key in myread else min(total, int(myprog.get(key, 0)))
        state = "read" if key in myread else ("started" if done else "unread")
        reason = ""
        if state == "read":
            reason = "You have read this through; it has nothing more to teach you."
        elif away:
            reason = "You cannot sit to a book on the road."
        out.append({"item_id": iid, "book_key": key, "name": name,
                    "skill": skill_of_book(key), "subject": SUBJECTS[key][1],
                    "sittings": total, "done": done, "state": state,
                    "can_read": not reason, "reason": reason})
    return out


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _stamp_item(conn, item_id, pid, done, finished):
    row = _rows(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": item_id})
    if not row:
        return
    b = _blob(row[0][0])
    b.setdefault("progress", {})[pid] = int(done)
    if finished:
        by = b.setdefault("read_by", [])
        if pid not in by:
            by.append(pid)
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": item_id, "b": json.dumps(b)})


def _lesson(conn, pid, book_key, *, span=None):
    """The step in the mapped skill, and the feeling it leaves. Never a number."""
    skill = skill_of_book(book_key)
    before = skills.skill_of(conn, pid, skill)
    if span is not None:
        from db import span_pursuits as _sp
        _sp._bump_char_skill_once(
            conn, span, pid, skill, delta=1, once_per_span=True, why=f"book:{book_key}"
        )
        after = skills.skill_of(conn, pid, skill)
    else:
        after = skills.add_skill(conn, pid, skill, 1, why=f"book:{book_key}")
    word = skills.skill_word(skill, after)
    rose = skills.band_slug(after) != skills.band_slug(before)
    return {"skill": skill, "word": word, "slug": skills.band_slug(after), "rose": bool(rose),
            "line": (f"The last page turns, and something settles in you: you are now {word}."
                     if rose else
                     f"The last page turns. It leaves its mark on you, though you are still {word}.")}


def _complete(conn, st, pid, book_key, item_id, done_sittings, *, stamp=True, span=None):
    """THE ONE LATCH. Records `done_sittings` for (pid, book_key); when that reaches the title's
    length and the reader has not read it before, marks it read and gives the lesson ONCE. Returns
    the lesson dict or None. `st` is the loaded span_state (mutated; the caller saves it)."""
    total = sittings_for(book_key)
    read, _prog = _merged(st)
    already = book_key in (read.get(pid) or {})
    finished = int(done_sittings) >= total
    lesson = None
    _write(st, pid, book_key, progress=min(total, int(done_sittings)))
    if finished and not already:
        _write(st, pid, book_key, read_day=_day_ord(conn))
        lesson = _lesson(conn, pid, book_key, span=span)
    if stamp and item_id:
        _stamp_item(conn, item_id, pid, min(total, int(done_sittings)), finished)
    return lesson


def _find(conn, pid, item_id):
    for b in readable_books(conn, pid):
        if b["item_id"] == item_id:
            return b
    return None


def read_sitting(conn, pid, item_id, *, advance=True):
    """One sitting at a book `pid` may read. Spends SITTING_MINUTES on the world clock (the same
    `world_clock.advance` the bath uses), records the progress, and on the last sitting gives the
    lesson once. Costs no coin. Takes any reader id (a book given away can be read by its new
    owner); only the lord is wired to the endpoint now.
    Returns {ok, reason?, item_id, name, sitting, sittings, finished, minutes, clock?, lesson?, line}."""
    b = _find(conn, pid, item_id)
    if not b:
        return {"ok": False, "reason": "You have no such book with you."}
    if not b["can_read"]:
        return {"ok": False, "reason": b["reason"], "state": b["state"]}
    if _span_open(conn):
        return {"ok": False, "reason": "You are away in the days of a Span; the books wait."}
    clock = None
    if advance:
        import world_clock
        clock = world_clock.advance(conn, SITTING_MINUTES, reason="reading", dispatch_idle=False,
                                    lanes_timeout_s=world_clock.PUMP_WAIT["talk"])
    st = _state(conn)
    done = b["done"] + 1
    lesson = _complete(conn, st, pid, b["book_key"], b["item_id"], done)
    _save(conn, st)
    _note_herbal_study(conn, pid, b["book_key"])
    total = b["sittings"]
    finished = done >= total
    if lesson:
        line = lesson["line"]
    elif finished:
        line = "You read the last of it again, and find nothing new."
    else:
        line = f"You sit to the {b['name']} for a space; {total - done} more sitting" \
               f"{'s' if total - done != 1 else ''} to finish it."
    out = {"ok": True, "item_id": b["item_id"], "book_key": b["book_key"], "name": b["name"],
           "skill": b["skill"], "sitting": done, "sittings": total, "finished": finished,
           "minutes": SITTING_MINUTES if advance else 0, "lesson": lesson, "line": line}
    if clock is not None:
        out["clock"] = clock
    return out


# ---------------------------------------------------------------------------
# The Span "study" pursuit
# ---------------------------------------------------------------------------

def span_study(conn, span, pid, days):
    """A study beat that succeeded reads an unread book for the span, in place of the generic
    lesson. One book per span (`span["book_read_key"]`), a started title first, else the shortest, by
    id. The span gives it `days` sittings (a sitting a day), so a span of seven days finishes any
    title. Returns {book_key, name, skill, finished, lesson?} when a book was read (the caller drops
    the generic lesson across the whole span once `finished` and a lesson was given); None when the
    lord has no unread book, the span has already read one or given its generic study lesson, or
    anything goes wrong (the generic lesson stands)."""
    try:
        if (
            span.get("book_read_key")
            or span.get("book_lesson_given")
            or span.get("study_lesson_given")
            or not pid
        ):
            return None
        sittings = max(1, int(days or 1))
        gained = span.get("skill_gains") or {}
        st = _state(conn)
        cands = [
            b for b in readable_books(conn, pid)
            if b["state"] != "read"
            and not (b["done"] + sittings >= b["sittings"]
                     and gained.get(f"{pid}|{b['skill']}"))
        ]
        if not cands:
            return None
        cands.sort(key=lambda b: (-b["done"], b["sittings"], b["item_id"]))
        b = cands[0]
        done = min(b["sittings"], b["done"] + sittings)
        # the open span in `st` is the saved copy; the LIVE span is `span` - stage on both
        lesson = _complete(conn, st, pid, b["book_key"], b["item_id"], done, span=span)
        _write_span(span, pid, b["book_key"], done, finished=done >= b["sittings"],
                    day=_day_ord(conn))
        _save(conn, st)
        _note_herbal_study(conn, pid, b["book_key"])
        span["book_read_key"] = b["book_key"]
        if lesson:
            span["book_lesson_given"] = True
        return {"book_key": b["book_key"], "name": b["name"], "skill": b["skill"],
                "finished": done >= b["sittings"], "lesson": lesson}
    except Exception as exc:
        print(f"[books] span_study({pid}) skipped: {exc}")
        return None


def _write_span(span, cid, book_key, done, *, finished, day):
    pb = span.setdefault("books_progress", {}).setdefault(cid, {})
    pb[book_key] = max(int(pb.get(book_key, 0) or 0), int(done))
    if finished:
        span.setdefault("books_read", {}).setdefault(cid, {}).setdefault(book_key, int(day))
