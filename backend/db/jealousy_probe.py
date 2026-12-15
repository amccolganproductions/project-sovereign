"""
jealousy_probe.py - JEALOUSY epic J1 (db/jealousy.py + the esteem hooks).

Verifies, on a world COPY with its own minted cast (passes on any world):
 1. STORAGE. Character.jealousy exists (DEFAULT -1); an old row reads through the front door as a dealt value, written
    ONCE, deterministic (the pure deal() agrees); a stored value is returned as is and never re-dealt.
 2. TRAIT SHIFTS. Paranoid/Arrogant raise it, Trusting/Content/Humble lower it, by the table; the die is crc32-keyed
    (the same id deals the same), bounded, and never touches the global `random` stream.
 3. BAND WORDS. Five words, even 20-point bands, never a number.
 4. SCARS. Forgiving x0.5, Vengeful x1.5 (never rounded to nothing), clamp 0..100, a positive scar never lowers it.
 5. ESTEEM, COMPLEMENTED. The dial: envy fires more readily at a high disposition and less at a low one (esteem_core and
    virtues._lean); zero at 50 (esteem_core identical to the old call). ENVY_ESTEEM / ENVY_OPINION stay fixed on earn
    and a broken flag gives back exactly what it gave, whatever the disposition; the lived deepen bites 2 ** ((D-50)/30).
 6. THE JUDGE INPUTS. deed_virtues_for: a married_other intimacy betrays Chaste AND Loyal, the pinned table unchanged.
    The wronged step lands with NO values; no mirror boost for the wronged; Deviant takes no wronged step on a partner's
    affair but their own values still judge; deeds._esteem_judge wires wronged from stake_of end to end.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe jealousy_probe
"""
import datetime
import os
import random
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def main():
    work = tempfile.mkdtemp(prefix="jealousy_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "jealousy_probe"))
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
        print(f"  FAILED: {f}")
    return 1 if FAILED else 0


def run(conn):
    from db import deeds, generator, jealousy as jl, virtues as V
    from db.placeholder_generator import insert_placeholder_char

    ph.wire(conn)
    n = {"i": 0}

    def soul(tag, traits=(), values=(), hidden=(), outlook=50, gender="Male", year=1066):
        n["i"] += 1
        cid = f"jl_{tag}_{n['i']}"
        insert_placeholder_char(conn, cid, f"Jl{n['i']} {tag}", datetime.date(year - 30, 3, 3), gender,
                                roles=["Resident"], visible_traits=list(traits))
        conn.execute("MATCH (c:Character {id: $c}) SET c.values = $v, c.hidden_traits = $h, c.outlook = $o",
                     {"c": cid, "v": list(values), "h": list(hidden), "o": outlook})
        return cid

    def setj(cid, d):
        conn.execute("MATCH (c:Character {id: $c}) SET c.jealousy = $j", {"c": cid, "j": d})

    def raw(cid):
        return int(one(conn, "MATCH (c:Character {id: $c}) RETURN c.jealousy", {"c": cid})[0])

    def opinion(a, b):
        r = one(conn, "MATCH (a:Character {id: $a})-[e:OPINION_OF]->(b:Character {id: $b}) RETURN e.score",
                {"a": a, "b": b})
        return int(r[0]) if r else 0

    def esteem(a, b):
        return V.esteem_row(conn, a, b)

    def j(k, a, shows=(), betrays=(), weight=1.0, **kw):
        return V.judge(conn, k, a, shows, betrays, weight, "probe", **kw)

    # ------------------------------------------------------------------ 1. storage
    cols = [r[1] for r in rows(conn, "CALL table_info('Character') RETURN *")]
    check("1. Character.jealousy exists after the migrations", "jealousy" in cols)
    old = soul("old", ["Paranoid", "Brave"])
    check("1. a fresh/old row holds -1 (not yet dealt)", raw(old) == -1, str(raw(old)))
    d1 = jl.jealousy_of(conn, old)
    check("1. the front door deals it (a dealt value >= 0) = the pure deal, and WRITES it once",
          d1 == jl.deal(old, ["Paranoid", "Brave"]) and raw(old) == d1 and d1 >= 0, f"{d1} {raw(old)}")
    setj(old, 77)
    check("1. a stored value is returned as is, never re-dealt", jl.jealousy_of(conn, old) == 77)
    ro = soul("ro", ["Trusting"])
    d_ro = jl.jealousy_of(conn, ro, write=False)
    check("1. write=False reads the same deal and leaves the row at -1", d_ro == jl.deal(ro, ["Trusting"]) and raw(ro) == -1)
    check("1. an unknown soul reads 50, never raises", jl.jealousy_of(conn, "nobody-here") == 50)

    # ------------------------------------------------------------------ 2. trait shifts
    st0 = random.getstate()
    base = jl.deal("shift-x", [])
    check("2. Paranoid +15", jl.deal("shift-x", ["Paranoid"]) - base == 15)
    check("2. Arrogant +10", jl.deal("shift-x", ["Arrogant"]) - base == 10)
    check("2. Trusting -12, Content -12, Humble -10",
          base - jl.deal("shift-x", ["Trusting"]) == 12 and base - jl.deal("shift-x", ["Content"]) == 12
          and base - jl.deal("shift-x", ["Humble"]) == 10)
    check("2. the die is keyed: the same id deals the same, and it is bounded +/-12 around 50",
          jl.deal("shift-x", []) == base and all(abs(jl.deal(f"k{i}", []) - 50) <= jl.DIE for i in range(300)))
    check("2. the die varies across souls", len({jl.deal(f"k{i}", []) for i in range(300)}) > 15)
    check("2. dealing never touches the global random stream", random.getstate() == st0)
    mean_hi = sum(jl.deal(f"m{i}", ["Paranoid", "Arrogant"]) for i in range(200)) / 200
    mean_lo = sum(jl.deal(f"m{i}", ["Trusting", "Content", "Humble"]) for i in range(200)) / 200
    check("2. the jealous temperaments sit well above the content ones", mean_hi - mean_lo > 40, f"{mean_hi} {mean_lo}")
    child = soul("kid", ["Content"], year=1066)
    check("2. a child is dealt lazily with its traits on first read (same front door)",
          jl.jealousy_of(conn, child) == jl.deal(child, ["Content"]))

    # ------------------------------------------------------------------ 3. band words
    ws = [jl.band_word(d) for d in (0, 19, 20, 39, 40, 59, 60, 79, 80, 100)]
    check("3. five band words on even 20-point bands",
          ws == ["easy-hearted", "easy-hearted", "steady", "steady", "watchful", "watchful", "possessive",
                 "possessive", "consumed", "consumed"], str(ws))
    check("3. never a number", all(not any(ch.isdigit() for ch in w) for w in ws))

    # ------------------------------------------------------------------ 4. scars
    plain, forg, venge, comp = soul("sp"), soul("sf", ["Forgiving"]), soul("sv", ["Vengeful"]), soul("sc", ["Forgiving", "Vengeful"])
    for c in (plain, forg, venge, comp):
        setj(c, 40)
    jl.scar(conn, plain, 10, "t")
    jl.scar(conn, forg, 10, "t")
    jl.scar(conn, venge, 10, "t")
    jl.scar(conn, comp, 10, "t")
    check("4. a known affair +10 plain; Forgiving halves; Vengeful x1.5; both x0.75",
          (raw(plain), raw(forg), raw(venge), raw(comp)) == (50, 45, 55, 48),
          str((raw(plain), raw(forg), raw(venge), raw(comp))))
    setj(forg, 40)
    jl.scar(conn, forg, 1, "t")
    check("4. a +1 scar on a Forgiving soul is never rounded to nothing", raw(forg) == 41, str(raw(forg)))
    setj(venge, 95)
    jl.scar(conn, venge, 10, "t")
    check("4. clamped at 100", raw(venge) == 100)
    setj(plain, 5)
    jl.scar(conn, plain, -10, "t")
    check("4. clamped at 0", raw(plain) == 0)
    setj(plain, 60)
    after = jl.scar(conn, plain, 2, "t")
    check("4. a positive scar never leaves the soul below where they were", after >= 60 and raw(plain) == after)
    undealt = soul("sd", ["Paranoid"])
    got = jl.scar(conn, undealt, 2, "t")
    check("4. scarring an undealt soul deals it first, then moves it", got == jl.deal(undealt, ["Paranoid"]) + 2 and raw(undealt) == got)

    # ------------------------------------------------------------------ 5. esteem complemented
    def envies(d, n_pairs=400):
        c = 0
        for i in range(n_pairs):
            _s, rp, _a, _o = generator.esteem_core(["Brave"], ["Craven"], 50, ["Brave"], pair_key=f"dial-{i}", jealousy=d)
            c += bool(rp)
        return c

    e5, e50, e95 = envies(5), envies(50), envies(95)
    check("5. esteem_core: envy fires more readily at a high disposition, less at a low one",
          e5 < e50 < e95, f"{e5} {e50} {e95}")
    base_old = [generator.esteem_core(["Brave"], ["Craven"], 50, ["Brave"], pair_key=f"dial-{i}") for i in range(200)]
    base_new = [generator.esteem_core(["Brave"], ["Craven"], 50, ["Brave"], pair_key=f"dial-{i}", jealousy=50) for i in range(200)]
    check("5. zero at 50: esteem_core with jealousy=50 is identical to the old call", base_old == base_new)
    check("5. virtues._lean: -(D-50)//3, zero at 50",
          V._lean(set(), 50) == V._lean(set(), 50, 50) == 0 and V._lean(set(), 50, 95) == -15
          and V._lean(set(), 50, 5) == 15, str((V._lean(set(), 50, 95), V._lean(set(), 50, 5))))
    check("5. the fixed envy numbers are unchanged", V.ENVY_ESTEEM == 15 and V.ENVY_OPINION == -20
          and V.ENVY_DEEPEN_OPINION == 4 and V.ENVY_DEEPEN_STRESS == 3)

    BITTER = ["Craven", "Arrogant", "Ambitious", "Vengeful", "Paranoid", "Wrathful", "Greedy"]

    def envious_knower(d):
        k = soul("env", BITTER, values=["Brave"], outlook=0)
        setj(k, d)
        return k

    for d in (5, 50, 95):
        k, a = envious_knower(d), soul("act")
        j(k, a, shows=("Brave",))
        row, op = esteem(k, a), opinion(k, a)
        check(f"5. D={d}: envy earned with the FIXED terms (+{V.ENVY_ESTEEM} esteem, {V.ENVY_OPINION} opinion)",
              row["reproach"] and row["score"] == V.ENVY_ESTEEM and op == V.ENVY_OPINION, f"{row} {op}")
        V.reset_tallies()
        j(k, a, betrays=("Brave",))
        row, op = esteem(k, a), opinion(k, a)
        check(f"5. D={d}: a broken flag gives back exactly what it gave (opinion 0, no reproach)",
              (not row["reproach"]) and op == 0, f"{row} {op}")

    bites = {}
    for d in (5, 50, 95):
        k, a = envious_knower(d), soul("act")
        j(k, a, shows=("Brave",))          # earn
        V.reset_tallies()
        before = opinion(k, a)
        j(k, a, shows=("Brave",))          # a later sight of it: deepen
        bites[d] = before - opinion(k, a)
    check("5. the lived deepen bites 2 ** ((D-50)/30): D50 = 4, D95 = 11, D5 = 1",
          bites == {5: 1, 50: 4, 95: 11}, str(bites))

    # ------------------------------------------------------------------ 6. the judge inputs
    check("6. DEED_VIRTUES['intimacy'] is untouched", V.DEED_VIRTUES["intimacy"] == ((), ("Chaste",)))
    check("6. deed_virtues_for: married_other betrays Chaste AND Loyal (intimacy and tenderness); else the table",
          V.deed_virtues_for("intimacy", ["married_other"]) == ((), ("Chaste", "Loyal"))
          and V.deed_virtues_for("tenderness", ["married_other", "unwed"]) == ((), ("Chaste", "Loyal"))
          and V.deed_virtues_for("intimacy", ["unwed"]) == V.DEED_VIRTUES["intimacy"]
          and V.deed_virtues_for("theft", ["married_other"]) == V.DEED_VIRTUES["theft"])

    V.reset_tallies()
    nov, a1 = soul("novalue"), soul("aff")
    r = j(nov, a1, (), ("Chaste", "Loyal"), 1.0, wronged=True)
    check("6. the wronged step lands with NO values held (-WRONGED_STEP)",
          esteem(nov, a1)["score"] == -V.WRONGED_STEP and "wronged" in (r.get("events") or []), f"{esteem(nov, a1)} {r}")
    check("6. ...and without wronged=True a no-values knower moves nothing", j(soul("nv2"), soul("aff2"), (), ("Chaste", "Loyal")) == {})

    lus, a2 = soul("lust", values=["Lustful"]), soul("aff")
    j(lus, a2, (), ("Chaste",), 1.0)
    plain_boost = esteem(lus, a2)["score"]
    lus2, a3 = soul("lust", values=["Lustful"]), soul("aff")
    j(lus2, a3, (), ("Chaste",), 1.0, wronged=True)
    check("6. a Lustful-valuing bystander is boosted by an adulterer (the mirror stays); the WRONGED lustful is not",
          plain_boost > 0 and esteem(lus2, a3)["score"] == -V.WRONGED_STEP, f"{plain_boost} {esteem(lus2, a3)['score']}")

    amb, a4 = soul("ambit", values=["Ambitious"]), soul("plot")
    j(amb, a4, ("Ambitious",), ("Honest", "Loyal"), 1.0)
    shown = esteem(amb, a4)["score"] + opinion(amb, a4)
    amb2, a5 = soul("ambit", values=["Ambitious"]), soul("plot")
    j(amb2, a5, ("Ambitious",), ("Honest", "Loyal"), 1.0, wronged=True)
    check("6. the wronged never take a betrayal deed's positive `shows` pole (plot_begun shows Ambitious)",
          shown != 0 and esteem(amb2, a5)["score"] == -V.WRONGED_STEP and esteem(amb2, a5)["admires"] is False
          and not esteem(amb2, a5)["reproach"], f"{shown} {esteem(amb2, a5)}")

    dev, a6 = soul("dev", hidden=["Deviant"]), soul("aff")
    out = j(dev, a6, (), ("Chaste", "Loyal"), 1.0, wronged=True, affair=True)
    check("6. a Deviant takes NO wronged step on a partner's affair", out == {} and not esteem(dev, a6)["exists"], str(out))
    dev2, a7 = soul("dev", values=["Chaste"], hidden=["Deviant"]), soul("aff")
    j(dev2, a7, (), ("Chaste", "Loyal"), 1.0, wronged=True, affair=True)
    check("6. ...but their own held values still judge (Chaste: -ESTEEM_STEP)",
          esteem(dev2, a7)["score"] == -V.ESTEEM_STEP, str(esteem(dev2, a7)))
    # decision 10: a Deviant wronged by an affair lets their OWN values judge unsuppressed - one who prizes
    # Lustful (the mirror of the betrayed Chaste) now takes the plain step UP; a non-Deviant wronged one still
    # takes no mirror boost.
    dev4, a9 = soul("dev", values=["Lustful"], hidden=["Deviant"]), soul("aff")
    j(dev4, a9, (), ("Chaste", "Loyal"), 1.0, wronged=True, affair=True)
    mir, a10 = soul("mir", values=["Lustful"]), soul("aff")
    j(mir, a10, (), ("Chaste", "Loyal"), 1.0, wronged=True, affair=True)
    check("6. a Deviant wronged by an affair is judged by their own values unsuppressed (mirror pole counts)",
          esteem(dev4, a9)["score"] != 0 or esteem(dev4, a9)["admires"] or esteem(dev4, a9)["reproach"],
          str(esteem(dev4, a9)))
    check("6. ...a non-Deviant wronged one takes no mirror boost (only the wronged step)",
          esteem(mir, a10)["score"] == -V.WRONGED_STEP, str(esteem(mir, a10)))
    dev3, a8 = soul("dev", hidden=["Deviant"]), soul("plot")
    j(dev3, a8, (), ("Honest", "Loyal"), 1.0, wronged=True)
    check("6. the exemption is for an affair only: a Deviant wronged by a plot still takes the step",
          esteem(dev3, a8)["score"] == -V.WRONGED_STEP, str(esteem(dev3, a8)))

    # end to end through deeds._esteem_judge / stake_of
    V.reset_tallies()
    husband, wife, lover = soul("hus", gender="Male"), soul("wife", gender="Female"), soul("lov", gender="Male")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO {wed: date('1060-01-01')}]->(b)", {"a": wife, "b": husband})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO {wed: date('1060-01-01')}]->(b)", {"a": husband, "b": wife})
    did = deeds.record(conn, "intimacy", wife, partner_ids=[lover], facts=["married_other"], text="probe affair")
    deed = deeds.get(conn, did) if did else None
    check("6. the affair deed was recorded with married_other", bool(deed) and "married_other" in (deed.get("facts") or []), str(deed))
    if deed:
        check("6. stake_of reads the husband as BETRAYED", deeds.stake_of(conn, husband, deed)[0] == "betrayed")
        deeds._esteem_judge(conn, husband, deed, "saw")
        check("6. deeds._esteem_judge: the husband (no values) thinks less of his wife and of her lover",
              esteem(husband, wife)["score"] <= -V.WRONGED_STEP and esteem(husband, lover)["score"] <= -V.WRONGED_STEP,
              f"{esteem(husband, wife)['score']} {esteem(husband, lover)['score']}")
        loyal = soul("loyal", values=["Loyal"])
        deeds._esteem_judge(conn, loyal, deed, "saw")
        check("6. a bystander who prizes Loyal thinks less of the WED adulterer (Loyal is betrayed by her)",
              esteem(loyal, wife)["score"] == -V.ESTEEM_STEP, f"{esteem(loyal, wife)['score']}")
        check("6. ...but NOT of her unwed partner (Loyal is betrayed only by one wed to a third soul)",
              not esteem(loyal, lover)["exists"] or esteem(loyal, lover)["score"] == 0,
              f"{esteem(loyal, lover)}")
        chaste = soul("chaste", values=["Chaste"])
        deeds._esteem_judge(conn, chaste, deed, "saw")
        check("6. ...while Chaste still judges the unwed partner (the plain breach of chastity)",
              esteem(chaste, lover)["score"] == -V.ESTEEM_STEP, f"{esteem(chaste, lover)}")
        # a co-doer never judges the bed they share (decision 3): the lover and the wife judge nothing of it
        deeds._esteem_judge(conn, lover, deed, "did")
        deeds._esteem_judge(conn, wife, deed, "did")
        check("6. a co-doer of the intimacy never judges it (lover / wife write no esteem of each other)",
              not esteem(lover, wife)["exists"] and not esteem(wife, lover)["exists"],
              f"{esteem(lover, wife)} {esteem(wife, lover)}")
        stranger = soul("str")
        deeds._esteem_judge(conn, stranger, deed, "saw")
        check("6. a stranger with no values moves nothing (the wronged step is the wronged's alone)",
              not esteem(stranger, wife)["exists"])


if __name__ == "__main__":
    sys.exit(main())
