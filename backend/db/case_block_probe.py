"""
case_block_probe.py - cases C4: what a soul holds of the open matters that touch him
(db/case_trail.case_block), the hush tail on a known deed's line (deeds.known_lines) and the chest's
keeping and the roll's hands (db/finance_facts).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_block_probe

  A. who learns of a case: a COVERT inquiry reaches only its opener (never the doer or a mere
     witness); a CHARGED case is public. The doer gets TRUE, the framed man FALSE (also on a rumour
     case), each told "you" for himself; a saw_unknown witness is not given the doer's name; the
     court omission is only for the called accused; no deed is told in both case_block and
     charges_block; a councillor is told the office keys, never a secret copy; the door's key is
     told to a seer or to an owner who has missed it, never an oblivious owner; settled gives ''
  B. a hushed knower's deed line carries the threatened tail; an unhushed one does not
  C. the custody line names the OFFICE keys only (a cut copy is never named); a recent ledger entry
     with `by` names its drawer
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import deeds, case_trail as ct, justice_engine as je  # noqa: E402
from db import finance_facts as ff, keys as K  # noqa: E402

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


def char(conn, cid, roles=(), council_of=""):
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: 0, roles: $r, council_of: $co, "
        "visible_traits: [], hidden_traits: [], stewardship: 10, is_noble: false})",
        {"id": cid, "r": list(roles), "co": council_of})


def node(conn, nid, ntype, blob="{}"):
    conn.execute("CREATE (n:LocationNode {id: $id, name: $id, type: $t, "
                 "blob: $b, polygon: '', footprint: '', visual_buildings: '', "
                 "visual_roads: ''})", {"id": nid, "t": ntype, "b": blob})


def main():
    print("=== case block probe (cases C4) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        for c in ("cb_lord", "cb_thief", "cb_wit", "cb_other", "cb_frame", "cb_nobody", "cb_cut",
                  "cb_stew", "cb_chan"):
            char(conn, c)
        node(conn, "cb_room", "Room")

        print("\nA. a covert inquiry, then a public charge (diff review: who learns of a case)")
        char(conn, "cb_open")
        char(conn, "cb_sawu")
        char(conn, "cb_coun", council_of="cb_lord")
        did = deeds.record(conn, "embezzlement", "cb_thief", victim_id="cb_lord", fort_id="",
                           minute=399000, origin="opening", ref_id="cb_skim",
                           facts=["pence:500"], deed_id="deed_cb_skim")
        # the secret copy (cb_cut) is ground truth in `holders`, never in the public custody
        ct.lay(conn, did, "steward_skim", place="cb_room", room="cb_room", minute=399000,
               present=["cb_thief", "cb_wit", "cb_sawu", "cb_other"], keep=["cb_thief"],
               means={"kind": "chest", "id": "chest_x", "holders": ["cb_stew", "cb_chan", "cb_cut"],
                      "office_holders": ["cb_stew", "cb_chan"]},
               witnesses=[("cb_wit", "saw"), ("cb_sawu", "saw_unknown")])
        deeds.learn(conn, "cb_thief", did, "did", 399000, queue=False)
        res = je.open_inquiry(conn, did, opened_by="cb_open", minute=399500)
        check("the inquiry opened", bool(res.get("ok")), str(res))
        case_id = res["case_id"]
        check("the opener is told of his inquiry",
              ct.case_block(conn, "cb_open").startswith("MATTERS UNDER INQUIRY"))
        check("the DOER is not told a covert inquiry exists", ct.case_block(conn, "cb_thief") == "")
        check("a mere witness is not told either", ct.case_block(conn, "cb_wit") == "")
        check("a soul with no part gets nothing", ct.case_block(conn, "cb_nobody") == "")
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.state = 'accused', "
                     "k.accused_id = 'cb_frame', k.accuser_id = 'cb_lord'", {"k": case_id})
        deeds.learn(conn, "cb_coun", did, "told", 399600, queue=False)
        wb = ct.case_block(conn, "cb_wit")
        check("a CHARGED case is public: the witness gets header, matter, present, closed",
              wb.startswith("MATTERS UNDER INQUIRY") and "stands charged" in wb
              and "You were at cb_room" in wb and "These are all the keys" in wb, wb)
        check("the witness gets no truth line",
              "It is true: you did it" not in wb and "It is false" not in wb, wb)
        sb = ct.case_block(conn, "cb_sawu")
        check("a saw_unknown witness is not given the doer (one name fewer on the roster)",
              wb.count("a stranger, a stranger, a stranger") == 1
              and sb.count("a stranger, a stranger.") == 1, wb + sb)
        tb, ids = ct.case_block_ex(conn, "cb_thief")
        check("the doer, once it is charged, gets the TRUE line", "It is true: you did it" in tb, tb)
        check("the doer is never told his own name in a slot", "cb_thief" not in tb, tb)
        fb = ct.case_block(conn, "cb_frame")
        check("the framed man gets the FALSE line and 'you' for himself",
              "It is false: you did no such thing" in fb and "cb_frame" not in fb, fb)
        check("the court omission is only for the CALLED accused",
              "It is false" not in ct.case_block(conn, "cb_frame", omit_truth_case=case_id)
              and "It is true" in ct.case_block(conn, "cb_thief", omit_truth_case=case_id)
              and "It is false" in ct.case_block(conn, "cb_frame", omit_truth_case="other_case"))
        cbk = ct.case_block(conn, "cb_coun")
        check("a councillor of the victim lord is told the OFFICE keys, never the secret copy",
              "keys to the treasury chest then" in cbk and "cb_cut" not in cbk
              and cbk.split("chest then:")[1].split(".")[0].count(",") == 1, cbk)
        check("no deed is told in both case_block and charges_block",
              "embezzl" not in deeds.charges_block(conn, "cb_thief", exclude_deed_ids=ids)
              and "false stewardship" not in deeds.charges_block(
                  conn, "cb_thief", exclude_deed_ids=ids))
        conn.execute("MATCH (d:Deed {id: $d}) SET d.rumour = true", {"d": did})
        check("a rumour case: the framed man still gets FALSE",
              "It is false" in ct.case_block(conn, "cb_frame"))
        check("a rumour case: an INVOLVED_IN soul is never told TRUE",
              "It is true" not in ct.case_block(conn, "cb_thief"))
        conn.execute("MATCH (d:Deed {id: $d}) SET d.rumour = false", {"d": did})
        # the door's key: a seer is told, an owner who has not missed it is not
        conn.execute("CREATE (i:ItemNode {id: 'cb_key', name: 'k', value: 0, bonus: '', blob: $b})",
                     {"b": json.dumps({"stolen_from": "cb_frame", "noticed": False})})
        d2 = deeds.record(conn, "housebreak", "cb_thief", victim_id="cb_frame", fort_id="",
                          minute=400000, deed_id="deed_cb_hb", text="let in by a stolen key")
        ct.lay(conn, d2, "stolen_key", place="cb_room", room="cb_room", minute=400000,
               present=["cb_wit", "cb_frame"], means={"kind": "door", "id": "a|b", "key": "cb_key",
                                                     "stolen_from": "cb_frame"},
               witnesses=[("cb_wit", "saw")])
        deeds.learn(conn, "cb_frame", d2, "told", 400010, queue=False)
        c2 = je.open_inquiry(conn, d2, opened_by="cb_frame", minute=400100)["case_id"]
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.state = 'accused', k.accused_id = 'cb_thief', "
                     "k.accuser_id = 'cb_frame'", {"k": c2})
        check("an owner who has not missed his key is not told it was stolen",
              "taken from" not in ct.case_block(conn, "cb_frame"))
        check("a soul who SAW the door opened is told", "taken from" in ct.case_block(conn, "cb_wit"))
        conn.execute("MATCH (x:ItemNode {id: 'cb_key'}) SET x.blob = $b",
                     {"b": json.dumps({"stolen_from": "cb_frame", "noticed": True})})
        check("the owner who has missed it is told, as 'you'",
              "taken from you" in ct.case_block(conn, "cb_frame"))
        conn.execute("MATCH (k:CaseNode) WHERE k.id IN [$a, $b] SET k.state = 'settled'",
                     {"a": case_id, "b": c2})
        check("a settled case gives ''", ct.case_block(conn, "cb_wit") == ""
              and ct.case_block(conn, "cb_frame") == "")
        # the site law (a SNEAKING actor is never on a roster) lives in key_deeds.stolen_key_entry and
        # crime_actions.pick_lock: case_trail_probe's site checks cover it (not repeated here)

        print("\nB. a hushed knower")
        before = "\n".join(deeds.known_lines(conn, "cb_wit", present_ids={"cb_thief"}))
        conn.execute("MATCH (c:Character {id: 'cb_wit'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET r.hushed_by = 'cb_thief', r.hush_how = 'threatened'", {"d": did})
        after = "\n".join(deeds.known_lines(conn, "cb_wit", present_ids={"cb_thief"}))
        check("the deed line is known", bool(before), before)
        check("no tail before the hush", "keep quiet" not in before, before)
        check("the threatened tail follows the deed's line",
              "threatened you to keep quiet about it" in after, after)
        conn.execute("MATCH (c:Character {id: 'cb_wit'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET r.hush_how = 'lapsed:paid'", {"d": did})
        check("a lapsed hush adds nothing",
              "keep quiet" not in "\n".join(deeds.known_lines(conn, "cb_wit", present_ids={"cb_thief"})))

        print("\nC. the chest's keeping and the roll's hands")
        conn.execute("CREATE (t:TitleNode {id: 'cb_tp', name: 'cb_tp', tier: 'Count', gold: 10, "
                     "military_strength: 0, succession_law: '', polygon: ''})")
        chest = "chest_cb_tp"
        blob = {"kind": "treasury_chest", "title_id": "cb_tp", "lock_epoch": 0, "unsellable": True,
                "room_id": "cb_room", "fort_id": "", "offices": ["steward", "chancellor"]}
        conn.execute("CREATE (i:ItemNode {id: $id, name: 'chest', value: 0, bonus: 'chest', blob: $b})",
                     {"id": chest, "b": json.dumps(blob)})
        K.mint_key(conn, "cb_stew", chest, "cb_tp", room_id=chest, label="Key", issuer="treasury",
                   office="steward", office_holder="cb_stew", chest_id=chest, title_id="cb_tp",
                   lock_epoch=0)
        K.mint_key(conn, "cb_chan", chest, "cb_tp", room_id=chest, label="Key", issuer="treasury",
                   office="chancellor", office_holder="cb_chan", chest_id=chest, title_id="cb_tp",
                   lock_epoch=0)
        K.mint_key(conn, "cb_cut", chest, "cb_tp", room_id=chest, label="Key", issuer="smith",
                   chest_id=chest, title_id="cb_tp", lock_epoch=0)
        for who_, role_ in (("cb_stew", "Steward"), ("cb_chan", "Chancellor")):    # only a SEATED officer's key is public custody
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = [$r], c.council_of = 'cb_lord'", {"c": who_, "r": role_})
        K.forget_memos()
        line = ff._custody_line(conn, "cb_lord", "cb_tp")
        check("the custody line names the room and both office keys",
              "stands in cb_room" in line and "cb_stew (Steward)" in line
              and "cb_chan (Chancellor)" in line, line)
        check("a cut copy is never named", "cb_cut" not in line, line)
        moves = [{"id": "m1", "title_id": "cb_tp", "day": 400000, "kind": "draw", "net": 500,
                  "lines": [{"label": "Drawn for the household's needs", "amount": 500,
                             "by": "cb_stew"}]},
                 {"id": "m2", "title_id": "cb_tp", "day": 400001, "kind": "deposit", "net": -90,
                  "lines": [{"label": "Rents paid in", "amount": 90}]}]
        txt = ff._format_recent_moves(moves, 5, ff._bulk_names(conn, ["cb_stew"]))
        check("an entry with `by` names its drawer", "set down by cb_stew" in txt, txt)
        check("an entry without `by` reads as before", "Rents paid in (90d)" in txt
              or "Rents paid in (7s 6d)" in txt, txt)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
