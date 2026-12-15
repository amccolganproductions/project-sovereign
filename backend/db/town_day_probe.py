"""Town day probe (Living Towns): the townsman's day across morning, afternoon, evening and weather.

Pins the commoner branch of `db/schedule_model.py` (`resolve_schedule`):
  TD1 10:00, ordinary day: the share "About the streets" among non-field commoners is between 0.15
      and 0.40.
  TD2 14:00: some are "At the market" AND some are "About the streets"; the set who are in the
      settlement at 14:00 (either label) SHARES at least one soul with the 10:00 street set, and is
      not a subset of it.
  TD3 16:30: nobody is "At the market"; the share "About the streets" is between 0.08 and 0.35.
  TD4 gradual turnover: take the "About the streets" sets at every 15 minutes from 09:15 to 11:15;
      the set at 09:15 and the set at 11:15 differ; and NO single 15-minute step replaces more than
      half of the set it started from.
  TD5 18:30: the share "Taking the evening air" is between 0.05 and 0.30; at 20:30 nobody is.
  TD6 weather: with `weather_at` patched to rain (sky "rain", storm False) the 10:00 street share is
      less than half of the dry share; patched to a storm (storm True) nobody is "About the
      streets" or "Taking the evening air" at any of 10:00, 14:00, 18:30 and no field soul is "In
      the fields"; and `weather_at` was called at most a handful of times for the whole town pass
      (count the calls: not once per soul).
  TD7 determinism: the same (soul, date, minute) asked twice gives the same activity and node.
  TD8 market day at 14:00: the share "At the market" is larger than on the ordinary day.
  TD9 untouched branches: every activity returned for the town's commoners at 10:00, 14:00, 16:30,
      18:30 is one of: the eight existing labels, "Taking the evening air", "Asleep", or one that
      starts "An evening cup at "; print any other label seen (do not fail on a non-commoner's
      label: say who he is).

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_day_probe
"""
import datetime
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
from db import lieges  # noqa: E402
from db import outfit_store  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import weather  # noqa: E402

conn = main.conn


def rows(q, p=None):
    return ph.rows(conn, q, p)


g_row = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")
TODAY = (g_row[0][0] if g_row and g_row[0][0] else None) or datetime.date(1066, 3, 1)
ORIG_TIME = int(g_row[0][1]) if g_row and g_row[0][1] is not None else 480


def set_clock(minute, day=None):
    conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": day or TODAY, "t": int(minute)},
    )


def residents_of(sid):
    out = set()
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id",
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id",
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id",
    ):
        for (cid,) in rows(q, {"s": sid}):
            out.add(cid)
    return sorted(out)


def non_commoner_reason(cid):
    """If `cid` takes a branch above `# Commoners: the working day` in
    resolve_schedule, return who he is; else None."""
    if sm._journey_of(conn, cid):
        return "on a road journey"
    if sm._away_with_lord(conn, cid):
        return "in the lord's company"
    crow = rows(
        "MATCH (c:Character {id: $id}) RETURN c.name, c.roles, coalesce(c.is_noble, false)",
        {"id": cid},
    )
    name = (crow[0][0] if crow and crow[0][0] else cid)
    roles = list((crow[0][1] if crow and crow[0][1] else []) or [])
    is_noble = bool(crow[0][2]) if crow else False
    role_set = set(roles)
    if "Player" in role_set or lieges.is_ruler(conn, cid):
        return f"{name} (ruler: {roles})"
    if role_set & sm.CLERGY_ROLES:
        return f"{name} (clergy: {roles})"
    if role_set & sm.COUNCIL_ROLES:
        return f"{name} (council: {roles})"
    if sm.SHERIFF_ROLE_NAME in role_set:
        return f"{name} (sheriff: {roles})"
    if any(r in role_set for r in sm.REEVE_ROLE_NAMES):
        return f"{name} (reeve/mayor: {roles})"
    if sm.CLERK_ROLE_NAME in role_set and not is_noble:
        return f"{name} (the reeve's clerk: {roles})"
    if is_noble:
        return f"{name} (noble: {roles})"
    if outfit_store.is_martial(roles):
        return f"{name} (martial: {roles})"
    return None


