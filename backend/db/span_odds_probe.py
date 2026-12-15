"""
span_odds_probe.py - the Span tells how hard a pursuit is BEFORE it is confirmed, what a bad
result costs, why this soul is hard or easy, and keeps the dice afterwards (user 11-03).

Checks: odds_word covers six bands; lord_menu pursuits carry a risk_line (the user's four
sentences verbatim); targets carry odds_word and `why` (a perceived name, "" when no term
exceeds 0.03); resolve_beat prints one [span] beat line and returns p/die/band; a closed span's
history entry carries the lord's `rolls`; a span stopped before its first beat keeps none; the
against-the-odds Chronicle line only for the lord's targeted good result with p < 0.35;
span_state stays under 16 KB with rolls trimmed first.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe span_odds_probe
"""
import contextlib
import io
import json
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
    from db import span_engine, span_pursuits, span_tables, officer_missions as om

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

    # ---- 1. the six bands
    words = [w for _e, w in om.ODDS_WORDS]
    samples = (0.10, 0.30, 0.40, 0.50, 0.70, 0.90)
    check("1.1 six odds bands", len(words) == 6 and "less than even" in words, str(words))
    check("1.2 each band's sample reads its own word",
          [om.odds_word(x) for x in samples] == words, str([om.odds_word(x) for x in samples]))

    # ---- 2. the menu
    menu = span_pursuits.lord_menu(conn, pid)
    by_id = {e["id"]: e for e in menu}
    check("2.1 every pursuit carries a non-empty risk_line",
          bool(menu) and all(str(e.get("risk_line") or "").strip() for e in menu),
          str([e["id"] for e in menu if not e.get("risk_line")]))
    check("2.2 the approved sentences are verbatim",
          by_id["flirt"]["risk_line"] == "If it goes badly, they cool toward you a little."
          and by_id["befriend"]["risk_line"] == "If it goes badly, they think a little less of you."
          and by_id["undermine"]["risk_line"] == ("If you are caught, it is slander: they turn hard "
                                                  "against you, and others hear of it.")
          and by_id["rest"]["risk_line"] == "Nothing is lost if it goes badly but the days.")
    check("2.3 RISK_LINES covers every lord pursuit",
          all(p in span_tables.RISK_LINES for p in span_tables.LORD_PURSUITS))
    tgt_entries = [t for e in menu for t in e.get("targets", [])]
    check("2.4 targets carry odds_word and a why key",
          bool(tgt_entries) and all("odds_word" in t and "why" in t for t in tgt_entries))
    for e in menu:
        for t in e.get("targets", []):
            w = t.get("why") or ""
            if w and not w.startswith("your "):
                check(f"2.5 why names the perceived name ({e['id']})", w.startswith(t["name"] + " "),
                      f"{w!r} vs {t['name']!r}")
                break
    # the phrase picker, exactly
    wp = span_pursuits._why_phrase
    check("2.6 all-zero terms: no why",
          wp({"base": 0.45, "skill": 0.0, "opinion": 0.02, "trust": 0.0, "esteem": 0.0,
              "fear": 0.0, "attraction": -0.03}, "Tofa", "diplomacy") == "")
    check("2.7 attraction is the biggest pull",
          wp({"base": 0.45, "skill": -0.025, "opinion": 0.018, "trust": 0.071, "esteem": 0.0,
              "fear": 0.007, "attraction": -0.132}, "Tofa", "diplomacy") == "Tofa is not drawn to you")
    check("2.8 trust and skill phrases",
          wp({"trust": 0.07}, "Wulf", "diplomacy") == "Wulf trusts you"
          and wp({"skill": -0.1}, "Wulf", "intrigue") == "your cunning is not the equal of it"
          and wp({"skill": 0.1}, "Wulf", "diplomacy") == "your tongue serves you well"
          and wp({"skill": -0.1}, "Wulf", "martial") == "your arm is not the equal of it")

    flirt_targets = by_id["flirt"].get("targets") or []
    befriend_targets = by_id["befriend"].get("targets") or []
    if not flirt_targets or not befriend_targets:
        check("3.0 world has targets", False, "no flirt/befriend targets in this world")
        return _end()
    t_flt = flirt_targets[0]["id"]
    t_bef = befriend_targets[0]["id"]

    # ---- 3. resolve_beat prints and returns p, die, band
    span_obj = {"id": "sp_odds", "days": 7, "start_day": 100000, "done": 3, "league": [],
                "lord_id": pid, "pid": pid, "beat_log": [], "headlines": []}
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rec = span_pursuits.resolve_beat(conn, span_obj, pid, 0, 3,
                                         pursuit="flirt", target=t_flt)
    out = buf.getvalue()
    check("3.1 resolve_beat returns p, die, band",
          isinstance(rec, dict) and not rec.get("skipped")
          and all(k in rec for k in ("p", "die", "band")), str(rec))
    check("3.2 one [span] beat line with p/die/band",
          out.count("[span] beat flirt") == 1 and "p=" in out and "die=" in out and "band=" in out,
          out)

    # ---- 4. the Chronicle line, against the odds
    cl = span_pursuits._chronicle_line_for_beat
    good = span_tables.BAND_SUCCESS
    low, _ = cl(conn, pid, pid, "flirt", t_flt, good, p=0.2)
    mid, _ = cl(conn, pid, pid, "flirt", t_flt, good, p=0.5)
    nop, _ = cl(conn, pid, pid, "flirt", t_flt, good)
    check("4.1 p<0.35 and a good band: against the odds",
          low.startswith("Against the odds, ") and "warmed to your attentions" in low, low)
    check("4.2 p>=0.35 or unknown: the ordinary line", mid == nop and not mid.startswith("Against"),
          f"{mid!r} {nop!r}")
    badl, _ = cl(conn, pid, pid, "flirt", t_flt, span_tables.BAND_FAILURE, p=0.2)
    check("4.3 a bad band is not against the odds", not badl.startswith("Against"), badl)
    untargeted, _ = cl(conn, pid, pid, "rest", "", good, p=0.1)
    check("4.4 an untargeted pursuit is unchanged", untargeted == span_tables.CHRONICLE_LORD["rest"][0],
          untargeted)
    befl, _ = cl(conn, pid, pid, "befriend", t_bef, good, p=0.1)
    check("4.5 befriend reads whole", befl.startswith("Against the odds, you and "), befl)
    npc, _ = cl(conn, pid, t_flt, "flirt", pid, good, p=0.1)
    check("4.6 an NPC's line never carries it", not npc.startswith("Against"), npc)

    # ---- 5. a stopped-before-its-first-beat span keeps no rolls
    all_off = {k: False for k in span_engine.DEFAULT_WAKES}
    beg0 = span_engine.begin(conn, pid, 7, [{"pursuit": "flirt", "target": t_flt}], all_off)
    check("5.1 span begins", bool(beg0.get("ok")), str(beg0))
    span_engine.stop(conn, pid)
    st0 = span_engine.load(conn)
    h0 = (st0.get("history") or [])
    check("5.2 a span stopped at once has an empty rolls list",
          bool(h0) and h0[-1].get("rolls") == [], str(h0[-1] if h0 else None)[:300])

    # ---- 6. a played span keeps the lord's rolls (and only the lord's)
    beg = span_engine.begin(conn, pid, 7,
                            [{"pursuit": "flirt", "target": t_flt}, {"pursuit": "befriend",
                                                                     "target": t_bef}], all_off)
    check("6.1 7-day span begins", bool(beg.get("ok")), str(beg))
    for _ in range(7):
        sr = span_engine.step(conn, pid)
        if sr.get("wake") and not sr.get("done"):
            span_engine.carry_on(conn, pid)
        if sr.get("done"):
            break
    st = span_engine.load(conn)
    hist = st.get("history") or []
    last = hist[-1] if hist else {}
    rolls = last.get("rolls")
    check("6.2 the closed span's history entry carries rolls", isinstance(rolls, list) and rolls,
          str(last)[:300])
    if rolls:
        r0 = rolls[0]
        check("6.3 each roll has the seven fields, p/die rounded to 3",
              set(r0) == {"pursuit", "target", "target_name", "day", "p", "die", "band"}
              and round(r0["p"], 3) == r0["p"] and round(r0["die"], 3) == r0["die"], str(r0))
        check("6.4 only the lord's pursuits are kept", all(r["pursuit"] in ("flirt", "befriend")
                                                           for r in rolls), str(rolls))
        check("6.5 the target is named as the lord knows them",
              all(r["target_name"] for r in rolls if r["target"]), str(rolls))
    check("6.6 span_state under 16 KB",
          len(json.dumps(st, separators=(",", ":")).encode("utf-8")) < span_engine.MAX_STATE_BYTES)

    # ---- 7. the size guard trims rolls first, never breaks
    fat = {"open_span": None, "history": []}
    for i in range(span_engine.HISTORY_CAP):
        fat["history"].append({
            "id": f"sp_{i}", "paragraph": "x" * 800,
            "headlines": [{"text": "y" * 160} for _ in range(6)],
            "pursuits": ["z" * 160] * 20, "house": ["z" * 160] * 20,
            "rolls": [{"pursuit": "flirt", "target": "ch_deadbeef", "target_name": "N" * 60,
                       "day": 1, "p": 0.123, "die": 0.456, "band": "success"}] * 40,
        })
    raw = span_engine._fit_under_limit(fat)
    check("7.1 an overfull state fits under 16 KB", len(raw.encode("utf-8")) < span_engine.MAX_STATE_BYTES)
    check("7.2 rolls are capped per span",
          all(len(h.get("rolls") or []) <= span_engine.ROLLS_PER_SPAN_CAP for h in fat["history"]))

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
