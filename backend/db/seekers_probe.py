"""Where the departed go (macro-economy M1b) - seekers.daily, noble_travel's seek_service branch,
council_engine.appoint's take-on hook, contracts._move_to_household, finance_military's desertion call.

Verifies, on a world COPY, with real NPC courts and real souls:
1. SEEKS SERVICE. A released attendant (a departure record from seekers.leave_service) rides ONE WAY to a
   court that PAYS and has an open seat (registered through tick_engine.register_journey, kind npc_visit,
   visit reason seek_service), not to a court retrenched under its reserve; on arrival he is lodged in the
   keep as a noble_visits row of reason seek_service. The visits' MAX_ACTIVE_TRIPS does not count him.
2. HE IS A CANDIDATE. council_engine.appoint_candidates at that court lists him for the open seat.
3. noble_travel NEVER SENDS HIM HOME: with his row overdue, daily_pass builds no npc_return journey, leaves
   the row, and asks the player along for no one (no pending invite).
4. TAKEN ON. council_engine.appoint seats him: his visit row is gone, contracts._move_to_household was the
   door (home_id, LOCATED_IN, council_of at the lord's keep), his departure record is resolved.
   The daily pass also takes a lodged seeker onto a vacant seat (the lord's own hiring).
5. NOT TAKEN. A season lodged unplaced he moves on ONCE to the next paying court, then (a season later)
   SETTLES in a town: a commoner as a townsman, a NOBLE still a noble (is_noble never cleared), home_id and
   LOCATED_IN in a Settlement or Village, no visit row.
6. GOING HOME. A man with kin keeping a household elsewhere (and the roll) rides to them and is taken in
   there at once (resolved 'home').
7. A KNIGHT WHO DESERTS UNPAID (finance_military.month_step) becomes a seeker.
8. NOBODY VANISHES: every departed soul ends with a LOCATED_IN; an old world with no seekers store has
   nothing to route; a save mid-journey resumes (the journey row persists, the pass leaves him riding).

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe seekers_probe
"""
import datetime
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import tick_engine  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="seekers_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "seekers_probe"))
            ph.assert_single_identity()
            run(conn)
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


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def loc_of(conn, cid):
    r = rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id",
             {"c": cid})
    return r[0][0] if r else None


def home_of(conn, cid):
    r = rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": cid})
    return r[0][0] if r else ""


