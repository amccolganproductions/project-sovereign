"""
opening_books_probe.py - the opening of the books (lord_day.hold_account_letter +
finance_elbow._opening_ask / on_arrival_delivered).

Offline, on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe opening_books_probe

THE LAW UNDER TEST
------------------
  A  THE HOLD     on the opening day with a steward, the January account letter is held
                  for him (held_for = his cid, held_until = now + 6 game hours); with no
                  steward nothing is held and the letter lies queued for the desk
  B  THE WAIT     the beat waits for the page's introduction, then INTRO_GAP_MIN more
  C  THE ASK      it fires once (never again); its `why` is plain facts naming the
                  chest and the steward's pick; the flags carry the letter id
  D  THE HAND     the hook puts the letter in the lord's hand; a lapsed hold asks nothing
"""
import contextlib
import io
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

import datetime  # noqa: E402

import main as m  # noqa: E402
import tick_engine  # noqa: E402

from db import door_locks  # noqa: E402
from db import location_chain  # noqa: E402
from db import finance_elbow  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import household_generator  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import lord_day  # noqa: E402
from db import post_engine  # noqa: E402
from db import probe_harness  # noqa: E402
from db import valet_engine  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = fn(*a, **kw)
    return res, buf.getvalue().splitlines()


probe_harness.assert_single_identity()
conn = m.conn

JAN1 = datetime.date(1066, 1, 1).toordinal()
FEB1 = datetime.date(1066, 2, 1).toordinal()
STRIKE = FEB1 * 1440 + 14 * 60          # first monthly account strikes 1066-02-01 (Jan 1 skips billing)
from db import opening_pace  # noqa: E402
NOW = STRIKE
_made0 = opening_pace.made
opening_pace.made = lambda *a, **k: None    # the one-visit-a-day counter has its own probe (restored in the finally)


