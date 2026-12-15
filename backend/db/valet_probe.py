"""
Headless valet probe (page/valet epic) — the page as body servant.

Asserts what no screenshot can:
  1. SHADOW    — the castle pass stands the player's page in the player's
                 room and trails his moves one pass behind; NPC lords'
                 attendants shadow their lords the same way.
  2. ROOM LAW  — a shadow is CAP-GOVERNED: a full room diverts the page
                 (drama staging keeps its exemption; drama also WINS a
                 collision with the shadow).
  3. LANES     — an errand suspends the shadow (the search owns the feet)
                 and the shadow resumes when the errand ends; night sends
                 the page to his bed, not his lord.
  4. PALLETS   — every attendant's SLEEPS_AT re-anchors to the lord's own
                 chamber and a real Straw Pallet AssetPoint is laid there,
                 idempotently.
  5. COMMANDS  — dismiss (leave till the morrow) / wait (a fixed post) /
                 attend (back to heel) via the API; leave survives in
                 GameState.valet_state (a restart cannot recall the page);
                 reminders fall silent while stood down.
  6. MEALS     — dinner and supper come by the page's mouth, once each,
                 and never when the lord already sits in the hall.
  7. MORNING   — a completed night's sleep in the lord's own bed stages
                 the valet approach beat (flags.valet, the washing-water
                 opening), once per day, with the pastime-standing and
                 wrong-hour gates holding.
  8. TRAVEL    — a bound servant is never ASKED to ride: invite_riders
                 pre-answers yes and sends no summons.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\valet_probe.py
"""
import json
import os
import random
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

BACKEND = os.path.join(os.path.dirname(__file__), "..")


def _source_db():
    """Where to copy the probe world FROM.

    `worlds/legacy` was the founding test world and has not existed here for a
    long time — so `run_probe.ps1 valet_probe.py -World <id>` did all its work
    (copy the named world, point SOVEREIGN_WORLD_DIR at the copy, clean up) and
    this probe then ignored the answer and died on a path that is not there.
    A wrapper that hands you a world and a probe that goes looking for its own
    is one probe too many; honour the wrapper first.
    """
    explicit = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if explicit:
        return explicit
    wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    if wd and os.path.exists(os.path.join(wd, "world.kuzu")):
        return os.path.join(wd, "world.kuzu")
    return os.path.join(BACKEND, "worlds", "legacy", "world.kuzu")


SRC_DB = _source_db()
# Scratch lives in the per-probe dir the runner hands out
# (SOVEREIGN_PROBE_WORK_DIR), so parallel jobs and concurrent runs never
# share it and a green run leaves no litter behind.
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or os.path.dirname(__file__), "valet_probe_tmp")

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def fresh_world(tag):
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    return dst


def open_world(path):
    db = kuzu.Database(path)
    return db, kuzu.Connection(db)


def close_world(db, conn):
    try:
        conn.close()
    except Exception:
        pass
    try:
        db.close()
    except Exception:
        pass


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def set_clock(conn, minutes):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minutes)})


def wire(conn):
    import tick_engine
    from db import errand_engine, valet_engine
    locations = {}
    tick_engine.configure(conn, None, lambda: locations)
    errand_engine.configure(conn)
    errand_engine._errands.clear()
    valet_engine.configure(conn)
    valet_engine._save(conn, {})
    valet_engine._PID["cid"] = None
    valet_engine._SERVES_CACHE.update(t=0.0, map={})
    return locations


def world_ids(conn):
    pid = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id")[0][0]
    from db import post_engine as pe
    return pid, pe.place_of_char(conn, pid)


def castle_pass(conn, fort, hour, locations, salt=0):
    import tick_engine
    return tick_engine._castle_pass(
        fort, hour, "1066-04-20", locations, set(), [],
        random.Random(7919 + salt))


def bed_room_of(conn, cid):
    r = rows(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                   "(r:LocationNode) RETURN r.id", {"id": cid})
    return r[0][0] if r else None


