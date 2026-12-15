"""
Enrichment-failure probe — a thin soul must stay thin, not be branded.

THE BUG THIS PINS
-----------------
`generate_placeholder_character_on_demand` used to answer a failed LLM call by
writing a hardcoded sheet — "Weathered face with simple, calloused hands.",
"Coarse undyed wool tunic and linen trousers.", a stray-pig secret — and the same
SET stamped `is_placeholder = false`. One TRANSIENT outage (llama still loading, a
portrait drain holding the GPU, the 45 s timeout) therefore branded a soul for
good: every read of `is_placeholder` is a gate, nothing anywhere re-enriches a
soul that is no longer a placeholder, and the canned secret became their canon in
parley. A laundress in oldcastleholt read as server-generated because she was.

Now the failure RAISES and writes nothing. Nothing is persisted before the call
(trait_floor is pure; the single SET is the only write), so the soul is untouched
and the next contact tries again. Every call site already wraps this and declines
in fiction ("<name> nods a greeting and hurries on").

Pins:
  M1  the canned sheet is gone from the source (no new branding path)
  M2  a failed enrichment RAISES and leaves the soul thin and unwritten
  M3  the retry after the failure still works — the soul enriches properly
  M4  a failed enrichment does not write the canned strings anywhere

The LLM is never really called: `main.ai_client` is swapped for a stub, so this
runs with no model and cannot touch a live llama.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 enrichment_retry_probe.py -World zoya-land-00d9e4
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
# Nothing in this probe may reach a real model: the stub below is the only
# "LLM", and the live game may well have llama up on :8080.
os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402  — boots the world copy exactly as uvicorn would

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    # Detail on FAIL only: these details are worded as failure reasons, and
    # printing them under a PASS reads as though the check had failed.
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


CANNED = ("Weathered face with simple, calloused hands.",
          "Coarse undyed wool tunic and linen trousers.",
          "Once hid a stray pig to feed the family.",
          "A reserved commoner focusing on daily survival.")


# --- M1: the branding path is gone from the source ----------------------------
# Tested as the ASSIGNMENT form, not bare prose: the fix's own comment quotes the
# old strings to explain what it killed, and that must not read as a failure.
src = open(os.path.join(os.path.dirname(__file__), "..", "main.py"),
           encoding="utf-8").read()
for key, phrase in (("physical_description", CANNED[0]),
                    ("clothing", CANNED[1]),
                    ("secret", CANNED[2]),
                    ("personality_description", CANNED[3])):
    check(f"M1 no canned {key} assigned in main.py",
          f'"{key}": "{phrase}"' not in src,
          "still assigned as a fallback value")


# --- a thin soul who actually has somewhere to stand --------------------------
# The function returns early for a soul with no LOCATED_IN edge, so pick one
# that has one or there is nothing to test.
cand = rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode) "
    "WHERE coalesce(c.is_placeholder, false) = true "
    "RETURN c.id, c.name ORDER BY c.id LIMIT 1")
if not cand:
    print("no placeholder soul with a location in this world — cannot probe")
    sys.exit(2)
cid, cname = cand[0]
check(f"M0 found a thin soul to test: {cname} ({cid})", True)


def sheet_of(c):
    r = rows("MATCH (x:Character {id: $i}) RETURN coalesce(x.is_placeholder,false), "
             "x.physical_description, x.clothing", {"i": c})
    if not r:
        return None
    # The secrets are Deeds now (db/deeds.py): the fourth field is what the
    # one door reads, so "nothing was written" still covers the secret.
    from db import secret_store as _ss
    return tuple(r[0]) + (_ss.joined(_ss.read(main.conn, c)),)


before = sheet_of(cid)


class _Stub:
    """Stands in for main.ai_client. `boom` raises on use; otherwise it answers
    with a well-formed enrichment so the retry path can be exercised."""

    def __init__(self, boom=False, payload=None):
        self.boom, self.payload = boom, payload
        self.calls = 0
        outer = self

        class _Completions:
            def create(self, **kw):
                outer.calls += 1
                if outer.boom:
                    raise RuntimeError("llama is not answering (simulated outage)")

                class _M:
                    content = json.dumps(outer.payload)
                    reasoning_content = ""

                class _C:
                    message = _M()

                class _R:
                    choices = [_C()]

                if kw.get("stream"):
                    # the sheet call streams now (main._sheet_completion
                    # reads delta chunks): answer with one chunk
                    class _D:
                        content = _M.content
                        reasoning_content = ""

                    class _SC:
                        delta = _D()

                    class _Chunk:
                        choices = [_SC()]

                    class _Stream:
                        def __iter__(self):
                            return iter([_Chunk()])

                        def close(self):
                            pass

                    return _Stream()
                return _R()

        class _Chat:
            completions = _Completions()

        self.chat = _Chat()


real_client = main.ai_client

# --- M2: the outage leaves the soul thin and unwritten -------------------------
main.ai_client = _Stub(boom=True)
raised = False
try:
    main.generate_placeholder_character_on_demand(main.conn, cid)
except Exception as exc:
    raised = True
    why = str(exc)[:60]
check("M2 a failed enrichment RAISES (the caller may decline in fiction)",
      raised, "it returned normally — the caller cannot tell it failed")

after_fail = sheet_of(cid)
check("M2 the soul is STILL a placeholder (so the next contact retries)",
      bool(after_fail and after_fail[0]),
      f"is_placeholder={after_fail[0] if after_fail else '?'}")
check("M2 nothing was written to the sheet", after_fail == before,
      f"{before} -> {after_fail}")
for phrase in CANNED:
    check(f"M4 not branded: {phrase[:30]}...",
          phrase not in str(after_fail),
          "the canned sheet was written anyway")

# --- M3: the retry works ------------------------------------------------------
# THE MERGED SHAPE (§9, db/whole_soul.py): the lazy door asks for the outward
# sheet, the inner life and the soul's own memories in ONE call now, so the stub
# answers with all three. `voice` replaces `voice_profile` — the merged prompt
# asks for the field once and the writer copies it into the column.
good = {
    "goals": ["Keep the linen white"],
    "personality_description": "Brisk and unsentimental.",
    "physical_description": "Red-knuckled hands and a steady grey eye.",
    "clothing": "A faded blue kirtle, sleeves pinned back.",
    "secret": "She waters the ale.",
    "voice": "Flat and quick.",
    "likes": ["Clean linen", "A dry morning", "Ale that has not turned"],
    "dislikes": ["Mud", "Idle hands", "Being asked twice"],
    "wound": "Her mother died in a winter she cannot speak of.",
    "identity_question": "Is she anything more than the work she does?",
    "public_face": "Brisk, capable, no time for talk.",
    "private_face": "Frightened of being put out of the house.",
    "never_would": "She would never beg.",
    "reactions": {},
    "unravelling": {},
    "long_term_memories": [
        {"age_at": 14, "their_deed": "I carried the washing to the river alone.",
         "outcome": "The steward saw and gave me the linen after that.",
         "verdict": "It was the first thing that was mine to do.",
         "importance": 6},
    ],
}
main.ai_client = _Stub(payload=good)
retried = True
try:
    main.generate_placeholder_character_on_demand(main.conn, cid)
except Exception as exc:
    retried = False
    print(f"   retry raised: {exc}")
check("M3 the retry after a failure succeeds", retried)

after_ok = sheet_of(cid)
check("M3 the soul is now materialized", bool(after_ok and not after_ok[0]),
      f"is_placeholder={after_ok[0] if after_ok else '?'}")
check("M3 the real sheet landed", bool(after_ok) and after_ok[1] == good["physical_description"],
      f"physical_description={after_ok[1] if after_ok else '?'!r}")

# --- M5: ONE call now carries the inner life and the memories too --------------
check("M5 exactly ONE completion was spent on the whole soul",
      main.ai_client.calls == 1,
      f"the merged door asked the model {main.ai_client.calls} time(s)")

_soul_col = rows("MATCH (x:Character {id: $i}) RETURN coalesce(x.soul, '')",
                 {"i": cid})
_soul_txt = _soul_col[0][0] if _soul_col else ""
check("M5 the soul sheet was written by the same call",
      bool(_soul_txt) and good["wound"] in _soul_txt,
      f"c.soul={_soul_txt[:80]!r}")

_mem = rows("MATCH (x:Character {id: $i})-[:HAS_MEMORY]->(m:MemoryNode) "
            "RETURN m.subjective_summary ORDER BY m.id", {"i": cid})
check("M5 the memories were written by the same call", len(_mem) >= 1,
      f"{len(_mem)} memories on the graph")

main.ai_client = real_client

print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
