"""
secret_knowers_probe.py - who already knows a soul's world-gen secret (user, 10-22).

Pins (seed-independent: the per-(deed, knower) roll is forced to succeed, so
the output IS the candidate set):
  C. CANDIDATES - the player is a candidate as a friend by BOND alone (no
                  opinion); a lover and a rival, in either direction, are
                  candidates; a party to the deed never is; a dead soul and a
                  child under 10 never are; a soul who is kin AND rival
                  appears once.
  R. ROLL       - with the REAL roll, every candidate returned is one of the
                  forced set (adding candidates changes nobody's draw).
  D. DOCTOR     - roll_all_secret_knowers adds only missing edges: a second run
                  writes 0; every edge there before is still there with its
                  via/minute; a deleted rolled edge comes back; no pair is
                  duplicated. The revision-14 doctor is registered and
                  WORLD_REVISION >= 14.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe secret_knowers_probe
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import world_paths, deeds, schema, annals  # noqa: E402
from db import world_doctors as wd  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class _AlwaysIn:
    def random(self):
        return 0.0


def knows_edges(conn):
    return {(r[0], r[1]): (r[2], int(r[3] or 0)) for r in rows(
        conn, "MATCH (k:Character)-[r:KNOWS_DEED]->(d:Deed) RETURN k.id, d.id, r.via, r.minute")}


def main():
    print("=== secret knowers probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        deeds.ensure_schema(conn)
        schema.ensure_migrations(conn)
        start = annals.world_start()

        check("the secret-knowers doctor is registered at revision 14",
              any(d.name == "secret-knowers" and d.revision == 14 and d.phase == wd.MIGRATION
                  for d in wd.REGISTRY) and wd.WORLD_REVISION >= 14)

        w = annals._World(conn, start)
        player = sorted(x for x, c in w.ch.items() if "Player" in c["roles"])
        holders = [r[0] for r in rows(
            conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) WHERE d.origin = 'worldgen' "
                  "AND r.role IN ['actor', 'partner'] RETURN DISTINCT c.id ORDER BY c.id")]
        holders = [h for h in holders if h in w.ch and h not in player]
        check("the world has a soul with a world-gen secret and a player",
              bool(holders) and bool(player), f"{len(holders)} holders, {player}")
        if not holders or not player:
            return
        pl = player[0]
        cid = holders[0]
        annals._load_feelings(conn, w, [cid, pl])
        now = w.start
        adults = [x for x in sorted(w.ch) if w.alive(x, now) and w.age(x, now) >= 10
                  and x not in (cid, pl) and x not in player]
        dead = next((x for x in sorted(w.ch) if w.ch[x]["dead"] and not w.alive(x, now)
                     and w.ch[x]["dob"]), None)
        child = next((x for x in sorted(w.ch) if w.ch[x]["dob"] and w.alive(x, now)
                      and w.age(x, now) < 10 and x != cid), None)
        did = rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) "
                         "WHERE d.origin = 'worldgen' RETURN d.id ORDER BY d.id",
                   {"c": cid})[0][0]
        parties = {r[0] for r in rows(conn, "MATCH (x:Character)-[:INVOLVED_IN]->(d:Deed {id: $d}) "
                                              "RETURN x.id", {"d": did})}
        free = [x for x in adults if x not in parties]
        lover_in, rival_out, rival_kin = free[0], free[1], free[2]
        party_lover = next((p for p in sorted(parties) if p != cid), None)

        # Synthetic bonds. The player is a friend by BOND with NO opinion.
        w.friends.setdefault(cid, set()).add(pl)
        w.regard.get(pl, {}).pop(cid, None)
        w.regard.setdefault(lover_in, {})[cid] = (0, 0, "lover")    # lover -> holder only
        w.regard.setdefault(cid, {})[rival_out] = (0, 0, "rival")   # holder -> rival only
        w.regard.setdefault(cid, {})[rival_kin] = (0, 0, "rival")
        w.parents[cid] = list(w.parents.get(cid, [])) + [rival_kin]  # also kin
        if party_lover:
            w.regard.setdefault(cid, {})[party_lover] = (0, 0, "lover")
        if dead:
            w.regard.setdefault(cid, {})[dead] = (0, 0, "lover")
        if child:
            w.regard.setdefault(cid, {})[child] = (0, 0, "rival")

        real_rng = annals._rng
        annals._rng = lambda *k: _AlwaysIn()
        try:
            forced = annals._secret_knowers(conn, w, cid)
        finally:
            annals._rng = real_rng
        mine = [x for x, d, _v, _m in forced if d == did]
        s = set(mine)
        check("the player is a candidate as a friend by bond alone", pl in s)
        check("a lover (their bond only) is a candidate", lover_in in s)
        check("a rival (holder's bond only) is a candidate", rival_out in s)
        check("a party to the deed is never a knower", not (s & parties), str(s & parties))
        if dead:
            check("a dead lover never knows", dead not in s)
        if child:
            check("a child rival under 10 never knows", child not in s)
        check("kin who is also a rival is rolled once",
              mine.count(rival_kin) <= 1 and len(mine) == len(s))

        real = annals._secret_knowers(conn, w, cid)
        check("the real roll returns only members of the forced candidate set",
              {x for x, d, _v, _m in real if d == did} <= s)
        check("rolled edges carry via 'worldgen' and a real minute",
              all(v == annals.VIA and m >= 1440 for _x, _d, v, m in forced))

        # --- D. the doctor, on real data ------------------------------------
        before = knows_edges(conn)
        n1 = annals.roll_all_secret_knowers(conn, start)
        after1 = knows_edges(conn)
        print(f"  doctor wrote {n1} knower(s); {len(before)} -> {len(after1)} edges")
        check("the doctor's count matches the edges gained", len(after1) - len(before) == n1,
              f"{n1} vs {len(after1) - len(before)}")
        check("every edge there before is still there, unaltered",
              all(after1.get(k) == v for k, v in before.items()))
        n2 = annals.roll_all_secret_knowers(conn, start)
        check("a second run writes nothing", n2 == 0 and knows_edges(conn) == after1, str(n2))

        gone = next(((k, d) for (k, d), (v, _m) in sorted(after1.items())
                     if v == annals.VIA and (k, d) not in before), None)
        if gone:
            conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
                         {"c": gone[0], "d": gone[1]})
            n3 = annals.roll_all_secret_knowers(conn, start)
            check("a deleted rolled edge comes back, once, and nothing else",
                  n3 == 1 and knows_edges(conn) == after1, str(n3))
        else:
            print("  (the doctor added nothing here; the deleted-edge check is skipped)")

        dup = rows(conn, "MATCH (k:Character)-[r:KNOWS_DEED]->(d:Deed) "
                         "RETURN k.id, d.id, count(r) AS n ORDER BY n DESC LIMIT 1")
        check("no (knower, deed) pair is duplicated", not dup or int(dup[0][2]) == 1,
              str(dup[:1]))
    finally:
        del conn
        db.close()
        print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
        for f in FAILED:
            print(f"  FAILED: {f}")
        sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
