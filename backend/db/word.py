"""Word — the ONE door by which news reaches the lord (2026-09-23).

THE RULE (the user's, 2026-09-03 and again 2026-09-23): there are no
notifications. The lord never "just knows" a thing that happens out of his
sight. It reaches him BY MOUTH — a servant comes to him and says it, in their
own voice — or BY POST — a letter carried along the roads — or he does not
hear it at all. And no word is canned: every spoken or written line is the
model's, in the speaker's voice, or it is not said.

So every engine that used to append "Word comes that ..." to the events feed
now calls `send_word` instead, with the FACTS as plain sentences. The facts are
DATA for the model — the servant's opening writer (`idle_engine._write_opening`,
through `why`) or the letter drafter below — and are never shown to the player
as they stand. What the player sees is the servant's own words, the letter's
own body, and afterwards a factual journal line written in names he knows.

THE QUEUE IS NOT NEW. An EventNode whose detail carries `news_at` and which the
lord has not yet heard of is "news he has not heard" — death_narrative and
war_engine already kept news that way. This module records the facts, the scope
and the delivery state on the same node (`detail.word`), and delivers through
the two living channels instead of the toast:

  household / here   a servant of the house walks to the lord and says it
                     (idle_engine._begin_search -> _stage_arrival -> the
                     opening writer with why = the facts). Delivered when the
                     line is delivered at /api/approach/opening: then, and only
                     then, the deed or event is learned and the journal gets the fact.
                     'household' waits while the lord is away from his seat;
                     past AWAY_LETTER_MIN away, his steward writes instead.
                     'here' is word for wherever he stands now (the muster he
                     planned, the council at his table, his page's errand).
  far                word travels only along TIES. The event's house must be
                     tied to the lord — kin, liege or vassal, or someone who
                     has met him and thinks well of him. The tied soul (or the
                     house's head, or the steward where it happened) writes;
                     one letter carries every fact from that sender within
                     FAR_BATCH_WINDOW_MIN; it is minted at the origin and the
                     real courier chain carries it, so distance is the delay.
                     With no tie there is no letter.

No LLM ever runs on a request thread here: the letter drafter rides
tick_engine.queue_background and its text lands on a later pass; the opening
writer is idle_engine's own background job. A failed draft is no letter this
pass — never a canned body.
"""
import json
import os as _os
import re
import threading
import zlib
from datetime import date as _date_cls

from db import pass_memo

HOUSEHOLD = "household"
HERE = "here"
FAR = "far"

# The opening writer is asked for "one or two short sentences" — a visit
# carries at most this many facts; the rest wait for the next visit.
MAX_FACTS_PER_VISIT = 2
# Household word waits while the lord is on the road; past this, his steward
# writes to him instead (the user's ruling: "more than three days").
AWAY_LETTER_MIN = 3 * 1440
# A secret plot's named bearer missing from the keep this long: his word goes
# far, as a letter he writes. A household pass tries at most this many sends.
STRAND_GRACE_MIN = 180
MAX_SEND_TRIES = 4
# 'here' word (a muster, a council, an errand's end) belongs to the moment;
# undelivered this long, the moment is gone.
HERE_TTL_MIN = 1440
# A far sender sits down to write the day after the news reaches them, and
# one letter carries everything they have to tell within this window.
FAR_WRITE_DELAY_MIN = 1440
FAR_BATCH_WINDOW_MIN = 3 * 1440
FAR_PASS_GAP_MIN = 60          # the far pass looks at most once a game hour
FAR_RETRY_MIN = 6 * 60         # a failed draft is tried again after this
# A bearer who has left the lanes (no hunt, no staged approach, not in talk
# with the lord) without the word being spoken is released after this many
# minutes-or-pulses; one still busy with it is given up on after CARRY_MAX.
CARRY_GRACE = 12
CARRY_MAX = 240
MAX_CARRY_TRIES = 4
# (game minutes, pulses) before a word that was not spoken is tried again —
# whichever runs out first (idle_engine._elapsed's dual-clock law: the clock
# stands still while the lord does).
CARRY_BACKOFF = ((0, 0), (30, 6), (120, 24), (360, 72))
# Nobody could go this pass (all busy, the lord deep in talk): look again
# after this many minutes-or-pulses rather than on every pulse.
NOBODY_HOLD = 3
# "HAS_MET with regard": their opinion of the lord at least this.
REGARD_MIN = 10
ADULT_AGE = 14
LOOKBACK_DAYS = 30             # open far word older than this lapses
# Non-urgent household walk-ups skip non-obligated souls this hostile to the
# lord; urgent / mandatory word (council summons, death, grave illness, war)
# falls back to them only if no willing bearer is available.
BEARER_HOSTILE_OPINION = -20
_MANDATORY_WORD_KINDS = frozenset({
    "council", "death", "illness", "war", "siege", "raid", "birth",
})
# The opening pace (db/opening_pace.py) never holds these: mandatory word, and a live arrival (a
# guest or visitor come to the gate is announced as he comes, not a day later).
_PACE_FREE_KINDS = _MANDATORY_WORD_KINDS | {"guest_arrived", "visitor_arrived"}
# Mundane / private news suppressed from "Hear his news" while a formal
# council sitting is live (the table hears council business, not hall gossip).
_SITTING_OMIT_KINDS = frozenset({
    "deed_report", "gossip", "spymaster_find", "plot_report",
    "blackmail", "errand", "pursuit", "visit", "cell_whisper",
})

# Word ABOUT a soul's own cause or wrongdoing (deeds book P9): its FIRST subject is the accused,
# and they never carry or write it (preventing self-snitching rumors). The one wronged still may,
# as deed_parties allows a victim.
_FIRST_SUBJECT_IS_ACCUSED = frozenset({
    "grievance_lapsing", "own_cause_held", "deed_report", "gossip",
    "spymaster_find", "plot_report", "blackmail", "rumor", "scandal",
    "cell_whisper", "vampire_frenzy",
})


def _word_parties(w):
    """The soul a word's own kind bars from carrying or writing it (see _FIRST_SUBJECT_IS_ACCUSED)."""
    if (w.get("kind") or "") not in _FIRST_SUBJECT_IS_ACCUSED:
        return set()
    return {str(c) for c in (w.get("subjects") or [])[:1] if c}


_OPEN_STATES = ("pending", "carrying")
_TOKEN_RE = re.compile(r"\{\{cid:([^}]+)\}\}")
_TOKEN_OPEN = "{{cid:"

_LOCK = threading.RLock()
_PASS_LOCK = threading.Lock()   # one pass at a time: the pulse and the clock race
_index = {"conn": None, "ids": set()}     # ev_ids with open word, per world
_carrying = {}      # bearer cid -> {"ev_ids", "min", "tick", "why"} (live only)
_drafts = []        # [(sender, ev_ids, body|None)] landed by the drafter
_drafting = set()   # ev_ids whose letter waits for, or is at, the drafter
_to_draft = []      # [(sender, ev_ids, payload)] waiting for the slot
_far_last = {"min": -10 ** 9}
_retry_ticks = {}   # ev_id -> pulse tick after which a retry may go (live only)
_hold = {"min": -10 ** 9, "tick": -10 ** 9}   # nobody-could-go backoff


# ---------------------------------------------------------------------------
# The news-letter drafter's system prompt (Tree C). Written by the
# orchestrator; placed VERBATIM. Static on purpose (KV cache): every variable
# rides the user message as JSON. The no-example-lines law applies: it
# describes habits, it quotes no sample phrasing.
# ---------------------------------------------------------------------------
from db.letter_form import LETTER_PARTS_RULE, GIST_FIELD_TEXT  # noqa: E402

# What each kind of soul-voiced letter IS (user, 2026-11-03; the orchestrator's
# words). A letter written for one of these purposes carries `purpose` in its
# drafter payload; the model writes it, or it waits (NO CANNED VOICE).
LETTER_PURPOSES = {
    "kin_home": "a letter home from family: the writer's own news of home and of "
                "the household, and their feeling for the one they write to",
    "love": "a secret letter from a lover: what the writer feels and wants, said "
            "as they would dare to put it in writing",
    "cover": "a short covering letter in the sender's own voice to go with the "
             "sealed instrument below: what they want of the lord and how they "
             "say it, without restating the instrument's terms",
    "officer_digest": "the {office}'s letter to the lord on today's business: each "
                      "matter below, plainly, in the officer's own voice; what it "
                      "is, what it needs of the lord, and by when",
    "petition": "a petition by letter to the lord: what the writer asks of him and "
                "why, in their own voice, as humbly or boldly as they are",
    # visits epic (11-05): an NPC proposes a visit to the lord (visits.npc_propose_to_lord).
    # The day and the stay ride in the facts; the reason for the visit is a fact too.
    # regency (11-05): the regent's account to the CHILD lord of what he decided in the
    # child's name (regency_rule.tell_digest). Nothing is asked of the reader.
    "regent_digest": "the regent's letter to the young lord in whose name he rules: what he has "
                     "decided for the realm since he last wrote, each matter below plainly and "
                     "why, as this regent would account to his ward - dutiful, fond, curt or "
                     "self-serving by his nature; it asks nothing of the reader",
    "visit_proposal": "a letter proposing a visit: the writer either asks leave to come "
                      "to the lord's keep or asks the lord to come to theirs, on the day "
                      "and for the stay the facts give; why they want it and what they "
                      "hope of it, in their own voice, and a request for his answer",
    # visits & letters epic follow-up B (11-05): a letter between two OTHER souls that the
    # lord's agent copied (spy_staff.mint_intercept). The orchestrator writes its text; an
    # EMPTY entry means no "purpose" key rides in the drafter's payload (_letter_payload).
    # 11-05: an NPC<->NPC letter a spy copied for the lord (spy_staff.mint_intercept): the
    # writer wrote it to its recipient, never to the lord - it must read as that private letter.
    "intercepted": "a private letter from the writer to its reader, never meant for any other "
                   "eyes: what the facts below say passes between them, in the writer's own "
                   "voice and the bond between those two, with no thought that a third might "
                   "read it",
    # Living Towns (11-11): a town's letter to the lord after its Michaelmas choosing of its
    # reeve (db/reeve_choosing.py). The orchestrator's text, verbatim (WP-R2); the facts ride in
    # the draft (who is chosen, who is set aside, the why).
    "reeve_choice": "the town's letter to its lord after the Michaelmas choosing, in the writer's "
                    "own voice: whom the town has chosen as its reeve for the year, or that it "
                    "keeps the one it had, and why, as the facts below give it; it asks the lord "
                    "to confirm the choice",
    # Living Towns (11-12): a family's letter to its lord about a rite of their town - a wedding, a
    # baptism or a burying (db/town_rites.py). The facts carry who, which rite, where and when.
    # PROMPT TEXT - orchestrator owns wording
    "town_rite": "a family's letter to their lord about a rite in their town - a wedding, a child's "
                 "baptism or naming, or a burying - as the facts below give it: who, where and "
                 "when; it asks the lord to come",
    # Dungeon Living Cells & House Arrest: a captive's smuggled plea slipped past the captor's watch
    "smuggled_plea": "a secret plea smuggled out of captivity by a prisoner: written in haste and "
                     "urgency to kin, a liege, or an ally, conveying what the facts below state "
                     "about their plight and captor, and appealing for ransom, rescue, or word",
    # Living Council: Chancellor eve/morning check when no business stands on the agenda
    "council_check": "the chancellor's brief letter to the lord before a scheduled council sitting "
                     "when no business or fresh reports stand on the agenda: stating plainly that "
                     "nothing waits for the table and asking whether to stand the sitting down or "
                     "hold it anyway",
}

_NEWS_LETTER_SYS = (
    "You write one letter that carries news to a lord, in the voice of the person who "
    "sends it, in the year 1066. The user message is JSON: the sender (name, station, "
    "nature, and how they stand with the lord), how the sender styles the lord, where the "
    "letter is written, and the facts the letter must carry. When it also carries a frame, "
    "the frame says who writes and in what bond to the lord they stand: write as that.\n"
    "Carry every fact you are given and nothing more. Invent no event, no name, no date, "
    "no cause and no number that the facts do not hold. You may say what the news means "
    "to the sender and how they feel about it, in their own nature.\n"
    "Write as this sender writes. Their station decides how they address a lord and how "
    "they close; their nature decides the warmth or the coldness, the length of their "
    "sentences and what they dwell on. A clerk writing for a great house is formal, kin "
    "may be plain, a rival may be cool. No two senders should sound alike.\n"
    "Tell the news in the order it matters to the sender, not the order it is listed.\n"
    "First person, period voice, plain words a letter of 1066 could hold, no modern idiom. "
    "The body as long as this sender would make it: a few lines or a full page of up to 400 "
    "words, by their nature, their bond to the reader and what there is to say. No stage "
    "directions.\n"
    "When the message carries a \"purpose\", that is the kind of letter this is: write that "
    "kind, and let the facts be only the matters it must hold. When it carries "
    "\"letters_between_you\", those are the letters already passed between the writer and "
    "this reader: remember them as the writer would, and do not repeat them. For a purpose "
    "letter the facts give only the bond and the setting: the writer may say what they feel "
    "and what their own days hold, in their nature, but names no person, sum or date that "
    "neither the facts nor the letters between you hold. A purpose letter may be to someone "
    "who is not the writer's lord: then 'the lord' in these rules means its reader, and the "
    "styling given is how the writer addresses them.\n"
    "When it carries \"what_you_know\", that is the writer's own mind: who they are, who the "
    "reader is to them (kin, friend, lover, rival, liege), what they remember of the reader "
    "and their exact feelings toward them. Whatever kind of letter this is, news or business "
    "or longing, it is that person writing to that reader, and it sounds like them: the bond "
    "decides the greeting, the warmth and the closing as surely as the station does.\n"
    + LETTER_PARTS_RULE + "\n"
    'Reply STRICT JSON: {"greeting": "<the opening line>", "body": "<the letter>", '
    '"closing": "<the last words before the name>", "gist": "<'
    + GIST_FIELD_TEXT + '>"}'
)
# User message shape (built by code, json.dumps):
# {"sender": {"name": str, "station": str, "nature": str, "regard_for_lord": str},
#  "lord": str,            # how THIS sender styles the lord ("my lord Cuthbert", "cousin")
#  "written_at": str,      # the place the letter is written
#  "facts": [str, ...]}    # plain factual sentences composed by code from EventNodes
# Call like post_engine._llm_reply: response_format json_object, thinking_budget_tokens 0,
# temperature ~0.8, max_tokens ~700, timeout ~40 s; None on failure -> the letter is NOT sent
# (no canned fallback body — silence beats a canned letter); retry on a later pass.


# ---------------------------------------------------------------------------
# Small helpers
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


def _crc(s):
    return zlib.crc32(str(s).encode("utf-8")) & 0xFFFFFFFF


def _now(conn):
    from db import drama_engine as de
    return de.now_abs(conn)


def _tick():
    try:
        from db import idle_engine as ie
        return ie._pulse_tick["n"]
    except Exception:
        return 0


@pass_memo.memo("word.player_id", r"roles")
def player_id(conn):
    """The player's cid, or None. ONE pass-memoised read shared by word, faith_spread and life_deeds
    (each keeps its own empty-result type). Any write naming `roles` drops it: succession rekeys
    'Player' mid-pass (heir_seat)."""
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def _player(conn):
    return player_id(conn)


def tok(cid):
    """A name slot in a fact. Rendered with the true name for whoever speaks
    or writes the news (they are inside it), and with the name the LORD
    knows — or what he would call a stranger — in his journal."""
    return f"{_TOKEN_OPEN}{cid}}}}}" if cid else "someone"


def _true_name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return (row[0] if row else None) or "someone"


def _is_female_lord(conn, cid):
    if not conn or not cid:
        return False
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.gender", {"id": cid})
        return bool(row and (row[0] or "") == "Female")
    except Exception:
        return False


_GENERIC_PLACE_WORDS = frozenset({
    "keep", "castle", "town", "village", "city", "hall", "manor", "fort", "hamlet",
    "market", "church", "cathedral", "abbey", "priory", "mill", "inn", "mine", "gate", "port", "harbour",
})
_PLACE_FOLLOW_WORDS = (
    "in|at|on|of|to|from|for|by|with|near|under|over|between|and|or|but|as|than|that|which|who|where|when|"
    "while|until|before|after|since|was|were|is|are|has|have|had|will|would|may|might|can|could|must|shall|"
    "should|stands|lies|sits|holds|keeps|fell|rose|burned"
)
_DBL_THE_RE = re.compile(r"\b([Tt]he)\s+the\b")
_INFORMANT_KINDS = frozenset({"spymaster_find", "plot_report", "carrier_report", "inquire", "look_into", "cell_whisper"})
_INFORMANT_JOURNAL_TMPLS = (
    "{who} brought me word: {body}",
    "{who} brought me word in private: {body}",
    "{who} brought me word of what was uncovered: {body}",
)
_INFORMANT_SPAN_TMPLS = (
    "{who} brings you word: {body}",
    "{who} brings you word in confidence: {body}",
    "{who} brings you word of what was found: {body}",
)


