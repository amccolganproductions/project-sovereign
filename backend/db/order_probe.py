"""
Headless standing-orders probe (order_engine) + household-recognition checks.

Asserts what the live incident showed missing:
  O1  ENGINE      — give/active/expire/prune/clear/latest-wins, minute clamps.
  O2  PLACES      — 'this room' resolves to the speaker's room; a named fort
                    room resolves by name; junk resolves to nothing.
  O3  AVOID       — ordered out of a room, the castle pass does NOT stand
                    them back at their scheduled post ("back in three
                    minutes"); when the order runs out, the rota reclaims
                    them.
  O4  GOTO        — ordered to a room, the pass stands them THERE, duty
                    notwithstanding; expiry hands them back to the rota.
  O5  IDLE        — an order-bound soul's idle turn is obedience (brood in
                    place), never work/unwind wandering.
  N1  LABELS      — household staff read as their trade ("A handmaid"),
                    never as the payroll ("A household").
  N2  RECOGNITION — a placeholder handmaid of the lord's own fort KNOWS her
                    lord on sight (perceived_player), and the household seed
                    writes the staff->lord name edge; a stray stranger
                    stays a stranger.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\order_probe.py
Optionally SOVEREIGN_PROBE_SRC_DB points at a different world.kuzu.
"""
import os
import random
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_fixtures  # noqa: E402
import kuzu  # noqa: E402

BACKEND = os.path.join(os.path.dirname(__file__), "..")
SRC_DB = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or os.path.join(
    BACKEND, "worlds", "legacy", "world.kuzu")
# Scratch lives in the per-probe dir the runner hands out
# (SOVEREIGN_PROBE_WORK_DIR), so parallel jobs and concurrent runs never
# share it and a green run leaves no litter behind.
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or os.path.dirname(__file__), "order_probe_tmp")

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def fresh_world(tag):
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    return dst


def open_world(path):
    db = kuzu.Database(path)
    conn = kuzu.Connection(db)
    from db import schema as _schema
    _schema.ensure_migrations(conn)
    return db, conn


def close_world(db, conn):
    try:
        conn.close()
    except Exception:
        pass
    try:
        db.close()
    except Exception:
        pass


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def wire(conn):
    import tick_engine
    locations = {}
    tick_engine.configure(conn, None, lambda: locations)
    return locations


def world_ids(conn):
    pid = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id")[0][0]
    from db import post_engine as pe
    return pid, pe.place_of_char(conn, pid)


def fort_rooms_of(conn, fort_id):
    return [r[0] for r in rows(conn, """
        MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
              -[:CONTAINS]->(r:LocationNode)
        WHERE b.type = 'Structure' AND r.type = 'Room'
        RETURN r.id ORDER BY r.id""", {"f": fort_id})]


def run_pass(conn, locations, fort, hour, seed=1):
    import tick_engine
    events = []
    tick_engine._castle_pass(fort, hour, "probe-day", locations, set(),
                             events, random.Random(seed))
    return events


