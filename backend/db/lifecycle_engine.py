"""
The lifecycle engine (death & succession epic, M3+M4): the daily rolls that
make the world mortal and fertile — old age, illness, and childbirth. Violent
deaths (duels, poison, roads) live with their own machinery and only route
through _safe_kill here.

Doctrine:
  * One pass per CALENDAR DAY crossed, iterating missed days (end-scene can
    skip days without a tick; noble_travel's jump-cursor bug is not
    inherited). Cursor persisted on GameState.lifecycle_state.
  * Keyed crc32 dice only (h01(purpose|cid|day)) — order-independent,
    restart-safe, probe-replayable. No RNG streams, no wall clock.
  * Every death funnels through death_engine.kill via _safe_kill, which
    honors the parley guard. The player is exposed to old age and illness
    ONLY (memento mori); poison/duels/roads cannot reach him in v1.
  * Deaths telegraph: most natural deaths route through a sickbed first
    ("X has taken gravely ill" ... days pass ... the fatal roll), giving
    kin, funerals and the player their warning window.
"""
import json
import math
import random
import sys
import zlib
from datetime import date as _date_cls

from db.ages import INFANT_AGE
from db.level_up import level_up_child

# --- Old age (Gompertz hazard; annual prob of death by natural causes) ---
OLD_AGE_MIN_AGE = 50      # below this, old age never rolls
Q60_ANNUAL = 0.02         # annual hazard at age 60
GOMPERTZ_B = 0.11         # hazard roughly doubles every ~6.3 years
Q_ANNUAL_CAP = 0.50       # ceiling (age ~90+ lives on h01's charity)
DIRECT_DEATH_FRAC = 0.15  # share of natural deaths striking with no warning

# --- Illness (the deathbed-warning channel) ---
ILL_EPISODE_MULT = 2.1    # took-ill incidence vs routed hazard
SICK_DAYS = 5             # first sickbed window (apply_gravely_ill default)
SICK_LINGER_DAYS = 4      # each 'linger' extends by this
SICK_DIE_BASE = 0.08
SICK_DIE_PER_YEAR_OVER_40 = 0.007     # age loading
SICK_DIE_PER_HEALTH_UNDER_40 = 0.004  # frailty loading (health post-hit)
SICK_DIE_MIN, SICK_DIE_MAX = 0.05, 0.65
SICK_LINGER_P = 0.15
SICK_RECOVER_HEAL = 35    # health restored on recovery (cap 80), stress -10
LOW_HEALTH_ILL_P_DAY = 0.002  # unused (B1a): spontaneous illness onset now lives in db/conditions.py daily()

# --- Violence lethality (imported by drama_engine / travel_events) ---
DUEL_DEATH_P = 0.12
POISON_LETHAL_P = 0.35    # plot_attempt: doomed sickbed vs survivable
ROAD_DEATH_P = 0.05       # per wounded NPC when a bandit fight goes wrong;
                          # player journeys and party leaders are exempt

# --- Births ---
WIFE_MIN_AGE, WIFE_MAX_AGE = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN, 45
CONCEIVE_BASE_P_DAY = 0.0016   # young childless couple ~ 1 birth / 2.5 years
# Lovers are not a marriage bed: they roll ONCE A MONTH, not once a day, because
# their chances to be alone are counted in the month, not the night. An ACT the
# world actually staged (a consummated courtship, a tryst) rolls at CONSUMMATION_P
# there and then — that one is a night we watched happen, not an average.
LOVER_CONCEIVE_P_MONTH = 0.05
CONSUMMATION_P = 0.10
# The player's bed is never settled by a percentage while they are standing in
# it. A woman the player lies with conceives from the ACT — the lain-with roll —
# and from nothing else. The one exception is a player who waits out a month or
# more in a single stroke: nobody is watching those nights, so they are averaged
# like everyone else's (see PLAYER_ABSENT_DAYS).
PLAYER_ACT_P = 0.25     # the ONE constant (user 11-05: raised from 0.05; user 11-17: 0.20 -> 0.25)
# A COUPLING ended by a WITHDRAW (the man's choice, db/bind_gate.end_coupling)
# still carries a small risk: it rolls at the finish probability times this,
# through the same conception path, seeded apart (`|withdraw`).
WITHDRAW_CONCEPTION_FACTOR = 1 / 6
# The hidden trait "Fecund" (past_dealer.FECUND_MULT, once only at forge time) now counts in
# play: either parent having it multiplies the chance of THIS roll (user 11-05: x2; the forge's
# past_dealer.FECUND_MULT stays 1.5).
FECUND_CONCEPTION_MULT = 2.0
PLAYER_ABSENT_DAYS = 30
# A woman learns it in stages, and the WORLD learns it long after she does. The
# gap between knowing and showing is the whole drama: for two months she carries
# a certainty nobody can see, and may hide it, or use it, or dread its coming out.
#   < 2 months : nothing. She is tired, and food sits badly, and she thinks
#                nothing of it — she has been tired before.
#   2-3 months : she has missed her courses twice. She SUSPECTS, and is not
#                sure, and it is hers to tell or to keep. She would only breathe
#                it to someone she trusts.
#   3-5 months : she KNOWS. It still does not show — a lie she can hold, if she
#                needs to, and a bastard is exactly the kind of thing one needs to.
#   5+ months  : it SHOWS. Her body tells anyone with eyes, and her keeping of it
#                ends whether she wills it or not. (Three months would put a belly
#                on a woman who has barely one to show — five is when the world
#                could truly read it off her.)
SUSPECTS_MONTHS = 2
KNOWS_MONTHS = 3
SHOWS_MONTHS = 5
CONFIDE_MIN_TRUST = 40   # what it takes to tell you before she is certain
GESTATION_DAYS = 280
GESTATION_JITTER_D = 10        # keyed jitter on the due date
PREG_BUMP_ONSET_DAYS = 112     # 16 weeks: visible bump onset for body_bake
PREG_BUMP_STEP_DAYS = 14       # fortnightly quantization (OI-4773)
MATERNAL_DEATH_P = 0.015       # thematically load-bearing; a knob
TWINS_P = 0.02                 # a shared birth — matches worldgen's TWIN_CHANCE
# Past as Deeds D3 (R7): the labour that ends with no living child. Rolled at
# term on its own hash key (`still|<seed>`), so no existing child's identity
# shifts; a stillborn child is NEVER a Character node, only a private deed.
STILLBIRTH_P = 0.02
# The early months (before the belly shows, SHOWS_MONTHS): a per-day roll
# sized so ~12% of pregnancies are lost before they show (1 - (1 - p)^150).
MISCARRIAGE_P_DAY = 0.0009
MISCARRIAGE_MIN_DAYS = 14      # nothing is lost in the first fortnight
LOSS_STRESS = 30               # grief for a child lost (affect.feel, grave)

# --- Player foreshadowing (journal, once-ever per stage) ---
FORESHADOW_AGE_1 = OLD_AGE_MIN_AGE   # "you feel your years"
FORESHADOW_AGE_2 = 65                # "you have begun saying things twice"

# --- Plumbing ---
CATCHUP_MAX_DAYS = 30     # never grind more than a month in one tick

# The day the world opens: a copy of population_engine.START_DATE, held here as
# a literal for the same reason memory_hygiene holds one (importing that module
# pulls scipy in through db/bond_rules). It is only the FALLBACK for a world
# that never stamped its own `first_day` into the lifecycle state — every world
# stamps it on the pass that finds the cursor at zero (daily_pass).
_WORLD_START_ORD = _date_cls(1066, 1, 1).toordinal()

_ALTERS = [
    "ALTER TABLE Character ADD sick_until_day INT64 DEFAULT 0",
    "ALTER TABLE Character ADD sick_fate STRING DEFAULT ''",   # ''|'doomed'
    "ALTER TABLE Character ADD pregnant_due DATE",
    "ALTER TABLE Character ADD pregnant_by STRING DEFAULT ''",
    # The night itself, not just the reckoning of it. A woman knows when she is
    # due long before anyone can name the night she caught — but the WORLD needs
    # the night, to say how far gone she is, and therefore whether she yet knows.
    "ALTER TABLE Character ADD pregnant_since DATE",
    "ALTER TABLE GameState ADD lifecycle_state STRING DEFAULT ''",
    "ALTER TABLE GameState ADD pending_namings STRING DEFAULT ''",
]


def _invalidate_body(cid):
    if not cid:
        return
    try:
        from db import body_bake
        body_bake.invalidate(cid)
    except Exception:
        pass


def _ensure_pending_namings_col(conn):
    if conn is not None and conn.__dict__.get("_sov_ddl_pending_namings"):
        return
    try:
        conn.execute("ALTER TABLE GameState ADD pending_namings STRING DEFAULT ''")
    except Exception:
        pass
    if conn is not None:
        conn.__dict__["_sov_ddl_pending_namings"] = True


def _load_pending_namings(conn):
    _ensure_pending_namings_col(conn)
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.pending_namings")
        data = json.loads(row[0]) if row and row[0] else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_pending_namings(conn, data):
    _ensure_pending_namings_col(conn)
    try:
        conn.execute("MATCH (g:GameState) SET g.pending_namings = $v",
                     {"v": json.dumps(data) if data else ""})
    except Exception as exc:
        print(f"[lifecycle] pending_namings save skipped: {exc}")


def list_pending_namings(conn, *, heard_only=True):
    """Player newborns awaiting a chosen name (honouring no-omniscience)."""
    data = _load_pending_namings(conn)
    cands = sorted(c for c, rec in data.items()
                   if isinstance(rec, dict) and not rec.get("done")
                   and (not heard_only or rec.get("heard")))
    if not cands:
        return []
    alive = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": cands})}
    return [{
        "child_id": cid, "gender": data[cid].get("gender") or "",
        "mother_id": data[cid].get("mother_id") or "", "mother_name": data[cid].get("mother_name") or "",
        "suggested_first": data[cid].get("suggested_first") or "",
        "house_suffix": data[cid].get("house_suffix") or "",
        "dob": data[cid].get("dob") or "", "heard": bool(data[cid].get("heard")),
    } for cid in cands if cid in alive]


def mark_naming_heard(conn, child_id):
    """Flip heard=True for a pending player newborn once word arrives or seen."""
    data = _load_pending_namings(conn) if child_id else {}
    rec = data.get(child_id)
    if not isinstance(rec, dict) or rec.get("done") or rec.get("heard"):
        return False
    rec["heard"] = True
    _save_pending_namings(conn, data)
    return True


def _ensure_met(conn, a, b):
    if not _one(conn, "MATCH (x:Character {id: $a})-[:HAS_MET]-(y:Character {id: $b}) RETURN x.id ORDER BY x.id LIMIT 1",
                {"a": a, "b": b}):
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:HAS_MET]->(y)", {"a": a, "b": b})


