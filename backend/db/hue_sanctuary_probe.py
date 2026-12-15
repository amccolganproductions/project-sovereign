"""
Hue / sanctuary probe - two faults the live crime arc found (2026-10-11).

THE LAWS THIS PINS
------------------------------------------------------------------------------
  C  THE CHASER   crime_actions._chasers says who is "on the way". A guard
     whose 20-minute hue hold has LAPSED (he arrived, the keyed roll failed,
     and he wandered off) is not on the way: the next pulse sends one again.
     Before the fix the stale entry answered "already on the way" for the
     whole 90 minutes of the cry.
  A  ABSCONDED MEANS FLED   a cry that runs out while the arm of the law
     watched the quarry stand in one room only LAPSES (the case stays as it
     was, no writ); a quarry seen to leave the room is still absconded.
  S  SANCTUARY CLOCK   the 40-day clock the church door starts on a fugitive
     survives the day passes (tick_engine runs them on EVERY /api/tick) while
     a cry runs against him, even with no minted case; once the cry is gone
     and nothing stands against him the clock still ends.

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe hue_sanctuary_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
from db import crime_actions as ca          # noqa: E402
from db import drama_engine as de           # noqa: E402
from db import idle_engine as ie            # noqa: E402
from db import justice_engine as je         # noqa: E402
from db import justice_model as jm          # noqa: E402
from db import noble_travel                 # noqa: E402
from db import order_engine as oe           # noqa: E402
from db import sneak_state                  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
NOW = de.now_abs(conn)

pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
STAGE = ie.stage_structure(conn, main.character_locations)
check("stage: the player stands in a building", bool(STAGE), str(STAGE))
keep_rooms = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": STAGE})]
THR = set(ie.threshold_rooms(conn, STAGE))
CELLS = {c[0] for c in ca._cell_rooms(conn, fort_id)}

cast = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND coalesce(c.is_noble, false) = false AND c.name IS NOT NULL "
    "RETURN c.id ORDER BY c.id LIMIT 200")]
titled = {r[0] for r in rows(
    "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) RETURN c.id")}
cast = [c for c in cast if c not in titled]
QN, G1, G2, Z, RAISER = cast[:5]
for c in (QN, G1, G2, Z, RAISER):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 0, "
                 "c.sanctuary_since_day = 0, c.outlawed = false", {"id": c})
for g in (G1, G2):
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = "
                 "['Resident', 'Household', 'Guard']", {"id": g})
conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = true", {"id": QN})

ie._is_asleep = lambda m, hour, day_key: False
ie._parley_members = lambda: set()
ie._journey_riders = lambda: set()
de.live_overrides = lambda conn_, fort_: {}


def member(cid, role_key=None):
    r = rows("MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})[0]
    return {"cid": cid, "name": r[0], "role_key": role_key, "rank": "low",
            "gender": "", "traits": set(), "is_placeholder": False,
            "age": 30, "roles": []}


def seat(cid, node):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                 "(:LocationNode) DELETE r", {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": node})


def since(cid):
    return ca.sanctuary_since(conn, cid)


# a door-clean corridor R0 -- R1 -- R2
def doors_open(guard, rooms, t):
    return all(ie._door_allows(conn, guard, r, t, {}) for r in rooms)


triple = None
for r0 in keep_rooms:
    if r0 in THR or r0 in CELLS:
        continue
    d = ie._room_dists(conn, r0)
    n1 = [r for r, k in d.items() if k == 1 and r in keep_rooms]
    n2 = [r for r, k in d.items() if k == 2 and r in keep_rooms]
    for r1 in n1:
        for r2 in n2:
            if r2 in sneak_state._adjacent_rooms(conn, r1) \
                    and r2 not in sneak_state._adjacent_rooms(conn, r0) \
                    and doors_open(G1, (r1, r0), NOW):
                triple = (r0, r1, r2)
                break
        if triple:
            break
    if triple:
        break
check("stage: a three-room corridor with open doors", triple is not None)
R0, R1, R2 = triple if triple else (keep_rooms[0],) * 3
ROSTER = [member(G1, "guard"), member(G2, "guard"), member(QN),
          member(RAISER)]
seat(QN, STAGE)
seat(G1, STAGE)
seat(G2, STAGE)

# ===========================================================================
# C - a lapsed hold is not a chaser
# ===========================================================================
T = NOW
je.mint_case(conn, "ev_hs_n", "theft", court="hall", accused_id=QN,
             fort_id=fort_id, minted_minute=T, state="accused")
ca._chasers.clear()
ca.raise_hue(conn, QN, fort_id, "ev_hs_n", RAISER, T)
L = {pid: R0, QN: R0, G1: R2}
EV = []
ca.on_pump(conn, fort_id, L, ROSTER, pid, EV, T)
first = ca._chasers.get(QN)
check("C1 a guard far off is sent: a chaser and a hue hold are recorded",
      bool(first) and first["room"] == R0
      and (oe.active_order(conn, first["guard"], T + 1) or {}).get(
          "origin") == "hue", str(first))
# his hold lapses (20 min) - he is no longer coming, he has wandered off
T2 = T + ca.HUE_ORDER_MIN + 5
L[G1] = R2
L[G2] = R2
ie._notes.pop(G1, None)
ie._notes.pop(G2, None)
oe.clear(conn, G1)
oe.clear(conn, G2)
ca.on_pump(conn, fort_id, L, ROSTER, pid, EV, T2)
second = ca._chasers.get(QN)
sent = [g for g in (G1, G2) if (oe.active_order(conn, g, T2 + 1) or {}).get(
    "origin") == "hue"]
check("C2 the hold has lapsed: the next pulse sends a guard AGAIN "
      "(a fresh hue hold, not 'already on the way')",
      bool(sent) and bool(second), f"{first} -> {second}; sent {sent}")
check("C3 ...and the cry is still running", ca.hue_on(QN, T2 + 1) is not None)

# the SAME entry, still held, is respected (no double dispatch)
before = dict(ca._chasers.get(QN) or {})
ca.on_pump(conn, fort_id, L, ROSTER, pid, EV, T2 + 1)
check("C4 a hold that still runs IS 'on the way' (no second guard sent)",
      dict(ca._chasers.get(QN) or {}) == before, str(before))

# ===========================================================================
# A - absconded means fled
# ===========================================================================
ca.clear_hue(QN)
ca._chasers.clear()
for g in (G1, G2):
    oe.clear(conn, g)
    ie._notes.pop(g, None)
TA = T2 + 500
je.mint_case(conn, "ev_hs_a", "theft", court="hall", accused_id=QN,
             fort_id=fort_id, minted_minute=TA, state="accused")
ca.raise_hue(conn, QN, fort_id, "ev_hs_a", RAISER, TA)
LA = {pid: R0, QN: R0, G1: R2}
ca.on_pump(conn, fort_id, LA, ROSTER, pid, [], TA)
ca.on_pump(conn, fort_id, LA, ROSTER, pid, [], TA + 30)
ca.hue_on(QN, TA + jm.HUE_MINUTES + 5, conn=conn)       # the cry runs out
ka = je.case_of(conn, "case_ev_hs_a")
check("A1 the quarry stood in one room the whole cry: it only LAPSES - not "
      "absconded, the case stays accused",
      not (ka["detail_obj"] or {}).get("absconded")
      and ka["state"] == "accused", str(ka))

ca.clear_hue(QN)
ca._chasers.clear()
for g in (G1, G2):
    oe.clear(conn, g)
    ie._notes.pop(g, None)
TB = TA + 1000
je.mint_case(conn, "ev_hs_b", "theft", court="hall", accused_id=QN,
             fort_id=fort_id, minted_minute=TB, state="accused")
ca.raise_hue(conn, QN, fort_id, "ev_hs_b", RAISER, TB)
LB = {pid: R0, QN: R0}                  # no guard on the live map at all
ca.on_pump(conn, fort_id, LB, ROSTER, pid, [], TB)
LB[QN] = R1                                              # he leaves the room
ca.on_pump(conn, fort_id, LB, ROSTER, pid, [], TB + 30)
ca.hue_on(QN, TB + jm.HUE_MINUTES + 5, conn=conn)
kb = je.case_of(conn, "case_ev_hs_b")
check("A2 a quarry seen to LEAVE the room still absconds when the cry "
      "runs out",
      (kb["detail_obj"] or {}).get("absconded") is True, str(kb))
conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = false",
             {"id": QN})

# ===========================================================================
# S - the sanctuary clock survives the day pass for a hue fugitive
# ===========================================================================
def _find_sacred_rooms():
    """Find rooms recognized as sacred by crime_actions.is_sacred: room_role
    in jm.SANCTUARY_ROLES (covers faith-named keep chapels from d2f971ae and
    religious_plan worship rooms from ae08cc00) or legacy sacred room names."""
    found = []
    for rid, rname, rblob in rows(
            "MATCH (r:LocationNode) WHERE r.type = 'Room' "
            "RETURN r.id, coalesce(r.name, ''), coalesce(r.blob, '') "
            "ORDER BY r.id"):
        role = ""
        if rblob:
            try:
                b = json.loads(rblob)
                if isinstance(b, dict):
                    role = str(b.get("room_role") or "")
            except (TypeError, ValueError):
                role = ""
        low = (rname or "").lower()
        if role.lower() in jm.SANCTUARY_ROLES or any(
                w in low for w in ca._SACRED_WORDS):
            found.append(rid)
    return found


def _stage_sacred_room():
    """Fallback when a world has no materialized sacred room yet: materialize
    an existing hollow house of worship or raise a settlement religious lot
    through the real generate_on_demand / religious_plan path."""
    from db import generate_on_demand as god
    from db import religious_plan as rp
    for sid, sname, sblob in rows(
            "MATCH (s:LocationNode) WHERE s.type = 'Structure' "
            "RETURN s.id, coalesce(s.name, ''), coalesce(s.blob, '') "
            "ORDER BY s.id"):
        sub = ""
        if sblob:
            try:
                b = json.loads(sblob)
                if isinstance(b, dict):
                    sub = str(b.get("charter_subcategory")
                              or b.get("subcategory")
                              or b.get("kind") or "")
            except (TypeError, ValueError):
                sub = ""
        low = (sname or "").lower()
        if sub in rp.RELIGIOUS_KINDS or any(
                w in low for w in ca._SACRED_WORDS):
            try:
                if god.ensure_structure_interior(conn, sid):
                    found = _find_sacred_rooms()
                    if found:
                        return found
            except Exception:
                continue
    for (set_id,) in rows(
            "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id ORDER BY s.id LIMIT 10"):
        try:
            layout, _ = god.ensure_layout_geometry(conn, set_id, fit=True)
            for idx, slot in enumerate(layout.get("buildings") or ()):
                if slot.get("name") in rp.RELIGIOUS_KINDS:
                    god.materialize_single_lot(conn, set_id, idx, populate=False)
                    found = _find_sacred_rooms()
                    if found:
                        return found
                    break
        except Exception:
            continue
    return []


chapel = _find_sacred_rooms() or _stage_sacred_room()
check("stage: the world has a church room",
      bool(chapel) and ca.is_sacred(conn, chapel[0]), str(chapel[:1]))
if chapel:
    CH = chapel[0]
    # S4 expects nothing standing against Z once the cry is cleared; pick a
    # commoner without a pre-existing open case from world-gen/backfill.
    open_accused = {
        k.get("accused_id") for k in je.open_cases(conn)
        if k.get("state") in ("accused", "bound_over", "tried")
    }
    if Z in open_accused:
        clean = next(
            (c for c in cast if c not in (QN, G1, G2, RAISER)
             and c not in open_accused),
            None,
        )
        if clean:
            Z = clean
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 0, "
                "c.sanctuary_since_day = 0, c.outlawed = false", {"id": Z})
    TS = NOW + 3000
    DS = TS // 1440
    ca.clear_hue(Z)
    ca.raise_hue(conn, Z, fort_id, "", RAISER, TS)       # no minted case
    ev = []
    hit = ca.hue_pursuit_check(conn, Z, CH, {Z: CH}, TS, ev)
    check("S1 the cry halts at the chapel door and starts the clock "
          "(read back by a fresh query)", hit is None and since(Z) == DS,
          f"{hit} {ev} {since(Z)}")
    ca.sanctuary_pass(conn, DS, [])                       # a /api/tick
    check("S2 ...and the next day pass (every /api/tick runs one) does NOT "
          "clear it: a cry runs against him", since(Z) == DS, str(since(Z)))
    ca.sanctuary_pass(conn, DS, [])
    check("S3 ...nor the one after", since(Z) == DS, str(since(Z)))
    ca.clear_hue(Z)
    ca.sanctuary_pass(conn, DS, [])
    check("S4 the cry gone and nothing standing against him, the clock "
          "ends as it always did", since(Z) == 0, str(since(Z)))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED: " + "; ".join(FAILED))
    sys.exit(1)
