"""
reaction_lane.py - DEED REACTIONS P2: THE MIND LANE (user, 2026-10-21).

"People who are enriched and active in the game get the matter shown to them,
and they decide what to do with it, just like I have to now, or a witness has to
decide how to process witnessing something."

ANY enriched soul (not a placeholder, not the player, alive, not an infant)
decides by the MODEL; a thin soul decides by RULES (deeds.rule_stance and the
rules rolls below). The reaction prompt is its OWN small call, made only when a
decision is OWED; the idle and dialogue prompts only carry the resulting stance
line (deeds.known_lines). The model answers JSON {reasoning, stance, act, line};
the call runs in the BACKGROUND (tick_engine.queue_background, the slot the
skulker lane and the other deciders ride - never the dialogue slot) and its
answer is applied on a LATER pump, under the pump lock, on the request thread.

THE KINDS are a REGISTRY (kind -> prompt builder + applier): 'stance' (a deed
learned), 'witness' (an enriched eyewitness of a witnessable deed), 'tryst' (wed
while in a live affair), 'skim' (a steward's monthly choice). P3 registers its
own ('appeal', 'contract') through `register`.

THE QUEUE is in memory per soul (like idle_engine._notes): deduped per
(cid, kind, key); ONE decision per soul per game day; a realm-wide cap of
DAILY_CAP decisions a day; an entry goes STALE after its kind's days and the rules
answer then simply stands (a kind may carry an `on_stale` that runs the rules
answer: the witness and the tryst). A lost queue on a reload is acceptable.

THE RULES ANSWER IS ALWAYS WRITTEN FIRST (deeds._learn writes the rules stance
before it asks); the mind UPGRADES it. A model that cannot be reached, or a
stance the model names that was not offered, leaves the rules answer standing.

NO CANNED VOICE TEXT: a spoken `line` is the model's own, shown only when the act
speaks and the lord is in the room; otherwise it is dropped. No fallback line.
"""
import json
import os
import threading
import zlib

from db import deeds

DAILY_CAP = 40            # decisions the realm asks of the model in one game day
STALE_DAYS = 3            # an entry older than this is dropped (rules stand)
QUEUE_MAX = 400           # a hard bound on the in-memory queue
BUILD_TRIES = 4           # prompts built per take (bounded DB reads a pump)
APPLY_TRIES = 4           # a deferred act (a burst-in) is offered this often
UNDER_ACT_AGE = 12        # under this a soul has a stance and no act (plan 7)
LINE_MAX = 300

# Probes set these; the live game reads the client off main.
CLIENT_OVERRIDE = None
REQUESTS = []             # the last REQUESTS_KEEP (system, user) asked - the probe reads it
REQUESTS_KEEP = 100

_lock = threading.RLock()
_queue = {}               # cid -> [entry]
_asked = {}               # cid -> game day of the decision last claimed
_day = {"day": -1, "n": 0}
_done = set()             # keys already claimed (bounded)
_results = []             # answers waiting for the next pump to apply
_skim = {}                # (steward, title_id, month_key) -> 'skim' | 'keep_faith'


# ---------------------------------------------------------------------------
# small readers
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


def _h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _client():
    if CLIENT_OVERRIDE is not None:
        return CLIENT_OVERRIDE
    if os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return None           # main builds an OpenAI client even then
    try:
        import mainref
        m = mainref.live_main()
        return getattr(m, "ai_client", None) if m else None
    except Exception:
        return None


def model_available():
    """Is a voice reachable? No model, no mind lane: the rules answer."""
    return _client() is not None


def _now(conn):
    return int(deeds._now(conn))


def _name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "") or "someone"


def _is_player(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN 'Player' IN c.roles",
               {"c": cid})
    return bool(row and row[0])


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not bool(row[0])


def enriched(conn, cid):
    """Is `cid` a soul the model may decide for: written (not a placeholder),
    alive, not the player, not an infant. ONE point read."""
    if not cid:
        return False
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN "
                     "coalesce(c.is_placeholder, false), "
                     "coalesce(c.is_dead, false), 'Player' IN c.roles",
               {"c": cid})
    if not row or row[0] or row[1] or row[2]:
        return False
    from db import ages
    return not ages.is_infant(deeds.age_now(conn, cid))


# ---------------------------------------------------------------------------
# THE REGISTRY
# ---------------------------------------------------------------------------

class Kind:
    """One sort of decision. build(conn, entry, now) -> a PACKET
    {system, user, stances, acts, nothing} (or None: nothing is owed any more);
    apply(conn, entry, answer, live) -> a result dict (or 'retry'); key(payload)
    -> the dedupe key; speaks: the acts whose `line` is spoken aloud; ttl_days;
    on_stale(conn, entry, now): the RULES answer when the model never came."""

    def __init__(self, name, build, apply, key, speaks, ttl_days, on_stale, rules_if_silent=False):
        self.name, self.build, self.apply = name, build, apply
        self.key, self.speaks = key, tuple(speaks)
        self.ttl_days, self.on_stale = ttl_days, on_stale
        # a claimed job whose model never answered (down / timed out) still gets the RULES answer: the
        # applier is run with an empty answer (a kind with NO rules answer written first needs this)
        self.rules_if_silent = bool(rules_if_silent)


KINDS = {}


def register(name, build, apply, *, key=None, speaks=(), ttl_days=STALE_DAYS,
             on_stale=None, rules_if_silent=False):
    """Register a decision kind (P3 adds 'appeal' / 'contract' here)."""
    KINDS[name] = Kind(
        name, build, apply,
        key or (lambda p: "|".join(str(p.get(k, "")) for k in sorted(p))),
        speaks, ttl_days, on_stale, rules_if_silent)


# ---------------------------------------------------------------------------
# THE PROMPT (the orchestrator's text, verbatim)
# ---------------------------------------------------------------------------

SYSTEM = (
    "You are deciding how one person in a medieval world takes something that "
    "has just come to them, and what, if anything, they do about it. Decide as "
    "this person would - by their nature, their values, their history and what "
    "they feel for the people involved - not as a storyteller, and not by what "
    "would make the best tale. They know only what is written below; take it as "
    "they understand it.\n"
    "Choose ONE stance from the list of stances and ONE act from the list of "
    "acts. If no act suits them, choose the one that means doing nothing. "
    "\"reasoning\" is one or two plain sentences of their private thought, in "
    "the third person. \"line\" is what they say aloud, in their own voice, only "
    "when the act you chose is spoken; otherwise leave it empty.\n"
    "Reply with JSON only: {\"reasoning\": \"...\", \"stance\": \"...\", "
    "\"act\": \"...\", \"line\": \"...\"}")


def compose(sections, stances, acts):
    """The user message: headings exactly, a section with nothing in it
    omitted. `sections`: [(heading, text)]; acts: [(key, plain words)]."""
    parts = []
    for head, body in sections:
        body = (body or "").strip()
        if body:
            parts.append(f"{head}\n{body}")
    if stances:
        parts.append("STANCES\n" + "\n".join(stances))
    if acts:
        parts.append("ACTS\n" + "\n".join(f"{k} - {w}" for k, w in acts))
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# the dossier and the facts (the builders the idle prompt uses; no new prose)
# ---------------------------------------------------------------------------

_MOOD_OF_STANCE = {"aggrieved": "angry", "unwilling": "angry",
                   "against": "angry", "grieving": "sad", "glad": "happy",
                   "approving": "happy"}

_REACH = {
    "saw": "You saw it with your own eyes.",
    "saw_unknown": "You saw it with your own eyes.",
    "told": "You were told of it.",
    "told_unknown": "You were told of it, but not who did it.",
    "letter": "A letter told you of it.",
    "moot": "It was cried or read out in public where you stood.",
    "confessed": "It was confessed to you.",
    "evidence": "You found signs of it.",
    "pieced": "You have pieced it together.",
    "did": "It concerns you yourself.",
}