def complete_naming(conn, child_id, first_name, godparent_id=""):
    """Apply the player's chosen forename (preserving house suffix), mint
    HAS_MET/KNOWS_NAME + portrait + naming deed, and optionally bind godparent."""
    clean = " ".join(str(first_name or "").strip().split())
    if not clean or len(clean) > 40:
        return {"ok": False, "error": "Please enter a valid name."}
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.dob, coalesce(c.is_dead, false)", {"id": child_id})
    if not row or row[2]:
        return {"ok": False, "error": "Child not found or no longer living."}
    old_name, dob = row[0] or "", row[1]
    data = _load_pending_namings(conn)
    rec = data.get(child_id) if isinstance(data.get(child_id), dict) else None
    suffix = (rec or {}).get("house_suffix") or ""
    if not suffix and old_name:
        suffix = next((sep + old_name.split(sep, 1)[1] for sep in (" of ", " de ") if sep in old_name), "")
        if not suffix and " " in old_name:
            suffix = " " + old_name.rsplit(" ", 1)[1]
    full_name = f"{clean}{suffix}"
    conn.execute("MATCH (c:Character {id: $id}) SET c.name = $n", {"id": child_id, "n": full_name})
    if rec is not None:
        rec.update({"done": True, "heard": True, "chosen_first": clean})
        _save_pending_namings(conn, data)
    g_row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    now_ord = g_row[0].toordinal() if (g_row and g_row[0]) else (dob.toordinal() if dob else 0)
    now_m = (now_ord * 1440 + int(g_row[1] or 0)) if (g_row and g_row[0]) else 0
    for fn in (
        lambda: (
            (prow := _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1"))
            and (_ensure_met(conn, prow[0], child_id) or __import__("db.name_knowledge", fromlist=["ensure_knows_name"]).ensure_knows_name(conn, prow[0], child_id, "kin", now_m))
        ),
        lambda: __import__("portrait_engine").enqueue(conn, child_id),
        lambda: now_ord and __import__("db.life_deeds", fromlist=["on_naming_plain"]).on_naming_plain(conn, child_id, now_ord),
        lambda: godparent_id and __import__("db.religion_ceremonies", fromlist=["set_baptism_godparent"]).set_baptism_godparent(conn, child_id, godparent_id),
    ):
        try:
            fn()
        except Exception:
            pass
    return {"ok": True, "child_id": child_id, "name": full_name}


def configure(conn):
    for stmt in _ALTERS:
        try:
            conn.execute(stmt)
        except Exception:
            pass


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _load_state(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.lifecycle_state")
    try:
        return json.loads(row[0]) if row and row[0] else {}
    except (TypeError, ValueError):
        return {}


def _save_state(conn, state):
    conn.execute("MATCH (g:GameState) SET g.lifecycle_state = $v",
                 {"v": json.dumps(state)})


def _main_module():
    import mainref
    return mainref.live_main()


def _safe_kill(conn, cid, cause, at_minute, events, killer_cid=""):
    """The one exit: honors the parley guard, passes main's live location
    mirror when it exists (probes and headless runs pass without it)."""
    m = _main_module()
    blocked = set(getattr(m, "active_parley_members", None) or []) if m else set()
    locations = getattr(m, "character_locations", None) if m else None
    from db import death_engine
    return death_engine.kill(conn, cid, cause, at_minute=at_minute,
                             locations=locations, events_out=events,
                             blocked=blocked, killer_cid=killer_cid)


def _q_annual(age):
    if age < OLD_AGE_MIN_AGE:
        return 0.0
    return min(Q_ANNUAL_CAP, Q60_ANNUAL * math.exp(GOMPERTZ_B * (age - 60)))


def _age_on(dob, day_ord):
    d = _date_cls.fromordinal(day_ord)
    return d.year - dob.year - ((d.month, d.day) < (dob.month, dob.day))


# ---------------------------------------------------------------------------
# The daily pass
# ---------------------------------------------------------------------------

def daily_pass(conn, today_ord, events):
    """Once per crossed calendar day; iterates missed days. Cheap no-op when
    the cursor is current."""
    from db import pass_memo as _pass_memo
    _pm_owner = _pass_memo.begin_pass()
    try:
        return _daily_pass_inner(conn, today_ord, events)
    finally:
        _pass_memo.end_pass(_pm_owner)


def _daily_pass_inner(conn, today_ord, events):
    state = _load_state(conn)
    cursor = int(state.get("day") or 0)
    if cursor >= today_ord:
        return 0
    if cursor == 0 and not state.get("first_day"):
        # The world's first reckoned day. The second-birthday catch-up reads
        # it: a birthday before the world existed cannot have been missed.
        state["first_day"] = today_ord
    if cursor == 0 or today_ord - cursor > CATCHUP_MAX_DAYS:
        skipped = max(0, today_ord - CATCHUP_MAX_DAYS - cursor) if cursor else 0
        cursor = today_ord - 1 if cursor == 0 else today_ord - CATCHUP_MAX_DAYS
        if skipped:
            print(f"[lifecycle] catch-up clamped; {skipped} days skipped")

    # Deferred (parley-guarded) deaths land before the day's new fates.
    m = _main_module()
    blocked = set(getattr(m, "active_parley_members", None) or []) if m else set()
    try:
        from db import death_engine
        death_engine.process_pending_deaths(
            conn, locations=getattr(m, "character_locations", None) if m else None,
            events_out=events, blocked=blocked)
    except Exception as exc:
        print(f"[lifecycle] pending drain skipped: {exc}")

    # A month or more crossed in ONE stroke means the player has not been living
    # those nights — they waited, or rode a long road. Nobody was watching, so
    # their bed is averaged like everyone else's. Anything shorter and the
    # player's own line is conceived only by an act they were present for.
    unwatched = (today_ord - cursor) >= PLAYER_ABSENT_DAYS

    st_stats = state.get("stats") or {}
    births_before = int(st_stats.get("births") or 0)
    deaths_before = sum((st_stats.get("deaths") or {}).values())
    nurse_sig = None
    nurse_bday = False
    days = 0
    for d in range(cursor + 1, today_ord + 1):
        day_info = _run_day(conn, d, events, state, unwatched=unwatched)
        if isinstance(day_info, tuple) and len(day_info) == 2:
            nurse_sig = day_info[0]
            nurse_bday = nurse_bday or bool(day_info[1])
        else:
            nurse_bday = True
        days += 1
    state["day"] = today_ord
    _save_state(conn, state)

    # The castles' nursemaids (household_generator.ensure_nursemaids): the
    # days just run may have brought a house its first child under NURSE_AGE
    # (a birth) or taken its last (a birthday, a death). Skip on quiet days
    # when no births, deaths, NURSE_AGE transitions, or kid/maid/nurse changes
    # occurred.
    if days:
        st_after = state.get("stats") or {}
        births_changed = int(st_after.get("births") or 0) != births_before
        deaths_changed = sum((st_after.get("deaths") or {}).values()) != deaths_before
        prev_sig = conn.__dict__.get("_sov_nurse_sig")
        full_sig = None
        if nurse_sig is not None and not births_changed and not deaths_changed:
            ids = sorted(set(nurse_sig[0]) | set(nurse_sig[1]) | set(nurse_sig[2]))
            locs = tuple(
                (r[0], r[1], bool(r[2]), bool(r[3])) for r in _rows(
                    conn,
                    "UNWIND $ids AS cid MATCH (c:Character {id: cid})-[:LOCATED_IN]->(l:LocationNode) "
                    "RETURN c.id, l.id, 'Nursemaid' IN c.roles, 'Chambermaid' IN c.roles ORDER BY c.id, l.id",
                    {"ids": ids})) if ids else ()
            full_sig = (nurse_sig, locs)
        if prev_sig is None or full_sig != prev_sig or births_changed or deaths_changed or nurse_bday:
            try:
                from db.household_generator import ensure_nursemaids
                changed = ensure_nursemaids(conn, today=_date_cls.fromordinal(today_ord))
                if not changed and full_sig is not None and not births_changed and not deaths_changed:
                    conn.__dict__["_sov_nurse_sig"] = full_sig
                else:
                    conn.__dict__.pop("_sov_nurse_sig", None)
            except Exception as exc:
                print(f"[lifecycle] nursemaid pass skipped: {exc}")

    # The vampires' own day (db/vampire.daily_pass — the berserk week's end,
    # R3): once per pass that crossed a day, at today's midnight. Its checks
    # compare end dates against now, so a multi-day catch-up needs one call.
    if days:
        try:
            from db import vampire as _vampire
            _vampire.daily_pass(conn, today_ord * 1440)
        except Exception as exc:
            print(f"[lifecycle] vampire daily pass skipped: {exc}")
    return days


def fosterage_step(conn, day_ord, events=None, state=None):
    """Quarterly living-fosterage step & age-16 graduation (Loop 3)."""
    from db import kin_abroad
    return kin_abroad.fosterage_step(conn, int(day_ord))


def _bump_stat(state, key, cause=None):
    stats = state.setdefault("stats", {})
    if cause is None:
        stats[key] = stats.get(key, 0) + 1
    else:
        bucket = stats.setdefault(key, {})
        bucket[cause] = bucket.get(cause, 0) + 1


def _run_day(conn, day_ord, events, state, unwatched=False):
    from db import conditions as _conditions
    _conditions.configure(conn)
    # The off-screen physician (Epic C4): a poisoned lord elsewhere is physicked on THIS day BEFORE the census is read
    # (the census carries each soul's conditions, and conditions.daily writes them back) and before this day's doom is
    # resolved, so a multi-day jump rolls the cure day by day exactly as N one-day passes do.
    try:
        from db import court_plots as _court_plots
        _court_plots.offscreen_poison_care(conn, day_ord)
    except Exception as exc:
        print(f"[lifecycle] off-screen poison care skipped: {exc}")
    census = _rows(
        conn,
        "MATCH (c:Character) WHERE c.dob IS NOT NULL "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.dob, c.gender, coalesce(c.health, 80), "
        "coalesce(c.is_noble, false), coalesce(c.is_placeholder, false), "
        "c.roles, coalesce(c.sick_until_day, 0), coalesce(c.sick_fate, ''), "
        "c.pregnant_due, c.pregnant_by, c.hidden_traits, "
        "coalesce(c.visible_traits, []), coalesce(c.temp_traits, '[]'), "
        "coalesce(c.sexuality, '')")
    from db import vampire as _vampire
    by_cid = {}
    for r in census:
        by_cid[r[0]] = {
            "cid": r[0], "name": r[1], "dob": r[2], "gender": r[3] or "",
            "health": int(r[4]), "noble": bool(r[5]), "placeholder": bool(r[6]),
            "roles": list(r[7] or []), "sick_until": int(r[8]),
            "sick_fate": r[9] or "", "due": r[10], "by": r[11] or "",
            "hidden_traits": list(r[12] or []),
            "visible_traits": list(r[13] or []),
            "temp_traits": r[14] or "[]",
            "sexuality": r[15] or "",
            "vampire": _vampire.is_vampire(r[12]),
        }

    # 0. Conditions daily pass (wounds + sickness progression, recovery, worsening).
    cond_res = _conditions.daily(conn, day_ord, by_cid, events, state)
    for _cause, _cnt in (cond_res.get("deaths") or {}).items():
        for _ in range(int(_cnt or 0)):
            _bump_stat(state, "deaths", _cause)
    for _kcid in (cond_res.get("killed") or ()):
        by_cid.pop(_kcid, None)
    try:
        from db import bodies as _bodies
        _bodies.bury_overdue(conn, day_ord)
    except Exception as exc:
        print(f"[lifecycle] bury_overdue skipped: {exc}")

    # 1. Births due (and only then the maternal roll — the child exists).
    for row in list(by_cid.values()):
        if row["due"] and row["due"].toordinal() <= day_ord:
            try:
                _give_birth(conn, row, day_ord, events, state)
            except Exception as exc:
                print(f"[lifecycle] birth failed ({row['cid']}): {exc}")

    # 1a. Miscarriages (Past as Deeds D3, R7): the early months only, a woman
    # not yet delivered. Rolled for the player too (succession exists since
    # Epic A).
    for row in list(by_cid.values()):
        if row["due"] and row["due"].toordinal() > day_ord:
            try:
                _maybe_miscarry(conn, row, day_ord, events, state)
            except Exception as exc:
                print(f"[lifecycle] miscarriage roll failed ({row['cid']}): {exc}")

    # 1b. Second birthdays — the babe in arms becomes a child (db/ages.py).
    # Run AFTER the births so a soul delivered today is in the census, and
    # before everything else so the rest of the day sees a soul with a nature.
    _birthday_pass(conn, by_cid, day_ord, events)
    _levelup_catchup(conn, by_cid, day_ord, state)

    # 2. Sickbed expiries: recover, linger, or die (only legacy rows not owned by conditions).
    for row in list(by_cid.values()):
        if 0 < row["sick_until"] <= day_ord and not _conditions.conditions_of(conn, row["cid"]):
            _sickbed_end(conn, row, day_ord, events, state)

    # 3. New illness (old-age decline) + unheralded old-age deaths.
    for row in by_cid.values():
        if row["sick_until"] > day_ord:
            continue  # already abed
        if any(
            t.get("trait") == "Ill"
            for t in _conditions._parse_raw_traits(row.get("temp_traits"))
        ):
            continue  # already carrying an Ill condition
        age = _age_on(row["dob"], day_ord)
        # A VAMPIRE DOES NOT AGE (vampires epic, R5): no old-age death, no
        # age illness, no old-age foreshadowing for a vampire lord.
        if "Player" in row["roles"] and not row.get("vampire"):
            _foreshadow(conn, row, age)
        q = 0.0 if row.get("vampire") else _q_annual(age)
        if q > 0.0:
            p_day = q / 365.0
            if h01(f"mort|{row['cid']}|{day_ord}") < DIRECT_DEATH_FRAC * p_day:
                at = day_ord * 1440 + int(h01(f"morthour|{row['cid']}") * 300)
                _safe_kill(conn, row["cid"], "old_age", at, events)
                _bump_stat(state, "deaths", "old_age")
                continue
            p_ill = ILL_EPISODE_MULT * (1 - DIRECT_DEATH_FRAC) * p_day
            if h01(f"ill|{row['cid']}|{day_ord}") < p_ill:
                if take_ill(conn, row["cid"], day_ord, "age", events):
                    _bump_stat(state, "illness")
                continue

    # 4. Matchmaking & weddings (religion epic M8) — the pop-decline fix:
    # nothing else ever creates new MARRIED_TO edges after worldgen.
    try:
        from db import matchmaking
        matchmaking.daily(conn, day_ord, events, state)
    except Exception as exc:
        print(f"[lifecycle] matchmaking skipped: {exc}")

    # 4b. Marriage under strain (P3): a soul with hatred AND a known grievance may end the bond - weekly, by a
    # keyed die, through their faith's door (db/marriage_strain.py).
    try:
        from db import marriage_strain
        for _ini, _oth, _kind, _how in marriage_strain.weekly(conn, day_ord, events, state)["ended"]:
            _bump_stat(state, "marriage_ended", _how or "put_aside")
    except Exception as exc:
        print(f"[lifecycle] marriage strain skipped: {exc}")

    # 4c. Jealousy (J2): the heat that crosses the rivalry line makes a rival (weekly, on the same day).
    try:
        from db import jealousy_heat
        jealousy_heat.weekly_rivals(conn, day_ord)
    except Exception as exc:
        print(f"[lifecycle] jealousy rivals skipped: {exc}")

    # 4d. Living Fosterage & Wards (Loop 3): quarterly growth, annual letters & age-16 graduation.
    try:
        from db.ages import ADULT_AGE as _ADULT_AGE
        _fq = int(day_ord) // 90
        if _fq > int(state.get("foster_q") or 0) or any(
                r.get("dob") and _age_on(r["dob"], day_ord) == _ADULT_AGE and _age_on(r["dob"], day_ord - 1) < _ADULT_AGE
                for r in by_cid.values()):
            fosterage_step(conn, day_ord, events, state)
            state["foster_q"] = _fq
    except Exception as exc:
        print(f"[lifecycle] fosterage step skipped: {exc}")

    # 5. Conceptions — the marriage bed daily, lovers on the turn of the month.
    _conception_pass(conn, by_cid, day_ord, state, unwatched)
    if _date_cls.fromordinal(day_ord).day == 1:
        _lovers_month_pass(conn, day_ord, state, unwatched)

    from db.ages import NURSE_AGE as _NURSE_AGE
    _kids, _maids, _nurses, _nurse_bday = [], [], [], False
    for r in by_cid.values():
        roles = r["roles"]
        if "Chambermaid" in roles:
            _maids.append(r["cid"])
        elif "Nursemaid" in roles:
            _nurses.append(r["cid"])
        elif "Player" not in roles:
            _a = _age_on(r["dob"], day_ord)
            if 0 <= _a < _NURSE_AGE:
                _kids.append(r["cid"])
            elif _a == _NURSE_AGE and _age_on(r["dob"], day_ord - 1) < _NURSE_AGE:
                _nurse_bday = True
    return (tuple(sorted(_kids)), tuple(sorted(_maids)), tuple(sorted(_nurses))), _nurse_bday


# ---------------------------------------------------------------------------
# Second birthdays (db/ages.INFANT_AGE)
# ---------------------------------------------------------------------------

# The catch-up scan is a whole-Character read; the guard keeps a replayed or
# re-entered day from paying for it twice.
_CATCHUP_ORD = None


def _redress_once(conn):
    """One ensure_outfits for the whole batch. level_up_child is called with
    dress=False in these passes because ensure_outfits walks EVERY character —
    a hall of children coming of age on the same morning must not pay for that
    scan once each."""
    try:
        from db import portrait as _portrait
        _portrait.ensure_outfits(conn)
    except Exception as exc:
        print(f"[level_up] batch re-dress skipped: {exc}")


def _birthday_pass(conn, by_cid, day_ord, events):
    """Anyone whose INFANT_AGE birthday is TODAY: age today is INFANT_AGE and
    age yesterday was less. Both ages come from the dob — no stored age, no
    new column."""
    levelled = []
    for row in by_cid.values():
        dob = row.get("dob")
        if not dob:
            continue
        try:
            if _age_on(dob, day_ord) != INFANT_AGE or \
                    _age_on(dob, day_ord - 1) >= INFANT_AGE:
                continue
            res = level_up_child(conn, row["cid"], day_ord, events, dress=False)
            if res.get("ok") and not res.get("already"):
                levelled.append(row["cid"])
        except Exception as exc:
            print(f"[level_up] birthday failed ({row['cid']}): {exc}")
    if levelled:
        _redress_once(conn)
    _band_birthdays(conn, by_cid, day_ord)
    _coming_of_age_traits(conn, by_cid, day_ord)
    # Dormant inherited vampires awaken at age 14 on their birthday.
    try:
        from db import vampire as _vamp_bd
        if any(row.get("dob") and _age_on(row["dob"], day_ord) == _vamp_bd.AWAKEN_AGE
               and _age_on(row["dob"], day_ord - 1) < _vamp_bd.AWAKEN_AGE
               for row in by_cid.values()):
            _vamp_bd.awaken_dormant_due(conn, day_ord * 1440)
    except Exception as exc:
        print(f"[lifecycle] dormant vampire awaken skipped: {exc}")
    return levelled


# A WINDOW, not "today": the clamped catch-up in daily_pass can drop whole
# weeks, and a youth whose sixteenth fell in the gap must still come of age.
# The trait count makes it idempotent; the window keeps it from ever reaching
# souls who were already grown when the world began.
COMING_OF_AGE_WINDOW_DAYS = 60


def _coming_of_age_traits(conn, by_cid, day_ord):
    """Coming-of-age transitions (OI-3236 + OI-4727): sexuality at CHILD_AGE (13),
    full adult visible/independent/hidden traits + piety + jealousy + cleared soul
    at ADULT_AGE (16) without placeholder skip or 60-day miss window, and Against
    Nature at ROMANCE_MIN (18)."""
    try:
        from db.ages import ADULT_AGE, CHILD_AGE, ROMANCE_MIN
        from db.generator import (ADULT_TRAIT_AXES, AGAINST_NATURE,
                                  roll_adult_coming_of_age, roll_against_nature)
    except Exception as exc:
        print(f"[come-of-age] skipped: {exc}")
        return 0
    done = 0
    for row in by_cid.values():
        dob = row.get("dob")
        if not dob:
            continue
        try:
            age = _age_on(dob, day_ord)
            if age < CHILD_AGE:
                continue
            cid, sex = row["cid"], str(row.get("sexuality") or "").strip()
            vis = [t for t in (row.get("visible_traits") or []) if str(t).strip()]
            hid = [t for t in (row.get("hidden_traits") or []) if str(t).strip()]
            if age >= ADULT_AGE and 0 < len(vis) < ADULT_TRAIT_AXES:
                rng = random.Random(zlib.crc32(f"come-of-age:{cid}".encode()))
                res = roll_adult_coming_of_age(vis, hid, rng, age=age,
                                               gender=row.get("gender") or "", current_sexuality=sex)
                nvis, nhid, nsex = res["visible_traits"], res["hidden_traits"], res["sexuality"] or sex
                conn.execute(
                    "MATCH (c:Character {id: $id}) SET c.visible_traits = $v, "
                    "c.hidden_traits = $h, c.sexuality = $s, c.soul = ''",
                    {"id": cid, "v": nvis, "h": nhid, "s": nsex})
                if res["piety_delta"]:
                    pr = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.piety, 50)", {"id": cid})
                    if pr is not None:
                        conn.execute("MATCH (c:Character {id: $id}) SET c.piety = $p",
                                     {"id": cid, "p": max(0, min(100, int(pr[0]) + int(round(res["piety_delta"]))))})
                try:
                    from db import jealousy as _jeal
                    if _jeal._has_column(conn):
                        conn.execute("MATCH (c:Character {id: $id}) SET c.jealousy = $j",
                                     {"id": cid, "j": _jeal.deal(cid, nvis)})
                except Exception:
                    pass
                row["visible_traits"], row["hidden_traits"], row["sexuality"] = nvis, nhid, nsex
                done += 1
            elif not sex or "undeveloped" in sex.lower():
                rng = random.Random(zlib.crc32(f"come-of-age-sex:{cid}".encode()))
                nsex = roll_adult_coming_of_age([], [], rng, age=age, current_sexuality=sex)["sexuality"]
                if nsex and nsex != sex:
                    conn.execute("MATCH (c:Character {id: $id}) SET c.sexuality = $s", {"id": cid, "s": nsex})
                    row["sexuality"] = nsex
            elif (age == ROMANCE_MIN and _age_on(dob, day_ord - 1) < ROMANCE_MIN
                  and vis and AGAINST_NATURE not in hid and sex.lower() in ("homosexual", "bisexual")):
                st = type("_AN", (), {"id": cid, "age": age, "sexuality": sex})()
                if roll_against_nature(st):
                    row["hidden_traits"] = hid + [AGAINST_NATURE]
                    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = $h",
                                 {"id": cid, "h": row["hidden_traits"]})
        except Exception as exc:
            print(f"[come-of-age] {row.get('cid')} failed: {exc}")
    if done:
        print(f"[come-of-age] {done} youth(s) gained adult traits.")
    return done


