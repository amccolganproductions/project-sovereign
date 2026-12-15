"""
Memory PROSE quality, counted against a generated world.

memory_shape_probe.py asks whether a memory is well-FORMED. Nothing has ever
asked whether it is any GOOD, which is how "I watched Morag standing by the edge
of the wood during the spring thaw, her face set in a hard line as she stared at
the path" shipped in earth-4dfe85 — a sentence the prompt forbade four separate
ways, with no code anywhere able to reject it.

Both halves of a memory are counted: the one-sentence deed in
`subjective_summary`, and — since Long Memories 2.0 — the five-sentence
perspective in `narrative`, reported in its own block at the end.

    backend\\.venv\\Scripts\\python.exe backend\\db\\memory_quality_check.py <world_dir>
    backend\\.venv\\Scripts\\python.exe backend\\db\\memory_quality_check.py --selftest

<world_dir> holds world.kuzu. NEVER point it at the live world: opening a Kuzu
database read-write MUTATES it. Copy the world first.

--selftest runs every check against known-good and known-bad strings and exits
non-zero if any disagrees. Run it before trusting a number from this file. Two
checks in development silently measured nothing — a gender check that counted
third-party pronouns and reported 4/24 when the real count was 0, and a
second-person check whose \\b had been eaten by shell escaping, so it matched
nothing and reported a perfect score. A check that cannot fail on known-bad
input is not a check.
"""
import os
import re
import sys
import collections

# --- the checks -------------------------------------------------------------
# Each is a pure function of the text so --selftest can exercise it without a
# database. Every one corresponds to a rule in gen_style that is no longer
# stated as a prohibition; the rule went positive, so the enforcement lives here.

SPECTATOR = re.compile(
    r"^\s*(I\s+(watched|saw|stood|remember|observed|noticed|looked|gazed)"
    r"|Standing|Watching|Looking)\b", re.I)
SECOND_PERSON = re.compile(r"\b(you|your|yours)\b", re.I)
DRIFT = re.compile(r"^\s*(I|My|We|Our)\b")
HEAD_AGE = re.compile(r"^\s*(the\s+)?[\w-]+[-\s]year[-\s]old\b|^\s*at\s+\w+(-\w+)?\s*,",
                      re.I)
FIGURE = re.compile(r"\b(like a|a (man|woman|creature|soul|thing) of)\b", re.I)
RESOLUTION = re.compile(
    r"\b(I (swore|vowed|learned|knew then|decided|understood|realis\w+|realiz\w+)"
    r"|from that day (on|forth)|it taught me|made me vow)\b", re.I)
BODY_FEELING = re.compile(
    r"\b(heart (hammer|pound|raced)|knotted stomach|stomach knotted|cold blood"
    r"|caught (my )?breath|weight in (my|the) gut)", re.I)
SUBJ_WRONG_F = re.compile(r"^\s*(he|him|his)\b", re.I)
SUBJ_WRONG_M = re.compile(r"^\s*(she|her|hers)\b", re.I)


def spectator_opening(text):
    return bool(SPECTATOR.match(text or ""))


def second_person(text):
    return bool(SECOND_PERSON.search(text or ""))


def deed_drifted(deed, pronoun, first_name):
    """The rememberer acting instead of the soul the memory is about.

    Validated 7/7 against real generated output. Rare (~1 in 168) and therefore
    impossible to tune out by prompt wording — it can only be caught.
    """
    if not deed:
        return True
    if DRIFT.match(deed):
        return True
    return not re.search(r"\b(%s|%s)\b" % (pronoun, re.escape(first_name or "zzzz")),
                         deed, re.I)


def gender_slip(text, female):
    """Wrong-gender pronouns that can ONLY mean the soul.

    Subject position at the head of a sentence, because every sentence here is
    about the soul. Counting every wrong-gender pronoun in the text instead
    over-reports badly: "the smith ... his hands" is correct English, and that
    naive version reported 4/24 where the true count was 0.
    """
    rx = SUBJ_WRONG_F if female else SUBJ_WRONG_M
    return [m.group(1) for m in (rx.match(s) for s in re.split(r"(?<=[.!?])\s+",
                                                               text or "")) if m]


def sentence_count(text):
    return len(re.findall(r"[.!?](?:\s|$)", text or ""))


CHECKS = {
    "spectator opening": lambda t: spectator_opening(t),
    "second person": lambda t: second_person(t),
    "age at the head": lambda t: bool(HEAD_AGE.match(t or "")),
    "figure / simile": lambda t: bool(FIGURE.search(t or "")),
    "resolution tail": lambda t: bool(RESOLUTION.search(t or "")),
    "body-as-feeling": lambda t: bool(BODY_FEELING.search(t or "")),
    "over three sentences": lambda t: sentence_count(t) > 3,
}

