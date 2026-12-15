"""Memory table hygiene (movement-overhaul W9 / session-decay P4).

MemoryNode grows on every idle pulse, drama beat and tick; Kuzu 0.11.3 has
known heavy-write stalls, and an ever-growing table under a steady write
stream is a session-long slowdown. This daily prune bounds each NPC's pile
without touching anything narrative-bearing:

  * the PLAYER is exempt entirely — their memories are the chronicle;
  * importance >= 8 is immune (the unforgettable);
  * plan notes (mem_plan_*) and journal-typed rows are immune;
  * short-term rows inside the reader's own window are immune — see below;
  * a `long_term` row dated BEFORE the world began is immune — see below;
  * everyone else keeps their NEWEST `KEEP` beyond that.

THE LIFE BEFORE THE GAME IS NOT A TAIL TO TRIM. World-gen writes each soul's
own long memories dated across 1050-1065 with an importance around 5 — older
than everything and under the unforgettable floor, which made them the FIRST
rows this prune reached for and the only ones that can never be rewritten.
They are protected BY DATE, not by importance: importance also decides which
thirty memories the dialogue prompt carries, so raising it to save them would
have crowded out the day's real business instead.

THE VERBATIM WINDOW IS NOT NEGOTIABLE. A short_term row is the raw transcript
of a scene and is written with `importance: 0`, which made it the FIRST thing
this prune reached for — while the dialogue prompt reads short_term rows back
unsummarised for two game days (main.py, "Fetch Short Term Memories (last 2
days)"). A busy day at a full keep could therefore delete the very words a
soul is about to be asked to recall. Anything still inside that window is now
immune; the day it falls out of the window it becomes prunable like the rest.

Safe because every reader is top-K by importance or recency — the pruned
tail was invisible to prompts already.
"""
import datetime as _datetime

from db import recall as _recall

KEEP = 40
IMPORTANT = 8
# edge_history: the per-pair history (edge_memory_engine) - shown once per
# person, never an event to be trimmed.
PROTECTED_TYPES = ("journal", "plan", "goal", "edge_history")
# Must match the dialogue prompt's short-term window (days_passed <= 2).
STM_WINDOW_DAYS = 2
# The day the world opens. A copy of population_engine.START_DATE, held here
# as a literal on purpose: importing that module pulls scipy in through
# db/bond_rules, and this prune runs on the daily tick.
WORLD_START = _datetime.date(1066, 1, 1)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def daily_prune(conn, events=None):
    """Trim every over-cap NPC's prunable memories to the newest KEEP.
    Returns how many rows were deleted (0 on a quiet ledger)."""
    try:
        import datetime
        from db import word
        player_id = word.player_id(conn)

        # The floor under the verbatim window (see the module docstring).
        _today = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        _today = _today[0][0] if _today else None
        stm_floor = (_today - datetime.timedelta(days=STM_WINDOW_DAYS)
                     if isinstance(_today, datetime.date) else datetime.date.min)

        over = _rows(conn, """
            MATCH (c:Character)-[:HAS_MEMORY]->(m:MemoryNode)
            RETURN c.id, count(m) AS n
        """)
        deleted = 0
        for cid, n in over:
            if cid == player_id or n is None or int(n) <= KEEP + 10:
                continue
            rows = _rows(conn, """
                MATCH (c:Character {id: $cid})-[:HAS_MEMORY]->(m:MemoryNode)
                WHERE coalesce(m.importance, 0) < $imp
                  AND NOT coalesce(m.memory_type, '') IN $prot
                  AND NOT m.id STARTS WITH 'mem_plan_'
                  AND NOT m.id STARTS WITH 'mem_goal_'
                  AND NOT (coalesce(m.memory_type, '') = 'short_term'
                           AND m.current_date >= $stm_floor)
                  AND NOT (coalesce(m.memory_type, '') = 'long_term'
                           AND m.current_date < $genesis)
                RETURN m.id, m.current_date, m.current_time, m.importance,
                       m.emotional_resonance
            """, {"cid": cid, "imp": IMPORTANT, "prot": list(PROTECTED_TYPES),
                  "stm_floor": stm_floor, "genesis": WORLD_START})
            if len(rows) <= KEEP:
                continue
            # Keep the KEEP highest-scoring (db/recall: importance and
            # resonance, faded by a LOGARITHMIC age); newest breaks a tie.
            # Newest-first alone threw away a sharp old memory to keep a
            # dull recent one.
            _today_d = _today if isinstance(_today, datetime.date) else None
            def _rank(r):
                d = r[1]
                days = max(0, (_today_d - d).days) if (d and _today_d) else 0
                return (_recall.score(r[3], days, r[4] or 0),
                        d or datetime.date.min,
                        r[2] if r[2] is not None else -1)
            rows.sort(key=_rank, reverse=True)
            doomed = [r[0] for r in rows[KEEP:]]
            for chunk_at in range(0, len(doomed), 50):
                chunk = doomed[chunk_at:chunk_at + 50]
                conn.execute(
                    "MATCH (m:MemoryNode) WHERE m.id IN $ids DETACH DELETE m",
                    {"ids": chunk})
            deleted += len(doomed)
        if deleted and events is not None:
            print(f"[hygiene] pruned {deleted} stale memories")
        return deleted
    except Exception as e:
        print(f"[hygiene] memory prune skipped: {e}")
        return 0


