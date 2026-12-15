"""Offline probe: the town's eyes, the hunt across a town, and its witnesses
(Living Towns, night run 2026-11-12; idle_engine "THE TOWN'S EYES").

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_sightings_probe

The actor loop in a town (pump_town, WP-H) was v1: its souls could only seek
someone standing in the very room (`_TOWN_AT_HAND` demoted every other seek to a
brood), because nothing there noted who had been seen where. This pins the next
lanes:

  S1  the sightings sweep, keyed by the town: a roster soul notes the written
      souls (and the lord) in her room; from a THRESHOLD room she sees the
      street too; a soul in another building is not seen; a thin soul is never
      a target
  T1  the trail: a soul who leaves by the door into the street is seen to by
      the one who stayed; one who goes in at a door from the street likewise;
      a jump from one building to another is seen by nobody; a gap longer than
      _TOWN_PREV_GAP_MIN (a load, a wait) is no departure
  R1  _town_reach: the place she believes the quarry is, inside the town only,
      fresh only, never the very room, never a soul who has left the live map
  G1  the gate: a seek at a soul SEEN elsewhere in the town is let through (and
      marked a town hunt), one never seen / seen outside the town / stale still
      broods; follow_person (a tail across a town) still broods; seek_company
      with nobody beside her becomes a seek of someone she has seen
  H1  the hunt: from a threshold room she steps out to the street and the talk
      opens there as the town's own, the town's roster holds both while it
      runs (and not after), a company soul's tail on the lord comes back;
      from the depths of the lord's building she WALKS to the door a room at a
      time, where he can watch her go; across to a house he is not in, she
      arrives and the talk opens as the town's own
  E1  the ELSEWHERE list in a town holds the souls she has seen (marked where),
      not the ones she has not
  W1  the witness lanes run in a town: a queued deed-witness turn of a roster
      soul is taken (the rules die, no mind-lane entry) and a keep soul's is
      left alone; a skulker caught by a roster soul is reacted to
  C1  the castle is untouched: a Fortification pump runs no town function

Passes on any world: the cast is found by shape, the town is the first
Settlement of the home county, the buildings are the town's first two
structures (a lot raised on the copy when it has fewer). No model.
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
from db import conductor  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import familiarity  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import lieges  # noqa: E402
from db import npc_scene  # noqa: E402
from db import sneak_state  # noqa: E402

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


def now_abs():
    return int(de.now_abs(conn))


def journey(pid, frm, to, companions, trip):
    return {"v": 2, "trip_id": trip, "char_id": pid, "char_name": "The Lord",
            "from": frm, "to": to, "is_player": True, "state": "riding",
            "leg_index": 0,
            "itinerary": [{"day": 1, "m0": 0, "m1": 60, "f0": 0.0, "f1": 1.0,
                           "stop": {"type": "arrive"}}],
            "minutes_total": 60, "minutes_done": 60,
            "party": {"leader": pid, "companions": list(companions),
                      "knights": [], "guards": []}}


class Tee(io.StringIO):
    def write(self, s):
        sys.__stdout__.write(s)
        return super().write(s)


@contextlib.contextmanager
def captured():
    buf = Tee()
    with contextlib.redirect_stdout(buf):
        yield buf


def decision(intent, target=None, **kw):
    d = {"intent": intent, "target": target, "resolve": None,
         "doing": kw.pop("doing", f"probe {intent}"), "reasoning": "probe",
         "opening": kw.pop("opening", None), "note_to_self": None,
         "challenge": None, "difficulty": "average"}
    d.update(kw)
    return d


def ie_now():
    return now_abs()


def run():
    main.ai_client = None          # no model, ever
    pid = lieges.player_id(conn)
    check("substrate: a living player", bool(pid))
    home_fort = move_engine._home_fort(pid)
    if not (pid and home_fort):
        return finish()
    tick_engine._save_journeys([])
    conn.execute("MATCH (g:GameState) SET g.current_time = 720")   # noon: awake
    today = q_one("MATCH (g:GameState) RETURN g.current_date")[0]
    day_key = today.isoformat()

    # ---- the cast, by shape ----------------------------------------------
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
    # three written adults who are no part of the lord's household
    strangers = []
    for cid, dob in q_rows(
            "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN c.id, c.dob ORDER BY c.id"):
        if cid in by_cid or cid in (comp, keep_soul) or not dob \
                or (today.year - dob.year) < 18:
            continue
        strangers.append(cid)
        if len(strangers) >= 3:
            break
    check("substrate: three written strangers to the house", len(strangers) == 3,
          str(len(strangers)))
    if len(strangers) < 3:
        return finish()
    other, third, fourth = strangers
    thin = q_one("MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = true "
                 "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                 "RETURN c.id ORDER BY c.id LIMIT 1")
    thin = thin[0] if thin else None
    names = {r[0]: r[1] for r in q_rows(
        "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name",
        {"ids": [comp, keep_soul, other, third, fourth]})}

    # ---- into the town --------------------------------------------------------
    for c in (comp, other, third, fourth):
        familiarity.note_conversation(conn, [pid, c], 5, now_min=now_abs())
    ie._notes.pop(comp, None)
    journey_runtime.arrive_party(conn, journey(pid, home_fort, town, [comp], "tsp_out"),
                                 L.__setitem__, [])
    tick_engine._player_arrival(journey(pid, home_fort, town, [comp], "tsp_out"), events=[])
    main.active_parley_members.clear()
    if npc_scene.live():
        npc_scene.close("probe: a clean slate")

    # ---- the town's buildings ---------------------------------------------------
    def town_structs():
        out = []
        for (sid,) in q_rows("MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode) "
                             "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id",
                             {"t": town}):
            r = move_engine.entrance_room_of(sid)
            if r:
                out.append((sid, r))
        return out

    structs = town_structs()
    if len(structs) < 2:
        from db.generate_on_demand import materialize_single_lot
        for idx in range(12):
            try:
                materialize_single_lot(conn, town, idx)
            except Exception as exc:
                print(f"[probe] lot {idx} skipped: {exc}")
                continue
            structs = town_structs()
            if len(structs) >= 2:
                break
    check("substrate: two town buildings with entrance rooms", len(structs) >= 2,
          str(structs))
    if len(structs) < 2:
        return finish()
    # the lord's house: one with a room BEHIND its door, when the town has one
    thr_of = {s: set(ie.threshold_rooms(conn, s)) for s, _r in structs}
    deep = {}
    for s, r in structs:
        for rid in [x[0] for x in q_rows(
                "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": s})]:
            if rid not in thr_of[s] and ie._first_step(conn, r, rid) is not None:
                deep[s] = rid
                break
    lord_s, lord_r = next(((s, r) for s, r in structs if s in deep), structs[0])
    other_s, other_r = next(((s, r) for s, r in structs if s != lord_s))
    deep_r = deep.get(lord_s)
    check("substrate: the entrance rooms are threshold rooms (a door to the street)",
          lord_r in thr_of[lord_s] and other_r in thr_of[other_s],
          f"{lord_r} {sorted(thr_of[lord_s])[:3]}")
    geo = ie._town_geo(conn, town)
    check("S1 the town's shape: its tree holds the street and the rooms, its "
          "thresholds are the doors", town in geo["tree"] and lord_r in geo["tree"]
          and lord_r in geo["thr"] and other_r in geo["thr"])

    state = {"t": now_abs()}

    def reset_eyes():
        ie._last_seen.clear()
        ie._town_prev.clear()
        ie._last_town_sight.update(sid=None, min=-1, tick=-1)

    def sweep(roster):
        state["t"] += 1
        ie._pulse_tick["n"] += 1
        return ie._town_sight_sweep(conn, town, L, roster, pid, state["t"])

    def roster_now():
        return de._load_settlement_roster(conn, town, L, pid)

    def seen(obs, tgt):
        return ie._recall_sighting(obs, tgt)

    # =============== S1: sight ==================================================
    L[pid] = lord_r
    L[comp] = lord_r
    L[other] = lord_r
    L[third] = town                     # on the street
    L[fourth] = other_r                 # in the other house
    if thin:
        L[thin] = lord_r
    L.pop(keep_soul, None)
    reset_eyes()
    roster = roster_now()
    rids = {m["cid"] for m in roster}
    check("S1 substrate: the roster is the lord's house (the companion, the stranger "
          "beside him), not the street nor the other house",
          comp in rids and other in rids and third not in rids and fourth not in rids,
          str(sorted(rids)))
    sweep(roster)
    check("S1 a roster soul notes the written soul in her room, where",
          (seen(comp, other) or (None,))[0] == lord_r, str(seen(comp, other)))
    check("S1 ...and the lord, who stands in it", (seen(comp, pid) or (None,))[0] == lord_r)
    check("S1 ...and the other soul notes her", (seen(other, comp) or (None,))[0] == lord_r)
    check("S1 from a threshold room she sees the street (a doorway)",
          (seen(comp, third) or (None,))[0] == town, str(seen(comp, third)))
    check("S1 ...but not a soul in another house", seen(comp, fourth) is None,
          str(seen(comp, fourth)))
    check("S1 a thin soul is never a target", thin is None or seen(comp, thin) is None)
    check("S1 the street soul, not on the roster, is no observer",
          not ie._last_seen.get(third))
    L[pid] = town                       # the lord steps out: a street observer
    L[comp] = town
    reset_eyes()
    sweep(roster_now())
    check("S1 on the street she sees the street, and the lord there",
          (seen(comp, third) or (None,))[0] == town
          and (seen(comp, pid) or (None,))[0] == town)
    check("S1 ...and the door of a house is not open to her (no sight inside)",
          seen(comp, other) is None and seen(comp, fourth) is None)
    check("S1 the previous sweep is kept per town (keyed by the settlement id)",
          town in ie._town_prev and set(ie._town_prev[town]) == {"min", "rooms"})

    # =============== T1: the trail ==============================================
    L[pid] = lord_r
    L[comp] = lord_r
    L[other] = lord_r
    L[third] = town
    L[fourth] = other_r
    reset_eyes()
    roster = roster_now()
    sweep(roster)
    ie._last_seen.clear()                  # keep only what the trail writes
    L[other] = town                        # out of the door, into the street
    sweep(roster)
    check("T1 she who stayed sees which way the other went: out into the street",
          (seen(comp, other) or (None,))[0] == town, str(seen(comp, other)))
    reset_eyes()
    L[pid] = town
    L[comp] = town
    L[other] = town
    roster = roster_now()
    sweep(roster)
    ie._last_seen.clear()
    L[other] = other_r                     # in at the other house's door
    sweep(roster)
    check("T1 ...and into a house by its door, from the street",
          (seen(comp, other) or (None,))[0] == other_r, str(seen(comp, other)))
    reset_eyes()
    L[pid] = lord_r
    L[comp] = lord_r
    L[other] = lord_r
    roster = roster_now()
    sweep(roster)
    ie._last_seen.clear()
    L[other] = other_r                     # a jump across the town
    sweep(roster)
    check("T1 a jump from one house to another is nobody's to see",
          seen(comp, other) is None, str(seen(comp, other)))
    reset_eyes()
    L[other] = lord_r
    sweep(roster)
    ie._last_seen.clear()
    ie._town_prev[town]["min"] = state["t"] - ie._TOWN_PREV_GAP_MIN - 5
    L[other] = town
    sweep(roster)
    check("T1 a gap longer than the trail's (a load, a wait) is no departure",
          (seen(comp, other) or (None, 0))[0] != town or seen(comp, other)[1] == state["t"],
          str(seen(comp, other)))
    check("T1 ...and a trail-less pass still records the next sweep's rooms",
          ie._town_prev[town]["rooms"].get(other) == town)

    # =============== R1: reach ==================================================
    reset_eyes()
    L[pid] = lord_r
    L[comp] = lord_r
    L[other] = lord_r
    L[third] = town
    L[fourth] = other_r
    roster = roster_now()
    sweep(roster)
    t_now = state["t"]
    reach = lambda who, t: ie._town_reach(conn, town, who, t, L, pid, t_now)
    check("R1 she may go for the soul she saw in the doorway: the street",
          reach(comp, third) == town, str(reach(comp, third)))
    check("R1 ...not for one never seen (the other house)", reach(comp, fourth) is None)
    check("R1 ...nor for the one standing in her own room", reach(comp, other) is None)
    check("R1 ...nor stale: an hour and a minute on, the fix is gone",
          ie._town_reach(conn, town, comp, third, L, pid,
                         t_now + ie.LAST_SEEN_FRESH_MIN + 1) is None)
    L.pop(third, None)
    check("R1 ...nor one who has left the live map", reach(comp, third) is None)
    L[third] = town
    ie._note_sighting(comp, third, home_fort, t_now)
    check("R1 ...nor a sighting that falls outside this town", reach(comp, third) is None)
    ie._note_sighting(comp, third, town, t_now)
    if deep_r:
        ie._last_seen.pop(other, None)
        check("R1 the lord under her own roof is a fix struck at once (his room)",
              ie._town_reach(conn, town, other, pid, {**L, pid: deep_r}, pid,
                             t_now) == deep_r)
        ie._last_seen.pop(other, None)
        check("R1 ...but not the lord in another house",
              ie._town_reach(conn, town, other, pid, {**L, pid: other_r}, pid,
                             t_now) is None)

    # =============== G1: the gate ===============================================
    company = frozenset({comp})
    rids = {m["cid"] for m in roster}

    def gate(dec, who=comp, loc=None):
        locs = loc if loc is not None else L
        ctx = {"cid": who, "name": names.get(who, who), "town_bubble": town,
               "town_company": who in company, "now_min": t_now,
               "player_name": "the lord",
               "people_lines": {"beside": [], "elsewhere": []},
               "co_present": []}
        with captured() as buf:
            out = ie._town_gate(conn, ctx, dec, locs, pid)
        return out, buf.getvalue()

    t_third = {"cid": third, "name": names[third]}
    d = decision("seek_person", dict(t_third), opening="A word.")
    out, log = gate(d)
    check("G1 a seek at a soul seen elsewhere in the town is let through, marked "
          "a hunt of this town",
          out == "seek_person" and d.get("town_seek") == town and d["intent"] == "seek_person",
          f"{out} {log[-200:]}")
    d = decision("confront_person", dict(t_third))
    out, log = gate(d)
    check("G1 ...and so is a confront", out == "confront_person"
          and d.get("town_seek") == town, f"{out} {log[-200:]}")
    d = decision("seek_person", {"cid": fourth, "name": names[fourth]})
    out, log = gate(d)
    check("G1 a seek at one she has not seen broods, logged",
          out == "brood" and "brood by demotion - seek_person" in log, f"{out} {log[-200:]}")
    d = decision("follow_person", dict(t_third))
    out, log = gate(d)
    check("G1 a tail across a town still broods (the hunt is the seek and confront)",
          out == "brood", f"{out}")
    d = decision("seek_person", {"cid": keep_soul, "name": "kin at home"})
    out, log = gate(d)
    check("G1 a seek at a soul back at the keep still broods", out == "brood")
    # seek_company: nobody beside her but the lord - a seek of someone she has seen
    locs2 = dict(L)
    locs2.pop(other, None)
    ctx_lines = [{"cid": third, "name": names[third]},
                 {"cid": fourth, "name": names[fourth]}]
    d = decision("seek_company")
    ctx = {"cid": comp, "name": comp_name, "town_bubble": town, "town_company": True,
           "now_min": t_now, "player_name": "the lord",
           "people_lines": {"beside": [], "elsewhere": list(ctx_lines)},
           "co_present": []}
    with captured() as buf:
        out = ie._town_gate(conn, ctx, d, locs2, pid)
    check("G1 seek_company with nobody beside her is a seek of someone she has seen",
          out == "seek_person" and (d.get("target") or {}).get("cid") == third
          and d.get("town_seek") == town, f"{out} {d.get('target')} {buf.getvalue()[-200:]}")
    ctx["people_lines"]["elsewhere"] = [ctx_lines[1]]
    d = decision("seek_company")
    # (B3, the venue resolver: with nobody she has seen she now goes where people
    # are gathered in the town - venue_resolver_probe pins that. Here nobody is
    # gathered anywhere: only she and the lord stand on the map, side by side.)
    locs3 = {comp: locs2.get(comp), pid: locs2.get(comp)}
    with captured() as buf:
        out = ie._town_gate(conn, ctx, d, locs3, pid)
    check("G1 ...and with nobody she has seen it broods, as before",
          out == "brood" and "brood by demotion - seek_company" in buf.getvalue(),
          f"{out} {buf.getvalue()[-200:]}")

    # =============== H1: the hunt ===============================================
    def execute(dec, who=comp):
        ie._town.update(sid=town, roster=roster, company=company, active=True)
        ie._note(who).pop("next_after", None)
        try:
            with ie._PUMP_LOCK, captured() as buf:
                member = next(m for m in roster if m["cid"] == who)
                ctx = ie._town_ctx(
                    ie._snapshot_context(conn, town, member, roster, L, pid, t_now),
                    town, company, rids, L, pid, conn=conn)
                applied = ie._execute_town(conn, town, ctx, dec, L, pid, [])
            return applied, buf.getvalue(), None
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return None, "", exc
        finally:
            ie._town["active"] = False

    def lanes(n, start):
        for i in range(n):
            ie._pulse_tick["n"] += 1
            ie.advance_movement_lanes(conn, town, L, roster, pid, [], start + i)

    def end_hunt(who):
        n = ie._notes.get(who) or {}
        n.pop("search", None)
        n.pop("goto", None)
        n.pop("town_tail", None)
        if npc_scene.live():
            npc_scene.close("probe: hunt over")

    # a tail on the lord, as a company soul has it
    ie._begin_follow(conn, None, comp, comp_name,
                     {"is_player": True, "cid": pid, "name": "the lord"}, L, None, pid,
                     None, t_now, reason="probe: his company",
                     max_min=journey_runtime.COMPANY_AWAY_FOLLOW_MIN)
    L[pid] = lord_r
    L[comp] = lord_r
    L[third] = town
    ie._note_sighting(comp, third, town, t_now)
    applied, log, exc = execute(decision("seek_person", dict(t_third), opening="A word."))
    s = (ie._notes.get(comp) or {}).get("search") or {}
    check("H1 the seek begins a hunt marked as this town's",
          exc is None and applied == "seek:begin" and s.get("town") == town
          and s.get("t_cid") == third, f"{applied} {exc} {log[-200:]}")
    check("H1 ...the company soul's tail on the lord is set aside for it",
          not (ie._notes.get(comp) or {}).get("follow")
          and (ie._notes.get(comp) or {}).get("town_tail"))
    eng = ie.town_engaged_ids(town)
    check("H1 the town's roster must hold both while it runs",
          {comp, third} <= eng, str(eng))
    ext = {m["cid"] for m in de._load_settlement_roster(conn, town, L, pid, extra=eng)}
    plain = {m["cid"] for m in de._load_settlement_roster(conn, town, L, pid)}
    check("H1 ...the roster builder adds the quarry standing in the street",
          third in ext and third not in plain, f"{sorted(ext)} {sorted(plain)}")
    lanes(4, ie_now() + 1)
    sc = npc_scene.live()
    # A STREET TALK WAITS FOR THE WALK (bugs-1121 P9): having found her she
    # walks over first; meanwhile both stay on the town's roster, and the talk
    # opens once the walk has had its time.
    if not sc and comp in getattr(npc_scene, "_MEETS", {}):
        check("H1 ...while she walks over, the town's roster holds them both",
              {comp, third} <= ie.town_engaged_ids(town), str(ie.town_engaged_ids(town)))
        _walk = dict(npc_scene._MEETS[comp])
        _clk = npc_scene._clock
        npc_scene._clock = lambda: _walk["ready_at"] + 1.0
        try:
            lanes(4, ie_now() + 2)
            sc = npc_scene.live()
        finally:
            npc_scene._clock = _clk
    check("H1 from the doorway she stepped out to the street and found her",
          L.get(comp) == town and bool(sc) and sc.get("fort") == town
          and {comp, third} <= set(npc_scene.member_cids(sc)),
          f"at={L.get(comp)} scene={sc and sc.get('fort')}")
    check("H1 ...the search is over", not (ie._notes.get(comp) or {}).get("search"))
    eng2 = ie.town_engaged_ids(town)
    check("H1 ...the talk is the town's own, so the roster still holds its cast",
          {comp, third} <= eng2, str(eng2))
    npc_scene.close("probe: talk done")
    check("H1 ...and the cast is let go with the talk",
          not ({comp, third} & ie.town_engaged_ids(town)))
    # the tail comes back in the pump, once she has no gait of her own
    conductor.reset()
    ie._llm_inflight["cid"] = None
    ie._decide_understudy_orig = ie._decide_understudy
    ie._decide_understudy = lambda ctx: decision("brood", doing="")
    try:
        with captured() as buf:
            ie.pump_town(conn, town, L, roster, pid, [], None)
    finally:
        ie._decide_understudy = ie._decide_understudy_orig
    check("H1 the company soul goes back to the lord's side when the hunt is over",
          bool((ie._notes.get(comp) or {}).get("follow"))
          and not (ie._notes.get(comp) or {}).get("town_tail"),
          f"{(ie._notes.get(comp) or {}).get('follow')} {buf.getvalue()[-200:]}")
    end_hunt(comp)

    # ---- the walk out of the lord's own house, a room at a time ----------------
    if deep_r:
        ie._note(comp).pop("follow", None)
        L[pid] = lord_r
        L[comp] = deep_r
        L[third] = town
        ie._note_sighting(comp, third, town, t_now)
        applied, log, exc = execute(decision("seek_person", dict(t_third)))
        check("H1 from the depths of his house the hunt begins",
              exc is None and applied == "seek:begin", f"{applied} {exc}")
        path = [L.get(comp)]
        for i in range(8):
            lanes(1, ie_now() + 1 + i)
            if L.get(comp) != path[-1]:
                path.append(L.get(comp))
            if L.get(comp) == town:
                break
        check("H1 she WALKS to the door a room at a time where he can watch her go, "
              "then out into the street",
              path[0] == deep_r and path[-1] == town and len(path) >= 3
              and path[-2] in thr_of[lord_s], str(path))
        end_hunt(comp)

    # ---- across to a house he is not in ------------------------------------------
    L[pid] = lord_r
    L[comp] = lord_r
    L[fourth] = other_r
    ie._note(comp).pop("follow", None)
    ie._note_sighting(comp, fourth, other_r, t_now)
    d = decision("seek_person", {"cid": fourth, "name": names[fourth]}, opening="A word.")
    applied, log, exc = execute(d)
    check("H1 a soul seen going into another house can be hunted there",
          exc is None and applied == "seek:begin", f"{applied} {exc} {log[-200:]}")
    lanes(4, ie_now() + 1)
    sc = npc_scene.live()
    check("H1 she crosses the town and the talk opens where they meet, the town's own, "
          "out of the lord's sight",
          L.get(comp) == other_r and bool(sc) and sc.get("fort") == town
          and {comp, fourth} <= set(npc_scene.member_cids(sc)),
          f"at={L.get(comp)} scene={sc and sc.get('fort')}")
    ext = {m["cid"] for m in de._load_settlement_roster(
        conn, town, L, pid, extra=ie.town_engaged_ids(town))}
    check("H1 ...and the roster holds them both there (they are not where he stands)",
          {comp, fourth} <= ext)
    end_hunt(comp)

    # =============== E1: the ELSEWHERE list ======================================
    L[pid] = lord_r
    L[comp] = lord_r
    L[third] = town
    L[fourth] = other_r
    ie._last_seen.pop(comp, None)
    ie._note_sighting(comp, third, town, t_now)
    member = next(m for m in roster if m["cid"] == comp)
    ctx = ie._snapshot_context(conn, town, member, roster, L, pid, t_now)
    ctx["people_lines"]["elsewhere"] = [
        {"cid": third, "name": names[third], "in_keep": False},
        {"cid": fourth, "name": names[fourth], "in_keep": False},
        {"cid": other, "name": names[other]}]
    ctx = ie._town_ctx(ctx, town, company, rids, L, pid, conn=conn)
    els = {ln["cid"]: ln for ln in ctx["people_lines"]["elsewhere"]}
    check("E1 the ELSEWHERE list holds the soul she has seen in the town, marked "
          "reachable and where",
          third in els and els[third].get("in_keep") is True
          and els[third].get("seekable") is True
          and bool(els[third].get("sighted_at")), str(els.get(third)))
    check("E1 ...not the one she has not seen", fourth not in els)
    check("E1 ...and still the roster's own souls", other in els)
    from db import idle_render
    rendered = "\n".join(idle_render._elsewhere(ctx))
    check("E1 the line says where she last saw them",
          str(els[third].get("sighted_at")) in rendered, rendered[-200:])

    # =============== W1: the witness lanes ======================================
    from db import deed_witness
    calls = []
    o_res = deed_witness.resolve
    deed_witness.resolve = lambda c, w, did, minute, **kw: (
        calls.append((w, did, (kw.get("live") or {}).get("fort_id")))
        or {"choice": "silent"})
    try:
        ie._note(comp)["deed_witness"] = [{"deed_id": "probe_deed_a", "minute": t_now,
                                           "tries": 0}]
        ie._note(keep_soul)["deed_witness"] = [{"deed_id": "probe_deed_b",
                                                "minute": t_now, "tries": 0}]
        conductor.reset()
        ie._llm_inflight["cid"] = None
        ie._decide_understudy_orig = ie._decide_understudy
        ie._decide_understudy = lambda ctx: decision("brood", doing="")
        try:
            with captured() as buf:
                res = ie.pump_town(conn, town, L, roster, pid, [], None)
        finally:
            ie._decide_understudy = ie._decide_understudy_orig
    finally:
        deed_witness.resolve = o_res
    check("W1 a roster soul's queued deed-witness turn is taken by the town's pump",
          res == "witness" and calls == [(comp, "probe_deed_a", town)]
          and not (ie._notes.get(comp) or {}).get("deed_witness"),
          f"{res} {calls} {buf.getvalue()[-200:]}")
    check("W1 ...a keep soul's queued turn is left for the keep",
          bool((ie._notes.get(keep_soul) or {}).get("deed_witness")))
    ie._notes.get(keep_soul, {}).pop("deed_witness", None)
    # a skulker caught by a roster soul
    ie._note(comp)["witness"] = {
        "sneaker_cid": other, "is_player": False,
        "rec": {"sneaker_name": "a skulker", "room": L.get(comp), "event_id": None,
                "observer_name": comp_name}}
    conductor.reset()
    ie._llm_inflight["cid"] = None
    ie._decide_understudy_orig = ie._decide_understudy
    ie._decide_understudy = lambda ctx: decision("brood", doing="")
    try:
        with captured() as buf:
            res = ie.pump_town(conn, town, L, roster, pid, [], None)
    finally:
        ie._decide_understudy = ie._decide_understudy_orig
    log = buf.getvalue()
    check("W1 a skulker caught by a soul of the roster is reacted to in town",
          res == "witness" and not (ie._notes.get(comp) or {}).get("witness")
          and "witness execute failed" not in log and "brood by demotion - witness" not in log,
          f"{res} {log[-300:]}")

    # =============== C1: the castle is untouched ==================================
    ie._notes.pop(comp, None)
    arrive_home = journey(pid, town, home_fort, [comp], "tsp_home")
    journey_runtime.arrive_party(conn, arrive_home, L.__setitem__, [])
    tick_engine._player_arrival(arrive_home, events=[])
    spied = []
    names_town = ("_town_sight_sweep", "_town_note_departures", "_town_hop",
                  "_town_reach", "_town_witness_lane")
    origs = {n: getattr(ie, n) for n in names_town}
    for n in names_town:
        setattr(ie, n, (lambda _n: (lambda *a, **k: spied.append(_n) or origs[_n](*a, **k)))(n))
    try:
        conductor.reset()
        main._last_pulse["t"] = 0.0
        main.idle_pulse(main.IdlePulseRequest())
    finally:
        for n, f in origs.items():
            setattr(ie, n, f)
    settlement = tick_engine._player_settlement(L)
    check("C1 substrate: home, the bubble is a Fortification",
          bool(settlement) and q_one("MATCH (l:LocationNode {id: $i}) RETURN l.type",
                                     {"i": settlement})[0] == "Fortification")
    check("C1 the castle's pulse ran none of the town's eyes", not spied, str(spied))
    check("C1 a Fortification is no town to the hunt's hook",
          ie._is_town_id(conn, settlement) is False and ie._is_town_id(conn, town) is True)
    tick_engine._save_journeys([])

    # =============== M1: the town's memos (review 2026-11-12) ======================
    # A thin soul answers "thin" and is NOT remembered so (she is enriched, one way, moments
    # later: a remembered "thin" blinded every doorway to her for the process); a written one is.
    if thin:
        ie._WRITTEN_MEMO.clear()
        check("M1 a thin soul is not written", ie._written_soul(conn, thin) is False)
        check("M1 ...and that answer is NOT kept", thin not in ie._WRITTEN_MEMO)
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": thin})
        check("M1 ...so once she is enriched the very next look sees a written soul",
              ie._written_soul(conn, thin) is True and ie._WRITTEN_MEMO.get(thin) is True)
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": thin})
    # A NEW WORLD forgets every town memo: tick_engine.configure(<another conn>) calls the one hook.
    from db import loan_in_person as _lip_m
    from db import venue_life as _vl_m
    ie._TOWN_GEO["probe_town"] = {"at": 0.0}
    ie._town_prev["probe_town"] = {"min": 1, "rooms": {}}
    ie._last_town_sight.update(sid="probe_town", min=5, tick=5)
    ie._TOWN_TYPE_MEMO["probe_node"] = True
    ie._WRITTEN_MEMO["probe_soul"] = True
    _vl_m._PLACED["probe_soul"] = {"room": "r", "prior": None, "until": 1}
    _lip_m._MONTH_COIN[("t", 1, 1)] = 7

    class _OtherWorld:
        def execute(self, *a, **k):
            raise RuntimeError("probe world")
    _was = (tick_engine._conn, tick_engine._ai_client, tick_engine._get_locations)
    try:
        tick_engine.configure(_OtherWorld(), None, lambda: {})
    finally:
        tick_engine._conn, tick_engine._ai_client, tick_engine._get_locations = _was
    check("M1 a world switch (tick_engine.configure) clears the town's eyes, the tavern's seats "
          "and the loan's month of coin",
          not ie._TOWN_GEO and not ie._town_prev and ie._last_town_sight["sid"] is None
          and not ie._TOWN_TYPE_MEMO and not ie._WRITTEN_MEMO
          and "probe_soul" not in _vl_m._PLACED and not _lip_m._MONTH_COIN,
          f"{list(ie._TOWN_GEO)} {list(ie._town_prev)} {ie._last_town_sight} "
          f"{list(_vl_m._PLACED)[:2]} {_lip_m._MONTH_COIN}")
    return finish()


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    run()
