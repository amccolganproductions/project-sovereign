"""FADE TO BLACK (Epic B4, user 2026-09-27).

When the player's setting is "Fade to black" (the default) and an intimacy
offer is ACCEPTED, the scene does not play out turn by turn: an hour passes,
and both parties are given a slightly-closed-door account of it — the player
reads it in the transcript, the partner keeps it as a memory.

This module holds the PROMPT (the orchestrator's) and the one call that asks
the model for the passage. The wiring — the setting, the clock, the memory,
the transcript beat, the Withdraw/Finish banner — lives with the callers.
"""
import json

from llm_util import extract_json_block

# PROMPT TEXT — orchestrator owns wording. No example lines (the model parrots
# them): every instruction describes, none demonstrates.
# The man's withdraw/finish is decided before the narrator is asked (his own
# act, or fade_flow.finish_rule) and arrives as a FACT (FADE_FINISH_FACT);
# the narrator never decides or returns it (marriage-under-strain P2).
# 2026-11-15 (user: "always about light streaming through", "too poetic",
# "saying how they both had a great time"; a quick favour, asked for plainly,
# came back as a lyrical, mutually blissful hour). The old text asked for
# mood, breath, the room and "the passing of the hour", sensual, and a closing
# line of how they FEEL - so every hour was lyrical and ended content. Now the
# talk sets the register, the clock's hour is not the act's length, the prose
# is plain, and the closing line says how it really ended.
FADE_SYS = (
    "You are the narrator of a grounded, historically honest life in a "
    "medieval realm. Two people have drawn together in private, and the story "
    "now turns its eye away while the clock moves on an hour. Write the "
    "passage the reader is given when the scene fades.\n\n"
    "THE DOOR IS NEARLY CLOSED. Be frank that this happened, but never "
    "explicit: no anatomy, no graphic act, no crude word. What the reader is "
    "spared, they can imagine.\n\n"
    "THE REGISTER IS THEIRS, NOT ROMANCE'S. Most such hours are not great "
    "passions. Tell this one as it truly was for these two: a favour asked "
    "and given plainly is told plainly and briefly, as the practical, "
    "unromantic thing it was; an awkward one stays awkward; a hurried one is "
    "hurried; a cold or dutiful one is cold or dutiful; tenderness and "
    "passion appear only where the two of them brought them. Never make the "
    "hour warmer, longer, more mutual or more meaningful than they did.\n\n"
    "THE HOUR IS THE CLOCK'S, NOT THE ACT'S. An hour passes in the world; "
    "that does not mean the act filled it. A brisk act is over quickly, and "
    "the rest of the hour passes where they are, in talk, in silence or in "
    "rest; neither leaves the room.\n\n"
    "PLAIN PROSE. Concrete and specific, in short sentences, as a sober "
    "chronicler would set it down: what they did, what was said or left "
    "unsaid, how they parted or stayed. No lyrical flourish, no metaphor, no "
    "opening on the light, the air, the weather or the time of day; the room "
    "appears only where it plays a part.\n\n"
    "BE TRUE TO THESE TWO. Their natures, their bond, and the manner of this "
    "hour (told below: whether they are lying together as lovers, or only "
    "intimate short of that) shape every line. A shy soul is not bold; a "
    "tender pairing is not rough; a guilty one carries its guilt. Name them "
    "as the reader knows them.\n\n"
    "Write two to four sentences in the past tense, third person (fewer when "
    "the hour was brief and plain), then one short line of how it ended "
    "between them: each where WHERE THEY ARE AS THE HOUR ENDS (below) puts "
    "them, and how each took it, as the talk shows them. Contentment only where it was "
    "there; never assume both were pleased.\n\n"
    "WHEN YOU ARE TOLD HOW THE HOUR ENDED FOR THE MAN (below), the passage "
    "agrees with it without stating it plainly. That was his choice, already "
    "made; you only tell the hour.\n\n"
    "WHEN THE TALK BEFORE THE HOUR IS GIVEN (below), it is what these two "
    "said to each other, and the hour belongs to them, not to any couple. "
    "Carry it into the passage: the tone they took with each other, the "
    "wants they spoke aloud, any wish, dare or promise, who led and who "
    "followed. A blunt, impatient pairing has a blunt, impatient hour; a "
    "teasing one keeps its teasing; a tender one its tenderness. Never quote "
    "its lines. If the talk shows they had already begun, take the hour up "
    "where they were, never from a first touch.\n\n"
    "WHEN YOU ARE TOLD THAT ONE OF THEM WOULD NOT HAVE INTERCOURSE (below), "
    "the hour was still a good one, shared gladly. They pleased each other "
    "in other ways instead, and both were satisfied. Tell it warmly, with no "
    "hint of refusal, hurt or disappointment, and write nothing that "
    "suggests they had intercourse. The closing line says, in a few plain "
    "words, what they shared and that both were content.\n\n"
    "Return STRICT JSON only:\n"
    "{\"passage\": \"<the two to four sentences>\", \"after\": \"<one line: "
    "how it ended between them>\"}"
)


