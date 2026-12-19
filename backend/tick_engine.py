"""
The Living World tick engine (M3 v1).

One tick = one player action's worth of world time. Between ticks the world
is frozen; a tick:

  1. advances the game clock,
  2. moves Medium-LOD characters (materialized commoners) around the
     player's CURRENT settlement by their daily rhythm — work, an evening
     cup at the tavern, then their SLEEPS_AT bedroom,
  3. advances road journeys, giving every traveller an EXACT interpolated
     coordinate (the §3 position model, live),
  4. rolls the idle-AI die: one High-LOD notable acts through the local LLM
     (a thought, a scheme…), leaving memories and events behind.

LOD doctrine: only the player's bubble is simulated in detail; the rest of
the world stays still until a journey or the player reaches it.
"""
import json
import random
import sys
import threading

from fastapi import APIRouter
from pydantic import BaseModel

from position_model import road_position, road_point_at
import world_manager


def _main_module():
    """The LIVE main module, however the server was launched — one shared
    implementation (mainref.live_main) since the identity unification."""
    import mainref
    return mainref.live_main()

router = APIRouter()

# Ambient idle-AI: walking advances time, and time occasionally lets a
# notable act — but a walk must never block on an LLM call. Acts run on a
# background thread; their narrations queue here and ride out with the NEXT
# response that drains them (tick or pose).
_ambient_lock = threading.Lock()
_ambient_events = []
_ambient_busy = False
_kuzu_lock = threading.RLock()


class _KuzuGuard:
    def __enter__(self):
        _kuzu_lock.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        _kuzu_lock.release()
        return False

    def __call__(self, fn):
        def _wrapped(*args, **kwargs):
            with _kuzu_lock:
                return fn(*args, **kwargs)
        _wrapped.__name__ = getattr(fn, "__name__", "wrapped")
        return _wrapped


_KUZU_GUARD = _KuzuGuard()


def kuzu_guard():
    """Serialize multi-statement tick/day-pass Kuzu work against background
    enrichment reads/writes on the shared Connection."""
    return _KUZU_GUARD


def queue_idle_act():
    """The old random-noble idle act is retired (P7): the drama engine's
    mechanical layers narrate the world now, and the actor loop (D5) will
    take this background slot to act for prioritized characters. The
    single-flight machinery below stays — it is the slot reservation."""
    return


def _multi_parley_hold():
    """THE MULTI-PERSON PARLEY GATE (user, 2026-10-06; parley_session.multi_live):
    True while the lord's parley holds two or more NPCs. Never raises, and fails
    OPEN - a gate that cannot be read holds nothing back."""
    try:
        import parley_session
        return bool(parley_session.multi_live())
    except Exception:
        return False


# THE SECOND LANE (user, 2026-11-04). While a Span is open the lord's own dialogue
# slot is idle (there is no parley in a span), so background MODEL work may run two
# in flight: the usual ambient lane on the background slot, and a second lane whose
# model calls are routed to the dialogue slot (main._pin_background_slot_by_default
# reads on_second_lane()). Outside a span nothing changes: one lane, and a parley's
# critical path stays protected. SPAN_OPEN mirrors the saved span state (set by
# span_engine.load/save, so a reload mid-span restores it and a closed span clears it).
SPAN_OPEN = False
_ambient2_busy = False
# bf1107 H-UI-3: the lane of NON-MODEL background jobs (the portrait drain). One in flight, and it never
# waits behind - or holds up - a model job on the ambient slots.
_nonllm_busy = False
_lane_local = threading.local()


def set_span_open(flag):
    global SPAN_OPEN
    SPAN_OPEN = bool(flag)


def on_second_lane():
    """True on a thread running a second-lane job (its model calls take the
    dialogue slot instead of the background slot)."""
    return bool(getattr(_lane_local, "second", False))


def queue_background(fn, llm=True, priority=False):
    """Run one background job on the ambient slot (at most one in flight);
    its narration lines ride out with the next drain.

    During an open Span (or for a `priority=True` job such as a live doorway
    talk the player is actively waiting on) a MODEL job may also take a second
    lane when the first is busy: up to two in flight, never more.

    `llm` says the job is a MODEL job (the default: a decision, a scene line, a
    letter's reply or draft, a warm-up). While the lord's parley holds two or more
    NPCs no model job starts - it returns False, exactly as for a busy slot, and
    every caller already offers its work again later: his bid round is on his
    critical path, on this slot, and must not queue behind a background job
    (user, 2026-10-06). The idle pump gates itself first (it never builds a prompt
    it may not send); this is the backstop that leaves no other starter - mail,
    word drafts, a parked warm-up, a pump racing the parley's opening - to slip a
    job in. A job that is not a model's (the portrait drain: a painter, not the
    dialogue model) passes `llm=False` and is not held.

    bf1107 H-UI-3 (user 11-07: 'Paint their likeness now' did nothing): a non-model job rides its OWN
    lane (_nonllm_busy), one in flight. It used to need the ambient slot and was REFUSED whenever a
    model job held it (a 16 s ambient dialogue), so the painter never started and the client, polling
    for 'painting', gave up. The painter does not use the dialogue model; portrait_engine.drain
    waits out in-flight jobs itself (world_manager.wait_for_drain) before it swaps models. The
    return value is honest: True = the job's thread was started."""
    global _ambient_busy, _ambient2_busy, _nonllm_busy
    if llm and _multi_parley_hold():
        return False
    if llm and not priority:
        try:
            _de_qb = sys.modules.get("db.door_engine")
            if _de_qb is not None and _de_qb.door_talk_waiting():
                return False
        except Exception:
            pass
        try:
            _ps_qb = sys.modules.get("parley_session")
            if _ps_qb is not None and _ps_qb.player_turn_inflight():
                return False
        except Exception:
            pass
    second = False
    own_lane = not llm
    with _ambient_lock:
        if own_lane:
            if _nonllm_busy:
                return False
            _nonllm_busy = True
        elif _ambient_busy:
            if (SPAN_OPEN or priority) and not _ambient2_busy:
                _ambient2_busy = True
                second = True
            else:
                return False
        else:
            _ambient_busy = True

    def run():
        global _ambient_busy, _ambient2_busy, _nonllm_busy
        _lane_local.second = second
        try:
            # A background JOB marker (LLM-bound, writes when its model answers):
            # a quit or save sees it, gives it a bounded grace and logs it; a
            # job that has not started when the realm is closing is skipped.
            with world_manager.background_job(
                    f"ambient:{getattr(fn, '__name__', 'job')}") as _job_ok:
                if not _job_ok:
                    return
                evs = []
                fn(evs)
                with _ambient_lock:
                    _ambient_events.extend(evs)
        except Exception as e:
            print(f"[ambient] background job failed: {e}")
        finally:
            _lane_local.second = False
            if own_lane:
                _nonllm_busy = False
                return
            if second:
                _ambient2_busy = False
            else:
                _ambient_busy = False
            try:
                _ap = sys.modules.get("db.arrival_prep")
                if _ap is not None:
                    _ap.on_slot_free()
            except Exception:
                pass

    threading.Thread(target=run, daemon=True).start()
    return True


def queue_ambient(lines):
    """Hand narration lines to the ambient queue directly.

    For news made where nothing is returning it to the player yet — the
    daily engines that fire on a sleep's day-crossing, say. It rides out on
    the next drain like any background act's line.
    """
    lines = [ln for ln in (lines or []) if ln]
    if not lines:
        return
    with _ambient_lock:
        _ambient_events.extend(lines)


def drain_ambient():
    """Collect narrations from background acts (empties the queue)."""
    with _ambient_lock:
        out = list(_ambient_events)
        _ambient_events.clear()
    return out

_conn = None
_ai_client = None
_get_locations = None  # () -> the live character_locations dict from main


def configure(conn, ai_client, get_locations):
    global _conn, _ai_client, _get_locations
    if conn is not _conn:
        # A NEW WORLD (or the first one): the per-process memos of the town side are caches of
        # ONE world's saved state and must not outlive it (review 2026-11-09: _STREET_SWEPT held
        # the last world's sweep minutes, so a town of the same id in the next world was not
        # swept until its clock passed the old one's).
        try:
            _STREET_SWEPT.clear()
        except NameError:
            pass
        try:
            _OVERFLOW_CD.clear()
        except NameError:
            pass
        try:
            from db import render_day as _rd_cfg
            _rd_cfg.reset_memo()
        except Exception:
            pass
        try:
            from db import holy_day as _hd_cfg
            _hd_cfg.reset_memo()           # a town's house of worship is one world's too
        except Exception:
            pass
        try:
            from db import outings as _out_cfg
            _out_cfg.reset_memo()          # the half-day's tables are one world's too
        except Exception:
            pass
        try:
            from db import keep_errands as _ke_cfg
            _ke_cfg.reset_memo()           # local keep errands are one world's too
        except Exception:
            pass
        try:
            from db import affect as _aff_cfg
            _aff_cfg.reset_memo()
        except Exception:
            pass
        try:
            from db import needs as _needs_cfg
            _needs_cfg.reset_memo()        # ...and the town passes' nights, refusals and house misses
        except Exception:
            pass
        try:
            from db import town_rites as _tr_cfg
            _tr_cfg.reset_memo()           # ...and the town's rites (the store, the cast in a church)
        except Exception:
            pass
        try:
            from db import schedule_model as _sm_cfg
            _sm_cfg._WET_MEMO.clear()      # the weather memo is one world's too
            from db import idle_engine as _ie_cfg; _ie_cfg.reset_town_memos()   # town eyes, taverns, loans
        except Exception:
            pass
        try:
            from db import town_fair as _tf_cfg
            _tf_cfg.reset_memo()           # the fair's cast, visitors and who stands visiting
        except Exception:
            pass
        try:
            from db import town_court as _tc_cfg
            _tc_cfg.reset_memo()           # the Halls, rolled windows, offers and sweep minute
        except Exception:
            pass
        try:
            from db import drama_engine as _de_cfg
            _de_cfg._GAOL_PICKS.clear()    # cells picked for gaolings not yet placed: one world's
        except Exception:
            pass
        try:
            from db import public_justice as _pj_cfg
            _pj_cfg.bump()                 # the staged spectacle's memo
        except Exception:
            pass
        try:
            from db import punishments as _pun_cfg
            _pun_cfg._last_tick["min"] = -10 ** 9   # the per-tick look is one world's clock
        except Exception:
            pass
    try:
        from db import errand_journey as _ej_cfg
        _ej_cfg.reset_memo()                        # held-errand memo resets on world switch & reload
    except Exception:
        pass
    _conn = conn
    _ai_client = ai_client
    _get_locations = get_locations
    if _conn is not None and _conn.__dict__.get("_sov_ddl_tick_engine"):
        return
    try:
        _conn.execute("ALTER TABLE GameState ADD journeys STRING DEFAULT ''")
        print("Added GameState.journeys column.")
    except Exception:
        pass
    try:
        _conn.execute("ALTER TABLE GameState ADD last_trip STRING DEFAULT ''")
        print("Added GameState.last_trip column.")
    except Exception:
        pass
    try:
        from db import sneak_state
        sneak_state.ensure_column(_conn)
    except Exception as exc:
        print(f"[tick] sneak column skipped: {exc}")
    try:
        from db import monastery_life as _ml_cfg, station_jobs
        station_jobs.configure(_conn)
        _ml_cfg.configure(_conn)
        _ml_cfg.register_hooks()
    except Exception as exc:
        print(f"[tick] station_jobs configure skipped: {exc}")
    if _conn is not None:
        _conn.__dict__["_sov_ddl_tick_engine"] = True


def _rows(query, params=None):
    res = _conn.execute(query, params or {})
    while res.has_next():
        yield res.get_next()


def _game_clock():
    for r in _rows("MATCH (g:GameState) RETURN g.current_date, g.current_time"):
        return r[0], (r[1] if r[1] is not None else 480)
    return None, 480


def _load_journeys(hydrate=True):
    for r in _rows("MATCH (g:GameState) RETURN g.journeys"):
        try:
            rows = json.loads(r[0]) if r[0] else []
        except (TypeError, ValueError):
            return []
        if not hydrate:
            return rows
        # scarcity P0: a merchant train is WRITTEN without its road (merchant_travel.lean_rows)
        # and gets it back here, from the route cache - one store, one column, a light blob.
        try:
            from db import merchant_travel
            return merchant_travel.hydrate_rows(_conn, rows)
        except Exception as e:
            print(f"[tick] train roads not restored: {e}")
            return rows
    return []


def _save_journeys(journeys):
    try:
        from db import merchant_travel
        journeys = merchant_travel.lean_rows(journeys)
    except Exception as e:
        print(f"[tick] train rows written whole: {e}")
    _conn.execute(
        "MATCH (g:GameState) SET g.journeys = $j", {"j": json.dumps(journeys)}
    )


# ---------------------------------------------------------------------------
# Journeys — every traveller has a precise position at every tick.
# ---------------------------------------------------------------------------

def start_journey(char_id, char_name, from_id, to_id, minutes_total, path, is_player=False):
    """Register a road journey; the character walks `path` over the duration."""
    journeys = _load_journeys()
    journeys = [j for j in journeys if j["char_id"] != char_id]
    journeys.append(
        {
            "char_id": char_id,
            "char_name": char_name,
            "from": from_id,
            "to": to_id,
            "path": [[float(x), float(y)] for x, y in path],
            "minutes_total": max(1, int(minutes_total)),
            "minutes_done": 0,
            "is_player": bool(is_player),
        }
    )
    _save_journeys(journeys)


def _arrival_company(j, pid, final):
    """The retinue steps down where the LORD does, and his companions fall in
    behind him (playtest 2026-09-17).

    journey_runtime.arrive_party has just put every rider on j["to"]; the
    arrival law may then have taken the lord somewhere else entirely — his own
    keep's entrance hall when he is coming home — and the walk in from a
    stranger's gate is his alone. Either way the company was left standing on
    the fort node for good: three days on the road together and they vanished
    at the last yard. Guards are placeholders by design and get FEET only; the
    companions, who have sheets and voices, get a tail as well, so they come
    through the door with him.
    """
    try:
        from db.journey_runtime import party_cids
        riders = [c for c in party_cids(j) if c and c != pid]
    except Exception as e:
        print(f"[tick] arrival company skipped: {e}")
        return
    if not riders:
        return
    import move_engine
    # place_npc's own law: anchor at the parent Structure "so fort rosters
    # enroll the soul". Outside a gate there is no parent Structure and the
    # anchor falls back to the fort node — which is what arrive_party wrote
    # anyway, so nothing is lost there and the homecoming case is mended.
    try:
        anchor = move_engine.structure_of(final)
    except Exception:
        anchor = None
    locations = _get_locations()
    _date, _mins = _game_clock()
    now_min = (_date.toordinal() * 1440 + _mins) if _date else 0
    from db import door_locks
    from db.journey_runtime import company_keeps_home
    for c in riders:
        try:
            # Settle: sealed check (walk-only epic Part A)
            if door_locks.sealed_against(_conn, c, final, now_min, locations):
                r = _conn.execute("MATCH (ch:Character {id: $id}) RETURN ch.name", {"id": c})
                cname = (r.get_next()[0] if r.has_next() else None) or c
                print(f"[tick] {cname} kept out of {final}: sealed")
                continue
            # ARRIVING NEVER CHANGES WHERE SHE LIVES (bug inbox 2026-11-09:
            # the lord's sister rode into Deepford Town and her LOCATED_IN
            # anchor — her home for the schedule and the fort roster — was
            # re-pointed at the Settlement). In a town, or coming home, she
            # moves in the live map only; at another lord's castle she is
            # anchored there as before (company_keeps_home).
            # (2026-11-10) Only a HOMECOMING keeps the anchor now; in a town
            # the anchor travels with her (see company_keeps_home). Coming
            # home from a town her anchor is the town: put it back on the
            # building that holds her bed, not on the bare fort node.
            if company_keeps_home(_conn, c, final):
                move_engine.set_npc_live(c, final)
            else:
                _home_b = None
                try:
                    from db.journey_runtime import home_anchor_at
                    _home_b = home_anchor_at(_conn, c, final)
                except Exception as _he:
                    print(f"[tick] home anchor unread for {c}: {_he}")
                move_engine.place_npc(c, final,
                                      anchor_id=_home_b or anchor or final)
        except Exception as e:
            print(f"[tick] arrival placement skipped for {c}: {e}")

    _party = j.get("party") or {}
    companions = list(dict.fromkeys(
        c for c in (list(_party.get("companions") or [])
                    + list(_party.get("knights") or []))
        if c and c != pid))
    if not companions:
        return
    try:
        from db import idle_engine as ie
        fort = move_engine._first_of_types(final, ("Fortification",), 4)
        _date, _mins = _game_clock()
        if not _date:
            return
        now_min = _date.toordinal() * 1440 + _mins
        locations = _get_locations()
        row = _conn.execute("MATCH (c:Character {id: $id}) RETURN c.name",
                            {"id": pid})
        lord_name = (row.get_next()[0] if row.has_next() else None) or "the lord"
        # BOUNDED, exactly like the accost's own walk-up: the pump can hold
        # its lock for a scene's whole LLM turn, and a tick that blocks on it
        # is the frozen screen pump_gate exists to prevent. A tail that
        # cannot be armed this instant costs one step, nothing more.
        with ie.pump_gate(0.25) as got:
            if not got:
                print("[travel] the pump was busy — the company keeps "
                      "its feet but no tail")
                return
            # Away from any castle (a town, a village, an inn) his company
            # keeps to him for days, not an ordinary tail's two hours: after
            # that she stood beside him in the street but stayed outside every
            # door he went through. It still ends when he bids her stay, when
            # they take the road, or at home.
            _tail_kw = {}
            if fort is None:
                from db.journey_runtime import COMPANY_AWAY_FOLLOW_MIN
                _tail_kw["max_min"] = COMPANY_AWAY_FOLLOW_MIN
            for c in companions:
                r = _conn.execute("MATCH (ch:Character {id: $id}) RETURN ch.name",
                                  {"id": c})
                nm = (r.get_next()[0] if r.has_next() else None) or c
                ie._begin_follow(_conn, fort, c, nm,
                                 {"cid": pid, "name": lord_name,
                                  "is_player": True},
                                 locations, None, pid, None, now_min,
                                 reason="rode in with you", **_tail_kw)
    except Exception as e:
        print(f"[tick] arrival tail skipped: {e}")


def _gate_welcome(j, pid, final, events=None):
    """A strange house sends someone down to the gate (playtest 2026-09-17).

    Riding up to another lord's fort was silence. The arrival law stands a
    visitor OUTSIDE the walls, so nobody indoors ever learned he was there,
    and the party sat in the dark until the player walked himself in. One of
    the house comes down to receive him: its steward by preference, else a
    man off the wall, else any grown resident who is awake. NEVER a
    placeholder — "A THIN SOUL DOES NOT GREET YOU AT THE DOOR", the accost's
    own law, and for the same reason: minting a sheet here would block the
    tick on a model.

    A HOMECOMING gets none of this — travel_api.homecoming_briefing already
    meets the lord at his own door.
    """
    try:
        import move_engine
        fort = move_engine._first_of_types(final, ("Fortification",), 4)
        if not fort or fort == move_engine._home_fort(pid):
            return
        from db import drama_engine as de
        from db import idle_engine as ie
        _date, _mins = _game_clock()
        if not _date:
            return
        now_min = _date.toordinal() * 1440 + _mins
        hour, day_key = _mins // 60, _date.isoformat()
        # _load_roster sorts by cid, so the same world sends the same soul.
        pool = [m for m in de._load_roster(_conn, fort)
                if m.get("cid") and not m.get("is_placeholder")
                and int(m.get("age") or 0) >= 16
                and not ie._is_asleep(m, hour, day_key)]
        if not pool:
            print("[travel] nobody of the house was up to answer the gate")
            return
        chosen = (next((m for m in pool
                        if "Steward" in (m.get("roles") or [])), None)
                  or next((m for m in pool if m.get("rank") == "garrison"), None)
                  or next((m for m in pool if m.get("rank") != "family"), None)
                  or pool[0])
        locations = _get_locations()
        # Settle: sealed check (walk-only epic Part A)
        from db import door_locks
        try:
            if door_locks.sealed_against(_conn, chosen["cid"], final, now_min, locations):
                print(f"[tick] {chosen['name']} kept out of {final}: sealed")
                return
        except Exception as exc:
            print(f"[tick] sealed check skipped for {chosen['cid']}: {exc}")
        with ie.pump_gate(0.25) as got:
            if not got:
                print("[travel] the pump was busy — no one came down to the gate")
                return
            # LIVE position only. place_npc would re-anchor him on the fort
            # node, which is not a Structure, and roster.fort_roster would
            # lose him — he would walk down to the gate and fall out of his
            # own household. The rota walks him back indoors by itself.
            move_engine.set_npc_live(chosen["cid"], final)
            res = ie._stage_arrival(
                _conn,
                {"cid": chosen["cid"], "name": chosen["name"], "fort_id": fort},
                # NO LINE. The beat stages mute and the opener writer gives
                # him his words late, off WELCOME_WHY — the same contract the
                # accost keeps, and the reason this stays LLM-free inside a
                # tick. Urgent: a party at the gate does not queue behind the
                # cordial-arrival budget.
                {"opening": None, "why": ie.WELCOME_WHY,
                 "flags": {"welcome": True}, "urgent": True},
                locations, pid, events, final, cordial=True, now_min=now_min)
        print(f"[travel] {chosen['name']} comes down to the gate ({res})")
    except Exception as e:
        print(f"[tick] gate welcome skipped: {e}")


def _town_gate_pose(j, cid, final):
    """Write the lord's pose at the gate of the Settlement/Village he has just
    ridden into (db/town_arrival: the road he came by). True when written;
    False for every other arrival kind, or when the town's layout is not drawn
    yet (the settlement payload then ships the same point as `arrival`, and
    world_api._lord_spot falls back to it). Best-effort, never raises."""
    try:
        from db import town_arrival as _ta
        from db.generate_on_demand import load_cached_layout
        from db.pose_store import set_pose

        res = _conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": final})
        if not res.has_next() or res.get_next()[0] not in ("Settlement", "Village"):
            return False
        # CACHED ONLY, for every layout version (town-layout fix round L1): nothing is drawn on
        # the tick or arrival path. Drawing here took world_api._generation_lock, which
        # travel_api.ride_talk_advance already holds (not reentrant: a 5 s self-stall) and which
        # finish_journey / _advance_journeys would wait on while holding kuzu_guard (a lock-order
        # inversion against generation holders that take kuzu_guard); and a v1 town's generator
        # draws from the process-global `random`. A town never opened has no pose written here;
        # the settlement payload's `arrival` (world_api.world_settlement -> town_arrival.arrival_for)
        # and world_api._lord_spot catch it up when the town is opened.
        layout = load_cached_layout(final)
        if not layout or layout.get("kind") == "castle_grounds":
            return False
        by_sea = bool(j.get("by_sea")) and j.get("mode") == "ship"
        if by_sea:
            # BY SEA (take-ship): he steps off at the town's Docks, else at the road mouth
            # nearest the water - never at the landward gate, never in a stables yard.
            spot = _ta.arrival_point(layout, _ta.approach_by_sea(_conn, final), by_sea=True)
        else:
            _from = j.get("from")
            # the road he came IN by: the last place on the journey's path before this town
            # (fix round L7; a v2 layout's entries name only a road's direct neighbour), else
            # the trip's origin
            _hop = _ta.journey_last_hop(j, (final,)) or _from
            try:
                import move_engine as _me_gp
                _from_out = _me_gp.outdoor_of(_hop) or _hop
            except Exception:
                _from_out = _hop
            if layout.get("version") == 2:
                spot = _ta.arrival_point(layout, _ta.approach_from_nodes(_conn, _hop, final),
                                         from_id=_from_out)
            else:
                # a v1 layout is answered exactly as before (the origin's bearing; no from_id)
                spot = _ta.arrival_point(layout, _ta.approach_from_nodes(_conn, _from, final),
                                         from_id=_from_out)
        if not spot:
            return False
        set_pose(_conn, cid, {"kind": "settlement", "ref": final, "x": spot["x"],
                              "z": spot["z"], "station": None, "walk_carry_m": 0.0})
        return True
    except Exception as e:
        print(f"[tick] town gate pose skipped: {e}")
        return False


def _town_welcome(j, cid, final, events=None):
    """The head of the lord's own town comes out to meet him (db/town_welcome: every gate -
    his county, written, in town, awake, garments or a train - is there). Settlement/Village
    arrivals only; best-effort, never raises: an arrival must land whatever else fails."""
    try:
        res = _conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": final})
        if not res.has_next() or res.get_next()[0] not in ("Settlement", "Village"):
            return None
        from db import town_welcome as _tw
        from db.journey_runtime import party_cids
        from db.pose_store import get_pose
        _date, _mins = _game_clock()
        if not _date:
            return None
        now_min = _date.toordinal() * 1440 + _mins
        pose = get_pose(_conn, cid) or {}
        spot = ({"x": pose.get("x"), "z": pose.get("z")}
                if pose.get("kind") == "settlement" and pose.get("ref") == final else None)
        return _tw.on_player_arrival(_conn, cid, final, now_min, party=party_cids(j),
                                     locations=_get_locations(), events=events, spot=spot)
    except Exception as e:
        print(f"[tick] town welcome skipped: {e}")
        return None


def _notice_signs(cid, final, events):
    """U5: arriving on a wild point, the lord may notice the signs of a hidden site (sites.notice_on_walk):
    his own eyes, a plain line in the arrival's events. Best-effort: an arrival lands whatever else fails."""
    if events is None:
        return
    try:
        from db import sites as _sites
        _d, _m = _game_clock()
        if _d:
            line = _sites.notice_on_walk(_conn, cid, final, _d.toordinal())
            if line:
                events.append(line)
    except Exception as e:
        print(f"[tick] notice skipped: {e}")


