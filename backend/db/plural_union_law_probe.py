"""
plural_union_law_probe.py - MARRIAGE UNDER STRAIN, P0 (the three plural-union bugs).

  A. A LAWFUL BED IS NOT ADULTERY. A man with two wives lying with one of them,
     or with his own concubine, gets no Adulterer trait (deeds.intimacy_traits ->
     _adultery_law) and no married_other fact (deeds.intimacy_facts), so no
     church adultery crime. A woman who is neither wife nor concubine to him is
     still adultery for the married man; a wife lying with a stranger is still
     adultery for her.
  B. A CHILD'S STATUS FOLLOWS THE BOND AT CONCEPTION (lifecycle_engine._give_birth):
     married at the birth -> legitimate; divorced after conception -> still
     legitimate; widowed after conception (posthumous) -> legitimate; divorced
     BEFORE conception, or never bound -> bastard; concubine -> concubine_born;
     an old world with no pregnant_since keeps today's reading (live bond only).
  C. THE DUNGEON'S CONCUBINE FATE refuses one's own wife, concubine or former
     wife, and still skips can_marry for a captive married to SOMEONE ELSE.

The cast is minted on the world copy. Run through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe plural_union_law_probe
"""
import datetime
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

from db import world_paths  # noqa: E402
from db import deeds  # noqa: E402
from db import death_engine as dth  # noqa: E402
from db import dungeon as dg  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402
from db import religion_mechanics as rm  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


_N = [0]


def mint(conn, gender, tag):
    """A fresh adult soul (never depends on the world having one)."""
    _N[0] += 1
    cid = f"ch_plu{_N[0]:05x}"
    insert_placeholder_char(conn, cid, f"{tag} {_N[0]}",
                            datetime.date(1030, 3, 1), gender,
                            is_noble=False, roles=["Resident"])
    return cid


def marry(conn, a, b):
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                     "CREATE (p)-[:MARRIED_TO {matrilineal: false}]->(q)",
                     {"x": x, "y": y})


def unmarry(conn, a, b):
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (p:Character {id: $x})-[r:MARRIED_TO]->"
                     "(q:Character {id: $y}) DELETE r", {"x": x, "y": y})


def divorce(conn, a, b, since):
    unmarry(conn, a, b)
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                     "CREATE (p)-[:FORMER_SPOUSE_OF {since: $d, reason: 'test'}]->(q)",
                     {"x": x, "y": y, "d": since})


def concubine(conn, woman, patron):
    conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                 "CREATE (p)-[:CONCUBINE_OF {since: date('1066-01-01')}]->(q)",
                 {"x": woman, "y": patron})


def hidden(conn, cid):
    r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.hidden_traits", {"c": cid})
    return list(r[0] or []) if r else []


def mother_row(conn, cid, due, by):
    r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.dob, c.gender, "
                  "coalesce(c.is_noble, false), coalesce(c.is_placeholder, false), "
                  "c.roles", {"c": cid})
    return {"cid": cid, "name": r[0], "dob": r[1], "gender": r[2],
            "noble": bool(r[3]), "placeholder": bool(r[4]),
            "roles": list(r[5] or []), "due": due, "by": by}


