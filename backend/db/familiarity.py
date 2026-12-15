"""
Familiarity — how well you KNOW someone, as against how they FEEL about you.

The dossier used to conflate the two: inner circle meant "kin, or your council,
or they like you a great deal" (opinion > 80 and trust > 60). Knowledge was
therefore gated on their affection, and three things went wrong:

  - A charming stranger who flattered his way to opinion 81 was handed your
    lord's exact age, birthday, coin and family tree. He did not KNOW him; he
    merely LIKED him.
  - A taciturn steward of twenty years at trust 58 stayed "an acquaintance".
  - Worst: when a friend's trust slid 61 -> 59, the player FORGOT their
    birthday. Knowledge was stored in a variable that could go down.

So the two are split, and the split is the whole point of this module:

  FAMILIARITY (here)   monotonic, earned, NEVER falls. You can know a rival
                       intimately — you know exactly where to put the knife.
  REGARD (the edges)   volatile. It moves every conversation, and it drives
                       the BONDS (friend/rival/lover), which are what die.

    tier 0  stranger      not HAS_MET
    tier 1  acquaintance  HAS_MET (implies 'trade' and 'home' for NPC viewers)
    tier 2  inner circle  kin; plus for NPC viewers their sworn council,
                          bonds (IS_FRIEND, IS_LOVER, storied IS_RIVAL) and
                          the attendant<->master tie (serves_cid)       (GIVEN)
                       or FACTS_FOR_INNER known facts (including implied
                          keys for NPC viewers) AND MINUTES_FOR_INNER
                          game-minutes talked                           (EARNED)
                          (the lord's day-0 starting council and starting
                          bonds earn this via seed_player_circle, while
                          newly hired councillors start at acquaintance)

Both earned inputs only ever RISE, so the tier cannot fall. That is not an
accident — it is the reason no hysteresis is needed anywhere. Warmth alone
(opinion / trust) never grants familiarity: NPCs reach tier 2 by station, bond,
or the years and facts of a shared roof (seed_npc_circles), never by affection.

For the PLAYER viewer, knowledge stays strictly edge-backed (implied_keys is
empty; seed_player_circle writes the edges his dossier reads). For an NPC
viewer, implied_keys supplies what station or meeting implies without mass-
seeding edges: kin -> PLAIN_KEYS + CLOSE_KIN_KEYS; sworn / bond -> PLAIN_KEYS;
acquaintance (HAS_MET) -> ('trade', 'home'); stranger -> nothing ('name' is
never implied — it lives in KNOWS_NAME).

A FACT EDGE STORES A KEY, NEVER A VALUE.
The graph already holds the truth (dob, FOLLOWS_RELIGION, values, the soul
sheet, the secret). A fact says only "this viewer may now read that field".
That is what makes the referee unable to lie: the worst a hallucinating model
can do is claim a key with nothing behind it, and provable() rejects it. The
guard is structural, not a plea in a prompt.

ONE SOURCE OF TRUTH FOR THE NAME. `name` is NEVER written to KNOWS_FACT — it
lives in KNOWS_NAME (db/name_knowledge.py) and learned_facts() reports it as a
virtual key. Two tables both claiming to know whether you know a name is
exactly the class of bug this module exists to kill.
"""
import os
import sys
import zlib

if __package__ in (None, ""):  # script mode (probes run this file directly)
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import name_knowledge as _nk
from db import secret_store as _secrets
from db import soul as _soul

# --- The rule ---------------------------------------------------------------

FACTS_FOR_INNER = 5      # how many facts make a confidant
MINUTES_FOR_INNER = 180  # ...and three in-game hours of actual talk beside them.
#                          The floor exists so that ONE unusually revealing
#                          conversation cannot vault a stranger into the lord's
#                          confidence — and so a model that over-reports facts
#                          still cannot promote anyone on its own.

# --- The fact vocabulary ----------------------------------------------------
# Everything a dossier can ever reveal about a soul. The referee may reveal any
# of these and no others; each names the graph field that VALIDATES it (see
# provable) and the dossier row it unlocks.
FACTS = (
    "name",          # -> KNOWS_NAME (never stored here)
    "age", "birthday",   # dob
    "faith",         # FOLLOWS_RELIGION
    "trade",         # roles / HOLDS_TITLE
    "home",          # where they live
    "kin",           # their family
    "trait",         # visible_traits
    "hidden_trait",  # hidden_traits  — no path to the player existed before now
    "goal",          # goals
    "like", "dislike",   # the soul sheet's small things
    "value",         # what they ADMIRE (not what they are)
    "never_would",   # the line they will not cross
    "wound",         # the old hurt
    "secret",        # the prize. Seen by the referee, whispered between NPCs,
                     # and until now UNREACHABLE by the player at any price.
)

# Facts a soul is born knowing about their kin and their sworn men. These are
# exactly what the old tier-2 dossier already showed, so seeding them is not a
# revelation — it is the absence of a regression.
# A skill SEEN at work is learned as `skill_<name>` (db/skills.py). These keys are
# deliberately NOT in FACTS: they are not dossier rows and must never count toward
# the confidant tier (fact_count) or show in the ledger.
SKILL_FACTS = ("skill_diplomacy", "skill_martial", "skill_stewardship",
               "skill_intrigue", "skill_learning")
PLAIN_KEYS = ("name", "age", "birthday", "faith", "trade", "home", "kin", "trait")
# You grew up with her. You know she cannot abide eels.
CLOSE_KIN_KEYS = ("like", "dislike")
# NEVER given by station, by birth, or by promotion. Only ever disclosed.
# (You have known your mother all your life and never once asked her what she
# regrets.)
EARNED_ONLY = ("value", "goal", "never_would", "hidden_trait", "wound", "secret")

# What a tier IMPLIES an NPC viewer knows with no KNOWS_FACT edge ('name' is
# never implied — it lives in KNOWS_NAME). The player's knowledge stays
# edge-backed (implied_keys returns set() for him).
_IMPLIED_KIN = frozenset(k for k in PLAIN_KEYS + CLOSE_KIN_KEYS if k != "name")
_IMPLIED_GIVEN = frozenset(k for k in PLAIN_KEYS if k != "name")
_IMPLIED_MET = frozenset(("trade", "home"))
_IMPLIED_NONE = frozenset()

# A CLAIM is not knowledge. `stated_facts` (main.py) records what a speaker
# ASSERTED about someone's purse or bearing — lies included. Those ride the same
# table with via='claimed', are filtered out of learned_facts(), never count
# toward the tier, and never unlock a field. They only ever render as "Godwin
# told you she is fifty-six."
CLAIMED = "claimed"
CLAIM_KEYS = ("age", "gold", "military_strength", "stress")

# Facts whose graph field is a LIST. Learning the key used to unlock the whole
# list — one goal confided over supper revealed all three on the dossier. For
# these, the disclosure QUOTE rides the fact edge (claim, newline-joined as
# more are confided) and disclosed_subset() shows only the items those words
# actually carry.
MULTI_ITEM_KEYS = ("goal", "value", "like", "dislike", "hidden_trait")


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# --- Schema -----------------------------------------------------------------

def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_familiarity"):
        return
    from db import schema as _schema
    _schema.ensure_migrations(conn)
    conn.__dict__["_sov_ddl_familiarity"] = True


# --- Writing facts ----------------------------------------------------------