_ROLE_WORDS = {
    "actor": "who did it", "partner": "who was in it with them",
    "victim": "to whom it was done", "arranger": "who arranged it",
    "beneficiary": "who gains by it", "heir": "the heir",
    "turner": "who turned them", "deceased": "who is dead",
    "mourner": "who mourns", "chief_mourner": "who mourns",
}


def who_you_are(conn, cid, stance=""):
    """WHO YOU ARE: idle_render._who over the soul sheet, trait lines and faith
    the idle snapshot reads - plus the sheet's own reaction for the mood the
    first feeling suggests. Fixed assembly, never a new sentence about the soul."""
    from db import idle_render, snapshot_facts as sf, soul as soul_mod
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.gender, "
                     "coalesce(c.personality_description, ''), "
                     "coalesce(c.is_noble, false)", {"c": cid})
    if not row:
        return ""
    sheet = soul_mod.prompt_sheet(conn, cid) or {}
    fm = None
    try:
        from db import religion as _rel
        fm = sf.moral_lists(_rel.cached_faith(conn, cid))
    except Exception:
        fm = None
    age = deeds.age_now(conn, cid)
    ctx = {
        "name": row[0] or "someone", "age": age, "sex": row[1] or "",
        "role": str(sheet.get("trade") or "").lower(),
        "rank_word": "a noble" if row[3] else "a commoner",
        "trait_play": sf.trait_play_lines(sheet.get("visible_traits"),
                                          sheet.get("hidden_traits")),
        "personality": (row[2] or "")[:300],
        "values": sheet.get("values") or [], "goals": sheet.get("goals") or [],
        "likes": sheet.get("likes") or [],
        "dislikes": sheet.get("dislikes") or [],
        "wound": (sheet.get("wound") or "").strip() or None,
        "never_would": (sheet.get("never_would") or "").strip() or None,
        "faith_moral": fm,
    }
    lines = list(idle_render._who(ctx))
    mood = _MOOD_OF_STANCE.get(stance)
    if mood:
        beh = soul_mod.reaction_for(sheet, mood)
        if beh:
            lines.append(f"When you are {mood}, this is how it shows: {beh}")
    return "\n".join(lines)


def _feel_line(conn, cid, other, name, role_word):
    from db import feel_words
    sc = lambda table: deeds._score(conn, cid, other, table)   # noqa: E731
    w = feel_words.words_of(opinion=sc("OPINION_OF"), trust=sc("TRUST_OF"),
                            fear=sc("FEAR_OF"),
                            attraction=sc("ATTRACTION_TO"))
    bits = [f"regard: {w['opinion']}"]
    if w.get("trust"):
        bits.append(f"trust: {w['trust']}")
    if w.get("fear"):
        bits.append(f"fear: {w['fear']}")
    if w.get("attraction"):
        bits.append(f"desire: {w['attraction']}")
    who = f"{name} ({role_word})" if role_word else name
    return f"- {who} - " + "; ".join(bits)


def people_in_it(conn, cid, deed, inv, limit=6):
    """THE PEOPLE IN IT: each other party, their part, and what this soul feels
    for them (the words the idle prompt uses)."""
    spec = deeds.deed_catalog.CATALOG.get(deed.get("kind") or "")
    roles = tuple(getattr(spec, "roles", ()) or ())
    namer = deeds.viewer_namer(conn, cid)
    seen, lines = {cid}, []
    cast = list(inv or [])
    if deed.get("victim_id"):
        cast.append((deed["victim_id"], "victim"))
    for other, role in cast:
        if other in seen:
            continue
        seen.add(other)
        if role == "actor" and roles and "actor" not in roles:
            role = roles[0]
        elif role == "partner" and len(roles) > 1 and "partner" not in roles:
            role = roles[1]
        word = _ROLE_WORDS.get(role, str(role or "").replace("_", " "))
        lines.append(_feel_line(conn, cid, other, namer(other) or "someone",
                                word))
        if len(lines) >= limit:
            break
    return "\n".join(lines)


def deed_as_known(conn, cid, deed, inv, via, now):
    """WHAT HAS COME TO YOU for a deed: the deed as THIS soul may know it (the
    names it may use, 'you' for itself) and how it reached them."""
    namer = deeds.viewer_namer(conn, cid)
    line = ""
    try:
        line = deeds.render_known(conn, cid, deed, via, now, {}, namer=namer,
                                  inv=inv)
    except Exception:
        line = ""
    if line:
        return line
    rec = ""
    try:
        from db import deed_record
        rec = deed_record.render(deed, inv, nm=namer, viewer=cid,
                                 secret_ok=True)
    except Exception:
        rec = ""
    if not rec:
        rec = f"A matter of {(deed.get('kind') or 'deed').replace('_', ' ')}"
    return f"{rec}\n{_REACH.get(via, 'You came to know of it.')}"


def stance_choices(rule, why="", weigh=""):
    """The stance words offered, on the scale the rules stance belongs to.
    An HEIR (why 'heir' / 'heir_ambition') may grieve, take no side or
    approve (P1: an approving heir is not wronged); a subject of a JILT is
    glad, neutral or aggrieved - the three ways a soul takes being cast off."""
    if why in deeds.HEIR_WHY and rule in ("grieving", "approving", "neutral"):
        return ["grieving", "neutral", "approving"]
    if weigh == "jilt" and rule in ("glad", "neutral", "aggrieved"):
        return ["glad", "neutral", "aggrieved"]
    if rule == "aggrieved":
        return ["aggrieved", "neutral"]
    if rule == "grieving":
        return ["grieving", "neutral"]
    if rule in deeds.PARTY_STANCES:
        return ["glad", "dutiful", "neutral", "reluctant", "unwilling"]
    if rule in deeds.ONLOOKER_STANCES:
        return ["approving", "neutral", "against"]
    return []


def _choices(deed, cur):
    """The stance words offered for a held rules stance `cur` (stance_of's
    dict) on `deed`: the scale its why and its catalogue weigher imply."""
    spec = deeds.deed_catalog.CATALOG.get((deed or {}).get("kind") or "")
    return stance_choices((cur or {}).get("stance") or "",
                          (cur or {}).get("stance_why") or "",
                          getattr(spec, "weigh", "") or "")


def intimates_here(conn, cid, exclude=(), limit=2):
    """Up to `limit` souls close to `cid` standing in the same place: spouse,
    lovers, friends, close kin, in that order. Never the player (he is told
    only by being spoken to), never the dead or an infant."""
    rows = _rows(conn,
                 "MATCH (a:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode)"
                 "<-[:LOCATED_IN]-(b:Character) WHERE b.id <> $c "
                 "AND NOT coalesce(b.is_dead, false) "
                 "AND NOT 'Player' IN b.roles RETURN DISTINCT b.id ORDER BY b.id",
                 {"c": cid})
    here = {r[0] for r in rows} - set(exclude)
    if not here:
        return []
    order = []

    def add(ids):
        for i in sorted(ids):
            if i in here and i not in order:
                order.append(i)
    add(r[0] for r in _rows(conn, "MATCH (a:Character {id: $c})-[:MARRIED_TO]-"
                                  "(b:Character) RETURN DISTINCT b.id",
                            {"c": cid}))
    add(r[0] for r in _rows(conn, "MATCH (a:Character {id: $c})-[:IS_LOVER]-"
                                  "(b:Character) RETURN DISTINCT b.id",
                            {"c": cid}))
    add(r[0] for r in _rows(conn, "MATCH (a:Character {id: $c})-[:IS_FRIEND]-"
                                  "(b:Character) RETURN DISTINCT b.id",
                            {"c": cid}))
    try:
        from db.household_generator import close_kin_set
        add(close_kin_set(conn, cid))
    except Exception:
        pass
    from db import ages
    out = []
    for o in order:
        if ages.is_infant(deeds.age_now(conn, o)):
            continue
        out.append(o)
        if len(out) >= limit * 3:        # a few spares: some already know
            break
    return out


# ---------------------------------------------------------------------------
# THE QUEUE
# ---------------------------------------------------------------------------

