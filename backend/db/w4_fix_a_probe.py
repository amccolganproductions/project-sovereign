"""
Wave 4 gate fixes — Part A: SCENE TEARDOWN AND THE ONE ROLL (A1-A8).

Every check below FAILS without the corresponding fix and PASSES with it:
  A1 (N1+C3) Conception roll deduplicated via rolled=sess.bed_rolled_with on
             every release path (_let_go_of, _release_member, dungeon._loose_hands,
             and background _walk_ch == 'walk' approach/door out of a coupling).
  A2 (N1)    Physical walk-out (leave_room) closes a 2-person coupled scene as
             "they parted" (interrupted: no hour abed, dressed at once, 1 roll);
             stationary farewell (end_parley_requested alone) keeps its hour abed.
  A3 (N2+C2) close_for_exit on a LIVE scene: runs date/recruit block while live
             intimacy is still visible, then closes live couplings (1 roll, U2),
             then releases holds and dresses every member (no pre-release no-op).
  A4 (C1+N3) Background scene speaker offering a hold to a room bystander never
             settles mechanically: invites via turn_invites -> _seat_invited
             (unfree_why + held/abed/busy + can_join) and holds offer for her
             turn (or pops offer on refusal). Also npc_scene.close() releases
             any hold a member still has with a non-member (never the lord).
  A5 (N5)    3+ soul scene ending abed: _settle_intimacy/_settle_lie_together
             record both a_id and b_id (not 'a|b', which conceive() reserves);
             _abed_cids contains only who coupled, non-abed members are released
             and dressed without dressing the abed pair at minute 0.
  A6 (C4)    Bare souls never stranded: _release_member dresses even when
             done==[], parley_turn background leave_room loop dresses leaver +
             released partner, dungeon._loose_hands dresses released partner,
             and failed scene walks ('the walk to ...') never enter _abed_hour.
  A7 (N7)    Background scene door act bills 0 minutes (bill=bool(full_brackets));
             player parley door act still bills >= 1 minute.
  A8 (N8)    THE LORD'S WORD STANDS covers 'fetch': a lesser noble's fetch
             cannot clear the lord's standing order on a servant.

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe w4_fix_a_probe
"""
import contextlib
import datetime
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

import main                      # noqa: E402
import move_engine               # noqa: E402
import parley_session as ps      # noqa: E402
import parley_turn               # noqa: E402
from db import deed_menu, dressing, dungeon, eyeshot, handshake  # noqa: E402
from db import lifecycle_engine, noble_travel, npc_scene         # noqa: E402
from db import outfit_store, pose_book, probe_fixtures           # noqa: E402
from db import romance_engine, verb_law, wardrobe                # noqa: E402
from db import door_locks as dl          # noqa: E402
from db import door_state as ds          # noqa: E402
from db import drama_engine as de        # noqa: E402
from db import errand_engine as ee       # noqa: E402
from db import idle_engine as ie         # noqa: E402
from db import name_knowledge as nk      # noqa: E402
from db import order_engine as oe        # noqa: E402
from db import probe_harness as ph       # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
LOC = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


def now():
    return de.now_abs(conn)


probe_fixtures.step_to_ordinary_day(conn, "w4_fix_a")
ph.set_clock(conn, 11 * 60)              # mid-morning: rota has all awake
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
PLAYER = {"id": pid, "name": pname, "roles": ["Player"]}
fort = noble_travel._fort_of(pid)
bed = rows("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
           "RETURN r.id ORDER BY r.id LIMIT 1", {"id": pid})
SOLAR = bed[0][0] if bed else None
EXITS = [o for o, is_room, _lk in dl._room_exits(conn, SOLAR) if is_room] \
    if SOLAR else []
NEAR = [o for o in EXITS if dl.bar_side(conn, SOLAR, o) == SOLAR]
assert SOLAR and NEAR, f"no barrable solar in this world: {SOLAR} {EXITS}"
OUT = NEAR[0]

roster = de._load_roster(conn, fort)
fit = [m for m in roster if not m.get("is_placeholder") and m["cid"] != pid
       and not m.get("is_player") and npc_scene._fit_to_speak(conn, m["cid"])]
ranks = eyeshot._station_ranks(conn, [m["cid"] for m in fit])
nobles = sorted((m for m in fit if ranks.get(m["cid"], 0) >= 4),
                key=lambda m: (-ranks[m["cid"]], m["cid"]))
