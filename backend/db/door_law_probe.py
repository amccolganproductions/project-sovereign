"""
The door law probe (doors epic WP2) — deterministic, world-copy, no LLM.

Pins the law the user set on 2026-09-28:
  * any door can be BARRED, but only from the INSIDE (door_locks.bar_side);
    never from a court, a stair, a wall walk or the gate passage, and never
    from the corridor side of a chamber;
  * a door with a real iron LOCK turns only for its key-holders, from either
    side; a lock is per DOOR (the old _static_locked locked every door of a
    room that had one locked door);
  * a soul in a locked room is shut in — the castle pass keeps them there
    until a key turns, a hail cannot fetch them, no walk of their own begins;
  * a gaoler or guard passes; the justice/drama gaol override still holds a
    prisoner whatever the door;
  * GLOBALLY: for every building, with every bar thrown at once, every room
    that has a way out still reaches it. No bar ever traps anyone.

Runs on a COPY of the world (never the live file), through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe door_law_probe
"""
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import act_engine  # noqa: E402
import tick_engine  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import door_state as ds  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db.household_generator import role_key_of  # noqa: E402

conn = main.conn
LOCS = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def blob_of(b):
    if isinstance(b, str):
        try:
            b = json.loads(b)
        except ValueError:
            b = {}
    return b if isinstance(b, dict) else {}


def now():
    return de.now_abs(conn)


# calm-tide: the rota checks below assume an ORDINARY working day. A fresh world opens on
# 1 January, which is now a rest day for every soul (servants on their half-day), so step
# the copy's clock to the next day no faith keeps before anything is staged.
try:
    import datetime as _dt_dl
    from db import holy_day as _hd_dl
    _gd_dl = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    _nd_dl = _gd_dl
    while _hd_dl.any_day_on(_nd_dl):
        _nd_dl += _dt_dl.timedelta(days=1)
    if _nd_dl != _gd_dl:
        conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": _nd_dl})
        print(f"[probe] door law runs on an ordinary day: {_gd_dl} -> {_nd_dl}")
except Exception as _dl_exc:
    print(f"[probe] ordinary-day step skipped: {_dl_exc}")


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id, c.name ORDER BY c.id")[0]
pid, pname = pid[0], pid[1]
PLAYER = {"id": pid, "name": pname, "roles": ["Player"]}

# ---------------------------------------------------------------------------
# The keep: a fort whose rooms include a gaol behind an iron-locked door.
# ---------------------------------------------------------------------------
from db import fresh_fixtures  # noqa: E402
# a fresh world's keeps are shells: build interiors until one holds a gaol
fresh_fixtures.materialize_fort_with_role(conn, 'gaol')
fort = None
room_info = {}          # rid -> {name, role, z, owners}
for f_id, r_id, r_name, r_z, r_blob in rows(
        "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE f.type = 'Fortification' AND s.type = 'Structure' "
        "AND r.type = 'Room' "
        "RETURN f.id, r.id, r.name, r.z_level, r.blob ORDER BY f.id, r.id"):
    b = blob_of(r_blob)
    if b.get("room_role") == "gaol" and fort is None:
        fort = f_id
    room_info.setdefault(f_id, {})[r_id] = {
        "name": r_name, "role": b.get("room_role") or "", "z": r_z or 0,
        "owners": [c for c in (b.get("owner_cids") or []) if c]}
check("the world holds a keep with a gaol", fort is not None)
if fort is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
ROOMS = room_info[fort]
# HARNESS: the player is lord of ONE seat, and a round hall-and-tower keep is
# built WITHOUT a gaol (arch_hall_tower waives it), so where the player's own
# keep is one, the only gaol in the world belongs to another lord. Law 4 asks
# whether THE LORD of the keep holds its keys, so make the player the lord of
# this keep's county on the world copy (a second capital edge from his own
# title): the real lord is held to the same law.
_cap = rows("MATCH (p:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
            "RETURN p.id ORDER BY p.id", {"f": fort})
_held = rows("MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode)"
             "-[:CAPITAL_LOCATION]->(l:LocationNode) RETURN t.id, l.id "
             "ORDER BY t.id, l.id", {"c": pid})
