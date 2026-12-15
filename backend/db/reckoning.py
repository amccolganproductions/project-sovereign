"""The Reckoning — a neutral referee scores a conversation once it closes.

Until this module, the only thing that moved feelings during a parley was the
speaking model's own [bracket] channel: the performer marking its own homework,
turn by turn, with no view of the arc — and under-emitting besides. The
Reckoning was built to replace that judgement: when the box closes, ONE referee
call reads the whole transcript plus the full dossiers of everyone in it —
values, secrets, the never_would line, things the speakers themselves were
hiding from each other — and scores what actually happened.

FEELINGS ARE NO LONGER THE REFEREE'S (the user's rule, 2026-10-05). Settling
every opinion/trust/fear/attraction/esteem edge at the close, as
(referee − brackets), made a talk's last word a model's guess at its whole arc
and threw away what the player had watched happen. Now a feeling moves turn by
turn, through the conversation channel, by at most 1 a turn and 25 net a game
day (dialogue_actions.apply_felt), and those per-turn moves ARE the truth —
nothing at the close adds to them, subtracts from them or replaces them. The
referee's verdict keeps everything that is NOT a feeling toward someone: what
each soul found out (`learned`), their own shame and relief (`self`: stress and
piety, its own cap), and the temporary trait a night leaves
(`temp_traits_added`: Wounded, Grieving). The cup, the bed, lovers and
break-ups are DEEDS, in every lane, since 2026-10-06 — never read from prose.

Self-effects close the shame loop (soul epic): an act that betrays a value the
ACTOR holds costs stress — and a warm hour with a trusted friend refunds some.
That signed stress is what the unravelling ladder (M5) feeds on. It lands ON TOP
of whatever stress the talk itself already moved turn by turn.

The one edge write left is a courtship DATE's stakes (`force_edges`, from
db/romance_engine.close_date): the date's own designed consequence on the
pair's opinion/attraction, added to what the talk moved — not a referee's
reading of the transcript.

The call runs on a background thread — the box must close crisply; the verdict
lands a few seconds later. SOVEREIGN_NO_LLM skips it entirely (the turns
stand; a date's stakes still land).
"""

import json
import os
import re
import sys
import threading

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import when as _when   # noqa: E402 — needs _BACKEND on the path

# Feeling keys a DATE's stakes (`force_edges`) may move on an edge, and the
# bound on one such stake. The referee itself moves no edge since 2026-10-05.
# EDGE_TABLES is also how the referee READS the standing regard (see
# _relationship_lines).
EDGE_KEYS = ("opinion", "trust", "fear", "attraction", "esteem")
EDGE_TABLES = {"opinion": "OPINION_OF", "trust": "TRUST_OF", "fear": "FEAR_OF",
               "attraction": "ATTRACTION_TO", "esteem": "ESTEEM_OF"}
EDGE_CAP = 25
SELF_KEYS = ("stress", "piety")
SELF_CAP = 20
MAX_TRANSCRIPT_LINES = 60   # a marathon audience is judged on its last hour


