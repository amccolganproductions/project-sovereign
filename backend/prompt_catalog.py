"""Project Sovereign — Prompt Systems Catalog & Engine.

Central registry for inspecting, editing, hot-reloading, and previewing ALL prompt systems
in Project Sovereign.
"""

import ast
import importlib
import json
import os
import re
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Formatting & AST helpers
# ---------------------------------------------------------------------------

def format_code_string(text: str, indent: str = "    ") -> str:
    """Format string cleanly in the codebase house style: wrapped at ~79 columns
    in double quotes, paragraph blank lines kept on the last piece of each unit,
    with an ast.literal_eval exact-preservation guarantee.
    """
    if not text:
        return '""'

    raw_units = re.findall(r"[^\n]*\n*", text)
    units = raw_units[:-1] if raw_units and raw_units[-1] == "" else raw_units
    if not units:
        return '""'

    pieces: List[str] = []

    for unit in units:
        chunks = [c for c in re.split(r"(?<= )", unit) if c]
        if not chunks:
            continue

        current = ""
        for chunk in chunks:
            if not current:
                current = chunk
            else:
                candidate = current + chunk
                if len(indent) + len(json.dumps(candidate, ensure_ascii=False)) <= 79:
                    current = candidate
                else:
                    pieces.append(current)
                    current = chunk
        if current:
            pieces.append(current)

    if not pieces:
        return '""'
    if len(pieces) == 1:
        return json.dumps(pieces[0], ensure_ascii=False)

    out = ["("]
    for p in pieces:
        out.append(f"{indent}{json.dumps(p, ensure_ascii=False)}")
    out.append(")")
    return "\n".join(out)


def _split_lines_keep(source: str) -> List[str]:
    """Split on exactly the line breaks `ast` counts (\\r\\n, \\r, \\n) - NOT
    str.splitlines, which also splits on \\x0c, \\u2028 and friends."""
    return re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+", source)


def _char_offset(lines: List[str], lineno: int, byte_col: int) -> int:
    """ast gives (1-based line, UTF-8 BYTE column); turn it into an index into
    the str the file was read as (the files carry em dashes)."""
    prefix = sum(len(l) for l in lines[:lineno - 1])
    return prefix + len(lines[lineno - 1].encode("utf-8")[:byte_col].decode("utf-8"))


def replace_constant_in_source(source: str, var_name: str, new_value: str,
                               verbatim: Optional[str] = None,
                               span_out: Optional[list] = None) -> str:
    """Return `source` with the module-level `var_name = <string literal>`
    rewritten to hold `new_value`, every other character untouched. The new text
    is written in the file's own newline style. Raises ValueError when the
    constant is missing or is not a plain string literal (a constant composed
    from other names would be flattened by a rewrite, silently cutting it off
    from the parts it is built of)."""
    tree = ast.parse(source)
    node = None
    for n in tree.body:
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name) and t.id == var_name:
                    node = n          # the last definition is the one that wins
    if node is None:
        raise ValueError(f"Constant '{var_name}' not found")
    try:
        old_val = ast.literal_eval(node.value)
    except Exception:
        old_val = None
    if not isinstance(old_val, str):
        raise ValueError(
            f"'{var_name}' is built from code (other constants joined), not one "
            f"plain string - saving would flatten it. Edit it by hand for now.")

    lines = _split_lines_keep(source)
    tgt = next(t for t in node.targets if isinstance(t, ast.Name) and t.id == var_name)
    tgt_end = _char_offset(lines, tgt.end_lineno, tgt.end_col_offset)
    eq = source.find("=", tgt_end)
    if eq == -1 or eq >= _char_offset(lines, node.end_lineno, node.end_col_offset):
        raise ValueError(f"Could not find '=' for {var_name}")
    start = eq + 1
    end = _char_offset(lines, node.end_lineno, node.end_col_offset)

    first = lines[node.lineno - 1]
    if first.endswith("\r\n"):
        nl = "\r\n"
    elif first.endswith("\n") or first.endswith("\r"):
        nl = first[-1]
    else:
        nl = "\r\n" if source.count("\r\n") > source.count("\n") - source.count("\r\n") else "\n"

    if span_out is not None:
        span_out.append(source[start:end])     # the text after '=' as it stood
    if verbatim is not None:
        new_source = source[:start] + verbatim + source[end:]
    else:
        val_str = format_code_string(new_value).replace("\n", nl)
        new_source = source[:start] + " " + val_str + source[end:]

    # Prove it before anything is written: the file still parses, and the
    # constant reads back as exactly what was asked for.
    check = None
    for n in ast.parse(new_source).body:
        if isinstance(n, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == var_name for t in n.targets):
            check = n
    if check is None or ast.literal_eval(check.value) != new_value:
        raise ValueError(f"Round-trip check failed for '{var_name}'; nothing written")
    return new_source


# (file, constant) -> (value, its source text after '=') as it stood before the
# first save this session: saving that value again (a revert) puts the author's
# own layout back byte for byte instead of the house-style rewrap.
_ORIGINAL_SPANS: Dict[Tuple[str, str], Tuple[str, str]] = {}


def update_constant_in_file(file_path: str, var_name: str, new_value: str) -> None:
    """Rewrite one module-level string constant in place. The file is re-read on
    every call (two tabs of one file saved back to back never clobber each
    other), only the constant's own span changes, and the file keeps its own
    newline style (newline="" both ways: no translation)."""
    with open(file_path, "r", encoding="utf-8", newline="") as f:
        source = f.read()
    key = (os.path.normcase(os.path.abspath(file_path)), var_name)
    orig = _ORIGINAL_SPANS.get(key)
    verbatim = orig[1] if orig is not None and orig[0] == new_value else None
    span = []
    new_source = replace_constant_in_source(source, var_name, new_value,
                                            verbatim=verbatim, span_out=span)
    if orig is None and span:
        _cur = None
        for n in ast.parse(source).body:
            if isinstance(n, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == var_name for t in n.targets):
                _cur = n
        if _cur is not None:
            _ORIGINAL_SPANS[key] = (ast.literal_eval(_cur.value), span[0])
    if new_source == source:
        return
    tmp = file_path + ".tmp-promptsave"
    with open(tmp, "w", encoding="utf-8", newline="") as out_f:
        out_f.write(new_source)
    os.replace(tmp, file_path)


# ---------------------------------------------------------------------------
# Catalog Metadata
#
# A system declares its tabs; a tab is one module-level constant:
#   {id, name, desc, module, const, slots?, rebind?, readonly?, note?, args?}
#   module   importable name ("db.fade_scene"); the file written is its __file__
#   const    the constant's name in that module (None: no constant exists yet)
#   slots    {identifier} tokens the builder fills; an edit may not drop or add one
#   rebind   names (HOOKS below) of the stale copies / derived values to refresh
#            after a save - there is NEVER an importlib.reload (a reload of a
#            stateful module wipes live state)
#   readonly saving a changed value is refused; `note` says why (shown to the author)
#   args     for a readonly tab whose const is a function: sample call arguments
# ---------------------------------------------------------------------------

_PREVIEW_LOCK = threading.Lock()

# dialogue tab id -> the constant name main.py also holds a copy of
_DLG_LEAF_TABS = (
    ("critical", "DLG_STATIC_CRITICAL"),
    ("rules_head", "DLG_STATIC_RULES_HEAD"),
    ("council_rule", "DLG_COUNCIL_RULE"),
    ("rules_tail", "DLG_STATIC_RULES_TAIL"),
    ("schema_head", "DLG_STATIC_SCHEMA_HEAD"),
    ("council_vote_key", "DLG_COUNCIL_VOTE_KEY"),
    ("schema_tail", "DLG_STATIC_SCHEMA_TAIL"),
)

_LATER = "lifted into an editable constant in a later phase"


def _t(tab_id, name, desc, module, const, **kw):
    tab = {"id": tab_id, "name": name, "desc": desc, "module": module, "const": const}
    tab.update(kw)
    return tab