if _cap and not any(l == _cap[0][0] for _t, l in _held):
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) "
                 "CREATE (t)-[:CAPITAL_LOCATION]->(l)",
                 {"t": _held[0][0] if _held else "title_player",
                  "l": _cap[0][0]})
dl.forget_keys()


def role(rid):
    return (ROOMS.get(rid) or {}).get("role", "")


def nbrs(rid):
    g = dl._geo(conn, rid) or {"nbrs": {}}
    return g["nbrs"]


GAOL = next(r for r in sorted(ROOMS) if role(r) == "gaol")
GUARD = next((o for o, n in sorted(nbrs(GAOL).items())
              if n["room"] and n["locked"]), None)
check("the gaol's door carries an iron lock (has_lock, undirected)",
      GUARD is not None and dl.has_lock(conn, GAOL, GUARD)
      and dl.has_lock(conn, GUARD, GAOL))

# A chamber off a corridor: one Room door, to a same-level room that is not
# itself an open/circulation room.
CHAMBER = CORRIDOR = None
for rid in sorted(ROOMS):
    if role(rid) not in ("officer_chamber", "family_chamber", "lodging",
                         "guest_chamber", "servant_dorm", "solar"):
        continue
    room_n = [(o, n) for o, n in nbrs(rid).items() if n["room"]]
    if len(room_n) != 1:
        continue
    o, n = room_n[0]
    if ROOMS.get(o, {}).get("z") == ROOMS[rid]["z"] \
            and role(o) not in dl.NO_BAR_ROLES and not n["locked"]:
        CHAMBER, CORRIDOR = rid, o
        break
check("a chamber off a corridor exists", CHAMBER is not None)

# Residents: a plain servant (no key, not the chamber's owner), a guard.
residents = rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode)"
    "<-[:CONTAINS]-(f:LocationNode {id: $f}) "
    "RETURN c.id, c.name, c.roles ORDER BY c.id", {"f": fort})
servants, guards = [], []
for cid, nm, roles in residents:
    rk = role_key_of(list(roles or []))
    if rk in dl.KEY_OFFICES or dl._is_key_office(roles):
        if rk == "guard":
            guards.append({"id": cid, "name": nm, "roles": list(roles or [])})
        continue
    if rk in ("chambermaid", "laundress", "hall_servant", "groom",
              "kitchen_boy", "under_cook", "handmaid", "page", "cook",
              "butler", "stablemaster", "courier"):
        if CHAMBER and cid in ROOMS[CHAMBER]["owners"]:
            continue
        servants.append({"id": cid, "name": nm, "roles": list(roles or [])})
check("the household has plain servants and a guard",
      len(servants) >= 3 and len(guards) >= 1,
      f"servants={len(servants)} guards={len(guards)}")
S, S2, S3 = (servants + [None, None, None])[:3]
K = guards[0] if guards else None


def put(cid, rid):
    if cid == pid:
        move_engine._write_both(pid, rid)
    else:
        LOCS[cid] = rid


def act(actor, verb, to_id):
    return act_engine.perform_act(
        conn, actor, verb,
        door={"room_id": to_id, "room_name": ROOMS.get(to_id, {}).get("name")},
        in_parley=True)


def empty_room(rid, into):
    for c, r in list(LOCS.items()):
        if r == rid and c != pid:
            LOCS[c] = into


# ============================ 1. the bar's side =============================
print("\n1. bar_side — only from the inside")
if CHAMBER:
    check("bar side of a chamber-off-corridor is the chamber",
          dl.bar_side(conn, CHAMBER, CORRIDOR) == CHAMBER
          and dl.bar_side(conn, CORRIDOR, CHAMBER) == CHAMBER)
check("the gaol's gate carries no bar at all",
      dl.bar_side(conn, GAOL, GUARD) is None)

# Every door in the world: no court / stair / wall walk / gate passage ever
# holds a bar; no stair edge (two levels) and no gate carries one.
all_rooms = [r[0] for r in rows(
    "MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id")]