# --- The prompt --------------------------------------------------------------
_SYSTEM = (
    "You are the impartial REFEREE of a conversation that has just ended in a "
    "grounded medieval world. You saw everything, including "
    "what each soul was hiding. Judge what the conversation did to each "
    "participant's OWN inner state, and what each found out. How they feel "
    "toward one another was settled "
    "turn by turn as they spoke; you do not score it. You judge PEOPLE, "
    "not etiquette.\n\n"
    "JUDGE BY THE WHOLE ARC:\n"
    "- Promises made and kept or broken within the talk; insults and "
    "kindnesses that actually landed (a barb shrugged off moves nothing); "
    "secrets confided or pried at; lies told (you know the truth).\n"
    "- SHAME: a soul whose OWN words or deeds in this talk betrayed a value "
    "THEY hold takes stress — whether or not anyone noticed. A soul pushed "
    "toward their never_would line takes stress even when they held it.\n"
    "- RELIEF: a warm, easy, trusting exchange LOWERS stress (negative "
    "delta). Confiding a burden lowers it. Ordinary business moves nothing.\n\n"
    "RESTRAINT — the most important rule: most conversations move a soul's "
    "inner state NOT AT ALL. Omit any value that would be zero; an empty "
    "list is a perfectly good verdict. Small integers: everyday strain or "
    "ease is 1-5; a real shame or a burden truly set down 6-14; a betrayal "
    "of one's own deepest value 15-20.\n"
    "- The player's own heart is never scored: no self entry for the "
    "player.\n\n"
    "WHAT WAS LEARNED — a separate question, and a plainer one. Souls do not "
    "only feel in a conversation; they FIND THINGS OUT. Report what each soul "
    "now knows of another that they did not know before.\n"
    "- A thing is learned only if it was SAID IN WORDS (\"I am forty-two\"; "
    "\"my father was a smith at Ely\") or SHOWN BEYOND DOUBT (she wept over the "
    "old hurt; he knelt at the wrong altar). If you INFERRED it, GUESSED it, or "
    "knew it FROM THE DOSSIER ABOVE RATHER THAN FROM THE TALK, it was NOT "
    "learned. You are not reporting what is TRUE. You are reporting what was "
    "TOLD.\n"
    "- QUOTE THE FEW WORDS THAT CARRY IT. If you cannot quote it, it did not "
    "happen — leave it out.\n"
    "- Never report what someone plainly knew already: kin and sworn men are not "
    "learning each other's names.\n"
    "- THE PLAYER DOES LEARN. They are never scored in `self`, but they "
    "are very often the one finding things out — report them here.\n"
    "- Use ONLY these words for what was learned: name, age, birthday, faith, "
    "trade, home, kin, trait, hidden_trait, goal, like, dislike, value, "
    "never_would, wound, secret.\n"
    "- Most conversations teach nothing at all. An empty list is the usual "
    "verdict.\n\n"
    "Return STRICT JSON, nothing else:\n"
    "{\n"
    '  "self":   [ {"name": "<name>", "stress": <int>, "piety": <int>,\n'
    '               "betrayed": ["<value they betrayed>", ...],\n'
    '               "why": "<one plain line>"} ],\n'
    '  "learned":[ {"who": "<name who LEARNED it>", "about": "<name it is about>",\n'
    '               "facts": ["age", "faith"],\n'
    '               "quote": "<the few words that carry it>"} ],\n'
    '  "temp_traits_added": [ {"name": "<name>", "trait": "Wounded|Grieving"} ]\n'
    "}\n"
    "Omit keys that are zero; omit entries with nothing to say. If you must be "
    "brief anywhere, be brief in `learned`."
)


# THE REFEREE DOES NOT GUESS AT DEEDS, IN ANY TALK (2026-10-06). Read back from
# the transcript at the close, the bed and the cup went wrong (the player's one
# cup counted AND his mother was made Drunk, 2026-09-27); and a couple who only
# fretted and walked were booked as a bed shared (2026-10-06). Cups, beddings,
# lovers and break-ups are DEEDS now in every lane, the NPC-only background
# scenes included: the drink act, the be_intimate / lie_together handshake
# (which also makes lovers, db/lovers.py) and the break_up act. So both
# variants are now the same prompt; the name is kept for its caller.
_SYSTEM_WITH_PLAYER = _SYSTEM


def _dossier_line(p):
    """One participant, compact — the referee's whole view of a soul."""
    from db import secret_store as _secrets
    from db import soul as _soul
    bits = [f"- {p['name']}"]
    if p.get("is_player"):
        bits.append("(THE PLAYER — never scored in `self`, "
                    "but they DO learn: report it under `learned`)")
    if p.get("visible_traits"):
        bits.append(f"| is: {', '.join(p['visible_traits'])}")
    if p.get("hidden_traits"):
        bits.append(f"| hides in themselves: {', '.join(p['hidden_traits'])}")
    if p.get("physical_traits"):
        bits.append(f"| physical traits: {', '.join(p['physical_traits'])}")
    if p.get("values"):
        short = _soul.shortfalls(p.get("values"), p.get("visible_traits"))
        vals = [f"{v} (FALLS SHORT)" if v in short else v
                for v in p["values"]]
        bits.append(f"| admires: {', '.join(vals)}")
    if p.get("goals"):
        bits.append(f"| wants: {'; '.join(str(g) for g in p['goals'])}")
    sheet = _soul.load_soul(p.get("soul"))
    if sheet.get("likes"):
        bits.append(f"| likes: {'; '.join(sheet['likes'])}")
    if sheet.get("dislikes"):
        bits.append(f"| dislikes: {'; '.join(sheet['dislikes'])}")
    if sheet.get("wound"):
        bits.append(f"| the old hurt: {sheet['wound']}")
    if sheet.get("never_would"):
        bits.append(f"| would never: {sheet['never_would']}")
    # Every secret this soul keeps, not just the first (db/secret_store.py).
    _sec = _secrets.joined(p.get("secret"))
    if _sec:
        bits.append(f"| hides: {_sec}")
    return " ".join(bits)


