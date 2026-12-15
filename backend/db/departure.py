"""Scene teardown when the lord departs a place (set out, continue from a halt,
take ship, or capture at the lines).

One authoritative teardown shared by war_leaguer._sally_teardown,
travel_api._travel_set_out, travel_api.travel_continue, and passage.embark:
closes any open parley through main.post_parley_leave, releases holds and
pose_book bookings of the departing party, ends tails (including parked town
tails) and leaders, and optionally banks live bars.
"""

DEPART_NOTE_SET_OUT = "The lord set out on the road without me; I am done walking with them."
DEPART_NOTE_CONTINUE = "The lord went on with the journey and I stayed behind; I am done walking with them."
DEPART_NOTE_EMBARK = "The lord took ship and I stayed ashore; I am done walking with them."

RIDE_CUT_SHORT_HOW = "the ride was cut short"


def teardown_player_scene(conn, pid, *, note, bank=True, party=None) -> dict:
    """Close the lord's open parley, release his holds and the departing
    party's pose_book bookings, end his tails (including parked town tails)
    and leaders, and optionally bank live bars.

    The shared-state work waits for the pulse's lock (a request thread may
    wait: the pulse holds it across whole LLM turns) and never skips silently:
    a lock that never frees is logged loudly.

    Returns {"parley_closed": bool}.
    """
    from db import dungeon, handshake, idle_engine as ie, pose_book
    now = dungeon._now_min(conn)
    try:
        import mainref
        m = mainref.live_main()
    except Exception:
        m = None
    parley_closed = False
    if m is not None:
        try:
            if getattr(m, "conn", conn) is conn and any(
                c != pid for c in getattr(m, "active_parley_members", ())
            ):
                m.post_parley_leave()   # the single authoritative parley close
                parley_closed = True
        except Exception as exc:
            print(f"[departure] parley not closed: {exc}")
    try:
        with ie.pump_gate(timeout_s=120) as got:
            if not got:
                print("[departure] TEARDOWN NOT RUN: the pump lock stayed held 120 s; "
                      "tails/holds/seats/bars left standing")
                return {"parley_closed": parley_closed}
            departing = {c for c in (party or ()) if c}
            if pid:
                departing.add(pid)
            tails = set(ie.player_tails(parked=True))
            if pid:
                tails |= {c for c, n in list(ie._notes.items())
                          if n and (n.get("follow") or {}).get("abreast")
                          and (n.get("follow") or {}).get("t_cid") == pid}
            for cid in sorted(tails):
                ie._end_follow(conn, cid, now, note=(None if cid in departing else note))
            for cid in sorted(ie.player_leaders()):
                ie._end_lead(conn, cid, now, note=(None if cid in departing else note))
            _rel = handshake.release(conn, pid, now, player_id=pid, finish="finish")
            if _rel:
                try:
                    from db import dressing as _dr_dep
                    _locs_dep = getattr(m, "character_locations", None) if m is not None else None
                    _dr_dep.redress_many(
                        conn, [pid] + list(_rel.get("partners") or ()),
                        locations=_locs_dep)
                except Exception as exc:
                    print(f"[departure] redress skipped: {exc}")
            for cid in sorted(departing):
                try:
                    pose_book.release(conn, cid)
                except Exception as exc:
                    print(f"[departure] pose_book release skipped for {cid}: {exc}")
            if bank and m is not None:
                ie.bank_all_live(conn, now)
    except Exception as exc:
        print(f"[departure] loose ends not all closed: {exc}")
    return {"parley_closed": parley_closed}