def _band_birthdays(conn, by_cid, day_ord):
    """The later dress bands (clothes-values epic): a child who turns
    outfit_values.YOUTH_AGE, and a youth who turns ADULT_AGE, today is
    re-dressed for the new band through outfit_store.wear() (the second
    birthday's re-dress is level_up_child's). Ages from the dob alone."""
    try:
        from db import outfit_store as _outfit_store
        from db import outfit_values as _outfit_values
        from db.ages import ADULT_AGE
    except Exception as exc:
        print(f"[outfit] band birthdays skipped: {exc}")
        return 0
    today = _date_cls.fromordinal(day_ord)
    done = 0
    for row in by_cid.values():
        dob = row.get("dob")
        if not dob:
            continue
        try:
            age = _age_on(dob, day_ord)
            prev_age = _age_on(dob, day_ord - 1)
            if age > prev_age and (age <= 18 or age == 20):
                # OI-4775: invalidate body_bake on child/youth growth birthdays; and at 20, where
                # a woman's own hair way changes its weights (spike adapter _way_pick; 2026-12-10)
                _invalidate_body(row["cid"])
            if age not in (_outfit_values.YOUTH_AGE, ADULT_AGE) or \
                    prev_age >= age:
                continue
            if _outfit_store.redress_for_age(conn, row["cid"], today=today):
                done += 1
        except Exception as exc:
            print(f"[outfit] band re-dress failed ({row['cid']}): {exc}")
    return done


