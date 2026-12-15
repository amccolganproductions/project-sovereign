"""bed_favourite_probe — the favourite's bed (db/bed_favourite.py).

Commit 8f4646f gave every wife and concubine of a lord a chamber of her OWN;
the lord sleeps alone. The PLAYER may now keep ONE of them beside him at night.
She keeps her chamber, her SLEEPS_AT edge, her handmaid and her cradle; only her
NIGHT place changes. Choosing, changing or clearing deals a short-term memory
to the women concerned and NOTHING ELSE reacts.

A world COPY (run through the runner, which hands every probe a pristine one):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe bed_favourite_probe

The player is the lord. A fixture of four souls is minted into his fort: two
wives and a concubine, each with a chamber of her own, and a stranger.

Checks, in the order they are made:
  B1  candidates: the minted wives and the concubine are listed (wives first,
      then by name, kind wife / concubine, nobody flagged yet); the stranger is
      not, and neither is a woman who is dead.
  B2  choose: a stranger is refused (ok false, a reason, nothing stored, no
      memory); choosing a wife stores her ({cid, since}) and `current` reads
      her back; her `favourite` flag shows in candidates.
  B3  the night: with no favourite every woman stands in her OWN chamber at
      night (the control); with one, a NIGHT castle pass stands her in the
      lord's room and nobody else, her SLEEPS_AT edge unchanged; a DAY pass is
      exactly the pass without the favour; an avoid order the lord gives
      against his own room beats the favour (she keeps her own chamber);
      night_place says nothing for a fort the lord does not sleep in, or for a
      woman who does not live there.
  B4  the memories, once each, verbatim: the chosen woman, every OTHER
      candidate, the displaced one on a change (and no 'other' line to her),
      the cleared one when he sleeps alone; an unchanged choice deals nothing;
      a lord who changes his mind twice inside ONE minute loses no line.
  B5  a favourite who is no longer his (dead; no longer his concubine) reads as
      nobody and the blob is cleared, and nobody is told she was displaced.
  B6  furniture_payload: `consorts` rides the lord's own Lord's Bed in the room
      he sleeps in, and on no other furnishing, in no other room.
"""
import datetime as dt
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