def _format_report_line(who, body, kind, key, *, span=False):
    who_s = f"{who[:1].upper()}{who[1:]}" if who else "Someone"
    if kind in _INFORMANT_KINDS:
        tmpls = _INFORMANT_SPAN_TMPLS if span else _INFORMANT_JOURNAL_TMPLS
        return tmpls[_crc(f"report|{kind}|{key}") % len(tmpls)].format(who=who_s, body=body)
    return f"{who_s} {'brings you' if span else 'brought me'} word: {body}"


def _proper_place_re(conn):
    if conn is None: return None
    gen = None
    try:
        import kuzu_stmt_cache as _ksc
        if _ksc._installed[0] and not _ksc.in_transaction(conn):
            gen = _ksc.loc_topo_gen()
            hit = conn.__dict__.get("_sov_proper_place_re")
            if hit is not None and hit[0] == gen: return hit[1]
    except Exception: gen = None
    try:
        names = sorted({str(r[0]).strip() for r in _rows(
            conn, "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village', 'Fortification', 'Hamlet'] RETURN l.name") if r and r[0]}, key=len, reverse=True)
    except Exception: return None
    proper = [n for n in names if len(n) >= 3 and n[0].isupper() and not n.lower().startswith("the ") and n.lower() not in _GENERIC_PLACE_WORDS]
    pat = re.compile(r"(?<![A-Za-z])(?i:the)\s+(" + "|".join(re.escape(n) for n in proper) + r")(?=$|[^A-Za-z\s]|\s+(?:" + _PLACE_FOLLOW_WORDS + r")\b)") if proper else None
    if gen is not None:
        try: conn.__dict__["_sov_proper_place_re"] = (gen, pat)
        except Exception: pass
    return pat


def strip_place_article(conn, text):
    """Strip duplicated 'the ' before proper settlement/castle names while keeping legitimate 'the ' phrases."""
    s = str(text or "")
    if not s or "the " not in s.lower(): return s
    s = _DBL_THE_RE.sub(r"\1", s)
    pat = _proper_place_re(conn)
    return pat.sub(r"\1", s) if pat is not None else s


def polish_lord_text(conn, text, viewer=None):
    """Normalize player-facing wording, female lord pronouns, and duplicated 'the ' before place names."""
    s = str(text or "")
    if not s: return s
    if "the player's service" in s:
        s = s.replace("the player's service", "your service" if viewer is not None else "the lord's service")
    if viewer is not None and ("in his absence" in s.lower() or "waiting for him" in s.lower()) and _is_female_lord(conn, viewer):
        s = s.replace("in his absence", "in her absence").replace("In his absence", "In her absence")
        s = s.replace("waiting for him", "waiting for her").replace("Waiting for him", "Waiting for her")
    return strip_place_article(conn, s)


def render(conn, text, viewer=None):
    """Fill the name slots. viewer=None: true names (the teller's side).
    viewer=<lord>: what he knows, else how he would name a stranger."""
    def _sub(m):
        cid = m.group(1)
        if viewer is None:
            return _true_name(conn, cid)
        try:
            from db import death_narrative as dn
            return dn._known_name(conn, viewer, cid)[0]
        except Exception:
            return "someone"
    out = _TOKEN_RE.sub(_sub, str(text or ""))
    out = polish_lord_text(conn, out, viewer=viewer)
    return out[:1].upper() + out[1:] if out else out


def _age(conn, cid, now_min):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob", {"id": cid})
    if not row or not row[0]:
        return None
    try:
        from db import drama_engine as de
        day = de.date_of_abs(now_min)
        dob = row[0]
        return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))
    except Exception:
        return None


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.is_dead, false)", {"id": cid})
    return bool(row) and not bool(row[0])


_PLACE_TYPES = ("Fortification", "Settlement", "Village")


def _build_loc_tree(conn):
    type_of = {lid: (lt or "") for lid, lt in _rows(conn, "MATCH (l:LocationNode) RETURN l.id, l.type") if lid}
    p_tmp, c_tmp = {}, {}
    for pid, cid in _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) RETURN p.id, c.id"):
        if pid and cid:
            p_tmp.setdefault(cid, set()).add(pid)
            c_tmp.setdefault(pid, set()).add(cid)
    return ({k: tuple(sorted(v)) for k, v in p_tmp.items()},
            {k: tuple(sorted(v)) for k, v in c_tmp.items()},
            type_of)


@pass_memo.snapshot("loc.tree", r"CONTAINS|\btype\b|LocationNode")
def _loc_tree_pm(conn):
    return _build_loc_tree(conn)


def loc_tree(conn):
    """Immutable world LocationNode topology: (parents_of, children_of, type_of).
    Cached per-connection on kuzu_stmt_cache.loc_topo_gen() outside explicit txns."""
    if conn is None:
        return None
    try:
        import kuzu_stmt_cache as _ksc
        use_cache = bool(_ksc._installed[0] and not _ksc.in_transaction(conn))
    except Exception:
        _ksc, use_cache = None, False
    if use_cache:
        gen = _ksc.loc_topo_gen()
        hit = conn.__dict__.get("_sov_loc_tree")
        if hit is not None and hit[0] == gen:
            return hit[1]
        tree = _build_loc_tree(conn)
        if _ksc.loc_topo_gen() == gen and not _ksc.in_transaction(conn):
            conn.__dict__["_sov_loc_tree"] = (gen, tree)
        return tree
    return _loc_tree_pm(conn)


def place_of(conn, loc_id, *, keep_hamlet=False):
    """The fort / settlement / village at or above a location (CONTAINS
    walked up, since LOCATED_IN does not nest)."""
    tree = loc_tree(conn) if loc_id else None
    parents_of, type_of = (tree[0], tree[2]) if tree is not None else (None, None)
    cur = loc_id
    for _hop in range(6):
        if not cur:
            return None
        if type_of is not None:
            if cur not in type_of:
                return None
            lt = type_of[cur]
        else:
            row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": cur})
            if not row:
                return None
            lt = row[0]
        if lt in _PLACE_TYPES or (keep_hamlet and lt == "Hamlet"):
            return cur
        if lt == "Hamlet":
            brow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": cur})
            try:
                return str(((json.loads(brow[0] or "{}") if brow else None) or {}).get("fort_id") or "") or None
            except (TypeError, ValueError):
                return None
        if parents_of is not None:
            ps = parents_of.get(cur)
            cur = ps[0] if ps else None
        else:
            up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                            "(l:LocationNode {id: $id}) RETURN p.id ORDER BY p.id "
                            "LIMIT 1", {"id": cur})
            cur = up[0] if up else None
    return None


def _origin_place_of(conn, sender, fallback=None):
    """Sender's actual origin settlement/village/fort (reuses place_of CONTAINS climb)."""
    if conn and sender:
        try:
            from db import post_engine as _pe_op
            p = _pe_op.place_of_char(conn, sender)
            if p: return p
        except Exception: pass
        for rel in ("SLEEPS_AT", "LOCATED_IN", "HEADS"):
            try: row = _one(conn, f"MATCH (c:Character {{id: $id}})-[:{rel}]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"id": sender})
            except Exception: row = None
            if row and row[0]:
                found = place_of(conn, row[0], keep_hamlet=True)
                if found: return found
    return (place_of(conn, fallback, keep_hamlet=True) or str(fallback)) if fallback else None


def seat_of(conn, pid):
    """The lord's own roof: where his bed is (post_engine.place_of_char —
    the bed does not move when he rides out)."""
    try:
        from db import post_engine
        return post_engine.place_of_char(conn, pid)
    except Exception:
        return None


def _locations():
    try:
        import tick_engine
        return tick_engine._get_locations()
    except Exception:
        return {}


def lord_place(conn, pid, locations=None):
    """Where the lord stands now: the place around his live room, else
    around his LOCATED_IN anchor."""
    locations = locations if locations is not None else _locations()
    room = (locations or {}).get(pid)
    if room:
        return place_of(conn, room)
    row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                     "(l:LocationNode) RETURN l.id", {"id": pid})
    return place_of(conn, row[0]) if row else None


def _lord_travelling(conn, pid):
    try:
        from db import post_engine
        return pid in post_engine._travelling(conn)
    except Exception:
        return False


def _lord_in_talk(pid):
    try:
        from db import idle_engine as ie
        m = ie._main_live()
        return bool(m and pid in (getattr(m, "active_parley_members", None)
                                  or ()))
    except Exception:
        return False


def steward_of(conn, place):
    """The living steward of a place, or None."""
    if not place:
        return None
    try:
        from db.household_generator import role_key_of
        from db import post_engine
        cands = sorted(c for c, roles in post_engine._fort_staff(conn, place)
                       if role_key_of(roles or []) == "steward")
        return cands[0] if cands else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# The record on the EventNode
# ---------------------------------------------------------------------------

def _load(conn, ev_id):
    row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
               {"id": ev_id})
    if not row:
        return None
    try:
        det = json.loads(row[0]) if row[0] else {}
    except (TypeError, ValueError):
        det = {}
    return det if isinstance(det, dict) else {}


def _save(conn, ev_id, det):
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": ev_id, "d": json.dumps(det)})


def _council_heard(conn):
    """The word that the council sat without the lord has reached him (spoken,
    read, or lapsed - so advice is never lost): its recommendations enter the
    docket (bug inbox 10-21 eve: no omniscience). Never raises."""
    try:
        from db import council_recs
        council_recs.mark_delivered(conn)
    except Exception as exc:
        print(f"[word] council advice not marked heard: {exc}")


def _set_state(conn, ev_id, state, **extra):
    det = _load(conn, ev_id)
    if det is None or not isinstance(det.get("word"), dict):
        return None
    det["word"]["state"] = state
    det["word"].update(extra)
    _save(conn, ev_id, det)
    if state == "lapsed" and det["word"].get("kind") == "council_held":
        _council_heard(conn)       # the word's grace ran out: the advice is not lost
    with _LOCK:
        if state in _OPEN_STATES:
            _index["ids"].add(ev_id)
        else:
            _index["ids"].discard(ev_id)
            _retry_ticks.pop(ev_id, None)
    return det


def _ensure_index(conn):
    """Open word lives in memory as a set of event ids, rebuilt from the
    graph once per world (a restart, a world switch). The pulse then reads a
    handful of nodes, never the whole event table."""
    with _LOCK:
        if _index["conn"] is conn:
            return
        ids = set()
        try:
            for ev_id, detail in _rows(
                    conn, "MATCH (e:EventNode) WHERE e.detail CONTAINS "
                          "'\"word\": {' RETURN e.id, e.detail"):
                try:
                    w = (json.loads(detail) or {}).get("word") or {}
                except (TypeError, ValueError):
                    continue
                if w.get("state") in _OPEN_STATES:
                    ids.add(ev_id)
        except Exception as exc:
            print(f"[word] index rebuild failed: {exc}")
        _index["conn"] = conn
        _index["ids"] = ids
        print(f"[word] {len(ids)} word(s) not yet brought to the lord")


def _open_items(conn):
    _ensure_index(conn)
    out = []
    with _LOCK:
        ids = sorted(_index["ids"])
    for ev_id in ids:
        det = _load(conn, ev_id)
        w = (det or {}).get("word")
        if not isinstance(w, dict) or w.get("state") not in _OPEN_STATES:
            with _LOCK:
                _index["ids"].discard(ev_id)
            continue
        out.append((ev_id, det, w))
    out.sort(key=lambda t: (int(t[1].get("news_at") or 0), t[0]))
    return out


def open_case_ids(conn):
    """The case ids carried by word still on its way to the lord (pending or carrying)."""
    return {str(c) for _e, _d, w in _open_items(conn) for c in (w.get("case_ids") or [])}


def _lord_knows(conn, pid, ev_id, w=None):
    try:
        if w is None and ev_id:
            det = _load(conn, ev_id) or {}
            w = det.get("word") if isinstance(det.get("word"), dict) else det
        did = (w or {}).get("deed_id") or ""
        if did:
            from db import deeds
            return bool(deeds.via_of(conn, pid, did))
        if ev_id:
            from db import drama_engine as de
            return de.event_seen(conn, pid, ev_id)
    except Exception:
        pass
    return False


def _retry_due(ev_id, w, now_min):
    """A backed-off word may go again once EITHER clock has run the wait
    out: game minutes, or pulses while the lord stands still."""
    at = int(w.get("retry_at") or 0)
    if at <= now_min:
        return True
    with _LOCK:
        t = _retry_ticks.get(ev_id)
    return t is not None and _tick() >= t


# ---------------------------------------------------------------------------
# Ties — who would write to the lord at all
# ---------------------------------------------------------------------------

def _kin(conn, cid, betrothed=True):
    """Blood and marriage: spouse, parents, children, siblings, the widowed
    and the betrothed. Undirected; the dead included (a dead brother is
    still the tie that makes his house write). `betrothed=False` leaves the
    promise out: the _salutation fallback must not call a promised stranger
    "brother" or "sister" (Argon F4) - while far_sender, which only asks who
    would WRITE, keeps the betrothed."""
    out = set()
    edges = ("MARRIED_TO|IS_PARENT_OF|IS_CHILD_OF|WIDOW_OF|BETROTHED_TO"
             if betrothed else "MARRIED_TO|IS_PARENT_OF|IS_CHILD_OF|WIDOW_OF")
    for (k,) in _rows(conn, f"MATCH (a:Character {{id: $id}})-[:{edges}]-"
                            "(b:Character) RETURN DISTINCT b.id", {"id": cid}):
        out.add(k)
    for (k,) in _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->"
                            "(a:Character {id: $id}), (p)-[:IS_PARENT_OF]->"
                            "(b:Character) WHERE b.id <> $id "
                            "RETURN DISTINCT b.id", {"id": cid}):
        out.add(k)
    out.discard(cid)
    return out


def _feudal(conn, a, b):
    """Liege or vassal: a title one holds stands under (or over) a title the
    other holds."""
    try:
        return bool(_one(
            conn,
            "MATCH (x:Character {id: $a})-[:HOLDS_TITLE]->(t:TitleNode)"
            "-[:DE_FACTO_VASSAL_OF|DE_JURE_VASSAL_OF]-(u:TitleNode)"
            "<-[:HOLDS_TITLE]-(y:Character {id: $b}) "
            "RETURN t.id ORDER BY t.id LIMIT 1", {"a": a, "b": b}))
    except Exception:
        return False


def _met_with_regard(conn, cid, pid):
    try:
        met = _one(conn, "MATCH (a:Character {id: $a})-[:HAS_MET]-"
                         "(b:Character {id: $b}) RETURN b.id ORDER BY b.id "
                         "LIMIT 1", {"a": cid, "b": pid})
        if not met:
            return False
        from db import idle_engine as ie
        return ie._rel_score(conn, cid, pid, "OPINION_OF") >= REGARD_MIN
    except Exception:
        return False


def _tie(conn, pid, cid, lord_kin):
    """0 = no tie; higher is closer (kin 3, liege/vassal 2, regard 1)."""
    if not cid or cid == pid:
        return 0
    if cid in lord_kin:
        return 3
    if _feudal(conn, cid, pid):
        return 2
    if _met_with_regard(conn, cid, pid):
        return 1
    return 0


def _can_write(conn, cid, pid, now_min):
    if not cid or cid == pid or not _alive(conn, cid):
        return False
    age = _age(conn, cid, now_min)
    return age is None or age >= ADULT_AGE


def _house_head(conn, members, pid, now_min):
    best, best_rank = None, 0
    tier_rank = {"Emperor": 5, "King": 4, "Duke": 3, "Count": 2, "Baron": 1}
    for cid in sorted(members):
        if not _can_write(conn, cid, pid, now_min):
            continue
        for (tier,) in _rows(conn, "MATCH (c:Character {id: $id})-"
                                   "[:HOLDS_TITLE]->(t:TitleNode) RETURN t.tier",
                             {"id": cid}):
            r = tier_rank.get(str(tier), 0)
            if r > best_rank:
                best, best_rank = cid, r
    return best


