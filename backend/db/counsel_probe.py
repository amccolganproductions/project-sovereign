"""
counsel_probe — honest counsel (realm statecraft 1.3).

A  a target the realm is weaker than IS listed, with a risk and a sentence
B  a stronger realm against a target reads 'favoured'
C  the AI evaluator still refuses a weaker target (its floor is untouched)
D  ultimatum yield: a bold + honourable defender yields less than a craven one
E  table_facts and the counsel bands read the one perceived_ratio
F  a sworn lord's private war docks his liege's opinion by 10 (SKIP w/o fixture)

Runs on a world copy (run_probes gives it a pristine one).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db.war_probe import (world_snapshot, world_restore, _one, _rows,  # noqa: E402
                          _today)
from db.declare_probe import _fixture  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _set_strength(conn, we, top, target, ctx_day=0):
    """Make strength(top) == target across the realm's member titles."""
    members = sorted(we.WarContext(conn, ctx_day).members(top))
    if members:
        conn.execute("MATCH (t:TitleNode) WHERE t.id IN $m SET t.military_strength = 0",
                     {"m": members})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = $s",
                 {"t": top, "s": max(0, int(target))})
    we._EVAL_CACHE.clear()


def _cause(we, conn, def_top):
    return next((c for c in we.lawful_causes(conn).get("causes") or []
                 if c["def_top"] == def_top), None)


def main():
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    from db import drama_engine, death_engine, finance_engine
    drama_engine.ensure_schema(conn)
    death_engine.ensure_schema(conn)
    finance_engine.ensure_schema(conn)
    finance_engine.ensure_money_scale(conn)
    from db import war_engine as we
    from db import council_division as cd
    we._configured["done"] = False
    we.configure(conn)
    snap = world_snapshot(conn)

    fx = _fixture(conn, we, snap)
    lc = we.lawful_causes(conn) if fx else {}
    if not fx or not lc.get("causes"):
        print("  SKIP  no player title or lawful neighbor in this world")
        print(f"=== {PASS} passed, {FAIL} failed ===")
        sys.exit(0)
    top = fx["top"]
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000000000000",
                 {"t": top})
    tgt = lc["causes"][0]["def_top"]

    print("A. a weaker realm still sees the cause")
    ctx = we.WarContext(conn, 0)
    their = ctx.strength(tgt)
    _set_strength(conn, we, top, max(1, int(their * 0.6)))
    c = _cause(we, conn, tgt)
    check("0.6 ratio: the cause is listed as likely_loss",
          c is not None and c["risk"] == "likely_loss"
          and "likely to lose" in c["counsel"], str(c))
    _set_strength(conn, we, top, max(1, int(their * 0.2)))
    c = _cause(we, conn, tgt)
    check("0.2 ratio: the cause is listed as ruinous",
          c is not None and c["risk"] == "ruinous"
          and "cut to pieces" in c["counsel"], str(c))

    print("B. a stronger realm")
    _set_strength(conn, we, top, int(their * 3) + 10)
    c = _cause(we, conn, tgt)
    check("3:1 reads favoured", c is not None and c["risk"] == "favoured"
          and "two spears" in c["counsel"], str(c))
    check("an even ratio reads even; an unseen realm reads unknown",
          we.counsel_for(1.0)[0] == "even"
          and we.counsel_for(None)[0] == "unknown")

    print("C. the AI evaluator keeps its floor")
    _set_strength(conn, we, top, 1000)
    for t in we._evaluators(conn):
        if t != top:
            _set_strength(conn, we, t, 1000000)
    d0 = _today(conn)
    ctx = we.WarContext(conn, d0)
    events = []
    for k in range(40):
        we._evaluate_realm(conn, ctx, top, d0 + k, events)
    n = _one(conn, "MATCH (w:WarNode) WHERE w.attacker_title = $t "
                   "RETURN count(w)", {"t": top})[0]
    check("a hopeless AI-side attacker declares nothing", n == 0, str(n))

    print("D. the defender's temper moves the yield")
    from db import temperament

    def pos(ax, sign):
        return [n for n, d in temperament.TRAIT_TABLE.items()
                if d.get(ax, 0) * sign > 0
                and n not in temperament._NEVER_DEALT]
    bold = pos("boldness", 1)[:2] + pos("honour", 1)[:2]
    craven = pos("boldness", -1)[:2] + pos("honour", -1)[:2]
    ids = [r[0] for r in _rows(conn, "MATCH (c:Character) RETURN c.id")][:2]
    if len(ids) < 2 or not bold or not craven:
        print("  SKIP  no characters / traits")
    else:
        for cid, tr in ((ids[0], bold), (ids[1], craven)):
            conn.execute("MATCH (c:Character {id: $i}) SET "
                         "c.visible_traits = $v, c.hidden_traits = [], "
                         "c.values = [], c.outlook = 50",
                         {"i": cid, "v": tr})
        kb = we._yield_temper(conn, ids[0])
        kc = we._yield_temper(conn, ids[1])
        check("bold+honourable multiplier < craven multiplier", kb < kc,
              f"{kb} vs {kc}")
        check("multiplier stays inside 0.2..1.5",
              0.2 <= kb <= 1.5 and 0.2 <= kc <= 1.5)

    print("E. table_facts reads the one ratio")
    fx = _fixture(conn, we, snap)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000000000000",
                 {"t": top})
    _set_strength(conn, we, top, max(1, int(their * 0.2)))
    f = cd.table_facts(conn, {"kind": "press_claim",
                              "args": {"def_top": tgt}})
    check("ruinous ratio: table says likely to lose",
          "likely to lose" in f, f)
    _set_strength(conn, we, top, int(their * 3) + 10)
    f = cd.table_facts(conn, {"kind": "press_claim",
                              "args": {"def_top": tgt}})
    check("strong ratio: table says far outnumber", "far outnumber" in f, f)

    print("F. a private war docks the liege's opinion")
    fx = _fixture(conn, we, snap, independent=False)
    pid, vtop, kind = we._player_war_title(conn)
    private = None
    if kind == "vassal":
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = "
                     "1000000000000", {"t": vtop})
        privs = [c for c in we.lawful_causes(conn).get("causes") or []
                 if c.get("private")]
        # Prefer a fellow-vassal cause so the liege is not also the defender
        # receiving war_deeds.record_declaration's victim penalty.
        private = next((c for c in privs if c["cb"] != "cb_independence"),
                       privs[0] if privs else None)
    if not private:
        print("  SKIP  no sworn-lord fixture with a private cause")
    else:
        ctx = we.WarContext(conn, 0)
        liege_t = ctx._liege.get(vtop)
        lr = ctx.ruler_of(liege_t)
        before = ctx.opinion(lr, pid)
        r = we.player_declare(conn, private["cb"], private["def_top"])
        after = we.WarContext(conn, 0).opinion(lr, pid)
        check("declared", r.get("ok") is True, str(r))
        if private["def_top"] == liege_t:
            check("liege opinion fell by at least 10 (private dock + declared_war)",
                  after <= max(-100, before - 10), f"{before}->{after}")
        else:
            check("liege opinion fell by 10",
                  after == max(-100, before - 10), f"{before}->{after}")

    world_restore(conn, snap)
    print(f"=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
