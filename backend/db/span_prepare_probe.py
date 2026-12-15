"""
span_prepare_probe.py - the household is asked when the Span book OPENS (prepare),
the picks are adopted at Go, thrown away on close (cancel), and a span gets a second
background model lane (user 2026-11-04).

Checks: prepare starts one batch and fills it; prepare twice starts nothing new; Go
adopts the SAME picks under the span's own id (no second batch); prepare then cancel
leaves nothing and a later Go starts fresh; other days supersede the batch and Go on
days that differ does not use it; a batch cancelled while a soul is mid-thought never
writes that soul's answer; outside a span the background lane limit is ONE, during
one it is TWO and the second job runs on the dialogue slot (on_second_lane); the
tick_engine span flag follows begin/stop.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe span_prepare_probe
"""
import os
import sys
import threading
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


def _wait(pred, secs=20.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def main_():
    import main as m
    import tick_engine
    from db import span_engine, span_choice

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
    all_off = {k: False for k in span_engine.DEFAULT_WAKES}
    span_choice.cancel_prepare()
    st = span_engine.load(conn)
    if isinstance(st.get("open_span"), dict) and st["open_span"].get("status") == "open":
        span_engine.stop(conn, pid)

    def idle_lane():
        return _wait(lambda: not tick_engine._ambient_busy
                     and not tick_engine._ambient2_busy)

    # ---- 1. prepare starts one batch and fills it
    idle_lane()
    r1 = span_engine.prepare_choices(conn, pid, 7)
    if r1.get("status") == "not_needed":
        print("SKIP: this world has no idle league for the lord; nothing to prepare")
        check("0.1 (no league) prepare says not_needed", r1.get("ok") is True)
        return _end()
    check("1.1 prepare starts", r1.get("ok") and r1.get("status") == "started"
          and r1.get("asked", 0) > 0, str(r1))
    token = r1.get("token")
    asked = r1.get("asked", 0)
    ev = span_choice._EVENTS.get(token)
    check("1.2 the batch finishes", ev is not None and ev.wait(20.0))
    first = span_choice.results(token)
    check("1.3 every soul asked has a pick", len(first) == asked, f"{len(first)}/{asked}")
    gen1 = span_choice._PREP.get(token, {}).get("gen")
    check("1.4 prepared entry recorded", gen1 is not None)
    check("1.5 prepare wrote no span state", not span_engine.is_open(conn))

    # ---- 2. prepare twice starts nothing new
    r2 = span_engine.prepare_choices(conn, pid, 7)
    check("2.1 second prepare is 'already'", r2.get("status") == "already"
          and r2.get("token") == token, str(r2))
    check("2.2 same generation, same picks",
          span_choice._PREP.get(token, {}).get("gen") == gen1
          and span_choice.results(token) == first)

    # ---- 3. Go adopts the same picks under the span's own id - even when minutes have
    # passed while the book was open (the clock is claimed only on Go; 11-04)
    _t0 = int(span_engine._clock(conn)[1])
    conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": min(_t0 + 20, 1430)})
    beg = span_engine.begin(conn, pid, 7, None, all_off)
    check("3.1 Go opens the span", bool(beg.get("ok")), str(beg)[:200])
    sid = (beg.get("span") or {}).get("id")
    check("3.2 Go reports the batch as adopted", beg.get("prepared") is True)
    check("3.3 the span id is the prepare token", sid == token, f"{sid} vs {token}")
    check("3.4 the picks are the prepared ones", span_choice.results(sid) == first)
    check("3.5 nothing prepared remains", not span_choice._PREP)
    check("3.6 tick_engine knows a span is open", tick_engine.SPAN_OPEN is True)
    span_engine.step(conn, pid)
    check("3.7 step harvests the prepared picks",
          set((span_engine.load(conn).get("open_span") or {}).get("npc_picks") or {})
          >= set(first), "")
    span_engine.stop(conn, pid)
    check("3.8 tick_engine knows the span closed", tick_engine.SPAN_OPEN is False)

    # ---- 4. prepare then cancel: nothing kept, a later Go starts fresh
    idle_lane()
    r4 = span_engine.prepare_choices(conn, pid, 7)
    tok4 = r4.get("token")
    c4 = span_engine.cancel_prepare_choices()
    check("4.1 cancel discards the batch", c4.get("cancelled") == 1, str(c4))
    check("4.2 no results, nothing prepared",
          span_choice.results(tok4) == {} and not span_choice._PREP
          and not span_choice.pending(tok4))
    check("4.3 cancel with nothing prepared is harmless",
          span_engine.cancel_prepare_choices().get("cancelled") == 0)
    check("4.4 cancel left the world untouched", not span_engine.is_open(conn))
    idle_lane()
    beg4 = span_engine.begin(conn, pid, 7, None, all_off)
    check("4.5 Go after cancel starts fresh", beg4.get("ok") and beg4.get("prepared") is False,
          str(beg4)[:200])
    check("4.6 the fresh batch still fills",
          span_choice._EVENTS[tok4].wait(20.0) and len(span_choice.results(tok4)) == asked)
    span_engine.stop(conn, pid)

    # ---- 5. other days supersede; Go on different days does not use the batch
    idle_lane()
    r5a = span_engine.prepare_choices(conn, pid, 7)
    tok5 = r5a.get("token")
    gen_a = span_choice._PREP.get(tok5, {}).get("gen")
    r5 = span_engine.prepare_choices(conn, pid, 10)
    check("5.1 other days start a new batch", r5.get("status") == "started", str(r5))
    check("5.2 the old generation is replaced",
          r5.get("token") == tok5
          and span_choice._PREP.get(tok5, {}).get("gen") not in (None, gen_a)
          and span_choice._PREP[tok5]["days"] == 10)
    span_choice._EVENTS[tok5].wait(20.0)
    beg5 = span_engine.begin(conn, pid, 7, None, all_off)
    check("5.3 Go on 7 days (prepared for 10) starts fresh",
          beg5.get("ok") and beg5.get("prepared") is False, str(beg5)[:200])
    check("5.4 and leaves no stale prepared entry", not span_choice._PREP)
    span_engine.stop(conn, pid)
    r5b = span_engine.prepare_choices(conn, pid, 2)
    check("5.5 a 2-day book asks no one", r5b.get("status") == "not_needed", str(r5b))
    check("5.6 and drops any batch", not span_choice._PREP)

    # ---- 6. a batch cancelled while a soul is mid-thought never writes it
    idle_lane()
    gate = threading.Event()
    entered = threading.Event()

    class _Comp:
        def create(self, *a, **k):
            entered.set()
            gate.wait(15.0)
            raise RuntimeError("fake model answers nothing useful")

    class _Chat:
        completions = _Comp()

    class _Client:
        chat = _Chat()

    real_client = tick_engine._ai_client
    old_env = os.environ.get("SOVEREIGN_NO_LLM")
    os.environ["SOVEREIGN_NO_LLM"] = "0"
    tick_engine._ai_client = _Client()
    try:
        r6 = span_engine.prepare_choices(conn, pid, 7)
        tok6 = r6.get("token")
        check("6.1 prepare starts against a slow model", r6.get("status") == "started")
        check("6.2 a soul is mid-thought", entered.wait(10.0))
        beg6 = span_engine.begin(conn, pid, 7, None, all_off)
        check("6.3 Go does not wait on the model and adopts",
              beg6.get("ok") and beg6.get("prepared") is True, str(beg6)[:200])
        check("6.4 souls still thinking are pending",
              len(span_choice.pending(tok6)) == asked)
        span_engine.stop(conn, pid)
        gate.set()
        idle_lane()
        # cancel path proper: prepare, cancel mid-thought, release, nothing lands
        gate.clear()
        entered.clear()
        r6b = span_engine.prepare_choices(conn, pid, 7)
        check("6.5 prepare again", r6b.get("status") == "started", str(r6b))
        entered.wait(10.0)
        span_engine.cancel_prepare_choices()
        gate.set()
        idle_lane()
        check("6.6 a cancelled batch's in-flight answer is dropped",
              span_choice.results(r6b.get("token")) == {}
              and not span_choice.pending(r6b.get("token")))
    finally:
        gate.set()
        tick_engine._ai_client = real_client
        if old_env is None:
            os.environ.pop("SOVEREIGN_NO_LLM", None)
        else:
            os.environ["SOVEREIGN_NO_LLM"] = old_env
        span_choice.cancel_prepare()
    idle_lane()

    # ---- 7. the lane limit: one outside a span, two inside, second on the dialogue slot
    hold = threading.Event()
    lanes = []

    def job(evs):
        lanes.append(tick_engine.on_second_lane())
        hold.wait(10.0)

    tick_engine.set_span_open(False)
    a = tick_engine.queue_background(job)
    b = tick_engine.queue_background(job)
    check("7.1 outside a span: one job in flight, the second refused", a is True and b is False)
    hold.set()
    idle_lane()
    hold.clear()
    lanes.clear()
    tick_engine.set_span_open(True)
    a = tick_engine.queue_background(job)
    b = tick_engine.queue_background(job)
    c = tick_engine.queue_background(job)
    check("7.2 during a span: two in flight, the third refused",
          a is True and b is True and c is False, f"{a} {b} {c}")
    _wait(lambda: len(lanes) == 2)
    check("7.3 exactly one of the two rides the second lane", sorted(lanes) == [False, True],
          str(lanes))
    # bf1107 H-UI-3: a non-model job (the painter) has its OWN lane - never the second ambient lane,
    # and never refused because model jobs hold both: one in flight, a second refused.
    n_lanes = len(lanes)
    d = tick_engine.queue_background(job, llm=False)
    e = tick_engine.queue_background(job, llm=False)
    check("7.4 a non-model job rides its own lane (started though both model lanes are busy), "
          "a second one is refused", d is True and e is False, f"{d} {e}")
    _wait(lambda: len(lanes) == n_lanes + 1)
    check("7.4b ...and it did not take the second ambient lane", lanes[n_lanes:] == [False],
          str(lanes))
    hold.set()
    idle_lane()
    tick_engine.set_span_open(False)
    _wait(lambda: not tick_engine._nonllm_busy)
    check("7.5 lanes free again", not tick_engine._ambient_busy
          and not tick_engine._ambient2_busy and not tick_engine._nonllm_busy)
    check("7.6 the thread-local lane flag is clear on this thread",
          tick_engine.on_second_lane() is False)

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
