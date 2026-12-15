"""Hunger as politics: the dearth edicts, right of wreck, and hoarding check (db/econ_edicts.py).

Owns:
  * ECON_MOTION_KINDS — the seven structured council/docket motions:
      econ_open_barn {county_id}
      econ_buy_grain {county_id}
      econ_forbid_export {county_id}
      econ_assize {county_id}
      econ_remit {county_id}
      econ_claim_wreck {wreck_id}
      econ_return_wreck {wreck_id}
  * apply(conn, fe, pid, title_id, motion, by="decree", econ_st=None, fin_state=None)
    — when econ_st / fin_state are None (HTTP / council / decree path), loads and
      saves them and records deeds immediately; when given (the AI path inside
      _run_month), mutates them in memory without loading or saving and queues
      deed records for after-commit.
  * month_check(conn, econ, fin_state, d) — flushes any queued AI deeds, lapses
    open wrecks older than 30 days into the county store, and checks every lord
    for hoard_in_dearth (> 12 weeks of household need in the barn while a held
    county has been in Dearth/Famine >= 4 weeks and no open_barn in 60 days;
    once per 180 days per lord in deed_marks; spread to that county's people
    through life_deeds.know).
"""
import datetime
import math

from db import econ
from db import econ_catalog as ec
from db import finance_model as fm

ECON_MOTION_KINDS = (
    "econ_open_barn",
    "econ_buy_grain",
    "econ_forbid_export",
    "econ_assize",
    "econ_remit",
    "econ_claim_wreck",
    "econ_return_wreck",
)

CHOICE_LABELS = {
    "econ_open_barn": "Open the lord's barn",
    "econ_buy_grain": "Buy grain",
    "econ_forbid_export": "Forbid grain leaving the county",
    "econ_assize": "Set the assize of bread",
    "econ_remit": "Remit the render",
    "econ_claim_wreck": "Claim the wreck",
    "econ_return_wreck": "Return the wreck",
}

OPEN_BARN_WEEKS = 8.0
BUY_GRAIN_WEEKS = 4.0
BUY_GRAIN_CARRIAGE_MULT = 1.2
BUY_GRAIN_HOPS_MAX = 3
# Economy round 2 R5: the steward haggles what the lord PAYS an outside seller, x (1 - HAGGLE_BUY * eff/20)
HAGGLE_BUY = 0.10

EDICT_DAYS = {
    "buy_grain": 28,
    "forbid_export": 56,
    "assize": 56,
    "remit": 90,
}

REMIT_UNREST_DELTA = -3
WRECK_LAPSE_DAYS = 30

HOARD_BARN_WEEKS = 12.0
HOARD_DEARTH_DAYS = 28
HOARD_OPEN_BARN_WINDOW_D = 60
HOARD_COOLDOWN_D = 180

_TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
_BAND_RANK = {
    ec.BAND_PLENTY: 4,
    ec.BAND_ENOUGH: 3,
    ec.BAND_LEAN: 2,
    ec.BAND_DEARTH: 1,
    ec.BAND_FAMINE: 0,
}


def _rows(conn, q, p=None):
    if conn is None:
        return []
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _fe(fe_mod=None):
    if fe_mod is not None:
        return fe_mod
    from db import finance_engine as _fe_mod
    return _fe_mod


def _county_name(conn, cid: str) -> str:
    if not cid:
        return "the county"
    if conn is not None:
        try:
            row = _one(
                conn,
                "MATCH (c:LocationNode {id: $id}) RETURN c.name ORDER BY c.id LIMIT 1",
                {"id": cid},
            )
            if row and row[0]:
                return str(row[0])
        except Exception:
            pass
    return str(cid)


def _county_forts_map(conn) -> dict:
    if conn is None:
        return {}
    cdict = getattr(conn, "__dict__", None)
    if isinstance(cdict, dict) and isinstance(cdict.get("_sov_county_forts"), dict):
        return cdict["_sov_county_forts"]
    out = {}
    try:
        for cid, fid in _rows(
            conn,
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->"
            "(f:LocationNode {type: 'Fortification'}) "
            "RETURN c.id, f.id ORDER BY c.id, f.id",
        ):
            out.setdefault(str(cid), str(fid))
    except Exception:
        pass
    if isinstance(cdict, dict):
        cdict["_sov_county_forts"] = out
    return out


def _resolve_lord_and_seat(conn, fe, pid: str, title_id: str, county_id: str = ""):
    """Return (actor_id, top_title_id, top_tier, seat_fort_id)."""
    fe = _fe(fe)
    actor = str(pid or "")
    tid = str(title_id or "")

    if not actor and tid and conn is not None:
        row = _one(
            conn,
            "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
            "RETURN h.id ORDER BY h.id LIMIT 1",
            {"t": tid},
        )
        if row and row[0]:
            actor = str(row[0])

    if not actor and county_id and conn is not None:
        row = _one(
            conn,
            "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
            "(c:LocationNode {id: $c}) "
            "OPTIONAL MATCH (h:Character)-[:HOLDS_TITLE]->(t) "
            "RETURN t.id, h.id ORDER BY t.id, h.id LIMIT 1",
            {"c": county_id},
        )
        if row:
            if not tid and row[0]:
                tid = str(row[0])
            if row[1]:
                actor = str(row[1])

    top_tid = tid
    top_tier = "Count"
    if actor and conn is not None:
        held = _rows(
            conn,
            "MATCH (c:Character {id: $h})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id, t.tier ORDER BY t.id",
            {"h": actor},
        )
        if held:
            best = max(held, key=lambda r: (_TIER_ORDER.get(str(r[1] or "Count"), 0), str(r[0])))
            top_tid = str(best[0])
            top_tier = str(best[1] or "Count")
            if not tid:
                tid = top_tid
    elif tid and conn is not None:
        row = _one(
            conn,
            "MATCH (t:TitleNode {id: $t}) RETURN t.tier ORDER BY t.id LIMIT 1",
            {"t": tid},
        )
        if row and row[0]:
            top_tier = str(row[0])

    c_forts = _county_forts_map(conn)
    seat = ""
    if top_tid and conn is not None:
        seat = fe._seat_fort(conn, top_tid) or ""
    if not seat and tid and tid != top_tid and conn is not None:
        seat = fe._seat_fort(conn, tid) or ""
    if not seat and county_id:
        seat = c_forts.get(county_id, "")
    return actor, (top_tid or tid), top_tier, seat


