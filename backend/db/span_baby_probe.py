"""
span_baby_probe.py - the lord's "try for a baby" and "be intimate" Span pursuits (user 11-05),
Fecund in play, and the player's act chance.

Checks: the target lists (spouse / lover / concubine; try_for_baby of the opposite sex only);
the first beat rolls at 0.20, every later at 0.15 (be_intimate: both /6); a 1-day span has one
roll, a 3-week span three; a conception stops the pair's rolling; no roll (and a stated reason)
for a wife already with child and one past bearing; a partner who dies skips the beat; the
conception record reaches the chronicle debug list; Fecund (either parent) raises the chance in
attempt_conception x FECUND_CONCEPTION_MULT and Sterile still wins; PLAYER_ACT_P is 0.25 (user 11-17); the
conception is carried under the 16 KB state cap.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe span_baby_probe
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


def main_():
    import main as m
    from db import lifecycle_engine as lc, span_engine, span_pursuits as sp, span_tables as st

    conn = m.conn
    pid = span_engine.player_id(conn)
    span_engine.ensure_schema(conn)
    fort = sp._lord_fort_id(conn, pid)
    souls = [c for c in sp._fort_souls(conn, fort) if c != pid]
    check("0.1 a fort with four souls", len(souls) >= 4, str(len(souls)))
    if len(souls) < 4:
        return _end()
    wife, lover, man, stranger = souls[:4]
    today = conn.execute("MATCH (g:GameState) RETURN g.current_date").get_next()[0]
    day = int(today.toordinal())

    def born(years):
        return datetime.date.fromordinal(day - 365 * years - 30)

    def setc(cid, gender=None, years=None, due="keep", dead=False, hidden=None):
        sets = ["c.is_placeholder = false", f"c.is_dead = {'true' if dead else 'false'}"]
        prm = {"id": cid}
        if gender is not None:
            sets.append("c.gender = $g")
            prm["g"] = gender
        if years is not None:
            sets.append("c.dob = $d")
            prm["d"] = born(years)
        if due is None:
            sets.append("c.pregnant_due = NULL")
        elif due != "keep":
            sets.append("c.pregnant_due = $due")
            prm["due"] = datetime.date.fromordinal(day + 200)
        if hidden is not None:
            sets.append("c.hidden_traits = $h")
            prm["h"] = hidden
        conn.execute("MATCH (c:Character {id: $id}) SET " + ", ".join(sets), prm)

    def rel(table, a, b):
        conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                     f"CREATE (a)-[:{table}]->(b)", {"a": a, "b": b})

    setc(pid, "Male", 30, None, hidden=[])
    setc(wife, "Female", 25, None, hidden=[])
    setc(lover, "Female", 22, None, hidden=[])
    setc(man, "Male", 28, None, hidden=[])
    setc(stranger, "Female", 24, None, hidden=[])
    rel("MARRIED_TO", pid, wife)
    rel("MARRIED_TO", wife, pid)
    rel("IS_LOVER", pid, lover)
    rel("CONCUBINE_OF", man, pid)

    # ---- 1. the target lists
    cands = [wife, lover, man, stranger]
    t_baby = sp.baby_targets(conn, pid, "try_for_baby", cands)
    t_int = sp.baby_targets(conn, pid, "be_intimate", cands)
    check("1.1 try_for_baby: spouse and lover of the opposite sex only",
          set(t_baby) == {wife, lover}, str(t_baby))
    check("1.2 be_intimate: spouse, lover and concubine of either sex, no stranger",
          set(t_int) == {wife, lover, man}, str(t_int))
    menu = {x["id"]: x for x in sp.lord_menu(conn, pid, 7)}
    check("1.3 both pursuits are on the lord's menu, with a risk line key",
          "try_for_baby" in menu and "be_intimate" in menu
          and "try_for_baby" in st.RISK_LINES and "be_intimate" in st.RISK_LINES)
    ok, why, _ = sp.validate_lord_slots(conn, pid, [{"pursuit": "try_for_baby", "target": stranger}], 7)
    check("1.4 a stranger is refused as a target", not ok, str(why))

    # ---- 2. the rolls (attempt_conception stubbed to record p)
    calls = []
    real = lc.attempt_conception
    state = {"hit": None}

    def stub(conn_, a, b, day_ord, p, key, **kw):
        calls.append((a, b, day_ord, round(p, 6), key, kw.get("allow_player")))
        return state["hit"](len(calls)) if state["hit"] else None

    lc.attempt_conception = stub
    try:
        def run(pur, target, days, tag):
            calls.clear()
            span = {"id": f"sp_baby_{tag}", "days": days, "start_day": day, "lord_id": pid,
                    "fort_id": fort, "slots": [{"pursuit": pur, "target": target, "slot": 0}]}
            recs = [sp.resolve_beat(conn, span, pid, span["slots"][0], b)
                    for b in sp.beat_days(days)]
            return span, recs

        state["hit"] = None
        _, _r = run("try_for_baby", wife, 21, "a")
        check("2.1 a 3-week span: 0.20, 0.15, 0.15",
              [c[3] for c in calls] == [0.2, 0.15, 0.15], str([c[3] for c in calls]))
        check("2.2 allow_player is set, keys differ per beat",
              all(c[5] for c in calls) and len({c[4] for c in calls}) == 3)
        _, _r = run("try_for_baby", wife, 1, "b")
        check("2.3 a 1-day span: one roll at 0.20", [c[3] for c in calls] == [0.2], str(calls))
        _, _r = run("be_intimate", wife, 21, "c")
        check("2.4 be_intimate rolls at /6: 0.20/6, 0.15/6, 0.15/6",
              [c[3] for c in calls] == [round(0.2 / 6, 6), round(0.15 / 6, 6), round(0.15 / 6, 6)],
              str([c[3] for c in calls]))
        _, _r = run("be_intimate", man, 7, "d")
        check("2.5 a same-sex pair is not rolled (no child can come of it), reason said",
              not calls and _r[0].get("no_roll"), str(_r[0].get("no_roll")))

        # a conception on the second beat ends the rolling for the pair
        state["hit"] = lambda n: wife if n == 2 else None
        span, recs = run("try_for_baby", wife, 28, "e")
        check("2.6 a conception stops further rolls (beats 7, 14 rolled; 21, 28 not)",
              len(calls) == 2 and [bool(r["conceived"]) for r in recs] == [False, True, False, False],
              f"{len(calls)} {[r.get('conceived') for r in recs]}")
        cl = sp.chronicle_conceptions(conn, span)
        check("2.7 the chronicle debug list carries the outcome",
              len(cl) == 4 and cl[1]["conceived"] and not cl[0]["conceived"]
              and cl[1]["partner"] == wife and cl[1]["partner_name"] and cl[1]["p"] == 0.15
              and cl[3]["no_roll"], str(cl))
        state["hit"] = None

        # already with child / past bearing: no roll, a reason
        setc(wife, due="set")
        _, _r = run("try_for_baby", wife, 7, "f")
        check("2.8 a wife already with child: no roll, says so",
              not calls and "child" in (_r[0].get("no_roll") or ""), str(_r[0].get("no_roll")))
        setc(wife, years=46, due=None)
        _, _r = run("try_for_baby", wife, 7, "g")
        check("2.9 a wife of 46: no roll", not calls and bool(_r[0].get("no_roll")))
        setc(wife, years=25, due=None)

        # a woman lord with a husband: the lord is the mother
        setc(pid, "Female", 28)
        setc(man, "Male", 28)
        _, _r = run("be_intimate", man, 7, "h")
        check("2.10 a woman lord with a man: rolls (she is the mother)", len(calls) == 1, str(calls))
        setc(pid, "Male", 30)

        # a lover who dies mid-span: the beat is skipped
        setc(lover, dead=True)
        _, _r = run("try_for_baby", lover, 7, "i")
        check("2.11 a dead partner: the beat is skipped, nothing rolled",
              not calls and _r[0].get("skipped"), str(_r[0]))
        setc(lover, dead=False)
    finally:
        lc.attempt_conception = real

    # ---- 3. FECUND in play, through the real attempt_conception, with a forced roll
    real_h01 = lc.h01
    try:
        p0 = 0.15
        kids = conn.execute("MATCH (m:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
                            "RETURN count(DISTINCT k.id)", {"id": wife}).get_next()[0]
        ff = max(0.25, 1 - 0.12 * kids)
        lc.h01 = lambda key: p0 * 1.02          # just over the plain chance
        got = real(conn, pid, wife, day, p0, "fecundprobe|a", allow_player=True)
        check("3.1 no Fecund: a roll just over p misses", got is None, str(got))
        if ff * 2 > 1.02:
            setc(pid, hidden=["Fecund"])
            got = real(conn, pid, wife, day, p0, "fecundprobe|b", allow_player=True)
            check("3.2 Fecund (the father) lets that roll conceive", got == wife, str(got))
            setc(wife, due=None)
            setc(pid, hidden=[])
            setc(wife, hidden=["Fecund"])
            got = real(conn, pid, wife, day, p0, "fecundprobe|c", allow_player=True)
            check("3.3 Fecund (the mother) does too", got == wife, str(got))
            setc(wife, due=None)
            lc.h01 = lambda key: p0 * lc.FECUND_CONCEPTION_MULT * 1.01
            got = real(conn, pid, wife, day, p0, "fecundprobe|d", allow_player=True)
            check("3.4 a roll over p x FECUND_CONCEPTION_MULT still misses", got is None, str(got))
            lc.h01 = lambda key: p0 * 1.02
            setc(wife, hidden=["Fecund", "Sterile"])
            got = real(conn, pid, wife, day, p0, "fecundprobe|e", allow_player=True)
            check("3.5 Sterile still wins over Fecund", got is None, str(got))
        else:
            check("3.2 (skipped: the mother has too many children for the margin)", True)
        check("3.6 FECUND_CONCEPTION_MULT is 2.0 and the forge's stays 1.5",
              lc.FECUND_CONCEPTION_MULT == 2.0
              and __import__("db.past_dealer", fromlist=["x"]).FECUND_MULT == 1.5)
    finally:
        lc.h01 = real_h01
        setc(wife, due=None, hidden=[])
        setc(pid, hidden=[])

    # ---- 4. the player's act
    check("4.1 PLAYER_ACT_P is 0.25 (user 11-17)", abs(lc.PLAYER_ACT_P - 0.25) < 1e-12, str(lc.PLAYER_ACT_P))

    # ---- 5. carried under the state cap
    st_ = span_engine.load(conn)
    st_["history"] = [{"id": f"h{i}", "conceptions": [{"partner": "x" * 30, "partner_name": "n" * 40,
                                                       "pursuit": "try_for_baby", "beat": 7, "p": 0.2,
                                                       "conceived": False, "no_roll": ""}] * 40,
                       "paragraph": "p" * 900} for i in range(12)]
    raw = span_engine._fit_under_limit(st_)
    check("5.1 the state stays under the cap with conceptions in history",
          len(raw.encode("utf-8")) < span_engine.MAX_STATE_BYTES)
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
