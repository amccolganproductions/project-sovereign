# PLACEHOLDER — Schedule epic: worship, and the shape of a day

**Status: NOT STARTED. Not scoped, not committed to.** Written 2026-08-02 so the
finding below is not lost. Nothing here is a decision.

## The finding that prompted it

`db/religion_calendar.py` already answers, exactly and per faith:

| function | gives you |
|---|---|
| `service_slot(rel_id)` | `(weekday, hour)` of the weekly office, or `None` |
| `is_service_day(rel_id, day)` | is today that day |
| `feasts_for(rel_id, day)` | the faith's festivals on that date |
| `feasts_on(day)` | every live faith's festivals on that date |
| `next_feast(rel_id, day)` | the next one coming |

The data behind it is real and per-faith — Catholics and Orthodox on Sunday at
09:00, Sunni at Friday noon, Jews on Saturday, Norse and Slavic on **Thursday at
17:00** (Thor's day, Perun's day, an evening rite as the light fails), Bogomils on
Sunday at **20:00** after dark with the doors shut, the Sisters of the Moon on
**Monday at 21:00** when she is actually in the sky. Tengrism has no weekly day at
all — the Sky keeps no calendar.

**And almost nobody uses it.** `db/schedule_model.py:562` opens `if is_clergy:`, and
the `service_slot` lookup lives inside that branch (~line 578). It is the ONLY place
in `resolve_schedule` that consults it. Every other branch — `is_council`,
`is_noble`, `is_field`, and the ordinary-soul fallthrough — never asks what day it
is for their faith.

So: **the priest leads an office that no one attends.** On Thursday at 17:00 in a
Slavic village the volkhv is "Leading the holy office" and every other soul in the
county is at the plough, in the hall, or at supper. The one weekly moment the whole
settlement should visibly share is currently a solo activity.

(Feasts are in better shape — `main.py` reads `feasts_for` into the volatile
`time_line` so souls *talk* about the day. They still do not *change what they do*.)

## What an epic here would have to answer

Roughly in order of how much they'd change:

1. **Attendance.** Who goes? Everyone of that faith in range of a church/kapishche/
   masjid, or a rolled subset by piety? `piety_traits` and the `fervor` number
   (Catholic 70-ish, Slavic 65…) already exist and are unused for this.
2. **Where.** `schedule_model` already finds the settlement's religious building by
   charter subcategory and by name. `religion_catalog[rid]["buildings"]` gives the
   per-faith names (Hof, Kapishche, Masjid, Synagogue, Meeting House), and
   `castle_chapel` gives the in-castle room. Which do household souls use — the
   castle chapel or the parish church?
3. **Duration and displacement.** An office is not instantaneous. It must push
   meals, duties and the council out of the way, which means it interacts with
   `CASTLE_DAY`, `CASTLE_MEAL_HOURS` and `castle_time_activity` (main.py:3399) — and
   with `world_clock`, since travel to the church costs minutes.
4. **The minority problem.** A Jewish or Muslim household inside a Catholic county
   keeps a different day entirely. That is a feature (it is visible, and it is how
   `dhimmi_tolerance` becomes a thing you can watch rather than a doctrine flag) —
   but it means attendance cannot be a county-wide switch.
5. **Bogomils, who worship in SECRET.** `commonly_secret` is in their `special`
   list, their gathering hall is a plain room, and their hour is after dark. A
   schedule that sends them visibly to a service breaks the one faith whose whole
   character is not being seen. Same question for anyone with a `SECRETLY_FOLLOWS`
   edge — do they keep two calendars?
6. **Exemptions.** `MEAL_EXEMPT` already exists for cooks and porters who cannot
   stop. Worship needs the same list, or the kitchen empties at supper-time on a
   Thursday.
7. **Does the player feel it?** A held office is only worth building if the lord can
   walk into it, be seen to attend or be seen to skip, and have that remembered.
   Otherwise it is scenery. That probably wants a hook into piety/opinion.

## Known traps (from the memory index)

- `resolve_schedule` **hides indoor castle duties** — `castle_time_activity` is the
  one oracle for duty/body/roster (NPC body-awareness epic, 2026-07-19). Any worship
  lane must go through that oracle, not around it.
- Nights are quiet **by design** (castle overhaul). A 20:00 Bogomil service and a
  21:00 Moon rite both land in that quiet window on purpose — check what the idle
  engine does there before adding traffic.
- All festival dates are **fixed Julian** in v1 (Easter pinned to Apr 16). Movable
  computus is a v2 data upgrade — `{"movable": true}` plus math in
  `resolve_feast_date()`, no schema change. Do not let a schedule epic accidentally
  depend on fixed dates.

## Cheapest first slice, if it is ever picked up

Congregation attendance for **castle household souls only**, on their own faith's
`service_slot`, walking to `castle_chapel` — one branch in `castle_time_activity`,
no new data, and it makes the office visible to the player on day one because the
lord lives there. Everything above can wait behind that.
