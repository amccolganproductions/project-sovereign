"""
deed_time_probe.py — Past as Deeds D1-deeds: the time of a deed.

Pins:
  A. COLUMNS   — Deed.end_minute / part_of exist, default 0 / '' on a deed
                 made through deeds.record; part_of is '' not NULL.
  B. WORDS     — deeds._ago: yesterday, 10 days, 8 months, 1061;
                 justice_api._date_label carries the year when not this year;
                 drama_engine.date_of_abs(0) no longer raises.
  C. GEN MINUTE— a world-gen secret since "1061" has a minute in 1061 and its
                 knowers' KNOWS_DEED.minute equals it (never 0); with no year
                 it is before the world's start.
  D. AS OF     — intimacy_facts(minute=) before the wed year has no
                 married_other; at/after it has; minute None = today.
  E. FULL SET  — known_lines for a knower with 70 known deeds still hands the
                 oldest to the scorer (known_by(limit=None)).

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe deed_time_probe
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import world_paths  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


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


def abs_of_date(y, m, d, minute=0):
    return datetime.date(y, m, d).toordinal() * 1440 + minute


def pick_souls(conn, n):
    return [r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
              "AND NOT 'Player' IN c.roles AND "
              "coalesce(c.is_placeholder, false) = false "
              "RETURN c.id ORDER BY c.id LIMIT " + str(int(n)))]


def section_columns(conn, souls):
    print("\nA. columns")
    a, b = souls[0], souls[1]
    now = de.now_abs(conn)
    did = deeds.record(conn, "theft", a, victim_id=b, minute=now - 5,
                       deed_id="deed_time_probe_col")
    check("a deed was recorded", bool(did))
    r = one(conn, "MATCH (d:Deed {id: $d}) RETURN d.end_minute, d.part_of, "
                  "d.ongoing", {"d": did})
    check("end_minute defaults 0", r is not None and r[0] == 0, str(r))
    check("part_of is '' not NULL", r is not None and r[1] == "", str(r))
    check("ongoing is still false for an instant deed",
          r is not None and not r[2], str(r))
    n = one(conn, "MATCH (d:Deed) WHERE d.part_of IS NULL RETURN count(d)")
    check("no Deed has a NULL part_of", n and n[0] == 0, str(n))


def section_words(conn):
    print("\nB. time words")
    now = abs_of_date(1066, 3, 20, 600)
    check("_ago yesterday",
          deeds._ago(now - 1440, now) == "yesterday",
          deeds._ago(now - 1440, now))
    check("_ago today", deeds._ago(now - 30, now) == "today")
    check("_ago 10 days", deeds._ago(now - 10 * 1440, now) == "10 days ago",
          deeds._ago(now - 10 * 1440, now))
    w = deeds._ago(abs_of_date(1065, 7, 1), now)
    check("_ago last year names the month", w == "in July last year", w)
    w = deeds._ago(abs_of_date(1065, 11, 1), now)
    check("_ago 4 months back (last year)", "November" in w, w)
    now2 = abs_of_date(1066, 11, 20)
    w = deeds._ago(abs_of_date(1066, 3, 5), now2)
    check("_ago 8 months", w == "8 months ago", w)
    w = deeds._ago(abs_of_date(1061, 5, 5), now)
    check("_ago 1061", w == "in 1061", w)
    check("_ago no minute is ''", deeds._ago(0, now) == "")
    from justice_api import _date_label
    today = datetime.date(1066, 3, 20).toordinal()
    lab = _date_label(abs_of_date(1066, 3, 12), 0, today)
    check("_date_label this year has no year", lab == "12 March", lab)
    lab = _date_label(abs_of_date(1064, 3, 12), 0, today)
    check("_date_label other year has the year", lab == "12 March 1064", lab)
    check("_date_label since_year", _date_label(0, 1180) == "since 1180")
    try:
        d = de.date_of_abs(0)
        ok = isinstance(d, datetime.date)
    except Exception as exc:
        ok = False
        print(f"  date_of_abs(0) raised {exc}")
    check("date_of_abs(0) does not raise", ok)


def section_gen(conn, souls):
    print("\nC. world-gen minutes")
    holder, k1, k2 = souls[2], souls[3], souls[4]
    n = deeds.write_entries(conn, holder, [
        {"text": "I keep a hidden shame.", "kind": "", "since": "1061",
         "known_to": [k1, k2]},
        {"text": "I keep another, undated.", "kind": "", "known_to": [k1]},
    ])
    check("two entries written", n == 2, str(n))
    secrets = rows(conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->"
                         "(d:Deed) WHERE r.text <> '' "
                         "RETURN d.id, d.minute, d.since_year ORDER BY r.seq",
                   {"c": holder})
    check("both deeds exist", len(secrets) == 2, str(secrets))
    if len(secrets) != 2:
        return
    did, minute, since = secrets[0]
    y = de.date_of_abs(minute).year if minute >= 1440 else 0
    check("the 1061 secret has a minute in 1061", y == 1061, str(minute))
    ks = rows(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                    "RETURN c.id, r.via, r.minute", {"d": did})
    told = [k for k in ks if k[1] == "told"]
    check("its knowers' KNOWS_DEED.minute equals the deed's, never 0",
          len(told) == 2 and all(k[2] == minute and k[2] != 0 for k in told),
          str(ks))
    own = [k for k in ks if k[1] == "did"]
    check("the holder's own 'did' edge carries the deed's minute",
          len(own) == 1 and own[0][2] == minute, str(own))
    again = deeds.gen_deed_minute(did, 1061)
    check("the minute is deterministic", again == minute, f"{again} {minute}")
    did2, minute2, _ = secrets[1]
    start = datetime.date(1066, 1, 1).toordinal() * 1440
    check("an undated secret is a real minute before the world's start",
          1440 <= minute2 < start, str(minute2))
    check("a year after the start is clamped before it",
          deeds.gen_deed_minute("x", 1200) < start)


def section_asof(conn, souls):
    print("\nD. facts as of the deed")
    spouses_of = {}
    for x, y in rows(conn, "MATCH (x:Character)-[:MARRIED_TO]-(y:Character) "
                           "RETURN x.id, y.id"):
        spouses_of.setdefault(x, set()).add(y)
    couples = rows(
        conn,
        "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) "
        "WHERE coalesce(a.is_dead, false) = false "
        "AND coalesce(b.is_dead, false) = false "
        "RETURN a.id, b.id ORDER BY a.id, b.id",
    )
    couple = next(
        ((ca, cb) for ca, cb in couples
         if spouses_of.get(ca) == {cb} and spouses_of.get(cb) == {ca}),
        couples[0] if couples else None,
    )
    check("a married couple to test with", bool(couple))
    if not couple:
        return
    a, b = couple
    if spouses_of.get(a) != {b}:
        conn.execute(
            "MATCH (p:Character {id: $a})-[m:MARRIED_TO]-(q:Character) "
            "WHERE q.id <> $b DELETE m",
            {"a": a, "b": b},
        )
    # intimacy_facts checks MARRIED_TO for BOTH partners; pick an unwed third
    # soul (or mint one on the copy) so an existing marriage on `third` does
    # not report married_other before `a`'s wedding year.
    third = next(
        (s for s in souls if s not in (a, b) and not spouses_of.get(s)),
        None,
    )
    if not third:
        all_living = [
            r[0] for r in rows(
                conn,
                "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                "AND NOT 'Player' IN c.roles "
                "RETURN c.id ORDER BY c.id",
            )
        ]
        third = next(
            (s for s in all_living
             if s not in (a, b) and not spouses_of.get(s)),
            None,
        )
    if not third:
        from db.placeholder_generator import insert_placeholder_char
        third = "ch_deed_time_unwed"
        insert_placeholder_char(
            conn, third, "Wat the Unwed", datetime.date(1035, 1, 1), "Male",
        )
    wed = datetime.date(1060, 6, 1)
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (p:Character {id: $x})-[m:MARRIED_TO]->"
                     "(q:Character {id: $y}) SET m.wed = $w",
                     {"x": x, "y": y, "w": wed})
    before = abs_of_date(1050, 1, 1)
    after = abs_of_date(1062, 1, 1)
    f0 = deeds.intimacy_facts(conn, a, third, minute=before)
    f1 = deeds.intimacy_facts(conn, a, third, minute=after)
    fn = deeds.intimacy_facts(conn, a, third)
    check("before the wed year: no married_other", "married_other" not in f0,
          str(f0))
    check("after the wed year: married_other", "married_other" in f1, str(f1))
    check("minute None = today = married_other", "married_other" in fn,
          str(fn))
    # no wed stamp counts
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (p:Character {id: $x})-[m:MARRIED_TO]->"
                     "(q:Character {id: $y}) SET m.wed = NULL",
                     {"x": x, "y": y})
    f2 = deeds.intimacy_facts(conn, a, third, minute=before)
    check("a marriage with no wed stamp counts", "married_other" in f2,
          str(f2))
    dob = one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob", {"c": a})
    if dob and dob[0]:
        at = datetime.date(dob[0].year + 5, 6, 1)
        check("age_now at a date",
              deeds.age_now(conn, a, at) in (4, 5),
              str(deeds.age_now(conn, a, at)))


def section_full(conn, souls):
    print("\nE. the full known set")
    knower, doer, victim = souls[5], souls[6], souls[7]
    now = de.now_abs(conn)
    ids = []
    for i in range(70):
        m = now - (70 - i) * 1440 * 3         # i = 0 is the oldest
        did = deeds.record(conn, "theft", doer, victim_id=victim, minute=m,
                           deed_id=f"deed_time_probe_k{i:02d}")
        deeds.learn(conn, knower, did, "told", m, feel=False, queue=False)
        ids.append(did)
    got = deeds.known_by(conn, knower, limit=None)
    have = {d["id"] for d in got}
    check("known_by(limit=None) returns all 70 (and any the soul had)",
          set(ids) <= have, f"{len(got)} rows, {len(set(ids) & have)} of 70")
    check("known_by(limit=60) is still the cut one",
          len(deeds.known_by(conn, knower, limit=60)) == 60)
    seen = {}
    real = deeds.warm_stake_memo

    def spy(c, k, pairs):
        seen["ids"] = [d["id"] for d, _inv in pairs]
        return real(c, k, pairs)
    deeds.warm_stake_memo = spy
    try:
        lines = deeds.known_lines(conn, knower)
    finally:
        deeds.warm_stake_memo = real
    check("the scorer saw the oldest of the 70", ids[0] in seen.get("ids", []),
          str(len(seen.get("ids", []))))
    check("known_lines still answers", isinstance(lines, list))


def section_null(conn):
    print("\nF. no NULL strings")
    for col in ("kind", "part_of", "place_id", "text", "since_text"):
        n = one(conn, f"MATCH (d:Deed) WHERE d.{col} IS NULL RETURN count(d)")
        check(f"no Deed.{col} is NULL", n and n[0] == 0, str(n))


def main():
    print("=== deed time probe (Past as Deeds D1) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        de.ensure_schema(conn)
        deeds.configure(conn)
        souls = pick_souls(conn, 12)
        check("souls to stage with", len(souls) >= 10, str(len(souls)))
        if len(souls) < 10:
            finish()
        section_columns(conn, souls)
        section_words(conn)
        section_gen(conn, souls)
        section_asof(conn, souls)
        section_full(conn, souls)
        section_null(conn)
    finally:
        del conn
        db.close()
    finish()


if __name__ == "__main__":
    main()
