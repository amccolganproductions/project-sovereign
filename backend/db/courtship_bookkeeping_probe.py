"""
COURTSHIP BOOKKEEPING - a courtship must progress, conclude and never jam a soul.

THE 10-05 PLAYTEST (logs/backend-20261005-180117.log, Morag and Richard): the date
ran, and around it the arc's bookkeeping misbehaved in eight ways. This probe pins
the fix for each, on a COPY of the world, with the model's every door stubbed.

  1. THE DEAD PARTNER - a dead (or struck-off) courter/courtee RETIRES the arc
     ('ended_by_death' / 'abandoned', state culminated), at once, from the date lane,
     from date_due, and from begin_arc's busy test; an absence from the roster waits
     six hours, is stamped on the arc, forgotten when they are back, and past three
     game days RETIRES the arc - it used to be deferred 360 for ever, the arc staying
     active and the survivor "busy" for the rest of the game.
  2. A DATE IN PROGRESS IS NOT DUE - date_open holds the arc past the scene's own
     hard stop, so the pump's date lane is not handed the live date every pulse.
  3. NO SPAM - a due date that cannot fire (cooling / in parley / ...) logs ONCE and is
     held for as long as the block plausibly lasts (cooling until it ends, anything
     else a quarter hour), counted on the clock OR the pulse like _cooling; the hold
     is LIVE-ONLY (a persisted game-minute defer would turn a courter's arrival into
     an ordinary talk - date_open reads next_date_min - and the clock freezes while
     the lord stands still). A hunt that never started is held too.
  4. A DATE THAT CLOSES BEFORE ITS FIRST LINE still defers the arc (no verdict, no
     date spent).
  5. A FAILED COURTING HUNT (five rooms and no sign / broken off) defers the arc by
     DATE_RETRY_MIN instead of re-firing the same hunt; other hunts are none of its
     business.
  6. QUIT MID-DATE - npc_scene.close_for_exit settles the date's bookkeeping with NO
     model (a date with real lines is counted, the FINAL meeting and a lineless date
     are deferred), skips the reckoning and the memories, and the world_manager exit
     path runs it BEFORE the pre-save hooks, the checkpoint and the DB close.
  7. WALK TOP-UPS - a talk's FIRST arrival tops the budget up; later walks do not.
  8. NEEDS BEFORE ITS COLUMN - sheet_for ensures Character.temp_traits exists before
     it reads it (the first reads of a session used to return an empty sheet).

Runs through the runner, which hands it a pristine world copy:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe courtship_bookkeeping_probe
"""
import contextlib
import inspect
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

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

import parley_session as ps  # noqa: E402
import world_manager  # noqa: E402
from db import contact_engine as ce  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import needs  # noqa: E402
from db import npc_scene  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import romance_engine as re_  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn
locations = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id")
if not pid:
    print("SKIP: no player in this world.")
    sys.exit(0)
pid = pid[0][0]
from db import noble_travel  # noqa: E402
fort = noble_travel._fort_of(pid)
if not fort:
    print("SKIP: the player has no fort in this world.")
    sys.exit(0)

# 11:00 - the household awake (sleep would be a block of its own).
conn.execute("MATCH (g:GameState) SET g.current_time = 660")
NOW = de.now_abs(conn)
DAY_KEY = de.date_of_abs(NOW).isoformat()
roster = de._load_roster(conn, fort)
import random as _rnd  # noqa: E402
import tick_engine  # noqa: E402
tick_engine._castle_pass(fort, 11, DAY_KEY, locations, set(), [],
                         _rnd.Random(1))
try:
    _staged = set(de.live_overrides(conn, fort) or {})
except Exception:
    _staged = set()


def usable(m):
    return (not m.get("is_placeholder") and not ie.is_infant(m.get("age"))
            and m["cid"] != pid and m["cid"] not in _staged
            and locations.get(m["cid"]) and not ie._is_asleep(m, 11, DAY_KEY)
            and (m.get("age") or 0) >= 18)


cands = [m for m in roster if usable(m)]
trio = None
for i, a_ in enumerate(cands):
    for j, b_ in enumerate(cands):
        if j <= i:
            continue
        for c_ in cands:
            if c_["cid"] in (a_["cid"], b_["cid"]):
                continue
            if not (ce.romance_barred(conn, a_["cid"], b_["cid"])
                    or ce.romance_barred(conn, a_["cid"], c_["cid"])
                    or ce.romance_barred(conn, b_["cid"], c_["cid"])):
                trio = (a_, b_, c_)
                break
        if trio:
            break
    if trio:
        break