SYSTEMS_CATALOG = [
    {
        "id": "dialogue",
        "name": "Parley Dialogue Engine",
        "category": "Dialogue & talk",
        "icon": "🗣️",
        "status": "active",
        "status_label": "Active (Every Parley Turn)",
        "status_note": "Core simulation engine: generates speech, internal thoughts, physical stage beats, and structured NPC acts.",
        "description": "The flagship 1066 NPC dialogue engine: persona framing, speech register, physical beats, and structured acts.",
        "target_file": "backend/dialogue_prompts.py",
        "json_mode": True,
        "tabs": [
            _t("critical", "Persona Preamble", "Opening statement framing the simulation: role-playing one real soul in 1066.",
               "dialogue_prompts", "DLG_STATIC_CRITICAL", rebind=("dialogue_derived",)),
            _t("rules_head", "Actor Rules (first part)", "Behavioral rules governing speech, register, body facts, and initiative, up to the council rule.",
               "dialogue_prompts", "DLG_STATIC_RULES_HEAD", rebind=("dialogue_derived",)),
            _t("council_rule", "Council Rule (7e)", "Rule 7e spliced into the prompt only during formal council division debates.",
               "dialogue_prompts", "DLG_COUNCIL_RULE", rebind=("dialogue_derived",)),
            _t("rules_tail", "Actor Rules (second part)", "The rules after the council rule (8 onward).",
               "dialogue_prompts", "DLG_STATIC_RULES_TAIL", rebind=("dialogue_derived",)),
            _t("schema_head", "Output Schema (first part)", "JSON output specification and definitions of the available deeds and acts, up to the vote key.",
               "dialogue_prompts", "DLG_STATIC_SCHEMA_HEAD", rebind=("dialogue_derived",)),
            _t("council_vote_key", "Council Vote Key", "Vote key inserted into the JSON schema only when a motion is before a council.",
               "dialogue_prompts", "DLG_COUNCIL_VOTE_KEY", rebind=("dialogue_derived",)),
            _t("schema_tail", "Output Schema (second part)", "The schema from the note_to_self key to the end.",
               "dialogue_prompts", "DLG_STATIC_SCHEMA_TAIL", rebind=("dialogue_derived",)),
        ]
    },
    {
        "id": "bidding",
        "name": "Conversational Bidding",
        "category": "Dialogue & talk",
        "icon": "⚡",
        "status": "active",
        "status_label": "Active (Every Parley Beat)",
        "status_note": "Evaluates room urgency (0-100), interrupt thresholds, attention states, and pass/speak choices for all present souls.",
        "description": "Evaluates conversational urgency (0-10), interrupt triggers, attention states, and internal motives for all present NPCs.",
        "target_file": "backend/bidding_prompts.py",
        "json_mode": True,
        "tabs": [
            _t("preamble", "Preamble & Task", "Role of the Narrative Director evaluating room bids.",
               "bidding_prompts", "BID_PREAMBLE", rebind=("bidding_derived",)),
            _t("mechanics", "Attention Mechanics", "Rules for active vs passive listeners, direct address, station, and intrusions.",
               "bidding_prompts", "BID_MECHANICS", rebind=("bidding_derived",)),
            _t("scoring", "0–10 Scoring Scale", "Definitions of bid urgency: 10 cuts in immediately, 8-9 strong want, 4-7 active, 0 pass.",
               "bidding_prompts", "BID_SCORING_RULES", rebind=("bidding_derived",)),
            _t("schema", "Output Schema", "JSON format returning {bid, interrupt, motive} per present character.",
               "bidding_prompts", "BID_STATIC_SCHEMA"),
        ]
    },
    {
        "id": "memory",
        "name": "Subjective Memories",
        "category": "Life & memory",
        "icon": "🧠",
        "status": "active",
        "status_label": "Active (Post-Parley)",
        "status_note": "Distills biased, subjective first-person recollections of finished conversations into graph MemoryNodes.",
        "description": "Generates first-person, biased, subjective character memories and evaluations of witnessed parleys.",
        "target_file": "backend/memory_prompts.py",
        "json_mode": True,
        "tabs": [
            _t("rules", "Subjective Instructions", "First-person recollection rules: honest, grounded, medieval, no metaphors or similes.",
               "memory_prompts", "MEMORY_STATIC_RULES"),
            _t("schema", "Memory Schema", "JSON format for recollection summary, importance (1-10), and emotional resonance (1-10).",
               "memory_prompts", "MEMORY_STATIC_SCHEMA"),
        ]
    },
    {
        "id": "decision",
        "name": "Parley Acceptance & Refusal",
        "category": "Dialogue & talk",
        "icon": "🤝",
        "status": "retired",
        "status_label": "Retired / Legacy Prototype",
        "status_note": "Retired from active live parley flow by the Lord's command model. Parley opens immediately; reluctance is simulated inside conversation via Bidding (0 bid) and Dialogue acts.",
        "description": "Evaluates social willingness to accept conversation vs. justify rude/forced parley interruptions (prototype).",
        "target_file": "backend/decision_prompts.py",
        "json_mode": True,
        "tabs": [
            _t("accept_rules", "Acceptance Rules", "Factors deciding if NPC accepts parley: noble vs commoner, opinion thresholds, intrusions.",
               "decision_prompts", "PARLEY_ACCEPT_RULES"),
            _t("accept_schema", "Acceptance Schema", "JSON format for acceptance decision, explanation, and verbal response dialogue.",
               "decision_prompts", "PARLEY_ACCEPT_SCHEMA"),
            _t("forced_rules", "Forced Justification", "Rules judging if an abrupt interruption was justified (alarm, emergency) vs rude.",
               "decision_prompts", "FORCED_PARLEY_RULES"),
            _t("forced_schema", "Justification Schema", "JSON format returning justified flag and social explanation.",
               "decision_prompts", "FORCED_PARLEY_SCHEMA"),
        ]
    },
    {
        "id": "reckoning",
        "name": "Conversation Reckoning Referee",
        "category": "Dialogue & talk",
        "icon": "⚖️",
        "status": "active",
        "status_label": "Active (Scene End / Climax)",
        "status_note": "Evaluates end-of-scene psychological drift: stress, piety, health, relief, shame, and learned facts.",
        "description": "Post-conversation referee that measures emotional stress/relief, shame, values betrayed, and secrets uncovered.",
        "target_file": "backend/db/reckoning.py",
        "json_mode": True,
        "tabs": [
            _t("system_prompt", "Referee System Prompt", "Impartial referee rules: whole arc judgement, restraint, shame, relief, and learned facts.",
               "db.reckoning", "_SYSTEM", rebind=("reckoning_alias",)),
        ]
    },

    {
        "id": "idle_life",
        "name": "Idle Autonomous Life",
        "category": "Life & memory",
        "icon": "🚶",
        "status": "active",
        "status_label": "Active (Hourly World Sim)",
        "status_note": "The autonomous background mind deciding hourly NPC desires, movements, tasks, courtships, and schemes.",
        "description": "The autonomous background mind deciding hourly NPC desires, movements, tasks, courtships, and schemes.",
        "target_file": "backend/db/idle_engine.py",
        "json_mode": True,
        "tabs": [
            _t("rules", "Autonomous Will Rules", "Tell it straight, body and heart wants, arcs, courtship, feuds, and friendships.",
               "db.idle_engine", "IDLE_STATIC_RULES", readonly=True,
               note="Built in code from two parts (IDLE_BE_WHO_YOU_ARE, IDLE_BODY_AND_HEART) plus the choice list written in place. "
                    "Edit the two parts in the 'Part:' tabs of this system - this text follows them. The rest is edit-in-the-file for now."),
            _t("schema", "Idle Intents Schema", "All possible hourly intents: advance_plot, talk, seek_person, eat, rest, pastime, etc.",
               "db.idle_engine", "IDLE_STATIC_SCHEMA", readonly=True,
               note="Built in code from a shared part (the letter form); a save would flatten it. " + _LATER),
            _t("licence", "Adult Fiction Licence", "Licence governing adult themes (bedding, drink, brawls, debt, betrayal) appended for adult NPCs.",
               "db.idle_engine", "IDLE_ADULT_LICENCE", rebind=("span_choice_licence",)),
            _t("be_who_you_are", "Part: Be Who You Are", "A paragraph inside the Autonomous Will Rules (and inside the Span Choice prompt): act as this person would. Edit it here and both prompts follow on the next turn.",
               "db.idle_engine", "IDLE_BE_WHO_YOU_ARE"),
            _t("body_and_heart", "Part: Your Body and Heart", "A paragraph inside the Autonomous Will Rules (and inside the Span Choice prompt) on how the soul's wants are told to it. Edit it here and both prompts follow on the next turn.",
               "db.idle_engine", "IDLE_BODY_AND_HEART"),
        ]
    },
    {
        "id": "idle_banter",
        "name": "Hallway Greetings & Summons",
        "category": "Life & memory",
        "icon": "💬",
        "status": "active",
        "status_label": "Active (Summons / Replies)",
        "status_note": "Spontaneous greetings when approaching the lord, replying to letters, or answering a summons.",
        "description": "Spontaneous greetings when walking up to the lord, answering summons, and replying to letters.",
        "target_file": "backend/db/idle_engine.py",
        "json_mode": True,
        "tabs": [
            _t("reply", "Letter Reply", "Sitting down to answer a received letter: silence vs period reply body.",
               "db.idle_engine", "IDLE_REPLY_STATIC", readonly=True,
               note="Built in code from shared parts (the letter form); a save would flatten it. " + _LATER),
            _t("summons", "Summons Response", "Deciding whether to obey a lord's summons: station, pride, and consequences.",
               "db.idle_engine", "IDLE_SUMMONS_STATIC"),
        ]
    },
    {
        "id": "door_knock",
        "name": "Chamber Door Knocks",
        "category": "Doors",
        "icon": "🚪",
        "status": "active",
        "status_label": "Active (Door Knocks)",
        "status_note": "Decides how an occupant reacts to an unexpected knock at their chamber door.",
        "description": "Decides how an occupant reacts to an unexpected knock at their chamber door (open, speak through door, silent).",
        "target_file": "backend/db/door_words.py",
        "json_mode": True,
        "tabs": [
            _t("system", "Door Knock Decision", "Rules choosing open, through_door, or silent based on hour, station, and barred doors.",
               "db.door_words", "KNOCK_DECISION_SYSTEM"),
        ]
    },
    {
        "id": "pastimes",
        "name": "Pastimes & Hour Vignettes",
        "category": "Life & memory",
        "icon": "⏳",
        "status": "active",
        "status_label": "Active (Pastimes)",
        "status_note": "Evaluates pastime activity plausibility/drift and crafts atmospheric prose vignettes of passing hours.",
        "description": "Evaluates pastime activity plausibility/drift and crafts atmospheric prose vignettes of passing hours.",
        "target_file": "backend/db/pastime_engine.py",
        "json_mode": False,
        "tabs": [
            _t("plan", "Plan Feasibility Referee", "Judges if proposed activity is plausible and stat drift per hour (stress, piety, health).",
               "db.pastime_engine", "_PLAN_SYS"),
            _t("vignette", "Passing Hours Vignette", "Crafts sensory 2-5 sentence second-person narrative passage of hours spent.",
               "db.pastime_engine", "_VIGNETTE_SYS", readonly=True,
               note="Built in code from shared parts (MATURE_CONTENT, AUTHENTIC_PROSE); a save would flatten it. " + _LATER),
        ]
    },
    {
        "id": "intruder",
        "name": "Intruder & Trespass Reactions",
        "category": "Doors",
        "icon": "🚨",
        "status": "active",
        "status_label": "Active (Intrusions)",
        "status_note": "Immediate physical & verbal shock when someone bursts into a private bedchamber or catches a trespasser.",
        "description": "Immediate physical & verbal shock when someone bursts into a private bedchamber or catches a trespasser.",
        "target_file": "backend/intruder_prompts.py",
        "json_mode": True,
        "tabs": [
            _t("bedroom_rules", "Bedchamber Intrusion Rules", "First seconds reaction: startle, physical beat, speech, station deference.",
               "intruder_prompts", "INTRUDER_BEDROOM_RULES"),
            _t("bedroom_schema", "Bedchamber Schema", "JSON schema for action (physical reaction) and speech.",
               "intruder_prompts", "INTRUDER_BEDROOM_SCHEMA"),
            _t("witness_rules", "Witness Catch Rules", "Deciding response: look_away, challenge, confront, or raise_hue.",
               "intruder_prompts", "WITNESS_CATCH_RULES"),
            _t("witness_schema", "Witness Schema", "JSON schema for choice and spoken challenge/narration line.",
               "intruder_prompts", "WITNESS_CATCH_SCHEMA"),
        ]
    },

    {
        "id": "council",
        "name": "Council Division & Debates",
        "category": "Court & council",
        "icon": "🏛️",
        "status": "active",
        "status_label": "Active (Council Board)",
        "status_note": "Councillors voting on formal motions, weighing office interests, loyalty, and debate arguments.",
        "description": "Councillors voting on formal motions, weighing office interests, loyalty, and debate arguments.",
        "target_file": "backend/db/council_division.py",
        "json_mode": True,
        "tabs": [
            _t("division_prompt", "Division Poll Prompt", "Rules governing councillor vote decisions: office, interests, debate, proverbs ban.",
               "db.council_division", "POLL_SYSTEM_HEAD"),
            _t("formulate_prompt", "Motion Formulation", "How the NPC chair puts a crisp formal motion from the debate before the board.",
               "db.council_division", "FORMULATE_MOTION_SYS"),
            _t("open_sitting", "Opening The Sitting", "What the chair says to open a sitting of the council.",
               "db.council_division", "OPEN_SITTING_SYS"),
        ]
    },
    {
        "id": "letters",
        "name": "News Letters & Courier Missives",
        "category": "Letters & news",
        "icon": "📜",
        "status": "active",
        "status_label": "Active (Couriers & News)",
        "status_note": "Historical letter and courier missive writer in 1066 period voice.",
        "description": "Historical letter and courier missive writer in 1066 period voice.",
        "target_file": "backend/db/word.py",
        "json_mode": True,
        "tabs": [
            _t("system", "News Letter Drafter", "Rules for writing authentic 1066 letters carrying facts, sender voice, station, and tone.",
               "db.word", "_NEWS_LETTER_SYS", readonly=True,
               note="Built in code from shared parts (GIST_FIELD_TEXT, LETTER_PARTS_RULE); a save would flatten it. " + _LATER),
            _t("purposes", "Letter Purposes (table)", "One line per kind of letter (kin_home, love, cover, petition, visit_proposal, intercepted...) put into the drafter's request. Shown as a table; some entries carry a {slot}.",
               "db.word", "LETTER_PURPOSES", readonly=True,
               note="A table of prompts, not one text - edit it in db/word.py for now."),
        ]
    },
    {
        "id": "fade",
        "name": "Intimacy & Fade-to-Black",
        "category": "Life & memory",
        "icon": "🕯️",
        "status": "active",
        "status_label": "Active (Intimacy Fade)",
        "status_note": "Atmospheric sensual medieval narrative passage when intimacy fades to black; decides withdraw vs finish.",
        "description": "Atmospheric sensual medieval narrative passage when intimacy fades to black; decides withdraw vs finish.",
        "target_file": "backend/db/fade_scene.py",
        "json_mode": True,
        "tabs": [
            _t("system", "Fade-to-Black Passage", "Sensual, warm, non-graphic closed-door narrative instructions and withdraw/finish choice.",
               "db.fade_scene", "FADE_SYS"),
        ]
    },

    {
        "id": "whole_soul",
        "name": "Whole Soul Character Forge",
        "category": "World-gen",
        "icon": "✨",
        "status": "active",
        "status_label": "Active (World Gen / Minting)",
        "status_note": "Unified character generator forging complete souls: appearance, voice, goals, secrets, wounds, and memories.",
        "description": "Unified character generator forging complete souls: appearance, voice, goals, secrets, wounds, and memories.",
        "target_file": "backend/db/whole_soul.py",
        "json_mode": True,
        "tabs": [
            _t("head", "Soul Head Preamble", "Opening of the soul-forge prompt (when memories are made too): one unique person, not a type.",
               "db.whole_soul", "WHOLE_SOUL_HEAD", slots=("year",)),
            _t("head_no_memories", "Soul Head (No Memories)", "Opening of the soul-forge prompt when no memories are asked for.",
               "db.whole_soul", "WHOLE_SOUL_HEAD_NO_MEMORIES", slots=("year",)),
            _t("sheet_heading", "Outward Sheet Heading", "Heading over the outward sheet part of the soul prompt.",
               "db.whole_soul", "WHOLE_SOUL_SHEET_HEADING"),
            _t("inner_heading", "Inner Life Heading", "Heading over the inner-life part of the soul prompt.",
               "db.whole_soul", "WHOLE_SOUL_INNER_HEADING"),
            _t("child_note", "Child Note", "Added to the soul prompt when the soul being forged is a child.",
               "db.whole_soul", "WHOLE_SOUL_CHILD_NOTE"),
            _t("memory_open", "Memory Opening", "Opens the memory section of the soul prompt, naming how many memories to write.",
               "db.whole_soul", "WHOLE_SOUL_MEMORY_OPEN", slots=("n_memories",)),
            _t("memory_rules", "Memory Particulars", "Rules for the first-person life memories, with no second party.",
               "db.whole_soul", "WHOLE_SOUL_MEMORY_RULES"),
            _t("schema_head", "Schema Head", "Head of the JSON output schema for a forged soul.",
               "db.whole_soul", "WHOLE_SOUL_SCHEMA_HEAD"),
            _t("schema_memories", "Schema: Memories", "The memories part of the soul output schema.",
               "db.whole_soul", "WHOLE_SOUL_SCHEMA_MEMORIES"),
        ]
    },
]


