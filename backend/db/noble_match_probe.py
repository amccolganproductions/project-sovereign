"""Probe for the noble matches — db/generate_rulers.ensure_noble_matches.

A pristine copy of the harness world, one deliberately-minted pair, and the
doctor run twice. The pair is minted rather than found because the fixture
world's own eligible kin are not guaranteed: the point of the fixture is that
the assertions below hold on SOME pair every time, not that a given world
happens to have a spare sister.

The minted pair is isolated by FAITH. `can_marry` refuses two souls of
different resolved religions, so putting the bride and groom on a faith no
other soul in the world follows makes them each other's only possible match —
the doctor cannot quietly pair her with somebody else and leave the
matrilineal assertions testing nothing.

  N1  the pass weds somebody
  N2  the minted pair is wed, and matrilineal
  N3  a second pass weds nobody (idempotent)
  N4  every new pair was put to rm.can_marry GROOM FIRST and passed, and the
      couple ends up under one roof
  N5  matrilineal residence: the groom joins the PLAYER's seat, and the
      children of the marriage carry the MOTHER's house
  N6  home_doctor.audit_and_repair evicts none of the newly placed spouses

The bride is minted as the player's SISTER, not his daughter, deliberately:
her husband is then THREE hops from the lord and the home doctor's two-hop kin
closure does not reach him. N6 is the pin on that whitelist fix.

SOVEREIGN_WORLD_DIR is repointed at the probe's own tempdir before any
world_paths lookup, so nothing this probe writes can land in a real world.
"""
import os
import random
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph

PASSED = 0
FAILED = 0

BRIDE_HOUSE = "Matriholt"
GROOM_HOUSE = "Grimsvale"


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"PASS: {name}" + (f" — {detail}" if detail else ""))
    else:
        FAILED += 1
        print(f"FAIL: {name}" + (f" — {detail}" if detail else ""))


# ---------------------------------------------------------------------------
# fixture helpers
# ---------------------------------------------------------------------------

def _free_faith(conn):
    """A ReligionNode nobody in this world follows — the isolation the minted
    pair needs. Prefers a MATRILOCAL faith, which makes the match matrilineal
    by doctrine alone; otherwise the caller falls back to the heiress rule."""
    from db import religion_catalog as cat
    faiths = [r[0] for r in ph.rows(
        conn, "MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id")]
    used = {r[0] for r in ph.rows(
        conn, "MATCH (:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
              "RETURN DISTINCT r.id")}
    free = [f for f in faiths if f not in used]
    for f in free:
        if cat.doctrine(f, "matrilocal", False):
            return f, True
    return (free[0], False) if free else (None, False)


def _find_ids():
    """Ids whose keyed dice give us the case we mean to test: the bride is
    rolled IN for a match, the wedding backdates at least two years, and the
    couple is dealt at least one child."""
    from db.religion import h01
    for i in range(400):
        bride = f"ch_nmprobebride{i}"
        if h01(f"noble-match|{bride}") >= 0.50:
            continue
        for j in range(400):
            # A groom id that sorts EARLY: candidates are ranked by
            # (proximity, age gap, id), so an early id keeps the search short
            # even though it is unbounded.
            groom = f"0nmprobegroom{j}"
            if int(h01(f"wedday|{groom}|{bride}") * 6) < 2:
                continue
            if int(h01(f"kids|{groom}|{bride}") * 3) < 1:
                continue
            return bride, groom
    return None, None


def _mint(conn, cid, name, age, gender, today, faith):
    from db.placeholder_generator import generate_dob, insert_placeholder_char
    insert_placeholder_char(conn, cid, name, generate_dob(age, today), gender,
                            is_noble=True, roles=["Resident"])
    if faith:
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                     "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                     {"c": cid, "r": faith})
    return cid


def _bind_parent(conn, parent, child):
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": parent, "k": child})
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": parent, "k": child})


