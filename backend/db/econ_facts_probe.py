"""Commodities FACTS probe — what souls are told of the stores and their trade
(db/econ_facts.py, the SECTION 0.7 / 0.775 / 0.78 lines in main.py).

A   A resident of the player's county is told how the county is fed and what
    is dear or cheap: plain sentences, no template braces, no numbers.
B   The player's steward (standing in the lord's county) is told the stores,
    the barn and his first care; a soul with no office is told none of that.
C   A merchant who has led a train is told his trade; a soul with no trade gets
    no trade lines.
The lines are printed so a reader can judge them; the checks only guard shape.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe econ_facts_probe
"""
import os
import re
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

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def _clean(lines):
    """Plain sentences: no template braces, no digits, no empty lines."""
    return all(l and "{" not in l and "}" not in l and not re.search(r"\d", l)
               and l.strip().endswith(".") for l in lines)


def main():
    work = tempfile.mkdtemp(prefix="econ_facts_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "econ_facts_probe"))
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


def run(conn):
    from db import econ, econ_facts as ef, econ_step, manpower, merchant_travel as mt

    w_ord, w_date = econ.world_date(conn)
    st = econ.load(conn)
    econ.ensure_seeded(conn, st, w_ord, w_date)
    mp = manpower.load_state(conn)
    if not mp.get("counties"):
        manpower.ensure_all(conn, mp)
    for k in range(3):                       # a few weeks so bands and flow exist
        econ_step.week_step(conn, st, mp["counties"], w_ord + 7 * (k + 1))
    econ.save(conn, st)

    # The player's county and a resident of it.
    row = ph.rows(conn,
                  "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->"
                  "(c:LocationNode {type: 'County'}) WHERE 'Player' IN p.roles "
                  "RETURN t.id, c.id, p.id ORDER BY t.id LIMIT 1")
    check("the world has a player county", bool(row))
    if not row:
        return
    tid, cty, pid = row[0]
    souls = ph.rows(conn,
                    "MATCH (county:LocationNode {id: $c})-[:CONTAINS*1..6]->(l:LocationNode)"
                    "<-[:LOCATED_IN]-(s:Character) WHERE NOT 'Player' IN s.roles "
                    "AND coalesce(s.is_dead, false) = false "
                    "RETURN s.id, s.roles ORDER BY s.id LIMIT 40", {"c": cty})
    check("the player's county has residents", bool(souls))
    if not souls:
        return

    # A
    sid = souls[0][0]
    lines = ef.county_lines(conn, st, ef.county_of(conn, sid), w_date, sid)
    print("  [resident]", lines)
    check("A a resident is told how the county is fed", bool(lines) and "fed" in lines[0])
    check("A the resident's lines are plain sentences", _clean(lines))

    # B
    officer = next((s for s, roles in souls
                    if {r.strip().lower().replace(" ", "_") for r in (roles or [])}
                    & (ef.STORE_OFFICERS | ef.LEDGER_OFFICERS)), None)
    commoner = next((s for s, roles in souls
                     if not {r.strip().lower().replace(" ", "_") for r in (roles or [])}
                     & (ef.STORE_OFFICERS | ef.LEDGER_OFFICERS | {"merchant"})), None)
    if officer:
        sl = ef.stores_lines(conn, officer, st)
        print("  [officer]", sl)
        check("B the lord's officer is told the county's stores", bool(sl) and _clean(sl))
    else:
        print("  (no steward or chancellor standing in the player's county on this world)")
    if commoner:
        check("B a soul with no office is told nothing of the stores",
              ef.stores_lines(conn, commoner, st) == [])
        check("C a soul with no trade gets no trade lines",
              ef.trade_lines(conn, commoner, st) == [])

    # C — set a merchant on the road, then ask him.
    fin = {}
    mrow = mt.spawn_weekly(conn, fin, w_ord // 7 + 5, w_ord + 35, econ=st)
    if mrow:
        mcid = mrow.get("char_id")
        econ.save(conn, st)
        tl = ef.trade_lines(conn, mcid, st)
        print("  [merchant]", tl)
        check("C a merchant is told his trade", bool(tl) and _clean(tl))
    else:
        print("  (no train set out on this world's first week)")

    # D (scarcity v2.4): a master bound to an UNBUILT (level 0) site keeps no works, so he is told
    # nothing about its output; the same man at a built one (level 1) is.
    def _lines_at(level):
        st_d = {"counties": {"c_d": {"industries": [{"id": "ind|c_d|smith|0", "kind": "smith", "level": level,
                                                      "settlement_id": "", "master_cid": "m_d", "vacant_since": 0}],
                                      "has_sea": False, "flow": {}, "stock": {}}}}
        return ef._master_lines(conn, st_d, "m_d", {})
    check("D a master of an unbuilt (level 0) site is told no stint; a built one is",
          _lines_at(0) == [] and bool(_lines_at(1)) and "smithy" in _lines_at(1)[0],
          f"{_lines_at(0)} / {_lines_at(1)}")


if __name__ == "__main__":
    sys.exit(main())
