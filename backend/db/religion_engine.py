"""
religion_engine.py — the world-level religion pass (religion epic, M5+).

A per-calendar-day pass in the lifecycle_engine tradition: own cursor on
GameState.religion_state (namespaced key "cursor" — the same JSON column
also carries the piety ledger and the reserved holy-war slot), 30-day
catch-up clamp, keyed dice only, restart-safe.

Owns (grown milestone by milestone):
  M5  — the cursor skeleton
  M6  — feast announcements to the player journal (eve / day / missed)
  M13 — fervor decay & spikes, open-heresy accusation genesis,
        excommunication penance lift
  war epic — the reserved religion_state["holy_war"] slot

Fort-level ceremony seeding does NOT live here — it rides drama's
ensure_seeded day loop (religion_ceremonies.seed_holy_day) so it inherits
the 14-day catch-up-equivalence invariant for free.
"""
import json

from db import religion
from db import religion_calendar
from db import religion_catalog as catalog

CATCHUP_MAX_DAYS = 30

_ALTERS = [
    "ALTER TABLE GameState ADD religion_state STRING DEFAULT ''",
]

_configured = {"done": False}


def configure(conn):
    if conn.__dict__.get("_sov_ddl_religion_engine"):
        return
    for stmt in _ALTERS:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    _configured["done"] = True
    conn.__dict__["_sov_ddl_religion_engine"] = True


def _load_state(conn):
    row = religion._one(conn, "MATCH (g:GameState) RETURN g.religion_state")
    if not row or not row[0]:
        return {}
    try:
        return json.loads(row[0])
    except Exception:
        return {}


def _save_state(conn, state):
    conn.execute("MATCH (g:GameState) SET g.religion_state = $s",
                 {"s": json.dumps(state)})


def daily_pass(conn, today_ord, events):
    """Once per crossed calendar day; iterates missed days. Cheap no-op when
    the cursor is current. Returns days processed."""
    configure(conn)
    state = _load_state(conn)
    cursor = int(state.get("cursor") or 0)
    if cursor >= today_ord:
        return 0
    if cursor == 0 or today_ord - cursor > CATCHUP_MAX_DAYS:
        skipped = max(0, today_ord - CATCHUP_MAX_DAYS - cursor) if cursor else 0
        cursor = today_ord - 1 if cursor == 0 else today_ord - CATCHUP_MAX_DAYS
        if skipped:
            print(f"[religion] catch-up clamped; {skipped} days skipped")

    days = 0
    for d in range(cursor + 1, today_ord + 1):
        _run_day(conn, d, d == today_ord, events, state)
        days += 1
    # Re-read before saving: religion.reprice_faith (the monthly drift) writes the same column
    # mid-pass, and this pass's dict was loaded before it. Only the cursor and the faith-policy
    # store (which the pass mutates in `state`) are this pass's to write.
    from db import faith_policy
    fresh = _load_state(conn)
    fresh["cursor"] = today_ord
    for k in faith_policy.PASS_KEYS:
        if k in state:
            fresh[k] = state[k]
    _save_state(conn, fresh)
    return days


