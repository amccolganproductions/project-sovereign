"""Market crimes (Commodities Waves 2–5, Phase B4).

Three theft-class crimes tried in the lord's hall:
  * forestalling  — buying up food before market in a hungry county (Lean,
                    Dearth, or Famine) to sell it dear.
  * false_measure — a bound industry master (or merchant) giving short weight
                    at the measure.
  * smuggling     — a ship master in cog_log landing cargo without paying
                    customs (customs_d == 0 and not exempt).

Rules:
  * Never call econ.load or econ.save inside weekly(); mutate the passed-in
    econ dict in memory only.
  * Deterministic h01 (crc32) rolls; iterate dicts in sorted() order; no
    random module.
  * At most MAX_WEEKLY_CRIMES (2) crimes per week realm-wide.
"""
import zlib

from db import deeds
from db import econ_catalog as ec
from db import justice_engine as je
from db import merchant_travel as mt
from db import temperament

MARKET_CRIMES = ("forestalling", "false_measure", "smuggling")
MAX_WEEKLY_CRIMES = 2
PLAYER_WEEKLY_CAP = 1
GREED_THRESHOLD = 20
HUNGRY_BANDS = frozenset({ec.BAND_LEAN, ec.BAND_DEARTH, ec.BAND_FAMINE})
OPEN_CASE_STATES = ("grievance", "accused", "bound_over", "tried")
SOUL_COOLDOWN_WEEKS = 4
SOUL_COOLDOWN_DAYS = SOUL_COOLDOWN_WEEKS * 7


def h01(*parts) -> float:
    key = "|".join(str(p) for p in parts)
    return (zlib.crc32(key.encode("utf-8")) % 100_000) / 100_000.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def forestall_chance(greed: int) -> float:
    """Weekly chance a greedy merchant in a Lean/Dearth/Famine county forestalls."""
    g = int(greed or 0)
    if g < GREED_THRESHOLD:
        return 0.0
    return min(0.95, 0.30 + (g - GREED_THRESHOLD) * 0.01)


def false_measure_chance(greed: int) -> float:
    """Weekly chance a greedy bound master gives short weight (rarer than forestalling)."""
    g = int(greed or 0)
    if g < GREED_THRESHOLD:
        return 0.0
    return min(0.65, 0.12 + (g - GREED_THRESHOLD) * 0.008)


def _county_soke(conn, county_id: str) -> tuple[str, str]:
    """Return (lord_cid, fort_id) for `county_id` (follow finance_policy._unrest_theft)."""
    if not county_id:
        return "", ""
    lord_row = _one(
        conn,
        "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
        "(c:LocationNode {id: $c}) MATCH (h:Character)-[:HOLDS_TITLE]->(t) "
        "RETURN h.id ORDER BY h.id LIMIT 1",
        {"c": county_id},
    )
    lord = str(lord_row[0]) if lord_row and lord_row[0] else ""
    fort_row = _one(
        conn,
        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
        "(f:LocationNode {type: 'Fortification'}) "
        "RETURN f.id ORDER BY f.id LIMIT 1",
        {"c": county_id},
    )
    if not fort_row:
        fort_row = _one(
            conn,
            "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
            "(:LocationNode)-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) "
            "RETURN f.id ORDER BY f.id LIMIT 1",
            {"c": county_id},
        )
    fort_id = str(fort_row[0]) if fort_row and fort_row[0] else ""
    return lord, fort_id


def record_crime(
    conn,
    kind: str,
    actor_cid: str,
    county_id: str,
    d_ord: int,
    tag: str = "",
    extra_detail: dict | None = None,
) -> dict | None:
    """Record a market crime deed and open its hall case (finance_policy._unrest_theft pattern)."""
    if kind not in MARKET_CRIMES or not actor_cid or not county_id:
        return None
    lord, fort_id = _county_soke(conn, county_id)
    d_int = max(1, int(d_ord))
    suffix = str(tag) if tag else f"w{d_int // 7}"
    ev_key = f"{kind}_{county_id}_{actor_cid}_{suffix}"
    deed_id = f"deed_{ev_key}"
    minute = (d_int - 1) * 1440 + 14 * 60 + int(
        h01(kind, county_id, actor_cid, suffix, "min") * 360
    )
    did = deeds.record(
        conn,
        kind,
        actor_cid,
        victim_id=lord,
        fort_id=fort_id,
        county_id=county_id,
        minute=minute,
        crime_key=kind,
        origin="market",
        deed_id=deed_id,
    )
    if not did:
        return None
    detail = dict(extra_detail or {})
    detail.setdefault("market_crime", kind)
    case_id = je.mint_case(
        conn,
        ev_key,
        kind,
        actor_cid,
        accuser_id=lord,
        victim_id=lord,
        fort_id=fort_id,
        county_id=county_id,
        minted_minute=minute,
        detail=detail,
        deed_id=did,
        state="accused" if lord else "grievance",
    )
    return {
        "kind": kind,
        "county": county_id,
        "actor": actor_cid,
        "lord": lord,
        "fort_id": fort_id,
        "deed": did,
        "case": case_id,
    }