def _relationship_lines(conn, participants):
    """Current relationship edges, shared memories, and known fact states
    between participants for whole-arc context in the referee prompt."""
    if not conn:
        return []
    large_group = len(participants) > 5
    mem_limit = 1 if large_group else 2
    out = []
    for p in participants:
        pid = p["id"]
        pname = p["name"]
        for o in participants:
            oid = o["id"]
            if pid == oid:
                continue
            oname = o["name"]
            regards = []
            for key, table in EDGE_TABLES.items():
                try:
                    res = conn.execute(
                        f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) "
                        f"RETURN r.score", {"a": pid, "b": oid})
                    if res.has_next():
                        score = res.get_next()[0]
                        if score != 0:
                            regards.append(f"{key}={score:+d}")
                except Exception:
                    pass
            # Esteem's flags change what its number MEANS (esteem-flags,
            # 10-20): an envier's esteem is HIGH because they see the worth
            # they cannot forgive, so the bare number would read as warmth.
            try:
                from db import virtues
                _er = virtues.esteem_row(conn, pid, oid)
                _tag = ("envious" if _er["reproach"]
                        else "admiring" if _er["admires"] else "")
                if _tag:
                    regards = [f"{r} ({_tag})" if r.startswith("esteem=")
                               else r for r in regards]
                    if not any(r.startswith("esteem=") for r in regards):
                        regards.append(f"esteem=+0 ({_tag})")
            except Exception:
                pass
            known_keys = []
            try:
                from db import familiarity
                known_keys = sorted(familiarity.learned_facts(conn, pid, oid))
            except Exception:
                pass
            mem_summaries = []
            try:
                res = conn.execute(
                    # ABOUT_CHARACTER, not ABOUT: no table of that name exists,
                    # so this read used to throw (swallowed below) and the
                    # referee never saw any shared history at all. Filter to
                    # long_term / edge_history (matching main.py) so verbatim
                    # short_term transcripts just written by
                    # close_scene_memories are never pasted N*(N-1) times.
                    # The id breaks same-day ties so LIMIT picks deterministically.
                    "MATCH (a:Character {id: $a})-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->(b:Character {id: $b}) "
                    "WHERE m.memory_type IN ['long_term', 'edge_history'] "
                    "RETURN m.subjective_summary, m.current_date "
                    f"ORDER BY m.current_date DESC, m.id LIMIT {mem_limit}",
                    {"a": pid, "b": oid})
                while res.has_next():
                    s, s_date = res.get_next()[:2]
                    if s:
                        s_trim = str(s)[:200]
                        # Dated by its own day (db/when.py).
                        mem_summaries.append(_when.dated(f"{s_trim!r}", s_date))
            except Exception:
                pass
            if large_group and not regards and not known_keys and not mem_summaries:
                continue
            bits = [f"- {pname} -> {oname}:"]
            if regards:
                bits.append(f"regard [{', '.join(regards)}]")
            else:
                bits.append("regard [neutral]")
            if known_keys:
                bits.append(f"| already knows: {', '.join(known_keys)}")
            else:
                bits.append("| knows no facts yet")
            if mem_summaries:
                bits.append(f"| shared history: {'; '.join(mem_summaries)}")
            out.append(" ".join(bits))
    return out


def _reproach_lines(conn, participants):
    """Standing envy AND admiration verdicts BETWEEN participants (soul M3;
    admiration since esteem-flags, 10-20) — the referee must know that
    watching this person be praised frays that one, and that this one hangs
    on that one's regard."""
    out = []
    ids = {p["id"]: p["name"] for p in participants}
    for p in participants:
        try:
            r = conn.execute(
                "MATCH (a:Character {id: $id})-[e:ESTEEM_OF]->(b:Character) "
                "WHERE e.reproach = true OR e.admires = true "
                "RETURN b.id, e.reproach", {"id": p["id"]})
            while r.has_next():
                bid, envious = r.get_next()
                if bid not in ids:
                    continue
                if envious:
                    out.append(
                        f"- {p['name']} cannot forgive {ids[bid]} for "
                        "embodying what they themselves fall short of — "
                        f"{ids[bid]}'s virtues read to them as reproach; "
                        "time in their shadow FRAYS them (stress), and "
                        "praise of them lands like insult.")
                else:
                    out.append(
                        f"- {p['name']} looks up to {ids[bid]} as all they "
                        "wish they were themselves — "
                        f"{ids[bid]}'s regard weighs heavily with them: "
                        "warmth from them EASES (stress relief), and their "
                        "scorn or disappointment cuts deep.")
        except Exception:
            continue
    return out