assert nobles, "no noble soul fit to speak"
LADY = nobles[0]
low = [m for m in fit if ranks.get(m["cid"], 0) < min(4, ranks[LADY["cid"]])]
assert len(low) >= 4, f"need 4 servants, got {len(low)}"
L, A, B, C, D = (x["cid"] for x in (LADY, low[0], low[1], low[2], low[3]))
CAST = [L, A, B, C, D]
NAME = {x["cid"]: x["name"] for x in (LADY, low[0], low[1], low[2], low[3])}
SOUL = {c: {"cid": c, "name": NAME[c]} for c in CAST}

_today, _ = de.game_clock(conn)
for c, g in ((L, "Female"), (A, "Male"), (B, "Female"), (C, "Female"), (D, "Male")):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gender = $g, c.dob = $d",
                 {"id": c, "g": g, "d": datetime.date(_today.year - 30, 1, 1)})
for x in CAST:
    for y in CAST:
        if x != y:
            nk.ensure_knows_name(conn, x, y, "probe", now())
_, _npcs = main.fetch_characters(conn, scene_ids=set(CAST))
NPC = {n["id"]: n for n in _npcs}
check("0. setup: cast sheets & solar ready",
      all(c in NPC for c in CAST) and bool(SOLAR and OUT))


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]


class _Fake:
    def __init__(self, acts=(), leave_room=False):
        body = {"thought": "t", "acts": list(acts), "speech": "Aye, so.",
                "beat": "", "feelings": [], "mood": None, "voice": "normal",
                "leave_room": bool(leave_room), "order": None, "resolve": None,
                "order_response": None, "note_to_self": None,
                "stated_facts": {}, "change_clothing": None}
        self.chat = type("C", (), {})()
        self.chat.completions = type("X", (), {
            "create": lambda _s, **kw: _Resp(json.dumps(body))})()


def worn_of(cid):
    rec = outfit_store.load_outfit(conn, cid) or {}
    return {s: i for s, i in (rec.get("worn") or {}).items() if i}


def strip(*cids):
    ok = True
    for c in cids:
        if not worn_of(c):
            outfit_store.ensure_dressed(conn, c)
            wardrobe.ensure(conn, c)
            if not worn_of(c):
                dressing.redress(conn, c, locations=LOC)
        dressing.undress(conn, c, locations=LOC)
        ok = ok and not worn_of(c)
    return ok


def place(room, *cids):
    for c in cids:
        move_engine._write_both(c, room)
        LOC[c] = room
        pose_book.release(conn, c)


def couple(a, b, nature="coupling"):
    ie.begin_pose(conn, "embrace", [a, b], now(), LOC)
    ie.set_pose_nature(a, nature)


def held_between(x, y):
    return (y in ((ie.pose_of(x) or {}).get("partners") or [])
            or y in ie.walking_holds_of(x) or x in ie.walking_holds_of(y))


def make_scene(cids, room=SOLAR, tone="proposition", t0=None, **kw):
    t0 = now() if t0 is None else t0
    sess = ps.NpcParley(list(cids))
    sess.history = [(NM_OF(cids[0]), "A word.")]
    sc = {"tone": tone, "tone_extra": "", "a": {"cid": cids[0], "name": NM_OF(cids[0])},
          "b": {"cid": cids[1], "name": NM_OF(cids[1])},
          "joiners": [{"cid": c, "name": NM_OF(c)} for c in cids[2:]],
          "sess": sess, "fort": fort, "room": room, "turns": {c: 0 for c in cids},
          "max_turns": 8, "opened_min": t0, "last_now_min": t0, "real_lines": 2,
          "last_speaker": cids[0], "opening": "", "reason": "probe",
          "recruit_ctx": None, "question_ctx": None, "blackmail_id": None,
          "walks": 0, "walk": None, "proposal": None, "consent_settled": True,
          "lines": ["A word."], "line_by": [cids[0]], "line_low": [False],
          "line_stage": [False], "line_heard": [False], "hist_heard": [False],
          "line_ears": [set(cids)], "key": f"{cids[0]}|{cids[1]}",
          "labels": {}, "bystanders": [], "left": [], "left_names": {},
          "join_next": [], "join_openings": {}, "spoke_seq": {cids[0]: 1},
          "seq": 1, "tell_deed": None, "tell_from": None, "threshold": None}
    sc.update(kw)
    npc_scene._scene = sc
    return sc