# --- EventNode retention (intentions epic M7) -------------------------------
# NOTHING ANYWHERE DELETED AN EVENTNODE. The drama engine mints beats, the
# deed lane mints deeds, and the table only ever grew — on the same Kuzu that
# has known heavy-write stalls, and under a write stream the intentions epic
# makes heavier by handing deeds to NPCs.
#
# The cap is per FORT, not global: a fort's story is what its own beats say,
# and one busy keep must never starve another. Settled beats are the only
# ones dropped — a 'scheduled' beat has not happened yet and is not history
# to be forgotten, and a live rumour is still travelling.
EVENT_KEEP_DAYS = 60          # a fortnight of seasons; rumours run far shorter
EVENT_SETTLED = ("occurred", "done", "resolved", "expired",
                 "collected", "lapsed")      # a commission, collected or lapsed (db/commissions.py)


def prune_events(conn, events=None, keep_days=EVENT_KEEP_DAYS):
    """Drop long-settled EventNodes. Returns how many were forgotten."""
    try:
        import datetime
        row = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = row[0][0] if row else None
        if not isinstance(today, datetime.date):
            return 0
        cutoff = today - datetime.timedelta(days=keep_days)
        doomed = [r[0] for r in _rows(
            conn,
            """
            MATCH (e:EventNode)
            WHERE e.created_date < $cut AND e.state IN $settled
              AND e.type <> 'visit'
            RETURN e.id
            """, {"cut": cutoff, "settled": list(EVENT_SETTLED)})]
        for at in range(0, len(doomed), 50):
            conn.execute(
                "MATCH (e:EventNode) WHERE e.id IN $ids DETACH DELETE e",
                {"ids": doomed[at:at + 50]})
        if doomed and events is not None:
            print(f"[hygiene] forgot {len(doomed)} long-settled events")
        # A visit is NOT pruned by created_date: it is proposed weeks ahead and
        # its stay can outlast a fortnight; its own pass counts from the day he
        # left (below).
        return len(doomed) + prune_visits(conn, today.toordinal(), events)
    except Exception as e:
        print(f"[hygiene] event prune skipped: {e}")
        return 0


VISIT_TERMINAL = ("done", "declined", "lapsed", "cancelled", "broken")
VISIT_KEEP_DAYS = 60


def prune_visits(conn, today_ord, events=None, keep_days=VISIT_KEEP_DAYS):
    """Drop long-finished visit nodes (type 'visit', terminal state). The
    depart_day lives in the detail JSON, which the settled-event query cannot
    read, so it is parsed here: a visit goes when the day it left (or was to
    have left) AND the day it was minted are both more than keep_days gone."""
    try:
        import json
        doomed = []
        for eid, det, created in _rows(
                conn,
                "MATCH (e:EventNode) WHERE e.type = 'visit' "
                "AND e.state IN $term RETURN e.id, e.detail, e.created_date",
                {"term": list(VISIT_TERMINAL)}):
            try:
                depart = int((json.loads(det) if det else {}).get("depart_day") or 0)
            except (TypeError, ValueError):
                depart = 0
            made = created.toordinal() if hasattr(created, "toordinal") else 0
            if int(today_ord) - max(depart, made) > keep_days:
                doomed.append(eid)
        for at in range(0, len(doomed), 50):
            conn.execute(
                "MATCH (e:EventNode) WHERE e.id IN $ids DETACH DELETE e",
                {"ids": doomed[at:at + 50]})
        if doomed and events is not None:
            print(f"[hygiene] forgot {len(doomed)} long-finished visits")
        return len(doomed)
    except Exception as e:
        print(f"[hygiene] visit prune skipped: {e}")
        return 0


