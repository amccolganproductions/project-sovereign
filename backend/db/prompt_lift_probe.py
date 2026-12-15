"""
Prompt lift probe - PROMPT EDITOR v2. Equivalence checks for lifted prompt wording.

A lift moves fixed prose out of code into a named template and changes NO byte of the prompt.
prompt_snapshot_probe proves that for the branches a staged scenario reaches; this probe proves
it for EVERY branch of a lifted function that the snapshot cannot stage, by keeping a verbatim
copy of the OLD expression beside the NEW one (template + ddp.fill + the glue main.py keeps) and
asserting equal strings across every argument combination the callers use.

Also guards the template module itself: every REGISTRY entry names a plain-literal constant, its
slots are exactly the {placeholders} in the text, no template has whitespace at its edges, and
fill() is single-pass.

P2 (dialogue dynamic sections, region A): known-facts fixed lines, mention RAG, the last
exchanges, SECTION 1.5, MOMENTS AGO, SECTION 0.6 STATION, YOUR POST (servant, knight).
P3 (region B): SECTION 0.95 thread, memories, THE MOMENT, YOUR WITS, WHO YOU ARE / SECTION 1,
0.7 local knowledge, 0.75-0.78 shop headers, 0.8 away, 0.9 road, 0.96 chair, facts preamble,
joiner note, entry reason.

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe prompt_lift_probe
"""
import os as _os_gate
if not _os_gate.environ.get("PROMPT_LIFT_EQUIV"):
    print("SKIP: " + 'a one-time proof that the prompt-editor lift moved no prompt byte; it compares against the pre-lift wording, so it goes red once the author edits a template. Set PROMPT_LIFT_EQUIV=1 to prove a new lift.')
    raise SystemExit(0)
import ast
import itertools
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import dialogue_dynamic_prompts as ddp  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


# ---------------------------------------------------------------- the module itself
_src_path = os.path.join(os.path.dirname(__file__), "..", "dialogue_dynamic_prompts.py")
with open(_src_path, encoding="utf-8") as _f:
    _tree = ast.parse(_f.read())
_literal_consts = {}
for _node in _tree.body:
    if isinstance(_node, ast.Assign) and len(_node.targets) == 1 \
            and isinstance(_node.targets[0], ast.Name) \
            and _node.targets[0].id.startswith("DYN_"):
        _literal_consts[_node.targets[0].id] = isinstance(
            _node.value, ast.Constant) and isinstance(_node.value.value, str)
check("every DYN_ constant is a plain string literal (no f-string / + / format)",
      bool(_literal_consts) and all(_literal_consts.values()))
_reg_consts = [r["const"] for r in ddp.REGISTRY]
check("REGISTRY lists every DYN_ constant exactly once",
      sorted(_reg_consts) == sorted(_literal_consts) and len(set(_reg_consts)) == len(_reg_consts))