def _infant_birthday_ord(dob):
    """The ordinal of the day a soul born on `dob` first reckons INFANT_AGE by
    _age_on. A 29 February child turns on 1 March in a common year, which is
    exactly when _age_on's (month, day) comparison first ticks over."""
    y = dob.year + INFANT_AGE
    try:
        return _date_cls(y, dob.month, dob.day).toordinal()
    except ValueError:
        return _date_cls(y, 3, 1).toordinal()


def _world_first_day(state):
    """The world's first reckoned day: stamped by daily_pass on the pass that
    found the cursor at zero; START_DATE for a world that never stamped it."""
    try:
        return int((state or {}).get("first_day") or 0) or _WORLD_START_ORD
    except (TypeError, ValueError):
        return _WORLD_START_ORD


def _levelup_catchup(conn, by_cid, day_ord, state=None):
    """The heal for a second birthday that was never run — a world forged
    before the infant rule, or a day skipped while nobody was watching (the
    clamped catch-up in daily_pass drops whole weeks).

    It is a HEAL, never news: level_up_child is called with events=None. On
    2026-09-23 the first tick of a fresh world spoke "X is two years old today
    and has his first words" for twenty-six children at once, none of whom had
    a birthday that day.

    THREE guards, and all are load-bearing:

      * KIN. Only souls the graph knows as somebody's CHILD are eligible — a
        masked LOD placeholder (staff, minted thin on purpose) with no kin
        edge must STAY blank. The kin edge alone does NOT separate a missed
        birthday from forge thinness, though: the placeholder generator
        (db/placeholder_generator.py, the commoner families) and the distant
        noble houses (db/generate_rulers.py) both mint THIN children WITH kin
        edges. That is what the next two guards are for.
      * EXACTLY INFANT_AGE. Not "at or past" it. A blank sheet on an OLDER
        soul is LOD thinness, not a missed birthday: half the realm's distant
        counts and kings are thin, and levelling them would brand adults with
        a child's nature, freeze it against enrichment (which keeps pre-rolled
        traits verbatim), and archive a perfectly good portrait for a repaint
        nobody asked for. A missed birthday can only ever leave a soul in
        their third year, and that is the only year this pass touches.
      * THE BIRTHDAY FELL INSIDE THE WORLD'S LIFE. A two-year-old whose second
        birthday came BEFORE the world's first day (_world_first_day) was
        forged thin at two; that birthday cannot have been missed, because
        the world did not exist to run it. Only a birthday on or after the
        first day is a missed one."""
    global _CATCHUP_ORD
    if _CATCHUP_ORD == day_ord:
        return 0
    _CATCHUP_ORD = day_ord
    # Filter candidates from by_cid FIRST (age == INFANT_AGE, birthday within
    # the world's life, blank visible_traits) before querying kin edges.
    first_day = _world_first_day(state)
    cands = []
    for cid, row in by_cid.items():
        dob = row.get("dob")
        if not dob or row.get("visible_traits"):
            continue
        try:
            if _age_on(dob, day_ord) != INFANT_AGE:
                continue
            if _infant_birthday_ord(dob) < first_day:
                continue    # forged thin at two: no birthday was ever missed
        except Exception:
            continue
        cands.append(cid)
    if not cands:
        return 0
    # BOTH edge conventions: realm-gen writes the player's own family with
    # IS_PARENT_OF alone (main.py:2625), and the player's infant is exactly
    # the child this pass exists for.
    from db import kin as _kin_mod
    kg = _kin_mod.graph(conn)
    if kg is not None:
        kin = {cid for cid in cands if kg.cc.get(cid) or kg.pp.get(cid)}
    else:
        kin = set()
        for q in ("MATCH (c:Character)-[:IS_CHILD_OF]->(p:Character) "
                  "WHERE c.id IN $ids RETURN DISTINCT c.id",
                  "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                  "WHERE c.id IN $ids RETURN DISTINCT c.id"):
            try:
                kin.update(r[0] for r in _rows(conn, q, {"ids": cands}))
            except Exception as exc:
                print(f"[level_up] catch-up kin read skipped: {exc}")
    if not kin:
        return 0
    healed = 0
    for cid in sorted(kin):
        try:
            res = level_up_child(conn, cid, day_ord, None, dress=False)
            if res.get("ok") and not res.get("already"):
                healed += 1
        except Exception as exc:
            print(f"[level_up] catch-up failed ({cid}): {exc}")
    if healed:
        print(f"[level_up] catch-up levelled {healed} child(ren) on day {day_ord}")
        _redress_once(conn)
    return healed


# ---------------------------------------------------------------------------
# Illness
# ---------------------------------------------------------------------------

def take_ill(conn, cid, day_ord, source, events, quiet=False):
    """Thin wrapper around `conditions.add` keeping its signature for callers
    and probes: adds a condition, stages the sickbed event, and sends word."""
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, "
                     "coalesce(c.health, 80), coalesce(c.stress, 0), "
                     "coalesce(c.is_noble, false), "
                     "coalesce(c.is_placeholder, false), c.dob", {"id": cid})
    if not row:
        return False
    name, health, stress, noble, placeholder, dob = (
        row[0], int(row[1]), int(row[2]), bool(row[3]), bool(row[4]), row[5])
    is_player = bool(_one(conn, "MATCH (c:Character {id: $id}) "
                                "WHERE 'Player' IN c.roles RETURN c.id",
                          {"id": cid}))
    until = day_ord + SICK_DAYS
    from db import conditions as _conditions
    at_min = day_ord * 1440 + 8 * 60
    if source in ("age", "old_age"):
        age = _age_on(dob, day_ord) if dob else 60
        post_h = min(health, max(10, health - 20))
        p_die = min(
            SICK_DIE_MAX,
            max(
                SICK_DIE_MIN,
                SICK_DIE_BASE
                + SICK_DIE_PER_YEAR_OVER_40 * max(0, age - 40)
                + SICK_DIE_PER_HEALTH_UNDER_40 * max(0, 40 - post_h),
            ),
        )
        death_h = 1.0 - (1.0 - p_die) ** (1.0 / 10.0)
        _conditions.add(
            conn, cid, "decline", 3, at_min,
            source="old_age", detail="failing strength", death_h=death_h,
        )
    else:
        _conditions.add(
            conn, cid, "sickness", 3, at_min,
            source=str(source or "onset"), detail="a fever",
        )
    conn.execute("MATCH (c:Character {id: $id}) SET c.stress = $s",
                 {"id": cid, "s": min(100, stress + 20)})

    # A staged event node so word.send_word has an ev_id carrier; bed_pins in
    # db/conditions.py now owns the schedule pin (live_overrides keeps its
    # EventNode 'sick' branch for old saves).
    sick_ev = None
    try:
        from db.household_generator import _fort_around
        fort = None if is_player else _fort_around(conn, cid)
        if fort:
            ev_id = f"evs_{cid}_{day_ord}"
            sick_ev = ev_id
            if not _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id",
                        {"id": ev_id}):
                bed = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                                 "(r:LocationNode) RETURN r.id", {"id": cid})
                detail = {}
                conn.execute(
                    """
                    CREATE (e:EventNode {id: $id, description: $descr,
                        type: 'life_event', fort_id: $fort, room_id: $room,
                        room_name: '', subject_id: $subj, target_id: '',
                        thread_id: '', template_key: 'took_ill',
                        state: 'occurred', juiciness: 3, is_public: true,
                        abs_minute: $abs, duration_min: 60,
                        created_date: $day, rumor_t0: 0, detail: $detail})
                    """,
                    {"id": ev_id, "descr": f"{name} has taken gravely ill.",
                     "fort": fort, "room": (bed[0] if bed else ""),
                     "subj": cid, "abs": day_ord * 1440 + 8 * 60,
                     "day": _date_cls.fromordinal(day_ord),
                     "detail": json.dumps(detail)})
    except Exception as exc:
        print(f"[lifecycle] sickbed staging skipped: {exc}")

    # Nobles and named souls are worth the telling; village placeholders
    # sicken silently. The player feels his own fever (his body, not news).
    # Anyone else's is WORD (2026-09-23): a servant brings it if it is under
    # his roof, a tied house writes if not, or he does not hear (db/word.py).
    if events is not None and not quiet:
        if is_player:
            events.append("A fever takes you. You are gravely ill - "
                          "rest, and pray.")
        elif noble or not placeholder:
            try:
                from db import word
                word.send_word(conn, facts=[f"{word.tok(cid)} has taken "
                                            f"gravely ill."],
                               subjects=[cid], origin_id=None, scope="auto",
                               kind="illness", ev_id=sick_ev,
                               at_minute=day_ord * 1440 + 8 * 60)
            except Exception as exc:
                print(f"[lifecycle] word of the illness skipped: {exc}")
    return True


POISON_SICKBED_DAYS = 60   # a poisoning this recent put him on the sickbed he dies on


def _mark_poison_lethal(conn, cid, since_min=0):
    """A poison plot's victim dies on its sickbed: the poison deed (victim_id
    = him, id deed_poison_<thread>, at or after since_min) gains the fact
    'lethal'. No such deed, no mark."""
    try:
        row = _one(conn, "MATCH (d:Deed) WHERE d.kind = 'poison' AND "
                         "d.victim_id = $v AND d.minute >= $m RETURN d.id, d.facts "
                         "ORDER BY d.minute DESC, d.id LIMIT 1",
                   {"v": cid, "m": int(since_min)})
        if not row:
            return
        facts = [f for f in (row[1] or "").split(",") if f]
        if "lethal" not in facts:
            conn.execute("MATCH (d:Deed {id: $d}) SET d.facts = $f",
                         {"d": row[0], "f": ",".join(facts + ["lethal"])})
    except Exception as exc:
        print(f"[lifecycle] poison lethal mark skipped: {exc}")


