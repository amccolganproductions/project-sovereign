"""Prompt hygiene, safety gates, and compact rendering helpers (Epic 3)."""
import re

from db import ages as _ages

# Byte-compatible with main.py `_ADULT_BLOCK_RE` / `_ADULT_MODE_ONLY_RE`.
_ADULT_BLOCK_RE = re.compile(r"<(professional_legality|adult_mode)>.*?</\1>\s*", re.S)
_ADULT_MODE_ONLY_RE = re.compile(r"<adult_mode>.*?</adult_mode>\s*", re.S)
_FIRST_PERSON_RE = re.compile(
    r'(?<![\w"])(?:I(?:\'(?:m|ve|ll|d))?|[Mm]y(?:self)?|[Mm]ine|[Mm]e)(?![\w"])'
)
SEXUAL_SECRET_TRAITS = frozenset({
    "against nature", "adulterer", "incestuous", "fornicator", "sodomite", "lustful",
})
_COMPACT_APP_PFX = ("Build ", "Hair ", "Beard ", "Eyes ", "Complexion ")
_PHYSIQUE_PFX = (
    "Height ", "Weight ", "Build ", "Shoulders ", "Arms ", "Waist ", "Bust ",
    "Hips ", "Seat ", "Legs ", "Hair ", "Beard ", "Eyes ", "Complexion ",
    "Face ", "Nose ", "Mouth ", "Jaw ",
)
_PHYS_TRAITS_RE = re.compile(r"\s*\|\s*Physical Traits\s*:", re.IGNORECASE)
_PUBLIC_HALL_ROLES = frozenset({
    "hall", "great_hall", "chapel", "nave", "council", "court", "common",
    "tavern", "public", "kitchen", "guardroom", "courtyard", "bailey",
})
_PUBLIC_HALL_RE = re.compile(
    r"\b(?:great\s+hall|hall|nave|chapel|church|cathedral|sanctuary|choir|"
    r"transept|cloister|refectory|chapter\s+house|council|courtroom|guardroom|"
    r"barracks|kitchen|buttery|pantry|servery|cellar|undercroft|crypt|"
    r"courtyard|bailey|gatehouse|counting\s+house|armou?ry|gallery|vestibule|"
    r"passage|stair(?:well)?|common\s+room|taproom|tavern|inn|market|shop|"
    r"smithy|forge|stable|barn)\b",
    re.IGNORECASE,
)
_EXPLICIT_SLEEP_RE = re.compile(
    r"\b(?:bedchamber|bedroom|sleeping\s+chamber|solar|nursery|guest\s+chamber|"
    r"dormitor(?:y|ies))\b",
    re.IGNORECASE,
)
_TENSE_MOODS = frozenset({"angry", "afraid", "sad", "uneasy", "ashamed", "flustered"})
_TENSE_REASON_RE = re.compile(
    r"\b(?:summon(?:ed|s)?|confess(?:ion|ed|ing)?|penance|slap(?:ped|s)?|"
    r"struck|strike|punch(?:ed)?|fight|brawl|accus(?:e|ed|ation)|arrest|"
    r"gaol|trial|moot|hearing|scold|reprimand)\b",
    re.IGNORECASE,
)
_TENSE_HIST_RE = re.compile(
    r"\*(?:[^*]*(?:slap|strike|struck|punch|shove|kick|hits?\b|brawl|"
    r"confess|absolv|penance|summon|arrest)[^*]*)\*",
    re.IGNORECASE,
)


def _is_minor_age(age) -> bool:
    return isinstance(age, int) and not isinstance(age, bool) and age < _ages.ROMANCE_MIN