def _ensure_barn_ready(conn, fe, econ_st: dict, fort_id: str, tier_str: str, in_memory: bool):
    if not fort_id or not isinstance(econ_st, dict):
        return
    barns = econ_st.setdefault("barns", {})
    if fort_id in barns:
        return
    tier_n = fm.HOUSEHOLD_TIER.get(tier_str or "Count", 2)
    if not in_memory and conn is not None:
        try:
            fe.larder_of(conn, fort_id, tier_n, econ=econ_st)
            return
        except Exception:
            pass
    seed = fm.LARDER_SEED_BASE + fm.LARDER_SEED_PER_TIER * int(tier_n)
    barns[fort_id] = {"grain_sack": round(float(seed) / 25.0, 2)} if seed > 0 else {}


def _county_knowers(conn, county_id: str, fort_id: str = "", exclude_id: str = "") -> list:
    """Living non-player souls in `county_id` (or `fort_id`) to learn a public county deed."""
    if conn is None or not county_id:
        return []
    out = []
    seen = {str(exclude_id or "")}
    if fort_id:
        try:
            from db import life_deeds
            for c in life_deeds.household(conn, fort_id):
                if c and c not in seen:
                    seen.add(c)
                    out.append(c)
        except Exception:
            pass
    try:
        loc_ids = [county_id]
        for r in _rows(
            conn,
            "MATCH (co:LocationNode {id: $c})-[:CONTAINS]->(l1:LocationNode) "
            "RETURN l1.id ORDER BY l1.id",
            {"c": county_id},
        ):
            if r and r[0]:
                loc_ids.append(str(r[0]))
        for r in _rows(
            conn,
            "MATCH (co:LocationNode {id: $c})-[:CONTAINS]->(:LocationNode)"
            "-[:CONTAINS]->(l2:LocationNode) "
            "RETURN l2.id ORDER BY l2.id",
            {"c": county_id},
        ):
            if r and r[0]:
                loc_ids.append(str(r[0]))
        for r in _rows(
            conn,
            "MATCH (c:Character) WHERE c.home_id IN $ids "
            "AND coalesce(c.is_dead, false) = false "
            "AND NOT 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id LIMIT 60",
            {"ids": loc_ids},
        ):
            cid = str(r[0] or "")
            if cid and cid not in seen:
                seen.add(cid)
                out.append(cid)
        if len(out) < 60:
            for r in _rows(
                conn,
                "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
                "AND NOT 'Player' IN c.roles "
                "RETURN c.id ORDER BY c.id LIMIT 60",
                {"ids": loc_ids},
            ):
                cid = str(r[0] or "")
                if cid and cid not in seen:
                    seen.add(cid)
                    out.append(cid)
    except Exception:
        pass
    return out[:60]


def _record_or_queue_deed(
    conn,
    kind: str,
    actor_id: str,
    county_id: str,
    fort_id: str,
    day_ord: int,
    in_memory: bool,
    econ_st: dict,
    fin_state: dict,
    deed_id: str = "",
    spread: bool = False,
):
    if not actor_id or not kind:
        return None
    minute = int(day_ord) * 1440 + 720
    did = deed_id or f"deed_{kind}_{actor_id}_{county_id or fort_id}_{day_ord}"
    spec = {
        "kind": "deed",
        "deed_kind": kind,
        "actor_id": actor_id,
        "county_id": str(county_id or ""),
        "fort_id": str(fort_id or ""),
        "minute": minute,
        "deed_id": did,
        "spread": bool(spread),
    }
    if in_memory:
        if isinstance(econ_st, dict):
            econ_st.setdefault("deed_queue", []).append(spec)
        if isinstance(fin_state, dict):
            fin_state.setdefault("econ_deed_queue", []).append(spec)
        return spec
    return _execute_deed_spec(conn, spec)


def _execute_deed_spec(conn, spec: dict):
    if conn is None or not isinstance(spec, dict):
        return None
    try:
        from db import deeds
        did = deeds.record(
            conn,
            spec.get("deed_kind") or spec.get("kind") or "",
            spec.get("actor_id") or "",
            county_id=spec.get("county_id") or "",
            fort_id=spec.get("fort_id") or "",
            minute=int(spec.get("minute") or 0) or None,
            deed_id=spec.get("deed_id") or None,
        )
        if did and spec.get("spread"):
            try:
                from db import life_deeds
                knowers = _county_knowers(
                    conn,
                    spec.get("county_id") or "",
                    spec.get("fort_id") or "",
                    exclude_id=spec.get("actor_id") or "",
                )
                if knowers:
                    life_deeds.know(
                        conn,
                        did,
                        knowers,
                        int(spec.get("minute") or 0),
                        kind=spec.get("deed_kind") or "",
                    )
            except Exception as exc:
                print(f"[econ_edicts] spread {did} skipped: {exc}")
        return did
    except Exception as exc:
        print(f"[econ_edicts] deed {spec.get('deed_kind')} skipped: {exc}")
        return None


def flush_pending_deeds(conn, econ_st: dict = None, fin_state: dict = None, descriptors=None) -> list:
    """Record any deeds queued during in-memory `_run_month` AI calls."""
    items = []
    if isinstance(econ_st, dict):
        q = econ_st.pop("deed_queue", None)
        if isinstance(q, list):
            items.extend(q)
    if isinstance(fin_state, dict):
        q = fin_state.pop("econ_deed_queue", None)
        if isinstance(q, list):
            items.extend(q)
    if isinstance(descriptors, list):
        for d in descriptors:
            if isinstance(d, dict) and d.get("kind") == "deed":
                items.append(d)
    recorded = []
    seen = set()
    for spec in items:
        if not isinstance(spec, dict):
            continue
        key = spec.get("deed_id") or (
            spec.get("deed_kind"),
            spec.get("actor_id"),
            spec.get("county_id"),
            spec.get("minute"),
        )
        if key in seen:
            continue
        seen.add(key)
        did = _execute_deed_spec(conn, spec)
        if did:
            recorded.append(did)
    return recorded