def _sickbed_end(conn, row, day_ord, events, state):
    """Stateless keyed outcome at expiry for legacy sickbeds not owned by
    `db.conditions`: die / linger / recover. Poison's 'doomed' mark overrides
    the dice — the cup always wins."""
    cid = row["cid"]
    from db import conditions as _conditions
    if _conditions.conditions_of(conn, cid):
        return
    age = _age_on(row["dob"], day_ord)
    p_die = min(SICK_DIE_MAX, max(
        SICK_DIE_MIN,
        SICK_DIE_BASE
        + SICK_DIE_PER_YEAR_OVER_40 * max(0, age - 40)
        + SICK_DIE_PER_HEALTH_UNDER_40 * max(0, 40 - row["health"])))
    r = h01(f"sickfate|{cid}|{day_ord}")
    if row["sick_fate"] == "doomed" or r < p_die:
        at = day_ord * 1440 + 6 * 60 + int(h01(f"sickhour|{cid}") * 240)
        # doomed by the cup, or simply dying of the sickbed a poisoner put him
        # on: either way a recent poison deed on him was lethal
        _mark_poison_lethal(conn, cid, since_min=(day_ord - POISON_SICKBED_DAYS) * 1440)
        _safe_kill(conn, cid, "illness", at, events)
        _bump_stat(state, "deaths", "illness")
    elif r < p_die + SICK_LINGER_P:
        conn.execute("MATCH (c:Character {id: $id}) SET c.sick_until_day = $u",
                     {"id": cid, "u": day_ord + SICK_LINGER_DAYS})
    else:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.sick_until_day = 0, "
            "c.sick_fate = '', c.health = $h, c.stress = $s",
            {"id": cid, "h": min(80, row["health"] + SICK_RECOVER_HEAL),
             "s": max(0, int(_one(conn, "MATCH (c:Character {id: $id}) "
                                        "RETURN coalesce(c.stress, 0)",
                                  {"id": cid})[0]) - 10)})
        if not row["placeholder"]:
            try:
                from db import life_deeds
                life_deeds.illness_survived(conn, cid, day_ord * 1440 + 8 * 60)
            except Exception as exc:
                print(f"[lifecycle] illness deed skipped: {exc}")
        if events is not None and not row["placeholder"]:
            try:
                from db import word
                word.send_word(conn, facts=[f"{word.tok(cid)} has risen from "
                                            f"the sickbed and will live."],
                               subjects=[cid], origin_id=None, scope="auto",
                               kind="recovery",
                               at_minute=day_ord * 1440 + 8 * 60)
            except Exception as exc:
                print(f"[lifecycle] word of the recovery skipped: {exc}")


def _foreshadow(conn, row, age):
    try:
        from db import death_narrative
        if age >= FORESHADOW_AGE_2:
            death_narrative.foreshadow_player(conn, row["cid"], 2)
        elif age >= FORESHADOW_AGE_1:
            death_narrative.foreshadow_player(conn, row["cid"], 1)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Births (M4)
# ---------------------------------------------------------------------------

def _age_factor(age):
    if age < 30:
        return 1.0
    if age < 35:
        return 0.75
    if age < 40:
        return 0.5
    return 0.25


def attempt_conception(conn, a_cid, b_cid, day_ord, p, key, state=None, souls=None,
                       allow_player=False):
    """ONE roll at a child, for two souls who have lain together — the single
    place that knows what a conception requires. The marriage bed calls it
    daily; the drama engine calls it for an act of love it has just staged.

    Every gate lives HERE so no caller can forget one: both living, exactly one
    woman between them (a barren coupling conceives nothing), she is not already
    with child, she is not the player, and she is of an age to bear (16-45). The
    caller's `p` is the base chance for THIS act; her age and the children she
    already carries scale it, so a marriage bed and a night's tryst answer to
    the same biology.

    `key` seeds the keyed roll (h01) — same key, same day, same answer, so a
    replayed tick never conceives a second time. `souls` lets a caller that has
    already read the pair (the daily pass holds the whole census in hand) hand
    them over rather than pay for the lookup again. Returns the mother's cid on
    a conception, else None.
    """
    if souls is None:
        row = _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN [$a, $b] "
            "RETURN c.id, c.gender, c.dob, c.roles, coalesce(c.is_dead, false), "
            "c.pregnant_due, c.hidden_traits", {"a": a_cid, "b": b_cid})
        souls = [{"cid": r[0], "gender": r[1] or "", "dob": r[2],
                  "roles": list(r[3] or []), "dead": bool(r[4]), "due": r[5],
                  "hidden_traits": list(r[6] or [])}
                 for r in row]
    if len(souls) != 2 or any(s.get("dead") or not s["dob"] for s in souls):
        return None
    women = [s for s in souls if s["gender"] == "Female"]
    if len(women) != 1:
        return None
    mother = women[0]
    father = souls[0] if souls[1] is mother else souls[1]
    if mother["due"]:
        return None
    # The player's own body is never quickened by a background percentage. It
    # answers to the ACT — or to a month of unwatched nights (allow_player).
    # Default-closed on purpose: a caller that forgets this cannot get the
    # player with child by accident.
    if not allow_player and any("Player" in s["roles"] for s in souls):
        return None
    m_age = _age_on(mother["dob"], day_ord)
    if m_age > WIFE_MAX_AGE:
        # Vampires remain fertile at their apparent body age so immortal houses can have heirs.
        try:
            from db import vampire as _vamp_f
            if _vamp_f.is_vampire(mother.get("hidden_traits")):
                _prow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.physique",
                             {"id": mother["cid"]})
                m_age = _vamp_f.apparent_age(_prow[0] if _prow else None, m_age)
        except Exception:
            pass
    if not (WIFE_MIN_AGE <= m_age <= WIFE_MAX_AGE):
        return None

    # ROLL FIRST. The age and parity factors can only ever SHRINK p, so a roll
    # that already misses the ceiling can miss it without our counting her
    # children. FECUND (either parent, a hidden trait) can GROW the chance, and
    # whether a parent has it is a graph read, so the cheap exit compares the
    # roll to p * FECUND_CONCEPTION_MULT, the largest chance any pair could give: a roll
    # that misses even that misses for certain (at a marriage bed's 0.0016 a
    # day, ~997 days in every 1000 still leave the graph untouched). Only a
    # roll inside that band pays for the trait read and the children count, and
    # is then compared against the TRUE p_eff, so the outcome is identical to
    # weighing every factor first - only the cost differs.
    roll = h01(f"{key}|{mother['cid']}")
    if roll >= p * FECUND_CONCEPTION_MULT:
        return None
    # STERILE (hidden trait: "there will be no heir of your body") and FECUND,
    # either parent, as the forge's lover's child already reads Sterile
    # (lover_child.is_sterile). Read once, only after the roll is in the band.
    fecund = False
    try:
        if "hidden_traits" in mother and "hidden_traits" in father:
            _hid = (mother["hidden_traits"] or (), father["hidden_traits"] or ())
        else:
            _hid = [r[0] or () for r in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN [$a, $b] "
                      "RETURN c.hidden_traits",
                {"a": mother["cid"], "b": father["cid"]})]
        if any("Sterile" in h for h in _hid):
            return None
        fecund = any("Fecund" in h for h in _hid)
    except Exception:
        pass
    try:
        from db import witch_craft as _wc_mt
        if _wc_mt.has_moon_tea_active(conn, mother["cid"], day_ord):
            return None
    except Exception:
        pass
    p_base = p * (FECUND_CONCEPTION_MULT if fecund else 1.0)
    if roll >= p_base:
        return None
    n_kids = len(_rows(conn, "MATCH (m:Character {id: $id})-[:IS_PARENT_OF]"
                             "->(k:Character) RETURN DISTINCT k.id",
                       {"id": mother["cid"]}))
    p_eff = p_base * _age_factor(m_age) * max(0.25, 1 - 0.12 * n_kids)
    if roll >= p_eff:
        return None

    jitter = int(h01(f"due|{key}|{mother['cid']}")
                 * (2 * GESTATION_JITTER_D + 1)) - GESTATION_JITTER_D
    due = _date_cls.fromordinal(day_ord + GESTATION_DAYS + jitter)
    conn.execute("MATCH (c:Character {id: $id}) SET c.pregnant_due = $d, "
                 "c.pregnant_by = $b, c.pregnant_since = $s",
                 {"id": mother["cid"], "d": due, "b": father["cid"],
                  "s": _date_cls.fromordinal(day_ord)})
    _invalidate_body(mother["cid"])
    try:
        from db import paternity
        paternity.on_conception(conn, mother["cid"], father["cid"], day_ord,
                                day_ord * 1440)
    except Exception as exc:
        print(f"[lifecycle] paternity on_conception skipped: {exc}")
    if state is not None:
        _bump_stat(state, "conceptions")
    return mother["cid"]


def coupling_man(conn, a_cid, b_cid):
    """The MAN of a man-and-woman pair — the partner whose ending of a
    coupling can make a child — read as attempt_conception reads sex:
    exactly one of the two is `Female`, and the other is the man. None for
    any other pair (two women, two men, a soul not found): such a coupling
    never rolls."""
    row = _rows(conn,
                "MATCH (c:Character) WHERE c.id IN [$a, $b] "
                "RETURN c.id, c.gender", {"a": a_cid, "b": b_cid})
    if len(row) != 2:
        return None
    women = [r[0] for r in row if (r[1] or "") == "Female"]
    if len(women) != 1:
        return None
    return next(r[0] for r in row if r[0] != women[0])


def consummate(conn, a, b, key, p=None, place_id="", night=True):
    """Two souls lie together — the ONE door every staged act of love passes
    through, living beside the biology it invokes.

    A tryst used to be scenery: a rumour with a -8 opinion drift and nothing
    else. An act that the world staged, watched, and gossiped about could never
    put a child in a cradle. Now every such act — a courtship consummated, an
    affair, a tryst in the wine cellar, a date that ends in the one way dates
    can — comes through here, and attempt_conception (which owns the gates)
    says whether a child was got. Returns the mother's cid, or None.

    `night` (deed reactions P3): a bed between two with no lover tie opens
    the one-night matter (deeds.record_intimacy -> contracts.on_bed); False
    for a bed whose tie another lane makes - a drama affair thread's tryst,
    whose culmination binds the pair as lovers.
    """
    # THE MINOR FENCE'S LAST DOOR (2026-10-04): every staged act of love
    # passes here, so a pair romance is barred for (a minor, or an unknown
    # age — contact_engine.romance_barred) stops here whatever lane staged
    # it. The thread/arc/idle starts are fenced upstream; this is the belt.
    try:
        from db import contact_engine as _ce_mf
        if _ce_mf.romance_barred(conn, a, b):
            print(f"[lifecycle] consummation refused for {key}: a minor "
                  f"(or an unknown age) is party to it")
            return None
    except Exception as exc:
        print(f"[lifecycle] consummation refused for {key} (fence failed "
              f"closed): {exc}")
        return None
    try:
        from db import deeds
        deeds.record_intimacy(conn, a, b, place_id=place_id or "", night=night)
    except Exception as exc:
        print(f"[deeds] intimacy deed skipped: {exc}")
    try:
        from db.drama_engine import now_abs
        got = attempt_conception(conn, a, b, now_abs(conn) // 1440,
                                 CONSUMMATION_P if p is None else p, key)
        if got:
            print(f"[lifecycle] a child is got of {key}: {got}")
        return got
    except Exception as exc:
        print(f"[lifecycle] consummation skipped: {exc}")
        return None


