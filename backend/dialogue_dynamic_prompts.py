"""The dialogue prompt's DYNAMIC sections - their fixed wording, as named templates.

PROMPT EDITOR v2. The static blocks of the dialogue prompt live in dialogue_prompts.py; the
sections that carry live data (who is present, the station line, the bound servant's post...)
used to have their prose welded into main.py's f-strings. The fixed wording lives HERE now,
as plain string literals with `{slot}` placeholders; the code in main.py keeps the logic, the
data and the glue between sections, and fills a template with `fill()`.

RULES (the pattern every later lift follows):
  * a template is a plain string literal - parenthesised adjacent "..." pieces are fine; no
    f-string, no `+` of names, no .format - so the prompt editor can save an edit to it;
  * live data arrives through `{slot}` placeholders, filled by `fill()` in a SINGLE pass: a slot
    VALUE that happens to contain "{x}" is never filled again, and any `{word}` whose name is not
    passed is left exactly as written;
  * a template carries no whitespace at its edges: the newlines and indent that frame a line in
    the prompt (and the blank line between sections) stay in the code that places it;
  * code reads a template THROUGH THE MODULE (`ddp.DYN_X`), never `from ... import DYN_X`, so an
    edit saved by the editor reaches the next turn.

REGISTRY lists every template once (id, name, group, const, slots, when) for the editor's
Dynamic tabs. Keep it in prompt order.
"""
import re

_SLOT = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def fill(template, **slots):
    """Fill `{name}` slots in one pass; unknown braces are left alone."""
    return _SLOT.sub(
        lambda m: str(slots[m.group(1)]) if m.group(1) in slots else m.group(0),
        template)


# ============================================================================
# KNOWN FACTS - what this soul knows of the people around them
# (main.get_known_facts_about_others). Headers of SECTIONS 1.1, 2, 3, 4 and the
# fixed lines between the dossiers.
# ============================================================================
DYN_KF_OWN_HEADER = "SECTION 1.1: YOUR OWN CHARACTER PROFILE"

DYN_KF_PRESENT_HEADER = "SECTION 2: CHARACTERS PRESENT IN THE ROOM"

DYN_KF_PRESENT_EMPTY = "* No other characters physically present in the room."

DYN_KF_ROSTER_FORMAL = (
    "- Also at this table, and known to you — their office, and how you "
    "regard them:")

DYN_KF_ROSTER_ROOM = (
    "- Also present in the room (you know them by face; no more than this):")

DYN_PRESENT_KNOWN_OPEN_HEADER = (
    "- Also present here (you know them by face; no more than this):")

DYN_KF_ROSTER_MORE = (
    "* …and {count} more souls about the room, none of them on your mind.")

DYN_KF_MASKED_HEADER = (
    "- Household folk present (known by livery/work, not name):")

DYN_PRESENT_FOLK_OPEN_HEADER = (
    "- Others about (known by dress or work, not name):")

DYN_KF_MASKED_FOOTER = (
    "* Real people who see and hear what passes; mind them before speaking secrets.")

DYN_KF_ABSENT_HEADER = (
    "SECTION 3: OTHER PEOPLE OF IMPORTANCE OUTSIDE THE ROOM (ABSENT)")

DYN_KF_ABSENT_EMPTY = "* No significant absent characters on your mind."

DYN_KF_CONNECTIONS_HEADER = (
    "SECTION 4: ACQUAINTANCES AND PEOPLE YOU HAVE MET (CONNECTION SUMMARY):")

DYN_KF_CONNECTIONS_TRUNCATED = (
    "* (Other household acquaintances omitted for brevity — do not invent them.)")

# ============================================================================
# MENTION RAG - an absent person just named in the talk (main.get_mention_dossiers)
# ============================================================================
DYN_MENTION_HEADER = (
    "SOMEONE ABSENT WAS JUST NAMED (recall only what you truly know):")

DYN_MENTION_KNOWN = (
    "* {name} ({role}) — you know them: "
    "Opinion {opinion}, Trust {trust}, Fear {fear}.")

DYN_MENTION_KNOWN_BARE = "* {name} ({role}) — you know them."

DYN_MENTION_HEARD = (
    "* {name} ({role}) — a name you have heard, but not a "
    "person you personally know; do not invent facts about them.")

# ============================================================================
# SINCE YOU LAST SPOKE (grounding, 2026-11-10; run_dialogue_generation): who has
# left the room or come into it, among those outside the talk, since this soul's
# own last turn of it. Facts only: her earlier words are never touched.
# ============================================================================
DYN_SINCE_SPOKE = "SINCE YOU LAST SPOKE: {changes}."

DYN_SINCE_LEFT = "{names} left the room"

DYN_SINCE_LEFT_OPEN = "{names} walked off"

DYN_SINCE_CAME = "{names} came in"

DYN_SINCE_CAME_OPEN = "{names} walked up"

DYN_SINCE_OTHERS = "others"

# ============================================================================
# THE LAST EXCHANGES (main.format_recent_exchanges)
# ============================================================================
DYN_LAST_EXCHANGES_HEADER = (
    "THE LAST EXCHANGES (what passed between you and what YOU were thinking "
    "— your turn answers this):")

DYN_LAST_EXCHANGES_THOUGHT = "[Your private thought]: {thought}"

DYN_LAST_EXCHANGES_SAID = "[What you said & did]: {said}"

# ============================================================================
# SECTION 1.5 - WHAT JUST HAPPENED, and MOMENTS AGO (run_dialogue_generation)
# ============================================================================
DYN_OUTCOME_DIRECTIVE = (
    "SECTION 1.5: WHAT JUST HAPPENED (the outcome is already decided "
    "— PERFORM it, in your voice, without changing it):\n"
    "  {directive}")

DYN_CONSPIRATOR_DIRECTIVE = "SECTION 1.5: {tell}"

DYN_MOMENTS_AGO = (
    "MOMENTS AGO you were mid-conversation here — it was "
    "interrupted: \"{line}\"")

# ============================================================================
# SECTION 0.6 - STATION (rank is in the room)
# ============================================================================
DYN_STATION_HEADER = "SECTION 0.6: STATION"

# --- how a commoner is told who the noble before them is
DYN_STATION_STANDING_HOUSEHOLD_LORD = (
    "{name} is the {lordship} of this "
    "household — master of your wages, your bed, and "
    "your future")

DYN_STATION_STANDING_LORD = "{name} is the {lordship} of this house"

DYN_STATION_STANDING_TITLED = (
    "{name} is a titled noble far above your "
    "station; under this roof {their} rank "
    "commands courtesy")

DYN_STATION_STANDING_LORD_LAND = (
    "{name} is the {lordship} of these lands, "
    "and you live under {their} rule")

DYN_STATION_STANDING_TITLED_OPEN = (
    "{name} is a titled noble far above your "
    "station; {their} rank commands courtesy "
    "wherever you meet {them}")

# --- a commoner before a noble
DYN_STATION_COMMONER = "You are a commoner; {standing}."

DYN_STATION_COMMONER_DEFERENCE = (
    "Deference is your baseline: proper address, measured words, readiness "
    "to serve. Your traits and relationship scores shape how you defer; low "
    "scores mean dutiful service, never curtness. Earned familiarity is "
    "allowed with a trusted master when the moment permits.")

DYN_STATION_COMMONER_BOLDNESS = (
    "Boldness, cheek, or coldness toward a noble is dangerous — chosen only "
    "with strong cause and courage.")

DYN_STATION_COMMONER_COST = (
    "Feel what you swallow privately in 'thought', even as your spoken words "
    "stay proper.")

# --- a noble before a greater noble
DYN_STATION_NOBLE_OUTRANKED = (
    "You are noble, but {name} outranks you{margin} — your bearing must "
    "show it.")

DYN_STATION_NOBLE_COURTESY = (
    "Courtesy runs upward: proper address, no interruption, disagreement "
    "wrapped in deference. Counsel, hint, or steer from below; flat refusal "
    "or contempt toward a greater lord is a deliberate, costly act.")

DYN_STATION_NOBLE_COST = (
    "Feel swallowed pride privately in 'thought' while keeping your spoken "
    "words courteous.")

# --- the one concrete form-of-address line (either branch)
DYN_ADDRESS_WISH = (
    "they once bade you: \"{wish}\" — honor it with judgment (minding the "
    "company); where it applies it outranks the common form. Address other "
    "nobles properly.")

# NO LONGER PRINTED (user 11-09): the standing wish is stated once, at the prompt
# tail (DYN_ADDRESSED); the station block prints no style line while a wish
# stands. Kept registered so the prompt editor still lists it.
DYN_STATION_STYLE_WISH ="THEIR STANDING WISH ON ADDRESS: {wish_line}"

DYN_STATION_STYLE_MAN = "Address him as 'my lord' / 'm'lord'."

DYN_STATION_STYLE_WOMAN = "Address her as 'my lady' / 'm'lady'."

# ============================================================================
# YOUR POST - one line in SECTION 1 for a bound servant / a household knight
# ============================================================================
DYN_POST_SERVANT = (
    "YOUR POST: You are the bound {kind} and body "
    "servant of {name}{title_part} — you wake "
    "{him} of a morning, lay out {his} clothes, run "
    "{his} errands and carry {his} words about the "
    "castle, call {him} to dinner and supper, and ride "
    "with {him} when bidden. Asked whether you are "
    "{his} {kind}: you are, and say so with pride.")

DYN_POST_KNIGHT = (
    "YOUR POST: You are a sworn knight of the household of "
    "{name}{title_part} — you hold no "
    "land of your own; you live in {his} hall at {his} charge, "
    "draw {his} pay, and owe {him} your sword: to keep "
    "{his} hall, ride {his} roads, and ride with {his} "
    "host when {he} musters you. "
    "Your present duty: {duty}. Your honour is your name, and "
    "your faith to {him} is the whole of it.")

# the knight's present duty, one phrase per duty on the roster
DYN_POST_KNIGHT_DUTY_HALL = "at home in {his} hall, at {his} call"
DYN_POST_KNIGHT_DUTY_PATROL = "riding patrol on {his} roads"
DYN_POST_KNIGHT_DUTY_ESCORT = "set to escort travellers on {his} roads"
DYN_POST_KNIGHT_DUTY_RIDING = "riding with {his} host to war"
DYN_POST_KNIGHT_DUTY_WITH_LORD = "riding at {his} side on {his} journey"
DYN_POST_KNIGHT_DUTY_CAPTIVE = "a captive, held by the enemy"


REGISTRY = [
    {"id": "kf_own_header", "name": "Your own profile - header", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_OWN_HEADER", "slots": (),
     "when": "always - the heading over the soul's own profile"},
    {"id": "kf_present_header", "name": "Present in the room - header", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_PRESENT_HEADER", "slots": (),
     "when": "always - the heading over the dossiers of those present (letters reuse it as their reader heading)"},
    {"id": "kf_present_empty", "name": "Present in the room - nobody", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_PRESENT_EMPTY", "slots": (),
     "when": "only when no other soul is physically present"},
    {"id": "kf_roster_formal", "name": "Roster of the table - lead line", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_ROSTER_FORMAL", "slots": (),
     "when": "only at a seated gathering (a council), over the one-line roster of colleagues past the dossier cap"},
    {"id": "kf_roster_room", "name": "Roster of the room - lead line", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_ROSTER_ROOM", "slots": (),
     "when": "only in an ordinary room with more souls present than get a full dossier"},
    {"id": "present_known_open_header", "name": "Roster outdoors - lead line", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_PRESENT_KNOWN_OPEN_HEADER", "slots": (),
     "when": "only outdoors (street/grounds) with more souls present than get a full dossier"},
    {"id": "kf_roster_more", "name": "Roster - the rest of the room", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_ROSTER_MORE", "slots": ("count",),
     "when": "only when the roster itself runs past its cap of 25"},
    {"id": "kf_masked_header", "name": "Household folk in livery - lead line", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_MASKED_HEADER", "slots": (),
     "when": "only when servants with no character sheet stand in the room"},
    {"id": "present_folk_open_header", "name": "Others about outdoors - lead line", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_PRESENT_FOLK_OPEN_HEADER", "slots": (),
     "when": "only outdoors (street/grounds) when unnamed folk with no character sheet stand nearby"},
    {"id": "kf_masked_footer", "name": "Household folk in livery - they hear", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_MASKED_FOOTER", "slots": (),
     "when": "only when servants with no character sheet stand in the room"},
    {"id": "kf_absent_header", "name": "Absent people of importance - header", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_ABSENT_HEADER", "slots": (),
     "when": "always - the heading over the absent dossiers"},
    {"id": "kf_absent_empty", "name": "Absent people - nobody", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_ABSENT_EMPTY", "slots": (),
     "when": "only when no absent person is on the soul's mind"},
    {"id": "kf_connections_header", "name": "Acquaintances - header", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_CONNECTIONS_HEADER", "slots": (),
     "when": "only when the soul has met people who are neither present nor given a dossier"},
    {"id": "kf_connections_truncated", "name": "Acquaintances - not all listed", "group": "Known facts (sections 1.1-4)",
     "const": "DYN_KF_CONNECTIONS_TRUNCATED", "slots": (),
     "when": "only when the acquaintance list hit its runaway cap"},
    {"id": "mention_header", "name": "Someone absent was just named - header", "group": "Mention recall",
     "const": "DYN_MENTION_HEADER", "slots": (),
     "when": "only when the talk so far names an absent person the soul has not already been given"},
    {"id": "mention_known", "name": "Named absent person - met", "group": "Mention recall",
     "const": "DYN_MENTION_KNOWN", "slots": ("name", "role", "opinion", "trust", "fear"),
     "when": "per named absent person the soul has met"},
    {"id": "mention_known_bare", "name": "Named absent person - met, feelings unreadable", "group": "Mention recall",
     "const": "DYN_MENTION_KNOWN_BARE", "slots": ("name", "role"),
     "when": "per named absent person the soul has met, when their relation could not be read"},
    {"id": "mention_heard", "name": "Named absent person - only heard of", "group": "Mention recall",
     "const": "DYN_MENTION_HEARD", "slots": ("name", "role"),
     "when": "per named absent person the soul has never met"},
    {"id": "since_spoke", "name": "Since you last spoke - who came and went", "group": "Recent talk",
     "const": "DYN_SINCE_SPOKE", "slots": ("changes",),
     "when": "only when, since this soul's own last turn of the talk, someone outside the talk left her "
             "room or came into it (changes is the clauses below, joined); right before the last exchanges"},
    {"id": "since_left", "name": "Since you last spoke - left the room", "group": "Recent talk",
     "const": "DYN_SINCE_LEFT", "slots": ("names",),
     "when": "the clause for those who have gone indoors (at most three named, then 'and others')"},
    {"id": "since_left_open", "name": "Since you last spoke - walked off outdoors", "group": "Recent talk",
     "const": "DYN_SINCE_LEFT_OPEN", "slots": ("names",),
     "when": "the clause for those who have walked off outdoors"},
    {"id": "since_came", "name": "Since you last spoke - came in", "group": "Recent talk",
     "const": "DYN_SINCE_CAME", "slots": ("names",),
     "when": "the clause for those who have come in indoors (at most three named, then 'and others')"},
    {"id": "since_came_open", "name": "Since you last spoke - walked up outdoors", "group": "Recent talk",
     "const": "DYN_SINCE_CAME_OPEN", "slots": ("names",),
     "when": "the clause for those who have walked up outdoors"},
    {"id": "since_others", "name": "Since you last spoke - the rest", "group": "Recent talk",
     "const": "DYN_SINCE_OTHERS", "slots": (),
     "when": "the last item of a clause's names when more than three came or went"},
    {"id": "last_exchanges_header", "name": "The last exchanges - header", "group": "Recent talk",
     "const": "DYN_LAST_EXCHANGES_HEADER", "slots": (),
     "when": "whenever there is recent talk to show"},
    {"id": "last_exchanges_thought", "name": "The last exchanges - own thought", "group": "Recent talk",
     "const": "DYN_LAST_EXCHANGES_THOUGHT", "slots": ("thought",),
     "when": "beside each of the soul's own earlier lines that carried a private thought"},
    {"id": "last_exchanges_said", "name": "The last exchanges - own line", "group": "Recent talk",
     "const": "DYN_LAST_EXCHANGES_SAID", "slots": ("said",),
     "when": "beside each of the soul's own earlier lines that carried a private thought"},
    {"id": "outcome_directive", "name": "Section 1.5 - what just happened", "group": "What just happened",
     "const": "DYN_OUTCOME_DIRECTIVE", "slots": ("directive",),
     "when": "only when a decided outcome (a challenge, a doom) is handed to the soul to perform"},
    {"id": "conspirator_directive", "name": "Section 1.5 - a conspirator's tell", "group": "What just happened",
     "const": "DYN_CONSPIRATOR_DIRECTIVE", "slots": ("tell",),
     "when": "only when no outcome is decided and the soul is a conspirator in its fort"},
    {"id": "moments_ago", "name": "Moments ago - an interrupted talk", "group": "What just happened",
     "const": "DYN_MOMENTS_AGO", "slots": ("line",),
     "when": "only when the soul was mid-conversation with another soul here and it was interrupted"},
    {"id": "station_header", "name": "Section 0.6 - station header", "group": "Station",
     "const": "DYN_STATION_HEADER", "slots": (),
     "when": "whenever a station block is shown (commoner before a noble, or noble before a greater noble)"},
    {"id": "station_standing_household_lord", "name": "Station - the player is the household's lord", "group": "Station",
     "const": "DYN_STATION_STANDING_HOUSEHOLD_LORD", "slots": ("name", "lordship"),
     "when": "a commoner of the household before the lord or lady of the house"},
    {"id": "station_standing_lord", "name": "Station - the player is lord of the house", "group": "Station",
     "const": "DYN_STATION_STANDING_LORD", "slots": ("name", "lordship"),
     "when": "a commoner not of the household before the lord or lady of the house"},
    {"id": "station_standing_titled", "name": "Station - a titled noble above you", "group": "Station",
     "const": "DYN_STATION_STANDING_TITLED", "slots": ("name", "their"),
     "when": "a commoner before a noble who is not lord of this house"},
    {"id": "station_standing_lord_land", "name": "Station - the player holds these lands", "group": "Station",
     "const": "DYN_STATION_STANDING_LORD_LAND", "slots": ("name", "lordship", "their"),
     "when": "a commoner before the lord or lady who holds the land they live in (when not in their keep household)"},
    {"id": "station_standing_titled_open", "name": "Station - a titled noble above you (outdoors)", "group": "Station",
     "const": "DYN_STATION_STANDING_TITLED_OPEN", "slots": ("name", "their", "them"),
     "when": "a commoner outdoors before a titled noble who does not hold their lands"},
    {"id": "station_commoner", "name": "Station - you are a commoner", "group": "Station",
     "const": "DYN_STATION_COMMONER", "slots": ("standing",),
     "when": "only when the soul is a commoner and the player is a noble they know"},
    {"id": "station_commoner_deference", "name": "Station - commoner: deference", "group": "Station",
     "const": "DYN_STATION_COMMONER_DEFERENCE", "slots": (),
     "when": "only when the soul is a commoner and the player is a noble they know"},
    {"id": "station_commoner_boldness", "name": "Station - commoner: boldness", "group": "Station",
     "const": "DYN_STATION_COMMONER_BOLDNESS", "slots": (),
     "when": "only when the soul is a commoner and the player is a noble they know"},
    {"id": "station_commoner_cost", "name": "Station - commoner: the cost of swallowing", "group": "Station",
     "const": "DYN_STATION_COMMONER_COST", "slots": (),
     "when": "only when the soul is a commoner and the player is a noble they know"},
    {"id": "station_noble_outranked", "name": "Station - a greater noble", "group": "Station",
     "const": "DYN_STATION_NOBLE_OUTRANKED", "slots": ("name", "margin"),
     "when": "only when the soul is noble and the player is a noble of higher title (margin is ' by a wide margin' when two tiers up)"},
    {"id": "station_noble_courtesy", "name": "Station - noble: courtesy runs upward", "group": "Station",
     "const": "DYN_STATION_NOBLE_COURTESY", "slots": (),
     "when": "only when the soul is noble and the player is a noble of higher title"},
    {"id": "station_noble_cost", "name": "Station - noble: the cost of swallowing", "group": "Station",
     "const": "DYN_STATION_NOBLE_COST", "slots": (),
     "when": "only when the soul is noble and the player is a noble of higher title"},
    {"id": "address_wish", "name": "Standing wish on address - the wish", "group": "Station",
     "const": "DYN_ADDRESS_WISH", "slots": ("wish",),
     "when": "only when the player once told this soul how to address them"},
    {"id": "station_style_wish", "name": "Station - the standing wish line", "group": "Station",
     "const": "DYN_STATION_STYLE_WISH", "slots": ("wish_line",),
     "when": "only in a station block, and only when the player once told this soul how to address them"},
    {"id": "station_style_man", "name": "Station - address a man", "group": "Station",
     "const": "DYN_STATION_STYLE_MAN", "slots": (),
     "when": "only in a station block, with no standing wish, when the player is a man"},
    {"id": "station_style_woman", "name": "Station - address a woman", "group": "Station",
     "const": "DYN_STATION_STYLE_WOMAN", "slots": (),
     "when": "only in a station block, with no standing wish, when the player is a woman"},
    {"id": "post_servant", "name": "Your post - bound servant", "group": "Your post",
     "const": "DYN_POST_SERVANT", "slots": ("kind", "name", "title_part", "him", "his"),
     "when": "only when the soul is a bound page or handmaid of a living lord (title_part is ' (Title)' or empty)"},
    {"id": "post_knight", "name": "Your post - household knight", "group": "Your post",
     "const": "DYN_POST_KNIGHT", "slots": ("name", "title_part", "his", "him", "he", "duty"),
     "when": "only when the soul is a sworn knight of the player's household (title_part is ' (Title)' or empty)"},
    {"id": "post_knight_duty_hall", "name": "Knight's duty - at the hall", "group": "Your post",
     "const": "DYN_POST_KNIGHT_DUTY_HALL", "slots": ("his",),
     "when": "the knight's duty is the hall (also the fallback for an unknown duty)"},
    {"id": "post_knight_duty_patrol", "name": "Knight's duty - patrol", "group": "Your post",
     "const": "DYN_POST_KNIGHT_DUTY_PATROL", "slots": ("his",),
     "when": "the knight's duty is patrol"},
    {"id": "post_knight_duty_escort", "name": "Knight's duty - escort", "group": "Your post",
     "const": "DYN_POST_KNIGHT_DUTY_ESCORT", "slots": ("his",),
     "when": "the knight's duty is escort"},
    {"id": "post_knight_duty_riding", "name": "Knight's duty - riding to war", "group": "Your post",
     "const": "DYN_POST_KNIGHT_DUTY_RIDING", "slots": ("his",),
     "when": "the knight rides with the host"},
    {"id": "post_knight_duty_with_lord", "name": "Knight's duty - at the lord's side", "group": "Your post",
     "const": "DYN_POST_KNIGHT_DUTY_WITH_LORD", "slots": ("his",),
     "when": "the knight rides beside the lord on a journey"},
    {"id": "post_knight_duty_captive", "name": "Knight's duty - captive", "group": "Your post",
     "const": "DYN_POST_KNIGHT_DUTY_CAPTIVE", "slots": (),
     "when": "the knight is a captive of the enemy"},
]


