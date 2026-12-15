"""Headless HTTP far-town raise scenario — tests raising an unbuilt Town on journey departure.

WHAT THIS PROVES (the journey is the loading screen):
A town outside the player's seat county has no buildings until it is raised.
The client's journey bar (`game/src/ui/JourneyBar.ts`) calls
`POST /api/world/raise/{destination}` BEFORE the ride's first tick, then ticks
to arrival. This scenario plays that sequence over HTTP against a copied world
and checks the town the player arrives in (FT1..FT8).

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\far_town_scenario.py [backend_dir] [world_copy_dir] [port]

From a worktree (which has no worlds of its own) name the source world in the
environment variable SOVEREIGN_PROBE_SRC_DB (the path of a world.kuzu in the
main checkout's backend/worlds); it is copied, never opened.

No model is needed (no_llm=True). About two minutes. GREEN 8/8 on 2026-11-10
(frostholdshire-da6a2f, East Beckval Town). It proves the MECHANICS only: the
town is raised, named and peopled and the pulse answers. Whether the town looks
and feels alive is the owner's to judge.
"""
import json
import os
import shutil
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Set, Tuple

# Insert backend root into sys.path
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import follow_probe as fp
from db import probe_harness as ph
from db import scenario_harness as sh

PASSED: List[str] = []
FAILED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def _ancestor_of_type(
    nid: Optional[str],
    want_type: str,
    parent_of: Dict[str, str],
    node_type: Dict[str, str],
) -> Optional[str]:
    """Walk CONTAINS parent links in Python (Kuzu law #2/#3) to find an enclosing node of want_type."""
    cur = nid
    seen: Set[str] = set()
    while cur and cur not in seen:
        seen.add(cur)
        if node_type.get(cur) == want_type:
            return cur
        cur = parent_of.get(cur)
    return None


def _parse_time_minutes(time_str: Any) -> Optional[int]:
    """Parse a clock string like '09:30 AM' from /api/tick into minute of day (0..1439)."""
    if not isinstance(time_str, str) or ":" not in time_str:
        return None
    parts = time_str.strip().split()
    if len(parts) != 2:
        return None
    hhmm, ampm = parts[0], parts[1].upper()
    try:
        h_str, m_str = hhmm.split(":", 1)
        h = int(h_str) % 12
        m = int(m_str)
        if ampm == "PM":
            h += 12
        return h * 60 + m
    except Exception:
        return None


