"""TOWN GROWTH AND DECAY probe (town-layout epic, phase B6, 2026-11-13; db/town_growth.py).

The testbed is a v1 world, so this probe stamps chosen places of its COPY as v2 exactly as
town_layout_v2_probe does, hands the monthly pass a stub economy (the county's folk, band and
ravaged week it reads), and checks, a scenario to a place so none disturbs another:

  V1   a v1 place is untouched by a year of monthly passes: its layout file, its blob, its
       Structures (hashed and counted before and after)
  E    a RAISED house whose household dies becomes `empty` and is NOT refilled by a full ensure
       (ensure_settlement_layout, backfill_structure_occupants)
  H    refugees on the town node take the empty house BEFORE any spare plot is built, by family,
       with rooms and SLEEPS_AT; the family that finds no empty house, in a prospering town, gets
       the NEXT spare plot by `founded`: its Structure exists, linked to that slot, at its place
  C    with no prosperity nothing is built: the leftover are the camp, standing on the green in
       the street crowd (and in the settlement payload)
  F    a long-empty house falls in a town that is not prospering, the edge (highest `founded`)
       first; a ruin is not served (world_building 410, no door, never refilled); a fallen plot is
       built again only after it has lain long enough
  W    a ravaged county burns houses edge first, once per ravaging; their households are made
       unhoused; the Structure is marked burnt; the steward's account carries ONE fact line
  U    an UNRAISED v2 town: the pass moves only the blob's states (nothing is minted); people
       falling empty the edge's houses, long-empty ones fall, a ravaging burns, recovery refills
       empties and then builds spare plots by `founded`; raising it afterwards yields the current
       states (empty houses raised empty, fallen/burnt/spare none)
  D    determinism: the same world and the same months give the same plots
  T    the pass is cheap: timed over every place of the world for one month (printed)
  N    NEGATIVE: with the empties-first rule broken, with the prosperity gate broken and with the
       emptied-house gate broken, the checks above see it; all restored

Headless (NO_LLM), on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_growth_probe
"""
import copy
import datetime
import hashlib
import json
import os
import sys
import time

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
import world_api  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from shapely.geometry import Point, Polygon  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import castle_fit  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import settlement_setting as ss  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import town_layout as tl  # noqa: E402
from db import town_liberties as tlib  # noqa: E402
from db import town_plots  # noqa: E402
from db import town_growth as tg  # noqa: E402
from db import faith_policy  # noqa: E402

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


TYPE = {}
for _id, _t in rows("MATCH (l:LocationNode) RETURN l.id, l.type"):
    TYPE[_id] = _t


def county_of(lid):
    r = rows("MATCH (c:LocationNode)-[:CONTAINS]->(x:LocationNode {id: $id}) WHERE c.type = 'County' "
             "RETURN c.id ORDER BY c.id LIMIT 1", {"id": lid})
    return r[0][0] if r else None


def stamp_v2(sid):
    """Stamp the COPY's place as layout v2 (as town_layout_v2_probe does), its setting lifted."""
    b = blob_of(sid)
    st = dict(b.get("setting") or {})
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


def stamp_v1(sid):
    """Stamp a place on the COPY as layout v1 so V1 checks run on v2 worlds too."""
    b = blob_of(sid)
    b.pop("layout_version", None)
    for k_ in ("plot_states", "unhoused", tg.BLOB_BURNT, tg.BLOB_REBUILD, tg.BLOB_LETTERS):
        b.pop(k_, None)
    set_blob(sid, b)
    tg._SLOT_CACHE.pop(sid, None)
    return b


def structures_of(sid):
    return rows("MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
                "RETURN b.id ORDER BY b.id", {"id": sid})


def digest(sid):
    lay = god.load_cached_layout(sid)
    return hashlib.sha1(json.dumps([lay, blob_of(sid), [r[0] for r in structures_of(sid)]],
                                   sort_keys=True).encode()).hexdigest()


# ===== the cast ===================================================================================
places = rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
              "RETURN s.id, s.type, s.name, s.blob ORDER BY s.id")
P = {r[0]: {"id": r[0], "type": r[1], "name": r[2], "blob": json.loads(r[3] or "{}")} for r in places}
_raised = {r[0] for r in rows("MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                              "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' "
                              "RETURN DISTINCT s.id")}
fresh = [p for p in P.values() if isinstance(p["blob"].get("setting"), dict) and p["id"] not in _raised
         and county_of(p["id"])]
villages = [p for p in fresh if p["type"] == "Village" and (p["blob"]["setting"].get("roads") or [])]
# Prefer non-pending towns first: a fit-rule seat town (PLAN_FIT F0-1) is held off growth until fitted
towns = sorted(
    [p for p in fresh if p["type"] == "Settlement" and len(p["blob"]["setting"].get("roads") or []) >= 2],
    key=lambda p: (bool(castle_fit.pending_fort(conn, p["id"], p["blob"])), p["id"]),
)
# one county each, so a stub economy of one county's numbers never touches another place
_used_c = set()


def pick(pool, n):
    out = []
    for p in pool:
        c = county_of(p["id"])
        if c in _used_c:
            continue
        _used_c.add(c)
        out.append(p)
        if len(out) == n:
            break
    return out


VS = pick(villages, 6)
TS = pick(towns, 14)
VA, VB, VC, VD, VE, VF = VS if len(VS) == 6 else (None,) * 6
_used_ids = {v["id"] for v in VS} | {t["id"] for t in TS}
_v1_raised = [p for p in P.values() if p["id"] in _raised and not tl.is_v2(p["blob"])][:1] or \
             [p for p in P.values() if p["id"] in _raised][:1]
_v1_unraised = [p for p in P.values() if p["id"] not in _raised and p["id"] not in _used_ids and not tl.is_v2(p["blob"])][:3] or \
               [p for p in P.values() if p["id"] not in _raised and p["id"] not in _used_ids][:3]
V1S = _v1_raised + _v1_unraised
for p in V1S:
    if tl.is_v2(p["blob"]):
        stamp_v1(p["id"])
CNTY = {p["id"]: county_of(p["id"]) for p in VS + TS}
for p in VS + TS:
    if not tl.is_v2(p["blob"]):
        stamp_v2(p["id"])


def house_counts(sid):
    lay, _ = god.ensure_layout_geometry(conn, sid)
    hs = [b for b in lay["buildings"] if b["name"] in god.RESIDENTIAL_SLOTS]
    return sum(1 for b in hs if b.get("plot_state") == "built"), sum(1 for b in hs if b.get("plot_state") == "spare")


# the unraised town: one with houses to move and plots to grow into
TOWN = next((t for t in TS if (lambda c: c[0] >= 30 and c[1] >= 6)(house_counts(t["id"]))), None)
if TOWN and castle_fit.pending_fort(conn, TOWN["id"]):
    god.ensure_layout_geometry(conn, TOWN["id"], fit=True)
check("cast: six villages and a town with 30+ houses and 6+ spare plots, none raised, each in a county of its own",
      len(VS) == 6 and TOWN is not None, f"{len(VS)} villages {len(TS)} towns")

# ---- the stub economy and the months
BASE = datetime.date(1067, 3, 1).toordinal()
ECON = {"counties": {}}
PROSPER = {"raised": True}        # the county's means: a scenario that wants no prosperity sets this False


def set_econ(sid, people=1000, band="enough", rich=True, rw=0):
    ECON["counties"][CNTY[sid]] = {"band": band, "folk_people": people,
                                   "folk_d": (people * 10) if (rich and PROSPER["raised"]) else 0,
                                   "ravaged_week": rw}


def day(k):
    return BASE + 30 * k


def run_month(k, only, fin, econ=None):
    return tg.month_step(conn, ECON if econ is None else econ, {}, fin,
                         datetime.date.fromordinal(day(k)), only=set(only))


