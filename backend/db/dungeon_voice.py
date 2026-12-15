"""
dungeon_voice.py - the prisoner's own voice in the dungeon (Realm Statecraft
2.4). The concubine's reaction.

The user's decision (10-14): the reaction to being taken as a concubine is
MODEL-JUDGED - one LLM call in the prisoner's own voice decides content /
resigned / resentful from the rapport the lord built (opinion, attraction and
trust of him, raised by talking on visits to the cells), being married, low
birth (a rise for some), faith and traits; the spoken line is model-written or
SILENT, never canned; the verdict moves regard (dungeon.REACTION_REGARD).
INTIMACY IS NOT DECIDED HERE: the concubine's bed stays behind the existing
consent gate ("It's an offer, both have to say yes" - the user).

Shape (the house pattern of idle_engine._decide_summons_llm and
post_engine._queue_remote_reply):
  * the request thread snapshots everything the prompt needs (it holds the
    conn) and queues ONE job on the background slot (tick_engine
    .queue_background) - the job never touches the DB;
  * its verdict lands in `_pending`; `drain(conn)` (the castle tick) moves
    regard and, when the lord stands in the room with her, lets the line be
    heard (the errand_engine._speak rule: a spoken line reaches the feed only
    when the player is there to hear it);
  * no client, SOVEREIGN_NO_LLM, or a failed call -> the deterministic
    `_fallback` verdict and SILENCE (never a stand-in line).
  * CACHE LAW: the system prompt is byte-static; every per-soul fact rides the
    user message. No example lines anywhere in it (the model parrots them).
"""
import json
import os
import threading

VERDICTS = ("content", "resigned", "resentful")

CONCUBINE_REACT_STATIC = (
    "You are one soul in a grounded medieval life-simulation (1066). You "
    "have been held a prisoner, and the lord who holds you has now taken you "
    "out of the cells into his household as his concubine - a station his "
    "faith's custom allows, set upon you without your asking. The user "
    "message is who you are, what this takes from you or gives you (a "
    "marriage now broken, a home far off, a cell left behind, the birth you "
    "were born to), and how YOU stand toward this lord: your own opinion, "
    "trust, fear and attraction toward him (each -100..100) and how long he "
    "spent talking with you while you were held. Decide IN CHARACTER how you "
    "take it, as a soul of 1066 would: for some it is a rise or a rescue, "
    "for some a dishonour or a theft, for many something between. Only your "
    "heart toward him is decided here; what you will or will not grant him "
    "is yours to decide another day.\n"
    'Reply STRICT JSON: {"reasoning": "<one private sentence, in '
    'character>", "verdict": "<content | resigned | resentful>", '
    '"line": "<what you say to him now, one short line in your own voice, '
    'or null if you keep silent>"}')

_LOCK = threading.Lock()
_pending = []   # [(captor_cid, prisoner_cid, verdict, line|None)]