# ===== Find the largest built Settlement (at least 150 commoner souls) =====
built = []
for sid, sname in rows(
    "MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id, s.name ORDER BY s.id"
):
    n_struct = rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' RETURN count(b)",
        {"s": sid},
    )[0][0]
    if n_struct > 0:
        res = residents_of(sid)
        reasons = {c: non_commoner_reason(c) for c in res}
        comms = [c for c in res if reasons[c] is None]
        built.append((len(comms), int(n_struct), sid, sname, res, comms, reasons))
built.sort(reverse=True)
check("substrate: the world has at least one built Settlement", bool(built), str(len(built)))

TOWN = built[0][2]
if built[0][0] >= 150:
    SIDS = [TOWN]
    ALL_RES = list(built[0][4])
    COMMONERS = list(built[0][5])
    NON_COMM_REASON = dict(built[0][6])
    SETTLEMENT_OF = {c: TOWN for c in ALL_RES}
    print(f"[town_day_probe] using largest built Settlement {TOWN} ({built[0][3]}): "
          f"{len(COMMONERS)} commoners ({len(ALL_RES)} total residents)")
else:
    print(f"[town_day_probe] largest built Settlement {TOWN} has {built[0][0]} commoners (< 150); "
          f"taking every built Settlement's residents together ({len(built)} settlements)")
    SIDS = [b[2] for b in built]
    ALL_RES, COMMONERS = [], []
    NON_COMM_REASON, SETTLEMENT_OF = {}, {}
    for _nc, _ns, sid, _sn, res, comms, reasons in built:
        for c in res:
            if c not in SETTLEMENT_OF:
                ALL_RES.append(c)
                SETTLEMENT_OF[c] = sid
                NON_COMM_REASON[c] = reasons[c]
        for c in comms:
            if c not in COMMONERS:
                COMMONERS.append(c)
    if len(COMMONERS) < 150:
        houses = [r[0] for r in rows(
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id",
            {"s": TOWN},
        )]
        special = sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME} | set(sm.REEVE_ROLE_NAMES)
        extra = [cid for cid, rls, noble in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
            "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id"
        ) if cid not in SETTLEMENT_OF and not noble and not (set(rls or []) & special)
          and not outfit_store.is_martial(rls or [])][:(160 - len(COMMONERS))]
        for i, cid in enumerate(extra):
            hs = houses[i % len(houses)]
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                         {"c": cid, "s": hs})
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Craftsman'], c.is_noble = false",
                         {"c": cid})
            ALL_RES.append(cid)
            COMMONERS.append(cid)
            SETTLEMENT_OF[cid] = TOWN
            NON_COMM_REASON[cid] = None

check("substrate: at least 150 commoners in the sample", len(COMMONERS) >= 150, str(len(COMMONERS)))

