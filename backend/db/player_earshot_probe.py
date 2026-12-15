"""
THE LORD'S EARSHOT IN A TOWN STREET (PLAN_EARSHOT P1a; user 11-19, "I assumed this applied to
players too"). A town street's room is the whole settlement, so his talk at the market used to
reach a reeve 300 m off by the gate. Now the souls within db/earshot.HEARD_M of where he stands
hear him; the rest of the town does not. Pinned here, on spots the probe writes into the street's
spot map (the map /life serves; E11 proves the two agree):

  E1  near in the talk's cast and its witnesses and the line's audience; the placeholder near him
      in the masked bodies; the far soul in none, never engaged, never drawn in mid-talk, never
      invited, and taught no name.
  E2  _room_audience: aloud = the lord, his members and the near; a whisper = the lord and the
      members only.
  E4  INDOORS byte-identical: the cast, the audience and the masked bodies are the same with the
      scope as without it (mode "room").
  E5  FAIL CLOSED: a lord whose pose is not pinned on this town is heard by his members only.
  E6  "leave us" (@outsiders) sends away the near bystander, never the far soul.
  E7' a bystander who drifts out of earshot (still in the town) is no leaver: no mid-talk summary.
  E11 the spot map IS /life's final people list, x,z for every drawn soul, a public-justice
      dressing included (the dressing is stubbed to move one figure).
  E12 no "[earshot] unscoped" line prints while the street talk runs.
  E3  (P1b) the bailey of the castle the town draws: a groom 15 m off hears, can be called over
      and engaged (keeping his fort node); the steward 40 m in is seen, not heard; a keep room never.
  H1  the hail is a shout: 45 m answered, 60 m and 300 m refused (409) before any sheet is written.
  H2  a hailed bailey soul keeps her fort node, stays in the talk a turn on (the prune), is home
      after.  H3  "Call someone over" lists the earshot only, the bailey included.
  H4  (review) a walk-up (Parley) hail is measured where the client drew her and anchored there:
      answered at her side though the server's map moved her on; 80 m off it is beyond call.
  E3b (review) the fort node is the street with nobody on it; a bailey speaker's room gets the
      street's ids; the masked bodies come from both grounds alike.
  R1-R7 the Neon review: a cold miss's seeded souls hear; a hail lives with the hail (its talk,
      its letting-go, his distance), not the clock; the opener endpoints read the earshot's cast;
      members never baked in; a sitting elsewhere keeps the street's earshot; a world switch
      forgets spots and hails; the move hook is scoped.
  P1c E7 a bystander drifting 21 -> 24 m over four turns is never summarised; a member who left by
      distance is.  E8 members leaving by distance (he walks 30 m off): no hold and seated leave,
      the follower / hand in hand / arm in arm stay.  E9 who_sees in the street = SEEN_M, the bailey
      included.  E10 follow / lead / push / pickpocket reach the earshot only.  The opener's
      overhearers and a walk-up's late opening read the earshot, on its own thread too.
  P1c review RB1 a deed's glances = SEEN_M; RB3 a bailey soul at hand for a reach and a catch;
      RB2 the bailey groom follows end to end; RB4 'Bid them stay' scoped and re-anchored; RS4 the
      leave rule before who_next; RS2 a fresh talk forgets leavers; RN2 one near him on the map stays.

No LLM. Runs on a COPY (run_probes.py):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe player_earshot_probe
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
os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402
import move_engine  # noqa: E402
import parley_turn as pt  # noqa: E402
from db import bind_gate  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import earshot  # noqa: E402
from db import eyeshot  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import masked_presence as mp  # noqa: E402
from db import pose_store  # noqa: E402

PASSED, FAILED = [], []
conn = main.conn
L = main.character_locations
main.ai_client = None


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


def lull(*a, **kw):
    return {"winning_id": None, "highest_bid": -1, "bids": {},
            "bidding_prompt": "", "settled": True}


def reset(mode="solo", members=()):
    main._clear_parley_state()
    conn.execute(f"MATCH (g:GameState) SET g.current_mode = '{mode}'")
    main.active_parley_members = set(members)
    main.session_history = main._when.RoomTranscript()
    main.witnessed_history = main._when.WitnessBook()
    main.summarized_characters = set()
    main.door_parley.clear()


def chat(msg, to_npc=None, tokens=None):
    orig = pt.select_speaker
    pt.select_speaker = lull
    buf = io.StringIO()
    ie.set_paused(True)         # the turn's minutes must not walk the probe's souls home
    try:
        with contextlib.redirect_stdout(buf):
            out = main.post_chat_turn(main.ChatRequest(message=msg, to_npc=to_npc,
                                                       tokens=tokens))
    finally:
        ie.set_paused(False)
        pt.select_speaker = orig
        sys.stdout.write(buf.getvalue()[-4000:])
    return out, buf.getvalue()


def bailey_block(pid, town, written, phs, chat, reset, stand, LX, LZ):
    """P1b. The lord's keep stands in for the castle this town draws (castle_link stubbed here: the
    testbed has no rule-2 town; market_gate_scenario's castle case runs on a forged one): its people
    on the fort's node are drawn in the town's metres; one in a keep room never hears."""
    fort = move_engine._home_fort(pid)
    keep_room = next((r for (r,) in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort}) if move_engine.grounds_of(r) is None), None) if fort else None
    today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    extra = [c for c, dob in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.dob ORDER BY c.id")
        if dob and today.year - dob.year >= 18 and c not in written][:4]
    ph_b = next((r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = true AND coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id, c.dob ORDER BY c.id LIMIT 60")
        # an ADULT, as phs and extra are: masked_in_room never masks an infant (928674a4), and on
        # a testbed whose second placeholder is a babe E3b failed on the fixture, not the code
        if r[0] not in phs and r[1] and today.year - r[1].year >= 18), None)
    check("P1b substrate: his keep, a keep room, four more written souls, a placeholder",
          bool(fort and keep_room and len(extra) == 4 and ph_b), f"{fort} {keep_room} {extra} {ph_b}")
    if not (fort and keep_room and len(extra) == 4 and ph_b):
        return
    groom, steward, woman, keeper = extra
    near, near2, far, _drift = written
    o_link = move_engine.castle_link
    move_engine.castle_link = lambda n: ({"town_id": town, "fort_id": fort, "feat": {}}
                                         if n in (town, fort) else None)

    def spots():
        for c in written + phs:
            L[c] = town
        for c in (groom, steward, woman, ph_b):
            L[c] = fort
        L[keeper] = keep_room
        earshot.note_spots(town, int(de.now_abs(conn)), [
            {"id": near, "x": LX + 5, "z": LZ}, {"id": near2, "x": LX - 6, "z": LZ + 4},
            {"id": far, "x": LX + 300, "z": LZ},
            {"id": groom, "x": LX + 15, "z": LZ, "bailey": True},
            {"id": steward, "x": LX + 40, "z": LZ, "bailey": True},
            {"id": woman, "x": LX, "z": LZ + 45, "bailey": True},
            {"id": ph_b, "x": LX + 60, "z": LZ, "bailey": True},
            {"id": keeper, "x": LX + 3, "z": LZ, "bailey": True}])     # (a lying map: still no ear)
    try:
        stand()
        reset()
        spots()
        with main._earshot_scope() as e:
            check("E3 the bailey groom 15 m off hears him", groom in e.ids and e.fort == fort,
                  f"{sorted(e.ids)} {e.fort}")
            check("E3 the steward 40 m in does not (he is seen only)",
                  steward not in e.ids and steward in e.seen)
            check("E3 one in a keep room never: not in earshot, seen or the grounds",
                  keeper not in e.ids | e.seen | e.grounds)
            inv = {x["cid"] for x in main.chip_menu_payload(pid)["invitable"]}
            check("H3 'Call someone over': the groom and the near townsman; never the steward, the "
                  "keep or the far townsman", {groom, near} <= inv
                  and not inv & {steward, keeper, far}, str(sorted(inv)))
            check("H3 ...every invitable is within earshot", inv <= set(e.ids), str(inv - set(e.ids)))
            ok_g, l_g, _n, _m = main._player_invite(conn, {"id": pid}, groom, 0)
            ok_s, l_s, _n, _m = main._player_invite(conn, {"id": pid}, steward, 0)
            ok_k, l_k, _n, _m = main._player_invite(conn, {"id": pid}, keeper, 0)
        check("E3 the groom passes the call-over gate", ok_g is True or "not here" not in str(l_g), l_g)
        check("E3 the steward and the keep do not", ok_s is False and ok_k is False, f"{l_s} / {l_k}")
        spots()
        _o, log3 = chat("Good day, groom.", to_npc=groom)
        check("E3 a line to the groom engages him; he keeps his fort node",
              groom in main.active_parley_members and L.get(groom) == fort,
              f"{main.active_parley_members} {L.get(groom)}")
        check("E3 ...no unscoped read", "[earshot] unscoped" not in log3)

        # ---- H1 the hail is a shout: SEEN_M from where he stands, before any sheet ---------------
        reset()
        spots()

        def hail(cid):
            try:
                return main.hail_npc(main.HailRequest(npc_id=cid))
            except main.HTTPException as exc:
                return exc
        h_far = hail(ph_b)
        check("H1 a hail 60 m off is refused (409)", getattr(h_far, "status_code", None) == 409, str(h_far))
        check("H1 ...before any sheet is written",
              rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.is_placeholder, false)",
                   {"id": ph_b})[0][0] is True)
        check("H1 a townsman 300 m off: refused too", getattr(hail(far), "status_code", None) == 409)
        h_ok = hail(woman)
        check("H1 a hail 45 m off is answered", isinstance(h_ok, dict) and h_ok.get("status") == "ok",
              str(getattr(h_ok, "detail", h_ok)))
        check("H2 the hailed bailey soul keeps her fort node", L.get(woman) == fort, str(L.get(woman)))
        h_town = hail(near2)
        check("H1 a townsman 7 m off answers as ever, on the town", isinstance(h_town, dict)
              and L.get(near2) == town)
        with main._earshot_scope() as eh:
            check("H2 ...and she hears him while the hail lives", woman in eh.ids)

        # ---- H2 the talk, a turn on, and home after ------------------------------------------
        spots()
        _o, _l = chat("A word with you.", to_npc=woman)
        spots()
        _o, log4 = chat("How goes it in the yard?")
        check("H2 a turn on she is still of the talk (the prune keeps a linked-fort member)",
              woman in main.active_parley_members and "pruned stale member" not in log4,
              str(main.active_parley_members))
        main._clear_parley_state()
        check("H2 after the talk she is home on her fort node", L.get(woman) == fort, str(L.get(woman)))

        # ---- H4 (review B1/B2) a WALK-UP is measured where the client drew her ---------------
        reset()
        spots()

        def hail_at(cid, x, z):
            try:
                return main.hail_npc(main.HailRequest(npc_id=cid, at_x=x, at_z=z))
            except main.HTTPException as exc:
                return exc

        def stand_at(x):
            pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": town, "x": x, "z": LZ,
                                            "station": None, "walk_carry_m": 0})
        check("H4 a walk-up hail from 80 m (her drawn spot) is beyond call",
              getattr(hail_at(far, LX + 80, LZ), "status_code", None) == 409)
        stand_at(LX + 118.2)        # he walked up to her drawn figure; the server's map has her at 300 m
        h_w = hail_at(far, LX + 120, LZ)
        check("H4 walked up to her side, the hail is answered though the server's map moved her on",
              isinstance(h_w, dict) and h_w.get("status") == "ok", str(getattr(h_w, "detail", h_w)))
        with main._earshot_scope() as e4:
            check("H4 ...and she hears him: the hail is anchored at the meeting spot", far in e4.ids)
        stand_at(LX + 150)
        with main._earshot_scope() as e4b:
            check("H4 ...he walks 30 m off it: she no longer does", far not in e4b.ids)
        earshot.drop_hail(far)
        ie.release_hailed(far)
        stand()

        # ---- E3b (review) the fort node and the placeholder bodies on both grounds -------------
        reset()
        spots()
        earshot.note_spots(town, int(de.now_abs(conn)), [
            {"id": near, "x": LX + 5, "z": LZ}, {"id": groom, "x": LX + 15, "z": LZ, "bailey": True},
            {"id": ph_b, "x": LX + 10, "z": LZ, "bailey": True},
            {"id": phs[0], "x": LX + 3, "z": LZ - 3}])
        for c in (groom, steward, woman):
            L[c] = town                 # nobody stands on the fort node at entry
        with main._earshot_scope() as e5:
            check("E3b the fort's own node is the street though nobody stood on it",
                  fort in e5.rooms and e5.street_room(fort))
            L[groom] = fort             # mid-turn: the groom steps into the bailey
            check("E3b ...a soul who steps onto it mid-turn is still outside", e5.outside(groom, L))
            ids_t, ids_f = main._ear_ids_in(town), main._ear_ids_in(fort)
            check("E3b a bailey speaker's room (the fort) gets the street's earshot, not None",
                  ids_f is not None and ids_f == ids_t, f"{ids_f} {ids_t}")
            m_t = {m["cid"] for m in mp.masked_in_room(conn, town, L, limit=40, ids=ids_t)}
            m_f = {m["cid"] for m in mp.masked_in_room(conn, fort, L, limit=40, ids=ids_f)}
            check("E3b masked bodies: the bailey placeholder and the town one, from either side",
                  {ph_b, phs[0]} <= m_t and m_t == m_f, f"{m_t} {m_f}")
            check("E3b ...indoors (no ids) the room rule stands", main._ear_ids_in(keep_room) is None)

        # ---- P1c E9 the eye: SEEN_M of the lord, the bailey included ------------------------------
        reset()
        spots()
        now9 = int(de.now_abs(conn))
        with main._earshot_scope():
            w9 = {w["cid"]: w for w in eyeshot.who_sees(conn, town, near, L, now9, limit=40)}
        check("E9 a kiss in the market is seen by the bailey groom (15 m) and the woman at 45 m",
              {groom, woman} <= set(w9), str(sorted(w9)))
        check("E9 ...never at 60 m, 300 m or from a keep room", not set(w9) & {ph_b, far, keeper},
              str(sorted(w9)))
        check("E9 ...a bailey watcher is no 'adjacent' one", not w9.get(groom, {}).get("adjacent"))
        w9u = {w["cid"] for w in eyeshot.who_sees(conn, town, near, L, now9, limit=40)}
        # W4.4 (G#16): outside the lord's scope the town node's old room rule (everyone on the node sees)
        # is gone too - a street kiss is seen within SEEN_M of the kisser, never across the town.
        check("E9 outside the lord's scope a street kiss is not seen across the town (300 m)",
              far not in w9u, str(sorted(w9u)))

        # ---- P1c E10 a spoken ask or a reach is the earshot's ---------------------------------
        reset()
        spots()

        def code(fn, *a):
            try:
                fn(*a)
                return None
            except main.HTTPException as exc:
                return (exc.status_code, str(exc.detail))
        f_g = code(main.follow_request, groom)
        check("E10 'walk with me' to the bailey groom in earshot is no 'not at hand'",
              f_g is None or "not at hand" not in f_g[1], str(f_g))
        if groom in ie.player_tails():
            ie._end_follow(conn, groom, int(de.now_abs(conn)))
        check("E10 ...to a townsman 300 m off: 409", (code(main.follow_request, far) or (0,))[0] == 409)
        check("E10 the lead ask: 409 at 300 m", (code(main.lead_request, far) or (0,))[0] == 409)
        check("E10 a shove at 300 m: 409",
              (code(main.contact_request, far, main.ContactRequest(verb="push")) or (0,))[0] == 409)
        pp = main.post_pickpocket(main.PickpocketRequest(target_id=far))
        check("E10 a pickpocket at 300 m is out of reach", pp.get("ok") is False
              and "within reach" in str(pp.get("reason")), str(pp))

        # ---- P1c E8 members leaving by distance (USER DECISIONS 1+2) --------------------------
        reset("parley", {pid, near, near2, groom, steward, woman})
        spots()
        with main._earshot_scope():
            pass                        # every member anchored where he stands
        stand_at(LX + 10)
        with main._earshot_scope() as e8:
            check("E8 a member 10 m from where she joined stays", not earshot.left_behind(near, e8))
        stand()
        o_tails, o_wh = ie.player_tails, ie.walking_holds_of
        ie.player_tails = lambda parked=False: {near2}
        # (review nit 1) the holds through the ONE accessor, either side: the groom's hand is in
        # the lord's (his side), the steward's arm is read from hers; the seated woman holds none
        ie.walking_holds_of = lambda c: ({groom: "hold_hands"} if c == pid
                                         else {pid: "arm"} if c == steward else {})
        try:
            spots()
            stand_at(LX - 30)           # (away from all of them: nobody near him on the map)
            _o8, log8 = chat("Come along, all of you.")
        finally:
            ie.player_tails, ie.walking_holds_of = o_tails, o_wh
            stand()
        left8 = {c for c in (near, near2, groom, steward, woman)
                 if f"[earshot] member {c} left behind" in log8}
        check("E8 he walks 30 m off: the bystander-member and the seated bailey member leave",
              left8 == {near, woman}, str(left8))
        check("E8 ...through the ordinary door ('pruned stale member')",
              log8.count("pruned stale member") >= 2)
        check("E8 ...the follower, the hand in his and the arm in his stay", not left8 & {near2, groom, steward})
        check("E8 ...no unscoped read", "[earshot] unscoped" not in log8)
        review_block(pid, town, fort, near, near2, far, groom, steward, woman, ph_b, chat, reset,
                     spots, stand, stand_at, LX, LZ)
    finally:
        move_engine.castle_link = o_link
        ie.release_hailed(woman)
        ie.release_hailed(near2)
        ie.release_hailed(far)
        earshot.drop_hail()
        reset()


def review_block(pid, town, fort, near, near2, far, groom, steward, woman, ph_b, chat, reset,
                 spots, stand, stand_at, LX, LZ):
    """The P1c Neon review: a deed's glances, a bailey soul at hand and following, 'Bid them
    stay', the leave rule before an NPC's turn, a fresh talk's leavers, the map's near."""
    from db import sneak_state

    def quiet(fn, *a):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out = fn(*a)
        sys.stdout.write(buf.getvalue()[-2000:])
        return out, buf.getvalue()

    # ---- RB1 a deed's glances are the eye's (SEEN_M), not the town's --------------------------
    reset()
    spots()
    with main._earshot_scope():
        g = {m["cid"] for m in sneak_state.glance_roster(conn, L, town)}
    check("RB1 a deed's glances in the street: the bailey groom (15 m) and the woman (45 m)",
          {groom, woman} <= g, str(sorted(g)))
    check("RB1 ...never 60 m or 300 m off", not g & {ph_b, far}, str(sorted(g)))
    gu = {m["cid"] for m in sneak_state.glance_roster(conn, L, town)}
    check("RB1 outside the lord's scope the room's rule stands", far in gu and groom not in gu)

    # ---- RB3 a bailey soul is at hand for a body's reach and a catch ---------------------------
    p3 = {"id": pid, "name": "the lord"}
    with main._earshot_scope():
        check("RB3 at hand: the bailey groom, never the far townsman",
              earshot.at_hand(town, groom, L) and not earshot.at_hand(town, far, L))
        ev_g = main._catch_entry_event(conn, p3, [], {"observer": groom, "kind": "stealing"},
                                       "look_away", "He looks away.", room_id=town)
        ev_f = main._catch_entry_event(conn, p3, [], {"observer": far, "kind": "stealing"},
                                       "look_away", "He looks away.", room_id=town)
    check("RB3 a bailey witness 15 m off is there for the catch; 300 m off is not",
          ev_g is not None and ev_f is None, f"{ev_g} {ev_f}")
    check("RB3 unscoped, the node test stands",
          not earshot.at_hand(town, groom, L) and earshot.at_hand(town, far, L))

    # ---- RB2 the bailey groom follows him, end to end -------------------------------------------
    now = int(de.now_abs(conn))
    lord = {"is_player": True, "cid": pid, "name": "the lord"}
    with main._earshot_scope():
        r2 = ie._begin_follow(conn, fort, groom, "the groom", lord, L, [], pid, None, now,
                              reason="asked by the lord", max_min=240, on_lost="end")
    check("RB2 the bailey groom in earshot falls in behind him", r2 == "follow:begin"
          and groom in ie.player_tails(), str(r2))
    ie._advance_follows(conn, fort, L, [], pid, None, now + 1)
    check("RB2 ...and a pass on he is at his heels on the town", L.get(groom) == town
          and groom in ie.player_tails(), str(L.get(groom)))
    ie._end_follow(conn, groom, now)
    spots()
    r2u = ie._begin_follow(conn, fort, groom, "the groom", lord, L, [], pid, None, now,
                           reason="asked by the lord", max_min=240, on_lost="end")
    check("RB2 ...outside the lord's street scope the door graph's rule stands",
          r2u != "follow:begin", str(r2u))
    if groom in ie.player_tails():
        ie._end_follow(conn, groom, now)

    # ---- RB4 'Bid them stay' is scoped and re-anchors her where he stands ------------------------
    reset("parley", {pid, near2})
    spots()
    with main._earshot_scope():
        ie._begin_follow(conn, fort, near2, "near2", lord, L, [], pid, None, now, on_lost="end")
    stand_at(LX - 40)               # forty metres with her at his heels
    rel, log4 = quiet(main.follow_release, near2)
    check("RB4 'Bid them stay' releases her, no unscoped read", rel.get("released") is True
          and "[earshot] unscoped" not in log4, str(rel))
    with main._earshot_scope() as e4:
        check("RB4 ...and she is anchored at his side, not where she joined",
              not earshot.left_behind(near2, e4))
    stand()

    # ---- RS4 the leave rule runs before an NPC's turn too ---------------------------------------
    reset("parley", {pid, near, near2})
    spots()
    with main._earshot_scope():
        pass
    stand_at(LX - 30)
    o_ai, o_sel = main.ai_client, pt.select_speaker
    main.ai_client, pt.select_speaker = object(), lull
    try:
        _w, logw = quiet(main.post_parley_who_next)
    finally:
        main.ai_client, pt.select_speaker = o_ai, o_sel
        stand()
    check("RS4 who_next: the members he walked off from leave before a floor is bid",
          not {near, near2} & main.active_parley_members, str(main.active_parley_members))
    check("RS4 ...through the ordinary door", "left behind" in logw)

    # ---- RS2 a fresh talk forgets the last talk's leavers ---------------------------------------
    reset("parley", {pid, near})
    spots()
    earshot.note_left(far)
    with main._earshot_scope():
        pass
    check("RS2 a talk with no member carried over clears the leavers", far not in earshot._LEFT)
    earshot.note_left(far)
    with main._earshot_scope():
        pass
    check("RS2 ...an ongoing talk keeps them", far in earshot._LEFT)

    # ---- RN2 one the map has near him now is with him (he walked up to / trails her) -----------
    reset("parley", {pid, groom})
    spots()
    with main._earshot_scope():
        pass                        # anchored where he stands
    stand_at(LX + 30)               # 30 m from where she joined, 15 m from her on the map
    with main._earshot_scope() as en:
        check("RN2 walked up to the bailey groom: no 'left behind' at 15 m",
              not earshot.left_behind(groom, en))
    stand_at(LX - 30)
    with main._earshot_scope() as en2:
        check("RN2 ...he walks 60 m back (45 m from her on the map): she is left behind",
              earshot.left_behind(groom, en2))
    stand()
    reset()


def p31_block(pid, town, written, phs, chat, reset, stand, LX, LZ):
    """P3.1: one outdoor scope, moving-ring translation vs stationary talk stand,
    drawn-castle ref acceptance & stale-check, whispered group plot_ask, NPC-only
    blackmail player=None path, symmetric hamlet_speaker."""
    import json
    import math
    import player_api
    import world_api
    from db import blackmail, deeds, plot_schemes, plots, verb_law

    fort = move_engine._home_fort(pid)
    keep_room = next((r for (r,) in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort}) if move_engine.grounds_of(r) is None), None) if fort else None
    check("P3.1 substrate: fort and keep room", bool(fort and keep_room), f"{fort} {keep_room}")
    if not (fort and keep_room):
        return
    near, near2, far, drift = written
    now = int(de.now_abs(conn))

    # ---- E13: lone castle grounds IS street mode -----------------------------------------------
    o_link = move_engine.castle_link
    move_engine.castle_link = lambda n: None
    try:
        reset()
        earshot.clear()
        L[pid] = fort
        L[near] = fort
        L[near2] = fort
        L[far] = keep_room
        pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": fort, "x": LX, "z": LZ,
                                        "station": None, "walk_carry_m": 0})
        earshot.note_spots(fort, now, [
            {"id": near, "x": LX + 15.0, "z": LZ},
            {"id": near2, "x": LX + 40.0, "z": LZ},
            {"id": far, "x": LX + 3.0, "z": LZ},
        ])
        with main._earshot_scope() as e13:
            check("E13 lone castle grounds is street mode",
                  e13.mode == "street" and e13.town == fort, f"{e13.mode} {e13.town}")
            check("E13 groom 15 m off hears, steward 40 m off seen not heard, keep room never",
                  near in e13.ids and near2 not in e13.ids and near2 in e13.seen
                  and far not in (e13.ids | e13.seen | e13.grounds),
                  f"ids={sorted(e13.ids)} seen={sorted(e13.seen)}")
    finally:
        move_engine.castle_link = o_link

    # ---- E14 & E14b: pose POST moves arm partner, NOT stationary parley member -----------------
    o_seed = move_engine.seed_street
    move_engine.seed_street = lambda *a, **k: 0
    try:
        reset("parley", {pid, near2})
        earshot.clear()
        L[pid] = L[near] = L[near2] = town
        stand()
        lord_t = {"is_player": True, "cid": pid, "name": "the lord"}
        with main._earshot_scope():
            ie._begin_follow(conn, town, near, "ArmPartner", lord_t, L, [], pid, [], now,
                             reason="arm in arm", on_lost="end", abreast=True)
        life0 = world_api.world_settlement_life(town)
        p0 = {p["id"]: (p["x"], p["z"]) for p in (life0 or {}).get("people") or []}
        check("E14 substrate: arm partner and stationary member drawn by /life",
              near in p0 and near2 in p0, f"near={near in p0} near2={near2 in p0}")
        if near in p0 and near2 in p0:
            ax0, az0 = p0[near]
            sx0, sz0 = p0[near2]
            # Walk 30 m on via /api/pose
            player_api.set_player_pose(player_api.PoseBody(x=LX + 30.0, z=LZ, walked=0.0, ref=town))
            sm_after = earshot.fresh_spots(town, int(de.now_abs(conn))) or {}
            ax1, az1 = sm_after.get(near, (None, None, None))[:2]
            sx1, sz1 = sm_after.get(near2, (None, None, None))[:2]
            snap_after = earshot.snapshot(conn, pid, L, lambda: set(main.active_parley_members))
            check("E14 after pose POST 30 m on: arm partner translated beside new spot & heard",
                  ax1 is not None and abs(ax1 - (ax0 + 30.0)) < 1e-4 and abs(az1 - az0) < 1e-4
                  and snap_after.hears(near),
                  f"arm=({ax0},{az0})->({ax1},{az1}) hears={snap_after.hears(near)}")
            check("E14b stationary parley member did NOT move in cached _SPOTS",
                  sx1 is not None and abs(sx1 - sx0) < 1e-4 and abs(sz1 - sz0) < 1e-4,
                  f"stat=({sx0},{sz0})->({sx1},{sz1})")
            life1 = world_api.world_settlement_life(town)
            p1 = {p["id"]: (p["x"], p["z"]) for p in (life1 or {}).get("people") or []}
            check("E14b next /life draws stationary member at her stand, not beside him",
                  near2 in p1 and math.hypot(p1[near2][0] - sx0, p1[near2][1] - sz0) < 1e-4
                  and math.hypot(p1[near2][0] - (LX + 30.0), p1[near2][1] - LZ) > 20.0,
                  f"p1={p1.get(near2)} stand=({sx0},{sz0})")
            snap1 = earshot.snapshot(conn, pid, L, lambda: set(main.active_parley_members))
            check("E14b left_behind(stationary) is True at 30 m",
                  near2 not in snap1.ids and earshot.left_behind(near2, snap1) is True,
                  f"in_ids={near2 in snap1.ids}")
            # Walk back within HEARD_M of her stand
            player_api.set_player_pose(player_api.PoseBody(x=LX + 5.0, z=LZ, walked=0.0, ref=town))
            snap2 = earshot.snapshot(conn, pid, L, lambda: set(main.active_parley_members))
            check("E14b walking back within HEARD_M puts her in ears.ids again",
                  near2 in snap2.ids, f"ids={sorted(snap2.ids)}")
    finally:
        ie._end_follow(conn, near, now)
        move_engine.seed_street = o_seed
        earshot.clear()
        reset()

    # ---- E14c & E14d: drawn-castle bailey member stays in talk; pose ref=town from fort --------
    move_engine.castle_link = lambda n: ({"town_id": town, "fort_id": fort, "feat": {}}
                                         if n in (town, fort) else None)
    try:
        reset("parley", {pid, near})
        L[pid] = town
        L[near] = fort
        stand()
        earshot.note_spots(town, int(de.now_abs(conn)), [
            {"id": near, "x": LX + 15.0, "z": LZ, "bailey": True},
        ])
        _o14c, log14c = chat("Stand fast at the gate.")
        check("E14c bailey member stays in the talk while lord stands on drawn town's street",
              near in main.active_parley_members and "pruned stale member" not in log14c,
              f"members={main.active_parley_members}")
        L[pid] = fort
        player_api.set_player_pose(player_api.PoseBody(x=LX + 12.0, z=LZ + 4.0, walked=0.0, ref=town))
        p_ref = (pose_store.get_pose(conn, pid) or {}).get("ref")
        check("E14d pose POSTed with ref=drawn town while live node is fort stores under town",
              p_ref == town, f"ref={p_ref} expected={town}")
    finally:
        move_engine.castle_link = o_link
        L[pid] = town
        stand()
        reset()

    # ---- E15: whispered group plot_ask earshot_cids == other talk members ----------------------
    o_pwh = main.player_whispering
    o_asleep = verb_law._asleep
    try:
        reset("parley", {pid, near, near2})
        L[pid] = L[near] = L[near2] = L[drift] = keep_room
        for r in rows("MATCH (p:PlotNode) WHERE p.leader_id = $p AND p.state IN ['brewing','ripe'] "
                      "RETURN p.id", {"p": pid}):
            plots.set_state(conn, str(r[0]), "abandoned", now_min=now)
        st15 = plot_schemes.start_plot(conn, pid, far, "kill", "poison", now_min=now)
        pid15 = st15.get("plot_id", "")
        pl15, np15 = main.fetch_characters(conn, scene_ids=[pid, near, near2, drift])
        by15 = {n["id"]: n for n in np15}
        main.player_whispering = True
        verb_law._asleep = lambda _c, _cid, _now: False
        out15 = {}
        main._deed_chips(conn, pl15, [by15[near]],
                         [{"verb": "plot_support", "target_cid": near, "plot_id": pid15}],
                         "", now, out=out15)
        ask15 = out15.get("plot_ask") or {}
        check("E15 whispered group plot_ask earshot_cids == other talk members (not [] or outsider)",
              ask15.get("whispered") is True and ask15.get("earshot_cids") == [near2],
              f"ask={ask15} expected=[{near2}]")
    finally:
        main.player_whispering = o_pwh
        verb_law._asleep = o_asleep
        main.parley_plot_ask = None
        reset()

    # ---- E15b: NPC-only blackmail scene (player=None) in another place untouched ---------------
    o_env = os.environ.get("SOVEREIGN_NO_LLM")
    try:
        reset()
        L[pid] = town           # lord is far away on the town street
        L[near] = L[near2] = L[drift] = keep_room
        sec_id = deeds.record(conn, "intimacy", near2, partner_ids=[far],
                              facts=["married_other"], minute=now - 3000)
        deeds.learn(conn, near, sec_id, "told", now - 2500, feel=False, queue=False)
        dem = blackmail.open_demand(conn, near, near2, sec_id, "coin", via="in_person",
                                    now_min=now, amount=10)
        bmid = (dem.get("demand") or {}).get("id", "")
        _pl_b, np_b = main.fetch_characters(conn, scene_ids=[near, near2, drift])
        by_b = {n["id"]: n for n in np_b}
        all_b = [by_b[near], by_b[near2], by_b[drift]]

        class _StubLLM:
            class _M:
                content = json.dumps({"thought": "t", "acts": [], "voice": "normal",
                                      "speech": "Do not speak of it.", "beat": "", "feelings": [],
                                      "mood": None, "leave_room": False, "order": None,
                                      "resolve": None, "order_response": None,
                                      "note_to_self": None, "stated_facts": {}})
                reasoning_content = ""
            class _R:
                choices = []    # filled below: a nested class body cannot see _StubLLM._M
            class _Comp:
                def create(self, **kw):
                    return _StubLLM._R()
            chat = type("C", (), {"completions": _Comp()})()
        _StubLLM._R.choices = [type("Ch", (), {"message": _StubLLM._M()})()]

        import parley_session as _ps_bm
        _sess_bm = _ps_bm.NpcParley([near, near2])

        os.environ["SOVEREIGN_NO_LLM"] = "0"
        pt.resolve_turn(
            main, conn, _StubLLM(), None, all_b, by_b, all_b, by_b[near2],
            {"bid": 10, "interrupt": False, "motive": "x"}, actor=by_b[near],
            source_text="Pay me.", trade_side_effects=False, full_brackets=True,
            sess=_sess_bm, tag="probe")
        st_bm = blackmail.get_demand(conn, bmid) or {}
        ext_id = st_bm.get("extorted_deed_id") or ""
        heard_drift = bool(ext_id and rows(
            "MATCH (:Character {id: $c})-[:KNOWS_DEED]->(:Deed {id: $d}) RETURN 1",
            {"c": drift, "d": ext_id}))
        check("E15b NPC-only blackmail scene (player=None) records extorted for bystander in all_chars",
              bool(ext_id) and heard_drift, f"ext={ext_id} drift_knows={heard_drift}")
    finally:
        if o_env is None:
            os.environ.pop("SOVEREIGN_NO_LLM", None)
        else:
            os.environ["SOVEREIGN_NO_LLM"] = o_env
        reset()

    # ---- E16: symmetric hamlet_speaker & co_present (fort <-> hamlet) --------------------------
    ham = earshot._hamlet_id(fort)
    locs16 = dict(L)
    locs16[pid] = fort
    locs16[near] = ham
    locs16[far] = ham
    mem16 = {pid, near}
    check("E16 fort-ground lord hears hamlet member",
          earshot.hamlet_speaker(fort, near, locs16, mem16)
          and earshot.co_present(fort, near, locs16, mem16))
    locs16[pid] = ham
    locs16[near] = fort
    locs16[far] = fort
    check("E16 hamlet lord hears fort-grounds member (symmetric)",
          earshot.hamlet_speaker(ham, near, locs16, mem16)
          and earshot.co_present(ham, near, locs16, mem16))
    check("E16 non-member un-hailed fort soul is not co_present with hamlet lord",
          not earshot.hamlet_speaker(ham, far, locs16, mem16)
          and not earshot.co_present(ham, far, locs16, mem16))


def run():
    pid = move_engine.player_id()
    today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    conn.execute("MATCH (g:GameState) SET g.current_time = 720")
    towns = [r[0] for r in rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                                "RETURN s.id ORDER BY s.id")]
    from db import npc_scene
    town = next((t for t in towns if npc_scene._street_town(conn, {"room": t})), None)
    written = [c for c, dob in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.dob ORDER BY c.id")
        if dob and today.year - dob.year >= 18][:4]
    phs = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = true "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.dob ORDER BY c.id LIMIT 40")
        if r[1] and today.year - r[1].year >= 18][:2]
    check("substrate: a street town, four grown written souls, two placeholders",
          bool(pid and town and len(written) == 4 and len(phs) == 2),
          f"{town} {written} {phs}")
    if not (pid and town and len(written) == 4 and len(phs) == 2):
        return finish()
    near, near2, far, drift = written
    ph_near, ph_far = phs
    move_engine.place_player(town, reason="earshot probe")
    for c in written + phs:
        L[c] = town
    LX, LZ = 500.0, 500.0

    def stand(ref=town):
        pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": ref, "x": LX, "z": LZ,
                                        "station": None, "walk_carry_m": 0})

    def spots(drift_at=8.0):
        for c in written + phs:     # (in the street, every one of them)
            L[c] = town
        earshot.note_spots(town, int(de.now_abs(conn)), [
            {"id": near, "x": LX + 5, "z": LZ}, {"id": near2, "x": LX - 6, "z": LZ + 4},
            {"id": drift, "x": LX + drift_at, "z": LZ},
            {"id": far, "x": LX + 300, "z": LZ}, {"id": ph_near, "x": LX + 3, "z": LZ - 3},
            {"id": ph_far, "x": LX + 200, "z": LZ + 200}])
    stand()
    spots()
    reset()

    # ---- E2 / E1 (reads) ---------------------------------------------------------------
    with main._earshot_scope() as e:
        check("E1 street mode in the town, the lord placed", e.mode == "street"
              and e.lord_xz == (LX, LZ), f"{e.mode} {e.lord_xz}")
        check("E1 the earshot: near, near2, drift and the near placeholder; never the far",
              {near, near2, drift, ph_near} <= set(e.ids) and far not in e.ids
              and ph_far not in e.ids, str(sorted(e.ids)))
        _p, cast = main._parley_cast(conn)
        ids = {n["id"] for n in cast}
        check("E1 the cast holds the near, not the far", near in ids and far not in ids, str(ids))
        aud = main._room_audience()
        check("E2 aloud: the near hear, the far does not",
              near in aud and far not in aud and pid in aud and ph_far not in aud)
        check("E2 a whisper: the lord and members only",
              main._room_audience("whisper") == set(main.active_parley_members) | {pid})
        masked = {m["cid"] for m in mp.masked_in_room(conn, town, L, limit=40,
                                                      ids=main._ear_ids_in(town))}
        check("E1 masked bodies: the near placeholder, never the far one",
              ph_near in masked and ph_far not in masked, str(masked))
    check("E12 outside any scope the reader keeps the room rule (no Ears)",
          main._street_ears() is None)

    # ---- E1 the talk itself --------------------------------------------------------------
    names_before = rows("MATCH (a:Character {id: $f})-[:KNOWS_NAME]->(b) RETURN count(b)",
                        {"f": far})[0][0]
    spots()
    out, log1 = chat(f"Good morrow. Have you seen the reeve today?", to_npc=near)
    check("E1 speaking to the near soul engages her",
          near in main.active_parley_members, str(main.active_parley_members))
    wit = set(main.witnessed_history)
    check("E1 the near witness the line, the far does not", near in wit and far not in wit,
          str(sorted(wit)))
    heard = [main._when.heard_of(t) for _w, t, *_r in list(main.session_history)]
    heard = [h for h in heard if h is not None]
    check("E1 the line's audience holds the near, never the far",
          bool(heard) and all(far not in h for h in heard) and any(near in h for h in heard),
          str(heard[-1:]))
    names_after = rows("MATCH (a:Character {id: $f})-[:KNOWS_NAME]->(b) RETURN count(b)",
                       {"f": far})[0][0]
    check("E1 the far soul is taught no name", names_after == names_before,
          f"{names_before} -> {names_after}")
    check("E12 no unscoped earshot read during the street talk", "[earshot] unscoped" not in log1)

    spots()
    out2, log2 = chat("And you there?", to_npc=far)
    check("E1 a line aimed at the far soul does not draw her in",
          far not in main.active_parley_members, str(main.active_parley_members))
    check("E12 ...no unscoped read", "[earshot] unscoped" not in log2)
    spots()
    with main._earshot_scope():
        ok_far, line_far, _n, _m = main._player_invite(conn, {"id": pid}, far, 0)
        ok_n2, _l2, _n2, _m2 = main._player_invite(conn, {"id": pid}, near2, 0)
    check("E1 the far soul cannot be called over", ok_far is False, line_far)
    check("E1 ...the near one passes the presence gate (asleep or full is another refusal)",
          ok_n2 is True or "not here" not in str(_l2),
          f"{_l2} loc={L.get(near2)}")

    # ---- E7' a drifting bystander is no leaver ---------------------------------------------
    # (the lull above SETTLES the talk, and a close rightly remembers every witness: the
    # mid-talk sweep is driven here as parley_turn drives it, with the street's grounds)
    reset("parley", {pid, near})
    spots(drift_at=30.0)
    gone = near2
    for c in (drift, gone):
        main.witnessed_history[c] = [("x", "a"), ("y", "b"), ("x", "c")]
    o_mem = main.generate_single_character_memory
    main.generate_single_character_memory = lambda *a, **k: None
    try:
        with main._earshot_scope() as e7:
            L[gone] = "loc_somewhere_indoors"        # this one truly walked off the street
            check("E7' substrate: drift is out of earshot, still on the town's grounds",
                  drift not in e7.ids and drift in e7.grounds)
            _p7, c7 = main._parley_cast(conn)
            main.check_and_summarize_leavers(
                [n for n in c7 if L.get(n["id"]) == town], still_here=e7.grounds_now(L))
    finally:
        main.generate_single_character_memory = o_mem
        L[gone] = town
    check("E7' a bystander who drifted out of earshot (still in town) is not summarised",
          drift not in main.summarized_characters, str(sorted(main.summarized_characters)))
    check("E7' ...one who left the street still is", gone in main.summarized_characters)
    src = open(pt.__file__, encoding="utf-8").read()
    check("E7' parley_turn's mid-talk sweep passes the street's grounds (bystanders)",
          "still_here=_ears_lv.bystanders_now(" in src)

    # ---- P1c E7 a bystander drifting 21 -> 24 m over four turns; a member who LEFT is summarised
    reset("parley", {pid, near})
    main.witnessed_history[drift] = [("x", "a"), ("y", "b"), ("x", "c")]
    main.witnessed_history[far] = [("x", "a"), ("y", "b"), ("x", "c")]
    main.generate_single_character_memory = lambda *a, **k: None
    try:
        for d7 in (21.0, 22.5, 23.0, 24.0):
            spots(drift_at=d7)
            with main._earshot_scope() as e7b:
                if d7 == 24.0:
                    earshot.note_left(far)      # he walked off from her: she left the talk
                _p7b, c7b = main._parley_cast(conn)
                main.check_and_summarize_leavers(
                    [n for n in c7b if L.get(n["id"]) == town],
                    still_here=e7b.bystanders_now(L))
    finally:
        main.generate_single_character_memory = o_mem
    check("E7 a bystander drifting 21 -> 24 m over four turns: no summary",
          drift not in main.summarized_characters, str(sorted(main.summarized_characters)))
    check("E7 ...a member who left by distance (still on the grounds) is summarised",
          far in main.summarized_characters)
    earshot.drop_hail()

    # ---- P1c the opener: who is listed as overhearing; the late opening's landing -------------
    reset()
    spots()
    ctx = ie._earshot_context()
    oth = ctx.run(ie._street_others, town, L, near, pid)
    check("P1c the opener's context carries the lord's earshot (a thread runs inside it)",
          oth is not None and near2 in oth and far not in oth and near not in oth, str(oth))
    import threading
    got = {}
    th = threading.Thread(target=ctx.run, args=(lambda: got.setdefault(
        "o", ie._street_others(town, L, near, pid)),))
    th.start()
    th.join()
    check("P1c ...on another thread too", got.get("o") == oth, str(got))
    check("P1c outside any scope the opener keeps the room rule", ie._street_others(
        town, L, near, pid) is None)
    # (The late-written opening and /api/approach/opening were retired 11-30, PLAN_opener:
    # a walk-up's first word is a parley turn, and the parley is earshot-scoped itself.
    # What stays is the walk-up's own reader of the street's ears.)
    src_ie = open(ie.__file__, encoding="utf-8").read()
    check("P1c a walk-up reads the street's ears in the earshot's context",
          "_earshot_context().run(_street_others" in src_ie)

    # ---- E6 leave us ---------------------------------------------------------------------
    # On an unvisited Settlement (never opened via /api/world/settlement/{id}),
    # Kuzu has zero child Structures, so send_out._outdoor_exit (P1.2b, 06f81fe8)
    # and departure_barrier (R4-P3, 4317e7ba) rightly find no building to withdraw
    # into. Mint one enterable Structure on the copy when the town has none, matching
    # a visited street, without changing what E6 asserts.
    import json as _json_e6
    _has_exit_e6 = False
    for _sid_e6, _sb_e6 in rows(
            "MATCH (p:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id",
            {"t": town}):
        try:
            _ps_e6 = str((_json_e6.loads(_sb_e6 or "{}") or {}).get("plot_state") or "").lower()
        except Exception:
            _ps_e6 = ""
        if _ps_e6 not in ("ruin", "burnt", "empty", "spare"):
            _has_exit_e6 = True
            break
    if not _has_exit_e6:
        _st_e6 = "loc_probe_earshot_inn"
        if not rows("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": _st_e6}):
            conn.execute(
                "CREATE (:LocationNode {id: $id, name: $nm, type: 'Structure', "
                "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
                "width: 10.0, height: 10.0, z_level: 0, polygon: '', footprint: '', "
                "blob: $b, visual_buildings: '', visual_roads: ''})",
                {"id": _st_e6, "nm": "The Market Inn",
                 "b": _json_e6.dumps({"charter_subcategory": "Inn"})})
        if not rows("MATCH (a:LocationNode {id: $a})-[:CONTAINS]->(b:LocationNode {id: $b}) "
                    "RETURN a.id", {"a": town, "b": _st_e6}):
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                         "CREATE (a)-[:CONTAINS]->(b)", {"a": town, "b": _st_e6})
    reset("parley", {pid, near})
    for c in written:
        L[c] = town
    spots()
    sent = []
    o_send = ie.send_to

    def _spy(*a, **kw):
        sent.append(a[2] if len(a) > 2 else kw.get("cid"))
        return o_send(*a, **kw)
    ie.send_to = _spy
    try:
        _o6, log6 = chat("Leave us.", tokens=[{"verb": "command", "do": "leave",
                                               "target_cid": "@outsiders"}])
    finally:
        ie.send_to = o_send
    check("E6 leave us: the near bystander is sent away", near2 in sent, str(sent))
    check("E6 ...the far soul is not", far not in sent, str(sent))

    # ---- E5 unplaced: fail closed ----------------------------------------------------------
    reset("parley", {pid, near})
    for c in written:
        L[c] = town
    stand(ref="loc_not_this_town")
    spots()
    with main._earshot_scope() as e5:
        _p5, c5 = main._parley_cast(conn)
        c5 = {n["id"] for n in c5}
    check("E5 unplaced lord: only his members hear", e5.mode == "street"
          and e5.ids_now() - {pid} == {near} and near2 not in c5 and near in c5,
          f"{sorted(e5.ids)} {c5}")
    stand()

    # ---- R review fixes (Neon P1a) -------------------------------------------------------------
    # R1 a cold miss: the /life it runs seeds a soul onto the street; she must be in earshot.
    reset("parley", {pid, near})
    import world_api
    o_life = world_api.world_settlement_life
    L[near2] = "loc_not_on_the_street"

    def _seed_life(sid):
        L[near2] = town
        earshot.note_spots(sid, int(de.now_abs(conn)), [{"id": near2, "x": LX + 4, "z": LZ}])
        return {"people": []}
    with earshot._LOCK:
        earshot._SPOTS.pop(town, None)
    world_api.world_settlement_life = _seed_life
    try:
        with main._earshot_scope() as r1:
            check("R1 a soul the cold miss seeded is in earshot", near2 in r1.ids,
                  str(sorted(r1.ids)))
    finally:
        world_api.world_settlement_life = o_life
        L[near2] = town
    # R2 a hail lives with the hail, not with the clock.
    spots()
    ie.hold_hailed(far)
    with main._earshot_scope() as r2a:
        check("R2 a held soul with no hail noted is no ear (300 m off)", far not in r2a.ids)
    with earshot._LOCK:
        earshot._HAILS[far] = (town, (LX + 300, LZ))
    with main._earshot_scope() as r2b:
        check("R2 a hailed soul hears him NOT once he stands 300 m from where she was hailed",
              far not in r2b.ids)
    with earshot._LOCK:
        earshot._HAILS[far] = (town, (LX + 10, LZ))
    with main._earshot_scope() as r2c:
        check("R2 ...but does while he stands by her", far in r2c.ids)
    main._clear_parley_state()
    with main._earshot_scope() as r2d:
        check("R2 the talk's end ends the hail", far not in r2d.ids and far not in earshot._HAILS)
    with earshot._LOCK:
        earshot._HAILS[far] = (town, (LX + 10, LZ))
    main._withdraw_from_parley(far, boost=False)
    check("R2 ...and so does letting her go", far not in earshot._HAILS)
    ie.release_hailed(far)
    # R3 the opener endpoints read the earshot's cast: the far soul cannot be engaged.
    reset("parley", {pid, near})
    spots()
    try:
        main.initiate_parley_endpoint(main.ParleyInitiateRequest(npc_id=far))
    except Exception as exc:
        print(f"[probe] initiate far: {exc}")
    check("R3 /api/parley/initiate cannot engage the far soul",
          far not in main.active_parley_members, str(main.active_parley_members))
    msrc = open(main.__file__, encoding="utf-8").read()
    check("R3 ...end-scene, parley/join, respond, initiate read _street_cast",
          msrc.count("player, npcs = _street_cast()") >= 4)
    # R4 a member is never baked in: one sent indoors mid-turn leaves the audience.
    reset("parley", {pid, near})
    spots()
    with main._earshot_scope() as r4:
        check("R4 the entry members are not baked into ids", near in r4.ids_now())
        L[near2] = "loc_somewhere_indoors"
        check("R4 a bystander sent indoors mid-turn is out of the audience",
              near2 not in main._room_audience() and near in main._room_audience())
    L[near2] = town
    # R5 a council sitting he is not at does not make the street a hall.
    import parley_session as ps
    o_fl, o_lab = ps.formal_live, ps.lord_at_board
    ps.formal_live, ps.lord_at_board = (lambda: True), (lambda m, p: False)
    try:
        with main._earshot_scope() as r5:
            check("R5 a sitting elsewhere: the street keeps its earshot", r5.mode == "street")
    finally:
        ps.formal_live, ps.lord_at_board = o_fl, o_lab
    # R6 a world switch / load forgets the spots and the hails.
    earshot.note_hail(near, r4)
    move_engine._forget_street_memos()
    check("R6 the world's memos cleared: no spots, no hails",
          not earshot._SPOTS and not earshot._HAILS)
    check("R7 the move hook runs inside the earshot scope",
          "with _earshot_scope():\n        return _move_parley_hook_impl(" in msrc)

    # ---- P1b: the castle's bailey and the hail's range ------------------------------------------
    bailey_block(pid, town, written, phs, chat, reset, stand, LX, LZ)

    # ---- E11 the spot map is /life's final list ---------------------------------------------
    import world_api
    from db import public_justice as pj
    o_dress = pj.dress_street
    moved = {}

    def _dress(conn_, sid, people, plan, now):
        o_dress(conn_, sid, people, plan, now)
        if people:
            people[0]["x"] += 137.0          # the condemned led onto the green
            moved["cid"] = people[0]["id"]
    pj.dress_street = _dress
    try:
        life = world_api.world_settlement_life(town)
    finally:
        pj.dress_street = o_dress
    served = {p["id"]: (p["x"], p["z"]) for p in life.get("people") or []}
    m11 = dict(earshot._SPOTS.get(town, [(0, {})])[-1][1])
    check("E11 the map holds every soul /life drew, at its served x,z",
          bool(served) and set(m11) == set(served) and all(
              abs(m11[c][0] - x) < 1e-6 and abs(m11[c][1] - z) < 1e-6
              for c, (x, z) in served.items()), f"{len(served)} served, {len(m11)} mapped")
    check("E11 ...a public-justice dressing included",
          bool(moved) and abs(m11[moved["cid"]][0] - served[moved["cid"]][0]) < 1e-6)

    # ---- P3.1: one outdoor scope (E13-E16) ----------------------------------------------------
    p31_block(pid, town, written, phs, chat, reset, stand, LX, LZ)

    # ---- E4 indoors byte-identical ------------------------------------------------------------
    reset()
    fort = move_engine._home_fort(pid)
    room = next((r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id ORDER BY r.id LIMIT 1", {"f": fort})), None) if fort else None
    check("E4 substrate: a room of his keep", bool(room))
    if room:
        move_engine.place_player(room, reason="earshot probe indoors")
        r_now = L.get(pid)
        for c in written[:2] + phs[:1]:
            L[c] = r_now
        _p0, c0 = main._parley_cast(conn)
        a0 = main._room_audience()
        m0 = mp.masked_in_room(conn, r_now, L, limit=8)
        with main._earshot_scope() as e4:
            _p1, c1 = main._parley_cast(conn)
            a1 = main._room_audience()
            m1 = mp.masked_in_room(conn, r_now, L, limit=8, ids=main._ear_ids_in(r_now))
        check("E4 indoors the scope is the room", e4.mode == "room", e4.mode)
        check("E4 ...the cast identical", [n["id"] for n in c0] == [n["id"] for n in c1])
        check("E4 ...the audience identical", a0 == a1)
        check("E4 ...the masked bodies identical", m0 == m1)
    finish()


if __name__ == "__main__":
    run()
