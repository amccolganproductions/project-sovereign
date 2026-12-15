"""
moot_prompts.py — the words the lord's moot puts to its speakers
(Crimes & Punishment C5a).

Every line a soul SPEAKS at the moot is the model's own (the user's rule: no
canned voice). What lives here is the DIRECTIVE each speaker is given for
its one turn — who they are at this court and what is asked of them — and
the server-known truths the model must not be left to guess (did the
accused do it? did the witness see it?).

Prompt law: no example lines, no phrasing a speaker could lift. These ride
the turn's VOLATILE seam (parley_turn.resolve_turn_steps scene_note), never
the cached system prompt — a per-turn role there would bust the cache and be
dropped the moment another soul won the floor (OPEN_ITEMS, the felt/witness
directives).
"""

COURT_ROLE = {
    "chair": (
        "You keep order at {court} in {hall}. Call the next matter "
        "before the court now: the {crime_word}, {accuser} against "
        "{accused}. The charge as the court has it: {charge} Name it "
        "plainly, adding nothing to it, and bid the accuser speak. You do "
        "not judge it."),
    "accuser": (
        "You stand before {court} as the accuser in the matter of "
        "the {crime_word} against {accused}. The charge as the court has "
        "it: {charge} Say what was done and how you know it, in your own "
        "words and nature. You may be angry, afraid of {accused}, or unsure; "
        "you may not claim what you did not see or hear, nor tell more of "
        "what was taken, or where or when, than the charge and your own "
        "knowledge hold."),
    "accused": (
        "You stand accused before {court} of the {crime_word}, by "
        "{accuser}. The charge laid against you: {charge} Answer it in your "
        "own words and nature: deny it, own it, plead, or lay the blame "
        "elsewhere. {truth_note}"),
    "witness": (
        "You are called as a witness at {court} in the matter of the "
        "{crime_word} against {accused}. The charge as the court has it: "
        "{charge} Say only what you yourself know of it{saw_note}, in your "
        "own words and nature."),
    # CASES C5i: the lord's appointed Justice presides and the lord watches (onlooker). His hearing turn
    # keeps the court and questions; the doom is given him (JUDGE_DOOM_DIRECTIVE), never chosen here.
    "judge": (
        "You sit in judgement at {court} in {hall}, in your lord's name, in the "
        "matter of the {crime_word}, {accuser} against {accused}. The charge as "
        "the court has it: {charge} Keep the court and put what questions you "
        "would to those before you, in your own words and nature. You do not "
        "give your doom yet."),
    "church_judge": (
        "You preside over the church court in {hall} as {title}, hearing the {matter_phrase} "
        "involving {accused} brought by {accuser}. Record: {charge} Weigh testimony, penitence, "
        "and intercession before choosing among {choices} in your own voice.{intercession_note}"),
    "church_intercessor": (
        "You stand before the church court in {hall} for your kin {accused} on the {matter_phrase}. "
        "Record: {charge} Plead for leniency, offer surety, or attest to their character in your own voice."),
}

TRUTH_NOTE = {
    True: "The truth, which only you know here: you did it.",
    False: "The truth, which only you know here: you did not do it.",
}

SAW_NOTE = {
    True: " — you saw it with your own eyes",
    False: (" — you did not see it yourself; say what you know, or that you "
            "know nothing"),
}

# CASES C5i: a witness who agreed (bought, frightened or persuaded) to swear to what he did not see. He
# knows the truth; whether he holds to his word before the whole court is his own to choose.
SAW_NOTE_SWORN = (" — you did not see it yourself, but you have agreed to swear before "
                  "the court that you did; whether you hold to that here, before them "
                  "all, is yours to choose")

DOOM_DIRECTIVE = (
    "The court has spoken its doom on you: {doom_words}. "
    "React in your own nature; you cannot stop it.")

# CASES C5i: the presiding Justice gives the doom the court has reached (the dice weighed the matter).
JUDGE_DOOM_DIRECTIVE = (
    "Give the court's doom on {accused} now: {doom_words}. Speak it in your "
    "own words and nature, with such reasons as the hearing gave you.")