# ============================================================================
# P3 - region B of run_dialogue_generation: the cached knowledge half and the
# volatile joiner/entry notes. Same rules; appended after region A.
# ============================================================================

# ============================================================================
# SECTION 0.95 - YOUR OWN THREAD (schedule, a word given, aim, business)
# ============================================================================
DYN_THREAD_HEADER = "SECTION 0.95: YOUR OWN THREAD"

# --- the schedule line, inside a castle (the room the rota deals her vs the room she stands in)
DYN_THREAD_SCHED_HERE = (
    "Schedule this hour: {act}, in {room} (here now). Keep to it or drift "
    "per your nature; to leave, excuse yourself and set leave_room true.")

DYN_THREAD_SCHED_ELSEWHERE = (
    "Schedule this hour: {act}, in {room} — but you are {here}here, away "
    "from it. Speak from where you stand; if duty pulls, excuse yourself "
    "(set leave_room true).")

# --- the schedule line, off a castle roof (the duty's label only)
DYN_THREAD_DUTY_HERE = (
    "Schedule this hour: {duty} (at it here now). Stay with it or drift "
    "per your nature; to leave, excuse yourself (set leave_room true).")

DYN_THREAD_DUTY_AWAY = (
    "Schedule this hour: {duty} — but you are HERE, away from that task. "
    "Speak from where you stand; if duty pulls, excuse yourself (set "
    "leave_room true).")

_LEAVE_ROOM_CLAUSE_RE = re.compile(
    r";\s*(?:to leave,\s*excuse yourself\s*(?:and\s+set|\(set)\s+leave_room\s+true\)?|"
    r"if duty pulls,\s*excuse yourself\s*\(set\s+leave_room\s+true\))\.?",
    re.IGNORECASE)


def thread_sched_line(template, *, formal_council=None, **slots):
    """Fill a DYN_THREAD_SCHED_* / DYN_THREAD_DUTY_* template, suppressing the
    `leave_room true` instruction during formal council sittings (where grammar
    already locks `leave_room: False`)."""
    if formal_council is None:
        try:
            import parley_session as _ps_ts
            formal_council = bool(_ps_ts.formal_is_council())
        except Exception:
            formal_council = False
    line = fill(template, **slots)
    if formal_council:
        line = _LEAVE_ROOM_CLAUSE_RE.sub(".", line).rstrip()
        if not line.endswith("."):
            line += "."
    return line

DYN_THREAD_WORD = (
    "A WORD YOU GAVE YOURSELF — {word}. Leave 'resolve' null to keep it, "
    "name the same place to renew it, or set it down and go back to your "
    "schedule.")

DYN_THREAD_AIM = (
    "Private aim: \"{aim}\" (colors your thoughts/choices; do not blurt it).")

DYN_THREAD_STATE = (
    "Current business: \"{state}\" (mention only if relevant).")

# ============================================================================
# YOUR PROCEDURAL MEMORIES & RECOLLECTIONS, and SUMMONED RECOLLECTIONS
# ============================================================================
DYN_MEM_HEADER = "YOUR PROCEDURAL MEMORIES & RECOLLECTIONS:"

DYN_MEM_STM_HEADER = (
    "* SHORT-TERM MEMORIES (Witnessed events from the last 2 days):")

DYN_MEM_STM_EMPTY = (
    "* SHORT-TERM MEMORIES: No significant events witnessed in the last 2 days.")

DYN_MEM_LTM_HEADER = (
    "* LONG-TERM MEMORIES (Important past recollections, decay-sorted):")

DYN_MEM_LTM_EMPTY = (
    "* LONG-TERM MEMORIES: No significant long-term recollections stored.")

DYN_MEM_SUMMONED_HEADER = (
    "* SUMMONED RECOLLECTIONS (Older decayed memories related to current topics):")

# ============================================================================
# THE MOMENT, YOUR WITS, WHO YOU ARE & HOW YOU SPEAK, SECTION 1
# ============================================================================
DYN_MOMENT = (
    "THE MOMENT — it is now {clock}, "
    "{phase}{date_clause}.")

DYN_WITS_IMBECILE = (
    "YOUR WITS (these outweigh everything else about your voice): you are an "
    "imbecile. You speak in short, plain bursts — ten words is a long "
    "sentence for you. You lose the thread of clever talk, take "
    "figures of speech at face value, muddle names and sums, and "
    "answer the question you THINK was asked. Scheming, wordplay and "
    "courtly flourish are beyond you; what you have instead is blunt, "
    "guileless honesty and a slow, literal kindness or temper.")

DYN_WITS_SLOW = (
    "YOUR WITS: you are slow-witted. Plain words, plain thoughts; "
    "long words and layered schemes slip past you, and rather than "
    "pretend otherwise you say so plainly or fall quiet.")

DYN_IDENTITY_HEADER = "===================== WHO YOU ARE ====================="

DYN_IDENTITY_INTRO = (
    "You are {name}, {role_desc}. Be this one person in 1066 — ordinary, "
    "brief, or uncertain answers are honest when they fit.")

DYN_SPEAK_HEADER = (
    "HOW YOU SPEAK (voice habit — invent fresh words every turn, never reuse "
    "phrases from here):")

DYN_PROFILE_HEADER = "SECTION 1: YOUR PERSONAL PROFILE"

DYN_PROFILE_STATUS = "* Social Status: {status}."

DYN_PROFILE_VISIBLE = "* Visible Traits: {traits}"

DYN_PROFILE_HIDDEN = "* Hidden Traits / Subconscious Conditions: {traits}"

DYN_PROFILE_SEXUALITY = "* Sexuality: {sexuality} | Piety: {piety}"

DYN_PROFILE_WEALTH = (
    "* Troops: {troops} (Purse, Stress & Health under YOUR HEART RIGHT NOW)")

DYN_PROFILE_TITLES = "* Titles Held: {titles}"

DYN_PROFILE_SUCCESSION = "* Line of Succession: {succession}"

# ============================================================================
# SECTION 0.7 LOCAL KNOWLEDGE and SECTIONS 0.75-0.78 (the keep's own facts)
# ============================================================================
DYN_LOCAL_HEADER = "SECTION 0.7: LOCAL KNOWLEDGE"

DYN_LOCAL_TROUBLE = (
    "Everyone in this county knows: {trouble}. It is common talk; speak of "
    "it only if it comes up, as you would.")

DYN_LOCAL_RULED = (
    "Also common talk in this county: {lines}"
    ". Speak of it as any local would if the talk turns that "
    "way.")

DYN_LOCAL_WORKS = (
    "Known to everyone in your own place: {lines}"
    ". Speak of it as any local would if the talk turns that "
    "way.")

DYN_LOCAL_TOWN = (
    "What every soul of this town grows up knowing about it: {lines} "
    "It is your own place: you take its part, and it colours how you "
    "speak of its work, its neighbours and its past when the talk "
    "turns that way.")

DYN_SHOP_COUNTER_HEADER = "SECTION 0.75: YOUR COUNTER"

DYN_SHOP_STALL_HEADER = "SECTION 0.752: YOUR STALL"

DYN_SHOP_HOUSE_HEADER = "SECTION 0.755: YOUR HOUSE"

DYN_SHOP_WAGES_HEADER = "SECTION 0.76: YOUR WAGES"

DYN_SHOP_CHEST_HEADER = "SECTION 0.77: THE CHEST"

DYN_SHOP_COURT_HEADER = (
    "SECTION 0.775a: THE STATE OF THE HOUSE\n"
    "  (What you yourself know of the lordship you rule or "
    "serve. These are YOUR affairs: when you are asked how "
    "the house or the lands fare, answer from them, in your "
    "own words, as frankly as your nature and the asker "
    "allow.)")

DYN_SHOP_STORES_HEADER = "SECTION 0.775: THE STORES"

DYN_SHOP_TRADE_HEADER = "SECTION 0.78: YOUR TRADE"

DYN_SHOP_WORKS_HEADER = "SECTION 0.785: THE LORD'S WORKS, WHICH YOU OVERSEE"

# ============================================================================
# SECTION 0.8 AWAY FROM THE KEEP, 0.9 WORD OF THE ROAD, 0.96 YOU CHAIR THIS COUNCIL
# ============================================================================
DYN_AWAY_HEADER = "SECTION 0.8: AWAY FROM THE KEEP"

DYN_AWAY_BODY = (
    "Travelling (away from the keep): {roster}. Speak of them freely if "
    "relevant, but do not treat them as present.")

DYN_ROAD_HEADER = "SECTION 0.9: WORD OF THE ROAD"

# The keeper's book of tonight's beds (bug inbox 11-12: the lord took a room
# at the counter, forgot which, woke the keeper — who did not know and made one
# up). Read from the house's own ledger, so the keeper knows a counter booking
# as surely as one made in talk; guests named only as THIS keeper knows them.
DYN_HOUSE_LEDGER = (
    "YOUR LEDGER - the beds let in your house, each held until the noon it is paid to: {entries}. "
    "A guest who asks where he sleeps is answered from it.")
DYN_HOUSE_LEDGER_UNNAMED = "{who}, whose name you do not have"

# A companion lodged with the lord knows where she sleeps tonight.
DYN_ROAD_LODGING_SHARED = "You share {room} at {house} with the lord, the bed held until noon."
DYN_ROAD_LODGING_APART = (
    "Your bed is in {room} at {house}, held until noon; the lord's is in {lord_room}.")

DYN_CHAIR_HEADER = "SECTION 0.96: YOU CHAIR THIS COUNCIL"

DYN_CHAIR_OFFICE = (
    "* The board sits under YOUR hand. You are not merely one "
    "voice at it — keeping the sitting moving is your office, and "
    "the table will drift without you.")

DYN_CHAIR_MATTER = (
    "* Hold them to the matter. If the talk has wandered off it, "
    "say so plainly and bring it back.")

DYN_CHAIR_SILENT = (
    "* DRAW OUT THE SILENT BY NAME. If a councillor has sat "
    "quiet and the question touches their office, call on them "
    "outright by their own name, never by the title of their office. Naming someone "
    "hands them the floor; it is the chief instrument you have, "
    "and a chair who never uses it is not chairing.")

DYN_CHAIR_SUMMARY = (
    "* Sum up where the table stands before moving on, so it "
    "does not chew the same ground twice: what has been urged for "
    "and against, and what is truly settled. Nothing is settled by "
    "talk alone; only your lord's own decree or a vote of the table "
    "settles a thing, and you never declare as agreed or ordered what "
    "neither has decided.")

DYN_CHAIR_QUESTION = (
    "* Keep the table on the active matter; once the voices have "
    "been heard, ask your lord whether to put a motion to the floor "
    "rather than calling a vote on your own.")

DYN_CHAIR_DEFER = (
    "* Defer to your lord — he may take the matter from you at "
    "any moment, and you give way without complaint. Between his "
    "words, the running of the sitting is yours.")

DYN_CHAIR_BEFORE_TABLE = (
    "* The question presently before the table: {matter}")

# ============================================================================
# FACTS YOU KNOW ABOUT OTHERS - the preamble; the joiner and entry-reason notes
# ============================================================================
DYN_FACTS_HEADER = (
    "FACTS YOU KNOW ABOUT OTHERS (based on family ties, proximity, and familiarity):")

DYN_FACTS_HOWTO = (
    "FEELINGS (-100 to +100: opinion, trust, fear, attraction, esteem): "
    "Your own feelings are exact (+70 is far warmer than +15; never state "
    "numbers aloud). Others' feelings toward you are your approximate read "
    "of their bearing (and can be wrong). The Player's feelings toward you "
    "are unknowable.")