def reset():
    """Probes: forget everything."""
    with _lock:
        _queue.clear()
        _asked.clear()
        _done.clear()
        _results.clear()
        _skim.clear()
        _day.update({"day": -1, "n": 0})
        del REQUESTS[:]


def pending(cid=None):
    """The queued entries (of one soul, or all)."""
    with _lock:
        if cid is not None:
            return list(_queue.get(cid, ()))
        return [e for q in _queue.values() for e in q]


def request(conn, cid, kind, payload, minute):
    """Queue a decision for an ENRICHED soul. False when the kind is unknown,
    no model is reachable, the soul is thin / the player / dead / an infant,
    the entry is already queued or was already asked, or the queue is full."""
    k = KINDS.get(kind)
    if k is None or not cid or not model_available():
        return False
    key = f"{kind}|{k.key(payload)}"
    with _lock:
        if key in _done or any(e["key"] == key for e in _queue.get(cid, ())):
            return False
        if sum(len(v) for v in _queue.values()) >= QUEUE_MAX:
            return False
    if not enriched(conn, cid):
        return False
    with _lock:
        _queue.setdefault(cid, []).append(
            {"cid": cid, "kind": kind, "key": key, "payload": dict(payload),
             "minute": int(minute if minute is not None else _now(conn)),
             "tries": 0})
    return True


def _roll_day(day):
    if _day["day"] != day:
        _day["day"], _day["n"] = day, 0


def _drop(entry):
    with _lock:
        q = _queue.get(entry["cid"])
        if q and entry in q:
            q.remove(entry)
            if not q:
                _queue.pop(entry["cid"], None)


def take(conn, now_min, skip=()):
    """The next decision owed: (entry, packet) with the prompt built (DB reads
    on the pump thread), or None. Takes NOTHING off the queue - `claim` does,
    once a job has really started - but drops the stale and the no-longer-owed.
    Respects the day's cap, one decision per soul per day, and `skip` (souls
    mid-parley wait, unclaimed)."""
    day = int(now_min) // 1440
    _roll_day(day)
    with _lock:
        order = sorted(_queue, key=lambda c: min(
            e["minute"] for e in _queue[c]))
    built = 0
    for cid in order:
        for entry in list(pending(cid)):
            k = KINDS.get(entry["kind"])
            if k is None:
                _drop(entry)
                continue
            if int(now_min) - entry["minute"] > k.ttl_days * 1440:
                _drop(entry)
                if k.on_stale is not None:
                    try:
                        k.on_stale(conn, entry, int(now_min))
                    except Exception as exc:
                        print(f"[mind] stale {entry['kind']} for {cid} "
                              f"skipped: {exc}")
                continue
            if _day["n"] >= DAILY_CAP:
                return None
            if cid in skip or _asked.get(cid) == day:
                continue
            if built >= BUILD_TRIES:
                return None
            built += 1
            try:
                packet = k.build(conn, entry, int(now_min))
            except Exception as exc:
                print(f"[mind] build {entry['kind']} for {cid} skipped: {exc}")
                packet = None
            if packet is None:
                _drop(entry)
                continue
            return entry, packet
    return None


def claim(entry, now_min):
    """A job really started for `entry`: it leaves the queue and counts."""
    day = int(now_min) // 1440
    _roll_day(day)
    _drop(entry)
    with _lock:
        _asked[entry["cid"]] = day
        _day["n"] += 1
        _done.add(entry["key"])
        if len(_done) > 4000:
            _done.clear()


# ---------------------------------------------------------------------------
# THE ASK (background thread: no conn, no graph)
# ---------------------------------------------------------------------------

def ask(client, packet):
    """One short completion; the parsed JSON dict, or None."""
    REQUESTS.append({"system": packet["system"], "user": packet["user"]})
    del REQUESTS[:-REQUESTS_KEEP]      # a long game never grows it unbounded
    try:
        resp = client.chat.completions.create(
            model="default", max_tokens=420, temperature=0.7, timeout=40.0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": packet["system"]},
                      {"role": "user", "content": packet["user"]}],
            extra_body={"thinking_budget_tokens": 0})
        msg = resp.choices[0].message
        raw = (getattr(msg, "content", None)
               or getattr(msg, "reasoning_content", None) or "").strip()
        try:
            from llm_util import extract_json_block
            raw = extract_json_block(raw)
        except Exception:
            pass
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else None
    except Exception as exc:
        print(f"[mind] model call failed: {exc}")
        return None


def run_job(client, entry, packet):
    """The background job's body: ask, and leave the answer for the next pump."""
    answer = ask(client, packet)
    if answer is None:
        k = KINDS.get(entry.get("kind"))
        if k is None or not k.rules_if_silent:
            return                  # the rules answer already stands (stance...) - nothing to run
        answer = {}                 # 'marriage': the model is down - the applier runs its rules answer
    with _lock:
        _results.append({"entry": entry, "packet": packet, "answer": answer})


def parse(answer, packet):
    """The answer, held to the offered words: {stance, act, line, reasoning,
    stance_ok, act_ok}. An unoffered stance or act is blank (and not ok)."""
    from db import when as _when
    stance = str(answer.get("stance") or "").strip().lower()
    # a kind that asks for {thought, choice, opening} (blackmail_ask) reads through the same door
    act = str(answer.get("act") or answer.get("choice") or "").strip().lower().replace(" ", "_")
    line = " ".join(str(answer.get("line") or answer.get("opening") or "").split())
    try:
        line = _when.strip_copied_stamp(line).strip().strip('"').strip()
    except Exception:
        pass
    out = {"stance": stance if stance in packet["stances"] else "",
           "act": act if act in {k for k, _w in packet["acts"]} else "",
           "line": line[:LINE_MAX],
           "reasoning": " ".join(str(answer.get("reasoning") or answer.get("thought") or "").split())[:400]}
    out["stance_ok"] = bool(out["stance"])
    out["act_ok"] = bool(out["act"])
    return out


# ---------------------------------------------------------------------------
# APPLY (the pump thread, under the pump lock)
# ---------------------------------------------------------------------------

def apply_pending(conn, live=None):
    """Apply every answer that has come back. `live`: the idle pump's bubble
    {fort_id, locations, roster, player_id, events_out, now_min} (None: acts
    that need the keep are skipped). Returns [(kind, cid, result)]."""
    with _lock:
        batch = list(_results)
        del _results[:]
    out = []
    for r in batch:
        entry, packet = r["entry"], r["packet"]
        k = KINDS.get(entry["kind"])
        if k is None:
            continue
        answer = parse(r["answer"], packet)
        try:
            res = k.apply(conn, entry, answer, live)
        except Exception as exc:
            print(f"[mind] apply {entry['kind']} for {entry['cid']} "
                  f"skipped: {exc}")
            continue
        if res == "retry":
            entry["tries"] = entry.get("tries", 0) + 1
            if entry["tries"] < APPLY_TRIES:
                with _lock:
                    _results.append(r)
            continue
        print(f"[mind] {_name(conn, entry['cid'])}: {entry['kind']} -> "
              f"stance {answer['stance'] or '-'}, act {answer['act'] or '-'}"
              + (f" ({answer['reasoning'][:120]})" if answer['reasoning'] else ""))
        out.append((entry["kind"], entry["cid"], res))
    return out


def show_line(conn, live, cid, text):
    """The soul's spoken line, shown as a bubble ONLY when the lord is in the
    room (npc_scene.show_line, as the herald does); else dropped. Never a
    fallback line."""
    text = (text or "").strip()
    if not text or not live:
        return False
    pid = live.get("player_id")
    locs = live.get("locations") or {}
    here = locs.get(cid)
    if not pid or not here or locs.get(pid) != here:
        return False
    try:
        from db import diplomacy as dp
        from db import npc_scene
        npc_scene.show_line("mind", cid, dp.label_of(conn, pid, cid), text)
        return True
    except Exception as exc:
        print(f"[mind] line not shown: {exc}")
        return False


