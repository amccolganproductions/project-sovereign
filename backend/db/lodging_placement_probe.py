"""Lodging placement probe (inn-arrival epic, W1): who sleeps where at an inn.

db/lodging.py (member_kinds, default_placement, place_company, rent_at_counter's
`placement`, party_view, room_context) and the way a journey halt books.

P1  defaults by kind: servants and guards in the Common Loft, the spouse in the
    lord's own room, kin / companions of rank / knights in the cheapest free
    chambers two to a chamber in rank order
P2  a lover he travels with shares his room only when no spouse rides with him
P3  no free chamber -> the loft; a free head in the lord's room is used before
    the loft
P4  the counter, no placement: the company is placed by rank, the price is the
    rooms booked (a chamber per room, a loft bed per head)
P5  a placement moves a member and the price is the DELTA; the same placement
    again charges nothing; emptying a chamber drops its booking and refunds
    nothing
P6  every failure leaves the ledger exactly as it was: purse short 402, a room
    held by someone else 409, an unknown room 422, three in a chamber 422, a
    soul not of his company 422
P7  RENTER vs OCCUPANT: a sister in a chamber he pays for is not his room
P8  a journey halt (lodge_party_at_halt) places by the same rule
P10 the planner / dusk quote (stop_view, vignette_view) equals what the halt books
P9  the GET party view lists every member with kind, placement and options

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe lodging_placement_probe
"""
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402
from db import lodging_probe as lp  # noqa: E402  (fixture helpers only)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def ledger(conn):
    from db import lodging as L
    return json.dumps(L._load(conn), sort_keys=True)


def mine(conn, sid, cids):
    """where() restricted to the lord's party."""
    return {c: r for c, r in where(conn, sid).items() if c in cids}


def where(conn, sid):
    """{cid: room_name} of every live booking at the house."""
    from db import lodging as L
    out = {}
    for b in L.bookings_for(sid, conn=conn):
        for c in b.get("party") or []:
            out[c] = b["room_name"]
    return out


def make_company(conn, pid, sid, county):
    """Six souls of known kinds, standing at the inn, last_trip written."""
    bonded = {r[0] for r in ph.rows(
        conn, "MATCH (a:Character {id: $p})-[:MARRIED_TO|IS_LOVER|IS_PARENT_OF|IS_CHILD_OF"
              "|CONCUBINE_OF|BETROTHED_TO]-(b:Character) RETURN b.id", {"p": pid})}
    pool = [r[0] for r in ph.rows(
        conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
              "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 80")
            if r[0] not in bonded and r[0] != pid]
    # no bond between the chosen, either
    chosen = pool[:6]
    names = ["servant", "guard", "spouse", "kin", "noble", "knight"]
    who = dict(zip(names, chosen))
    sets = {"servant": (["Footman"], False), "guard": (["Guard"], False),
            "spouse": (["Lady"], True), "kin": (["Lord's Brother"], True),
            "noble": (["Companion"], True), "knight": (["Household Knight"], True)}
    for n, cid in who.items():
        roles, noble = sets[n]
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = $n",
                     {"c": cid, "r": roles, "n": noble})
        lp._put_player_at(conn, cid, sid)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)",
                 {"a": pid, "b": who["spouse"]})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                 {"a": who["kin"], "b": pid})
    return who


def write_trip(conn, county, sid, companions, knights, guards):
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
        "trip_id": "probe_place", "from": county, "to": sid, "mode": "horse",
        "companions": companions, "knights": knights, "guards": guards})})


