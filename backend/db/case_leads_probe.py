"""
case_leads_probe.py - cases C5b: asking what a soul knows of a matter, and a councillor urging a
course (db/justice_engine.note_asked, cases_api.known_cases, db/deed_menu ask_matter / propose_lead).

Runs on a COPY of the world (never the live file); synthetic fixtures, any world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_leads_probe

  A. ask_matter: the asked soul joins detail.asked (deduped, capped, the detail small), and
     case_block then shows him the matter he was told nothing of before; INQUIRY_KEEP keeps it
  B. GET /api/cases/known's list: a case the lord opened is listed, one he was never told of is not
  C. the deed menu: ask_matter names the matter; turn_schema(formal) carries propose_lead only with
     two or more courses, and never outside a formal sitting
  D. lead_offer: a valid course id becomes the chip (spec + matter_id), an invalid one is dropped
"""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import deeds, case_trail as ct, justice_engine as je, deed_menu as dm  # noqa: E402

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


def char(conn, cid, roles=()):
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: 0, roles: $r, council_of: '', "
        "visible_traits: [], hidden_traits: [], stewardship: 10, is_noble: false})",
        {"id": cid, "r": list(roles)})


def main():
    print("=== case leads probe (cases C5b) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        import cases_api
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        for c in ("cl_thief", "cl_wit", "cl_other", "cl_vic"):
            char(conn, c)
        char(conn, "cl_lord", ("Player",))

        def make_case(tag, opener, minute):
            did = deeds.record(conn, "embezzlement", "cl_thief", victim_id="cl_vic", fort_id="",
                               minute=minute, origin="opening", ref_id=f"cl_{tag}",
                               facts=["pence:500"], deed_id=f"deed_cl_{tag}")
            ct.lay(conn, did, "steward_skim", place="cl_room", minute=minute, present=["cl_thief"],
                   keep=["cl_thief"])
            deeds.learn(conn, "cl_thief", did, "did", minute, queue=False)
            return je.open_inquiry(conn, did, opened_by=opener, minute=minute + 500)["case_id"]

        case_a = make_case("a", "cl_lord", 399000)
        case_b = make_case("b", "cl_other", 399100)
        je._told_armed[id(conn)] = True      # the told-before-tried rule is on in this world

        print("\nA. ask_matter: the asked soul joins the case's circle")
        check("a soul with no part holds nothing of the covert inquiry", ct.case_block(conn, "cl_wit") == "")
        check("note_asked reports he is on the list", je.note_asked(conn, case_a, "cl_wit"))
        check("his case block now shows him the matter",
              ct.case_block(conn, "cl_wit").startswith("MATTERS UNDER INQUIRY"))
        check("the lord's own ask of nobody known is refused (no case, no soul)",
              not je.note_asked(conn, "no_such_case", "cl_wit") and not je.note_asked(conn, case_a, ""))
        for i in range(20):
            je.note_asked(conn, case_a, f"cl_soul_{i}")
        je.note_asked(conn, case_a, "cl_soul_19")
        case = je.case_of(conn, case_a)
        asked = case["detail_obj"].get("asked") or []
        check("asked is capped and deduped, newest last",
              len(asked) == je.ASKED_CAP and len(set(asked)) == len(asked) and asked[-1] == "cl_soul_19",
              str(asked))
        check("the detail stays under the wedge line", len(case["detail"].encode("utf-8")) <= je.DETAIL_MAX_BYTES)
        check("an inquiry keeps `asked` through a withdrawn charge", "asked" in je.INQUIRY_KEEP)

        print("\nB. the cases the lord knows of")
        known = cases_api.known_cases(conn, "cl_lord")
        check("the case he opened is listed, with its words and state",
              any(k["case_id"] == case_a and k["label"] and k["state"] == "inquiry" for k in known), str(known))
        check("a case he was never told of is not", not any(k["case_id"] == case_b for k in known), str(known))

        print("\nC. the deed menu and its schema")
        chars = []
        for cid in ("cl_wit", "cl_lord"):
            r = conn.execute("MATCH (c:Character {id: $i}) RETURN c.id, c.name, c.roles", {"i": cid}).get_next()
            chars.append({"id": r[0], "name": r[1], "roles": r[2], "gold": 0})
        sess = types.SimpleNamespace(members={"cl_lord", "cl_wit"})

        def menu_for(**kw):
            return dm.build_deed_menu(conn, chars[0], chars, sess, locations={}, now_min=400000,
                                      room_id="cl_room", **kw)

        menu = menu_for(ask_matter=case_a, lead_choice_ids=("inquire_steward", "close_inquiry"),
                        formal_council=True)
        check("ask_matter carries the matter's words", bool(menu.get("ask_matter")), str(menu.get("ask_matter")))
        check("no ask_matter on a plain menu", not menu_for().get("ask_matter"))
        props = dm.turn_schema(menu, formal=True)["properties"]
        enum = [x for x in props.get("propose_lead", {}).get("anyOf", []) if x.get("type") == "string"]
        check("formal schema carries propose_lead with exactly the offered ids",
              bool(enum) and enum[0]["enum"] == ["inquire_steward", "close_inquiry"], str(props.get("propose_lead")))
        one = menu_for(lead_choice_ids=("only",), formal_council=True)
        check("one course is no choice to urge: no propose_lead",
              "propose_lead" not in dm.turn_schema(one, formal=True)["properties"])
        off = menu_for(lead_choice_ids=("a", "b"))
        check("outside a formal sitting: no propose_lead",
              "propose_lead" not in dm.turn_schema(off, formal=False)["properties"])

        print("\nD. a councillor's proposal becomes the lord's chip")
        ctx = {"matter_id": f"case:{case_a}",
               "matter_choices": [{"id": "a", "label": "Have A look into it",
                                   "spec": {"kind": "inquire", "args": {"case_id": case_a}}},
                                  {"id": "b", "label": "Close: no fault found",
                                   "spec": {"kind": "close_inquiry", "args": {"case_id": case_a}}}]}
        lo = dm.lead_offer("a", ctx, "cl_wit", "Wit")
        check("a valid course id yields the offer with its spec and matter id",
              bool(lo) and lo["spec"]["kind"] == "inquire" and lo["matter_id"] == f"case:{case_a}"
              and lo["by"] == "cl_wit" and lo["choice_id"] == "a" and lo["label"], str(lo))
        check("an id not among the courses is dropped",
              dm.lead_offer("zzz", ctx, "cl_wit", "Wit") is None and dm.lead_offer(None, ctx, "x", "y") is None
              and dm.lead_offer("a", {"matter_choices": []}, "x", "y") is None)

        print("\nE. a crime against the lord, and who may see which matter (diff review)")
        did_v = deeds.record(conn, "embezzlement", "cl_thief", victim_id="cl_lord", fort_id="",
                             minute=399200, origin="opening", ref_id="cl_v", facts=["pence:500"],
                             deed_id="deed_cl_v")
        deeds.learn(conn, "cl_wit", did_v, "saw", 399200, queue=False)
        case_v = je.open_inquiry(conn, did_v, opened_by="cl_other", minute=399700)["case_id"]
        # a private crime is told only between friends who know each other (word_spread.tell_odds)
        conn.execute("MATCH (a:Character {id: 'cl_wit'}), (b:Character {id: 'cl_lord'}) "
                     "CREATE (a)-[:HAS_MET]->(b), (a)-[:IS_FRIEND]->(b)")
        mv = menu_for(ask_matter=case_v)
        check("asked of a crime against HIM, the witness may tell it (the victim is not skipped)",
              any(d["id"] == did_v for d in mv.get("tellable_deeds") or []), str(mv.get("tellable_deeds")))
        deeds.learn(conn, "cl_lord", did_v, "saw_unknown", 399200, queue=False)
        mv2 = menu_for(ask_matter=case_v)
        check("he holds it only as an unknown-doer: still tellable (it is the name he asks)",
              any(d["id"] == did_v for d in mv2.get("tellable_deeds") or []), str(mv2.get("tellable_deeds")))
        chars_none = [dict(chars[0], id="cl_other", name="cl_other"), chars[1]]
        mn = dm.build_deed_menu(conn, chars_none[0], chars_none, sess, locations={}, now_min=400000,
                                room_id="cl_room", ask_matter=case_v)
        check("a soul with nothing tellable still gets the ask line",
              not mn.get("tellable_deeds") and bool(dm.menu_prompt_lines(mn).get("tellable")))
        sess_g = types.SimpleNamespace(members={"cl_lord", "cl_wit"}, owed_addressee={"cid": "cl_other"})
        mg = dm.build_deed_menu(conn, chars[0], chars, sess_g, locations={}, now_min=400000,
                                room_id="cl_room", ask_matter=case_v)
        check("asked of another soul at the table: not this one's ask", not mg.get("ask_matter"))
        deeds.learn(conn, "cl_lord", deeds.record(
            conn, "embezzlement", "cl_lord", victim_id="cl_vic", fort_id="", minute=399300,
            origin="opening", ref_id="cl_d", facts=["pence:500"], deed_id="deed_cl_d"),
            "did", 399300, queue=False)
        case_d = je.open_inquiry(conn, "deed_cl_d", opened_by="cl_other", minute=399800)["case_id"]
        check("a covert inquiry into the lord's OWN deed is not in his picker",
              not any(k["case_id"] == case_d for k in cases_api.known_cases(conn, "cl_lord")))
        check("an inquiry the soul was asked about reaches a charged case's block too",
              je.note_asked(conn, case_d, "cl_wit") and "cl_wit" in ct._inquiry_circle(
                  je.case_of(conn, case_d)["detail_obj"]))
        check("lead_open: no council sitting, no urging", not dm.lead_open("cl_wit", 3))
    finally:
        try:
            conn.close()
        except Exception:
            pass
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
