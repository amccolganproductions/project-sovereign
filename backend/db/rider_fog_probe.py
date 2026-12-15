"""
Rider fog probe — the world map shows only the riders the lord could see,
under the names he could call them (db/rider_fog.py).

THE LAWS THIS PINS
------------------
  1. A traveller shows only in the lord's current county or one bordering
     it; his own party row always shows (even the stale legacy row, far off).
  2. A known rider is shown by name; an unknown one by a descriptor, and no
     name of a rider the lord may not name appears ANYWHERE in the payload.
  3. A route may be asked for only when the rider is shown, known and on a
     public trip (a lord's visit). A courier is never public; a war host
     neither. The route endpoint re-decides it and answers an unknown id
     exactly as it answers a refusal.
  4. debug shows everyone, named, with routes.
  5. New trips are minted with the `public` flag by kind; legacy rows fall
     back to their kind.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe rider_fog_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import tick_engine     # noqa: E402
from db import name_knowledge, noble_travel, rider_fog   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]

# ---------------------------------------------------------------------------
# The ground: the lord's county, a neighbour, and a far county.
# ---------------------------------------------------------------------------
home = rider_fog.viewer_county(conn, pid, [])
nbrs = sorted(rider_fog.neighbours(conn, home))
check("the lord's county resolves from where he stands", bool(home), f"home={home}")
check("his county has neighbours", bool(nbrs))
counties = {cid: (rings, bb) for cid, rings, bb in rider_fog._counties(conn)}
seats = {r[0]: (r[1], r[2]) for r in rows(
    "MATCH (l:LocationNode) WHERE l.type = 'County' RETURN l.id, l.x, l.y")}


def inside_point(cid):
    """A map point this county's own polygon holds (its seat, else the
    vertex average), or None."""
    cands = []
    if seats.get(cid) and seats[cid][0] is not None:
        cands.append((float(seats[cid][0]), float(seats[cid][1])))
    rings = counties.get(cid, ([], None))[0]
    if rings:
        ring = rings[0]
        cands.append((sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)))
    for x, y in cands:
        if rider_fog.county_at(conn, x, y) == cid:
            return (x, y)
    return None


near_cid = home
nbr_cid = next((c for c in nbrs if inside_point(c)), None)
hx, hy = inside_point(home) or (None, None)
far_cid = None
if hx is not None:
    visible = {home} | set(nbrs)
    far = sorted(((c for c in counties if c not in visible and inside_point(c)
                   and not (rider_fog.neighbours(conn, c) & visible))),
                 key=lambda c: -((inside_point(c)[0] - hx) ** 2 + (inside_point(c)[1] - hy) ** 2))
    far_cid = far[0] if far else None
check("a far county (neither his nor a neighbour) exists", bool(far_cid and nbr_cid))
if not (home and nbr_cid and far_cid and hx is not None):
    print(f"\n{len(PASSED)} passed, {len(FAILED) + 1} failed")
    print("  FAILED: the probe's ground could not be laid")
    sys.exit(1)

# ---------------------------------------------------------------------------
# The cast: known and unknown souls (by the lord's own KNOWS_NAME).
# Fresh worlds post-f77d4398 eagerly enrich only tier-0 souls (blood, council,
# liege — all known to the lord via KNOWS_NAME), leaving every other living soul
# whole-born with is_placeholder=true. rider_fog does not distinguish
# is_placeholder, so unknown riders draw from all living non-player souls
# (preferring non-placeholders when present).
# ---------------------------------------------------------------------------
named = name_knowledge.named_set(conn, pid) or set()
people = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, coalesce(c.is_placeholder, false) ORDER BY c.id")
known = [(c, n) for c, n, ph in people if not ph and c in named and n and len(n) > 5]
if len(known) < 4:
    known = [(c, n) for c, n, _ph in people if c in named and n and len(n) > 5]
dest_fort = rows(
    "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
    "WHERE f.type = 'Fortification' RETURN f.id, f.name ORDER BY f.id LIMIT 1",
    {"c": nbr_cid})
dest_fort = dest_fort[0] if dest_fort else (nbr_cid, "?")
_shown_names = {pname, dest_fort[1]} | {n for _c, n in known[:4]}
unknown = [(c, n) for c, n, ph in people
           if not ph and c not in named and n and len(n) > 5
           and not any(n in s for s in _shown_names)]
if not unknown:
    unknown = [(c, n) for c, n, _ph in people
               if c not in named and n and len(n) > 5
               and not any(n in s for s in _shown_names)]
check("the world has souls he knows and souls he does not", len(known) >= 4 and len(unknown) >= 1)
if len(known) < 4 or not unknown:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED: " + f)
    sys.exit(1)
A, B, C, D, E = known[0], unknown[0], known[1], known[2], known[3]


def path_in(cid):
    x, y = inside_point(cid)
    return [[x - 0.5, y - 0.5], [x + 0.5, y + 0.5]]


def row(cid, name, county, kind, *, v2=True, public=None, is_player=False):
    r = {"char_id": cid, "char_name": name, "from": county, "to": dest_fort[0],
         "path": path_in(county), "minutes_total": 600, "minutes_done": 300,
         "is_player": is_player}
    if kind is not None:
        r["kind"] = kind
    if v2:
        r["v"] = 2
    if public is not None:
        r["public"] = public
    return r


WAR_NAME = "The banners of Probe Rex Wulfhere"
journeys = [
    # the stale legacy player row (no kind, no v, 0 of 841), left FAR away
    {"char_id": pid, "char_name": pname, "from": far_cid, "to": far_cid,
     "path": path_in(far_cid), "minutes_total": 841, "minutes_done": 0,
     "is_player": True},
    row(A[0], A[1], near_cid, "npc_visit", public=True),        # known, public, near
    row(B[0], B[1], nbr_cid, "npc_visit", public=True),         # unknown, bordering
    row(C[0], C[1], nbr_cid, "post_run", public=False),         # known courier
    row(D[0], D[1], far_cid, "npc_visit", public=True),         # known, far
    row(E[0], E[1], near_cid, "npc_return", v2=False),          # legacy, no flag
    row("war_host_probe", WAR_NAME, near_cid, "npc_war_host", public=False),
]
tick_engine._save_journeys(journeys)

payload = tick_engine.get_journeys(debug=False)["travellers"]
dbg = tick_engine.get_journeys(debug=True)["travellers"]
by = {t["character_id"]: t for t in payload}
dby = {t["character_id"]: t for t in dbg}
blob = json.dumps(payload)

# 1. Fog by county
check("the lord's own row is present (stale legacy row, far county)",
      pid in by and by[pid]["is_player"] is True and by[pid]["name"] == pname)
check("a rider in his own county shows", A[0] in by)
check("a rider in a bordering county shows", B[0] in by and C[0] in by)
check("a rider in a far county is hidden", D[0] not in by)
check("the war host in his county shows", "war_host_probe" in by)

# 2. Names
check("a known rider is named", by.get(A[0], {}).get("name") == A[1] and by[A[0]]["known"] is True)
check("an unknown rider gets a descriptor, never his name",
      by.get(B[0], {}).get("known") is False and by[B[0]]["name"] != B[1]
      and by[B[0]]["name"].startswith(("A ", "An ")), by.get(B[0], {}).get("name"))
check("the war host is 'A war host'", by.get("war_host_probe", {}).get("name") == "A war host")
for label, nm in (("unknown rider", B[1]), ("far rider", D[1]), ("war host", WAR_NAME)):
    check(f"no trace of the {label}'s name anywhere in the payload", nm not in blob, nm)

# 3. Routes
check("known + public: a route, and where it ends",
      by.get(A[0], {}).get("route") is True and by[A[0]].get("to_name") == dest_fort[1])
check("unknown: no route, no destination",
      by.get(B[0], {}).get("route") is False and "to_name" not in by[B[0]])
check("a courier is flagged, named if known, and never public",
      by.get(C[0], {}).get("courier") is True and by[C[0]]["name"] == C[1]
      and by[C[0]]["public"] is False and by[C[0]]["route"] is False)
check("a legacy row without the flag is public by its kind",
      by.get(E[0], {}).get("public") is True and by[E[0]]["route"] is True)
check("a route-less rider carries no path, origin or destination",
      all(set(t["position"]) == {"kind", "t"} for t in payload
          if not t["route"] and not t["is_player"]))
check("the lord's row is never given a route of its own", by[pid]["route"] is False)

rt = tick_engine.get_journey_route
r_a = rt(A[0], debug=False)
check("the route endpoint answers the known public rider",
      len(r_a["path"]) >= 2 and r_a["to_name"] == dest_fort[1])
empty = {"path": [], "to_name": None}
check("...and refuses the unknown rider", rt(B[0], debug=False) == empty)
check("...and the courier", rt(C[0], debug=False) == empty)
check("...and the far rider", rt(D[0], debug=False) == empty)
check("...and an id on no road, with the very same answer", rt("nobody_at_all", debug=False) == empty)

# 4. Debug lifts the fog
npc_ids = [A[0], B[0], C[0], D[0], E[0], "war_host_probe"]
check("debug shows everyone on the road", all(c in dby for c in npc_ids) and pid in dby)
check("debug names everyone",
      dby[B[0]]["name"] == B[1] and dby[D[0]]["name"] == D[1]
      and dby["war_host_probe"]["name"] == WAR_NAME)
check("debug gives every rider a route", all(dby[c]["route"] is True for c in npc_ids))
check("debug's route endpoint answers the far and the unknown",
      len(rt(D[0], debug=True)["path"]) >= 2 and len(rt(B[0], debug=True)["path"]) >= 2)

# 5. The flag at mint
check("public at mint: a visit yes, the post and a war host no",
      rider_fog.public_at_mint("npc_visit") and rider_fog.public_at_mint("npc_return")
      and not rider_fog.public_at_mint("post_run") and not rider_fog.public_at_mint("post_return")
      and not rider_fog.public_at_mint("npc_war_host"))
src_fort = rows(
    "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
    "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1", {"c": home})
far_fort = rows(
    "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
    "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1", {"c": far_cid})
if src_fort and far_fort and getattr(noble_travel, "_engine", None) is not None:
    party = {"leader": A[0], "companions": [], "guards": []}
    visit = noble_travel._build_trip(A[0], A[1], 2, src_fort[0][0], far_fort[0][0],
                                     "npc_visit", "trip_probe_v", party, None)
    post = noble_travel._build_trip(A[0], A[1], 2, src_fort[0][0], far_fort[0][0],
                                    "post_run", "trip_probe_p", party, None)
    if visit and post:
        check("a minted visit row carries public=True", visit.get("public") is True)
        check("a minted post row carries public=False", post.get("public") is False)
    else:
        print("SKIP-NOTE: no road long enough between the forts to mint a trip")
else:
    print("SKIP-NOTE: travel engine not bound; mint rows not built")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
