"""Sleep-until-morning bed resolution & movement probe (bug 162849)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import post_engine, sleep_bed  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" ({detail})" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def set_loc(pid, lid):
    main.conn.execute("MATCH (c:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": pid})
    main.conn.execute("MATCH (c:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"p": pid, "l": lid})
    main.character_locations[pid] = lid


def run():
    player, _ = main.fetch_characters(main.conn)
    pid = player["id"]
    bed_rid = post_engine._bed_of(main.conn, pid)
    check("fixture: player has SLEEPS_AT bedchamber", bool(bed_rid))
    if not bed_rid:
        return 1

    # Find another room in the player's own keep (e.g. Great Hall)
    anc = sleep_bed._ancestry(main.conn, bed_rid)
    fort_id = next((x[0] for x in anc if x[2] == "Fortification"), None)
    other_room = rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' AND r.id <> $b RETURN r.id ORDER BY r.id LIMIT 1",
        {"f": fort_id, "b": bed_rid},
    ) if fort_id else []
    start_room = other_room[0][0] if other_room else bed_rid
    set_loc(pid, start_room)

    # 1. In home keep -> status ok, resolves to SLEEPS_AT bedchamber
    st = sleep_bed.sleep_bed_status(main.conn, pid)
    check("home keep: sleep_bed_status returns ok=True", st["ok"] is True, str(st))
    check("home keep: resolves to SLEEPS_AT bedchamber", st["room_id"] == bed_rid, str(st))
    check("home keep: provides seasonal morning wake label", bool(st["wake_label"]) and 0 <= st["wake_minute"] < 1440, str(st))

    # 2. resolve_and_move_to_bed places player in bedchamber and returns HudNav
    mv = sleep_bed.resolve_and_move_to_bed(main.conn, pid)
    loc_now = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
    check("move to bed: ok=True", mv["ok"] is True, str(mv))
    check("move to bed: LOCATED_IN updated to bedchamber", bool(loc_now) and loc_now[0][0] == bed_rid, str(loc_now))
    check("move to bed: character_locations mirrored", main.character_locations.get(pid) == bed_rid)
    check("move to bed: nav carries interior + room", bool(mv.get("nav") and mv["nav"].get("room") == bed_rid and mv["nav"].get("interior")), str(mv.get("nav")))

    # 3. Away from home keep (foreign fort / county with no bed) -> clean refusal
    foreign = rows(
        "MATCH (l:LocationNode) WHERE l.type = 'Fortification' AND l.id <> $f "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"f": fort_id or ""},
    )
    if foreign:
        set_loc(pid, foreign[0][0])
        st_away = sleep_bed.sleep_bed_status(main.conn, pid)
        check("away at foreign keep: refuses cleanly", st_away["ok"] is False and bool(st_away["reason"]), str(st_away))

    # 4. On the road (active journey) -> refuses cleanly
    set_loc(pid, start_room)
    prev_j = rows("MATCH (g:GameState) RETURN coalesce(g.journeys, '')")
    old_j = prev_j[0][0] if prev_j else ""
    main.conn.execute(
        "MATCH (g:GameState) SET g.journeys = $j",
        {"j": json.dumps([{"char_id": pid, "status": "traveling", "from_id": start_room, "to_id": foreign[0][0] if foreign else start_room}])},
    )
    try:
        st_road = sleep_bed.sleep_bed_status(main.conn, pid)
        check("on road journey: refuses cleanly", st_road["ok"] is False and "road" in (st_road["reason"] or "").lower(), str(st_road))
    finally:
        main.conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": old_j})

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(run())
