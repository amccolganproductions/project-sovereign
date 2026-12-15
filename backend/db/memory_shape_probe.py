"""
Headless memory-shape probe — Gemma's drifted enrichment JSON can't kill a forge.

mistralshire-b5a922 died at 96% ("Injecting Unified Turn 0 Memories") because
one enrichment batch returned a bare STRING inside edge_memories and the
injection loop called .get() on it — twenty minutes of forge lost to one
drifted item. Asserts:

  1. SANITIZER — llm_util.clean_memory_shapes normalises every observed drift
     in `long_term_memories`: strings inside the array, the whole field as a
     string/dict/int, summary, narrative and importance type drift. Since the
     clean cut of 2026-09-03 that array is the ONLY one it touches — world-gen
     writes no edge memories and no lord's recollection. compose_memory_beats
     is asserted in BOTH shapes: the_deed/perspective, and the old
     their_deed/outcome/verdict triple that saved worlds still hold.
  2. APPLY     — population_engine._apply_enrichment coerces string goals, and
     writes NO memories at all: the shared enrichment call returns
     character-sheet fields only, memories come from db/memory_gen.py.
  3. INJECTION — the exact expressions the injection passes run over the
     sanitized list without raising.

Pure python, no world, no kuzu, no LLM:
    backend\\.venv\\Scripts\\python.exe backend\\db\\memory_shape_probe.py
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from llm_util import clean_memory_shapes, compose_memory_beats  # noqa: E402
from db.population_engine import _apply_enrichment  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


# 1. The sanitizer, drift by drift -------------------------------------------
# Since the clean cut (2026-09-03) `long_term_memories` is the ONLY array the
# sanitizer knows: world-gen writes no edge memories and no lord's
# recollection, so edge_memories is left exactly as it arrived (untouched,
# unread) rather than normalised.
d = clean_memory_shapes({"long_term_memories": [
    {"summary": "A real memory.", "importance": 7},
    "Rivals with Robert Brook since the flood.",          # bare string (the killer)
    {"summary": "", "importance": 3},                     # empty summary
    {"summary": 42, "importance": "7"},                   # type drift both keys
    17,                                                   # junk item
]})
ltms = d["long_term_memories"]
check("well-formed ltm survives",
      any(m["summary"] == "A real memory." and m["importance"] == 7
          for m in ltms))
check("string ltm becomes a summary",
      any(m["summary"].startswith("Rivals with Robert Brook") for m in ltms))
check("all ltms are dicts with str summary + int importance",
      all(isinstance(m, dict) and isinstance(m["summary"], str) and
          type(m["importance"]) is int for m in ltms))
check("junk ltm dropped", len(ltms) == 4)
# The narrative is normalised but NEVER defaulted to the summary: the DB
# stores an empty one as NULL and every reader falls back to the summary, so
# a copy here would print the same sentence twice on the dossier.
check("narrative normalised to a string, never copied from the summary",
      all(m["narrative"] == "" for m in ltms))
d_narr = clean_memory_shapes({"long_term_memories": [
    {"summary": "A real memory.", "narrative": "  Five sentences. Of it.  ",
     "importance": 7}]})
check("a real narrative is kept and stripped",
      d_narr["long_term_memories"][0]["narrative"] == "Five sentences. Of it.")

d2 = clean_memory_shapes({"long_term_memories": "One lone string."})
check("whole-field string becomes one ltm",
      d2["long_term_memories"] == [{"summary": "One lone string.",
                                    "narrative": "", "importance": 5}])

d3 = clean_memory_shapes({"long_term_memories": 12})
check("non-list garbage empties cleanly", d3["long_term_memories"] == [])

d4 = clean_memory_shapes({})
check("missing key lands as an empty list", d4["long_term_memories"] == [])

d5 = clean_memory_shapes({"long_term_memories": [], "edge_memories": ["junk"]})
check("edge_memories is no longer the sanitizer's business",
      d5["edge_memories"] == ["junk"])

# The beat joiner is self-memories-only too: a lord_memory dict rides through
# untouched instead of being flattened into a joined string.
#
# THE OLD TRIPLE IS NOT A LEFTOVER. Saved worlds hold memories written as
# their_deed/outcome/verdict and the lazy on-demand door may still meet a model
# that answers in that shape, so both shapes are asserted here.
b = compose_memory_beats({
    "long_term_memories": [{"their_deed": "She sold the wool.",
                            "outcome": "The debt was cleared.",
                            "verdict": "It was worth it."}],
    "lord_memory": {"their_deed": "He watched."}})
check("the old triple still joins into one summary",
      b["long_term_memories"][0]["summary"] ==
      "She sold the wool. The debt was cleared. It was worth it.")
check("the old triple leaves no narrative behind",
      not b["long_term_memories"][0].get("narrative"))
check("lord_memory is never composed any more",
      b["lord_memory"] == {"their_deed": "He watched."})

# The shape since Long Memories 2.0: one happening written twice.
_deed = "I sold the last of the wool at the Martinmas fair."
_persp = ("The reeve came for the tally and I had nothing left to show him. "
          "My hands were black to the wrist from the dye. The debt to the "
          "manor was cleared by evening. My mother did not speak to me for a "
          "fortnight. It was worth the doing.")
b2 = compose_memory_beats({"long_term_memories": [
    {"age_at": 18, "the_deed": "  %s  " % _deed, "perspective": "  %s  " % _persp,
     "importance": 7}]})
check("the deed becomes the one-line summary",
      b2["long_term_memories"][0]["summary"] == _deed)
check("the perspective becomes the narrative",
      b2["long_term_memories"][0]["narrative"] == _persp)
check("the summary stays ONE sentence — every prompt reader depends on it",
      b2["long_term_memories"][0]["summary"].count(".") == 1)
b2 = clean_memory_shapes(b2)
check("the cleaner leaves both texts alone",
      b2["long_term_memories"][0]["summary"] == _deed and
      b2["long_term_memories"][0]["narrative"] == _persp)

# 2. _apply_enrichment end to end --------------------------------------------
# Memories are no longer part of this call's contract: a payload carrying them
# must leave the character sheet untouched by them (the dedicated per-soul call
# in db/memory_gen.py is the only writer, and runs the same sanitizer below).
char = types.SimpleNamespace(id="npc_x")
shadows = []
_apply_enrichment(char, {
    "goals": "A single string goal",
    "long_term_memories": ["I remember the flood.", {"summary": "The bad harvest."}],
    "referenced_characters": ["Old Tom"],
}, shadows)
check("goals string coerced to list", char.goals == ["A single string goal"])
check("enrichment attaches NO memories to the character",
      not hasattr(char, "long_term_memories") and not hasattr(char, "edge_memories"))

# 3. The exact injection expressions, over the sanitized list -----------------
mem = clean_memory_shapes({
    "long_term_memories": ["I remember the flood.", {"summary": "The bad harvest."}],
})
check("sanitized ltms all dicts", all(isinstance(m, dict) for m in mem["long_term_memories"]))
try:
    for m in mem["long_term_memories"]:
        if not isinstance(m, dict):
            continue
        str(m.get("summary") or "A past recollection.").replace('"', "'")
    check("injection expressions run clean",
          len(mem["long_term_memories"]) == 2)
except Exception as ex:
    check(f"injection expressions run clean (raised {ex})", False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