# ---------------------------------------------------------------------------
# P1a: every other live prompt constant (module-level, not built inline).
# Wording of these prompts belongs to the game's author; this catalog only
# lets him find, read and (where the constant is one plain literal) edit them.
# ---------------------------------------------------------------------------

_FMT = (" The game fills it with Python .format, so a literal { or } in the text "
        "must be doubled ({{ }}).")
_TABLE = "A table of prompts, not one text - edit it in the file for now. "
_SHARED = "Shared across modules - edit it in the file for now. "


def _sys(sid, name, category, icon, target_file, desc, tabs, json_mode=True,
         status="active", label="Active", note=""):
    return {
        "id": sid, "name": name, "category": category, "icon": icon,
        "status": status, "status_label": label,
        "status_note": note or desc, "description": desc,
        "target_file": target_file, "json_mode": json_mode, "tabs": tabs,
    }


SYSTEMS_CATALOG += [
    # ---- Doors -------------------------------------------------------------
    _sys("door_keeper", "Door Keepers & Callers", "Doors", "🚪", "backend/db/door_engine.py",
         "What the keeper of a lord's door says to a caller, and what a caller decides when the door is barred, the room is busy, or he was turned away.",
         [
             _t("hold", "Keeper: Lord In Audience", "The keeper tells a caller the lord is already in audience (one spoken line)." + _FMT,
                "db.door_engine", "DOOR_HOLD_STATIC", slots=("door_keeper_word", "lord_honorific")),
             _t("relay", "Keeper: Carrying The Caller's Word In", "The keeper steps to the lord and says who presses to be heard and what they want (one spoken line)." + _FMT,
                "db.door_engine", "DOOR_RELAY_STATIC", slots=("door_keeper_word", "lord_honorific")),
             _t("return", "Keeper: Bringing The Lord's Answer Back", "The keeper returns to the caller with the lord's answer: admit, refuse, or unanswered (one spoken line)." + _FMT,
                "db.door_engine", "DOOR_RETURN_STATIC", slots=("door_keeper_word", "lord_honorific")),
             _t("urgency", "Caller: Press Or Wait (barred door)", "The caller, barred by the keeper while the lord has an audience, decides whether it is urgent enough to press, and what to say.",
                "db.door_engine", "DOOR_URGENCY_STATIC"),
             _t("room", "Caller: Interrupt Or Wait (open room)", "The caller finds the lord in talk in the same open room (no door) and decides to interrupt or wait.",
                "db.door_engine", "DOOR_ROOM_STATIC"),
             _t("react", "Caller: Turned Away", "The caller, turned away at the door, decides to leave, wait, or storm in.",
                "db.door_engine", "DOOR_REACT_STATIC"),
         ]),

    # ---- Dialogue & talk ---------------------------------------------------
    _sys("npc_scene_notes", "NPC Scenes: Walks, Budget & Proposition Notes", "Dialogue & talk", "🧭", "backend/db/npc_scene.py",
         "Short notes slipped into an NPC-to-NPC talk's turns: an invitation to walk along, the lines-left budget, the last-line proposition moment, a joiner's reason.",
         [
             _t("walk_invite", "Walk Invitation", "Told to the one invited: the leader would have you walk with them to a place; list a 'follow' act to go." + _FMT,
                "db.npc_scene", "WALK_INVITE", slots=("leader", "place")),
             _t("walk_invite_held", "Walk Invitation (held pair)", "Added when the two are holding each other: going along keeps them together.",
                "db.npc_scene", "WALK_INVITE_HELD"),
             _t("walk_barred", "Walk: Door Would Not Open", "Told when the door to the place they walked to would not open." + _FMT,
                "db.npc_scene", "WALK_BARRED", slots=("here", "place")),
             _t("walk_arrived", "Walk: Arrived", "Told on arrival: the walk is done and the talk goes on here." + _FMT,
                "db.npc_scene", "WALK_ARRIVED", slots=("other", "place")),
             _t("joiner", "Joiner's Reason", "Told to a soul who stepped into a talk of their own accord: say what brought you, hear the answer, take your leave.",
                "db.npc_scene", "JOINER_DIRECTIVE"),
             _t("budget_first", "Budget: Opening Line", "Told at the start: each speaker has N lines and then the talk is over." + _FMT,
                "db.npc_scene", "BUDGET_FIRST", slots=("each",)),
             _t("budget_left", "Budget: Lines Left", "Told mid-talk: you have N lines left." + _FMT,
                "db.npc_scene", "BUDGET_LEFT", slots=("left",)),
             _t("budget_last", "Budget: Last Line", "Told on the last line: say what remains and close the talk.",
                "db.npc_scene", "BUDGET_LAST"),
             _t("proposition_moment", "Proposition: The Moment", "On the seeker's last line of a private talk: make the offer as a deed, or let the moment pass.",
                "db.npc_scene", "PROPOSITION_MOMENT"),
             _t("proposition_answer", "Proposition: The Answer", "On the other's last line after an offer: answer it as you truly would and close the talk.",
                "db.npc_scene", "PROPOSITION_ANSWER"),
         ]),
    _sys("npc_scene_tones", "NPC Scenes: Tone Directives", "Dialogue & talk", "🎭", "backend/db/npc_scene.py",
         "How the mover and the other soul are told to play a recruiting talk and a blackmail talk. Other tones (confront, proposition, date...) are in the table tab.",
         [
             _t("recruit_mover", "Recruit: The Asker", "Told to the soul sounding another out for a dangerous plot.",
                "db.npc_scene", "SCENE_TONE_RECRUIT_MOVER"),
             _t("recruit_other", "Recruit: The One Sounded Out", "Told to the soul being sounded out; answer as yourself.",
                "db.npc_scene", "SCENE_TONE_RECRUIT_OTHER"),
             _t("blackmail_mover", "Blackmail: The Blackmailer",
                "Told to the soul putting a price on a secret. The game fills {deed_line} and {demand_line}, and the game also CUTS OUT the phrases ' because you know a thing they would have kept hidden: {deed_line}' and ' You mean to put a price on your silence - {demand_line}.' when it has no deed or demand: keep those two phrases word for word.",
                "db.npc_scene", "SCENE_TONE_BLACKMAIL_MOVER", slots=("deed_line", "demand_line")),
             _t("blackmail_other", "Blackmail: The One Held To Ransom", "Told to the soul whose secret is known; commit the choice with an act (comply or refuse).",
                "db.npc_scene", "SCENE_TONE_BLACKMAIL_OTHER"),
             _t("tones_table", "All Tones (table)", "Every scene tone's turn count and mover/other text, as the game holds it. Shown as a table; the four texts above are its recruit and blackmail entries.",
                "db.npc_scene", "SCENE_TONES", readonly=True,
                note=_TABLE + "Its recruit and blackmail texts are editable in the tabs above and this table follows them."),
         ]),
    _sys("npc_scene_lengths", "NPC Scenes: Length Rules", "Dialogue & talk", "📏", "backend/db/npc_scene.py",
         "The 'a scene, not a speech' rule that caps how much a soul says per turn, one per kind of talk.",
         [
             _t("passing", "Length: Passing Talk", "Two people talking in passing (also the default). Starts with a line break the game needs.",
                "db.npc_scene", "LENGTH_RULE_PASSING"),
             _t("errand", "Length: Errand", "One of the two has brought a matter.",
                "db.npc_scene", "LENGTH_RULE_ERRAND"),
             _t("confront", "Length: Quarrel / Blackmail", "A quarrel, said in short hard lines.",
                "db.npc_scene", "LENGTH_RULE_CONFRONT"),
             _t("proposition", "Length: Private Proposition", "A private, careful exchange.",
                "db.npc_scene", "LENGTH_RULE_PROPOSITION"),
             _t("date", "Length: A Date", "An evening spent together.",
                "db.npc_scene", "LENGTH_RULE_DATE"),
             _t("flirt", "Length: Flirting", "Play between two people.",
                "db.npc_scene", "LENGTH_RULE_FLIRT"),
             _t("council", "Length: Council Sitting", "Speaking at the council's board, others waiting to be heard.",
                "db.npc_scene", "LENGTH_RULE_COUNCIL"),
             _t("recruit", "Length: Guarded Exchange", "A guarded, low-voiced recruiting talk.",
                "db.npc_scene", "LENGTH_RULE_RECRUIT"),
             _t("rules_table", "Which Rule For Which Tone (table)", "The tone -> rule map the game uses. Shown as a table; it follows the eight texts above.",
                "db.npc_scene", "LENGTH_RULES", readonly=True,
                note=_TABLE + "The eight rules it points at are editable in the other tabs and this table follows them."),
         ]),
    _sys("fight_taunt", "Fight Taunt Reply", "Dialogue & talk", "⚔️", "backend/db/fight_voice.py",
         "What a fighter shouts back between blows when taunted.",
         [
             _t("taunt", "Taunt Reply", "Write the single thing they shout or snarl back, aloud, between blows.",
                "db.fight_voice", "TAUNT_SYSTEM"),
         ]),
    _sys("line_editor", "Player Line Editor (drunk, tired, frayed)", "Dialogue & talk", "🍺", "backend/line_editor.py",
         "Rewrites the player's typed line only while the player's body is in a strong state (drunk, exhausted, starving, frayed): what actually comes out.",
         [
             _t("editor", "Line Editor", "Return what actually comes out of a character in a strong bodily state; the typed line is kept if anything fails.",
                "line_editor", "_EDITOR_SYS"),
         ]),

    # ---- Life & memory -----------------------------------------------------
    _sys("edge_memory", "Pair Memories (two souls remember each other)", "Life & memory", "💞", "backend/db/edge_memory_engine.py",
         "The two-stage writing of what one person holds in memory of another: the first soul's telling, then the second's on top of the settled account.",
         [
             _t("plain_telling", "Part: Tell It Straight", "A style governor spliced into the opening of EVERY pair-memory prompt (both stages, grown or not).",
                "db.edge_memory_engine", "_PLAIN_TELLING"),
             _t("adult_licence", "Part: Adult Licence", "Spliced behind the style governor only when both souls are grown.",
                "db.edge_memory_engine", "_ADULT_LICENCE"),
             _t("one_sided", "Note: Only One Remembers", "Appended to stage 1 when the second soul is a small child (starts with two line breaks the game needs).",
                "db.edge_memory_engine", "_ONE_SIDED_SYSTEM_NOTE"),
             _t("stage1", "Stage 1 Prompt (as sent)", "The first telling's prompt for an ordinary pair: base text with the style governor spliced in.",
                "db.edge_memory_engine", "STAGE1_SYSTEM", readonly=True,
                note="Built in code: the base prose, then the Part tabs spliced behind its opening. The base prose itself is a first definition the file rewrites on load, so it cannot be saved from here yet - edit it in the file. The Part tabs here are live."),
             _t("stage1_adult", "Stage 1 Prompt, grown pair (as sent)", "The first telling's prompt when both are grown: adds the adult licence.",
                "db.edge_memory_engine", "STAGE1_SYSTEM_ADULT", readonly=True,
                note="Built in code from the base prose and the Part tabs - see Stage 1 Prompt."),
             _t("stage2", "Stage 2 Prompt (as sent)", "The second soul's telling, given the settled account of the first.",
                "db.edge_memory_engine", "STAGE2_SYSTEM", readonly=True,
                note="Built in code: the base prose, then the Part tabs spliced behind its opening. Edit the base prose in the file for now."),
             _t("stage2_adult", "Stage 2 Prompt, grown pair (as sent)", "As Stage 2, with the adult licence.",
                "db.edge_memory_engine", "STAGE2_SYSTEM_ADULT", readonly=True,
                note="Built in code from the base prose and the Part tabs - see Stage 2 Prompt."),
         ]),
    _sys("lover_child", "Secret Child", "Life & memory", "👶", "backend/db/lover_child.py",
         "Writes the one secret of a soul who has a child by someone they are not married to.",
         [
             _t("system", "Secret Child Writer", "Writes one secret for a soul with a hidden child, from a JSON profile.",
                "db.lover_child", "SECRET_CHILD_SYSTEM"),
         ]),
    _sys("paternity", "Paternity Decision", "Life & memory", "🤰", "backend/db/idle_engine.py",
         "How a soul meets a private matter of paternity before them, as the person they are.",
         [
             _t("decide", "Paternity Decision", "One private matter before you: choose how to meet it. Names the soul." + _FMT,
                "db.idle_engine", "PATERNITY_DECIDE_SYSTEM", slots=("name",)),
         ]),
    _sys("reaction_lane", "Reactions To News & Arrivals", "Life & memory", "📣", "backend/db/reaction_lane.py",
         "How one person takes something that has just come to them (a guest's arrival, news) and what, if anything, they do about it.",
         [
             _t("system", "Reaction Decision", "Decide how this person takes it and what they do, by their nature, values, history and feeling.",
                "db.reaction_lane", "SYSTEM"),
         ]),
    _sys("pda_reaction", "Public Affection Bystanders", "Life & memory", "👀", "backend/db/pda_reaction.py",
         "How a bystander reacts when two people begin something tender or carnal in plain sight in their room.",
         [
             _t("choice", "Bystander Reaction", "Choose the bystander's reaction to a display in their presence.",
                "db.pda_reaction", "PDA_CHOICE_SYS"),
             _t("bare", "Bystander Reaction - Nakedness", "Choose the bystander's reaction to someone stark naked in plain sight (the rung below a kiss).",
                "db.pda_reaction", "PDA_BARE_SYS"),
         ]),
    _sys("concubine", "Concubine Reaction", "Life & memory", "⛓️", "backend/db/dungeon_voice.py",
         "What a held prisoner says when the lord takes them out of the cells into his household as his concubine.",
         [
             _t("react", "Concubine Reaction", "The prisoner's reaction on being taken from the cells as the lord's concubine.",
                "db.dungeon_voice", "CONCUBINE_REACT_STATIC"),
         ]),

    # ---- Letters & news ----------------------------------------------------
    _sys("herald", "Herald Cries", "Letters & news", "📯", "backend/db/herald.py",
         "The herald (or a household stand-in) crying the news aloud, and announcing a guest who has come in at the gate.",
         [
             _t("news_system", "News Cry: Herald", "The herald cries the news he is sent with, aloud, in public, formal words." + _FMT,
                "db.herald", "_SYSTEM", slots=("herald_name", "lord_name", "place_name")),
             _t("news_user", "News Cry: Request Heading", "Heads the facts the herald is sent to cry." + _FMT,
                "db.herald", "_USER", slots=("facts",)),
             _t("arrival_system", "Arrival Cry: Herald", "The herald announces a guest who has just come in at the gate." + _FMT,
                "db.herald", "_ARRIVAL_SYSTEM", slots=("crier_name", "lord_name", "place_name")),
             _t("arrival_standin", "Arrival Cry: Stand-In", "When there is no herald, a household member announces the arrival." + _FMT,
                "db.herald", "_ARRIVAL_STANDIN_SYSTEM", slots=("crier_name", "crier_role", "lord_name", "place_name")),
             _t("arrival_user", "Arrival Cry: Request Heading", "Heads the facts of who has come and why." + _FMT,
                "db.herald", "_ARRIVAL_USER", slots=("facts",)),
         ]),
    _sys("shared_parts", "Shared Prompt Parts (read-only)", "Shared parts", "🧩", "backend/db/letter_form.py, backend/db/gen_style.py",
         "Pieces of prose that other modules bake into their own prompts when the game starts (letter form, mature-content and authentic-prose rules). Shown here so you can read them; edit them in their files for now.",
         [
             _t("letter_parts", "Letter Parts Rule", "The greeting / body / closing rule spliced into every letter-writing prompt.",
                "db.letter_form", "LETTER_PARTS_RULE", readonly=True, note=_SHARED),
             _t("gist_field", "Letter Gist Field", "What the 'gist' field of a letter reply must hold.",
                "db.letter_form", "GIST_FIELD_TEXT", readonly=True, note=_SHARED),
             _t("answered_gist_field", "Answered Gist Field", "What the 'answered_gist' field of a letter reply must hold.",
                "db.letter_form", "ANSWERED_GIST_FIELD_TEXT", readonly=True, note=_SHARED),
             _t("feelings_field", "Letter Feelings Field", "What the 'feelings' field of a letter reply must hold.",
                "db.letter_form", "FEELINGS_FIELD_TEXT", readonly=True, note=_SHARED),
             _t("mature_content", "Mature Content Licence", "The adult-themes licence spliced into narration prompts (pastime vignettes and others).",
                "db.gen_style", "MATURE_CONTENT", readonly=True, note=_SHARED),
             _t("authentic_prose", "Authentic Prose Rules", "The period-prose style rules spliced into narration prompts (pastime vignettes and others).",
                "db.gen_style", "AUTHENTIC_PROSE", readonly=True, note=_SHARED),
         ]),

    # ---- Visits ------------------------------------------------------------
    _sys("visits", "Visits & Stays", "Visits", "🐎", "backend/db/visits.py",
         "A guest asked to change the length of a stay; a guest's and a host's verdict on a finished stay; and a refused guest deciding to come anyway.",
         [
             _t("stay_answer", "Guest: Change The Stay", "A guest answers the lord's request to extend or shorten the stay: accept or not, and what they say.",
                "db.visits", "STAY_ANSWER_SYS"),
             _t("farewell", "Guest: Verdict At Farewell", "A guest about to ride home judges how the stay went.",
                "db.visits", "FAREWELL_VERDICT_SYS"),
             _t("host_verdict", "Host: Verdict On A Guest Who Left", "The host's verdict on a lord who has just left the keep.",
                "db.visits", "HOST_VERDICT_SYS"),
             _t("come_anyway", "Refused Visitor: Come Anyway?", "A visitor refused leave decides whether to come regardless.",
                "db.visits", "COME_ANYWAY_SYS"),
         ]),
    _sys("seekers", "Turned-Away Seekers' Guest-Right", "Visits", "🍞", "backend/db/seekers.py",
         "A soul who came seeking service and was refused asks the lord for a roof and a place at his board for a night or two.",
         [
             _t("guest_right", "Guest-Right Request", "The seeker's one spoken request for hospitality, in their own voice and station.",
                "db.seekers", "_GUEST_RIGHT_SYSTEM"),
         ]),

    # ---- Court & council ---------------------------------------------------
    _sys("ruler_mind", "Ruler Decisions of State", "Court & council", "👑", "backend/db/ruler_mind.py",
         "A ruler (or a regent) chooses among the open choices on a decision of state; the server's odds ride along as a guide.",
         [
             _t("choice", "Ruler Choice", "Choose among the choices open, weighing the server's likelihood as a guide, not a command.",
                "db.ruler_mind", "RULER_CHOICE_SYS"),
         ]),
    _sys("moot", "Moot (Court) Directives", "Court & council", "⚖️", "backend/moot_prompts.py",
         "What each speaker at the lord's moot is told for its one turn (chair, accuser, accused, witness), the doom directive, and the narration lines the table prints.",
         [
             _t("court_role", "Court Roles (table)", "One directive per role: chair, accuser, accused, witness. Shown as a table; each carries {slots} the game fills.",
                "moot_prompts", "COURT_ROLE", readonly=True, note=_TABLE),
             _t("truth_note", "Truth Notes (table)", "Told to the accused: the server's truth of whether they did it.",
                "moot_prompts", "TRUTH_NOTE", readonly=True, note=_TABLE),
             _t("saw_note", "Witness Notes (table)", "Told to a witness: whether they saw it.",
                "moot_prompts", "SAW_NOTE", readonly=True, note=_TABLE),
             _t("doom_directive", "Doom Directive", "Told to the one on whom the court has spoken its doom." + _FMT,
                "moot_prompts", "DOOM_DIRECTIVE", slots=("doom_words",)),
             _t("doom_words", "Doom Words (table)", "The words for each kind of doom put into the directive; some carry {days}.",
                "moot_prompts", "DOOM_WORDS", readonly=True, note=_TABLE),
             _t("read_out", "Narration: Lesser Matters Read Out", "A narration line shown at the table (not sent to a model)." + _FMT,
                "moot_prompts", "READ_OUT_NARRATION", slots=("chair", "dooms")),
             _t("heard_in_absence", "Narration: Heard In Absence", "A narration line shown at the table (not sent to a model)." + _FMT,
                "moot_prompts", "HEARD_IN_ABSENCE_NARRATION", slots=("accused",)),
             _t("absent_speaker", "Narration: Called, No Answer", "A narration line shown at the table (not sent to a model)." + _FMT,
                "moot_prompts", "ABSENT_SPEAKER_NARRATION", slots=("name",)),
             _t("waiting", "Narration: Court Waits", "A narration line shown at the table (not sent to a model)." + _FMT,
                "moot_prompts", "WAITING_NARRATION", slots=("name",)),
         ]),
    _sys("swearing", "Swearing Hall Directives", "Court & council", "🤲", "backend/swearing_prompts.py",
         "What each sworn soul is told as they come forward to swear to the lord, and the narration lines the hall prints.",
         [
             _t("why", "Reasons To Swear (table)", "A line per reason a soul is called to swear.",
                "swearing_prompts", "_WHY", readonly=True, note=_TABLE),
             _t("verdict", "Oath Verdicts (table)", "A line per way the oath can go (sworn, grudging, delay, refused...).",
                "swearing_prompts", "_VERDICT", readonly=True, note=_TABLE),
             _t("kind", "Kinds Of Oath (table)", "How each kind of oath is introduced to the swearer.",
                "swearing_prompts", "_KIND", readonly=True, note=_TABLE),
             _t("absent", "Narration: Absent Swearer", "A narration line shown in the hall (not sent to a model)." + _FMT,
                "swearing_prompts", "ABSENT_NARRATION", slots=("name",)),
             _t("waiting", "Narration: Hall Waits", "A narration line shown in the hall (not sent to a model)." + _FMT,
                "swearing_prompts", "WAITING_NARRATION", slots=("name",)),
             _t("silent", "Narration: Silent Oaths (table)", "The narration for an oath when the model is down, one per verdict.",
                "swearing_prompts", "SILENT_NARRATION", readonly=True, note=_TABLE),
             _t("raise", "Narration: Lord Bids Rise", "A narration line shown in the hall (not sent to a model)." + _FMT,
                "swearing_prompts", "RAISE_NARRATION", slots=("lord", "name")),
             _t("seize", "Narration: Guards Seize", "A narration line shown in the hall (not sent to a model)." + _FMT,
                "swearing_prompts", "SEIZE_NARRATION", slots=("lord", "name")),
             _t("release", "Narration: Lord Lets Go", "A narration line shown in the hall (not sent to a model)." + _FMT,
                "swearing_prompts", "RELEASE_NARRATION", slots=("lord", "name")),
             _t("crown", "Narration: Crowning", "A narration line shown in the hall (not sent to a model)." + _FMT,
                "swearing_prompts", "CROWN_NARRATION", slots=("officiant", "lord")),
             _t("close", "Narration: Swearing Done", "A narration line shown in the hall (not sent to a model)." + _FMT,
                "swearing_prompts", "CLOSE_NARRATION", slots=("sworn", "lord", "refused_part")),
             _t("close_refused", "Narration: Refused Part", "The clause added to the closing line when some refused." + _FMT,
                "swearing_prompts", "CLOSE_REFUSED_PART", slots=("refused",)),
         ]),

    # ---- Span ----------------------------------------------------------------
    _sys("span_choice", "Span Pursuit Choice", "Span", "🗓️", "backend/db/span_choice.py",
         "When the lord lets days go by, each soul chooses one thing to pursue across them.",
         [
             _t("will", "Part: Opening", "Who the soul is and what the span of days is (opens the span prompt).",
                "db.span_choice", "SPAN_WILL"),
             _t("choices", "Part: These Days", "How the days are lived and the one pursuit chosen beyond them.",
                "db.span_choice", "SPAN_CHOICES"),
             _t("schema", "Part: Reply Schema", "The JSON reply shape (reasoning, pursuit, target...).",
                "db.span_choice", "SPAN_SCHEMA"),
             _t("static", "Span Prompt (as sent)", "The whole span prompt: opening, then Be Who You Are, Your Body and Heart, these days, the schema.",
                "db.span_choice", "SPAN_STATIC", readonly=True,
                note="Built in code from the Part tabs here and two paragraphs shared with the Autonomous Will prompt (Be Who You Are, Your Body and Heart - edit those in the Idle Autonomous Life system). All of them are live: this text follows them."),
         ]),
    _sys("span_chronicle", "Span Chronicle", "Span", "📖", "backend/db/span_tables.py",
         "The opening paragraph of a household's chronicle for a span of days just past.",
         [
             _t("chronicle", "Chronicle Opening", "Write one paragraph of the chronicle from the facts of those days as the lord knows them.",
                "db.span_tables", "CHRONICLE_SYS"),
         ]),
]


