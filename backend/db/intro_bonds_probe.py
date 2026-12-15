"""Probe for the intro chronicle's bond lines — glosses, and the affair veto.

LLM OFF throughout: `player_api._ai_client` is left None, so `_ensure_soul_quiet`
returns at the door and `_spotlight_llm_facts` is exercised as the pure graph
read it is. Uses its own tiny Kuzu DB in a tempdir — no world copy, nothing
shared, nothing mutated outside it.

What it pins:
  * a bare name in a bond line is useless to a lord who has not met them, so
    every named person arrives glossed — kin, station, council seat,
    spouse-of-notable, then where they live;
  * the third lane, "sweet on", carries an OPEN courtship only. A lover bond
    where either party holds a marriage is a secret affair and must not appear
    in a bond line at all — not glossed, not hedged, not present;
  * `_intro_bonds` keeps returning [(label, [display_string, ...])], so the
    two spotlight bodies can go on joining the list straight into prose.
"""
import datetime
import os
import shutil
import sys
import tempfile

import kuzu

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import player_api

PASSED = 0
FAILED = 0


def check(name, cond):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"PASS: {name}")
    else:
        FAILED += 1
        print(f"FAIL: {name}")


def _schema(conn):
    conn.execute(
        "CREATE NODE TABLE Character(id STRING, name STRING, gender STRING, "
        "dob DATE, roles STRING[], visible_traits STRING[], "
        "hidden_traits STRING[], values STRING[], goals STRING[], "
        "outlook STRING, personality_description STRING, secret STRING, "
        "soul STRING, physical_description STRING, physical_traits STRING[], "
        "council_of STRING, is_noble BOOLEAN, is_placeholder BOOLEAN, "
        "is_dead BOOLEAN, PRIMARY KEY(id))")
    conn.execute(
        "CREATE NODE TABLE LocationNode(id STRING, name STRING, type STRING, "
        "x DOUBLE, y DOUBLE, PRIMARY KEY(id))")
    conn.execute(
        "CREATE NODE TABLE ReligionNode(id STRING, name STRING, PRIMARY KEY(id))")
    conn.execute(
        "CREATE NODE TABLE GameState(id INT64, current_date DATE, "
        "current_time INT64, PRIMARY KEY(id))")
    conn.execute(
        "CREATE NODE TABLE MemoryNode(id STRING, subjective_summary STRING, "
        "importance INT64, deed_id STRING DEFAULT '', PRIMARY KEY(id))")
    for rel in ("MARRIED_TO", "IS_LOVER", "IS_FRIEND", "IS_RIVAL",
                "IS_PARENT_OF", "IS_CHILD_OF", "HAS_MET", "BETROTHED_TO",
                "CONCUBINE_OF"):
        conn.execute(f"CREATE REL TABLE {rel}(FROM Character TO Character)")
    for rel in ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO"):
        conn.execute(
            f"CREATE REL TABLE {rel}(FROM Character TO Character, score INT64)")
    conn.execute("CREATE REL TABLE LOCATED_IN(FROM Character TO LocationNode)")
    conn.execute("CREATE REL TABLE CONTAINS(FROM LocationNode TO LocationNode)")
    conn.execute(
        "CREATE REL TABLE FOLLOWS_RELIGION(FROM Character TO ReligionNode)")
    conn.execute("CREATE REL TABLE HAS_MEMORY(FROM Character TO MemoryNode)")
    conn.execute(
        "CREATE REL TABLE ABOUT_CHARACTER(FROM MemoryNode TO Character)")
    conn.execute(
        "CREATE REL TABLE BOND_STANDING(FROM Character TO Character, "
        "how_we_stand STRING, written DATE)")