check("REGISTRY ids are unique", len({r["id"] for r in ddp.REGISTRY}) == len(ddp.REGISTRY))
_bad_slots = []
_bad_edge = []
for r in ddp.REGISTRY:
    text = getattr(ddp, r["const"])
    found = tuple(sorted(set(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", text))))
    if found != tuple(sorted(r["slots"])):
        _bad_slots.append((r["const"], found, r["slots"]))
    if text != text.strip():
        _bad_edge.append(r["const"])
    for k in ("id", "name", "group", "const", "slots", "when"):
        if k not in r:
            _bad_slots.append((r.get("const"), "missing key", k))
check("every REGISTRY entry's slots are exactly its {placeholders} (%s)" % _bad_slots[:3], not _bad_slots)
check("no template has whitespace at its edges (%s)" % _bad_edge[:3], not _bad_edge)
check("fill is single pass (a slot value holding {x} is not refilled)",
      ddp.fill("a {x} b", x="{y}", y="NO") == "a {y} b")
check("fill leaves unknown braces alone",
      ddp.fill('{"k": {x}} {z}', x="1") == '{"k": 1} {z}')

# ---------------------------------------------------------------- known facts fixed lines
check("KF headers equal the old literals",
      ddp.DYN_KF_OWN_HEADER + "\n" ==
      "SECTION 1.1: YOUR OWN CHARACTER PROFILE (the rest of SECTION 1 — your age, faith, looks, goals, secret)\n"
      and ddp.DYN_KF_PRESENT_HEADER + "\n" == "SECTION 2: CHARACTERS PRESENT IN THE ROOM\n"
      and ddp.DYN_KF_ABSENT_HEADER + "\n" == "SECTION 3: OTHER PEOPLE OF IMPORTANCE OUTSIDE THE ROOM (ABSENT)\n"
      and ddp.DYN_KF_CONNECTIONS_HEADER + "\n" ==
      "SECTION 4: ACQUAINTANCES AND PEOPLE YOU HAVE MET (CONNECTION SUMMARY):\n")
check("KF empty lines equal the old literals",
      "  " + ddp.DYN_KF_PRESENT_EMPTY + "\n\n" == '  * No other characters physically present in the room.\n\n'
      and "  " + ddp.DYN_KF_ABSENT_EMPTY + "\n\n" == '  * No significant absent characters on your mind.\n\n')
check("KF connections-truncated line equals the old literal",
      "  " + ddp.DYN_KF_CONNECTIONS_TRUNCATED + "\n" ==
      ("  * (Others of this house you also know by name are not "
       "listed here for want of room — do not invent them.)\n"))
for formal in (False, True):
    old = ("- Also at this table, and known to you — their office, and how you "
           "regard them:\n" if formal else
           "- Also present in the room (you know them by face; no more than this):\n")
    new = (ddp.DYN_KF_ROSTER_FORMAL if formal else ddp.DYN_KF_ROSTER_ROOM) + "\n"
    check("KF roster lead line, formal=%s" % formal, old == new)
for n in (1, 7, 30):
    old = (f"  * …and {n} "
           "more souls about the room, none of them on your mind.\n")
    new = "  " + ddp.fill(ddp.DYN_KF_ROSTER_MORE, count=n) + "\n"
    check("KF roster 'and N more', N=%d" % n, old == new)
_masked = ["  * Maid Aelfled (a household maid)", "  * Cook (a cook)"]
old = ("- Also in the room, household folk you know by their livery and "
       "their work rather than by name:\n"
       + "\n".join(_masked) + "\n"
       "  * These are real people standing here. They see and hear what "
       "passes; count them when you speak of who is present, and mind "
       "them before you say anything you would not have carried below "
       "stairs.\n\n")
new = (ddp.DYN_KF_MASKED_HEADER + "\n"
       + "\n".join(_masked) + "\n"
       "  " + ddp.DYN_KF_MASKED_FOOTER + "\n\n")
check("KF masked household block", old == new)

# the letter dossier matchers (main.letter_dossier) read these same templates
_facts = ddp.DYN_KF_PRESENT_HEADER + "\n  " + ddp.DYN_KF_PRESENT_EMPTY + "\nX"
_t = _facts.replace(ddp.DYN_KF_PRESENT_HEADER, "THE ONE YOU ARE WRITING TO")
_t = _t.replace("  " + ddp.DYN_KF_PRESENT_EMPTY + "\n", "")
check("letter_dossier matchers still strip the heading and the empty-room line",
      _t == "THE ONE YOU ARE WRITING TO\nX")

# ---------------------------------------------------------------- mention RAG
for name, role in (("Aldric", "a knight"), ("Edith", "a commoner")):
    for op, tr, fr in (("warm", "wary", "none"), ("cold", "trusting", "great")):
        old = (f"  * {name} ({role}) — you know them: "
               f"Opinion {op}, "
               f"Trust {tr}, Fear {fr}.")
        new = "  " + ddp.fill(ddp.DYN_MENTION_KNOWN, name=name, role=role,
                              opinion=op, trust=tr, fear=fr)
        check("mention known %s/%s/%s/%s" % (name, op, tr, fr), old == new)
    old = f"  * {name} ({role}) — you know them."
    check("mention known bare " + name,
          old == "  " + ddp.fill(ddp.DYN_MENTION_KNOWN_BARE, name=name, role=role))
    old = (f"  * {name} ({role}) — a name you have heard, but not a "
           "person you personally know; do not invent facts about them.")
    check("mention heard-of " + name,
          old == "  " + ddp.fill(ddp.DYN_MENTION_HEARD, name=name, role=role))
_out = ["  * A (x)"]
check("mention header",
      ("SOMEONE ABSENT WAS JUST NAMED (recall only what you truly know):\n"
       + "\n".join(_out) + "\n\n") ==
      (ddp.DYN_MENTION_HEADER + "\n" + "\n".join(_out) + "\n\n"))

# ---------------------------------------------------------------- the last exchanges
for th, body in (("I mistrust him", 'Aldric (to you): "Well met."'), ("a {brace} thought", "x {y} z")):
    _label = "Edith (you, 10:02 AM)"
    old = (f"- {_label}:\n"
           f"    [Your private thought]: {str(th).strip()}\n"
           f"    [What you said & did]: {body}")
    new = (f"- {_label}:\n"
           "    " + ddp.fill(ddp.DYN_LAST_EXCHANGES_THOUGHT,
                             thought=str(th).strip()) + "\n"
           "    " + ddp.fill(ddp.DYN_LAST_EXCHANGES_SAID, said=body))
    check("last exchanges own line with thought: " + th[:12], old == new)
_rendered_ex = "- Aldric: hello"
check("last exchanges header",
      (f"THE LAST EXCHANGES (what passed between you and what YOU were thinking — your turn answers this):\n"
       f"{_rendered_ex}\n") ==
      (ddp.DYN_LAST_EXCHANGES_HEADER + "\n" f"{_rendered_ex}\n"))

# ---------------------------------------------------------------- SECTION 1.5 / MOMENTS AGO
for directive in ("She yields the argument.", "Wait {not_a_slot} here"):
    old = ("SECTION 1.5: WHAT JUST HAPPENED (the outcome is already decided "
           "— PERFORM it, in your voice, without changing it):\n"
           f"  {directive}\n\n")
    check("section 1.5 outcome directive: " + directive[:10],
          old == ddp.fill(ddp.DYN_OUTCOME_DIRECTIVE, directive=directive) + "\n\n")
tell = "You are part of a plot. Say nothing."
check("section 1.5 conspirator tell",
      f"SECTION 1.5: {tell}\n\n" == ddp.fill(ddp.DYN_CONSPIRATOR_DIRECTIVE, tell=tell) + "\n\n")
line = 'Edith: "My lord, a word."'
old = ("MOMENTS AGO you were mid-conversation here — it was "
       f"interrupted: \"{line}\"\n\n")
check("moments ago", old == ddp.fill(ddp.DYN_MOMENTS_AGO, line=line) + "\n\n")

# ---------------------------------------------------------------- SECTION 0.6 STATION
def _old_station_commoner(pl_name, pl_fem, is_lord, serves_here, style_line):
    _pl_lordship = "lady" if pl_fem else "lord"
    _pl_their = "her" if pl_fem else "his"
    if is_lord and serves_here:
        _standing = (f"{pl_name} is the {_pl_lordship} of this "
                     "household — master of your wages, your bed, and "
                     "your future")
    elif is_lord:
        _standing = (f"{pl_name} is the {_pl_lordship} of this "
                     "house")
    else:
        _standing = (f"{pl_name} is a titled noble far above your "
                     f"station; under this roof {_pl_their} rank "
                     "commands courtesy")
    return (
        "SECTION 0.6: STATION\n"
        f"  * You are a commoner; {_standing}.\n"
        + style_line +
        "  * Deference is your baseline: proper address, "
        "measured words, readiness to be useful. Your relationship "
        "scores shape HOW you defer (a Craven maid stammers and "
        "over-apologizes; a Diligent cook is brisk but proper; high "
        "Opinion warms into devoted service) — low scores mean "
        "unremarkable dutiful service, never curtness. Warmth and "
        "familiarity may creep in where the two of you have earned "
        "it and the moment allows; a long-trusted servant is not a "
        "stranger, and need not speak like one.\n"
        "  * Boldness, cheek, or coldness toward a noble is a "
        "deliberate, dangerous act — chosen only with strong cause, "
        "real courage, and full awareness of what it could cost you.\n"
        "  * What you swallow in their presence still costs you: the "
        "retort you bite back, the unfairness you bow to — feel that "
        "cost privately (in your thought), even as your words stay "
        "proper.\n\n")


def _new_station_commoner(pl_name, pl_fem, is_lord, serves_here, style_line):
    _pl_lordship = "lady" if pl_fem else "lord"
    _pl_their = "her" if pl_fem else "his"
    if is_lord and serves_here:
        _standing = ddp.fill(ddp.DYN_STATION_STANDING_HOUSEHOLD_LORD,
                             name=pl_name, lordship=_pl_lordship)
    elif is_lord:
        _standing = ddp.fill(ddp.DYN_STATION_STANDING_LORD,
                             name=pl_name, lordship=_pl_lordship)
    else:
        _standing = ddp.fill(ddp.DYN_STATION_STANDING_TITLED,
                             name=pl_name, their=_pl_their)
    return (
        ddp.DYN_STATION_HEADER + "\n"
        "  * " + ddp.fill(ddp.DYN_STATION_COMMONER,
                          standing=_standing) + "\n"
        + style_line +
        "  * " + ddp.DYN_STATION_COMMONER_DEFERENCE + "\n"
        "  * " + ddp.DYN_STATION_COMMONER_BOLDNESS + "\n"
        "  * " + ddp.DYN_STATION_COMMONER_COST + "\n\n")


def _old_style_line(gender, wish):
    if wish:
        _addr_wish_line = (
            f"they once bade you: \"{wish}\" — honor that wish "
            "faithfully and with a servant's judgment (mind the company "
            "present); where it applies it outranks the common form. "
            "Everyone ELSE of rank you still address properly.")
        return "  * THEIR STANDING WISH ON ADDRESS: " \
               + _addr_wish_line + "\n"
    elif gender == "Male":
        return ("  * The noble before you is a MAN: 'my lord' / "
                "'m'lord' is the form.\n")
    elif gender == "Female":
        return ("  * The noble before you is a WOMAN: 'my lady' / "
                "'m'lady' is the form.\n")
    return ""


def _new_style_line(gender, wish):
    if wish:
        _addr_wish_line = ddp.fill(ddp.DYN_ADDRESS_WISH, wish=wish)
        return "  * " + ddp.fill(
            ddp.DYN_STATION_STYLE_WISH, wish_line=_addr_wish_line) + "\n"
    elif gender == "Male":
        return "  * " + ddp.DYN_STATION_STYLE_MAN + "\n"
    elif gender == "Female":
        return "  * " + ddp.DYN_STATION_STYLE_WOMAN + "\n"
    return ""


_styles = []
for gender, wish in itertools.product(("Male", "Female", "", "Other"),
                                      ("", "call me by my name", 'say "{sir}" only')):
    o, n = _old_style_line(gender, wish), _new_style_line(gender, wish)
    _styles.append(o)
    check("station style line gender=%r wish=%r" % (gender, wish), o == n)
for (fem, is_lord, serves), sl in itertools.product(
        itertools.product((False, True), (False, True), (False, True)), _styles[:4] + _styles[-2:]):
    check("station commoner fem=%s lord=%s household=%s style=%r" % (fem, is_lord, serves, sl[:20]),
          _old_station_commoner("Count Aldric", fem, is_lord, serves, sl)
          == _new_station_commoner("Count Aldric", fem, is_lord, serves, sl))
for fem, lordship, their, them in (
        (False, "lord", "his", "him"), (True, "lady", "her", "her")):
    check("station standing lord_land fem=%s" % fem,
          ddp.fill(ddp.DYN_STATION_STANDING_LORD_LAND,
                   name="Count Aldric", lordship=lordship, their=their)
          == f"Count Aldric is the {lordship} of these lands, and you live under {their} rule")
    check("station standing titled_open fem=%s" % fem,
          ddp.fill(ddp.DYN_STATION_STANDING_TITLED_OPEN,
                   name="Count Aldric", their=their, them=them)
          == f"Count Aldric is a titled noble far above your station; {their} rank commands courtesy wherever you meet {them}")
check("outdoor presence headers match verbatim",
      ddp.DYN_PRESENT_KNOWN_OPEN_HEADER
      == "- Also present here (you know them by face; no more than this):"
      and ddp.DYN_PRESENT_FOLK_OPEN_HEADER
      == "- Others about (known by dress or work, not name):")
for gap in (1, 2, 3):
    for sl in (_styles[0], ""):
        old = (
            "SECTION 0.6: STATION\n"
            f"  * You are noble, but {'Duke Hal'} outranks you"
            f"{' by a wide margin' if gap >= 2 else ''} — this is "
            "not a conversation between equals, and your bearing must "
            "show it.\n"
            + sl +
            "  * Courtesy runs UPWARD: proper address, no "
            "interruption, disagreement wrapped in deference. You may "
            "counsel, hint, flatter, and steer — that is how power is "
            "worked from below — but a flat refusal or open contempt "
            "toward a greater lord is a deliberate, costly act.\n"
            "  * What you swallow in their presence still costs you: "
            "the retort you bite back, the pride you fold away — feel "
            "that cost privately (in your thought), even as your "
            "words stay courteous.\n\n")
        new = (
            ddp.DYN_STATION_HEADER + "\n"
            "  * " + ddp.fill(
                ddp.DYN_STATION_NOBLE_OUTRANKED, name='Duke Hal',
                margin=' by a wide margin' if gap >= 2 else '') + "\n"
            + sl +
            "  * " + ddp.DYN_STATION_NOBLE_COURTESY + "\n"
            "  * " + ddp.DYN_STATION_NOBLE_COST + "\n\n")
        check("station noble before greater noble gap=%d" % gap, old == new)

# ---------------------------------------------------------------- YOUR POST
for kind, title, fem in itertools.product(("page", "handmaid"), ("Count of Kent", None), (False, True)):
    _sv_name, _sv_title = "Lord Hal", title
    _sv_him = "her" if fem else "him"
    _sv_his = "her" if fem else "his"
    old = (
        f"  * YOUR POST: You are the bound {kind} and body "
        f"servant of {_sv_name}"
        f"{f' ({_sv_title})' if _sv_title else ''} — you wake "
        f"{_sv_him} of a morning, lay out {_sv_his} clothes, run "
        f"{_sv_his} errands and carry {_sv_his} words about the "
        f"castle, call {_sv_him} to dinner and supper, and ride "
        f"with {_sv_him} when bidden. Asked whether you are "
        f"{_sv_his} {kind}: you are, and say so with pride.\n")
    new = "  * " + ddp.fill(
        ddp.DYN_POST_SERVANT, kind=kind, name=_sv_name,
        title_part=f' ({_sv_title})' if _sv_title else '',
        him=_sv_him, his=_sv_his) + "\n"
    check("post servant kind=%s title=%s fem=%s" % (kind, title, fem), old == new)

for duty, title, fem in itertools.product(
        ("hall", "patrol", "escort", "riding", "with_lord", "captive", "unknown_duty"),
        ("Duke of Kent", None), (False, True)):
    _kp_name, _kp_title = "Lord Hal", title
    _kp_his = "her" if fem else "his"
    _kp_him = "her" if fem else "him"
    _kp_he = "she" if fem else "he"
    _old_now = {
        "hall": f"at home in {_kp_his} hall, at {_kp_his} call",
        "patrol": f"riding patrol on {_kp_his} roads",
        "escort": f"set to escort travellers on {_kp_his} roads",
        "riding": f"riding with {_kp_his} host to war",
        "with_lord": f"riding at {_kp_his} side on {_kp_his} journey",
        "captive": "a captive, held by the enemy",
    }.get(duty, f"at home in {_kp_his} hall, at {_kp_his} call")
    old = (
        f"  * YOUR POST: You are a sworn knight of the household of "
        f"{_kp_name}{f' ({_kp_title})' if _kp_title else ''} — you hold no "
        f"land of your own; you live in {_kp_his} hall at {_kp_his} charge, "
        f"draw {_kp_his} pay, and owe {_kp_him} your sword: to keep "
        f"{_kp_his} hall, ride {_kp_his} roads, and ride with {_kp_his} "
        f"host when {_kp_he} musters you. "
        f"Your present duty: {_old_now}. Your honour is your name, and "
        f"your faith to {_kp_him} is the whole of it.\n")
    _kp_hall = ddp.fill(ddp.DYN_POST_KNIGHT_DUTY_HALL, his=_kp_his)
    _kp_now = {
        "hall": _kp_hall,
        "patrol": ddp.fill(ddp.DYN_POST_KNIGHT_DUTY_PATROL, his=_kp_his),
        "escort": ddp.fill(ddp.DYN_POST_KNIGHT_DUTY_ESCORT, his=_kp_his),
        "riding": ddp.fill(ddp.DYN_POST_KNIGHT_DUTY_RIDING, his=_kp_his),
        "with_lord": ddp.fill(ddp.DYN_POST_KNIGHT_DUTY_WITH_LORD, his=_kp_his),
        "captive": ddp.DYN_POST_KNIGHT_DUTY_CAPTIVE,
    }.get(duty, _kp_hall)
    new = "  * " + ddp.fill(
        ddp.DYN_POST_KNIGHT, name=_kp_name,
        title_part=f' ({_kp_title})' if _kp_title else '',
        his=_kp_his, him=_kp_him, he=_kp_he, duty=_kp_now) + "\n"
    check("post knight duty=%s title=%s fem=%s" % (duty, title, fem), old == new)

# ---------------------------------------------------------------- P3: region B (main.py run_dialogue_generation)
# Every OLD expression below is a verbatim copy of what main.py had before the lift.

# --- SECTION 0.95 YOUR OWN THREAD
for _act, _room, _here in itertools.product(
        ("Smithing", "At leisure"), ("the solar", "the great hall"), ("", "the yard")):
    old_here = (
        f"  * Your schedule this hour: {_act}, in "
        f"{_room} — and you are there now. Weigh "
        "keeping to it as yourself — the diligent keep "
        "to it, the restless drift. If you choose to "
        "leave it and go elsewhere, excuse yourself "
        "courteously (set leave_room true); never vanish "
        "mid-sentence.")
    new_here = "  * " + ddp.fill(ddp.DYN_THREAD_SCHED_HERE, act=_act, room=_room)
    old_else = (
        f"  * Your schedule this hour: {_act}, in "
        f"{_room} — but you are not there; you are "
        + (f"in {_here}, " if _here else "")
        + "in this very scene, away from it. Speak from "
        "where you truly stand — never as if busy "
        "elsewhere. If your schedule pulls, excuse "
        "yourself courteously (set leave_room true).")
    new_else = "  * " + ddp.fill(
        ddp.DYN_THREAD_SCHED_ELSEWHERE, act=_act, room=_room,
        here=(f"in {_here}, " if _here else ""))
    check("thread schedule here/elsewhere %s/%s/%s" % (_act, _room, _here),
          old_here == new_here and old_else == new_else)
_duty = "At leisure, by the great hall"
old = (
    f"  * Your schedule this hour: {_duty} — and you "
    "ARE at it now, here in this very place, mid-task. Weigh "
    "staying with it as yourself — the diligent keep to it, "
    "the restless drift. If you choose to abandon it and go "
    "elsewhere, excuse yourself courteously (set leave_room "
    "true); never vanish mid-sentence.")
check("thread duty here", old == "  * " + ddp.fill(ddp.DYN_THREAD_DUTY_HERE, duty=_duty))
old = (
    f"  * Your schedule this hour would have you at: {_duty} — "
    "but you are NOT there now; you are HERE, in this very "
    "scene, away from that task. Speak from where you truly "
    "stand — never as if mid-task elsewhere. If your schedule pulls, "
    "excuse yourself courteously (set leave_room true).")
check("thread duty away", old == "  * " + ddp.fill(ddp.DYN_THREAD_DUTY_AWAY, duty=_duty))
_word_w = "to see the smith at the forge"
old = (
    f"A WORD YOU GAVE YOURSELF — {_word_w}. Let it stand "
    f"by leaving 'resolve' null, renew it by naming the same "
    f"place again, or set it down and go back to your schedule.\n")
check("thread word", old == ddp.fill(ddp.DYN_THREAD_WORD, word=_word_w) + "\n")
_aim_w, _state_w = "to win the miller's trust", "waiting on a delivery"
old = (
    f"  * Your private aim, in your own words: \"{_aim_w}\" — it "
    "may color your thoughts and choices; you do not blurt it.")
check("thread aim", old == "  * " + ddp.fill(ddp.DYN_THREAD_AIM, aim=_aim_w))
old = (
    f"  * Where your own business stands just now: \"{_state_w}\" "
    "— a passing fact about your day, not an ambition. Mention it "
    "only if it is genuinely relevant to what is being said.")
check("thread state", old == "  * " + ddp.fill(ddp.DYN_THREAD_STATE, state=_state_w))
_wl = ["  * a", "  * b"]
check("thread header", "SECTION 0.95: YOUR OWN THREAD\n" + "\n".join(_wl) + "\n\n"
      == ddp.DYN_THREAD_HEADER + "\n" + "\n".join(_wl) + "\n\n")

# --- memories
_stm, _ltm = ["  - one", "  - two"], ["  - old (Importance: 9/10, Date: 1060-01-01)"]
for _has_s, _has_l in itertools.product((True, False), (True, False)):
    old = "YOUR PROCEDURAL MEMORIES & RECOLLECTIONS:\n"
    if _has_s:
        old += "* SHORT-TERM MEMORIES (Witnessed events from the last 2 days):\n" + "\n".join(_stm) + "\n\n"
    else:
        old += "* SHORT-TERM MEMORIES: No significant events witnessed in the last 2 days.\n\n"
    if _has_l:
        old += "* LONG-TERM MEMORIES (Important past recollections, decay-sorted):\n" + "\n".join(_ltm) + "\n\n"
    else:
        old += "* LONG-TERM MEMORIES: No significant long-term recollections stored.\n\n"
    new = ddp.DYN_MEM_HEADER + "\n"
    if _has_s:
        new += ddp.DYN_MEM_STM_HEADER + "\n" + "\n".join(_stm) + "\n\n"
    else:
        new += ddp.DYN_MEM_STM_EMPTY + "\n\n"
    if _has_l:
        new += ddp.DYN_MEM_LTM_HEADER + "\n" + "\n".join(_ltm) + "\n\n"
    else:
        new += ddp.DYN_MEM_LTM_EMPTY + "\n\n"
    check("memories stm=%s ltm=%s" % (_has_s, _has_l), old == new)
check("summoned recollections block",
      ("* SUMMONED RECOLLECTIONS (Older decayed memories related to current topics):\n"
       + "\n".join(_ltm) + "\n\n")
      == (ddp.DYN_MEM_SUMMONED_HEADER + "\n" + "\n".join(_ltm) + "\n\n"))

# --- THE MOMENT, YOUR WITS
for _dc in ("", ", the feast of St. Martin"):
    old = (f"THE MOMENT — it is now {'ten past noon'}, "
           f"{'the sun high'}{_dc}.\n")
    new = ddp.fill(ddp.DYN_MOMENT, clock='ten past noon', phase='the sun high',
                   date_clause=_dc) + "\n"
    check("moment line date_clause=%r" % _dc, old == new)
old = (
    "YOUR WITS (these outweigh everything else about your voice): you are an "
    "imbecile. You speak in short, plain bursts — ten words is a long "
    "sentence for you. You lose the thread of clever talk, take "
    "figures of speech at face value, muddle names and sums, and "
    "answer the question you THINK was asked. Scheming, wordplay and "
    "courtly flourish are beyond you; what you have instead is blunt, "
    "guileless honesty and a slow, literal kindness or temper.\n")
check("wits imbecile", old == ddp.DYN_WITS_IMBECILE + "\n")
old = (
    "YOUR WITS: you are slow-witted. Plain words, plain thoughts; "
    "long words and layered schemes slip past you, and rather than "
    "pretend otherwise you say so plainly or fall quiet.\n")
check("wits slow", old == ddp.DYN_WITS_SLOW + "\n")

# --- WHO YOU ARE / SECTION 1 (identity block, whole)
for _noble, _vis, _hid, _tit, _heir in itertools.product(
        (True, False), (["Brave"], []), (["Lustful", "Wroth"], []), (["Count"], []), (["Count"], [])):
    npc = {"name": "Aldric", "role_desc": "a reeve of Larkhold", "is_noble": _noble,
           "visible_traits": _vis, "hidden_traits": _hid, "sexuality": "Straight",
           "piety": 3, "military_strength": 12, "titles": _tit, "heir_titles": _heir}
    _voice_line, _wits_line, serves_line, knight_line = "plainly", "WITS\n", "S\n", "K\n"
    _trait_play_block, pregnancy_line, faith_directive_line = "T\n", "P\n", "F\n"
    soul_section = "SOUL"
    approx_piety = lambda p: "devout"  # noqa: E731
    old = (
        "===================== WHO YOU ARE =====================\n"
        f"You are {npc['name']}, {npc['role_desc']}. This is a real, lived-in medieval world — the year is 1066 — not a tale with you as its hero. You are one real person among many; be exactly that, no larger and no smaller than you are. Most people are ordinary, and that is exactly right: a small, quiet, uncertain, or brief answer is not a failure, it is honest.\n"
        "HOW YOU SPEAK (this is a description of your voice, not lines to reuse — never repeat a phrase because it appears here; invent your own words every turn):\n"
        f"  {_voice_line}\n"
        f"{_wits_line}\n"
        "SECTION 1: YOUR PERSONAL PROFILE\n"
        f"{serves_line}"
        f"{knight_line}"
        f"  * Social Status: {'Noble' if npc['is_noble'] else 'Commoner'}.\n"
        f"  * Visible Traits: {', '.join(npc['visible_traits']) if npc['visible_traits'] else 'None'}\n"
        f"{_trait_play_block}"
        f"  * Hidden Traits / Subconscious Conditions: {', '.join(npc['hidden_traits']) if npc['hidden_traits'] else 'None'}\n"
        f"  * Sexuality: {npc['sexuality']} | Piety: {approx_piety(npc['piety'])} | Stress and Health: under YOUR HEART RIGHT NOW, near the end\n"
        f"{pregnancy_line}"
        f"  * Wealth: your purse is under YOUR HEART RIGHT NOW, near the end | Troops: {npc['military_strength']}\n"
        f"  * Titles Held: {', '.join(npc['titles']) if npc['titles'] else 'None'}\n"
        f"  * Line of Succession: {', '.join(npc['heir_titles']) if npc['heir_titles'] else 'None'}\n"
        f"{faith_directive_line}"
        "\n"
        f"{soul_section}")
    new = (
        ddp.DYN_IDENTITY_HEADER + "\n"
        + ddp.fill(ddp.DYN_IDENTITY_INTRO, name=npc['name'],
                   role_desc=npc['role_desc']) + "\n"
        + ddp.DYN_SPEAK_HEADER + "\n"
        f"  {_voice_line}\n"
        f"{_wits_line}\n"
        + ddp.DYN_PROFILE_HEADER + "\n"
        f"{serves_line}"
        f"{knight_line}"
        + "  " + ddp.fill(ddp.DYN_PROFILE_STATUS,
                           status='Noble' if npc['is_noble'] else 'Commoner') + "\n"
        + "  " + ddp.fill(ddp.DYN_PROFILE_VISIBLE,
                           traits=', '.join(npc['visible_traits']) if npc['visible_traits'] else 'None') + "\n"
        f"{_trait_play_block}"
        + "  " + ddp.fill(ddp.DYN_PROFILE_HIDDEN,
                           traits=', '.join(npc['hidden_traits']) if npc['hidden_traits'] else 'None') + "\n"
        + "  " + ddp.fill(ddp.DYN_PROFILE_SEXUALITY,
                           sexuality=npc['sexuality'],
                           piety=approx_piety(npc['piety'])) + "\n"
        f"{pregnancy_line}"
        + "  " + ddp.fill(ddp.DYN_PROFILE_WEALTH,
                           troops=npc['military_strength']) + "\n"
        + "  " + ddp.fill(ddp.DYN_PROFILE_TITLES,
                           titles=', '.join(npc['titles']) if npc['titles'] else 'None') + "\n"
        + "  " + ddp.fill(ddp.DYN_PROFILE_SUCCESSION,
                           succession=', '.join(npc['heir_titles']) if npc['heir_titles'] else 'None') + "\n"
        f"{faith_directive_line}"
        "\n"
        f"{soul_section}")
    check("identity block noble=%s vis=%s hid=%s tit=%s heir=%s" % (_noble, bool(_vis), bool(_hid), bool(_tit), bool(_heir)),
          old == new)

# --- SECTION 0.7 and 0.75-0.78
_trouble, _rfl = "the mill burned", ["reeves skim", "a riot brews"]
old = (f"  * Everyone in this county knows: {_trouble}. Speak of it as common "
       "talk if the moment calls for it — a grievance, a worry, or an aside.\n")
check("local trouble", old == "  * " + ddp.fill(ddp.DYN_LOCAL_TROUBLE, trouble=_trouble) + "\n")
old = ("  * Also common talk in this county: " + "; ".join(_rfl)
       + ". Speak of it as any local would if the talk turns that "
       "way.\n")
check("local ruled", old == "  * " + ddp.fill(ddp.DYN_LOCAL_RULED, lines="; ".join(_rfl)) + "\n")
_lk = ["  * x\n"]
check("local header", "SECTION 0.7: LOCAL KNOWLEDGE\n" + "".join(_lk) + "\n"
      == ddp.DYN_LOCAL_HEADER + "\n" + "".join(_lk) + "\n")
_sl = ["fact one", "fact two"]
for _old_h, _new_h in (
        ("SECTION 0.75: YOUR COUNTER\n", ddp.DYN_SHOP_COUNTER_HEADER + "\n"),
        ("SECTION 0.755: YOUR HOUSE\n", ddp.DYN_SHOP_HOUSE_HEADER + "\n"),
        ("SECTION 0.76: YOUR WAGES\n", ddp.DYN_SHOP_WAGES_HEADER + "\n"),
        ("SECTION 0.77: THE CHEST\n", ddp.DYN_SHOP_CHEST_HEADER + "\n"),
        ("SECTION 0.775a: THE STATE OF THE HOUSE\n"
         "  (What you yourself know of the lordship you rule or "
         "serve. These are YOUR affairs: when you are asked how "
         "the house or the lands fare, answer from them, in your "
         "own words, as frankly as your nature and the asker "
         "allow.)\n", ddp.DYN_SHOP_COURT_HEADER + "\n"),
        ("SECTION 0.775: THE STORES\n", ddp.DYN_SHOP_STORES_HEADER + "\n"),
        ("SECTION 0.78: YOUR TRADE\n", ddp.DYN_SHOP_TRADE_HEADER + "\n")):
    check("shop header %s" % _old_h.splitlines()[0],
          _old_h + "".join(f"  * {l}\n" for l in _sl) + "\n"
          == _new_h + "".join(f"  * {l}\n" for l in _sl) + "\n")

# --- SECTION 0.8 AWAY FROM THE KEEP (not reached by the snapshot)
for _away in ([{"name": "Edda", "back_in": "in 3 days"}],
              [{"name": "Edda", "back_in": "in 3 days"}, {"name": "Brand"}],
              [{"name": "Brand", "back_in": ""}]):
    old = (
        "SECTION 0.8: AWAY FROM THE KEEP\n"
        "  * Travelling, not here now: "
        + "; ".join(a["name"] + (f" ({a['back_in']})"
                                 if a.get("back_in") else "")
                    for a in _away)
        + ". You KNOW they are away — speak of them freely if they come "
          "up (where they have gone, when they are due back, your hopes "
          "or worries for them). Only do not mistake them for someone "
          "standing here in the room.\n\n")
    new = (
        ddp.DYN_AWAY_HEADER + "\n"
        "  * "
        + ddp.fill(ddp.DYN_AWAY_BODY, roster="; ".join(
            a["name"] + (f" ({a['back_in']})"
                         if a.get("back_in") else "")
            for a in _away))
        + "\n\n")
    check("away section %d souls" % len(_away), old == new)

# --- SECTION 0.9 and 0.96
_word = "Lord Hal rides for Dunmere on Thursday"
check("word of the road", ("SECTION 0.9: WORD OF THE ROAD\n" f"  * {_word}\n\n")
      == (ddp.DYN_ROAD_HEADER + "\n" f"  * {_word}\n\n"))
for _matter_ch in ("", "the grain shortfall"):
    old = (
        "SECTION 0.96: YOU CHAIR THIS COUNCIL\n"
        "  * The board sits under YOUR hand. You are not merely one "
        "voice at it — keeping the sitting moving is your office, and "
        "the table will drift without you.\n"
        "  * Hold them to the matter. If the talk has wandered off it, "
        "say so plainly and bring it back.\n"
        "  * DRAW OUT THE SILENT BY NAME. If a councillor has sat "
        "quiet and the question touches their office, call on them "
        "outright by their own name, never by the title of their office. Naming someone "
        "hands them the floor; it is the chief instrument you have, "
        "and a chair who never uses it is not chairing.\n"
        "  * Sum up where the table stands before moving on, so it "
        "does not chew the same ground twice: what has been urged for "
        "and against, and what is truly settled. Nothing is settled by "
        "talk alone; only your lord's own decree or a vote of the table "
        "settles a thing, and you never declare as agreed or ordered what "
        "neither has decided.\n"
        "  * When a matter is argued out, PUT THE QUESTION to the "
        "table in plain words and ask how the council says.\n"
        "  * Defer to your lord — he may take the matter from you at "
        "any moment, and you give way without complaint. Between his "
        "words, the running of the sitting is yours.\n"
        + (f"  * The question presently before the table: {_matter_ch}\n"
           if _matter_ch else "")
        + "\n")
    new = (
        ddp.DYN_CHAIR_HEADER + "\n"
        "  " + ddp.DYN_CHAIR_OFFICE + "\n"
        "  " + ddp.DYN_CHAIR_MATTER + "\n"
        "  " + ddp.DYN_CHAIR_SILENT + "\n"
        "  " + ddp.DYN_CHAIR_SUMMARY + "\n"
        "  " + ddp.DYN_CHAIR_QUESTION + "\n"
        "  " + ddp.DYN_CHAIR_DEFER + "\n"
        + ("  " + ddp.fill(ddp.DYN_CHAIR_BEFORE_TABLE,
                           matter=_matter_ch) + "\n"
           if _matter_ch else "")
        + "\n")
    check("chair section matter=%r" % _matter_ch, old == new)

# --- FACTS preamble, joiner note, entry reason
old = (
    "FACTS YOU KNOW ABOUT OTHERS (based on family ties, proximity, and familiarity):\n"
    "HOW TO READ THE FEELINGS BELOW — they run from -100 to +100: opinion (loathing <-> love), "
    "trust (suspicion <-> faith), fear (bold <-> terror), attraction (repulsed <-> infatuated), "
    "esteem (they trample what you admire <-> they embody it — the moral measure, distinct from "
    "liking them). "
    "YOUR OWN feelings are exact and certain — you know your own heart to the number; sign AND size "
    "both matter (+70 is far warmer than +15) and should colour how you treat someone, though you "
    "never say a number aloud. What OTHERS feel toward YOU you only READ from their bearing: it is "
    "your read, not the truth, and it can be wrong — wide and unsure for a stranger or an acquaintance, "
    "close for someone of your inner circle. How the PLAYER regards you, you cannot know at all.\n")
check("facts preamble", old == ddp.DYN_FACTS_HEADER + "\n" + ddp.DYN_FACTS_HOWTO + "\n")
old = (
    "NOTE: You have only just stepped into this talk. Every line above passed between the others before you were part of it; a question the lord put earlier was put to whoever he was speaking with then, not to you. Your physical action (*) must show you coming in — a step forward, a turned head, a cleared throat — before your first words.\n\n")
check("joiner note", old == ddp.DYN_JOINER_NOTE + "\n\n")
_why_er = "the lord sent for her"
old = (
    f"HOW YOU CAME INTO THIS TALK: {_why_er}. Your first words "
    f"come from that - say what brought you, or answer what was "
    f"put to you. You are not puzzled to be here.\n\n")
check("entry reason", old == ddp.fill(ddp.DYN_ENTRY_REASON, why=_why_er) + "\n\n")

# ================================================================ P4 (region C)
# Each check keeps the OLD expression (verbatim from main.run_dialogue_generation before the lift)
# beside the NEW one (templates + the glue main.py keeps), over every branch the callers reach.

# --- mood
for _expr in (None, "with a hard edge {mood} and {x}"):
    _cm = "grim"
    _sc_old = (f"When it does surface, it surfaces YOUR way — {_expr} "
               if _expr else "Let it surface, or stay hidden, exactly as THIS person would. ")
    old = (
        f"YOUR MOOD RIGHT NOW — you feel {_cm}. This is only one thread of you this moment; "
        f"do not act it out as a label. {_sc_old}"
        "Weigh it EQUALLY with everything else that shapes your reply: your traits and personality, your "
        "goals and secrets, WHO you are speaking with and how you regard them (your opinion, trust, fear, "
        "and attraction toward them), your rank beside theirs, where you stand and who might overhear, your "
        "health, and your stress (a frayed, high-stress soul boils over where a settled one lets a thing "
        "pass). Give the mood no more weight than any of these; answer as the whole person, not the feeling. "
        "If the moment turns your mood, CHANGE IT in the 'mood' key that same turn — the world "
        "only knows the mood you declare, so a temper you play but never declare leaves you registered as "
        f"{_cm} to everyone and everything else. Do not flip at a mere greeting or pleasantry, but do "
        "not sit on a mood the scene has genuinely broken either.\n\n")
    _sc_new = (ddp.fill(ddp.DYN_MOOD_SURFACE_SOUL, expr=_expr) if _expr
               else ddp.DYN_MOOD_SURFACE_PLAIN)
    check("mood expr=%r" % _expr,
          old == ddp.fill(ddp.DYN_MOOD, mood=_cm, surface=_sc_new) + "\n\n")

# --- heart
for _ht in ("", "wary, and cold {x}"):
    old = (
        "YOUR HEART RIGHT NOW — exact, for you know your own heart; it shifts "
        "as the talk goes:\n"
        "  * Yourself: Stress: calm | Health: "
        "90/100 | Purse: "
        "2s 3d (27 pence; "
        "a few coins) — you know your own "
        "purse, with a tithe owed\n"
        + f"  * Toward Edda: warm\n"
        + (f"    Their feelings toward you (your read of them — "
           f"approximate): {_ht}\n" if _ht else "")
        + "\n")
    new = (
        ddp.DYN_HEART_HEADER + "\n"
        "  " + ddp.fill(ddp.DYN_HEART_SELF, stress="calm", health=90, purse="2s 3d",
                         pence=27, phrase="a few coins", means=", with a tithe owed") + "\n"
        + "  " + ddp.fill(ddp.DYN_HEART_TOWARD, name="Edda", opinion="warm") + "\n"
        + ("    " + ddp.fill(ddp.DYN_HEART_THEIR, read=_ht) + "\n" if _ht else "")
        + "\n")
    check("heart read=%r" % _ht, old == new)

# --- voice
for _w, _pw in itertools.product((True, False), (True, False)):
    old = (
        ("YOUR VOICE RIGHT NOW — you are whispering, heard only by those you "
         "speak with. Keep whispering while the matter is secret, and speak "
         "normally again the moment it need not be.\n"
         if _w else
         "YOUR VOICE RIGHT NOW — you are speaking normally, and the whole room "
         "can hear you. If this turn touches a secret, a plot, or something not "
         "for other ears, whisper it; you stay low until you choose to speak "
         "normally again.\n")
        + ("The one you speak with has DROPPED THEIR VOICE to you — they whisper. "
           "You MAY lean in and answer low if the matter warrants, or keep your "
           "normal voice; the choice is yours. But a lowered voice counts only "
           "if you choose to whisper this turn: one your beat merely describes "
           "leaves you speaking at full voice.\n\n"
           if _pw else "\n"))
    new = ((ddp.DYN_VOICE_WHISPERING + "\n" if _w else ddp.DYN_VOICE_NORMAL + "\n")
           + (ddp.DYN_VOICE_PLAYER_WHISPERS + "\n\n" if _pw else "\n"))
    check("voice whisper=%s player=%s" % (_w, _pw), old == new)

old = (
    f"YOUR FEET RIGHT NOW — you walk at {'Rolf'}'s heels "
    "by your own word, room to room, wherever he goes, until "
    "either of you ends it. Your schedule can wait, or not —"
    "that is yours to weigh against the company. If you would "
    "stop following, say so in character and list an 'unfollow' "
    "act.\n\n")
check("feet following", old == ddp.fill(ddp.DYN_FEET_FOLLOWING, name="Rolf") + "\n\n")

# --- body: the head, the sentences, the placements
_ph, _bs, _wh, _rm = "seated on the bench", ", beside Ann and Bo", ", back turned to Cy", ", in the hall"
old = (
    f"YOUR BODY RIGHT NOW — you are {_ph}{_bs}"
    f"{_wh}{_rm}. This is a "
    "physical FACT of the moment: narrate yourself ONLY from this "
    "position — no rising from a seat you are not in, no striding "
    "about while seated. ")
check("body head", old == ddp.fill(ddp.DYN_BODY_HEAD, phrase=_ph, beside=_bs, where=_wh, room=_rm) + " ")
check("body head, empty clauses",
      "YOUR BODY RIGHT NOW — you are standing. This is a physical FACT of the moment: narrate yourself ONLY from this position — no rising from a seat you are not in, no striding about while seated. "
      == ddp.fill(ddp.DYN_BODY_HEAD, phrase="standing", beside="", where="", room="") + " ")
check("body meal", ("The meal is real and before you: eat as you talk — a bite "
                    "held mid-air, a cup set down, grease wiped from fingers — "
                    "and let the food, the board, and your table-neighbours "
                    "enter your talk naturally. ") == ddp.DYN_BODY_MEAL + " ")
check("body holds", ("It holds until YOU change it: to stay as you are you list "
                     "nothing, and you never list a deed for the posture you already "
                     "hold. ") == ddp.DYN_BODY_HOLDS + " ")
check("body column", ("You move with the column; never let your beat show a "
                      "posture you have not taken.\n") == ddp.DYN_BODY_COLUMN + "\n")
check("body outdoors", ("To truly rise, sit or kneel on the ground, or step "
                        "elsewhere, list that deed in 'acts' this same turn; never "
                        "let your beat show a posture you have not taken.\n") == ddp.DYN_BODY_OUTDOORS + "\n")
check("body indoors", ("To truly rise, sit elsewhere, kneel, or cross the room, list "
                       "that deed in 'acts' this same turn; never let your beat show a "
                       "posture you have not taken.\n") == ddp.DYN_BODY_INDOORS + "\n")
_ol = ["Ann: seated", "Bo: standing, back turned to you"]
check("bodies around", ("BODIES AROUND YOU — " + "; ".join(_ol) + ". Speak to "
                        "and of them as you SEE them — never narrate their bodies "
                        "doing what they are not.\n")
      == ddp.fill(ddp.DYN_BODIES_AROUND, bodies="; ".join(_ol)) + "\n")
_tn, _poss = "Ann", "Ann's"
check("where: lying", ({"front": f", lying close before {_tn}", "behind": f", lying close behind {_tn}",
                        "beside": f", lying at {_poss} side"})
      == {"front": ddp.fill(ddp.DYN_WHERE_LYING_FRONT, name=_tn),
          "behind": ddp.fill(ddp.DYN_WHERE_LYING_BEHIND, name=_tn),
          "beside": ddp.fill(ddp.DYN_WHERE_LYING_BESIDE, poss=_poss)})
check("where: standing", ({"front": f", standing before {_tn}", "behind": f", standing behind {_tn}",
                           "beside": f", standing at {_poss} side"})
      == {"front": ddp.fill(ddp.DYN_WHERE_STANDING_FRONT, name=_tn),
          "behind": ddp.fill(ddp.DYN_WHERE_STANDING_BEHIND, name=_tn),
          "beside": ddp.fill(ddp.DYN_WHERE_STANDING_BESIDE, poss=_poss)})
for _own in (True, False):
    check("where: back turned own=%s" % _own,
          (f", your back turned to {_tn}" if _own else f", back turned to {_tn}")
          == ddp.fill(ddp.DYN_WHERE_BACK_TURNED_OWN if _own else ddp.DYN_WHERE_BACK_TURNED_OTHER, name=_tn))
    check("where: facing own=%s" % _own,
          (f", already turned to face {_tn}" if _own else f", turned to face {_tn}")
          == ddp.fill(ddp.DYN_WHERE_FACING_OWN if _own else ddp.DYN_WHERE_FACING_OTHER, name=_tn))
check("body beside / in room", (", beside " + " and ".join(["Ann", "Bo"]), f", in {'the hall'}")
      == (ddp.fill(ddp.DYN_BODY_BESIDE, names=" and ".join(["Ann", "Bo"])),
          ddp.fill(ddp.DYN_BODY_IN_ROOM, room="the hall")))
check("body phrases of the column",
      ("on your feet at the toll bar, beside the " "toll house door",
       "on foot, walking with the column",
       "in the saddle, riding at a walk in the " "column, the reins in your hands")
      == (ddp.DYN_BODY_PHRASE_TOLL, ddp.DYN_BODY_PHRASE_FOOT, ddp.DYN_BODY_PHRASE_SADDLE))
check("talk with / alone",
      (f"IN THIS CONVERSATION — you ({'Edda'}), " f"speaking with {', '.join(['A', 'B'])}.\n",
       f"IN THIS CONVERSATION — you ({'Edda'}) " "alone, for now.\n")
      == (ddp.fill(ddp.DYN_TALK_WITH, name="Edda", others=", ".join(["A", "B"])) + "\n",
          ddp.fill(ddp.DYN_TALK_ALONE, name="Edda") + "\n"))
_ls = ["A", "B"]
check("talk bystanders", (
    "PRESENT BUT NOT PART OF IT — "
    + ", ".join(_ls)
    + ". They stand within earshot and hear every word you "
    "speak, but they are not in this talk and have no standing "
    "to answer you. If one of them belongs in it — you want "
    "their counsel or their testimony, the matter is theirs, "
    "or you would rather defer to them — draw them in with an "
    "'invite' act in the same turn you first speak to them. "
    "Address one without drawing them in and you are talking "
    "at someone who cannot reply. (A command needs no "
    "invitation: one who serves you hears it from across the "
    "room.)\n") == ddp.fill(ddp.DYN_TALK_BYSTANDERS, names=", ".join(_ls)) + "\n")

# --- where your feet can take you
_parts_f = ["  Adjoining: Hall", "  Rooms in this keep: Bower"]
for _lane_player in (True, False):
    if not _lane_player:
        _fh = (
            "WHERE YOUR FEET CAN TAKE YOU — to walk somewhere "
            "with the one you speak with, list a 'lead' act aimed "
            "at one of these (by the id shown with it below). "
            "They answer on their own turn; if they come, the two "
            "of you truly walk there together, the whole way, and "
            "YOUR BODY RIGHT NOW will name the place once you have "
            "arrived. Until it does, you are still where it says "
            "you are. ")
    else:
        _fh = (
            "WHERE YOUR FEET CAN TAKE YOU — a 'go' act aimed at any of "
            "these (by the id shown with it below) and you will truly "
            "walk there, room by room; a 'lead' act instead if you "
            "want the one you speak with to come too. ")
    old = (_fh
           + "These are OTHER rooms: a bed, seat or hearth in the room "
           "you stand in is reached with its own act ('lie', 'sit') "
           "and the id of that furnishing, never with 'lead' or 'go'. "
           + "You do not know "
           "the shape of this place "
           "beyond what is named here: agree to take someone where "
           "they ask without telling them how the way runs.\n"
           + "\n".join(_parts_f) + "\n\n")
    _fh_new = (ddp.DYN_FEET_GO_OR_LEAD if _lane_player else ddp.DYN_FEET_LEAD_ONLY) + " "
    new = (_fh_new + ddp.DYN_FEET_OTHER_ROOMS + "\n" + "\n".join(_parts_f) + "\n\n")
    check("dest block player lane=%s" % _lane_player, old == new)
check("dest labels", ("Rooms in this keep", "Adjoining", "Where your schedule puts you")
      == (ddp.DYN_FEET_KIND_KEEP, ddp.DYN_FEET_KIND_ADJOINING, ddp.DYN_FEET_KIND_DUTY))
check("empty rooms", ("EMPTY ROOMS — nobody is in these right now: " + ", ".join(["Cellar", "Loft"]) + "\n")
      == ddp.fill(ddp.DYN_EMPTY_ROOMS, places=", ".join(["Cellar", "Loft"])) + "\n")
_mo = "to raise the levy"
check("motion on the floor", (
    f"\nA MOTION IS ON THE FLOOR: {_mo}\n"
    "Argue it. Say what it would cost or win, who it serves and "
    "who it hurts, and press the others. Do NOT announce which "
    "way you will vote and do not call for a decision — the "
    "chair alone puts the question, and when he does you will "
    "be asked plainly.\n") == "\n" + ddp.fill(ddp.DYN_MOTION_ON_FLOOR, motion=_mo) + "\n")

# --- a word put to you: every verb
for _do in ("fetch", "go", "leave", "follow", "lift"):
    _op = {"who_name": "Ulf", "place_name": "the chapel"}
    old_w = (
        f"to fetch {_op.get('who_name')} and bring them here" if _do == "fetch" else
        f"to go to {_op.get('place_name')} and stay a while" if _do == "go" else
        f"to leave {_op.get('place_name')}, and keep away a while" if _do == "leave" else
        "to come along with them" if _do == "follow" else
        "that an order you were under is lifted — your hours are your own again")
    old = (
        f"\nA WORD PUT TO YOU — you have just been bidden {old_w}. "
        "Answer it in the 'order_response' key: take the charge, refuse "
        "it, or hold off and question it. Whether you obey is YOURS to "
        "decide, by who you are and what you owe them — but your speech "
        "and your answer must agree, and your feet will do what you "
        "answer here.\n")
    new_w = (
        ddp.fill(ddp.DYN_ORDER_FETCH, who=_op.get('who_name')) if _do == "fetch" else
        ddp.fill(ddp.DYN_ORDER_GO, place=_op.get('place_name')) if _do == "go" else
        ddp.fill(ddp.DYN_ORDER_LEAVE, place=_op.get('place_name')) if _do == "leave" else
        ddp.DYN_ORDER_FOLLOW if _do == "follow" else ddp.DYN_ORDER_LIFTED)
    check("order ask %s" % _do, old == "\n" + ddp.fill(ddp.DYN_ORDER_ASK, what=new_w) + "\n")

# --- conditions and wants headers
check("conditions header", "\nYOUR CURRENT PHYSICAL & BIOLOGICAL CONDITIONS:\n" + "\n".join(["a"]) + "\n"
      == "\n" + ddp.DYN_COND_HEADER + "\n" + "\n".join(["a"]) + "\n")
check("wants header", ("\nHOW YOUR WANTS STAND (met or not; a met "
                       "want needs no chasing):\n" + "\n".join(["a"]) + "\n")
      == "\n" + ddp.DYN_WANTS_HEADER + "\n" + "\n".join(["a"]) + "\n")

# --- YOUR OWN BODY, HELD: every nature, verb, role, lap turn and tail
_pn = "Edda"
_old_verbs = {"arm": "arm-in-arm with", "kiss": "kissing", "dance": "dancing with",
              "hug": "hugging", "embrace": "embracing", "hold_hands": "holding hands with",
              "lie_beside": "lying close beside", "lie_with": "coupling with",
              "lie_together": "coupling with", "be_intimate": "intimate with"}
_new_verbs = {"arm": ddp.DYN_HOLD_VERB_ARM, "kiss": ddp.DYN_HOLD_VERB_KISS, "dance": ddp.DYN_HOLD_VERB_DANCE,
              "hug": ddp.DYN_HOLD_VERB_HUG, "embrace": ddp.DYN_HOLD_VERB_EMBRACE,
              "hold_hands": ddp.DYN_HOLD_VERB_HOLD_HANDS, "lie_beside": ddp.DYN_HOLD_VERB_LIE_BESIDE,
              "lie_with": ddp.DYN_HOLD_VERB_COUPLING, "lie_together": ddp.DYN_HOLD_VERB_COUPLING,
              "be_intimate": ddp.DYN_HOLD_VERB_INTIMATE}
check("hold verbs", _old_verbs == _new_verbs and ddp.DYN_HOLD_VERB_DEFAULT == "close with")
for _verb in list(_old_verbs) + ["unknown"]:
    old = (f"YOUR OWN BODY, HELD — you are "
           f"{_old_verbs.get(_verb, 'close with')}"
           f" {_pn}.")
    new = ddp.fill(ddp.DYN_HOLD_OTHER, verb=_new_verbs.get(_verb, ddp.DYN_HOLD_VERB_DEFAULT), partners=_pn)
    check("hold head verb=%s" % _verb, old == new)
    old = f"POSE IN THE ROOM — Rolf is {_old_verbs.get(_verb, 'close with')} {_pn}."
    new = ddp.fill(ddp.DYN_POSE_IN_ROOM, who="Rolf", verb=_new_verbs.get(_verb, ddp.DYN_HOLD_VERB_DEFAULT),
                   partners=_pn)
    check("pose in the room verb=%s" % _verb, old == new)
check("hold head coupling", (f"YOUR OWN BODY, HELD — you and {_pn} are "
                             "having intercourse, here, in the posture you "
                             "hold.") == ddp.fill(ddp.DYN_HOLD_COUPLING, partners=_pn))
check("hold head intimate", (f"YOUR OWN BODY, HELD — you and {_pn} are "
                             "intimate: pleasuring one another in every way "
                             "short of intercourse - hands, mouths and the "
                             "rest; between two of one sex this is the act "
                             "itself - though not intercourse, the act that "
                             "may get a child.") == ddp.fill(ddp.DYN_HOLD_INTIMATE, partners=_pn))
check("hold embrace note", (" It is a lasting hold in each other's arms, "
                            "usually still clothed, as it is where "
                            "things begin: anything more intimate is its "
                            "own deed, offered and taken.") == " " + ddp.DYN_HOLD_EMBRACE_NOTE)
_old_roles = {
    "lap_host": "{p} sits on your lap",
    "on_lap": "you sit on {p}'s lap",
    "on_top": "you are above {p}",
    "beneath": "{p} is above you",
    "astride": "you sit astride {p}",
    "kneeling_forward": "you are bent forward on your knees, {p} "
                        "kneeling close behind you",
    "kneeling_behind": "you kneel close behind {p}, who is bent "
                       "forward",
    "kneeling_at_waist": "you kneel with your arms about {p}'s "
                         "waist",
    "held_at_waist": "{p} kneels with their arms about your waist",
    "kneeling_before": "you kneel before {p}",
    "seated": "{p} kneels before you where you sit",
    "standing": "{p} kneels before you where you stand",
    "held_from_behind": "{p} holds you from behind",
    "holding_from_behind": "you hold {p} from behind",
    "at_side": "you stand side by side with {p}, an arm about the "
               "waist",
    "spooned_front": "you lie curled before {p}, {p} close behind "
                     "you",
    "spooned_behind": "you lie curled close behind {p}",
}
_new_roles = {
    "lap_host": ddp.DYN_HOLD_ROLE_LAP_HOST, "on_lap": ddp.DYN_HOLD_ROLE_ON_LAP,
    "on_top": ddp.DYN_HOLD_ROLE_ON_TOP, "beneath": ddp.DYN_HOLD_ROLE_BENEATH,
    "astride": ddp.DYN_HOLD_ROLE_ASTRIDE, "kneeling_forward": ddp.DYN_HOLD_ROLE_KNEELING_FORWARD,
    "kneeling_behind": ddp.DYN_HOLD_ROLE_KNEELING_BEHIND, "kneeling_at_waist": ddp.DYN_HOLD_ROLE_KNEELING_AT_WAIST,
    "held_at_waist": ddp.DYN_HOLD_ROLE_HELD_AT_WAIST, "kneeling_before": ddp.DYN_HOLD_ROLE_KNEELING_BEFORE,
    "seated": ddp.DYN_HOLD_ROLE_SEATED, "standing": ddp.DYN_HOLD_ROLE_STANDING,
    "held_from_behind": ddp.DYN_HOLD_ROLE_HELD_FROM_BEHIND, "holding_from_behind": ddp.DYN_HOLD_ROLE_HOLDING_FROM_BEHIND,
    "at_side": ddp.DYN_HOLD_ROLE_AT_SIDE, "spooned_front": ddp.DYN_HOLD_ROLE_SPOONED_FRONT,
    "spooned_behind": ddp.DYN_HOLD_ROLE_SPOONED_BEHIND}
check("hold role texts (all 17, formatted)",
      {k: v.format(p=_pn) for k, v in _old_roles.items()}
      == {k: ddp.fill(v, p=_pn) for k, v in _new_roles.items()})
check("hold lap turns", {"lap_sideways": " across it", "lap_facing": ", facing them",
                         "lap_away": ", your back to them"}
      == {"lap_sideways": " " + ddp.DYN_HOLD_LAP_SIDEWAYS, "lap_facing": ddp.DYN_HOLD_LAP_FACING,
          "lap_away": ddp.DYN_HOLD_LAP_AWAY})
_dos = ["behind", "before"]
_sw_pb = {("s", "behind"): "you step behind them"}
_sctx = "s"
_old_dos = "; ".join(f"'{d}' ({_sw_pb[(_sctx, d)]})" if (_sctx, d) in _sw_pb else f"'{d}'" for d in _dos)
check("hold tails", (
    (" It holds until one of you breaks it: list a "
     "'let_go' act in the turn your words or your beat "
     "end it.",
     f" You walk together or not at all: a 'go' or "
     f"'lead' to a place asks {_pn} to walk there "
     "with you, and neither of you moves until they "
     "answer. To go anywhere without them, 'let_go' "
     "first.",
     " Held as you are, a 'shift' act moves you "
     "within the hold, its 'do' one of: " + _old_dos + ".",
     # 2026-11-15: the fixed "you keep together through them" was false for
     # a kneel in an embrace; the plain form claims nothing about the hold,
     # and hold_keep_line (checked below) tells each move as the server does.
     " Kneeling, sitting and lying down are deeds too; "
     "your beat shows a new position only in the turn "
     "its act is listed.",
     " Within this hold, an 'intercourse' offer is "
     "open to you: it asks for the act of sex "
     "itself, here and now, in the posture you "
     "already hold - it needs no bed and moves "
     "no one.",
     " How this coupling ends is yours to choose: "
     "when you let go, 'finish' = 'withdraw' draws "
     "back before the end; 'finish' = 'finish' goes "
     "to the end, as may get a child."))
    == (" " + ddp.DYN_HOLD_TAIL_BREAK,
        " " + ddp.fill(ddp.DYN_HOLD_TAIL_WALK, partners=_pn),
        " " + ddp.fill(ddp.DYN_HOLD_TAIL_SHIFT, dos=_old_dos),
        " " + ddp.hold_keep_line({}),
        " " + ddp.DYN_HOLD_TAIL_INTERCOURSE,
        " " + ddp.DYN_HOLD_TAIL_FINISH))
# THE MOVES TOLD AS THE SERVER DOES THEM (2026-11-15): an intimate standing
# embrace - kneel is hers alone, before him; sit and lie take both.
check("hold keep line (intimate standing embrace)",
      ddp.hold_keep_line({
          "kneel": {"effect": "solo", "variant": "kneel_before_standing", "by": "mover"},
          "sit": {"effect": "both", "variant": "lap_sideways", "by": "mover"},
          "lie": {"effect": "both", "variant": "lying", "by": "mover"}})
      == ("Kneeling, sitting and lying down are deeds too: 'kneel' takes you "
          "alone to your knees before them while they stay standing, and the "
          "hold is kept; 'sit' takes you both down together and the hold is "
          "kept; 'lie' takes you both down together and the hold is kept; your "
          "beat shows a new position only in the turn its act is listed."))
check("hold keep line (a dance: every move ends it)",
      "'kneel' ends the hold; 'sit' ends the hold; 'lie' ends the hold"
      in ddp.hold_keep_line({v: {"effect": "ends"} for v in ("kneel", "sit", "lie")}))
_pl_place = "you sit on Edda's lap"
check("hold placement sentence", f" {_pl_place[0].upper()}{_pl_place[1:]}." == " You sit on Edda's lap.")

# --- PLOT ASK NOTE (the snapshot cannot stage it): every role, ears and job
_pa_target, _pa_aim = "Lord Oswin", " (to unseat him)"
for _role, _job_key, _whisp, _ears_n in itertools.product(
        ("supporter", "joiner"), ("food", "key", "lockpick", "blade", "voice", "payer", "other"),
        (True, False), (["Ann", "Bo"], [])):
    if _role == "supporter" and _job_key != "food":
        continue
    _pa_ears_o = ("He drew you close and spoke low; no one else heard." if _whisp else
                  ("Others are within earshot: " + ", ".join(_ears_n) + "." if _ears_n else ""))
    if _role == "supporter":
        _first_o = (f"The lord has just asked you to back his plot against "
                    f"{_pa_target}{_pa_aim} quietly - your name to it, "
                    "not your hand.")
    else:
        _jobs_o = {"food": f"a hand near {_pa_target}'s food and cup", "key": "a way through a door",
                   "lockpick": "a way through a door", "blade": "a blade",
                   "voice": "your voice at the council", "payer": "your dues withheld"}
        _first_o = (f"The lord has just asked you to join his plot against "
                    f"{_pa_target}{_pa_aim} - your part in it would be "
                    f"{_jobs_o.get(_job_key, 'a willing hand')}.")
    old = (f"\n{_first_o} " + (_pa_ears_o + " " if _pa_ears_o else "")
           + "This is yours to decide, as your own nature, loyalties, "
           "fears, ambition and faith weigh it, toward him and toward "
           f"{_pa_target}; that he is your lord does not make you his "
           "in this. Answer it with reply_to_offer: 'accept' to join "
           "him in secret, 'decline' to refuse and keep silent, "
           "'report' to refuse and resolve to warn "
           f"{_pa_target} or those who would act on it. Say your "
           "answer in your own words.\n")
    _pa_ears_n = (ddp.DYN_PLOT_EARS_WHISPERED if _whisp else
                  (ddp.fill(ddp.DYN_PLOT_EARS_NEAR, names=", ".join(_ears_n)) if _ears_n else ""))
    if _role == "supporter":
        _first_n = ddp.fill(ddp.DYN_PLOT_FIRST_SUPPORTER, target=_pa_target, aim=_pa_aim)
    else:
        _jobs_n = {"food": ddp.fill(ddp.DYN_PLOT_JOB_FOOD, target=_pa_target), "key": ddp.DYN_PLOT_JOB_DOOR,
                   "lockpick": ddp.DYN_PLOT_JOB_DOOR, "blade": ddp.DYN_PLOT_JOB_BLADE,
                   "voice": ddp.DYN_PLOT_JOB_VOICE, "payer": ddp.DYN_PLOT_JOB_PAYER}
        _first_n = ddp.fill(ddp.DYN_PLOT_FIRST_JOIN, target=_pa_target, aim=_pa_aim,
                            job=_jobs_n.get(_job_key, ddp.DYN_PLOT_JOB_DEFAULT))
    new = (f"\n{_first_n} " + (_pa_ears_n + " " if _pa_ears_n else "")
           + ddp.fill(ddp.DYN_PLOT_ASK_REST, target=_pa_target) + "\n")
    check("plot ask note role=%s job=%s whisper=%s ears=%d" % (_role, _job_key, _whisp, len(_ears_n)), old == new)

# --- SOMEONE REACHES FOR YOU: the verb lines and every block
_old_acts = {"hug": "opens their arms for a brief, friendly hug",
             "embrace": "draws close, asking to hold you in a lasting "
                        "embrace - a hold in each other's arms, usually "
                        "still clothed; nothing more unless more is asked",
             "kiss": "leans in to kiss you",
             "dance": "holds out a hand, asking you to dance",
             "arm": "offers you their arm, to walk arm-in-arm",
             "hold_hands": "holds out a hand for yours",
             "lie_beside": "asks to lie close beside you",
             "lie_with": "asks to couple with you - the act of sex "
                         "itself, here and now, in the posture you "
                         "already hold; it needs no bed, and it may "
                         "get a child",
             "lie_together": "asks to couple with you - the act of sex "
                             "itself, here and now, in the posture you "
                             "already hold; it needs no bed, and it may "
                             "get a child",
             "be_intimate": "draws you toward intimacy - pleasuring "
                            "one another in every way short of "
                            "intercourse"}
_new_acts = {"hug": ddp.DYN_REACH_ACT_HUG, "embrace": ddp.DYN_REACH_ACT_EMBRACE, "kiss": ddp.DYN_REACH_ACT_KISS,
             "dance": ddp.DYN_REACH_ACT_DANCE, "arm": ddp.DYN_REACH_ACT_ARM,
             "hold_hands": ddp.DYN_REACH_ACT_HOLD_HANDS, "lie_beside": ddp.DYN_REACH_ACT_LIE_BESIDE,
             "lie_with": ddp.DYN_REACH_ACT_COUPLE, "lie_together": ddp.DYN_REACH_ACT_COUPLE,
             "be_intimate": ddp.DYN_REACH_ACT_INTIMATE}
check("reach acts (all ten verbs)", _old_acts == _new_acts)
check("reach act default", "reaches for you" == ddp.DYN_REACH_ACT_DEFAULT)
for _pl_n in ("the solar", None):
    check("reach act walk place=%s" % _pl_n,
          ("asks you to walk with them, still holding, to " + (_pl_n or "another room"))
          == ddp.fill(ddp.DYN_REACH_ACT_WALK, place=(_pl_n or ddp.DYN_REACH_WALK_PLACE_DEFAULT)))
check("reach act gift", (f"holds out {'3d in coin'} to you", f"holds out {'something'} to you",
                         f"holds out {'a ring'} to you")
      == (ddp.fill(ddp.DYN_REACH_ACT_GIFT, what=ddp.fill(ddp.DYN_REACH_GIFT_COIN, amount="3d")),
          ddp.fill(ddp.DYN_REACH_ACT_GIFT, what=ddp.DYN_REACH_GIFT_SOMETHING),
          ddp.fill(ddp.DYN_REACH_ACT_GIFT, what="a ring")))
_stk = "2s"
check("reach act arm-wrestle", (
    f"offers to arm-wrestle you, here and now, for a stake of {_stk} from each of you - the winner takes it",
    "offers to arm-wrestle you, here and now, for pride alone, with no coin on it")
      == (ddp.fill(ddp.DYN_REACH_ACT_ARM_WRESTLE_STAKE, stake=_stk), ddp.DYN_REACH_ACT_ARM_WRESTLE_PRIDE))
_lead = "Rolf leans in to kiss you"
check("reach block", (
    f"\nSOMEONE REACHES FOR YOU — {_lead}, here and now, before everyone present. Your answer is "
    "the 'reply_to_offer' key: 'accept' and the two of you truly hold "
    "it, 'decline' and it is refused before everyone. That answer IS "
    "the deed: list no touch or other act for it. Your speech and "
    "your beat must agree with your answer. Answer as this person "
    "truly would, in your own voice.\n") == "\n" + ddp.fill(ddp.DYN_REACH_BLOCK, lead=_lead) + "\n")
check("reach gift block", (
    f"\nSOMEONE OFFERS YOU A GIFT — {_lead}, here and now, "
    "before everyone present. Nothing has changed hands yet. "
    "Your answer is the 'reply_to_offer' key: 'accept' and you "
    "take it, 'decline' and it stays with them. That answer IS "
    "the deed: list no 'give' or other act for it. Your speech "
    "and your beat must agree with your answer. Answer as this "
    "person truly would, in your own voice.\n") == "\n" + ddp.fill(ddp.DYN_REACH_GIFT_BLOCK, lead=_lead) + "\n")
check("reach walk block", (
    f"\nSOMEONE WOULD WALK ON WITH YOU — {_lead}. Neither of "
    "you has moved. Your answer is the 'reply_to_offer' key: "
    "'accept' and the two of you walk there together, still "
    "holding; 'decline' and neither of you goes anywhere - you "
    "stay as you are, still holding. That answer IS the deed: "
    "list no 'go', 'lead' or 'follow' act for it. Your speech and "
    "your beat must agree with your answer. Answer as this person "
    "truly would, in your own voice.\n") == "\n" + ddp.fill(ddp.DYN_REACH_WALK_BLOCK, lead=_lead) + "\n")
for _amt, _cover in ((5, True), (5, False), (0, True)):
    _r_purse, _r_stake = "1s", "5d"
    old = (
        "\nSOMEONE CHALLENGES YOU TO ARM-WRESTLE — " + _lead
        + ". Nothing has been wagered or won yet. "
        + ((f"You hold {_r_purse} yourself; to accept is to risk {_r_stake} of it. "
            if _cover else
            f"You hold only {_r_purse}: you cannot cover the stake, so your answer must be 'decline'. ")
           if _amt > 0 else "")
        + "Your answer is the 'reply_to_offer' key: 'accept' and the two of you set your elbows and wrestle at once - who wins is not yours to say, the bout decides it; 'decline' and there is no bout. That answer IS the deed: list no act for it. Your speech and your beat must agree with your answer, and must not claim how the bout ends. Answer as this person truly would, in your own voice.\n")
    new = ("\n" + ddp.fill(
        ddp.DYN_REACH_ARM_WRESTLE_BLOCK, lead=_lead,
        risk=((ddp.fill(ddp.DYN_REACH_AW_COVERED, purse=_r_purse, stake=_r_stake) + " " if _cover else
               ddp.fill(ddp.DYN_REACH_AW_SHORT, purse=_r_purse) + " ")
              if _amt > 0 else "")) + "\n")
    check("reach arm-wrestle block amt=%s cover=%s" % (_amt, _cover), old == new)

# --- the talk after a fight: every outcome sentence (the pronouns of both sexes)
for _fem in (True, False):
    _He, _he, _him, _His = (("She", "she", "her", "Her") if _fem else ("He", "he", "him", "His"))
    _pn_blk = dict(He=_He, he=_he, him=_him, His=_His)
    check("fight sentences fem=%s" % _fem, (
        "WHAT JUST HAPPENED, MOMENTS AGO: you and Rolf came to blows " "with steel.",
        "WHAT JUST HAPPENED, MOMENTS AGO: you and Rolf came to blows " "with fists.",
        "You began it.", f"{_He} began it.", f"{_He} goaded you past your temper.",
        f"You yielded to {_him} and {_he} spared you.", f"{_He} yielded to you and you spared {_him}.",
        f"{_He} yielded to you.", f"You yielded to {_him}.", "You won.", f"{_He} won.",
        "Neither of you yielded; it was broken off.", "Your hurt: a cut.", f"{_His} hurt: a bruise.",
        "This talk follows straight on from the fight: you are "
        "still catching your breath, and nothing that happened "
        "in it is forgotten.")
          == (ddp.fill(ddp.DYN_FIGHT_STEEL, them="Rolf"), ddp.fill(ddp.DYN_FIGHT_FISTS, them="Rolf"),
              ddp.DYN_FIGHT_YOU_BEGAN, ddp.fill(ddp.DYN_FIGHT_HE_BEGAN, **_pn_blk),
              ddp.fill(ddp.DYN_FIGHT_GOADED, **_pn_blk), ddp.fill(ddp.DYN_FIGHT_YOU_YIELDED_SPARED, **_pn_blk),
              ddp.fill(ddp.DYN_FIGHT_HE_YIELDED_SPARED, **_pn_blk), ddp.fill(ddp.DYN_FIGHT_HE_YIELDED, **_pn_blk),
              ddp.fill(ddp.DYN_FIGHT_YOU_YIELDED, **_pn_blk), ddp.DYN_FIGHT_YOU_WON,
              ddp.fill(ddp.DYN_FIGHT_HE_WON, **_pn_blk), ddp.DYN_FIGHT_BROKEN_OFF,
              ddp.fill(ddp.DYN_FIGHT_YOUR_HURT, hurt="a cut"),
              ddp.fill(ddp.DYN_FIGHT_HIS_HURT, His=_His, hurt="a bruise"), ddp.DYN_FIGHT_CLOSE))

# --- a marriage being ended / ending, every manner
for _how_k in ("divorce", "repudiation", "annulment", "other"):
    _how_o = {"divorce": " by divorce", "repudiation": " by repudiation",
              "annulment": " by annulment"}.get(_how_k, "")
    _how_n = {"divorce": " " + ddp.DYN_MARRIAGE_HOW_DIVORCE, "repudiation": " " + ddp.DYN_MARRIAGE_HOW_REPUDIATION,
              "annulment": " " + ddp.DYN_MARRIAGE_HOW_ANNULMENT}.get(_how_k, "")
    _sp, _wn = "Edda", "tomorrow at noon"
    old = (f"\nYOUR MARRIAGE IS BEING ENDED — {_sp} has just told you, here and now, before everyone present, that the marriage between you is ended{_how_o}. It is decided: it is not yours to accept or refuse, and nothing you say undoes it now. It is not yet final: it stands once the herald has cried it, {_wn}. Answer as this person truly would — what it means to you, what it costs you, what you feel toward {_sp} now — in your own voice. Your speech and your beat must agree.\n")
    check("marriage ended how=%s" % _how_k, old == "\n" + ddp.fill(ddp.DYN_MARRIAGE_ENDED, spouse=_sp, how=_how_n, when=_wn) + "\n")
    old = (f"\nYOUR MARRIAGE IS ENDING — {_sp} has declared the marriage between you ended{_how_o}; it stands once the herald has cried it, {_wn}. You know it, and it colours everything between you now.\n")
    check("marriage ending how=%s" % _how_k, old == "\n" + ddp.fill(ddp.DYN_MARRIAGE_ENDING, spouse=_sp, how=_how_n, when=_wn) + "\n")

# --- the conversation so far, the tail of the message, the decision prompt, the ladder's notes
_hs = "Edda: Good day {name}.\nRolf: And to you.\n"
check("conversation so far (history with a brace)",
      f"THE CONVERSATION SO FAR (oldest first, newest line last):\n{_hs}\n"
      == ddp.fill(ddp.DYN_CONV_SO_FAR, history=_hs) + "\n")
check("conversation not begun", "This exchange has not begun yet — open it in character.\n"
      == ddp.DYN_CONV_NOT_BEGUN + "\n")
_an = "He knocked over the cup."
check("what the lord has just done", ("\nWHAT THE LORD HAS JUST DONE (this turn, with or without words - "
                                      f"your answer meets it):\n{_an}") == "\n" + ddp.fill(ddp.DYN_LORD_JUST_DID, act=_an))
check("the voice is yours", "\nTHE VOICE IS YOURS: the manner of the lines above — their rhythm, their tics, their pitch, the way their speaker moves — belongs to whoever spoke them, not to you. Answer WHAT was said in the voice HOW YOU SPEAK describes, and let your own body move your own way."
      == "\n" + ddp.DYN_VOICE_IS_YOURS)
check("how they would be addressed", "\nHOW THEY WOULD BE ADDRESSED — call me Ma'am" == "\n" + ddp.fill(ddp.DYN_ADDRESSED, wish="call me Ma'am"))
check("closing line", f"\nThen, in character and obeying every rule above, give ONLY your next turn — {'Edda'}'s own, and no one else's — as the JSON object specified — start at '{{'."
      == "\n" + ddp.fill(ddp.DYN_CLOSING, name="Edda"))
_da = "Will you ride out with him?"
check("decision ask", (
    "\nA DECISION IS ASKED OF YOU — NOT A PARLEY TURN. Write no "
    "dialogue for the scene. " + str(_da)
    + (" Weigh it as yourself: your schedule this hour, your regard for "
       "the one asking, your fears and your aims — you never agree "
       "merely to please. Reply ONLY with this JSON, starting at "
       "'{': {\"reasoning\": \"<one private sentence>\", "
       "\"accept\": true or false, \"note\": \"<one short line in "
       "your own voice — what you SAY, especially if you refuse, "
       "e.g. 'I need to be elsewhere right now.'>\"}"))
      == "\n" + ddp.fill(ddp.DYN_DECISION_ASK, ask=str(_da)) + (" " + ddp.DYN_DECISION_WEIGH))
check("prompt-size ladder notes", ("\n[Older memories set aside.]\n\n", "[Earlier in this conversation is set aside.]\n")
      == ("\n" + ddp.DYN_SHED_MEMORIES + "\n\n", ddp.DYN_SHED_HISTORY + "\n"))

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)