def far_sender(conn, pid, subjects, place, now_min=None):
    """Who writes to the lord of this, or None (no tie: no letter).

    The event's HOUSE is its subjects and their kin. It must hold someone
    tied to the lord. The closest tied soul who can hold a pen writes; if
    the tie is the dead (a brother's death), the house's titled head writes;
    failing that, the steward of the place it happened."""
    now_min = now_min if now_min is not None else _now(conn)
    house = []
    for s in subjects or []:
        if s and s != pid and s not in house:
            house.append(s)
    for s in list(house):
        for k in sorted(_kin(conn, s)):
            if k != pid and k not in house:
                house.append(k)
    if not house:
        return None
    lord_kin = _kin(conn, pid)
    tied = [(t, c) for c in house for t in (_tie(conn, pid, c, lord_kin),) if t]
    if not tied:
        return None
    tied.sort(key=lambda x: (-x[0], house.index(x[1])))
    for _t, c in tied:
        if _can_write(conn, c, pid, now_min):
            return c
    head = _house_head(conn, house, pid, now_min)
    if head:
        return head
    stw = steward_of(conn, place)
    return stw if stw and stw != pid else None


# ---------------------------------------------------------------------------
# THE DOOR
# ---------------------------------------------------------------------------

def send_word(conn, *, facts, subjects, origin_id, scope, kind, ev_id=None,
              bearer=None, sender=None, at_minute=None, room_id=None,
              urgent=False, until=None, deed_id=None, case_ids=None,
              contract_ids=None, belief=None, belief_from=None,
              plot_invite_ids=None, ask_only=False, frame=""):
    """Record news for the lord and let it travel. Returns the event id, or
    None when no word goes (no lord; he saw it himself; far with no tie).

    facts      plain sentences composed by code from the event's data; may
               carry tok(cid) name slots. DATA for the model — never shown
               to the player as written.
    subjects   the souls the news is about (the tie is sought among them
               and their kin).
    origin_id  where it happened (any location; the place above it counts).
    scope      'household' (it happened at his seat: told there), 'here'
               (told wherever he stands now), 'far', or 'auto' (household
               when it happened at his seat; here when it happened where he
               stands now, away from his seat - a castle he is visiting -
               with a letter as the fallback if no one tells him in time;
               else far).
    kind       a short word for the log and a created node's template key.
    ev_id      the event's own node when it has one (a death beat, a war
               event, a sickbed, a council sitting); else one is created.
    bearer     household/here: who should carry it, if they can.
    sender     far: who writes, overriding the tie search.
    room_id    where it happened: a lord standing there saw it himself.
    urgent     the walk-up skips the one-at-a-time audience queue.
    until      game minute after which the word is moot and lapses.
    deed_id    the Deed this word reports (a deed_report): on delivery the
               lord KNOWS the deed 'told' (deeds.learn), so he may press it
               himself (user, 2026-10-12).
    case_ids   the court cases this word reports (the page's daily word,
               db/daily_word.py): on delivery each is marked told to the
               lord (justice_engine.mark_lord_told) and its deed learnt, so
               it comes onto his docket (user, 2026-10-19).
    contract_ids  the match contracts (db/contracts.py) the letter that
               carries this word tells the lord of when he READS it: the
               drafted letter is sealed with them (deed reactions P3 - the
               ruler's own letter, never a fixed body).
    ask_only   household/here: the bearer HOLDS the news and never walks up -
               it waits for the lord to ask ('Hear his news', ruling c6b.2 A;
               carriers.py). Away from his seat it still goes by letter.
    frame      far: the sender-and-station framing the letter drafter is given
               as its own payload field (carriers.letter_frame), never one of
               the facts.
    plot_invite_ids  the plots a KNOCK invites the lord into (C5,
               db/plot_schemes.py): the invitation is 'awaiting' his answer
               only when this word reaches him (a bearer's walk-up, or the
               letter that carries it, opened) - never before. It is no
               informer's report: the inviting leader is not branded one.
    """
    facts = [str(f).strip() for f in (facts or []) if str(f or "").strip()]
    if not facts:
        return None
    pid = _player(conn)
    if not pid:
        return None
    subjects = [s for s in (subjects or []) if s and s != pid]
    now_min = _now(conn)
    at = int(at_minute) if at_minute is not None else now_min
    place = place_of(conn, origin_id) if origin_id else None
    if not place:
        try:
            from db import post_engine
            for s in subjects:
                place = post_engine.place_of_char(conn, s)
                if place:
                    break
        except Exception:
            place = None
    seat = seat_of(conn, pid)
    far_fallback = False
    if scope == "auto":
        # His seat -> told at home; the place he STANDS in (a castle he is
        # visiting) -> told there and then, and if nobody tells him before the
        # moment is gone it becomes the letter it would otherwise have been
        # (far_fallback, see _expire_here); anywhere else -> a letter.
        if place and seat and place == seat:
            scope = HOUSEHOLD
        elif place and place == lord_place(conn, pid) \
                and not _lord_travelling(conn, pid):
            scope = HERE
            far_fallback = True
        else:
            scope = FAR
    if scope not in (HOUSEHOLD, HERE, FAR):
        scope = FAR

    det = None
    if ev_id:
        det = _load(conn, ev_id)
        if det is None:
            ev_id = None
        elif isinstance(det.get("word"), dict):
            return ev_id                      # idempotent: already sent
        elif _lord_knows(conn, pid, ev_id):
            return None                       # he has it already
    # SEEN, NOT TOLD: a lord standing in the room it happened in saw it.
    if room_id and (_locations() or {}).get(pid) == room_id:
        _learn_reported_deed(
            conn, pid,
            {"deed_id": deed_id or "", "case_ids": case_ids or [],
             "subjects": subjects or [], "belief": dict(belief or {})},
            now_min, via="saw")
        if ev_id and not deed_id:
            try:
                from db import drama_engine as de
                de.mark_event_seen(conn, pid, ev_id, now_min, "eyewitness")
            except Exception:
                pass
        return None

    rec = {"v": 1, "kind": kind, "scope": scope, "facts": facts,
           "subjects": subjects, "origin": place or "", "state": "pending",
           "created": now_min, "bearer": bearer or "", "sender": "",
           "urgent": bool(urgent), "tries": 0, "retry_at": 0,
           "until": int(until) if until is not None else 0,
           "deed_id": deed_id or "",
           "case_ids": [str(c) for c in (case_ids or []) if c],
           "contract_ids": [str(c) for c in (contract_ids or []) if c],
           "ask_only": bool(ask_only), "frame": str(frame or ""),
           # A HERE word that would otherwise have been a FAR letter: unheard
           # when its day runs out, it becomes that letter (_expire_here).
           "far_fallback": bool(far_fallback),
           "plot_invite_ids": [str(c) for c in (plot_invite_ids or []) if c],
           # The Word W6b2: {deed_id: belief} the lord takes on HEARING it (a
           # spymaster's finding changes his mind when it is told, not before).
           "belief": {str(k): str(v) for k, v in (belief or {}).items() if k and v},
           "belief_from": {str(k): str(v) for k, v in (belief_from or {}).items() if k and v}}
    if scope == FAR:
        snd = sender or far_sender(conn, pid, subjects, place, now_min)
        if not snd or snd == pid:
            print(f"[word] {kind}: no tie to the lord — no letter")
            if ev_id:
                # Closed, not open: the node remembers nobody writes of it,
                # so no later pass asks again.
                rec["state"] = "untold"
                det["word"] = rec
                _save(conn, ev_id, det)
            return None
        rec["sender"] = snd
        news_at = at + FAR_WRITE_DELAY_MIN
    else:
        news_at = at

    if ev_id:
        det["word"] = rec
        det["news_at"] = int(news_at)
        _save(conn, ev_id, det)
    else:
        ev_id = _create_event(conn, kind, facts, subjects, place, room_id,
                              at, rec, news_at)
        if not ev_id:
            return None
    with _LOCK:
        if _index["conn"] is conn:
            _index["ids"].add(ev_id)
    print(f"[word] {kind} ({scope}) recorded on {ev_id}"
          + (f"; {rec['sender']} will write" if scope == FAR else ""))
    return ev_id


_LIFE_KINDS = ("birth", "illness", "recovery", "first_words", "death")