def _player_arrival(j, events=None):
    """The player steps off the road: persist location, remember the trip.

    Placement goes through the move engine's arrival law: HOME structure ->
    its entrance hall; another lord's castle -> outside the gate (the fort
    node); an ordinary town building -> its settlement. Both stores, always.

    `events` is the tick's narration list where one is going (the welcome at
    the gate speaks into it); finish_journey has none and passes nothing."""
    cid, to = j["char_id"], j["to"]
    final = to
    try:
        import move_engine
        final = move_engine.place_player(
            to, clear_pose=False, reason="arrival") or to
    except Exception as e:
        print(f"[tick] arrival placement fallback: {e}")
        final = to
        _conn.execute(
            "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": cid})
        _conn.execute(
            "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) CREATE (c)-[:LOCATED_IN]->(l)",
            {"id": cid, "lid": to})
        _get_locations()[cid] = to
    # The company does not dissolve at the gate, and a strange house sends
    # someone down to it (playtest 2026-09-17). Both read `final` — where the
    # arrival law actually left the lord — and both are best-effort: an
    # arrival must land whatever else fails.
    _arrival_company(j, cid, final)
    _gate_welcome(j, cid, final, events)
    _notice_signs(cid, final, events)
    try:
        from db import arrivals as _arrivals_mod
        from db import knights as _kn_arr
        _arr_fort = None
        try:
            import move_engine as _me_arr
            if getattr(_me_arr, "_conn", None) is not None:
                _arr_fort = _me_arr._first_of_types(final, ("Fortification",), 4)
        except Exception:
            _arr_fort = None
        if not _arr_fort:
            _arr_fort = _kn_arr.fort_of_node(_conn, final)
        if _arr_fort:
            _arr_d, _arr_m = _game_clock()
            _arr_now = (_arr_d.toordinal() * 1440 + _arr_m) if _arr_d else 0
            _arrivals_mod.on_player_arrival(_conn, cid, _arr_fort, _arr_now)
    except Exception as e:
        print(f"[tick] arrivals.on_player_arrival skipped: {e}")
    # RIDE HARD to the gate (2026-09-22): a last day pushed past its usual
    # halt is paid here — the one door both the tick's arrival and the
    # ride-talk arrival pass. No night follows it, so the lord's energy toll
    # is charged at once (road_hard_day energy_now). Guarded once per leg.
    if j.get("v") == 2:
        try:
            _legs = j.get("itinerary") or []
            if _legs and _legs[-1].get("hard"):
                import player_needs
                player_needs.road_hard_day(_conn, j, len(_legs) - 1,
                                           energy_now=True)
        except Exception as e:
            print(f"[needs] hard arrival skipped: {e}")
    try:
        name_row = _conn.execute(
            "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": to})
        to_name = name_row.get_next()[0] if name_row.has_next() else "their destination"
        minutes = j.get("minutes_total", 0)
        dur = (f"{round(minutes / 1440.0, 1)} days" if minutes >= 1440
               else f"{round(minutes / 60.0, 1)} hours" if minutes >= 60
               else f"{minutes} minutes")
        import player_api  # late import; main wires both modules

        if j.get("mode") == "ship" and j.get("cast_ashore"):
            # A WRECK (F13): the time he was actually at sea, from the wall clock (the planned
            # total is the voyage he never finished), and he says he was wrecked.
            _d_w, _m_w = _game_clock()
            _spent = minutes
            if _d_w and j.get("sails_abs") is not None:
                _spent = max(0, _d_w.toordinal() * 1440 + _m_w - int(j["sails_abs"]))
            elif j.get("minutes_done"):
                _spent = j.get("minutes_done")
            dur = (f"{round(_spent / 1440.0, 1)} days" if _spent >= 1440
                   else f"{round(_spent / 60.0, 1)} hours" if _spent >= 60
                   else f"{int(_spent)} minutes")
            _memory = (f"Wrecked in a storm after {dur} at sea, and cast ashore near "
                       f"{to_name}, hurt but alive.")
        elif j.get("mode") == "ship":
            _memory = f"Came ashore at {to_name} after {dur} at sea."
        else:
            _memory = f"Arrived at {to_name} after {dur} on the road."
        player_api._write_player_memory(cid, _memory, loc_id=to)
    except Exception as e:
        print(f"[tick] arrival journal skipped: {e}")
    try:
        from db.pose_store import clear_pose

        # A TOWN OR VILLAGE: the party stands at the gate (W5, bug inbox
        # 2026-11-12 "stood in the middle of nowhere"): the pose is written, so
        # the settlement tier and world_api._lord_spot agree on one place and
        # his company rings beside it. Every other arrival keeps the old law:
        # clear the pose, the client places the wisp (a castle's moat landing).
        if not _town_gate_pose(j, cid, final):
            clear_pose(_conn, cid)  # client places the wisp at the gate
    except Exception:
        pass
    # THE ARRIVAL WELCOME (inn-arrival W7): in a town of his own, by day, riding in as a lord, the
    # reeve (a city's mayor) comes out to the gate to meet him - after the pose, so the spot he
    # walks to is the one the lord stands on. Plain clothes and alone, or at night: nobody comes.
    _town_welcome(j, cid, final, events)
    # Remember who rode out with you: the road home re-musters the same
    # party without a fort's garrison (the return trip). Road deaths are
    # already pruned from the journey's party, so these are the survivors.
    if j.get("v") == 2:
        try:
            party = j.get("party") or {}
            try:
                from db import town_arrival as _ta_lt
                _last_hop = _ta_lt.journey_last_hop(j, (final,)) or ""
            except Exception:
                _last_hop = ""
            _conn.execute(
                "MATCH (g:GameState) SET g.last_trip = $t",
                {"t": json.dumps({
                    "trip_id": j.get("trip_id"),
                    "from": j.get("from"),
                    # the last place on the road before `to` (town_arrival.last_trip_from: the
                    # road a v2 town's arrival comes in by)
                    "last_hop": _last_hop,
                    "to": to,
                    "mode": j.get("mode", "horse"),
                    # a ship brings him in by the water side (town_arrival.last_trip_approach)
                    "by_sea": bool(j.get("by_sea")) and j.get("mode") == "ship",
                    # the journey row is gone the same tick: a wreck is told from here (F13)
                    "cast_ashore": bool(j.get("cast_ashore")),
                    "wrecked_bound_for": j.get("wrecked_bound_for") or "",
                    "companions": list(party.get("companions") or []),
                    "knights": list(party.get("knights") or []),
                    "guards": list(party.get("guards") or []),
                    "horse": j.get("horse"),
                    "companion_mounts": j.get("companion_mounts") or {},
                })})
        except Exception as e:
            print(f"[tick] last-trip record skipped: {e}")
    try:
        from db import render_ride as _rr_seen
        _rr_seen.record_town_seen(_conn, cid, final)
    except Exception as e:
        print(f"[tick] town-seen record skipped: {e}")


@kuzu_guard()
def finish_journey(char_id, advance_clock_minutes=0):
    """Complete a journey immediately (used for near-done or trivial trips)."""
    journeys = _load_journeys()
    done = None
    keep = []
    for j in journeys:
        if j["char_id"] == char_id:
            done = j
        else:
            keep.append(j)
    if done is None:
        return False
    _save_journeys(keep)
    locations = _get_locations()
    locations[char_id] = done["to"]
    if done.get("is_player"):
        _player_arrival(done)
        try:
            from db import arrival_prep
            _done_prep = dict(done)
            _done_legs = _done_prep.get("itinerary") or []
            if _done_legs:
                _done_prep["leg_index"] = len(_done_legs) - 1
            _done_prep["minutes_done"] = _done_prep.get("minutes_total", 0)
            arrival_prep.enrich_ahead(_conn, _done_prep)
        except Exception as e:
            print(f"[tick] arrival_prep on finish skipped: {e}")
    if advance_clock_minutes > 0:
        _main_module().advance_time(_conn, advance_clock_minutes)
    return True


def register_journey(row):
    """Insert or replace a journey row (party journeys are built elsewhere)."""
    journeys = _load_journeys()
    journeys = [j for j in journeys if j["char_id"] != row["char_id"]]
    journeys.append(row)
    _save_journeys(journeys)
    if isinstance(row, dict) and row.get("is_player"):
        try:
            from db import arrival_prep
            arrival_prep.enrich_ahead(_conn, row)
        except Exception as e:
            print(f"[tick] arrival_prep on register skipped: {e}")


# Scratch carried from the journey pass to the interrupt builder within one
# tick (the steward's homecoming briefing rides the arrival payload).
_arrival_scratch = {"briefing": []}


def _current_player_id():
    # A LIVING player: at game over the dead man keeps the role, and must not
    # read as "the player has not changed" - his journey would be written
    # back and an interrupt raised for a corpse (Argon R1).
    for r in _rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                   "AND coalesce(c.is_dead, false) = false "
                   "RETURN c.id ORDER BY c.id LIMIT 1"):
        return r[0]
    return None


def _cancel_arrival_prep(reason):
    try:
        from db import arrival_prep
        arrival_prep.cancel_ahead(reason)
    except Exception as e:
        print(f"[tick] arrival_prep cancel skipped: {e}")


@kuzu_guard()
def _advance_journeys(minutes, events):
    from db import journey_runtime

    _pid_before = _current_player_id()
    journeys = _load_journeys()
    _clock_date, clock_end = _game_clock()
    # The clock has ALREADY been advanced for this stride by the time journeys
    # are advanced (see /api/tick), so this is the absolute minute the stride
    # ENDS at and the window it covered is (now_abs - minutes, now_abs].
    now_abs = (_clock_date.toordinal() * 1440 + clock_end) if _clock_date else 0
    keep = []
    _prep_player_j = None
    _prep_player_dissolved = False
    for j in journeys:
        if j.get("v") == 2:
            # The lord's body on the road: the state of the journey as this
            # stride OPENS, because the pass below has to tell a day in the
            # saddle from a night paused at a halt, and advance_party will
            # have overwritten both by the time it returns.
            road_before = None
            if j.get("is_player"):
                road_before = {"state": j.get("state"),
                               "pending": bool(j.get("pending_event")),
                               "leg_index": int(j.get("leg_index", 0) or 0)}
            step_minutes = minutes
            if _clock_date and j.get("kind") in (
                    "merchant_run", "merchant_return", "cog_run", "cog_return",
                    "pilgrimage_run", "pilgrimage_return", "kin_visit_run", "kin_visit_return"):
                today_ord = _clock_date.toordinal()
                if j.get("clock_day") == today_ord:
                    cur_min = int(j.get("clock_min", 0) or 0)
                    if cur_min >= 1440:
                        keep.append(j)
                        continue
                    step_minutes = min(int(minutes), 1440 - cur_min)
                    j["clock_min"] = min(1440, cur_min + int(minutes))
                else:
                    step_minutes = min(int(minutes), 1440)
                    j["clock_day"] = today_ord
                    j["clock_min"] = min(1440, int(minutes))
            if j.get("kind") in ("cog_run", "cog_return"):
                try:
                    from db import cogs
                    risk_day = _clock_date.toordinal() if _clock_date else cogs._clock(_conn)[0]
                    if j.get("sea_risk_day") != risk_day or j.get("force_storm") or j.get("force_pirates"):
                        j["sea_risk_day"] = risk_day
                        risk = cogs._roll_sea_risk(_conn, j, risk_day)
                        if risk == "wrecked" or j.get("dissolved"):
                            continue
                except Exception as e:
                    print(f"[tick] cog sea risk skipped: {e}")
            # THE LORD'S OWN VOYAGE (take-ship): a passenger ship rolls its storm and pirates once
            # per sailing day (db/passage.roll_sea_risk - NOT cogs._roll_sea_risk, which drowns
            # the master and robs a cargo). A wreck casts the party ashore and ends the voyage
            # there: the journey is then simply ARRIVED at the shore it was cast on.
            # (F7: the roll lives where the ship consumes sailing minutes -
            # journey_runtime.advance_party -> passage.roll_on_sailing - so the tick, skip,
            # autopilot and the talk on deck all pass it, and never at the quay or a night halt.)
            # THE WORD W8c: another party's road is not the lord's news - its
            # noon rests, dusk halts and camps go to a scratch list; only its
            # ARRIVAL where he stands reaches him (below). His own road, and
            # every hook that writes `events` itself (a noble at his gate),
            # are unchanged.
            road_ev = events if j.get("is_player") else []
            # Party journeys: day legs, overnight pauses, road events, provisions.
            if j.get("kind") == "servant_errand":
                try:
                    from db import errand_journey
                    ret_row = errand_journey.step_errand_row(
                        _conn, j, step_minutes, now_abs, events=events)
                    if ret_row is not None:
                        keep.append(ret_row)
                except Exception as e:
                    print(f"[tick] errand step skipped: {e}")
                continue
            status = journey_runtime.advance_party(j, step_minutes, road_ev, clock_end,
                                                   conn=_conn)
            if j.get("is_player") and _current_player_id() != _pid_before:
                _cancel_arrival_prep("player_changed_or_dead")
                return _load_journeys()
            if road_before is not None and now_abs:
                # Nothing out here fed the lord or paid him for a night:
                # needs.schedule_pass only ever runs a FORT'S roster, and that
                # roster is built exclude_player=True. player_needs.road_pass
                # is the road's own pass. It MUTATES j (it clears the night
                # marker it has just paid), so it must run before the save at
                # the foot of this loop.
                try:
                    import player_needs
                    player_needs.road_pass(_conn, j, now_abs - int(minutes),
                                           now_abs, road_before)
                except Exception as e:
                    print(f"[needs] road pass skipped: {e}")
                if _current_player_id() != _pid_before:
                    _cancel_arrival_prep("player_changed_or_dead")
                    return _load_journeys()
            if status == "dissolved" or j.get("dissolved"):
                if j.get("is_player"):
                    _prep_player_dissolved = True
                continue
            if status == "arrived":
                locations = _get_locations()
                if not (
                    j.get("kind") == "cog_return"
                    and (j.get("outland") or (j.get("cargo") or {}).get("outland"))
                ) and j.get("kind") != "servant_errand":
                    # (a servant_errand never steps into the town's live scene: db/errand_journey
                    # places him at the castle on his way home and nowhere else)
                    arr_ev = events if j.get("is_player") else []
                    journey_runtime.arrive_party(
                        _conn, j, locations.__setitem__, arr_ev)
                    # (no forwarding of a stranger's arrival as a toast:
                    # the herald / his own eyes tell the lord - 2026-10-27)
                if j.get("is_player"):
                    _prep_player_j = j
                    _player_arrival(j, events)
                    # "While you were away" (M6): a homecoming catches the
                    # fort's drama up and the steward briefs the best of it.
                    try:
                        import travel_api
                        _arrival_scratch["briefing"] = travel_api.homecoming_briefing(
                            j, events)
                    except Exception as e:
                        print(f"[tick] homecoming briefing skipped: {e}")
                kind = str(j.get("kind", ""))
                if kind in ("npc_visit", "npc_return"):
                    # Guest residency opens / dissolves (travel epic M4).
                    try:
                        from db import noble_travel
                        if kind == "npc_visit":
                            noble_travel.on_arrival(
                                _conn, j, events, _clock_date.toordinal())
                        else:
                            noble_travel.on_return_arrival(_conn, j, events)
                    except Exception as e:
                        print(f"[tick] noble arrival hook skipped: {e}")
                elif kind == "home_ride":
                    # A soul of the lord's company he left in a town is home
                    # (Living Towns, db/ride_home.py): arrive_party put her on
                    # the bare castle node; she goes to her own house and bed.
                    try:
                        from db import ride_home
                        ride_home.on_arrival(_conn, j)
                    except Exception as e:
                        print(f"[tick] ride-home arrival hook skipped: {e}")
                elif kind == "npc_escape":
                    # An escaped prisoner is home (Realm Statecraft 2.4, D7):
                    # the return-arrival re-home, and the escape closes.
                    try:
                        from db import dungeon
                        dungeon.on_escape_home(_conn, j)
                    except Exception as e:
                        print(f"[tick] escape arrival hook skipped: {e}")
                elif kind == "servant_errand":
                    # A servant sent to collect the lord's order has reached the town (collects
                    # or waits, then turns home) or the castle (hands over). The hook RETURNS the
                    # next leg's row: registering it in-pass would be clobbered by this loop's save.
                    try:
                        from db import errand_journey
                        ret_row = errand_journey.on_arrival(
                            _conn, j, events,
                            _clock_date.toordinal() if _clock_date else None)
                        if ret_row:
                            keep.append(ret_row)
                    except Exception as e:
                        print(f"[tick] errand arrival hook skipped: {e}")
                elif kind in ("post_run", "post_return"):
                    # The mail lands; the return rider saddles up (M3).
                    # The hook RETURNS the return row — registering it
                    # in-pass would be clobbered by this loop's own save.
                    try:
                        from db import post_engine
                        ret_row = post_engine.on_rider_arrival(_conn, j, events)
                        if ret_row:
                            keep.append(ret_row)
                    except Exception as e:
                        print(f"[tick] post arrival hook skipped: {e}")
                elif kind in (
                        "merchant_run", "merchant_return",
                        "pilgrimage_run", "pilgrimage_return",
                        "kin_visit_run", "kin_visit_return"):
                    try:
                        from db import merchant_travel
                        ret_row = merchant_travel.on_arrival(_conn, j, events=events)
                        if ret_row:
                            keep.append(ret_row)
                    except Exception as e:
                        print(f"[tick] merchant arrival hook skipped: {e}")
                elif kind in ("cog_run", "cog_return"):
                    try:
                        from db import cogs
                        ret_row = cogs.on_arrival(_conn, j, events=events)
                        if ret_row:
                            keep.append(ret_row)
                    except Exception as e:
                        print(f"[tick] cog arrival hook skipped: {e}")
                elif kind == "knight_patrol":
                    try:
                        from db import knights
                        knights.on_patrol_arrival(
                            _conn,
                            j,
                            events=events,
                            day_ord=(_clock_date.toordinal() if _clock_date else None),
                            set_room=locations.__setitem__,
                        )
                    except Exception as e:
                        print(f"[tick] patrol arrival hook skipped: {e}")
            else:
                if j.get("is_player"):
                    _prep_player_j = j
                keep.append(j)
            continue
        j["minutes_done"] += minutes
        if j["minutes_done"] >= j["minutes_total"]:
            # No line: a traveller's arrival far off is nothing the lord sees
            # (word of it comes by mouth or post, or not at all — db/word.py).
            locations = _get_locations()
            locations[j["char_id"]] = j["to"]
            if j.get("is_player"):
                _prep_player_j = j
                _player_arrival(j, events)
        else:
            if j.get("is_player") and not j.get("dissolved"):
                _prep_player_j = j
            keep.append(j)
    if _current_player_id() != _pid_before:
        _cancel_arrival_prep("player_changed_or_dead")
        return _load_journeys()
    # Road crossings (2026-09-17): check every stride while parties are in
    # motion, after positions update and before save, so encounters actually fire.
    try:
        from db import noble_travel
        noble_travel.check_crossing(keep, events)
    except Exception as e:
        print(f"[tick] crossing check skipped: {e}")
    if _current_player_id() != _pid_before:
        _cancel_arrival_prep("player_changed_or_dead")
        return _load_journeys()
    _save_journeys(keep)
    # A servant who came home while the lord was away hands over when he is next at the castle
    # (db/errand_journey.flush_holds: a cheap no-op unless a hand-over is waiting).
    try:
        from db import errand_journey
        errand_journey.on_tick(_conn, keep)
    except Exception as e:
        print(f"[tick] errand hand-over check skipped: {e}")
    if _prep_player_j is not None:
        try:
            from db import arrival_prep
            arrival_prep.enrich_ahead(_conn, _prep_player_j)
        except Exception as e:
            print(f"[tick] arrival_prep on advance skipped: {e}")
    elif _prep_player_dissolved:
        _cancel_arrival_prep("journey_dissolved")
    return keep


def _positioned_journeys():
    """Every journey with its exact road position, its source row under
    "_j". Unmasked — never hand this to the client; rider_fog.mask it."""
    from db import journey_runtime

    out = []
    for j in _load_journeys():
        if j.get("v") == 2:
            t = journey_runtime.party_frac(j)
        else:
            t = min(1.0, j["minutes_done"] / j["minutes_total"])
        if j.get("by_sea"):
            pts = []
            raw_path = j.get("path") or j.get("node_path") or j.get("nodes") or []
            for p in raw_path:
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    pts.append([float(p[0]), float(p[1])])
                elif isinstance(p, str) and _conn is not None:
                    try:
                        from db import sea_lanes
                        w = sea_lanes._world(_conn)
                        node = w["seas"].get(p) or w["ports"].get(p) or w["settlements"].get(p)
                        if node:
                            pts.append([float(node["x"]), float(node["y"])])
                    except Exception:
                        pass
            pos = road_position(j["from"], j["to"], pts, t)
            x, y = road_point_at(pts, t)
        else:
            pos = road_position(j["from"], j["to"], j["path"], t)
            x, y = road_point_at(j["path"], t)
        out.append(
            {
                "character_id": j["char_id"],
                "position": pos,
                "x": x,
                "y": y,
                "eta_minutes": j["minutes_total"] - j["minutes_done"],
                "is_player": bool(j.get("is_player")),
                # journey kind rides along so the map can dress war hosts
                # differently from noble trains (war epic M4).
                "kind": str(j.get("kind", "")),
                "_j": j,
            }
        )
    return out


def current_journey_positions(viewer_id=None, debug=False):
    """Road positions (with exact coordinates) for the travellers the viewer
    (default: the player) may see, under the names he may call them — the
    rider fog of war (db/rider_fog.py). Only debug lifts the fog: no rider's
    true name, path or destination leaves here otherwise."""
    from db import rider_fog

    return rider_fog.mask(_conn, viewer_id, _positioned_journeys(), debug=debug)


# ---------------------------------------------------------------------------
# Medium-LOD schedules — the player's settlement bubble breathes.
# ---------------------------------------------------------------------------

def _player_settlement(locations, pid=None):
    """The settlement whose bubble we simulate: wherever the player stands."""
    player_id = pid if pid is not None else _player_id()
    if not player_id:
        return None
    room = locations.get(player_id)
    if not room:
        return None
    # Outdoors: the player may BE standing at the settlement/grounds node.
    for r in _rows("MATCH (l:LocationNode {id: $rid}) RETURN l.type", {"rid": room}):
        if r[0] in ("Settlement", "Village", "Fortification"):
            return room
        break
    # room -> structure -> settlement/fort (walk up two CONTAINS levels)
    for r in _rows(
        """
        MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $rid})
        WHERE s.type IN ['Settlement', 'Village', 'Fortification']
        RETURN s.id ORDER BY s.id LIMIT 1
        """,
        {"rid": room},
    ):
        return r[0]
    for r in _rows(
        """
        MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $rid})
        WHERE s.type IN ['Settlement', 'Village', 'Fortification']
        RETURN s.id ORDER BY s.id LIMIT 1
        """,
        {"rid": room},
    ):
        return r[0]
    for q in (
        "MATCH (s:LocationNode {id: $rid}) WHERE s.type = 'Hamlet' RETURN s.id, s.blob",
        "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $rid}) WHERE s.type = 'Hamlet' RETURN s.id, s.blob ORDER BY s.id LIMIT 1",
        "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $rid}) WHERE s.type = 'Hamlet' RETURN s.id, s.blob ORDER BY s.id LIMIT 1",
    ):
        for _, raw in _rows(q, {"rid": room}):
            try:
                return str((json.loads(raw or "{}") or {}).get("fort_id") or "") or None
            except (TypeError, ValueError):
                return None
    return None


# No waking room ever holds more than this many souls (user law) — the
# castle pass and the arrival snapshot both divert the overflow.
ROOM_CAP = 20

# A narrow room holds fewer bodies than a hall: a flat 20 let ~18 souls
# crowd the Long Gallery (playtest 2026-10-04).
# A study is a closet off the solar (~2x3 m): two at most, the rest go down
# the overflow ladder.
ROLE_CAP = {"long_gallery": 8, "antechamber": 6, "study": 2}

# When an over-full room evicts a soul in _castle_pass, she stays out of that
# room for OVERFLOW_COOLDOWN_MIN game minutes so she does not cycle straight
# back in when a single seat opens or her next idle turn fires (2026-11-15,
# hall-overflow fix). Live-only (the _SHUT_IN_SAID pattern): cleared on world
# switch in configure(); need not persist across a restart.
OVERFLOW_COOLDOWN_MIN = 60
_OVERFLOW_CD = {}   # (cid, room_id) -> abs game minute until which she stays out


def overflow_cooled(cid, room_id, now_min) -> bool:
    """True while `cid` is cooling down from an overflow eviction out of `room_id`."""
    if not cid or not room_id or now_min is None:
        return False
    until = _OVERFLOW_CD.get((cid, room_id))
    if until is None:
        return False
    if int(now_min) >= until:
        _OVERFLOW_CD.pop((cid, room_id), None)
        return False
    return True


def note_overflow_eviction(cid, room_id, now_min):
    """Hold `cid` out of `room_id` for OVERFLOW_COOLDOWN_MIN after an overflow eviction."""
    if not cid or not room_id or now_min is None:
        return
    if len(_OVERFLOW_CD) > 8192:
        _OVERFLOW_CD.clear()
    _OVERFLOW_CD[(cid, room_id)] = int(now_min) + OVERFLOW_COOLDOWN_MIN


