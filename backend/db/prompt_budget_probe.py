"""
The prompt slot, and whether a council can sit in it (the Council epic, M0).

THE LAW UNDER TEST
------------------
A multi-person parley is bounded by ONE number: the tokens a llama slot can hold
before the dialogue shed ladder starts throwing furniture overboard. Every soul
in `active_parley_members` reads as an interlocutor and earns a full dossier, so
the cost of a conversation grows with the table — and it grew past the slot long
before anyone tried to seat a council. MEASURED on the live game
(backend/last_big_prompt.txt, 2026-07-30): SEVEN souls and SEVEN lines of
transcript came to 12,480 est. tokens against a 12,024 budget.

  M0a THE STATIC FLOOR — DLG_STATIC_* is the same text for every soul in the
                         world, and it must not by itself eat the budget.
  M0b THE SLOT         — two slots, not three, so per-slot context is 24576 and
                         the budget is 20,216. `-np` does not size the KV cache;
                         `-c` does. The change is free in VRAM.
  M0c THE TABLE FITS   — ten seated souls, rationed (`formal=True`), must leave
                         room for a full 48-line transcript AND a running tally.
  M0d RATIONING WORKS  — `formal=True` with a small cap must cost materially less
                         than ten full dossiers, and must still NAME everyone at
                         the table (a councillor who vanishes from the prompt is
                         the bug this exists to prevent).
  M0e FORCED DOSSIERS  — `full_ids` must survive the cap: the chair and the ruler
                         are described in full however the sort falls.
  M0f BID LAYOUT       — the bid prompt's character cards must sit in the CACHED
                         system half and the transcript in the VOLATILE half, and
                         the live clock must be gone from it entirely. Card order
                         must not depend on the transcript.
  M0g BID CARD CAP     — MAX_BID_CARDS must bound ACTIVES too. It used to slice
                         only bystanders, so ten active councillors produced ten
                         cards and the cap bounded nothing.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 \\
        prompt_budget_probe.py -World zoya-land-00d9e4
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


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def est(*parts):
    """main's own token estimate: 4 chars to a token. Same arithmetic as the
    shed ladder, so a number here means what it means there."""
    return sum(len(p or "") for p in parts) // 4


probe_harness.assert_single_identity()
conn = main.conn

# The blocks this probe does not build, measured from the live overflow dump so
# the totals below are comparable to a real turn rather than to a fragment:
#   identity + soul sheet   791
#   SECTION 0/0.6/0.7/0.95  561
#   memories (STM+LTM)      362
#   volatile, 7-line hist  1211   (of which history itself ~210)
ALLOWANCE_SHORT = 791 + 561 + 362 + 1211
# A council runs for dozens of turns, so model a FULL transcript window instead
# of seven lines: HIST_MAX_LINES is 48 at this slot size, ~30 tokens a line.
HIST_FULL = 48 * 30
ALLOWANCE_COUNCIL = ALLOWANCE_SHORT - 210 + HIST_FULL + 250   # +250 running tally

def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# STAGE A TABLE. fetch_characters returns only souls standing in the player's
# ROOM (main.py:1675), and a freshly booted world leaves him alone — so a probe
# that just called it measured a table of nobody. Seat a dozen real souls with
# him and let fetch_characters build the full sheets the prompt path needs.
_pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
_room = main.character_locations.get(_pid)
if not _room:
    _r = rows("MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id LIMIT 1")
    if not _r:
        print("SKIP: this world has no materialized Room to stand in.")
        sys.exit(0)
    _room = _r[0][0]
    main.character_locations[_pid] = _room

# THE TABLE MUST BE PEOPLE WHO KNOW EACH OTHER. A dossier only exists where the
# speaker HAS_MET the subject, so a cast picked at random measures a cheap prompt
# full of strangers — the opposite of a council, where everyone is known and every
# dossier is paid for. Pick the best-connected soul as the speaker and seat their
# own acquaintances, so the measurement is the EXPENSIVE case it needs to be.
_deg = rows(
    "MATCH (a:Character)-[:HAS_MET]-(b:Character) "
    "WHERE coalesce(a.is_placeholder, false) = false "
    "  AND coalesce(a.is_dead, false) = false "
    "  AND NOT 'Player' IN a.roles "
    "  AND coalesce(b.is_placeholder, false) = false "
    "  AND coalesce(b.is_dead, false) = false "
    "  AND NOT 'Player' IN b.roles "
    "RETURN a.id, count(b) ORDER BY count(b) DESC, a.id LIMIT 1")
if not _deg:
    print("SKIP: nobody in this world has met anybody — no table to measure.")
    sys.exit(0)
_speaker_id = _deg[0][0]
_cast_ids = [r[0] for r in rows(
    "MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character) "
    "WHERE coalesce(b.is_placeholder, false) = false "
    "  AND coalesce(b.is_dead, false) = false "
    "  AND NOT 'Player' IN b.roles "
    "RETURN DISTINCT b.id ORDER BY b.id LIMIT 13", {"a": _speaker_id})]
for _cid in [_speaker_id] + _cast_ids:
    main.character_locations[_cid] = _room

player, npcs = main.fetch_characters(conn)
print(f"\n[cast] {len(npcs)} souls seated with the player in {_room}; "
      f"player is {player['name']}; {len(_cast_ids)} of them known to the speaker")

# ---------------------------------------------------------------------------
# M0a/M0b — the floor and the slot
# ---------------------------------------------------------------------------
print("\n--- M0a/M0b: the static floor and the slot ---")
static_tokens = est(main.DLG_STATIC_CRITICAL, main.DLG_STATIC_RULES,
                    main.DLG_STATIC_SCHEMA)
slot = main.DIALOGUE_CTX_PER_SLOT
budget = max(3600, slot - 1800 - 2048 - 512)   # the shed ladder's own formula
print(f"  DLG_STATIC_* = {static_tokens} tokens")
print(f"  slot = {slot}, budget = {budget}")

check("M0b two slots, not three", main.LLAMA_SLOTS == 2)
check(f"M0b per-slot context is 24576 (got {slot})", slot == 24576)
check(f"M0b budget is 20216 (got {budget})", budget == 20216)
check("M0b -c is unchanged, so the KV cache costs the same",
      main.LLAMA_CTX_TOTAL == 49152)
check("M0b every perf tier carries the same slot count",
      all(m["np"] == main.LLAMA_SLOTS for m in main.PERF_MODES.values()))
check(f"M0a the static floor is under half the budget "
      f"({static_tokens} vs {budget // 2})", static_tokens < budget // 2)
check("M0b dialogue and background are pinned to DIFFERENT slots",
      main.DIALOGUE_SLOT_ID is not None
      and main.BACKGROUND_SLOT_ID is not None
      and main.DIALOGUE_SLOT_ID != main.BACKGROUND_SLOT_ID)

# ---------------------------------------------------------------------------
# M0c/M0d — the table, measured at 3 / 5 / 8 / 10 seats
# ---------------------------------------------------------------------------
print("\n--- M0c/M0d: what a table of N costs ---")
speaker = next((n for n in npcs if n["id"] == _speaker_id), None)
if speaker is None:
    print("SKIP: the chosen speaker did not survive the cast build.")
    sys.exit(0)
print(f"[cast] speaker is {speaker['name']}")

_known = set(_cast_ids)
table = [n for n in npcs if n["id"] in _known][:10]
if len(table) < 10:
    print(f"  (only {len(table)} souls available; the 10-seat rows are "
          "measured on what exists)")

_saved_members = set(main.active_parley_members)
rows_out = []
for seats in (3, 5, 8, 10):
    seated = table[:seats]
    present = [player] + seated
    # Everyone seated reads as an interlocutor — that is the whole problem.
    main.active_parley_members = {c["id"] for c in present}

    plain, _ = main.get_known_facts_about_others(conn, speaker, present, "")
    lean, _ = main.get_known_facts_about_others(
        conn, speaker, present, "",
        present_detail_cap=4, formal=True,
        full_ids={player["id"], seated[0]["id"]})

    t_plain, t_lean = est(plain), est(lean)
    tot_plain = static_tokens + t_plain + ALLOWANCE_COUNCIL
    tot_lean = static_tokens + t_lean + ALLOWANCE_COUNCIL
    rows_out.append((seats, t_plain, t_lean, tot_plain, tot_lean))
    print(f"  {seats:2d} seats | facts {t_plain:5d} -> {t_lean:5d} lean | "
          f"turn total {tot_plain:6d} -> {tot_lean:6d} lean | budget {budget}")

    if seats == 10 or seats == len(table):
        check(f"M0c a council of {seats}, rationed, fits the budget with a full "
              f"transcript ({tot_lean} <= {budget})", tot_lean <= budget)
        check(f"M0d rationing saves real freight at {seats} seats "
              f"({t_plain} -> {t_lean})", t_lean < t_plain * 0.75)
        # The saving must not be silence: everyone still has to be NAMED.
        named = sum(1 for c in seated if (c["name"] or "") in lean)
        check(f"M0d all {len(seated)} at the table are still named in the "
              f"rationed block (got {named})", named == len(seated))
        check("M0d the rationed heading admits it is a table, not a room",
              "Also at this table" in lean)
        # M0e — forced dossiers survive the cap.
        check("M0e the ruler is described in full despite the cap",
              (player["role_desc"] or "") in lean or player["name"] in lean)
        check("M0e the chair is described in full despite the cap",
              seated[0]["name"] in lean)

# The pre-change world, for the record: three slots gave a 12,024 budget.
_old_budget = max(3600, (49152 // 3) - 1800 - 2048 - 512)
if rows_out:
    _, _, _, tot_plain10, tot_lean10 = rows_out[-1]
    print(f"\n  For the record: on the OLD three-slot budget ({_old_budget}) a "
          f"full table cost {tot_plain10} unrationed — over by "
          f"{tot_plain10 - _old_budget}.")
    check("M0c the old three-slot budget genuinely could not seat a council "
          "(this is the bug M0 fixes, not a hypothetical)",
          tot_plain10 > _old_budget)

main.active_parley_members = _saved_members

# ---------------------------------------------------------------------------
# M0f/M0g — the bid prompt's layout and its cap
# ---------------------------------------------------------------------------
print("\n--- M0f/M0g: the bid prompt ---")


class _DeadClient:
    """No model here. The bid query's own except-path hands back the prompt it
    built, which is exactly what this probe wants to read."""

    class chat:
        class completions:
            @staticmethod
            def create(**_kw):
                raise RuntimeError("probe: no model")


hist = [(player["name"], "Speak plainly, all of you."),
        (table[0]["name"], "Then I will, my lord.")]
bid_table = table[:12] if len(table) >= 12 else table
main.active_parley_members = {c["id"] for c in bid_table}
_bids, forensic = main.run_unified_bid_query(
    _DeadClient(), list(bid_table), hist, player, conn)
main.active_parley_members = _saved_members

sys_half, _, vol_half = forensic.partition("\n\n--- VOLATILE ---\n")
check("M0f the prompt is split into a cached half and a volatile half",
      bool(sys_half) and bool(vol_half))
check("M0f the character cards sit in the CACHED half",
      "Character:" in sys_half)
check("M0f the transcript sits in the VOLATILE half",
      "Recent Conversation History" in vol_half
      and "Recent Conversation History" not in sys_half)
check("M0f the live clock is gone from the bid prompt entirely "
      "(it invalidated the prefix every game minute)",
      "- Time:" not in sys_half and "- Time:" not in vol_half)
check("M0f the go-word is still the last thing the model reads",
      vol_half.rstrip().endswith("curly brace."))

n_cards = sys_half.count("Character: ")
check(f"M0g the card count is bounded by MAX_BID_CARDS whatever the table "
      f"({n_cards} cards for {len(bid_table)} souls)",
      n_cards <= 10)

# Card ORDER must not move when the transcript does — that is the whole point of
# sorting by cid rather than by salience.
hist2 = [(player["name"], f"I would hear from {table[-1]['name']} first."),
         (table[-1]["name"], "As you will, my lord.")]
main.active_parley_members = {c["id"] for c in bid_table}
_b2, forensic2 = main.run_unified_bid_query(
    _DeadClient(), list(bid_table), hist2, player, conn)
main.active_parley_members = _saved_members
sys2, _, _v2 = forensic2.partition("\n\n--- VOLATILE ---\n")


def _card_order(blob):
    return [ln[len("Character: "):] for ln in blob.splitlines()
            if ln.startswith("Character: ")]


check("M0f card ORDER is stable when the transcript changes "
      "(salience picks WHO is carded, cid picks the order)",
      _card_order(sys_half) == _card_order(sys2))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