def _user_prompt(participants, transcript_lines, reproaches=None, conn=None):
    lines = []
    if conn:
        try:
            r = conn.execute("MATCH (g:GameState) RETURN g.current_date")
            if r.has_next():
                d = r.get_next()[0]
                if d:
                    lines.append(f"CURRENT WORLD DATE: {d.strftime('%B %d, %Y')}\n")
        except Exception:
            pass
    lines.append("THE SOULS IN THIS CONVERSATION:")
    lines += [_dossier_line(p) for p in participants]
    try:
        rel_lines = _relationship_lines(conn, participants)
        if rel_lines:
            lines.append("")
            lines.append("STANDING RELATIONSHIPS & SHARED HISTORY BETWEEN THEM:")
            lines += rel_lines
    except Exception:
        pass
    if reproaches:
        lines.append("")
        lines.append("STANDING WOUNDS BETWEEN THEM:")
        lines += reproaches
    lines.append("")
    lines.append("THE CONVERSATION (in order):")
    tail = transcript_lines[-MAX_TRANSCRIPT_LINES:]
    if len(transcript_lines) > len(tail):
        lines.append(f"[... {len(transcript_lines) - len(tail)} earlier "
                     "exchanges omitted ...]")
    # Each line with the clock it was said at, gaps as bare beats, a day
    # header when the talk is not all today's (db/when.py).
    _now = None
    if conn:
        try:
            from db import drama_engine as _de
            _now = _de.now_abs(conn)
        except Exception:
            _now = None
    lines += _when.transcript_lines(tail, now=_now, quoted=False)
    lines.append("")
    lines.append("Score the reckoning.")
    return "\n".join(lines)


# --- Application -------------------------------------------------------------
def _bump_edge(conn, a, b, table, delta):
    """Nudge an edge, creating it when absent (score clamped ±100)."""
    row = conn.execute(
        f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) "
        f"RETURN r.score", {"a": a, "b": b})
    if row.has_next():
        cur = row.get_next()[0] or 0
        conn.execute(
            f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) "
            f"SET r.score = $s", {"a": a, "b": b,
                                  "s": max(-100, min(100, cur + delta))})
    else:
        # ESTEEM_OF writes every property (Kuzu law: never a NULL string).
        props = ("{score: $s, reproach: false, admires: false, rolled: ''}"
                 if table == "ESTEEM_OF" else "{score: $s}")
        conn.execute(
            f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
            f"CREATE (x)-[:{table} {props}]->(y)",
            {"a": a, "b": b, "s": max(-100, min(100, delta))})


def _bump_self(conn, cid, key, delta):
    if key == "stress":
        # Through the one door (db/affect.py): a referee's verdict can be
        # the last straw — the breaking point fires here like anywhere.
        from db import affect
        affect.feel(conn, cid, stress=delta, tag="reckoning")
        return
    row = conn.execute(f"MATCH (c:Character {{id: $id}}) RETURN c.{key}",
                       {"id": cid})
    cur = (row.get_next()[0] if row.has_next() else 0) or 0
    conn.execute(f"MATCH (c:Character {{id: $id}}) SET c.{key} = $v",
                 {"id": cid, "v": max(0, min(100, cur + delta))})


def _coerce_int(v, cap):
    try:
        return max(-cap, min(cap, int(v)))
    except (TypeError, ValueError):
        return 0


def _match_participant(name, by_name):
    """Referee names come back approximate — match generously, never wrongly."""
    if not isinstance(name, str) or not name.strip():
        return None
    n = name.strip().lower()
    if n in by_name:
        return by_name[n]
    hits = [cid for k, cid in by_name.items()
            if k.startswith(n) or n.startswith(k)
            or k.split()[0] == n.split()[0]]
    return hits[0] if len(set(hits)) == 1 else None


_STOP = {"the", "a", "an", "i", "my", "is", "was", "of", "to", "and", "in",
         "it", "that", "you", "your", "he", "she", "they", "her", "his"}


def _anchor_speakers(quote, transcript_lines):
    """WHOSE lips did these words actually pass, in the slice we were shown?

    Loose on purpose — a strict substring check false-negatives on any paraphrase
    or tidied punctuation, and the referee paraphrases. Three content words in
    common with a single line is enough to say the quote is anchored in something
    really said, and it is more than enough to catch a fabrication out of whole
    cloth. Returns the lowercased names of every speaker whose line anchors it —
    the learner-gate in _apply_learned needs to know WHO, not just whether.
    """
    words = {w.strip(".,!?;:'\"—-").lower() for w in (quote or "").split()}
    words = {w for w in words if w and w not in _STOP and len(w) > 2}
    speakers = set()
    if not words:
        return speakers
    for name, text in transcript_lines:
        line = {w.strip(".,!?;:'\"—-").lower() for w in (text or "").split()}
        if len(words & line) >= min(3, len(words)):
            speakers.add((name or "").strip().lower())
    return speakers


