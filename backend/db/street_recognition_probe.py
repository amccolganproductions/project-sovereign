"""Offline probe: the street knows him (Inn & Arrival W8, server half).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe street_recognition_probe

/life (world_api.world_settlement_life) gives each drawn figure `sees_lord`,
computed by db/street_recognition from the lord-constant causes read ONCE plus
the met set /life already holds - no per-soul query - and the rule is
db/recognition.py's (this probe checks the two agree).

  S1  /life carries `sees_lord: bool` on every drawn figure
  S2  plain clothes + no retinue + nobody met + outside the seat county: all false
  S3  gentry clothes: all true.   S4  a retinue of two: all true
  S5  a met soul is true (and only he, when nothing else holds)
  S6  the seat cause: exactly the souls recognition.known_by_sight says
  S7  the query count of the per-viewer pass does not grow with the crowd
  S8  with the real world's causes the pass agrees with recognition.sees_lord
      soul for soul

Causes are forced by patching recognition's lord-constant readers (garments,
retinue, seat counties) and the met set, then restored; the per-viewer parts
(blind, voiced, household, the sight roll, the batched homes) run for real.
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

import main  # noqa: E402
import move_engine  # noqa: E402
import world_api  # noqa: E402
from db import lieges  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import recognition as R  # noqa: E402
from db import street_recognition as SR  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


class CountingConn:
    """A connection that counts the queries run through it."""
    def __init__(self, conn):
        self._c = conn
        self.n = 0

    def execute(self, *a, **k):
        self.n += 1
        return self._c.execute(*a, **k)

    def __getattr__(self, k):
        return getattr(self._c, k)


class Patch:
    """Swap attributes on a module; restore on exit."""
    def __init__(self, *triples):
        self.t = triples
        self.old = []

    def __enter__(self):
        for mod, name, val in self.t:
            self.old.append((mod, name, getattr(mod, name)))
            setattr(mod, name, val)
        return self

    def __exit__(self, *exc):
        for mod, name, val in reversed(self.old):
            setattr(mod, name, val)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def run():
    conn = main.conn
    pid = lieges.player_id(conn)
    check("substrate: a living player", bool(pid))
    # A town of the lord's own county (where his household and its neighbours sleep).
    home_fort = move_engine._home_fort(pid)
    ccty = (rows("MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                 "RETURN c.id ORDER BY c.id LIMIT 1", {"f": home_fort}) or [[None]])[0][0]
    town = (rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                 "WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1",
                 {"c": ccty}) or [[None]])[0][0] if ccty else None
    town = town or (rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                         "RETURN s.id ORDER BY s.id LIMIT 1") or [[None]])[0][0]
    check("substrate: a Settlement", bool(town))
    if not (pid and town):
        return finish()
    from db.generate_on_demand import ensure_layout_geometry
    ensure_layout_geometry(conn, town)
    move_engine.place_player(town)
    try:
        move_engine.seed_street(town)
    except Exception as exc:
        print(f"[probe] seed_street: {exc}")

    # ---- S1: the field is on every figure ----
    people = world_api.world_settlement_life(town)["people"]
    print(f"[probe] {len(people)} figures drawn in {town}")
    check("S1 /life draws at least one figure to test", len(people) >= 1, str(len(people)))
    check("S1 every figure carries a boolean sees_lord",
          all(isinstance(p.get("sees_lord"), bool) for p in people))

    county = R._county_of(conn, town)
    check("substrate: the town has a county", bool(county), str(county))

    # The viewers: souls with a bed, the first sixty of the lord's own county
    # (the seat cause needs locals), the lord excluded.
    viewers = []
    cache = {}
    for (cid, bed) in rows(
            "MATCH (c:Character)-[:SLEEPS_AT]->(l:LocationNode) WHERE c.id <> $p "
            "AND coalesce(c.is_dead, false) = false RETURN c.id, l.id ORDER BY c.id LIMIT 6000",
            {"p": pid}):
        if cid in viewers:
            continue
        top = move_engine.outdoor_of(bed)
        if top not in cache:
            cache[top] = R._county_of(conn, top) if top else None
        if cache[top] == county:
            viewers.append(cid)
        if len(viewers) >= 60:
            break
    check("substrate: a sixty-soul sample of the county, with beds", len(viewers) >= 30,
          str(len(viewers)))

    no_one = lambda *a, **k: False                          # noqa: E731
    plain = [(R, "marked_by_garments", no_one),
             (R, "retinue", lambda *a, **k: []),
             (R, "seat_counties", lambda *a, **k: set()),
             (nk, "_serves_this_lord", no_one),
             (nk, "voiced_known", no_one)]

    def ask(patches, met_ids=frozenset(), who=None, cc=None):
        with Patch(*patches):
            ctx = SR.lord_context(cc or conn, pid)
            return SR.sees_lord_many(cc or conn, ctx, who or viewers, set(met_ids), town)

    # ---- S2: plain, unmet, away from his seat -> nobody ----
    got = ask(plain)
    check("S2 plain clothes, no retinue, unmet, outside the seat county: all false",
          not any(got.values()), str([v for v, b in got.items() if b][:5]))

    # ---- S3: gentry clothes -> everybody ----
    got = ask([(R, "marked_by_garments", lambda *a, **k: True)] + plain[1:])
    check("S3 gentry clothes: all true", all(got.values()),
          str([v for v, b in got.items() if not b][:5]))

    # the endpoint itself, end to end: gentry clothes -> every drawn figure
    # (but the lord's own company, who are household) sees him; plain -> none
    with Patch((R, "marked_by_garments", lambda *a, **k: True), *plain[1:]):
        pe = world_api.world_settlement_life(town)["people"]
    check("S3 /life under gentry clothes: every drawn figure sees_lord",
          bool(pe) and all(p["sees_lord"] for p in pe), str([p["id"] for p in pe if not p["sees_lord"]]))
    with Patch(*plain), Patch((world_api, "_met_set", lambda: set())):
        pe = world_api.world_settlement_life(town)["people"]
    check("S2 /life in plain clothes, unmet, no retinue, unseated: no figure sees_lord",
          bool(pe) and not any(p["sees_lord"] for p in pe), str([p["id"] for p in pe if p["sees_lord"]]))

    # ---- S4: a retinue of two -> everybody (and a retinue of one -> nobody) ----
    two = ["retinue_a", "retinue_b"]
    got = ask([(R, "retinue", lambda *a, **k: two)] + [x for x in plain if x[1] != "retinue"])
    check("S4 a retinue of two: all true", all(got.values()),
          str([v for v, b in got.items() if not b][:5]))
    got = ask([(R, "retinue", lambda *a, **k: two[:1])] + [x for x in plain if x[1] != "retinue"])
    check("S4 a retinue of one: nobody (RETINUE_MIN is two)", not any(got.values()))
    # a retinue member himself sees only ONE companion beside the lord
    got = ask([(R, "retinue", lambda *a, **k: two)] + [x for x in plain if x[1] != "retinue"],
              who=two + viewers[:3])
    check("S4 a member of a retinue of two does not count himself (sees one other)",
          not got["retinue_a"] and not got["retinue_b"] and all(got[v] for v in viewers[:3]),
          str({k: got[k] for k in two}))

    # ---- S5: a met soul ----
    met_one = viewers[0]
    got = ask(plain, met_ids={met_one})
    check("S5 a met soul sees him, and only he when nothing else holds",
          got[met_one] and sum(got.values()) == 1, str([v for v, b in got.items() if b]))

    # ---- S6: the seat cause = recognition.known_by_sight, soul for soul ----
    seat = [(R, "seat_counties", lambda *a, **k: {county})]
    got = ask(plain[:2] + seat + plain[3:])
    with Patch(*(plain[:2] + seat + plain[3:])):
        want = {v: R.known_by_sight(conn, v, pid, room_id=town) for v in viewers}
    bad = [v for v in viewers if got[v] != want[v]]
    check("S6 the seat cause agrees with recognition.known_by_sight for every soul",
          not bad, str(bad[:5]))
    check("S6 ...and it is neither everybody nor nobody (the 30% roll runs)",
          0 < sum(got.values()) < len(viewers), f"{sum(got.values())}/{len(viewers)}")
    # away from his seat nobody knows him by sight
    got = ask(plain)
    check("S6 a lord out of his seat county is known by sight by nobody", not any(got.values()))

    # ---- S7: the pass does not query per soul ----
    cc_small, cc_big, cc_plain = CountingConn(conn), CountingConn(conn), CountingConn(conn)
    cfg = plain[:2] + seat + plain[3:]
    with Patch(*cfg):
        ctx = SR.lord_context(conn, pid)
        SR.sees_lord_many(cc_small, ctx, viewers[:12], set(), town)
        SR.sees_lord_many(cc_big, ctx, viewers, set(), town)
        SR.sees_lord_many(cc_plain, ctx, [], set(), town)
    print(f"[probe] queries: 12 viewers {cc_small.n}, {len(viewers)} viewers {cc_big.n}")
    check("S7 sixty viewers cost no more than a handful of queries over twelve",
          cc_big.n <= cc_small.n + 8 and cc_big.n < len(viewers) // 2,
          f"{cc_small.n} -> {cc_big.n}")
    cc_g = CountingConn(conn)
    with Patch((R, "marked_by_garments", lambda *a, **k: True), *plain[1:]):
        ctx = SR.lord_context(conn, pid)
        SR.sees_lord_many(cc_g, ctx, viewers, set(), town)
    check("S7 the gentry-clothes pass reads the database zero times for sixty souls",
          cc_g.n == 0, str(cc_g.n))

    # ---- S8: the real world's causes agree with recognition.sees_lord ----
    ctx = SR.lord_context(conn, pid)
    got = SR.sees_lord_many(conn, ctx, viewers, world_api._met_set(), town)
    with Patch((R, "_room_of", lambda c, cid, locations=None, _o=R._room_of:
                (town if cid == pid else _o(c, cid, locations)))):
        want = {v: R.sees_lord(conn, v, pid, room_id=town) for v in viewers}
    bad = [v for v in viewers if got[v] != want[v]]
    check("S8 with the world's own causes the pass agrees with recognition.sees_lord",
          not bad, f"{len(bad)} differ, e.g. {bad[:3]} got={[got[v] for v in bad[:3]]}")
    return finish()


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    run()
