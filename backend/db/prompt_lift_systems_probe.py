"""
Prompt-lift equivalence probe, phase P1b (PROMPT EDITOR v2): the OTHER systems' prompts.

THE LAW UNDER TEST: a lift changes NO prompt byte. P1b moved the fixed prose of
council_division (FORMULATE_MOTION_SYS, OPEN_SITTING_SYS), account_cover, council_cover,
instrument_cover, post_engine._llm_reply, memory_gen.memory_system_prompt, population_engine's
four enrichment system prompts, soul.system_prompt, whole_soul (head / rules / schema),
player_api's charge / intro / spotlight prompts and main.py's on-demand enrichment prompts out
of code into module-level plain-literal templates filled by prompt_fill.fill.

HOW IT PROVES IT: OLD below holds a VERBATIM copy of every function as it stood before the
lift (git 63d98df4). Each is exec'd into a copy of its module's namespace (so every helper and
shared block it reads is the live one), then called with every argument combination the callers
use, next to the NEW function; the strings (or, for functions that call the model, everything
sent to a recording fake client, plus the return value) must be equal. Also checked: every new
template is a plain string literal in its module's source, its {slot} set is the declared one,
a slot value that itself contains "{another}" is never re-filled, and an EDIT to a template
reaches the next call (the memoised account/council covers reset with _SYS = None).

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe prompt_lift_systems_probe
"""
import os as _os_gate
if not _os_gate.environ.get("PROMPT_LIFT_EQUIV"):
    print("SKIP: " + 'a one-time proof that the prompt-editor lift moved no prompt byte; it compares against the pre-lift wording, so it goes red once the author edits a template. Set PROMPT_LIFT_EQUIV=1 to prove a new lift.')
    raise SystemExit(0)
import ast
import datetime
import inspect
import os
import re
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