DYN_JOINER_NOTE = (
    "NOTE: You just joined this talk; earlier lines passed before you "
    "arrived, and a question put then was put to someone else, not you. "
    "Show yourself stepping in before your first words.")

DYN_ENTRY_REASON = (
    "HOW YOU CAME INTO THIS TALK: {why}. Open from what brought you; you "
    "are not puzzled to be here.")

# The seeker's first turn (PLAN_opener, user 2026-11-30: no pre-written walk-up
# line; she speaks first IN the talk, knowing who stands there). Her own private
# reckoning from the decision to seek the lord out - on her first THREE turns,
# as long as her own thoughts stay in the last exchanges (main
# format_recent_exchanges own_turns=3; user 2026-11-30: "survive at least 3
# turns like a normal thought block"). Slot: {reasoning}.
DYN_SEEK_MIND = (
    "WHAT YOU CAME WITH (your own thoughts as you set out to find them, private "
    "to you): {reasoning}. You see now who else stands here; weigh how much of "
    "it to say before them.")


_P3_GROUP_THREAD = "Your own thread (section 0.95)"
_P3_GROUP_MEM = "Memories"
_P3_GROUP_ID = "Who you are / the moment (identity block)"
_P3_GROUP_KEEP = "The keep's own facts (sections 0.7-0.96)"
_P3_GROUP_NOTES = "Facts preamble and talk-entry notes"

REGISTRY += [
    {"id": "thread_header", "name": "Section 0.95 - your own thread: header", "group": _P3_GROUP_THREAD,
     "const": "DYN_THREAD_HEADER", "slots": (),
     "when": "only when the soul has any thread line to show (schedule, a word, an aim, goals, decisions)"},
    {"id": "thread_sched_here", "name": "Schedule - in the room the rota deals you", "group": _P3_GROUP_THREAD,
     "const": "DYN_THREAD_SCHED_HERE", "slots": ("act", "room"),
     "when": "only under a castle roof, at a duty, when the soul stands in the very room the rota deals her"},
    {"id": "thread_sched_elsewhere", "name": "Schedule - not in the room the rota deals you", "group": _P3_GROUP_THREAD,
     "const": "DYN_THREAD_SCHED_ELSEWHERE", "slots": ("act", "room", "here"),
     "when": "only under a castle roof, at a duty, when the soul stands in another room than the rota deals her (here is 'in <room>, ' or empty)"},
    {"id": "thread_duty_here", "name": "Schedule - at the duty's place", "group": _P3_GROUP_THREAD,
     "const": "DYN_THREAD_DUTY_HERE", "slots": ("duty",),
     "when": "only off a castle roof (or when the room could not be read), at a duty, when the soul is at its place"},
    {"id": "thread_duty_away", "name": "Schedule - away from the duty's place", "group": _P3_GROUP_THREAD,
     "const": "DYN_THREAD_DUTY_AWAY", "slots": ("duty",),
     "when": "only off a castle roof, at a duty, when the soul is NOT at its place"},
    {"id": "thread_word", "name": "A word you gave yourself", "group": _P3_GROUP_THREAD,
     "const": "DYN_THREAD_WORD", "slots": ("word",),
     "when": "only while the soul holds a standing resolve (rides the volatile half, not the cached thread)"},
    {"id": "thread_aim", "name": "Your private aim", "group": _P3_GROUP_THREAD,
     "const": "DYN_THREAD_AIM", "slots": ("aim",),
     "when": "only when the soul has a standing aim (a soul in a dark thread gets a veiled aim instead)"},
    {"id": "thread_state", "name": "Where your business stands", "group": _P3_GROUP_THREAD,
     "const": "DYN_THREAD_STATE", "slots": ("state",),
     "when": "only when the soul has a current errand state"},
    {"id": "mem_header", "name": "Memories - header", "group": _P3_GROUP_MEM,
     "const": "DYN_MEM_HEADER", "slots": (),
     "when": "always - the heading over the soul's memories"},
    {"id": "mem_stm_header", "name": "Short-term memories - header", "group": _P3_GROUP_MEM,
     "const": "DYN_MEM_STM_HEADER", "slots": (),
     "when": "only when the soul witnessed something in the last 2 days"},
    {"id": "mem_stm_empty", "name": "Short-term memories - none", "group": _P3_GROUP_MEM,
     "const": "DYN_MEM_STM_EMPTY", "slots": (),
     "when": "only when nothing was witnessed in the last 2 days"},
    {"id": "mem_ltm_header", "name": "Long-term memories - header", "group": _P3_GROUP_MEM,
     "const": "DYN_MEM_LTM_HEADER", "slots": (),
     "when": "only when the soul has long-term memories stored"},
    {"id": "mem_ltm_empty", "name": "Long-term memories - none", "group": _P3_GROUP_MEM,
     "const": "DYN_MEM_LTM_EMPTY", "slots": (),
     "when": "only when the soul has no long-term memories stored"},
    {"id": "mem_summoned_header", "name": "Summoned recollections - header", "group": _P3_GROUP_MEM,
     "const": "DYN_MEM_SUMMONED_HEADER", "slots": (),
     "when": "only when older decayed memories overlap the talk (rides the volatile half)"},
    {"id": "moment", "name": "The moment - clock and phase", "group": _P3_GROUP_ID,
     "const": "DYN_MOMENT", "slots": ("clock", "phase", "date_clause"),
     "when": "always - the first line of the moment (calendar, light and door clauses follow it from code)"},
    {"id": "wits_imbecile", "name": "Your wits - imbecile", "group": _P3_GROUP_ID,
     "const": "DYN_WITS_IMBECILE", "slots": (),
     "when": "only when the soul carries the Imbecile trait"},
    {"id": "wits_slow", "name": "Your wits - slow-witted", "group": _P3_GROUP_ID,
     "const": "DYN_WITS_SLOW", "slots": (),
     "when": "only when the soul carries the Unintelligent trait (and not Imbecile)"},
    {"id": "identity_header", "name": "Who you are - banner", "group": _P3_GROUP_ID,
     "const": "DYN_IDENTITY_HEADER", "slots": (),
     "when": "always - the banner over the identity block"},
    {"id": "identity_intro", "name": "Who you are - the world and your size in it", "group": _P3_GROUP_ID,
     "const": "DYN_IDENTITY_INTRO", "slots": ("name", "role_desc"),
     "when": "always - first line of the identity block"},
    {"id": "speak_header", "name": "How you speak - lead line", "group": _P3_GROUP_ID,
     "const": "DYN_SPEAK_HEADER", "slots": (),
     "when": "always - over the soul's described voice"},
    {"id": "profile_header", "name": "Section 1 - your personal profile: header", "group": _P3_GROUP_ID,
     "const": "DYN_PROFILE_HEADER", "slots": (),
     "when": "always"},
    {"id": "profile_status", "name": "Profile - social status", "group": _P3_GROUP_ID,
     "const": "DYN_PROFILE_STATUS", "slots": ("status",),
     "when": "always (status is Noble or Commoner)"},
    {"id": "profile_visible", "name": "Profile - visible traits", "group": _P3_GROUP_ID,
     "const": "DYN_PROFILE_VISIBLE", "slots": ("traits",),
     "when": "always"},
    {"id": "profile_hidden", "name": "Profile - hidden traits", "group": _P3_GROUP_ID,
     "const": "DYN_PROFILE_HIDDEN", "slots": ("traits",),
     "when": "always"},
    {"id": "profile_sexuality", "name": "Profile - sexuality and piety", "group": _P3_GROUP_ID,
     "const": "DYN_PROFILE_SEXUALITY", "slots": ("sexuality", "piety"),
     "when": "always"},
    {"id": "profile_wealth", "name": "Profile - wealth and troops", "group": _P3_GROUP_ID,
     "const": "DYN_PROFILE_WEALTH", "slots": ("troops",),
     "when": "always"},
    {"id": "profile_titles", "name": "Profile - titles held", "group": _P3_GROUP_ID,
     "const": "DYN_PROFILE_TITLES", "slots": ("titles",),
     "when": "always"},
    {"id": "profile_succession", "name": "Profile - line of succession", "group": _P3_GROUP_ID,
     "const": "DYN_PROFILE_SUCCESSION", "slots": ("succession",),
     "when": "always"},
    {"id": "local_header", "name": "Section 0.7 - local knowledge: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_LOCAL_HEADER", "slots": (),
     "when": "only when the county has something common to say (a trouble, its stores, prices, the coin's worth)"},
    {"id": "local_trouble", "name": "Local knowledge - the county's trouble", "group": _P3_GROUP_KEEP,
     "const": "DYN_LOCAL_TROUBLE", "slots": ("trouble",),
     "when": "only while the soul's county has a trouble hanging over it"},
    {"id": "local_ruled", "name": "Local knowledge - how the county is ruled", "group": _P3_GROUP_KEEP,
     "const": "DYN_LOCAL_RULED", "slots": ("lines",),
     "when": "only when the county has ruling news (graft, a riot, a lord in debt, a rising); lines is the '; '-joined facts"},
    {"id": "local_town", "name": "Local knowledge - the town's own character", "group": _P3_GROUP_KEEP,
     "const": "DYN_LOCAL_TOWN", "slots": ("lines",),
     "when": "only for a soul who lives or stands in a town or village; lines is its dealt character as facts (its trade and famous good, patron, rival town, old grievance)"},
    {"id": "local_works", "name": "Local knowledge - the lord's works in one's own place", "group": _P3_GROUP_KEEP,
     "const": "DYN_LOCAL_WORKS", "slots": ("lines",),
     "when": "only for a soul whose own town or village has a work of the lord's going up or standing; lines is the '; '-joined facts"},
    {"id": "shop_counter_header", "name": "Section 0.75 - your counter: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_SHOP_COUNTER_HEADER", "slots": (),
     "when": "only for a shop's master standing in their own shop"},
    {"id": "shop_stall_header", "name": "Section 0.752 - your stall: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_SHOP_STALL_HEADER", "slots": (),
     "when": "only for a market stallholder or visiting merchant at their stall"},
    {"id": "shop_house_header", "name": "Section 0.755 - your house: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_SHOP_HOUSE_HEADER", "slots": (),
     "when": "only for the staff of an inn or tavern standing in it"},
    {"id": "shop_wages_header", "name": "Section 0.76 - your wages: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_SHOP_WAGES_HEADER", "slots": (),
     "when": "only while the household is in arrears"},
    {"id": "shop_chest_header", "name": "Section 0.77 - the chest: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_SHOP_CHEST_HEADER", "slots": (),
     "when": "only for an officer or sworn man of the lord's house who knows the coffers"},
    {"id": "shop_court_header", "name": "Section 0.775a - the state of the house: header and note", "group": _P3_GROUP_KEEP,
     "const": "DYN_SHOP_COURT_HEADER", "slots": (),
     "when": "only for an NPC ruler, or his steward, marshal or chaplain"},
    {"id": "shop_stores_header", "name": "Section 0.775 - the stores: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_SHOP_STORES_HEADER", "slots": (),
     "when": "only for the lord's officers who see the county's stores"},
    {"id": "shop_trade_header", "name": "Section 0.78 - your trade: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_SHOP_TRADE_HEADER", "slots": (),
     "when": "only for a works master, a merchant or the market warden"},
    {"id": "shop_works_header", "name": "Section 0.785 - the lord's works: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_SHOP_WORKS_HEADER", "slots": (),
     "when": "only for the player's Master of Works"},
    {"id": "away_header", "name": "Section 0.8 - away from the keep: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_AWAY_HEADER", "slots": (),
     "when": "only when someone of the soul's keep is travelling"},
    {"id": "away_body", "name": "Section 0.8 - away from the keep: the roster", "group": _P3_GROUP_KEEP,
     "const": "DYN_AWAY_BODY", "slots": ("roster",),
     "when": "only when someone of the soul's keep is travelling; roster is 'Name (back in ...)' joined by '; '"},
    {"id": "road_header", "name": "Section 0.9 - word of the road: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_ROAD_HEADER", "slots": (),
     "when": "only when the soul knows of a planned journey"},
    {"id": "house_ledger", "name": "Section 0.755 - your house: the ledger of tonight's beds", "group": _P3_GROUP_KEEP,
     "const": "DYN_HOUSE_LEDGER", "slots": ("entries",),
     "when": "only for the KEEPER of an inn standing in it, while any bed is let tonight; entries is '; '-joined 'GUEST has ROOM'"},
    {"id": "house_ledger_unnamed", "name": "The ledger - a guest the keeper cannot name", "group": _P3_GROUP_KEEP,
     "const": "DYN_HOUSE_LEDGER_UNNAMED", "slots": ("who",),
     "when": "in the ledger, for a guest the keeper does not know by name; who is the stranger descriptor"},
    {"id": "road_lodging_shared", "name": "Section 0.9 - tonight's bed, shared with the lord", "group": _P3_GROUP_KEEP,
     "const": "DYN_ROAD_LODGING_SHARED", "slots": ("room", "house"),
     "when": "only for a soul the lord's booking houses in his own room tonight"},
    {"id": "road_lodging_apart", "name": "Section 0.9 - tonight's bed, apart from the lord", "group": _P3_GROUP_KEEP,
     "const": "DYN_ROAD_LODGING_APART", "slots": ("room", "house", "lord_room"),
     "when": "only for a soul the lord's booking houses in another room tonight"},
    {"id": "chair_header", "name": "Section 0.96 - you chair this council: header", "group": _P3_GROUP_KEEP,
     "const": "DYN_CHAIR_HEADER", "slots": (),
     "when": "only for the soul chairing a formal council sitting"},
    {"id": "chair_office", "name": "Chair - the board sits under your hand", "group": _P3_GROUP_KEEP,
     "const": "DYN_CHAIR_OFFICE", "slots": (),
     "when": "only for the soul chairing a formal council sitting"},
    {"id": "chair_matter", "name": "Chair - hold them to the matter", "group": _P3_GROUP_KEEP,
     "const": "DYN_CHAIR_MATTER", "slots": (),
     "when": "only for the soul chairing a formal council sitting"},
    {"id": "chair_silent", "name": "Chair - draw out the silent by name", "group": _P3_GROUP_KEEP,
     "const": "DYN_CHAIR_SILENT", "slots": (),
     "when": "only for the soul chairing a formal council sitting (naming a councillor arms the recognition pass)"},
    {"id": "chair_summary", "name": "Chair - sum up what is agreed", "group": _P3_GROUP_KEEP,
     "const": "DYN_CHAIR_SUMMARY", "slots": (),
     "when": "only for the soul chairing a formal council sitting"},
    {"id": "chair_question", "name": "Chair - put the question", "group": _P3_GROUP_KEEP,
     "const": "DYN_CHAIR_QUESTION", "slots": (),
     "when": "only for the soul chairing a formal council sitting"},
    {"id": "chair_defer", "name": "Chair - defer to your lord", "group": _P3_GROUP_KEEP,
     "const": "DYN_CHAIR_DEFER", "slots": (),
     "when": "only for the soul chairing a formal council sitting"},
    {"id": "chair_before_table", "name": "Chair - the question before the table", "group": _P3_GROUP_KEEP,
     "const": "DYN_CHAIR_BEFORE_TABLE", "slots": ("matter",),
     "when": "only for the chair, and only when a motion is presently before the table"},
    {"id": "facts_header", "name": "Facts you know about others - header", "group": _P3_GROUP_NOTES,
     "const": "DYN_FACTS_HEADER", "slots": (),
     "when": "always - the heading over the known-facts block"},
    {"id": "facts_howto", "name": "Facts - how to read the feelings", "group": _P3_GROUP_NOTES,
     "const": "DYN_FACTS_HOWTO", "slots": (),
     "when": "always - the paragraph on reading the -100..+100 feelings below it"},
    {"id": "joiner_note", "name": "Note - you have only just stepped into this talk", "group": _P3_GROUP_NOTES,
     "const": "DYN_JOINER_NOTE", "slots": (),
     "when": "only on the first turn of a soul who joins a talk already in progress"},
    {"id": "entry_reason", "name": "How you came into this talk", "group": _P3_GROUP_NOTES,
     "const": "DYN_ENTRY_REASON", "slots": ("why",),
     "when": "only on a soul's first line in a talk, when the reason it came is known"},
    {"id": "seek_mind", "name": "What you came with (a seeker's own reckoning)", "group": _P3_GROUP_NOTES,
     "const": "DYN_SEEK_MIND", "slots": ("reasoning",),
     "when": "on the first three lines of a soul who sought the lord out, when her decision's reasoning is known"},
]


# ============================================================================
# P4 - REGION C: the volatile tail of the dialogue prompt (main.run_dialogue_generation,
# from the soul's mood to the closing JSON prompt). Same rules as above.
# ============================================================================

# --- YOUR MOOD RIGHT NOW. {surface} is one of the two DYN_MOOD_SURFACE_* lines.
DYN_MOOD = (
    "YOUR MOOD RIGHT NOW — {mood}. {surface} Weigh it alongside your traits, "
    "station, relationships, witnesses, and stress. Update 'mood' when the "
    "scene genuinely shifts your state (the world knows only the mood you "
    "declare) — never at a mere greeting, and never sit on a mood the scene "
    "has broken.")

DYN_MOOD_SURFACE_SOUL = "When it does surface, it surfaces YOUR way — {expr}"