def _resolve_merchants_by_county(conn, econ: dict) -> dict[str, list[str]]:
    """Group econ['merchants'] rosters ({settlement_or_county_id: [cid, ...]}) by county_id."""
    raw = econ.get("merchants")
    if not isinstance(raw, dict) or not raw:
        return {}
    counties = econ.get("counties") if isinstance(econ.get("counties"), dict) else {}
    sett_county = {}
    node_county = {}
    if any(k not in counties for k in raw.keys()):
        try:
            hop = mt.hop_table(conn)
            sett_county = hop.get("settlement_county") or {}
            node_county = hop.get("node_county") or {}
        except Exception:
            sett_county = {}
            node_county = {}
    by_county: dict[str, set[str]] = {}
    for loc_id in sorted(raw.keys()):
        cids = raw.get(loc_id)
        if not isinstance(cids, (list, tuple)):
            continue
        cty = loc_id if loc_id in counties else (
            sett_county.get(loc_id) or node_county.get(loc_id) or ""
        )
        if not cty:
            continue
        bucket = by_county.setdefault(str(cty), set())
        for cid in cids:
            if cid and isinstance(cid, str):
                bucket.add(cid)
    return {cty: sorted(bucket) for cty, bucket in sorted(by_county.items()) if bucket}


def _resolve_masters_by_county(econ: dict) -> dict[str, list[str]]:
    """Collect bound industry masters per county from econ['counties'][cid]['industries']."""
    counties = econ.get("counties")
    if not isinstance(counties, dict) or not counties:
        return {}
    by_county: dict[str, set[str]] = {}
    for cty in sorted(counties.keys()):
        cdata = counties.get(cty)
        if not isinstance(cdata, dict):
            continue
        inds = cdata.get("industries")
        if not isinstance(inds, list):
            continue
        bucket = set()
        for ind in inds:
            if not isinstance(ind, dict):
                continue
            if int(ind.get("vacant_since") or 0) > 0:
                continue
            mcid = ind.get("master_cid")
            if mcid and isinstance(mcid, str):
                bucket.add(mcid)
        if bucket:
            by_county[str(cty)] = bucket
    return {cty: sorted(bucket) for cty, bucket in sorted(by_county.items())}


def entry_smuggled(entry: dict) -> bool:
    """Did this `cog_log` landing slip the customs? ONE rule for the weekly pass and the lord's
    search (db/customs.py), so the two stay one store. A landing logged since towns-m2m6 F23
    carries `evaded` (the shipmaster's roll, cogs._evades_customs): an honest ship can owe 0
    (nothing sold, a toll-free day) and is NOT smuggled by it. An older entry has no flag and
    keeps the old rule: unpaid (customs_d == 0) and not exempt."""
    if not isinstance(entry, dict) or entry.get("exempt"):
        return False
    if "evaded" in entry:
        return bool(entry.get("evaded"))
    try:
        return int(entry.get("customs_d")) == 0
    except (TypeError, ValueError):
        return False


def _eligible_smuggling_entries(econ: dict, marks: dict, d_ord: int) -> list[dict]:
    """Filter cog_log for arrivals where customs_d == 0 and not exempt (RV F10)."""
    cog_log = econ.get("cog_log")
    if not isinstance(cog_log, list) or not cog_log:
        return []
    out = []
    for entry in cog_log:
        if not isinstance(entry, dict):
            continue
        if entry.get("customs_d") is None:
            continue
        if not entry_smuggled(entry):
            continue
        master = str(entry.get("master") or entry.get("master_cid") or "")
        port_county = str(entry.get("port_county") or entry.get("county_id") or "")
        if not master or not port_county:
            continue
        cog_id = str(entry.get("cog_id") or "")
        arr_day = int(entry.get("day") if entry.get("day") is not None else d_ord)
        mark_key = f"market_crime:smuggling:{port_county}:{master}:{cog_id}:{arr_day}"
        if marks.get(mark_key):
            continue
        out.append({
            "port_county": port_county,
            "master": master,
            "cog_id": cog_id,
            "day": arr_day,
            "mark_key": mark_key,
        })
    out.sort(key=lambda e: (e["day"], e["port_county"], e["master"], e["cog_id"]))
    return out


