"""
Owner's door, both ways probe (Wave 4 — W4.7, G#17).

Pins:
  (a)  An NPC owner of a privacy-3 chamber leads a non-lover by day (scene walk,
       held walk, and follow lane). Both end inside and the scene goes on there.
  (b)  The same at night: NIGHT_BAR lifted for the guest.
  (c)  NEGATIVES:
       - a BAR thrown inside by a third soul stops both (and _barred_by_door
         returns True);
       - a LOCK without a key stops the guest;
       - a SITTING stops;
       - a host who does NOT own the room gives no pass;
       - a host not inside and not stepping gives no pass;
       - _barred_by_door returns False when the owner's pass lifts the door.
  (d)  Equivalence: over a grid of (verdict kind x lord inside/outside x
       owner/non-owner x target/principal), the new _lord_owns_pass and
       _escorted_passage return the exact answers of the verbatim old bodies.
  (e)  An NPC lady in an intimate hold in her chamber: her handmaid's
       door_verdict refuses and attendant_held_out == "private". The next
       castle pass leaves the handmaid outside. NEGATIVE: the same lady merely
       talking does not hold her out.
  (e2) R-W4 #5: the same lady after a proposition scene that COUPLED and closed
       "said their fill" (no _held_poses entry, the _abed_hour mark set):
       attendant_held_out == "private" until t0+60; at t0+61 it is None and the
       handmaid's next castle pass lets her in.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe owner_pass_probe
"""
import contextlib
import datetime as _dt
import io
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main                                # noqa: E402
import parley_session as ps                # noqa: E402
import tick_engine                         # noqa: E402
from db import bed_favourite as _bf        # noqa: E402
from db import door_locks as dl            # noqa: E402
from db import door_state as ds            # noqa: E402
from db import drama_engine as de          # noqa: E402
from db import handshake                   # noqa: E402
from db import idle_engine as ie           # noqa: E402
from db import noble_travel                # noqa: E402
from db import npc_scene                   # noqa: E402
from db import order_engine as oe          # noqa: E402
from db import outings                     # noqa: E402
from db import pose_book                   # noqa: E402
from db import probe_fixtures              # noqa: E402
from db import probe_harness as ph         # noqa: E402
from db import sneak_state as ss           # noqa: E402
from db import valet_engine as ve          # noqa: E402
from db import verb_law                    # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


ph.assert_single_identity()
conn = main.conn
LOC = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def now():
    return de.now_abs(conn)


# ---------------------------------------------------------------------------
# Verbatim pre-W4.7 oracles for probe (d)
# ---------------------------------------------------------------------------

def _old_lord_owns_pass(conn_, cid, from_room, step, t_cid, player_id, now_min,
                        locations):
    if t_cid != player_id or not step or locations.get(player_id) != step:
        return False
    try:
        from db import door_locks as _dl
        kind = _dl.door_verdict(conn_, {"id": cid}, step, now_min,
                                locations=locations, from_room=from_room)[3]
        if kind not in (_dl.PRIVACY, _dl.NIGHT_BAR):
            return False
        row = _dl._room_row(conn_, step)
        return player_id in (((row or {}).get("blob") or {})
                             .get("owner_cids") or [])
    except Exception:
        return False


def _old_escorted_passage(conn_, cid, room_id, now_min, locations, principal):
    try:
        from db import door_locks
        if not principal or locations.get(principal) != room_id:
            return False
        allowed, _n, _k, kind = door_locks.door_verdict(
            conn_, {"id": cid}, room_id, now_min, locations=locations,
            from_room=locations.get(cid))
        if allowed or kind not in (door_locks.PRIVACY, door_locks.NIGHT_BAR):
            return False
        row = door_locks._room_row(conn_, room_id)
        return principal in (((row or {}).get("blob") or {}).get("owner_cids") or [])
    except Exception:
        return False


# ---------------------------------------------------------------------------
# World setup (passes on ANY world: discover by shape, mint fixture if needed)
# ---------------------------------------------------------------------------

probe_fixtures.step_to_ordinary_day(conn, "owner_pass")
ph.set_clock(conn, 13 * 60)       # 13:00 — daytime duty hour, outside meals

pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
fort = noble_travel._fort_of(pid)
if not fort:
    frows = rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                 "RETURN f.id ORDER BY f.id LIMIT 1")
    fort = frows[0][0] if frows else None
assert fort, "no fortification in this world"

# Find the keep structure containing rooms under fort.
keep_rooms = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode) "
    "WHERE s.type = 'Structure' AND r.type = 'Room' "
    "RETURN s.id, r.id, r.name, r.blob ORDER BY s.id, r.id", {"f": fort})
by_struct = {}
for sid, rid, rname, rblob in keep_rooms:
    by_struct.setdefault(sid, []).append((rid, rname, rblob))
assert by_struct, "no keep rooms in this fort"
keep = max(sorted(by_struct), key=lambda s: len(by_struct[s]))
rooms_meta = by_struct[keep]
room_ids = [r[0] for r in rooms_meta]

# Find solar (if any) so we avoid mutating the lord's own chamber when possible.
pbed = rows("MATCH (c:Character {id: $p})-[:SLEEPS_AT]->(r:LocationNode) "
            "RETURN r.id ORDER BY r.id LIMIT 1", {"p": pid})
SOLAR = pbed[0][0] if pbed else None

roster = de._load_roster(conn, fort)
_live_ov = set(de.live_overrides(conn, fort) or ())
_gone_out, _off_duty = outings.now_sets(conn, fort)
_pg_map = ve.serves_pairs(conn)
_lord_pages = {p for p, l in _pg_map.items() if l == pid}

# Eligible adult, living, non-placeholder, fit-to-speak NPCs in this fort.
fit = [
    m for m in roster
    if not m.get("is_placeholder") and not m.get("is_player")
    and m["cid"] != pid and m["cid"] not in _lord_pages
    and m["cid"] not in _live_ov and m["cid"] not in _gone_out
    and m["cid"] not in _off_duty
    and npc_scene._fit_to_speak(conn, m["cid"])
]
check("0. fort has at least 4 eligible NPCs", len(fit) >= 4, str(len(fit)))
if len(fit) < 4:
    sys.exit(1)

