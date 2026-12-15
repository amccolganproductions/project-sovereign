"""
Outdoor bodies, carry, clear, and payload probe (on-foot P2.1a).

Verifies:
  OB1   A soul killed on the lord's Settlement node lays LIES_IN 'fallen' there
        with a `spot:` place when a street spot was drawn.
  OB2   The same outdoor death with the lord elsewhere lays nothing and buries
        the worn garments (needs_live alone never lays outdoors).
  OB3   The lord's own death on the street lays with his pose_store spot.
  OB4   A death on the riding column (COLUMN_ROOM_ID) lays nothing.
  OB5   A camp body (CAMP_ROOM_ID) is buried by clear_transient when the stop
        is left.
  OB6   carry_pass takes a town body to the town's materialised church, else
        the county fort's chapel, else buries it — never the live fort_id.
  OB7   /api/room's `bodies` keys equal bodies_payload's for the same room;
        /life returns `bodies` on the street.
  OB8   /life with consume=False writes nothing (LIES_IN snapshot + query spy).
  OB9   With the lord's bubble a town, one tick past 60 minutes carries a
        street body (town tick ran carry_pass once with fort_id=''; castle
        bubble never calls carry_pass twice).
  OB10  post_body_carry from a town street with a church goes to that church,
        and with no church anywhere answers 'no chapel found' (no world-wide
        fort scan).
  OB11  A body on the joined bailey (or estate hamlet) is lootable from the
        shared outdoor node, and NOT from a keep Room of the same castle.
  OB12  arrive_party for the lord's party clears a deck body (DECK_ROOM_ID).
  OB13  A foe killed in the lord's own street fight lies within ~1.5 m of the
        lord's pose_store x/z, not at his earshot schedule spot.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe outdoor_bodies_probe
"""
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import fight_api  # noqa: E402
import main  # noqa: E402
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
import travel_api  # noqa: E402
import world_api  # noqa: E402
from db import bodies  # noqa: E402
from db import death_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import earshot  # noqa: E402
from db import fight  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import heir as _heir_mod  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import noble_travel  # noqa: E402
from db import pose_store  # noqa: E402
from db import presence_payload as pp  # noqa: E402
from db import wardrobe  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
L = main.character_locations
bodies.configure(conn)
fight.configure(conn)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


def _place_char(cid, node_id):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $loc}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "loc": node_id})
    L[cid] = node_id


def _mint_loc(lid, name, ltype, blob=None, z_level=0):
    if one("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": lid}):
        return lid
    god._insert_nodes_edges(conn, [{
        "id": lid, "name": name, "type": ltype,
        "x": 0.0, "y": 0.0, "elevation": 0.0,
        "local_x": 0.0, "local_y": 0.0, "width": 10.0, "height": 10.0,
        "z_level": int(z_level), "polygon": "[]", "blob": blob or {},
    }], [])
    return lid


def _link_contains(parent_id, child_id):
    if one("MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(c:LocationNode {id: $c}) RETURN c.id",
           {"p": parent_id, "c": child_id}):
        return
    conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) "
                 "CREATE (p)-[:CONTAINS]->(c)", {"p": parent_id, "c": child_id})


# --- Stage setup --------------------------------------------------------------
prow = one("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "AND coalesce(c.is_dead, false) = false "
           "RETURN c.id, c.name ORDER BY c.id LIMIT 1")
assert prow, "world must have a living Player"
pid = prow[0]

fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id},
)
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
KEEP_ROOM = L.get(pid)
assert KEEP_ROOM, "need a keep room"

settlements = [r[0] for r in rows(
    "MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id")]
assert settlements, "world must have at least one Settlement"
TOWN = settlements[0]
OTHER_TOWN = settlements[1] if len(settlements) > 1 else _mint_loc(
    "loc_ob_other_town", "Otherstead", "Settlement")

