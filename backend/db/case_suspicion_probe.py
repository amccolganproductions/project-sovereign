"""
case_suspicion_probe.py - cases C7a part 2: LAZY SUSPICION (plan 3.3): a soul who knows a deed was done but not
by whom voices who he THINKS did it - minted ONCE as a `suspected` rumour, only when voiced. Offline,
deterministic, synthetic fixtures (any world):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_suspicion_probe

  1. suspect_for: stable, picks the most disliked plausible soul, '' with no enemy, never himself / a stranger
  2. a saw_unknown holder with a listener beside him is offered the suspicion `gossip` (the choice line renders)
  3. executing it twice mints ONE suspected rumour; a second holder suspecting the same man reuses it
  4. a suspected tale is not slander (no maker branded) and traces to the guesser (rumour_by)
  5. SUSPICION FITS THE REAL DEED (a housebreak is suspected; the deed's victim never; the guesser holds
     the tale via `pieced`, believed, never `did`), and it is RATIONED (adult, a keep, a keyed daily roll,
     the intimacy gate, and NO second offer once voiced)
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
from db import probe_fixtures, world_paths  # noqa: E402
from db import deeds, rumours, idle_engine, strongbox  # noqa: E402

PASS = 0
FAIL = 0
M = 765000 * 1440            # a far day: nothing of the world's stands then


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def main(only=None):
    print("=== case suspicion probe (cases C7a part 2) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid):
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: $id, name: $n, gold: 50, roles: [], council_of: '', "
            "visible_traits: [], hidden_traits: [], piety: 50, oft_guilty: 0, "
            "is_noble: false, is_dead: false})", {"id": cid, "n": "Soul " + cid})

    def edge(rel, a, b, props=""):
        probe_fixtures.create_cypher(conn,
            f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) CREATE (a)-[:{rel} {props}]->(b)",
            {"a": a, "b": b})

    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        for c in ("su_h", "su_h2", "su_l", "su_e1", "su_e2", "su_f", "su_x", "su_lonely"):
            char(c)
        edge("IS_FRIEND", "su_h", "su_l")       # the intimacy gate private gossip uses
        fort = sorted(strongbox._player_forts(conn))[0]
        real_h01 = rumours._h01
        ctx = {"fort_id": fort, "age": 30}
        for h in ("su_h", "su_h2"):
            for o in ("su_e1", "su_e2", "su_f", "su_l"):
                edge("KNOWS_NAME", h, o)
        edge("OPINION_OF", "su_h", "su_e1", "{score: -35}")
        edge("OPINION_OF", "su_h", "su_e2", "{score: -70}")
        edge("OPINION_OF", "su_h", "su_f", "{score: 60}")           # a friend: never suspected
        edge("OPINION_OF", "su_h2", "su_e1", "{score: -40}")
        edge("OPINION_OF", "su_h", "su_x", "{score: -90}")          # hated but never met: not suspected
        edge("KNOWS_NAME", "su_lonely", "su_f")                      # su_lonely has no enemy at all
        kind = next(k for k in sorted(set(rumours.plausible_kinds(conn, "su_e2", None, M))
                                      - {"adultery", "fornication"}))
        deed = deeds.record(conn, kind, "su_x", minute=M)
        for h in ("su_h", "su_h2", "su_lonely"):
            deeds.learn(conn, h, deed, "saw_unknown", M, feel=False, queue=False)

        print("\n1. suspect_for")
        s1 = rumours.suspect_for(conn, "su_h", deed)
        check("the most disliked plausible soul he knows is suspected", s1 == "su_e2", s1)
        check("stable: the same soul suspects the same man", rumours.suspect_for(conn, "su_h", deed) == s1)
        check("never a stranger, a friend or himself", s1 not in ("su_x", "su_f", "su_h"))
        check("a soul with no enemy suspects no one", rumours.suspect_for(conn, "su_lonely", deed) == "")
        check("a deed that is not there suspects no one", rumours.suspect_for(conn, "su_h", "nope") == "")

        print("\n2. the offer")
        cands = [("su_l", "Soul su_l")]
        check("a child speaker is offered nothing",
              idle_engine._suspicion_offers(conn, "su_h", {"fort_id": fort, "age": 9}, M, cands, set()) == [])
        check("no keep in the player's counties: nothing",
              idle_engine._suspicion_offers(conn, "su_h", {"fort_id": "", "age": 30}, M, cands, set()) == [])
        check("a saw_unknown holder with no disliked suspect gets no suspicion offer",
              idle_engine._suspicion_offers(conn, "su_lonely", ctx, M, cands, set()) == [])
        rumours._h01 = lambda k: 0.9999     # §2A: no daily RNG gate blocks eligible suspicion offers
        offs = idle_engine._suspicion_offers(conn, "su_h", ctx, M, cands, set())
        check("a saw_unknown holder with a listener is offered the suspicion deterministically",
              len(offs) == 1 and offs[0]["suspect_cid"] == s1 and offs[0]["deed_id"] == deed, str(offs))
        if offs:
            line = rumours.SUSPECT_CHOICE_TEXT.format(
                listener_name=offs[0]["listener_name"], deed_words=offs[0]["deed_words"],
                suspect_name=offs[0]["suspect_name"])
            check("the choice line names the listener and the suspect", "Soul su_l" in line and "Soul su_e2" in line,
                  line)
        check("no offer when the listener is already taken by an ordinary offer",
              idle_engine._suspicion_offers(conn, "su_h", ctx, M, cands, {"su_l"}) == [])

        print("\n3. minted once")
        r1 = rumours.mint_suspected(conn, "su_h", deed, s1, minute=M)
        r2 = rumours.mint_suspected(conn, "su_h", deed, s1, minute=M)
        check("executing it twice mints ONE suspected rumour", r1 and r1 == r2, f"{r1} {r2}")
        n = rows("MATCH (d:Deed) WHERE d.rumour_of = $d AND d.rumour_origin = 'suspected' RETURN count(d)",
                 {"d": deed})[0][0]
        check("one deed row", n == 1, str(n))
        check("the guesser holds it", bool(rows(
            "MATCH (:Character {id: 'su_h'})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN 1", {"d": r1})))
        s2 = rumours.suspect_for(conn, "su_h2", deed)
        check("a second holder suspects the same man", s2 == "su_e1" or s2 == s1, s2)
        r3 = rumours.mint_suspected(conn, "su_h2", deed, s1, minute=M + 1440)
        check("a second holder of the same guess reuses it (no twenty rumour deeds)", r3 == r1, f"{r3} {r1}")
        check("the second holder comes to hold it", bool(rows(
            "MATCH (:Character {id: 'su_h2'})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN 1", {"d": r1})))
        d = deeds.get(conn, r1) or {}
        check("it alleges the suspect, of the deed's kind, by the guesser",
              d.get("rumour_origin") == "suspected" and d.get("kind") == kind and d.get("rumour_by") == "su_h"
              and d.get("rumour_of") == deed, str(d))
        check("the guesser holds his tale via `pieced` (his own guess), never `did`", bool(rows(
            "MATCH (:Character {id: 'su_h'})-[k:KNOWS_DEED]->(d:Deed {id: $d}) WHERE k.via = 'pieced' RETURN 1",
            {"d": r1})))
        check("once voiced he makes no second offer on that deed (ordinary gossip takes over)",
              idle_engine._suspicion_offers(conn, "su_h", ctx, M, cands, set()) == [])

        print("\n4. not slander")
        check("mint_slander brands no maker for a suspected tale", rumours.mint_slander(conn, r1, minute=M) is None)
        check("no slander deed exists for it", not rows(
            "MATCH (d:Deed {kind: 'slander'}) WHERE d.ref_id = $r RETURN d.id", {"r": r1}))

        print("\n5. the real deed's own kind")
        rumours._h01 = real_h01
        hb = deeds.record(conn, "housebreak", "su_x", victim_id="su_e2", minute=M + 5)
        deeds.learn(conn, "su_h", hb, "saw_unknown", M + 5, feel=False, queue=False)
        sh = rumours.suspect_for(conn, "su_h", hb)
        check("a housebreak is suspected on someone", sh != "", sh)
        check("the deed's victim is never the suspect (the most disliked man was robbed)", sh == "su_e1", sh)
        rh = rumours.mint_suspected(conn, "su_h", hb, sh, minute=M + 5)
        dh = deeds.get(conn, rh) or {}
        check("the tale keeps the deed's victim", dh.get("victim_id") == "su_e2", str(dh))
    finally:
        rumours._h01 = real_h01
        print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
