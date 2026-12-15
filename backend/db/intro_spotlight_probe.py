"""Probe: the spotlight prose is written ONCE PER WORLD, not once per session.

_spotlight_cache is per-process, so a backend restart used to re-pay for all
twelve narrations — the same work, at the same bad moment (the intro opening),
every session forever. They are frozen into the intro payload beside the
chronicle instead, and seeded back on the next open.

Deliberately NOT done during world-gen: that would buy the seconds back by
making every player wait longer at the progress bar, including the ones who
never click into a kin slide.

If this round trip breaks, the failure is SILENT — the game just quietly writes
them all again.

Pure and offline — no world, no model, no server:
    backend\\.venv\\Scripts\\python.exe backend\\db\\intro_spotlight_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["SOVEREIGN_NO_LLM"] = "1"

import player_api as pa  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""))



# THE SHIPPED WRITER PENS THE LORD'S OWN PAGE ALONE (user, 2026-10-19). This
# probe tests the writer's machinery (order, caching, failure), which is the
# same for every aspect, so it widens the set; the shipped default is pinned here.
check("the shipped writer pens only the lord's own page",
      pa._SPOTLIGHT_ASPECTS == ("self",), repr(pa._SPOTLIGHT_ASPECTS))
check("a soul's page is not wanted by the shipped writer",
      [w[0] for w in pa._spotlight_wanted({"slides": [
          {"key": "you", "char_id": "pid1", "self": True},
          {"key": "spotlight:a", "char_id": "a", "kin": True}]})] == ["pid1|self"])
pa._SPOTLIGHT_ASPECTS = ("self", "kin", "council", "bond")

SLIDES = [
    {"key": "realm", "heading": "The Realm"},                      # no soul
    {"key": "you", "char_id": "pid1", "self": True, "kin": True},  # the lord
    {"key": "spotlight:a", "char_id": "a", "kin": True},           # kin
    {"key": "spotlight:b", "char_id": "b", "kin": False},          # officer
    {"key": "spotlight:a2", "char_id": "a", "kin": True},          # SAME key twice
    {"key": "spotlight:b2", "char_id": "b", "kin": True},          # b again, as KIN
]

# The stand-in world: one intro payload the fakes read and write.
STORE = {"slides": SLIDES}
pa._load_intro = lambda: STORE
pa._save_intro = lambda payload: STORE.update(payload)
pa._player = lambda: ("pid1",)

written = []
pa._spotlight_llm_facts = lambda cid, pid, aspect="kin": f"FACTS {cid} {aspect}"
pa._spotlight_self_facts = lambda pid: "FACTS self"


def fake_prose(facts, aspect="kin"):
    written.append(facts)
    return f"prose<{facts}>"


pa._generate_spotlight_body = fake_prose

def settled():
    """The endpoint is NON-BLOCKING now (2026-10-10): it starts the background
    writer and reports. Ask, wait out the writer, ask again - the second answer
    is the finished one."""
    pa.player_intro_spotlights_batch()
    pa.spotlight_writer_join(10)
    return pa.player_intro_spotlights_batch()


# --- first open of the world: it must write, and freeze what it wrote ------
out = settled()
check("every distinct soul+aspect is served", len(out["bodies"]) == 4,
      f"{sorted(out['bodies'])}")
check("a repeated slide is not written twice", len(written) == 4, f"{written}")
check("the lord rides under the 'self' aspect", "pid1|self" in out["bodies"])
check("a kin-officer's two aspects are two keys",
      "b|council" in out["bodies"] and "b|kin" in out["bodies"],
      f"{sorted(out['bodies'])}")
check("a slide with no soul is skipped",
      not any(k.startswith("realm") for k in out["bodies"]))
check("what was written is frozen into the chronicle",
      len(STORE.get("spotlight_bodies") or {}) == 4,
      f"{sorted(STORE.get('spotlight_bodies') or {})}")

# --- a NEW session: cold cache, but the payload remembers -----------------
pa._spotlight_cache.clear()
written.clear()


def exploding(*a, **k):
    raise AssertionError("a new session regenerated prose the world already had")


pa._spotlight_llm_facts = exploding
pa._spotlight_self_facts = exploding
pa._generate_spotlight_body = exploding

out2 = pa.player_intro_spotlights_batch()
check("a fresh session has nothing pending", not out2["pending"] and not out2["failed"])
check("a fresh session serves all four from the frozen chronicle",
      len(out2["bodies"]) == 4)
check("...and generates nothing at all", not written)
check("...with the same prose as before",
      out2["bodies"]["b|council"] == out["bodies"]["b|council"])

# --- a soul the first pass missed is still written later -------------------
pa._spotlight_cache.clear()
STORE["spotlight_bodies"] = {k: v for k, v in STORE["spotlight_bodies"].items()
                             if k != "a|kin"}
pa._spotlight_llm_facts = lambda cid, pid, aspect="kin": f"FACTS {cid} {aspect}"
pa._spotlight_self_facts = lambda pid: "FACTS self"
pa._generate_spotlight_body = fake_prose
out3 = settled()
check("a soul the earlier pass missed is written on open",
      out3["bodies"]["a|kin"] == "prose<FACTS a kin>",
      repr(out3["bodies"].get("a|kin")))
check("...and ONLY that one is written", len(written) == 1, f"{written}")
check("...without disturbing the frozen ones",
      out3["bodies"]["b|council"] == out["bodies"]["b|council"])

# --- an empty body must never be frozen or cached -------------------------
pa._spotlight_cache.clear()
STORE["spotlight_bodies"] = {}
pa._generate_spotlight_body = lambda facts, aspect="kin": None
pa._spot_attempts.clear()
settled()          # try 1 (all fail), then the request retries them (try 2) ...
pa.spotlight_writer_join(10)
out4 = pa.player_intro_spotlights_batch()   # ... and now they are spent
# the first pass failed every slide once; the second request retried them once
# more; only now are they FAILED rather than pending
check("a failed narration is reported failed, not served", "a|kin" in out4["failed"]
      and "a|kin" not in out4["bodies"], repr(out4))
check("...and is not pending", "a|kin" not in out4["pending"])
check("...is never cached", not pa._spotlight_cache)
check("...and is never frozen", not STORE.get("spotlight_bodies"))

# --- triplets are not twins in prose (2026-10-04) --------------------------
# _twin_of used to return the FIRST same-dob sibling, so with three born
# together the kin line named one of the other two and called them twins.
import datetime as _dt

_DOB = {"pid1": _dt.date(1036, 7, 7), "t1": _dt.date(1040, 3, 1),
        "t2": _dt.date(1040, 3, 1), "t3": _dt.date(1031, 1, 1),
        "x1": _dt.date(1038, 5, 5)}
_NAME = {"pid1": "Lord", "t1": "Hilda", "t2": "Ingrid", "t3": "Greta",
         "x1": "Osric"}


def _fake_one(q, params=None):
    cid = (params or {}).get("id")
    if "RETURN c.dob, c.name" in q:
        return (_DOB[cid], _NAME[cid])
    if "RETURN c.dob" in q:
        return (_DOB[cid],)
    return None


def _fam(sibs):
    return lambda pid: {"Sibling": [(c, _NAME[c]) for c in sibs], "Child": []}


def _body():
    return pa._spotlight_kin_body("t1", "Hilda", "Sibling", "pid1", False, False, "x")


_saved = (pa._family_of, pa._one, pa._intro_age, pa._intro_traits)
pa._one = _fake_one
pa._intro_age = lambda cid: None
pa._intro_traits = lambda cid: []
try:
    # a pair of twins (neither the lord): unchanged, byte for byte
    pa._family_of = _fam(["t1", "t2", "x1"])
    names, pl = pa._twin_of("pid1", "t1")
    check("two born together: one mate named, the lord not among them",
          names == ["Ingrid"] and pl is False, repr((names, pl)))
    check("twin line is byte-identical",
          "Hilda is a twin, born the same day as Ingrid." in _body(), _body())
    # a twin of the LORD: unchanged
    _DOB["t1"] = _dt.date(1036, 7, 7)
    names, pl = pa._twin_of("pid1", "t1")
    check("lord's own twin line is byte-identical",
          names == [] and pl is True
          and "You two came into the world together — twins, born on one day." in _body(),
          _body())
    # triplets, none the lord
    _DOB["t1"] = _DOB["t2"] = _DOB["t3"] = _dt.date(1040, 3, 1)
    pa._family_of = _fam(["t1", "t2", "t3", "x1"])
    names, pl = pa._twin_of("pid1", "t1")
    check("triplets: BOTH other mates are returned",
          names == ["Ingrid", "Greta"] and not pl, repr(names))
    check("triplets are said as triplets, naming both",
          "Hilda is one of triplets, born the same day as Ingrid and Greta." in _body()
          and "is a twin" not in _body(), _body())
    # triplets with the lord one of them
    _DOB["t1"] = _DOB["t2"] = _DOB["pid1"] = _dt.date(1040, 3, 1)
    _DOB["t3"] = _dt.date(1031, 1, 1)
    pa._family_of = _fam(["t1", "t2", "x1"])
    names, pl = pa._twin_of("pid1", "t1")
    check("the lord among triplets: 'you' and the other sibling named",
          names == ["Ingrid"] and pl is True
          and "Hilda is one of triplets, born the same day as you and Ingrid." in _body(),
          _body())
    # quadruplets, generic wording
    _DOB["t3"] = _dt.date(1040, 3, 1)
    pa._family_of = _fam(["t1", "t2", "t3"])
    names, pl = pa._twin_of("pid1", "t1")
    check("quadruplets: the generic form",
          pa._litter_phrase(names, pl) == ("quadruplets", "you, Ingrid and Greta"),
          repr(pa._litter_phrase(names, pl)))
    check("a pair is no litter phrase",
          pa._litter_phrase(["A"], False) is None and pa._litter_phrase([], True) is None)
    # no shared birth at all
    pa._family_of = _fam(["x1"])
    check("no shared birth: nothing", pa._twin_of("pid1", "x1") == ([], False))
finally:
    pa._family_of, pa._one, pa._intro_age, pa._intro_traits = _saved

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
