"""
STREET TALKERS MEET FIRST (bug inbox 20261120-215148) - two NPCs talked across
the whole bailey of their keep, and the lord, judged per speaker at 22 m, heard
only one side. Pinned here (npc_scene.meet_first / pin_meet / stands_on /
_player_sees, idle_engine._open_pending, world_api /life):

  M1 On an estate (else a town) node the seeker's talk does NOT open at once:
     she walks over first (_open_pending says "busy"; the walk is recorded).
  M2 ...nor while the walk would still be under way (the clock is real time).
  M3 /life draws the pair at their stands, MEET_GAP_M apart, the one sought on
     her own ground, and the street's spot map holds them there.
  M4 Once she can have got there, the talk opens, its spot the meeting's.
  M5 A cold street (no spot for one of them) never blocks the talk.
  M6 A partner gone indoors before they meet: the seeker is not pinned.
  H1 The lord 21 m from one talker and 23 m from the other hears BOTH or
     NEITHER - pinned (judged at the spot) and unpinned (any of the cast).
  T1-T4 (_pump_town scene queue, W4.6 / G#3): a 12 m street talk queues and
     survives _pump_town, then opens through the drain once _clock passes
     ready_at; a foreign-room (or no-room) wait is cancelled; a town building
     room wait survives _pump_town and opens once the slot is free; a keep
     soul's pending wait off the town roster is untouched by _pump_town.

No LLM. Runs on a COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe street_talk_meet_probe
"""
import math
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
import world_api  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import earshot  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import lieges  # noqa: E402
from db import npc_scene  # noqa: E402

PASSED, FAILED = [], []
conn = main.conn
L = main.character_locations


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


