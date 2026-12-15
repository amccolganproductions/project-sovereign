"""TOWN WALLS AT COUNCIL probe (town-layout package P10 phase 6, D14, 2026-11-16; logs/townlay/p45/P10_6_brief.md).

A sitting gains GUESTS: with a town's walls on the agenda, that town's head (reeves.reeve_of create=True) sits at
the lord's table, is set down at the gate and walked to the hall (the moot's outsiders lane), goes home when the
sitting rises, and his hand counts on his own town's walls and on nothing else.
Opens ONLY a private world copy (run_probes.py):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_walls_council_probe

  G1  no motion, no guest: town_guests is empty, a minted sitting carries no 'guests', and attendees with no
      guests (and with a now_min whose sitting has none) is byte-for-byte today's list
  G2  a town-walls motion on the agenda names the town's head, a real living soul who HEADS that town
  G3  the minted sitting seats him (guest_of = his town), records him in 'guests', the cap held
  G4  a full table: he takes the chair of the lowest-precedence filler, who is excused; the cap held
  G5  the call: set down at the gate (outsiders, recorded with where he stood), summoned to the hall, his
      sheet queued to be written (the moot's _warm_cast)
  G6  the vote: his hand counts on his town's walls only (guest_hands_down, count, tally_out, the absent table's
      mechanical votes, the division roster's voters)
  G7  the close: his summons spent and he is sent back where he stood
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

from db import council_division as cdiv  # noqa: E402
from db import council_engine as ce  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import matters  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import order_engine as oe  # noqa: E402
from db import probe_harness  # noqa: E402
from db import reeves  # noqa: E402
import parley_session as ps  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)
    return bool(cond)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def dump(seated):
    return json.dumps(seated, sort_keys=True, default=str)


def det_of(ev):
    r = rows("MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev})
    return json.loads(r[0][0] or "{}") if r else {}


def run(conn):
    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
    if main.player_journey(conn):           # council_probe's setup: the lord off the road, under his roof
        conn.execute("MATCH (g:GameState) SET g.journeys = ''")
        main.seat_lord_indoors(conn)
    at = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"p": pid})
    if at and not main.character_locations.get(pid):
        main.character_locations[pid] = at[0][0]
    from db.household_generator import _fort_around
    fort = ie.fort_of_room(conn, main.character_locations.get(pid)) or _fort_around(conn, pid)
    if not check("F0 the player's fort is resolvable", bool(fort)):
        return
    ce.ensure_council(conn, pid)
    tid = matters.council_title_id(conn, pid, fort)
    if not check("F0 the lord has a council title", bool(tid)):
        return
    for it in matters.agenda(conn, tid):        # a clean agenda: the testbed's own items are not this probe's
        matters.untable(conn, tid, it["matter_id"])
    today = de.date_of_abs(de.now_abs(conn))
    days = [today + __import__("datetime").timedelta(days=i) for i in range(1, 15)]
    sits = [d for d in days if cs.is_council_day(d)]
    check("F0 two council days ahead", len(sits) >= 2)

    # ---- G1 no motion, no guest --------------------------------------------------------------------------
    base, base_ex = cs.attendees(conn, fort, pid)
    check("G1 no town-walls motion, no guest", cs.town_guests(conn, fort, pid) == [])
    check("G1 attendees(guests=[]) is byte-for-byte today's list",
          dump(cs.attendees(conn, fort, pid, guests=[])) == dump((base, base_ex)))
    ev0 = cs.mint_sitting(conn, fort, pid, sits[0])
    check("G1 a sitting is minted", bool(ev0))
    d0 = det_of(ev0) if ev0 else {}
    check("G1 ...and carries no 'guests' key", "guests" not in d0)
    check("G1 ...its seats are exactly the castle's table", d0.get("congregation") == [m["cid"] for m in base])
    at0 = cs.sitting_abs(sits[0])
    check("G1 attendees at that sitting's minute is byte-for-byte today's list",
          dump(cs.attendees(conn, fort, pid, at0 + 5)) == dump((base, base_ex)))
    check("G1 seated never exceeds SEAT_CAP", len(base) <= cs.SEAT_CAP)
    if ev0:
        cs.close(conn, ev0, {"probe": True}, at0)

    # ---- G2 a town's walls on the agenda ------------------------------------------------------------------
    towns = rows("MATCH (k:LocationNode)-[:CONTAINS]->(l:LocationNode) WHERE l.type = 'Settlement' "
                 "AND l.blob CONTAINS 'Town' RETURN l.id, l.name, k.id ORDER BY l.id LIMIT 1")
    if not check("F0 a town in the world", bool(towns)):
        return
    sid, sname, county = towns[0]
    got = matters.table(conn, tid, None, "start_work",
                        {"key": "town_walls", "county_id": county, "place_id": sid, "paid_by": "shared"})
    check("G2 the walls are tabled", got.get("ok"), str(got))
    guests = cs.town_guests(conn, fort, pid)
    reeve = reeves.reeve_of(conn, sid, create=False)
    check("G2 the motion names one guest: the town's head", len(guests) == 1
          and guests[0]["cid"] == reeve and guests[0]["place_id"] == sid, f"{guests} reeve={reeve}")
    real = rows("MATCH (c:Character {id: $c})-[:HEADS]->(l:LocationNode {id: $l}) "
                "WHERE coalesce(c.is_dead, false) = false RETURN c.name, c.dob", {"c": reeve, "l": sid})
    check("G2 ...a real living soul who HEADS the town, of known age", bool(real) and bool(real[0][1]))
    rname = real[0][0] if real else ""

    # ---- G3 the sitting seats him --------------------------------------------------------------------------
    ev1 = cs.mint_sitting(conn, fort, pid, sits[1])
    d1 = det_of(ev1) if ev1 else {}
    check("G3 the sitting records him as its guest", d1.get("guests") == [{"cid": reeve, "place_id": sid}], str(d1.get("guests")))
    seat = next((s for s in d1.get("seats") or [] if s.get("cid") == reeve), None)
    check("G3 ...seats him, marked of his town", bool(seat) and seat.get("guest_of") == sid)
    check("G3 ...the cap held", len(d1.get("seats") or []) <= cs.SEAT_CAP)
    seated_g = cs.attendees(conn, fort, pid, guests=guests)[0]
    if len(base) < cs.SEAT_CAP:
        check("G3 an open seat: the table is today's, then him",
              [m["cid"] for m in seated_g] == [m["cid"] for m in base] + [reeve])

    # ---- G4 a full table ----------------------------------------------------------------------------------
    if len(base) >= 3:
        old_cap = cs.SEAT_CAP
        cs.SEAT_CAP = len(base)
        try:
            full, ex = cs.attendees(conn, fort, pid, guests=guests)
            check("G4 a full table: he takes the last filler's chair",
                  [m["cid"] for m in full] == [m["cid"] for m in base[:-1]] + [reeve])
            check("G4 ...the filler is excused, and the cap held",
                  (base[-1].get("name") or "someone", "no seat at this sitting") in ex and len(full) == cs.SEAT_CAP)
        finally:
            cs.SEAT_CAP = old_cap

    # ---- G5 the call --------------------------------------------------------------------------------------
    warmed = []
    real_warm = ms._warm_cast
    ms._warm_cast = lambda c, cids: warmed.extend(cids) or True
    at1 = cs.sitting_abs(sits[1])
    locs = main.character_locations
    prior = locs.get(reeve)
    try:
        called = cs.call_the_table(conn, fort, at1 - cs.CALL_LEAD_MIN, locations=locs)
    finally:
        ms._warm_cast = real_warm
    d1 = det_of(ev1)
    check("G5 the table is called", bool(called))
    check("G5 he is set down at the gate, where he stood recorded",
          reeve in (d1.get("outsiders") or {}) and (d1["outsiders"][reeve] or "") == (prior or ""),
          f"{d1.get('outsiders')} prior={prior}")
    here = locs.get(reeve)
    check("G5 ...he is in the castle now", bool(here) and ie.fort_of_room(conn, here) == fort, f"at {here}")
    rec = (oe._load(conn) or {}).get(reeve) or {}
    check("G5 ...summoned to the hall", rec.get("kind") == "goto" and rec.get("room") == called.get("room_id"))
    check("G5 ...his sheet queued to be written (fit to speak)", reeve in warmed)
    print(f"  {rname}, guest of the sitting, called from {prior!r}, at {here!r}")

    # ---- G6 the vote --------------------------------------------------------------------------------------
    walls = {"kind": "start_work", "args": {"key": "town_walls", "place_id": sid, "paid_by": "shared"}}
    other = {"kind": "set_tax", "args": {"rate": 0.1}}
    others_walls = {"kind": "start_work", "args": {"key": "town_walls", "place_id": sid + "_x"}}
    check("G6 his hand counts on his own town's walls", cs.guest_hands_down(conn, ev1, walls) == set())
    check("G6 ...and not on another motion", cs.guest_hands_down(conn, ev1, other) == {reeve})
    check("G6 ...nor on another town's walls", cs.guest_hands_down(conn, ev1, others_walls) == {reeve})
    x = next((m["cid"] for m in base), None)
    votes = {reeve: "for", x: "against"}
    cdiv.note_hands_down(conn, ev1, other)
    c_other = cdiv.count(votes, [reeve, x])
    t_other = cdiv.tally_out(votes, [reeve, x], None, {}, "the tax")
    cdiv.note_hands_down(conn, ev1, walls)
    c_walls = cdiv.count(votes, [reeve, x])
    check("G6 count: off his walls his 'for' is not counted", c_other["tally"] == {"for": 0, "against": 1, "abstain": 0}
          and c_other["unrecorded"] == 0, str(c_other))
    check("G6 ...on his walls it is", c_walls["tally"]["for"] == 1 and c_walls["standing"] == "tied", str(c_walls))
    check("G6 tally_out leaves him off the yeas off his walls", t_other["yeas"] == [])
    av = cs._absent_votes(conn, ev1, [{"cid": reeve}, {"cid": x}], spec=other)
    av_w = cs._absent_votes(conn, ev1, [{"cid": reeve}, {"cid": x}], spec=walls)
    check("G6 the absent table's mechanical hands: his only on his walls", reeve not in av and reeve in av_w)
    cdiv.note_hands_down(conn, "", None)
    check("G6 a sitting without guests counts every hand as today",
          cdiv.count(votes, [reeve, x])["tally"]["for"] == 1)
    # the division roster (every in-person and absent division's voters) leaves his hand down off his walls
    seated_ids = [s["cid"] for s in d1.get("seats") or []]
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": reeve})   # as if written
    ps.set_formal(True, chair_id=d1.get("chair"), ev_id=ev1, ends_abs=at1 + 120, seated=seated_ids,
                  room_id=called.get("room_id") or "")
    try:
        ps.put_motion("the tax", other)
        _p, by_id, voters = cdiv.division_roster(main, conn, seated_ids, d1.get("chair"))
        check("G6 the roster: not a voter on another motion", reeve in by_id and reeve not in {v["id"] for v in voters},
              f"in by_id={reeve in by_id}")
        ps.put_motion("the walls", walls)
        _p, by_id, voters = cdiv.division_roster(main, conn, seated_ids, d1.get("chair"))
        check("G6 ...a voter on his town's walls", reeve in {v["id"] for v in voters})
    finally:
        ps.set_formal(False)
        cdiv.note_hands_down(conn, "", None)

    # ---- G7 the close -------------------------------------------------------------------------------------
    cs.close(conn, ev1, {"probe": True}, at1 + 120)
    rec = (oe._load(conn) or {}).get(reeve) or {}
    check("G7 the close spends his summons", not (rec.get("kind") == "goto" and rec.get("room") == called.get("room_id")))
    now_at = locs.get(reeve)
    check("G7 ...and sends him back where he stood (or on his way)",
          now_at == prior or reeve in ie.walking_cids() or ie.fort_of_room(conn, now_at or "") != fort,
          f"at {now_at!r}, was {prior!r}")

    # ---- the walls off the agenda: no guest again -----------------------------------------------------------
    matters.untable(conn, tid, got["item"]["matter_id"])
    check("G1 off the agenda, no guest", cs.town_guests(conn, fort, pid) == [])


def main_():
    probe_harness.assert_single_identity()
    try:
        run(main.conn)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("probe_ran_without_crashing", False, str(exc))
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main_())
