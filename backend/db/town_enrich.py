"""town_enrich - write the souls the lord MEANS to meet, and only them (Towns, B8).

THE USER'S RULE (2026-11-12): walking past people must never write them. A walk
across a city refreshes /life every second, every written soul costs model load for
good, and a background sheet in flight delays his own hail (the sheet slot is
shared). So a thin soul is queued here only on a sign of INTENT:

  1. the KEEPER of a signed building, when the lord stands at its door or steps in
     (`note_door`);
  2. the PARTIES of a live town matter (a petition, a case at the moot) living in
     the town he is in, read once when he enters it (`note_town`);
  3. a street soul he has STOPPED beside, or hovers with the cursor (`note_street`:
     the client decides dwell/hover and sends the ids it holds right now).

When he walks away from a street soul of (3) and her sheet has not begun she is
dropped (`idle_engine.drop_enrich_street`); a sheet in flight finishes; keepers and
matter parties are never dropped. Hail is unchanged: choosing Parley writes the soul
on the spot (/api/hail), not here.

Every queue is `ENRICH_RANK_ARRIVAL`. Callers run these only AFTER their own Kuzu
queries are done (the enrichment thread shares the connection). Nothing here raises.
"""
import threading

_lock = threading.Lock()
_STREET = {}          # cid -> settlement id: souls queued by dwell/hover, droppable
_LAST_TOWN = {"id": ""}


def reset():
    with _lock:
        _STREET.clear()
        _LAST_TOWN["id"] = ""


def _one(conn, q, p):
    res = conn.execute(q, p)
    return res.get_next() if res.has_next() else None


def _thin_and_alive(conn, cid):
    row = _one(conn,
               "MATCH (c:Character {id: $id}) "
               "RETURN coalesce(c.is_placeholder, false), coalesce(c.is_dead, false)",
               {"id": cid})
    return bool(row) and bool(row[0]) and not bool(row[1])


def _thin(conn, cids):
    """The thin, living ones of `cids` - ALL the Kuzu reads, done before any enqueue
    (the enrichment thread shares the connection)."""
    out = []
    for c in cids:
        try:
            if c and _thin_and_alive(conn, c):
                out.append(c)
        except Exception as exc:
            print(f"[town_enrich] read of {c} skipped: {exc}")
    return out


def _queue_all(conn, cids, why, mark_street=False):
    """Queue each cid at ARRIVAL rank (no Kuzu reads here). -> those newly queued.
    `mark_street` = a street soul (droppable): the enqueue carries `street=True`, so a
    dropped entry still waiting in the queue is REVIVED with her tag kept (a re-held soul
    must stay droppable); any non-street enqueue clears the tag."""
    from db import idle_engine
    queued = []
    for c in cids:
        try:
            if idle_engine.enqueue_enrichment(
                    conn, c, why=why, rank=idle_engine.ENRICH_RANK_ARRIVAL,
                    street=bool(mark_street)):
                queued.append(c)
                if mark_street:
                    idle_engine.mark_enrich_street(c)
        except Exception as exc:
            print(f"[town_enrich] {c} not queued: {exc}")
    return queued


def _plan_street(conn, held, player_id=None):
    """The Kuzu READS of note_street: -> (gone, fresh_thin)."""
    want = []
    for c in held or ():
        c = str(c or "")
        if c and c != player_id and c not in want:
            want.append(c)
    with _lock:
        gone = [c for c in _STREET if c not in want]
        fresh = [c for c in want if c not in _STREET]
    return gone, _thin(conn, fresh)


def _apply_street(conn, settlement_id, gone, fresh_thin):
    from db import idle_engine
    queued, dropped = [], []
    for c in gone:
        try:
            if idle_engine.drop_enrich_street(c):
                dropped.append(c)
        except Exception as exc:
            print(f"[town_enrich] drop of {c} failed: {exc}")
        with _lock:
            _STREET.pop(c, None)
    for c in _queue_all(conn, fresh_thin, "the lord stopped beside her",
                        mark_street=True):
        with _lock:
            _STREET[c] = settlement_id
        queued.append(c)
    return queued, dropped


def note_street(conn, settlement_id, held, player_id=None):
    """`held`: the souls the lord is dwelling beside or hovering right now (the whole
    current set). Queues the new ones; drops any earlier street soul no longer held
    whose sheet has not started. -> (queued ids, dropped ids)."""
    gone, fresh_thin = _plan_street(conn, held, player_id)
    return _apply_street(conn, settlement_id, gone, fresh_thin)