NM = {m["cid"]: m["name"] for m in fit}
fit_ids = [m["cid"] for m in fit]

# Pick a chamber with an adjacent room HALL where:
#   - _first_step(conn, HALL, CHAMBER) == CHAMBER
#   - no static iron lock between HALL and CHAMBER
#   - bar_side(conn, CHAMBER, HALL) is not None (so BAR can be thrown inside)
CHAMBER = HALL = CHAMBER_NAME = None
CHAMBER_ORIG_BLOB = None

def _parse_blob(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            return json.loads(raw) or {}
        except ValueError:
            return {}
    return {}

# Prefer an existing NPC-owned privacy-3 chamber, else any non-solar room.
_ordered_rooms = []
for rid, rname, rblob in rooms_meta:
    b = _parse_blob(rblob)
    owners = [c for c in (b.get("owner_cids") or []) if c]
    score = (
        0 if (rid != SOLAR and b.get("room_role") in dl.BARRED_KINDS
              and int(b.get("privacy") or 0) >= 3
              and any(o in fit_ids for o in owners))
        else 1 if (rid != SOLAR and b.get("room_role") in dl.BARRED_KINDS)
        else 2 if rid != SOLAR
        else 3
    )
    _ordered_rooms.append((score, rid, rname, rblob))
_ordered_rooms.sort(key=lambda t: (t[0], t[1]))

for _sc, rid, rname, rblob in _ordered_rooms:
    for adj in sorted(ss._adjacent_rooms(conn, rid)):
        if adj not in room_ids or adj == rid:
            continue
        if ie._first_step(conn, adj, rid) != rid:
            continue
        if dl.has_lock(conn, adj, rid):
            continue
        if dl.bar_side(conn, rid, adj) is None:
            continue
        CHAMBER, HALL, CHAMBER_NAME, CHAMBER_ORIG_BLOB = rid, adj, rname, rblob
        break
    if CHAMBER:
        break

check("0b. found chamber + adjacent hall with barrable, unlocked door",
      bool(CHAMBER and HALL), f"chamber={CHAMBER} hall={HALL}")
if not (CHAMBER and HALL):
    sys.exit(1)

SPARE = next((r for r in room_ids if r not in (CHAMBER, HALL)), HALL)

# Choose LADY (owner), GUEST (non-lover, non-key-holder), THIRD (bystander),
# HANDMAID (resident servant). Prefer an existing owner of CHAMBER if eligible.
_cblob = _parse_blob(CHAMBER_ORIG_BLOB)
_existing_owners = [c for c in (_cblob.get("owner_cids") or []) if c in fit_ids]
LADY = _existing_owners[0] if _existing_owners else fit_ids[0]


def _has_romance_edge(a, b):
    r = rows(
        "MATCH (x:Character {id: $a})-[r:IS_LOVER|CONCUBINE_OF|MARRIED_TO]"
        "-(y:Character {id: $b}) RETURN count(r)", {"a": a, "b": b})
    return bool(r and int(r[0][0] or 0) > 0)


def _serves_of(cid):
    r = rows("MATCH (c:Character {id: $id}) RETURN c.serves_cid", {"id": cid})
    return r[0][0] if r else None


# Pick (LADY, GUEST) with no romance edge between them, GUEST not LADY's
# bed_favourite, not serving LADY, and not holding a key to (HALL, CHAMBER).
_lady_cands = _existing_owners + [c for c in fit_ids if c not in _existing_owners]
LADY = GUEST = None
for _lc in _lady_cands:
    _gc = next(
        (c for c in fit_ids
         if c != _lc and not _has_romance_edge(c, _lc)
         and _bf.current(conn, _lc) != c and _serves_of(c) != _lc
         and not dl.holds_key_at(conn, c, HALL, CHAMBER, at_min=now())),
        None,
    )
    if _gc is not None:
        LADY, GUEST = _lc, _gc
        break
if GUEST is None:
    LADY, GUEST = fit_ids[0], fit_ids[1]
THIRD = next(c for c in fit_ids if c not in (LADY, GUEST))
HANDMAID = next(c for c in fit_ids if c not in (LADY, GUEST, THIRD))

# Save mutable state to restore in finally.
_saved_chars = {}
for _cid in (LADY, GUEST, THIRD, HANDMAID):
    _r = rows("MATCH (c:Character {id: $id}) "
              "RETURN c.gender, c.dob, c.roles, c.serves_cid", {"id": _cid})[0]
    _saved_chars[_cid] = _r

# Clear any other character serving LADY so serves_pairs picks HANDMAID.
_other_servants = rows(
    "MATCH (c:Character) WHERE c.serves_cid = $lady AND c.id <> $hm "
    "RETURN c.id ORDER BY c.id", {"lady": LADY, "hm": HANDMAID})
_other_servant_ids = [r[0] for r in _other_servants]

# Save stubs.
_real_has_lock = dl.has_lock
_real_sitting_hall = dl.sitting_hall
_real_conceive = handshake.conceive
_real_mem = main.generate_single_character_memory
_real_reck = main.fire_reckoning
_real_vl_asleep = verb_law._asleep
_real_ie_asleep = ie._is_asleep
_real_door_verdict = dl.door_verdict
_real_room_row = dl._room_row

_probe_locks = set()
_sitting_rooms = set()


def _set_chamber_blob(owner_cids, privacy=3, room_role="family_chamber"):
    b = _parse_blob(CHAMBER_ORIG_BLOB)
    b["room_role"] = room_role
    b["privacy"] = privacy
    b["owner_cids"] = list(owner_cids)
    conn.execute("MATCH (r:LocationNode {id: $id}) SET r.blob = $b",
                 {"id": CHAMBER, "b": json.dumps(b)})


def _reset_lanes():
    ie._held_poses.clear()
    ie._notes.clear()
    ie._pair_release_due.clear()
    npc_scene._scene = None
    npc_scene._job = None
    ps.release_background()
    main.active_parley_members.clear()
    dl._door_grants.clear()
    ds.clear_into(conn, CHAMBER)
    for c in (LADY, GUEST, THIRD, HANDMAID):
        pose_book.release(conn, c)


def _clear_chamber(keep=()):
    for c, r in list(LOC.items()):
        if r == CHAMBER and c not in keep:
            LOC[c] = SPARE


def _drive_scene_walk(sc, t_start, max_steps=10):
    res = None
    for _ in range(max_steps):
        ie._pulse_tick["n"] += 1
        ie._advance_gotos(conn, fort, LOC, roster, pid, [], t_start)
        res = npc_scene._walk_tick(conn, sc, LOC, pid, t_start)
        if npc_scene.live() is None or not sc.get("walk"):
            break
    return res


try:
    # Make LADY adult Female, GUEST adult Male (no key role, no serves_cid),
    # THIRD adult Male, HANDMAID adult Female bound as Handmaid to LADY.
    _yr = de.game_clock(conn)[0].year
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.gender = 'Female', c.dob = $d",
        {"id": LADY, "d": _dt.date(_yr - 28, 1, 1)})
    conn.execute(
        "MATCH (c:Character {id: $id}) "
        "SET c.gender = 'Male', c.dob = $d, c.roles = ['Commoner'], "
        "c.serves_cid = ''",
        {"id": GUEST, "d": _dt.date(_yr - 30, 1, 1)})
    conn.execute(
        "MATCH (c:Character {id: $id}) "
        "SET c.gender = 'Male', c.dob = $d, c.roles = ['Commoner'], "
        "c.serves_cid = ''",
        {"id": THIRD, "d": _dt.date(_yr - 32, 1, 1)})
    for _os in _other_servant_ids:
        conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = ''",
                     {"id": _os})
    conn.execute(
        "MATCH (c:Character {id: $id}) "
        "SET c.gender = 'Female', c.dob = $d, c.roles = ['Handmaid'], "
        "c.serves_cid = $lady",
        {"id": HANDMAID, "d": _dt.date(_yr - 24, 1, 1), "lady": LADY})
    ve._SERVES_CACHE["t"] = 0.0
    dl.reset_memos()
    oe.clear(conn, HANDMAID)

    # Stamp CHAMBER as LADY's privacy-3 family_chamber.
    _set_chamber_blob([LADY], privacy=3, room_role="family_chamber")

    # Patch safe lock & sitting hooks and deterministic LLM-free hooks.
    dl.has_lock = lambda conn_, a_, b_: (
        (min(a_, b_), max(a_, b_)) in _probe_locks
        if a_ and b_ and a_ != b_ and (min(a_, b_), max(a_, b_)) in _probe_locks
        else _real_has_lock(conn_, a_, b_))
    dl.sitting_hall = lambda rid_: (rid_ in _sitting_rooms
                                    or _real_sitting_hall(rid_))
    handshake.conceive = lambda *a, **k: None
    main.generate_single_character_memory = lambda *a, **kw: None
    main.fire_reckoning = lambda **kw: None
    verb_law._asleep = lambda conn_, cid_, now_: False
    ie._is_asleep = lambda member, hour, day_key: False

    DAY_MIN = now()
    DAY_START = (DAY_MIN // 1440) * 1440
    NIGHT_MIN = DAY_START + 23 * 60 + 30
    check("0c. clock sanity: DAY_MIN is day, NIGHT_MIN is night",
          not dl._sleep_hours(DAY_MIN) and dl._sleep_hours(NIGHT_MIN))

    # Baseline door_verdict preconditions: GUEST alone is refused by day & night.
    _base_locs = {LADY: CHAMBER, GUEST: HALL}
    v_day = dl.door_verdict(conn, {"id": GUEST}, CHAMBER, DAY_MIN,
                            locations=_base_locs, from_room=HALL)
    v_night = dl.door_verdict(conn, {"id": GUEST}, CHAMBER, NIGHT_MIN,
                              locations=_base_locs, from_room=HALL)
    check("0d. guest alone refused by day (PRIVACY) and night (NIGHT_BAR)",
          not v_day[0] and v_day[3] == dl.PRIVACY
          and not v_night[0] and v_night[3] == dl.NIGHT_BAR,
          f"day={v_day} night={v_night}")

    # =========================================================================
    # (a) Day: NPC owner of privacy-3 chamber leads a non-lover inside
    # =========================================================================
    _reset_lanes()
    _clear_chamber()
    LOC[pid] = SPARE
    LOC[LADY] = HALL
    LOC[GUEST] = HALL
    ok_open = npc_scene.open_scene(
        conn, fort, {"cid": LADY, "name": NM[LADY]},
        {"cid": GUEST, "name": NM[GUEST]}, HALL, DAY_MIN,
        opening=None, reason="probe", tone="talk", locations=LOC,
        max_turns=8, no_date=True)
    sc = npc_scene.live()
    check("(a) setup: scene opened in hall", bool(ok_open and sc))
    wres = npc_scene._begin_walk(
        conn, fort, sc, {"by": LADY, "to": CHAMBER, "name": CHAMBER_NAME},
        LOC, pid, DAY_MIN)
    check("(a) walk began", wres == "scene:walk", str(wres))
    _drive_scene_walk(sc, DAY_MIN)
    check("(a) day: both end inside chamber and scene goes on there",
          LOC.get(LADY) == CHAMBER and LOC.get(GUEST) == CHAMBER
          and npc_scene.live() is sc and sc["room"] == CHAMBER
          and not sc.get("walk"),
          f"lady={LOC.get(LADY)} guest={LOC.get(GUEST)} live={npc_scene.live() is not None} "
          f"room={sc.get('room') if sc else None} walk={sc.get('walk') if sc else None}")

    # Held walk (carried partner, host_stepping=True) with co-owner inside CHAMBER:
    _reset_lanes()
    _clear_chamber()
    _set_chamber_blob([LADY, THIRD], privacy=3, room_role="family_chamber")
    LOC[THIRD] = CHAMBER
    LOC[LADY] = HALL
    LOC[GUEST] = HALL
    ok_open = npc_scene.open_scene(
        conn, fort, {"cid": LADY, "name": NM[LADY]},
        {"cid": GUEST, "name": NM[GUEST]}, HALL, DAY_MIN,
        opening=None, reason="probe", tone="talk", locations=LOC,
        max_turns=8, no_date=True)
    sc = npc_scene.live()
    ie.begin_pose(conn, "hold_hands", [LADY, GUEST], DAY_MIN, LOC)
    wres = npc_scene._begin_walk(
        conn, fort, sc, {"by": LADY, "to": CHAMBER, "name": CHAMBER_NAME},
        LOC, pid, DAY_MIN)
    _drive_scene_walk(sc, DAY_MIN)
    check("(a2) day held walk: carried guest passes via host_stepping=True",
          wres == "scene:walk" and LOC.get(LADY) == CHAMBER
          and LOC.get(GUEST) == CHAMBER and npc_scene.live() is sc
          and sc["room"] == CHAMBER,
          f"wres={wres} lady={LOC.get(LADY)} guest={LOC.get(GUEST)}")
    _set_chamber_blob([LADY], privacy=3, room_role="family_chamber")

    # Follow lane (_advance_follows): NPC follower passes behind NPC owner
    _reset_lanes()
    _clear_chamber(keep=(LADY,))
    LOC[LADY] = CHAMBER
    LOC[GUEST] = HALL
    fres = ie._begin_follow(
        conn, fort, GUEST, NM[GUEST], {"cid": LADY, "name": NM[LADY]},
        LOC, roster, pid, [], DAY_MIN)
    ie._pulse_tick["n"] += 1
    ie._advance_follows(conn, fort, LOC, roster, pid, [], DAY_MIN)
    check("(a3) follow lane: NPC follower passes PRIVACY behind NPC owner",
          LOC.get(GUEST) == CHAMBER, f"fres={fres} guest={LOC.get(GUEST)}")

    # =========================================================================
    # (b) Night: NIGHT_BAR lifted for the guest
    # =========================================================================
    _reset_lanes()
    _clear_chamber()
    LOC[pid] = SPARE
    LOC[LADY] = HALL
    LOC[GUEST] = HALL
    ok_open = npc_scene.open_scene(
        conn, fort, {"cid": LADY, "name": NM[LADY]},
        {"cid": GUEST, "name": NM[GUEST]}, HALL, NIGHT_MIN,
        opening=None, reason="probe", tone="talk", locations=LOC,
        max_turns=8, no_date=True)
    sc = npc_scene.live()
    wres = npc_scene._begin_walk(
        conn, fort, sc, {"by": LADY, "to": CHAMBER, "name": CHAMBER_NAME},
        LOC, pid, NIGHT_MIN)
    _drive_scene_walk(sc, NIGHT_MIN)
    check("(b) night: NIGHT_BAR lifted, both end inside and scene goes on there",
          wres == "scene:walk" and LOC.get(LADY) == CHAMBER
          and LOC.get(GUEST) == CHAMBER and npc_scene.live() is sc
          and sc["room"] == CHAMBER and not sc.get("walk"),
          f"wres={wres} lady={LOC.get(LADY)} guest={LOC.get(GUEST)} "
          f"live={npc_scene.live() is not None}")

    # Follow lane at night
    _reset_lanes()
    _clear_chamber(keep=(LADY,))
    LOC[LADY] = CHAMBER
    LOC[GUEST] = HALL
    ie._begin_follow(
        conn, fort, GUEST, NM[GUEST], {"cid": LADY, "name": NM[LADY]},
        LOC, roster, pid, [], NIGHT_MIN)
    ie._pulse_tick["n"] += 1
    ie._advance_follows(conn, fort, LOC, roster, pid, [], NIGHT_MIN)
    check("(b2) follow lane at night: NPC follower passes NIGHT_BAR behind NPC owner",
          LOC.get(GUEST) == CHAMBER, f"guest={LOC.get(GUEST)}")

    # =========================================================================
    # (c) NEGATIVES
    # =========================================================================
    # (c1) BAR thrown inside by a third soul stops both
    _reset_lanes()
    _clear_chamber()
    LOC[THIRD] = CHAMBER
    LOC[LADY] = HALL
    LOC[GUEST] = HALL
    ds.set_state(conn, CHAMBER, HALL, "bolted", THIRD, CHAMBER, DAY_MIN)
    check("(c1) BAR: _owner_owns_pass refuses (standing and host_stepping)",
          not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, LADY, DAY_MIN,
                                  {LADY: CHAMBER, GUEST: HALL, THIRD: CHAMBER})
          and not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, LADY, DAY_MIN,
                                      LOC, host_stepping=True))
    ok_open = npc_scene.open_scene(
        conn, fort, {"cid": LADY, "name": NM[LADY]},
        {"cid": GUEST, "name": NM[GUEST]}, HALL, DAY_MIN,
        opening=None, reason="probe", tone="talk", locations=LOC,
        max_turns=8, no_date=True)
    sc = npc_scene.live()
    npc_scene._begin_walk(
        conn, fort, sc, {"by": LADY, "to": CHAMBER, "name": CHAMBER_NAME},
        LOC, pid, DAY_MIN)
    check("(c1) BAR: _barred_by_door returns True",
          npc_scene._barred_by_door(conn, sc, LOC, DAY_MIN))
    _drive_scene_walk(sc, DAY_MIN, max_steps=ie.GOTO_STALL_MAX + 3)
    check("(c1) BAR: stops BOTH owner and guest in hall",
          LOC.get(LADY) == HALL and LOC.get(GUEST) == HALL,
          f"lady={LOC.get(LADY)} guest={LOC.get(GUEST)}")
    ds.clear(conn, CHAMBER, HALL)

    # (c2) LOCK without a key stops the guest
    _reset_lanes()
    _clear_chamber()
    _probe_locks.add((min(HALL, CHAMBER), max(HALL, CHAMBER)))
    dl.reset_memos()
    _lk_locs = {LADY: CHAMBER, GUEST: HALL}
    v_lk = dl.door_verdict(conn, {"id": GUEST}, CHAMBER, DAY_MIN,
                           locations=_lk_locs, from_room=HALL)
    check("(c2) LOCK: door_verdict refuses guest with LOCK",
          not v_lk[0] and v_lk[3] == dl.LOCK, str(v_lk))
    check("(c2) LOCK: _owner_owns_pass refuses (standing and host_stepping)",
          not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, LADY, DAY_MIN,
                                  _lk_locs)
          and not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, LADY, DAY_MIN,
                                      {LADY: HALL, GUEST: HALL},
                                      host_stepping=True))
    # Also confirm _advance_gotos does not move GUEST through the LOCK.
    LOC[LADY] = CHAMBER
    LOC[GUEST] = HALL
    ok_open = npc_scene.open_scene(
        conn, fort, {"cid": LADY, "name": NM[LADY]},
        {"cid": GUEST, "name": NM[GUEST]}, HALL, DAY_MIN,
        opening=None, reason="probe", tone="talk", locations=LOC,
        max_turns=8, no_date=True)
    sc = npc_scene.live()
    sc["walk"] = {"leader": LADY, "follower": GUEST, "to": CHAMBER,
                  "name": CHAMBER_NAME, "from": HALL, "ticks": 0,
                  "held": False, "started_min": DAY_MIN}
    ie._begin_goto(conn, fort, GUEST, NM[GUEST], CHAMBER, CHAMBER_NAME,
                   LOC, DAY_MIN)
    ie._note(GUEST)["goto"]["purpose"] = npc_scene.WALK_PURPOSE
    for _ in range(ie.GOTO_STALL_MAX + 1):
        ie._pulse_tick["n"] += 1
        ie._advance_gotos(conn, fort, LOC, roster, pid, [], DAY_MIN)
    check("(c2) LOCK: _advance_gotos leaves guest in hall",
          LOC.get(GUEST) == HALL, f"guest={LOC.get(GUEST)}")
    _probe_locks.clear()
    dl.reset_memos()

    # (c3) SITTING stops
    _sitting_rooms.add(CHAMBER)
    _sit_locs = {LADY: CHAMBER, GUEST: HALL}
    v_sit = dl.door_verdict(conn, {"id": GUEST}, CHAMBER, DAY_MIN,
                            locations=_sit_locs, from_room=HALL)
    check("(c3) SITTING: door_verdict refuses guest with SITTING",
          not v_sit[0] and v_sit[3] == dl.SITTING, str(v_sit))
    check("(c3) SITTING: _owner_owns_pass refuses (standing and host_stepping)",
          not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, LADY, DAY_MIN,
                                  _sit_locs)
          and not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, LADY, DAY_MIN,
                                      {LADY: HALL, GUEST: HALL},
                                      host_stepping=True))
    _sitting_rooms.clear()

    # (c4) Host who does NOT own the room gives no pass
    _nonowner_locs = {LADY: CHAMBER, THIRD: CHAMBER, GUEST: HALL}
    check("(c4) non-owner host gives no pass (day, night, host_stepping)",
          not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, THIRD, DAY_MIN,
                                  _nonowner_locs)
          and not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, THIRD,
                                      NIGHT_MIN, _nonowner_locs)
          and not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, THIRD,
                                      DAY_MIN, {LADY: CHAMBER, THIRD: HALL,
                                                GUEST: HALL},
                                      host_stepping=True))

    # (c5) Host not inside and not stepping gives no pass (co-owner inside so
    # door_verdict genuinely refuses PRIVACY/NIGHT_BAR while LADY is outside)
    _set_chamber_blob([LADY, THIRD], privacy=3, room_role="family_chamber")
    _out_locs = {THIRD: CHAMBER, LADY: HALL, GUEST: HALL}
    v_out = dl.door_verdict(conn, {"id": GUEST}, CHAMBER, DAY_MIN,
                            locations=_out_locs, from_room=HALL)
    check("(c5) host outside & not stepping gives no pass (day & night)",
          v_out[3] == dl.PRIVACY
          and not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, LADY, DAY_MIN,
                                      _out_locs, host_stepping=False)
          and not ie._owner_owns_pass(conn, GUEST, HALL, CHAMBER, LADY,
                                      NIGHT_MIN, _out_locs,
                                      host_stepping=False))
    # ...and _barred_by_door returns False when the owner's pass lifts the door
    _sc_fake = {"walk": {"leader": LADY, "follower": GUEST, "to": CHAMBER,
                         "name": CHAMBER_NAME, "from": HALL, "held": False}}
    check("(c5) _barred_by_door returns False when owner's pass lifts PRIVACY",
          not npc_scene._barred_by_door(conn, _sc_fake, _out_locs, DAY_MIN))
    _set_chamber_blob([LADY], privacy=3, room_role="family_chamber")

    # =========================================================================
    # (d) Equivalence grid: new _lord_owns_pass and _escorted_passage vs old
    # =========================================================================
    _grid_kinds = (None, dl.PRIVACY, dl.NIGHT_BAR, dl.BAR, dl.LOCK, dl.SITTING)
    _mismatches_lord = []
    _mismatches_esc = []
    _true_lord = 0
    _true_esc = 0
    try:
        for _kind in _grid_kinds:
            _allowed = (_kind is None)
            dl.door_verdict = (
                lambda c_, p_, r_, m_, locations=None, from_room=None,
                _a=_allowed, _k=_kind: (_a, None, not _a, _k)
            )
            for _is_owner in (True, False):
                _owners = [pid] if _is_owner else [LADY]
                dl._room_row = (
                    lambda c_, r_, _o=_owners: {
                        "blob": {"owner_cids": _o}, "name": "Test", "type": "Room"
                    }
                )
                for _lord_in in (True, False):
                    _glocs = {pid: (CHAMBER if _lord_in else HALL), GUEST: HALL}
                    for _t_is_lord in (True, False):
                        _tc = pid if _t_is_lord else LADY
                        _old = _old_lord_owns_pass(
                            conn, GUEST, HALL, CHAMBER, _tc, pid, DAY_MIN, _glocs)
                        _new = ie._lord_owns_pass(
                            conn, GUEST, HALL, CHAMBER, _tc, pid, DAY_MIN, _glocs)
                        if _old != _new:
                            _mismatches_lord.append(
                                (_kind, _is_owner, _lord_in, _t_is_lord, _old, _new))
                        if _new:
                            _true_lord += 1
                    for _princ in (pid, None):
                        _old_e = _old_escorted_passage(
                            conn, GUEST, CHAMBER, DAY_MIN, _glocs, _princ)
                        _new_e = ie._escorted_passage(
                            conn, GUEST, CHAMBER, DAY_MIN, _glocs, _princ)
                        if _old_e != _new_e:
                            _mismatches_esc.append(
                                (_kind, _is_owner, _lord_in, _princ, _old_e, _new_e))
                        if _new_e:
                            _true_esc += 1
    finally:
        dl.door_verdict = _real_door_verdict
        dl._room_row = _real_room_row

    check("(d) _lord_owns_pass matches old oracle on all 48 grid points",
          not _mismatches_lord and _true_lord == 2,
          f"mismatches={_mismatches_lord} trues={_true_lord}")
    check("(d) _escorted_passage matches old oracle on all 48 grid points",
          not _mismatches_esc and _true_esc == 2,
          f"mismatches={_mismatches_esc} trues={_true_esc}")

    # =========================================================================
    # (e) NPC lady in intimate hold -> handmaid held out; merely talking -> in
    # =========================================================================
    _reset_lanes()
    _clear_chamber()
    ph.set_clock(conn, 13 * 60)
    t_e = now()
    day_key = de.date_of_abs(t_e).isoformat()
    LOC[pid] = SPARE
    LOC[LADY] = CHAMBER
    LOC[GUEST] = CHAMBER
    LOC[HANDMAID] = HALL
    check("(e) setup: serves_pairs binds handmaid to lady",
          ve.serves_pairs(conn).get(HANDMAID) == LADY,
          str(ve.serves_pairs(conn).get(HANDMAID)))

    # NEGATIVE: lady merely talking in her chamber does NOT hold handmaid out.
    npc_scene.open_scene(
        conn, fort, {"cid": LADY, "name": NM[LADY]},
        {"cid": GUEST, "name": NM[GUEST]}, CHAMBER, t_e,
        opening=None, reason="probe", tone="talk", locations=LOC,
        max_turns=8, no_date=True)
    v_hm_talk = dl.door_verdict(conn, {"id": HANDMAID}, CHAMBER, t_e,
                                locations=LOC, from_room=HALL)
    check("(e) NEGATIVE: lady merely talking -> attendant_held_out is None & door opens",
          dl.attendant_held_out(conn, CHAMBER, t_e, LOC) is None
          and bool(v_hm_talk[0]),
          f"held={dl.attendant_held_out(conn, CHAMBER, t_e, LOC)} v={v_hm_talk}")

    # POSITIVE: lady in an intimate hold in her chamber.
    ie.begin_pose(conn, "embrace", [LADY, GUEST], t_e, LOC)
    ie.set_pose_nature(LADY, "intimate")
    v_hm_int = dl.door_verdict(conn, {"id": HANDMAID}, CHAMBER, t_e,
                               locations=LOC, from_room=HALL)
    check("(e) intimate hold: attendant_held_out == 'private' & handmaid refused",
          dl.attendant_held_out(conn, CHAMBER, t_e, LOC) == "private"
          and not v_hm_int[0],
          f"held={dl.attendant_held_out(conn, CHAMBER, t_e, LOC)} v={v_hm_int}")
    with contextlib.redirect_stdout(io.StringIO()):
        tick_engine._castle_pass(fort, 13, day_key, LOC, set(), [],
                                 random.Random(7), walk=False)
    check("(e) next castle pass leaves the handmaid outside",
          LOC.get(HANDMAID) != CHAMBER, f"handmaid={LOC.get(HANDMAID)}")

    # =========================================================================
    # (e2) R-W4 #5: proposition coupled & closed "said their fill" -> hour abed
    # =========================================================================
    _reset_lanes()
    _clear_chamber()
    ph.set_clock(conn, 13 * 60)
    t0 = now()
    day_key = de.date_of_abs(t0).isoformat()
    LOC[pid] = SPARE
    LOC[LADY] = CHAMBER
    LOC[GUEST] = CHAMBER
    LOC[HANDMAID] = HALL

    sess = ps.NpcParley([LADY, GUEST])
    sc = {
        "tone": "proposition",
        "a": {"cid": LADY, "name": NM[LADY]},
        "b": {"cid": GUEST, "name": NM[GUEST]},
        "joiners": [], "sess": sess, "fort": fort, "room": CHAMBER,
        "turns": {}, "max_turns": 8, "opened_min": t0, "last_now_min": t0,
        "real_lines": 0, "walks": 0, "consent_settled": True,
        "lines": [], "line_low": [], "line_stage": [],
        "line_heard": [], "line_ears": [], "key": f"{LADY}|{GUEST}",
    }
    npc_scene._scene = sc
    ie.begin_pose(conn, "embrace", [LADY, GUEST], t0, LOC)
    ie.set_pose_nature(LADY, "coupling")
    sess.bed_rolled_with.add(GUEST)
    with contextlib.redirect_stdout(io.StringIO()):
        npc_scene.close("said their fill")

    _vh = (ie._notes.get(LADY) or {}).get("venue_hold") or {}
    check("(e2) R-W4 #5 precondition: no _held_poses entry, _abed_hour mark set",
          LADY not in ie._held_poses and _vh.get("room") == CHAMBER
          and bool(_vh.get("private"))
          and int((ie._notes.get(LADY) or {}).get("next_after") or 0) == t0 + 60,
          f"held={LADY in ie._held_poses} vh={_vh} "
          f"na={(ie._notes.get(LADY) or {}).get('next_after')} t0={t0}")
    check("(e2) attendant_held_out == 'private' at t0 and t0+59",
          dl.attendant_held_out(conn, CHAMBER, t0, LOC) == "private"
          and dl.attendant_held_out(conn, CHAMBER, t0 + 59, LOC) == "private",
          f"t0={dl.attendant_held_out(conn, CHAMBER, t0, LOC)} "
          f"t0+59={dl.attendant_held_out(conn, CHAMBER, t0 + 59, LOC)}")
    v_hm_abed = dl.door_verdict(conn, {"id": HANDMAID}, CHAMBER, t0 + 30,
                                locations=LOC, from_room=HALL)
    check("(e2) handmaid's door_verdict refuses during the hour abed",
          not v_hm_abed[0], str(v_hm_abed))
    with contextlib.redirect_stdout(io.StringIO()):
        tick_engine._castle_pass(fort, 13, day_key, LOC, set(), [],
                                 random.Random(7), walk=False)
    check("(e2) castle pass during the hour abed leaves handmaid outside",
          LOC.get(HANDMAID) != CHAMBER, f"handmaid={LOC.get(HANDMAID)}")

    # Advance to t0 + 61 (14:01 — still daytime duty hour).
    check("(e2) at t0+61 attendant_held_out is None",
          dl.attendant_held_out(conn, CHAMBER, t0 + 61, LOC) is None,
          str(dl.attendant_held_out(conn, CHAMBER, t0 + 61, LOC)))
    ph.set_clock(conn, 14 * 60 + 1)
    LOC[LADY] = CHAMBER
    LOC[HANDMAID] = HALL
    with contextlib.redirect_stdout(io.StringIO()):
        tick_engine._castle_pass(fort, 14, day_key, LOC, set(), [],
                                 random.Random(7), walk=False)
    check("(e2) at t0+61 handmaid's next castle pass lets her into the chamber",
          LOC.get(HANDMAID) == CHAMBER, f"handmaid={LOC.get(HANDMAID)}")

    # =========================================================================
    # (f) B2 (N6): _advance_follows never admits a follower into a room its
    # owner holds private (attendant_held_out == 'private'), neither during a
    # private hour abed nor during an intimate hold.
    # =========================================================================
    _reset_lanes()
    _clear_chamber()
    LOC[pid] = SPARE
    LOC[LADY] = CHAMBER
    LOC[THIRD] = HALL
    _t_f = DAY_START + 13 * 60
    ie._note(LADY)["venue_hold"] = {"room": CHAMBER, "private": True}
    ie._note(LADY)["next_after"] = _t_f + 60
    ie._note(THIRD)["follow"] = {
        "t_cid": LADY, "t_name": NM[LADY], "is_player": False,
        "stalls": 0, "reason": "follow",
    }
    ie._pulse_tick["n"] += 1
    ie._advance_follows(conn, fort, LOC, roster, pid, [], _t_f + 10)
    check("(f) B2: follower barred from owner's private hour abed",
          LOC.get(THIRD) == HALL, f"third={LOC.get(THIRD)}")

    ie._note(LADY).pop("venue_hold", None)
    ie._note(LADY)["next_after"] = 0
    ie.begin_pose(conn, "embrace", [LADY, GUEST], _t_f + 10, LOC)
    LOC[GUEST] = CHAMBER
    ie.set_pose_nature(LADY, "intimate")
    ie._note(THIRD)["follow"]["stalls"] = 0
    ie._pulse_tick["n"] += 1
    ie._advance_follows(conn, fort, LOC, roster, pid, [], _t_f + 12)
    check("(f) B2: follower barred from owner's intimate hold",
          LOC.get(THIRD) == HALL, f"third={LOC.get(THIRD)}")

    # CONTROL: once private hold ends, follower passes via _owner_owns_pass.
    ie._held_poses.clear()
    ie._note(THIRD)["follow"]["stalls"] = 0
    ie._pulse_tick["n"] += 1
    ie._advance_follows(conn, fort, LOC, roster, pid, [], _t_f + 14)
    check("(f) B2 CONTROL: follower enters once owner's hour is no longer private",
          LOC.get(THIRD) == CHAMBER, f"third={LOC.get(THIRD)}")

    # =========================================================================
    # (g) B3 (N9): _advance_gotos computes carried BEFORE the detour check and
    # passes host_stepping=(_walk_host in carried), so a guest carrying an owner
    # through the owner's privacy-3 chamber to an inner room does not detour.
    # =========================================================================
    _reset_lanes()
    _clear_chamber()
    # Co-owner THIRD inside CHAMBER makes CHAMBER refuse GUEST by PRIVACY unless
    # carried owner LADY grants _owner_owns_pass(..., host_stepping=True).
    _set_chamber_blob([LADY, THIRD], privacy=3, room_role="family_chamber")
    LOC[pid] = SPARE
    LOC[THIRD] = CHAMBER
    LOC[GUEST] = HALL
    LOC[LADY] = HALL
    DETOUR = next((r for r in room_ids if r not in (CHAMBER, HALL)
                   and ie._door_allows(conn, GUEST, r, DAY_MIN, LOC)), SPARE)
    if not ie._door_allows(conn, GUEST, DETOUR, DAY_MIN, LOC):
        dl._grant(GUEST, DETOUR, DAY_MIN)
    check("(g) B3 setup: CHAMBER refuses GUEST alone, DETOUR is open",
          not ie._door_allows(conn, GUEST, CHAMBER, DAY_MIN, LOC)
          and ie._door_allows(conn, GUEST, DETOUR, DAY_MIN, LOC),
          f"chamber={ie._door_allows(conn, GUEST, CHAMBER, DAY_MIN, LOC)} "
          f"detour={ie._door_allows(conn, GUEST, DETOUR, DAY_MIN, LOC)}")
    ie.begin_pose(conn, "hold_hands", [GUEST, LADY], DAY_MIN, LOC)
    _sc_g = {
        "fort": fort, "room": HALL,
        "a": {"cid": GUEST, "name": NM[GUEST]},
        "b": {"cid": LADY, "name": NM[LADY]},
        "members": [{"cid": GUEST, "name": NM[GUEST]},
                    {"cid": LADY, "name": NM[LADY]}],
        "walk": {"dest": DETOUR, "leader": GUEST, "follower": LADY},
    }
    npc_scene._scene = _sc_g
    ie._note(GUEST)["goto"] = {
        "dest": DETOUR, "dest_name": "inner room",
        "purpose": npc_scene.WALK_PURPOSE, "stalls": 0,
        "started_min": DAY_MIN,
        "started_tick": ie._pulse_tick["n"],
        "last_step_min": DAY_MIN - 1,
        "last_step_tick": ie._pulse_tick["n"] - 1,
    }
    _real_fs = ie._first_step
    # Route HALL -> DETOUR through CHAMBER directly, with DETOUR as detour if avoided.
    ie._first_step = lambda _c, frm, dst, avoid=None: (
        DETOUR if (frm == HALL and dst == DETOUR and avoid and CHAMBER in avoid)
        else CHAMBER if (frm == HALL and dst == DETOUR)
        else _real_fs(_c, frm, dst, avoid=avoid))
    try:
        ie._pulse_tick["n"] += 1
        ie._advance_gotos(conn, fort, LOC, roster, pid, [], DAY_MIN)
    finally:
        ie._first_step = _real_fs
        npc_scene._scene = None
        _set_chamber_blob([LADY], privacy=3, room_role="family_chamber")
    _g_after = (ie._notes.get(GUEST) or {}).get("goto") or {}
    check("(g) B3: guest carrying owner steps through owner's chamber without detour",
          LOC.get(GUEST) == CHAMBER and LOC.get(LADY) == CHAMBER
          and CHAMBER not in (_g_after.get("avoid_rooms") or ()),
          f"guest={LOC.get(GUEST)} lady={LOC.get(LADY)} avoid={_g_after.get('avoid_rooms')}")

    # =========================================================================
    # (h) B3 (N9): _follow_leg open-ground _set_room passes player_id and
    # now_min so arrival sight does not re-read de.now_abs.
    # =========================================================================
    _reset_lanes()
    _clear_chamber()
    LOC[pid] = SPARE
    LOC[GUEST] = HALL
    LOC[LADY] = CHAMBER
    LOC[THIRD] = CHAMBER
    ie.begin_pose(conn, "embrace", [LADY, THIRD], DAY_MIN, LOC)
    from db import pda_reaction as _pda_h
    _real_fs_h = ie._first_step
    _real_stage_s = ie.stage_structure
    _real_thr_step = ie.threshold_step
    _real_da_h = ie._door_allows
    _real_now_abs = de.now_abs
    _real_on_arr_h = _pda_h.on_arrival
    _now_reads = []
    _arr_h = []
    # Force _follow_leg past same-structure _first_step into the `if not stage:` open-ground branch.
    ie._first_step = lambda *a, **k: None
    ie.stage_structure = lambda *a, **k: None
    ie.threshold_step = lambda *a, **k: CHAMBER
    ie._door_allows = lambda *a, **k: True
    de.now_abs = lambda *a, **k: (_now_reads.append(1), DAY_MIN)[1]
    _pda_h.on_arrival = lambda *a, **k: _arr_h.append(k)
    try:
        _moved_h = ie._follow_leg(conn, GUEST, NM[GUEST], HALL, SPARE, LOC,
                                  DAY_MIN, pid)
    finally:
        ie._first_step = _real_fs_h
        ie.stage_structure = _real_stage_s
        ie.threshold_step = _real_thr_step
        ie._door_allows = _real_da_h
        de.now_abs = _real_now_abs
        _pda_h.on_arrival = _real_on_arr_h
    check("(h) B3: _follow_leg open-ground _set_room passes now_min and player_id (0 clock reads)",
          _moved_h and LOC.get(GUEST) == CHAMBER and len(_arr_h) == 1
          and _arr_h[0].get("player_id") == pid and len(_now_reads) == 0,
          f"moved={_moved_h} loc={LOC.get(GUEST)} arr={_arr_h} now_reads={len(_now_reads)}")