heir_cids = {c["cid"] for c in (_heir_mod.candidates(conn, pid) or [])}
disposable = [
    r[0] for r in rows(
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles "
        "AND c.name IS NOT NULL "
        "RETURN c.id ORDER BY c.id LIMIT 120"
    )
    if r[0] not in heir_cids
       and not one("MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                   "RETURN t.id ORDER BY t.id LIMIT 1", {"id": r[0]})
]
assert len(disposable) >= 12, f"need >=12 disposable NPCs, got {len(disposable)}"
(N_OB1, N_OB2, N_OB4, N_OB5, N_OB6A, N_OB6B, N_OB6C,
 N_OB7, N_OB9, N_OB11, N_OB12, N_OB13) = disposable[:12]

t0 = de.now_abs(conn) or (1066 * 365 * 1440 + 600)

# --- OB1: soul killed on lord's Settlement lays with spot: place --------------
_place_char(pid, TOWN)
_place_char(N_OB1, TOWN)
earshot.note_spots(TOWN, t0, [{"id": N_OB1, "x": 15.25, "z": -8.75}])
death_engine.kill(conn, N_OB1, "slain", at_minute=t0, locations=L)
r_ob1 = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, loc.id, coalesce(r.place, '') ORDER BY loc.id LIMIT 1",
    {"id": N_OB1},
)
b_ob1 = next((b for b in bodies.bodies_in(conn, TOWN) if b["cid"] == N_OB1), None)
check("OB1 soul killed on lord's Settlement lays 'fallen' with spot: place",
      bool(r_ob1) and r_ob1[0] == "fallen" and r_ob1[1] == TOWN
      and r_ob1[2] == "spot:15.25,-8.75"
      and b_ob1 is not None and abs(b_ob1.get("x", 0) - 15.25) < 0.01
      and abs(b_ob1.get("z", 0) - (-8.75)) < 0.01,
      f"row={r_ob1} body={b_ob1}")

# --- OB2: outdoor death with lord elsewhere lays nothing and buries garments --
conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = true", {"id": N_OB2})
wardrobe.ensure(conn, N_OB2)
worn_ob2 = set(wardrobe.worn_item_ids(conn, N_OB2))
_place_char(pid, OTHER_TOWN)
_place_char(N_OB2, TOWN)
death_engine.kill(conn, N_OB2, "slain", at_minute=t0 + 1, locations=L)
r_ob2 = one("MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) RETURN r.state",
            {"id": N_OB2})
surv_ob2 = [r[0] for r in rows(
    "MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id",
    {"ids": sorted(worn_ob2)},
)] if worn_ob2 else []
check("OB2 outdoor death with lord elsewhere lays nothing and deletes worn garments",
      r_ob2 is None and len(worn_ob2) > 0 and len(surv_ob2) == 0,
      f"lies={r_ob2} worn={len(worn_ob2)} surv={len(surv_ob2)}")

# --- OB13: foe killed in lord's street fight lies beside lord's pose_store ----
_place_char(pid, TOWN)
_place_char(N_OB13, TOWN)
pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": TOWN, "x": 50.0, "z": 60.0})
earshot.note_spots(TOWN, t0 + 2, [{"id": N_OB13, "x": 140.0, "z": -95.0}])
conn.execute("MATCH (g:GameState) SET g.fight_state = '', g.succession = ''")
st_ob13 = fight.start(
    conn, [pid], [N_OB13], kind="brawl", room_id=TOWN, now_min=t0 + 2,
    aims={pid: "hurt", N_OB13: "defend"}, locations=L, events_out=[],
)
assert st_ob13.get("ok"), f"fight.start failed: {st_ob13}"
death_engine.kill(conn, N_OB13, "slain", at_minute=t0 + 2, locations=L)
fight._clear_fight_state(conn)
b_ob13 = next((b for b in bodies.bodies_in(conn, TOWN) if b["cid"] == N_OB13), None)
d_lord = (math.hypot(b_ob13["x"] - 50.0, b_ob13["z"] - 60.0)
          if b_ob13 and "x" in b_ob13 and "z" in b_ob13 else 999.0)
d_sched = (math.hypot(b_ob13["x"] - 140.0, b_ob13["z"] - (-95.0))
           if b_ob13 and "x" in b_ob13 and "z" in b_ob13 else 0.0)
check("OB13 foe killed in lord's street fight lies within ~1.5 m of lord pose, not schedule spot",
      d_lord <= 1.5 and d_sched > 50.0,
      f"body={b_ob13} d_lord={d_lord:.2f} d_sched={d_sched:.2f}")

# --- OB4: death on the riding column lays nothing -----------------------------
travel_api.ensure_column(conn)
_place_char(pid, travel_api.COLUMN_ROOM_ID)
_place_char(N_OB4, travel_api.COLUMN_ROOM_ID)
conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = true", {"id": N_OB4})
death_engine.kill(conn, N_OB4, "slain", at_minute=t0 + 3, locations=L)
r_ob4 = one("MATCH (c:Character {id: $id})-[r:LIES_IN]->(:LocationNode) RETURN r.state",
            {"id": N_OB4})