try:
    _wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
               else os.path.join(os.path.dirname(__file__), "kuzu_data"))
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)

    import act_engine  # noqa: E402
    import tick_engine  # noqa: E402
    from db import bed_favourite as bf  # noqa: E402
    from db import drama_engine as de  # noqa: E402
    from db import order_engine as oe  # noqa: E402
    from db import post_engine as pe  # noqa: E402
    from db import religion_mechanics as rm  # noqa: E402
    from db import schema  # noqa: E402
    from db.placeholder_generator import insert_placeholder_char  # noqa: E402

    schema.ensure_migrations(conn)
    rm.ensure_schema(conn)       # CONCUBINE_OF is a lazy table
    oe.ensure_schema(conn)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    locations = {}
    tick_engine.configure(conn, None, lambda: locations)

    def run_pass(fort, hour, seed=1):
        tick_engine._castle_pass(fort, hour, "probe-day", locations, set(),
                                 [], random.Random(seed))

    # --- the substrate: the player lord, the room he sleeps in ---------------
    lord = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                "RETURN c.id, c.name, c.gender")[0]
    lord_id, lord_name, lord_gender = lord
    fort = pe.place_of_char(conn, lord_id)
    all_rooms = [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE b.type = 'Structure' "
        "AND r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": fort})]
    sleeps = [r[0] for r in rows(
        "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
        "RETURN r.id ORDER BY r.id", {"c": lord_id})]
    lord_room = next((r for r in sleeps if r in all_rooms), None)
    check("B0 substrate: the lord sleeps in a room of the fort he stands in",
          bool(lord_room), f"fort={fort} sleeps={sleeps}")
    if not lord_room:
        raise SystemExit("wrong world")
    struct = rows("MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
                  "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id",
                  {"r": lord_room})[0][0]
    obj, pos = ("her", "her") if lord_gender == "Female" else ("him", "his")
    print(f"  [world] lord={lord_name} fort={fort} room={lord_room} "
          f"struct={struct}")

    # --- the fixture ---------------------------------------------------------
    names = dict(rows("MATCH (c:Character) RETURN c.id, c.name"))
    chamber_pool = [r for r in all_rooms if r != lord_room and any(
        w in (rows("MATCH (l:LocationNode {id: $i}) RETURN l.name",
                   {"i": r})[0][0] or "") for w in ("Chamber", "Lodging"))]
    chamber_pool += [r for r in all_rooms
                     if r != lord_room and r not in chamber_pool]
    minted = []

    def mint(cid, name, gender, roles, chamber):
        insert_placeholder_char(conn, cid, name, dt.date(1040, 3, 3), gender,
                                roles=roles)
        conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                     "CREATE (c)-[:LOCATED_IN]->(s)", {"c": cid, "s": struct})
        if chamber:
            conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                         "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": cid, "r": chamber})
        minted.append(cid)

    W_A, W_B, CONC, STRANGER = ("ch_probe_bf_001", "ch_probe_bf_002",
                                "ch_probe_bf_003", "ch_probe_bf_004")
    chamber = {W_A: chamber_pool[0], W_B: chamber_pool[1], CONC: chamber_pool[2]}
    mint(W_A, "Probe Alwen", "Female", ["Resident"], chamber[W_A])
    mint(W_B, "Probe Berta", "Female", ["Resident"], chamber[W_B])
    mint(CONC, "Probe Cwen", "Female", ["Resident", "Concubine"], chamber[CONC])
    mint(STRANGER, "Probe Dunstan", "Male", ["Resident"], chamber_pool[3])
    for w in (W_A, W_B):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)",
                     {"a": lord_id, "b": w})
    conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                 "CREATE (k)-[:CONCUBINE_OF]->(p)", {"k": CONC, "p": lord_id})
    NAME = {W_A: "Probe Alwen", W_B: "Probe Berta", CONC: "Probe Cwen"}

    def bed_of(cid):
        r = rows("MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                 "RETURN r.id ORDER BY r.id", {"c": cid})
        return r[0][0] if r else None

    beds0 = {c: bed_of(c) for c in (W_A, W_B, CONC)}
    now0 = de.now_abs(conn)

    # --- the memories the probe expects, written out LITERALLY (the user's
    # words; the module's constants are not trusted to be the spec) ----------
    def exp_chosen():
        return f"{lord_name} has chosen me to sleep beside {obj} each night, in {pos} own bed."

    def exp_displaced(fav):
        return (f"{lord_name} no longer keeps me beside {obj} at night; "
                f"{NAME[fav]} sleeps in {pos} bed now.")

    def exp_cleared():
        return f"{lord_name} no longer keeps me beside {obj} at night, and sleeps alone now."

    def exp_others(fav):
        return (f"{lord_name} has chosen {NAME[fav]} to sleep beside {obj} each night, "
                f"in {pos} own bed.")

    def memories(cid):
        return {r[0]: (r[1], r[2], r[3]) for r in rows(
            "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
            "WHERE m.id STARTS WITH 'mem_bedfav' "
            "RETURN m.id, m.subjective_summary, m.memory_type, m.importance",
            {"c": cid})}

    def dealt_by(fn):
        """Run fn; -> ({cid: [new memory texts]}, fn's result) over every
        candidate and the stranger."""
        everyone = [r["id"] for r in bf.candidates(conn, lord_id)] + [STRANGER]
        before = {c: set(memories(c)) for c in everyone}
        res = fn()
        after = {c: memories(c) for c in everyone}
        return ({c: sorted(after[c][i][0] for i in set(after[c]) - before[c])
                 for c in everyone}, res)

    # ======================= B1 candidates ===================================
    cands = bf.candidates(conn, lord_id)
    by_id = {c["id"]: c for c in cands}
    check("B1a the minted wives and the concubine are candidates",
          all(w in by_id for w in (W_A, W_B, CONC)), str(list(by_id)))
    check("B1b kinds are wife / wife / concubine",
          by_id.get(W_A, {}).get("kind") == "wife"
          and by_id.get(W_B, {}).get("kind") == "wife"
          and by_id.get(CONC, {}).get("kind") == "concubine")
    check("B1c a stranger is no candidate", STRANGER not in by_id)
    kinds = [c["kind"] for c in cands]
    check("B1d wives first, then concubines", kinds == sorted(
        kinds, key=lambda k: 0 if k == "wife" else 1), str(kinds))
    wives = [c["name"].lower() for c in cands if c["kind"] == "wife"]
    check("B1e within a kind, by name", wives == sorted(wives), str(wives))
    check("B1f nobody is flagged favourite yet and nobody is current",
          not any(c["favourite"] for c in cands)
          and bf.current(conn, lord_id) is None)
    check("B1g every candidate carries id/name/kind/favourite",
          all(set(c) == {"id", "name", "kind", "favourite"} for c in cands))

    # ===================== B3 control: the night, no favourite ================
    locations.clear()
    locations[lord_id] = lord_room
    run_pass(fort, 2)
    check("B3a control: with no favourite each woman stands in her OWN chamber "
          "at night",
          all(locations.get(c) == chamber[c] for c in (W_A, W_B, CONC)),
          str({c: locations.get(c) for c in (W_A, W_B, CONC)}))
    run_pass(fort, 12)
    day_control = {c: locations.get(c) for c in (W_A, W_B, CONC)}

    # ======================= B2 choose ========================================
    out, res = dealt_by(lambda: bf.choose(conn, lord_id, STRANGER, now0))
    check("B2a a stranger is refused, with a reason",
          res["ok"] is False and bool(res.get("reason")), str(res))
    check("B2b ...nothing stored, nobody told",
          bf.current(conn, lord_id) is None
          and not any(out.values()), str(out))
    check("B2c the lord himself is refused",
          bf.choose(conn, lord_id, lord_id, now0)["ok"] is False)

    t0 = now0 + 10
    out0, res = dealt_by(lambda: bf.choose(conn, lord_id, W_A, t0))
    check("B2d choosing a wife is ok, with her as favourite and nobody before",
          res["ok"] and res["favourite"] == W_A and res["previous"] is None,
          str(res))
    check("B2e current reads her back", bf.current(conn, lord_id) == W_A)
    blob = json.loads(rows("MATCH (g:GameState) RETURN g.bed_favourite")[0][0])
    check("B2f the blob is {cid, since}",
          blob.get("cid") == W_A and blob.get("since") == t0, str(blob))
    check("B2g candidates flags exactly her",
          [c["id"] for c in bf.candidates(conn, lord_id) if c["favourite"]] == [W_A])

    # ===================== B4 the memories: first choice ======================
    check("B4a the chosen woman is told, once, verbatim",
          out0[W_A] == [exp_chosen()], str(out0[W_A]))
    others = [c["id"] for c in bf.candidates(conn, lord_id) if c["id"] != W_A]
    check("B4b every OTHER candidate is told whom he chose, once, verbatim",
          all(out0[o] == [exp_others(W_A)] for o in others), str(
              {o: out0[o] for o in others}))
    check("B4c a stranger is told nothing", out0[STRANGER] == [])
    mem = memories(W_A)
    check("B4d they are short-term memories of importance 6",
          mem and all(v[1] == "short_term" and v[2] == 6 for v in mem.values()),
          str(mem))
    out0b, res = dealt_by(lambda: bf.choose(conn, lord_id, W_A, t0 + 1))
    check("B4e an UNCHANGED choice deals nothing",
          res["ok"] and not any(out0b.values()), str(out0b))

    # ===================== B3 the night, with a favourite =====================
    locations.clear()
    locations[lord_id] = lord_room
    run_pass(fort, 2)
    check("B3b a NIGHT pass stands the favourite in the lord's room",
          locations.get(W_A) == lord_room, str(locations.get(W_A)))
    check("B3c ...and nobody else of the minted women",
          locations.get(W_B) == chamber[W_B] and locations.get(CONC) == chamber[CONC],
          str({c: locations.get(c) for c in (W_B, CONC)}))
    check("B3d her SLEEPS_AT is unchanged",
          bed_of(W_A) == beds0[W_A] and bed_of(W_B) == beds0[W_B]
          and bed_of(CONC) == beds0[CONC])
    locations.clear()
    locations[lord_id] = lord_room
    run_pass(fort, 12)
    with_fav = {c: locations.get(c) for c in (W_A, W_B, CONC)}
    # HARNESS: the control is run NOW, from the very same starting state (the
    # lord alone on the map), with the favourite's night place switched off -
    # not the pass made earlier from the women's beds. A day pass seats a
    # waking household by the room law (a hall holds twenty), so a big house
    # (the lord's hall full by the time these women are dealt) sends the same
    # woman to her chamber from one starting state and to the hall from
    # another; that is the room law, not the favour. Same state in, same out.
    _real_np = bf.night_place
    bf.night_place = lambda *a, **k: (None, None)
    try:
        locations.clear()
        locations[lord_id] = lord_room
        run_pass(fort, 12)
    finally:
        bf.night_place = _real_np
    day_control = {c: locations.get(c) for c in (W_A, W_B, CONC)}
    check("B3e a DAY pass is exactly the pass without the favour",
          with_fav == day_control, f"{with_fav} vs {day_control}")
    # An avoid order the lord gives her against his own room beats the favour.
    oe.give_order(conn, W_A, "avoid", lord_room, "the lord's room", 60, now0,
                  by_cid=lord_id)
    locations.clear()
    locations[lord_id] = lord_room
    locations[W_A] = lord_room
    run_pass(fort, 2)
    check("B3f an avoid order on the lord's room beats the favour at night",
          locations.get(W_A) != lord_room, str(locations.get(W_A)))
    check("B3g ...and she keeps her own chamber that night",
          locations.get(W_A) == chamber[W_A], str(locations.get(W_A)))
    oe.clear(conn, W_A)
    run_pass(fort, 2)
    check("B3h the order lifted, the favour returns",
          locations.get(W_A) == lord_room, str(locations.get(W_A)))
    check("B3i night_place: a fort the lord does not sleep in names nobody",
          bf.night_place(conn, lord_id, "loc_not_this_fort", {W_A}) == (None, None))
    check("B3j night_place: a woman who does not live there is not placed",
          bf.night_place(conn, lord_id, fort, {W_B}) == (None, None))
    check("B3k night_place: she who lives there is placed in the lord's room",
          bf.night_place(conn, lord_id, fort, {W_A, W_B}) == (W_A, lord_room))
    check("B3m night_place: the lord away from this roof tonight names nobody",
          bf.night_place(conn, lord_id, fort, {W_A, W_B},
                         locations={lord_id: "loc_somewhere_abroad"})
          == (None, None))
    check("B3n night_place: the lord at home is honoured with the live map",
          bf.night_place(conn, lord_id, fort, {W_A, W_B},
                         locations={lord_id: lord_room}) == (W_A, lord_room))

    # ===================== B4 the memories: a change ==========================
    t1 = now0 + 20
    out1, res = dealt_by(lambda: bf.choose(conn, lord_id, W_B, t1))
    check("B4f a change reports the previous favourite",
          res["ok"] and res["favourite"] == W_B and res["previous"] == W_A,
          str(res))
    check("B4g the new favourite is told she is chosen",
          out1[W_B] == [exp_chosen()], str(out1[W_B]))
    check("B4h the displaced one is told who sleeps in his bed now - and only that",
          out1[W_A] == [exp_displaced(W_B)], str(out1[W_A]))
    others1 = [c["id"] for c in bf.candidates(conn, lord_id)
               if c["id"] not in (W_A, W_B)]
    check("B4i every other candidate is told whom he chose, once",
          all(out1[o] == [exp_others(W_B)] for o in others1),
          str({o: out1[o] for o in others1}))
    check("B4j the stranger is told nothing", out1[STRANGER] == [])

    # ===================== B4 the memories: cleared ===========================
    t2 = now0 + 30
    out2, res = dealt_by(lambda: bf.choose(conn, lord_id, None, t2))
    check("B4k clearing is ok and leaves nobody",
          res["ok"] and res["favourite"] is None and res["previous"] == W_B
          and bf.current(conn, lord_id) is None, str(res))
    check("B4l the cleared one is told he sleeps alone now",
          out2[W_B] == [exp_cleared()], str(out2[W_B]))
    check("B4m nobody else is told anything when he clears",
          not any(v for c, v in out2.items() if c != W_B), str(out2))
    check("B4n the blob is empty again",
          rows("MATCH (g:GameState) RETURN g.bed_favourite")[0][0] == "")
    out2b, res = dealt_by(lambda: bf.choose(conn, lord_id, None, t2 + 1))
    check("B4o clearing nobody deals nothing",
          res["ok"] and not any(out2b.values()), str(out2b))
    locations.clear()
    locations[lord_id] = lord_room
    run_pass(fort, 2)
    check("B3l cleared, the night pass sends her back to her own chamber",
          locations.get(W_B) == chamber[W_B] and locations.get(W_A) == chamber[W_A],
          str({c: locations.get(c) for c in (W_A, W_B)}))

    # ============ B4 one minute, two changes: no line is lost =================
    t3 = now0 + 40
    out3, _ = dealt_by(lambda: bf.choose(conn, lord_id, CONC, t3))
    check("B4p a concubine may be chosen (nobody displaced)",
          out3[CONC] == [exp_chosen()]
          and all(not out3[c] or out3[c] == [exp_others(CONC)]
                  for c in out3 if c != CONC), str(out3))
    out4, _ = dealt_by(lambda: bf.choose(conn, lord_id, W_A, t3))
    check("B4q changed again in the SAME minute: the displaced concubine still "
          "gets her line", out4[CONC] == [exp_displaced(W_A)], str(out4[CONC]))
    check("B4r ...the new favourite hers, and the others theirs",
          out4[W_A] == [exp_chosen()]
          and out4[W_B] == [exp_others(W_A)], str((out4[W_A], out4[W_B])))
    check("B4s the first line of the minute keeps the plain id",
          any(i.startswith("mem_bedfav_") for i in memories(CONC))
          and any(i.startswith("mem_bedfav2_") for i in memories(CONC)),
          str(list(memories(CONC))))

    # ================= B5 a favourite who is no longer his ====================
    check("B5a the favourite stands", bf.current(conn, lord_id) == W_A)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": W_A})
    out5, _ = dealt_by(lambda: bf.current(conn, lord_id))
    check("B5b a dead favourite reads as nobody...",
          bf.current(conn, lord_id) is None)
    check("B5c ...and the stale blob is cleared",
          rows("MATCH (g:GameState) RETURN g.bed_favourite")[0][0] == "")
    check("B5d a dead woman is no candidate",
          W_A not in {c["id"] for c in bf.candidates(conn, lord_id)})
    check("B5e choosing her is refused", bf.choose(conn, lord_id, W_A, t3 + 5)["ok"] is False)
    t4 = now0 + 50
    out6, res = dealt_by(lambda: bf.choose(conn, lord_id, CONC, t4))
    check("B5f nobody is told she was displaced when the old favourite was lost",
          res["previous"] is None
          and out6[CONC] == [exp_chosen()]
          and all(not v or v == [exp_others(CONC)]
                  for c, v in out6.items() if c != CONC), str(out6))
    conn.execute("MATCH (k:Character {id: $k})-[r:CONCUBINE_OF]->"
                 "(p:Character {id: $p}) DELETE r", {"k": CONC, "p": lord_id})
    check("B5g a concubine no longer his reads as nobody",
          bf.current(conn, lord_id) is None
          and CONC not in {c["id"] for c in bf.candidates(conn, lord_id)})
    locations.clear()
    locations[lord_id] = lord_room
    run_pass(fort, 2)
    check("B5h ...and the night pass does not keep her in the lord's room",
          locations.get(CONC) == chamber[CONC], str(locations.get(CONC)))

    # ======================= B6 the furniture payload =========================
    bf.choose(conn, lord_id, W_B, now0 + 60)   # someone to choose among
    furn = act_engine.furniture_payload(conn, lord_room, lord_id)
    beds = [f for f in furn if f["name"] == "Lord's Bed"]
    check("B6a the lord's room has a Lord's Bed to carry it", len(beds) >= 1,
          str([f["name"] for f in furn]))
    carriers = [f for f in furn if "consorts" in f]
    check("B6b `consorts` rides exactly ONE furnishing, the Lord's Bed",
          len(carriers) == 1 and carriers[0]["name"] == "Lord's Bed",
          str([(f["name"], "consorts" in f) for f in furn]))
    got = carriers[0]["consorts"] if carriers else []
    want = bf.candidates(conn, lord_id)
    check("B6c ...listing his candidates, the favourite flagged",
          got == want and any(c["favourite"] for c in got), str(got))
    other_room = next((r for r in all_rooms if r != lord_room and
                       any("consorts" in f for f in
                           act_engine.furniture_payload(conn, r, lord_id))), None)
    check("B6d no other room carries it for him", other_room is None,
          str(other_room))
    check("B6e a soul who does not sleep in that room is offered no consorts there",
          not any("consorts" in f for f in
                  act_engine.furniture_payload(conn, lord_room, STRANGER)))
    check("B6f the stranger has no candidates", bf.candidates(conn, STRANGER) == [])

    # ======================= B7 the endpoint ==================================
    import player_api  # noqa: E402
    player_api.configure(conn)
    check("B7a POST /api/bed/favourite is routed",
          any(getattr(r, "path", None) == "/api/bed/favourite"
              and "POST" in (getattr(r, "methods", None) or ())
              for r in player_api.router.routes))
    r_bad = player_api.player_bed_favourite(
        player_api.BedFavouriteBody(cid=STRANGER))
    check("B7b a non-candidate is refused with ok false and a reason",
          r_bad["ok"] is False and bool(r_bad.get("reason")), str(r_bad))
    r_same = player_api.player_bed_favourite(
        player_api.BedFavouriteBody(cid=W_B))
    check("B7c the lord's own favourite is an ok no-op",
          r_same["ok"] and r_same["favourite"] == W_B and not r_same["changed"],
          str(r_same))
    r_clear = player_api.player_bed_favourite(player_api.BedFavouriteBody())
    check("B7d a null cid clears her",
          r_clear["ok"] and r_clear["favourite"] is None
          and r_clear["previous"] == W_B and bf.current(conn, lord_id) is None,
          str(r_clear))

    conn.close()
    db.close()
except SystemExit as exc:
    print(f"stopped: {exc}")
    FAILED.append("stopped early")
except Exception as exc:  # sign the failing path (run_probes reads the line)
    import traceback
    traceback.print_exc()
    check("bed_favourite_probe ran to the end", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