# --- VERBATIM OLD SOURCES (git 63d98df4, before the lift). DO NOT EDIT. ---
OLD = {}
OLD['council_division.propose_motion'] = r'''def propose_motion(client, chair_name, matter_line, history_lines=None,
                   decided=(), slot_id=None, *, effect_facts=""):
    """THE CHAIR PUTS THE QUESTION — which nothing in this codebase ever did.

    The sitting always had an agenda: `ensure_matter` mints the county's real
    trouble as a beat and the chair states it in his opening words. But stating
    a matter is not putting a question, and `formal_motion()` was written by
    exactly one caller — the PLAYER's own button. So rule 7e's `vote` key, which
    is live only while a motion stands, was permanently dead unless the lord
    typed a motion himself: "the chancellor still does not put forward any
    motions, I as a player have to do it."

    One short call. A motion is a single sentence a table can answer yes or no
    to, which is a different thing from the trouble that prompted it — "the
    watch on the marches has grown slack" is a matter; "that the garrison be
    brought up to strength before Lady Day" is a motion.
    """
    prior = "; ".join(str(d) for d in (decided or []))[:400]
    transcript = _when.render_transcript((history_lines or [])[-8:])
    system_prompt = (
        "You are the Narrative Director for a historically grounded medieval "
        "court simulator set in 1066. The chair of a lord's council must put a "
        "QUESTION to the table — one concrete proposal the councillors can "
        "answer with a yes or a no.\n\n"
        "RULES FOR THE QUESTION:\n"
        "- ONE sentence, under 25 words, in the chair's own plain voice.\n"
        "- It must propose a specific COURSE OF ACTION, not restate the "
        "problem and not ask an open question.\n"
        "- It must be something a lord's council in 1066 could actually decide: "
        "men, money, land, law, the church, a marriage, a road, a wall.\n"
        "- When you are told what carrying it will do, the question proposes "
        "that and only that: the same court, the same day, the same souls "
        "called, nothing added.\n"
        "- Never propose something already settled.\n"
        "- No preamble, no quotation marks, no 'I move that' — just the "
        "proposal itself.\n\n"
        "Output raw JSON only, no reasoning, no <|think|> tags, matching:\n"
        "{\"motion\": \"<the question>\"}"
    )
    user_prompt = (
        f"The chair is {chair_name}. The matter before the council is: "
        f"{matter_line or 'the ordinary business of the county'}\n"
        + (f"What carrying it will do, and all it will do: {effect_facts}\n"
           if effect_facts else "")
        + (f"Already settled this sitting: {prior}\n" if prior else "")
        + (f"The talk so far:\n{transcript}\n" if transcript else "")
        + "Put the question. Output the JSON, beginning with the opening brace."
    )
    extra = {"thinking_budget_tokens": 0}
    if slot_id is not None:
        extra["id_slot"] = slot_id
    resp = client.chat.completions.create(
        model="default",
        messages=[{"role": "system", "content": system_prompt},
                  {"role": "user", "content": user_prompt}],
        response_format={"type": "json_object"},
        temperature=0.6, timeout=25.0, max_tokens=160, extra_body=extra)
    raw = resp.choices[0].message.content or ""
    reasoning = getattr(resp.choices[0].message, "reasoning_content", "") or ""
    from llm_util import extract_json_block
    try:
        got = json.loads(extract_json_block(
            f"{reasoning}\n{raw}".strip()) or "{}")
        text = str((got or {}).get("motion") or "").strip().strip('"')
    except Exception as exc:
        print(f"[council] the chair could not phrase it: {exc}")
        return ""
    # A model that answers with a paragraph has not written a motion.
    return text if 0 < len(text) <= 240 else ""
'''
OLD['council_division.open_sitting'] = r'''def open_sitting(client, chair, matter_line, honorific="my lord", slot_id=None):
    """THE CHAIR'S OPENING WORDS, in his own voice (user, 2026-11-03: the
    actual chair opens in a model-written line; no canned voice text).

    `chair` is {name, voice_profile?, personality_description?}. The stage
    beat ("*X calls the council to order...*") stays the narrator's
    (opening_words); this is only what he SAYS. One short call on the dialogue
    slot; "" on any failure or with no model, and the sitting then opens on the
    beat alone - procedure never waits on a model."""
    if client is None:
        return ""
    name = (chair or {}).get("name") or "The chair"
    voice = (chair or {}).get("voice_profile") or ""
    who = (chair or {}).get("personality_description") or ""
    system_prompt = (
        "You are the Narrative Director for a historically grounded medieval "
        "court simulator set in 1066. The chair of a lord's council has just "
        "called the sitting to order, and now speaks its first words: to the "
        "lord and the table, naming the matter before them.\n\n"
        "RULES FOR THE WORDS:\n"
        "- One to three short sentences, spoken aloud, in the chair's own voice "
        "as described.\n"
        "- Address the lord as the honorific given. Name the matter plainly, as "
        "this person would put it.\n"
        "- Propose nothing yet and call no vote: the table will talk it over "
        "first.\n"
        "- Speech only: no stage directions, no asterisks, no quotation marks, "
        "no name label.\n\n"
        "Output raw JSON only, no reasoning, no <|think|> tags, matching:\n"
        "{\"said\": \"<the chair's words>\"}"
    )
    user_prompt = (
        f"The chair is {name}.\n"
        + (f"Who they are: {who}\n" if who else "")
        + (f"How they speak: {voice}\n" if voice else "")
        + f"The lord is addressed as: {honorific or 'my lord'}\n"
        + f"The matter before the council: "
          f"{matter_line or 'the ordinary business of the county'}\n"
        + "Open the sitting. Output the JSON, beginning with the opening brace."
    )
    extra = {"thinking_budget_tokens": 0}
    if slot_id is not None:
        extra["id_slot"] = slot_id
    try:
        resp = client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": system_prompt},
                      {"role": "user", "content": user_prompt}],
            response_format={"type": "json_object"},
            temperature=0.7, timeout=25.0, max_tokens=160, extra_body=extra)
        raw = resp.choices[0].message.content or ""
        reasoning = getattr(resp.choices[0].message, "reasoning_content", "") or ""
        from llm_util import extract_json_block
        got = json.loads(extract_json_block(f"{reasoning}\n{raw}".strip()) or "{}")
        text = str((got or {}).get("said") or "").strip().strip('"').strip()
    except Exception as exc:
        print(f"[council] the chair's opening words failed: {exc}")
        return ""
    text = text.replace("*", "").strip()
    return text if 0 < len(text) <= 400 else ""
'''
OLD['account_cover._system'] = r'''def _system():
    """Static on purpose (KV cache); every variable rides the user message.
    No example lines (AGENTS.md)."""
    global _SYS
    if _SYS is None:
        from db.letter_form import LETTER_PARTS_RULE, GIST_FIELD_TEXT
        _SYS = (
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
            + LETTER_PARTS_RULE + "\n"
            'Reply STRICT JSON: {"greeting": "<the opening line>", "body": '
            '"<your note>", "closing": "<the last words before your name>", '
            '"gist": "<' + GIST_FIELD_TEXT + '>"}')
    return _SYS
'''
OLD['council_cover._system'] = r'''def _system():
    """Static on purpose (KV cache); every variable rides the user message.
    No example lines (AGENTS.md)."""
    global _SYS
    if _SYS is None:
        from db.letter_form import LETTER_PARTS_RULE
        _SYS = (
            "You chaired your lord's council in the year 1066. Your lord was "
            "not at the board, and the table took up the business without "
            "them. You write to your lord now, above the minutes of "
            "the sitting. The user message is JSON: your name, office and "
            "nature, how you style your lord, the room, who sat and how long, "
            "and each matter - what was moved, how the table divided, who "
            "stood for and against, and the gist of what was said - and how "
            "you stand with your lord (-100..100).\n"
            "Nothing the table decided has been done: every matter waits on "
            "your lord's seal, and the letter is how it is laid before them. "
            "The minutes are set down beneath your note in the clerk's fixed "
            "form and are final. Do not copy them out; give your lord the "
            "sense of the sitting - what each matter came to, where the table "
            "was hard pressed or of one mind, what you would counsel them to "
            "seal or set aside and why, in the manner your nature and your "
            "standing with them lead you to. Add no matter, no vote, no name "
            "and no event the JSON does not hold. Never say that a thing has "
            "been done.\n"
            "First person, period voice, plain words a letter of 1066 could "
            "hold. The body between 60 and 200 words.\n"
            + LETTER_PARTS_RULE + "\n"
            'Reply STRICT JSON: {"greeting": "<the opening line>", "body": '
            '"<your letter>", "closing": "<the last words before your name>"}')
    return _SYS
'''
OLD['instrument_cover._blackmail_prompts'] = r'''def _blackmail_prompts(snap):
    """(system, user) for a blackmail letter's covering line: the persona, Opus's note, the JSON shape."""
    if snap.get("kind") == "blackmail_reply":
        note = BLACKMAIL_LETTER_NOTE_REPLY.format(
            answer_words=snap.get("answer_words") or _ANSWER_WORDS["refuse"])
    else:
        note = BLACKMAIL_LETTER_NOTE_SENDER
    system = (
        f"You are {snap['name']}, {snap['station'] or 'a person'}, in the year 1066, writing to "
        f"{snap['lord']}; {snap['regard']}. Your nature: {snap['personality'] or 'not set down'}. "
        f"{note} "
        'Reply STRICT JSON: {"silent": <true or false>, "line": "<your line, under 40 words>", '
        '"gist": "<' + _gist_text() + '>"}')
    user = f"The terms sealed with your letter read: \"{snap['seal']}\""
    return system, user
'''
OLD['instrument_cover._ask'] = r'''def _ask(client, snap):
    """One short completion: {"line", "gist"} ("line" '' for silence), or
    None on failure."""
    from db.word import LETTER_PURPOSES
    from db.letter_form import GIST_FIELD_TEXT
    system = (
        f"You are {snap['name']}, {snap['station'] or 'a ruler'}, in the year "
        f"1066. Your clerk has sealed {snap['what']}, addressed to "
        f"{snap['lord']}; {snap['regard']}. Your nature: "
        f"{snap['personality'] or 'not set down'}. The sealed text is the "
        "instrument itself and is final: you may not add terms, change them, "
        "soften a refusal or reverse a decision. Beneath the seal you add "
        f"{LETTER_PURPOSES['cover']}; one or two sentences, first person, "
        "addressed to him, in plain English a letter of 1066 could hold. "
        "Silence is a fitting answer when you have nothing to add. "
        'Reply STRICT JSON: {"silent": <true or false>, "line": "<your '
        'line, under 40 words>", "gist": "<' + GIST_FIELD_TEXT + '>"}')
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
'''
OLD['post_engine._llm_reply'] = r'''def _llm_reply(client, snap):
    """One short completion; None = failed (understudy takes it)."""
    system = (
        f"You are {snap['name']}, {snap['station'] or 'a soul of the realm'} "
        f"in the year 1066. A letter has come to your hand and this hour you "
        f"sit to answer it. You know the sender as: {snap['sender_label']}. "
        f"Your nature: {snap['personality']}. "
        + ("The message opens with what you know of yourself and of the one who "
           "wrote: your bond to them, your past together, your exact feelings toward "
           "them. Answer as that person, to that person. " if snap.get("dossier") else "")
        + _letter_parts_rule() + " "
        'Reply STRICT JSON: {"no_reply": <true if you choose silence>, '
        '"greeting": "<the opening line of your answer>", '
        '"body": "<the letter you write, as long as you would make it - a few lines or a full page of up to 400 words, by your nature, your bond to the reader and what there is to say; period voice, '
        'first person>", "closing": "<your last words before your name>", '
        '"gist": "<' + _gist_text() + '>", '
        '"answered_gist": "<' + _answered_gist_text() + '>", '
        '"feelings": [<' + _feelings_text() + '>]}')
    user = ((snap["dossier"] + "\n\n") if snap.get("dossier") else "")
    user += ((snap["thread"] + "\n\n") if snap.get("thread") else "")
    # no "(its intent seems: ...)": the lord's letters carry no intent label now
    # (bf1104d, user) - the reader takes a letter by its words
    user += f"Their letter reads: \"{snap['body']}\""
    if snap.get("made_known"):
        user += (f" Their letter also makes known to you: "
                 f"{'; '.join(snap['made_known'])}.")
    if snap.get("visit"):
        user += " " + (VISIT_REPLY_BRIEF + " " if VISIT_REPLY_BRIEF else "") \
            + " ".join(snap["visit"])
    try:
        resp = client.chat.completions.create(
            model="default", max_tokens=1300, temperature=0.8, timeout=90.0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            # A JSON lane fails SAFE if the model reasons (the parse rejects a
            # thinking trace and the letter simply goes unanswered), but it
            # fails slowly and for nothing. Zero it like every other lane.
            extra_body={"thinking_budget_tokens": 0})
        raw = (resp.choices[0].message.content or "").strip()
        # AGENTS.md LLM law 4: extract the block, not a find/rfind slice.
        from llm_util import extract_json_block
        data = json.loads(extract_json_block(raw or "{}") or "{}")
        from db import letter_form as _lf
        felt = _lf.clean_feelings(data.get("feelings"))
        if data.get("no_reply"):
            # silence still felt something (user 11-04): the feelings ride the silence
            return {"no_reply": True, "feelings": felt} if felt else ""
        # The answer's three parts (db/letter_form.py; a copied transcript
        # stamp or day header is cut off the body there).
        from db import letter_form
        g, body, c = letter_form.clean_parts(
            {"greeting": data.get("greeting"),
             "body": data.get("body") or data.get("reply_body"),
             "closing": data.get("closing")}, snap["name"])
        if not body:
            return None
        return {"greeting": g, "body": body, "closing": c,
                "gist": letter_form.clean_gist(data.get("gist")),
                "answered_gist": letter_form.clean_gist(
                    data.get("answered_gist")),
                "feelings": felt}
    except Exception as exc:
        print(f"[post] llm reply failed: {exc}")
        return None
'''
OLD['memory_gen.memory_system_prompt'] = r'''def memory_system_prompt():
    """The isolated call's whole instruction. The soul's OWN memories ONLY —
    no sheet fields compete for the sampler's attention here, which is the
    point of the module. Rule text is shared with gen_style so this door and
    the old one cannot drift apart.

    Since the clean cut this asks for nothing but `long_term_memories`: no
    edge memories, no lord's recollection, no standing. A babe in arms never
    reaches this prompt at all — write_memories_for skips the call."""
    parts = [
        "You are an expert medieval world builder writing in 1066.\n"
        "For the ONE character profile given, write ONLY their initial "
        "subjective memories, in a first-person perspective.\n\n",
        MATURE_CONTENT, AUTHENTIC_PROSE, MEMORY_PARTICULARS,
        "WHO NARRATES, AND WHO ACTS. The one remembering always narrates as "
        "'I', and in these memories there is no other party: 'I' is the one "
        "who acts — save in a memory dealt with 'happened', where the people "
        "it names were there, as it names them.\n"
        "A DEALT PLACE THAT CARRIES A PROPER NAME IS REAL GROUND: the name "
        "belongs to the world and is written as it stands, once. Every other "
        "dealt phrase remains a subject to write to, never words to copy.\n"
        "Where the profile lists small likes, dislikes or an old wound, at "
        "most ONE memory may be the day such a thing was earned — and only "
        "where the dealt facts allow it.\n"
        "THE MEMORIES RELATE TO THE LIFE THE PROFILE SHOWS -- its goals "
        "and its secret. Where the 'secret' names a deed, one long-term "
        "memory is the doing of it, carrying the same particulars the secret "
        "carries.\n"
        "THE PROFILE'S 'memories' LIST IS THE DEAL: the first memory is built "
        "from its first entry, the second from its second.\n"
        "A DEAL ENTRY THAT CARRIES 'happened' IS A THING THAT TRULY HAPPENED: "
        "that memory is of it, as this soul lived it, and the people, the "
        "year and the particulars it names stand as given; its `age_at` is "
        "the 'you_were' it is dealt with.\n"
        "THE PROFILE'S 'record' IS THIS LIFE AS THE HOUSE RECORDED IT. No "
        "memory contradicts it, and no birth, death, wedding or loss is told "
        "that it does not hold.\n",
        f"LONG-TERM MEMORIES: exactly {SELF_MEMORIES}, the soul's own.\n",
        # The developer note that stood here (an earlier draft, "four of six
        # memories", "this codebase's oldest measured lesson") shipped INSIDE
        # the prompt and named the very rule it said not to state. One plain
        # line does the job (2026-10-20).
        "HOW OLD THEY WERE is the `age_at` field, and the memory is dated by "
        "it; the sentence may name the age as well, since both come from the "
        "same number.\n",
        "Where the profile gives 'voice', the memories are told in that voice.\n"
        "Where the profile lists 'their_dead', a memory that touches one of them "
        "carries the feeling the profile names for that person, in the plain word "
        "for it, as this soul's nature lets it show.\n",
        "\nReturn STRICTLY a JSON object matching this schema:\n"
        "{\n"
        "  \"long_term_memories\": [\n"
        "    { \"age_at\": <integer: how old they were when it happened, "
        "at least 5 and no more than their age now>, \"the_deed\": "
        "\"<one sentence, first person: the thing done>\", \"perspective\": "
        "\"<five sentences, first person: the same happening as they tell it "
        "to themselves>\", \"importance\": <integer 1-10> }\n"
        "  ]\n"
        "}",
    ]
    return "".join(parts)
'''
OLD['soul._soul_schema_block'] = r'''def _soul_schema_block():
    reactions = ",\n    ".join(f'"{k}": "<string>"' for k in REACTION_KEYS)
    unravel = ",\n    ".join(f'"{k}": "<string>"' for k in UNRAVELLING_KEYS)
    return (
        "Return STRICT JSON and nothing else, exactly this shape:\n"
        "{\n"
        '  "likes": ["<thing>", "<thing>", "<thing>"],\n'
        '  "dislikes": ["<thing>", "<thing>", "<thing>"],\n'
        '  "wound": "<string>",\n'
        '  "identity_question": "<string, FIRST PERSON>",\n'
        '  "public_face": "<string>",\n'
        '  "private_face": "<string>",\n'
        '  "never_would": "<string>",\n'
        '  "voice": "<string, DESCRIBING how they sound. No quoted lines.>",\n'
        '  "reactions": {\n    ' + reactions + "\n  },\n"
        '  "unravelling": {\n    ' + unravel + "\n  }\n"
        "}"
    )
'''
OLD['soul.system_prompt'] = r'''def system_prompt(is_child, year=1066):
    from db import gen_style as gs

    head = (
        f"You are an expert medieval world builder writing the inner life of ONE "
        f"soul in England, {year}. You are given the dice that made them -- their "
        f"traits, their values, their station. Write what those dice FEEL like "
        f"from the inside.\n\n"
    )
    body = "" if is_child else gs.MATURE_CONTENT
    body += gs.AUTHENTIC_PROSE + gs.VALUES_ARE_CANON + gs.BEHAVIOUR_NOT_LINES
    body += gs.ORDINARY_WOUNDS if not is_child else (
        "THIS IS A CHILD. Keep everything innocent: no sex, no politics, no drink, "
        "no violence. Their 'wound' is a child's hurt -- a dead lamb, a mocking "
        "older brother, a mother too busy. Their reactions are a child's: they cry, "
        "they hide, they sulk, they cling, they show off.\n"
    )

    fields = (
        "\nTHE FIELDS:\n"
        "1. likes / dislikes: THREE each, one from each DEALT DOMAIN the "
        "profile gives (LIKE DOMAINS in order, then DISLIKE DOMAINS in "
        "order). Each is ONE OR TWO WORDS naming a THING within its domain "
        "-- a thing a person could point at, eat, drink, play, do, or walk "
        "away from -- and this soul's station, trade and age decide WHICH "
        "thing. Not a feeling, not a sensation, not a quality of a thing: "
        "the thing itself, bare, as they would name it to a friend. The "
        "domain names the kind; you write the thing, in your own words, "
        "never the domain's words. NOT 'honesty' or 'injustice' (those are "
        "values, and they already have them).\n"
        "2. wound: one or two plain sentences.\n"
        "3. identity_question: ONE line, FIRST PERSON, present tense -- the question "
        "about themselves they cannot answer. Where they FALL SHORT of a value, that "
        "gap is usually the question.\n"
        "4. public_face: how they hold themselves when others are watching.\n"
        "5. private_face: who they are alone, or with the one person they trust. It "
        "should COST something to see the difference between these two. Not everyone "
        "is hiding pain -- some are hiding tenderness, or boredom, or how little they "
        "care.\n"
        "6. never_would: the ONE deed this soul will not do, though it would PROFIT "
        "them and though they are asked. This is a line someone could walk up and "
        "try to push them over, and they would refuse and wear the cost. It must be "
        "a thing they hold TO THEIR CREDIT: not a weakness, not a preference, not a "
        "habit, and not a vice dressed as a principle. Even a cruel soul keeps one "
        "thing clean. Find theirs from THEIR OWN dice, station and history, and "
        "make it theirs alone: oath-breaking is every man's line in this age and "
        "therefore nobody's. Reach past it.\n"
        "7. reactions: what they DO in each state. One sentence each. Behaviour only "
        "(see the rule above). 'pressure' is being pushed or cornered; 'shame' is "
        "being caught falling short; 'grief' is loss.\n"
        "8. unravelling: this soul coming apart as their stress climbs. 'strained' is "
        "the early tell nobody would name yet; 'fraying' is the visible crack; "
        "'breaking' is how THIS person shatters -- and people shatter differently. "
        "Some go loud. Some go very quiet. Some simply leave.\n"
        "9. voice: HOW THIS ONE SOUL SOUNDS, in two or three sentences of plain "
        "description -- and NOT A SINGLE QUOTED LINE. Give an actor something to "
        "play: sentence length (do they run on, or stop dead?), what they do with a "
        "question, whether they finish their thoughts, how they fill a silence, the "
        "words they reach for and the ones they never would, a habit of speech that "
        "is theirs (a title repeated, a swallowed ending, a hedge before every "
        "opinion, a bluntness that lands wrong). Their station, age, trade and faith "
        "all live in the mouth: a ploughman and an abbess do not build a sentence "
        "the same way. Write NO example dialogue and NO sample phrases -- a sample "
        "line gets repeated verbatim forever; a described habit gets inhabited "
        "freshly every time. Describe the instrument, never play it.\n\n"
    )
    return head + body + fields + _soul_schema_block()
'''
OLD['whole_soul._head'] = r'''def _head(year, with_memories=True):
    return (
        f"You are an expert medieval world builder writing ONE soul in England, "
        f"{year}, WHOLE.\n"
        "You are given the dice that made them — their traits, their values, "
        "their station, their body, and what they hide. Return everything about "
        "this one person in a single object: how they look and dress, what they "
        "want, what they hide, how they sound, "
        + ("the inner life those dice feel like from inside, and the two "
           "things they remember.\n\n" if with_memories else
           "and the inner life those dice feel like from inside.\n\n")
        + "This is ONE person, not a type. Every field is about THEM.\n\n"
    )
'''
OLD['whole_soul._sheet_rules'] = r'''def _sheet_rules(enrich_rules):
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
    return ("THE OUTWARD SHEET — what the world sees of them:\n"
            + "\n".join(kept))
'''
OLD['whole_soul._inner_rules'] = r'''def _inner_rules(is_child):
    """soul.py's field rules, verbatim, renumbered under their own heading."""
    body = gs.VALUES_ARE_CANON + gs.BEHAVIOUR_NOT_LINES
    body += gs.ORDINARY_WOUNDS if not is_child else (
        "THIS IS A CHILD. Keep everything innocent: no sex, no politics, no "
        "drink, no violence. Their 'wound' is a child's hurt — a dead lamb, a "
        "mocking older brother, a mother too busy. Their reactions are a "
        "child's: they cry, they hide, they sulk, they cling, they show off.\n"
    )
    # soul.system_prompt's own field list, taken from the one place it lives.
    # SLICED FROM soul.py ON PURPOSE — the field rules must not fork from the
    # ones the standalone sheet call uses. But index() on a moved anchor would
    # raise ValueError in the middle of a forge, so check first and name the
    # failure.
    full = _soul.system_prompt(is_child)
    for _anchor in ("\nTHE FIELDS:\n", "Return STRICT JSON"):
        if _anchor not in full:
            raise RuntimeError(
                "whole_soul: soul.system_prompt no longer contains "
                f"{_anchor!r}. The merged prompt slices the inner field "
                "rules out of it; re-point the anchor rather than letting "
                "the two prompts fork.")
    start = full.index("\nTHE FIELDS:\n")
    end = full.index("Return STRICT JSON")
    fields = full[start:end]
    return ("\nTHE INNER LIFE — what it is like to be them:\n"
            + body + fields.replace("\nTHE FIELDS:\n", "", 1))
'''
OLD['whole_soul._memory_rules'] = r'''def _memory_rules(n_memories):
    return (
        "\nTHEIR OWN MEMORIES — exactly "
        f"{n_memories}, the soul's own life.\n"
        "THESE ARE THE ONLY FIELDS WRITTEN AS 'I'. Everything above "
        "describes this soul from the outside; a memory is them "
        "remembering, so it is first person and stays first person — 'I "
        "took', never 'he took' and never their own name. MEASURED: merged "
        "with the sheet and without this line, two of three souls "
        "remembered themselves in the third person.\n"
        + gs.MEMORY_PARTICULARS +
        # THE THREE RULES THE MERGE DROPPED. All three were in the standalone
        # memory prompt and all three are load-bearing: without the first the
        # model copies dealt phrases as words instead of writing to them;
        # without the second every soul remembers the day they acquired a
        # like; without the third a memory turns into a scene with somebody
        # else in it, which is the edge memory we just deleted.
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
        # Past as Deeds (2026-10-19): the deal can now carry what TRULY
        # happened, from the Deed store, and the profile the soul's record.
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
        "reliably had.\n"
    )
'''
OLD['whole_soul._schema'] = r'''def _schema(n_memories):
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
        "\nReturn STRICT JSON and nothing else, exactly this shape — one "
        "object with every key below:\n"
        "{\n"
        '  "goals": ["<goal>", "<goal>", "<goal>"],\n'
        '  "personality_description": "<string>",\n'
        '  "physical_description": "<string>",\n'
        '  "secret": "<string>",\n'
        # NO voice_profile HERE. The outward sheet's one-sentence
        # `voice_profile` and the inner sheet's fuller `voice` are the same
        # field asked twice, and MEASURED (2026-09-03) the model answers one
        # and drops the other: `voice` came back missing in two of three
        # merged calls. The richer `voice` survives and the writer copies it
        # into the voice_profile column, so nothing downstream notices.
        "  " + inner_body
        + ((",\n"
            '  "long_term_memories": [\n'
            '    { "age_at": <integer: how old they were, at least 5 and no more '
            'than their age now>, "the_deed": "<one sentence, first person: the '
            'thing done>", "perspective": "<five sentences, first person: the same '
            'happening as they tell it to themselves>", '
            '"importance": <integer 1-10> }\n'
            "  ]\n") if n_memories else "\n")
        + "}"
    )
'''
OLD['whole_soul.whole_soul_system'] = r'''def whole_soul_system(enrich_rules, *, is_child=False, year=1066, n_memories=2):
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
'''
OLD['player_api._generate_charge_body'] = r'''def _generate_charge_body(f):
    """The charge page in its own call, with the hooks only it may see.
    None when the model is down or answers with nothing -- the chronicle's own
    charge (or the template) stands."""
    if _ai_client is None or os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return None
    facts = _charge_facts(f)
    if not facts:
        return None
    # PROMPT TEXT (orchestrator-owned; see AGENTS.md). No example lines: the
    # model parrots them. The hook is given the WEIGHT of the page because a
    # hook placed last and marked optional is the first thing a cautious model
    # drops -- that is how this page went flat.
    system = (
        f"You write the last page of a chronicle that presents a new lord to their "
        f"inheritance, in the voice of the year {f.get('year') or 1066}: the page that walks "
        "the lord into the game. Write in the SECOND PERSON ('you', 'your'), in the concrete "
        "speech of the age.\n\n"
        + _TELL_IT_STRAIGHT +
        "THE PAGE: the lord is walking now to a sitting of their council. Name the room, who "
        "takes the chair, who waits at the board and the matter before them; name the hour "
        "only if the facts give one. Then set down plainly every further fact of the house "
        "the facts list after the board, in the word that fits it, beside the person it "
        "belongs to and where that person sits. That is the hook of the page: give it the weight of the page, never a "
        "closing aside, and let the page end on it.\n\n"
        "IRON RULES:\n"
        "1. Use ONLY the facts given. Invent NOTHING: no names, schemes, plots, deeds, "
        "glances, words spoken, histories or feelings that are not given.\n"
        "2. Never state how the lord feels about anyone. You may state how others regard the "
        "lord, but only where the facts say so.\n"
        "3. An affair kept close is known to the lord and to that one soul alone: nobody else "
        "in the room may be shown to know it or to react to it.\n"
        "4. 2-3 sentences. No heading, no lists, prose only."
    )
    try:
        # THIS LANE SITS IN WORLD-GEN'S CRITICAL PATH (pregenerate_intro), so a
        # stalled llama must cost it one short wait, not the SDK's default two
        # retries on top of a 45 s timeout (~135 s, and _build_intro_slides can
        # run twice). The real client is an openai.OpenAI, which has
        # with_options; a test double without it is called as it always was.
        _cl = _ai_client
        _wo = getattr(_cl, "with_options", None)
        if callable(_wo):
            _cl = _wo(max_retries=0, timeout=30.0)
        resp = _cl.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": "FACTS:\n" + facts}],
            # The spotlight lane's budget, for the spotlight lane's reason: a
            # cap is not a target, and a reasoning completion needs the room.
            temperature=0.7, timeout=30.0, max_tokens=900,
            extra_body={"thinking_budget_tokens": 0})
        from llm_util import prose_or_none
        raw = prose_or_none(resp.choices[0].message, "intro[charge]")
        return (raw.strip().strip('"').strip() or None) if raw else None
    except Exception as e:
        print(f"[intro] charge prose failed: {e}")
        return None
'''
OLD['player_api._intro_prompt'] = r'''def _intro_prompt(f):
    slide_list = ", ".join(f"{k} ({h})" for k, h in _LLM_SLIDES)
    system = (
        f"You write the opening pages that present a new lord to their inheritance, in the voice "
        f"of the year {f['year']}. Write in the SECOND PERSON ('you', 'your'), in the concrete "
        "speech of the age.\n\n"
        # "a literate and austere voice ... grounded and plain, no purple excess"
        # stood here. Austere and literate are decorum cues to a safety-tuned
        # model, and "no purple excess" is a ban that names the thing it bans.
        # This lane gets the style governor and NOT the frankness licence: the
        # dossier deliberately withholds the lord's secrets and lovers, so a
        # licence with no facts under it invites the model to invent the scandal
        # it was told it may write (the bug commit 57803b0 paid for). The rule
        # below is therefore tied hard to the dossier.
        + _TELL_IT_STRAIGHT +
        "IRON RULES:\n"
        "1. Use ONLY the facts in the DOSSIER below. Invent NOTHING — no names, no kin, no battles, "
        "no events, no places, no titles, and no feelings that are not given.\n"
        "2. If a fact is not in the dossier, do not mention it. Omit rather than guess.\n"
        "3. Never state how the lord feels about anyone. You may state how others regard the lord, "
        "but only where the dossier says so.\n"
        "4. Your Ambitions are known to you alone; you may allude to them, and "
        "never tie any other named soul to them.\n"
        "5. The FAITH facts are given so you can frame what the lord's faith makes "
        "of a thing. They are NOT a slide: another hand writes the faith page. Do "
        "not summarise the faith, its gods, its feasts or its rules for their own "
        "sake.\n"
        # 2-4 was read as an overflow guard; the client contradicts that. The
        # slide scrolls (IntroSlideshow.ts: "the whole slide scrolls"), and the
        # typewriter normalises to ~90 ticks whatever the length
        # (step = text.length / 90), so a longer body reveals faster per tick and
        # takes the same time on screen. The cap was buying nothing and costing
        # room: compressing an ugly fact into a clause IS the euphemism.
        "6. Each slide body is 2-3 sentences. Do not repeat the heading inside the "
        "body.\n\n"
        "Return STRICT JSON and nothing else: "
        '{"slides":[{"key":"...","heading":"...","body":"..."}]}. '
        f"Produce EXACTLY these slides, in this order: {slide_list}."
    )
    user = (
        "DOSSIER — every fact you may use:\n" + _intro_fact_block(f) + "\n\n"
        "SLIDE GUIDANCE:\n"
        "- realm: the land you hold and where it sits, its wealth, what the county's record holds, your liege, your neighbours.\n"
        "- you: who you are — name, age, station, house — and a portrait of your nature drawn "
        "from the traits: how such a man or woman carries themselves, what the hall sees of "
        "them. Weave the traits into the portrait; do not recite them as a list.\n"
        "- charge: a short close, and the ONE slide that looks forward. Name "
        "THE COUNCIL SITTING THIS MORNING plainly — the room, who takes the "
        "chair, and the matter before it — because the lord walks into that "
        "meeting the moment these pages end. Close on their waiting, not on "
        "abstractions about duty."
    )
    return system, user
'''
OLD['player_api._generate_spotlight_body'] = r'''def _generate_spotlight_body(facts, aspect="kin"):
    if _ai_client is None or os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return None
    try:
        if aspect == "self":
            # The secret rides in the FACTS (_spotlight_self_facts), so the
            # clause is added only when the facts carry one: a soul with no
            # secret is given no licence to invent a scandal (57803b0).
            _has_secret = "YOUR OWN SECRET" in facts
            system = (
                "You are the chronicler, opening the page that presents a new lord to their own "
                f"inheritance — this page is the lord THEMSELVES. Write {'2-4' if _has_secret else '2-3'} "
                "sentences of grounded, "
                "plain medieval-chronicle prose in the SECOND PERSON ('you', 'your'): who you are, "
                "your name, age, station and house woven in naturally; a portrait of your nature "
                "and how the hall sees you — weave the traits and the flesh into the portrait, "
                "never recite them as a list. You may name the small things that please or vex "
                "you as the private texture of the man or woman. Ambitions you may ALLUDE to in a "
                "closing clause, never recite. Work only from the facts given; invent no names, "
                "deeds, kin, places or events. No headings, no lists, prose only."
                + (" YOUR OWN SECRET is among the facts, and this page tells it, after the "
                   "portrait: say it plainly in the second person, as the fact it is, naming "
                   "the person, the deed and the time exactly as the facts give them, in the "
                   "word that house would use for the deed, in two sentences at most. It is "
                   "what you carry that the hall does not know. Say nothing about it beyond "
                   "what the facts state, and give the lord no other scandal."
                   if _has_secret else "")
            )
        elif _BABE_FACT in facts:
            # The kin chronicler below is told to close on "what dealing with
            # them will take" and to read the facts as a shrewd counsellor
            # would. Point it at a one-year-old and it obliges: a temper, a
            # rival, and the vigilance of a guard. A babe gets its own writer,
            # forbidden the whole vocabulary of character.
            system = (
                "You are the chronicler, noting a babe in arms in a new lord's house. Write 1-2 "
                "sentences of grounded, plain medieval-chronicle prose in the SECOND PERSON about "
                "this child. A child this young has no nature, no will, no friends, no enemies and "
                "no deeds — write only about their PLACE: whose blood they carry, that they are "
                "small and newly come, and what the house may hope of them in the years ahead. "
                "Never give them a temper, an appetite, a virtue or a fault; never weigh what "
                "dealing with them will take or what counsel they might give; never speak of "
                "anyone's regard for anyone. Work only from the facts given; invent no names, "
                "kin, places or events. No headings, no lists, prose only."
            )
        else:
            system = (
            # "the way a shrewd old counsellor would ... where the comfort or the
            # friction lies" stood here. A counsellor is a politic speaker, and
            # comfort/friction is the diplomatic register for a thing better
            # named: it is how "he beat her" becomes "there is friction there".
            # The facts-only rules around it are untouched — this lane still gets
            # no frankness licence, only a plainer way of saying what it is given.
            "You are sketching one soul in a new lord's life for them. Write 2-3 "
            "sentences of concrete prose in the SECOND PERSON, in the speech of the age, about "
            "this person. Work only from the facts given, but do not recite them as a list — say "
            "what this person has come to be in the lord's life, how their nature and their regard "
            "for the lord sit together, and name where they stand with him in the word that "
            "actually fits. Every sentence carries something a person standing there could see, "
            "hear or count. You may draw plain inferences from the facts; invent no names, "
            "deeds, kin, or events not listed, and never state how the lord feels toward them. If "
            "they are a lover, say so with the stated faith-stance. The lord reads the shared "
            "memory and their regard printed word for word beside your prose — do NOT quote or "
            "retell the memory; let what it reveals of them colour your judgement instead. Close "
            "with a plain sense of what dealing with them will take. No headings, no lists, prose "
            "only."
        )
        resp = _ai_client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": "FACTS:\n" + facts}],
            # max_tokens 300 -> 900. THE PAGE NEEDS ~120; the headroom is for a
            # model that reasons anyway. At 300 a thinking completion was
            # GUARANTEED to strand `content` empty — the cap landed mid-thought,
            # so the answer never began. A cap is not a target: a model that
            # does not reason still stops at its own stop token and costs the
            # same, so this is free in the ordinary case and the difference
            # between a page and a failure in the bad one.
            temperature=0.7, timeout=45.0, max_tokens=900,
            extra_body={"thinking_budget_tokens": 0})
        # PROSE, never the thinking — see llm_util.prose_or_none. Returning None
        # here leaves the client's grounded template standing, which is the
        # right failure: plainer, and true.
        from llm_util import prose_or_none
        raw = prose_or_none(resp.choices[0].message, f"spotlight[{aspect}]")
        # `or None`, not a bare strip: a model that answers with nothing but a
        # pair of quotation marks strips to "", and an empty body must read as
        # a FAILURE (the grounded template stands) rather than as a page.
        return (raw.strip().strip('"').strip() or None) if raw else None
    except Exception as e:
        print(f"[intro] spotlight prose failed: {e}")
        return None
'''
OLD['main._individual_adult_system'] = r'''def _individual_adult_system(station="commoner"):
    band = _ADULT_BAND_TEXT[_BAND_OF_STATION.get(station, "commoner")]
    return (
    "You are an expert medieval world builder.\n"
    f"For each of the given character slot profiles ({band['who']}), enrich them by returning their physical appearance, goals, a vocal profile, and a secret.\n\n"
    + MATURE_CONTENT + SECRET_PARTICULARS + AUTHENTIC_PROSE
    + _adult_field_rules(station) +
    "Return STRICTLY a JSON object matching this schema:\n"
    "{\n"
    "  \"goals\": [\"Goal 1\", \"Goal 2\", \"Goal 3\"],\n"
    "  \"personality_description\": \"<string>\",\n"
    "  \"physical_description\": \"<string>\",\n"
    "  \"secret\": \"<string>\",\n"
    "  \"voice_profile\": \"<string>\"\n"
    "}"
)
'''
OLD['main._individual_child_system'] = r'''def _individual_child_system(station="commoner"):
    band = _CHILD_BAND_TEXT[
        "noble" if _BAND_OF_STATION.get(station, "commoner") == "noble" else "commoner"]
    return (
    "You are an expert medieval world builder.\n"
    f"For each of the given character slot profiles ({band['who']}), enrich them by returning their physical appearance, goals, a vocal profile, and a deep secret appropriate for a young child (under 13) in a 1066 medieval setting.\n\n"
    + AUTHENTIC_PROSE
    + _child_field_rules(station) +
    "Return STRICTLY a JSON object matching this schema:\n"
    "{\n"
    "  \"goals\": [\"Goal 1\", \"Goal 2\", \"Goal 3\"],\n"
    "  \"personality_description\": \"<string>\",\n"
    "  \"physical_description\": \"<string>\",\n"
    "  \"secret\": \"<string>\",\n"
    "  \"voice_profile\": \"<string>\"\n"
    "}"
)
'''
OLD['main._BATCH_WRAP'] = r'''_BATCH_WRAP = (
    "\n\nYOU ARE BEING SENT SEVERAL PROFILES AT ONCE. Return ONE JSON object with a "
    "'characters' key holding an ARRAY — one entry per profile you were sent, each "
    "entry being exactly the object described above PLUS an \"id\" field carrying "
    "that profile's own id string, copied verbatim:\n"
    "{ \"characters\": [ { \"id\": \"<the profile's id>\", ...every field above... } ] }\n"
    "Write every profile you were sent. Never merge two souls into one entry, never "
    "invent a soul that was not sent, and never write one soul's kin into another's "
    "memories."
)
'''
OLD['population_engine.old_pe_prompts'] = r'''def old_pe_prompts():
    adult_system_prompt = (
        "You are an expert medieval world builder.\n"
        f"For each of the given character slot profiles, enrich them by returning their physical appearance, goals, a vocal profile, and a secret, appropriate for a {START_DATE.year} medieval setting.\n\n"
        + MATURE_CONTENT + SECRET_PARTICULARS + AUTHENTIC_PROSE
        + ADULT_FIELD_RULES +
        "Return STRICTLY a JSON object with a 'characters' key containing an array of objects mapping slot ID:\n"
        "{\n"
        "  \"characters\": [\n"
        "    {\n"
        "      \"id\": \"<string: character id>\",\n"
        "      \"goals\": [\"Goal 1\", \"Goal 2\", \"Goal 3\"],\n"
        "      \"personality_description\": \"<string>\",\n"
        "      \"physical_description\": \"<string>\",\n"
        "      \"secret\": \"<string — one concrete private fact, with its particulars; about faith ONLY if the profile carries 'secret_faith'>\",\n"
        "      \"voice_profile\": \"<string>\"\n"
        "    },\n"
        "    ...\n"
        "  ]\n"
        "}"
    )

    child_system_prompt = (
        "You are an expert medieval world builder.\n"
        f"For each of the given character slot profiles, enrich them by returning their physical appearance, goals, a vocal profile, and a deep secret appropriate for a young child (under 13) in a {START_DATE.year} medieval setting.\n\n"
        + AUTHENTIC_PROSE
        + CHILD_FIELD_RULES +
        "Return STRICTLY a JSON object with a 'characters' key containing an array of objects mapping slot ID:\n"
        "{\n"
        "  \"characters\": [\n"
        "    {\n"
        "      \"id\": \"<string: character id>\",\n"
        "      \"goals\": [\"Goal 1\", \"Goal 2\", \"Goal 3\"],\n"
        "      \"personality_description\": \"<string>\",\n"
        "      \"physical_description\": \"<string>\",\n"
        "      \"secret\": \"<string — one concrete private fact, with its particulars; about faith ONLY if the profile carries 'secret_faith'>\",\n"
        "      \"voice_profile\": \"<string>\"\n"
        "    },\n"
        "    ...\n"
        "  ]\n"
        "}"
    )

    individual_adult_system = (
        "You are an expert medieval world builder.\n"
        f"Enrich this character slot with physical appearance, goals, a vocal profile, and a secret, for a {START_DATE.year} medieval setting.\n\n"
        + MATURE_CONTENT + SECRET_PARTICULARS + AUTHENTIC_PROSE +
        "Use the exact same rules: 3 trait-consistent goals, plain physical description, and voice. Where the profile carries 'face_flaws', those features are CANON exactly like the physique line: write them into the face in physical_description, plainly and at their full severity.\n"
        + DRESS_BY_STATION + "\n"
        "secret: revolve it around this soul's HIDDEN TRAIT when they have one -- a hidden scandalous ACT (Thief, Adulterer, Murderer, etc.) becomes the grounded story behind the deed, with the PARTICULARS demanded above (who with or to, when, how long, how much); a hidden personality CONDITION (ADHD, Schizoid, etc.) a quieter private struggle. A 'secret_domain' field: the small private secret lives INSIDE that domain, grown from THIS soul's trade, kin or memories -- concrete and human, never empty. The best secrets here are ordinary and human: coin owed, a promise broken, a cowardice nobody saw; a bedding or a crime is never one of them, because the realm deals those as deeds and names them in the profile; nor is another soul's crime. The secret is this soul's own matter, and anyone else in it is named by trade or kinship, never given a name the profile does not hold. Write faith-related secrets ONLY when the profile carries a 'secret_faith' field.\n"
        "voice_profile: one plain sentence on how THIS soul actually speaks in period English (clipped or voluble, blunt or deferential); no modern register.\n"
        "Return STRICTLY a JSON object matching this schema:\n"
        "{\n"
        "  \"goals\": [\"Goal 1\", \"Goal 2\", \"Goal 3\"],\n"
        "  \"personality_description\": \"<string>\",\n"
        "  \"physical_description\": \"<string>\",\n"
        "  \"secret\": \"<string — one concrete private fact, with its particulars; about faith ONLY if the profile carries 'secret_faith'>\",\n"
        "  \"voice_profile\": \"<string>\"\n"
        "}"
    )

    individual_child_system = (
        "You are an expert medieval world builder.\n"
        f"Enrich this character slot with physical appearance, goals, a vocal profile, and a deep secret appropriate for a young child (under 13) in a {START_DATE.year} medieval setting.\n\n"
        + AUTHENTIC_PROSE +
        "Use the exact same rules: 3 childish goals, child personality/physical descriptions, voice, innocent secret. Where the profile carries 'face_flaws', those features are CANON exactly like the physique line: write them into the face in physical_description, plainly and at their full severity. Wholesome and innocent throughout.\n"
        + DRESS_BY_STATION + "\n"
        "Return STRICTLY a JSON object matching this schema:\n"
        "{\n"
        "  \"goals\": [\"Goal 1\", \"Goal 2\", \"Goal 3\"],\n"
        "  \"personality_description\": \"<string>\",\n"
        "  \"physical_description\": \"<string>\",\n"
        "  \"secret\": \"<string — one concrete private fact, with its particulars; about faith ONLY if the profile carries 'secret_faith'>\",\n"
        "  \"voice_profile\": \"<string>\"\n"
        "}"
    )


    return (adult_system_prompt, child_system_prompt,
            individual_adult_system, individual_child_system)

'''
# --- end of the verbatim old sources ---