# The PERSPECTIVE (`narrative`, Long Memories 2.0) is the same happening at
# five sentences, so every prose flaw above applies to it EXCEPT the length
# one — a perspective is supposed to run past three. Its own length rule takes
# that check's place: asked for five, anything under three is a summary that
# lost its nerve and anything over seven is the model running on.
NARRATIVE_CHECKS = dict(CHECKS)
del NARRATIVE_CHECKS["over three sentences"]
NARRATIVE_CHECKS["perspective off length"] = \
    lambda t: not 3 <= sentence_count(t) <= 7


# --- self-test --------------------------------------------------------------
GOOD = [
    "She refused to mend the torn wool of my riding cloak, though she was "
    "thirteen and I eighteen. The lord's steward took her summer wages as a "
    "fine for the insolence. She is too stubborn for her own good.",
    "He slaughtered the last ox of the harvest feast when he was eighteen, "
    "claiming the animal was touched by a devil's mark. The village went hungry "
    "for a night, and he has never eaten meat on a holy day since. They say he "
    "is holy, but I know better.",
    "I lied to the shepherd about the straying ewe, when I was only seven, "
    "claiming the wind had driven it into the thicket. The truth stayed buried "
    "in the tall grass. A foolish thing to say.",
]
BAD = [
    ("spectator opening",
     "I watched Morag standing by the edge of the wood during the spring thaw, "
     "her face set in a hard line as she stared at the path."),
    ("second person",
     "You snatched the last cup of watered ale from her trembling hands when "
     "she was twenty-six."),
    ("age at the head",
     "The thirty-one-year-old Odo turned his face from my sight when I caught "
     "him with a stolen ring."),
    ("figure / simile",
     "He gripped the table and would not let go. The accounts went unbalanced. "
     "He is a man of failing bone."),
    ("resolution tail",
     "She took the coin from the tally and hid it. Nothing was said of it. "
     "I knew then that she could never be trusted."),
    ("body-as-feeling",
     "She accused the cupbearer before the whole hall. My heart hammered "
     "against my ribs. She is fearful."),
    ("over three sentences",
     "She hid the salt. The pantry went dry. She is careless. The beadle holds "
     "the keys now. Nothing came of it."),
]
# A perspective at its intended length, for the checks that also read it.
NARRATIVE_GOOD = GOOD + [
    "The reeve came for the wool tally on the feast of St Martin, and I had "
    "already sold the last of it. My hands were still black from the dye when "
    "he asked. The debt to the manor was cleared that same afternoon. My "
    "mother did not speak to me for a fortnight after. It was worth the "
    "doing.",
]
NARRATIVE_BAD = [
    ("perspective off length", "She hid the salt. The pantry went dry."),
    ("perspective off length",
     "She hid the salt. The pantry went dry. The beadle holds the keys now. "
     "The cook was blamed for it. Her wages went short a season. Nothing was "
     "said of it after. She is careless. I hold it against her still."),
]
DRIFT_CASES = [
    ("I ordered him to tear down the stone wall he had raised, though he was "
     "twenty-seven.", "he", "Hereswith", True),
    ("I offered her my heavy wool cloak during the spring thaw when she was "
     "nineteen.", "she", "Gunnora", True),
    ("I watched her steal a copper bit from the mason's pouch.", "she",
     "Sunngifu", True),
    ("She refused to mend the torn wool of my riding cloak.", "she", "Morag",
     False),
    ("Morag cast her cup of ale into the hearth fire.", "she", "Morag", False),
    ("", "she", "Morag", True),
]
GENDER_CASES = [
    ("She challenged my mark on that tax list. Every spring she counts the "
     "bushels herself. He is too clever for his own good.", True, True),
    ("She handed the reins to the angry rider when he spat at her. The horse "
     "was lamed. She is reckless.", True, False),          # 'he' is the rider
    ("He hid the weeping girl behind the hayloft and drenched her thin shift. "
     "The steward said nothing. He is soft.", False, False),  # 'her' is the girl
]


def selftest():
    fails = []
    for name, fn in CHECKS.items():
        for text in GOOD:
            if fn(text):
                fails.append("%s fired on good prose: %s" % (name, text[:60]))
    for name, text in BAD:
        if not CHECKS[name](text):
            fails.append("%s did NOT fire on known-bad: %s" % (name, text[:60]))
    for name, fn in NARRATIVE_CHECKS.items():
        for text in NARRATIVE_GOOD:
            if fn(text):
                fails.append("narrative %s fired on good prose: %s"
                             % (name, text[:60]))
    for name, text in NARRATIVE_BAD + [(n, t) for n, t in BAD
                                       if n in NARRATIVE_CHECKS]:
        if not NARRATIVE_CHECKS[name](text):
            fails.append("narrative %s did NOT fire on known-bad: %s"
                         % (name, text[:60]))
    for deed, pron, first, want in DRIFT_CASES:
        got = deed_drifted(deed, pron, first)
        if got != want:
            fails.append("deed_drifted want=%s got=%s: %s" % (want, got, deed[:60]))
    for text, female, want in GENDER_CASES:
        got = bool(gender_slip(text, female))
        if got != want:
            fails.append("gender_slip want=%s got=%s: %s" % (want, got, text[:60]))
    for f in fails:
        print("  FAIL " + f)
    print("\n%d check failures" % len(fails))
    return 1 if fails else 0


