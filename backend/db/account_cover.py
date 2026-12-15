"""The steward's covering note on the month's account (user, 2026-10-19:
letters must read as letters - a date, a greeting, the body, a sign-off).

The account itself is a FORM: the ledger lines, the month, the house - fixed
words and the code's own figures, drawn by the client as a document
(letter blob `form`). It is not anyone's voice. Above it, the steward writes
his lord a few lines in his own hand - greeting, note, closing - and those
are MODEL-WRITTEN or there are none (no canned voice). Same lane as
db/instrument_cover.py: `queue` after the letter is minted asks the model on
the ambient slot; `drain` (called from instrument_cover.drain, which the post
engine's passes already call) lays the note on the letter while it is still
unread. A busy slot, a failure, or a letter already read: the account
arrives as the bare form, which is a whole letter on its own - until
retry_pending (each idle pulse) finds the slot free and the model up, and asks
again (PLAN_I R2: a cold llama after a portrait forge; a lord of two titles,
whose second letter found the one slot taken by the first).
"""
import json
import threading
import time

_LOCK = threading.Lock()
_pending = []          # [(letter_id, sender_name, parts|None)]
_inflight = set()      # letter ids asked and not yet drained: never asked twice at once
_tries = {}            # letter id -> asks made (a reply that came back empty counts)

NOTE_MAX = 900
MAX_TRIES = 3          # a letter the model failed this often keeps its bare form
RETRY_EVERY_S = 15.0   # retry_pending looks at most this often (it scans the letters)
_retry = {"next": 0.0, "dirty": True}   # dirty: a bare-form letter may still want its note
                                          # (True at boot for a saved game; set by every
                                          # ask that could not be made or came back empty)


def form_of(title_label, house, lines, d, month_names):
    """The account as a form: {kind, title, house, day, month, lines:
    [{label, amount, dir}]}; amounts are pennies (the code's own)."""
    out = []
    for l in lines:
        amt = int(l.get("amount") or 0)
        out.append({"label": str(l.get("label") or ""),
                    "amount": abs(amt),
                    "dir": "in" if amt > 0 else ("out" if amt < 0 else "")})
    return {"kind": "account", "title": title_label, "house": house,
            "day": int(d.day), "month": month_names[d.month - 1],
            "year": int(d.year), "lines": out}


def _facts(form):
    from db import finance_model as fm
    rows = []
    net = 0
    for l in form.get("lines") or []:
        if l.get("dir") == "in":
            rows.append(f"{l['label']}: {fm.fmt_lsd(l['amount'])} received")
            net += int(l["amount"])
        elif l.get("dir") == "out":
            rows.append(f"{l['label']}: {fm.fmt_lsd(l['amount'])} paid out")
            net -= int(l["amount"])
        else:
            rows.append(str(l.get("label") or ""))
    return rows, net


def _snapshot(conn, steward_cid, pid, form):
    from db import officer_missions, word
    r = conn.execute("MATCH (c:Character {id: $id}) RETURN c.name, "
                     "c.personality_description", {"id": steward_cid})
    row = r.get_next() if r.has_next() else None
    rows, net = _facts(form)
    from db import finance_model as fm
    try:
        styled = word._styled_lord(conn, steward_cid, pid)
    except Exception:
        styled = "my lord"
    try:
        score = officer_missions.rel(conn, steward_cid, pid, "opinion")
    except Exception:
        score = 0
    thread = ""
    try:
        from db import post_engine as _pe_t
        thread = _pe_t.letter_thread_block(conn, steward_cid, pid, steward_cid)
    except Exception as exc:
        print(f"[account] letter thread skipped: {exc}")
    return {
        **({"letters_between_you": thread} if thread else {}),
        "name": (row[0] if row else "") or "",
        "nature": ((row[1] if row else "") or "")[:300],
        "lord": styled,
        "house": form.get("house") or "",
        "month": f"{form.get('month')} {form.get('year')}",
        "ledger": rows,
        "net": (f"{fm.fmt_lsd(abs(net))} "
                f"{'more came in than went out' if net >= 0 else 'more went out than came in'}"),
        "regard": int(score or 0),
    }