def rows(q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


PID = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")[0][0]


def set_cursor(v):
    st = fe._load_state(conn)
    st["day"] = v
    fe._save_state(conn, st)


def fresh_world():
    """A new world has no account struck and no letter: clear what the master
    world's own boot already left (a ledger, its delivered letter)."""
    for l in post_engine.all_letters(conn):
        post_engine._detach_item(conn, l["id"])
        conn.execute("MATCH (i:ItemNode {id: $i}) DELETE i", {"i": l["id"]})
    conn.execute("MATCH (l:LedgerNode {kind: 'month'}) DELETE l")
    st = fe._load_state(conn)
    st.get("elbow_done", {}).clear()
    st.pop("elbow_intro_seen", None)
    fe._save_state(conn, st)


def strike():
    fresh_world()
    conn.execute("MATCH (g:GameState) SET g.current_date = date('1066-02-01'), g.current_time = 840")
    set_cursor(0)
    return quiet(lord_day.pass_, conn, [], STRIKE)


def account_letters():
    return [l for l in post_engine.all_letters(conn)
            if l.get("recipient_cid") == PID and l.get("origin") == "instrument"
            and l.get("intent") == "news" and l.get("sent_minute", 0) >= STRIKE - 1440]


# ---- stubs: no walls, no model, a controllable page ----------------------------
valet_blob = {"intro_done": False}
staged = []
real = {
    "valet_load": valet_engine._load, "page_of": household_generator.page_of,
    "locs": tick_engine._get_locations, "place": post_engine.place_of_char,
    "sealed": door_locks.sealed_against, "stage": ie._stage_arrival,
    "multi": None, "now_abs": post_engine._now_abs,
    "fort_room": ie.fort_of_room, "fort_loc": location_chain.fort_of_location,
}
valet_engine._load = lambda c: dict(valet_blob)
household_generator.page_of = lambda c, n: "page_stub"


def fake_stage(c, det, beat, locations, pid, events, p_room, cordial=False, now_min=0):
    staged.append({"det": det, "beat": beat})
    return "seek_player"


ie._stage_arrival = fake_stage


try:
    # ===== A  THE HOLD ==========================================================
    print("\n--- A: the hold ---")
    fresh_world()
    set_cursor(0)
    fe.daily_pass(conn, JAN1, [])
    check("A day-1 (1066-01-01) strikes 0 month ledgers and 0 account letters",
          not rows("MATCH (l:LedgerNode {kind: 'month'}) RETURN l.id") and not account_letters())
    r, slines = strike()
    st = fe._load_state(conn)
    stew = {tid: (v or {}).get("cid") for tid, v in (st.get("steward") or {}).items()}
    letters = account_letters()
    held = [l for l in letters if l.get("held_for")]
    check("A the opening account is struck", r["opening"], str(r))
    check("A the world has a steward and an account letter", bool(stew) and bool(letters),
          str((stew, len(letters), slines)))
    check("A the account letter is held for the steward, six game hours",
          len(held) == 1 and held[0]["held_for"] in stew.values()
          and held[0]["held_until"] == NOW + lord_day.OPENING_HOLD_MIN
          and held[0]["state"] == "queued", str(held))
    if not held:
        print(f"ABORT: no held letter: {slines} {[(l.get('sender_cid'),l.get('state'),l.get('origin'),l.get('intent')) for l in letters]} {stew}")
        raise SystemExit(1)
    LID = held[0]["id"]
    TID = next((t for t, c in stew.items() if held and c == held[0]["held_for"]), "")
    g_a = ((st.get("officer_goals") or {}).get(TID) or {}).get("steward")
    h_a = ((st.get("elbow_holds") or {}).get(TID) or {}).get("steward")
    check("A the strike's steward ask (if any; a building ask goes by letter, unheld) is held from THIS minute for the walk-up",
          (not g_a) or (g_a.get("kind") in finance_elbow.BUILDING_KINDS and not h_a)
          or (g_a.get("kind") not in finance_elbow.BUILDING_KINDS and h_a and h_a.get("until_min") == NOW + finance_elbow.HOLD_MIN
                        and h_a.get("sig") == finance_elbow.goal_sig(g_a)
                        and finance_elbow.opening_waiting(NOW + 1)),
          str((g_a, h_a)))
    print(f"(day-one steward ask in this world: {g_a})")

    # a world with no steward: nothing held
    saved_steward = st.get("steward")
    st2 = fe._load_state(conn)
    st2["steward"] = {}
    fe._save_state(conn, st2)
    # release the held letter first so only the no-steward call is under test
    held_l = post_engine.load_letter(conn, LID)
    held_l["held_for"], held_l["held_until"] = "", 0
    post_engine.save_letter(conn, held_l)
    res_nh, _ = quiet(lord_day.hold_account_letter, conn, NOW)
    check("A no steward: the letter is not held (it goes to the desk)",
          res_nh == "" and not post_engine.load_letter(conn, LID).get("held_for"), str(res_nh))
    st3 = fe._load_state(conn)
    st3["steward"] = saved_steward
    fe._save_state(conn, st3)
    held_l = post_engine.load_letter(conn, LID)
    held_l["held_for"], held_l["held_until"] = stew[TID], NOW + lord_day.OPENING_HOLD_MIN
    post_engine.save_letter(conn, held_l)

    # ===== B  THE WAIT FOR THE PAGE'S INTRO ====================================
    print("\n--- B: the wait ---")
    CID = stew[TID]
    tick_engine._get_locations = lambda: {PID: "room_lord", CID: "room_steward"}
    post_engine.place_of_char = lambda c, cid: "FORT_X"
    # finance_elbow's roof check asks where the two STAND (idle_engine.fort_of_room
    # over their rooms, station-follows-title 10-19): the fake rooms are in FORT_X.
    ie.fort_of_room = lambda c, n, *a, **k: "FORT_X" if n else None
    # ...and the walk-up's own "on this fort's ground" test (P3.5, location_chain) reads the same fake rooms
    location_chain.fort_of_location = lambda c, n, *a, **k: "FORT_X" if n else None
    door_locks.sealed_against = lambda *a, **k: False

    def elbow(now):
        staged.clear()
        res, lines = quiet(finance_elbow.pass_, conn, [], now)
        return res, lines

    valet_blob["intro_done"] = False
    res, lines = elbow(NOW)
    check("B the page's introduction not yet done: the books wait",
          not res and not staged, str((res, lines)))
    valet_blob["intro_done"] = True
    check("B day one: opening_pace closes day one before day 2 09:00",
          opening_pace.closed(JAN1 * 1440 + 14 * 60 + 600))
    res, lines = elbow(NOW + 10)
    check("B intro just over: still INTRO_GAP_MIN to wait", not res and not staged, str(lines))
    res, lines = elbow(NOW + 10 + finance_elbow.INTRO_GAP_MIN)
    check("B after the gap the steward walks up", bool(res) and len(staged) == 1,
          str((res, lines)))

    # ===== C  THE ASK ==========================================================
    print("\n--- C: the ask ---")
    det = staged[0]["det"] if staged else {}
    beat = staged[0]["beat"] if staged else {}
    fl = beat.get("flags") or {}
    check("C the steward is the one who comes", det.get("cid") == CID, str(det))
    check("C flags carry the letter id and the ask key",
          (fl.get("opening_books") or {}).get("letter_id") == LID
          and (fl.get("steward_ask") or {}).get("key") == f"opening_books|{TID}", str(fl))
    why = beat.get("why") or ""
    print(f"(opening why: {why})")
    check("C the why is plain facts of the chest, no speech marks",
          "January account" in why and "chest" in why and '"' not in why, why)
    goal = ((fe._load_state(conn).get("officer_goals") or {}).get(TID) or {}).get("steward")
    check("C the why names his pick when he has one, asks nothing when he has none",
          ((not goal or goal.get("kind") in finance_elbow.BUILDING_KINDS)
           and "would ask" not in why and "begin the" not in why)
          or (goal and goal.get("kind") not in finance_elbow.BUILDING_KINDS and "would ask" in why), why)
    he_ = finance_elbow._pron(conn, CID)[0]
    check("C the why speaks of the steward by her/his own pronoun",
          why.startswith(f"{he_} is the steward"), why[:60])
    check("C the opening is latched at DELIVERY, not at staging",
          f"opening_books|{TID}" not in (fe._load_state(conn).get("elbow_done") or {}))
    res, lines = elbow(NOW + 400)
    check("C never asked again", not res and not staged, str((res, lines)))

    # ===== D  THE HAND =========================================================
    print("\n--- D: the hand-over ---")
    evs = []
    ok, _ = quiet(finance_elbow.on_arrival_delivered, conn, fl, PID, NOW + 200, evs)
    after = post_engine.load_letter(conn, LID)
    check("D the hook puts the letter in the lord's hand",
          ok and after.get("state") == "delivered_hand" and not after.get("held_for")
          and any("hand" in str(e) for e in evs), str((ok, after.get("state"), evs)))
    owned = rows("MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id",
                 {"c": PID, "i": LID})
    check("D the lord holds it", bool(owned))
    check("D delivery latches the opening done",
          f"opening_books|{TID}" in (fe._load_state(conn).get("elbow_done") or {}))

    # a lapsed hold asks nothing (fresh key, letter re-held but expired)
    st4 = fe._load_state(conn)
    st4.get("elbow_done", {}).pop(f"opening_books|{TID}", None)
    fe._save_state(conn, st4)
    l2 = post_engine.load_letter(conn, LID)
    l2["state"], l2["held_for"], l2["held_until"] = "queued", CID, NOW + 5
    post_engine.save_letter(conn, l2)
    res, lines = elbow(NOW + 900)
    check("D a lapsed hold (letter gone to the desk) asks nothing", not res and not staged,
          str((res, lines)))

    # ===== E  THE ASK IS RAISED IN PERSON FIRST (bug inbox 10-31) ===============
    # The docket's own title, its steward, and an ask of ours (any world).
    print("\n--- E: the ask withheld until raised ---")
    from db import council_session as cs
    from db import drama_engine as de
    from db import finance_matters as fmat
    from db import finance_sweep as fsw
    from db import matters
    DT = matters.council_title_id(conn, PID) or TID
    stE = fe._load_state(conn)
    SCID = ((stE.get("steward") or {}).get(DT) or {}).get("cid") or CID
    CLOCK = int(de.now_abs(conn))          # the docket reads the world's own clock
    MID = f"fiscal:{DT}:steward_ask"
    GOAL = {"officer": "steward", "kind": "set_tax", "args": {"rate": "light"},
            "why": "unrest"}

    def seed_goal(hold_at=None, raised=False):
        st_ = fe._load_state(conn)
        st_.setdefault("officer_goals", {})[DT] = {"steward": dict(GOAL)}
        st_.setdefault("elbow_holds", {}).pop(DT, None)
        if hold_at is not None:
            finance_elbow.mint_holds(conn, st_, DT, {}, st_["officer_goals"][DT],
                                     hold_at, PID)
            if raised:
                st_["elbow_holds"][DT]["steward"]["raised"] = True
        fe._save_state(conn, st_)
        matters.bump_epoch()

    def docket_ids():
        return [m_["id"] for m_ in matters.docket(conn, PID)]

    def acute_keys():
        st_ = fe._load_state(conn)
        return [f[0] for f in fmat.all_acute_matters(conn, st_, {"id": DT},
                                                     cs.fiscal_blobs(conn, DT),
                                                     CLOCK // 1440)]

    # an old save: an ask, no hold - in the docket at once, as before
    seed_goal(None)
    check("E an old save (no hold): the steward's ask stands in the docket",
          MID in docket_ids() and "steward_ask" in acute_keys(), str(acute_keys()))
    # a fresh ask with its hold: withheld everywhere
    seed_goal(CLOCK)
    held_st = fe._load_state(conn)
    check("E a new ask mints a six-hour hold for its officer",
          ((held_st.get("elbow_holds") or {}).get(DT) or {}).get("steward", {}).get("until_min")
          == opening_pace.anchor(CLOCK) + finance_elbow.HOLD_MIN,    # re-anchored on day one
          str(held_st.get("elbow_holds")))
    ids = docket_ids()
    summ = matters.summary(conn, PID)
    waiting = [m_ for m_ in matters.cached_docket(conn, PID)
               if m_["kind"] != "sentence" and not m_["tabled"]
               and not (m_.get("deferred_until") or 0) > CLOCK // 1440]
    check("E withheld: not in the docket, not in the council's fiscal source",
          MID not in ids and "steward_ask" not in acute_keys(), str((ids, acute_keys())))
    check("E withheld: the count and the list agree (no ghost count)",
          summ["count"] == len(waiting), str((summ, len(waiting))))
    check("E withheld: not in the Economy book's officers' asks",
          "steward" not in fsw._unwithheld_goals(conn, fe._load_state(conn), DT))
    # an unchanged ask next month keeps its hold; a raised one stays raised
    st_m = fe._load_state(conn)
    before = dict(st_m["elbow_holds"][DT]["steward"])
    finance_elbow.mint_holds(conn, st_m, DT, st_m["officer_goals"][DT],
                             st_m["officer_goals"][DT], CLOCK + 50, PID)
    check("E an unchanged ask is not held again", st_m["elbow_holds"][DT]["steward"] == before)

    # raised at delivery: in the docket, and the walk-up's matter offer present
    fl_e = {"elbow_hold": {"title_id": DT, "office": "steward",
                           "key": f"goal|{DT}|steward|x", "sig": finance_elbow.goal_sig(GOAL)}}
    ep0 = matters.epoch()
    quiet(finance_elbow.on_arrival_raised, conn, fl_e, CLOCK + 5)
    check("E delivery raises the ask and tells the docket's caches",
          MID in docket_ids() and matters.epoch() > ep0
          and f"goal|{DT}|steward|x" in (fe._load_state(conn).get("elbow_done") or {}))
    offer, _ = quiet(finance_elbow.matter_offer, conn, fl_e, PID, SCID)
    check("E the walk-up carries the matter with its own verbs",
          bool(offer) and offer["id"] == MID and offer["cid"] == SCID
          and any(v["enabled"] for v in offer["verbs"]), str(offer))
    # settled in the walk-up (the parley chip's door: resolve_chip -> act)
    rc, _ = quiet(matters.resolve_chip, conn, PID, SCID, MID, "decree")
    act_r, alines = quiet(matters.act, conn, None, MID, "decree", (rc or {}).get("args"),
                          skip=matters._PARLEY_SKIP, light=True) if rc.get("ok") else (rc, [])
    st_s = fe._load_state(conn)
    check("E decreed in the walk-up: gone from the docket, the ask answered",
          act_r.get("ok") and MID not in docket_ids()
          and "steward" not in ((st_s.get("officer_goals") or {}).get(DT) or {}),
          str((rc, act_r, alines[-3:])))

    # a lapsed hold releases it (and the sweep tells the caches)
    seed_goal(CLOCK - finance_elbow.HOLD_MIN - 10)
    st_l = fe._load_state(conn)          # (a hold minted on day one is anchored: lapse it by hand)
    st_l["elbow_holds"][DT]["steward"]["until_min"] = CLOCK - 10
    fe._save_state(conn, st_l)
    matters.bump_epoch()
    check("E a lapsed hold: the ask is in the docket", MID in docket_ids())
    finance_elbow._LAPSE.update(next=None, booted=True)
    moved, _ = quiet(finance_elbow.sweep_holds, conn, CLOCK)
    h_l = fe._load_state(conn)["elbow_holds"][DT]["steward"]
    check("E the sweep marks the lapse", moved and h_l.get("raised") and h_l.get("lapsed"),
          str(h_l))
    # a works ask whose county already builds is not asked twice
    check("E a works ask with a work under way is not asked again",
          fmat._works_underway({"kind": "start_work", "args": {"county_id": "c1", "key": "mill"}},
                               {"c1": {"works": {"active": {"key": "granary"}}}})
          and not fmat._works_underway({"kind": "start_work",
                                        "args": {"county_id": "c1", "key": "mill"}},
                                       {"c1": {"works": {"active": {}}}}))

    # ===== F  THE WALK-UP OF A LATER MONTH ======================================
    print("\n--- F: a later month's walk-up ---")
    tick_engine._get_locations = lambda: {PID: "room_lord", SCID: "room_steward"}
    seed_goal(NOW + 2000)
    res, lines = elbow(NOW + 2010)
    fl_f = (staged[0]["beat"].get("flags") or {}) if staged else {}
    why_f = (staged[0]["beat"].get("why") or "") if staged else ""
    print(f"(month ask why: {why_f})")
    check("F the steward walks up with his month's ask",
          bool(res) and (staged[0]["det"].get("cid") if staged else "") == SCID
          and (fl_f.get("elbow_hold") or {}).get("office") == "steward", str((res, lines)))
    check("F the why is plain facts in the officer's pronoun, no speech marks",
          why_f.startswith(finance_elbow._pron(conn, SCID)[0] + " is the steward")
          and "render" in why_f and '"' not in why_f, why_f)
    check("F staging does not latch it; the ask stays withheld until delivery",
          (fl_f.get("elbow_hold") or {}).get("key", "?") not in
          (fe._load_state(conn).get("elbow_done") or {})
          and finance_elbow.withheld(fe._load_state(conn), DT, "steward", NOW + 2011))
    res, _ = elbow(NOW + 2020)
    check("F not staged twice inside RETRY_MIN", not res and not staged)
    # (R4-P8: the boot sweep now carries a held opening letter too; the day-one letter of sections A-D is
    # long over by this reboot, so it is let go - this section is about the walk-up's staging, not the post)
    for l_old in post_engine.all_letters(conn):
        if l_old.get("held_for"):
            l_old["held_for"], l_old["held_until"] = "", 0
            post_engine.save_letter(conn, l_old)
    # a reboot mid-walk-up: the staging is cleared, so it is tried again
    finance_elbow._LAPSE.update(next=None, booted=False)
    saved_live = dict(ie._live_approaches)
    ie._live_approaches.clear()
    quiet(finance_elbow.sweep_holds, conn, NOW + 2030)
    ie._live_approaches.update(saved_live)
    check("F a boot with no live approach clears the stale staging",
          (fl_f.get("elbow_hold") or {}).get("key", "?") not in
          (fe._load_state(conn).get("elbow_staged") or {}))
    # a sealed door: the ask goes to the docket at once
    seed_goal(NOW + 3000)
    door_locks.sealed_against = lambda *a, **k: True
    res, lines = elbow(NOW + 3010)
    door_locks.sealed_against = lambda *a, **k: False
    h_d = fe._load_state(conn)["elbow_holds"][DT]["steward"]
    check("F a door sealed against him lapses the hold at once",
          not res and not staged and h_d.get("raised") and h_d.get("lapsed"), str((h_d, lines)))
    # the officer walking elsewhere: he waits, the ask stays withheld
    seed_goal(NOW + 4000)
    ie._note(SCID)["goto"] = {"room_id": "elsewhere"}
    res, _ = elbow(NOW + 4010)
    ie._note(SCID).pop("goto", None)
    check("F an officer walking elsewhere does not walk up (yet)",
          not res and not staged
          and finance_elbow.withheld(fe._load_state(conn), DT, "steward", NOW + 4010))
    # ===== G  DEFECTS OF THE DIFF REVIEW (D1) ====================================
    print("\n--- G: second title, idle marshal, carrier fallback, boot ---")
    MCID = finance_elbow._officer_cid(conn, PID, "marshal")
    ALL_LOCS = {PID: "room_lord", SCID: "room_steward"}
    if MCID:
        ALL_LOCS[MCID] = "room_marshal"
    tick_engine._get_locations = lambda: dict(ALL_LOCS)

    # G1  a title the docket does not build the officers' asks for gets no hold
    st_g = fe._load_state(conn)
    st_g.setdefault("elbow_holds", {}).pop("ZZ_secondary_title", None)
    finance_elbow.mint_holds(conn, st_g, "ZZ_secondary_title", {}, {"steward": dict(GOAL)},
                             CLOCK, PID)
    check("G a secondary title gets no hold (nothing would ever raise it)",
          "ZZ_secondary_title" not in (st_g.get("elbow_holds") or {}),
          str(st_g.get("elbow_holds")))

    # G2  the steward away on an errand: the marshal's withheld ask still walks up
    if MCID:
        st_g = fe._load_state(conn)
        st_g.setdefault("officer_goals", {})[DT] = {"steward": dict(GOAL),
                                                    "marshal": {"officer": "marshal",
                                                                "kind": "patrol_road",
                                                                "args": {}, "why": "banditry"}}
        st_g.setdefault("elbow_holds", {}).pop(DT, None)
        finance_elbow.mint_holds(conn, st_g, DT, {}, st_g["officer_goals"][DT], NOW + 5000, PID)
        st_g.get("elbow_staged", {}).clear()
        fe._save_state(conn, st_g)
        matters.bump_epoch()
        ie._note(SCID)["goto"] = {"room_id": "elsewhere"}
        res, lines = elbow(NOW + 5010)
        ie._note(SCID).pop("goto", None)
        fl_g = (staged[0]["beat"].get("flags") or {}) if staged else {}
        check("G the steward on an errand does not starve the marshal's walk-up",
              bool(res) and (fl_g.get("elbow_hold") or {}).get("office") == "marshal"
              and (staged[0]["det"].get("cid") if staged else "") == MCID, str((res, lines)))
    else:
        check("G (no marshal in this world: the starvation case is not reachable)", True)

    # G3  the steward found by the fallback (no state['steward'] record) is not lapsed
    st_g = fe._load_state(conn)
    saved_rec = (st_g.get("steward") or {}).get(DT)
    FCID = finance_elbow._officer_cid(conn, PID, "steward")
    if FCID and FCID != PID:
        ALL_LOCS[FCID] = "room_steward"
        (st_g.get("steward") or {}).pop(DT, None)
        st_g.setdefault("officer_goals", {})[DT] = {"steward": dict(GOAL)}
        st_g.setdefault("elbow_holds", {}).pop(DT, None)
        st_g.get("elbow_staged", {}).clear()
        finance_elbow.mint_holds(conn, st_g, DT, {}, st_g["officer_goals"][DT], NOW + 6000, PID)
        fe._save_state(conn, st_g)
        res, lines = elbow(NOW + 6010)
        h_f = (fe._load_state(conn).get("elbow_holds") or {}).get(DT, {}).get("steward") or {}
        check("G a fallback-found steward carries the ask; the hold is not lapsed",
              bool(res) and not h_f.get("lapsed") and not h_f.get("raised"), str((res, h_f, lines)))
        st_g = fe._load_state(conn)
        if saved_rec is not None:
            st_g.setdefault("steward", {})[DT] = saved_rec
        fe._save_state(conn, st_g)
    else:
        check("G (no council steward by role: the fallback case is not reachable)", True)

    # G4  a reload on day one before the steward's walk-up: the books are still awaited
    st_g = fe._load_state(conn)
    st_g.get("elbow_done", {}).pop(f"opening_books|{TID}", None)
    fe._save_state(conn, st_g)
    l_b = post_engine.load_letter(conn, LID)
    l_b["state"], l_b["held_for"], l_b["held_until"] = "queued", CID, NOW + 20000
    post_engine.save_letter(conn, l_b)
    finance_elbow._OPENING_WAIT["until"] = 0
    finance_elbow._LAPSE.update(next=None, booted=False)
    quiet(finance_elbow.sweep_holds, conn, NOW + 100)
    check("G a boot restores the opening wait from the held January letter",
          finance_elbow.opening_waiting(NOW + 100)
          and not finance_elbow.opening_waiting(NOW + 20001),
          str(finance_elbow._OPENING_WAIT))
    finance_elbow._OPENING_WAIT["until"] = 0

    # leave the world's own asks as they were found
    st_end = fe._load_state(conn)
    (st_end.get("officer_goals") or {}).pop(DT, None)
    (st_end.get("elbow_holds") or {}).pop(DT, None)
    fe._save_state(conn, st_end)
finally:
    opening_pace.made = _made0
    valet_engine._load = real["valet_load"]
    household_generator.page_of = real["page_of"]
    tick_engine._get_locations = real["locs"]
    post_engine.place_of_char = real["place"]
    ie.fort_of_room = real["fort_room"]
    location_chain.fort_of_location = real["fort_loc"]
    door_locks.sealed_against = real["sealed"]
    ie._stage_arrival = real["stage"]

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