if not trio:
    print("SKIP: no three awake, grown, unbarred souls in the player's fort.")
    sys.exit(0)
SC_, ST_, SX_ = ({"cid": m["cid"], "name": m["name"]} for m in trio)
C, T, X = SC_["cid"], ST_["cid"], SX_["cid"]
print(f"[probe] fort {fort}: courter {SC_['name']}, courtee {ST_['name']}, "
      f"a third {SX_['name']}")

PROBE_ARC = "rom_probe_cb_"
# A played world copy may carry live arcs of its own (due dates the lane would
# serve before ours): park them - the copy is disposable.
conn.execute("MATCH (e:EventNode) WHERE e.type = 'romance_arc' "
             "AND e.state = 'active' SET e.state = 'probe_parked'")


def make_arc(courter, courtee, tag, next_date_min=None, dates=0):
    aid = PROBE_ARC + tag
    conn.execute("MATCH (e:EventNode {id: $id}) DELETE e", {"id": aid})
    conn.execute(
        """CREATE (e:EventNode {id: $id, description: $d, type: 'romance_arc',
            fort_id: $f, room_id: '', room_name: '', subject_id: $s,
            target_id: $t, thread_id: '', template_key: 'romance',
            state: 'active', juiciness: 4, is_public: false, abs_minute: $abs,
            duration_min: 0, created_date: $day, rumor_t0: 0, detail: $det})""",
        {"id": aid, "d": "arc:romance (probe)", "f": fort, "s": courter,
         "t": courtee, "abs": NOW, "day": de.date_of_abs(NOW),
         "det": json.dumps({"courter_name": "Courter", "courtee_name": "Courtee",
                            "affair": False, "dates": dates,
                            "next_date_min": (NOW if next_date_min is None
                                              else next_date_min),
                            "history": [], "outcome": None})})
    return aid


def arc_row(aid):
    r = rows("MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail",
             {"id": aid})
    return (r[0][0], json.loads(r[0][1])) if r else (None, {})


def arc_obj(aid):
    return next((a for a in re_._load_arcs(conn, state=None)
                 if a["id"] == aid), None)


def drop_arcs():
    conn.execute("MATCH (e:EventNode) WHERE e.id STARTS WITH $p DELETE e",
                 {"p": PROBE_ARC})


def drop_minted_arcs():
    """Arcs a probe step's begin_arc minted (every pre-existing active arc is
    parked, so any ACTIVE one that is not ours was minted here)."""
    conn.execute("MATCH (e:EventNode) WHERE e.type = 'romance_arc' "
                 "AND e.state = 'active' AND NOT e.id STARTS WITH $p DELETE e",
                 {"p": PROBE_ARC})


def set_dead(cid, dead):
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = $d",
                 {"id": cid, "d": bool(dead)})


def set_abs(abs_min):
    """Move the world clock (date AND minute of day)."""
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t",
                 {"d": de.date_of_abs(abs_min), "t": int(abs_min % 1440)})


def busy_cids():
    out = set()
    for a_ in re_._load_arcs(conn):
        out |= {a_["courter"], a_["courtee"]}
    return out


