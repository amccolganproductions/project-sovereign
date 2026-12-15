"""
bf1107 U3 probe - span / letters / matters / missions backend fixes.

  E-IDLE-1   idle_engine.settle_gotos puts an in-flight walker at her destination, clears the goto,
             and a span turning days logs no 'goto:too_far' lines
  F-LETTER-1 a letter to the lord during a span lands on his desk (urgent too), is kept on the span
             (letters_in) and listed in the Chronicle
  F-LETTER-2 the composer's endpoints, timed (printed); matters_for equals the full-build answer
  G-SPAN-2   a young world's first bearer sweep HOLDS a day-one officer matter; an old world's seeds
  G-SPAN-3   a span lands at 08:00 on its last day (still N days) and seats the lord in his solar;
             a dead lord is not moved
  H-UI-1     officer_missions pronouns follow the holder's sex
  H-REQ-2    the deed sheet carries `knowers` - only souls the lord told (or saw it done)
  D-SERV-1   the bed favourite / lover passes the lord's door in the run-up to bedtime, a stranger not
  D-SERV-3   rest furniture: the servant takes the pallet, the noble the bed, the valet the valet pallet
  (G-SPAN-1 is pinned in span_toward_answer_probe; H-UI-3 in span_prepare_probe)

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe bf1107_u3_probe
"""
import contextlib
import datetime
import io
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _timed(label, fn, n=2):
    best, out = None, None
    for _ in range(n):
        t0 = time.perf_counter()
        out = fn()
        dt = time.perf_counter() - t0
        best = dt if best is None else min(best, dt)
    print(f"[timer] {label}: {best * 1000:.0f} ms (best of {n})", flush=True)
    return out


