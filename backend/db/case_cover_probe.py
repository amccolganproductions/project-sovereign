"""
case_cover_probe.py - cases C7a part 1: THE CULPRIT COVERS HIS TRACKS (plan 3.3a / 3.4). Offline,
deterministic, synthetic fixtures on the world's own player keep (any world):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_cover_probe

  1. a doer who does not know his case is open does nothing; one asked by the lord does
  2. a won hush: the witness's KNOWS_DEED carries hushed_by / hush_how, paid moves real coin (purses balance),
     a `suborned` deed records it; a failed hush leaves the witness holding a refused suborned deed as a
     witness and costs the doer regard
  3. a hidden thing is not found in his chamber search but is in the hiding room (blob hidden_by / hidden_day)
  4. an alibi: both souls get STRUCTURED cover options (plain elsewhere / with claims), the alibi lines
     appear, and was_lie is true; a refusal records nothing but a regard cost
  5. the budget: 3 actions a day world-wide, one per doer per 7 days
  6. a case in an NPC county is untouched
  7. (review fixes) a hidden thing has no owner and the lord may search its room; a cracked soul's alibi is
     gone; the accomplice is confronted by his companion's presence; a replay keeps the daily cap; a witness
     who refused is not re-approached; a strongbox's coin pays a hush; a child / a witness is no accomplice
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
from db import deeds, testimony, case_board, case_trail, cover_up, rumours, strongbox, word, search, purse  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import justice_engine as je  # noqa: E402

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
    print("=== case cover probe (cases C7a part 1) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    real_h01 = cover_up._h01

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        pid = word._player(conn)
        fort = sorted(strongbox._player_forts(conn))[0]
        county = je.county_of(conn, fort)

        def char(cid, gold=500, traits=()):
            probe_fixtures.create_cypher(conn,
                "CREATE (c:Character {id: $id, name: $id, gold: $g, roles: [], council_of: '', "
                "visible_traits: $t, hidden_traits: [], piety: 50, oft_guilty: 0, is_noble: false, "
                "is_dead: false, home_id: $h})", {"id": cid, "g": gold, "t": list(traits), "h": fort})

        def loc(i, name, typ, parent):
            probe_fixtures.create_full(conn, "LocationNode", {"id": i, "name": name, "type": typ})
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                         {"a": parent, "b": i})

        def edge(rel, a, b, score=None):
            if score is None:
                conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) CREATE (a)-[:{rel}]->(b)",
                             {"a": a, "b": b})
            else:
                conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                             f"CREATE (a)-[:{rel} {{score: $s}}]->(b)", {"a": a, "b": b, "s": score})

        def gold(c):
            return int(rows("MATCH (c:Character {id: $c}) RETURN c.gold", {"c": c})[0][0] or 0)

        def total():
            return int(rows("MATCH (c:Character) WHERE c.id STARTS WITH 'cv_' RETURN sum(c.gold)")[0][0] or 0)

        def hush(w, did):
            r = rows("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "RETURN k.hushed_by, k.hush_how", {"c": w, "d": did})
            return tuple(r[0]) if r else ()

        def opinion(a, b):
            r = rows("MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) RETURN o.score",
                     {"a": a, "b": b})
            return int(r[0][0]) if r else None

        def make_case(tag, doer, witness, place, county_id, ask=True, item=""):
            did = deeds.record(conn, "theft", doer, victim_id=pid, witnesses=[witness] if witness else [],
                               place_id=place, fort_id=fort, county_id=county_id, minute=M,
                               deed_id=f"deed_cv_{tag}")
            case_trail.lay(conn, did, "theft", place=place, room=place, minute=M, present=[doer], keep=[doer],
                           items=[item] if item else [])
            cid = je.open_inquiry(conn, did, "", opened_by=pid, minute=M)["case_id"]
            if ask:
                je.note_asked(conn, cid, doer)      # the lord asked him: he is in the inquiry circle
            return did, cid

        def day(d):
            """One day's pass as the cursor-guarded daily runs it: the cursor is set to the day before."""
            st = fe._load_state(conn)
            st["cover_up"] = {"cursor_day": d - 1}
            fe._save_state(conn, st)
            return cover_up.daily(conn, d)

        loc("cv_st", "Test Range", "Structure", fort)
        for i, n in (("cv_hall", "Hall"), ("cv_cellar", "Cellar & Storeroom"), ("cv_chd", "Chamber"),
                     ("cv_chw", "Chamber"), ("cv_scene", "Counting Room")):
            loc(i, n, "Room", "cv_st")
        for c in ("cv_d", "cv_w", "cv_x", "cv_d2", "cv_x2", "cv_d3", "cv_x3", "cv_d4", "cv_x4", "cv_dn", "cv_xn",
                  "cv_dq", "cv_xq", "cv_dr", "cv_xr"):
            char(c)
        edge("MARRIED_TO", "cv_d", "cv_w")
        edge("OPINION_OF", "cv_w", "cv_d", 80)
        for c, r in (("cv_d", "cv_chd"), ("cv_w", "cv_chw")):
            conn.execute("MATCH (a:Character {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:SLEEPS_AT]->(b)",
                         {"a": c, "b": r})
        probe_fixtures.create_full(conn, "ItemNode", {"id": "cv_cup", "name": "a silver cup", "value": 5,
                                                      "bonus": "", "blob": "{}"})
        conn.execute("MATCH (a:Character {id: 'cv_d'}), (i:ItemNode {id: 'cv_cup'}) CREATE (a)-[:OWNS_ITEM]->(i)")
        conn.execute("MATCH (a:Character {id: 'cv_d'}), (b:LocationNode {id: 'cv_chd'}) CREATE (a)-[:LOCATED_IN]->(b)")
        conn.execute("MATCH (i:ItemNode {id: 'cv_cup'}), (b:LocationNode {id: 'cv_chd'}) CREATE (i)-[:ITEM_AT]->(b)")

        print("\n1. knowing")
        did, cid = make_case("a", "cv_d", "cv_x", "cv_scene", county, ask=False, item="cv_cup")
        check("the player's county is read", county in rumours._player_counties(conn))
        cover_up._h01 = lambda k: 0.0       # every roll a win (and the lowest keyed pick)
        n0 = day(D)
        check("a doer who does not know his case is open does nothing",
              n0 == 0 and not hush("cv_x", did)[0] and not (je.case_of(conn, cid)["detail_obj"].get("cover_done")))
        je.note_asked(conn, cid, "cv_d")
        check("asked by the lord, he knows", cover_up.knows_open(conn, je.case_of(conn, cid), "cv_d", did))

        print("\n2. the hush")
        before = total()
        n1 = day(D)
        check("he hushes the witness who saw him", n1 == 1 and hush("cv_x", did)[0] == "cv_d"
              and hush("cv_x", did)[1] in ("threatened", "paid", "asked"), str(hush("cv_x", did)))
        check("paid moves real coin and the purses still balance",
              hush("cv_x", did)[1] != "paid" or (gold("cv_d") < 500 and gold("cv_x") > 500 and total() == before),
              f"{gold('cv_d')} {gold('cv_x')} {before} {total()}")
        check("a suborned deed records it (for:hush)",
              bool(rows("MATCH (d:Deed {kind: 'suborned'}) WHERE d.facts CONTAINS 'for:hush' AND d.ref_id = $r "
                        "RETURN d.id", {"r": did})))
        check("the doer's day is recorded in cover_done",
              je.case_of(conn, cid)["detail_obj"].get("cover_done", {}).get("cv_d") == D)
        # a failed hush
        did2, cid2 = make_case("b", "cv_d2", "cv_x2", "cv_scene", county)
        op0 = opinion("cv_x2", "cv_d2") or 0
        cover_up._h01 = lambda k: 0.9999     # every roll a loss
        n2 = day(D)
        check("a failed hush is taken, not held", n2 == 1 and hush("cv_x2", did2)[1] == "", str(hush("cv_x2", did2)))
        subs = rows("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {kind: 'suborned'}) WHERE d.ref_id = $r "
                    "AND d.facts CONTAINS 'refused' RETURN c.id, k.via ORDER BY c.id", {"r": did2})
        check("the witness holds the refused suborned deed as a witness (he may report it)",
              ["cv_x2", "saw"] in [list(s) for s in subs], str(subs))
        check("the failed hush cost the doer his regard", 10 <= op0 - (opinion("cv_x2", "cv_d2") or 0) < 20,
              f"{op0} -> {opinion('cv_x2', 'cv_d2')}")

        print("\n3. the thing hidden")
        cover_up._h01 = lambda k: 0.0
        day(D + 8)         # cv_d's week is up and the witness is hushed: the cup goes
        at = [r[0] for r in rows("MATCH (i:ItemNode {id: 'cv_cup'})-[:ITEM_AT]->(l:LocationNode) RETURN l.id")]
        check("the cup lies in a hiding room of the keep, not his chamber", at == ["cv_cellar"], str(at))
        blob = rows("MATCH (i:ItemNode {id: 'cv_cup'}) RETURN i.blob")[0][0]
        check("the blob says who hid it and when", '"hidden_by": "cv_d"' in blob and '"hidden_day"' in blob, blob)
        check("a hidden thing has no owner to name (OWNS_ITEM gone)", not rows(
            "MATCH (:Character)-[:OWNS_ITEM]->(i:ItemNode {id: 'cv_cup'}) RETURN 1"))
        check("the lord may search a cellar of his keep (can_search_room)",
              search.authority(conn, pid, "cv_cellar", "cv_cellar")[0])
        check("the hiding room's finding names no owner",
              [e["owner"] for e in search.search_room(conn, pid, "cv_cellar")["items"] if e["id"] == "cv_cup"] == [""])
        check("a search of his chamber no longer finds it",
              "cv_cup" not in [e["id"] for e in search.search_room(conn, pid, "cv_chd")["items"]])
        check("a search of the hiding room does",
              "cv_cup" in [e["id"] for e in search.search_room(conn, pid, "cv_cellar")["items"]])

        print("\n4. the alibi")
        cover_up._h01 = lambda k: 0.9999
        day(D + 16)        # his wife is asked and refuses
        c4 = je.case_of(conn, cid)
        check("a refusal records nothing but a regard cost", not c4["detail_obj"].get("cover")
              and (opinion("cv_d", "cv_w") or 0) <= -5)
        cover_up._h01 = lambda k: 0.0
        day(D + 24)
        c4 = je.case_of(conn, cid)
        cov = c4["detail_obj"].get("cover") or []
        check("an accepted alibi writes structured entries for both souls",
              {(e.get("by"), e.get("topic"), e.get("claim")) for e in cov}
              == {("cv_d", "whereabouts", "elsewhere"), ("cv_d", "who_with", "with"),
                  ("cv_w", "whereabouts", "elsewhere"), ("cv_w", "who_with", "with")},
              str(cov))
        check("a suborned deed records it (for:alibi)",
              bool(rows("MATCH (d:Deed {kind: 'suborned'}) WHERE d.facts CONTAINS 'for:alibi' AND d.ref_id = $r "
                        "RETURN d.id", {"r": did})))
        md = testimony.menu(conn, "cv_d", c4, "whereabouts")
        mw = testimony.menu(conn, "cv_w", c4, "who_with")
        check("the doer is offered a plain `elsewhere`, the wife a plain `with` naming him",
              any(o["kind"] == "elsewhere" and o["id"].startswith("cover") for o in md)
              and any(o["kind"] == "with" and o["refs"].get("who") == ["cv_d"] for o in mw), f"{md} {mw}")
        check("the cover option carries no place ref (the record cannot tell it from an honest claim)",
              all(not o["refs"] for o in md if o["kind"] == "elsewhere"))
        check("was_lie is true for both",
              case_board.was_lie(conn, "cv_d", c4, "whereabouts", "elsewhere")
              and case_board.was_lie(conn, "cv_w", c4, "who_with", "with"))
        tr = case_trail.trail_of(conn, did)
        cr = {"deed_id": did, "crime": c4["crime"], "minted": c4["minted_minute"], "accused": c4["accused_id"],
              "accuser": c4["accuser_id"], "det": c4["detail_obj"], "id": cid}
        lines = {c: case_trail._case_lines(conn, c, cr, tr, M + 5000, deeds.viewer_namer(conn, c), ([], ""))
                 for c in ("cv_d", "cv_w")}
        check("the doer's block carries the agreed alibi", any("agreed" in ln or "has agreed" in ln
                                                                for ln in lines["cv_d"]), str(lines["cv_d"]))
        check("the accomplice's block carries the alibi he agreed to give",
              any("agreed to say" in ln and "It is not true" in ln for ln in lines["cv_w"]), str(lines["cv_w"]))

        # (1) a BROKEN alibi is gone; (2) the accomplice is confronted by the presence of his companion
        mw2 = testimony.menu(conn, "cv_w", c4, "whereabouts")
        check("the accomplice is offered a whereabouts cover too (his menu matches his alibi line)",
              any(o["kind"] == "elsewhere" and o["id"].startswith("cover") for o in mw2), str(mw2))
        ev_p = case_board._ev_norm("f", "present", pid, ["cv_d"])
        check("the lord's `present` finding gainsays the accomplice's `with` (the companion was at the scene)",
              case_board.contradicts(conn, c4, "cv_w", "who_with", "with", ["who:cv_d"], ev_p))
        real_cracked = case_board.cracked
        case_board.cracked = lambda conn_, c_, case_id_, topic_: True
        try:
            mwc = testimony.menu(conn, "cv_w", c4, "who_with")
            mdc = testimony.menu(conn, "cv_d", c4, "whereabouts")
            lines_c = case_trail._case_lines(conn, "cv_w", cr, tr, M + 5000, deeds.viewer_namer(conn, "cv_w"), ([], ""))
        finally:
            case_board.cracked = real_cracked
        check("a cracked accomplice has no cover option left", not any(o["id"].startswith("cover") for o in mwc), str(mwc))
        check("a cracked doer keeps only the truth: no cover, a confession",
              not any(o["id"].startswith("cover") for o in mdc) and any(o["kind"] == "confess" for o in mdc), str(mdc))
        check("a cracked soul is shown no alibi line", not any("You have agreed to say" in ln for ln in lines_c),
              str(lines_c))

        print("\n5. the budget")
        cover_up._h01 = lambda k: 0.0
        for tag, d_, x_ in (("c", "cv_d3", "cv_x3"), ("d", "cv_d4", "cv_x4"), ("e", "cv_dq", "cv_xq"),
                              ("f", "cv_dr", "cv_xr")):
            make_case(tag, d_, x_, "cv_scene", county)
        base = len(rows("MATCH (d:Deed {kind: 'suborned'}) WHERE d.ref_id STARTS WITH 'deed_cv_' RETURN d.id"))
        # cv_d2 (failed D) is within its week at D+3; four fresh doers wait: exactly three act
        n3 = day(D + 30)
        check("the day's cap is three actions world-wide", n3 == cover_up.MAX_PER_DAY, str(n3))
        check("cv_d (acted at D + 24) did not act again at D + 30",
              je.case_of(conn, cid)["detail_obj"]["cover_done"]["cv_d"] == D + 24)
        check("a second pass of the same day does nothing (the cursor holds)", cover_up.daily(conn, D + 30) == 0)
        st = fe._load_state(conn)
        st["cover_up"] = {"cursor_day": D + 29, "day": D + 30, "done": 3}      # the cursor lost, the day's count kept
        fe._save_state(conn, st)
        check("a replay never exceeds the day's cap", cover_up.daily(conn, D + 30) == 0)
        day(D + 31)
        check("the fourth doer gets his turn the next day",
              len(rows("MATCH (d:Deed {kind: 'suborned'}) WHERE d.ref_id STARTS WITH 'deed_cv_' RETURN d.id")) > base)

        print("\n6. an NPC county")
        did_n, cid_n = make_case("n", "cv_dn", "cv_xn", "cv_scene", "cv_npc_county")
        cover_up._h01 = lambda k: 0.0
        day(D + 60)
        check("a case in a county that is not the player's is untouched",
              not any(hush("cv_xn", did_n)) and not je.case_of(conn, cid_n)["detail_obj"].get("cover_done"))

        print("\n7. review fixes")
        # a witness who refused this doer is never re-approached
        op1 = opinion("cv_x2", "cv_d2")
        cover_up._h01 = lambda k: 0.9999
        day(D + 40)
        check("a refuser is not re-approached (no second regard cost)", opinion("cv_x2", "cv_d2") == op1,
              f"{op1} -> {opinion('cv_x2', 'cv_d2')}")
        # a rich man's coin sits in his strongbox: it pays the hush, and coin is conserved
        for c in ("cv_dbx", "cv_xbx"):
            char(c)
        conn.execute("MATCH (c:Character {id: 'cv_dbx'}) SET c.gold = 0")
        probe_fixtures.create_full(conn, "ItemNode", {
            "id": "box_cv_dbx", "name": "A strongbox", "value": 0, "bonus": "strongbox",
            "blob": '{"kind": "%s", "owner": "cv_dbx", "coin": 400, "unsellable": true}' % strongbox.BOX_KIND})
        make_case("bx", "cv_dbx", "cv_xbx", "cv_scene", county)
        before = total() + 400
        cover_up._h01 = lambda k: 0.0
        day(D + 50)
        paid_how = hush("cv_xbx", "deed_cv_bx")
        box_now = int((strongbox.read_box(conn, "cv_dbx") or {}).get("coin") or 0)
        check("the strongbox coin pays the hush and the coin is conserved",
              paid_how[1:] == ("paid",) and box_now < 400 and gold("cv_xbx") > 500 and total() + box_now == before,
              f"{paid_how} box={box_now} xbx={gold('cv_xbx')}")
        # accomplices are vetted: a child, and a witness of the deed, are never asked
        from db import drama_engine as de
        for c in ("cv_da", "cv_ac", "cv_dd", "cv_aw"):
            char(c)
        conn.execute("MATCH (c:Character {id: 'cv_ac'}) SET c.dob = $d", {"d": de.date_of_abs(M)})
        edge("MARRIED_TO", "cv_da", "cv_ac")
        edge("OPINION_OF", "cv_ac", "cv_da", 80)
        edge("MARRIED_TO", "cv_dd", "cv_aw")
        edge("OPINION_OF", "cv_aw", "cv_dd", 80)
        did_c, cid_c = make_case("ch", "cv_da", "", "cv_scene", county)
        did_w, cid_w = make_case("wi", "cv_dd", "cv_aw", "cv_scene", county)
        cover_up._h01 = lambda k: 0.0
        day(D + 60)
        day(D + 70)
        check("a child is never an accomplice",
              not (je.case_of(conn, cid_c)["detail_obj"].get("cover")))
        check("a witness of the deed is never an accomplice",
              not (je.case_of(conn, cid_w)["detail_obj"].get("cover")))
    finally:
        cover_up._h01 = real_h01
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
