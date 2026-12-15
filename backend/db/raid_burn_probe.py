"""RAID BURN probe (town-layout epic, package P9, 2026-11-14; db/raid_burn.py, town_growth._burn_houses).

A raid burns houses, the burnt-out find refuge, they rebuild. The testbed is a v1 world, so this probe stamps
chosen places of its COPY as v2 exactly as town_growth_probe does, then drives the war engine's hook
(raid_burn.burn_for_raid) and the town's month (town_growth.month_step) on them, a scenario to a place so none
disturbs another. Checks:

  U8   a raid burns only near the side it came from and only a handful (villages before a town, nearest the
       raiders first); a WALLED town is spared; a v1 county burns nothing and raises nothing; unrest rose once
       (and a raid is burnt once: the same war again changes nothing); every burnt-out soul has the memory;
       burning moves no coin (the money of the world is the same before and after); the steward's account
       carries the burning as a plain fact line (no toast)
  P    the lord himself in a house: that house is passed over; a place already half-burnt burns the rest, then
       nothing (and raises no unrest)
  R    the order of refuge: close kin with a roof in the place, then an empty house, then the big roofs, then the
       green; into the bailey while the raid lasts, then on through the same order when it ends
  B    rebuilding: it starts at once; with the lord's grant of timber a house stands in about two months and its
       household comes home; without timber it is slower (the old 240-day wait is gone); an NPC lord grants what
       his store allows; the grant moves REAL timber (the store loses what the houses gain), asked twice it
       grants once, a short store grants nothing, a refusal raises unrest once
  L    a servant in a castle household whose kin were burnt out gets exactly one letter (a drafted kin_home
       letter, in the post, not delivered the day it is sent); on delivery she knows it (a memory) and is sorry;
       kin who is dead, or serves in no castle, sends none
  T    a soul burnt out twice: two records, two memories; a double burn of one raid never happens
  S    settlers: no stranger household is minted (a town that would have settled does not; with the switch on it
       does: the check is not vacuous)
  V    ravaging and raids call ONE burning function

Headless (NO_LLM), on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe raid_burn_probe
"""
import datetime
import inspect
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))
    return bool(cond)


def note(msg):
    print("NOTE " + msg)


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
from db import probe_harness as ph  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import settlement_setting as ss  # noqa: E402
from db import town_layout as tl  # noqa: E402
from db import town_plots  # noqa: E402
from db import town_growth as tg  # noqa: E402
from db import raid_burn as rb  # noqa: E402
from db import post_engine as pe  # noqa: E402
from db import household_roles as hr  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import econ  # noqa: E402
from db import manpower  # noqa: E402

conn = main.conn


def rows(q, p=None):
    return ph.rows(conn, q, p)


def blob_of(sid):
    r = rows("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": sid})
    return json.loads(r[0][0] or "{}") if r else {}


def set_blob(sid, b):
    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": sid, "b": json.dumps(b)})


def drop_layout(sid):
    for suf in ("_layout.json", "_heightmap.bin", "_colormap.png"):
        try:
            os.remove(os.path.join(god.ASSETS_TIER3_DIR, sid + suf))
        except OSError:
            pass


TYPE = {r[0]: r[1] for r in rows("MATCH (l:LocationNode) RETURN l.id, l.type")}


def county_of(lid):
    r = rows("MATCH (c:LocationNode)-[:CONTAINS]->(x:LocationNode {id: $id}) WHERE c.type = 'County' "
             "RETURN c.id ORDER BY c.id LIMIT 1", {"id": lid})
    return r[0][0] if r else None


def stamp_v2(sid):
    """Stamp the COPY's place as layout v2 (as town_growth_probe does), its setting lifted."""
    b = blob_of(sid)
    st = dict(b.get("setting") or {})
    if b.get("layout_version") == 2 and st.get("v") == 2:
        drop_layout(sid)
        return b
    my_c = county_of(sid)
    roads = []
    for r in st.get("roads") or []:
        r = dict(r)
        tt = TYPE.get(r.get("to_id")) or ""
        r["to_type"] = tt
        r["is_seat_fort"] = bool(b.get("seat") and tt == "Fortification" and my_c
                                 and county_of(r["to_id"]) == my_c)
        roads.append(r)
    st["roads"] = roads
    rv = st.get("river")
    if isinstance(rv, dict):
        rv = dict(rv)
        rv["width_m"] = round(ss.river_width_m(rv.get("width") or 1.5), 1)
        st["river"] = rv
    st["v"] = 2
    st["seat"] = bool(b.get("seat"))
    b["setting"] = st
    b["layout_version"] = 2
    set_blob(sid, b)
    drop_layout(sid)
    return b


def raise_all(sid):
    lay, _ = god.ensure_settlement_layout(conn, sid)
    return lay


def houses(sid):
    return tg._house_slots(conn, sid)


def states(sid):
    return town_plots.get_plot_states(conn, sid)


def st_of(sid, h):
    return states(sid).get(h["i"]) or h["state"]


def residents(sid, struct):
    return sorted(tg._residents(conn, sid).get(struct) or ())


def home_of(cid):
    r = rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": cid})
    return r[0][0] if r else ""


def loc_of(cid):
    r = rows("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
             {"c": cid})
    return r[0][0] if r else ""


def memories(cid, prefix):
    return [r[0] for r in rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                               "WHERE m.id STARTS WITH $p RETURN m.id ORDER BY m.id", {"c": cid, "p": prefix})]


def stress_of(cid):
    r = rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.stress, 0)", {"c": cid})
    return int(r[0][0]) if r else 0


def fin_state():
    return fe._load_state(conn)


def unrest_of(county):
    tid = manpower.title_of_county(conn, county) or county
    return int((fin_state().get("unrest") or {}).get(tid, 0) or 0)


def money_of_world():
    """Coin of the world: every county's folk purse and every title's chest (a burning moves none)."""
    st = econ.load(conn)
    folk = sum(int(c.get("folk_d") or 0) for c in (st.get("counties") or {}).values() if isinstance(c, dict))
    gold = sum(int(r[0] or 0) for r in rows("MATCH (t:TitleNode) RETURN coalesce(t.gold, 0)"))
    return folk, gold


TODAY = tg._today(conn)
PID = rb._player_id(conn)
_REAL_BESIDE = rb._castle_beside
rb._castle_beside = lambda conn_, sid_, county_: None      # no castle's bailey unless a scenario asks for it
WAR_N = [0]


def war():
    WAR_N[0] += 1
    return {"id": f"war_p9probe_{WAR_N[0]}"}


def raid(county, origin, riders=1, defenders=1000, day=None):
    """The war engine's hook, called straight. riders=1 against 1000 defenders burns ONE house; 1000 against 0, six."""
    w = war()
    got = rb.burn_for_raid(conn, w, riders, defenders, county, TODAY if day is None else day,
                           origin_loc=origin, by="Test Raiders")
    return w, got


# ===== the cast ===================================================================================
places = rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
              "RETURN s.id, s.type, s.name, s.blob ORDER BY s.id")
P = {r[0]: {"id": r[0], "type": r[1], "name": r[2], "blob": json.loads(r[3] or "{}")} for r in places}
_raised = {r[0] for r in rows("MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                              "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' "
                              "RETURN DISTINCT s.id")}
fresh = [p for p in P.values() if isinstance(p["blob"].get("setting"), dict) and p["id"] not in _raised
         and county_of(p["id"])]
by_county = {}
for p in fresh:
    by_county.setdefault(county_of(p["id"]), []).append(p)
for c in by_county:
    by_county[c].sort(key=lambda p: p["id"])