def strip_rules_for_participants(rules: str, ages_list, fade_mode: bool = False) -> str:
    """Strip both <adult_mode> & <professional_legality> if ANY participant < ROMANCE_MIN;
    else strip <adult_mode> only in fade mode."""
    text = str(rules or "")
    ages = (ages_list,) if (ages_list is None or isinstance(ages_list, (int, bool))) else tuple(ages_list)
    if any(_is_minor_age(a) for a in ages):
        return _ADULT_BLOCK_RE.sub("", text)
    return _ADULT_MODE_ONLY_RE.sub("", text) if fade_mode else text


def format_other_secret(other_name: str, entries, sealed_dids=()) -> str:
    """Drop sealed confession deeds and wrap 1st-person text as `in their own words: "..."`."""
    sealed = {str(d) for d in (sealed_dids or ()) if d}
    who = str(other_name or "").strip()
    out, seen = [], set()
    for item in (entries or ()):
        if isinstance(item, dict):
            did = str(item.get("deed_id") or item.get("id") or "")
            txt = str(item.get("text") or item.get("fact") or item.get("summary") or "").strip()
            how = str(item.get("hush_how") or item.get("how") or "").strip().lower()
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            did, txt = str(item[0] or ""), str(item[1] or "").strip()
            how = str(item[2] or "").strip().lower() if len(item) >= 3 else ""
        else:
            did, txt, how = "", str(item or "").strip(), ""
        if not txt or (did and did in sealed) or how == "seal":
            continue
        if "in their own words:" not in txt.lower() and _FIRST_PERSON_RE.search(txt):
            clean = txt.strip('"').strip()
            txt = f'{who} (in their own words: "{clean}")' if who else f'in their own words: "{clean}"'
        key = txt.casefold()
        if key not in seen:
            seen.add(key)
            out.append(txt)
    return "; ".join(out)


def should_hide_attraction(viewer_age, other_age) -> bool:
    """True ONLY when either soul < ROMANCE_MIN (adult immediate kin kept visible by design)."""
    return _is_minor_age(viewer_age) or _is_minor_age(other_age)


def should_hide_sexual_secret_traits(viewer_age) -> bool:
    """True when viewer < ROMANCE_MIN."""
    return _is_minor_age(viewer_age)


def filter_secret_traits(traits, viewer_age) -> list:
    """Strip sexual secret traits only for minor viewers (< ROMANCE_MIN)."""
    items = list(traits or ())
    if not _is_minor_age(viewer_age):
        return items
    return [t for t in items if str(t or "").strip().casefold() not in SEXUAL_SECRET_TRAITS]


def filter_dossier_for_viewer(viewer_age, other_age, in_romantic_hold: bool = False) -> dict:
    return {
        "hide_attraction": should_hide_attraction(viewer_age, other_age),
        "hide_sexual_secret_traits": should_hide_sexual_secret_traits(viewer_age),
        "in_romantic_hold": bool(in_romantic_hold),
    }


def format_own_attraction(val, *, nuanced: bool = False) -> str:
    """Format exact own attraction (`+35 (word)`), applying orientation/kin nuance."""
    from db import feel_words as _fw
    w = _fw.approx_attraction_nuanced(val, nuanced=nuanced)
    try:
        return f"{int(round(val)):+d} ({w})"
    except Exception:
        return w


def conflicted_pull_suffix(val, *, immediate_kin: bool = False,
                           orientation_mismatch: bool = False) -> str:
    """Trailing 1-sentence cue for nuanced adult attraction >= +60; '' otherwise."""
    try:
        v = int(round(val if val is not None else 0))
    except (TypeError, ValueError):
        return ""
    if v < 60 or not (immediate_kin or orientation_mismatch):
        return ""
    from db import feel_words as _fw
    return ". " + _fw.conflicted_pull_cue(
        immediate_kin=immediate_kin, orientation_mismatch=orientation_mismatch)


def attraction_connection_label(nuanced: bool = False) -> str:
    """Connection-summary label for adult attraction >= +60."""
    return "Conflicted Pull" if nuanced else "Secret Crush"


