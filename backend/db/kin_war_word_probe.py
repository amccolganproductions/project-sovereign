"""
kin_war_word_probe.py - kin abroad write home of a war that touches their realm.

  A. a kinsman of the lord living outside his seat, under a belligerent realm, has far word
     queued from him to the lord carrying the war's facts, when the declaration is delivered.
  B. once only: a replay of the same declaration queues nothing more.
  C. none for a dead kinsman, one at the lord's own seat, or one under neither realm.

Run: backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe kin_war_word_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""),
          flush=True)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _words(conn):
    """{ev_id: word-record} of every kin_war word."""
    out = {}
    for ev_id, det in _rows(conn, "MATCH (e:EventNode) WHERE e.template_key = 'word_kin_war' "
                                  "RETURN e.id, e.detail"):
        d = json.loads(det or "{}")
        if isinstance(d.get("word"), dict):
            out[ev_id] = d["word"]
    return out


def _link(conn, a, b, table):
    conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                 f"CREATE (a)-[:{table}]->(b)", {"a": a, "b": b})


def main_():
    import main as m
    conn = m.conn
    from db import lieges, post_engine, word
    from db import war_engine as we
    pid = word._player(conn)
    seat = word.seat_of(conn, pid)
    lord_realm = we._realm_top_of_soul(conn, pid)
    check("0. substrate: a lord with a seat and a realm", bool(pid and seat and lord_realm))
    if not (pid and seat and lord_realm):
        return
    from db import dungeon
    d0 = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0].toordinal()
    now_min = (d0 - 1) * 1440 + 600
    existing_kin = set(word._kin(conn, pid, betrothed=False))
    existing_kin_realms = set()
    for k in existing_kin:
        if not word._can_write(conn, k, pid, now_min) or dungeon.edge_of(conn, k):
            continue
        r = _rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_placeholder, false)", {"id": k})
        if not r or r[0][0]:
            continue
        kh = post_engine.place_of_char(conn, k)
        kt = we._realm_top_of_soul(conn, k)
        if kh and kt and kh != seat:
            existing_kin_realms.add(kt)

    by_realm = {}

    def _add_candidates(q, need_new_realms=False):
        for (cid,) in _rows(conn, q, {"p": pid}):
            if cid in existing_kin or not word._can_write(conn, cid, pid, now_min) or dungeon.edge_of(conn, cid):
                continue
            home = post_engine.place_of_char(conn, cid)
            top = we._realm_top_of_soul(conn, cid)
            if not (home and top and home != seat and lieges.realm_top_title(conn, top) == top):
                continue
            if need_new_realms and top in by_realm:
                continue
            by_realm.setdefault(top, []).append(cid)
            if need_new_realms and len(by_realm) >= 4:
                break

    _add_candidates(
        "MATCH (c:Character) WHERE c.id <> $p AND NOT coalesce(c.is_dead, false) "
        "AND NOT coalesce(c.is_placeholder, false) RETURN c.id ORDER BY c.id"
    )
    if len([r for r in by_realm if r not in existing_kin_realms]) < 2 or len(by_realm) < 3:
        # Genesis (f77d4398) leaves foreign realms' rulers as placeholders until met;
        # stage adult title-holders from missing realms and mark the chosen fixture souls written.
        _add_candidates(
            "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id <> $p "
            "AND NOT coalesce(c.is_dead, false) RETURN DISTINCT c.id ORDER BY c.id",
            need_new_realms=True,
        )
    realms = sorted(by_realm, key=lambda r: (r in existing_kin_realms, r))
    check("0b. souls abroad under at least two realms", len(realms) >= 2, str(realms[:3]))
    if len(realms) < 2:
        return
    ra, rb = realms[0], realms[1]
    kin1, kin2 = by_realm[ra][0], by_realm[rb][0]
    third = next((t for t in realms if t not in (ra, rb)), None)
    stranger = by_realm[third][0] if third else None
    for k in (kin1, kin2, stranger):
        if k:
            conn.execute("MATCH (c:Character {id: $a}) SET c.is_placeholder = false", {"a": k})
            conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(:Character) DELETE r", {"a": k})
            conn.execute("MATCH (:Character)-[r:MARRIED_TO]->(a:Character {id: $a}) DELETE r", {"a": k})
    _link(conn, pid, kin1, "MARRIED_TO")
    _link(conn, kin2, pid, "IS_PARENT_OF")
    if stranger:
        _link(conn, stranger, pid, "IS_PARENT_OF")

    def declare(wid, day, atk="Probe Atk"):
        det = {"atk_name": atk, "def_name": "Probe Def", "cb_name": "a probe grievance",
               "goal_name": "the border"}
        conn.execute(
            "CREATE (w:WarNode {id: $id, cb: 'cb_probe', attacker_title: $a, defender_title: $b, "
            "goal_title: $b, claimant_cid: '', started_day: $d, ended_day: 0, status: 'herald', "
            "outcome: '', score: 0, tier: 'B', holy: false, detail: $det, private: false})",
            {"id": wid, "a": ra, "b": rb, "d": day, "det": json.dumps(det)})
        w = next(x for x in we.active_wars(conn) if x["id"] == wid)
        we._instrument_effect(conn, w, "declaration", day, [])
        return w

    w1 = declare("w_kin_probe", d0 - 1)
    ws = _words(conn)
    senders = sorted(r.get("sender") for r in ws.values())
    check("A. both kin abroad queue far word, from themselves", senders == sorted([kin1, kin2]),
          str(senders))
    check("A2. every word is FAR, pending, carries the war's facts and the realm line",
          bool(ws) and all(r["scope"] == "far" and r["state"] == "pending"
                           and any("Probe Atk" in f for f in r["facts"])
                           and any("realm the writer lives in" in f for f in r["facts"])
                           for r in ws.values()), str(list(ws.values())[:1]))
    check("A3. no word from the kinsman under neither realm, no canned body",
          (stranger is None or stranger not in senders)
          and all(not r.get("body") for r in ws.values()))
    n0 = len(ws)
    # B: a replay (the same war read again, the same day) sends nothing more
    we.kin_write_war_news(conn, w1, we._det(w1["detail"]), d0 - 1,
                          "The herald of Probe Atk was heard at Probe Def: war, over a probe grievance.")
    check("B. a replay queues nothing more", len(_words(conn)) == n0, f"{n0} -> {len(_words(conn))}")
    # C: a dead kinsman writes nothing
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": kin1})
    we.kin_write_war_news(conn, w1, we._det(w1["detail"]), d0 + 5, "A second declaration text.")
    senders2 = [r.get("sender") for r in _words(conn).values()]
    check("C. a dead kinsman writes nothing", senders2.count(kin1) == 1, str(senders2))
    # C2: the living kinsman at the lord's own seat writes nothing (household lane)
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": kin2})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": kin2})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": kin2, "l": seat})
    before = len(_words(conn))
    we.kin_write_war_news(conn, w1, we._det(w1["detail"]), d0 + 9, "A third declaration text.")
    check("C2. a kinsman at the lord's own seat writes nothing", len(_words(conn)) == before,
          f"{before} -> {len(_words(conn))}")


if __name__ == "__main__":
    try:
        main_()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("crash")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
