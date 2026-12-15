"""lord_day.py - the lord's day, driven from the idle pulse.

In normal play nothing calls /api/tick (a 10-19 session: 163 idle pulses, zero
ticks), so three things that live on the tick path never happened:

  * The opening day. Worlds open on 1066-01-01, an account day. finance_engine's
    daily_pass runs at a midnight crossing, and at its cursor-0 rule it would
    start from "yesterday" - the January account would never be struck and the
    steward's account letter never come. Called ONCE with today's ordinal while
    its cursor is 0 it strikes 1 Jan correctly; its own cursor then carries on.
    It is struck in the BACKGROUND while the intro plays (start_opening, below);
    the pulse only starts it if nothing has, and never waits for it.
  * The daily word (daily_word.pass_), the page's word of the day.
  * The walk-up beats: finance_elbow.pass_ (the steward when something falls
    due) and petitions.pass_ (a petitioner). post_tick and the Span's landing
    still call them; this is the pulse's turn.

The beats are offered only when the lord is free (no Span, no parley, no sitting,
no pastime, not sneaking) and at most one per BEAT_GAP_MIN of world time.

pass_(conn, events, now_min) -> {"opening": bool, "word": bool, "beat": ...}
Every step is best-effort: a failure prints what it skipped and the rest runs.
"""

BEAT_GAP_MIN = 90
_last_beat = {"min": -10 ** 9}


def _player_id(conn):
    res = conn.execute("MATCH (p:Character) WHERE 'Player' IN p.roles "
                       "RETURN p.id ORDER BY p.id LIMIT 1")
    return res.get_next()[0] if res.has_next() else None


def _busy(conn):
    """True when ANY guard trips - or cannot be read (an unread guard is busy)."""
    try:
        from db import needs
        if needs.SPAN_SUSPEND:
            return True
    except Exception as exc:
        print(f"[lord_day] span flag unread, treated as busy: {exc}")
        return True
    try:
        from db import span_engine
        if span_engine.is_open(conn):
            return True
    except Exception as exc:
        print(f"[lord_day] span read failed, treated as busy: {exc}")
        return True
    try:
        pid = _player_id(conn)
    except Exception as exc:
        print(f"[lord_day] player read failed, treated as busy: {exc}")
        return True
    if not pid:
        return True
    try:
        import parley_session as ps
        if ps.player_parley_busy() or ps.multi_live(pid) or ps.formal_state().get("live"):
            return True
    except Exception as exc:
        print(f"[lord_day] parley read failed, treated as busy: {exc}")
        return True
    try:
        from db import pastime_engine
        if pastime_engine.active(conn):
            return True
    except Exception as exc:
        print(f"[lord_day] pastime read failed, treated as busy: {exc}")
        return True
    try:
        from db import sneak_state
        if sneak_state.is_sneaking(conn, pid):
            return True
    except Exception as exc:
        print(f"[lord_day] sneak read failed, treated as busy: {exc}")
        return True
    return False


OPENING_HOLD_MIN = 360        # the steward keeps the January letter six game hours