def section_adultery(conn):
    print("\nA. a lawful plural union is not adultery")
    husband = mint(conn, "Male", "Husband")
    wife1 = mint(conn, "Female", "WifeOne")
    wife2 = mint(conn, "Female", "WifeTwo")
    conc = mint(conn, "Female", "Concubine")
    stranger = mint(conn, "Female", "Stranger")
    marry(conn, husband, wife1)
    marry(conn, husband, wife2)
    concubine(conn, conc, husband)
    now = int(de.now_abs(conn))

    # a. his own wife (he has another): nothing for either of them
    deeds.intimacy_traits(conn, husband, wife1)
    check("a man with two wives lying with one wife: no Adulterer (him)",
          "Adulterer" not in hidden(conn, husband), str(hidden(conn, husband)))
    check("  nor her", "Adulterer" not in hidden(conn, wife1))
    f = deeds.intimacy_facts(conn, husband, wife1, now)
    check("  and no married_other fact", "married_other" not in f, str(f))
    check("  (they are bound, so not 'unwed' either)", "unwed" not in f, str(f))
    # the other order of actors
    f = deeds.intimacy_facts(conn, wife2, husband, now)
    check("  the other wife, the other way round: no married_other",
          "married_other" not in f, str(f))
    deeds.intimacy_traits(conn, wife2, husband)
    check("  and still no Adulterer", "Adulterer" not in hidden(conn, husband)
          and "Adulterer" not in hidden(conn, wife2))
    # a second time: nothing accrues
    deeds.intimacy_traits(conn, husband, wife1)
    check("  doing it twice changes nothing",
          "Adulterer" not in hidden(conn, husband))

    # b. his own concubine
    deeds.intimacy_traits(conn, husband, conc)
    check("a married man lying with his own concubine: no Adulterer",
          "Adulterer" not in hidden(conn, husband)
          and "Adulterer" not in hidden(conn, conc))
    f = deeds.intimacy_facts(conn, husband, conc, now)
    check("  no married_other, and not unwed", "married_other" not in f
          and "unwed" not in f, str(f))
    f = deeds.intimacy_facts(conn, conc, husband, now)
    check("  the concubine's side of the same act: no married_other",
          "married_other" not in f, str(f))

    # c. neither wife nor concubine: still adultery for him
    f = deeds.intimacy_facts(conn, husband, stranger, now)
    check("a married man with a woman who is neither: married_other + unwed",
          "married_other" in f and "unwed" in f, str(f))
    deeds.intimacy_traits(conn, husband, stranger)
    check("  he is an Adulterer", "Adulterer" in hidden(conn, husband),
          str(hidden(conn, husband)))
    check("  she (unmarried) is not", "Adulterer" not in hidden(conn, stranger))

    # d. a wife of his who lies with another man: adultery for HER
    other = mint(conn, "Male", "Other")
    f = deeds.intimacy_facts(conn, wife2, other, now)
    check("a wife lying with a man not her husband: still married_other",
          "married_other" in f, str(f))
    deeds.intimacy_traits(conn, wife2, other)
    check("  she is an Adulterer", "Adulterer" in hidden(conn, wife2))

    # e. a woman who is one man's concubine and ANOTHER man's lover
    conc2 = mint(conn, "Female", "ConcubineElsewhere")
    concubine(conn, conc2, husband)
    f = deeds.intimacy_facts(conn, other, conc2, now)
    check("a concubine lying with a man who is not her patron: not 'bound' "
          "(unwed), the single man is no adulterer",
          "unwed" in f and "married_other" not in f, str(f))

    # f. the forge's past deeds (spans): married_other survives, and a bound
    #    pair is still not adultery
    spans = {}
    try:
        f = deeds.intimacy_facts(conn, husband, wife1, now, spans=spans)
        check("the forge path (empty spans) does not raise", isinstance(f, list))
    except Exception as exc:
        check("the forge path (empty spans) does not raise", False, repr(exc))