def main():
    print(f"source world: {SRC_DB}")
    db, conn = open_world(fresh_world("valet"))
    from db import probe_fixtures as _pf_va
    _pf_va.step_to_ordinary_day(conn, "valet")   # attendants take a half-day on a holy day
    try:
        locations = wire(conn)
        from db import drama_engine as de
        from db import errand_engine as ee
        from db import idle_engine as ie
        from db import valet_engine as ve
        from db.household_generator import _fort_nobles, ensure_page, page_of
        from db.schedule_model import build_castle_pools

        pid, fort = world_ids(conn)
        pg = ensure_page(conn, fort, pid)
        check("setup: the lord's page stands", bool(pg))
        pg_name = rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                       {"id": pg})[0][0]

        by_role, _chambers = build_castle_pools(conn, fort)
        room_pool = sorted({r for k, v in by_role.items()
                            if k != "__fort__" for r in v})
        halls = sorted(by_role.get("great_hall") or [])
        # R0/R1 must be bedchambers: the first rooms by (random, per boot) id were
        # sometimes the servants' hall, whose pallet count is not the page's to
        # move (flaky on the base too, 1 in 4; 11-22).
        _bed = {r for k in ("guest_chamber", "lodging", "officer_chamber")
                for r in (by_role.get(k) or [])}
        _pool2 = [r for r in room_pool if r in _bed and r not in halls]
        R0 = _pool2[0]
        R1 = _pool2[1]

        # --- 4. PALLETS first (night checks below lean on the new bed) -------
        n_first = ve.ensure_pallets(conn, fort)
        lord_bed = bed_room_of(conn, pid)
        check("pallet: the lord keeps a bed room", bool(lord_bed))
        check("pallet: the page sleeps in the lord's chamber",
              bed_room_of(conn, pg) == lord_bed)
        pallets = rows(conn, "MATCH (r:LocationNode {id: $rid})-[:CONTAINS]->"
                             "(a:LocationNode) WHERE a.type = 'AssetPoint' "
                             "AND a.name = 'Straw Pallet' RETURN count(a)",
                       {"rid": lord_bed})[0][0]
        check("pallet: a real straw pallet is laid there", pallets >= 1)
        ve.ensure_pallets(conn, fort)
        pallets2 = rows(conn, "MATCH (r:LocationNode {id: $rid})-[:CONTAINS]->"
                              "(a:LocationNode) WHERE a.type = 'AssetPoint' "
                              "AND a.name = 'Straw Pallet' RETURN count(a)",
                        {"rid": lord_bed})[0][0]
        check("pallet: idempotent (no second pallet for the same page)",
              pallets2 == pallets)
        # The reshuffle: the lord's bed MOVES (boots redeal beds) — the new
        # anchor gets its straw and the ABANDONED room is swept clean. This
        # was the "beds all over the floors" bug: every old anchor kept its
        # pallet, accumulating and fanning across the chamber.
        def _straws(rid):
            return rows(conn,
                        "MATCH (r:LocationNode {id: $rid})-[:CONTAINS]->"
                        "(a:LocationNode) WHERE a.type = 'AssetPoint' "
                        "AND a.name = 'Straw Pallet' RETURN count(a)",
                        {"rid": rid})[0][0]

        r1_before = _straws(R1)
        conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->() "
                     "DELETE r", {"id": pid})
        conn.execute("MATCH (c:Character {id: $cid}), "
                     "(r:LocationNode {id: $rid}) "
                     "CREATE (c)-[:SLEEPS_AT]->(r)", {"cid": pid, "rid": R1})
        ve.ensure_pallets(conn, fort)
        check("pallet: a reshuffled bed carries the straw along",
              _straws(R1) == r1_before + 1 and bed_room_of(conn, pg) == R1)
        check("pallet: the abandoned chamber is swept clean",
              _straws(lord_bed) == pallets - 1)
        conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->() "
                     "DELETE r", {"id": pid})
        conn.execute("MATCH (c:Character {id: $cid}), "
                     "(r:LocationNode {id: $rid}) "
                     "CREATE (c)-[:SLEEPS_AT]->(r)",
                     {"cid": pid, "rid": lord_bed})
        ve.ensure_pallets(conn, fort)
        check("pallet: and home again — one straw, no litter",
              _straws(lord_bed) == pallets and _straws(R1) == r1_before)
        served = 0
        for nb in sorted(_fort_nobles(conn, fort)):
            p2 = page_of(conn, nb)
            if not p2 or not bed_room_of(conn, nb):
                continue
            served += 1
            if bed_room_of(conn, p2) != bed_room_of(conn, nb):
                served = -999
                break
        check("pallet: every served noble's attendant beds in their chamber",
              served > 0)

        # --- 1. SHADOW --------------------------------------------------------
        ie._notes.clear()
        set_clock(conn, 13 * 60)
        locations.clear()
        locations[pid] = R0
        # HARNESS: a world in play carries the lord's standing orders (a page
        # told to go to the hall holds the hall, and a standing order outranks
        # the shadow by design); this section asks the SHADOW, so the page
        # starts with no word of the lord's on her.
        from db import order_engine as _oe
        _oe.clear(conn, pg)
        castle_pass(conn, fort, 13, locations, salt=1)
        check("shadow: one pass stands the page in the lord's room",
              locations.get(pg) == R0)
        locations[pid] = R1
        castle_pass(conn, fort, 13, locations, salt=2)
        check("shadow: the page trails the lord's move", locations.get(pg) == R1)
        # BC B4.1 (user 12-02: "just have him wait outside"): a bar on the
        # lord's room - or his hour turned private - walks the page to the
        # door, never in, and holds him there; drawn, he attends again.
        from db import door_state as _ds_bc, door_locks as _dl_bc
        _ex = [o for o, _r, _l in _dl_bc._room_exits(conn, R1) if _r]
        if _ex:
            locations[pg] = _ex[0]
            _ds_bc.set_state(conn, R1, _ex[0], "bolted", pid, R1,
                             de.now_abs(conn))
            castle_pass(conn, fort, 13, locations, salt=11)
            check("shadow: a bar on the lord's room keeps the page outside",
                  locations.get(pg) != R1 and locations.get(pg) in _ex)
            castle_pass(conn, fort, 13, locations, salt=12)
            check("shadow: ...and holds him at the door (not sent off)",
                  locations.get(pg) in _ex)
            _ds_bc.clear(conn, R1, _ex[0])
            ie._held_poses[pid] = {"verb": "lie_beside", "nature": "intimate",
                                   "partners": [pid, "probe_x"], "room": R1}
            castle_pass(conn, fort, 13, locations, salt=13)
            check("shadow: an intimate hold keeps the page outside too",
                  locations.get(pg) != R1)
            ie._held_poses.pop(pid, None)
            castle_pass(conn, fort, 13, locations, salt=14)
            check("shadow: bar drawn, hour not private: he attends again",
                  locations.get(pg) == R1)
        # An NPC lord's attendant shadows their lord's LIVE room too.
        npc_lord = next((nb for nb in sorted(_fort_nobles(conn, fort))
                         if nb != pid), None)
        npc_page = ensure_page(conn, fort, npc_lord) if npc_lord else None
        ve._SERVES_CACHE.update(t=0.0, map={})  # the new hire joins the map
        npc_pair = (npc_page, npc_lord) if npc_page else None
        check("shadow: an NPC lord keeps an attendant", npc_pair is not None)
        if npc_pair:
            locations[npc_pair[1]] = R0
            castle_pass(conn, fort, 13, locations, salt=3)
            check("shadow: the NPC lord's attendant shadows them too",
                  locations.get(npc_pair[0]) == R0)

        # --- 2. ROOM LAW -------------------------------------------------------
        import tick_engine
        locations.clear()
        locations[pid] = R0
        # The cap counts the SOULS of the keep, not the lord (tick_engine._castle_pass, b093fb1e: the
        # player is not counted against a room - a courtyard with twenty folk in it still let him in);
        # ghosts fill the room to the cap.
        for i in range(tick_engine.ROOM_CAP):
            locations[f"probe_ghost_{i}"] = R0  # non-movable: they seed the count
        castle_pass(conn, fort, 13, locations, salt=4)
        check("room law: a full room diverts the shadow (cap holds)",
              locations.get(pg) != R0)
        crowd = sum(1 for c, r in locations.items() if r == R0 and c != pid)
        check("room law: the crowded room never grew past the cap",
              crowd <= tick_engine.ROOM_CAP)
        for i in range(tick_engine.ROOM_CAP):
            locations.pop(f"probe_ghost_{i}", None)
        # Drama staging WINS a collision with the shadow.
        real_lo = de.live_overrides
        de.live_overrides = lambda c, f: {pg: R1}
        try:
            locations[pid] = R0
            castle_pass(conn, fort, 13, locations, salt=5)
        finally:
            de.live_overrides = real_lo
        check("room law: a drama beat outranks the shadow",
              locations.get(pg) == R1)

        # --- 3. LANES ----------------------------------------------------------
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 14 * 60)
        now = de.now_abs(conn)
        roster = de._load_roster(conn, fort)
        cands = [m for m in roster
                 if not m.get("is_placeholder") and m["cid"] not in (pid, pg)
                 and not m.get("is_player")]
        cands.sort(key=lambda m: m["cid"])
        T1 = cands[0]
        locations[pid] = R0
        locations[pg] = R0
        locations[T1["cid"]] = R1
        ie._note_sighting(pg, T1["cid"], R1, now)
        ie._note_sighting(pg, pid, R0, now)
        ee.start_word(conn, fort, pg, pg_name, pid, "the lord", T1["cid"],
                      T1["name"], "The kennels at noon.", locations, roster,
                      pid, [], now)
        castle_pass(conn, fort, 14, locations, salt=6)
        check("lanes: an errand suspends the shadow (the hunt owns the feet)",
              bool((ie._notes.get(pg) or {}).get("search")))
        # PUT THE QUARRY BACK (2026-09-22). That pass re-seats everyone it does
        # not skip, T1 included, so she was off to her rota room while the
        # page walked to R1 on a fresh sighting and waited out his search
        # there — longer than the 30 minutes below. The loop times the
        # FOUND-quarry path (see its comment), so she stays where he saw her;
        # all three lane checks below cascaded from this one move.
        locations[T1["cid"]] = R1
        # 30 minutes, not 12: the errand grew honest — the found-quarry
        # scene must close and the report must actually reach the lord
        # (the old 12-pump budget was implicitly timing the SILENT-LOST
        # path, which no longer exists).
        for i in range(30):
            set_clock(conn, 14 * 60 + i + 1)
            ie.pump(conn, fort, locations, roster, pid, [], None,
                    dispatch=True)
        check("lanes: the errand ran its course",
              not ee.page_engaged(pg))
        castle_pass(conn, fort, 14, locations, salt=7)
        check("lanes: the shadow resumes when the errand ends",
              locations.get(pg) == R0)
        # Night: the page has a bed, and keeps to it.
        set_clock(conn, 23 * 60)
        # NINE HOURS IN NO TIME AT ALL (2026-09-22). His errand ends with a
        # staged walk-up to report to the lord, and a staged approach holds
        # its soul on a REAL-time TTL (APPROACH_TTL_REAL_S) that only the
        # pulse expires — in play he is released within four real minutes.
        # Here 14:30 becomes 23:00 in milliseconds with no pulse, so the
        # approach still held him (spoken_for_cids -> skip) and the night
        # pass never reached him: a known failure for weeks. Lapse it
        # through the engine's own expiry, as the pulse would.
        for _rec in ie._live_approaches.values():
            _rec["deadline"] = 0.0
        ie.expire_stale_approaches(conn, fort)
        castle_pass(conn, fort, 23, locations, salt=8)
        _pallet = bed_room_of(conn, pg)
        if locations.get(pg) != _pallet:
            print(f"  night: page in {locations.get(pg)}, pallet {_pallet}, "
                  f"lord in {locations.get(pid)}, errand live "
                  f"{ee.page_engaged(pg)}, spoken for "
                  f"{pg in ie.spoken_for_cids()}")
        check("lanes: night sends the page to his pallet, not his lord",
              locations.get(pg) == _pallet)

        # --- 5. COMMANDS --------------------------------------------------------
        from fastapi import HTTPException
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        set_clock(conn, 9 * 60)
        locations[pid] = R0
        locations[pg] = R0
        r = ve.page_dismiss()
        check("commands: dismissal answers with a bow",
              r["ok"] and r["state"] == "dismissed")
        check("commands: dismissal goes straight to the yard",
              locations.get(pg) == fort)
        code = None
        try:
            ve.page_dismiss()
        except HTTPException as e:
            code = (e.detail or {}).get("reason")
        check("commands: a second dismissal is refused (already_dismissed)",
              code == "already_dismissed")
        raw = rows(conn, "MATCH (g:GameState) RETURN g.valet_state")[0][0]
        check("commands: leave survives in GameState (a restart cannot "
              "recall him)", "dismissed_until" in (raw or "")
              and json.loads(raw)["dismissed_until"] > de.now_abs(conn))
        castle_pass(conn, fort, 9, locations, salt=9)
        check("commands: a dismissed page does not shadow",
              locations.get(pg) == fort)
        check("commands: reminders fall silent on leave",
              ee.page_reminder(conn, [], pid, "The hall is laid.") is False)
        st = ve.page_state()
        check("commands: state reads dismissed, till the morrow",
              st["state"] == "dismissed" and st["until"] == "till the morrow")
        r = ve.page_attend()
        # 2026-11-08: attend no longer teleports - he WALKS to the lord
        # (page_call_probe pins the walk); pump the goto lane to see him arrive.
        _t0 = de.now_abs(conn)
        for _i in range(1, 31):
            ie._advance_gotos(conn, fort, locations, [], pid, [], _t0 + _i)
        check("commands: attend recalls him", r["state"] == "attending"
              and locations.get(pg) == R0)
        # A fixed post: wait here, then wander off — the post holds.
        r = ve.page_wait(ve.WaitBody(where="here"))
        check("commands: the post is taken", r["ok"] and r["state"] == "waiting")
        post_room = r["room_id"]
        locations[pid] = R1
        castle_pass(conn, fort, 9, locations, salt=10)
        check("commands: a posted page holds his room as the lord walks on",
              locations.get(pg) == post_room)
        st = ve.page_state()
        check("commands: state reads waiting", st["state"] == "waiting")
        ve.page_attend()
        _t1 = de.now_abs(conn) + 100
        for _i in range(1, 31):
            ie._advance_gotos(conn, fort, locations, [], pid, [], _t1 + _i)
        castle_pass(conn, fort, 9, locations, salt=11)
        check("commands: attend puts him back at heel",
              locations.get(pg) == R1)

        # --- 6. MEALS -----------------------------------------------------------
        ie._notes.clear()
        ee._errands.clear()
        locations.clear()
        ve._save(conn, {})
        set_clock(conn, 10 * 60 + 5)
        now = de.now_abs(conn)
        locations[pid] = R0
        locations[pg] = R1
        ie._note_sighting(pg, pid, R0, now)
        fired = ve.meal_reminder_pass(conn, [], now)
        check("meals: the dinner call goes out", fired is True)
        srch = (ie._notes.get(pg) or {}).get("search") or {}
        # No canned words (2026-09-23): the page carries the FACT as `why`
        # and the opening writer voices it; his opening is left empty.
        check("meals: the page seeks the lord with the dinner fact",
              srch.get("is_player") is True
              and not srch.get("opening")
              and "dinner" in (srch.get("why") or "").lower())
        check("meals: once a day only",
              ve.meal_reminder_pass(conn, [], now + 5) is False)
        # Supper, but the lord already sits at table: the call is moot.
        ie._notes.clear()
        set_clock(conn, 17 * 60 + 10)
        now = de.now_abs(conn)
        if halls:
            locations[pid] = halls[0]
            fired = ve.meal_reminder_pass(conn, [], now)
            check("meals: no call when the lord already sits in the hall",
                  fired is False
                  and not (ie._notes.get(pg) or {}).get("search"))
            check("meals: the moot call still burns the day's cursor",
                  ve.meal_reminder_pass(conn, [], now + 5) is False)
        # Off the meal hour: nothing.
        ve._save(conn, {})
        set_clock(conn, 15 * 60)
        check("meals: no call between meals",
              ve.meal_reminder_pass(conn, [], de.now_abs(conn)) is False)

        # --- 7. MORNING ----------------------------------------------------------
        ie._notes.clear()
        ie._live_approaches.clear()
        ee._errands.clear()
        ve._save(conn, {})
        locations.clear()
        # ROOM LIGHTING (2026-09-25): the greeting window opens at the
        # household's RISING for the date (07:00 at midwinter, where this
        # world's clock stands), no longer a fixed 06:00 — so the lord wakes
        # half an hour after it, as he woke at 06:30 under the old clock.
        import world_clock
        _gd = rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        set_clock(conn, world_clock.rising(_gd) + 30)
        now = de.now_abs(conn)
        lord_bed = bed_room_of(conn, pid)
        locations[pid] = lord_bed
        locations[pg] = lord_bed
        sleep_blob = {"id": "pt_probe", "pid": pid, "activity": "Sleep",
                      "planned_minutes": 480, "elapsed": 480,
                      "interrupted": None, "source": "deed_handoff"}
        # A supper call staged last evening and never delivered: the night
        # must kill it before the valet's own beat is laid.
        conn.execute(
            "CREATE (e:EventNode {id: 'evw_probe_stale', description: 'x', "
            "type: 'drama_beat', fort_id: $f, room_id: $r, room_name: '', "
            "subject_id: $s, target_id: $t, thread_id: '', "
            "template_key: 'approach_beat', state: 'scheduled', "
            "juiciness: 3, is_public: true, abs_minute: $abs, "
            "duration_min: 30, created_date: date('1066-01-01'), "
            "rumor_t0: 0, detail: '{}'})",
            {"f": fort, "r": lord_bed, "s": pg, "t": pid,
             "abs": int(now) - 700})
        res = ve.on_pastime_end(conn, sleep_blob)
        check("morning: the valet beat is staged", bool(res and res["staged"]))
        stale_row = rows(conn, "MATCH (e:EventNode {id: 'evw_probe_stale'}) "
                               "RETURN e.state")
        check("morning: the night kills yesterday's undelivered word",
              stale_row and stale_row[0][0] == "stale")
        beats = rows(conn, "MATCH (e:EventNode) WHERE e.template_key = "
                           "'approach_beat' AND e.room_id = $r AND "
                           "e.state = 'scheduled' RETURN e.id, e.detail",
                     {"r": lord_bed})
        check("morning: the beat stands scheduled in the lord's chamber",
              len(beats) >= 1)
        det = json.loads(beats[-1][1]) if beats else {}
        # the words are the model's (bf1104c: no canned greeting): the beat
        # stands with no opening of its own and the story narrates the water
        check("morning: flagged valet, washing water in hand",
              (det.get("flags") or {}).get("valet") is True
              and not det.get("opening")
              and "shutters" in (det.get("story") or "").lower())
        check("morning: registered against the real-time TTL",
              any(rec.get("cid") == pg
                  for rec in ie._live_approaches.values()))
        check("morning: one good-morrow a day",
              ve.on_pastime_end(conn, sleep_blob) is None)
        # The gates: wrong hour, wrong room, interrupted sleep, on leave.
        ve._save(conn, {})
        set_clock(conn, 3 * 60)
        check("morning: no valet in the small hours",
              ve.on_pastime_end(conn, sleep_blob) is None)
        set_clock(conn, 7 * 60)
        locations[pid] = R0
        check("morning: no valet away from the lord's own bed",
              ve.on_pastime_end(conn, sleep_blob) is None)
        locations[pid] = lord_bed
        broken = dict(sleep_blob, interrupted="confronted")
        check("morning: a broken night earns no ceremony",
              ve.on_pastime_end(conn, broken) is None)
        short = dict(sleep_blob, elapsed=120)
        check("morning: roused early earns no ceremony",
              ve.on_pastime_end(conn, short) is None)
        ve.page_dismiss()
        check("morning: a dismissed page keeps his leave",
              ve.on_pastime_end(conn, sleep_blob) is None)
        ve.page_attend()

        # --- 8. TRAVEL -------------------------------------------------------------
        import player_api
        import travel_api
        player_api.configure(conn, None, get_room=locations.get,
                             set_room=locations.__setitem__)
        travel_api.configure(conn, None, set_room=locations.__setitem__,
                             enrich=lambda cid: None)
        ie._notes.clear()
        locations.clear()
        set_clock(conn, 11 * 60)
        now = de.now_abs(conn)
        locations[pid] = R0
        locations[pg] = R0
        locations[T1["cid"]] = R0
        travel_api._save_pending({
            "row": {"char_id": pid, "char_name": "the lord", "to": "loc_x",
                    "party": {"companions": [pg, T1["cid"]], "guards": []}},
            "trip_id": "probe_valet_ride", "to_name": "Testford",
            "depart_at": now + 600, "created_at": now,
            "muster": {"name": "the courtyard", "node": R0, "kind": "room"},
            "reminded": True, "gold_cost": 0, "eta_days": 1,
            "secret": False})
        travel_api.invite_riders()
        check("travel: the bound servant is never asked (no summons)",
              not (ie._notes.get(pg) or {}).get("summons"))
        check("travel: the companion proper is asked",
              ((ie._notes.get(T1["cid"]) or {}).get("summons") or {})
              .get("kind") == "ride")
        p_now = travel_api._load_pending()
        check("travel: the servant's yes is written in",
              (p_now.get("answers") or {}).get(pg) == "yes")
        pruned = travel_api._resolve_ride_answers(p_now, p_now["row"], pid)
        check("travel: set-out keeps the servant in the party",
              pg in p_now["row"]["party"]["companions"] and pg not in pruned)
        travel_api._save_pending(None)

        # --- 9. THE INTRODUCTION --------------------------------------------------
        ie._notes.clear()
        ie._live_approaches.clear()
        ee._errands.clear()
        ve._save(conn, {})
        locations.clear()
        set_clock(conn, 9 * 60)
        now = de.now_abs(conn)
        locations[pg] = R1
        ie._note_sighting(pg, pid, R0, now)
        # On the fort grounds walk-ins cannot deliver — the pass must not
        # stage (and must not burn the retry window) until the lord steps in.
        locations[pid] = fort
        check("intro: the grounds burn no retry window",
              ve.intro_pass(conn, [], now) is False
              and not ve._load(conn).get("intro_staged"))
        locations[pid] = R0
        fired = ve.intro_pass(conn, [], now)
        check("intro: the page sets out to introduce himself", fired is True)
        # THE HELLO NO LONGER ARMS A HUNT (Council epic M4). It used to go
        # through page_reminder -> _begin_search, i.e. walk one room per game
        # MINUTE — and the world is frozen unless the player spends time, so a
        # page sent to find a lord who is standing still never took a step.
        # Worse, arming the search put him in active_searchers(), which the
        # castle pass hands to shadow_overrides as `skip`, releasing him from
        # the very shadow that had been keeping him at his lord's elbow. The
        # lord's own bound attendant is teleport-then-stage now, like the
        # morning greet above: he is already there. So the truth to assert is
        # the staged BEAT, not a search note.
        _beat = rows(conn,
                     "MATCH (e:EventNode) WHERE e.template_key = "
                     "'approach_beat' AND e.subject_id = $s AND "
                     "e.state = 'scheduled' RETURN e.detail", {"s": pg})
        # Pick the INTRODUCTION's beat by its flag, not by position. The page
        # may still have the morning greet's beat standing from section 8, and
        # a positional [0] silently asserted against "there is water for
        # washing" instead of the hello.
        _det = {}
        for (_d,) in _beat:
            _cand = json.loads(_d or "{}")
            if (_cand.get("flags") or {}).get("valet_intro"):
                _det = _cand
                break
        s_open = (_det.get("opening") or "").lower()
        # "your page" OR "your handmaid": the post follows the ruler's gender
        # (a countess is attended by a handmaid), and pinning one of the two
        # made this assertion a fact about the probe world rather than a fact
        # about the code.
        # The words are the model's now (bf1104c, report 165545: the canned
        # "God save you" broke a pagan house): the beat carries no opening of
        # its own and the opening writer is asked with the post as its reason.
        check("intro: he comes to the lord, the words left to the writer",
              locations.get(pg) == R0 and not s_open
              and "wake {sir} of a morning" in ve.INTRO_LINE)
        check("intro: the beat rides the routine flags",
              (_det.get("flags") or {}).get("valet_intro") is True
              and (_det.get("flags") or {}).get("valet_routine") is True)
        blob = ve._load(conn)
        check("intro: staging is remembered, not burned",
              int(blob.get("intro_staged") or 0) == int(now)
              and not blob.get("intro_done"))
        check("intro: no re-stage inside the retry window",
              ve.intro_pass(conn, [], now + 10) is False)
        ie._notes.clear()
        check("intro: a fizzled hunt tries again after the window",
              ve.intro_pass(conn, [], now + ve.INTRO_RETRY_MIN + 1) is True)
        # A hello that DIED — beat gone stale, hunt gone — self-heals INSIDE
        # the window (the new-game slideshow outlives the beat's real-time
        # TTL; ninety further minutes of silence on top is the bug).
        ie._notes.clear()
        ie._live_approaches.clear()
        conn.execute(
            "MATCH (e:EventNode) WHERE e.template_key = 'approach_beat' "
            "AND e.subject_id = $s AND e.state = 'scheduled' "
            "SET e.state = 'stale'", {"s": pg})
        check("intro: a dead hello restages inside the window",
              ve.intro_pass(conn, [], now + ve.INTRO_RETRY_MIN + 5) is True)
        check("intro: and the fresh hello holds the window again",
              ve.intro_pass(conn, [], now + ve.INTRO_RETRY_MIN + 10) is False)
        ve.mark_intro_done(conn)
        check("intro: delivered means never again",
              ve.intro_pass(conn, [], now + 5000) is False)
        check("intro: the state wears the flag",
              ve.page_state()["intro_done"] is True)
        ve.dev_valet_intro(ve.IntroBody(done=False))
        check("intro: the dev knob re-arms it",
              ve.page_state()["intro_done"] is False)
        ve.mark_intro_done(conn)

        # --- 10. THE HONORIFIC ------------------------------------------------------
        g0 = rows(conn, "MATCH (c:Character {id: $id}) RETURN c.gender",
                  {"id": pid})[0][0]
        exp0 = ("my lady" if str(g0 or "").lower().startswith("f")
                else "my lord")
        ve._HON["word"] = None
        check("honorific: follows the player's own gender",
              ve._honorific(conn) == exp0)
        flip = "Female" if exp0 == "my lord" else "Male"
        conn.execute("MATCH (c:Character {id: $id}) SET c.gender = $g",
                     {"id": pid, "g": flip})
        ve._HON["word"] = None
        check("honorific: flips with it",
              ve._honorific(conn) in ("my lord", "my lady")
              and ve._honorific(conn) != exp0)
        check("meals: the call is a fact, never words for his mouth",
              all("{sir}" not in f and not f.lower().startswith("my l")
                  for f in ve.MEAL_FACTS.values()))
        conn.execute("MATCH (c:Character {id: $id}) SET c.gender = $g",
                     {"id": pid, "g": g0})
        ve._HON["word"] = None

        # --- 11. ACCOSTS ------------------------------------------------------------
        class _Die:
            def __init__(self, v):
                self.v = v

            def random(self):
                return self.v

            def uniform(self, a, b):
                return (a + b) / 2.0

        ie._notes.clear()
        ie._live_approaches.clear()
        locations.clear()
        set_clock(conn, 10 * 60)
        now = de.now_abs(conn)
        locations[pid] = R0
        # T1 is the lowest cid in the roster; in some worlds that is a bound
        # attendant (a page or handmaid in service), and the accost lane
        # skips the bound BY DESIGN - they have their own lanes. Pick the
        # first soul who is nobody's attendant, or the strike fails for a
        # reason that has nothing to do with the die.
        _bound_acc = set(ve.serves_pairs(conn).keys())
        acc = next((m["cid"] for m in cands if m["cid"] not in _bound_acc),
                   T1["cid"])
        acc_name = rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                        {"id": acc})[0][0]
        # Staff never accost (they have their own lanes), and T1 is simply
        # the lowest cid in the roster - in some worlds that is a servant, and
        # the strike then fails for a reason that has nothing to do with the
        # die. Make the soul a noble for this section so station cannot
        # silence him.
        conn.execute("MATCH (c:Character {id: $id}) SET "
                     "c.is_placeholder = false, c.is_noble = true, "
                     "c.visible_traits = ['Gregarious']", {"id": acc})
        locations[acc] = R0
        roster = [{"cid": acc, "name": acc_name, "role_key": None}]
        ie._live_approaches.clear()   # an empty court: the accost stages freely
        res = ie.accost_on_entry(conn, fort, R0, pid, locations, roster, now,
                                 rng=_Die(0.0))
        check("accost: a sociable soul strikes up a word",
              bool(res) and res["cid"] == acc)
        beats = rows(conn, "MATCH (e:EventNode) WHERE e.template_key = "
                           "'approach_beat' AND e.subject_id = $s AND "
                           "e.state = 'scheduled' RETURN e.detail", {"s": acc})
        det = json.loads(beats[-1][0]) if beats else {}
        # NO CANNED GREETING (souls-who-speak, 2026-09-06). The five
        # ACCOST_OPENERS were the most-heard sentences in the world; the beat
        # now stages MUTE and the opener writer delivers her words late, so
        # what this pins is the ABSENCE of speech in the detail.
        check("accost: the beat is flagged and carries no canned greeting",
              (det.get("flags") or {}).get("accost") is True
              and not det.get("opening"))
        # ...and the words are OWED - to her own first turn (PLAN_opener, 11-30): the
        # beat carries her reason into the talk, and no late line is written for her.
        check("accost: her first word is owed to her own turn (a why, no written line)",
              bool(det.get("why")) and "opening_line" not in (ie._notes.get(acc) or {}))
        check("accost: the die can say no",
              ie.accost_on_entry(conn, fort, R0, pid, locations, roster,
                                 now + 60, rng=_Die(0.999)) is None)
        check("accost: a hidden sneak rings no greeting",
              ie.accost_on_entry(conn, fort, R0, pid, locations, roster,
                                 now + 60, rng=_Die(0.0),
                                 hidden_fn=lambda *_a: True) is None)
        check("accost: the bound page never accosts",
              ie.accost_on_entry(conn, fort, R0, pid, locations,
                                 [{"cid": pg, "name": "the page",
                                   "role_key": "page"}],
                                 now + 60, rng=_Die(0.0)) is None)
        check("accost: temperament tilts the die",
              ie._accost_weight(["Gregarious"], True)
              > ie._accost_weight([], True)
              > ie._accost_weight(["Shy"], False))

        # --- 12. FIRST PAINT ---------------------------------------------------------
        import portrait_engine as pe
        _mp, _ip, _me = pe.may_paint, pe.is_painted, pe.machine_enabled
        pe.may_paint = lambda *_a: True
        pe.machine_enabled = lambda refresh=False: True
        try:
            pe.is_painted = lambda cid: False
            check("paint: a first paint bumps no seed and archives nothing",
                  pe.reroll(conn, "probe_cid_x") is True
                  and "probe_cid_x" not in pe._load_rerolls(conn)
                  and "probe_cid_x" in pe._load_queue(conn))
            pe.is_painted = lambda cid: True
            check("paint: a true reroll still bumps the seed",
                  pe.reroll(conn, "probe_cid_x") is True
                  and pe._load_rerolls(conn).get("probe_cid_x") == 1)
        finally:
            pe.may_paint, pe.is_painted, pe.machine_enabled = _mp, _ip, _me

        # --- 13. THE TRAIT FLOOR ---------------------------------------------------
        import datetime as dt
        from db.generator import top_up_thin_traits, trait_floor
        v1, h1, t1 = trait_floor([""], [], "Testling", 13, "Male",
                                 dt.date(1066, 1, 1), "salt-a")
        check("traits: junk entries sanitized and topped to a floor",
              t1 and len(v1) >= 2 and all(str(t).strip() for t in v1))
        v2, h2, t2 = trait_floor(["Brave"], [], "Testling", 13, "Male",
                                 dt.date(1066, 1, 1), "salt-a")
        check("traits: canon survives the top-up",
              t2 and "Brave" in v2 and len(v2) >= 2)
        v3, h3, t3 = trait_floor(["Brave", "Kind"], ["Deceitful"],
                                 "T", 30, "Female", dt.date(1066, 1, 1), "s")
        check("traits: a full sheet is untouched",
              t3 is False and v3 == ["Brave", "Kind"])
        va = trait_floor([], [], "Testling", 13, "Male",
                         dt.date(1066, 1, 1), "salt-b")[0]
        vb = trait_floor([], [], "Testling", 13, "Male",
                         dt.date(1066, 1, 1), "salt-b")[0]
        check("traits: the roll is deterministic per soul", va == vb)
        conn.execute("MATCH (c:Character {id: $id}) SET "
                     "c.is_placeholder = false, c.visible_traits = [''], "
                     "c.hidden_traits = []", {"id": acc})
        check("traits: the doctor heals a half-baked soul",
              top_up_thin_traits(conn, acc) is True)
        rowt = rows(conn, "MATCH (c:Character {id: $id}) RETURN "
                          "c.visible_traits, c.values", {"id": acc})[0]
        check("traits: healed means whole (traits AND values)",
              len([t for t in (rowt[0] or []) if str(t).strip()]) >= 2
              and bool(rowt[1]))
        check("traits: a whole soul is left alone",
              top_up_thin_traits(conn, acc) is False)

        # --- 14. PALLET CLEARANCE ----------------------------------------------------
        import math as _math
        conn.execute("MATCH (r:LocationNode {id: $r})-[:CONTAINS]->"
                     "(a:LocationNode) WHERE a.type = 'AssetPoint' AND "
                     "a.name = 'Straw Pallet' DETACH DELETE a", {"r": R1})
        for s in range(3):
            ve._mint_pallet(conn, R1, s)
        spots_p = rows(conn, "MATCH (r:LocationNode {id: $r})-[:CONTAINS]->"
                             "(a:LocationNode) WHERE a.type = 'AssetPoint' "
                             "AND a.name = 'Straw Pallet' "
                             "RETURN a.local_x, a.local_y", {"r": R1})
        check("pallets: siblings stand clear of one another",
              len(spots_p) == 3 and all(
                  _math.hypot(spots_p[i][0] - spots_p[j][0],
                              spots_p[i][1] - spots_p[j][1]) >= 0.54
                  for i in range(3) for j in range(i + 1, 3)))

        # --- 15. THE SERVING AGE ------------------------------------------------------
        from db.household_generator import (
            ROLE_CATALOG, _matches_role, ensure_attendant_age_floor)
        from db.placeholder_generator import generate_dob
        check("age: body service floors at eleven by design",
              ROLE_CATALOG["page"]["age"][0] == 11
              and ROLE_CATALOG["handmaid"]["age"][0] == 11)
        hm_spec = ROLE_CATALOG["handmaid"]
        check("age: the hiring matcher refuses a ten-year-old",
              _matches_role({"age": 10, "gender": "Female"}, hm_spec) is False
              and _matches_role({"age": 11, "gender": "Female"}, hm_spec)
              is True)
        check("age: adult roles keep their two-year stretch",
              _matches_role({"age": 28, "gender": "Male"},
                            ROLE_CATALOG["steward"]) is True)
        def _age_at(d, ref):
            return ref.year - d.year - ((ref.month, ref.day)
                                        < (d.month, d.day))

        mid = dt.date(1066, 6, 15)
        check("age: a rolled age HOLDS whatever the birthday",
              all(_age_at(generate_dob(12, mid), mid) == 12
                  for _ in range(40)))
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.dob = $d",
            {"id": pg, "d": dt.date(1057, 12, 1)})   # reads as 8-9 in 1066
        healed_n = ensure_attendant_age_floor(conn)
        row_age = rows(conn, "MATCH (c:Character {id: $id}) RETURN c.dob",
                       {"id": pg})[0][0]
        gd_row = rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        new_age = gd_row.year - row_age.year - (
            (gd_row.month, gd_row.day) < (row_age.month, row_age.day))
        check("age: old saves age their young attendants up to the floor",
              healed_n >= 1 and new_age >= 11)
        check("age: the floor is idempotent",
              ensure_attendant_age_floor(conn) == 0)
    finally:
        close_world(db, conn)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
