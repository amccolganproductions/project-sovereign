"""ONE CALL, ONE SOUL, WHOLE — the merged sheet + soul + memories prompt.

WHY THIS EXISTS.
A fully-made soul used to cost THREE LLM calls with three prompts: the
enrichment batch (appearance, goals, secret, voice — 2 souls a call),
the soul sheet (likes, wound, faces, reactions, unravelling — 1 a call), and the
memory call (1 a call). Three prompts to keep in step, three chances to drift
apart, and three round trips for one person.

MEASURED BEFORE BUILDING (2026-09-03, gemma-4-26B at -c 16384 -np 2, so 8192
tokens to a slot): a merged call returned 17/17 fields for three different
souls, used 3256-3447 tokens of the slot — 42% at its worst — finished in
3.9-5.0s, and produced valid JSON with finish_reason "stop" every time. The two
calls it replaces cost 3.3-3.7s together, so one merged call is about a second
slower and does the work of three.

HOW IT IS BUILT, AND WHY THAT WAY.
This module COMPOSES the two existing prompts; it does not rewrite them. Every
rule block below is imported verbatim from where it already lived — gen_style's
shared blocks, population_engine's field rules, soul.py's field rules. That is
deliberate: both prompts carry years of measured corrections (the faith-trope
guard, the no-example-lines rule, VALUES_ARE_CANON, the never_would definition),
and a rewrite would silently drop the ones that look like ordinary prose. The
only NEW text here is the joining scaffolding and the merged schema.

Shared blocks appear ONCE. MATURE_CONTENT and AUTHENTIC_PROSE were in both
prompts; sending them twice wastes a slot and teaches the model that repetition
is the register.
"""

import json

from db import gen_style as gs
from db import soul as _soul


# --- the head ---------------------------------------------------------------

# The merged call's prompt, in pieces (glue newlines live in the builders below,
# not at a template's edges). Slots: {year} in the two heads, {n_memories} in
# WHOLE_SOUL_MEMORY_OPEN.
WHOLE_SOUL_HEAD = (
    "You are an expert medieval world builder writing ONE soul in England, "
    "{year}, WHOLE.\n"
    "You are given the dice that made them — their traits, their values, "
    "their station, their body, and what they hide. Return everything about "
    "this one person in a single object: how they look and dress, what they "
    "want, what they hide, how they sound, "
    "the inner life those dice feel like from inside, and the two "
    "things they remember.\n\n"
    "This is ONE person, not a type. Every field is about THEM.")

# The same head when the call asks for no memories (n_memories=0).
WHOLE_SOUL_HEAD_NO_MEMORIES = (
    "You are an expert medieval world builder writing ONE soul in England, "
    "{year}, WHOLE.\n"
    "You are given the dice that made them — their traits, their values, "
    "their station, their body, and what they hide. Return everything about "
    "this one person in a single object: how they look and dress, what they "
    "want, what they hide, how they sound, "
    "and the inner life those dice feel like from inside.\n\n"
    "This is ONE person, not a type. Every field is about THEM.")

# Heading of the outward sheet (the field rules follow it, joined in code).
WHOLE_SOUL_SHEET_HEADING = "THE OUTWARD SHEET — what the world sees of them:"

# Heading of the inner-life section (soul.SOUL_FIELDS follows it).
WHOLE_SOUL_INNER_HEADING = "THE INNER LIFE — what it is like to be them:"

# What stands for gs.ORDINARY_WOUNDS when the soul is a child.
WHOLE_SOUL_CHILD_NOTE = (
    "THIS IS A CHILD. Keep everything innocent: no sex, no politics, no "
    "drink, no violence. Their 'wound' is a child's hurt — a dead lamb, a "
    "mocking older brother, a mother too busy. Their reactions are a "
    "child's: they cry, they hide, they sulk, they cling, they show off.")

# The memory rules, in two halves around gs.MEMORY_PARTICULARS.
WHOLE_SOUL_MEMORY_OPEN = (
    "THEIR OWN MEMORIES — exactly {n_memories}, the soul's own life.\n"
    "THESE ARE THE ONLY FIELDS WRITTEN AS 'I'. Everything above "
    "describes this soul from the outside; a memory is them "
    "remembering, so it is first person and stays first person — 'I "
    "took', never 'he took' and never their own name. MEASURED: merged "
    "with the sheet and without this line, two of three souls "
    "remembered themselves in the third person.")

