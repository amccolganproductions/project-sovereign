"""Who has met whom — the HAS_MET edge, and the fabric of it at world-birth.

WHY THIS IS NOT IN main.py ANY MORE
-----------------------------------
It used to be, and that was the whole problem. `main.py` is not a library: the
import of that module IS the game's boot. Anything defined there can therefore
only run at boot, which is why the world's acquaintance fabric — plainly a
world-BIRTH concern — was seeded on the first start of a freshly forged world
rather than in the forge, and why `db/household_generator.py` had to reach back
with a bare `import main` to mark two souls acquainted.

That reach was a live hazard, not a tidiness complaint. The world-gen child runs
as `python db/population_engine.py`, so an `import main` inside it would execute
the entire boot against the very `world.kuzu` the child already holds open
read-write — and opening a Kuzu database read-write replays and truncates its
WAL, which IS the save.

So the logic lives here, where the gen child and the server can each call it
with their own connection. `main.py` re-imports both names, which keeps
`main.ensure_has_met` a real module global — probes monkeypatch it (see
parley_invite_probe) and main's own call sites resolve through it, so the spy
still sees them.
"""
import zlib


def dead_character_ids(conn):
    """Ids of the dead — its own guarded read because is_dead is a LAZY
    column (death_engine.ensure_schema, which runs later in boot): a fresh
    pre-death-schema world must not lose its whole kin seeding to one
    missing column."""
    dead = set()
    try:
        r = conn.execute(
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = true "
            "RETURN c.id")
        while r.has_next():
            dead.add(r.get_next()[0])
    except Exception:
        pass
    return dead


# A BITE IS NOT AN INTRODUCTION (vampires V9, the user 2026-09-29: "make
# sure this special type of parley DOESN'T trigger a has_met"). The parley a
# right-click Feed opens, and the watched scene an NPC's bite plays in, bar
# the biter and the bitten from meeting for as long as that talk lasts —
# every HAS_MET door in play comes through ensure_has_met below, so the bar
# stands here and nowhere else. In memory; each context lifts its own bars
# when its talk closes (main._clear_parley_state, npc_scene.close).
_NO_MEET = {}   # frozenset({a, b}) -> tag


def bar_meeting(id1, id2, tag="parley"):
    if id1 and id2 and id1 != id2:
        _NO_MEET[frozenset((id1, id2))] = str(tag or "parley")


def lift_meeting_bars(tag=None):
    """Lift every bar under `tag` (all of them when None)."""
    for k in [k for k, t in _NO_MEET.items() if tag is None or t == tag]:
        _NO_MEET.pop(k, None)


def meeting_barred(id1, id2):
    return frozenset((id1, id2)) in _NO_MEET


