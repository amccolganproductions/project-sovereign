"""THEY RIDE IN TO THE STABLES (user 2026-11-12: "We spawned in the middle of
nowhere. We are meant to be by a stables?"). Pure: a synthetic town layout, no
world, no LLM.

  S1  stables near the road in: the party stands in the stables' yard, on the
      side they rode from, facing the stables
  S2  stables across town: the party stands at the road's mouth instead
  S3  no stables at all: the road's mouth
  S4  the arrival is never the old fallback (size/2, size*0.22)
"""
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import town_arrival as ta  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" — {detail}"))


SIZE = 1500.0
ROADS = [  # a king's road from the south edge to the market, a street east-west
    {"x1": 750, "z1": 1480, "x2": 750, "z2": 750, "type": "kings_road"},
    {"x1": 300, "z1": 750, "x2": 1200, "z2": 750, "type": "street"},
]
SOUTH = (0.0, 1.0)   # they came from the south (layout z grows south)


def layout(stables_at=None):
    b = [{"name": "Cottage", "x": 700, "z": 700}]
    if stables_at:
        b.append({"name": "Stables", "x": stables_at[0], "z": stables_at[1]})
    return {"size": SIZE, "roads": ROADS, "buildings": b}


a = ta.arrival_point(layout((780, 1380)), SOUTH)
d = math.hypot(a["x"] - 780, a["z"] - 1380)
check("S1 stables near the road in: the party is in their yard",
      a.get("at") == "stables" and d <= ta.STABLES_YARD_M + 1.0, str(a))
check("S1 ...on the side they rode from (south of the stables' centre... toward the gate)",
      a["z"] > 1380 - 1.0, str(a))
fx, fz = a["facing"]
check("S1 ...facing the stables", (780 - a["x"]) * fx + (1380 - a["z"]) * fz > 0, str(a))

a2 = ta.arrival_point(layout((300, 200)), SOUTH)
check("S2 stables across town: the road's mouth", a2.get("at") == "gate" and a2["z"] > 1300, str(a2))

a3 = ta.arrival_point(layout(None), SOUTH)
check("S3 no stables: the road's mouth", a3.get("at") == "gate" and a3["stables"] is None, str(a3))

for nm, x in (("S1", a), ("S2", a2), ("S3", a3)):
    check(f"S4 {nm} is never the old fallback point",
          math.hypot(x["x"] - SIZE / 2, x["z"] - SIZE * 0.22) > 50, str(x))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