def _run_day(conn, day_ord, is_today, events, state):
    """One calendar day of world-level religion: feast news to the player's
    chronicle (M6), baptism scheduling for week-old noble babes (M6);
    fervor & conflict hook in at M13."""
    import datetime
    day = datetime.date.fromordinal(day_ord)

    # ---- the player's feast calendar --------------------------------------
    prow = religion._one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                               "RETURN p.id LIMIT 1")
    pid = prow[0] if prow else None
    if pid:
        p_faith, _ = religion.religion_of(conn, pid)
        home = religion._one(conn,
                             "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                             "(l:LocationNode) RETURN l.id", {"id": pid})
        local_faith = religion.county_faith(conn, home[0]) if home else None
        faiths = {f for f in (p_faith, local_faith) if f}
        for rid in sorted(faiths):
            for feast in religion_calendar.feasts_for(rid, day):
                if is_today:
                    _journal(conn, pid,
                             f"Today is {feast['name']}. "
                             f"The {catalog.get(rid)['adjective']} faithful keep the day.",
                             f"feast_{day.year}_{feast['key']}")
                    events.append(f"It is {feast['name']}.")
                elif feast.get("tier") == "major":
                    _journal(conn, pid,
                             f"{feast['name']} came and went while the road "
                             f"had you.", f"feast_{day.year}_{feast['key']}_missed")
            # feast-eve foreshadowing, live days only
            if is_today:
                nxt = religion_calendar.next_feast(rid, day)
                if nxt and (nxt[0] - day).days == 1:
                    _journal(conn, pid,
                             f"Tomorrow is {nxt[1]['name']}. The kitchens "
                             f"are already loud.",
                             f"feast_{nxt[0].year}_{nxt[1]['key']}_eve")

    # ---- weekly: fervor breathes (religion epic M13) -----------------------
    if day_ord % 7 == 5:
        try:
            _fervor_week(conn, day_ord, events)
        except Exception as exc:
            print(f"[religion] fervor week skipped: {exc}")

    # a major feast warms its faith's fervor by a point
    for rid, feast in religion_calendar.feasts_on(day):
        if feast.get("tier") == "major":
            bump_fervor(conn, rid, 1)

    # ---- monthly: minority drift toward the state faith + secret faiths
    # coming due (religion epic M11) ----------------------------------------
    if day_ord % 30 == 17:
        try:
            _conversion_month(conn, day_ord, events, state)
        except Exception as exc:
            print(f"[religion] conversion month skipped: {exc}")

    # ---- baptisms: noble babes are named a week after the birth -----------
    # Resolve fort via life_deeds.home_fort so babes in Rooms (2 hops under
    # Structure -> Fortification) and Structures (1 hop) both schedule.
    baptised = set()
    try:
        from db import life_deeds as _ld_bap
        from db import religion_ceremonies
        week_old = religion._rows(
            conn,
            "MATCH (k:Character) WHERE coalesce(k.is_noble, false) = true "
            "AND k.dob = $dob AND coalesce(k.is_dead, false) = false "
            "RETURN k.id ORDER BY k.id",
            {"dob": day - datetime.timedelta(days=7)})
        for (k_cid,) in week_old:
            f_id = _ld_bap.home_fort(conn, _ld_bap.location_of(conn, k_cid))
            if f_id and religion_ceremonies.schedule_baptism(
                    conn, f_id, k_cid, day):
                baptised.add(k_cid)
    except Exception as exc:
        print(f"[religion] baptism scheduling skipped: {exc}")

    # ---- naming for EVERY birth (deed reactions): a babe the baptism above
    # did not take (a commoner's, or a noble's with no chaplain to be found)
    # is named the same day by a plain naming deed - same deed id as the
    # rite's, so a rite that does come later converges on one deed.
    try:
        _name_the_rest(conn, day, baptised)
    except Exception as exc:
        print(f"[religion] plain namings skipped: {exc}")

    try:
        from db import religious_vows
        religious_vows.daily_vows_tick(conn, day_ord)
    except Exception as exc: print(f"[religion] daily vows tick skipped: {exc}")
    try:
        from db import confession
        confession.daily_tick(conn, day_ord)
    except ImportError: pass
    except Exception as exc: print(f"[religion] daily confession tick skipped: {exc}")


def _name_the_rest(conn, day, baptised):
    """One query for the babes 7-21 days old; roster + officiant cached per
    fort. The 7-day cohort is today's namings; babes of 8-21 days with no
    naming deed yet are the SWEEP - a noble babe whose baptism was scheduled
    but whose rite never resolved (an NPC fort out of the player's bubble, a
    long catch-up or Span), or one in a Room two hops under its fort that the
    baptism query (a place DIRECTLY under a Fortification) never matched. The
    naming is dated the seventh day after the birth, as it would have been."""
    import datetime
    from db import life_deeds
    babes = religion._rows(
        conn,
        "MATCH (k:Character) WHERE k.dob >= $lo AND k.dob <= $hi "
        "AND coalesce(k.is_dead, false) = false "
        "RETURN k.id, k.dob ORDER BY k.dob DESC, k.id",
        {"lo": day - datetime.timedelta(days=21),
         "hi": day - datetime.timedelta(days=7)})[:200]
    old_ids = [f"deed_naming_{k}" for k, dob in babes
               if dob != day - datetime.timedelta(days=7)]
    named = set()
    if old_ids:
        named = {r[0] for r in religion._rows(
            conn, "MATCH (d:Deed) WHERE d.id IN $ids RETURN d.id",
            {"ids": old_ids})}
    cache = {}
    done = 0
    for k_cid, dob in babes:
        if k_cid in baptised or f"deed_naming_{k_cid}" in named:
            continue
        if done >= 60:
            break
        done += 1
        fort = life_deeds.home_fort(conn, life_deeds.location_of(conn, k_cid))
        officiant = ""
        if fort:
            if fort not in cache:
                cache[fort] = _fort_clergy(conn, fort)
            officiant = cache[fort]
        life_deeds.on_naming_plain(
            conn, k_cid, (dob + datetime.timedelta(days=7)).toordinal(),
            fort_id=fort, officiant=officiant)


def _fort_clergy(conn, fort):
    """The fort's chaplain / priest cid, or '' - cheap and never raises."""
    try:
        from db import drama_engine as de
        from db import religion_ceremonies
        roster = de._load_roster(conn, fort)
        m = religion_ceremonies._officiant(
            conn, roster, religion.fort_faith(conn, fort))
        return (m or {}).get("cid") or ""
    except Exception:
        return ""


def bump_fervor(conn, rel_id, delta, why=""):
    """The one gate for fervor changes (clamped 0..100). Heresy verdicts,
    feasts and — one day — war calls all pass through here."""
    row = religion._one(conn, "MATCH (r:ReligionNode {id: $id}) "
                              "RETURN coalesce(r.fervor, 50)",
                        {"id": catalog.resolve_id(rel_id)})
    if not row:
        return None
    new = max(0, min(100, int(row[0]) + int(delta)))
    conn.execute("MATCH (r:ReligionNode {id: $id}) SET r.fervor = $f",
                 {"id": catalog.resolve_id(rel_id), "f": new})
    religion._FERVOR_CACHE["at"] = None
    return new


def _fervor_week(conn, day_ord, events):
    """Fervor decays one point a week toward each faith's doctrine baseline;
    at white heat (>= 70) there is talk of holy war — TALK ONLY, a texture
    line reserved for the war epic to fulfil (religion_state.holy_war stays
    a reserved slot)."""
    hot = None
    for rid, ferv in religion._rows(
            conn, "MATCH (r:ReligionNode) RETURN r.id, coalesce(r.fervor, 50)"):
        base = catalog.get(rid)["fervor"]
        cur = int(ferv)
        if cur > base:
            bump_fervor(conn, rid, -1)
        elif cur < base:
            bump_fervor(conn, rid, 1)
        if cur >= 70 and not (catalog.get(rid)["legacy"] or catalog.get(rid)["secret_only"]):
            hot = hot or rid
    if hot:
        prow = religion._one(conn, "MATCH (p:Character) WHERE 'Player' IN "
                                   "p.roles RETURN p.id LIMIT 1")
        if prow:
            year = day_ord // 365
            _journal(conn, prow[0],
                     f"The {catalog.get(hot)['adjective']} holy houses grow hot. "
                     f"There is talk of holy war. Nothing has come of it. Yet.",
                     f"war_talk_{year}_{hot}")


def _journal(conn, pid, text, dedup_key):
    try:
        import player_api
        player_api._write_player_memory(pid, text, dedup_key=dedup_key)
    except Exception:
        pass  # headless runs have no player_api configured


def _conversion_month(conn, day_ord, events, rstate=None):
    """Once a month: (a) minority followers drift toward their county's
    state faith (Cynical drift twice as fast, the Zealous never); (b) secret
    faiths come due — gone public where the land permits, else a keyed coin
    between open apostasy and a quiet, costly recanting.

    CONVERSION V1: the drift is scaled by the county's faith policy (tolerate x1, encourage x3,
    enforce x10 - db/faith_policy.py), and the same walk tallies every soul's faith per county into
    religion_state['faith_tally']. `rstate` is the daily pass's own dict (the pass saves it); None
    (a direct call) loads it and saves the policy keys at the end."""
    from db.religion_mechanics import (DRIFT_P_MONTH, REVEAL_P_MONTH,
                                       RECANT_PIETY)
    from db import faith_policy, faith_seeds
    month = day_ord // 30
    h01 = religion.h01
    own_state = rstate is None
    if own_state:
        rstate = faith_policy.load(conn)
    loc_county = faith_policy.LocCounty(conn)
    county_title = {co: faith_policy.title_of_county(conn, co) for co in loc_county.counties}
    tallies = {}
    chapel_faith = {tid: faith_seeds.chapel_faith_for(rstate, tid)
                    for tid in (rstate.get(faith_seeds.CHAPELS_KEY) or {})}

    county_cache = {}

    def state_of(loc):
        if loc not in county_cache:
            county_cache[loc] = religion.county_faith(conn, loc) if loc else None
        return county_cache[loc]

    rows = religion._rows(
        conn,
        "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode), "
        "(c)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "OPTIONAL MATCH (s:LocationNode)-[:CONTAINS]->(l) "
        "RETURN c.id, r.id, c.visible_traits, l.id, l.type, s.id, c.roles, "
        "coalesce(c.is_placeholder, false), coalesce(c.is_noble, false), coalesce(c.council_of, '')")
    # A ruler (any title holder) and the clergy never drift: a ruler changes faith only by his own act or
    # decision, clergy are replaced and not converted (conversion.md section 2 C1, C8). The policy
    # multiplier and the chapel's pull move COMMONER placeholders only; every other noble keeps the base
    # drift. (The tally below still counts everyone.)
    from db import conversion_missions
    words = conversion_missions._clergy_words()
    holders = {r[0] for r in religion._rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT c.id")}
    drifted = 0
    for cid, rid, traits, lid, ltype, sid, roles, is_ph, is_noble, council_of in rows:
        home = sid if ltype == "Structure" and sid else lid
        state = state_of(home)
        county = loc_county.county_of(lid)
        now = rid
        t = set(traits or [])
        fixed = cid in holders or conversion_missions._is_clergy(roles, words)
        commoner = bool(is_ph) and not is_noble and not council_of and not fixed
        if (state and catalog.resolve_id(rid) != catalog.resolve_id(state) and "Zealous" not in t
                and not fixed):
            mult = (faith_policy.drift_mult(rstate, county_title.get(county))
                    if (county and commoner) else 1.0)
            p = DRIFT_P_MONTH * (2.0 if "Cynical" in t else 1.0) * mult
            if h01(f"drift|{cid}|{month}") < p:
                religion.follow(conn, cid, state)
                religion.reprice_faith(conn, cid, rid, state)   # P6: a public change, the knowers re-price
                drifted += 1
                now = state
        if county and now == rid and "Zealous" not in t and commoner:
            # O1: a chapel of another faith in THIS county: an extra drift, whatever the policy
            cf = chapel_faith.get(county_title.get(county))
            if cf and catalog.resolve_id(rid) != cf:
                p = DRIFT_P_MONTH * faith_seeds.CHAPEL_DRIFT_X * (2.0 if "Cynical" in t else 1.0)
                if h01(f"chapelseed|{cid}|{month}") < p:
                    religion.follow(conn, cid, cf)
                    religion.reprice_faith(conn, cid, rid, cf)
                    drifted += 1
                    now = cf
        if county:
            f = catalog.resolve_id(now)
            tl = tallies.setdefault(county, {})
            tl[f] = tl.get(f, 0) + 1
    try:
        faith_seeds.moon_stirs(conn, tallies, {co: tid for co, tid in county_title.items() if tid}, month)
    except Exception as exc:
        print(f"[religion] the Moon's stirring skipped: {exc}")
    faith_policy.store_tallies(rstate, tallies,
                               {co: tid for co, tid in county_title.items() if tid}, month)
    try:
        for co in faith_policy.after_conversion_month(conn, rstate, month):
            if co:
                faith_policy.refit_church(conn, co, rstate)
    except Exception as exc:
        print(f"[religion] county church refit skipped: {exc}")
    # No line (2026-09-23): who quietly takes up the land's faith is nothing
    # the lord knows out of his own sight.

    revealed = 0
    for cid, secret, lid, ltype, sid in religion._rows(
            conn,
            "MATCH (c:Character)-[:SECRETLY_FOLLOWS]->(r:ReligionNode), "
            "(c)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
            "OPTIONAL MATCH (s:LocationNode)-[:CONTAINS]->(l) "
            "RETURN c.id, r.id, l.id, l.type, s.id"):
        if h01(f"reveal|{cid}|{month}") >= REVEAL_P_MONTH:
            continue
        home = sid if ltype == "Structure" and sid else lid
        state = state_of(home)
        # P6: a secret_only faith (atheism) drifts and is revealed like any
        # other secret faith - the old "nobody professes nothing out loud"
        # skip is gone (user 11-02: atheism can be made public).
        old_pub = religion.religion_of(conn, cid)[0]
        if state and catalog.resolve_id(secret) == catalog.resolve_id(state):
            religion.follow(conn, cid, secret)
            conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->"
                         "(:ReligionNode) DELETE r", {"c": cid})
            religion.reprice_faith(conn, cid, old_pub, secret)
            revealed += 1
        elif h01(f"apostasy|{cid}|{month}") < 0.5:
            religion.follow(conn, cid, secret)   # open apostasy — M12's fuel
            conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->"
                         "(:ReligionNode) DELETE r", {"c": cid})
            religion.reprice_faith(conn, cid, old_pub, secret)
            revealed += 1
        else:
            conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->"
                         "(:ReligionNode) DELETE r", {"c": cid})
            religion.grant_piety(conn, cid, RECANT_PIETY, "recant")
            religion.recant_faith(conn, cid)   # exposed at a trial, now abjured: priced by the open faith again
    # No line (2026-09-23): whispers reach the lord through souls who carry
    # them (the drama engine's rumours), not through a banner.
    if own_state:
        faith_policy.save_keys(conn, rstate)
