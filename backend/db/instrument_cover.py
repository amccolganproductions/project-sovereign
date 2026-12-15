"""The covering line — a few words in the sender's own hand beneath a seal.

Realm statecraft (wave 3, 3.4). An instrument that reaches the lord (peace
terms and their answer, a proposal of marriage and its answer, an alliance, a
call to arms) is NARRATION: what the seal says, in fixed words. Under it the
sender may add a line of his own. That line is MODEL-WRITTEN or there is none
(NO CANNED VOICE): `queue(conn, lid, inst, body)` asks the model on the
ambient slot after the letter is minted; `drain(conn)` (from the post
engine's passes, beside its own reply drain) writes the line beneath the
narration while the letter is still unread. A busy slot, a failed call, a
model that chooses silence, or a letter already read: no line. Nothing is
retried and nothing is kept across a restart — silence is always a valid
covering line.

The terms, the verdict and the outcome are decided by the server before the
model is asked; the model only voices them. It is told what the seal says and
must not add, soften or contradict it.
"""
import json
import threading
import time

COVER_KINDS = ("peace_offer", "peace_reply", "match_offer", "match_reply",
               "alliance_offer", "alliance_reply", "call_to_arms",
               "call_reply", "blackmail_demand", "blackmail_reply",
               # formal instruments whose schedule is the clerk's fixed
               # wording (user, 2026-11-03: the person's own words are the
               # model-written cover above it, never the schedule)
               "geld_writ", "church_fabric", "charter_answer", "loan_demand",
               "muster_summons", "homage", "shire_summons",
               "ransom_demand", "price_demand", "price_reply",
               "war_warning", "war_warning_reply", "war_declaration",
               "rising_warning", "rising_demand", "liege_bankrupt",
               "kings_peace", "kings_peace_reply", "forged_pretext_caught")
BLACKMAIL_KINDS = ("blackmail_demand", "blackmail_reply")
COVER_MAX = 240                 # chars beneath the seal

_LOCK = threading.Lock()
_pending = []                   # [(letter_id, instrument_id, sender_name, result|None, inst, seal, tries)]
_retry = {}                     # letter_id -> (inst, seal, tries, not_before): a failed call is tried again
COVER_RETRIES = 3               # model calls per cover before it is left bare
COVER_RETRY_SECS = 90

_KIND_WORDS = {
    "peace_offer": "terms of peace in the war between your houses",
    "peace_reply": "your answer to the terms of peace {he} sent you",
    "match_offer": "a proposal of marriage between your houses",
    "match_reply": "your answer to the proposal of marriage {he} sent you",
    "alliance_offer": "an offer of alliance between your houses",
    "alliance_reply": "your answer to the alliance {he} offered you",
    "call_to_arms": "a call to arms: you summon {him} to your war as your ally",
    "call_reply": "your answer to {his} call to arms",
    "blackmail_demand": "a demand, set out in plain terms, for a price on your silence",
    "blackmail_reply": "your answer to the demand {he} made of you",
    "geld_writ": "a writ of geld, a sum assessed upon your lord's lands for the crown",
    "church_fabric": "a roll asking a gift for the fabric of the church",
    "charter_answer": "your answer to the lord's request for leave to charter a market",
    "loan_demand": "a demand for the repayment of a loan that is past its day",
    "muster_summons": "a summons to muster: your lord owes you his banners",
    "homage": "the record of homage done to you",
    "shire_summons": "a summons to answer before the shire court",
    "ransom_demand": "terms of ransom for a captive held in your keep",
    "price_demand": "terms set for {his} release from your keeping",
    "price_reply": "your answer to {his} counter-offer for release from your keeping",
    "war_warning": "a formal warning about war preparations against your house",
    "war_warning_reply": "your answer to the warning {he} sent about your war preparations",
    "war_declaration": "a herald's declaration of war upon {his} house",
    "rising_warning": "word of unrest and rival claims gathering against {his} seat",
    "rising_demand": "a formal demand laying claim to {his} title and seat",
    "liege_bankrupt": "word that {his} liege's treasury has fallen into bankruptcy",
    "kings_peace": "a command from the liege ordering warring vassals to lay down arms",
    "kings_peace_reply": "your answer to your liege's command to lay down arms",
    "forged_pretext_caught": "word that an agent of a rival house was caught forging a pretext upon {his} lands",
}