# county C1: two villages and a town (the order of a raid), most places first
C1 = next((c for c, ps in sorted(by_county.items(), key=lambda kv: (-len(kv[1]), kv[0]))
           if sum(1 for p in ps if p["type"] == "Village") >= 2 and any(p["type"] == "Settlement" for p in ps)), None)
check("cast: a county with two villages and a town", C1 is not None, str({c: len(v) for c, v in list(by_county.items())[:5]}))
VILL = [p for p in by_county[C1] if p["type"] == "Village"]
TOWN = next(p for p in by_county[C1] if p["type"] == "Settlement")
VA, VB = VILL[0], VILL[1]
# the places of other counties for the other scenarios: a village each (one raised, with people, each in its own county)
others = [(c, [p for p in ps if p["type"] == "Village"]) for c, ps in sorted(by_county.items()) if c != C1]
others = [(c, vs[0]) for c, vs in others if vs]
check("cast: villages of other counties for the refuge, rebuild and letter scenarios", len(others) >= 4, str(len(others)))
(CR, VR), (CT, VT), (CL, VL), (CS, VS) = others[0], others[1], others[2], others[3]
for p in (VA, VB, TOWN, VR, VT, VL, VS):
    stamp_v2(p["id"])
for p in (VA, VR, VT, VL):
    raise_all(p["id"])
check("cast: the places are v2", all(tl.is_v2(blob_of(p["id"])) for p in (VA, VB, TOWN, VR, VT, VL, VS)))

# a v1 county for the negative: unstamp its places explicitly (new worlds forge with layout_version=2)
V1_COUNTY = next((c for c, ps in sorted(by_county.items()) if c not in {C1, CR, CT, CL, CS}), None)
if V1_COUNTY:
    for _vp in P.values():
        if county_of(_vp["id"]) == V1_COUNTY:
            _vb = blob_of(_vp["id"])
            if "layout_version" in _vb:
                _vb.pop("layout_version", None)
                set_blob(_vp["id"], _vb)
            drop_layout(_vp["id"])

# ===== V: one burning function ======================================================================
print("\n-- V: ravaging and raids call ONE burning function --")
check("V the ravaging pass (_Town._fire) burns through town_growth._burn_houses",
      "_burn_houses(" in inspect.getsource(tg._Town._fire))
check("V the raid burns through the same function", "tg._burn_houses(" in inspect.getsource(rb.burn_for_raid))
check("V unrest rises through ONE function (raid_burn.bump_unrest -> castellans._bump_county_unrest)",
      "castellans._bump_county_unrest" in inspect.getsource(rb.bump_unrest)
      and "_bump_county_unrest" not in inspect.getsource(rb.burn_for_raid))

# ===== U8: near the border, a handful, villages first, the town spared ===============================
print("\n-- U8: where a raid burns and how much --")
check("U8 the house count is a handful from the raid's strength against its defenders",
      rb.raid_house_count(1000, 0) == rb.RAID_BURN_MAX and rb.raid_house_count(1, 1000) == rb.RAID_BURN_MIN
      and rb.raid_house_count(0, 5) == 0 and rb.raid_house_count(100, 100) == round(rb.RAID_BURN_MAX / 2)
      and rb.raid_house_count(10 ** 6, 0) == rb.RAID_BURN_MAX)
hA, hB, hT = houses(VA["id"]), houses(VB["id"]), houses(TOWN["id"])
note(f"C1 houses: village A {len(hA)}, village B {len(hB)}, town {len(hT)}")
folk0, gold0 = money_of_world()
un0 = unrest_of(C1)
fin_before = fin_state()
w1, got1 = raid(C1, VB["id"], riders=1000, defenders=0)
burnt_B = [h for h in houses(VB["id"]) if st_of(VB["id"], h) == "burnt"]
burnt_A = [h for h in houses(VA["id"]) if st_of(VA["id"], h) == "burnt"]
burnt_T = [h for h in houses(TOWN["id"]) if st_of(TOWN["id"], h) == "burnt"]
n_alive_B = len([h for h in hB if h["state"] in ("built", "empty")])
check("U8 a raid with the origin at village B burns a handful THERE (nearest the raiders), not a share of every place",
      got1 is not None and len(burnt_B) == min(rb.RAID_BURN_MAX, n_alive_B) and got1["places"][0]["sid"] == VB["id"],
      f"B {len(burnt_B)} A {len(burnt_A)} T {len(burnt_T)} {got1}")
check("U8 ... villages before the town: the town burnt nothing while a village could burn it all",
      not burnt_T or len(burnt_B) < rb.RAID_BURN_MAX, f"B {len(burnt_B)} T {len(burnt_T)}")
check("U8 ... the burnt houses are the EDGE's (every burnt one is outward of every standing one)",
      all(b["founded"] >= max([h["founded"] for h in houses(VB["id"]) if st_of(VB["id"], h) in ("built", "empty")] or [0])
          for b in burnt_B))
un1 = unrest_of(C1)
check("U8 unrest rose ONCE by the base and a share per house", un1 - un0 == rb.RAID_UNREST_BASE
      + rb.RAID_UNREST_PER_HOUSE * got1["burnt"] and got1["burnt"] > 0, f"{un0} -> {un1}")
w1b = w1
again = rb.burn_for_raid(conn, w1b, 1000, 0, C1, TODAY, origin_loc=VB["id"], by="Test Raiders")
check("U8 the same raid again burns nothing and raises nothing (a raid burns once)",
      again is None and unrest_of(C1) == un1 and len([h for h in houses(VB["id"]) if st_of(VB["id"], h) == "burnt"])
      == len(burnt_B))
folk1, gold1 = money_of_world()
check("U8 burning moves no coin (the folk's and the chests' sum is the same)", (folk0, gold0) == (folk1, gold1),
      f"{(folk0, gold0)} vs {(folk1, gold1)}")
nl = tg.news_lines(fin_state(), VB["id"], VB["name"], TODAY)
check("U8 the steward's account carries the burning as ONE plain fact line (no toast)",
      len(nl) == 1 and "burnt" in nl[0], str(nl))
# the same county, a raid from village A's side: village A burns first
w2, got2 = raid(C1, VA["id"], riders=1, defenders=1000)
check("U8 a raid from the other side burns the other village first",
      got2 is not None and got2["places"][0]["sid"] == VA["id"], str(got2))
# a walled town is spared: wall EVERY place in C1 (on v2 worlds C1 may hold more than VA, VB, TOWN): nothing left to burn
_c1_extra = [p for p in P.values() if county_of(p["id"]) == C1 and p["id"] not in {VA["id"], VB["id"], TOWN["id"]}]
_c1_extra_had = {p["id"]: bool(blob_of(p["id"]).get("walls_built")) for p in _c1_extra}
for p in (VA, VB, TOWN) + tuple(_c1_extra):
    b = blob_of(p["id"])
    b["walls_built"] = True
    set_blob(p["id"], b)
un2 = unrest_of(C1)
w3, got3 = raid(C1, VA["id"], riders=1000, defenders=0)
check("U8 a WALLED place is spared: a raid on a county of walled places burns nothing and raises no unrest",
      got3 is None and unrest_of(C1) == un2)
# walls from BIRTH (the v2 layout's `walls`) spare a place with no `walls_built` stamp (orchestrator fix 11-15)
b = blob_of(TOWN["id"])
b.pop("walls_built", None)
set_blob(TOWN["id"], b)
town_birth_walled = rb.is_walled(blob_of(TOWN["id"]), conn, TOWN["id"], "Settlement", TOWN.get("name"))
if town_birth_walled:
    w3c, got3c = raid(C1, VA["id"], riders=1000, defenders=0)
    check("U8 a town WALLED AT BIRTH (layout walls, no walls_built stamp) is spared",
          got3c is None or all(pl["sid"] != TOWN["id"] for pl in got3c["places"]), str(got3c))
