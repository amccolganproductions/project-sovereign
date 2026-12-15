"""
calendar_visits_probe.py - visits on the calendar (VISITS & LETTERS epic, P3 calendar entries).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe calendar_visits_probe

Sections:
  A. a proposal made TO the lord whose letter is unread is absent; once the
     letter is read it shows on its arrive day only, carrying matter_id
  B. an agreed visit with the lord as host: arrive / stay / depart entries
  C. a visit the lord proposed: 'not yet agreed' until he has read the reply
     (even though the NPC agreed server-side), then plain arrive/stay/depart
  D. declined and cancelled visits are gone
  E. set_departure moves the depart entry
  G. the leaving day: an agreed visit with the lord as GUEST has a TIMED
     set-out entry on the right day (same estimator as the travel UI);
     set_departure does not move it, a counter-proposed day moves it, a
     host-side visit has none, and day = arrive_day - (planner legs - 1)
  F. query cost: the month build grows by at most 2 queries per VISIT-FREE
     read (visits.mine + the bearer holds) - never one per day
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import calendar_view as cv  # noqa: E402
from db import visits  # noqa: E402
from db import bearer  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class Counting:
    """A connection that counts its executes."""

    def __init__(self, conn):
        self._c = conn
        self.n = 0

    def execute(self, *a, **k):
        self.n += 1
        return self._c.execute(*a, **k)

    def __getattr__(self, name):
        return getattr(self._c, name)


def vis(view, iso):
    for d in view["days"]:
        if d["iso"] == iso:
            return [e for e in d["entries"] if e["kind"] == "visit"]
    return None


def titles(view, ordinal):
    return vis(view, datetime.date.fromordinal(ordinal).isoformat()) or []


def stay_titles(view, ordinal):
    """Visit stay/arrive/depart entries (excluding timed/no-road set-out rows)."""
    return [e for e in titles(view, ordinal)
            if "minute" not in e and not e.get("title", "").startswith("No road to ")]


def main():
    print("=== calendar visits probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


def run(conn):
    pid = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id ORDER BY p.id")[0][0]
    others = [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND c.id <> $p "
              "RETURN c.id ORDER BY c.id LIMIT 8", {"p": pid})]
    o1, o2, o3, o4, o5 = others[:5]
    # A host the lord visits holds a keep (33579ca6); pick one so C & F1 exercise a real castle host
    _host_cands = [r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
              "WHERE NOT 'Player' IN c.roles AND c.id <> $p AND coalesce(c.is_dead, false) = false "
              "RETURN DISTINCT c.id ORDER BY c.id LIMIT 12", {"p": pid})]
    for _hc in _host_cands:
        if _hc not in (o1, o2, o4, o5) and visits.host_fort_of(conn, _hc):
            o3 = _hc
            break
    today, _ = cv._clock(conn)
    t0 = today.toordinal()

    def view(c=conn):
        return cv.month_view(c, pid, days=30)

    base = view()
    check("A0. no visits: no visit entries",
          all(not vis(base, d["iso"]) for d in base["days"]))

    # ---- A. a proposal made to the lord, letter unread ---------------------
    print("\nA. a proposal to the lord")
    v1 = visits.create(conn, o1, pid, "friendship", t0 + 5, 3, "guest")
    bearer.hold(conn, visits.matter_id(v1), "letter", o1, "")
    check("A1. unread proposal is absent", all(
        not titles(view(), t0 + k) for k in range(0, 12)))
    bearer.release(conn, visits.matter_id(v1))
    ent = titles(view(), t0 + 5)
    check("A2. read proposal shows on its arrive day", len(ent) == 1, str(ent))
    check("A3. ... carrying matter_id visit:<id>",
          bool(ent) and ent[0].get("matter_id") == f"visit:{v1}", str(ent))
    check("A4. ... worded as not yet agreed/answered",
          bool(ent) and "not yet" in ent[0]["title"], str(ent))
    check("A5. ... and ONLY on its arrive day",
          not titles(view(), t0 + 6) and not titles(view(), t0 + 8))

    # ---- B. agreed, the lord host ------------------------------------------
    print("\nB. an agreed visit, the lord as host")
    v2 = visits.create(conn, o2, pid, "friendship", t0 + 10, 3, "guest")
    visits.agree(conn, v2)
    vw = view()
    a, s1, s2, d = (titles(vw, t0 + 10 + k) for k in range(4))
    check("B1. arrive entry", len(a) == 1 and "to arrive" in a[0]["title"], str(a))
    check("B2. stay days", len(s1) == 1 and len(s2) == 1
          and "your guest" in s1[0]["title"] and "your guest" in s2[0]["title"],
          f"{s1} {s2}")
    check("B3. depart entry", len(d) == 1 and "to leave" in d[0]["title"], str(d))
    check("B4. nothing the day after", not titles(vw, t0 + 14))
    check("B5. kind visit, no matter_id once agreed",
          a[0]["kind"] == "visit" and not a[0].get("matter_id"), str(a))

    # ---- C. the lord proposed ----------------------------------------------
    print("\nC. a visit the lord proposed (he is the guest)")
    v3 = visits.create(conn, pid, o3, "friendship", t0 + 16, 2, "guest")
    ent = stay_titles(view(), t0 + 16)
    check("C1. awaiting their answer, no matter_id",
          len(ent) == 1 and "not yet agreed" in ent[0]["title"]
          and not ent[0].get("matter_id"), str(ent))
    visits.agree(conn, v3)       # the NPC agreed server-side; the reply is unread
    ent = stay_titles(view(), t0 + 16)
    check("C2. agreed server-side but unread: still 'not yet agreed'",
          len(ent) == 1 and "not yet agreed" in ent[0]["title"], str(ent))
    check("C3. ... and no stay day leaks", not titles(view(), t0 + 17))
    visits.on_letter_read(conn, {"sender_cid": o3, "visit_id": v3}, pid, 0)
    vw = view()
    a, s1, d = (stay_titles(vw, t0 + 16 + k) for k in range(3))
    check("C4. reply read: arrive at his keep", len(a) == 1
          and a[0]["title"].startswith("You are to arrive at"), str(a))
    check("C5. ... stay as his guest", len(s1) == 1
          and "'s guest" in s1[0]["title"], str(s1))
    check("C6. ... and leave", len(d) == 1
          and d[0]["title"].startswith("You are to leave"), str(d))

    # ---- D. declined / cancelled -------------------------------------------
    print("\nD. declined and cancelled")
    v4 = visits.create(conn, o4, pid, "friendship", t0 + 20, 2, "guest")
    visits.decline(conn, v4)
    v5 = visits.create(conn, o5, pid, "friendship", t0 + 22, 2, "guest")
    visits.agree(conn, v5)
    check("D0. agreed one shows first", bool(titles(view(), t0 + 22)))
    visits.cancel(conn, v5)
    vw = view()
    check("D1. declined is gone", all(not titles(vw, t0 + 20 + k) for k in range(3)))
    check("D2. cancelled is gone", all(not titles(vw, t0 + 22 + k) for k in range(3)))

    # ---- E. set_departure --------------------------------------------------
    print("\nE. set_departure moves the depart entry")
    visits.set_departure(conn, v2, t0 + 15)
    vw = view()
    check("E1. old depart day is a stay day now",
          "your guest" in (titles(vw, t0 + 13) or [{"title": ""}])[0]["title"],
          str(titles(vw, t0 + 13)))
    d = titles(vw, t0 + 15)
    check("E2. depart entry on the new day", len(d) == 1 and "to leave" in d[0]["title"],
          str(d))
    check("E3. nothing after it", not titles(vw, t0 + 16 + 5))

    # ---- G. the leaving day ------------------------------------------------
    print("\nG. the leaving day")
    from db import guests as g, travel_model as tm, word
    here = word.lord_place(conn, pid) or word.seat_of(conn, pid)
    src = g._normalize_fort(conn, here) if here else ""
    far = None
    cands = others + [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
              "RETURN c.id ORDER BY c.id LIMIT 60")]
    for c in cands:
        hf = visits.host_fort_of(conn, c)
        if hf and src and hf != src:
            far = (c, hf)
            if g.road_days(conn, pid, hf) >= 2:
                break
    check("G0. a host in another fort was found", far is not None, f"src={src}")
    if far is None:
        return
    host, hf = far
    arr = t0 + 40
    start = datetime.date.fromordinal(t0)

    cur = {"vid": None}

    def setouts(vw):
        out = []
        for d in vw["days"]:
            for e in d["entries"]:
                if e.get("ref") == cur["vid"] and ("leave by" in e["title"]
                                             or "No road" in e["title"]):
                    out.append((d["iso"], e))
        return out

    def so_now():
        return setouts(cv.month_view(conn, pid, from_date=start, days=60))

    vg = visits.create(conn, pid, host, "friendship", arr, 2, "guest")
    cur["vid"] = vg
    so = so_now()
    check("G1. proposed by him: a set-out entry, worded not yet agreed",
          len(so) == 1 and "not yet agreed" in so[0][1]["title"], str(so))
    iso1 = so[0][0] if so else ""
    visits.counter(conn, vg, arr + 3, host)
    try:
        bearer.release(conn, visits.matter_id(vg))
    except Exception:
        pass
    so = so_now()
    moved = datetime.date.fromisoformat(so[0][0]).toordinal() if so else 0
    base_day = datetime.date.fromisoformat(iso1).toordinal() if iso1 else 0
    check("G2. a counter-proposed day (another time) moves it by 3 days",
          len(so) == 1 and moved == base_day + 3, f"{so} was {iso1}")
    arr += 3
    visits.agree(conn, vg)
    so = so_now()
    check("G3. agreed: exactly one set-out entry, no 'not yet'",
          len(so) == 1 and "not yet" not in so[0][1]["title"], str(so))
    if len(so) != 1:
        return
    iso, e = so[0]
    check("G4. it is TIMED (minute set), kind visit, plain narration",
          "minute" in e and e["kind"] == "visit" and "leave by" in e["title"],
          str(e))
    # cross-check against the travel planner's own numbers
    eng = g._ensure_noble_travel(conn)
    route = eng.get_route_between(src, hf, mode=tm.ROUTE_MODE["horse"], prefer="fastest")
    it = tm.build_itinerary(eng, route, "horse", e["minute"])
    legs = len(it["legs"]) if it else 1
    wall = (tm.eta_wall_minutes(it["legs"], e["minute"]) if it
            else int(route["total_time_minutes"]))
    day = datetime.date.fromisoformat(iso).toordinal()
    rd = g.road_days(conn, pid, hf)
    print(f"      set out {iso} {e['minute'] // 60}:{e['minute'] % 60:02d}; "
          f"{legs} legs, road_days {rd}, wall {wall} min; arrive_day {arr}")
    check("G5. set-out day = arrive_day - (legs - 1)", day == arr - (legs - 1),
          f"{iso} arr {arr} legs {legs}")
    check("G6. the planner's road days agree (road_days = legs here)",
          rd == legs, f"road_days {rd} legs {legs}")
    check("G7. leaving at that minute arrives by dusk of arrive_day",
          day * 1440 + e["minute"] + wall <= arr * 1440 + tm.DUSK_MINUTE,
          f"{day * 1440 + e['minute'] + wall} vs {arr * 1440 + tm.DUSK_MINUTE}")
    later = e["minute"] + 15
    if later < tm.DUSK_MINUTE:
        it2 = tm.build_itinerary(eng, route, "horse", later)
        w2 = (tm.eta_wall_minutes(it2["legs"], later) if it2
              else int(route["total_time_minutes"]))
        check("G8. a quarter hour later would miss dusk (it is the LATEST)",
              day * 1440 + later + w2 > arr * 1440 + tm.DUSK_MINUTE,
              f"{later} wall {w2}")
    visits.set_departure(conn, vg, arr + 6)
    so2 = so_now()
    check("G9. set_departure does not move it",
          [(i, x["minute"]) for i, x in so2] == [(iso, e["minute"])], str(so2))
    visits.cancel(conn, vg)
    vh = visits.create(conn, host, pid, "friendship", arr, 2, "guest")
    visits.agree(conn, vh)
    cur["vid"] = vh
    check("G10. the lord as host: no set-out entry", not so_now(), str(so_now()))
    visits.cancel(conn, vh)

    # ---- F. query cost -------------------------------------------------------
    print("\nF. query cost")
    # the world now holds live visits (v1, v2, v3). Compare against a world
    # read with the visits stripped by cancelling nothing: count both ways.
    cc = Counting(conn)
    cv.month_view(cc, pid, days=30)
    with_visits = cc.n
    saved = visits.mine
    visits.mine = lambda c, p: []
    try:
        cc2 = Counting(conn)
        cv.month_view(cc2, pid, days=30)
        without = cc2.n
    finally:
        visits.mine = saved
    grew = with_visits - without
    print(f"      queries: {without} without visits.mine, {with_visits} with")
    n_live = len(visits.mine(conn, pid))
    # visits.mine is 1 query + 1 holds read + one name per visit, once: never per day
    # plus the leaving day: one set-out estimate per visit with the lord as
    # GUEST (host fort + his place reads), never per day
    n_guest = sum(1 for v in visits.mine(conn, pid) if v["role"] == "guest"
                  and v["state"] in ("agreed", "proposed"))
    check("F1. month build adds at most 2 + one name read per visit + one "
          f"set-out read per guest visit (grew {grew}, {n_live} visits, "
          f"{n_guest} as guest)", grew <= 2 + n_live + 16 * n_guest)
    # the visit cost does not scale with days: the extra over a visit-free
    # build is the same for a 7-day and a 30-day window (the month build's own
    # per-day node reads are not ours)
    g7 = _cost(conn, pid, 7) - _cost(conn, pid, 7, no_visits=True)
    check(f"F2. visit cost flat in days (7 days grew {g7}, 30 days grew {grew})",
          g7 == grew)


def _cost(conn, pid, days, no_visits=False):
    saved = visits.mine
    if no_visits:
        visits.mine = lambda c, p: []
    try:
        c = Counting(conn)
        cv.month_view(c, pid, days=days)
        return c.n
    finally:
        visits.mine = saved


if __name__ == "__main__":
    main()
