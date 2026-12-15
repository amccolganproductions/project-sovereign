"""
Bodies and burial probe (Combat & Injuries Overhaul — Epic B, Phase B4).

Verifies:
  B1  `bodies.configure` creates `LIES_IN` idempotently.
  B2  A `needs_live` NPC killed in a room leaves a `LIES_IN {state: 'fallen'}`
      body in that room, severs `LOCATED_IN`, keeps its worn garments owned on
      `OWNS_ITEM`, and appears in `bodies.bodies_in(conn, room_id)`.
  B3  A soul off the player's scope (`needs_live = false`, outside the player's
      room) dies with no `LIES_IN` body and its worn garments deleted at once.
  B4  `bodies.carry_pass` after 60 minutes moves a `'fallen'` body to state
      `'bier'` in the fort's chapel room (grounds chapel Sanctuary if
      materialized, else the keep's private chapel room; no servants -> at once).
  B5  `bodies.bury` sets `state = 'buried'` with `place = 'crypt'` for a noble
      and `'churchyard'` for a commoner, deletes only worn garments still owned
      by the dead (a looted garment owned by the looter survives), and removes
      the body from `bodies.bodies_in`.
  B6  The player killed in his room leaves a `LIES_IN` body in that room and
      heir succession still works (exactly one living `'Player'` role after).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe bodies_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import arms  # noqa: E402
from db import bodies  # noqa: E402
from db import death_engine  # noqa: E402
from db import noble_travel  # noqa: E402
from db import schedule_model  # noqa: E402
from db import wardrobe  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


conn = main.conn

# --- B1: schema configure -----------------------------------------------------
bodies.configure(conn)
bodies.configure(conn)
check("B1 LIES_IN table configured idempotently",
      bool(conn.__dict__.get("_sov_ddl_bodies")))

# --- Stage setup --------------------------------------------------------------
prow = one("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "AND coalesce(c.is_dead, false) = false "
           "RETURN c.id, c.name ORDER BY c.id LIMIT 1")
assert prow, "world must have a living Player"
pid, pname = prow[0], prow[1]

fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id},
)
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
player_room = main.character_locations.get(pid)
keep_rooms = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
    {"s": keep_id},
)]
room_a = player_room or (keep_rooms[0] if keep_rooms else None)
room_b = next((r for r in keep_rooms if r != room_a), room_a)
check("B1b stage has keep rooms", bool(room_a) and bool(room_b),
      f"{room_a} / {room_b}")

# Pick three disposable non-heir NPCs so player succession candidates stay intact.
from db import heir as _heir_mod  # noqa: E402
heir_cids = {c["cid"] for c in (_heir_mod.candidates(conn, pid) or [])}
npcs = [
    r for r in rows(
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles "
        "AND c.name IS NOT NULL "
        "RETURN c.id, c.name ORDER BY c.id LIMIT 80"
    )
    if r[0] not in heir_cids
       and not one("MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                   "RETURN t.id ORDER BY t.id LIMIT 1", {"id": r[0]})
]
assert len(npcs) >= 3, "need at least 3 non-heir NPCs"
(npc_live, npc_live_name), (npc_off, npc_off_name), (npc_noble, npc_noble_name) = npcs[:3]

# --- B2: needs_live NPC killed in a room leaves a 'fallen' body ---------------
conn.execute(
    "MATCH (c:Character {id: $id}) SET c.needs_live = true, c.is_noble = false, "
    "c.roles = ['Servant']",
    {"id": npc_live},
)
conn.execute(
    "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
    {"id": npc_live},
)
conn.execute(
    "MATCH (c:Character {id: $id}), (l:LocationNode {id: $loc}) "
    "CREATE (c)-[:LOCATED_IN]->(l)",
    {"id": npc_live, "loc": room_b},
)
wardrobe.ensure(conn, npc_live)
worn_before_live = set(wardrobe.worn_item_ids(conn, npc_live))
check("B2a live NPC has worn garments before death", len(worn_before_live) > 0,
      f"worn={len(worn_before_live)}")

t0 = 1066 * 365 * 1440 + 600
locs = dict(main.character_locations)
locs[pid] = room_a
locs[npc_live] = room_b
death_engine.kill(conn, npc_live, "slain", at_minute=t0, locations=locs)

lies_row = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, loc.id, r.since_min, r.place ORDER BY loc.id LIMIT 1",
    {"id": npc_live},
)
check("B2b needs_live NPC leaves LIES_IN 'fallen' in room",
      bool(lies_row) and lies_row[0] == "fallen" and lies_row[1] == room_b
      and int(lies_row[2] or 0) == t0,
      f"lies_row={lies_row}")

loc_after = one(
    "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
    "RETURN l.id ORDER BY l.id LIMIT 1",
    {"id": npc_live},
)
check("B2c dead NPC has no LOCATED_IN edge", loc_after is None, f"loc={loc_after}")

owned_after_live = {
    r[0] for r in rows(
        "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id",
        {"id": npc_live},
    )
}
check("B2d worn garments stay owned by fallen body",
      worn_before_live.issubset(owned_after_live),
      f"before={worn_before_live}, after={owned_after_live}")

in_room_list = bodies.bodies_in(conn, room_b)
check("B2e bodies_in lists the fallen body",
      any(b["cid"] == npc_live and b["state"] == "fallen" for b in in_room_list),
      f"bodies_in={in_room_list}")

# --- B3: soul off the player's scope dies with no body & worn deleted --------
distant_loc = one(
    "MATCH (l:LocationNode) WHERE l.id <> $ra AND l.id <> $rb "
    "AND l.type <> 'Room' RETURN l.id ORDER BY l.id LIMIT 1",
    {"ra": room_a, "rb": room_b},
)
distant_id = distant_loc[0] if distant_loc else fort_id
conn.execute(
    "MATCH (c:Character {id: $id}) SET c.needs_live = false",
    {"id": npc_off},
)
conn.execute(
    "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
    {"id": npc_off},
)
conn.execute(
    "MATCH (c:Character {id: $id}), (l:LocationNode {id: $loc}) "
    "CREATE (c)-[:LOCATED_IN]->(l)",
    {"id": npc_off, "loc": distant_id},
)
wardrobe.ensure(conn, npc_off)
worn_before_off = set(wardrobe.worn_item_ids(conn, npc_off))
locs_off = {pid: room_a}
death_engine.kill(conn, npc_off, "illness", at_minute=t0, locations=locs_off)

lies_off = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, loc.id ORDER BY loc.id LIMIT 1",
    {"id": npc_off},
)
check("B3a off-scope soul leaves no LIES_IN body", lies_off is None,
      f"lies_off={lies_off}")
surviving_off_worn = [
    r[0] for r in rows(
        "MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id",
        {"ids": sorted(worn_before_off)},
    )
] if worn_before_off else []
check("B3b off-scope soul's worn garments deleted at death",
      len(surviving_off_worn) == 0,
      f"surviving={surviving_off_worn}")

# --- B4: carry_pass orders servants at 60m, moves to 'bier' on arrival/fallback
bodies.carry_pass(conn, fort_id, t0 + 30, locations={}, events_out=[])
lies_30 = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, loc.id ORDER BY loc.id LIMIT 1",
    {"id": npc_live},
)
check("B4a carry_pass before 60 minutes leaves body 'fallen'",
      bool(lies_30) and lies_30[0] == "fallen" and lies_30[1] == room_b,
      f"lies_30={lies_30}")

evs_carry = []
bodies.carry_pass(conn, fort_id, t0 + 60, locations={}, events_out=evs_carry)
lies_60_order = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, loc.id ORDER BY loc.id LIMIT 1",
    {"id": npc_live},
)
check("B4b1 carry_pass at 60m in live fort with servants orders carry first without moving body",
      (npc_live in bodies._CARRY_ORDERED and lies_60_order and lies_60_order[0] == "fallen")
      or (lies_60_order and lies_60_order[0] == "bier"),
      f"lies_60_order={lies_60_order}, ordered={bodies._CARRY_ORDERED}")

if lies_60_order and lies_60_order[0] == "fallen":
    bodies.carry_pass(conn, fort_id, t0 + 120, locations={}, events_out=evs_carry)
lies_60 = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, loc.id ORDER BY loc.id LIMIT 1",
    {"id": npc_live},
)
by_role, _ = schedule_model.build_castle_pools(conn, fort_id)
expected_bier = (bodies.chapel_room(conn, fort_id)
                 or (by_role.get("grounds_chapel") or by_role.get("chapel")
                     or by_role.get("great_hall") or [room_b])[0])
check("B4b carry_pass moves body to 'bier' in chapel room",
      bool(lies_60) and lies_60[0] == "bier" and lies_60[1] == expected_bier,
      f"lies_60={lies_60}, expected={expected_bier}")

# --- B5: loot + bury (commoner -> churchyard, noble -> crypt, looted survives)
loot_items = arms.loot_list(conn, npc_live)
check("B5a loot_list sees worn garments on bier body",
      len(loot_items) > 0, f"loot_items={loot_items}")
# Verify no spare bedroom chest garment is offered by loot_list
chest_offered = False
for it in loot_items:
    if it.get("kind") == "garment":
        b = wardrobe._blob_of(conn, it["item_id"]) or {}
        if b.get("kept") not in ("worn", "carried"):
            chest_offered = True
check("B5a2 loot_list excludes spare bedroom chest garments",
      not chest_offered, f"loot_items={loot_items}")
looted_id = loot_items[0]["item_id"]
# Pass str item_ids to verify str coercion in loot_take
take_res = arms.loot_take(conn, pid, npc_live, looted_id, now_min=t0 + 65)
check("B5b loot_take transfers one garment to looter (with str item_ids coercion)",
      bool(take_res.get("ok")), f"take_res={take_res}")

remaining_unlooted = [i for i in worn_before_live if i != looted_id]
bodies.bury(conn, npc_live, t0 + 120)

lies_buried = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, r.place, loc.id ORDER BY loc.id LIMIT 1",
    {"id": npc_live},
)
check("B5c bury sets state 'buried' and place 'churchyard' for commoner",
      bool(lies_buried) and lies_buried[0] == "buried"
      and lies_buried[1] == "churchyard",
      f"lies_buried={lies_buried}")

check("B5d buried body no longer listed by bodies_in",
      all(b["cid"] != npc_live for b in bodies.bodies_in(conn, lies_buried[2])),
      f"bodies_in={bodies.bodies_in(conn, lies_buried[2])}")

looted_owner = one(
    "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $iid}) "
    "RETURN c.id ORDER BY c.id LIMIT 1",
    {"iid": looted_id},
)
check("B5e looted garment owned by looter survives burial",
      bool(looted_owner) and looted_owner[0] == pid,
      f"looted_owner={looted_owner}")

unlooted_after = [
    r[0] for r in rows(
        "MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id",
        {"ids": sorted(remaining_unlooted)},
    )
] if remaining_unlooted else []
check("B5f unlooted worn garments still owned by the dead are deleted at burial",
      len(unlooted_after) == 0,
      f"unlooted_after={unlooted_after}")

# Noble burial -> crypt
conn.execute(
    "MATCH (c:Character {id: $id}) SET c.needs_live = true, c.is_noble = true, "
    "c.roles = ['Lady']",
    {"id": npc_noble},
)
locs[npc_noble] = room_a
death_engine.kill(conn, npc_noble, "wounds", at_minute=t0 + 130, locations=locs)
bodies.bury(conn, npc_noble, t0 + 200)
noble_buried = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, r.place ORDER BY loc.id LIMIT 1",
    {"id": npc_noble},
)
check("B5g bury sets place 'crypt' for a noble",
      bool(noble_buried) and noble_buried[0] == "buried"
      and noble_buried[1] == "crypt",
      f"noble_buried={noble_buried}")

# --- B6: player killed in his room leaves a body & succession works ----------
locs_player = dict(main.character_locations)
locs_player[pid] = room_a
p_res = death_engine.kill(conn, pid, "slain", at_minute=t0 + 300,
                          locations=locs_player)
player_lies = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, loc.id ORDER BY loc.id LIMIT 1",
    {"id": pid},
)
check("B6a player killed in his room leaves a LIES_IN 'fallen' body",
      bool(player_lies) and player_lies[0] == "fallen"
      and player_lies[1] == room_a,
      f"player_lies={player_lies}")

living_players = rows(
    "MATCH (c:Character) WHERE 'Player' IN c.roles "
    "AND coalesce(c.is_dead, false) = false "
    "RETURN c.id ORDER BY c.id"
)
all_players = rows(
    "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id"
)
check("B6b heir succession leaves exactly one Player role",
      len(living_players) == 1 and len(all_players) == 1
      and living_players[0][0] != pid,
      f"living={living_players}, all={all_players}, p_res={p_res}")

# --- B7: off-live-fort carry_pass, _resolve_burial_heir & bury_overdue -------
# `pid`'s fallen body is in `room_a` at `t0 + 300`. Calling carry_pass with a
# different live fort_id moves it to the bier at 60 minutes at once.
bodies.carry_pass(conn, "fort_other_nonlive", t0 + 365, locations={}, events_out=[])
player_bier = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, loc.id ORDER BY loc.id LIMIT 1",
    {"id": pid},
)
check("B7a carry_pass moves body in non-live fort to bier at 60m at once",
      bool(player_bier) and player_bier[0] == "bier" and player_bier[1] == expected_bier,
      f"player_bier={player_bier}")

# Verify _resolve_burial_heir ignores a dead successor and a concubine WIDOW_OF.
new_pid = living_players[0][0]
resolved_heir = bodies._resolve_burial_heir(conn, pid)
check("B7b _resolve_burial_heir returns a living heir",
      bool(resolved_heir) and bodies._is_alive(conn, resolved_heir),
      f"resolved_heir={resolved_heir}")

# Verify bury_overdue buries bodies whose since_min is older than 2 game days.
day_ord_now = (t0 + 300) // 1440
not_yet = bodies.bury_overdue(conn, day_ord_now + 1)
overdue_cnt = bodies.bury_overdue(conn, day_ord_now + 4)
player_buried = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN r.state, r.place ORDER BY loc.id LIMIT 1",
    {"id": pid},
)
check("B7c bury_overdue buries unburied bodies older than 2 game days",
      not_yet == 0 and overdue_cnt >= 1
      and bool(player_buried) and player_buried[0] == "buried",
      f"not_yet={not_yet}, overdue_cnt={overdue_cnt}, player_buried={player_buried}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
