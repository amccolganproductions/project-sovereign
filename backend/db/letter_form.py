"""The shape of a letter (user, 2026-10-19): "When a letter hits the player,
I want it to look like an actual letter, not an IM. That means date, a
greeting, the body, and signing off however they want."

A letter has five parts. Two are CODE and never the model's:
    the date line   from the letter's sent_minute (and the place it was
                    written), drawn by the client;
    the signature   the sender's name beneath the closing, only when the
                    letter is signed.
Three are the WRITER's (the model's, for every soul; the player's own for
his): the greeting, the body in paragraphs, and the closing words. They ride
the letter blob as `greeting`, `body` (paragraphs split by a blank line) and
`closing`. A letter that predates this has a body only, and draws as before.

Two ways in:
    clean_parts(data, sender_name)  a dedicated letter prompt that returns
                                    {"greeting", "body", "closing"};
    split_letter(text, sender_name) a letter written inside a bigger schema
                                    (the idle hour's letter_body): first line
                                    the address, last line the closing, cut
                                    off mechanically when they look like one.
The prompt law (AGENTS.md): no example lines and no sample wording in
LETTER_PARTS_RULE; and what a prompt cannot ban, code enforces here (a name
in the closing, a date line copied in, a greeting repeated in the body).
"""

import re

# Shared by every dedicated letter prompt. Describes the habit; quotes nothing.
LETTER_PARTS_RULE = (
    "A letter of this age has three parts and you write each one. "
    "\"greeting\": the line that opens the letter, addressing its reader in "
    "the form this writer's station and closeness to them call for, and "
    "nothing more - no news in it. "
    "\"body\": the letter itself; when it holds more than one matter, set "
    "its paragraphs apart with a blank line. "
    "\"closing\": the last words before the writer's name, as their station "
    "and nature would have them. Leave the name itself out - it is set "
    "beneath. No date line, no heading."
)

GREETING_MAX = 120
CLOSING_MAX = 120
_LINE_WORDS_MAX = 14   # a greeting or closing longer than this is prose


def _one_line(s, cap):
    s = " ".join(str(s or "").split())
    return s[:cap].rstrip()


def paragraphs(text):
    """Paragraphs of a body: split on blank lines, each one's whitespace
    collapsed; empty ones dropped. A body with no blank line but single
    line breaks was written a paragraph to a line (models do): those breaks
    part it instead."""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    splitter = r"\n\s*\n" if re.search(r"\n\s*\n", raw) else r"\n"
    out = []
    for block in re.split(splitter, raw):
        p = " ".join(block.split())
        if p:
            out.append(p)
    return out


def join_paragraphs(paras):
    return "\n\n".join(p for p in paras if p)


_STYLES = {"lord", "lady", "sir", "dame", "count", "countess", "earl",
           "duke", "duchess", "king", "queen", "prince", "princess", "baron",
           "baroness", "father", "mother", "brother", "sister", "master",
           "mistress", "abbot", "abbess", "bishop", "the"}


def _name_bits(sender_name):
    """The full name and the given name (past any style: 'Count Ketil of
    Cinderfall' gives 'Ketil')."""
    bits = []
    n = " ".join(str(sender_name or "").split())
    if n:
        bits.append(n)
        given = next((w for w in n.split() if w.lower().strip(",.") not in _STYLES), "")
        if len(given) > 2 and given not in bits:
            bits.append(given)
    return bits


def _strip_name(closing, sender_name):
    """A closing must not carry the writer's name: the signature is code."""
    c = closing
    for bit in _name_bits(sender_name):
        idx = c.lower().rfind(bit.lower())
        if idx >= 0 and idx >= len(c) - len(bit) - 3:
            c = c[:idx]
    return c.rstrip(" ,;:-—–").strip()


def _same(a, b):
    norm = lambda s: re.sub(r"[^a-z0-9]+", "", (s or "").lower())  # noqa: E731
    return bool(norm(a)) and norm(a) == norm(b)


def clean_parts(data, sender_name=""):
    """(greeting, body, closing) from a dedicated letter prompt's JSON.
    body keeps its paragraphs; greeting/closing are single lines."""
    from db import when
    data = data if isinstance(data, dict) else {}
    greeting = _one_line(data.get("greeting"), GREETING_MAX)
    closing = _strip_name(_one_line(data.get("closing"), CLOSING_MAX),
                          sender_name)
    paras = paragraphs(when.strip_copied_stamp(str(data.get("body") or "")))
    # the model repeating its own greeting / closing inside the body
    if paras and greeting and _same(paras[0], greeting):
        paras = paras[1:]
    elif paras and greeting and paras[0].lower().startswith(greeting.lower()):
        rest = paras[0][len(greeting):].strip(" ,")
        paras = ([rest] if rest else []) + paras[1:]
    if paras and closing and _same(paras[-1], closing):
        paras = paras[:-1]
    if paras and any(_same(paras[-1], b) for b in _name_bits(sender_name)):
        paras = paras[:-1]
    return greeting, join_paragraphs(paras), closing


def _looks_like_line(s):
    return 0 < len(s.split()) <= _LINE_WORDS_MAX