_SYS = None

# The steward's monthly-account letter, system message. Slots: {letter_parts_rule}
# (db.letter_form.LETTER_PARTS_RULE) and {gist_field_text} (GIST_FIELD_TEXT).
ACCOUNT_COVER_SYS = (
    "You are the steward of a lord's household in the year 1066, "
    "writing to your lord above the month's account of his house. The "
    "user message is JSON: your name and nature, how you style your "
    "lord, the house, the month, the account's lines and what they "
    "come to, and how you stand with him (-100..100). When it carries "
    "\"letters_between_you\", those are the letters already passed "
    "between you and your lord: remember them, and do not repeat "
    "them.\n"
    "The account itself is set down beneath your note in the clerk's "
    "fixed form and is final. Do not repeat it line by line and add "
    "no figure, no cause and no event that it does not hold. Say in "
    "your own manner what the month means for the house, what you "
    "would have him mark, and whatever your nature and your standing "
    "with him lead you to add.\n"
    "First person, period voice, plain words a letter of 1066 could "
    "hold. The body between 30 and 90 words.\n"
    "{letter_parts_rule}\n"
    'Reply STRICT JSON: {"greeting": "<the opening line>", "body": '
    '"<your note>", "closing": "<the last words before your name>", '
    '"gist": "<{gist_field_text}>"}')


def _system():
    """Static on purpose (KV cache); every variable rides the user message.
    No example lines (AGENTS.md)."""
    global _SYS
    if _SYS is None:
        from db.letter_form import LETTER_PARTS_RULE, GIST_FIELD_TEXT
        from prompt_fill import fill
        _SYS = fill(ACCOUNT_COVER_SYS, letter_parts_rule=LETTER_PARTS_RULE,
                    gist_field_text=GIST_FIELD_TEXT)
    return _SYS


