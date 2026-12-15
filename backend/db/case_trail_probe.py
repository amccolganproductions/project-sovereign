"""
case_trail_probe.py - cases C3: the trails the crimes lay at their sites (db/case_trail.py).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_trail_probe

  A. the opening skim's cover: its keyed purse line is headed "Drawn for the household's needs",
     never "skimmed"; the trail (booked_as, the line's id, the chancellor who knows) is laid once
     and a second lay is a no-op; purse.cited_ledger_ids holds the id
  B. the monthly skim: a PLAYER title's embezzlement carries a short_render trail (real, entered,
     short, the chancellor in known_by, never the steward, the chest as means); an NPC title's
     skim lays none
  C. a housebreak's trail has the place and the bed room, and a witness is never "saw"
  D. burglary witnesses: in a keep (Fortification -> Structure -> Room) only the bed room itself
     can wake (a far sleeper and a dead one never); in an ordinary house the sibling rooms can;
     a burglary trail carries no `present` (no live roster at a past minute)
  E. the reeve's skim trail (render_ride._lay_skim_trail) and a chest-less title's trail names no room
  F. cutpurse: every eyewitness stays on an overfull roster
  G. a stolen key turned in a lock: bystanders at the lock AND inside are on the roster; a door
     crossed twice keeps its first trail
  H. pick_lock: the eyes are the picker's room, never the locked room behind the door
  I. a 6th key of a cut ring resolves to its deed through the key's stolen_deed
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
from db import finance_engine as fe  # noqa: E402
from db import finance_audit as fa  # noqa: E402
from db import deeds, case_trail as ct, purse, burglary, cutpurse  # noqa: E402
from db import key_deeds as KD, crime_actions as ca, render_ride  # noqa: E402
from db import keys as K  # noqa: E402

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


def char(conn, cid, roles=(), council_of="", gold=0, dead=False):
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: $g, roles: $r, council_of: $co, "
        "visible_traits: [], hidden_traits: [], stewardship: 10, is_noble: false, is_dead: $d})",
        {"id": cid, "r": list(roles), "co": council_of, "g": gold, "d": dead})


def node(conn, nid, ntype, blob="{}"):
    conn.execute("CREATE (n:LocationNode {id: $id, name: $id, type: $t, "
                 "blob: $b, polygon: '', footprint: '', visual_buildings: '', "
                 "visual_roads: ''})", {"id": nid, "t": ntype, "b": blob})


def edge(conn, a, rel, b, atype="Character", btype="LocationNode"):
    conn.execute(f"MATCH (x:{atype} {{id: $a}}), (y:{btype} {{id: $b}}) "
                 f"CREATE (x)-[:{rel}]->(y)", {"a": a, "b": b})


def title(conn, tid, lord):
    conn.execute("CREATE (t:TitleNode {id: $id, name: $id, tier: 'Count', gold: 10000, "
                 "military_strength: 0, succession_law: '', polygon: ''})", {"id": tid})
    edge(conn, lord, "HOLDS_TITLE", tid, "Character", "TitleNode")


def main():
    print("=== case trail probe (cases C3) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        fe.ensure_schema(conn)
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        for c, roles, co in (("ct_lord", (), ""), ("ct_chan", ("Chancellor",), "ct_lord"),
                             ("ct_stew", ("Steward",), "ct_lord"), ("ct_nlord", (), ""),
                             ("ct_nstew", ("Steward",), "ct_nlord"), ("ct_thief", (), ""),
                             ("ct_vic", (), ""), ("ct_sleeper", (), "")):
            char(conn, c, roles, co)
        title(conn, "ct_tp", "ct_lord")
        title(conn, "ct_tn", "ct_nlord")
        node(conn, "ct_fort", "Fortification")

        print("\nA. the opening skim's cover")
        key = "opening_skim_ct_stew"
        moved = purse.transfer(conn, (purse.TITLE, "ct_tp"), (purse.CHAR, "ct_stew"), 500,
                               "Drawn for the household's needs", partial=True, key=key,
                               by="ct_stew", day_ord=400000)
        led = purse.keyed_ledger_id("ct_tp", 400000, key)
        res = conn.execute("MATCH (l:LedgerNode {id: $i}) RETURN l.lines", {"i": led})
        lines = res.get_next()[0] if res.has_next() else ""
        check("the draw wrote a keyed ledger line", moved == 500 and bool(lines), str(moved))
        check("its label is the innocent heading, never 'skimmed'",
              "household" in lines and "skimmed" not in lines.lower(), lines)
        did = deeds.record(conn, "embezzlement", "ct_stew", victim_id="ct_lord", fort_id="ct_fort",
                           minute=399000, origin="opening", ref_id="treasury_ct_tp",
                           facts=["pence:500"], deed_id="deed_opening_skim_ct_stew")
        t = ct.lay(conn, did, "steward_skim", place="ct_fort", minute=399000,
                   room=fa.chest_room(conn, "ct_tp"),
                   record={"mode": "booked_as", "entered": 500, "known_by": ["ct_chan"],
                           "ledger_ids": [led] if purse.ledger_exists(conn, led) else []},
                   means=fa.chest_means(conn, "ct_tp", "ct_lord"))
        check("the trail is booked_as with the line and the chancellor",
              (t.get("record") or {}).get("mode") == "booked_as"
              and (t["record"].get("ledger_ids") or [None])[0] == led
              and t["record"].get("known_by") == ["ct_chan"], json.dumps(t))
        check("the means is the title's chest", (t.get("means") or {}).get("id") == "chest_ct_tp")
        check("no chest placed: the trail names no room (never the fort)", "room" not in t,
              json.dumps(t))
        again = ct.lay(conn, did, "steward_skim", place="elsewhere", minute=1)
        check("a second lay is a no-op", again == t and ct.trail_of(conn, did) == t)
        check("cited_ledger_ids holds the id", led in purse.cited_ledger_ids(conn))

        print("\nB. the monthly skim")
        flag = {"cid": "ct_stew", "pence": 300, "month_key": "1066-10", "real_coin": 2000}
        pid = fa.record_skim_deed(conn, {}, "ct_tp", flag, 400100, "ct_lord", "ct_fort", "",
                                  is_player=True)
        rec = ct.trail_of(conn, pid).get("record") or {}
        check("a player title's skim lays a short_render trail",
              rec.get("mode") == "short_render" and rec.get("real") == 2000
              and rec.get("entered") == 1700 and rec.get("short") == 300, json.dumps(rec))
        check("the chancellor knows, the steward is never listed",
              "ct_chan" in (rec.get("known_by") or []) and "ct_stew" not in (rec.get("known_by") or []))
        nflag = {"cid": "ct_nstew", "pence": 300, "month_key": "1066-10", "real_coin": 2000}
        nid = fa.record_skim_deed(conn, {}, "ct_tn", nflag, 400100, "ct_nlord", "ct_fort", "")
        check("an NPC title's skim lays no trail", bool(nid) and ct.trail_of(conn, nid) == {})

        print("\nC. a housebreak")
        node(conn, "ct_house", "Structure")
        node(conn, "ct_bed", "Room")
        node(conn, "ct_sib", "Room")
        edge(conn, "ct_house", "CONTAINS", "ct_bed", "LocationNode")
        edge(conn, "ct_house", "CONTAINS", "ct_sib", "LocationNode")
        edge(conn, "ct_vic", "SLEEPS_AT", "ct_bed")
        edge(conn, "ct_sleeper", "SLEEPS_AT", "ct_sib")
        hid = deeds.record(conn, "housebreak", "ct_thief", victim_id="ct_vic", county_id="",
                           minute=300, origin="overnight", deed_id="deed_ct_hb",
                           place_id="ct_house", facts=["pence:50"])
        burglary._lay_trail(conn, hid, "ct_vic", "ct_thief", "ct_house", 300, False)
        ht = ct.trail_of(conn, hid)
        check("the trail has the place and the bed room",
              ht.get("place") == "ct_house" and ht.get("room") == "ct_bed"
              and (ht.get("means") or {}).get("kind") == "forced", json.dumps(ht))
        via = [r[0] for r in fe._rows(conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                                            "RETURN k.via", {"d": hid})]
        check("no one 'saw' it in the dark", "saw" not in via, str(via))

        def hit_id(d, prefix, chance=0.12):
            for i in range(2000):
                c = f"{prefix}{i}"
                if ct.pick(d, [c], chance, cap=1) == [c]:
                    return c
            raise RuntimeError("no id rolls under the chance")

        def knows(c, d):
            return bool(fe._rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) "
                                       "RETURN c.id", {"c": c, "d": d}))

        print("\nD. burglary witnesses")
        node(conn, "ct_keepf", "Fortification")
        node(conn, "ct_keep", "Structure")
        node(conn, "ct_kbed", "Room")
        node(conn, "ct_kother", "Room")
        for a, b in (("ct_keepf", "ct_keep"), ("ct_keep", "ct_kbed"), ("ct_keep", "ct_kother")):
            conn.execute("MATCH (x:LocationNode {id: $a}), (y:LocationNode {id: $b}) "
                         "CREATE (x)-[:CONTAINS]->(y)", {"a": a, "b": b})
        char(conn, "ct_kvic", gold=100)
        edge(conn, "ct_kvic", "SLEEPS_AT", "ct_kbed")
        dk = "deed_ct_hb_keep"
        far, dead = hit_id(dk, "ct_far"), hit_id(dk, "ct_dead")
        char(conn, far)
        edge(conn, far, "SLEEPS_AT", "ct_kother")
        char(conn, dead, dead=True)
        edge(conn, dead, "SLEEPS_AT", "ct_kbed")
        deeds.record(conn, "housebreak", "ct_thief", victim_id="ct_kvic", minute=300,
                     origin="overnight", deed_id=dk, place_id="ct_keepf")
        burglary._lay_trail(conn, dk, "ct_kvic", "ct_thief", "ct_keepf", 300, False)
        kt = ct.trail_of(conn, dk)
        check("keep: a trail with no `present` roster", bool(kt) and "present" not in kt, json.dumps(kt))
        check("keep: a far sleeper who would roll under does not wake", not knows(far, dk))
        check("keep: a dead sleeper never wakes", not knows(dead, dk))
        dk2 = "deed_ct_hb_keep2"
        mate = hit_id(dk2, "ct_mate")
        char(conn, mate)
        edge(conn, mate, "SLEEPS_AT", "ct_kbed")
        deeds.record(conn, "housebreak", "ct_thief", victim_id="ct_kvic", minute=300,
                     origin="overnight", deed_id=dk2, place_id="ct_keepf")
        burglary._lay_trail(conn, dk2, "ct_kvic", "ct_thief", "ct_keepf", 300, False)
        check("keep: a sleeper in the bed room itself can wake", knows(mate, dk2))
        node(conn, "ct_hse", "Structure")
        node(conn, "ct_hbed", "Room")
        node(conn, "ct_hsib", "Room")
        for a, b in (("ct_hse", "ct_hbed"), ("ct_hse", "ct_hsib")):
            conn.execute("MATCH (x:LocationNode {id: $a}), (y:LocationNode {id: $b}) "
                         "CREATE (x)-[:CONTAINS]->(y)", {"a": a, "b": b})
        char(conn, "ct_hvic", gold=100)
        edge(conn, "ct_hvic", "SLEEPS_AT", "ct_hbed")
        dh = "deed_ct_hb_house"
        sib = hit_id(dh, "ct_sib")
        char(conn, sib)
        edge(conn, sib, "SLEEPS_AT", "ct_hsib")
        deeds.record(conn, "housebreak", "ct_thief", victim_id="ct_hvic", minute=300,
                     origin="overnight", deed_id=dh, place_id="ct_hse")
        burglary._lay_trail(conn, dh, "ct_hvic", "ct_thief", "ct_hse", 300, False)
        check("house: a sibling-room sleeper wakes (saw_unknown); no `present`",
              knows(sib, dh) and "present" not in ct.trail_of(conn, dh))

        print("\nE. the reeve's skim")
        rid = deeds.record(conn, "embezzlement", "ct_stew", victim_id="ct_lord", minute=300,
                           origin="overnight", deed_id="deed_ct_reeve", place_id="ct_fort")
        render_ride._lay_skim_trail(conn, rid, "ct_fort", {"delivered_d": 80, "share_d": 100,
                                    "robbed_d": 0, "skim_d": 20}, {"id": "ct_tp"}, 400100, 300,
                                    ["ct_chan"])
        rt = ct.trail_of(conn, rid)
        check("the reeve's skim trail: office means, short render",
              (rt.get("means") or {}).get("kind") == "office"
              and (rt.get("record") or {}).get("short") == 20, json.dumps(rt))

        print("\nF. cutpurse: the eyes stay on an overfull roster")
        node(conn, "ct_mkt", "Room")
        char(conn, "ct_cut")
        char(conn, "ct_cvic", gold=500)
        crowd = [f"ct_cw{i:02d}" for i in range(60)]
        for c in crowd:
            char(conn, c)
        loc = {c: "ct_mkt" for c in crowd + ["ct_cut", "ct_cvic"]}
        out = cutpurse.cut(conn, "ct_mkt", "ct_cut", "ct_cvic", 20, 600, 7, 1, loc, "", None)
        ctr = ct.trail_of(conn, out["deed"]) if out else {}
        check("cutpurse: every eyewitness and the thief are on the roster",
              bool(out and out["seen_by"]) and set(out["seen_by"]) <= set(ctr.get("present", []))
              and "ct_cut" in ctr["present"] and len(ctr["present"]) <= ct.PRESENT_CAP, json.dumps(ctr))

        print("\nG. a stolen key")
        node(conn, "ct_land", "Room")
        node(conn, "ct_room", "Room")
        for a, b in (("ct_land", "ct_room"), ("ct_room", "ct_land")):
            conn.execute("MATCH (x:LocationNode {id: $a}), (y:LocationNode {id: $b}) CREATE (x)-"
                         "[:CONNECTS_TO {locked: true, lock_dc: 1}]->(y)", {"a": a, "b": b})
        for c in ("ct_kthief", "ct_kowner", "ct_bya", "ct_byb", "ct_bynew"):
            char(conn, c)
        K.mint_key(conn, "ct_kthief", "ct_land", "ct_room", room_id="ct_room", label="k",
                   issuer="cut", stolen_from="ct_kowner")
        KD.trail_eye_chance = lambda *a, **k: 1.0       # the die is not under test here
        loc2 = {"ct_kthief": "ct_land", "ct_bya": "ct_land", "ct_byb": "ct_room"}
        sk = KD.stolen_key_entry(conn, "ct_kthief", "ct_land", "ct_room", 5000, locations=loc2)
        skt = ct.trail_of(conn, sk) if sk else {}
        check("stolen key: the bystanders at the lock and inside are on the roster, a at the lock saw",
              {"ct_bya", "ct_byb", "ct_kthief"} <= set(skt.get("present", [])) and knows("ct_bya", sk),
              json.dumps(skt))
        loc3 = dict(loc2)
        loc3["ct_bynew"] = "ct_land"
        check("stolen key: a door crossed twice keeps its first trail",
              KD.stolen_key_entry(conn, "ct_kthief", "ct_land", "ct_room", 5020, locations=loc3) == sk
              and ct.trail_of(conn, sk) == skt)

        print("\nH. pick_lock")
        node(conn, "ct_hall", "Room")
        node(conn, "ct_cell", "Room")
        conn.execute("MATCH (x:LocationNode {id: 'ct_hall'}), (y:LocationNode {id: 'ct_cell'}) CREATE (x)-"
                     "[:CONNECTS_TO {locked: true, lock_dc: 1}]->(y)")
        for c in ("ct_pick", "ct_beside", "ct_behind"):
            char(conn, c)
        ca.h01 = lambda *a, **k: 0.0                    # the lock gives
        loc4 = {"ct_pick": "ct_hall", "ct_beside": "ct_hall", "ct_behind": "ct_cell"}
        pr = ca.pick_lock(conn, "ct_pick", "ct_cell", loc4, 7880, [])
        hb = fe._rows(conn, "MATCH (d:Deed) WHERE d.kind = 'housebreak' AND d.place_id = 'ct_cell' "
                            "RETURN d.id")
        pt = ct.trail_of(conn, hb[0][0]) if hb else {}
        check("pick_lock: opened; `room` is the door's, the roster is the picker's room",
              bool(pr and pr.get("opened")) and pt.get("room") == "ct_cell"
              and "ct_beside" in pt.get("present", []) and "ct_behind" not in pt.get("present", []),
              json.dumps(pt))
        check("pick_lock: the soul beside saw it, the one behind the door did not",
              bool(hb) and knows("ct_beside", hb[0][0]) and not knows("ct_behind", hb[0][0]))

        print("\nI. a 6th key of a cut ring")
        for c in ("ct_ringlord", "ct_ringthief"):
            char(conn, c)
        ks = [K.mint_key(conn, "ct_ringlord", "ct_land", "ct_room", room_id="ct_room", label=f"r{i}",
                         issuer="cut") for i in range(6)]
        KD.take_ring(conn, "ct_ringlord", "ct_ringthief", "ct_mkt", 9000, "deed_ct_ring", crowd=crowd[:5])
        rtr = ct.trail_of(conn, "deed_ct_ring")
        beyond = [k for k in ks if k not in rtr.get("items", [])]
        check("ring: the trail lists at most ITEMS_CAP keys; the rest resolve through stolen_deed",
              len(rtr.get("items", [])) <= ct.ITEMS_CAP and bool(beyond)
              and all("deed_ct_ring" in ct.deeds_of_item(conn, k) for k in beyond), json.dumps(rtr))
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