def _quoted_in(quote, transcript_lines):
    """Did these words pass anyone's lips at all? (Thin veneer on the above.)"""
    return bool(_anchor_speakers(quote, transcript_lines))


def _apply_learned(conn, verdict, participants, transcript_lines, tag="reckoning"):
    """What each soul FOUND OUT in this conversation (db/familiarity.py).

    THE REFEREE PROPOSES; THE GRAPH DISPOSES. Every claimed fact must survive
    five gates before a single edge is written, and each rejection PRINTS — that
    log line is the only measure we have of how often the model invents things,
    so it must never be swallowed:

        1. both souls resolve to real participants
        2. the key is in the closed vocabulary
        3. the quote is anchored in the transcript we actually showed it
        4. the graph HAS such a thing to know (familiarity.provable) — a soul
           with no secret cannot have confessed one, whatever the model saw
        5. it is not already known (ensure_fact is idempotent and monotonic)

    Note what is deliberately NOT done here: score_and_apply drops any entry
    whose observer is the player, and rightly — the player's heart is never
    scored. But the player is the one soul in the world with a dossier to fill,
    so they are the whole point of this function. It never consults player_ids.
    """
    from db import familiarity as _fam
    from db import drama_engine as _de
    entries = verdict.get("learned") or []
    if not entries:
        return []
    by_name = {p["name"].strip().lower(): p["id"] for p in participants}
    pids = {p["id"] for p in participants}
    try:
        now_min = _de.now_abs(conn)
    except Exception:
        now_min = 0

    learned = []
    for e in entries:
        who = _match_participant(e.get("who"), by_name)
        about = _match_participant(e.get("about"), by_name)
        if not who or not about or who == about \
                or who not in pids or about not in pids:
            print(f"[{tag}] dropped a lesson: cannot place "
                  f"{e.get('who')!r} learning of {e.get('about')!r}")
            continue
        quote = e.get("quote") or ""
        speakers = _anchor_speakers(quote, transcript_lines)
        if not speakers:
            print(f"[{tag}] dropped a lesson: nobody said {quote!r}")
            continue
        # 3b. Your own words teach you nothing. Without this, the player types
        # "you are seventeen, are you not?" — the referee files it, the quote
        # anchors in the PLAYER'S line, every other gate passes, and the
        # dossier unlocks the TRUE figure from the graph: a guess laundered
        # into knowledge. The lesson stands only if someone OTHER than the
        # learner spoke the carrying words (the subject confirming in their
        # own words re-anchors it and passes).
        who_name = next((p["name"] for p in participants if p["id"] == who),
                        "").strip().lower()
        if speakers <= {who_name}:
            print(f"[{tag}] dropped a lesson: only {e.get('who')!r} "
                  f"said {quote!r} — one's own assertion teaches nothing")
            continue
        keys = e.get("facts") or []
        if isinstance(keys, str):
            keys = [keys]
        for key in keys:
            key = str(key).strip().lower()
            if key not in _fam.FACTS:
                print(f"[{tag}] dropped a lesson: {key!r} is not a thing one "
                      f"can learn")
                continue
            if not _fam.provable(conn, about, key):
                print(f"[{tag}] dropped a lesson: the referee says a "
                      f"{key} was disclosed; the graph says there is none")
                continue
            # 5. AND THE WRITE. This is the line the function existed for, and
            #    it was missing: the five gates above ran, logged, and then
            #    dropped through to a SECOND loop over the same entries — an
            #    older, weaker copy that re-derived pids and by_name (turning
            #    `pids` from a set into a dict on the way past), checked the
            #    quote by naive substring instead of _anchor_speakers, had
            #    neither the own-words gate nor the provable gate, and called
            #    `familiarity.record_learned_fact`. That module is imported
            #    here as `_fam`, so the name raised NameError every time — and
            #    record_learned_fact does not exist under any name. The reckoning
            #    therefore recorded NOTHING, ever, and every fact edge stayed
            #    unwritten: which is why disclosed_subset found no quote to
            #    match, judged every edge legacy, and failed open to the whole
            #    list. One goal confided over supper revealed all three.
            #
            #    ensure_fact carries the quote as the edge's CLAIM, which is
            #    what lets disclosed_subset reveal the ONE item that was
            #    actually spoken; it routes `name` to KNOWS_NAME itself, and is
            #    idempotent and monotonic, so it IS gate 5.
            if _fam.ensure_fact(conn, who, about, key, via="reckoning",
                                minute=now_min, claim=quote):
                learned.append(f"learned:{key}:{who[:8]}->{about[:8]}")
    return learned