def run():
    main.ai_client = None
    main.active_parley_members.clear()
    pid = lieges.player_id(conn)
    node = next((f for (f,) in rows("MATCH (l:LocationNode) WHERE l.type = 'Fortification' "
                                    "RETURN l.id ORDER BY l.id")
                 if npc_scene._street_town(conn, {"room": f})), None)
    kind = "estate"
    if node is None:
        kind = "town"
        node = next((t for (t,) in rows("MATCH (l:LocationNode) WHERE l.type = 'Settlement' "
                                        "RETURN l.id ORDER BY l.id")
                     if npc_scene._street_town(conn, {"room": t})), None)
    print(f"     (the street: {kind} {node})")
    today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    souls = [c for c, dob in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.dob ORDER BY c.id")
        if dob and today.year - dob.year >= 18][:2]
    check("substrate: the lord, an outdoor street node, two grown written souls",
          bool(pid and node and len(souls) == 2), f"{pid} {node} {souls}")
    if not (pid and node and len(souls) == 2):
        return finish()
    a, b = souls
    names = dict(rows("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name", {"ids": souls}))
    if npc_scene.live():
        npc_scene.close("probe: a clean slate")
    L[a] = L[b] = L[pid] = node
    npc_scene._MEETS.clear()

    T = [1000.0]
    fake = {a: (0.0, 0.0), b: (40.0, 0.0)}      # across a bailey: 40 m
    lord = [(20.0, 30.0)]
    o_clock, o_ss, o_seed = npc_scene._clock, npc_scene.street_spots, move_engine.seed_street
    npc_scene._clock = lambda: T[0]
    npc_scene.street_spots = lambda _c, _t, cids, _p, _l: (lord[0], {c: fake.get(c) for c in cids})
    move_engine.seed_street = lambda *x, **k: 0
    rec = {"kind": "talk", "cid": a, "name": names.get(a), "t_cid": b, "t_name": names.get(b),
           "tone": "talk", "reason": "probe", "opening": "A word."}
    now_min = int(de.now_abs(conn))
    try:
        r1 = ie._open_pending(conn, node, dict(rec), L, [], now_min, pid, [])
        mt = npc_scene._MEETS.get(a) or {}
        check("M1 the talk does not open across the bailey: she walks over first",
              r1 == "busy" and npc_scene.live() is None and mt.get("b") == b, f"{r1} {mt}")
        walk_s = (40.0 - npc_scene.MEET_GAP_M) * npc_scene.MEET_ROUTE / npc_scene.MEET_WALK_M_S
        check("M1 ...the walk takes the walk's own time (no cap)",
              abs(mt.get("ready_at", 0) - (T[0] + walk_s)) < 1e-6, f"{mt.get('ready_at')} vs {T[0] + walk_s}")
        T[0] += walk_s - 1.0
        r2 = ie._open_pending(conn, node, dict(rec), L, [], now_min, pid, [])
        check("M2 a second short of her arrival: still not open", r2 == "busy" and npc_scene.live() is None, r2)

        life = world_api.world_settlement_life(node)
        drawn = {p["id"]: (p["x"], p["z"]) for p in (life or {}).get("people") or []}
        check("M3 /life draws both", a in drawn and b in drawn, f"{len(drawn)} drawn")
        if a in drawn and b in drawn:
            gap = math.hypot(drawn[a][0] - drawn[b][0], drawn[a][1] - drawn[b][1])
            check("M3 ...standing MEET_GAP_M apart", abs(gap - npc_scene.MEET_GAP_M) < 1e-6, f"{gap:.2f}")
            check("M3 ...the one sought on her own ground", math.hypot(drawn[b][0] - 40.0, drawn[b][1]) < 1e-6,
                  str(drawn[b]))
            sm = earshot._fresh(node, int(de.now_abs(conn))) or {}
            check("M3 ...and the street's spot map holds them there",
                  a in sm and abs(sm[a][0] - drawn[a][0]) < 1e-6 and abs(sm[a][1] - drawn[a][1]) < 1e-6,
                  str(sm.get(a)))

        T[0] += 2.0
        r3 = ie._open_pending(conn, node, dict(rec), L, [], now_min, pid, [])
        sc = npc_scene.live()
        check("M4 she has got there: the talk opens", r3 == "talk:scene" and bool(sc), str(r3))
        spot = npc_scene.talk_spot(sc) if sc else None
        check("M4 ...its spot is the meeting's (between the stands)",
              spot is not None and abs(spot[0] - (40.0 - npc_scene.MEET_GAP_M / 2)) < 1e-6
              and abs(spot[1]) < 1e-6 and a not in npc_scene._MEETS, str(spot))

        # H1: the lord 21 m from a and 23 m from b where the street places them (a per-speaker
        # judge heard a and not b). Pinned, one test at the talk's spot for every speaker.
        fake[a], fake[b] = (0.0, 0.0), (2.0, 0.0)
        lord[0] = (-21.0, 0.0)
        for sx, want in ((1.0, True), (1.5, False)):      # the spot 22.0 m / 22.5 m from him
            if sc:
                sc["spot"] = (sx, 0.0)
            ha, hb = npc_scene._player_sees(L, pid, conn, [a]), npc_scene._player_sees(L, pid, conn, [b])
            check(f"H1 pinned, the spot {21.0 + sx:.1f} m off: both sides {'heard' if want else 'unheard'}",
                  ha == hb == want, f"{ha} {hb}")
        # Unpinned (a talk opened on a cold street): any of the cast in earshot - both heard.
        if sc:
            sc["spot"] = None
        ha, hb = npc_scene._player_sees(L, pid, conn, [a]), npc_scene._player_sees(L, pid, conn, [b])
        check("H1 unpinned, 21 m from one and 23 m from the other: both heard", ha and hb, f"{ha} {hb}")
        lord[0] = None
        check("H1 an unplaced lord hears neither",
              not npc_scene._player_sees(L, pid, conn, [a]) and not npc_scene._player_sees(L, pid, conn, [b]))
        npc_scene.close("probe: the talk done")

        # M5 a cold street: no spot for her quarry - the talk is never blocked for want of a map.
        npc_scene._MEETS.clear()
        fake[b] = None
        check("M5 a cold street never blocks the talk",
              npc_scene.meet_first(conn, node, a, b, L, pid) is True and a not in npc_scene._MEETS)

        # M6 her partner goes indoors before they meet: nobody pins the seeker.
        fake[a], fake[b] = (0.0, 0.0), (40.0, 0.0)
        npc_scene.meet_first(conn, node, a, b, L, pid)
        people = [{"id": a, "x": 5.0, "z": 5.0}]
        moved = npc_scene.stands_on(conn, node, people)
        check("M6 a partner gone indoors: the seeker stays on her road",
              not moved and people[0]["x"] == 5.0, f"{moved} {people}")

        # M7 (review Neon 9 / Carbon 7): the meeting holds BOTH souls, the budget keeps them,
        # the street's stands overlay the schedule, and a quarry who is gone is not walked to.
        npc_scene._MEETS.clear()
        fake[a], fake[b] = (0.0, 0.0), (40.0, 0.0)
        npc_scene.meet_first(conn, node, a, b, L, pid)
        check("M7a a meeting holds seeker AND quarry busy", npc_scene.busy_cids(node) == {a, b},
              str(npc_scene.busy_cids(node)))
        check("M7b ...and the drawing budget keeps both", {a, b} <= npc_scene.street_talkers(node))
        pins = npc_scene._stand_pins(node, {a, b})
        gap = math.hypot(pins[a][0] - pins[b][0], pins[a][1] - pins[b][1]) if len(pins) == 2 else -1
        check("M7c the street's stands overlay: the pair MEET_GAP_M apart", abs(gap - npc_scene.MEET_GAP_M) < 1e-6,
              str(pins))
        L[b] = "elsewhere_room"
        check("M7d a quarry who has gone: no talk opens on the stale spot",
              npc_scene.meet_first(conn, node, a, b, L, pid) is False and a not in npc_scene._MEETS)
        L[b] = node

        # M8 (review Neon diff2 #10): the quarry moved > 2 m, or went into the lord's
        # parley, or became a seeker: the walk is dropped. A second meeting never
        # starts on a quarry a meeting already holds.
        npc_scene._MEETS.clear()
        fake[a], fake[b] = (0.0, 0.0), (40.0, 0.0)
        npc_scene.meet_first(conn, node, a, b, L, pid)
        fake[b] = (45.0, 0.0)
        check("M8a a quarry who walked off 5 m: the walk is dropped",
              npc_scene.meet_first(conn, node, a, b, L, pid) is False and a not in npc_scene._MEETS)
        fake[b] = (40.0, 0.0)
        npc_scene.meet_first(conn, node, a, b, L, pid)
        main.active_parley_members.add(b)
        check("M8b a quarry taken into the lord's parley: the walk is dropped",
              npc_scene.meet_first(conn, node, a, b, L, pid) is False and a not in npc_scene._MEETS)
        check("M8c ...and no meeting starts on her while she is there",
              npc_scene.meet_first(conn, node, a, b, L, pid) is False and a not in npc_scene._MEETS)
        main.active_parley_members.discard(b)
        npc_scene._MEETS["ghost"] = {"b": b, "room": node, "spot": (40.0, 0.0), "axis": 0.0,
                                     "seen": T[0], "ready_at": T[0] + 99.0, "b_at": (40.0, 0.0)}
        check("M8d a second meeting never starts on a quarry already held",
              npc_scene.meet_first(conn, node, a, b, L, pid) is False and a not in npc_scene._MEETS)
        npc_scene._MEETS.clear()
    finally:
        npc_scene._clock, npc_scene.street_spots, move_engine.seed_street = o_clock, o_ss, o_seed
        npc_scene._MEETS.clear()
        if npc_scene.live():
            npc_scene.close("probe: done")
    run_town_pump_queue(pid, today)
    run_lone_castle_meet(pid, today)
    finish()


