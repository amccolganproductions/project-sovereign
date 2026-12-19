"""feel() — the one door through which the world moves a soul's inner state.

Before this module, mood was set ONLY by the dialogue model's own [mood:x]
bracket and stress barely moved at all: nothing that HAPPENED to a person —
a betrayal witnessed, kin dead, keys taken away, a reproach across the room —
could make them feel anything. Every engine now routes inner-state changes
through feel(), which:

  1. bumps stress (clamped 0..100) on the Character node,
  2. sets the transient mood when the caller owns the mood dict
     (main.character_moods — in-process, like everything mood),
  3. and checks the BREAKING POINT: at 100 the soul comes apart, in the
     manner the dice pick and their sheet describes.

The other half is the DRAIN. A system that only fills the bar is a misery
generator: daily_decay() bleeds stress off with sleep (faster for sunny
souls, slower for bleak ones — hidden outlook at work), and the idle engine's
`unwind` intent (soul M5) lets a strained soul spend hours on relief.

THE BREAKING POINT. At stress 100 a d100 — seeded per (soul, day), weighted
by traits — picks HOW this person shatters:

    weep      they come apart where they stand
    freeze    they go somewhere very quiet inside
    flee      they must be anywhere but here (a real room move)
    strike    the rage gets out (mood pins angry; the scene carries it)
    confess   the weight of what they hide pours out of them
    collapse  the body gives way (a real sickbed, lifecycle's sick_until_day)

The break SPENDS the stress (down to BREAK_SPENT) — a soul who has shattered
is emptied, not still boiling — writes a first-person memory of it, and holds
a cooldown so one bad week cannot chain-shatter a person. Lasting change (a
trait flip, a condition surfacing) is deliberately NOT implemented: it is the
one irreversible mechanic in this epic and ships only behind its own knob,
after a soak. The unravelling sheet's `breaking` line supplies the prose; the
mechanics here only route consequences.
"""

import random
import zlib

BREAK_AT = 100
BREAK_SPENT = 55          # what the bar reads after the storm has passed
BREAK_COOLDOWN_DAYS = 5   # one shattering per soul per stretch
SICK_DAYS = 2             # a collapse is a real sickbed

# The DAILY CAP, both directions. Every stress mover routes through feel(),
# so one ledger governs them all: a soul's net movement via feel() is
# clamped to ±DAILY_FEEL_CAP per calendar day. Without it, five hostile
# conversations in an afternoon pump a soul straight to a break (each
# Reckoning honestly awards up to ±20), and five warm ones farm the bar
# back to zero — a day should be able to WOUND a person or EASE them, not
# remake them. Hounding someone to their breaking point now takes days of
# sustained cruelty, which is exactly the story that deserves it. Nightly
# decay and the break's own spend run OUTSIDE feel(), so sleep and the
# shatter itself are never budgeted. In-process (a restart forgives the
# day — acceptable fuzz for a griefing guard, not a physics law).
DAILY_FEEL_CAP = 35
_day_ledger = {}   # (cid, day_ord) -> signed net applied via feel() today
_ledger_day = [0]  # current day, so stale entries drop as the world turns

_ALTERS = [
    "ALTER TABLE Character ADD last_break_day INT64 DEFAULT 0",
]


def configure(conn):
    for stmt in _ALTERS:
        try:
            conn.execute(stmt)
        except Exception:
            pass


# --- The break modes ---------------------------------------------------------
# Base weight, plus per-trait leans: the dice decide, but WHO you are loads
# them. A Wrathful soul tends to strike; a Craven one to flee; a soul heavy
# with a hidden deed tends to confess it.
_MODES = ("weep", "freeze", "flee", "strike", "confess", "collapse")
_BASE_W = {"weep": 3, "freeze": 3, "flee": 3, "strike": 2, "confess": 1,
           "collapse": 1}
_TRAIT_LEANS = {
    "Wrathful": {"strike": 5}, "Vengeful": {"strike": 3},
    "Craven": {"flee": 5}, "Shy": {"freeze": 4},
    "Calm": {"freeze": 3}, "Patient": {"freeze": 2},
    "Compassionate": {"weep": 3}, "Gregarious": {"weep": 2},
    "Frail": {"collapse": 4}, "Drunkard": {"collapse": 2},
    "Honest": {"confess": 3}, "Zealous": {"confess": 2},
}

_MODE_MEMORY = {
    "weep": "I broke. It all came out of me at once and I could not stop it; "
            "whoever saw me, saw me.",
    "freeze": "Something in me shut like a door. I stood there and was not "
              "truly there at all.",
    "flee": "I could not be in that place one breath longer. I walked out "
            "with no thought of where.",
    "strike": "The anger got out of me at last, and I did not choose what "
              "it did.",
    "confess": "It all came pouring out of me — the thing I have carried. "
               "I said it aloud, and I cannot unsay it.",
    "collapse": "My legs went from under me. The world greyed, and they "
                "carried me to a bed.",
}
_MODE_MOOD = {"weep": "sad", "freeze": "uneasy", "flee": "afraid",
              "strike": "angry", "confess": "uneasy", "collapse": "sad"}


