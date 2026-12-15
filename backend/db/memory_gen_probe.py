"""Probe for db/memory_gen — the dedicated per-soul memory call.

LLM OFF throughout: the payload builder, the prompt composer and the writer
are exercised directly (write_parsed takes a hand-built response dict), which
is exactly why the writer is split from the call. Uses its own tiny Kuzu DB —
no world copy, nothing shared, nothing mutated outside a tempdir.
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

import kuzu

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import memory_gen as mg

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
        "hidden_traits STRING[], values STRING[], soul STRING, "
        "religion_id STRING, secret_religion_id STRING, is_noble BOOLEAN, "
        "is_placeholder BOOLEAN, secret STRING, goals STRING[], "
        "PRIMARY KEY(id))")
    conn.execute(
        "CREATE NODE TABLE LocationNode(id STRING, name STRING, type STRING, "
        "PRIMARY KEY(id))")
    conn.execute(
        "CREATE NODE TABLE GameState(id INT64, current_date DATE, "
        "PRIMARY KEY(id))")
    conn.execute(
        "CREATE NODE TABLE MemoryNode(id STRING, subjective_summary STRING, "
        "memory_type STRING, current_date DATE, current_time INT64, "
        "importance INT64, emotional_resonance INT64, PRIMARY KEY(id))")
    for rel in ("MARRIED_TO", "IS_LOVER", "IS_FRIEND", "IS_RIVAL",
                "IS_PARENT_OF"):
        conn.execute(f"CREATE REL TABLE {rel}(FROM Character TO Character)")
    conn.execute("CREATE REL TABLE LOCATED_IN(FROM Character TO LocationNode)")
    conn.execute("CREATE REL TABLE CONTAINS(FROM LocationNode TO LocationNode)")
    conn.execute("CREATE REL TABLE HAS_MEMORY(FROM Character TO MemoryNode)")
    conn.execute(
        "CREATE REL TABLE ABOUT_CHARACTER(FROM MemoryNode TO Character)")


def _char(conn, cid, name, gender, dob, roles, soul=None, secret=None):
    conn.execute(
        "CREATE (c:Character {id: $id, name: $name, gender: $g, dob: $dob, "
        "roles: $roles, visible_traits: ['Diligent', 'Quiet'], "
        "hidden_traits: [], values: ['Honest'], soul: $soul, "
        "religion_id: 'faith_a', secret_religion_id: '', is_noble: false, "
        "is_placeholder: false, secret: '', goals: ['keep the household fed']})",
        {"id": cid, "name": name, "g": gender, "dob": dob, "roles": roles,
         "soul": soul or ""})
    if secret:
        # A secret is a Deed now (db/deeds.py), written through the one door.
        from db import deeds as _deeds, secret_store as _ss
        _deeds.ensure_schema(conn)
        _ss.write(conn, cid, [{"text": secret, "kind": None}])


def run_tests():
    tmp = tempfile.mkdtemp(prefix="memory_gen_probe_")
    try:
        db = kuzu.Database(os.path.join(tmp, "test.kuzu"))
        conn = kuzu.Connection(db)
        _schema(conn)
        conn.execute("CREATE (g:GameState {id: 1, "
                     "current_date: DATE('1066-01-01')})")

        sheet = json.dumps({"likes": ["warm bread"], "dislikes": ["mud"],
                            "wound": "a brother lost to the sea",
                            "reactions": {"anger": "goes quiet"}})
        _char(conn, "ch_a", "Osgyth Turner", "Female",
              datetime.date(1030, 5, 1), ["Resident"], soul=sheet,
              secret="She moved the boundary stone three winters back.")
        _char(conn, "ch_b", "Eadwulf Turner", "Male",
              datetime.date(1028, 3, 2), ["Resident"])
        _char(conn, "ch_lord", "Count Ivar", "Male",
              datetime.date(1035, 7, 9), ["Noble"])
        _char(conn, "ch_c", "Beorhtric Smith", "Male",
              datetime.date(1032, 1, 20), ["Blacksmith"])
        conn.execute("MATCH (a:Character {id:'ch_a'}), (b:Character {id:'ch_b'}) "
                     "CREATE (a)-[:MARRIED_TO]->(b)")
        conn.execute("MATCH (a:Character {id:'ch_a'}), (b:Character {id:'ch_c'}) "
                     "CREATE (a)-[:IS_FRIEND]->(b)")

        # A real ground: keep room -> keep -> village, with named structures.
        conn.execute("CREATE (l:LocationNode {id:'v1', name:'Netherby', "
                     "type:'Village'})")
        conn.execute("CREATE (l:LocationNode {id:'k1', name:'Netherby Keep', "
                     "type:'Structure'})")
        for lid, lname in (("m1", "The Old Mill"), ("c1", "St Beda's Chapel"),
                           ("t1", "The Broken Wheel"), ("g1", "The Granary")):
            conn.execute("CREATE (l:LocationNode {id: $id, name: $n, "
                         "type:'Structure'})", {"id": lid, "n": lname})
            conn.execute("MATCH (v:LocationNode {id:'v1'}), "
                         "(b:LocationNode {id: $id}) CREATE (v)-[:CONTAINS]->(b)",
                         {"id": lid})
        conn.execute("MATCH (v:LocationNode {id:'v1'}), (k:LocationNode {id:'k1'}) "
                     "CREATE (v)-[:CONTAINS]->(k)")
        for cid in ("ch_a", "ch_b", "ch_lord", "ch_c"):
            conn.execute("MATCH (c:Character {id: $cid}), "
                         "(k:LocationNode {id:'k1'}) CREATE (c)-[:LOCATED_IN]->(k)",
                         {"cid": cid})

        # 1. Payload determinism
        p1, d1 = mg.build_memory_payload(conn, "ch_a")
        p2, d2 = mg.build_memory_payload(conn, "ch_a")
        check("payload is deterministic",
              json.dumps(p1, default=str, sort_keys=True) ==
              json.dumps(p2, default=str, sort_keys=True))
        check("dates are deterministic",
              json.dumps(d1, default=str, sort_keys=True) ==
              json.dumps(d2, default=str, sort_keys=True))
        p_salted, _ = mg.build_memory_payload(conn, "ch_a", rng_seed=7)
        check("rng_seed deals a different hand",
              json.dumps(p1, default=str, sort_keys=True) !=
              json.dumps(p_salted, default=str, sort_keys=True))

        # 2. Payload content
        check("soul sheet likes/dislikes/wound ride along",
              p1.get("likes") == ["warm bread"] and p1.get("dislikes") == ["mud"]
              and p1.get("wound") == "a brother lost to the sea")
        check("gender and dealt pronoun present",
              p1.get("gender") == "Female" and p1.get("pronoun") == "she")
        check("secret and goals anchor the own memories",
              "boundary stone" in (p1.get("secret") or "") and
              p1.get("goals") == ["keep the household fed"])
        check("prompt binds a deed-naming secret to a memory",
              "secret" in mg.memory_system_prompt())
        real_names = {"Netherby", "Netherby Keep", "The Old Mill",
                      "St Beda's Chapel", "The Broken Wheel", "The Granary"}
        check("home is the real anchor", p1.get("home") == "Netherby Keep")
        check("named places collected",
              real_names.issuperset(set(p1.get("named_places") or [])) and
              len(p1.get("named_places") or []) >= 3)
        # ONE DEALT SLOT PER MEMORY since Long Memories 2.0: the flat parallel
        # lists (place / turns_on / when / verdict_stance) became one entry per
        # memory in `memories`, so a check reading the old top-level keys would
        # pass on an empty list and measure nothing.
        slots = p1.get("memories") or []
        check("one dealt slot per memory", len(slots) == mg.SELF_MEMORIES)
        check("own dealt places drawn from the REAL ground",
              slots and all(s.get("place") in real_names for s in slots))
        check("deal without replacement (places distinct)",
              len({s.get("place") for s in slots}) == len(slots))
        check("deal without replacement (eyes distinct)",
              len({s.get("eye") for s in slots}) == len(slots) and
              all(s.get("eye") for s in slots))
        check("deal without replacement (objects distinct)",
              len({s.get("turns_on") for s in slots}) == len(slots))
        check("age snapshots carried for self memories",
              slots and all("you_were" in (s.get("when") or {}) for s in slots))
        check("the birth year rides with the ages",
              p1.get("born") == 1030)

        # 3. THE CLEAN CUT: the payload is the soul's OWN fields and nothing
        # else — no close_associates, no lord block, no dates for either.
        check("payload carries NO close_associates",
              "close_associates" not in p1)
        check("payload carries NO lord block", "lord" not in p1)
        # Past as Deeds: `deeds` runs parallel to the memories (a slot dealt
        # from a deed is dated by it, R30) — still no other soul's dates.
        check("dates carry the self list and the deed slots only",
              set(d1) == {"self", "deeds"}
              and len(d1["deeds"]) == len(d1["self"]))
        blob = json.dumps(p1, default=str)
        check("no other soul rides the payload",
              "ch_b" not in blob and "ch_c" not in blob
              and "ch_lord" not in blob)

        # 4. Prompt composition — self memories only
        sys_p = mg.memory_system_prompt()
        check("prompt asks for the soul's own memories only",
              "long_term_memories" in sys_p
              and "edge_memories" not in sys_p
              and "target_character_id" not in sys_p
              and "lord_memory" not in sys_p
              and "how_we_stand" not in sys_p)
        check("prompt carries the shared particulars",
              "A MEMORY IS ONE THING THAT HAPPENED, WRITTEN TWICE" in sys_p)
        check("prompt asks for both texts of a memory",
              "the_deed" in sys_p and "perspective" in sys_p)
        check("the retired three-beat form is gone from the prompt",
              "their_deed" not in sys_p and "EXACTLY THREE SENTENCES" not in sys_p)
        check("prompt names the exact number of own memories",
              f"exactly {mg.SELF_MEMORIES}" in sys_p)
        check("no example prose lines in the prompt", '"I ' not in sys_p)

        # 5. Writer round trip with a hand-built response
        data = {
            "long_term_memories": [
                {"their_deed": "Osgyth sold the last of the wool at eighteen.",
                 "outcome": "The debt to the reeve was cleared.",
                 "verdict": "It was worth the doing.", "importance": 7},
            ],
            # The retired shapes: a stale caller must not resurrect them.
            "edge_memories": [
                {"target_character_id": "ch_b",
                 "their_deed": "Eadwulf paid the miller short in the yard.",
                 "outcome": "The flour came coarse for a season.",
                 "verdict": "He counts too quick.", "importance": 6}],
            "lord_memory": {
                "their_deed": "Osgyth mended the hall door unasked at twenty.",
                "outcome": "The draught stopped and I took note of her.",
                "verdict": "She does the work in front of her."},
        }
        n = mg.write_parsed(conn, "ch_a", data, d1)
        check("writer wrote the self memory and nothing else", n == 1)
        row = mg._one(conn, "MATCH (c:Character {id:'ch_a'})-[:HAS_MEMORY]->"
                            "(m:MemoryNode) WHERE m.importance = 7 "
                            "RETURN m.subjective_summary, m.current_date, "
                            "m.narrative")
        check("beats composed into subjective_summary",
              row and "Osgyth sold the last of the wool" in row[0]
              and "worth the doing" in row[0])
        check("an old-shape memory carries no narrative",
              row and not row[2])
        exp_d = (d1.get("self") or [None])[0]
        got_d = row[1].date() if isinstance(row[1], datetime.datetime) else \
            (row[1] if row else None)
        check("self memory stored on its dealt date",
              exp_d is None or got_d == exp_d)
        edge_row = mg._one(conn, """
            MATCH (c:Character)-[:HAS_MEMORY]->(m:MemoryNode)
                  -[:ABOUT_CHARACTER]->(t:Character)
            RETURN m.id""")
        check("NO edge memory written (no ABOUT_CHARACTER at all)",
              edge_row is None)
        lord_row = mg._one(conn, """
            MATCH (l:Character {id:'ch_lord'})-[:HAS_MEMORY]->(m:MemoryNode)
            RETURN m.id""")
        check("NO lord memory written", lord_row is None)

        # 5b. THE SHAPE SINCE LONG MEMORIES 2.0 — one happening written twice.
        # The old triple above must keep passing beside it: saved worlds hold
        # memories in that shape and the lazy door may still meet a model that
        # answers in it.
        _deed = "Eadwulf broke the mill sluice open in the night at twenty."
        _persp = ("The water was over the lower field by first light. "
                  "I had the bar still in my hands when the miller came. "
                  "He never named me to the reeve and never spoke to me "
                  "again. The barley was lost and the rent stood all the "
                  "same. I would do it again for what he charged us.")
        _p_b, d_b = mg.build_memory_payload(conn, "ch_b")
        n2 = mg.write_parsed(conn, "ch_b", {"long_term_memories": [
            {"age_at": 20, "the_deed": _deed, "perspective": _persp,
             "importance": 6}]}, d_b)
        check("writer takes the new shape", n2 == 1)
        row_b = mg._one(conn, "MATCH (c:Character {id:'ch_b'})-[:HAS_MEMORY]->"
                              "(m:MemoryNode) RETURN m.subjective_summary, "
                              "m.narrative")
        check("the deed is the stored summary, one sentence",
              row_b and row_b[0] == _deed and row_b[0].count(".") == 1)
        check("the perspective is stored as the narrative",
              row_b and row_b[1] == _persp)

        # 5b. THE KIN GUARD (bed-council BD): the profile says no child and no
        # spouse; a memory of "my daughter" / "my wife" is dropped after
        # generation, an ordinary one kept.
        _char(conn, "ch_kin", "Wulfstan Reed", "Male",
              datetime.date(1031, 2, 11), ["Resident"])
        _kb = mg._kin_of(conn, "ch_kin")
        check("the profile names no child and no spouse for ch_kin",
              _kb.get("children") == "none" and _kb.get("spouse") == "none")
        n3 = mg.write_parsed(conn, "ch_kin", {"long_term_memories": [
            {"age_at": 24, "the_deed": "Wulfstan carried his newborn daughter to the font.",
             "perspective": "I held my newborn daughter at the font while the priest "
                            "muttered. She did not cry.", "importance": 7},
            {"age_at": 26, "the_deed": "Wulfstan wed at Lammas.",
             "perspective": "We were wed at Lammas under a grey sky.", "importance": 7},
            {"age_at": 22, "the_deed": "Wulfstan lost a wager on a cockfight.",
             "perspective": "The red bird died in the first pass. I paid in barley.",
             "importance": 3}]}, {"self": []})
        check("the kin guard drops the invented daughter and wedding, keeps the wager",
              n3 == 1)

        # 6. A BABE IN ARMS SKIPS THE CALL ENTIRELY — no prompt, no model.
        _char(conn, "ch_babe", "Aelfgifu Turner", "Female",
              datetime.date(1065, 4, 2), ["Resident"])
        conn.execute("MATCH (a:Character {id:'ch_a'}), (b:Character {id:'ch_babe'}) "
                     "CREATE (a)-[:IS_PARENT_OF]->(b)")
        p_babe, _d_babe = mg.build_memory_payload(conn, "ch_babe")
        check("an infant payload is flagged", mg.is_infant(p_babe))

        class _Spy:
            touched = False

            def __getattr__(self, _name):
                _Spy.touched = True
                raise AssertionError("the model was asked about a babe")

        check("write_memories_for writes nothing for an infant",
              mg.write_memories_for(conn, _Spy(), "ch_babe") == 0)
        check("the model was never asked about the babe", not _Spy.touched)
        check("write_parsed refuses an infant outright",
              mg.write_parsed(conn, "ch_babe", {"long_term_memories": [
                  {"their_deed": "She spat milk on the nurse.",
                   "outcome": "The nurse laughed.",
                   "verdict": "It was nothing.", "importance": 4}]},
                  {"self": []}) == 0)
        check("no memory node exists for the babe",
              not mg.has_memories(conn, "ch_babe"))

        # 7. Idempotence
        check("has_memories sees the written soul", mg.has_memories(conn, "ch_a"))
        check("write_memories_for is idempotent on a remembered soul",
              mg.write_memories_for(conn, None, "ch_a") == 0)
        check("write_memories_for with no client writes nothing",
              mg.write_memories_for(conn, None, "ch_c") == 0 and
              not mg.has_memories(conn, "ch_c"))

        # 8. The retired doors are GONE (the clean cut, 2026-09-03): no lord
        # template, no intro pass, no standing writer, no secret-leak guard.
        check("the retired doors are gone from the module",
              not any(hasattr(mg, n) for n in
                      ("seed_lord_template", "run_intro_memory_pass_sync",
                       "start_intro_memory_pass", "intro_pass_status",
                       "_write_bond_standing", "_secret_leak")))

        # 9. Lazy-schema world (mid-forge shape): the boot migrations add
        # religion_id/soul/secret/goals as LAZY columns — a never-migrated
        # world lacks them, and earth-4's whole forge pass died on exactly
        # that Binder error. _char_row must fall back to the core row and the
        # payload must still build.
        db2 = kuzu.Database(os.path.join(tmp, "lazy.kuzu"))
        conn2 = kuzu.Connection(db2)
        conn2.execute(
            "CREATE NODE TABLE Character(id STRING, name STRING, "
            "gender STRING, dob DATE, roles STRING[], "
            "visible_traits STRING[], is_placeholder BOOLEAN, "
            "PRIMARY KEY(id))")
        conn2.execute(
            "CREATE NODE TABLE LocationNode(id STRING, name STRING, "
            "type STRING, PRIMARY KEY(id))")
        conn2.execute("CREATE NODE TABLE GameState(id INT64, "
                      "current_date DATE, PRIMARY KEY(id))")
        conn2.execute(
            "CREATE NODE TABLE MemoryNode(id STRING, "
            "subjective_summary STRING, memory_type STRING, "
            "current_date DATE, current_time INT64, importance INT64, "
            "emotional_resonance INT64, PRIMARY KEY(id))")
        for rel in ("MARRIED_TO", "IS_LOVER", "IS_FRIEND", "IS_RIVAL",
                    "IS_PARENT_OF"):
            conn2.execute(f"CREATE REL TABLE {rel}(FROM Character TO Character)")
        conn2.execute("CREATE REL TABLE LOCATED_IN(FROM Character TO LocationNode)")
        conn2.execute("CREATE REL TABLE CONTAINS(FROM LocationNode TO LocationNode)")
        conn2.execute("CREATE REL TABLE HAS_MEMORY(FROM Character TO MemoryNode)")
        conn2.execute("CREATE REL TABLE ABOUT_CHARACTER(FROM MemoryNode TO Character)")
        conn2.execute("CREATE (g:GameState {id: 1, current_date: DATE('1066-01-01')})")
        for cid2, nm, g, d in (("ch_l", "Count Osric", "Male", "1035-01-01"),
                               ("ch_k", "Sunniva Ward", "Female", "1040-06-01")):
            conn2.execute(
                "CREATE (c:Character {id: $id, name: $n, gender: $g, "
                "dob: DATE($d), roles: ['Resident'], "
                "visible_traits: ['Quiet'], is_placeholder: false})",
                {"id": cid2, "n": nm, "g": g, "d": d})
        lazy_row = mg._char_row(conn2, "ch_k")
        check("lazy-schema _char_row falls back to the core row",
              lazy_row is not None and lazy_row["name"] == "Sunniva Ward"
              and lazy_row["religion_id"] is None)
        lp, _ld = mg.build_memory_payload(conn2, "ch_k")
        check("lazy-schema payload still builds", lp is not None
              and lp.get("name") == "Sunniva Ward")
        check("lazy-schema payload carries no associates or lord",
              "close_associates" not in lp and "lord" not in lp)
        check("lazy-schema write with a dead client writes nothing",
              mg.write_memories_for(conn2, object(), "ch_k") == 0
              and not mg.has_memories(conn2, "ch_k"))
        try:
            conn2.close()
            db2.close()
        except Exception:
            pass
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