DYN_MOOD_SURFACE_PLAIN = "Let it surface, or stay hidden, exactly as THIS person would."

# --- YOUR HEART RIGHT NOW (each line is indented and ended by the code)
DYN_HEART_HEADER = "YOUR HEART RIGHT NOW:"

DYN_HEART_SELF = (
    "* Yourself: Stress: {stress} | Health: {health}/100 | Purse: "
    "{purse} ({pence}d; {phrase}){means}")

DYN_HEART_TOWARD = "* Toward {name}: {opinion}"

DYN_HEART_THEIR = (
    "Their feelings toward you (your read of them — "
    "approximate): {read}")

# --- YOUR VOICE RIGHT NOW (whisper)
DYN_VOICE_WHISPERING = (
    "YOUR VOICE RIGHT NOW — whispering (heard only by interlocutors). "
    "Return to normal when the secret passes.")

DYN_VOICE_NORMAL = (
    "YOUR VOICE RIGHT NOW — speaking normally (whole room hears). "
    "Use 'whisper' for secrets or plots.")

DYN_VOICE_PLAYER_WHISPERS = (
    "Your interlocutor is WHISPERING to you. To answer low, set 'voice' to "
    "'whisper' (describing it in 'beat' alone leaves you at full voice).")

# --- YOUR FEET RIGHT NOW (following the player)
DYN_FEET_FOLLOWING = (
    "YOUR FEET RIGHT NOW — following {name} room to room. To stop, say so "
    "and list an 'unfollow' act.")

# --- YOUR FEET RIGHT NOW, the walk she is already part of (bugs-1124 P4).
# Read by walk_line() from the main.py follow_line site and npc_scene.py; one
# lane per soul (idle_engine.walk_state_of). Slots: {partner} {dest}.
DYN_WALK_LEADING = (
    "YOUR FEET RIGHT NOW — you are leading {partner} to {dest}, and {partner} "
    "walks with you at your asking. That walk stands until you get there: "
    "propose no other place unless {partner} asks for one. You are already on "
    "your way together; keep leave_room false unless walking off alone.")
DYN_WALK_LEAD_ARRIVED = (
    "YOUR FEET RIGHT NOW — you have brought {partner} to {dest}, as you meant "
    "to. You are where you were going.")
DYN_WALK_TOGETHER = (
    "YOUR FEET RIGHT NOW — you and {partner} are walking together to {dest}, "
    "holding to each other. That walk stands until you get there: propose no "
    "other place unless {partner} asks for one.")
DYN_WALK_ALONGSIDE = (
    "YOUR FEET RIGHT NOW — you are at {partner}'s side, holding to {partner}; "
    "where {partner} goes, you go too.")
DYN_WALK_GOTO = (
    "YOUR FEET RIGHT NOW — you are on your way to {dest}.")
DYN_WALK_SUMMONED = (
    "YOUR FEET RIGHT NOW — {partner} sent for you, and you are on your way to "
    "{partner}.")
DYN_WALK_SUMMONS_ARRIVED = (
    "YOUR FEET RIGHT NOW — {partner} sent for you, and you have come; you "
    "stand before {partner} now.")
# The same lanes for a soul following the lord are DYN_FEET_FOLLOWING above.


def walk_line(state, partner_name="", dest_name="", on_road=False):
    """The line for one soul's walk_state_of() lane, or "" while that lane's
    constant is empty (so nothing changes until the words land). A companion
    riding the road is never told she walks room to room."""
    if not state or on_road:
        return ""
    dest = dest_name or state.get("dest_name") or ""
    lane = state.get("lane")
    if lane == "walk_together" and not dest:
        lane = "alongside"          # an abreast follow: no place named, she goes where he goes
    if lane in ("lead", "lead_arrived", "goto") and not dest:
        return ""                   # never a line with a hole where the place should be
    tpl = {"lead": DYN_WALK_LEADING, "lead_arrived": DYN_WALK_LEAD_ARRIVED,
           "walk_together": DYN_WALK_TOGETHER, "alongside": DYN_WALK_ALONGSIDE,
           "goto": DYN_WALK_GOTO, "summoned": DYN_WALK_SUMMONED,
           "summons_arrived": DYN_WALK_SUMMONS_ARRIVED}.get(lane, "")
    if not tpl:
        return ""
    partner = partner_name or ("the lord" if state.get("is_player") else "your companion")
    return fill(tpl, partner=partner, dest=dest)


# --- YOUR BODY RIGHT NOW (the sentences run on in one paragraph; the code joins them with a space)
DYN_BODY_HEAD = (
    "YOUR BODY RIGHT NOW — {phrase}{beside}{where}{room}. "
    "Narrate ONLY from this posture.")

DYN_BODY_WEAR = "You wear: {clothing}."

# The held look (the verb fence, 2026-11-10): only while a `gaze` holds the
# speaker's eyes AWAY from the talk.
DYN_BODY_EYES = "Your eyes rest on {target}."

DYN_BODY_MEAL = (
    "A meal is before you: weave eating, drinking, and table-neighbours "
    "naturally into your beat and talk.")

DYN_BODY_HOLDS = (
    "Your posture holds until you list an act to change it (never re-list "
    "your current posture).")

DYN_BODY_COLUMN = (
    "You move with the column; never let your beat show a "
    "posture you have not taken.")

DYN_BODY_OUTDOORS = (
    "To truly rise, sit or kneel on the ground, or step "
    "elsewhere, list that deed in 'acts' this same turn; never "
    "let your beat show a posture you have not taken.")

DYN_BODY_INDOORS = (
    "To truly rise, sit elsewhere, kneel, or cross the room, list "
    "that deed in 'acts' this same turn; never let your beat show a "
    "posture you have not taken.")

DYN_BODIES_AROUND = "BODIES AROUND YOU — {bodies}."

# --- a body around you with nothing on, or only its underthings (report
# 20261117-020743: "Clothing: Nothing at all." (now "Naked.") sat in SECTION 2 and the model
# missed it 18 of 20 times; told here, beside the posture, 19 of 20 saw it)
DYN_BODIES_NAKED = ", stark naked — not a stitch on"

DYN_BODIES_UNDER = ", in nothing but {items}"

# --- the clauses that follow "you are <posture>" (and a body about another)
DYN_BODY_BESIDE = ", beside {names}"

DYN_BODY_IN_ROOM = ", in {room}"

DYN_WHERE_LYING_FRONT = ", lying close before {name}"

DYN_WHERE_LYING_BEHIND = ", lying close behind {name}"

DYN_WHERE_LYING_BESIDE = ", lying at {poss} side"

DYN_WHERE_STANDING_FRONT = ", standing before {name}"

DYN_WHERE_STANDING_BEHIND = ", standing behind {name}"

DYN_WHERE_STANDING_BESIDE = ", standing at {poss} side"

DYN_WHERE_BACK_TURNED_OWN = ", your back turned to {name}"

DYN_WHERE_BACK_TURNED_OTHER = ", back turned to {name}"

DYN_WHERE_FACING_OWN = ", already turned to face {name}"

DYN_WHERE_FACING_OTHER = ", turned to face {name}"

# --- the three fixed body phrases of the riding column
DYN_BODY_PHRASE_TOLL = (
    "on your feet at the toll bar, beside the "
    "toll house door")

DYN_BODY_PHRASE_FOOT = "on foot, walking with the column"

DYN_BODY_PHRASE_SADDLE = (
    "in the saddle, riding at a walk in the "
    "column, the reins in your hands")

# --- who is in the talk, and who only stands by
DYN_TALK_WITH = (
    "IN THIS CONVERSATION — you ({name}), "
    "speaking with {others}.")

DYN_TALK_ALONE = (
    "IN THIS CONVERSATION — you ({name}) "
    "alone, for now.")

DYN_TALK_BYSTANDERS = (
    "PRESENT WITHIN EARSHOT (NOT IN TALK) — {names}. They hear every word "
    "spoken at normal voice, but cannot reply unless you include an 'invite' "
    "act when addressing them (commands to servants need no invite).")

DYN_SEEN_AFAR = (
    "WITHIN SIGHT BUT OUT OF EARSHOT — {names}. "
    "They are too far off to hear what passes here.")

# --- WHERE YOUR FEET CAN TAKE YOU (two leads, then the shared tail)
DYN_FEET_LEAD_ONLY = (
    "WHERE YOUR FEET CAN TAKE YOU — use 'lead' with a place id below to "
    "invite your interlocutor to walk there together. They answer on their "
    "turn; until YOUR BODY RIGHT NOW names the place, you are still where "
    "you stand.")

DYN_FEET_GO_OR_LEAD = (
    "WHERE YOUR FEET CAN TAKE YOU — use 'go' (walk alone) or 'lead' "
    "(invite interlocutor along) with a place id below.")
DYN_FEET_GO_ALONE_ESCORTING = (
    "WHERE YOUR FEET CAN TAKE YOU — use 'go' with a place id below only to "
    "walk off alone; that ends the walk you are on.")
DYN_FEET_GO_TOGETHER_HELD = (
    "WHERE YOUR FEET CAN TAKE YOU — while you hold to each other, a 'go' or "
    "'lead' with a place id below asks them to walk there with you.")
DYN_FEET_PLACES_HELD = (
    "THE PLACES HERE, by id — for anything that names a place. While you hold "
    "to each other you do not walk off alone.")

DYN_FEET_OTHER_ROOMS = (
    "These are other rooms (use 'sit'/'lie' for furnishings in this room); "
    "do not invent layout beyond what is listed.")

DYN_FEET_OTHER_PLACES_OPEN = (
    "These are other places in the open, and buildings you would enter by their door "
    "(use 'sit'/'lie' for what is beside you); do not invent streets or buildings beyond what is listed.")

DYN_FEET_KIND_KEEP = "Rooms in this keep"

DYN_FEET_KIND_ADJOINING = "Adjoining"

DYN_FEET_KIND_DUTY = "Where your schedule puts you"

DYN_FEET_KIND_TOWN = "Places in this town"

DYN_FEET_KIND_VILLAGE = "Places in this village"

DYN_FEET_KIND_GROUNDS = "Places on these grounds"

DYN_FEET_KIND_DOORS = "Buildings whose door you can reach"

DYN_EMPTY_ROOMS = "EMPTY ROOMS — nobody is in these right now: {places}"

# --- the running tally's motion, and a word put to this soul
DYN_MOTION_ON_FLOOR = (
    "A MOTION IS ON THE FLOOR: {motion}\n"
    "Argue it. Say what it would cost or win, who it serves and "
    "who it hurts, and press the others. Do NOT announce which "
    "way you will vote and do not call for a decision — the "
    "chair alone puts the question, and when he does you will "
    "be asked plainly.")

DYN_ORDER_FETCH = "to fetch {who} and bring them here"

DYN_ORDER_GO = "to go to {place} and stay a while"

DYN_ORDER_LEAVE = "to leave {place}, and keep away a while"

DYN_ORDER_FOLLOW = "to come along with them"

DYN_ORDER_GO_HOME = "to leave them here and take the road home to {place}"

DYN_ORDER_LIFTED = "that an order you were under is lifted — your hours are your own again"

DYN_ORDER_ASK = (
    "A WORD PUT TO YOU — you have just been bidden {what}. "
    "Answer it in the 'order_response' key: take the charge, refuse "
    "it, or hold off and question it. Whether you obey is YOURS to "
    "decide, by who you are and what you owe them — but your speech "
    "and your answer must agree, and your feet will do what you "
    "answer here.")


_P4_GROUP_TURN = "The soul's turn: mood, heart, voice, feet"
_P4_GROUP_BODY = "Your body, the bodies around you, who is in the talk"
_P4_GROUP_PLACES = "Where your feet can take you; the tally; a word put to you"


def _p4(id, name, group, const, slots, when):
    return {"id": id, "name": name, "group": group, "const": const,
            "slots": tuple(slots), "when": when}


