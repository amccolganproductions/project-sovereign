"""
Perspective guard — detect when an NPC speaks in another's voice (perspective swap).

A pure-function detector that checks whether a parsed dialogue turn's speech
contains a vocative address to the speaker's own name or own station (e.g. a page
speaking 'Rainald, see to the hall' when he is himself Rainald).
"""
import re
from typing import Optional

_STYLE = {
    "count", "countess", "duke", "duchess", "king", "queen", "earl",
    "lord", "lady", "baron", "baroness", "sir", "dame", "master", "mistress",
    "brother", "sister", "father", "mother", "prior", "prioress", "abbot",
    "abbess", "bishop", "archbishop", "cardinal", "pope", "prince", "princess",
    "of", "the", "de", "le", "la", "von", "van",
}


# The listener's honorific — what follows a soul's own name when she gives it.
_HONORIFIC = (r"(?:my\s+(?:lord|lady|liege|king|queen|prince|princess)"
              r"|m'?lord|m'?lady|milord|milady|sire|sir|dame"
              r"|your\s+(?:grace|lordship|ladyship|majesty|highness))")


def _extract_given_name(speaker_name: Optional[str]) -> Optional[str]:
    if not speaker_name or not isinstance(speaker_name, str):
        return None
    parts = [p for p in re.split(r"[\s,]+", str(speaker_name).strip()) if p]
    given = [
        p.strip(".,'\"")
        for p in parts
        if p.lower().strip(".,'\"") not in _STYLE and len(p.strip(".,'\"")) >= 2
    ]
    if not given:
        return None
    return given[0]


def _strip_double_quotes(text: str) -> str:
    """Strip quoted reported speech inside double quotes."""
    text = re.sub(r'"[^"]*"', '', text)
    text = re.sub(r'“[^”]*”', '', text)
    return text


def speech_addresses_self(
    speech: str,
    speaker_name: str,
    speaker_station: Optional[str] = None,
) -> bool:
    """True when the speech contains a vocative of the speaker's OWN given name or own station.

    Leading or comma-bounded "{given_name}," / "Lord {given_name}" / "my lord {given_name}"
    (case-insensitive, given name = first non-style token of speaker_name),
    or a sentence-initial "{Station}," when speaker_station is given.

    Quoted reported speech (within double quotes) is skipped.
    """
    if not speech or not isinstance(speech, str):
        return False

    clean_speech = _strip_double_quotes(speech).strip()
    if not clean_speech:
        return False

    # 1. Given name vocatives
    given_name = _extract_given_name(speaker_name)
    if given_name:
        gn_escaped = re.escape(given_name)
        # A SELF-INTRODUCTION is not a vocative: asked her name, a soul answers
        # "Aelfthryth, m'lord." — her own name, then the LISTENER's honorific,
        # then the sentence ends. The swap this guard hunts names the speaker
        # and goes on with an order ("Rainald, see to the hall"), so a name that
        # runs straight into an honorific and stops is let through. 10-13: two
        # honest answers to "What is your name?" were left unvoiced by this.
        not_intro = r"(?!\s*,\s*" + _HONORIFIC + r"\s*(?:[.!;,\n]|$))"
        # Leading / sentence-initial vocative: e.g. "Rainald,", "Lord Rainald,", "my lord Rainald,"
        # or after sentence-ending punctuation or narration beat. No full stop
        # after the name: a one-word sentence "Aelfthryth." is the bare answer.
        lead_pat = (
            r"(?:^|[.!?\n]\s*|\*\s*)"
            r"(?:(?:my\s+lord|m'lord|mlord|my\s+lady|m'lady|mlady|lord|lady|sir|dame)\s+)?"
            + gn_escaped + not_intro
            + r"\s*[,!?:]"
        )
        if re.search(lead_pat, clean_speech, re.IGNORECASE):
            return True

        # Comma-bounded vocative: e.g. ", Rainald,", ", Rainald.", ", Lord Rainald.", ", my lord Rainald,"
        comma_pat = (
            r",\s*"
            r"(?:(?:my\s+lord|m'lord|mlord|my\s+lady|m'lady|mlady|lord|lady|sir|dame)\s+)?"
            + gn_escaped + not_intro
            + r"(?:\s*[,.!?:;\n]|\s*$)"
        )
        if re.search(comma_pat, clean_speech, re.IGNORECASE):
            return True

    # 2. Sentence-initial station vocative: e.g. "Page, see to the fire."
    if speaker_station and isinstance(speaker_station, str) and speaker_station.strip():
        st_clean = speaker_station.strip()
        if len(st_clean) >= 3 and st_clean.lower() not in ("someone", "resident", "person", "character"):
            st_escaped = re.escape(st_clean)
            st_pat = r"(?:^|[.!?\n]\s*|\*\s*)" + st_escaped + r"\s*[,!?:.]"
            if re.search(st_pat, clean_speech, re.IGNORECASE):
                return True

    return False


def thought_names_self(thought: str, name: str) -> bool:
    """True when the NPC's own given name (first non-style token of name, only if len>=3)
    appears in thought as a whole word, case-sensitive.

    The GIVEN name, not the first token: "Lady Aelfthryth Fletcher" used to be
    tested for "Lady", so a thought about "the Lady" — or a count's about "the
    Count" he speaks to — read as a swap.
    """
    if not thought or not isinstance(thought, str):
        return False
    first_name = _extract_given_name(name)
    if not first_name:
        return False
    if len(first_name) < 3:
        return False
    gn = re.escape(first_name)
    # A soul NAMING HIMSELF in the first person is the right voice, not the
    # swap (which thinks ABOUT him: "Orm looks pale"). Asked his name, a page
    # thinks "I am just Orm" — 10-13, that left an honest answer unvoiced. Cut
    # the self-naming phrases, and quoted lines he rehearses, before looking.
    thought = _strip_double_quotes(thought)
    thought = re.sub(
        r"\b(?:I\s+am|I'm|I\s+was|my\s+name\s+is|my\s+name's|call\s+me|"
        r"called|named|me,)\s+(?:(?:just|only|but|merely|plain|simply|still)\s+)?"
        + gn + r"\b", "", thought, flags=re.IGNORECASE)
    return bool(re.search(r"\b" + gn + r"\b", thought))