def _create_event(conn, kind, facts, subjects, place, room_id, at, rec,
                  news_at):
    """A node for news that had none — the lifecycle_engine.take_ill shape
    (a 'life_event' for births, sickbeds and the like; 'word' otherwise).
    Deterministic id: a replayed pass records the same news once."""
    ev_id = (f"word_{kind}_"
             f"{_crc('|'.join([kind, ','.join(subjects), str(at), facts[0]])):08x}")
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        det = _load(conn, ev_id) or {}
        if isinstance(det.get("word"), dict):
            return ev_id
        det["word"] = rec
        det["news_at"] = int(news_at)
        _save(conn, ev_id, det)
        return ev_id
    detail = {"word": rec, "news_at": int(news_at)}
    try:
        conn.execute(
            """
            CREATE (e:EventNode {id: $id, description: $descr,
                type: $type, fort_id: $fort, room_id: $room,
                room_name: '', subject_id: $subj, target_id: '',
                thread_id: '', template_key: $tk,
                state: 'occurred', juiciness: 3, is_public: true,
                abs_minute: $abs, duration_min: 60,
                created_date: $day, rumor_t0: 0, detail: $detail})
            """,
            {"id": ev_id, "descr": render(conn, facts[0])[:240],
             "type": "life_event" if kind in _LIFE_KINDS else "word",
             "fort": place or "", "room": room_id or "",
             "subj": subjects[0] if subjects else "",
             "tk": f"word_{kind}", "abs": int(at),
             "day": _date_cls.fromordinal(max(1, int(at) // 1440)),
             "detail": json.dumps(detail)})
    except Exception as exc:
        print(f"[word] could not record {kind}: {exc}")
        return None
    return ev_id


# ---------------------------------------------------------------------------
# By mouth — the cascade and the visit
# ---------------------------------------------------------------------------

def _busy_bearer(cid):
    """Engaged, or already walking up to the lord."""
    try:
        from db import errand_engine as ee
        from db import idle_engine as ie
        if ee.page_engaged(cid):
            return True
        if any(r.get("cid") == cid for r in ie._live_approaches.values()):
            return True
    except Exception:
        return True
    return False


def _opinions_toward(conn, pid, cids):
    """Batch-read OPINION_OF scores from `cids` toward `pid` (fail-soft)."""
    ids = sorted({c for c in (cids or ()) if c and c != pid})
    if not pid or not ids:
        return {}
    out = {}
    try:
        for cid, sc in _rows(
                conn,
                "MATCH (a:Character)-[r:OPINION_OF]->(b:Character {id: $p}) "
                "WHERE a.id IN $ids RETURN a.id, r.score",
                {"p": pid, "ids": ids}):
            if cid and sc is not None:
                out[cid] = int(sc)
    except Exception:
        pass
    return out


def deed_parties(conn, deed_ids):
    """Everyone party to these deeds as its DOERS: anyone with a role on one
    (its cast). Such a soul may not be the one who carries or writes the word
    of it - a thief does not bring the lord the tale of his own theft. The
    VICTIM is deliberately NOT excluded (review 11-22): the one wronged
    bringing word to his lord is the most natural string a matter can have."""
    out = set()
    try:
        from db import deeds
        ids = [d for d in (deed_ids or ()) if d]
        # the cast carries EVERY role - victim, subject, beneficiary, heir too
        # (deeds.record writes the victim as an INVOLVED_IN 'victim' edge):
        # only the doers are kept out (Neon diff review 11-22)
        for did, cast in deeds.cast_bulk(conn, ids).items():
            out.update(c for c, r in cast if r in deeds.DOER_ROLES)
    except Exception:
        pass
    return out


def bearer_cascade(conn, pid, fort, roster, now_min, prefer=(), *,
                   urgent=False, strict_prefer=False, allow_hostile=False,
                   exclude=()):
    """Who can carry word to the lord in `fort` right now: whoever the
    caller prefers, else his page, else his steward, else any servant of the
    household on duty — each only if in this bubble, awake, on duty, not a
    child and not already engaged (errand_engine.page_reminder's checks).
    Non-urgent household walk-ups skip hostile non-obligated souls
    (OPINION_OF < BEARER_HOSTILE_OPINION); urgent or mandatory word
    (`urgent` or `allow_hostile`) falls back to them cleanly if no willing
    bearer is available.
    urgent: a courtier, councillor or spymaster may bring it off a servant's
    shift. strict_prefer: ONLY the preferred souls (a secret plot's report is
    never handed to a page or servant who does not know the secret).
    exclude: souls who may not carry it (the deed's own parties - the page,
    the steward and any servant are all skipped if they are among them)."""
    from db import idle_engine as ie
    from db import drama_engine as de
    from db.household_generator import page_of
    exclude = set(exclude or ())
    hour = (now_min % 1440) // 60
    day_key = de.date_of_abs(now_min).isoformat()
    rmap = {m["cid"]: m for m in roster}
    try:
        overrides = de.live_overrides(conn, fort)
    except Exception:
        overrides = {}

    why_not = {}

    def _ok(cid):
        r = _ok_(cid)
        if r is not True:
            why_not[cid] = r or "?"
        return r is True

    def _ok_(cid):
        m = rmap.get(cid)
        if not m or cid == pid or cid in exclude:
            return "absent/excluded"
        if ie._is_infant_cid(conn, cid, now_min, roster):
            return "infant"
        # The attendant age floor (household_generator: pages and handmaids
        # are minted 11-16; ensure_attendant_age_floor) - an 11-year-old page
        # carries his lord's words.
        if (m.get("age") or 30) < 11:
            return "child"
        if ie._is_asleep(m, hour, day_key):
            return "asleep"
        if cid in overrides:
            return "override"
        if _busy_bearer(cid):
            return "busy"
        try:
            from db import dungeon
            if dungeon.edge_of(conn, cid):      # a prisoner carries no word
                return "cells"
        except Exception:
            pass
        if not urgent:
            try:
                from db import valet_engine
                if not valet_engine.on_duty(conn, cid, now_min):
                    return "off duty"
            except Exception:
                pass
        return True

    try:
        pg = page_of(conn, pid) or ""
    except Exception:
        pg = ""
    order = [c for c in (prefer or ()) if c]
    if not (strict_prefer and order):
        if pg:
            order.append(pg)
        order.extend(sorted(m["cid"] for m in roster
                            if m.get("role_key") == "steward"))
        order.extend(sorted(m["cid"] for m in roster
                            if m.get("role_key") and m.get("rank") != "family"
                            and m.get("role_key") != "steward"))
    seen = set()
    unique_order = []
    for cid in order:
        if cid not in seen:
            seen.add(cid)
            unique_order.append(cid)
    obligated = {pg} if pg else set()
    opinions = _opinions_toward(conn, pid, unique_order)
    for cid in unique_order:
        if cid not in obligated \
                and opinions.get(cid, 0) < BEARER_HOSTILE_OPINION:
            continue
        if _ok(cid):
            return cid
    if urgent or allow_hostile:
        for cid in unique_order:
            if _ok(cid):
                return cid
    from collections import Counter
    _hostile = sum(1 for c in unique_order if c not in obligated
                   and opinions.get(c, 0) < BEARER_HOSTILE_OPINION)
    _cascade_why["why"] = (f"{len(unique_order)} asked, {_hostile} unwilling; "
                           + ", ".join(f"{k} {v}" for k, v in
                                       sorted(Counter(why_not.values()).items())))
    return None


_cascade_why = {"why": ""}     # the last empty cascade's reasons, for _quiet (BUGS-1130)


# What _begin_search / _stage_arrival return when the walk-up did not happen:
# no hunt begun, a barred door knocked, a lord in talk with no words to bring
# in, another petitioner at hand.
_NOT_SENT = (None, "", "brood", "seek:away", "seek:not_here",
             "seek:knocked_bar", "seek:knocked_busy", "seek:waits")


def send_by_mouth(conn, pid, why, *, prefer=(), flags=None, events=None,
                  locations=None, urgent=False, now_min=None,
                  strict_prefer=False, allow_hostile=False, exclude=(), _respins=0):
    """Send one servant of the house the lord stands in to find him and say
    `why` in their own words (opening None: the writer voices it, late, on
    the background slot). Returns the bearer's cid, or None when nobody
    could go. LLM-free."""
    from db import idle_engine as ie
    from db import drama_engine as de
    locations = locations if locations is not None else _locations()
    fort = lord_place(conn, pid, locations)
    if not fort:
        return None
    now_min = now_min if now_min is not None else de.now_abs(conn)
    roster = de._load_roster(conn, fort)
    # Off-shift bearers only for urgent word that carries a deed (the
    # page's and the steward's reminders keep their shift rule).
    bearer = bearer_cascade(conn, pid, fort, roster, now_min, prefer=prefer,
                            urgent=bool(urgent and strict_prefer),
                            strict_prefer=strict_prefer,
                            allow_hostile=bool(allow_hostile or urgent),
                            exclude=exclude)
    if not bearer:
        _quiet("no soul of the house can carry it", _cascade_why.get("why", ""))
        return None
    m = next((x for x in roster if x["cid"] == bearer), None) or {}
    if locations.get(bearer) is None:
        try:
            target = ie._schedule_room(conn, fort, bearer, m, now_min)
            # Settle: sealed check (walk-only epic Part A)
            ie.settle_or_threshold(conn, bearer, m.get("name"), target,
                                   locations, now_min, "word")
        except Exception:
            pass
    decision = {"opening": None, "why": why}
    if flags:
        decision["flags"] = dict(flags)
    if urgent:
        decision["urgent"] = True
    applied = None
    with ie.pump_gate(0.25) as got:
        if not got:
            _quiet("the pump gate was busy", bearer)
            return None
        ie.consume_pending_approach(conn, bearer)
        applied = ie._begin_search(conn, fort, bearer,
                                   m.get("name") or "someone",
                                   {"is_player": True, "name": "the lord"},
                                   decision, locations, roster, pid, events,
                                   now_min)
        if applied == "seek:begin":
            # HE LEAVES AT ONCE (errand_engine.page_reminder's law): the
            # first step is otherwise deferred to a minute that a lord
            # standing still never spends.
            try:
                from db import errand_engine as ee
                ee._instant_first_step(conn, fort, bearer, locations, roster,
                                       pid, events, now_min)
            except Exception as exc:
                print(f"[word] first step skipped: {exc}")
    if applied in _NOT_SENT:
        _ahead = ""
        if applied == "seek:waits":
            import time as _t
            _ahead = "; at hand: " + ", ".join(
                f"{r.get('cid')} ({int(max(0, float(r.get('deadline') or 0) - _t.monotonic())) // 30 * 30}s+ left)"
                for r in list(ie._live_approaches.values()))
        _quiet("the walk-up did not begin", f"{bearer}: {applied}{_ahead}")
        # BUGS-1130: a "seek:waits" with NOBODY at hand is idle_engine finding her walk-up beat
        # for this very minute already minted - the one she brought the LAST word by (the beat id
        # is keyed by bearer and game minute, and the pulse never moves the clock). She would be
        # turned back every pass while the lord stands still. Another soul of the house carries
        # it instead; a strict bearer's word still goes by him or by no one.
        if (applied == "seek:waits" and not strict_prefer and _respins < 2
                and not any(r.get("cid") == bearer for r in ie._live_approaches.values())
                and not ie._live_approaches):
            return send_by_mouth(conn, pid, why, prefer=tuple(c for c in (prefer or ()) if c != bearer),
                                 flags=flags, events=events, locations=locations, urgent=urgent,
                                 now_min=now_min, strict_prefer=strict_prefer,
                                 allow_hostile=allow_hostile,
                                 exclude=set(exclude or ()) | {bearer}, _respins=_respins + 1)
        return None
    return bearer


def deliver_pass(conn, events=None, locations=None, clock=False):
    """Move the word along. Called from BOTH the clock path
    (world_clock.advance) and the idle pulse (main.idle_pulse); it buys no
    time either way. The pulse walks household/here word only; the clock
    path also runs the council's call and the far pass (letters)."""
    if not _PASS_LOCK.acquire(blocking=False):
        return
    try:
        pid = _player(conn)
        if not pid:
            return
        now_min = _now(conn)
        locations = locations if locations is not None else _locations()
        if clock:
            _council_word(conn, pid, locations, now_min)
        items = _open_items(conn)
        _sweep_carrying(conn, pid, items, now_min)
        if items:
            _household_pass(conn, pid, items, events, locations, now_min)
        _far_pass(conn, pid, now_min, scan=clock)
    except Exception as exc:
        print(f"[word] pass skipped: {exc}")
    finally:
        _PASS_LOCK.release()


def _release(conn, ev_id, now_min, count_try=True):
    """A carried word that was not spoken goes back to wait its turn."""
    det = _load(conn, ev_id)
    w = (det or {}).get("word") or {}
    if w.get("state") != "carrying":
        return
    tries = int(w.get("tries") or 0) + (1 if count_try else 0)
    if tries >= MAX_CARRY_TRIES:
        _set_state(conn, ev_id, "lapsed", tries=tries, carrier="")
        print(f"[word] {ev_id}: never spoken after {tries} tries; lapsed")
        return
    b_min, b_pulses = CARRY_BACKOFF[min(tries, len(CARRY_BACKOFF) - 1)]
    _set_state(conn, ev_id, "pending", tries=tries, carrier="",
               retry_at=now_min + b_min)
    with _LOCK:
        _retry_ticks[ev_id] = _tick() + b_pulses


def drop_bearer(conn, cid):
    """This soul can no longer carry word (taken into the cells): whatever he
    was bringing goes back to the queue, no try spent."""
    with _LOCK:
        rec = _carrying.pop(cid, None)
    now_min = _now(conn)
    for ev_id in (rec or {}).get("ev_ids") or ():
        _release(conn, ev_id, now_min, count_try=False)


def _sweep_carrying(conn, pid, items, now_min):
    """A bearer who left the lanes without the word being spoken lets it go
    back to the queue (a barred door, a lord deep in talk, a writer with no
    words, a restart that forgot him); one busy with it past CARRY_MAX is
    called off."""
    from db import idle_engine as ie
    # A 'carrying' record whose bearer this process never sent (a restart):
    # simply pending again, no try spent.
    for ev_id, _det, w in items:
        if w.get("state") == "carrying" and w.get("carrier") not in _carrying:
            _release(conn, ev_id, now_min, count_try=False)
    in_talk = set()
    try:
        in_talk = ie._parley_members()
    except Exception:
        pass
    for cid, rec in list(_carrying.items()):
        busy = (bool((ie._notes.get(cid) or {}).get("search"))
                or any(r.get("cid") == cid
                       for r in ie._live_approaches.values())
                or cid in in_talk)
        if busy:
            rec.pop("idle_since", None)
            if ie._elapsed(rec, now_min, "min", "tick") < CARRY_MAX:
                continue
        else:
            idle = rec.setdefault("idle_since", {"min": now_min,
                                                 "tick": _tick()})
            if ie._elapsed(idle, now_min, "min", "tick") < CARRY_GRACE:
                continue
        with _LOCK:
            _carrying.pop(cid, None)
        for ev_id in rec["ev_ids"]:
            _release(conn, ev_id, now_min)
        print(f"[word] {cid} did not bring the word; it waits its turn")


def _strict_bearer(conn, w):
    """A secret plot's report (the spymaster's find, or a report of a plot
    deed) or an officer's report ("inquire", "look_into", and the justice
    engine's quiet ends "grievance_lapsing" / "inquiry_cold", whose bearer is
    picked clear of the case's parties): carried by its named bearer only,
    never handed to a servant. Like inquire/look_into they are held back from
    "Hear his news" while a formal sitting is live (_omitted_in_sitting)."""
    if w.get("kind") in ("spymaster_find", "inquire", "look_into",
                         "grievance_lapsing", "inquiry_cold", OPENING_CRIME_KIND):
        return True
    did = w.get("deed_id") or ""
    if not did:
        return False
    try:
        from db import deeds, plots
        return ((deeds.get(conn, did) or {}).get("kind") or "") \
            in plots.PLOT_DEED_KINDS
    except Exception:
        return False


def _away_writer(conn, w, seat):
    """Who writes household word the lord has been away too long to hear: the
    named bearer of a strict report (alive, free, not a party), else the
    steward, else the next living free seated officer not a party."""
    from db import dungeon
    pid = _player(conn)
    dids, parties = ([w["deed_id"]] if w.get("deed_id") else []), set()
    if w.get("case_ids"):
        try:
            from db import justice_engine as je
            for c in filter(None, (je.case_of(conn, k) for k in w["case_ids"])):
                dids.extend(filter(None, (je._deed_id_of(conn, c),)))
                parties.update(filter(None, (c.get("accused_id"),)))
        except Exception:
            pass
    if dids:
        parties |= deed_parties(conn, dids)
    parties |= _word_parties(w)
    def _ok(c):
        return bool(c) and c != pid and c not in parties and _alive(conn, c) and not dungeon.edge_of(conn, c)
    own = w.get("bearer") or ""
    if own and _strict_bearer(conn, w):
        if w.get("kind") == OPENING_CRIME_KIND:
            # crime-flow FR1 (Neon [5]): the opening crime's finder may be its victim (a forced
            # strongbox) and so a party: he writes his own word, as _household_pass lets him say it
            ok_own = own != pid and _alive(conn, own) and not dungeon.edge_of(conn, own)
            return own if ok_own else None
        return own if _ok(own) else None
    stw = steward_of(conn, seat)
    if _ok(stw):
        return stw
    if pid:
        from db import officer_missions as om
        return next((c for r in ("chancellor", "marshal", "spymaster", "steward")
                     if _ok(c := om.seat_holder(conn, pid, r))), None)
    return None


def _expire_here(conn, pid, ev_id, det, w, now_min):
    """A HERE word's day has run out unheard. It lapses - unless it was
    'auto' news that would otherwise have gone as a letter (far_fallback): then
    it becomes that letter (the _household_pass household->letter conversion is
    the precedent), written by whoever far_sender picks, so news at a castle he
    was visiting does not vanish because he rode on before anyone told him.
    Returns the new state, 'far' or 'lapsed'."""
    if w.get("far_fallback"):
        snd = far_sender(conn, pid, w.get("subjects") or [],
                         w.get("origin"), now_min)
        if snd and snd != pid:
            w["scope"] = FAR
            w["sender"] = snd
            w["by_letter"] = True
            w["far_fallback"] = False
            det["word"] = w
            _save(conn, ev_id, det)
            return FAR
    _set_state(conn, ev_id, "lapsed")
    return "lapsed"


_quiet_last = {}     # gate -> the detail last printed for it


def _quiet(gate, detail=""):
    """BUGS-1130: a household pass that holds word back says why, once per gate until its
    detail changes (the pass runs every pulse; the absent print was the only evidence)."""
    if _quiet_last.get(gate) != detail:
        _quiet_last[gate] = detail
        print(f"[word] household word waits: {gate}{(' - ' + detail) if detail else ''}")


def _household_pass(conn, pid, items, events, locations, now_min):
    seat = seat_of(conn, pid)
    here_place = lord_place(conn, pid, locations)
    travelling = _lord_travelling(conn, pid)
    at_seat = bool(seat) and here_place == seat and not travelling
    due = []
    for ev_id, det, w in items:
        if w.get("state") != "pending" or w.get("scope") == FAR:
            continue
        news_at = int(det.get("news_at") or 0)
        if news_at > now_min:
            continue
        if not _retry_due(ev_id, w, now_min):
            _quiet("retry backoff", f"{ev_id} until {w.get('retry_at')}")
            continue
        if _lord_knows(conn, pid, ev_id):
            _set_state(conn, ev_id, "delivered", by="known")
            continue
        age = now_min - news_at
        until = int(w.get("until") or 0)
        if until and now_min > until:
            _set_state(conn, ev_id, "lapsed")
            continue
        if w.get("scope") == HERE and age > HERE_TTL_MIN:
            _expire_here(conn, pid, ev_id, det, w, now_min)
            continue
        if w.get("scope") == HOUSEHOLD and not at_seat:
            if age > AWAY_LETTER_MIN:
                # Away too long: a letter is written (the far pass drafts it).
                # A secret plot's report is written by the soul who found it,
                # never by a steward who may be in the plot; else the steward.
                stw = _away_writer(conn, w, seat)
                if stw:
                    w["scope"] = FAR
                    w["sender"] = stw
                    w["by_letter"] = True
                    det["word"] = w
                    _save(conn, ev_id, det)
                else:
                    _set_state(conn, ev_id, "lapsed")
            continue            # household word waits for him at home
        if w.get("scope") == HERE and \
                w.get("origin") not in ("", here_place):
            continue
        if w.get("ask_only"):
            continue            # held news waits for "Hear his news" (c6b.2 A)
        due.append((ev_id, det, w))
    if not due:
        return
    # THE OPENING PACE (db/opening_pace.py, user 11-24): days 1-4 take ONE household visit a day,
    # none before day 2 at 09:00, the heaviest word first. Urgent and mandatory word, and word of
    # the room the lord stands in, are never held; the rest stays queued, undropped.
    from db import opening_pace
    if opening_pace.active(now_min):
        def _unpaced(t):       # urgent / mandatory word and a LIVE arrival are never paced
            return bool(t[2].get("urgent") or (t[2].get("kind") or "") in _PACE_FREE_KINDS)

        def _weight(t):        # 0 unpaced, 1 a deed / court report or a daily_word charge, 2 a routine render count
            return 0 if _unpaced(t) else (2 if (t[2].get("kind") or "").startswith("render") else 1)
        if not opening_pace.gate(conn, now_min):
            due = [t for t in due if _unpaced(t) or t[2].get("scope") != HOUSEHOLD]
            if not due:
                _quiet("opening pace", "today's household visit is spent")
                return
        due.sort(key=_weight)             # stable: `due` is already oldest first within a weight
    with _LOCK:
        _busy = sorted(_carrying)
    if _busy:
        _quiet("a bearer is already out", ",".join(_busy))
        return  # one visit at a time: the court takes petitioners singly
    if _lord_in_talk(pid):
        _quiet("the lord is in talk")
        return      # a servant with word waits until he is free to hear it
    if not (_elapsed_ok(_hold, now_min, NOBODY_HOLD)):
        _quiet("nobody-could-go hold")
        return
    roster = None
    bearer = None
    ev_ids = []
    why = ""
    tried = 0
    # One undeliverable item never blocks the rest of the queue: each is tried
    # in turn, and a bearer who cannot come is skipped this pass.
    for at_i, first in enumerate(due):
        first_w = first[2]
        want = first_w.get("bearer") or ""
        batch = [first]
        first_strict = _strict_bearer(conn, first_w)
        for t in due[at_i + 1:]:
            if first_strict:
                break           # a strict bearer's report is never batched with other word
            if len(batch) >= MAX_FACTS_PER_VISIT:
                break
            if _strict_bearer(conn, t[2]):
                continue        # nor is it swept into a servant's batch
            if (t[2].get("bearer") or "") in ("", want) \
                    and t[2].get("scope") == first_w.get("scope"):
                batch.append(t)
        # A secret plot's report goes by its named bearer or by no one.
        strict = bool(want and any(_strict_bearer(conn, t[2]) for t in batch))
        if strict:
            if not _alive(conn, want):
                for t in batch:             # a dead man brings no word
                    _set_state(conn, t[0], "lapsed")
                continue
            age = now_min - int(first[1].get("news_at") or 0)
            from db import dungeon as _dg
            if _dg.edge_of(conn, want):
                # A man in the cells carries no word out; it waits a day for
                # his freeing and then lapses (nobody else may be told it).
                if age > HERE_TTL_MIN:
                    for t in batch:
                        _set_state(conn, t[0], "lapsed")
                continue
            if roster is None:
                from db import drama_engine as de
                roster = {m["cid"] for m in de._load_roster(conn, here_place)}
            if want not in roster:
                # He has left the keep: household word goes far as a letter
                # HE writes; a HERE word belongs to the moment and lapses by
                # its own clock.
                if first_w.get("scope") == HOUSEHOLD and age > STRAND_GRACE_MIN:
                    for t in batch:
                        t[2]["scope"], t[2]["sender"] = FAR, want
                        t[2]["by_letter"] = True
                        t[1]["word"] = t[2]
                        _save(conn, t[0], t[1])
                continue
        elif len(batch) > 1 and here_place:
            # Per item, never the batch's union (11-29): a party to one deed
            # no longer bars a bearer from the rest. The bearer is found for
            # `first` with only ITS parties barred, and only the word he is
            # no party to rides with it; the rest waits its turn. The final
            # `exclude` below is still the kept batch's union, so a soul never
            # carries word of a deed he is a party to.
            def _parties_of(t):
                return deed_parties(conn, [t[2].get("deed_id")]) | _word_parties(t[2])
            _u = any(t[2].get("urgent") for t in batch)
            _m = _u or any((t[2].get("kind") or "") in _MANDATORY_WORD_KINDS
                           for t in batch)
            from db import drama_engine as _de_b
            pick = bearer_cascade(conn, pid, here_place,
                                  _de_b._load_roster(conn, here_place), now_min,
                                  prefer=(want,) if want else (),
                                  allow_hostile=bool(_m or _u),
                                  exclude=_parties_of(first))
            if pick:
                batch = [first] + [t for t in batch[1:] if pick not in _parties_of(t)]
        facts = []
        for _e, _d, w in batch:
            facts.extend(render(conn, f) for f in (w.get("facts") or []))
        why = " ".join(facts)
        ev_ids = [t[0] for t in batch]
        tried += 1
        _urgent = any(t[2].get("urgent") for t in batch)
        _mandatory = _urgent or any(
            (t[2].get("kind") or "") in _MANDATORY_WORD_KINDS for t in batch)
        bearer = send_by_mouth(conn, pid, why, prefer=(want,) if want else (),
                               flags={"word": ev_ids}, events=events,
                               locations=locations, urgent=_urgent,
                               now_min=now_min, strict_prefer=strict,
                               allow_hostile=_mandatory,
                               exclude=(() if strict else (deed_parties(
                                   conn, [t[2].get("deed_id") for t in batch])
                                   | set().union(*[_word_parties(t[2]) for t in batch]))))
        if bearer or tried >= MAX_SEND_TRIES:
            break
    if not bearer:
        _hold["min"], _hold["tick"] = now_min, _tick()
        _quiet("no bearer could go", f"{tried} tried, {len(due)} due")
        return
    for ev_id in ev_ids:
        _set_state(conn, ev_id, "carrying", carrier=bearer, carry_min=now_min)
    _paced = bool(first_w.get("scope") == HOUSEHOLD and any(
        not (t[2].get("urgent") or (t[2].get("kind") or "") in _PACE_FREE_KINDS) for t in batch))
    if _paced:
        opening_pace.staged(now_min)             # today's one paced visit is out (spent when he SPEAKS)
    with _LOCK:
        _carrying[bearer] = {"ev_ids": ev_ids, "why": why, "min": now_min,
                             "tick": _tick(), "paced": _paced}
    try:
        from db import idle_engine as ie
        ie._write_plan_note(conn, bearer, f"I have word for my lord: {why}",
                            now_min)
    except Exception:
        pass
    print(f"[word] {bearer} sets out to bring the lord word "
          f"({len(ev_ids)} matter(s))")


def _elapsed_ok(stamp, now_min, span):
    try:
        from db import idle_engine as ie
        return ie._elapsed(stamp, now_min, "min", "tick") >= span
    except Exception:
        return True


def carrying_state():
    """{bearer: [ev_ids]} — the dev view."""
    with _LOCK:
        return {c: list(r["ev_ids"]) for c, r in _carrying.items()}


def _spoken_gossip(conn, cid):
    """If `cid` walked up to the lord on an idle `gossip` turn (`tell_deed` on
    `idle_engine._notes[cid]`), teach the lord the deed via `'told'` with
    `source=tell_from or cid`, pass cast names, and record the journal entry
    and bearer memory."""
    try:
        from db import idle_engine as ie
        note = ie._notes.get(cid)
        if not note or not note.get("tell_deed"):
            return False
        did = note.pop("tell_deed", None)
        tell_from = note.pop("tell_from", None) or cid
    except Exception:
        return False
    if not did:
        return False
    pid = _player(conn)
    if not pid:
        return False
    now_min = _now(conn)
    try:
        from db import deeds as _dd_g, deed_record as _dr_g, word_spread as _ws_g
        _dd_g.learn(conn, pid, did, "told", now_min, queue=False,
                    source=tell_from)
        _ws_g.on_told_by(conn, tell_from, did, now_min)   # W4b: a lapsed hush
        _release_paced_deed(conn, did)           # told by mouth: its pace-held card (and its case) join the docket, seen
        cast_rows = _dd_g.cast_bulk(conn, [did]).get(did, [])
        cast_ids = list({c for c, _ in cast_rows})
        if cast_ids:
            kn = {
                (r[0], r[1]) for r in _rows(
                    conn,
                    "MATCH (a:Character {id: $p})-[:KNOWS_NAME]->(b:Character) "
                    "WHERE b.id IN $cs RETURN a.id, b.id",
                    {"p": pid, "cs": cast_ids})
            }
            name_todo = []   # _queue_cast_names appends
            _ws_g._queue_cast_names(pid, cast_rows, kn, name_todo)
            _ws_g._flush_names(conn, name_todo, now_min)
        try:
            from db import death_narrative as dn
            bearer_label = dn._known_name(conn, pid, cid)[0]
        except Exception:
            bearer_label = "someone"
        deed_obj = _dd_g.get(conn, did) or {"id": did}
        names = {}
        namer = _dd_g.viewer_namer(conn, pid)   # names the LORD may use
        line = _dd_g.render_known(
            conn, pid, deed_obj, "told", now_min, names,
            namer=namer, inv=cast_rows)
        if not line:
            try:
                rec_txt = _dr_g.render(
                    deed_obj, cast_rows, nm=namer, viewer=pid, secret_ok=True)
            except Exception:
                rec_txt = ""
            if rec_txt:
                line = f"{rec_txt}."
        subj = next((c for c, r in cast_rows if r in ("actor", "partner", "turner")),
                    cast_ids[0] if cast_ids else None)
        if line:
            _journal(conn, pid,
                     f"{bearer_label[:1].upper()}{bearer_label[1:]} brought me "
                     f"word: {line}",
                     subj, f"gossip_{did}")
            try:
                ie._write_event_memory(
                    conn, cid, f"{_true_name(conn, cid)} brought the lord word: "
                               f"{line}", now_min)
            except Exception:
                pass
        return True
    except Exception as exc:
        print(f"[word] gossip opening delivery failed for {cid}: {exc}")
        return False


def on_opening_delivered(conn, cid, text, word_ids=None):
    """A seeker's first real line in the talk has just been filed (main.
    _seek_first_line, any route, since 11-30). If this soul was carrying word, it is now
    SPOKEN: the lord knows it, his journal holds the fact in
    names he knows, and the bearer remembers telling him.
    `word_ids`: the word her seek carried (main.parley_seek_context), for the
    routes that stage no approach beat - a knock answered at his door, a join
    into a live talk (review C7)."""
    if not (text or "").strip():
        return False
    gossip_ok = _spoken_gossip(conn, cid)
    with _LOCK:
        rec = _carrying.get(cid)
    if not rec:
        return gossip_ok
    # The line must be the one the word sent them with: the beat they walked
    # up with carries our flag, or the seek that brought her into the talk
    # did. Another errand's walk-up is not ours.
    if not (set(word_ids or ()) & set(rec["ev_ids"])) \
            and not _beat_carries(conn, cid, rec["ev_ids"]):
        return gossip_ok
    # Held against the pass: the sweep must never see these 'carrying' with
    # their bearer already gone from the map and put them back in the queue.
    if not _PASS_LOCK.acquire(timeout=5.0):
        return gossip_ok
    try:
        return _spoken(conn, cid, rec) or gossip_ok
    finally:
        _PASS_LOCK.release()


def _spoken(conn, cid, rec):
    with _LOCK:
        _carrying.pop(cid, None)
    pid = _player(conn)
    if not pid:
        return False
    now_min = _now(conn)
    if rec.get("paced"):
        from db import opening_pace
        opening_pace.made(conn, now_min)         # the paced visit was DELIVERED: today's one is spent
    try:
        from db import death_narrative as dn
        bearer_label = dn._known_name(conn, pid, cid)[0]
    except Exception:
        bearer_label = "someone"
    told = []
    for ev_id in rec["ev_ids"]:
        det = _load(conn, ev_id)
        w = (det or {}).get("word") or {}
        if not w:
            continue
        if not w.get("deed_id"):
            try:
                from db import drama_engine as de
                de.mark_event_seen(conn, pid, ev_id, now_min, cid)
            except Exception as exc:
                print(f"[word] mark seen failed for {ev_id}: {exc}")
        _learn_reported_deed(conn, pid, w, now_min, source=cid)
        _plot_invites_reached(conn, pid, w, now_min)
        lines = [render(conn, f, viewer=pid) for f in (w.get("facts") or [])]
        _journal(conn, pid,
                 _format_report_line(bearer_label, " ".join(lines), w.get("kind") or "", f"{ev_id}|{cid}"),
                 (w.get("subjects") or [None])[0], f"word_{ev_id}")
        det["text"] = " ".join(lines)
        det["word"]["state"] = "delivered"
        det["word"]["by"] = cid
        _save(conn, ev_id, det)
        _inquire_taught(conn, pid, ev_id, w, now_min)
        if w.get("kind") == "council_held":
            _council_heard(conn)
        elif w.get("kind") == "birth":
            _birth_word_heard(conn, w)
        with _LOCK:
            _index["ids"].discard(ev_id)
            _retry_ticks.pop(ev_id, None)
        told.extend(render(conn, f) for f in (w.get("facts") or []))
    try:
        from db import idle_engine as ie
        ie._write_event_memory(
            conn, cid, f"{_true_name(conn, cid)} brought the lord word: "
                       f"{' '.join(told)}", now_min)
    except Exception:
        pass
    print(f"[word] {cid} has told the lord ({len(rec['ev_ids'])} matter(s))")
    return True


def _birth_word_heard(conn, w):
    """A birth word reached the lord: unlock pending naming prompts for his newborn(s)."""
    try:
        from db import lifecycle_engine as _lc_w
        for scid in (w or {}).get("subjects") or ():
            if scid:
                _lc_w.mark_naming_heard(conn, scid)
    except Exception as exc:
        print(f"[word] birth naming heard skipped: {exc}")


def _inquire_taught(conn, pid, ev_id, w, now_min):
    """CASES C7b: an inquiry's report reached the lord: with it, the testimony the officer heard (the
    officer the source). Fail-soft."""
    if (w or {}).get("kind") != "inquire":
        return
    try:
        from db import officer_missions as _om
        _om.teach_on_delivery(conn, ev_id, pid, now_min)
    except Exception as exc:
        print(f"[word] heard testimony teach skipped: {exc}")


def _plot_invites_reached(conn, pid, w, now_min):
    """The word of a knock has reached the lord: each invitation it carries now
    awaits his answer (plot_schemes.on_word_delivered)."""
    for plot_id in (w or {}).get("plot_invite_ids") or []:
        try:
            from db import plot_schemes
            plot_schemes.on_word_delivered(conn, plot_id, pid, now_min)
        except Exception as exc:
            print(f"[word] plot invitation {plot_id} not marked: {exc}")


def _learn_names(conn, pid, cids, now_min):
    """The lord learns the NAMES of the souls a delivered word is about (bf1104c W3:
    'if I don't know the names, I'm not supposed to get told the deeds')."""
    try:
        from db import name_knowledge
        for c in dict.fromkeys(x for x in (cids or ()) if x and x != pid):
            name_knowledge.ensure_knows_name(conn, pid, c, "told", now_min)
    except Exception as exc:
        print(f"[word] names not learnt from the word: {exc}")


def _release_paced(conn, matter_ids):
    """Its paced bearer has told the lord: a day-one card held out of the Matters list for the
    opening pace (db/bearer.py, route 'pace') joins the docket now."""
    try:
        from db import bearer
        bearer.release_paced(conn, matter_ids)
    except Exception as exc:
        print(f"[word] paced card release skipped: {exc}")


def _release_paced_deed(conn, deed_id):
    """As _release_paced, for a deed: its card and the hall case that carries it (R3-P8)."""
    try:
        from db import bearer
        bearer.release_deed(conn, deed_id)
    except Exception as exc:
        print(f"[word] paced deed release skipped: {exc}")


def _learn_reported_deed(conn, pid, w, now_min, via="told", source=""):
    """A delivered deed_report: the lord now KNOWS the deed (via 'told' by
    mouth, 'letter' by post, or 'saw' when standing in the room)."""
    if not pid:
        return False
    if (w or {}).get("plot_invite_ids"):
        # A plot INVITATION is no informer's report: the lord is told the plot
        # without a source, or the inviting leader would be branded one
        # (deeds._maybe_record_lord_informed reads the source).
        source = ""
    learnt = False
    # The cases the word carries (db/daily_word.py): told, and their deeds
    # known to him, so each comes onto his docket (2026-10-19).
    for case_id in (w or {}).get("case_ids") or []:
        try:
            from db import justice_engine as je
            je.mark_lord_told(conn, case_id, now_min)
            case = je.case_of(conn, case_id)
            cdid = je._deed_id_of(conn, case) if case else ""
            if case:
                # the page's word names the case's people, so the lord now knows who
                # they are: a told case is never 'a man' and 'a woman' (bf1104c W3)
                # crime-flow FR8b (O1): an inquiry or a by-face case not yet faced names no accused
                _dark = case.get("state") == "inquiry" or je.face_pending(case)
                _learn_names(conn, pid, [None if _dark else case.get("accused_id"),
                                         case.get("accuser_id"), case.get("victim_id")], now_min)
            if cdid:
                from db import deeds
                # word of a death is not word of its killer (found-slain: victim only).
                # crime-flow FR8b (O1): word OF A CASE never re-makes a deed he already holds - an
                # inquiry report that names no one must not turn his 'told_unknown' into a 'told'
                # that shows the doer; who did it comes only by a finding that names him. Unheld:
                # hearsay from a teller who cannot name the doer names no one, and an inquiry or an
                # unfaced by-face case is word that the doer is not yet known.
                # (the word's own deed_id, below, teaches that deed as its word says)
                if cdid != ((w or {}).get("deed_id") or "") and not deeds.via_of(conn, pid, cdid):
                    # FR11 K3: a charge born of an inquiry may name a soul who is not the deed's
                    # doer; teaching the deed with its doer would show right-vs-wrong. So an
                    # inquiry-born (or dark) case word never names an unheld deed's doer - right and
                    # wrong suspect alike - and a case word is never 'saw' (it is word, not eyes).
                    _no_doer = (_dark or bool((case.get("detail_obj") or {}).get("inquiry"))
                                or not je.charge_names_doer(conn, case))
                    _cv = ("told_unknown" if _no_doer
                           else deeds.heard_via(conn, cdid, pid, "told" if via == "saw" else via,
                                                teller=source or ""))
                    deeds.learn(conn, pid, cdid, _cv, now_min, queue=False, source=source or "")
            learnt = True
            _release_paced(conn, [f"case:{case_id}", f"deed:{cdid}"])
        except Exception as exc:
            print(f"[word] the lord was not told of case {case_id}: {exc}")
    # Beliefs the word carries (W6b2: a spymaster's finding) land as it is
    # told - AFTER the deed itself is learnt below: set_belief changes an
    # existing KNOWS_DEED edge and does nothing for a deed not yet known (C3).
    def _beliefs():
        got = False
        b_from = (w or {}).get("belief_from") or {}
        for b_did, b_bel in ((w or {}).get("belief") or {}).items():
            try:
                from db import deeds as _dd_b
                # User's rule (WP-TRUTH): a word report never downgrades a
                # firsthand/'certain' edge, and never overrides a belief the lord
                # changed himself since he asked (belief_from). 'certain' still
                # rides a spymaster's FOUND plot letter (officer_missions /
                # plot_schemes spymaster_find: the letter is evidence in hand);
                # a look-into finding sends only believed/heard.
                if b_bel not in ("certain", "believed", "heard", "disbelieved"):
                    continue
                if _dd_b.has_word_cols(conn):
                    brow = _dd_b._one(
                        conn,
                        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                        "RETURN coalesce(r.via, ''), coalesce(r.belief, '')",
                        {"c": pid, "d": b_did},
                    )
                    if not brow:
                        continue
                    via_cur = brow[0] or ""
                    bel_cur = _dd_b.belief_of(via_cur, brow[1] or "")
                    if via_cur in _dd_b._CERTAIN_VIAS or bel_cur == "certain":
                        continue
                    exp_from = b_from.get(b_did)
                    if bel_cur == "disbelieved" and not exp_from:
                        continue        # he set it aside himself; only a finding he asked for may move it
                    if exp_from and bel_cur != exp_from:
                        continue
                _dd_b.set_belief(conn, pid, b_did, b_bel, minute=now_min)
                got = True
            except Exception as exc:
                print(f"[word] belief {b_did} not set: {exc}")
        return got

    did = (w or {}).get("deed_id") or ""
    if did:
        _release_paced_deed(conn, did)
    if not did:
        return _beliefs() or learnt
    try:
        from db import deeds
        # word of a death is not word of its killer (deeds.heard_via, 10-27), and hearsay from a
        # teller who cannot name the doer never names him (crime-flow H: the teller is the bearer)
        # crime-flow FR8b (O1): an inquiry's report carries its findings in the case, never by
        # re-making a deed he already holds (a failed or bent inquiry would name the doer)
        if (w or {}).get("kind") == "inquire" and deeds.via_of(conn, pid, did):
            ok = False
        else:
            ok = deeds.learn(conn, pid, did, deeds.heard_via(conn, did, pid, via, teller=source or ""),
                             now_min, queue=False, source=source or "")
        _surface_opening_crime(conn, w, now_min)
        try:
            from db import plots
            _dd = deeds.get(conn, did)
            # as the world may be told it: a pledged ring's hidden ringleader stays unnamed
            # a deed he holds told_unknown names no doer: the name waits for a witness
            _unk = deeds.via_of(conn, pid, did) in deeds.UNKNOWN_DOER_VIAS   # FR11 N13: every unknown-doer via
            _learn_names(conn, pid, [c for c, _r in plots.exposed_cast(
                _dd, deeds.cast_of(conn, _dd or did))
                if not (_unk and c != pid and _r in deeds.DOER_ROLES)], now_min)
        except Exception as exc:
            print(f"[word] cast names not learnt: {exc}")
        learnt = _beliefs() or learnt
        for w_did, sub in _rows(
                conn,
                "MATCH (p:Character {id: $p})-[:INVOLVED_IN]->(wd:Deed)"
                "<-[:INVOLVED_IN]-(s:Character) "
                "WHERE wd.kind = 'widowed' AND s.id <> $p "
                "RETURN wd.id, s.id ORDER BY wd.id",
                {"p": pid}):
            if sub and deeds.death_id(sub) == did:
                deeds.learn(conn, pid, w_did, via, now_min, queue=False,
                            source=source or "")
        cands = list((w or {}).get("subjects") or [])
        for r in _rows(
                conn,
                "MATCH (c:Character)-[:INVOLVED_IN]->(d:Deed {id: $d}) "
                "RETURN c.id ORDER BY c.id", {"d": did}):
            if r[0] and r[0] not in cands:
                cands.append(r[0])
        for sub in cands:
            if not sub or sub == pid or deeds.death_id(sub) != did:
                continue
            w_did = f"deed_widowed_{deeds.h(pid + '|' + sub)}"
            is_spouse = bool(deeds.get(conn, w_did))
            if not is_spouse:
                try:
                    is_spouse = bool(_one(
                        conn,
                        "MATCH (p:Character {id: $p})-[:MARRIED_TO|WIDOW_OF]-"
                        "(s:Character {id: $s}) RETURN s.id ORDER BY s.id LIMIT 1",
                        {"p": pid, "s": sub}))
                except Exception:
                    is_spouse = bool(_one(
                        conn,
                        "MATCH (p:Character {id: $p})-[:MARRIED_TO]-"
                        "(s:Character {id: $s}) RETURN s.id ORDER BY s.id LIMIT 1",
                        {"p": pid, "s": sub}))
            if is_spouse:
                if not deeds.get(conn, w_did):
                    deeds.record(conn, "widowed", pid, roles={sub: "deceased"},
                                 deed_id=w_did, minute=now_min, crime_key="",
                                 teach_doers=False)
                deeds.learn(conn, pid, w_did, via, now_min, queue=False,
                            source=source or "")
        return bool(ok or learnt)
    except Exception as exc:
        print(f"[word] the lord did not learn deed {did}: {exc}")
        return False


def _omitted_in_sitting(conn, w):
    """True when `w` is mundane household gossip or private/secret news that
    should not surface in 'Hear his news' while a formal sitting is live."""
    kind = (w or {}).get("kind") or ""
    if kind in _SITTING_OMIT_KINDS:
        return True
    return _strict_bearer(conn, w or {})


_RENDER_WORD_KINDS = ("render_robbed", "render_kept_back")   # render_ride's morning words
# crime-flow H: the discoverer's word of an opening whodunnit (db/opening_crimes.WORD_KIND), minted
# at the forge for Day 3 09:00. Its STRICT bearer brings it (the wronged may carry his own news);
# it is never told before its day, even asked ("Hear his news" on Day 1 would tell a theft that has
# not yet happened); its delivery surfaces the hook (_surface_opening_crime).
OPENING_CRIME_KIND = "opening_crime"


def _surface_opening_crime(conn, w, now_min):
    """The opening crime's word has reached the lord (mouth, span or letter): the hidden hook
    surfaces (opening_hook.mark_surfaced, as finance_elbow._surface_hook does for the skim) and
    Day 3's one paced visit is spent (the word is urgent, so the pace never held it)."""
    if (w or {}).get("kind") != OPENING_CRIME_KIND:
        return
    try:
        from db import opening_hook, opening_pace
        opening_hook.mark_surfaced(conn, int(now_min) // 1440)
        opening_pace.made(conn, now_min)
    except Exception as exc:
        print(f"[word] opening crime surfacing skipped: {exc}")


def _paced_to_day_two(now_min, det):
    """Word the opening pace dated to day 2 09:00 or later (opening_pace.anchor), asked
    for while the news is still closed. Read for render_ride's words only: a carrier's or
    spymaster's report may carry a later news_at by design and stays hearable on day 1
    (carriers_probe, spymaster_investigate_probe, spy_staff_probe went red without that)."""
    try:
        from db import opening_pace
        return (opening_pace.closed(now_min)
                and int((det or {}).get("news_at") or 0) >= opening_pace.news_open())
    except Exception:
        return False


def pending_for_bearer(conn, pid, bearer_cid, formal_live=False):
    """Open (pending or carrying) HOUSEHOLD/HERE word that `bearer_cid` is to
    bring the lord, oldest first - what "Hear his news" would let him say in
    the talk. Far word is a letter's and never his to speak.
    When `formal_live` is True (a formal council sitting is live), mundane
    `deed_report` gossip and non-sitting private/secret news are omitted so
    the council table hears official business rather than hall hearsay."""
    if not pid or not bearer_cid:
        return []
    out = []
    now_min = None
    for ev_id, _det, w in _open_items(conn):
        if w.get("scope") == FAR:
            continue
        if bearer_cid not in ((w.get("bearer") or ""), (w.get("carrier") or "")):
            continue
        if (w.get("kind") or "") in _RENDER_WORD_KINDS:
            if now_min is None:
                now_min = _now(conn)
            if _paced_to_day_two(now_min, _det):
                continue        # the January account's word, dated day 2 09:00 (render_ride,
                                # user 11-29): not the steward's to tell on day 1, even asked
        if (w.get("kind") or "") == OPENING_CRIME_KIND:
            if now_min is None:
                now_min = _now(conn)
            if int(_det.get("news_at") or 0) > now_min:
                continue        # crime-flow H: the opening crime is found on its own day, never asked early
        until = int(w.get("until") or 0)
        if until:
            if now_min is None:
                now_min = _now(conn)
            if now_min > until:
                continue        # past its moment (a lapsed grievance's warning): never spoken late
        if formal_live and _omitted_in_sitting(conn, w):
            continue
        out.append(ev_id)
    return out


def pending_for_bearer_in_sitting(conn, pid, bearer_cid, formal_live=False):
    """Sitting-aware entry point for 'Hear his news': delegates to
    `pending_for_bearer(..., formal_live=bool(formal_live))`."""
    return pending_for_bearer(conn, pid, bearer_cid,
                              formal_live=bool(formal_live))


def deliver_for_bearer(conn, pid, bearer_cid, now_min=None, formal_live=False):
    """The lord asked this soul, in the talk, to tell his news: the word is
    SPOKEN now (the lord learns it 'told', the journal and the bearer's memory
    hold it), and any walk-up the bearer had begun is called off. Returns
    {"ok", "ev_ids", "facts", "deed_ids"}; the facts are for the bearer's turn."""
    none = {"ok": False, "ev_ids": [], "facts": [], "deed_ids": []}
    if not _PASS_LOCK.acquire(timeout=2.0):
        return none
    try:
        ev_ids = pending_for_bearer(conn, pid, bearer_cid,
                                    formal_live=bool(formal_live))
        if not ev_ids:
            return none
        facts, deed_ids = [], []
        for ev_id in ev_ids:
            w = (_load(conn, ev_id) or {}).get("word") or {}
            facts.extend(render(conn, f) for f in (w.get("facts") or []))
            if w.get("deed_id"):
                deed_ids.append(w["deed_id"])
        with _LOCK:
            _carrying.pop(bearer_cid, None)
        _call_off_bearer(conn, bearer_cid, ev_ids, facts)
        done = _spoken(conn, bearer_cid, {"ev_ids": ev_ids})
        return {"ok": bool(done), "ev_ids": ev_ids, "facts": facts,
                "deed_ids": deed_ids}
    finally:
        _PASS_LOCK.release()


def span_tell_due(conn, now_min=None):
    """THE SPAN'S SERVANTS (user 11-04): while the days turn nobody walks (the idle engine
    is suspended), so household word sat 'pending' - or 'carrying', a walk-up staged that
    never came - until the span was over. In a span the servants ARE telling the lord: every
    household / here word whose day has come is SPOKEN now by its bearer (its named bearer,
    else the seat's steward), exactly as a walk-up's line is (_spoken: he learns it 'told',
    his journal holds it in names he knows, the bearer remembers telling him) - the chain of
    who told whom is kept. Returns one entry per matter for the Span window's line:
    {text, teller, teller_cid, kind, ev_id, deed_id, war_id, facts}. Never far word (letters
    ride the post), never a secret plot report whose named bearer is not at the seat (that
    goes by him or by no one: the ordinary pass decides), never held 'ask_only' news."""
    if not _PASS_LOCK.acquire(timeout=5.0):
        return []
    out = []
    try:
        pid = _player(conn)
        if not pid:
            return []
        now_min = _now(conn) if now_min is None else int(now_min)
        seat = seat_of(conn, pid)
        steward = steward_of(conn, seat) if seat else None
        # Where he STANDS, not where his bed is (user 11-05): household word is
        # told in person only at his seat; HERE word is the place he is in, and
        # its steward tells it. Abroad, household word stays for the household
        # -> letter path.
        here = lord_place(conn, pid) or seat
        here_steward = (steward_of(conn, here) if here and here != seat
                        else steward)
        try:
            from db import death_narrative as dn
        except Exception:
            dn = None
        groups = {}
        roster_ids = None
        for ev_id, det, w in _open_items(conn):
            state = w.get("state")
            if state not in ("pending", "carrying") or w.get("scope") == FAR:
                continue
            if int(det.get("news_at") or 0) > now_min or w.get("ask_only"):
                continue
            if w.get("scope") == HERE and w.get("origin") not in ("", here):
                continue
            if w.get("scope") == HOUSEHOLD and here != seat:
                continue
            if _lord_knows(conn, pid, ev_id):
                _set_state(conn, ev_id, "delivered", by="known")
                continue
            _age = now_min - int(det.get("news_at") or 0)
            _until = int(w.get("until") or 0)
            if _until and now_min > _until:
                _set_state(conn, ev_id, "lapsed")       # as _household_pass lapses it
                continue
            if w.get("scope") == HERE and _age > HERE_TTL_MIN:
                _expire_here(conn, pid, ev_id, det, w, now_min)
                continue
            want = w.get("bearer") or ""
            _barred = deed_parties(conn, [w.get("deed_id")]) | _word_parties(w)
            if want and _strict_bearer(conn, w):
                # by its named bearer or by no one: he tells it if he is alive, free and at
                # the seat; else the ordinary pass decides (a letter he writes, or it lapses)
                try:
                    from db import dungeon as _dg, drama_engine as _de
                    if roster_ids is None:
                        roster_ids = {m["cid"] for m in _de._load_roster(conn, seat)} if seat else set()
                    ok = (_alive(conn, want) and not _dg.edge_of(conn, want)
                          and want in roster_ids
                          and (w.get("kind") == OPENING_CRIME_KIND or want not in _barred))
                except Exception:
                    ok = False
                if not ok:
                    continue
                groups.setdefault(want, []).append((ev_id, det, w))
                continue
            def _free(c):
                if not c or c in _barred:
                    return False
                try:
                    from db import dungeon as _dgf
                    return _alive(conn, c) and not _dgf.edge_of(conn, c)
                except Exception:
                    return _alive(conn, c)
            _stew = here_steward if w.get("scope") == HERE else steward
            bearer = next((c for c in (want, w.get("carrier"), _stew) if _free(c)), None)
            if not bearer and _barred:
                try:
                    from db.household_generator import page_of
                    from db import officer_missions as _om_st
                    _alts = [page_of(conn, pid)] + [
                        _om_st.seat_holder(conn, pid, r)
                        for r in ("chancellor", "marshal", "spymaster", "steward")
                    ]
                    bearer = next((c for c in _alts if _free(c)), None)
                except Exception:
                    bearer = None
            if not bearer:
                continue        # no one free to tell it: it waits for the ordinary pass
            groups.setdefault(bearer, []).append((ev_id, det, w))
        for bearer, batch in groups.items():
            label = "a servant of the house"
            if dn is not None:
                try:
                    label = dn._known_name(conn, pid, bearer)[0] or label
                except Exception:
                    pass
            ids = []
            for ev_id, det, w in batch:
                facts = [render(conn, f, viewer=pid) for f in (w.get("facts") or [])]
                if not facts:
                    continue
                ids.append(ev_id)
                out.append({
                    # 160 = span_engine._clean_headlines' cap: the client matches the line by text
                    "text": _clip_line(
                        _format_report_line(label, " ".join(facts), str(w.get("kind") or ""), f"{ev_id}|{bearer}", span=True),
                        160),
                    "teller": label, "teller_cid": bearer,
                    "kind": str(w.get("kind") or ""), "ev_id": ev_id,
                    "deed_id": str(w.get("deed_id") or ""),
                    "war_id": str(det.get("war_id") or ""),
                    "facts": facts,
                })
            if not ids:
                continue
            with _LOCK:
                _carrying.pop(bearer, None)
            _spoken(conn, bearer, {"ev_ids": ids})
    except Exception as exc:
        print(f"[word] span telling skipped: {exc}")
    finally:
        _PASS_LOCK.release()
    return out


def _beat_carries(conn, cid, ev_ids):
    """Did this soul walk up WITH our word? Asked of the beat's own flags —
    by content, not by recency (a valet's beat can stand at a later minute
    than a walk-up staged while the clock was still)."""
    if not ev_ids:
        return False
    try:
        rows = _rows(conn, "MATCH (e:EventNode) WHERE e.subject_id = $c "
                           "AND e.template_key IN ['approach_beat', "
                           "'confrontation_beat'] AND e.detail CONTAINS $n "
                           "RETURN e.id, e.abs_minute, e.detail "
                           "ORDER BY e.abs_minute DESC, e.id DESC",
                     {"c": cid, "n": ev_ids[0]})
    except Exception:
        return False
    for _id, _abs, detail in rows:
        try:
            flags = (json.loads(detail or "{}").get("flags") or {})
        except (TypeError, ValueError):
            continue
        if set(flags.get("word") or []) & set(ev_ids):
            return True
    return False


def walk_up_word_spent(conn, cid):
    """This soul's latest walk-up carried word the lord has since heard (he
    asked "Hear his news" before the written opening landed): that opening
    would say it a second time, so it is not filed."""
    try:
        rows = _rows(conn, "MATCH (e:EventNode) WHERE e.subject_id = $c "
                           "AND e.template_key IN ['approach_beat', "
                           "'confrontation_beat'] RETURN e.detail "
                           "ORDER BY e.abs_minute DESC, e.id DESC LIMIT 1",
                     {"c": cid})
        flags = (json.loads(rows[0][0] or "{}").get("flags") or {})             if rows else {}
    except Exception:
        return False
    ids = flags.get("word") or []
    return bool(ids) and all(
        ((_load(conn, e) or {}).get("word") or {}).get("state") == "delivered"
        for e in ids)


def _journal(conn, pid, text, about_id, dedup_key):
    try:
        from db import death_narrative as dn
        dn._journal(conn, pid, text, about_id=about_id, dedup_key=dedup_key)
    except Exception as exc:
        print(f"[word] journal skipped: {exc}")


# ---------------------------------------------------------------------------
# The council's hour — told by mouth, once per sitting
# ---------------------------------------------------------------------------

def _council_word(conn, pid, locations, now_min):
    """The table is called and the lord is elsewhere in the keep: his page
    (or steward) goes to tell him. Once per sitting — the sitting's own node
    carries the word, and delivery pins it."""
    try:
        fort = lord_place(conn, pid, locations)
        if not fort:
            return
        # Only HIS council: lodged at another castle he stands in the HOST's
        # keep, and his page must not summon him to the host lord's table
        # (user 11-05; seat_of is his bed's roof = his own seat).
        if fort != seat_of(conn, pid):
            return
        from db import council_session as cs
        g = cs.gathering(conn, fort, now_min)
        if not g:
            return
        if (locations or {}).get(pid) == g.get("room_id"):
            return
        det = _load(conn, g["id"]) or {}
        if isinstance(det.get("word"), dict) or _lord_knows(conn, pid, g["id"]):
            return
        room = f"the {cs.the(g.get('room_name') or 'council chamber')}"
        fact = (f"The council sits now in {room}, waiting on the lord."
                if g.get("open") else
                f"The council gathers in {room}; the sitting opens "
                f"{cs.clock_words(g['abs_minute'])}.")
        from db.household_generator import page_of
        send_word(conn, facts=[fact], subjects=[], origin_id=fort, scope=HERE,
                  kind="council", ev_id=g["id"], bearer=page_of(conn, pid),
                  urgent=True, until=g.get("ends_abs"))
    except Exception as exc:
        print(f"[word] council word skipped: {exc}")


def lapse_council_word(conn, ev_id):
    """THE SUMMONS IS MOOT ONCE THE SITTING HAS OPENED, RISEN OR BEEN CLOSED.

    `_council_word` sends the page with "the council gathers..." and sets
    `until` to the sitting's end - but nothing cancelled it when the lord
    convened the sitting, adjourned it, or it was closed in his absence, so a
    page already on his feet (or still pending) could bring the summons to a
    meeting that was over. Called from all three.

    Lapses a `kind="council"` word on this event that is still open (pending or
    carrying): the record goes to `lapsed`, the bearer's carrying entry drops
    this event, her walk-up to the lord is called off when it carried nothing
    else, and her "I have word for my lord" note is cleared when it said only
    this. Returns True when a word was lapsed. Any other kind, and any word
    already delivered or lapsed, is left alone."""
    if not ev_id:
        return False
    det = _load(conn, ev_id)
    w = (det or {}).get("word")
    if not isinstance(w, dict) or w.get("kind") not in ("council", "council_check") \
            or w.get("state") not in _OPEN_STATES:
        return False
    # The pass is the other writer of this record: take its lock if it can be
    # had in a moment, and go on without it if not (the flip is idempotent).
    got = _PASS_LOCK.acquire(timeout=2.0)
    try:
        det = _load(conn, ev_id)
        w = (det or {}).get("word")
        if not isinstance(w, dict) or w.get("state") not in _OPEN_STATES:
            return False
        bearers = set()
        if w.get("carrier"):
            bearers.add(w["carrier"])
        _set_state(conn, ev_id, "lapsed", carrier="")
        with _LOCK:
            for cid, rec in list(_carrying.items()):
                if ev_id not in (rec.get("ev_ids") or ()):
                    continue
                bearers.add(cid)
                rest = [e for e in rec["ev_ids"] if e != ev_id]
                if rest:
                    rec["ev_ids"] = rest
                else:
                    _carrying.pop(cid, None)
        facts = [render(conn, f) for f in (w.get("facts") or [])]
        for cid in bearers:
            _call_off_bearer(conn, cid, ev_id, facts)
        print(f"[word] the council word on {ev_id} lapsed: the sitting is "
              f"no longer to come")
        return True
    finally:
        if got:
            _PASS_LOCK.release()


def _call_off_bearer(conn, cid, ev_id, facts):
    """The page carrying a lapsed council word: stop the walk-up it started and
    clear the note it wrote - but only what was THIS word's alone (a visit may
    carry two matters; the other one still wants telling). `ev_id` is one id
    or the collection of ids being called off."""
    ev_set = {ev_id} if isinstance(ev_id, str) else set(ev_id)
    try:
        from db import idle_engine as ie
        n = ie._notes.get(cid) or {}
        s = n.get("search") or {}
        carried = set(((s.get("flags") or {}).get("word")) or [])
        with _LOCK:
            other = _carrying.get(cid)
        if other and any(e not in ev_set for e in (other.get("ev_ids") or ())):
            return              # still bringing something else
        if carried and carried <= ev_set:
            n.pop("search", None)
        if _beat_carries(conn, cid, sorted(ev_set)):
            ie.consume_pending_approach(conn, cid)
        row = _one(conn, "MATCH (m:MemoryNode {id: $id}) "
                         "RETURN m.subjective_summary",
                   {"id": f"mem_state_{cid}"})
        if row and (row[0] or "") == \
                f"I have word for my lord: {' '.join(facts)}":
            conn.execute("MATCH (m:MemoryNode {id: $id}) "
                         "SET m.subjective_summary = ''",
                         {"id": f"mem_state_{cid}"})
    except Exception as exc:
        print(f"[word] the bearer {cid} was not called off: {exc}")


# ---------------------------------------------------------------------------
# By post — the far pass and the drafter
# ---------------------------------------------------------------------------

def _voice():
    """The model, or None (no client, or SOVEREIGN_NO_LLM)."""
    if _os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return None
    try:
        import mainref
        m = mainref.live_main()
        return getattr(m, "ai_client", None) if m else None
    except Exception:
        return None


def _styled_lord(conn, sender, pid):
    """How THIS sender styles the lord: kin by the kin word, anyone else as
    their lord — by name only if they know it."""
    prow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.gender",
                {"id": pid})
    pname = (prow[0] if prow else None) or ""
    female = bool(prow and str(prow[1] or "").lower().startswith("f"))
    first = pname.split()[0] if pname else ""
    try:
        from db.name_knowledge import knows_name
        known = knows_name(conn, sender, pid)
    except Exception:
        known = False
    rel = None
    if _one(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]-(b:Character "
                  "{id: $b}) RETURN b.id ORDER BY b.id LIMIT 1",
            {"a": sender, "b": pid}):
        rel = "my wife" if female else "my husband"
    elif _one(conn, "MATCH (a:Character {id: $a})-[:IS_PARENT_OF]->"
                    "(b:Character {id: $b}) RETURN b.id ORDER BY b.id LIMIT 1",
              {"a": sender, "b": pid}):
        rel = "my daughter" if female else "my son"
    elif _one(conn, "MATCH (a:Character {id: $b})-[:IS_PARENT_OF]->"
                    "(b:Character {id: $a}) RETURN b.id ORDER BY b.id LIMIT 1",
              {"a": sender, "b": pid}):
        rel = "mother" if female else "father"
    elif sender in _kin(conn, pid, betrothed=False):
        rel = "sister" if female else "brother"
    if rel:
        return f"{rel} {first}".strip() if known and first else rel
    lady = "my lady" if female else "my lord"
    return f"{lady} {first}" if known and first else lady


def _styled_reader(conn, sender, reader, purpose=""):
    """How the writer styles the READER. The lord's own mail keeps _styled_lord.
    A soul-voiced letter between two others (Argon review 11-03): a love letter
    names nobody - it may be found - and a reader who is not the writer's lord
    and not his kin is never 'my lord': the first name if the writer knows it."""
    if purpose == "love":
        return "their lover, whom the letter does not name"
    styled = _styled_lord(conn, sender, reader)
    try:
        from db import post_engine as _pe_sr
        is_lord = reader == _pe_sr._player_id(conn)
    except Exception:
        is_lord = True
    if purpose and not is_lord and str(styled).lower().startswith(("my lord", "my lady")):
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": reader})
        first = ((row[0] if row else None) or "").split()
        try:
            from db.name_knowledge import knows_name
            known = knows_name(conn, sender, reader)
        except Exception:
            known = False
        return first[0] if (known and first) else "the one they write to"
    return styled


def _letter_payload(conn, sender, pid, facts, place, frame="", purpose="",
                    exclude=(), office=""):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, "
                     "c.personality_description, coalesce(c.roles, []), "
                     "coalesce(c.is_noble, false)", {"id": sender})
    name = (row[0] if row else None) or "someone"
    try:
        from db.masked_presence import station_role
        station = station_role((row[2] if row else None) or [],
                               fallback="a noble" if (row and row[3])
                               else "a commoner",
                               conn=conn, cid=sender)
    except Exception:
        station = "a soul of the realm"
    title = _one(conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->"
                       "(t:TitleNode) RETURN t.name ORDER BY t.name LIMIT 1",
                 {"id": sender})
    if title and title[0]:
        station = f"{station}, holding {title[0]}"
    regard = []
    try:
        from db import idle_engine as ie
        m = ie._main_live()
        for kind, table in (("opinion", "OPINION_OF"), ("trust", "TRUST_OF")):
            fn = getattr(m, f"approx_{kind}", None) if m else None
            if fn:
                regard.append(f"{kind}: "
                              f"{fn(ie._rel_score(conn, sender, pid, table))}")
    except Exception:
        pass
    where = None
    orig = (place_of(conn, place, keep_hamlet=True) or place) if place else _origin_place_of(conn, sender)
    if orig:
        prow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": orig})
        where = strip_place_article(conn, prow[0]) if (prow and prow[0]) else None
    thread = ""
    dossier = ""
    try:
        from db import post_engine as _pe
        thread = _pe.letter_thread_block(conn, sender, pid, sender,
                                         exclude=tuple(exclude))
        # the parley's own dossier of the reader and the writer (user 11-04): a sister
        # writing news writes as his sister, as she does in her replies
        dossier = _pe.writer_dossier(conn, sender, pid)
    except Exception as exc:
        print(f"[word] letter thread skipped: {exc}")
    return {"sender": {"name": name, "station": station,
                       "nature": ((row[1] if row else None) or "")[:300],
                       "regard_for_lord": "; ".join(regard) or "unknown"},
            "lord": _styled_reader(conn, sender, pid, purpose),
            "written_at": where or "their own hall",
            **({"frame": str(frame)} if frame else {}),
            **({"purpose": LETTER_PURPOSES[purpose].replace(
                    "{office}", str(office or "officer"))}
               if LETTER_PURPOSES.get(purpose) else {}),
            **({"letters_between_you": thread} if thread else {}),
            **({"what_you_know": dossier} if dossier else {}),
            "facts": list(facts)}


def _draft_letter(client, payload):
    """One completion; {"greeting", "body", "closing"} (db/letter_form.py),
    or None (no letter this pass)."""
    try:
        resp = client.chat.completions.create(
            model="default", max_tokens=1300, temperature=0.8, timeout=90.0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": _NEWS_LETTER_SYS},
                      {"role": "user", "content": json.dumps(payload)}],
            extra_body={"thinking_budget_tokens": 0})
        msg = resp.choices[0].message
        raw = (getattr(msg, "content", None) or "").strip()
        try:
            from llm_util import extract_json_block
            data = json.loads(extract_json_block(raw or "{}"))
        except Exception:
            start, end = raw.find("{"), raw.rfind("}")
            data = json.loads(raw[start:end + 1]) if start >= 0 else {}
        from db import letter_form
        greeting, body, closing = letter_form.clean_parts(
            data, (payload.get("sender") or {}).get("name") or "")
        if not body:
            return None
        return {"greeting": greeting, "body": body, "closing": closing,
                "gist": letter_form.clean_gist(data.get("gist"))}
    except Exception as exc:
        print(f"[word] the letter was not drafted: {exc}")
        return None