# Identify field vs non-field commoners; if the town has no field hands on this world copy,
# stamp a small handful of commoners as Peasant so TD6's field check is non-vacuous.
FIELD_SET = set()
for cid in COMMONERS:
    rls = rows("MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    if rls and set(rls[0][0] or []) & sm.FIELD_ROLES:
        FIELD_SET.add(cid)
if len(FIELD_SET) < 6:
    for cid in COMMONERS[:10]:
        conn.execute("MATCH (c:Character {id: $id}) SET c.roles = ['Peasant']", {"id": cid})
        FIELD_SET.add(cid)
NON_FIELD = [c for c in COMMONERS if c not in FIELD_SET]
check("substrate: both field and non-field commoners present",
      len(FIELD_SET) >= 6 and len(NON_FIELD) >= 120,
      f"field={len(FIELD_SET)} non_field={len(NON_FIELD)}")

# Ordinary and market day per settlement via _is_market_day.
ORD_DAY, MKT_DAY = {}, {}
for sid in SIDS:
    for k in range(14):
        d = TODAY + datetime.timedelta(days=k)
        if sm._is_market_day(sid, d):
            MKT_DAY.setdefault(sid, d)
        elif d.weekday() in (1, 2):
            # An ORDINARY day is a Tuesday or Wednesday: no faith keeps a weekly day then
            # (db/holy_day.py), so these checks see the plain working day (day of rest, WP-H).
            ORD_DAY.setdefault(sid, d)
check("substrate: ordinary day and market day found via _is_market_day",
      all(sid in ORD_DAY and sid in MKT_DAY for sid in SIDS),
      str((ORD_DAY.get(TOWN), MKT_DAY.get(TOWN))))


def eval_souls(souls, minute, market=False):
    """Evaluate resolve_schedule(conn, cid) for `souls` at `minute` on each
    settlement's ordinary (or market) day."""
    out = {}
    by_day = {}
    for cid in souls:
        sid = SETTLEMENT_OF[cid]
        d = MKT_DAY[sid] if market else ORD_DAY[sid]
        by_day.setdefault(d, []).append(cid)
    for d, cids in by_day.items():
        set_clock(minute, d)
        for cid in cids:
            out[cid] = sm.resolve_schedule(conn, cid)
    return out


_orig_weather_at = weather.weather_at


def _make_weather_stub(sky="clear", storm=False, log=None):
    def _stub(conn, node_id=None, minute=None, county_id=None):
        if log is not None:
            log.append((node_id, minute))
        return {
            "county": county_id,
            "sky": sky,
            "storm": bool(storm),
            "strength": 0.95 if storm else (0.6 if sky in ("rain", "snow") else 0.0),
            "cover": 0.9 if sky in ("rain", "snow") else 0.1,
            "fog": 0.0,
            "lying": 0.0,
            "temp": 12.0,
            "wind": [1.0, 0.0],
        }
    return _stub


try:
    # Patch weather.weather_at to "clear" for every check except TD6.
    weather.weather_at = _make_weather_stub(sky="clear", storm=False)
    sm._WET_MEMO.clear()

    # ===== TD1: 10:00, ordinary day ===================================================
    s_1000 = eval_souls(COMMONERS, 10 * 60, market=False)
    street_1000_nf = {c for c in NON_FIELD if (s_1000[c] or {}).get("activity") == "About the streets"}
    street_1000_all = {c for c in COMMONERS if (s_1000[c] or {}).get("activity") == "About the streets"}
    share_1000_nf = len(street_1000_nf) / len(NON_FIELD)
    check(
        "TD1 10:00, ordinary day: share 'About the streets' among non-field commoners is between 0.15 and 0.40",
        0.15 <= share_1000_nf <= 0.40
        and all((s_1000[c].get("node") or {}).get("id") == SETTLEMENT_OF[c] for c in street_1000_nf),
        f"share={share_1000_nf:.3f} ({len(street_1000_nf)}/{len(NON_FIELD)})",
    )

    # ===== TD2: 14:00, ordinary day ===================================================
    s_1400 = eval_souls(COMMONERS, 14 * 60, market=False)
    mkt_1400 = {c for c in COMMONERS if (s_1400[c] or {}).get("activity") == "At the market"}
    str_1400 = {c for c in COMMONERS if (s_1400[c] or {}).get("activity") == "About the streets"}
    either_1400 = mkt_1400 | str_1400
    shared_10_14 = either_1400 & street_1000_all
    not_subset_10_14 = bool(either_1400 - street_1000_all)
    check(
        "TD2 14:00: some 'At the market' AND some 'About the streets'; 14:00 settlement set shares >=1 soul with 10:00 street set and is not a subset",
        bool(mkt_1400) and bool(str_1400) and len(shared_10_14) >= 1 and not_subset_10_14,
        f"mkt={len(mkt_1400)} street={len(str_1400)} shared={len(shared_10_14)} new={len(either_1400 - street_1000_all)}",
    )

    # ===== TD3: late afternoon & post-market-close, ordinary day ======================
    # 2026-12-07 (commit 51812e0a): market close and _day_end follow seasonal civil_dusk
    # (world_clock.market_hours / _day_end = min(18:00, dusk - 25)) so autumn/winter streets
    # wind down with the light instead of closing at a hardcoded 16:00/18:00.
    import world_clock as _wc_td
    _dusk_ord = int(_wc_td.sun_times(ORD_DAY[TOWN])["civil_dusk"])
    _mkt_close_ord = _wc_td.market_hours(ORD_DAY[TOWN], is_fair=False)[1]
    _late_aft = min(16 * 60 + 30, _dusk_ord - 45)
    _after_mkt = _mkt_close_ord + 25
    s_late = eval_souls(COMMONERS, _late_aft, market=False)
    s_post_mkt = eval_souls(COMMONERS, _after_mkt, market=False)
    mkt_after = [c for c in COMMONERS if (s_post_mkt[c] or {}).get("activity") == "At the market"]
    str_late_nf = [c for c in NON_FIELD if (s_late[c] or {}).get("activity") == "About the streets"]
    str_late_all = [c for c in COMMONERS if (s_late[c] or {}).get("activity") == "About the streets"]
    share_late_nf = len(str_late_nf) / len(NON_FIELD)
    share_late_all = len(str_late_all) / len(COMMONERS)
    check(
        f"TD3 after market close ({_wc_td.format_hm(_after_mkt)}): nobody is 'At the market'; late afternoon ({_wc_td.format_hm(_late_aft)}) share 'About the streets' is between 0.08 and 0.35",
        not mkt_after and 0.08 <= share_late_nf <= 0.35 and 0.08 <= share_late_all <= 0.35,
        f"mkt_after={len(mkt_after)} share_nf={share_late_nf:.3f} share_all={share_late_all:.3f}",
    )

    # ===== TD4: gradual turnover 09:15..11:15 every 15 minutes ========================
    q_mins = list(range(9 * 60 + 15, 11 * 60 + 16, 15))
    q_sets = {}
    for m in q_mins:
        snap = eval_souls(COMMONERS, m, market=False)
        q_sets[m] = {c for c in COMMONERS if (snap[c] or {}).get("activity") == "About the streets"}
    step_violations = []
    for m1, m2 in zip(q_mins, q_mins[1:]):
        s1, s2 = q_sets[m1], q_sets[m2]
        replaced = len(s1 - s2)
        if not s1 or replaced > len(s1) / 2.0:
            step_violations.append((f"{m1 // 60:02d}:{m1 % 60:02d}->{m2 // 60:02d}:{m2 % 60:02d}",
                                    replaced, len(s1)))
    check(
        "TD4 gradual turnover: 09:15 and 11:15 'About the streets' sets differ, and no 15-minute step replaces more than half",
        q_sets[9 * 60 + 15] != q_sets[11 * 60 + 15] and not step_violations,
        f"diff_0915_1115={len(q_sets[9 * 60 + 15] ^ q_sets[11 * 60 + 15])} violations={step_violations}",
    )

    # ===== TD5: dusk-anchored evening air and 20:30 ===================================
    # 2026-12-07 (commit 51812e0a): evening air runs [_ev_lo, _ev_hi] anchored to civil_dusk
    # ([min(18:00, dusk-45), min(20:00, dusk+20)]), so sample at min(18:30, dusk - 10).
    _ev_mid = min(18 * 60 + 30, _dusk_ord - 10)
    s_ev = eval_souls(COMMONERS, _ev_mid, market=False)
    s_2030 = eval_souls(COMMONERS, 20 * 60 + 30, market=False)
    air_ev = [c for c in COMMONERS if (s_ev[c] or {}).get("activity") == "Taking the evening air"]
    air_2030 = [c for c in COMMONERS if (s_2030[c] or {}).get("activity") == "Taking the evening air"]
    share_ev = len(air_ev) / len(COMMONERS)
    check(
        f"TD5 evening air ({_wc_td.format_hm(_ev_mid)}): share 'Taking the evening air' is between 0.05 and 0.30; at 20:30 nobody is",
        0.05 <= share_ev <= 0.30 and not air_2030
        and all((s_ev[c].get("node") or {}).get("id") == SETTLEMENT_OF[c] for c in air_ev),
        f"share_ev={share_ev:.3f} ({len(air_ev)}/{len(COMMONERS)}) count_2030={len(air_2030)}",
    )

    # ===== TD6: weather (rain and storm, and memoised call count) =====================
    dry_fields_1000 = [c for c in FIELD_SET if (s_1000[c] or {}).get("activity") == "In the fields"]
    rain_calls = []
    weather.weather_at = _make_weather_stub(sky="rain", storm=False, log=rain_calls)
    sm._WET_MEMO.clear()
    s_rain_1000 = eval_souls(COMMONERS, 10 * 60, market=False)
    rain_street_nf = [c for c in NON_FIELD if (s_rain_1000[c] or {}).get("activity") == "About the streets"]
    rain_share_1000 = len(rain_street_nf) / len(NON_FIELD)

    storm_calls = []
    weather.weather_at = _make_weather_stub(sky="rain", storm=True, log=storm_calls)
    sm._WET_MEMO.clear()
    s_storm_1000 = eval_souls(COMMONERS, 10 * 60, market=False)
    s_storm_1400 = eval_souls(COMMONERS, 14 * 60, market=False)
    s_storm_1830 = eval_souls(COMMONERS, 18 * 60 + 30, market=False)
    storm_stroll = [
        (m, c, (sn[c] or {}).get("activity"))
        for m, sn in ((10 * 60, s_storm_1000), (14 * 60, s_storm_1400), (18 * 60 + 30, s_storm_1830))
        for c in COMMONERS
        if (sn[c] or {}).get("activity") in ("About the streets", "Taking the evening air")
    ]
    storm_fields = [
        (m, c, (sn[c] or {}).get("activity"))
        for m, sn in ((10 * 60, s_storm_1000), (14 * 60, s_storm_1400), (18 * 60 + 30, s_storm_1830))
        for c in FIELD_SET
        if (sn[c] or {}).get("activity") == "In the fields"
    ]
    max_expected_calls = 4 * len(SIDS)
    check(
        "TD6 weather: rain 10:00 street share < half of dry; storm has nobody 'About the streets', 'Taking the evening air', or 'In the fields'; weather_at called once per (place, hour)",
        bool(dry_fields_1000)
        and 0 < rain_share_1000 < 0.5 * share_1000_nf
        and not storm_stroll
        and not storm_fields
        and 1 <= len(rain_calls) <= len(SIDS)
        and 3 <= len(storm_calls) <= max_expected_calls,
        f"dry_share={share_1000_nf:.3f} rain_share={rain_share_1000:.3f} "
        f"storm_stroll={storm_stroll[:3]} storm_fields={storm_fields[:3]} "
        f"rain_calls={len(rain_calls)} storm_calls={len(storm_calls)}",
    )

    # Restore "clear" weather stub for TD7..TD9.
    weather.weather_at = _make_weather_stub(sky="clear", storm=False)
    sm._WET_MEMO.clear()

    # ===== TD7: determinism ===========================================================
    det_bad = []
    for m in (10 * 60, 14 * 60, 18 * 60 + 30):
        first = eval_souls(COMMONERS[:60], m, market=False)
        sm._WET_MEMO.clear()
        second = eval_souls(COMMONERS[:60], m, market=False)
        for cid in COMMONERS[:60]:
            if first[cid] != second[cid]:
                det_bad.append((m, cid, first[cid], second[cid]))
    check(
        "TD7 determinism: the same (soul, date, minute) asked twice gives the same activity and node",
        not det_bad,
        str(det_bad[:3]),
    )

    # ===== TD8: market day at 14:00 ===================================================
    s_mkt_1400 = eval_souls(COMMONERS, 14 * 60, market=True)
    mkt_ord_share = len(mkt_1400) / len(COMMONERS)
    mkt_day_set = {c for c in COMMONERS if (s_mkt_1400[c] or {}).get("activity") == "At the market"}
    mkt_day_share = len(mkt_day_set) / len(COMMONERS)
    check(
        "TD8 market day at 14:00: share 'At the market' is larger than on the ordinary day",
        mkt_day_share > mkt_ord_share,
        f"market_day={mkt_day_share:.3f} ({len(mkt_day_set)}) vs ordinary={mkt_ord_share:.3f} ({len(mkt_1400)})",
    )

    # ===== TD9: untouched branches & allowed commoner labels ==========================
    ALLOWED_COMMONER_ACTS = {
        "About the streets",
        "At the market",
        "At their labours",
        "In the fields",
        "At the hearth",
        "At table",
        "Dinner at the market",
        "At a cookshop",
        "Taking the evening air",
        "Asleep",
        # the day of rest (db/holy_day.py): not seen on a Tue/Wed ordinary day, allowed anyway
        "Gathering for the office",
        "At the holy office",
        "After the office",
        "At prayer",
        "Keeping the day at the hearth",
        # 2026-12-07 (commit 51812e0a): patrolling town watchmen and market criers
        "On patrol",
        "Walking the watch",
        "Calling the market",
        "Breaking their fast",
    } | set(sc.ERRAND_ACTS)    # the townsfolk's errands (towns-missing B2, street_crowd)
    bad_td9 = []
    non_commoner_seen = []
    for m in (10 * 60, 14 * 60, 16 * 60 + 30, 18 * 60 + 30):
        snap_all = eval_souls(ALL_RES, m, market=False)
        for cid in ALL_RES:
            act = (snap_all[cid] or {}).get("activity") or ""
            if (act in ALLOWED_COMMONER_ACTS or act.startswith("An evening cup at ")
                    or act.startswith("At table at ")       # the noon custom (venue_life)
                    or act.startswith(("Delivering ", "Bringing manor tallies ", "Fetching provisions ", "Visiting "))):
                continue
            who = NON_COMM_REASON.get(cid)
            if who is not None:
                non_commoner_seen.append((f"{m // 60:02d}:{m % 60:02d}", cid, who, act))
            else:
                bad_td9.append((f"{m // 60:02d}:{m % 60:02d}", cid, act))
    for t_str, cid, who, act in non_commoner_seen:
        print(f"  [TD9 non-commoner] {t_str} {cid}: {who} -> {act!r}")
    check(
        "TD9 untouched branches: every commoner activity at 10:00, 14:00, 16:30, 18:30 is in the allowed set",
        not bad_td9,
        str(bad_td9[:5]),
    )

    # ===== TD10 (P2.1d): yard labours share is stable per (cid, day, hour) ============
    yard_home = {}
    for cid in NON_FIELD:
        h = sm._home_of(conn, cid)
        if h and h.get("type") == "Structure" and sm._YARD_TRADE_RE.search(h.get("name") or ""):
            yard_home[cid] = h["id"]
    td10_rehomed = []
    if not yard_home:
        # Fresh world-gen populates only Residential structures (population_engine.py); backfill
        # up to 4 yard-trade shops in TOWN on the copy and house up to 12 non-field commoners in
        # them so TD10 always exercises _yard_labours rather than skipping vacuously.
        from db import generate_on_demand as _god_td10
        from db.placeholder_generator import OCCUPATIONS as _OCC_TD10
        import json as _json_td10
        _y_structs = []
        for _bid, _bname, _bblob in rows(
                "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                "WHERE b.type = 'Structure' RETURN b.id, b.name, b.blob ORDER BY b.id", {"s": TOWN}):
            if sm._YARD_TRADE_RE.search(_bname or ""):
                try:
                    _bsub = (_json_td10.loads(_bblob or "{}") or {}).get("charter_subcategory") or ""
                except Exception:
                    _bsub = ""
                _y_structs.append((_bid, _bsub))
        if _y_structs:
            _staged = _y_structs[:4]
            for _ybid, _ysub in _staged:
                if not rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) "
                            "RETURN c.id ORDER BY c.id LIMIT 1", {"b": _ybid}):
                    _god_td10.backfill_structure_occupants(conn, _ybid)
            sm._ERRAND_STRUCTS.clear()
            _mtitles = {_OCC_TD10.get(_ysub, ("Keeper", 1))[0].lower() for _ybid, _ysub in _staged}
            for _idx, _cid in enumerate(NON_FIELD):
                if len(td10_rehomed) >= 12:
                    break
                if SETTLEMENT_OF.get(_cid) != TOWN:
                    continue
                _h = sm._home_of(conn, _cid)
                if not _h or _h.get("type") != "Structure":
                    continue
                _rrow = rows("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": _cid})
                _rls = (_rrow[0][0] if _rrow else None) or []
                if any(str(r).strip().lower() in _mtitles for r in _rls):
                    continue
                _dst = _staged[len(td10_rehomed) % len(_staged)][0]
                conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": _cid})
                conn.execute("MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
                             "CREATE (c)-[:LOCATED_IN]->(b)", {"c": _cid, "b": _dst})
                td10_rehomed.append((_cid, _h["id"]))
                yard_home[_cid] = _dst
    yard_cands = sorted(yard_home)
    try:
        if yard_cands:
            # Three minutes within hour 10: whenever a soul is "At their labours", her yard vs indoor
            # answer (node + door_of) is identical across the whole hour (never flickers within an hour).
            y_m05 = eval_souls(yard_cands, 10 * 60 + 5, market=False)
            y_m30 = eval_souls(yard_cands, 10 * 60 + 30, market=False)
            y_m55 = eval_souls(yard_cands, 10 * 60 + 55, market=False)
            flicker = []
            for cid in yard_cands:
                seen_lab = set()
                for sn in (y_m05, y_m30, y_m55):
                    s = sn[cid] or {}
                    if s.get("activity") == "At their labours":
                        seen_lab.add(((s.get("node") or {}).get("id"), s.get("door_of")))
                if len(seen_lab) > 1:
                    flicker.append((cid, seen_lab))
            # Across daylight working hours (9..17), some trade-lot non-masters take yard labours,
            # and at 08:00 and 20:00 none do.
            yard_hits = 0
            for hh in range(9, 18):
                sn = eval_souls(yard_cands, hh * 60 + 10, market=False)
                for cid in yard_cands:
                    s = sn[cid] or {}
                    if (s.get("activity") == "At their labours"
                            and (s.get("node") or {}).get("id") == SETTLEMENT_OF[cid]
                            and s.get("door_of") == yard_home[cid]):
                        yard_hits += 1
            y_08 = eval_souls(yard_cands, 8 * 60, market=False)
            y_20 = eval_souls(yard_cands, 20 * 60, market=False)
            bad_off_hrs = [
                (m, cid) for m, sn in ((8 * 60, y_08), (20 * 60, y_20)) for cid in yard_cands
                if (sn[cid] or {}).get("activity") == "At their labours"
                and (sn[cid].get("node") or {}).get("id") == SETTLEMENT_OF[cid]
            ]
            check(
                "TD10 (P2.1d) yard labours are stable within each hour (cid, day, hour), occur in 9-17, never at 08:00/20:00",
                not flicker and yard_hits >= 1 and not bad_off_hrs,
                f"cands={len(yard_cands)} hits={yard_hits} flicker={flicker[:3]} off_hrs={bad_off_hrs[:3]}",
            )
        else:
            print("  [TD10] no non-field commoners in yard-trade structures on this world copy")
    finally:
        for _cid, _orig_bid in td10_rehomed:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": _cid})
            conn.execute("MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
                         "CREATE (c)-[:LOCATED_IN]->(b)", {"c": _cid, "b": _orig_bid})
finally:
    weather.weather_at = _orig_weather_at
    sm._WET_MEMO.clear()
    set_clock(ORIG_TIME, TODAY)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