def pregnancy_of(conn, cid, day_ord=None):
    """How far gone she is, and who knows — the ONE place that answers it.

    A woman does not know the moment she catches. For the first months she is
    only tired, or off her food, and the world sees nothing. She SUSPECTS at two,
    KNOWS at three — and it does not SHOW until five, so for two whole months she
    carries a certainty that no one can read off her, and may hide it, or trade
    on it, or dread its coming. Everything that speaks of a pregnancy — her own
    prompts, another soul's prompts, the dossier — must ask HERE, so the world
    can never learn it before she does, nor see it before her body tells them.

    Returns None if she is not with child, else:
      {months, days_gone, due, since, by, suspects, known, shows}
    """
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.pregnant_due, "
                     "c.pregnant_by, c.pregnant_since", {"id": cid})
    if not row or not row[0]:
        return None
    due, by, since = row[0], row[1] or "", row[2]
    if day_ord is None:
        today = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        day_ord = (today[0].toordinal() if today and today[0]
                   else due.toordinal() - GESTATION_DAYS)
    # Worlds conceived before pregnant_since existed still have a due date —
    # read the night back off it rather than calling them newly caught.
    since_ord = since.toordinal() if since else (due.toordinal() - GESTATION_DAYS)
    days_gone = max(0, day_ord - since_ord)
    months = days_gone // 30
    return {
        "months": months,
        "days_gone": days_gone,
        "due": due,
        "since": _date_cls.fromordinal(since_ord),
        "by": by,
        # She suspects before she knows, and knows LONG before it shows.
        "suspects": SUSPECTS_MONTHS <= months < KNOWS_MONTHS,
        "known": months >= KNOWS_MONTHS,
        "shows": months >= SHOWS_MONTHS,
    }


def pregnancy_prompt_line(conn, cid, trust_fn=None):
    """The pregnancy block of her own dialogue prompt — the three stages of
    knowing, worded beside the biology that stages them.

    Before the quickening she does NOT know it — and must not be allowed to
    know it, because the body knows first and the woman second. Her prompt
    carries the fact so the world beneath her words is true (she is tired, she
    is queasy) while her mind stays honestly ignorant. After the quickening she
    knows, and so does everyone with eyes.

    `trust_fn` answers "how far does she trust the one she speaks with" — a
    CALLABLE so only the suspects-stage (the one that gates confiding on it)
    ever pays for the lookup. Returns '' when she is not with child.
    """
    import dialogue_dynamic_ext as ddx
    preg = pregnancy_of(conn, cid)
    if not preg:
        return ""
    months = preg["months"]
    father = ""
    if preg["by"]:
        frow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                    {"id": preg["by"]})
        father = (frow[0] if frow else "") or ""
    if preg["known"]:
        return (
            "  " + ddx.fill(ddx.DYN_PREG_KNOWN, months=months,
                             by=(f", by {father}" if father else "")) + "\n"
            + ("    " + ddx.DYN_PREG_SHOWS + "\n" if preg["shows"] else
               "    " + ddx.DYN_PREG_HIDDEN + "\n"))
    if preg["suspects"]:
        # She has missed her courses twice. She is not certain — and a thing
        # this heavy is not said to just anyone. Whether she can bring herself
        # to speak of it turns on whether she TRUSTS the person in front of
        # her; below that line she guards it, and deflects if pressed.
        try:
            trust_them = int(trust_fn()) if trust_fn else 0
        except Exception:
            trust_them = 0
        confide = trust_them >= CONFIDE_MIN_TRUST
        return (
            "  " + ddx.fill(ddx.DYN_PREG_SUSPECT,
                             child=(f" {father}'s child" if father else " a child")) + "\n"
            + ("    " + ddx.DYN_PREG_SUSPECT_CONFIDE + "\n"
               if confide else
               "    " + ddx.DYN_PREG_SUSPECT_GUARD + "\n"))
    return "  " + ddx.fill(
        ddx.DYN_PREG_UNAWARE,
        span=f"{months or 'under a'} month{'s' if months > 1 else ''}") + "\n"


def _lovers_month_pass(conn, day_ord, state, unwatched=False):
    """Lovers keep no calendar and answer to no banns — but they do lie
    together, and the world must be able to show for it. Once a month, every
    IS_LOVER pair rolls. The marriage bed rolls DAILY at a low chance; a pair of
    lovers rolls MONTHLY at a high one, which is the same statement about how
    often they can contrive to be alone.
    """
    for a, b in _rows(conn,
                      "MATCH (a:Character)-[:IS_LOVER]-(b:Character) "
                      "WHERE coalesce(a.is_dead, false) = false "
                      "AND coalesce(b.is_dead, false) = false "
                      "AND a.id < b.id RETURN a.id, b.id"):
        got = attempt_conception(conn, a, b, day_ord, LOVER_CONCEIVE_P_MONTH,
                                 f"lovers|{day_ord}", state,
                                 allow_player=unwatched)
        if got:
            print(f"[lifecycle] a lover is with child: {got}")


def _conception_pass(conn, by_cid, day_ord, state, unwatched=False):
    """Married, co-located, both living: keyed daily dice. Couples split
    across castle structures do not conceive in v1 (accepted under-count).

    The player's own marriage bed is exempt unless `unwatched` — see daily_pass.
    """
    try:
        from db.journey_runtime import travelling_cids
        from db import death_engine as _dth  # noqa: F401 (import guard only)
        journeys_row = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
        journeys = json.loads(journeys_row[0]) if journeys_row and journeys_row[0] else []
        away = travelling_cids(journeys)
    except Exception:
        away = set()

    def _try_conceive(a, b, loc_a, loc_b, mult):
        # The bed's OWN gates — they must share a room, and neither may be on
        # the road. Everything else (who can bear, at what odds) belongs to
        # attempt_conception, which the tryst calls too: one biology, two doors.
        pair = tuple(sorted((a, b)))
        if pair in seen_pairs or loc_a != loc_b:
            return
        seen_pairs.add(pair)
        if a in away or b in away:
            return
        ra, rb = by_cid.get(a), by_cid.get(b)
        if not ra or not rb:
            return  # not in the census: dead, or born without a birthday
        attempt_conception(conn, a, b, day_ord, CONCEIVE_BASE_P_DAY * mult,
                           f"conceive|{day_ord}", state, souls=[ra, rb],
                           allow_player=unwatched)

    seen_pairs = set()
    for a, b, loc_a, loc_b in _rows(
            conn,
            "MATCH (a:Character)-[:MARRIED_TO]->(b:Character), "
            "(a)-[:LOCATED_IN]->(la:LocationNode), "
            "(b)-[:LOCATED_IN]->(lb:LocationNode) "
            "WHERE coalesce(a.is_dead, false) = false "
            "AND coalesce(b.is_dead, false) = false "
            "RETURN a.id, b.id, la.id, lb.id"):
        _try_conceive(a, b, loc_a, loc_b, 1.0)

    # Concubines conceive too (religion epic M8), at a wife's odds since
    # 2026-10-07; their children carry birth_status='concubine_born' (the
    # succession filter reads it under each faith's law). LOVERS conceive too
    # (2026-10-07, LOVER_CONCEIVE_MULT), same odds, same gates (one keep, not
    # on the road); a lover's child is born 'bastard' (_give_birth). A pair
    # who are BOTH married and lovers is rolled once (seen_pairs).
    try:
        from db.religion_mechanics import CONCUBINE_FERTILITY_MULT
        for a, b, loc_a, loc_b in _rows(
                conn,
                "MATCH (a:Character)-[:CONCUBINE_OF]->(b:Character), "
                "(a)-[:LOCATED_IN]->(la:LocationNode), "
                "(b)-[:LOCATED_IN]->(lb:LocationNode) "
                "WHERE coalesce(a.is_dead, false) = false "
                "AND coalesce(b.is_dead, false) = false "
                "RETURN a.id, b.id, la.id, lb.id"):
            _try_conceive(a, b, loc_a, loc_b, CONCUBINE_FERTILITY_MULT)
    except Exception:
        pass  # table appears with religion_mechanics.ensure_schema

    try:
        from db.religion_mechanics import LOVER_CONCEIVE_MULT
        if LOVER_CONCEIVE_MULT > 0:
            for a, b, loc_a, loc_b in _rows(
                    conn,
                    "MATCH (a:Character)-[:IS_LOVER]->(b:Character), "
                    "(a)-[:LOCATED_IN]->(la:LocationNode), "
                    "(b)-[:LOCATED_IN]->(lb:LocationNode) "
                    "WHERE coalesce(a.is_dead, false) = false "
                    "AND coalesce(b.is_dead, false) = false "
                    "RETURN a.id, b.id, la.id, lb.id"):
                _try_conceive(a, b, loc_a, loc_b, LOVER_CONCEIVE_MULT)
    except Exception as exc:
        print(f"[lifecycle] lover conception pass skipped: {exc}")


def _player_ties(conn, m_cid):
    """Is `m_cid` the player's bound wife / concubine, or in his close kin?"""
    try:
        from db import kin, life_deeds
        pid = life_deeds._player(conn)
        if not pid or not m_cid or pid == m_cid:
            return False
        if life_deeds.parents_bound(conn, m_cid, pid):
            return True
        return m_cid in set(kin.close_kin(conn, pid, include_self=False))
    except Exception as exc:
        print(f"[lifecycle] player ties of {m_cid} skipped: {exc}")
        return False


def _lose_child(conn, mother, deed_id, day_ord, events, fact):
    """The aftermath of a child lost (stillbirth / miscarriage): the mother's
    grief, and word to the lord - through word.py, so only a lord with a
    tie to her hears (the county does not), and he KNOWS the deed once told.
    A birth that did not happen is never announced as one."""
    m_cid = mother["cid"]
    try:
        from db import affect
        affect.feel(conn, m_cid, stress=LOSS_STRESS, grave=True,
                    now_min=day_ord * 1440 + 4 * 60, tag="lifecycle",
                    why="child lost")
    except Exception as exc:
        print(f"[lifecycle] grief for {m_cid} skipped: {exc}")
    if events is None or not (mother["noble"] or not mother["placeholder"]):
        return
    # A loss is a private grief: the lord hears of it only when it is his own
    # wife's or concubine's, or his close kin's - never a stranger's.
    if not _player_ties(conn, m_cid):
        return
    try:
        from db import word
        word.send_word(conn, facts=[fact.format(m=word.tok(m_cid))],
                       subjects=[m_cid], origin_id=None, scope="auto",
                       kind="child_lost", at_minute=day_ord * 1440 + 4 * 60,
                       deed_id=deed_id)
    except Exception as exc:
        print(f"[lifecycle] word of the loss skipped: {exc}")