def _far_pass(conn, pid, now_min, scan=True):
    """The post's half of the door. Every pass (the pulse included): land any
    letter the drafter has finished, and hand the next waiting draft to the
    background slot if it is free. The clock path alone (scan=True, at most
    once a game hour) looks for word that is due a letter.

    The scan and the hand-off are split on purpose: the one background slot
    is taken by the clock's own idle dispatch right before this pass runs, so
    a draft that could only be queued in the same breath as its scan lost
    that race on every tick and was never written."""
    _drain_drafts(conn, pid, now_min)
    if scan and now_min - _far_last["min"] >= FAR_PASS_GAP_MIN:
        _far_last["min"] = now_min
        _far_scan(conn, pid, now_min)
    _pump_drafts()
    _plot_letter_pass(conn, pid, now_min, scan)


def _far_scan(conn, pid, now_min):
    by_sender = {}
    for ev_id, det, w in _open_items(conn):
        if w.get("scope") != FAR or w.get("state") != "pending":
            continue
        with _LOCK:
            if ev_id in _drafting:
                continue
        news_at = int(det.get("news_at") or 0)
        if now_min - news_at > LOOKBACK_DAYS * 1440:
            _set_state(conn, ev_id, "lapsed")
            continue
        _until = int(w.get("until") or 0)
        if _until and now_min > _until:      # moot before it is written: a warning never rides after the thing
            _set_state(conn, ev_id, "lapsed")
            continue
        if news_at > now_min or int(w.get("retry_at") or 0) > now_min:
            continue
        if _lord_knows(conn, pid, ev_id):
            _set_state(conn, ev_id, "delivered", by="known")
            continue
        snd = w.get("sender")
        if not snd or not _alive(conn, snd):
            snd = far_sender(conn, pid, w.get("subjects") or [],
                             w.get("origin"), now_min)
            if not snd:
                _set_state(conn, ev_id, "lapsed")
                continue
            w["sender"] = snd
            det["word"] = w
            _save(conn, ev_id, det)
        by_sender.setdefault(snd, []).append((ev_id, det, w))
    if not by_sender or _voice() is None:
        # No voice in the realm: no letter — and never a canned one. The
        # word stays pending; a later scan finds it again.
        return
    for snd in sorted(by_sender):
        group = sorted(by_sender[snd],
                       key=lambda t: (int(t[1].get("news_at") or 0), t[0]))
        first_at = int(group[0][1].get("news_at") or 0)
        batch = [t for t in group
                 if int(t[1].get("news_at") or 0) - first_at
                 <= FAR_BATCH_WINDOW_MIN]
        facts = []
        for _e, _d, w in batch:
            facts.extend(render(conn, f) for f in (w.get("facts") or []))
        origin_hint = next((w.get("origin") for _e, _d, w in batch if w.get("origin")), None)
        place = _origin_place_of(conn, snd, fallback=origin_hint)
        # The payload is read HERE, on the request thread; the background
        # job only ever talks to the model.
        frame = " ".join(dict.fromkeys(
            str(w.get("frame")) for _e, _d, w in batch if w.get("frame")))
        payload = _letter_payload(conn, snd, pid, facts, place, frame=frame)
        ev_ids = [t[0] for t in batch]
        with _LOCK:
            _drafting.update(ev_ids)
            _to_draft.append((snd, ev_ids, payload))