def section_births(conn, d0):
    print("\nB. a child's status follows the bond at conception")
    saved = (lc.STILLBIRTH_P, lc.TWINS_P, lc.MATERNAL_DEATH_P)
    lc.STILLBIRTH_P = 0.0
    lc.TWINS_P = 0.0
    lc.MATERNAL_DEATH_P = 0.0
    try:
        rm.ensure_schema(conn)
    except Exception as exc:
        print(f"ensure_schema: {exc}")
    day = d0.toordinal()
    conceived = d0 - datetime.timedelta(days=280)

    def deliver(mother, father, since):
        conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_due = $d, "
                     "c.pregnant_by = $b, c.pregnant_since = $s",
                     {"c": mother, "d": d0, "b": father, "s": since})
        before = {r[0] for r in rows(conn, "MATCH (c:Character) RETURN c.id")}
        lc._give_birth(conn, mother_row(conn, mother, d0, father), day, [], {})
        new = sorted({r[0] for r in rows(conn, "MATCH (c:Character) RETURN c.id")}
                     - before)
        if not new:
            return None
        r = one(conn, "MATCH (k:Character {id: $k}) "
                      "RETURN coalesce(k.birth_status, 'legitimate')", {"k": new[0]})
        return r[0] if r else None

    def pair():
        return mint(conn, "Male", "Father"), mint(conn, "Female", "Mother")

    # married throughout
    f, m = pair()
    marry(conn, f, m)
    check("married at the birth: legitimate", deliver(m, f, conceived) == "legitimate")

    # divorced AFTER conception, before birth
    f, m = pair()
    divorce(conn, f, m, conceived + datetime.timedelta(days=100))
    check("divorced after conception, before the birth: legitimate",
          deliver(m, f, conceived) == "legitimate")

    # divorced on the very day of conception (on/after counts)
    f, m = pair()
    divorce(conn, f, m, conceived)
    check("divorced on the day of conception: legitimate",
          deliver(m, f, conceived) == "legitimate")

    # divorced BEFORE conception: a lover's child
    f, m = pair()
    divorce(conn, f, m, conceived - datetime.timedelta(days=60))
    check("divorced before conception: bastard",
          deliver(m, f, conceived) == "bastard")

    # widowed after conception: a posthumous child
    f, m = pair()
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:WIDOW_OF]->(b)", {"a": m, "b": f})
    check("the father died after conception (mother WIDOW_OF): legitimate",
          deliver(m, f, conceived) == "legitimate")

    # no bond at all
    f, m = pair()
    check("never bound: bastard", deliver(m, f, conceived) == "bastard")

    # a widow whose pregnancy has no conception date: today's behaviour
    f, m = pair()
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:WIDOW_OF]->(b)", {"a": m, "b": f})
    check("old world (pregnant_since NULL), widowed: today's reading - bastard",
          deliver(m, f, None) == "bastard")
    f, m = pair()
    divorce(conn, f, m, conceived + datetime.timedelta(days=100))
    check("old world (pregnant_since NULL), divorced: today's reading - bastard",
          deliver(m, f, None) == "bastard")
    f, m = pair()
    marry(conn, f, m)
    check("old world (pregnant_since NULL), still married: legitimate",
          deliver(m, f, None) == "legitimate")

    # concubine
    f, m = pair()
    concubine(conn, m, f)
    check("his concubine: concubine_born", deliver(m, f, conceived) == "concubine_born")

    # a wife of a polygamous man bears his child
    f, m = pair()
    m2 = mint(conn, "Female", "Mother")
    marry(conn, f, m)
    marry(conn, f, m2)
    check("one of two wives: legitimate", deliver(m2, f, conceived) == "legitimate")

    # a divorced pair that has since remarried elsewhere: she bears the first
    # husband's child (conceived in the marriage) - still his trueborn child
    f, m = pair()
    h2 = mint(conn, "Male", "SecondHusband")
    divorce(conn, f, m, conceived + datetime.timedelta(days=30))
    marry(conn, h2, m)
    check("divorced after conception then remarried to another: the first "
          "husband's child is legitimate", deliver(m, f, conceived) == "legitimate")

    lc.STILLBIRTH_P, lc.TWINS_P, lc.MATERNAL_DEATH_P = saved


def section_dungeon(conn):
    print("\nC. the dungeon's concubine fate")
    captor = mint(conn, "Male", "Captor")
    saved = rm.marriage_capacity
    rm.marriage_capacity = lambda c, cid: {"concubines_max": 4, "concubines": 0}
    try:
        stranger = mint(conn, "Female", "Captive")
        check("a stranger captive: the fate is open",
              dg._concubine_why_not(conn, captor, stranger) == "",
              dg._concubine_why_not(conn, captor, stranger))

        wife = mint(conn, "Female", "OwnWife")
        marry(conn, captor, wife)
        w = dg._concubine_why_not(conn, captor, wife)
        check("his own wife: refused", bool(w), w)

        conc = mint(conn, "Female", "OwnConcubine")
        concubine(conn, conc, captor)
        w = dg._concubine_why_not(conn, captor, conc)
        check("his own concubine: refused", bool(w), w)

        ex = mint(conn, "Female", "ExWife")
        divorce(conn, captor, ex, datetime.date(1060, 1, 1))
        w = dg._concubine_why_not(conn, captor, ex)
        check("his former wife: refused", bool(w), w)

        # someone else's wife: the fate severs it, and still may (can_marry skipped)
        lord2 = mint(conn, "Male", "OtherHusband")
        theirs = mint(conn, "Female", "OthersWife")
        marry(conn, lord2, theirs)
        w = dg._concubine_why_not(conn, captor, theirs)
        check("a captive married to SOMEONE ELSE: still open (the fate severs it)",
              w == "", w)
        # someone else's ex / concubine is not mine
        ex2 = mint(conn, "Female", "OthersEx")
        divorce(conn, lord2, ex2, datetime.date(1060, 1, 1))
        check("a captive who was SOMEONE ELSE's wife: open",
              dg._concubine_why_not(conn, captor, ex2) == "")
    finally:
        rm.marriage_capacity = saved


def main():
    print("=== plural union law probe (marriage under strain P0) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        de.ensure_schema(conn)
        deeds.configure(conn)
        lc.configure(conn)
        try:
            dg.ensure_schema(conn)
        except Exception as exc:
            print(f"dungeon schema: {exc}")
        d0, _m0 = de.game_clock(conn)
        check("the world has a clock", d0 is not None)
        section_adultery(conn)
        section_births(conn, d0)
        section_dungeon(conn)
    finally:
        del conn
        db.close()
    finish()


if __name__ == "__main__":
    main()