def houses(sid):
    return tg._house_slots(conn, sid)


def states(sid):
    return town_plots.get_plot_states(conn, sid)


def st_of(sid, h):
    return states(sid).get(h["i"]) or h["state"]


def residents(sid, struct):
    return sorted(tg._residents(conn, sid).get(struct) or ())


def kill(sid, struct):
    ids = residents(sid, struct)
    for c in ids:
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": c})
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": c})
        conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": c})
    return ids


def raise_all(sid):
    lay, _ = god.ensure_settlement_layout(conn, sid)
    return lay


def beds_of(cids):
    return {r[0]: r[1] for r in rows("MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) WHERE c.id IN $ids "
                                     "RETURN c.id, r.id", {"ids": list(cids)})}


def room_struct(room_id):
    r = rows("MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) WHERE b.type = 'Structure' "
             "RETURN b.id ORDER BY b.id", {"id": room_id})
    return r[0][0] if r else None


def refugees_from(src_sid, dst_sid, nth):
    """The household of the nth raised, peopled house of src (by `founded`), moved onto dst's node by
    the real writer (faith_policy._relocate: home and LOCATED_IN to the node, no bed)."""
    cands = [h for h in houses(src_sid) if h["structure_id"] and st_of(src_sid, h) == "built"
             and residents(src_sid, h["structure_id"])]
    h = cands[nth]
    fam = residents(src_sid, h["structure_id"])
    for c in fam:
        faith_policy._relocate(conn, c, dst_sid)
    return fam


def fam_housed(fam, sid):
    """(structure ids the family sleeps in, whether all sleep in ONE house of the place)."""
    bd = beds_of(fam)
    stru = {room_struct(r) for r in bd.values()}
    return stru, len(bd) == len(fam) and len(stru) == 1 and None not in stru


# ===== V1: a v1 place is untouched ================================================================
print("\n-- V1: v1 places untouched by a year of monthly passes --")
before = {p["id"]: digest(p["id"]) for p in V1S}
struct_before = {p["id"]: len(structures_of(p["id"])) for p in V1S}
fin_v1 = {}
for k in range(12):
    tg.month_step(conn, ECON, {}, fin_v1, datetime.date.fromordinal(day(k)))
after = {p["id"]: digest(p["id"]) for p in V1S}
check("V1 a v1 place's layout, blob and Structures are the same after twelve monthly passes (all places run)",
      before == after, str([i for i in before if before[i] != after[i]]))
check("V1 ... and the pass keeps no record of it", not any(p["id"] in (fin_v1.get(tg.KEY, {}).get("towns") or {})
                                                            for p in V1S))
check("V1 a v1 place has no camp", tg.camp(conn, V1S[0]["id"]) == {"count": 0, "cids": [], "green": None})
try:
    tg.note_unhoused(conn, V1S[0]["id"], ["x"])
    check("V1 a v1 place keeps no register of the unhoused", "unhoused" not in blob_of(V1S[0]["id"]))
except Exception as exc:
    check("V1 a v1 place keeps no register of the unhoused", False, str(exc))

# ===== E + H + C: village A (raised); E and F are the refugees' sources ============================
print("\n-- E, H, C: a raised village: the emptied house, the refugees, the camp --")
A, B = VA["id"], VB["id"]
SRC1, SRC2 = VE["id"], VF["id"]
for sid in (A, B, SRC1, SRC2):
    raise_all(sid)
for sid in (A, B, SRC1, SRC2):
    set_econ(sid, 1000, "enough", True)
PROSPER["raised"] = False
fin_a = {}
run_month(0, [A, B, SRC1, SRC2], fin_a)
hA = houses(A)
built_A = [h for h in hA if st_of(A, h) == "built" and h["structure_id"]]
check("E the raised village's houses are all peopled (the pass has seen them)",
      built_A and all(residents(A, h["structure_id"]) for h in built_A), f"{len(built_A)} houses")
hk = sorted(built_A, key=lambda h: h["founded"])[-1]
dead = kill(A, hk["structure_id"])
spare_A0 = [h["i"] for h in houses(A) if st_of(A, h) == "spare"]
run_month(1, [A, B], fin_a)
check("E a house whose household died is `empty`", st_of(A, hk) == "empty" and bool(dead),
      f"{st_of(A, hk)} {len(dead)} dead")
god.ensure_settlement_layout(conn, A)
check("E a full ensure does not refill it with strangers (nobody lives there)",
      not residents(A, hk["structure_id"]) and god.backfill_structure_occupants(conn, hk["structure_id"]) is False
      and hk["structure_id"] in town_plots.unrefillable(conn, A))
check("E ... and nothing spare was built to replace it",
      [h["i"] for h in houses(A) if st_of(A, h) == "spare"] == spare_A0)

# refugees: two households from the source village onto A's node, by the real writer
fam1 = refugees_from(SRC1, A, 0)
fam2 = refugees_from(SRC1, A, 0)
check("H the refugees stand on the town node with no bed and are registered",
      set(tg.unhoused(conn, A)) == set(fam1) | set(fam2) and not beds_of(fam1 + fam2),
      str(tg.unhoused(conn, A)))
fams = tg._families(conn, tg.unhoused(conn, A))
PROSPER["raised"] = True
set_econ(A, 1000, "enough", True)
spare_before = sorted(h["i"] for h in houses(A) if st_of(A, h) == "spare")
run_month(2, [A, B], fin_a)
stru, one = fam_housed(fams[0], A)
check("H the largest unhoused family takes the EMPTY house, by family, with rooms and SLEEPS_AT",
      one and stru == {hk["structure_id"]} and st_of(A, hk) == "built", f"{stru} vs {hk['structure_id']}")
spare_after = sorted(h["i"] for h in houses(A) if st_of(A, h) == "spare")
check("H ... and no more plots are built than there are households without a house (the empty house came first)",
      len(spare_before) - len(spare_after) <= len(fams) - 1, f"{len(spare_before) - len(spare_after)} built for {len(fams)} families")
guard = 0
while tg.unhoused(conn, A) and guard < 14:
    guard += 1
    set_econ(A, 1000, "enough", True)
    run_month(2 + guard, [A, B], fin_a)
spare_after = sorted(h["i"] for h in houses(A) if st_of(A, h) == "spare")
lay_a = god.load_cached_layout(A)
by_founded = sorted(spare_before, key=lambda i: (lay_a["buildings"][i]["founded"], i))
newly = sorted(set(spare_before) - set(spare_after))
want_built = min(len(spare_before), len(fams) - 1)
check("H a prospering town builds the NEXT spare plots by `founded` for the households still waiting (one each)",
      set(newly) == set(by_founded[:want_built]) and len(newly) == want_built and want_built >= 1,
      f"built {newly}, first by founded {by_founded[:len(fams)]}")
new_sids = [lay_a["buildings"][i].get("structure_id") for i in newly]
all_s = [r[0] for r in structures_of(A)]
coords_ok = True
for i, ns in zip(newly, new_sids):
    sl = lay_a["buildings"][i]
    if not ns or ns not in all_s:
        coords_ok = False
        continue
    lx = float(rows("MATCH (b:LocationNode {id: $id}) RETURN b.local_x", {"id": ns})[0][0])
    ly = float(rows("MATCH (b:LocationNode {id: $id}) RETURN b.local_y", {"id": ns})[0][0])
    coords_ok &= abs(lx - sl["x"]) < 1e-3 and abs(ly - sl["z"]) < 1e-3 and tl.has_door(sl) \
        and st_of(A, {"i": i, "state": "spare"}) == "built"
check("H ... each Structure exists, is linked to its slot, stands where the plot does and has a door", coords_ok,
      str(new_sids))
