"""
religion_calendar.py — holy days, service slots and feasts. Pure functions.

All dates are FIXED Julian month/day in v1 — Easter is pinned to April 16
(the real 1066 date) every year, the Eids to fixed spring/summer dates.
Movable computus and the 354-day lunar drift are a v2 data upgrade: add
{"movable": true} to a festival and teach resolve_feast_date() the math —
no schema, no engine change. Fixed dates keep the probes trivial ("advance
to Dec 25, assert the beat exists") and catch-up idempotent.

Weekday ints are Python date.weekday(): 0=Monday .. 6=Sunday.
"""
import datetime

from db import religion_catalog as catalog


def service_slot(rel_id):
    """(weekday, hour) of the faith's weekly office, or None (pagan faiths
    keep seasonal rites, not a weekly day)."""
    hd = catalog.get(rel_id)["holy_days"]
    if hd.get("weekly_day") is None or hd.get("service_hour") is None:
        return None
    return (hd["weekly_day"], hd["service_hour"])


def is_service_day(rel_id, day):
    """day: datetime.date"""
    slot = service_slot(rel_id)
    return slot is not None and day.weekday() == slot[0]


def feasts_for(rel_id, day):
    """The faith's festivals falling on this date (usually 0 or 1)."""
    hd = catalog.get(rel_id)["holy_days"]
    return [f for f in hd.get("festivals", [])
            if f["month"] == day.month and f["day"] == day.day]


def feasts_on(day):
    """[(religion_id, feast_def)] across every live faith, that date."""
    out = []
    for rid, entry in sorted(catalog.CATALOG.items()):
        if entry["legacy"] and entry["secret_only"]:
            continue
        for f in feasts_for(rid, day):
            out.append((rid, f))
    return out


def next_feast(rel_id, day, horizon_days=400):
    """(date, feast_def) of the faith's next festival strictly after `day`."""
    hd = catalog.get(rel_id)["holy_days"]
    festivals = hd.get("festivals", [])
    if not festivals:
        return None
    best = None
    for f in festivals:
        for year in (day.year, day.year + 1):
            try:
                d = datetime.date(year, f["month"], f["day"])
            except ValueError:
                continue
            if d > day and (best is None or d < best[0]):
                best = (d, f)
    if best and (best[0] - day).days <= horizon_days:
        return best
    return None


def resolve_feast_date(year, feast):
    """v2 seam for movable feasts; today every festival is fixed."""
    return datetime.date(year, feast["month"], feast["day"])