REGISTRY += [
    _p4("mood", "Your mood right now", _P4_GROUP_TURN, "DYN_MOOD", ("mood", "surface"),
        "always - the mood paragraph (the surface line is one of the two below)"),
    _p4("mood_surface_soul", "Mood - how it surfaces, your way", _P4_GROUP_TURN,
        "DYN_MOOD_SURFACE_SOUL", ("expr",),
        "only when the soul's sheet has a reaction for the mood; it fills the {surface} of the mood paragraph"),
    _p4("mood_surface_plain", "Mood - let it surface or stay hidden", _P4_GROUP_TURN,
        "DYN_MOOD_SURFACE_PLAIN", (),
        "only when the sheet has no reaction for the mood; it fills the {surface} of the mood paragraph"),
    _p4("heart_header", "Your heart right now - header", _P4_GROUP_TURN, "DYN_HEART_HEADER", (),
        "always - over your own stress, health and purse and your feelings toward each soul present"),
    _p4("heart_self", "Your heart - yourself: stress, health, purse", _P4_GROUP_TURN,
        "DYN_HEART_SELF", ("stress", "health", "purse", "pence", "phrase", "means"),
        "always"),
    _p4("heart_toward", "Your heart - toward one soul", _P4_GROUP_TURN, "DYN_HEART_TOWARD",
        ("name", "opinion"), "once for each soul in the room"),
    _p4("heart_their", "Your heart - your read of their feelings", _P4_GROUP_TURN,
        "DYN_HEART_THEIR", ("read",),
        "under a soul's line, when you can read their feelings toward you"),
    _p4("voice_whispering", "Your voice - whispering", _P4_GROUP_TURN, "DYN_VOICE_WHISPERING", (),
        "only while the soul is whispering"),
    _p4("voice_normal", "Your voice - speaking normally", _P4_GROUP_TURN, "DYN_VOICE_NORMAL", (),
        "only while the soul is speaking at full voice"),
    _p4("voice_player_whispers", "Your voice - the one you speak with whispers", _P4_GROUP_TURN,
        "DYN_VOICE_PLAYER_WHISPERS", (), "only while the player has dropped their voice"),
    _p4("feet_following", "Your feet right now - you follow the lord", _P4_GROUP_TURN,
        "DYN_FEET_FOLLOWING", ("name",),
        "only while the soul is walking at the player's heels"),
    _p4("walk_leading", "Your feet right now - you lead someone somewhere", _P4_GROUP_TURN,
        "DYN_WALK_LEADING", ("partner", "dest"),
        "only while the soul is leading someone to a named place"),
    _p4("walk_lead_arrived", "Your feet right now - you have brought them there", _P4_GROUP_TURN,
        "DYN_WALK_LEAD_ARRIVED", ("partner", "dest"),
        "only just after the soul's lead reached its place"),
    _p4("walk_together", "Your feet right now - walking together to a place", _P4_GROUP_TURN,
        "DYN_WALK_TOGETHER", ("partner", "dest"),
        "only while arm / hand in hand on a walk to a named place"),
    _p4("walk_alongside", "Your feet right now - at someone's side", _P4_GROUP_TURN,
        "DYN_WALK_ALONGSIDE", ("partner",),
        "only while arm / hand in hand with no place named, standing or walking (she goes where they go)"),
    _p4("walk_goto", "Your feet right now - on your way somewhere", _P4_GROUP_TURN,
        "DYN_WALK_GOTO", ("dest",), "only while the soul walks to a named place on her own"),
    _p4("walk_summoned", "Your feet right now - you were sent for", _P4_GROUP_TURN,
        "DYN_WALK_SUMMONED", ("partner",), "only while the soul walks to the one who sent for her"),
    _p4("walk_summons_arrived", "Your feet right now - you came when sent for", _P4_GROUP_TURN,
        "DYN_WALK_SUMMONS_ARRIVED", ("partner",), "only once the soul has come to the one who sent for her"),
    _p4("body_head", "Your body right now - the posture", _P4_GROUP_BODY, "DYN_BODY_HEAD",
        ("phrase", "beside", "where", "room"),
        "always (the beside / where / room clauses are the little tabs below; they may be empty)"),
    _p4("body_eyes", "Your body - where your eyes rest", _P4_GROUP_BODY, "DYN_BODY_EYES",
        ("target",), "only while a gaze holds the soul's eyes away from the talk"),
    _p4("body_meal", "Your body - the meal before you", _P4_GROUP_BODY, "DYN_BODY_MEAL", (),
        "only while the soul sits at a laid meal"),
    _p4("body_holds", "Your body - the posture holds", _P4_GROUP_BODY, "DYN_BODY_HOLDS", (),
        "always"),
    _p4("body_wear", "Your body - what you wear", _P4_GROUP_BODY, "DYN_BODY_WEAR", ("clothing",),
        "always (moved from SECTION 1.1 so a change of clothes mid-talk keeps the cache)"),
    _p4("body_column", "Your body - moving with the column", _P4_GROUP_BODY, "DYN_BODY_COLUMN", (),
        "only on the road, in the riding column"),
    _p4("body_outdoors", "Your body - rising under the open sky", _P4_GROUP_BODY,
        "DYN_BODY_OUTDOORS", (), "only out of doors (street, camp, open country)"),
    _p4("body_indoors", "Your body - rising indoors", _P4_GROUP_BODY, "DYN_BODY_INDOORS", (),
        "only indoors"),
    _p4("bodies_around", "Bodies around you", _P4_GROUP_BODY, "DYN_BODIES_AROUND", ("bodies",),
        "only when others stand in the room (not behind a shut door)"),
    _p4("bodies_naked", "Bodies around you - naked", _P4_GROUP_BODY, "DYN_BODIES_NAKED", (),
        "only for a body there wearing nothing, when the room is not pitch dark"),
    _p4("bodies_under", "Bodies around you - underthings only", _P4_GROUP_BODY,
        "DYN_BODIES_UNDER", ("items",),
        "only for a body there in its underthings alone, when the room is not pitch dark"),
    _p4("body_beside", "Body clause - beside whom", _P4_GROUP_BODY, "DYN_BODY_BESIDE", ("names",),
        "only when others share your bench or bed"),
    _p4("body_in_room", "Body clause - in which room", _P4_GROUP_BODY, "DYN_BODY_IN_ROOM", ("room",),
        "only indoors, when the room's phrase is known"),
    _p4("where_lying_front", "Placement - lying close before", _P4_GROUP_BODY,
        "DYN_WHERE_LYING_FRONT", ("name",), "only for a body lying before another"),
    _p4("where_lying_behind", "Placement - lying close behind", _P4_GROUP_BODY,
        "DYN_WHERE_LYING_BEHIND", ("name",), "only for a body lying behind another"),
    _p4("where_lying_beside", "Placement - lying at another's side", _P4_GROUP_BODY,
        "DYN_WHERE_LYING_BESIDE", ("poss",), "only for a body lying beside another"),
    _p4("where_standing_front", "Placement - standing before", _P4_GROUP_BODY,
        "DYN_WHERE_STANDING_FRONT", ("name",), "only for a body standing before another"),
    _p4("where_standing_behind", "Placement - standing behind", _P4_GROUP_BODY,
        "DYN_WHERE_STANDING_BEHIND", ("name",), "only for a body standing behind another"),
    _p4("where_standing_beside", "Placement - standing at another's side", _P4_GROUP_BODY,
        "DYN_WHERE_STANDING_BESIDE", ("poss",), "only for a body standing beside another"),
    _p4("where_back_turned_own", "Placement - your back turned", _P4_GROUP_BODY,
        "DYN_WHERE_BACK_TURNED_OWN", ("name",), "only in your own body line, when you have turned away"),
    _p4("where_back_turned_other", "Placement - their back turned", _P4_GROUP_BODY,
        "DYN_WHERE_BACK_TURNED_OTHER", ("name",), "only in a line about another body turned away"),
    _p4("where_facing_own", "Placement - you already face", _P4_GROUP_BODY,
        "DYN_WHERE_FACING_OWN", ("name",), "only in your own body line, when you face someone"),
    _p4("where_facing_other", "Placement - they face", _P4_GROUP_BODY,
        "DYN_WHERE_FACING_OTHER", ("name",), "only in a line about another body facing someone"),
    _p4("body_phrase_toll", "Body phrase - at the toll bar", _P4_GROUP_BODY,
        "DYN_BODY_PHRASE_TOLL", (), "only for the keeper of a toll bar on the road"),
    _p4("body_phrase_foot", "Body phrase - on foot with the column", _P4_GROUP_BODY,
        "DYN_BODY_PHRASE_FOOT", (), "only for a party travelling on foot"),
    _p4("body_phrase_saddle", "Body phrase - in the saddle", _P4_GROUP_BODY,
        "DYN_BODY_PHRASE_SADDLE", (), "only for riders in the column"),
    _p4("talk_with", "In this conversation - with whom", _P4_GROUP_BODY, "DYN_TALK_WITH",
        ("name", "others"), "when you are speaking with others"),
    _p4("talk_alone", "In this conversation - alone for now", _P4_GROUP_BODY, "DYN_TALK_ALONE",
        ("name",), "when no one else is yet in the talk"),
    _p4("talk_bystanders", "Present but not part of it", _P4_GROUP_BODY, "DYN_TALK_BYSTANDERS",
        ("names",), "only when souls stand within earshot who are not in the talk"),
    _p4("seen_afar", "Within sight but out of earshot (outdoors)", _P4_GROUP_BODY, "DYN_SEEN_AFAR",
        ("names",), "only outdoors when souls stand between 22 m and 50 m away"),
    _p4("feet_lead_only", "Where your feet can take you - background scenes", _P4_GROUP_PLACES,
        "DYN_FEET_LEAD_ONLY", (), "only in a background scene between two souls (a walk needs both to go)"),
    _p4("feet_go_or_lead", "Where your feet can take you - with the lord", _P4_GROUP_PLACES,
        "DYN_FEET_GO_OR_LEAD", (), "only in a scene with the player"),
    _p4("feet_go_alone_escorting", "Where your feet can take you - while you walk with the lord",
        _P4_GROUP_TURN, "DYN_FEET_GO_ALONE_ESCORTING", (),
        "in a scene with the player while a walk with him to a place is under way or just arrived (no lead offered)"),
    _p4("feet_go_together_held", "Where your feet can take you - while you hold to someone",
        _P4_GROUP_TURN, "DYN_FEET_GO_TOGETHER_HELD", (),
        "in a scene with the player while arm / hand in hand with no walk to a place under way"),
    _p4("feet_places_held", "Where your feet can take you - while you hold to the lord",
        _P4_GROUP_TURN, "DYN_FEET_PLACES_HELD", (),
        "in a scene with the player while arm / hand in hand on a walk under way (neither go nor lead offered)"),
    _p4("feet_other_rooms", "Where your feet can take you - these are other rooms", _P4_GROUP_PLACES,
        "DYN_FEET_OTHER_ROOMS", (), "whenever the walkable places are listed"),
    _p4("feet_other_places_open", "Where your feet can take you - places in the open", _P4_GROUP_PLACES,
        "DYN_FEET_OTHER_PLACES_OPEN", (), "whenever the walkable places are listed outdoors"),
    _p4("feet_kind_keep", "Places - label: rooms in this keep", _P4_GROUP_PLACES,
        "DYN_FEET_KIND_KEEP", (), "the label over the rooms of the keep in the list of places"),
    _p4("feet_kind_adjoining", "Places - label: adjoining", _P4_GROUP_PLACES,
        "DYN_FEET_KIND_ADJOINING", (), "the label over the adjoining places"),
    _p4("feet_kind_duty", "Places - label: where your schedule puts you", _P4_GROUP_PLACES,
        "DYN_FEET_KIND_DUTY", (), "the label over the place your duty hour names"),
    _p4("feet_kind_town", "Places - label: places in this town", _P4_GROUP_PLACES,
        "DYN_FEET_KIND_TOWN", (), "the label over the outdoor places in a town"),
    _p4("feet_kind_village", "Places - label: places in this village", _P4_GROUP_PLACES,
        "DYN_FEET_KIND_VILLAGE", (), "the label over the outdoor places in a village"),
    _p4("feet_kind_grounds", "Places - label: places on these grounds", _P4_GROUP_PLACES,
        "DYN_FEET_KIND_GROUNDS", (), "the label over the outdoor places on castle grounds"),
    _p4("feet_kind_doors", "Places - label: buildings whose door you can reach", _P4_GROUP_PLACES,
        "DYN_FEET_KIND_DOORS", (), "the label over reachable building doors outdoors"),
    _p4("empty_rooms", "Empty rooms", _P4_GROUP_PLACES, "DYN_EMPTY_ROOMS", ("places",),
        "only in a background scene, when some listed places stand empty"),
    _p4("motion_on_floor", "A motion is on the floor", _P4_GROUP_PLACES, "DYN_MOTION_ON_FLOOR",
        ("motion",), "only while a council sits and a motion stands before it"),
    _p4("order_fetch", "A word put to you - fetch", _P4_GROUP_PLACES, "DYN_ORDER_FETCH",
        ("who",), "only when the lord has bidden you fetch someone (fills {what} of the word put to you)"),
    _p4("order_go", "A word put to you - go", _P4_GROUP_PLACES, "DYN_ORDER_GO", ("place",),
        "only when bidden to go to a place (fills {what})"),
    _p4("order_leave", "A word put to you - leave", _P4_GROUP_PLACES, "DYN_ORDER_LEAVE", ("place",),
        "only when bidden to leave a place (fills {what})"),
    _p4("order_follow", "A word put to you - follow", _P4_GROUP_PLACES, "DYN_ORDER_FOLLOW", (),
        "only when bidden to follow (fills {what})"),
    _p4("order_go_home", "A word put to you - go home", _P4_GROUP_PLACES, "DYN_ORDER_GO_HOME",
        ("place",), "only when the lord, away from home, bids you go home (fills {what})"),
    _p4("order_lifted", "A word put to you - an order lifted", _P4_GROUP_PLACES, "DYN_ORDER_LIFTED", (),
        "only when an earlier order is lifted (fills {what})"),
    _p4("order_ask", "A word put to you", _P4_GROUP_PLACES, "DYN_ORDER_ASK", ("what",),
        "only when the player has armed a command chip at you"),
]


# --- PHYSICAL CONDITIONS & WANTS (the cards under the header come from temp_traits_engine, vampire, needs)
DYN_COND_HEADER = "YOUR CURRENT PHYSICAL & BIOLOGICAL CONDITIONS:"

DYN_WANTS_HEADER = (
    "HOW YOUR WANTS STAND (met or not; a met "
    "want needs no chasing):")

DYN_CURRENT_THREAD_HEADER = "YOUR PRESENT THREAD:"

# --- YOUR OWN BODY, HELD (the heads: intercourse, intimate, every other hold)
DYN_HOLD_COUPLING = (
    "YOUR OWN BODY, HELD — you and {partners} are "
    "having intercourse, here, in the posture you "
    "hold.")

DYN_HOLD_INTIMATE = (
    "YOUR OWN BODY, HELD — you and {partners} are "
    "intimate: pleasuring one another in every way "
    "short of intercourse - hands, mouths and the "
    "rest; between two of one sex this is the act "
    "itself - though not intercourse, the act that "
    "may get a child.")

DYN_HOLD_OTHER = "YOUR OWN BODY, HELD — you are {verb} {partners}."

DYN_HOLD_EMBRACE_NOTE = (
    "It is a lasting hold in each other's arms, "
    "usually still clothed, as it is where "
    "things begin: anything more intimate is its "
    "own deed, offered and taken.")

# --- what the hold is called (also the verb of POSE IN THE ROOM)
DYN_HOLD_VERB_ARM = "arm-in-arm with"

DYN_HOLD_VERB_KISS = "kissing"

DYN_HOLD_VERB_DANCE = "dancing with"

DYN_HOLD_VERB_HUG = "hugging"

DYN_HOLD_VERB_EMBRACE = "embracing"

DYN_HOLD_VERB_HOLD_HANDS = "holding hands with"

DYN_HOLD_VERB_LIE_BESIDE = "lying close beside"

DYN_HOLD_VERB_COUPLING = "coupling with"

DYN_HOLD_VERB_INTIMATE = "intimate with"

DYN_HOLD_VERB_DEFAULT = "close with"

# --- how the two are placed ({p} is the partner)
DYN_HOLD_ROLE_LAP_HOST = "{p} sits on your lap"

DYN_HOLD_ROLE_ON_LAP = "you sit on {p}'s lap"

DYN_HOLD_ROLE_ON_TOP = "you are above {p}"

DYN_HOLD_ROLE_BENEATH = "{p} is above you"

DYN_HOLD_ROLE_ASTRIDE = "you sit astride {p}"

DYN_HOLD_ROLE_KNEELING_FORWARD = (
    "you are bent forward on your knees, {p} "
    "kneeling close behind you")

DYN_HOLD_ROLE_KNEELING_BEHIND = (
    "you kneel close behind {p}, who is bent "
    "forward")

DYN_HOLD_ROLE_KNEELING_AT_WAIST = (
    "you kneel with your arms about {p}'s "
    "waist")

DYN_HOLD_ROLE_HELD_AT_WAIST = "{p} kneels with their arms about your waist"

DYN_HOLD_ROLE_KNEELING_BEFORE = "you kneel before {p}"

DYN_HOLD_ROLE_SEATED = "{p} kneels before you where you sit"

DYN_HOLD_ROLE_STANDING = "{p} kneels before you where you stand"

DYN_HOLD_ROLE_HELD_FROM_BEHIND = "{p} holds you from behind"

DYN_HOLD_ROLE_HOLDING_FROM_BEHIND = "you hold {p} from behind"

DYN_HOLD_ROLE_AT_SIDE = (
    "you stand side by side with {p}, an arm about the "
    "waist")

DYN_HOLD_ROLE_SPOONED_FRONT = (
    "you lie curled before {p}, {p} close behind "
    "you")

DYN_HOLD_ROLE_SPOONED_BEHIND = "you lie curled close behind {p}"

# --- the lap's turn, added after the role (the code adds the joining space)
DYN_HOLD_LAP_SIDEWAYS = "across it"

DYN_HOLD_LAP_FACING = ", facing them"

DYN_HOLD_LAP_AWAY = ", your back to them"

# --- the sentences that follow a hold's head (each is added after a space)
DYN_HOLD_TAIL_BREAK = (
    "It holds until one of you breaks it: list a "
    "'let_go' act in the turn your words or your beat "
    "end it.")

DYN_HOLD_TAIL_WALK = (
    "You walk together or not at all: a 'go' or "
    "'lead' to a place asks {partners} to walk there "
    "with you, and neither of you moves until they "
    "answer. To go anywhere without them, 'let_go' "
    "first.")
DYN_HOLD_TAIL_WALK_UNDERWAY = (
    "You walk together or not at all. To go anywhere without {partners}, "
    "'let_go' first.")

DYN_HOLD_TAIL_SHIFT = (
    "Held as you are, a 'shift' act moves you "
    "within the hold, its 'do' one of: {dos}.")

# THE MOVES A HOLD ALLOWS, SAID AS THE SERVER WILL DO THEM (2026-11-15). The
# old line said "in this hold you keep together through them" for every
# hold - false for a kneel in an embrace, where only the mover kneels
# (bind_rules TABLE: embrace kneel = solo; an intimate one is
# kneel_before_standing). The 31B believed it: replaying the 11-15 oral
# favour, it knelt 0 times in 45 turns with the old line and 27 times in 30
# with the kneel told true. {moves} is built per hold from bind_gate.plan
# (main.py, hold_keep_line below); the plain form stands when no plan reads.
DYN_HOLD_TAIL_KEEP = (
    "Kneeling, sitting and lying down are deeds too: "
    "{moves}; your beat shows a new position only in the "
    "turn its act is listed.")

DYN_HOLD_TAIL_KEEP_PLAIN = (
    "Kneeling, sitting and lying down are deeds too; "
    "your beat shows a new position only in the turn "
    "its act is listed.")

DYN_HOLD_MOVE_BOTH = (
    "'{verb}' takes you both down together and the hold "
    "is kept")

DYN_HOLD_MOVE_ALONE = (
    "'{verb}' moves you alone and the hold is kept")

DYN_HOLD_MOVE_KNEEL_BEFORE_STANDING = (
    "'kneel' takes you alone to your knees before them "
    "while they stay standing, and the hold is kept")

DYN_HOLD_MOVE_KNEEL_BEFORE_SEATED = (
    "'kneel' takes you alone to your knees before them "
    "where they sit, and the hold is kept")

DYN_HOLD_MOVE_KNEEL_AT_WAIST = (
    "'kneel' takes you alone to your knees, your arms "
    "about their waist, and the hold is kept")

DYN_HOLD_MOVE_ENDS = (
    "'{verb}' ends the hold")

DYN_HOLD_MOVE_BLOCKED = (
    "'{verb}' is not open to you while held")

_HOLD_KNEEL_SOLO = {
    "kneel_before_standing": "DYN_HOLD_MOVE_KNEEL_BEFORE_STANDING",
    "kneel_before_seated": "DYN_HOLD_MOVE_KNEEL_BEFORE_SEATED",
    "waist": "DYN_HOLD_MOVE_KNEEL_AT_WAIST",
}


def hold_keep_line(plans):
    """The hold tail's kneel/sit/lie sentence for THIS hold. `plans`: {act:
    bind_gate.plan(...) or None} for 'kneel', 'sit', 'lie' (in that order of
    telling). A missing or unreadable plan drops that act from the list; with
    none at all the plain line stands (it claims nothing about the hold)."""
    g = globals()
    parts = []
    for verb in ("kneel", "sit", "lie"):
        p = (plans or {}).get(verb)
        if not p:
            continue
        eff = p.get("effect")
        if eff == "both":
            parts.append(fill(DYN_HOLD_MOVE_BOTH, verb=verb))
        elif eff == "solo":
            key = (_HOLD_KNEEL_SOLO.get(p.get("variant") or "")
                   if verb == "kneel" and (p.get("by") or "mover") == "mover"
                   else None)
            parts.append(g[key] if key else fill(DYN_HOLD_MOVE_ALONE, verb=verb))
        elif eff == "ends":
            parts.append(fill(DYN_HOLD_MOVE_ENDS, verb=verb))
        elif eff == "blocked":
            parts.append(fill(DYN_HOLD_MOVE_BLOCKED, verb=verb))
    if not parts:
        return DYN_HOLD_TAIL_KEEP_PLAIN
    return fill(DYN_HOLD_TAIL_KEEP, moves="; ".join(parts))

DYN_HOLD_TAIL_INTERCOURSE = (
    "Within this hold, an 'intercourse' offer is "
    "open to you: it asks for the act of sex "
    "itself, here and now, in the posture you "
    "already hold - it needs no bed and moves "
    "no one.")

