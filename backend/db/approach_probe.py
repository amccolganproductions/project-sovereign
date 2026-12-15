"""
Approach-lifecycle probe — a delivered walk-up is SPENT, not re-armed.

THE TRAP THIS PINS
------------------
An NPC's staged approach ("Miles approaches, seeking a word") opened a parley
— and nothing marked the beat consumed. `_live_approaches` kept the record,
the EventNode stayed 'scheduled', and 240 real seconds later
`expire_stale_approaches` told the seeker, falsely, "I waited, but the moment
never came; I'll try again when I can." — after he had already delivered. His
next idle turn re-sought the lord and the same news was delivered twice.

The fix has two halves, both pinned here:

  * The walk-in consumption path in main.py now calls
    `consume_pending_approach` the moment the parley opens on the beat, so
    the expiry sweep finds nothing to lie about.
  * `on_parley_exit(boost=False)` — the settle/farewell close gates the
    boomerang (no re-knock for NO_SEEK_LORD_MIN game-minutes) WITHOUT
    front-of-queueing a soul who never walked out with intent.

Section 4 pins the souls-who-speak addition: the close also RECORDS itself
(`last_parley` — how it ended and with whom), because the decide prompt read
the memories of a talk and was never told the soul had just come from one.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 approach_probe.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402  — boots the world copy as uvicorn would
from db import probe_fixtures  # noqa: E402
from db import idle_engine as ie   # noqa: E402
from db import drama_engine as de  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


CID = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
           "AND NOT 'Player' IN c.roles RETURN c.id LIMIT 1")[0][0]


def _mint_beat(ev_id):
    probe_fixtures.create_cypher(main.conn, 
        "CREATE (e:EventNode {id: $id, state: 'scheduled', "
        "template_key: 'approach_beat'})", {"id": ev_id})
    ie._live_approaches[ev_id] = {
        "cid": CID, "deadline": time.monotonic() - 1.0,
        "shown": "Someone", "cordial": True,
    }


def _state_of(ev_id):
    r = rows("MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": ev_id})
    return r[0][0] if r else None


# ---------------------------------------------------------------------------
# 1. Consumption retires the beat entirely.
# ---------------------------------------------------------------------------
ie._live_approaches.clear()
_mint_beat("probe_ap_1")
check("the staged beat is live and scheduled",
      "probe_ap_1" in ie._live_approaches
      and _state_of("probe_ap_1") == "scheduled")

ie.consume_pending_approach(main.conn, CID)
check("consumption clears the live map", len(ie._live_approaches) == 0)
check("and retires the EventNode", _state_of("probe_ap_1") == "stale")

# ---------------------------------------------------------------------------
# 2. The expiry sweep no longer lies about a consumed beat.
# ---------------------------------------------------------------------------
_notes = []
_orig_note = ie._write_plan_note
ie._write_plan_note = lambda conn, cid, text, now: _notes.append((cid, text))
try:
    # 2a. A consumed beat: nothing to expire, no note, no feed line.
    _mint_beat("probe_ap_2")
    ie.consume_pending_approach(main.conn, CID)
    _events = []
    ie.expire_stale_approaches(main.conn, events_out=_events)
    check("a consumed beat expires silently",
          not _notes and not _events)

    # 2b. Negative control — an UNconsumed beat still gets the honest expiry
    #     (proves this probe can detect the note at all).
    _mint_beat("probe_ap_3")
    ie.expire_stale_approaches(main.conn, events_out=_events)
    check("an unconsumed beat still writes the 'I waited' note",
          any("I waited" in t for _, t in _notes))
    check("and closes the feed on it", len(_events) == 1)
finally:
    ie._write_plan_note = _orig_note
    ie._live_approaches.clear()

# ---------------------------------------------------------------------------
# 3. on_parley_exit: the fizzle gates the boomerang without the boost.
# ---------------------------------------------------------------------------
n = ie._note(CID)
n.pop("exit_boost_min", None)
n["urge"] = 0
n["next_after"] = 12345
n["lead"] = {"probe": True}
n["lead_arrived"] = True

ie.on_parley_exit(CID, 5000, boost=False, how="the talk ran out",
                  with_label="the lord")
check("the fizzle sets the no-boomerang gate",
      n.get("no_seek_lord_until") == 5000 + ie.NO_SEEK_LORD_MIN)
check("and ends any live lead",
      "lead" not in n and "lead_arrived" not in n)
check("but does NOT bump the urge", n.get("urge") == 0)
check("and does NOT clear the cooldown", n.get("next_after") == 12345)

ie.on_parley_exit(CID, 6000)   # the walk-out, boost=True default
check("a true walk-out still fronts the queue",
      n.get("urge", 0) >= 3 and n.get("next_after") == 6000)
check("and re-arms the gate at the later hour",
      n.get("no_seek_lord_until") == 6000 + ie.NO_SEEK_LORD_MIN)

# ---------------------------------------------------------------------------
# 4. The exit records the talk it came out of (souls-who-speak Phase 4).
#    The decide prompt read the memories of a conversation and was never told
#    the soul had just come from one; `last_parley` is that telling, and it
#    is written on EVERY close, fizzle or walk-out.
# ---------------------------------------------------------------------------
check("the gate is the user's 30 game-minutes, not the old hour",
      ie.NO_SEEK_LORD_MIN == 30)

ie.on_parley_exit(CID, 7000, boost=False, how="the lord took his leave",
                  with_label="the lord")
_lp = n.get("last_parley") or {}
check("the close is recorded with its how and its who",
      _lp.get("min") == 7000 and _lp.get("how") == "the lord took his leave"
      and _lp.get("with") == "the lord")
check("and it reaches the decide ctx while it is fresh",
      (ie._last_parley(CID, 7000 + ie.LAST_PARLEY_FRESH_MIN) or {})
      .get("how") == "the lord took his leave")
check("and is pruned once it is stale",
      ie._last_parley(CID, 7000 + ie.LAST_PARLEY_FRESH_MIN + 1) is None
      and "last_parley" not in n)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
