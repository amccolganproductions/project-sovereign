"""opening_pace.py - the opening days breathe (user 2026-11-24: 'I am getting bombarded with
various accusations as soon as the game starts').

1066-01-01 is a Monday (the council) and the 1st (the monthly account), and the first pulse used
to strike all of it at once. The PACE spaces the news, never cuts it - everything keeps its own
date in the record, a charge laid on day one still SAYS day one:

  Day 1            the valet's introduction, the council's opening hook, and the family and
                   household who seek the lord of their own accord. The account strikes silently
                   (numbers); no household charge, courier or walk-up comes.
  Day 2 from 09:00 the account's news: the steward's books, then at most ONE visit a day.
  Days 2-4         household charges, couriers and petitioners: at most one visit a day (one
                   counter, matters_state['opening_pace'], read by every door that sends one).
  Day 5 on         the normal rhythm.

The holds the opening already had (the January letter, the elbow's six hours, the walk-up holds)
are RE-ANCHORED to Day 2 09:00 (`anchor`), not bypassed. Keyed from db/world_start.py's date (a
leaf: never import population_engine on a tick path). An old world, a loaded mid-game save and a
probe on a later date are far past day 5: every call is a cheap arithmetic no-op there.
"""
from db.world_start import START_DATE

NEWS_MIN = 9 * 60            # the account's news from 09:00 on day 2
PACED_DAYS = (1, 2, 3)       # day indexes 1..3 = days 2-4: one visit a day
LAST_DAY = 4                 # day index 4 = day 5: normal


def day_index(now_min):
    """0 on the world's first day, 1 on the second, ..."""
    return int(now_min) // 1440 - START_DATE.toordinal()


def news_open():
    """The absolute minute the account's news opens: day 2, 09:00."""
    return (START_DATE.toordinal() + 1) * 1440 + NEWS_MIN


def end_min():
    """The absolute minute the pace is over: the start of day 5."""
    return (START_DATE.toordinal() + LAST_DAY) * 1440


def active(now_min):
    return 0 <= day_index(now_min) < LAST_DAY


def closed(now_min):
    """True from the world's first minute until day 2, 09:00: no news walks up."""
    return 0 <= day_index(now_min) and int(now_min) < news_open()


def anchor(now_min):
    """The minute a hold's own length counts from: now, but not before day 2, 09:00."""
    return news_open() if closed(now_min) else int(now_min)


STAGE_MIN = 120              # a walk-up set out holds the day's visit this long, delivered or not
_STAGED = {"day": -1, "until": 0}      # in memory only: a reload or a fizzled walk-up spends nothing


def _state(conn):
    from db import matters
    ms = matters.load_matters_state(conn)
    return ms, dict(ms.get("opening_pace") or {})


def gate(conn, now_min, who=""):
    """May a paced visit (a household charge, a courier, a petitioner, an officer's walk-up)
    start now? `who` 'elbow' is the steward's opening books, which come first on day 2."""
    now_min = int(now_min)
    if not active(now_min):
        return True
    if closed(now_min):
        return False
    idx = day_index(now_min)
    if idx not in PACED_DAYS:
        return True
    if who != "elbow" and idx == 1:
        try:
            from db import finance_elbow
            if finance_elbow.opening_waiting(now_min, conn):
                return False             # the steward's books are awaited: they come first
        except Exception as exc:
            print(f"[opening_pace] elbow wait unread: {exc}")
    if _STAGED["day"] == idx and now_min < _STAGED["until"]:
        return False                     # a walk-up is on its way: the day's one visit is out
                                         # (the elbow's own too, R3-P8: no second officer's ask)
    try:
        st = _state(conn)[1]
        return int(st.get("day") or -1) != idx or int(st.get("n") or 0) < 1
    except Exception as exc:
        print(f"[opening_pace] counter unread (a visit allowed): {exc}")
        return True


def staged(now_min):
    """A paced walk-up has set out: the day's visit is held for it (in memory, STAGE_MIN) but NOT
    yet spent - `made` spends it at DELIVERY, so a fizzled or reloaded walk-up costs nothing."""
    idx = day_index(now_min)
    if idx in PACED_DAYS:
        _STAGED["day"], _STAGED["until"] = idx, int(now_min) + STAGE_MIN


def carry_to(conn, now_min, hold_min=0, waiting=True):
    """A hold ran out on a paced day whose one visit is spent (it was gated out, not forgotten):
    the minute it is CARRIED to - the next day's 09:00 plus its own length - or None to let it go
    as it would (no pace, or the day's visit still free)."""
    now_min = int(now_min)
    idx = day_index(now_min)
    if idx not in PACED_DAYS or closed(now_min):
        return None
    try:
        st = _state(conn)[1]
    except Exception as exc:
        print(f"[opening_pace] counter unread (no carry): {exc}")
        return None
    spent = int(st.get("day") or -1) == idx and int(st.get("n") or 0) >= 1
    if not spent and _STAGED["day"] == idx and now_min < _STAGED["until"]:
        spent = True                     # R3-P8: the day's visit is IN FLIGHT: it holds every door
    if not spent and waiting and idx == 1:
        try:
            from db import finance_elbow
            spent = bool(finance_elbow.opening_waiting(now_min, conn))   # the steward's books come first
        except Exception as exc:
            print(f"[opening_pace] elbow wait unread (no carry): {exc}")
    if spent:
        return (START_DATE.toordinal() + idx + 1) * 1440 + NEWS_MIN + int(hold_min)
    return None


def made(conn, now_min):
    """A paced visit was DELIVERED: today's one is spent. One short write, outside any txn."""
    now_min = int(now_min)
    idx = day_index(now_min)
    if idx not in PACED_DAYS:
        return
    _STAGED["day"], _STAGED["until"] = -1, 0
    try:
        from db import matters
        ms, st = _state(conn)
        n = int(st.get("n") or 0) + 1 if int(st.get("day") or -1) == idx else 1
        ms["opening_pace"] = {"day": idx, "n": n}
        matters.save_matters_state(conn, ms)
    except Exception as exc:
        print(f"[opening_pace] counter not written: {exc}")