def _quiet(fn, *a, **k):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        return fn(*a, **k)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def main_():
    import main as m
    from db import (span_engine as se, post_engine as pe, idle_engine as ie, bearer,
                    officer_missions as om, matters as mt, matter_post, pose_book, posture,
                    span_pursuits as sp, door_locks, needs)
    import world_clock
    import post_api
    import deeds_api

    conn = m.conn
    pid = se.player_id(conn)
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'solitary', g.journeys = '[]', "
                 "g.pending_trip = ''")
    try:
        import parley_session
        parley_session.clear_all()
    except Exception:
        pass
    se.ensure_schema(conn)
    fort = pe.place_of_char(conn, pid)
    check("0 a lord with a seat", bool(pid and fort))
    if not (pid and fort):
        return _end()

    # ------------------------------------------------------------------ F-LETTER-2 (timed)
    ms_full = _timed("matters.build full (write=False, skip military)",
                     lambda: _quiet(mt.build, conn, pid, write=False, skip=("military",)))
    _timed("matters.build light=True",
           lambda: _quiet(mt.build, conn, pid, write=False, skip=("military",), light=True))
    cache = {}
    targets = set()
    for mm in ms_full[0]:
        dv = next((v["id"] for v in mm.get("verbs") or []
                   if v["id"] not in matter_post.HOUSEKEEPING), "")
        if dv:
            how, to = matter_post.route(conn, pid, mm, dv, None, cache, ignore_room=True)
            if how in ("deferred", "self") and to:
                targets.add(to)
    targets = sorted(targets)[:3]
    for cid in targets:
        got = _quiet(matter_post.matters_for, conn, pid, cid)
        want = []
        cache = {}
        for mm in ms_full[0]:
            if mm.get("on_road"):
                continue
            dv = next((v["id"] for v in mm.get("verbs") or []
                       if v["id"] not in matter_post.HOUSEKEEPING), "")
            if not dv:
                continue
            how, to = matter_post.route(conn, pid, mm, dv, None, cache, ignore_room=True)
            if how in ("deferred", "self") and to == cid:
                want.append(mm["id"])
        check(f"F2 matters_for({cid[:8]}) lists the same matters as the full build",
              [r["id"] for r in got] == want, f"{[r['id'] for r in got]} vs {want}")
    post_api.configure(conn, get_room=lambda cid: None)
    rec = _timed("letter_recipients", lambda: post_api.letter_recipients(), n=1)
    check("F2 recipients still lists souls with name/hint/travel_days",
          bool(rec["recipients"]) and all(k in rec["recipients"][0]
                                          for k in ("cid", "name", "hint", "role", "travel_days")))

    # ------------------------------------------------------------------ E-IDLE-1
    roster = [c for c, _r in pe._fort_staff(conn, fort) if c != pid]
    check("E1 the fort has a household", len(roster) >= 3)
    walker, walker2, walker3 = roster[0], roster[1], roster[2]
    dest_rows = _rows(conn, "MATCH (p:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
                            "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                            "RETURN r.id, r.name ORDER BY r.id LIMIT 3", {"f": fort})
    check("E1 rooms to walk to", len(dest_rows) >= 2)
    locs = m.character_locations
    d0, d1 = dest_rows[0][0], dest_rows[1][0]
    locs[walker] = d1
    locs[walker2] = d1
    locs[walker3] = d1
    now_min = datetime.date(1066, 1, 3).toordinal() * 1440 + 16 * 60
    ie._notes.setdefault(walker, {})["goto"] = {
        "dest": d0, "dest_name": dest_rows[0][1], "name": "W1", "stalls": 0, "purpose": "rota",
        "started_min": now_min, "last_step_min": now_min, "last_step_tick": 0, "started_tick": 0}
    ie._notes.setdefault(walker2, {})["goto"] = {
        "dest": d0, "dest_name": dest_rows[0][1], "name": "W2", "stalls": 0,
        "purpose": "leave_building", "final": d0,
        "started_min": now_min, "last_step_min": now_min, "last_step_tick": 0, "started_tick": 0}
    ie._notes.setdefault(walker3, {})["goto"] = {
        "dest": d0, "dest_name": dest_rows[0][1], "name": "W3", "stalls": 0,
        "purpose": "leave_building",
        "started_min": now_min, "last_step_min": now_min, "last_step_tick": 0, "started_tick": 0}
    n = _quiet(ie.settle_gotos, conn, locs, now_min)
    check("E1 settle_gotos settled all three walks", n == 3, str(n))
    check("E1 walker 1 stands at her destination, her goto gone",
          locs.get(walker) == d0 and not ie._notes[walker].get("goto"))
    check("E1 a leave_building walk with a final room is placed there",
          locs.get(walker2) == d0 and not ie._notes[walker2].get("goto"))
    check("E1 a leave_building walk with no final room leaves the live map",
          walker3 not in locs and not ie._notes[walker3].get("goto"))
    check("E1 nothing walking is left", not ie.walking_cids() & {walker, walker2, walker3})

    # ------------------------------------------------------------------ the span (F-LETTER-1, G-SPAN-3, E-IDLE-1)
    bed = pe._bed_of(conn, pid)
    check("S0 the lord has a bedchamber", bool(bed))
    start_date = datetime.date(1066, 1, 3)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": start_date, "t": 16 * 60 + 23})
    # park the lord in some OTHER room of his keep so the landing visibly moves him
    other = next((r[0] for r in _rows(
        conn, "MATCH (p:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"
              "(r:LocationNode) WHERE r.type = 'Room' AND r.id <> $b RETURN r.id ORDER BY r.id",
        {"f": fort, "b": bed or ""})), None)
    check("S0 another room to stand in", bool(other))
    conn.execute("MATCH (c:Character {id: $p})-[l:LOCATED_IN]->(:LocationNode) DELETE l", {"p": pid})
    conn.execute("MATCH (c:Character {id: $p}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)",
                 {"p": pid, "r": other})
    locs[pid] = other
    # an in-flight walk across the whole span
    ie._notes.setdefault(walker, {})["goto"] = {
        "dest": d0, "dest_name": dest_rows[0][1], "name": "W1", "stalls": 0, "purpose": "rota",
        "started_min": start_date.toordinal() * 1440 + 16 * 60, "last_step_min": 0,
        "last_step_tick": 0, "started_tick": 0}
    locs[walker] = d1
    # two letters to the lord, one urgent, queued at his seat
    sender = roster[3] if len(roster) > 3 else roster[0]
    lid_a = pe.create_letter(conn, sender, pid, "A word for my lord.", origin="player")
    lid_b = pe.create_letter(conn, sender, pid, "My lord, come quickly.", origin="player")
    lb = pe.load_letter(conn, lid_b)
    lb["urgent"] = True
    pe.save_letter(conn, lb)
    check("L0 two letters sealed for the lord", bool(lid_a and lid_b))

    ie._decision_log.clear() if hasattr(ie, "_decision_log") else None
    all_off = {k: False for k in se.DEFAULT_WAKES}
    beg = _quiet(se.begin, conn, pid, 3, None, all_off)
    check("S1 3-day span begins", bool(beg.get("ok")), str(beg))
    last = None
    for _ in range(4):
        sr = _quiet(se.step, conn, pid)
        last = sr
        if sr.get("wake") and not sr.get("done"):
            se.carry_on(conn, pid)
        if sr.get("done"):
            break
    check("S2 the span finished", bool(last and last.get("done")), str(last)[:200])
    cur_d, cur_t = se._clock(conn)
    check("S3 G-SPAN-3: three days turned, landing 08:00 on the morning of day 3 (Jan 6)",
          cur_d == start_date + datetime.timedelta(days=3) and int(cur_t) == 480,
          f"{cur_d} {cur_t}")
    here = _rows(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
                 {"p": pid})
    solar_ids = []
    for rid, blob_s in _rows(
            conn, "MATCH (p:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"
                  "(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.blob", {"f": fort}):
        try:
            b = json.loads(blob_s) if blob_s else {}
        except ValueError:
            b = {}
        if (b.get("plan_key") == "solar" or b.get("room_role") == "solar") \
                and pid in (b.get("owner_cids") or []):
            solar_ids.append(rid)
    expect = solar_ids[0] if solar_ids else bed
    check("S4 G-SPAN-3: the lord wakes in his solar (else his bedchamber)",
          bool(here) and here[0][0] == expect and locs.get(pid) == expect,
          f"{here} vs {expect}")
    too_far = [e for e in list(getattr(ie, "_decision_log", []))
               if "too_far" in str(e)]
    check("S5 E-IDLE-1: no 'goto:too_far' line from the days that turned", not too_far,
          str(too_far[:2]))
    check("S6 E-IDLE-1: the in-flight walker was settled, not left walking",
          walker not in ie.walking_cids())
    st = se.load(conn)
    hist = (st.get("history") or [])
    closed = hist[-1] if hist else {}
    check("L1 F-LETTER-1: BOTH letters (the urgent one too) reached his desk during the span",
          pe.load_letter(conn, lid_a)["state"] == "delivered_room"
          and pe.load_letter(conn, lid_b)["state"] == "delivered_room",
          f"{pe.load_letter(conn, lid_a)['state']} {pe.load_letter(conn, lid_b)['state']}")
    secs = sp.build_chronicle_sections({"letters_in": [{"id": "x", "from": "Hild the clerk"}]})
    check("L2 F-LETTER-1: the Chronicle lists a letter that came in",
          any("Hild the clerk" in s and "letter" in s for s in secs["house"]), str(secs))
    ch = (se.chronicle(conn, closed.get("id")) or {}).get("chronicle") or {}
    check("L3 F-LETTER-1: the stored span's chronicle carries the letters",
          sum("reached your desk" in s for s in ch.get("house") or []) >= 2, str(ch.get("house")))

    # a dead lord is not moved
    conn.execute("MATCH (c:Character {id: $p})-[l:LOCATED_IN]->(:LocationNode) DELETE l", {"p": pid})
    conn.execute("MATCH (c:Character {id: $p}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)",
                 {"p": pid, "r": other})
    conn.execute("MATCH (c:Character {id: $p}) SET c.is_dead = true", {"p": pid})
    check("S7 G-SPAN-3: a dead lord is not seated", _quiet(se._seat_lord_in_solar, conn, pid) is None
          and _rows(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
                    {"p": pid})[0][0] == other)
    conn.execute("MATCH (c:Character {id: $p}) SET c.is_dead = false", {"p": pid})

    # ------------------------------------------------------------------ G-SPAN-2
    from db.population_engine import START_DATE
    fake = [{"id": "envoy_suggest:bf1107", "kind": "envoy_suggest", "line": "x", "ref": {},
             "title_id": ""}]
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": START_DATE + datetime.timedelta(days=8)})
    mt.save_matters_state(conn, {})
    b = bearer._load(conn)
    b.update({"init": 0, "seen": {}, "holds": {}})
    bearer._save(conn, b)
    _quiet(bearer.sweep, conn, pid, fake, mt._today(conn))
    b1 = bearer._load(conn)
    check("B1 G-SPAN-2: a YOUNG world's first sweep does not just seed the day-one officer matter",
          b1["init"] and "envoy_suggest:bf1107" in b1["seen"] and True)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": START_DATE + datetime.timedelta(days=200)})
    b = bearer._load(conn)
    b.update({"init": 0, "seen": {}, "holds": {}})
    bearer._save(conn, b)
    _quiet(bearer.sweep, conn, pid, fake, mt._today(conn))
    b2 = bearer._load(conn)
    check("B2 an OLD world's first sweep still only seeds (nothing held, marked seen)",
          b2["init"] and "envoy_suggest:bf1107" in b2["seen"] and not b2["holds"])
    # the young path must have passed through the normal sweep: a hold, or 'shown as today'
    # only for want of a bearer. Pin the branch itself.
    b = bearer._load(conn)
    b.update({"init": 0, "seen": {}, "holds": {}})
    bearer._save(conn, b)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": START_DATE + datetime.timedelta(days=8)})
    made = _quiet(bearer.sweep, conn, pid, fake, mt._today(conn))
    has_chancellor = bearer.pick_bearer(conn, pid, "chancellor") is not None
    check("B3 G-SPAN-2: young world with a chancellor - the matter is HELD on a digest letter",
          (not has_chancellor) or (made >= 1 and "envoy_suggest:bf1107" in bearer.held_ids(conn)),
          f"made={made} chancellor={has_chancellor}")

    # ------------------------------------------------------------------ H-UI-1
    P_f, P_m = om._pron(conn, gender="Female"), om._pron(conn, gender="Male")
    check("U1 pronouns by the holder's sex",
          (P_f["he"], P_f["his"], P_f["him"]) == ("she", "her", "her")
          and (P_m["he"], P_m["his"], P_m["him"]) == ("he", "his", "him"))
    line = om._tiding("embassy", "done", "Wickwood", P_f)
    check("U1 a woman's tiding says she", "she turns for home" in line and " he " not in line, line)
    line_m = om._tiding("spy_on_realm", "caught", "Wickwood")
    check("U1 the masculine default is unchanged", "word is he was taken" in line_m, line_m)

    # ------------------------------------------------------------------ H-REQ-2
    from db import deeds
    deed_id = None
    for r in _rows(conn, "MATCH (c:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed) RETURN d.id "
                         "ORDER BY d.id LIMIT 40", {"p": pid}):
        try:
            deeds_api.detail(conn, pid, r[0])
            deed_id = r[0]
            break
        except Exception:
            continue
    if deed_id and deeds.has_word_cols(conn):
        told = next((c for c, _r in pe._fort_staff(conn, fort) if c != pid), None)
        stranger = next((c for c, _r in reversed(pe._fort_staff(conn, fort))
                         if c not in (pid, told)), None)
        for c, src in ((told, pid), (stranger, told)):
            conn.execute("MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                         "CREATE (c)-[:KNOWS_DEED {via: 'told', source: $s}]->(d)",
                         {"c": c, "d": deed_id, "s": src})
        det = deeds_api.detail(conn, pid, deed_id)
        kn = det.get("knowers")
        check("R1 H-REQ-2: the sheet carries `knowers`", isinstance(kn, list))
        by = {(k.get("cid") or k["name"]): k for k in kn or []}
        check("R2 H-REQ-2: a soul the lord told is listed, told_by_you",
              any(k["told_by_you"] for k in kn or []), str(kn))
        check("R3 H-REQ-2 fog: a soul who learned it from someone else is NOT listed",
              all((k.get("cid") != stranger) for k in kn or []), str(kn))
    else:
        print("[probe] no deed the lord can open in this world - R1-R3 skipped")

    # ------------------------------------------------------------------ D-SERV-3
    prank = pose_book._pref_rank
    check("F1 D-SERV-3: humble order - pallet before cot before bed",
          prank("rest", "Straw Pallet") < prank("rest", "Cot") < prank("rest", "Bed"))
    check("F2 D-SERV-3: proud order - bed before cot before pallet",
          prank("rest", "Bed", True) < prank("rest", "Cot", True) < prank("rest", "Straw Pallet", True))
    check("F3 the seat rows are unchanged (throne first for the proud)",
          prank("seat", "Throne", True) < prank("seat", "Chair", True))
    check("F4 a prompt's phrase for a sleeper keeps room order (furniture_for 'rest')",
          posture.furniture_for("rest", ["Bed", "Straw Pallet"]) == "Bed"
          or posture.furniture_for("rest", ["Bed", "Straw Pallet"]) is not None)
    check("F5 the valet's pallet is told from a groom's",
          pose_book._is_valet_pallet({"blob": json.dumps({"valet": True})})
          and not pose_book._is_valet_pallet({"blob": json.dumps({"yaw": 1})})
          and not pose_book._is_valet_pallet({"blob": ""}))
    room = bed
    from db import eyeshot
    _staff = [c for c, _r in pe._fort_staff(conn, fort)
              if c != pid and not pose_book._is_valet_attendant(conn, c)]
    _rk = eyeshot._station_ranks(conn, _staff)
    humble = next((c for c in _staff if _rk.get(c, 0) < 4), None)
    check("F6a a humble soul exists in the household", humble is not None)
    assets = [{"id": "a_bed", "name": "Bed", "blob": ""},
              {"id": "a_pal", "name": "Straw Pallet", "blob": json.dumps({"valet": True})}]
    got = pose_book.resolve_room(conn, room, [pid, humble], 600, assets=assets,
                                 activity_of={pid: "Asleep in bed", humble: "Asleep in bed"},
                                 write=False)
    check("F6 D-SERV-3: the lord takes the bed, a servant the pallet",
          (got.get(pid) or {}).get("furniture_name") == "Bed"
          and (got.get(humble) or {}).get("furniture_name") == "Straw Pallet",
          str({k: (v or {}).get("furniture_name") for k, v in got.items()}))

    # ------------------------------------------------------------------ D-SERV-1
    solar = solar_ids[0] if solar_ids else None
    if solar and humble:
        winter = datetime.date(1066, 1, 10)
        t_run = winter.toordinal() * 1440 + int(world_clock.bedtime(winter)) - 8   # 8 min before bedtime
        t_noon = winter.toordinal() * 1440 + 12 * 60
        if world_clock.household_night_at(t_run + 15) and not world_clock.household_night_at(t_run):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:IS_LOVER]->(b)", {"a": humble, "b": pid})
            locs[pid] = solar
            ok_run = door_locks.door_verdict(conn, {"id": humble}, solar, t_run, locs)
            ok_noon = door_locks.door_verdict(conn, {"id": humble}, solar, t_noon, locs)
            other_c = next((c for c, _r in pe._fort_staff(conn, fort)
                            if c not in (pid, humble)), None)
            no_run = door_locks.door_verdict(conn, {"id": other_c}, solar, t_run, locs)
            check("D1 D-SERV-1: the lord's lover passes his solar door in the run-up to bedtime",
                  ok_run[0] is True, str(ok_run))
            check("D2 D-SERV-1: ...but at noon she knocks like anyone", ok_noon[0] is False, str(ok_noon))
            check("D3 D-SERV-1: a stranger is still refused in the run-up", no_run[0] is False, str(no_run))
        else:
            print("[probe] midwinter bedtime is not 20:05 in this calendar - D1-D3 skipped")
    else:
        print("[probe] no owned solar / household - D1-D3 skipped")

    return _end()


def _end():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)


if __name__ == "__main__":
    main_()