def _pump_drafts():
    """Hand the next waiting draft to the one background slot, if free."""
    with _LOCK:
        if not _to_draft:
            return
        snd, ev_ids, payload = _to_draft[0]
    client = _voice()
    if client is None:
        # The voice went away while the draft waited: nothing is written.
        with _LOCK:
            _to_draft.pop(0)
            _drafting.difference_update(ev_ids)
        return
    if _queue_draft(client, snd, ev_ids, payload):
        with _LOCK:
            if _to_draft and _to_draft[0][1] == ev_ids:
                _to_draft.pop(0)


def _queue_draft(client, sender, ev_ids, payload):
    import tick_engine

    def _job(_evs, _s=sender, _ids=list(ev_ids), _p=payload):
        body = None
        try:
            body = _draft_letter(client, _p)
        finally:
            with _LOCK:
                _drafts.append((_s, _ids, body))
    if tick_engine.queue_background(_job):
        print(f"[word] {sender} sits down to write to the lord "
              f"({len(ev_ids)} matter(s))")
        return True
    return False


def _drain_drafts(conn, pid, now_min):
    with _LOCK:
        batch, _drafts[:] = list(_drafts), []
    for sender, ev_ids, body in batch:
        with _LOCK:
            _drafting.difference_update(ev_ids)
        live = []
        stale = False
        for ev_id in ev_ids:
            det = _load(conn, ev_id)
            w = (det or {}).get("word") or {}
            if w.get("state") == "pending" and w.get("scope") == FAR:
                until = int(w.get("until") or 0)
                if until and now_min > until:
                    # its moment passed while the letter was written: it
                    # lapses, never delivered late (the far pass's own rule)
                    _set_state(conn, ev_id, "lapsed")
                    stale = True
                    continue
                live.append((ev_id, w))
        if not live:
            continue
        if stale:
            # the body speaks of the lapsed matter too: the rest is written
            # afresh on the next far pass (no try spent), never sent stale
            for ev_id, w in live:
                _set_state(conn, ev_id, "pending", retry_at=now_min)
            continue
        if not body:
            for ev_id, w in live:
                _set_state(conn, ev_id, "pending",
                           tries=int(w.get("tries") or 0) + 1,
                           retry_at=now_min + FAR_RETRY_MIN)
            print(f"[word] {sender}'s letter went unwritten; tried again later")
            continue
        _post_letter(conn, sender, pid, body, [e for e, _w in live], now_min)