def ensure_fact(conn, viewer, subject, key, via="said", minute=0,
                source_id="", claim=""):
    """The ONE door for a learned fact (see _ensure_fact_core). For a hidden
    trait learned in play, each NEWLY disclosed trait is also an esteem moment
    (esteem-flags B3): the disclosed set is diffed across the write and
    virtues.judge runs once per new trait, never on the return value (an
    appended second quote returns False yet teaches a new trait). Never raises
    for the esteem step."""
    if key != "hidden_trait" or via in ("known", CLAIMED):
        return _ensure_fact_core(conn, viewer, subject, key, via, minute,
                                 source_id, claim)
    hid, before = None, set()
    try:
        row = _one(conn,
                   "MATCH (v:Character {id: $v}), (s:Character {id: $s}) "
                   "RETURN v.roles, s.hidden_traits", {"v": viewer, "s": subject})
        if row and "Player" not in (row[0] or []) and row[1]:
            hid = list(row[1])
            before = set(disclosed_items(conn, viewer, subject, "hidden_trait",
                                         hid, strict=True))
    except Exception:
        hid = None
    got = _ensure_fact_core(conn, viewer, subject, key, via, minute,
                            source_id, claim)
    if hid:
        try:
            from db import virtues
            after = set(disclosed_items(conn, viewer, subject, "hidden_trait",
                                        hid, strict=True))
            for t in sorted(after - before):
                if t == "Against Nature":
                    # JUDGED BY THE VIEWER (user, 2026-11-04): a Sister of the
                    # Moon who learns of it takes no offence; a Catholic does
                    from db import deeds as _deeds_an
                    if _deeds_an.against_nature_exempt_soul(conn, viewer):
                        continue
                if t in virtues.HIDDEN_VIRTUES:
                    shows, betrays = virtues.HIDDEN_VIRTUES[t]
                    virtues.judge(conn, viewer, subject, shows, betrays,
                                  virtues.W_FIRSTHAND, why=f"learned {t}")
        except Exception as exc:
            print(f"[facts] esteem for hidden trait skipped: {exc}")
    return got


def _ensure_fact_core(conn, viewer, subject, key, via="said", minute=0,
                      source_id="", claim=""):
    """Idempotent, monotonic. True only when something new was learned.

    A learned fact is written once and never rewritten — the first telling is
    the one that taught you. A CLAIM (via='claimed') is a separate row that may
    be overwritten, because the last thing you were told is the thing you were
    told.
    """
    if not viewer or not subject or viewer == subject:
        return False
    if (key not in FACTS and key not in SKILL_FACTS
            and not (via == CLAIMED and key in CLAIM_KEYS)):
        return False
    if key in SKILL_FACTS and via == CLAIMED:
        return False   # a skill is SEEN, never merely told
    # The name lives in KNOWS_NAME and nowhere else.
    if key == "name" and via != CLAIMED:
        return _nk.ensure_knows_name(conn, viewer, subject, via, int(minute or 0))
    try:
        if via == CLAIMED:
            got = _one(conn,
                       "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                       "(b:Character {id: $b}) "
                       "WHERE r.key = $k AND r.via = 'claimed' RETURN r.key",
                       {"a": viewer, "b": subject, "k": key})
            if got:
                conn.execute(
                    "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                    "(b:Character {id: $b}) "
                    "WHERE r.key = $k AND r.via = 'claimed' "
                    "SET r.claim = $c, r.source_id = $s, r.learned_minute = $m",
                    {"a": viewer, "b": subject, "k": key, "c": str(claim),
                     "s": source_id or "", "m": int(minute or 0)})
                return False
        else:
            if not provable(conn, subject, key):
                return False  # the graph has nothing behind it: it never happened
            got = _one(conn,
                       "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                       "(b:Character {id: $b}) "
                       "WHERE r.key = $k AND r.via <> 'claimed' RETURN r.claim",
                       {"a": viewer, "b": subject, "k": key})
            if got is not None:
                # A second secret named by a later claim still bridges to ITS
                # deed (the first fact edge is all the flag ever stored).
                if key == "secret" and claim:
                    _bridge_secret(conn, viewer, subject, via, minute, claim)
                # Already learned — but a NEW disclosure of a multi-item fact
                # (a second goal confided a week later) still teaches which
                # ITEM: append its quote so disclosed_subset can reveal it.
                if claim and key in MULTI_ITEM_KEYS:
                    old = str(got[0] or "")
                    if str(claim) not in old:
                        conn.execute(
                            "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                            "(b:Character {id: $b}) "
                            "WHERE r.key = $k AND r.via <> 'claimed' "
                            "SET r.claim = $c",
                            {"a": viewer, "b": subject, "k": key,
                             "c": (old + "\n" + str(claim)).strip()})
                return False
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:KNOWS_FACT {key: $k, via: $v, source_id: $s, "
            "claim: $c, learned_minute: $m}]->(b)",
            {"a": viewer, "b": subject, "k": key, "v": via,
             "s": source_id or "", "c": str(claim), "m": int(minute or 0)})
        if key == "secret":
            _bridge_secret(conn, viewer, subject, via, minute, claim)
        return True
    except Exception as exc:
        print(f"[facts] could not record {key}: {exc}")
        return False


def _bridge_secret(conn, viewer, subject, via, minute, claim=""):
    """KNOWS_FACT{secret} is a flag; the secret itself is a DEED. Learning the
    flag also teaches the viewer the deed it points at (D5 R17): the one the
    claim names, else the subject's oldest - so the dossier lists only the
    secrets the viewer knows (deeds.learn, no witness turn). Never raises."""
    try:
        from db import deeds
        did = deeds.secret_deed_for(conn, subject, claim)
        if did:
            deeds.learn(conn, viewer, did,
                        via if via in ("told", "confessed", "letter",
                                       "evidence", "saw") else "told",
                        int(minute or 0) or None, queue=False)
    except Exception as exc:
        print(f"[facts] secret deed not bridged: {exc}")


def learned_facts(conn, viewer, subject):
    """The keys this viewer has actually LEARNED (claims are not knowledge)."""
    if not viewer or not subject or viewer == subject:
        return set(FACTS) if viewer == subject else set()
    out = set()
    try:
        for r in _rows(conn,
                       "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                       "(b:Character {id: $b}) WHERE r.via <> 'claimed' "
                       "RETURN DISTINCT r.key", {"a": viewer, "b": subject}):
            if r[0] in FACTS:
                out.add(r[0])
    except Exception:
        pass  # a world booted before the ledger: no facts, never an exception
    out.discard("name")
    if _nk.knows_name(conn, viewer, subject):
        out.add("name")  # the ONE virtual key — KNOWS_NAME is its only home
    return out


def fact_count(conn, viewer, subject, fam_ids=None, is_player=None):
    """Number of facts `viewer` knows of `subject`.

    For the player, strictly what learned_facts() reports (explicit edges +
    KNOWS_NAME). For an NPC viewer, also counts implied_keys() so a long-
    standing household co-worker can earn tier 2.
    """
    if not viewer or not subject:
        return 0
    if viewer == subject:
        return len(FACTS)
    known = learned_facts(conn, viewer, subject)
    if is_player is None:
        is_player = _is_player(conn, viewer)
    if not is_player:
        known |= implied_keys(conn, viewer, subject, fam_ids=fam_ids,
                              is_player=False)
    return len(known)


def knows_fact(conn, viewer, subject, key, fam_ids=None, is_player=None):
    """Does `viewer` know `key` about `subject` (implied, KNOWS_FACT, or KNOWS_NAME)?"""
    if not viewer or not subject or key not in FACTS:
        return False
    if viewer == subject:
        return True
    if key == "name":
        return bool(_nk.knows_name(conn, viewer, subject))
    if is_player is None:
        is_player = _is_player(conn, viewer)
    if not is_player and key in implied_keys(
            conn, viewer, subject, fam_ids=fam_ids, is_player=False):
        return True
    try:
        return bool(_one(conn,
                         "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                         "(b:Character {id: $b}) "
                         "WHERE r.key = $k AND r.via <> 'claimed' RETURN r.key",
                         {"a": viewer, "b": subject, "k": key}))
    except Exception:
        return False