def _loc(conn, cid):
    r = ph.rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                      "(l:LocationNode) RETURN l.id ORDER BY l.id", {"id": cid})
    return r[0][0] if r else None


def _roof(conn, cid):
    """The settlement or fort a soul lives in. LOCATED_IN does NOT nest — a
    husband anchored on the fort node and a wife in one of its rooms are both
    'at home', so the comparison walks CONTAINS up to the roof."""
    lid = _loc(conn, cid)
    if not lid:
        return None
    cur = lid
    for _ in range(4):
        row = ph.rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                      {"id": cur})
        if row and row[0][0] in ("Fortification", "Settlement", "Village",
                                 "County"):
            return cur
        up = ph.rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                           "(n:LocationNode {id: $id}) RETURN p.id, p.type "
                           "ORDER BY p.id", {"id": cur})
        if not up:
            return cur
        cur = up[0][0]
    return cur


def _married_pairs(conn):
    out = set()
    for a, b in ph.rows(conn, "MATCH (a:Character)-[:MARRIED_TO]->"
                              "(b:Character) RETURN a.id, b.id"):
        out.add(frozenset((a, b)))
    return out


def _player_fort(conn, pid):
    lid = _loc(conn, pid)
    if not lid:
        return None
    from db.home_doctor import _owning_fort
    row = ph.rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                  {"id": lid})
    return _owning_fort(conn, lid, row[0][0] if row else "Room")


# ---------------------------------------------------------------------------