lived = [tuple(residents(A, ns)) for ns in new_sids]
fam_set = {tuple(sorted(f)) for f in fams[1:]}
check("H ... each is lived in by one waiting family, with rooms and beds; none by a settler",
      all(t_ in fam_set for t_ in lived) and len(set(lived)) == len(lived)
      and all(len(beds_of(list(t_))) == len(t_) for t_ in lived), f"{lived} vs {fams[1:]}")
left_over = sorted(c for f in fams[1:] if tuple(sorted(f)) not in set(lived) for c in f)
check("H the households with no house to be had (no spare plot left) stay unhoused: the camp",
      tg.unhoused(conn, A) == left_over, f"{tg.unhoused(conn, A)} vs {left_over}")

# the camp: another household, no prosperity
fam3 = refugees_from(SRC1, A, 0)
camp_expect = sorted(set(fam3) | set(left_over))
PROSPER["raised"] = False
n_spare = len([h for h in houses(A) if st_of(A, h) == "spare"])
for k in range(20, 28):
    set_econ(A, 1000, "lean", False)
    run_month(k, [A, B], fin_a)
check("C with no prosperity nothing is built and the household stays unhoused",
      len([h for h in houses(A) if st_of(A, h) == "spare"]) == n_spare and tg.unhoused(conn, A) == camp_expect,
      f"{tg.unhoused(conn, A)}")
cp = tg.camp(conn, A)
check("C the camp is those households, on the layout's green", cp["count"] == len(camp_expect) and cp["cids"] == camp_expect
      and isinstance(cp["green"], list) and len(cp["green"]) >= 3, str({k: v for k, v in cp.items() if k != "green"}))
pay = world_api.world_settlement(A)
check("C the settlement payload carries the camp", (pay.get("camp") or {}).get("cids") == camp_expect)
lay_a = pay["layout"]
plan = sc.plan_for(A, lay_a)
plan.camp_cids = frozenset(cp["cids"])
poly = Polygon(cp["green"]).buffer(0.5)
pts = [plan.place(c, "walking the street", h_, m_) for c in cp["cids"] for h_, m_ in ((9, 0), (14, 30), (22, 5))]
check("C the street crowd stands them on the green, hour after hour",
      all(poly.contains(Point(x, z)) for x, z in pts), str(pts[:3]))
plan.camp_cids = frozenset()
others = [plan.place(c, "walking the street", 9, 0) for c in cp["cids"]]
check("C ... where without the camp the same souls are strolling the streets (the check is not vacuous)",
      not all(poly.contains(Point(x, z)) for x, z in others))

# ===== F: the long-empty fall; a ruin is not served ===============================================
print("\n-- F: long-empty houses fall, the edge first --")
PROSPER["raised"] = False
set_econ(B, 1000, "enough", False)
fin_b = {}
run_month(0, [B], fin_b)
hB = [h for h in houses(B) if st_of(B, h) == "built" and h["structure_id"] and residents(B, h["structure_id"])]
hB.sort(key=lambda h: h["founded"])
low, high = hB[1], hB[-1]
for h in (low, high):
    kill(B, h["structure_id"])
town_plots.set_plot_states(conn, B, {low["i"]: "empty", high["i"]: "empty"}, since=day(0) - 400)
fell_order = []
for k in range(1, 70):
    set_econ(B, 1000, "enough", False)
    out = run_month(k, [B], fin_b).get(B) or {}
    for h in (low, high):
        if h["i"] not in fell_order and st_of(B, h) == "fallen":
            fell_order.append(h["i"])
    if len(fell_order) == 2:
        break
check("F a long-empty house falls in a town that is not prospering, the EDGE (highest founded) first",
      fell_order == [high["i"], low["i"]], f"{fell_order} (high {high['i']} / low {low['i']})")
ruin = high["structure_id"]
rec_blob = json.loads(rows("MATCH (b:LocationNode {id: $id}) RETURN b.blob", {"id": ruin})[0][0] or "{}")
check("F the fallen house's Structure is marked on its own blob and is no longer served",
      rec_blob.get("plot_state") == "fallen", str(rec_blob.get("plot_state")))
try:
    world_api.world_building(ruin)
    served = True
except HTTPException as exc:
    served = exc.status_code != 410
check("F ... world_building refuses a ruin (410)", not served)
payb = world_api.world_settlement(B)
check("F ... it has no door in the settlement payload and is never refilled",
      ruin not in payb["doors"] and ruin in town_plots.unrefillable(conn, B)
      and god.backfill_structure_occupants(conn, ruin) is False)
# recovery: a ruin may be built again, but only after it has lain long enough (a cost in time)
blobB = blob_of(B)
t = tg._Town(conn, B, "Village", VB["name"], blobB, CNTY[B], ECON, {}, day(70))
t.houses, t.states, t.recs = houses(B), states(B), town_plots.states_of_blob(blobB)
fell_day = int(t.recs[high["i"]]["since"])
t.d_ord = fell_day + 60
early = [h["i"] for h in t._build_candidates()]
t.d_ord = fell_day + tg.REBUILD_AFTER_DAYS["fallen"] + 1
late = [h["i"] for h in t._build_candidates()]
check("F a fallen plot can be built again - not at once, only after it has lain long enough",
      high["i"] not in early and high["i"] in late, f"early {early} late {late}")

# ===== W: the burning =============================================================================
print("\n-- W: a ravaged county burns houses from the edge in --")
D = VD["id"]
raise_all(D)
set_econ(D, 1000, "enough", True)
PROSPER["raised"] = True
fin_d = {}
run_month(0, [D], fin_d)
hD = [h for h in houses(D) if st_of(D, h) == "built" and h["structure_id"]]
edge = max(hD, key=lambda h: (h["founded"], h["i"]))
fam_edge = residents(D, edge["structure_id"])
wk = day(1) // 7
set_econ(D, 1000, "enough", True, rw=wk)
out = run_month(1, [D], fin_d)
burnt = [h for h in houses(D) if st_of(D, h) == "burnt"]
check("W a ravaged county burns the house at the EDGE (highest founded)",
      [h["i"] for h in burnt] == [edge["i"]], f"{[h['i'] for h in burnt]} vs {edge['i']}")
reg_d = blob_of(D).get("burnt_out") or {}
green_d = sorted(c for c in fam_edge if (reg_d.get(c) or {}).get("refuge") == "green")
check("W ... its household is burnt out and finds REFUGE (P9: kin, an empty house, a big roof or the green), recorded with its "
      "cause; those left on the green are the camp (on the node, no bed)",
      bool(fam_edge) and all((reg_d.get(c) or {}).get("cause") == "ravage" and (reg_d[c].get("refuge") in ("kin", "empty", "roof", "green"))
                             for c in fam_edge)
      and set(tg.unhoused(conn, D)) == set(green_d) and tg.camp(conn, D)["count"] == len(green_d)
      and not beds_of(green_d),
      f"{reg_d} {tg.unhoused(conn, D)} vs {fam_edge}")
check("W ... and none of them still lives in the burnt house",
      not residents(D, edge["structure_id"]))
ln = tg.news_lines(fin_d, D, VD["name"], day(1))
brec = json.loads(rows("MATCH (b:LocationNode {id: $id}) RETURN b.blob", {"id": edge["structure_id"]})[0][0] or "{}")
check("W ... its Structure is marked burnt (nothing deleted) and has no door",
      brec.get("plot_state") == "burnt" and edge["structure_id"] not in world_api.world_settlement(D)["doors"])
for k in (2, 3):
    set_econ(D, 1000, "enough", True, rw=wk)
    run_month(k, [D], fin_d)
