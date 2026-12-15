"""
declare_probe — the lord's declaration by letter (military options, E).

A  allowed_terms lists only ops the catalogue holds
B  the hearing gate (unheard refused, heard allowed, a border matter needs none)
C  declare writes the ultimatum WarNode (+ a ltr_ declaration letter)
D  the council motion press_claim / press_independence marks the cause heard
E  a sworn lord's cause is PRIVATE on the WarNode (SKIP when the world has no
   vassal fixture)

Runs on a world copy (run_probes gives it a pristine one).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db.war_probe import (world_snapshot, world_restore, _one, _rows,  # noqa: E402
                          _today, _init_cursor)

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


def _fixture(conn, we, snap, independent=True):
    world_restore(conn, snap)
    we._configured["done"] = False
    d0 = _today(conn)
    _init_cursor(conn, we, d0)
    # On an unplayed world war_state.cursor starts at 0, so _init_cursor runs
    # one full AI war day to park cursor at d0 and may open an AI war on day 0.
    # Clear any bootstrap AI wars/hosts so the fixture begins at peace with
    # cursor == d0, matching a world whose cursor was already initialized.
    _rows(conn, "MATCH (w:WarNode) DELETE w")
    _rows(conn, "MATCH (h:HostNode) DELETE h")
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id ORDER BY p.id LIMIT 1")
    if not prow:
        return None
    pid = prow[0]
    ptitles = sorted(r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
              "(t:TitleNode) RETURN t.id", {"c": pid}))
    if not ptitles:
        return None
    # Use the realm war title (matching war_probe.section_y): a held County id
    # can sort before the player's Duchy, leaving the Duchy still a vassal.
    mine = we._player_war_title(conn)[1] or ptitles[0]
    if independent:
        _rows(conn, f"MATCH (t:TitleNode {{id: '{mine}'}})-"
                    "[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r")
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999, "
                 "t.military_strength = 20000", {"t": mine})
    we._EVAL_CACHE.clear()
    return {"pid": pid, "top": mine, "d0": d0}


def main():
    db_path = world_paths.db_file()
    print(f"declare probe against {db_path}")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    from db import drama_engine, death_engine, finance_engine
    drama_engine.ensure_schema(conn)
    death_engine.ensure_schema(conn)
    finance_engine.ensure_schema(conn)
    finance_engine.ensure_money_scale(conn)
    from db import war_engine as we
    from db import war_catalog as wc
    from db import war_declare as wd
    from db import finance_sweep as fsw
    we._configured["done"] = False
    we.configure(conn)
    snap = world_snapshot(conn)

    # ---- A: the vocabulary is the catalogue's -----------------------------
    print("A. allowed terms")
    bad = []
    for cb_id in wc.all_ids():
        have = {t.get("op") for side in wc.get(cb_id)["terms"].values()
                for t in side}
        for t in wd.allowed_terms(cb_id):
            if t["op"] not in have or not t["label"]:
                bad.append((cb_id, t))
    check("every allowed op is in the catalogue and has a label", not bad,
          str(bad))
    check("a stranger cause allows nothing", wd.allowed_terms("cb_nope") == [])
    check("release_prisoners is never a demand",
          all(t["op"] != "release_prisoners"
              for cb_id in wc.all_ids() for t in wd.allowed_terms(cb_id)))

    fx = _fixture(conn, we, snap)
    if not fx:
        check("fixtures (skipped: no player title)", True)
        print(f"=== {PASS} passed, {FAIL} failed ===")
        sys.exit(1 if FAIL else 0)
    lc = we.lawful_causes(conn)
    if not lc.get("causes"):
        check("declare fixtures (skipped: no lawful neighbor)", True)
        print(f"=== {PASS} passed, {FAIL} failed ===")
        sys.exit(1 if FAIL else 0)
    c0 = lc["causes"][0]
    cb_id, def_top = c0["cb"], c0["def_top"]

    # ---- B: the hearing gate ----------------------------------------------
    print("B. the hearing gate")
    comp = wd.compose(conn, cb_id, def_top)
    check("compose speaks the cause, terms, hearing and the winning law",
          comp.get("ok") and comp.get("line") and comp.get("win")
          and isinstance(comp.get("terms"), list)
          and comp.get("private") is False, str(comp))
    check("compose of a cause that is not there is refused",
          wd.compose(conn, cb_id, "title_nowhere").get("ok") is False)
    saved = wd.NO_HEARING_CBS
    wd.NO_HEARING_CBS = ()
    try:
        check("unheard: not heard", wd.is_heard(conn, cb_id, def_top) is False)
        r = wd.declare(conn, cb_id, def_top, [], "")
        check("an unheard cause is refused", r.get("ok") is False
              and "heard" in (r.get("reason") or ""), str(r))
        check("no war was made by the refusal", _one(
            conn, "MATCH (w:WarNode) RETURN count(w)")[0] == 0)
        wd.mark_heard(conn, cb_id, def_top, "carried")
        check("marked heard", wd.is_heard(conn, cb_id, def_top)
              and wd.heard_state(conn).get(wd.claim_key(cb_id, def_top))
              == "carried")
        check("a decree is remembered as a decree",
              wd.mark_heard(conn, cb_id, def_top, "decreed") == "decreed"
              and wd.heard_state(conn)[wd.claim_key(cb_id, def_top)]
              == "decreed")
        # ---- C: the ultimatum -----------------------------------------------
        print("C. declare")
        ops = [t["op"] for t in wd.allowed_terms(cb_id)][:1]
        r = wd.declare(conn, cb_id, def_top, ["no_such_op"], "")
        check("a demand the cause lacks is refused", r.get("ok") is False)
        r = wd.declare(conn, cb_id, def_top, ops, "x" * 601)
        check("a letter over the cap is refused", r.get("ok") is False)
        body = "Yield, or the border burns."
        r = wd.declare(conn, cb_id, def_top, ops, body)
    finally:
        wd.NO_HEARING_CBS = saved
    check("the seal goes into the wax", r.get("ok") is True
          and bool(r.get("war_id")), str(r))
    wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.detail, "
                      "w.private", {"id": r.get("war_id") or ""})
    det = json.loads(wrow[1]) if wrow else {}
    check("the WarNode is the ultimatum, waiting on the herald",
          wrow is not None and wrow[0] == "herald" and det.get("ultimatum")
          is True and det.get("terms") == ops, str(wrow))
    lid = r.get("letter")
    if lid:
        blob = json.loads(_one(conn, "MATCH (i:ItemNode {id: $id}) RETURN "
                                     "i.blob", {"id": lid})[0])
        check("the sealed declaration letter rides with the war",
              lid.startswith("ltr_") and blob.get("instrument") ==
              "declaration" and blob.get("seal") == "player"
              and blob.get("war_ref") == r["war_id"]
              and blob.get("due_day") == det.get("delivery_day")
              and body in blob.get("body", ""), str(blob))
    else:
        check("the war stands though the letter did not mint", True)
    r2 = wd.declare(conn, cb_id, def_top, ops, "")
    check("a second seal is refused", r2.get("ok") is False)

    # a border matter needs no hearing
    print("B2. a border matter needs no hearing")
    fx = _fixture(conn, we, snap)
    lc = we.lawful_causes(conn)
    border = next((c for c in lc.get("causes") or []
                   if c["cb"] in wd.NO_HEARING_CBS), None)
    if not border:
        check("border matter (skipped: none lawful today)", True)
    else:
        check("border_raid is heard without a hearing",
              wd.is_heard(conn, border["cb"], border["def_top"]))
        r = wd.declare(conn, border["cb"], border["def_top"], [], "")
        check("border_raid declares unheard", r.get("ok") is True, str(r))
        w = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail",
                 {"id": r.get("war_id") or ""})
        check("no terms, no ultimatum", w is not None
              and not json.loads(w[0]).get("ultimatum"))

    # ---- D: the council motion --------------------------------------------
    print("D. the council motion")
    fx = _fixture(conn, we, snap)
    pid, top = fx["pid"], fx["top"]
    check("fresh world: nothing heard", wd.heard_state(conn) == {})
    saved = wd.NO_HEARING_CBS
    wd.NO_HEARING_CBS = ()
    try:
        check("press_claim is a council motion",
              "press_claim" in fsw.MOTION_KINDS
              and "press_independence" in fsw.MOTION_KINDS)
        res = fsw.apply_decision(conn, finance_engine, pid, top,
                                 {"kind": "press_claim",
                                  "args": {"cb": cb_id, "def_top": def_top}},
                                 by="table")
        check("a carried motion marks the cause heard", res.get("ok")
              and wd.heard_state(conn).get(wd.claim_key(cb_id, def_top))
              == "carried", str(res))
        res = fsw.apply_decision(conn, finance_engine, pid, top,
                                 {"kind": "press_independence",
                                  "args": {"def_top": "title_liege"}},
                                 by="decree")
        check("a decreed motion marks it decreed", res.get("ok")
              and wd.heard_state(conn).get("cb_independence|title_liege")
              == "decreed", str(res))
    finally:
        wd.NO_HEARING_CBS = saved
    from db import finance_matters as fmat
    line = fmat.proposal_line({"kind": "press_claim",
                               "args": {"def_name": "Harrow"}}, {})
    check("the chair's proposal line is fixed narration",
          "Harrow" in line and "claim" in line, line)

    # ---- E: a sworn lord's private cause ----------------------------------
    print("E. a private cause")
    fx = _fixture(conn, we, snap, independent=False)
    pid, top, kind = we._player_war_title(conn)
    private = None
    if kind == "vassal":
        private = next((c for c in we.lawful_causes(conn).get("causes") or []
                        if c.get("private")), None)
    if not private:
        print("  SKIP  no sworn-lord fixture with a lawful private cause in "
              "this world")
    else:
        saved = wd.NO_HEARING_CBS
        wd.NO_HEARING_CBS = ()
        try:
            wd.mark_heard(conn, private["cb"], private["def_top"], "carried")
            r = wd.declare(conn, private["cb"], private["def_top"], [], "")
        finally:
            wd.NO_HEARING_CBS = saved
        w = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.private",
                 {"id": r.get("war_id") or ""})
        check("a private cause declares with private=True on the WarNode",
              r.get("ok") is True and w is not None and w[0] is True, str(r))

    world_restore(conn, snap)
    print(f"=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