def _cooldown_mark_key(cid: str) -> str:
    return f"market_crime:cooldown:{cid}"


def _is_on_cooldown(marks: dict, cid: str, d_int: int) -> bool:
    """True when `cid` committed a market crime within the last 4 weeks (28 days)."""
    if not isinstance(marks, dict) or not cid:
        return False
    last_day = marks.get(_cooldown_mark_key(cid))
    if last_day is None:
        return False
    try:
        last_d = int(last_day)
    except (TypeError, ValueError):
        return False
    return int(d_int) - last_d < SOUL_COOLDOWN_DAYS


def _rotate_counties(ctys: list[str], week_idx: int) -> list[str]:
    """Rotate sorted county list by an h01(week_idx)-chosen offset so MAX_WEEKLY_CRIMES rotates."""
    n = len(ctys)
    if n <= 1:
        return list(ctys)
    offset = int(h01(week_idx) * n) % n
    return list(ctys[offset:]) + list(ctys[:offset])


def _player_counties(conn) -> set[str]:
    try:
        from db import rumours
        return set(rumours._player_counties(conn))
    except Exception:
        return set()


def _filter_alive_non_player(conn, candidate_cids, today_ord: int) -> set[str]:
    """Return candidate cids who are alive, non-player, not gaoled, not outlawed,
    and have no open CaseNode already (F06)."""
    sorted_cids = sorted({str(c) for c in (candidate_cids or ()) if c})
    if not sorted_cids:
        return set()
    je.configure(conn)
    living = {
        str(r[0])
        for r in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND coalesce(c.is_dead, false) = false "
            "AND NOT ('Player' IN c.roles) "
            "AND coalesce(c.gaoled_until_day, 0) <= $today "
            "AND coalesce(c.outlawed, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"ids": sorted_cids, "today": int(today_ord)},
        )
        if r and r[0]
    }
    if not living:
        return set()
    open_accused = {
        str(r[0])
        for r in _rows(
            conn,
            "MATCH (k:CaseNode) WHERE k.accused_id IN $ids "
            "AND k.state IN ['grievance', 'accused', 'bound_over', 'tried'] "
            "RETURN DISTINCT k.accused_id ORDER BY k.accused_id",
            {"ids": sorted(living)},
        )
        if r and r[0]
    }
    return living - open_accused