# ---------------------------------------------------------------------------
# Rebind hooks - refresh the stale copies of a constant after a save.
# Each is called as hook(module, const, new_value) and must tolerate a module
# that is not loaded (nothing to refresh then).
# ---------------------------------------------------------------------------

_DLG_MAIN_NAMES = (
    "DLG_STATIC_CRITICAL", "DLG_STATIC_RULES_HEAD", "DLG_COUNCIL_RULE",
    "DLG_STATIC_RULES_TAIL", "DLG_STATIC_RULES", "DLG_STATIC_RULES_FORMAL",
    "DLG_STATIC_SCHEMA_HEAD", "DLG_COUNCIL_VOTE_KEY", "DLG_STATIC_SCHEMA_TAIL",
    "DLG_STATIC_SCHEMA", "DLG_STATIC_SCHEMA_FORMAL",
)


def _hook_dialogue_derived(mod, const, value):
    """dialogue_prompts' four `+` names are never written to disk; recompute them
    from the leaves (as the file's own lines do), then give main its 11 copies."""
    adult = getattr(mod, "_ADULT_MODE_LOCAL", "")
    mod.DLG_STATIC_RULES = mod.DLG_STATIC_RULES_HEAD + mod.DLG_STATIC_RULES_TAIL + adult
    mod.DLG_STATIC_RULES_FORMAL = (mod.DLG_STATIC_RULES_HEAD + mod.DLG_COUNCIL_RULE
                                   + mod.DLG_STATIC_RULES_TAIL + adult)
    mod.DLG_STATIC_SCHEMA = mod.DLG_STATIC_SCHEMA_HEAD + mod.DLG_STATIC_SCHEMA_TAIL
    mod.DLG_STATIC_SCHEMA_FORMAL = (mod.DLG_STATIC_SCHEMA_HEAD + mod.DLG_COUNCIL_VOTE_KEY
                                    + mod.DLG_STATIC_SCHEMA_TAIL)
    main = sys.modules.get("main")
    if main is not None:
        for name in _DLG_MAIN_NAMES:
            setattr(main, name, getattr(mod, name))
        # the cached warm-up prefix was built from the old wording
        main._LAST_DLG_SYSTEM["text"] = None