# The fact line that TELLS the narrator how the hour ended for the man
# (marriage-under-strain P2; Opus's text). {man}: his name as the reader knows
# him; {finish}: 'withdraw' | 'finish'.
FADE_FINISH_FACT = (
    "HOW THE HOUR ENDED FOR {man}: {finish} ('withdraw': he drew back before "
    "the end; 'finish': he did not).")

# The fact line when the lord asked for intercourse from the fade banner and
# the partner, in her own turn, would not (user 11-08: the hour is still a
# good one; never "she rejected you"). {decliner}, {asker}: names as the
# reader knows them.
FADE_DECLINED_FACT = (
    "{decliner} WOULD NOT HAVE INTERCOURSE THIS HOUR: {asker} asked, and "
    "{decliner} steered them gladly to other pleasures instead.")

# How much of the talk the narrator is given: the last lines of the shared
# transcript (user 11-08: "the previous 10 exchanges"), each capped.
FADE_TALK_LINES = 20
FADE_TALK_LINE_CAP = 300


def fade_talk_block(lines):
    """THE TALK BEFORE THE HOUR for fade_user_prompt. `lines`: [(speaker,
    text)] oldest first, speakers already named as the reader knows them.
    Keeps the last FADE_TALK_LINES; stage directions keep their asterisks
    off. "" when there is nothing."""
    out = []
    for speaker, text in list(lines or [])[-FADE_TALK_LINES:]:
        t = " ".join(str(text or "").replace("*", "").split())
        if not t:
            continue
        if len(t) > FADE_TALK_LINE_CAP:
            t = t[:FADE_TALK_LINE_CAP].rsplit(" ", 1)[0] + "…"
        who = str(speaker or "").strip()
        out.append(f"{who}: {t}" if who and who != "Narrator" else f"({t})")
    if not out:
        return ""
    return "THE TALK BEFORE THE HOUR (oldest first):\n" + "\n".join(out)


def fade_is_bed(name):
    """True when a room fixture's name is something two could lie on - the
    game's own furniture law (posture.furniture_kind 'rest'), so a wainscot
    is no cot (Carbon review 11-15)."""
    try:
        from db import posture as _posture
        return _posture.furniture_kind(str(name or "")) == "rest"
    except Exception:
        return "bed" in str(name or "").lower()


def fade_user_prompt(a, b, *, nature, room_name, hour_phrase, bond_line="",
                     a_sheet="", b_sheet="", finish_man=None,
                     finish_decided=None, declined_by=None, talk=None,
                     furnishings=None, where_after=None):
    """The volatile half. `a` / `b`: {"name", "gender"} as the READER knows
    them (fog-of-war labels already applied by the caller). `nature`:
    'intimate' | 'coupling'. `finish_man` / `finish_decided`: the man's name
    and HOW his hour ended ('withdraw' | 'finish') - already decided (by him,
    or by fade_flow.finish_rule) and told to the narrator as a fact; None
    when there is nothing to tell. `declined_by`: the name of the one who
    would not have intercourse when the other asked (the fade banner's Lie
    together, answered in her own turn), or None. `talk`: [(speaker, text)]
    the transcript before the hour (fade_talk_block), or None.
    `furnishings`: the room's fixtures as names (its AssetPoints), or None
    when unknown - told as a fact so the narrator never invents a bed in a
    parlour (bug 11-15: "she led me away from the bed", no bed in the room)."""
    manner = ("They lie together as lovers."
              if nature == "coupling" else
              "They are intimate, touching and pleasuring one another, "
              "though they do not lie together as lovers.")
    lines = [
        f"THE TWO: {a.get('name')} and {b.get('name')}.",
        f"WHERE AND WHEN: {room_name}, {hour_phrase}.",
        f"THE MANNER OF THIS HOUR: {manner}",
    ]
    if furnishings is not None:
        held = ", ".join(furnishings) if furnishings else "nothing to speak of"
        no_bed = ("" if any(fade_is_bed(f) for f in furnishings)
                  else " There is no bed in this room.")
        lines.append(f"WHAT THE ROOM HOLDS: {held}.{no_bed}")
    if where_after:
        lines.append(f"WHERE THEY ARE AS THE HOUR ENDS: {where_after}")
    if bond_line:
        lines.append(f"WHAT THEY ARE TO EACH OTHER: {bond_line}")
    if a_sheet:
        lines.append(f"{a.get('name')}, IN BRIEF: {a_sheet}")
    if b_sheet:
        lines.append(f"{b.get('name')}, IN BRIEF: {b_sheet}")
    if (finish_man and finish_decided in ("withdraw", "finish")
            and FADE_FINISH_FACT):
        lines.append(FADE_FINISH_FACT.format(man=finish_man,
                                             finish=finish_decided))
    if declined_by and nature != "coupling":
        asker = (b.get("name") if declined_by == a.get("name")
                 else a.get("name"))
        lines.append(FADE_DECLINED_FACT.format(decliner=declined_by,
                                               asker=asker))
    block = fade_talk_block(talk)
    if block:
        lines.append(block)
    return "\n".join(lines)


