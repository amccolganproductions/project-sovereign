"""
pda_reaction.py - WHAT BYSTANDERS DO WHEN TWO PEOPLE ARE TENDER IN FRONT OF THEM (bf1107 U4).

The user (11-07): "People also don't seem to react to public displays of affection... I almost
wonder if people should get shy or angry or leave the room altogether (server decision) if
someone is being frisky in front of them. Right now, people have no shame about being frisky in
front of others, and other people in the room chat as if nothing untoward is going on."

THE MECHANIC.  When a kiss, an embrace, open intimacy (be_intimate) or the act (lie_together) is
begun - or the hold's nature RISES - in a room with awake bystanders, each bystander (a bounded
few) decides: 'unbothered', 'look_away' (shy, stays), 'displeasure' (says or shows it) or
'leave' (walks out and is held out for LEAVE_MIN minutes).  Hooks (one line each): handshake.settle
/ _settle_intimacy / _settle_lie_together and parley_turn's _romantic_sights loop call react();
a soul who ARRIVES in a room where a pair is in a tender hold calls on_arrival() (idle_engine
._end_goto arrived, and main's door-press line).

WHO IS ASKED.  eyeshot.who_sees (awake, in the room), minus the pair, the player, masked
placeholders, infants, anyone send_out._held_cids() holds (parley members, live scenes, errands,
searches, leads, follows, poses) and anyone under another's standing order.  Spouses, lovers and kin
of the pair are asked first.  At most MAX_CANDIDATES per event.

COST.  One event per (room, pair) per hour (a repeat at the same or a lower level is spent; a RISE
in level - kiss, embrace, intimate, coupling - is a new event).  The soul's OWN model is asked
(PDA_CHOICE_SYS) for at most MAX_MODEL_PER_EVENT bystanders, only while the lord is in the room,
the day's budget lasts, a model is up and no multi-person parley holds the model; every other
bystander gets the SERVER'S pick - a deterministic function of traits (Chaste/Lustful,
Shy/Gregarious, Wrathful/Calm, Zealous...), the faith's fervour, age, station and what the
bystander is to the pair (the same function is the fallback when the model fails or answers
badly).  THE TICK NEVER WAITS ON THE MODEL: a model decision runs in a background job (the
ruler_mind pattern: world_manager.background_job for the call, world_manager.writing for the
write) and applies itself when it answers; a restart mid-call just loses that one reaction (the
moment has passed; the cooldown is in memory too).

WHAT A REACTION DOES.  The DECISION goes to the decision ledger (db/decisions.py) with the model's
own `thought` as its reason (none when the server picked); the MEMORY is a third-person fact built
from data (who saw whom do what, where, and what the witness did) - never `thought`, never a
canned first-person line (79addba6).  'leave' walks the soul out the way send_out does (goto, the
immediate step, an order of origin 'pda_leave' so the castle pass does not snap her back).
A `line` is the model's own words and is said only when the model wrote one; there is no fixed
voice text anywhere here (narration - "X looks away" - may be fixed).

THE GUARD THAT STAYS: an openly bound pair is still not a DEED (eyeshot/deeds are untouched): the
bystanders' looks are a reaction to display, not an accusation.
"""
import json
import threading
import time
import zlib

# PROMPT (Opus, bf1107, user 11-07). No example lines (law).
PDA_CHOICE_SYS = (
    "You are one person in a medieval household in the year 1066, and in the room where you "
    "are, two people have just begun something tender or carnal in plain sight of you. The "
    "user message is JSON: who you are (name, sex, age, station, faith and how strictly you "
    "hold it, your traits and hidden traits), what you are doing, the two of them (name, sex, "
    "station, and what each is to you: kin, spouse, lord, rival, friend, stranger), what they "
    "are doing (a kiss, an embrace, open intimacy, or the act itself), whether they are "
    "married to each other, and the room (its name, whether it is a public hall or a private "
    "chamber, and who else is present).\n"
    "Decide how THIS person reacts, by their own nature, faith and station and by what the two "
    "of them are to them. A kiss between a married pair is a small thing to most folk; the act "
    "itself before the household is not. The devout, the chaste, the shy and the young are more "
    "easily shamed; the lustful, the bold and the worldly less so; a spouse, a jealous lover or "
    "close kin of either of them feels it most. Servants do not rebuke their lord to his face, "
    "though they may leave; a lord's equal or his churchman might. Most people in most rooms "
    "simply look elsewhere and carry on.\n"
    "Choose one reaction: 'unbothered' (you carry on as you were), 'look_away' (you avert your "
    "eyes, embarrassed, and stay), 'displeasure' (you make your disapproval plain where you "
    "stand), or 'leave' (you get up and leave the room).\n"
    "Reply STRICT JSON: {\"reaction\": \"unbothered\" | \"look_away\" | \"displeasure\" | "
    "\"leave\", \"line\": \"<only for displeasure or leave, and only if this person would "
    "say anything aloud: the few words they speak, in their own voice; otherwise empty>\", "
    "\"thought\": \"<one sentence in your own first person: what you think of what you "
    "saw>\"}."
)