import main  # noqa: E402
import player_api as pa  # noqa: E402
import prompt_fill  # noqa: E402
from db import account_cover as ac  # noqa: E402
from db import council_cover as cc  # noqa: E402
from db import council_division as cdiv  # noqa: E402
from db import instrument_cover as ic  # noqa: E402
from db import memory_gen as mg  # noqa: E402
from db import population_engine as pe  # noqa: E402
from db import post_engine as post  # noqa: E402
from db import soul as soul_mod  # noqa: E402
from db import whole_soul as ws  # noqa: E402

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {str(detail)[:600]}")


def first_diff(a, b):
    if a == b:
        return ""
    n = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return f"@{n}: old {a[max(0, n - 40):n + 60]!r} / new {b[max(0, n - 40):n + 60]!r}"


def old_ns(module, *keys, extra=None):
    """A copy of the module's live namespace with the OLD source of `keys` exec'd over it."""
    ns = dict(vars(module))
    ns.update(extra or {})
    for k in keys:
        exec(OLD[k], ns)
    return ns


class Cap:
    """A recording fake model client."""

    def __init__(self, content='{"motion": "m", "said": "s", "line": "l", "gist": "g"}'):
        self.calls = []
        self.content = content
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kw):
        self.calls.append(kw)
        msg = SimpleNamespace(content=self.content, reasoning_content="")
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def same_calls(label, old_call, new_call, content=None):
    """old_call/new_call: callables taking a Cap and returning the function's value."""
    ca, cb = (Cap(content) if content else Cap()), (Cap(content) if content else Cap())
    ra, rb = old_call(ca), new_call(cb)
    ok = ca.calls == cb.calls and ra == rb and len(ca.calls) >= 1
    detail = ""
    if not ok:
        if ca.calls and cb.calls:
            for ma, mb in zip(ca.calls[0]["messages"], cb.calls[0]["messages"]):
                if ma != mb:
                    detail = first_diff(ma["content"], mb["content"])
                    break
        detail = detail or f"calls {len(ca.calls)}/{len(cb.calls)} ret {ra!r:.80}/{rb!r:.80}"
    check(label, ok, detail)
    return ok