b = blob_of(VA["id"])
b.pop("walls_built", None)
set_blob(VA["id"], b)
w3b, got3b = raid(C1, VA["id"], riders=1000, defenders=0)
check("U8 ... a place unwalled is burnt (the check is not vacuous)",
      got3b is not None and got3b["places"][0]["sid"] == VA["id"], str(got3b))
for p in (VA, VB):
    b = blob_of(p["id"])
    b.pop("walls_built", None)
    set_blob(p["id"], b)
for p in _c1_extra:
    if not _c1_extra_had[p["id"]]:
        b = blob_of(p["id"])
        b.pop("walls_built", None)
        set_blob(p["id"], b)
# Step 3 speed: a Village is never walled at birth, so is_walled never redraws its layout; an uncached Town layout
# drawn for is_walled is saved and reused by _Plots with no second redraw.
drop_layout(VB["id"])
_plan_calls = [0]
_real_plan_v2 = tl.plan_v2


def _counted_plan_v2(*a, **kw):
    _plan_calls[0] += 1
    return _real_plan_v2(*a, **kw)


tl.plan_v2 = _counted_plan_v2
try:
    _vw1 = rb.is_walled(blob_of(VB["id"]), conn, VB["id"], "Village", VB["name"])
    _vw2 = rb.is_walled(blob_of(VB["id"]), conn, VB["id"])
    check("U8 step3: is_walled on an uncached Village never redraws a layout",
          not _vw1 and not _vw2 and _plan_calls[0] == 0, f"calls={_plan_calls[0]}")
    drop_layout(TOWN["id"])
    tg._SLOT_CACHE.pop(TOWN["id"], None)
    _plan_calls[0] = 0
    rb.is_walled(blob_of(TOWN["id"]), conn, TOWN["id"], "Settlement", TOWN.get("name"))
    rb._Plots(conn, TOWN["id"], TODAY)
    check("U8 step3: an uncached Town layout drawn for is_walled is reused by _Plots (one draw, not two)",
          _plan_calls[0] == 1, f"calls={_plan_calls[0]}")
finally:
    tl.plan_v2 = _real_plan_v2
houses(VB["id"])
if V1_COUNTY:
    un_v1 = unrest_of(V1_COUNTY)
    w4, got4 = raid(V1_COUNTY, VA["id"], riders=1000, defenders=0)
    check("U8 a v1 county burns nothing and raises no unrest (new worlds only)", got4 is None and unrest_of(V1_COUNTY) == un_v1)

# ===== R: the order of refuge ========================================================================
print("\n-- R: kin, an empty house, the big roofs, the green; the bailey while the raid lasts --")
R = VR["id"]
hR = houses(R)
built_R = sorted([h for h in hR if st_of(R, h) == "built" and h["structure_id"] and residents(R, h["structure_id"])],
                 key=lambda h: (-h["founded"], h["i"]))
check("R the village has peopled houses", len(built_R) >= 8, str(len(built_R)))
def next_target(sid):
    """The house the next raid burns (the edge's, the Player's passed over), as _burn_houses picks."""
    alive = [h for h in houses(sid) if st_of(sid, h) in ("built", "empty")]
    for h in sorted(alive, key=lambda h: (-h["founded"], h["i"])):
        living = residents(sid, h["structure_id"]) if h["structure_id"] else []
        if PID in living:
            continue
        return h
    return None


def sever(fam):
    """Cut every close-kin edge between the household and anybody outside it (placeholder households carry cross-house
    kin, which would decide the refuge; a scenario about the NEXT step of the order wants none). Directed deletes only."""
    ids = list(fam)
    for rel in ("MARRIED_TO", "IS_PARENT_OF", "IS_CHILD_OF"):
        conn.execute(f"MATCH (a:Character)-[r:{rel}]->(b:Character) WHERE a.id IN $f AND NOT b.id IN $f DELETE r", {"f": ids})
        conn.execute(f"MATCH (a:Character)-[r:{rel}]->(b:Character) WHERE b.id IN $f AND NOT a.id IN $f DELETE r", {"f": ids})


def alone(sid, fam):
    """True when none of `fam` has close kin outside the family (so the refuge is not decided by a stray tie)."""
    from db import outings
    kin = outings._close_kin(conn, fam)
    return all(set(k) <= set(fam) for k in kin.values())


# ---- 1: close kin with a roof in the place
t1 = next_target(R)
fam1 = residents(R, t1["structure_id"])
sever(fam1)
other = next(h for h in built_R if h["i"] != t1["i"] and not set(residents(R, h["structure_id"])) & set(fam1))
other_soul = residents(R, other["structure_id"])[0]
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
             {"a": other_soul, "b": fam1[0]})
wR1, gR1 = raid(CR, R)
check("R 1: the burnt household lodges with its close kin in the same place (crowded)",
      gR1 is not None and all(home_of(c) == other["structure_id"] for c in fam1), str([home_of(c) for c in fam1]))
reg = blob_of(R).get(tg.BLOB_BURNT) or {}
check("R ... the burnt-out register keeps the day, the cause and where they shelter",
      all(reg.get(c, {}).get("refuge") == "kin" and reg[c]["day"] == TODAY and reg[c]["cause"] == "raid" for c in fam1),
      str({c: reg.get(c) for c in fam1}))
check("R ... each burnt-out soul has the memory", all(memories(c, f"mem_burnt_{c}") for c in fam1))
check("R ... they are not on the camp's register (a roof of kin is a roof)", not set(fam1) & set(tg.unhoused(conn, R)))
check("R ... the plot burnt, its Structure marked, no door", st_of(R, t1) == "burnt")

# ---- 2: an empty house
t2 = next_target(R)
fam2 = residents(R, t2["structure_id"])
sever(fam2)
empty_h = next(h for h in built_R if h["i"] not in (t1["i"], t2["i"], other["i"])
               and not set(residents(R, h["structure_id"])) & set(fam2))
for c in residents(R, empty_h["structure_id"]):
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": c})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": c})
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": c})
town_plots.set_plot_states(conn, R, {empty_h["i"]: "empty"}, since=TODAY)
k2 = alone(R, fam2)
wR2, gR2 = raid(CR, R)
check("R 2: with no kin to take them, the household takes an EMPTY house",
      k2 and all(home_of(c) == empty_h["structure_id"] for c in fam2) and st_of(R, empty_h) == "built",
      f"{k2} {[home_of(c) for c in fam2]} vs {empty_h['structure_id']}")

# ---- 3: the big roofs
t3 = next_target(R)
fam3 = residents(R, t3["structure_id"])
sever(fam3)
roofs = rb._roof_slots(conn, R)
k3 = alone(R, fam3)
wR3, gR3 = raid(CR, R)
if roofs:
    check("R 3: no kin and no empty house: the household shelters under the best BIG ROOF (church before hall)",
          k3 and all(home_of(c) == roofs[0][2] for c in fam3), f"{k3} {[home_of(c) for c in fam3]} vs {roofs[0]}")
else:
    note("R 3: the village has no raised big roof; the green is the next step (tested below)")
    check("R 3: no roof to be had: the green", k3 and set(fam3) <= set(tg.unhoused(conn, R)))

# ---- 4: the green
t4 = next_target(R)
fam4 = residents(R, t4["structure_id"])
sever(fam4)
k4 = alone(R, fam4)
_real_roofs = rb.BIG_ROOFS
rb.BIG_ROOFS = ()
try:
    wR4, gR4 = raid(CR, R)
finally:
    rb.BIG_ROOFS = _real_roofs