bad_holder, bad_stair, n_doors = [], [], 0
for rid in all_rooms:
    g = dl._geo(conn, rid)
    if not g:
        continue
    for oid, n in g["nbrs"].items():
        if not n["room"] or oid < rid:
            continue
        n_doors += 1
        side = dl.bar_side(conn, rid, oid)
        go = dl._geo(conn, oid) or {}
        if side is not None and (dl._geo(conn, side) or {}).get("role") \
                in dl.NO_BAR_ROLES:
            bad_holder.append((rid, oid, side))
        if side is not None and ((g["z"] or 0) != (go.get("z") or 0)
                                 or n["kind"] == "gate"):
            bad_stair.append((rid, oid))
check(f"no open/circulation room ever holds a bar ({n_doors} doors)",
      not bad_holder, str(bad_holder[:3]))
check("no stair edge and no gate carries a bar", not bad_stair,
      str(bad_stair[:3]))

# ============================ 2. who bars ===================================
print("\n2. who bars — anyone inside, nobody from the corridor")
if CHAMBER and S:
    put(pid, CORRIDOR)
    r = act(PLAYER, "bolt_door", CHAMBER)
    check("corridor-side bar refused, in fiction",
          r["refused"] and "far side" in (r["narration"] or ""),
          r.get("narration"))
    check("the corridor side is told can_bar False",
          dl.door_facts(conn, CORRIDOR, CHAMBER, now(), LOCS, pid,
                        CORRIDOR)["can_bar"] is False)

    put(S["id"], CHAMBER)
    r = act(S, "bolt_door", CORRIDOR)
    check("a non-owner bars a chamber from inside", r["ok"],
          r.get("narration"))
    check("a thrown bar reads 'barred' (not 'locked')",
          dl.door_status(conn, CHAMBER, CORRIDOR, now(), LOCS) == "barred")
    ok, _n, knock, kind = dl.door_verdict(
        conn, {"id": "probe_walker"}, CHAMBER, now(),
        locations={"probe_walker": CORRIDOR}, from_room=CORRIDOR)
    check("the corridor is refused with kind 'bar'",
          not ok and kind == dl.BAR and knock)
    ok2, _n2, _k2, _kd2 = dl.door_verdict(
        conn, {"id": S["id"]}, CORRIDOR, now(), locations=LOCS,
        from_room=CHAMBER)
    check("the barer's own side passes", ok2)
    check("a bar never shuts its holder in",
          not dl.shut_in(conn, S["id"], CHAMBER, now(), LOCS))

    # The deed menu offers the bar per the law, and says why not.
    from db import deed_menu
    m_in = deed_menu.build_deed_menu(conn, S, [S, PLAYER], locations=LOCS,
                                     now_min=now(), room_id=CHAMBER)
    d_in = next((d for d in m_in["doors"] if d["room_id"] == CORRIDOR), {})
    check("deed menu (inside): unbolt offered on the barred door",
          "unbolt" in (d_in.get("dos") or []) and "bar_here" in
          (d_in.get("hints") or []), str(d_in))
    m_out = deed_menu.build_deed_menu(conn, S2 or S, [PLAYER],
                                      locations=LOCS, now_min=now(),
                                      room_id=CORRIDOR)
    d_out = next((d for d in m_out["doors"] if d["room_id"] == CHAMBER), {})
    check("deed menu (corridor): no bar verb, and the hint says why",
          not ({"bolt", "unbolt"} & set(d_out.get("dos") or []))
          and "bar_far" in (d_out.get("hints") or []), str(d_out))
    _vs = deed_menu.act_variants(m_in)
    _door_vs = [v for v in _vs
                if v["properties"]["verb"].get("const") == "door"]
    check("grammar: open/close on every door, the bar only where allowed",
          _door_vs and _door_vs[0]["properties"]["do"]["enum"]
          == ["open", "close"]
          and any(v["properties"]["do"]["enum"] == ["unbolt"]
                  for v in _door_vs[1:]))

    # ======================== 3. leaving draws the bar ======================
    print("\n3. leaving draws the bar")
    empty_room(CHAMBER, CORRIDOR)
    ds.lift_orphan_bars(conn, LOCS, now())
    check("an NPC's bar lapses when its room empties",
          ds.get(conn, CHAMBER, CORRIDOR, now()) is None)

    # The player walks out through a bar someone ELSE threw on his side.
    put(S["id"], CHAMBER)
    put(pid, CHAMBER)
    r = act(S, "bolt_door", CORRIDOR)
    check("(the servant bars it again, the lord beside her)", r["ok"])
    move_engine.move_player(CORRIDOR, lock="check")
    check("walking out draws anyone's bar on your own side",
          ds.get(conn, CHAMBER, CORRIDOR, now()) is None
          and LOCS.get(pid) == CORRIDOR)

    # The player's own bar persists until drawn; passing it draws it.
    put(pid, CHAMBER)
    r = act(PLAYER, "bolt_door", CORRIDOR)
    e = ds.get(conn, CHAMBER, CORRIDOR, now())
    check("the player's bar persists (no dawn)", r["ok"] and e is not None
          and e.get("until") is None)
    empty_room(CHAMBER, CORRIDOR)
    ds.lift_orphan_bars(conn, {"x": CORRIDOR}, now())
    check("...and the orphan sweep leaves the player's bar alone",
          ds.get(conn, CHAMBER, CORRIDOR, now()) is not None)
    move_engine.move_player(CORRIDOR, lock="check")
    check("the player's own bar is drawn as he passes",
          ds.get(conn, CHAMBER, CORRIDOR, now()) is None)