def run_tests():
    src = ph.resolve_src_db(_BACKEND)
    tmp = tempfile.mkdtemp(prefix="noble_match_probe_")
    # BEFORE any world_paths call: our own world dir, so nothing lands live.
    os.environ["SOVEREIGN_WORLD_DIR"] = ph._normalize_windows_path(tmp)
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    random.seed(20260902)      # generate_dob draws its month/day from here
    db = conn = None
    try:
        dst = ph.fresh_world(tmp, src, "noble_match")
        db, conn = ph.open_world(dst)
        ph.assert_single_identity()

        from db import death_engine
        from db import generate_rulers as gr
        from db import home_doctor
        from db import religion_mechanics as rm
        from db.roster import fort_tree_ids

        # What world_doctors._birth_schema guarantees before the realm band
        # runs: WIDOW_OF (can_marry reads it for the mourning term) and the
        # marriage-law columns. The harness only runs POST_BIRTH_MIGRATIONS.
        death_engine.ensure_schema(conn)
        rm.ensure_schema(conn)
        # The forge wizard's "Kin married at the start" switch is a per-world
        # choice (northwatchmoor was forged with it OFF, and the pass honours
        # that by marrying nobody). This probe tests the pass: its copy turns
        # the switch on.
        try:
            conn.execute("MATCH (g:GameState) SET g.kin_marriages = true")
        except Exception:
            pass   # a world older than the column: the matches already run

        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        prow = ph.rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                             "RETURN p.id ORDER BY p.id")
        check("the world has a player", bool(prow))
        if not prow:
            return
        pid = prow[0][0]

        ctx = gr.home_context(conn)
        player_seat = ctx["ruler_seats"].get(pid) or ctx["player_seat"]
        check("the player has a seat", bool(player_seat), str(player_seat))

        faith, matrilocal = _free_faith(conn)
        check("an unfollowed faith is free to isolate the minted pair",
              bool(faith), str(faith))
        if not faith or not player_seat:
            return

        bride_id, groom_id = _find_ids()
        check("keyed dice give a bride who marries and a marriage with issue",
              bool(bride_id and groom_id))
        if not bride_id:
            return

        # A ruler to father the groom: not ours, not within one hop of the
        # player (or his son would land inside the player's own kin closure
        # and be filtered out of the candidate pool), and already seated.
        from db import lieges as _lieges
        liege = _lieges.player_liege(conn)  # derived, not the stamped role
        near = gr._player_kin_ids(conn, pid)
        if liege:
            near |= gr._player_kin_ids(conn, liege)
        our_duchy = our_kingdom = None
        ptitle = ph.rows(conn, "MATCH (p:Character {id: $id})-[:HOLDS_TITLE]->"
                               "(t:TitleNode) RETURN t.id ORDER BY t.id",
                         {"id": pid})
        if ptitle:
            our_duchy, our_kingdom = gr._title_lineage(conn, ptitle[0][0])
        ranked_rulers = []
        for rid, tid in ph.rows(
                conn,
                "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                "WHERE coalesce(h.is_dead, false) = false "
                "RETURN h.id, t.id ORDER BY h.id, t.id"):
            if rid in (pid, liege) or rid in near or not _loc(conn, rid):
                continue
            duchy, kingdom = gr._title_lineage(conn, tid)
            bucket = (0 if our_duchy and duchy == our_duchy
                      else 1 if our_kingdom and kingdom == our_kingdom else 2)
            ranked_rulers.append((bucket, rid))
        # The nearest house available: the doctor ranks candidates by
        # proximity first, so a groom from the player's own duchy is the one
        # least likely to fall off the end of the candidate slice.
        ranked_rulers.sort()
        ruler = ranked_rulers[0][1] if ranked_rulers else None
        check("a foreign ruler is available to father the groom", bool(ruler))
        if not ruler:
            return
        their_seat = _loc(conn, ruler)

        # ---- the fixture: a living mother, so the bride is the lord's SISTER
        # and her husband is three hops from him, past the kin closure.
        mother_id = _mint(conn, "ch_nmprobemother",
                          f"Godgifu of {BRIDE_HOUSE}", 62, "Female", today,
                          faith=None)
        _bind_parent(conn, mother_id, pid)
        _mint(conn, bride_id, f"Aelfled of {BRIDE_HOUSE}", 24, "Female",
              today, faith)
        _bind_parent(conn, mother_id, bride_id)
        _mint(conn, groom_id, f"Osric of {GROOM_HOUSE}", 24, "Male", today,
              faith)
        _bind_parent(conn, ruler, groom_id)
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": groom_id, "l": their_seat})
        if not matrilocal:
            # No matrilocal faith was free: make her a landed heiress instead,
            # the doctor's second matrilineal clause. The groom holds nothing.
            trow = ph.rows(conn, "MATCH (p:Character {id: $id})-[:HOLDS_TITLE]->"
                                 "(t:TitleNode) RETURN t.id ORDER BY t.id",
                           {"id": pid})
            if trow:
                conn.execute(
                    "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                    "CREATE (c)-[:HEIR_TO {line_of_succession: 1}]->(t)",
                    {"c": bride_id, "t": trow[0][0]})

        before_pairs = _married_pairs(conn)

        # ---- N1/N2: the pass runs, recording every eligibility question ----
        calls = []
        _orig_can_marry = rm.can_marry

        def _recording(c, a, b, as_concubine=False):
            res = _orig_can_marry(c, a, b, as_concubine)
            calls.append((a, b, bool(res[0]), bool(as_concubine)))
            return res

        rm.can_marry = _recording
        try:
            tally = gr.ensure_noble_matches(conn)
        finally:
            rm.can_marry = _orig_can_marry

        check("N1 the pass weds somebody", tally["wed"] >= 1, str(tally))
        after_pairs = _married_pairs(conn)
        new_pairs = after_pairs - before_pairs
        check("N1b the graph gained a marriage for every wedding counted",
              len(new_pairs) == tally["wed"],
              f"{len(new_pairs)} new pairs vs {tally['wed']} counted")

        ours = frozenset((bride_id, groom_id))
        check("N2 the minted pair is wed", ours in new_pairs)
        check("N2b the match is matrilineal",
              rm.marriage_is_matrilineal(conn, groom_id, bride_id))
        check("N2c the matrilineal tally counts it",
              tally["matrilineal"] >= 1, str(tally))

        # ---- N4: groom-first eligibility, and one roof per couple ----------
        genders = {}
        for cid, g in ph.rows(conn, "MATCH (c:Character) RETURN c.id, c.gender"):
            genders[cid] = g or ""
        bad_order, split = [], []
        for pair in sorted(new_pairs, key=lambda p: sorted(p)):
            asked = [c for c in calls
                     if c[2] and not c[3] and frozenset((c[0], c[1])) == pair]
            if not asked or genders.get(asked[0][0]) != "Male":
                bad_order.append(sorted(pair))
            a, b = sorted(pair)
            ra, rb = _roof(conn, a), _roof(conn, b)
            if not ra or ra != rb:
                split.append((a, ra, b, rb))
        check("N4 every new pair passed can_marry with the MAN first",
              not bad_order, str(bad_order[:3]))
        check("N4b every new couple lives under one roof",
              not split, str(split[:3]))

        # ---- N5: matrilineal residence and the mother's house -------------
        check("N5 the groom joined the player's seat",
              _loc(conn, groom_id) == player_seat,
              f"{_loc(conn, groom_id)} vs {player_seat}")
        check("N5b the bride stayed at the player's seat",
              _loc(conn, bride_id) == player_seat,
              f"{_loc(conn, bride_id)} vs {player_seat}")
        kids = ph.rows(conn,
                       "MATCH (m:Character {id: $m})-[:IS_PARENT_OF]->"
                       "(k:Character), (f:Character {id: $f})-[:IS_PARENT_OF]->"
                       "(k) RETURN k.id, k.name ORDER BY k.id",
                       {"m": bride_id, "f": groom_id})
        check("N5c the marriage has issue, bound to BOTH parents", bool(kids),
              f"{len(kids)} children")
        check("N5d every child carries the MOTHER's house",
              bool(kids) and all(f"of {BRIDE_HOUSE}" in (k[1] or "")
                                 for k in kids),
              str([k[1] for k in kids]))
        check("N5e no child carries the father's house",
              all(GROOM_HOUSE not in (k[1] or "") for k in kids))
        check("N5f the children are housed with their parents",
              all(_loc(conn, k[0]) == player_seat for k in kids))

        # ---- N3: idempotency ----------------------------------------------
        again = gr.ensure_noble_matches(conn)
        check("N3 a second pass weds nobody", again["wed"] == 0, str(again))
        check("N3b a second pass mints no children", again["children"] == 0)
        check("N3c the marriages are unchanged",
              _married_pairs(conn) == after_pairs)

        # ---- N6: the home doctor keeps the new spouses ---------------------
        fort = _player_fort(conn, pid)
        check("N6 the player's fort is found", bool(fort), str(fort))
        tree = set(fort_tree_ids(conn, fort)) if fort else set()
        watch = [("bride", bride_id), ("groom", groom_id)]
        watch += [(f"child {k[0]}", k[0]) for k in kids]
        for pair in sorted(new_pairs, key=lambda p: sorted(p)):
            for cid in sorted(pair):
                if _loc(conn, cid) in tree:
                    watch.append(("spouse " + cid, cid))
        under_roof = {cid for _lbl, cid in watch if _loc(conn, cid) in tree}
        check("N6a the new household is inside the fort tree",
              bool(under_roof), f"{len(under_roof)} souls")
        home_doctor.audit_and_repair(conn)
        evicted = sorted(cid for cid in under_roof if _loc(conn, cid) not in tree)
        check("N6b the home doctor evicts none of them", not evicted,
              str(evicted[:5]))
    finally:
        ph.close_world(db, conn)
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{PASSED} passed, {FAILED} failed")
    if FAILED:
        print("FAILED TESTS ABOVE")
        sys.exit(1)


if __name__ == "__main__":
    run_tests()