# PROMPT TEXT — orchestrator owns wording (narration: the transcript beat
# that stands in place of the plain refusal when the lord's Lie together from
# the fade banner is declined in her turn; user 11-08: a warm line, "it's
# still a nice thing they shared", never "she rejected you"). The fade's own
# passage and closing line, told of it, say what they shared instead.
def fade_declined_beat(asker, decliner):
    return (f"*{decliner} keeps the hour short of intercourse, and draws "
            f"{asker} into it all the same.*")


def ask_fade(client, user_prompt, *, id_slot=None, timeout=45.0):
    """One call for the passage. Returns {"passage", "after"} or
    None on any failure — the caller then fades with a plain line instead of
    inventing prose."""
    if client is None:
        return None
    try:
        extra = {"thinking_budget_tokens": 0}
        if id_slot is not None:
            extra["id_slot"] = id_slot
        r = client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": FADE_SYS},
                      {"role": "user", "content": user_prompt}],
            response_format={"type": "json_object"},
            temperature=0.8, max_tokens=500, timeout=timeout,
            extra_body=extra)
        raw = r.choices[0].message.content or ""
        data = json.loads(extract_json_block(raw) or raw)
        passage = str(data.get("passage") or "").strip()
        if not passage:
            return None
        return {"passage": passage,
                "after": str(data.get("after") or "").strip()}
    except Exception as exc:
        print(f"[fade] passage skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# The fade's other lines (Epic B4 wiring, db/fade_flow). Each is a small
# function so the wording has one home and the orchestrator can revise it.
# ---------------------------------------------------------------------------

# PROMPT TEXT — orchestrator owns wording.
def fade_bond_line(bond, a_name, b_name, a_wed_elsewhere=False,
                   b_wed_elsewhere=False):
    """WHAT THEY ARE TO EACH OTHER for fade_user_prompt. `bond`: 'married' |
    'concubine' | 'lovers' | None. The wed-elsewhere flags let a guilty
    pairing carry its guilt. "" when there is nothing to say."""
    parts = []
    if bond == "married":
        parts.append("They are married to each other.")
    elif bond == "concubine":
        parts.append("They are lawfully bound: one keeps the other as a "
                     "concubine.")
    elif bond == "lovers":
        parts.append("They are lovers.")
    # Wed to each other AND to another is a second marriage, not a betrayal
    # (the 09-28 smoke: a count with two living wives read as an adulterer
    # in the arms of his own wife) — "also" keeps the two apart.
    other = ("is also married to another." if bond == "married"
             else "is married to another.")
    if a_wed_elsewhere:
        parts.append(f"{a_name} {other}")
    if b_wed_elsewhere:
        parts.append(f"{b_name} {other}")
    return " ".join(parts)


# PROMPT TEXT — orchestrator owns wording.
def fade_plain(a_name, b_name, nature):
    """The fade with no model to write it (ask_fade returned None): a plain
    passage and `after` line, never invented prose. Read by the player, kept
    as the partner's memory, and (the `after` half) put in the transcript."""
    if nature == "coupling":
        return {"passage": f"The door stayed shut, and the hour belonged to "
                           f"{a_name} and {b_name} alone.",
                "after": "Afterwards they lay quiet together."}
    return {"passage": f"The door stayed shut, and for an hour {a_name} and "
                       f"{b_name} had no one's company but each other's.",
            "after": "Afterwards they were still close, and quiet."}


# PROMPT TEXT — orchestrator owns wording.
def fade_history_beat(after):
    """The stage direction the shared transcript keeps: an hour passed, and
    how it left them — so the next turn picks up from there."""
    after = str(after or "").replace('"', "'").replace("*", "").strip()
    if after:
        return f"*An hour passes. {after}*"
    return "*An hour passes, the two of them alone.*"


# PROMPT TEXT — orchestrator owns wording (UI copy: the fade banner).
def fade_banner_copy(partner_name):
    """The folio's fade banner, when the lord is the man of the coupling and
    the ending is his to choose before the scene fades."""
    return {"text": f"The hour with {partner_name} draws on. How does it "
                    f"end?",
            "withdraw": "Withdraw",
            "withdraw_hint": "draw back before the end",
            "finish": "Finish",
            "finish_hint": "stay to the end"}
