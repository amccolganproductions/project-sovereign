"""
case_tale_found_out_probe.py - cases C5g-2b: A TALE CAN BE FOUND OUT (plan §10k). Offline, deterministic,
synthetic fixtures (any world), the die forced where a roll decides:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_tale_found_out_probe

  1. an inquiry into an invented tale finds no_trail; a forced success adds `origin` naming the maker,
     mints the slander and sets detail.exposed
  2. a forced failure adds `origin_lost` naming a teller who is not the maker: no slander, no exposure
  3. a garbled tale: no_trail, no slander
  4. mark_lord_told bumps the docket epoch; the inquiry card says "Brought by"
  5. the maker, questioned: offered `saw` naming the alleged, the testimony counts it a lie, the tell
     line is given, and a forced crack exposes the case
"""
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
from db import probe_fixtures, world_paths  # noqa: E402
from db import deeds, rumours, testimony  # noqa: E402
from db import justice_engine as je, case_board, matters, officer_missions as om  # noqa: E402

PASS = 0
FAIL = 0
M = 765000 * 1440
D = 765000


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def main():
    print("=== case tale found out probe (cases C5g-2b) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid):
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: $id, name: $id, gold: 100, roles: [], council_of: '', "
            "visible_traits: [], hidden_traits: [], piety: 50, oft_guilty: 0, "
            "is_noble: false, is_dead: false})", {"id": cid})

    def knows(a, b):
        probe_fixtures.create_cypher(conn,
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME]->(b)",
            {"a": a, "b": b})

    def tale(tag, origin):
        """maker -> tf_b (told) -> tf_a (told): the man who brought it is tf_a."""
        mk, b, a, x = f"{tag}_m", f"{tag}_b", f"{tag}_a", f"{tag}_x"
        for c in (mk, b, a, x):
            char(c)
            knows("tf_l", c)
        rid = rumours.plant(conn, mk, "theft", [(x, "actor")], minute=M, origin=origin)
        deeds.learn(conn, b, rid, "told", M, source=mk, feel=False, queue=False)
        deeds.learn(conn, a, rid, "told", M, source=b, feel=False, queue=False)
        res = je.open_inquiry(conn, rid, "", opened_by=a, minute=M)
        return rid, res["case_id"], mk, b, a, x

    def inquire(case_id, tag, roll):
        om._iroll = lambda m, *parts: roll if parts and parts[0] in ("tale", "reach") else _real_iroll(m, *parts)
        m = {"id": f"{tag}_mission", "kind": "inquire", "owner_pid": "tf_l", "officer_cid": "tf_o",
             "case_id": case_id, "state": "running"}
        om._resolve_inquire(conn, {}, m, D)
        return je.case_of(conn, case_id)

    _real_iroll = om._iroll
    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        import justice_api
        justice_api.configure(conn)
        for c in ("tf_l", "tf_o"):
            char(c)
        knows("tf_l", "tf_o")

        print("\n1. an invented tale, the trace succeeds")
        rid, cid, mk, b, a, x = tale("t1", "invented")
        k = inquire(cid, "t1", 0.0)
        found = {f["k"]: f for f in k["detail_obj"].get("found") or []}
        check("no_trail is found", "no_trail" in found, str(found))
        check("origin names the maker", found.get("origin", {}).get("c") == [mk], str(found))
        # crime-flow A1.7: the trace reads truth, so it mints no slander and marks nothing exposed - the
        # maker is only "the first who told it" (as a true deed's eyewitness is); only questioning cracks
        # him (section 4 below: the crack marks the lie exposed). A tale and a truth trace alike.
        check("no slander is minted from the trace (the lord judges)",
              not rows("MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed {kind: 'slander'}) RETURN d.id",
                       {"c": mk}))
        check("the case is not marked exposed by the trace", not k["detail_obj"].get("exposed"),
              str(k["detail_obj"]))

        print("\n2. an invented tale, the trace goes cold")
        rid, cid, mk, b, a, x = tale("t2", "invented")
        k = inquire(cid, "t2", 0.999)
        found = {f["k"]: f for f in k["detail_obj"].get("found") or []}
        lost = (found.get("origin_lost") or {}).get("c") or []
        check("origin_lost names a teller who is not the maker", len(lost) == 1 and lost[0] != mk
              and lost[0] in (a, b), str(found))
        check("no origin, no exposure", "origin" not in found and not k["detail_obj"].get("exposed"))
        check("no slander", not rows("MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed {kind: 'slander'}) "
                                     "RETURN d.id", {"c": mk}))

        print("\n3. a garbled tale")
        rid, cid, mk, b, a, x = tale("t3", "garbled")
        k = inquire(cid, "t3", 0.0)
        found = {f["k"] for f in k["detail_obj"].get("found") or []}
        check("no_trail, and no slander (it grew in the telling)", "no_trail" in found and not rows(
            "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed {kind: 'slander'}) RETURN d.id", {"c": mk}))

        print("\n4. who brought it")
        rid, cid, mk, b, a, x = tale("t4", "invented")
        e0 = matters.epoch()
        je.mark_lord_told(conn, cid, M)
        check("mark_lord_told bumps the docket epoch", matters.epoch() > e0)
        import types
        # the lord holds the ground the case lies on (the card shows another man's inquiry only there)
        import justice_api
        _pc = justice_api._player_counties
        justice_api._player_counties = lambda pid, conn=None: (["tf_fort"], [])
        je._set_case(conn, cid, fort_id="tf_fort")
        try:
            cards = matters._inquiry_cards(conn, "tf_l", {"today": D, "title_id": ""}, lambda c: c, set(), only_case=cid)
        finally:
            justice_api._player_counties = _pc
        check("the inquiry card says Brought by", any("Brought by" in str(c) for c in cards), str(cards)[:300])

        print("\n5. the maker questioned")
        case = je.case_of(conn, cid)
        opts = testimony.menu(conn, mk, case, "what_saw")
        saw = [o for o in opts if o["kind"] == "saw"]
        check("the maker is offered `saw` naming the alleged", saw and saw[0]["refs"].get("doer") == [x], str(opts))
        check("the testimony counts it a lie", case_board.was_lie(conn, mk, case, "what_saw", "saw"))
        blk = testimony.block(conn, mk, case, "what_saw", opts, "tf_l")
        import dialogue_dynamic_ext as ddx
        check("a tell line is given", ddx.DYN_TESTIFY_TELL_WELL in blk or ddx.DYN_TESTIFY_TELL_POORLY in blk)
        conn_k = je.case_of(conn, cid)
        check("not yet exposed", not conn_k["detail_obj"].get("exposed"))
        import cases_api
        case_board._h01 = lambda key: 0.0                  # the forced roll: he cracks
        _tr, _dec, _kn = case_board._testimony_rows, case_board._decode, cases_api.known_cases
        case_board._testimony_rows = lambda c, p, k_: [("tf_testified", mk, "f")]
        case_board._decode = lambda f: ("what_saw", "saw")
        cases_api.known_cases = lambda c, p: [{"case_id": cid}]
        try:
            res = case_board.press(conn, "tf_l", {mk}, cid, case_board.item_key_t("tf_testified"))
        finally:
            case_board._testimony_rows, case_board._decode, cases_api.known_cases = _tr, _dec, _kn
        check("pressing him can crack", res.get("outcome") == "crack", str(res))
        check("the crack marks the lie exposed", bool(je.case_of(conn, cid)["detail_obj"].get("exposed")))
    finally:
        om._iroll = _real_iroll
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