def claims_of(conn, viewer, subject):
    """What this viewer was TOLD (possibly a lie) — never knowledge."""
    try:
        return [{"key": r[0], "claim": r[1], "source_id": r[2], "minute": r[3]}
                for r in _rows(conn,
                               "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                               "(b:Character {id: $b}) WHERE r.via = 'claimed' "
                               "RETURN r.key, r.claim, r.source_id, "
                               "r.learned_minute", {"a": viewer, "b": subject})]
    except Exception:
        return []


def _content_words(s):
    return {w.strip(".,!?;:'\"—-").lower() for w in str(s or "").split()
            if len(w.strip(".,!?;:'\"—-")) > 2}


def disclosed_items(conn, viewer, subject, key, items, *, strict=False):
    """Which of these items the stored disclosure quotes actually carry.

    The fact edge's claim holds the referee's quote(s) — the few words that
    taught it, newline-joined as more are confided. An item counts as
    disclosed when a quote shares enough content words with it. FAIL-OPEN
    twice over: a legacy edge with no quote, or quotes that match nothing
    (the referee paraphrased too far), show the whole list — the pre-feature
    behavior, never a dossier row that goes silently blank.

    EXCEPT THE VAMPIRE (vampires R11). Fail-open would unfurl it to anyone
    who learned any hidden trait at all, and a vampire's nature is the one
    fact a paraphrase must never give away: it is shown only when a stored
    quote actually names it (crime_actions.bite writes that quote for a
    witness and a willing partner).

    strict=True SHUTS THE FAIL-OPEN ENTIRELY: an item is returned only when a
    stored quote positively carries it. No quote, no match, an unreadable
    ledger, or a key that has no per-item quotes at all, all return [].
    The ledger ROW may fail open — a row that goes blank reads as a bug. A
    TAG may not: a tag says "this trait is known", so one paraphrased quote
    (or one legacy edge) must never unfurl a soul's whole list of hidden
    traits as individually confirmed. The default is unchanged."""
    if strict and not items:
        return []
    if strict and key not in MULTI_ITEM_KEYS:
        return []
    if key not in MULTI_ITEM_KEYS or not items:
        return items
    fail_open = ([] if strict
                 else [it for it in items if str(it) not in _NEVER_FAIL_OPEN])
    try:
        row = _one(conn,
                   "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                   "(b:Character {id: $b}) "
                   "WHERE r.key = $k AND r.via <> 'claimed' RETURN r.claim",
                   {"a": viewer, "b": subject, "k": key})
    except Exception:
        return fail_open
    quotes = [q for q in str((row[0] if row else "") or "").splitlines()
              if q.strip()]
    if not quotes:
        return fail_open
    qsets = [_content_words(q) for q in quotes]
    hits = []
    for it in items:
        iw = _content_words(it)
        need = min(2, max(1, len(iw)))
        if any(len(iw & qs) >= need for qs in qsets):
            hits.append(it)
    return hits or fail_open


# Items disclosed_items never reveals by failing open — only a quote naming
# them does (vampires R11; witches W1C).
_NEVER_FAIL_OPEN = frozenset({"Vampire", "Witch"})


def hidden_trait_knowers(conn, subject, traits):
    """{trait: [ids of the souls that have LEARNED it of `subject`]}.

    Only the fact ledger speaks here (the referee's `learned` verdict and the
    witnessed bite): one key per trait in `traits`, an empty list meaning no
    fact edge names it. Strict by construction — a knower is credited with a
    trait only when disclosed_items(strict=True) finds a stored quote that
    carries THAT trait; a bare fact edge with no quote credits nobody.

    NOT in here: what an NPC "knows" through the crc32 gate
    (gate_knows_hidden). That one is never written to the graph and exists
    only inside a dialogue prompt."""
    out = {str(t): [] for t in (traits or []) if t}
    if not out or not subject:
        return out
    try:
        viewers = [r[0] for r in _rows(conn,
                   "MATCH (n:Character)-[r:KNOWS_FACT]->(p:Character {id: $p}) "
                   "WHERE r.key = 'hidden_trait' AND r.via <> 'claimed' "
                   "RETURN DISTINCT n.id ORDER BY n.id", {"p": subject})]
    except Exception:
        return out
    for v in viewers:
        if v == subject:
            continue
        for t in disclosed_items(conn, v, subject, "hidden_trait",
                                 list(out), strict=True):
            out[t].append(v)
    return out


# --- What a soul knows of another's hidden self WITHOUT a fact edge ---------
# The dialogue prompt (main.py, the tier-2 block of the per-speaker facts
# builder) gives a soul "Secret Traits You Know" by a deterministic gate over
# (speaker, other, trait). Nothing is written to the graph; the answer is a
# pure function of the three ids and one flag, so it lives here as ONE helper.

# Disorders never leak through the gate: they are not a secret a soul keeps.
DISORDERS = frozenset({
    "ADHD", "Autistic", "Sociopath", "Psychopath", "Narcissist", "Bipolar",
    "Borderline", "Obsessive-Compulsive", "Schizoid", "Paranoid Personality"})


def gate_knows_hidden(speaker_id, other_id, trait, intimate):
    """Does `speaker` read `other`'s hidden `trait` in their prompt?

    `intimate`: spouse, parent, child, sibling, extended kin, a friend or a
    lover (by the speaker's edges). A friend or a lover counts as kin here.
    What a soul knows of another's hidden self follows intimacy, not blood:
    the one person you tell things to, and the one you share a bed with,
    learn what a cousin does.
    20/5 since 2026-09-17 (was 40/25): at 40 nearly half the player's kin
    knew the secret from birth, which is no secret."""
    # Disorders never leak through the gate, and neither do Vampire or Witch
    # (_NEVER_FAIL_OPEN): these natures are learned only by witnessed deeds,
    # confession, or explicit disclosure, never a Day-1 static hash.
    if trait in DISORDERS or trait in _NEVER_FAIL_OPEN:
        return False
    threshold = 20 if intimate else 5
    # crc32, not hash(): Python's hash() is salted per process — who knows
    # your secret must not change every server restart.
    return zlib.crc32(f"{speaker_id}{other_id}{trait}".encode()) % 100 < threshold


def gate_hidden_knowers(subject, traits, candidates):
    """{trait: [candidate ids the prompt gate lets read it]} — an APPROXIMATION.

    `candidates` is an iterable of (id, intimate) pairs: each candidate is asked
    gate_knows_hidden(candidate, subject, trait, intimate), the exact call the
    dialogue prompt makes with the candidate as speaker and `subject` as other.
    The caller chooses WHO is asked, and that is where this falls short of the
    prompt: the prompt asks only souls at familiarity tier 2 toward the subject
    who are in the room or named in the talk, and the caller (the You page)
    asks only the kin it can name cheaply. Souls who reach tier 2 by earned
    facts and hours, or by warmth, are not asked here."""
    out = {str(t): [] for t in (traits or []) if t}
    for cid, intimate in candidates:
        if not cid or cid == subject:
            continue
        for t in out:
            if gate_knows_hidden(cid, subject, t, bool(intimate)):
                out[t].append(cid)
    return out


def fact_rows(conn, viewer, subject):
    """Learned facts with their provenance, for the dossier's ledger section."""
    rows = []
    try:
        for r in _rows(conn,
                       "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                       "(b:Character {id: $b}) WHERE r.via <> 'claimed' "
                       "RETURN r.key, r.via, r.learned_minute",
                       {"a": viewer, "b": subject}):
            if r[0] in FACTS and r[0] != "name":
                rows.append({"key": r[0], "via": r[1], "learned": r[2]})
    except Exception:
        pass
    if _nk.knows_name(conn, viewer, subject):
        rows.insert(0, {"key": "name", "via": "spoken", "learned": 0})
    return rows