def split_letter(text, sender_name=""):
    """(greeting, body, closing) from one letter text asked to carry its
    address on the first line and its closing on the last. Mechanical and
    cautious: a first/last line is taken only when it is short and stands on
    its own line; otherwise the whole text is the body."""
    from db import when
    t = when.strip_copied_stamp(str(text or "")).replace("\r\n", "\n")
    lines = [ln.strip() for ln in t.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    greeting = closing = ""
    # a bare name on the last line is the signature, which is code's
    if lines and any(_same(lines[-1], b) for b in _name_bits(sender_name)):
        lines.pop()
        while lines and not lines[-1]:
            lines.pop()
    # Only a letter laid out in lines (address / text / closing) is cut; a
    # single run of prose stays whole.
    if len([ln for ln in lines if ln]) >= 3:
        if _looks_like_line(lines[0]) \
                and lines[0].rstrip().endswith((",", ":", "!")):
            greeting = _one_line(lines.pop(0), GREETING_MAX)
        # the closing is cut only from a letter whose address was found: the
        # writer kept the layout, so its last short line is the closing and
        # not a short last sentence of the text
        if greeting and len(lines) >= 2 and lines[-1] \
                and len(lines[-1].split()) <= 10:
            closing = _strip_name(_one_line(lines.pop(), CLOSING_MAX),
                                  sender_name)
    body = join_paragraphs(paragraphs("\n".join(lines)))
    return greeting, body, closing


def parts_payload(conn, letter):
    """What a client needs to draw a letter as a letter: greeting, closing,
    written_at (the place it was written), form (an account), and whether
    the body is only the form in words (no note yet)."""
    letter = letter or {}
    out = {"greeting": letter.get("greeting") or "",
           "closing": letter.get("closing") or "",
           "written_at": "",
           "form": letter.get("form") or None,
           "body_is_form": bool(letter.get("body_is_form"))}
    place = letter.get("from_place") or ""
    if place:
        try:
            r = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.name",
                             {"id": place})
            if r.has_next():
                out["written_at"] = r.get_next()[0] or ""
        except Exception as exc:
            print(f"[letters] written-at skipped: {exc}")
    return out


def apply_parts(letter, greeting, closing):
    """Set the writer's greeting/closing on a loaded letter dict (the caller
    saves it). Empty parts are left off - the client draws what is there."""
    if greeting:
        letter["greeting"] = greeting
    if closing:
        letter["closing"] = closing
    return letter


# ---------------------------------------------------------------------------
# The gist (user, 2026-11-03: letters are a very slow conversation; the
# earlier ones ride later prompts in brief). Every call that writes a letter
# returns `gist`; a reply also returns `answered_gist`. Neutral and plain, so
# the meaning is not lost in flourish. The field text is the orchestrator's.
# ---------------------------------------------------------------------------
GIST_FIELD_TEXT = (
    "the letter in plain English, in one or two short sentences: who tells or "
    "asks whom what, with any sums, dates, places, offers or threats it names. "
    "No imagery, no flourish, no voice of the writer: neutral, as a clerk "
    "would note it in a ledger."
)
ANSWERED_GIST_FIELD_TEXT = "the same, about the letter being answered."
GIST_MAX = 300
FIRST_SENTENCE_MAX = 200


# LETTERS MOVE FEELINGS (user 11-04): a letter read moves the reader's feelings toward its
# writer as a parley exchange does, but by up to LETTER_FEEL_CAP a stat (a parley turn moves 1:
# a letter is a whole considered piece, read once). Asked of BOTH reply lanes (post_engine's remote
# reply and idle_engine's castle reply); applied by post_engine.apply_letter_feelings through
# dialogue_actions.apply_felt (the one door; the day cap still holds).
LETTER_FEEL_CAP = 3
LETTER_FEEL_STATS = ("opinion", "trust", "fear", "attraction")
FEELINGS_FIELD_TEXT = (
    "how reading this letter moves YOUR OWN feelings toward its sender: a list of "
    "{\"stat\": \"opinion\"|\"trust\"|\"fear\"|\"attraction\", \"delta\": -3..3}. "
    "Most letters move little or nothing - leave it [] unless the letter truly touched you. "
    "Warmth, respect, a kept promise or a fair offer may raise; a slight, a lie you see through, "
    "a cold refusal or a threat may lower, or stir fear. Judge by your own nature and what lies "
    "between you, not by the sender's wishes")


def clean_feelings(raw):
    """[(stat, delta)] from a model's `feelings`, each stat once, delta clamped to the cap."""
    out, seen = [], set()
    if not isinstance(raw, list):
        return out
    for f in raw[:6]:
        if not isinstance(f, dict):
            continue
        stat = str(f.get("stat") or "").strip().lower()
        try:
            d = int(round(float(f.get("delta"))))
        except (TypeError, ValueError):
            continue
        d = max(-LETTER_FEEL_CAP, min(LETTER_FEEL_CAP, d))
        if stat in LETTER_FEEL_STATS and stat not in seen and d:
            seen.add(stat)
            out.append((stat, d))
    return out


def clean_gist(text):
    """One plain line, capped; '' when the model gave none."""
    s = " ".join(str(text or "").split()).strip().strip('"').strip()
    return s[:GIST_MAX].rstrip()


def first_sentence_gist(body):
    """The fallback gist: the body's first sentence, cut at a sentence end,
    at most FIRST_SENTENCE_MAX chars."""
    t = " ".join(str(body or "").split())
    if not t:
        return ""
    m = re.search(r"[.!?](?=\s|$)", t)
    s = t[:m.end()] if m else t
    if len(s) > FIRST_SENTENCE_MAX:
        cut = s[:FIRST_SENTENCE_MAX]
        sp = cut.rfind(" ")
        s = (cut[:sp] if sp > 40 else cut).rstrip(" ,;:") + "..."
    return s
