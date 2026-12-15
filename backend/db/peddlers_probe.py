"""
peddlers_probe - scarcity v2.3 / Argon F10: the weekly peddler lane over the county borders
(db/peddlers.py). Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe peddlers_probe

  1  the border graph: county-to-county, symmetric, cached on the connection
  2  a balanced world moves nothing; a glut next to a want moves ONE lot (10 units), only
     of a basic, the peddler keeping a tenth in kind - no coin anywhere
  3  the caps: a county sends one lot and receives one lot a week; a county that is not a
     neighbour is never touched
  4  the bans: forbid_export stops a FOOD lot (not a timber one), a blockaded county trades
     with no one, a price spread under 1.35x moves nothing
  5  replay-safe (the week is stamped), deterministic, and cheap
"""
import copy
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
from db import econ, econ_catalog as ec, peddlers   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


conn = main.conn
DAY = 400000                                  # an arbitrary day; weeks are DAY // 7

adj = peddlers.borders(conn)
check("the border graph is county to county, symmetric, and cached on the connection",
      len(adj) >= 10 and all(a not in bs and all(a in adj.get(b, ()) for b in bs) for a, bs in adj.items())
      and peddlers.borders(conn) is adj and conn.__dict__.get("_sov_county_borders") is adj)
check("BASICS are the food goods, the raw goods, tools and cloth - no luxury, no arms",
      "grain_sack" in peddlers.BASICS and "salt_sack" in peddlers.BASICS
      and "tools_crate" in peddlers.BASICS and "cloth_bolt" in peddlers.BASICS
      and not set(peddlers.BASICS) & set(ec.LUXURY_GOODS) and "arms_crate" not in peddlers.BASICS)

base = econ.load(conn)
econ.ensure_seeded(conn, base)
base.pop("peddler_week", None)


def balanced():
    """A copy of the world with every basic held at exactly its target everywhere."""
    st = copy.deepcopy(base)
    st["blockade"] = []
    st["edicts"] = {}
    for cid in sorted(st["counties"]):
        c = econ.county(st, cid)
        for g in peddlers.BASICS:
            c["stock"][g] = round(econ.target_of(st, cid, g), 2)
        econ.reprice_county(st, cid)
    return st


def total(st, g):
    return round(sum(float(c["stock"].get(g, 0.0) or 0.0) for c in st["counties"].values()), 2)


def demanded(st, cid, g):
    return econ.raw_target_of(st, cid, g) > 0.0


G = "grain_sack"
# a source with at least two neighbours that want grain, and a county that is nobody's neighbour of it
cands = [a for a in sorted(adj) if a in base["counties"] and len(adj[a]) >= 2
         and sum(1 for b in adj[a] if b in base["counties"] and demanded(base, b, G)) >= 2]
A = cands[0]
nbrs = [b for b in adj[A] if b in base["counties"] and demanded(base, b, G)]
B, C = nbrs[0], nbrs[1]
D = next(c for c in sorted(base["counties"]) if c != A and c not in adj[A] and demanded(base, c, G))

st = balanced()
before = {g: total(st, g) for g in peddlers.BASICS}
out0 = peddlers.weekly(conn, st, {}, DAY)
check("a balanced world moves nothing", out0["moved"] == 0
      and all(total(st, g) == before[g] for g in peddlers.BASICS), str(out0))

# a glut at A, a want at B (and C and the far D)
st = balanced()
tgt_a = econ.target_of(st, A, G)
st["counties"][A]["stock"][G] = round(tgt_a * 4.0, 2)
for x in (B, C, D):
    st["counties"][x]["stock"][G] = 0.0
for x in (A, B, C, D):
    econ.reprice_county(st, x)
snap = copy.deepcopy(st)
out1 = peddlers.weekly(conn, st, {}, DAY)
got = {x: round(st["counties"][x]["stock"][G] - snap["counties"][x]["stock"][G], 2) for x in (A, B, C, D)}
check("one lot (10 units) leaves the glut, a tenth stays with the peddler, the rest lands next door",
      out1["moved"] == 1 and got[A] == -10.0 and sorted((got[B], got[C])) == [0.0, 9.0]
      and out1["units"] == 9.0 and out1["kept"] == 1.0, f"{got} {out1}")