finally:
    dl.has_lock = _real_has_lock
    dl.sitting_hall = _real_sitting_hall
    dl.door_verdict = _real_door_verdict
    dl._room_row = _real_room_row
    handshake.conceive = _real_conceive
    main.generate_single_character_memory = _real_mem
    main.fire_reckoning = _real_reck
    verb_law._asleep = _real_vl_asleep
    ie._is_asleep = _real_ie_asleep
    _probe_locks.clear()
    _sitting_rooms.clear()
    _reset_lanes()
    if CHAMBER and CHAMBER_ORIG_BLOB is not None:
        conn.execute("MATCH (r:LocationNode {id: $id}) SET r.blob = $b",
                     {"id": CHAMBER, "b": CHAMBER_ORIG_BLOB})
    for _cid, (_g, _dob, _roles, _srv) in _saved_chars.items():
        conn.execute(
            "MATCH (c:Character {id: $id}) "
            "SET c.gender = $g, c.dob = $d, c.roles = $r, c.serves_cid = $s",
            {"id": _cid, "g": _g or "", "d": _dob,
             "r": _roles or [], "s": _srv or ""})
    for _os in _other_servant_ids:
        conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = $lady",
                     {"id": _os, "lady": LADY})
    ve._SERVES_CACHE["t"] = 0.0
    dl.reset_memos()

print(f"\nowner_pass_probe: {len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