def _find_town_and_room():
    street_towns = [
        t for (t,) in rows(
            "MATCH (l:LocationNode) WHERE l.type = 'Settlement' "
            "RETURN l.id ORDER BY l.id")
        if npc_scene._street_town(conn, {"room": t})
    ]
    for t in street_towns:
        r = rows(
            "MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE s.type = 'Structure' AND r.type = 'Room' "
            "RETURN r.id ORDER BY r.id LIMIT 1", {"t": t})
        if r:
            return t, r[0][0]
    if not street_towns:
        return None, None
    t = street_towns[0]
    from db.generate_on_demand import materialize_single_lot
    for idx in range(12):
        try:
            materialize_single_lot(conn, t, idx, populate=False)
        except Exception:
            continue
        r = rows(
            "MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE s.type = 'Structure' AND r.type = 'Room' "
            "RETURN r.id ORDER BY r.id LIMIT 1", {"t": t})
        if r:
            ie._TOWN_GEO.pop(t, None)
            return t, r[0][0]
    return t, None


def run_town_pump_queue(pid, today):
    """W4.6 (G#3): _pump_town keeps town waits (street meets and building
    rooms), cancels only foreign waits, and drains its own roster's queue."""
    from db import errand_engine as _ee
    from db import probe_harness as ph

    town, town_room = _find_town_and_room()
    ph.set_clock(conn, 11 * 60)
    now_min = int(de.now_abs(conn))
    day_key = de.date_of_abs(now_min).isoformat()
    away = ie._away_cids(conn, town) | _ee.active_actor_cids() if town else set()
    cands = [
        c for c, dob in rows(
            "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN c.id, c.dob ORDER BY c.id")
        if dob and today.year - dob.year >= 18 and c not in away
    ]
    awake = []
    if town:
        probe_locs = {c: town for c in cands[:80]}
        probe_locs[pid] = town
        full_r = de._load_settlement_roster(conn, town, probe_locs, pid, cap=80)
        awake = [
            m for m in full_r
            if m["cid"] not in away
            and (m.get("age") or 0) >= 18
            and not ie._is_asleep(m, 11, day_key)
            and npc_scene._fit_to_speak(conn, m["cid"])
        ][:4]
    check("T0 substrate: a street town, a town building room, four awake written souls",
          bool(town and town_room and len(awake) == 4),
          f"town={town} room={town_room} awake={len(awake)}")
    if not (town and town_room and len(awake) == 4):
        return

    mA, mB, mK, mD = awake
    a, b, k, d = mA["cid"], mB["cid"], mK["cid"], mD["cid"]
    town_roster = [mA, mB]
    tree = ie._town_geo(conn, town)["tree"]
    foreign_room = next(
        (r for (r,) in rows(
            "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE f.type = 'Fortification' AND s.type = 'Structure' "
            "AND r.type = 'Room' RETURN r.id ORDER BY r.id")
         if r not in tree and move_engine.grounds_of(r) is None),
        "probe_foreign_keep_room")

    T = [2000.0]
    fake = {a: (0.0, 0.0), b: (12.0, 0.0)}
    lord = [(6.0, 5.0)]
    o_clock, o_ss, o_seed = npc_scene._clock, npc_scene.street_spots, move_engine.seed_street
    o_voice, o_slot, o_pq = ie._realm_has_voice, ie._slot_busy, ie.priority_queue
    o_defer = ie.DEFER_BUSY_SCENES
    o_mem, o_reck = main.generate_single_character_memory, main.fire_reckoning

    npc_scene._clock = lambda: T[0]
    npc_scene.street_spots = lambda _c, _t, cids, _p, _l: (lord[0], {c: fake.get(c) for c in cids})
    move_engine.seed_street = lambda *x, **kw: 0
    ie.DEFER_BUSY_SCENES = True
    ie._realm_has_voice = lambda: True
    ie._slot_busy = lambda: True
    ie.priority_queue = lambda *x, **kw: []
    main.generate_single_character_memory = lambda *x, **kw: None
    main.fire_reckoning = lambda **kw: None

    import parley_session as _ps

    def _clear():
        if npc_scene.live():
            npc_scene.close("probe: reset")
        _ps.release_background()
        ie._notes.clear()
        del ie._town_pending[:]
        npc_scene._MEETS.clear()
        ie._paused["on"] = False
        main.active_parley_members.clear()

    try:
        # (a) 12 m street talk queues "busy", survives _pump_town, opens after ready_at.
        _clear()
        L[a] = L[b] = L[pid] = town
        L[k] = L[d] = foreign_room
        ctx_a = {"cid": a, "name": mA["name"], "room": town,
                 "co_present": [{"cid": b, "name": mB["name"]}],
                 "arc": None, "grudge": None, "flame": None, "player_grudge": False}
        dec_a = {"intent": "talk", "target": {"cid": b, "name": mB["name"]},
                 "doing": f"{mA['name']} falls into talk.",
                 "opening": "A word in the square.", "reasoning": "company",
                 "again_min": 240}
        res_a = ie._execute_town(conn, town, ctx_a, dec_a, L, pid, [])
        mt = npc_scene._MEETS.get(a) or {}
        pend_a0 = (ie._notes.get(a) or {}).get("pending_scene")
        check("T1a 12 m street talk queues busy on the town",
              res_a == "talk:queued" and npc_scene.live() is None
              and bool(pend_a0) and pend_a0.get("room") == town
              and mt.get("b") == b,
              f"res={res_a} pend={pend_a0} mt={mt}")
        ie.pump_town(conn, town, L, town_roster, pid, [], None)
        pend_a1 = (ie._notes.get(a) or {}).get("pending_scene")
        check("T1b next _pump_town does NOT cancel the street meet while walking",
              bool(pend_a1) and npc_scene.live() is None,
              f"pend={pend_a1} live={npc_scene.live()}")
        T[0] = (mt.get("ready_at") or T[0]) + 1.0
        ie.pump_town(conn, town, L, town_roster, pid, [], None)
        sc = npc_scene.live()
        check("T1c after _clock passes ready_at, _pump_town opens the scene through the drain",
              sc is not None and sc["a"]["cid"] == a and sc["b"]["cid"] == b
              and sc.get("fort") == town
              and not (ie._notes.get(a) or {}).get("pending_scene"),
              f"sc={sc and (sc['a']['cid'], sc['b']['cid'], sc.get('fort'))}")

        # (b) NEGATIVE: a wait whose room is another place (or missing) is cancelled.
        _clear()
        L[a] = L[b] = L[pid] = town
        ie._queue_scene(a, mA["name"], {
            "kind": "talk", "t_cid": b, "t_name": mB["name"],
            "opening": "Back at the keep.", "reason": "fell into talk",
            "tone": "talk", "room": foreign_room}, now_min)
        ie._queue_scene(b, mB["name"], {
            "kind": "talk", "t_cid": a, "t_name": mA["name"],
            "opening": "Nowhere.", "reason": "fell into talk",
            "tone": "talk", "room": None}, now_min)
        ie.pump_town(conn, town, L, town_roster, pid, [], None)
        check("T2 foreign-room and no-room waits on the town roster are cancelled by _pump_town",
              not (ie._notes.get(a) or {}).get("pending_scene")
              and not (ie._notes.get(b) or {}).get("pending_scene")
              and npc_scene.live() is None,
              f"a={(ie._notes.get(a) or {}).get('pending_scene')} "
              f"b={(ie._notes.get(b) or {}).get('pending_scene')}")

        # (b2) R-W4 #6: a wait queued inside a town building room survives and opens when free.
        _clear()
        L[a] = L[b] = L[pid] = town_room
        L[k] = L[d] = town
        held = npc_scene.open_scene(conn, town, mK, mD, town, now_min,
                                    opening="Hold.", reason="probe",
                                    tone="talk", locations=L)
        check("T3a setup: blocking town scene holds the slot",
              bool(held) and npc_scene.live() is not None)
        ctx_in = {"cid": a, "name": mA["name"], "room": town_room,
                  "co_present": [{"cid": b, "name": mB["name"]}],
                  "arc": None, "grudge": None, "flame": None, "player_grudge": False}
        dec_in = {"intent": "talk", "target": {"cid": b, "name": mB["name"]},
                  "doing": f"{mA['name']} falls into talk.",
                  "opening": "A cup and a word.", "reasoning": "company",
                  "again_min": 240}
        res_in = ie._execute_town(conn, town, ctx_in, dec_in, L, pid, [])
        ie.pump_town(conn, town, L, town_roster, pid, [], None)
        pend_in = (ie._notes.get(a) or {}).get("pending_scene")
        check("T3b town building-room wait survives _pump_town while slot is held",
              res_in == "talk:queued" and bool(pend_in)
              and pend_in.get("room") == town_room
              and pend_in.get("fort") == town,
              f"res={res_in} pend={pend_in}")
        # B7 (C8): town_engaged_ids holds the waiter and target, so
        # _load_settlement_roster keeps them when the lord steps onto the street.
        _eng_t3 = ie.town_engaged_ids(town)
        L[pid] = town
        _r_eng = de._load_settlement_roster(conn, town, L, pid, extra=_eng_t3)
        L[pid] = town_room
        check("T5a B7: town_engaged_ids and settlement roster keep waiter & target when lord leaves building",
              {a, b} <= _eng_t3 and {a, b} <= {m["cid"] for m in _r_eng},
              f"eng={_eng_t3} roster={[m['cid'] for m in _r_eng]}")
        npc_scene.close("probe: free slot for building wait")
        ie.pump_town(conn, town, L, town_roster, pid, [], None)
        sc_in = npc_scene.live()
        check("T3c ...and opens through the drain once the slot is free",
              sc_in is not None and sc_in["a"]["cid"] == a
              and sc_in["b"]["cid"] == b and sc_in.get("room") == town_room
              and not (ie._notes.get(a) or {}).get("pending_scene"),
              f"sc={sc_in and (sc_in['a']['cid'], sc_in['b']['cid'], sc_in.get('room'))}")

        # (c) NEGATIVE: a keep soul's pending wait (not on the town roster) is untouched.
        _clear()
        L[a] = L[b] = L[pid] = town
        L[k] = L[d] = foreign_room
        ie._queue_scene(k, mK["name"], {
            "kind": "talk", "t_cid": d, "t_name": mD["name"],
            "opening": "A keep word.", "reason": "fell into talk",
            "tone": "talk", "room": foreign_room}, now_min)
        ie.pump_town(conn, town, L, town_roster, pid, [], None)
        pend_k = (ie._notes.get(k) or {}).get("pending_scene")
        check("T4 a keep soul's pending wait (off the town roster) is untouched by _pump_town",
              bool(pend_k) and pend_k.get("room") == foreign_room
              and npc_scene.live() is None,
              f"pend_k={pend_k} live={npc_scene.live()}")

        # T5b B7 (C8): in a town drain, a target outside the town bubble is dropped,
        # never hunted across bubbles.
        _clear()
        L[a] = L[pid] = town
        L[b] = foreign_room
        ie._queue_scene(a, mA["name"], {
            "kind": "talk", "fort": town, "t_cid": b, "t_name": mB["name"],
            "opening": "Word.", "reason": "fell into talk",
            "tone": "talk", "room": town}, now_min)
        ie._drain_scene_queue(conn, town, L, [mA], pid, [], now_min, only={a})
        check("T5b B7: town drain drops waiter whose target left the town (no cross-bubble hunt)",
              not (ie._notes.get(a) or {}).get("pending_scene")
              and not (ie._notes.get(a) or {}).get("search"),
              f"note={ie._notes.get(a)}")

        # T5c B7 (C8): in a town drain, a target in another town building (t_m is None)
        # respects verb_law._asleep; when awake, _begin_search stamps search['town'] = town.
        from db import verb_law as _vl_t5
        _o_asleep = _vl_t5._asleep
        try:
            _clear()
            L[a] = L[pid] = town
            L[b] = town_room
            ie._queue_scene(a, mA["name"], {
                "kind": "talk", "fort": town, "t_cid": b, "t_name": mB["name"],
                "opening": "Word.", "reason": "fell into talk",
                "tone": "talk", "room": town}, now_min)
            _vl_t5._asleep = lambda _c, cid_, _now: cid_ == b
            ie._drain_scene_queue(conn, town, L, [mA], pid, [], now_min, only={a})
            check("T5c B7: town drain waits when off-roster target in town is asleep",
                  bool((ie._notes.get(a) or {}).get("pending_scene"))
                  and not (ie._notes.get(a) or {}).get("search"),
                  f"note={ie._notes.get(a)}")

            _vl_t5._asleep = lambda _c, cid_, _now: False
            ie._drain_scene_queue(conn, town, L, [mA], pid, [], now_min, only={a})
            _s_t5 = (ie._notes.get(a) or {}).get("search") or {}
            check("T5c B7: town drain search stamps search['town'] = town",
                  _s_t5.get("town") == town and a in ie.town_engaged_ids(town),
                  f"search={_s_t5}")
        finally:
            _vl_t5._asleep = _o_asleep
    finally:
        _clear()
        ie._town["active"] = False
        npc_scene._clock, npc_scene.street_spots, move_engine.seed_street = o_clock, o_ss, o_seed
        ie._realm_has_voice, ie._slot_busy, ie.priority_queue = o_voice, o_slot, o_pq
        ie.DEFER_BUSY_SCENES = o_defer
        main.generate_single_character_memory, main.fire_reckoning = o_mem, o_reck


