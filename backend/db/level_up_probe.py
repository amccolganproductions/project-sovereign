"""Probe for the second birthday — db/level_up.py and the lifecycle pass that
calls it.

A pristine copy of the harness world, one minted infant, and the two days
either side of her INFANT_AGE birthday driven through
lifecycle_engine._run_day. LLM OFF and the painters OFF throughout: the
repaint is only ever ENQUEUED, never drained (the GPU contract), and the
probe asserts the queue rather than a PNG.

SOVEREIGN_WORLD_DIR is repointed at the probe's own tempdir before any
world_paths lookup — otherwise portraits_dir() resolves to the ACTIVE world
and the dummy likeness this probe writes would land in the player's game.
"""
import datetime
import json
import os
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

# Clothes are values (clothes-values epic): the infant's clothing is the
# sentence derived from a swaddling roll, not one fixed string.
SWADDLING = "swaddling"


def check(name, cond):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"PASS: {name}")
    else:
        FAILED += 1
        print(f"FAIL: {name}")


def _minus_years(d, years):
    """The same calendar day, `years` earlier. 29 Feb steps back to the 28th
    so the birthday arithmetic has a day to land on every year."""
    day = 28 if (d.month, d.day) == (2, 29) else d.day
    return datetime.date(d.year - years, d.month, day)


def _set_date(conn, day_ord):
    """Move the world clock with the pass. daily_pass is driven BY the calendar
    in play, and the wardrobe reads GameState.current_date for every age it
    reckons — a probe that advances day_ord alone leaves a two-year-old still
    an infant in the eyes of ensure_outfits."""
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": datetime.date.fromordinal(day_ord)})


def _mint_infant(conn, mother, dob):
    """A newborn exactly as _give_birth mints one: thin sheet, placeholder
    flag, Resident role, the mother's roof, and the kin edges that tell the
    catch-up she is a real child and not masked staff."""
    from db.placeholder_generator import insert_placeholder_char
    cid = "ch_levelupprobe"
    insert_placeholder_char(conn, cid, "Aelfgifu of Probe", dob, "Female",
                            is_noble=True, roles=["Resident"])
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": mother, "k": cid})
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": mother, "k": cid})
    loc = ph.rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                        "(l:LocationNode) RETURN l.id", {"id": mother})
    if loc:
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)",
                     {"id": cid, "l": loc[0][0]})
    return cid


def _sheet(conn, cid):
    r = ph.rows(conn,
                "MATCH (c:Character {id: $id}) RETURN c.visible_traits, "
                "c.values, coalesce(c.soul, ''), coalesce(c.clothing, ''), "
                "coalesce(c.is_placeholder, false), coalesce(c.outlook, -1)",
                {"id": cid})
    if not r:
        return None
    row = r[0]
    return {"traits": list(row[0] or []), "values": list(row[1] or []),
            "soul": row[2] or "", "clothing": row[3] or "",
            "placeholder": bool(row[4]), "outlook": row[5]}