def _pair_has_edge(conn, table, a, b):
    """Does a `table` edge stand between these two, in EITHER direction?

    Two DIRECTED matches, no undirected pattern and no LIMIT (existence is
    the answer, so count() settles it). Never raises: a world without the
    table cannot hold the edge, and an unanswerable question must not throw
    out of score_and_apply's one try block and take the temp-trait lane with
    it (a missing MARRIED_TO once skipped every line after it).
    """
    try:
        for x, y in ((a, b), (b, a)):
            res = conn.execute(
                f"MATCH (p:Character {{id: $a}})-[r:{table}]->"
                f"(q:Character {{id: $b}}) RETURN count(r)",
                {"a": x, "b": y})
            if res.has_next() and (res.get_next()[0] or 0) > 0:
                return True
    except Exception as exc:
        print(f"[reckoning] {table} check skipped: {exc}")
    return False


def score_and_apply(conn, verdict, participants, bracket_deltas=None,
                    force_edges=None, transcript_lines=None, bar_lover=False):
    """Apply a referee verdict. It moves NO feeling toward anyone: opinion,
    trust, fear, attraction and esteem are settled turn by turn through
    dialogue_actions.apply_felt, and what the talk moved stands at the close
    (since 2026-10-05; a `deltas` key in a verdict is ignored).

    What it does apply: the verdict's `self` (stress / piety — added on top of
    whatever the talk itself moved, bounded by SELF_CAP), `learned`,
    `temp_traits_added` (never Drunk or Tipsy: drink is a deed); plus a
    date's `force_edges` — the
    courtship arc's designed opinion/attraction stakes, ADDED to what the talk
    moved (a mixed date forces zero and adds nothing).

    `bracket_deltas` is accepted and ignored: it was the talk's provisional
    feeling moves, which the close used to subtract from the referee's number;
    every caller still passes one, so the signature stays.

    `bar_lover`: the scene may not MAKE lovers, whatever the transcript
    says — a proposition asks for the bed and no more; a courtship date is
    the thing that makes a lover as well as beds them (2026-09-09)."""
    by_name = {p["name"].strip().lower(): p["id"] for p in participants}
    player_ids = {p["id"] for p in participants if p.get("is_player")}
    pids = {p["id"] for p in participants}
    applied = []

    # THE DATE'S STAKES — the only edge write left here. Added, not settled:
    # the talk's own moves stand and the date's number rides on top of them.
    for (obs, tgt, key), v in (force_edges or {}).items():
        if key not in EDGE_KEYS or obs in player_ids:
            continue
        stake = _coerce_int(v, EDGE_CAP)
        if stake:
            # Within the day's +-25 like any talk (user, 10-05).
            import dialogue_actions as _da_cap
            stake = _da_cap.reserve_day_allowance(conn, obs, tgt, key, stake)
        if stake:
            _bump_edge(conn, obs, tgt, EDGE_TABLES[key], stake)
            applied.append(f"{key}:{obs[:8]}->{tgt[:8]} date {stake:+d}")

    verdict_self = {}
    for s in (verdict.get("self") or []):
        cid = _match_participant(s.get("name"), by_name)
        if not cid or cid in player_ids:
            continue
        for key in SELF_KEYS:
            if key in s:
                verdict_self[(cid, key)] = \
                    verdict_self.get((cid, key), 0) \
                    + _coerce_int(s.get(key), SELF_CAP)

    # The referee's own read of shame and relief, ADDED to the stress the talk
    # already moved turn by turn. It used to REPLACE that (net = referee −
    # provisional brackets); with the talk's own stress now standing, a
    # subtraction here would walk back every turn of it.
    for (cid, k), referee in verdict_self.items():
        if cid not in pids or not referee:
            continue
        if k == "stress":
            # The referee may not go over the day's cap either (user,
            # 10-05): the same +-25 net a soul's own turns spend from.
            # Piety is not a feeling the talk moves and has no day cap.
            import dialogue_actions as _da_cap
            referee = _da_cap.reserve_day_allowance(
                conn, cid, None, "stress", referee)
            if not referee:
                continue
        _bump_self(conn, cid, k, referee)
        applied.append(f"{k}:{cid[:8]} ref {referee:+d}")

    # State resolution & temporary trait additions
    try:
        from db import temp_traits_engine as _tte_r
        from db import drama_engine as _de_r
        now_min = _de_r.now_abs(conn)

        # THE CUP IS A DEED, IN EVERY LANE (2026-10-06). `drank_wine` is gone:
        # every cup is the drink act (act_engine.consume / the drink token,
        # an NPC's act included), and its cup tally makes Tipsy and Drunk on
        # the drinker's own sheet (needs.py). Read back from the transcript a
        # verdict made the wrong soul drunk (playtest 2026-09-26).

        # THE BARS MOVE HERE TOO (the needs epic, 2026-09-10): this reckoning
        # is the one door every SPOKEN talk closes through — the lord's own
        # parleys and the background scenes alike — so a bed shared in words
        # fills love the same as the idle engine's mechanical path, and a real
        # talk is company. needs.fill is a no-op for a soul whose bars are
        # not live (a thin soul), so this may ask freely — and since the
        # player phase of the epic the LORD IS LIVE TOO, so the skip that
        # used to stand here is gone: a real talk is company for him exactly
        # as it is for everyone else at the table.
        #
        # AND WHOSE COMPANY IT WAS (2026-09-17): an hour with the one you are
        # bound to is not the same hour as an hour with the steward. A small
        # love fill rides the SAME call rather than a second one — two fills
        # in a row would re-anchor the bar twice at the same minute for no
        # gain, and the `why` is what the log needs to tell them apart.
        try:
            from db import needs as _needs_r
            from db import contact_engine as _ce_r
            for _pc in pids:
                _lover = any(_o != _pc and _ce_r.is_paired(conn, _pc, _o)
                             for _o in pids)
                if _lover:
                    _needs_r.fill(conn, _pc, now_min,
                                  why="a talk with your lover", social=15,
                                  ease=10)  # bf1107 non_intimacy_fills_desire: love is sex drive, only the bed fills it (comfort -> ease)
                else:
                    _needs_r.fill(conn, _pc, now_min, why="a talk", social=15,
                                  ease=5)
        except Exception as _nre:
            print(f"[needs] reckoning company fill skipped: {_nre}")

        # A talk that HURT (the referee charged someone stress, or left a wound) is no
        # comfort to anyone in it, however warm the pair were before (calm-tide review).
        _hostile_r = any(int((s or {}).get("stress") or 0) > 0
                         for s in ((verdict or {}).get("self") or []) if isinstance(s, dict)) \
            or any(str((t or {}).get("trait") if isinstance(t, dict) else t).lower()
                   not in ("drunk", "tipsy")
                   for t in ((verdict or {}).get("temp_traits_added") or []))
        try:
            if _hostile_r:
                raise StopIteration
            from db import affect as _aff_r
            _p_map = {p["id"]: p for p in participants if p.get("id")}
            _op_q = "MATCH (:Character {id: $a})-[r:OPINION_OF]->(:Character {id: $b}) RETURN r.score"
            for _pc in pids:
                _liked = False
                for _o in pids - {_pc}:
                    _r1 = conn.execute(_op_q, {"a": _pc, "b": _o})
                    if _r1.has_next():
                        _liked = int(_r1.get_next()[0] or 0) >= 20
                    elif _pc in player_ids:
                        _r2 = conn.execute(_op_q, {"a": _o, "b": _pc})
                        _liked = _r2.has_next() and int(_r2.get_next()[0] or 0) >= 20
                    if _liked:
                        break
                if _liked:
                    _pr = _p_map.get(_pc) or {}
                    _tr = (list(_pr.get("visible_traits") or []) + list(_pr.get("hidden_traits") or [])
                           if "visible_traits" in _pr else None)
                    _aff_r.comfort(conn, _pc, "company", now_min=now_min, traits=_tr)
        except StopIteration:
            pass
        except Exception as _cre:
            print(f"[affect] reckoning company comfort skipped: {_cre}")

        # INTIMACY, LOVERS AND BREAK-UPS ARE DEEDS (2026-10-06): the referee no
        # longer reads them from the talk. A bedding is the be_intimate /
        # lie_together handshake (db/handshake.py), which also makes the pair
        # lovers (db/lovers.py); a break-up is the break_up act. Prose never
        # changes the world.

        for item in (verdict.get("temp_traits_added") or []):
            tcid = _match_participant(item.get("name"), by_name)
            t_name = item.get("trait")
            if str(t_name).strip().lower() in ("drunk", "tipsy"):
                continue      # drink is a deed, in every lane
            if tcid and t_name:
                if str(t_name).strip().lower() in ("wounded", "wound"):
                    from db import conditions as _cond_r
                    _cond_r.add(conn, tcid, "wound", 1, now_min, source="reckoning",
                                detail="hurt sustained in parley", hp_cost=0)
                else:
                    _tte_r.add_temp_trait(conn, tcid, t_name, duration_minutes=1440, now_min=now_min, source="reckoning")
                applied.append(f"temp_trait:{t_name}:{tcid[:8]}")
    except Exception as _rex:
        print(f"[reckoning] temp trait / relationship elevation skipped: {_rex}")

    if transcript_lines:
        try:
            applied += _apply_learned(conn, verdict, participants,
                                      transcript_lines)
        except Exception as exc:
            print(f"[reckoning] the lessons went unrecorded: {exc}")
    return applied