check("R 4: no roof at all: they camp on the green (registered unhoused, on the place's node)",
      k4 and set(fam4) <= set(tg.unhoused(conn, R)) and all(home_of(c) == R for c in fam4)
      and tg.camp(conn, R)["count"] >= len(fam4))

# ---- 5: the bailey while the raid lasts, then on
FORT_ID = next(iter(r[0] for r in rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
                                      "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id", {"c": CR})), None)
t5 = next_target(R)
fam5 = residents(R, t5["structure_id"])
sever(fam5)
import math  # noqa: E402
_xy_r = rb._xy(conn, R)
_xy_f = rb._xy(conn, FORT_ID) if FORT_ID else None
_near = bool(_xy_r and _xy_f and math.hypot(_xy_r[0] - _xy_f[0], _xy_r[1] - _xy_f[1]) <= rb.BAILEY_FLEE_UNITS)
check("R the real 'beside a castle' reads the distance: the county's fort within BAILEY_FLEE_UNITS, else none",
      _REAL_BESIDE(conn, R, CR) == (FORT_ID if _near else None), f"near={_near}")
rb._castle_beside = lambda conn_, sid_, county_: FORT_ID
try:
    wR5, gR5 = raid(CR, R)
finally:
    rb._castle_beside = lambda conn_, sid_, county_: None
check("R 5: while the raid lasts, the burnt-out of a place beside a castle are in its bailey (home_id stays the place, NEVER the fort)",
      FORT_ID is not None and gR5 is not None
      and all(loc_of(c) == FORT_ID and home_of(c) == R and home_of(c) != FORT_ID for c in fam5)
      and all((blob_of(R).get(tg.BLOB_BURNT) or {}).get(c, {}).get("refuge") == "bailey" for c in fam5),
      str([(loc_of(c), home_of(c)) for c in fam5]))
check("R ... and not on the green's register", not set(fam5) & set(tg.unhoused(conn, R)))
n_free = rb.raid_over(conn, wR5["id"], TODAY)
check("R ... when the raid ends they go on through the ordinary order (here a roof or the green, never still the bailey)",
      n_free == len(fam5) and all(loc_of(c) != FORT_ID and home_of(c) != FORT_ID for c in fam5),
      f"{n_free} {[(loc_of(c), home_of(c)) for c in fam5]}")
check("R ... and the register says where", all((blob_of(R).get(tg.BLOB_BURNT) or {}).get(c, {}).get("refuge")
                                              in ("roof", "green", "kin", "empty") for c in fam5))

# ===== P: the lord in the house; a half-burnt place ==================================================
print("\n-- P: the lord's roof; a place already half-burnt --")
# On v2-forged worlds county CR holds other v2 places besides R (VR); wall them so P isolates R alone.
for _pcr in P.values():
    if county_of(_pcr["id"]) == CR and _pcr["id"] != R:
        _bcr = blob_of(_pcr["id"])
        _bcr["walls_built"] = True
        set_blob(_pcr["id"], _bcr)
tP = next_target(R)
Pstruct = tP["structure_id"]
tg._move(conn, PID, Pstruct)                                   # the lord lodges in the very house the raid would burn
wP, gP = raid(CR, R)
check("P the house with the lord in it is passed over (the next is burnt)",
      st_of(R, tP) in ("built", "empty") and gP is not None and PID in residents(R, Pstruct))
check("P ... and he is not made a refugee", home_of(PID) == Pstruct)
alive_before = len([h for h in houses(R) if st_of(R, h) in ("built", "empty")])
w6, g6 = raid(CR, R, riders=1000, defenders=0)
left = [h for h in houses(R) if st_of(R, h) in ("built", "empty")]
note(f"a half-burnt place: {alive_before} standing, {len(left)} left after a six-house raid")
check("P a raid on a half-burnt place burns what is left, never more than stands",
      g6 is not None and g6["burnt"] == min(rb.RAID_BURN_MAX, alive_before - (1 if PID in residents(R, Pstruct) else 0))
      or (g6 is None and alive_before <= 1), str(g6))
# burn all that can burn
for _ in range(6):
    raid(CR, R, riders=1000, defenders=0)
un_x = unrest_of(CR)
wX, gX = raid(CR, R, riders=1000, defenders=0)
check("P a raid on a place with nothing left to burn burns nothing and raises no unrest",
      gX is None and unrest_of(CR) == un_x)

# ===== B: rebuilding ================================================================================
print("\n-- B: rebuilding at once, two months given timber; the grant is real timber --")
T_ = VT["id"]
ECON = {"counties": {CT: {"band": "enough", "folk_people": 1000, "folk_d": 10000, "ravaged_week": 0,
                          "stock": {"timber_load": 0.0}}}}
FIN = {}
rb._county_lord = lambda conn_, county_: PID                    # the player holds this county: nothing is granted for him
d0 = TODAY
hT0 = houses(T_)
tA, tB = None, None
wB1, gB1 = raid(CT, T_, riders=1, defenders=1000, day=d0)
tA = [h for h in houses(T_) if st_of(T_, h) == "burnt"][0]
wB2, gB2 = raid(CT, T_, riders=1, defenders=1000, day=d0)
burnt_T = sorted([h for h in houses(T_) if st_of(T_, h) == "burnt"], key=lambda h: h["i"])
tB = next(h for h in burnt_T if h["i"] != tA["i"])
famA = (blob_of(T_).get(tg.BLOB_REBUILD) or {}).get(str(tA["i"]), {}).get("fam") or []
famB = (blob_of(T_).get(tg.BLOB_REBUILD) or {}).get(str(tB["i"]), {}).get("fam") or []
check("B rebuilding STARTS AT ONCE: each burnt plot has its record the day it burnt, no labour yet",
      all(str(h["i"]) in (blob_of(T_).get(tg.BLOB_REBUILD) or {}) for h in (tA, tB))
      and (blob_of(T_)[tg.BLOB_REBUILD][str(tA["i"])]["start"] == d0), str(blob_of(T_).get(tg.BLOB_REBUILD)))
# the lord grants timber for house A only: the store holds 6 loads (one house's worth and a part)
st = econ.load(conn)
econ.county(st, CT)["stock"]["timber_load"] = 6.0
econ.save(conn, st)
store0 = float(econ.county(econ.load(conn), CT)["stock"]["timber_load"])
res = rb.grant_timber(conn, PID, T_, plot=tA["i"])
store1 = float(econ.county(econ.load(conn), CT)["stock"]["timber_load"])
recA = blob_of(T_)[tg.BLOB_REBUILD][str(tA["i"])]
check("B the grant moves REAL timber: the store loses exactly what the house's record gains",
      res["ok"] and res["houses"] == 1 and abs((store0 - store1) - rb.HOUSE_TIMBER) < 1e-6
      and abs(recA["have"] - rb.HOUSE_TIMBER) < 1e-6 and recA["ruling"] == "granted", f"{res} {store0}->{store1} {recA}")
res2 = rb.grant_timber(conn, PID, T_, plot=tA["i"])
check("B the grant asked twice grants once (the store does not move again)",
      not res2["ok"] and res2["reason"] == "nothing_to_grant"
      and float(econ.county(econ.load(conn), CT)["stock"]["timber_load"]) == store1, str(res2))
res3 = rb.grant_timber(conn, PID, T_, plot=tB["i"])
check("B a store short of a house's timber grants nothing (whole houses only)",
      not res3["ok"] and res3["reason"] == "short_timber"
      and float(econ.county(econ.load(conn), CT)["stock"]["timber_load"]) == store1, str(res3))
