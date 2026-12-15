"""SKIP TO ARRIVAL STOPS AT THE GATE (bug inbox 2026-11-12).

The player, 0.1 h from Deepford Town, pressed "Skip to arrival": the client
strides /api/tick 720 minutes at a time, and journey_runtime
.minutes_until_interrupt returned None for every AUTO journey, so the tick
engine never cut the stride and the clock ran 13:21 -> 01:21 before the party
stepped down at the gate.

Pure: synthetic journey dicts, no world, no LLM. travel_events'
interruption and crossing reads are stubbed to "none" (the steward settles
road events on autopilot; they are not interrupts either way).

  A1  auto, last leg, 6 min of road left, budget 720 -> the stride is cut to 6
  A2  auto, a halt leg (not the last) -> cut at the halt, never past it
  A3  auto, overnight delay still owed -> the cut counts the delay too
  A4  auto, the arrival lies beyond the budget -> None (the stride runs whole)
  A5  advance_party over the cut stride ARRIVES (lands on the leg's end)
  A6  manual riding is unchanged: its last leg still cuts at the gate
  A7  a paused (at_stop) auto journey is not an interrupt
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import journey_runtime as jr  # noqa: E402
from db import travel_events  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" — {detail}"))


travel_events.next_interruption = lambda j, leg: None
travel_events.flavor_crossings = lambda j, a, b: []


def journey(auto=True, leg_index=0, done=0.0, delay=0.0, legs=None, state="riding"):
    legs = legs or [{"m0": 0, "m1": 600, "stop": {"type": "arrive"}}]
    return {"v": 2, "is_player": True, "auto": auto, "state": state,
            "itinerary": legs, "leg_index": leg_index,
            "minutes_done": done, "minutes_total": legs[-1]["m1"],
            "delay_min": delay, "char_name": "Duke Duncan"}


TWO = [{"m0": 0, "m1": 480, "stop": {"type": "camp"}},
       {"m0": 480, "m1": 900, "stop": {"type": "arrive"}}]

cut = jr.minutes_until_interrupt(journey(done=594.0), 720)
check("A1 auto, last leg, 6 min left: stride cut to 6", cut is not None and abs(cut - 6) < 0.01, cut)

cut = jr.minutes_until_interrupt(journey(legs=TWO, done=400.0), 720)
check("A2 auto, halt leg: cut at the halt (80)", cut is not None and abs(cut - 80) < 0.01, cut)

cut = jr.minutes_until_interrupt(journey(legs=TWO, leg_index=1, done=480.0, delay=300.0), 1440)
check("A3 auto, delay owed: cut = delay + leg (300 + 420)",
      cut is not None and abs(cut - 720) < 0.01, cut)
cut = jr.minutes_until_interrupt(journey(legs=TWO, leg_index=1, done=880.0, delay=100.0), 720)
check("A3b auto, delay owed: cut = 100 + 20", cut is not None and abs(cut - 120) < 0.01, cut)

cut = jr.minutes_until_interrupt(journey(done=0.0), 300)
check("A4 auto, arrival beyond the budget: None", cut is None, cut)

j = journey(done=594.0)
ev = []
res = jr.advance_party(j, 6, ev, clock_end_min=13 * 60 + 27)
check("A5 advance_party over the cut stride arrives", res == "arrived", f"{res} {j}")

cut = jr.minutes_until_interrupt(journey(auto=False, done=594.0), 720)
check("A6 manual, last leg: still cut at the gate", cut is not None and abs(cut - 6) < 0.01, cut)

cut = jr.minutes_until_interrupt(journey(state="at_stop", done=480.0, legs=TWO), 720)
check("A7 auto at_stop: no interrupt", cut is None, cut)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
