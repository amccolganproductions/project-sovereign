"""
NPC SCENES ACT (SPEC_WAVE4 W4.1, G#0): a background scene's souls act on the room
- door, farewell, command - and an invite goes through the scene's own door.

  a/b/g. A scene soul's `door bolt` in the lord's solar bolts it from inside
         (side = the solar); the lord's door_verdict is (False, .., True, BAR) -
         he can knock; when they walk out, one castle pass lifts the bar.
  g2.    Town half (W4.8): a pair bars a town tavern room from inside; while
         they stay inside `_schedule_pass` holds it; when they walk out, one
         town `_schedule_pass` lifts it.
  c.     `farewell` sets end_parley_requested in a scene turn; npc_scene closes a
         talk of two, and in a talk of three only the speaker departs.
  d.     A lady's command to a servant (a bystander) records HER standing order;
         a servant commanding a noble gets "no authority" and records nothing.
  e.     A recorded invite of a free bystander joins through npc_scene.join;
         NEGATIVES: a proposition scene ("private"), a minor into a confrontation
         ("minor"), the lord (nothing), the same soul twice (a member once).
  f.     `lead` / `go` acts in a scene turn never set the lead or the goto.
  h.     R-W4 #0, the lord's word: a lady's go / leave / release to a servant
         under the lord's standing avoid -> "lord's word stands", his order
         kept; CONTROL her command to a free servant records hers; a scene
         `fetch` in a town room -> "no one to send", no errand.
  i.     R-W4 #0, the absent council: full_brackets=False and NO scene_acts ->
         no door change, no order, no invite, no farewell.
  j.     R-W4 #0, the invitee's availability: asleep, in the lord's parley, a
         live goto, dead -> members unchanged and the unfree_why reason logged;
         CONTROL the same soul free joins.

The model is a fake (structured acts, or a stubbed resolve_turn for the scene
pump). Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe npc_scene_acts_probe
"""
import contextlib
import datetime
import io
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_session as ps  # noqa: E402
import parley_turn     # noqa: E402
import tick_engine     # noqa: E402
from db import deed_menu, eyeshot, npc_scene, noble_travel  # noqa: E402
from db import door_locks as dl      # noqa: E402
from db import door_state as ds      # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import errand_engine as ee   # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import order_engine as oe    # noqa: E402
from db import pose_book, probe_fixtures  # noqa: E402
from db import probe_harness as ph   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
LOCS = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


def now():
    return de.now_abs(conn)


probe_fixtures.step_to_ordinary_day(conn, "npc_scene_acts")
ph.set_clock(conn, 11 * 60)                    # mid-morning, all awake
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id")[0]
PLAYER = {"id": pid, "name": pname, "roles": ["Player"]}
fort = noble_travel._fort_of(pid)
bed = rows("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
           "RETURN r.id", {"id": pid})
SOLAR = bed[0][0] if bed else None
EXITS = [o for o, is_room, _lk in dl._room_exits(conn, SOLAR) if is_room] \
    if SOLAR else []
NEAR = [o for o in EXITS if dl.bar_side(conn, SOLAR, o) == SOLAR]
check("0. the lord's solar has a door barred from inside it",
      bool(SOLAR and NEAR), f"solar={SOLAR} exits={EXITS}")
if not (SOLAR and NEAR):
    sys.exit(1)
OUT = NEAR[0]
roster = de._load_roster(conn, fort)
fit = [m for m in roster if not m["is_placeholder"] and m["cid"] != pid
       and not m.get("is_player") and npc_scene._fit_to_speak(conn, m["cid"])]
ranks = eyeshot._station_ranks(conn, [m["cid"] for m in fit])
nobles = sorted((m for m in fit if ranks.get(m["cid"], 0) >= 4),
                key=lambda m: -ranks[m["cid"]])
check("0b. a noble soul fit to speak", bool(nobles))
if not nobles:
    sys.exit(1)
LADY = nobles[0]
low = [m for m in fit if ranks.get(m["cid"], 0) < min(4, ranks[LADY["cid"]])]
check("0c. five servants fit to speak", len(low) >= 5, str(len(low)))
if len(low) < 5:
    sys.exit(1)