res4 = rb.grant_timber(conn, "someone_else", T_, plot=tB["i"])
check("B only the county's lord grants", not res4["ok"] and res4["reason"] == "not_yours")
un_b = unrest_of(CT)
rf = rb.refuse_timber(conn, PID, T_, plot=tB["i"])
rf2 = rb.refuse_timber(conn, PID, T_, plot=tB["i"])
check("B a refusal raises unrest once (and asked twice, not again)",
      rf["ok"] and rf["houses"] == 1 and unrest_of(CT) - un_b == rb.REFUSE_UNREST and not rf2["ok"],
      f"{rf} {rf2} {un_b}->{unrest_of(CT)}")


def month(k, only):
    return tg.month_step(conn, ECON, {}, FIN, datetime.date.fromordinal(d0 + 30 * k), only={only})


month(1, T_)
check("B a month on: the timbered house is not yet up (about two months)", st_of(T_, tA) == "burnt")
month(2, T_)
check("B two months on: the timbered house STANDS again (its Structure unmarked, a door)",
      st_of(T_, tA) == "built", st_of(T_, tA))
bA = json.loads(rows("MATCH (b:LocationNode {id: $id}) RETURN b.blob", {"id": tA["structure_id"]})[0][0] or "{}") \
    if tA["structure_id"] else {}
check("B ... its household is home (not still under kin's roof, the roof or on the green)",
      (not tA["structure_id"]) or all(home_of(c) == tA["structure_id"] for c in famA if c in famA)
      and not bA.get("plot_state"), f"{[home_of(c) for c in famA]}")
check("B ... and its record is spent", str(tA["i"]) not in (blob_of(T_).get(tg.BLOB_REBUILD) or {}))
check("B the house WITHOUT timber is slower: after two months it is still a ruin", st_of(T_, tB) == "burnt")
for k in range(3, 8):
    month(k, T_)
check("B ... still a ruin after seven months (a quarter of the pace: 240 days)", st_of(T_, tB) == "burnt")
month(8, T_)
month(9, T_)
check("B ... and it does stand in the end (the old 240-day wait is gone: it is the pace, not a wall)",
      st_of(T_, tB) == "built", st_of(T_, tB))
# an NPC lord grants what his store allows
rb._county_lord = lambda conn_, county_: "npc_lord_probe"
ECON["counties"][CT]["stock"]["timber_load"] = 50.0
wB3, gB3 = raid(CT, T_, riders=1, defenders=1000, day=d0 + 400)
tC = [h for h in houses(T_) if st_of(T_, h) == "burnt"][0]
month(14, T_)
recC = (blob_of(T_).get(tg.BLOB_REBUILD) or {}).get(str(tC["i"]))
check("B an NPC lord grants timber from his store at the month (the store lost what the record gained)",
      recC is not None and recC["ruling"] == "granted" and abs(recC["have"] - rb.HOUSE_TIMBER) < 1e-6
      and abs(ECON["counties"][CT]["stock"]["timber_load"] - (50.0 - rb.HOUSE_TIMBER)) < 1e-6, str(recC))
rb._county_lord = lambda conn_, county_: PID

# ===== L: the letter to the servant ===================================================================
print("\n-- L: a castle servant hears by letter --")
L = VL["id"]
FORT_L = next(iter(r[0] for r in rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
                                     "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id", {"c": CL})), None)
servants = []
for fort in [r[0] for r in rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]:
    for r_ in hr.fort_household_roles(conn, fort):
        if r_["cid"] != PID and not (set(r_["roles"]) & {"Player"}):
            servants.append((fort, r_["cid"]))
    if len(servants) >= 3:
        break
check("L cast: castle servants", len(servants) >= 2, str(len(servants)))
srv, srv2 = servants[0][1], servants[1][1]
tL = next_target(L)
famL = residents(L, tL["structure_id"])
sever(famL)
writerL = famL[0]
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": writerL, "b": srv})
before_letters = {l["id"] for l in pe.all_letters(conn)}
stress0 = stress_of(srv)
wL, gL = raid(CL, L)
mine = [l for l in pe.all_letters(conn) if l["id"] not in before_letters and l.get("recipient_cid") == srv
        and l.get("burnt_out")]
check("L the servant with burnt-out kin gets exactly ONE letter, from the kin, through the post",
      len(mine) == 1 and mine[0]["sender_cid"] == writerL and mine[0].get("origin") == "instrument", str(len(mine)))
check("L ... it is not delivered the day it is sent (it rides the post)",
      mine and mine[0].get("state") not in ("delivered_hand", "delivered_room", "read", "replied"), str(mine[0].get("state") if mine else None))
check("L ... it goes from the burnt place to the castle (real distance, real days)",
      mine and mine[0].get("from_place") != mine[0].get("to_place"), str((mine[0].get("from_place"), mine[0].get("to_place")) if mine else None))
check("L ... the letter carries FACTS for the model (draft or, with no model, the plain marker) - never a canned voice line",
      mine and (bool(mine[0].get("draft")) or mine[0].get("body") == pe.NO_LLM_MARKER), str(mine[0].get("body") if mine else None))
check("L nothing tells the lord (no letter, no word to the player from this)",
      not [l for l in pe.all_letters(conn) if l["id"] not in before_letters and l.get("recipient_cid") == PID
           and l.get("burnt_out")])
# delivery: she knows it and is sorry
if mine:
    now_m = rb._now_min(conn)
    pe._deliver_hand(conn, pe.load_letter(conn, mine[0]["id"]), now_m, None)
    check("L on delivery she KNOWS it: a memory of the burnt house", bool(memories(srv, f"mem_burnnews_{srv}")))
    check("L ... and she is sorry (stress rose)", stress_of(srv) > stress0, f"{stress0} -> {stress_of(srv)}")
    s_after = stress_of(srv)
    pe._receive_memory(conn, pe.load_letter(conn, mine[0]["id"]), now_m + 1)
    check("L ... once (the same letter received again changes nothing)", stress_of(srv) == s_after)
# dead kin / kin who serves nowhere: no letter
tL2 = next_target(L)
famL2 = residents(L, tL2["structure_id"])
sever(famL2)
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": famL2[0], "b": srv2})
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": srv2})
before_letters = {l["id"] for l in pe.all_letters(conn)}
raid(CL, L)
check("L kin who has died is sent no letter",
      not [l for l in pe.all_letters(conn) if l["id"] not in before_letters and l.get("recipient_cid") == srv2])
tL3 = next_target(L)
famL3 = residents(L, tL3["structure_id"])
sever(famL3)
townsman = next(c for h in houses(L) if h["structure_id"] and h["i"] != tL3["i"] and st_of(L, h) == "built"
                for c in residents(L, h["structure_id"]) if c not in famL3)
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": famL3[0], "b": townsman})
before_letters = {l["id"] for l in pe.all_letters(conn)}
raid(CL, L)
check("L kin who serves in no castle household is sent none (a townsman hears otherwise)",
      not [l for l in pe.all_letters(conn) if l["id"] not in before_letters and l.get("recipient_cid") == townsman])
# Step 1(a, b, c) & Step 2 & Argon 1 & 2: ordinary castle cook & guard, >=4 servants uncapped, replay day stamp,
# unique key, bailey-sheltering writer sending from the burnt place with travel time > 0 to a servant of THAT castle,
# dead bailey pruning, live timber draft facts, and retry_letters rebuilding facts & re-checking castle service.
from db import household_generator as hg  # noqa: E402
alt_l2 = ([(CL, p) for p in by_county.get(CL, []) if p["type"] == "Village" and p["id"] != L]
          + [(c, v) for c, v in others[4:] if c != V1_COUNTY])
if alt_l2:
    CL2, VL2 = alt_l2[0]
    L2 = VL2["id"]
    stamp_v2(L2)
    raise_all(L2)
