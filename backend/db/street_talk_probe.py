"""
STREET TALK OVERHEARD (Towns B4) - the server half the street's bubbles stand on.

The client (SettlementTier + core/sceneTalk.ts) hangs a town scene's lines over
its speakers when the lord is within earshot, and its Join walks him over and
steps into the talk WITHOUT a hail (a hail resets the parley to two). That only
works if the town's pulse hands the street lord the talk, and the join door
seats every member from the street. Pinned here:

  S1 THE PULSE CARRIES IT. A line spoken in a town scene (room = the settlement)
     while the lord stands in that street rides POST /api/idle/pulse's town
     branch as `scene_talk`: the exchange key, the speaker's cid (what the client
     places the bubble by), the text, and `joinable` true (a live talk in his
     "room", nobody walking, no parley of his own).
  S2 DRAINED ON READ. The next pulse carries no stale copy of that line.
  S3 THE STREET JOIN. /api/scene/join from the street seats EVERY member of the
     talk in his parley (members and the parley's own member list) - the client
     opens the parley as the scene's continuation, never re-hailing.
  S4 JOINABLE FOLLOWS THE TRUTH. With a parley of his own open, a fresh line
     still rides the pulse (a bubble) but `joinable` is false.
  S5 THE STREET'S EAR, FAR (FIXES-2 G2). The lord ~200 m from the speakers, at
     the spots the street-life endpoint draws (street_spots == /life): the
     listener is told the deed, but the lord learns no deed, no name, gets no
     bubble, and the line is filed unheard (hist_heard / line_heard).
  S6 NEAR. ~10 m from the speaker: the deed, the name, heard, the bubble.
  S7 the street's bystanders are only those within earshot of the cast.
  S8 FAIL CLOSED: a speaker the street cannot place is never heard.
  S9 INDOORS / THE CASTLE: the room is the ear exactly as before.

No real LLM; pump_town is stubbed (the scene is opened by hand). Runs on a COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe street_talk_probe
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import lieges  # noqa: E402
from db import npc_scene  # noqa: E402

PASSED, FAILED = [], []
conn = main.conn
L = main.character_locations


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def q_rows(query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def q_one(query, params=None):
    r = q_rows(query, params)
    return r[0] if r else None


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


def journey(pid, frm, to, companions, trip):
    return {"v": 2, "trip_id": trip, "char_id": pid, "char_name": "The Lord",
            "from": frm, "to": to, "is_player": True, "state": "riding",
            "leg_index": 0,
            "itinerary": [{"day": 1, "m0": 0, "m1": 60, "f0": 0.0, "f1": 1.0,
                           "stop": {"type": "arrive"}}],
            "minutes_total": 60, "minutes_done": 60,
            "party": {"leader": pid, "companions": list(companions),
                      "knights": [], "guards": []}}


def pulse():
    """The real pulse with the town's actor loop stubbed: the probe opens the talk."""
    o_pt = ie.pump_town
    ie.pump_town = lambda *a, **k: "idle"
    main._last_pulse["t"] = 0.0         # back-to-back pulses: never the throttle's answer
    try:
        return main.idle_pulse(main.IdlePulseRequest())
    finally:
        ie.pump_town = o_pt


