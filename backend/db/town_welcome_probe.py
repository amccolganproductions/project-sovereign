"""Offline probe: THE ARRIVAL WELCOME in a town of the lord's own (inn-arrival W7, db/town_welcome.py,
arrivals.book_town_hall_chamber, the town supper in appointment_engine).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_welcome_probe

The user, 2026-11-12: "if I arrive in plain clothes, no-one comes out to greet me or react to me."

  W1  plain clothes, riding in alone, by day: nobody comes (no walk-up beat, no welcome node, the
      reeve where he was); W2 the same when the reeve has MET him (met is eyes, and he is indoors)
  W3  at 01:21, in a lord's clothes: nobody comes (asleep); W4 a placeholder head: nobody (thin);
      W5 a head out of town: nobody (away); W6 another lord's town: nobody (not his)
  W7  a lord's clothes by day (tick_engine._player_arrival, the real arrival): the reeve comes - he
      stands on the town's street (the arrival point) in the live map, an approach beat is staged
      for him at the lord with flags.town_welcome {settlement_id, offer, facts} and no written line,
      and the day's welcome node records the spot the lord stands on; W7b a train of two (plain
      clothes) is also seen
  W8  a second ride-in the same day: no second welcome, no second beat
  H1  accepting: a bed at the hall for nothing (lodging 'hall_guest', price 0) for the lord, his
      companion placed by kind; the inn bed he took in that town today is struck and its coin back
      in his purse (before nightfall); lodging.booked_room_of names the hall; a second accept is
      idempotent; with no offer today (another town) the accept is refused
  H2  the testbed's old hall (no Guest Chamber: town_hall_plan 'OLD WORLDS') still yields a bed: a
      bedded room nobody sleeps in is upgraded in place (room_role guest_chamber, reserved)
  H3  after nightfall an inn bed is NOT given back (the house keeps the coin; the booking stands)
  V1  a village (no hall) lodges him at the reeve's own house (lodging 'reeve_house')
  S1  the supper: an appointment at 19:00 at the hall's entrance room, kind 'town_supper', the head
      and the first families in town invited and answered yes
  S2  at the board at 19:05: hunger full, purpose and company filled, the head thinks better of him;
      S3 a second pass the same evening fills nothing more (once)
  S4  a board he never came to (the village's) lapses at 19:30+: the head alone takes the slight,
      a first family's regard is untouched
  NEG in-probe negative tests: with the conspicuous gate patched open the plain lord IS met (W1's
      check would fail); with the awake test patched true the 01:21 reeve comes (W3 would fail)

Passes on any world: the town is the first Settlement of the lord's own county that has a hall and
a head, the village the first own Village with a head; the head is made written on the COPY, the
lord's clothes are a patched flag (recognition.marked_by_garments), never a dressing.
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

import json  # noqa: E402
import math  # noqa: E402

import main  # noqa: E402
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
from db import appointment_engine as ae  # noqa: E402
from db import arrivals  # noqa: E402
from db import clergy_gen  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import lieges  # noqa: E402
from db import lodging  # noqa: E402
from db import needs  # noqa: E402
from db import purse  # noqa: E402
from db import recognition  # noqa: E402
from db import reeves  # noqa: E402
from db import town_welcome as tw  # noqa: E402
from db.pose_store import get_pose  # noqa: E402

PASSED, FAILED = [], []
conn = main.conn


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def q_rows(query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def q_one(query, params=None):
    r = q_rows(query, params)
    return r[0] if r else None


def set_clock(minute):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": int(minute)})
    return int(de.now_abs(conn))


def journey(pid, frm, to, companions=(), guards=(), trip="w7"):
    return {"v": 2, "trip_id": trip, "char_id": pid, "char_name": "The Lord",
            "from": frm, "to": to, "is_player": True, "state": "riding", "leg_index": 0,
            "itinerary": [{"day": 1, "m0": 0, "m1": 60, "f0": 0.0, "f1": 1.0,
                           "stop": {"type": "arrive"}}],
            "minutes_total": 60, "minutes_done": 60,
            "party": {"leader": pid, "companions": list(companions), "knights": [],
                      "guards": list(guards)}}


def arrive(j):
    journey_runtime.arrive_party(conn, j, main.character_locations.__setitem__, [])
    tick_engine._player_arrival(j, events=[])


def beats_for(head, now):
    return q_rows("MATCH (e:EventNode) WHERE e.subject_id = $h AND e.type = 'drama_beat' "
                  "AND e.template_key = 'approach_beat' AND e.abs_minute = $m "
                  "RETURN e.id, e.detail", {"h": head, "m": int(now)})


def opinion(a, b):
    r = q_one("MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) RETURN r.score",
              {"a": a, "b": b})
    return int(r[0] or 0) if r else 0


GARB = {"rich": False}
_real_marked = recognition.marked_by_garments
recognition.marked_by_garments = lambda conn_, lord: bool(GARB["rich"])


def own_places(pid, typ):
    seats = recognition.seat_counties(conn, pid)
    out = []
    for (sid,) in q_rows("MATCH (s:LocationNode) WHERE s.type = $t RETURN s.id ORDER BY s.id",
                         {"t": typ}):
        if recognition._county_of(conn, sid) in seats:
            out.append(sid)
    return out


def make_written(cid):
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": cid})


def reset_lord(pid, keep):
    move_engine.place_player(keep)


def run():
    main.ai_client = None
    main.active_parley_members = set()
    pid = lieges.player_id(conn)
    check("substrate: a living player", bool(pid))
    home_fort = move_engine._home_fort(pid)
    tick_engine._save_journeys([])
    _lbed = q_one("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
                  "RETURN r.id ORDER BY r.id LIMIT 1", {"id": pid})
    keep = (move_engine.structure_of(_lbed[0]) if _lbed else None) or home_fort

    town, head = None, None
    for sid in own_places(pid, "Settlement"):
        h = reeves.reeve_of(conn, sid, create=False)
        if h and arrivals.town_hall_of(conn, sid, build=False):
            town, head = sid, h
            break
    check("substrate: an own Settlement with a hall and a head", bool(town and head), str(town))
    if not town:
        return finish()
    village, vhead = None, None
    for sid in own_places(pid, "Village"):
        h = reeves.reeve_of(conn, sid, create=False)
        if h:
            village, vhead = sid, h
            break
    other, ohead = None, None
    for (sid,) in q_rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id"):
        if sid in own_places(pid, "Settlement"):
            continue
        h = reeves.reeve_of(conn, sid, create=True)
        if h:
            other, ohead = sid, h
            break
    from db.generate_on_demand import ensure_layout_geometry
    ensure_layout_geometry(conn, town)
    hall = arrivals.town_hall_of(conn, town, build=True)
    print(f"[probe] town {town} head {head} hall {hall}; village {village} {vhead}; other {other}")

    make_written(head)
    head_home = tw._anchor(conn, head)
    main.character_locations[head] = head_home
    check("substrate: the head is in town at his house",
          tw.in_town(conn, head, town, main.character_locations), str(head_home))

    # the companion: a grown soul of the lord's household
    comp = None
    today = q_one("MATCH (g:GameState) RETURN g.current_date")[0]
    for cid, dob in q_rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character)-[:SLEEPS_AT]->(:LocationNode) "
            "WHERE s.type = 'Structure' AND NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false AND coalesce(c.is_placeholder, false) = false "
            "RETURN DISTINCT c.id, c.dob ORDER BY c.id", {"f": home_fort}):
        if dob and today and (today.year - dob.year) >= 18:
            comp = cid
            break
    check("substrate: a household companion", bool(comp))
    guard2 = [c for (c,) in q_rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE s.type = 'Structure' AND NOT 'Player' IN c.roles AND c.id <> $x "
        "AND coalesce(c.is_dead, false) = false RETURN DISTINCT c.id ORDER BY c.id LIMIT 2",
        {"f": home_fort, "x": comp or ""})]

    def ride_in(trip, companions=(), guards=(), frm=None, to=None):
        reset_lord(pid, keep)
        for c in list(companions) + list(guards):
            ie._notes.pop(c, None)
        main.character_locations[head] = head_home
        arrive(journey(pid, frm or home_fort, to or town, companions, guards, trip))

    # ---------------- W1 / W2: plain clothes, alone, by day ----------------
    now = set_clock(10 * 60)
    GARB["rich"] = False
    ride_in("w1")
    check("W1 plain clothes alone by day: no walk-up beat for the reeve", not beats_for(head, now))
    check("W1 ...no welcome node today", tw.welcome_today(conn, town, now) is None)
    check("W1 ...the reeve stays at his house", main.character_locations.get(head) == head_home,
          str(main.character_locations.get(head)))
    _gate = tw.welcome_gate(conn, pid, town, now, party=[pid], locations=main.character_locations)
    check("W1 ...the gate says why: unmarked", _gate[1] == "unmarked", str(_gate))
    # NEG: the conspicuous gate is what keeps him in
    _real_consp = tw.conspicuous
    tw.conspicuous = lambda *a, **k: ["garments"]
    _neg = tw.welcome_gate(conn, pid, town, now, party=[pid], locations=main.character_locations)
    tw.conspicuous = _real_consp
    check("NEG with the conspicuous gate open the plain lord WOULD be met (W1 guards it)",
          _neg[1] == "ok", str(_neg))
    _real_met = recognition.met
    recognition.met = lambda conn_, viewer, lord: True
    ride_in("w2")
    check("W2 met but plain and alone: nobody comes", not beats_for(head, now)
          and tw.welcome_today(conn, town, now) is None)
    recognition.met = _real_met

    # ---------------- W3: 01:21 ----------------
    GARB["rich"] = True
    night = set_clock(81)
    ride_in("w3")
    check("W3 at 01:21 nobody comes out", not beats_for(head, night)
          and tw.welcome_today(conn, town, night) is None)
    _g3 = tw.welcome_gate(conn, pid, town, night, party=[pid], locations=main.character_locations)
    check("W3 ...because he is abed", _g3[1] == "asleep", str(_g3))
    _real_awake = tw.awake
    tw.awake = lambda *a, **k: True
    _neg3 = tw.welcome_gate(conn, pid, town, night, party=[pid], locations=main.character_locations)
    tw.awake = _real_awake
    check("NEG with the awake test patched the 01:21 reeve WOULD come (W3 guards it)",
          _neg3[1] == "ok", str(_neg3))

    # ---------------- W4 / W5 / W6 ----------------
    now = set_clock(10 * 60)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": head})
    _g4 = tw.welcome_gate(conn, pid, town, now, party=[pid], locations=main.character_locations)
    check("W4 a thin (placeholder) head does not come", _g4[1] == "thin", str(_g4))
    make_written(head)
    main.character_locations[head] = keep
    _g5 = tw.welcome_gate(conn, pid, town, now, party=[pid], locations=main.character_locations)
    check("W5 a head out of town does not come", _g5[1] == "away", str(_g5))
    main.character_locations[head] = head_home
    if other:
        _g6 = tw.welcome_gate(conn, pid, other, now, party=[pid], locations=main.character_locations)
        check("W6 another lord's town: nobody comes", _g6[1] == "not_his_town", str(_g6))

    # ---------------- W7: a lord's clothes by day ----------------
    ride_in("w7", companions=[comp] if comp else [])
    beats = beats_for(head, now)
    check("W7 a lord's clothes by day: the reeve's walk-up is staged", len(beats) == 1, str(beats))
    flags = (json.loads(beats[0][1] or "{}").get("flags") or {}) if beats else {}
    detail = json.loads(beats[0][1] or "{}") if beats else {}
    twf = flags.get("town_welcome") or {}
    check("W7 ...the beat carries the town welcome and the hall's offer",
          twf.get("settlement_id") == town and twf.get("offer") == tw.OFFER_HALL
          and (twf.get("facts") or {}).get("came_out_to_meet") is True, str(twf))
    check("W7 ...no canned words on the beat (the model writes them)",
          "opening" not in detail, str(detail.get("opening")))
    check("W7 ...the reeve stands on the town's street, the arrival point",
          main.character_locations.get(head) == town, str(main.character_locations.get(head)))
    rec = tw.welcome_today(conn, town, now) or {}
    pose = get_pose(conn, pid) or {}
    check("W7 ...the day's welcome node records him and the lord's spot",
          rec.get("head") == head and isinstance(rec.get("spot"), dict)
          and abs(float(rec["spot"].get("x", -1)) - float(pose.get("x", -2))) < 0.01,
          f"{rec} pose {pose}")
    _anc_after = tw._anchor(conn, head)
    check("W7 ...his anchor (his home) is untouched", _anc_after == head_home, str(_anc_after))
    try:
        import world_api as _wa
        _ppl = {p["id"]: p for p in (_wa.world_settlement_life(town).get("people") or [])}
        _hp = _ppl.get(head)
        check("W7c /life draws the reeve beside the lord, where he met him",
              bool(_hp) and math.hypot(float(_hp["x"]) - float(pose.get("x", 0)),
                                       float(_hp["z"]) - float(pose.get("z", 0))) < 8.0,
              f"{_hp and (_hp.get('x'), _hp.get('z'))} lord {pose.get('x')},{pose.get('z')}")
    except Exception as _exc_w7c:
        check("W7c /life draws the reeve beside the lord, where he met him", False, str(_exc_w7c))
    GARB["rich"] = False
    _causes = tw.conspicuous(conn, head, pid, town, party=[pid] + guard2,
                             locations=main.character_locations)
    check("W7b a train of two in plain clothes is conspicuous (retinue)",
          len(guard2) < 2 or "retinue" in _causes, str(_causes))
    GARB["rich"] = True

    # ---------------- W8: a second ride-in the same day ----------------
    ie._live_approaches.clear()
    later = set_clock(11 * 60)
    ride_in("w8", companions=[comp] if comp else [])
    check("W8 a second ride-in the same day: no second welcome", not beats_for(head, later))
    _g8 = tw.welcome_gate(conn, pid, town, later, party=[pid], locations=main.character_locations)
    check("W8 ...the gate says done today", _g8[1] == "done_today", str(_g8))

    # ---------------- H1 / H2: the hall's hospitality ----------------
    now = set_clock(11 * 60 + 30)
    move_engine.place_player(town)
    if comp:
        main.character_locations[comp] = town
    inn = lodging.materialise_halt(conn, {"type": "settlement", "poi_id": town})
    check("substrate: an inn in the town", bool(inn), str(inn))
    purse.transfer(conn, None, (purse.CHAR, pid), 5000, "probe: travelling money")
    before = purse.balance(conn, (purse.CHAR, pid))
    party = [pid] + ([comp] if comp else [])
    stay = lodging.book_stay(conn, inn, lodging.LORD_PRIVATE, party, now) if inn else {}
    paid = int(stay.get("paid") or 0)
    check("substrate: he took a bed at the inn this morning and paid for it",
          bool(stay.get("ok")) and paid > 0, str(stay))
    hall_rooms_before = {n: b for _r, n, b in arrivals._room_rows(conn, hall)}
    had_guest = any(arrivals._role_of(b) == "guest_chamber" for b in hall_rooms_before.values())
    # (review 2026-11-12) the supper seats WRITTEN souls only: two first families get a sheet
    # here, a third (if the town has one) stays a placeholder
    _fams0 = [c for c, _r, _s in reeves.first_families(conn, town)]
    for _c0 in _fams0[:2]:
        make_written(_c0)
    if len(_fams0) > 2:
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": _fams0[2]})
    res = tw.accept_hospitality(conn, pid, town, now, locations=main.character_locations)
    print(f"[probe] accept -> {res}; companion kind {comp and lodging.member_kinds(conn, pid, [comp])}")
    check("H1 accepting the hall's hospitality books a bed", bool(res.get("ok")), str(res))
    hall_bk = [b for b in lodging.bookings_for(hall, now, conn=conn) if b.get("renter_cid") == pid]
    check("H1 ...at the hall, for nothing, as hall_guest",
          res.get("structure_id") == hall and hall_bk
          and all(int(b.get("price") or 0) == 0 and b.get("lodging") == "hall_guest" for b in hall_bk),
          str(hall_bk))
    check("H1 ...the bed law reads it: his booked room is at the hall",
          (lodging.booked_room_of(conn, pid, now) or (None,))[0] == hall,
          str(lodging.booked_room_of(conn, pid, now)))
    if comp:
        check("H1 ...his companion is placed in the hall too (a soul of rank)",
              comp in (res.get("placement") or {}) or lodging.member_kinds(conn, pid, [comp]).get(comp)
              in ("servant", "guard"), f"{res.get('placement')} kind "
              f"{lodging.member_kinds(conn, pid, [comp])}")
    inn_left = [b for b in lodging.bookings_for(inn, now, conn=conn) if b.get("renter_cid") == pid]
    housed = set(res.get("placement") or {})
    check("H1 ...the inn bed taken this morning is struck for everyone the hall now houses",
          pid in housed and all(c not in housed for b in inn_left for c in b.get("party") or []),
          f"{inn_left} housed {housed}")
    check("H1 ...a booking left empty is gone from the inn's ledger",
          not inn_left if set(party) <= housed else True, str(inn_left))
    after = purse.balance(conn, (purse.CHAR, pid))
    check("H1 ...and its coin is back in his purse", after == before, f"{before} -> {after} (paid {paid})")
    again = tw.accept_hospitality(conn, pid, town, now, locations=main.character_locations)
    check("H1 a second accept is idempotent (the same beds, nothing new)",
          again.get("ok") and again.get("already")
          and len([b for b in lodging.bookings_for(hall, now, conn=conn) if b.get("renter_cid") == pid])
          == len(hall_bk), str(again))
    # (review 2026-11-12) the client words the chip and the narration truly: the POST says which
    # offer it was and whether a supper stands; the GET names the offer's kind
    try:
        import arrivals_api
        api = arrivals_api.arrivals_town_hall(arrivals_api.TownHallBody(settlement_id=town))
        want_offer = "reeve_house" if res.get("lodging") == "reeve_house" else "town_hall"
        check("H1b the POST says which offer was taken and whether a supper was laid",
              api.get("offer") == want_offer and api.get("supper_laid") is True
              and bool(api.get("supper_id")), str({k: api.get(k) for k in ("offer", "supper_laid", "supper_id")}))
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'staged'",
                     {"id": tw.welcome_id(town, now)})
        _offer = (arrivals_api.arrivals_town_hall_offer() or {}).get("offer") or {}
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'accepted'",
                     {"id": tw.welcome_id(town, now)})
        _rec_off = (tw.welcome_today(conn, town, now) or {}).get("offer")
        check("H1b the open offer names its kind (the hall's chamber, or the head's own house)",
              _offer.get("kind") == ("reeve_house" if _rec_off == tw.OFFER_HOUSE else "town_hall"),
              str(_offer))
    except Exception as _exc_api:
        import traceback
        traceback.print_exc()
        check("H1b the arrivals API payloads", False, str(_exc_api))
    if other:
        refused = tw.accept_hospitality(conn, pid, other, now, locations=main.character_locations)
        check("H1 no offer made in a town: the accept is refused", not refused.get("ok"), str(refused))
    chamber = (res.get("placement") or {}).get(pid)
    blob_after = {n: b for _r, n, b in arrivals._room_rows(conn, hall)}.get(chamber, "")
    if not had_guest:
        check("H2 the OLD hall's bedded room was made its guest chamber",
              arrivals._role_of(blob_after) == "guest_chamber"
              and json.loads(blob_after or "{}").get("reserved") is True, f"{chamber}: {blob_after}")
    else:
        check("H2 the hall's own guest chamber is the bed",
              arrivals._role_of(blob_after) == "guest_chamber", f"{chamber}: {blob_after}")

    # ---------------- H3: after nightfall the inn keeps its coin ----------------
    import world_clock
    dark = next((m for m in range(16 * 60, 24 * 60, 10)
                 if world_clock.is_dark_at((now // 1440) * 1440 + m)), None)
    if inn and dark is not None:
        dark_abs = set_clock(dark)
        st2 = lodging.book_stay(conn, inn, lodging.LOFT, [pid], dark_abs)
        gone = arrivals._give_up_inn_beds(conn, pid, town, hall, [pid], dark_abs)
        still = [b for b in lodging.bookings_for(inn, dark_abs, conn=conn) if b.get("renter_cid") == pid]
        check("H3 after nightfall the inn bed stands and nothing is refunded",
              bool(st2.get("ok")) and still and not gone["cancelled"] and gone["refunded"] == 0,
              f"{gone} {still}")
        lodging.cancel([b["id"] for b in still], conn=conn)
        now = set_clock(11 * 60 + 30)

    # ---------------- H4: a chamber that only LOST a head keeps its keys straight ----------------
    # (review 2026-11-12) the lord and a guest shared an inn chamber; he takes the hall's bed. The
    # chamber is priced per room (no refund) but its booking changed: his key goes back to the
    # house and the guest still lodged there is keyed afresh.
    _x = next((c for (c,) in q_rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                                    "AND coalesce(c.is_dead, false) = false "
                                    "RETURN c.id ORDER BY c.id LIMIT 40") if c != pid and c != comp), None)
    if inn and _x:
        from db import keys as _keys
        _fac = lodging.inn_facts(conn, inn, now)
        _ch = (_fac["private_free"] or [None])[0] if _fac else None
        if _ch:
            lodging.book(inn, _ch, pid, [pid, _x], now, lodging.lease_end(now), 40,
                         lodging="all_private", conn=conn)
            lodging.sync_keys(conn, inn, now, locations=main.character_locations)
            _held0 = [k for k in _keys.keys_of(conn, pid) if (k.get("blob") or {}).get("structure_id") == inn]
            g4 = arrivals._give_up_inn_beds(conn, pid, town, hall, [pid], now,
                                            locations=main.character_locations)
            _left = [b for b in lodging.bookings_for(inn, now, conn=conn) if b.get("renter_cid") == pid]
            _held1 = [k for k in _keys.keys_of(conn, pid) if (k.get("blob") or {}).get("structure_id") == inn]
            _gx = [k for k in _keys.keys_of(conn, _x) if (k.get("blob") or {}).get("structure_id") == inn]
            check("H4 substrate: the lord held the chamber key", bool(_held0), str(_held0))
            check("H4 a shared chamber that only lost a head: no refund, the booking left to the guest",
                  g4.get("refunded") == 0 and _left and _left[0].get("party") == [_x], f"{g4} {_left}")
            check("H4 ...the lord's inn key went back to the house, though nothing was refunded",
                  not _held1 and inn in (g4.get("keys_returned") or {}), f"{_held1} {g4}")
            check("H4 ...and the guest still lodged there holds the chamber's key", bool(_gx), str(_gx))
            lodging.cancel([b["id"] for b in _left], conn=conn)
    else:
        check("H4 substrate: an inn and a second soul", False, f"{inn} {_x}")

    # ---------------- S1-S3: the supper ----------------
    aid = res.get("supper_id")
    node = ae._node(conn, aid) if aid else None
    det = (node or {}).get("detail") or {}
    venue = move_engine.entrance_room_of(hall)
    fams = [c for c, _r, _s in reeves.first_families(conn, town)]
    check("S1 the supper is laid at 19:00 at the hall",
          bool(node) and node["abs"] % 1440 == 19 * 60 and node["room_id"] == venue
          and det.get("kind") == tw.SUPPER_KIND, str(node and {k: node[k] for k in ("abs", "room_id")}))
    check("S1 ...the head and the first families in town are at the board, answered yes",
          head in (det.get("invitees") or [])
          and all(c in det.get("invitees") for c in fams
                  if tw.in_town(conn, c, town, main.character_locations)
                  and tw._alive_written(conn, c)[1])
          and all(det.get("answers", {}).get(c) == "yes" for c in det.get("invitees") or []),
          f"{det.get('invitees')} fams {fams}")
    check("S1 ...a first family with no sheet yet (a placeholder) is never seated",
          all(tw._alive_written(conn, c)[1] for c in det.get("invitees") or []),
          f"{[(c, tw._alive_written(conn, c)) for c in det.get('invitees') or []]}")
    if node:
        check("S1 ...its grace is its duration: the board waits for him while it runs (19:00-20:30)",
              ae._grace_of(node) == tw.SUPPER_DUR, str(ae._grace_of(node)))
        # (review 2026-11-12) at the board at 18:50, the hour not yet struck: he is fed, but the
        # diners count only from the hour, after the call has gone out
        # M1 vitals (2026-12-07): hunger/purpose/social bars retired; supper_attend marks det['fed']
        # and routes company/pastime comfort relief via affect.comfort (lowering stress).
        from db import affect as _aff_tw
        early = set_clock(18 * 60 + 50)
        main.character_locations[pid] = venue
        _aff_tw.reset_memo()
        conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 50", {"c": pid})
        op0 = opinion(head, pid)
        ae.call_due(conn, early, main.character_locations)
        _de = ae._node(conn, aid)["detail"]
        check("S2 at the board before the hour: fed, but nobody yet thinks the better of him",
              _de.get("fed") and _de.get("regard") is None and opinion(head, pid) == op0,
              f"{_de.get('fed')} {_de.get('regard')} {op0}->{opinion(head, pid)}")
        sup = set_clock(19 * 60 + 5)
        ae.call_due(conn, sup, main.character_locations)
        bars = needs.read(conn, pid, sup) or {}
        det = ae._node(conn, aid)["detail"]
        s_after_sup = _aff_tw.get_stress(conn, pid)
        check("S2 at the board: fed latch stamped and supper comforts relieved stress",
              bool(det.get("fed")) and s_after_sup < 50 and "energy" in bars,
              f"stress={s_after_sup} fed={det.get('fed')} {bars}")
        check("S2 ...from the hour the head thinks better of him (the call is out)",
              opinion(head, pid) == op0 + tw.SUPPER_REGARD and head in (det.get("regard") or []),
              f"{op0} -> {opinion(head, pid)} regard {det.get('regard')}")
        ae.call_due(conn, sup + 10, main.character_locations)
        check("S3 a second pass fills nothing more (once per town per day)",
              _aff_tw.get_stress(conn, pid) == s_after_sup
              and opinion(head, pid) == op0 + tw.SUPPER_REGARD,
              f"stress={_aff_tw.get_stress(conn, pid)} vs {s_after_sup} op {opinion(head, pid)}")
        ae.call_due(conn, 19 * 60 + 40 + (sup // 1440) * 1440, main.character_locations)
        st_s = (ae._node(conn, aid) or {}).get("state")
        check("S3 ...at 19:40 the board still sits (its grace is its 90 minutes), nobody dismissed",
              st_s == "gathering", f"state {st_s}")
        ae.call_due(conn, 20 * 60 + 35 + (sup // 1440) * 1440, main.character_locations)
        st_s = (ae._node(conn, aid) or {}).get("state")
        check("S3 ...a board he sat down at ends resolved when it ends, without a slight",
              st_s == "resolved" and opinion(head, pid) == op0 + tw.SUPPER_REGARD,
              f"state {st_s} op {opinion(head, pid)}")

        # (review 2026-11-12) THE PAYOFF IS REACHABLE: he walks into the hall at 19:10, the
        # board opens as a parley (mark_open) and the talk closes (on_parley_closed): the clock
        # never runs between, so the attendance is settled at the open and before the resolve
        day2 = (sup // 1440 + 1) * 1440
        aid2 = tw.schedule_supper(conn, pid, town, hall, day2 + 11 * 60, locations=main.character_locations)
        check("S5 substrate: tomorrow's board is laid", bool(aid2), str(aid2))
        if aid2:
            op2 = opinion(head, pid)
            n2 = set_clock(19 * 60 + 10 + 1440)
            main.character_locations[pid] = town
            needs.set_level(conn, pid, n2, hunger=20, purpose=20, social=20)
            ae.call_due(conn, n2 - 20, main.character_locations)         # the clock reaches the hour, he is in the street...
            main.character_locations[pid] = venue
            ae.mark_open(conn, aid2, n2)                                  # ...he enters: the parley opens
            _d2 = (ae._node(conn, aid2) or {}).get("detail") or {}
            check("S5 the board opens as a parley and he is fed at the open (no clock tick needed)",
                  (ae._node(conn, aid2) or {}).get("state") == "open" and _d2.get("fed")
                  and head in (_d2.get("regard") or []) and opinion(head, pid) == op2 + tw.SUPPER_REGARD,
                  f"{_d2.get('fed')} {_d2.get('regard')} {op2}->{opinion(head, pid)}")
            ae.on_parley_closed(conn, aid2, n2 + 5, main.character_locations)
            _n3 = ae._node(conn, aid2) or {}
            check("S5 ...closing the parley resolves it, the latch and the regard kept",
                  _n3.get("state") == "resolved" and (_n3.get("detail") or {}).get("fed")
                  and opinion(head, pid) == op2 + tw.SUPPER_REGARD,
                  f"{_n3.get('state')} {opinion(head, pid)}")
        # S6: a board opened by some other road (no mark_open settle) and closed in the hall:
        # the resolve itself settles the attendance first, never resolving it unfed
        day3 = (sup // 1440 + 2) * 1440
        aid3 = tw.schedule_supper(conn, pid, town, hall, day3 + 11 * 60, locations=main.character_locations)
        if aid3:
            op3 = opinion(head, pid)
            n3 = set_clock(19 * 60 + 10 + 2 * 1440)
            main.character_locations[pid] = town
            ae.call_due(conn, n3 - 40, main.character_locations)         # gathering, he is in the street
            ae._set_state(conn, aid3, "open")
            main.character_locations[pid] = venue
            ae.on_parley_closed(conn, aid3, n3, main.character_locations)
            _n6 = ae._node(conn, aid3) or {}
            check("S6 a board closed with him in the hall is settled before it resolves: fed, regard given",
                  _n6.get("state") == "resolved" and (_n6.get("detail") or {}).get("fed")
                  and opinion(head, pid) == op3 + tw.SUPPER_REGARD,
                  f"{_n6.get('state')} {(_n6.get('detail') or {}).get('fed')} {op3}->{opinion(head, pid)}")

    # ---------------- V1 / S4: the village ----------------
    if village and vhead:
        vnow = set_clock(11 * 60 + 45)
        make_written(vhead)
        main.character_locations[vhead] = tw._anchor(conn, vhead)
        vres = arrivals.book_town_hall_chamber(conn, pid, village, vnow, party=[pid],
                                               locations=main.character_locations)
        vhouse, _vr = arrivals._head_house_rooms(conn, vhead)
        check("V1 a village lodges him at the reeve's own house",
              vres.get("ok") and vres.get("lodging") == "reeve_house"
              and vres.get("structure_id") == vhouse, str(vres))
        vaid = vres.get("supper_id")
        vnode = ae._node(conn, vaid) if vaid else None
        if vnode:
            vdet = vnode["detail"]
            fam = next((c for c in vdet.get("invitees") or [] if c != vhead), None)
            ov0, of0 = opinion(vhead, pid), (opinion(fam, pid) if fam else 0)
            main.character_locations[pid] = village
            late = set_clock(19 * 60 + 45)
            ae.call_due(conn, late, main.character_locations)
            check("S4 at 19:45 the board still waits for him (no slight yet: its grace is its 90 minutes)",
                  (ae._node(conn, vaid) or {}).get("state") == "gathering"
                  and opinion(vhead, pid) == ov0, f"{(ae._node(conn, vaid) or {}).get('state')}")
            late = set_clock(20 * 60 + 35)
            ae.call_due(conn, late, main.character_locations)
            vst = (ae._node(conn, vaid) or {}).get("state")
            check("S4 a board he never came to goes ahead without him (lapsed)", vst == "lapsed", str(vst))
            check("S4 ...the head alone takes a small slight",
                  opinion(vhead, pid) == ov0 + tw.SUPPER_SLIGHT
                  and (not fam or opinion(fam, pid) == of0),
                  f"head {ov0}->{opinion(vhead, pid)} fam {of0}->{fam and opinion(fam, pid)}")
        else:
            check("S4 substrate: the village supper was laid", False, str(vres))

    recognition.marked_by_garments = _real_marked
    tick_engine._save_journeys([])
    return finish()


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    run()