def _fallback(facts):
    """Rapport = opinion + attraction + trust of the captor. Married ->
    resentful. Low birth leans content (a rise for some)."""
    if facts.get("married"):
        return "resentful"
    rapport = (int(facts.get("opinion") or 0) + int(facts.get("attraction") or 0)
               + int(facts.get("trust") or 0))
    # talking with her in the cells: counted visits, or the minutes the
    # familiarity ledger holds (dungeon.note_talk counts each parley close)
    rapport += 5 * min(max(int(facts.get("talks") or 0),
                           int(facts.get("minutes") or 0) // 30), 6)
    if not facts.get("noble"):
        rapport += 25
    if not facts.get("same_faith", True):
        rapport -= 15
    if rapport >= 40:
        return "content"
    if rapport >= -10:
        return "resigned"
    return "resentful"


def _client():
    if os.environ.get("SOVEREIGN_NO_LLM"):
        return None
    try:
        import tick_engine
        if getattr(tick_engine, "_ai_client", None) is not None:
            return tick_engine._ai_client
    except Exception:
        pass
    try:
        import mainref
        return getattr(mainref.live_main(), "ai_client", None)
    except Exception:
        return None


def _snapshot(conn, captor_cid, prisoner_cid, facts):
    """Everything the prompt needs, read on the request thread."""
    from db import soul, dungeon, familiarity
    row = dungeon._one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, "
                             "c.visible_traits, c.hidden_traits, c.values, "
                             "c.gender, c.roles", {"c": prisoner_cid}) or []
    npc = {"id": prisoner_cid, "name": row[0] if row else "",
           "visible_traits": list((row[1] if row else None) or []),
           "hidden_traits": list((row[2] if row else None) or []),
           "values": list((row[3] if row else None) or [])}
    sheet = {}
    try:
        sheet = soul.prompt_sheet(conn, prisoner_cid) or {}
    except Exception as exc:
        print(f"[dungeon] concubine sheet skipped: {exc}")
    fear = dungeon._score(conn, prisoner_cid, captor_cid, "FEAR_OF")
    try:
        minutes = int(familiarity.minutes_together(conn, prisoner_cid, captor_cid) or 0)
    except Exception:
        minutes = 0
    return {
        "you": npc["name"],
        "your_voice": soul.voice_from_dice(npc, sheet),
        "your_soul": soul.soul_block(sheet, npc) or None,
        "traits": npc["visible_traits"] + npc["hidden_traits"] or None,
        "you_hold_dear": npc["values"] or None,
        "your_faith": facts.get("faith") or None,
        "he_shares_your_faith": bool(facts.get("same_faith", True)),
        "born_noble": bool(facts.get("noble")),
        "your_marriage_now_broken": (facts.get("spouse_name") or "a spouse")
        if facts.get("married") else None,
        "the_lord": dungeon._name(conn, captor_cid),
        "days_you_were_held": int(facts.get("days_held") or 0),
        "minutes_he_spent_talking_with_you": minutes,
        "your_opinion_of_him": int(facts.get("opinion") or 0),
        "your_trust_of_him": int(facts.get("trust") or 0),
        "your_fear_of_him": int(fear or 0),
        "your_attraction_to_him": int(facts.get("attraction") or 0),
    }


def _ask(client, snap):
    """The one call (background slot, no conn). None = failed."""
    try:
        # AGENTS.md LLM law 4: a json_object lane runs with thinking 0 and
        # parses through extract_json_block.
        extra = {"thinking_budget_tokens": 0}
        try:
            import mainref
            slot = getattr(mainref.live_main(), "BACKGROUND_SLOT_ID", None)
            if slot is not None:
                extra["id_slot"] = slot
        except Exception:
            pass
        resp = client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": CONCUBINE_REACT_STATIC},
                      {"role": "user", "content": json.dumps(snap)}],
            response_format={"type": "json_object"},
            temperature=0.8, max_tokens=260, timeout=40.0, extra_body=extra)
        from llm_util import extract_json_block
        raw = (resp.choices[0].message.content or "").strip()
        data = json.loads(extract_json_block(raw) or "{}")
        verdict = str(data.get("verdict") or "").strip().lower()
        if verdict not in VERDICTS:
            return None
        line = data.get("line")
        line = line.strip()[:220] if isinstance(line, str) else ""
        return verdict, (line or None)
    except Exception as exc:
        print(f"[dungeon] concubine reaction call failed: {exc}")
        return None


def concubine_reaction(conn, captor_cid, prisoner_cid, facts):
    """-> {"verdict": content|resigned|resentful|None, "line": None,
    "pending": bool}. With a model: the call is queued and the verdict is
    None now (dungeon applies no regard yet; `drain` applies it when the
    answer lands). Without one: the fallback verdict at once, and silence."""
    facts = dict(facts or {})
    if "minutes" not in facts:
        try:
            from db import familiarity
            facts["minutes"] = int(familiarity.minutes_together(
                conn, prisoner_cid, captor_cid) or 0)
        except Exception:
            facts["minutes"] = 0
    fb = _fallback(facts)
    client = _client()
    if client is None:
        return {"verdict": fb, "line": None, "pending": False}
    try:
        snap = _snapshot(conn, captor_cid, prisoner_cid, facts)
        import tick_engine

        def job(_evs):
            got = _ask(client, snap)
            verdict, line = got if got else (fb, None)
            with _LOCK:
                _pending.append((captor_cid, prisoner_cid, verdict, line))

        if tick_engine.queue_background(job):
            return {"verdict": None, "line": None, "pending": True}
    except Exception as exc:
        print(f"[dungeon] concubine reaction not queued: {exc}")
    return {"verdict": fb, "line": None, "pending": False}


def drain(conn, locations=None, events=None):
    """Land any reaction that came back: regard moves; the line is heard only
    when the lord stands in her room (else she said it to no one he saw)."""
    with _LOCK:
        batch, _pending[:] = list(_pending), []
    if not batch:
        return 0
    from db import dungeon
    pid = dungeon.player_id(conn)
    live = locations if locations is not None else (dungeon._live_locations() or {})
    for captor, cid, verdict, line in batch:
        op, tr = dungeon.REACTION_REGARD.get(verdict, (0, 0))
        dungeon._bump(conn, cid, captor, "OPINION_OF", op)
        dungeon._bump(conn, cid, captor, "TRUST_OF", tr)
        if line and events is not None and captor == pid \
                and live.get(pid) and live.get(pid) == live.get(cid):
            # bug inbox 10-21 eve: her reaction is a bubble over her head
            # (Join-able), not Chronicle text.
            from db import npc_scene
            npc_scene.show_line("dungeon", cid, dungeon._name(conn, cid),
                                line)
    return len(batch)
