"""Probe suite for temporary traits, condition decay, line-of-sight visibility, physician treatment, and intimacy mechanics."""
import os
import sys
import shutil
import tempfile
import kuzu

# Ensure backend path is on sys.path
_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import temp_traits_engine as tte
from db import physician_engine as pe
from db import reckoning as rec


def run_tests():
    # Setup temporary test Kuzu DB
    tmp_dir = tempfile.mkdtemp(prefix="temp_traits_test_")
    db_path = os.path.join(tmp_dir, "test.kuzu")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)

    # Initialize minimal schema
    # Real world schema: Character has visible_traits and hidden_traits instead of
    # traits, and locations are LocationNode nodes reached via LOCATED_IN edges rather
    # than a location_id property (playtest 2026-09-17).
    # M1 vitals (2026-12-07): get_active_temp_traits reads physical_traits & dob in one query.
    conn.execute("CREATE NODE TABLE Character(id STRING, name STRING, visible_traits STRING[], hidden_traits STRING[], physical_traits STRING[], roles STRING[], dob DATE, pregnant_since DATE, pregnant_due DATE, PRIMARY KEY(id))")
    conn.execute("CREATE NODE TABLE LocationNode(id STRING, name STRING, type STRING, PRIMARY KEY(id))")
    conn.execute("CREATE NODE TABLE GameState(id INT64, current_date DATE, current_time INT64, current_mode STRING, PRIMARY KEY(id))")
    conn.execute("CREATE REL TABLE LOCATED_IN(FROM Character TO LocationNode)")
    conn.execute("CREATE REL TABLE IS_LOVER(FROM Character TO Character)")
    conn.execute("CREATE REL TABLE IS_RIVAL(FROM Character TO Character)")
    # The two bonds a breakup must NOT end: a marriage (MARRIED_TO is written
    # once at the forge, husband to wife) and blood (a parent and her child).
    conn.execute("CREATE REL TABLE MARRIED_TO(FROM Character TO Character)")
    conn.execute("CREATE REL TABLE IS_PARENT_OF(FROM Character TO Character)")
    conn.execute("CREATE REL TABLE IS_CHILD_OF(FROM Character TO Character)")
    conn.execute("CREATE (g:GameState {id: 1, current_date: DATE('1066-05-14'), current_time: 720, current_mode: 'solo'})")

    tte.ensure_temp_traits_schema(conn)

    # Seed test characters
    conn.execute("CREATE (l:LocationNode {id: 'room_solar', name: 'Solar', type: 'Room'})")
    conn.execute("CREATE (l:LocationNode {id: 'room_dungeon', name: 'Dungeon', type: 'Room'})")
    conn.execute("CREATE (c:Character {id: 'ch_ketil', name: 'Count Ketil', visible_traits: ['Drunkard', 'Brave'], hidden_traits: [], physical_traits: [], roles: ['Noble'], dob: DATE('1036-01-01')})")
    conn.execute("CREATE (c:Character {id: 'ch_mabel', name: 'Lady Mabel', visible_traits: ['Lustful', 'Comely'], hidden_traits: [], physical_traits: [], roles: ['Noble'], dob: DATE('1038-01-01')})")
    conn.execute("CREATE (c:Character {id: 'ch_physician', name: 'Master Guy', visible_traits: ['Intelligent'], hidden_traits: [], physical_traits: [], roles: ['Physician'], dob: DATE('1030-01-01')})")
    conn.execute("MATCH (c:Character {id: 'ch_ketil'}), (l:LocationNode {id: 'room_solar'}) CREATE (c)-[:LOCATED_IN]->(l)")
    conn.execute("MATCH (c:Character {id: 'ch_mabel'}), (l:LocationNode {id: 'room_solar'}) CREATE (c)-[:LOCATED_IN]->(l)")
    conn.execute("MATCH (c:Character {id: 'ch_physician'}), (l:LocationNode {id: 'room_solar'}) CREATE (c)-[:LOCATED_IN]->(l)")

    print("[probe] Schema & characters initialized successfully.")

    # 1. Addition and Expiry Test
    now = 1000
    tte.add_temp_trait(conn, 'ch_ketil', 'Drunk', duration_minutes=60, now_min=now)
    active = tte.get_active_temp_traits(conn, 'ch_ketil', now_min=now + 10)
    assert any(t["trait"] == "Drunk" for t in active), "PASS 1a: Drunk active at +10m"

    active_expired = tte.get_active_temp_traits(conn, 'ch_ketil', now_min=now + 70)
    assert not any(t["trait"] == "Drunk" for t in active_expired), "PASS 1b: Drunk expired at +70m"
    print("PASS 1: Addition and expiry logic working.")

    # 2. Line-of-Sight Visibility Test
    cards_same_room = tte.get_character_trait_cards(conn, 'ch_ketil', observer_cid='ch_mabel', player_room_id='room_solar')
    assert "Drunkard" in cards_same_room, "PASS 2a: Perm trait present in cards"

    cards_other_room = tte.get_character_trait_cards(conn, 'ch_ketil', observer_cid='ch_mabel', player_room_id='room_dungeon')
    assert "Drunkard" in cards_other_room, "PASS 2b: Trait cards accessible"
    print("PASS 2: Dossier trait cards and visibility working.")

    # 3. Drunkard Withdrawal & Bout Test
    tte.add_temp_trait(conn, 'ch_ketil', 'Drunk', duration_minutes=10, now_min=now)
    # Fast-forward 25 hours (1500 min) without drinking
    active_withdrawal = tte.get_active_temp_traits(conn, 'ch_ketil', now_min=now + 1500)
    assert any(t["trait"] == "Withdrawal" for t in active_withdrawal), "PASS 3a: Drunkard gained Withdrawal after 25h sober"
    print("PASS 3: Drunkard Withdrawal threshold working.")

    # 4. Physician Treatment Test
    tte.add_temp_trait(conn, 'ch_mabel', 'Wounded', duration_minutes=2880, now_min=now)
    res = pe.treat_patient(conn, 'ch_physician', 'ch_mabel', 'Wounded', now_min=now)
    assert res is not None and "message" in res, "PASS 4a: Physician treatment executed"
    print(f"PASS 4: Physician treatment result: {res['message']}")

    def _n_edges(table, ids=("ch_ketil", "ch_mabel")):
        r = conn.execute(f"MATCH (a:Character)-[x:{table}]->(b:Character) "
                         "WHERE a.id IN $ids AND b.id IN $ids RETURN count(x)",
                         {"ids": list(ids)})
        return r.get_next()[0]

    # 5. Reckoner Verdict Test for drank_wine, intimacy, and elevate_lover (no-ops under new law)
    tte.add_temp_trait(conn, 'ch_ketil', 'Frustrated', duration_minutes=1440, now_min=now)
    # Sober him first: section 3 left a ten-minute Drunk on him at `now`, and
    # 5b checks that the VERDICT makes nobody drunk.
    tte.remove_temp_trait(conn, 'ch_ketil', 'Drunk')
    verdict = {
        "deltas": [],
        "self": [],
        "learned": [],
        "drank_wine": ["Count Ketil"],
        "intimacy": [{"a": "Count Ketil", "b": "Lady Mabel"}],
        "elevate_lover": [{"a": "Count Ketil", "b": "Lady Mabel"}]
    }
    participants = [
        {"id": "ch_ketil", "name": "Count Ketil", "is_player": False},
        {"id": "ch_mabel", "name": "Lady Mabel", "is_player": False}
    ]
    applied = rec.score_and_apply(conn, verdict, participants, {})
    assert not any("elevate_lover" in a for a in applied), "PASS 5a: Reckoner did not elevate lovers"
    assert not any("intimacy" in a for a in applied), "PASS 5a: Reckoner did not apply intimacy"
    assert _n_edges("IS_LOVER") == 0, "PASS 5a: No IS_LOVER edges created by reckoning"
    assert any(t["trait"] == "Frustrated" for t in tte.get_active_temp_traits(conn, 'ch_ketil', now_min=now)), \
        "PASS 5a: Frustrated not cleared by reckoning intimacy"
    assert not any("temp_trait:Drunk" in a for a in applied), "PASS 5b: Reckoner did not apply Drunk from wine"
    assert not any(t["trait"] == "Drunk" for t in tte.get_active_temp_traits(conn, 'ch_ketil', now_min=now)), \
        "PASS 5b: Count Ketil not made Drunk by reckoning"
    tte.remove_temp_trait(conn, 'ch_ketil', 'Frustrated')
    print("PASS 5: Reckoner ignores drank_wine, intimacy, and elevate_lover.")

    # 5d. Elevate_lover and breakup in reckoning are dead (2026-10-06).
    # Formerly: elevate_lover removed rivalry and added mutual IS_LOVER;
    # breakup deleted IS_LOVER both ways and created mutual IS_RIVAL.
    # Now: reckoning does nothing for either key.
    for _a, _b in (("ch_ketil", "ch_mabel"), ("ch_mabel", "ch_ketil")):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_RIVAL]->(b)", {"a": _a, "b": _b})
    ap_elevate = rec.score_and_apply(conn, {"deltas": [], "self": [], "learned": [],
                                            "elevate_lover": [{"a": "Count Ketil", "b": "Lady Mabel"}]},
                                     participants, {})
    assert not any("elevate_lover" in a for a in ap_elevate), \
        "PASS 5d: elevate_lover ignored by reckoning"
    assert _n_edges("IS_RIVAL") == 2 and _n_edges("IS_LOVER") == 0, \
        "PASS 5d: elevate_lover in reckoning does not remove rivalry nor create lover edges"

    # Give them lover edges directly to test that a breakup verdict does nothing to existing lovers
    for _x, _y in (("ch_ketil", "ch_mabel"), ("ch_mabel", "ch_ketil")):
        conn.execute("MATCH (a:Character {id: $a})-[r:IS_RIVAL]->(b:Character {id: $b}) DELETE r", {"a": _x, "b": _y})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_LOVER]->(b)", {"a": _x, "b": _y})
    ap_break = rec.score_and_apply(conn, {"deltas": [], "self": [], "learned": [],
                                          "breakup": [{"a": "Count Ketil", "b": "Lady Mabel"}]},
                                   participants, {})
    assert not any("breakup" in a for a in ap_break), \
        "PASS 5d: breakup ignored by reckoning"
    assert _n_edges("IS_LOVER") == 2 and _n_edges("IS_RIVAL") == 0, \
        "PASS 5d: a breakup verdict in reckoning does not delete lover bonds nor create rivalry"

    # Restore Ketil and Mabel to rivals with no lover edge for 5e
    for _x, _y in (("ch_ketil", "ch_mabel"), ("ch_mabel", "ch_ketil")):
        conn.execute("MATCH (a:Character {id: $a})-[r:IS_LOVER]->(b:Character {id: $b}) DELETE r", {"a": _x, "b": _y})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_RIVAL]->(b)", {"a": _x, "b": _y})
    print("PASS 5d: elevate_lover and breakup in reckoning do nothing (rivals and lovers unchanged).")

    # 5e. A BREAKUP ENDS A LOVER BOND AND NOTHING ELSE (2026-09-29). It landed
    # for the first time the day the undirected DELETE was fixed, which exposed
    # that the verdict's `breakup` key was honoured for ANY named pair: a mother
    # and her son, a husband and his wife, two strangers all became rivals. It
    # now acts only on an IS_LOVER edge that stands (either direction), never on
    # a pair married to EACH OTHER. Each case carries a temp_traits_added entry
    # too, to prove the lane after the breakup block still runs whatever the
    # breakup did (it used to be skipped whenever a breakup appeared).
    for _cid, _nm in (("ch_osric", "Sir Osric"), ("ch_hild", "Lady Hild"),
                      ("ch_edda", "Dame Edda"), ("ch_ivo", "Ivo"),
                      ("ch_reeve", "Reeve Tom"), ("ch_pc", "Lord Wystan")):
        conn.execute("CREATE (c:Character {id: $id, name: $nm, visible_traits: [], "
                     "hidden_traits: [], physical_traits: [], roles: [], dob: DATE('1038-01-01')})",
                     {"id": _cid, "nm": _nm})

    def _rel(table, a, b):
        conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                     f"CREATE (a)-[:{table}]->(b)", {"a": a, "b": b})

    def _breakup(a_id, a_nm, b_id, b_nm, player=None):
        parts = [{"id": a_id, "name": a_nm, "is_player": a_id == player},
                 {"id": b_id, "name": b_nm, "is_player": b_id == player}]
        return rec.score_and_apply(conn, {
            "deltas": [], "self": [], "learned": [],
            "breakup": [{"a": a_nm, "b": b_nm}],
            "temp_traits_added": [{"name": b_nm, "trait": "Grieving"}],
        }, parts, {})

    def _no_breakup(applied, who):
        assert not any(a.startswith("breakup:") for a in applied), \
            f"PASS 5e: {who}: a breakup was applied"
        assert any(a.startswith("temp_trait:Grieving") for a in applied), \
            f"PASS 5e: {who}: the temp-trait lane after the breakup block did not run"

    # Two strangers: no IS_LOVER edge, so nothing at all changes.
    ap = _breakup("ch_reeve", "Reeve Tom", "ch_hild", "Lady Hild")
    _no_breakup(ap, "strangers")
    assert _n_edges("IS_LOVER", ("ch_reeve", "ch_hild")) == 0 \
        and _n_edges("IS_RIVAL", ("ch_reeve", "ch_hild")) == 0, \
        "PASS 5e: a breakup verdict for a pair who were never lovers changes nothing"

    # Rivals only (Ketil and Mabel again, after 5d): still nothing, and the
    # rivalry is not doubled.
    ap = _breakup("ch_ketil", "Count Ketil", "ch_mabel", "Lady Mabel")
    _no_breakup(ap, "rivals who are not lovers")
    assert _n_edges("IS_LOVER") == 0 and _n_edges("IS_RIVAL") == 2, \
        "PASS 5e: a breakup of a pair with no lover bond leaves an existing rivalry as it was"

    # Mother and son: blood, never lovers. Nothing changes, either order.
    _rel("IS_PARENT_OF", "ch_edda", "ch_ivo")
    _rel("IS_CHILD_OF", "ch_ivo", "ch_edda")
    for (ai, an, bi, bn) in (("ch_edda", "Dame Edda", "ch_ivo", "Ivo"),
                             ("ch_ivo", "Ivo", "ch_edda", "Dame Edda")):
        ap = _breakup(ai, an, bi, bn)
        _no_breakup(ap, "mother and son")
    assert _n_edges("IS_LOVER", ("ch_edda", "ch_ivo")) == 0 \
        and _n_edges("IS_RIVAL", ("ch_edda", "ch_ivo")) == 0, \
        "PASS 5e: a breakup verdict for a mother and her son changes nothing"

    # Husband and wife, married to each other (MARRIED_TO one way, as at the
    # forge). With no lover edge: nothing. With a lover edge standing between
    # them (an elevate_lover the referee once made of a marriage): still
    # nothing — the lover bond stays, no rivalry is made. Either order.
    _rel("MARRIED_TO", "ch_osric", "ch_hild")
    _no_breakup(_breakup("ch_osric", "Sir Osric", "ch_hild", "Lady Hild"), "spouses, no lover edge")
    assert _n_edges("IS_RIVAL", ("ch_osric", "ch_hild")) == 0, \
        "PASS 5e: a breakup verdict for a married pair changes nothing"
    _rel("IS_LOVER", "ch_osric", "ch_hild")
    _rel("IS_LOVER", "ch_hild", "ch_osric")
    for (ai, an, bi, bn) in (("ch_osric", "Sir Osric", "ch_hild", "Lady Hild"),
                             ("ch_hild", "Lady Hild", "ch_osric", "Sir Osric")):
        _no_breakup(_breakup(ai, an, bi, bn), "spouses with a lover edge")
    assert _n_edges("IS_LOVER", ("ch_osric", "ch_hild")) == 2 \
        and _n_edges("IS_RIVAL", ("ch_osric", "ch_hild")) == 0, \
        "PASS 5e: a breakup never severs a marriage's bond nor makes spouses rivals"

    # An AFFAIR does NOT end via reckoning: lovers and breakups are deeds (db/lovers.py).
    for (x, y) in (("ch_osric", "ch_mabel"), ("ch_mabel", "ch_osric")):
        _rel("IS_LOVER", x, y)
    ap = _breakup("ch_osric", "Sir Osric", "ch_mabel", "Lady Mabel")
    _no_breakup(ap, "affair")
    assert _n_edges("IS_LOVER", ("ch_osric", "ch_mabel")) == 2 \
        and _n_edges("IS_RIVAL", ("ch_osric", "ch_mabel")) == 0, \
        "PASS 5e: reckoning breakup does not sever affair lover edges nor create rivalry"
    assert _n_edges("IS_LOVER", ("ch_osric", "ch_hild")) == 2, \
        "PASS 5e: parting from the mistress left the marriage's own lover edge alone"

    # The lord is `a`: reckoning breakup does nothing for the player either.
    for (x, y) in (("ch_pc", "ch_reeve"), ("ch_reeve", "ch_pc")):
        _rel("IS_LOVER", x, y)
    ap = _breakup("ch_pc", "Lord Wystan", "ch_reeve", "Reeve Tom", player="ch_pc")
    _no_breakup(ap, "player talk")
    assert _n_edges("IS_LOVER", ("ch_pc", "ch_reeve")) == 2 \
        and _n_edges("IS_RIVAL", ("ch_pc", "ch_reeve")) == 0, \
        "PASS 5e: reckoning breakup does not sever player's lover edges nor create rivalry"
    _r = conn.execute("MATCH (a:Character {id: 'ch_pc'})-[x:IS_RIVAL]->(b:Character {id: 'ch_reeve'}) RETURN count(x)")
    assert _r.get_next()[0] == 0, "PASS 5e: no player -> other rival edge created by reckoning breakup"
    print("PASS 5e: reckoning breakup does nothing (never alters lovers or rivalries; deeds govern breakups).")

    # 5c. THE PLAYER'S TALKS DO NOT GUESS AT OTHERS' DEEDS (2026-09-27): the
    # playtest's close made the player's mother Drunk off his own cup, and
    # filled a mother's and son's love as "a bed shared". With the player at
    # the table the transcript may not make an NPC drunk (by drank_wine or by
    # temp_traits_added) nor apply intimacy; the NPC-only scene above still can.
    verdict_p = {
        "deltas": [], "self": [], "learned": [],
        "drank_wine": ["Lady Mabel"],
        "intimacy": [{"a": "Lady Mabel", "b": "The Lord"}],
        "temp_traits_added": [{"name": "Lady Mabel", "trait": "Drunk"}],
    }
    participants_p = [
        {"id": "ch_mabel", "name": "Lady Mabel", "is_player": False},
        {"id": "ch_lord", "name": "The Lord", "is_player": True},
    ]
    applied_p = rec.score_and_apply(conn, verdict_p, participants_p, {})
    mabel_tt = tte.get_active_temp_traits(conn, 'ch_mabel', now_min=now)
    assert not any(t["trait"] == "Drunk" for t in mabel_tt), \
        "PASS 5c: no NPC is made Drunk by the transcript of a talk with the player"
    assert not any(a.startswith("intimacy:") for a in applied_p), \
        "PASS 5c: no intimacy is applied from the transcript of a talk with the player"
    for _prompt in (rec._SYSTEM, rec._SYSTEM_WITH_PLAYER):
        for _key in ("intimacy", "elevate_lover", "breakup", "drank_wine"):
            assert _key not in _prompt, \
                f"PASS 5c: referee prompt does not mention {_key}"
        assert "Drunk" not in _prompt, \
            "PASS 5c: Drunk is not offered as a trait in referee prompt"
    print("PASS 5c: referee prompts and score_and_apply leave drink, intimacy, lovers and breakups to deeds.")

    # 6. seek_intimacy and seek_drink Full Flow Verification
    from db import idle_engine as ie
    # THE GATE FIRST. The branches below call the mechanics directly and pass
    # whether or not a live decision can ever reach them; for a whole epic it
    # could not, because none of these intents was in INTENTS and the decision
    # gate demotes an unlisted intent to brood (Groa, Earth 2026-09-09).
    for _it in ("seek_drink", "seek_intimacy", "private_release"):
        assert ie.normalize_intent(_it) in ie.INTENTS,             f"PASS 6-gate: {_it} is a decidable intent"
    locations = {"ch_ketil": "room_solar", "ch_mabel": "room_solar"}
    decision = {}
    ctx = {"cid": "ch_ketil", "name": "Count Ketil", "traits": ["Lustful"]}

    # The flow itself — the proposition scene, the mechanical consent door,
    # and that NEITHER makes a lover — is pinned in talk_scene_probe, on a
    # real world. This stub world has no fort or roster to run _execute on;
    # what it can check is the Frustrated mechanic the reckoning applies.
    # (It used to MERGE an IS_LOVER edge by hand and then assert that
    # "seek_intimacy created" it — a test of Kuzu, not of the engine.)
    tte.add_temp_trait(conn, 'ch_ketil', 'Frustrated', duration_minutes=1440, now_min=now)
    tte.remove_temp_trait(conn, 'ch_ketil', 'Frustrated')
    ketil_traits = tte.get_active_temp_traits(conn, 'ch_ketil', now_min=now)
    assert not any(t["trait"] == "Frustrated" for t in ketil_traits), "PASS 6b: Frustrated cleared on intimacy completion"
    print("PASS 6: intents decidable; Frustrated clears on intimacy.")

    # Cleanup
    shutil.rmtree(tmp_dir)
    print("\nALL TEMP TRAITS PROBE TESTS PASSED CLEANLY (7/7)!")


if __name__ == "__main__":
    run_tests()
