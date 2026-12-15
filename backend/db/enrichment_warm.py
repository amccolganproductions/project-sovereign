"""Write a hall's souls BEFORE the player speaks to anyone in it.

The lazy door (main.generate_placeholder_character_on_demand) was built for
one soul at a time, at the moment of contact: `_accost_enrich` blocks on a
45-second completion the first time anybody addresses a thin soul, and pays
the prompt setup alone for each one. That was tolerable while the only thin
souls were scullions. Since db/enrich_tier.py the liege's own family and
every ruler's court are generated thin, so a lord who rides to his liege's
keep would meet a hall of people who each cost a stall before they could
answer him.

The portrait engine already learned this economy and states it as law: NEVER
take a turn for a single face — pay the setup once, per BATCH, at a moment
when nothing else wants the GPU. This is that law for souls. When a fort is
materialized (its first approach), the cast that matters — the ruling family
and the sworn officers — is written in batches on the BACKGROUND slot, so the
hall is warm by the time the player walks into it.

WHO IS WARMED, and who still waits:
  * anyone holding a title, anyone with a council seat, anyone noble;
  * NOT the courtiers' kin, the scullions, grooms and hearth-hands — the
    moment of contact is when they are written (the user's rule, 2026-09-06:
    enrich on being talked to), and the approach-tier stamp is no longer a
    reason on its own, because world-gen puts it on everyone who is not eager.
"""
from db import enrich_tier
from db.roster import fort_tree_ids


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def thin_cast_of(conn, fort_id, limit=12):
    """The thin souls under this fort's roof who are worth writing early,
    most important first. Deterministic order (rank, then id) so two runs of
    the same world warm the same faces in the same sequence."""
    ids = fort_tree_ids(conn, fort_id)
    if not ids:
        return []
    rows = _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE l.id IN $ids "
        "AND coalesce(c.is_placeholder, false) = true "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false), "
        "coalesce(c.council_of, ''), coalesce(c.enrich_tier, 2)",
        {"ids": sorted(ids)})
    titled = {r[0] for r in _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}

    scored = []
    for cid, roles, is_noble, council_of, tier in rows:
        # THE APPROACH TIER IS NOT A RANK ANY MORE. World-gen stamps it on
        # everyone who is not eager, so "world-gen said so" caught the
        # chancellor's wife, the captain's daughter and the huntsman's father
        # - a whole hall of courtiers' kin written the first time the lord
        # walked in, none of whom he had met. The user's rule (2026-09-06): a
        # soul is written when TALKED TO (acquaintance.ensure_has_met queues
        # it); the warm keeps only the cast a lord meets on arrival by
        # station - the ruler, the sworn officers, the ruling family.
        if cid in titled:
            rank = 0                      # the ruler themself
        elif council_of:
            rank = 1                      # a sworn officer
        elif is_noble:
            rank = 2                      # kin of the house
        else:
            continue                      # everyone else waits to be spoken to
        scored.append((rank, cid))
    scored.sort()
    kept = [cid for _rank, cid in scored[:max(0, limit)]]
    # NO SILENT CAP: a warm-up that quietly covered half the hall reads exactly
    # like one that covered all of it. Whoever is dropped here is not lost —
    # they are written the moment somebody speaks to them — but say so.
    if len(scored) > len(kept):
        print(f"[warm] {fort_id}: warming {len(kept)} of {len(scored)} — "
              f"the remaining {len(scored) - len(kept)} wait to be spoken to")
    return kept


def warm_fort(conn, fort_id, limit=12, reason=""):
    """Write this fort's ruling cast, in batches. Returns how many landed.
    NEVER raises: a warm-up is an optimisation, and every soul it misses is
    still written the moment somebody speaks to them."""
    try:
        # A parked or queued warm-up can predate a reopen: use the live handle.
        import world_manager
        conn = world_manager.live_conn(conn)
        cids = thin_cast_of(conn, fort_id, limit)
        if not cids:
            return 0
        import mainref
        return mainref.live_main().materialize_cast(
            conn, cids, reason=reason or f"warming {fort_id}")
    except Exception as exc:
        print(f"[warm] fort {fort_id} skipped: {exc}")
        return 0


def warm_fort_async(conn, fort_id, limit=12, reason=""):
    """Queue the warm-up on the ambient background slot — the same one the
    portrait drain uses, so a warm-up can never block the player's own
    request or race a paint. Returns False when the slot is already busy;
    the next approach (or the moment of contact) picks the work up.

    WHILE THE LORD IS MID-PARLEY the warm-up is PARKED instead (2026-09-27,
    parley_session.player_parley_busy): a batch of whole-soul completions
    beside his own turn is exactly the background load that took a parley
    from 3 s to 35 s a turn. Parked work is not dropped — the idle pump's
    drain queues it once his talk is over, and keeps retrying while the
    ambient slot is busy (a parked warm-up has no "next approach" to fall
    back on). Returns True when parked: the work is in hand."""
    try:
        import parley_session as _ps_w

        def _later():
            try:
                if not thin_cast_of(conn, fort_id, 1):
                    return True       # written meanwhile — nothing left
                import tick_engine as _te_w
                if _te_w.queue_background(
                        lambda _evs: warm_fort(conn, fort_id, limit, reason)):
                    return True
            except Exception as _lx:
                print(f"[warm] parked warm-up of {fort_id} failed: {_lx}")
                return True
            return _ps_w.RETRY_LATER  # slot busy: park it again

        if _ps_w.defer_while_parley(_later, label=f"warming {fort_id}",
                                    key=f"warm:{fort_id}"):
            return True
    except Exception as exc:
        print(f"[warm] parley check for {fort_id} skipped: {exc}")
    try:
        if not thin_cast_of(conn, fort_id, 1):
            return False  # nothing to do — do not burn the slot
        import tick_engine
        return tick_engine.queue_background(
            lambda _evs: warm_fort(conn, fort_id, limit, reason))
    except Exception as exc:
        print(f"[warm] queueing fort {fort_id} skipped: {exc}")
        return False
