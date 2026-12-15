"""Offline probe: the idle engine comes to town (Living Towns WP-H).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_idle_probe

The owner (2026-11-09/10): "We are going to build the idle engine in towns now
... So people that came with me will be in the idle engine." The actor loop ran
only in a Fortification; in a town his sister, riding at his side, took no turn.

  R1  the settlement roster (drama_engine._load_settlement_roster) holds the
      companion who rode in, in `_load_roster`'s record shape; no placeholder
      (a thin soul standing in the street is left out); no soul of the keep
      who stayed home
  P1  a bare pulse in the town reaches the actor loop (idle_engine.pump_town,
      with the town as the bubble and that roster) and never the castle's
      _load_roster / pump; the league admits the companion; a turn is taken
      by a soul of the town's roster; the answer carries next_pulse_ms
  N1  the bars RUN in town (WP-N2; WP-K had them stand still): the town's
      league is switched on and kept while it stands in the town, the keep's
      household left running when he rode out is banked by the town's first
      pump, a soul who walks out of the town is banked and live again when
      back, and the castle's own league diff runs the keep's again at home
  K1-K8 (WP-K, the review of WP-H): a talk left live elsewhere ends where its
      own advance would end it (parted, or past SCENE_MAX_MIN) and a young one
      of the keep's is not cut short; a talk "at the lord" broods while the
      voice is held; a decision for a soul off the roster, or from before he
      left and came back, is dropped (round turn refunded); a tail the lord
      released mid-turn is not restored; a trip that ended elsewhere makes no
      company here; a town soul's duty is her own schedule's; the pulse's feet
      get the town roster and a walk-up they stage reaches `refresh`
  X1  stubbed decisions of each supported kind execute without an exception:
      brood, talk, follow_person (at the lord and at another), seek_person at
      a soul beside her (a scene that is the town's), a talk while that scene
      holds the one voice (broods), seek_person at the lord, write_letter (she
      writes where she stands); the company's tail on the lord survives each
  D1  (recast for B3, the venue resolver) a street soul whose need has NO
      materialised venue in the town (no house built - db/venue_resolver's
      town lookups emptied; no bed of hers here; nobody gathered anywhere)
      still broods by demotion with a [town] log line and a town-true reason
      (never "no castle room"): eat, rest, seek_drink, seek_company with
      nobody beside her, seek_person at a soul back at the keep, work for the
      lord's company; none runs a castle-room query, starts a walk or moves
      her. The positive walks are venue_resolver_probe's.
  S1  a ride summons written for her is answered through the summons lane in
      the town (stub accept), and travel_api.on_ride_answer is reached
  B1  with the lord inside a town building, a written soul in that building is
      on the roster and one in another building is not
  C1  in a Fortification the pulse calls drama_engine._load_roster and
      idle_engine.pump exactly as before (spy), never the town's builder or loop

Passes on any world: the cast is found by shape (a grown, sheeted, waking soul
anchored in a building of the lord's home fort, with a bed), the town is the
first Settlement of the home county, the second written soul is minted into the
street on the copy's live map. No model: main.ai_client is None, and the
decisions are stubbed through idle_engine's own understudy doors.
"""
import contextlib
import io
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
import travel_api  # noqa: E402
from db import conductor  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import familiarity  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import lieges  # noqa: E402
from db import needs  # noqa: E402
from db import npc_scene  # noqa: E402

PASSED, FAILED = [], []
conn = main.conn
L = main.character_locations


def _sitting_read():
    """The Day-1 court sitting's attendee list (council_session, seeded by the lord's day on any
    pulse since P3.5) reads the castle household once: a court's guest list, not the castle's actor
    loop, which is what these checks forbid."""
    import traceback as _tb_sr
    return any("council_session" in f.filename for f in _tb_sr.extract_stack())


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


def now_abs():
    return int(de.now_abs(conn))


def needs_live(cid):
    r = q_one("MATCH (c:Character {id: $c}) RETURN coalesce(c.needs_live, false)",
              {"c": cid})
    return bool(r and r[0])


def journey(pid, frm, to, companions, trip):
    return {"v": 2, "trip_id": trip, "char_id": pid, "char_name": "The Lord",
            "from": frm, "to": to, "is_player": True, "state": "riding",
            "leg_index": 0,
            "itinerary": [{"day": 1, "m0": 0, "m1": 60, "f0": 0.0, "f1": 1.0,
                           "stop": {"type": "arrive"}}],
            "minutes_total": 60, "minutes_done": 60,
            "party": {"leader": pid, "companions": list(companions),
                      "knights": [], "guards": []}}


def arrive(j):
    journey_runtime.arrive_party(conn, j, L.__setitem__, [])
    tick_engine._player_arrival(j, events=[])


class Tee(io.StringIO):
    """Capture what was printed, and still print it."""
    def write(self, s):
        sys.__stdout__.write(s)
        return super().write(s)