def _set_stance(conn, cid, deed_id, answer, minute):
    """The model's stance replaces the rules one (when offered). -> the old
    stance, or None when nothing was replaced."""
    if not answer["stance_ok"]:
        return None
    old = deeds.set_mind_stance(conn, cid, deed_id, answer["stance"], minute)
    return old if old else None


def _minute(live, conn):
    return int((live or {}).get("now_min") or _now(conn))


# ---------------------------------------------------------------------------
# KIND: stance - a deed learned
# ---------------------------------------------------------------------------

ACT_WORDS_STANCE = {
    "say_nothing": "do nothing about it and say nothing of it",
    "speak_of_it": "talk of it to those close to you who are here",
    "go_to_them": "go and find the one who did it, or arranged it, and face them",
}


def _doer_target(conn, cid, inv):
    """Whom a soul would go to: whoever arranged it, else who did it - alive,
    not itself. (cid, is_player) or None."""
    for want in (("arranger",), ("actor", "partner", "turner")):
        for c, r in inv:
            if r in want and c != cid and _alive(conn, c):
                return c, _is_player(conn, c)
    return None


def _acts_stance(conn, cid, inv, deed, young):
    acts = [("say_nothing", ACT_WORDS_STANCE["say_nothing"])]
    if young:
        return acts
    cast = {c for c, _r in inv}
    if intimates_here(conn, cid, exclude=cast | {cid}):
        acts.append(("speak_of_it", ACT_WORDS_STANCE["speak_of_it"]))
    if _doer_target(conn, cid, inv) and not any(
            c == cid and r in ("actor", "partner", "turner") for c, r in inv):
        acts.append(("go_to_them", ACT_WORDS_STANCE["go_to_them"]))
    return acts


def _build_stance(conn, entry, now):
    cid, p = entry["cid"], entry["payload"]
    did = p["deed_id"]
    cur = deeds.stance_of(conn, cid, did)
    if not cur or not cur["stance"] or cur["stance_by"] == "mind":
        return None
    if not enriched(conn, cid):
        return None
    deed = deeds.get(conn, did)
    if not deed:
        return None
    inv = deeds.involved(conn, did)
    rule = cur["stance"]
    stances = _choices(deed, cur)
    if not stances:
        return None
    age = deeds.age_now(conn, cid)
    young = age is not None and age < UNDER_ACT_AGE
    acts = _acts_stance(conn, cid, inv, deed, young)
    via = deeds.via_of(conn, cid, did) or p.get("via") or ""
    user = compose([
        ("WHO YOU ARE", who_you_are(conn, cid, rule)),
        ("WHAT HAS COME TO YOU", deed_as_known(conn, cid, deed, inv, via, now)),
        ("THE PEOPLE IN IT", people_in_it(conn, cid, deed, inv)),
        ("YOUR FIRST FEELING", deeds.STANCE_WORDS.get(rule, "")),
    ], stances, acts)
    return {"system": SYSTEM, "user": user, "stances": stances, "acts": acts,
            "nothing": "say_nothing"}


def _apply_stance(conn, entry, answer, live):
    cid, did = entry["cid"], entry["payload"]["deed_id"]
    minute = _minute(live, conn)
    res = {"replaced": _set_stance(conn, cid, did, answer, minute),
           "act": answer["act"] or "say_nothing", "told": [], "went": False,
           "line_shown": False}
    act = answer["act"]
    if act == "speak_of_it":
        inv = deeds.involved(conn, did)
        for other in intimates_here(conn, cid, exclude={c for c, _ in inv}
                                    | {cid}, limit=2):
            if len(res["told"]) >= 2:
                break
            if deeds.learn(conn, other, did, "told", minute, queue=False):
                res["told"].append(other)
        # a spoken line is shown only when the act truly spoke to someone
        # here - none told, nothing was said aloud
        if res["told"]:
            res["line_shown"] = show_line(conn, live, cid, answer["line"])
    elif act == "go_to_them":
        res["went"] = _go_to(conn, cid, did, answer, live)
    return res


def _go_to(conn, cid, did, answer, live):
    """Have the soul seek out whoever did or arranged the deed - through the
    idle engine's own door for a hunt (_begin_search), the one every
    seek_person / confront_person ends in. Skipped (and said so) when the
    keep is not the pump's, the soul is mid-parley or held, or the quarry is
    not here to be found."""
    if not live or live.get("fort_id") is None:
        print("[mind] go_to_them skipped: no live keep")
        return False
    from db import idle_engine as ie
    roster = live.get("roster") or []
    by_cid = {m["cid"]: m for m in roster}
    if cid not in by_cid or cid in ie._parley_members():
        print("[mind] go_to_them skipped: not free in this keep")
        return False
    tgt = _doer_target(conn, cid, deeds.involved(conn, did))
    if not tgt:
        return False
    t_cid, t_player = tgt
    name = by_cid[cid].get("name") or _name(conn, cid)
    if t_player:
        target = {"is_player": True, "name": "the lord"}
    else:
        target = {"cid": t_cid, "name": _name(conn, t_cid)}
    why = answer.get("reasoning") or ""
    res = ie._begin_search(conn, live["fort_id"], cid, name, target,
                           {"opening": None, "why": why, "reasoning": why},
                           live.get("locations") or {}, roster,
                           live.get("player_id"), live.get("events_out"),
                           _minute(live, conn))
    print(f"[mind] {name} goes to find {target['name']}: {res}")
    return True


register("stance", _build_stance, _apply_stance,
         key=lambda p: p["deed_id"], speaks=("speak_of_it",))


# ---------------------------------------------------------------------------
# KIND: witness - an enriched eyewitness of a witnessable deed
# ---------------------------------------------------------------------------

ACT_WORDS_WITNESS = {
    "press": "bring it before the court",
    "tell": "carry word of it to those it wounds",
    "confront": "go and have it out with the one who did it",
    "leverage": "keep it to yourself and hold it over them",
    "silent": "keep it to yourself and do nothing",
    "abet": "keep their secret for them, and stand with them if it is pressed",
}


def want_witness(conn, member, deed_id, minute):
    """idle_engine._deed_witness_lane's door: an ENRICHED eyewitness is
    routed to the mind lane instead of the rules die. True when queued."""
    if member is None or member.get("is_placeholder"):
        return False
    if not request(conn, member["cid"], "witness", {"deed_id": deed_id},
                   minute):
        return False
    # the witness decision carries the stance too: a 'stance' entry queued
    # for the same soul and deed by learn() would only ask twice
    for e in pending(member["cid"]):
        if e["kind"] == "stance" and e["payload"].get("deed_id") == deed_id:
            _drop(e)
    return True


def _build_witness(conn, entry, now):
    from db import deed_witness
    cid, did = entry["cid"], entry["payload"]["deed_id"]
    if not enriched(conn, cid):
        return None
    deed = deeds.get(conn, did)
    cur = deeds.stance_of(conn, cid, did)
    if not deed or not cur and not deeds.via_of(conn, cid, did):
        return None
    inv = deeds.involved(conn, did)
    doers = deed_witness.doers_of(conn, did)
    if not doers or cid in doers:
        return None
    of_player = any(deed_witness.is_player(conn, d) for d in doers)
    age = deeds.age_now(conn, cid)
    young = age is not None and age < UNDER_ACT_AGE
    via = deeds.via_of(conn, cid, did)
    # What deed_witness.resolve would let this witness DO: a deed of the
    # player's is never pressed nor burst in upon; a face seen and not named
    # can be pressed and nothing else; a child acts on nothing.
    offer = set()
    if not young:
        can_press = bool(deed.get("crime_key")) and not of_player
        if via in ("saw_unknown", "told_unknown"):
            if can_press:
                offer.add("press")
        else:
            offer |= {"tell", "leverage"}
            if can_press:
                offer.add("press")
            if not of_player:
                offer.add("confront")
            if (deed.get("kind") or "") in deeds.ABETTABLE_KINDS:
                offer.add("abet")
    acts = [(a, ACT_WORDS_WITNESS[a])
            for a in ("press", "tell", "confront", "leverage")
            if a in offer]
    acts.append(("silent", ACT_WORDS_WITNESS["silent"]))
    if "abet" in offer:
        acts.insert(-1, ("abet", ACT_WORDS_WITNESS["abet"]))
    rule = (cur or {}).get("stance") or ""
    stances = _choices(deed, cur) if rule and (cur or {}).get(
        "stance_by") != "mind" else []
    user = compose([
        ("WHO YOU ARE", who_you_are(conn, cid, rule)),
        ("WHAT HAS COME TO YOU", deed_as_known(conn, cid, deed, inv, via, now)),
        ("THE PEOPLE IN IT", people_in_it(conn, cid, deed, inv)),
        ("YOUR FIRST FEELING", deeds.STANCE_WORDS.get(rule, "")),
    ], stances, acts)
    return {"system": SYSTEM, "user": user, "stances": stances, "acts": acts,
            "nothing": "silent"}