def _maybe_miscarry(conn, mother, day_ord, events, state):
    """One woman, one day, before her belly shows. Deterministic in
    (mother, due day, day). Clears the pregnancy exactly as a delivery does."""
    m_cid = mother["cid"]
    due_ord = mother["due"].toordinal()
    preg = pregnancy_of(conn, m_cid, day_ord)
    if not preg:
        return False
    # Fortnightly pregnancy bump rebake trigger (OI-4773): fires once every 14
    # days from PREG_BUMP_ONSET_DAYS until delivery.
    _dg = int(preg.get("days_gone") or 0)
    if _dg >= PREG_BUMP_ONSET_DAYS and (_dg - PREG_BUMP_ONSET_DAYS) % PREG_BUMP_STEP_DAYS == 0:
        _invalidate_body(m_cid)
    if preg["shows"]:
        # THE PREGNANCY DEED (paternity P2) and THE HUSBAND'S SUSPICION (P3),
        # once: the day the deed is first minted. One existence read on every
        # other day, so the presumed father is worked out only on that day.
        try:
            from db import life_deeds, paternity
            since_ord = preg["since"].toordinal()
            if not _one(conn, "MATCH (d:Deed {id: $id}) RETURN d.id",
                        {"id": f"deed_preg_{m_cid}_{since_ord}"}):
                sire = preg["by"] or None
                father_id, status, _f = paternity.presumed_father(
                    conn, m_cid, sire, since_ord, day_ord)
                if life_deeds.on_pregnancy_shows(
                        conn, m_cid, father_id, since_ord, day_ord)                         and father_id and status == "legitimate"                         and _one(conn, "MATCH (h:Character {id: $h}) "
                                       "WHERE coalesce(h.is_dead, false) = false "
                                       "RETURN h.id", {"h": father_id}):
                    paternity.husband_suspects(
                        conn, m_cid, father_id, sire, since_ord, day_ord,
                        day_ord * 1440 + 4 * 60)
        except Exception as exc:
            print(f"[lifecycle] pregnancy deed skipped: {exc}")
        return False
    if preg["known"] and preg["by"]:
        # She is CERTAIN now (KNOWS_MONTHS): a lover's child's truth becomes
        # hers to keep or tell - the Secret Child deed, learned 'did'. The deed
        # exists only when the sire is not her husband/patron (on_conception).
        try:
            from db import deeds, paternity
            _sc = paternity.secret_child_deed_id(
                m_cid, preg["by"], preg["since"].toordinal())
            if _one(conn, "MATCH (d:Deed {id: $id}) RETURN d.id", {"id": _sc}):
                deeds.learn(conn, m_cid, _sc, "did", day_ord * 1440,
                            feel=False, queue=False)
        except Exception as exc:
            print(f"[lifecycle] secret child knowing skipped: {exc}")
    if preg["days_gone"] < MISCARRIAGE_MIN_DAYS:
        return False
    if h01(f"miscarry|{m_cid}|{due_ord}|{day_ord}") >= MISCARRIAGE_P_DAY:
        return False
    conn.execute("MATCH (c:Character {id: $id}) SET c.pregnant_due = NULL, "
                 "c.pregnant_by = '', c.pregnant_since = NULL", {"id": m_cid})
    _invalidate_body(m_cid)
    _bump_stat(state, "miscarriages")
    if preg["months"] < KNOWS_MONTHS:
        # She did not yet KNOW she carried: nothing was lost that anyone
        # held, so no deed, no grief, no word - the columns clear silently.
        return True
    did = None
    try:
        from db import life_deeds, paternity
        father_id, _, _ = paternity.presumed_father(
            conn, m_cid, mother["by"] or None,
            preg["since"].toordinal() if preg.get("since") else None, day_ord)
        did = life_deeds.on_miscarriage(conn, m_cid, father_id or "", day_ord,
                                        due_ord, months=preg["months"])
    except Exception as exc:
        print(f"[lifecycle] miscarriage deed skipped: {exc}")
    _lose_child(conn, mother, did, day_ord, events,
                "{m} has lost the child she carried.")
    return True


