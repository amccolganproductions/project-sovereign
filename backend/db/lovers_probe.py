"""lovers_probe — assertions for lovers and break-ups on db/lovers.py (2026-10-06).

Checks:
  1. on_intimacy makes an unbound adult pair lovers (IS_LOVER both ways) and
     deletes an IS_RIVAL between them both ways; a second call is a no-op returning False.
  2. on_intimacy refuses a pair where one is under 16.
  3. on_intimacy on a MARRIED pair makes them lovers only when bond_rules.npc_lover_pair_ok
     holds on their ATTRACTION_TO / OPINION_OF scores (set the edges: one case passing
     80/40, one failing) and sexuality is compatible.
  4. break_up needs an existing IS_LOVER (strangers: nothing changes, returns False).
  5. break_up of a pair with no lover bond leaves an existing rivalry exactly as it was.
  6. break_up never acts for a married pair.
  7. lovers married to OTHER people can still part: both lover edges gone, mutual rivalry.
  8. the lord's own break_up (player id as a) deletes both lover edges and leaves rivalry both ways.
"""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


try:
    _wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    if not _wd:
        _kd = os.path.join(os.path.dirname(__file__), "kuzu_data")
        if os.path.isdir(_kd):
            DB_PATH = _kd
        else:
            print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
                  "(the live world must never be opened by a probe).")
            sys.exit(2)
    else:
        DB_PATH = os.path.join(_wd, "world.kuzu")

    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)

    from db import schema  # noqa: E402
    from db import lovers  # noqa: E402
    from db import bond_rules  # noqa: E402
    from db import religion_mechanics as rm  # noqa: E402
    from db import placeholder_generator as pg  # noqa: E402

    schema.ensure_migrations(conn)
    rm.ensure_schema(conn)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    res = conn.execute("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if res.has_next():
        row = res.get_next()
        today = row[0]
        now_min = int(row[1] or 0)
    else:
        today = dt.date(1066, 1, 1)
        now_min = 720
    if isinstance(today, dt.datetime):
        today = today.date()

    def years_ago(y, days=0):
        return dt.date(today.year - y, today.month, min(today.day, 28)) \
            - dt.timedelta(days=days)

    def make_char(cid, name, age, gender="Male", sexuality="Heterosexual", roles=None):
        dob = years_ago(age)
        pg.insert_placeholder_char(
            conn, cid, name, dob, gender, is_noble=False,
            roles=roles or ["Resident"], sexuality=sexuality)
        return cid

    def has_edge(table, a, b):
        r = conn.execute(
            f"MATCH (p:Character {{id: $a}})-[r:{table}]->(q:Character {{id: $b}}) RETURN count(r)",
            {"a": a, "b": b})
        return r.has_next() and (r.get_next()[0] or 0) > 0

    # -----------------------------------------------------------------------
    # Check 1: on_intimacy makes an unbound adult pair lovers (IS_LOVER both
    # ways) and deletes an IS_RIVAL between them both ways; a second call is
    # a no-op returning False.
    # -----------------------------------------------------------------------
    c1 = make_char("ch_lp_1a", "Aethelgard", 24, gender="Male", sexuality="Heterosexual")
    c2 = make_char("ch_lp_1b", "Hextilda", 22, gender="Female", sexuality="Heterosexual")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_RIVAL]->(b), (b)-[:IS_RIVAL]->(a)",
                 {"a": c1, "b": c2})
    # ONE NIGHT (deed reactions P3, the user's design 2026-10-21 - this check
    # pinned the OLD rule): an unbound pair is NOT made lovers by the act; a
    # bed opens the one-night matter (db/contracts.py) and only both yes makes
    # them lovers - through lovers.bind, the one writer of the tie.
    r1 = lovers.on_intimacy(conn, c1, c2, now_min)
    r1_bed = lovers.on_intimacy(conn, c1, c2, now_min, bed=True)
    from db import contracts
    opened = any(sorted((n["a"], n["b"])) == sorted((c1, c2))
                 for n in contracts.nights(conn))
    check("1a. on_intimacy makes NO lover of an unbound adult pair; a bed opens the one-night matter",
          r1 is False and r1_bed is False and opened and
          not has_edge("IS_LOVER", c1, c2) and not has_edge("IS_LOVER", c2, c1))
    r1 = lovers.bind(conn, c1, c2)
    r1_repeat = lovers.on_intimacy(conn, c1, c2, now_min)
    check("1. bind makes the pair lovers both ways and deletes rivalry both ways (on_intimacy after is False)",
          r1 is True and
          has_edge("IS_LOVER", c1, c2) and has_edge("IS_LOVER", c2, c1) and
          not has_edge("IS_RIVAL", c1, c2) and not has_edge("IS_RIVAL", c2, c1) and
          r1_repeat is False)

    # -----------------------------------------------------------------------
    # Check 2: on_intimacy refuses a pair where one is under 16.
    # -----------------------------------------------------------------------
    c_ad = make_char("ch_lp_2a", "Godwine", 25, gender="Male", sexuality="Heterosexual")
    c_min = make_char("ch_lp_2b", "Mildred", 14, gender="Female", sexuality="Heterosexual")
    r2 = lovers.on_intimacy(conn, c_ad, c_min, now_min)
    check("2. on_intimacy refuses pair where one is under 16",
          r2 is False and
          not has_edge("IS_LOVER", c_ad, c_min) and
          not has_edge("IS_LOVER", c_min, c_ad))

    # -----------------------------------------------------------------------
    # Check 3: on_intimacy on a MARRIED pair makes them lovers only when
    # bond_rules.npc_lover_pair_ok holds on their ATTRACTION_TO / OPINION_OF
    # scores (set the edges: one case passing 80/40, one failing) and sexuality
    # is compatible.
    # -----------------------------------------------------------------------
    # 3a. Failing score case (30/30 attraction):
    m1 = make_char("ch_lp_3a", "Roger", 30, gender="Male", sexuality="Heterosexual")
    m2 = make_char("ch_lp_3b", "Cecilia", 28, gender="Female", sexuality="Heterosexual")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO]->(b), "
                 "(a)-[:ATTRACTION_TO {score: 30}]->(b), (b)-[:ATTRACTION_TO {score: 30}]->(a), "
                 "(a)-[:OPINION_OF {score: 10}]->(b), (b)-[:OPINION_OF {score: 10}]->(a)",
                 {"a": m1, "b": m2})
    r3_fail = lovers.on_intimacy(conn, m1, m2, now_min)

    # 3b. Passing score case (80/40 attraction, opinion 20/20):
    m3 = make_char("ch_lp_3c", "Baldwin", 32, gender="Male", sexuality="Heterosexual")
    m4 = make_char("ch_lp_3d", "Constance", 29, gender="Female", sexuality="Heterosexual")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO]->(b), "
                 "(a)-[:ATTRACTION_TO {score: 80}]->(b), (b)-[:ATTRACTION_TO {score: 40}]->(a), "
                 "(a)-[:OPINION_OF {score: 20}]->(b), (b)-[:OPINION_OF {score: 20}]->(a)",
                 {"a": m3, "b": m4})
    r3_pass = lovers.on_intimacy(conn, m3, m4, now_min)

    check("3. on_intimacy on married pair requires npc_lover_pair_ok (passing 80/40, failing 30/30) and compatible sexuality",
          r3_fail is False and not has_edge("IS_LOVER", m1, m2) and
          r3_pass is True and has_edge("IS_LOVER", m3, m4) and has_edge("IS_LOVER", m4, m3))

    # -----------------------------------------------------------------------
    # Check 4: break_up needs an existing IS_LOVER (strangers: nothing changes,
    # returns False).
    # -----------------------------------------------------------------------
    s1 = make_char("ch_lp_4a", "Gilbert", 26, gender="Male")
    s2 = make_char("ch_lp_4b", "Joan", 24, gender="Female")
    r4 = lovers.break_up(conn, s1, s2, now_min)
    check("4. break_up needs existing IS_LOVER (strangers: returns False, no changes)",
          r4 is False and not has_edge("IS_LOVER", s1, s2) and not has_edge("IS_RIVAL", s1, s2))

    # -----------------------------------------------------------------------
    # Check 5: break_up of a pair with no lover bond leaves an existing
    # rivalry exactly as it was.
    # -----------------------------------------------------------------------
    rv1 = make_char("ch_lp_5a", "Sven", 28, gender="Male")
    rv2 = make_char("ch_lp_5b", "Astrid", 27, gender="Female")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_RIVAL]->(b)",
                 {"a": rv1, "b": rv2})
    r5 = lovers.break_up(conn, rv1, rv2, now_min)
    check("5. break_up of pair with no lover bond leaves existing rivalry unchanged",
          r5 is False and has_edge("IS_RIVAL", rv1, rv2) and not has_edge("IS_RIVAL", rv2, rv1))

    # -----------------------------------------------------------------------
    # Check 6: break_up never acts for a married pair.
    # -----------------------------------------------------------------------
    mp1 = make_char("ch_lp_6a", "Knut", 35, gender="Male")
    mp2 = make_char("ch_lp_6b", "Freya", 33, gender="Female")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO]->(b), "
                 "(a)-[:IS_LOVER]->(b), (b)-[:IS_LOVER]->(a)",
                 {"a": mp1, "b": mp2})
    r6 = lovers.break_up(conn, mp1, mp2, now_min)
    check("6. break_up never acts for married pair",
          r6 is False and has_edge("IS_LOVER", mp1, mp2) and has_edge("IS_LOVER", mp2, mp1))

    # -----------------------------------------------------------------------
    # Check 7: lovers married to OTHER people can still part: both lover
    # edges gone, mutual rivalry.
    # -----------------------------------------------------------------------
    la = make_char("ch_lp_7a", "Harald", 30, gender="Male")
    wa = make_char("ch_lp_7wa", "Ingrid", 28, gender="Female")
    lb = make_char("ch_lp_7b", "Sigrid", 29, gender="Female")
    hb = make_char("ch_lp_7hb", "Olaf", 31, gender="Male")
    conn.execute("MATCH (a:Character {id: $a}), (wa:Character {id: $wa}), "
                 "(b:Character {id: $b}), (hb:Character {id: $hb}) "
                 "CREATE (a)-[:MARRIED_TO]->(wa), (hb)-[:MARRIED_TO]->(b), "
                 "(a)-[:IS_LOVER]->(b), (b)-[:IS_LOVER]->(a)",
                 {"a": la, "wa": wa, "b": lb, "hb": hb})
    r7 = lovers.break_up(conn, la, lb, now_min)
    check("7. lovers married to other people can still part (both lover edges gone, mutual rivalry)",
          r7 is True and
          not has_edge("IS_LOVER", la, lb) and not has_edge("IS_LOVER", lb, la) and
          has_edge("IS_RIVAL", la, lb) and has_edge("IS_RIVAL", lb, la))

    # -----------------------------------------------------------------------
    # Check 8: the lord's own break_up (player id as a) deletes both lover
    # edges and leaves rivalry both ways.
    # -----------------------------------------------------------------------
    p_rows = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
    player_id = p_rows[0][0] if p_rows else None
    check("8a. player character exists in world", bool(player_id))
    lp_npc = make_char("ch_lp_8b", "Yvaine", 23, gender="Female")
    conn.execute("MATCH (p:Character {id: $p}), (n:Character {id: $n}) "
                 "CREATE (p)-[:IS_LOVER]->(n), (n)-[:IS_LOVER]->(p)",
                 {"p": player_id, "n": lp_npc})
    r8 = lovers.break_up(conn, player_id, lp_npc, now_min)
    check("8. lord's own break_up (player id as a) deletes both lover edges and leaves rivalry both ways",
          r8 is True and
          not has_edge("IS_LOVER", player_id, lp_npc) and not has_edge("IS_LOVER", lp_npc, player_id) and
          has_edge("IS_RIVAL", player_id, lp_npc) and has_edge("IS_RIVAL", lp_npc, player_id))

    conn.close()
    db.close()
except SystemExit as exc:
    print(f"stopped: {exc}")
    FAILED.append("stopped early")
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("lovers_probe ran to the end", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