def _apply_witness(conn, entry, answer, live):
    from db import deed_witness
    cid, did = entry["cid"], entry["payload"]["deed_id"]
    minute = _minute(live, conn)
    if "replaced" not in entry:      # a retry must not restance twice
        entry["replaced"] = _set_stance(conn, cid, did, answer, minute)
    replaced = entry["replaced"]
    # the model's act, or - when it named none that was offered - the rules die
    pick = answer["act"] or None
    lv = ({"fort_id": live.get("fort_id"), "locations": live.get("locations"),
           "roster": live.get("roster"), "now_min": minute} if live else None)
    res = deed_witness.resolve(conn, cid, did, minute, live=lv, choice=pick)
    last = entry.get("tries", 0) + 1 >= APPLY_TRIES
    if res.get("defer") and live is not None and not last:
        return "retry"          # a burst-in that could not open yet
    fell = ""
    if res.get("choice") == "confront" and not res.get("confronted"):
        # THE DECISION IS NOT DROPPED: the burst-in could not open (the keep
        # converses past the last try, the doer is not in the room, a parley
        # holds one of them) - the witness carries it to those it wounds
        # instead, the nearest of the six that needs no room. (The rules lane
        # has no fallback of its own; this one is the mind lane's.)
        res = deed_witness.resolve(conn, cid, did, minute, live=lv,
                                   choice="tell")
        fell = "confront"
    res["replaced"] = replaced
    if fell:
        res["fell_back_from"] = fell
    elif res.get("choice") == "tell":
        # a line is spoken only to a wronged soul who is HERE and heard it
        # (never on a confront - that opens its own scene's lines)
        locs = (live or {}).get("locations") or {}
        here = locs.get(cid)
        if here and any(locs.get(t) == here for t in res.get("told") or ()):
            res["line_shown"] = show_line(conn, live, cid, answer["line"])
    return res


def _stale_witness(conn, entry, now):
    """The model never came: the rules die decides (the thin soul's way)."""
    from db import deed_witness
    deed_witness.resolve(conn, entry["cid"], entry["payload"]["deed_id"], now)


register("witness", _build_witness, _apply_witness,
         key=lambda p: p["deed_id"], speaks=("tell",), ttl_days=1,
         on_stale=_stale_witness)


# ---------------------------------------------------------------------------
# KIND: tryst - wed while in a live affair
# ---------------------------------------------------------------------------

TRYST_ODDS = {"unwilling": 0.7, "reluctant": 0.5, "neutral": 0.3,
              "dutiful": 0.15, "glad": 0.05}
ACT_WORDS_TRYST = {
    "carry_on": "keep your lover, though you are wed",
    "end_it": "end it with your lover now",
}


def lovers_of(conn, cid, exclude=()):
    """The living souls `cid` holds an IS_LOVER tie to, other than `exclude`."""
    return [r[0] for r in _rows(
        conn, "MATCH (a:Character {id: $c})-[:IS_LOVER]-(b:Character) "
              "WHERE NOT coalesce(b.is_dead, false) "
              "RETURN DISTINCT b.id ORDER BY b.id", {"c": cid})
        if r[0] not in exclude]


def carry_on(conn, soul, lover):
    """The affair stays - the lover tie is simply KEPT. It stamps no
    Adulterer on anyone (user law, 2026-10-21): the adultery law grants it for
    a CONSUMMATED romance while either is married, and
    deeds.record_intimacy's married_other path does exactly that when the two
    next lie together - carrying on is a will to, not an act done."""
    return {"act": "carry_on"}


def end_it(conn, soul, lover, minute):
    """The affair ends: the tie is cut (two directed deletes), the open affair
    deed closes and `affair_ended` is minted - whenever an IS_LOVER tie was
    actually cut (a world-gen pair has no open parent deed to close, and
    life_deeds.close_affair mints nothing then). When the other lover is the
    PLAYER he does not "just know" (word.py's law): the deed is the soul's, and
    the player learns it when she TELLS him - the facts go through
    word.send_word with her as the bearer, never a line of ours."""
    had = False
    for x, y in ((soul, lover), (lover, soul)):
        if _one(conn, "MATCH (a:Character {id: $a})-[:IS_LOVER]->"
                      "(b:Character {id: $b}) RETURN b.id",
                {"a": x, "b": y}):
            had = True
        conn.execute("MATCH (a:Character {id: $a})-[r:IS_LOVER]->"
                     "(b:Character {id: $b}) DELETE r", {"a": x, "b": y})
    from db import life_deeds
    to_player = _is_player(conn, lover)
    closed = life_deeds.close_affair(conn, soul, lover, int(minute), mint=False)
    did = None
    if had or closed:
        did = life_deeds.mint_affair_ended(
            conn, soul, lover, int(minute), closed[0] if closed else "",
            teach_player=not to_player)
    told = None
    if to_player and did:
        told = _tell_player_of_it(conn, soul, did, int(minute))
    return {"act": "end_it", "closed": closed, "deed": did, "word": told}


def _tell_player_of_it(conn, soul, deed_id, minute):
    """The soul who ended it with the lord tells him: facts only, through the
    word door, with her as the bearer (a servant's mouth in his keep, her own
    letter from afar) - the opening line or the letter body is the model's.
    The deed reaches him 'told' when it is delivered. Never raises."""
    try:
        from db import life_deeds
        from db import word
        return word.send_word(
            conn, scope="auto", kind="affair_ended", subjects=[soul],
            facts=[f"{word.tok(soul)} has ended the affair between the two "
                   f"of you."],
            origin_id=life_deeds.location_of(conn, soul), bearer=soul,
            sender=soul, at_minute=int(minute), deed_id=deed_id)
    except Exception as exc:
        print(f"[mind] word of the ended affair skipped: {exc}")
        return None


def guess_wedding_stance(conn, soul, spouse):
    """The stance `soul` would take on a match with `spouse`, by the SAME
    weigher the rules stance runs (deeds._weigh_bond: desire and regard for the
    intended, a lover set aside, the gap in years, faith, the soul's poles) -
    for a wedding that has no deed (the forge's) or whose stance was never
    written (a thin soul the stance pass skipped). '' when it cannot be read."""
    try:
        st, _why = deeds._weigh_bond(conn, soul, spouse,
                                     {"id": f"wedding|{soul}|{spouse}"})
        return st or ""
    except Exception as exc:
        print(f"[mind] wedding stance guess skipped: {exc}")
        return ""


def tryst_rules(conn, soul, lover, wedding_id, minute, spouse=""):
    """A thin soul's (or a stale entry's) roll: the odds come from the soul's
    stance on the wedding - the one written on the wedding deed, else (no deed,
    or no stance on it) what the bond weigher says of the soul's own regard
    and desire for the new spouse. Keyed, never random. -> the act taken."""
    stance = ""
    if wedding_id:
        stance = (deeds.stance_of(conn, soul, wedding_id) or {}).get(
            "stance") or ""
    if not stance and spouse:
        stance = guess_wedding_stance(conn, soul, spouse)
    p = TRYST_ODDS.get(stance, TRYST_ODDS["neutral"])
    if _h01(f"tryst|{soul}|{lover}|{wedding_id}") < p:
        carry_on(conn, soul, lover)
        return "carry_on"
    end_it(conn, soul, lover, minute)
    return "end_it"