def _give_birth(conn, mother, day_ord, events, state):
    """A new soul — or, on the twin roll, two — deterministic in every
    particular of (mother, due day): crash and catch-up replays converge on
    the same children. The first child keeps the legacy seed exactly, so
    worlds mid-catch-up never mint a duplicate."""
    from db.placeholder_generator import (FEMALE_NAMES, MALE_NAMES,
                                          PEASANT_SURNAMES,
                                          insert_placeholder_char)

    m_cid = mother["cid"]
    due_ord = mother["due"].toordinal()
    base_seed = f"{m_cid}|{due_ord}"

    # Her conception date, read NOW: the pregnancy columns are cleared at the
    # end of this function. NULL on a world older than pregnant_since.
    try:
        _prow = _one(conn, "MATCH (c:Character {id: $id}) "
                           "RETURN c.pregnant_since", {"id": m_cid})
        preg_since = _prow[0] if _prow else None
    except Exception:
        preg_since = None
    since_ord = preg_since.toordinal() if preg_since else None

    # THE LEGAL FATHER (paternity epic): pregnant_by is the SIRE; the name,
    # house, dynasty, faith and heirship below all follow the LEGAL father -
    # her husband (or patron) when the sire is a lover, none when she is unwed.
    sire_id = mother["by"] or None
    from db import paternity
    try:
        father_id, birth_status, _facts = paternity.presumed_father(
            conn, m_cid, sire_id, since_ord, day_ord)
    except Exception as exc:
        print(f"[lifecycle] presumed father skipped for {m_cid}: {exc}")
        father_id, birth_status = sire_id, "legitimate"

    def _settle(child_id):
        try:
            paternity.settle_birth_edges(
                conn, m_cid, child_id, father_id, sire_id, birth_status,
                since_ord, day_ord * 1440 + 4 * 60)
        except Exception as exc:
            print(f"[lifecycle] paternity settle skipped for {child_id}: {exc}")
    # The dynasty column is read on its OWN so a world older than it loses
    # the house label and nothing else — never the birth (the per-column
    # lazy fallback; a blanket one once dropped four fields from a payload).
    f_row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, "
                       "coalesce(c.is_noble, false)",
                 {"id": father_id}) if father_id else None

    def _dynasty_of(cid):
        if not cid:
            return ""
        try:
            row = _one(conn, "MATCH (c:Character {id: $id}) "
                             "RETURN coalesce(c.dynasty, '')", {"id": cid})
        except Exception:
            return ""  # pre-dynasty world
        return (row[0] if row else "") or ""

    mother_dynasty = _dynasty_of(m_cid)
    father_dynasty = _dynasty_of(father_id)

    # A MATRILINEAL match puts the children in the BRIDE's house: her name,
    # her dynasty, her line (noble matches, PHASE 2 D). The flag lives on the
    # MARRIED_TO edge; a world older than the column has none, and every
    # marriage written before it was patrilineal — so the guard falls to
    # False rather than losing the birth.
    matrilineal = False
    if father_id:
        try:
            from db import religion_mechanics as _rm
            matrilineal = _rm.marriage_is_matrilineal(conn, father_id, m_cid)
        except Exception:
            matrilineal = False  # pre-matrilineal world / missing table

    def _bond_ended(m_id, f_id):
        """The parents' bond is over and he is alive: divorced / put aside (a widow's father is dead).
        The newborn is then seated with HIS house (hers when the match was matrilineal), not wherever
        the departed mother now is (on the road, in a stranger's keep)."""
        if not f_id:
            return False
        p = {"m": m_id, "f": f_id}
        if _one(conn, "MATCH (m:Character {id: $m})-[:MARRIED_TO]-(f:Character {id: $f}) "
                      "RETURN m.id ORDER BY m.id LIMIT 1", p) \
                or _one(conn, "MATCH (m:Character {id: $m})-[:CONCUBINE_OF]->(f:Character {id: $f}) "
                              "RETURN m.id ORDER BY m.id LIMIT 1", p):
            return False
        try:
            return bool(_one(conn, "MATCH (m:Character {id: $m})-[:FORMER_SPOUSE_OF]-(f:Character {id: $f}) "
                                   "RETURN m.id ORDER BY m.id LIMIT 1", p)
                        or _one(conn, "MATCH (m:Character {id: $m})-[:FORMER_CONCUBINE_OF]->"
                                      "(f:Character {id: $f}) RETURN m.id ORDER BY m.id LIMIT 1", p))
        except Exception:
            return False   # the marriage-law tables are lazy

    born = []  # names of the newly delivered (empty on a pure replay)
    born_ids = []  # (child_id, gender) beside them, for the word of it
    stillborn = []  # seeds of labours that ended with no living child
    replayed = []  # children a crash replay found already born
    birth_deed = {}  # child_id -> its birth deed id

    def _deliver(seed):
        child_id = f"ch_{zlib.crc32(('birth|' + seed).encode()) & 0xFFFFFFFF:08x}"
        if _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id",
                {"id": child_id}):
            _settle(child_id)
            replayed.append(child_id)   # the deed (idempotent) is re-minted
            return  # crash/catch-up replay — this child already exists
        # STILLBIRTH (Past as Deeds D3, R7): no child node is minted. The
        # pregnancy is cleared below exactly as a delivery clears it; the
        # loss is a private deed. Rolled for the player too (succession exists
        # since Epic A).
        if h01(f"still|{seed}") < STILLBIRTH_P:
            stillborn.append(seed)
            return
        gender = "Male" if h01(f"sex|{seed}") < 0.5 else "Female"
        pool = MALE_NAMES if gender == "Male" else FEMALE_NAMES
        first = pool[int(h01(f"name|{seed}") * len(pool)) % len(pool)]
        is_noble = mother["noble"] or bool(f_row and f_row[1])

        def _house(nm):
            for sep in (" of ", " de "):
                if nm and sep in nm:
                    return f"{sep}{nm.rsplit(sep, 1)[1].strip()}"
            return None

        if is_noble:
            # House follows the father — UNLESS the marriage was matrilineal,
            # in which case the groom joined HER house and the children are
            # hers. Either way the other parent is the fallback.
            if matrilineal:
                house_suffix = _house(mother["name"]) or \
                    _house(f_row[0] if f_row else None) or " of the Hall"
            else:
                house_suffix = _house(f_row[0] if f_row else None) or \
                    _house(mother["name"]) or " of the Hall"
            name = f"{first}{house_suffix}"
        else:
            surname = None
            for nm in ((f_row[0] if f_row else None), mother["name"]):
                if nm and " " in nm and not _house(nm):
                    surname = nm.rsplit(" ", 1)[1]
                    break
            surname = surname or PEASANT_SURNAMES[
                int(h01(f"sur|{seed}") * len(PEASANT_SURNAMES))
                % len(PEASANT_SURNAMES)]
            house_suffix = f" {surname}"
            name = f"{first}{house_suffix}"

        # Seated with the HOUSE the child belongs to: the mother's own place, unless the parents' bond
        # has ended (divorced / put aside) - then the anchor parent's (the father's; hers when matrilineal)
        anchor = m_cid
        if not matrilineal and _bond_ended(m_cid, father_id):
            anchor = father_id
        m_loc = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                           "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"id": anchor})
        child_home = ""
        try:
            hrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')",
                        {"id": anchor})
            child_home = (hrow[0] if hrow and hrow[0] else "") or (m_loc[0] if m_loc else "")
        except Exception:
            child_home = m_loc[0] if m_loc else ""

        insert_placeholder_char(
            conn, child_id, name, _date_cls.fromordinal(day_ord), gender,
            is_noble=is_noble, roles=["Resident"], stress=0, home_id=child_home)
        # The dynasty goes with the house: the father's line, or the
        # mother's when the match was matrilineal. Written EXPLICITLY —
        # insert_placeholder_char leaves the column empty, so a child born
        # in play carried no house at all until now.
        house_dynasty = (mother_dynasty if matrilineal else father_dynasty) \
            or (father_dynasty if matrilineal else mother_dynasty)
        if house_dynasty:
            conn.execute("MATCH (c:Character {id: $id}) SET c.dynasty = $d",
                         {"id": child_id, "d": house_dynasty})
        for parent in filter(None, (father_id, m_cid)):
            conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                         "CREATE (p)-[:IS_PARENT_OF]->(k)",
                         {"p": parent, "k": child_id})
            conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                         "CREATE (k)-[:IS_CHILD_OF]->(p)",
                         {"p": parent, "k": child_id})
        _settle(child_id)   # before the skin line: it reads the SIRED edge
        # THE SKIN LINE (physique.py): the newborn takes its parents' line —
        # tanned if either parent's is — now that the edges exist. Only the
        # child's sheet is written; the parents are read.
        try:
            from db.physique import harmonise_skin_lines_db
            harmonise_skin_lines_db(conn, [child_id])
        except Exception as exc:
            print(f"[physique] skin line skipped for {child_id}: {exc}")
        # Vampire bloodline inheritance: 1 vampire parent -> 50%, 2 -> 75% (dormant until 14).
        try:
            from db import vampire as _vamp_b
            bio_parents = {p for p in (m_cid, sire_id or father_id) if p}
            v_parents = sum(1 for p in sorted(bio_parents)
                            if _vamp_b.is_vampire_cid(conn, p))
            if v_parents:
                p_inh = (_vamp_b.INHERIT_TWO_PARENTS_P if v_parents >= 2
                         else _vamp_b.INHERIT_ONE_PARENT_P)
                if random.Random(f"vampire:born:{child_id}").random() < p_inh:
                    _vamp_b.make_dormant_vampire(conn, child_id)
        except Exception as exc:
            print(f"[lifecycle] vampire inheritance skipped for {child_id}: {exc}")
        if m_loc:
            conn.execute("MATCH (c:Character {id: $id}), "
                         "(l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)",
                         {"id": child_id, "l": m_loc[0]})
        m_bed = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                           "(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"id": anchor})
        if m_bed:
            conn.execute("MATCH (c:Character {id: $id}), "
                         "(r:LocationNode {id: $r}) "
                         "CREATE (c)-[:SLEEPS_AT]->(r)",
                         {"id": child_id, "r": m_bed[0]})
        # Seed live map, dynamic cradle, and player naming/portrait hooks.
        try:
            _m_live = _main_module()
            _locs = getattr(_m_live, "character_locations", None) if _m_live else None
            if isinstance(_locs, dict) and (m_bed or m_loc):
                _locs[child_id] = m_bed[0] if m_bed else m_loc[0]
        except Exception:
            pass
        try:
            from db import infant_care as _ic_b
            _target_place = child_home or (m_loc[0] if m_loc else "")
            if _target_place:
                _ic_b.ensure_cradles_and_nursery(conn, _target_place)
        except Exception:
            pass
        _p_mother = "Player" in (mother.get("roles") or [])
        _p_father = bool(father_id and _one(
            conn, "MATCH (c:Character {id: $id}) WHERE 'Player' IN c.roles RETURN c.id",
            {"id": father_id}))
        if _p_mother or _p_father:
            _pid = m_cid if _p_mother else father_id
            _father_here = bool(_p_father and isinstance(_locs, dict) and _locs.get(_pid) and _locs.get(_pid) == _locs.get(child_id))
            _heard_now = bool(_p_mother or _father_here)
            try:
                if _heard_now:
                    _ensure_met(conn, _pid, child_id)
                import portrait_engine as _pe_b
                _pe_b.enqueue(conn, child_id)
            except Exception:
                pass
            _pn = _load_pending_namings(conn)
            _pn[child_id] = {
                "child_id": child_id, "gender": gender, "mother_id": m_cid,
                "mother_name": mother.get("name") or "", "suggested_first": first,
                "house_suffix": house_suffix, "dob": _date_cls.fromordinal(day_ord).isoformat(),
                "heard": _heard_now, "done": False,
            }
            _save_pending_namings(conn, _pn)
        # The child's faith follows doctrine: most faiths are patrilineal
        # (father first), Judaism is matrilineal (mother first) — with the
        # other parent as fallback either way (religion epic, M2).
        m_rel = _one(conn, "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->"
                           "(r:ReligionNode) RETURN r.id, r.name", {"id": m_cid})
        f_rel = (_one(conn, "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->"
                            "(r:ReligionNode) RETURN r.id, r.name", {"id": father_id})
                 if father_id else None)
        rel = None
        try:
            from db import religion_catalog as _cat
            if m_rel and _cat.doctrine(m_rel[0], "child_faith", "father") == "mother":
                rel = m_rel            # the mother's faith claims her children
            elif f_rel and _cat.doctrine(f_rel[0], "child_faith", "father") == "father":
                rel = f_rel            # patrilineal default
            else:
                rel = m_rel or f_rel   # a matrilineal father's faith does NOT claim them
        except Exception:
            rel = m_rel or f_rel
        if rel:
            conn.execute("MATCH (c:Character {id: $id}), "
                         "(r:ReligionNode {name: $n}) "
                         "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                         {"id": child_id, "n": rel[1]})
        # A son's beard is stamped at birth from the faith just given him
        # (none -> the secular row); beard_of grows it in with the years.
        try:
            from db.physique import stamp_facial_hair
            stamp_facial_hair(conn, child_id, today=_date_cls.fromordinal(day_ord))
        except Exception as exc:
            print(f"[physique] beard stamp skipped for {child_id}: {exc}")
        # Swaddled from the faith just given her (clothes as values).
        try:
            from db.outfit_store import ensure_dressed
            ensure_dressed(conn, child_id, today=_date_cls.fromordinal(day_ord))
        except Exception as exc:
            print(f"[outfit] birth dress skipped for {child_id}: {exc}")

        # A new child reshuffles every line either parent stands in.
        try:
            from db.death_engine import refresh_heirs
            tids = {r[0] for r in _rows(
                conn,
                "MATCH (p:Character {id: $a})-[:HOLDS_TITLE|HEIR_TO]->"
                "(t:TitleNode) RETURN DISTINCT t.id", {"a": m_cid})}
            if father_id:
                tids |= {r[0] for r in _rows(
                    conn,
                    "MATCH (p:Character {id: $a})-[:HOLDS_TITLE|HEIR_TO]->"
                    "(t:TitleNode) RETURN DISTINCT t.id", {"a": father_id})}
            for tid in sorted(tids):
                refresh_heirs(conn, tid)
        except Exception as exc:
            print(f"[lifecycle] heir refresh after birth skipped: {exc}")

        born.append(name)
        born_ids.append((child_id, gender))
        _bump_stat(state, "births")

    _deliver(base_seed)
    # The twin roll — a second soul from the same labour, its own salted seed
    # so the FIRST child's identity never shifts under existing worlds.
    if h01(f"twins|{base_seed}") < TWINS_P:
        _deliver(base_seed + "|t2")
        # IDENTICAL TWINS (wg-tweaks T4): a same-sex pair rolls once on its
        # own stream; an identical follower takes the anchor's sheet and is
        # flagged (physique.lock_identical_twins_db). Run on a replay too —
        # it is idempotent, so a crash between the two deliveries and this
        # still converges.
        try:
            from db.physique import lock_identical_twins_db
            lock_identical_twins_db(conn, [
                f"ch_{zlib.crc32(('birth|' + s).encode()) & 0xFFFFFFFF:08x}"
                for s in (base_seed, base_seed + "|t2")])
        except Exception as exc:
            print(f"[physique] identical twins skipped for {base_seed}: {exc}")

    # The birth deed is minted BEFORE the word, so delivery of the word teaches
    # the deed itself (a lord learns of his own child's birth by the record).
    try:
        from db import life_deeds
        for child_id in [c for c, _g in born_ids] + replayed:
            birth_deed[child_id] = life_deeds.on_birth(
                conn, m_cid, father_id or "", child_id, day_ord)
    except Exception as exc:
        print(f"[lifecycle] birth deeds skipped: {exc}")

    if born and events is not None and (mother["noble"] or not mother["placeholder"]):
        # WORD, not a banner (2026-09-23): a birth under the lord's roof is
        # brought to him by a servant; one in a tied house far off comes by
        # letter; any other he does not hear of (db/word.py). A lady who is
        # the player gave birth herself: that is her own body, not news.
        if "Player" in (mother.get("roles") or []):
            events.append(f"A child is born to you: {' and '.join(born)}.")
        else:
            try:
                from db import word
                kids = [f"{'a son' if g == 'Male' else 'a daughter'}, "
                        f"{word.tok(c)}" for c, g in born_ids]
                if len(kids) >= 2:
                    fact = (f"{word.tok(m_cid)} has been delivered of twins: "
                            f"{' and '.join(kids)}.")
                else:
                    fact = (f"{word.tok(m_cid)} has been delivered of "
                            f"{kids[0]}.")
                word.send_word(conn, facts=[fact],
                               subjects=[m_cid] + [c for c, _g in born_ids],
                               origin_id=None, scope="auto", kind="birth",
                               at_minute=day_ord * 1440 + 4 * 60,
                               deed_id=next((birth_deed[c] for c, _g in born_ids
                                             if birth_deed.get(c)), None))
            except Exception as exc:
                print(f"[lifecycle] word of the birth skipped: {exc}")

    conn.execute("MATCH (c:Character {id: $id}) SET c.pregnant_due = NULL, "
                 "c.pregnant_by = '', c.pregnant_since = NULL", {"id": m_cid})
    _invalidate_body(m_cid)

    # Commoner cross-town / cross-county kin birth visit (player + adjacent counties, capped).
    if born_ids and not mother["noble"]:
        try:
            from db import visits as _visits_b
            _mloc = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                               "RETURN l.id ORDER BY l.id LIMIT 1", {"id": m_cid})
            _visits_b.maybe_dispatch_kin_visit(
                conn, "birth", m_cid, (_mloc[0] if _mloc else ""), day_ord)
        except Exception as exc:
            print(f"[lifecycle] kin birth visit skipped: {exc}")

    # Past as Deeds D3 (R7): the record of the labour, now that the mother is
    # no longer with child and before the maternal roll can kill her. A birth
    # deed only for a child that EXISTS (born_ids); a stillbirth deed, her
    # grief and the lord's word only for one that did not.
    try:
        from db import life_deeds
        for seed in stillborn:
            _bump_stat(state, "stillbirths")
            did = life_deeds.on_stillbirth(conn, m_cid, father_id or "", seed,
                                           day_ord)
            _lose_child(conn, mother, did, day_ord, events,
                        "{m} was delivered of a child born still.")
    except Exception as exc:
        print(f"[lifecycle] birth deeds skipped: {exc}")

    # The birthing bed is dangerous; the roll comes after the child exists.
    # Reaches a female player too (succession exists since Epic A).
    if h01(f"matmort|{m_cid}|{due_ord}") < MATERNAL_DEATH_P:
        _safe_kill(conn, m_cid, "childbirth", day_ord * 1440 + 4 * 60, events)
        _bump_stat(state, "deaths", "childbirth")
        if born_ids:
            try:
                from db import household_generator as _hg_md
                _fort_md = None
                for _bcid, _ in born_ids:
                    _fort_md = _fort_md or _hg_md._fort_around(conn, _bcid)
                _dest_bed = None
                if _fort_md:
                    _hg_md.ensure_nursemaids(conn, fort_id=_fort_md,
                                             today=_date_cls.fromordinal(day_ord))
                    _rms_md = _hg_md._fort_rooms(conn, _fort_md)
                    _dest_bed = _hg_md._children_chamber(
                        conn, _rms_md, _date_cls.fromordinal(day_ord), "")
                if not _dest_bed and father_id:
                    _fbed = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
                                       "WHERE coalesce(c.is_dead, false) = false RETURN r.id ORDER BY r.id LIMIT 1",
                                 {"id": father_id})
                    _dest_bed = _fbed[0] if _fbed else None
                _ml = _main_module()
                _locs_md = getattr(_ml, "character_locations", None) if _ml else None
                for _bcid, _ in born_ids:
                    if _dest_bed:
                        conn.execute("MATCH (c:Character {id: $id})-[s:SLEEPS_AT]->(:LocationNode) DELETE s",
                                     {"id": _bcid})
                        conn.execute("MATCH (c:Character {id: $id}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
                                     {"id": _bcid, "r": _dest_bed})
                        if isinstance(_locs_md, dict):
                            _locs_md[_bcid] = _dest_bed
                try:
                    from db import infant_care as _ic_md
                    _ic_md.settle_carried(conn, m_cid, reason="death")
                    if _fort_md:
                        _ic_md.ensure_cradles_and_nursery(conn, _fort_md)
                except Exception:
                    pass
            except Exception as exc:
                print(f"[lifecycle] maternal death orphan rehome skipped: {exc}")
