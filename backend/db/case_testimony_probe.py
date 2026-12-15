"""
case_testimony_probe.py - cases C5c: testimony (db/testimony.py, plan section 10g).

Runs on a COPY of the world (never the live file), synthetic fixtures only (any world):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_testimony_probe

  A. topics: a chest case with a record offers all five (labels exactly the UI's); a trail with no
     chest and no record offers neither keys nor the_record
  B. an honest witness on the roster: whereabouts = [at, deny, refuse]; a witness off the roster =
     [elsewhere, refuse]; what_saw from a 'saw' edge = [saw, refuse], nothing held = [dont_know, refuse]
  C. a doer (a real INVOLVED_IN actor): [dont_know, deny, refuse, confess], his prepared covers
     (detail.cover keyed to him) lead the list; NO ORACLE: dont_know is open to the doer and the hushed
     too, deny to EVERY soul (no oracle); the public topics (keys, the roll) keep his true holds
  D. a hushed holder: holds + dont_know + refuse (a hush that lapsed is honest again)
  H. C5c review: a saw_unknown option carries a descriptor and never the doer's cid; who_with leaves
     the doers out unless he SAW them; keys / the_record follow case_trail's gates; whereabouts needs
     a live roster; a testified deed renders its claim (stranger stays a stranger)
  E. the prompt block: DYN_TESTIFY_HEADER + one line per option + a tell line for the doer and the
     hushed (never for the honest); the tell is deterministic
  F. the turn schema puts `testify` BEFORE `speech`, exactly the offered ids; none for a plain ask
  G. an id not offered is dropped (pick_option -> None); an offered one is recorded as a `testified`
     deed: actor the witness, subject the accused, ref_id the case, facts topic/claim/refs, held by the
     lord and the ear via 'saw', not a crime; the payload has the contract's shape
"""
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import dialogue_dynamic_ext as ddx  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import deeds, case_trail as ct, justice_engine as je  # noqa: E402
from db import deed_menu as dm, testimony as ty  # noqa: E402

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


def char(conn, cid, roles=(), traits=()):
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: 0, roles: $r, council_of: '', "
        "visible_traits: $t, hidden_traits: [], stewardship: 10, is_noble: false, is_dead: false})",
        {"id": cid, "r": list(roles), "t": list(traits)})


def ids(opts):
    return [o["id"] for o in opts]