@contextlib.contextmanager
def captured():
    buf = Tee()
    with contextlib.redirect_stdout(buf):
        yield buf


class SpyConn:
    """The connection, with every query text it is asked recorded."""
    def __init__(self, c):
        self._c = c
        self.queries = []

    def execute(self, q, p=None):
        self.queries.append(q)
        return self._c.execute(q, p) if p is not None else self._c.execute(q)

    def __getattr__(self, n):
        return getattr(self._c, n)


def decision(intent, target=None, **kw):
    d = {"intent": intent, "target": target, "resolve": None,
         "doing": kw.pop("doing", f"probe {intent}"), "reasoning": "probe",
         "opening": kw.pop("opening", None), "note_to_self": None,
         "challenge": None, "difficulty": "average"}
    d.update(kw)
    return d


def lord_tail_ok(cid):
    f = (ie._notes.get(cid) or {}).get("follow") or {}
    return bool(f.get("is_player")) and \
        int(f.get("max_min") or 0) == journey_runtime.COMPANY_AWAY_FOLLOW_MIN


def run():
    main.ai_client = None          # no model, ever
    pid = lieges.player_id(conn)
    check("substrate: a living player", bool(pid))
    home_fort = move_engine._home_fort(pid)
    check("substrate: the lord's home fort", bool(home_fort), str(home_fort))
    if not (pid and home_fort):
        return finish()
    tick_engine._save_journeys([])
    conn.execute("MATCH (g:GameState) SET g.current_time = 720")   # noon: awake
    today = q_one("MATCH (g:GameState) RETURN g.current_date")[0]
    day_key = today.isoformat()

    # ---- the cast, by shape ------------------------------------------------
    keep_roster = de._load_roster(conn, home_fort)
    by_cid = {m["cid"]: m for m in keep_roster}
    anchored = [r[0] for r in q_rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character)-[:SLEEPS_AT]->(:LocationNode) "
        "WHERE s.type = 'Structure' AND NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "RETURN DISTINCT c.id ORDER BY c.id", {"f": home_fort})]
    grown = [c for c in anchored if c in by_cid
             and (by_cid[c].get("dob") and (today.year - by_cid[c]["dob"].year) >= 18)
             and not ie._is_asleep(by_cid[c], 12, day_key)]
    check("substrate: two grown, waking household souls", len(grown) >= 2, str(len(grown)))
    if len(grown) < 2:
        return finish()
    comp, keep_soul = grown[0], grown[1]
    comp_name = by_cid[comp]["name"]
    county = q_one("MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                   "RETURN c.id ORDER BY c.id LIMIT 1", {"f": home_fort})
    town = q_one("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                 "WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1",
                 {"c": county[0]}) if county else None
    town = town or q_one("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                         "RETURN s.id ORDER BY s.id LIMIT 1")
    town = town[0] if town else None
    check("substrate: a Settlement to ride to", bool(town))
    if not town:
        return finish()
    _lbed = q_one("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
                  "RETURN r.id ORDER BY r.id LIMIT 1", {"id": pid})
    keep = (move_engine.structure_of(_lbed[0]) if _lbed else None) or home_fort
    move_engine.place_player(keep)
    keep_live = move_engine.entrance_room_of(
        move_engine.structure_of(q_one(
            "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1", {"c": keep_soul})[0]) or keep) or keep
    L[keep_soul] = keep_live
    # Met: a league turn is owed only to people he has spoken with.
    familiarity.note_conversation(conn, [pid, comp], 5, now_min=now_abs())
    familiarity.note_conversation(conn, [pid, keep_soul], 5, now_min=now_abs())
    # The second written soul, minted into the street on the live map: any
    # grown, written soul who is no part of the lord's household.
    other = None
    for cid, dob in q_rows(
            "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN c.id, c.dob ORDER BY c.id"):
        if cid in by_cid or cid in (comp, keep_soul) or not dob \
                or (today.year - dob.year) < 18:
            continue
        other = cid
        break
    thin = q_one("MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = true "
                 "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                 "RETURN c.id ORDER BY c.id LIMIT 1")
    thin = thin[0] if thin else None
    check("substrate: a written stranger to the house", bool(other))
    print(f"[probe] companion {comp_name} ({comp}); stays home {keep_soul}; "
          f"other {other}; thin {thin}; town {town}")

    # ---- into the town ------------------------------------------------------
    ie._notes.pop(comp, None)
    arrive(journey(pid, home_fort, town, [comp], "wph_out"))
    check("substrate: lord and companion on the town's grounds",
          move_engine.on_grounds(L.get(pid), town)
          and move_engine.on_grounds(L.get(comp), town),
          f"{L.get(pid)} {L.get(comp)}")
    check("substrate: she keeps to his heels (the company's tail)", lord_tail_ok(comp),
          str((ie._notes.get(comp) or {}).get("follow")))
    L[keep_soul] = keep_live
    if other:
        L[other] = L.get(pid)
    if thin:
        L[thin] = L.get(pid)
    main.active_parley_members.clear()
    if npc_scene.live():
        npc_scene.close("probe: a clean slate")
    ie._town_pending.clear()
    ie._pending_decisions.clear()
    ie._llm_inflight["cid"] = None
    ie._note(comp).pop("next_after", None)

    # ---- R1: the roster ------------------------------------------------------
    roster = de._load_settlement_roster(conn, town, L, pid)
    rids = {m["cid"] for m in roster}
    check("R1 the settlement roster holds the companion", comp in rids, str(sorted(rids)))
    check("R1 ...and the written soul standing in the street", other in rids, str(sorted(rids)))
    check("R1 ...no placeholder, and not the thin soul in the street",
          all(not m["is_placeholder"] for m in roster) and thin not in rids, str(thin))
    check("R1 ...nor the soul of the keep who stayed home", keep_soul not in rids)
    check("R1 ...in _load_roster's record shape",
          bool(keep_roster) and all(set(m) == set(keep_roster[0]) for m in roster),
          f"{sorted(set(roster[0]) if roster else [])} vs {sorted(set(keep_roster[0]))}")
    check("R1 ...at most SETTLEMENT_ROSTER_CAP, sorted by cid",
          len(roster) <= de.SETTLEMENT_ROSTER_CAP
          and [m["cid"] for m in roster] == sorted(rids))

    # ---- N1 setup: the keep's league left running as he rode out, his -----
    # companion in it (WP-K: the town banks both and switches nobody on)
    needs.activate(conn, keep_soul, now_abs())
    needs.activate(conn, comp, now_abs())
    ie._league_prev = {keep_soul, comp}
    keep_live_before = needs_live(keep_soul)
    comp_live_before = needs_live(comp)

    # ---- P1: a bare pulse in the town reaches the actor loop --------------
    calls = {"pump_town": [], "builder": [], "pump": [], "roster": [], "understudy": []}
    o_pt, o_b, o_p, o_r, o_u = (ie.pump_town, de._load_settlement_roster, ie.pump,
                                de._load_roster, ie._decide_understudy)
    ie.pump_town = lambda *a, **k: calls["pump_town"].append(a) or o_pt(*a, **k)
    de._load_settlement_roster = lambda *a, **k: calls["builder"].append(a) or o_b(*a, **k)
    ie.pump = lambda *a, **k: calls["pump"].append(a) or o_p(*a, **k)
    de._load_roster = lambda *a, **k: (None if _sitting_read() else calls["roster"].append(a)) or o_r(*a, **k)

    def _stub_brood(ctx):
        calls["understudy"].append((ctx.get("cid"), ctx.get("town_bubble"),
                                    ctx.get("duty"), ctx.get("town_company")))
        return decision("brood", doing="")

    ie._decide_understudy = _stub_brood
    try:
        conductor.reset()
        main._last_pulse["t"] = 0.0
        with captured() as out:
            pr = main.idle_pulse(main.IdlePulseRequest())
        log = out.getvalue()
    finally:
        (ie.pump_town, de._load_settlement_roster, ie.pump, de._load_roster,
         ie._decide_understudy) = o_pt, o_b, o_p, o_r, o_u
    check("P1 the pulse ran the town's actor loop with the town as the bubble",
          len(calls["pump_town"]) == 1 and calls["pump_town"][0][1] == town,
          str([c[1] for c in calls["pump_town"]]))
    check("P1 ...on the town's roster, the companion on it",
          bool(calls["pump_town"]) and comp in {m["cid"] for m in calls["pump_town"][0][3]})
    check("P1 ...and never the castle's _load_roster or pump",
          not calls["pump"] and not calls["roster"],
          f"pump={len(calls['pump'])} roster={len(calls['roster'])}")
    check("P1 ...with no exception on the way",
          "town actor loop skipped" not in log and "execute failed" not in log
          and "[pulse] skipped" not in log, log[-400:])
    league = ie.priority_queue(conn, town, roster, pid, L, now_abs())
    check("P1 the league admits the companion",
          comp in {m["cid"] for _s, m, _w in league},
          str([m["cid"] for _s, m, _w in league]))
    check("P1 a turn was taken by a soul of the town's roster, decided as the town's",
          bool(calls["understudy"]) and calls["understudy"][0][0] in rids
          and calls["understudy"][0][1] == town, str(calls["understudy"]))
    comp_turn = [u for u in calls["understudy"] if u[0] == comp]
    if comp_turn:
        check("P1 ...the companion's snapshot carries no castle duty",
              comp_turn[0][2] is None and comp_turn[0][3] is True, str(comp_turn))
    check("P1 the answer advertises when to come back (next_pulse_ms)",
          isinstance(pr.get("next_pulse_ms"), int) and "needs" in pr, str(pr)[:300])
    check("P1 she still keeps to his heels after the pulse", lord_tail_ok(comp))
    # (night run 11-12) the town's loop now has EYES: the pulse swept sightings,
    # keyed by the town - the full pin is town_sightings_probe
    check("P1 the pulse's town loop swept sightings: she has seen the lord, and the "
          "sweep is kept for this town", ie._recall_sighting(comp, pid) is not None
          and town in ie._town_prev, str(ie._recall_sighting(comp, pid)))

    # ---- N1: the bars -----------------------------------------------------
    # (WP-N2: the town league RUNS the bars - fed by the clock's
    # needs.town_pass - and a soul stays live while she and the lord stand in
    # this town. The keep's household he rode out of is not in the town, so
    # the town's pump banks it.)
    check("N1 the companion's bars run in the town league: switched on, kept",
          comp_live_before and needs_live(comp),
          f"before={comp_live_before} after={needs_live(comp)}")
    check("N1 the keep soul left in the league is banked by its leave",
          keep_live_before and not needs_live(keep_soul),
          f"before={keep_live_before} after={needs_live(keep_soul)}")
    check("N1 ...and the castle's league set is cleared (its diff is the castle's)",
          ie._league_prev == set(), str(ie._league_prev))

    # ---- K8: the pulse keeps a walk-up the feet stage (WP-K finding 8) -------
    seq = []
    o_lanes, o_leads, o_pt, o_u = (ie.advance_movement_lanes, ie._advance_leads,
                                   ie.pump_town, ie._decide_understudy)

    def _spy_lanes(*a, **k):
        seq.append(("lanes", {m["cid"] for m in (a[3] or [])}))
        return o_lanes(*a, **k)

    def _staging_leads(*a, **k):
        r = o_leads(*a, **k)
        ie._arrival_flag["staged"] = True     # a walk-up staged by the feet
        return r

    ie.advance_movement_lanes = _spy_lanes
    ie._advance_leads = _staging_leads
    ie.pump_town = lambda *a, **k: seq.append(("pump_town", None)) or o_pt(*a, **k)
    ie._decide_understudy = lambda ctx: decision("brood", doing="")
    try:
        conductor.reset()
        ie.pop_moved_flag()
        main._last_pulse["t"] = 0.0
        pr8 = main.idle_pulse(main.IdlePulseRequest())
    finally:
        (ie.advance_movement_lanes, ie._advance_leads, ie.pump_town,
         ie._decide_understudy) = o_lanes, o_leads, o_pt, o_u
    check("K8 the feet run before the town's loop, on the town's roster",
          [s[0] for s in seq] == ["lanes", "pump_town"] and comp in seq[0][1],
          str(seq))
    check("K8 a walk-up staged by the feet reaches the pulse's refresh",
          pr8.get("refresh") is True, str(pr8)[:300])

    # ---- X1: each supported kind, through the town's own executor ----------
    company = frozenset({comp})

    def turn(dec, who=comp, spy=None):
        ie._town.update(sid=town, roster=roster, company=company, active=True)
        ie._note(who).pop("next_after", None)
        try:
            with ie._PUMP_LOCK, captured() as buf:
                member = next(m for m in roster if m["cid"] == who)
                ctx = ie._town_ctx(
                    ie._snapshot_context(conn, town, member, roster, L, pid, now_abs()),
                    town, company, rids, L, pid)
                applied = ie._execute_town(spy or conn, town, ctx, dec, L, pid, [])
            return applied, buf.getvalue(), None
        except Exception as exc:          # the check below names it
            import traceback
            traceback.print_exc()
            return None, "", exc
        finally:
            ie._town["active"] = False

    here = L.get(comp)
    lord_t = {"is_player": True, "cid": pid, "name": "the lord"}
    other_t = {"cid": other, "name": "someone"}

    a, _log, exc = turn(decision("brood", doing=""))
    check("X1 brood executes", exc is None and a == "brood", f"{a} {exc}")
    a, _log, exc = turn(decision("talk", other_t, opening="A word."))
    check("X1 talk executes without an exception", exc is None
          and a in ("talk:scene", "talk:meet", "talk:colour", "brood"), f"{a} {exc}")
    if npc_scene.live():
        npc_scene.close("probe: talk done")
    check("X1 ...she stands where she stood, at his heels",
          L.get(comp) == here and lord_tail_ok(comp))
    a, _log, exc = turn(decision("follow_person", lord_t))
    check("X1 follow_person at the lord executes, and the company's tail is kept "
          "(not a two-hour tail)", exc is None and lord_tail_ok(comp),
          f"{a} {exc} {(ie._notes.get(comp) or {}).get('follow')}")
    a, _log, exc = turn(decision("follow_person", other_t))
    f_now = (ie._notes.get(comp) or {}).get("follow") or {}
    check("X1 follow_person at another soul beside her: her own tail on them",
          exc is None and a == "follow:begin" and f_now.get("t_cid") == other,
          f"{a} {exc} {f_now}")
    ie._end_follow(conn, comp, now_abs(), note="probe: back to the lord")
    ie._begin_follow(conn, None, comp, comp_name, lord_t, L, None, pid, None,
                     now_abs(), reason="probe: his company",
                     max_min=journey_runtime.COMPANY_AWAY_FOLLOW_MIN)
    # X1 checks that each kind EXECUTES; the street walk before a talk
    # (bugs-1121 P9) is street_talk_meet_probe's and town_sightings H1's, so
    # here the meeting is taken as already made.
    _mf = npc_scene.meet_first
    npc_scene.meet_first = lambda *a_, **k_: True
    try:
        a, _log, exc = turn(decision("seek_person", other_t, opening="A word, if you will."))
    finally:
        npc_scene.meet_first = _mf
    sc = npc_scene.live()
    check("X1 seek_person at a soul beside her opens the town's own scene",
          exc is None and a == "seek:found" and bool(sc) and sc.get("fort") == town,
          f"{a} {exc} {sc and sc.get('fort')}")
    check("X1 ...and her tail on the lord is restored after the find",
          lord_tail_ok(comp), str((ie._notes.get(comp) or {}).get("follow")))
    if sc:
        a, log, exc = turn(decision("talk", other_t, opening="And another."))
        # (she is IN that scene, so _execute keeps her turn - "deferred" - after
        # the gate has already turned the talk to a brood)
        check("X1 a talk while that scene holds the one voice broods, logged",
              exc is None and a in ("brood", "deferred") and "one voice" in log,
              f"{a} {exc}")
        npc_scene.close("probe: the scene ends")
    a, _log, exc = turn(decision("seek_person", lord_t, opening="My lord, a word."))
    check("X1 seek_person at the lord beside her executes", exc is None
          and isinstance(a, str), f"{a} {exc}")
    check("X1 ...and she keeps to his heels", lord_tail_ok(comp))
    ie.consume_pending_approach(conn, comp)
    ie._arrival_flag["staged"] = False
    a, _log, exc = turn(decision("write_letter", {"cid": keep_soul, "name": "kin at home"},
                                 letter_body="Dear one,\nAll is well in the town.\nYours"))
    check("X1 write_letter to a soul back home: written where she stands",
          exc is None and str(a).startswith("write_letter") and L.get(comp) == here
          and not (ie._notes.get(comp) or {}).get("goto"), f"{a} {exc} {L.get(comp)}")

    # ---- K1: a talk left live elsewhere (WP-K finding 1) ---------------------
    def open_talk(fort):
        if npc_scene.live():
            npc_scene.close("probe: a clean slate")
        L[other] = L.get(comp)
        ok = npc_scene.open_scene(conn, fort, {"cid": comp, "name": comp_name},
                                  {"cid": other, "name": "someone"}, L.get(comp),
                                  now_abs(), opening="A word.", reason="probe",
                                  tone="talk", locations=L)
        return npc_scene.live() if ok else None

    def town_pump(r=None):
        conductor.reset()
        ie._llm_inflight["cid"] = None
        with captured() as buf:
            ie.pump_town(conn, town, L, roster if r is None else r, pid, [], None)
        return buf.getvalue()

    if other:
        sc = open_talk(home_fort)          # the keep's talk, as he left it
        check("K1 substrate: a talk opened with the keep as its place",
              bool(sc) and sc.get("fort") == home_fort)
        if sc:
            L[other] = keep_live           # ...its cast at home and in town
            log = town_pump()
            check("K1 a talk held elsewhere whose cast has parted is closed "
                  "('they parted')", npc_scene.live() is not sc and "they parted" in log,
                  log[-300:])
            L[other] = here
        sc = open_talk(home_fort)
        if sc:
            sc["opened_min"] = now_abs() - npc_scene.SCENE_MAX_MIN - 1
            log = town_pump()
            check("K1 ...and one older than SCENE_MAX_MIN ('the hour grew late')",
                  npc_scene.live() is not sc and "the hour grew late" in log,
                  log[-300:])
        sc = open_talk(home_fort)
        if sc:
            town_pump()
            check("K1 ...but a young talk of the keep's, its cast together, is "
                  "not cut short from afar", npc_scene.live() is sc)
        sc = open_talk(town)               # the town's own talk holds the voice
        if sc:
            a, log, exc = turn(decision("talk", lord_t, opening="My lord."))
            check("K1 a talk 'at the lord' while a talk holds the one voice broods "
                  "(it would be a scene with whoever stands beside her)",
                  exc is None and a in ("brood", "deferred") and "one voice" in log
                  and not (ie._notes.get(comp) or {}).get("pending_scene"),
                  f"{a} {exc}")
        if npc_scene.live():
            npc_scene.close("probe: K1 done")
        L[other] = here

    # ---- K4: a tail the lord ends during her turn stays ended (finding 4) ----
    o_ex = ie._execute

    def _released_meanwhile(*a, **k):
        main.follow_release(comp)          # the lord's release, mid-turn
        return o_ex(*a, **k)

    ie._execute = _released_meanwhile
    try:
        a, log, exc = turn(decision("brood", doing=""))
    finally:
        ie._execute = o_ex
    check("K4 a tail the lord released during her turn is not restored",
          exc is None and not (ie._notes.get(comp) or {}).get("follow")
          and "not restored" in log,
          f"{a} {exc} {(ie._notes.get(comp) or {}).get('follow')}")
    ie._begin_follow(conn, None, comp, comp_name, lord_t, L, None, pid, None,
                     now_abs(), reason="probe: his company",
                     max_min=journey_runtime.COMPANY_AWAY_FOLLOW_MIN)

    # ---- K6: a town soul's hour is her own (finding 6) -----------------------
    if other:
        from db import schedule_model
        o_member = next((m for m in roster if m["cid"] == other), None)
        if o_member:
            o_ctx = ie._town_ctx(
                ie._snapshot_context(conn, town, o_member, roster, L, pid, now_abs()),
                town, company, rids, L, pid, conn=conn)
            own = (schedule_model.resolve_schedule(conn, other) or {}).get("activity") \
                or None
            check("K6 a town soul's duty line is her own schedule's, never the "
                  "castle rota's", o_ctx.get("duty") == own,
                  f"duty={o_ctx.get('duty')!r} own={own!r}")
            _nm = o_ctx.get("next_meal") or {}
            check("K6 ...and no castle shift or post; her next meal is the town's "
                  "own hour (WP-N2), never the keep's rota",
                  _nm.get("hour") in needs.TOWN_MEAL_HOURS
                  and _nm.get("room_name") is None
                  and o_ctx.get("shift_end_hour") is None
                  and not o_ctx.get("duty_binds"),
                  f"{o_ctx.get('next_meal')} {o_ctx.get('shift_end_hour')}")

    # ---- D1: with no venue materialised, the body-intents are demoted -------
    # (B3) The town's houses are emptied for the venue resolver (nothing
    # built: no tavern, no market) - the case of a town nobody has raised a
    # lot in. Her bed is the keep's and she holds no booking here.
    from db import lodging as _lod_d1
    from db import venue_resolver as vr
    goto_calls, company_calls = [], []
    o_goto, o_company = ie._begin_goto, ie._company_room
    o_vh, o_mh = vr._venue_houses, vr._market_houses
    ie._begin_goto = lambda *a, **k: goto_calls.append(a) or o_goto(*a, **k)
    ie._company_room = lambda *a, **k: company_calls.append(a) or o_company(*a, **k)
    vr._venue_houses = lambda *a, **k: []
    vr._market_houses = lambda *a, **k: []
    # the castle-room queries of _execute's eat / seek_drink / rest branches
    castle_words = ("'kitchen'", "'tavern'", "'great hall'",
                    "-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id, r.name")
    check("D1 substrate: she holds no booking in the town",
          _lod_d1.booked_room_of(conn, comp) is None)
    try:
        for intent, tgt in (("eat", None), ("rest", None), ("seek_drink", None),
                            ("seek_person", {"cid": keep_soul, "name": "kin"}),
                            ("work", None), ("seek_company", None)):
            if intent == "seek_company":
                # nobody beside her but the lord, and nobody gathered in the
                # street either: clear both of everyone else
                for _c, _r in list(L.items()):
                    if _r in (here, town) and _c not in (pid, comp):
                        L.pop(_c, None)        # (the copy's live map only)
            spy = SpyConn(conn)
            a, log, exc = turn(decision(intent, tgt), spy=spy)
            bad_q = [q for q in spy.queries if any(w in q for w in castle_words)]
            check(f"D1 {intent} in the street broods by demotion, logged",
                  exc is None and a == "brood"
                  and f"brood by demotion - {intent}" in log, f"{a} {exc}")
            check(f"D1 ...{intent}'s reason is the town's own (never 'no castle room')",
                  "castle room" not in log and "no hall to go to" not in log, log[-300:])
            check(f"D1 ...{intent} ran no castle-room query and started no walk",
                  not bad_q and not goto_calls and not company_calls
                  and L.get(comp) == here
                  and not (ie._notes.get(comp) or {}).get("goto"),
                  f"{bad_q[:2]} goto={len(goto_calls)} hall={len(company_calls)} "
                  f"at={L.get(comp)}")
    finally:
        ie._begin_goto, ie._company_room = o_goto, o_company
        vr._venue_houses, vr._market_houses = o_vh, o_mh
    check("D1 her tail on the lord survives the demotions", lord_tail_ok(comp))

    # ---- S1: a ride summons answered in town -------------------------------
    answers = []
    o_ans, o_sum = travel_api.on_ride_answer, ie._decide_summons_understudy
    travel_api.on_ride_answer = lambda cid, acc, line, ev, nm: answers.append((cid, acc))

    def _accept(sctx):
        d = o_sum(sctx)
        d["accept"] = True
        return d

    ie._decide_summons_understudy = _accept
    ie._note(comp)["summons"] = {
        "kind": "ride", "errand_id": None, "principal_cid": pid,
        "principal_name": "the lord", "page_name": None,
        "line": "Ride with me home.",
        "ride": {"to_name": "home", "days": 1, "secret": False,
                 "trip_id": "wph_home"},
        "asked_min": now_abs()}
    try:
        conductor.reset()
        ie._llm_inflight["cid"] = None
        with captured() as out:
            res = ie.pump_town(conn, town, L, roster, pid, [], None)
    finally:
        travel_api.on_ride_answer, ie._decide_summons_understudy = o_ans, o_sum
    check("S1 the summons lane answered in the town",
          res == "summons" and not (ie._notes.get(comp) or {}).get("summons"),
          f"{res} {out.getvalue()[-300:]}")
    check("S1 ...and travel_api.on_ride_answer was reached with her yes",
          answers == [(comp, True)], str(answers))

    # ---- N1b: out of the town her bars stop; back in the league they run ---
    comp_place = L.get(comp)
    L[comp] = keep_live                      # she walked out of the town
    conductor.reset()
    ie.pump_town(conn, town, L, [m for m in roster if m["cid"] != comp], pid, [], None)
    check("N1 left the town, her bars are banked", not needs_live(comp))
    L[comp] = comp_place                     # ...and is back with him
    conductor.reset()
    ie.pump_town(conn, town, L, roster, pid, [], None)
    check("N1 ...live again when she is back in the town's league",
          needs_live(comp))
    # A soul who stays in the town but is off THIS pulse's roster (the lord
    # stepped into a house; she is asleep) keeps her bars: the league is only
    # who is of import now, and a doorway must not bank the street.
    conductor.reset()
    ie.pump_town(conn, town, L, [m for m in roster if m["cid"] != comp], pid, [], None)
    check("N1 ...and off the roster but still in the town she stays live",
          needs_live(comp))

    # ---- B1: the lord inside a town building --------------------------------
    rooms = []
    for (sid,) in q_rows("MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode) "
                         "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id", {"t": town}):
        r = move_engine.entrance_room_of(sid)
        if r:
            rooms.append((sid, r))
        if len(rooms) >= 2:
            break
    if len(rooms) < 2:
        from db.generate_on_demand import materialize_single_lot
        for idx in range(12):
            try:
                materialize_single_lot(conn, town, idx)
            except Exception as exc:
                print(f"[probe] lot {idx} skipped: {exc}")
                continue
            rooms = []
            for (sid,) in q_rows("MATCH (t:LocationNode {id: $t})-[:CONTAINS]->"
                                 "(s:LocationNode) WHERE s.type = 'Structure' "
                                 "RETURN s.id ORDER BY s.id", {"t": town}):
                r = move_engine.entrance_room_of(sid)
                if r:
                    rooms.append((sid, r))
            if len(rooms) >= 2:
                break
    check("B1 substrate: two town buildings with rooms", len(rooms) >= 2, str(rooms))
    if len(rooms) >= 2 and other:
        (s1, r1), (s2, r2) = rooms[0], rooms[1]
        lord_was = L.get(pid)
        L[pid] = r1
        L[other] = r1
        L[keep_soul] = r2          # a written soul in ANOTHER building
        b_roster = de._load_settlement_roster(conn, town, L, pid)
        b_ids = {m["cid"] for m in b_roster}
        check("B1 a written soul in the lord's building is on the roster", other in b_ids)
        check("B1 one standing in another building is not", keep_soul not in b_ids)
        check("B1 the company in the town is on it wherever she stands in it", comp in b_ids)

        # ---- K5: company only of a trip that ENDED HERE (finding 5) ----------
        lt_raw = q_one("MATCH (g:GameState) RETURN g.last_trip")[0]
        import json as _json

        def _set_trip(companions):
            conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": _json.dumps({
                "trip_id": "wpk_elsewhere", "from": town, "to": home_fort,
                "companions": list(companions), "knights": [], "guards": []})})

        try:
            _set_trip([keep_soul])     # rode with him last week; home stands r2
            k_ids = {m["cid"] for m in de._load_settlement_roster(conn, town, L, pid)}
            check("K5 a soul of a trip that ended elsewhere is no company here "
                  "(not on the roster from another building)", keep_soul not in k_ids,
                  str(sorted(k_ids)))
            _set_trip([other])         # ...and beside him in his building
            conductor.reset()
            ie._llm_inflight["cid"] = None
            ie.pump_town(conn, town, L, b_roster, pid, [], None)
            check("K5 ...nor company to the town's loop when she stands beside him",
                  other not in ie._town.get("company", ()),
                  str(ie._town.get("company")))
        finally:
            conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": lt_raw or ""})
        L[pid] = lord_was
        L[keep_soul] = keep_live

    # ---- K3: a town decision outlives nothing (finding 3) --------------------
    executed = []
    o_ext = ie._execute_town

    def _spy_ext(c, s, ctx, *a, **k):
        executed.append(ctx.get("probe_mark") or ctx.get("cid"))
        return o_ext(c, s, ctx, *a, **k)

    def pending_ctx(cid, mark):
        return {"cid": cid, "name": mark, "town_bubble": town, "now_min": now_abs(),
                "town_trip": ie._town_trip_key(conn), "probe_mark": mark}

    ie._execute_town = _spy_ext
    try:
        if other:
            conductor.reset()
            conductor.round_poll(now_abs())
            conductor.round_note_turn(other)
            ie._town_pending.clear()
            ie._town_pending.append((pending_ctx(other, "k3_gone"), decision("brood", doing="")))
            ie._llm_inflight["cid"] = None
            ie.pump_town(conn, town, L, [m for m in roster if m["cid"] != other],
                         pid, [], None)
            check("K3 a decision for a soul no longer on the roster is dropped",
                  "k3_gone" not in executed and not ie._town_pending, str(executed))
            check("K3 ...and her round turn is given back",
                  not conductor.round_has_acted(other))
        # he rides home and back again within the hour: a new arrival
        ie._town_pending.clear()
        ie._town_pending.append((pending_ctx(comp, "k3_left"), decision("brood", doing="")))
        arrive(journey(pid, town, keep, [comp], "wpk_away"))
        arrive(journey(pid, keep, town, [comp], "wpk_back"))
        k_roster = de._load_settlement_roster(conn, town, L, pid)
        conductor.reset()
        ie._llm_inflight["cid"] = None
        ie.pump_town(conn, town, L, k_roster, pid, [], None)
        check("K3 leaving the town and coming back drops what was decided before",
              comp in {m["cid"] for m in k_roster} and "k3_left" not in executed,
              str(executed))
    finally:
        ie._execute_town = o_ext
        ie._town_pending.clear()

    # ---- C1: the castle is untouched -----------------------------------------
    ie._notes.pop(comp, None)
    arrive(journey(pid, town, keep, [comp], "wph_home"))
    ie._end_follow(conn, comp, now_abs(), note="probe: home")
    settlement = tick_engine._player_settlement(L)
    check("C1 substrate: home, the lord's bubble is a Fortification",
          bool(settlement) and q_one("MATCH (l:LocationNode {id: $i}) RETURN l.type",
                                     {"i": settlement})[0] == "Fortification", str(settlement))
    calls = {"pump_town": [], "builder": [], "pump": [], "roster": []}
    rets = []
    o_pt, o_b, o_p, o_r = ie.pump_town, de._load_settlement_roster, ie.pump, de._load_roster

    def _spy_roster(*a, **k):
        r = o_r(*a, **k)
        calls["roster"].append(a)
        rets.append(r)
        return r

    ie.pump_town = lambda *a, **k: calls["pump_town"].append(a) or o_pt(*a, **k)
    de._load_settlement_roster = lambda *a, **k: calls["builder"].append(a) or o_b(*a, **k)
    ie.pump = lambda *a, **k: calls["pump"].append(a) or o_p(*a, **k)
    de._load_roster = _spy_roster
    try:
        conductor.reset()
        main._last_pulse["t"] = 0.0
        main.idle_pulse(main.IdlePulseRequest())
    finally:
        ie.pump_town, de._load_settlement_roster, ie.pump, de._load_roster = o_pt, o_b, o_p, o_r
    first_roster = calls["roster"][0] if calls["roster"] else None
    check("C1 the castle pulse loads the fort roster as before",
          bool(first_roster) and first_roster[0] is conn and first_roster[1] == settlement,
          str(first_roster and first_roster[1:]))
    pa = calls["pump"][0] if calls["pump"] else None
    check("C1 ...and calls idle_engine.pump exactly as before",
          len(calls["pump"]) == 1 and pa[0] is conn and pa[1] == settlement and pa[2] is L
          and pa[3] is rets[0] and pa[4] == pid and pa[6] is main.ai_client,
          str(pa and (pa[1], len(pa))))
    check("C1 ...never the town's roster builder or loop",
          not calls["builder"] and not calls["pump_town"])
    check("N1 home again, the castle's own league diff runs the bars again",
          needs_live(keep_soul) or needs_live(comp),
          f"keep={needs_live(keep_soul)} comp={needs_live(comp)}")

    tick_engine._save_journeys([])
    return finish()


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    run()