def NM_OF(cid):
    return NAME.get(cid, cid)


def run_turn(speaker, cast_ids, acts=(), leave_room=False, sess=None,
             present=(), scene_acts=True, full_brackets=False, player=None):
    cast = [NPC[c] for c in [speaker] + [x for x in cast_ids if x != speaker]]
    allc = cast + [NPC[c] for c in present if c not in cast_ids]
    s = sess if sess is not None else ps.NpcParley([c["id"] for c in cast])
    with contextlib.redirect_stdout(io.StringIO()):
        return parley_turn.resolve_turn(
            main, conn, _Fake(acts, leave_room=leave_room), player, cast,
            {c["id"]: c for c in cast}, allc, NPC[speaker],
            {"bid": 10, "interrupt": False, "motive": "x"},
            actor=None, source_text=None, trade_side_effects=False,
            full_brackets=full_brackets, scene_acts=scene_acts,
            sess=s, tag="probe"), s


def close_quiet(reason):
    with contextlib.redirect_stdout(io.StringIO()):
        npc_scene.close(reason)


def reset_all():
    npc_scene.drop_job("probe reset")
    npc_scene._scene = None
    ps.release_background()
    ie._held_poses.clear()
    ie._notes.clear()
    ie._pair_release_due.clear()
    main.active_parley_members.clear()
    oe._save(conn, {})
    ds.clear(conn, SOLAR, OUT)
    _rolls.clear()
    for c in CAST:
        pose_book.release(conn, c)


# Stub lifecycle_engine.consummate (NOT handshake.conceive) so handshake.conceive's
# REAL `rolled` deduplication and `"a|b"` key recording are exercised end-to-end!
_rolls = []
_orig_consummate = lifecycle_engine.consummate
_orig_asleep_vl = verb_law._asleep
_orig_is_asleep = ie._is_asleep
_orig_mem = main.generate_single_character_memory
_orig_reck = main.fire_reckoning
_orig_rt = parley_turn.resolve_turn

