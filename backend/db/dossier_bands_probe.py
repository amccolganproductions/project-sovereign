"""Dossier skill BANDS (never numbers) + the Marital status row's data.

A  every skill band contains the true value; known/acquaintance/stranger tiers
B  stable between two calls
C  widths widen known -> acquaintance -> stranger
D  the payload carries no raw value (only name/tier/band/word)
E  known has a word, the others none; a learned skill is known, the rest not
F  marital_of: unwed, married (+ a second wife), betrothed, concubine, widowed,
   a widow who REMARRIED is married, a divorcee is unwed, a lover is never read,
   the dead are None

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe dossier_bands_probe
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="dossier_bands_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        db, conn = ph.open_world(ph.fresh_world(work, src, "dossier_bands_probe"))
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
    for f in FAILED:
        print(f"  FAILED {f}")
    return 1 if FAILED else 0


def wipe(conn, cid):
    for rel in ("MARRIED_TO", "BETROTHED_TO", "CONCUBINE_OF", "WIDOW_OF",
                "FORMER_SPOUSE_OF", "IS_LOVER"):
        for q in (f"MATCH (a:Character {{id: $c}})-[r:{rel}]->(b:Character) DELETE r",
                  f"MATCH (b:Character)-[r:{rel}]->(a:Character {{id: $c}}) DELETE r"):
            try:
                conn.execute(q, {"c": cid})
            except Exception:
                pass


def run(conn):
    from db import skills as sk
    from db import familiarity as fam
    from db import marital as mar
    from db import death_engine as de
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    sk.ensure_schema(conn)
    fam.ensure_schema(conn)
    de.ensure_schema(conn)
    for ddl in ("CREATE REL TABLE CONCUBINE_OF (FROM Character TO Character, since DATE)",
                "CREATE REL TABLE BETROTHED_TO (FROM Character TO Character, wed_day DATE)",
                "CREATE REL TABLE FORMER_SPOUSE_OF (FROM Character TO Character, "
                "since DATE, reason STRING)"):
        try:
            conn.execute(ddl)
        except Exception:
            pass

    ids = [r[0] for r in rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                              "RETURN c.id ORDER BY c.id")]
    pr = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")
    pid = pr[0][0] if pr else ids[0]
    kin_ids = {r[0] for r in rows(
        "MATCH (a:Character {id: $p})-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|CONCUBINE_OF]"
        "-(k:Character) RETURN k.id", {"p": pid})}
    met = {r[0] for r in rows("MATCH (a:Character {id: $p})-[:HAS_MET]-(k:Character) "
                              "RETURN k.id", {"p": pid})}
    stranger = next((c for c in ids if c != pid and c not in kin_ids and c not in met
                     and not fam.given(conn, pid, c) and fam.tier(conn, pid, c) == 0), None)
    check("a stranger exists", stranger is not None)

    def widths(ds):
        return {d["name"]: d["band"][1] - d["band"][0] for d in ds if d["band"]}

    def contained(ds, who):
        ok = True
        for d in ds:
            t = sk.skill_of(conn, who, d["name"]) / 20.0
            ok = ok and d["band"] is not None and d["band"][0] <= t <= d["band"][1]
        return ok

    # ---- stranger
    ds = sk.dossier_skills(conn, pid, stranger)
    check("A stranger: five skills, tier stranger, band present, word None",
          len(ds) == 5 and all(d["tier"] == "stranger" and d["band"] and d["word"] is None
                               for d in ds), str(ds))
    check("A stranger's band contains the true value", contained(ds, stranger))
    check("B stranger's bands are stable", ds == sk.dossier_skills(conn, pid, stranger))
    check("D no raw value in the payload",
          all(set(d) == {"name", "tier", "band", "word"} for d in ds))
    check("D bands are 0..1 fractions",
          all(0.0 <= d["band"][0] <= d["band"][1] <= 1.0 for d in ds))
    ws = widths(ds)

    # ---- acquaintance
    acq = next((c for c in ids if c not in (pid, stranger) and c not in kin_ids
                and c not in met), None)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:HAS_MET]->(b)", {"a": pid, "b": acq})
    t = fam.tier(conn, pid, acq)
    check("the met soul reads as tier 1", t == 1, str(t))
    da = sk.dossier_skills(conn, pid, acq)
    check("A acquaintance: tier acquaintance, no word, contains value",
          all(d["tier"] == "acquaintance" and d["word"] is None for d in da)
          and contained(da, acq), str(da))
    check("B acquaintance bands are stable", da == sk.dossier_skills(conn, pid, acq))
    wa = widths(da)

    # ---- known: self
    dk = sk.dossier_skills(conn, pid, pid)
    check("A self: known, word, contains value",
          all(d["tier"] == "known" and d["word"] for d in dk) and contained(dk, pid))
    wk = widths(dk)
    check("C widths widen known -> acquaintance -> stranger",
          all(wk[n] < wa[n] < ws[n] for n in wk), f"{wk} {wa} {ws}")

    # ---- learned skill
    sk.learn_skill(conn, pid, stranger, "martial", "witnessed", 100)
    dl = {d["name"]: d for d in sk.dossier_skills(conn, pid, stranger)}
    check("E a learned skill is known with a word, the rest stay strangers",
          dl["martial"]["tier"] == "known" and dl["martial"]["word"]
          and all(dl[n]["tier"] == "stranger" for n in sk.SKILLS if n != "martial"))
    check("A learned band contains the value",
          dl["martial"]["band"][0] <= sk.skill_of(conn, stranger, "martial") / 20.0
          <= dl["martial"]["band"][1])

    # ---- marital
    pool = [c for c in ids if c != pid]
    for c in pool[-16:]:
        wipe(conn, c)
    unwed = pool[-15]
    check("F unwed", mar.marital_of(conn, unwed) == {"status": "unwed", "to": None})
    w1, w2, h = pool[-1], pool[-2], pool[-3]
    wed = ("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
           "CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)")
    conn.execute(wed, {"a": h, "b": w1})
    m = mar.marital_of(conn, h)
    check("F married to the wife", m == {"status": "married", "to": w1}, str(m))
    conn.execute(wed, {"a": h, "b": w2})
    m = mar.marital_of(conn, h)
    check("F two wives: still married, a count of the rest",
          m["status"] == "married" and m.get("more") == 1 and m["to"] in (w1, w2), str(m))
    check("F the named wife is stable", m == mar.marital_of(conn, h))
    a, b = pool[-4], pool[-5]
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:BETROTHED_TO]->(b)", {"a": a, "b": b})
    check("F betrothed, from either side",
          mar.marital_of(conn, a) == {"status": "betrothed", "to": b}
          and mar.marital_of(conn, b) == {"status": "betrothed", "to": a})
    c, pat = pool[-6], pool[-7]
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:CONCUBINE_OF]->(b)", {"a": c, "b": pat})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_LOVER]->(b), (b)-[:IS_LOVER]->(a)", {"a": c, "b": pat})
    check("F a concubine who is also a lover is a concubine",
          mar.marital_of(conn, c) == {"status": "concubine", "to": pat})
    lo1, lo2 = pool[-8], pool[-9]
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_LOVER]->(b), (b)-[:IS_LOVER]->(a)", {"a": lo1, "b": lo2})
    check("F a lover alone reads unwed (secret)",
          mar.marital_of(conn, lo1) == {"status": "unwed", "to": None})
    wd, late, nh = pool[-10], pool[-11], pool[-12]
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:WIDOW_OF]->(b)", {"a": wd, "b": late})
    check("F a widow", mar.marital_of(conn, wd) == {"status": "widowed", "to": None})
    check("F the late husband is not 'widowed' by her edge",
          mar.marital_of(conn, late)["status"] == "unwed")
    conn.execute(wed, {"a": wd, "b": nh})
    check("F a widow who remarried is married",
          mar.marital_of(conn, wd) == {"status": "married", "to": nh})
    dv, ex = pool[-13], pool[-14]
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:FORMER_SPOUSE_OF {reason: 'x'}]->(b)", {"a": dv, "b": ex})
    check("F a divorcee is unwed", mar.marital_of(conn, dv)["status"] == "unwed")
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": ex})
    check("F the dead carry no marital row", mar.marital_of(conn, ex) is None)
    check("F no id, no row", mar.marital_of(conn, "") is None)


if __name__ == "__main__":
    sys.exit(main())