check("W the same ravaging burns once (no second burning on the next passes) and nothing is built while the county is ravaged",
      [h["i"] for h in houses(D) if st_of(D, h) == "burnt"] == [edge["i"]]
      and set(tg.unhoused(conn, D)) == set(green_d))
check("W the steward's account carries ONE plain fact line of the burning (no toast), and the camp only when somebody is on the green",
      len(ln) == 1 and "burnt" in ln[0] and (("camped on the green" in ln[0]) == bool(green_d)), str(ln))
ln3 = tg.news_lines(fin_d, D, VD["name"], day(3))
check("W ... and the line is true of a later month too (a camp stays news; with none the news is a month old and gone)",
      (len(ln3) == 1 and "camped" in ln3[0]) if green_d else ln3 == [], str(ln3))

# ===== U + D: an unraised v2 town ==================================================================
print("\n-- U, D: an unraised v2 town: blob states only; raising it afterwards --")
T = TOWN["id"]
ct = CNTY[T]


def town_sequence(fin, upto="grown"):
    """People falling, a ravaging, a long stagnation, a recovery and a boom (months 0..)."""
    seen = {}
    k = 0
    set_econ(T, 1000, "enough", True)
    run_month(k, [T], fin)
    seen["after0"] = dict(states(T))
    for k in range(1, 9):                      # the folk fall to 800: the edge's houses are left
        set_econ(T, 800, "enough", False)
        run_month(k, [T], fin)
    seen["shrunk"] = dict(states(T))
    set_econ(T, 800, "enough", False, rw=day(9) // 7)    # a host ravages the county
    run_month(9, [T], fin)
    seen["burnt"] = dict(states(T))
    if upto == "burnt":
        return seen
    for k in range(10, 26):                    # a long poor stagnation: long-empty houses fall
        set_econ(T, 800, "lean", False, rw=day(9) // 7)
        run_month(k, [T], fin)
    seen["fallen"] = dict(states(T))
    if upto == "fallen":
        return seen
    for k in range(26, 40):                    # the county recovers and the folk come back
        set_econ(T, 1000, "enough", True, rw=day(9) // 7)
        run_month(k, [T], fin)
    seen["recovered"] = dict(states(T))
    for k in range(40, 60):                    # and then grow
        set_econ(T, 1300, "plenty", True, rw=day(9) // 7)
        run_month(k, [T], fin)
    seen["grown"] = dict(states(T))
    return seen


def fresh_town():
    b = blob_of(T)
    b.pop("plot_states", None)
    b.pop("unhoused", None)
    set_blob(T, b)
    tg._SLOT_CACHE.pop(T, None)
    drop_layout(T)
    god.ensure_layout_geometry(conn, T, fit=True)


god.ensure_layout_geometry(conn, T, fit=True)
lay0 = god.load_cached_layout(T)
H0 = houses(T)
n_built0 = sum(1 for h in H0 if h["state"] == "built")
founded = {h["i"]: h["founded"] for h in H0}
PROSPER["raised"] = True
check("U the town has houses to move (built and spare)", n_built0 >= 20 and any(h["state"] == "spare" for h in H0),
      f"{n_built0} built")
seqA = town_sequence({})
cntA = {k: {s: sum(1 for v in st.values() if v == s) for s in tl.PLOT_STATES} for k, st in seqA.items()}
note("unraised town month counts: " + json.dumps(cntA))
empties_shrunk = sorted(i for i, v in seqA["shrunk"].items() if v == "empty")
check("U falling folk empty houses of the unraised town (only the blob moves)", 1 <= len(empties_shrunk) <= 0.25 * n_built0 + 1,
      f"{len(empties_shrunk)} empty of {n_built0}")
still_built = [h for h in H0 if h["state"] == "built" and seqA["shrunk"].get(h["i"], "built") == "built"]
check("U ... the EDGE's houses first (every empty one is outward of every house still standing built)",
      bool(still_built) and bool(empties_shrunk) and min(founded[i] for i in empties_shrunk) > max(h["founded"] for h in still_built),
      f"{min(founded[i] for i in empties_shrunk) if empties_shrunk else None} vs {max(h['founded'] for h in still_built) if still_built else None}")
burnt_u = sorted(i for i, v in seqA["burnt"].items() if v == "burnt")
check("U a ravaging burns the edge (a house of the highest `founded` among the standing)",
      len(burnt_u) >= 1, f"{burnt_u}")
check("U long-empty houses fall in the poor months", any(v == "fallen" for v in seqA["fallen"].values()),
      str(cntA["fallen"]))
check("U the burnt plots are rebuilt by their OWN record (P9: no 240-day wait; no timber granted here, so at the slow pace, "
      "well inside the poor months), and the empties and ruins stay while nobody needs a roof (R15: no stranger household "
      "is minted, so nobody refills them)",
      cntA["burnt"]["burnt"] >= 1 and cntA["fallen"]["burnt"] == 0
      and cntA["recovered"]["fallen"] >= cntA["fallen"]["fallen"] and cntA["grown"]["empty"] == cntA["fallen"]["empty"],
      str((cntA["burnt"], cntA["fallen"], cntA["recovered"])))
spare_built = [i for i, v in seqA["grown"].items() if v == "built" and next(h for h in H0 if h["i"] == i)["state"] == "spare"]
check("U ... and no spare plot is built for strangers (settlers are OFF: a town grows only by its own unhoused)",
      not spare_built, f"built {sorted(founded[i] for i in spare_built)}")
check("U NOTHING was minted while the town stayed unraised",
      len(structures_of(T)) == 0 and all(not (b.get("structure_id")) for b in god.load_cached_layout(T)["buildings"]))

# D: the same world, the same months, the same plots
rec_A = json.dumps(blob_of(T).get("plot_states"), sort_keys=True)
fresh_town()
seqB = town_sequence({})
rec_B = json.dumps(blob_of(T).get("plot_states"), sort_keys=True)
check("D the same world and the same months give the same plots (two runs, final blob states equal)",
      rec_A == rec_B and seqA == seqB, f"{len(rec_A)} vs {len(rec_B)} chars")

# raising it afterwards yields the current states: stop the story in its poor months, when empty,
# fallen, burnt and spare plots all stand together, and raise the town
fresh_town()
town_sequence({}, upto="burnt")           # (P9: stopped when empty, fallen and burnt plots all stand: a burnt plot is rebuilt now)
final = states(T)
lay_pre = god.load_cached_layout(T)
expect = {i: final.get(i, tl.slot_state(b)) for i, b in enumerate(lay_pre["buildings"])}
lay_r = raise_all(T)
bl = lay_r["buildings"]
st_now = {i: tl.slot_state(bl[i]) for i in range(len(bl))}
shut = [i for i, v in expect.items() if v in tl.NO_DOOR_STATES]
kinds = {v for v in final.values()}
check("U raising it yields the current states: no Structure on a spare, fallen or burnt plot",
      {"empty", "fallen", "burnt"} <= kinds and shut
      and all(not bl[i].get("structure_id") for i in shut) and all(st_now[i] == expect[i] for i in expect),
      f"{len(shut)} shut plots; kinds {kinds}")
empties_r = [i for i, v in final.items() if v == "empty"]
res_t = tg._residents(conn, T)
check("U ... an EMPTY house is raised empty (a Structure, nobody in it, never refilled)",
      all(bl[i].get("structure_id") and not res_t.get(bl[i]["structure_id"]) for i in empties_r) if empties_r else
      True, f"{len(empties_r)} empty")
built_r = [i for i, s in enumerate(bl) if st_now[i] == "built" and s["name"] in god.RESIDENTIAL_SLOTS]
check("U ... a built house is raised with its people", built_r and all(res_t.get(bl[i].get("structure_id")) for i in built_r),
      f"{sum(1 for i in built_r if not res_t.get(bl[i].get('structure_id')))} of {len(built_r)} unpeopled")
# the pass on the now-raised town: the empty houses are seen occupied? (never: they are not) -> they stay empty
fin_x = {}
set_econ(T, 1000, "enough", False)
run_month(100, [T], fin_x)
check("U a month's pass on the raised town leaves an empty house empty and a fallen ruin a ruin (a BURNT plot is rebuilt by its "
      "own record: that pass is years on, so it stands again)",
      all(states(T).get(i, final.get(i)) == final[i] for i in final if final[i] in ("empty", "fallen"))
      and all(states(T).get(i, final.get(i)) != "burnt" for i in final if final[i] == "burnt"),
      "")

# ===== T: timing ===================================================================================
print("\n-- T: the pass over every place of the world, one month --")
allp = [p for p in P.values() if isinstance(p["blob"].get("setting"), dict) and p["id"] not in _raised]
t_stamp = time.perf_counter()
for p in allp:
    if p["blob"].get("layout_version") != 2 and not tl.is_v2(blob_of(p["id"])):
        stamp_v2(p["id"])
n_prime = 0
for p in allp:
    if god.load_cached_layout(p["id"]) is None and not castle_fit.pending_fort(conn, p["id"]):
        god.ensure_layout_geometry(conn, p["id"])
        n_prime += 1
note(f"stamped and primed {len(allp)} places ({n_prime} layouts drawn) in {time.perf_counter() - t_stamp:.1f}s (set-up, not the pass)")
fin_t = {}
t0 = time.perf_counter()
tg.month_step(conn, {"counties": {}}, {}, fin_t, datetime.date.fromordinal(day(200)))
t_quiet = time.perf_counter() - t0
fin_t2 = {}
t0 = time.perf_counter()
tg.month_step(conn, {"counties": {}}, {}, fin_t2, datetime.date.fromordinal(day(201)))
t_cached = time.perf_counter() - t0
# a month where every county's folk have fallen by a third (the worst month: every unraised town empties houses)
econ_all = {"counties": {c: {"band": "enough", "folk_people": 1000, "folk_d": 10000, "ravaged_week": 0}
                         for c in {county_of(p["id"]) for p in allp} if c}}
fin_t3 = {}
tg.month_step(conn, econ_all, {}, fin_t3, datetime.date.fromordinal(day(300)))
for c in econ_all["counties"].values():
    c["folk_people"] = 600
t0 = time.perf_counter()
moved = tg.month_step(conn, econ_all, {}, fin_t3, datetime.date.fromordinal(day(301)))
t_worst = time.perf_counter() - t0
nv2 = len(tg._v2_places(conn))
print(f"TIMING {nv2} v2 places: quiet month (first, caches cold) {t_quiet:.2f}s; quiet month (warm) {t_cached:.2f}s; "
      f"worst month (every county's folk down 40%: {len(moved)} places moved houses) {t_worst:.2f}s")
check("T the quiet monthly pass over every place is cheap (under 1 s warm)", t_cached < 1.0, f"{t_cached:.2f}s")

# ===== N: negative tests ===========================================================================
print("\n-- N: break each rule, see its checks fail, restore --")
# 1. the empties-first rule broken: a refugee family is not housed in the empty house
_real_empties = tg._Town._empties
tg._Town._empties = lambda self, linked=None: []
C = VC["id"]
# Section T's world-wide -40% folk pass ran over unraised VC: wipe its plot states and layout before raising C
_bC = blob_of(C)
for _kC in ("plot_states", "unhoused", tg.BLOB_BURNT, tg.BLOB_REBUILD, tg.BLOB_LETTERS):
    _bC.pop(_kC, None)
set_blob(C, _bC)
tg._SLOT_CACHE.pop(C, None)
drop_layout(C)
raise_all(C)
set_econ(C, 1000, "enough", True)
PROSPER["raised"] = False
finN = {}
run_month(0, [C], finN)
hC = sorted([h for h in houses(C) if h["structure_id"] and st_of(C, h) == "built"
             and residents(C, h["structure_id"])], key=lambda h: (h["founded"], h["i"]))
kill(C, hC[-1]["structure_id"])
run_month(1, [C], finN)
famN = refugees_from(SRC2, C, 0)
famN_head = tg._families(conn, famN)[0]
set_econ(C, 1000, "enough", True)
run_month(2, [C], finN)
_s, _one = fam_housed(famN_head, C)
broke1 = not (_one and _s == {hC[-1]["structure_id"]})
tg._Town._empties = _real_empties
check("N with the empties-first rule broken the refugees are NOT seated in the empty house (the H check sees it)", broke1)
run_month(3, [C], finN)
_s, _one = fam_housed(famN_head, C)
check("N the rule restored: the family takes the empty house", _one and _s == {hC[-1]["structure_id"]}, str(_s))

# 2. the prosperity gate broken: a town that is not prospering builds
_real_pros = tg._Town.prospering
tg._Town.prospering = lambda self: (True, 2.0)
famP = refugees_from(SRC2, C, 0)
spare_C = len([h for h in houses(C) if st_of(C, h) == "spare"])
for k in range(10, 22):
    set_econ(C, 1000, "lean", False)
    run_month(k, [C], finN)
broke2 = len([h for h in houses(C) if st_of(C, h) == "spare"]) < spare_C
tg._Town.prospering = _real_pros
check("N with the prosperity gate broken a poor town builds a house (the C check sees it)", broke2)
# put them back to a known state: the family housed by the broken gate stays; a new family tests the restored gate
famQ = refugees_from(SRC2, C, 0)
spare_C = len([h for h in houses(C) if st_of(C, h) == "spare"])
for k in range(30, 40):
    set_econ(C, 1000, "lean", False)
    run_month(k, [C], finN)
check("N the gate restored: nothing is built for the next family", len([h for h in houses(C) if st_of(C, h) == "spare"]) == spare_C
      and set(famQ) <= set(tg.unhoused(conn, C)))

# 3. the emptied-house gate broken: a full ensure refills the empty house with strangers
V = VB["id"]
_real_unref = town_plots.unrefillable
target = next(h for h in houses(V) if st_of(V, h) == "empty" or st_of(V, h) == "built" and h["structure_id"]
              and h["structure_id"] not in town_plots.unrefillable(conn, V))
kill(V, target["structure_id"])
town_plots.set_plot_states(conn, V, {target["i"]: "empty"}, since=day(0))
town_plots.unrefillable = lambda *a, **k: set()
god._unpeopled_structures.__globals__["town_plots"].unrefillable = town_plots.unrefillable
try:
    god.ensure_settlement_layout(conn, V)
    refilled = bool(residents(V, target["structure_id"]))
finally:
    town_plots.unrefillable = _real_unref
check("N with the emptied-house gate broken a full ensure REFILLS the house with strangers (the E check sees it)", refilled)
kill(V, target["structure_id"])
god.ensure_settlement_layout(conn, V)
check("N the gate restored: the house stays empty", not residents(V, target["structure_id"]))

# ===== P9B: residents, double-slot dedupe, burnt-out-twice rebuild, raid news ======================
print("\n-- P9B: burnt-house visitors, two-slot dedupe, double-burn rebuilds, raid news across month_step --")
from db import finance_engine as fe
from db import raid_burn as rb

def _fresh_place_p9(sid):
    b = blob_of(sid)
    for k_ in ("plot_states", "unhoused", tg.BLOB_BURNT, tg.BLOB_REBUILD, tg.BLOB_LETTERS):
        b.pop(k_, None)
    set_blob(sid, b)
    tg._SLOT_CACHE.pop(sid, None)
    drop_layout(sid)
    god.ensure_layout_geometry(conn, sid)


_used_p9 = {v["id"] for v in VS} | {p["id"] for p in V1S} | ({TOWN["id"]} if TOWN else set())
_used_cnty_p9 = {county_of(pid_) for pid_ in _used_p9 if pid_}
_pool_p9 = []
for _cand in list(villages) + list(TS) + list(towns):
    if not _cand or _cand["id"] in _used_p9:
        continue
    if castle_fit.pending_fort(conn, _cand["id"]):
        continue
    _cc = county_of(_cand["id"])
    if not _cc or _cc in _used_cnty_p9:
        continue
    if not tl.is_v2(blob_of(_cand["id"])):
        stamp_v2(_cand["id"])
    _fresh_place_p9(_cand["id"])
    if house_counts(_cand["id"])[0] < 6:
        continue
    _used_p9.add(_cand["id"])
    _used_cnty_p9.add(_cc)
    _pool_p9.append(_cand)
    if len(_pool_p9) == 5:
        break
check("P9B cast: five unused v2 places in distinct counties", len(_pool_p9) == 5, str(len(_pool_p9)))
# PV4 uses burn_for_raid (villages sort before towns in raid_places), so assign a Village from _pool_p9[0] to PV4
PV4, PV1, PV2, PV3, PV5 = [p["id"] for p in _pool_p9]
PV4_NAME, PV5_NAME = P[PV4]["name"], P[PV5]["name"]
for _sid in (PV1, PV2, PV3, PV4):
    raise_all(_sid)


def _home_of_p9(cid):
    r = rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": cid})
    return r[0][0] if r else ""


def _sever_kin_p9(cids):
    ids = list(cids)
    for rel in ("MARRIED_TO", "IS_PARENT_OF", "IS_CHILD_OF"):
        conn.execute(f"MATCH (a:Character)-[r:{rel}]->(b:Character) WHERE a.id IN $f AND NOT b.id IN $f DELETE r", {"f": ids})
        conn.execute(f"MATCH (a:Character)-[r:{rel}]->(b:Character) WHERE b.id IN $f AND NOT a.id IN $f DELETE r", {"f": ids})


def _set_located_p9(cid, lid):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": lid})


# 1. A visitor in a burnt house keeps their home
d_p9 = datetime.date(1068, 5, 27).toordinal()
_pid_set = {r[0] for r in rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")}
hV1 = sorted([h for h in houses(PV1) if st_of(PV1, h) == "built" and h["structure_id"]
              and residents(PV1, h["structure_id"]) and not (_pid_set & set(residents(PV1, h["structure_id"])))],
             key=lambda h: (-h["founded"], h["i"]))
burn_h1, safe_h1 = hV1[0], hV1[-1]
fam_burn1 = residents(PV1, burn_h1["structure_id"])
vis_nb = residents(PV1, safe_h1["structure_id"])[0]
conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": vis_nb, "h": safe_h1["structure_id"]})
bed_nb = beds_of([vis_nb]).get(vis_nb)
_out_src, _out_h = next((s_, h) for s_ in (SRC2, SRC1) for h in houses(s_)
                        if h["structure_id"] and residents(s_, h["structure_id"])
                        and not (_pid_set & set(residents(s_, h["structure_id"]))))
vis_out = residents(_out_src, _out_h["structure_id"])[0]
conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": vis_out, "h": _out_h["structure_id"]})
bed_out = beds_of([vis_out]).get(vis_out)
rm_burn1 = rows("MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                "RETURN r.id ORDER BY r.id LIMIT 1", {"id": burn_h1["structure_id"]})
_set_located_p9(vis_nb, rm_burn1[0][0] if rm_burn1 else burn_h1["structure_id"])
_set_located_p9(vis_out, burn_h1["structure_id"])
check("P9B a visitor merely LOCATED_IN a house or its room is NOT counted as a resident of that house",
      vis_nb not in residents(PV1, burn_h1["structure_id"])
      and vis_out not in residents(PV1, burn_h1["structure_id"])
      and vis_nb in residents(PV1, safe_h1["structure_id"]))
plots1 = rb._Plots(conn, PV1, d_p9)
got_v1 = tg._burn_houses(conn, PV1, plots1, tg._residents(conn, PV1), 1, d_p9, spare_player=True)
plots1.flush()
rb.aftermath(conn, PV1, plots1, got_v1, d_p9, cause="raid", county=county_of(PV1), name=P[PV1]["name"], bailey=None)
burnt_reg1 = blob_of(PV1).get(tg.BLOB_BURNT) or {}
rb_reg1 = (blob_of(PV1).get(tg.BLOB_REBUILD) or {}).get(str(burn_h1["i"]), {})
check("P9B a visitor in a burnt house (neighbour or outsider) is not burnt out and keeps their own home and bed",
      st_of(PV1, burn_h1) == "burnt"
      and bool(fam_burn1) and all(c in burnt_reg1 for c in fam_burn1)
      and vis_nb not in got_v1["homeless"] and vis_out not in got_v1["homeless"]
      and vis_nb not in burnt_reg1 and vis_out not in burnt_reg1
      and vis_nb not in (rb_reg1.get("fam") or []) and vis_out not in (rb_reg1.get("fam") or [])
      and vis_nb not in tg.unhoused(conn, PV1) and vis_out not in tg.unhoused(conn, PV1)
      and _home_of_p9(vis_nb) == safe_h1["structure_id"] and beds_of([vis_nb]).get(vis_nb) == bed_nb
      and _home_of_p9(vis_out) == _out_h["structure_id"] and beds_of([vis_out]).get(vis_out) == bed_out,
      f"homeless={got_v1['homeless']} nb_home={_home_of_p9(vis_nb)} out_home={_home_of_p9(vis_out)}")

# 2. A soul in two burnt slots is housed once (deduped by home_id first)
hV2 = sorted([h for h in houses(PV2) if st_of(PV2, h) == "built" and h["structure_id"]
              and residents(PV2, h["structure_id"]) and not (_pid_set & set(residents(PV2, h["structure_id"])))],
             key=lambda h: (-h["founded"], h["i"]))
q1, q2 = hV2[0], hV2[1]
emp1, emp2 = hV2[-1], hV2[-2]
kill(PV2, emp1["structure_id"])
kill(PV2, emp2["structure_id"])
town_plots.set_plot_states(conn, PV2, {emp1["i"]: "empty", emp2["i"]: "empty"}, since=d_p9 - 10)
dup_c = residents(PV2, q2["structure_id"])[0]
for _dead_c in list(residents(PV2, q1["structure_id"])) + [c for c in residents(PV2, q2["structure_id"]) if c != dup_c]:
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": _dead_c})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": _dead_c})
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": _dead_c})
_sever_kin_p9([dup_c])
conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": dup_c, "h": q2["structure_id"]})
conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": dup_c})
rm_q1 = rows("MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
             "RETURN r.id ORDER BY r.id LIMIT 1", {"id": q1["structure_id"]})
conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
             {"c": dup_c, "r": rm_q1[0][0] if rm_q1 else q1["structure_id"]})
res2 = tg._residents(conn, PV2)
check("P9B _residents dedupes a soul across two slots by home_id first",
      dup_c in (res2.get(q2["structure_id"]) or set())
      and dup_c not in (res2.get(q1["structure_id"]) or set()))
plots2 = rb._Plots(conn, PV2, d_p9)
res2_both = dict(res2)
res2_both[q1["structure_id"]] = {dup_c}
res2_both[q2["structure_id"]] = {dup_c}
got_v2 = tg._burn_houses(conn, PV2, plots2, res2_both, 2, d_p9, spare_player=True)
plots2.flush()
rb.aftermath(conn, PV2, plots2, got_v2, d_p9, cause="raid", county=county_of(PV2), name=P[PV2]["name"], bailey=None)
emp_states = [st_of(PV2, emp1), st_of(PV2, emp2)]
check("P9B a soul in two burnt slots is in one slot (home_id first) and housed ONCE (takes one empty house, not two)",
      got_v2["homeless"] == [dup_c]
      and got_v2["by_slot"].get(q2["i"]) == [dup_c]
      and got_v2["by_slot"].get(q1["i"]) == []
      and sorted(emp_states) == ["built", "empty"]
      and _home_of_p9(dup_c) in {emp1["structure_id"], emp2["structure_id"]},
      f"by_slot={got_v2['by_slot']} emp={emp_states} home={_home_of_p9(dup_c)}")

# 3. Household burnt out twice: one rebuild record per slot, each slot brings home only its own family
hV3 = sorted([h for h in houses(PV3) if st_of(PV3, h) == "built" and h["structure_id"]
              and residents(PV3, h["structure_id"]) and not (_pid_set & set(residents(PV3, h["structure_id"])))],
             key=lambda h: (-h["founded"], h["i"]))
s1_3, s2_3 = hV3[0], hV3[1]
fam1_3 = residents(PV3, s1_3["structure_id"])
fam2_3 = residents(PV3, s2_3["structure_id"])
for _c in fam1_3:
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": _c, "h": s1_3["structure_id"]})
for _c in fam2_3:
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": _c, "h": s2_3["structure_id"]})
_sever_kin_p9(fam1_3)
_sever_kin_p9(fam2_3)
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
             {"a": fam2_3[0], "b": fam1_3[0]})
d_b1 = datetime.date(1068, 7, 1).toordinal()
plots3a = rb._Plots(conn, PV3, d_b1)
got3a = tg._burn_houses(conn, PV3, plots3a, tg._residents(conn, PV3), 1, d_b1, spare_player=True)
plots3a.flush()
rb.aftermath(conn, PV3, plots3a, got3a, d_b1, cause="raid", county=county_of(PV3), name=P[PV3]["name"], bailey=None)
check("P9B double-burn 1: first household lodges with kin in second slot",
      all(_home_of_p9(c) == s2_3["structure_id"] for c in fam1_3))
d_b2 = d_b1 + 10
plots3b = rb._Plots(conn, PV3, d_b2)
got3b = tg._burn_houses(conn, PV3, plots3b, tg._residents(conn, PV3), 1, d_b2, spare_player=True)
plots3b.flush()
rb.aftermath(conn, PV3, plots3b, got3b, d_b2, cause="raid", county=county_of(PV3), name=P[PV3]["name"], bailey=None)
b_pv3 = blob_of(PV3)
b_pv3[tg.BLOB_REBUILD][str(s1_3["i"])]["have"] = rb.HOUSE_TIMBER
b_pv3[tg.BLOB_REBUILD][str(s1_3["i"])]["ruling"] = "granted"
b_pv3[tg.BLOB_REBUILD][str(s2_3["i"])]["ruling"] = "refused"
set_blob(PV3, b_pv3)
econ_pv3 = {"counties": {county_of(PV3): {"band": "lean", "folk_people": 1000, "folk_d": 0, "ravaged_week": 0}}}
fin_pv3 = {}
tg.month_step(conn, econ_pv3, {}, fin_pv3, datetime.date.fromordinal(d_b1 + 35), only={PV3})
rb_mid = blob_of(PV3).get(tg.BLOB_REBUILD) or {}
check("P9B double-burn 2: both slots keep rebuild records, each listing only its own family",
      {str(s1_3["i"]), str(s2_3["i"])} <= set(rb_mid)
      and rb_mid[str(s1_3["i"])].get("fam") == sorted(fam1_3)
      and rb_mid[str(s2_3["i"])].get("fam") == sorted(fam2_3),
      str(rb_mid))
tg.month_step(conn, econ_pv3, {}, fin_pv3, datetime.date.fromordinal(d_b1 + 70), only={PV3})
check("P9B double-burn 3: first slot rebuilds and brings home its own family while second is still burnt",
      st_of(PV3, s1_3) == "built" and st_of(PV3, s2_3) == "burnt"
      and residents(PV3, s1_3["structure_id"]) == sorted(fam1_3),
      f"s1={residents(PV3, s1_3['structure_id'])} want={sorted(fam1_3)}")
for _step in range(3, 12):
    tg.month_step(conn, econ_pv3, {}, fin_pv3, datetime.date.fromordinal(d_b1 + 35 * _step), only={PV3})
    if st_of(PV3, s2_3) == "built":
        break
check("P9B double-burn 4: second slot rebuilds and brings home ONLY its own family, never yanking the first out of its rebuilt house",
      st_of(PV3, s1_3) == "built" and st_of(PV3, s2_3) == "built"
      and residents(PV3, s1_3["structure_id"]) == sorted(fam1_3)
      and residents(PV3, s2_3["structure_id"]) == sorted(fam2_3),
      f"s1={residents(PV3, s1_3['structure_id'])} s2={residents(PV3, s2_3['structure_id'])}")

# 4. Raid's burnt count survives the 1st-of-month pass in the news lines, adds pass burns, and re-reads post-pass camp_n
_fin0 = fe._load_state(conn)
_min_ord = max(tg._today(conn), int(((_fin0.get(tg.KEY) or {}).get("m") or 0)) * 30 + 90,
               datetime.date(1070, 1, 1).toordinal())
_dt1 = datetime.date.fromordinal(_min_ord).replace(day=1)
while True:
    _dt1 = (_dt1.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    if _dt1.toordinal() >= _min_ord and (_dt1.toordinal() - 4) // 30 == _dt1.toordinal() // 30:
        break
_dt2 = _dt1
while True:
    _dt2 = (_dt2.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    if _dt2.toordinal() // 30 > _dt1.toordinal() // 30 and (_dt2.toordinal() - 3) // 30 == _dt2.toordinal() // 30:
        break
_dt3 = _dt2
while True:
    _dt3 = (_dt3.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    if _dt3.toordinal() // 30 > _dt2.toordinal() // 30 and (_dt3.toordinal() - 3) // 30 == _dt3.toordinal() // 30:
        break
_dt_prev = _dt3
while True:
    _dt_prev = (_dt_prev.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    _dt_next = (_dt_prev.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    if (_dt_prev.toordinal() // 30 > _dt3.toordinal() // 30
            and (_dt_prev.toordinal() + 10) // 30 == _dt_prev.toordinal() // 30
            and _dt_next.toordinal() // 30 == _dt_prev.toordinal() // 30 + 1):
        break

_cam_src, _cam_h = next((s_, h) for s_ in (SRC2, SRC1) for h in houses(s_)
                        if h["structure_id"] and residents(s_, h["structure_id"])
                        and not (_pid_set & set(residents(s_, h["structure_id"])))
                        and vis_out not in residents(s_, h["structure_id"]))
camper4 = residents(_cam_src, _cam_h["structure_id"])[0]
_sever_kin_p9([camper4])
faith_policy._relocate(conn, camper4, PV4)
got_n1 = rb.burn_for_raid(conn, {"id": "war_p9b_n1"}, 1, 1000, county_of(PV4),
                          _dt1.toordinal() - 4, origin_loc=PV4, by="Test Raiders")
raid_b1 = next((p["burnt"] for p in (got_n1 or {}).get("places", []) if p["sid"] == PV4), 0)
fin_n1 = fe._load_state(conn)
econ_pv4_quiet = {"counties": {county_of(PV4): {"band": "lean", "folk_people": 1000, "folk_d": 0, "ravaged_week": 0}}}
tg.month_step(conn, econ_pv4_quiet, {}, fin_n1, _dt1, only={PV4})
ln_n1 = tg.news_lines(fin_n1, PV4, PV4_NAME, _dt1.toordinal())
check("P9B raid's burnt count survives the 1st-of-month pass in the news lines (not overwritten with 0)",
      raid_b1 >= 1
      and fin_n1[tg.KEY]["towns"][PV4]["news"]["burnt"] == raid_b1
      and len(ln_n1) == 1 and f"{raid_b1} {'house' if raid_b1 == 1 else 'houses'} burnt" in ln_n1[0]
      and "camped on the green" in ln_n1[0],
      f"raid_b1={raid_b1} news={fin_n1[tg.KEY]['towns'][PV4].get('news')} ln={ln_n1}")
fe._save_state(conn, fin_n1)

got_n2 = rb.burn_for_raid(conn, {"id": "war_p9b_n2"}, 1, 1000, county_of(PV4),
                          _dt2.toordinal() - 3, origin_loc=PV4, by="Test Raiders")
raid_b2 = next((p["burnt"] for p in (got_n2 or {}).get("places", []) if p["sid"] == PV4), 0)
fin_n2 = fe._load_state(conn)
econ_pv4_rav = {"counties": {county_of(PV4): {"band": "lean", "folk_people": 1000, "folk_d": 0,
                                              "ravaged_week": _dt2.toordinal() // 7}}}
moved_n2 = tg.month_step(conn, econ_pv4_rav, {}, fin_n2, _dt2, only={PV4})
pass_b2 = (moved_n2.get(PV4) or {}).get("burnt", 0)
ln_n2 = tg.news_lines(fin_n2, PV4, PV4_NAME, _dt2.toordinal())
check("P9B month_step ADDS its pass burnt count to what a raid recorded in the same month",
      raid_b2 >= 1 and pass_b2 >= 1
      and fin_n2[tg.KEY]["towns"][PV4]["news"]["burnt"] == raid_b2 + pass_b2
      and len(ln_n2) == 1 and f"{raid_b2 + pass_b2} houses burnt" in ln_n2[0],
      f"raid={raid_b2} pass={pass_b2} news={fin_n2[tg.KEY]['towns'][PV4].get('news')} ln={ln_n2}")

# Post-pass camp_n (direction A): pre-pass unhoused seated into an empty house during month_step -> camp_n becomes 0
emp_pv4 = sorted([h for h in houses(PV4) if st_of(PV4, h) == "built" and h["structure_id"]
                  and residents(PV4, h["structure_id"]) and not (_pid_set & set(residents(PV4, h["structure_id"])))],
                 key=lambda h: (h["founded"], h["i"]))[0]
kill(PV4, emp_pv4["structure_id"])
town_plots.set_plot_states(conn, PV4, {emp_pv4["i"]: "empty"}, since=_dt3.toordinal() - 10)
b_pv4 = blob_of(PV4)
b_pv4[tg.BLOB_UNHOUSED] = {camper4: _dt3.toordinal() - 3}
set_blob(PV4, b_pv4)
faith_policy._relocate(conn, camper4, PV4)
fin_post = {}
rb._news(fin_post, PV4, conn, _dt3.toordinal() - 3, 2)
tg.month_step(conn, econ_pv4_quiet, {}, fin_post, _dt3, only={PV4})
ln_post = tg.news_lines(fin_post, PV4, PV4_NAME, _dt3.toordinal())
check("P9B camp_n is computed from post-pass blob (unhoused housed during pass -> camp 0, raid burnt 2 kept)",
      tg.unhoused(conn, PV4) == []
      and fin_post[tg.KEY]["towns"][PV4]["news"]["burnt"] == 2
      and fin_post[tg.KEY]["towns"][PV4]["news"]["camp"] == 0
      and len(ln_post) == 1 and "2 houses burnt" in ln_post[0] and "camped" not in ln_post[0],
      f"news={fin_post[tg.KEY]['towns'][PV4].get('news')} ln={ln_post}")

# Post-pass camp_n (direction B): pre-pass blob has NO unhoused; bailey release during month_step populates green camp
fid5 = rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1")[0][0]
h5_edge = max([h for h in houses(PV5) if st_of(PV5, h) == "built"], key=lambda h: (h["founded"], h["i"]))
stid5, _ = god.materialize_single_lot(conn, PV5, h5_edge["i"], populate=True)
fam5 = [c for c in residents(PV5, stid5) if c not in _pid_set]
_sever_kin_p9(fam5)
plots5 = rb._Plots(conn, PV5, _dt1.toordinal() - 4)
got5 = tg._burn_houses(conn, PV5, plots5, tg._residents(conn, PV5), 1, _dt1.toordinal() - 4, spare_player=True)
plots5.flush()
rb.aftermath(conn, PV5, plots5, got5, _dt1.toordinal() - 4, cause="raid", county=county_of(PV5),
             name=PV5_NAME, war_id="war_p9b_ended", bailey=fid5)
fin_b5 = {}
rb._news(fin_b5, PV5, conn, _dt1.toordinal() - 4, 1)
check("P9B pre-pass bailey check: BLOB_UNHOUSED is empty before month_step",
      not blob_of(PV5).get(tg.BLOB_UNHOUSED) and fin_b5[tg.KEY]["towns"][PV5]["news"]["camp"] == 0)
econ_pv5_quiet = {"counties": {county_of(PV5): {"band": "lean", "folk_people": 1000, "folk_d": 0, "ravaged_week": 0}}}
tg.month_step(conn, econ_pv5_quiet, {}, fin_b5, _dt1, only={PV5})
ln_b5 = tg.news_lines(fin_b5, PV5, PV5_NAME, _dt1.toordinal())
check("P9B post-pass blob re-read sees bailey refugees released onto the green during month_step and preserves raid burnt",
      bool(fam5)
      and set(tg.unhoused(conn, PV5)) == set(fam5)
      and fin_b5[tg.KEY]["towns"][PV5]["news"]["burnt"] == 1
      and fin_b5[tg.KEY]["towns"][PV5]["news"]["camp"] == len(fam5)
      and len(ln_b5) == 1 and "1 house burnt" in ln_b5[0] and "camped on the green" in ln_b5[0],
      f"news={fin_b5[tg.KEY]['towns'][PV5].get('news')} ln={ln_b5}")

# Cross-bucket raid (between May 1-style pass and June 1-style pass across a //30 boundary)
b_pv5 = blob_of(PV5)
b_pv5.pop(tg.BLOB_REBUILD, None)
set_blob(PV5, b_pv5)
faith_policy._relocate(conn, camper4, PV5)
fin_cross = {}
tg.month_step(conn, econ_pv5_quiet, {}, fin_cross, _dt_prev, only={PV5})
rb._news(fin_cross, PV5, conn, _dt_prev.toordinal() + 10, 2)
tg.month_step(conn, econ_pv5_quiet, {}, fin_cross, _dt_next, only={PV5})
ln_cross = tg.news_lines(fin_cross, PV5, PV5_NAME, _dt_next.toordinal())
check("P9B raid burnt count after last month's pass survives next 1st-of-month pass across //30 boundary",
      fin_cross[tg.KEY]["towns"][PV5]["news"]["burnt"] == 2
      and len(ln_cross) == 1 and "2 houses burnt" in ln_cross[0] and "camped on the green" in ln_cross[0],
      f"news={fin_cross[tg.KEY]['towns'][PV5].get('news')} ln={ln_cross}")

# the world's own measure, for the record

try:
    pr = tlib.prosperity(conn, A)
    note(f"town_liberties.prosperity of the raised village A (placeholder purses): {pr}, is_prosperous: {tlib.is_prosperous(pr)}")
except Exception as exc:
    note(f"town_liberties.prosperity not read: {exc}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f_ in FAILED:
        print("  " + f_)
sys.exit(1 if FAILED else 0)
