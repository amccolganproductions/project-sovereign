"""
case_search_probe.py - cases C6b: SEARCH a chamber or a strongbox (plan 10p B1). Offline, deterministic,
synthetic fixtures (any world); the player is the world's own:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_search_probe

  1. a search lists the stolen item (tied to the case deed), a planted item exactly like a kept one, a
     letter (gist) and the strongbox coin; the item is recorded as a finding BY THE LORD and the case
     file shows it at once (no report gate) as "You"
  2. the strongbox coin is reported and NOT moved (the owner's purse and the box before == after)
  3. the lord cannot search his own chamber, a chamber he does not stand in, or one outside his keep
  4. a seized item: OWNS_ITEM -> the lord, ITEM_AT removed, blob seized = the case id
  5. an officer's `search` mission (marshal) is refused for another seat, runs the next day and reports by word
"""
import json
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
from db import deeds, rumours, strongbox, purse, search  # noqa: E402
from db import justice_engine as je, officer_missions as om  # noqa: E402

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
    print("=== case search probe (cases C6b) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid, roles="[]", council=""):
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: $id, name: $id, gold: 100, roles: " + roles + ", council_of: $co, "
            "visible_traits: [], hidden_traits: [], piety: 50, oft_guilty: 0, "
            "is_noble: false, is_dead: false})", {"id": cid, "co": council})

    def item(iid, name, blob, owner="", room=""):
        probe_fixtures.create_cypher(conn,
            "CREATE (i:ItemNode {id: $i, name: $n, value: 5, bonus: '', blob: $b})",
            {"i": iid, "n": name, "b": json.dumps(blob)})
        if owner:
            conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                         {"c": owner, "i": iid})
        if room:
            conn.execute("MATCH (i:ItemNode {id: $i}), (l:LocationNode {id: $l}) CREATE (i)-[:ITEM_AT]->(l)",
                         {"i": iid, "l": room})

    def room(rid):
        probe_fixtures.create_cypher(conn,
            "CREATE (l:LocationNode {id: $i, name: $i, type: 'room', blob: ''})", {"i": rid})

    def sleeps(c, r):
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:SLEEPS_AT]->(l)",
                     {"c": c, "l": r})

    from db import captain
    real_forts, real_res = strongbox._player_forts, captain._seat_residents
    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        import cases_api
        import justice_api
        justice_api.configure(conn)
        cases_api.configure(conn)
        pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
        for c in ("cs_steward", "cs_outsider", "cs_marshal", "cs_page"):
            char(c)
        conn.execute("MATCH (c:Character) WHERE c.council_of = $p SET c.council_of = ''", {"p": pid})   # the world's own council seats the real marshal first (ORDER BY id)
        conn.execute("MATCH (c:Character {id: 'cs_marshal'}) SET c.roles = ['Marshal'], c.council_of = $p", {"p": pid})
        for r in ("cs_room", "cs_far", "cs_mine", "cs_guest", "cs_fort"):
            room(r)
        char("cs_guest")
        for r in ("cs_room", "cs_mine", "cs_guest"):
            conn.execute("MATCH (f:LocationNode {id: 'cs_fort'}), (l:LocationNode {id: $l}) "
                         "CREATE (f)-[:CONTAINS]->(l)", {"l": r})
        sleeps("cs_guest", "cs_guest")
        sleeps("cs_steward", "cs_room")
        sleeps("cs_outsider", "cs_far")
        sleeps(pid, "cs_mine")
        # the keep: one fort holding the steward's room (a visiting guest sleeps there too, but is no resident)
        strongbox._player_forts = lambda _c: {"cs_fort"}
        captain._seat_residents = lambda _c, _f: [("cs_steward",), ("cs_marshal",), ("cs_page",)]
        for c in ("cs_steward", "cs_marshal", "cs_page"):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME]->(b)",
                         {"a": pid, "b": c})

        # the matter: a theft claim, an inquiry on it, and a cup that names its deed
        rid = rumours.plant(conn, pid, "theft", [("cs_steward", "actor")], minute=M)
        opened = je.open_inquiry(conn, rid, "", opened_by=pid, minute=M)
        case_id = opened["case_id"]
        item("cs_cup", "A silver cup", {"stolen_deed": rid}, owner="cs_steward")
        item("cs_plant", "A gold ring", {"planted_by": pid, "planted_minute": M}, owner="cs_steward")
        item("cs_bowl", "A pewter bowl", {}, room="cs_room")
        item("ltr_cs1", "A sealed letter", {"kind": "letter", "body": "The wool is sold. More anon.",
                                            "sender_cid": "cs_page", "recipient_cid": "cs_steward",
                                            "sent_minute": M - 5, "gist": "the wool is sold", "state": "collected"},
             owner="cs_steward")
        strongbox.ensure(conn, "cs_steward")
        box = strongbox.read_box(conn, "cs_steward")
        if box is not None:
            conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                         {"i": strongbox.box_id("cs_steward"), "b": json.dumps({**box, "coin": 40})})
        else:       # no scoped box on this world: hand-make it (a string column is never NULL)
            bid = strongbox.box_id("cs_steward")
            item(bid, "A strongbox", {"kind": strongbox.BOX_KIND, "owner": "cs_steward", "coin": 40,
                                      "lock_epoch": 0, "unsellable": True, "room_id": "cs_room"}, room="cs_room")
            conn.execute("MATCH (i:ItemNode {id: $i}) SET i.bonus = 'strongbox'", {"i": bid})

        print("\n1. the search")
        purse_before = (purse.balance(conn, (purse.CHAR, "cs_steward")), strongbox.read_box(conn, "cs_steward")["coin"])
        res = search.lord_search(conn, pid, "cs_room", "cs_room", case_id)
        ids = {e["id"]: e for e in res.get("items") or ()}
        check("the search succeeds", res.get("ok"), str(res))
        check("the stolen cup is listed and tied to the case deed", "cs_cup" in ids and ids["cs_cup"]["tied"], str(ids))
        check("a planted ring is listed exactly like a kept one (same shape, no mark)",
              "cs_plant" in ids and set(ids["cs_plant"]) == set(ids["cs_cup"]) and not ids["cs_plant"]["tied"])
        check("a bowl lying in the room is listed", "cs_bowl" in ids)
        check("the letter is listed with its gist", ids.get("ltr_cs1", {}).get("gist") == "the wool is sold")
        check("the strongbox coin is reported", (res.get("box") or {}).get("coin") == 40, str(res.get("box")))
        found = (je.case_of(conn, case_id)["detail_obj"] or {}).get("found") or []
        check("an item finding by the lord is on the case", any(
            f["k"] == "item" and f["r"] == "cs_cup" and f["by"] == pid and f["c"] == ["cs_steward"] for f in found), str(found))
        check("a box finding by the lord is on the case", any(f["k"] == "box" and f["r"] == "40" for f in found))
        cf = cases_api.case_file(conn, pid, case_id)
        fi = [i for i in (cf or {}).get("items") or () if i["kind"] == "finding" and i["claim"]["kind"] == "item"]
        check("the case file shows the lord's own find at once, as 'You', with the item's name",
              bool(fi) and fi[0]["by_name"] == "You" and fi[0]["claim"]["refs_named"].get("item") == "A silver cup", str(cf))
        ev = search.put_on_case(conn, pid, case_id, "ltr_cs1", "cs_room", "cs_room")
        check("a found letter is put on the case (a letter finding)", ev.get("ok") and ev["finding"]["k"] == "letter", str(ev))
        body = search.letter_view(conn, pid, "ltr_cs1", "cs_room", "cs_room")
        st = json.loads(rows("MATCH (i:ItemNode {id: 'ltr_cs1'}) RETURN i.blob")[0][0]).get("state")
        check("reading it returns its body and leaves its state alone", "wool" in (body.get("body") or "") and st == "collected", str(body))

        names = [e["name"] for e in res["items"] if e["kind"] == "item"]
        check("no oracle: things sort by name, never by what is stolen", names == sorted(names), str(names))
        item("cs_mine_thing", "A mine thing", {}, owner=pid, room="cs_room")
        res_b = search.search_room(conn, pid, "cs_room", case_id)
        check("the lord's own thing is skipped", all(e["id"] != "cs_mine_thing" for e in res_b["items"]))
        res_n = search.search_room(conn, pid, "cs_room", "")
        check("with no case nothing is tied", not any(e["tied"] for e in res_n["items"]))

        print("\n2. coin never moves")
        after = (purse.balance(conn, (purse.CHAR, "cs_steward")), strongbox.read_box(conn, "cs_steward")["coin"])
        check("the steward's purse and strongbox are the same after", after == purse_before, f"{purse_before} -> {after}")

        print("\n3. authority")
        check("not his own chamber", not search.lord_search(conn, pid, "cs_mine", "cs_mine")["ok"])
        check("not a chamber he does not stand in", not search.lord_search(conn, pid, "cs_room", "cs_mine")["ok"])
        check("not a chamber outside his keep", not search.lord_search(conn, pid, "cs_far", "cs_far")["ok"])
        check("not a visiting guest's chamber inside his own fort",
              not search.lord_search(conn, pid, "cs_guest", "cs_guest")["ok"])
        check("an officer is not sent to a foreign chamber", not om.start_search(conn, pid, "cs_marshal", "cs_outsider")["ok"])

        print("\n4. seizing")
        sz = search.seize(conn, pid, case_id, "cs_cup", "cs_room", "cs_room")
        owner = rows("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: 'cs_cup'}) RETURN c.id")
        blob = json.loads(rows("MATCH (i:ItemNode {id: 'cs_cup'}) RETURN i.blob")[0][0])
        check("ownership moved to the lord and the case id stamped", sz.get("ok") and owner == [[pid]]
              and blob.get("seized") == case_id, f"{sz} {owner} {blob}")
        sz2 = search.seize(conn, pid, case_id, "cs_bowl", "cs_room", "cs_room")
        check("a thing lying in the room: ITEM_AT removed", sz2.get("ok") and not rows(
            "MATCH (i:ItemNode {id: 'cs_bowl'})-[:ITEM_AT]->(l:LocationNode) RETURN l.id"), str(sz2))

        print("\n5. an officer's search")
        check("a page cannot be sent", not om.start_search(conn, pid, "cs_page", "cs_steward", case_id)["ok"])
        day = om._today(conn)
        st = om._fe()._load_state(conn)
        go = om.start_search(conn, pid, "cs_marshal", "cs_steward", case_id, day_ord=day, state=st)
        check("the marshal is sent, due the next day", go.get("ok") and go["due_day"] == day + 1, str(go))
        m = next(x for x in om._missions(st) if x["id"] == go["mission_id"])
        out = om._resolve_search(conn, st, m, day + 1)
        found2 = (je.case_of(conn, case_id)["detail_obj"] or {}).get("found") or []
        check("it resolves, findings by the officer, and the report went by word",
              out in ("found", "nothing") and m["state"] == "done" and any(f["by"] == "cs_marshal" for f in found2)
              and (out == "nothing" or bool(m.get("word_id"))), f"{out} {m} {found2}")
    finally:
        strongbox._player_forts, captain._seat_residents = real_forts, real_res
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