def weekly(conn, econ: dict, fin_state: dict, d_ord: int) -> dict:
    """Run the weekly market-crimes pass. Mutates `econ` in memory only (never saves).

    At most MAX_WEEKLY_CRIMES (2) crimes are minted per week realm-wide.
    """
    d_int = int(d_ord)
    week_idx = d_int // 7
    if not isinstance(econ, dict):
        return {"crimes": [], "count": 0, "week_idx": week_idx}

    marks = econ.setdefault("deed_marks", {})
    week_count_key = f"market_crimes_week_count:{week_idx}"
    already = int(marks.get(week_count_key) or 0)
    if already >= MAX_WEEKLY_CRIMES:
        return {"crimes": [], "count": 0, "week_idx": week_idx}

    counties = econ.get("counties") if isinstance(econ.get("counties"), dict) else {}
    merchants_by_county = _resolve_merchants_by_county(conn, econ)
    masters_by_county = _resolve_masters_by_county(econ)
    smug_entries = _eligible_smuggling_entries(econ, marks, d_int)

    hungry_counties = _rotate_counties([
        cty for cty in sorted(counties.keys())
        if isinstance(counties.get(cty), dict)
        and str(counties[cty].get("band") or "").strip().casefold() in HUNGRY_BANDS
    ], week_idx)
    master_counties = _rotate_counties(sorted(masters_by_county.keys()), week_idx)

    candidate_cids: set[str] = set()
    for cty in hungry_counties:
        candidate_cids.update(merchants_by_county.get(cty, ()))
    for cids in masters_by_county.values():
        candidate_cids.update(cids)
    for e in smug_entries:
        candidate_cids.add(e["master"])

    candidate_cids = {
        cid for cid in candidate_cids if not _is_on_cooldown(marks, cid, d_int)
    }
    if not candidate_cids:
        return {"crimes": [], "count": 0, "week_idx": week_idx}

    # Batched filter: living, non-player, not gaoled, not outlawed, no open case.
    living = _filter_alive_non_player(conn, candidate_cids, d_int)
    if not living:
        return {"crimes": [], "count": 0, "week_idx": week_idx}

    # Batched temperament values (greed) for eligible candidates.
    vals = temperament.values_for(conn, sorted(living))

    minted: list[dict] = []
    charged_this_week: set[str] = set()
    p_counties = _player_counties(conn)
    p_week_key = f"market_crimes_player_week_count:{week_idx}"
    p_already = int(marks.get(p_week_key) or 0)

    def _run_pass(cap: int, *, only=None, skip=None) -> int:
        added = 0
        def _ok(cty: str) -> bool:
            return (only is None or cty in only) and (skip is None or cty not in skip)
        # 1. Smuggling
        for e in smug_entries:
            if already + len(minted) >= cap:
                return added
            if not _ok(e["port_county"]):
                continue
            master = e["master"]
            if master not in living or master in charged_this_week or _is_on_cooldown(marks, master, d_int):
                continue
            tag = f"cog_{e['cog_id']}_d{e['day']}" if e["cog_id"] else f"d{e['day']}"
            res = record_crime(conn, "smuggling", master, e["port_county"], d_int, tag=tag,
                               extra_detail={"cog_id": e["cog_id"], "arrival_day": e["day"], "customs_d": 0})
            marks[e["mark_key"]] = d_int
            if res:
                marks[_cooldown_mark_key(master)] = d_int
                minted.append(res); charged_this_week.add(master); added += 1
        # 2. Forestalling
        for cty in hungry_counties:
            if already + len(minted) >= cap:
                return added
            if not _ok(cty):
                continue
            for cid in merchants_by_county.get(cty, ()):
                if already + len(minted) >= cap:
                    return added
                if cid not in living or cid in charged_this_week or _is_on_cooldown(marks, cid, d_int):
                    continue
                mark_key = f"market_crime:forestalling:{cty}:{cid}:w{week_idx}"
                if marks.get(mark_key):
                    continue
                chance = forestall_chance(int((vals.get(cid) or {}).get("greed") or 0))
                if chance > 0.0 and h01("forestalling", cty, cid, week_idx) < chance:
                    res = record_crime(conn, "forestalling", cid, cty, d_int, tag=f"w{week_idx}",
                                       extra_detail={"band": str((counties.get(cty) or {}).get("band") or "")})
                    marks[mark_key] = d_int
                    if res:
                        marks[_cooldown_mark_key(cid)] = d_int
                        minted.append(res); charged_this_week.add(cid); added += 1
        # 3. False measure
        for cty in master_counties:
            if already + len(minted) >= cap:
                return added
            if not _ok(cty):
                continue
            for cid in masters_by_county.get(cty, ()):
                if already + len(minted) >= cap:
                    return added
                if cid not in living or cid in charged_this_week or _is_on_cooldown(marks, cid, d_int):
                    continue
                mark_key = f"market_crime:false_measure:{cty}:{cid}:w{week_idx}"
                if marks.get(mark_key):
                    continue
                chance = false_measure_chance(int((vals.get(cid) or {}).get("greed") or 0))
                if chance > 0.0 and h01("false_measure", cty, cid, week_idx) < chance:
                    res = record_crime(conn, "false_measure", cid, cty, d_int, tag=f"w{week_idx}")
                    marks[mark_key] = d_int
                    if res:
                        marks[_cooldown_mark_key(cid)] = d_int
                        minted.append(res); charged_this_week.add(cid); added += 1
        return added

    # Dedicated player-county cadence slot FIRST so player counties never vanish behind realm cap.
    if p_counties and p_already < PLAYER_WEEKLY_CAP:
        p_cap = min(MAX_WEEKLY_CRIMES, already + (PLAYER_WEEKLY_CAP - p_already))
        p_added = _run_pass(p_cap, only=p_counties)
        if p_added:
            marks[p_week_key] = p_already + p_added
    # Remaining realm-wide slots (rotated across non-player counties; fallback to player if realm is empty).
    if already + len(minted) < MAX_WEEKLY_CRIMES:
        _run_pass(MAX_WEEKLY_CRIMES, skip=p_counties if p_counties else None)
    if p_counties and already + len(minted) < MAX_WEEKLY_CRIMES:
        p_fb = _run_pass(MAX_WEEKLY_CRIMES, only=p_counties)
        if p_fb:
            marks[p_week_key] = int(marks.get(p_week_key) or 0) + p_fb

    if minted:
        marks[week_count_key] = already + len(minted)

    return {"crimes": minted, "count": len(minted), "week_idx": week_idx}


_INSPECT_ROLES = frozenset({"market warden", "reeve", "sheriff", "bailiff"})