DOOM_WORDS = {
    "bot": "bot to the one you wronged",
    "wite": "a wite to the lord for the broken peace",
    "gaol": "{days} nights in the cells",
    "wergild": "the blood-price, paid to the kin of the dead",
    "hang": "the rope, at dawn on the green",
    "acquit": "acquitted of the charge, and free to go",
    "pardon": "pardoned of it",
    "send_to_shire": "bound over to stand before the shire",
    # the shire's own (C7): the doomsmen's fine, and the wolf's head
    "fine": "a fine: bot to the wronged and wite for the broken peace",
    "outlawed": "the wolf's head — outlawed, and any hand may take you",
    # C9 — punishments that mark (commoners only; nobles are fined, gaoled,
    # banished or beheaded)
    "stocks": "a day in the stocks on the green, where all may see you",
    "flog": "a flogging, before the moot",
    "brand": "the brand of a thief, burned where all will see it",
    "banish": "banishment from the county, never to return",
    "penance": "penance before the holy men of your faith",
    "public_penance": "public penance, before all the faithful",
    "excommunicate": "cast out of the faith",
    "heresy_recant": "public recantation of error before the faithful",
    "heresy_fine": "a fine laid for error against the faith",
    "heresy_gaol": "confinement until error is abjured",
    "heresy_exile": "exile from the county for obstinate error",
    "heresy_excommunicate": "excommunication for obstinate heresy",
    "heresy_execution": "condemnation to the secular arm for heresy",
    # (the market crimes - forestalling, false measure, smuggling - are doomed
    # with the theft dooms above: justice_engine.dooms_for; no words of their own)
}

# Fixed NARRATION (third person; no one speaks it): the lesser matters the
# chair dooms in one beat before the heard cases are called.
READ_OUT_NARRATION = (
    "*{chair} reads out the lesser matters before the court and their "
    "dooms: {dooms}.*")
HEARD_IN_ABSENCE_NARRATION = (
    "*{accused} is not before the court; the matter is heard in their "
    "absence.*")
ABSENT_SPEAKER_NARRATION = "*{name} is called, but does not answer.*"
WAITING_NARRATION = "*The court waits; {name} is not yet come to the hall.*"
# CASES C5i: the lord attends a moot his Justice presides over
JUSTICE_PRESIDES_NARRATION = "*{judge} takes the judge's seat; the lord watches from the hall.*"


def role_directive(role, *, hall, crime_word, accuser, accused,
                   did_it=None, saw_it=None, charge="", court="the lord's moot",
                   sworn_false=False, title="the presiding prelate",
                   choices="acquittal, penance, public penance, or excommunication",
                   intercession_note="", matter_phrase=""):
    """The one directive for a court speaker's turn. `charge` is the deed as
    the court has it (deeds.render_charge): who, what, from whom, where,
    when — so no speaker invents the particulars."""
    text = COURT_ROLE[role].format(
        charge=(charge or "the matter as the accuser will tell it.").strip(),
        court=court or "the lord's moot",
        hall=hall or "the great hall", crime_word=crime_word or "matter",
        accuser=accuser or "the accuser", accused=accused or "the accused",
        truth_note=TRUTH_NOTE[bool(did_it)] if role == "accused" else "",
        saw_note=((SAW_NOTE_SWORN if sworn_false else SAW_NOTE[bool(saw_it)])
                  if role == "witness" else ""),
        title=title or "the presiding prelate",
        choices=choices or "acquittal, penance, public penance, or excommunication",
        matter_phrase=matter_phrase or f"charge of {crime_word or 'matter'}",
        intercession_note=(f" {intercession_note.strip()}" if intercession_note else ""))
    return text.strip()


def church_court_directive(role, *, hall, crime_word, accuser, accused, title="the church head",
                           choices=(), charge="", intercession_note="", case_kind="offence", did_it=None, saw_it=None):
    """Compact volatile directive for physical church court (offences, heresy, Wave 2 petitions)."""
    pet = case_kind in ("annulment", "dispensation")
    return role_directive(
        role, hall=hall or "the church", crime_word=crime_word, accuser=accuser, accused=accused,
        did_it=did_it, saw_it=saw_it, charge=charge, court="the church court", title=title,
        choices=", ".join(choices) if choices else ("granted, refused" if pet else "acquitted, penance, public_penance, excommunicate"),
        matter_phrase=f"petition of {case_kind}" if pet else f"charge of {crime_word or 'sin'}",
        intercession_note=intercession_note)


# CASES C5i: DOOM_WORDS speak TO the doomed ("the one you wronged"); the presiding Justice and the narration
# speak OF him - these replace the ones that say "you".
JUDGE_DOOM_WORDS = {
    "bot": "bot to the one wronged",
    "outlawed": "the wolf's head — outlawed, and any hand may take them",
    "stocks": "a day in the stocks on the green, where all may see them",
    "penance": "penance before the holy men of their faith",
}


def judge_doom_words(doom, days=0):
    """The doom said OF the accused (the Justice's ruling, a narration), never to him."""
    words = JUDGE_DOOM_WORDS.get(doom) or DOOM_WORDS.get(doom, doom or "the doom")
    return words.format(days=days or 3)


def doom_directive(doom, days=0):
    words = DOOM_WORDS.get(doom, doom or "the doom").format(days=days or 3)
    return DOOM_DIRECTIVE.format(doom_words=words)
