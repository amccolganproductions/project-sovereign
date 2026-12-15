"""
Whisper voice probe — transcript line voice tracking and copied header guard.

Pins:
  1. Said carries an optional voice attribute ('whisper' or None).
  2. voice_of(text) helper reports 'whisper' for whispered Said, None for plain str / Said.
  3. Said voice survives append to Transcript and carry().
  4. 2-tuple shape of transcript lines is preserved ((speaker, text)).
  5. Copied-header guard strips Name (whispering, 10:32 PM): and Name (whispering): forms,
     as well as existing Name (10:32 PM): forms, without stripping non-header lines.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe whisper_voice_probe
"""
import copy
import os
import pickle
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import when
from db.when import Said, Transcript, carry, said, stamp_of, voice_of, _fresh, strip_copied_stamp
import main

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    msg = name + (f" ({detail})" if detail and not cond else "")
    (PASSED if cond else FAILED).append(msg)
    print(("PASS " if cond else "FAIL ") + msg)


# ===========================================================================
# 1. Said voice attribute & voice_of helper
# ===========================================================================
plain_str = "A normal spoken line."
check("voice_of(plain_str) is None", voice_of(plain_str) is None)
check("voice_of(None) is None", voice_of(None) is None)
check("voice_of(42) is None", voice_of(42) is None)

s_normal = Said("Plain said", 100)
check("normal Said has at 100", s_normal.at == 100)
check("normal Said has voice None", s_normal.voice is None)
check("voice_of(normal Said) is None", voice_of(s_normal) is None)
check("stamp_of(normal Said) is 100", stamp_of(s_normal) == 100)

s_whisper = Said("Secret words", 101, voice="whisper")
check("whispered Said has at 101", s_whisper.at == 101)
check("whispered Said has voice 'whisper'", s_whisper.voice == "whisper")
check("voice_of(whispered Said) is 'whisper'", voice_of(s_whisper) == "whisper")
check("stamp_of(whispered Said) is 101", stamp_of(s_whisper) == 101)

# said() helper
s_said1 = said("Murmur", 102, voice="whisper")
check("said() with voice='whisper' sets voice", voice_of(s_said1) == "whisper")
check("said() with voice='whisper' sets stamp", stamp_of(s_said1) == 102)

s_said_copy = said(s_whisper, 103)
check("said(existing_said, new_at) preserves voice", voice_of(s_said_copy) == "whisper")
check("said(existing_said, new_at) updates stamp", stamp_of(s_said_copy) == 103)

# pickle / deepcopy round-trip preserves voice
s_pickled = pickle.loads(pickle.dumps(s_whisper))
check("pickle round-trip preserves voice", voice_of(s_pickled) == "whisper")
check("pickle round-trip preserves stamp", stamp_of(s_pickled) == 101)

s_copied = copy.deepcopy(s_whisper)
check("deepcopy preserves voice", voice_of(s_copied) == "whisper")
check("deepcopy preserves stamp", stamp_of(s_copied) == 101)


# ===========================================================================
# 2. Said voice survives carry()
# ===========================================================================
c_same = carry(s_whisper)
check("carry(s) preserves stamp", stamp_of(c_same) == 101)
check("carry(s) preserves voice", voice_of(c_same) == "whisper")

c_new = carry(s_whisper, "Transformed secret words")
check("carry(s, new_text) updates text", str(c_new) == "Transformed secret words")
check("carry(s, new_text) preserves stamp", stamp_of(c_new) == 101)
check("carry(s, new_text) preserves voice", voice_of(c_new) == "whisper")

c_plain = carry(plain_str)
check("carry(plain_str) stamp is None", stamp_of(c_plain) is None)
check("carry(plain_str) voice is None", voice_of(c_plain) is None)


# ===========================================================================
# 3. Said voice survives append() to Transcript
# ===========================================================================
t = Transcript()

# Stamped whispered line appended to Transcript
t.append(("Alice", s_whisper))
check("Transcript entry is 2-tuple", len(t[0]) == 2)
check("Transcript line speaker matches", t[0][0] == "Alice")
check("Transcript line Said stamp kept", stamp_of(t[0][1]) == 101)
check("Transcript line Said voice kept", voice_of(t[0][1]) == "whisper")

# Explicitly unstamped whispered line appended to Transcript
s_unstamped_whisper = Said("Unstamped whisper", None, voice="whisper")
t.append(("Bob", s_unstamped_whisper))
check("unstamped whispered Said stays unstamped on append", stamp_of(t[1][1]) is None)
check("unstamped whispered Said keeps voice on append", voice_of(t[1][1]) == "whisper")

# Plain string appended to Transcript gets stamped with current_abs and has no voice
t.append(("Carol", "Plain text"))
check("plain str appended has no voice", voice_of(t[2][1]) is None)
check("plain str appended is 2-tuple", len(t[2]) == 2)