# Blackmail's covering line (C7; letters are always signed) is asked with its own notes: the
# sender's veiled-or-blunt line above the sealed terms, the recipient's line with his answer.
BLACKMAIL_LETTER_NOTE_SENDER = (
    "Write one short covering line, in your own voice and the plain English of 1066, to go above the "
    "terms set out below - as veiled or as blunt as you are. Do not repeat the terms; they follow it.")
BLACKMAIL_LETTER_NOTE_REPLY = (
    "You have chosen to {answer_words}. Write one short line, in your own voice and the plain English "
    "of 1066, to go with that answer. Do not restate the demand.")
_ANSWER_WORDS = {"comply": "pay what is asked", "refuse": "refuse it"}


def _regard_word(score, him="him"):
    s = int(score or 0)
    if s <= -60:
        return f"you loathe {him}"
    if s <= -20:
        return f"you dislike {him}"
    if s < 20:
        return f"you have no strong feeling for {him}"
    if s < 60:
        return f"you think well of {him}"
    return f"you hold {him} dear"


def _pronouns(gender):
    if str(gender or "").lower().startswith("f"):
        return {"he": "she", "him": "her", "his": "her"}
    return {"he": "he", "him": "him", "his": "his"}


def _snapshot(conn, inst, body, pid):
    from db import officer_missions
    sender = inst.get("from_cid") or ""
    row = conn.execute(
        "MATCH (c:Character {id: $id}) RETURN c.name, "
        "c.personality_description, c.roles", {"id": sender})
    r = row.get_next() if row.has_next() else None
    prow = conn.execute("MATCH (c:Character {id: $id}) RETURN c.name, "
                        "c.gender", {"id": pid})
    p = prow.get_next() if prow.has_next() else None
    pro = _pronouns(p[1] if p else "")
    thread = ""
    try:
        from db import post_engine as _pe_t
        thread = _pe_t.letter_thread_block(conn, sender, pid, sender)
    except Exception as exc:
        print(f"[cover] letter thread skipped: {exc}")
    return {
        "thread": thread,
        "name": (r[0] if r else "") or "",
        "personality": ((r[1] if r else "") or "")[:300],
        "station": ", ".join((r[2] if r else None) or [])[:80],
        "lord": (p[0] if p else "") or "the lord",
        "what": _KIND_WORDS.get(inst.get("kind"),
                                "a sealed instrument").format(**pro),
        "iid": inst.get("id") or "",
        "kind": inst.get("kind") or "",
        "seal": (body or "")[:600],
        "regard": _regard_word(officer_missions.rel(conn, sender, pid,
                                                    "opinion"), pro["him"]),
    }


def _gist_text():
    from db.letter_form import GIST_FIELD_TEXT
    return GIST_FIELD_TEXT


# The covering line under a sealed instrument, system message. Slots: {name},
# {station}, {what} (the instrument in words), {lord}, {regard}, {personality},
# {letter_purpose} (db.word.LETTER_PURPOSES['cover']), {gist_field_text}.
INSTRUMENT_COVER_SYS = (
    "You are {name}, {station}, in the year "
    "1066. Your clerk has sealed {what}, addressed to "
    "{lord}; {regard}. Your nature: "
    "{personality}. The sealed text is the "
    "instrument itself and is final: you may not add terms, change them, "
    "soften a refusal or reverse a decision. Beneath the seal you add "
    "{letter_purpose}; one or two sentences, first person, "
    "addressed to him, in plain English a letter of 1066 could hold. "
    "Silence is a fitting answer when you have nothing to add. "
    'Reply STRICT JSON: {"silent": <true or false>, "line": "<your '
    'line, under 40 words>", "gist": "<{gist_field_text}>"}')

# The covering line on a blackmail letter, system message. Slots: {name},
# {station}, {lord}, {regard}, {personality}, {note} (the sender or reply note
# constant above, filled in code), {gist_field_text}.
INSTRUMENT_COVER_BLACKMAIL_SYS = (
    "You are {name}, {station}, in the year 1066, writing to "
    "{lord}; {regard}. Your nature: {personality}. "
    "{note} "
    'Reply STRICT JSON: {"silent": <true or false>, "line": "<your line, under 40 words>", '
    '"gist": "<{gist_field_text}>"}')