check("OB4 death on COLUMN_ROOM_ID lays nothing", r_ob4 is None, f"lies={r_ob4}")

# --- OB5: camp body is buried by clear_transient when the stop is left --------
travel_api.ensure_camp(conn)
_place_char(pid, travel_api.CAMP_ROOM_ID)
_place_char(N_OB5, travel_api.CAMP_ROOM_ID)
death_engine.kill(conn, N_OB5, "slain", at_minute=t0 + 4, locations=L)
r_ob5_pre = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) RETURN r.state, loc.id",
    {"id": N_OB5},
)
cleared_ob5 = bodies.clear_transient(
    conn, (travel_api.CAMP_ROOM_ID, travel_api.DECK_ROOM_ID), t0 + 5)
r_ob5_post = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(:LocationNode) RETURN r.state",
    {"id": N_OB5},
)
check("OB5 camp body lays fallen then is buried by clear_transient",
      bool(r_ob5_pre) and r_ob5_pre[0] == "fallen" and r_ob5_pre[1] == travel_api.CAMP_ROOM_ID
      and cleared_ob5 >= 1 and bool(r_ob5_post) and r_ob5_post[0] == "buried"
      and not bodies.bodies_in(conn, travel_api.CAMP_ROOM_ID),
      f"pre={r_ob5_pre} cleared={cleared_ob5} post={r_ob5_post}")

# --- OB6: carry_pass bier precedence (town church -> county fort -> bury) -----
town_ch = _mint_loc("loc_ob6_town_ch", "Churchstead", "Settlement")
ch_struct = _mint_loc("loc_ob6_church_s", "Parish Church", "Structure",
                      {"charter_subcategory": "Church"})
ch_sanct = _mint_loc("loc_ob6_church_sanct", "Sanctuary", "Room", {}, z_level=0)
_link_contains(town_ch, ch_struct)
_link_contains(ch_struct, ch_sanct)

fort_county = one(
    "MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
    "WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1",
    {"f": fort_id},
)
town_cty = _mint_loc("loc_ob6_town_cty", "Shireham", "Settlement")
if fort_county:
    _link_contains(fort_county[0], town_cty)
else:
    syn_cty = _mint_loc("loc_ob6_syn_cty", "Testshire", "County")
    _link_contains(syn_cty, fort_id)
    _link_contains(syn_cty, town_cty)

town_lone = _mint_loc("loc_ob6_town_lone", "Lonestead", "Settlement")

bodies.lay(conn, N_OB6A, town_ch, t0 - 90)
bodies.lay(conn, N_OB6B, town_cty, t0 - 90)
bodies.lay(conn, N_OB6C, town_lone, t0 - 90)
# Pass fort_id as live fort to prove town_lone NEVER falls back to live fort_id.
bodies.carry_pass(conn, fort_id, t0, locations={}, events_out=[])
r_6a = one("MATCH (c:Character {id: $id})-[r:LIES_IN]->(l:LocationNode) RETURN r.state, l.id",
           {"id": N_OB6A})
r_6b = one("MATCH (c:Character {id: $id})-[r:LIES_IN]->(l:LocationNode) RETURN r.state, l.id",
           {"id": N_OB6B})
r_6c = one("MATCH (c:Character {id: $id})-[r:LIES_IN]->(l:LocationNode) RETURN r.state, l.id",
           {"id": N_OB6C})
expected_fort_chapel = bodies._chapel_only_for_fort(conn, fort_id)
check("OB6a carry_pass moves town body to town's materialised church Sanctuary",
      bool(r_6a) and r_6a[0] == "bier" and r_6a[1] == ch_sanct, f"6a={r_6a}")
check("OB6b carry_pass falls back to county fort's chapel when town has no church",
      bool(r_6b) and r_6b[0] == "bier" and r_6b[1] == expected_fort_chapel,
      f"6b={r_6b} expected={expected_fort_chapel}")
check("OB6c carry_pass buries town body with no church or county fort (never live fort_id)",
      bool(r_6c) and r_6c[0] == "buried", f"6c={r_6c}")

# --- OB7 & OB8: /api/room parity, /life bodies, consume=False writes nothing --
_place_char(pid, KEEP_ROOM)
bodies.lay(conn, N_OB7, KEEP_ROOM, t0 + 6)
room_det = main.get_room_details()
room_b = room_det.get("bodies") or []
pp_b = pp.bodies_payload(conn, KEEP_ROOM, pid)
check("OB7a /api/room bodies keys equal bodies_payload for the same room",
      len(room_b) == len(pp_b) and len(room_b) >= 1
      and [set(b.keys()) for b in room_b] == [set(b.keys()) for b in pp_b]
      and [b["cid"] for b in room_b] == [b["cid"] for b in pp_b],
      f"room={room_b} pp={pp_b}")