# PROMPT (Opus, user 11-17: "there should be a reaction to nakedness, although maybe a lesser
# one"). ONE person bare in plain sight - the rung below a kiss. No example lines (law).
PDA_BARE_SYS = (
    "You are one person in a medieval household in the year 1066, and in the room where you "
    "are, someone is standing about stark naked in plain sight of you. The user message is "
    "JSON: who you are (name, sex, age, station, faith and how strictly you hold it, your "
    "traits and hidden traits), what you are doing, the naked one (name, sex, station, and "
    "what they are to you: kin, spouse, lord, rival, friend, stranger), and the room (its name, "
    "whether it is a public hall or a private chamber, and who else is present).\n"
    "Decide how THIS person reacts, by their own nature, faith and station and by what the "
    "naked one is to them. Bare skin is less than a carnal act: in a private chamber, among "
    "kin or servants who dress and bathe their betters, it is an everyday sight; in a hall it "
    "is unseemly, and the devout, the chaste, the shy and the young feel it most. Servants do "
    "not rebuke their lord to his face. Most people glance, look elsewhere and carry on.\n"
    "Choose one reaction: 'unbothered' (you carry on as you were), 'look_away' (you avert your "
    "eyes, embarrassed, and stay), 'displeasure' (you make your disapproval plain where you "
    "stand), or 'leave' (you get up and leave the room).\n"
    "Reply STRICT JSON: {\"reaction\": \"unbothered\" | \"look_away\" | \"displeasure\" | "
    "\"leave\", \"line\": \"<only for displeasure or leave, and only if this person would "
    "say anything aloud: the few words they speak, in their own voice; otherwise empty>\", "
    "\"thought\": \"<one sentence in your own first person: what you think of what you "
    "saw>\"}."
)

REACTIONS = ("unbothered", "look_away", "displeasure", "leave")

# what began -> how far along the ladder it is (a RISE is a new event)
LEVEL = {"kiss": 1, "embrace": 2, "intimate": 3, "be_intimate": 3,
         "coupling": 4, "lie_together": 4}
# BARE (user 11-17): one soul naked in plain sight - a SOLO event, below the pair's ladder
BARE = 0
BARE_MIN_AGE = 12              # a small child running bare is no one's affront
LEVEL_NAME = {0: "bare", 1: "kiss", 2: "embrace", 3: "intimate", 4: "coupling"}
# the payload's words for it (the prompt names a kiss, an embrace, open intimacy, the act itself)
LEVEL_WORDS = {0: "standing naked", 1: "a kiss", 2: "an embrace", 3: "open intimacy",
               4: "the act itself"}
# the memory's third-person phrase
LEVEL_FACT = {0: "naked", 1: "kissing", 2: "in an embrace", 3: "openly intimate",
              4: "lying together"}
NATURE_LEVEL = {"intimate": 3, "coupling": 4}

COOLDOWN_MIN = 60              # one event per (room, pair) per hour
LEAVE_MIN = 30                 # a soul who left stays out this long
MAX_CANDIDATES = 8
MAX_MODEL_PER_EVENT = 2
MAX_MODEL_PER_DAY = 24
MAX_NARRATION = 3              # lines the lord's screen gets per event
CALL_TIMEOUT_S = 20.0
MAX_LINE_CHARS = 200
MAX_THOUGHT_CHARS = 220

_LOCK = threading.Lock()
_EVENT = {}                    # (room, pair) -> (level, abs minute)
_REACTED = {}                  # (cid, pair) -> (level, abs minute)
_BUDGET = {"day": None, "n": 0}
_THREADS = []                  # the live model jobs (a probe joins them)


def reset():
    """A probe's clean slate."""
    with _LOCK:
        _EVENT.clear()
        _REACTED.clear()
        _BUDGET.update(day=None, n=0)
        del _THREADS[:]


def wait_idle(timeout=10.0):
    """Join the live model jobs (probes). -> True when none is left."""
    end = time.monotonic() + timeout
    while True:
        with _LOCK:
            live = [t for t in _THREADS if t.is_alive()]
            _THREADS[:] = live
        if not live:
            return True
        if time.monotonic() > end:
            return False
        live[0].join(0.1)


# ------------------------------------------------------------------ small reads

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _spent(table, key, level, now_min):
    """True when `key` already reacted at this level or a higher one inside the cooldown."""
    prev = table.get(key)
    if not prev:
        return False
    p_level, p_min = prev
    age = int(now_min) - int(p_min)
    return level <= p_level and 0 <= age < COOLDOWN_MIN


def _player_id(conn, player_id=None):
    if player_id:
        return player_id
    try:
        rows = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
                           "ORDER BY c.id LIMIT 1")
        return rows[0][0] if rows else None
    except Exception:
        return None


