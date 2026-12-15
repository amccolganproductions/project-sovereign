"""
Voice-tag probe — strips voice tags and parenthesised voice markers from NPC speech.

Pins:
  1. Angle-bracket voice tags anywhere in speech (<whisper>, </whisper>, <WHISPER>,
     < whisper >, <whisper/>, <normal>, etc.) are stripped.
  2. Parenthesised voice markers at the start of speech ((whispering) ...) are stripped.
  3. Parenthesised markers mid-speech and non-voice markers are untouched.
  4. Real speech starting with capital 'Whisper...' is untouched.
  5. Bare lower-case voice words ('whisper: ...') remain handled by the existing guard.
  6. Square brackets ([whisper off]) remain bracket actions/strays, unchanged.
  7. HTML tags like <b> or unrelated <...> are untouched.
  8. Stripping leading to empty text stays "".

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe voice_tag_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import dialogue_actions as dax

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    msg = name + (f" ({detail})" if detail and not cond else "")
    (PASSED if cond else FAILED).append(msg)
    print(("PASS " if cond else "FAIL ") + msg)


# ===========================================================================
# 1. Three real lines from parley turns
# ===========================================================================
l1 = "<whisper>Let the world whisper, my lord. They have nothing but tongues to wag, while we have... everything else."
sp1, bt1, _ = dax.structured_hygiene(l1, "")
check(
    "real line 1: opening <whisper> stripped, internal 'whisper' and '... ' preserved",
    sp1 == "Let the world whisper, my lord. They have nothing but tongues to wag, while we have... everything else.",
    f"got {sp1!r}",
)

l2 = "<whisper>Then let us keep it so, my lord.</whisper>"
sp2, bt2, _ = dax.structured_hygiene(l2, "")
check(
    "real line 2: opening and closing <whisper> tags stripped",
    sp2 == "Then let us keep it so, my lord.",
    f"got {sp2!r}",
)

l3 = "<whisper>Then take me, my lord. Take everything.</whisper>"
sp3, bt3, _ = dax.structured_hygiene(l3, "")
check(
    "real line 3: opening and closing <whisper> tags stripped",
    sp3 == "Then take me, my lord. Take everything.",
    f"got {sp3!r}",
)


# ===========================================================================
# 2. Mid-speech tag
# ===========================================================================
mid = "I know the secret. <whisper>Keep it safe.</whisper> Speak no more."
sp_mid, _, _ = dax.structured_hygiene(mid, "")
check(
    "mid-speech tag stripped with spaces collapsed",
    sp_mid == "I know the secret. Keep it safe. Speak no more.",
    f"got {sp_mid!r}",
)


# ===========================================================================
# 3. Capitalized real speech: "Whisper it to no one." untouched
# ===========================================================================
cap = "Whisper it to no one."
sp_cap, _, _ = dax.structured_hygiene(cap, "")
check(
    "capital 'Whisper it to no one.' is untouched",
    sp_cap == "Whisper it to no one.",
    f"got {sp_cap!r}",
)


# ===========================================================================
# 4. "whisper: I am here" handled by the existing guard
# ===========================================================================
bare = "whisper: I am here"
sp_bare, _, _ = dax.structured_hygiene(bare, "")
check(
    "bare 'whisper: I am here' stripped by existing guard",
    sp_bare == "I am here",
    f"got {sp_bare!r}",
)


# ===========================================================================
# 5. [whisper off] behaviour unchanged
# ===========================================================================
# In structured_hygiene, brackets are strays (deeds come via acts)
sp_bra, bt_bra, strays_bra = dax.structured_hygiene("[whisper off] We speak openly now.", "")
check(
    "structured_hygiene: [whisper off] recorded as stray bracket",
    "[whisper off]" in strays_bra and sp_bra == "We speak openly now.",
    f"sp={sp_bra!r}, strays={strays_bra!r}",
)

sp_bra_empty, _, strays_bra_empty = dax.structured_hygiene("[whisper off]", "")
check(
    "structured_hygiene: lone [whisper off] leaves empty speech and records stray",
    sp_bra_empty == "" and "[whisper off]" in strays_bra_empty,
    f"sp={sp_bra_empty!r}, strays={strays_bra_empty!r}",
)

# In parse_and_strip, brackets are extracted as actions
clean_ps, raws_ps = dax.parse_and_strip("[whisper off] We speak openly now.")
check(
    "parse_and_strip: [whisper off] parsed as bracket action, untouched by voice tag hygiene",
    clean_ps == "We speak openly now." and raws_ps == ["whisper off"],
    f"clean={clean_ps!r}, raws={raws_ps!r}",
)


# ===========================================================================
# 6. Unrelated tags: <b> or other <...> untouched
# ===========================================================================
html = "This is <b>bold</b> and <unrelated>tagged</unrelated> text."
sp_html, _, _ = dax.structured_hygiene(html, "")
check(
    "<b> and <unrelated> tags are untouched",
    sp_html == "This is <b>bold</b> and <unrelated>tagged</unrelated> text.",
    f"got {sp_html!r}",
)


# ===========================================================================
# 7. Empty result stays ""
# ===========================================================================
check(
    "empty speech remains empty",
    dax.structured_hygiene("", "")[0] == "",
)
check(
    "speech consisting solely of opening tag becomes empty",
    dax.structured_hygiene("<whisper>", "")[0] == "",
)
check(
    "speech consisting solely of opening and closing tags becomes empty",
    dax.structured_hygiene("<whisper></whisper>", "")[0] == "",
)
check(
    "speech consisting solely of parenthesised tag becomes empty",
    dax.structured_hygiene("(whispering)", "")[0] == "",
)


# ===========================================================================
# 8. Parenthesised voice marker at start of speech
# ===========================================================================
paren1 = "(whispering) Then take me, my lord."
sp_p1, _, _ = dax.structured_hygiene(paren1, "")
check(
    "leading (whispering) stripped",
    sp_p1 == "Then take me, my lord.",
    f"got {sp_p1!r}",
)

paren2 = "(whispering): Take everything."
sp_p2, _, _ = dax.structured_hygiene(paren2, "")
check(
    "leading (whispering): with colon stripped",
    sp_p2 == "Take everything.",
    f"got {sp_p2!r}",
)

paren3 = "(low voice) Keep silent."
sp_p3, _, _ = dax.structured_hygiene(paren3, "")
check(
    "leading (low voice) multi-word marker stripped",
    sp_p3 == "Keep silent.",
    f"got {sp_p3!r}",
)

# Parenthesised voice marker mid-speech MUST NOT be touched
paren_mid = "She spoke (whispering) into the dark."
sp_pm, _, _ = dax.structured_hygiene(paren_mid, "")
check(
    "parenthesised marker mid-speech is untouched",
    sp_pm == "She spoke (whispering) into the dark.",
    f"got {sp_pm!r}",
)

# Parenthesised non-voice marker at start MUST NOT be touched
paren_non = "(laughing) What nonsense is this?"
sp_pnon, _, _ = dax.structured_hygiene(paren_non, "")
check(
    "parenthesised non-voice marker at start is untouched",
    sp_pnon == "(laughing) What nonsense is this?",
    f"got {sp_pnon!r}",
)


# ===========================================================================
# 9. Tag variants: casing, spacing, self-closing, voice words
# ===========================================================================
check(
    "all-caps <WHISPER> tag stripped",
    dax.structured_hygiene("<WHISPER>All caps</WHISPER>", "")[0] == "All caps",
)
check(
    "spaced < whisper > tag stripped",
    dax.structured_hygiene("< whisper >Spaced< / whisper >", "")[0] == "Spaced",
)
check(
    "self-closing <whisper/> tag stripped",
    dax.structured_hygiene("<whisper/>Self closing", "")[0] == "Self closing",
)
check(
    "<normal> tag stripped",
    dax.structured_hygiene("<normal>Normal voice</normal>", "")[0] == "Normal voice",
)
check(
    "<low voice> tag stripped",
    dax.structured_hygiene("<low voice>Low voice</low voice>", "")[0] == "Low voice",
)


# ===========================================================================
# Results summary
# ===========================================================================
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
