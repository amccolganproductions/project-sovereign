"""Half-day probe (Living Towns WP-O): castle servants go down to their kin on their faith's holy day.

Pins `db/outings.py` (the oracle) and its readers/movers. The oracle:
  A1  half_of is stable for (cid, date) and splits the household both ways
  A2  kin_house: a SPOUSE is found (kin.close_kin has no spouses), a child, a parent, a sibling
      are found; a GRANDCHILD is not; a soul is never her own kin; the kind comes back
  A3  away_now is true inside her half and false outside it, am and pm; on an ordinary day
      (no faith holds its day) nobody is away and the answer costs no query
  A4  who is never given a day: a guard, a lord's bound page (serves_cid), a child under the
      outing age, a noble; a faith whose rest is not FULL (an office-only faith); a secret
      office (commonly_secret) keeps no half-day
  A5  beyond the walk bound no outing (she stays, off duty); kin in the keep: no outing
  A6  a talk does NOT cancel the day; a kin who has died since the morning no longer draws her
  A7  the time-varying holds (on a journey, mustered in the lord's pending party) keep her home
  A8  presence of the holy day: the day table is rebuilt after reset_memo

Headless (NO_LLM), deterministic, on a world COPY (kin edges and faiths are made on the copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe half_day_probe
"""
import datetime
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def note(msg):
    print(f"[half_day_probe] {msg}")


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
from db import holy_day  # noqa: E402
from db import household_generator as hg  # noqa: E402
from db import kin  # noqa: E402
from db import lieges  # noqa: E402
from db import outings  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import religion_calendar  # noqa: E402
from db import religion_catalog  # noqa: E402

conn = main.conn
LOC = main.character_locations

# THE FIRST SLICE'S WORLD: this probe pins the KIN visit and the off-duty-in-the-keep day of a servant
# with none. Since the second slice a servant with no kin walks to the nearest town's market or tavern
# instead (pinned by outings2_probe), which would send every other servant of the cast's faith out of
# the keep too, so the venue is held off here: no kin, and nothing else to go to, is the keep.
outings._venue_option = lambda *a, **k: None


def rows(q, p=None):
    return ph.rows(conn, q, p)


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


# ---------------------------------------------------------------------------- calendar
g_row = one("MATCH (g:GameState) RETURN g.current_date, g.current_time")
TODAY = (g_row[0] if g_row and g_row[0] else None) or datetime.date(1066, 1, 1)


def weekday_on_or_after(wd, start=None):
    d = start or TODAY
    while d.weekday() != wd:
        d += datetime.timedelta(days=1)
    return d


def full_rest_faith(secret=False):
    """A faith node present in this world with a weekly slot whose rest is full (and whose office
    is secret or not, as asked): (rid, weekday) or None."""
    for rid in sorted(religion_catalog.CATALOG):
        try:
            slot = religion_calendar.service_slot(rid)
        except Exception:
            continue
        if not slot:
            continue
        hd = religion_catalog.get(rid).get("holy_days") or {}
        sec = "commonly_secret" in (religion_catalog.doctrine(rid, "special", []) or ())
        if sec != secret:
            continue
        if (hd.get("rest") == "full") != (not secret):
            continue
        if one("MATCH (r:ReligionNode {id: $r}) RETURN r.id", {"r": rid}):
            return rid, int(slot[0])
    return None


def office_only_faith():
    for rid in sorted(religion_catalog.CATALOG):
        try:
            slot = religion_calendar.service_slot(rid)
        except Exception:
            continue
        if not slot:
            continue
        hd = religion_catalog.get(rid).get("holy_days") or {}
        sec = "commonly_secret" in (religion_catalog.doctrine(rid, "special", []) or ())
        if hd.get("rest") != "full" and not sec \
                and one("MATCH (r:ReligionNode {id: $r}) RETURN r.id", {"r": rid}):
            return rid, int(slot[0])
    return None


# ---------------------------------------------------------------------------- fixtures
def set_faith(cid, rid):
    conn.execute("MATCH (c:Character {id: $c})-[e:FOLLOWS_RELIGION]->(:ReligionNode) DELETE e",
                 {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                 "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": rid})


def strip_kin(cid):
    """Every parent / child / marriage edge of `cid`, both directions (two directed deletes each:
    Kuzu refuses an undirected DELETE)."""
    for rel in ("IS_PARENT_OF", "IS_CHILD_OF", "MARRIED_TO"):
        conn.execute(f"MATCH (c:Character {{id: $c}})-[e:{rel}]->(:Character) DELETE e", {"c": cid})
        conn.execute(f"MATCH (:Character)-[e:{rel}]->(c:Character {{id: $c}}) DELETE e", {"c": cid})


def make_parent(parent, child):
    """The edge pair the engine writes (kin.py reads both)."""
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": parent, "b": child})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (b)-[:IS_CHILD_OF]->(a)", {"a": parent, "b": child})