def _pick_mode(conn, cid, day_ord):
    row = conn.execute(
        "MATCH (c:Character {id: $id}) RETURN c.visible_traits, "
        "c.hidden_traits, c.physical_traits", {"id": cid})
    vis, hid, phys = (row.get_next() if row.has_next() else ([], [], []))
    traits = set(vis or []) | set(hid or []) | set(phys or [])
    weights = dict(_BASE_W)
    for t in traits:
        for mode, w in _TRAIT_LEANS.get(t, {}).items():
            weights[mode] = weights.get(mode, 0) + w
    # A soul with a true hidden deed carries more to confess.
    if set(hid or []) - {"ADHD", "Autistic", "Sociopath", "Psychopath",
                         "Narcissist", "Bipolar", "Borderline",
                         "Obsessive-Compulsive", "Schizoid",
                         "Paranoid Personality"}:
        weights["confess"] = weights.get("confess", 0) + 3
    rng = random.Random(zlib.crc32(f"break:{cid}:{day_ord}".encode()))
    total = sum(weights.values())
    roll = rng.uniform(0, total)
    acc = 0
    for mode in _MODES:
        acc += weights.get(mode, 0)
        if roll < acc:
            return mode
    return "weep"


def _adjacent_room(conn, room_id, cid=None, now_min=None, locations=None):
    if not room_id:
        return None
    row = conn.execute(
        "MATCH (:LocationNode {id: $id})-[c:CONNECTS_TO]->(o:LocationNode) "
        "WHERE coalesce(c.locked, false) = false AND o.type = 'Room' "
        "RETURN o.id ORDER BY o.id LIMIT 4",
        {"id": room_id})
    opts = []
    while row.has_next():
        opts.append(row.get_next()[0])
    if cid is not None and now_min is not None and locations is not None and opts:
        try:
            from db import idle_engine as ie
            opts = [o for o in opts if ie._door_allows(conn, cid, o, now_min, locations)]
        except Exception:
            pass
    return random.choice(opts) if opts else None


def _write_memory(conn, cid, text, day, minute):
    mid = f"mem_break_{cid}_{day.toordinal()}"
    if conn.execute("MATCH (m:MemoryNode {id: $id}) RETURN m.id",
                    {"id": mid}).has_next():
        return
    conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
        "memory_type: 'long_term', current_date: $d, current_time: $t, "
        "importance: 9, emotional_resonance: 9, moments: '', deed_id: ''})",
        {"id": mid, "s": text, "d": day, "t": minute})
    conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                 "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": cid, "m": mid})


_WITNESS_TEXT = {
    "weep": ("{name} broke down weeping before the room and could not stop.", "{tok} broke down weeping in front of the hall."),
    "freeze": ("{name} went wholly still and blank, shut away from the room.", "{tok} froze and went wholly blank in front of the hall."),
    "collapse": ("{name} collapsed where they stood and had to be carried to a bed.", "{tok} collapsed in front of the hall and had to be carried to a bed."),
}

def _write_witness_memory(conn, wit_cid, subj_cid, text, day, minute, room_id=""):
    mid = f"mem_break_wit_{subj_cid}_{wit_cid}_{day.toordinal()}"
    if conn.execute("MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": mid}).has_next(): return
    conn.execute("CREATE (m:MemoryNode {id: $id, subjective_summary: $s, memory_type: 'long_term', current_date: $d, current_time: $t, importance: 7, emotional_resonance: 7, moments: '', deed_id: ''})", {"id": mid, "s": str(text or ""), "d": day, "t": int(minute or 0)})
    conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}), (a:Character {id: $a}) CREATE (c)-[:HAS_MEMORY]->(m), (m)-[:ABOUT_CHARACTER]->(a)", {"c": wit_cid, "m": mid, "a": subj_cid})
    if room_id:
        try: conn.execute("MATCH (m:MemoryNode {id: $m}), (l:LocationNode {id: $l}) CREATE (m)-[:OCCURRED_AT]->(l)", {"m": mid, "l": room_id})
        except Exception: pass