else:
    CL2, L2 = CL, L
cook_cid, cook_fort = None, None
guard_cid = None
extra_srvs = []
all_forts = [r[0] for r in rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]
fort_order = ([FORT_L] if FORT_L and FORT_L in all_forts else []) + [f for f in all_forts if f != FORT_L]
for fort in fort_order:
    titled_f = {r_["cid"] for r_ in hr.fort_household_roles(conn, fort)}
    srv_f = rb._castle_servants(conn, hr._fort_resident_ids(conn, fort))
    if not srv_f:
        continue
    cmap_f = hr._char_map(conn, sorted(srv_f))
    for cid_ in sorted(srv_f):
        if cid_ in {PID, srv, srv2} or pe.place_of_char(conn, cid_) != fort:
            continue
        rk_ = hg.role_key_of((cmap_f.get(cid_) or {}).get("roles") or [])
        if cook_cid is None and cid_ not in titled_f and rk_ == "cook":
            cook_cid, cook_fort = cid_, fort
        elif guard_cid is None and cid_ not in titled_f and rk_ == "guard":
            guard_cid = cid_
        elif cid_ not in {cook_cid, guard_cid, *extra_srvs} and len(extra_srvs) < 2:
            extra_srvs.append(cid_)
    if cook_cid and guard_cid and len(extra_srvs) >= 2:
        break
fb_fort = FORT_L or FORT_ID or servants[0][0]
if cook_cid is None or guard_cid is None or len(extra_srvs) < 2:
    keep_places = {VA["id"], VB["id"], TOWN["id"], R, T_, L, L2, VS["id"]}
    for pl_ in {VA["id"], R, T_, L, L2}:
        keep_places.update(r[0] for r in rows(
            "MATCH (:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) RETURN b.id", {"s": pl_}))
    taken = {x for x in (PID, srv, srv2, cook_cid, guard_cid, *extra_srvs) if x}
    for (sc,) in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
            "AND coalesce(c.is_noble, false) = false AND NOT c.id IN $u "
            "AND NOT coalesce(c.home_id, '') IN $kp RETURN c.id ORDER BY c.id LIMIT 16",
            {"u": sorted(taken), "kp": sorted(keep_places)}):
        role_ = ["Household", "Cook"] if cook_cid is None else (
            ["Household", "Guard"] if guard_cid is None else ["Household", "Chambermaid"])
        conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": sc})
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": sc})
        conn.execute("MATCH (c:Character {id: $c}), (f:LocationNode {id: $f}) CREATE (c)-[:LOCATED_IN]->(f)",
                     {"c": sc, "f": fb_fort})
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $f, c.roles = $r, c.serves_cid = '', "
                     "c.council_of = ''", {"c": sc, "f": fb_fort, "r": role_})
        if sc not in rb._castle_servants(conn, [sc]):
            continue
        if cook_cid is None:
            cook_cid, cook_fort = sc, fb_fort
        elif guard_cid is None:
            guard_cid = sc
        elif len(extra_srvs) < 2:
            extra_srvs.append(sc)
        if cook_cid and guard_cid and len(extra_srvs) >= 2:
            break
four_srvs = [x for x in (cook_cid, guard_cid, *extra_srvs[:2]) if x]
check("L 1a: an ordinary castle cook (in OUTING_SERVANT_KEYS, outside fort_household_roles) is a castle servant",
      cook_cid is not None
      and cook_cid not in {r_["cid"] for r_ in hr.fort_household_roles(conn, cook_fort)}
      and rb._castle_servants(conn, [cook_cid]).get(cook_cid) == cook_fort,
      f"cook={cook_cid} fort={cook_fort}")
def next_peopled_target(sid):
    """Ensure the next house _burn_houses picks is peopled (any unpeopled edge lot ahead of it marked fallen)."""
    peopled = sorted(
        [h for h in houses(sid) if st_of(sid, h) == "built" and h["structure_id"]
          and residents(sid, h["structure_id"]) and PID not in residents(sid, h["structure_id"])],
        key=lambda h: (-h["founded"], h["i"]))
    if not peopled:
        return None
    pick = peopled[0]
    for h in houses(sid):
        if st_of(sid, h) in ("built", "empty") and (-h["founded"], h["i"]) < (-pick["founded"], pick["i"]):
            if PID not in (residents(sid, h["structure_id"]) if h["structure_id"] else []):
                town_plots.set_plot_states(conn, sid, {h["i"]: "fallen"}, since=TODAY)
    return pick


tL4 = next_peopled_target(L)
famL4 = residents(L, tL4["structure_id"])
sever(famL4)
writerL4 = famL4[0]
conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Cook']", {"c": writerL4})
for s_ in four_srvs:
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                 {"a": writerL4, "b": s_})
REPLAY_DAY = TODAY - 10
BAILEY_L = cook_fort or fb_fort
before_l4 = {l["id"] for l in pe.all_letters(conn)}
_saved_nollm = os.environ.pop("SOVEREIGN_NO_LLM", None)
if BAILEY_L:
    rb._castle_beside = lambda conn_, sid_, county_: BAILEY_L
try:
    wL4, gL4 = raid(CL, L, riders=1, defenders=1000, day=REPLAY_DAY)
finally:
    rb._castle_beside = lambda conn_, sid_, county_: None
    if _saved_nollm is not None:
        os.environ["SOVEREIGN_NO_LLM"] = _saved_nollm
cook_lts = [l for l in pe.all_letters(conn) if l["id"] not in before_l4 and l.get("recipient_cid") == cook_cid
            and l.get("burnt_out")]
batch_lts = [l for l in pe.all_letters(conn) if l["id"] not in before_l4 and l.get("recipient_cid") in set(four_srvs)
             and l.get("burnt_out")]
check("L 1a: an ordinary cook with burnt-out kin gets exactly ONE letter",
      len(cook_lts) == 1 and cook_lts[0]["sender_cid"] == writerL4, str(len(cook_lts)))
check("L step2: four castle servants in one burning all get letters (none dropped by drama caps)",
      len(four_srvs) == 4 and len(batch_lts) == 4 and {l["recipient_cid"] for l in batch_lts} == set(four_srvs),
      f"{len(batch_lts)}/{len(four_srvs)}")
check("L step2: a replayed raid dates its letter on the raid day (sent_minute stamped on REPLAY_DAY)",
      bool(cook_lts) and cook_lts[0]["sent_minute"] // 1440 == REPLAY_DAY,
      str(cook_lts[0].get("sent_minute") if cook_lts else None))
dup_lt = rb._mint_letter(conn, cook_cid, writerL4, ["x"], f"burnt|{L}|{REPLAY_DAY}|{cook_cid}", L, d_ord=REPLAY_DAY)
cook_lts_after = [l for l in pe.all_letters(conn) if l["id"] not in before_l4 and l.get("recipient_cid") == cook_cid
                  and l.get("burnt_out")]
check("L step2: minting a second letter for the same key is refused (never two letters for one key)",
      dup_lt is None and len(cook_lts_after) == 1)
if BAILEY_L:
    eta_l4 = pe.estimate_days(conn, cook_lts[0]["from_place"], cook_lts[0]["to_place"],
                              cook_lts[0]["sent_minute"]) if cook_lts else 0
    check("L 1b: bailey refugee with village Cook role keeps home_id on the burnt place and is never castle staff",
          all(home_of(c) == L and home_of(c) != BAILEY_L and loc_of(c) == BAILEY_L for c in famL4)
          and not rb._castle_servants(conn, famL4),
          str([(loc_of(c), home_of(c)) for c in famL4]))
    check("L argon1: a bailey-sheltering writer's letter to a servant of that castle has from_place = the burnt place and travel time > 0",
          BAILEY_L == cook_fort and bool(cook_lts) and loc_of(writerL4) == cook_fort
          and cook_lts[0].get("from_place") == L and cook_lts[0].get("to_place") == cook_fort and eta_l4 > 0,
          f"from={cook_lts[0].get('from_place') if cook_lts else None} to={cook_lts[0].get('to_place') if cook_lts else None} eta={eta_l4}")