def same_str(label, a, b):
    check(label, a == b and len(a) > 50, first_diff(a, b) or "empty")


TRAPS = ["{lord}", "{note}", "{year}", "{gist_field_text}", "a {b} and {name} in {x}", "{}", "{ }"]

# ===========================================================================
print("\n=== A  prompt_fill ============================================")
F = prompt_fill.fill
check("A1 fills only the names passed", F("a {x} {y} {z}", x="1", y=2) == "a 1 2 {z}")
check("A2 single pass: a slot value containing another slot is NOT re-filled",
      F("{a}|{b}", a="{b}", b="B") == "{b}|B")
check("A3 JSON braces and spaces are untouched",
      F('{"k": "<{v}>"} { } {1x} {a-b}', v="V") == '{"k": "<V>"} { } {1x} {a-b}')
check("A4 non-strings are str()'d", F("n={n}", n=1066) == "n=1066")

# ===========================================================================
print("\n=== B  the new constants are plain literals with the declared slots ===")
CONSTS = {
    (cdiv, "FORMULATE_MOTION_SYS"): set(),
    (cdiv, "OPEN_SITTING_SYS"): set(),
    (ac, "ACCOUNT_COVER_SYS"): {"letter_parts_rule", "gist_field_text"},
    (cc, "COUNCIL_COVER_SYS"): {"letter_parts_rule"},
    (ic, "INSTRUMENT_COVER_SYS"): {"name", "station", "what", "lord", "regard", "personality",
                                   "letter_purpose", "gist_field_text"},
    (ic, "INSTRUMENT_COVER_BLACKMAIL_SYS"): {"name", "station", "lord", "regard", "personality",
                                             "note", "gist_field_text"},
    (post, "POST_REPLY_SYS"): {"name", "station", "sender_label", "personality", "dossier_note",
                               "letter_parts_rule", "gist_field_text",
                               "answered_gist_field_text", "feelings_text"},
    (post, "POST_REPLY_DOSSIER_NOTE"): set(),
    (mg, "MEMORY_SYS_HEAD"): set(), (mg, "MEMORY_SYS_RULES"): set(),
    (mg, "MEMORY_SYS_COUNT"): {"self_memories"}, (mg, "MEMORY_SYS_AGE_VOICE"): set(),
    (mg, "MEMORY_SYS_SCHEMA"): set(),
    (pe, "ENRICH_BATCH_ADULT_HEAD"): {"year"}, (pe, "ENRICH_BATCH_CHILD_HEAD"): {"year"},
    (pe, "ENRICH_BATCH_SCHEMA"): set(),
    (pe, "ENRICH_ONE_ADULT_HEAD"): {"year"}, (pe, "ENRICH_ONE_ADULT_RULES"): set(),
    (pe, "ENRICH_ONE_ADULT_SECRET_VOICE"): set(), (pe, "ENRICH_ONE_CHILD_HEAD"): {"year"},
    (pe, "ENRICH_ONE_CHILD_RULES"): set(), (pe, "ENRICH_ONE_SCHEMA"): set(),
    (soul_mod, "SOUL_SYS_HEAD"): {"year"}, (soul_mod, "SOUL_CHILD_NOTE"): set(),
    (soul_mod, "SOUL_FIELDS"): set(), (soul_mod, "SOUL_SCHEMA"): {"reactions", "unravelling"},
    (ws, "WHOLE_SOUL_HEAD"): {"year"}, (ws, "WHOLE_SOUL_HEAD_NO_MEMORIES"): {"year"},
    (ws, "WHOLE_SOUL_SHEET_HEADING"): set(), (ws, "WHOLE_SOUL_INNER_HEADING"): set(),
    (ws, "WHOLE_SOUL_CHILD_NOTE"): set(), (ws, "WHOLE_SOUL_MEMORY_OPEN"): {"n_memories"},
    (ws, "WHOLE_SOUL_MEMORY_RULES"): set(), (ws, "WHOLE_SOUL_SCHEMA_HEAD"): set(),
    (ws, "WHOLE_SOUL_SCHEMA_MEMORIES"): set(),
    (pa, "INTRO_CHARGE_SYS"): {"year", "tell_it_straight"},
    (pa, "INTRO_SLIDES_SYS"): {"year", "tell_it_straight", "slide_list"},
    (pa, "INTRO_SLIDES_USER"): {"dossier"},
    (pa, "SPOTLIGHT_SELF_SYS"): {"sentence_range"}, (pa, "SPOTLIGHT_SELF_SECRET_CLAUSE"): set(),
    (pa, "SPOTLIGHT_BABE_SYS"): set(), (pa, "SPOTLIGHT_SOUL_SYS"): set(),
    (main, "ONDEMAND_ADULT_SYS_HEAD"): {"who"}, (main, "ONDEMAND_CHILD_SYS_HEAD"): {"who"},
    (main, "ONDEMAND_ONE_SCHEMA"): set(), (main, "ONDEMAND_BATCH_WRAP"): set(),
}
_SLOT_RX = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_srcs = {}
for (mod, name), slots in CONSTS.items():
    src = _srcs.setdefault(mod, open(mod.__file__, encoding="utf-8").read())
    node = next((n for n in ast.parse(src).body if isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", None) == name), None)
    lit = node is not None and isinstance(node.value, ast.Constant) \
        and isinstance(node.value.value, str)
    val = getattr(mod, name, None)
    got = set(_SLOT_RX.findall(val)) if isinstance(val, str) else None
    check(f"B {mod.__name__}.{name}: plain literal, slots {sorted(slots)}",
          lit and isinstance(val, str) and got == slots,
          f"literal={lit} slots={got}")
    if isinstance(val, str):
        check(f"B {name}: no edge whitespace (the editor refuses an edit that changes it)",
              val == val.strip(), repr(val[:20]) + "..." + repr(val[-20:]))

# ===========================================================================
print("\n=== C  council_division ========================================")
ns = old_ns(cdiv, "council_division.propose_motion", "council_division.open_sitting")
for chair in ("Otho", "Lady {x}"):
    for matter in (None, "", "the bridge is down {motion}"):
        for hist in (None, [], ["line one", "line two {y}"] * 6):
            for decided in ((), ["a"], ("a", "b" * 300)):
                for slot in (None, 2):
                    for eff in ("", "ten men {z}"):
                        a = ns["propose_motion"]
                        same_calls(f"C1 propose_motion {chair!r}/{matter!r}/{len(hist or [])}/"
                                   f"{len(decided)}/{slot}/{bool(eff)}",
                                   lambda c: a(c, chair, matter, hist, decided, slot,
                                               effect_facts=eff),
                                   lambda c: cdiv.propose_motion(c, chair, matter, hist, decided,
                                                                 slot, effect_facts=eff))
for chair in ({}, {"name": "Otho"}, {"name": "Otho", "voice_profile": "curt", "personality_description": "{w}"}):
    for matter in (None, "the bridge"):
        for hon in ("my lord", "", "Sire {x}"):
            for slot in (None, 1):
                same_calls(f"C2 open_sitting {chair}/{matter}/{hon}/{slot}",
                           lambda c: ns["open_sitting"](c, chair, matter, hon, slot),
                           lambda c: cdiv.open_sitting(c, chair, matter, hon, slot))

# ===========================================================================
print("\n=== D  account_cover / council_cover (memoised) =================")
for mod, key, const in ((ac, "account_cover._system", "ACCOUNT_COVER_SYS"),
                        (cc, "council_cover._system", "COUNCIL_COVER_SYS")):
    ns = old_ns(mod, key)
    ns["_SYS"] = None
    mod._SYS = None
    a, b = ns["_system"](), mod._system()
    same_str(f"D1 {mod.__name__}._system", a, b)
    check(f"D2 {mod.__name__} stays memoised", mod._system() is b)
    orig = getattr(mod, const)
    setattr(mod, const, orig.replace("1066", "1067", 1))
    mod._SYS = None
    check(f"D3 {mod.__name__}: an edited template reaches the next call once _SYS is reset",
          "1067" in mod._system() and "1066" not in mod._system().split("\n")[0])
    setattr(mod, const, orig)
    mod._SYS = None
    check(f"D4 {mod.__name__}: restoring the template restores the prompt", mod._system() == a)

# ===========================================================================
print("\n=== E  instrument_cover =========================================")
ns = old_ns(ic, "instrument_cover._blackmail_prompts", "instrument_cover._ask")
for kind in ("peace_offer", "writ", "blackmail_demand", "blackmail_reply"):
    for station in ("", "Count of {x}"):
        for pers in ("", "stern", "{lord} {gist_field_text}"):
            for thread in ("", "an earlier letter"):
                for aw in (None, "", "pay what is asked"):
                    snap = {"name": "Aldric", "station": station, "what": "a writ of {y}",
                            "lord": "Lord {z}", "regard": "he holds you dear",
                            "personality": pers, "seal": "the terms {w}", "kind": kind,
                            "thread": thread, "iid": "i1", "answer_words": aw}
                    same_calls(f"E1 _ask {kind}/{station!r}/{pers!r}/{bool(thread)}/{aw!r}",
                               lambda c: ns["_ask"](c, dict(snap)),
                               lambda c: ic._ask(c, dict(snap)))
                    if kind.startswith("blackmail"):
                        check(f"E2 _blackmail_prompts {kind}/{station!r}/{pers!r}/{aw!r}",
                              ns["_blackmail_prompts"](dict(snap)) == ic._blackmail_prompts(dict(snap)))

# ===========================================================================
print("\n=== F  post_engine._llm_reply ===================================")
ns = old_ns(post, "post_engine._llm_reply")
J = ('{"no_reply": false, "greeting": "g", "body": "b", "closing": "c", '
     '"gist": "x", "answered_gist": "y", "feelings": []}')
for station in ("", "Reeve {x}"):
    for dossier in ("", "You know them {well}"):
        for thread in ("", "earlier"):
            for made in (None, [], ["a", "b {c}"]):
                for visit in (None, ["v1"], ["v1", "v2"]):
                    for pers in ("sly", "{name}"):
                        snap = {"name": "Edda", "station": station, "sender_label": "your {lord}",
                                "personality": pers, "dossier": dossier, "thread": thread,
                                "body": "Come to {me}.", "made_known": made, "visit": visit}
                        same_calls(f"F _llm_reply {station!r}/{bool(dossier)}/{bool(thread)}/"
                                   f"{made}/{visit}/{pers!r}",
                                   lambda c: ns["_llm_reply"](c, dict(snap)),
                                   lambda c: post._llm_reply(c, dict(snap)), content=J)

# ===========================================================================
print("\n=== G  memory_gen.memory_system_prompt ==========================")
ns = old_ns(mg, "memory_gen.memory_system_prompt")
for n in (0, 1, 2, 3, 6):
    mg.SELF_MEMORIES = n
    ns["SELF_MEMORIES"] = n
    same_str(f"G memory_system_prompt SELF_MEMORIES={n}", ns["memory_system_prompt"](),
             mg.memory_system_prompt())
mg.SELF_MEMORIES = 2

# ===========================================================================
print("\n=== H  population_engine enrichment prompts =====================")
ns = old_ns(pe, "population_engine.old_pe_prompts")
for yr in (1066, 1050, 1100):
    pe.START_DATE = datetime.date(yr, 1, 1)
    ns["START_DATE"] = pe.START_DATE
    o = ns["old_pe_prompts"]()
    n = (pe._build_system_prompt(False), pe._build_system_prompt(True),
         pe._build_individual_system_prompt(False), pe._build_individual_system_prompt(True))
    for label, x, y in zip(("batch adult", "batch child", "one adult", "one child"), o, n):
        same_str(f"H {label} year={yr}", x, y)
pe.START_DATE = datetime.date(1066, 1, 1)

# ===========================================================================
print("\n=== I  soul.system_prompt / whole_soul ==========================")
ns_soul = old_ns(soul_mod, "soul.system_prompt", "soul._soul_schema_block")
same_str("I1 _soul_schema_block", ns_soul["_soul_schema_block"](), soul_mod._soul_schema_block())
for child in (False, True):
    for yr in (1066, 1050, 1100, "1066"):
        same_str(f"I2 soul.system_prompt child={child} year={yr}",
                 ns_soul["system_prompt"](child, yr), soul_mod.system_prompt(child, yr))
    same_str(f"I2 soul.system_prompt child={child} default year",
             ns_soul["system_prompt"](child), soul_mod.system_prompt(child))

old_soul = SimpleNamespace(system_prompt=ns_soul["system_prompt"],
                           _soul_schema_block=ns_soul["_soul_schema_block"],
                           user_prompt=soul_mod.user_prompt)
ns_ws = old_ns(ws, "whole_soul._head", "whole_soul._sheet_rules", "whole_soul._inner_rules",
               "whole_soul._memory_rules", "whole_soul._schema", "whole_soul.whole_soul_system",
               extra={"_soul": old_soul})
for yr in (1066, 1050):
    for wm in (True, False):
        same_str(f"I3 _head {yr}/{wm}", ns_ws["_head"](yr, wm), ws._head(yr, wm))
for child in (False, True):
    same_str(f"I4 _inner_rules child={child}", ns_ws["_inner_rules"](child), ws._inner_rules(child))
for n in (0, 1, 2, 3):
    same_str(f"I5 _memory_rules {n}", ns_ws["_memory_rules"](n), ws._memory_rules(n)) if n else None
    check(f"I6 _schema {n}", ns_ws["_schema"](n) == ws._schema(n), first_diff(ns_ws["_schema"](n), ws._schema(n)))
RULES = {
    False: [pe.ADULT_FIELD_RULES] + [main._adult_field_rules(s) for s in ("noble", "commoner", "officer")],
    True: [pe.CHILD_FIELD_RULES] + [main._child_field_rules(s) for s in ("noble", "commoner")],
}
for child, rules in RULES.items():
    for ri, r in enumerate(rules):
        check(f"I7 _sheet_rules child={child} rules#{ri}",
              ns_ws["_sheet_rules"](r) == ws._sheet_rules(r))
        for yr in (1066, 1050, 1100):
            for n in (0, 1, 2, 3):
                a = ns_ws["whole_soul_system"](r, is_child=child, year=yr, n_memories=n)
                b = ws.whole_soul_system(r, is_child=child, year=yr, n_memories=n)
                check(f"I8 whole_soul_system child={child} rules#{ri} year={yr} n={n}",
                      a == b and len(a) > 3000, first_diff(a, b))
# the callers' own kwarg shapes
for child in (False, True):
    r = RULES[child][0]
    check(f"I9 whole_soul_system caller shape (rules, is_child=, year=) child={child}",
          ns_ws["whole_soul_system"](r, is_child=child, year=1066)
          == ws.whole_soul_system(r, is_child=child, year=1066))
# whole_soul no longer slices soul.system_prompt's output on text anchors
check("I10 whole_soul._inner_rules does not call soul.system_prompt any more",
      "_soul.system_prompt" not in inspect.getsource(ws._inner_rules)
      and "index(" not in inspect.getsource(ws._inner_rules))
_orig_fields = soul_mod.SOUL_FIELDS
soul_mod.SOUL_FIELDS = "1. likes: whatever the author writes"
check("I11 an edit to SOUL_FIELDS reaches both prompts, no raise",
      "whatever the author writes" in ws._inner_rules(False)
      and "whatever the author writes" in soul_mod.system_prompt(False))
soul_mod.SOUL_FIELDS = _orig_fields

# ===========================================================================
print("\n=== J  player_api charge / intro / spotlight ====================")
_save = (pa._ai_client, pa._charge_facts, pa._intro_fact_block)
_no_llm = os.environ.get("SOVEREIGN_NO_LLM")
os.environ["SOVEREIGN_NO_LLM"] = "0"       # these lanes return None under NO_LLM=1
pa._charge_facts = lambda f: "FACTS about {year} and {tell_it_straight}"
pa._intro_fact_block = lambda f: "the dossier {slide_list} {year}"
fake = Cap(content="A page of plain prose about the lord.")
pa._ai_client = fake
ns_pa = old_ns(pa, "player_api._generate_charge_body", "player_api._intro_prompt",
               "player_api._generate_spotlight_body")
for yr in (None, 0, 1066, 1100):
    f = {"year": yr}
    same_calls(f"J1 _generate_charge_body year={yr}",
               lambda c: (setattr(pa, "_ai_client", c), ns_pa.update(_ai_client=c),
                          ns_pa["_generate_charge_body"](f))[2],
               lambda c: (setattr(pa, "_ai_client", c), pa._generate_charge_body(f))[1])
for yr in (1066, 1100, "1066"):
    f = {"year": yr}
    check(f"J2 _intro_prompt year={yr}", ns_pa["_intro_prompt"](f) == pa._intro_prompt(f),
          first_diff(ns_pa["_intro_prompt"](f)[0], pa._intro_prompt(f)[0]))
for aspect, facts in (("self", "plain facts"), ("self", "YOUR OWN SECRET: a {thing}"),
                      ("kin", pa._BABE_FACT + " a child"), ("kin", "ordinary facts {x}"),
                      ("bond", "ordinary facts"), ("self", pa._BABE_FACT)):
    same_calls(f"J3 _generate_spotlight_body {aspect}/{facts[:20]!r}",
               lambda c: (setattr(pa, "_ai_client", c), ns_pa.update(_ai_client=c),
                          ns_pa["_generate_spotlight_body"](facts, aspect))[2],
               lambda c: (setattr(pa, "_ai_client", c), pa._generate_spotlight_body(facts, aspect))[1])
pa._ai_client, pa._charge_facts, pa._intro_fact_block = _save
if _no_llm is None:
    os.environ.pop("SOVEREIGN_NO_LLM", None)
else:
    os.environ["SOVEREIGN_NO_LLM"] = _no_llm

# ===========================================================================
print("\n=== K  main.py on-demand enrichment prompts =====================")
ns_m = old_ns(main, "main._individual_adult_system", "main._individual_child_system",
              "main._BATCH_WRAP")
stations = sorted(set(main._BAND_OF_STATION) | {"commoner", "noble", "officer", "nobody-knows"})
for st in stations:
    same_str(f"K1 _individual_adult_system({st!r})", ns_m["_individual_adult_system"](st),
             main._individual_adult_system(st))
    same_str(f"K2 _individual_child_system({st!r})", ns_m["_individual_child_system"](st),
             main._individual_child_system(st))
same_str("K3 the batch wrap (code adds its leading blank line)", ns_m["_BATCH_WRAP"],
         "\n\n" + main.ONDEMAND_BATCH_WRAP)
same_str("K4 default station", ns_m["_individual_adult_system"](), main._individual_adult_system())

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