# ============================ 4. the iron lock ===============================
print("\n4. the iron lock — per door, key-holders only")
dl.forget_keys()
check("the lord holds the keep's keys", dl.holds_key(conn, pid, GUARD, GAOL))
check("a plain servant does not", S and not dl.holds_key(conn, S["id"],
                                                          GUARD, GAOL))
check("a guard does", K and dl.holds_key(conn, K["id"], GUARD, GAOL))
check("the gaol door is locked by default",
      dl.door_status(conn, GUARD, GAOL, now(), LOCS) == "locked")

put(pid, GUARD)
r = act(PLAYER, "unlock_door", GAOL)
check("key-holder unlocks from outside", r["ok"]
      and dl.door_status(conn, GUARD, GAOL, now(), LOCS) != "locked",
      r.get("narration"))
r = act(PLAYER, "lock_door", GAOL)
check("key-holder locks from outside", r["ok"]
      and dl.door_status(conn, GUARD, GAOL, now(), LOCS) == "locked")
put(pid, GAOL)
r = act(PLAYER, "unlock_door", GUARD)
check("key-holder unlocks from inside", r["ok"]
      and not dl.lock_engaged(conn, GAOL, GUARD))
r = act(PLAYER, "lock_door", GUARD)
check("key-holder locks from inside", r["ok"]
      and dl.lock_engaged(conn, GAOL, GUARD))
ok, _n, _k, kind = dl.door_verdict(conn, {"id": pid}, GUARD, now(),
                                   locations=LOCS, from_room=GAOL)
check("a key-holder passes a locked door", ok)
if S:
    put(S["id"], GUARD)
    r = act(S, "unlock_door", GAOL)
    check("a non-key-holder is refused the key",
          r["refused"] and "Iron" in (r["narration"] or ""))
    ok, _n, _k, kind = dl.door_verdict(conn, {"id": S["id"]}, GAOL, now(),
                                       locations=LOCS, from_room=GUARD)
    check("...and refused passage with kind 'lock'", not ok and kind == dl.LOCK)
    r = act(S, "bolt_door", GAOL)
    check("the gaol's iron answers no bar",
          r["refused"] and "Iron" in (r["narration"] or ""))
put(pid, GUARD)
# A locked door can also be barred — the two states never share a field.
ds.set_lock(conn, GUARD, GAOL, True, pid, now())
ds.set_state(conn, GUARD, GAOL, "bolted", pid, GAOL, now())
_e = ds.get(conn, GUARD, GAOL, now())
check("a lock and a bar ride one entry independently",
      _e is not None and _e.get("state") == "bolted"
      and not dl.lock_engaged(conn, GUARD, GAOL))
ds.clear(conn, GUARD, GAOL)
check("clearing the bar leaves the lock as it was",
      not dl.lock_engaged(conn, GUARD, GAOL)
      and ds.get(conn, GUARD, GAOL, now()) is None)
ds.set_lock(conn, GUARD, GAOL, False, pid, now())
check("locking it again returns it to its default",
      dl.lock_engaged(conn, GUARD, GAOL))