def hold_account_letter(conn, now_min, day_ord=None):
    """The opening of the books: the account letter the strike just minted is
    kept back for the steward to hand over in person (finance_elbow). Returns
    the held letter id, or "" (no steward / no letter: it goes to the desk).
    `day_ord`: only a letter sealed on that day (the strike's own; never an older
    or later month's letter still queued)."""
    from db import finance_engine, post_engine
    pid = _player_id(conn)
    if not pid:
        return ""
    state = finance_engine._load_state(conn)
    stewards = {str((v or {}).get("cid") or "") for v in (state.get("steward") or {}).values()}
    stewards.discard("")
    stewards.discard(pid)
    if not stewards:
        return ""
    best = None
    for l in post_engine.all_letters(conn):
        if (l.get("recipient_cid") == pid and l.get("sender_cid") in stewards
                and l.get("state") == "queued" and l.get("origin") == "instrument"
                and l.get("intent") == "news" and not l.get("held_for")
                and (day_ord is None or int(l.get("sent_minute") or 0) // 1440 == int(day_ord))):
            if best is None or (int(l.get("sent_minute") or 0), l["id"]) > (
                    int(best.get("sent_minute") or 0), best["id"]):
                best = l
    if best is None:
        return ""
    best["held_for"] = best["sender_cid"]
    from db import opening_pace
    # RE-ANCHORED (opening pace): the six hours run from the account's news, day 2 at 09:00
    best["held_until"] = opening_pace.anchor(now_min) + OPENING_HOLD_MIN
    post_engine.save_letter(conn, best)
    try:
        from db import finance_elbow
        finance_elbow.note_letter_hold(best["held_until"])    # the pace's carry looks at it near its run-out
    except Exception as exc:
        print(f"[lord_day] held letter note skipped: {exc}")
    return best["id"]


def _now_or_start(conn):
    """The world's clock (absolute minutes); the start day's midnight when it is unread."""
    try:
        from db import drama_engine
        now = int(drama_engine.now_abs(conn) or 0)
    except Exception:
        now = 0
    if now <= 0:
        from db.world_start import START_DATE
        now = START_DATE.toordinal() * 1440
    return now


# ---------------------------------------------------------------------------
# THE OPENING DAY, STRUCK IN THE BACKGROUND (bug 20261124-171901: a new game's first click froze
# ~15-19 s while every realm's January account was struck inline on the pulse; PLAN_I, user 11-24).
# The intro sends no pulse and the clock does not move under it, so once its slides are loaded the
# slideshow posts /api/player/intro/slides-loaded, which starts the strike on the day-pass worker
# (tick_engine.schedule_opening; not at the intro's open: it fought the slides' own loading, bug
# 20261125-180309),
# under the same guard discipline as a monthly pass. The pulse never strikes inline: cursor 0 ->
# start_opening and return at once; out["opening"] rides the first pulse after the job is done.
# strike_opening is the ONE place cursor 0 is struck (the job, and a day pass whose finance step
# finds cursor 0: tick_engine._run_day_passes_impl), and it re-checks the cursor under the guard
# (bugs-1121b A: the opening account is never struck twice).
# ---------------------------------------------------------------------------
import threading as _threading

_STRIKE_LOCK = _threading.Lock()   # held for a strike's whole length (the guard is let go between
                                   # its phases, R4, while the cursor still reads 0 in Kuzu)
_OPENING = {"done": False, "failed_at": -10 ** 9}
_DONE_LOCK = _threading.Lock()
OPENING_RETRY_S = 60.0             # a strike that failed is not started again for this long


def take_opening_done():
    """True ONCE after a strike of cursor 0 finished (pass_ reports it as out["opening"])."""
    with _DONE_LOCK:
        done, _OPENING["done"] = _OPENING["done"], False
    return done


def _seed_opening_revel(conn, day_ord):
    """Idempotent fallback for saves forged before Day 1's New Year revel was
    seeded at world-gen: mint 1 Jan's secular hall revel inside the background
    opening strike, never on the click path."""
    import datetime as _dt
    from db import holy_day, moot_session, religion_ceremonies
    import player_api
    g_date = _dt.date.fromordinal(int(day_ord))
    if not holy_day.is_new_year(g_date):
        return 0
    pid = _player_id(conn)
    if not pid:
        return 0
    fort = moot_session.seat_fort_of_county(conn, player_api.primary_seat(conn, pid)[1])
    if not fort:
        r = conn.execute(
            "MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS]->"
            "(:LocationNode)<-[:LOCATED_IN]-(c:Character {id: $p}) "
            "RETURN f.id ORDER BY f.id LIMIT 1", {"p": pid})
        fort = r.get_next()[0] if r.has_next() else None
    if not fort:
        return 0
    return religion_ceremonies.seed_new_year_revel(conn, fort, g_date)


def strike_opening(conn, events, now_min=None, day_ord=None, reason=""):
    """Strike cursor 0, then the two steps an opening runs at once: the January letter held for
    the steward and the officers' asks restamped (both anchored to day 2 09:00 on day one,
    opening_pace.anchor); the docket's caches dropped (matters.bump_epoch). The CALLER holds the
    day-pass guard (tick_engine._run_opening / run_day_passes). -> True when it struck."""
    import time as _t
    if not _STRIKE_LOCK.acquire(blocking=False):
        print(f"[lord_day] opening day ({reason}): a strike is already running; not twice")
        return False
    t0 = _t.monotonic()
    try:
        from db import finance_engine, post_engine
        if int(finance_engine._load_state(conn).get("day") or 0) != 0:
            return False                       # struck already: never twice
        now_min = int(now_min) if now_min else _now_or_start(conn)
        day = int(day_ord) if day_ord else now_min // 1440
        clock0 = int(post_engine._now_abs(conn) or 0)
        try:
            finance_engine.daily_pass(conn, day, events)
        except Exception as exc:
            _OPENING["failed_at"] = _t.monotonic()
            print(f"[lord_day] opening day ({reason}) not struck: {exc}")
            return False
        try:
            import tick_engine
            conn = tick_engine.dp_live_conn(conn)     # a save mid-strike may have reopened it
        except Exception:
            pass
        if int(finance_engine._load_state(conn).get("day") or 0) == 0:
            _OPENING["failed_at"] = _t.monotonic()
            print(f"[lord_day] opening day ({reason}): the cursor did not move")
            return False
        # The strike's letters are sealed on the world clock as it stood WHEN THEY WERE WRITTEN:
        # read it again after the pass (review N-I 5: a Wait across midnight during the strike),
        # and accept either day.
        clock1 = int(post_engine._now_abs(conn) or 0) or clock0
        held = ""
        try:
            held = hold_account_letter(conn, now_min, day_ord=(clock1 // 1440 if clock1 > 0 else None))
            if not held and clock0 > 0 and clock0 // 1440 != clock1 // 1440:
                held = hold_account_letter(conn, now_min, day_ord=clock0 // 1440)
        except Exception as exc:
            print(f"[lord_day] account letter hold skipped: {exc}")
        # The officers' first asks are held for them to raise in person
        # from THIS minute (the strike read the month's own clock).
        try:
            from db import finance_elbow
            finance_elbow.restamp_holds(conn, now_min, opening=bool(held))
        except Exception as exc:
            print(f"[lord_day] elbow holds restamp skipped: {exc}")
        try:
            _seed_opening_revel(conn, day)
        except Exception as exc:
            print(f"[lord_day] opening revel seed skipped: {exc}")
        try:
            from db import matters
            matters.bump_epoch()       # a pulse during the strike cached the empty docket
        except Exception as exc:
            print(f"[lord_day] docket refresh skipped: {exc}")
        with _DONE_LOCK:
            _OPENING["done"] = True
        print(f"[lord_day] opening day struck in the background ({reason}) in "
              f"{_t.monotonic() - t0:.1f} s; letter {held or '-'} held for the steward")
        return True
    finally:
        _STRIKE_LOCK.release()


def start_opening(conn, reason, now_min=None, events=None):
    """The one door to the opening strike. -> "done" (struck already), "running" (queued or
    running), "started" (queued now), "busy" (a Span, a failure moments ago, an unread cursor).
    In sync mode (probes, SOVEREIGN_SYNC_DAY_PASSES) the strike runs here, so callers keep their
    order: -> "done" when it struck. `now_min`: the pulse's minute; omitted, the job reads the clock."""
    import time as _t
    from db import finance_engine, needs
    try:
        if int(finance_engine._load_state(conn).get("day") or 0) != 0:
            return "done"                      # the cheap read: every later call stops here
    except Exception as exc:
        print(f"[lord_day] opening cursor unread: {exc}")
        return "busy"
    if needs.SPAN_SUSPEND:
        return "busy"                          # the Span's own day pass strikes it
    if _t.monotonic() - _OPENING["failed_at"] < OPENING_RETRY_S:
        return "busy"
    import tick_engine

    def job(c, evs):
        if needs.SPAN_SUSPEND:
            print(f"[lord_day] opening day ({reason}) left to the Span")
            return
        strike_opening(c, evs, now_min=now_min, reason=reason)

    if not tick_engine.schedule_opening(job, conn, events):
        return "running"
    if not tick_engine.ASYNC_DAY_PASSES:
        try:
            return "done" if int(finance_engine._load_state(conn).get("day") or 0) != 0 else "busy"
        except Exception:
            return "busy"
    return "started"


def pass_global(conn, events, now_min):
    """The global half of the lord's day (steps 1, 1b, 2): opening-day account
    strike, lapsed officer-ask hold sweep, and the daily word. Runs in every
    bubble that reached the player id (fort, town, inn, wild)."""
    out = {"opening": False, "word": False}
    now_min = int(now_min)

    # 1. The opening day: the account, once, in the background (start_opening; never inline here).
    # The first pulse after the strike finished reports it.
    try:
        start_opening(conn, "pulse", now_min=now_min, events=events)
        if take_opening_done():
            out["opening"] = True
    except Exception as exc:
        print(f"[lord_day] opening day skipped: {exc}")

    # 1b. An officer's ask never raised in person goes to the docket when its
    # hold lapses (cheap: reads the state only when a hold is due).
    try:
        from db import finance_elbow
        finance_elbow.sweep_holds(conn, now_min)
    except Exception as exc:
        print(f"[lord_day] elbow hold sweep skipped: {exc}")

    # 2. The page's word of the day.
    try:
        from db import daily_word
        out["word"] = bool(daily_word.pass_(conn, events, now_min))
    except Exception as exc:
        print(f"[lord_day] daily word skipped: {exc}")
    return out


def pass_walkups(conn, events, now_min):
    """The walk-up half of the lord's day (step 3): steward's elbow asks and
    petitions. Stays in the fort bubble (amends R11)."""
    now_min = int(now_min)
    # 3. The walk-up beats. The opening day's books are let past the gap: a
    # petition that walked up in the page's wake must not keep the steward
    # (and the ask he alone can explain) waiting an hour and a half.
    gap_ok = now_min - _last_beat["min"] >= BEAT_GAP_MIN
    opening = False
    try:
        from db import finance_elbow
        opening = finance_elbow.opening_waiting(now_min)
    except Exception as exc:
        print(f"[lord_day] opening wait unread: {exc}")
    if not gap_ok and not opening:
        return None
    if _busy(conn):
        return None
    for name, mod in (("elbow", "finance_elbow"), ("petition", "petitions")):
        if not gap_ok and name != "elbow":
            continue
        try:
            module = __import__(f"db.{mod}", fromlist=["pass_"])
            if module.pass_(conn, events, now_min):
                _last_beat["min"] = now_min
                return name
        except Exception as exc:
            print(f"[lord_day] {name} skipped: {exc}")
    return None


def pass_(conn, events, now_min):
    out = pass_global(conn, events, now_min)
    out["beat"] = pass_walkups(conn, events, now_min)
    return out