def _post_letter(conn, sender, pid, body, ev_ids, now_min):
    from db import post_engine
    parts = body if isinstance(body, dict) else {"body": body}
    body = parts.get("body") or ""
    origin_hint = next((ow for e in (ev_ids or ()) if (ow := ((_load(conn, e) or {}).get("word") or {}).get("origin"))), None)
    lid = post_engine.create_letter(conn, sender, pid, body, intent="news", signed=True,
                                    origin="instrument", gist=parts.get("gist") or "",
                                    from_place=_origin_place_of(conn, sender, fallback=origin_hint))
    if not lid:
        print(f"[word] the post would not take {sender}'s letter")
        return None
    letter = post_engine.load_letter(conn, lid)
    if letter is not None:
        letter["word_events"] = list(ev_ids)
        # a match the word carries (deed reactions P3): the lord is told of
        # it when he reads this letter (post_api.read_letter ->
        # contracts.on_letter), and the row waits on it meanwhile
        cids = []
        for ev_id in ev_ids:
            w = ((_load(conn, ev_id) or {}).get("word")) or {}
            for iid in w.get("contract_ids") or []:
                if iid not in cids:
                    cids.append(iid)
        if cids:
            letter["contract_ids"] = cids
        # a knock the lord is away from rides as this letter (C5): opened, the
        # invitation awaits his answer (post_api.read_letter -> plot_schemes)
        pids = []
        for ev_id in ev_ids:
            w = ((_load(conn, ev_id) or {}).get("word")) or {}
            for plot_id in w.get("plot_invite_ids") or []:
                if plot_id not in pids:
                    pids.append(plot_id)
        if pids:
            letter["plot_invite_ids"] = pids
        from db import letter_form
        letter_form.apply_parts(letter, parts.get("greeting") or "",
                                parts.get("closing") or "")
        # A lord away from his seat is written to where he is, when he is
        # anywhere a courier can find him; on the road it waits at home.
        try:
            here = lord_place(conn, pid)
            seat = seat_of(conn, pid)
            if here and here != seat and not _lord_travelling(conn, pid):
                letter["to_place"] = here
        except Exception:
            pass
        post_engine.save_letter(conn, letter)
    for ev_id in ev_ids:
        _set_state(conn, ev_id, "lettered", letter_id=lid,
                   lettered_min=now_min)
    print(f"[word] {sender}'s letter {lid} is sealed for the post "
          f"({len(ev_ids)} matter(s))")
    return lid