# ======================= 5. the _static_locked bug ===========================
print("\n5. one locked door no longer locks the room's other doors")
X = Y1 = Y2 = None
for rid in sorted(ROOMS):
    rn = sorted(o for o, n in nbrs(rid).items()
                if n["room"] and not n["locked"] and o in ROOMS
                and ROOMS[o]["z"] == ROOMS[rid]["z"])
    if len(rn) >= 2 and not any(n["locked"] for n in nbrs(rid).values()):
        X, Y1, Y2 = rid, rn[0], rn[1]
        break
check("a room with two plain doors exists", X is not None)
if X:
    # Lock ONE door, stamped on one direction only (as worldgen does).
    conn.execute("MATCH (a:LocationNode {id: $a})-[e:CONNECTS_TO]->"
                 "(b:LocationNode {id: $b}) SET e.locked = true",
                 {"a": Y1, "b": X})
    dl._LOCK_MEMO.clear()
    dl._GEO.clear()
    t = now()
    check("the locked door reads locked",
          dl.door_status(conn, X, Y1, t, LOCS) == "locked")
    check("the room's OTHER door does not",
          dl.door_status(conn, X, Y2, t, LOCS) != "locked"
          and not dl.has_lock(conn, X, Y2))
    if S:
        ok, _n, _k, kind = dl.door_verdict(conn, {"id": S["id"]}, X, t,
                                           locations=LOCS, from_room=Y2)
        check("...and passes by it", ok or kind != dl.LOCK)
    conn.execute("MATCH (a:LocationNode {id: $a})-[e:CONNECTS_TO]->"
                 "(b:LocationNode {id: $b}) SET e.locked = false",
                 {"a": Y1, "b": X})
    dl._LOCK_MEMO.clear()
    dl._GEO.clear()

# ======================= 6. shut in — the castle pass ========================
print("\n6. shut in: held until a key turns")
DAY = "1066-01-05"
# The gaoler's round (doors WP3) lets a warrantless soul out at the first
# daytime pass of each day; this section pins what the LOCK alone does
# between rounds, so today's round is marked as already walked. The round
# itself is trespass_probe's to check.
tick_engine._GAOL_ROUND_DAY[fort] = now() // 1440
if S:
    # The live tick now WALKS the rota (walk-only epic): a clock advance in an
    # earlier section may have armed a rota walk for her, and a walker is
    # skipped by the castle pass. Section 6 pins the LOCK, not the lanes.
    ie._notes.pop(S["id"], None)
    put(S["id"], GAOL)
    check("a servant in the locked gaol is shut in",
          dl.shut_in(conn, S["id"], GAOL, now(), LOCS))
    tick_engine._SHUT_IN_SAID.pop(S["id"], None)
    for h in (10, 11):
        tick_engine._castle_pass(fort, h, DAY, LOCS, set(), [],
                                 random.Random(7))
        check(f"held in the gaol through the {h}:00 pass",
              LOCS.get(S["id"]) == GAOL, str(LOCS.get(S["id"])))
    check("[shut-in] was said once for her this hour",
          S["id"] in tick_engine._SHUT_IN_SAID)
    check("no walk of her own begins behind the iron",
          ie._begin_goto(conn, fort, S["id"], S["name"], CORRIDOR or GUARD,
                         "somewhere", LOCS, now()) == "goto:shut_in")
    put(pid, GUARD)
    code = None
    try:
        main.hail_npc(main.HailRequest(npc_id=S["id"]))
    except HTTPException as ex:
        code = ex.status_code
    check("a hail cannot fetch a soul locked in", code == 503
          and LOCS.get(S["id"]) == GAOL, str(code))
    ds.set_lock(conn, GUARD, GAOL, True, pid, now())
    tick_engine._castle_pass(fort, 12, DAY, LOCS, set(), [],
                             random.Random(7))
    check("unlocked, she keeps her rota again",
          LOCS.get(S["id"]) != GAOL, str(LOCS.get(S["id"])))
    ds.set_lock(conn, GUARD, GAOL, False, pid, now())

# The keepers of the cells pass.
if K:
    put(K["id"], GAOL)
    check("a guard is never shut in by the gaol lock",
          not dl.shut_in(conn, K["id"], GAOL, now(), LOCS))