def _ask(client, snap):
    try:
        resp = client.chat.completions.create(
            model="default", max_tokens=600, temperature=0.8, timeout=40.0,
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
        return {"greeting": g, "body": body[:NOTE_MAX], "closing": c,
                "gist": letter_form.clean_gist(data.get("gist"))}
    except Exception as exc:
        print(f"[account] the steward's note was not written: {exc}")
        return None


def _model_answers(m):
    """The model is up NOW (main._llama_answers, one cheap knock): a call made
    while it is still loading fails and would burn the letter's try."""
    knock = getattr(m, "_llama_answers", None)
    if not callable(knock):
        return True
    try:
        return bool(knock())
    except Exception:
        return False


def queue(conn, lid, steward_cid, pid, form):
    """Ask for the steward's note on the account letter `lid`. Never
    raises; True when a job was queued."""
    try:
        if not (lid and steward_cid and pid) or steward_cid == pid:
            return False
        with _LOCK:
            if lid in _inflight or _tries.get(lid, 0) >= MAX_TRIES:
                return False                   # asked already (its answer is not drained yet)
        r = conn.execute("MATCH (c:Character {id: $id}) "
                         "RETURN 'Player' IN c.roles", {"id": pid})
        if not (r.has_next() and r.get_next()[0]):
            return False                       # an NPC ruler's account: no note
        from db import post_engine as _pe_nl
        if _pe_nl.no_llm():
            return False                       # the probe mode: the bare form
        import mainref
        m = mainref.live_main()
        client = getattr(m, "ai_client", None) if m else None
        if client is None:
            return False                       # no model: the bare form
        snap = _snapshot(conn, steward_cid, pid, form)
        if not snap["name"]:
            return False
        import tick_engine

        def job(_evs):
            # The knock runs HERE, off the pulse and the month pass (Carbon review: inline it held
            # a pulse and the day-pass guard up to 1 s while the model loaded). A try is counted
            # only when the model was really asked.
            parts, asked = None, False
            try:
                if _model_answers(m):
                    asked = True
                    parts = _ask(client, snap)
            finally:
                with _LOCK:
                    if asked:
                        _tries[lid] = _tries.get(lid, 0) + 1
                    if not parts:
                        _retry["dirty"] = True
                    _pending.append((lid, snap["name"], parts))

        with _LOCK:
            if lid in _inflight or _tries.get(lid, 0) >= MAX_TRIES:
                return False                   # another caller took it while we read the snapshot
            _inflight.add(lid)                 # before the start: the job may finish first
        started = bool(tick_engine.queue_background(job))
        if not started:
            with _LOCK:
                _inflight.discard(lid)         # the slot was busy: not asked
                _retry["dirty"] = True
        return started
    except Exception as exc:
        print(f"[account] note not queued: {exc}")
        return False


def drain(conn):
    """Lay any landed notes on their (still unread) account letters."""
    with _LOCK:
        batch, _pending[:] = list(_pending), []
    if not batch:
        return
    try:
        _drain_batch(conn, batch)
    finally:
        with _LOCK:
            for lid, _name, _parts in batch:
                _inflight.discard(lid)


def _drain_batch(conn, batch):
    from db import post_engine as pe
    from db import letter_form
    for lid, _name, parts in batch:
        if not parts:
            continue
        try:
            letter = pe.load_letter(conn, lid)
            if not letter or letter.get("state") in pe.TERMINAL_STATES \
                    or letter.get("state") == "read":
                continue
            letter["body"] = parts["body"]
            if parts.get("gist"):
                letter["gist"] = parts["gist"]
            letter.pop("body_is_form", None)
            letter_form.apply_parts(letter, parts.get("greeting") or "",
                                    parts.get("closing") or "")
            pe.save_letter(conn, letter)
            print(f"[account] the steward's note is on letter {lid}")
        except Exception as exc:
            print(f"[account] note not written: {exc}")


def retry_pending(conn):
    """Each idle pulse (main, beside herald.retry_pending): the oldest account letter of the
    lord's that still carries its bare form, unread, asked for again once the ambient slot is
    free and the model answers. Cheap: at most every RETRY_EVERY_S, and only with the slot free.
    -> True when a job was queued."""
    now = time.monotonic()
    if now < _retry["next"] or not _retry["dirty"]:
        return False                           # nothing left wanting a note: no scan at all
    _retry["next"] = now + RETRY_EVERY_S
    import tick_engine
    if tick_engine._ambient_busy:
        return False
    from db import post_engine as pe
    if pe.no_llm():
        return False
    import mainref
    m = mainref.live_main()
    if m is None or getattr(m, "ai_client", None) is None:
        return False
    r = conn.execute("MATCH (p:Character) WHERE 'Player' IN p.roles "
                     "RETURN p.id ORDER BY p.id LIMIT 1")
    pid = r.get_next()[0] if r.has_next() else None
    if not pid:
        return False
    best = None
    with _LOCK:
        skip = set(_inflight) | {k for k, n in _tries.items() if n >= MAX_TRIES}
    for l in pe.all_letters(conn):
        if (l.get("recipient_cid") == pid and l.get("body_is_form")
                and (l.get("form") or {}).get("kind") == "account"
                and l.get("origin") == "instrument" and l.get("intent") == "news"
                and l.get("sender_cid") and l.get("sender_cid") != pid
                and l.get("state") not in pe.TERMINAL_STATES and l["id"] not in skip):
            if best is None or (int(l.get("sent_minute") or 0), l["id"]) < (
                    int(best.get("sent_minute") or 0), best["id"]):
                best = l
    if best is None:
        with _LOCK:
            if not _inflight and not _pending:
                _retry["dirty"] = False        # every note written or given up: stop scanning
        return False
    return queue(conn, best["id"], best["sender_cid"], pid, best["form"])