def run(conn, fx, locations):
    from db import lodging as L
    from db import purse
    from db import venues

    pid, sid = fx.pid, fx.inn_a
    ids = lp.room_ids(conn, sid)
    u = L.unit_prices(conn, sid, venues.PROFILES["coaching_inn"]["grade_mult"])
    L.release_expired(10 ** 9)
    who = make_company(conn, pid, sid, fx.county)
    sv, gd, sp, kn, nb, kt = (who[k] for k in ("servant", "guard", "spouse", "kin", "noble", "knight"))
    write_trip(conn, fx.county, sid, [sv, sp, kn, nb], [kt], [gd])
    comp = L.company_here(conn, pid, sid)
    check("P0 the fixture company stands at the inn", set(comp) == set(who.values()), str(comp))
    locations[pid] = ids["Taproom"]
    L._open_shop(conn, sid)

    facts = L.inn_facts(conn, sid)
    free = list(facts["private_free"])
    check("P0 the coaching inn has the chambers the fixture needs", len(free) >= 4, str(free))
    kinds = L.member_kinds(conn, pid, comp)
    check("P1 member_kinds reads servant/guard/spouse/kin/noble/knight",
          kinds == {sv: "servant", gd: "guard", sp: "spouse", kn: "kin", nb: "noble", kt: "knight"},
          str(kinds))

    # ---- P1 defaults by kind
    pl = L.default_placement(conn, sid, pid, comp)
    check("P1 servants and guards sleep in the Common Loft",
          pl[sv] == L.LOFT_NAME and pl[gd] == L.LOFT_NAME, str(pl))
    check("P1 the lord takes the first free chamber and the spouse shares it",
          pl[pid] == free[0] and pl[sp] == free[0], str(pl))
    check("P1 kin and the noble companion share the next chamber; the knight the one after",
          pl[kn] == free[1] and pl[nb] == free[1] and pl[kt] == free[2], str(pl))

    # ---- P2 lover only when no spouse rides
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_LOVER]->(b)",
                 {"a": pid, "b": nb})
    kinds2 = L.member_kinds(conn, pid, [nb, sv])
    pl_nospouse = L.default_placement(conn, sid, pid, [nb, sv])
    check("P2 a lover he travels with, no spouse: shares his room", kinds2[nb] == "lover"
          and pl_nospouse[nb] == pl_nospouse[pid] and pl_nospouse[sv] == L.LOFT_NAME, str(pl_nospouse))
    pl_spouse = L.default_placement(conn, sid, pid, [nb, sp])
    check("P2 ...with the spouse riding too, the lover goes to a chamber of her own",
          pl_spouse[sp] == pl_spouse[pid] and pl_spouse[nb] not in (pl_spouse[pid], L.LOFT_NAME),
          str(pl_spouse))
    pl_far = L.default_placement(conn, sid, pid, [nb, sp], fixed={sp: L.LOFT_NAME})
    check("P2 ...even if he has put the spouse elsewhere, a spouse who rides keeps the lover out of his room",
          pl_far[sp] == L.LOFT_NAME and pl_far[nb] not in (pl_far[pid], L.LOFT_NAME), str(pl_far))
    conn.execute("MATCH (a:Character {id: $a})-[r:IS_LOVER]->(b:Character {id: $b}) DELETE r",
                 {"a": pid, "b": nb})

    # ---- P3 no free chamber
    L.release_expired(10 ** 9)
    stranger = "probe_stranger"
    for room in free[1:]:
        L.book(sid, room, stranger, [stranger], L.now_abs(conn), L.lease_end(L.now_abs(conn)), 1,
               conn=conn)
    pl3 = L.default_placement(conn, sid, pid, [kn, nb, sv])
    check("P3 one chamber free (his): kin takes the free head there, the noble goes to the loft",
          pl3[pid] == free[0] and pl3[kn] == free[0] and pl3[nb] == L.LOFT_NAME
          and pl3[sv] == L.LOFT_NAME, str(pl3))
    L.release_expired(10 ** 9)

    # ---- P4 the counter, no placement
    before = lp.gold_of(conn, pid)
    lp.set_gold(conn, pid, 50000)
    till0 = purse.balance(conn, (purse.TILL, sid))
    res = L.rent_at_counter(conn, pid, sid, lodging="lord_private", locations=locations,
                            gentry=False)
    live = where(conn, sid)
    check("P4 the old one-room call places the company by rank, not all to the loft",
          res.get("ok") and live == pl, f"{res.get('reason')} {live}")
    chambers = {r for r in live.values() if r != L.LOFT_NAME}
    want = len(chambers) * u["room_private"] + 2 * u["bed_loft"]
    check("P4 the price is the rooms booked, and the response carries the placement",
          res.get("paid") == want and 50000 - lp.gold_of(conn, pid) == want
          and purse.balance(conn, (purse.TILL, sid)) - till0 == want
          and res.get("placement") == live, f"paid={res.get('paid')} want={want}")

    # ---- P5 a placement moves a member; the price is the delta
    snap = ledger(conn)
    gold = lp.gold_of(conn, pid)
    move = dict(live)
    move[kn] = L.LOFT_NAME
    r2 = L.rent_at_counter(conn, pid, sid, placement=move, locations=locations, gentry=False)
    now_live = where(conn, sid)
    check("P5 the moved member leaves her chamber and the noble companion keeps it",
          r2.get("ok") and now_live[kn] == L.LOFT_NAME and now_live[nb] == live[nb], str(r2.get("reason")))
    check("P5 the price is the delta (one more loft bed), not the whole night again",
          r2.get("paid") == u["bed_loft"] and gold - lp.gold_of(conn, pid) == u["bed_loft"],
          f"paid={r2.get('paid')} want={u['bed_loft']}")
    gold = lp.gold_of(conn, pid)
    snap2 = ledger(conn)
    r3 = L.rent_at_counter(conn, pid, sid, placement=move, locations=locations, gentry=False)
    check("P5 booking the same placement again charges nothing and changes nothing",
          r3.get("ok") and r3.get("paid") == 0 and lp.gold_of(conn, pid) == gold
          and where(conn, sid) == now_live, str(r3.get("reason")))
    move2 = dict(now_live)
    move2[nb] = L.LOFT_NAME           # empties the kin/noble chamber
    r4 = L.rent_at_counter(conn, pid, sid, placement=move2, locations=locations, gentry=False)
    rooms_held = {b["room_name"] for b in L.bookings_for(sid, conn=conn)}
    # (review 2026-11-12) a CHEAPER placement is refunded the difference out of the till,
    # as change_stay does: the loft bed replaces the chamber he paid for
    want_refund = max(0, u["room_private"] - u["bed_loft"])
    check("P5 an emptied chamber's booking is dropped; the dearer-side delta is charged, the cheaper refunded",
          r4.get("ok") and now_live[nb] not in rooms_held
          and r4.get("paid") == max(0, u["bed_loft"] - u["room_private"])
          and lp.gold_of(conn, pid) == gold - r4.get("paid") + want_refund
          and (r4.get("refunded") or 0) == want_refund,
          f"{r4.get('reason')} {rooms_held} paid={r4.get('paid')} refunded={r4.get('refunded')}")
    check("P5 the lord's own room still holds him and his spouse",
          where(conn, sid)[pid] == live[pid] and where(conn, sid)[sp] == live[pid])

    # ---- P6 failures restore the ledger exactly
    party_set = {pid} | set(who.values())
    base = ledger(conn)
    bad = mine(conn, sid, party_set)
    bad[kt] = "The Nonesuch Room"
    r = L.rent_at_counter(conn, pid, sid, placement=bad, locations=locations, gentry=False)
    check("P6 an unknown room: 422, ledger untouched", r.get("code") == 422 and ledger(conn) == base, str(r))
    taken = next(n for n in L.inn_facts(conn, sid)["rooms"]["private"] if n not in where(conn, sid).values())
    L.book(sid, taken, stranger, [stranger], L.now_abs(conn), L.lease_end(L.now_abs(conn)), 1, conn=conn)
    base = ledger(conn)
    bad = mine(conn, sid, party_set)
    bad[kt] = taken
    r = L.rent_at_counter(conn, pid, sid, placement=bad, locations=locations, gentry=False)
    check("P6 a room held by someone else: 409, ledger untouched", r.get("code") == 409
          and ledger(conn) == base, str(r))
    bad = mine(conn, sid, party_set)
    bad[kt] = bad[pid]
    bad[nb] = bad[pid]               # the lord's chamber would hold four
    r = L.rent_at_counter(conn, pid, sid, placement=bad, locations=locations, gentry=False)
    check("P6 three or more in a chamber: 422, ledger untouched", r.get("code") == 422
          and ledger(conn) == base, str(r))
    r = L.rent_at_counter(conn, pid, sid, placement={"probe_not_his": L.LOFT_NAME},
                          locations=locations, gentry=False)
    check("P6 a soul not of his company: 422, ledger untouched", r.get("code") == 422
          and ledger(conn) == base, str(r))
    g0 = lp.gold_of(conn, pid)
    lp.set_gold(conn, pid, 0)
    bad = mine(conn, sid, party_set)
    free_now = [n for n in L.inn_facts(conn, sid)["rooms"]["private"]
                if n not in {b["room_name"] for b in L.bookings_for(sid, conn=conn)}]
    for who_, room_ in zip((sv, gd, kn, nb), (free_now[0], free_now[0], free_now[1], free_now[1])):
        bad[who_] = room_            # new chambers cost coin; the purse is empty
    r = L.rent_at_counter(conn, pid, sid, placement=bad, locations=locations, gentry=False)
    check("P6 a purse too short: 402, ledger untouched, nothing charged", r.get("code") == 402
          and ledger(conn) == base and lp.gold_of(conn, pid) == 0, str(r))
    lp.set_gold(conn, pid, g0)

    # ---- P7 the sister's chamber is not his room
    L.release_expired(10 ** 9)
    lp.set_gold(conn, pid, 50000)
    free = list(L.inn_facts(conn, sid)["facts"]["private_free"]) if False else \
        list(L.inn_facts(conn, sid)["private_free"])
    a_room, b_room = free[0], free[1]
    r = L.rent_at_counter(conn, pid, sid, placement={pid: a_room, nb: b_room, kn: b_room,
                                                     sp: a_room, sv: L.LOFT_NAME, gd: L.LOFT_NAME,
                                                     kt: L.LOFT_NAME},
                          locations=locations, gentry=False)
    check("P7 fixture: he sleeps in one chamber, others in another", r.get("ok"), str(r))
    r = L.rent_at_counter(conn, pid, sid, placement={pid: L.LOFT_NAME}, locations=locations,
                          gentry=False)
    ctx_b = L.room_context(conn, pid, ids[b_room])
    ctx_a = L.room_context(conn, pid, ids[a_room])
    sister = L.room_context(conn, nb, ids[b_room])
    refusal = L.sleep_refusal(conn, pid, ids[b_room])
    check("P7 the renter who is not in the party: it is not his room (rented_by_player false)",
          ctx_b["here"]["rented_by_player"] is False and ctx_b["venue"]["rooms"][ids[b_room]]
          ["rented_by_player"] is False, str(ctx_b))
    check("P7 ...his 'yours' lists the loft or his own chamber, never the sister's chamber",
          b_room not in ctx_b["here"]["yours"] and ctx_b["here"]["yours"], str(ctx_b["here"]))
    check("P7 ...the bed refuses him there with the 'not your room' line",
          refusal is not None and "not your room" in refusal.lower() and b_room not in refusal, str(refusal))
    check("P7 ...and the sister is the occupant of it", sister["here"]["rented_by_player"] is True)
    # a chamber that holds him is still his
    r = L.rent_at_counter(conn, pid, sid, placement={pid: a_room}, locations=locations, gentry=False)
    ctx_a = L.room_context(conn, pid, ids[a_room])
    check("P7 a chamber that houses him is his", ctx_a["here"]["rented_by_player"] is True
          and L.sleep_refusal(conn, pid, ids[a_room]) is None, str(ctx_a["here"]))

    # ---- P9 the party view
    view = L.party_view(conn, pid, sid, L.inn_facts(conn, sid),
                        L.unit_prices(conn, sid, venues.PROFILES["coaching_inn"]["grade_mult"]))
    by = {v["cid"]: v for v in view}
    check("P9 party view lists the lord and each of the company with kind and placement",
          set(by) == {pid} | set(who.values()) and by[pid]["kind"] == "you"
          and by[kt]["kind"] == "knight" and by[sv]["kind"] == "servant"
          and by[kt]["placed"] == where(conn, sid)[kt] and by[kt]["housed"] is True
          and all(v["options"] for v in view), str(view[:2]))

    # ---- P8 a journey halt places by the same rule
    L.release_expired(10 ** 9)
    lp.set_gold(conn, pid, 50000)
    expect = L.default_placement(conn, sid, pid, [sv, sp, kn, nb, kt, gd], lodging="lord_private",
                                 hints={kt: "knight", gd: "guard"})
    j = {"char_id": pid, "party": {"leader": pid, "companions": [sv, sp, kn, nb],
                                   "knights": [kt], "guards": [gd]}}
    stop = {"type": "inn", "poi_id": fx.poi_a, "name": "Probe coach Inn", "lodging": "lord_private"}
    rec = L.lodge_party_at_halt(conn, j, stop, L.now_abs(conn))
    got = where(conn, sid)
    check("P8 a halt books the company exactly as the counter would (servants/guards loft, nobles chambers)",
          rec and rec.get("slept") == "beds" and rec.get("structure_id") == sid
          and got == expect and got[sv] == L.LOFT_NAME and got[gd] == L.LOFT_NAME
          and got[kn] != L.LOFT_NAME, f"{rec} {got} expect={expect}")
    gentle = stop.get("lodged")
    check("P8 the halt's paid sum is the rooms booked",
          gentle and gentle["paid"] == sum(b["price"] for b in L.bookings_for(sid, conn=conn)),
          str(gentle))

    # ---- P10 the quote is what the halt books
    L.release_expired(10 ** 9)
    lp.set_gold(conn, pid, 50000)
    stop = {"type": "inn", "poi_id": fx.poi_a, "name": "Probe coach Inn", "lodging": "lord_private"}
    j = {"char_id": pid, "party": {"leader": pid, "companions": [sv], "knights": [kt], "guards": []}}
    plain = L.stop_view(conn, stop, 3)
    quoted = L.stop_view(conn, stop, 3, party=[pid, sv, kt], hints={kt: "knight"})
    rec = L.lodge_party_at_halt(conn, j, dict(stop), L.now_abs(conn))
    booked = sum(b["price"] for b in L.bookings_for(sid, conn=conn))
    check("P10 the planner quote for a party with a knight and a servant equals the price the halt books",
          quoted and rec and quoted["beds"] == rec["paid"] == booked,
          f"quoted={quoted and quoted['beds']} paid={rec and rec['paid']} booked={booked}")
    check("P10 ...which the head-count estimate would have missed (the knight sleeps in a chamber)",
          plain and plain["beds"] != booked, f"plain={plain and plain['beds']} booked={booked}")
    opt = {o["key"]: o["price"] for o in quoted["options"]}
    vig = L.vignette_view(conn, j, dict(stop, lodged=dict(rec)), L.now_abs(conn))
    cur = [o for o in (vig or {}).get("options", []) if o.get("current")]
    check("P10 the planner's option for the booked lodging is its booked price, and the dusk card's change costs 0",
          opt.get("lord_private") == rec["paid"] and cur and cur[0]["diff"] == 0,
          f"{opt} {cur}")
    L.release_expired(10 ** 9)
    run_review(conn, fx, locations, who, u)