def _char(conn, cid, name, gender, roles, dob=None, council_of="",
          is_noble=False):
    conn.execute(
        "CREATE (c:Character {id: $id, name: $name, gender: $g, dob: $dob, "
        "roles: $roles, visible_traits: ['Diligent'], hidden_traits: [], "
        "values: [], goals: [], outlook: '', personality_description: '', "
        "secret: '', soul: '', physical_description: '', "
        "physical_traits: [], council_of: $co, is_noble: $noble, "
        "is_placeholder: false, is_dead: false})",
        {"id": cid, "name": name, "g": gender,
         "dob": dob or datetime.date(1035, 6, 1), "roles": roles,
         "co": council_of, "noble": is_noble})


def _rel(conn, table, a, b, props=""):
    conn.execute(
        f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
        f"CREATE (a)-[:{table} {props}]->(b)", {"a": a, "b": b})


def _seed(conn):
    conn.execute("CREATE (g:GameState {id: 1, "
                 "current_date: DATE('1066-06-01'), current_time: 480})")
    conn.execute("CREATE (r:ReligionNode {id: 'rel_catholic', "
                 "name: 'The Roman Church'})")

    # The house: a lord and his sister, who is the subject of every assertion.
    _char(conn, "ch_player", "Aldred of Netherby", "Male", ["Player", "Noble"],
          dob=datetime.date(1036, 2, 2), is_noble=True)
    _char(conn, "ch_mother", "Eadgifu", "Female", ["Resident"],
          dob=datetime.date(1012, 4, 4))
    _char(conn, "ch_kin", "AEdgyth", "Female", ["Resident"],
          dob=datetime.date(1040, 9, 9))
    _rel(conn, "IS_PARENT_OF", "ch_mother", "ch_player")
    _rel(conn, "IS_PARENT_OF", "ch_mother", "ch_kin")

    # THE BAIT FOR THE CLEAN CUT (2026-09-03). The two checks further down
    # assert that neither reader quotes a seeded memory or a standing back at
    # the player. Against an empty graph they proved NOTHING — there was no
    # memory to quote, so they passed however the readers behaved, and would
    # have kept passing if the readers were put back tomorrow. So lay the
    # exact shapes world-gen used to write, and let the checks catch a reader
    # that reaches for them.
    conn.execute(
        "CREATE (m:MemoryNode {id: 'mem_bait', importance: 9, "
        "subjective_summary: 'You still recall the winter she pulled you "
        "from the millpond.', deed_id: ''})")
    conn.execute("MATCH (c:Character {id: 'ch_player'}), "
                 "(m:MemoryNode {id: 'mem_bait'}) "
                 "CREATE (c)-[:HAS_MEMORY]->(m)")
    conn.execute("MATCH (m:MemoryNode {id: 'mem_bait'}), "
                 "(t:Character {id: 'ch_kin'}) "
                 "CREATE (m)-[:ABOUT_CHARACTER]->(t)")
    conn.execute(
        "MATCH (a:Character {id: 'ch_player'}), (b:Character {id: 'ch_kin'}) "
        "CREATE (a)-[:BOND_STANDING {how_we_stand: 'A memory you share: she "
        "has never once let you finish a sentence.', "
        "written: DATE('1066-05-01')}]->(b)")

    # The open courtship: both unmarried, so the chronicle may name it.
    _char(conn, "ch_open", "Wulfrun", "Female", ["Resident", "Weaver"])
    _rel(conn, "IS_LOVER", "ch_kin", "ch_open")

    # The affair: the partner holds a marriage, so the bond lines must not
    # know about it at all.
    _char(conn, "ch_affair", "Leofgifu", "Female", ["Resident"])
    _char(conn, "ch_husband", "Godric", "Male", ["Resident", "Miller"])
    _rel(conn, "MARRIED_TO", "ch_affair", "ch_husband")
    _rel(conn, "IS_LOVER", "ch_affair", "ch_kin")  # note: the OTHER direction

    # A friend with a station of her own is glossed by her husband's seat...
    _char(conn, "ch_steward", "Osric", "Male", ["Resident", "Steward"],
          council_of="ch_player")
    _char(conn, "ch_friend", "Waerburh", "Female", ["Resident"])
    _rel(conn, "MARRIED_TO", "ch_steward", "ch_friend")
    _rel(conn, "IS_FRIEND", "ch_kin", "ch_friend")
    # ...and a friend with nothing at all by where she lives.
    _char(conn, "ch_plain", "Cwenburh", "Female", ["Resident"])
    _rel(conn, "IS_FRIEND", "ch_plain", "ch_kin")
    # The lord's own officer, at odds with the sister.
    _rel(conn, "IS_RIVAL", "ch_steward", "ch_kin")

    # A BABE IN ARMS, and the soul one birthday past being one. World-gen
    # before 2026-09-04 minted rivals without asking anyone's age, and the
    # chronicle read one straight back as "the shadow of discord" on a
    # one-year-old's own slide. Both these souls carry the IDENTICAL shapes —
    # a rival either way, a friend, and a sour opinion of their lord — and
    # differ only in their birthday, so the gate is pinned at exactly
    # INFANT_AGE and not merely somewhere near it.
    _char(conn, "ch_babe", "Guthrum", "Male", ["Resident"],
          dob=datetime.date(1065, 3, 1))    # aged 1 on the seeded date
    _char(conn, "ch_child", "Eadwig", "Male", ["Resident"],
          dob=datetime.date(1064, 3, 1))    # aged 2 — awake, and bound
    # Deliberately DIFFERENT partners: the babe is the steward's rival so his
    # lane can be checked for her absence, and were they both his the display
    # cap of two would hide her whatever the gate did.
    _rel(conn, "IS_RIVAL", "ch_babe", "ch_steward")
    _rel(conn, "IS_RIVAL", "ch_steward", "ch_babe")
    _rel(conn, "IS_RIVAL", "ch_child", "ch_friend")
    _rel(conn, "IS_RIVAL", "ch_friend", "ch_child")
    for _young in ("ch_babe", "ch_child"):
        _rel(conn, "IS_FRIEND", _young, "ch_plain")
        for table, score in (("OPINION_OF", -90), ("TRUST_OF", -40),
                             ("FEAR_OF", 30), ("ATTRACTION_TO", 0)):
            _rel(conn, table, _young, "ch_player",
                 "{score: " + str(score) + "}")

    # A ground to be from: room -> keep -> village.
    for lid, lname, ltype in (("v1", "Netherby", "Village"),
                              ("k1", "Netherby Keep", "Structure"),
                              ("r1", "The Hall", "Room")):
        conn.execute("CREATE (l:LocationNode {id: $id, name: $n, type: $t, "
                     "x: 0.0, y: 0.0})", {"id": lid, "n": lname, "t": ltype})
    conn.execute("MATCH (v:LocationNode {id:'v1'}), (k:LocationNode {id:'k1'}) "
                 "CREATE (v)-[:CONTAINS]->(k)")
    conn.execute("MATCH (k:LocationNode {id:'k1'}), (r:LocationNode {id:'r1'}) "
                 "CREATE (k)-[:CONTAINS]->(r)")
    for cid in ("ch_player", "ch_kin", "ch_plain", "ch_friend", "ch_steward",
                "ch_open", "ch_affair", "ch_husband", "ch_mother",
                "ch_babe", "ch_child"):
        conn.execute("MATCH (c:Character {id: $cid}), "
                     "(r:LocationNode {id:'r1'}) CREATE (c)-[:LOCATED_IN]->(r)",
                     {"cid": cid})
        conn.execute("MATCH (c:Character {id: $cid}), "
                     "(r:ReligionNode {id:'rel_catholic'}) "
                     "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"cid": cid})
    for cid in ("ch_kin", "ch_steward"):
        for table, score in (("OPINION_OF", 40), ("TRUST_OF", 20),
                             ("FEAR_OF", 0), ("ATTRACTION_TO", 0)):
            _rel(conn, table, cid, "ch_player", "{score: " + str(score) + "}")


def _flat(bonds):
    """Every display string in a bond result, lane label ignored."""
    return [n for _label, names in bonds for n in names]


def run_tests():
    tmp = tempfile.mkdtemp(prefix="intro_bonds_probe_")
    try:
        db = kuzu.Database(os.path.join(tmp, "test.kuzu"))
        conn = kuzu.Connection(db)
        _schema(conn)
        _seed(conn)
        # The module-global _conn is the ONLY wiring these functions need;
        # configure() swallows every world-shaped step it cannot take here.
        player_api.configure(conn)
        check("configure wired the probe connection", player_api._conn is conn)
        check("no LLM client — prose paths stay shut",
              player_api._ai_client is None)

        # 1. The gloss itself, branch by branch.
        g = player_api._intro_gloss
        check("kin to the player outranks everything",
              g("ch_kin", "ch_player") == "your sibling")
        check("the lord's own officer is YOURS",
              g("ch_steward", "ch_player") == "your steward")
        check("a plain station reads as the station",
              g("ch_open", "ch_player") == "the weaver")
        check("married to a seat-holder — the steward's wife",
              g("ch_friend", "ch_player") == "the steward's wife")
        check("nothing else to say, so say where they live",
              g("ch_plain", "ch_player") == "of Netherby")
        check("the player is never glossed against themselves",
              g("ch_player", "ch_player") == "")
        check("an unknown id glosses to nothing",
              g("ch_nobody", "ch_player") == "")

        # 2. _intro_bonds — the three lanes, glossed.
        bonds = player_api._intro_bonds("ch_kin", "ch_player")
        labels = [b[0] for b in bonds]
        flat = _flat(bonds)
        check("return shape is [(label, [display, ...])] of plain strings",
              all(isinstance(lb, str) and isinstance(ns, list)
                  and all(isinstance(n, str) for n in ns) for lb, ns in bonds))
        check("callers can still join the names into prose",
              all(" and ".join(ns) for _lb, ns in bonds))
        check("the open courtship gets its own lane", "sweet on" in labels)
        check("the open lover is named AND glossed",
              "Wulfrun, the weaver" in flat)
        check("the married partner's affair is absent entirely",
              not any("Leofgifu" in n for n in flat))
        check("friend lane glosses by the husband's seat",
              "Waerburh, the steward's wife" in flat)
        check("friend lane glosses the unremarkable by their village",
              "Cwenburh, of Netherby" in flat)
        check("rival lane found the officer, glossed",
              ("at odds with", ["Osric, your steward"]) in bonds)
        check("a caller's own family map is an optimisation, not a change",
              player_api._intro_bonds(
                  "ch_kin", "ch_player",
                  fam=player_api._family_of("ch_player")) == bonds)

        # 3. The affair veto is the MARRIAGE, not the direction of the edge.
        conn.execute("MATCH (:Character {id:'ch_affair'})-[m:MARRIED_TO]->"
                     "(:Character {id:'ch_husband'}) DELETE m")
        flat_after = _flat(player_api._intro_bonds("ch_kin", "ch_player"))
        check("with the marriage gone the same bond becomes an open courtship",
              any(n.startswith("Leofgifu") for n in flat_after))
        conn.execute("MATCH (a:Character {id:'ch_affair'}), "
                     "(b:Character {id:'ch_husband'}) "
                     "CREATE (a)-[:MARRIED_TO]->(b)")
        check("restoring the marriage hides it again",
              not any("Leofgifu" in n
                      for n in _flat(player_api._intro_bonds("ch_kin", "ch_player"))))
        # A married SUBJECT has no open courtships of her own, either.
        conn.execute("MATCH (a:Character {id:'ch_kin'}), "
                     "(b:Character {id:'ch_husband'}) "
                     "CREATE (a)-[:MARRIED_TO]->(b)")
        check("a married subject's every lover bond is an affair, so silent",
              not any("Wulfrun" in n
                      for n in _flat(player_api._intro_bonds("ch_kin", "ch_player"))))
        conn.execute("MATCH (:Character {id:'ch_kin'})-[m:MARRIED_TO]->"
                     "(:Character {id:'ch_husband'}) DELETE m")

        # 4. The existing callers still build prose, unchanged.
        kin_body = player_api._spotlight_kin_body(
            "ch_kin", "AEdgyth", "Sibling", "ch_player", False, False,
            "the Roman Church")
        check("_spotlight_kin_body still joins the bond names",
              isinstance(kin_body, str) and "Wulfrun, the weaver" in kin_body)
        check("_spotlight_kin_body keeps the affair out",
              "Leofgifu" not in kin_body)
        council_body = player_api._spotlight_council_body(
            "ch_steward", "Osric", "steward", "ch_player")
        check("_spotlight_council_body still builds prose",
              isinstance(council_body, str) and "Osric, your steward" in council_body)

        # 5. The facts handed to the summariser.
        facts = player_api._spotlight_llm_facts("ch_kin", "ch_player", "kin")
        check("facts were built at all", isinstance(facts, str) and facts)
        check("the open bond rides in as a FACT line",
              "sweet on Wulfrun, the weaver" in facts)
        check("the affair partner is never handed to the model",
              "Leofgifu" not in facts)
        check("bonded people are listed as the ones the model may name",
              "OTHER PEOPLE YOU MAY NAME" in facts
              and "Wulfrun, the weaver" in facts.split(
                  "OTHER PEOPLE YOU MAY NAME")[1])
        check("no example prose line smuggled into the facts",
              '"I ' not in facts and "For example" not in facts)
        # THE CLEAN CUT (2026-09-03): world-gen seeds no shared memory and no
        # standing, so neither reader may quote one back at the player.
        check("no seeded memory is quoted into the kin body",
              "You still recall" not in kin_body)
        check("no seeded memory is handed to the summariser",
              "A memory you share" not in facts)
        council_facts = player_api._spotlight_llm_facts(
            "ch_steward", "ch_player", "council")
        check("the officer's facts carry his glossed bonds too",
              isinstance(council_facts, str)
              and "AEdgyth" in council_facts)

        # 6. A BABE IN ARMS holds no bond and no opinion of anyone; the soul
        #    one birthday older holds both, and is named by others as before.
        check("a babe in arms is bound to nobody",
              player_api._intro_bonds("ch_babe", "ch_player") == [])
        check("a babe has taken no measure of her lord",
              player_api._intro_regard("ch_babe", "ch_player") == "")
        child_bonds = _flat(player_api._intro_bonds("ch_child", "ch_player"))
        check("the child of two keeps her bonds",
              any("Waerburh" in n for n in child_bonds))
        check("...and her regard",
              player_api._intro_regard("ch_child", "ch_player") != "")
        check("nobody is named a babe's rival from the other end either",
              not any("Guthrum" in n for n in
                      _flat(player_api._intro_bonds("ch_steward",
                                                    "ch_player"))))
        check("...while the officer's grown rival is still named",
              any("AEdgyth" in n for n in
                  _flat(player_api._intro_bonds("ch_steward", "ch_player"))))
        babe_facts = player_api._spotlight_llm_facts(
            "ch_babe", "ch_player", "kin")
        check("the babe's facts say plainly what she is",
              player_api._BABE_FACT in babe_facts)
        check("...and hand the model no bond",
              "at odds with" not in babe_facts
              and "thick with" not in babe_facts)
        check("...and no regard",
              "Toward you," not in babe_facts)
        check("...and no soul sheet was written to fill the page",
              "Guthrum" in babe_facts and "Their nature:" not in babe_facts)
        child_facts = player_api._spotlight_llm_facts(
            "ch_child", "ch_player", "kin")
        check("the child of two is NOT called a babe",
              player_api._BABE_FACT not in child_facts)
        check("...and keeps the bond the babe was denied",
              "Waerburh" in child_facts)
    finally:
        try:
            conn.close()
            db.close()
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{PASSED} passed, {FAILED} failed")
    if FAILED:
        print("FAILED TESTS ABOVE")
        sys.exit(1)


if __name__ == "__main__":
    run_tests()
