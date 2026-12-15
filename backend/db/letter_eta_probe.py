"""
Letter ETA probe — "how long will it take to send?" (bug inbox, user 11-03).

  1. recipients endpoint  — every recipient carries `travel_days`.
  2. estimates            — a same-fort soul is 0 or 1; a far routable soul >= 1;
                            a place with no road is "next door" (the rider hops it at once).
  3. send                 — a far letter's narration names the days and the
                            letter blob carries `eta_day`.
  4. THE REAL JOURNEY     — the sealed letter is driven forward hour by hour
                            (journeys, daily pass, courier round) and the day it
                            actually lands is within +-1 day of the estimate.

Runs on a COPY of the world through run_probes.py:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe letter_eta_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import probe_letters as PL  # noqa: E402

check = PL.check


def main():
    db, conn = PL.open_world(PL.fresh_world("letter_eta"))
    PL.wire(conn, with_routes=True)
    from db import post_engine as pe, noble_travel
    from db.household_generator import ensure_castle_household
    import post_api
    import tick_engine

    pid, home = PL.world_ids(conn)
    ensure_castle_household(conn, home)
    PL.set_clock(conn, 600)
    d0 = PL.day_ord(conn)
    post_api.configure(conn, get_room=lambda cid: None)

    # --- the recipients endpoint carries travel_days -----------------------
    recips = post_api.letter_recipients()["recipients"]
    check("recipients: every entry carries travel_days",
          all("travel_days" in r for r in recips))
    check("recipients: travel_days is an int or null",
          all(r["travel_days"] is None or isinstance(r["travel_days"], int)
              for r in recips))

    # --- the estimates ------------------------------------------------------
    now = pe._now_abs(conn)
    same = pe.estimate_days(conn, home, home, now)
    check(f"estimate: same fort is today or tomorrow (got {same})",
          same in (0, 1))
    after_rounds = pe.estimate_days(conn, home, home, d0 * 1440 + 20 * 60)
    check(f"estimate: after the evening round it is tomorrow (got {after_rounds})",
          after_rounds == 1)

    far = None
    for cid, _n, _t in noble_travel._rulers():
        fort = pe.place_of_char(conn, cid)
        if fort and fort != home and pe._route_engine.get_route_between(
                home, fort, mode="mounted").get("success"):
            far = (cid, fort)
            break
    check("a far routable ruler exists", far is not None)
    if far is None:
        PL.close_world(db, conn)
        return
    rcid, rfort = far
    est = pe.estimate_days(conn, home, rfort, now)
    check(f"estimate: a far soul is at least a day (got {est})",
          est is not None and est >= 1)
    check("estimate: no road reads as next door (as _dispatch_rider hops it), never None",
          pe.estimate_days(conn, home, "no_such_place_xyz", now) in (1, 2))
    again = pe.estimate_days(conn, home, rfort, now)
    check("estimate: repeatable (no rng, no writes)", again == est)

    # --- send a real letter -------------------------------------------------
    res = post_api.send_letter(post_api.SendRequest(
        recipient_cid=rcid, body="A word across the realm."))
    lid = res["letter_id"]
    lt = pe.load_letter(conn, lid)
    check("send: narration names the days",
          "It should reach them in about" in res["narration"])
    check("send: eta_day is stamped on the letter",
          lt.get("eta_day") == d0 + (est or 0))
    sent_est = lt.get("eta_day", 0) - d0

    # --- drive the real journey, hour by hour -------------------------------
    landed = None
    t = 0
    cur_day = d0
    for _ in range(40 * 24):
        t += 60
        base = 600 + t
        day = d0 + base // 1440
        if day != cur_day:
            PL.set_clock(conn, minutes=base % 1440, plus_days=day - cur_day)
            cur_day = day
        else:
            PL.set_clock(conn, minutes=base % 1440)
        tick_engine._advance_journeys(60, [])
        pe.daily_pass(conn, day, [])
        pe._round_state["last"] = -10**9
        pe.on_tick(conn, home, {}, [])
        cur = pe.load_letter(conn, lid)
        if cur["state"] not in ("queued", "in_transit"):
            landed = day - d0
            break
    check(f"real journey: the letter landed (day +{landed})", landed is not None)
    if landed is not None:
        check(f"real journey: landed day +{landed} within 1 of estimate +{sent_est}",
              abs(landed - sent_est) <= 1)
    PL.close_world(db, conn)


if __name__ == "__main__":
    main()
    print(f"\n{len(PL.PASSED)} passed, {len(PL.FAILED)} failed")
    sys.exit(1 if PL.FAILED else 0)