clt0 = pe.load_letter(conn, cook_lts[0]["id"]) if cook_lts else {}
facts0 = ((clt0 or {}).get("draft") or {}).get("facts") or []
check("L 1c: when the rebuild record has no timber, the letter draft says so",
      rb.NO_TIMBER_FACT in facts0 and rb.TIMBER_GRANTED_FACT not in facts0, str(facts0))
st_l = econ.load(conn)
econ.county(st_l, CL)["stock"]["timber_load"] = 20.0
econ.save(conn, st_l)
gr_l = rb.grant_timber(conn, PID, L, plot=tL4["i"])
clt1 = pe.load_letter(conn, cook_lts[0]["id"]) if cook_lts else {}
facts1 = ((clt1 or {}).get("draft") or {}).get("facts") or []
check("L 1c: when timber is granted before the letter is drafted, the draft says timber was granted",
      gr_l["ok"] and rb.TIMBER_GRANTED_FACT in facts1 and rb.NO_TIMBER_FACT not in facts1, str(facts1))
if BAILEY_L:
    for dead_ref in famL4:
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": dead_ref})
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": dead_ref})
        conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": dead_ref})
    rb.raid_over(conn, wL4["id"], TODAY)
    check("L step2: dead bailey rows are pruned from the burnt_out register even when every refugee died",
          not (set(famL4) & set(blob_of(L).get(tg.BLOB_BURNT) or {})), str(blob_of(L).get(tg.BLOB_BURNT)))
FIN_L2 = {}
tL5 = next_peopled_target(L2)
check("L cast: standing peopled house for same-day NPC grant check", tL5 is not None and bool(tL5["structure_id"]))
if tL5 and tL5["structure_id"]:
    famL5 = residents(L2, tL5["structure_id"])
    sever(famL5)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                 {"a": famL5[0], "b": cook_cid})
    rb._county_lord = lambda conn_, county_: "npc_lord_probe"
    ECON_L = {"counties": {CL2: {"band": "enough", "folk_people": 1000, "folk_d": 10000, "ravaged_week": 1,
                                 "stock": {"timber_load": 50.0}}}}
    before_l5 = {l["id"] for l in pe.all_letters(conn)}
    _saved_nollm = os.environ.pop("SOVEREIGN_NO_LLM", None)
    try:
        tg.month_step(conn, ECON_L, {}, FIN_L2, datetime.date.fromordinal(TODAY - 5), only={L2})
    finally:
        rb._county_lord = lambda conn_, county_: PID
        if _saved_nollm is not None:
            os.environ["SOVEREIGN_NO_LLM"] = _saved_nollm
    npc_lts = [l for l in pe.all_letters(conn) if l["id"] not in before_l5 and l.get("recipient_cid") == cook_cid
               and l.get("burnt_out")]
    facts_npc = ((npc_lts[0] if npc_lts else {}).get("draft") or {}).get("facts") or []
    check("L 1c: when the NPC lord's grant lands the same day, the kin letter says timber was granted",
          len(npc_lts) == 1 and rb.TIMBER_GRANTED_FACT in facts_npc and rb.NO_TIMBER_FACT not in facts_npc,
          str(facts_npc))
# Argon 2: retry_letters rebuilds facts from the retry day's register & rebuild record, drops a servant who left
# castle service, deduplicates pending entries by key, and never mints a key that already has a letter.
tL6 = next_peopled_target(L2)
check("L cast: standing peopled house for retry_letters check", tL6 is not None and bool(tL6["structure_id"]))
if tL6 and tL6["structure_id"] and guard_cid:
    famL6 = residents(L2, tL6["structure_id"])
    sever(famL6)
    writerL6 = famL6[0]
    for s_ in (cook_cid, guard_cid):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                     {"a": writerL6, "b": s_})
    for h_ in houses(L2):
        if st_of(L2, h_) == "empty":
            town_plots.set_plot_states(conn, L2, {h_["i"]: "fallen"}, since=TODAY)
    RETRY_BURN_DAY = TODAY
    before_l6 = {l["id"] for l in pe.all_letters(conn)}
    _saved_post = pe.POST_ENABLED
    _saved_nollm = os.environ.pop("SOVEREIGN_NO_LLM", None)
    pe.POST_ENABLED = False
    if BAILEY_L:
        rb._castle_beside = lambda conn_, sid_, county_: BAILEY_L
    try:
        wL6, gL6 = raid(CL2, L2, riders=1, defenders=1000, day=RETRY_BURN_DAY)
    finally:
        pe.POST_ENABLED = _saved_post
        rb._castle_beside = lambda conn_, sid_, county_: None
        if _saved_nollm is not None:
            os.environ["SOVEREIGN_NO_LLM"] = _saved_nollm
    pend0 = list(blob_of(L2).get(tg.BLOB_LETTERS) or [])
    cook_pend = next((e for e in pend0 if e.get("servant") == cook_cid), None)
    check("L argon2: deferred letters wait on the place with fire-day bailey and no-timber facts",
          len(pend0) == 2 and cook_pend is not None
          and any("bailey" in f for f in (cook_pend.get("facts") or []))
          and rb.NO_TIMBER_FACT in (cook_pend.get("facts") or []),
          str(pend0))
    # Duplicate the cook's pending entry to prove pending deduplication by key; have guard_cid leave castle service.
    b6 = blob_of(L2)
    b6[tg.BLOB_LETTERS] = pend0 + ([dict(cook_pend)] if cook_pend else [])
    set_blob(L2, b6)
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": guard_cid})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": guard_cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": guard_cid, "l": VB["id"]})
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $l, c.roles = ['Peasant'], "
                 "c.serves_cid = '', c.council_of = ''", {"c": guard_cid, "l": VB["id"]})
    rb.raid_over(conn, wL6["id"], RETRY_BURN_DAY + 1)
    st_l2 = econ.load(conn)
    econ.county(st_l2, CL2)["stock"]["timber_load"] = 20.0
    econ.save(conn, st_l2)
    gr_l6 = rb.grant_timber(conn, PID, L2, plot=tL6["i"])
    ECON_R2 = {"counties": {CL2: {"band": "enough", "folk_people": 1000, "folk_d": 10000, "ravaged_week": 0,
                                  "stock": {"timber_load": 0.0}}}}
    # Month 1 while post is still down: guard_cid (left service) is dropped, duplicate key is deduplicated, and the
    # kept pending entry's facts are rebuilt for the current shelter, granted timber, and ended raid.
    pe.POST_ENABLED = False
    try:
        tg.month_step(conn, ECON_R2, {}, FIN_L2, datetime.date.fromordinal(RETRY_BURN_DAY + 30), only={L2})
    finally:
        pe.POST_ENABLED = _saved_post
    pend1 = list(blob_of(L2).get(tg.BLOB_LETTERS) or [])
    facts_m1 = (pend1[0].get("facts") or []) if pend1 else []
    check("L argon2: retry_letters drops a servant who left service, deduplicates by key, and refreshes shelter, timber, and raid-over facts",
          gr_l6["ok"] and len(pend1) == 1 and pend1[0].get("servant") == cook_cid
          and rb.TIMBER_GRANTED_FACT in facts_m1 and rb.NO_TIMBER_FACT not in facts_m1
          and rb.RAID_OVER_FACT in facts_m1 and not any("bailey" in f for f in facts_m1),
          str(pend1))
    # Month 2 with post up: the house finishes rebuilding, the household moves home, and the retried letter says so.
    _saved_nollm = os.environ.pop("SOVEREIGN_NO_LLM", None)
    try:
        tg.month_step(conn, ECON_R2, {}, FIN_L2, datetime.date.fromordinal(RETRY_BURN_DAY + 60), only={L2})
    finally:
        if _saved_nollm is not None:
            os.environ["SOVEREIGN_NO_LLM"] = _saved_nollm
    guard_retry = [l for l in pe.all_letters(conn) if l["id"] not in before_l6 and l.get("recipient_cid") == guard_cid
                   and l.get("burnt_out")]
    cook_retry = [l for l in pe.all_letters(conn) if l["id"] not in before_l6 and l.get("recipient_cid") == cook_cid
                  and l.get("burnt_out")]
    rlt = pe.load_letter(conn, cook_retry[0]["id"]) if cook_retry else {}
    facts_m2 = ((rlt or {}).get("draft") or {}).get("facts") or []
    check("L argon2: no retried letter is sent to a servant who left castle service",
          not guard_retry, str(guard_retry))
    check("L argon2: a retried letter after the household moved home says so (and says the raid is over and house rebuilt)",
          st_of(L2, tL6) == "built" and all(home_of(c) == tL6["structure_id"] for c in famL6)
          and len(cook_retry) == 1 and cook_retry[0].get("from_place") == L2
          and "The household is now back home in the rebuilt house." in facts_m2
          and rb.HOUSE_REBUILT_FACT in facts_m2 and rb.RAID_OVER_FACT in facts_m2
          and rb.NO_TIMBER_FACT not in facts_m2 and not any("bailey" in f for f in facts_m2),
          f"st={st_of(L2, tL6)} len={len(cook_retry)} facts={facts_m2}")
    b6 = blob_of(L2)
    b6[tg.BLOB_LETTERS] = [dict(cook_pend)] if cook_pend else []
    set_blob(L2, b6)
    again_sent = rb.retry_letters(conn, L2, RETRY_BURN_DAY + 60)
    cook_retry2 = [l for l in pe.all_letters(conn) if l["id"] not in before_l6 and l.get("recipient_cid") == cook_cid
                   and l.get("burnt_out")]
    check("L argon2: retry_letters never mints a key that already has a letter",
          again_sent == 0 and len(cook_retry2) == 1 and not (blob_of(L2).get(tg.BLOB_LETTERS) or []),
          f"again={again_sent} len={len(cook_retry2)}")