def _blob_dict(blob):
    if isinstance(blob, dict):
        return blob
    if isinstance(blob, str) and blob:
        try:
            out = json.loads(blob)
            return out if isinstance(out, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _pid_of(conn):
    if conn is None:
        return None
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id LIMIT 1")
        return res.get_next()[0] if res.has_next() else None
    except Exception:
        return None


def _clock_for_cap(conn, now_min):
    now_abs = now_min
    if now_abs is None and conn is not None:
        try:
            from db import drama_engine as _de_cap
            now_abs = _de_cap.now_abs(conn)
        except Exception:
            now_abs = None
    if now_abs is None:
        return None, None, None
    now_abs = int(now_abs)
    hour = (now_abs % 1440) // 60
    day_key = None
    try:
        from db import drama_engine as _de_day
        day_key = _de_day.date_of_abs(now_abs).isoformat()
    except Exception:
        day_key = None
    return now_abs, hour, day_key


def fort_room_cap(conn, room_id, fort_id=None, blob=None):
    """Capacity of a castle Room (`ROLE_CAP` or `ROOM_CAP`), or None when
    `room_id` is outdoor / not a Room. Reads `ROOM_CAP` and `ROLE_CAP` at call
    time so probes that shrink them see the live numbers (2026-11-15)."""
    if not room_id or (fort_id and room_id == fort_id):
        return None
    if blob is None:
        if conn is None:
            return ROOM_CAP
        try:
            res = conn.execute(
                "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob",
                {"id": room_id})
            row = res.get_next() if res.has_next() else None
        except Exception:
            row = None
        if not row or row[0] != "Room":
            return None
        blob = row[1]
    b = _blob_dict(blob)
    for key in (b.get("room_role"), b.get("plan_key"), b.get("work_role")):
        if key and key in ROLE_CAP:
            return ROLE_CAP[key]
    return ROOM_CAP


def _is_great_hall_room(conn, room_id, by_role=None, blob=None) -> bool:
    if not room_id:
        return False
    if by_role is not None:
        return room_id in (by_role.get("great_hall") or ())
    if blob is not None:
        b = _blob_dict(blob)
        if "great_hall" in (b.get("room_role"), b.get("plan_key"),
                            b.get("work_role")):
            return True
    if conn is not None:
        try:
            res = conn.execute(
                "MATCH (l:LocationNode {id: $id}) RETURN l.blob, l.name",
                {"id": room_id})
            row = res.get_next() if res.has_next() else None
            if row:
                b = _blob_dict(row[0])
                if "great_hall" in (b.get("room_role"), b.get("plan_key"),
                                    b.get("work_role")):
                    return True
                if "great hall" in str(row[1] or "").lower():
                    return True
        except Exception:
            pass
    return False


def _is_hall_server(conn, cid, room_id, hour, day_key, *, fort_id=None,
                    by_role=None, roles=None, off_duty=None,
                    blob=None) -> bool:
    """Servants posted to serve the meal in the Great Hall still go in when the
    hall is full (2026-11-15: player's-eye rule)."""
    if off_duty or not cid or not room_id:
        return False
    if not _is_great_hall_room(conn, room_id, by_role=by_role, blob=blob):
        return False
    if roles is None and conn is not None:
        try:
            res = conn.execute(
                "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
            row = res.get_next() if res.has_next() else None
            roles = list(row[0] or []) if row else []
        except Exception:
            roles = []
    from db.household_generator import role_key_of
    from db.schedule_model import CASTLE_DAY, MEAL_EXEMPT, _abed, _evening
    rkey = role_key_of(roles or [])
    if not rkey or rkey not in MEAL_EXEMPT:
        return False
    plan = CASTLE_DAY.get(rkey)
    if not plan or plan[2] != "great_hall":
        return False
    if off_duty is None and conn is not None and fort_id:
        try:
            from db import outings as _out_hs
            _gone_hs, _off_hs = _out_hs.now_sets(conn, fort_id)
            if cid in _gone_hs or cid in _off_hs:
                return False
        except Exception:
            pass
    if hour is None:
        return True
    if _abed(day_key, hour):
        return False
    start, end = plan[0], plan[1]
    return start <= _evening(hour) < end


def cap_exempt(conn, cid, room_id, now_min=None, *, fort_id=None,
               locations=None, pid=None, in_parley=(), by_role=None,
               roles=None, hour=None, day_key=None, off_duty=None, blob=None,
               goto_orders=None) -> bool:
    """Who is never refused at walk-start (`room_is_full_for`) and takes
    priority ahead of ordinary residents in `_castle_pass` (2026-11-15):
      * the lord himself (`pid`) and his company (parley, tails, leads, holds),
      * a soul the LORD himself ordered or summoned to `room_id` (`order_engine`
        goto orders with `by == pid` and not `sent_out`, plus live
        `errand_engine` fetch summons for `pid` in `room_id`),
      * servants serving the meal whose role is posted to the hall."""
    if not cid or not room_id:
        return False
    if pid is None:
        pid = _pid_of(conn)
    if pid and cid == pid:
        return True
    if cid in (in_parley or ()):
        return True
    try:
        from db import order_engine as _oe_ex
        if _oe_ex.in_players_parley(cid):
            return True
    except Exception:
        pass
    try:
        from db import idle_engine as _ie_ex
        if cid in _ie_ex.player_tails(parked=True):
            return True
        if pid:
            _n = _ie_ex._notes.get(cid) or {}
            _ld = _n.get("lead") or _n.get("lead_arrived") or {}
            if _ld.get("t_cid") == pid:
                return True
            _hp = _ie_ex._held_poses.get(cid) or {}
            if pid in (_hp.get("partners") or ()):
                return True
    except Exception:
        pass
    if now_min is None or hour is None or day_key is None:
        _na, _hr, _dk = _clock_for_cap(conn, now_min)
        if now_min is None:
            now_min = _na
        if hour is None:
            hour = _hr
        if day_key is None:
            day_key = _dk
    if pid and conn is not None and now_min is not None:
        if goto_orders is None or goto_orders.get(cid) == room_id:
            try:
                from db import order_engine as _oe_ord
                rec = _oe_ord.active_order(conn, cid, now_min)
                if (rec and rec.get("kind") == "goto"
                        and rec.get("room") == room_id
                        and rec.get("by") == pid
                        and rec.get("origin") != "sent_out"
                        and _oe_ord._ripe(rec, now_min)):
                    return True
            except Exception:
                pass
    if pid:
        try:
            from db import errand_engine as _ee_ex
            _p_room = (locations or {}).get(pid)
            with _ee_ex._LOCK:
                for rec in _ee_ex._errands.values():
                    if (rec.get("kind") == "fetch"
                            and rec.get("stage") != "done"
                            and rec.get("outcome") != "refused"
                            and rec.get("principal") == pid
                            and rec.get("target") == cid
                            and (_p_room == room_id
                                 or rec.get("principal_room") == room_id)):
                        return True
        except Exception:
            pass
    return _is_hall_server(conn, cid, room_id, hour, day_key,
                           fort_id=fort_id, by_role=by_role,
                           roles=roles, off_duty=off_duty, blob=blob)


def room_is_full_for(conn, fort_id, cid, room_id, locations, now_min=None, *,
                     room_blob=None) -> bool:
    """True when `cid` should NOT start a walk into `room_id` because its
    present occupants plus souls already walking there (`goto` targeting it)
    meet or exceed its capacity, or `cid` is still cooling down from an
    overflow eviction out of `room_id` (2026-11-15). Exempt souls (the lord,
    his company, souls he summoned/ordered there, and hall servants on shift)
    are never refused."""
    if not conn or not room_id or (fort_id and room_id == fort_id):
        return False
    locs = locations or {}
    if cid and locs.get(cid) == room_id:
        return False
    cap = fort_room_cap(conn, room_id, fort_id=fort_id, blob=room_blob)
    if cap is None:
        return False
    has_cd_entry = bool(cid) and (cid, room_id) in _OVERFLOW_CD
    now_abs = now_min
    if has_cd_entry and now_abs is None:
        now_abs, _, _ = _clock_for_cap(conn, None)
    cooled = bool(cid) and overflow_cooled(cid, room_id, now_abs)
    crowd = {other for other, loc in locs.items()
             if loc == room_id and other != cid}
    try:
        from db import idle_engine as _ie_cr
        for wc in _ie_cr.walking_cids():
            if wc != cid and _ie_cr.goto_dest_of(wc) == room_id:
                crowd.add(wc)
    except Exception:
        pass
    # Fast path: when not cooled and crowd is already below cap, the room has
    # space to spare with zero DB reads.
    if not cooled and len(crowd) < cap:
        return False
    pid = _pid_of(conn)
    # The lord never counts against the cap, as in _castle_pass (review 11-15).
    if pid in crowd:
        crowd.discard(pid)
        if not cooled and len(crowd) < cap:
            return False
    if cid and cap_exempt(conn, cid, room_id, now_abs, fort_id=fort_id,
                          locations=locs, pid=pid, blob=room_blob):
        _OVERFLOW_CD.pop((cid, room_id), None)
        return False
    return True



# cid -> the absolute hour its "[shut-in]" line was last printed: once per
# soul per hour, not once per pass (the pass runs on every clock stride).
_SHUT_IN_SAID = {}

# fort_id -> the absolute game DAY (now_abs // 1440) the gaoler last walked
# his round. Live-only (the _SHUT_IN_SAID pattern): after a restart the round
# walks again at the next daytime pass, and walking it twice is harmless —
# it only opens cells nobody has a warrant for.
_GAOL_ROUND_DAY = {}


def _gaoler_round(fort_id, hour, day_key, locations, story_holds, now_abs):
    """THE GAOLER'S ROUND (doors epic WP3): once per game day, at the first
    castle pass after the household rises, whoever keeps the cells lets out
    every soul locked in a gaol room that nothing holds there any more.

    Why: the gaol's lock is locked by default (WP2), and justice lets its
    prisoners out at its own release points (justice_engine._let_out_of_cell).
    A gaol set
    by a drama plot (drama_engine.apply_gaol) carries an `until` on its
    override and NO release moment — when the override lapses the prisoner
    stays shut in for ever. So, at dawn, a soul is let out when they are:
      * standing in a room whose room_role is 'gaol' or 'cell',
      * shut in (door_locks.shut_in — the key-holders never are),
      * not held there by a live story override (drama_engine.live_overrides
        — a gaol term, a sickbed, a beat staged in the cell), and
      * not under an unexpired justice sentence (Character.gaoled_until_day,
        which is also the pre-trial hold).
    Letting out is an ESCORT (door_locks.let_out, doors review 2026-09-28):
    the one soul is walked through the locked door and the key turned behind
    them, so a sentenced cellmate stays in and the lock stays turned — the
    old "keep the unwarranted man in because his cellmate is sentenced" case
    went with the unlock that needed it."""
    if not now_abs:
        return 0
    day = int(now_abs) // 1440
    if _GAOL_ROUND_DAY.get(fort_id) == day:
        return 0
    import world_clock
    if world_clock.household_night_hour(day_key, hour):
        return 0          # the round is walked by day
    _GAOL_ROUND_DAY[fort_id] = day
    if len(_GAOL_ROUND_DAY) > 512:
        _GAOL_ROUND_DAY.clear()
        _GAOL_ROUND_DAY[fort_id] = day
    from db import door_locks
    gaols = set()
    fort_rooms = set()
    for rid, blob in _rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
            "RETURN r.id, r.blob", {"f": fort_id}):
        fort_rooms.add(rid)
        if isinstance(blob, str):
            try:
                blob = json.loads(blob)
            except ValueError:
                blob = {}
        # the gaol AND, since the cell block, every cell off its passage
        if isinstance(blob, dict) and blob.get("room_role") in door_locks.GAOL_ROLES:
            gaols.add(rid)
    if not gaols:
        return 0
    inside = sorted((cid, rm) for cid, rm in locations.items() if rm in gaols)
    if not inside:
        return 0
    # THE GAOLER WALKS IT (Realm Statecraft 2.4): the escort is BY the house's
    # own gaoler when he is in the castle (lowest id, two in a palace); a
    # castle with none - every castle built before the cell block - keeps the
    # abstract keeper. The rule of who is let out is unchanged.
    keeper = "gaoler"
    here = sorted(c for c, rm in locations.items()
                  if rm in fort_rooms and rm is not None)
    if here:
        from db.household_generator import role_key_of
        for gid, roles in _rows(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND NOT coalesce(c.is_dead, false) "
                "RETURN c.id, c.roles ORDER BY c.id", {"ids": here}):
            if role_key_of(list(roles or [])) == "gaoler":
                keeper = gid
                break

    def _sentenced(cid):
        try:
            for (until,) in _rows(
                    "MATCH (c:Character {id: $id}) "
                    "RETURN coalesce(c.gaoled_until_day, 0)", {"id": cid}):
                return int(until or 0) > day
        except Exception:
            pass      # no column yet: justice has never gaoled anyone
        return False

    held = {cid for cid, rm in inside
            if (story_holds or {}).get(cid) == rm or _sentenced(cid)}
    # THE TRAP (Realm Statecraft 2.4, D2): a soul held at a ruler's pleasure
    # (PRISONER_OF) is held, or the gaoler frees every war captive at dawn.
    try:
        from db import dungeon
        held |= dungeon.prisoner_cids(_conn, [cid for cid, _rm in inside])
    except Exception as exc:
        print(f"[gaol] prisoner holds skipped: {exc}")
    turned = 0
    for cid, rm in inside:
        if cid in held:
            continue
        try:
            if not door_locks.shut_in(_conn, cid, rm, now_abs, locations):
                continue
            name = next((r[0] for r in _rows(
                "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})),
                None) or cid
            if not door_locks.let_out(_conn, cid, now_abs, locations,
                                      by=keeper):
                continue
            turned += 1
            print(f"[gaol] {name} let out at dawn — no warrant holds them"
                  + ("" if keeper == "gaoler" else f" (the gaoler {keeper})"))
        except Exception as exc:
            print(f"[gaol] round skipped for {cid}: {exc}")
    return turned


LEAVE_EARLY_MIN = 2   # a walking rota sets off this many game minutes early


def _held_out_room(cid, cur, target, lord_room, locations, now_min):
    """The room a bound attendant may not enter on his way from `cur` to
    `target` (BC night, user 12-02): the target itself while
    door_locks.attendant_held_out holds it (a bar from inside, his lord's
    private hour), else his lord's held-out room when every way to the
    target crosses it (a pallet in an inner room beyond the chamber). None
    when nothing holds him out."""
    from db import door_locks as _dl_h
    from db import idle_engine as _ie_h
    if _dl_h.attendant_held_out(_conn, target, now_min, locations):
        return target
    if lord_room and lord_room not in (cur, target) \
            and _ie_h._first_step(_conn, cur, target) is not None \
            and _ie_h._first_step(_conn, cur, target,
                                  avoid={lord_room}) is None \
            and _dl_h.attendant_held_out(_conn, lord_room, now_min,
                                         locations):
        return lord_room
    return None


def _castle_pass(fort_id, hour, day_key, locations, in_parley, events, rng,
                  keep_out=frozenset(), walk=False):
    """Room-level castle life: every household member — placeholder staff
    included — stands where their role puts them this hour. Positions only;
    nobody is enriched by being watched. Placement goes through the shared
    schedule_model oracle so the drama engine's past-hour reconstructions
    can never disagree with what the player saw.

    `walk` (walk-only epic): False = SETTLE, the abstract placement the boot
    reload and an entering seed have always done (now door-checked: nobody is
    stood behind a bolt). True = the LIVE tick for the player's bubble fort:
    every move goes through idle_engine.send_to, which WALKS souls inside the
    player's structure, room to room, and sets the rota off LEAVE_EARLY_MIN
    minutes before the hour turns. Only `_schedule_pass` passes True."""
    from db.household_generator import role_key_of
    from db.schedule_model import (
        HOUSE_ARREST_ROLES,
        build_castle_pools,
        castle_room_target,
    )
    from db import door_locks

    by_role, chambers = build_castle_pools(_conn, fort_id)
    if not by_role:
        return 0

    # LEAVE EARLY (walk=True only): pass-level clock stays LEAVE_EARLY_MIN ahead
    # for shared helpers (gaoler/valet/orders), while each resident's own rota
    # reads a monotonic per-soul lead (1..14 min) via world_clock.phased_hour so
    # keep rooms filter out organically instead of stepping off in lockstep at :58.
    _base_abs = None
    if walk:
        try:
            from db import drama_engine as _de_early
            _base_abs = _de_early.now_abs(_conn)
            _t_abs = _base_abs + LEAVE_EARLY_MIN
            hour = (_t_abs % 1440) // 60
            day_key = _de_early.date_of_abs(_t_abs).isoformat()
        except Exception as exc:
            print(f"[tick] leave-early clock skipped: {exc}")

    # Live drama beats stage their participants; gaol terms and sickbeds
    # hold people where the story put them.
    try:
        from db import drama_engine
        overrides = drama_engine.live_overrides(_conn, fort_id)
    except Exception:
        overrides = {}
    # The dungeon (Realm Statecraft 2.4, D2): a prisoner keeps his cell or his
    # guest chamber, merged into the story overrides BEFORE role stationing -
    # a settle pass, or an office he holds at home, never walks him to the
    # hall or a station. As story holds they also reach the gaoler's round.
    _held_rooms = {}
    _house_cids = set()
    try:
        from db import dungeon
        _held_rooms = dungeon.room_overrides(_conn, fort_id)
        if _held_rooms:
            overrides = {**_held_rooms, **overrides}
        _house_cids = set(dungeon.house_arrest_cids(_conn, fort_id) or ())
    except Exception as exc:
        print(f"[tick] prisoner rooms skipped: {exc}")

    # One shared walk (db/roster.py) — and the dead no longer take posts.
    # exclude_player is LOAD-BEARING (movement overhaul W0 finding): a
    # Structure-anchored player used to enroll in this roster and be
    # silently re-homed to the lord's scheduled room on every clock
    # advance, splitting his live position from his LOCATED_IN edge
    # ("it put me somewhere completely different"). The player's feet are
    # his own; only move_engine moves them.
    from db.roster import fort_roster
    residents = [(r["id"], r["name"], r["roles"], r["bed"])
                 for r in fort_roster(_conn, fort_id, with_beds=True,
                                      exclude_player=True)]

    from db.ages import is_infant
    from db.memory_gen import _age_on
    from db.vampire import is_vampire as _is_vampire
    infants = set()
    # Each resident's age on the pass's date, for castle_room_target: a small
    # child keeps to the nursery (schedule_model._small_child_room). The same
    # read names the VAMPIRES, whom the sun keeps indoors by day (R13).
    ages_on_day = {}
    vampires = set()
    r_ids = [cid for cid, _n, _r, _b in residents]
    if r_ids:
        cur_date = day_key
        if isinstance(cur_date, str):
            try:
                from datetime import date as _date_cls
                cur_date = _date_cls.fromisoformat(cur_date.split("T")[0])
            except Exception:
                cur_date = None
        if cur_date is None:
            cur_date = _game_clock()[0]
        for r_cid, dob, hidden in _rows(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "RETURN c.id, c.dob, c.hidden_traits",
                {"ids": r_ids}):
            if _is_vampire(hidden):
                vampires.add(r_cid)
            if cur_date:
                _age_r = _age_on(dob, cur_date)
                ages_on_day[r_cid] = _age_r
                if is_infant(_age_r):
                    infants.add(r_cid)

    # Anyone riding in a journey party is truly away — the castle must not
    # keep standing them at their posts (travel epic M4).
    try:
        from db.journey_runtime import travelling_cids
        away = travelling_cids(_load_journeys(hydrate=False))
    except Exception:
        away = set()
    # ...and so is a household soul summoned to the shire or the church court
    # for the day (Crimes & Punishment C7, db/shire_session.py).
    try:
        from db import shire_session
        away = set(away) | shire_session.away_cids(_conn)
    except Exception:
        pass
    # ...and a servant on her HALF-DAY is down at her kin's (db/outings.py: the holy day of her
    # faith, her half of it, living kin in a town the walk reaches). The off-duty ones with no
    # kin to go to keep the castle but not their posts: castle_room_target's `off_duty`.
    _off_duty = set()
    try:
        from db import outings
        _gone_out, _off_duty = outings.now_sets(_conn, fort_id)
        away = set(away) | _gone_out
    except Exception as exc:
        print(f"[tick] half-day outings skipped: {exc}")
    try:
        _d_ke, _tm_ke = _game_clock()
        if _d_ke:
            _hf_ke = (int(_tm_ke or 0) % 1440) / 60.0
            from db import keep_errands as _ke_cp
            away = set(away) | _ke_cp.away_cids(_conn, fort_id, _d_ke, _hf_ke)
            from db import town_rites as _tr_cp
            away = set(away) | _tr_cp.away_cids(_conn, fort_id, _d_ke, _hf_ke)
    except Exception as exc:
        print(f"[tick] keep errands / town rites away skipped: {exc}")
    if _house_cids or _held_rooms:
        _conf_stay = _house_cids | set(_held_rooms)
        away = set(away) - _conf_stay
        _off_duty = set(_off_duty) - _conf_stay
    # ...and a servant of an OFFICE-ONLY faith is excused for the office's hour to the keep's chapel
    # (db/outings.py): a low override below, under a lord's word, the valet shadow and the story.
    _chapel_ov = {}
    try:
        from db import outings as _outings_ov
        from datetime import date as _date_ov
        _chapel_ov = _outings_ov.office_overrides(
            _conn, fort_id, _date_ov.fromisoformat(str(day_key)[-10:]), hour)   # 'boot-YYYY-MM-DD' too
    except Exception as exc:
        print(f"[tick] office hour skipped: {exc}")
        _chapel_ov = {}

    try:
        from db import idle_engine
        searching = idle_engine.active_searchers() \
            | idle_engine.active_followers() \
            | idle_engine.active_leaders() \
            | idle_engine.active_posers() \
            | idle_engine.walking_cids()
    except Exception:
        searching = set()
    # An errand-engaged soul's feet belong to the errand — INCLUDING the
    # summon-stage wait, where no search/follow note exists. Without this
    # the valet shadow/rota reclaimed a waiting page, so the summoned
    # soul's follow armed cold and died ("she said 'I will go at once'
    # and never came", live play).
    try:
        from db import errand_engine
        searching |= errand_engine.active_actor_cids()
    except Exception:
        pass
    # The rest of the bug class (audit 2026-07-20): background-scene
    # talkers, summons-deciders, door-held and approach-staged seekers —
    # all held without a search/follow note, all invisible to this pass
    # until now. idle_engine.spoken_for_cids() is their one voice.
    try:
        searching |= idle_engine.spoken_for_cids()
    except Exception:
        pass

    # No waking congregation outgrows a room (the user's law: max 20 souls
    # in a room at any given time). At NIGHT a soul's own bed is always
    # theirs — the cap governs gatherings, not sleep — and drama-staged
    # souls are never diverted (the beat pinned them there). Deterministic:
    # sorted roster, counts seeded from everyone this pass won't move.
    from collections import Counter
    # The household's night for the DATE (room lighting epic), at the hour
    # granularity castle_room_target keeps — the same test that sends the
    # castle day to bed, so a bed is protected exactly while it is slept in.
    import world_clock
    night = world_clock.household_night_hour(day_key, hour)
    # THE FAVOURITE'S BED (db/bed_favourite.py): the one wife or concubine the
    # lord keeps beside him at night. Only her NIGHT place moves - in the loop
    # below, her bed_room for this pass is the lord's own room (her SLEEPS_AT
    # edge, chamber, handmaid and cradle are untouched, and by day nothing
    # changes). Read here, once, because it needs `night`.
    fav_cid = fav_room = None
    if night:
        try:
            from db import bed_favourite
            fav_cid, fav_room = bed_favourite.night_place(
                _conn, _player_id(), fort_id,
                {cid for cid, _n, _r, _b in residents}, locations=locations)
        except Exception as exc:
            print(f"[tick] favourite's bed skipped: {exc}")
            fav_cid = fav_room = None
    fort_rooms = set(chambers)
    for _key, _rooms_l in by_role.items():
        if _key == "__fort__":
            continue  # the grounds are not a room — no cap out of doors
        fort_rooms.update(_rooms_l)
    fort_rooms.update(b for _c, _n, _r, b in residents if b)
    skip = in_parley | away | searching | infants
    movable = {cid for cid, _n, _r, _b in residents if cid not in skip}
    # The valet shadow (page/valet epic): every attendant stands where their
    # lord stands. Merged UNDER the drama overrides (the story wins), and —
    # unlike drama staging — a shadow stays CAP-GOVERNED below: only `drama`
    # cids bypass the room law, so a full hall diverts the page honestly.
    drama = overrides
    try:
        from db import drama_engine as _de_ord
        _now_abs = _de_ord.now_abs(_conn)
    except Exception:
        _now_abs = 0
    _v_held_all = set()
    try:
        from db import idle_engine as _ie_vh
        _v_held_all = _ie_vh.venue_held(locations, _now_abs)
    except Exception as exc:
        print(f"[tick] castle venue holds skipped: {exc}")
    try:
        from db import valet_engine
        # (an attendant on her half-day who stays in the keep is off duty: she shadows no one;
        # a visiting attendant under a live venue_hold stays at her bowl/cup too)
        shadow = valet_engine.shadow_overrides(
            _conn, fort_id, hour, night, locations, by_role, fort_rooms,
            {cid for cid, _n, _r, _b in residents},
            skip | _off_duty | _v_held_all, day=day_key, walk=walk)
    except Exception as exc:
        print(f"[tick] valet shadow skipped: {exc}")
        shadow = {}
    try:    # {attendant: lord} for the held-out door below (BC night)
        _serves_bc = valet_engine.serves_pairs(_conn)
    except Exception:
        _serves_bc = {}
    # Standing orders (order_engine): a lord's accepted word beats duty
    # and the valet shadow, but never the story. 'go' orders join the
    # override ladder (cap-governed, like the shadow); 'avoid' orders
    # are a filter on whatever target wins below — the rota may call
    # them, their feet still keep out until the order runs its span.
    goto_orders, avoid_orders = {}, {}
    try:
        from db import order_engine
        # `night` is the same flag the bed rule below uses: a soul's OWN
        # resolve steps aside for her own bed, a lord's word does not.
        goto_orders, avoid_orders = order_engine.orders_for_pass(
            _conn, _now_abs, night=night)
        goto_orders = {c: r for c, r in goto_orders.items() if c in movable}
        # Never pin a castle resident onto a bare Structure node (e.g. a
        # self-order written outdoors naming `keep_struct`): normalise any
        # Structure target to its threshold/entrance Room, or drop it when
        # hollow/unresolved so she falls back to her keep rota.
        _ext_r = sorted({r for r in goto_orders.values()
                         if r and r not in fort_rooms and r != fort_id})
        if _ext_r:
            _struct_r = set()
            _sres = _conn.execute(
                "MATCH (l:LocationNode) WHERE l.id IN $ids "
                "AND l.type = 'Structure' RETURN l.id",
                {"ids": _ext_r})
            while _sres.has_next():
                _struct_r.add(_sres.get_next()[0])
            if _struct_r:
                from db import idle_engine as _ie_go
                _norm_go = {}
                for _c, _r in goto_orders.items():
                    if _r in _struct_r:
                        _ent = _ie_go._structure_entrance(_conn, _r)
                        if _ent:
                            _norm_go[_c] = _ent
                    else:
                        _norm_go[_c] = _r
                goto_orders = _norm_go
    except Exception as exc:
        print(f"[tick] standing orders skipped: {exc}")
        goto_orders, avoid_orders = {}, {}
    # The gaoler's round (WP3) — before the feet, so a soul let out at dawn
    # keeps their rota in this same pass instead of the next one.
    try:
        _gaoler_round(fort_id, hour, day_key, locations, drama, _now_abs)
    except Exception as exc:
        print(f"[tick] gaoler's round skipped: {exc}")
    _chapel_ov = {c: r for c, r in _chapel_ov.items() if c in movable and c not in shadow}
    if shadow or goto_orders or _chapel_ov:
        overrides = {**_chapel_ov, **shadow, **goto_orders, **drama}
    # THE SCENE QUEUE'S WAITERS (idle_engine.active_waiters): a soul waiting
    # for the keep's one scene to free STAYS PUT - but ONLY against the rota's
    # ROUTINE drift, by day. Night, the story (drama), a lord's/council order,
    # an avoid order and the valet shadow all still move her, and when one of
    # them does the wait ENDS with the move (cancel_pending below): a queued
    # scene is never resumed behind the player's back, and the player's word
    # outranks the queue. She is deliberately NOT in `skip`/`searching`: that
    # would have hidden her from exactly those hands.
    _waiters, staying = set(), set()
    try:
        from db import idle_engine as _ie_wait
        _waiters = _ie_wait.active_waiters() & movable
    except Exception as exc:
        print(f"[tick] queue waiters skipped: {exc}")
    if _waiters:
        # An override only takes her off the stand when it would actually
        # MOVE her: an avoid order bars the room she is IN; a goto/drama/
        # shadow room that is her own room holds her where she already is.
        def _would_move(w):
            _here = locations.get(w)
            if w in avoid_orders and avoid_orders[w] == _here:
                return True
            for _ov in (drama, goto_orders, shadow):
                if w in _ov and _ov[w] != _here:
                    return True
            return False
        staying = {w for w in _waiters if not night and not _would_move(w)}
    # A CASTLE RESIDENT AT A VENUE (2026-11-15, same idle_engine.venue_held as
    # _schedule_pass's town rota): a soul who walked to eat, drink, or keep
    # company stays where she arrived until next_after passes — yielding only
    # to bedtime (except a private hour abed, W4.2/C5), drama staging, an avoid
    # order barring her room, or a goto order from ANOTHER hand (by != cid; her
    # own earlier self_order must not cut the venue_hold short after one minute).
    _v_held = _v_held_all & movable
    if _v_held:
        for _vh in _v_held:
            if night and not ((_ie_vh._notes.get(_vh) or {})
                              .get("venue_hold") or {}).get("private"):
                continue
            _here_vh = locations.get(_vh)
            if _vh in avoid_orders and avoid_orders[_vh] == _here_vh:
                continue
            if _vh in drama and drama[_vh] != _here_vh:
                continue
            if _vh in goto_orders and goto_orders[_vh] != _here_vh:
                try:
                    _vh_self = order_engine.self_order(_conn, _vh, _now_abs)
                except Exception:
                    _vh_self = None
                if _vh_self is None:
                    continue
            staying.add(_vh)
    placed = Counter()
    # R4: a soul walking somewhere counts toward the room she is BOUND for,
    # not the one she is passing through, so two passes cannot overfill a
    # room with walkers in flight (live tick only).
    _walk_dest = {}
    if walk:
        try:
            from db import idle_engine as _ie_dest
            for _wc in _ie_dest.walking_cids():
                _wd = _ie_dest.goto_dest_of(_wc)
                if _wd in fort_rooms:
                    _walk_dest[_wc] = _wd
        except Exception as exc:
            print(f"[tick] walker destinations skipped: {exc}")
    pid = _player_id()
    for c_other, loc_other in locations.items():
        _eff_other = _walk_dest.get(c_other, loc_other)
        # The lord never counts against a room's cap (as before 11-15): in his
        # study (cap 2) he + one advisor would otherwise "fill" it, and the
        # soul he summoned there would be evicted every minute (review 11-15).
        if _eff_other in fort_rooms and c_other != pid and (
                c_other not in movable or c_other in staying):
            placed[_eff_other] += 1
    _stage = None
    if walk:
        try:
            from db import idle_engine as _ie_stage
            _stage = _ie_stage.stage_structure(_conn, locations)
        except Exception as exc:
            print(f"[tick] stage structure skipped: {exc}")

    # The capped roles only (ROLE_CAP); every other room keeps ROOM_CAP.
    room_role_of = {r: role for role, rids in by_role.items()
                    if role in ROLE_CAP for r in rids}

    def _room_cap(r):
        return ROLE_CAP.get(room_role_of.get(r), ROOM_CAP)

    # INCUMBENTS FIRST (2026-11-15, hall-overflow fix): a soul already standing
    # in her target room keeps her place over a newcomer whose UUID sorts
    # earlier; drama, ordered/summoned souls, and hall servants on shift claim
    # seats first (Tier 0), while only `drama` bypasses `_room_cap` itself so
    # `ROOM_CAP` still governs `goto` orders (order_probe O3d). Overflow
    # eviction cooldowns apply on live `walk=True` passes only (settle passes
    # with `walk=False` neither consult nor stamp `_OVERFLOW_CD`).
    _pass_rows = []
    for cid, cname, roles, bed_room in sorted(residents):
        if cid in skip:
            continue  # mid-hunt/tail: the search/follow pass owns their feet
        if cid in staying:
            continue  # waits for the keep's scene to free or finishes her venue stay
        # The favourite's night: the lord's room is her bed - unless the lord
        # has ordered her out of it (an avoid order wins; she then keeps her
        # own chamber, which is still `bed_room`), or the company-reload boot
        # is keeping that room clear of anyone who was not in it at save.
        if (fav_room and cid == fav_cid and avoid_orders.get(cid) != fav_room
                and fav_room not in keep_out):
            bed_room = fav_room
        key = role_key_of(roles or [])
        if walk and _base_abs is not None:
            _c_hour, _c_day = world_clock.phased_hour(cid, _base_abs, "castle", 1, 14)
            _c_night = world_clock.household_night_hour(_c_day, _c_hour)
        else:
            _c_hour, _c_day, _c_night = hour, day_key, night
        wanted = castle_room_target(
            cid, key, _c_hour, _c_day, by_role, chambers, bed_room,
            overrides=overrides, age=ages_on_day.get(cid),
            is_vampire=cid in vampires, off_duty=cid in _off_duty,
            house_arrest=cid in _house_cids)
        _ext_goto = False
        if wanted and goto_orders.get(cid) == wanted:
            try:
                _ord_p = order_engine.active_order(_conn, cid, _now_abs)
                _ext_goto = bool(_ord_p and (_ord_p.get("by") or "") != cid
                                 and _ord_p.get("origin") != "sent_out")
            except Exception:
                _ext_goto = False
        _priority = (cid in drama) or _ext_goto or bool(
            wanted and cap_exempt(
                _conn, cid, wanted, _now_abs, fort_id=fort_id,
                locations=locations, pid=pid,
                in_parley=in_parley, by_role=by_role, roles=roles,
                hour=_c_hour, day_key=_c_day, off_duty=(cid in _off_duty),
                goto_orders=goto_orders))
        _incumbent = (bool(wanted) and locations.get(cid) == wanted
                      and not (walk and overflow_cooled(cid, wanted, _now_abs)))
        _tier = 0 if _priority else (1 if _incumbent else 2)
        _pass_rows.append((_tier, cid, cname, roles, bed_room, wanted, _priority, _c_night))
    _pass_rows.sort(key=lambda r: (r[0], r[1]))

    moved = 0
    _house_rooms = {r for rk in ("great_hall", *HOUSE_ARREST_ROLES)
                    for r in (by_role.get(rk) or ())}
    for _tier, cid, cname, roles, bed_room, target, _priority, _c_night in _pass_rows:
        _r_night = night or _c_night
        if _priority and target:
            _OVERFLOW_CD.pop((cid, target), None)
        _spare_pool = (sorted((_house_rooms | ({bed_room} if bed_room else set())) & set(fort_rooms))
                       if cid in _house_cids else sorted(fort_rooms))

        banned = avoid_orders.get(cid)
        if banned and target == banned and cid not in drama:
            # Ordered out of that room: their own quarters if they may,
            # else the emptiest room with space — never back through the
            # door they were told to leave, whatever the rota says.
            if bed_room and bed_room != banned \
                    and (_r_night or placed[bed_room] < _room_cap(bed_room)):
                target = bed_room
            else:
                spare = [r for r in _spare_pool
                         if r != banned and placed[r] < _room_cap(r)]
                target = min(spare, key=lambda r: (placed[r], r)) \
                    if spare else None

        # keep_out (company-reload boot only): the lord's room at load
        # must not receive souls who were not there at save.  Same
        # fallback ladder as avoid_orders above.
        if keep_out and target in keep_out and cid not in drama:
            if bed_room and bed_room not in keep_out \
                    and (_r_night or placed[bed_room] < _room_cap(bed_room)):
                target = bed_room
            else:
                spare = [r for r in _spare_pool
                         if r not in keep_out and placed[r] < _room_cap(r)]
                target = min(spare, key=lambda r: (placed[r], r)) \
                    if spare else None

        _evicted_from = None
        _cooled_out = (walk and bool(target) and not _priority
                       and target != fort_id
                       and not (_r_night and target == bed_room)
                       and overflow_cooled(cid, target, _now_abs))
        # A priority soul (an order from another hand, a drama, a server
        # posted to the meal) is placed first AND never evicted for space
        # (review 11-15: tier 0 alone still let _over_cap throw her out).
        _over_cap = (bool(target) and not _priority and target != fort_id
                     and not (_r_night and target == bed_room)
                     and placed[target] >= _room_cap(target))
        if _over_cap or _cooled_out:
            # The room is full (or she was recently evicted from it for
            # overflow on a live pass, 2026-11-15): their own quarters if there
            # is space (or it is night), else where she already stands if it is
            # a quiet fort room with space, else the emptiest room with space
            # (stable).
            # Never a room they are barred from: the avoid filter above only
            # tests the ROTA's target, and this overflow ran after it — a
            # concubine told to leave the lord's solar met a full great hall
            # and was sent to her bed, which is in the solar (2026-10-06).
            _orig_target = target
            _cur_here = locations.get(cid)
            _shut = set(keep_out or ())
            if banned:
                _shut.add(banned)
            _shut.add(_orig_target)
            if (bed_room and bed_room not in _shut
                    and not (walk and overflow_cooled(cid, bed_room, _now_abs))
                    and (_r_night or placed[bed_room] < _room_cap(bed_room))):
                target = bed_room
            elif (_cur_here in fort_rooms and _cur_here not in _shut
                  and (cid not in _house_cids or _cur_here in _house_rooms or _cur_here == bed_room)
                  and not (walk and overflow_cooled(cid, _cur_here, _now_abs))
                  and placed[_cur_here] < _room_cap(_cur_here)):
                target = _cur_here
            else:
                spare = [r for r in _spare_pool
                         if r not in _shut and placed[r] < _room_cap(r)]
                spare_fresh = ([r for r in spare
                                if not overflow_cooled(cid, r, _now_abs)]
                               if walk else spare)
                pool_sp = spare_fresh or spare
                if pool_sp:
                    target = min(pool_sp, key=lambda r: (placed[r], r))
            if _over_cap and _cur_here == _orig_target and target != _orig_target:
                _evicted_from = _orig_target

        # THE DOOR LAW (doors epic WP2): a soul whose every way out is
        # locked against them keeps no rota — nobody walks through iron to
        # reach their post. This is what keeps people in a locked cell once
        # the sentence that put them there lapses; they stay until a key
        # turns. The story's own staging still moves them INTO a room.
        _cur = locations.get(cid)
        # A prisoner is put INTO his cell (or his chamber) by his captor's
        # men, keys and all: neither the shut-in law nor the seal below keeps
        # him from the room the dungeon holds him in.
        _jailed = bool(target) and _held_rooms.get(cid) == target
        # THE PAGE WAITS OUTSIDE, NIGHT AND DAY (BC, user 12-02: "just have
        # him wait outside" - the room never unbars and nobody's bond walks
        # in, a fade's settle included). By day the valet shadow already
        # holds him at the door; at night it stands aside and the rota sends
        # him to his pallet in the lord's chamber, where the bar refused
        # every step and _barred_cd re-armed the stall every half hour, and a
        # settle (walk=False: world_clock.advance's span) PLACED him inside a
        # private-but-unbarred room. One rule for every pass: a bound
        # attendant whose target is held out (door_locks.attendant_held_out),
        # or whose way to it crosses his lord's held-out room, goes to the
        # room outside that door and no walk toward it is armed; at night he
        # sleeps there (pose_book: a free place, else the floor). One already
        # inside stays. The bar lifted, the next pass sends him as before.
        if target and _cur and _cur != target and not _jailed \
                and cid not in drama and cid in _serves_bc:
            try:
                _held = _held_out_room(cid, _cur, target,
                                       locations.get(_serves_bc[cid]),
                                       locations, _now_abs)
                if _held and _held != _cur:
                    from db import idle_engine as _ie_ho
                    _ie_ho.release_held_walk(cid, (target, _held))
                    target = valet_engine._valet_outside_room(
                        _conn, cid, _held, locations) or _cur
                    if target != _cur:
                        print(f"[tick] {cname} waits outside {_held}: held "
                              f"out ({'walk' if walk else 'settle'})")
            except Exception as exc:
                print(f"[tick] attendant hold skipped for {cid}: {exc}")
        if target and _cur and _cur != target and not _jailed:
            try:
                if door_locks.shut_in(_conn, cid, _cur, _now_abs, locations):
                    _hr = _now_abs // 60
                    if _SHUT_IN_SAID.get(cid) != _hr:
                        _SHUT_IN_SAID[cid] = _hr
                        if len(_SHUT_IN_SAID) > 4096:
                            _SHUT_IN_SAID.clear()
                        print(f"[shut-in] {cname} held in {_cur}")
                    target = _cur
            except Exception as exc:
                print(f"[tick] shut-in check skipped for {cid}: {exc}")
        if target and locations.get(cid) != target:
            if walk and cid not in drama:
                # THE ONE DOOR (idle_engine.send_to): a walk inside the
                # player's structure, a placement elsewhere. Drama-staged
                # souls keep PLACEMENT (R5: a beat has no walking lead time).
                from db import idle_engine as _ie_send
                _res = _ie_send.send_to(
                    _conn, fort_id, cid, cname, target, "", locations,
                    _now_abs, why="rota", stage=_stage)
                if _res == "placed":
                    moved += 1
                elif _res == "held":
                    target = None
                if _res in ("walk", "placed") and _evicted_from and target != _evicted_from:
                    note_overflow_eviction(cid, _evicted_from, _now_abs)
                if cid in _v_held and _res in ("walk", "placed"):
                    (_ie_send._notes.get(cid) or {}).pop("venue_hold", None)
                if cid in _waiters and _res in ("walk", "placed"):
                    # Something other than the routine rota moved her: the
                    # wait ends WITH the move (not before a send that may be
                    # held or sealed).
                    _ie_wait.cancel_pending(cid, "the castle moved her")
            else:
                # SETTLE. Never stand a soul behind wood or iron: a sealed
                # room falls to the same ladder the overflow uses.
                try:
                    _sealed = (target != fort_id and not _jailed
                               and door_locks.sealed_against(
                                   _conn, cid, target, _now_abs, locations))
                except Exception as exc:
                    print(f"[tick] sealed check skipped for {cid}: {exc}")
                    _sealed = False
                if _sealed:
                    _cur_s = locations.get(cid)

                    def _open_to(r):
                        return not door_locks.sealed_against(
                            _conn, cid, r, _now_abs, locations)
                    print(f"[tick] {cname} kept out of {target}: sealed")
                    if _cur_s in fort_rooms:
                        target = None
                    elif bed_room and bed_room != target \
                            and _open_to(bed_room) \
                            and (night or placed[bed_room]
                                 < _room_cap(bed_room)):
                        target = bed_room
                    else:
                        spare = [r for r in sorted(fort_rooms)
                                 if r != target and placed[r] < _room_cap(r)
                                 and _open_to(r)]
                        target = (min(spare, key=lambda r: (placed[r], r))
                                  if spare else None)
                if target and locations.get(cid) != target:
                    _old_r = locations.get(cid)
                    locations[cid] = target
                    moved += 1
                    # Bookings are swept once after the loop (_sweep_bookings,
                    # avoiding a per-soul pose_book read/write storm); still
                    # redress a bare unheld soul on departure (O(1) set lookup).
                    if _old_r:
                        try:
                            from db import dressing as _dr_cp
                            if (_dr_cp.is_bare_now(_conn, cid)
                                    and not _dr_cp._in_hold(cid)):
                                _dr_cp.redress_if_bare(
                                    _conn, cid, check_asleep=True,
                                    locations={**locations, cid: _old_r})
                        except Exception as _drx:
                            print(f"[tick] departure redress skipped for {cid}: {_drx}")
                    if cid in _v_held:
                        (_ie_vh._notes.get(cid) or {}).pop("venue_hold", None)
                    if cid in _waiters:
                        _ie_wait.cancel_pending(cid, "the castle moved her")
            # No "Name: in the council hall." line here any more. A random
            # tenth of every move was spoken straight at the player — an
            # omniscient narrator naming where a soul stood across the castle
            # (2026-09-23 playtest). The rule at the NO DIRECTOR LINE comment
            # in _schedule_pass (2026-09-03): there are no notifications.
            # (`rng` was only ever drawn here; the parameter stays so the
            # many callers need not change.)
        final = target or locations.get(cid)
        if final:
            placed[final] += 1
    # Infants: visible carrying by Wet-Nurse / Nursemaid / mother during waking
    # family hours, laid in cradle at night, plus off-screen safety-net settle.
    try:
        from db import infant_care as _ic_cp
        from db.presence_seed import settle_infants
        _nurses = {cid for cid, _n, _r, _b in residents
                   if _ic_cp.is_carer_role(_r) or "nurse" in str(_r).lower()}
        _res_beds = {cid: _b for cid, _n, _r, _b in residents}
        _res_names = {cid: _n for cid, _n, _r, _b in residents}
        _carried = _ic_cp.all_carried(_conn)
        _busy_car = set(_carried.values())
        _family_hr = (not night) and (hour in (10, 12, 13, 14, 15, 16, 17))
        _stage_ic = None
        if walk:
            from db import idle_engine as _ie_ic
            _stage_ic = _ie_ic.stage_structure(_conn, locations)
        for _iid in sorted(infants):
            _car = _carried.get(_iid)
            _cradle = _res_beds.get(_iid)
            if _car:
                _cloc = locations.get(_car)
                if _cloc:
                    locations[_iid] = _cloc
                if night and _car != pid and _car not in in_parley:
                    if _cradle and _cloc == _cradle:
                        _ic_cp.lay_down(_conn, _car, _iid, _cradle)
                    elif walk and _cradle and _cloc and _cloc != _cradle:
                        _ie_ic.send_to(_conn, fort_id, _car, _res_names.get(_car, ""),
                                       _cradle, "", locations, _now_abs, why="rota", stage=_stage_ic)
                continue
            if walk and _family_hr:
                _iloc = locations.get(_iid)
                _mom = _ic_cp.mother_of(_conn, _iid)
                _mloc = locations.get(_mom) if _mom else None
                _carer = next(
                    (n for n in sorted(_nurses)
                     if n not in in_parley and n not in away and n not in _busy_car
                     and locations.get(n) == _iloc and _iloc),
                    None,
                )
                if _carer and _mloc and _mloc != _iloc and _mloc in fort_rooms:
                    if _ic_cp.pick_up(_conn, _carer, _iid, _iloc).get("ok"):
                        _busy_car.add(_carer)
                        _ie_ic.send_to(_conn, fort_id, _carer, _res_names.get(_carer, ""),
                                       _mloc, "", locations, _now_abs, why="rota", stage=_stage_ic)
        moved += settle_infants(_conn, infants, locations,
                                fort_rooms | set(chambers), nurses=_nurses)
    except Exception as exc:
        print(f"[tick] infant settle skipped: {exc}")
    # Whoever walked out of a room drew the bar they had thrown there: an
    # NPC's bar is held only while someone is inside to hold it.
    try:
        from db import door_state as _ds_pass
        _ds_pass.lift_orphan_bars(_conn, locations, _now_abs)
    except Exception as exc:
        print(f"[tick] orphan bars skipped: {exc}")
    _sweep_bookings(moved, locations)
    # Phase C (Working Hands): tick active fort stations and trigger daily morning laundry
    # collection on the active player fort bubble (skipped during boot reload & Span turns).
    if not str(day_key or "").startswith("boot-"):
        try:
            from db import needs as _needs_st
            _span_busy = bool(getattr(_needs_st, "SPAN_SUSPEND", False))
        except Exception:
            _span_busy = False
        if not _span_busy and (walk or (pid and (locations.get(pid) in fort_rooms or locations.get(pid) == fort_id))):
            try:
                from db import station_jobs as _sj_cp
                _sj_cp.tick_fort_stations(_conn, fort_id, _now_abs, locations=locations if walk else None, events_out=events)
                _sj_cp.tick_scope_construction(_conn, fort_id, _now_abs, locations=locations if walk else None, events_out=events)
                _sj_cp.tick_scope_scriptorium(_conn, fort_id, _now_abs, locations=locations if walk else None, events_out=events)
            except Exception as exc:
                print(f"[tick] station_jobs fort pass skipped: {exc}")
            if ((int(_now_abs or 0) % 1440) // 60) >= 6:
                try:
                    from db import laundry_engine as _le_cp
                    _le_cp.morning_collect(_conn, fort_id, _now_abs, locations=locations, events_out=events)
                except ImportError:
                    pass
                except Exception as exc:
                    print(f"[tick] laundry morning_collect skipped: {exc}")
    return moved


def _sweep_bookings(moved, locations=None):
    """Bookings follow rooms: ONE sweep after a pass that moved souls (never
    per soul - a per-soul write in the tick is a write storm)."""
    try:                   # (drop_moved_bookings writes only on a hit)
        from db import pose_book
        pose_book.drop_moved_bookings(_conn, locations or _get_locations())
    except Exception as exc:
        print(f"[tick] booking sweep skipped: {exc}")


def _lamplighter_pass(minutes, events, locations):
    """The household lights the lamps (room lighting epic): one mechanical
    line when the light schedule lights or douses the PLAYER's room across
    this stride, and a servant relighting a light found out. After the
    feet, so the servant named is one standing in the room this minute.
    db/lamplighter.py keeps its own (room, minute) cursor, so the crossing's
    second pass at an already-seen minute cannot beat twice."""
    try:
        from db import lamplighter
        lamplighter.on_pass(_conn, locations, events, minutes=minutes)
    except Exception as exc:
        print(f"[tick] lamplighter skipped: {exc}")


# ---------------------------------------------------------------------------
# The Living Inn (C2/C3): tonight's custom, positions only
# ---------------------------------------------------------------------------

def _player_id():
    if _conn is None:
        return None
    from db import word as _word_pid
    return _word_pid.player_id(_conn)


def _feet_held(locations=None, now_abs=None):
    """Everyone whose feet another engine owns right now — the same sets the
    town pass skips (the parley, the road, searches/tails/leads/poses/walks,
    errands, venue holds, and idle_engine.spoken_for_cids), for the tavern
    placement that runs outside that pass's own loop."""
    held = set()
    try:
        held |= set(_main_module().active_parley_members or [])
    except Exception:
        pass
    try:
        from db.journey_runtime import travelling_cids
        held |= set(travelling_cids(_load_journeys(hydrate=False)))
    except Exception:
        pass
    try:
        from db import render_day
        held |= render_day.away_cids(_conn)
    except Exception:
        pass
    try:
        from db import idle_engine
        held |= idle_engine.active_searchers() | idle_engine.active_followers() \
            | idle_engine.active_leaders() | idle_engine.active_posers() \
            | idle_engine.walking_cids()
        held |= idle_engine.spoken_for_cids()
        _locs_fh = locations if locations is not None else _get_locations()
        if _locs_fh:
            if now_abs is None:
                _d_fh, _tm_fh = _game_clock()
                _now_fh = (_d_fh.toordinal() * 1440 + _tm_fh) if _d_fh else 0
            else:
                _now_fh = now_abs
            held |= idle_engine.venue_held(_locs_fh, _now_fh)
    except Exception:
        pass
    try:
        from db import errand_engine
        held |= errand_engine.active_actor_cids()
    except Exception:
        pass
    return held


def _town_tonight(settlement, g_date, time_min):
    """(town_taverns, tonight) for the town pass: does the settlement keep a
    drinking house of its own (the old `tavern_room` test), and {cid: patron
    entry} for its people at the tavern in this window (noon 12:00-14:30, or
    from 17:00). Outside those hours the working day pays nothing for it."""
    if not g_date or not settlement:
        return False, {}
    own = False
    try:
        from db import venue_life
        _arr_lo = venue_life.evening_arrival_bounds(g_date)[0]
        if time_min >= _arr_lo:
            meal = "evening"
        elif venue_life.NOON_ARRIVE_LO <= time_min <= venue_life.NOON_LATEST_LEAVE:
            meal = "noon"
        else:
            return False, {}
        own = bool(venue_life.world_venues(_conn)["by_settlement"].get(settlement))
        return own, venue_life.tonight_for_settlement(_conn, settlement, g_date,
                                                      meal=meal)
    except Exception as exc:
        print(f"[tick] tavern custom skipped: {exc}")
        return own, {}


def _tavern_extras(tonight, resident_ids, locations, g_date, time_min, settlement=None):
    """Seat tonight's patrons whom the resident loop does not move (thin
    townsfolk, or anyone housed off the sheeted roster) — the live position
    map only: no LLM, no HAS_MET or KNOWS_NAME, no enrichment."""
    extras = {cid: e for cid, e in (tonight or {}).items() if cid not in resident_ids}
    if not extras or not g_date:
        return 0
    try:
        from db import venue_life
        from db import door_locks
        now_abs = g_date.toordinal() * 1440 + time_min
        skip = _feet_held(locations=locations, now_abs=now_abs)
        pid = _player_id()
        if pid:
            skip.add(pid)
        # Settle: sealed check (walk-only epic Part A/B)
        unsealed = {}
        for cid, e in extras.items():
            t_room = e.get("taproom")
            if t_room and door_locks.sealed_against(_conn, cid, t_room, now_abs, locations):
                r = _conn.execute("MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
                cname = (r.get_next()[0] if r.has_next() else None) or cid
                print(f"[tick] {cname} kept out of {t_room}: sealed")
            else:
                unsealed[cid] = e
        # THE NOON CUSTOM FOLLOWS THE SCHEDULE here too (late review 11-12): a thin patron whose
        # post of the day (a rite, the stocks, the manor court, the square, the guild bench) holds
        # her is not at the noon table. One bulk context for the town's souls, as the sweep's.
        if time_min < venue_life.evening_arrival_bounds(g_date)[0] and unsealed:
            _ctx = None
            if settlement:
                try:
                    from db import street_crowd as _sc_x
                    _ctx = _sc_x.street_ctx(_conn, settlement, list(unsealed))
                except Exception as exc:
                    print(f"[tick] noon extras: schedule context unread ({exc})")
            unsealed = venue_life.noon_by_schedule(_conn, unsealed, g_date, time_min, ctx=_ctx)
        return venue_life.place_extras(unsealed, skip, locations,
                                       now_abs, time_min)
    except Exception as exc:
        print(f"[tick] tavern extras skipped: {exc}")
        return 0


def _player_venue(locations, pid=None):
    """The county inn (a venue Structure under no settlement or fort) the
    player stands inside, or None. Asked only when _player_settlement found
    no bubble."""
    pid = pid if pid is not None else _player_id()
    if not pid:
        return None
    try:
        from db import venue_life
        return venue_life.player_venue(_conn, locations.get(pid))
    except Exception as exc:
        print(f"[tick] venue test skipped: {exc}")
        return None


def _non_fort_detection_pass(locations, pid, now_abs, minutes, events):
    """Per-tick sight detection outside a fort bubble (on-foot G#34): venue,
    wild place, roadside camp and ship's deck. Toggled sneaks only (fort_id
    None, watch factor 1.0); never calls drama_engine._load_roster (df415cf)."""
    if not pid or not now_abs:
        return
    try:
        from db import sneak_state
        sneaks = sneak_state.sneaking_now(_conn, None)
        rooms = {locations.get(c) for c in sneaks if locations.get(c)}
        members = (sneak_state._members_in_rooms(_conn, locations, rooms)
                   if rooms else [])
        sneak_state.detection_pass(
            _conn, None, locations, members, pid, now_abs, minutes, events)
    except Exception as exc:
        print(f"[tick] non-fort detection pass skipped: {exc}")


def _venue_pass(structure_id, minutes, events, locations, g_date, time_min,
                lanes_timeout_s):
    """THE VENUE BUBBLE (Living Inn C3) — a county inn breathes the way a
    town does, not the way a castle does: BUBBLE_FORT is cleared, the feet
    lanes step (searches, tails and leads keep moving — the town bubble's
    exact call), the house's people stand at their stations by the hour,
    tonight's patrons come and go on their keyed minutes, and the lamps.
    NO pump, no league, no priority queue, no npc_scene, no LLM: those assume
    a Fortification roster and drop strangers (df415cf is the precedent).
    Returns (lane_ok, moved)."""
    try:
        from db import drama_engine
        drama_engine.BUBBLE_FORT["id"] = None  # a venue bubble, not a fort
    except Exception:
        pass
    pid = _player_id()
    now_abs = (g_date.toordinal() * 1440 + time_min) if g_date else 0
    lane_ok = _step_bubble_lanes(structure_id, locations, events, now_abs,
                                 lanes_timeout_s, "[tick] venue")
    moved = 0
    try:
        from db import venue_life
        moved = venue_life.venue_pass(
            _conn, structure_id, g_date, time_min, locations, events,
            now_abs=now_abs, held=_feet_held(locations=locations, now_abs=now_abs),
            player_id=pid)
    except Exception as exc:
        print(f"[tick] venue pass skipped: {exc}")
    _lamplighter_pass(minutes, events, locations)
    _non_fort_detection_pass(locations, pid, now_abs, minutes, events)
    try:
        from db import station_jobs as _sj_v
        _sj_v.tick_scope_witchcraft(_conn, structure_id, now_abs, locations=locations, events_out=events)
    except Exception as exc: print(f"[tick] venue witchcraft station skipped: {exc}")
    try:
        from db import station_jobs as _sj_vc
        _sj_vc.tick_scope_construction(_conn, structure_id, now_abs, locations=locations, events_out=events)
        _sj_vc.tick_scope_scriptorium(_conn, structure_id, now_abs, locations=locations, events_out=events)
    except Exception as exc: print(f"[tick] venue construction station skipped: {exc}")
    return lane_ok, moved


def _player_wild(locations, pid=None):
    """The wild place (Living Places epic 2: a wilderness point's scene, or a
    landmark in open country) the player stands inside, or None. Asked only
    after _player_settlement and _player_venue found no bubble — a county inn
    sits under no settlement either, and is the venue pass's, never this one."""
    pid = pid if pid is not None else _player_id()
    if not pid:
        return None
    try:
        from db import open_country
        return open_country.player_wild(_conn, locations, pid)
    except Exception as exc:
        print(f"[tick] wild test skipped: {exc}")
        return None


def player_lane_bubble(locations):
    """The Structure of the county inn or wild place whose bubble steps ONLY the
    feet — the idle pulse's test (main.py), in _schedule_pass's own order: a
    venue first, then the wild. None for anything else."""
    return _player_venue(locations) or _player_wild(locations)


def _bubble_parent(structure_id):
    """What holds this Structure (the point of a wild place, the POI of a county
    inn): the id the feet lanes are handed as their `fort_id`, as _venue_pass does."""
    for r in _rows("MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
                   "RETURN p.id ORDER BY p.id LIMIT 1", {"id": structure_id}):
        return r[0]
    return None


def _step_bubble_lanes(structure_id, locations, events, now_abs, timeout_s, label):
    """THE ONE FEET-LANE STEP of a county inn's or a wild place's bubble (the venue
    pass, the wild pass and the idle pulse each had their own copy): take the pump
    gate (bounded by `timeout_s`; busy means the feet wait for the next step, the
    lane gate being a comparison and not a counter), hand the lanes the place's
    parent as their `fort_id` (what holds the Structure: the point of a wild place,
    the POI of a county inn), and say so in the log when it was deferred or the
    lanes threw. `label` prefixes those two lines. Returns whether the gate was
    got."""
    got_it = False
    try:
        from db import idle_engine
        with idle_engine.pump_gate(timeout_s) as got:
            got_it = bool(got)
            if got:
                idle_engine.advance_movement_lanes(
                    _conn, _bubble_parent(structure_id) or structure_id,
                    locations, [], _player_id(), events, now_abs)
            else:
                print(f"{label} feet deferred: the pump is busy")
    except Exception as exc:
        print(f"{label} movement lanes skipped: {exc}")
    return got_it


def pulse_lanes(structure_id, locations, events, timeout_s=0.25):
    """What the idle pulse does in a county inn or a wild place: step the feet
    lanes (searches, tails, leads, poses and walks keep moving while the lord
    stands still) and nothing else. Bounded like every tick's: if the pump is
    in an LLM turn the feet wait for the next pulse (the lane gate is a
    comparison, not a counter). Returns whether the lanes were entered."""
    _date, time_min = _game_clock()
    now_abs = (_date.toordinal() * 1440 + time_min) if _date else 0
    return _step_bubble_lanes(structure_id, locations, events, now_abs,
                              timeout_s, "[pulse] bubble")


def _wild_pass(structure_id, minutes, events, locations, g_date, time_min,
               lanes_timeout_s):
    """THE WILD BUBBLE (Open Country phase 1) — a scene or landmark in open
    country breathes the way a county inn does: BUBBLE_FORT is cleared, the
    feet lanes step (a companion's tail keeps moving; the venue pass's exact
    call), and the place's own people stand at their work by day and in their
    beds by night (open_country.wild_pass). NO pump, no league, no priority
    queue, no npc_scene, no LLM: those assume a Fortification roster and drop
    strangers. Returns (lane_ok, moved)."""
    try:
        from db import drama_engine
        drama_engine.BUBBLE_FORT["id"] = None  # a wild place, not a fort
    except Exception:
        pass
    pid = _player_id()
    now_abs = (g_date.toordinal() * 1440 + time_min) if g_date else 0
    lane_ok = _step_bubble_lanes(structure_id, locations, events, now_abs,
                                 lanes_timeout_s, "[tick] wild")
    moved = 0
    try:
        from db import open_country
        moved = open_country.wild_pass(
            _conn, structure_id, g_date, time_min, locations,
            held=_feet_held(locations=locations, now_abs=now_abs), player_id=pid)
    except Exception as exc:
        print(f"[tick] wild pass skipped: {exc}")
    _lamplighter_pass(minutes, events, locations)
    _non_fort_detection_pass(locations, pid, now_abs, minutes, events)
    try:
        from db import station_jobs as _sj_w
        _sj_w.tick_scope_witchcraft(_conn, structure_id, now_abs, locations=locations, events_out=events)
    except Exception as exc: print(f"[tick] wild witchcraft station skipped: {exc}")
    try:
        from db import station_jobs as _sj_wc
        _sj_wc.tick_scope_construction(_conn, structure_id, now_abs, locations=locations, events_out=events)
        _sj_wc.tick_scope_scriptorium(_conn, structure_id, now_abs, locations=locations, events_out=events)
    except Exception as exc: print(f"[tick] wild construction station skipped: {exc}")
    return lane_ok, moved


_OPEN_AIR_ROOMS = {}   # room id -> is it open-air town ground (Market Ground)? A room's kind never changes.


def _open_air_town_room(room_id):
    """(MKT B5) Is `room_id` open-air town ground (a town's Market Ground)? Memoised per room id:
    move_engine._town_grounds_of reads the graph, and the town night pass asks it for every soul."""
    if not room_id:
        return False
    hit = _OPEN_AIR_ROOMS.get(room_id)
    if hit is None:
        try:
            import move_engine as _me_oa
            hit = bool(_me_oa._town_grounds_of(room_id))
        except Exception as exc:
            print(f"[tick] open-air read skipped for {room_id}: {exc}")
            return False
        _OPEN_AIR_ROOMS[room_id] = hit
    return hit


def _schedule_pass(minutes, events, dispatch_idle=True, *,
                   heavy=True, ambience=True, lanes_timeout_s=None,
                   roster=None, report_lane_gate=False, walk=True,
                   _roster_cache=None, tide=True):
    """One world step over `minutes`, inside the player's bubble.

    The keyword flags exist so world_clock can fire N of these in a row
    without paying N times for the things that only make sense once per
    player action. EVERY DEFAULT REPRODUCES TODAY EXACTLY, so any caller
    that does not pass them is byte-for-byte unchanged.

      heavy    — drama's seed/advance and the mail round. Monotone and
                 self-throttled respectively: run them on the FIRST tick of
                 a loop and every later tick inherits the staging.
      ambience — mechanical chatter and the narrator's line. Once per player
                 action, not once per minute: un-gated, a 4-minute turn would
                 spread up to 16 rumours, and _recent_chats is overwritten on
                 every call so only the last would survive anyway.
      lanes_timeout_s — budget for entering idle_engine's pump lock. None
                 blocks (the deliberate /api/tick). A number means: if the
                 pulse is in there running an LLM turn, skip the feet this
                 tick rather than freeze the player's screen.
      roster   — hoisted by a looping caller so N ticks load it once.

    Returns `moved`, or `(lane_gate_won, moved)` when report_lane_gate.
    """
    def _out(got, moved):
        _sweep_bookings(moved, locations)
        return (got, moved) if report_lane_gate else moved

    def _lift_orphan_bars():
        # Whoever walked out of a room drew the bar they had thrown there
        # (_castle_pass runs this for forts; non-fort bubbles run it here, W4.8).
        try:
            from db import door_state as _ds_pass
            _now_b = (_date.toordinal() * 1440 + time_min) if _date else 0
            _ds_pass.lift_orphan_bars(_conn, locations, _now_b)
        except Exception as exc:
            print(f"[tick] orphan bars skipped: {exc}")

    locations = _get_locations()
    _date, time_min = _game_clock()

    if _date and heavy:
        try: from db import wedding_ceremony as _wc_sp; _wc_sp.auto_settle_due(_conn, _date.toordinal() * 1440 + time_min)
        except ImportError: pass
        except Exception as exc: print(f"[tick] wedding auto-settle skipped: {exc}")

    # THE SUN (vampires epic V1): once a game hour, every vampire the live
    # world has out of doors in daylight — the castle's yards, the streets,
    # the road — and the player wherever they stand, is made Sun-sick. Ahead
    # of the bubble test so a lord on the road is still judged. Cheap on every
    # other stride: `due` is a comparison.
    if _date:
        try:
            from db import vampire_sun
            _sun_now = _date.toordinal() * 1440 + time_min
            if vampire_sun.due(_sun_now):
                try:
                    from db.journey_runtime import travelling_cids
                    _on_road = travelling_cids(_load_journeys(hydrate=False))
                except Exception:
                    _on_road = set()
                vampire_sun.sun_check(_conn, _sun_now, locations=locations,
                                      travelling=_on_road)
        except Exception as exc:
            print(f"[tick] sun check skipped: {exc}")

    # THE TAVERN'S EVENING ENDS wherever the lord is (Living Inn C2/C3): a
    # patron seated by placement goes back where they stood once their keyed
    # leaving minute has passed — on absolute minutes, so a night slept
    # through still ends the evening. Memory only; cheap when nobody is out.
    if _date:
        try:
            from db import venue_life
            if venue_life._PLACED:
                _now_sw = _date.toordinal() * 1440 + time_min
                venue_life.sweep(locations, _now_sw,
                                 held=_feet_held(locations=locations, now_abs=_now_sw))
        except Exception as exc:
            print(f"[tick] tavern sweep skipped: {exc}")

    if _date:
        try:
            from db import render_day
            render_day.on_tick(_conn, _date.toordinal() * 1440 + time_min,
                               locations)
        except Exception as exc:
            print(f"[tick] render day skipped: {exc}")
        # THE HALF-DAY (db/outings.py): servants whose half has begun walk out of the keep to
        # their kin - wherever the lord stands (the map must not keep her at the spit while he
        # is away, and he must not meet her there when he rides home).
        try:
            from db import outings
            outings.on_tick(_conn, _date.toordinal() * 1440 + time_min, locations,
                            minutes=minutes)
        except Exception as exc:
            print(f"[tick] half-day tick skipped: {exc}")
        try:
            from db import keep_errands as _ke_tick
            _ke_tick.on_tick(_conn, _date, (time_min % 1440) / 60.0, locations=locations)
        except Exception as exc:
            print(f"[tick] keep errands tick skipped: {exc}")
        try:
            from db import outings as _out_tr, town_rites as _tr_aw
            _tr_abs = _date.toordinal() * 1440 + time_min
            for _f_tr in _out_tr._forts_in_play(_conn, locations):
                _tr_aw.away_tick(_conn, _f_tr, _tr_abs, locations)
        except Exception as exc:
            print(f"[tick] town rites fort away skipped: {exc}")
        # PUBLIC JUSTICE (Living Towns P6): the stocks, the lash and the dawn's rope are done on
        # a town's green the minute they fall due, wherever the lord stands (the fort bubble's
        # drama pass calls this too; it looks once every few minutes, and only the first call
        # in that span does anything).
        try:
            from db import punishments
            punishments.on_tick(_conn)
        except Exception as exc:
            print(f"[tick] the green's punishments skipped: {exc}")
        # THE MANOR COURTS (Living Towns P8, db/village_life.py): a village court opens at its
        # hour and rises at its close wherever the lord stands (what he does not rule himself
        # the reeve rules at the close).
        try:
            from db import village_life
            village_life.on_tick(_conn, _date.toordinal() * 1440 + time_min, locations)
        except Exception as exc:
            print(f"[tick] the manor courts skipped: {exc}")

        pid = _player_id()
        try:
            from db import affect as _aff_tide
            _tide_now = _date.toordinal() * 1440 + time_min
            _moods_t = getattr(_main_module(), "character_moods", None)
            if (tide or _aff_tide.has_contagion_moods(_moods_t)) and _aff_tide.tide_due(_tide_now, conn=_conn):
                _cids_t = set((locations or {}).keys()) | ({pid} if pid else set())
                _aff_tide.hourly_tide(_conn, _cids_t, _tide_now,
                                      locations=locations, moods=_moods_t)
        except Exception as exc:
            print(f"[tick] hourly tide skipped: {exc}")
    else:
        pid = _player_id()

    settlement = _player_settlement(locations, pid=pid)
    settlement_type = None
    if settlement:
        for _sr in _rows("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": settlement}):
            settlement_type = _sr[0]
            break
    if _roster_cache is not None and (not settlement or settlement_type != "Fortification"):
        _roster_cache.clear()

    # BODIES IN NON-CASTLE BUBBLES (on-foot P2.1a, R-W2 #1): carry_pass scans
    # every fallen body in the world, but its castle caller (idle_engine.pump)
    # runs only in a Fortification bubble. Run it once here whenever the lord's
    # bubble is NOT a Fortification so street bodies are carried/buried too.
    if _date and settlement_type != "Fortification":
        try:
            from db import bodies as _bodies_tick
            # its events are the carry's own records (dicts), never narration: `events` is the
            # tick's narration LINES, and world_clock's de-dup hashes them (servant_errand_probe)
            _bodies_tick.carry_pass(
                _conn, "", _date.toordinal() * 1440 + time_min, locations, [])
        except Exception as exc:
            print(f"[tick] bodies carry_pass failed: {exc}")

    if not settlement:
        # A county inn is under no Settlement, Village or Fortification, so it
        # had no bubble at all and nothing ticked there. It breathes like a
        # town now (C3); anywhere else with no bubble is still left alone.
        _venue = _player_venue(locations, pid=pid)
        if _venue:
            got, moved = _venue_pass(_venue, minutes, events, locations, _date,
                                     time_min, lanes_timeout_s)
            _lift_orphan_bars()
            return _out(got, moved)
        # A wilderness point's scene and the landmarks in open country sit
        # under no settlement either (Open Country phase 1). ASKED AFTER THE
        # VENUE: a county inn sits directly under the County like a mine or a
        # toll house, and only what the place IS (open_country.player_wild)
        # makes it wild — never "an ancestor reaches the County".
        _wild = _player_wild(locations, pid=pid)
        if _wild:
            got, moved = _wild_pass(_wild, minutes, events, locations, _date,
                                    time_min, lanes_timeout_s)
            _lift_orphan_bars()
            return _out(got, moved)
        _loc_nb = locations.get(pid) if pid else None
        if _loc_nb and _date:
            try:
                import travel_api as _ta_nb
                if _loc_nb in (_ta_nb.CAMP_ROOM_ID, _ta_nb.DECK_ROOM_ID):
                    _non_fort_detection_pass(
                        locations, pid, _date.toordinal() * 1440 + time_min,
                        minutes, events)
            except Exception as exc:
                print(f"[tick] camp/deck detection skipped: {exc}")
        return _out(True, 0)

    hour = (time_min // 60) % 24

    # A castle bubble breathes at ROOM level, staff and all.
    for _st in ((settlement_type,) if settlement_type else ()):
        if _st == "Fortification":
            try:
                castle_parley = set(_main_module().active_parley_members or [])
            except Exception:
                castle_parley = set()
            # Drama first: the day loop seeds/advances the world's events
            # (cheap no-op when current), so this hour's movement below
            # already honors any beat staging its participants.
            #
            # NEVER hold idle_engine's pump lock across this call — drama can
            # reach _safe_kill -> death_engine.kill -> idle_engine.forget,
            # which takes _PUMP_LOCK, and holding it here inverts that order.
            # See idle_engine.pump_gate's deadlock law.
            if heavy:
                try:
                    from db import drama_engine
                    drama_engine.BUBBLE_FORT["id"] = settlement
                    drama_engine.on_tick(_conn, settlement, events)
                    pid = _player_id()
                except Exception as exc:
                    print(f"[tick] drama pass skipped: {exc}")
            else:
                try:
                    from db import drama_engine
                    drama_engine.BUBBLE_FORT["id"] = settlement
                except Exception:
                    pass
            if roster is None:
                _rk = (settlement, _date)
                if _roster_cache is not None and _roster_cache.get("key") == _rk:
                    roster = _roster_cache.get("roster")
                if roster is None:
                    try:
                        from db import drama_engine
                        roster = drama_engine._load_roster(_conn, settlement)
                        if _roster_cache is not None:
                            _roster_cache["key"] = _rk
                            _roster_cache["roster"] = roster
                    except Exception:
                        pass
            try:
                from db import needs
                from db import drama_engine as _de_needs
                # The pass wants the ABSOLUTE game minute (its anchors and the
                # last_meal_min stamp are absolute); `time_min` here is the
                # minute of the day. The first live smoke skipped every tick
                # on "ordinal must be >= 1" for exactly this reason.
                needs.schedule_pass(_conn, settlement, roster,
                                    _de_needs.abs_of(_date, time_min), minutes)
            except Exception as e:
                print(f"[tick] needs pass skipped: {e}")
            moved = _castle_pass(
                settlement, hour, str(_date), locations, castle_parley,
                events, random.Random(time_min * 7919), walk=walk)
            try:
                import uuid as _u_h  # MIRROR: estate.hamlet_place_id (no eager numpy/shapely import)
                _hp = "loc_" + str(_u_h.uuid5(_u_h.NAMESPACE_URL, f"sovereign:hamlet:{settlement}"))
                if _date:
                    from db import keep_errands as _ke_hm, town_rites as _tr_hm
                    _ke_hm.town_tick(_conn, _hp, _date, (time_min % 1440) / 60.0, locations=locations)
                    _tr_hm.away_tick(_conn, _hp, _date.toordinal() * 1440 + time_min, locations)
                if _hp in locations.values():
                    moved += _street_home_sweep(_hp, locations, set(), (_date.toordinal() * 1440 + time_min) if _date else 0)
            except Exception as exc:
                print(f"[tick] hamlet sweep skipped: {exc}")
            # The post: every couple of game hours a courier (or deputy)
            # walks the fort's mail round (letters epic M1).
            if heavy:
                try:
                    from db import post_engine
                    post_engine.on_tick(_conn, settlement, locations, events)
                except Exception as exc:
                    print(f"[tick] post round skipped: {exc}")
            # A captive's answer to being taken as concubine, back from the
            # background slot (realm statecraft 2.4): regard moves, and her
            # line is heard only when the lord stands in her room.
            try:
                from db import dungeon_voice
                dungeon_voice.drain(_conn, locations, events)
            except Exception as exc:
                print(f"[tick] concubine reaction drain skipped: {exc}")
            # After movement: the mundane metabolism (chats that really
            # happen, spreading rumors hand to hand), the caught-lord check,
            # and one narrator line — all mechanical, all canned-capable.
            lane_ok = True
            try:
                from db import drama_engine
                now_minute = (_date.toordinal() * 1440 + time_min) if _date else 0
                if roster is None:
                    roster = drama_engine._load_roster(_conn, settlement)
                # A servant on her half-day is anchored here but is not IN the keep: she does
                # not gossip, get sneaked past, or take idle turns in the rooms she has left.
                _keep_roster = roster
                try:
                    from db import outings as _outings_r
                    _gone = set(_outings_r.away_now_cids(_conn, settlement))
                    if _date:
                        _hf_r = (time_min % 1440) / 60.0
                        from db import keep_errands as _ke_r, town_rites as _tr_r
                        _gone |= _ke_r.away_cids(_conn, settlement, _date, _hf_r)
                        _gone |= _tr_r.away_cids(_conn, settlement, _date, _hf_r)
                    if _gone and roster:
                        _keep_roster = [m for m in roster if m.get("cid") not in _gone]
                except Exception:
                    _keep_roster = roster
                if ambience:
                    drama_engine.mechanical_chats(
                        _conn, settlement, locations, _keep_roster, now_minute)
                player_id = pid
                if player_id:
                    drama_engine.check_caught_lord(
                        _conn, settlement, locations, roster, player_id,
                        now_minute)
                    # The senses pass: every live sneaker against every pair
                    # of eyes and ears in the bubble, on keyed dice. Safe to
                    # repeat per minute: the roll keys on a 15-minute bucket,
                    # so twelve one-minute calls verdict exactly as one
                    # twelve-minute call did.
                    from db import sneak_state
                    sneak_state.detection_pass(
                        _conn, settlement, locations, _keep_roster, player_id,
                        now_minute, minutes, events)
                    # The actor loop: someone decides what to DO with their
                    # hour. Reasoning rides the background slot; the world
                    # mutates here, on the tick.
                    from db import idle_engine
                    with idle_engine.pump_gate(lanes_timeout_s) as got:
                        lane_ok = got
                        if got:
                            idle_engine.pump(
                                _conn, settlement, locations, _keep_roster,
                                player_id, events, _ai_client,
                                dispatch=dispatch_idle)
                        else:
                            print("[tick] feet deferred: the pump is busy")
                # NO DIRECTOR LINE. "Word about the keep: ..." was the gossip
                # engine speaking straight at the player, and the user's rule
                # (2026-09-03) is that there are no notifications: what happens
                # should reach him through souls and errands, not a narrator.
                # The rumour plumbing still records real events for the rebuild
                # that will one day surface them properly.
            except Exception as exc:
                print(f"[tick] drama ambience skipped: {exc}")
            _lamplighter_pass(minutes, events, locations)
            return _out(lane_ok, moved)
        break

    try:
        from db import drama_engine
        drama_engine.BUBBLE_FORT["id"] = None  # a town bubble, not a fort
    except Exception:
        pass

    # Movement lanes still run in a town bubble (walk-and-talk S7): a tail,
    # a hunt or a lead armed on these streets used to freeze the moment the
    # player left a fort — the full pump breathes only in castle bubbles.
    # No league, no LLM, no sightings: just the feet.
    lane_ok = True
    try:
        from db import idle_engine
        _lane_pid = None
        for r in _rows(
                "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id"):
            _lane_pid = r[0]
            break
        _lane_now = (_date.toordinal() * 1440 + time_min) if _date else 0
        with idle_engine.pump_gate(lanes_timeout_s) as got:
            lane_ok = got
            if got:
                # The town's own roster, as the idle pulse hands its lanes (on-foot
                # S4.3): with [] a seeker on a clock step found nobody to ask and
                # caught no skulker on entry.
                _lane_roster = []
                try:
                    from db import drama_engine as _de_lr
                    if _lane_pid:
                        _lane_roster = _de_lr._load_settlement_roster(
                            _conn, settlement, locations, _lane_pid,
                            extra=idle_engine.town_engaged_ids(settlement))
                except Exception as _lr_exc:
                    print(f"[tick] town roster unread: {_lr_exc}")
                idle_engine.advance_movement_lanes(
                    _conn, settlement, locations, _lane_roster, _lane_pid, events,
                    _lane_now)
                # (on-foot P3.6, R-W3 #8) Street detection in a town bubble,
                # under the same gate as the lanes, inside lord_scope(cold=False)
                # (never runs a cold /life). Observers from glance_roster
                # (includes placeholder watchmen within SEEN_M) unioned with
                # _lane_roster (which excludes placeholders and caps at 16).
                if _lane_pid and _lane_now:
                    try:
                        from db import earshot as _es_td
                        from db import sneak_state as _ss_td
                        with _es_td.lord_scope(cold=False):
                            _sneaks_td = _ss_td.sneaking_now(_conn, settlement)
                            _det_roster = list(_lane_roster)
                            if _sneaks_td:
                                import math as _math_td
                                import move_engine as _me_td
                                _seen_cids = {m["cid"] for m in _det_roster}
                                _indoor_sn = set()
                                _street_obs_locs = {}
                                _td_lord_pose = None
                                _td_pose_loaded = False
                                _td_spots = {}
                                _td_links = {}
                                for _sc in _sneaks_td:
                                    _sloc = locations.get(_sc)
                                    if not _sloc:
                                        continue
                                    _sc_id = _es_td.scene_of(_conn, _sloc)
                                    if _sc_id is None:
                                        _indoor_sn.add(_sloc)
                                        continue
                                    if _sc_id not in _td_spots:
                                        _td_spots[_sc_id] = _es_td.fresh_spots(_sc_id, _lane_now)
                                    _sp_map = _td_spots[_sc_id]
                                    if not _sp_map:
                                        continue
                                    if _sc == _lane_pid:
                                        if not _td_pose_loaded:
                                            from db.pose_store import get_pose as _gp_td
                                            _td_lord_pose = _gp_td(_conn, _lane_pid) or {}
                                            _td_pose_loaded = True
                                        _sxz = _ss_td._lord_street_xz(_td_lord_pose, _sc_id)
                                    else:
                                        _spt = _sp_map.get(_sc)
                                        _sxz = (float(_spt[0]), float(_spt[1])) if _spt is not None else None
                                    if _sxz is None:
                                        continue
                                    if _sc_id not in _td_links:
                                        _td_links[_sc_id] = _me_td.castle_link(_sc_id)
                                    _slk = _td_links[_sc_id]
                                    for _oc, _opt in _sp_map.items():
                                        if not _oc or _oc == _lane_pid or _oc in _seen_cids:
                                            continue
                                        _oloc = locations.get(_oc)
                                        if not (_oloc == _sloc or _es_td.on_scene(_oloc, _sc_id, link=_slk)):
                                            continue
                                        if _math_td.hypot(float(_opt[0]) - _sxz[0],
                                                          float(_opt[1]) - _sxz[1]) <= _es_td.SEEN_M:
                                            _street_obs_locs[_oc] = _oloc
                                if _street_obs_locs:
                                    for _gm in _ss_td._members_in_rooms(
                                            _conn, _street_obs_locs, set(_street_obs_locs.values())):
                                        if _gm["cid"] not in _seen_cids:
                                            _det_roster.append(_gm)
                                            _seen_cids.add(_gm["cid"])
                                if _indoor_sn:
                                    for _im in _ss_td._members_in_rooms(
                                            _conn, locations, _indoor_sn):
                                        if _im["cid"] not in _seen_cids:
                                            _det_roster.append(_im)
                                            _seen_cids.add(_im["cid"])
                            _ss_td.detection_pass(
                                _conn, settlement, locations, _det_roster,
                                _lane_pid, _lane_now, minutes, events)
                    except Exception as _td_exc:
                        print(f"[tick] town detection pass skipped: {_td_exc}")
                if walk:    # the page shadows him here too (the castle pass's twin, S4.5)
                    try:
                        from db import valet_engine as _ve_ab
                        _ve_ab.shadow_abroad(_conn, locations, _lane_now)
                    except Exception as _sa_exc:
                        print(f"[tick] valet shadow abroad skipped: {_sa_exc}")
            else:
                print("[tick] town feet deferred: the pump is busy")
    except Exception as exc:
        print(f"[tick] town movement lanes skipped: {exc}")

    # THE TOWN'S BODY HOURS (Living Towns WP-N2): the lord's company and the
    # live townsfolk eat and sleep on the CLOCK, not the pulse (a Wait across
    # noon feeds them; the dawn credits the night). The castle's twin is the
    # needs.schedule_pass call in the Fortification branch above. Before the
    # `if not residents` return below: a town of placeholders still has a lord
    # with a company to feed.
    if _date:
        try:
            from db import needs
            from db import drama_engine as _de_tneeds
            _t_now = _de_tneeds.abs_of(_date, time_min)
            needs.town_pass(_conn, settlement, _t_now, minutes, locations=locations)
            from db import station_jobs as _sj_tn
            _sj_tn.tick_scope_witchcraft(_conn, settlement, _t_now, locations=locations, events_out=events)
            try:
                _sj_tn.tick_scope_construction(_conn, settlement, _t_now, locations=locations, events_out=events)
                _sj_tn.tick_scope_scriptorium(_conn, settlement, _t_now, locations=locations, events_out=events)
            except Exception as _ce_tn: print(f"[tick] town construction station skipped: {_ce_tn}")
        except Exception as e:
            print(f"[tick] town needs pass skipped: {e}")

    # THE HALF-DAY'S TOWN SIDE (db/outings.py): the keep's servants on their half-day stand in
    # their kin's houses of THIS town, thin or written (before the `if not residents` return: a
    # town of placeholders still has visitors). The `residents` list and rng below are untouched.
    if _date:
        try:
            from db import outings
            outings.town_tick(_conn, settlement,
                              _date.toordinal() * 1440 + time_min, locations)
        except Exception as e:
            print(f"[tick] half-day town side skipped: {e}")
        # THE TOWN'S RITES (db/town_rites.py): a wedding, baptism or funeral of the town stands its
        # cast in the church at the hour and sends them off after; the lord in the church attends.
        try:
            from db import town_rites
            town_rites.town_tick(_conn, settlement,
                                 _date.toordinal() * 1440 + time_min, locations, minutes)
            town_rites.away_tick(_conn, settlement,
                                 _date.toordinal() * 1440 + time_min, locations)
        except Exception as e:
            print(f"[tick] town rites side skipped: {e}")
        try:
            from db import keep_errands as _ke_tt
            _ke_tt.town_tick(_conn, settlement, _date, (time_min % 1440) / 60.0,
                             locations=locations)
        except Exception as e:
            print(f"[tick] keep errands town side skipped: {e}")

    # Materialized residents of the bubble, their homes and bedrooms.
    residents = list(
        _rows(
            """
            MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure' AND coalesce(c.is_placeholder, false) = false
            OPTIONAL MATCH (c)-[:SLEEPS_AT]->(bed:LocationNode)
            RETURN c.id, c.name, b.id, bed.id
            """,
            {"sid": settlement},
        )
    )
    # THE STREET GOES HOME (Living Towns WP-C). The loop below owns only the
    # SHEETED residents; the thin townsfolk move_engine.seed_street stands on
    # the settlement node were never taken back, so a street seeded at noon
    # was still there at midnight. Before the early return: a town of
    # placeholders is exactly the town that needs it.
    _street_home_sweep(settlement, locations, {r[0] for r in residents},
                       (_date.toordinal() * 1440 + time_min) if _date else 0)
    if not residents:
        # No sheeted resident is no empty tavern: a town of placeholders still
        # drinks (Living Inn C2). Its patrons are seated before the return.
        _ext = _tavern_extras(_town_tonight(settlement, _date, time_min)[1],
                              set(), locations, _date, time_min, settlement=settlement)
        _lift_orphan_bars()
        _lamplighter_pass(minutes, events, locations)
        return _out(lane_ok, _ext)

    from db.ages import is_infant
    from db.memory_gen import _age_on
    town_infants = set()
    t_ids = [cid for cid, _cn, _hs, _br in residents]
    if t_ids and _date:
        for r_cid, dob in _rows(
                "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob",
                {"ids": t_ids}):
            if is_infant(_age_on(dob, _date)):
                town_infants.add(r_cid)

    # TONIGHT'S CUSTOM (Living Inn C2). The old query here was a bare LIMIT 1
    # over ANY room of ANY structure named Tavern or Inn — a kitchen, a loft,
    # whichever Kuzu returned first — and every resident then re-rolled 35%
    # on every tick. Now: the town's own drinking houses (venue_life, each
    # one's room named exactly 'Taproom', ordered by id) and ONE keyed habit
    # per soul per evening (venue_life.tavern_habit), each goer's house keyed
    # per day when the town keeps several. `town_taverns` stands where
    # `tavern_room` stood in the evening test below, so the old sampling draw
    # is taken on exactly the evenings it always was.
    town_taverns, tonight = _town_tonight(settlement, _date, time_min)
    from db import venue_life as _vl_pass
    _evening_opens = _vl_pass.evening_arrival_bounds(_date)[0]     # before it, a seat is the NOON table's

    # Whoever stands in the player's parley is spoken for — the tick must
    # not shuffle your interlocutor out from under the conversation.
    try:
        in_parley = set(_main_module().active_parley_members or [])
    except Exception:
        in_parley = set()
    try:
        from db.journey_runtime import travelling_cids
        away = travelling_cids(_load_journeys(hydrate=False))
    except Exception:
        away = set()
    try:
        from db import render_day
        away = set(away) | render_day.away_cids(_conn)
    except Exception:
        pass
    # ...and the cast of a rite of this town, in the church for the hour (db/town_rites.py)
    try:
        if _date:
            from db import town_rites as _tr_loop
            away = set(away) | _tr_loop.cast_in_window(
                _conn, settlement, _date.toordinal() * 1440 + time_min)
            away = set(away) | _tr_loop.away_cids(
                _conn, settlement, _date, (time_min % 1440) / 60.0)
            from db import keep_errands as _ke_loop
            away = set(away) | _ke_loop.away_cids(
                _conn, settlement, _date, (time_min % 1440) / 60.0)
    except Exception:
        pass

    try:
        from db import idle_engine
        searching = idle_engine.active_searchers() \
            | idle_engine.active_followers() \
            | idle_engine.active_leaders() \
            | idle_engine.active_posers() \
            | idle_engine.walking_cids()
    except Exception:
        searching = set()
    # An errand-engaged soul's feet belong to the errand — INCLUDING the
    # summon-stage wait, where no search/follow note exists. Without this
    # the valet shadow/rota reclaimed a waiting page, so the summoned
    # soul's follow armed cold and died ("she said 'I will go at once'
    # and never came", live play).
    try:
        from db import errand_engine
        searching |= errand_engine.active_actor_cids()
    except Exception:
        pass
    # The rest of the bug class (audit 2026-07-20): background-scene
    # talkers, summons-deciders, door-held and approach-staged seekers —
    # all held without a search/follow note, all invisible to this pass
    # until now. idle_engine.spoken_for_cids() is their one voice.
    try:
        searching |= idle_engine.spoken_for_cids()
    except Exception:
        pass
    # A RESIDENT WHO WALKED TO A VENUE stays there for what she went for
    # (review FIXES-1 F1.2): the bowl, the cup, the hour abed - until her
    # idle note's next_after passes (idle_engine.venue_held). This pass
    # re-placed her the minute after she sat down at the board.
    try:
        from db import drama_engine as _de_vh
        searching |= idle_engine.venue_held(locations, _de_vh.now_abs(_conn),
                                            town=settlement)
    except Exception as exc:
        print(f"[tick] venue holds skipped: {exc}")

    moved = 0
    rng = random.Random(time_min * 7919 + len(residents))
    # The household's night for the DATE (room lighting epic), hour-keyed like
    # the castle day. Computed once, outside the resident loop. An evening
    # hour the season keeps awake (a midsummer 21:00) reads as the 20:00
    # evening — the tavern hour — never as the working day.
    import world_clock
    town_night = world_clock.household_night_hour(_date, hour)
    evening_hour = 20 if (hour >= 21 and not town_night) else hour
    _stage = None
    if walk:
        try:
            from db import idle_engine as _ie_stage
            _stage = _ie_stage.stage_structure(_conn, locations)
        except Exception as exc:
            print(f"[tick] stage structure skipped: {exc}")
    try:
        from db import drama_engine as _de_ov
        drama = _de_ov.live_overrides(_conn, settlement)
    except Exception:
        drama = {}
    try:
        from db import drama_engine as _de_now
        _now_abs = _de_now.now_abs(_conn)
    except Exception:
        _now_abs = (_date.toordinal() * 1440 + time_min) if _date else 0
    # BATCH FIRST (Living Inn C2): every resident's home rooms in ONE query,
    # grouped by structure (the db/bulk_reads pattern), not one MATCH per
    # resident inside the loop. THE ORDER IS THE OLD ONE: the per-structure
    # query returned a house's rooms in node-offset order, and the hoisted
    # IN-query does NOT (it came back reversed on the testbed, 111 of 112
    # houses) — so each house's rooms are sorted by offset(id(rm)) here, and
    # the rng.choice below picks the same room it always did
    # (venue_life_probe T2 compares the two lists on a real world).
    home_rooms_of = {}
    _home_ids = sorted({hs for _c, _n, hs, _b in residents if hs})
    if _home_ids:
        _by_b = {}
        for _b_id, _rm_id, _rm_off in _rows(
                "MATCH (b:LocationNode)-[:CONTAINS]->(rm:LocationNode) "
                "WHERE b.id IN $bids AND rm.type = 'Room' "
                "RETURN b.id, rm.id, offset(id(rm))",
                {"bids": _home_ids}):
            _by_b.setdefault(_b_id, []).append((_rm_off, _rm_id))
        for _b_id, _lst in _by_b.items():
            home_rooms_of[_b_id] = [rid for _o, rid in sorted(_lst)]
    try:
        _town_waiters = idle_engine.active_waiters()
    except Exception as exc:
        print(f"[tick] queue waiters skipped: {exc}")
        _town_waiters = set()
    # THE TOWN'S HEAD KEEPS HIS DAY OUT OF DOORS (Living Towns, 2026-11-10). A
    # written resident potters at home all day here, whatever his schedule
    # says; so the reeve, once written, could never be met in the street or
    # the hall where schedule_model puts him. Found by the HEADS edge (the one
    # store of the office), never by a role word. One query a pass.
    _town_heads = set()
    try:
        for _h_row in _rows(
                "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $sid}) "
                "RETURN c.id ORDER BY c.id", {"sid": settlement}):
            _town_heads.add(_h_row[0])
    except Exception:
        _town_heads = set()   # a world whose HEADS table is not made yet
    # Written commuters (WORKS_AT -> distinct workplace Structure): one bulk read.
    _commuters = {}
    _wp_rooms_of = {}
    try:
        from db import workplace as _wp_tick
    except ImportError:
        _wp_tick = None
    if _wp_tick is not None and t_ids:
        _commuters = _wp_tick.bulk_workplaces(_conn, t_ids) or {}
        _wp_sids = sorted({w for w in _commuters.values() if w and w not in home_rooms_of})
        if _wp_sids:
            for _wb, _wrm in _rows(
                    "MATCH (b:LocationNode)-[:CONTAINS]->(rm:LocationNode) "
                    "WHERE b.id IN $bids AND rm.type = 'Room' RETURN b.id, rm.id ORDER BY rm.id",
                    {"bids": _wp_sids}):
                _wp_rooms_of.setdefault(_wb, set()).add(_wrm)

    # No faith holds its day today (a Tuesday, a Wednesday): nobody's schedule is the office, so
    # the pass never asks for it.
    try:
        from db import holy_day as _hd_pass
        _office_possible = bool(_date) and _hd_pass.any_day_on(_date)
    except Exception:
        _office_possible = False

    # EACH WRITTEN RESIDENT'S SCHEDULE IS RESOLVED AT MOST ONCE A PASS (WP-H review): the street
    # rule, the head's day and the holy office each used to call resolve_schedule on their own
    # (two or three times a soul a tick). One bulk context for the pass's residents, built on the
    # first ask (town_crowd_probe C3 proves its answers equal the point reads'), and one memo.
    _pass_ctx = [None, False]      # [ctx, tried]
    _sched_memo = {}

    def _sched_of(cid):
        if cid in _sched_memo:
            return _sched_memo[cid]
        from db.schedule_model import resolve_schedule as _rs_pass
        if not _pass_ctx[1]:
            _pass_ctx[1] = True
            try:
                from db import street_crowd as _sc_pass
                _pass_ctx[0] = _sc_pass.street_ctx(_conn, settlement, [r[0] for r in residents])
            except Exception as _exc_ctx:
                print(f"[tick] schedule bulk context unread ({_exc_ctx}); point reads")
        got = (_rs_pass(_conn, cid, ctx=_pass_ctx[0]) if _pass_ctx[0] is not None
               else _rs_pass(_conn, cid)) or {}
        _sched_memo[cid] = got
        return got

    def _head_day_place(cid, home_structure):
        """Where the town's head stands by his schedule when that is NOT his
        own house: the street (the settlement node) or the entrance room of
        the hall. None when his schedule has him at home (or cannot be read)."""
        try:
            import move_engine   # not a module-level name in this file
            _hn = (_sched_of(cid).get("node") or {})
            if _hn.get("id") == settlement:
                return settlement
            if _hn.get("type") == "Structure" and _hn.get("id") != home_structure:
                return move_engine.entrance_room_of(_hn["id"])
        except Exception as _exc_head:
            print(f"[tick] town head's day skipped for {cid}: {_exc_head}")
        return None

    def _commuter_work_room(cid, home_structure, current):
        """Workplace room for a written commuter whose schedule puts her at her
        WORKS_AT Structure right now ('keep' if already inside its rooms)."""
        _wp_id = _commuters.get(cid)
        if not _wp_id or _wp_id == home_structure or cid in drama:
            return None
        try:
            import move_engine
            _wn = (_sched_of(cid).get("node") or {})
            if _wn.get("type") != "Structure" or _wn.get("id") != _wp_id:
                return None
            _wrooms = _wp_rooms_of.get(_wp_id) or set(home_rooms_of.get(_wp_id) or ())
            if current and current in _wrooms:
                return "keep"
            _room = move_engine.entrance_room_of(_wp_id) or _wp_id
            from db import door_locks
            if door_locks.sealed_against(_conn, cid, _room, _now_abs, locations):
                return None
            return _room
        except Exception as _exc_wp:
            print(f"[tick] commuter day skipped for {cid}: {_exc_wp}")
        return None

    def _office_room(cid, home_structure):
        """THE HOLY OFFICE (Living Towns WP-H H2). The entrance room of her house of worship
        when her schedule is holy_day.ACT_OFFICE and its house is not her own: a written
        townsman stands inside for the hour, so the lord who follows the folk in finds
        them there. None otherwise, AND None when that door is sealed against her (the
        SETTLE rule below: never stand a soul behind wood or iron); the existing rules
        take her then. The town's head never reaches here (his day is _head_day_place's)."""
        try:
            import move_engine   # not a module-level name in this file
            from db import holy_day as _hd_mod
            _sc = _sched_of(cid)
            _on = _sc.get("node") or {}
            if (_sc.get("activity") != _hd_mod.ACT_OFFICE or _on.get("type") != "Structure"
                    or _on.get("id") == home_structure):
                return None
            # a soul the law holds (the schedule already leaves her out of the office: this is
            # the pass's own say, from the same context) is never walked to church
            if (_pass_ctx[0].confined_of(cid) if _pass_ctx[0] is not None
                    else cid in _hd_mod.confined_among(_conn, [cid])):
                return None
            _room = move_engine.entrance_room_of(_on["id"])
            if not _room:
                return None
            from db import door_locks
            if door_locks.sealed_against(_conn, cid, _room, _now_abs, locations):
                return None
            return _room
        except Exception as _exc_office:
            print(f"[tick] holy office skipped for {cid}: {_exc_office}")
        return None

    for cid, cname, home_structure, bed_room in residents:
        if cid in in_parley or cid in away or cid in searching or cid in town_infants:
            continue  # mid-hunt/tail: the search/follow pass owns their feet
        # Home rooms for daytime pottering
        home_rooms = home_rooms_of.get(home_structure) or []
        if not home_rooms:
            continue

        current = locations.get(cid)
        target = None
        why = False
        # Their seat tonight, if this minute is inside their keyed span. A
        # dict lookup: no draw, so the rng sequence below is the old one.
        _cup = tonight.get(cid)
        seat = _cup["taproom"] if _cup and _cup["arrive"] <= time_min < _cup["leave"] else None
        # THE NOON CUSTOM FOLLOWS THE SCHEDULE (review 2026-11-12, both reviewers): a written
        # soul sits at the noon table only where her own schedule says the tavern (the
        # resolve_schedule noon cup, the one answer the street seeding, the room roster and
        # presence read) - never the town's head on his bench, nor a soul whose post of the day
        # (a rite, the stocks, the manor court, the square, the guild bench) holds her. The
        # evening keeps its old reading. A dict lookup and the pass's one memoised schedule.
        _noon_seat = False
        if seat and time_min < _evening_opens:
            if (_sched_of(cid).get("node") or {}).get("id") == _cup.get("venue"):
                _noon_seat = True
            else:
                seat = None
        # THE HOLY OFFICE comes FIRST (WP-H H2, review 2026-11-10): a written townsman whose
        # faith's office is on stands in its house's entrance room for the hour, AHEAD of the
        # night's seat and bed (the Sisters' rite is 21:00 and the pass is `town_night` then) and
        # of an evening seat the rota rolled (the Norse rite is 17:00). Never the town's head
        # (his day is _head_day_place's) and never a soul a beat has staged (`drama`): she is
        # left to the old branches. The office is a TARGET, not a teleport: it goes through the
        # exit block below, so a walk, the door law and a held soul are all that block's.
        # THE OLD DRAWS ARE KEPT, for every later resident's sake: the evening branch's sampling
        # draw, the throwaway pottering draw of a soul out of her house, and the closing draw
        # of the move the old pass would have made (taken below when she is already there).
        _office_at = None
        if _office_possible and cid not in _town_heads and cid not in drama:
            _office_at = _office_room(cid, home_structure)
        _stay_owed = False
        if _office_at:
            if not town_night:
                if 17 <= evening_hour < 21 and town_taverns:
                    rng.random()
                if current not in home_rooms:
                    rng.choice(home_rooms)
                    _stay_owed = True
            target = _office_at
            why = True
        elif town_night:
            # A patron whose span runs past the household's bedtime stays
            # till they leave (a Drunkard to 23:30) — and is not abed.
            # Never send a sleeping soul onto an open-air town plaza (Market Ground).
            _bed_t = bed_room if (bed_room and not _open_air_town_room(bed_room)) else None
            _in_home = next((r for r in home_rooms if not _open_air_town_room(r)), None)
            target = seat or _bed_t or _in_home or home_structure
            why = True
        elif 17 <= evening_hour < 21 and town_taverns:
            # THE OLD SAMPLING DRAW. `rng.random() < 0.35` stood here; the
            # draw is still taken, so the home-room rng.choice and every
            # seeded probe see the same sequence. Whether they go is the
            # keyed habit's answer now, and it does not change tick to tick.
            rng.random()
            if cid in _town_heads and evening_hour < 19:
                # (review 2026-11-10) 17:00 to 19:00 the head walks the bounds
                # (schedule_model's reeve branch, which also bars his cup
                # before 19:00); this branch sent him home or to the tavern.
                _head_at = _head_day_place(cid, home_structure)
                if _head_at:
                    if current != _head_at:
                        locations[cid] = _head_at
                    continue
                seat = None
            if seat:
                target = seat
                why = True
            elif _head_day_place(cid, home_structure) == settlement:
                # HER EVENING IS IN THE STREET TOO (2026-11-10, the townsman's day). The rule
                # below ("any written resident whose day is in the street stays in it") stood
                # only in the day branch, so from 17:00 a written resident on a late errand or
                # taking the evening air was pulled home while the thin folk about her stayed.
                # The pottering draw the old pass took for a soul out of her house is taken and
                # thrown away (the town's head takes none), so every later draw is the same.
                if cid not in _town_heads and current not in home_rooms:
                    rng.choice(home_rooms)
                if current != settlement:
                    locations[cid] = settlement
                continue
            elif _commuters.get(cid) and (_wp_at := _commuter_work_room(cid, home_structure, current)):
                if cid not in _town_heads and current not in home_rooms:
                    rng.choice(home_rooms)
                if _wp_at != "keep" and current != _wp_at:
                    locations[cid] = _wp_at
                continue
            elif current not in home_rooms:
                target = rng.choice(home_rooms)
                why = True
        else:
            if cid in _town_heads and not seat:
                # By day the head is where his schedule says: the street
                # (the settlement node), or the hall's entrance room. No rng
                # draw is taken for him, so every other resident's draws are
                # the old ones. At home by his schedule: the pottering below.
                _head_at = _head_day_place(cid, home_structure)
                if _head_at:
                    if current != _head_at:
                        locations[cid] = _head_at
                    continue
            elif not seat:
                _wp_at = _commuter_work_room(cid, home_structure, current) if _commuters.get(cid) else None
                if _wp_at:
                    if current not in home_rooms:
                        rng.choice(home_rooms)
                    if _wp_at != "keep" and current != _wp_at:
                        locations[cid] = _wp_at
                    continue
                # ANY WRITTEN RESIDENT WHOSE DAY IS IN THE STREET STAYS IN IT
                # (Living Towns, 2026-11-10). This pass pulled every written
                # resident home on each tick, so a seller the lord hailed at
                # her stall (the hail writes her) walked off home at the next
                # tick, and no written townsman was ever met out of doors.
                # Only the street (her schedule's node is the town itself):
                # another building is still the head's alone. The pottering
                # draw the old pass took for a soul out of her house is taken
                # and thrown away, so every later resident's draws are the same.
                if _head_day_place(cid, home_structure) == settlement:
                    if current not in home_rooms:
                        rng.choice(home_rooms)
                    if current != settlement:
                        locations[cid] = settlement
                    continue
            if current not in home_rooms:
                target = rng.choice(home_rooms)
                why = True
            if seat:
                # A tavernless village's patron of a county inn: the pottering
                # draw above is still taken (the old decision's draws, all of
                # them), and the evening wins.
                target = seat
                why = True
                if _noon_seat and current in home_rooms:
                    # the old pass moved nobody from her own house at noon and drew nothing for
                    # her: no closing draw, so every later resident's draws are the old ones
                    why = False

        if (target and current != target and cid in _town_waiters
                and not town_night and drama.get(cid, current) == current):
            # A waiter for the keep's scene (the scene queue) is left where
            # she is against the rota's ROUTINE drift by day. Gated AFTER
            # every draw above, and the closing draw is taken here too, so
            # the seeded sequence is exactly the old one. Night and the
            # story still move her (below), and the wait ends with the move.
            if why:
                rng.random()
            continue
        if target and current != target:
            if walk and cid not in drama:
                # THE ONE DOOR (idle_engine.send_to): a walk inside the
                # player's structure, a placement elsewhere. Drama-staged
                # souls keep PLACEMENT (R5: a beat has no walking lead time).
                from db import idle_engine as _ie_send
                _res = _ie_send.send_to(
                    _conn, settlement, cid, cname, target, "", locations,
                    _now_abs, why="town_rota", stage=_stage)
                if _res == "placed":
                    moved += 1
                elif _res == "held":
                    target = None
                if cid in _town_waiters and _res in ("walk", "placed"):
                    idle_engine.cancel_pending(cid, "the town moved her")
            else:
                # SETTLE. Never stand a soul behind wood or iron.
                try:
                    from db import door_locks
                    _sealed = (target != settlement and door_locks.sealed_against(
                        _conn, cid, target, _now_abs, locations))
                except Exception as exc:
                    print(f"[tick] sealed check skipped for {cid}: {exc}")
                    _sealed = False
                if _sealed:
                    _cur_s = locations.get(cid)

                    def _open_to(r):
                        return not door_locks.sealed_against(
                            _conn, cid, r, _now_abs, locations)
                    print(f"[tick] {cname} kept out of {target}: sealed")
                    if _cur_s in home_rooms:
                        target = None
                    elif bed_room and bed_room != target and _open_to(bed_room):
                        target = bed_room
                    else:
                        spare = [r for r in home_rooms if r != target and _open_to(r)]
                        target = spare[0] if spare else None
                if target and locations.get(cid) != target:
                    locations[cid] = target
                    moved += 1
                    if cid in _town_waiters:
                        idle_engine.cancel_pending(cid, "the town moved her")
            # NO NARRATION (2026-09-23): who goes to bed or to the tavern out
            # of the lord's sight is nothing he knows. The old sampling draw
            # is still taken, so this pass's rng sequence — and every seeded
            # probe — is unchanged.
            if why:
                rng.random()
        elif _stay_owed:
            # Already in her house of worship: the old pass, a soul out of her house, picked a
            # room to send her home to and took the closing draw of that move. Taken here too,
            # so every later resident's draws are the old ones.
            rng.random()

    # Town infants: commoner mothers carry their babe visibly by day across
    # house/street/church and lay them in their home cradle at night (after
    # the resident loop so its rng sequence is untouched).
    if town_infants:
        try:
            from db import infant_care as _ic_tp
            _res_beds_t = {cid: br for cid, _n, _hs, br in residents}
            _res_homes_t = {cid: hs for cid, _n, hs, _br in residents}
            _car_t = _ic_tp.all_carried(_conn)
            _busy_t = set(_car_t.values())
            _ploc_t = locations.get(_lane_pid) if _lane_pid else None
            _taverns_t = set(town_taverns or ())
            for _iid in sorted(town_infants):
                _car = _car_t.get(_iid)
                _bed = _res_beds_t.get(_iid)
                _hrooms = home_rooms_of.get(_res_homes_t.get(_iid)) or []
                if _car:
                    _cloc = locations.get(_car)
                    if _cloc:
                        locations[_iid] = _cloc
                    if town_night and _car not in in_parley and _car != _lane_pid:
                        if _bed and (_cloc == _bed or _cloc in _hrooms):
                            if _ic_tp.lay_down(_conn, _car, _iid, _bed).get("ok"):
                                locations[_iid] = _bed
                    continue
                _mom = _ic_tp.mother_of(_conn, _iid)
                _mloc = locations.get(_mom) if _mom else None
                _iloc = locations.get(_iid)
                if (not town_night and _mom and _mom not in _busy_t
                        and _mom not in away and _mom not in in_parley
                        and _mloc and _mloc not in _taverns_t
                        and (_iloc == _mloc or _iloc != _ploc_t)):
                    if _ic_tp.pick_up(_conn, _mom, _iid, room_id=None).get("ok"):
                        _busy_t.add(_mom)
                        locations[_iid] = _mloc
                        moved += 1
                        continue
                _home_fb = _bed or (_hrooms[0] if _hrooms else None)
                if _home_fb and _iloc != _home_fb and _iloc != _ploc_t:
                    locations[_iid] = _home_fb
                    moved += 1
        except Exception as _exc_ti:
            print(f"[tick] town infant care skipped: {_exc_ti}")

    # Tonight's patrons the loop above does not own — the thin townsfolk who
    # are most of any town — seated by placement alone (after the loop, so
    # its rng sequence is untouched).
    moved += _tavern_extras(tonight, {r[0] for r in residents}, locations,
                            _date, time_min, settlement=settlement)
    _lift_orphan_bars()
    _lamplighter_pass(minutes, events, locations)
    return _out(lane_ok, moved)


_STREET_SWEPT = {}  # settlement id -> absolute minute of its last street sweep
STREET_SWEEP_EVERY = 5  # game minutes between gentle sweeps of one town's street


def _holy_boundary_since(last, now_abs):
    """Did a faith's office phase begin or end (the gathering at the door, the hour, the
    after-talk, its end) in the game minutes (last, now_abs]? The sweep below then runs whatever
    its own period says (WP-H review): the street empties as the gathering ends at 09:00 and
    refills at 10:00, not up to ten minutes late."""
    try:
        import datetime
        from db import holy_day
        day = int(now_abs) // 1440
        if int(last) // 1440 != day:
            return False
        return holy_day.boundary_between(datetime.date.fromordinal(day),
                                         int(last) % 1440, int(now_abs) % 1440)
    except Exception:
        return False


def _street_home_sweep(settlement, locations, resident_ids, now_abs, force=False, *,
                       record_crossings=True):
    """Take home every soul standing on the SETTLEMENT node itself whose
    schedule no longer puts them there (night, an errand over, dinner at home).
    The sheeted residents are the town loop's; this is the rest: the thin
    townsfolk seed_street stood on the street. Home is the durable LOCATED_IN
    node, placed in the live map (a Structure is indoors to the painter). A
    soul another engine holds (parley, road, search, tail, errand) is left
    alone. Throttled per town to one sweep per STREET_SWEEP_EVERY game minutes
    (resolve_schedule is several queries a soul). Returns how many went home."""
    last = _STREET_SWEPT.get(settlement)
    if (not force and last is not None and 0 <= now_abs - last < STREET_SWEEP_EVERY
            and not _holy_boundary_since(last, now_abs)):
        return 0
    _STREET_SWEPT[settlement] = now_abs
    pid = _player_id()
    # THE LORD'S OWN COMPANY IS NOT STREET FOLK. On his own journey a companion
    # keeps her home edge at the keep (journey_runtime.company_keeps_home), so
    # this sweep read her as a stray whose schedule lies elsewhere and sent her
    # home: a guard at once (guards get feet, no tail), a companion the moment
    # her tail lapsed, with the lord still standing in the town. While HE is in
    # this town the party that rode in with him stays. Once he has left without
    # them the sweep takes them home like anyone else.
    company = set()
    try:
        import move_engine   # not a module-level name in this file: without
        # this line the block below raised NameError and was skipped silently
        from db.journey_runtime import last_trip_company
        p_loc = locations.get(pid)
        if p_loc and (p_loc == settlement
                      or move_engine.outdoor_of(p_loc) == settlement):
            _to, _cids = last_trip_company(_conn)
            if _to and (_to == settlement
                        or move_engine.outdoor_of(_to) == settlement):
                company = _cids
    except Exception as exc:
        print(f"[tick] street home sweep: the lord's company unread ({exc})")
    # A SAVE RELOADED MID-FAIR, the lord inside a town building (late review 11-12): seed_street does
    # not run until he steps out, but this sweep does on his first tick - with town_fair.VISITING
    # still empty it would send every saved fair stranger home mid-fair. Mark them visiting again
    # first (idempotent; a no-op outside a fair).
    try:
        import datetime as _dt_fair
        import move_engine as _me_fair
        if int(now_abs) >= 1440:
            _me_fair._restore_fair_strangers(
                settlement, locations, _dt_fair.date.fromordinal(int(now_abs) // 1440),
                int(now_abs) % 1440, pid)
    except Exception as exc:
        print(f"[tick] street home sweep: fair strangers not restored ({exc})")
    import move_engine as _me_sw
    on_street = sorted(cid for cid, loc in list(locations.items())
                       if (loc == settlement or _me_sw._town_grounds_of(loc) == settlement)
                       and cid != pid
                       and cid not in resident_ids
                       and cid not in company)
    if not on_street:
        return 0
    moved = 0
    try:
        from db.schedule_model import resolve_schedule
        held = _feet_held(locations=locations)
        if int(now_abs) >= 1440:
            _sw_d, _sw_m = divmod(int(now_abs), 1440)
            _sw_hf = _sw_m / 60.0
            try:
                from db import keep_errands as _ke_sw
                held |= _ke_sw.away_cids(_conn, settlement, _sw_d, _sw_hf)
            except Exception:
                pass
            try:
                from db import town_rites as _tr_sw
                held |= _tr_sw.away_cids(_conn, settlement, _sw_d, _sw_hf)
            except Exception:
                pass
        homes = {}
        for cid, lid in _rows(
                "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                "WHERE c.id IN $ids RETURN c.id, l.id ORDER BY c.id",
                {"ids": on_street}):
            homes[cid] = lid
        # One bulk read for the whole street (2026-11-10): a city's street
        # now holds up to 60, and asking each soul's schedule by point reads
        # cost ~4 ms a head on the tick. The answers are the same
        # (town_crowd_probe compares them); no context, the old point reads.
        _sweep_ctx = None
        try:
            from db import street_crowd as _sc_sweep
            _sweep_ctx = _sc_sweep.street_ctx(_conn, settlement, on_street)
        except Exception as exc:
            print(f"[tick] street home sweep: bulk context unread ({exc})")
        from db import thresholds as _thr_sw
        for cid in on_street:
            home = homes.get(cid)
            if not home or home == settlement or cid in held:
                continue
            _wp_sw = (_sweep_ctx.works_at.get(cid) if _sweep_ctx is not None else None)
            if locations.get(cid) != settlement and not (_wp_sw and _wp_sw != home):
                continue
            try:
                sched = (resolve_schedule(_conn, cid, ctx=_sweep_ctx) if _sweep_ctx is not None
                         else resolve_schedule(_conn, cid))
            except Exception:
                continue
            if _sweep_ctx is not None:
                # the open /life request (if any) reuses this answer (Towns M1)
                _sc_sweep.life_memo_note(settlement, cid, sched)
            node = (sched or {}).get("node") or {}
            if not node.get("id") or node["id"] == settlement:
                continue  # still about the streets (or no answer): stays
            _dest = node["id"] if (_wp_sw and node.get("id") == _wp_sw and node.get("type") == "Structure") else home
            locations[cid] = _dest
            if record_crossings:
                try:
                    _thr_sw.note_crossing(cid, settlement, _dest, now_abs)
                except Exception as _tx:
                    print(f"[tick] street home sweep crossing skipped for {cid}: {_tx}")
            moved += 1
    except Exception as exc:
        print(f"[tick] street home sweep skipped: {exc}")
    return moved


# ---------------------------------------------------------------------------
# Idle-AI: retired. One random noble inventing an offscreen act per tick —
# blocking the tick on an LLM call, unmoored from place or plot — is replaced
# by the drama engine (seeded beats + mechanical chatter + the narrator) and,
# in D5, the actor loop working the same background slot with real intent.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# The tick endpoint
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# THE DAY PASSES OFF THE CLICK (bugs-1121b A; bugs/triaged/20261120-220803-she-didn-t-sit-when-
# i-clicked-sit-here-a): the first time-spending click of a new game ("Sit here") stalled ~16 s
# because every daily engine ran inside that HTTP request. In the server (main.startup_event sets
# ASYNC_DAY_PASSES; never under SOVEREIGN_PROBE or SOVEREIGN_SYNC_DAY_PASSES, so every probe that
# imports main and calls post_tick / world_clock.advance still sees them done on return) they run
# on ONE background worker, a FIFO of (day, from_day) requests each run exactly as the old
# synchronous call ran - never merged (merging two nights skips one: needs / affect / village_life
# do not replay missed days). A request for a day already run or queued is dropped: same-day clicks
# no longer re-run the uncursored scans (the FIRST call per day, Day 1 included, always runs, so
# needs / affect still stamp their load-day - the reverted ae7aeaa3 skipped Day 1 and lost Night 1).
# The worker holds a background_job marker (a fold waits for it); each ENGINE STEP takes kuzu_guard
# + a world_manager.writing section (_dp_step), so a click, a save or a quit gets in between steps.
# _dp_seen needs no reset on a world switch: switching or restoring a world restarts the process.
# ---------------------------------------------------------------------------
ASYNC_DAY_PASSES = False
_dp_cv = threading.Condition()
_dp_queue = []                 # FIFO of (day_ord, from_day); the head stays while it runs
_dp_seen = [0]                 # the highest day queued or run in this process
_dp_thread = [None]
_dp_sync = [0]                 # wait=True runs in flight (A2, review N2): the worker and waiters wait them out
_dp_tls = threading.local()    # .stack: one [writing marker] frame per run_day_passes on this thread


class _DayPassStop(BaseException):
    """The realm is closing: the pass stops at the next step boundary. A BaseException (A2) so
    an engine's own `except Exception` round a step boundary inside it (offers' per-lord loop)
    cannot swallow it and run on unguarded; run_day_passes catches it."""


def _dp_open(frame, label):
    # LOCK ORDER (A2, review C1): the write section FIRST, then the guard - so a pass parked at a
    # save's gate holds no guard (no click waits out a save behind it). arrival_prep._kuzu_section
    # and world_api._with_estate_locks take guard -> writing; writing is a gate, not a lock (a
    # bounded wait on a save, which never takes the guard), so the two orders cannot deadlock.
    w = world_manager.writing("day-pass")
    if not w.__enter__():
        raise _DayPassStop(label)
    _kuzu_lock.acquire()
    frame[0] = w


def _dp_close(frame):
    w, frame[0] = frame[0], None
    if w is None:
        return
    try:
        import kuzu_stmt_cache
        left = kuzu_stmt_cache.release_transactions()
        if left:
            print(f"[daypass] a step left {left} transaction(s) open; their gate is opened")
    except Exception:
        pass
    _kuzu_lock.release()
    w.__exit__(None, None, None)


def _dp_step(label):
    """A step boundary: let a waiting request, save or fold in, then re-take the guard. The steps
    read the module's `_conn`, which a save's reopen rebinds (configure) before the gate reopens,
    so every step after a save runs on the live connection."""
    stack = getattr(_dp_tls, "stack", None)
    if not stack:
        return
    _dp_close(stack[-1])
    if threading.current_thread() is _dp_thread[0]:
        import time as _t
        _t.sleep(0.002)        # the guard is not fair: give a waiting click a moment to take it
    _dp_open(stack[-1], label)


def schedule_day_passes(day_ord, events, _from_day=None, *, wait=False):
    """The one door to the day passes for a midnight crossed. Synchronous (as before) unless
    ASYNC_DAY_PASSES; then queued for the worker and the click returns at once (its `events`
    get nothing: the pass's lines ride queue_ambient to the next drain). wait=True (sleep, keep
    to bed, a long wait) waits out the queue and runs this day here, as before."""
    if not ASYNC_DAY_PASSES:
        return run_day_passes(day_ord, events, _from_day)
    if wait and _dp_on_this_thread():
        return run_day_passes(day_ord, events, _from_day)
    if wait:
        # (A2, reviews N2 + C6) wait out the queue AND any other wait=True run, then reserve the
        # day under the one condition, so no two passes ever interleave step by step and a day
        # the worker already ran (or another sleeper just reserved) is not run twice.
        import time as _t
        day_ord = int(day_ord)
        with _dp_cv:
            _dp_idle_locked(_t.monotonic() + 180.0, 180.0)
            if day_ord <= _dp_seen[0]:
                return None
            _dp_seen[0] = day_ord
            _dp_sync[0] += 1
        try:
            return run_day_passes(day_ord, events, _from_day)
        finally:
            with _dp_cv:
                _dp_sync[0] -= 1
                _dp_cv.notify_all()
    day_ord = int(day_ord)
    with _dp_cv:
        if day_ord <= _dp_seen[0]:
            return None
        _dp_seen[0] = day_ord
        _dp_queue.append((day_ord, _from_day))
        t = _dp_thread[0]
        if t is None or not t.is_alive():
            t = threading.Thread(target=_dp_worker, name="day-passes", daemon=True)
            _dp_thread[0] = t
            t.start()
    print(f"[daypass] queued day {day_ord}")
    return None


def _dp_worker():
    import kuzu_stmt_cache
    # (afk-1129 WP-SLIDES) the worker's statements step aside for a request's on the same
    # connection - between statements, never inside a transaction (kuzu_stmt_cache FOREGROUND FIRST)
    kuzu_stmt_cache.set_low_priority(True)
    try:
        _dp_worker_loop()
    finally:
        # however the loop ends (an exception outside its own try, a BaseException), the
        # low mark goes with the thread, or every foreground statement keeps paying for it
        kuzu_stmt_cache.set_low_priority(False)


def _dp_worker_loop():
    import time as _t
    while True:
        with _dp_cv:
            while _dp_sync[0]:          # a sleeper's own pass runs first (A2, N2)
                _dp_cv.wait(timeout=0.5)
            if not _dp_queue:
                _dp_thread[0] = None
                _dp_cv.notify_all()
                return
            day_ord, from_day = _dp_queue[0]
        evs = []
        t0 = _t.monotonic()
        try:
            with world_manager.background_job("day-passes") as ok:
                if ok and day_ord == _OPENING_ITEM:
                    _run_opening(from_day[0], from_day[1], evs)
                elif day_ord == _OPENING_ITEM:
                    print("[daypass] failed: the opening day not struck - the realm is closing")
                elif ok:
                    run_day_passes(day_ord, evs, from_day)
                    print(f"[daypass] day {day_ord} ran in {_t.monotonic() - t0:.1f}s "
                          f"({len(evs)} events)")
                else:
                    print(f"[daypass] failed: day {day_ord} not run - the realm is closing")
        except Exception as exc:
            print(f"[daypass] failed: day {day_ord}: {exc}")
        finally:
            queue_ambient(evs)          # the lines ride the next drain (pulse, pose, tick)
            with _dp_cv:
                _dp_queue.pop(0)
                _dp_cv.notify_all()


# THE OPENING DAY ON THE WORKER (PLAN_I R3; db/lord_day.start_opening): one sentinel item on the
# same FIFO, so the strike gets every monthly pass's discipline (background_job, the pass memo,
# _dp_open/_dp_close per step) and wait_day_passes / wait=True wait for it (it stays at the head
# until popped). It NEVER reads or writes _dp_seen: it is not a day, and the reverted ae7aeaa3
# lost Night 1 by dropping Day 1's first schedule_day_passes.
_OPENING_ITEM = "opening"


def schedule_opening(fn, conn=None, events=None):
    """Queue fn(conn, events) for the worker (ASYNC_DAY_PASSES), or run it here (sync mode: the
    probes keep their order; `events` is the caller's). -> False when an opening is already
    queued or running (nothing is queued twice)."""
    if not ASYNC_DAY_PASSES:
        _run_opening(fn, conn, events if events is not None else [])
        return True
    with _dp_cv:
        if any(item[0] == _OPENING_ITEM for item in _dp_queue):
            return False
        _dp_queue.append((_OPENING_ITEM, (fn, conn)))
        t = _dp_thread[0]
        if t is None or not t.is_alive():
            t = threading.Thread(target=_dp_worker, name="day-passes", daemon=True)
            _dp_thread[0] = t
            t.start()
    print("[daypass] queued the opening day")
    return True


def _run_opening(fn, conn, events):
    """run_day_passes' wrapper for the opening item: the pass memo, one guarded frame (released
    at every dp_yield inside the strike), the live connection read AFTER the gate (a save's
    reopen rebinds it)."""
    from db import pass_memo
    import kuzu_stmt_cache
    owner = pass_memo.begin_pass()
    prev_hold = kuzu_stmt_cache.hold_transactions(True)
    stack = _dp_tls.__dict__.setdefault("stack", [])
    frame = [None]
    stack.append(frame)
    try:
        _dp_open(frame, "opening")
        live = conn if not ASYNC_DAY_PASSES else world_manager.live_conn(
            _conn if _conn is not None else conn)
        if live is None:
            print("[daypass] failed: the opening day not struck - no connection")
            return
        fn(live, events)
    except _DayPassStop as stop:
        print(f"[daypass] failed: the opening day stopped before '{stop}' - the realm is closing")
    finally:
        _dp_close(frame)
        stack.pop()
        kuzu_stmt_cache.hold_transactions(prev_hold)
        pass_memo.end_pass(owner)


def dp_yield(label, full=True):
    """A step boundary INSIDE an engine (PLAN_I R4: finance_engine._run_month's phases), on the
    day-pass worker only - a no-op on a request thread, in sync mode and in the Span, which have
    no worker. full=True is _dp_step (a click, a save or a quit gets in; the connection may be
    swapped: the caller re-reads it, dp_live_conn); full=False lets go of the kuzu guard alone
    and keeps the write section (no save can swap the connection and no quit can stop the step:
    for a point where stopping would strand committed work). -> True when anything was let go."""
    if threading.current_thread() is not _dp_thread[0]:
        return False
    stack = getattr(_dp_tls, "stack", None)
    if not stack or stack[-1][0] is None:
        return False
    if full:
        _dp_step(label)
        return True
    import time as _t
    _kuzu_lock.release()
    try:
        _t.sleep(0.002)        # the guard is not fair: give a waiting click a moment to take it
    finally:
        _kuzu_lock.acquire()
    return True


def dp_live_conn(conn):
    """The live connection after a dp_yield on the worker (a save's reopen swaps it); `conn`
    itself anywhere else (a probe's own copy is never swapped for the server's handle)."""
    if threading.current_thread() is not _dp_thread[0]:
        return conn
    return world_manager.live_conn(conn)


def wait_day_passes(timeout=180.0):
    """Block until the background queue is empty and no wait=True run is in flight (a caller
    that needs the night DONE: sleep, keep to bed, the Span). True when idle; False (logged) on
    timeout or when waiting would deadlock (the caller is inside a pass itself, or holds the
    kuzu guard every step needs)."""
    import time as _t
    if _dp_on_this_thread():
        return True
    with _dp_cv:
        return _dp_idle_locked(_t.monotonic() + float(timeout), timeout)


def _dp_on_this_thread():
    return threading.current_thread() is _dp_thread[0] or bool(getattr(_dp_tls, "stack", None))


def _dp_idle_locked(end, timeout):
    """HOLDING _dp_cv: wait for the queue and the wait=True runs to finish (see wait_day_passes)."""
    import time as _t
    if (_dp_queue or _dp_sync[0]) and _kuzu_lock._is_owned():
        print("[daypass] failed: a wait under the kuzu guard would deadlock; not waiting")
        return False
    while _dp_queue or _dp_sync[0]:
        left = end - _t.monotonic()
        if left <= 0:
            print(f"[daypass] failed: waited {float(timeout):.0f}s, {len(_dp_queue)} day(s) "
                  f"still queued, {_dp_sync[0]} running")
            return False
        _dp_cv.wait(timeout=min(left, 0.5))
    return True


def run_day_passes(day_ord, events, _from_day=None):
    """The daily engines for a calendar day crossed - see _run_day_passes_impl. No outer kuzu
    guard any more (bugs-1121b A): each engine step takes it (_dp_step), so a click that needs the
    guard (post_tick's pending deaths, _advance_journeys, a town entry) waits one step, not 16 s."""
    # The pass-scoped read memo (db/pass_memo.py, perf plan phase 2): on for this thread for the
    # length of the pass only, emptied at its start and its end, invalidated by every write that
    # goes through Connection.execute. Live requests never see it.
    from db import pass_memo, virtues as _virtues_dp
    import kuzu_stmt_cache
    owner = pass_memo.begin_pass()
    prev_hold = kuzu_stmt_cache.hold_transactions(True)
    prev_sim_day = getattr(_virtues_dp._SIM, "day", None)
    _virtues_dp.set_sim_day(day_ord)
    stack = _dp_tls.__dict__.setdefault("stack", [])
    frame = [None]
    stack.append(frame)
    try:
        _dp_open(frame, "start")
        return _run_day_passes_impl(day_ord, events, _from_day)
    except _DayPassStop as stop:
        print(f"[daypass] failed: day {day_ord} stopped before '{stop}' - the realm is closing")
    finally:
        _virtues_dp.set_sim_day(prev_sim_day)
        _dp_close(frame)
        stack.pop()
        kuzu_stmt_cache.hold_transactions(prev_hold)
        with _dp_cv:
            _dp_seen[0] = max(_dp_seen[0], int(day_ord))
        pass_memo.end_pass(owner)
        # The world fold (db/world_fold.py): only NOTE the day here - paying it
        # closes the Database under every holder, so it waits for a safe point.
        try:
            from db import world_fold
            world_fold.note_day(day_ord)
        except Exception as exc:
            print(f"[world] fold note skipped: {exc}")


def _run_day_passes_impl(day_ord, events, _from_day=None):
    """The daily engines, for a calendar day crossed.

    Lifted out of post_tick so world_clock can run them whenever a midnight
    is crossed — not only on a deliberate Wait. Before this, a player who
    walked and talked his way through midnight left the war ledger, the
    accounts and the doom book asleep until he next chose to wait.

    Every one of these is cursor-guarded and replays each missed day, so
    calling this twice for the same day is a no-op and calling it late only
    costs latency. Order is load-bearing: lifecycle runs BEFORE noble travel
    so the day's departures never include the newly dead.

    Each `_dp_step(...)` is a step boundary (bugs-1121b A): the kuzu guard and the write section
    are let go and re-taken there, so a click or a save waits one engine, never the whole day.
    """
    # Vampire Span autonomy & fledgling blood-madness (OI-4858): runs before
    # lifecycle_engine.daily_pass so Day-7 blood-madness rolls before expiry.
    try:
        from db import vampire_span as _vspan
    except ImportError:
        _vspan = None
    if _vspan is not None:
        try:
            from db import needs as _needs_vs, span_engine as _se_vs, word as _word_vs
            _is_span = bool(_needs_vs.SPAN_SUSPEND)
            _allow_wakes = bool(_is_span and _se_vs.is_open(_conn))
            if _is_span:
                _skip_fort = None
            else:
                _pid_vs = _player_id()
                _skip_fort = (
                    None if (not _pid_vs or _word_vs._lord_travelling(_conn, _pid_vs))
                    else _word_vs.lord_place(_conn, _pid_vs)
                )
            _vspan.daily_pass(
                _conn, day_ord, events,
                is_span=_is_span, allow_wakes=_allow_wakes, skip_fort=_skip_fort,
            )
        except Exception as e:
            print(f"[tick] vampire_span pass skipped: {e}")
        _dp_step("lifecycle")

    # The lifecycle pass (death epic M3/M4): once per calendar day crossed —
    # mortality, sickbeds, conceptions, births.
    try:
        from db import lifecycle_engine
        lifecycle_engine.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] lifecycle pass skipped: {e}")

    _dp_step("castle keys")
    # The keep's keys are handed over (castle-keys W2b): after the day's deaths
    # and successions, each locked door's holders carry their office keys and
    # a soul who left the office returns his. Signature-gated: cheap when equal.
    try:
        from db import castle_keys
        castle_keys.reconcile_all(_conn)
    except Exception as e:
        print(f"[tick] castle keys skipped: {e}")
    try:        # the player's treasury chest and its keys (cases C2a)
        from db import treasury_chest
        treasury_chest.reconcile_all(_conn)
    except Exception as e:
        print(f"[tick] treasury chest keys skipped: {e}")
    try:        # physical statecraft books + weekly insider chest pilfering (Epic 2.5)
        from db import statecraft_books, book_espionage
        statecraft_books.reconcile_all(_conn)
        book_espionage.step_insider_pilfer(_conn, day_ord)
    except Exception as e:
        print(f"[tick] statecraft books daily pass skipped: {e}")
    try:        # a scoped soul's savings go into his strongbox (cases C2b-2)
        from db import strongbox
        strongbox.deposit_all(_conn)
    except Exception as e:
        print(f"[tick] strongbox deposits skipped: {e}")

    _dp_step("affect")
    # The night takes the edge off (soul M5): every soul sleeps some stress
    # away — faster for the sunny, slower for the bleak. Without this drain
    # the unravelling ladder only ever ratchets toward meltdown.
    try:
        from db import affect
        affect.daily_decay(_conn, day_ord)
    except Exception as e:
        print(f"[tick] affect decay skipped: {e}")

    _dp_step("dressing")
    # The morning: every NPC an old scene left bare dresses again (quiet).
    # Souls mid-talk wait for their scene's close.
    try:
        from db import dressing
        _m = sys.modules.get("main")
        dressing.morning_pass(
            _conn, skip=getattr(_m, "active_parley_members", None) or (),
            locations=getattr(_m, "character_locations", None))
    except Exception as e:
        print(f"[tick] morning dressing skipped: {e}")

    _dp_step("needs")
    try:
        from db import needs
        needs.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] needs daily pass skipped: {e}")

    _dp_step("memory")
    # Memory hygiene (movement overhaul W9): bound every NPC's memory pile
    # to what prompts can actually see — the growing tail was pure Kuzu
    # write-stall fuel on long sessions. Player/journals/plans/important
    # memories are immune; see db/memory_hygiene.py.
    try:
        from db import memory_hygiene
        memory_hygiene.daily_prune(_conn, events)
        # And the EventNode table, which nothing anywhere pruned. Same
        # reasoning, same Kuzu: it only ever grew, and the intentions epic
        # adds a deed lane on top of the drama engine's beats.
        memory_hygiene.prune_events(_conn, events)
        # And the Deed store (Crimes & Punishment C1): old, unknown, innocent
        # deeds only - crimes, cases, secrets and world-gen's are kept.
        memory_hygiene.prune_deeds(_conn, int(day_ord) * 1440, events=events)
    except Exception as e:
        print(f"[tick] memory prune skipped: {e}")

    _dp_step("religion")
    # The world-level religion pass (religion epic M5): feast news, fervor.
    try:
        from db import religion_engine
        religion_engine.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] religion pass skipped: {e}")

    _dp_step("noble travel")
    # NPC noble travel (M4): the once-per-day decider, then a check whether
    # the player's road crosses a noble's train this tick.
    try:
        from db import noble_travel
        noble_travel.daily_pass(day_ord, events)
        # The visits' own day pass (db/visits.py): agreed -> riding, staying ->
        # leaving, the breakers. Its own try so a failure never skips the patrols.
        try:
            from db import visits
            visits.daily_step(_conn, day_ord)
        except Exception as e:
            print(f"[tick] visits pass skipped: {e}")
        try:
            from db import knights
            knights.patrol_daily_pass(_conn, day_ord, events)
        except Exception as e:
            print(f"[tick] knight patrol pass skipped: {e}")
        try:
            from db import council_inspections as _ci_rot, needs as _needs_rot
            from db.world_start import START_DATE as _SD_ROT
            if not getattr(_needs_rot, "SPAN_SUSPEND", False) and int(day_ord) > _SD_ROT.toordinal():
                _pid_rot = next((r[0] for r in _rows(
                    "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")), "")
                if _pid_rot:
                    _ci_rot.maybe_autonomous_rotation(_conn, _pid_rot, day_ord)
        except Exception as e:
            print(f"[tick] autonomous inspection rotation skipped: {e}")
        journeys = _load_journeys()
        # 2026-09-17: the stride-time call in _advance_journeys is the one that fires.
        noble_travel.check_crossing(journeys, events)
    except Exception as e:
        print(f"[tick] noble travel pass skipped: {e}")

    _dp_step("blackmail")
    # The world's mail (letters epic M3): remote delivery, riders out,
    # dead-courier requeue — once per game day, cursor-guarded.
    # C7: blackmail's day (demands fallen due, fresh secrets weighed, letters sealed) runs
    # BEFORE the post pass so a letter it seals is dispatched the same day.
    try:
        from db import blackmail
        blackmail.daily_pass(_conn, day_ord, events)
    except Exception as _bmx:
        print(f"[blackmail] daily pass skipped: {_bmx}")
    _dp_step("post")
    try:
        from db import post_engine
        post_engine.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] post pass skipped: {e}")

    _dp_step("war field")
    # M6: the armed field — a LIVE-ONLY pre-pass. If the player stands at
    # the front on a war's stagger day, the week's battle is armed to wait
    # for him (a written fact the replay path honors). The ledger itself
    # never reads presence; absent players cost one cheap gate here.
    try:
        from db import war_field
        war_field.arm_battle(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] war field arm skipped: {e}")

    _dp_step("gatherings")
    for _gm_name in ("hunts", "tournaments"):
        try:
            _gm = __import__(f"db.{_gm_name}", fromlist=[_gm_name])
            _gm.arm_today(_conn, day_ord, events)
            _gm.auto_settle_due(_conn, day_ord, events)
        except ImportError:
            pass
        except Exception as e:
            print(f"[tick] {_gm_name} pass skipped: {e}")

    _dp_step("leaguer")
    # M8: the leaguer — when the ledger's own appetite brings ladders to
    # the PLAYER's walls and he is home to meet them, the escalade arms
    # and waits for the scene (the same written-fact discipline).
    try:
        from db import war_leaguer
        war_leaguer.arm_escalade(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] leaguer arm skipped: {e}")

    _dp_step("war")
    # The war ledger (war epic M1) + finance/econ catch-up interleaving (OI-2316):
    # on a >1-day catch-up (and NOT the Day-1 opening strike), step war and
    # finance day-by-day inside one warm econ.live_scope; normal 1-day ticks
    # keep the exact existing path with zero overhead.
    _interleaved_war_fin = False
    try:
        from db import war_engine, finance_engine as _fe_il, finance_model as _fm_il
        from db import econ as _econ_il, needs as _needs_il
        _fin_st = _fe_il._load_state(_conn)
        _fin_cur = int(_fin_st.get("day") or 0)
        _is_opening = (_fin_cur == 0 and not _needs_il.SPAN_SUSPEND)
        if not _is_opening:
            war_engine.configure(_conn)
            _war_cur = int((war_engine._load_state(_conn) or {}).get("cursor") or 0)
            _fin_eff = (day_ord - 1) if _fin_cur == 0 else max(_fin_cur, day_ord - _fm_il.CATCHUP_MAX_DAYS)
            _war_eff = (day_ord - 1) if _war_cur == 0 else _war_cur
            if (day_ord - _fin_eff > 1) or (day_ord - _war_eff > 1):
                import datetime as _dt_il
                try:
                    from db import plot_strike as _ps_il
                    _ps_il.sync_withheld_dues_state(_conn, day_ord)
                except Exception as e:
                    print(f"[tick] withheld dues sync skipped: {e}")
                _warm = _fe_il.open_warm_pass(_conn, day_ord, state=_fin_st)
                _econ_st = _warm["econ"]
                _fin_start = (day_ord + 1) if _fin_cur >= day_ord else (_warm["cursor"] + 1)
                _war_start = (day_ord + 1) if _war_cur >= day_ord else (_war_eff + 1)
                _start = min(_fin_start, _war_start)
                with _econ_il.live_scope(_conn, _fin_st, _econ_st):
                    _flushed_day = _start - 1
                    try:
                        for _d in range(_start, day_ord + 1):
                            _econ_il.refresh_if_stale(_conn, _econ_st, _warm["ver_box"])
                            if _d >= _war_start:
                                try:
                                    war_engine.daily_pass(_conn, _d, events)
                                except Exception as e:
                                    print(f"[tick] war pass skipped ({_d}): {e}")
                            if _d >= _fin_start:
                                try:
                                    _fe_il.daily_pass(_conn, _d, events, _warm=_warm)
                                    if (_d == day_ord
                                            or _dt_il.date.fromordinal(_d + 1).month != _dt_il.date.fromordinal(_d).month):
                                        _flushed_day = _d
                                except Exception as e:
                                    print(f"[tick] finance pass skipped ({_d}): {e}")
                            elif (_d == day_ord
                                  or _dt_il.date.fromordinal(_d + 1).month != _dt_il.date.fromordinal(_d).month):
                                _fe_il._flush_pass(_conn, _fin_st, _econ_st, _warm["ver_box"])
                                _flushed_day = _d
                    finally:
                        if _flushed_day < day_ord:
                            try:
                                _fe_il._flush_pass(_conn, _fin_st, _econ_st, _warm["ver_box"])
                            except Exception as e:
                                print(f"[tick] interleaved final flush skipped: {e}")
                _interleaved_war_fin = True
        if not _interleaved_war_fin:
            war_engine.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] war pass skipped: {e}")

    _dp_step("siege life")
    try:
        from db import war_leaguer as _wl_sl
        _wl_sl.clear_besieged_cache()
        _wl_sl.siege_stress_pass(_conn, day_ord)
        _wl_sl.siege_flight_pass(_conn, day_ord)
    except Exception as e:
        print(f"[tick] siege life pass skipped: {e}")

    _dp_step("station meetings")
    # Met by station: a title that changed hands (a succession, a peace) may
    # have given the lord a new liege or vassal ruler. Idempotent and cheap;
    # placeholders go to the enrichment door, never get an edge raw.
    try:
        from db import station_meetings
        station_meetings.run(_conn)
    except Exception as e:
        print(f"[tick] met-by-station skipped: {e}")

    _dp_step("diplomacy")
    # The diplomacy courier spine (realm statecraft): instruments whose fuse
    # burned down arrive; their letters mint after the state commits
    # (diplomacy.daily_step does both). Cursor-guarded, replay-safe.
    try:
        from db import diplomacy
        diplomacy.daily_step(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] diplomacy pass skipped: {e}")
    try:
        from db import needs as _needs_su, post_engine as _pe_su
        if getattr(_needs_su, "SPAN_SUSPEND", False):
            _pe_su.deliver_same_place_urgent(_conn, events_out=events)
    except Exception as e:
        print(f"[tick] span urgent desk flush skipped: {e}")

    _dp_step("kin abroad")
    # Kin abroad (C6b Part 5): the letters home, the asks, the weekly watch on a
    # spying kinswoman, the war hostages; and once a month the NPC rulers' offers
    # of vacant posts. After diplomacy (whose carriers they ride). Both guarded
    # and cursor-guarded, every missed day replayed.
    try:
        from db import kin_abroad
        kin_abroad.daily_step(_conn, day_ord)
    except Exception as e:
        print(f"[tick] kin abroad pass skipped: {e}")
    _dp_step("npc offers")
    try:
        from db import kin_abroad
        kin_abroad.offers_monthly(_conn, day_ord)
    except Exception as e:
        print(f"[tick] npc offers pass skipped: {e}")

    _dp_step("herald")
    # The heralds (deed reactions P5): the courts' top-up, and each NPC ruler's
    # herald crying the day's public news of his house at his own seat.
    try:
        from db import herald
        herald.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] herald pass skipped: {e}")

    _dp_step("dungeon")
    # The dungeon (Realm Statecraft 2.4): the alarm of an escape at the
    # gaoler's round; monthly, the dungeon's bite, the escape dice and the AI
    # captors' fates. Keyed dice, a monotonic month cursor.
    try:
        from db import dungeon
        dungeon.daily_step(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] dungeon pass skipped: {e}")

    _dp_step("hair regrowth")
    # Hair grows back (bugs/triaged/20261120-220110-...-change-my-hai): on the first day of each month, a head a
    # barber cut grows a step every few months toward its old length. Each head's own stored
    # cursor (physique.hair_grow_month), so a replayed day is a no-op.
    try:
        from db import physique
        physique.hair_regrow_pass(_conn, day_ord)
    except Exception as e:
        print(f"[tick] hair regrowth skipped: {e}")

    _dp_step("finance")
    # The month's accounts (finances epic M1): renders, wages, tribute on
    # the 1st of each month — cursor-guarded, replay-equivalent.
    # (a plot's withheld-dues windows are pruned FIRST, so the month's relief
    # instalments never see an expired one)
    if not _interleaved_war_fin:
        try:
            from db import plot_strike
            plot_strike.sync_withheld_dues_state(_conn, day_ord)
        except Exception as e:
            print(f"[tick] withheld dues sync skipped: {e}")
        try:
            from db import finance_engine
            from db import needs as _needs_op
            if int(finance_engine._load_state(_conn).get("day") or 0) == 0 and not _needs_op.SPAN_SUSPEND:
                # The opening day (PLAN_I R3): a Day-1 tick before the first pulse strikes it through
                # lord_day's one door, so the letter is held and the asks restamped as on the pulse.
                from db import lord_day
                lord_day.strike_opening(_conn, events, day_ord=day_ord, reason="day pass")
            else:
                finance_engine.daily_pass(_conn, day_ord, events)
        except Exception as e:
            print(f"[tick] finance pass skipped: {e}")
    try:
        from db import risings as _risings_dp
        _risings_dp.daily_player_rising(_conn, day_ord)
    except Exception as e:
        print(f"[tick] player rising pass skipped: {e}")
    try:
        from db import matters
        matters.bump_epoch()       # the month's account may have raised or settled a matter
    except Exception:
        pass

    _dp_step("deprivation")
    try:
        from db import conditions as _cond_dp
        _dep_fn = getattr(_cond_dp, "deprivation_pass", None)
        if callable(_dep_fn):
            _dep_fn(_conn, day_ord, int(day_ord) * 1440 + 480)
    except Exception as e:
        print(f"[tick] deprivation pass skipped: {e}")

    _dp_step("town liberties")
    # The towns' liberties (Living Towns), BEFORE the reeves are chosen (a free election is a charter
    # the place must have been dealt): the seat county's places are dealt their charters once, and
    # a prosperous town that lacks one may petition the lord for it (by rule, a keyed die a day).
    try:
        from db import town_liberties
        town_liberties.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] town liberties skipped: {e}")

    _dp_step("reeves")
    # The towns choose their reeves (Living Towns): Michaelmas, once a year, 2 days before the
    # render ride's October account. Idempotent per (place, year); the Span runs this same pass.
    try:
        from db import reeve_choosing
        reeve_choosing.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] reeve choosing skipped: {e}")

    _dp_step("town rites")
    # The town's rites (Living Towns): a notable's wedding, baptism or funeral - the family's letter
    # to the lord, the rite on his calendar. Idempotent per rite; the Span runs this same pass.
    try:
        from db import town_rites
        town_rites.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] town rites skipped: {e}")
    try:
        from db import wedding_ceremony as _wc_dp; _wd_wc, _wm_wc = _game_clock()
        _wc_dp.auto_settle_due(_conn, int(day_ord) * 1440 + (int(_wm_wc) if (_wd_wc and _wd_wc.toordinal() == int(day_ord)) else 1439))
    except ImportError: pass
    except Exception as e: print(f"[tick] wedding daily auto-settle skipped: {e}")

    _dp_step("manor courts")
    # The villages' manor courts (Living Towns P8): on a village's court day the sitting is made
    # with its docket, and a sitting a day behind us is closed by the reeve's rule. Idempotent; the
    # Span runs this same pass.
    try:
        from db import village_life
        village_life.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] manor courts skipped: {e}")

    _dp_step("carriers")
    # Carriers, again (C6): kin abroad and the spy staff (inside the finance pass) REPLAY every missed
    # day and dispatch reports on those days, after diplomacy's carriers step already ran with the final
    # day. So an N-day jump lands, here, every report whose road is done by day_ord - on its own
    # arrive_day, exactly as N single days would have. Idempotent: only 'riding' items move.
    try:
        from db import carriers as _carriers_late
        _carriers_late.daily_step(_conn, day_ord)
    except Exception as e:
        print(f"[tick] late carriers pass skipped: {e}")

    _dp_step("overnight")
    # The overnight roll (Crimes & Punishment C3): what the rest of the world
    # did in the night - thefts, affairs, the rare killing - and which of it
    # was seen and PRESSED. Before the doom book, so a case pressed in the
    # night reaches the same day's moot. Cursor-guarded, counts not clocks.
    try:
        from db import off_screen_engine
        off_screen_engine.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] overnight roll skipped: {e}")

    _dp_step("court plots")
    # Plots in the courts the player is not in (Epic C4): the weekly rule-driven step. Before the
    # justice and word passes so a case or deed minted this morning reaches today's docket and
    # spreads this morning. getattr-guarded so the tick runs before the module lands.
    try:
        from db import court_plots
        _cp_pass = getattr(court_plots, "daily_pass", None)
        if _cp_pass is not None:
            _cp_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] court plots pass skipped: {e}")

    _dp_step("plot leaks")
    # Plots in the keep (Epic C2): ripeness, secrecy and leaks, replayed from the plot's own
    # cursor (a re-tick of the same day does nothing). Before the word pass below, so a leak
    # minted this morning spreads this morning. The sync prunes expired withheld-dues windows.
    try:
        from db import plot_leaks
        plot_leaks.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] plot leaks pass skipped: {e}")

    _dp_step("plot schemes")
    # The player's own schemes and the invitations to him (Epic C5): lapse stale invitations, the weekly
    # NPC invitation. Cursor-guarded (GameState.plot_schemes_day), replays missed days. Steps no plot.
    try:
        from db import plot_schemes
        plot_schemes.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] plot schemes pass skipped: {e}")

    _dp_step("depose plots")
    # The depose and betray plots (Epic C8): genesis, recruiting and strikes by rule, off-screen only,
    # through ONE cursor-guarded door that replays each missed day (both gate genesis on day_ord % 7).
    # After court_plots/plot_leaks/plot_schemes so it sees their state, before the justice and word
    # passes so a coup's or a traitor's deed and any treason case reach today's docket and spread this morning.
    _c8_before = set()
    try:
        from db import post_engine as _pe_b4
        _c8_before = {l.get("id") for l in _pe_b4._active(_pe_b4.all_letters(_conn))}
    except Exception:
        pass
    try:
        from db import plot_depose
        plot_depose.c8_daily(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] depose/betray plots pass skipped: {e}")
    # The post pass ran EARLIER with the final day (it cannot move after c8_daily: the plots it reads
    # run later still), so a traitor's letter minted by a replayed day would sit queued in its nook
    # until tomorrow. Dispatch what c8_daily queued now, as N single days would have (only 'queued'
    # letters move; idempotent), the way carriers get a late step above.
    try:
        from db import post_engine as _pe_late
        _late = [l for l in _pe_late._active(_pe_late.all_letters(_conn))
                 if l.get("id") not in _c8_before]   # only what c8_daily minted: nothing else changes its timing
        if _late:
            _pe_late._dispatch_all(_conn, _late, _pe_late._now_abs(_conn), events)
    except Exception as e:
        print(f"[tick] late post dispatch skipped: {e}")

    _dp_step("witchcraft")
    try:
        from db import station_jobs as _sj_dp, witch_craft as _wc_dp, witch_social as _ws_dp
        _wd, _wm = _game_clock()
        _wnow = int(day_ord) * 1440 + (int(_wm) if (_wd and _wd.toordinal() == int(day_ord)) else 360)
        if int(_wc_dp.load_witch_state(_conn).get("last_hex_day") or 0) < int(day_ord):
            _wc_dp.daily_hex_tick(_conn, day_ord, _wnow, events_out=events)
            _wst = _wc_dp.load_witch_state(_conn); _wst["last_hex_day"] = int(day_ord); _wc_dp.save_witch_state(_conn, _wst)
        _ws_dp.daily_witch_pass(_conn, day_ord, _wnow, events_out=events)
        for _wsid, _wq in sorted(_sj_dp._load_all(_conn).items()):
            if isinstance(_wq, dict) and _wq.get("kind") == "witchcraft" and _wq.get("items"):
                _sj_dp.tick_station(_conn, _wsid, _wnow, locations=None, events_out=events, kind="witchcraft")
    except Exception as e: print(f"[tick] witchcraft pass skipped: {e}")

    _dp_step("scriptorium")
    try:
        from db import monastery_life as _ml_dp, station_jobs as _sj_sc
        _ml_dp.register_hooks()
        _sd, _sm = _game_clock()
        _snow = int(day_ord) * 1440 + (int(_sm) if (_sd and _sd.toordinal() == int(day_ord)) else 600)
        for _scid, _scq in sorted(_sj_sc._load_all(_conn).items()):
            if isinstance(_scq, dict) and _scq.get("kind") == "scriptorium" and _scq.get("items"):
                _sj_sc.tick_station(_conn, _scid, _snow, locations=None, events_out=events, kind="scriptorium")
    except Exception as e: print(f"[tick] scriptorium daily pass skipped: {e}")

    _dp_step("construction")
    try:
        from db import construction_jobs as _cj_dp
        _cd, _cm = _game_clock()
        _cnow = int(day_ord) * 1440 + (int(_cm) if (_cd and _cd.toordinal() == int(day_ord)) else 420)
        _cj_dp.daily_site_pass(_conn, day_ord, _cnow, events_out=events)
    except Exception as e: print(f"[tick] construction daily pass skipped: {e}")

    _dp_step("franchises")
    try: from db import keeper_franchises as _kf_dp; _kf_dp.daily_vacancy_pass(_conn, day_ord)
    except Exception as e: print(f"[tick] franchise daily pass skipped: {e}")
    _dp_step("pilgrimage_vows")
    try: from db import pilgrimage_vows as _pv_dp; _pv_dp.daily_vow_check(_conn, day_ord)
    except Exception as e: print(f"[tick] pilgrimage vow daily pass skipped: {e}")
    _dp_step("maritime_pois")
    try: from db import maritime_pois as _mp_dp; _mp_dp.daily_maritime_pass(_conn, day_ord)
    except Exception as e: print(f"[tick] maritime daily pass skipped: {e}")

    _dp_step("justice")
    # The doom book (justice epic M0): the case ledger's daily sweep —
    # cursor-guarded, replay-equivalent (dead defendants go to 'moot').
    try:
        from db import justice_engine
        justice_engine.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] justice pass skipped: {e}")

    _dp_step("cover_up")
    # CASES C7a: a doer who knows his case is open covers his tracks (hush a witness, hide the thing,
    # an alibi) - the player's counties only, budgeted, keyed; after justice so a case it just settled is not touched.
    try:
        from db import cover_up
        cover_up.daily(_conn, day_ord)
    except Exception as e:
        print(f"[tick] cover-up pass skipped: {e}")

    _dp_step("sanctuary")
    # Sanctuary on the old clock (Crimes & Punishment C8): forty days under
    # the church's roof and the NPC abjures the realm, the player is told
    # the cry rises again. After the doom book so a case it settled this
    # morning is not abjured over.
    try:
        from db import crime_actions
        crime_actions.sanctuary_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] sanctuary pass skipped: {e}")

    _dp_step("weather")
    try:
        from db import weather
        weather.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] weather pass skipped: {e}")

    _dp_step("arms")
    # Arms for a house founded or a title made today (heraldry P1b): the one
    # minting door, outside any transaction. A few reads when nothing is new.
    try:
        from db import heraldry_store
        got = heraldry_store.ensure_world_arms(_conn, day_ord)
        if got["houses"] or got["titles"]:
            print(f"[tick] arms minted: {got}")
    except Exception as e:
        print(f"[tick] arms pass skipped: {e}")

    _dp_step("petitions")
    # Petitions (matters epic P6a): the old lapse, and at most one new soul per
    # window comes asking. Keyed dice and a stamped window: a replayed day mints
    # nothing twice.
    try:
        from db import petitions
        petitions.daily(_conn, day_ord)
    except Exception as e:
        print(f"[tick] petition roll skipped: {e}")

    _dp_step("swearing")
    try:
        from db import swearing
        swearing.daily(_conn, day_ord)
    except Exception as e:
        print(f"[tick] swearing daily pass skipped: {e}")

    _dp_step("word")
    # The word (deed reactions P4): what the fresh public deeds are, told from
    # soul to soul inside each settled place by rules (db/word_spread.py). Last,
    # so the day's own deeds are on the books. Souls on the road stay out of it:
    # their words travel with them (word_spread.carry on arrival).
    try:
        from db import word_spread
        from db.journey_runtime import travelling_cids
        word_spread.daily_pass(_conn, day_ord, events,
                               travelling=travelling_cids(_load_journeys(hydrate=False)),
                               from_day=_from_day)
    except Exception as e:
        print(f"[tick] word spread skipped: {e}")

    _dp_step("paternity")
    try:
        from db import paternity
        paternity.daily_pass(_conn, day_ord, events)
    except Exception as e:
        print(f"[tick] paternity daily pass skipped: {e}")

    _dp_step("correspondence")
    # The realm keeps in touch (visits & letters P6): the weekly decider of
    # NPC<->NPC correspondence, server-side gists on diplomacy's fuse (no prose,
    # no post ItemNode). Own line, own guard.
    try:
        from db import correspondence
        correspondence.daily_pass(_conn, day_ord, events, from_day=_from_day)
    except Exception as e:
        print(f"[tick] correspondence skipped: {e}")