# --- Validation: the referee proposes, the GRAPH disposes --------------------

def provable(conn, subject, key):
    """Is there anything behind this fact? A soul with no secret cannot have
    confessed one, whatever the model believes it saw."""
    if key in SKILL_FACTS:
        return True   # a skill is always there to be seen
    if key not in FACTS:
        return False
    try:
        row = _one(conn,
                   "MATCH (c:Character {id: $id}) RETURN c.dob,c.roles, "
                   "c.visible_traits, c.hidden_traits, c.goals, c.values, "
                   "coalesce(c.soul, ''), c.name", {"id": subject})
        if not row:
            return False
        dob, roles, vis, hid, goals, values, soul_raw, name = row
        sheet = _soul.load_soul(soul_raw)

        if key == "name":
            return bool(name) and not (len(name) == 36 and name.count("-") == 4)
        if key in ("age", "birthday"):
            return dob is not None
        if key == "faith":
            return bool(_one(conn,
                             "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->"
                             "(r:ReligionNode) RETURN r.name", {"id": subject}))
        if key == "trade":
            return bool(roles) or bool(_one(
                conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                      "RETURN t.name", {"id": subject}))
        if key == "home":
            return bool(_one(conn,
                             "MATCH (c:Character {id: $id})-[:LOCATED_IN|SLEEPS_AT]->"
                             "(l:LocationNode) RETURN l.id", {"id": subject}))
        if key == "kin":
            return bool(_one(conn,
                             "MATCH (c:Character {id: $id})-"
                             "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(k:Character) "
                             "RETURN k.id", {"id": subject}))
        if key == "trait":
            return bool(vis)
        if key == "hidden_trait":
            return bool(hid)
        if key == "goal":
            return bool(goals)
        if key == "value":
            return bool(values)
        if key == "secret":
            # Truthiness only: a soul with ANY secret can have confessed one.
            # (Deeds: db/deeds.py, through secret_store's one door.)
            return bool(_secrets.texts(_secrets.read(conn, subject)))
        if key in ("like", "dislike"):
            return bool(sheet.get(key + "s"))
        if key in ("wound", "never_would"):
            return bool(str(sheet.get(key) or "").strip())
    except Exception as exc:
        print(f"[facts] provable({key}) failed: {exc}")
    return False


# --- Time spent together ----------------------------------------------------
# ONE canonical id-sorted edge per pair, read undirected. Time together is
# symmetric by nature: two directed edges would be two writes and a desync
# waiting to happen. It is never deleted, so Kuzu's inability to DELETE an
# undirected rel never bites us.

def _pair(a, b):
    return (a, b) if a <= b else (b, a)


def minutes_together(conn, a, b):
    if not a or not b or a == b:
        return 0
    try:
        row = _one(conn,
                   "MATCH (x:Character {id: $a})-[r:SPOKE_WITH]-"
                   "(y:Character {id: $b}) RETURN r.minutes LIMIT 1",
                   {"a": a, "b": b})
        return int(row[0] or 0) if row else 0
    except Exception:
        return 0


def note_talk(conn, a, b, minutes, exchanges=1, now_min=0):
    """Accumulate a conversation onto the pair's ledger. Called SYNCHRONOUSLY at
    a parley's close: time spent is not a verdict — it happened whether or not a
    model was reachable to judge it."""
    if not a or not b or a == b or minutes <= 0:
        return
    lo, hi = _pair(a, b)
    try:
        got = _one(conn,
                   "MATCH (x:Character {id: $a})-[r:SPOKE_WITH]-"
                   "(y:Character {id: $b}) RETURN r.minutes LIMIT 1",
                   {"a": lo, "b": hi})
        if got:
            conn.execute(
                "MATCH (x:Character {id: $a})-[r:SPOKE_WITH]->(y:Character {id: $b}) "
                "SET r.minutes = r.minutes + $m, r.exchanges = r.exchanges + $e, "
                "r.last_min = $now",
                {"a": lo, "b": hi, "m": int(minutes), "e": int(exchanges),
                 "now": int(now_min)})
        else:
            conn.execute(
                "MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                "CREATE (x)-[:SPOKE_WITH {minutes: $m, exchanges: $e, "
                "first_min: $now, last_min: $now}]->(y)",
                {"a": lo, "b": hi, "m": int(minutes), "e": int(exchanges),
                 "now": int(now_min)})
    except Exception as exc:
        print(f"[facts] could not note the hour spent: {exc}")


def note_conversation(conn, ids, minutes, exchanges=1, now_min=0):
    """Every pair who actually SPOKE in this conversation shares the hours."""
    ids = [i for i in dict.fromkeys(ids) if i]
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            note_talk(conn, a, b, minutes, exchanges, now_min)


# --- Regard, RAW ------------------------------------------------------------
# NEVER through player_api._relations(): that folds RUMOR DRIFT into the score,
# so a tier or a bond computed from it would form and dissolve as gossip washed
# through the hall. Thresholds read the stored number.

_EDGES = {"opinion": "OPINION_OF", "trust": "TRUST_OF", "fear": "FEAR_OF",
          "attraction": "ATTRACTION_TO", "esteem": "ESTEEM_OF"}


def regard(conn, observer, target):
    """observer's stored feelings toward target."""
    out = {k: 0 for k in _EDGES}
    for key, table in _EDGES.items():
        try:
            row = _one(conn,
                       f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                       f"(b:Character {{id: $b}}) RETURN r.score LIMIT 1",
                       {"a": observer, "b": target})
            if row and row[0] is not None:
                out[key] = int(row[0])
        except Exception:
            pass
    return out


def _bond(conn, a, b, table):
    try:
        return bool(_one(conn,
                         f"MATCH (x:Character {{id: $a}})-[r:{table}]-"
                         f"(y:Character {{id: $b}}) RETURN r LIMIT 1",
                         {"a": a, "b": b}))
    except Exception:
        return False


# --- The tier ---------------------------------------------------------------

def _is_kin(conn, a, b, fam_ids=None):
    if fam_ids is not None:
        return b in fam_ids
    # No BETROTHED_TO (Realm Statecraft 3.1, Argon F1): a promise makes no one
    # family until the wedding - not here, not in tiers_for below.
    if _one(conn,
            "MATCH (x:Character {id: $a})-"
            "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|CONCUBINE_OF]-"
            "(y:Character {id: $b}) RETURN y.id", {"a": a, "b": b}):
        return True
    return bool(_one(conn,
                     "MATCH (x:Character {id: $a})<-[:IS_PARENT_OF]-"
                     "(:Character)-[:IS_PARENT_OF]->(y:Character {id: $b}) "
                     "RETURN y.id", {"a": a, "b": b}))  # siblings


def _sworn_to(conn, viewer, subject):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.council_of, '')",
               {"id": subject})
    return bool(row and row[0] and row[0] == viewer)


def _serves_tie(conn, viewer, subject):
    """Attendant <-> master tie (serves_cid, both directions)."""
    row = _one(conn,
               "MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
               "RETURN coalesce(x.serves_cid, ''), coalesce(y.serves_cid, '')",
               {"a": viewer, "b": subject})
    return bool(row and (row[0] == subject or row[1] == viewer))


def _has_edge_history(conn, viewer, subject):
    try:
        return bool(_one(
            conn,
            "MATCH (p:Character {id: $p})-[:HAS_MEMORY]->"
            "(m:MemoryNode)-[:ABOUT_CHARACTER]->(c:Character {id: $c}) "
            "WHERE m.memory_type = 'edge_history' RETURN m.id",
            {"p": viewer, "c": subject}))
    except Exception:
        return False