if S2:
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                 {"id": S2["id"], "r": ["Resident", "Household", "Gaoler"]})
    dl.forget_keys()
    put(S2["id"], GAOL)
    check("a gaoler (a raw role, no catalog key) holds the key",
          dl.holds_key(conn, S2["id"], GUARD, GAOL)
          and not dl.shut_in(conn, S2["id"], GAOL, now(), LOCS))
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                 {"id": S2["id"], "r": S2["roles"]})
    dl.forget_keys()

# ================ 7. the gaol override still holds a prisoner ================
print("\n7. the gaol override (the sentence) still holds")
if S3:
    ev_id = "ev_probe_door_law_gaol"
    t = now()
    probe_fixtures.ensure_node(conn, "EventNode", ev_id)  # not MERGE: Kuzu Law #10
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.type = 'justice'",
                 {"id": ev_id})
    gd = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    for col, val in (("fort_id", fort), ("created_date", gd),
                     ("state", "occurred"), ("detail", "{}"),
                     ("template_key", "probe"), ("subject_id", S3["id"]),
                     ("target_id", ""), ("abs_minute", t),
                     ("duration_min", 0), ("room_id", ""),
                     ("room_name", ""), ("juiciness", 0), ("rumor_t0", 0),
                     ("is_public", False)):
        try:
            conn.execute(f"MATCH (e:EventNode {{id: $id}}) SET e.{col} = $v",
                         {"id": ev_id, "v": val})
        except Exception as exc:
            print(f"   (event column {col} not set: {exc})")
    de.apply_gaol(conn, fort, {"id": ev_id, "detail_obj": {}}, S3["id"], t,
                  None, days=3)
    ov = de.live_overrides(conn, fort)
    cell = ov.get(S3["id"])
    check("the sentence stages the prisoner in the cell", cell is not None,
          str(cell))
    if cell:
        put(S3["id"], next(iter(sorted(r for r in ROOMS
                                       if role(r) == "great_hall")), GUARD))
        # Even with the cell door UNLOCKED the override is what holds him.
        ds.set_lock(conn, GUARD, GAOL, True, pid, now())
        # HARNESS: a rota walk an earlier section's pass began for him (the
        # live pump leaves a soul on his own feet, exempt from the settle
        # pass) is not this section's business: this one asks whether the
        # OVERRIDE places him, so he is off his own feet (as S's is, above).
        ie._notes.pop(S3["id"], None)
        # HARNESS: a keep with the cell block (cells.py, since the cell-block
        # epic) sentences a man to a CELL behind a second iron door off the
        # gaol passage; the settle pass keeps a soul out of a sealed room, so
        # "door open" means every door on the way in, not only the guard's.
        if cell != GAOL and cell in nbrs(GAOL):
            ds.set_lock(conn, GAOL, cell, True, pid, now())
        for h in (14, 15):
            tick_engine._castle_pass(fort, h, DAY, LOCS, set(), [],
                                     random.Random(3))
            check(f"the override holds the prisoner at {h}:00 (door open)",
                  LOCS.get(S3["id"]) == cell,
                  f"at={LOCS.get(S3['id'])} cell={cell} ov={ov.get(S3['id'])}")
        ds.set_lock(conn, GUARD, GAOL, False, pid, now())
        tick_engine._castle_pass(fort, 16, DAY, LOCS, set(), [],
                                 random.Random(3))
        check("...and with the door locked again",
              LOCS.get(S3["id"]) == cell,
              f"at={LOCS.get(S3['id'])} cell={cell}")
        # A term served: the release is an ESCORT, not an unlock (doors
        # review 2026-09-28) — the freed is walked out into the room beyond,
        # the key turns behind them, and a sentenced cellmate stays in.
        LOCS[S3["id"]] = cell
        mate = S2 or S
        if mate and cell == GAOL:
            put(mate["id"], GAOL)
        to = dl.let_out(conn, S3["id"], now(), LOCS, by="reeve")
        check("a release escorts the freed out of the cell",
              (cell != GAOL) or (to is not None and to != GAOL
                                 and LOCS.get(S3["id"]) == to),
              f"to={to} at={LOCS.get(S3['id'])}")
        check("...into the room beyond its locked door",
              (cell != GAOL) or to == GUARD, f"to={to} guard={GUARD}")
        check("...and the lock stays turned for the next prisoner",
              (cell != GAOL) or dl.lock_engaged(conn, GAOL, GUARD))
        check("...and the cellmate is not let out with them",
              (cell != GAOL) or not mate or LOCS.get(mate["id"]) == GAOL,
              str(mate and LOCS.get(mate["id"])))
        check("a soul not in a locked room is left alone (never walked back "
              "into the cell)",
              dl.let_out(conn, S3["id"], now(), LOCS, by="reeve") is None
              and LOCS.get(S3["id"]) == (to or cell))
        if mate:
            put(mate["id"], GUARD)
        ds.set_lock(conn, GUARD, GAOL, False, pid, now())