# THE THREE RULES THE MERGE DROPPED. All three were in the standalone
# memory prompt and all three are load-bearing: without the first the
# model copies dealt phrases as words instead of writing to them;
# without the second every soul remembers the day they acquired a
# like; without the third a memory turns into a scene with somebody
# else in it, which is the edge memory we just deleted.
# (Past as Deeds, 2026-10-19: the deal can now carry what TRULY happened, from
# the Deed store, and the profile the soul's record.)
WHOLE_SOUL_MEMORY_RULES = (
    "A DEALT PLACE THAT CARRIES A PROPER NAME IS REAL GROUND: the name "
    "belongs to the world and is written as it stands, once. Every other "
    "dealt phrase is a subject to write TO, never words to copy.\n"
    "Where the profile lists small likes, dislikes or an old wound, at "
    "MOST ONE memory may be the day such a thing was earned — and only "
    "where the dealt facts allow it.\n"
    "IN THESE MEMORIES THERE IS NO OTHER PARTY: 'I' is the one who acts — "
    "save in a memory dealt with 'happened', where the people it names "
    "were there, as it names them. "
    "A memory of somebody ELSE doing something is not asked for here.\n"
    "Each memory is ONE remembered event, built from its own entry in the "
    "profile's 'memories' list: the first memory from the first entry, "
    "the second from the second. The memories relate to the life the rest "
    "of this object describes — the goals and the secret above all. Where "
    "the secret names a deed, ONE memory is the doing of it, carrying the "
    "same particulars the secret carries, and where the profile gives "
    "`age_at_since` that memory's age_at is that number or older.\n"
    "A 'memories' entry that carries 'happened' is a thing that truly "
    "happened: that memory is of it, as this soul lived it, and the "
    "people, the year and the particulars it names stand as given; its "
    "age_at is the 'you_were' it is dealt with.\n"
    "The profile's 'record' is this life as the house recorded it. No "
    "memory contradicts it, and no birth, death, wedding or loss is told "
    "that it does not hold.\n"
    "HOW OLD THEY WERE is the `age_at` field, and the year the memory is "
    "dated by is worked out from it — so the sentence and the date can "
    "never contradict each other, which is the one fault these have "
    "reliably had.")

# The merged reply shape: the outward keys (the inner-life keys are spliced in
# from soul._soul_schema_block, then the memories block below when asked for).
WHOLE_SOUL_SCHEMA_HEAD = (
    "Return STRICT JSON and nothing else, exactly this shape — one "
    "object with every key below:\n"
    "{\n"
    '  "goals": ["<goal>", "<goal>", "<goal>"],\n'
    '  "personality_description": "<string>",\n'
    '  "physical_description": "<string>",\n'
    '  "secret": "<string>",')

# The memories key of the merged reply shape (present only when n_memories > 0).
WHOLE_SOUL_SCHEMA_MEMORIES = (
    '"long_term_memories": [\n'
    '    { "age_at": <integer: how old they were, at least 5 and no more '
    'than their age now>, "the_deed": "<one sentence, first person: the '
    'thing done>", "perspective": "<five sentences, first person: the same '
    'happening as they tell it to themselves>", '
    '"importance": <integer 1-10> }\n'
    "  ]")
# (The two-space indent of its first line lives in _schema.)


def _head(year, with_memories=True):
    from prompt_fill import fill
    return fill(WHOLE_SOUL_HEAD if with_memories else WHOLE_SOUL_HEAD_NO_MEMORIES,
                year=year) + "\n\n"


# --- the three field-rule sets, joined ---------------------------------------

def _sheet_rules(enrich_rules):
    """The outward sheet: appearance, dress, goals, secret, voice.

    `enrich_rules` is passed in rather than imported so population_engine keeps
    ownership of its own field rules — they name station bands and physique
    canon that only that module knows about, and they must not fork.
    """
    # STRIP THE OUTWARD `voice_profile` RULE. The merged schema asks for
    # `voice` only (the inner sheet's richer version), but the outward rules
    # still carry "6. voice_profile: One plain sentence...". Left in, the
    # model reads two rules for ONE field under two names in a single prompt
    # -- MEASURED: it answered one and dropped the other, and `voice` came
    # back missing in two of three souls. The concept is not lost: rule 9 of
    # the inner sheet describes the same thing at more length.
    kept = [ln for ln in enrich_rules.split("\n")
            if not ln.lstrip().startswith("6. voice_profile:")]
    return (WHOLE_SOUL_SHEET_HEADING + "\n"
            + "\n".join(kept))