def on_wedding(conn, a, b, wedding_id, minute, rules_only=False):
    """A wedding has just been made: each of the pair who holds a live
    IS_LOVER to a THIRD soul decides whether to carry on - the model for an
    enriched soul, the rules roll for a thin one (and for any soul when no
    model is reachable, or `rules_only`: the forge and the boot doctors queue
    nothing live). The player is never decided for. When a soul is asked by
    the model, the 'stance' decision the wedding itself queued for them is
    dropped - the tryst prompt carries the stance choice too. Never raises.
    Returns {soul: [(lover, act-or-'asked')]}."""
    out = {}
    try:
        for soul, spouse in ((a, b), (b, a)):
            if not soul or _is_player(conn, soul) or not _alive(conn, soul):
                continue
            for lover in lovers_of(conn, soul, exclude={spouse}):
                if not rules_only and model_available() \
                        and enriched(conn, soul) and request(
                        conn, soul, "tryst",
                        {"soul": soul, "lover": lover, "spouse": spouse,
                         "wedding": wedding_id or ""}, minute):
                    out.setdefault(soul, []).append((lover, "asked"))
                    if wedding_id:       # one ask, not two
                        for e in pending(soul):
                            if e["kind"] == "stance" \
                                    and e["payload"].get("deed_id") \
                                    == wedding_id:
                                _drop(e)
                    continue
                out.setdefault(soul, []).append(
                    (lover, tryst_rules(conn, soul, lover, wedding_id,
                                        minute, spouse)))
    except Exception as exc:
        print(f"[mind] wedding tryst skipped: {exc}")
    return out


def _build_tryst(conn, entry, now):
    p = entry["payload"]
    cid, lover, spouse = p["soul"], p["lover"], p["spouse"]
    if not enriched(conn, cid) or not _alive(conn, lover):
        return None
    if not _one(conn, "MATCH (a:Character {id: $a})-[:IS_LOVER]-"
                      "(b:Character {id: $b}) RETURN b.id",
                {"a": cid, "b": lover}):
        return None
    wid = p.get("wedding") or ""
    cur = deeds.stance_of(conn, cid, wid) if wid else {}
    rule = (cur or {}).get("stance") or ""
    stances = _choices(deeds.get(conn, wid) if wid else None, cur) \
        if rule and (cur or {}).get("stance_by") != "mind" else []
    namer = deeds.viewer_namer(conn, cid)
    sp, lv = namer(spouse) or "someone", namer(lover) or "someone"
    facts = (f"You have just been wed to {sp}. You are the lover of {lv}, who "
             f"is not your spouse, and you have been so until now.")
    people = "\n".join([_feel_line(conn, cid, spouse, sp, "your spouse"),
                        _feel_line(conn, cid, lover, lv, "your lover")])
    acts = [(k, w) for k, w in ACT_WORDS_TRYST.items()]
    user = compose([
        ("WHO YOU ARE", who_you_are(conn, cid, rule)),
        ("WHAT HAS COME TO YOU", facts),
        ("THE PEOPLE IN IT", people),
        ("YOUR FIRST FEELING", deeds.STANCE_WORDS.get(rule, "")),
    ], stances, acts)
    return {"system": SYSTEM, "user": user, "stances": stances, "acts": acts,
            "nothing": ""}


def _apply_tryst(conn, entry, answer, live):
    p = entry["payload"]
    cid, lover = p["soul"], p["lover"]
    minute = _minute(live, conn)
    if p.get("wedding"):
        _set_stance(conn, cid, p["wedding"], answer, minute)
    act = answer["act"]
    if act == "carry_on":
        return carry_on(conn, cid, lover)
    if act == "end_it":
        return end_it(conn, cid, lover, minute)
    return {"act": tryst_rules(conn, cid, lover, p.get("wedding") or "",
                               minute, p.get("spouse") or ""), "by": "rules"}


def _stale_tryst(conn, entry, now):
    p = entry["payload"]
    tryst_rules(conn, p["soul"], p["lover"], p.get("wedding") or "", now,
                p.get("spouse") or "")


register("tryst", _build_tryst, _apply_tryst,
         key=lambda p: f"{p['soul']}|{p['lover']}|{p.get('wedding', '')}",
         on_stale=_stale_tryst)


# ---------------------------------------------------------------------------
# KIND: skim - a steward's monthly choice (db/finance_audit)
# ---------------------------------------------------------------------------
# The month is a SWEEP step and cannot wait for a model, so the steward is asked
# in month M about month M+1 (and, from finance_audit.ask_ahead, in the last
# ten days before it): the answer is kept here AND in finance_state['skim_mind']
# (it survives a reload), and finance_audit's month_step reads it (skim_choice)
# when that month comes. No answer = the honesty roll (which reads his opinion
# of the lord as it stands at each month).

ACT_WORDS_SKIM = {
    "skim": "take a share of the lord's coin for yourself",
    "keep_faith": "keep honest books and take nothing",
}


def month_key_after(year, month):
    y, m = (int(year), int(month) + 1)
    if m > 12:
        y, m = y + 1, 1
    return f"{y:04d}-{m:02d}"


SKIM_KEEP = 48           # decisions kept in finance_state (about a year of stewards)


def _skim_key(steward, title_id, month_key):
    return f"{steward}|{title_id}|{month_key}"


def skim_choice(steward, title_id, month_key, state=None):
    """'skim' | 'keep_faith' | None - the steward's own decision for a month.
    Read from memory, else from finance_state['skim_mind'] (it survives a
    reload); with `state` (the sweep's own) a decision held only in memory is
    copied into it, so the month's save carries it even if the pump's own
    write was clobbered by a sweep that held an older copy."""
    key = _skim_key(steward, title_id, month_key)
    act = _skim.get((steward, title_id, month_key))
    held = (state.get("skim_mind") if isinstance(state, dict) else None) or {}
    if act is None:
        act = held.get(key)
        if act in ("skim", "keep_faith"):
            _skim[(steward, title_id, month_key)] = act
        else:
            act = None
    elif state is not None and held.get(key) != act:
        state.setdefault("skim_mind", {})[key] = act
    return act


def _prune_skim(held):
    """Keep the newest SKIM_KEEP decisions (the month is the key's tail)."""
    if len(held) <= SKIM_KEEP:
        return held
    for k in sorted(held, key=lambda k: k.rsplit("|", 1)[-1])[:-SKIM_KEEP]:
        held.pop(k, None)
    return held


def prune_state(state, month_key):
    """The month's pass drops the decisions of months that are behind it (the
    sweep's own save then carries the pruned dict)."""
    held = state.get("skim_mind") if isinstance(state, dict) else None
    if not held:
        return
    for k in [k for k in held if k.rsplit("|", 1)[-1] < month_key]:
        held.pop(k, None)
    if not held:
        state.pop("skim_mind", None)


def _persist_skim(conn, steward, title_id, month_key, act):
    """Write the decision into finance_state['skim_mind'] (the store
    finance_audit already uses), so a reload between month M and M+1 does not
    lose it. A top-level key of its own - never inside the steward snapshot,
    which finance_engine returns whole (a half-made one would break the sweep).
    Never raises."""
    try:
        from db import finance_engine as fe
        state = fe._load_state(conn)
        held = state.setdefault("skim_mind", {})
        held[_skim_key(steward, title_id, month_key)] = act
        _prune_skim(held)
        fe._save_state(conn, state)
        return True
    except Exception as exc:
        print(f"[mind] skim decision not persisted: {exc}")
        return False


def ask_steward(conn, steward, title_id, lord, month_key, coin, minute=None,
                state=None):
    """finance_audit's monthly pass (and its look-ahead): queue the steward's
    decision for `month_key` when he is enriched and has not already decided
    it. The thin steward keeps the honesty roll."""
    if not steward or steward == lord:
        return False
    if skim_choice(steward, title_id, month_key, state) is not None:
        return False
    return request(conn, steward, "skim",
                   {"steward": steward, "title": title_id, "lord": lord or "",
                    "month": month_key, "coin": int(coin or 0)}, minute)