try:
    lifecycle_engine.consummate = lambda conn_, a_, b_, seed_, p=None: (
        _rolls.append((a_, b_, seed_, p)), None)[1]
    verb_law._asleep = lambda conn_, cid_, now_: False
    ie._is_asleep = lambda member, hour, day_key: False
    main.generate_single_character_memory = lambda *a, **kw: None
    main.fire_reckoning = lambda **kw: None
    place(OUT, pid)

    # =========================================================================
    # A1 (N1 + C3): conception roll deduplicated on EVERY release path
    # =========================================================================
    # A1a: background leave_room -> _let_go_of records "A|B" in sess.bed_rolled_with;
    # re-coupling in the same talk rolls 0 extra times.
    reset_all()
    place(SOLAR, A, B)
    couple(A, B)
    sess_1a = ps.NpcParley([A, B])
    run_turn(B, [A, B], leave_room=True, sess=sess_1a)
    _key_ab = "|".join(sorted((A, B)))
    check("A1a. background leave_room records pair key in sess.bed_rolled_with and rolls once",
          len(_rolls) == 1 and _key_ab in sess_1a.bed_rolled_with,
          f"rolls={_rolls} rolled={sess_1a.bed_rolled_with}")
    couple(A, B)
    run_turn(B, [A, B], leave_room=True, sess=sess_1a)
    check("A1a2. re-coupling and leaving again in same talk never rolls twice (U2)",
          len(_rolls) == 1, f"rolls={_rolls}")

    # A1b: _depart -> _release_member passes rolled=sess.bed_rolled_with
    reset_all()
    place(SOLAR, A, B, C)
    sc_1b = make_scene([A, B, C], SOLAR, "talk")
    couple(A, B)
    with contextlib.redirect_stdout(io.StringIO()):
        npc_scene._depart(conn, sc_1b, B, "they took their leave")
    check("A1b. _depart/_release_member records pair key in sess.bed_rolled_with and rolls once",
          len(_rolls) == 1 and _key_ab in sc_1b["sess"].bed_rolled_with,
          f"rolls={_rolls} rolled={sc_1b['sess'].bed_rolled_with}")
    couple(A, B)
    with contextlib.redirect_stdout(io.StringIO()):
        npc_scene._release_member(conn, B, now(), "again", player_id=pid,
                                  rolled=sc_1b["sess"].bed_rolled_with)
    check("A1b2. second release with same rolled set never rolls twice",
          len(_rolls) == 1, f"rolls={_rolls}")

    # A1c: dungeon._loose_hands threads live scene's sess.bed_rolled_with
    reset_all()
    place(SOLAR, A, B, C)
    sc_1c = make_scene([A, B, C], SOLAR, "talk")
    couple(A, B)
    strip(A, B)
    with contextlib.redirect_stdout(io.StringIO()):
        dungeon._loose_hands(conn, B)
    check("A1c. dungeon._loose_hands rolls once and records pair key in live scene's bed_rolled_with",
          len(_rolls) == 1 and _key_ab in sc_1c["sess"].bed_rolled_with,
          f"rolls={_rolls} rolled={sc_1c['sess'].bed_rolled_with}")
    # A6c (bonus): partner left behind in the continuing 3-person talk is dressed!
    check("A6c. dungeon._loose_hands dresses both arrested soul and released partner",
          bool(worn_of(A)) and bool(worn_of(B)),
          f"wornA={bool(worn_of(A))} wornB={bool(worn_of(B))}")
    # Re-couple in the same still-live scene and arrest again -> no second roll
    sc_1c2 = make_scene([A, B, C], SOLAR, "talk")
    sc_1c2["sess"].bed_rolled_with.add(_key_ab)
    couple(A, B)
    with contextlib.redirect_stdout(io.StringIO()):
        dungeon._loose_hands(conn, B)
    check("A1c2. dungeon._loose_hands does not roll twice when pair already rolled in talk",
          len(_rolls) == 1, f"rolls={_rolls}")

    # A1d (C3): background _walk_ch == "walk" (approach a 3rd soul) mid-coupling rolls ONCE
    reset_all()
    place(SOLAR, A, B, C)
    couple(A, B)
    sess_1d = ps.NpcParley([A, B, C])
    run_turn(B, [A, B, C], acts=[{"verb": "approach", "target": C}], sess=sess_1d)
    check("A1d. background approach to 3rd soul mid-coupling rolls ONCE (not zero via moved)",
          len(_rolls) == 1 and not held_between(A, B)
          and _key_ab in sess_1d.bed_rolled_with,
          f"rolls={_rolls} held={held_between(A, B)} rolled={sess_1d.bed_rolled_with}")
    couple(A, B)
    run_turn(B, [A, B, C], acts=[{"verb": "approach", "target": C}], sess=sess_1d)
    check("A1d2. repeating approach in same talk never rolls twice",
          len(_rolls) == 1, f"rolls={_rolls}")

    # =========================================================================
    # A2 (N1 second half): physical walk-out vs stationary farewell
    # =========================================================================
    reset_all()
    place(SOLAR, A, B)
    strip(A, B)
    sc_2a = make_scene([A, B], SOLAR, "proposition")
    couple(A, B)
    sc_2a["sess"].bed_rolled_with.update({A, B})
    # Drive npc_scene.advance with real parley_turn (fake LLM returning leave_room=True)
    with contextlib.redirect_stdout(io.StringIO()):
        v_2a = npc_scene.advance(conn, fort, LOC, roster, pid, [],
                                 _Fake(leave_room=True), now())
    check("A2a. leave_room in 2-person coupled scene closes as interrupted: no hour abed, dressed, 1 roll",
          v_2a == "scene:closed" and npc_scene.live() is None
          and not ie._pair_release_due
          and not (ie._notes.get(A) or {}).get("venue_hold")
          and not (ie._notes.get(B) or {}).get("venue_hold")
          and bool(worn_of(A)) and bool(worn_of(B))
          and len(_rolls) == 1,
          f"v={v_2a} due={ie._pair_release_due} vhA={(ie._notes.get(A) or {}).get('venue_hold')} "
          f"vhB={(ie._notes.get(B) or {}).get('venue_hold')} worn={bool(worn_of(A))},{bool(worn_of(B))} rolls={_rolls}")

    # A2b CONTROL: stationary farewell (end_parley_requested without leave_room) keeps hour abed
    reset_all()
    place(SOLAR, A, B)
    strip(A, B)
    sc_2b = make_scene([A, B], SOLAR, "proposition")
    couple(A, B)
    sc_2b["sess"].bed_rolled_with.update({A, B})
    with contextlib.redirect_stdout(io.StringIO()):
        v_2b = npc_scene.advance(conn, fort, LOC, roster, pid, [],
                                 _Fake(acts=[{"verb": "farewell"}], leave_room=False), now())
    check("A2b. CONTROL: stationary farewell keeps hour abed (venue_hold private, bare, 1 roll)",
          v_2b == "scene:closed" and npc_scene.live() is None
          and bool(ie._pair_release_due)
          and bool(((ie._notes.get(A) or {}).get("venue_hold") or {}).get("private"))
          and bool(((ie._notes.get(B) or {}).get("venue_hold") or {}).get("private"))
          and not worn_of(A) and not worn_of(B)
          and len(_rolls) == 1,
          f"v={v_2b} due={ie._pair_release_due} worn={bool(worn_of(A))},{bool(worn_of(B))} rolls={_rolls}")

    # =========================================================================
    # A3 (N2 + C2): close_for_exit on a LIVE scene
    # =========================================================================
    # A3a: live coupled proposition scene -> 1 conception roll, unheld, dressed
    reset_all()
    place(SOLAR, A, B)
    strip(A, B)
    sc_3a = make_scene([A, B], SOLAR, "proposition")
    couple(A, B)
    sc_3a["sess"].bed_rolled_with.update({A, B})
    with contextlib.redirect_stdout(io.StringIO()):
        r_3a = npc_scene.close_for_exit()
    check("A3a. close_for_exit on live coupled scene: 1 roll, unheld, dressed, 'closed'",
          r_3a == "closed" and npc_scene.live() is None
          and len(_rolls) == 1 and not held_between(A, B)
          and bool(worn_of(A)) and bool(worn_of(B)),
          f"r={r_3a} rolls={_rolls} held={held_between(A, B)} worn={bool(worn_of(A))},{bool(worn_of(B))}")

    # A3b (C2 ordering): close_date still observes is_intimate_pair BEFORE teardown,
    # then close_couplings rolls ONCE, then holds released and dressed.
    reset_all()
    place(SOLAR, A, B)
    strip(A, B)
    sc_3b = make_scene(
        [A, B], SOLAR, "date",
        date={"arc_id": "probe-w4fa-date", "n": 1, "last": False})
    sc_3b["sess"].history = [(NAME[A], "One.")] * max(2, romance_engine.DATE_MIN_LINES)
    couple(A, B)
    sc_3b["sess"].bed_rolled_with.update({A, B})
    _date_saw_intimate = []
    _orig_close_date = romance_engine.close_date

    def _spy_close_date(c_, cl_, d_, s_, n_):
        _date_saw_intimate.append((handshake.is_intimate_pair(A, B), len(_rolls)))
        return {"choice": "sex", "outcome": "lovers", "narration": ""}

    romance_engine.close_date = _spy_close_date
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            r_3b = npc_scene.close_for_exit()
    finally:
        romance_engine.close_date = _orig_close_date
    check("A3b. close_for_exit runs close_date BEFORE coupling teardown (saw intimate=True, 0 rolls), then rolls ONCE & dresses",
          r_3b == "date settled (no model)"
          and _date_saw_intimate == [(True, 0)]
          and len(_rolls) == 1 and not held_between(A, B)
          and bool(worn_of(A)) and bool(worn_of(B)),
          f"r={r_3b} saw={_date_saw_intimate} rolls={_rolls} worn={bool(worn_of(A))},{bool(worn_of(B))}")

    # A3c: live intimate (non-coupling) hold -> released AND dressed (not pre-release no-op)
    reset_all()
    place(SOLAR, B, C)
    strip(B, C)
    make_scene([B, C], SOLAR, "proposition")
    couple(B, C, nature="intimate")
    with contextlib.redirect_stdout(io.StringIO()):
        npc_scene.close_for_exit()
    check("A3c. close_for_exit on live intimate hold releases hold and dresses both",
          not held_between(B, C) and bool(worn_of(B)) and bool(worn_of(C)),
          f"held={held_between(B, C)} worn={bool(worn_of(B))},{bool(worn_of(C))}")

    # =========================================================================
    # A4 (C1 + N3): bystander offer -> invite + hold_offer; close() releases non-member
    # =========================================================================
    # A4a: free bystander offered a hold -> NOT mechanically settled; invited & offer held
    reset_all()
    place(SOLAR, A, B, C)
    t_4a, s_4a = run_turn(A, [A, B],
                          acts=[{"verb": "offer", "target": C, "what": "embrace"}],
                          present=(C,))
    check("A4a. bystander offer in scene never settles mechanically; queued in invited + held offer",
          ie.pose_of(A) is None and ie.pose_of(C) is None
          and C in (t_4a.get("invited") or [])
          and (handshake._offers(s_4a).get(C) or {}).get("verb") == "embrace"
          and (handshake._offers(s_4a).get(C) or {}).get("drawn_in") is True,
          f"poseA={ie.pose_of(A)} invited={t_4a.get('invited')} off={handshake._offers(s_4a)}")

    # End-to-end through npc_scene.advance: free bystander joins and keeps held offer
    reset_all()
    place(SOLAR, A, B, C)
    sc_4a = make_scene([A, B], SOLAR, "talk", bystanders=[{"cid": C, "name": NAME[C]}])
    with contextlib.redirect_stdout(io.StringIO()):
        npc_scene.advance(conn, fort, LOC, roster, pid, [],
                          _Fake(acts=[{"verb": "offer", "target": C, "what": "embrace"}]), now())
    check("A4a2. free bystander offered a hold is drawn into scene and keeps offer for her turn",
          C in npc_scene.member_cids(sc_4a)
          and C in (sc_4a.get("join_next") or [])
          and ie.pose_of(C) is None
          and (handshake._offers(sc_4a["sess"]).get(C) or {}).get("verb") == "embrace",
          f"members={npc_scene.member_cids(sc_4a)} join_next={sc_4a.get('join_next')} "
          f"off={handshake._offers(sc_4a['sess'])}")

    # A4b: unfree bystanders (asleep, in lord's parley, in private abed hour, held, private scene)
    # -> NOT drawn in, NO hold settled, held offer popped!
    def check_refused(label, tone, setup_fn, undo_fn, verb="embrace"):
        reset_all()
        place(SOLAR, A, B, C, D)
        sc_u = make_scene([A, B], SOLAR, tone, bystanders=[{"cid": C, "name": NAME[C]}])
        setup_fn()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                npc_scene.advance(
                    conn, fort, LOC, roster, pid, [],
                    _Fake(acts=[{"verb": "offer", "target": C, "what": verb}]), now())
            ok_u = (C not in npc_scene.member_cids(sc_u)
                    and not held_between(A, C) and not held_between(B, C)
                    and C not in handshake._offers(sc_u["sess"]))
            check(f"A4b. {label}: not drawn in, no hold with speaker, offer lapsed",
                  ok_u, f"members={npc_scene.member_cids(sc_u)} "
                  f"heldAC={held_between(A, C)} heldBC={held_between(B, C)} "
                  f"off={handshake._offers(sc_u['sess'])}")
        finally:
            undo_fn()

    check_refused(
        "asleep bystander", "talk",
        lambda: setattr(ie, "_is_asleep", lambda m_, h_, d_: m_.get("cid") == C),
        lambda: setattr(ie, "_is_asleep", lambda m_, h_, d_: False))
    check_refused(
        "bystander in lord's parley", "talk",
        lambda: main.active_parley_members.add(C),
        lambda: main.active_parley_members.discard(C))
    check_refused(
        "bystander in private hour abed", "talk",
        lambda: ie._note(C).update({"venue_hold": {"room": SOLAR, "private": True},
                                    "next_after": now() + 60}),
        lambda: ie._notes.pop(C, None))
    check_refused(
        "bystander already held (arm with D)", "talk",
        lambda: ie._note(C).__setitem__("follow", {"abreast": True, "t_cid": D}),
        lambda: ie._notes.pop(C, None),
        verb="hold_hands")
    check_refused(
        "bystander in private proposition scene", "proposition",
        lambda: None, lambda: None)

    # A4c (N3 second half): npc_scene.close() releases holds with non-member NPCs, never lord
    reset_all()
    place(SOLAR, A, B, C, D, pid)
    strip(A, D)
    make_scene([A, B], SOLAR, "talk")
    ie.begin_pose(conn, "embrace", [A, D], now(), LOC)          # non-member pose
    ie._note(C)["follow"] = {"abreast": True, "t_cid": B}       # non-member arm
    ie._note(A)["follow"] = {"abreast": True, "t_cid": pid}     # hold with lord
    close_quiet("said their fill")
    check("A4c. close() releases member holds with non-members (pose + arm) and dresses them",
          not held_between(A, D) and not held_between(B, C)
          and bool(worn_of(D)),
          f"AD={held_between(A, D)} BC={held_between(B, C)} wornD={bool(worn_of(D))}")
    check("A4c2. NEGATIVE: close() never releases a member's hold with the lord",
          ie.walking_holds_of(A).get(pid) == "arm",
          str(ie.walking_holds_of(A)))

    # =========================================================================
    # A5 (N5): 3+ soul scene ending abed
    # =========================================================================
    # A5a: _settle_intimacy records BOTH a_id and b_id (not "a|b")
    reset_all()
    place(SOLAR, A, B, C)
    sess_5a = ps.NpcParley([A, B, C])
    with contextlib.redirect_stdout(io.StringIO()):
        handshake.settle(conn, "be_intimate", NPC[C], NPC[A], True, now(),
                         locations=LOC, player_id=None, sess=sess_5a,
                         rolled=sess_5a.bed_rolled_with, by="npc", tag="probe")
    _key_ac = "|".join(sorted((A, C)))
    check("A5a. _settle_intimacy records both offerer and answerer (never 'a|b' key)",
          A in sess_5a.bed_rolled_with and C in sess_5a.bed_rolled_with
          and _key_ac not in sess_5a.bed_rolled_with,
          str(sess_5a.bed_rolled_with))

    # A5b: 3-person scene [A, B, C] where joiner C and A coupled; B is uninvolved
    # (bare + holding A's arm). close("said their fill") puts ONLY A and C abed,
    # leaves A & C bare at minute 0, releases B's hold, and dresses B!
    reset_all()
    place(SOLAR, A, B, C)
    strip(A, B, C)
    sc_5b = make_scene([A, B, C], SOLAR, "proposition")
    couple(C, A)                                                # joiner C + A coupled
    ie._note(B)["follow"] = {"abreast": True, "t_cid": A}       # uninvolved B on A's arm
    sc_5b["sess"].bed_rolled_with.update({A, C})
    close_quiet("said their fill")
    _vh_a = (ie._notes.get(A) or {}).get("venue_hold") or {}
    _vh_b = (ie._notes.get(B) or {}).get("venue_hold") or {}
    _vh_c = (ie._notes.get(C) or {}).get("venue_hold") or {}
    check("A5b. 3-person abed scene: ONLY coupled pair (A, C) get _abed_hour, NOT uninvolved B",
          bool(_vh_a.get("private")) and bool(_vh_c.get("private"))
          and not _vh_b.get("private")
          and frozenset((A, C)) in ie._pair_release_due,
          f"vhA={_vh_a} vhB={_vh_b} vhC={_vh_c} due={list(ie._pair_release_due)}")
    check("A5b2. abed pair (A, C) stay BARE at minute 0 while uninvolved B is unheld and DRESSED",
          not worn_of(A) and not worn_of(C)
          and not held_between(B, A) and bool(worn_of(B)),
          f"wornA={bool(worn_of(A))} wornC={bool(worn_of(C))} wornB={bool(worn_of(B))} BA={held_between(B, A)}")

    # =========================================================================
    # A6 (C4): bare souls never stranded
    # =========================================================================
    # A6a: _release_member dresses leaver even when done == [] (hold already popped)
    reset_all()
    place(SOLAR, A)
    strip(A)
    with contextlib.redirect_stdout(io.StringIO()):
        _d6a = npc_scene._release_member(conn, A, now(), "already unheld", player_id=pid)
    check("A6a. _release_member dresses bare soul even when done == []",
          _d6a == [] and bool(worn_of(A)), f"done={_d6a} wornA={bool(worn_of(A))}")

    # A6b: parley_turn background leave_room loop dresses leaver AND released partner
    reset_all()
    place(SOLAR, A, B, C)
    strip(A, B)
    couple(A, B)
    run_turn(B, [A, B, C], leave_room=True)
    check("A6b. background leave_room dresses both leaver and released partner at once",
          not held_between(A, B) and bool(worn_of(A)) and bool(worn_of(B)),
          f"held={held_between(A, B)} wornA={bool(worn_of(A))} wornB={bool(worn_of(B))}")

    # A6d: failed scene walk ("the walk to ...") after intimacy never enters _abed_hour
    reset_all()
    place(SOLAR, A, B)
    strip(A, B)
    sc_6d = make_scene([A, B], SOLAR, "proposition")
    sc_6d["sess"].bed_rolled_with.update({A, B})
    close_quiet("the walk to Elsewhere failed - barred")
    check("A6d. failed walk ('the walk to ...') never enters _abed_hour and dresses both at once",
          not ie._pair_release_due
          and not (ie._notes.get(A) or {}).get("venue_hold")
          and bool(worn_of(A)) and bool(worn_of(B)),
          f"due={ie._pair_release_due} worn={bool(worn_of(A))},{bool(worn_of(B))}")

    # =========================================================================
    # A7 (N7): background scene door act bills 0 minutes
    # =========================================================================
    reset_all()
    place(SOLAR, A, B)
    _menu = deed_menu.build_deed_menu(conn, NPC[A], [NPC[A]], None,
                                      locations=LOC, room_id=SOLAR)
    DID = next((d["id"] for d in _menu["doors"] if d.get("room_id") == OUT), None)
    check("A7.0 solar door on menu", bool(DID))
    t0_7 = now()
    run_turn(A, [A, B], acts=[{"verb": "door", "target": DID, "do": "bolt"}],
             scene_acts=True, full_brackets=False)
    check("A7a. background scene door bolt bolts the door and bills 0 minutes",
          (ds.peek(conn, SOLAR, OUT, now()) or {}).get("state") == "bolted"
          and now() == t0_7,
          f"state={ds.peek(conn, SOLAR, OUT, now())} t0={t0_7} t1={now()}")
    # CONTROL: player parley (full_brackets=True) still bills >= 1 minute
    ds.clear(conn, SOLAR, OUT)
    place(SOLAR, pid, A)
    t0_7c = now()
    run_turn(A, [A], acts=[{"verb": "door", "target": DID, "do": "bolt"}],
             scene_acts=False, full_brackets=True, player=PLAYER)
    check("A7b. CONTROL: player parley (full_brackets=True) door bolt still bills >= 1 minute",
          (ds.peek(conn, SOLAR, OUT, now()) or {}).get("state") == "bolted"
          and now() > t0_7c,
          f"state={ds.peek(conn, SOLAR, OUT, now())} t0={t0_7c} t1={now()}")

    # =========================================================================
    # A8 (N8): THE LORD'S WORD STANDS covers 'fetch'
    # =========================================================================
    reset_all()
    place(SOLAR, L, A, D)
    place(OUT, B)
    oe.give_order(conn, D, "avoid", SOLAR, "the solar", 120, now(), by_cid=pid)
    _before_ee = set(ee.active_actor_cids())
    with contextlib.redirect_stdout(io.StringIO()):
        note_8 = parley_turn._enact_command(
            main, conn, {"id": L, "name": NAME[L]}, {"id": D, "name": NAME[D]},
            {"do": "fetch", "who": NAME[B]}, "probe", player=None)
    _ord_8 = oe.active_order(conn, D, now()) or {}
    check("A8a. _enact_command 'fetch' refuses to clear the lord's standing order",
          note_8 == "lord's word stands" and _ord_8.get("by") == pid
          and set(ee.active_actor_cids()) == _before_ee,
          f"note={note_8} order={_ord_8} ee={ee.active_actor_cids()}")
    t_8, _ = run_turn(
        L, [L, A],
        acts=[{"verb": "command", "target": D, "do": "fetch",
               "place": None, "who": NAME[B], "minutes": None}],
        present=(D,))
    _notes_8 = [x.get("note") for x in (t_8.get("actions") or ())
                if isinstance(x, dict) and x.get("kind") == "command"]
    check("A8b. end-to-end scene turn 'fetch' keeps the lord's standing order intact",
          _notes_8 == ["lord's word stands"]
          and (oe.active_order(conn, D, now()) or {}).get("by") == pid
          and set(ee.active_actor_cids()) == _before_ee,
          f"notes={_notes_8} order={oe.active_order(conn, D, now())}")

finally:
    lifecycle_engine.consummate = _orig_consummate
    verb_law._asleep = _orig_asleep_vl
    ie._is_asleep = _orig_is_asleep
    main.generate_single_character_memory = _orig_mem
    main.fire_reckoning = _orig_reck
    parley_turn.resolve_turn = _orig_rt
    reset_all()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("FAILED:", f)
sys.exit(1 if FAILED else 0)