def _hook_bidding_derived(mod, const, value):
    mod.BID_STATIC_RULES = (f"{mod.BID_PREAMBLE}\n\n"
                            f"{mod.BID_MECHANICS}\n\n"
                            f"{mod.BID_SCORING_RULES}")


def _hook_reckoning_alias(mod, const, value):
    mod._SYSTEM_WITH_PLAYER = mod._SYSTEM


def _hook_span_choice_licence(mod, const, value):
    sc = sys.modules.get("db.span_choice")
    if sc is not None:
        sc.IDLE_ADULT_LICENCE = value        # imported BY NAME there: a stale copy


def _hook_account_cover_reset(mod, const, value):
    ac = sys.modules.get("db.account_cover")
    if ac is not None:
        ac._SYS = None                       # memoised; rebuilt on next use


def _hook_council_cover_reset(mod, const, value):
    cc = sys.modules.get("db.council_cover")
    if cc is not None:
        cc._SYS = None


# --- recompose: a part edited, every constant built from it follows ----------
#
# Some prompts are not one literal but a composition of named parts written in
# the same file (IDLE_STATIC_RULES = ... + IDLE_BE_WHO_YOU_ARE + ...; the edge
# memory prompts are `.replace` calls on a base and two spliced parts). Each
# part is its own editable tab; the composed constant is read-only. After a
# save, `_recompose` re-evaluates - in the module's own globals, from the ast of
# its source on disk - every module-level assignment whose value is built only
# from names, literals, `+`, f-strings, containers and str methods and that
# reads a changed name, in source order, so the composition follows its parts
# live. Nothing is ever written for a composed constant (it is derived), and no
# call to anything but a str method is ever evaluated.

_STR_METHODS = frozenset({"replace", "strip", "lstrip", "rstrip", "join",
                          "format", "lower", "upper"})


def _composable(node: ast.AST) -> bool:
    """True when `node` is built only from parts `_recompose` may evaluate."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name):
        return isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.Attribute):          # module.CONST
        return isinstance(node.value, ast.Name) and isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.BinOp):
        return (isinstance(node.op, (ast.Add, ast.Mult, ast.Mod))
                and _composable(node.left) and _composable(node.right))
    if isinstance(node, ast.JoinedStr):
        return all(_composable(v) for v in node.values)
    if isinstance(node, ast.FormattedValue):
        return _composable(node.value) and (node.format_spec is None
                                            or _composable(node.format_spec))
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_composable(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and _composable(k) for k in node.keys) \
            and all(_composable(v) for v in node.values)
    if isinstance(node, ast.Call):
        f = node.func
        return (isinstance(f, ast.Attribute) and f.attr in _STR_METHODS
                and _composable(f.value) and all(_composable(a) for a in node.args)
                and all(kw.arg is not None and _composable(kw.value) for kw in node.keywords))
    return False


def _recompose(mod, changed) -> Tuple[List[str], List[str]]:
    """Re-evaluate every composed module-level assignment in `mod` that reads a
    name in `changed` (transitively, in source order). Returns (names updated,
    warnings). A dict is updated in place so every holder of it sees the change."""
    path = getattr(mod, "__file__", None)
    if not path or not os.path.isfile(path):
        return [], [f"recompose: cannot find the source of {getattr(mod, '__name__', '?')}"]
    with open(path, "r", encoding="utf-8", newline="") as f:
        tree = ast.parse(f.read())
    changed = set(changed)
    updated: List[str] = []
    warnings: List[str] = []
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)):
            continue
        target = node.targets[0].id
        if not _composable(node.value):
            continue
        try:
            ast.literal_eval(node.value)
            continue                              # a plain literal: not a composition
        except Exception:
            pass
        refs = {n.id for n in ast.walk(node.value) if isinstance(n, ast.Name)}
        if not (refs & changed):
            continue
        try:
            expr = ast.Expression(body=node.value)
            ast.fix_missing_locations(expr)
            new = eval(compile(expr, path, "eval"), mod.__dict__)
        except Exception as e:
            warnings.append(f"recompose {mod.__name__}.{target} failed ({e})")
            continue
        old = mod.__dict__.get(target)
        if isinstance(old, dict) and isinstance(new, dict):
            if old != new:
                old.clear()
                old.update(new)
                updated.append(target)
                changed.add(target)
        elif old is not new and old != new:
            setattr(mod, target, new)
            updated.append(target)
            changed.add(target)
    return updated, warnings


def _hook_recompose(mod, const, value):
    _, warnings = _recompose(mod, {const})
    if warnings:
        raise RuntimeError("; ".join(warnings))


def _sweep_stale_copies(owner, const, old, new) -> List[Any]:
    """`from M import CONST` leaves a second reference to the OLD string in every
    importer. Give each loaded backend module whose same-named global is still
    that very object the new value. Returns the modules it touched."""
    hit = []
    for m in list(sys.modules.values()):
        if m is None or m is owner:
            continue
        try:
            d = m.__dict__
            f = getattr(m, "__file__", None) or ""
        except Exception:
            continue
        if not f.startswith(BACKEND_DIR) or d.get(const, None) is not old:
            continue
        d[const] = new
        hit.append(m)
    return hit


def _propagate(mod, const, old, new) -> List[str]:
    """After one constant was set live: recompose its own module, repair the
    by-name copies in importers, and recompose those importers in turn."""
    warnings: List[str] = []
    try:
        _, w = _recompose(mod, {const})
        warnings += w
    except Exception as e:
        warnings.append(f"recompose failed ({e})")
    for other in _sweep_stale_copies(mod, const, old, new):
        try:
            _, w = _recompose(other, {const})
            warnings += w
        except Exception as e:
            warnings.append(f"recompose of {getattr(other, '__name__', '?')} failed ({e})")
    return warnings


HOOKS = {
    "recompose": _hook_recompose,
    "dialogue_derived": _hook_dialogue_derived,
    "bidding_derived": _hook_bidding_derived,
    "reckoning_alias": _hook_reckoning_alias,
    "span_choice_licence": _hook_span_choice_licence,
    "account_cover_reset": _hook_account_cover_reset,
    "council_cover_reset": _hook_council_cover_reset,
}


# ---------------------------------------------------------------------------
# Configuration Loader
# ---------------------------------------------------------------------------

def _find_system(system_id: str) -> Dict[str, Any]:
    for s in SYSTEMS_CATALOG:
        if s["id"] == system_id:
            return s
    raise ValueError(f"Unknown system_id: {system_id}")


def _tab_module(tab: Dict[str, Any]):
    return importlib.import_module(tab["module"])


def _render_value(obj: Any, indent: int = 0) -> str:
    """A dict / list constant as plain readable text (read-only tabs only: the
    editor does not edit tables, it shows them). Newlines inside a value are
    shown as the two characters \\n so one entry stays on one line."""
    pad = "  " * indent
    if isinstance(obj, dict):
        lines = []
        for k, v in obj.items():
            if isinstance(v, (dict, list, tuple, set, frozenset)):
                lines.append(f"{pad}{k}:")
                lines.append(_render_value(v, indent + 1))
            else:
                lines.append(f"{pad}{k}: {str(v)!s}".replace("\n", "\\n"))
        return "\n".join(lines)
    if isinstance(obj, (list, tuple, set, frozenset)):
        seq = sorted(obj, key=str) if isinstance(obj, (set, frozenset)) else obj
        return "\n".join(f"{pad}- {str(v)}".replace("\n", "\\n") for v in seq)
    return str(obj)


def _read_tab(tab: Dict[str, Any]) -> str:
    """The tab's current in-memory value (what the running game would use)."""
    if tab.get("const") is None:
        return ""
    obj = getattr(_tab_module(tab), tab["const"])
    if callable(obj):
        obj = obj(*tab.get("args", ()))
    if isinstance(obj, (dict, list, tuple, set, frozenset)):
        return _render_value(obj)
    return obj


def get_system_config(system_id: str) -> Dict[str, str]:
    """Returns the current prompt strings for all tabs in the given system."""
    system = _find_system(system_id)
    return {tab["id"]: _read_tab(tab) for tab in system["tabs"]}


# ---------------------------------------------------------------------------
# Configuration Saver
# ---------------------------------------------------------------------------

_SAVE_LOCK = threading.Lock()
_SLOT_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _edge_ws(text: str) -> Tuple[str, str]:
    return text[:len(text) - len(text.lstrip())], text[len(text.rstrip()):]


def _check_edit(tab: Dict[str, Any], current: str, new: str) -> Optional[str]:
    """A plain-language refusal, or None when the edit may be saved."""
    name = tab["name"]
    if tab.get("readonly"):
        return f"'{name}' is read-only: {tab.get('note') or 'it cannot be saved here.'}"
    cur_lead, cur_trail = _edge_ws(current)
    new_lead, new_trail = _edge_ws(new)
    if (cur_lead, cur_trail) != (new_lead, new_trail):
        return (f"'{name}': the spaces and blank lines at the very start and end "
                f"must stay exactly as they are (the game joins sections with them). "
                f"Put your change inside the text.")
    slots = tab.get("slots")
    if slots is not None:
        found = set(_SLOT_RE.findall(new))
        declared = set(slots)
        missing = sorted(declared - found)
        extra = sorted(found - declared)
        if missing:
            return (f"'{name}': the slot {', '.join('{' + m + '}' for m in missing)} "
                    f"was removed - the game fills it in; put it back.")
        if extra:
            return (f"'{name}': {', '.join('{' + m + '}' for m in extra)} is not a "
                    f"slot this prompt has - the game would never fill it.")
    return None


def save_system_config(system_id: str, fields: Dict[str, str]) -> Tuple[bool, str]:
    """Saves edits back to disk and into the running game. Only tabs whose value
    changed are written; a refused tab refuses the whole save before anything is
    written. Never reloads a module: it writes the file, sets the attribute on the
    live module and runs the tab's rebind hooks."""
    with _SAVE_LOCK, _PREVIEW_LOCK:
        try:
            return _save_locked(system_id, fields or {})
        except Exception as e:
            return False, str(e)