S1, S2, S3, S4, KID = low[:5]
L, A, B, C, D, M = (x["cid"] for x in (LADY, S1, S2, S3, S4, KID))
CAST = [L, A, B, C, D, M]
NAME = {x["cid"]: x["name"] for x in (LADY, S1, S2, S3, S4, KID)}
SOUL = {c: {"cid": c, "name": NAME[c]} for c in CAST}
_today, _m = de.game_clock(conn)
for c in CAST:
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                 {"id": c, "d": datetime.date(_today.year - (10 if c == M
                                                              else 30), 1, 1)})
for x in CAST:
    for y in CAST:
        if x != y:
            nk.ensure_knows_name(conn, x, y, "probe", now())
_p, _npcs = main.fetch_characters(conn, scene_ids=set(CAST))
NPC = {n["id"]: n for n in _npcs}
check("0d. every soul of the cast has a sheet (as the scene reads it)",
      all(c in NPC for c in CAST), str([c for c in CAST if c not in NPC]))
if not all(c in NPC for c in CAST):
    sys.exit(1)
print(f"[probe] fort {fort} solar {SOLAR} out {OUT}\n  lady {NAME[L]} "
      f"(rank {ranks[L]}), servants " + ", ".join(NAME[c] for c in (A, B, C, D))
      + f", minor {NAME[M]}")


def place(room, *cids):
    for c in cids:
        move_engine._write_both(c, room)
        LOCS[c] = room
        pose_book.release(conn, c)


# --- the fake model (structured acts) ------------------------------------------
class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]


class _Fake:
    def __init__(self, acts):
        body = {"thought": "t", "acts": list(acts), "speech": "Aye, so.",
                "beat": "", "feelings": [], "mood": None, "voice": "normal",
                "leave_room": False, "order": None, "resolve": None,
                "order_response": None, "note_to_self": None,
                "stated_facts": {}, "change_clothing": None}
        self.chat = type("C", (), {})()
        self.chat.completions = type("X", (), {
            "create": lambda _s, **kw: _Resp(json.dumps(body))})()


def turn_of(speaker, members, acts, scene_acts=True, present=()):
    """One turn as npc_scene drives it (player None, full_brackets False),
    with `scene_acts` as npc_scene passes it - or not, as the council does.
    `present` widens all_chars to bystanders so the menu offers them."""
    cast = [NPC[c] for c in [speaker] + [x for x in members if x != speaker]]
    allc = cast + [NPC[c] for c in present]
    kw = dict(actor=None, source_text=None, trade_side_effects=False,
              full_brackets=False, sess=ps.NpcParley([c["id"] for c in cast]),
              tag="probe")
    if scene_acts:
        kw["scene_acts"] = True
    return parley_turn.resolve_turn(
        main, conn, _Fake(acts), None, cast, {c["id"]: c for c in cast},
        allc, NPC[speaker], {"bid": 10, "interrupt": False, "motive": "x"},
        **kw)


def door_id(room, to):
    menu = deed_menu.build_deed_menu(conn, NPC[A], [NPC[A]], None,
                                     locations=LOCS, room_id=room)
    return next((d["id"] for d in menu["doors"] if d.get("room_id") == to),
                None)


def bar_now():
    return ds.peek(conn, SOLAR, OUT, now())