def format_appearance(appearance_str: str, in_romantic_hold: bool = False) -> str:
    """Keep full anatomical measurements ONLY when `in_romantic_hold=True`;
    otherwise compress to Build/Hair/Beard/Eyes/Complexion + Physical Traits."""
    raw = str(appearance_str or "").strip()
    if not raw or in_romantic_hold:
        return raw
    m = _PHYS_TRAITS_RE.search(raw)
    body, suffix = (raw[:m.start()].strip(), raw[m.start():].strip()) if m else (raw, "")
    parts = [p.strip() for p in body.split(";") if p.strip()]
    if not any(p.startswith(_PHYSIQUE_PFX) for p in parts):
        return raw
    kept = [p for p in parts if p.startswith(_COMPACT_APP_PFX)] or parts[:4]
    compact = "; ".join(kept)
    return f"{compact} {suffix}".strip() if suffix else compact


def split_conv_history(hist, npc, *, own_turns: int = 3, min_lines: int = 3,
                       max_lines: int = 10) -> tuple:
    """Split `hist` into non-overlapping `(older_turns, recent_turns)` matching
    `main.format_recent_exchanges`."""
    turns = [t for t in (hist or ()) if isinstance(t, (tuple, list)) and len(t) >= 2]
    if not turns:
        return [], []
    nid = npc.get("id") if isinstance(npc, dict) else None
    nnm = (npc.get("name") if isinstance(npc, dict) else str(npc or "")) or ""
    try:
        from db import when as _when
        sid_of = _when.speaker_id_of
    except Exception:
        sid_of = lambda _t: None
    start, mine_seen = max(0, len(turns) - min_lines), 0
    for i in range(len(turns) - 1, -1, -1):
        sid = sid_of(turns[i][1]) or (turns[i][2] if len(turns[i]) >= 3 and isinstance(turns[i][2], str) else None)
        if (bool(nid) and sid == nid) if sid else (bool(nnm) and turns[i][0] == nnm):
            mine_seen += 1
            if mine_seen > own_turns:
                break
            start = min(start, i)
    start = max(start, len(turns) - max_lines)
    return turns[:start], turns[start:]


def should_suppress_soul_ease(mood=None, *, after_fight: bool = False,
                              outcome_directive=None, order_proposal=None,
                              confession_pending=None, summoned: bool = False,
                              entry_reason=None, recent_history=None) -> bool:
    """True during conflict/slap, summons, active confession, or tense mood."""
    if after_fight or outcome_directive or order_proposal or confession_pending or summoned:
        return True
    if str(mood or "").strip().lower() in _TENSE_MOODS:
        return True
    if entry_reason and _TENSE_REASON_RE.search(str(entry_reason)):
        return True
    for t in (recent_history or ())[-3:]:
        txt = t[1] if isinstance(t, (tuple, list)) and len(t) >= 2 else t
        if txt and _TENSE_HIST_RE.search(str(txt)):
            return True
    return False


def is_public_hall_room(room_role=None, room_name=None) -> bool:
    """True for Great Hall, Nave, chapels, etc. (exempt from DYN_SCENE_SLEEP_CHAMBER)."""
    if str(room_role or "").strip().lower() in _PUBLIC_HALL_ROLES:
        return True
    name = str(room_name or "").strip()
    return bool(name and not _EXPLICIT_SLEEP_RE.search(name) and _PUBLIC_HALL_RE.search(name))


def mood_change_bypasses_hold(current_mood, new_mood) -> bool:
    """True when `'calm'` should immediately clear `'uneasy'`."""
    return (str(current_mood or "").strip().lower() == "uneasy"
            and str(new_mood or "").strip().lower() == "calm")


def join_system_extra(system_extra, knowledge: str) -> str:
    """Join `system_extra` and `_knowledge` with a guaranteed newline before SECTION 0."""
    extra, body = str(system_extra or ""), str(knowledge or "")
    if not extra or extra.endswith("\n") or body.startswith("\n"):
        return extra + body
    return extra + "\n" + body