def _inner_rules(is_child):
    """soul.py's field rules, verbatim, renumbered under their own heading.
    The field list is read straight from soul.SOUL_FIELDS (it used to be sliced
    out of soul.system_prompt's output on text anchors, which an edit to either
    prompt could break)."""
    body = gs.VALUES_ARE_CANON + gs.BEHAVIOUR_NOT_LINES
    body += gs.ORDINARY_WOUNDS if not is_child else WHOLE_SOUL_CHILD_NOTE + "\n"
    return ("\n" + WHOLE_SOUL_INNER_HEADING + "\n"
            + body + _soul.SOUL_FIELDS + "\n\n")


def _memory_rules(n_memories):
    from prompt_fill import fill
    return (
        "\n" + fill(WHOLE_SOUL_MEMORY_OPEN, n_memories=n_memories) + "\n"
        + gs.MEMORY_PARTICULARS
        + WHOLE_SOUL_MEMORY_RULES + "\n"
    )


# --- the merged schema -------------------------------------------------------

def _schema(n_memories):
    """One object, three sections. Built from soul.py's own schema block so the
    inner-life keys cannot fork from what clean_soul_shape expects."""
    inner = _soul._soul_schema_block()
    if "{" not in inner:
        raise RuntimeError("whole_soul: soul._soul_schema_block() returned "
                           "no JSON object to merge.")
    inner = inner[inner.index("{"):]            # drop its own "Return STRICT..."
    inner = inner.strip()
    inner_body = inner[1:-1].strip()            # unwrap the braces
    return (
        "\n" + WHOLE_SOUL_SCHEMA_HEAD + "\n"
        # NO voice_profile HERE. The outward sheet's one-sentence
        # `voice_profile` and the inner sheet's fuller `voice` are the same
        # field asked twice, and MEASURED (2026-09-03) the model answers one
        # and drops the other: `voice` came back missing in two of three
        # merged calls. The richer `voice` survives and the writer copies it
        # into the voice_profile column, so nothing downstream notices.
        "  " + inner_body
        + ((",\n  " + WHOLE_SOUL_SCHEMA_MEMORIES + "\n") if n_memories else "\n")
        + "}"
    )


# --- the public door ---------------------------------------------------------

def whole_soul_system(enrich_rules, *, is_child=False, year=1066, n_memories=2):
    """The whole instruction for one soul.

    MATURE_CONTENT, AUTHENTIC_PROSE and SECRET_PARTICULARS ride once, at the
    top, where both halves can see them.
    """
    # n_memories=0 (Past as Deeds, 2026-10-19): the FORGE writes each eager
    # soul's memories in memory_gen's own call AFTER the Annals, so the
    # merged call asks for none — it used to write two that were thrown away.
    parts = [_head(year, with_memories=bool(n_memories))]
    if not is_child:
        parts.append(gs.MATURE_CONTENT)
    parts.append(gs.AUTHENTIC_PROSE)
    if not is_child:
        parts.append(gs.SECRET_PARTICULARS)
    parts.append(_sheet_rules(enrich_rules))
    parts.append(_inner_rules(is_child))
    if n_memories:
        parts.append(_memory_rules(n_memories))
    parts.append(_schema(n_memories))
    return "".join(parts)


def whole_soul_user(profile, soul_ctx):
    """The profile the enrichment call already builds, plus the dealt lines the
    soul sheet needs (its domains and its nature pin).

    The enrichment profile is JSON because that is what the model has been
    reading for a year; the soul lines are prose because that is what THEY have
    been. Neither is re-expressed in the other's shape — a format change is a
    prompt change, and this is meant to be a merge, not a rewrite.
    """
    out = ["PROFILE:\n" + json.dumps(profile, indent=1, default=str)]
    extra = _soul.user_prompt(soul_ctx)
    # user_prompt closes with its own instruction; the merged call has its own.
    extra = extra.replace("\n\nWrite their inner life.", "")
    out.append("\nTHE DICE THAT MADE THEM:\n" + extra)
    out.append("\n\nWrite this soul whole.")
    return "".join(out)