def _apply_verdict(*args, **kwargs):
    """score_and_apply as ONE registered DB write section (world_manager.writing):
    the referee's model call is seconds of waiting, but the edge writes that
    follow it must not be caught under a save's or a quit's connection close.
    Refused only while the realm is closing, when there is nothing to apply to."""
    import world_manager
    with world_manager.writing("referee-apply") as ok:
        if not ok:
            return []
        # The referee's model call preceded this: write to the LIVE handle.
        args = (world_manager.live_conn(args[0]),) + tuple(args[1:])
        return score_and_apply(*args, **kwargs)


def reckon(conn, client, participants, transcript_lines, bracket_deltas,
           tag="reckoning", force_edges=None, bar_lover=False):
    """The full referee pass. Returns the applied-summary (empty on skip).
    `bracket_deltas` is accepted and ignored (see score_and_apply)."""
    def _forced_only():
        return _apply_verdict(conn, {}, participants, None, force_edges)

    if client is None or os.environ.get("SOVEREIGN_NO_LLM"):
        if force_edges:
            return _forced_only()
        return []
    if not transcript_lines or len(participants) < 2:
        return []
    from llm_util import chat_json
    try:
        reproaches = _reproach_lines(conn, participants)
    except Exception:
        reproaches = []
    verdict = chat_json(
        client, (_SYSTEM_WITH_PLAYER if any(p.get("is_player") for p in participants)
                 else _SYSTEM),
        _user_prompt(participants, transcript_lines, reproaches, conn=conn),
        temperature=0.3,      # a referee should be boring
        # Room for the `learned` block. An overrun truncates the JSON, chat_json
        # returns nothing, and the WHOLE verdict is lost — `self` included — so
        # a long confession scene would forfeit its emotional scoring precisely
        # BECAUSE it had so much to teach. `self` stays first in the schema.
        max_tokens=1100,
        timeout=45.0,
    )
    if not verdict:
        if force_edges:
            print(f"[{tag}] referee gave nothing — the turns stand, the "
                  "date's stakes land regardless")
            return _forced_only()
        print(f"[{tag}] referee gave nothing — the turns stand")
        return []
    # The transcript rides along so the referee's `learned` claims can be checked
    # against the slice it was ACTUALLY shown (the tail, MAX_TRANSCRIPT_LINES) —
    # never the full history, or a quote from an hour it never saw would validate.
    applied = _apply_verdict(conn, verdict, participants, bracket_deltas,
                             force_edges,
                             transcript_lines=transcript_lines[-MAX_TRANSCRIPT_LINES:],
                             bar_lover=bar_lover)
    if applied:
        print(f"[{tag}] " + "; ".join(applied[:8])
              + (f" (+{len(applied) - 8} more)" if len(applied) > 8 else ""))
    else:
        print(f"[{tag}] the referee found nothing to apply")
    return applied