# --- Deed retention (Crimes & Punishment C1) --------------------------------
# A Deed is the law's and the secrets' ONE record (db/deeds.py), and a lover's
# tenderness, a witnessed kiss, a duel are minted all game long. What is kept
# FOREVER: any crime, any deed a case points at, anything a secret is made of
# (shameful), world-gen's own deeds, a standing concealment, and anything
# someone outside the deed knows (a rumour of it is still travelling).
# What goes: an old, unknown, innocent deed - nobody but its own doers carries
# it, no court asks after it, no shame attaches to it.
DEED_KEEP_DAYS = 60


def prune_deeds(conn, now_min, keep_days=DEED_KEEP_DAYS, events=None):
    """Drop long-gone innocent deeds. A deed goes only when ALL hold: older
    than keep_days, crime_key '', not shameful (deeds.is_shameful), no
    CaseNode.deed_id points at it, origin is not 'worldgen', it is not an
    ongoing concealment, and nobody outside the souls INVOLVED_IN it knows it.
    The candidate set is built in Python (Kuzu correlated EXISTS is
    unreliable). Returns how many were forgotten."""
    try:
        from db import deeds, deed_catalog
        cutoff = int(now_min) - int(keep_days) * 1440
        cand = _rows(
            conn,
            "MATCH (d:Deed) WHERE d.minute < $cut AND d.crime_key = '' "
            "AND d.origin <> 'worldgen' AND d.origin <> 'annals' "
            "RETURN d.id, d.kind, d.crime_key, d.origin, d.facts, d.ongoing "
            "ORDER BY d.id", {"cut": cutoff})
        if not cand:
            return 0
        cand_ids = []
        for did, kind, crime, origin, facts, ongoing in cand:
            if origin in ("worldgen", "annals") or bool(ongoing):
                continue
            spec = deed_catalog.CATALOG.get(kind or "")
            if spec is not None and int(getattr(spec, "salience", 0) or 0) >= 6:
                continue            # a death, a wedding: the record keeps it
            deed = {"kind": kind or "", "crime_key": crime or "",
                    "origin": origin or "",
                    "facts": [f for f in (facts or "").split(",") if f]}
            if deeds.is_shameful(deed):
                continue
            cand_ids.append(did)
        if not cand_ids:
            return 0
        p_ids = {"ids": cand_ids}
        cased = {r[0] for r in _rows(
            conn, "MATCH (k:CaseNode) WHERE k.deed_id IN $ids "
                  "RETURN k.deed_id", p_ids)}
        # A memory that is OF a deed keeps the deed (read once; set
        # difference in Python - correlated EXISTS is unreliable).
        remembered = {r[0] for r in _rows(
            conn, "MATCH (m:MemoryNode) WHERE m.deed_id IN $ids "
                  "RETURN DISTINCT m.deed_id", p_ids)}
        # A parent affair whose occurrences still stand is the occurrences'
        # home (set difference in Python; correlated EXISTS is unreliable).
        parents_of_live = {r[0] for r in _rows(
            conn, "MATCH (d:Deed) WHERE d.part_of IN $ids "
                  "RETURN DISTINCT d.part_of", p_ids)}
        inside = {}
        outside = set()
        for did, cid, role in _rows(
                conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                      "WHERE d.id IN $ids RETURN d.id, c.id, r.role", p_ids):
            if (role or "") in ("", "actor", "partner", "guest", "companion",
                                "mourner", "attendee"):
                inside.setdefault(did, set()).add(cid)
            else:
                # victim / subject / child / turner: someone else carries it
                outside.add(did)
        for did, cid in _rows(
                conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed) "
                      "WHERE d.id IN $ids RETURN d.id, c.id", p_ids):
            if cid not in inside.get(did, ()):
                outside.add(did)
        doomed = [did for did in cand_ids
                  if did not in cased and did not in outside
                  and did not in remembered and did not in parents_of_live]
        for at in range(0, len(doomed), 50):
            conn.execute(
                "MATCH (d:Deed) WHERE d.id IN $ids DETACH DELETE d",
                {"ids": doomed[at:at + 50]})
        if doomed and events is not None:
            print(f"[hygiene] forgot {len(doomed)} old innocent deeds")
        return len(doomed)
    except Exception as e:
        print(f"[hygiene] deed prune skipped: {e}")
        return 0
