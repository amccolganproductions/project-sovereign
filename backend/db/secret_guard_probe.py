"""Probe: the secretly-a-Christian trope cannot reach a soul the dice never
dealt a secret faith.

THE INCIDENT (wraithmoorwold, 2026-08-01)
-----------------------------------------
The player, a Slavic pagan, opened his own Whispers page and read that his great
secret was that he attended Mass in secret and hid his Catholic faith from his
pagan kin. He had no SECRETLY_FOLLOWS edge — nothing dealt it. Two other souls
in the same world had the same secret in different words.

_guard_secret existed precisely to stop this, and it passed all three through,
because it exempted any soul with a NON-EMPTY hidden_traits — and their traits
were Narcissist, Against Nature (then called Sodomite) and Sterile. None of the three has the faintest thing
to do with faith. The exemption was written for a Witch's rites; it was reading
as "most of the cast".

The three real secrets are pinned below verbatim. If any of them ever passes
again, this fails.

Pure and offline — no world, no model, no server:
    backend\\.venv\\Scripts\\python.exe backend\\db\\secret_guard_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from db.population_engine import _FAITH_TRAITS, _guard_secret  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""))


class Soul:
    def __init__(self, cid="c1", name="Soul", age=30, hidden=None, secret_faith=None):
        self.id, self.name, self.age = cid, name, age
        self.hidden_traits = list(hidden or [])
        self.secret_religion_id = secret_faith


def guarded(soul, secret):
    return _guard_secret(soul, secret)


def held(soul, secret):
    """True when the guard REPLACED the secret."""
    return guarded(soul, secret) != secret


# --- the three that actually shipped ---------------------------------------
LEAKS = [
    ("Count Leif of Grimstead", ["Narcissist"],
     "He secretly attends Mass in the early morning hours, keeping his Catholic "
     "faith hidden from his pagan kin to avoid scandal."),
    ("Leofric Thatcher", ["Against Nature"],
     "He practices the rites of the Christ in secret, kneeling in the dark of "
     "the woods to pray to a god his father would have whipped him for."),
    ("Joan Fletcher", ["Sterile"],
     "She prays to the Christ in secret, hiding her true devotion to the old "
     "gods from those around her."),
]
for i, (name, hidden, secret) in enumerate(LEAKS):
    soul = Soul(cid=f"leak{i}", name=name, hidden=hidden)
    check(f"the {hidden[0]} leak is caught ({name})", held(soul, secret))
    check(f"...and gets a plain human secret instead",
          "christ" not in guarded(soul, secret).lower())

# --- what the exemption was actually for -----------------------------------
for trait in sorted(_FAITH_TRAITS):
    soul = Soul(cid=f"t{trait}", hidden=[trait])
    kept = "She keeps the old rites at the crossroads and prays where no priest can see."
    check(f"a {trait}'s religious drama is kept", not held(soul, kept))

# --- a TWO-WAY secret has its own material and is never swapped -----------
# Earth 12 (2026-09-05): the player's dealt Incestuous secret — "I have shared
# my bed with Basilia, my sister, since the summer…" — tripped a faith word and
# was replaced with a stand-in about "the carter's wife", while IS_LOVER, the
# shared history and the sister's own memory all still named Basilia. A soul
# whose secret the dice already gave a second person to is exempt: the deed is
# fixed, and a stand-in that names nobody contradicts the graph.
paired = Soul(cid="pair", hidden=["Incestuous"])
paired.secret_partner = {"name": "Basilia", "id": "b", "trait": "Incestuous"}
check("a soul with a dealt secret partner keeps the secret, faith word or no",
      not held(paired, "I have shared my bed with Basilia, my sister, since the "
                       "summer the priest first came to the hall."))
unpaired = Soul(cid="unpair", hidden=["Incestuous"])
check("...but the same trait WITHOUT a partner is still guarded",
      held(unpaired, "I pray to the Christ in secret and hide it from my kin."))

# --- the dice's own dealings are always kept -------------------------------
dealt = Soul(cid="dealt", secret_faith="rel_catholic")
check("a DEALT secret faith is never touched",
      not held(dealt, "I keep the Mass in secret and pray to the Christ alone."))
dealt_and_trait = Soul(cid="d2", hidden=["Narcissist"], secret_faith="rel_catholic")
check("...even on a soul with an unrelated hidden trait",
      not held(dealt_and_trait, "I pray to the Christ where none can see me."))

# --- everything else the guard must NOT break ------------------------------
child = Soul(cid="kid", age=9)
check("a child keeps whatever innocence it wrote",
      not held(child, "I pray for a puppy every night and I have not told anyone."))

plain = Soul(cid="plain")
check("a secret with no faith in it is untouched",
      not held(plain, "I owe the miller more coin than I can repay this winter."))
check("an empty secret is left alone", guarded(plain, "") == "")

# Word-bounded: names and 'faithful' must not trip it (the original design).
check("a name like Godwin does not trip the guard",
      not held(plain, "I let Godwin take the blame for a thing I broke."))
check("'faithful' does not trip the guard",
      not held(plain, "I have not been faithful to my wife these three years."))

# The trope in its other clothes.
for variant in [
    "He is secretly a Christian and hides it from everyone.",
    "She was baptised in secret as a girl and has never told her husband.",
    "I pray to God each night though my people worship the old gods.",
    "He keeps a crucifix hidden beneath the floorboards of his hall.",
]:
    check(f"caught: {variant[:44]}...", held(Soul(cid=variant[:6]), variant))
    check(f"...also caught behind an unrelated hidden trait",
          held(Soul(cid=variant[:6] + "h", hidden=["Thief"]), variant))

# --- the words that are religion second and English first ------------------
# Every line below is a REAL secret from wraithmoorwold that the broadened
# pattern flagged on its first draft. All three are ordinary human business.
for name, hidden, secret in [
    ("Thora de Valerius", [],
     "I took game from the lord's wood one hard winter and never confessed it."),
    ("Cadell Carter", ["Embezzler", "Schizoid"],
     "I have been taking small amounts of silver from the tithe chest every "
     "month for five years. I keep the coins hidden beneath a floorboard."),
    ("A woman with kin", [],
     "I have not spoken to my sisters since our mother's burial, and I am the "
     "one who should write first."),
]:
    check(f"not flagged: {name}", not held(Soul(cid=name, hidden=hidden), secret),
          secret[:70])

# --- the stand-ins are EVENTS, not moods ----------------------------------
# They replaced fourteen fixed lines of poetry ("I have loved someone I may not
# have for years") that named nobody and dated nothing. A stand-in must now meet
# the same bar gen_style.SECRET_PARTICULARS sets for the model.
from db.population_engine import (  # noqa: E402
    _FALLBACK_TEMPLATES, _NUM_WORDS, _fallback_secret,
)

SAMPLE = []
for i in range(400):
    a = 13 + (i % 55)
    SAMPLE.append((a, _fallback_secret(
        Soul(cid=f"fb{i}", age=a, hidden=[]) if i % 2 else
        Soul(cid=f"fb{i}", age=a))))

# The guard must not object to its OWN output — it would churn a fallback into
# another fallback forever.
tripped = [s for _, s in SAMPLE if _guard_secret(Soul(cid="fb"), s) != s]
check("no stand-in trips the guard that wrote it", not tripped,
      f"{len(tripped)} of {len(SAMPLE)}: {tripped[:1]}")

check("no stand-in leaks an unfilled slot",
      not [s for _, s in SAMPLE if "{" in s or "}" in s])
check("no stand-in doubles an article ('the same the miller')",
      not [s for _, s in SAMPLE if "the the" in s or "the same the" in s])
check("no stand-in says '1 years'",
      not [s for _, s in SAMPLE if any(c.isdigit() for c in s)],
      "numbers must be spelled out")

# Specific: every one carries a time, and most carry a quantity or a person.
TIME = ("year", "years", "winter", "winters", "spring", "summer", "autumn",
        "decade", "months")
check("every stand-in dates itself",
      all(any(w in s for w in TIME) for _, s in SAMPLE))
QUANT = ("shilling", "penny", "pace", "half a dozen", "two ", "three ", "four ",
         "pounds")
check("most stand-ins carry a quantity or an amount",
      sum(any(w in s for w in QUANT) for _, s in SAMPLE) > len(SAMPLE) * 0.5)
check("stand-ins are sentences, not aphorisms",
      all(len(s) > 90 for _, s in SAMPLE),
      f"shortest {min(len(s) for _, s in SAMPLE)}")

# The age arithmetic: nobody confesses to a deed done before the template's own
# floor. "fourteen years ago" on a woman of 28 means she did it at fourteen.
_WORD_NUM = {w: i for i, w in enumerate(_NUM_WORDS) if w}
bad_age = []
for age, s in SAMPLE:
    for word, n in _WORD_NUM.items():
        if f"{word} years ago" in s and age - n < 12:
            bad_age.append((age, n, s[:60]))
check("no deed is dated before the soul was twelve", not bad_age,
      f"{bad_age[:2]}")

# Variety: a big world must not read the same fourteen lines over and over.
check("a large cast does not repeat itself",
      len({s for _, s in SAMPLE}) > len(SAMPLE) * 0.85,
      f"{len({s for _, s in SAMPLE})} distinct of {len(SAMPLE)}")
check("every template is reachable",
      len({s.split()[0] + s.split()[1] for _, s in SAMPLE}) >= 8)

# Deterministic per soul, as the dossier depends on.
check("the same soul always gets the same stand-in",
      _fallback_secret(Soul(cid="fixed", age=40))
      == _fallback_secret(Soul(cid="fixed", age=40)))

# --- the guard is stable: the same soul gets the same stand-in -------------
s = Soul(cid="stable", hidden=["Narcissist"])
bad = LEAKS[0][2]
check("the replacement is deterministic per soul",
      guarded(s, bad) == guarded(s, bad))
check("two different souls need not share one",
      len({guarded(Soul(cid=f"x{i}"), bad) for i in range(12)}) > 1)

# --- the PROFILE deals a secret faith only when the dice did ----------------
# religion_catalog.get("") falls back to Catholicism, so an empty id used to
# hand EVERY soul `secret_faith: Catholicism` and the two steering fields
# below it never fired (OPEN_ITEMS, 09-29; fixed 10-04).
from db.population_engine import _build_profile  # noqa: E402


class _Sheet:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def __getattr__(self, _k):
        return None


def _profile(secret_rel):
    ch = _Sheet(id="pagan1", name="Ulf", age=30, gender="Male",
                roles=["Courtier"], hidden_traits=[], traits=[],
                visible_traits=[], religion_id="rel_norse",
                secret_religion_id=secret_rel)
    return _build_profile({"char": ch, "role": "Courtier", "relation": None}, {})


_undealt = _profile(None)
check("an undealt soul's profile carries NO secret faith",
      "secret_faith" not in _undealt, repr(_undealt.get("secret_faith")))
check("...and carries the settled-faith field and a secret domain instead",
      bool(_undealt.get("faith_is_settled")) and bool(_undealt.get("secret_domain")))
_dealt_p = _profile("rel_catholic")
check("a dealt secret faith still rides the profile",
      _dealt_p.get("secret_faith") == "Catholicism", repr(_dealt_p.get("secret_faith")))

# --- a discovered trait reveals the secrets of ITS kind (plan E13) ----------
from db.secret_store import revealed_by  # noqa: E402

_LIST = [{"text": "I fathered a son on the miller's widow.", "kind": "Secret Child"},
         {"text": "I lay with my cousin.", "kind": "Incestuous"},
         {"text": "My eyes are failing.", "kind": "the body"}]
check("one discovered trait reveals that trait's secret only",
      revealed_by(_LIST, ["Secret Child"]) == "I fathered a son on the miller's widow.",
      revealed_by(_LIST, ["Secret Child"]))
check("two discovered traits reveal both, never the third",
      "cousin" in revealed_by(_LIST, ["Incestuous", "Secret Child"])
      and "eyes" not in revealed_by(_LIST, ["Incestuous", "Secret Child"]))
check("kinds compare case-blind", "cousin" in revealed_by(_LIST, ["incestuous"]))
check("a trait with no secret of its kind reveals nothing",
      revealed_by(_LIST, ["Murderer"]) == "")
check("an untyped prose secret (an old world) still reads whole",
      revealed_by("He poisoned his brother.", ["Murderer"]) == "He poisoned his brother.")
check("no secret, nothing to tell", revealed_by("", ["Murderer"]) == "")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