def main() -> None:
    # 1. Resolve paths and destination copy directory
    if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]):
        backend_dir = os.path.abspath(sys.argv[1])
    else:
        backend_dir = _BACKEND

    src_db = ph.resolve_src_db(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)

    own_work_dir = False
    if len(sys.argv) > 2 and sys.argv[2]:
        work_dir = os.path.abspath(sys.argv[2])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = tempfile.mkdtemp(
            prefix="far_town_scenario_",
            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR"),
        )
        own_work_dir = True
    else:
        work_dir = tempfile.mkdtemp(prefix="far_town_scenario_")
        own_work_dir = True

    port: Optional[int] = None
    if len(sys.argv) > 3:
        try:
            port = int(sys.argv[3])
        except ValueError:
            port = None
    if port is None:
        port = sh.free_port(exclude=(8000, 5173))
    assert port not in (8000, 5173), "Ports 8000 and 5173 are reserved for the live game."

    try:
        # Guarantee clean world copy
        sh.copy_world(src_db, work_dir)

        # 2. Phase 0: Inspect world fixtures directly with Kuzu before boot
        db, conn = fp.open_world(os.path.join(work_dir, "world.kuzu"))
        try:
            pid, fort = fp.world_ids(conn)

            # Build LocationNode type and CONTAINS parent map in Python
            # (Kuzu law: no correlated EXISTS{}, no *0.., no LIMIT 1 without ORDER BY)
            node_type: Dict[str, str] = {}
            for nid, ntype in fp.rows(
                conn,
                "MATCH (n:LocationNode) RETURN n.id, n.type ORDER BY n.id",
            ):
                node_type[str(nid)] = str(ntype or "")

            parent_of: Dict[str, str] = {}
            for p_id, c_id in fp.rows(
                conn,
                "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
                "RETURN p.id, c.id ORDER BY p.id, c.id",
            ):
                parent_of[str(c_id)] = str(p_id)

            ploc_rows = fp.rows(
                conn,
                "MATCH (c:Character {id: $pid})-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id LIMIT 1",
                {"pid": pid},
            )
            ploc = str(ploc_rows[0][0]) if ploc_rows else fort

            fort_county = _ancestor_of_type(fort, "County", parent_of, node_type)
            loc_county = _ancestor_of_type(ploc, "County", parent_of, node_type)
            # (The builder guessed a RULES_OVER table here; there is none. The
            # county of his seat and of where he stands is all the test needs:
            # only that county is built at world birth.)
            held_counties: Set[str] = set()
            player_counties: Set[str] = {
                c for c in (fort_county, loc_county) if c
            } | held_counties
            seat_county = (
                fort_county
                or loc_county
                or (sorted(held_counties)[0] if held_counties else None)
            )
            player_duchy = (
                _ancestor_of_type(seat_county, "Duchy", parent_of, node_type)
                if seat_county
                else None
            )

            # Set of Settlements that already have at least one Structure child
            # (computed via two plain queries and set difference in Python per Kuzu law #1)
            with_structures: Set[str] = {
                str(r[0])
                for r in fp.rows(
                    conn,
                    "MATCH (s:LocationNode {type: 'Settlement'})-[:CONTAINS]->"
                    "(b:LocationNode {type: 'Structure'}) "
                    "RETURN DISTINCT s.id ORDER BY s.id",
                )
            }

            settlement_rows = fp.rows(
                conn,
                "MATCH (s:LocationNode {type: 'Settlement'}) "
                "RETURN s.id, s.name, s.blob ORDER BY s.id",
            )

            candidates: List[Tuple[int, str, str, str, Optional[str]]] = []
            for s_id_raw, s_name_raw, s_desc_raw in settlement_rows:
                s_id = str(s_id_raw)
                if s_id in with_structures:
                    continue
                try:
                    blob = json.loads(s_desc_raw) if s_desc_raw else {}
                except Exception:
                    blob = {}
                if not isinstance(blob, dict) or blob.get("kind") != "Town":
                    continue
                co_id = _ancestor_of_type(s_id, "County", parent_of, node_type)
                if not co_id or co_id in player_counties:
                    continue
                du_id = _ancestor_of_type(co_id, "Duchy", parent_of, node_type)
                same_duchy_rank = 0 if (player_duchy and du_id == player_duchy) else 1
                candidates.append(
                    (same_duchy_rank, s_id, str(s_name_raw or s_id), co_id, du_id)
                )

            candidates.sort(key=lambda item: (item[0], item[1]))
            if not candidates:
                print(
                    "SKIP: no unbuilt Town settlement outside the player's county found in this world",
                    flush=True,
                )
                sys.exit(0)

            same_duchy_rank, town_id, town_name, town_county, town_duchy = candidates[0]
            print(
                f"[scenario] player={pid[:8]} fort={fort} seat_county={seat_county} "
                f"duchy={player_duchy}",
                flush=True,
            )
            print(
                f"[scenario] chosen destination town={town_id} ({town_name}) "
                f"county={town_county} duchy={town_duchy} same_duchy={same_duchy_rank == 0}",
                flush=True,
            )

            # Find a room inside the player's fort so the player starts cleanly at seat
            fort_room_rows = fp.rows(
                conn,
                "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->"
                "(s:LocationNode {type: 'Structure'})-[:CONTAINS]->"
                "(r:LocationNode {type: 'Room'}) "
                "RETURN r.id ORDER BY r.id LIMIT 1",
                {"fid": fort},
            )
            start_room = str(fort_room_rows[0][0]) if fort_room_rows else fort
        finally:
            # Crucial: release Kuzu locks before booting server or staging cypher
            fp.close_world(db, conn)

        # 3. Stage initial state via Cypher directly against world.kuzu before server boot:
        # place player at seat room, ensure gold for provisions/inn halts, morning clock,
        # solo mode, and no stale pending trip.
        statements = [
            (
                "MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                {"cid": pid},
            ),
            (
                "MATCH (c:Character {id: $cid}), (l:LocationNode {id: $rid}) "
                "CREATE (c)-[:LOCATED_IN]->(l)",
                {"cid": pid, "rid": start_room},
            ),
            (
                "MATCH (c:Character {id: $cid}) SET c.gold = 50000",
                {"cid": pid},
            ),
            (
                "MATCH (g:GameState) "
                "SET g.current_time = 540, g.current_mode = 'solo', g.pending_trip = ''",
                {},
            ),
        ]
        sh.stage_cypher(work_dir, statements)

        # 4. Boot headless server on the copied world
        with sh.ScenarioServer(
            backend_dir, work_dir, port=port, probe=True, no_llm=True
        ) as server:
            print("[scenario] server booted, waiting for health check...", flush=True)
            server.wait_healthy(timeout_s=180.0)
            boot_log_len = len(server.log_text())

            # Populate world placement once and ensure player stands at seat
            server.room()
            server.get(f"/api/dev/teleport/{start_room}")

            # ------------------------------------------------------------------
            # FT1: Before raise, GET /api/world/settlement/{town} returns no structures
            # (world_api.py:960 — default full=False only queries existing structures)
            # ------------------------------------------------------------------
            s_before = server.get(f"/api/world/settlement/{town_id}")
            structs_before = (
                s_before.get("structures") if isinstance(s_before, dict) else None
            )
            check(
                "FT1: before raise, GET /api/world/settlement/{town} returns empty structures",
                isinstance(structs_before, list) and len(structs_before) == 0,
                f"structures={structs_before}",
            )

            # ------------------------------------------------------------------
            # FT2: Plan a journey to the town, confirm it, and set out;
            # GET /api/travel/status shows a journey whose `to` is the town
            # ------------------------------------------------------------------
            opts = server.get("/api/travel/plan/options")
            # travel_api.PlanBody (the builder had invented this body's keys).
            plan_body: Dict[str, Any] = {
                "target_id": town_id,
                "mode": "horse",
                "companions": [],
                "knights": [],
                "guards": 0,
                "depart": "asap",
            }
            preview = server.post("/api/travel/plan/preview", plan_body)
            confirm_body = dict(plan_body)
            if isinstance(preview, dict) and preview.get("plan_token"):
                confirm_body["plan_token"] = preview["plan_token"]
            confirm = server.post("/api/travel/plan/confirm", confirm_body)

            # Satisfy set_out's muster location requirement (travel_api.py:2843)
            muster_node = (
                ((confirm.get("pending") or {}).get("muster") or {}).get("node")
                if isinstance(confirm, dict)
                else None
            )
            if muster_node:
                server.get(f"/api/dev/teleport/{muster_node}")

            set_out_res = server.post("/api/travel/set_out", {})
            status_res = server.get("/api/travel/status")
            j_status = (
                status_res.get("journey") if isinstance(status_res, dict) else None
            )
            check(
                "FT2: plan, confirm, set_out, and GET /api/travel/status shows journey to town",
                isinstance(opts, dict)
                and bool(isinstance(preview, dict) and preview.get("ok"))
                and bool(isinstance(confirm, dict) and confirm.get("ok"))
                and bool(isinstance(set_out_res, dict) and set_out_res.get("ok"))
                and isinstance(j_status, dict)
                and j_status.get("to") == town_id,
                f"preview_ok={preview.get('ok') if isinstance(preview, dict) else preview} "
                f"confirm_ok={confirm.get('ok') if isinstance(confirm, dict) else confirm} "
                f"set_out={set_out_res} status={status_res}",
            )

            # ------------------------------------------------------------------
            # FT3: POST /api/world/raise/{town} answers ok=True, built=True,
            # settlement_id==town, seconds a number; a second call answers
            # built=False quickly (also covering riding to a town already raised).
            # ------------------------------------------------------------------
            raise_1 = server.post(f"/api/world/raise/{town_id}", {}, timeout=120.0)
            # (2026-11-10) The server does ~3 s of the build a request: ask
            # again until `done`, as the journey bar does, before any tick.
            raise_steps = 1
            raise_last = raise_1
            raise_built = bool(isinstance(raise_1, dict) and raise_1.get("built"))
            while (isinstance(raise_last, dict) and raise_last.get("ok")
                   and not raise_last.get("done") and raise_steps < 300):
                raise_last = server.post(f"/api/world/raise/{town_id}", {}, timeout=120.0)
                raise_built = raise_built or bool(raise_last.get("built"))
                raise_steps += 1
            print(f"[scenario] raise finished in {raise_steps} request(s): {raise_last}", flush=True)
            t_rep0 = time.monotonic()
            raise_2 = server.post(f"/api/world/raise/{town_id}", {}, timeout=30.0)
            rep_elapsed = time.monotonic() - t_rep0

            r1_secs = raise_1.get("seconds") if isinstance(raise_1, dict) else None
            r2_secs = raise_2.get("seconds") if isinstance(raise_2, dict) else None
            r1_ok = (
                isinstance(raise_1, dict)
                and raise_1.get("ok") is True
                and raise_built  # the layout is a step of its own: "built" may come on a later request
                and raise_1.get("settlement_id") == town_id
                and isinstance(r1_secs, (int, float))
                and not isinstance(r1_secs, bool)
            )
            r2_ok = (
                isinstance(raise_2, dict)
                and isinstance(raise_last, dict)
                and raise_last.get("done") is True
                and raise_2.get("ok") is True
                and raise_2.get("done") is True
                and raise_2.get("built") is False
                and raise_2.get("settlement_id") == town_id
                and isinstance(r2_secs, (int, float))
                and not isinstance(r2_secs, bool)
                and rep_elapsed < 5.0
            )
            check(
                "FT3: POST /api/world/raise/{town} builds on first call and answers built=false quickly on second call",
                r1_ok and r2_ok,
                f"raise_1={raise_1} raise_2={raise_2} rep_elapsed={rep_elapsed:.3f}s",
            )

            # ------------------------------------------------------------------
            # FT4: Tick as JourneyBar.ts does (tick(720, false, true)) until
            # journey_interrupt.kind == 'arrival' (cap 60 ticks); then verify
            # GET /api/player/presence?node={town} says present is True.
            # ------------------------------------------------------------------
            arrived = False
            last_time_str: Optional[str] = None
            ticks_taken = 0
            for _ in range(60):
                ticks_taken += 1
                tick_res = server.post(
                    "/api/tick",
                    {
                        "minutes": 720,
                        "demo_journey": False,
                        "skip_idle": True,
                        "part_of_long": False,
                    },
                    timeout=90.0,
                )
                if isinstance(tick_res, dict) and isinstance(tick_res.get("time"), str):
                    last_time_str = tick_res["time"]
                ji = (
                    tick_res.get("journey_interrupt")
                    if isinstance(tick_res, dict)
                    else None
                )
                if isinstance(ji, dict):
                    kind = ji.get("kind")
                    if kind == "arrival":
                        arrived = True
                        break
                    elif kind == "stop":
                        server.post("/api/travel/continue", {"inn_supper": False})
                    elif kind == "event":
                        ev = ji.get("event")
                        if not isinstance(ev, dict):
                            ev_resp = server.get("/api/travel/event")
                            ev = (
                                ev_resp.get("event")
                                if isinstance(ev_resp, dict)
                                else {}
                            )
                        choices = (
                            ev.get("choices") if isinstance(ev, dict) else None
                        ) or []
                        choice_id = next(
                            (
                                c.get("id")
                                for c in choices
                                if isinstance(c, dict)
                                and c.get("available", True)
                                and c.get("id")
                            ),
                            None,
                        )
                        if not choice_id and choices and isinstance(choices[0], dict):
                            choice_id = choices[0].get("id")
                        server.post(
                            "/api/travel/event/resolve",
                            {"choice": str(choice_id or "push_on")},
                        )

            pres_res = server.get(f"/api/player/presence?node={town_id}")
            present_in_town = (
                isinstance(pres_res, dict) and pres_res.get("present") is True
            )
            check(
                "FT4: journey ticks reach arrival interrupt within 60 ticks and player is present in town",
                arrived and present_in_town,
                f"arrived={arrived} ticks_taken={ticks_taken} presence={pres_res}",
            )

            # ------------------------------------------------------------------
            # FT5: GET /api/world/settlement/{town} now returns structures;
            # at least one slot in layout.buildings has a non-empty title;
            # every slot in layout.buildings has a 'kind' key.
            # ------------------------------------------------------------------
            s_after = server.get(f"/api/world/settlement/{town_id}")
            structs_after = (
                s_after.get("structures") if isinstance(s_after, dict) else None
            )
            layout = s_after.get("layout") if isinstance(s_after, dict) else None
            buildings = (
                layout.get("buildings") if isinstance(layout, dict) else None
            )
            has_structs = isinstance(structs_after, list) and len(structs_after) > 0
            has_buildings = isinstance(buildings, list) and len(buildings) > 0
            has_titled_slot = bool(
                has_buildings
                and any(
                    isinstance(b, dict) and bool(str(b.get("title") or "").strip())
                    for b in buildings
                )
            )
            all_slots_have_kind = bool(
                has_buildings
                and all(
                    isinstance(b, dict) and "kind" in b and bool(b.get("kind"))
                    for b in buildings
                )
            )
            check(
                "FT5: GET /api/world/settlement/{town} returns structures, a titled building slot, and 'kind' on every slot",
                has_structs
                and has_buildings
                and has_titled_slot
                and all_slots_have_kind,
                f"n_structures={len(structs_after) if isinstance(structs_after, list) else structs_after} "
                f"n_buildings={len(buildings) if isinstance(buildings, list) else buildings} "
                f"has_titled_slot={has_titled_slot} all_slots_have_kind={all_slots_have_kind}",
            )

            # ------------------------------------------------------------------
            # FT6: Advance the clock to mid-morning if arrival was at night
            # (or outside 09:00..11:00), then GET /api/world/settlement/{town}/life:
            # people is non-empty and no person in it is the player.
            # ------------------------------------------------------------------
            cur_min = _parse_time_minutes(last_time_str)
            step_cap = 0
            while (cur_min is None or cur_min < 540 or cur_min >= 1080) and step_cap < 48:
                step_cap += 1
                step_res = server.tick(30, skip_idle=True)
                if isinstance(step_res, dict):
                    last_time_str = step_res.get("time")
                    cur_min = _parse_time_minutes(last_time_str)

            life_res = server.get(f"/api/world/settlement/{town_id}/life")
            people = (
                life_res.get("people") if isinstance(life_res, dict) else None
            )
            people_non_empty = isinstance(people, list) and len(people) > 0
            no_player_in_people = bool(
                isinstance(people, list)
                and all(
                    isinstance(p, dict) and p.get("id") != pid for p in people
                )
            )
            check(
                "FT6: GET /api/world/settlement/{town}/life returns non-empty people and excludes the player",
                people_non_empty and no_player_in_people,
                f"time={last_time_str} n_people={len(people) if isinstance(people, list) else people} "
                f"no_player={no_player_in_people}",
            )

            # ------------------------------------------------------------------
            # FT7: POST /api/idle/pulse five times with {} (as BackendAPI.ts:1787 sends):
            # every reply is HTTP 200, carries `next_pulse_ms`, and is not an error.
            # ------------------------------------------------------------------
            pulse_replies: List[Any] = []
            pulse_errors: List[str] = []
            for i in range(5):
                try:
                    pr = server.post("/api/idle/pulse", {})
                    pulse_replies.append(pr)
                except Exception as exc:
                    pulse_errors.append(f"pulse[{i}]: {exc}")

            pulses_ok = (
                len(pulse_errors) == 0
                and len(pulse_replies) == 5
                and all(
                    isinstance(r, dict)
                    and "next_pulse_ms" in r
                    and isinstance(r.get("next_pulse_ms"), (int, float))
                    and not isinstance(r.get("next_pulse_ms"), bool)
                    and "error" not in r
                    and "detail" not in r
                    for r in pulse_replies
                )
            )
            check(
                "FT7: five POST /api/idle/pulse calls return HTTP 200 with next_pulse_ms and no error",
                pulses_ok,
                f"errors={pulse_errors} replies={pulse_replies}",
            )

            # ------------------------------------------------------------------
            # FT8: Server log contains `[raise] {town} raised ahead of the lord`
            # and contains no `Traceback` after the boot.
            # ------------------------------------------------------------------
            full_log = server.log_text()
            post_boot_log = full_log[boot_log_len:]
            expected_raise_line = f"[raise] {town_id} raised ahead of the lord"
            has_raise_log = expected_raise_line in full_log
            no_post_boot_traceback = "Traceback" not in post_boot_log
            check(
                "FT8: server log contains '[raise] ... raised ahead of the lord' and no Traceback after boot",
                has_raise_log and no_post_boot_traceback,
                f"has_raise_log={has_raise_log} no_post_boot_traceback={no_post_boot_traceback}",
            )

            if FAILED:
                print("\n[DIAGNOSIS] Scenario failed.", flush=True)
                print(f"[DIAGNOSIS] Log tail:\n{server._log_tail(50)}", flush=True)
    finally:
        if own_work_dir and os.path.isdir(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