# ===================== 8. the overlay store's hygiene ========================
print("\n8. the door-state store")
raw0 = rows("MATCH (g:GameState) RETURN g.door_state")[0][0] or ""
if CHAMBER:
    ds.set_state(conn, CHAMBER, CORRIDOR, "shut", "probe", CHAMBER,
                 now() - 100, until=now() - 1)
    raw1 = rows("MATCH (g:GameState) RETURN g.door_state")[0][0] or ""
    dl.door_status(conn, CHAMBER, CORRIDOR, now(), LOCS)
    dl.shut_in(conn, pid, CHAMBER, now(), LOCS)
    raw2 = rows("MATCH (g:GameState) RETURN g.door_state")[0][0] or ""
    check("door_status and shut_in never write (an expired leaf stays put)",
          raw1 == raw2)
states = {}
for i in range(300):
    states[f"probe|a{i}||probe|b{i}"] = {"state": "shut", "by": "x",
                                         "side": None, "minute": i,
                                         "until": 1}
for i in range(5):
    states[f"probe|p{i}||probe|q{i}"] = {"state": "bolted", "by": pid,
                                         "side": "k", "minute": 0,
                                         "until": None}
    states[f"probe|l{i}||probe|m{i}"] = {"lock": {"state": "unlocked"}}
ds._save(conn, states)
if CHAMBER:
    ds.set_state(conn, CHAMBER, CORRIDOR, "shut", "probe", CHAMBER, now(),
                 until=now() + 60)
    after = ds._load(conn)
    check("the cap purges lapsed entries and keeps every persistent one",
          len(after) <= ds.CAP
          and all(f"probe|p{i}||probe|q{i}" in after for i in range(5))
          and all(f"probe|l{i}||probe|m{i}" in after for i in range(5)),
          f"n={len(after)}")
ds._save(conn, {})

# ============ 9. GLOBAL: no bar ever traps anyone, anywhere ==================
print("\n9. every building, every bar thrown at once")
seen, trapped, no_way, n_checked, n_buildings = set(), [], 0, 0, 0
for rid in all_rooms:
    if rid in seen:
        continue
    g = dl._geo(conn, rid)
    if not g:
        continue
    # This room's component.
    comp, stack = set(), [rid]
    while stack:
        x = stack.pop()
        if x in comp:
            continue
        comp.add(x)
        for o, n in (dl._geo(conn, x) or {"nbrs": {}})["nbrs"].items():
            if n["room"] and o not in comp:
                stack.append(o)
    seen |= comp
    n_buildings += 1
    for start in sorted(comp):
        gs = dl._geo(conn, start)
        if gs["depth"] is None:
            no_way += 1
            continue
        n_checked += 1
        # With EVERY bar thrown from its bar side, a step X -> Y is open
        # unless Y's side holds the bar (bar_side == Y).
        frontier, visited, out = [start], {start}, False
        while frontier and not out:
            x = frontier.pop()
            for o, n in dl._geo(conn, x)["nbrs"].items():
                if not n["room"]:
                    out = True
                    break
                if o in visited or dl.bar_side(conn, x, o) == o:
                    continue
                visited.add(o)
                frontier.append(o)
        if not out:
            trapped.append(start)
check(f"no bar traps anyone ({n_checked} rooms in {n_buildings} buildings, "
      f"{no_way} with no way out at all)", n_checked > 0 and not trapped,
      str(trapped[:5]))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