def main():
    print("=== case testimony probe (cases C5c) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        char(conn, "tt_lord", ["Player"])
        for c in ("tt_away", "tt_doer", "tt_hush", "tt_lapsed", "tt_vic", "tt_ear", "tt_dark"):
            char(conn, c)
        char(conn, "tt_wit", ["Steward"])     # a roll reader (case_trail._OFFICE_ROLL_READERS)
        did = deeds.record(conn, "embezzlement", "tt_doer", victim_id="tt_vic", minute=399000,
                           origin="opening", ref_id="tt_skim", facts=["pence:500"],
                           deed_id="deed_tt_a", crime_key="embezzlement")
        ct.lay(conn, did, "steward_skim", place="tt_fort", room="tt_room", minute=399000,
               present=["tt_doer", "tt_wit", "tt_hush", "tt_lapsed", "tt_dark"], keep=["tt_doer"],
               means={"kind": "chest", "id": "chest_tt", "holders": ["tt_doer"],
                      "office_holders": ["tt_wit"]},
               record={"mode": "short_render", "entered": 1700, "real": 2000, "short": 300,
                       "known_by": ["tt_wit"]}, witnesses=[("tt_wit", "saw")])
        deeds.learn(conn, "tt_hush", did, "saw", 399000, queue=False)
        deeds.learn(conn, "tt_lapsed", did, "saw", 399000, queue=False)
        deeds.learn(conn, "tt_dark", did, "saw_unknown", 399000, queue=False)
        conn.execute("MATCH (c:Character {id: 'tt_hush'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET r.hushed_by = 'tt_doer', r.hush_day = 1, r.hush_how = 'threatened'", {"d": did})
        conn.execute("MATCH (c:Character {id: 'tt_lapsed'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET r.hushed_by = 'tt_doer', r.hush_day = 1, r.hush_how = 'lapsed'", {"d": did})
        cid = je.open_inquiry(conn, did, opened_by="tt_lord", minute=399500)["case_id"]
        case = je.case_of(conn, cid)

        print("\nA. topics")
        tp = ty.topics_for(conn, case)
        check("all five, in order", [t["id"] for t in tp] ==
              ["what_saw", "whereabouts", "who_with", "keys", "the_record"], str(tp))
        check("labels exactly the UI's", [t["label"] for t in tp] == [
            "What did you see?", "Where were you at that hour?", "Who was with you then?",
            "Who holds the keys?", "What does the roll say?"])
        did2 = deeds.record(conn, "cutpurse", "tt_doer", victim_id="tt_vic", minute=399100,
                            origin="opening", ref_id="tt_cut", deed_id="deed_tt_b")
        ct.lay(conn, did2, "cutpurse", place="tt_fort", present=["tt_doer", "tt_wit"], keep=["tt_doer"])
        cid2 = je.open_inquiry(conn, did2, opened_by="tt_lord", minute=399600)["case_id"]
        t2 = [t["id"] for t in ty.topics_for(conn, je.case_of(conn, cid2))]
        check("no chest, no record: no keys, no the_record", "keys" not in t2 and "the_record" not in t2
              and "whereabouts" in t2, str(t2))

        print("\nB. an honest witness")
        check("on the roster: whereabouts = [at, refuse]",
              ids(ty.menu(conn, "tt_wit", case, "whereabouts")) == ["at", "deny", "refuse"])
        check("off the roster: [elsewhere, refuse]",
              ids(ty.menu(conn, "tt_away", case, "whereabouts")) == ["elsewhere", "deny", "refuse"])
        check("what_saw from a 'saw' edge = [saw, refuse]",
              ids(ty.menu(conn, "tt_wit", case, "what_saw")) == ["saw", "deny", "refuse"])
        check("holding nothing: [dont_know, refuse]",
              ids(ty.menu(conn, "tt_away", case, "what_saw")) == ["dont_know", "deny", "refuse"])
        check("the roll he knows: [record, refuse]",
              ids(ty.menu(conn, "tt_wit", case, "the_record")) == ["record", "deny", "refuse"])
        check("a doer is never offered a hold",
              "at" not in ids(ty.menu(conn, "tt_doer", case, "whereabouts")))
        check("keys: the office holder holds them, a scullion does not know",
              ids(ty.menu(conn, "tt_wit", case, "keys")) == ["keys", "deny", "refuse"]
              and ids(ty.menu(conn, "tt_hush", case, "keys")) == ["dont_know", "deny", "refuse"]
              and ids(ty.menu(conn, "tt_away", case, "keys")) == ["dont_know", "deny", "refuse"])
        check("the roll: only a reader who knows it (tt_hush is no clerk)",
              ids(ty.menu(conn, "tt_hush", case, "the_record")) == ["dont_know", "deny", "refuse"])

        print("\nC. the doer and his covers")
        check("doer = [dont_know, deny, refuse, confess]",
              ids(ty.menu(conn, "tt_doer", case, "whereabouts")) == ["dont_know", "deny", "refuse", "confess"])
        ca = dict(case, accused_id="tt_away")
        check("NO ORACLE: deny is offered to every soul, accused or not",
              ids(ty.menu(conn, "tt_away", ca, "what_saw")) == ["dont_know", "deny", "refuse"]
              and ids(ty.menu(conn, "tt_away", case, "what_saw")) == ["dont_know", "deny", "refuse"]
              and "deny" in ids(ty.menu(conn, "tt_hush", case, "what_saw")))
        check("NO ORACLE: doer, hushed and honest all share dont_know on what_saw",
              all("dont_know" in ids(ty.menu(conn, c, case, "what_saw")) for c in ("tt_doer", "tt_hush", "tt_away")))
        check("the doer keeps public holds on the roll (a roll he did not clerk: none)",
              ids(ty.menu(conn, "tt_doer", case, "the_record")) == ["dont_know", "deny", "refuse", "confess"])
        det = dict(case.get("detail_obj") or {})
        det["cover"] = [{"by": "tt_doer", "topic": "whereabouts", "story": "I was abed with a fever"},
                        {"by": "tt_wit", "story": "not his"}]
        je._set_case(conn, cid, detail=json.dumps(det))
        case = je.case_of(conn, cid)
        mo = ty.menu(conn, "tt_doer", case, "whereabouts")
        check("covers lead, keyed to him only", ids(mo) == ["cover1", "dont_know", "deny", "refuse", "confess"]
              and mo[0]["refs"].get("story") == "I was abed with a fever", str(mo))
        check("a cover for another topic is not offered",
              ids(ty.menu(conn, "tt_doer", case, "what_saw")) == ["dont_know", "deny", "refuse", "confess"])

        print("\nD. the hushed holder")
        mh = ty.menu(conn, "tt_hush", case, "whereabouts")
        check("holds + dont_know + deny + refuse (deny is open to all)", ids(mh) == ["at", "dont_know", "deny", "refuse"],
              str(ids(mh)))
        check("a lapsed hush is honest again",
              ids(ty.menu(conn, "tt_lapsed", case, "whereabouts")) == ["at", "deny", "refuse"])

        print("\nE. the prompt block")
        bd = ty.block(conn, "tt_doer", case, "whereabouts", mo, "tt_lord")
        check("header names the topic and the matter", bd.startswith("YOUR TESTIMONY - the lord asks where you were"),
              bd[:80])
        check("one bracketed line per option", all(f"- [{i}] " in bd for i in ids(mo)))
        check("a doer gets a tell line",
              ddx.DYN_TESTIFY_TELL_WELL in bd or ddx.DYN_TESTIFY_TELL_POORLY in bd)
        bw = ty.block(conn, "tt_dark", case, "whereabouts", ty.menu(conn, "tt_dark", case, "whereabouts"), "tt_lord")
        check("an honest witness gets none", "Should you lie" not in bw, bw)
        bacc = ty.block(conn, "tt_away", ca, "what_saw", ty.menu(conn, "tt_away", ca, "what_saw"), "tt_lord")
        check("the honest accused sees deny but no tell line (never read off deny)",
              "[deny]" in bacc and "Should you lie" not in bacc, bacc)
        check("the tell is deterministic", ty.block(conn, "tt_doer", case, "whereabouts", mo, "tt_lord") == bd)
        check("the hushed get a tell line", "Should you lie" in ty.block(conn, "tt_hush", case, "whereabouts", mh, "tt_lord"))

        print("\nF. the schema")
        chars = [{"id": c, "name": c, "roles": ["Player"] if c == "tt_lord" else [], "gold": 0}
                 for c in ("tt_doer", "tt_lord")]
        sess = types.SimpleNamespace(members={"tt_doer", "tt_lord"})
        menu = dm.build_deed_menu(conn, chars[0], chars, sess, locations={}, now_min=400000,
                                  room_id="tt_room", ask_matter=cid, ask_topic="whereabouts")
        props = list(dm.turn_schema(menu)["properties"])
        check("testify sits BEFORE speech", "testify" in props and props.index("testify") < props.index("speech"),
              str(props))
        enum = dm.turn_schema(menu)["properties"]["testify"]
        offered = [v for v in json.dumps(enum).replace('"', " ").replace(",", " ").replace("[", " ")
                   .replace("]", " ").replace("{", " ").replace("}", " ").split()
                   if v in ("deny", "refuse", "confess", "cover1", "dont_know", "at", "elsewhere")]
        check("its enum holds exactly the offered ids", sorted(offered) ==
              sorted(["deny", "refuse", "confess", "cover1", "dont_know"]), json.dumps(enum))
        check("testify is NOT nullable (refuse is always an option)", "null" not in json.dumps(enum), json.dumps(enum))
        check("menu ids match the options", ty.schema_ids(menu) == tuple(ids(mo)), str(ty.schema_ids(menu)))
        plain = dm.build_deed_menu(conn, chars[0], chars, sess, locations={}, now_min=400000,
                                   room_id="tt_room", ask_matter=cid)
        check("a plain ask (general) has no testify field",
              "testify" not in dm.turn_schema(plain)["properties"] and not plain.get("testimony"))
        tl = dm.menu_prompt_lines(menu)["tellable"]
        check("the block rides the prompt's tellable lines", "YOUR TESTIMONY" in tl)
        check("a topic ask omits the general ask line and unlocks no tell",
              ddx.fill(ddx.DYN_MENU_ASK_MATTER, matter=menu["ask_matter"]) not in tl
              and not menu.get("tellable_deeds"), tl)

        print("\nG. dropped and recorded")
        blk = menu["testimony"]
        check("an id not offered is dropped", ty.pick_option(blk, "at") is None
              and ty.pick_option(blk, "nonsense") is None and ty.pick_option(blk, "") is None)
        opt = ty.pick_option(blk, "deny")
        check("an offered id resolves", opt is not None and opt["kind"] == "deny")
        dd = ty.record(conn, "tt_doer", case, "whereabouts", opt, ears={"tt_lord", "tt_ear"})
        d = deeds.get(conn, dd) if dd else None
        check("a testified deed is minted", bool(d) and d["kind"] == "testified", str(dd))
        check("ref_id the case, facts topic + claim, no crime",
              d and d["ref_id"] == cid and "topic:whereabouts" in d["facts"] and "claim:deny" in d["facts"]
              and not d["crime_key"], str(d))
        check("actor the witness", ("tt_doer", "actor") in deeds.involved(conn, dd))
        check("the lord and the ear hold it via saw",
              deeds.via_of(conn, "tt_lord", dd) == "saw" and deeds.via_of(conn, "tt_ear", dd) == "saw")
        pay = ty.payload(conn, "tt_doer", case, "whereabouts", opt, by_name="a masked man")
        check("the payload's shape", set(pay) == {"case_id", "topic", "kind", "by", "by_name", "refs_named"}
              and pay["case_id"] == cid and pay["kind"] == "deny" and pay["by"] == "tt_doer"
              and pay["by_name"] == "a masked man" and pay["refs_named"] == {}, str(pay))
        pw = ty.payload(conn, "tt_wit", case, "whereabouts", ty.menu(conn, "tt_wit", case, "whereabouts")[0])
        check("an at-claim names the place", set(pw["refs_named"]) == {"place"}, str(pw))

        print("\nH. the stranger, the roster, the render")
        sw = ty.menu(conn, "tt_dark", case, "what_saw")
        su = next((o for o in sw if o["kind"] == "saw_unknown"), None)
        check("saw_unknown carries a descriptor and NO doer cid", bool(su) and su["refs"].get("descriptor")
              and "doer" not in su["refs"] and "tt_doer" not in json.dumps(su), str(sw))
        if su:
            check("the claim and the payload never name him",
                  "tt_doer" not in ty.claim_text(conn, "tt_dark", su)
                  and "tt_doer" not in json.dumps(ty.payload(conn, "tt_dark", case, "what_saw", su)))
            sd = ty.record(conn, "tt_dark", case, "what_saw", su, ears={"tt_lord"})
            sdd = deeds.get(conn, sd)
            check("the testified deed's facts hold the descriptor, never doer:",
                  not any(str(f).startswith("doer:") for f in sdd["facts"])
                  and any(str(f).startswith("descriptor:") for f in sdd["facts"]), str(sdd["facts"]))
            line = deeds.render_known(conn, "tt_lord", sdd, "saw", 400000)
            check("render: the claim, the stranger a stranger", "someone at it" in line and "tt_doer" not in line, line)
            line_t = deeds.render_known(conn, "tt_lord", deeds.get(conn, dd), "told", 400000)
            check("render: past tense under a told lead", "denied any part" in line_t, line_t)
        check("who_with: one who did not SAW the doers is not told they were there",
              not any("tt_doer" in json.dumps(o["refs"]) for o in ty.menu(conn, "tt_dark", case, "who_with")))
        check("who_with: one who SAW them names them",
              any("tt_doer" in json.dumps(o["refs"]) for o in ty.menu(conn, "tt_wit", case, "who_with")))
        did3 = deeds.record(conn, "cutpurse", "tt_doer", victim_id="tt_vic", minute=399200,
                            origin="opening", ref_id="tt_cut2", deed_id="deed_tt_c")
        ct.lay(conn, did3, "cutpurse", place="tt_fort", room="tt_room", keep=["tt_doer"])
        cid3 = je.open_inquiry(conn, did3, opened_by="tt_lord", minute=399700)["case_id"]
        t3 = [t["id"] for t in ty.topics_for(conn, je.case_of(conn, cid3))]
        # crime-flow FR11a N1: topics come from the crime's KIND, never the hidden trail (a roster or
        # its absence would tell a true deed from a tale); a soul with nothing on a topic says dont_know
        check("topics follow the crime's kind, not the trail: a cutpurse asks the three, no keys / roll",
              t3 == ["what_saw", "whereabouts", "who_with"], str(t3))
    finally:
        pass
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