def type_of(conn, lid):
    r = rows(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.type", {"l": lid})
    return r[0][0] if r else ""


def journeys_of(cid):
    return [j for j in tick_engine._load_journeys() if j.get("char_id") == cid]


def drop_journeys(cid):
    tick_engine._save_journeys([j for j in tick_engine._load_journeys() if j.get("char_id") != cid])


def arrive(nt, cid, today):
    """What the tick does when a seeker's road ends: drop the journey row and open the residency."""
    js = journeys_of(cid)
    if not js:
        return None
    j = js[0]
    drop_journeys(cid)
    nt.on_arrival(nt._conn, j, [], today)
    return j



def deed_rows(conn, kind):
    """[(deed id, facts, {cid: role})] of every deed of `kind`, by id."""
    out = []
    for did, facts in rows(conn, "MATCH (d:Deed) WHERE d.kind = $k RETURN d.id, d.facts ORDER BY d.id", {"k": kind}):
        roles = {c: r for c, r in rows(
            conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) RETURN c.id, r.role", {"d": did})}
        out.append((did, facts or "", roles))
    return out


def word_events(conn, kind):
    """ids of the Word's event nodes for `kind` (word.send_word's template key)."""
    return [r[0] for r in rows(conn, "MATCH (e:EventNode) WHERE e.template_key = $t RETURN e.id ORDER BY e.id",
                               {"t": f"word_{kind}"})]


def run(conn):
    import json
    from db import contracts, council_engine as ce, finance_engine as fe, household_roles as hr
    from db import knights, lieges, noble_travel as nt, officer_missions as om, ruler_ai as ra
    from db import seekers as sk
    from db.travel_routing import RouteEngine

    locations = ph.wire(conn)
    import travel_api
    engine = RouteEngine(conn)
    nt.configure(conn, engine)
    travel_api.configure(conn, engine, set_room=locations.__setitem__, enrich=lambda cid: None)
    pid = lieges.player_id(conn)
    from db import econ
    w_ord, w_date = econ.world_date(conn)
    today = w_ord + 5
    sk.GO_HOME_BASE, sk.GO_HOME_OLD, sk.GO_HOME_HOMESICK = 0, (), (-10 ** 6, 0)   # no one goes home unasked
    sk.TAKE_ON_PER_100 = 0                                                          # no lord hires by luck

    # ---- setup: courts
    courts = []
    for cid, _n, _t in sorted(nt._rulers(), key=lambda r: r[0]):
        f = nt._fort_of(cid)
        if f and cid != pid:
            courts.append((cid, f))
    seen, uniq = set(), []
    for cid, f in courts:
        if f not in seen:
            seen.add(f)
            uniq.append((cid, f))
    check("0 setup: the world offers at least four NPC courts in distinct forts", len(uniq) >= 4, str(len(uniq)))
    if len(uniq) < 4:
        return

    def free_souls(fort, noble):
        out = []
        cm = hr._char_map(conn, sorted(hr._fort_resident_ids(conn, fort)))
        rulers = lieges.rulers_among(conn, list(cm))
        for cid in sorted(cm):
            c = cm[cid]
            if c["dead"] or cid == pid or cid in rulers or c["council_of"] or c["serves_cid"]:
                continue
            if "Player" in c["roles"] or "Household Knight" in c["roles"] or c["is_noble"] != noble:
                continue
            if hr._age_on(c["dob"], w_date) is None or hr._age_on(c["dob"], w_date) < 20:
                continue
            out.append(cid)
        return out

    A = max(uniq, key=lambda cf: len(free_souls(cf[1], False)))
    rest = [cf for cf in uniq if cf != A]
    B, C, D = rest[0], rest[1], rest[2]
    lordA, fortA = A
    lordB, fortB = B
    lordC, fortC = C
    lordD, fortD = D

    st = fe._load_state(conn)
    all_hosts = [r[0] for r in nt._rulers()]

    def set_pays(pay_hosts):
        """ruler_ai's reserve reading: under_m 0 = at or over the reserve; 1 = under it."""
        s = fe._load_state(conn)
        rulers = s.setdefault("ruler_ai", {}).setdefault("rulers", {})
        for h in all_hosts:
            tid = sk._top_title_of(conn, s, h)
            if not tid:
                continue
            rm = rulers.setdefault(tid, {})
            rm["holder"] = h
            rm["under_m"] = 0 if h in pay_hosts else 1
        fe._save_state(conn, s)

    for h in (lordB, lordC, lordD):
        ce.ensure_council(conn, h)

    def vacate(lord, n=1):
        """Leave `n` lay seats empty at `lord`'s court (the non-kin holders put out, no insult)."""
        s = fe._load_state(conn)
        kin = ra._ruler_kin_ids(conn, lord)
        out = []
        for seat in ra.COUNCIL_LAY_SEATS:
            h = om.seat_holder(conn, lord, seat)
            if h and h not in kin and len(out) < n:
                ce.dismiss_officer(conn, lord, seat, cid=h, insult=False, grace=False, day=today, state=s)
                out.append((seat, h))
            elif not h:
                out.append((seat, ""))
        fe._save_state(conn, s)
        return out

    vac_B = vacate(lordB, 2)
    vac_C = vacate(lordC, 1)
    check("0 setup: courts B and C have vacant lay seats", len(vac_B) >= 1 and len(vac_C) >= 1)
    seat_B = vac_B[0][0]

    # ---- setup: souls to release from court A
    commoners = free_souls(fortA, False)
    nobles = free_souls(fortA, True)
    check("0 setup: court A houses free commoners", len(commoners) >= 3, str(len(commoners)))
    if len(commoners) < 3:
        return
    X, Y, W = commoners[0], commoners[1], commoners[2]
    if nobles:
        Z = nobles[0]
    else:
        Z = commoners[3] if len(commoners) > 3 else W
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true", {"c": Z})

    def depart(cid, lord, why="retrenched", day=None):
        s = fe._load_state(conn)
        sk.leave_service(conn, s, cid, lord, why, int(day if day is not None else today - 2))
        fe._save_state(conn, s)

    def rec_of(cid):
        return (fe._load_state(conn).get(sk.STORE_KEY) or {}).get(cid) or {}

    def run_daily(day):
        n = sk.daily(conn, day, nt)
        return n

    # ---- 1 seeks service: only B pays and has a post (C has a seat but is broke; D, A not considered)
    set_pays({lordB})
    depart(X, lordA)
    base_active = sum(1 for j in tick_engine._load_journeys() if str(j.get("kind", "")).startswith("npc_"))
    run_daily(today)
    js = journeys_of(X)
    rec = rec_of(X)
    check("1a a released man takes the road: ONE journey, npc_visit, reason seek_service, to the paying court",
          len(js) == 1 and js[0].get("kind") == "npc_visit" and js[0].get("to") == fortB
          and (js[0].get("visit") or {}).get("reason") == sk.SEEK_REASON, str(js and js[0].get("to")))
    check("1b he is not sent to the court retrenched under its reserve (C has a vacant seat but cannot pay)",
          js and js[0].get("to") != fortC)
    check("1c his record is riding with the destination written",
          rec.get("phase") == "riding" and rec.get("host") == lordB and rec.get("fort") == fortB, str(rec))
    check("1d the seeker's road does not count against the visits' trip cap",
          nt._seek_of(js[0]) and sum(1 for j in tick_engine._load_journeys()
                                     if str(j.get("kind", "")).startswith("npc_") and not nt._seek_of(j))
          == base_active)
    check("1e he is not lodged yet and still has his place at court A",
          sk.seek_row(conn, X) is None and loc_of(conn, X) is not None)
    # a save made mid-journey resumes: the pass leaves a riding man alone, the journey row persists
    run_daily(today + 1)
    check("1f a world saved mid-journey resumes: tomorrow he is still riding, one journey, no second record",
          len(journeys_of(X)) == 1 and rec_of(X).get("phase") == "riding")

    arrive(nt, X, today + 3)
    run_daily(today + 3)
    row = sk.seek_row(conn, X)
    check("1g on arrival he is lodged: one noble_visits row of reason seek_service at B's fort",
          row is not None and row.get("dest") == fortB and rec_of(X).get("phase") == "lodged", str(row))
    check("1h he sleeps under B's roof (his place is inside B's fort)", knights.fort_of_node(conn, loc_of(conn, X)) == fortB,
          f"{loc_of(conn, X)} -> {knights.fort_of_node(conn, loc_of(conn, X))} vs {fortB} keepB={nt._keep_structure(fortB)} keepA={nt._keep_structure(fortA)} hr={hr.fort_of(conn, X)}")

    # ---- 2 he is a candidate
    cands = ce.appoint_candidates(conn, lordB, seat_B, day=today + 3, cap=10 ** 6)["candidates"]
    check("2 appoint_candidates at B lists the lodged seeker for the vacant seat",
          any(c["cid"] == X for c in cands))

    # ---- 3 noble_travel never sends him home / invites the player
    vs = nt._load_visits()
    for v in vs:
        if v.get("leader") == X:
            v["depart_day"] = 0                       # long overdue: a guest would saddle up now
    nt._save_visits(vs)
    nt.clear_invite()
    nt._set_cursor_day(today + 3)
    nt.daily_pass(today + 4, [])
    ret = [j for j in tick_engine._load_journeys() if j.get("char_id") == X]
    check("3a daily_pass builds no road home for a seeker and keeps his row",
          not ret and sk.seek_row(conn, X) is not None, str(ret))
    check("3b daily_pass never asks the player along for him", nt.pending_invite() is None
          and not (sk.seek_row(conn, X) or {}).get("invited"))

    # ---- 4 taken on through appoint -> _move_to_household
    calls = []
    orig = contracts._move_to_household
    contracts._move_to_household = lambda c, l, x: (calls.append((l, x)), orig(c, l, x))[1]
    try:
        out = ce.appoint(conn, lordB, seat_B, X, day=today + 5)
    finally:
        contracts._move_to_household = orig
    keepB = knights.keep_of_fort(conn, fortB) or fortB
    check("4a appoint seats the seeker", out.get("ok") is True, str(out))
    check("4b his visit row is gone", sk.seek_row(conn, X) is None)
    check("4c contracts._move_to_household was the door, for this lord and this man", (lordB, X) in calls, str(calls))
    check("4d home_id and LOCATED_IN are B's keep; he sits on B's council",
          home_of(conn, X) == keepB and loc_of(conn, X) == keepB
          and rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": X})[0][0] == lordB,
          f"{home_of(conn, X)} {loc_of(conn, X)} keep={keepB}")
    check("4e his departure record is resolved", rec_of(X).get("resolved") is True and rec_of(X).get("how") == "taken",
          str(rec_of(X)))
    # the lord's own hiring: with the roll certain, the daily pass seats a lodged seeker on a vacant seat
    # at a court where his nepotism roll does not seat a kinsman first
    sk.TAKE_ON_PER_100 = 100
    vacate(lordD, 2)
    pick = None
    for hostH, fortH in ((lordB, fortB), (lordC, fortC), (lordD, fortD)):
        for seatH in [s_ for s_ in ra.COUNCIL_LAY_SEATS if not om.seat_holder(conn, hostH, s_)]:
            if not sk._kin_first(conn, hostH, seatH):
                pick = (hostH, fortH, seatH)
                break
        if pick:
            break
    check("4f setup: a court with a vacant seat the lord's kin do not claim first", pick is not None)
    if pick:
        hostH, fortH, seatH = pick
        set_pays({hostH})
        depart(W, lordA, day=today + 5)
        run_daily(today + 6)
        arrive(nt, W, today + 8)
        run_daily(today + 8)                              # lodges him
        run_daily(today + 9)                              # the lord's roll
        seated = rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": W})[0][0]
        check("4f the daily pass takes a lodged seeker onto a vacant seat: seated, row gone, record resolved",
              seated == hostH and sk.seek_row(conn, W) is None and rec_of(W).get("resolved") is True
              and home_of(conn, W) == (knights.keep_of_fort(conn, fortH) or fortH),
              f"seated={seated} host={hostH} rec={rec_of(W)}")
    sk.TAKE_ON_PER_100 = 0
    # ---- 4g ensure_council takes a lodged seeker before it mints a stranger
    check("4g setup: souls enough and a vacant seat to test ensure_council", bool(pick) and len(commoners) >= 8,
          f"{len(commoners)}")
    if pick and len(commoners) >= 8:
        V = commoners[-1]
        vacate(hostH, 2)
        vac = [s_ for s_ in ra.COUNCIL_LAY_SEATS if not om.seat_holder(conn, hostH, s_)]
        if vac:
            set_pays({hostH})
            depart(V, lordA, day=today + 9)
            run_daily(today + 10)
            arrive(nt, V, today + 12)
            run_daily(today + 12)
            before = {s_: om.seat_holder(conn, hostH, s_) for s_ in vac}
            made = ce.ensure_council(conn, hostH)
            check("4g ensure_council seats the lodged seeker in a vacant seat instead of minting a stranger",
                  any(c == V for _r, c in made) and sk.seek_row(conn, V) is None
                  and rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')",
                           {"c": V})[0][0] == hostH, f"made={made} vac={before}")
            run_daily(today + 13)
            check("4g his departure record closes on the next pass", rec_of(V).get("resolved") is True, str(rec_of(V)))

    # ---- 5 not taken: moves on once, then settles (commoner Y, noble Z)
    vacate(lordB, 3)
    vacate(lordC, 3)
    set_pays({lordB})                                     # only B pays: both lodge at B, one fixture drives both
    for who in (Y, Z):
        depart(who, lordA, day=today + 9)
    run_daily(today + 10)
    for who in (Y, Z):
        arrive(nt, who, today + 11)
    run_daily(today + 11)
    first_fort = {who: (sk.seek_row(conn, who) or {}).get("dest") for who in (Y, Z)}
    check("5a both are lodged at a paying court with a post",
          all(first_fort[w] in (fortB, fortC) for w in (Y, Z)), str(first_fort))
    # a season on: the court that lodged them can no longer pay, the other one still can
    other_of = {fortB: (lordC, fortC), fortC: (lordB, fortB)}
    season = today + 11 + sk.SEASON_DAYS
    # daily() steps EVERY seeker each call, so one pass with one pays-set: B (their court) can no longer pay, C can
    set_pays({lordC})
    run_daily(season)
    moved = {who: journeys_of(who) for who in (Y, Z)}
    check("5b a season unplaced he moves on ONCE to the other paying court",
          all(len(moved[w]) == 1 and (moved[w][0].get("to") == other_of[first_fort[w]][1]) for w in (Y, Z))
          and all(rec_of(w).get("tries") == 2 for w in (Y, Z)),
          str({w: (moved[w] and moved[w][0].get("to"), rec_of(w).get("tries")) for w in (Y, Z)}))
    check("5c the first lodging row is dropped",
          all(sk.seek_row(conn, w) is None for w in (Y, Z)))
    for who in (Y, Z):
        arrive(nt, who, season + 2)
    run_daily(season + 2)
    check("5d they lodge at the second court", all((sk.seek_row(conn, w) or {}).get("dest") ==
                                                   other_of[first_fort[w]][1] for w in (Y, Z)))
    set_pays(set())
    run_daily(season + 2 + sk.SEASON_DAYS)
    for who in (Y, Z):
        town = home_of(conn, who)
        check(f"5e {'noble' if who == Z else 'commoner'} settles: home and place are a town, no visit row",
              rec_of(who).get("settled") is True and type_of(conn, loc_of(conn, who)) in ("Settlement", "Village")
              and loc_of(conn, who) == town and sk.seek_row(conn, who) is None,
              f"{loc_of(conn, who)} {type_of(conn, loc_of(conn, who))} home={town} rec={rec_of(who)}")
    isn = rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, false)", {"c": Z})[0][0]
    check("5f a noble who settles is still a noble (a landless gentleman, never a commoner)", isn is True)

    # ---- 6 going home: a man with kin keeping a household elsewhere
    set_pays({lordB})
    kin_son = None
    for cid in commoners[4:] + commoners[:1]:
        if cid not in (X, Y, W) and cid != commoners[-1]:
            kin_son = cid
            break
    kin_son = kin_son or commoners[min(4, len(commoners) - 1)]
    if kin_son in (X, Y, W, Z):
        kin_son = None
    check("6 setup: a soul to send home", kin_son is not None)
    if kin_son:
        conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) CREATE (k)-[:IS_CHILD_OF]->(p)",
                     {"k": kin_son, "p": lordD})
        sk.GO_HOME_BASE = 100
        depart(kin_son, lordA, day=today + 200)
        run_daily(today + 201)
        jh = journeys_of(kin_son)
        check("6a he rides to his kin's household, not to a court seeking a post",
              len(jh) == 1 and jh[0].get("to") == fortD and (jh[0].get("visit") or {}).get("goal") == "home",
              str(jh and jh[0].get("to")))
        arrive(nt, kin_son, today + 203)
        run_daily(today + 203)
        run_daily(today + 204)
        keepD = knights.keep_of_fort(conn, fortD) or fortD
        check("6b he is taken in at once: resolved 'home', homed at his kin's keep, no visit row",
              rec_of(kin_son).get("how") == "home" and home_of(conn, kin_son) == keepD
              and sk.seek_row(conn, kin_son) is None, f"{rec_of(kin_son)} {home_of(conn, kin_son)} {keepD}")
        sk.GO_HOME_BASE = 0

    # ---- 7 a knight who deserts unpaid becomes a seeker
    from db import finance_military as fmil
    ptid = knights.top_title_of(conn, pid)
    knight_cid = None
    if ptid:
        pfort = knights.seat_fort_of(conn, ptid)
        homes = knights.seat_homes(conn, pfort) if pfort else []
        pool = [c for c in commoners[5:] if c not in (X, Y, W, Z, kin_son) and c != commoners[-1]]
        if homes and pool:
            knight_cid = pool[0]
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Resident', 'Household', 'Household Knight'], "
                         "c.home_id = $h", {"c": knight_cid, "h": homes[0]})
    check("7 setup: a household knight of the player's hall", knight_cid is not None)
    if knight_cid:
        s7 = fe._load_state(conn)
        s7.setdefault("arrears", {})[ptid] = 5
        title = {"id": ptid, "tier": "Count", "holder": pid, "is_player": True}
        gone = False
        for dd in range(0, 60):
            fmil.month_step(conn, s7, title, {"day_ord": today + 300 + dd, "month_key": f"m{dd}"})
            if (s7.get(sk.STORE_KEY) or {}).get(knight_cid):
                gone = True
                break
        r7 = (s7.get(sk.STORE_KEY) or {}).get(knight_cid) or {}
        check("7 the deserting knight is recorded as a seeker (why 'deserted', from the player's lord)",
              gone and r7.get("why") == "deserted" and r7.get("lord") == pid, str(r7))

    # ---- 8 nobody vanishes; an old world has nothing to route
    departed = sorted((fe._load_state(conn).get(sk.STORE_KEY) or {}))
    missing = [c for c in departed if loc_of(conn, c) is None]
    check("8a every departed soul still has a LOCATED_IN", not missing and len(departed) >= 4, f"{missing} {len(departed)}")
    s8 = fe._load_state(conn)
    s8.pop(sk.STORE_KEY, None)
    fe._save_state(conn, s8)
    check("8b a world with no seekers store routes nothing", sk.daily(conn, today + 400, nt) == 0)

    # ---- 9 ensure_council does not hand a seat back to the man let go of it
    ctest = lordB
    ce.ensure_council(conn, ctest)
    saved = (ce._NEPOTISM_P, sk.lodged_for, ce._appointable_kin)
    try:
        ce._NEPOTISM_P = 0.0
        sk.lodged_for = lambda *a, **k: None

        def put_out(seat, insult=True):
            h = om.seat_holder(conn, ctest, seat)
            s_ = fe._load_state(conn)
            r_ = ce.dismiss_officer(conn, ctest, seat, cid=h, insult=insult, grace=False, day=today, state=s_)
            fe._save_state(conn, s_)
            return h, r_

        # 9a the deterministic mint of (lord, role) is put out, then the seat is refilled
        m1, r1 = put_out("marshal")
        ce.ensure_council(conn, ctest)
        m2 = om.seat_holder(conn, ctest, "marshal")
        h1, _r = put_out("marshal")
        ce.ensure_council(conn, ctest)
        m3 = om.seat_holder(conn, ctest, "marshal")
        check("9a a dismissed marshal (deterministic mint) is not reseated by ensure_council; a NEW man sits",
              bool(r1.get("ok")) and bool(m2) and bool(m3) and m3 != h1 and m3 != m1,
              f"m1={m1} m2={m2} h1={h1} m3={m3}")
        check("9a' the man put out lives and sits nowhere on this council",
              rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
                   {"c": h1})[0][0] is False
              and h1 not in [om.seat_holder(conn, ctest, s_) for s_ in ra.COUNCIL_LAY_SEATS])
        # 9d a fresh vacancy still mints the deterministic soul (replayable)
        import zlib as _z
        rkey = f"council|{ctest}|Probe Role"
        want = f"ch_{_z.crc32(rkey.encode()) & 0xFFFFFFFF:08x}{_z.crc32((rkey + '|salt').encode()) & 0xFFFF:04x}"
        got1 = ce._mint_officer(conn, ctest, ce._ruler_seat(conn, ctest), "Probe Role", (None, None, None))
        got2 = ce._mint_officer(conn, ctest, ce._ruler_seat(conn, ctest), "Probe Role", (None, None, None))
        check("9d a fresh vacancy still mints the deterministic id, and replays to the same man",
              got1 == want and got2 == want, f"{got1} {got2} {want}")

        # 9b a dismissed kinsman who wins the nepotism roll is not reseated
        pool9 = [c for c in free_souls(fortA, False) if c not in (X, Y, W, Z)] + \
                [c for c in free_souls(fortB, False)]
        if len(pool9) >= 2:
            K, K2 = pool9[0], pool9[1]
            ce._NEPOTISM_P = 2.0
            ce._appointable_kin = lambda *a, **k: [(K, "Male")]
            put_out("marshal")
            ce.ensure_council(conn, ctest)
            check("9b control: the kinsman wins the keyed nepotism roll and is seated",
                  om.seat_holder(conn, ctest, "marshal") == K, str(om.seat_holder(conn, ctest, "marshal")))
            put_out("marshal")
            ce.ensure_council(conn, ctest)
            now_m = om.seat_holder(conn, ctest, "marshal")
            check("9b a dismissed kinsman is NOT reseated by the nepotism roll", now_m != K, f"{now_m} K={K}")
            # 9c retrenched and sent seeking service (no insult, no deed): not reseated either
            ce._appointable_kin = lambda *a, **k: [(K2, "Male")]
            put_out("chancellor")
            ce.ensure_council(conn, ctest)
            check("9c control: the second kinsman is seated as chancellor",
                  om.seat_holder(conn, ctest, "chancellor") == K2, str(om.seat_holder(conn, ctest, "chancellor")))
            put_out("chancellor", insult=False)
            s_ = fe._load_state(conn)
            sk.leave_service(conn, s_, K2, ctest, "retrenched", today)
            fe._save_state(conn, s_)
            ce.ensure_council(conn, ctest)
            check("9c a man retrenched and sent seeking service is not reseated when the pause lifts",
                  om.seat_holder(conn, ctest, "chancellor") not in (K2, None, ""),
                  str(om.seat_holder(conn, ctest, "chancellor")))
        else:
            check("9b setup: two free souls for the kinsmen", False, str(len(pool9)))
    finally:
        ce._NEPOTISM_P, sk.lodged_for, ce._appointable_kin = saved

    # ---- 10 the left_service deed (a servant; never a knight) and the player's word
    from db import wages_pay
    servants = [r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
              "AND NOT 'Knight' IN c.roles AND NOT 'Household Knight' IN c.roles AND c.id <> $p "
              "RETURN c.id ORDER BY c.id LIMIT 3", {"p": pid or ""})]
    knights_ = [r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND 'Knight' IN c.roles "
              "RETURN c.id ORDER BY c.id LIMIT 1")]
    if len(servants) >= 2:
        sv, lord10 = servants[0], servants[1]
        s10 = {}
        sk.leave_service(conn, s10, sv, lord10, "unpaid", today)
        sk.leave_service(conn, s10, sv, lord10, "unpaid", today)
        ls = [d for d in deed_rows(conn, "left_service") if d[2].get(sv) == "actor" and d[2].get(lord10) == "lord"]
        check("10a leave_service mints ONE left_service deed (servant actor, lord 'lord', 'wages unpaid'), once on a replay",
              len(ls) == 1 and "what:wages unpaid" in ls[0][1], str(ls))
        if knights_:
            n0 = len(deed_rows(conn, "left_service"))
            sk.leave_service(conn, {}, knights_[0], lord10, "unpaid", today + 1)
            check("10b a knight's departure mints no left_service (knights.leave_unpaid owns that)",
                  len(deed_rows(conn, "left_service")) == n0)
        if pid:
            w0 = len(word_events(conn, "left_service"))
            wages_pay._tell_player_quit(conn, sv, pid, today)
            check("10c a member of the player's household quitting unpaid is reported by WORD (event node), not a toast",
                  len(word_events(conn, "left_service")) == w0 + 1, f"{w0} -> {len(word_events(conn, 'left_service'))}")
    else:
        check("10 setup: two free souls", False, str(len(servants)))


if __name__ == "__main__":
    sys.exit(main())