def lapse_wrecks(conn, econ_st: dict, day_ord: int = None) -> list:
    """Lapse any open wreck older than WRECK_LAPSE_DAYS (30 days) into its
    county store (the shore-folk scavenge it). Returns lapsed wreck ids."""
    if not isinstance(econ_st, dict):
        return []
    if day_ord is None:
        w_ord, _ = econ.world_date(conn) if conn is not None else (0, None)
        day_ord = max(int(w_ord or 0), int(econ_st.get("last_day") or 0))
    wrecks = econ_st.get("wrecks")
    if not isinstance(wrecks, dict):
        return []
    lapsed = []
    for wid in sorted(wrecks):
        w = wrecks.get(wid)
        if not isinstance(w, dict):
            continue
        if w.get("status", "open") != "open":
            continue
        w_day = int(w.get("day") or 0)
        if w_day > 0 and int(day_ord) - w_day > WRECK_LAPSE_DAYS:
            cid = str(w.get("county") or "")
            if cid:
                for g, u in sorted((w.get("goods") or {}).items()):
                    if g in ec.GOODS and u and float(u) > 0:
                        econ.give(econ_st, cid, g, float(u))
            w["status"] = "lapsed"
            lapsed.append(wid)
    return lapsed


def _resolve_port_county(conn, econ_st: dict, bound_for: str, fallback_cid: str) -> str:
    target = str(bound_for or "").strip()
    if not target:
        return fallback_cid
    counties = (econ_st or {}).get("counties") or {}
    if target in counties:
        return target
    if conn is not None:
        try:
            from db import sea_lanes
            ports = sea_lanes.ports(conn) or {}
            if target in ports and ports[target].get("county"):
                return str(ports[target]["county"])
        except Exception:
            pass
        try:
            from db import merchant_travel
            ht = merchant_travel.hop_table(conn) or {}
            sc = (ht.get("settlement_county") or {}).get(target)
            if sc:
                return str(sc)
        except Exception:
            pass
        try:
            row = _one(
                conn,
                "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->"
                "(s:LocationNode {id: $s}) RETURN c.id ORDER BY c.id LIMIT 1",
                {"s": target},
            )
            if row and row[0]:
                return str(row[0])
        except Exception:
            pass
    return fallback_cid


def _recompute_band(econ_st: dict, cid: str, d: datetime.date, day_ord: int, conn=None):
    c = econ.county(econ_st, cid)
    people_total, _arms, _sea = econ._county_meta(econ_st, cid)
    if people_total <= 0:
        return
    from db import econ_step
    new_band = ec.food_band(c.get("stock") or {}, people_total, d, econ_step.garden_land(conn, cid))
    if new_band != c.get("band"):
        c["band"] = new_band
        c["band_since"] = int(day_ord)


def _lord_barn_food_pd(conn, fe, econ_st: dict, pid: str, title_id: str, cid: str = "") -> int:
    """Available food person-days in the lord's barn for `cid` (pure read)."""
    if not isinstance(econ_st, dict):
        return 0
    fe = _fe(fe)
    _actor_id, _top_tid, top_tier, seat_fort = _resolve_lord_and_seat(
        conn, fe, pid, title_id, county_id=cid
    )
    c_forts = _county_forts_map(conn)
    fort_id = seat_fort or c_forts.get(cid, "")
    barns = econ_st.get("barns") or {}
    best_pd = 0
    if fort_id:
        if fort_id in barns:
            best_pd = econ.barn_food_pd(econ_st, fort_id)
        else:
            tier_n = fm.HOUSEHOLD_TIER.get(top_tier or "Count", 2)
            lval = -1
            if conn is not None:
                try:
                    row = _one(
                        conn,
                        "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.larder, -1) ORDER BY l.id LIMIT 1",
                        {"id": fort_id},
                    )
                    if row and row[0] is not None:
                        lval = int(row[0])
                except Exception:
                    lval = -1
            if lval >= 0:
                best_pd = lval
            else:
                best_pd = int(fm.LARDER_SEED_BASE + fm.LARDER_SEED_PER_TIER * int(tier_n))
    if best_pd < 25:
        for alt_fort in (
            fe._seat_fort(conn, title_id) if (conn is not None and title_id) else "",
            c_forts.get(cid, ""),
        ):
            if alt_fort and alt_fort in barns:
                best_pd = max(best_pd, econ.barn_food_pd(econ_st, alt_fort))
    return int(best_pd)


def choice_status(
    conn,
    fe,
    pid: str,
    title_id: str,
    motion: dict,
    econ_st: dict = None,
    day_ord: int = None,
) -> tuple:
    """Return `(enabled: bool, why_not: str)` for a multi-motion fiscal choice."""
    raw_kind = str((motion or {}).get("kind") or "").strip()
    kind = raw_kind if raw_kind.startswith("econ_") else (f"econ_{raw_kind}" if raw_kind else "")
    args = dict((motion or {}).get("args") or {})
    if econ_st is None and conn is not None:
        try:
            econ_st = econ.load(conn)
        except Exception:
            econ_st = {}
    if day_ord is None:
        w_ord, _ = econ.world_date(conn) if conn is not None else (0, None)
        day_ord = max(int(w_ord or 0), int((econ_st or {}).get("last_day") or 0))
    if kind in ("econ_forbid_export", "econ_assize", "econ_remit"):
        cid = str(args.get("county_id") or "")
        edict_name = kind[len("econ_"):]
        if cid and isinstance(econ_st, dict) and econ.edict_active(econ_st, cid, edict_name, day_ord):
            cname = _county_name(conn, cid)
            return False, f"That order already stands in {cname}."
        return True, ""
    if kind == "econ_open_barn":
        cid = str(args.get("county_id") or "")
        if _lord_barn_food_pd(conn, fe, econ_st, pid, title_id, cid) < 25:
            return False, "The barn holds no food to spare."
        return True, ""
    return True, ""