def make_spouses(a, b):
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)", {"a": a, "b": b})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (b)-[:MARRIED_TO]->(a)", {"a": a, "b": b})


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def finish():
    print(f"{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
    sys.exit(1 if FAILED else 0)


def run():
    pid = lieges.player_id(conn)
    fort = move_engine._home_fort(pid)
    check("substrate: the lord and his seat keep", bool(pid and fort), str((pid, fort)))
    if not (pid and fort):
        return finish()
    fx, fy = one("MATCH (l:LocationNode {id: $i}) RETURN l.x, l.y", {"i": fort})

    # ---- the days: a holy day of a full-rest faith, and a day no faith holds
    fr = full_rest_faith()
    check("substrate: a full-rest faith with a node in this world", bool(fr), str(fr))
    if not fr:
        return finish()
    RID, WD = fr
    HOLY = weekday_on_or_after(WD)
    ORDINARY = None
    for i in range(7):
        d = TODAY + datetime.timedelta(days=i)
        if not holy_day.any_day_on(d):
            ORDINARY = d
            break
    check("substrate: a day on which no faith keeps its day", ORDINARY is not None)

    # ---- the cast: allowlisted adults of the keep's household, by shape
    pool = []
    for cid, roles, noble, serves, dob, in_fort in rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-"
            "(c:Character) WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles, coalesce(c.is_noble, false), coalesce(c.serves_cid, ''), "
            "c.dob, b.id ORDER BY c.id", {"f": fort}):
        key = hg.role_key_of(list(roles or []))
        age = outings._age_on(dob, HOLY)
        if (key in outings.OUTING_SERVANT_KEYS and not noble and not serves
                and age is not None and age >= 16 and "Player" not in (roles or [])):
            pool.append(cid)
    check("substrate: ten allowlisted servants in the household", len(pool) >= 10, str(len(pool)))
    if len(pool) < 10:
        return finish()
    (A, B, C, D, E, F, G, H, I, J) = pool[:10]
    CAST = [A, B, C, D, E, F, G, H, I, J]
    for cid in CAST:
        set_faith(cid, RID)
        strip_kin(cid)

    # ---- the town's people: living souls anchored in Structures of a settlement in bound, and of
    # one beyond it
    near_rows, far_rows = [], []
    for kid, bid, sid, sx, sy in rows(
            "MATCH (k:Character)-[:LOCATED_IN]->(b:LocationNode)<-[:CONTAINS]-(s:LocationNode) "
            "WHERE b.type = 'Structure' AND s.type IN ['Settlement', 'Village'] "
            "AND coalesce(k.is_dead, false) = false AND NOT 'Player' IN k.roles "
            "RETURN k.id, b.id, s.id, s.x, s.y ORDER BY k.id"):
        if kid in CAST:
            continue
        d = math.hypot(float(sx) - fx, float(sy) - fy)
        if d <= outings.OUTING_WALK_BOUND_UNITS:
            near_rows.append((kid, bid, sid, d))
    # one house per kin so the nearest-house rule is not what decides these checks: pick kin from
    # the single nearest in-bound settlement, distinct houses
    near_rows.sort(key=lambda t: (t[3], t[1], t[0]))
    town = near_rows[0][2] if near_rows else None
    in_town = [t for t in near_rows if t[2] == town]
    seen_h, kin_pick = set(), []
    for kid, bid, _sid, _d in in_town:
        if bid not in seen_h:
            seen_h.add(bid)
            kin_pick.append((kid, bid))
    check("substrate: seven living souls in seven houses of a town in the walk bound",
          len(kin_pick) >= 7, str(len(kin_pick)))
    if len(kin_pick) < 7:
        return finish()
    TOWN_D = in_town[0][3]
    (K1, H1), (K2, H2), (K3, H3), (K4, H4), (K5, H5), (K6, H6), (K7, H7) = kin_pick[:7]
    for k in (K1, K2, K3, K4, K5, K6, K7):
        strip_kin(k)

    # A: spouse of K1.   B: K2 is B's parent.   C: K3 is C's child.
    # D: sibling (K4 and D share a parent P of the KEEP).   E: grandchild of K5 (E's own parent is
    # a soul of the keep; only the grandparent lives in town).   F: kin K1 too (the bound is
    # lowered below to put him out of reach).   G: kin in the keep.   H: no kin at all.
    keepers = [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-"
        "(c:Character) WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id", {"f": fort})
        if r[0] not in CAST]
    P, mid, inkeep = keepers[0], keepers[1], keepers[2]
    for k in (P, mid, inkeep):
        strip_kin(k)
    make_spouses(A, K1)
    make_parent(K2, B)
    make_parent(C, K3)
    make_parent(P, D)
    make_parent(P, K4)
    make_parent(K5, mid)
    make_parent(mid, E)
    make_parent(K1, F)
    make_parent(inkeep, G)
    outings.reset_memo()

    # =============================== A1 half_of
    halves = [outings.half_of(c, HOLY) for c in pool]
    check("A1 half_of is stable", [outings.half_of(c, HOLY) for c in pool] == halves)
    check("A1 half_of splits the household both ways", {"am", "pm"} <= set(halves), str(set(halves)))
    check("A1 the halves differ day to day",
          any(outings.half_of(c, HOLY) != outings.half_of(c, HOLY + datetime.timedelta(days=7))
              for c in pool))

    # =============================== A2 kin_house
    def kh(cid):
        return outings.kin_house(conn, cid)
    k_a, k_b, k_c, k_d, k_e = kh(A), kh(B), kh(C), kh(D), kh(E)
    check("A2 a SPOUSE is found (kin.close_kin has none)",
          bool(k_a) and k_a["house"] == H1 and k_a["kind"] == "spouse", str(k_a))
    check("A2 kin.close_kin really has no spouse: the premise of the rule",
          K1 not in kin.close_kin(conn, A, include_self=False))
    check("A2 a PARENT is found", bool(k_b) and k_b["house"] == H2 and k_b["kind"] == "parent", str(k_b))
    check("A2 a CHILD is found", bool(k_c) and k_c["house"] == H3 and k_c["kind"] == "child", str(k_c))
    check("A2 a SIBLING is found", bool(k_d) and k_d["kind"] == "sibling" and k_d["house"] == H4,
          str(k_d))
    check("A2 a GRANDCHILD is not (only a grandparent in town)", k_e is None, str(k_e))
    check("A2 the soul is never her own kin",
          all(A not in (kh(c) or {}).get("kin", []) for c in CAST))
    check("A2 kin in the KEEP: no house", kh(G) is None, str(kh(G)))
    check("A2 within the bound F has a house", bool(kh(F)))
    _bound = outings.OUTING_WALK_BOUND_UNITS
    outings.OUTING_WALK_BOUND_UNITS = TOWN_D - 0.5
    check("A2 kin beyond the walk bound: no house", kh(F) is None and kh(A) is None,
          str((kh(F), kh(A))))
    outings.reset_memo()
    check("A2 ... and the beyond-the-bound servant has a half-day but spends it in the keep",
          bool(outings.day_off(conn, F, HOLY)) and outings.day_off(conn, F, HOLY)["kin_house"] is None
          and outings.away_now(conn, F, HOLY, 600) is None
          and outings.away_now(conn, F, HOLY, 900) is None)
    outings.OUTING_WALK_BOUND_UNITS = _bound
    outings.reset_memo()
    check("A2 no kin at all: no house", kh(H) is None)

    # one house holding a soul's SPOUSE and her PARENT (the same man): the house's kind is the best
    make_spouses(H, K1)
    make_parent(K1, H)
    outings.reset_memo()
    k_h = kh(H)
    check("A2 a spouse outranks a parent in one house", bool(k_h) and k_h["kind"] == "spouse"
          and k_h["house"] == H1, str(k_h))
    strip_kin(H)
    outings.reset_memo()
    check("A2 ... and A's own marriage is untouched by it", (kh(A) or {}).get("kind") == "spouse")

    # =============================== A3 away_now
    info_a = outings.day_off(conn, A, HOLY)
    check("A3 day_off on the holy day: a half and its span", bool(info_a)
          and info_a["half"] in ("am", "pm") and info_a["kin_house"] == H1, str(info_a))
    s0, e0 = outings.half_span(info_a["half"])
    check("A3 the halves are 08:00-13:00 and 13:00-18:00",
          (s0, e0) in ((480, 780), (780, 1080)), str((s0, e0)))
    # Jittered window (51812e0a / 2026-12-07): outings._build applies per-soul phase_jitter to
    # start (-8..+12m) and end (-12..+8m), matching outings2_probe.
    s, e = info_a["start"], info_a["end"]
    inside = [outings.away_now(conn, A, HOLY, m) for m in (s, s + 1, (s + e) // 2, e - 1)]
    outside = [outings.away_now(conn, A, HOLY, m) for m in (s - 1, e, 0, 1200)]
    check("A3 away_now true in her half", all(inside), str(inside))
    check("A3 away_now false outside her half", not any(outside), str(outside))
    other = "pm" if info_a["half"] == "am" else "am"
    sw = outings.half_span(other)
    check("A3 and false in the OTHER half", outings.away_now(conn, A, HOLY, sw[0]) is None)
    both = {c for c in CAST if outings.day_off(conn, c, HOLY)}
    check("A3 every cast member of the faith has a half-day today", both == set(CAST), str(both))
    away_noon = outings.away_cids(conn, fort, HOLY, 10 * 60)
    check("A3 away_cids names the kin-bound souls of that half and no other",
          away_noon <= {A, B, C, D, F} and all(
              outings.half_of(c, HOLY) == "am" for c in away_noon), str(away_noon))
    both_halves = outings.away_cids(conn, fort, HOLY, 10 * 60) | outings.away_cids(
        conn, fort, HOLY, 15 * 60)
    check("A3 over the two halves exactly A B C D F leave", both_halves == {A, B, C, D, F},
          str(both_halves))
    # an ordinary day: nobody, and no query
    class CountConn:
        def __init__(self, c):
            self._c, self.n = c, 0

        def execute(self, q, p=None):
            self.n += 1
            return self._c.execute(q, p) if p is not None else self._c.execute(q)

        def __getattr__(self, n):
            return getattr(self._c, n)
    if ORDINARY:
        cc = CountConn(conn)
        got = [outings.away_cids(cc, fort, ORDINARY, m) for m in (480, 600, 800, 1000)]
        got += [outings.day_off(cc, A, ORDINARY), outings.away_now(cc, A, ORDINARY, 600)]
        check("A3 on an ordinary day nobody is away and nothing is asked",
              not any(got) and cc.n == 0, f"{got} queries={cc.n}")
    cc = CountConn(conn)
    outings.away_cids(cc, fort, HOLY, 7 * 60)
    outings.away_cids(cc, fort, HOLY, 19 * 60)
    check("A3 outside 08:00-18:00 on a holy day nothing is asked either", cc.n == 0, str(cc.n))

    # =============================== A4 who is never given a day
    guard = one(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-"
        "(c:Character) WHERE b.type = 'Structure' AND 'Guard' IN c.roles "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"f": fort})
    if guard:
        set_faith(guard[0], RID)
        strip_kin(guard[0])
        make_parent(K1, guard[0])
        outings.reset_memo()
        check("A4 a guard is never given a half-day", outings.day_off(conn, guard[0], HOLY) is None)
    bound = one(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-"
        "(c:Character) WHERE b.type = 'Structure' AND coalesce(c.serves_cid, '') <> '' "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"f": fort})
    if bound:
        set_faith(bound[0], RID)
        check("A4 a page bound to the lord (serves_cid) is never given a half-day",
              outings.day_off(conn, bound[0], HOLY) is None)
    # a child under the outing age: A's twin on a birthday five years ago
    dob_a = one("MATCH (c:Character {id: $c}) RETURN c.dob", {"c": J})[0]
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d",
                 {"c": J, "d": HOLY - datetime.timedelta(days=365 * 5)})
    outings.reset_memo()
    check("A4 a child under the outing age is never given a half-day",
          outings.day_off(conn, J, HOLY) is None)
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": J, "d": dob_a})
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true", {"c": J})
    outings.reset_memo()
    check("A4 a noble is never given a half-day", outings.day_off(conn, J, HOLY) is None)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = false", {"c": J})
    outings.reset_memo()
    check("A4 ... and is again once restored", bool(outings.day_off(conn, J, HOLY)))
    oo = office_only_faith()
    if oo:
        set_faith(I, oo[0])
        outings.reset_memo()
        # Skip New Year (bf364d4d: rests office-only and secret faiths too) and feast days
        # (25add9a0: full rest) so A4 tests an ordinary weekly service day on any world.
        d_oo = weekday_on_or_after(oo[1])
        while holy_day.is_new_year(d_oo) or religion_calendar.feasts_for(oo[0], d_oo):
            d_oo += datetime.timedelta(days=7)
        check("A4 a faith whose rest is not FULL keeps no half-day (office only)",
              outings.day_off(conn, I, d_oo) is None)
        set_faith(I, RID)
    else:
        note("no office-only faith node on this world: skipped")
    sf = full_rest_faith(secret=True)
    if sf:
        set_faith(I, sf[0])
        outings.reset_memo()
        d_sf = weekday_on_or_after(sf[1])
        while holy_day.is_new_year(d_sf) or religion_calendar.feasts_for(sf[0], d_sf):
            d_sf += datetime.timedelta(days=7)
        check("A4 a SECRET office (commonly_secret) keeps no half-day",
              outings.day_off(conn, I, d_sf) is None)
        set_faith(I, RID)
    else:
        # the catalog's secret faith may have no node here; the rule is read off day_of
        hd = holy_day.day_of("rel_bogomil", weekday_on_or_after(6))
        note(f"no secret-office faith node on this world (day_of -> {hd and hd['secret']})")
    outings.reset_memo()

    # =============================== A6 a talk does not cancel the day; a dead kin does
    from db import council_session as _cs
    _real_talk = _cs.in_the_lords_talk
    _cs.in_the_lords_talk = lambda cid: True
    main.active_parley_members = [A]
    mid_half = (outings.half_span(outings.half_of(A, HOLY))[0]) + 60
    check("A6 the lord's talk with her does not cancel her half-day",
          bool(outings.away_now(conn, A, HOLY, mid_half)))
    _cs.in_the_lords_talk = _real_talk
    main.active_parley_members = []
    conn.execute("MATCH (k:Character {id: $k}) SET k.is_dead = true", {"k": K1})
    check("A6 a kin who has died since the morning no longer draws her (same minute asked afresh)",
          outings.away_now(conn, A, HOLY, mid_half + 1) is None)
    st = outings.status_now(conn, A, HOLY, mid_half + 1)
    check("A6 ... she is off duty in the keep instead", st is not None and st[0] == "off", str(st))
    conn.execute("MATCH (k:Character {id: $k}) SET k.is_dead = false", {"k": K1})
    outings.reset_memo()
    check("A6 ... and alive again she goes", bool(outings.away_now(conn, A, HOLY, mid_half + 2)))

    # =============================== A7 the time-varying holds keep her home
    import tick_engine
    import travel_api
    journey = {"v": 2, "trip_id": "half_day_probe_trip", "char_id": pid, "char_name": "The Lord",
               "from": fort, "to": fort, "is_player": True, "state": "riding", "leg_index": 0,
               "itinerary": [], "minutes_total": 60, "minutes_done": 10,
               "party": {"leader": pid, "companions": [A], "knights": [], "guards": []}}
    tick_engine._save_journeys([journey])
    check("A7 a soul riding in a journey party is not sent down to her kin",
          outings.away_now(conn, A, HOLY, mid_half) is None)
    tick_engine._save_journeys([])
    check("A7 ... and is, the road done", bool(outings.away_now(conn, A, HOLY, mid_half)))
    _real_pending = travel_api._load_pending
    travel_api._load_pending = lambda: {"row": {"party": {"companions": [A], "knights": [],
                                                           "guards": []}}}
    check("A7 a soul mustered in the lord's pending party stays at the keep",
          outings.away_now(conn, A, HOLY, mid_half) is None)
    travel_api._load_pending = _real_pending
    check("A7 ... until the trip is set aside", bool(outings.away_now(conn, A, HOLY, mid_half)))

    # ======================================================================== stage 2: the castle
    import random
    import tick_engine
    from db import drama_engine as de
    from db import idle_engine as ie
    from db import presence_seed
    import errand_engine
    from fastapi import HTTPException

    def set_clock(day, minute):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": day, "t": int(minute)})

    fort_rooms = [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->"
        "(r:LocationNode) WHERE s.type = 'Structure' AND r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort})]
    keep_structs = [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id", {"f": fort})]
    info_a = outings.day_off(conn, A, HOLY)
    HALF = info_a["half"]
    MID = outings.half_span(HALF)[0] + 150            # 10:30 or 15:30: well inside her half
    AFTER = max(outings.half_span(HALF)[1], info_a["end"])   # past her jittered half-end
    set_clock(HOLY, MID)
    NOW = HOLY.toordinal() * 1440 + MID
    away_mid = outings.away_cids(conn, fort, HOLY, MID)
    check("B0 the stage: A is away at the middle of her half", A in away_mid, str(away_mid))
    saved_pid_loc = LOC.get(pid)

    def settle():
        """The settle pass (the boot reload / an entering seed): clean map, then the castle pass."""
        for c in list(LOC):
            if c != pid:
                LOC.pop(c, None)
        tick_engine._castle_pass(fort, MID // 60, str(HOLY), LOC, set(), [], random.Random(0))

    # ---- B1 the castle pass does not place her in a castle room, and does after her half
    settle()
    placed_away = [c for c in away_mid if c in LOC]
    check("B1 the castle pass does not place a servant on her half-day in a castle room",
          not placed_away, str(placed_away))
    # Living Towns Layer-A (2026-12-07): _castle_pass also excludes servants currently out on
    # keep_errands (e.g. market-day kitchen provisioning) or town_rites.
    from db import keep_errands as _ke_b1, town_rites as _tr_b1
    other_away = (_ke_b1.away_cids(conn, fort, HOLY, MID / 60.0)
                  | _tr_b1.away_cids(conn, fort, HOLY, MID / 60.0))
    others = [c for c in CAST if c not in away_mid and c not in other_away and c not in LOC]
    check("B1 ... and everyone else of the cast stands in the keep", not others, str(others))
    set_clock(HOLY, AFTER)
    for c in list(LOC):
        if c != pid:
            LOC.pop(c, None)
    tick_engine._castle_pass(fort, AFTER // 60, str(HOLY), LOC, set(), [], random.Random(0))
    check("B1 once her half has ended the castle pass puts her back on the rota", A in LOC,
          str(LOC.get(A)))
    set_clock(HOLY, MID)

    # ---- B2 castle_tick walks out / pops whoever the map still shows in the keep
    LOC[pid] = H1                                   # the lord is down in the town, off the keep
    LOC[A] = fort_rooms[0]
    LOC[B] = fort_rooms[-1]
    res_tick = outings.castle_tick(conn, fort, NOW, LOC)
    check("B2 castle_tick takes her off the map when the lord is elsewhere",
          A not in LOC and (outings.half_of(B, HOLY) != HALF or B not in LOC), str(res_tick))
    check("B2 ... a soul whose half has not begun is left where she stands",
          outings.half_of(B, HOLY) == HALF or LOC.get(B) == fort_rooms[-1])
    # held while the lord is talking with her
    LOC[A] = fort_rooms[0]
    _cs.in_the_lords_talk = lambda cid: cid == A
    outings.castle_tick(conn, fort, NOW, LOC)
    check("B2 talk does not cancel the day: castle_tick HOLDS her walking out mid-talk",
          LOC.get(A) == fort_rooms[0])
    check("B2 ... and she is still on her half-day all the while",
          bool(outings.away_now(conn, A, HOLY, MID)))
    _cs.in_the_lords_talk = _real_talk
    outings.castle_tick(conn, fort, NOW, LOC)
    check("B2 ... she goes when the talk ends", A not in LOC)
    # the lord in the keep: she is WALKED out (a goto), not blinked away
    LOC[pid] = fort_rooms[0]
    LOC[A] = fort_rooms[-1] if fort_rooms[-1] != fort_rooms[0] else fort_rooms[1]
    outings.castle_tick(conn, fort, NOW, LOC)
    check("B2 with the lord in the keep she is walked out (a way-out walk) or already gone",
          A in ie.walking_cids() or A not in LOC)
    ie._notes.pop(A, None)
    LOC.pop(A, None)

    # ---- B3 the presence seed neither re-seeds her nor leaves a stale placement
    LOC[pid] = fort_rooms[0]
    for c in list(LOC):
        if c != pid:
            LOC.pop(c, None)
    struct = keep_structs[0]
    LOC[A] = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                  "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": struct})[0][0] \
        if rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN r.id", {"s": struct}) else None
    for s_id in keep_structs:
        presence_seed.seed_structure_presence(conn, s_id, LOC, player_id=pid,
                                              parley_members=set(), full=True)
    gone_back = [c for c in away_mid if LOC.get(c) is not None
                 and LOC.get(c) in set(fort_rooms)]
    check("B3 presence_seed does not pull a servant on her half-day back into the keep",
          not gone_back, str(gone_back))
    seeded = [c for c in CAST if c not in away_mid and LOC.get(c)]
    check("B3 ... while the rest of the household is seeded as ever", len(seeded) >= 1, str(seeded))

    # ---- B4 an errand to fetch her says she is away (and not before her half)
    roster_rows = de._load_roster(conn, fort)
    rmap = {m["cid"]: m for m in roster_rows}
    cc = {"pid": pid, "page": "page-none", "fort": fort, "rmap": rmap}
    check("B4 she is still in the keep's roster (the Fetch picker lists her)", A in rmap)
    errand_engine.configure(conn)         # the router's handle (the app wires it at boot)
    try:
        errand_engine._validate_target(cc, A)
        raised = None
    except HTTPException as exc:
        raised = exc.detail
    check("B4 a fetch for a servant on her half-day answers target_away",
          raised == {"reason": "target_away"}, str(raised))
    set_clock(HOLY, outings.half_span("pm" if HALF == "am" else "am")[0] + 30)
    other_half = {c for c in (A,) if outings.away_now(conn, c, HOLY,
                  outings.half_span("pm" if HALF == "am" else "am")[0] + 30)}
    try:
        got = errand_engine._validate_target(cc, A)
        raised2 = None
    except HTTPException as exc:
        got, raised2 = None, exc.detail
    check("B4 ... and in the other half she is fetched as ever", not other_half and got is not None
          and raised2 is None, str(raised2))
    set_clock(HOLY, MID)

    # ---- B5 the muster does not offer her
    import travel_api as _tr
    ids_now = {r[0] for r in _tr._fort_roster(fort)}
    check("B5 the muster roster does not offer a servant on her half-day", A not in ids_now)
    set_clock(HOLY, AFTER)
    ids_after = {r[0] for r in _tr._fort_roster(fort)}
    check("B5 ... and offers her again when her half has ended", A in ids_after)
    set_clock(HOLY, MID)

    # ---- B6 off duty in the keep: the servant with no kin keeps no duty hours
    from db import schedule_model as sm
    keyH = hg.role_key_of(list(rows("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": H})[0][0]))
    hours = range(9, 17)
    diffs = [h for h in hours
             if sm.castle_activity(keyH, H, str(HOLY), h)[1]
             != sm.castle_activity(keyH, H, str(HOLY), h, off_duty=True)[1]]
    off_ok = all(sm.castle_activity(keyH, H, str(HOLY), h, off_duty=True)[1]
                 in ("At the hearth", "At leisure", "Resting")
                 or "meal" in sm.castle_activity(keyH, H, str(HOLY), h, off_duty=True)[1].lower()
                 or sm.castle_activity(keyH, H, str(HOLY), h, off_duty=True)[0] == "great_hall"
                 for h in hours)
    check("B6 off_duty drops the duty hours and uses the castle's own off-duty places",
          bool(diffs) and off_ok, str(diffs))
    check("B6 off_duty False is the old answer byte for byte (ordinary day, every hour)",
          all(sm.castle_activity(keyH, H, str(ORDINARY), h)
              == sm.castle_activity(keyH, H, str(ORDINARY), h, off_duty=False) for h in range(24)))
    check("B6 the keep's no-kin servant is 'off duty' (status off), not away",
          (outings.status_now(conn, H, HOLY, outings.half_span(outings.half_of(H, HOLY))[0] + 60)
           or ("", ""))[0] == "off")

    # ======================================================================== stage 3: labels
    import player_api
    from db import posture
    from db import bulk_reads
    from db import door_answer
    from db import masked_presence
    from db import needs
    from db import street_crowd  # noqa: F401  (imported by the label readers' neighbours)
    import move_engine as _me

    town_name = k_a["town_name"]

    def label_of(cid, minute, day=HOLY):
        set_clock(day, minute)
        return outings.activity_now(conn, cid, day, minute)

    s_a, e_a = info_a["start"], info_a["end"]
    a_gender = one("MATCH (c:Character {id: $c}) RETURN c.gender", {"c": A})[0]
    her = "her" if str(a_gender).lower().startswith("f") else "his"
    sched_a = sm.resolve_schedule(conn, A) if (set_clock(HOLY, MID) or True) else None
    check("C1 her schedule label says where she is (by sex, with the town)",
          (sched_a or {}).get("activity") == f"On {her} half-day, with {her} kin in {town_name}",
          str(sched_a))
    check("C1 ... and her node is her kin's house (the dossier's whereabouts)",
          ((sched_a or {}).get("node") or {}).get("id") == H1, str((sched_a or {}).get("node")))
    set_clock(HOLY, s_a - 30)
    before = sm.resolve_schedule(conn, A)
    check("C1 before her half she is on her ordinary duty",
          "half-day" not in str((before or {}).get("activity")), str(before))
    set_clock(HOLY, e_a)
    after = sm.resolve_schedule(conn, A)
    check("C1 after her half she is on her ordinary duty again",
          "half-day" not in str((after or {}).get("activity")), str(after))
    if ORDINARY:
        set_clock(ORDINARY, MID)
        ordinary = sm.resolve_schedule(conn, A)
        check("C1 on an ordinary day her label is her duty", "half-day" not in
              str((ordinary or {}).get("activity")), str(ordinary))
    set_clock(HOLY, outings.half_span(outings.half_of(H, HOLY))[0] + 60)
    sched_h = sm.resolve_schedule(conn, H)
    g_h = one("MATCH (c:Character {id: $c}) RETURN c.gender", {"c": H})[0]
    her_h = "her" if str(g_h).lower().startswith("f") else "his"
    check("C1 a servant with no kin goes by 'On her half-day' and stays in the keep",
          (sched_h or {}).get("activity") == f"On {her_h} half-day", str(sched_h))
    set_clock(HOLY, MID)
    # ctx parity (the circle panels' bulk read context)
    try:
        ctx = bulk_reads.build_circle_ctx(conn, pid, [A, H, B])
        same = all(sm.resolve_schedule(conn, c) == sm.resolve_schedule(conn, c, ctx=ctx)
                   for c in (A, H, B))
        check("C1 ctx == ctx=None for the half-day's labels", same)
    except Exception as exc:
        check("C1 ctx == ctx=None for the half-day's labels", False, str(exc))
    # the dossier's likely-room never says the kitchen for a soul in town
    lr = player_api._likely_room(A, sched_a)
    check("C1 the dossier's likely room for her is a room of her kin's house, not the keep's",
          bool(lr) and lr[0] in set(outings._house_rooms(conn, H1)), str(lr))
    # posture: the label sits, even with a town whose name is a stance word
    check("C2 posture: 'half-day' sits", posture.stance_for_activity(
        "On her half-day, with her kin in Hearthwick") == "seat"
          and posture.stance_for_activity("On his half-day") == "seat")

    # ---- C3 needs: the board does not feed her in her half; the kin meal at the half's end
    def abs_of(day, minute):
        return day.toordinal() * 1440 + minute
    # a WRITTEN servant of the keep (a soul and a sheet: the only kind whose bars can be live),
    # made on the copy: a written soul moved into the keep as a cook, K1's spouse
    from db import soul as _soul
    W = None
    for cid, dob, soul_blob in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
            "AND NOT 'Player' IN c.roles AND coalesce(c.is_noble, false) = false "
            "AND coalesce(c.is_dead, false) = false RETURN c.id, c.dob, c.soul ORDER BY c.id"):
        age = outings._age_on(dob, HOLY)
        if cid not in CAST and age and age >= 20 and soul_blob and _soul.has_soul({"soul": soul_blob}):
            W = cid
            break
    check("C3 substrate: a written soul to serve as a live servant", bool(W))
    if not W:
        return finish()
    conn.execute("MATCH (c:Character {id: $c})-[e:LOCATED_IN]->(:LocationNode) DELETE e", {"c": W})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                 "CREATE (c)-[:LOCATED_IN]->(s)", {"c": W, "s": keep_structs[0]})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Cook'], c.serves_cid = ''", {"c": W})
    set_faith(W, RID)
    strip_kin(W)
    make_spouses(W, K1)
    outings.reset_memo()
    info_w = outings.day_off(conn, W, HOLY)
    check("C3 substrate: the written cook has a half-day and a house", bool(info_w)
          and info_w["kin_house"] == H1, str(info_w))
    # Jittered half-day boundaries (51812e0a) + M1 vitals (1e9d1357, updated 2026-12-07):
    # hunger/social/love bars retired; kin meal stamps last_meal_min at exact jittered end_abs
    # and routes company comfort through affect.comfort (lowering stress).
    from db import affect as _aff_hd
    w_half = info_w["half"]
    w_s, w_e = info_w["start"], info_w["end"]
    meal_h = 10 if w_half == "am" else 17
    live_ok = needs.activate(conn, W, abs_of(HOLY, w_s - 30))
    check("C3 substrate: she can be switched live", bool(live_ok))
    roster_now = de._load_roster(conn, fort)
    check("C3 substrate: the live cook is in the keep's roster", W in {m["cid"] for m in roster_now})
    set_clock(HOLY, meal_h * 60)
    needs.set_level(conn, W, abs_of(HOLY, meal_h * 60 - 5), energy=60)
    conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = 0", {"c": W})
    needs.schedule_pass(conn, fort, roster_now, abs_of(HOLY, meal_h * 60), 1)
    fed_a = one("MATCH (c:Character {id: $c}) RETURN c.last_meal_min", {"c": W})[0]
    check("C3 the castle board does not feed her in her half", int(fed_a or 0) == 0, str(fed_a))
    if ORDINARY:
        conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = 0", {"c": W})
        set_clock(ORDINARY, meal_h * 60)
        needs.schedule_pass(conn, fort, roster_now, abs_of(ORDINARY, meal_h * 60), 1)
        fed_o = one("MATCH (c:Character {id: $c}) RETURN c.last_meal_min", {"c": W})[0]
        check("C3 ... though on an ordinary day the same pass feeds her (control)",
              int(fed_o or 0) > 0, str(fed_o))
    end_abs = abs_of(HOLY, w_e)
    set_clock(HOLY, w_e - 1)
    _aff_hd.reset_memo()
    conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = 0, c.stress = 50", {"c": W})
    needs.set_level(conn, W, end_abs - 5, energy=60)
    fed = outings.on_tick(conn, end_abs, LOC, minutes=1)["fed"]
    lv = needs.read(conn, W, end_abs) or {}
    s_kin = _aff_hd.get_stress(conn, W)
    check("C3 the kin meal is credited at the half's end on the clock (lord anywhere)",
          W in fed and s_kin < 50 and "energy" in lv, f"{fed} stress={s_kin} {lv}")
    stamp = one("MATCH (c:Character {id: $c}) RETURN c.last_meal_min", {"c": W})[0]
    check("C3 ... stamped last_meal_min at the exact boundary (no second supper at 18:00)",
          int(stamp) == end_abs, str(stamp))
    again = outings.on_tick(conn, end_abs, LOC, minutes=1)["fed"]
    check("C3 ... once only (a repeat of the same interval credits nothing)", W not in again)
    dark = outings.credit_kin_meals(conn, end_abs - 1, end_abs, [fort])
    check("C3 live souls only: nobody with dark bars is credited (A is a thin soul)",
          A not in dark and B not in dark, str(dark))
    conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = 0", {"c": W})
    conn.execute("MATCH (k:Character {id: $k}) SET k.is_dead = true", {"k": K1})
    outings._DEAD["key"] = None          # the kin-alive look is made once a game minute
    died = outings.credit_kin_meals(conn, end_abs - 1, end_abs, [fort])
    check("C3 no meal is credited at the table of a kin who has died", W not in died, str(died))
    conn.execute("MATCH (k:Character {id: $k}) SET k.is_dead = false", {"k": K1})
    needs.deactivate(conn, W, end_abs + 20)
    set_clock(HOLY, MID)
    outings.reset_memo()

    # ---- C3b THE ENGINE'S OWN PATH (review 2026-11-11, A1 / A11). C3 above calls the helpers
    # (needs.activate, outings.on_tick) by hand, which hid that the castle pump keeps a servant on
    # her half-day OUT of its league: the league diff banks her when her half begins, so the kin
    # meal found her dark and fed nobody; and main.idle_pulse (raw roster) re-activated her every
    # pulse. Here the pump runs as the pulse and the clock run it.
    met_now = abs_of(HOLY, w_s - 30)
    if not one("MATCH (a:Character {id: $a})-[:SPOKE_WITH]-(b:Character {id: $b}) RETURN a.id",
               {"a": W, "b": pid}):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:SPOKE_WITH {minutes: 5, exchanges: 2, first_min: $m, "
                     "last_min: $m}]->(b)", {"a": pid, "b": W, "m": met_now})
    for c in list(LOC):
        if c != pid:
            LOC.pop(c, None)
    LOC[pid] = fort_rooms[0]                       # the lord in his keep: the castle's pump runs

    def live_of(cid):
        return bool(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.needs_live, false)",
                        {"c": cid})[0])

    def league_of(at_day, at_minute):
        set_clock(at_day, at_minute)
        raw = de._load_roster(conn, fort)           # the pulse's roster: nobody stripped
        got = ie.priority_queue(conn, fort, raw, pid, LOC, abs_of(at_day, at_minute))
        return {m["cid"] for _s, m, _w in got}, raw

    if ORDINARY:
        lg_o, _r = league_of(ORDINARY, w_s + 30)
        check("C3b control: on an ordinary day the live cook is in the castle's league",
              W in lg_o, str(sorted(lg_o))[:200])
    lg_h, raw_h = league_of(HOLY, w_s + 30)
    check("C3b the pulse's roster (nobody stripped): a servant on her half-day is in NO league",
          W not in lg_h and W in {m["cid"] for m in raw_h})
    # the pump itself, both ways: switched on while she is in the keep, banked once her half begins
    ie._league_prev.clear()
    needs.deactivate(conn, W, abs_of(HOLY, w_s - 30))
    ie.pump(conn, fort, LOC, de._load_roster(conn, fort), pid, [], None)
    set_clock(HOLY, w_s - 20)
    ie.pump(conn, fort, LOC, de._load_roster(conn, fort), pid, [], None)
    pre_live = live_of(W)
    set_clock(HOLY, w_s + 30)
    ie.pump(conn, fort, LOC, de._load_roster(conn, fort), pid, [], None)
    check("C3b substrate: her bars ran in the keep before her half (the league switched them on)",
          pre_live)
    check("C3b the pump on the pulse's raw roster banks her when her half begins "
          "(it used to re-activate her every pulse)", not live_of(W))
    # the half's end on the clock path: banked, she still eats at her kin's table
    _aff_hd.reset_memo()
    conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = 0, c.stress = 50", {"c": W})
    set_clock(HOLY, w_e - 1)
    LOC[pid] = fort_rooms[0]
    fed_b = outings.on_tick(conn, end_abs, LOC, minutes=1)["fed"]
    row_b = one("MATCH (c:Character {id: $c}) RETURN c.last_meal_min, "
                "coalesce(c.needs_live, false), coalesce(c.stress, 0)", {"c": W})
    check("C3b the kin meal reaches a BANKED soul (credited + company comfort relieves stress)",
          W in fed_b and int(row_b[2]) < 50, f"{fed_b} {row_b}")
    check("C3b ... stamped at the boundary (the 18:00 second sitting will not feed her twice) "
          "and still banked", int(row_b[0]) == end_abs and not row_b[1], str(row_b))
    check("C3b ... once only", W not in outings.on_tick(conn, end_abs, LOC, minutes=1)["fed"])
    # her return: the castle's league switches her on again and keeps the meal stamp
    set_clock(HOLY, w_e + 5)
    ie.pump(conn, fort, LOC, de._load_roster(conn, fort), pid, [], None)
    back = needs.read(conn, W, abs_of(HOLY, w_e + 5)) or {}
    lm_back = int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.last_meal_min, 0)", {"c": W})[0])
    check("C3b back from her half the league switches her on and keeps the meal stamp",
          live_of(W) and back.get("energy") is not None and lm_back == end_abs,
          f"{back} lm={lm_back}")
    # a soul never switched on (a thin one, anchors at 0) is nobody's to feed
    check("C3b a soul with no bars written is not credited", A not in outings.credit_kin_meals(
        conn, end_abs - 1, end_abs, [fort]))
    needs.deactivate(conn, W, end_abs + 20)
    ie._league_prev.clear()
    set_clock(HOLY, MID)
    outings.reset_memo()

    # ---- C3c the half-day's per-process memos are one world's (review 2026-11-11, A6) and the
    # day's keeps are the ones already built (A7)
    from db import word as _word
    outings._VISITORS["probe_ghost"] = {"house": H1, "town": "x", "fort": fort}
    outings._ROOMS["probe_house"] = ["probe_room"]
    outings.reset_memo()
    check("C3c reset_memo forgets the placed visitors and the house room lists too",
          not outings._VISITORS and not outings._ROOMS)
    outings._VISITORS["probe_ghost"] = {"house": H1, "town": "x", "fort": fort}
    outings._ROOMS["probe_house"] = ["probe_room"]
    outings.reset_tables()
    check("C3c ...while the tables-only reset (a village raised mid-day) keeps who is placed",
          "probe_ghost" in outings._VISITORS and not outings._ROOMS)
    outings._VISITORS.clear()
    set_clock(HOLY, MID)
    LOC[pid] = H1                                   # the lord in a town house: no keep under him
    outings.reset_memo()
    check("C3c substrate: with nothing built, the lord's seat is the one keep in play",
          outings._forts_in_play(conn, LOC) == [_word.seat_of(conn, pid)],
          str(outings._forts_in_play(conn, LOC)))
    outings._TABLES[("probe_other_keep", HOLY.toordinal())] = {"someone": {"end": 1}}
    check("C3c a keep whose table today's passes have built is in play too (the docstring's "
          "third clause)", "probe_other_keep" in outings._forts_in_play(conn, LOC))
    outings._TABLES[("probe_other_keep", HOLY.toordinal() - 1)] = {"x": {}}
    outings._TABLES.pop(("probe_other_keep", HOLY.toordinal()), None)
    check("C3c ...and not one whose table is yesterday's (or empty)",
          "probe_other_keep" not in outings._forts_in_play(conn, LOC))
    outings.reset_memo()
    LOC[pid] = fort_rooms[0]

    # ---- C3d a servant mustering in the lord's pending party is not walked out of the keep at
    # 08:00 / 13:00 (review 2026-11-11, A10: held by outings._held_now, pinned here at castle_tick)
    set_clock(HOLY, MID)
    NOW_M = abs_of(HOLY, MID)
    LOC[A] = fort_rooms[0]
    import travel_api as _tr2
    _real_pending2 = _tr2._load_pending
    _tr2._load_pending = lambda: {"row": {"party": {"companions": [A], "knights": [],
                                                     "guards": []}},
                                  "answers": {}}
    outings.reset_memo()
    outings.castle_tick(conn, fort, NOW_M, LOC)
    check("C3d castle_tick leaves a servant of the lord's pending muster standing in the keep",
          LOC.get(A) == fort_rooms[0], str(LOC.get(A)))
    _tr2._load_pending = _real_pending2
    outings.reset_memo()
    outings.castle_tick(conn, fort, NOW_M, LOC)
    check("C3d ...and walks her out once the trip is set aside (control)",
          A not in LOC or A in ie.walking_cids())
    ie._notes.pop(A, None)
    LOC.pop(A, None)

    # ---- C4 the town receives them
    town = k_a["town"]
    for c in list(LOC):
        if c != pid:
            LOC.pop(c, None)
    LOC[pid] = H1
    ph_rows = {c: bool(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.is_placeholder, false)",
                           {"c": c})[0]) for c in (A, B, C, D, F, W)}
    # each soul on her own half: tick at the middle of each half
    seen_in, house_of_cid = set(), {}
    for half, probe_min in (("am", 10 * 60 + 30), ("pm", 15 * 60 + 30)):
        set_clock(HOLY, probe_min)
        now_h = abs_of(HOLY, probe_min)
        for c in list(LOC):
            if c != pid:
                LOC.pop(c, None)
        res_in = outings.town_tick(conn, town, now_h, LOC)
        for c in (A, B, C, D, F, W):
            if outings.half_of(c, HOLY) != half:
                continue
            info_c = outings.day_off(conn, c, HOLY)
            rooms_c = set(outings._house_rooms(conn, info_c["kin_house"]))
            seen_in.add(c)
            house_of_cid[c] = info_c["kin_house"]
            check(f"C4 [{half}] the town places {'a thin' if ph_rows[c] else 'a written'} servant "
                  f"in her kin's house", LOC.get(c) in rooms_c, str(LOC.get(c)))
            anchor = one("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
                         {"c": c})
            check(f"C4 [{half}] ... and her LOCATED_IN is still the keep (never re-anchored)",
                  bool(anchor) and anchor[0] != info_c["kin_house"] and anchor[0] in
                  set(keep_structs), str(anchor))
        # leave nobody of the other half in the house
        others = [c for c in (A, B, C, D, F, W) if outings.half_of(c, HOLY) != half and c in LOC]
        check(f"C4 [{half}] nobody whose half has not begun is in a house", not others, str(others))
    check("C4 the cast covers a thin and a written soul (or the world has only one kind)",
          len(seen_in) >= 1)
    # two of one family in one house: A and F both have K1
    same_house = [c for c in (A, F) if house_of_cid.get(c) == H1]
    check("C4 two servants of one family visit the same house (A and F share K1's)",
          len(same_house) == 2, str(house_of_cid))
    # the half's end: she leaves the map again, held while the lord talks with her
    A_half = outings.half_of(A, HOLY)
    a_s, a_e = outings.half_span(A_half)
    set_clock(HOLY, a_s + 30)
    for c in list(LOC):
        if c != pid:
            LOC.pop(c, None)
    outings.town_tick(conn, town, abs_of(HOLY, a_s + 30), LOC)
    check("C4 substrate: A stands in her kin's house mid-half", LOC.get(A) in
          set(outings._house_rooms(conn, H1)))
    set_clock(HOLY, a_e)
    _cs.in_the_lords_talk = lambda cid: cid == A
    outings.town_tick(conn, town, abs_of(HOLY, a_e), LOC)
    check("C4 her half is over, but she is mid-talk with the lord: she does not blink out",
          LOC.get(A) in set(outings._house_rooms(conn, H1)), str(LOC.get(A)))
    _cs.in_the_lords_talk = _real_talk
    outings.town_tick(conn, town, abs_of(HOLY, a_e + 1), LOC)
    check("C4 ... and when the talk ends she goes", A not in LOC, str(LOC.get(A)))
    # A2 (review 2026-11-11): a LIVE visitor who leaves the map at her half's end is banked there
    # and then - not at some later pulse a Wait could outrun
    set_clock(HOLY, w_s + 30)
    for c in list(LOC):
        if c != pid:
            LOC.pop(c, None)
    outings._VISITORS.clear()
    outings.town_tick(conn, town, abs_of(HOLY, w_s + 30), LOC)
    needs.activate(conn, W, abs_of(HOLY, w_s + 30))
    check("C4 substrate: the live cook stands in her kin's house mid-half",
          LOC.get(W) in set(outings._house_rooms(conn, H1)) and live_of(W))
    set_clock(HOLY, w_e + 1)
    outings.town_tick(conn, town, abs_of(HOLY, w_e + 1), LOC)
    check("C4 a live visitor who walks off the map at her half's end has her bars banked at once",
          W not in LOC and not live_of(W), f"{LOC.get(W)} live={live_of(W)}")
    # ROOM_CAP: a full entrance room spills, never overfills
    from tick_engine import ROOM_CAP
    set_clock(HOLY, a_s + 30)
    for c in list(LOC):
        if c != pid:
            LOC.pop(c, None)
    ent = _me.entrance_room_of(H1)
    for i in range(ROOM_CAP):
        LOC[f"probe_filler_{i}"] = ent
    outings._VISITORS.clear()
    outings.town_tick(conn, town, abs_of(HOLY, a_s + 30), LOC)
    over = [r for r in set(LOC.values()) if list(LOC.values()).count(r) > ROOM_CAP]
    check("C4 a full entrance room is never overfilled (she spills to another room or waits)",
          not over, str(over))
    for i in range(ROOM_CAP):
        LOC.pop(f"probe_filler_{i}", None)
    # a door right after arrival: the knock's seeding stands her there before any tick
    LOC.pop(A, None)
    outings._VISITORS.clear()
    n_seed = outings.seed_visitors(conn, H1, LOC)
    check("C4 seed_visitors (the knock / a reload) stands her in the house at once",
          LOC.get(A) in set(outings._house_rooms(conn, H1)) and n_seed >= 1, str(LOC.get(A)))
    # a save mid-half, entering the house: presence_seed seats her too
    LOC.pop(A, None)
    presence_seed.seed_structure_presence(conn, H1, LOC, player_id=pid, parley_members=set())
    check("C4 a reload mid-half: presence_seed on her kin's house seats her",
          LOC.get(A) in set(outings._house_rooms(conn, H1)), str(LOC.get(A)))

    # ---- C5 the house does not treat her as its servant (door answer, masked presence)
    set_clock(HOLY, a_s + 30)
    rooms_h1 = outings._house_rooms(conn, H1)
    LOC[A] = rooms_h1[0]
    keyA = hg.role_key_of(list(one("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": A})[0]))
    _real_keys = door_answer.SERVICE_KEYS
    door_answer.SERVICE_KEYS = tuple(_real_keys) + ((keyA,) if keyA not in _real_keys else ())
    occ = {o["cid"]: o for o in door_answer.occupants(conn, pid, rooms_h1[0], LOC,
                                                       abs_of(HOLY, a_s + 30))}
    check("C5 at her kin's door she is a guest, not a servant of the house (no servant rank)",
          A in occ and occ[A]["servant_rank"] is None, str(occ.get(A)))
    set_clock(HOLY, a_s - 30)
    occ2 = {o["cid"]: o for o in door_answer.occupants(conn, pid, rooms_h1[0], LOC,
                                                        abs_of(HOLY, a_s - 30))}
    check("C5 ... and outside her half the servant rank is the castle's (control)",
          A in occ2 and occ2[A]["servant_rank"] is not None, str(occ2.get(A)))
    door_answer.SERVICE_KEYS = _real_keys
    set_clock(HOLY, a_s + 30)
    thin = [c for c in (A, B, C, D, F, W) if ph_rows[c] and outings.half_of(c, HOLY) == A_half]
    if thin:
        LOC[thin[0]] = rooms_h1[0]
        masked = {m["cid"]: m for m in masked_presence.masked_in_room(conn, rooms_h1[0], LOC)}
        mlab = (masked.get(thin[0]) or {}).get("activity") or ""
        check("C5 a thin soul at her kin's reads 'On her half-day', not the kitchen",
              "half-day" in mlab, str(masked.get(thin[0])))
    else:
        note("C5 masked-presence check skipped: no thin soul of A's half among the cast")

    # ---- C6 the lord rides home before her half ends: she neither rides with him nor vanishes
    for c in list(LOC):
        if c != pid:
            LOC.pop(c, None)
    LOC[A] = rooms_h1[0]
    LOC[pid] = fort_rooms[0]
    set_clock(HOLY, a_s + 60)
    outings.on_tick(conn, abs_of(HOLY, a_s + 60), LOC, minutes=1)
    tick_engine._castle_pass(fort, (a_s + 60) // 60, str(HOLY), LOC, set(), [], random.Random(0))
    check("C6 the lord home before her half ends: she stays in her kin's house on the map",
          LOC.get(A) in set(rooms_h1), str(LOC.get(A)))
    set_clock(HOLY, a_e)
    tick_engine._castle_pass(fort, a_e // 60, str(HOLY), LOC, set(), [], random.Random(0))
    check("C6 ... and when her half ends the castle takes her back (she does not vanish)",
          LOC.get(A) is not None and LOC.get(A) not in set(rooms_h1), str(LOC.get(A)))

    if saved_pid_loc is not None:
        LOC[pid] = saved_pid_loc
    return finish()


if __name__ == "__main__":
    run()