def _npc_given_bond(conn, viewer, subject):
    """Bonds that make an NPC viewer's inner circle by GIVEN (mirroring
    seed_player_circle's bond pick plus the attendant<->master tie)."""
    if _serves_tie(conn, viewer, subject):
        return True
    if (_bond(conn, viewer, subject, "IS_FRIEND")
            or _bond(conn, viewer, subject, "IS_LOVER")):
        return True
    if (_bond(conn, viewer, subject, "IS_RIVAL")
            and _has_edge_history(conn, viewer, subject)):
        return True
    return False


def has_met(conn, a, b):
    try:
        return bool(_one(conn,
                         "MATCH (x:Character {id: $a})-[r:HAS_MET]-(y:Character {id: $b}) "
                         "RETURN r", {"a": a, "b": b}))
    except Exception:
        return False


def given(conn, viewer, subject, fam_ids=None, is_player=None):
    """Inner circle by STATION or BOND.

    For the player: blood/marriage kin only (his day-0 starting council and
    starting bonds are seeded onto the fact ledger by seed_player_circle so his
    dossier stays edge-backed, while a stranger hired onto the council in play
    starts at Acquaintance rather than instant Inner Circle — bug 20261120-124102).
    For an NPC viewer: also his sworn council, IS_FRIEND, IS_LOVER, a rival bond
    (IS_RIVAL) that carries an 'edge_history' memory, and the attendant<->master
    tie (serves_cid, both directions).
    """
    if not viewer or not subject:
        return False
    if _is_kin(conn, viewer, subject, fam_ids):
        return True
    if is_player is None:
        is_player = _is_player(conn, viewer)
    if is_player:
        return False
    if _sworn_to(conn, viewer, subject):
        return True
    return _npc_given_bond(conn, viewer, subject)


def implied_keys(conn, viewer=None, subject=None, fam_ids=None, is_player=None):
    """What a tier IMPLIES an NPC viewer knows, with NO KNOWS_FACT edge.

    - inner circle by KIN -> PLAIN_KEYS + CLOSE_KIN_KEYS (minus 'name')
    - inner circle by sworn / bond -> PLAIN_KEYS (minus 'name')
    - acquaintance (HAS_MET) -> ('trade', 'home')
    - stranger -> nothing
    'name' is never implied (it lives in KNOWS_NAME). For the PLAYER viewer it
    returns the empty set — his knowledge stays edge-backed.

    May also be called directly as implied_keys(tier, given_kind=None, is_player=False).
    """
    if isinstance(conn, int):
        t = conn
        kind = viewer
        is_pl = bool(subject) if is_player is None else bool(is_player)
        if is_pl or t <= 0:
            return set()
        if t == 1:
            return set(_IMPLIED_MET)
        if kind in ("kin", "close_kin", True):
            return set(_IMPLIED_KIN)
        if kind in ("earned", "met", False):
            return set(_IMPLIED_MET)
        return set(_IMPLIED_GIVEN)

    if not viewer or not subject or viewer == subject:
        return set()
    if is_player is None:
        is_player = _is_player(conn, viewer)
    if is_player:
        return set()
    if _is_kin(conn, viewer, subject, fam_ids):
        return set(_IMPLIED_KIN)
    if _sworn_to(conn, viewer, subject) or _npc_given_bond(conn, viewer, subject):
        return set(_IMPLIED_GIVEN)
    if has_met(conn, viewer, subject):
        return set(_IMPLIED_MET)
    return set()


def tier(conn, viewer, subject, fam_ids=None, is_player=None):
    """0 stranger / 1 acquaintance / 2 inner circle. THE one rule — the dossier,
    /api/room, every NPC's prompt and the idle league all ask this function.

    Both player and NPC viewers reach tier 2 only by GIVEN (kin; plus sworn
    council, IS_FRIEND, IS_LOVER, storied IS_RIVAL and serves_cid for NPC
    viewers) or EARNED (FACTS_FOR_INNER known facts, counting implied_keys for
    NPC viewers, and MINUTES_FOR_INNER minutes talked), and tier 1 by HAS_MET.
    Warmth alone (opinion / trust) never grants familiarity.
    """
    if not viewer or not subject:
        return 0
    if viewer == subject:
        return 2
    if is_player is None:
        is_player = _is_player(conn, viewer)
    if given(conn, viewer, subject, fam_ids, is_player=is_player):
        return 2
    # The EARNED branch sits ABOVE the met gate on purpose. A man who is sworn
    # to you is your inner circle whether or not he has ever been in the same
    # room (the old "unmet marshal" case) — and his ledger is seeded when he
    # takes the oath. Were the met gate first, DISMISSING him would drop him
    # from confidant to STRANGER in a single tick, and the ledger he earned
    # would be unreachable. Five facts and three hours ARE having met someone.
    if (fact_count(conn, viewer, subject, fam_ids=fam_ids, is_player=is_player) >= FACTS_FOR_INNER
            and minutes_together(conn, viewer, subject) >= MINUTES_FOR_INNER):
        return 2
    if not has_met(conn, viewer, subject):
        return 0
    return 1


def _is_player(conn, cid):
    return bool(_one(conn, "MATCH (c:Character {id: $id}) WHERE 'Player' IN c.roles "
                           "RETURN c.id", {"id": cid}))


def _viewer_sets(conn, viewer, fam_ids=None, is_player=None):
    """Batched kin, sworn/bond, met, and explicit fact sets for `viewer`."""
    if is_player is None:
        is_player = _is_player(conn, viewer)

    kin = {r[0] for r in _rows(conn,
        "MATCH (v:Character {id: $v})-"
        "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|CONCUBINE_OF]-"
        "(c:Character) RETURN DISTINCT c.id", {"v": viewer})}
    if fam_ids:
        kin |= set(fam_ids)
    kin |= {r[0] for r in _rows(conn,
        "MATCH (v:Character {id: $v})<-[:IS_PARENT_OF]-(:Character)"
        "-[:IS_PARENT_OF]->(c:Character) WHERE c.id <> $v "
        "RETURN DISTINCT c.id", {"v": viewer})}
    kin.discard(viewer)

    sworn_or_bond = set()
    if not is_player:
        sworn_or_bond |= {r[0] for r in _rows(conn,
            "MATCH (c:Character) WHERE c.council_of = $v RETURN c.id", {"v": viewer})}
        sworn_or_bond |= {r[0] for r in _rows(conn,
            "MATCH (c:Character) WHERE c.serves_cid = $v RETURN c.id", {"v": viewer})}
        v_serves = _one(conn,
                        "MATCH (v:Character {id: $v}) RETURN coalesce(v.serves_cid, '')",
                        {"v": viewer})
        if v_serves and v_serves[0]:
            sworn_or_bond.add(v_serves[0])
        bonds = {r[0] for r in _rows(conn,
            "MATCH (p:Character {id: $p})-[:IS_LOVER|IS_FRIEND]-(c:Character) "
            "RETURN DISTINCT c.id", {"p": viewer})}
        rivals = {r[0] for r in _rows(conn,
            "MATCH (p:Character {id: $p})-[:IS_RIVAL]-(c:Character) "
            "RETURN DISTINCT c.id", {"p": viewer})}
        if rivals:
            storied = {r[0] for r in _rows(conn,
                "MATCH (p:Character {id: $p})-[:HAS_MEMORY]->"
                "(m:MemoryNode)-[:ABOUT_CHARACTER]->(c:Character) "
                "WHERE m.memory_type = 'edge_history' "
                "RETURN DISTINCT c.id", {"p": viewer})}
            bonds |= rivals & storied
        sworn_or_bond |= bonds
    sworn_or_bond.discard(viewer)

    met = {r[0] for r in _rows(conn,
        "MATCH (v:Character {id: $v})-[:HAS_MET]-(c:Character) "
        "RETURN DISTINCT c.id", {"v": viewer})}

    facts = {}
    for r in _rows(conn,
                   "MATCH (v:Character {id: $v})-[r:KNOWS_FACT]->(c:Character) "
                   "WHERE r.via <> 'claimed' RETURN c.id, r.key", {"v": viewer}):
        if r[1] in FACTS and r[1] != "name":
            facts.setdefault(r[0], set()).add(r[1])
    named = _nk.named_set(conn, viewer)
    if named:
        for cid in named:
            facts.setdefault(cid, set()).add("name")
    return is_player, kin, sworn_or_bond, met, facts, named