def _save_locked(system_id: str, fields: Dict[str, str]) -> Tuple[bool, str]:
    system = _find_system(system_id)
    tabs = {t["id"]: t for t in system["tabs"]}

    unknown = sorted(k for k in fields if k not in tabs)
    if unknown:
        return False, (f"Unknown tab(s) for {system['name']}: {', '.join(unknown)}. "
                       f"Reload the page - its tab list is out of date.")

    changes = []   # (tab, new_value)
    for tab_id, raw in fields.items():
        tab = tabs[tab_id]
        if not isinstance(raw, str):
            return False, f"'{tab['name']}': the text must be a string."
        new = raw.replace("\r\n", "\n").replace("\r", "\n")
        current = _read_tab(tab)
        if new == current:
            continue
        refusal = _check_edit(tab, current, new)
        if refusal:
            return False, refusal
        changes.append((tab, new))

    if not changes:
        return True, "Nothing changed - no file was written."

    # Resolve every file first, so a bad path refuses before the first write.
    plan = []
    for tab, new in changes:
        mod = _tab_module(tab)
        path = getattr(mod, "__file__", None)
        if not path or not os.path.isfile(path):
            return False, f"'{tab['name']}': cannot find the source file of {tab['module']}."
        plan.append((tab, new, mod, path))

    done, warnings = [], []
    files = []
    for tab, new, mod, path in plan:
        try:
            update_constant_in_file(path, tab["const"], new)
        except Exception as e:
            partial = f" (already saved: {', '.join(done)})" if done else ""
            return False, f"'{tab['name']}' was not saved: {e}{partial}"
        old_live = getattr(mod, tab["const"], None)
        setattr(mod, tab["const"], new)
        for hook_name in tab.get("rebind", ()):
            try:
                HOOKS[hook_name](mod, tab["const"], new)
            except Exception as e:
                warnings.append(f"{hook_name} failed ({e})")
        # every save, with or without a rebind: composed constants built from
        # this part follow it, and by-name copies in importing modules too
        warnings += _propagate(mod, tab["const"], old_live, new)
        done.append(tab["name"])
        _rel = os.path.relpath(path, os.path.dirname(BACKEND_DIR)).replace(os.sep, "/")
        if _rel not in files:
            files.append(_rel)

    msg = (f"Saved {len(done)} tab(s) ({', '.join(done)}) to "
           f"{', '.join(files)} and into the running game.")
    if warnings:
        msg += " Warning: " + "; ".join(warnings)
    return True, msg


# ---------------------------------------------------------------------------
# Live Preview Generator
# ---------------------------------------------------------------------------

# The preview's SCENARIOS (the page's Scenario picker). Each is only the
# arguments run_dialogue_generation is called with - a sample talk, an offer, a
# decision put - and NEVER staged world state: the preview runs on the live game,
# so a hold, a follow or a seat cannot be faked here (the snapshot probe stages
# those on a world copy). A section that needs such state says so in its `when`.
PREVIEW_SCENARIOS = (
    ("standard", "Standard (no talk yet)"),
    ("talk", "A talk under way"),
    ("council", "Formal council (they chair)"),
    ("offer_embrace", "They are offered an embrace"),
    ("offer_walk", "They are asked to walk together"),
    ("offer_gift", "They are offered a gift"),
    ("offer_intimate", "They are offered intimacy"),
    ("order", "A command is put to them"),
    ("outcome", "An outcome to perform"),
    ("act", "The lord has just done something"),
    ("decision", "A decision is asked (not a talk turn)"),
)


def _preview_scenario(scenario, player, npc, conn):
    """-> (run_dialogue_generation kwargs, recent_history) for a scenario id."""
    from db import when as _when
    import db.drama_engine as _de
    pn = player.get("name") or "The lord"
    nm = npc.get("name") or "They"
    kw = {"lane": "player"}
    history = []
    if scenario != "standard":
        try:
            now = _de.now_abs(conn) or None
        except Exception:
            now = None
        def _l(who, text, ago, sid):
            if now is None:
                return (who, text)
            return (who, _when.said(text, at=now - ago, speaker_id=sid))
        history = [
            _l(pn, "Good morrow. I came to ask how the house fares.", 30, player.get("id")),
            _l(nm, "The house fares as it must, my lord.", 25, npc.get("id")),
            _l(pn, "Then tell me plainly what you make of the winter stores.", 5, player.get("id")),
        ]
    if scenario == "offer_embrace":
        kw["reach_ask"] = {"verb": "embrace", "actor_name": pn}
    elif scenario == "offer_walk":
        kw["reach_ask"] = {"verb": "walk", "actor_name": pn, "place_name": "the chapel"}
    elif scenario == "offer_gift":
        kw["reach_ask"] = {"verb": "give", "actor_name": pn, "amount": 240}
    elif scenario == "offer_intimate":
        kw["reach_ask"] = {"verb": "be_intimate", "actor_name": pn}
    elif scenario == "order":
        kw["order_proposal"] = {"do": "fetch", "who_name": "the steward", "who_id": "x"}
    elif scenario == "outcome":
        kw["outcome_directive"] = ("The lord has struck a bargain with you and you "
                                   "have agreed to it; say so in your own way.")
    elif scenario == "act":
        kw["act_note"] = "He laid a hand on your shoulder."
    elif scenario == "decision":
        kw["decision_ask"] = (f"{pn} asks you, face to face, to WALK WITH HIM - to "
                              "keep at his heels as he goes about the keep.")
    return kw, history


def _whole_soul_preview(whole_soul):
    return (
        f"{whole_soul._head(1066)}\n"
        f"{whole_soul._sheet_rules('1. appearance: A hardy soul with calloused hands.' + chr(10) + '2. goals: Protect kin.')}\n"
        f"{whole_soul._inner_rules(False)}\n"
        f"{whole_soul._memory_rules(2)}\n"
        f"{whole_soul._schema(2)}"
    )


