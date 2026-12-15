"""
deed_catalog_probe.py - the GOLDEN DIFF for "Past as Deeds" D0.

The deed-kind tables in db/deeds.py (KINDS, FAMILY_SEVERITY, GLAD_RULES,
SHAME_FAMILIES, DEATH_KINDS, CASE_KINDS, CRUEL_STATECRAFT, _FAMILY_WORDS) are
now DERIVED from db/deed_catalog.py. The GOLD_* literals below were captured
from the pre-refactor deeds.py; this probe asserts, kind by kind, that the
derived tables equal them exactly (contents AND type), that the catalogue
covers every kind, and that render_known gives the same line (or the same
silence) per kind as before.

Pure Python (a stub connection, no world is opened):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe deed_catalog_probe
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import deed_catalog  # noqa: E402
from db import deeds  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


# ---- GOLD: captured from the pre-refactor deeds.py -------------------------
GOLD_KINDS = {'theft': ('theft', 'theft'),
 'cheating': ('theft', 'theft'),
 'embezzlement': ('theft', 'embezzlement'),
 'debt_default': ('theft', 'debt_default'),
 'perjury': ('theft', 'perjury'),
 'bribery': ('theft', 'bribery'),
 'murder': ('violence', 'murder'),
 'poison': ('violence', 'poison'),
 'bite': ('violence', 'bite'),
 'assault': ('violence', 'assault'),
 'duel_slaying': ('violence', ''),
 'lawful_kill': ('violence', ''),
 'intimacy': ('intimacy', ''),
 'tenderness': ('intimacy', ''),
 'trespass': ('trespass', 'trespass'),
 'housebreak': ('trespass', 'housebreaking'),
 'concealment': ('concealment', ''),
 'declared_war': ('statecraft', ''),
 'prisoner_released': ('statecraft', ''),
 'prisoner_ransomed': ('statecraft', ''),
 'prisoner_executed': ('statecraft', ''),
 'prisoner_sacrificed': ('statecraft', ''),
 'prisoner_concubine': ('statecraft', ''),
 'prisoner_converted': ('statecraft', ''),
 'prisoner_tortured': ('statecraft', ''),
 'prisoner_price': ('statecraft', ''),
 'prisoner_banished': ('statecraft', ''),
 'prisoner_recruited': ('statecraft', ''),
 'escape_attempt': ('statecraft', ''),
 'officer_dismissed': ('statecraft', ''),
 'gift': ('favour', ''),
 'slander': ('tongue', 'slander'),   # CASES C1 (plan 4f.1): slander is pressable
 'brawl': ('violence', '')}

GOLD_FAMILY_SEVERITY = {'theft': 3,
 'violence': 6,
 'intimacy': 2,
 'trespass': 1,
 'concealment': 2,
 'statecraft': 0,
 'favour': 0,
 'tongue': 2}

GOLD_GLAD_RULES = {'murder': ('heir', 'victim_rivals'),
 'poison': ('heir', 'victim_rivals'),
 'duel_slaying': ('heir', 'victim_rivals'),
 'theft': ('doer_spouse',),
 'housebreak': ('doer_spouse',),
 'embezzlement': ('doer_spouse',),
 'slander': ('victim_rivals',)}

GOLD_SHAME_FAMILIES = ('theft', 'violence', 'concealment', 'tongue')

GOLD_DEATH_KINDS = {'slain': 'murder',
 'duel': 'duel_slaying',
 'slain_outlaw': 'lawful_kill',
 'execution': 'lawful_kill',
 'heresy': 'lawful_kill',
 'sacrifice': 'lawful_kill',
 'sacrificed': 'lawful_kill',
 'road': 'murder'}

GOLD_CASE_KINDS = {'theft': 'theft',
 'embezzlement': 'embezzlement',
 'debt_default': 'debt_default',
 'perjury': 'perjury',
 'bribery': 'bribery',
 'murder': 'murder',
 'poison': 'poison',
 'bite': 'bite',
 'assault': 'assault',
 'trespass': 'trespass',
 'housebreaking': 'housebreak',
 'slander': 'slander'}   # CASES C1

GOLD_CRUEL_STATECRAFT = ('prisoner_executed', 'prisoner_sacrificed', 'prisoner_tortured')

GOLD_FAMILY_WORDS = {'theft': ('steal',
           'stole',
           'theft',
           'thief',
           'thieves',
           'robb',
           'purse',
           'pilfer',
           'cutpurse',
           'embezzl',
           'bribe',
           'pledge',
           'debt'),
 'violence': ('murder',
              'kill',
              'slew',
              'slain',
              'slay',
              'struck',
              'strike',
              'assault',
              'beat',
              'stabb',
              'poison',
              'blood'),
 'intimacy': ('adulter',
              'fornicat',
              'incest',
              'affair',
              'cuckold',
              'harlot',
              'whore',
              'lover'),
 'trespass': ('trespass',
              'broke in',
              'break in',
              'housebreak',
              'pick the lock',
              'picked the lock')}



GOLD_RENDER_KNOWN = {'theft': 'You were told that N_a1 took what was not theirs from N_v1.',
 'cheating': 'You were told that N_a1 played at dice with loaded dice.',
 'embezzlement': 'You were told that N_a1 took what was not theirs from N_v1.',
 'debt_default': 'You were told that N_a1 let a pledged debt to N_v1 go unpaid.',
 'perjury': 'You were told that N_a1 swore falsely before the court.',
 'bribery': 'You were told that N_a1 offered coin to an officer to look away.',
 'murder': 'You were told that N_a1 killed N_v1.',
 'poison': 'You were told that N_a1 poisoned N_v1.',
 'bite': "You were told that N_a1 drank from N_v1's throat against their will.",
 'assault': 'You were told that N_a1 struck N_v1.',
 'duel_slaying': 'You were told that N_a1 killed N_v1 in a fight both had agreed to.',
 'lawful_kill': '',
 'intimacy': '',
 'tenderness': '',
 'trespass': 'You were told that N_a1 went somewhere unbidden.',
 'housebreak': 'You were told that N_a1 broke into a room.',
 'concealment': 'You were told that N_a1 holds a secret.',
 'declared_war': '',
 'prisoner_released': '',
 'prisoner_ransomed': '',
 'prisoner_executed': '',
 'prisoner_sacrificed': '',
 'prisoner_concubine': '',
 'prisoner_converted': '',
 'prisoner_tortured': '',
 'prisoner_price': '',
 'prisoner_banished': '',
 'prisoner_recruited': '',
 'escape_attempt': '',
 'officer_dismissed': '',
 'gift': '',
 'slander': 'You were told that N_a1 spread a false tale against N_v1.',   # CASES C5g-C6c: slander deliberately gained a render
 'brawl': ''}


class _Res:
    def has_next(self):
        return False


class _Conn:
    """Stub: every query returns no rows (no place, no items)."""
    def execute(self, q, p=None):
        return _Res()


def _render(kind):
    deed = {"id": "d_" + kind, "kind": kind, "victim_id": "v1", "place_id": "",
            "ref_id": "", "facts": []}
    return deeds.render_known(_Conn(), "kn", deed, "told", 0,
                              namer=lambda c: "N_" + c, inv=[("a1", "actor")])


TABLES = [
    ("KINDS", deeds.KINDS, GOLD_KINDS),
    ("FAMILY_SEVERITY", deeds.FAMILY_SEVERITY, GOLD_FAMILY_SEVERITY),
    ("GLAD_RULES", deeds.GLAD_RULES, GOLD_GLAD_RULES),
    ("SHAME_FAMILIES", deeds.SHAME_FAMILIES, GOLD_SHAME_FAMILIES),
    ("DEATH_KINDS", deeds.DEATH_KINDS, GOLD_DEATH_KINDS),
    ("CASE_KINDS", deeds.CASE_KINDS, GOLD_CASE_KINDS),
    ("CRUEL_STATECRAFT", deeds.CRUEL_STATECRAFT, GOLD_CRUEL_STATECRAFT),
    ("_FAMILY_WORDS", deeds._FAMILY_WORDS, GOLD_FAMILY_WORDS),
]

# Past as Deeds adds NEW kinds and families: the legacy part must equal the
# gold exactly; anything extra must be a declared new kind/family.
_NEWK = set(deed_catalog.NEW_KINDS)
_NEWF = {"life", "bond", "rite", "gathering", "service", "calamity", "witness", "lust"}


def _legacy(name, now, gold):
    if isinstance(gold, dict):
        if name == "KINDS":
            return {k: v for k, v in now.items() if k not in _NEWK}
        if name == "CASE_KINDS":
            return {k: v for k, v in now.items() if v not in _NEWK}
        if name in ("FAMILY_SEVERITY", "_FAMILY_WORDS"):
            return {k: v for k, v in now.items() if k not in _NEWF}
        return now
    if isinstance(gold, tuple):
        return tuple(x for x in now if x not in _NEWF)
    return now


for _name, _now, _gold in TABLES:
    _now = _legacy(_name, _now, _gold)
    check(f"A. {_name} equals its pre-refactor value (and type)",
          _now == _gold and type(_now) is type(_gold),
          f"{_name}: got {_now!r}")
    if isinstance(_gold, dict):
        for _k, _v in _gold.items():
            check(f"A. {_name}[{_k!r}] unchanged",
                  _k in _now and _now[_k] == _v and type(_now[_k]) is type(_v))
        check(f"A. {_name} has no extra keys", set(_now) == set(_gold))

check("B. CATALOG covers exactly the legacy kinds plus the declared new ones",
      set(deed_catalog.CATALOG) == set(GOLD_KINDS) | _NEWK
      and deed_catalog.LEGACY_KINDS == set(GOLD_KINDS))
check("B. new kinds never collide with legacy kinds", not (_NEWK & set(GOLD_KINDS)))
check("B. every new kind has roles, publicity, salience, a record line",
      all(deed_catalog.CATALOG[k].roles and deed_catalog.CATALOG[k].publicity
          in ("public", "private", "secret") and deed_catalog.CATALOG[k].salience > 0
          and deed_catalog.CATALOG[k].render_line for k in _NEWK))
check("B. concubine_taken is in NEW_KINDS with bond family, roles, and reactions",
      "concubine_taken" in _NEWK
      and deed_catalog.CATALOG["concubine_taken"].family == "bond"
      and deed_catalog.CATALOG["concubine_taken"].roles == ("lord", "concubine")
      and deed_catalog.CATALOG["concubine_taken"].publicity == "private"
      and deed_catalog.CATALOG["concubine_taken"].when == "both"
      and deed_catalog.CATALOG["concubine_taken"].subjects == ("concubine",)
      and deed_catalog.CATALOG["concubine_taken"].weigh == "bond"
      and deed_catalog.CATALOG["concubine_taken"].sides == "joy"
      and all(deed_catalog.CATALOG[k].when == "both"
              for k in ("knighting", "squire_service", "fosterage")))
for _k, (_fam, _crime) in GOLD_KINDS.items():
    _sp = deed_catalog.CATALOG[_k]
    check(f"B. {_k}: family/crime/shame/severity/words agree",
          _sp.kind == _k and _sp.family == _fam and _sp.crime_key == _crime
          and _sp.shame == (_fam in GOLD_SHAME_FAMILIES)
          and _sp.severity == GOLD_FAMILY_SEVERITY[_fam]
          and _sp.words == GOLD_FAMILY_WORDS.get(_fam, ())
          and _sp.cruel == (_k in GOLD_CRUEL_STATECRAFT)
          and _sp.glad == GOLD_GLAD_RULES.get(_k, ())
          and _sp.case == (GOLD_CASE_KINDS.get(_crime) == _k if _crime else False))
check("B. roles/stations/span/when stay neutral on every legacy kind",
      all(s.roles == () and s.stations == () and s.span == "instant"
          and s.when == "live" for s in deed_catalog.CATALOG.values()
          if s.kind in GOLD_KINDS))
GOLD_SAL = dict(murder=10, poison=10, duel_slaying=9, lawful_kill=8, declared_war=9,
                intimacy=8, prisoner_executed=9, prisoner_sacrificed=9,
                prisoner_tortured=8, prisoner_concubine=8, assault=7, bite=7,
                escape_attempt=6, perjury=6, theft=6, embezzlement=6,
                officer_dismissed=6, prisoner_ransomed=6, prisoner_banished=6,
                debt_default=5, bribery=5, slander=5, housebreak=5, tenderness=5,
                prisoner_released=5, prisoner_converted=5, prisoner_recruited=5,
                brawl=4, cheating=4, concealment=4, prisoner_price=4, gift=3,
                trespass=3)
check("B. every legacy kind carries the designed salience",
      all(deed_catalog.CATALOG[k].salience == v for k, v in GOLD_SAL.items())
      and set(GOLD_SAL) == set(GOLD_KINDS))
check("B. secret = intimacy/tenderness/concealment; public = the open statecraft kinds",
      {k for k in GOLD_KINDS if deed_catalog.CATALOG[k].publicity == "secret"}
      == {"intimacy", "tenderness", "concealment"}
      and {k for k in GOLD_KINDS if deed_catalog.CATALOG[k].publicity == "public"}
      == {"declared_war", "prisoner_executed", "lawful_kill", "officer_dismissed",
          "prisoner_released", "prisoner_ransomed", "prisoner_banished"}
      and all(deed_catalog.CATALOG[k].publicity for k in GOLD_KINDS))
check("B. every legacy kind has a record line opening on the year",
      all(alt.startswith("{year} · ")
          for k in GOLD_KINDS
          for alt in deed_catalog.CATALOG[k].render_line.split(" || ")))
check("B. every family a kind names is in FAMILIES",
      all(s.family in deed_catalog.FAMILIES
          for s in deed_catalog.CATALOG.values()))

for _k in GOLD_KINDS:
    _got = _render(_k)
    check(f"C. render_known({_k}) unchanged"
          + (" (non-empty)" if GOLD_RENDER_KNOWN[_k] else " (silent, as before)"),
          _got == GOLD_RENDER_KNOWN[_k], f"got {_got!r}")

finish()