def model_available():
    """Is there a model to ask?  (The probe replaces this.)"""
    try:
        from db import post_engine
        return post_engine.model_client() is not None
    except Exception:
        return False


def _call_model(system, payload):
    """One short JSON decision from the bystander's model: the parsed dict, or None.  The probe
    replaces this function; never a live model in a probe."""
    try:
        from db import post_engine
        client = post_engine.model_client()
        if client is None:
            return None
        from llm_util import chat_json
        return chat_json(client, system, json.dumps(payload, ensure_ascii=False),
                         temperature=0.6, max_tokens=200, timeout=CALL_TIMEOUT_S)
    except Exception as exc:
        print(f"[pda] model call failed: {exc}")
        return None


def _multi_parley_hold():
    try:
        import tick_engine
        return bool(tick_engine._multi_parley_hold())
    except Exception:
        return False


def _facts(conn, cids):
    """{cid: {name, sex, noble, roles, traits, hidden, dob}} in one read."""
    ids = sorted({c for c in cids if c})
    out = {}
    if not ids:
        return out
    for cid, name, sex, noble, roles, vis, hid, dob in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.name, c.gender, coalesce(c.is_noble, false), c.roles, "
            "c.visible_traits, c.hidden_traits, c.dob ORDER BY c.id", {"ids": ids}):
        out[cid] = {"name": name or "someone", "sex": (sex or "").lower() or "unknown",
                    "noble": bool(noble), "roles": list(roles or []),
                    "traits": [str(t) for t in (vis or [])],
                    "hidden": [str(t) for t in (hid or [])], "dob": dob}
    return out


def _station(f):
    try:
        from db import outfit_store
        return str(outfit_store.station_of(bool(f["noble"]), f["roles"]))
    except Exception:
        return "noble" if f.get("noble") else "commoner"


def _station_rank(station):
    try:
        from db import posture
        return int(posture.STATION_RANK.get(station, 0))
    except Exception:
        return 0


def _count(conn, query, params):
    try:
        rows = _rows(conn, query, params)
        return int(rows[0][0] or 0) if rows else 0
    except Exception:
        return 0


def _relation(conn, cid, other, serves=None):
    """What `other` is to `cid`: spouse | lover | kin | lord | rival | friend | stranger."""
    try:
        from db import eyeshot
        if eyeshot.openly_bound(conn, cid, other):
            return "spouse"
    except Exception:
        pass
    p = {"a": cid, "b": other}
    if _count(conn, "MATCH (x:Character {id: $a})-[:IS_LOVER]-(y:Character {id: $b}) "
                    "RETURN count(*)", p):
        return "lover"
    if (_count(conn, "MATCH (x:Character {id: $a})-[:IS_PARENT_OF]-(y:Character {id: $b}) "
                     "RETURN count(*)", p)
            or _count(conn, "MATCH (x:Character {id: $a})<-[:IS_PARENT_OF]-(q:Character)"
                            "-[:IS_PARENT_OF]->(y:Character {id: $b}) RETURN count(*)", p)):
        return "kin"
    try:
        from db import lieges
        if lieges.liege_of(conn, cid) == other:
            return "lord"
    except Exception:
        pass
    if serves and serves.get(cid) == other:
        return "lord"
    if not _count(conn, "MATCH (x:Character {id: $a})-[:HAS_MET]-(y:Character {id: $b}) "
                        "RETURN count(*)", p):
        return "stranger"
    try:
        rows = _rows(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) "
                           "RETURN r.score", p)
        score = int(rows[0][0] or 0) if rows else 0
    except Exception:
        score = 0
    if score <= -25:
        return "rival"
    if score >= 25:
        return "friend"
    return "stranger"


def _faith(conn, cid):
    """(faith name, strictness word) - '' / 'ordinary' when unreadable."""
    try:
        from db import religion
        rid = religion.cached_faith(conn, cid)
        if not rid:
            return "", "ordinary"
        fervor = int(religion._fervor_of(conn, religion.catalog.resolve_id(rid)))
        word = "strict" if fervor >= 65 else "lax" if fervor < 35 else "ordinary"
        return str(religion.name_of(conn, rid)), word
    except Exception:
        return "", "ordinary"


def _age(dob, now_min):
    try:
        from db import drama_engine
        day = drama_engine.date_of_abs(now_min)
        return int(day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day)))
    except Exception:
        return None


def _room_facts(conn, room):
    try:
        from db import sneak_state
        name, role = sneak_state._room_facts(conn, room)
    except Exception:
        name, role = "", None
    try:
        from db import door_locks
        private = role in set(getattr(door_locks, "BARRED_KINDS", ()) or ()) or role == "loft"
    except Exception:
        private = False
    return name or "the room", bool(private)


# ------------------------------------------------------------------ the server's pick

_BASE_SHAME = {0: 0.3, 1: 0.12, 2: 0.28, 3: 0.62, 4: 0.9}