# ---------------------------------------------------------------------------
# Plot letters an NPC writes to the lord (C5): invitations into a plot, and the
# replies to the lord's own. The letter is minted EMPTY by db/plot_schemes.py
# and the post holds it (post_engine.unwritten) until the model has written it
# through THIS drafter - the same news-letter prompt and the same background
# slot as every far letter. No model, no letter: it waits, never a canned body.
# ---------------------------------------------------------------------------
_plot_to_draft = []     # [(letter_id, payload)] waiting for the slot
_plot_drafted = []      # [(letter_id, parts|None)] landed by the drafter
_plot_drafting = set()  # letter ids at, or waiting for, the drafter
_plot_retry = {}        # letter id -> game minute after which it is tried again


def _plot_letter_facts(conn, letter):
    """The plain facts a plot letter must carry, composed from the plot's own
    record (DATA for the drafter, never shown as written). Fixed wording of
    facts only - the voice is the model's."""
    from db import plot_schemes as ps
    from db import plots
    sender = letter.get("sender_cid") or ""
    facts = []
    for plot_id in letter.get("plot_invite_ids") or []:
        plot = plots.get_plot(conn, plot_id)
        if not plot:
            continue
        inv = ((plot.get("detail_obj") or {}).get("invites") or {}).get(letter.get("recipient_cid") or "") or {}
        aim = ps.AIM_LABELS.get((plot["kind"], plot["aim"]), "a plot")
        if inv.get("role") == "recruit":
            job = dict(ps.JOBS_FOR_AIM.get((plot["kind"], plot["aim"]), ())).get(str(inv.get("job") or ""), "")
            facts.append(f"{tok(sender)} writes in confidence to ask the lord to join a plot against "
                         f"{tok(plot['target_id'])} (its aim: {aim.lower()})"
                         + (f", taking this part: {job.lower()}" if job else "") + ". The lord's answer is wanted.")
        else:
            facts.append(f"{tok(sender)} writes in confidence to ask the lord to lend his backing, quietly, to a plot "
                         f"against {tok(plot['target_id'])} (its aim: {aim.lower()}). The lord's answer is wanted.")
    rep = letter.get("plot_reply")
    if isinstance(rep, dict) and rep.get("plot_id"):
        plot = plots.get_plot(conn, str(rep["plot_id"]))
        if plot:
            tgt = tok(plot["target_id"])
            who = tok(sender)
            facts.append({
                "join": f"{who} answers the lord's proposal: they will join the plot against {tgt} and take the part offered.",
                "back": f"{who} answers the lord's proposal: they will lend their backing to the plot against {tgt}.",
                "refuse": f"{who} answers the lord's proposal: they decline the plot against {tgt} and will keep silent about it.",
                "withdraw": f"{who} writes that they withdraw from the lord's plot against {tgt}; what is done stays done.",
            }.get(str(rep.get("choice") or ""), ""))
    return [f for f in facts if f]


def in_flight(lid):
    """True while the drafter holds this letter (popped from the queue, its words
    not yet landed): its facts are fixed. A letter still WAITING for the slot is
    not in flight - its payload is built fresh when the slot reaches it."""
    with _LOCK:
        return lid in _plot_drafting and not any(x[0] == lid for x in _plot_to_draft)


def _draft_payload(conn, pid, letter):
    """The drafter's payload for a soul-voiced draft letter, from the letter as
    it stands NOW (a digest takes facts while it waits). None for a letter with
    no draft."""
    from db import post_engine as pe
    draft = letter.get("draft") or {}
    if not draft:
        return None
    fp = letter.get("from_place")
    origin = (place_of(conn, fp, keep_hamlet=True) or fp) if fp else _origin_place_of(conn, letter.get("sender_cid") or "")
    return _letter_payload(conn, letter.get("sender_cid") or "", letter.get("recipient_cid") or pid,
                           [str(f) for f in (draft.get("facts") or [])], origin,
                           purpose=str(draft.get("purpose") or ""), exclude=(letter["id"],), office=str(draft.get("office") or ""))


def _clip_line(text, cap):
    """A line cut to `cap` characters the way a reader would: at the last
    sentence's end when one falls in the latter half, else at a word, with an
    ellipsis - never mid-word (bf1104d, report 20261104-214659: a Span tiding
    ended "...in his absence. The tab"). The whole word stays in the line's
    own facts (the tiding opens to them)."""
    text = " ".join(str(text or "").split())
    if len(text) <= cap:
        return text
    head = text[:cap - 1]
    stop = max(head.rfind(". "), head.rfind("; "))
    if stop >= cap // 2:
        return head[:stop + 1] + " …"
    space = head.rfind(" ")
    if space > 0:
        head = head[:space]
    return head.rstrip(" ,;:") + "…"


def _petition_letter_void(conn, pid, letter):
    """bf1104c W4: a petition letter whose petition no longer stands (the soul took a seat
    or a household post while it waited to be written) is cancelled before the drafter is
    spent on it, and its bearer is let go (bearer.release_letter). The letter finds its
    petition through letter["matter_ids"] (matter_post.stamp_letter). -> True when cancelled."""
    try:
        from db import petitions, bearer
        from db import post_engine as pe
        mids = list(letter.get("matter_ids") or [])
        if not mids:
            # AN UNLINKED petition letter (minted before the bearer stamped its
            # petition id - report 20261104-214443: Rollo, a seated Court Volkhv,
            # asked again for "a place in your household" from an old save): it
            # stands only if one of its writer's own petitions still stands.
            sender = letter.get("sender_cid") or ""
            mine = [p for p in (petitions.open_petitions(conn) or [])
                    if p.get("cid") == sender]
            if any(petitions.still_valid(conn, pid, p)[0] for p in mine):
                return False
            pe.set_state(conn, letter, "lost")
            pe._detach_item(conn, letter["id"])   # no pickable sealed letter left in a nook or a courier's hand
            bearer.release_letter(conn, letter["id"])
            print(f"[word] petition letter {letter['id']} cancelled: "
                  f"no petition of its writer stands")
            return True
        for mid in mids:
            pet = petitions.petition_by_id(conn, mid)
            # a petition the daily pass already dropped (lapsed, answered) is
            # gone from the store: its letter is void too (Argon on bf1104c)
            if pet is not None and petitions.still_valid(conn, pid, pet)[0]:
                continue
            pe.set_state(conn, letter, "lost")
            pe._detach_item(conn, letter["id"])   # no pickable sealed letter left in a nook or a courier's hand
            bearer.release_letter(conn, letter["id"])
            print(f"[word] petition letter {letter['id']} cancelled: {mid} no longer stands")
            return True
    except Exception as exc:
        print(f"[word] petition letter check skipped: {exc}")
    return False


def _plot_letter_pass(conn, pid, now_min, scan):
    """Land the plot letters the drafter has finished; on the hourly scan find
    those still unwritten and queue them; hand the next to the slot."""
    from db import post_engine as pe
    from db import letter_form
    with _LOCK:
        batch, _plot_drafted[:] = list(_plot_drafted), []
    for lid, parts in batch:
        with _LOCK:
            _plot_drafting.discard(lid)
        letter = pe.load_letter(conn, lid)
        if letter is None or letter.get("body"):
            continue
        if not parts or not parts.get("body"):
            _plot_retry[lid] = now_min + FAR_RETRY_MIN
            print(f"[word] plot letter {lid} went unwritten; tried again later")
            continue
        if letter.get("draft"):
            # a soul-voiced letter (a letter home, a love letter): the words
            # land and the letter goes where its mint meant it to go
            _purpose = str((letter.get("draft") or {}).get("purpose") or "")
            # a petition that fell while its letter waited for the drafter is not
            # sent after all (Argon on bf1104d)
            if _purpose == "petition" and _petition_letter_void(conn, pid, letter):
                continue
            done_ = pe.finish_draft(conn, letter, parts, now_min)
            if _purpose == "petition":
                # finish_draft drops the draft: keep the mark the road check reads
                done_["petition_letter"] = True
                pe.save_letter(conn, done_)
            if _purpose in ("officer_digest", "petition", "regent_digest", "reeve_choice", "town_rite"):
                # written in the evening, and he may have ridden on since the
                # mint: address it to where he stands now (db/bearer.py)
                from db import bearer
                bearer.route_to_lord(conn, done_, pid)
            print(f"[word] letter {lid} is written")
            continue
        letter["body"] = str(parts["body"])[:pe.NPC_BODY_MAX]
        g = letter_form.clean_gist(parts.get("gist"))
        if g:
            letter["gist"] = g
        letter_form.apply_parts(letter, parts.get("greeting") or "", parts.get("closing") or "")
        pe.save_letter(conn, letter)
        print(f"[word] plot letter {lid} is written")
    if scan:
        # OPEN_ITEMS L1801: a petition letter already written and on the
        # road is void too when its petition lapses - it never arrives. No
        # model is needed for it (the post checks again at delivery: pe._petition_void).
        for letter in pe.all_letters(conn):
            if letter.get("state") not in pe.TERMINAL_STATES + pe._UNREAD_STATES \
                    and letter.get("petition_letter"):
                _petition_letter_void(conn, pid, letter)
    if scan and _voice() is not None:
        for letter in pe.all_letters(conn):
            lid = letter["id"]
            # a petition letter (marked from its mint) still comes here to be
            # written while unwritten; a written one is skipped just below and
            # the void scan above has already voided a lapsed one
            if letter.get("state") not in ("queued", "drafting") \
                    or not pe.unwritten(conn, letter):
                continue
            with _LOCK:
                if lid in _plot_drafting or _plot_retry.get(lid, 0) > now_min:
                    continue
            sender = letter.get("sender_cid") or ""
            draft = letter.get("draft") or {}
            if str(draft.get("purpose") or "") == "petition" and _petition_letter_void(conn, pid, letter):
                continue
            if draft:
                # an officer writes his digest in the EVENING: not handed to the
                # drafter before its write_after (db/bearer.py)
                if int(draft.get("write_after") or 0) > int(now_min):
                    continue
                # a soul-voiced letter: the facts are the mint's own (data
                # for the drafter, never shown as written), the voice is the
                # model's; the reader may be any soul, not only the lord
                facts = [str(f) for f in (draft.get("facts") or [])]
                payload = _draft_payload(conn, pid, letter)
            else:
                facts = [render(conn, f) for f in _plot_letter_facts(conn, letter)]
                fp = letter.get("from_place")
                origin = (place_of(conn, fp, keep_hamlet=True) or fp) if fp else _origin_place_of(conn, sender)
                payload = _letter_payload(conn, sender, pid, facts, origin, exclude=(lid,))
            if not facts and not draft:
                continue
            with _LOCK:
                _plot_drafting.add(lid)
                _plot_to_draft.append((lid, payload))
    with _LOCK:
        nxt = _plot_to_draft[0] if _plot_to_draft else None
    if nxt is None:
        return
    # the payload is built from a FRESH load of the letter: facts a digest took
    # while it waited for the slot are in it
    cur = pe.load_letter(conn, nxt[0])
    if cur is None or cur.get("body") or int(
            (cur.get("draft") or {}).get("write_after") or 0) > int(now_min):
        with _LOCK:
            _plot_to_draft.pop(0)
            _plot_drafting.discard(nxt[0])
        return
    if cur.get("draft"):
        fresh_ = _draft_payload(conn, pid, cur)
        if fresh_ is not None:
            nxt = (nxt[0], fresh_)
    client = _voice()
    if client is None:
        with _LOCK:
            _plot_to_draft.pop(0)
            _plot_drafting.discard(nxt[0])
        return
    import tick_engine

    def _job(_evs, _lid=nxt[0], _p=nxt[1]):
        parts = None
        try:
            parts = _draft_letter(client, _p)
        finally:
            with _LOCK:
                _plot_drafted.append((_lid, parts))
    if tick_engine.queue_background(_job):
        with _LOCK:
            if _plot_to_draft and _plot_to_draft[0][0] == nxt[0]:
                _plot_to_draft.pop(0)
        print(f"[word] {nxt[1]['sender']['name']} sits down to write a plot letter to the lord")


def on_letter_read(conn, letter, pid, now_min):
    """The lord has read a news letter: its events are known to him now."""
    ids = (letter or {}).get("word_events") or []
    if not ids or (letter or {}).get("recipient_cid") != pid:
        return 0
    n = 0
    for ev_id in ids:
        det = _load(conn, ev_id)
        w = (det.get("word")
             if det is not None and isinstance(det.get("word"), dict)
             else None)
        if not (w and w.get("deed_id")):
            try:
                from db import drama_engine as de
                if de.mark_event_seen(conn, pid, ev_id, now_min,
                                      letter.get("sender_cid") or "letter"):
                    n += 1
            except Exception as exc:
                print(f"[word] mark seen on reading failed for {ev_id}: {exc}")
        if w is not None:
            if _learn_reported_deed(conn, pid, w, now_min, via="letter",
                                    source=letter.get("sender_cid") or ""):
                n += 1
            det["text"] = " ".join(render(conn, f, viewer=pid)
                                   for f in (w.get("facts") or []))
            w["state"] = "delivered"
            w["by"] = "letter"
            _save(conn, ev_id, det)
            _inquire_taught(conn, pid, ev_id, w, now_min)
            if w.get("kind") == "council_held":
                _council_heard(conn)
            elif w.get("kind") == "birth":
                _birth_word_heard(conn, w)
    return n


# ---------------------------------------------------------------------------
# Dev view
# ---------------------------------------------------------------------------

def debug_state(conn):
    pid = _player(conn)
    out = []
    try:
        for ev_id, detail in _rows(
                conn, "MATCH (e:EventNode) WHERE e.detail CONTAINS "
                      "'\"word\": {' RETURN e.id, e.detail ORDER BY e.id"):
            try:
                det = json.loads(detail) or {}
            except (TypeError, ValueError):
                continue
            w = det.get("word") or {}
            out.append({"ev_id": ev_id, "kind": w.get("kind"),
                        "scope": w.get("scope"), "state": w.get("state"),
                        "facts": [render(conn, f) for f in w.get("facts") or []],
                        "subjects": w.get("subjects"),
                        "origin": w.get("origin"),
                        "sender": w.get("sender"), "bearer": w.get("bearer"),
                        "carrier": w.get("carrier"),
                        "letter_id": w.get("letter_id"),
                        "news_at": det.get("news_at"),
                        "known": bool(pid and _lord_knows(conn, pid, ev_id))})
    except Exception as exc:
        out.append({"error": str(exc)})
    with _LOCK:
        drafting = sorted(_drafting)
    return {"items": out, "carrying": carrying_state(), "drafting": drafting}
