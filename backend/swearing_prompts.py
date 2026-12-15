"""swearing_prompts.py - the voice of the swearing of fealty (Epic A, phase A9).

The DICE decide each oath (db/swearing.verdict); the model only VOICES it. So a
swearer's directive states the verdict and its reasons as facts of this hour and
leaves every word to him: no example lines, no quoted speech (the model parrots
them). It rides the turn's volatile seam as `scene_note`, as the moot's role
directives do (moot_prompts.role_directive).

The narrations below are fixed NARRATION (allowed): a soul's spoken line is never
fixed text - when the model is down, the oath is told, not spoken.
"""

# What each reason tag (swearing.verdict's "why") is, as a fact the swearer
# knows about himself. {lord} is the lord's name as the hall knows it.
_WHY = {
    "claim": "you hold a claim of your own to {lord}'s title",
    "rival": "there is enmity between you and {lord}",
    "hates": "you hate {lord}",
    "cold": "you bear {lord} no love",
    "ambitious": "your own ambition chafes at kneeling",
    "deceitful": "you are in the habit of saying less than you mean",
    "loyal": "your loyalty to this house is real",
    "admires": "you think well of {lord}",
    "child_lord": "{lord} is a child, and another rules in the child's name",
    "captive_lord": "{lord} is held captive, and another rules meanwhile",
}

_VERDICT = {
    "sworn": (
        "You SWEAR your fealty. You kneel, put your hands between {lord}'s, and "
        "pledge yourself faithful to {lord} - in your own words and your own "
        "manner, as a soul of your nature and station would."
    ),
    "grudging": (
        "You SWEAR - but grudgingly. You kneel and give the words that bind you, "
        "and the hall can hear what they cost you, in whatever way your nature "
        "shows it. You do swear; you do not refuse."
    ),
    "delay": (
        "You do NOT swear today, and you do not refuse. You stay on your feet and "
        "ask {lord}'s leave to put your oath off - for a reason of your own, true "
        "or not."
    ),
    "refused": (
        "You REFUSE to swear. Before the whole hall you will not kneel to {lord}, "
        "and you say so, in your own manner, as your nature carries it. It "
        "cannot be taken back, and you know it."
    ),
}

_KIND = {
    "vassal": "as a lord who holds of {lord}'s house",
    "officer": "as an officer of this household",
    "knight": "as a knight of this household",
}


def oath_directive(verdict, *, swearer, lord, hall, kind, why=(), regent=None,
                   coronation=False, cathedral=False):
    """The scene_note for ONE swearer's turn. `verdict` is swearing.verdict's
    word ('sworn' | 'grudging' | 'delay' | 'refused'); `why` its reason tags."""
    if coronation and cathedral:
        occasion = "the sacred crowning of {lord} in {hall}, and the swearing of fealty after it"
    elif coronation:
        occasion = "the crowning of {lord}, and the swearing of fealty after it"
    else:
        occasion = "the swearing of fealty to {lord}, newly come to the seat"
    parts = [
        ("THIS HOUR: " + occasion + ". {hall} is full and watching. You, "
         "{swearer}, have been called forward " + _KIND.get(kind, "") + ".")
    ]
    if regent:
        parts.append("{regent} stands beside {lord}, ruling in {lord}'s name.")
    parts.append(_VERDICT.get(verdict, _VERDICT["sworn"]))
    reasons = [_WHY[t] for t in (why or ()) if t in _WHY]
    if reasons:
        parts.append("What moves you: " + "; ".join(reasons) + ".")
    parts.append("Speak only for yourself, to {lord}, in this one turn.")
    return " ".join(parts).format(
        lord=lord, hall=hall or "The great hall", swearer=swearer,
        regent=regent or "")


# --- fixed NARRATION (never a soul's spoken line) ---------------------------
ABSENT_NARRATION = "*{name} is not in the hall; their oath will come by letter.*"
WAITING_NARRATION = "*The hall waits on {name}, who has not yet come in.*"
# The model is down: the oath is TOLD, by the verdict the dice gave.
SILENT_NARRATION = {
    "sworn": "*{name} kneels before {lord}, hands between the lord's, and swears.*",
    "grudging": "*{name} kneels stiffly before {lord} and swears, the words short.*",
    "delay": "*{name} stays standing and asks leave to swear another day.*",
    "refused": "*{name} does not kneel. Before the whole hall, {name} refuses the oath.*",
}
RAISE_NARRATION = "*{lord} bids {name} rise.*"
SEIZE_NARRATION = "*At {lord}'s word the guards lay hands on {name}.*"
RELEASE_NARRATION = "*{lord} lets {name} go. The hall watches them walk out.*"
CROWN_NARRATION = "*{officiant} anoints {lord} and sets the crown upon {lord}'s head.*"
CATHEDRAL_CROWN_NARRATION = "*Beneath the vault of {venue}, {officiant} anoints {lord} and sets the crown upon {lord}'s head.*"
HOMAGE_NARRATION = {
    "court_ride": "*{vassal} kneels before {liege} in {hall}, places hands between {liege}'s, and swears homage in person.*",
    "envoy": "*{vassal} swears homage to {liege} before {liege}'s envoy, who sets seal to the oath.*",
    "letter": "*{vassal} sends sealed letters of homage to {liege} rather than riding to court.*",
    "refused": "*{vassal} withholds the oath of homage owed to {liege}.*",
}
CLOSE_NARRATION = ("*The swearing is done: {sworn} sworn to {lord}"
                   "{refused_part}.*")
CLOSE_REFUSED_PART = ", {refused} refused"


def homage_oath_directive(*, vassal, liege, hall, method="court_ride"):
    """Compact scene_note for a live homage exchange (zero example speech)."""
    place = hall or "the Great Hall"
    lead = (f"THIS HOUR: {liege}'s envoy stands in {place} to receive {vassal}'s homage."
            if method == "envoy"
            else f"THIS HOUR: {vassal} stands before {liege} in {place} to answer the summons of homage.")
    return f"{lead} Speak in your own manner and station, giving or withholding the oath of fealty, in this one turn."