check("...a county that does not border the glut is never touched",
      got[D] == 0.0)
check("...only grain moved; every other good in the world is as it was",
      all(total(st, g) == total(snap, g) for g in peddlers.BASICS if g != G)
      and total(snap, G) - total(st, G) == 1.0)
check("...and the week is stamped, so a replay of it moves nothing",
      st["peddler_week"] == DAY // 7 and peddlers.weekly(conn, st, {}, DAY)["moved"] == 0
      and peddlers.weekly(conn, st, {}, DAY - 2)["moved"] == 0)

# the one-lot caps: A sends one lot a week even with two wanting neighbours; next week the other
st2 = copy.deepcopy(snap)
o_a = peddlers.weekly(conn, st2, {}, DAY)
o_b = peddlers.weekly(conn, st2, {}, DAY + 7)
check("a county sends one lot a week: the second neighbour waits for next week",
      o_a["moved"] == 1 and o_b["moved"] == 1
      and st2["counties"][B]["stock"][G] + st2["counties"][C]["stock"][G] == 18.0)

# non-basic goods never move
st = balanced()
st["counties"][A]["stock"]["wine_cask"] = 5000.0
st["counties"][B]["stock"]["wine_cask"] = 0.0
econ.reprice_county(st, A)
econ.reprice_county(st, B)
check("a luxury glut next to a want moves nothing (basics only)",
      peddlers.weekly(conn, st, {}, DAY)["moved"] == 0)

# bans and blockades
def glut_world():
    s = balanced()
    s["counties"][A]["stock"][G] = round(econ.target_of(s, A, G) * 4.0, 2)
    for x in nbrs:
        s["counties"][x]["stock"][G] = 0.0
    for x in [A] + nbrs:
        econ.reprice_county(s, x)
    return s


s = glut_world()
econ.set_edict(s, A, "forbid_export", DAY + 100)
check("forbid_export stops a FOOD lot at the border",
      peddlers.weekly(conn, s, {}, DAY)["moved"] == 0)
T = "timber_load"
if demanded(base, B, T):
    s = balanced()
    s["counties"][A]["stock"][T] = round(econ.target_of(s, A, T) * 4.0, 2)
    s["counties"][B]["stock"][T] = 0.0
    econ.reprice_county(s, A)
    econ.reprice_county(s, B)
    econ.set_edict(s, A, "forbid_export", DAY + 100)
    o = peddlers.weekly(conn, s, {}, DAY)
    check("...but not a timber lot (the ban is on food)", o["moved"] == 1, str(o))
s = glut_world()
s["blockade"] = [B, C] + [x for x in nbrs if x not in (B, C)]
check("a blockaded county trades with no one", peddlers.weekly(conn, s, {}, DAY)["moved"] == 0)
s = glut_world()
s["blockade"] = [A]
check("...nor does a blockaded sender send", peddlers.weekly(conn, s, {}, DAY)["moved"] == 0)
s = glut_world()
real_price = econ.price_d
econ.price_d = lambda _st, _cid, _g: 10          # no spread at all: the 1.35x gate shuts
try:
    check("a spread under 1.35x moves nothing", peddlers.weekly(conn, s, {}, DAY)["moved"] == 0)
finally:
    econ.price_d = real_price

# deterministic, cheap
r1 = copy.deepcopy(snap)
r2 = copy.deepcopy(snap)
peddlers.weekly(conn, r1, {}, DAY)
peddlers.weekly(conn, r2, {}, DAY)
check("two runs from the same world are identical",
      json.dumps(r1["counties"], sort_keys=True) == json.dumps(r2["counties"], sort_keys=True))
w = copy.deepcopy(base)
w.pop("peddler_week", None)
t0 = time.time()
peddlers.weekly(conn, w, {}, DAY)
dt = time.time() - t0
print(f"    a peddler week over {len(adj)} counties: {dt * 1000:.0f} ms")
check("a week costs under half a second on the whole world", dt < 0.5, f"{dt:.2f} s")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