def main():
    print(f"source world: {SRC_DB}")
    db, conn = open_world(fresh_world("orders"))
    try:
        locations = wire(conn)
        from db import drama_engine as de
        from db import idle_engine as ie
        from db import order_engine as oe
        from db import name_knowledge as nk

        pid, fort = world_ids(conn)
        roster = de._load_roster(conn, fort)
        now = de.now_abs(conn)

        # ---------------- O1: the engine itself -------------------------
        oe.ensure_schema(conn)
        rec = oe.give_order(conn, "cid_x", "avoid", "room_r", "Test Room",
                            60, now, by_cid=pid)
        check("O1a order recorded with until=now+60",
              rec and rec["until"] == now + 60)
        check("O1b active while live",
              oe.active_order(conn, "cid_x", now + 59) is not None)
        check("O1c inactive at expiry",
              oe.active_order(conn, "cid_x", now + 60) is None)
        rec2 = oe.give_order(conn, "cid_x", "goto", "room_g", "Other Room",
                             99999, now)
        check("O1d latest wins and minutes clamp",
              rec2["kind"] == "goto"
              and rec2["until"] - now == oe.MAX_MINUTES)
        g, a = oe.orders_for_pass(conn, now + 1)
        check("O1e pass split sees the goto", g.get("cid_x") == "room_g"
              and not a)
        g, a = oe.orders_for_pass(conn, now + oe.MAX_MINUTES + 1)
        check("O1f expired orders pruned", not g and not a
              and not oe._load(conn))
        rec3 = oe.give_order(conn, "cid_y", "avoid", "room_r", "Test Room",
                             1, now)
        check("O1g minute floor", rec3["until"] - now == oe.MIN_MINUTES)
        oe.clear(conn, "cid_y")
        check("O1h clear removes", oe.active_order(conn, "cid_y", now) is None)

        # ---------------- O2: place resolution --------------------------
        all_rooms = fort_rooms_of(conn, fort)
        if not all_rooms:
            raise SystemExit("probe needs a fort with rooms")
        r0 = all_rooms[0]
        rid, rname = oe.resolve_place(conn, "this room", r0, fort)
        check("O2a 'this room' is the speaker's room", rid == r0)
        # A real room, matched by its own name. The name must be UNIQUE in
        # the fort (2026-09-22): the probe took the last room by id, which in
        # the testbed keep is one of SIX rooms called "Stairs", so "the Stairs"
        # rightly resolved to another of them and O2b sat in the baseline as
        # a known failure. Which of six namesakes a bare name means is not
        # what O2b asks.
        _names = {r: (rows(conn, "MATCH (l:LocationNode {id: $id}) "
                                 "RETURN l.name", {"id": r})[0][0] or "")
                  for r in all_rooms}
        _counts = {}
        for _n in _names.values():
            _counts[_n.lower()] = _counts.get(_n.lower(), 0) + 1
        _unique = [r for r in all_rooms
                   if _names[r] and _counts[_names[r].lower()] == 1]
        target = _unique[-1] if _unique else all_rooms[-1]
        target_name = _names[target]
        rid2, _ = oe.resolve_place(conn, f"the {target_name}", r0, fort)
        check("O2b named fort room resolves", rid2 == target)
        rid3, _ = oe.resolve_place(conn, "the moon", r0, fort)
        check("O2c junk resolves to nothing", rid3 is None)
        # Occupant-named places: "<Given>'s lodgings" is where she sleeps —
        # typos and all ("Elfgihu" for "Elfgifu", the live-play spelling).
        # Pick a pair that does not collide with an existing resident of this
        # keep (Elfgifu is in FEMALE_NAMES, so a generated keep may house one).
        import datetime as _dt
        import difflib as _difflib
        from db import placeholder_generator as _pg
        _fort_names = set()
        for _q in (
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->"
            "(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) RETURN c.name",
            "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $f}) "
            "RETURN c.name",
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->"
            "(r:LocationNode)<-[:LOCATED_IN]-(c:Character) RETURN c.name",
        ):
            for (_cn,) in rows(conn, _q, {"f": fort}):
                if _cn:
                    _fort_names.add(_cn.lower())
        _room_lows = {_n.lower() for _n in _names.values() if _n}
        _fort_toks = [t for fn in _fort_names for t in fn.split() if len(t) >= 3]
        _CAND_LADIES = (
            ("Elfgifu", "Elfgihu"),
            ("Cwenburh", "Cwenbruh"),
            ("Sunngifu", "Sunngihu"),
            ("Frithuswith", "Frithuswih"),
            ("Merewenna", "Merewena"),
            ("Beorhtgifu", "Beorhtgihu"),
            ("Leofgifu", "Leofgihu"),
            ("Cynewynn", "Cynewinn"),
            ("Eormengild", "Eormenglid"),
        )
        lady_given, lady_typo = _CAND_LADIES[-1]
        for _g, _t in _CAND_LADIES:
            _gl, _tl = _g.lower(), _t.lower()
            if any(_gl in fn or _tl in fn for fn in _fort_names):
                continue
            if any(_gl in rn or _tl in rn for rn in _room_lows):
                continue
            if (_difflib.get_close_matches(_gl, _fort_toks, n=1, cutoff=0.72)
                    or _difflib.get_close_matches(_tl, _fort_toks, n=1, cutoff=0.72)):
                continue
            lady_given, lady_typo = _g, _t
            break
        lady_surname = next(
            (s for s in ("Shepherd", "Cartwright", "Underhill", "Bridger",
                         "Atwood", "Forester", "Wyndham")
             if not any(s.lower() in fn for fn in _fort_names)
             and not _difflib.get_close_matches(s.lower(), _fort_toks, n=1, cutoff=0.72)),
            "Wyndham")
        _mid = len(all_rooms) // 2
        r_lady = next(
            (r for r in (all_rooms[_mid:] + all_rooms[:_mid])
             if "lady" not in (_names.get(r) or "").lower()),
            all_rooms[_mid])
        _d_rows = rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        _today = _d_rows[0][0] if _d_rows and _d_rows[0][0] else _dt.date(1066, 1, 1)
        _pg.insert_placeholder_char(
            conn, "probe_lady", f"Lady {lady_given} {lady_surname}",
            _pg.generate_dob(28, _today), "Female", roles=[])
        conn.execute(
            "MATCH (c:Character {id: 'probe_lady'}), "
            "(r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
            {"r": r_lady})
        rid4, _ = oe.resolve_place(conn, f"{lady_given}'s lodgings", r0, fort)
        check("O2d occupant-named place resolves to their bed",
              rid4 == r_lady)
        rid5, _ = oe.resolve_place(conn, f"the {lady_typo}'s chamber", r0, fort)
        check("O2e a misspoken name still finds the room", rid5 == r_lady)
        rid6, _ = oe.resolve_place(conn, "the Lady's lodgings", r0, fort)
        check("O2f a bare honorific names nobody", rid6 != r_lady)
        pcid, _ = oe.resolve_person(conn, lady_given, fort)
        check("O2g a spoken name resolves to the soul", pcid == "probe_lady")
        pcid2, _ = oe.resolve_person(conn, f"the {lady_typo}", fort)
        check("O2h a misspoken name still finds them", pcid2 == "probe_lady")
        pcid3, _ = oe.resolve_person(conn, "the lady", fort)
        check("O2i a bare honorific fetches nobody", pcid3 is None)

        # ---------------- A1: the misaddress guard ----------------------
        import dialogue_actions as dax
        check("A1a m'lady to a lord becomes m'lord",
              dax.fix_misaddress("I came as fast as I could, m'lady.",
                                 "Male")
              == "I came as fast as I could, m'lord.")
        check("A1b the capital keeps its case",
              dax.fix_misaddress("M'lady? Forgive me.", "Male")
              == "M'lord? Forgive me.")
        check("A1c references to her mistress pass untouched",
              dax.fix_misaddress("My lady Mabel awaits me, m'lady.",
                                 "Male")
              == "My lady Mabel awaits me, m'lord.")
        check("A1d the mirror holds for a lady",
              dax.fix_misaddress("At once, m'lord.", "Female")
              == "At once, m'lady.")
        check("A1e unknown sex changes nothing",
              dax.fix_misaddress("At once, m'lord.", None)
              == "At once, m'lord.")

        # ---------------- O3/O4: the castle pass ------------------------
        # calm-tide (55718d74 / 7dd88009): 1 Jan is a rest day for every faith
        # (servants on half-day outings / off-duty packing the hall and leisure
        # rooms); step the copy's clock to an ordinary working day first.
        try:
            from db import holy_day as _hd_o3
            _gd_o3 = rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
            _nd_o3 = _gd_o3
            while _nd_o3 and _hd_o3.any_day_on(_nd_o3):
                _nd_o3 += _dt.timedelta(days=1)
            if _nd_o3 and _nd_o3 != _gd_o3:
                conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                             {"d": _nd_o3})
                now = de.now_abs(conn)
        except Exception as _o3_exc:
            print(f"[probe] ordinary-day step skipped: {_o3_exc}")

        # A soul the rota actually places: settle across two clean passes (the
        # valet shadow trails NPC nobles one pass behind, valet_engine.py) and
        # pick a soul whose settled post is not staged, not locked, and not at
        # room capacity (65fb0fc6 INCUMBENTS FIRST: if post is full and another
        # soul takes the vacated seat during avoid/goto, returning later cannot
        # evict an incumbent).
        try:
            staged = set(de.live_overrides(conn, fort))
        except Exception:
            staged = set()
        try:
            from db import dungeon as _dun_o3
            staged |= set(_dun_o3.room_overrides(conn, fort))
        except Exception:
            pass
        locations.clear()
        locations[pid] = r0
        run_pass(conn, locations, fort, 10)
        run_pass(conn, locations, fort, 10)
        from collections import Counter as _Counter
        import tick_engine as _te
        from db import door_locks as _dl_o3
        _room_pop = _Counter(loc for c, loc in locations.items() if c != pid)
        subject, post = None, None
        _fallback = None
        for m in sorted(de._load_roster(conn, fort), key=lambda m: m["cid"]):
            cid = m["cid"]
            if cid == pid or cid in staged:
                continue
            t = locations.get(cid)
            if t and t in all_rooms:
                if _fallback is None:
                    _fallback = (cid, t)
                _cap = _te.fort_room_cap(conn, t, fort_id=fort)
                if (_cap is None or _room_pop[t] < _cap) \
                        and not _dl_o3.shut_in(conn, cid, t, now, locations):
                    subject, post = cid, t
                    break
        if not subject and _fallback:
            subject, post = _fallback
        if not subject:
            raise SystemExit("probe found nobody the rota places")
        print(f"subject={subject} scheduled post={post}")

        def _open_room(exclude):
            return next(
                (r for r in all_rooms if r not in exclude
                 and not _dl_o3.shut_in(conn, subject, r, now, locations)
                 and not _dl_o3.sealed_against(conn, subject, r, now,
                                               locations)),
                next(r for r in all_rooms if r not in exclude),
            )

        # Ordered OUT of their post: the pass must not stand them back.
        oe.give_order(conn, subject, "avoid", post, "their post", 60, now)
        locations[subject] = _open_room({post})
        run_pass(conn, locations, fort, 10)
        check("O3a avoid holds against the rota",
              locations.get(subject) != post)
        run_pass(conn, locations, fort, 10, seed=2)
        check("O3b avoid holds across repeated passes",
              locations.get(subject) != post)
        # The order runs out: duty reclaims them (lazy expiry via prune).
        blob = oe._load(conn)
        blob[subject]["until"] = now - 1
        oe._save(conn, blob)
        run_pass(conn, locations, fort, 10)
        check("O3c expired avoid frees the rota",
              locations.get(subject) == post)

        # O3d: a FULL post must not overflow them into a room they were
        # ordered out of. The live case (2026-10-06): a concubine sent out of
        # the lord's solar met a full great hall, and the cap fallback sent
        # her to her bed — in the solar. Here: ordered out of their bed's
        # room, the cap cut to one, the lord standing at their post (so the
        # post is full when their turn comes, whatever the sort order).
        _brow = conn.execute(
            "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(b:LocationNode) "
            "RETURN b.id", {"id": subject})
        _bed = _brow.get_next()[0] if _brow.has_next() else None
        if _bed and _bed != post and _bed in all_rooms:
            _cap0, _role0 = _te.ROOM_CAP, dict(_te.ROLE_CAP)
            oe.give_order(conn, subject, "avoid", _bed, "their bed's room",
                          60, now)
            locations[pid] = post
            locations[subject] = _open_room({post, _bed})
            _te.ROOM_CAP = 1
            _te.ROLE_CAP.clear()
            try:
                run_pass(conn, locations, fort, 10)
            finally:
                _te.ROOM_CAP = _cap0
                _te.ROLE_CAP.update(_role0)
            check("O3d a full post never overflows them into the room "
                  "they were ordered out of (their bed's)",
                  locations.get(subject) != _bed)
            oe.clear(conn, subject)
            locations[pid] = r0
        else:
            print(f"[probe] O3d skipped: subject's bed {_bed!r} is their "
                  f"post or not a keep room")

        # Ordered TO a room: duty notwithstanding, they stand there.
        goto_room = _open_room({post})
        oe.give_order(conn, subject, "goto", goto_room, "the named room",
                      120, now)
        run_pass(conn, locations, fort, 10)
        check("O4a goto beats the rota", locations.get(subject) == goto_room)
        oe.clear(conn, subject)
        run_pass(conn, locations, fort, 10)
        check("O4b cleared goto hands them back",
              locations.get(subject) == post)

        # ---------------- O5: the idle turn is obedience ----------------
        rec5 = oe.give_order(conn, subject, "goto", goto_room, "the solar",
                             60, now)
        dec = oe.obedience_decision({"cid": subject, "name": "Aldith"}, rec5)
        check("O5a obedience is brood-in-place",
              dec["intent"] == "brood" and "solar" in dec["doing"])
        oe.clear(conn, subject)

        # ---------------- N1: labels ------------------------------------
        check("N1a household staff read as their trade",
              nk.descriptor(["Resident", "Household", "Handmaid"])
              == "A handmaid")
        check("N1b stranger_descriptor agrees",
              nk.stranger_descriptor(["Resident", "Household", "Handmaid"])
              == "A handmaid")

        # ---------------- N2: the household knows its lord --------------
        player_row = rows(conn, "MATCH (c:Character {id: $id}) "
                                "RETURN c.name", {"id": pid})
        player = {"id": pid, "name": player_row[0][0] or "the lord",
                  "role_desc": "a noble"}
        ph = "00000000-0000-4000-8000-00000000ph01"[:36]
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: 'probe_handmaid', name: $n, "
            "roles: ['Resident', 'Household', 'Handmaid'], "
            "is_placeholder: true, gender: 'Female'})", {"n": ph})
        conn.execute(
            "MATCH (c:Character {id: 'probe_handmaid'}), "
            "(r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)",
            {"r": r0})
        conn.execute(
            "MATCH (c:Character {id: 'probe_handmaid'}), "
            "(r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
            {"r": r0})
        nk._SERVICE_CACHE.update(t=0.0, pid=None, cids=frozenset())
        pp = nk.perceived_player(conn, "probe_handmaid", player)
        check("N2a a fort handmaid knows her lord on sight",
              pp["known"] is True and pp["name"] == player["name"])
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: 'probe_stray', name: 'Stray Wisp', "
            "roles: ['Resident'], is_placeholder: true})")
        nk._SERVICE_CACHE.update(t=0.0, pid=None, cids=frozenset())
        pp2 = nk.perceived_player(conn, "probe_stray", player)
        check("N2b a stray stranger stays a stranger",
              pp2["known"] is False)
        # The boot seed writes the staff->lord name edge, placeholders
        # included — and never the lord->placeholder direction.
        nk.ensure_household_names(conn)
        check("N2c seed writes staff->lord KNOWS_NAME",
              nk.knows_name(conn, "probe_handmaid", pid) is True)
        check("N2d seed never names the placeholder to the lord",
              not rows(conn,
                       "MATCH (a:Character {id: $p})-[r:KNOWS_NAME]->"
                       "(b:Character {id: 'probe_handmaid'}) RETURN r",
                       {"p": pid}))

        # -------- N3: a witness's memory must not out-know their eyes ----
        turns = [(player["name"], f'"Attend me later." '
                                  f'*{player["name"]} turns away.*'),
                 ("Lady Elfgifu", '"As you say, my lord."')]
        stray_view = nk.witness_view_of_turns(conn, "probe_stray",
                                              player, turns)
        check("N3a unknowing witness: player label becomes what eyes saw",
              stray_view[0][0] != player["name"])
        check("N3b unknowing witness: the name is gone from the beats",
              player["name"] not in stray_view[0][1])
        check("N3c other speakers keep their labels",
              stray_view[1][0] == "Lady Elfgifu")
        nk._SERVICE_CACHE.update(t=0.0, pid=None, cids=frozenset())
        maid_view = nk.witness_view_of_turns(conn, "probe_handmaid",
                                             player, turns)
        check("N3d a recognizing witness keeps the true name",
              maid_view[0][0] == player["name"]
              and player["name"] in maid_view[0][1])
    finally:
        close_world(db, conn)

    # ---------------- AW: address wishes (address_pref) ---------------------
    db, conn = open_world(fresh_world("a1"))
    try:
        from db import address_pref as ap
        check("AWa no wish reads None", ap.get_wish(conn, "cid_x") is None)
        rec = ap.set_wish(conn, "cid_x", "Call me Aldous, not my lord.",
                          "pid", 100)
        check("AWb set/get roundtrip",
              ap.get_wish(conn, "cid_x")["wish"]
              == "Call me Aldous, not my lord.")
        check("AWc wish records who and when",
              rec["by"] == "pid" and rec["since"] == 100)
        ap.set_wish(conn, "cid_x", "Use my name when we are alone.",
                    "pid", 200)
        check("AWd newest wish wins",
              ap.get_wish(conn, "cid_x")["wish"]
              == "Use my name when we are alone.")
        long = "x" * 500
        ap.set_wish(conn, "cid_y", long, "pid", 1)
        check("AWe wish is capped",
              len(ap.get_wish(conn, "cid_y")["wish"]) <= ap.WISH_MAX_CHARS)
        ap.clear_wish(conn, "cid_x")
        check("AWf clear removes the wish",
              ap.get_wish(conn, "cid_x") is None
              and ap.get_wish(conn, "cid_y") is not None)
        check("AWg blank wish refuses to store",
              ap.set_wish(conn, "cid_z", "   ", "pid", 1) is None
              and ap.get_wish(conn, "cid_z") is None)
    finally:
        close_world(db, conn)

    # ---------------- C1: challenge re-roll gate (pure logic) ---------------
    from db import challenge as ch
    check("C1a tier ladder ranks in order",
          ch.tier_rank("trivial") < ch.tier_rank("average")
          < ch.tier_rank("hard") < ch.tier_rank("nigh_impossible"))
    check("C1b unknown tier reads as average",
          ch.tier_rank("gibberish") == ch.tier_rank("average"))
    sd = ch.standing_directive("persuasion", "full_failure", False,
                               target_name="Ethel")
    check("C1c standing directive keeps the verdict and adds the hold",
          "does not work" in sd.lower())
    check("C1d standing directive says the matter is settled",
          "already" in sd and "hold to it" in sd)

    # The gate itself, end-to-end. The per-turn referee is retired (deed
    # channel A3): the attempt is the player's armed CHIP and its stake names
    # the tier (favour -> average, grave -> nigh_impossible), so the stub
    # below no longer stands in for a classifier — it only carries the clock
    # and the maps _run_challenge reads. Same stake holds; a higher one
    # re-opens the matter.
    import parley_turn as pt

    class _StubSess:
        challenge_rolls = {}
    class _StubM:
        ctype = "persuasion"
        stake = "favour"
        @staticmethod
        def _mood_now(_conn):
            return 1000
        character_moods = {}
        character_locations = {}

    def _att():
        return {"ctype": _StubM.ctype, "stake": _StubM.stake,
                "target_cid": None}
    _sess = _StubSess()
    actor = {"id": "pl", "name": "Lord", "gold": 0}
    target = {"id": "np", "name": "Ethel"}
    db, conn = open_world(fresh_world("c1"))
    try:
        _StubM.stake = "favour"
        d1, r1 = pt._run_challenge(_StubM, conn, None, actor, target,
                                   "lend me your knife, girl",
                                   trade_side_effects=False, tag="probe",
                                   sess=_sess, attempt=_att())
        check("C1e first ask rolls (directive + roll)",
              d1 is not None and r1 is not None)
        d2, r2 = pt._run_challenge(_StubM, conn, None, actor, target,
                                   "come now, the knife, I beg you",
                                   trade_side_effects=False, tag="probe",
                                   sess=_sess, attempt=_att())
        check("C1f same-tier repeat holds the verdict (no new roll)",
              d2 is not None and r2 is None and "already" in d2)
        _StubM.stake = "grave"
        d3, r3 = pt._run_challenge(_StubM, conn, None, actor, target,
                                   "give me the knife or hang for it",
                                   trade_side_effects=False, tag="probe",
                                   sess=_sess, attempt=_att())
        check("C1g escalated stake re-rolls", d3 is not None
              and r3 is not None and r3["tier"] == "nigh_impossible")
        d4, r4 = pt._run_challenge(_StubM, conn, None, actor, target,
                                   "the knife, I say again",
                                   trade_side_effects=False, tag="probe",
                                   sess=_sess, attempt=_att())
        check("C1h verdict now held at the higher tier",
              r4 is None and d4 is not None)
        check("C1i sessionless call still rolls (background scenes)",
              pt._run_challenge(_StubM, conn, None, actor, target,
                                "the knife, once more",
                                trade_side_effects=False, tag="probe",
                                sess=None, attempt=_att())[1] is not None)

        # ---------------- CG: the child guard ---------------------------
        # Since 14c163ef (ages.ROMANCE_MIN = 18 everywhere) + 8e944a19,
        # seduction's guard reads true ages off the graph (contact_engine.ages_of)
        # and closes on unknown age rather than trusting a dict's age field.
        # Mint graph rows with adult DOBs for actor and grown so CGc tests two
        # known adults (via create_full to satisfy Kuzu Law #10).
        import datetime as _dt_cg
        _cg_rows = rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        _cg_today = (_cg_rows[0][0] if _cg_rows and _cg_rows[0][0]
                     else _dt_cg.date(1066, 1, 1))
        for _cid_cg, _nm_cg, _age_cg in (("pl", "Lord", 30),
                                         ("cg_adult", "Maud", 24)):
            _dob_cg = _cg_today.replace(
                year=_cg_today.year - _age_cg,
                day=min(_cg_today.day, 28))
            probe_fixtures.create_full(conn, "Character", {
                "id": _cid_cg, "name": _nm_cg, "dob": _dob_cg,
            })
        child = {"id": "cg_child", "name": "Wynn", "age": 12}
        grown = {"id": "cg_adult", "name": "Maud", "age": 24}
        res_c = ch.roll_challenge(conn, actor, child, "seduction",
                                  "average", ctx={"apply": False})
        check("CGa seduction on a child force-fails, no dice",
              res_c["band"] == "full_failure"
              and res_c.get("child_guard") is True
              and res_c["roll"] is None)
        check("CGb the directive names the quarry a child",
              "CHILD" in res_c["directive"])
        res_a = ch.roll_challenge(conn, actor, grown, "seduction",
                                  "average", ctx={"apply": False})
        check("CGc an adult still rolls real dice",
              not res_a.get("child_guard")
              and isinstance(res_a["roll"], int))

        # The parley lane end-to-end: forced failure, a chaperone truly
        # summoned into the room, and the verdict held verbatim on repeat.
        import move_engine
        _locs_cg = {}
        move_engine.configure(conn, lambda: _locs_cg)
        pid_cg, fort_cg = world_ids(conn)
        r_cg = fort_rooms_of(conn, fort_cg)[0]
        _StubM.ctype = "seduction"
        _StubM.stake = "favour"
        _StubM.character_locations = {"pl": r_cg, "cg_child": r_cg}
        # summon_chaperone picks the NEAREST grown soul by where people stand
        # (walk-only epic), so one of the fort's adults must stand somewhere.
        from db import drama_engine as _de_cg
        _rooms_cg = fort_rooms_of(conn, fort_cg)
        for _r in _de_cg._load_roster(conn, fort_cg):
            if _r.get("age", 0) > 15 and _r["cid"] not in ("pl", "cg_child"):
                _StubM.character_locations[_r["cid"]] = (
                    _rooms_cg[1] if len(_rooms_cg) > 1 else r_cg)
                break
        d5, r5 = pt._run_challenge(_StubM, conn, None, actor, child,
                                   "come sit close by me, pretty one",
                                   trade_side_effects=False, tag="probe",
                                   sess=_sess, attempt=_att())
        check("CGd parley lane: no dice payload, child directive",
              r5 is None and d5 is not None and "CHILD" in d5)
        # Walk-only epic (2026-10-07): the chaperone no longer rides the
        # child's directive as "comes into the room on some small errand" -
        # parley_turn.summon_chaperone places them, admits them and gives
        # them the next line (chaperone_probe pins that flow).
        check("CGe a chaperone is summoned to break the moment",
              "comes into the room" not in (d5 or "")
              and any(v == r_cg for c, v in _locs_cg.items()
                      if c not in ("pl", "cg_child")))
        d6, r6 = pt._run_challenge(_StubM, conn, None, actor, child,
                                   "do not be shy now",
                                   trade_side_effects=False, tag="probe",
                                   sess=_sess, attempt=_att())
        check("CGf repeat holds the child verdict verbatim (no second "
              "summon)", r6 is None and d6 is not None and "CHILD" in d6)
        _StubM.ctype = "persuasion"
    finally:
        close_world(db, conn)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print(f"  FAILED: {f}")
        sys.exit(1)


if __name__ == "__main__":
    main()