_place_char(pid, TOWN)
lies_before = rows(
    "MATCH (c:Character)-[r:LIES_IN]->(l:LocationNode) "
    "RETURN c.id, l.id, coalesce(r.state, ''), coalesce(r.since_min, 0), coalesce(r.place, '') "
    "ORDER BY c.id, l.id"
)
_MUT = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|DROP|ALTER|COPY)\b")
_CHARTER_DEAL_BLOB = re.compile(r"^MATCH \(l:LocationNode \{id: \$id\}\) SET l\.blob = \$b$")
_writes_cold = []
_writes_warm = []
_orig_exec = kuzu.Connection.execute
_cur_writes = _writes_cold


def _spy_exec(self, query, *a, **k):
    if isinstance(query, str) and _MUT.search(query):
        _cur_writes.append(" ".join(query.split())[:140])
    return _orig_exec(self, query, *a, **k)


kuzu.Connection.execute = _spy_exec
try:
    life_ob = world_api.world_settlement_life(TOWN)
    _cur_writes = _writes_warm
    world_api.world_settlement_life(TOWN)
finally:
    kuzu.Connection.execute = _orig_exec
lies_after = rows(
    "MATCH (c:Character)-[r:LIES_IN]->(l:LocationNode) "
    "RETURN c.id, l.id, coalesce(r.state, ''), coalesce(r.since_min, 0), coalesce(r.place, '') "
    "ORDER BY c.id, l.id"
)
# Pre-existing Day-1 one-time charter deal (town_liberties.ensure_synced -> deal_county)
# writes LocationNode.blob on the first Settlement /life per connection; bodies/LIES_IN
# must write nothing on cold or warm consume=False reads, and warm /life writes nothing at all.
_body_writes_cold = [w for w in _writes_cold if not _CHARTER_DEAL_BLOB.match(w)]
life_bodies = life_ob.get("bodies") or []
check("OB7b /life returns `bodies` on the street including fallen body with spot",
      any(b.get("cid") == N_OB1 and "x" in b and "z" in b and "figure" in b for b in life_bodies),
      f"life_bodies={life_bodies}")
check("OB8 /life with consume=False writes no LIES_IN/body mutations (zero writes warm) and leaves LIES_IN unchanged",
      not _body_writes_cold and not _writes_warm and lies_before == lies_after,
      f"cold_non_charter={_body_writes_cold[:4]} warm={_writes_warm[:4]}")

# --- OB9: non-castle tick runs carry_pass once; castle tick never runs twice --
bodies.lay(conn, N_OB9, town_ch, t0 - 90)
_place_char(pid, town_ch)
_cp_calls = []
_orig_cp = bodies.carry_pass


def _spy_cp(c_, fid_, now_, locs_=None, evs_=None):
    _cp_calls.append(fid_)
    return _orig_cp(c_, fid_, now_, locs_, evs_)


bodies.carry_pass = _spy_cp
try:
    tick_engine._schedule_pass(1, [], dispatch_idle=True, heavy=False, ambience=False)
    town_calls = list(_cp_calls)
    r_ob9 = one("MATCH (c:Character {id: $id})-[r:LIES_IN]->(l:LocationNode) RETURN r.state, l.id",
                {"id": N_OB9})
    _cp_calls.clear()
    _place_char(pid, KEEP_ROOM)
    tick_engine._schedule_pass(1, [], dispatch_idle=True, heavy=False, ambience=False)
    castle_calls = list(_cp_calls)
finally:
    bodies.carry_pass = _orig_cp

check("OB9a town bubble tick runs carry_pass once (fort_id='') and carries street body",
      town_calls == [""] and bool(r_ob9) and r_ob9[0] == "bier" and r_ob9[1] == ch_sanct,
      f"town_calls={town_calls} r_ob9={r_ob9}")
check("OB9b castle bubble tick never runs carry_pass twice (and never with fort_id='')",
      len(castle_calls) <= 1 and "" not in castle_calls,
      f"castle_calls={castle_calls}")