def _build_skim(conn, entry, now):
    from db import finance_model as fm
    p = entry["payload"]
    cid, lord = p["steward"], p["lord"]
    if not enriched(conn, cid) or not lord:
        return None
    chest = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold",
                 {"t": p["title"]})
    pence = int(chest[0] or 0) if chest else 0
    namer = deeds.viewer_namer(conn, cid)
    lname = namer(lord) or "your lord"
    caught = _one(
        conn, "MATCH (l:Character {id: $l})-[r:KNOWS_DEED]->"
              "(d:Deed {kind: 'embezzlement'})<-[:INVOLVED_IN {role: 'actor'}]"
              "-(s:Character {id: $s}) WHERE d.ref_id = $ref "
              "AND r.via = 'evidence' RETURN d.id ORDER BY d.id LIMIT 1",
        {"l": lord, "s": cid, "ref": f"treasury_{p['title']}"})
    lname_up = lname[:1].upper() + lname[1:]
    coin = int(p.get("coin") or 0)
    came = (f", and the month's coin has come in beside it "
            f"({fm.fmt_lsd(coin)})" if coin > 0 else "")
    facts = [f"You keep the accounts of {lname}, whose chest you tend. The "
             f"chest holds {fm.fmt_lsd(pence)} now{came}. "
             "The books are yours to keep, and your lord does not go over them "
             "himself."]
    if caught:
        facts.append(f"{lname_up} has caught you at an audit before.")
    else:
        facts.append(f"{lname_up} has never caught you at an audit.")
    acts = list(ACT_WORDS_SKIM.items())
    user = compose([
        ("WHO YOU ARE", who_you_are(conn, cid)),
        ("WHAT HAS COME TO YOU", "\n".join(facts)),
        ("THE PEOPLE IN IT", _feel_line(conn, cid, lord, lname, "your lord")),
    ], [], acts)
    return {"system": SYSTEM, "user": user, "stances": [], "acts": acts,
            "nothing": "keep_faith"}


def _apply_skim(conn, entry, answer, live):
    p = entry["payload"]
    act = answer["act"] or "keep_faith"
    _skim[(p["steward"], p["title"], p["month"])] = act
    _persist_skim(conn, p["steward"], p["title"], p["month"], act)
    return {"act": act, "month": p["month"]}


register("skim", _build_skim, _apply_skim,
         key=lambda p: f"{p['steward']}|{p['title']}|{p['month']}")


# ---------------------------------------------------------------------------
# KIND: blackmail_ask - the holder of a secret decides whether to use it (Epic C7)
# ---------------------------------------------------------------------------
# Wording by the orchestrator (logs/schemes/c7_opus_text.md section 1) - paste only. {target_shown} and
# {deed_line} are filled per ask. The answer's "choice" is held to the offered words (parse), and
# "opening" (the first spoken words, face to face) rides parse's `line`.
BLACKMAIL_ASK_SYS = (
    "You know something that could ruin {target_shown}: {deed_line}. You are deciding, as yourself, whether to use "
    "it. Weigh it by who you are - your honour and your fear, how badly you need what they could give, how you feel "
    "toward them, and what they could do to you if it went wrong. You may hold your tongue for now, or press a "
    "demand today (the demands open to you are listed below). If you press it and you stand in the same keep as "
    "them, you will say it to their face: write the first thing you say, in your own words. If you hold, or will "
    "write instead, leave the opening empty.\n"
    "Reply with JSON only: {\"thought\": \"<what you weigh, briefly>\", \"choice\": \"<hold, or one of the "
    "demands>\", \"opening\": \"<your first spoken words, or empty>\"}")


def _bm_in_keep(conn, knower, target):
    """Do both stand in the player's keep now (so the demand is said to a face)?"""
    from db import blackmail
    bubble = blackmail._bubble()
    if not bubble:
        return False
    if blackmail._live_place(conn, knower) != bubble:
        return False
    try:
        from db import word
        if target == word._player(conn):
            return True
    except Exception:
        pass
    return blackmail._live_place(conn, target) == bubble


def _build_blackmail_ask(conn, entry, now):
    from db import blackmail
    cid, p = entry["cid"], entry["payload"]
    did = p["deed_id"]
    if not enriched(conn, cid) or not _alive(conn, cid):
        return None
    held = {d["deed_id"]: d for d in blackmail.blackmailable_deeds(conn, cid)}
    row = held.get(did)
    if not row:
        return None
    target = ""
    for t in p.get("targets") or ():
        if not _alive(conn, t):
            continue
        mine = next((d for d in blackmail.blackmailable_deeds(conn, cid, t) if d["deed_id"] == did), None)
        if mine and not mine["active_demand_id"]:
            target, row = t, mine
            break
    if not target:
        return None
    opts = blackmail.demand_options(conn, cid, target, did)
    namer = deeds.viewer_namer(conn, cid)
    tname = namer(target) or row.get("target_name") or "someone"
    in_keep = _bm_in_keep(conn, cid, target)
    deed_line = blackmail.deed_line(conn, cid, did)
    alias, acts = {}, [("hold", "keep the secret in reserve for now, and demand nothing today")]
    if opts["coin"]["enabled"]:
        acts.append(("coin", f"demand {int(opts['coin']['recommended'])} pence for your silence"))
        alias["coin"] = ("coin", {"amount": int(opts["coin"]["recommended"])})
    for i, d in enumerate(opts["silence"]["deeds"] if opts["silence"]["enabled"] else (), 1):
        k = f"silence_{i}"
        acts.append((k, f"demand that they say nothing of {d.get('sentence') or 'a matter of yours'}"))
        alias[k] = ("silence", {"silence_deed_id": d["deed_id"]})
    for i, m in enumerate(opts["vote"]["motions"] if opts["vote"]["enabled"] else (), 1):
        for side in ("for", "against"):
            k = f"vote_{i}_{side}"
            acts.append((k, f"demand their council vote {side} {m['line']}"))
            alias[k] = ("vote", {"title_id": m["title_id"], "motion_key": m["motion_key"],
                                 "motion_line": m["line"], "vote_side": side})
    n_plot = 0
    for o in opts["favour"]["options"] if opts["favour"]["enabled"] else ():
        if o["subtype"] == "join_plot":
            n_plot += 1
            k = f"favour_plot_{n_plot}"
            acts.append((k, f"demand that they pledge to your plot ({o.get('aim') or 'your aim'})"))
            alias[k] = ("favour", {"plot_id": o["plot_id"]})
        else:
            acts.append(("favour_owed", "demand a favour of them, to be named later"))
            alias["favour_owed"] = ("favour", {"plot_id": ""})
    entry["meta"] = {"alias_map": alias, "in_keep": in_keep, "target": target, "target_name": tname}
    again = int(row.get("extort_count") or 0)
    secret = [f"{tname} did this, and you know it: {deed_line}.",
              f"{tname} is here in the keep with you." if in_keep else f"{tname} is far from you now."]
    if again:
        secret.append(f"You have pressed them over this before; {again} time{'s' if again != 1 else ''}.")
    user = compose([
        ("WHO YOU ARE", who_you_are(conn, cid)),
        ("THE SECRET YOU HOLD", "\n".join(secret)),
        ("THE PEOPLE IN IT", _feel_line(conn, cid, target, tname, "the one you hold it over")),
    ], [], acts)
    system = BLACKMAIL_ASK_SYS.replace("{target_shown}", tname).replace("{deed_line}", deed_line)
    return {"system": system, "user": user, "stances": [], "acts": acts, "nothing": "hold"}


def _bm_hold_today(conn, cid, target, did, minute):
    from db import blackmail
    st = blackmail.load_state(conn)
    h = blackmail._touch_hold(st, cid, target, did, minute)
    h["last_demand_day"] = int(minute) // 1440
    blackmail.save_state(conn, st)