def keeper_of(conn, structure_id):
    """The living keeper of a signed building (a counter, an inn or a stall-house):
    the master of trade of a shop, else the venue's staff soul. None when it keeps none."""
    import json
    from db import trade_catalog as tc
    from db import trade_engine, venue_menu
    row = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.type, n.blob",
               {"id": structure_id})
    if not row or row[0] != "Structure":
        return None
    try:
        blob = json.loads(row[1]) if row[1] else {}
    except Exception:
        blob = {}
    subcat = blob.get("charter_subcategory") or ""
    if subcat in tc.SHOP_STOCK:
        m = trade_engine._master_of(conn, structure_id, subcat)
        if m and m.get("cid"):
            return m["cid"]
    k = venue_menu.keeper_of(conn, structure_id)
    if k:
        return k
    if subcat:
        # a church, a mill, an apothecary, a hall...: any other signed building keeps its
        # living master or role-holder (the same reader the street's shop names use).
        from db import shop_names
        kp = shop_names._living_keeper(conn, structure_id, subcat)
        if kp and kp.get("cid"):
            return kp["cid"]
    return None


def note_door(conn, structure_id):
    """The lord stands at this building's door or has stepped in: write its keeper.
    The keeper is never dropped (a street flag on her is cleared by the enqueue)."""
    try:
        cid = keeper_of(conn, structure_id)
    except Exception as exc:
        print(f"[town_enrich] keeper of {structure_id} skipped: {exc}")
        return None
    if not cid:
        return None
    with _lock:
        _STREET.pop(cid, None)
    thin = _thin(conn, [cid])
    return cid if _queue_all(conn, thin, "keeper of a house he came to") else None


def matter_parties(conn, settlement_id, locate):
    """The parties of the live town matters that are standing in `settlement_id`:
    open petitions (the petitioner and whom he petitions against) and hall cases in
    the town's county (accused and victim). `locate(cid)` -> the settlement a soul
    stands in ('' if none)."""
    out = []
    try:
        from db import petitions
        for p in petitions.open_petitions(conn):
            for c in (p.get("cid"), p.get("target_cid")):
                if c and c not in out:
                    out.append(c)
    except Exception as exc:
        print(f"[town_enrich] petitions skipped: {exc}")
    try:
        from db import justice_engine
        county = justice_engine.county_of(conn, settlement_id)
        if county:
            res = conn.execute(
                "MATCH (k:CaseNode) WHERE k.court = 'hall' AND k.county_id = $c "
                "AND k.accused_id <> '' AND k.state IN ['accused'] "
                "RETURN k.accused_id, coalesce(k.victim_id, '') ORDER BY k.id",
                {"c": county})
            while res.has_next():
                for c in res.get_next():
                    if c and c not in out:
                        out.append(c)
    except Exception as exc:
        print(f"[town_enrich] cases skipped: {exc}")
    return [c for c in out if locate(c) == settlement_id]


def _plan_town(conn, settlement_id, locate):
    """The Kuzu READS of note_town: -> the thin parties, or None when this town's matters
    were already read (his memory of the last town)."""
    with _lock:
        if _LAST_TOWN["id"] == settlement_id:
            return None
        _LAST_TOWN["id"] = settlement_id
    return _thin(conn, matter_parties(conn, settlement_id, locate))


def _apply_town(conn, parties):
    if not parties:
        return []
    with _lock:
        for c in parties:
            _STREET.pop(c, None)
    return _queue_all(conn, parties, "a party to a matter in the town he is in")


def note_town(conn, settlement_id, locate):
    """Once per town entry: queue the parties of its live matters. -> queued ids."""
    return _apply_town(conn, _plan_town(conn, settlement_id, locate))


def note_intent(conn, settlement_id, locate, held, door=None, player_id=None):
    """One /intent: EVERY Kuzu read first (matter parties, the door's keeper, the held
    street souls), THEN all the enqueues - an enqueue starts a thread on this same
    connection, so no read may follow one. Leaving the street (an empty held set with no
    door, after his matters were read) forgets the last town, so a return reads them again.
    -> {"matters", "keeper", "queued", "dropped"}."""
    parties = _plan_town(conn, settlement_id, locate)
    keeper = None
    keeper_thin = []
    if door:
        try:
            keeper = keeper_of(conn, str(door))
        except Exception as exc:
            print(f"[town_enrich] keeper of {door} skipped: {exc}")
        if keeper:
            keeper_thin = _thin(conn, [keeper])
    gone, fresh_thin = _plan_street(conn, held, player_id)
    # ---- reads done; enqueues from here ----
    out = {"matters": _apply_town(conn, parties), "keeper": None, "queued": [], "dropped": []}
    if keeper:
        with _lock:
            _STREET.pop(keeper, None)
        if _queue_all(conn, keeper_thin, "keeper of a house he came to"):
            out["keeper"] = keeper
    out["queued"], out["dropped"] = _apply_street(conn, settlement_id, gone, fresh_thin)
    if parties is None and not door and not [h for h in (held or ()) if h]:
        with _lock:
            if _LAST_TOWN["id"] == settlement_id:
                _LAST_TOWN["id"] = ""
    return out