def _room_peers(conn, cid, locations=None):
    room_id = locations.get(cid) if locations is not None else None
    if not room_id:
        r = conn.execute("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
        room_id = r.get_next()[0] if r.has_next() else ""
    if not room_id: return "", []
    if locations is not None:
        cand = sorted(oc for oc, rm in locations.items() if rm == room_id and oc and oc != cid)
        if not cand: return room_id, []
        rows = conn.execute("MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles, c.dob ORDER BY c.id", {"ids": cand})
    else:
        rows = conn.execute("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) WHERE c.id <> $id AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles, c.dob ORDER BY c.id", {"r": room_id, "id": cid})
    out = []
    while rows.has_next():
        pcid, pnm, proles, pdob = rows.get_next()
        out.append({"id": pcid, "name": pnm or "someone", "roles": list(proles or ()), "dob": pdob})
    return room_id, out

def _break_consequences(conn, cid, name, mode, day, now_min, locations):
    """Real room-level consequences when `cid` shatters with witnesses present."""
    try: room_id, peers = _room_peers(conn, cid, locations)
    except Exception: return
    if not peers: return
    pr = conn.execute("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
    pid, peer_ids, minute = (pr.get_next()[0] if pr.has_next() else ""), {p["id"] for p in peers}, int(now_min) % 1440
    if mode == "confess":
        try:
            from db import deeds, deed_record, word
            has_wc, cands = deeds.has_word_cols(conn), []
            for d in deeds.deeds_of(conn, cid, roles=("actor",), limit=None, whole=True):
                if d.get("rumour") or d.get("absolved") or deeds.blameless(d) or not deeds.is_shameful(d): continue
                if has_wc and (sr := conn.execute("MATCH (:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) WHERE coalesce(r.hush_how, '') = 'seal' RETURN count(r)", {"d": d["id"]})).has_next() and int(sr.get_next()[0] or 0) > 0: continue
                krows = deeds.knowers_all(conn, d["id"])
                if any(via == "moot" for _, via, _ in krows): continue
                if (fresh := [p for p in peers if p["id"] not in {c for c, _, _ in krows}]):
                    cands.append(((-int(d.get("severity") or 0), -int(d.get("minute") or 0), d["id"]), d, fresh))
            if cands:
                _, chosen, fresh = sorted(cands, key=lambda x: x[0])[0]
                if any([deeds.learn(conn, p["id"], chosen["id"], "confessed", minute=int(now_min), source=cid) for p in fresh]) and pid and cid != pid and pid not in peer_ids:
                    what = deed_record.render(chosen, deeds.involved(conn, chosen["id"]), nm=deeds.viewer_namer(conn, pid), viewer=pid, secret_ok=True) or (chosen.get("kind") or "a misdeed").replace("_", " ")
                    word.send_word(conn, facts=[f"{word.tok(cid)} broke down and confessed aloud to {what}."], subjects=[cid], origin_id=room_id, scope=word.HOUSEHOLD, kind="deed_report", at_minute=int(now_min), room_id=room_id, deed_id=chosen["id"])
        except Exception as exc: print(f"[affect] break confess skipped: {exc}")
    elif mode == "strike":
        try:
            from db import deeds, word
            adults = [p for p in peers if (day.year - p["dob"].year - ((day.month, day.day) < (p["dob"].month, p["dob"].day)) >= 16 if p.get("dob") is not None else not ({"Child", "Infant"} & set(p["roles"])))]
            if adults:
                ranked = []
                for p in adults:
                    rv = conn.execute("MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) RETURN count(*)", {"a": cid, "b": p["id"]})
                    op_r = conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": cid, "b": p["id"]})
                    ranked.append(((0 if (rv.has_next() and rv.get_next()[0]) else 1, int(op_r.get_next()[0] or 0) if op_r.has_next() else 0, 1 if "Player" in p["roles"] else 0, p["id"]), p))
                tgt = sorted(ranked, key=lambda x: x[0])[0][1]
                did = deeds.record(conn, "assault", cid, victim_id=tgt["id"], place_id=room_id, minute=int(now_min), witnesses=[p["id"] for p in peers])
                for p in peers[:8]: _write_witness_memory(conn, p["id"], cid, f"{name} lost control and struck {tgt['name']} in front of us.", day, minute, room_id=room_id)
                if did and pid and cid != pid and pid not in peer_ids:
                    word.send_word(conn, facts=[f"{word.tok(cid)} snapped and struck {word.tok(tgt['id'])} in front of witnesses."], subjects=[cid, tgt["id"]], origin_id=room_id, scope=word.HOUSEHOLD, kind="deed_report", at_minute=int(now_min), room_id=room_id, deed_id=did)
        except Exception as exc: print(f"[affect] break strike skipped: {exc}")
    elif mode in _WITNESS_TEXT:
        try:
            mem_t, word_t = _WITNESS_TEXT[mode]
            for p in peers[:8]: _write_witness_memory(conn, p["id"], cid, mem_t.format(name=name), day, minute, room_id=room_id)
            if pid and cid != pid and pid not in peer_ids:
                cr = conn.execute("MATCH (c:Character {id: $id}) RETURN coalesce(c.council_of, '')", {"id": cid})
                from db import kin as _kin_b, word
                if (cr.has_next() and cr.get_next()[0] == pid) or (cid in _kin_b.close_kin(conn, pid)):
                    word.send_word(conn, facts=[word_t.format(tok=word.tok(cid))], subjects=[cid], origin_id=room_id, scope=word.HOUSEHOLD, kind="breaking_point", at_minute=int(now_min), room_id=room_id)
        except Exception as exc: print(f"[affect] break witness skipped: {exc}")

def recently_broken(conn, cid, day_ord=None, window=2):
    """True when `cid` broke under strain within `window` game days of `day_ord`."""
    if conn is None or not cid: return False
    try:
        from db import outfit_store as _os_rb
        if not _os_rb.has_column(conn, "Character", "last_break_day"): return False
        if day_ord is None:
            from db import drama_engine as _de_rb
            day_ord = int(_de_rb.now_abs(conn) or 0) // 1440
        row = conn.execute("MATCH (c:Character {id: $id}) RETURN coalesce(c.last_break_day, 0)", {"id": cid})
        last_day = int(row.get_next()[0] or 0) if row.has_next() else 0
        return bool(last_day > 0 and 0 <= int(day_ord) - last_day <= int(window))
    except Exception: return False

def recent_break_cue(conn, cid, day_ord=None, window=2):
    """1 compact volatile parley cue when `cid` shattered within `window` days, else ''."""
    if not recently_broken(conn, cid, day_ord=day_ord, window=window): return ""
    import dialogue_dynamic_ext as _ddx_rb
    return _ddx_rb.DYN_RECENT_BREAK


def break_soul(conn, cid, *, moods=None, locations=None, now_min=None,
               tag="affect", mode=None):
    """The breaking point. Returns the mode fired, or None on cooldown."""
    try:
        from db import needs as _needs
        if getattr(_needs, "SPAN_SUSPEND", False):
            return None
    except Exception:
        pass
    from db import drama_engine as de
    configure(conn)
    now_min = now_min if now_min is not None else de.now_abs(conn)
    day = de.date_of_abs(now_min)
    row = conn.execute(
        "MATCH (c:Character {id: $id}) RETURN coalesce(c.last_break_day, 0), "
        "c.name", {"id": cid})
    if not row.has_next():
        return None
    last_day, name = row.get_next()
    if day.toordinal() - (last_day or 0) < BREAK_COOLDOWN_DAYS:
        return None  # one shattering per stretch; the bar just sits at 100

    mode = mode if mode in _MODES else _pick_mode(conn, cid, day.toordinal())
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.stress = $s, "
        "c.last_break_day = $d",
        {"id": cid, "s": BREAK_SPENT, "d": day.toordinal()})
    if moods is not None:
        moods[cid] = _MODE_MOOD[mode]
    _write_memory(conn, cid, _MODE_MEMORY[mode], day, now_min % 1440)
    _break_consequences(conn, cid, name, mode, day, now_min, locations)

    if mode == "collapse":
        # A real sickbed: conditions owns the progression and recovery.
        try:
            from db import conditions as _conditions
            _conditions.add(
                conn, cid, "sickness", 3, int(now_min),
                source="collapse", detail="nervous collapse",
            )
        except Exception:
            pass
    elif mode == "flee" and locations is not None:
        # One legal step through an adjoining door the panic opens; stays a placement if unbarred.
        from db import idle_engine as ie
        cur = locations.get(cid)
        nxt = _adjacent_room(conn, cur, cid=cid, now_min=now_min, locations=locations)
        if nxt and ie._door_allows(conn, cid, nxt, now_min, locations):
            locations[cid] = nxt

    print(f"[{tag}] {name} BREAKS ({mode}) — stress spent to {BREAK_SPENT}")
    return mode


def _budgeted(cid, day_ord, want):
    """Clamp a feel() delta so the day's NET movement stays within the cap.
    Returns the allowed delta (same sign as want, possibly 0)."""
    if day_ord != _ledger_day[0]:
        _day_ledger.clear()
        _ledger_day[0] = day_ord
    used = _day_ledger.get(cid, 0)
    allowed = max(-DAILY_FEEL_CAP, min(DAILY_FEEL_CAP, used + want)) - used
    if allowed:
        _day_ledger[cid] = used + allowed
    return allowed


# --- The one door ------------------------------------------------------------
def feel(conn, cid, *, stress=0, mood=None, moods=None, locations=None,
         now_min=None, why="", tag="affect", grave=False):
    """Move a soul's inner state. Returns the new stress value.

    stress: signed bump, clamped 0..100 AND by the daily cap. mood: a
    CANONICAL_MOODS word, set into `moods` (main.character_moods) when the
    caller owns it. The breaking point fires here, so ANY lane that fills
    the bar can shatter a person.

    grave=True bypasses the daily cap — for SINGULAR catastrophes (kin
    dead, a public doom, outlawry) that no anti-farming budget should mute.
    The Reckoning, stings, brooding and relief all stay capped: those are
    the repeatable lanes the cap exists for.
    """
    if stress and not grave:
        try:
            from db import drama_engine as _de
            _nm = now_min if now_min is not None else _de.now_abs(conn)
            _want = int(stress)
            stress = _budgeted(cid, _nm // 1440, _want)
            if stress != _want:
                print(f"[{tag}] {cid[:8]} daily cap: {_want:+d} -> {stress:+d}")
        except Exception:
            stress = int(stress or 0)   # no clock, no cap — never block a feel
    row = conn.execute("MATCH (c:Character {id: $id}) RETURN c.stress",
                       {"id": cid})
    if not row.has_next():
        return None
    cur = row.get_next()[0] or 0
    new = max(0, min(100, int(cur) + int(stress or 0)))
    if new != cur:
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = $s",
                     {"id": cid, "s": new})
        if why:
            print(f"[{tag}] {cid[:8]} stress {cur} -> {new} ({why})")
    if mood and moods is not None:
        moods[cid] = mood
        # An event-mood is EARNED — it re-stamps the inertia clock, so the
        # next conversational [mood:x] cannot immediately talk it away.
        try:
            import main as _m
            from db import drama_engine as _de
            _m.character_mood_at[cid] = int(
                now_min if now_min is not None else _de.now_abs(conn))
            # An earned mood also VOIDS anything the talk had queued: a
            # pleasantry waiting out its hold must never land on top of a
            # terror the world just delivered.
            _m.character_mood_pending.pop(cid, None)
        except Exception:
            pass
    if new >= BREAK_AT:
        broke = break_soul(conn, cid, moods=moods, locations=locations,
                           now_min=now_min, tag=tag)
        if broke:
            return BREAK_SPENT
    return new


# --- Resting point, hourly tide & comforts -----------------------------------
RESTING_BASE = 14
RESTING_TRAIT_OFFSETS = {
    "Content": -7, "Calm": -7, "Patient": -4, "Trusting": -4,
    "Forgiving": -3, "Witty": -3, "Lazy": -3, "Humble": -2, "Gregarious": -2,
    "Paranoid": 12, "Paranoid Personality": 12, "Wrathful": 7, "Craven": 6,
    "Ambitious": 6, "Impatient": 5, "Vengeful": 5, "Greedy": 3, "Arrogant": 3,
    "Shy": 2, "Diligent": 2, "Lunatic": 8, "Possessed": 8,
}
_SUSC_OPEN = frozenset({"Gregarious", "Trusting", "Compassionate"})
_SUSC_GUARDED = frozenset({"Paranoid", "Paranoid Personality", "Callous", "Stubborn"})
_MOOD_FAMILY = {"merry": "jovial", "jolly": "jovial", "mirthful": "jovial", "content": "happy",
                "glad": "happy", "joyful": "happy", "fear": "afraid", "fearful": "afraid",
                "anxious": "afraid"}
_CONTAGION_MOODS = frozenset({"jovial", "happy", "afraid", "angry"})
ROUTINE_COMFORTS = frozenset({"meal", "cup", "night", "rest", "fire", "company", "pastime"})
COMFORT_KINDS = frozenset({"meal", "cup", "night", "rest", "fire", "company", "pastime", "feast", "release"})
_TIDE_HOUR = None
_MEMO_GEN = [0]
_comfort_ledger = {}  # (cid, kind, ("hour"|"day", int)) -> True


def resting_point(traits=(), outlook=50):
    tset = set(traits or ())
    val = RESTING_BASE + sum(
        0 if (t == "Paranoid Personality" and "Paranoid" in tset)
        else RESTING_TRAIT_OFFSETS.get(t, 0) for t in tset)
    return max(0, min(45, val + (50 - (50 if outlook is None else int(outlook))) // 5))


def mood_susceptibility(traits=()):
    tset = set(traits or ())
    hi, lo = bool(tset & _SUSC_OPEN), bool(tset & _SUSC_GUARDED)
    return 1.5 if (hi and not lo) else (0.3 if (lo and not hi) else 1.0)


def get_stress(conn, cid):
    if conn is None or not cid:
        return 0
    row = conn.execute("MATCH (c:Character {id: $id}) RETURN coalesce(c.stress, 0)", {"id": cid})
    return int(row.get_next()[0] or 0) if row.has_next() else 0


def reset_memo():
    global _DECAY_ORD, _TIDE_HOUR
    _DECAY_ORD = _TIDE_HOUR = None
    _MEMO_GEN[0] += 1
    _comfort_ledger.clear()
    _day_ledger.clear()
    _ledger_day[0] = 0

def _stored_tide_hour(conn):
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.affect_tide_hour")
        return int(res.get_next()[0] or 0) if res.has_next() else None
    except Exception:
        return None

def cached_tide_hour(conn):
    cd = getattr(conn, "__dict__", None)
    if cd is None:
        return None
    c_gen, c_hour, _ = cd.get("_sov_tide", (-1, None, None))
    return c_hour if c_gen == _MEMO_GEN[0] else None

def has_contagion_moods(moods):
    if not moods:
        return False
    for m in moods.values():
        if m:
            low = str(m).lower()
            if _MOOD_FAMILY.get(low, low) in _CONTAGION_MOODS:
                return True
    return False

def _loc_types(conn, loc_ids):
    if not loc_ids:
        return {}
    try:
        import kuzu_stmt_cache as _ksc
        kgen = _ksc._gen[0]
    except Exception:
        kgen = 0
    key = (kgen, _MEMO_GEN[0])
    cd = getattr(conn, "__dict__", None)
    entry = cd.get("_sov_affect_ltypes") if cd is not None else None
    if entry is None or entry[0] != key:
        cache = {}
        if cd is not None:
            cd["_sov_affect_ltypes"] = (key, cache)
    else:
        cache = entry[1]
    missing = [i for i in loc_ids if i not in cache]
    if missing:
        _tr = conn.execute(
            "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.type",
            {"ids": missing})
        while _tr.has_next():
            _lid, _lt = _tr.get_next()
            cache[_lid] = _lt
    return cache

def tide_due(now_min, conn=None):
    h = (int(now_min) // 60) if now_min is not None else 0
    if h <= 0:
        return False
    if conn is not None:
        ch = cached_tide_hour(conn)
        return ch is None or h > ch
    return _TIDE_HOUR is None or h > _TIDE_HOUR

def stamp_tide_hour(conn, now_min):
    global _TIDE_HOUR
    if (cur_hour := (int(now_min) // 60) if now_min is not None else 0) <= 0:
        return
    _TIDE_HOUR = cur_hour
    if conn is not None:
        cd = getattr(conn, "__dict__", None)
        c_gen, _ch, c_has = cd.get("_sov_tide", (-1, None, None)) if cd is not None else (-1, None, None)
        has_col = c_has if (c_gen == _MEMO_GEN[0] and c_has is not None) else (_stored_tide_hour(conn) is not None)
        if has_col:
            try:
                conn.execute("MATCH (g:GameState) SET g.affect_tide_hour = $h", {"h": cur_hour})
            except Exception as e:
                print(f"[affect] tide cursor stamp skipped: {e}")
        if cd is not None:
            cd["_sov_tide"] = (_MEMO_GEN[0], cur_hour, has_col)

def hourly_tide(conn, cids, now_min, *, locations=None, moods=None):
    """Hourly drift toward resting_point (closed form <=12h) + room-mate mood contagion."""
    global _TIDE_HOUR
    cur_hour = (int(now_min) // 60) if (conn is not None and now_min is not None) else 0
    if cur_hour <= 0:
        return 0
    cd = getattr(conn, "__dict__", None)
    c_gen, c_hour, c_has = cd.get("_sov_tide", (-1, None, None)) if cd is not None else (-1, None, None)
    if c_gen == _MEMO_GEN[0] and c_hour is not None:
        if cur_hour <= c_hour:
            _TIDE_HOUR = c_hour
            return 0
        if c_has:
            try:
                conn.execute("MATCH (g:GameState) SET g.affect_tide_hour = $h", {"h": cur_hour})
            except Exception as e:
                print(f"[affect] tide cursor not saved: {e}")
        _TIDE_HOUR = cur_hour
        if cd is not None:
            cd["_sov_tide"] = (_MEMO_GEN[0], cur_hour, c_has)
        prev_hour = c_hour
    else:
        prev_mem = _TIDE_HOUR if (cd is None) else None
        stored = _stored_tide_hour(conn)
        if stored is not None:
            if stored >= cur_hour:
                _TIDE_HOUR = stored
                if cd is not None:
                    cd["_sov_tide"] = (_MEMO_GEN[0], stored, True)
                return 0
            try:
                conn.execute("MATCH (g:GameState) SET g.affect_tide_hour = $h", {"h": cur_hour})
            except Exception as e:
                print(f"[affect] tide cursor not saved: {e}")
            _TIDE_HOUR = cur_hour
            if cd is not None:
                cd["_sov_tide"] = (_MEMO_GEN[0], cur_hour, True)
            if stored == 0:
                return 0
            prev_hour = stored
        else:
            _TIDE_HOUR = cur_hour
            if cd is not None:
                cd["_sov_tide"] = (_MEMO_GEN[0], cur_hour, False)
            if prev_mem is None:
                return 0
            prev_hour = prev_mem
    if not (cid_list := [c for c in set(cids or ()) if c]):
        return 0
    start_h = cur_hour - min(12, cur_hour - prev_hour) + 1
    room_moods = {}
    if locations and moods:
        # Contagion only inside an indoor Room (WP-MOOD): a settlement or
        # street node is not one room. Ids absent from the graph (probe
        # synthetics) are kept.
        _cand = []
        for oc, orm in locations.items():
            if not orm:
                continue
            _m = str(moods.get(oc) or "").lower()
            _fm = _MOOD_FAMILY.get(_m, _m)
            if _fm in _CONTAGION_MOODS:
                _cand.append((oc, orm, _fm))
        if _cand:
            _locs = sorted({orm for _oc, orm, _fm in _cand})
            try:
                _lt = _loc_types(conn, _locs)
                _not_room = {lid for lid in _locs if (t := _lt.get(lid)) is not None and t != "Room"}
            except Exception:
                _not_room = set()
            for oc, orm, _fm in _cand:
                if orm not in _not_room:
                    room_moods.setdefault(orm, []).append((oc, _fm))
    try:
        try:
            from db import temp_traits_engine as _tte_ht
            withdrawing = _tte_ht.withdrawal_set(conn, cid_list, now_min=int(now_min))
        except Exception:
            withdrawing = set()
        rows = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, coalesce(c.stress, 0), coalesce(c.outlook, 50), "
            "c.visible_traits, c.hidden_traits", {"ids": cid_list})
        moved = []
        while rows.has_next():
            cid, stress, outlook, vis, hid = rows.get_next()
            cur = s = int(stress or 0)
            traits = list(vis or ()) + list(hid or ())
            r = resting_point(traits, outlook)
            for h in range(start_h, cur_hour + 1):
                if cid in withdrawing:
                    s += 1
                elif s > r:
                    s = max(r, s - max(1, round((s - r) * 0.10)))
                elif s < r and h % 3 == 0:
                    s = min(r, s + 1)
            if (peers := room_moods.get(locations.get(cid)) if (room_moods and locations) else None):
                good = sum(1 for oc, om in peers if oc != cid and om in ("jovial", "happy"))
                bad = sum(1 for oc, om in peers if oc != cid and om in ("afraid", "angry"))
                if (raw_c := min(2, bad) - min(2, good)):
                    s += round(raw_c * mood_susceptibility(traits))
            s = max(0, min(100, s))
            if s != cur:
                moved.append({"id": cid, "s": s})
        for at in range(0, len(moved), 500):
            conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.id}) SET c.stress = r.s",
                         {"rows": moved[at:at + 500]})
        return len(moved)
    except Exception as e:
        print(f"[affect] hourly tide skipped: {e}")
        return 0

def _comfort_delta(kind, tset, grudge=False):
    if kind == "meal":
        return -6 if "Gluttonous" in tset else -3
    if kind == "cup":
        return 0 if "Temperate" in tset else (-6 if "Drunkard" in tset else -3)
    if kind == "rest":
        return -4 if "Lazy" in tset else -2
    if kind == "company":
        return -5 if "Gregarious" in tset else (-1 if "Shy" in tset else -3)
    if kind == "feast":
        return -10 if (tset & {"Gregarious", "Drunkard", "Gluttonous"}) else -8
    if kind == "release":
        return -18 if ("Vengeful" in tset and grudge) else -12
    return {"night": -6, "fire": -2, "pastime": -3}.get(kind, 0)

def comfort(conn, cid, kind, *, now_min=None, traits=None, grudge=False):
    """Direct clamped stress relief outside DAILY_FEEL_CAP (1/hour per kind; release 1/day)."""
    if conn is None or not cid or kind not in COMFORT_KINDS:
        return None
    if now_min is None:
        from db import drama_engine as _de
        nm = int(_de.now_abs(conn))
    else:
        nm = int(now_min)
    key = (cid, kind, ("day", nm // 1440) if kind in ("release", "night") else ("hour", nm // 60))
    if key in _comfort_ledger:
        return _comfort_ledger[key]   # no query: meal-hour passes call this every minute
    if len(_comfort_ledger) > 8192:
        cur_d = nm // 1440
        for k in [k for k in _comfort_ledger if (k[2][1] if k[2][0] == "day" else k[2][1] // 24) < cur_d - 1]:
            _comfort_ledger.pop(k, None)
    row = conn.execute(
        "MATCH (c:Character {id: $id}) RETURN coalesce(c.stress, 0), c.visible_traits, "
        "c.hidden_traits, coalesce(c.outlook, 50)", {"id": cid})
    if not row.has_next():
        return None
    got = row.get_next()
    cur = int(got[0] or 0)
    tset = (set(got[1] or ()) | set(got[2] or ())) if traits is None else set(traits)
    new = max(0, min(100, cur + _comfort_delta(kind, tset, grudge=grudge)))
    if kind in ROUTINE_COMFORTS:
        # A routine comfort brings a soul HOME, never below it (calm-tide review: a day's
        # night + two meals is -12 and the upward tide only ~+8, so the keep drained to 0
        # and nothing could make anyone uneasy). Only a feast or a release goes deeper.
        floor = max(0, resting_point(list(got[1] or ()) + list(got[2] or ()), got[3]) - 3)
        new = max(new, min(cur, floor))
    _comfort_ledger[key] = new
    if new != cur:
        conn.execute("MATCH (c:Character {id: $id}) SET c.stress = $s", {"id": cid, "s": new})
    return new


# --- The drain ---------------------------------------------------------------
def decay_rate(outlook):
    """Stress bled off per night's sleep: 1..5, centred 3, by hidden outlook.
    A sunny soul sheds a hard day; a bleak one carries it."""
    o = 50 if outlook is None else int(outlook)
    return max(1, min(5, 3 + (o - 50) // 25))


_DECAY_ORD = None


def _stored_decay_day(conn):
    """The last day whose decay landed, from the save; None when the world
    has no such column (a raw copy that never booted)."""
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.affect_decay_day")
        if res.has_next():
            return int(res.get_next()[0] or 0)
    except Exception:
        pass
    return None


def daily_decay(conn, day_ord=None):
    """One pass at day's end: every living soul sleeps some stress off.

    ONCE PER DAY, guarded HERE. The docstring used to leave idempotence to
    the caller, but the caller is tick_engine.run_day_passes, which runs on
    EVERY tick and relies on each engine's own cursor — this was the one
    engine without one, so the realm slept its stress off three times in a
    single MonPoke afternoon (2026-09-05).

    THE CURSOR LIVES IN THE SAVE (2026-09-22). Kept only in memory, it let
    every restart forgive a night: the first tick after a load found it
    empty and the whole realm slept its stress off again at whatever hour
    that was ("stress relief doesn't seem like a good game design"). Now
    GameState.affect_decay_day remembers the day across a restart; the
    in-memory cursor stays as the fast path within a session. A world that
    has never stamped it (forged, or saved before it existed) stamps it on
    its first tick WITHOUT decaying: that tick is a load, not a night."""
    global _DECAY_ORD
    if day_ord is not None:
        if _DECAY_ORD == day_ord:
            return
        _DECAY_ORD = day_ord
        stored = _stored_decay_day(conn)
        if stored is not None:
            if stored >= day_ord:
                return  # slept off before the restart
            try:
                conn.execute("MATCH (g:GameState) SET g.affect_decay_day = $d",
                             {"d": int(day_ord)})
            except Exception as e:
                print(f"[affect] decay cursor not saved: {e}")
            if stored == 0:
                return  # never stamped: a load, not a night
    try:
        rows = conn.execute(
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, coalesce(c.stress, 0), coalesce(c.outlook, 50), "
            "c.visible_traits, c.hidden_traits")
        n = 0
        moved = []
        while rows.has_next():
            cid, stress, outlook, vis, hid = rows.get_next()
            cur = int(stress or 0)
            r = resting_point(list(vis or ()) + list(hid or ()), outlook)
            if cur > r:
                new = max(r, cur - max(decay_rate(outlook), round((cur - r) * 0.20)))
            elif cur < r:
                new = min(r, cur + 2)
            else:
                new = cur
            new = max(0, min(100, new))
            if new != cur:
                moved.append({"id": cid, "s": new})
                n += 1
        # ONE statement per 500 souls, not one per soul: every auto-commit write costs ~2 ms
        # of commit, and this wrote every stressed soul every night (perf plan, 2026-10-25).
        # Nothing reads between the writes, so the stored result is the same.
        for at in range(0, len(moved), 500):
            conn.execute(
                "UNWIND $rows AS r MATCH (c:Character {id: r.id}) SET c.stress = r.s",
                {"rows": moved[at:at + 500]})
        if n:
            print(f"[affect] the night takes the edge off {n} souls")
    except Exception as e:
        print(f"[affect] daily decay skipped: {e}")


# --- Relief (the idle engine's `unwind` intent prices through here) ----------
# What an hour of a chosen ease does. Deliberately simple: the pastime
# engine's LLM pricing (plan_pastime) exists for the PLAYER's free-text; an
# idle soul picks from a small honest menu instead, seasoned by their sheet.
RELIEFS = (
    # (key, stress/hour, matcher over likes/values/traits/piety)
    ("prays in the chapel", -3, lambda p: p.get("piety", 0) >= 55),
    ("walks the walls a while", -2, lambda p: True),
    ("finds easy company and talks of nothing", -3,
     lambda p: "Gregarious" in p.get("traits", ())),
    ("takes ale until the knot loosens", -3,
     lambda p: "Drunkard" in p.get("traits", ()) or "Temperate" not in p.get("values", ())),
    ("loses themselves in their work", -2,
     lambda p: "Diligent" in p.get("traits", ())),
    ("gives an hour to {like}", -3, lambda p: bool(p.get("likes"))),
)


def pick_relief(profile, seed=""):
    """(doing, stress_per_hour, betrayed_value|None) for an unwind turn.

    The spiral lives here: relief chosen against a HELD value is still
    relief — and it is also shame. A Temperate-valuing soul who drinks gets
    the hour's ease AND a betrayal the caller prices as stress right back.
    Bounded by construction: one value, one shame, per unwind.
    """
    fits = [r for r in RELIEFS if r[2](profile)]
    if not fits:
        fits = [RELIEFS[1]]  # everyone can walk
    rng = random.Random(zlib.crc32(f"relief:{seed}".encode()))
    key, per_hour, _ = fits[int(rng.uniform(0, len(fits)))]

    doing = key
    if "{like}" in key or "liked thing" in key:
        likes = profile.get("likes") or ()
        if isinstance(likes, (set, frozenset)):
            likes = sorted(likes)
        else:
            likes = list(likes)
        if likes:
            like = rng.choice(likes)
            like = str(like).strip().lower()[:40].strip()
            doing = f"gives an hour to {like}"

    betrayed = None
    vals = set(profile.get("values", ()))
    if "ale" in key and "Temperate" in vals:
        betrayed = "Temperate"
    elif "talks of nothing" in key and "Diligent" in vals:
        betrayed = None  # idle talk betrays no one; work left undone might
    return doing, per_hour, betrayed

