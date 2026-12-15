"""THE KEEPER'S LEDGER and THE COMPANION'S BED (bug inbox 2026-11-12).

The lord took the Dove Chamber at the counter panel, forgot which room it
was, woke the keeper and asked; the keeper had never been told and invented
one ("the one with the small hearth near the loft"). His sister, lodged in
the loft by the same booking, did not know her bed either.

  K1  the KEEPER's house facts carry tonight's ledger: the lord's chamber and
      the sister's loft bed
  K2  a hand of the house who is not the keeper gets no ledger
  K3  a keeper who does not know the lord's name never writes it: the guest
      is "<descriptor>, whose name you do not have"
  K4  ...and once he knows it, the name is there
  K5  the ledger is not clipped with the other house lines
  K6  no beds let tonight: no ledger line
  B1  the sister's own line: a bed in the loft, the lord in the Dove Chamber
  B2  a soul sharing the lord's room is told so
  B3  the lord himself, and a stranger with no booking, get nothing
"""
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402
from db import probe_fixtures as pf  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" — {detail}"))


def run(conn):
    from db import lodging as L
    from db import venue_facts as vf
    from db import lodging_probe as LP
    from db import name_knowledge as nk

    L.configure(conn)
    fx = LP.build_fixture(conn)
    pid, sid = fx.pid, fx.inn_a
    ids = LP.room_ids(conn, sid)
    taproom = ids.get("Taproom") or next(iter(ids.values()))
    for cid, role in (("probe_ledger_keeper", "Innkeeper"), ("probe_ledger_potboy", "Potboy")):
        pf.create_full(conn, "Character", {"id": cid, "name": f"Probe {role}", "roles": [role],
                                           "gender": "male", "is_dead": False})
        conn.execute("MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
                     "CREATE (c)-[:LOCATED_IN]->(b)", {"c": cid, "b": sid})
    keeper, potboy = "probe_ledger_keeper", "probe_ledger_potboy"
    check("fixture: the planted keeper keeps the house", L.keeper_of(conn, sid) == keeper,
          str(L.keeper_of(conn, sid)))
    sister = ph.rows(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                           "AND coalesce(c.is_dead, false) = false AND c.id <> $k AND c.id <> $p "
                           "RETURN c.id ORDER BY c.id LIMIT 1", {"k": keeper, "p": potboy})[0][0]
    lord_name = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": pid})[0][0]

    L.release_expired(10 ** 9)
    check("K6 no beds let tonight: no ledger line", vf.ledger_line(conn, keeper, sid) == "")

    f = L.inn_facts(conn, sid)
    dove = f["private_free"][0]
    now = L.now_abs(conn)
    t1 = L.lease_end(now)
    L.book(sid, dove, pid, [pid], now - 10, t1, 5)
    L.book(sid, L.LOFT_NAME, pid, [sister], now - 10, t1, 2)

    line = vf.ledger_line(conn, keeper, sid)
    check("K1 the keeper's ledger names the lord's chamber and the loft bed",
          dove in line and L.LOFT_NAME in line and "LEDGER" in line, line)
    check("K2 a hand who is not the keeper gets no ledger", vf.ledger_line(conn, potboy, sid) == "")
    known = nk.knows_name(conn, keeper, pid)
    if not known:
        check("K3 an unnamed lord is never named in the keeper's book",
              lord_name not in line and "whose name you do not have" in line, line)
        nk.ensure_knows_name(conn, keeper, pid, "probe", now)
        line2 = vf.ledger_line(conn, keeper, sid)
        # (diff review 11-12) KNOWS_NAME alone is seeded by station across his
        # lands: a keeper who never MET him still cannot put the name to him.
        check("K4a knowing the name but never having met him: still unnamed",
              lord_name not in line2 and "whose name you do not have" in line2, line2)
        from db import acquaintance
        acquaintance.ensure_has_met(conn, keeper, pid)
        line2 = vf.ledger_line(conn, keeper, sid)
        check("K4 once he has met him and knows the name, it is there", lord_name in line2, line2)
    else:
        print("NOTE: the keeper already knew the lord's name; K3 skipped")
        check("K4 a keeper who knows the name writes it", lord_name in line, line)
    facts = vf.house_facts(conn, keeper, taproom)
    check("K5 house_facts carries the whole ledger, unclipped",
          bool(facts) and facts[-1] == vf.ledger_line(conn, keeper, sid), str(facts[-1:]))

    b1 = vf.tonight_bed_line(conn, sister, pid)
    check("B1 the sister knows her loft bed and the lord's chamber",
          L.LOFT_NAME in b1 and dove in b1, b1)
    L.release_expired(10 ** 9)
    L.book(sid, dove, pid, [pid, sister], now - 10, t1, 5)
    b2 = vf.tonight_bed_line(conn, sister, pid)
    check("B2 a soul sharing his room is told so", dove in b2 and "share" in b2, b2)
    check("B3 the lord himself gets no bed line", vf.tonight_bed_line(conn, pid, pid) == "")
    check("B3 a soul with no booking gets none", vf.tonight_bed_line(conn, keeper, pid) == "")
    L.book(sid, L.LOFT_NAME, "probe_stranger_b4", [potboy], now - 10, t1, 2)
    check("B4 a stranger's bed in the same house is no company of his: no line",
          vf.tonight_bed_line(conn, potboy, pid) == "", vf.tonight_bed_line(conn, potboy, pid))
    L.release_expired(10 ** 9)

    # KEYS AT THE COUNTER (inn & arrival W2a wiring): the counter booking cuts
    # the key to his chamber and hands it to him; the loft has none.
    from db import keys
    LP.set_gold(conn, pid, 5000)
    for k in keys.keys_of(conn, pid):
        keys.take(conn, k["id"])
    res = L.rent_at_counter(conn, pid, sid, room_name=dove, check_inside=False)
    mine = [k for k in keys.keys_of(conn, pid) if (k.get("blob") or {}).get("structure_id") == sid]
    check("KY1 the counter booking hands him the key to his chamber",
          bool(res.get("ok")) and len(mine) == 1 and dove in (mine[0].get("name") or ""),
          f"{res.get('ok')} {res.get('reason')} {[k.get('name') for k in mine]}")
    check("KY1 ...and the response names it", dove in " ".join(res.get("keys") or []), str(res.get("keys")))
    res2 = L.rent_at_counter(conn, pid, sid, room_name=dove, check_inside=False)
    mine2 = [k for k in keys.keys_of(conn, pid) if (k.get("blob") or {}).get("structure_id") == sid]
    check("KY2 asking again cuts no second key", bool(res2.get("ok")) and len(mine2) == 1, str(len(mine2)))
    L.release_expired(10 ** 9)
    for k in keys.keys_of(conn, pid):
        keys.take(conn, k["id"])
    L.rent_at_counter(conn, pid, sid, room_name=L.LOFT_NAME, check_inside=False)
    check("KY3 a loft bed carries no key",
          not [k for k in keys.keys_of(conn, pid) if (k.get("blob") or {}).get("structure_id") == sid])
    L.release_expired(10 ** 9)


def main():
    work = tempfile.mkdtemp(prefix="inn_ledger_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        db, conn = ph.open_world(ph.fresh_world(work, src, "inn_ledger_probe"))
        ph.assert_single_identity()
        ph.wire(conn)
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
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