def _county_spare_food(econ_st: dict, cid: str, d: datetime.date) -> tuple:
    """Return `(good, spare_u, surplus_pd, tot_pd, grain_u, o_band)` for `cid`
    above its own Enough need (`r >= 1.0` in `ec.food_band` against
    `ec.weeks_to_harvest(d)`). When `cid` has no surplus above Enough, returns
    `("", 0.0, 0.0, tot_pd, grain_u, o_band)`."""
    o_rec = econ.county(econ_st, cid)
    o_stock = o_rec.get("stock") or {}
    o_people, _o_arms, _o_sea = econ._county_meta(econ_st, cid)
    tot_pd = int(econ.food_pd(o_stock))
    grain_u = float(o_stock.get("grain_sack", 0.0) or 0.0)
    o_band = econ.band_of(econ_st, cid)
    if o_band in (ec.BAND_DEARTH, ec.BAND_FAMINE):
        return ("", 0.0, 0.0, tot_pd, grain_u, o_band)

    exact_pd = 0.0
    for g, u in o_stock.items():
        if g in ec.GOODS and ec.GOODS[g][2] > 0 and u and float(u) > 0.0:
            exact_pd += float(u) * float(ec.GOODS[g][2])

    if o_people > 0:
        need_wk = ec.weekly_food_need(o_people)
        w_to_h = max(1.0, ec.weeks_to_harvest(d))
        enough_pd = float(math.ceil(need_wk * w_to_h - 1e-9))
    else:
        need_wk = 0.0
        enough_pd = 0.0

    surplus_pd = exact_pd - enough_pd
    if surplus_pd <= 0.0 and o_band == ec.BAND_PLENTY:
        # When a county is explicitly marked Plenty on a far-from-harvest date
        # whose seeded harvest_mult left stock below need_wk * w_to_h, keep at
        # least its 8-week target food reserve (8 * need_wk).
        surplus_pd = exact_pd - (8.0 * need_wk)
    if surplus_pd <= 0.0:
        return ("", 0.0, 0.0, tot_pd, grain_u, o_band)

    good = "grain_sack"
    if float(o_stock.get(good, 0.0) or 0.0) <= 0.0:
        good = ""
        for fg in reversed(ec.EAT_ORDER):
            if float(o_stock.get(fg, 0.0) or 0.0) > 0.0:
                good = fg
                break
    if not good:
        return ("", 0.0, 0.0, tot_pd, grain_u, o_band)

    fpd = float(max(1, ec.good_food_pd(good)))
    avail_u = float(o_stock.get(good, 0.0) or 0.0)
    spare_u = min(avail_u, math.floor((surplus_pd / fpd) * 100.0) / 100.0)
    if spare_u <= 0.0:
        return ("", 0.0, 0.0, tot_pd, grain_u, o_band)
    return (good, spare_u, surplus_pd, tot_pd, grain_u, o_band)