def reckon_async(conn, client, participants, transcript_lines, bracket_deltas,
                 tag="reckoning", force_edges=None, bar_lover=False):
    """Fire the referee on a background thread — the box closes crisply and
    the verdict lands a few seconds later."""
    t = threading.Thread(
        target=lambda: _safe_reckon(conn, client, participants,
                                    transcript_lines, bracket_deltas, tag,
                                    force_edges, bar_lover),
        daemon=True)
    t.start()
    return t


def _safe_reckon(conn, client, participants, transcript_lines,
                 bracket_deltas, tag, force_edges=None, bar_lover=False):
    # A background JOB (LLM-bound): a save/quit sees it and logs it; its edge
    # writes are the _apply_verdict write section inside reckon().
    import world_manager
    with world_manager.background_job("referee") as _job_ok:
        if not _job_ok:
            return
        _safe_reckon_body(conn, client, participants, transcript_lines,
                          bracket_deltas, tag, force_edges, bar_lover)


def _safe_reckon_body(conn, client, participants, transcript_lines,
                      bracket_deltas, tag, force_edges=None, bar_lover=False):
    try:
        reckon(conn, client, participants, transcript_lines,
               bracket_deltas, tag=tag, force_edges=force_edges,
               bar_lover=bar_lover)
    except Exception as e:
        print(f"[{tag}] reckoning failed (the turns stand): {e}")