def run_lone_castle_meet(pid, today):
    """P3.1 (S4.6 1+2): meet_first + stands_on + face on a non-estate lone castle's grounds."""
    lone_fort = next(
        (f for (f,) in rows("MATCH (l:LocationNode) WHERE l.type = 'Fortification' "
                            "RETURN l.id ORDER BY l.id")),
        None)
    souls = [c for c, dob in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.dob ORDER BY c.id")
        if dob and today.year - dob.year >= 18][:2]
    check("LC0 substrate: a fortification and two grown written souls",
          bool(pid and lone_fort and len(souls) == 2), f"{lone_fort} {souls}")
    if not (pid and lone_fort and len(souls) == 2):
        return
    a, b = souls
    names = dict(rows("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name", {"ids": souls}))
    o_link = move_engine.castle_link
    o_clock, o_ss, o_seed = npc_scene._clock, npc_scene.street_spots, move_engine.seed_street
    move_engine.castle_link = lambda n: None    # guarantee non-estate lone castle
    npc_scene._STREET_TOWN.pop(lone_fort, None)
    T = [3000.0]
    fake = {a: (0.0, 0.0), b: (36.0, 0.0)}
    npc_scene._clock = lambda: T[0]
    npc_scene.street_spots = lambda _c, _t, cids, _p, _l: ((10.0, 10.0), {c: fake.get(c) for c in cids})
    move_engine.seed_street = lambda *x, **k: 0
    try:
        if npc_scene.live():
            npc_scene.close("probe: lone castle slate")
        npc_scene._MEETS.clear()
        earshot.clear()
        L[a] = L[b] = L[pid] = lone_fort
        check("LC1 _street_town resolves non-estate lone castle grounds to itself",
              npc_scene._street_town(conn, {"room": lone_fort}) == lone_fort,
              str(npc_scene._street_town(conn, {"room": lone_fort})))
        ok_m = npc_scene.meet_first(conn, lone_fort, a, b, L, pid)
        check("LC2 meet_first starts walk on non-estate lone castle grounds",
              ok_m is False and a in npc_scene._MEETS and npc_scene._MEETS[a]["b"] == b,
              f"ok={ok_m} meets={npc_scene._MEETS}")
        life = world_api.world_settlement_life(lone_fort)
        by = {p["id"]: p for p in (life or {}).get("people") or []}
        check("LC3 /life runs stands_on un-gated on lone castle grounds and draws both",
              a in by and b in by, f"drawn={len(by)}")
        if a in by and b in by:
            pa, pb = by[a], by[b]
            gap = math.hypot(pa["x"] - pb["x"], pa["z"] - pb["z"])
            check("LC3 ...standing MEET_GAP_M apart", abs(gap - npc_scene.MEET_GAP_M) < 1e-6, f"{gap:.2f}")
            fa, fb = pa.get("face"), pb.get("face")
            check("LC4 meet pair face each other (p.face == partner's [x, z])",
                  isinstance(fa, list) and len(fa) == 2
                  and isinstance(fb, list) and len(fb) == 2
                  and math.hypot(fa[0] - pb["x"], fa[1] - pb["z"]) < 1e-5
                  and math.hypot(fb[0] - pa["x"], fb[1] - pa["z"]) < 1e-5,
                  f"fa={fa} pb=({pb['x']},{pb['z']}) fb={fb} pa=({pa['x']},{pa['z']})")
        # Live talk ring cast faces the talk's spot
        mt = npc_scene._MEETS.get(a) or {}
        T[0] = (mt.get("ready_at") or T[0]) + 1.0
        now_min = int(de.now_abs(conn))
        rec = {"kind": "talk", "cid": a, "name": names.get(a), "t_cid": b, "t_name": names.get(b),
               "tone": "talk", "reason": "probe", "opening": "Well met."}
        r_open = ie._open_pending(conn, lone_fort, dict(rec), L, [], now_min, pid, [])
        sc = npc_scene.live()
        spot = npc_scene.talk_spot(sc) if sc else None
        people_ring = [{"id": a, "x": 1.0, "z": 1.0}, {"id": b, "x": 2.0, "z": 2.0}]
        npc_scene.stands_on(conn, lone_fort, people_ring)
        check("LC5 live ring cast on lone castle grounds faces the talk's spot",
              r_open == "talk:scene" and spot is not None
              and all(isinstance(p.get("face"), list)
                      and math.hypot(p["face"][0] - spot[0], p["face"][1] - spot[1]) < 1e-5
                      for p in people_ring),
              f"open={r_open} spot={spot} ring={people_ring}")
    finally:
        move_engine.castle_link = o_link
        npc_scene._clock, npc_scene.street_spots, move_engine.seed_street = o_clock, o_ss, o_seed
        npc_scene._STREET_TOWN.pop(lone_fort, None)
        npc_scene._MEETS.clear()
        if npc_scene.live():
            npc_scene.close("probe: lone castle done")


if __name__ == "__main__":
    run()
