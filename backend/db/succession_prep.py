"""THE HEIR MEETS HIS CIRCLE BEHIND THE LOADING SCREEN (2026-10-31).

When the lord dies and an heir takes the seat, the heir's circle (household,
council, kin, neighbouring rulers) is mostly unwritten placeholder souls. The boot
doctors introduce a lord to that circle - and each introduction to a thin soul
queues a whole-soul enrichment. Done only at the NEXT boot and with no limit, a
real log showed 54 souls queued at once on the two-slot model (2-18 s a request;
llama-server crashed on a weaker PC).

This is the one background job the succession screen starts (after /ack):

  meeting    the same circle-seeding the boot doctors do, for the NEW player
             (main.seed_kin_met, station_meetings.run, ruler_circle.meet_player_circle,
             household_generator.ensure_lord_knows_his_circle), then queues his
             INNER CIRCLE (kin, council, his seat) - the souls the screen waits for.
  swapping   main.use_forge_model(): on the offload tiers the Fast model (the E4B) writes
             far quicker; remembered so it is put back. Parallel 2 (both slots:
             nothing else needs the model during the loading screen). Skipped when
             nothing is queued - no relaunch for an empty queue.
  writing    wait until idle_engine.enrich_pending() == 0 (45 min cap; skip() ends it).
  restoring  parallel 1; main.restore_player_model() if we swapped. Then done.
             Whatever happens (a failure, a skip) the finally puts both back.

One at a time: a start while running is a no-op returning the status. A skip, or a
process quit, leaves queued souls to carry on in the background at parallel 1; a
quit mid-swap is healed by the boot, which restores the saved model.
"""
import json
import os
import threading
import time

import mainref
import world_manager

# Building a shipped tutorial template (tools/tutorial_worlds, user 11-21): the
# job also writes db/template_cast's wider cast (castle, seat town, ruler circle)
# and leaves the list beside the world for the painter. Never set in play.
TEMPLATE_PREBAKE = os.environ.get("SOVEREIGN_TEMPLATE_PREBAKE") == "1"
TEMPLATE_CAST_FILE = "template_cast.json"

WAIT_CAP_S = (4 * 60 if TEMPLATE_PREBAKE else 45) * 60
POLL_S = 0.5
RUNNING_WAIT_S = 120.0
RETRIES = 2                # passes over the souls whose write failed     # a completion already running when we want to swap

_LOCK = threading.Lock()
_STATE = {"phase": "idle", "total": 0, "done": 0, "left": 0,
          "unwritten": 0, "fast_model": False, "error": None}
_RUN = {"thread": None, "skip": threading.Event()}


def status():
    with _LOCK:
        return dict(_STATE)


def _set(**kw):
    with _LOCK:
        _STATE.update(kw)


def _running():
    t = _RUN["thread"]
    return t is not None and t.is_alive()


def start(conn):
    """Start the job (one at a time). Returns the status either way."""
    with _LOCK:
        if _running():
            return dict(_STATE)
        _RUN["skip"] = threading.Event()
        _STATE.update(phase="meeting", total=0, done=0, left=0,
                      unwritten=0, fast_model=False, error=None)
        t = threading.Thread(target=_job, args=(conn, _RUN["skip"]),
                             name="succession-prep", daemon=True)
        _RUN["thread"] = t
        t.start()
        return dict(_STATE)


def skip():
    """Stop waiting: the job goes straight to restoring. Queued souls carry on
    in the background at parallel 1. Returns the status."""
    _RUN["skip"].set()
    return status()


def _meet(conn):
    """The boot doctors' circle-seeding, for whoever the player is NOW. Each
    guarded alone: one door failing must not cost the rest."""
    m = mainref.live_main()
    with world_manager.background_job("succession_prep") as ok:
        if not ok:
            return
        conn = world_manager.live_conn(conn)
        steps = []
        if m is not None and hasattr(m, "seed_kin_met"):
            steps.append(("kin-met", lambda: m.seed_kin_met(conn)))
        from db import station_meetings, ruler_circle, household_generator
        steps += [
            ("station", lambda: station_meetings.run(conn)),
            ("ruler_circle", lambda: ruler_circle.meet_player_circle(conn)),
            ("household", lambda: household_generator.ensure_lord_knows_his_circle(conn)),
            ("inner-circle", lambda: _RUN.__setitem__("inner", _queue_inner_circle(conn))),
        ]
        for name, fn in steps:
            try:
                fn()
            except Exception as exc:
                print(f"[succession_prep] {name} skipped: {exc}")


# The new lord's INNER CIRCLE, written behind the screen (user, 2026-10-31):
# kin, council and the people of his seat. As an NPC he met far more (a sibling
# heir in a fresh world has met ~85, ~70 of them never written - enrichment
# follows only the PLAYER's meetings); writing all of them is a world-gen-length
# wait. The rest the idle pump queues as they come into his roster, one at a
# time behind the gate, without blocking his dialogue.
_INNER_QUERIES = (
    # kin: parents, children, siblings, spouse
    "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]-(x:Character) RETURN x.id",
    "MATCH (p:Character {id: $p})<-[:IS_PARENT_OF]-(:Character)-[:IS_PARENT_OF]->(x:Character) "
    "WHERE x.id <> $p RETURN x.id",
    "MATCH (p:Character {id: $p})-[:MARRIED_TO]-(x:Character) RETURN x.id",
    # his council
    "MATCH (x:Character) WHERE x.council_of = $p RETURN x.id",
    # the people of his seat
    "MATCH (p:Character {id: $p}), (x:Character) WHERE coalesce(p.home_id, '') <> '' "
    "AND x.home_id = p.home_id AND x.id <> $p RETURN x.id",
)


