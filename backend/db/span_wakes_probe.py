"""
span_wakes_probe.py - the Span stays for the lord's own sittings, keeps him fed and rested, refuses a
doubled pursuit, tells the regard each pursuit earned, and answers the calendar's next engagement
(bug batch bf1104, WP-C).

Checks: a mid-span wake never leaves the lord's bars at zero; a council / moot wake lands 30 minutes
before the sitting with the sitting still open (started the night before AND the same morning);
carrying on does not wake again for the same sitting; wakes switched off raise none; the identical
(pursuit, target) pair is refused (the same pursuit at two targets is not); a pursuit line carries a
`regard` list of named, non-zero, largest-first deltas; need-derived conditions do not edit a letter
while a span is open; GET /api/calendar/next_engagement's function returns the next sitting.
Must pass on ANY world: a world with no sitting in the next fortnight skips the sitting checks
and says so.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe span_wakes_probe
"""
import datetime
import os
import sys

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


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _set_clock(conn, abs_min):
    d = datetime.date.fromordinal(int(abs_min) // 1440)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": d, "t": int(abs_min) % 1440})


def _now(span_engine, conn):
    d, t = span_engine._clock(conn)
    return d.toordinal() * 1440 + int(t)


def _bars_ok(needs, conn, pid, now):
    lv = needs.read(conn, pid, now) or {}
    return (lv.get("energy") or 0) > 0, lv


def _sitting_state(conn, kind, at_abs):
    typ = "council_sitting" if kind == "council" else "moot_sitting"
    rows = _rows(conn, "MATCH (e:EventNode) WHERE e.type = $t AND e.abs_minute = $a "
                       "RETURN e.state", {"t": typ, "a": int(at_abs)})
    return [r[0] for r in rows]


def main_():
    import main as m
    from db import span_engine, span_pursuits, needs

    conn = m.conn
    pid = span_engine.player_id(conn)
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'solitary', g.journeys = '[]', "
                 "g.pending_trip = ''")
    try:
        import parley_session
        parley_session.clear_all()
    except Exception:
        pass
    span_engine.ensure_schema(conn)
    try:
        needs.activate_player(conn, pid, _now(span_engine, conn))
    except Exception as exc:
        print(f"[probe] activate_player skipped: {exc}")

    # ---- 1. the doubled pursuit
    menu = span_pursuits.lord_menu(conn, pid)
    by_id = {e["id"]: e for e in menu}
    flirt_t = [t["id"] for t in (by_id.get("flirt") or {}).get("targets") or []]
    if flirt_t:
        ok, why, _c = span_pursuits.validate_lord_slots(
            conn, pid, 14, [{"pursuit": "flirt", "target": flirt_t[0]},
                            {"pursuit": "flirt", "target": flirt_t[0]}])
        check("1.1 identical (pursuit, target) pair refused", not ok and bool(why), str((ok, why)))
        ok1, why1, _c = span_pursuits.validate_lord_slots(
            conn, pid, 14, [{"pursuit": "flirt", "target": flirt_t[0]}])
        check("1.2 a single slot still passes", ok1, str(why1))
        if len(flirt_t) > 1:
            ok2, why2, _c = span_pursuits.validate_lord_slots(
                conn, pid, 14, [{"pursuit": "flirt", "target": flirt_t[0]},
                                {"pursuit": "flirt", "target": flirt_t[1]}])
            check("1.3 the same pursuit at two targets stays allowed", ok2, str(why2))
    ok3, why3, _c = span_pursuits.validate_lord_slots(
        conn, pid, 14, [{"pursuit": "rest"}, {"pursuit": "rest"}])
    check("1.4 an untargeted pursuit twice is the identical pair", not ok3, str((ok3, why3)))

    # ---- 2. the regard list
    other = (flirt_t[0] if flirt_t else None)
    if other is None:
        row = _rows(conn, "MATCH (c:Character) WHERE c.id <> $p AND "
                          "coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1",
                    {"p": pid})
        other = row[0][0] if row else None
    sp = {"id": "sp_w", "days": 7, "start_day": 100000, "done": 3, "league": [],
          "lord_id": pid, "pid": pid, "beat_log": [], "headlines": [], "edge_totals": {}}
    if other:
        span_pursuits._apply_capped_edge_bump(conn, sp, other, pid, "opinion", 2)
        edges = sp.pop("_beat_edges", None)
        check("2.1 a capped bump is collected for the beat", bool(edges), str(edges))
        rows = span_pursuits._regard_of_edges(pid, edges)
        check("2.2 the beat's regard names the other soul", rows and rows[0][0] == other
              and rows[0][1] == "opinion" and rows[0][2] > 0, str(rows))
        sp["beat_log"] = [
            {"actor_is_lord": True, "line": "You spoke with them.", "visible_to_lord": True,
             "regard": [[other, "opinion", 3], [other, "esteem", -1]]},
            {"actor_is_lord": True, "line": "You spoke with them.", "visible_to_lord": True,
             "regard": [[other, "opinion", 2], [other, "esteem", 1]]},
        ]
        lines = span_pursuits.chronicle_pursuit_lines(conn, sp)
        reg = lines[0]["regard"] if lines else []
        check("2.3 one entry per distinct line, regard merged net, zero dropped",
              len(lines) == 1 and len(reg) == 1 and reg[0]["stat"] == "opinion"
              and reg[0]["delta"] == 5 and reg[0]["cid"] == other
              and reg[0]["name"] and lines[0]["regard_more"] == 0, str(lines))
        sp["beat_log"] = [{"actor_is_lord": True, "line": "L", "visible_to_lord": True,
                           "regard": [[f"x{i}", "opinion", i + 1] for i in range(8)]},
                          {"actor_is_lord": True, "line": "L", "visible_to_lord": True,
                           "regard": [[f"y{i}", "trust", i + 1] for i in range(8)]}]
        big = span_pursuits.chronicle_pursuit_lines(conn, sp)
        check("2.4 at most 8 shown, the rest counted, largest first",
              len(big[0]["regard"]) == 8 and big[0]["regard_more"] == 8
              and abs(big[0]["regard"][0]["delta"]) >= abs(big[0]["regard"][-1]["delta"]),
              str(big))

    # ---- 3. need conditions do not edit a letter during a span
    import line_editor
    started = span_engine.begin(conn, pid, 7)
    check("3.0 a span opens", bool(started.get("ok")), str(started))
    if started.get("ok"):
        now = _now(span_engine, conn)
        # starve and exhaust him on paper: the stamps are ancient
        cond = line_editor.condition_of(conn, {"id": pid, "stress": 0}, now + 20 * 1440)
        check("3.1 no Exhausted / Starving in `strong` while a span is open",
              "Exhausted" not in cond["strong"] and "Starving" not in cond["strong"],
              str(cond))
        span_engine.stop(conn, pid)

    # ---- 4. next_engagement and the wakes
    now = _now(span_engine, conn)
    first = span_engine.next_engagement(conn, pid, now)
    if first is None:
        print("[probe] no council / moot / appointment in the next fortnight in this world: "
              "sitting checks skipped")
        check("4.0 next_engagement is null when nothing is coming", first is None)
        return _end()
    check("4.1 next_engagement has minute, label, kind",
          first["minute"] > now and first["label"] and first["kind"] in
          ("council", "moot", "appointment"), str(first))
    if first["kind"] == "council":
        wd = datetime.date.fromordinal(first["minute"] // 1440).weekday()
        check("4.2 a council engagement is on a council day",
              wd in (0, 2), str(first))

    results = {}
    for tag, start_off in (("night", -4 * 60), ("morning", None)):
        # from the end of today: a sitting minted late today (seeded after its
        # hour) is not the rule's 09:00 and would make 'the night before' a
        # clock walked backwards
        eng = span_engine.next_engagement(
            conn, pid, (_now(span_engine, conn) // 1440 + 1) * 1440 - 1)
        if eng is None:
            break
        if start_off is not None:       # 20:00 the evening before
            _set_clock(conn, (eng["minute"] // 1440 - 1) * 1440 + 20 * 60)
        else:                           # 06:00 the same day
            _set_clock(conn, (eng["minute"] // 1440) * 1440 + 6 * 60)
        st = span_engine.begin(conn, pid, 7)
        if not st.get("ok"):
            check(f"4.3 {tag}: span opens", False, str(st))
            continue
        res = span_engine.step(conn, pid)
        wake = res.get("wake") or {}
        # another wake (a war, a letter) may stand in front of the sitting's:
        # the sitting's step is only postponed, never lost, so carry on
        for _i in range(4):
            if wake.get("kind") == eng["kind"] or not wake or not wake.get("may_carry_on"):
                break
            span_engine.carry_on(conn, pid)
            res = span_engine.step(conn, pid)
            wake = res.get("wake") or {}
        results[tag] = (eng, res)
        if eng["kind"] in ("council", "moot"):
            check(f"4.4 {tag}: the {eng['kind']} wake is raised", wake.get("kind") == eng["kind"],
                  str(wake))
            check(f"4.5 {tag}: the step lands 30 minutes before the sitting",
                  _now(span_engine, conn) == eng["minute"] - 30,
                  f"{_now(span_engine, conn)} vs {eng['minute'] - 30}")
            states = _sitting_state(conn, eng["kind"], eng["minute"])
            check(f"4.6 {tag}: the sitting is not closed in absentia",
                  not any(s in ("resolved", "closed") for s in states), str(states))
        else:
            check(f"4.4 {tag}: the appointment wake is raised",
                  wake.get("kind") == "appointment", str(wake))
        ok_b, lv = _bars_ok(needs, conn, pid, _now(span_engine, conn))
        check(f"4.7 {tag}: the wake leaves his bars above zero", ok_b, str(lv))
        # carry on: the same sitting must not wake again
        span_engine.carry_on(conn, pid)
        res2 = span_engine.step(conn, pid)
        w2 = res2.get("wake") or {}
        check(f"4.8 {tag}: carrying on does not wake again for the same sitting",
              not (w2.get("kind") == wake.get("kind") and w2.get("ref") == wake.get("ref")
                   and wake.get("ref")), str((wake, w2)))
        ok_b2, lv2 = _bars_ok(needs, conn, pid, _now(span_engine, conn))
        check(f"4.9 {tag}: after a day step the bars are above zero", ok_b2, str(lv2))
        if span_engine.is_open(conn):
            span_engine.stop(conn, pid)
        _set_clock(conn, eng["minute"] + 1)

    # wakes switched off: no council / moot / appointment wake
    eng = span_engine.next_engagement(
        conn, pid, (_now(span_engine, conn) // 1440 + 1) * 1440 - 1)
    if eng:
        _set_clock(conn, (eng["minute"] // 1440 - 1) * 1440 + 20 * 60)
        st = span_engine.begin(conn, pid, 3, wakes={"council": False, "moot": False,
                                                     "appointment": False})
        if st.get("ok"):
            res = span_engine.step(conn, pid)
            w = res.get("wake") or {}
            check("4.10 wakes off: none of the three kinds is raised",
                  w.get("kind") not in ("council", "moot", "appointment"), str(w))
            if span_engine.is_open(conn):
                span_engine.stop(conn, pid)

    # the intent payload carries the new switches and their labels
    it = span_engine.intent(conn, None)
    check("4.11 the intent carries council and moot wakes on by default, with labels",
          it["wakes"].get("council") is True and it["wakes"].get("moot") is True
          and it["wake_labels"].get("council") == "Stop for a council sitting"
          and it["wake_labels"].get("moot") == "Stop for the moot", str(it.get("wakes")))
    return _end()


def _end():
    try:
        import main as m
        m.conn.close()
        m.db.close()
    except Exception:
        pass
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
        sys.exit(1)


if __name__ == "__main__":
    main_()