def can_inspect_measures(conn, player_cid: str) -> bool:
    """True when `player_cid` has lordship, nobility, or market-officer standing."""
    if not player_cid:
        return False
    if _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1", {"p": player_cid}):
        return True
    r = _one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.is_noble, false), c.roles", {"p": player_cid})
    return bool(r and (r[0] or ({str(x).strip().lower() for x in (r[1] or [])} & _INSPECT_ROLES)))


def inspect_stall_measures(conn, player_cid: str, structure_id: str, stall_id: str,
                           keeper_cid: str | None = None, g_date=None, *, locations=None) -> dict:
    """Test a market stall's weights & measures (once per stall per day; mirrors mill_counter)."""
    from db import drama_engine, econ, market_stalls as ms, trade_engine as te
    fail = lambda msg, **kw: {"ok": False, "found": False, "reason": msg, **kw}
    town = te._market_town_of(conn, structure_id)
    ctxt = te.shop_of(conn, structure_id, lord_cid=player_cid) if town else None
    if not ctxt:
        return fail("There are no market stalls here.")
    if (shut := te._market_shut(conn, ctxt)):
        return fail(shut)
    if not can_inspect_measures(conn, player_cid):
        return fail("You have no standing to test a stallholder's weights.")
    if not te._lord_at_market_ring(conn, town, pid=player_cid, master_cid=keeper_cid, spot=(locations or {}).get(player_cid)):
        return fail("You must stand at the market to test the scales.", not_here=True)
    st = ms.get_stall_by_id(ms.resolve_market_stalls(conn, town, structure_id, g_date).get("stalls"), stall_id)
    if not st or not st.get("open") or not st.get("keeper_cid"):
        return fail("No stallholder keeps that pitch right now.")
    if keeper_cid and str(keeper_cid) != str(st["keeper_cid"]):
        return fail("That stallholder does not keep that pitch.")
    keeper_cid = str(st["keeper_cid"])
    if keeper_cid == player_cid:
        return fail("You cannot inspect your own stall.")
    d_int, blob = int(ctxt["day_ord"]), ctxt["blob"]
    checked = {k: int(v) for k, v in (blob.get("stall_measures") or {}).items() if int(v or -1) == d_int}
    if checked.get(stall_id) == d_int:
        return fail("You have already tested this stall's weights today.", already_checked=True)
    checked[stall_id] = d_int
    blob["stall_measures"] = checked
    te._save_blob(conn, structure_id, blob)
    county_id, week_idx = ctxt.get("county") or "", d_int // 7
    soke_lord, fort_id = _county_soke(conn, county_id)
    own = bool(soke_lord and soke_lord == player_cid)
    vals = temperament.values_of(conn, keeper_cid)
    if not vals:
        temperament.roll_for(conn, keeper_cid, temperament.age_of(conn, keeper_cid))
        vals = temperament.values_of(conn, keeper_cid)
    chance = false_measure_chance(int((vals or {}).get("greed") or 0))
    if not (chance > 0.0 and h01("stall_measure", county_id, keeper_cid, week_idx) < chance):
        return {"ok": True, "found": False, "deed": None, "case": None, "own_county": own,
                "stall_id": stall_id, "keeper_cid": keeper_cid, "reason": "The weights and measures are true."}
    now_min = int(drama_engine.now_abs(conn)) if hasattr(drama_engine, "now_abs") else (d_int - 1) * 1440 + 600
    tag, did, case_id = f"stall_{stall_id}_w{week_idx}", None, None
    if own:
        res = record_crime(conn, "false_measure", keeper_cid, county_id, d_int, tag=tag,
                           extra_detail={"structure_id": structure_id, "stall_id": stall_id})
        did, case_id = (res["deed"], res["case"]) if res else (None, None)
        if case_id:
            je.mark_lord_told(conn, case_id, now_min)
        reason = "Short weight caught at the scales; the case is entered on your hall roll."
    else:
        did = deeds.record(conn, "false_measure", keeper_cid, victim_id=soke_lord, place_id=structure_id,
                           fort_id=fort_id, county_id=county_id, minute=now_min, crime_key="false_measure",
                           origin="market", deed_id=f"deed_false_measure_{county_id}_{keeper_cid}_{tag}")
        reason = "Short weight caught at the scales; you hold no court in this county."
    if did:
        deeds.learn(conn, player_cid, did, "saw", now_min, queue=False)
        if isinstance(ctxt.get("econ"), dict):
            ctxt["econ"].setdefault("deed_marks", {})[_cooldown_mark_key(keeper_cid)] = d_int
            econ.save(conn, ctxt["econ"])
    return {"ok": True, "found": True, "deed": did, "case": case_id, "own_county": own,
            "stall_id": stall_id, "keeper_cid": keeper_cid, "reason": reason}