def _queue_inner_circle(conn):
    """Queue every living, still-thin soul of the new lord's inner circle;
    returns their cids (the ones the screen waits for)."""
    from db import idle_engine as ie
    res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
    if not res.has_next():
        return set()
    pid = res.get_next()[0]
    ids = set()
    for q in _INNER_QUERIES:
        try:
            r = conn.execute(q, {"p": pid})
            while r.has_next():
                v = r.get_next()[0]
                if v:
                    ids.add(v)
        except Exception as exc:
            print(f"[succession_prep] inner-circle read skipped: {exc}")
    if TEMPLATE_PREBAKE:
        try:
            from db import template_cast, world_paths
            wide = template_cast.select(conn, pid)
            ids.update(wide)
            path = os.path.join(world_paths.world_dir(world_paths.active_world_id()),
                                TEMPLATE_CAST_FILE)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(sorted(ids), f)
            print(f"[succession_prep] template pre-bake: {len(ids)} soul(s) listed in {path}")
        except Exception as exc:
            print(f"[succession_prep] template cast skipped: {exc}")
    if not ids:
        return set()
    r = conn.execute(
        "MATCH (x:Character) WHERE x.id IN $ids "
        "AND coalesce(x.is_placeholder, false) = true "
        "AND coalesce(x.is_dead, false) = false RETURN x.id",
        {"ids": sorted(ids)})
    inner = set()
    while r.has_next():
        cid = r.get_next()[0]
        inner.add(cid)
        ie.enqueue_enrichment(conn, cid, why="the new lord's inner circle")
    print(f"[succession_prep] {len(inner)} soul(s) of the new lord's inner circle to be written")
    return inner


def _job(conn, skip_ev):
    from db import idle_engine as ie
    switched = False
    try:
        # Hold the gate while the circle is queued: no completion may be mid-call
        # when the model is relaunched under it.
        ie.hold_enrich(True)
        _set(phase="meeting")
        _RUN["inner"] = set()
        _meet(conn)
        inner = set(_RUN.get("inner") or ())
        pending = ie.enrich_inflight_of(inner)
        _set(total=pending, done=0, left=pending)
        if pending > 0 and not skip_ev.is_set():
            _set(phase="swapping")
            end = time.monotonic() + RUNNING_WAIT_S
            while ie.enrich_running() > 0 and time.monotonic() < end:
                time.sleep(POLL_S)
            m = mainref.live_main()
            if m is not None:
                switched = bool(m.use_forge_model())
            _set(fast_model=switched)
            ie.set_enrich_parallel(2)
            ie.set_enrich_only(inner)       # his circle first; the rest wait
        ie.hold_enrich(False)
        _set(phase="writing")
        deadline = time.monotonic() + WAIT_CAP_S
        total = status()["total"]
        tries = 0
        while not skip_ev.is_set() and time.monotonic() < deadline:
            left = ie.enrich_inflight_of(inner)
            total = max(total, left)
            _set(total=total, left=left, done=total - left)
            if left == 0:
                # A FAILED write leaves the queue too, the soul still thin, so an
                # empty queue is not a written circle (10-31: the model died and
                # the screen counted 24 failures as done). Try them again.
                thin = _still_thin(conn, inner)
                if not thin:
                    break
                if tries >= RETRIES:
                    print(f"[succession_prep] {len(thin)} soul(s) still unwritten after "
                          f"{RETRIES} retries - the game writes them when they are met")
                    _set(unwritten=len(thin), left=len(thin), done=total - len(thin))
                    break
                tries += 1
                print(f"[succession_prep] {len(thin)} write(s) failed - trying them "
                      f"again ({tries}/{RETRIES})")
                _set(left=len(thin), done=total - len(thin))
                for cid in thin:
                    ie.enqueue_enrichment(conn, cid, why="the new lord's inner circle, again")
            skip_ev.wait(POLL_S)
        _set(phase="restoring")
    except Exception as exc:
        print(f"[succession_prep] failed: {exc}")
        _set(error=str(exc)[:300])
        _finish(ie, switched, failed=True)
        return
    _finish(ie, switched, failed=False)


def _still_thin(conn, cids):
    """The souls of `cids` still unwritten (placeholders), alive."""
    if not cids:
        return set()
    r = conn.execute(
        "MATCH (x:Character) WHERE x.id IN $ids "
        "AND coalesce(x.is_placeholder, false) = true "
        "AND coalesce(x.is_dead, false) = false RETURN x.id",
        {"ids": sorted(cids)})
    out = set()
    while r.has_next():
        out.add(r.get_next()[0])
    return out


def _finish(ie, switched, failed):
    err = None
    try:
        ie.hold_enrich(False)
        ie.set_enrich_only(None)
        ie.set_enrich_parallel(1)
        if switched:
            m = mainref.live_main()
            if m is not None:
                m.restore_player_model()
    except Exception as exc:
        err = str(exc)[:300]
        print(f"[succession_prep] restore failed: {exc}")
    left = ie.enrich_inflight_of(_RUN.get("inner") or ()) + _STATE["unwritten"]
    with _LOCK:
        if failed or err:
            _STATE.update(phase="failed", error=_STATE["error"] or err)
        else:
            _STATE.update(phase="done")
        _STATE.update(left=left, done=max(0, _STATE["total"] - left))