def run():
    main.ai_client = None
    pid = lieges.player_id(conn)
    home_fort = move_engine._home_fort(pid) if pid else None
    check("substrate: a living player and his home fort", bool(pid and home_fort))
    if not (pid and home_fort):
        return finish()
    tick_engine._save_journeys([])
    conn.execute("MATCH (g:GameState) SET g.current_time = 720")   # noon
    today = q_one("MATCH (g:GameState) RETURN g.current_date")[0]
    written = []
    for cid, dob in q_rows(
            "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN c.id, c.dob ORDER BY c.id"):
        if dob and (today.year - dob.year) >= 18:
            written.append(cid)
        if len(written) >= 2:
            break
    town = q_one("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                 "RETURN s.id ORDER BY s.id LIMIT 1")
    town = town[0] if town else None
    check("substrate: two grown written souls and a Settlement",
          len(written) >= 2 and bool(town), f"{written} {town}")
    if len(written) < 2 or not town:
        return finish()
    a_cid, b_cid = written
    names = {r[0]: r[1] for r in q_rows(
        "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name",
        {"ids": [a_cid, b_cid]})}

    # Into the town, the two of them in the street where he stands.
    journey_runtime.arrive_party(conn, journey(pid, home_fort, town, [], "b4_in"),
                                 L.__setitem__, [])
    tick_engine._player_arrival(journey(pid, home_fort, town, [], "b4_in"), events=[])
    L[pid] = town
    L[a_cid] = town
    L[b_cid] = town
    main.active_parley_members.clear()
    if npc_scene.live():
        npc_scene.close("probe: a clean slate")
    npc_scene.pop_scene_talk()          # nothing stale from the boot
    check("substrate: the lord stands in the street",
          tick_engine._player_settlement(L) == town, str(L.get(pid)))

    now = int(de.now_abs(conn))
    ok = npc_scene.open_scene(conn, town, {"cid": a_cid, "name": names.get(a_cid, "a")},
                              {"cid": b_cid, "name": names.get(b_cid, "b")}, town,
                              now, opening="A word.", reason="probe", tone="talk",
                              locations=L)
    sc = npc_scene.live()
    check("substrate: a talk opens in the street (room = the settlement)",
          bool(ok and sc and sc.get("room") == town), str(sc and sc.get("room")))
    if not sc:
        return finish()
    key = npc_scene._exchange_key(sc)
    line = "The bridge tolls went up again."
    npc_scene.show_line(key, a_cid, names.get(a_cid, "a"), line)

    # ---- S1 ------------------------------------------------------------------
    p1 = pulse()
    st = (p1 or {}).get("scene_talk") or {}
    check("S1 the town pulse carries scene_talk to the street lord", bool(st), str(p1)[:300])
    check("S1 ...keyed by the exchange", st.get("key") == key, f"{st.get('key')} vs {key}")
    lines = st.get("lines") or []
    check("S1 ...the speaker's cid and the text (the bubble's placement)",
          any(ln.get("cid") == a_cid and ln.get("text") == line for ln in lines), str(lines))
    check("S1 ...joinable: a live talk where he stands, no parley of his own",
          st.get("joinable") is True, str(st.get("joinable")))

    # ---- S2 ------------------------------------------------------------------
    p2 = pulse()
    check("S2 the next pulse is a real one (not the throttle's)",
          not (p2 or {}).get("throttled"), str(p2)[:200])
    check("S2 drained on read: the next pulse carries no stale line",
          not (p2 or {}).get("scene_talk"), str((p2 or {}).get("scene_talk")))

    # ---- S4 (before the join closes the scene) ----------------------------------
    import parley_session as ps
    o_busy = ps.player_parley_busy
    ps.player_parley_busy = lambda *a, **k: True
    o_lip = getattr(npc_scene, "_lord_in_parley", None)
    if o_lip:
        npc_scene._lord_in_parley = lambda *a, **k: True
    try:
        npc_scene.show_line(key, b_cid, names.get(b_cid, "b"), "Aye, and the ferry with them.")
        p4 = pulse()
    finally:
        ps.player_parley_busy = o_busy
        if o_lip:
            npc_scene._lord_in_parley = o_lip
    st4 = (p4 or {}).get("scene_talk") or {}
    check("S4 his parley open: the line still rides the pulse (a bubble)",
          any(ln.get("cid") == b_cid for ln in st4.get("lines") or []), str(st4))
    check("S4 ...but carries no Join", st4.get("joinable") is False, str(st4.get("joinable")))

    # ---- S3 ------------------------------------------------------------------
    try:
        r = main.post_scene_join(main.SceneJoinRequest(npc_id=a_cid))
    except Exception as exc:
        r = None
        check("S3 the street join door opens", False, repr(exc))
    if r is not None:
        mem = {m["cid"] for m in r.get("members") or []}
        check("S3 the street join seats every member", {a_cid, b_cid} <= mem, str(mem))
        live = set(main.active_parley_members or [])
        check("S3 ...and both stand in his parley (no reset to two-with-one)",
              {a_cid, b_cid} <= live, str(live))
        check("S3 ...the background scene is closed (the talk is his)",
              npc_scene.live() is None)
    earshot(pid, town, home_fort)
    finish()


def _knows_deed(cid, did):
    return bool(q_one("MATCH (a:Character {id: $a})-[:KNOWS_DEED]->(d:Deed {id: $d}) "
                      "RETURN count(*)", {"a": cid, "d": did})[0])


def _knows_name(cid, other):
    return bool(q_one("MATCH (a:Character {id: $a})-[:KNOWS_NAME]->(b:Character {id: $b}) "
                      "RETURN count(*)", {"a": cid, "b": other})[0])


def earshot(pid, town, home_fort):
    """S5-S9 THE STREET'S EAR (Towns B4, server half; FIXES-2 G2). A town scene's
    room is the whole settlement; the lord hears it only within STREET_EARSHOT_M of
    the speaker, at the spots the street-life endpoint draws."""
    import math
    import time as _time
    import world_api
    from db import deeds
    from db import pose_store

    taken = set(main.active_parley_members or [])   # S3's pair: not reused
    main.active_parley_members.clear()
    if npc_scene.live():
        npc_scene.close("probe: the ear's slate")
    npc_scene.pop_scene_talk()
    today = q_one("MATCH (g:GameState) RETURN g.current_date")[0]
    pool = []
    for cid, dob in q_rows(
            "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN c.id, c.dob ORDER BY c.id DESC"):
        if cid in taken or not dob or (today.year - dob.year) < 18:
            continue
        pool.append(cid)
        if len(pool) >= 4:
            break
    check("S5 substrate: four more grown written souls", len(pool) >= 4, str(pool))
    if len(pool) < 4:
        return
    sa, sb, actor_far, actor_near = pool
    for cid in (sa, sb):
        L[cid] = town
    names = {r[0]: r[1] for r in q_rows(
        "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name", {"ids": pool})}
    for a in (actor_far, actor_near):     # he must not know them going in (on the copy)
        conn.execute("MATCH (p:Character {id: $p})-[r:KNOWS_NAME]->(b:Character {id: $b}) "
                     "DELETE r", {"p": pid, "b": a})
    now = int(de.now_abs(conn))

    # Where the street draws the speakers (the endpoint the client paints from).
    # (the street's seeding sweeps a soul her schedule has elsewhere: stubbed,
    # the probe stood these two here by hand, as S1 does)
    o_seed = move_engine.seed_street
    move_engine.seed_street = lambda *a, **k: 0
    try:
        life = world_api.world_settlement_life(town)
    finally:
        move_engine.seed_street = o_seed
    drawn = {p["id"]: (p["x"], p["z"]) for p in (life or {}).get("people") or []}
    lord0, spots = npc_scene.street_spots(conn, town, [sa, sb], pid, L)
    check("S5 the street draws both speakers", sa in drawn and sb in drawn,
          f"{sa in drawn} {sb in drawn} of {len(drawn)}; locs={L.get(sa)} {L.get(sb)}")
    if sa not in drawn or sb not in drawn:
        return
    check("S5 the ear's spots ARE the street's (street_spots == /life x,z)",
          all(spots.get(c) is not None
              and math.hypot(spots[c][0] - drawn[c][0], spots[c][1] - drawn[c][1]) < 1e-6
              for c in (sa, sb)),
          f"{spots} vs {drawn.get(sa)} {drawn.get(sb)}")
    ax, az = drawn[sa]
    bx, bz = drawn[sb]

    def stand(x, z):
        pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": town, "x": x, "z": z,
                                        "station": None, "walk_carry_m": 0})

    def talk(actor, line):
        did = deeds.record(conn, "open_granary", actor, place_id=town, minute=now)
        ok = npc_scene.open_scene(conn, town, {"cid": sa, "name": names[sa]},
                                  {"cid": sb, "name": names[sb]}, town, now,
                                  opening=line, reason="probe", tone="talk", locations=L,
                                  tell_deed=did, tell_from=sa)
        sc = npc_scene.live()
        if not (ok and sc):
            return did, None
        npc_scene._speak_opening(conn, sc, sc["a"], sc["opening"], now, L, pid)
        return did, sc

    # ---- S5 FAR: 200 m from the speaker, as far from the other -------------------
    dx, dz = ax - bx, az - bz
    ln = math.hypot(dx, dz) or 1.0
    fx, fz = ax + dx / ln * 200.0, az + dz / ln * 200.0
    stand(fx, fz)
    check("S5 substrate: the lord stands ~200 m from both speakers",
          math.hypot(fx - ax, fz - az) > 150 and math.hypot(fx - bx, fz - bz) > 150)
    far_line = "They say the granary doors stood open all morning."
    did_far, sc = talk(actor_far, far_line)
    check("S5 substrate: the far talk opens and the opening is spoken",
          bool(sc and sc.get("lines")), str(sc and sc.get("lines")))
    if not sc:
        return
    check("S5 the deed's own lane ran (the listener was told it)",
          did_far and _knows_deed(sb, did_far))
    check("S5 out of earshot: the lord is NOT taught the deed",
          did_far and not _knows_deed(pid, did_far))
    check("S5 ...nor the doer's name", not _knows_name(pid, actor_far))
    check("S5 ...the line is filed unheard (hist_heard / line_heard)",
          (sc.get("hist_heard") or [True])[-1] is False
          and (sc.get("line_heard") or [True])[-1] is False,
          f"{sc.get('hist_heard')} {sc.get('line_heard')}")
    pf = pulse()
    stf = (pf or {}).get("scene_talk") or {}
    check("S5 ...and the pulse carries no bubble of it",
          not any(l.get("text") == far_line for l in stf.get("lines") or []), str(stf))
    check("S5 _player_sees says no", not npc_scene._player_sees(L, pid, conn))
    npc_scene.close("probe: the far talk done")
    npc_scene.pop_scene_talk()

    # ---- S6 NEAR: ~10 m from the speaker ------------------------------------------
    stand(ax + 6.0, az + 8.0)
    near_line = "The reeve's men opened the granary at dawn."
    did_near, sc = talk(actor_near, near_line)
    check("S6 substrate: the near talk opens", bool(sc and sc.get("lines")))
    if not sc:
        return
    check("S6 in earshot: the lord IS taught the deed", did_near and _knows_deed(pid, did_near))
    check("S6 ...and the doer's name", _knows_name(pid, actor_near))
    check("S6 ...the line is filed heard", (sc.get("hist_heard") or [False])[-1] is True,
          str(sc.get("hist_heard")))
    pn = pulse()
    stn = (pn or {}).get("scene_talk") or {}
    check("S6 ...and the pulse carries its bubble",
          any(l.get("cid") == sa and l.get("text") == near_line for l in stn.get("lines") or []),
          str(stn))
    t0 = _time.perf_counter()
    ears = npc_scene._ears_now(conn, sc, L)
    ms = (_time.perf_counter() - t0) * 1000.0
    raw = npc_scene._bystanders(conn, L, town, sa, sb)
    opened = list(sc.get("bystanders") or ())
    _l, bsp = npc_scene.street_spots(
        conn, town, [sa, sb] + [b["cid"] for b in ears + opened + raw], pid, L)

    def _near_cast(b):
        return any(npc_scene._within(bsp.get(b["cid"]), bsp.get(c)) for c in (sa, sb))
    check("S7 the street's ears are only those within earshot of the cast",
          all(_near_cast(b) for b in ears)
          and {b["cid"] for b in ears} == {b["cid"] for b in raw if _near_cast(b)},
          f"{len(ears)} of {len(raw)}")
    check("S7 ...the opening's ears too (the told deed reaches only these)",
          all(_near_cast(b) for b in opened), f"{len(opened)} of {len(raw)}")
    # This world's town is small (its crowd stands within one earshot), so the cut
    # is also shown on spots the probe chooses: one ear by the cast, one 200 m off,
    # one the street does not place.
    o_ss = npc_scene.street_spots
    fake = {sa: (0.0, 0.0), sb: (3.0, 0.0), "e_near": (10.0, 5.0),
            "e_far": (200.0, 0.0), "e_none": None}
    npc_scene.street_spots = lambda *a, **k: ((0.0, 0.0), dict(fake))
    try:
        cut = npc_scene._street_ears(conn, sc, [{"cid": c, "name": c} for c in
                                                ("e_near", "e_far", "e_none")], L)
    finally:
        npc_scene.street_spots = o_ss
    check("S7 ...the cut: the near ear kept, the far and the unplaced dropped",
          [b["cid"] for b in cut] == ["e_near"], str(cut))
    print(f"     (ears: {len(ears)} of {len(raw)} souls on the street, {ms:.0f} ms)")
    # FAIL CLOSED: a speaker the street does not place is not heard, even with him near.
    ghost = "ch_probe_nobody"
    check("S8 fail closed: an unplaced speaker is never heard",
          not npc_scene._player_sees(L, pid, conn, [ghost]))
    npc_scene.close("probe: the near talk done")
    npc_scene.pop_scene_talk()

    # ---- S9 INDOORS AND THE CASTLE: the room is the ear, exactly as before ----------
    rooms = [r[0] for r in q_rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 2", {"f": home_fort})]
    check("S9 substrate: two rooms of his keep", len(rooms) == 2, str(rooms))
    if len(rooms) < 2:
        return
    r_in, r_out = rooms
    locs = dict(L)
    locs[sa] = locs[sb] = r_in
    # P3.1 (one outdoor scope): castle grounds ARE an outdoor street; indoor rooms are not.
    check("S9 castle grounds are a street; its indoor rooms are no street",
          npc_scene._street_town(conn, {"room": home_fort}) is not None
          and npc_scene._street_town(conn, {"room": r_in}) is None)
    o_room = L.get(pid)
    L[sa] = L[sb] = r_in
    L[pid] = r_in
    try:
        ok = npc_scene.open_scene(conn, home_fort, {"cid": sa, "name": names[sa]},
                                  {"cid": sb, "name": names[sb]}, r_in, now,
                                  opening="A word.", reason="probe", tone="talk", locations=L)
        check("S9 substrate: an indoor talk opens", bool(ok and npc_scene.live()))
        check("S9 indoors: in the room he hears it, wherever his pose",
              npc_scene._player_sees(L, pid, conn))
        L[pid] = r_out
        check("S9 ...and from the next room he does not",
              not npc_scene._player_sees(L, pid, conn))
    finally:
        L[pid] = o_room
        L[sa] = L[sb] = town
        if npc_scene.live():
            npc_scene.close("probe: indoors done")

    # ---- S10 (on-foot P1.2b, S2.7): 3-soul street parley hands off on leave ---------
    check("S10 scene_scope_of resolves street town and castle fort",
          npc_scene.scene_scope_of(conn, town) == town
          and npc_scene.scene_scope_of(conn, r_in) == home_fort,
          f"town={npc_scene.scene_scope_of(conn, town)} fort={npc_scene.scene_scope_of(conn, r_in)}")
    L[pid] = L[sa] = L[sb] = town
    main.active_parley_members = {pid, sa, sb}
    main.session_history = [(names[sa], "Good day."), (names[sb], "Well met.")]
    try:
        lv = main.post_parley_leave()
        sc10 = npc_scene.live()
        check("S10 3-soul street parley hands off to npc_scene on leave",
              bool(lv.get("talks_on")) and sc10 is not None
              and sc10.get("fort") == town and sc10.get("room") == town,
              f"lv={lv} sc={None if not sc10 else (sc10.get('fort'), sc10.get('room'))}")
    finally:
        L[pid] = o_room
        if npc_scene.live():
            npc_scene.close("probe: S10 done")


if __name__ == "__main__":
    run()