main.active_parley_members = set()
oe._save(conn, {})
_orig_rt = parley_turn.resolve_turn
_orig_asleep = ie._is_asleep
_orig_mem = main.generate_single_character_memory
_orig_reck = main.fire_reckoning
try:
    main.generate_single_character_memory = lambda *a, **kw: None
    main.fire_reckoning = lambda **kw: None
    LOCS[pid] = OUT
    move_engine._write_both(pid, OUT)

    # ---- i. the absent council: no scene_acts -> every room act dropped -----
    place(SOLAR, A, B)
    DID = door_id(SOLAR, OUT)
    check("i0. the solar's door is on the menu", bool(DID))
    t_i = turn_of(A, [A, B], [
        {"verb": "door", "target": DID, "do": "bolt"},
        {"verb": "command", "target": B, "do": "leave", "place": None,
         "who": None, "minutes": None},
        {"verb": "invite", "target": C}, {"verb": "farewell"}],
        scene_acts=False, present=(C,))
    check("i. council (no scene_acts): no door change, no order, no invite, "
          "no farewell",
          bar_now() is None and oe.active_order(conn, B, now()) is None
          and not t_i.get("invited") and not t_i.get("end_parley_requested"),
          f"bar={bar_now()} invited={t_i.get('invited')} "
          f"end={t_i.get('end_parley_requested')}")

    # ---- a/g. servants bolt the lord's solar from within ---------------------
    turn_of(A, [A, B], [{"verb": "door", "target": DID, "do": "bolt"}])
    b = bar_now() or {}
    check("a. a scene soul's door bolt bolts it, held from the solar side",
          b.get("state") == "bolted" and b.get("side_id") == SOLAR, str(b))
    v = dl.door_verdict(conn, PLAYER, SOLAR, now(), LOCS, from_room=OUT)
    check("g. the lord at his own solar: bolted, he may knock (BAR)",
          v[0] is False and v[2] is True and v[3] == dl.BAR, str(v))

    # ---- b. they walk out; one castle pass lifts the bar --------------------
    place(OUT, A, B)
    _locs = dict(LOCS)
    tick_engine._castle_pass(fort, 11, de.date_of_abs(now()).isoformat(),
                             _locs, set(), [], random.Random(7),
                             keep_out=frozenset({SOLAR}))
    check("b. both walked out: one castle pass lifts the NPC bar",
          bar_now() is None, str(bar_now()))

    # ---- g2. town tavern room: barred inside, lifted on _schedule_pass (W4.8)
    from db import venue_life as _vl
    _vl.reset_caches()
    _wv = _vl.world_venues(conn)
    _t_town, _t_room, _t_out = None, None, None
    for _tsid in sorted(_wv["by_settlement"]):
        for _v in _wv["by_settlement"][_tsid]:
            _rms = sorted(
                (r[0] for r in rows(
                    "MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
                    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
                    {"b": _v["sid"]})),
                key=lambda rid: (rid == _v["taproom"], rid))
            for _rm in _rms:
                _ex = [o for o, is_rm, _lk in dl._room_exits(conn, _rm)
                       if is_rm and dl.bar_side(conn, _rm, o) == _rm]
                if _ex:
                    _t_town, _t_room, _t_out = _tsid, _rm, _ex[0]
                    break
            if _t_room:
                break
        if _t_room:
            break
    check("g2a. a town tavern has a barrable room",
          bool(_t_town and _t_room and _t_out), f"town={_t_town} room={_t_room}")
    if _t_town and _t_room and _t_out:
        _displaced = [oc for oc, oroom in list(LOCS.items())
                      if oroom == _t_room and oc not in (A, B, pid)]
        for oc in _displaced:
            LOCS[oc] = _t_out
        _prev_bf = de.BUBBLE_FORT.get("id")
        try:
            LOCS[pid] = _t_out
            place(_t_room, A, B)
            _tdid = door_id(_t_room, _t_out)
            turn_of(A, [A, B], [{"verb": "door", "target": _tdid, "do": "bolt"}])
            _tb = ds.peek(conn, _t_room, _t_out, now()) or {}
            check("g2b. a scene soul bars the town tavern room from inside",
                  _tb.get("state") == "bolted" and _tb.get("side_id") == _t_room,
                  str(_tb))
            tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False,
                                       ambience=False, walk=False)
            check("g2c. while they stay inside, _schedule_pass holds the bar",
                  (ds.peek(conn, _t_room, _t_out, now()) or {}).get("state") == "bolted",
                  str(ds.peek(conn, _t_room, _t_out, now())))
            place(_t_out, A, B)
            tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False,
                                       ambience=False, walk=False)
            check("g2. both walked out: one town _schedule_pass lifts the bar",
                  ds.peek(conn, _t_room, _t_out, now()) is None,
                  str(ds.peek(conn, _t_room, _t_out, now())))
        finally:
            LOCS[pid] = OUT
            de.BUBBLE_FORT["id"] = _prev_bf
            for oc in _displaced:
                LOCS[oc] = _t_room

    # ---- c. farewell ---------------------------------------------------------
    place(SOLAR, A, B)
    t_c = turn_of(A, [A, B], [{"verb": "farewell"}])
    check("c0. a scene's farewell sets end_parley_requested",
          t_c.get("end_parley_requested") is True)

    # ---- f. lead / go stay the player's chips --------------------------------
    _dests = main._destinations_for(conn, A)
    _pm = deed_menu.build_deed_menu(conn, NPC[A], [NPC[A], NPC[B]], None,
                                    locations=LOCS, dests=_dests)
    _pl = [p["id"] for p in _pm.get("places") or ()]
    if _pl:
        t_f = turn_of(A, [A, B], [{"verb": "lead", "target": _pl[0]},
                                  {"verb": "go", "target": _pl[0]}])
        check("f. lead / go acts in a scene set neither the lead nor the goto",
              not t_f.get("lead_request") and not t_f.get("goto"),
              f"lead={t_f.get('lead_request')} goto={t_f.get('goto')}")
    else:
        print("   (no places on the menu here: f not exercised)")
    place(SOLAR, A, B)

    # ---- d. a lady's command; a servant's command of a noble ----------------
    oe._save(conn, {})
    place(SOLAR, L, A, B, C)
    t_d = turn_of(L, [L, A], [{"verb": "command", "target": C, "do": "leave",
                               "place": None, "who": None, "minutes": None}],
                  present=(C,))
    _o = oe.active_order(conn, C, now()) or {}
    check("d. a lady's command to a servant (a bystander) records HER order",
          _o.get("by") == L and _o.get("kind") == "avoid", str(_o))
    t_d2 = turn_of(A, [A, B], [{"verb": "command", "target": L, "do": "leave",
                                "place": None, "who": None, "minutes": None}],
                   present=(L,))
    _n = [x.get("note") for x in t_d2.get("actions") or ()
          if isinstance(x, dict) and x.get("kind") == "command"]
    check("d2. a servant commanding a noble: 'no authority', nothing recorded",
          _n == ["no authority"] and oe.active_order(conn, L, now()) is None,
          f"notes={_n}")

    # ---- h. the lord's word stands -------------------------------------------
    oe._save(conn, {})
    oe.give_order(conn, D, "avoid", SOLAR, "the solar", 120, now(), by_cid=pid)
    _lady = {"id": L, "name": NAME[L]}
    for do in ("go", "leave", "release"):
        note = parley_turn._enact_command(
            main, conn, _lady, {"id": D, "name": NAME[D]},
            {"do": do, "place_id": OUT if do == "go" else None,
             "place_name": "out"}, "probe", player=None)
        _o = oe.active_order(conn, D, now()) or {}
        check(f"h. a lady's `{do}` (no player in the turn): the lord's word "
              f"stands", note == "lord's word stands" and _o.get("by") == pid,
              f"note={note} order={_o}")
    t_h = turn_of(L, [L, A], [{"verb": "command", "target": D, "do": "leave",
                               "place": None, "who": None, "minutes": None}],
                  present=(D,))
    _n = [x.get("note") for x in t_h.get("actions") or ()
          if isinstance(x, dict) and x.get("kind") == "command"]
    check("h2. ...and end to end through a scene turn",
          _n == ["lord's word stands"]
          and (oe.active_order(conn, D, now()) or {}).get("by") == pid,
          f"notes={_n}")
    note = parley_turn._enact_command(
        main, conn, _lady, {"id": C, "name": NAME[C]},
        {"do": "leave", "place_id": None}, "probe", player=None)
    check("h3. CONTROL: her word to a servant with no lord's order is hers",
          note == "ordered"
          and (oe.active_order(conn, C, now()) or {}).get("by") == L, note)
    _town = rows("MATCH (s:LocationNode)-[:CONTAINS*1..3]->(r:LocationNode) "
                 "WHERE s.type = 'Settlement' AND r.type = 'Room' "
                 "RETURN r.id ORDER BY r.id LIMIT 40")
    _troom = next((r[0] for r in _town
                   if ie.fort_of_room(conn, r[0]) is None), None)
    if _troom:
        _was = LOCS.get(C)
        LOCS[C] = _troom
        _before = set(ee.active_actor_cids())
        note = parley_turn._enact_command(
            main, conn, _lady, {"id": C, "name": NAME[C]},
            {"do": "fetch", "who": NAME[A]}, "probe", player=None)
        LOCS[C] = _was
        check("h4. a scene fetch in a town room: 'no one to send', no errand",
              note == "no one to send"
              and set(ee.active_actor_cids()) == _before, note)
    else:
        print("   (no town room in this world: h4 not exercised)")
    oe._save(conn, {})

    # ---- l. contact deeds in a scene physically stand and approach (#5) -----
    place(SOLAR, A, B)
    assert pose_book.hold_floor(conn, A, SOLAR, "sit", now(), src="act") is True
    pose_book.pop_dirty()
    t_l1 = turn_of(A, [A, B], [{"verb": "touch", "target": B, "do": "touch"}])
    _r1 = pose_book.peek(conn, A, now()) or {}
    check("l1. distant seated touch stands up, places front, faces toward, move_to=none",
          _r1.get("verb") == "stand" and _r1.get("station") is None
          and _r1.get("place") == "front" and _r1.get("place_to") == B
          and _r1.get("facing") == "toward" and _r1.get("facing_to") == B
          and pose_book.pop_dirty() > 0 and t_l1.get("move_to") == "none",
          f"rec={_r1} move={t_l1.get('move_to')}")
    place(SOLAR, A, B)
    assert pose_book.hold_floor(conn, A, SOLAR, "sit", now(), src="act") is True
    pose_book.pop_dirty()
    t_l2 = turn_of(A, [A, B], [{"verb": "strike", "target": B, "do": "slap"}])
    _r2 = pose_book.peek(conn, A, now()) or {}
    check("l2. distant strike (slap) stands up and places front, move_to=none",
          _r2.get("verb") == "stand" and _r2.get("place") == "front"
          and _r2.get("place_to") == B and t_l2.get("move_to") == "none",
          f"rec={_r2}")
    pose_book.set_place(conn, A, "beside", SOLAR, now(), B, lying=False, src="act")
    turn_of(A, [A, B], [{"verb": "touch", "target": B, "do": "touch"}])
    _r3 = pose_book.peek(conn, A, now()) or {}
    check("l3. already close_to keeps existing placement and faces target",
          _r3.get("place") == "beside" and _r3.get("place_to") == B
          and _r3.get("facing") == "toward", f"rec={_r3}")
    place(SOLAR, A, B)
    assert pose_book.hold_floor(conn, A, SOLAR, "sit", now(), src="act") is True
    assert pose_book.hold_floor(conn, B, SOLAR, "lie", now(), src="act") is True
    turn_of(A, [A, B], [{"verb": "touch", "target": B, "do": "touch"}])
    _r4 = pose_book.peek(conn, A, now()) or {}
    check("l4. lying target skips front placement",
          _r4.get("place") is None, f"rec={_r4}")
    place(SOLAR, A, B, C)
    assert pose_book.hold_floor(conn, A, SOLAR, "sit", now(), src="act") is True
    ie.begin_pose(conn, "embrace", [B, C], now(), LOCS)
    try:
        t_l5 = turn_of(A, [A, B, C], [{"verb": "offer", "target": B, "what": "hug"}])
    finally:
        ie._held_poses.clear()
    _r5 = pose_book.peek(conn, A, now()) or {}
    check("l5. refused third-soul handshake keeps seated actor seated without place=front",
          (t_l5.get("contact") or {}).get("refused") is True
          and _r5.get("verb") == "sit" and _r5.get("place") is None,
          f"contact={t_l5.get('contact')} rec={_r5}")
    place(SOLAR, A, B)

    # ---- the scene pump: a stubbed model turn --------------------------------
    EXTRA, SPOKE, KW = {}, [], []

    def _stub_rt(*a, **kw):
        KW.append(kw)
        sess, winner = kw.get("sess"), a[7]
        text = f"Probe line {len(KW)}, said plainly."
        SPOKE.append(winner["id"])
        sess.history.append((winner["name"], text))
        for _mid in list(sess.members):
            sess.witnessed.setdefault(_mid, []).append((winner["name"], text))
        out = {"speech": text}
        out.update(EXTRA)
        EXTRA.clear()
        return out

    parley_turn.resolve_turn = _stub_rt

    def reset_scene(tone="talk", a=A, b=B):
        npc_scene.drop_job("probe reset")
        npc_scene._scene = None
        ps.release_background()
        ie._notes.clear()
        main.active_parley_members = set()
        place(SOLAR, L, A, B, C, D, M)
        ok = npc_scene.open_scene(conn, fort, SOUL[a], SOUL[b], SOLAR, now(),
                                  opening="Well met, and late.",
                                  reason="probe", tone=tone, locations=LOCS)
        sc = npc_scene.live()
        if sc is not None:
            sc["labels"] = {}
            sc["sess"].label_maps = {}
        adv()                                   # the mover's opening
        return ok, sc

    def adv(**extra):
        EXTRA.update(extra)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            v = npc_scene.advance(conn, fort, LOCS, roster, pid, [], object(),
                                  now())
        out = buf.getvalue()
        sys.stdout.write(out)
        return v, out

    def members():
        return set(npc_scene.member_cids(npc_scene.live()) or ()) \
            if npc_scene.live() else set()

    ok, sc = reset_scene()
    check("e0. the stage: a talk of two in the solar has spoken",
          ok and sc is not None and members() == {A, B} and sc.get("lines"))
    adv(invited=[C])
    check("c/e. the scene pump passes scene_acts=True (its ONLY caller)",
          bool(KW) and KW[-1].get("scene_acts") is True)
    check("e. an invite of a free bystander joins through npc_scene.join",
          members() == {A, B, C}, str(members()))
    adv(invited=[C, C])
    check("e2. inviting her again (and twice in a turn): a member once",
          members() == {A, B, C}
          and [j["cid"] for j in sc.get("joiners") or ()].count(C) == 1)
    _v, _o = adv(invited=[pid])
    check("e3. an invite of the lord does nothing",
          pid not in members() and pid not in sc["sess"].members)
    _v, _o = adv(end_parley_requested=True)
    _spk = SPOKE[-1]
    check("c2. a farewell in a talk of three: only the speaker departs",
          _v == "scene:left" and _spk not in members() and len(members()) == 2,
          f"{_v} speaker={_spk} members={members()}")
    _v, _o = adv(end_parley_requested=True)
    check("c3. a farewell in a talk of two closes it",
          _v == "scene:closed" and npc_scene.live() is None, str(_v))

    ok, sc = reset_scene()
    sc["tone"] = "proposition"
    _v, _o = adv(invited=[C])
    check("e4. an invite into a proposition is refused ('private')",
          members() == {A, B} and "private" in _o, _o[-300:])
    ok, sc = reset_scene(tone="confront")
    _v, _o = adv(invited=[M])
    check("e5. a minor invited into a confrontation is refused ('minor')",
          ok and members() == {A, B} and "minor" in _o, _o[-300:])

    # ---- the seeker-moment hold (user 11-08), live now, unedited -------------
    from db import handshake as _hs
    ok, sc = reset_scene(tone="proposition")
    sc["moment"] = {"stage": "seeker", "seeker": B}   # B speaks after A
    _hs.hold_offer(sc["sess"], A, "be_intimate", B, NAME[B])
    _v, _o = adv(end_parley_requested=True)
    check("k. the seeker's offer + farewell keeps the talk open for the answer",
          SPOKE[-1] == B and _v == "scene:line" and npc_scene.live() is sc,
          f"{_v} speaker={SPOKE[-1]}")

    # ---- j. the invitee's availability (the drain's own law) -----------------
    def j_case(label, want, setup, undo):
        ok_, sc_ = reset_scene()
        setup()
        try:
            _v_, out_ = adv(invited=[C])
        finally:
            undo()
        check(f"j. {label}: not pulled in, '{want}' logged",
              members() == {A, B} and want in out_, out_[-300:])

    j_case("asleep by the rota", "she has gone to sleep",
           lambda: setattr(ie, "_is_asleep", lambda mm, h, d: mm.get("cid")
                           == C or _orig_asleep(mm, h, d)),
           lambda: setattr(ie, "_is_asleep", _orig_asleep))
    j_case("in the lord's parley", "she is in the lord's talk",
           lambda: main.active_parley_members.add(C),
           lambda: main.active_parley_members.discard(C))
    j_case("a live goto", "something else has claimed her feet",
           lambda: ie._note(C).__setitem__("goto", {"probe": True}),
           lambda: ie._note(C).pop("goto", None))
    j_case("dead", "she has died",
           lambda: conn.execute("MATCH (c:Character {id: $i}) "
                                "SET c.is_dead = true", {"i": C}),
           lambda: conn.execute("MATCH (c:Character {id: $i}) "
                                "SET c.is_dead = false", {"i": C}))
    ok, sc = reset_scene()
    adv(invited=[C])
    check("j. CONTROL: the same soul awake and free joins",
          members() == {A, B, C}, str(members()))
finally:
    parley_turn.resolve_turn = _orig_rt
    ie._is_asleep = _orig_asleep
    main.generate_single_character_memory = _orig_mem
    main.fire_reckoning = _orig_reck
    try:
        npc_scene.drop_job("probe end")
        npc_scene._scene = None
        ps.release_background()
    except Exception:
        pass

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