def run_review(conn, fx, locations, who, u):
    """The 2026-11-12 diff-review fixes (inn / arrival half). Each check was
    negative-tested: with its fix removed it fails."""
    from db import lodging as L
    from db import venues

    pid, sid = fx.pid, fx.inn_a
    sv, gd, sp, kn, nb, kt = (who[k] for k in ("servant", "guard", "spouse", "kin", "noble", "knight"))
    ids = lp.room_ids(conn, sid)
    room = u["room_private"]

    def rent(pl):
        return L.rent_at_counter(conn, pid, sid, placement=pl, locations=locations, gentry=False)

    def own_price():
        return sum(int(b.get("price") or 0) for b in L.bookings_for(sid, conn=conn)
                   if b.get("renter_cid") == pid)

    def reset():
        L.release_expired(10 ** 9)
        lp.set_gold(conn, pid, 50000)

    # ---- P11 ALL_PRIVATE: chambers for all never put a servant in the lord's own bed
    reset()
    write_trip(conn, fx.county, sid, [sv], [], [])
    pl_ap = L.default_placement(conn, sid, pid, [sv], lodging=L.ALL_PRIVATE)
    check("P11 'chambers for all': a servant takes a chamber of his own, not the lord's bed",
          pl_ap[sv] != pl_ap[pid] and pl_ap[sv] != L.LOFT_NAME, str(pl_ap))
    q_lp = L.price_quote(conn, sid, L.LORD_PRIVATE, 2, party=[pid, sv])
    q_ap = L.price_quote(conn, sid, L.ALL_PRIVATE, 2, party=[pid, sv])
    check("P11 ...so 'chambers for all' costs two chambers, never less than 'a chamber for you'",
          q_ap["total"] == 2 * room and q_ap["total"] >= q_lp["total"], f"{q_ap['total']} vs {q_lp['total']}")
    q_un = L.price_quote(conn, sid, L.ALL_PRIVATE, 3, party=[pid, sv])
    check("P11 an unnamed guard is priced a chamber under 'chambers for all' (not a loft bed)",
          q_un["total"] == 3 * room, f"{q_un['total']} want {3 * room}")

    # ---- P12 a CHEAPER placement refunds the difference out of the till
    reset()
    write_trip(conn, fx.county, sid, [nb], [], [])
    free = list(L.inn_facts(conn, sid)["private_free"])
    a_room, b_room = free[0], free[1]
    g0 = lp.gold_of(conn, pid)
    r = rent({pid: a_room, nb: b_room})
    check("P12 fixture: two chambers taken, two paid", r.get("ok") and r.get("paid") == 2 * room
          and own_price() == 2 * room, str(r))
    r = rent({pid: a_room, nb: a_room})
    check("P12 sharing one chamber instead refunds the other chamber's price out of the till",
          r.get("ok") and r.get("refunded") == room and lp.gold_of(conn, pid) == g0 - room
          and own_price() == room, f"{r} gold {g0}->{lp.gold_of(conn, pid)} ledger {own_price()}")
    r = rent({pid: a_room, nb: b_room})
    check("P12 ...and moving back costs the one chamber again, not a third (no double charge)",
          r.get("ok") and r.get("paid") == room and lp.gold_of(conn, pid) == g0 - 2 * room
          and own_price() == 2 * room, f"{r} gold {lp.gold_of(conn, pid)} ledger {own_price()}")

    # ---- P13 his own rooms are not 'held by strangers' when the company is re-seated
    reset()
    write_trip(conn, fx.county, sid, [], [], [])          # he books alone first...
    free = list(L.inn_facts(conn, sid)["private_free"])
    a_room = free[0]
    r = rent({pid: a_room})
    write_trip(conn, fx.county, sid, [sp], [], [])        # ...his wife rides up after
    stranger = "probe_stranger2"
    for rm in free[1:]:
        L.book(sid, rm, stranger, [stranger], L.now_abs(conn), L.lease_end(L.now_abs(conn)), 1, conn=conn)
    r = rent({pid: L.LOFT_NAME})
    got = where(conn, sid)
    check("P13 he moves to the loft: his vacated chamber (his own booking) seats the wife, not the loft",
          r.get("ok") and got.get(pid) == L.LOFT_NAME and got.get(sp) == a_room, f"{r.get('reason')} {got}")

    # ---- P14 only the living and free are carried forward from his bookings
    reset()
    write_trip(conn, fx.county, sid, [nb], [], [])
    free = list(L.inn_facts(conn, sid)["private_free"])
    a_room, b_room = free[0], free[1]
    rent({pid: a_room, nb: b_room})
    g1 = lp.gold_of(conn, pid)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": nb})
    r = rent({pid: a_room})
    got = where(conn, sid)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": nb})
    check("P14 a companion who has died is not carried forward in his chamber: the bed is released and refunded",
          r.get("ok") and nb not in got and lp.gold_of(conn, pid) == g1 + room, f"{r} {got}")

    # ---- P15 a companion in another building of the inn's town is still of his company
    settlement =ph.rows(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                               "RETURN s.id ORDER BY s.id LIMIT 1")
    if settlement:
        from db import generate_on_demand as gd_
        from db import poi_generator as pg_
        town = settlement[0][0]
        tinn, tshop = "probe_review_inn", "probe_review_shop"
        for tid, nm_, sub, w_, l_, kind in ((tinn, "Review Inn", "Inn", 15.0, 20.0, "coaching_inn"),
                                            (tshop, "Review Skinner", "Skinner", 9.0, 11.0, None)):
            blob = {"charter_category": "Function", "charter_subcategory": sub,
                    "parent_settlement_id": town, "local_x": 50.0, "local_y": 50.0, "angle": 0.0}
            if kind:
                blob.update({"venue_kind": kind, "venue_grade": kind, "sign_name": venues.sign_name(tid)})
            nodes = [{"id": tid, "name": nm_, "type": "Structure", "x": 1.0, "y": 1.0, "elevation": 0.0,
                      "local_x": 50.0, "local_y": 50.0, "width": w_, "height": l_,
                      "z_level": 0, "blob": blob}]
            edges = [{"type": "CONTAINS", "from": town, "to": tid}]
            pg_.generate_house_interior(nodes, edges, tid, sub, 50.0, 50.0, w_, l_, 0.0, 0.0, town,
                                        venue_kind=kind)
            gd_._insert_nodes_edges(conn, nodes, edges)
        conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
            "trip_id": "probe_review", "from": fx.county, "to": town, "mode": "horse",
            "companions": [nb], "knights": [], "guards": []})})
        lp._put_player_at(conn, nb, tshop)
        here = L.company_here(conn, pid, tinn)
        lp._put_player_at(conn, nb, sid)
        check("P15 a companion who stepped into a shop of the inn's own town is still here",
              nb in here, str(here))
    else:
        check("P15 substrate: a settlement for the town inn", False)

    # ---- P16 the panel lists every soul his bookings house, even one out of the place
    reset()
    write_trip(conn, fx.county, sid, [nb], [], [])
    free = list(L.inn_facts(conn, sid)["private_free"])
    rent({pid: free[0], nb: free[1]})
    far = fx.counties[-1]
    lp._put_player_at(conn, nb, far)
    view = L.party_view(conn, pid, sid, L.inn_facts(conn, sid), L.unit_prices(conn, sid, 1.0))
    lp._put_player_at(conn, nb, sid)
    by = {v["cid"]: v for v in view}
    check("P16 the panel lists the companion his booking houses though she is away (head count matches)",
          nb in by and by[nb]["housed"] is True and by[nb]["placed"] == free[1], str(sorted(by)))

    # ---- P17 the panel's quote is what place_company charges (his booking's footing)
    reset()
    write_trip(conn, fx.county, sid, [], [], [])
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import trade_api
    trade_api.configure(conn)
    app = FastAPI()
    app.include_router(trade_api.router)
    client = TestClient(app)
    real_g = L.gentry_for
    L.gentry_for = lambda *a, **k: True          # the keeper now takes him for gentry
    try:
        rent({pid: free[0]})                      # booked at the common footing (gentry False)
        j1 = client.get(f"/api/venue/rooms/{sid}").json()
        L.release_expired(10 ** 9)
        j2 = client.get(f"/api/venue/rooms/{sid}").json()
    finally:
        L.gentry_for = real_g
    check("P17 a booking he holds fixes the quoted footing (common), as place_company charges",
          j1.get("gentry") is False, str(j1.get("gentry")))
    check("P17 ...with none, the keeper's read of him (gentry) is the quote",
          j2.get("gentry") is True, str(j2.get("gentry")))

    # ---- P18 change_stay carries the journey's hints (a soul read as a knight stays in a chamber)
    reset()
    xs = ph.rows(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
                       "AND NOT c.id IN $w RETURN c.id ORDER BY c.id LIMIT 1", {"w": list(who.values())})
    if xs:
        x = xs[0][0]
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Villager'], c.is_noble = false", {"c": x})
        hint = {x: "knight"}
        jx = {"char_id": pid, "party": {"leader": pid, "companions": [], "knights": [x], "guards": []}}
        stp = {"type": "inn", "poi_id": fx.poi_a, "name": "Probe coach Inn", "lodging": "lord_private"}
        rec = L.lodge_party_at_halt(conn, jx, stp, L.now_abs(conn))
        res = L.change_stay(conn, stp, "lord_private", [pid, x], L.now_abs(conn), hints=hint)
        check("P18 changing a stay with the journey's hints re-seats the knight as the halt did (no move, no charge)",
              rec and res.get("ok") and res.get("diff") == 0, f"{rec} {res}")
    else:
        check("P18 substrate: a soul for the hint", False)
    L.release_expired(10 ** 9)


def main():
    work = tempfile.mkdtemp(prefix="lodging_placement_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "lodging_placement_probe"))
            ph.assert_single_identity()
            locations = ph.wire(conn)
            from db import lodging as _L
            _L.configure(conn)
            fx = lp.build_fixture(conn)
            ph.set_clock(conn, 17 * 60)
            run(conn, fx, locations)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
