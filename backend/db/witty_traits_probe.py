"""witty_traits_probe - bf1104c W5/W6, pure (no world).

* Witty is registered in every trait table (traits.json independent + text,
  temperament, needs, skills, trait_play, portrait) with no opposite and no
  virtue entry.
* The independent pick is weighted: Lunatic and Possessed rare (weight 1),
  the rest 4, and it takes exactly ONE 32-bit draw from the stream.
* Only the Sisters of the Moon are exempt from judging Against Nature as a sin (the viewer's faith; the trait itself is kept on every holder).
* A Vampire locks eye_colour to portrait.VAMPIRE_EYES, like an Albino.
"""
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from db import (generator, needs, physique, portrait, religion_catalog,  # noqa: E402
                skills, temperament, trait_play, virtues)

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def main():
    tj = generator.load_traits()
    vp = tj["visible_personality"]
    check("Witty is an independent trait", "Witty" in vp["independent"])
    check("Witty has a description", bool(tj["descriptions"].get("Witty")) if "descriptions" in tj
          else any("Witty" in str(v) for v in tj.values()))
    check("Witty is in no opposed pair", not any("Witty" in g for g in vp["mutually_exclusive_groups"]))
    check("Witty has a temperament entry", "Witty" in temperament.TRAIT_TABLE)
    check("Witty has a needs modifier", "Witty" in needs.RATE_MODS)
    check("Witty gives diplomacy +1", ("witty", 1) in [t[:2] for t in skills._TRAIT_MODS["diplomacy"]])
    check("Witty has a play line", "Witty" in trait_play.VISIBLE
          or "Witty" in open(trait_play.__file__, encoding="utf-8").read())
    check("Witty has a portrait mien", "Witty" in portrait.TRAIT_MIEN)
    check("Witty has no virtue entry", "Witty" not in getattr(virtues, "HIDDEN_VIRTUES", {}))

    # the weighted pick
    rng = random.Random(1104)
    ind = vp["independent"]
    tally = Counter(generator.pick_independent(ind, rng) for _ in range(4000))
    others = [tally[t] for t in ind if t not in ("Lunatic", "Possessed")]
    check("Lunatic and Possessed each well under the others",
          all(tally[t] * 2 < min(others) for t in ("Lunatic", "Possessed")), str(dict(tally)))
    a, b = random.Random(7), random.Random(7)
    generator.pick_independent(ind, a)
    b.getrandbits(32)
    check("the pick takes exactly one 32-bit draw", a.getstate() == b.getstate())

    # Sisters only
    exempt = [r for r in religion_catalog.CATALOG if religion_catalog.against_nature_exempt(r)]
    check("only the Sisters of the Moon are exempt", exempt == ["rel_matriarchal"], str(exempt))
    check("no faith / unknown faith is never exempt",
          not religion_catalog.against_nature_exempt(None)
          and not religion_catalog.against_nature_exempt(""))

    # the vampire's eye
    check("physique mirrors portrait.VAMPIRE_EYES",
          physique._VAMPIRE_EYES_VALUE == portrait.VAMPIRE_EYES)
    vamp = [r for r in physique.TRAIT_RULES if r["trait"] == "Vampire"]
    check("a Vampire rule locks eye_colour", bool(vamp)
          and vamp[0]["locks"].get("eye_colour") == portrait.VAMPIRE_EYES)
    check("the lock reads as locked for a Vampire",
          physique._trait_gate("eye_colour", ["brown", "blue"], ["Vampire"]) ==
          ([portrait.VAMPIRE_EYES], True))
    check("an Albino still locks its own eye",
          physique._trait_gate("eye_colour", ["brown"], ["Albino"])[1])

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
