"""
The warm pass, with a real voice behind it.

enrich_tier_probe runs under SOVEREIGN_NO_LLM and proves the warm pass writes
NOTHING when there is no model. This one proves the other half: point it at a
world where the liege's household was left thin, warm his keep, and the souls
come back WRITTEN — in one batched request per pair, at the right station.

THE LAW UNDER TEST
------------------
  L1 IT WRITES      — thin souls under the fort's roof come back non-placeholder
                      with real prose, goals and a secret.
  L2 THE BATCH      — (2026-10-05: MEASURED AND PRINTED, no longer a gate.) The
                      pass was meant to cost far fewer completions than souls.
                      Since the memory strip, materialize_cast's own docstring
                      says a warmed soul is ~3 short completions (the shared
                      sheet call amortised over its chunk, then its own soul
                      sheet, then its own memories), so "fewer completions
                      than souls" is no longer the design. This file used to
                      read `main._LLM_CALLS`, a counter that has never existed
                      in main.py (always None, and never compared to anything);
                      the count is now taken honestly by wrapping
                      `main.ai_client.chat.completions.create`.
  L3 STATION        — a noble is not dressed as a peasant. This is the failure
                      the old lazy door would have shipped the moment the
                      liege's mother stopped being enriched at genesis.
  L4 OWN MEMORIES   — (2026-10-05: was "KIN — a warmed soul's memories point at
                      their actual kin", i.e. HAS_MEMORY -> ABOUT_CHARACTER kin
                      edges. Commit 57803b0, the clean cut: "memory_gen writes a
                      soul's OWN memories and nothing else; _write_memory_node
                      keeps its about_id parameter but no caller passes one" —
                      the edges were removed ON PURPOSE, and no soul is given a
                      memory of another.) The law now: the warm pass writes the
                      souls' own memories (they gain some) and writes NO
                      ABOUT_CHARACTER edge for any of them.
  L5 NO REROLL      — enrichment writes prose AROUND the mechanical identity
                      (traits, body) and never re-rolls it.

Needs llama-server on :8080. Runs on a COPY (run_probe.ps1 makes one):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 \\
        enrich_warm_live_smoke.py -World <world_id>
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1.")
    sys.exit(2)
# The whole point is the LLM: never let a stale NO_LLM flag mute this one.
os.environ.pop("SOVEREIGN_NO_LLM", None)

import main  # noqa: E402
from db import enrichment_warm as ew  # noqa: E402

conn = main.conn
PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}{(' — ' + detail) if detail else ''}")


def rows(q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


# The keep with the most thin nobles in it — the liege's, in a fresh world.
best, best_n = None, 0
for (fid,) in rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id"):
    n = len(ew.thin_cast_of(conn, fid, limit=99))
    if n > best_n:
        best, best_n = fid, n
if not best:
    print("no fort with thin souls in it — nothing to warm")
    sys.exit(2)
name = rows("MATCH (l:LocationNode {id:$id}) RETURN l.name", {"id": best})[0][0]
cast = ew.thin_cast_of(conn, best, limit=8)
print(f"\nwarming {name} ({best}) — {len(cast)} of {best_n} thin souls\n")

before = {}
for cid in cast:
    r = rows("MATCH (c:Character {id:$id}) RETURN c.name, c.visible_traits, "
             "c.physique, coalesce(c.is_noble,false)", {"id": cid})[0]
    before[cid] = {"name": r[0], "traits": list(r[1] or []), "physique": r[2],
                   "noble": bool(r[3])}

def _memories_of(cid):
    """(all HAS_MEMORY memories, those with an ABOUT_CHARACTER edge)."""
    allm = rows("MATCH (a:Character {id:$id})-[:HAS_MEMORY]->(m:MemoryNode) "
                "RETURN count(m)", {"id": cid})[0][0]
    about = rows("MATCH (a:Character {id:$id})-[:HAS_MEMORY]->(m:MemoryNode)"
                 "-[:ABOUT_CHARACTER]->(t:Character) RETURN count(m)",
                 {"id": cid})[0][0]
    return int(allm), int(about)


mem_before = {cid: _memories_of(cid) for cid in cast}

# Count the completions the pass really makes. (`main._LLM_CALLS` never
# existed; every enrichment path calls main.ai_client, whose `create` the
# background-slot pin already wraps on the instance — wrap it once more.)
_llm_calls = {"n": 0}
_real_create = main.ai_client.chat.completions.create


def _counting_create(*a, **k):
    _llm_calls["n"] += 1
    return _real_create(*a, **k)


main.ai_client.chat.completions.create = _counting_create
try:
    written = main.materialize_cast(conn, cast, reason="live smoke")
finally:
    main.ai_client.chat.completions.create = _real_create

print("\n=== the laws ===")
check("the warm pass wrote souls", written > 0, f"wrote {written}")
print(f"  ....(L2, measured not gated: {_llm_calls['n']} completions for "
      f"{len(cast)} souls, {written} written)")

after = {}
for cid in cast:
    r = rows("MATCH (c:Character {id:$id}) RETURN c.name, "
             "coalesce(c.is_placeholder,false), c.personality_description, "
             "c.clothing, c.goals, c.id, c.visible_traits, c.physique",
             {"id": cid})[0]
    r = list(r)
    # [5] was c.secret; the secrets are Deeds now (db/deeds.py)
    from db import secret_store as _ss
    r[5] = _ss.joined(_ss.read(conn, cid))
    after[cid] = r

still_thin = [after[c][0] for c in cast if after[c][1]]
check("every warmed soul is no longer a placeholder", not still_thin,
      f"still thin: {still_thin}")
check("every warmed soul has real prose",
      all(len(after[c][2] or "") > 40 for c in cast),
      str([(after[c][0], len(after[c][2] or "")) for c in cast]))
check("every warmed soul has goals and a secret",
      all(after[c][4] and (after[c][5] or "").strip() for c in cast),
      str([(after[c][0], len(after[c][4] or []), len(after[c][5] or "")) for c in cast]))

# L3 — the failure the old commoner-only prompt would have shipped.
RAGS = re.compile(r"coarse|undyed|threadbare|patched|ragged|sackcloth|rough wool",
                  re.I)
nobles = [c for c in cast if before[c]["noble"]]
dressed_poorly = [(after[c][0], after[c][3]) for c in nobles
                  if RAGS.search(after[c][3] or "")]
check(f"no noble is dressed in rags ({len(nobles)} nobles warmed)",
      not dressed_poorly, str(dressed_poorly))

# L4 — a soul's OWN memories and nothing else (commit 57803b0, 2026-09-03: the
# clean cut). The old law here — warmed souls hold memories ABOUT their kin,
# HAS_MEMORY -> ABOUT_CHARACTER — was removed ON PURPOSE: no caller passes
# `about_id` to memory_gen._write_memory_node any more and no soul is given a
# memory of another. What is observable now: the pass gives them memories of
# their own, and writes no ABOUT_CHARACTER edge for any of them.
mem_after = {cid: _memories_of(cid) for cid in cast}
gained_own = [after[c][0] for c in cast
              if mem_after[c][0] > mem_before[c][0]]
check("the warm pass wrote the warmed souls memories of their own",
      bool(gained_own),
      str([(after[c][0], mem_before[c][0], mem_after[c][0]) for c in cast]))
new_about = [(after[c][0], mem_before[c][1], mem_after[c][1]) for c in cast
             if mem_after[c][1] > mem_before[c][1]]
check("...and gave none of them a memory ABOUT another (no kin edges)",
      not new_about, str(new_about))

# L5 — the dice are canon; prose is written AROUND them.
#
# Traits may be FILLED IN: a ruler minted by ensure_rulers carries none at all,
# and the trait floor ("no half-baked souls") deals them at enrichment. What
# must never happen is a soul who ALREADY had traits coming back with different
# ones — drama seeds and bonds already reference those. The body sheet is
# rolled deterministically at mint and must survive untouched either way.
changed_traits = [before[c]["name"] for c in cast
                  if before[c]["traits"]
                  and list(after[c][6] or []) != before[c]["traits"]]
check("no soul who already had traits had them re-rolled", not changed_traits,
      str(changed_traits))
filled = [before[c]["name"] for c in cast
          if not before[c]["traits"] and list(after[c][6] or [])]
if filled:
    print(f"  ....(traits dealt to {len(filled)} soul(s) minted without any: "
          f"{filled[:4]})")
moved_body = [before[c]["name"] for c in cast
              if (after[c][7] or "") != (before[c]["physique"] or "")]
check("no warmed soul had their body sheet re-rolled", not moved_body,
      str(moved_body))

for cid in cast[:3]:
    print(f"\n  --- {after[cid][0]} ---")
    print(f"      dress : {(after[cid][3] or '')[:150]}")
    print(f"      person: {(after[cid][2] or '')[:200]}")

print("\n" + "=" * 66)
print(f"warm live smoke: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
