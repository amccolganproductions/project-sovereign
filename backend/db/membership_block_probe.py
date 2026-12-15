"""
Does the DIALOGUE prompt say where the conversation ends?

The bid prompt has had an ACTIVE/PASSIVE model all along. The dialogue prompt
never did: membership was read once as a hidden SORT key for the dossiers
(main.py, get_known_facts_about_others) and then thrown away. A bystander
arrived at the model looking exactly like a conversation partner — same body
line, often a full dossier — so the model was structurally invited to address
someone who had no standing to answer, and [invite <name>] went unused because
nothing had ever told it which souls were bystanders.

This probe asserts the block is really BUILT and really reaches the prompt:

  1. A member is named as being IN the conversation.
  2. A bystander in the same room is named as PRESENT BUT NOT PART OF IT.
  3. The bystander line names the remedy ([invite <name>]) — a boundary the
     model cannot act on is only half the fix.
  4. Nobody appears on both sides at once.

No LLM: this is prompt CONSTRUCTION, which is a calculation, not a judgement.

    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 membership_block_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would

from db import probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


probe_harness.assert_single_identity()
conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# STAGE A ROOM: the lord, a MEMBER, and a BYSTANDER — the exact shape the
# whole lane exists for.
_pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
_room = main.character_locations.get(_pid)
if not _room:
    _r = rows("MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id LIMIT 1")
    if not _r:
        print("SKIP: this world has no materialized Room to stand in.")
        sys.exit(0)
    _room = _r[0][0]
    main.character_locations[_pid] = _room

_souls = [c for c in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles RETURN c.id, c.name LIMIT 6")]
if len(_souls) < 3:
    print("SKIP: fewer than three souls to stage a member and a bystander.")
    sys.exit(0)

SPEAKER, SPK_NAME = _souls[0]
MEMBER, MEM_NAME = _souls[1]
BYSTANDER, BY_NAME = _souls[2]
for cid, _n in _souls[:3]:
    main.character_locations[cid] = _room
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
                 {"c": cid})
    try:
        main.ensure_has_met(conn, _pid, cid)
        main.ensure_has_met(conn, SPEAKER, cid)
    except Exception:
        pass

# The talk holds the lord, the speaker and the member. NOT the bystander.
main.active_parley_members = {_pid, SPEAKER, MEMBER}
main.pending_join_requests = set()

player, npcs = main.fetch_characters(conn)
all_chars = [player] + npcs
npc = next((n for n in npcs if n["id"] == SPEAKER), None)
if npc is None:
    print("SKIP: the staged speaker did not come back from fetch_characters.")
    sys.exit(0)

print(f"[probe] room {_room}\n  speaker: {SPK_NAME}\n  member:  {MEM_NAME}\n"
      f"  bystander: {BY_NAME}")

# Build a real turn's prompt. With SOVEREIGN_NO_LLM the call returns its
# fallback, but `full_prompt_for_log` is the prompt it WOULD have sent — which
# is precisely what is under test.
out = main.run_dialogue_generation(
    main.ai_client, npc, [(player["name"], "Well? Speak plainly.")],
    conn, all_chars)
prompt = out[9] or ""
if not prompt:
    print("SKIP: no prompt came back to inspect (NO_LLM shortcut).")
    sys.exit(0)

in_talk = "IN THIS CONVERSATION" in prompt
by_line = "PRESENT WITHIN EARSHOT" in prompt  # header reworded 2026-11-10 (prompt shortening)
seg_in = prompt.split("IN THIS CONVERSATION", 1)[-1].split("\n", 1)[0] \
    if in_talk else ""
seg_by = prompt.split("PRESENT WITHIN EARSHOT", 1)[-1].split("\n", 1)[0] \
    if by_line else ""

check("the prompt says who is IN the conversation", in_talk)
check("a member is named inside it", MEM_NAME.split()[0] in seg_in,
      f"{MEM_NAME!r} not in {seg_in[:120]!r}")
check("the prompt names the souls merely LISTENING", by_line)
check("the bystander is named there", BY_NAME.split()[0] in seg_by,
      f"{BY_NAME!r} not in {seg_by[:120]!r}")
check("the bystander is NOT also listed as in the talk",
      BY_NAME.split()[0] not in seg_in,
      f"{BY_NAME!r} appears on both sides")
# The remedy is the 'invite' ACT now (the deed channel, 2026-09-27): the
# model aims it by id; the bracket spelling is gone from the prompt.
check("the remedy is named where the boundary is drawn",
      "'invite' act" in seg_by,
      "a boundary the model cannot act on is only half the fix")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