def _blackmail_prompts(snap):
    """(system, user) for a blackmail letter's covering line: the persona, Opus's note, the JSON shape."""
    from prompt_fill import fill
    if snap.get("kind") == "blackmail_reply":
        note = BLACKMAIL_LETTER_NOTE_REPLY.format(
            answer_words=snap.get("answer_words") or _ANSWER_WORDS["refuse"])
    else:
        note = BLACKMAIL_LETTER_NOTE_SENDER
    system = fill(INSTRUMENT_COVER_BLACKMAIL_SYS,
                  name=snap['name'], station=snap['station'] or 'a person',
                  lord=snap['lord'], regard=snap['regard'],
                  personality=snap['personality'] or 'not set down',
                  note=note, gist_field_text=_gist_text())
    user = f"The terms sealed with your letter read: \"{snap['seal']}\""
    return system, user


def _ask(client, snap):
    """One short completion: {"line", "gist"} ("line" '' for silence), or
    None on failure."""
    from db.word import LETTER_PURPOSES
    from db.letter_form import GIST_FIELD_TEXT
    from prompt_fill import fill
    system = fill(INSTRUMENT_COVER_SYS,
                  name=snap['name'], station=snap['station'] or 'a ruler',
                  what=snap['what'], lord=snap['lord'], regard=snap['regard'],
                  personality=snap['personality'] or 'not set down',
                  letter_purpose=LETTER_PURPOSES['cover'],
                  gist_field_text=GIST_FIELD_TEXT)
    user = f"The sealed text reads: \"{snap['seal']}\""
    if snap.get("kind") in BLACKMAIL_KINDS:
        system, user = _blackmail_prompts(snap)
    if snap.get("thread"):
        user = snap["thread"] + "\n\n" + user
    try:
        resp = client.chat.completions.create(
            model="default", max_tokens=300, temperature=0.8, timeout=40.0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            # A JSON lane: no reasoning trace (every lane zeroes it).
            extra_body={"thinking_budget_tokens": 0})
        raw = (resp.choices[0].message.content or "").strip()
        start, end = raw.find("{"), raw.rfind("}")
        data = json.loads(raw[start:end + 1]) if start >= 0 else {}
        from db import letter_form as _lf
        gist = _lf.clean_gist(data.get("gist"))
        if data.get("silent"):
            return {"line": "", "gist": gist}
        line = " ".join(str(data.get("line") or "").split())
        from db import when as _when
        line = _when.strip_copied_stamp(line).strip().strip('"').strip()
        return {"line": line[:COVER_MAX] or "", "gist": gist}
    except Exception as exc:
        print(f"[cover] model call failed: {exc}")
        return None


def queue(conn, lid, inst, body, _tries=0):
    """Ask for a covering line for the letter `lid` that carries `inst` to
    the lord. Returns True when a job was queued. Never raises."""
    try:
        if not lid or (inst or {}).get("kind") not in COVER_KINDS:
            return False
        from db import diplomacy
        pid = diplomacy.player_id(conn)
        if not pid or inst.get("to_cid") != pid or inst.get("from_cid") == pid:
            return False
        from db import post_engine as _pe_nl
        if _pe_nl.no_llm():
            return False                       # the probe mode: the bare schedule
        import mainref
        m = mainref.live_main()
        client = getattr(m, "ai_client", None) if m else None
        if client is None:
            return False                       # no model: no line
        if not body and inst.get("kind") in BLACKMAIL_KINDS:
            try:                      # the sealed terms ride in the letter itself
                from db import post_engine as _pe_c
                body = (_pe_c.load_letter(conn, lid) or {}).get("body") or ""
            except Exception:
                body = ""
        snap = _snapshot(conn, inst, body, pid)
        if inst.get("kind") == "blackmail_reply":
            try:
                from db import blackmail as _bm_c
                _ch = (_bm_c.get_demand(conn, inst.get("id")) or {}).get("reply_choice") or ""
                snap["answer_words"] = _ANSWER_WORDS.get(_ch, "")
            except Exception:
                snap["answer_words"] = ""
        if not snap["name"]:
            return False
        import tick_engine

        def job(_evs):
            text = _ask(client, snap)
            with _LOCK:
                _pending.append((lid, snap["iid"], snap["name"], text,
                                 dict(inst), body, _tries))

        return bool(tick_engine.queue_background(job))
    except Exception as exc:
        print(f"[cover] not queued: {exc}")
        return False