# _fresh helper directly
f_item = _fresh(("Dan", s_whisper), 999)
check("_fresh returns 2-tuple", len(f_item) == 2)
check("_fresh does not re-stamp already-stamped Said", stamp_of(f_item[1]) == 101)
check("_fresh preserves Said voice", voice_of(f_item[1]) == "whisper")


# ===========================================================================
# 4. Copied-header guard strips both new header forms and existing forms
# ===========================================================================
GUARD_CASES = [
    # New form: Name (whispering, 10:32 PM): "text"
    ('Lucy of Westmarch (whispering, 10:32 PM): "Let the world burn."',
     "Let the world burn."),
    ('Ann (whispering, 10:32 PM): "Well met, my lord."',
     "Well met, my lord."),
    ('(whispering, 10:32 PM): "Well met, my lord."',
     "Well met, my lord."),
    ('(whispering, 10:32 PM) Well met.',
     "Well met."),

    # New form: Name (whispering): "text"
    ('Lucy of Westmarch (whispering): "Let the world burn."',
     "Let the world burn."),
    ('Ann (whispering): "Well met, my lord."',
     "Well met, my lord."),
    ('(whispering): "Well met, my lord."',
     "Well met, my lord."),
    ('(whispering): Well met.',
     "Well met."),
    ('(whispering) Well met.',
     "Well met."),

    # Existing standard form: Name (10:32 PM): "text"
    ('Ann (10:32 PM): "Well met, my lord."',
     "Well met, my lord."),
    ('(10:32 PM) Well met.',
     "Well met."),
    ('(9:05 AM): Well met.',
     "Well met."),
    ('Lady Aldgyth of Ely (10:32 PM): I come.',
     "I come."),

    # Day header combined with stamp
    ('— 12 February 1066 —\nAnn (whispering, 9:05 AM): "Hello."',
     "Hello."),
    ('— 12 February 1066 —\nAnn (whispering): "Hello."',
     "Hello."),
    ('— 12 February 1066 —\nAnn (9:05 AM): "Hello."',
     "Hello."),
    ('— 3 March 1066 — The roads are bad.',
     "The roads are bad."),

    # Non-header text that must NOT be stripped
    ("Aye, my lord.",
     "Aye, my lord."),
    ("She was whispering to him in the courtyard.",
     "She was whispering to him in the courtyard."),
    ("I heard a whispering behind the curtain.",
     "I heard a whispering behind the curtain."),
    ("We met by the well at ten, my lord.",
     "We met by the well at ten, my lord."),
    ("It has been a long day for all of us, my lord, since (10:32 PM).",
     "It has been a long day for all of us, my lord, since (10:32 PM)."),
    ("It was (whispering) that betrayed them.",
     "It was (whispering) that betrayed them."),
    ("It was 12 February 1066 when he came.",
     "It was 12 February 1066 when he came."),
    ('"Quoted, but no stamp."',
     '"Quoted, but no stamp."'),
    ("Ann: well met",
     "Ann: well met"),
    ("",
     ""),
]

# Test through db.when.strip_copied_stamp
gbad_when = []
for inp, expected in GUARD_CASES:
    out = strip_copied_stamp(inp)
    if out != expected:
        gbad_when.append((inp, out, expected))
check("when.strip_copied_stamp handles all guard cases",
      not gbad_when, str(gbad_when[:3]) if gbad_when else "")

# Test through main.strip_copied_stamp (the handler's helper)
gbad_main = []
for inp, expected in GUARD_CASES:
    out = main.strip_copied_stamp(inp)
    if out != expected:
        gbad_main.append((inp, out, expected))
check("main.strip_copied_stamp handles all guard cases",
      not gbad_main, str(gbad_main[:3]) if gbad_main else "")


# ===========================================================================
# render_line: the voice rides in the label; a normal line is unchanged
# ===========================================================================
_at = 14 * 60 + 37
check("render: whispered + stamped",
      when.render_line("Lucy", said("Let it be.", _at, voice="whisper"))
      == f'Lucy (whispering, {when.clock(_at)}): "Let it be."')
check("render: whispered, unstamped",
      when.render_line("Lucy", said("Let it be.", None, voice="whisper"))
      == 'Lucy (whispering): "Let it be."')
check("render: normal stamped line byte-identical",
      when.render_line("Lucy", said("Let it be.", _at))
      == f'Lucy ({when.clock(_at)}): "Let it be."')
check("render: whispered stage direction stands bare",
      when.render_line("Lucy", said("*She leans in.*", _at, voice="whisper"))
      == when.render_line("Lucy", said("*She leans in.*", _at)))
check("render: copied whispering header is cut by the guard",
      strip_copied_stamp(when.render_line("Lucy", said("Let it be.", _at, voice="whisper")))
      == "Let it be.")


# ===========================================================================
# Results summary
# ===========================================================================
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
