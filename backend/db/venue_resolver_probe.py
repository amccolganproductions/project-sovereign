"""Offline probe: ONE venue resolver (Towns - the missing pieces, B3).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe venue_resolver_probe

In a town a hungry, thirsty, tired, lonely or working soul used to brood with
the castle's reason ("- there is no castle room for it here"): the town gate
let her act only where she already stood in a taproom or her bed.
db/venue_resolver.venue_for is the one answer now, a castle's rooms and a
town's houses, and the town walks her there.

  F1  IN A FORT the answers are EXACTLY today's rooms, for every soul of the
      keep's roster as she stands and again standing in a food room: eat and
      drink by the old room-word queries (copied here verbatim), sleep by her
      SLEEPS_AT bed, company by idle_engine._company_room, work None; and the
      castle's eat turn still walks to the old answer
  T1  a hungry soul in the street, with coin, walks to a board she can pay at
      (the town's hop - one step from the street): the turn is a walk, never
      bread on the cobbles; arrived, she has eaten, and exactly the house's
      price left her purse for the house; a thirsty one the same for a cup
  T2  with no coin she does not eat (or drink) at the tavern: a brood by
      demotion with the town's own reason, no walk, no coin, no bread
  T3  nobody is sent to a building the town lacks: every answer is a room of a
      structure of this town (or the street itself); a house with no rooms
      raised is no answer; with no house at all, nothing
  T4  a bed of hers in the town: the rest turn walks her to it
  T5  a companion's tail survives her walk: the company's tail on the lord is
      parked when she sets out for the tavern, the lord walks into a shop
      meanwhile, she eats, waits out the bowl, then is given her tail back and
      rejoins him by its own feet - in the shop, never placed beside him
      before she has eaten

FIXES-1 F1 (the wave-1 reviews; each check fails with its fix taken out):
  U1  a company walk to a taproom of thin patrons, the lord in a shop, finds
      the company the resolver counted (venue_resolver.company_at, one rule)
  U2  a written resident who walked to a board stays there till her
      next_after (tick_engine's town rota leaves her; idle_engine.venue_held),
      then the rota takes her back
  U3  a soul living at the inn eats at its board free; a visiting merchant
      lodged there has no free hearth and is billed
  U4  release (/api/follow/release), [follow off] (_end_follow) while the
      company tail is parked end it for good; a tail ended during her turn is
      never parked

Passes on any world: the cast is found by shape (as town_idle_probe), the inn
is planted in the first Settlement of the home county on the copy, coin is
minted into the copy's purses. No model.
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

import contextlib  # noqa: E402
import io  # noqa: E402

import main  # noqa: E402
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
from db import conductor  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import familiarity  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import lieges  # noqa: E402
from db import lodging  # noqa: E402
from db import needs  # noqa: E402
from db import npc_scene  # noqa: E402
from db import purse  # noqa: E402
from db import venue_menu  # noqa: E402
from db import venue_resolver as vr  # noqa: E402

PASSED, FAILED = [], []
INN_ID = "probe_b3_inn"
BARE_ID = "probe_b3_bare"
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


def set_time(minute_of_day):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minute_of_day)})


class Tee(io.StringIO):
    def write(self, s):
        sys.__stdout__.write(s)
        return super().write(s)


@contextlib.contextmanager
def captured():
    buf = Tee()
    with contextlib.redirect_stdout(buf):
        yield buf


def decision(intent, target=None):
    return {"intent": intent, "target": target, "resolve": None,
            "doing": f"probe {intent}", "reasoning": "probe", "opening": None,
            "note_to_self": None, "challenge": None, "difficulty": "average"}


def gold(cid):
    return purse.balance(conn, (purse.CHAR, cid))


def set_gold(cid, pence):
    have = gold(cid)
    if have > pence:
        purse.transfer(conn, (purse.CHAR, cid), None, have - pence, "probe: purse emptied")
    elif have < pence:
        purse.transfer(conn, None, (purse.CHAR, cid), pence - have, "probe: purse filled")
    return gold(cid)


def energy(cid):
    return (needs.read(conn, cid, now_abs()) or {}).get("energy")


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


def plant_house(town, sid, name, rooms=True):
    from db import generate_on_demand as gd
    from db import poi_generator as pg
    from db import venues
    if q_one("MATCH (s:LocationNode {id: $s}) RETURN s.id", {"s": sid}):
        return sid
    blob = {"charter_category": "Function", "charter_subcategory": "Inn",
            "parent_settlement_id": town, "local_x": 50.0, "local_y": 50.0, "angle": 0.0,
            "venue_kind": "coaching_inn", "venue_grade": "coaching_inn",
            "sign_name": venues.sign_name(sid)}
    nodes = [{"id": sid, "name": name, "type": "Structure", "x": 5.0, "y": 5.0,
              "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 15.0,
              "height": 20.0, "z_level": 0, "blob": blob}]
    edges = [{"type": "CONTAINS", "from": town, "to": sid}]
    if rooms:
        pg.generate_house_interior(nodes, edges, sid, "Inn", 50.0, 50.0, 15.0, 20.0, 0.0,
                                   0.0, town, venue_kind="coaching_inn")
    gd._insert_nodes_edges(conn, nodes, edges)
    return sid


# ---- the OLD castle answers, verbatim from idle_engine before B3 ------------
def old_drink(fort_id, my_room):
    if my_room:
        r_row = q_one("MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": my_room})
        if r_row and r_row[0]:
            r_name = str(r_row[0]).lower()
            if any(k in r_name for k in ("tavern", "inn", "great hall", "kitchen")):
                return my_room
    row = q_one(
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) "
        "WHERE b.type = 'Structure' AND rm.type = 'Room' "
        "  AND (lower(rm.name) CONTAINS 'tavern' OR lower(rm.name) CONTAINS 'inn' "
        "       OR lower(rm.name) CONTAINS 'great hall' OR lower(rm.name) CONTAINS 'kitchen') "
        "RETURN rm.id, rm.name "
        "ORDER BY rm.name, rm.id LIMIT 1",
        {"fid": fort_id})
    return row[0] if row else None


def old_eat(fort_id, my_room):
    if my_room:
        r_row = q_one("MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": my_room})
        if r_row and r_row[0]:
            r_name = str(r_row[0]).lower()
            if any(k in r_name for k in ("kitchen", "great hall", "pantry", "buttery")):
                return my_room
    row = q_one(
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->"
        "(b:LocationNode)-[:CONTAINS]->(rm:LocationNode) "
        "WHERE b.type = 'Structure' AND rm.type = 'Room' "
        "  AND (lower(rm.name) CONTAINS 'kitchen' "
        "       OR lower(rm.name) CONTAINS 'great hall' "
        "       OR lower(rm.name) CONTAINS 'pantry' "
        "       OR lower(rm.name) CONTAINS 'buttery') "
        "RETURN rm.id, rm.name "
        "ORDER BY rm.name, rm.id LIMIT 1",
        {"fid": fort_id})
    return row[0] if row else None


def old_bed(cid):
    bed = q_one("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                "(r:LocationNode) RETURN r.id, r.name "
                "ORDER BY r.id LIMIT 1", {"id": cid})
    return bed[0] if bed else None


def town_rooms(town):
    """Every place of the town a soul may be sent: the street and the rooms of
    its structures."""
    out = {town}
    for (rid,) in q_rows("MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode)"
                         "-[:CONTAINS]->(r:LocationNode) WHERE s.type = 'Structure' "
                         "AND r.type = 'Room' RETURN r.id", {"t": town}):
        out.add(rid)
    return out


def struct_of(room):
    r = q_one("MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
              "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1", {"r": room})
    return r[0] if r else None


def run():
    main.ai_client = None
    pid = lieges.player_id(conn)
    check("substrate: a living player", bool(pid))
    home_fort = move_engine._home_fort(pid)
    check("substrate: the lord's home fort", bool(home_fort), str(home_fort))
    if not (pid and home_fort):
        return finish()
    tick_engine._save_journeys([])
    set_time(15 * 60)          # 15:00: no meal hour, the town gathers by day
    today = q_one("MATCH (g:GameState) RETURN g.current_date")[0]
    day_key = today.isoformat()

    # ======== F1: the fort's answers are today's rooms ======================
    keep_roster = de._load_roster(conn, home_fort)
    by_cid = {m["cid"]: m for m in keep_roster}
    food_room = old_eat(home_fort, None)
    drink_room = old_drink(home_fort, None)
    checked = 0
    full_skipped = 0
    mismatch = []
    for m in keep_roster[:12]:
        c = m["cid"]
        stood = L.get(c)
        for place in ([stood] if stood else []) + [x for x in (food_room, drink_room) if x]:
            L[c] = place
            ctx = {"locations": L, "now_min": now_abs()}
            got = {n: vr.venue_for(conn, c, n, home_fort, ctx) for n in vr.NEEDS}
            co = ie._company_room(conn, home_fort, c, L, now_abs())
            want = {"eat": old_eat(home_fort, place), "drink": old_drink(home_fort, place),
                    "sleep": old_bed(c), "company": co[0] if co else None, "work": None}
            # THE HALL-OVERFLOW FIX (2026-11-15, bug 20261109-195209): a soul
            # no longer starts a walk into a room already at its cap; she takes
            # the next matching room, or stays. Where today's room is full FOR
            # HER (and she is not already in it), the old answer is no longer
            # the law - that need is left out of the comparison and counted.
            import tick_engine as _te_f1
            for _need in ("eat", "drink"):
                _w = want.get(_need)
                if (_w and _w != place and _te_f1.room_is_full_for(
                        conn, home_fort, c, _w, L, now_abs())):
                    want.pop(_need, None)
                    got.pop(_need, None)
                    full_skipped += 1
            checked += 1
            if got != want:
                mismatch.append((c, place, got, want))
        if stood:
            L[c] = stood
        else:
            L.pop(c, None)
    check("F1 the fort's answers equal the old room words, bed and hall, for every soul "
          "and place tried", checked > 0 and not mismatch, f"{checked} tried; {mismatch[:2]}")
    print(f"[probe] F1: {full_skipped} need(s) left out because today's room is full "
          "for that soul")
    print(f"[probe] F1: {checked} (soul, place) pairs compared; food room {food_room}, "
          f"drink room {drink_room}")
    # ...and the castle's eat turn still walks to the old answer
    import tick_engine as _te_walk
    walker = None
    for m in keep_roster:
        mc = m["cid"]
        r = L.get(mc)
        target_eat = old_eat(home_fort, r) if r else None
        if (r and target_eat not in (None, r)
                and ie._first_step(conn, r, target_eat) is not None
                and not _te_walk.room_is_full_for(conn, home_fort, mc, target_eat, L, now_abs())
                and not ie._stays_last_at_post(conn, home_fort, mc, m, target_eat, now_abs())
                and ie._goto_refusal(conn, mc, m.get("name") or "", target_eat, L, now_abs()) is None):
            walker = m
            break
    check("F1 substrate: a castle soul free to walk to the food room", walker is not None)
    if walker:
        wc = walker["cid"]
        ie._notes.pop(wc, None)
        ctx = ie._snapshot_context(conn, home_fort, walker, keep_roster, L, pid, now_abs())
        with captured():
            a = ie._execute(conn, home_fort, ctx, decision("eat"), L, pid, [])
        g = (ie._notes.get(wc) or {}).get("goto") or {}
        check("F1 the castle's eat turn walks to the same kitchen-or-hall as before, with "
              "no town mark", a == "eat:walk" and g.get("dest") == old_eat(home_fort, L[wc])
              and not g.get("town") and not g.get("pay"), f"{a} {g}")
        ie._notes.pop(wc, None)

    # ======== the town and its cast =========================================
    anchored = [r[0] for r in q_rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character)-[:SLEEPS_AT]->(:LocationNode) "
        "WHERE s.type = 'Structure' AND NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "RETURN DISTINCT c.id ORDER BY c.id", {"f": home_fort})]
    grown = [c for c in anchored if c in by_cid
             and (by_cid[c].get("dob") and (today.year - by_cid[c]["dob"].year) >= 18)
             and not ie._is_asleep(by_cid[c], 15, day_key)]
    county = q_one("MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                   "RETURN c.id ORDER BY c.id LIMIT 1", {"f": home_fort})
    town = q_one("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                 "WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1",
                 {"c": county[0]}) if county else None
    town = town or q_one("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                         "RETURN s.id ORDER BY s.id LIMIT 1")
    town = town[0] if town else None
    check("substrate: a Settlement and a grown household soul to ride with him",
          bool(town) and len(grown) >= 1, f"{town} {len(grown)}")
    if not town or not grown:
        return finish()
    strangers = []
    for cid, dob in q_rows(
            "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN c.id, c.dob ORDER BY c.id"):
        if cid in by_cid or cid in grown or not dob or (today.year - dob.year) < 18:
            continue
        if vr._home_struct(conn, cid, town):
            continue            # a hearth of her own here would answer first
        strangers.append(cid)
        if len(strangers) >= 2:
            break
    check("substrate: two written strangers with no home in the town", len(strangers) == 2,
          str(strangers))
    if len(strangers) < 2:
        return finish()
    eater, sleeper = strangers
    comp = grown[0]
    plant_house(town, INN_ID, "Probe B3 Inn")
    board = vr.board_room(conn, INN_ID)
    check("substrate: the planted inn has a board room", bool(board), str(board))
    rooms_here = town_rooms(town)
    houses = vr._venue_houses(conn, town)
    boards = {vr.board_room(conn, h) for h in houses} - {None}
    print(f"[probe] town {town}; houses {houses}; boards {sorted(boards)}; eater {eater}; "
          f"sleeper {sleeper}; companion {comp}")

    # the lord in the street of the town, the eater beside him, hungry
    ie._notes.pop(eater, None)
    L[pid] = town
    L[eater] = town
    main.active_parley_members.clear()
    if npc_scene.live():
        npc_scene.close("probe: a clean slate")
    needs.activate(conn, eater, now_abs())
    needs.set_level(conn, eater, now_abs(), hunger=30)
    familiarity.note_conversation(conn, [pid, eater], 5, now_min=now_abs())

    def town_turn(who, dec, company=frozenset()):
        roster = de._load_settlement_roster(conn, town, L, pid)
        if who not in {m["cid"] for m in roster}:
            roster = roster + [{**(roster[0] if roster else {}), "cid": who,
                                "name": who, "is_placeholder": False}]
        rids = {m["cid"] for m in roster}
        ie._town.update(sid=town, roster=roster, company=company, active=True)
        ie._note(who).pop("next_after", None)
        try:
            with ie._PUMP_LOCK, captured() as buf:
                member = next(m for m in roster if m["cid"] == who)
                ctx = ie._town_ctx(
                    ie._snapshot_context(conn, town, member, roster, L, pid, now_abs()),
                    town, company, rids, L, pid, conn=conn)
                applied = ie._execute_town(conn, town, ctx, dec, L, pid, [])
            return applied, buf.getvalue(), roster
        finally:
            ie._town["active"] = False

    def walk_on(who, roster, limit=12):
        """Advance the feet a minute at a time until her walk ends."""
        t0 = now_abs()
        trail = []
        for k in range(1, limit + 1):
            if not (ie._notes.get(who) or {}).get("goto"):
                break
            set_time((t0 + k) % 1440)
            with captured():
                ie._advance_gotos(conn, town, L, roster, pid, [], now_abs())
            trail.append(L.get(who))
        return trail

    # ======== T2 (first, while the purse is empty): no coin, no tavern ======
    set_gold(eater, 0)
    needs.set_level(conn, eater, now_abs(), energy=40)
    e0, g0 = energy(eater), gold(eater)
    a, log, _r = town_turn(eater, decision("eat"))
    check("T2 with no coin she does not eat at the tavern: a brood by demotion, logged "
          "with the town's own reason", a == "brood" and "brood by demotion - eat" in log
          and "castle room" not in log, f"{a} {log[-300:]}")
    check("T2 ...no walk, no bread, no coin, she stands where she stood",
          not (ie._notes.get(eater) or {}).get("goto") and L.get(eater) == town
          and energy(eater) == e0 and gold(eater) == g0,
          f"goto={(ie._notes.get(eater) or {}).get('goto')} at={L.get(eater)} "
          f"e={e0}->{energy(eater)}")
    a, log, _r = town_turn(eater, decision("seek_drink"))
    check("T2 ...nor a cup there: seek_drink broods by demotion",
          a == "brood" and "brood by demotion - seek_drink" in log, f"{a} {log[-200:]}")

    # ======== T1: a hungry soul in the street walks to the tavern ============
    pottage = {h: venue_menu.unit_price(conn, h, "pottage") for h in houses}
    set_gold(eater, max(pottage.values() or [1]) * 6)
    want_room = vr.venue_for(conn, eater, "eat", town,
                             {"locations": L, "now_min": now_abs()})
    check("T1 the resolver sends her to a board of the town's", want_room in boards,
          f"{want_room} not in {sorted(boards)}")

    class CountConn:
        def __init__(self, c):
            self._c, self.n = c, 0

        def execute(self, q, p=None):
            self.n += 1
            return self._c.execute(q, p) if p is not None else self._c.execute(q)

        def __getattr__(self, a):
            return getattr(self._c, a)

    for need in vr.NEEDS:
        cc = CountConn(conn)
        vr.venue_for(cc, eater, need, town, {"locations": L, "now_min": now_abs()})
        print(f"[probe] measure: venue_for({need}) in the town cost {cc.n} queries "
              f"({len(houses)} houses)")
    cc = CountConn(conn)
    vr.venue_for(cc, by_cid and keep_roster[0]["cid"], "eat", home_fort,
                 {"locations": L, "now_min": now_abs()})
    print(f"[probe] measure: venue_for(eat) in the fort cost {cc.n} queries")
    house = struct_of(want_room) if want_room else None
    if house:
        lodging._open_shop(conn, house)    # the till seeded first, then measured
    keeper = lodging.keeper_of(conn, house) if house else None
    # M1 vitals (2026-12-07): hunger retired; needs.eat lifts energy (+EAT_ENERGY) & stamps last_meal_min.
    needs.set_level(conn, eater, now_abs(), energy=40)
    g1, e1 = gold(eater), energy(eater)
    t1 = purse.balance(conn, (purse.TILL, house)) if house else 0
    k1 = gold(keeper) if keeper else 0
    a, log, roster = town_turn(eater, decision("eat"))
    G = dict((ie._notes.get(eater) or {}).get("goto") or {})
    check("T1 a hungry soul in the street WALKS to the tavern (eat:walk), the walk the "
          "town's, the house's price to pay on arrival",
          a == "eat:walk" and G.get("dest") == want_room and G.get("town") == town
          and G.get("pay") == "pottage" and G.get("purpose") == "eat",
          f"{a} {G} {log[-300:]}")
    check("T1 ...never bread on the cobbles: she has not eaten yet, nor paid",
          energy(eater) == e1 and gold(eater) == g1 and L.get(eater) == town,
          f"e={e1}->{energy(eater)} g={g1}->{gold(eater)}")
    trail = walk_on(eater, roster)
    price = pottage.get(house, 0)
    t2 = purse.balance(conn, (purse.TILL, house)) if house else 0
    k2 = gold(keeper) if keeper else 0
    check("T1 she crossed the town by its hop and arrived at the board",
          L.get(eater) == want_room and not (ie._notes.get(eater) or {}).get("goto")
          and all(p in rooms_here for p in trail), f"trail={trail}")
    check("T1 ...and ate there (energy lifted)", (energy(eater) or 0) > (e1 or 0),
          f"{e1}->{energy(eater)}")
    check("T1 ...exactly the house's price left her purse, and went to the house "
          "(its till, or its keeper's purse)",
          price > 0 and g1 - gold(eater) == price and (t2 - t1) + (k2 - k1) == price,
          f"price={price} purse {g1}->{gold(eater)} till {t1}->{t2} keeper {k1}->{k2}")
    check("T1 ...the meal is stamped (the town's board does not feed her again at once)",
          int((q_one("MATCH (c:Character {id: $c}) RETURN coalesce(c.last_meal_min, 0)",
                     {"c": eater}) or [0])[0]) >= now_abs() - 5)
    # a thirsty one walks for a cup the same way
    L[eater] = town
    ie._notes.pop(eater, None)
    g3 = gold(eater)
    a, log, roster = town_turn(eater, decision("seek_drink"))
    G = dict((ie._notes.get(eater) or {}).get("goto") or {})
    check("T1 a thirsty soul in the street walks to a board for a cup (seek_drink:walk)",
          a == "seek_drink:walk" and G.get("dest") in boards and G.get("pay") == "ale_cup",
          f"{a} {G}")
    walk_on(eater, roster)
    ale = venue_menu.unit_price(conn, struct_of(G.get("dest")) or INN_ID, "ale_cup")
    check("T1 ...and pays the house's cup there", g3 - gold(eater) == ale and ale > 0,
          f"{g3}->{gold(eater)} ale={ale}")

    # ======== T3: nobody is sent to a building the town lacks ===============
    stray = []
    for who in (eater, sleeper, comp):
        for where in (town, board):
            L[who] = where
            for need in vr.NEEDS:
                got = vr.venue_for(conn, who, need, town, {"locations": L, "now_min": now_abs()})
                if got is not None and got not in rooms_here:
                    stray.append((who, where, need, got))
    L[eater] = town
    check("T3 every answer in the town is the street or a room of one of its structures",
          not stray, str(stray[:3]))
    plant_house(town, BARE_ID, "Probe B3 Bare House", rooms=False)
    o_vh = vr._venue_houses
    try:
        vr._venue_houses = lambda *a, **k: [BARE_ID]
        got = vr.venue_for(conn, eater, "eat", town, {"locations": L, "now_min": now_abs()})
        check("T3 a house with no rooms raised is no answer (eat)", got is None, str(got))
        vr._venue_houses = lambda *a, **k: []
        o_mh = vr._market_houses
        vr._market_houses = lambda *a, **k: []
        try:
            got = {n: vr.venue_for(conn, eater, n, town, {"locations": {eater: town}})
                   for n in ("eat", "drink", "company")}
            check("T3 with no house at all: nowhere to eat, drink or gather", not any(got.values()),
                  str(got))
        finally:
            vr._market_houses = o_mh
    finally:
        vr._venue_houses = o_vh

    # ======== T4: a bed of hers in the town ================================
    bed = next((r for r, _n in vr._rooms_of(conn, INN_ID) if r != board), None)
    if bed:
        conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                     "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": sleeper, "r": bed})
        ie._notes.pop(sleeper, None)
        L[sleeper] = town
        needs.activate(conn, sleeper, now_abs())
        got = vr.venue_for(conn, sleeper, "sleep", town, {"locations": L, "now_min": now_abs()})
        a, log, roster = town_turn(sleeper, decision("rest"))
        G = dict((ie._notes.get(sleeper) or {}).get("goto") or {})
        check("T4 her bed in the town is the answer, and rest walks her to it",
              got == bed and a == "rest:walk" and G.get("dest") == bed and G.get("town") == town,
              f"got={got} bed={bed} {a} {G}")
        walk_on(sleeper, roster)
        check("T4 ...and she lies down in it", L.get(sleeper) == bed, str(L.get(sleeper)))

    # ======== T5: the companion's tail survives her walk ====================
    ie._notes.pop(comp, None)
    arrive(journey(pid, home_fort, town, [comp], "b3_out"))
    tail0 = dict((ie._notes.get(comp) or {}).get("follow") or {})
    check("T5 substrate: she rode in at his heels (the company's tail)",
          bool(tail0.get("is_player"))
          and int(tail0.get("max_min") or 0) == journey_runtime.COMPANY_AWAY_FOLLOW_MIN,
          str(tail0))
    L[pid] = town
    L[comp] = town
    set_gold(comp, max(pottage.values() or [1]) * 6)
    needs.activate(conn, comp, now_abs())
    needs.set_level(conn, comp, now_abs(), energy=40)
    conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = 0", {"c": comp})
    familiarity.note_conversation(conn, [pid, comp], 5, now_min=now_abs())
    company = frozenset({comp})
    a, log, roster = town_turn(comp, decision("eat"), company=company)
    n = ie._notes.get(comp) or {}
    G = dict(n.get("goto") or {})
    check("T5 the companion sets out for the tavern on her own coin (eat:walk)",
          a == "eat:walk" and G.get("dest") in boards, f"{a} {G} {log[-300:]}")
    check("T5 ...and the company's tail is PARKED, not lost (town_tail)",
          not n.get("follow") and (n.get("town_tail") or {}).get("is_player")
          and n.get("town_tail_goto"), f"follow={n.get('follow')} tt={n.get('town_tail')}")
    # the lord walks on into a shop meanwhile
    shop = None
    for (sid_,) in q_rows("MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode) "
                          "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id", {"t": town}):
        if sid_ in (INN_ID, BARE_ID, struct_of(G.get("dest"))):
            continue
        r = vr._door_room(conn, sid_)
        if r:
            shop = r
            break
    if not shop:
        from db.generate_on_demand import materialize_single_lot
        for idx in range(12):
            try:
                materialize_single_lot(conn, town, idx)
            except Exception as exc:
                print(f"[probe] lot {idx} skipped: {exc}")
                continue
            for (sid_,) in q_rows("MATCH (t:LocationNode {id: $t})-[:CONTAINS]->"
                                  "(s:LocationNode) WHERE s.type = 'Structure' "
                                  "RETURN s.id ORDER BY s.id", {"t": town}):
                if sid_ not in (INN_ID, BARE_ID, struct_of(G.get("dest"))):
                    shop = vr._door_room(conn, sid_)
                    if shop:
                        break
            if shop:
                break
    check("substrate: a shop in the town for the lord to walk into", bool(shop))
    if not shop:
        return finish()
    L[pid] = shop
    trail = walk_on(comp, roster)
    check("T5 she reached the tavern while he was in the shop - never placed beside him",
          L.get(comp) == G.get("dest") and shop not in trail, f"trail={trail}")
    check("T5 ...and ate there (energy lifted, meal stamped)",
          (energy(comp) or 0) > 40
          and int((q_one("MATCH (c:Character {id: $c}) RETURN coalesce(c.last_meal_min, 0)",
                         {"c": comp}) or [0])[0]) >= now_abs() - 5,
          f"energy={energy(comp)}")
    wait_until = int((ie._notes.get(comp) or {}).get("next_after") or 0)
    o_u = ie._decide_understudy
    ie._decide_understudy = lambda ctx: decision("brood")
    try:
        def pump_at(minute_abs):
            set_time(minute_abs % 1440)
            conductor.reset()
            ie._llm_inflight["cid"] = None
            r_ = de._load_settlement_roster(conn, town, L, pid)
            with captured() as buf:
                ie.pump_town(conn, town, L, r_, pid, [], None)
            return r_, buf.getvalue()

        _r, _log = pump_at(now_abs() + 1)
        n = ie._notes.get(comp) or {}
        check("T5 while she is at her bowl the tail waits (not given back yet)",
              wait_until > now_abs() and not n.get("follow") and n.get("town_tail"),
              f"wait={wait_until} now={now_abs()} follow={n.get('follow')}")
        r_, _log = pump_at(wait_until + 1)
        n = ie._notes.get(comp) or {}
        f = n.get("follow") or {}
        check("T5 done there, the company's tail is given back (on the lord, the company's "
              "own max)", f.get("is_player")
              and int(f.get("max_min") or 0) == journey_runtime.COMPANY_AWAY_FOLLOW_MIN
              and not n.get("town_tail") and not n.get("town_tail_goto"),
              f"follow={f} tt={n.get('town_tail')}")
        t0 = now_abs()
        steps = []
        for k in range(1, 15):
            if L.get(comp) == L.get(pid):
                break
            set_time((t0 + k) % 1440)
            with captured():
                ie._advance_follows(conn, town, L, r_, pid, [], now_abs())
            steps.append(L.get(comp))
        check("T5 ...and she rejoins him in the shop by the tail's own feet",
              L.get(comp) == shop and all(p in rooms_here for p in steps),
              f"steps={steps} lord={L.get(pid)}")
    finally:
        ie._decide_understudy = o_u

    fixes(pid, town, board, shop, eater, sleeper, comp, houses, town_turn, walk_on,
          pump_at, o_u)
    tick_engine._save_journeys([])
    return finish()


def fixes(pid, town, board, shop, eater, sleeper, comp, houses, town_turn, walk_on,
          pump_at, o_u):
    """FIXES-1 F1 (the wave-1 diff reviews of B3): each check fails without its fix."""
    set_time(15 * 60)
    main.active_parley_members.clear()

    # ======== U1: a company walk finds the people the resolver counted ======
    # A taproom full of thin patrons, the lord in a shop: the resolver sends
    # her to the board, and arrived she keeps company (before: the arrival
    # read only the roster - the lord's building's written souls - and wrote
    # "none was there", and she walked on to the next venue).
    stashed_u1 = {c: r for c, r in list(L.items()) if r == town and c not in (eater, pid)}
    for c in stashed_u1:
        L.pop(c, None)
    saved_seen_u1 = ie._last_seen.pop(eater, None)
    thin = [f"probe_f1_thin_{k}" for k in range(5)]
    L[pid] = shop
    L[eater] = town
    for t in thin:
        L[t] = board
    ie._notes.pop(eater, None)
    needs.set_level(conn, eater, now_abs(), hunger=90)
    try:
        dest = vr.venue_for(conn, eater, "company", town,
                            {"locations": L, "now_min": now_abs()})
        check("U1 substrate: the resolver sends a lonely soul to the busy board",
              dest == board, f"{dest} board={board}")
        present = vr.company_at(eater, L, (board,)).get(board) or []
        check("U1 company_at counts the thin patrons there (the one rule)",
              set(thin) <= set(present), f"{len(present)} of {len(thin)}")
        a, log, roster = town_turn(eater, decision("seek_company"))
        G = dict((ie._notes.get(eater) or {}).get("goto") or {})
        check("U1 she sets out for the board to find company (a town walk)",
              a == "seek_company:walk" and G.get("dest") == board
              and G.get("town") == town and G.get("purpose") == "company",
              f"{a} {G} {log[-300:]}")
        with captured() as buf:
            walk_on(eater, roster)
        n = ie._notes.get(eater) or {}
        check("U1 ...and arrived she KEEPS COMPANY there: no 'none was there', no origin "
              "avoided, a stay to sit out (not sent straight on to the next venue)",
              L.get(eater) == board and not n.get("goto") and not n.get("company_avoid")
              and int(n.get("next_after") or 0) > now_abs() + 5,
              f"at={L.get(eater)} n={ {k: n.get(k) for k in ('company_avoid', 'next_after', 'urge')} } "
              f"now={now_abs()} {buf.getvalue()[-300:]}")
    finally:
        for t in thin:
            L.pop(t, None)
        L.update(stashed_u1)
        if saved_seen_u1 is not None:
            ie._last_seen[eater] = saved_seen_u1
        ie._notes.pop(eater, None)
        L[eater] = town

    # ======== U2: a written townsperson who walked to the board stays there ==
    venue_set = set(houses)
    heads = {r[0] for r in q_rows("MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $s}) "
                                  "RETURN c.id", {"s": town})}
    today = q_one("MATCH (g:GameState) RETURN g.current_date")[0]
    resident = None
    # A town with no written resident on this world is given one: the eater
    # moves into the shop the lord stands in (her LOCATED_IN home, as a
    # townsman's) - the rota's own residents query then finds her.
    shop_house = struct_of(shop)
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"c": eater})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                 "CREATE (c)-[:LOCATED_IN]->(s)", {"c": eater, "s": shop_house})
    for cid, b_id, dob in q_rows(
            "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            "WHERE b.type = 'Structure' AND coalesce(c.is_placeholder, false) = false "
            "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
            "RETURN c.id, b.id, c.dob ORDER BY c.id", {"sid": town}):
        if cid in (sleeper, comp) or cid in heads or b_id in venue_set:
            continue
        if not dob or (today.year - dob.year) < 18:
            continue
        if not vr._rooms_of(conn, b_id):
            continue
        # the rota must want her OUT of the board at this hour (the control):
        # stood there with no hold, one pass of the town's rota moves her
        ie._notes.pop(cid, None)
        L[cid] = board
        with captured():
            tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False,
                                       ambience=False, lanes_timeout_s=None)
        g_ctl = (ie._notes.get(cid) or {}).get("goto")
        moved = L.get(cid) != board or bool(g_ctl)
        print(f"[probe] U2 control {cid} (home {b_id}): at={L.get(cid)} goto={g_ctl}")
        ie._notes.pop(cid, None)
        if moved:
            resident = cid
            break
    check("U2 substrate: a written resident of the town the rota takes out of the board "
          "when she merely stands there (the control)", bool(resident))
    if resident:
        L[resident] = town
        ie._notes.pop(resident, None)
        set_gold(resident, max(venue_menu.unit_price(conn, h, "pottage") for h in houses) * 6)
        needs.activate(conn, resident, now_abs())
        needs.set_level(conn, resident, now_abs(), hunger=30)
        a, log, roster = town_turn(resident, decision("eat"))
        G = dict((ie._notes.get(resident) or {}).get("goto") or {})
        dest = G.get("dest")
        check("U2 the hungry townswoman walks to a board (eat:walk)",
              a == "eat:walk" and G.get("town") == town and dest, f"{a} {G} {log[-300:]}")
        walk_on(resident, roster)
        wait = int((ie._notes.get(resident) or {}).get("next_after") or 0)
        check("U2 ...arrives and sits to her bowl (a stay to wait out)",
              L.get(resident) == dest and wait > now_abs(), f"at={L.get(resident)} "
              f"wait={wait} now={now_abs()}")
        with captured():
            tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False,
                                       ambience=False, lanes_timeout_s=None)
        g2 = (ie._notes.get(resident) or {}).get("goto")
        check("U2 the town's rota does NOT pull her out the minute after she sat down",
              L.get(resident) == dest and not g2, f"at={L.get(resident)} goto={g2}")
        set_time((wait + 1) % 1440)
        with captured():
            tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False,
                                       ambience=False, lanes_timeout_s=None)
        g3 = (ie._notes.get(resident) or {}).get("goto")
        check("U2 ...and once her bowl is done the rota takes her back as before",
              (L.get(resident) != dest or bool(g3))
              and not (ie._notes.get(resident) or {}).get("venue_hold"),
              f"at={L.get(resident)} goto={g3}")
        ie._notes.pop(resident, None)
        set_time(15 * 60)

    # ======== U5: the venue hold is stamped only for a soul who PAID, and ends ===
    # (second review B6): she set out with coin and could not pay on arrival -
    # she is not held at the board; and a town walk of any purpose leaves a
    # next_after beyond now, so the hold has an end.
    ie._notes.pop(eater, None)
    L[eater] = town
    L[pid] = shop
    needs.activate(conn, eater, now_abs())
    needs.set_level(conn, eater, now_abs(), hunger=30)
    set_gold(eater, max(venue_menu.unit_price(conn, h, "pottage") for h in houses) * 6)
    a5, log5, roster5 = town_turn(eater, decision("eat"))
    G5 = dict((ie._notes.get(eater) or {}).get("goto") or {})
    check("U5 substrate: she sets out for a board with coin (eat:walk, a pay key)",
          a5 == "eat:walk" and G5.get("town") == town and G5.get("pay"), f"{a5} {G5} {log5[-200:]}")
    set_gold(eater, 0)           # the purse is spent on the way
    walk_on(eater, roster5)
    n5 = ie._notes.get(eater) or {}
    check("U5 arrived and unable to pay she is NOT held at the board (no venue_hold, walk ended)",
          not n5.get("venue_hold") and not n5.get("goto"), f"{ {k: n5.get(k) for k in ('venue_hold', 'goto')} }")
    ie._notes.pop(eater, None)
    L[eater] = town
    with captured():
        r5 = ie._begin_goto(conn, town, eater, "eater", board, "the board", L,
                            now_abs(), town_sid=town)
    ie._notes[eater]["goto"]["purpose"] = "probe_unlisted_venue"
    walk_on(eater, roster5)
    n6 = ie._notes.get(eater) or {}
    check("U5 a town walk of a purpose with no stay of its own still leaves a hold with an end "
          "(next_after beyond now; venue_held names her)",
          L.get(eater) == board and int(n6.get("next_after") or 0) > now_abs()
          and eater in ie.venue_held(L, now_abs(), town),
          f"{r5} at={L.get(eater)} next_after={n6.get('next_after')} now={now_abs()} hold={n6.get('venue_hold')}")
    ie._notes.pop(eater, None)
    L[eater] = town

    # ======== U3: her own hearth is free; a visiting merchant pays ==========
    # The sleeper has her bed in the planted inn (T4): its board is her own
    # house's - the tapster, the live-in servant.
    set_gold(sleeper, 0)
    g0 = gold(sleeper)
    with captured():
        paid = ie._town_venue_paid(conn, sleeper, "probe sleeper", board, "pottage", L)
    check("U3 a soul who lives at the inn eats at its board free, purse empty or not",
          vr.own_hearth(conn, sleeper, board) and paid is True and gold(sleeper) == g0,
          f"own={vr.own_hearth(conn, sleeper, board)} paid={paid} {g0}->{gold(sleeper)}")
    set_gold(eater, 0)
    with captured():
        paid_e = ie._town_venue_paid(conn, eater, "probe eater", board, "pottage", L)
    check("U3 ...a stranger at the same board still cannot eat on an empty purse",
          paid_e is False and not vr.own_hearth(conn, eater, board), str(paid_e))
    # a VISITING merchant lodged at the inn (merchant_stay.begin re-anchors his
    # LOCATED_IN there): a guest, never a hearth of his own
    from db import merchant_stay
    roles = list((q_one("MATCH (c:Character {id: $c}) RETURN c.roles",
                        {"c": sleeper}) or [[]])[0] or [])
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
                 {"c": sleeper})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"c": sleeper})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                 "CREATE (c)-[:LOCATED_IN]->(s)", {"c": sleeper, "s": INN_ID})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                 {"c": sleeper, "r": roles + [merchant_stay.ROLE]})
    set_time(12 * 60)            # a meal hour: a hearth of his own would answer
    L[sleeper] = town
    got = vr.venue_for(conn, sleeper, "eat", town, {"locations": L, "now_min": now_abs()})
    with captured():
        paid_m = ie._town_venue_paid(conn, sleeper, "probe merchant", board, "pottage", L)
    check("U3 a visiting merchant lodged at the inn has no free hearth there: broke at a "
          "meal hour he has nowhere to eat, and its board bills him",
          got is None and paid_m is False and not vr.own_hearth(conn, sleeper, board),
          f"venue={got} paid={paid_m}")
    check("U3 ...while his work there stands (the inn is still where he lodges)",
          vr._home_struct(conn, sleeper, town) == INN_ID,
          str(vr._home_struct(conn, sleeper, town)))
    set_time(15 * 60)

    # ======== U4: "stop following" sticks while her tail is parked =========
    ie._decide_understudy = lambda ctx: decision("brood")
    try:
        def park(label):
            """She is at the lord's heels in the street; she sets out for a cup."""
            ie._notes.pop(comp, None)
            L[pid] = town
            L[comp] = town
            tail = {"t_cid": pid, "t_name": "The Lord", "is_player": True,
                    "started_min": now_abs(), "last_step_min": now_abs(),
                    "max_min": journey_runtime.COMPANY_AWAY_FOLLOW_MIN,
                    "stalls": 0, "on_lost": "seek", "reason": "company"}
            ie._note(comp)["follow"] = dict(tail)
            set_gold(comp, 500)
            a, log, roster = town_turn(comp, decision("seek_drink"),
                                       company=frozenset({comp}))
            n = ie._notes.get(comp) or {}
            check(f"U4 substrate ({label}): she sets out for a cup, her tail parked",
                  a == "seek_drink:walk" and (n.get("town_tail") or {}).get("is_player"),
                  f"{a} follow={n.get('follow')} tt={n.get('town_tail')} {log[-200:]}")
            L[pid] = shop
            walk_on(comp, roster)
            return int((ie._notes.get(comp) or {}).get("next_after") or 0)

        wait = park("release")
        check("U4 while parked she is not at his heels (the live readers)",
              comp not in ie.player_tails() and comp in ie.player_tails(parked=True))
        with captured():
            rel = main.follow_release(comp)
        n = ie._notes.get(comp) or {}
        check("U4 /api/follow/release finds her parked tail and ends it",
              (rel or {}).get("released") is True and not n.get("town_tail")
              and not n.get("town_tail_goto"), f"{rel} tt={n.get('town_tail')}")
        pump_at(max(wait, int(n.get("next_after") or 0)) + 1)
        n = ie._notes.get(comp) or {}
        check("U4 ...and her bowl done she is NOT put back at his heels",
              not (n.get("follow") or {}).get("is_player") and not n.get("town_tail"),
              f"follow={n.get('follow')}")
        set_time(15 * 60)

        park("follow off")
        with captured():
            ie._end_follow(conn, comp, now_abs(), note="I was bidden to stay behind; so I did.")
        n = ie._notes.get(comp) or {}
        check("U4 [follow off] (_end_follow) while parked drops the parked tail",
              not n.get("town_tail") and not n.get("town_tail_goto"), str(n.get("town_tail")))
        set_time(15 * 60)

        # a release on another thread WHILE her turn executes: never parked
        ie._notes.pop(comp, None)
        L[pid] = town
        L[comp] = town
        ie._note(comp)["follow"] = {"t_cid": pid, "t_name": "The Lord", "is_player": True,
                                    "started_min": now_abs(), "last_step_min": now_abs(),
                                    "max_min": journey_runtime.COMPANY_AWAY_FOLLOW_MIN,
                                    "stalls": 0, "on_lost": "seek", "reason": "company"}
        o_ex = ie._execute

        def racing(conn_, sid_, ctx_, dec_, *a, **k):
            ie._end_follow(conn_, comp, now_abs(), note="probe: released mid-turn")
            return o_ex(conn_, sid_, ctx_, dec_, *a, **k)

        ie._execute = racing
        try:
            a, log, roster = town_turn(comp, decision("seek_drink"),
                                       company=frozenset({comp}))
        finally:
            ie._execute = o_ex
        n = ie._notes.get(comp) or {}
        check("U4 a tail ended during her turn is never parked by it",
              not n.get("town_tail") and not (n.get("follow") or {}).get("is_player"),
              f"{a} tt={n.get('town_tail')} follow={n.get('follow')} {log[-200:]}")
        ie._notes.pop(comp, None)
    finally:
        ie._decide_understudy = o_u


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    run()