def _u(*parts):
    return (zlib.crc32("|".join(str(p) for p in parts).encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0


def server_pick(prof, level, married, private, pair, hour):
    """The deterministic reaction by traits, faith, age, station and relation.  `prof` is a
    candidate profile (see _profile).  -> 'unbothered' | 'look_away' | 'displeasure' | 'leave'."""
    traits = set(prof["traits"]) | set(prof["hidden"])
    rels = set(prof["relations"])
    shame = _BASE_SHAME.get(level, 0.3)
    if married:
        shame *= 0.4
    shame += 0.25 * ("Chaste" in traits) + 0.2 * ("Shy" in traits) + 0.1 * ("Zealous" in traits)
    shame -= 0.25 * ("Lustful" in traits) + 0.12 * ("Gregarious" in traits) \
        + 0.1 * ("Cynical" in traits)
    shame += {"strict": 0.12, "lax": -0.08}.get(prof["strictness"], 0.0)
    if prof["age"] is not None and prof["age"] < 16:
        shame += 0.2
    if level == BARE:
        # one soul bare: a spouse or lover sees their OWN partner (no jealousy - the pair's
        # spouse/lover terms are a third party's); kin is still kin (review B1)
        if rels & {"spouse", "lover"}:
            shame -= 0.4
        elif "kin" in rels:
            shame += 0.15
    else:
        if "spouse" in rels:
            shame += 0.35
        if "lover" in rels:
            shame += 0.25
        if "kin" in rels:
            shame += 0.3
    if private:
        shame -= 0.15           # a few in a chamber are almost party to it; a hall is a stage
    shame = max(0.02, min(0.97, shame))
    if _u(prof["cid"], pair, level, hour) >= shame:
        return "unbothered"
    # how it shows
    anger = 0.3 * ("Wrathful" in traits) - 0.2 * ("Calm" in traits) \
        + (0.0 if level == BARE else 0.3 * bool(rels & {"spouse", "kin", "lover"})) \
        + 0.1 * ("Brave" in traits) \
        - 0.1 * ("Humble" in traits) + 0.1 * ("Zealous" in traits)
    if prof["subordinate"]:
        anger = -1.0            # servants do not rebuke their lord to his face
    pull = 0.5 * shame + 0.2 * ("Shy" in traits) + 0.15 * ("Chaste" in traits) \
        + (0.2 if level >= 3 else 0.0) - (0.3 if level == BARE else 0.0)  # bare: rarely walk out
    look = 0.45 + 0.2 * ("Shy" in traits) - 0.1 * ("Wrathful" in traits)
    best = max((look, 0), (anger + 0.1, 1), (pull, 2))
    return ("look_away", "displeasure", "leave")[best[1]]


# ------------------------------------------------------------------ candidates and payloads

def _candidates(conn, room, a_cid, b_cid, locations, now_min, player_id, only=None,
                *, with_lord_sees=False):
    """[witness rows (eyeshot.who_sees shape)] who may be asked: awake, in the room, free.
    When `with_lord_sees=True`, returns `(cands, lord_sees)` using the same `who_sees` result."""
    from db import earshot as _ear_c, eyeshot, send_out
    if player_id and a_cid == player_id and _ear_c.current() is None:
        _mem_fn = None
        try:
            import mainref as _mr_c
            _m_c = _mr_c.live_main()
            if _m_c is not None:
                _mem_fn = lambda _m=_m_c: set(getattr(_m, "active_parley_members", None) or ())
        except Exception:
            _mem_fn = None
        with _ear_c.scope(conn, player_id, locations or {}, _mem_fn, cold=False):
            seen = eyeshot.who_sees(conn, room, a_cid, locations, now_min)
    else:
        seen = eyeshot.who_sees(conn, room, a_cid, locations, now_min)
    lord_sees = bool(player_id and (
        (player_id in (a_cid, b_cid) and (locations or {}).get(player_id) == room)
        or any(w.get("cid") == player_id for w in seen)
    ))
    held = set()
    try:
        held = set(send_out._held_cids() or ())
    except Exception:
        pass
    out = []
    for w in seen:
        cid = w["cid"]
        if (cid == b_cid or cid == player_id or w.get("role") == "player"
                or w.get("is_placeholder") or w.get("asleep")):
            continue
        if only is not None and cid != only:
            continue
        if cid in held and not (only is not None and cid == only):
            continue
        if (locations or {}).get(cid) != room and not w.get("on_street"):
            continue
        try:
            if send_out._under_a_standing_order(conn, cid, now_min):
                continue
        except Exception:
            pass
        try:
            from db import idle_engine as ie
            if ie._is_infant_cid(conn, cid, now_min):
                continue
        except Exception:
            pass
        if a_cid == b_cid:
            # BARE: a hidden sneaker's skin is not seen (review S4; the pair path is unchanged)
            try:
                from db import sneak_state
                if not sneak_state.visible_to(conn, cid, a_cid):
                    continue
            except Exception:
                pass
        out.append(w)
    return (out, lord_sees) if with_lord_sees else out


def _profiles(conn, cands, a_cid, b_cid, room, now_min):
    cids = [w["cid"] for w in cands]
    facts = _facts(conn, cids + [a_cid, b_cid])
    try:
        from db import valet_engine
        serves = dict(valet_engine.serves_pairs(conn) or {})
    except Exception:
        serves = {}
    st = {c: _station(f) for c, f in facts.items()}
    profs = []
    for w in cands:
        cid = w["cid"]
        f = facts.get(cid)
        if not f:
            continue
        rel = {x: _relation(conn, cid, x, serves) for x in (a_cid, b_cid)}
        rank = _station_rank(st.get(cid, ""))
        top = max(_station_rank(st.get(a_cid, "")), _station_rank(st.get(b_cid, "")))
        faith, strict = _faith(conn, cid)
        profs.append({
            "cid": cid, "name": f["name"], "sex": f["sex"], "station": st.get(cid, ""),
            "age": _age(f["dob"], now_min) if f.get("dob") else None,
            "traits": f["traits"], "hidden": f["hidden"], "faith": faith,
            "strictness": strict, "relation": rel, "relations": list(rel.values()),
            "subordinate": ("lord" in rel.values()) or (top - rank >= 2),
            "bound": bool({"spouse", "lover", "kin"} & set(rel.values())),
            "w": w})
    profs.sort(key=lambda p: (0 if p["bound"] else 1, p["cid"]))
    return profs, facts, st


def _payload(prof, facts, st, a_cid, b_cid, level, married, room_name, private, others):
    me = {"name": prof["name"], "sex": prof["sex"], "age": prof["age"],
          "station": prof["station"], "faith": prof["faith"],
          "faith_strictness": prof["strictness"], "traits": prof["traits"],
          "hidden_traits": prof["hidden"], "doing": "going about your business in the room"}
    room = {"name": room_name, "kind": "private chamber" if private else "public hall",
            "others_present": others}
    if level == BARE:
        f = facts.get(a_cid) or {"name": "someone", "sex": "unknown"}
        return {"you": me, "the_naked_one": {"name": f["name"], "sex": f["sex"],
                                             "station": st.get(a_cid, ""),
                                             "to_you": prof["relation"].get(a_cid, "stranger")},
                "room": room}
    pair = []
    for c in (a_cid, b_cid):
        f = facts.get(c) or {"name": "someone", "sex": "unknown"}
        pair.append({"name": f["name"], "sex": f["sex"], "station": st.get(c, ""),
                     "to_you": prof["relation"].get(c, "stranger")})
    return {"you": me, "the_two": pair, "they_are_doing": LEVEL_WORDS[level],
            "married_to_each_other": bool(married), "room": room}


def _valid(out):
    """(reaction, line, thought) from a model reply, or None when it names no legal reaction."""
    if not isinstance(out, dict):
        return None
    r = str(out.get("reaction") if out.get("reaction") is not None else "").strip().lower()
    if r not in REACTIONS:
        return None
    line = " ".join(str(out.get("line") or "").split())[:MAX_LINE_CHARS]
    if r not in ("displeasure", "leave"):
        line = ""
    thought = " ".join(str(out.get("thought") or "").split())[:MAX_THOUGHT_CHARS]
    return r, line, thought


# ------------------------------------------------------------------ applying a reaction

def _leave(conn, cid, name, room, locations, now_min):
    """The full exit sequence of send_out._send_out (goto, the immediate step, arrival, a held-out
    order) for a soul who is no one's servant to command: bf1107 U4.  -> destination name or None."""
    from db import idle_engine as ie
    from db import send_out
    dest, dest_name = send_out._exit_room(conn, cid, room, now_min, locations)
    if not dest:
        # Outdoors on a bare node with no building Structure to enter (S3.10):
        # disperse off the street rather than degrading to "no door she may use".
        try:
            from db import deed_menu as _dm_pda
            if _dm_pda.place_of(conn, room)["outdoor_node"]:
                ie._pop_room(conn, locations, cid)
                ie.mark_moved()
                n = ie._note(cid)
                n["next_after"] = max(int(n.get("next_after") or 0), now_min + LEAVE_MIN)
                return "away"
        except Exception:
            pass
        return None
    if not ie._room_struct(conn, dest):
        _ent = ie._structure_entrance(conn, dest, from_room=room)
        if _ent:
            dest = _ent
    if not ie._door_allows(conn, cid, dest, now_min, locations, from_room=room):
        return None
    began = ie._begin_goto(conn, "", cid, name, dest, dest_name, locations, now_min)
    if began != "goto:begin":
        return None
    g = ie._note(cid).get("goto")
    if g is not None:
        g["purpose"] = "sent_out"
    ie._set_room(conn, locations, cid, dest, arrival=False, now_min=now_min)
    ie.mark_moved()
    ie._end_goto(conn, cid, now_min, arrived=True, arrival_effects=False)
    try:
        from db import order_engine
        # her OWN word (by_cid = herself): it holds her out without being another's order
        order_engine.give_order(conn, cid, "goto", dest, dest_name, LEAVE_MIN, now_min,
                                by_cid=cid, origin="pda_leave")
    except Exception as exc:
        print(f"[pda] hold-out skipped for {cid}: {exc}")
    n = ie._note(cid)
    n["next_after"] = max(int(n.get("next_after") or 0), now_min + LEAVE_MIN)
    return dest_name or dest


def _narrate(lines, room, locations, player_id, *, lord_sees=None, lord_at=None):
    if not lines or not player_id:
        return
    if lord_sees is None:
        if (locations or {}).get(player_id) != room:
            return
    else:
        if not lord_sees:
            return
        if lord_at is not None and (locations or {}).get(player_id) != lord_at:
            return
    try:
        import tick_engine
        tick_engine.queue_ambient(lines[:MAX_NARRATION])
    except Exception as exc:
        print(f"[pda] narration skipped: {exc}")


def _apply(conn, M, locations, ev, prof, reaction, line, thought, source, now_min, narration):
    """One bystander's reaction, written.  Re-checks the world first: she may have moved or been
    taken by another engine while the model thought.  -> the reaction applied, or None."""
    cid, name, room = prof["cid"], prof["name"], ev["room"]
    here = (locations or {}).get(cid)
    if here != room and not ((prof.get("w") or {}).get("on_street")
                             and here and here == (prof.get("at_room") or here)):
        return None
    from db import decisions, send_out
    _where_name = ev.get("room_name")
    if here and here != room:
        _h_name, _ = _room_facts(conn, here)
        if _h_name:
            _where_name = _h_name
    place = send_out.the(_where_name) if _where_name else "the room"
    done = {"unbothered": "carried on", "look_away": "looked away",
            "displeasure": "showed displeasure", "leave": "left the room"}[reaction]
    if reaction == "leave" and ev.get("stay"):
        # she is being admitted to the lord's talk (a door press): she cannot walk out of it
        reaction, done = "displeasure", "showed displeasure"
    if reaction == "leave":
        try:
            held = send_out._held_cids()
        except Exception:
            held = set()
        in_parley = False
        try:
            from db import idle_engine as ie
            in_parley = cid in ie._parley_members()
        except Exception:
            pass
        if (cid in held and not ev.get("arrival")) or in_parley:
            reaction, done = "look_away", "looked away"      # someone else holds her feet now
        else:
            dest = _leave(conn, cid, name, (locations or {}).get(cid) or room, locations, now_min)
            if not dest:
                reaction, done = "look_away", "looked away"  # no door she may use
    # who was seen, as the decision and the memory name them (one soul when bare)
    _bare = ev["level"] == BARE
    seen = (f"{ev['a_name']} {LEVEL_FACT[ev['level']]}" if _bare
            else f"{ev['a_name']} and {ev['b_name']} {LEVEL_FACT[ev['level']]}")
    # the DECISION: data, with the model's own reason when a model chose
    try:
        decisions.record(conn, cid, "reacted_to_nakedness" if _bare else "reacted_to_affection",
                         {"saw": seen,
                          "where": _where_name or "the room", "did": done},
                         reason=thought if source == "model" else "")
    except Exception as exc:
        print(f"[pda] decision not kept for {cid}: {exc}")
    # the MEMORY: a third-person fact from data
    try:
        text = (f"{'Walked in on' if ev.get('arrival') else 'Saw'} {seen} in {place}; "
                f"{done}.")
        send_out._write_memory(conn, cid, text, now_min, "pda", long_term=False, importance=4)
    except Exception as exc:
        print(f"[pda] memory not written for {cid}: {exc}")
    lines = []
    if reaction == "look_away":
        lines.append(f"{name} looks away.")
    elif reaction == "displeasure":
        lines.append(f'{name} says: "{line}"' if line else f"{name} frowns.")
    elif reaction == "leave":
        if line:
            lines.append(f'{name} says: "{line}"')
        lines.append(send_out.WITHDRAWS_LINE.format(name=name, place=place))
    if line and reaction in ("displeasure", "leave") and M is not None:
        try:                                    # the room hears her, and can speak to it
            from db import eyeshot
            _tell_locs = ({**(locations or {}), cid: here} if here else locations)
            eyeshot.tell_the_room(conn, M, here or room, cid, name,
                                  f'*{name} says, "{line}"*',
                                  _tell_locs, now_min, unless_heard=True)
        except Exception as exc:
            print(f"[pda] the room's hearing skipped: {exc}")
    narration.extend(lines)
    print(f"[pda] {name}: {reaction} ({source}) at {seen}")
    return reaction


def _finish(conn, M, locations, ev, prof, picked, source, now_min, player_id):
    """Apply one picked reaction on a thread holding no other writer; narrate it."""
    narration = []
    r, line, thought = picked
    _apply(conn, M, locations, ev, prof, r, line, thought, source, now_min, narration)
    _narrate(narration, ev["room"], locations, player_id,
             lord_sees=ev.get("lord_sees"), lord_at=ev.get("lord_at"))


def _model_job(conn, M, locations, ev, prof, payload, fallback, now_min, player_id):
    """The background half: ONE model call with no world writer held, then the reaction is
    written inside a write section.  A bad or missing answer is the server's pick."""
    out = None
    try:
        import world_manager
        with world_manager.background_job("pda_reaction") as ok:
            if ok:
                out = _call_model(PDA_BARE_SYS if ev["level"] == BARE else PDA_CHOICE_SYS,
                                  payload)
    except Exception as exc:
        print(f"[pda] job failed: {exc}")
    picked, source = _valid(out), "model"
    if picked is None:
        picked, source = (fallback, "", ""), "server"
    try:
        import world_manager
        with world_manager.writing("pda_reaction") as ok:
            if ok:
                live = world_manager.live_conn(conn)
                _finish(live, M, locations, ev, prof, picked, source, now_min, player_id)
    except Exception as exc:
        print(f"[pda] reaction not applied for {prof['name']}: {exc}")


# ------------------------------------------------------------------ the entry points

def _run(conn, a_cid, b_cid, room, level, now_min, locations, player_id, M, only=None,
         arrival=False, stay=False):
    """The shared body of react() and on_arrival().  -> {"asked", "server", "skipped"}."""
    res = {"asked": 0, "server": 0, "candidates": 0}
    pair = tuple(sorted((a_cid, b_cid)))
    cands, lord_sees = _candidates(
        conn, room, a_cid, b_cid, locations, now_min, player_id, only=only,
        with_lord_sees=True)
    cands = [w for w in cands if not _spent(_REACTED, (w["cid"], pair), level, now_min)]
    if not cands:
        return res
    profs, facts, st = _profiles(conn, cands, a_cid, b_cid, room, now_min)
    profs = profs[:MAX_CANDIDATES]
    res["candidates"] = len(profs)
    if not profs:
        return res
    from db import eyeshot
    married = (level != BARE) and eyeshot.openly_bound(conn, a_cid, b_cid)
    room_name, private = _room_facts(conn, room)
    ev = {"room": room, "room_name": room_name, "level": level, "arrival": arrival,
          "stay": stay, "lord_sees": lord_sees,
          "lord_at": (locations or {}).get(player_id) if player_id else None,
          "a_name": (facts.get(a_cid) or {}).get("name", "someone"),
          "b_name": (facts.get(b_cid) or {}).get("name", "someone")}
    hour = (int(now_min) % 1440) // 60
    day = int(now_min) // 1440
    ask = (not _multi_parley_hold() and lord_sees and model_available())
    with _LOCK:
        if _BUDGET["day"] != day:
            _BUDGET.update(day=day, n=0)
    names = [p["name"] for p in profs]
    sync_narration = []
    for prof in profs:
        prof["at_room"] = (locations or {}).get(prof["cid"])
        _REACTED[(prof["cid"], pair)] = (level, int(now_min))
        fallback = server_pick(prof, level, married, private, pair, hour)
        if ask and res["asked"] < MAX_MODEL_PER_EVENT:
            with _LOCK:
                room_left = _BUDGET["n"] < MAX_MODEL_PER_DAY
                if room_left:
                    _BUDGET["n"] += 1
            if room_left:
                payload = _payload(prof, facts, st, a_cid, b_cid, level, married, room_name,
                                   private, [n for n in names if n != prof["name"]][:8])
                # (P1c review) the job tells the room what she said: it runs in this thread's
                # context, so a kiss in the lord's street reaches his earshot, not the town
                import contextvars
                t = threading.Thread(
                    target=contextvars.copy_context().run, name="pda-reaction",
                    args=(_model_job, conn, M, locations, ev, prof, payload, fallback,
                          now_min, player_id),
                    daemon=True)
                with _LOCK:
                    _THREADS.append(t)
                t.start()
                res["asked"] += 1
                continue
        _apply(conn, M, locations, ev, prof, fallback, "", "", "server", now_min,
               sync_narration)
        res["server"] += 1
    _narrate(sync_narration, room, locations, player_id, lord_sees=lord_sees)
    return res


def react(conn, a_cid, b_cid, what, now_min, *, locations, player_id=None, M=None):
    """A kiss / embrace / be_intimate / lie_together was begun (or its nature rose) between
    `a_cid` and `b_cid` in a room: the awake bystanders react.  `what` is a LEVEL key; a kiss or
    embrace between a pair whose hold is already intimate or coupled reads at that level.
    Never raises.  -> {"asked", "server", "candidates"} (all zero when nothing was done)."""
    res = {"asked": 0, "server": 0, "candidates": 0}
    try:
        level = LEVEL.get(str(what or ""))
        if not level or not a_cid or not b_cid or a_cid == b_cid or not locations:
            return res
        room = locations.get(a_cid)
        if not room or locations.get(b_cid) != room:
            return res
        try:
            from db import idle_engine as ie
            level = max(level, NATURE_LEVEL.get((ie._held_poses.get(a_cid) or {}).get("nature"), 0))
        except Exception:
            pass
        now_min = int(now_min)
        pair = tuple(sorted((a_cid, b_cid)))
        with _LOCK:
            if _spent(_EVENT, (room, pair), level, now_min):
                return res
            _EVENT[(room, pair)] = (level, now_min)
        if M is None:
            try:
                import mainref
                M = mainref.live_main()
            except Exception:
                M = None
        return _run(conn, a_cid, b_cid, room, level, now_min, locations,
                    _player_id(conn, player_id), M)
    except Exception as exc:
        print(f"[pda] reaction skipped: {exc}")
        return res


def _naked_ones(conn, cids, room, now_min):
    """The souls of `cids` stark naked (not merely in underthings) and SEEN so: not in pitch dark
    (dressing.bare_clauses), awake, and past BARE_MIN_AGE."""
    from db import dressing
    import dialogue_dynamic_prompts as ddp
    bare = [c for c, cl in dressing.bare_clauses(conn, list(cids), room_id=room).items()
            if cl == ddp.DYN_BODIES_NAKED]
    if not bare:
        return []
    facts = _facts(conn, bare)
    from db import verb_law
    out = []
    for c in bare:
        dob = (facts.get(c) or {}).get("dob")
        age = _age(dob, now_min) if dob else None
        if age is not None and age < BARE_MIN_AGE:
            continue
        if verb_law._asleep(conn, c, now_min):
            continue
        out.append(c)
    return sorted(out)


def react_bare(conn, cid, now_min, *, locations, player_id=None, M=None):
    """`cid` is stark naked in plain sight - just stripped there, or just walked in bare: the
    awake bystanders react, the rung below a kiss (user 11-17). Never raises.
    -> {"asked", "server", "candidates"}."""
    res = {"asked": 0, "server": 0, "candidates": 0}
    try:
        room = (locations or {}).get(cid)
        if not cid or not room:
            return res
        now_min = int(now_min)
        if not _naked_ones(conn, [cid], room, now_min):
            return res
        key = (room, (cid, cid))
        with _LOCK:
            if _spent(_EVENT, key, BARE, now_min):
                return res
        if M is None:
            try:
                import mainref
                M = mainref.live_main()
            except Exception:
                M = None
        res = _run(conn, cid, cid, room, BARE, now_min, locations,
                   _player_id(conn, player_id), M)
        # the hour is spent only when someone SAW it - an empty room spends nothing (review B2)
        if res.get("candidates"):
            with _LOCK:
                _EVENT[key] = (BARE, now_min)
        return res
    except Exception as exc:
        print(f"[pda] bare reaction skipped: {exc}")
        return res


def on_arrival(conn, cid, now_min, *, locations=None, player_id=None, M=None, stay=False):
    """`cid` has just walked (or burst) into a room: if a pair there is in a tender hold, she
    SEES it - the same witness path, for her alone (D-DOOR-3, bf1107).  A soul already in the
    lord's parley is not asked to leave, only to see and remember.  Never raises."""
    res = {"asked": 0, "server": 0, "candidates": 0}
    try:
        if M is None:
            try:
                import mainref
                M = mainref.live_main()
            except Exception:
                M = None
        if locations is None:
            locations = getattr(M, "character_locations", None)
        room = (locations or {}).get(cid)
        if not room:
            return res
        from db import idle_engine as ie
        best = None
        for a, e in list(ie._held_poses.items()):
            # a lie_beside / be_intimate / lie_together hold carries its
            # weight in `nature`, not its verb (BC R2): seen as well
            if (e.get("verb") not in ("kiss", "embrace")
                    and e.get("nature") not in NATURE_LEVEL) or a == cid:
                continue
            partners = [p for p in (e.get("partners") or ()) if p != cid]
            if not partners or (locations or {}).get(a) != room \
                    or (locations or {}).get(partners[0]) != room:
                continue
            level = max(LEVEL.get(e["verb"], 1), NATURE_LEVEL.get(e.get("nature"), 0))
            if best is None or level > best[0]:
                best = (level, a, partners[0])
        if best is None:
            # nobody tender here - but someone stark naked is seen too (user 11-17).
            # One query, light read only when someone is bare (dressing.bare_clauses, review S2)
            others = [c for c, r in (locations or {}).items() if r == room and c != cid]
            naked = _naked_ones(conn, others, room, int(now_min)) if others else []
            if not naked:
                return res
            return _run(conn, naked[0], naked[0], room, BARE, int(now_min), locations,
                        _player_id(conn, player_id), M, only=cid, arrival=True, stay=stay)
        level, a, b = best
        return _run(conn, a, b, room, level, int(now_min), locations,
                    _player_id(conn, player_id), M, only=cid, arrival=True, stay=stay)
    except Exception as exc:
        print(f"[pda] arrival skipped: {exc}")
        return res