def known_keys_for(conn, viewer, cids, fam_ids=None):
    """Batched known fact keys for `viewer` toward each cid in `cids`.

    For an NPC viewer: implied ∪ explicit KNOWS_FACT keys ∪ {'name' if KNOWS_NAME}.
    For the player: explicit KNOWS_FACT keys ∪ {'name' if KNOWS_NAME} — identical
    to learned_facts(conn, viewer, cid) per cid.
    """
    if not viewer or not cids:
        return {}
    uniq = [c for c in dict.fromkeys(cids) if c]
    if not uniq:
        return {}
    is_player, kin, sworn_or_bond, met, facts, named = _viewer_sets(
        conn, viewer, fam_ids=fam_ids)
    out = {}
    for cid in uniq:
        if cid == viewer:
            out[cid] = set(FACTS)
            continue
        kset = set(facts.get(cid, ()))
        if named is None:
            kset.add("name")
        if not is_player:
            if cid in kin:
                kset |= _IMPLIED_KIN
            elif cid in sworn_or_bond:
                kset |= _IMPLIED_GIVEN
            elif cid in met:
                kset |= _IMPLIED_MET
        out[cid] = kset
    return out


def tiers_for(conn, viewer, cids, fam_ids=None):
    """Batched. Same rule as tier(); same answer; one pass.

    The NPC prompt builder asks this for EVERY soul in the room on EVERY turn —
    the hottest loop in the game. A per-pair tier() here would be six queries a
    row, and the /api/room fog memory's warning about per-turn cost is written in
    blood. Both player and NPC viewers reach tier 2 by GIVEN (kin; plus sworn
    council, IS_FRIEND, IS_LOVER, storied IS_RIVAL and serves_cid for NPC
    viewers) or EARNED (FACTS_FOR_INNER known facts, including implied_keys for
    NPC viewers, and MINUTES_FOR_INNER minutes talked), and tier 1 by HAS_MET.

    fam_ids: a caller-known kin set unioned into the kin gate — tier() gets
    this from player_api's family map, which includes WIDOW_OF (the late
    spouse stays family).
    """
    cids = [c for c in dict.fromkeys(cids) if c and c != viewer]
    if not cids:
        return {}
    is_player, kin, sworn_or_bond, met, facts, _named = _viewer_sets(
        conn, viewer, fam_ids=fam_ids)
    given_ids = kin | sworn_or_bond

    mins = {}
    for r in _rows(conn,
                   "MATCH (v:Character {id: $v})-[r:SPOKE_WITH]-(c:Character) "
                   "RETURN c.id, r.minutes", {"v": viewer}):
        mins[r[0]] = max(mins.get(r[0], 0), int(r[1] or 0))

    out = {}
    for cid in cids:
        if cid in given_ids:
            out[cid] = 2
        else:
            kset = set(facts.get(cid, ()))
            if not is_player and cid in met:
                kset |= _IMPLIED_MET
            if len(kset) >= FACTS_FOR_INNER and mins.get(cid, 0) >= MINUTES_FOR_INNER:
                out[cid] = 2   # earned — and ABOVE the met gate, as in tier()
            elif cid not in met:
                out[cid] = 0
            else:
                out[cid] = 1
    return out


# --- Access: knowledge is not the same as being let in ----------------------

ACCESS_TRUST = 50


def access(conn, viewer, subject, fam_ids=None):
    """May the viewer see into this soul's coffers, strongbox and true figures?

    KNOWLEDGE is kept forever; ACCESS is lent, and can be withdrawn. You may
    know your enemy's birthday, his faith and the wound he carries — he will
    still not show you his purse. A rival slams the strongbox shut whatever you
    know of him.
    """
    if not viewer or not subject:
        return False
    if viewer == subject:
        return True
    if _bond(conn, viewer, subject, "IS_RIVAL"):
        return False
    if given(conn, viewer, subject, fam_ids):
        return True
    if _bond(conn, viewer, subject, "IS_FRIEND") or _bond(conn, viewer, subject, "IS_LOVER"):
        return True
    return regard(conn, subject, viewer)["trust"] >= ACCESS_TRUST


# --- Seeding: what your blood and your sworn men already know ---------------

def ensure_given_facts(conn, viewer, subject, close_kin=False, now_min=0):
    """A GIVEN promotion WRITES the ledger rather than short-circuiting the rule.

    That is what buys monotonicity with no latch table: seed the facts once, and
    a chancellor who is later dismissed — or a spouse later widowed — keeps what
    they were given and can never be demoted out of the inner circle.
    """
    made = 0
    keys = list(PLAIN_KEYS) + (list(CLOSE_KIN_KEYS) if close_kin else [])
    for k in keys:
        if ensure_fact(conn, viewer, subject, k, via="known", minute=now_min):
            made += 1
    if minutes_together(conn, viewer, subject) < MINUTES_FOR_INNER:
        note_talk(conn, viewer, subject,
                  MINUTES_FOR_INNER - minutes_together(conn, viewer, subject),
                  0, now_min)
    return made


def _close_kin_ids(conn, pid):
    ids = {r[0] for r in _rows(conn,
                               "MATCH (p:Character {id: $p})-"
                               "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|CONCUBINE_OF]-"
                               "(k:Character) RETURN DISTINCT k.id", {"p": pid})}
    ids |= {r[0] for r in _rows(conn,
                                "MATCH (p:Character {id: $p})<-[:IS_PARENT_OF]-"
                                "(:Character)-[:IS_PARENT_OF]->(s:Character) "
                                "WHERE s.id <> $p RETURN DISTINCT s.id", {"p": pid})}
    return ids