def _apply_blackmail_ask(conn, entry, answer, live):
    from db import blackmail
    cid, p = entry["cid"], entry["payload"]
    meta = entry.get("meta") or {}
    target, did = meta.get("target"), p["deed_id"]
    minute = _minute(live, conn)
    pick = answer["act"]
    if not target or not pick or pick == "hold" or pick not in (meta.get("alias_map") or {}):
        if target:
            _bm_hold_today(conn, cid, target, did, minute)
        return "blackmail:hold"
    kind, kw = meta["alias_map"][pick]
    pid = (live or {}).get("player_id") or ""
    locs = (live or {}).get("locations") or {}
    # said to a face only when the keep is live and the target is in it (the lord, or on the room map)
    face = bool(meta.get("in_keep")) and live is not None and (target == pid or target in locs)
    if meta.get("in_keep") and live is None:
        return "retry"          # the keep is not live this pump: ask again shortly (the rules wait)
    if face:
        got = blackmail.open_demand(conn, cid, target, did, kind, via="in_person",
                                    status="approaching", now_min=minute, **kw)
        if not got.get("ok"):
            return "blackmail:refused"
        rec = got["demand"]
        from db import idle_engine
        res = idle_engine._begin_search(
            conn, live.get("fort_id"), cid, _name(conn, cid),
            {"cid": target, "name": meta.get("target_name"), "is_player": target == pid},
            {"opening": answer["line"] or None, "why": f"press leverage over {meta.get('target_name')}",
             "flags": {"blackmail_id": rec["id"]}},
            locs, live.get("roster") or [], pid, live.get("events_out"), minute,
            hostile=True, tone="blackmail")
        # only the codes where the hunt never began fail it: 'seek:begin', 'seek:knock', 'seek:waits'
        # are a hunt (or a knock) under way and the demand stays 'approaching'
        if isinstance(res, str) and res in ("brood", "seek:away", "seek:not_here", "seek:found-mute",
                                            "seek:found-busy", "seek:knocked_bar", "seek:knocked_busy"):
            blackmail._store(conn, rec, status="lapsed")      # no hunt began: no demand is left standing
            return "blackmail:none"
        return "blackmail:seek"
    got = blackmail.open_demand(conn, cid, target, did, kind, via="letter", status="in_flight",
                                now_min=minute, **kw)
    if not got.get("ok"):
        return "blackmail:refused"
    blackmail.send_demand_letter(conn, got["demand"], minute)
    return "blackmail:letter"


register("blackmail_ask", _build_blackmail_ask, _apply_blackmail_ask,
         key=lambda p: f"{p['deed_id']}|{p.get('day', 0)}")


# ---------------------------------------------------------------------------
# KIND: marriage - an eligible soul in the player's keep decides whether to end it (marriage under strain P3)
# ---------------------------------------------------------------------------
# The weekly die (db/marriage_strain.weekly) decides WHEN the question comes up; the soul's OWN turn answers it:
# 'end_marriage' or 'endure'. This is the soul's decision about its own life - never a verdict on someone
# else's words. The RULES answer is 'end_marriage' (the die hit, hatred + a known grievance, the faith's door
# open): it stands when no model answers (on_stale), when the model names nothing offered, and when the prompt
# below is not written. THE PROMPT TEXT IS THE ORCHESTRATOR'S: the constants are empty placeholders, and
# while MARRIAGE_SYSTEM is empty marriage_strain.weekly never queues the kind (the rules answer runs at once).
# The marriage lane's text (marriage under strain P3; Opus's). No example lines.
MARRIAGE_SYSTEM = (
    "You are deciding whether one person in a medieval world ends the bond they "
    "are in, or goes on in it. Decide as this person would - by their nature, "
    "their faith, their pride and their fear, what they still feel for the other, "
    "and what ending it would cost them - not as a storyteller, and not by what "
    "would make the best tale. Many people in their place endure. They know only "
    "what is written below; take it as they understand it.\n"
    "Choose ONE act from the list of acts. \"reasoning\" is one or two plain "
    "sentences of their private thought, in the third person.\n"
    "Reply with JSON only: {\"reasoning\": \"...\", \"act\": \"...\"}")
MARRIAGE_FACTS = (
    "You are bound to {other} by {bond}. Of the wrongs done you in it, you know "
    "this: {wrongs}.")
MARRIAGE_BOND_WORDS = {"marriage": "marriage",
                       "patron_puts": "keeping them as your concubine",
                       "concubine_asks": "being their concubine"}
MARRIAGE_WRONG_WORDS = {
    "intimacy": "they lay with another",
    "plot_begun": "they plotted against you",
    "conspired": "they joined a plot against you",
    "pledged": "they pledged themselves to a plot against you",
    "poison": "they poisoned you",
    "assault": "they struck you",
    "kin_informant": "they spied on your house for their own kin",
    "co_wife": "they took another wife after you",
    "concubine_taken": "they took a concubine after you",
}
MARRIAGE_ROLE_WORDS = {"marriage": "your spouse",
                       "patron_puts": "your concubine",
                       "concubine_asks": "your patron"}
ACT_WORDS_MARRIAGE = {"end_marriage": "end the bond now, by the way your faith allows",
                      "endure": "go on as things are"}


def _marriage_sections(conn, cid, other, kind):
    """The user message's parts from fixed assembly and the placeholders above: WHO YOU ARE (the idle
    snapshot's own), WHAT HAS COME TO YOU (MARRIAGE_FACTS filled), THE PEOPLE IN IT (the feel line)."""
    from db import marriage_strain as ms
    nm = deeds.viewer_namer(conn, cid)(other) or "someone"
    wrongs = "; ".join(w for w in (MARRIAGE_WRONG_WORDS.get(g["kind"], "")
                                   for g in (ms.strain(conn, cid, other).get("grievances") or ())) if w)
    facts = MARRIAGE_FACTS.format(other=nm, bond=MARRIAGE_BOND_WORDS.get(kind, ""), wrongs=wrongs)
    return [("WHO YOU ARE", who_you_are(conn, cid)),
            ("WHAT HAS COME TO YOU", facts),
            ("THE PEOPLE IN IT", _feel_line(conn, cid, other, nm, MARRIAGE_ROLE_WORDS.get(kind, "")))]


def _build_marriage(conn, entry, now):
    from db import marriage_strain as ms
    p = entry["payload"]
    cid, other, kind = p["soul"], p["other"], p["kind"]
    if not enriched(conn, cid) or ms.eligible_now(conn, cid, other, kind) is None:
        return None                                    # the bond is gone, or nothing is owed any more
    if not MARRIAGE_SYSTEM:                            # no prompt written: the rules answer stands now
        ms.carry_out(conn, cid, other, kind, int(now) // 1440, int(p.get("week", 0)))
        return None
    acts = list(ACT_WORDS_MARRIAGE.items())
    user = compose(_marriage_sections(conn, cid, other, kind), [], acts)
    return {"system": MARRIAGE_SYSTEM, "user": user, "stances": [], "acts": acts, "nothing": "endure"}


def _apply_marriage(conn, entry, answer, live):
    from db import marriage_strain as ms
    p = entry["payload"]
    cid, other, kind = p["soul"], p["other"], p["kind"]
    minute = _minute(live, conn)
    if answer["act"] == "endure":
        return {"act": "endure", "by": "mind"}
    got = ms.carry_out(conn, cid, other, kind, int(minute) // 1440, int(p.get("week", 0)))
    got["by"] = "mind" if answer["act"] == "end_marriage" else "rules"
    return got


def _stale_marriage(conn, entry, now):
    from db import marriage_strain as ms
    p = entry["payload"]
    ms.carry_out(conn, p["soul"], p["other"], p["kind"], int(now) // 1440, int(p.get("week", 0)))


register("marriage", _build_marriage, _apply_marriage,
         key=lambda p: f"{p['soul']}|{p['other']}|{p['kind']}|{p.get('week', 0)}",
         on_stale=_stale_marriage, rules_if_silent=True)