# --- the world pass ---------------------------------------------------------
def run(world_dir):
    import kuzu
    db = world_dir if world_dir.endswith("world.kuzu") else os.path.join(
        world_dir, "world.kuzu")
    if not os.path.exists(db):
        print("no world database at %s" % db)
        return 2
    conn = kuzu.Connection(kuzu.Database(db))
    # `narrative` is a LAZY column: a world forged before Long Memories 2.0
    # has none, and naming it is a Binder error rather than a NULL. Ask for
    # it, and fall back to the narrative-less shape so an old world still
    # reports its summaries.
    q = ("MATCH (c:Character)-[:HAS_MEMORY]->(m:MemoryNode) "
         "OPTIONAL MATCH (m)-[:ABOUT_CHARACTER]->(o:Character) "
         "RETURN c.name, c.gender, m.subjective_summary, m.memory_type, "
         "m.importance, m.current_date, o.name, o.gender%s")
    mems = []
    for cols in (", m.narrative", ""):
        try:
            rows = conn.execute(q % cols)
        except Exception:
            continue
        while rows.has_next():
            mems.append(rows.get_next())
        break
    if not mems:
        print("no memories in %s" % db)
        return 2

    counts = collections.Counter()
    n_counts = collections.Counter()
    opens = collections.Counter()
    words = collections.Counter()
    imps = collections.Counter()
    examples = collections.defaultdict(list)
    n_examples = collections.defaultdict(list)
    n = 0
    n_narr = 0
    for row in mems:
        owner, o_gender, text, mtype, imp, _date, target, t_gender = row[:8]
        narrative = (row[8] if len(row) > 8 else "") or ""
        if mtype not in (None, "long_term"):
            continue
        text = (text or "").strip()
        if not text:
            continue
        n += 1
        for name, fn in CHECKS.items():
            if fn(text):
                counts[name] += 1
                if len(examples[name]) < 3:
                    examples[name].append(text[:100])
        # THE PERSPECTIVE IS AUDITED TOO, and separately: it is prose the
        # dossier prints whole, held to the same habits at a different length.
        narrative = str(narrative).strip()
        if narrative:
            n_narr += 1
            for name, fn in NARRATIVE_CHECKS.items():
                if fn(narrative):
                    n_counts[name] += 1
                    if len(n_examples[name]) < 3:
                        n_examples[name].append(narrative[:100])
        # the memory is about SOMEBODY: the target if there is one, else the owner
        subj, s_gender = (target, t_gender) if target else (owner, o_gender)
        female = (s_gender or "").lower().startswith("f")
        if gender_slip(text, female):
            counts["gender slip"] += 1
            if len(examples["gender slip"]) < 3:
                examples["gender slip"].append("%s (%s): %s" % (subj, s_gender,
                                                                text[:80]))
        first = (subj or "").split()[0] if subj else ""
        deed = re.split(r"(?<=[.!?])\s+", text)[0]
        if target and deed_drifted(deed, "she" if female else "he", first):
            counts["deed drift"] += 1
            if len(examples["deed drift"]) < 3:
                examples["deed drift"].append(deed[:100])
        opens[" ".join(text.split()[:3]).lower()] += 1
        imps[imp] += 1
        for w in ("silver", "heavy", "riverbank", "gaze", "stared", "settled",
                  "always"):
            if re.search(r"\b" + w, text, re.I):
                words[w] += 1

    print("=" * 72)
    print("%s — %d long-term memories" % (os.path.basename(world_dir), n))
    print("=" * 72)
    order = list(CHECKS) + ["gender slip", "deed drift"]
    for name in order:
        c = counts.get(name, 0)
        print("  %-22s %4d/%d  %5.1f%%" % (name, c, n, 100.0 * c / n))
        for e in examples.get(name, []):
            print("        > " + e)
    dupes = [(k, v) for k, v in opens.items() if v > 1]
    print("  %-22s %4d" % ("repeated openings", len(dupes)))
    for k, v in sorted(dupes, key=lambda x: -x[1])[:5]:
        print("        > %dx  '%s...'" % (v, k))
    print("  tired words: " + ", ".join("%s %d" % (w, c)
                                        for w, c in words.most_common()))
    # importance now decides what the intro dossier SHOWS, so a constant is a bug
    print("  importance spread: " + ", ".join(
        "%s:%d" % (k, v) for k, v in sorted(imps.items(), key=lambda x: (x[0] or 0))))
    if len(imps) <= 1:
        print("  !! importance is constant — the intro dossier orders by it")

    print("-" * 72)
    print("  perspectives (narrative): %d of %d memories" % (n_narr, n))
    if n_narr:
        for name in NARRATIVE_CHECKS:
            c = n_counts.get(name, 0)
            print("  %-22s %4d/%d  %5.1f%%" % (name, c, n_narr,
                                               100.0 * c / n_narr))
            for e in n_examples.get(name, []):
                print("        > " + e)
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        sys.exit(selftest())
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(run(sys.argv[1]))