# --- OB10: post_body_carry town church vs no chapel anywhere ------------------
bodies.lay(conn, N_OB6A, town_ch, t0 + 10)
_place_char(pid, town_ch)
res_carry_ch = fight_api.post_body_carry(N_OB6A)
check("OB10a post_body_carry from town with church moves body to town church",
      res_carry_ch.get("ok") is True and res_carry_ch.get("room_id") == ch_sanct,
      f"res={res_carry_ch}")

bodies.lay(conn, N_OB6C, town_lone, t0 + 10)
_place_char(pid, town_lone)
res_carry_none = fight_api.post_body_carry(N_OB6C)
check("OB10b post_body_carry with no church anywhere answers 'no chapel found' (no world fort scan)",
      res_carry_none.get("ok") is False and res_carry_none.get("reason") == "no chapel found",
      f"res={res_carry_none}")

# --- OB11: joined bailey body lootable from town street, NOT from keep Room ---
ct_town, ct_fort, ct_keep_room = None, None, None
for (sid,) in rows("MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id"):
    lk = god.castle_link(conn, sid)
    if isinstance(lk, dict) and lk.get("fort_id") and lk.get("town_id") == sid:
        krs = [r[0] for r in rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode) "
            "WHERE s.type = 'Structure' AND rm.type = 'Room' RETURN rm.id ORDER BY rm.id LIMIT 1",
            {"f": lk["fort_id"]})]
        if krs:
            ct_town, ct_fort, ct_keep_room = sid, lk["fort_id"], krs[0]
            break

if ct_town is None:
    # Estate-only world fallback: estate Fortification + its Hamlet + keep Room
    ct_town = fort_id
    ct_fort = _mint_loc(earshot._hamlet_id(fort_id), "Estate Hamlet", "Hamlet",
                        {"fort_id": fort_id})
    ct_keep_room = KEEP_ROOM

wardrobe.ensure(conn, N_OB11)
_place_char(pid, ct_town)
_place_char(N_OB11, ct_fort)
death_engine.kill(conn, N_OB11, "slain", at_minute=t0 + 11, locations=L)
loot_from_street = fight_api.get_body_loot(N_OB11)
_place_char(pid, ct_keep_room)
loot_from_keep = fight_api.get_body_loot(N_OB11)
carry_from_keep = fight_api.post_body_carry(N_OB11)
check("OB11 body on joined bailey lays and is lootable from town street, NOT from keep Room",
      len(loot_from_street) > 0 and loot_from_keep == []
      and carry_from_keep.get("reason") == "not_lying_here",
      f"street={len(loot_from_street)} keep={loot_from_keep} carry={carry_from_keep}")

# --- OB12: arrive_party for the lord's party clears a deck body ---------------
travel_api.ensure_deck(conn)
bodies.lay(conn, N_OB12, travel_api.DECK_ROOM_ID, t0 + 12)
j_ob12 = {
    "v": 2, "is_player": True, "char_id": pid,
    "from": fort_id, "to": TOWN,
    "party": {"leader": pid, "companions": [], "knights": [], "guards": []},
}
journey_runtime.arrive_party(conn, j_ob12, lambda c, r: L.__setitem__(c, r), [])
r_ob12 = one("MATCH (c:Character {id: $id})-[r:LIES_IN]->(:LocationNode) RETURN r.state",
             {"id": N_OB12})
check("OB12 arrive_party for the lord's party buries a deck body",
      bool(r_ob12) and r_ob12[0] == "buried"
      and not bodies.bodies_in(conn, travel_api.DECK_ROOM_ID),
      f"r_ob12={r_ob12}")

# --- OB3: the lord's own death on the street lays (run last: kills player) ----
_place_char(pid, TOWN)
pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": TOWN, "x": 33.5, "z": -12.25})
if not heir_cids:
    spare_heir = disposable[-1]
    conn.execute("MATCH (p:Character {id: $p}), (h:Character {id: $h}) "
                 "CREATE (p)-[:IS_PARENT_OF]->(h), (h)-[:IS_CHILD_OF]->(p)",
                 {"p": pid, "h": spare_heir})
death_engine.kill(conn, pid, "slain", at_minute=t0 + 20, locations=L)
r_ob3 = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, loc.id, coalesce(r.place, '') ORDER BY loc.id LIMIT 1",
    {"id": pid},
)
check("OB3 the lord's own death on the street lays 'fallen' with his pose_store spot",
      bool(r_ob3) and r_ob3[0] == "fallen" and r_ob3[1] == TOWN
      and r_ob3[2] == "spot:33.50,-12.25",
      f"r_ob3={r_ob3}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED: " + f)
    sys.exit(1)