def ensure_has_met(conn, id1, id2):
    """Merge the HAS_MET edge in both directions. Idempotent, never raises.
    A pair a bite's talk bars (bar_meeting) is left unmet."""
    if frozenset((id1, id2)) in _NO_MEET:
        return
    try:
        # Check direction 1
        res1 = conn.execute("MATCH (a:Character {id: $id1})-[r:HAS_MET]->(b:Character {id: $id2}) RETURN r", {"id1": id1, "id2": id2})
        if not res1.has_next():
            conn.execute("MATCH (a:Character {id: $id1}), (b:Character {id: $id2}) CREATE (a)-[:HAS_MET]->(b)", {"id1": id1, "id2": id2})
        # Check direction 2
        res2 = conn.execute("MATCH (a:Character {id: $id2})-[r:HAS_MET]->(b:Character {id: $id1}) RETURN r", {"id1": id1, "id2": id2})
        if not res2.has_next():
            conn.execute("MATCH (a:Character {id: $id2}), (b:Character {id: $id1}) CREATE (a)-[:HAS_MET]->(b)", {"id1": id1, "id2": id2})
        # A face you have met is a face you can remember. This is the ONE place
        # HAS_MET forms in play, so queueing here catches every way of meeting
        # someone — hail, parley, court — with no call sites to keep in step.
        # It paints nothing now: the queue is drained on sleep (portrait_engine).
        try:
            import portrait_engine
            for a, b in ((id1, id2), (id2, id1)):
                portrait_engine.enqueue(conn, b)
        except Exception:
            pass
        # THE FIRST GLANCE. Two people who have just met can already tell what
        # they think of each other's looks and whether the other frightens
        # them; opinion and trust wait on history. Written once, both ways.
        try:
            from db.household_generator import first_glance as _fg
            _fg(conn, id1, id2)
        except Exception as _ex_fg:
            print(f"[glance] skipped ({id1} <-> {id2}): {_ex_fg}")
        # A SOUL THE LORD HAS MET GETS WRITTEN (the user's rule, 2026-09-06:
        # enrich on being talked to, not on sharing a room). This is the one
        # place HAS_MET forms in play, so it is the one place to ask: is one
        # side the player, and is the other still thin? The idle league admits
        # only written souls (idle_engine.priority_queue), so without this a
        # met placeholder would stand outside it for good.
        try:
            _pr = conn.execute(
                "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
            _pid = _pr.get_next()[0] if _pr.has_next() else None
            if _pid in (id1, id2):
                _other = id2 if _pid == id1 else id1
                _tr = conn.execute(
                    "MATCH (c:Character {id: $id}) "
                    "RETURN coalesce(c.is_placeholder, false)", {"id": _other})
                if _tr.has_next() and _tr.get_next()[0]:
                    from db import idle_engine as _ie_met
                    _ie_met.enqueue_enrichment(conn, _other, why="met the lord")
        except Exception as _ex_en:
            print(f"[enrich] met-enrichment skipped ({id1} <-> {id2}): {_ex_en}")
    except Exception as e:
        print(f"Error in ensure_has_met ({id1} <-> {id2}): {e}")


def _create_edges(conn, todo, chunk=1000):
    """Write HAS_MET edges in batches, falling back to one-at-a-time.

    The fallback is not defensive padding: this codebase has been bitten by
    Kuzu constructs that work on one world and not another (correlated EXISTS,
    `*0..`, ANY()), so a batch form that turns out to be unsupported must cost
    speed, never edges. If UNWIND fails on the first chunk we say so once and
    finish the whole job the slow, certain way.
    """
    if not todo:
        return 0
    written = 0
    for i in range(0, len(todo), chunk):
        batch = todo[i:i + chunk]
        try:
            conn.execute(
                "UNWIND $pairs AS p "
                "MATCH (x:Character {id: p.x}), (y:Character {id: p.y}) "
                "CREATE (x)-[:HAS_MET]->(y)", {"pairs": batch})
            written += len(batch)
        except Exception as e:
            if i == 0:
                print(f"[fabric] batched insert unavailable ({e}) — "
                      f"falling back to one edge at a time")
            for p in todo[i:]:
                try:
                    conn.execute(
                        "MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
                        "CREATE (x)-[:HAS_MET]->(y)", p)
                    written += 1
                except Exception:
                    pass
            return written
    return written


# The social fabric: every soul has at least MET their own kin, and a
# handful of the faces they live beside. Bare HAS_MET edges only — no
# memories are written: an unenriched placeholder has seen a face, but
# their sheet (and any memories) still waits for the first hail/parley.
# Re-runnable every boot: one sweep of the existing edges up front, then
# only the missing ones are created (births and freshly-housed staff get
# their edges on the next start).
def ensure_social_fabric_met(conn):
    _z = zlib
    try:
        existing = set()
        res_e = conn.execute(
            "MATCH (a:Character)-[:HAS_MET]->(b:Character) RETURN a.id, b.id")
        while res_e.has_next():
            a, b = res_e.get_next()
            existing.add((a, b))

        pairs = set()
        _dead = dead_character_ids(conn)

        def _pair(a, b):
            # The dead meet no one anew — a widow's edge to her late spouse
            # already exists from when they lived; gen-dead parents get none.
            if a and b and a != b and a not in _dead and b not in _dead:
                pairs.add((a, b) if a < b else (b, a))

        # Blood and marriage — you have met the people you were born to.
        kin_queries = (
            "MATCH (a:Character)-[:IS_PARENT_OF]->(b:Character) RETURN a.id, b.id",
            "MATCH (a:Character)-[:IS_CHILD_OF]->(b:Character) RETURN a.id, b.id",
            "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) RETURN a.id, b.id",
            "MATCH (a:Character)-[:WIDOW_OF]-(b:Character) RETURN a.id, b.id",
            "MATCH (a:Character)<-[:IS_PARENT_OF]-(:Character)-[:IS_PARENT_OF]->"
            "(b:Character) WHERE a.id < b.id RETURN a.id, b.id",
        )
        for q in kin_queries:
            try:
                res_k = conn.execute(q)
                while res_k.has_next():
                    a, b = res_k.get_next()
                    _pair(a, b)
            except Exception:
                continue
        # The household: the living who share a roof have seen each other.
        # Small houses meet everyone; a 90-head castle gives each soul a
        # deterministic handful of colleagues instead of a full mesh.
        #
        # THE PLAYER IS NOT PART OF THE MESH. This pass exists so the staff
        # know who the nobles are — a scullion who cannot place her own lord
        # reads as a bug. It was never meant to run the other way: meshing the
        # LORD into his own roof handed him 70 names on the first boot, most
        # of them unenriched placeholders with no sheet and no voice, and put
        # a castle's worth of strangers in his roster before he had met a soul.
        # He earns his acquaintance the way the player earns everything else —
        # by hailing someone. His KIN edges are seeded above and stay: a man
        # knows his own mother without being introduced.
        by_home = {}
        _player_cid = None
        try:
            _res_p = conn.execute(
                "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
            if _res_p.has_next():
                _player_cid = _res_p.get_next()[0]
        except Exception:
            pass
        # Who counts as a KNOWN FACE in a big house (2026-09-10): the written
        # souls (they have sheets, they speak, they are the cast) and the
        # notables — the noble family and the council officers. In the first
        # live world the lord's own sister and his chancellor lived under one
        # roof unmet, because a keep's fabric was five colleagues a head.
        written = set()
        notable = set()
        res_h = conn.execute(
            "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND (s.type = 'Structure' OR s.type = 'Fortification') "
            "RETURN s.id, c.id, coalesce(c.is_placeholder, false), "
            "coalesce(c.is_noble, false), coalesce(c.council_of, '') <> ''")
        while res_h.has_next():
            sid, cid_h, ph, noble, officer = res_h.get_next()
            if cid_h == _player_cid:
                continue
            by_home.setdefault(sid, []).append(cid_h)
            if not ph:
                written.add(cid_h)
            if noble or officer:
                notable.add(cid_h)
        for sid, members in by_home.items():
            members.sort()
            # A mis-anchored flood makes the per-member colleague sort
            # O(N² log N) and would mesh strangers; truncate (sorted ids,
            # deterministic) so a sick structure still gets SOME fabric
            # while the home doctor heals it.
            if len(members) > 200:
                print(f"[fabric] structure {sid} holds {len(members)} "
                      f"residents — fabric capped at 200")
                members = members[:200]
            if len(members) <= 12:
                for i, a in enumerate(members):
                    for b in members[i + 1:]:
                        _pair(a, b)
            else:
                # A keep: the written cast all know each other, everyone
                # knows the notables by sight, and the rest is a handful of
                # colleagues apiece — the scullion still cannot name every
                # groom.
                core = [m for m in members if m in written]
                for i, a in enumerate(core):
                    for b in core[i + 1:]:
                        _pair(a, b)
                for a in members:
                    for b in members:
                        if a != b and b in notable:
                            _pair(a, b)
                for a in members:
                    others = sorted(
                        (m for m in members if m != a),
                        key=lambda m: _z.crc32(f"met:{a}:{m}".encode()))
                    for b in others[:5]:
                        _pair(a, b)

        # ONE STATEMENT PER BATCH, NOT PER EDGE.
        #
        # This loop used to issue a separate MATCH+CREATE round-trip for every
        # missing edge. That was tolerable while it ran at boot on a world whose
        # rulers and household staff did not exist yet (4408 edges, 8.52s), but
        # the forge runs it AFTER the houses are staffed — 15945 edges — and at
        # one query apiece that came to 36.44s, the single most expensive thing
        # in world generation.
        #
        # Same lesson as commit 953227b ("Half the boot was one sweep asking
        # four thousand times whether it was done", 8.06s -> 4.06s): the work
        # was never the problem, the round-trips were. UNWIND hands Kuzu the
        # whole batch at once.
        todo = []
        for a, b in sorted(pairs):
            for x, y in ((a, b), (b, a)):
                if (x, y) in existing:
                    continue
                todo.append({"x": x, "y": y})
                existing.add((x, y))
        created = _create_edges(conn, todo)
        if created:
            print(f"Seeded social-fabric HAS_MET: {created} edges "
                  f"({len(by_home)} households).")
    except Exception as e:
        print(f"Social-fabric HAS_MET seeding skipped: {e}")
