"""
station_meetings.py - the lord has MET his liege and his vassal rulers by
station (Realm Statecraft wave 2, plan section 2.1 "Met by station").

A lord is introduced to the man he swears to and to the rulers who swear to
him: they are HAS_MET without a parley. Run at boot, in the daily pass and
after a peace that moved a title; idempotent; a soul already met is untouched.

THE LAW (plan "Laws every brief restates"): NEVER mint HAS_MET onto a raw
placeholder. acquaintance.ensure_has_met writes the edge FIRST and queues the
soul's enrichment second, so it is NOT the door for a thin soul. A placeholder
liege or vassal is sent to the enrichment door (idle_engine.enqueue_enrichment,
the one door for "this soul must be able to think") and given no edge now; the
next run, once the sheet exists, mints it. The same shape as
opening_hook._meet_lord. Under SOVEREIGN_NO_LLM the enrichment door queues
nothing, honestly, and the edge waits.

Who: the holder of the NEAREST de facto liege of each title the lord holds,
and the holders of the titles that are DIRECT de facto vassals of his titles.
(The whole liege chain up is KNOWN by position in realm_knowledge; it is not
a meeting.)

POST-COMMIT ONLY: this writes graph edges; never call it inside a
transaction that can roll back.
"""
from db import realm_knowledge as rk


def targets(conn, sv=None, pid=None):
    """[(cid, 'liege'|'vassal')] in a stable order: the lord's station."""
    pid = pid or rk.player_id(conn)
    if not pid:
        return []
    sv = sv or rk.Survey(conn, pid, graph_only=True)
    out, seen = [], {pid}
    mine = sorted(sv.held.get(pid) or [])
    for t in mine:
        up = sv.chain_up(t)
        if up:
            h = sv.holder.get(up[0])
            if h and h not in seen:
                seen.add(h)
                out.append((h, "liege"))
    for t in mine:
        for kid in sorted(sv._kids.get(t, ())):
            h = sv.holder.get(kid)
            if h and h not in seen:
                seen.add(h)
                out.append((h, "vassal"))
    return out


def run(conn):
    """Meet the lord's liege and vassal rulers. Returns
    {"met": [cid], "already": [cid], "pending": [cid]} - `pending` are the
    placeholders sent to enrichment (no edge until they have a sheet)."""
    out = {"met": [], "already": [], "pending": []}
    pid = rk.player_id(conn)
    if not pid:
        return out
    sv = rk.Survey(conn, pid, graph_only=True)   # only the graph is read
    want = targets(conn, sv, pid)
    if not want:
        return out
    ids = [c for c, _w in want]
    ph = {r[0]: bool(r[1]) for r in rk._rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids "
              "RETURN c.id, coalesce(c.is_placeholder, false)", {"ids": ids})}
    met = {r[0] for r in rk._rows(
        conn, "MATCH (v:Character {id: $v})-[:HAS_MET]->(o:Character) "
              "WHERE o.id IN $ids RETURN o.id", {"v": pid, "ids": ids})}
    for cid, why in want:
        if cid not in ph:
            continue
        if cid in met:
            out["already"].append(cid)
            continue
        if ph[cid]:
            out["pending"].append(cid)
            try:
                from db import idle_engine
                idle_engine.enqueue_enrichment(conn, cid, why=why)
            except Exception as exc:
                print(f"[station] enrichment of {cid} not queued: {exc}")
            continue
        from db.acquaintance import ensure_has_met
        ensure_has_met(conn, pid, cid)
        out["met"].append(cid)
    if out["met"]:
        rk.invalidate()
        print(f"[station] the lord is introduced to {len(out['met'])} "
              f"liege/vassal ruler(s) by station")
    return out
