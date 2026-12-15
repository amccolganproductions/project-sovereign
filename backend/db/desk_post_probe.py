"""
Desk & post probe (couriers epic S2) — the lord's mail at the desk, by hand,
and while away.

  1. URGENT BY HAND   — an urgent letter at the seat takes the walk-up path
                        (in_transit + a courier search), never the desk.
  2. HELD LETTERS     — held_for/held_until: waits, then lands on the desk.
  3. deliver_by_hand  — a named bearer puts it in his hand and clears the hold.
  4. MAIL WHILE AWAY  — a seat-addressed letter lies on the desk although the
                        lord is away; urgent ones are forwarded to where he is
                        lodged; a stranded letter is re-addressed home.
  5. DESK READING     — gather_desk takes a read letter without un-reading it.
  6. ROOM ITEMS       — the room payload's letter flags.

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\desk_post_probe.py
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import probe_letters as PL  # noqa: E402  (its helpers: worlds, clocks, wiring)

PASSED = PL.PASSED
FAILED = PL.FAILED
check = PL.check


def _setup(tag):
    db, conn = PL.open_world(PL.fresh_world(tag))
    locations = PL.wire(conn)
    from db import post_engine as pe, drama_engine as de
    from db.household_generator import ensure_castle_household
    pid, fort = PL.world_ids(conn)
    PL.set_clock(conn)
    ensure_castle_household(conn, fort)
    roster = de._load_roster(conn, fort)
    steward = PL.member(roster, "steward")
    return db, conn, locations, pe, pid, fort, steward


_tick = [0]


def _letter(pe, conn, steward, pid, **blob):
    # Letter ids are clock-keyed: every mint gets its own minute.
    _tick[0] += 1
    PL.set_clock(conn, 600 + _tick[0])
    lid = pe.create_letter(conn, steward["cid"], pid, "A word for the lord.",
                           origin="player")
    lt = pe.load_letter(conn, lid)
    if blob:
        pe.set_state(conn, lt, lt["state"], **blob)
    return lid


def scenario_urgent_and_held():
    db, conn, locations, pe, pid, fort, steward = _setup("dp_urgent")
    if not steward:
        check("desk_post: the world has a steward", False)
        PL.close_world(db, conn)
        return
    nook = pe.post_nook(conn, fort)
    desk = pe.desk_room_of(conn, pid)

    # 1. urgent: the walk-up path, not the desk
    from db import idle_engine as ie, errand_engine as ee
    calls = []
    real_bs, real_ifs = ie._begin_search, ee._instant_first_step
    real_fb = pe.deliver_chamber_fallback
    ie._begin_search = lambda *a, **k: calls.append(a[2])
    ee._instant_first_step = lambda *a, **k: None
    pe.deliver_chamber_fallback = lambda *a, **k: calls.append("fallback")
    try:
        lu = _letter(pe, conn, steward, pid, urgent=True)
        pe._round_state["last"] = -10**9
        pe.on_tick(conn, fort, {pid: nook}, [])
        u = pe.load_letter(conn, lu)
    finally:
        ie._begin_search, ee._instant_first_step = real_bs, real_ifs
        pe.deliver_chamber_fallback = real_fb
    check("urgent: at the seat it goes in_transit with a courier search, "
          "not onto the desk",
          u["state"] == "in_transit" and bool(u.get("courier_cid"))
          and u.get("courier_cid") in calls and u["state"] != "delivered_room")

    # a plain letter beside it still lies on the desk
    lp = _letter(pe, conn, steward, pid)
    pe._round_state["last"] = -10**9
    pe.on_tick(conn, fort, {pid: nook}, [])
    p = pe.load_letter(conn, lp)
    check("urgent: a plain letter still lies on the desk",
          bool(desk) and p["state"] == "delivered_room"
          and p.get("drop_room") == desk)

    # 2. held: waits while held_until is in the future, lands once past
    now = pe._now_abs(conn)
    lh = _letter(pe, conn, steward, pid, held_for=steward["cid"],
                 held_until=now + 600)
    pe._round_state["last"] = -10**9
    pe.on_tick(conn, fort, {pid: nook}, [])
    h1 = pe.load_letter(conn, lh)
    held_waits = h1["state"] == "queued"
    pe._remote_service(conn, [h1], now, now // 1440, [])
    held_waits = held_waits and pe.load_letter(conn, lh)["state"] == "queued"
    check("held: a held letter waits (round and remote service)", held_waits)
    h1["held_until"] = now - 1
    pe.save_letter(conn, h1)
    pe._round_state["last"] = -10**9
    pe.on_tick(conn, fort, {pid: nook}, [])
    h2 = pe.load_letter(conn, lh)
    check("held: once held_until is past it lands on the desk",
          h2["state"] == "delivered_room" and h2.get("drop_room") == desk)

    # 3. deliver_by_hand
    lb = _letter(pe, conn, steward, pid, held_for=steward["cid"],
                 held_until=now + 600)
    ev = []
    ok = pe.deliver_by_hand(conn, lb, pid, steward["cid"], now, ev)
    b = pe.load_letter(conn, lb)
    owns = pe._one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->"
                         "(i:ItemNode {id: $i}) RETURN i.id",
                   {"c": pid, "i": lb})
    check("by hand: in his hand, delivered_hand, hold cleared, no courier named",
          ok and b["state"] == "delivered_hand" and owns is not None
          and not b.get("held_for") and not b.get("held_until")
          and ev and "courier" not in ev[0].lower()
          and "sealed letter into your hand" in ev[0])
    check("by hand: a second call is harmless",
          pe.deliver_by_hand(conn, lb, pid, steward["cid"], now, [])
          and pe.load_letter(conn, lb)["state"] == "delivered_hand")
    check("by hand: an unknown letter returns False",
          pe.deliver_by_hand(conn, "ltr_nope", pid, steward["cid"], now) is False)
    PL.close_world(db, conn)


def scenario_away():
    db, conn, locations, pe, pid, fort, steward = _setup("dp_away")
    if not steward:
        check("desk_post: the world has a steward", False)
        PL.close_world(db, conn)
        return
    from db import word
    desk = pe.desk_room_of(conn, pid)
    now = pe._now_abs(conn)
    elsewhere = "loc_probe_elsewhere"
    real_lp = word.lord_place
    try:
        # 4a. away from his seat: seat-addressed mail lies on the desk
        word.lord_place = lambda c, p, locations=None: elsewhere
        la = _letter(pe, conn, steward, pid)
        lu = _letter(pe, conn, steward, pid, urgent=True)
        letters = [pe.load_letter(conn, la), pe.load_letter(conn, lu)]
        pe._remote_service(conn, letters, now, now // 1440, [])
        a = pe.load_letter(conn, la)
        u = pe.load_letter(conn, lu)
        check("away: a seat-addressed letter lies on the desk while he is away",
              bool(desk) and a["state"] == "delivered_room"
              and a.get("drop_room") == desk)
        check("away: an urgent letter is forwarded to the keep he is lodged at",
              u["state"] == "queued" and u.get("to_place") == elsewhere
              and u.get("from_place") == fort)

        # 4b. at his seat the daily pass leaves the lord's mail to the round
        word.lord_place = lambda c, p, locations=None: fort
        ls = _letter(pe, conn, steward, pid)
        pe._remote_service(conn, [pe.load_letter(conn, ls)], now,
                           now // 1440, [])
        check("away: with the lord at his seat the daily pass leaves it",
              pe.load_letter(conn, ls)["state"] == "queued")

        # 4c. stranded at a keep he has ridden on from: re-addressed home
        word.lord_place = lambda c, p, locations=None: fort
        lx = _letter(pe, conn, steward, pid)
        lt = pe.load_letter(conn, lx)
        pe.set_state(conn, lt, "queued", from_place=elsewhere,
                     to_place=elsewhere)
        pe._remote_service(conn, [pe.load_letter(conn, lx)], now,
                           now // 1440, [])
        x = pe.load_letter(conn, lx)
        check("stranded: re-addressed to his seat and left for the post",
              x["state"] == "queued" and x.get("to_place") == fort
              and x.get("from_place") == elsewhere)
        # and while he is still at that keep it is left alone
        word.lord_place = lambda c, p, locations=None: elsewhere
        lt = pe.load_letter(conn, lx)
        pe.set_state(conn, lt, "queued", to_place=elsewhere)
        pe._remote_service(conn, [pe.load_letter(conn, lx)], now,
                           now // 1440, [])
        check("stranded: not touched while he is still there",
              pe.load_letter(conn, lx).get("to_place") == elsewhere)
    finally:
        word.lord_place = real_lp
    PL.close_world(db, conn)


def scenario_desk_reading():
    db, conn, locations, pe, pid, fort, steward = _setup("dp_read")
    if not steward:
        check("desk_post: the world has a steward", False)
        PL.close_world(db, conn)
        return
    desk = pe.desk_room_of(conn, pid)
    now = pe._now_abs(conn)
    lr = _letter(pe, conn, steward, pid)
    lu = _letter(pe, conn, steward, pid)
    for lid in (lr, lu):
        pe._deliver_room(conn, pe.load_letter(conn, lid), desk, [])
    pe.set_state(conn, pe.load_letter(conn, lr), "read", read_minute=now)
    got = pe.gather_desk(conn, pid, now)
    r = pe.load_letter(conn, lr)
    u = pe.load_letter(conn, lu)
    owns = pe._one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->"
                         "(i:ItemNode {id: $i}) RETURN i.id",
                   {"c": pid, "i": lr})
    check("desk: gather_desk takes a read letter and leaves it read",
          lr in got and lu in got and r["state"] == "read" and owns is not None
          and not r.get("drop_room") and u["state"] == "delivered_hand")
    check("desk: a second gather finds nothing", pe.gather_desk(conn, pid, now) == [])

    # 6. the room payload's letter flags
    f = pe.letter_room_flags(
        pe._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": lu})[0],
        pid)
    pe.set_state(conn, u, "read")
    f2 = pe.letter_room_flags(
        pe._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": lu})[0],
        steward["cid"])
    check("room_items: letter flags sealed/to_you/urgent",
          f == {"sealed": True, "to_you": True, "urgent": False}
          and f2 == {"sealed": False, "to_you": False, "urgent": False}
          and pe.letter_room_flags("", pid) is None)
    PL.close_world(db, conn)


if __name__ == "__main__":
    for fn in (scenario_urgent_and_held, scenario_away, scenario_desk_reading):
        print(f"--- {fn.__name__} ---")
        try:
            fn()
        except Exception as exc:
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} crashed: {exc}", False)
    print()
    print(f"{len(PASSED)} passed, {len(FAILED)} failed")
    print(f"desk post probe: {len(PASSED)}/{len(PASSED) + len(FAILED)} "
          f"checks passed"
          + ("" if not FAILED else "  FAILURES: " + "; ".join(FAILED)))
    try:
        shutil.rmtree(PL.WORK_DIR, ignore_errors=True)
    except Exception:
        pass
    sys.exit(1 if FAILED else 0)