def seed_player_circle(conn, now_min=0):
    """Re-runnable. The lord's blood, his sworn men and his bonds, seeded with what any man
    knows of his own household — and NOTHING of what must be confided.

    Re-runnable on purpose: name_knowledge.ensure_household_names exists only
    because a one-time seed ran before the keep's interior had materialised and
    the household query found nobody. That lesson is not being learned twice.
    """
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
    if not prow:
        return 0
    pid = prow[0]
    close = _close_kin_ids(conn, pid)
    sworn = {r[0] for r in _rows(conn,
                                 "MATCH (c:Character) WHERE c.council_of = $p "
                                 "RETURN c.id", {"p": pid})}
    # Seed world-birth / inherited starting councillors only — never strangers
    # hired in play by this lord (bug 20261120-124102). Because seed_player_circle
    # runs at every boot, a stranger appointed via council_engine.appoint (which
    # mints an in-play 'deed_office_*' office_granted deed with this lord in role
    # 'lord') would otherwise be promoted to Inner Circle on save/reload. Scoping
    # to this lord preserves an heir's inherited council on succession.
    if sworn:
        hired_in_play = set()
        try:
            for r in _rows(conn,
                           "MATCH (p:Character {id: $p})-[rp:INVOLVED_IN]->"
                           "(d:Deed)<-[r:INVOLVED_IN]-(c:Character) "
                           "WHERE d.kind = 'office_granted' "
                           "AND rp.role = 'lord' AND r.role <> 'lord' "
                           "RETURN DISTINCT c.id, d.id", {"p": pid}):
                if r[0] and str(r[1] or "").startswith("deed_office_"):
                    hired_in_play.add(r[0])
        except Exception:
            pass
        sworn -= hired_in_play
    # His starting bonds too (bug inbox 10-20): a lover of years showed no
    # nature at all on the opening slide and in her dossier, beside a marshal
    # whose every trait was known — kin and council were seeded, the bed was
    # not. Plain facts only (close_kin=False): what a bond knows, not what
    # must be confided. A rival of long standing knows the man too — but ONLY
    # one with a shared history from before play (an 'edge_history' memory):
    # IS_RIVAL is also minted in play with souls he has never met (a cuckolded
    # spouse, drama_engine), and this runs at every boot (Argon review 10-20).
    bonds = {r[0] for r in _rows(conn,
                                 "MATCH (p:Character {id: $p})-"
                                 "[:IS_LOVER|IS_FRIEND]-"
                                 "(c:Character) RETURN DISTINCT c.id", {"p": pid})}
    rivals = {r[0] for r in _rows(conn,
                                  "MATCH (p:Character {id: $p})-[:IS_RIVAL]-"
                                  "(c:Character) RETURN DISTINCT c.id", {"p": pid})}
    if rivals:
        storied = {r[0] for r in _rows(conn,
                                       "MATCH (p:Character {id: $p})-[:HAS_MEMORY]->"
                                       "(m:MemoryNode)-[:ABOUT_CHARACTER]->(c:Character) "
                                       "WHERE m.memory_type = 'edge_history' "
                                       "RETURN DISTINCT c.id", {"p": pid})}
        bonds |= rivals & storied
    made = 0
    for cid in (close | sworn | bonds):
        if cid == pid:
            continue
        made += ensure_given_facts(conn, pid, cid, close_kin=(cid in close),
                                   now_min=now_min)
    if made:
        print(f"[facts] the lord's household: {made} fact(s) he was always going "
              f"to know")
    return made


class _SeedCounts(int):
    """Int-compatible count summary (int value = total writes; also supports
    dict-style ['facts'] / ['spoke'] / ['pairs'] / ['names'] and 2-tuple
    unpacking (spoke, facts))."""

    def __new__(cls, spoke=0, facts=0, pairs=0, names=0):
        obj = super().__new__(cls, int(spoke) + int(facts) + int(names))
        obj._d = {"spoke": int(spoke), "facts": int(facts),
                  "pairs": int(pairs), "names": int(names)}
        return obj

    def __getitem__(self, k):
        if isinstance(k, int):
            return (self._d["spoke"], self._d["facts"])[k]
        return self._d[k]

    def get(self, k, default=None):
        return self._d.get(k, default)

    def __iter__(self):
        return iter((self._d["spoke"], self._d["facts"]))

    def keys(self):
        return self._d.keys()

    def items(self):
        return self._d.items()

    def values(self):
        return self._d.values()

    def __contains__(self, k):
        return k in self._d


def seed_npc_circles(conn, now_min=0):
    """Re-runnable, idempotent. Years under one roof: for every pair of living
    souls of the SAME HOUSEHOLD who already HAS_MET (reusing the household
    grouping of acquaintance.ensure_social_fabric_met, skipping the player in
    both roles), credit talk time up to MINUTES_FOR_INNER and write KNOWS_FACT
    'trait' and 'faith' via 'household' in both directions (plus KNOWS_NAME via
    'household' where missing). Returns counts and prints one summary line.
    """
    ensure_schema(conn)
    _nk.ensure_schema(conn)
    now_m = int(now_min or 0)

    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
    pid = prow[0] if prow else None

    by_home = {}
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND (s.type = 'Structure' OR s.type = 'Fortification') "
        "RETURN s.id, c.id",
        "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND s.type = 'Structure' AND r.type = 'Room' "
        "RETURN s.id, c.id",
    ):
        for sid, cid in _rows(conn, q):
            if not cid or cid == pid:
                continue
            by_home.setdefault(sid, []).append(cid)

    met = set()
    for a, b in _rows(conn,
                      "MATCH (a:Character)-[:HAS_MET]->(b:Character) "
                      "RETURN a.id, b.id"):
        if a and b and a != b and a != pid and b != pid:
            met.add(_pair(a, b))

    pairs = set()
    for sid, members in by_home.items():
        members = sorted(set(members))
        if len(members) > 200:
            members = members[:200]
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                if (a, b) in met:
                    pairs.add((a, b))

    ordered_pairs = sorted(pairs)
    if not ordered_pairs:
        res = _SeedCounts(spoke=0, facts=0, pairs=0, names=0)
        print("[facts] seed_npc_circles: 0 household pairs")
        return res

    # 1. Talk time up to MINUTES_FOR_INNER (one canonical id-sorted edge per pair).
    spoke_have = {}
    for a, b, mins in _rows(conn,
                            "MATCH (a:Character)-[r:SPOKE_WITH]->(b:Character) "
                            "RETURN a.id, b.id, r.minutes"):
        lo, hi = _pair(a, b)
        prev = spoke_have.get((lo, hi))
        m_val = int(mins or 0)
        if prev is None or m_val > prev:
            spoke_have[(lo, hi)] = m_val

    spoke_creates = []
    spoke_updates = []
    for lo, hi in ordered_pairs:
        cur = spoke_have.get((lo, hi))
        if cur is None:
            spoke_creates.append({"a": lo, "b": hi, "m": int(MINUTES_FOR_INNER),
                                  "now": now_m})
            spoke_have[(lo, hi)] = int(MINUTES_FOR_INNER)
        elif cur < MINUTES_FOR_INNER:
            spoke_updates.append({"a": lo, "b": hi, "m": int(MINUTES_FOR_INNER),
                                  "now": now_m, "add": int(MINUTES_FOR_INNER - cur)})
            spoke_have[(lo, hi)] = int(MINUTES_FOR_INNER)

    spoke_written = 0
    chunk = 1000
    for i in range(0, len(spoke_creates), chunk):
        batch = spoke_creates[i:i + chunk]
        try:
            conn.execute(
                "UNWIND $rows AS p "
                "MATCH (x:Character {id: p.a}), (y:Character {id: p.b}) "
                "CREATE (x)-[:SPOKE_WITH {minutes: p.m, exchanges: 0, "
                "first_min: p.now, last_min: p.now}]->(y)",
                {"rows": batch})
            spoke_written += len(batch)
        except Exception:
            for p in batch:
                note_talk(conn, p["a"], p["b"], p["m"], 0, now_m)
                spoke_written += 1

    for i in range(0, len(spoke_updates), chunk):
        batch = spoke_updates[i:i + chunk]
        try:
            conn.execute(
                "UNWIND $rows AS p "
                "MATCH (x:Character {id: p.a})-[r:SPOKE_WITH]-(y:Character {id: p.b}) "
                "SET r.minutes = p.m, r.last_min = p.now",
                {"rows": batch})
            spoke_written += len(batch)
        except Exception:
            for p in batch:
                note_talk(conn, p["a"], p["b"], p["add"], 0, now_m)
                spoke_written += 1

    # 2. KNOWS_FACT 'trait' and 'faith' via 'household' in both directions.
    have_fact = set()
    for a, b, k in _rows(conn,
                         "MATCH (a:Character)-[r:KNOWS_FACT]->(b:Character) "
                         "WHERE r.via <> 'claimed' "
                         "AND (r.key = 'trait' OR r.key = 'faith') "
                         "RETURN a.id, b.id, r.key"):
        have_fact.add((a, b, k))

    fact_todo = []
    for lo, hi in ordered_pairs:
        for x, y in ((lo, hi), (hi, lo)):
            for k in ("trait", "faith"):
                if (x, y, k) not in have_fact:
                    fact_todo.append({"a": x, "b": y, "k": k})
                    have_fact.add((x, y, k))

    facts_written = 0
    for i in range(0, len(fact_todo), chunk):
        batch = fact_todo[i:i + chunk]
        try:
            conn.execute(
                "UNWIND $rows AS r "
                "MATCH (a:Character {id: r.a}), (b:Character {id: r.b}) "
                "CREATE (a)-[:KNOWS_FACT {key: r.k, via: 'household', "
                "source_id: '', claim: '', learned_minute: $m}]->(b)",
                {"rows": batch, "m": now_m})
            facts_written += len(batch)
        except Exception:
            for r in batch:
                conn.execute(
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                    "CREATE (a)-[:KNOWS_FACT {key: $k, via: 'household', "
                    "source_id: '', claim: '', learned_minute: $m}]->(b)",
                    {"a": r["a"], "b": r["b"], "k": r["k"], "m": now_m})
                facts_written += 1

    # 3. KNOWS_NAME via 'household' where missing so co-workers can name each other.
    have_name = {(a, b) for a, b in _rows(
        conn, "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) RETURN a.id, b.id")}
    name_todo = []
    for lo, hi in ordered_pairs:
        for x, y in ((lo, hi), (hi, lo)):
            if (x, y) not in have_name and not _nk.is_masked(x, y):
                name_todo.append({"a": x, "b": y})
                have_name.add((x, y))

    names_written = 0
    for i in range(0, len(name_todo), chunk):
        batch = name_todo[i:i + chunk]
        try:
            conn.execute(
                "UNWIND $rows AS r "
                "MATCH (a:Character {id: r.a}), (b:Character {id: r.b}) "
                "CREATE (a)-[:KNOWS_NAME {via: 'household', learned_minute: $m}]->(b)",
                {"rows": batch, "m": now_m})
            names_written += len(batch)
        except Exception:
            for r in batch:
                if _nk.ensure_knows_name(conn, r["a"], r["b"], "household", now_m):
                    names_written += 1

    res = _SeedCounts(spoke=spoke_written, facts=facts_written,
                      pairs=len(ordered_pairs), names=names_written)
    print(f"[facts] seed_npc_circles: {spoke_written} talk pair(s), "
          f"{facts_written} fact edge(s), {names_written} name edge(s) "
          f"across {len(ordered_pairs)} household pair(s)")
    return res


