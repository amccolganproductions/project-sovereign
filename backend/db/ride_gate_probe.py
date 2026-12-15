"""Offline probe: the ride-and-talk through the gate, and his horse in the town
(towns-missing B5).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe ride_gate_probe

Before B5 a saddle talk that reached the destination came back from
travel_api.ride_talk_advance as `interrupted`, and the road tier shouted "A
shout from the outriders" and threw the lord onto the world map. Now arriving
is not an interruption: the turn says `arrived` and hands the client where he
is (`arrival`: name + nav, the JourneyBar's own arrival nav), and the town's
payload says whether HIS horse came with him.

  RG1  a ride-talk turn short of the gate: not arrived, no arrival, not
       interrupted, the column still riding (the journey stands, the lord in
       the column room)
  RG2  the turn that reaches the gate: arrived, NOT interrupted, arrival names
       the town and its nav enters the town's settlement tier (ride_in false)
  RG3  ...and leaves the lord IN the town (on its grounds), not 'on the road'
       (not the column room, not the place he set out from), the journey gone
  RG3b the column "off" the road scene sends after that arrival is a quiet
       ok that moves nobody; "on" with no journey is still a 404
  RG4  the town's payload (world_api.world_settlement): arrival.mounted is
       true after that ride
  RG5  the same town after a WALK there (mode foot, the tick's arrival door):
       arrival.mounted is false
  RG6  his seat town with no trip ended there: mounted (his horses are kept
       there); another town no trip ended at: not mounted

Passes on any world: the lord, his home fort, and the first Settlement by id
of his county (else of the world) other than his seat town where one exists.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
import travel_api  # noqa: E402
import world_api  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import lieges  # noqa: E402
from db import reeves  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def q_rows(query, params=None):
    res = main.conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def journey(pid, frm, to, trip, mode, done, total=60):
    # auto: the steward settles any rolled road event himself, so the only
    # thing that can end these turns is the gate (the probe is about the gate).
    return {"v": 2, "trip_id": trip, "char_id": pid, "char_name": "The Lord",
            "from": frm, "to": to, "is_player": True, "state": "riding",
            "mode": mode, "auto": True, "leg_index": 0,
            "provisions": 5,
            "itinerary": [{"leg": 0, "day": 1, "road": "kings", "m0": 0, "m1": total, "f0": 0.0, "f1": 1.0,
                           "stop": {"type": "arrive"}}],
            "minutes_total": total, "minutes_done": done,
            "party": {"leader": pid, "companions": [], "knights": [], "guards": []}}


def mounted(town):
    pay = world_api.world_settlement(town)
    return (pay.get("arrival") or {}).get("mounted"), pay.get("arrival")


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


def run():
    conn = main.conn
    main.ai_client = None
    pid = lieges.player_id(conn)
    check("substrate: a living player", bool(pid))
    home_fort = move_engine._home_fort(pid) if pid else None
    check("substrate: the lord's home fort", bool(home_fort), str(home_fort))
    if not pid or not home_fort:
        return finish()
    tick_engine._save_journeys([])
    seat = reeves.seat_settlement(conn, pid)

    county = q_rows("MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                    "RETURN c.id ORDER BY c.id LIMIT 1", {"f": home_fort})
    towns = [r[0] for r in q_rows(
        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id", {"c": county[0][0]})] if county else []
    towns += [r[0] for r in q_rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                                   "RETURN s.id ORDER BY s.id") if r[0] not in towns]
    town = next((t for t in towns if t != seat), None) or (towns[0] if towns else None)
    other = next((t for t in towns if t not in (town, seat)), None)
    check("substrate: a Settlement to ride to", bool(town))
    if not town:
        return finish()
    from db.generate_on_demand import ensure_layout_geometry
    for t in {town, other, seat} - {None}:
        ensure_layout_geometry(conn, t)
    name = q_rows("MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": town})[0][0]
    print(f"[probe] lord {pid}; home fort {home_fort}; town {town} ({name}); "
          f"seat {seat}; other {other}")

    # ---------------- the ride-and-talk to the gate ----------------
    move_engine.place_player(home_fort)
    j = journey(pid, home_fort, town, "rg_ride", "horse", done=35)
    tick_engine._save_journeys([j])
    tick_engine.register_journey(j)
    main.character_locations[pid] = travel_api.COLUMN_ROOM_ID
    if travel_api._set_room:
        travel_api._set_room(pid, travel_api.COLUMN_ROOM_ID)

    first = travel_api.ride_talk_advance(0)
    print(f"[probe] first turn: {first}")
    check("RG1 a turn short of the gate is a riding turn (not arrived, no arrival)",
          bool(first) and first.get("arrived") is False and first.get("arrival") is None,
          str(first))
    check("RG1 ...not interrupted, the column still on the road",
          bool(first) and first.get("interrupted") is False
          and main.character_locations.get(pid) == travel_api.COLUMN_ROOM_ID
          and any(x.get("char_id") == pid for x in tick_engine._load_journeys()),
          f"{first} at={main.character_locations.get(pid)}")

    ride = first
    for _ in range(40):
        if not ride or ride.get("arrived") or ride.get("interrupted"):
            break
        ride = travel_api.ride_talk_advance(0)
    print(f"[probe] the gate turn: {ride}")
    arr = (ride or {}).get("arrival") or {}
    nav = arr.get("nav") or {}
    check("RG2 the turn that reaches the gate says arrived, and is NOT an interruption",
          bool(ride) and ride.get("arrived") is True and ride.get("interrupted") is False
          and ride.get("state") == "done", str(ride))
    check("RG2 arrival names the town and its nav enters the town",
          arr.get("name") == name and nav.get("settlement") == town
          and not nav.get("interior") and arr.get("ride_in") is False, str(arr))
    here = main.character_locations.get(pid)
    check("RG3 the lord stands in the town, not on the road",
          move_engine.on_grounds(here, town) and here != travel_api.COLUMN_ROOM_ID
          and here != home_fort, f"at={here}")
    check("RG3 the journey is over",
          not any(x.get("char_id") == pid for x in tick_engine._load_journeys()))

    # RG3b (2026-11-15, bug 20261109-201328): the road scene's dispose sends
    # the column "off" after a talked arrival. With no journey left that is a
    # quiet success that moves nobody; "on" with no journey is still a 404.
    from fastapi import HTTPException

    def _col(on):
        try:
            return 200, travel_api.travel_column(travel_api.ColumnBody(on=on))
        except HTTPException as e:
            return e.status_code, e.detail
    code, off = _col(False)
    check("RG3b column 'off' after the arrival answers ok and leaves him in the town",
          code == 200 and off.get("ok") is True and off.get("on") is False
          and main.character_locations.get(pid) == here, f"{code} {off}")
    code, on_ = _col(True)
    check("RG3b column 'on' with no journey is still a 404 not_travelling",
          code == 404 and (on_ or {}).get("reason") == "not_travelling", f"{code} {on_}")

    m, a = mounted(town)
    check("RG4 after the ride his horse is in the town (arrival.mounted true)",
          m is True, str(a))

    # ---------------- the same town on foot ----------------
    move_engine.place_player(home_fort)
    jw = journey(pid, home_fort, town, "rg_walk", "foot", done=60)
    journey_runtime.arrive_party(conn, jw, main.character_locations.__setitem__, [])
    tick_engine._player_arrival(jw, events=[])
    m, a = mounted(town)
    check("RG5 after a walk there his horse is NOT in the town (mounted false)",
          m is False, str(a))

    # ---------------- no trip ended there ----------------
    if seat and seat != town:
        m, a = mounted(seat)
        check("RG6 his seat town, no trip ended there: his horse is kept there",
              m is True, str(a))
    else:
        print("[probe] RG6 seat leg skipped: no seat town apart from the ridden one")
    if other:
        m, a = mounted(other)
        check("RG6 another town no trip ended at: no horse", m is False, str(a))

    # ---------------- the road he is ON (towns-missing F4) ----------------
    # GameState.last_trip is written only after an arrival: during a ride it is empty or the
    # PREVIOUS trip's. The in-flight journey speaks first, for the town it is bound for.
    from db import town_arrival
    tgt = other or (seat if seat and seat != town else None)
    if tgt:
        want_horse = (tgt == other)
        move_engine.place_player(home_fort)
        jr = journey(pid, home_fort, tgt, "rg_inflight", "horse" if want_horse else "foot", done=10)
        tick_engine._save_journeys([jr])      # his last_trip is still the foot trip to `town` (RG5)
        check("RG7 mid-ride, the town he rides to counts his horse by THIS journey's mode",
              town_arrival.mounted_here(conn, tgt, seat) is want_horse,
              f"mounted_here={town_arrival.mounted_here(conn, tgt, seat)} want={want_horse}")
        want_ap = town_arrival.approach_from_nodes(conn, home_fort, tgt)
        got_ap = town_arrival.last_trip_approach(conn, tgt)
        check("RG7 mid-ride, the approach is the road he is on (from his fort), not north",
              got_ap is not None and got_ap == want_ap, f"got={got_ap} want={want_ap}")
        check("RG7 a journey bound elsewhere does not speak for another town (last_trip does)",
              town_arrival.mounted_here(conn, town, seat) is False,
              str(town_arrival.mounted_here(conn, town, seat)))
        tick_engine._save_journeys([])

    # ---------------- the column never steps under a build (F4) ----------------
    move_engine.place_player(home_fort)
    jl = journey(pid, home_fort, town, "rg_lock", "horse", done=5)
    tick_engine._save_journeys([jl])
    tick_engine.register_journey(jl)
    main.character_locations[pid] = travel_api.COLUMN_ROOM_ID
    if travel_api._set_room:
        travel_api._set_room(pid, travel_api.COLUMN_ROOM_ID)

    class _HeldLock:                       # a city charter holding the world past the wait
        timeouts = []

        def acquire(self, timeout=None):
            _HeldLock.timeouts.append(timeout)
            return False

        def release(self):
            raise AssertionError("released a lock never held")
    real_lock = world_api._generation_lock
    world_api._generation_lock = _HeldLock()
    try:
        ans = travel_api.ride_talk_advance(0)
    finally:
        world_api._generation_lock = real_lock
    done_after = next((x.get("minutes_done") for x in tick_engine._load_journeys()
                       if x.get("char_id") == pid), None)
    check("RG8 the lock never ours: no step (not-riding answer, the journey's minutes unmoved)",
          ans is None and done_after == 5, f"ans={ans} minutes_done={done_after}")
    check("RG8 ...and it waited at least 90 s for the build", bool(_HeldLock.timeouts)
          and _HeldLock.timeouts[0] >= 90, str(_HeldLock.timeouts))
    tick_engine._save_journeys([])
    return finish()


if __name__ == "__main__":
    run()
