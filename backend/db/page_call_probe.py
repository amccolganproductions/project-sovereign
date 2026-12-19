"""
Headless page-call probe: the lord calls his page and he WALKS to him.

Asserts (2026-11-08, the "leave us" report; no screenshot can):
  1. a live respite reads "away" on page_state_word and /api/page/state
  2. /api/page/call from an adjacent room: coming=at_once, location UNCHANGED
     right after the call (no teleport), in the lord's room once the walk lane
     is pumped
  3. from a far room: coming=sent_for, arrives after pumping, one room a minute
  4. already in the room: coming=here, no walk
  5. a dismissed page: the call clears the leave and he walks in
  6. page_attend no longer teleports
  7. busy page: 409 page_busy; off-duty hour: 409 page_asleep

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe page_call_probe
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

BACKEND = os.path.join(os.path.dirname(__file__), "..")


def _source_db():
    explicit = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if explicit:
        return explicit
    wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    if wd and os.path.exists(os.path.join(wd, "world.kuzu")):
        return os.path.join(wd, "world.kuzu")
    return os.path.join(BACKEND, "worlds", "legacy", "world.kuzu")


SRC_DB = _source_db()
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or os.path.dirname(__file__), "page_call_probe_tmp")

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


def close_world(db, conn):
    for obj in (conn, db):
        try:
            obj.close()
        except Exception:
            pass


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def set_clock(conn, minutes):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minutes)})


def wire(conn):
    import tick_engine
    from db import errand_engine, valet_engine
    locations = {}
    tick_engine.configure(conn, None, lambda: locations)
    errand_engine.configure(conn)
    errand_engine._errands.clear()
    valet_engine.configure(conn)
    valet_engine._save(conn, {})
    valet_engine._PID["cid"] = None
    valet_engine._SERVES_CACHE.update(t=0.0, map={})
    return locations


def world_ids(conn):
    pid = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id")[0][0]
    from db import post_engine as pe
    return pid, pe.place_of_char(conn, pid)


def pump(ie, conn, fort, locations, pid, start, n=12):
    """Run the goto lane one game minute at a time."""
    for i in range(1, n + 1):
        ie._advance_gotos(conn, fort, locations, [], pid, [], start + i)


def main():
    print(f"source world: {SRC_DB}")
    db = kuzu.Database(fresh_world("page_call"))
    conn = kuzu.Connection(db)
    try:
        locations = wire(conn)
        from fastapi import HTTPException
        from db import drama_engine as de
        from db import errand_engine as ee
        from db import idle_engine as ie
        from db import order_engine as oe
        from db import sneak_state
        from db import valet_engine as ve
        from db.household_generator import ensure_page
        from db.schedule_model import build_castle_pools

        pid, fort = world_ids(conn)
        pg = ensure_page(conn, fort, pid)
        ve._SERVES_CACHE.update(t=0.0, map={})
        check("setup: the lord's page stands", bool(pg))
        by_role, _ch = build_castle_pools(conn, fort)
        pool = sorted({r for k, v in by_role.items() if k != "__fort__"
                       for r in v})

        def dists(src):
            d = {src: 0}
            fr = [src]
            while fr:
                nx = []
                for r in fr:
                    for a in sneak_state._adjacent_rooms(conn, r):
                        if a not in d:
                            d[a] = d[r] + 1
                            nx.append(a)
                fr = nx
            return d

        L = N = F = None
        for cand in pool:
            d = dists(cand)
            st = ie._room_struct(conn, cand)
            near = [r for r, k in d.items() if k == 1
                    and ie._room_struct(conn, r) == st and r in pool]
            far = [r for r, k in d.items() if k >= 3
                   and ie._room_struct(conn, r) == st and r in pool]
            if near and far:
                L, N, F = cand, sorted(near)[0], sorted(far)[0]
                break
        check("setup: a lord room with a near and a far room in one building",
              bool(L and N and F))
        if not (L and N and F):
            return

        def reset(page_at, hour=13):
            ie._notes.clear()
            ee._errands.clear()
            ve._save(conn, {})
            set_clock(conn, hour * 60)
            locations.clear()
            locations[pid] = L
            locations[pg] = page_at
            oe.clear(conn, pg)
            oe.clear_self_avoid(conn, pg)
            return de.now_abs(conn)

        def call(fn=None):
            fn = fn or ve.page_call
            try:
                return fn(), None
            except HTTPException as e:
                return None, (e.detail or {}).get("reason")

        # --- 1. away
        now = reset(L)
        check("away: no respite reads attending",
              ve.page_state_word(conn, pg, now) == "attending")
        ve.grant_respite(conn, pg, now)
        check("away: a live respite reads away",
              ve.page_state_word(conn, pg, now) == "away")
        check("away: /api/page/state agrees",
              ve.page_state()["state"] == "away")
        check("away: it runs out",
              ve.page_state_word(conn, pg, now + ve.RESPITE_MIN + 1)
              == "attending")

        # --- 4. already here
        now = reset(L)
        ve.grant_respite(conn, pg, now)
        r, why = call()
        check("here: coming=here, attending",
              bool(r) and r["coming"] == "here" and r["state"] == "attending")
        check("here: the respite is cleared", not ve.in_respite(conn, pg, now))
        check("here: no walk armed", ie.goto_dest_of(pg) is None)
        check("here: state in_room", ve.page_state()["in_room"] is True)

        # --- 2. adjacent
        now = reset(N)
        ve.grant_respite(conn, pg, now)
        r, why = call()
        check("near: coming=at_once", bool(r) and r["coming"] == "at_once")
        check("near: NOT teleported by the call", locations.get(pg) == N)
        check("near: respite cleared", not ve.in_respite(conn, pg, now))
        st = ve.page_state()
        check("near: state walking_to_you, not in_room",
              st["walking_to_you"] is True and st["in_room"] is False)
        pump(ie, conn, fort, locations, pid, now)
        check("near: after the walk lane he is in the lord's room",
              locations.get(pg) == L)
        st = ve.page_state()
        check("near: arrived - in_room, no longer walking",
              st["in_room"] is True and st["walking_to_you"] is False)

        # --- 3. far, and twice in a row
        now = reset(F)
        ve.grant_respite(conn, pg, now)
        r, why = call()
        check("far: coming=sent_for", bool(r) and r["coming"] == "sent_for")
        check("far: NOT teleported by the call", locations.get(pg) == F)
        pump(ie, conn, fort, locations, pid, now, n=1)
        check("far: one minute moves him one room, not the whole way",
              locations.get(pg) not in (F, L))
        r2, _ = call()
        check("far: a second call is harmless (still sent_for)",
              bool(r2) and r2["coming"] == "sent_for")
        pump(ie, conn, fort, locations, pid, now + 1, n=20)
        check("far: he arrives", locations.get(pg) == L)

        # --- 5. dismissed
        now = reset(L)
        ve.page_dismiss()
        check("dismissed: state dismissed",
              ve.page_state()["state"] == "dismissed")
        r, why = call()
        check("dismissed: the call answers and clears the leave",
              bool(r) and r["state"] == "attending"
              and ve.page_state_word(conn, pg, now) != "dismissed")
        was_at = locations.get(pg)
        pump(ie, conn, fort, locations, pid, now, n=30)
        check("dismissed: he is back with the lord",
              locations.get(pg) == L,
              )
        print(f"  (dismissed page stood at {was_at} after the call, "
              f"coming={r and r['coming']})")

        # --- 6. attend does not teleport
        now = reset(F)
        ve.grant_respite(conn, pg, now)
        r = ve.page_attend()
        check("attend: shape kept, state attending",
              r["ok"] and r["state"] == "attending" and "narration" in r)
        check("attend: no teleport", locations.get(pg) == F)
        pump(ie, conn, fort, locations, pid, now, n=20)
        check("attend: he walks to the lord", locations.get(pg) == L)

        # --- 7. busy / asleep
        now = reset(N)
        real = ee.page_engaged
        ee.page_engaged = lambda c, **_kw: True
        try:
            r, why = call()
        finally:
            ee.page_engaged = real
        check("busy: 409 page_busy", why == "page_busy")
        now = reset(N, hour=2)
        r, why = call()
        check("asleep: 409 page_asleep", why == "page_asleep")

        # --- 8. regression: keep-local page errands auto-resolve on Span start / midnight
        from db import span_engine as se
        now = reset(N, hour=13)
        roster = de._load_roster(conn, fort)
        tgt = next((m for m in sorted(roster, key=lambda x: x["cid"])
                    if m["cid"] not in (pid, pg)), None)
        if tgt:
            locations[tgt["cid"]] = F
            rec_f = ee.start_fetch(conn, fort, pg, "Page", pid, "Lord",
                                   tgt["cid"], tgt["name"], locations, roster, pid, [], now)
            check("span-errand: live fetch engages page before span",
                  ee.page_engaged(pg) and rec_f["id"] in ee._errands and ee.errand_live(rec_f["id"]))
            se._resolve_keep_errands_for_span(conn, now, pid=pid, midnight=False)
            r_post, why_post = call()
            check("span-errand: Span start resolves fetch and frees page for call",
                  not ee.page_engaged(pg) and not ee.active_actor_cids()
                  and not ee.fetch_target_cids() and not ee.errand_live(rec_f["id"])
                  and bool(r_post) and why_post is None)
            # Midnight crossing prunes prior-day errands so none dangle across days
            ee.start_word(conn, fort, pg, "Page", pid, "Lord",
                          tgt["cid"], tgt["name"], "Attend at dawn.", locations, roster, pid, [], now)
            se._resolve_keep_errands_for_span(conn, (now // 1440 + 1) * 1440 + 480, pid=pid, midnight=True)
            check("span-errand: midnight crossing clears stale keep errands completely",
                  not ee._errands and not ee.page_engaged(pg) and ee.last_errand_of(pid) is None)
            # End-to-end Span begin() resolves active fetch errand
            now = reset(N, hour=13)
            locations[tgt["cid"]] = F
            rec_b = ee.start_fetch(conn, fort, pg, "Page", pid, "Lord",
                                   tgt["cid"], tgt["name"], locations, roster, pid, [], now)
            b_res = se.begin(conn, pid, 1)
            check("span-errand: span_engine.begin() auto-resolves active fetch errand",
                  bool(b_res.get("ok")) and not ee.page_engaged(pg) and not ee.errand_live(rec_b["id"]))
            if b_res.get("ok"):
                st_sp = se.load(conn)
                st_sp["open_span"] = None
                se.save(conn, st_sp)
    finally:
        close_world(db, conn)
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print("FAILED:", f)
        sys.exit(1)


if __name__ == "__main__":
    main()