DYN_HOLD_TAIL_FINISH = (
    "How this coupling ends is yours to choose: "
    "when you let go, 'finish' = 'withdraw' draws "
    "back before the end; 'finish' = 'finish' goes "
    "to the end, as may get a child.")

DYN_POSE_IN_ROOM = "POSE IN THE ROOM — {who} is {verb} {partners}."
DYN_INFANTS_IN_ROOM = "BABES IN THE ROOM — {summary}."


_P4_GROUP_HOLD = "Your own body, held; poses in the room"

REGISTRY += [
    _p4("cond_header", "Physical conditions - header", _P4_GROUP_PLACES, "DYN_COND_HEADER", (),
        "only when the soul carries a condition card (drunk, bitten, a vampire's thirst...)"),
    _p4("wants_header", "How your wants stand - header", _P4_GROUP_PLACES, "DYN_WANTS_HEADER", (),
        "only when the soul's wants can be read, met ones too"),
    _p4("current_thread_header", "Your present thread - header", _P4_GROUP_PLACES, "DYN_CURRENT_THREAD_HEADER", (),
        "compact 2-3 sentence present-thread grounding block on the volatile turn side"),
    _p4("hold_coupling", "Held - intercourse", _P4_GROUP_HOLD, "DYN_HOLD_COUPLING", ("partners",),
        "only while the soul is in a hold whose nature is coupling"),
    _p4("hold_intimate", "Held - intimate, short of intercourse", _P4_GROUP_HOLD,
        "DYN_HOLD_INTIMATE", ("partners",),
        "only while the soul is in an intimate hold (not intercourse)"),
    _p4("hold_other", "Held - any other hold", _P4_GROUP_HOLD, "DYN_HOLD_OTHER",
        ("verb", "partners"),
        "only while the soul is in a tender hold (arm in arm, kissing, a dance, an embrace...); {verb} is one of the hold-verb tabs"),
    _p4("hold_embrace_note", "Held - an embrace is where things begin", _P4_GROUP_HOLD,
        "DYN_HOLD_EMBRACE_NOTE", (), "only after the hold line, while the hold is an embrace"),
    _p4("hold_verb_arm", "Hold verb - arm in arm", _P4_GROUP_HOLD, "DYN_HOLD_VERB_ARM", (),
        "names the arm-in-arm hold (in the hold line and in the pose-in-the-room line)"),
    _p4("hold_verb_kiss", "Hold verb - kissing", _P4_GROUP_HOLD, "DYN_HOLD_VERB_KISS", (),
        "names the kiss hold"),
    _p4("hold_verb_dance", "Hold verb - dancing", _P4_GROUP_HOLD, "DYN_HOLD_VERB_DANCE", (),
        "names the dance hold"),
    _p4("hold_verb_hug", "Hold verb - hugging", _P4_GROUP_HOLD, "DYN_HOLD_VERB_HUG", (),
        "names the hug"),
    _p4("hold_verb_embrace", "Hold verb - embracing", _P4_GROUP_HOLD, "DYN_HOLD_VERB_EMBRACE", (),
        "names the embrace"),
    _p4("hold_verb_hold_hands", "Hold verb - holding hands", _P4_GROUP_HOLD,
        "DYN_HOLD_VERB_HOLD_HANDS", (), "names the hand-hold"),
    _p4("hold_verb_lie_beside", "Hold verb - lying close beside", _P4_GROUP_HOLD,
        "DYN_HOLD_VERB_LIE_BESIDE", (), "names lying beside"),
    _p4("hold_verb_coupling", "Hold verb - coupling", _P4_GROUP_HOLD, "DYN_HOLD_VERB_COUPLING", (),
        "names a coupling (lie with / lie together) when it reaches the pose-in-the-room line"),
    _p4("hold_verb_intimate", "Hold verb - intimate", _P4_GROUP_HOLD, "DYN_HOLD_VERB_INTIMATE", (),
        "names an intimate act when it reaches the pose-in-the-room line"),
    _p4("hold_verb_default", "Hold verb - any other", _P4_GROUP_HOLD, "DYN_HOLD_VERB_DEFAULT", (),
        "the fallback for a hold with no verb of its own"),
    _p4("hold_role_lap_host", "Placement - they sit on your lap", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_LAP_HOST", ("p",), "only while a partner sits on your lap"),
    _p4("hold_role_on_lap", "Placement - you sit on their lap", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_ON_LAP", ("p",), "only while you sit on a partner's lap"),
    _p4("hold_role_on_top", "Placement - you are above", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_ON_TOP", ("p",), "only while you lie above a partner"),
    _p4("hold_role_beneath", "Placement - they are above you", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_BENEATH", ("p",), "only while a partner lies above you"),
    _p4("hold_role_astride", "Placement - you sit astride", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_ASTRIDE", ("p",), "only while you sit astride a partner"),
    _p4("hold_role_kneeling_forward", "Placement - bent forward on your knees", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_KNEELING_FORWARD", ("p",), "only while you kneel bent forward, a partner behind you"),
    _p4("hold_role_kneeling_behind", "Placement - you kneel behind", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_KNEELING_BEHIND", ("p",), "only while you kneel behind a partner bent forward"),
    _p4("hold_role_kneeling_at_waist", "Placement - you kneel, arms about their waist", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_KNEELING_AT_WAIST", ("p",), "only while you kneel holding a partner's waist"),
    _p4("hold_role_held_at_waist", "Placement - they kneel, arms about your waist", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_HELD_AT_WAIST", ("p",), "only while a partner kneels holding your waist"),
    _p4("hold_role_kneeling_before", "Placement - you kneel before them", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_KNEELING_BEFORE", ("p",), "only while you kneel before a partner"),
    _p4("hold_role_seated", "Placement - they kneel before you where you sit", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_SEATED", ("p",), "only while a partner kneels before you seated"),
    _p4("hold_role_standing", "Placement - they kneel before you where you stand", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_STANDING", ("p",), "only while a partner kneels before you standing"),
    _p4("hold_role_held_from_behind", "Placement - they hold you from behind", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_HELD_FROM_BEHIND", ("p",), "only while a partner holds you from behind"),
    _p4("hold_role_holding_from_behind", "Placement - you hold them from behind", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_HOLDING_FROM_BEHIND", ("p",), "only while you hold a partner from behind"),
    _p4("hold_role_at_side", "Placement - side by side", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_AT_SIDE", ("p",), "only while you stand side by side, an arm about the waist"),
    _p4("hold_role_spooned_front", "Placement - curled before them", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_SPOONED_FRONT", ("p",), "only while you lie curled before a partner"),
    _p4("hold_role_spooned_behind", "Placement - curled behind them", _P4_GROUP_HOLD,
        "DYN_HOLD_ROLE_SPOONED_BEHIND", ("p",), "only while you lie curled behind a partner"),
    _p4("hold_lap_sideways", "Placement - sitting across the lap", _P4_GROUP_HOLD,
        "DYN_HOLD_LAP_SIDEWAYS", (), "only when you sit across a partner's lap (added after a space)"),
    _p4("hold_lap_facing", "Placement - sitting facing them", _P4_GROUP_HOLD,
        "DYN_HOLD_LAP_FACING", (), "only when you sit on a lap facing the partner"),
    _p4("hold_lap_away", "Placement - sitting with your back to them", _P4_GROUP_HOLD,
        "DYN_HOLD_LAP_AWAY", (), "only when you sit on a lap with your back to the partner"),
    _p4("hold_tail_break", "Held - it holds until you break it", _P4_GROUP_HOLD,
        "DYN_HOLD_TAIL_BREAK", (), "always, after a hold line"),
    _p4("hold_tail_walk", "Held - walk together or not at all", _P4_GROUP_HOLD,
        "DYN_HOLD_TAIL_WALK", ("partners",), "only while the hold is arm in arm or hand in hand"),
    _p4("hold_tail_walk_underway", "Held - arm or hand, on a walk already under way", _P4_GROUP_BODY,
        "DYN_HOLD_TAIL_WALK_UNDERWAY", ("partners",),
        "only while the hold is arm in arm or hand in hand AND a walk to a place is under way or just arrived"),
    _p4("hold_tail_shift", "Held - the shift act and its positions", _P4_GROUP_HOLD,
        "DYN_HOLD_TAIL_SHIFT", ("dos",), "only when the deed menu offers a shift within the hold"),
    _p4("hold_tail_keep", "Held - kneeling, sitting and lying are deeds", _P4_GROUP_HOLD,
        "DYN_HOLD_TAIL_KEEP", ("moves",),
        "always, after a hold line; {moves} lists what kneel, sit and lie each do in THIS hold"),
    _p4("hold_tail_keep_plain", "Held - kneeling, sitting and lying (no plan)", _P4_GROUP_HOLD,
        "DYN_HOLD_TAIL_KEEP_PLAIN", (), "after a hold line, when no move of the hold could be read"),
    _p4("hold_move_both", "Held move - both go down together", _P4_GROUP_HOLD,
        "DYN_HOLD_MOVE_BOTH", ("verb",), "in {moves}, for a move that takes both"),
    _p4("hold_move_alone", "Held move - you move alone", _P4_GROUP_HOLD,
        "DYN_HOLD_MOVE_ALONE", ("verb",), "in {moves}, for a move only the mover makes"),
    _p4("hold_move_kneel_standing", "Held move - kneel before them standing", _P4_GROUP_HOLD,
        "DYN_HOLD_MOVE_KNEEL_BEFORE_STANDING", (), "in {moves}, when a kneel puts you before a standing partner"),
    _p4("hold_move_kneel_seated", "Held move - kneel before them seated", _P4_GROUP_HOLD,
        "DYN_HOLD_MOVE_KNEEL_BEFORE_SEATED", (), "in {moves}, when a kneel puts you before a seated partner"),
    _p4("hold_move_kneel_waist", "Held move - kneel at their waist", _P4_GROUP_HOLD,
        "DYN_HOLD_MOVE_KNEEL_AT_WAIST", (), "in {moves}, when a kneel holds them at the waist"),
    _p4("hold_move_ends", "Held move - it ends the hold", _P4_GROUP_HOLD,
        "DYN_HOLD_MOVE_ENDS", ("verb",), "in {moves}, for a move that ends the hold"),
    _p4("hold_move_blocked", "Held move - not open while held", _P4_GROUP_HOLD,
        "DYN_HOLD_MOVE_BLOCKED", ("verb",), "in {moves}, for a move the hold forbids"),
    _p4("hold_tail_intercourse", "Held - an intercourse offer is open", _P4_GROUP_HOLD,
        "DYN_HOLD_TAIL_INTERCOURSE", (),
        "only when the deed menu offers intercourse within a hold that is not already a coupling"),
    _p4("hold_tail_finish", "Held - how this coupling ends", _P4_GROUP_HOLD,
        "DYN_HOLD_TAIL_FINISH", (), "only in a coupling where the soul may choose how it ends"),
    _p4("pose_in_room", "Pose in the room", _P4_GROUP_HOLD, "DYN_POSE_IN_ROOM",
        ("who", "verb", "partners"), "once for each pair holding a pose elsewhere in the room"),
]


# --- THE LORD PUTS HIS PLOT TO THIS SOUL (plot ask note)
DYN_PLOT_EARS_WHISPERED = "He drew you close and spoke low; no one else heard."

DYN_PLOT_EARS_NEAR = "Others are within earshot: {names}."

# (G#30) a whisper inside a talk of several: the talk's own circle still hears it
DYN_PLOT_EARS_WHISPERED_CIRCLE = "He spoke low, but the others in this talk stood close enough to hear: {names}."

DYN_PLOT_FIRST_SUPPORTER = (
    "The lord has just asked you to back his plot against "
    "{target}{aim} quietly - your name to it, "
    "not your hand.")

DYN_PLOT_FIRST_JOIN = (
    "The lord has just asked you to join his plot against "
    "{target}{aim} - your part in it would be "
    "{job}.")

DYN_PLOT_JOB_FOOD = "a hand near {target}'s food and cup"

DYN_PLOT_JOB_DOOR = "a way through a door"

DYN_PLOT_JOB_BLADE = "a blade"

DYN_PLOT_JOB_VOICE = "your voice at the council"

DYN_PLOT_JOB_PAYER = "your dues withheld"

DYN_PLOT_JOB_DEFAULT = "a willing hand"

DYN_PLOT_ASK_REST = (
    "This is yours to decide, as your own nature, loyalties, "
    "fears, ambition and faith weigh it, toward him and toward "
    "{target}; that he is your lord does not make you his "
    "in this. Answer it with reply_to_offer: 'accept' to join "
    "him in secret, 'decline' to refuse and keep silent, "
    "'report' to refuse and resolve to warn "
    "{target} or those who would act on it. Say your "
    "answer in your own words.")

# --- THE LORD OFFERS TO STAND GODFATHER TO YOUR CHILD (Living Towns, db/town_rites.py)
# PROMPT TEXT - orchestrator owns wording
DYN_RITE_GODFATHER_ASK = (
    "At the {rite} of your child {child}, in the church, the lord has just offered to stand godfather "
    "to the child. This is yours to decide, as your own nature, your regard for him and your faith "
    "weigh it. Answer it with reply_to_offer: 'accept' to have him stand godfather, 'decline' to "
    "refuse him. Say your answer in your own words.")

DYN_ASK_GODPARENT = (
    "The lord has just asked you to stand godparent to {child} at the coming {rite}. "
    "Weigh your regard for the house and your faith, and answer with reply_to_offer: "
    "'accept' to stand godparent or 'decline' to refuse.")

# --- SOMEONE REACHES FOR YOU: what is asked, per verb (spliced into DYN_REACH_BLOCK as {lead})
DYN_REACH_ACT_HUG = "opens their arms for a brief, friendly hug"

DYN_REACH_ACT_EMBRACE = (
    "draws close, asking to hold you in a lasting "
    "embrace - a hold in each other's arms, usually "
    "still clothed; nothing more unless more is asked")

DYN_REACH_ACT_KISS = "leans in to kiss you"

DYN_REACH_ACT_DANCE = "holds out a hand, asking you to dance"

DYN_REACH_ACT_ARM = "offers you their arm, to walk arm-in-arm"

DYN_REACH_ACT_HOLD_HANDS = "holds out a hand for yours"

DYN_REACH_ACT_LIE_BESIDE = "asks to lie close beside you"

DYN_REACH_ACT_COUPLE = (
    "asks to couple with you - the act of sex "
    "itself, here and now, in the posture you "
    "already hold; it needs no bed, and it may "
    "get a child")

DYN_REACH_ACT_INTIMATE = (
    "draws you toward intimacy - pleasuring "
    "one another in every way short of "
    "intercourse")

DYN_REACH_ACT_DEFAULT = "reaches for you"

DYN_REACH_ACT_WALK = "asks you to walk with them, still holding, to {place}"

DYN_REACH_WALK_PLACE_DEFAULT = "another room"

DYN_REACH_ACT_GIFT = "holds out {what} to you"

DYN_REACH_ACT_DEMAND_KEY = "asks you to give back {key}"

DYN_REACH_GIFT_COIN = "{amount} in coin"

DYN_REACH_GIFT_SOMETHING = "something"

DYN_REACH_ACT_ARM_WRESTLE_STAKE = (
    "offers to arm-wrestle you, here and now, for a stake of {stake} "
    "from each of you - the winner takes it")

DYN_REACH_ACT_ARM_WRESTLE_PRIDE = (
    "offers to arm-wrestle you, here and now, for pride alone, "
    "with no coin on it")

# --- SOMEONE REACHES FOR YOU - the offer blocks themselves (each in its own branch)
DYN_REACH_BLOCK = (
    "SOMEONE REACHES FOR YOU — {lead}, here and now, before everyone present. Your answer is "
    "the 'reply_to_offer' key: 'accept' and the two of you truly hold "
    "it, 'decline' and it is refused before everyone. That answer IS "
    "the deed: list no touch or other act for it. Your speech and "
    "your beat must agree with your answer. Answer as this person "
    "truly would, in your own voice.")

DYN_REACH_GIFT_BLOCK = (
    "SOMEONE OFFERS YOU A GIFT — {lead}, here and now, "
    "before everyone present. Nothing has changed hands yet. "
    "Your answer is the 'reply_to_offer' key: 'accept' and you "
    "take it, 'decline' and it stays with them. That answer IS "
    "the deed: list no 'give' or other act for it. Your speech "
    "and your beat must agree with your answer. Answer as this "
    "person truly would, in your own voice.")

DYN_REACH_DEMAND_KEY_BLOCK = (
    "SOMEONE ASKS FOR A KEY BACK — {lead}, here and now, before everyone "
    "present. You hold it; nothing has changed hands yet. Your answer is the "
    "'reply_to_offer' key: 'accept' and you hand it over, 'decline' and you "
    "keep it - a refusal they will remember. That answer IS the deed: list no "
    "'give' or other act for it. Your speech and your beat must agree with your "
    "answer. Answer as this person truly would, in your own voice.")

DYN_REACH_ARM_WRESTLE_BLOCK = (
    "SOMEONE CHALLENGES YOU TO ARM-WRESTLE — {lead}"
    ". Nothing has been wagered or won yet. "
    "{risk}"
    "Your answer is the 'reply_to_offer' key: 'accept' and the two of you set your elbows and wrestle at once - who wins is not yours to say, the bout decides it; 'decline' and there is no bout. That answer IS the deed: list no act for it. Your speech and your beat must agree with your answer, and must not claim how the bout ends. Answer as this person truly would, in your own voice.")

# --- YOUR BONDS (db/fidelity.py, user 11-08): a marriage or affair told where a
# betrayal is decided - under an intimate offer, in a talk with someone desired,
# and on the idle seek_intimacy choice. Feelings arrive as feel_words bands.
DYN_BOND_FEEL = "{opinion} in regard, {attraction} in desire"

DYN_BOND_SPOUSE = "you are wed to {name} ({feel})"

DYN_BOND_LOVER = "{name} is your lover ({feel})"

DYN_BONDS_OFFER = (
    "YOUR BONDS — {bonds}. To accept is to betray {who}: weigh it by your "
    "traits, your vows and your heart. If it is seen or told, it may reach "
    "{who}.")

DYN_BONDS_TALK = (
    "YOUR BONDS — {bonds}. Courting or bedding another betrays {who}: weigh "
    "it by your traits, your vows and your heart.")

DYN_BONDS_ACTOR_WED = "{actor} is wed to {names}."

DYN_BONDS_THEIRS = (
    "THEIR BONDS — {actor} is wed to {names}; to accept is to share in that "
    "betrayal.")

DYN_BONDS_LAW_CHURCH = "Here the church court judges adultery as a crime."

DYN_BONDS_LAW_NONE = "The law here names no crime in it."

DYN_REACH_AW_COVERED = "You hold {purse} yourself; to accept is to risk {stake} of it."

DYN_REACH_AW_SHORT = (
    "You hold only {purse}: you cannot cover the stake, so your answer "
    "must be 'decline'.")

# PROMPT TEXT - orchestrator owns wording (Living Towns, loans in person: db/loan_in_person.py).
# Facts only: the sum, the rate his own regard of the lord sets, what the lender holds, and the one
# case the grammar leaves him no yes.
DYN_REACH_ACT_LOAN = "asks you to lend them {sum}"

DYN_REACH_LOAN_BLOCK = (
    "SOMEONE ASKS YOU FOR A LOAN — {lead}. Nothing has been lent yet. "
    "{terms}"
    "Your answer is the 'reply_to_offer' key: 'accept' and the coin is counted out to them and the "
    "debt is written; 'decline' and nothing is lent. That answer IS the deed: list no 'give' or "
    "other act for it. Your speech and your beat must agree with your answer. Answer as this person "
    "truly would, in your own voice.")

DYN_REACH_LOAN_TERMS = (
    "The rate, by what you think of them, would be {rate} in the hundred each month, and you could put up "
    "{purse} in all.")

DYN_REACH_LOAN_CANNOT = "The loan cannot be made, so your answer must be 'decline'."

DYN_REACH_WALK_BLOCK = (
    "SOMEONE WOULD WALK ON WITH YOU — {lead}. Neither of "
    "you has moved. Your answer is the 'reply_to_offer' key: "
    "'accept' and the two of you walk there together, still "
    "holding; 'decline' and neither of you goes anywhere - you "
    "stay as you are, still holding. That answer IS the deed: "
    "list no 'go', 'lead' or 'follow' act for it. Your speech and "
    "your beat must agree with your answer. Answer as this person "
    "truly would, in your own voice.")

# --- THE WAY ASKED (Q2, 2026-11-14): the lord asks a soul the way to a kind of place in a town he does
# not know. EMPTY until the orchestrator writes it: with no text the soul simply gets no way facts
# (main.py's reach block adds nothing for this ask; the grammar still carries the answer). main.py
# fills it with ddp.fill(...) and these placeholders - facts only, no wording:
#   {asker}     the lord's name           {kind}      the kind asked after (a trade label)
#   {situation} "resident" (he knows this town and may tell), "visitor" (he does not know this town:
#               his answer is locked to a refusal by the grammar) or "here" (the place asked after is
#               the very house they stand in)
#   {name}      the place's own name, filled only when situation is resident or here, else ""
#   {direction} compass word ("north-east") or ""     {paces} a count of paces as digits, or ""
#   {landmark}  "market_square" | "town_middle" | "heart" | "here" | ""
DYN_REACH_ASK_WAY_BLOCK = (
    "SOMEONE ASKS YOU THE WAY — {asker} is a stranger to this town and asks you "
    "where to find {kind}. You live here and you know it: {name} stands {way}. "
    "Your answer is the 'reply_to_offer' key: 'accept' and you tell them the way, "
    "and from then on they know the place; 'decline' and you tell them nothing. "
    "That answer IS the deed: list no other act for it. If you accept, your speech "
    "gives the way as it is written here, in your own words; if you decline, your "
    "speech gives no way at all. Answer as this person truly would, in your own voice.")

# The asked soul does not live in this town (a traveller, a pilgrim, a lord's servant passing
# through): he is told nothing of the way, and his answer is locked to a refusal.
DYN_REACH_ASK_WAY_VISITOR = (
    "SOMEONE ASKS YOU THE WAY — {asker} asks you where to find {kind} in this town. "
    "You do not live here and do not know its streets: you cannot tell them. Your "
    "answer in the 'reply_to_offer' key is 'decline'. Your speech must agree with "
    "it: you do not know this town, and you name no place and point no direction. "
    "Answer as this person truly would, in your own voice.")

# The place asked for is the very house the two of them stand in.
DYN_REACH_ASK_WAY_HERE = (
    "SOMEONE ASKS YOU THE WAY — {asker} is a stranger to this town and asks you "
    "where to find {kind}. They are standing in it: this house is {name}. Your "
    "answer is the 'reply_to_offer' key: 'accept' and you tell them so, and from "
    "then on they know the place; 'decline' and you tell them nothing. That answer "
    "IS the deed: list no other act for it. Your speech and your beat must agree "
    "with your answer. Answer as this person truly would, in your own voice.")

# Where a place stands, as the townsman knows it (fills {way}). {direction}: a compass word;
# {paces}: a count of paces as digits.
DYN_WAY_FROM_MARKET = "about {paces} paces {direction} of the market square"

DYN_WAY_FROM_MIDDLE = "about {paces} paces {direction} of the middle of the town"

DYN_WAY_ON_MARKET = "on the market square itself"

DYN_WAY_AT_MIDDLE = "in the very middle of the town"

DYN_WAY_HEART = "at the heart of the town, where the streets meet"

# --- FETCH MY ORDER (Q1, 2026-11-14): the lord bids a household servant go to a shop for an order.
# EMPTY until the orchestrator writes it: with no text main.py puts NO 'A WORD PUT TO YOU' block for
# this command (the command is still armed and settles on his own order_response). It replaces {what}
# in DYN_ORDER_ASK, so it is a phrase that follows "you have just been bidden". Placeholders:
#   {what} the thing ordered (an item or a book, as the order names it)   {shop} the shop's name
#   {town} the town the shop stands in
DYN_ORDER_FETCH_ORDER = (
    "to go to {shop} in {town}, pay what is still owed there for {what} with the "
    "coin they give you, and bring it home to them")

# --- THE TALK AFTER A FIGHT (WHAT JUST HAPPENED, MOMENTS AGO). {He} {he} {him} {His}: the lord's pronouns.
DYN_FIGHT_STEEL = (
    "WHAT JUST HAPPENED, MOMENTS AGO: you and {them} came to blows "
    "with steel.")

DYN_FIGHT_FISTS = (
    "WHAT JUST HAPPENED, MOMENTS AGO: you and {them} came to blows "
    "with fists.")

DYN_FIGHT_YOU_BEGAN = "You began it."

DYN_FIGHT_HE_BEGAN = "{He} began it."

DYN_FIGHT_GOADED = "{He} goaded you past your temper."

DYN_FIGHT_YOU_YIELDED_SPARED = "You yielded to {him} and {he} spared you."

DYN_FIGHT_HE_YIELDED_SPARED = "{He} yielded to you and you spared {him}."

DYN_FIGHT_HE_YIELDED = "{He} yielded to you."

DYN_FIGHT_YOU_YIELDED = "You yielded to {him}."

DYN_FIGHT_YOU_WON = "You won."

DYN_FIGHT_HE_WON = "{He} won."

DYN_FIGHT_BROKEN_OFF = "Neither of you yielded; it was broken off."

DYN_FIGHT_YOUR_HURT = "Your hurt: {hurt}."

DYN_FIGHT_HIS_HURT = "{His} hurt: {hurt}."

DYN_FIGHT_CLOSE = (
    "This talk follows straight on from the fight: you are "
    "still catching your breath, and nothing that happened "
    "in it is forgotten.")

# --- YOUR MARRIAGE IS BEING ENDED / IS ENDING ({how} is " by divorce" etc. - or empty)
DYN_MARRIAGE_HOW_DIVORCE = "by divorce"

DYN_MARRIAGE_HOW_REPUDIATION = "by repudiation"

DYN_MARRIAGE_HOW_ANNULMENT = "by annulment"

DYN_MARRIAGE_ENDED = (
    "YOUR MARRIAGE IS BEING ENDED — {spouse} has just told you, here and now, before everyone present, that the marriage between you is ended{how}. It is decided: it is not yours to accept or refuse, and nothing you say undoes it now. It is not yet final: it stands once the herald has cried it, {when}. Answer as this person truly would — what it means to you, what it costs you, what you feel toward {spouse} now — in your own voice. Your speech and your beat must agree.")

DYN_MARRIAGE_ENDING = (
    "YOUR MARRIAGE IS ENDING — {spouse} has declared the marriage between you ended{how}; it stands once the herald has cried it, {when}. You know it, and it colours everything between you now.")

# --- THE CONVERSATION SO FAR
DYN_CONV_SO_FAR = "THE CONVERSATION SO FAR (oldest first, newest line last):\n{history}"

DYN_CONV_NOT_BEGUN = "This exchange has not begun yet — open it in character."


_P4_GROUP_OFFER = "Someone reaches for you; a plot put to you; after a fight; a marriage ended"

REGISTRY += [
    _p4("plot_ears_whispered", "A plot put to you - whispered", _P4_GROUP_OFFER,
        "DYN_PLOT_EARS_WHISPERED", (), "only when the lord whispered his plot to you"),
    _p4("plot_ears_near", "A plot put to you - others within earshot", _P4_GROUP_OFFER,
        "DYN_PLOT_EARS_NEAR", ("names",), "only when the lord's plot was said aloud with others near"),
    _p4("plot_first_supporter", "A plot put to you - asked to back it", _P4_GROUP_OFFER,
        "DYN_PLOT_FIRST_SUPPORTER", ("target", "aim"),
        "only when the lord asks you to back his plot with your name"),
    _p4("plot_first_join", "A plot put to you - asked to join it", _P4_GROUP_OFFER,
        "DYN_PLOT_FIRST_JOIN", ("target", "aim", "job"),
        "only when the lord asks you to take a part in his plot"),
    _p4("plot_job_food", "Plot part - a hand near the food and cup", _P4_GROUP_OFFER,
        "DYN_PLOT_JOB_FOOD", ("target",), "the {job} for a poison part"),
    _p4("plot_job_door", "Plot part - a way through a door", _P4_GROUP_OFFER,
        "DYN_PLOT_JOB_DOOR", (), "the {job} for a key or lockpick part"),
    _p4("plot_job_blade", "Plot part - a blade", _P4_GROUP_OFFER,
        "DYN_PLOT_JOB_BLADE", (), "the {job} for a blade part"),
    _p4("plot_job_voice", "Plot part - your voice at the council", _P4_GROUP_OFFER,
        "DYN_PLOT_JOB_VOICE", (), "the {job} for a council-voice part"),
    _p4("plot_job_payer", "Plot part - your dues withheld", _P4_GROUP_OFFER,
        "DYN_PLOT_JOB_PAYER", (), "the {job} for a part that withholds dues"),
    _p4("plot_job_default", "Plot part - a willing hand", _P4_GROUP_OFFER,
        "DYN_PLOT_JOB_DEFAULT", (), "the {job} for any other part"),
    _p4("plot_ask_rest", "A plot put to you - it is yours to decide", _P4_GROUP_OFFER,
        "DYN_PLOT_ASK_REST", ("target",), "always, after the first line of the plot ask"),
    _p4("rite_godfather_ask", "The lord offers to stand godfather to your child", _P4_GROUP_OFFER,
        "DYN_RITE_GODFATHER_ASK", ("child", "rite"),
        "only at your child's baptism, when the lord offers to stand godfather"),
    _p4("rite_ask_godparent", "The lord asks you to stand godparent to his child", _P4_GROUP_OFFER,
        "DYN_ASK_GODPARENT", ("child", "rite"),
        "only when the lord asks you to stand godparent to his infant child"),
    _p4("infants_in_room", "Babes present in the room or held in arms", _P4_GROUP_HOLD,
        "DYN_INFANTS_IN_ROOM", ("summary",),
        "only when an infant is physically present in the room or carried in arms"),
    _p4("reach_act_hug", "Reaches for you - a hug", _P4_GROUP_OFFER, "DYN_REACH_ACT_HUG", (),
        "only when the offer is a hug (fills {lead})"),
    _p4("reach_act_embrace", "Reaches for you - an embrace", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_EMBRACE", (), "only when the offer is a lasting embrace (fills {lead})"),
    _p4("reach_act_kiss", "Reaches for you - a kiss", _P4_GROUP_OFFER, "DYN_REACH_ACT_KISS", (),
        "only when the offer is a kiss (fills {lead})"),
    _p4("reach_act_dance", "Reaches for you - a dance", _P4_GROUP_OFFER, "DYN_REACH_ACT_DANCE", (),
        "only when the offer is a dance (fills {lead})"),
    _p4("reach_act_arm", "Reaches for you - an arm", _P4_GROUP_OFFER, "DYN_REACH_ACT_ARM", (),
        "only when the offer is to walk arm in arm (fills {lead})"),
    _p4("reach_act_hold_hands", "Reaches for you - a hand", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_HOLD_HANDS", (), "only when the offer is to hold hands (fills {lead})"),
    _p4("reach_act_lie_beside", "Reaches for you - to lie beside", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_LIE_BESIDE", (), "only when the offer is to lie close beside (fills {lead})"),
    _p4("reach_act_couple", "Reaches for you - to couple", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_COUPLE", (), "only when the offer is the act of sex (fills {lead})"),
    _p4("reach_act_intimate", "Reaches for you - toward intimacy", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_INTIMATE", (), "only when the offer is intimacy short of intercourse (fills {lead})"),
    _p4("reach_act_default", "Reaches for you - any other", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_DEFAULT", (), "the fallback for an offer with no line of its own (fills {lead})"),
    _p4("reach_act_walk", "Reaches for you - to walk on, still holding", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_WALK", ("place",), "only when a hold asks to walk to a place (fills {lead})"),
    _p4("reach_walk_place_default", "Walk on - the place, when none is named", _P4_GROUP_OFFER,
        "DYN_REACH_WALK_PLACE_DEFAULT", (), "only when the walk names no place"),
    _p4("reach_act_demand_key", "Reaches for you - asks for a key back", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_DEMAND_KEY", ("key",), "only when the lord asks for a key back (fills {lead})"),
    _p4("reach_demand_key_block", "Someone asks for a key back", _P4_GROUP_OFFER,
        "DYN_REACH_DEMAND_KEY_BLOCK", ("lead",), "when the lord asks a soul who is not his servant to give back a key"),
    _p4("reach_act_gift", "Reaches for you - holds out a gift", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_GIFT", ("what",), "only when the offer is a gift (fills {lead})"),
    _p4("reach_gift_coin", "Gift - an amount in coin", _P4_GROUP_OFFER,
        "DYN_REACH_GIFT_COIN", ("amount",), "only when the gift is coin (fills {what})"),
    _p4("reach_gift_something", "Gift - something", _P4_GROUP_OFFER,
        "DYN_REACH_GIFT_SOMETHING", (), "only when the gift cannot be named (fills {what})"),
    _p4("reach_act_arm_wrestle_stake", "Reaches for you - arm-wrestle for a stake", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_ARM_WRESTLE_STAKE", ("stake",),
        "only when the challenge carries a stake (fills {lead})"),
    _p4("reach_act_arm_wrestle_pride", "Reaches for you - arm-wrestle for pride", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_ARM_WRESTLE_PRIDE", (),
        "only when the challenge carries no coin (fills {lead})"),
    _p4("reach_block", "Someone reaches for you", _P4_GROUP_OFFER, "DYN_REACH_BLOCK", ("lead",),
        "when someone offers a deed of two bodies (a touch, a dance, a hold, the act of sex...)"),
    _p4("reach_gift_block", "Someone offers you a gift", _P4_GROUP_OFFER, "DYN_REACH_GIFT_BLOCK",
        ("lead",), "when someone holds out coin or an item"),
    _p4("bonds_offer", "Your bonds - under an intimate offer", _P4_GROUP_OFFER, "DYN_BONDS_OFFER",
        ("bonds", "who"), "under a kiss or more, when you are wed or have a lover other than the one asking"),
    _p4("bonds_talk", "Your bonds - in a talk / idle courting", _P4_GROUP_OFFER, "DYN_BONDS_TALK",
        ("bonds", "who"), "while someone you desire is in the room, and on the idle seek_intimacy choice"),
    _p4("bond_spouse", "Your bonds - a spouse", _P4_GROUP_OFFER, "DYN_BOND_SPOUSE", ("name", "feel"),
        "one per living spouse (fills {bonds})"),
    _p4("bond_lover", "Your bonds - a lover", _P4_GROUP_OFFER, "DYN_BOND_LOVER", ("name", "feel"),
        "one per living lover (fills {bonds})"),
    _p4("bond_feel", "Your bonds - your heart toward them", _P4_GROUP_OFFER, "DYN_BOND_FEEL",
        ("opinion", "attraction"), "inside each bond (fills {feel})"),
    _p4("bonds_actor_wed", "Your bonds - the asker is wed too", _P4_GROUP_OFFER, "DYN_BONDS_ACTOR_WED",
        ("actor", "names"), "after your bonds, when the one asking is wed to someone else"),
    _p4("bonds_theirs", "Their bonds - only the asker is wed", _P4_GROUP_OFFER, "DYN_BONDS_THEIRS",
        ("actor", "names"), "under a kiss or more, when you are free but the one asking is wed"),
    _p4("bonds_law_church", "Your bonds - adultery is a crime here", _P4_GROUP_OFFER,
        "DYN_BONDS_LAW_CHURCH", (), "when a marriage is in it and the county's faith keeps a church court"),
    _p4("bonds_law_none", "Your bonds - no crime here", _P4_GROUP_OFFER, "DYN_BONDS_LAW_NONE", (),
        "when a marriage is in it and the county's faith keeps no church court"),
    _p4("reach_arm_wrestle_block", "Someone challenges you to arm-wrestle", _P4_GROUP_OFFER,
        "DYN_REACH_ARM_WRESTLE_BLOCK", ("lead", "risk"),
        "when someone challenges you to arm-wrestle ({risk} is one of the two lines below, or empty for pride)"),
    _p4("reach_aw_covered", "Arm-wrestle - you can cover the stake", _P4_GROUP_OFFER,
        "DYN_REACH_AW_COVERED", ("purse", "stake"),
        "only when a staked challenge is put to a soul whose purse covers it"),
    _p4("reach_aw_short", "Arm-wrestle - you cannot cover the stake", _P4_GROUP_OFFER,
        "DYN_REACH_AW_SHORT", ("purse",),
        "only when a staked challenge is put to a soul whose purse falls short"),
    _p4("reach_loan_block", "Someone asks you for a loan", _P4_GROUP_OFFER,
        "DYN_REACH_LOAN_BLOCK", ("lead", "terms"),
        "when the lord asks a Market Warden or a moneylender for a loan ({terms} is the two lines below)"),
    _p4("reach_act_loan", "Asks for a loan - the sum", _P4_GROUP_OFFER,
        "DYN_REACH_ACT_LOAN", ("sum",), "only when the offer is a loan (fills {lead})"),
    _p4("reach_loan_terms", "Loan - the rate and your own purse", _P4_GROUP_OFFER,
        "DYN_REACH_LOAN_TERMS", ("rate", "purse"), "inside a loan asked of you (fills {terms})"),
    _p4("reach_loan_cannot", "Loan - it cannot be made", _P4_GROUP_OFFER,
        "DYN_REACH_LOAN_CANNOT", (), "only when the loan asked cannot be made (follows {terms})"),
    _p4("reach_walk_block", "Someone would walk on with you", _P4_GROUP_OFFER,
        "DYN_REACH_WALK_BLOCK", ("lead",), "when a hold asks to walk to another room"),
    _p4("reach_ask_way_block", "Someone asks you the way", _P4_GROUP_OFFER,
        "DYN_REACH_ASK_WAY_BLOCK", ("asker", "kind", "name", "way"),
        "when the lord asks a soul the way to a kind of place in a town he does not know"),
    _p4("reach_ask_way_visitor", "Someone asks you the way - you are a stranger here too", _P4_GROUP_OFFER,
        "DYN_REACH_ASK_WAY_VISITOR", ("asker", "kind"),
        "when the lord asks the way of a soul who does not live in this town"),
    _p4("reach_ask_way_here", "Someone asks you the way - they stand in it", _P4_GROUP_OFFER,
        "DYN_REACH_ASK_WAY_HERE", ("asker", "kind", "name"),
        "when the place asked for is the house the two of them stand in"),
    _p4("way_from_market", "The way - paces from the market square", _P4_GROUP_OFFER,
        "DYN_WAY_FROM_MARKET", ("paces", "direction"), "fills the way in 'someone asks you the way'"),
    _p4("way_from_middle", "The way - paces from the middle of the town", _P4_GROUP_OFFER,
        "DYN_WAY_FROM_MIDDLE", ("paces", "direction"), "fills the way, in a place with no market square"),
    _p4("way_on_market", "The way - on the market square", _P4_GROUP_OFFER,
        "DYN_WAY_ON_MARKET", (), "fills the way, for a house fronting the market square"),
    _p4("way_at_middle", "The way - the middle of the town", _P4_GROUP_OFFER,
        "DYN_WAY_AT_MIDDLE", (), "fills the way, in a place with no market square"),
    _p4("way_heart", "The way - the heart of the town", _P4_GROUP_OFFER,
        "DYN_WAY_HEART", (), "fills the way, when the place asked for is the market square"),
    _p4("order_fetch_order", "A word put to you - fetch an order", _P4_GROUP_PLACES,
        "DYN_ORDER_FETCH_ORDER", ("what", "shop", "town"),
        "when the lord bids a household servant go to a shop for his order (fills {what} of the word put to you)"),
    _p4("fight_steel", "After a fight - came to blows with steel", _P4_GROUP_OFFER,
        "DYN_FIGHT_STEEL", ("them",), "only in the lord's talk with the soul he fought, after a steel fight"),
    _p4("fight_fists", "After a fight - came to blows with fists", _P4_GROUP_OFFER,
        "DYN_FIGHT_FISTS", ("them",), "only in the lord's talk with the soul he fought, after a fist fight"),
    _p4("fight_you_began", "After a fight - you began it", _P4_GROUP_OFFER,
        "DYN_FIGHT_YOU_BEGAN", (), "only after a fight this soul began"),
    _p4("fight_he_began", "After a fight - they began it", _P4_GROUP_OFFER,
        "DYN_FIGHT_HE_BEGAN", ("He",), "only after a fight the lord began"),
    _p4("fight_goaded", "After a fight - they goaded you", _P4_GROUP_OFFER,
        "DYN_FIGHT_GOADED", ("He",), "only when the lord goaded this soul into it"),
    _p4("fight_you_yielded_spared", "After a fight - you yielded and were spared", _P4_GROUP_OFFER,
        "DYN_FIGHT_YOU_YIELDED_SPARED", ("him", "he"), "only when this soul yielded and was spared"),
    _p4("fight_he_yielded_spared", "After a fight - they yielded and you spared them", _P4_GROUP_OFFER,
        "DYN_FIGHT_HE_YIELDED_SPARED", ("He", "him"), "only when the lord yielded and was spared"),
    _p4("fight_he_yielded", "After a fight - they yielded", _P4_GROUP_OFFER,
        "DYN_FIGHT_HE_YIELDED", ("He",), "only when the lord yielded"),
    _p4("fight_you_yielded", "After a fight - you yielded", _P4_GROUP_OFFER,
        "DYN_FIGHT_YOU_YIELDED", ("him",), "only when this soul yielded"),
    _p4("fight_you_won", "After a fight - you won", _P4_GROUP_OFFER,
        "DYN_FIGHT_YOU_WON", (), "only when this soul won"),
    _p4("fight_he_won", "After a fight - they won", _P4_GROUP_OFFER,
        "DYN_FIGHT_HE_WON", ("He",), "only when the lord won"),
    _p4("fight_broken_off", "After a fight - broken off", _P4_GROUP_OFFER,
        "DYN_FIGHT_BROKEN_OFF", (), "only when neither yielded"),
    _p4("fight_your_hurt", "After a fight - your hurt", _P4_GROUP_OFFER,
        "DYN_FIGHT_YOUR_HURT", ("hurt",), "only when this soul carries wounds"),
    _p4("fight_his_hurt", "After a fight - their hurt", _P4_GROUP_OFFER,
        "DYN_FIGHT_HIS_HURT", ("His", "hurt"), "only when the lord carries wounds"),
    _p4("fight_close", "After a fight - this talk follows on", _P4_GROUP_OFFER,
        "DYN_FIGHT_CLOSE", (), "always, closing the after-fight paragraph"),
    _p4("marriage_how_divorce", "Marriage ended - by divorce", _P4_GROUP_OFFER,
        "DYN_MARRIAGE_HOW_DIVORCE", (), "fills {how} of the marriage-ended lines (added after a space)"),
    _p4("marriage_how_repudiation", "Marriage ended - by repudiation", _P4_GROUP_OFFER,
        "DYN_MARRIAGE_HOW_REPUDIATION", (), "fills {how} of the marriage-ended lines (added after a space)"),
    _p4("marriage_how_annulment", "Marriage ended - by annulment", _P4_GROUP_OFFER,
        "DYN_MARRIAGE_HOW_ANNULMENT", (), "fills {how} of the marriage-ended lines (added after a space)"),
    _p4("marriage_ended", "Your marriage is being ended", _P4_GROUP_OFFER, "DYN_MARRIAGE_ENDED",
        ("spouse", "how", "when"),
        "once, on the turn after the lord gives a divorce decree in this talk"),
    _p4("marriage_ending", "Your marriage is ending", _P4_GROUP_OFFER, "DYN_MARRIAGE_ENDING",
        ("spouse", "how", "when"),
        "on every later turn while the decree waits on the herald's cry"),
    _p4("conv_so_far", "The conversation so far", _P4_GROUP_TURN, "DYN_CONV_SO_FAR", ("history",),
        "always, once the talk has any lines; leads the volatile half"),
    _p4("conv_not_begun", "The exchange has not begun", _P4_GROUP_TURN, "DYN_CONV_NOT_BEGUN", (),
        "only before the first line of a talk"),
]


# --- the tail of the user message: the lord's act, whose voice it is, how they are addressed, the closing line
DYN_LORD_JUST_DID = (
    "WHAT THE LORD HAS JUST DONE (this turn, with or without words - "
    "your answer meets it):\n{act}")

DYN_VOICE_IS_YOURS = (
    "THE VOICE IS YOURS: do not mirror the other speaker's cadence or "
    "mannerisms; answer in your own voice (HOW YOU SPEAK).")

DYN_ADDRESSED = "HOW THEY WOULD BE ADDRESSED — {wish}"

DYN_CLOSING = (
    "Then, in character and obeying every rule above, give ONLY your next turn — "
    "{name}'s own, and no one else's — as the JSON object specified — start at '{'.")

# --- A DECISION IS ASKED OF YOU (the small decision prompt; the JSON line keeps its literal braces)
DYN_DECISION_ASK = (
    "A DECISION IS ASKED OF YOU — NOT A PARLEY TURN. Write no "
    "dialogue for the scene. {ask}")

DYN_DECISION_WEIGH = (
    "Weigh it as yourself: your schedule this hour, your regard for "
    "the one asking, your fears and your aims — you never agree "
    "merely to please. Reply ONLY with this JSON, starting at "
    "'{': {\"reasoning\": \"<one private sentence>\", "
    "\"accept\": true or false, \"note\": \"<one short line in "
    "your own voice — what you SAY, especially if you refuse, "
    "e.g. 'I need to be elsewhere right now.'>\"}")

# --- the prompt-size ladder's notes, left in the prompt where text was set aside
DYN_SHED_MEMORIES = "[Older memories set aside.]"

DYN_SHED_HISTORY = "[Earlier in this conversation is set aside.]"

_P4_GROUP_TAIL = "The tail of the message: the lord's act, the voice, the address, the closing line"

REGISTRY += [
    _p4("lord_just_did", "What the lord has just done", _P4_GROUP_TAIL, "DYN_LORD_JUST_DID",
        ("act",), "only when the player acted by chip (an accusation, a matter answered...) this turn"),
    _p4("voice_is_yours", "The voice is yours", _P4_GROUP_TAIL, "DYN_VOICE_IS_YOURS", (),
        "always - the last guard before the length rule"),
    _p4("addressed", "How they would be addressed", _P4_GROUP_TAIL, "DYN_ADDRESSED", ("wish",),
        "only when the person you speak with has a standing wish about how to be addressed"),
    _p4("closing", "The closing line - give only your next turn", _P4_GROUP_TAIL, "DYN_CLOSING",
        ("name",), "always - the very last line of the user message"),
    _p4("decision_ask", "A decision is asked of you", _P4_GROUP_TAIL, "DYN_DECISION_ASK", ("ask",),
        "only for a decision ask (a yes/no put to the soul outside the parley turn)"),
    _p4("decision_weigh", "A decision - weigh it, and the JSON reply", _P4_GROUP_TAIL,
        "DYN_DECISION_WEIGH", (), "only for a decision ask, after the question"),
    _p4("shed_memories", "Set aside - older memories", _P4_GROUP_TAIL, "DYN_SHED_MEMORIES", (),
        "only when the prompt outgrows its slot and memories are cut short"),
    _p4("shed_history", "Set aside - the earlier conversation", _P4_GROUP_TAIL, "DYN_SHED_HISTORY", (),
        "only when the prompt outgrows its slot and the transcript is cut to its tail"),
]


# ============================================================================
# COUNCIL SITTING - active matter grounding & volatile chair directives
# (Wave A4: end-of-prompt grounded matter rail + chair pullback + Step 5 cue).
# Plain factual directives only — no example speech lines (LLM Prompt Law).
# ============================================================================
DYN_COUNCIL_ACTIVE_MATTER = (
    "ACTIVE COUNCIL MATTER & VERIFIED FACTS\n"
    "Matter before the table: {matter}\n"
    "Verified facts on record:\n"
    "{facts}\n"
    "Concrete courses open to this table:\n"
    "{motions}\n"
    "CLOSED-WORLD GROUNDING: Argue strictly from the verified facts above, "
    "your own sheet and memories, and what has been spoken aloud at this "
    "table. Do not invent unrecorded shipments, missing sums, unseen "
    "ledgers, or unnamed people.")

DYN_CHAIR_PULLBACK = (
    "CHAIR'S DUTY THIS TURN: Talk at the table has run long or drifted "
    "away from the business at hand. In your own voice, draw the council "
    "firmly back to the active matter ({matter}), briefly gather where "
    "opinion stands, and ask your lord whether to put a motion to the "
    "floor.")

DYN_CHAIR_BETWEEN_MATTERS = (
    "CHAIR'S DUTY THIS TURN (BETWEEN MATTERS): The previous business "
    "({settled}) is now settled. {next_line} In your own voice, briefly "
    "acknowledge the close of that business and ask your lord whether to "
    "take up further business or close the council. Do not invent new "
    "matters or re-open what was just settled.")

DYN_CHAIR_NEXT_WAITING = (
    "The next matter waiting on the agenda is: {next_matter}.")

DYN_CHAIR_NO_NEXT = "No further matters wait on the agenda."

# CASES C5b: each course open on the matter carries its id in brackets, so a councillor can urge one
# (propose_lead); the note after the list says what urging is and is not.
DYN_COUNCIL_COURSE = "- {label} [{id}]: {effect}"

DYN_COUNCIL_COURSE_BARE = "- {label} [{id}]"

DYN_PROPOSE_LEAD_NOTE = (
    "If you would urge the table toward one of these courses, give its bracketed id as propose_lead; "
    "urging is not deciding, and only the lord's decree or a vote settles it.")

_P4_GROUP_COUNCIL = "Council sitting: active matter & volatile chair directives"

REGISTRY += [
    _p4("council_active_matter", "Council - active matter & verified facts",
        _P4_GROUP_COUNCIL, "DYN_COUNCIL_ACTIVE_MATTER",
        ("matter", "facts", "motions"),
        "at a formal council sitting, placed near the prompt tail to ground debate in verified graph facts and concrete motions"),
    _p4("council_course", "Council - one course open, with its id", _P4_GROUP_COUNCIL,
        "DYN_COUNCIL_COURSE", ("label", "id", "effect"),
        "once per course in the active matter's list, when the course has an effect line"),
    _p4("council_course_bare", "Council - one course open, with its id (no effect line)",
        _P4_GROUP_COUNCIL, "DYN_COUNCIL_COURSE_BARE", ("label", "id"),
        "once per course in the active matter's list, when the course has no effect line"),
    _p4("propose_lead_note", "Council - urging a course (propose_lead)", _P4_GROUP_COUNCIL,
        "DYN_PROPOSE_LEAD_NOTE", (),
        "after the active matter's courses, when two or more courses are open (cases C5b)"),
    _p4("chair_pullback", "Council chair - pull wandering talk back",
        _P4_GROUP_COUNCIL, "DYN_CHAIR_PULLBACK", ("matter",),
        "one-turn volatile directive for the chair when talk on a matter has run long or drifted"),
    _p4("chair_between_matters", "Council chair - ask whether to continue or close",
        _P4_GROUP_COUNCIL, "DYN_CHAIR_BETWEEN_MATTERS",
        ("settled", "next_line"),
        "one-turn volatile directive for the chair in Step 5 (between_matters) after a matter is ratified"),
    _p4("chair_next_waiting", "Council chair - next agenda matter clause",
        _P4_GROUP_COUNCIL, "DYN_CHAIR_NEXT_WAITING", ("next_matter",),
        "fills {next_line} in DYN_CHAIR_BETWEEN_MATTERS when another matter waits on the agenda"),
    _p4("chair_no_next", "Council chair - no further matters clause",
        _P4_GROUP_COUNCIL, "DYN_CHAIR_NO_NEXT", (),
        "fills {next_line} in DYN_CHAIR_BETWEEN_MATTERS when no further matter waits on the agenda"),
]