def drain(conn):
    """Write any landed covering lines beneath their seals (unread letters
    only; a read letter keeps its silence)."""
    # The steward's note on the month's account rides the same drain
    # (db/account_cover.py).
    try:
        from db import account_cover
        account_cover.drain(conn)
    except Exception as exc:
        print(f"[cover] account notes skipped: {exc}")
    # ...and the chair's note above an absent sitting's minutes
    # (db/council_cover.py).
    try:
        from db import council_cover
        council_cover.drain(conn)
    except Exception as exc:
        print(f"[cover] council notes skipped: {exc}")
    with _LOCK:
        batch, _pending[:] = list(_pending), []
    from db import post_engine as pe
    for lid, iid, name, res, inst, seal, tries in batch:
        if res is None:
            # A failed call is tried again (a few times, a game-quiet minute
            # apart): the covering line is the person's own voice, and there
            # is no canned one to stand in for it. The sealed schedule has
            # already gone out on its own.
            if tries + 1 < COVER_RETRIES:
                _retry[lid] = (inst, seal, tries + 1,
                               time.monotonic() + COVER_RETRY_SECS)
            continue
        text = res.get("line") or ""
        gist = res.get("gist") or ""
        if gist:
            try:
                letter = pe.load_letter(conn, lid)
                if letter and not letter.get("gist"):
                    letter["gist"] = gist
                    pe.save_letter(conn, letter)
            except Exception as exc:
                print(f"[cover] gist not written: {exc}")
        if not text:
            continue
        try:
            # The pending cards (Rulers, Military, the Matters drawer) narrate
            # the instrument itself: the line rides its payload too.
            # A blackmail demand (bm_ id) is no diplomacy instrument: its letter carries the line.
            if iid and not str(iid).startswith("bm_"):
                from db import diplomacy
                diplomacy.set_cover(conn, iid, text)
        except Exception as exc:
            print(f"[cover] payload not written: {exc}")
        try:
            letter = pe.load_letter(conn, lid)
            if not letter or letter.get("state") in pe.TERMINAL_STATES:
                continue
            body = (letter.get("body") or "").rstrip()
            letter["body"] = (f"{body}\n\nBeneath the seal, in {name}'s own "
                              f"hand: \u201c{text}\u201d")
            pe.save_letter(conn, letter)
        except Exception as exc:
            print(f"[cover] not written: {exc}")
    _run_retries(conn)


def _run_retries(conn):
    """Ask again for the covers whose call failed, while their letters are
    still unread."""
    if not _retry:
        return
    from db import post_engine as pe
    now = time.monotonic()
    for lid in list(_retry):
        inst, seal, tries, not_before = _retry[lid]
        if now < not_before:
            continue
        _retry.pop(lid, None)
        letter = pe.load_letter(conn, lid)
        if not letter or letter.get("state") in pe.TERMINAL_STATES \
                or letter.get("state") == "read":
            continue
        queue(conn, lid, inst, seal, _tries=tries)


def mint_sealed(conn, kind, sender, recipient, schedule, intent="news",
                drama_ev="", iid=""):
    """A FORMAL instrument that is not a diplomacy payload (a writ of geld,
    a fabric roll, a charter answer, a loan demand, a homage record, a shire
    summons): the clerk's fixed wording is the SEALED SCHEDULE - narration,
    never anyone's own words - and the sender's own words are the
    model-written cover beneath it (`queue`). It mints at once and complete
    with the schedule alone: under SOVEREIGN_NO_LLM or with no model there is
    simply no cover. Returns the letter id (or None when the post refuses)."""
    from db import post_engine as pe
    lid = pe.create_letter(conn, sender, recipient, schedule, intent=intent,
                           signed=True, origin="instrument", drama_ev=drama_ev)
    if not lid:
        return None
    letter = pe.load_letter(conn, lid)
    if letter is not None:
        letter["narration"] = True
        letter["seal_kind"] = kind
        pe.save_letter(conn, letter)
    queue(conn, lid, {"id": iid, "kind": kind, "from_cid": sender,
                      "to_cid": recipient}, schedule)
    return lid