class TickRequest(BaseModel):
    minutes: int = 60
    # Prove the journey pipeline without waiting for the idle AI to travel.
    demo_journey: bool = False
    # Ride-hard strides skip the idle AI (it is one blocking LLM call per
    # tick — a multi-day journey would fire a dozen of them).
    skip_idle: bool = False
    # One stride of a longer wait (the client walks a multi-day wait in
    # one-day strides; the last is shorter). A stride of a long wait is a
    # long skip: it never stops at a council call and runs a sitting through
    # (bug inbox 10-21 eve, user: "only do that for shorter skips").
    part_of_long: bool = False


@router.post("/api/tick")
def post_tick(req: TickRequest):
    # A dead player advances no clocks: the tick returns the epitaph and
    # the world stays exactly where his story left it (death epic M5).
    try:
        from db import death_narrative
        _go = death_narrative.game_over_payload(_conn)
    except Exception:
        _go = None
    if _go:
        _cancel_arrival_prep("game_over")
        d, m = _game_clock()
        return {"date": str(d), "time": f"{m // 60:02d}:{m % 60:02d}",
                "moved": 0, "events": [], "idle_action": None,
                "travellers": [], "journey_interrupt": None, "game_over": _go}
    try:
        from db import heir as _heir_mod
        _succ = _heir_mod.pending(_conn)
    except Exception:
        _succ = None
    if _succ is not None:
        _cancel_arrival_prep("succession_pending")
        d, m = _game_clock()
        return {"date": str(d), "time": f"{m // 60:02d}:{m % 60:02d}",
                "moved": 0, "events": [], "idle_action": None,
                "travellers": [], "journey_interrupt": None,
                "succession": _succ}

    _pid_before = _current_player_id()
    events = []
    # Floor of one game minute — waits can be as fine as the player likes;
    # ceiling of a day so schedules/journeys resolve per stride, not in leaps.
    minutes = max(1, min(24 * 60, req.minutes))

    # A party journey pauses the WORLD at its evening stops: the stride is
    # truncated to land exactly on the interrupt minute, so the clock never
    # overshoots a vignette. (Load-bearing for the journey runner.)
    from db import journey_runtime

    player_j = next(
        (x for x in _load_journeys(hydrate=False) if x.get("v") == 2 and x.get("is_player")), None)
    was_travelling = player_j is not None
    if player_j is not None:
        cut = journey_runtime.minutes_until_interrupt(player_j, minutes)
        if cut is not None:
            minutes = max(1, int(round(cut)))

    # THE COUNCIL'S CALL STOPS A SHORT WAIT (bug inbox 10-21 eve: a one-hour
    # wait ran past the call and the hour, and the table sat without him
    # fourteen minutes after it was called). User: when the table is called,
    # a skip of LESS THAN A DAY stops there, with a clear warning; a day or
    # more runs through (the table then sits without him, mechanically, and
    # the minutes letter tells him). The wait is truncated to land ON the call
    # - world_clock.advance runs the drama pass only on its first stride
    # (heavy=(i == 0), kept: a cost law), so the landing minute's council pass
    # is run explicitly below. A table already called never cuts a wait again.
    _council_call = None
    _council_fort = None
    if int(req.minutes) < 1440 and not req.part_of_long:
        try:
            _council_fort = _player_settlement(_get_locations())
            if _council_fort and not any(
                    r[0] == "Fortification" for r in _rows(
                        "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                        {"id": _council_fort})):
                _council_fort = None        # a town: no council sits there
            if _council_fort:
                from db import council_session as _cs_w
                from db import drama_engine as _de_w
                _now_w = _de_w.now_abs(_conn)
                # A WAIT ACROSS MIDNIGHT INTO A COUNCIL DAY (Argon, 10-21 eve):
                # the calendar is seeded only up to today, and the wait's one
                # heavy stride is its first, so tomorrow's sitting did not
                # exist to be found - a night's wait ran straight past its
                # call. When the landing day's call falls inside this wait and
                # the day holds no sitting yet, it is seeded now (seed_day is
                # the day loop's own hook; mint_sitting is idempotent by id,
                # so the day loop reaching it later finds it sitting there).
                try:
                    _land_d = _de_w.date_of_abs(_now_w + int(minutes))
                    if (_land_d > _de_w.date_of_abs(_now_w)
                            and _cs_w.is_council_day(_land_d)
                            and _now_w < _cs_w.sitting_abs(_land_d)
                            - _cs_w.CALL_LEAD_MIN <= _now_w + int(minutes)
                            and not any(_rows(
                                "MATCH (e:EventNode {id: $id}) RETURN e.id",
                                {"id": _cs_w.event_id(_council_fort,
                                                      _land_d)}))):
                        _cs_w.seed_day(_conn, _council_fort, _land_d)
                except Exception as exc:
                    print(f"[tick] the landing day's council was not "
                          f"seeded: {exc}")
                _council_call = _cs_w.call_within(_conn, _council_fort,
                                                  _now_w, minutes)
                if _council_call:
                    minutes = max(1, int(_council_call["call_min"]) - _now_w)
        except Exception as exc:
            print(f"[tick] council call check skipped: {exc}")
            _council_call = None

    # You cannot skulk through half a day: long waits stand you up straight
    # BEFORE the senses pass, so nobody rolls twelve hours of dice against
    # a statue in the shadows. (Hoisted above the clock: the pass that rolls
    # those dice now rides inside world_clock.advance below.)
    if minutes >= 180:
        try:
            from db import sneak_state
            for r in _rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                           "RETURN c.id ORDER BY c.id LIMIT 1"):
                if sneak_state.clear_sneaking(_conn, r[0], reason="long_wait"):
                    events.append("You cannot skulk through half a day; you "
                                  "straighten and step into the light.")
                break
        except Exception as exc:
            print(f"[tick] sneak long-wait break skipped: {exc}")

    # A deliberate wait spends its minutes as RAPID TICKS: short waits tick
    # minute by minute, longer ones stride (plan_ticks), so a soul mid-hunt
    # actually walks several rooms across an hour instead of taking one step
    # for the whole stretch. This is the only clock path allowed to BLOCK on
    # the pump lock (PUMP_WAIT["tick"] is None) — the player asked for the
    # world to move and is waiting on exactly that.
    #
    # run_day_passes=False: this endpoint runs its own day block below and
    # stays authoritative, so nothing fires twice.
    import world_clock
    # A skip of a day or more runs THROUGH a sitting (user, 10-21 eve): the
    # council's no-show pass takes it mechanically, never live, while it runs.
    _long_skip = int(req.minutes) >= 1440 or bool(req.part_of_long)
    if _long_skip:
        try:
            from db import council_session as _cs_ls
            _cs_ls.LONG_SKIP["on"] = True
        except Exception:
            pass
    try:
        _w = world_clock.advance(
            _conn, minutes, reason="tick", dispatch_idle=not req.skip_idle,
            lanes_timeout_s=world_clock.PUMP_WAIT["tick"],
            events=events, run_day_passes=False)
    finally:
        if _long_skip:
            try:
                from db import council_session as _cs_ls2
                _cs_ls2.LONG_SKIP["on"] = False
            except Exception:
                pass
    # THE LANDING MINUTE'S COUNCIL PASS (bug inbox 10-21 eve, Argon): the
    # first stride ran the drama pass, the landing did not - so the call this
    # wait stopped at is made here, and a table whose half hour ran out under
    # the wait is opened live without him on the minute it lands. Idempotent.
    if _council_fort and not _long_skip:
        try:
            from db import council_session as _cs_land
            _cs_land.on_tick(_conn, _council_fort, _get_locations())
        except Exception as exc:
            print(f"[tick] the landing council pass was skipped: {exc}")
    if _council_call:
        try:
            from db import council_session as _cs_n
            # FIRST: the client shows only the first few lines of a wait
            events.insert(
                0,
                f"You stop waiting: the council is called to "
                f"{_cs_n.hall_words(_council_call.get('room_name'))}, to sit "
                f"{_cs_n.clock_words(_council_call['abs_minute'])}. If you do "
                f"not come, the table will sit without you.")
        except Exception as exc:
            print(f"[tick] the council notice was not written: {exc}")
    new_date, new_time = _w["date"], _w["time"]
    moved = _w["moved"]
    journeys = _advance_journeys(minutes, events)

    # A planned trip waits for the lord: remind at the muster hour, disband
    # (with refund) if the muster stands ignored a full day.
    try:
        import travel_api
        travel_api.check_pending_trip(events)
    except Exception as e:
        print(f"[tick] pending-trip check skipped: {e}")

    # The page bids the lord to table (valet epic): dinner and supper come
    # by mouth, once each, through the same seek-and-speak as the muster.
    # And once EVER, before any of that: the page walks up and introduces
    # himself — who he is, and what the post is for.
    try:
        from db import valet_engine
        _vnow = new_date.toordinal() * 1440 + new_time
        if not valet_engine.intro_pass(_conn, events, _vnow):
            valet_engine.meal_reminder_pass(_conn, events, _vnow)
    except Exception as e:
        print(f"[tick] valet passes skipped: {e}")
    # Off the click in the server (bugs-1121b A, bug 20261120-220803): queued for the background
    # worker, so in THIS response `weather`, `game_over`, `succession` and the elbow / petition /
    # town-court walk-ups below read the pre-pass state; they run on every pulse and tick too, so
    # the night's news and asks come with the next one, a few seconds later. A long wait (a day or
    # more, or a stride of one) still waits for its nights, as sleep does: each stride's starvation,
    # deaths and news must land before the next stride is taken. The QUEUED kind is handed over
    # after the pending deaths below (A2, reviews N4 + C5: this click's own guard work must not
    # race its own worker); the synchronous path (every probe) keeps its place here.
    _dp_after = ASYNC_DAY_PASSES and not _long_skip
    if not _dp_after:
        schedule_day_passes(new_date.toordinal(), events, wait=_long_skip)

    # The steward at the lord's elbow (finances II): a loan's day, the geld,
    # the first month in arrears — he walks up by the valet's own machinery.
    # AFTER the day passes, so an ask the day itself raised (an audit's
    # finding, a struck account) is carried on this tick, not the next.
    try:
        from db import finance_elbow
        finance_elbow.pass_(_conn, events, new_date.toordinal() * 1440 + new_time)
    except Exception as e:
        print(f"[tick] elbow pass skipped: {e}")

    # A petitioner at the lord's elbow (matters epic P6a): the elbow's own
    # machinery, one soul per pulse, never while he sits or plays.
    try:
        from db import petitions
        petitions.pass_(_conn, events, new_date.toordinal() * 1440 + new_time)
    except Exception as e:
        print(f"[tick] petition pass skipped: {e}")

    # The town's folk at the lord's court (Living Towns 7c, db/town_court.py): with
    # him in the Hall of a town of his county, the same walk-up, from the town's
    # written souls; and the court days that ran out are closed.
    try:
        from db import town_court
        town_court.pass_(_conn, events, new_date.toordinal() * 1440 + new_time)
    except Exception as e:
        print(f"[tick] town court pass skipped: {e}")
    try: from db import wedding_ceremony as _wc_tk; _wc_tk.auto_settle_due(_conn, new_date.toordinal() * 1440 + new_time)
    except ImportError: pass
    except Exception as e: print(f"[tick] wedding tick auto-settle skipped: {e}")

    # Deaths deferred by the parley guard land on the first tick that finds
    # their subject free (death & succession epic, M1). M6 adds the field
    # holds — a downed soul stays lying on the field while the scene is
    # live (the save chip's window); process_pending_deaths itself is
    # untouched (the death-probe contract).
    try:
        from db import death_engine
        _blocked = set(_main_module().active_parley_members or [])
        try:
            from db import war_field as _wf
            _blocked |= _wf.war_field_holds(_conn)
        except Exception:
            pass
        with kuzu_guard():
            death_engine.process_pending_deaths(
                _conn, locations=_get_locations(), events_out=events,
                blocked=_blocked)
    except Exception as e:
        print(f"[tick] pending deaths pass skipped: {e}")
    if _dp_after:
        schedule_day_passes(new_date.toordinal(), events)

    _player_changed = _current_player_id() != _pid_before
    if _player_changed:
        _cancel_arrival_prep("player_changed_or_dead")
        journeys = _load_journeys(hydrate=False)

    if req.demo_journey and not journeys and not _player_changed:
        # A courier sets out along a real road with a real travel time.
        for r in _rows(
            """
            MATCH (a:LocationNode)-[e:HAS_ROAD]->(b:LocationNode)
            WHERE a.type = 'Settlement' AND e.path <> '' AND e.path IS NOT NULL
            RETURN a.id, a.name, b.id, b.name, e.travel_cost, e.path
            ORDER BY a.id, b.id LIMIT 1
            """
        ):
            path = json.loads(r[5])
            start_journey(
                "courier_demo", "A royal courier", r[0], r[2],
                minutes_total=max(60, int(r[4] or 240)), path=path,
            )
            journeys = _load_journeys(hydrate=False)

    # The tick never blocks on an LLM again — the drama engine narrates
    # inline (canned) and background work rides the ambient queue.
    idle = None
    events.extend(drain_ambient())

    # Matured news no longer lands as a banner (2026-09-23): deaths and war
    # news go through the word door (db/word.py) — by a servant's mouth or
    # by the post — and these passes only hand it any news still waiting
    # there. They return no lines.
    try:
        from db import death_narrative
        events.extend(death_narrative.world_news_for_player(_conn))
    except Exception as e:
        print(f"[tick] news pass skipped: {e}")

    try:
        from db import war_engine
        events.extend(war_engine.news_for_player(_conn))
    except Exception as e:
        print(f"[tick] war news pass skipped: {e}")

    # Journey interrupt for the client's runner: a stop to play, an event to
    # face, or the arrival itself. Never emit an interrupt for a player id
    # that changed during the tick / day pass.
    journey_interrupt = None
    if was_travelling and not _player_changed:
        j_now = next(
            (x for x in journeys if x.get("v") == 2 and x.get("is_player")), None)
        if j_now is None:
            # Completed this tick — hand the runner its arrival nav.
            try:
                import player_api

                pid = player_api._player()[0]
                chain, _p = player_api._player_chain(pid)
                journey_interrupt = {
                    "kind": "arrival",
                    "arrival": {
                        "name": chain[0]["name"] if chain else "your destination",
                        "nav": player_api._nav_from_chain(chain),
                        "briefing": _arrival_scratch.pop("briefing", []) or [],
                    },
                }
            except Exception as e:
                print(f"[tick] arrival interrupt skipped: {e}")
                journey_interrupt = {"kind": "arrival", "arrival": None}
        elif j_now.get("pending_event"):
            # Hand the client the full scene: title, narration, chips.
            try:
                from db import travel_events
                journey_interrupt = {
                    "kind": "event",
                    "event": travel_events.describe(_conn, j_now, j_now["pending_event"]),
                }
            except Exception as e:
                print(f"[tick] event describe failed: {e}")
                journey_interrupt = {"kind": "event", "event": j_now["pending_event"]}
        elif j_now.get("state") == "at_stop":
            journey_interrupt = {
                "kind": "stop",
                "stop": journey_runtime.current_stop(j_now),
                "leg": j_now.get("leg_index", 0) + 1,
                "provisions": j_now.get("provisions", 0),
            }

    hour = new_time // 60
    minute = new_time % 60
    out = {
        "date": str(new_date),
        "time": f"{hour:02d}:{minute:02d}",
        "moved": moved,
        "events": events,
        "idle_action": idle,
        "travellers": current_journey_positions(),
        "journey_interrupt": journey_interrupt,
    }
    # The sea's own news with its KIND (storm / ashore / pirates), for the client to read as flags.
    try:
        from db import passage as _passage_news
        _sn = _passage_news.sea_news(events)
        if _sn:
            out["sea_news"] = _sn
    except Exception as e:
        print(f"[tick] sea news skipped: {e}")
    # The end outranks the line going on: a house that ended in this tick shows
    # its end screen, never a succession left pending from earlier in it.
    try:
        _go_after = death_narrative.game_over_payload(_conn)
        if _go_after:
            _cancel_arrival_prep("game_over")
            out["game_over"] = _go_after
    except Exception:
        _go_after = None
    try:
        from db import heir as _heir_mod
        _succ_after = _heir_mod.pending(_conn)
        if _succ_after is not None and not _go_after:
            _cancel_arrival_prep("succession_pending")
            out["succession"] = _succ_after
    except Exception:
        pass
    # An occupied wait colours the stride (deed epic M5): LLM-free drift,
    # note-taking, and the interrupt verdict land on the way out.
    try:
        from db import pastime_engine
        pastime_engine.on_tick(_conn, minutes, events, out)
    except Exception as e:
        print(f"[tick] pastime pass skipped: {e}")
    # THE WAIT IS WHERE THE LORD'S BARS SHOW. /api/tick is the only endpoint
    # the client's wait goes through, so the six bars and whatever his body
    # just did to him ride out on it. The body check is idempotent per
    # crossing (needs.player_body_check holds the arming flags), so the
    # deed lane calling post_tick and then attaching its own payload cannot
    # double-fire a collapse.
    try:
        import player_needs as _pn_tick
        _pn_tick.attach(_conn, out)
    except Exception as e:
        print(f"[tick] player needs skipped: {e}")
    try:
        from db import weather, rider_fog
        _w = weather.viewer_weather(_conn, rider_fog.player_id(_conn))
        if _w is not None:
            out["weather"] = _w
        _wm = weather.weather_map(_conn)
        if _wm is not None:
            out["weather_map"] = _wm
    except Exception as exc:
        print(f"[weather] tick skipped: {exc}")
    return out


@router.get("/api/world/journeys")
def get_journeys(debug: bool = False):
    """Exact positions of the travellers the lord may see on the roads (his
    county and its neighbours), masked by what he knows; ?debug=1 (the
    Settings "Debug mode") shows everyone, named."""
    return {"travellers": current_journey_positions(debug=debug)}


@router.get("/api/world/journey_route/{char_id}")
def get_journey_route(char_id: str, debug: bool = False):
    """The road ahead of one traveller and where it ends — ONLY when the fog
    allows it (debug, or shown AND known AND on a public trip), re-decided
    here by the same mask the map list came from. Anything else, an unknown
    id included, gets the same empty answer: no hint either way."""
    from db import rider_fog

    empty = {"path": [], "to_name": None}
    rows = _positioned_journeys()
    for r in rider_fog.mask(_conn, None, rows, debug=debug):
        if r.get("character_id") != char_id:
            continue
        if not r.get("route"):
            return empty
        src = next((p for p in rows if p["character_id"] == char_id), None)
        if src is None:
            return empty
        return {"path": rider_fog.path_ahead(src["_j"].get("path"),
                                             (src.get("position") or {}).get("t", 0.0)),
                "to_name": r.get("to_name")}
    return empty