def run_tests():
    src = ph.resolve_src_db(_BACKEND)
    tmp = tempfile.mkdtemp(prefix="level_up_probe_")
    # BEFORE any world_paths call: our own world dir, our own portraits dir.
    os.environ["SOVEREIGN_WORLD_DIR"] = ph._normalize_windows_path(tmp)
    db = conn = None
    try:
        dst = ph.fresh_world(tmp, src, "level_up")
        db, conn = ph.open_world(dst)
        ph.wire(conn)

        from db import lifecycle_engine as le
        from db import level_up as lu
        from db import portrait as portrait_mod
        import portrait_engine as pe

        le.configure(conn)
        pe.ensure_column(conn)
        os.makedirs(os.path.join(tmp, "assets", "portraits"), exist_ok=True)

        # The painters are OFF on this machine as far as the world knows; the
        # probe is testing the ARCHIVE + ENQUEUE, not the GPU gate.
        pe.may_paint = lambda _c, _cid: True
        pe.machine_enabled = lambda refresh=False: True

        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        mums = ph.rows(conn,
                       "MATCH (c:Character) WHERE coalesce(c.is_dead, false) "
                       "= false AND c.gender = 'Female' AND c.dob IS NOT NULL "
                       "RETURN c.id ORDER BY c.id")
        check("world has a living woman to mother the probe child", bool(mums))
        if not mums:
            return
        mother = mums[0][0]

        dob = _minus_years(today, 1)                 # one year old today
        cid = _mint_infant(conn, mother, dob)
        bday = datetime.date(dob.year + 2, dob.month, dob.day).toordinal()

        # Dress her as the world would: the infant sentence, from the ONE
        # wardrobe door.
        portrait_mod.ensure_outfits(conn)
        before = _sheet(conn, cid)
        check("a newborn is minted with no visible traits",
              before is not None and before["traits"] == [])
        check("a newborn is minted with no values", before["values"] == [])
        check("a newborn wears swaddling bands",
              SWADDLING in before["clothing"].lower())

        # A cradle likeness on disk, so the archive path is exercised.
        for p in (pe.portrait_path(cid), pe.avatar_path(cid)):
            with open(p, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n cradle")
        check("cradle likeness is on disk before the birthday",
              pe.is_painted(cid))
        rerolls_before = json.dumps(pe._load_rerolls(conn), sort_keys=True)

        state = le._load_state(conn)

        # --- the day BEFORE her second birthday ---------------------------
        eve_events = []
        _set_date(conn, bday - 1)
        le._run_day(conn, bday - 1, eve_events, state)
        eve = _sheet(conn, cid)
        check("the day before, she is still a babe in arms",
              eve["traits"] == [])
        check("the day before, her likeness is untouched", pe.is_painted(cid))

        # --- the birthday itself ------------------------------------------
        # The word of it goes through the word door (db/word.py) — record
        # what is handed to it (the door itself may send no word at all if
        # the child's house has no tie to the lord).
        from db import word as _word
        _handed = []
        _orig_send = _word.send_word

        def _spy(conn_, **kw):
            _handed.append(kw)
            return _orig_send(conn_, **kw)
        _word.send_word = _spy
        events = []
        _set_date(conn, bday)
        le._run_day(conn, bday, events, state)
        after = _sheet(conn, cid)

        check("the birthday rolls three visible traits",
              len(after["traits"]) == 3)
        check("the birthday rolls values", bool(after["values"]))
        check("the birthday rolls an outlook", after["outlook"] >= 0)
        check("the soul sheet is cleared for a fresh write",
              after["soul"] == "")
        check("the enrichment door is re-opened (is_placeholder)",
              after["placeholder"] is True)
        check("she is out of the swaddling bands",
              bool(after["clothing"]) and SWADDLING not in after["clothing"].lower())
        check("the cradle likeness is archived to _prev",
              not os.path.exists(pe.avatar_path(cid))
              and os.path.exists(pe.prev_avatar_path(cid))
              and os.path.exists(pe.prev_portrait_path(cid)))
        check("she is queued for a repaint", cid in pe._load_queue(conn))
        check("the dynasty seed stands (portrait_rerolls untouched)",
              json.dumps(pe._load_rerolls(conn), sort_keys=True)
              == rerolls_before)
        check("the day is word, not a banner (no feed line)",
              not any("first words" in str(e) for e in events))
        check("the birthday is handed to the word door",
              any(k.get("kind") == "first_words" and cid in
                  (k.get("subjects") or []) for k in _handed))

        # --- idempotence ---------------------------------------------------
        again = lu.level_up_child(conn, cid, bday, events)
        check("a second level-up is a no-op",
              again.get("ok") is True and again.get("already") is True)
        repeat = _sheet(conn, cid)
        check("the replay leaves her traits exactly as they were",
              repeat["traits"] == after["traits"]
              and repeat["values"] == after["values"])

        # --- determinism ----------------------------------------------------
        import random
        from db import generator as gen
        vis2, _v2, _o2 = gen.roll_personality(
            le.INFANT_AGE, rng=random.Random(f"levelup:{cid}"))
        check("the nature is deterministic per soul", vis2 == after["traits"])

        # --- the catch-up: a child already past two with a blank sheet -----
        # Exactly two — the only year a MISSED birthday can leave a soul in.
        old_dob = _minus_years(datetime.date.fromordinal(bday + 1 - 20), 2)
        from db.placeholder_generator import insert_placeholder_char
        old_cid = "ch_levelupprobe2"
        insert_placeholder_char(conn, old_cid, "Wulfric of Probe", old_dob,
                                "Male", is_noble=True, roles=["Resident"])
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                     "CREATE (k)-[:IS_CHILD_OF]->(p)",
                     {"p": mother, "k": old_cid})
        # A masked LOD placeholder: blank traits, no kin edge — must stay blank.
        lod_cid = "ch_levelupprobelod"
        insert_placeholder_char(conn, lod_cid, "A Serving Man", old_dob,
                                "Male", roles=["Resident"])

        # A kin-edged thin two-year-old whose second birthday came BEFORE the
        # world's first day: the forge minted him thin at two (the commoner
        # families and the distant houses both do, WITH kin edges). No
        # birthday was missed, so he must stay blank — and say nothing. On
        # 2026-09-23 the first tick of a fresh world spoke "...is two years
        # old today and has his first words" for twenty-six of these at once.
        # The world "opened" 30 days before the heal day: Wulfric's birthday
        # (19 days back) falls inside its life, this one's (40 back) before it.
        state["first_day"] = bday + 1 - 30
        pre_dob = _minus_years(datetime.date.fromordinal(bday + 1 - 40), 2)
        pre_cid = "ch_levelupprobepre"
        insert_placeholder_char(conn, pre_cid, "Eadric of Probe", pre_dob,
                                "Male", is_noble=True, roles=["Resident"])
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                     "CREATE (k)-[:IS_CHILD_OF]->(p)",
                     {"p": mother, "k": pre_cid})

        catch_events = []
        _set_date(conn, bday + 1)
        le._run_day(conn, bday + 1, catch_events, state)
        old_after = _sheet(conn, old_cid)
        lod_after = _sheet(conn, lod_cid)
        pre_after = _sheet(conn, pre_cid)
        check("the catch-up heals a real child left blank",
              len(old_after["traits"]) == 3)
        check("the catch-up heal is silent (a heal is never news)",
              not any("Wulfric of Probe" in str(e) for e in catch_events)
              and not any(old_cid in (k.get("subjects") or [])
                          for k in _handed))
        check("the catch-up leaves an LOD placeholder blank",
              lod_after["traits"] == [])
        check("a two-year-old forged thin before the world's first day "
              "stays blank", pre_after["traits"] == [])
        check("...and no birthday is spoken for him",
              not any("Eadric of Probe" in str(e) for e in catch_events))

        # --- the first-day stamp -------------------------------------------
        # daily_pass stamps the world's first reckoned day on the pass that
        # finds the cursor at zero, and never moves it after.
        le._save_state(conn, {})
        stamp_ord = bday + 2
        _set_date(conn, stamp_ord)
        le.daily_pass(conn, stamp_ord, [])
        stamped = le._load_state(conn)
        check("a cursor-zero pass stamps first_day as the day it reckons",
              stamped.get("first_day") == stamp_ord)
        _set_date(conn, stamp_ord + 1)
        le.daily_pass(conn, stamp_ord + 1, [])
        check("the next day's pass leaves first_day where it was",
              le._load_state(conn).get("first_day") == stamp_ord)
        check("a world that never stamped falls back to START_DATE",
              le._world_first_day({}) == datetime.date(1066, 1, 1).toordinal())
    finally:
        ph.close_world(db, conn)
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{PASSED} passed, {FAILED} failed")
    if FAILED:
        print("FAILED TESTS ABOVE")
        sys.exit(1)


if __name__ == "__main__":
    run_tests()