def apply(
    conn,
    fe,
    pid,
    title_id,
    motion,
    by="decree",
    econ_st=None,
    fin_state=None,
    gold_delta=None,
) -> dict:
    """Carry out an economy edict or wreck decision.

    When `econ_st` and `fin_state` are None, loads and saves them (and records
    deeds immediately). When either is given (the in-memory AI path inside
    `_run_month`), mutates the given dicts in memory without loading or saving
    and queues any deed for after-commit.
    """
    fe = _fe(fe)
    in_memory = (econ_st is not None) or (fin_state is not None)
    own_econ = econ_st is None
    own_fin = fin_state is None

    w_ord, w_date = econ.world_date(conn) if conn is not None else (0, datetime.date(1066, 1, 1))
    if own_econ:
        econ_st = econ.load(conn)
        if not econ_st.get("counties"):
            econ.ensure_seeded(conn, econ_st, today_ord=w_ord, d=w_date)
    if own_fin:
        fin_state = fe._load_state(conn) if conn is not None else {}

    day_ord = max(int(w_ord or 0), int((econ_st or {}).get("last_day") or 0))
    d = datetime.date.fromordinal(day_ord) if day_ord > 0 else w_date

    raw_kind = str((motion or {}).get("kind") or "").strip()
    kind = raw_kind if raw_kind.startswith("econ_") else (f"econ_{raw_kind}" if raw_kind else "")
    args = dict((motion or {}).get("args") or {})

    if kind not in ECON_MOTION_KINDS:
        return {"ok": False, "reason": "no_such_motion"}

    fin_dirty = False
    res = {"ok": False, "reason": "failed"}

    # ------------------------------------------------------------------
    # 1. Open the lord's barn
    # ------------------------------------------------------------------
    if kind == "econ_open_barn":
        cid = str(args.get("county_id") or "")
        actor_id, top_tid, top_tier, seat_fort = _resolve_lord_and_seat(
            conn, fe, pid, title_id, county_id=cid
        )
        if not cid:
            return {"ok": False, "reason": "missing_county"}
        c_rec = econ.county(econ_st, cid)
        people_total, _arms, _sea = econ._county_meta(econ_st, cid)
        from db import econ_step as _estep_gl
        band_before = econ.band_of(econ_st, cid)
        calc_band = (
            ec.food_band(c_rec.get("stock") or {}, people_total, d, _estep_gl.garden_land(conn, cid))
            if people_total > 0 else band_before
        )
        in_dearth = (
            band_before in (ec.BAND_DEARTH, ec.BAND_FAMINE)
            or calc_band in (ec.BAND_DEARTH, ec.BAND_FAMINE)
        )

        c_forts = _county_forts_map(conn)
        fort_id = seat_fort or c_forts.get(cid, "")
        _ensure_barn_ready(conn, fe, econ_st, fort_id, top_tier, in_memory)
        if econ.barn_food_pd(econ_st, fort_id) < 25:
            for alt_fort in (
                fe._seat_fort(conn, title_id) if (conn is not None and title_id) else "",
                c_forts.get(cid, ""),
            ):
                if alt_fort and econ.barn_food_pd(econ_st, alt_fort) >= 25:
                    fort_id = alt_fort
                    break
        if econ.barn_food_pd(econ_st, fort_id) < 25:
            return {"ok": False, "reason": "The barn holds no food to spare."}

        want_pd = OPEN_BARN_WEEKS * ec.weekly_food_need(people_total)
        rem_pd = float(want_pd)
        moved_pd = 0.0
        moved_units = {}
        for g in ec.EAT_ORDER:
            if rem_pd <= 0.0:
                break
            fpd = float(ec.good_food_pd(g))
            if fpd <= 0.0:
                continue
            b_stock = (econ_st.get("barns") or {}).get(fort_id) or {}
            have_u = float(b_stock.get(g, 0.0) or 0.0)
            if have_u <= 0.0:
                continue
            want_u = round(rem_pd / fpd, 2)
            if want_u <= 0.0:
                want_u = 0.01
            took_u = econ.barn_take(econ_st, fort_id, g, min(have_u, want_u))
            if took_u > 0.0:
                econ.give(econ_st, cid, g, took_u)
                moved_units[g] = round(moved_units.get(g, 0.0) + took_u, 2)
                got_pd = took_u * fpd
                moved_pd += got_pd
                rem_pd = max(0.0, rem_pd - got_pd)

        if moved_pd <= 0.0:
            return {"ok": False, "reason": "The barn holds no food to spare."}

        _recompute_band(econ_st, cid, d, day_ord, conn=conn)
        marks = econ_st.setdefault("deed_marks", {})
        if actor_id:
            marks[f"open_barn|{actor_id}"] = int(day_ord)
            marks[f"open_barn:{actor_id}"] = int(day_ord)
            marks[f"open_barn|{actor_id}|{cid}"] = int(day_ord)
        if top_tid:
            marks[f"open_barn|{top_tid}"] = int(day_ord)
            marks[f"open_barn:{top_tid}"] = int(day_ord)
        marks[f"open_barn|{cid}"] = int(day_ord)
        marks[f"open_barn:{cid}"] = int(day_ord)

        if not in_memory and conn is not None and fort_id:
            econ.sync_larder(conn, econ_st, fort_id)

        deed_out = None
        if in_dearth and actor_id:
            deed_out = _record_or_queue_deed(
                conn,
                "open_granary",
                actor_id,
                cid,
                fort_id,
                day_ord,
                in_memory,
                econ_st,
                fin_state,
                spread=True,
            )

        cname = _county_name(conn, cid)
        res = {
            "ok": True,
            "kind": kind,
            "county_id": cid,
            "fort_id": fort_id,
            "moved_pd": int(round(moved_pd)),
            "moved": moved_units,
            "lines": [f"You open your barns to the hungry of {cname}."],
        }
        if isinstance(deed_out, str):
            res["deed_id"] = deed_out
        elif isinstance(deed_out, dict):
            res["deeds"] = [deed_out]
            res["descriptors"] = [deed_out]

    # ------------------------------------------------------------------
    # 2. Buy grain (up to 4 weeks of need within 3 hops + 28d edict)
    # ------------------------------------------------------------------
    elif kind == "econ_buy_grain":
        cid = str(args.get("county_id") or "")
        if not cid:
            return {"ok": False, "reason": "missing_county"}
        actor_id, top_tid, _top_tier, _seat_fort = _resolve_lord_and_seat(
            conn, fe, pid, title_id, county_id=cid
        )
        payer_tid = str(title_id or top_tid or "")
        people_total, _arms, _sea = econ._county_meta(econ_st, cid)
        want_pd = BUY_GRAIN_WEEKS * ec.weekly_food_need(people_total)

        hops_from = {}
        if conn is not None:
            try:
                from db import merchant_travel
                ht = merchant_travel.hop_table(conn) or {}
                all_hops = ht.get("hops") or {}
                hops_from = dict(all_hops.get(cid) or {})
            except Exception:
                hops_from = {}

        has_3hop_topology = any(
            other != cid and h is not None and 1 <= int(h) <= BUY_GRAIN_HOPS_MAX
            for other, h in hops_from.items()
        )

        candidates = []
        counties_dict = econ_st.get("counties") or {}
        if has_3hop_topology:
            for other_cid in sorted(counties_dict):
                if other_cid == cid:
                    continue
                if econ.edict_active(econ_st, other_cid, "forbid_export", day_ord):
                    continue
                h_dist = hops_from.get(other_cid)
                if h_dist is None or int(h_dist) > BUY_GRAIN_HOPS_MAX or int(h_dist) < 1:
                    continue
                good_c, spare_u_c, _surp_c, tot_pd, grain_u, o_band = _county_spare_food(
                    econ_st, other_cid, d
                )
                if not good_c or spare_u_c <= 0.0:
                    continue
                candidates.append((
                    -(1 if o_band not in (ec.BAND_DEARTH, ec.BAND_FAMINE) else 0),
                    -_BAND_RANK.get(o_band, 0),
                    -tot_pd,
                    -grain_u,
                    int(h_dist),
                    other_cid,
                    good_c,
                    spare_u_c,
                ))
        else:
            # Fallback ONLY when the road hop table is empty or has no <=3-hop
            # road topology from `cid` (an unseeded or disconnected county).
            for other_cid in sorted(counties_dict):
                if other_cid == cid:
                    continue
                if econ.edict_active(econ_st, other_cid, "forbid_export", day_ord):
                    continue
                good_c, spare_u_c, _surp_c, tot_pd, grain_u, o_band = _county_spare_food(
                    econ_st, other_cid, d
                )
                if not good_c or spare_u_c <= 0.0:
                    continue
                candidates.append((
                    -(1 if o_band not in (ec.BAND_DEARTH, ec.BAND_FAMINE) else 0),
                    -_BAND_RANK.get(o_band, 0),
                    -tot_pd,
                    -grain_u,
                    99,
                    other_cid,
                    good_c,
                    spare_u_c,
                ))

        if not candidates:
            return {"ok": False, "reason": "No neighbouring county has grain to spare."}

        candidates.sort()
        _nf, _br, _tot, _gr, _hd, src_cid, good, spare_u = candidates[0]

        fpd = float(max(1, ec.good_food_pd(good)))
        want_u = min(spare_u, round(want_pd / fpd, 2))
        u_price = econ.price_d(econ_st, src_cid, good)
        unit_cost = float(u_price) * BUY_GRAIN_CARRIAGE_MULT

        # Resolve payer title & available coin
        avail_gold = 0
        chosen_payer = payer_tid
        if conn is not None:
            for cand_tid in ([payer_tid] if payer_tid else []) + (
                [top_tid] if top_tid and top_tid != payer_tid else []
            ):
                row = _one(
                    conn,
                    "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                    {"t": cand_tid},
                )
                g_val = int(row[0] or 0) if row else 0
                if isinstance(gold_delta, dict):
                    g_val += int(gold_delta.get(cand_tid, 0))
                if g_val > avail_gold:
                    avail_gold = g_val
                    chosen_payer = cand_tid

        # Economy round 2 R5: the steward HAGGLES what the lord pays an OUTSIDE seller (cogs.HAGGLE's idea):
        # x (1 - HAGGLE * eff/20). Only where the seller county is not the payer's own (a price his own
        # folk would take is a transfer from them, not a saving), and no steward = eff 0 = base price.
        haggle_mult = 1.0
        if conn is not None and chosen_payer:
            try:
                from db import tolls as _tl, ruler_ai as _ra
                _st_h = _tl.county_title(conn, src_cid)
                _own_h = bool(_st_h) and (_st_h == chosen_payer or bool(_rows(
                    conn, "MATCH (c:Character {id: $a})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id",
                    {"a": actor_id, "t": _st_h}) if actor_id else False))
                if not _own_h:
                    # the best steward among the titles that could pay (0 before the first monthly snapshot:
                    # accepted - no steward on record = the base price, never a guess)
                    _eff_h = max([float(_ra._steward_eff(fin_state, x) or 0)
                                  for x in {chosen_payer, payer_tid, top_tid} if x] or [0.0])
                    haggle_mult = 1.0 - HAGGLE_BUY * _eff_h / 20.0
                    unit_cost *= haggle_mult
            except Exception as exc:
                print(f"[econ_edicts] grain haggle skipped: {exc}")
        full_cost = max(1, int(round(want_u * unit_cost)))
        if avail_gold < full_cost and unit_cost > 0:
            afford_u = math.floor((max(0, avail_gold) / unit_cost) * 100.0) / 100.0
            want_u = min(want_u, afford_u)

        if want_u <= 0.0 or avail_gold <= 0:
            return {"ok": False, "reason": "The chest holds too little coin to buy grain."}

        cost_d = max(1, int(round(want_u * unit_cost)))
        if cost_d > avail_gold:
            cost_d = avail_gold

        cname = _county_name(conn, cid)
        # Who is paid (user 10-25: no coin burnt), as castellans._buy_relief does it. The lord's chest
        # buys (his decree; the grain is his gift to the hungry county's store). The GRAIN comes out of
        # the selling county's store, which is its FOLK's (v2.19 B: the market belongs to its folk): they
        # are paid its price less the market dues, which go to the selling county's Count title; the
        # carriage on top (BUY_GRAIN_CARRIAGE_MULT) goes to the carters, the same folk. A county with no
        # title seated takes no dues. A lord who holds the selling title himself (a multi-county lord
        # buying of his own county, not only of the very title that pays) keeps the dues: they are his
        # own, so his chest pays only the rest. (No transfer key: the player's decree is not replayed,
        # and a keyed repeat the same day paid nothing.)
        from db import tolls
        seller_tid = tolls.county_title(conn, src_cid) if conn is not None else None
        own_seller = bool(seller_tid) and seller_tid == chosen_payer
        if seller_tid and not own_seller and actor_id and conn is not None:
            own_seller = bool(_rows(conn, "MATCH (c:Character {id: $a})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                                          "RETURN t.id", {"a": actor_id, "t": seller_tid}))
        grain_d = min(cost_d, max(1, int(round(want_u * max(1.0, float(u_price)) * haggle_mult))))
        carriage_d = cost_d - grain_d
        g_dues = 0
        if seller_tid and conn is not None:
            from db import merchant_travel as _mt
            g_dues = _mt.market_dues(grain_d, _mt.dues_mult(conn, fin_state, seller_tid, src_cid))
        to_title = 0 if own_seller else g_dues                               # the seller county's market dues
        to_folk = cost_d - g_dues                                            # the grain less the dues, and the carriage
        if isinstance(gold_delta, dict) and chosen_payer:
            # the in-memory month: the debit is a gold_delta, the folk's credit rides res["folk_credit"]
            # (finance_engine adds it to the county's folk_d after the commit)
            pay_out = to_title + to_folk
            gold_delta[chosen_payer] = int(gold_delta.get(chosen_payer, 0)) - pay_out
            paid = pay_out
            if to_title:
                gold_delta[seller_tid] = int(gold_delta.get(seller_tid, 0)) + to_title
            folk_credit = {src_cid: to_folk} if to_folk > 0 else {}
        else:
            from db import purse
            paid = 0
            folk_credit = {}
            if to_folk > 0:
                # the selling county's folk first, all or nothing: no dues are struck for grain unsold
                paid = purse.transfer(
                    conn,
                    ("title", chosen_payer),
                    ("folk", src_cid),
                    to_folk,
                    f"Grain bought for {cname}, and the carters' hire",
                    day_ord=day_ord,
                    econ_st=econ_st,
                )
                if paid < to_folk:
                    return {"ok": False, "reason": "The chest holds too little coin to buy grain."}
            if to_title:
                paid += purse.transfer(
                    conn,
                    ("title", chosen_payer),
                    ("title", seller_tid),
                    to_title,
                    f"Market dues: grain bought for {cname}",
                    partial=True,
                    day_ord=day_ord,
                )
        if paid <= 0:
            return {"ok": False, "reason": "The chest holds too little coin to buy grain."}

        took_u = econ.take(econ_st, src_cid, good, want_u)
        econ.give(econ_st, cid, good, took_u)
        _recompute_band(econ_st, src_cid, d, day_ord, conn=conn)
        _recompute_band(econ_st, cid, d, day_ord, conn=conn)
        until = econ.set_edict(econ_st, cid, "buy_grain", day_ord + EDICT_DAYS["buy_grain"])
        src_name = _county_name(conn, src_cid)
        res = {
            "ok": True,
            "kind": kind,
            "county_id": cid,
            "from_county": src_cid,
            "good": good,
            "units": took_u,
            "cost_d": paid,
            "until_day": until,
            "lines": [f"Your reeves buy {good.replace('_', ' ')} from {src_name} for {cname}."],
        }
        if folk_credit:
            res["folk_credit"] = folk_credit     # the in-memory month: {county: pence} for the caller to add to folk_d

    # ------------------------------------------------------------------
    # 3. Forbid export (56 days)
    # ------------------------------------------------------------------
    elif kind == "econ_forbid_export":
        cid = str(args.get("county_id") or "")
        if not cid:
            return {"ok": False, "reason": "missing_county"}
        cname = _county_name(conn, cid)
        if econ.edict_active(econ_st, cid, "forbid_export", day_ord):
            return {"ok": False, "reason": f"That order already stands in {cname}."}
        until = econ.set_edict(econ_st, cid, "forbid_export", day_ord + EDICT_DAYS["forbid_export"])
        res = {
            "ok": True,
            "kind": kind,
            "county_id": cid,
            "until_day": until,
            "lines": [f"You forbid the carrying of grain out of {cname} for eight weeks."],
        }

    # ------------------------------------------------------------------
    # 4. Assize of bread (56 days)
    # ------------------------------------------------------------------
    elif kind == "econ_assize":
        cid = str(args.get("county_id") or "")
        if not cid:
            return {"ok": False, "reason": "missing_county"}
        cname = _county_name(conn, cid)
        if econ.edict_active(econ_st, cid, "assize", day_ord):
            return {"ok": False, "reason": f"That order already stands in {cname}."}
        until = econ.set_edict(econ_st, cid, "assize", day_ord + EDICT_DAYS["assize"])
        res = {
            "ok": True,
            "kind": kind,
            "county_id": cid,
            "until_day": until,
            "lines": [f"You set the assize of bread in {cname} for eight weeks."],
        }

    # ------------------------------------------------------------------
    # 5. Remit the render (90 days, unrest -3)
    # ------------------------------------------------------------------
    elif kind == "econ_remit":
        cid = str(args.get("county_id") or "")
        if not cid:
            return {"ok": False, "reason": "missing_county"}
        cname = _county_name(conn, cid)
        if econ.edict_active(econ_st, cid, "remit", day_ord):
            return {"ok": False, "reason": f"That order already stands in {cname}."}
        until = econ.set_edict(econ_st, cid, "remit", day_ord + EDICT_DAYS["remit"])
        ctitle = ""
        if conn is not None:
            try:
                from db import manpower
                ctitle = manpower.title_of_county(conn, cid) or ""
            except Exception:
                ctitle = ""
        if isinstance(fin_state, dict):
            unrest = fin_state.setdefault("unrest", {})
            keys_to_adjust = set()
            if ctitle:
                keys_to_adjust.add(ctitle)
            if title_id and (title_id in unrest or not ctitle):
                keys_to_adjust.add(str(title_id))
            if cid in unrest:
                keys_to_adjust.add(cid)
            for ukey in sorted(keys_to_adjust):
                cur_u = int(unrest.get(ukey) or 0)
                unrest[ukey] = max(0, min(100, cur_u + REMIT_UNREST_DELTA))
            fin_dirty = True
        res = {
            "ok": True,
            "kind": kind,
            "county_id": cid,
            "until_day": until,
            "unrest_delta": REMIT_UNREST_DELTA,
            "lines": [f"You remit the in-kind render of {cname} for the season."],
        }

    # ------------------------------------------------------------------
    # 6 & 7. Right of wreck: claim_wreck / return_wreck
    # ------------------------------------------------------------------
    elif kind in ("econ_claim_wreck", "econ_return_wreck"):
        wid = str(args.get("wreck_id") or "")
        if not wid:
            return {"ok": False, "reason": "missing_wreck"}
        wrecks = econ_st.get("wrecks") if isinstance(econ_st, dict) else None
        w = wrecks.get(wid) if isinstance(wrecks, dict) else None
        if not isinstance(w, dict):
            return {"ok": False, "reason": "There is no such wreck."}
        w_day = int(w.get("day") or 0)
        if w.get("status", "open") == "open" and w_day > 0 and day_ord - w_day > WRECK_LAPSE_DAYS:
            lapse_wrecks(conn, econ_st, day_ord=day_ord)
            if own_econ and conn is not None:
                econ.save(conn, econ_st)
            return {"ok": False, "reason": "The wreck has already been scavenged by the shore-folk."}
        if w.get("status", "open") != "open":
            return {"ok": False, "reason": "That wreck has already been dealt with."}

        cid = str(w.get("county") or "")
        actor_id, _top_tid, top_tier, seat_fort = _resolve_lord_and_seat(
            conn, fe, pid, title_id or w.get("owner_title") or "", county_id=cid
        )
        c_forts = _county_forts_map(conn)
        fort_id = seat_fort or c_forts.get(cid, "")
        goods = w.get("goods") or {}
        cname = _county_name(conn, cid)

        if kind == "econ_claim_wreck":
            if fort_id:
                _ensure_barn_ready(conn, fe, econ_st, fort_id, top_tier, in_memory)
            for g, u in sorted(goods.items()):
                if g not in ec.GOODS or not u or float(u) <= 0.0:
                    continue
                if ec.is_food(g) and fort_id:
                    econ.barn_give(econ_st, fort_id, g, float(u))
                elif cid:
                    econ.give(econ_st, cid, g, float(u))
            w["status"] = "claimed"
            if not in_memory and conn is not None and fort_id:
                econ.sync_larder(conn, econ_st, fort_id)
            deed_out = _record_or_queue_deed(
                conn,
                "claim_wreck",
                actor_id,
                cid,
                fort_id,
                day_ord,
                in_memory,
                econ_st,
                fin_state,
                deed_id=f"deed_claim_wreck_{actor_id}_{wid}",
                spread=True,
            )
            res = {
                "ok": True,
                "kind": kind,
                "wreck_id": wid,
                "county_id": cid,
                "status": "claimed",
                "lines": [f"You claim the wrecked ship's cargo on the coast of {cname}."],
            }
        else:
            dst_cid = _resolve_port_county(conn, econ_st, w.get("bound_for") or "", cid)
            if dst_cid:
                for g, u in sorted(goods.items()):
                    if g in ec.GOODS and u and float(u) > 0.0:
                        econ.give(econ_st, dst_cid, g, float(u))
            w["status"] = "returned"
            deed_out = _record_or_queue_deed(
                conn,
                "return_wreck",
                actor_id,
                cid,
                fort_id,
                day_ord,
                in_memory,
                econ_st,
                fin_state,
                deed_id=f"deed_return_wreck_{actor_id}_{wid}",
                spread=True,
            )
            res = {
                "ok": True,
                "kind": kind,
                "wreck_id": wid,
                "county_id": cid,
                "dst_county_id": dst_cid,
                "status": "returned",
                "lines": [f"You restore the wrecked ship's cargo on the coast of {cname}."],
            }

        if isinstance(deed_out, str):
            res["deed_id"] = deed_out
        elif isinstance(deed_out, dict):
            res["deeds"] = [deed_out]
            res["descriptors"] = [deed_out]

    if res.get("ok"):
        if own_econ and conn is not None:
            econ.save(conn, econ_st)
        if own_fin and fin_dirty and conn is not None:
            fe._save_state(conn, fin_state)
    return res


def month_check(conn, econ_st: dict, fin_state: dict, d) -> dict:
    """Monthly check (post-commit):
      1. Flush any queued AI deeds from in-memory `apply`.
      2. Lapse open wrecks older than 30 days into their county store.
      3. Record `hoard_in_dearth` for any lord whose barn holds > 12 weeks of
         his household's need while a held county has been in Dearth/Famine
         >= 4 weeks (28 days) and no `open_barn` in 60 days; once per 180 days
         per lord (`deed_marks`), spread to that county's people via
         `life_deeds.know`.
    """
    if hasattr(d, "date"):
        d = d.date()
    if not isinstance(d, datetime.date):
        _, d = econ.world_date(conn) if conn is not None else (0, datetime.date(1066, 1, 1))
    d_ord = d.toordinal()

    own_econ = econ_st is None
    if own_econ and conn is not None:
        econ_st = econ.load(conn)
    if not isinstance(econ_st, dict):
        return {"hoard_deeds": [], "lapsed_wrecks": [], "flushed_deeds": []}

    flushed = flush_pending_deeds(conn, econ_st=econ_st, fin_state=fin_state)
    lapsed = lapse_wrecks(conn, econ_st, day_ord=d_ord)

    fe = _fe()
    c_forts = _county_forts_map(conn)
    by_holder = {}
    if conn is not None:
        for hid, tid, ttier, cap_id, cap_type in _rows(
            conn,
            "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE coalesce(h.is_dead, false) = false "
            "OPTIONAL MATCH (t)-[:CAPITAL_LOCATION]->(cap:LocationNode) "
            "RETURN h.id, t.id, t.tier, cap.id, cap.type ORDER BY h.id, t.id",
        ):
            if not hid or not tid:
                continue
            by_holder.setdefault(str(hid), []).append({
                "id": str(tid),
                "tier": str(ttier or "Count"),
                "cap_id": str(cap_id or "") if cap_type == "County" or str(ttier or "Count") == "Count" else "",
            })

    marks = econ_st.setdefault("deed_marks", {})
    hoard_deeds = []
    minute = int(d_ord) * 1440 + 720

    for lord_cid in sorted(by_holder):
        held = by_holder[lord_cid]
        top = max(held, key=lambda t: (_TIER_ORDER.get(t["tier"], 0), t["id"]))
        top_tid = top["id"]
        tier_n = fm.HOUSEHOLD_TIER.get(top["tier"], 2)
        _wages, heads = fe._wage_quota(tier_n)
        need_12w_pd = HOARD_BARN_WEEKS * float(heads) * (float(fm.EAT_DAYS_PER_HEAD_M) / 4.0)

        held_counties = sorted({t["cap_id"] for t in held if t["tier"] == "Count" and t.get("cap_id")})
        if not held_counties:
            continue

        # Check 180-day per-lord cooldown
        last_hoard = max(
            int(marks.get(f"hoard_in_dearth|{lord_cid}") or -999999),
            int(marks.get(f"hoard_in_dearth:{lord_cid}") or -999999),
            int(marks.get(f"hoard:{lord_cid}") or -999999),
            int(marks.get(str(lord_cid)) or -999999),
        )
        if last_hoard > 0 and d_ord - last_hoard < HOARD_COOLDOWN_D:
            continue

        # Resolve the lord's barn and its food person-days
        seat_fort = ""
        if top["tier"] == "Count" and top.get("cap_id") in c_forts:
            seat_fort = c_forts[top["cap_id"]]
        elif conn is not None:
            seat_fort = fe._seat_fort(conn, top_tid) or ""
        barn_pd = econ.barn_food_pd(econ_st, seat_fort) if seat_fort else 0
        if barn_pd <= need_12w_pd:
            # Also check any held county's fort in case a test stocked that fort directly
            for hc in held_counties:
                af = c_forts.get(hc, "")
                if af and econ.barn_food_pd(econ_st, af) > barn_pd:
                    seat_fort = af
                    barn_pd = econ.barn_food_pd(econ_st, af)
        if barn_pd <= need_12w_pd:
            continue

        # Check if open_barn was used in the last 60 days by this lord
        last_open_lord = max(
            int(marks.get(f"open_barn|{lord_cid}") or -999999),
            int(marks.get(f"open_barn:{lord_cid}") or -999999),
            int(marks.get(f"open_barn|{top_tid}") or -999999),
            int(marks.get(f"open_barn:{top_tid}") or -999999),
        )
        if last_open_lord > 0 and d_ord - last_open_lord <= HOARD_OPEN_BARN_WINDOW_D:
            continue

        # Find a held county in Dearth/Famine for >= 4 weeks (28 days) with no open_barn in 60d
        starving_cid = ""
        for hc in held_counties:
            c_rec = (econ_st.get("counties") or {}).get(hc)
            if not isinstance(c_rec, dict):
                continue
            band = econ.band_of(econ_st, hc)
            if band not in (ec.BAND_DEARTH, ec.BAND_FAMINE):
                continue
            since = int(c_rec.get("band_since") or 0)
            if d_ord - since < HOARD_DEARTH_DAYS:
                continue
            last_open_c = max(
                int(marks.get(f"open_barn|{lord_cid}|{hc}") or -999999),
                int(marks.get(f"open_barn|{hc}") or -999999),
                int(marks.get(f"open_barn:{hc}") or -999999),
            )
            if last_open_c > 0 and d_ord - last_open_c <= HOARD_OPEN_BARN_WINDOW_D:
                continue
            starving_cid = hc
            break

        if not starving_cid:
            continue

        marks[f"hoard_in_dearth|{lord_cid}"] = int(d_ord)
        marks[f"hoard_in_dearth:{lord_cid}"] = int(d_ord)
        marks[f"hoard:{lord_cid}"] = int(d_ord)
        marks[str(lord_cid)] = int(d_ord)
        did = _execute_deed_spec(
            conn,
            {
                "deed_kind": "hoard_in_dearth",
                "actor_id": lord_cid,
                "county_id": starving_cid,
                "fort_id": seat_fort,
                "minute": minute,
                "deed_id": f"deed_hoard_in_dearth_{lord_cid}_{starving_cid}_{d_ord}",
                "spread": True,
            },
        )
        if did:
            hoard_deeds.append(did)

    if own_econ and conn is not None and (flushed or lapsed or hoard_deeds):
        econ.save(conn, econ_st)

    return {
        "hoard_deeds": hoard_deeds,
        "lapsed_wrecks": lapsed,
        "flushed_deeds": flushed,
    }