# --- Bonds: the volatile layer, and the only one that DIES -------------------
# Familiarity never falls; a friendship can. These are the numbers the world
# already speaks in: main.py derives "Close Friend" at opinion >= 80 and
# "Friend" at >= 40, and the IS_FRIEND edge is described to an NPC as "your
# trusted Close Friend" — so the edge must mean the strong thing.
FRIEND_OPINION, FRIEND_TRUST = 70, 50    # ...and you must actually KNOW them
BREAK_OPINION, BREAK_TRUST = 0, 0        # a long fall, never a drift
FORGIVE_OPINION, FORGIVE_TRUST = 40, 25  # forgiveness is dear, not automatic


def settle_bonds(conn, a, b, fam_ids=None):
    """Form and break the bonds between two souls who have just talked.

    THE WORLD COULD NOT MAKE A FRIEND AND COULD NOT FORGIVE. IS_FRIEND was
    created at worldgen and nowhere else — no friendship could ever begin in
    play. IS_RIVAL was created freely by duels and quarrels and insults, and
    _delete_flag_edge was never once called on it: a man who insulted you over
    dinner was your enemy until one of you died. Both ends of that are fixed
    here.

    Read from RAW scores. player_api._relations() folds rumor drift into the
    number, and a friendship that formed and dissolved as gossip washed through
    the hall would be no friendship at all.
    """
    from db import drama_engine as _de
    if not a or not b or a == b:
        return []
    moved = []
    try:
        # THE PLAYER'S HEART IS NEVER SCORED — the referee refuses to move it
        # (reckoning.score_and_apply drops any delta observed BY the player), so
        # regard(player -> anyone) is forever zero. Judge a bond with the lord by
        # how the OTHER soul feels about him. Read the player's side and every
        # friendship would be still-born, and any that formed would be broken on
        # the same tick — nought is exactly the breaking point.
        sides = [(x, y) for (x, y) in ((a, b), (b, a)) if not _is_player(conn, x)]
        # "They know each other" is a fact about the PAIR, not a direction: the
        # ledger only runs player -> soul, so an NPC never accumulates facts
        # about the lord. Either side knowing the other is knowing enough.
        known = (tier(conn, a, b, fam_ids) >= 2 or tier(conn, b, a) >= 2)

        for x, y in sides:
            r = regard(conn, x, y)
            friend = _bond(conn, x, y, "IS_FRIEND")
            rival = _bond(conn, x, y, "IS_RIVAL")

            if (not friend and not rival and known
                    and r["opinion"] >= FRIEND_OPINION
                    and r["trust"] >= FRIEND_TRUST):
                _de._ensure_flag_edge(conn, x, y, "IS_FRIEND")
                moved.append(f"{x[:8]} befriends {y[:8]}")
            elif (friend and r["opinion"] <= BREAK_OPINION
                    and r["trust"] <= BREAK_TRUST):
                _de._delete_flag_edge(conn, x, y, "IS_FRIEND")
                moved.append(f"{x[:8]} is done with {y[:8]}")
            elif (rival and r["opinion"] >= FORGIVE_OPINION
                    and r["trust"] >= FORGIVE_TRUST):
                _de._delete_flag_edge(conn, x, y, "IS_RIVAL")
                moved.append(f"{x[:8]} forgives {y[:8]}")
    except Exception as exc:
        print(f"[bonds] unsettled: {exc}")
    if moved:
        print("[bonds] " + "; ".join(moved))
    return moved


def settle_all_bonds(conn, ids, fam_ids=None):
    ids = [i for i in dict.fromkeys(ids) if i]
    out = []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            out += settle_bonds(conn, a, b, fam_ids)
    return out


def backfill(conn, now_min=0):
    """One-time, for worlds that predate the ledger.

    MONOTONICITY IS A PROMISE ABOUT THE WORLD, NOT ABOUT THE CODE. Every pair
    that is inner-circle under the OLD rule (kin, council, or opinion > 80 and
    trust > 60) has zero facts recorded, and would be DEMOTED the moment the new
    rule shipped — the dossier would visibly forget a lifelong friend, and
    un-show what the page had already shown. So seed them.

    Deliberately GENEROUS: seeding a pair that would not have earned it is
    monotonic and harmless; failing to seed one is a demotion.
    """
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
    if not prow:
        return 0
    pid = prow[0]
    seed_player_circle(conn, now_min)

    warm = {r[0] for r in _rows(conn,
                                "MATCH (c:Character)-[:HAS_MET]-(p:Character {id: $p}) "
                                "MATCH (c)-[o:OPINION_OF]->(p) "
                                "MATCH (c)-[t:TRUST_OF]->(p) "
                                "WHERE o.score > 80 AND t.score > 60 "
                                "AND NOT coalesce(c.is_dead, false) "
                                "RETURN DISTINCT c.id", {"p": pid})}
    made = 0
    for cid in warm:
        if cid == pid:
            continue
        made += ensure_given_facts(conn, pid, cid, close_kin=False,
                                   now_min=now_min)
    if made:
        print(f"[facts] backfilled {made} fact(s) for {len(warm)} soul(s) the lord "
              f"already held close — nobody is demoted by the new rule")
    return made
