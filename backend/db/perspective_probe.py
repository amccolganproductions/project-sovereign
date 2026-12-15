"""
Perspective probe — selftest the perspective swap detector.

Self-contained probe, no DB or world copy required.
Asserts that speech_addresses_self correctly detects vocative addresses
to the speaker's own name or station while ignoring legitimate reported speech
and addresses to other characters.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db.perspective_guard import speech_addresses_self, thought_names_self

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


# 1. Known-bad shapes (perspective swapped / self-vocative — MUST flag)
check("flag: Rainald speaking 'Rainald, see to the hall'",
      speech_addresses_self("Rainald, see to the hall", "Rainald") is True)

check("flag: Ivar speaking 'my lord Ivar,'",
      speech_addresses_self("my lord Ivar,", "Ivar") is True)

check("flag: styled name Count Ivar of York speaking 'my lord Ivar, what news?'",
      speech_addresses_self("my lord Ivar, what news?", "Count Ivar of York") is True)

check("flag: Rainald speaking 'Lord Rainald, attend me.'",
      speech_addresses_self("Lord Rainald, attend me.", "Rainald") is True)

check("flag: Rainald speaking 'See to the horses, Rainald.' (comma-bounded at end)",
      speech_addresses_self("See to the horses, Rainald.", "Rainald") is True)

check("flag: Rainald speaking 'Why, Rainald, you speak well.' (comma-bounded mid-sentence)",
      speech_addresses_self("Why, Rainald, you speak well.", "Rainald") is True)

check("flag: Rainald speaking 'Indeed, my lord Rainald, that cannot be.'",
      speech_addresses_self("Indeed, my lord Rainald, that cannot be.", "Rainald") is True)

check("flag: Page speaking 'Page, fetch the wine.' (sentence-initial station)",
      speech_addresses_self("Page, fetch the wine.", "Rainald", "Page") is True)

check("flag: vocative after narration beat '*turns to the door* Rainald, make haste.'",
      speech_addresses_self("*turns to the door* Rainald, make haste.", "Rainald") is True)

check("flag: sentence-initial exclamation 'Rainald! Where is the wine?'",
      speech_addresses_self("Rainald! Where is the wine?", "Rainald") is True)


# 2. Known-good shapes (legitimate speech — must NOT flag)
check("no-flag: page speaking 'Be quick with your duties, boy'",
      speech_addresses_self("Be quick with your duties, boy", "Rainald", "Page") is False)

check("no-flag: Ivar addressing OTHER by name 'Rainald, see to the hall'",
      speech_addresses_self("Rainald, see to the hall", "Ivar") is False)

check("no-flag: speaker's name inside double-quoted reported speech",
      speech_addresses_self('The King said, "Rainald, see to the hall."', "Rainald") is False)

check("no-flag: speaker's name in leading double quotes",
      speech_addresses_self('"my lord Ivar," whispered the messenger.', "Ivar") is False)

check("no-flag: station mentioned as non-vocative subject 'The page has fetched the wine.'",
      speech_addresses_self("The page has fetched the wine.", "Rainald", "Page") is False)

check("no-flag: name mentioned as non-vocative prepositional object 'I spoke with Rainald yesterday.'",
      speech_addresses_self("I spoke with Rainald yesterday.", "Rainald") is False)

check("no-flag: name as non-vocative subject 'Rainald and I went to the solar.'",
      speech_addresses_self("Rainald and I went to the solar.", "Rainald") is False)

check("no-flag: empty speech",
      speech_addresses_self("", "Rainald") is False)

check("no-flag: empty speaker name",
      speech_addresses_self("Hello there.", "") is False)

# 10-13: four honest answers to "What is your name?" were left unvoiced.
_AEL = "Lady Aelfthryth Fletcher"
for _line in ("Aelfthryth, m'lord. Fletcher is my name.",
              "Aelfthryth, my lord. Fletcher is my surname.",
              "Aelfthryth, my lord.",
              "Aelfthryth, m'lord.",
              "Aelfthryth.",
              "Aelfthryth, your grace, of the Fletchers."):
    check(f"no-flag: self-introduction {_line!r}",
          speech_addresses_self(_line, _AEL, "lady-in-waiting") is False)

check("flag: name, honorific, then an order 'Aelfthryth, my lord bids you come.'",
      speech_addresses_self("Aelfthryth, my lord bids you come.", _AEL) is True)

check("no-flag: thought about 'the Lady' by a styled Lady",
      thought_names_self("I must attend the Lady before the bell.", _AEL) is False)
check("no-flag: a count's thought about 'the Count' he speaks to",
      thought_names_self("The Count watches me closely.", "Count Ivar of York") is False)
for _th in ("I am Orm, son of Odo, though I am but a page to Lord Hugh.",
            "I am just Orm. Just a page.",
            "He wants my name. My name is Orm and I'll say it plainly.",
            "I'll say \"Orm, m'lord\" and keep my eyes down."):
    check(f"no-flag: first-person self-naming thought {_th!r}",
          thought_names_self(_th, "Orm Smith") is False)
check("flag: thought ABOUT the speaker 'Orm looks pale and frightened.'",
      thought_names_self("Orm looks pale and frightened.", "Orm Smith") is True)

check("flag: thought naming the speaker's own given name",
      thought_names_self("Aelfthryth must keep her head down.", _AEL) is True)


print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