# ===== T: a soul burnt out twice ======================================================================
print("\n-- T: burnt out twice --")
S = VS["id"]
tS = next_target(S) or None
if tS is None or not tS["structure_id"]:
    raise_all(S)
hS = sorted([h for h in houses(S) if st_of(S, h) == "built" and h["structure_id"] and residents(S, h["structure_id"])],
            key=lambda h: (-h["founded"], h["i"]))
check("T cast: a village with peopled houses", len(hS) >= 4, str(len(hS)))
tS = hS[0]
famS = residents(S, tS["structure_id"])
sever(famS)
kinS = hS[1]
kin_soul = residents(S, kinS["structure_id"])[0]
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": kin_soul, "b": famS[0]})
raid(CS, S, day=d0)                                              # burnt out of the edge house: to kin's roof
check("T 1: burnt out, lodged with kin", all(home_of(c) == kinS["structure_id"] for c in famS))
# the kin's house is now the edge standing house (make it so): burn it
alive_S = [h for h in houses(S) if st_of(S, h) in ("built", "empty")]
others_hi = [h for h in alive_S if h["i"] != kinS["i"] and h["founded"] > kinS["founded"]]
for h in others_hi:
    town_plots.set_plot_states(conn, S, {h["i"]: "fallen"}, since=d0)
raid(CS, S, day=d0 + 20)
check("T 2: the kin's house burns with them in it: they are burnt out AGAIN (two plots burnt, none lost)",
      st_of(S, kinS) == "burnt" and all(home_of(c) != kinS["structure_id"] for c in famS)
      and all(home_of(c) for c in famS))
regS = blob_of(S).get(tg.BLOB_BURNT) or {}
check("T ... their record is the later burning's, and each burning left its memory",
      all(regS.get(c, {}).get("plot") == kinS["i"] and regS[c]["day"] == d0 + 20 for c in famS)
      and all(len(memories(c, f"mem_burnt_{c}")) == 2 for c in famS),
      str([len(memories(c, f"mem_burnt_{c}")) for c in famS]))
check("T ... both plots have their rebuild records",
      {str(tS["i"]), str(kinS["i"])} <= set((blob_of(S).get(tg.BLOB_REBUILD) or {})), "")

# ===== S: no settlers =================================================================================
print("\n-- S: no stranger household is minted --")
check("S the switch is OFF", tg.SETTLERS_MINT is False)
# On PLAN_FIT worlds TOWN may be an unfitted seat town (castle_fit.pending_fort -> _house_slots returns []);
# pick a growable v2 place with built + spare/empty house plots (TOWN first, else a non-pending Settlement, else VB).
from db import castle_fit as _cf_s  # noqa: E402
_s_cands = [TOWN] + sorted(
    [p for p in P.values() if p["type"] == "Settlement" and p["id"] != TOWN["id"]
     and p["id"] not in _raised and isinstance(p["blob"].get("setting"), dict)
     and county_of(p["id"]) and county_of(p["id"]) != V1_COUNTY],
    key=lambda p: p["id"],
) + [VB]
U, C_S = TOWN["id"], C1
for _sp in _s_cands:
    if _sp["type"] == "Settlement" and _cf_s.pending_fort(conn, _sp["id"]):
        continue
    if not tl.is_v2(blob_of(_sp["id"])):
        stamp_v2(_sp["id"])
    _hs = houses(_sp["id"])
    if any(st_of(_sp["id"], h) == "built" for h in _hs) and any(st_of(_sp["id"], h) in ("spare", "empty") for h in _hs):
        U, C_S = _sp["id"], county_of(_sp["id"])
        break
ECON_S = {"counties": {C_S: {"band": "plenty", "folk_people": 1000, "folk_d": 10000, "ravaged_week": 0}}}
FIN_S = {}
tg.month_step(conn, ECON_S, {}, FIN_S, datetime.date.fromordinal(d0 + 2000), only={U})
ECON_S["counties"][C_S]["folk_people"] = 3000          # the county's folk have tripled: a town that settles would
moved = tg.month_step(conn, ECON_S, {}, FIN_S, datetime.date.fromordinal(d0 + 2030), only={U})
check("S a town the county's folk have outgrown settles nobody", (moved.get(U) or {}).get("settled", 0) == 0, str(moved))
tg.SETTLERS_MINT = True
try:
    FIN_S2 = {}
    ECON_S["counties"][C_S]["folk_people"] = 1000
    tg.month_step(conn, ECON_S, {}, FIN_S2, datetime.date.fromordinal(d0 + 3000), only={U})
    ECON_S["counties"][C_S]["folk_people"] = 3000
    moved2 = tg.month_step(conn, ECON_S, {}, FIN_S2, datetime.date.fromordinal(d0 + 3030), only={U})
finally:
    tg.SETTLERS_MINT = False
check("S ... with the switch on it would have (the check is not vacuous)", (moved2.get(U) or {}).get("settled", 0) > 0,
      str(moved2))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f_ in FAILED:
        print("  " + f_)
sys.exit(1 if FAILED else 0)
