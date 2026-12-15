"""Probe: a claim about a soul's secret is tested MECHANICALLY, and can be false.

`secret_store.truth_of` is the one door a rumour is resolved by. It exists
because the thing that looked like it could do this job cannot:
`familiarity.provable("secret")` answers "does this soul hold ANY secret?", so
every false rumour about anyone carrying a secret resolved TRUE and a rumour
that could be found FALSE was not constructible.

So these checks are mostly about the ways a truth test can lie. In order of how
badly each would hurt:

  1. FALSITY EXISTS   — a wrong kind is not proven, which is the whole point.
  2. KINDLESS ENTRIES — a world forged before `kind` stores bare prose, and
                        `load` gives those kind=None. If those matched loosely
                        one legacy secret would make its holder guilty of
                        everything: provable()'s exact defect, reintroduced.
  3. THE PARTNER      — a named partner must match exactly, and a secret that
                        names NO partner does not satisfy a claim that names
                        one. Unproven is honest; a false positive convicts.
  4. THE INDEX        — it indexes `load(...)`, the same list `add_knower`
                        indexes, or the exposure door will mark the wrong
                        secret learned.
  5. THE FORGE        — the stored `kind` for a quiet secret is the domain KEY,
                        not the descriptive line of examples the prompt gets.
                        A kind holding a sentence is a kind no claim can name.

Pure and offline -- no world, no kuzu, no model, no server:
    backend\\.venv\\Scripts\\python.exe backend\\db\\secret_truth_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["SOVEREIGN_NO_LLM"] = "1"

from db import secret_store as ss  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if detail else ""))


LADY = "ch_lady"
REYNOLD = "ch_reynold"
GODWIN = "ch_godwin"

AFFAIR = {"text": "I have lain with Reynold since the spring.",
          "kind": "Adulterer", "with": REYNOLD, "since": "1064"}
DEBT = {"text": "I owe the smith four shillings and hide it from my husband.",
        "kind": "coin", "with": None, "since": None}


# --- 1. the claim that is true, and the claim that is false ------------------
one = [AFFAIR]
check("a true claim finds its secret", ss.truth_of(one, "Adulterer") == 0)
check("A FALSE CLAIM IS FALSE", ss.truth_of(one, "Murderer") is None,
      "the whole point: falsity must be constructible")
check("holding SOME secret does not make you guilty of another",
      ss.truth_of([DEBT], "Adulterer") is None,
      "this is what provable('secret') got wrong")


# --- 2. the kindless entry, and the kindless question ------------------------
legacy = ss.load("I keep a secret nobody wrote a kind for.")
check("a legacy prose secret loads with no kind", legacy[0]["kind"] is None)
check("...and is therefore proof of NOTHING",
      ss.truth_of(legacy, "Adulterer") is None
      and ss.truth_of(legacy, "Murderer") is None
      and ss.truth_of(legacy, "coin") is None)
check("a kindless QUESTION is not a question",
      ss.truth_of(one, None) is None and ss.truth_of(one, "") is None
      and ss.truth_of(one, "   ") is None)
check("an entry with a kind but no text is not a secret",
      ss.truth_of([{"text": "  ", "kind": "Adulterer"}], "Adulterer") is None)


# --- 3. the partner ----------------------------------------------------------
check("the right partner is proven", ss.truth_of(one, "Adulterer", REYNOLD) == 0)
check("THE WRONG PARTNER IS NOT",
      ss.truth_of(one, "Adulterer", GODWIN) is None,
      "she is an adulteress, but not with him")
check("no partner named = the partner is not part of the claim",
      ss.truth_of(one, "Adulterer", None) == 0)
check("a partnerless secret does NOT satisfy a claim that names one",
      ss.truth_of([{"text": "I lay with someone.", "kind": "Adulterer"}],
                  "Adulterer", REYNOLD) is None,
      "unproven is honest; a false positive convicts the innocent")
check("an empty partner reads as no partner named",
      ss.truth_of(one, "Adulterer", "") == 0
      and ss.truth_of(one, "Adulterer", "   ") == 0)


# --- 4. the index, and the order --------------------------------------------
many = [DEBT, AFFAIR]
check("the index points at the MATCH, not at the first secret",
      ss.truth_of(many, "Adulterer") == 1)
check("...and add_knower marks THAT one",
      ss.add_knower(many, ss.truth_of(many, "Adulterer"),
                    GODWIN)[1]["known_to"] == [GODWIN])
check("...leaving the other untouched",
      ss.add_knower(many, ss.truth_of(many, "Adulterer"),
                    GODWIN)[0]["known_to"] == [])
check("first match wins, in stored order",
      ss.truth_of([DEBT, dict(DEBT, text="a second debt")], "coin") == 0)
check("the index survives a round trip through the column",
      ss.truth_of(ss.load(ss.dump(many)), "Adulterer") == 1)


# --- kind comparison is a TOKEN comparison, never a reading ------------------
check("case does not matter", ss.truth_of(one, "adulterer") == 0)
check("edge whitespace does not matter", ss.truth_of(one, "  Adulterer ") == 0)
check("a kind is not matched by a substring of itself",
      ss.truth_of(one, "Adult") is None,
      "prose reading is exactly what this must never do")
check("kind_key is the one canonical form",
      ss.kind_key("  ADULTERER ") == ss.kind_key("adulterer") == "adulterer")
check("kind_key of nothing is nothing", ss.kind_key(None) == ss.kind_key("") == "")


# --- the graph door ----------------------------------------------------------
class _Res:
    def __init__(self, row):
        self._row, self._done = row, row is None

    def has_next(self):
        return not self._done

    def get_next(self):
        self._done = True
        return self._row


class _Conn:
    """The narrowest stand-in `secret_store.read` can run over. A soul's
    secrets are Deeds now (db/deeds.py), and this probe is offline by design
    (no kuzu), so the deed layer's `entries_of` is replaced below by a lookup
    in `souls`; the connection only has to answer (or, for _AngryConn,
    refuse) the one query that lookup makes. Everything above it --
    secret_store.read's normalisation and swallow, truth_of -- is the real
    code. (secret_deeds_probe runs the real graph.)"""

    def __init__(self, souls):
        self.souls = souls

    def execute(self, q, p=None):
        return _Res(None)


from db import deeds as _deeds  # noqa: E402

_SOULS = {LADY: ss.load(ss.dump([DEBT, AFFAIR]))}


def _entries_of(conn, cid):
    conn.execute("MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed)",
                 {"c": cid})
    return [dict(e) for e in _SOULS.get(cid, [])]


_deeds.entries_of = _entries_of
conn = _Conn(_SOULS)
check("secret_truth_of reads the soul and answers",
      ss.secret_truth_of(conn, LADY, "Adulterer", REYNOLD) == 1)
check("...and is false about the wrong partner",
      ss.secret_truth_of(conn, LADY, "Adulterer", GODWIN) is None)
check("a soul the graph has never heard of proves nothing",
      ss.secret_truth_of(conn, "ch_nobody", "Adulterer") is None)


class _AngryConn:
    def execute(self, q, p=None):
        raise RuntimeError("no such table")


check("a graph that raises is not a conviction",
      ss.secret_truth_of(_AngryConn(), LADY, "Adulterer") is None,
      "read() swallows and returns [] -- the test must not crash a parley")


# --- 5. the forge stores a kind a claim can NAME -----------------------------
from db.population_engine import (  # noqa: E402
    _SECRET_DOMAINS, _secret_domain_key_of, _secret_domain_of,
)

_cid = "ch_deadbeef"
_key = _secret_domain_key_of(_cid)
check("the dealt domain is a bare key", _key in _SECRET_DOMAINS, _key)
check("...and the descriptive line is still the one the prompt gets",
      _secret_domain_of(_cid) == _SECRET_DOMAINS[_key])
check("the draw is stable across calls",
      _secret_domain_key_of(_cid) == _key)
check("A DOMAIN KIND IS TESTABLE",
      ss.truth_of([{"text": "I owe the smith.", "kind": _key}], _key) == 0)
check("...which the descriptive line would not have been",
      ss.truth_of([{"text": "I owe the smith.",
                    "kind": _SECRET_DOMAINS[_key]}], _key) is None,
      "the bug this pins: a kind holding a sentence names nothing")


# --- what the forge actually STORES, end to end ------------------------------
# A soul is a stand-in, exactly as shared_secret_probe builds one: what is under
# test is which token _apply_enrichment writes into `kind`, not the model call.
from db import population_engine as pe  # noqa: E402


class _C:
    def __init__(self, cid, **kw):
        self.id, self.name, self.gender = cid, "Godwin", "Male"
        self.secret = ""
        self.secret_religion_id = None
        self.religion_id = "rel_norse"
        self.hidden_traits = []
        self.age = 30
        for k, v in kw.items():
            setattr(self, k, v)


_trait = _C("ch_trait", hidden_traits=["Adulterer"])
_trait.secret_partner = {"id": REYNOLD, "name": "Reynold", "since": "1064"}
pe._apply_enrichment(_trait, {"secret": "I have lain with Reynold since spring."})
check("a two-way trait secret is testable, partner and all",
      ss.truth_of(_trait.secret, "Adulterer", REYNOLD) == 0, str(_trait.secret))

_quiet = _C("ch_quiet")
pe._apply_enrichment(_quiet, {"secret": "I owe the smith four shillings."})
_quiet_kind = ss.load(_quiet.secret)[0]["kind"]
check("a quiet secret stores the bare domain KEY",
      _quiet_kind in _SECRET_DOMAINS, str(_quiet_kind))
check("...and is therefore testable",
      ss.truth_of(_quiet.secret, _quiet_kind) == 0)

# A HIDDEN FAITH IS THE SECRET, and it used to be the one scandal in the game
# no rumour could be tested against: neither branch gave it a kind, so it
# stored None and `truth_of` -- correctly -- refused every claim about it.
_faith = _C("ch_faith", secret_religion_id="rel_christianity_catholic")
pe._apply_enrichment(_faith, {"secret": "I keep the old rites when none can see."})
_faith_kind = ss.load(_faith.secret)[0]["kind"]
check("A HIDDEN FAITH IS A TESTABLE KIND",
      _faith_kind == "rel_christianity_catholic", str(_faith_kind))
check("...so a claim about the faith a soul hides can be proven",
      ss.truth_of(_faith.secret, "rel_christianity_catholic") == 0)
check("...and a claim naming the WRONG faith is false",
      ss.truth_of(_faith.secret, "rel_norse") is None)
_both = _C("ch_both", secret_religion_id="rel_norse",
           hidden_traits=["Adulterer"])
pe._apply_enrichment(_both, {"secret": "I have lain with another."})
check("a soul with BOTH keeps the trait as its kind",
      ss.load(_both.secret)[0]["kind"] == "Adulterer",
      str(ss.load(_both.secret)[0]["kind"]))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