_orig_execute = ie._execute
try:
    # ======================================================================
    print("\n--- 1. the dead and the gone ---")
    # ======================================================================
    drop_arcs()
    aid = make_arc(C, T, "dead")
    set_dead(T, True)
    check("1a retire_if_widowed: a dead courtee retires the arc",
          re_.retire_if_widowed(conn, arc_obj(aid)) is True)
    st, det = arc_row(aid)
    check("1b ...state culminated, outcome ended_by_death",
          st == "culminated" and det.get("outcome") == "ended_by_death",
          f"{st} {det.get('outcome')}")
    check("1c ...and the survivor is no longer busy", C not in busy_cids())
    set_dead(T, False)

    drop_arcs()
    aid = make_arc(C, T, "dead2", next_date_min=NOW + 5000)   # not due
    set_dead(T, True)
    re_.begin_arc(conn, fort, SC_, SX_, NOW)
    st, det = arc_row(aid)
    check("1d begin_arc retires an arc whose partner died BEFORE it reads "
          "who is busy (a not-yet-due arc must not hold the survivor)",
          st == "culminated" and det.get("outcome") == "ended_by_death",
          f"{st}")
    set_dead(T, False)
    drop_minted_arcs()

    drop_arcs()
    aid = make_arc(C, "ch_probe_nobody_cb", "missing")
    check("1e a courtee with no Character row at all is gone too: "
          "'abandoned'",
          re_.retire_if_widowed(conn, arc_obj(aid)) is True
          and arc_row(aid)[1].get("outcome") == "abandoned")

    drop_arcs()
    aid = make_arc(C, T, "due-dead")
    set_dead(C, True)
    due = re_.date_due(conn, fort, NOW)
    check("1f date_due retires a due arc whose courter is dead and does not "
          "hand it out",
          (due is None or due["id"] != aid)
          and arc_row(aid)[1].get("outcome") == "ended_by_death")
    set_dead(C, False)

    drop_arcs()
    aid = make_arc(C, T, "absent")
    v1 = re_.note_absence(conn, arc_obj(aid), NOW)
    st, det = arc_row(aid)
    check("1g a short absence WAITS six hours and is stamped on the arc",
          v1 == "waiting" and st == "active"
          and det["next_date_min"] == NOW + re_.ABSENCE_WAIT_MIN
          and det.get("absent_since_min") == NOW, f"{v1} {det}")
    v2 = re_.note_absence(conn, arc_obj(aid), NOW + 2000)
    check("1h ...still waiting a day and a half on, counted from the FIRST "
          "sight", v2 == "waiting"
          and arc_row(aid)[1].get("absent_since_min") == NOW)
    v3 = re_.note_absence(conn, arc_obj(aid), NOW + re_.ABSENCE_RETIRE_MIN)
    st, det = arc_row(aid)
    check("1i ...and past three game days the arc is RETIRED (abandoned)",
          v3 == "retired" and st == "culminated"
          and det.get("outcome") == "abandoned",
          f"{v3} {st} {det.get('outcome')}")
    check("1j ...the survivor is free", C not in busy_cids())

    drop_arcs()
    aid = make_arc(C, T, "back")
    re_.note_absence(conn, arc_obj(aid), NOW)
    re_.note_present(conn, arc_obj(aid))
    check("1k when both are back the stamp is forgotten (a later absence is "
          "counted from its own start)",
          "absent_since_min" not in arc_row(aid)[1])

    # ======================================================================
    print("\n--- 2. a date in progress is not due ---")
    # ======================================================================
    drop_arcs()
    aid = make_arc(C, T, "open")
    dd = re_.date_open(conn, SC_, ST_, NOW)
    st, det = arc_row(aid)
    check("2a the pair's meeting is dressed as a date", dd is not None)
    check("2b ...and dressing it holds the arc past the scene's hard stop",
          det["next_date_min"] >= NOW + npc_scene.SCENE_MAX_MIN,
          f"next +{det['next_date_min'] - NOW}")
    due = re_.date_due(conn, fort, NOW + npc_scene.SCENE_MAX_MIN - 1)
    check("2c ...so date_due does not hand the live date back to the lane",
          due is None or due["id"] != aid)
    drop_arcs()
    aid = make_arc(C, T, "skip")
    _d_skip = re_.date_due(conn, fort, NOW, skip={aid})
    _d_noskip = re_.date_due(conn, fort, NOW)
    check("2d a lane-held arc is skipped by date_due(skip=...) and is the "
          "one handed out without it",
          (_d_skip is None or _d_skip["id"] != aid)
          and _d_noskip is not None and _d_noskip["id"] == aid)

    # ======================================================================
    print("\n--- 3. the date lane: no spam, honest backoff ---")
    # ======================================================================
    drop_arcs()
    aid = make_arc(C, T, "lane")
    calls = []
    verdict = {"v": "seek:begin"}

    def _fake_execute(conn_, fort_id, ctx, decision, *a, **k):
        calls.append((ctx.get("cid"), dict(decision)))
        return verdict["v"]

    ie._execute = _fake_execute
    ie._notes.clear()
    ie._pending_decisions.clear()
    ie._date_holds.clear()
    main.active_parley_members = set()

    def quiet_league():
        for m in roster:
            if m["cid"] != C:
                ie._note(m["cid"])["next_after"] = NOW + 100000

    def pulses(n, the_roster=None):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            for _ in range(n):
                ie.pump(conn, fort, locations, the_roster or roster, pid, [],
                        None)
        return buf.getvalue()

    def courting_calls():
        return [c for c in calls if c[1].get("why") == "courting"]

    def due_lines(txt):
        return [ln for ln in txt.splitlines()
                if "date due but not the moment" in ln]

    # 3a. cooling: logged once, held for the cooldown, then it fires.
    quiet_league()
    ie._note(C)["next_after"] = NOW + 60
    out = pulses(20)
    dl = due_lines(out)
    check("3a twenty frozen pulses of a COOLING courter log the block ONCE "
          f"(it was one line per pulse; got {len(dl)})",
          len(dl) == 1 and "cooling" in dl[0] and not courting_calls(),
          out[-500:])
    check("3b ...and the line says how long the arc is held (the cooldown, "
          "not a quarter hour)",
          bool(dl) and "asking again in" in dl[0]
          and int(dl[0].rsplit("in ", 1)[1].rstrip("m")) >= 15, str(dl))
    check("3c the hold is LIVE-ONLY - the arc's own next_date_min is untouched "
          "(date_open reads it: a persisted defer would make the courter's "
          "arrival an ordinary talk)",
          arc_row(aid)[1]["next_date_min"] == NOW)
    ie._pulse_tick["n"] += 70          # the pulse metronome runs the cooldown out
    pulses(1)
    cc = courting_calls()
    check("3d once the cooldown is served the lane fires the hunt: "
          "seek_person at the courtee, why courting, flagged courting",
          len(cc) == 1 and cc[0][1].get("intent") == "seek_person"
          and (cc[0][1].get("target") or {}).get("cid") == T
          and (cc[0][1].get("flags") or {}).get("courting") is True,
          f"{len(cc)} {cc[:1]}")

    # 3e. mid-parley: logged once, held a quarter hour, asked again after it.
    calls.clear()
    ie._date_holds.clear()
    ie._note(C)["next_after"] = 0
    ie._note(C).pop("_cooling_seen", None)
    main.active_parley_members = {T}
    out = pulses(10)
    dl = due_lines(out)
    check("3e a courtee in someone's parley: ONE line in ten pulses, no hunt",
          len(dl) == 1 and "courtee-in-parley" in dl[0]
          and not courting_calls(), f"{len(dl)} {dl}")
    check("3f ...held a QUARTER HOUR, not the whole day",
          bool(dl) and "asking again in 15m" in dl[0], str(dl))
    ie._pulse_tick["n"] += 16
    out = pulses(1)
    check("3g ...and asked again when the hold has run out (a second line)",
          len(due_lines(out)) == 1, str(due_lines(out)))
    main.active_parley_members = set()
    ie._date_holds.clear()
    pulses(1)
    check("3h ...and fired the moment the block was gone",
          len(courting_calls()) == 1, f"{len(courting_calls())}")

    # 3i. a hunt that never began (the stub says brood) is held, not re-fired.
    calls.clear()
    ie._date_holds.clear()
    verdict["v"] = "brood"
    ie._note(C)["next_after"] = 0
    pulses(1)
    n1 = len(courting_calls())
    pulses(5)
    check("3i a hunt that never started (brood) is not re-fired every pulse "
          f"({n1} then {len(courting_calls())})",
          n1 == 1 and len(courting_calls()) == 1)
    verdict["v"] = "seek:begin"

    # 3j. the dead, on the lane.
    calls.clear()
    ie._date_holds.clear()
    ie._note(C)["next_after"] = 0
    set_dead(T, True)
    pulses(2)
    st, det = arc_row(aid)
    check("3j a courtee who has DIED: the lane sends no hunt and retires the "
          "arc", not courting_calls() and st == "culminated"
          and det.get("outcome") == "ended_by_death",
          f"{st} {det.get('outcome')}")
    set_dead(T, False)

    # 3k. absent (off the roster): waits, stamps, then retires after 3 days.
    drop_arcs()
    aid = make_arc(C, T, "lane-absent")
    calls.clear()
    ie._date_holds.clear()
    ie._note(C)["next_after"] = 0
    roster_wo = [m for m in roster if m["cid"] != T]
    pulses(1, roster_wo)
    st, det = arc_row(aid)
    check("3k a courtee off the roster: a short absence waits six hours and is "
          "stamped; no hunt",
          not courting_calls() and st == "active"
          and det["next_date_min"] == NOW + re_.ABSENCE_WAIT_MIN
          and det.get("absent_since_min") == NOW, f"{st} {det}")
    set_abs(NOW + 3 * 1440 + 60)
    pulses(1, roster_wo)
    st, det = arc_row(aid)
    check("3l ...and three game days on the lane RETIRES it (abandoned) - "
          "it used to be deferred for ever",
          st == "culminated" and det.get("outcome") == "abandoned",
          f"{st} {det.get('outcome')}")
    check("3m ...the survivor is free to court another", C not in busy_cids())
    set_abs(NOW)

    drop_arcs()
    aid = make_arc(C, T, "lane-back")
    re_.note_absence(conn, arc_obj(aid), NOW)
    ie._date_holds.clear()
    ie._note(C)["next_after"] = 0
    set_abs(NOW + re_.ABSENCE_WAIT_MIN + 1)
    pulses(1)
    check("3n back on the roster, the lane forgets the absence stamp",
          "absent_since_min" not in arc_row(aid)[1])
    set_abs(NOW)

    ie._execute = _orig_execute

    # ======================================================================
    print("\n--- 5. a failed courting hunt defers the arc ---")
    # ======================================================================
    drop_arcs()
    aid = make_arc(C, T, "hunt")

    def hunt(why, flags=None, t_cid=T):
        return {"t_cid": t_cid, "t_name": "Courtee", "is_player": False,
                "why": why, "flags": flags, "rooms": [], "asked": [],
                "steps": 0, "seeker_name": "Courter"}

    for label, s_ in (("why only", hunt("courting")),
                      ("flag only", hunt("sought them out",
                                         {"courting": True}))):
        re_.defer_date(conn, arc_obj(aid), NOW, 0)
        ie._note(C)["search"] = s_
        with contextlib.redirect_stdout(io.StringIO()):
            r = ie._finish_giveup(conn, C, "Courter", s_, NOW)
        check(f"5a giveup of a courting hunt ({label}) defers the arc by "
              f"DATE_RETRY_MIN", r == "seek:giveup"
              and arc_row(aid)[1]["next_date_min"] == NOW + re_.DATE_RETRY_MIN,
              f"{arc_row(aid)[1]['next_date_min'] - NOW}")
    re_.defer_date(conn, arc_obj(aid), NOW, 0)
    s_ = hunt("courting")
    ie._note(C)["search"] = s_
    with contextlib.redirect_stdout(io.StringIO()):
        r = ie._abort_search(conn, C, "Courter", s_, NOW,
                             "was stopped along the way")
    check("5b a courting hunt broken off defers it too",
          r == "seek:aborted"
          and arc_row(aid)[1]["next_date_min"] == NOW + re_.DATE_RETRY_MIN)
    re_.defer_date(conn, arc_obj(aid), NOW, 0)
    s_ = hunt("to bring him news")
    ie._note(C)["search"] = s_
    with contextlib.redirect_stdout(io.StringIO()):
        ie._finish_giveup(conn, C, "Courter", s_, NOW)
    check("5c any OTHER hunt's end leaves the arc alone",
          arc_row(aid)[1]["next_date_min"] == NOW)
    ie._notes.clear()

    # ======================================================================
    print("\n--- 4 + 6. a date closed with no line, a date quit mid-scene ---")
    # ======================================================================
    ns = npc_scene
    fit = ns._fit_to_speak(conn, C) and ns._fit_to_speak(conn, T)
    if not fit:
        print("SKIP 4/6: the cast is too thin to speak (no sheet, no voice).")
    else:
        RECK = {"n": 0}
        MEMS = []
        _orig_reck = main.fire_reckoning
        _orig_mem = main.generate_single_character_memory
        main.fire_reckoning = lambda **kw: RECK.__setitem__("n", RECK["n"] + 1)
        main.generate_single_character_memory = lambda *a, **kw: MEMS.append(a)
        R0 = locations.get(C) or "probe_room"
        locs = {C: R0, T: R0, pid: "probe_lord_elsewhere"}

        def open_date(tag, dates=0):
            ps.release_background()
            ns._scene = None
            ie._notes.pop(C, None)
            ie._notes.pop(T, None)
            drop_arcs()
            a_id = make_arc(C, T, tag, dates=dates)
            with contextlib.redirect_stdout(io.StringIO()):
                ok = ns.open_scene(conn, fort, SC_, ST_, R0, NOW, opening=None,
                                   reason="probe", tone=None, locations=locs)
            sc_ = ns.live()
            assert ok and sc_ is not None, "the probe's scene did not open"
            return a_id, sc_

        def say_lines(sc_, n):
            for i in range(n):
                who = SC_ if i % 2 == 0 else ST_
                sc_["sess"].history.append((who["name"], f"line {i}"))
            sc_["real_lines"] = n

        # 4: a date that closes before its first real line
        aid, sc = open_date("scene-empty")
        check("4a the pair's scene opened DRESSED as a date",
              sc.get("date") is not None and sc["date"]["arc_id"] == aid)
        check("4b ...and the live date holds its arc (not due while it plays)",
              arc_row(aid)[1]["next_date_min"] >= NOW + ns.SCENE_MAX_MIN)
        with contextlib.redirect_stdout(io.StringIO()):
            ns.close("probe: no voice")
        st, det = arc_row(aid)
        check("4c a date that closed with NO real line defers the arc by "
              "DATE_RETRY_MIN - no verdict, no date spent",
              ns.live() is None and st == "active" and det["dates"] == 0
              and det["next_date_min"] == NOW + re_.DATE_RETRY_MIN
              and not det["history"],
              f"{st} dates={det.get('dates')} "
              f"+{det.get('next_date_min', 0) - NOW}")
        check("4d ...and no reckoning ran for it", RECK["n"] == 0)

        # 6a: quit mid-date, real lines -> settled with no model
        reck0, mem0 = RECK["n"], len(MEMS)
        aid, sc = open_date("scene-exit")
        say_lines(sc, 6)
        with contextlib.redirect_stdout(io.StringIO()):
            r = ns.close_for_exit()
        st, det = arc_row(aid)
        gap = det["next_date_min"] - NOW
        check("6a a date with real lines, quit mid-scene, is SETTLED with no "
              "model: the date is spent and the next one comes in 1-2 days",
              r == "date settled (no model)" and ns.live() is None
              and st == "active" and det["dates"] == 1
              and re_.DATE_GAP_MIN[0] <= gap <= re_.DATE_GAP_MIN[1],
              f"{r} {st} dates={det.get('dates')} gap={gap}")
        check("6b ...no act of two bodies was done, so it stands undecided",
              bool(det["history"]) and det["history"][0]["choice"] == "undecided"
              and "went" not in det["history"][0])
        check("6c ...and the exit skipped the reckoning and the memories "
              "(LLM-bound; a quit must not wait for them)",
              RECK["n"] == reck0 and len(MEMS) == mem0)
        check("6d ...the background slot is released", not ps.busy_cids())

        # 6e: no real line -> deferred
        aid, sc = open_date("scene-exit-empty")
        with contextlib.redirect_stdout(io.StringIO()):
            r = ns.close_for_exit()
        st, det = arc_row(aid)
        check("6e a date quit before its first line is DEFERRED, not counted",
              r == "date deferred" and det["dates"] == 0
              and det["next_date_min"] == NOW + re_.DATE_RETRY_MIN
              and ns.live() is None, f"{r} {det}")

        # 6f: the final meeting is never settled unread
        aid, sc = open_date("scene-exit-last", dates=3)
        say_lines(sc, 6)
        check("6f setup: it is the FINAL meeting", sc["date"]["last"] is True)
        with contextlib.redirect_stdout(io.StringIO()):
            r = ns.close_for_exit()
        st, det = arc_row(aid)
        check("6g the FINAL meeting is deferred on a quit - a fallback dice "
              "roll on a transcript nobody read is not a final answer",
              r == "date deferred" and st == "active" and det["dates"] == 3
              and det["next_date_min"] == NOW + re_.DATE_RETRY_MIN
              and det["outcome"] is None, f"{r} {st} {det}")

        # 6h: no scene at all
        ps.release_background()
        ns._scene = None
        check("6h no scene live: close_for_exit does nothing",
              ns.close_for_exit() == "no scene")

        # 6i: the world_manager path
        cbs = list(getattr(world_manager, "_exit_settle_callbacks", []))
        check("6i main.py registered the live-scene settle on the exit path",
              any(getattr(f, "__name__", "") == "_settle_live_scene_for_exit"
                  for f in cbs), str([getattr(f, "__name__", f) for f in cbs]))
        aid, sc = open_date("scene-exit-wm")
        say_lines(sc, 6)
        with contextlib.redirect_stdout(io.StringIO()):
            world_manager.run_exit_settle("probe")
        check("6j world_manager.run_exit_settle settles the live date",
              ns.live() is None and arc_row(aid)[1]["dates"] == 1)
        src_q = inspect.getsource(world_manager.schedule_shutdown)
        src_r = inspect.getsource(world_manager.schedule_restart)
        i_q = [src_q.find(k) for k in ("quiesce_for_exit(", "run_exit_settle(",
                                       "run_pre_save_hooks(",
                                       "checkpoint_now(",
                                       "for fn in _pre_exit_callbacks")]
        check("6k QUIT: the settle runs after the writers are quiet and BEFORE "
              "the pre-save hooks, the checkpoint and the DB close",
              all(x >= 0 for x in i_q) and i_q == sorted(i_q), str(i_q))
        i_r = [src_r.find(k) for k in ("quiesce_for_exit(", "run_exit_settle(",
                                       "checkpoint_now(",
                                       "for fn in _pre_exit_callbacks")]
        check("6l RESTART (a restore, a world switch) settles it too, before "
              "the DB closes", all(x >= 0 for x in i_r) and i_r == sorted(i_r),
              str(i_r))
        src_s = inspect.getsource(ns.close_for_exit)
        check("6m close_for_exit makes no model call (no reckoning, no memory "
              "thread, no verdict client)",
              "fire_reckoning" not in src_s and "generate_single" not in src_s
              and "close_date(conn, None" in src_s)
        main.fire_reckoning = _orig_reck
        main.generate_single_character_memory = _orig_mem
        ps.release_background()
        ns._scene = None

    # ======================================================================
    print("\n--- 7. the walk's top-up cap ---")
    # ======================================================================
    check("7a a talk's FIRST arrival tops the budget up; later walks buy "
          "nothing (the cap is one; scene_walk_probe pins the behaviour)",
          npc_scene.WALK_TOPUPS_PER_SCENE == 1,
          f"cap {npc_scene.WALK_TOPUPS_PER_SCENE}")

    # ======================================================================
    print("\n--- 8. needs reads: the column exists first ---")
    # ======================================================================
    def temp_col_there():
        try:
            conn.execute("MATCH (c:Character) RETURN c.temp_traits "
                         "ORDER BY c.id LIMIT 1")
            return True
        except Exception:
            return False

    sample = rows("MATCH (c:Character) WHERE c.dob IS NOT NULL "
                  "AND size(c.visible_traits) > 0 RETURN c.id "
                  "ORDER BY c.id LIMIT 1")
    if not sample:
        print("SKIP 8: no soul with traits and a birthday in this world.")
    else:
        S = sample[0][0]
        dropped = False
        if temp_col_there():
            try:
                conn.execute("ALTER TABLE Character DROP temp_traits")
                dropped = True
            except Exception as exc:
                print(f"SKIP 8: this Kuzu will not drop the column ({exc}).")
        else:
            dropped = True
        if dropped:
            tte._SCHEMA_INITIALIZED = False
            # bfab842c: the guard is now per CONNECTION, not per process -
            # forget it on this connection too, or sheet_for's ensure is a no-op.
            conn.__dict__.pop("_sov_ddl_temp_traits", None)
            check("8a control: with the column absent a raw read of it raises "
                  "(the 10-05 'Cannot find property temp_traits')",
                  not temp_col_there())
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                sheet = needs.sheet_for(conn, S, NOW)
            check("8b sheet_for ensures the column FIRST: the first read of "
                  "the session is a real sheet (traits, and an age)",
                  bool(sheet["traits"]) and sheet["age"] is not None,
                  f"{sheet}")
            check("8c ...no 'read skipped' line was printed",
                  "read skipped" not in buf.getvalue(), buf.getvalue()[:200])
            check("8d ...and the column is there now", temp_col_there())
finally:
    ie._execute = _orig_execute
    main.active_parley_members = set()
    try:
        drop_arcs()
        drop_minted_arcs()
        conn.execute("MATCH (e:EventNode) WHERE e.type = 'romance_arc' "
                     "AND e.state = 'probe_parked' SET e.state = 'active'")
    except Exception:
        pass
    for _cid in (C, T):
        try:
            set_dead(_cid, False)
        except Exception:
            pass
    ie._notes.clear()
    ie._date_holds.clear()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