def generate_system_preview(
    conn,
    system_id: str,
    character_id: Optional[str] = None,
    fields: Optional[Dict[str, str]] = None,
    is_formal: bool = False,
    options: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Generates authentic live preview prompts with active database data for any system."""
    import main
    fields = fields or {}
    options = options or {}
    t0 = time.time()

    # 1. Fetch Player
    pid_res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id LIMIT 1")
    if not pid_res.has_next():
        raise ValueError("Player character not found in database")
    pid = pid_res.get_next()[0]

    # 2. Resolve Chosen Character
    chosen_cid = character_id
    if not chosen_cid:
        c_res = conn.execute(
            "MATCH (c:Character) WHERE coalesce(c.is_placeholder,false)=false "
            "AND coalesce(c.is_dead,false)=false AND NOT 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.is_noble DESC, c.name ASC LIMIT 1"
        )
        if not c_res.has_next():
            raise ValueError("No NPC characters in world")
        chosen_cid = c_res.get_next()[0]

    player, npcs = main.fetch_characters(conn, scene_ids={pid, chosen_cid})
    npc = next((n for n in npcs if n["id"] == chosen_cid), None)
    if not npc:
        from db.char_query import CHAR_RETURN, char_row_to_dict
        r_npc = conn.execute(f"MATCH (c:Character {{id: $id}}) RETURN {CHAR_RETURN}", {"id": chosen_cid})
        if r_npc.has_next():
            npc = char_row_to_dict(r_npc.get_next())
            from db.char_query import attach_secrets
            attach_secrets(conn, [npc], joined=True)   # prose, as fetch_characters hands it
        else:
            raise ValueError(f"Character {chosen_cid} not found")

    import scene_context
    character_locations = getattr(main, "character_locations", {})
    scene = scene_context.build_scene_context(conn, player, character_locations)
    scene_block = scene_context.scene_prompt_block(scene, player, npc, include_time=False)

    json_mode = True

    # 3. System-Specific Generation
    if system_id == "dialogue":
        from prompt_editor_api import FakeClient
        import dialogue_prompts as dp

        # The seven leaf constants are the tabs; the four `+` names are derived.
        leaf = {name: fields.get(tab_id, getattr(dp, name)) for tab_id, name in _DLG_LEAF_TABS}
        adult = getattr(dp, "_ADULT_MODE_LOCAL", "")
        rules = leaf["DLG_STATIC_RULES_HEAD"] + leaf["DLG_STATIC_RULES_TAIL"] + adult
        rules_formal = (leaf["DLG_STATIC_RULES_HEAD"] + leaf["DLG_COUNCIL_RULE"]
                        + leaf["DLG_STATIC_RULES_TAIL"] + adult)
        schema = leaf["DLG_STATIC_SCHEMA_HEAD"] + leaf["DLG_STATIC_SCHEMA_TAIL"]
        schema_formal = (leaf["DLG_STATIC_SCHEMA_HEAD"] + leaf["DLG_COUNCIL_VOTE_KEY"]
                         + leaf["DLG_STATIC_SCHEMA_TAIL"])
        overrides = dict(leaf)
        overrides.update({
            "DLG_STATIC_RULES": rules,
            "DLG_STATIC_RULES_FORMAL": rules_formal,
            "DLG_STATIC_SCHEMA": schema,
            "DLG_STATIC_SCHEMA_FORMAL": schema_formal,
        })

        class _MockSess:
            def __init__(self, formal=False, npc_id=None, player_id=None):
                self.formal = bool(formal)
                self.members = {c for c in (npc_id, player_id) if c}
                self.chair_id = player_id
                self.turns_since = {}
                self.whispering = False
                self.player_whispering = False
                self.stances = {}
                self.poses = {}
                self.history = []

        fake_client = FakeClient()
        scenario = str(options.get("scenario") or ("council" if is_formal else "standard"))
        is_formal = is_formal or scenario == "council"
        sess = _MockSess(is_formal, npc.get("id"), player.get("id")) if is_formal else None
        if sess is not None:
            sess.chair_id = npc.get("id")      # the soul previewed chairs the board
        gen_kw, history = _preview_scenario(scenario, player, npc, conn)

        # Drafts of the DYNAMIC tabs: swapped onto their template module for the
        # length of the call, under the same lock (only those that differ).
        dyn_over = []
        dlg_sys = next(s for s in SYSTEMS_CATALOG if s["id"] == "dialogue")
        for t in dlg_sys["tabs"]:
            if t.get("group") == STATIC_GROUP or t["id"] not in fields:
                continue
            try:
                tmod = importlib.import_module(t["module"])
            except ImportError:
                continue
            if getattr(tmod, t["const"], None) != fields[t["id"]]:
                dyn_over.append((tmod, t["const"], fields[t["id"]]))

        # R8: the preview borrows main's module globals for the length of the
        # call. The lock keeps two previews from interleaving; names whose value
        # already equals the override are not touched at all, so an unedited
        # preview never disturbs a real turn running in another thread. (The
        # contextvar design replaces this when the dynamic templates land.)
        with _PREVIEW_LOCK:
            orig_globals = {}
            for k, v in overrides.items():
                cur = getattr(main, k, None)
                if cur is not None and cur != v:
                    orig_globals[k] = cur
                    setattr(main, k, v)
            orig_dyn = []
            for tmod, const, val in dyn_over:
                orig_dyn.append((tmod, const, getattr(tmod, const)))
                setattr(tmod, const, val)
            try:
                main.run_dialogue_generation(
                    fake_client,
                    npc,
                    history,
                    conn,
                    [player, npc],
                    sess=sess,
                    **gen_kw
                )
            finally:
                for k, v in orig_globals.items():
                    setattr(main, k, v)
                for tmod, const, val in orig_dyn:
                    setattr(tmod, const, val)

        call_args = fake_client.completions.calls[-1]
        msgs = call_args.get("messages", [])
        system_prompt = next((m["content"] for m in msgs if m["role"] == "system"), "")
        user_prompt = next((m["content"] for m in msgs if m["role"] == "user"), "")

    elif system_id == "bidding":
        import bidding_prompts as bp
        preamble = fields.get("preamble", bp.BID_PREAMBLE)
        mechanics = fields.get("mechanics", bp.BID_MECHANICS)
        scoring = fields.get("scoring", bp.BID_SCORING_RULES)
        schema = fields.get("schema", bp.BID_STATIC_SCHEMA)

        # Build character context card
        c_lines = [
            f"--- {npc['name']} ({', '.join(npc.get('roles') or ['Commoner'])}) ---",
            f"Traits: {', '.join(npc.get('visible_traits') or ['Quiet'])}; Health: {npc.get('health', 100)}; Stress: {npc.get('stress', 0)}",
            f"Personality: {npc.get('personality_description', 'A reserved soul.')}",
            f"Attention State: ACTIVE (speaking directly in this conversation)",
            f"Regard toward Player: Opinion {npc.get('opinion', 0)} | Fear {npc.get('fear', 0)} | Trust {npc.get('trust', 0)}",
            ""
        ]
        char_ctx = "\n".join(c_lines)

        system_prompt = (
            f"{preamble}\n"
            f"{scene_block}\n"
            f"{mechanics}\n\n"
            "Evaluate their urgencies based on the following character details, stats, subjective relationship scores, attention states, and appearance:\n\n"
            f"{char_ctx}\n"
            f"{scoring}\n\n"
            f"{schema}"
        )
        user_prompt = (
            "Transcript of conversation so far:\n"
            f"- ({player['name']}): \"I summoned you here to discuss the state of our stores before Michaelmas.\"\n"
            f"- ({npc['name']}): \"The harvest was thin, my lord, but with care the grain will see us to spring.\"\n"
            f"- ({player['name']}): \"And what of the tenants who claim the tithe was taken twice?\"\n\n"
            "Evaluate NPC conversational urgency (bids) and motives now."
        )

    elif system_id == "memory":
        import memory_prompts as mp
        rules = fields.get("rules", mp.MEMORY_STATIC_RULES)
        schema = fields.get("schema", mp.MEMORY_STATIC_SCHEMA)

        soul_goals = ", ".join(npc.get("goals") or ["Tend the household duties faithfully"])
        soul_traits = ", ".join(npc.get("visible_traits") or ["Practical"])
        val_str = ", ".join(npc.get("values") or ["Honesty", "Duty"])
        wound_str = npc.get("wound") or "The harsh winter that took their kin."
        secret_str = npc.get("secret") or "Keeps a locked chest of coin beneath the floorboards."

        system_prompt = (
            f"{rules}\n\n"
            f"{schema}\n\n"
            f"PUBLIC FAITH & RELIGION: Follows the Holy Roman Catholic faith in England, 1066.\n\n"
            "SOUL PROFILE:\n"
            f"- Name: {npc['name']}\n"
            f"- Station & Role: {', '.join(npc.get('roles') or ['Commoner'])}\n"
            f"- Traits: {soul_traits}\n"
            f"- Values & Moral Code: {val_str} | Shortfalls (Shame): Pride | Would Never: Break a sworn oath\n"
            f"- Goals & Desires: {soul_goals}\n"
            f"- Secret & Vulnerabilities: {secret_str} | The Old Hurt: {wound_str}\n"
            f"- Your Public Face: {npc.get('personality_description', 'Dutiful and calm')} | Your Private Face: Anxious of poverty\n\n"
            "VOLATILE INNER STATE:\n"
            f"- Location: {scene.get('room_name', 'The Hall')}\n"
            f"- Current Mood: Calm | Stress: {npc.get('stress', 0)}\n\n"
            "OTHER PARTICIPANTS & YOUR RELATIONSHIPS WITH THEM:\n"
            f"- {player['name']} (Your liege lord; Opinion: {npc.get('opinion', 15)}, Trust: {npc.get('trust', 20)})"
        )
        user_prompt = (
            "Witnessed Conversation:\n"
            f"[{player['name']}]: \"We must stand united if the county is to survive the winter.\"\n"
            f"[{npc['name']}]: \"My lord, you know my house has never turned from yours, even in the lean years.\"\n"
            f"[{player['name']}]: \"I know it well. Keep your faith with me, and none shall starve under this roof.\"\n\n"
            "Generate your subjective memory."
        )

    elif system_id == "decision":
        import decision_prompts as dep
        a_rules = fields.get("accept_rules", dep.PARLEY_ACCEPT_RULES)
        a_schema = fields.get("accept_schema", dep.PARLEY_ACCEPT_SCHEMA)
        system_prompt = f"{a_rules}\n\n{scene_block}\n\n{a_schema}"
        user_prompt = (
            f"Player: {player['name']} (Lord of the Castle)\n"
            f"NPC: {npc['name']} ({', '.join(npc.get('roles') or ['Commoner'])})\n"
            f"NPC Personality: {npc.get('personality_description', 'Reserved, dutiful')}\n"
            f"NPC Relations toward Player: Opinion: {npc.get('opinion', 10)} | Fear: {npc.get('fear', 0)} | Trust: {npc.get('trust', 15)}\n"
            f"Player's Opener: \"A word with you, if you have a moment to spare.\"\n\n"
            "Evaluate NPC parley acceptance."
        )

    elif system_id == "reckoning":
        from db import reckoning
        system_prompt = fields.get("system_prompt", reckoning._SYSTEM)
        user_prompt = (
            f"CONVERSATION IN {scene.get('room_name', 'The Chamber')}:\n"
            f"SOULS PRESENT:\n"
            f"- {player['name']} (Lord; Core Stats: Stress 12, Piety 35, Health 100)\n"
            f"- {npc['name']} ({', '.join(npc.get('roles') or ['Commoner'])}; Core Stats: Stress {npc.get('stress', 0)}, Piety 40; Secret: {npc.get('secret', 'None')})\n\n"
            "TRANSCRIPT:\n"
            f"- ({player['name']}): \"I have heard whispers that you were seen near the abbey after dusk.\"\n"
            f"- ({npc['name']}): \"My lord, I was only delivering tallow to the prior. I swear it on the Cross.\"\n"
            f"- ({player['name']}): \"See that you keep to lawful paths. We have enough trouble without monks complaining.\"\n"
            f"- ({npc['name']}): \"I hear and obey, my lord.\"\n\n"
            "Judge what the conversation did to each participant's inner state and report what was learned."
        )

    elif system_id == "fade":
        from db import fade_scene
        system_prompt = fields.get("system", fade_scene.FADE_SYS)
        user_prompt = fade_scene.fade_user_prompt(
            player, npc,
            nature="coupling",
            room_name=scene.get("room_name", "the solar"),
            hour_phrase="late in the evening by the hearth embers",
            bond_line="They are bound by secret affection and shared confidence.",
            a_sheet="A lord of 32 years, grave in bearing.",
            b_sheet="A soul of gentle voice and quiet resolve.",
            finish_man=player["name"] if player.get("gender") == "M" else npc["name"],
            finish_decided="finish"
        )

    elif system_id == "idle_life":
        from db import idle_engine
        rules = idle_engine.IDLE_STATIC_RULES
        for _part_tab, _part_const in (("be_who_you_are", "IDLE_BE_WHO_YOU_ARE"),
                                       ("body_and_heart", "IDLE_BODY_AND_HEART")):
            _live = getattr(idle_engine, _part_const, None)
            _draft = fields.get(_part_tab)
            if _live and _draft is not None and _draft != _live and _live in rules:
                rules = rules.replace(_live, _draft, 1)
        schema = fields.get("schema", idle_engine.IDLE_STATIC_SCHEMA)
        licence = fields.get("licence", idle_engine.IDLE_ADULT_LICENCE)
        system_prompt = f"{rules}\n\n{schema}"
        age = npc.get("age")
        from db import ages as _ages
        adult_suffix = (f"\n\n{licence}" if (age is not None and age >= _ages.ROMANCE_MIN)
                        or (age is None and _ages.ROMANCE_MIN <= _ages.ADULT_AGE) else "")
        user_prompt = (
            f"You are {npc['name']} ({', '.join(npc.get('roles') or ['Commoner'])}).\n"
            f"Location: {scene.get('room_name', 'The Great Hall')}. Hour: Afternoon (14:30).\n"
            f"Traits: {', '.join(npc.get('visible_traits') or ['Stout'])}\n"
            f"your_body_and_heart: hunger (mild want of food), weariness (rested), company (wishes for a friendly face).\n"
            f"beside_you: {player['name']} (standing by the hearth), a serving maid.\n"
            "people_on_your_mind: A debtor who owes twenty pence for wool.\n"
            "where_your_feet_can_take_you: Great Hall, Kitchen, Inner Bailey, Chapel, Bedchamber.\n\n"
            "Decide what you DO in the next hour."
            f"{adult_suffix}"
        )

    elif system_id == "idle_banter":
        from db import idle_engine
        # (the walk-up opening tab was retired 11-30, PLAN_opener: the preview shows the summons)
        system_prompt = fields.get("summons", idle_engine.IDLE_SUMMONS_STATIC)
        user_prompt = (
            f"You are {npc['name']} ({', '.join(npc.get('roles') or ['Commoner'])}).\n"
            f"Your standing with him: Opinion {npc.get('opinion', 15)}, Trust {npc.get('trust', 20)}.\n"
            f"{player['name']} (the lord) has sent for you."
        )

    elif system_id == "intruder":
        import intruder_prompts as ip
        b_rules = fields.get("bedroom_rules", ip.INTRUDER_BEDROOM_RULES)
        b_schema = fields.get("bedroom_schema", ip.INTRUDER_BEDROOM_SCHEMA)
        system_prompt = (
            f"You are {npc['name']} ({', '.join(npc.get('roles') or ['Commoner'])}) in a grounded medieval life-simulator.\n"
            f"{scene_block}\n"
            f"YOUR PERSONALITY: {npc.get('personality_description', 'Modest, quiet')}\n"
            f"YOUR VISIBLE TRAITS: {', '.join(npc.get('visible_traits') or ['Modest'])}\n"
            f"YOUR FEELINGS TOWARD THE INTRUDER: Opinion {npc.get('opinion', 0)} | Trust {npc.get('trust', 0)} | Fear {npc.get('fear', 20)}\n\n"
            f"{player['name']} has JUST pushed open the door and walked in on you, uninvited. "
            f"{b_rules}\n\n"
            f"{b_schema}"
        )
        user_prompt = "React to the intrusion now."

    elif system_id == "council":
        from db import council_division
        system_prompt = fields.get("division_prompt", council_division.POLL_SYSTEM_HEAD)
        user_prompt = (
            f"--- THE QUESTION BEFORE THE TABLE ---\n"
            f"Moved by {player['name']} (Chair of the Council).\n"
            "\"That twenty stout oak timbers be felled from the high wood to rebuild the mill race before winter.\"\n\n"
            "--- THE DEBATE ---\n"
            f"- ({player['name']}): \"The autumn rains will flood the wheels unless the leat is shored up.\"\n"
            f"- ({npc['name']}): \"The wood is green, my lord, but the flour pays our men. It must be done.\"\n\n"
            f"--- THIS COUNCILLOR ---\n"
            f"Name: {npc['name']} ({', '.join(npc.get('roles') or ['Council Advisor'])})\n"
            f"Traits: {', '.join(npc.get('visible_traits') or ['Prudent'])}\n"
            f"Regard for Lord: Opinion {npc.get('opinion', 20)} | Loyalty High\n\n"
            "Declare your vote now."
        )

    elif system_id == "door_knock":
        from db import door_words
        system_prompt = fields.get("system", door_words.KNOCK_DECISION_SYSTEM)
        user_prompt = door_words.knock_decision_user(
            who=f"{npc['name']}, {', '.join(npc.get('roles') or ['Resident'])}, 34 years of age",
            room_name="their private bedchamber",
            hour_words="the third hour after midnight",
            doing="asleep in bed",
            woken=True,
            barred=False,
            can_open=True
        )

    elif system_id == "pastimes":
        from db import pastime_engine
        json_mode = False
        system_prompt = fields.get("vignette", pastime_engine._VIGNETTE_SYS)
        user_prompt = (
            f"{scene_block}\n"
            "Activity: \"Reading the old church Latin psalter and quiet prayer\"\n"
            "Span: about 3 hours.\n"
            "Happenings during the span:\n"
            "- (14:30) A rain shower drummed against the leaded casement.\n"
            "- (16:15) The chapel bell tolled for vespers across the bailey.\n\n"
            "Write the vignette."
        )

    elif system_id == "letters":
        from db import word
        system_prompt = fields.get("system", word._NEWS_LETTER_SYS)
        user_prompt = json.dumps({
            "sender": {
                "name": npc["name"],
                "station": ", ".join(npc.get("roles") or ["Bailiff"]),
                "nature": npc.get("personality_description", "Careful, observant"),
                "regard_for_lord": "Loyal servant who respects the lord's justice"
            },
            "lord": f"my lord {player['name'].split()[0]}",
            "written_at": "the South Outpost",
            "facts": [
                "Two merchants arrived from Winchester yesterday bearing cloth of Ghent.",
                "The river ferry cable snapped in the gale and awaits mending.",
                "All men on the watch are hale and the gate is barred nightly."
            ]
        }, indent=2)

    elif system_id == "whole_soul":
        from db import whole_soul
        _ws_sys = next(s for s in SYSTEMS_CATALOG if s["id"] == "whole_soul")
        _ws_orig = []
        for _t_ws in _ws_sys["tabs"]:
            _c = _t_ws.get("const")
            if (_c and _t_ws["id"] in fields and _t_ws.get("module") == "db.whole_soul"
                    and isinstance(getattr(whole_soul, _c, None), str)
                    and getattr(whole_soul, _c) != fields[_t_ws["id"]]):
                _ws_orig.append((_c, getattr(whole_soul, _c)))
        with _PREVIEW_LOCK:
            for _c, _v in _ws_orig:
                setattr(whole_soul, _c, fields[next(t["id"] for t in _ws_sys["tabs"] if t.get("const") == _c)])
            try:
                system_prompt = _whole_soul_preview(whole_soul)
            finally:
                for _c, _v in _ws_orig:
                    setattr(whole_soul, _c, _v)
        user_prompt = (
            "DICE ROLLED SEEDS:\n"
            "- Station: Commoner (Blacksmith)\n"
            "- Traits: Patient, Strong-willed, Wary\n"
            "- Dealt Secret Deed: Concealed a deserter in the forge attic three years ago.\n"
            "- Dealt Wound: Lost a younger brother to the sea.\n\n"
            "Return the complete soul JSON object."
        )

    else:
        # No live-built preview for this system yet: show the stored text of
        # every tab (with any unsaved edits), so the author at least sees what
        # an edit changes. Dicts are shown as tables.
        try:
            system = _find_system(system_id)
        except ValueError:
            system = None
        if system is None:
            system_prompt = f"Unknown system {system_id}"
        else:
            json_mode = bool(system.get("json_mode", True))
            blocks = []
            for tab in system["tabs"]:
                try:
                    text = fields[tab["id"]] if tab["id"] in fields else _read_tab(tab)
                except Exception as e:
                    text = f"(could not read: {e})"
                blocks.append(f"=== {tab['name']} ===\n{text}")
            system_prompt = "\n\n".join(blocks)
        user_prompt = ("No live preview for this system yet: the text above is each "
                       "tab as the game holds it, not a prompt built for one turn.")

    gen_time_ms = int((time.time() - t0) * 1000)
    full_prompt = f"{system_prompt}\n\n{'='*30} USER MESSAGE {'='*30}\n\n{user_prompt}"

    sys_tokens = len(system_prompt) // 4
    user_tokens = len(user_prompt) // 4
    total_tokens = sys_tokens + user_tokens
    slot_budget = getattr(main, "DIALOGUE_CTX_PER_SLOT", 8192)
    max_budget = max(3600, slot_budget - 1800 - 2048 - 512)

    return {
        "system_id": system_id,
        "json_mode": json_mode,
        "character": {
            "id": npc.get("id"),
            "name": npc.get("name"),
            "roles": npc.get("roles") or [],
            "is_noble": bool(npc.get("is_noble")),
            "gender": npc.get("gender"),
            "traits": npc.get("visible_traits") or [],
            "stress": npc.get("stress", 0),
            "health": npc.get("health", 100),
        },
        "system_prompt": system_prompt,
        "user_prompt": user_prompt,
        "full_prompt": full_prompt,
        "metrics": {
            "system_tokens": sys_tokens,
            "user_tokens": user_tokens,
            "total_tokens": total_tokens,
            "budget": max_budget,
            "slot_size": slot_budget,
            "budget_percent": round((total_tokens / max(max_budget, 1)) * 100, 1),
            "gen_time_ms": gen_time_ms,
        }
    }


SYSTEMS_CATALOG += [
    _sys("cover_letters", "Cover Letters", "Letters & news", "✉️", "backend/db/account_cover.py, backend/db/council_cover.py, backend/db/instrument_cover.py",
         "The covering letters that go with a document sent to the lord: the steward's monthly account, the chair's word on a sitting he missed, and the line under a sealed instrument (including a blackmail demand).",
         [
             _t("account", "Cover Letter: Account", "The system prompt for the cover letter that accompanies an account of money, sent when such a letter is drafted.",
                "db.account_cover", "ACCOUNT_COVER_SYS", slots=("letter_parts_rule", "gist_field_text",), rebind=("account_cover_reset",)),
             _t("council", "Cover Letter: Council", "The system prompt for the cover letter sent over council business.",
                "db.council_cover", "COUNCIL_COVER_SYS", slots=("letter_parts_rule",), rebind=("council_cover_reset",)),
             _t("council_minutes", "Council Minutes", "The system prompt for the clerk's minutes of a council sitting, written when the sitting rises and shown in the council chamber.",
                "db.council_cover", "COUNCIL_MINUTES_SYS"),
             _t("instrument", "Cover Letter: Instrument", "The system prompt for the cover letter that goes with a written instrument.",
                "db.instrument_cover", "INSTRUMENT_COVER_SYS", slots=("name", "station", "what", "lord", "regard", "personality", "letter_purpose", "gist_field_text",)),
             _t("blackmail", "Cover Letter: Blackmail", "The system prompt for the letter that carries a blackmail demand.",
                "db.instrument_cover", "INSTRUMENT_COVER_BLACKMAIL_SYS", slots=("name", "station", "lord", "regard", "personality", "note", "gist_field_text",)),
         ]),
    _sys("post_reply", "Letter Replies", "Letters & news", "📬", "backend/db/post_engine.py",
         "How a soul answers a letter that has reached them.",
         [
             _t("system", "Letter Reply System", "The system prompt sent when a soul sits down to answer a received letter.",
                "db.post_engine", "POST_REPLY_SYS", slots=("name", "station", "sender_label", "personality", "dossier_note", "letter_parts_rule", "gist_field_text", "answered_gist_field_text", "feelings_text",)),
             _t("dossier_note", "Letter Reply: Dossier Note", "A note placed in the reply prompt about the dossier of the sender.",
                "db.post_engine", "POST_REPLY_DOSSIER_NOTE"),
         ]),
    _sys("memory_gen", "Memory Generation", "Life & memory", "🧠", "backend/db/memory_gen.py",
         "The prompt that writes a soul long-term memories, sent when memories are minted for a character.",
         [
             _t("head", "Memory Head", "Opening of the memory-writing prompt.",
                "db.memory_gen", "MEMORY_SYS_HEAD"),
             _t("rules", "Memory Rules", "The rules for writing the memories.",
                "db.memory_gen", "MEMORY_SYS_RULES"),
             _t("age_voice", "Memory Age Voice", "How the memories sound for the age of the soul.",
                "db.memory_gen", "MEMORY_SYS_AGE_VOICE"),
             _t("count", "Memory Count", "States how many long-term memories to write.",
                "db.memory_gen", "MEMORY_SYS_COUNT", slots=("self_memories",)),
             _t("schema", "Memory Schema", "The JSON output shape for the memories.",
                "db.memory_gen", "MEMORY_SYS_SCHEMA"),
         ]),
    _sys("enrichment", "Soul Enrichment", "World-gen", "🪡", "backend/db/population_engine.py",
         "Fleshing out villagers with voice, wants and secrets after the world is made; sent in batches or one soul at a time.",
         [
             _t("batch_adult", "Batch: Adult Head", "Opening of the batch enrichment prompt for adults.",
                "db.population_engine", "ENRICH_BATCH_ADULT_HEAD", slots=("year",)),
             _t("batch_child", "Batch: Child Head", "Opening of the batch enrichment prompt for children.",
                "db.population_engine", "ENRICH_BATCH_CHILD_HEAD", slots=("year",)),
             _t("batch_schema", "Batch: Schema", "JSON output shape for the batch enrichment.",
                "db.population_engine", "ENRICH_BATCH_SCHEMA"),
             _t("one_adult", "Single: Adult Head", "Opening of the single-soul enrichment prompt for an adult.",
                "db.population_engine", "ENRICH_ONE_ADULT_HEAD", slots=("year",)),
             _t("one_adult_rules", "Single: Adult Rules", "Rules for enriching one adult.",
                "db.population_engine", "ENRICH_ONE_ADULT_RULES"),
             _t("one_adult_secret", "Single: Adult Secret Voice", "How the secret of an adult is voiced.",
                "db.population_engine", "ENRICH_ONE_ADULT_SECRET_VOICE"),
             _t("one_child", "Single: Child Head", "Opening of the single-soul enrichment prompt for a child.",
                "db.population_engine", "ENRICH_ONE_CHILD_HEAD", slots=("year",)),
             _t("one_child_rules", "Single: Child Rules", "Rules for enriching one child.",
                "db.population_engine", "ENRICH_ONE_CHILD_RULES"),
             _t("one_schema", "Single: Schema", "JSON output shape for single-soul enrichment.",
                "db.population_engine", "ENRICH_ONE_SCHEMA"),
         ]),
    _sys("soul", "Soul Sheet", "World-gen", "🧬", "backend/db/soul.py",
         "The prompt that writes the sheet of a soul (traits, wants, reactions) when a character is minted.",
         [
             _t("head", "Soul Head", "Opening of the soul-sheet prompt.",
                "db.soul", "SOUL_SYS_HEAD", slots=("year",)),
             _t("child_note", "Soul Child Note", "Added when the soul is a child.",
                "db.soul", "SOUL_CHILD_NOTE"),
             _t("fields", "Soul Fields", "The fields the sheet must carry.",
                "db.soul", "SOUL_FIELDS"),
             _t("schema", "Soul Schema", "JSON output shape for the soul sheet.",
                "db.soul", "SOUL_SCHEMA", slots=("reactions", "unravelling",)),
         ]),
    _sys("intro_spotlight", "Introduction & Spotlight", "Life & memory", "🔦", "backend/player_api.py",
         "The introduction the new lord of the player is given (charge and slides) and the spotlight in which a soul speaks about themselves.",
         [
             _t("intro_charge", "Intro: Charge", "The charge laid on the lord of the player when the game begins.",
                "player_api", "INTRO_CHARGE_SYS", slots=("year", "tell_it_straight",)),
             _t("intro_slides", "Intro: Slides", "The system prompt that writes the intro slides.",
                "player_api", "INTRO_SLIDES_SYS", slots=("year", "tell_it_straight", "slide_list",)),
             _t("intro_slides_user", "Intro: Slides Request", "Heads the dossier sent with the intro slides request.",
                "player_api", "INTRO_SLIDES_USER", slots=("dossier",)),
             _t("spotlight_self", "Spotlight: Self", "A soul speaks about themselves when put in the spotlight.",
                "player_api", "SPOTLIGHT_SELF_SYS", slots=("sentence_range",)),
             _t("spotlight_secret", "Spotlight: Secret Clause", "Clause added to the spotlight when the soul holds a secret.",
                "player_api", "SPOTLIGHT_SELF_SECRET_CLAUSE"),
             _t("spotlight_babe", "Spotlight: Infant", "The spotlight prompt for an infant.",
                "player_api", "SPOTLIGHT_BABE_SYS"),
             _t("spotlight_soul", "Spotlight: Soul", "The spotlight prompt that writes an inner description of the soul.",
                "player_api", "SPOTLIGHT_SOUL_SYS"),
         ]),
    _sys("ondemand", "On-Demand Soul Minting", "World-gen", "⚡", "backend/main.py",
         "Minting a soul on demand when the player meets someone not yet fleshed out.",
         [
             _t("adult", "On-Demand: Adult Head", "Opening of the prompt that mints an adult on demand.",
                "main", "ONDEMAND_ADULT_SYS_HEAD", slots=("who",)),
             _t("child", "On-Demand: Child Head", "Opening of the prompt that mints a child on demand.",
                "main", "ONDEMAND_CHILD_SYS_HEAD", slots=("who",)),
             _t("one_schema", "On-Demand: Schema", "JSON output shape for one soul minted on demand.",
                "main", "ONDEMAND_ONE_SCHEMA"),
             _t("batch_wrap", "On-Demand: Batch Wrap", "Wraps several on-demand souls into one request.",
                "main", "ONDEMAND_BATCH_WRAP"),
         ]),
]


# ---------------------------------------------------------------------------
# The dialogue prompt's DYNAMIC sections (prompt editor v2, P6)
#
# Built from the template modules' own registries, so a template added there
# shows up here with no catalog edit: dialogue_dynamic_prompts.REGISTRY (main.py's
# sections) and, when present, dialogue_dynamic_ext.EXT_REGISTRY (sections built in
# other modules; each entry names its module). The static tabs above keep their
# ids; each tab carries a `group` the page lists it under and a `when` saying in
# plain words when its text reaches the model.
# ---------------------------------------------------------------------------

STATIC_GROUP = "Static rules (dialogue_prompts.py)"


def _dialogue_dynamic_tabs():
    tabs = []
    sources = [("dyn", "dialogue_dynamic_prompts", "REGISTRY")]
    sources.append(("dynx", "dialogue_dynamic_ext", "EXT_REGISTRY"))
    for prefix, mod_name, reg_name in sources:
        try:
            mod = importlib.import_module(mod_name)
        except ImportError:
            continue
        for e in getattr(mod, reg_name, None) or []:
            when = e.get("when") or "always"
            tabs.append(_t(
                f"{prefix}.{e['id']}", e.get("name") or e["id"],
                f"Appears {when}.",
                e.get("module") or mod_name, e["const"],
                slots=tuple(e.get("slots") or ()),
                group=e.get("group") or "Other sections",
                when=when))
    return tabs


def _attach_dialogue_dynamic():
    dlg = next(s for s in SYSTEMS_CATALOG if s["id"] == "dialogue")
    for t in dlg["tabs"]:
        t.setdefault("group", STATIC_GROUP)
        t.setdefault("when", "always")
    seen = {t["id"] for t in dlg["tabs"]}
    for t in _dialogue_dynamic_tabs():
        if t["id"] not in seen:
            dlg["tabs"].append(t)
            seen.add(t["id"])


_attach_dialogue_dynamic()
