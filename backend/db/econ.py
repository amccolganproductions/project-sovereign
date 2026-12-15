"""Commodities state & store operations (db/econ.py) — the ONE writer for
GameState.econ_state.

Rules:
  * GameState.econ_state is loaded and saved ONLY through load/save here, and
    never inside finance_engine._atomic or any transaction that can roll back.
  * Never write economy state onto a Structure blob (trade_engine rewrites
    whole blobs).
  * Units are floats rounded to 2 decimals when written. A missing key always
    means its default.
"""
from contextlib import contextmanager
import datetime
import json
import threading

from db import econ_catalog as ec
from db import finance_engine as fe
from db import manpower
from db import schema as _schema

ECON_LOCK = threading.RLock()
_ECON_VER = 0
CELLAR_GOODS = ("ale_cask", "wine_cask", "spice_box", "salt_sack", "arms_crate")

# THE COMMONERS' PURSE AND THE CHURCH PURSE (scarcity v2.15 B): each county keeps, in its econ
# record, `folk_d` (the common folk's coin) and `church_d` (the parish fabric), integer pence,
# apart from the lord's TitleNode.gold. purse.FOLK / purse.CHURCH are their endpoints.
FOLK_D_PER_HEAD = 2          # seed: two pence a head of the county - about six weeks of its town
                             # folk's board (measured 10-25 on the probe world: a 760-soul county's
                             # craftsmen and traders pay ~1,060d a month for their food), so a county
                             # opens with a month and more in hand, not a fortune. It is also the
                             # folk's RESERVE a head (v2.19 item 5, folk_reserve): what they keep by
                             # them before they buy at market or spend on comforts and luxuries.
CHURCH_D_PER_HEAD = 0.5      # seed: a quarter of that, the parish chest and the fabric fund
# (v2.19 B: FOLK_WAGE_SHARE and FOLK_RESERVE_WEEKS are gone. The county's stock is its folk's: a
# workshop's value added is theirs and reaches them when its wares SELL - every sale out of the
# stock pays the folk, the Count title taking market dues - so no lord's chest pays a wage on it.)
CHURCH_SPEND_SHARE = 0.10    # of the church purse that goes out each month in alms, wax and
                             # fabric labour - into the county's folk_d, so it never pools
FOLK_POVERTY_UNREST = ((0.75, 3), (0.40, 2), (0.10, 1))   # (share of the month's town board the
                             # folk could not pay for, unrest added): the poverty politics, no clamp
TOWN_POOLS = ("crafts", "trade")   # the jobs that BUY their food: the rest grow it

# In-memory cache of {county_id: (people_total, arms_pool, has_sea)} refreshed
# by load() (from GameState.manpower_state in the same query) and ensure_seeded().
_PEOPLE_CACHE = {}
_HEADS_CACHE = {}   # {county_id: heads (adults + children)} - what the folk purse is reckoned on


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _loads(raw):
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_econ"):
        return
    try:
        _schema.ensure_migrations(conn)
    except Exception:
        pass
    try:
        conn.execute("ALTER TABLE GameState ADD econ_state STRING DEFAULT ''")
    except Exception:
        pass
    conn.__dict__["_sov_ddl_econ"] = True


def _fill_county_defaults(c: dict) -> dict:
    c.setdefault("stock", {})
    c.setdefault("industries", [])
    c.setdefault("harvest_year", 0)
    c.setdefault("band", ec.BAND_ENOUGH)
    c.setdefault("band_since", 0)
    c.setdefault("has_sea", False)
    c.setdefault("price", {})
    c.setdefault("flow", {})
    c.setdefault("xy", None)
    c.setdefault("granary", 0)
    c.setdefault("extra_want", {})
    c.setdefault("ravaged_week", 0)
    return c


def _fill_defaults(st: dict) -> dict:
    if not isinstance(st, dict):
        st = {}
    st.setdefault("v", 1)
    st.setdefault("seeded_day", 0)
    st.setdefault("baked_seeded", 0)
    st.setdefault("last_day", 0)
    st.setdefault("last_week", -1)
    st.setdefault("last_month", "")
    st.setdefault("counties", {})
    st.setdefault("barns", {})
    st.setdefault("merchants", {})
    st.setdefault("succession", {})
    st.setdefault("carts", {})
    st.setdefault("cogs", {})
    st.setdefault("ship_masters", {})
    st.setdefault("edicts", {})
    st.setdefault("wrecks", {})
    st.setdefault("hosts", {})
    st.setdefault("blockade", [])
    st.setdefault("siege_cut", [])
    st.setdefault("siege_forts", [])
    st.setdefault("town_siege_counties", [])
    st.setdefault("cog_log", [])
    st.setdefault("deed_marks", {})
    counties = st.get("counties")
    if isinstance(counties, dict):
        for c in counties.values():
            if isinstance(c, dict):
                _fill_county_defaults(c)
    return st


def _has_xy(c: dict) -> bool:
    xy = c.get("xy") if isinstance(c, dict) else None
    return (
        isinstance(xy, (list, tuple))
        and len(xy) == 2
        and xy[0] is not None
        and xy[1] is not None
    )


def _backfill_county_xy(conn, st: dict) -> bool:
    """Backfill `xy: [x, y]` on any county record in `st['counties']` missing
    it, using ONE query over County LocationNodes."""
    if conn is None or not isinstance(st, dict):
        return False
    counties = st.get("counties")
    if not isinstance(counties, dict) or not counties:
        return False
    if all(_has_xy(c) for c in counties.values() if isinstance(c, dict)):
        return False
    xy_map = {}
    try:
        for cid, cx, cy in _rows(
            conn,
            "MATCH (c:LocationNode) WHERE c.type = 'County' "
            "RETURN c.id, c.x, c.y ORDER BY c.id",
        ):
            xy_map[str(cid)] = [float(cx or 0.0), float(cy or 0.0)]
    except Exception:
        pass
    changed = False
    for cid in sorted(counties):
        c = counties.get(cid)
        if isinstance(c, dict) and not _has_xy(c):
            c["xy"] = xy_map.get(cid, [0.0, 0.0])
            changed = True
    return changed


def _warm_people_from_mp(mp_raw, st: dict):
    mp = _loads(mp_raw)
    mp_counties = mp.get("counties") if isinstance(mp, dict) else None
    if not isinstance(mp_counties, dict):
        return
    st_counties = (st or {}).get("counties") or {}
    for cid, p in mp_counties.items():
        if not isinstance(p, dict):
            continue
        raw_tot = p.get("total")
        # the mouths (F5/S2): adults plus 0.6 per child, as econ_step.week_step reads them
        total = manpower.effective_mouths(p) if raw_tot is not None else 760
        raw_arms = (p.get("jobs") or {}).get("arms")
        arms = int(raw_arms) if raw_arms is not None else 0
        c_rec = st_counties.get(cid) or {}
        if c_rec.get("has_sea") is not None:
            has_sea = bool(c_rec.get("has_sea"))
        else:
            inds = c_rec.get("industries") or []
            has_sea = any(
                isinstance(i, dict) and i.get("kind") == "saltern"
                for i in inds
            )
            old = _PEOPLE_CACHE.get(cid)
            if old is not None:
                has_sea = has_sea or bool(old[2])
        _PEOPLE_CACHE[cid] = (total, arms, has_sea)
        _HEADS_CACHE[cid] = max(0, int(raw_tot)) if raw_tot is not None else 760


def ensure_purses(st: dict) -> bool:
    """Give every county record the folk and church purses it lacks (scarcity v2.15 B): seeded
    once from the county's people (FOLK_D_PER_HEAD / CHURCH_D_PER_HEAD), so an older world gets
    them lazily the first time it loads. A key already present is never touched. True when a
    purse was seeded."""
    changed = False
    counties = (st or {}).get("counties")
    if not isinstance(counties, dict):
        return False
    for cid in sorted(counties):
        c = counties[cid]
        if not isinstance(c, dict):
            continue
        if "folk_d" in c and "church_d" in c:
            continue
        cached = _PEOPLE_CACHE.get(cid)
        people = int(cached[0]) if cached and cached[0] is not None else 760
        if c.get("folk_people") is not None:      # the purse is per HEAD (folk_people), not per mouth
            people = int(c.get("folk_people") or 0)
        elif cid in _HEADS_CACHE:
            people = int(_HEADS_CACHE[cid])
        people = max(0, people)
        if "folk_d" not in c:
            c["folk_d"] = int(people * FOLK_D_PER_HEAD)
            changed = True
        if "church_d" not in c:
            c["church_d"] = int(people * CHURCH_D_PER_HEAD)
            changed = True
    return changed


# ---------------------------------------------------------------------------
# Pass-scoped LIVE STATE registry (perf, 10-27). finance_engine.daily_pass holds the finance state and
# this econ state in memory across a whole catch-up; code inside the loop that calls load() / _load_state()
# gets THAT object (same identity) and its save() is deferred - the pass saves for real at each month
# boundary and at the end. Scoped to the registering THREAD and CONNECTION: API requests served on other
# threads keep reading the database. Always unregistered (finally); nests (the previous entry returns).
# ---------------------------------------------------------------------------
_LIVE: dict = {}


def _live_key(conn):
    return (threading.get_ident(), id(conn))


def live_get(conn, kind):
    """The registered live object of `kind` ('fin' or 'econ') for this thread+connection, else None."""
    ent = _LIVE.get(_live_key(conn)) if _LIVE else None
    return ent.get(kind) if ent else None


class live_scope:
    """Context manager: register `fin` (finance state) and `econ` for this thread+connection."""
    def __init__(self, conn, fin, econ_st):
        self.key = _live_key(conn)
        self.ent = {"fin": fin, "econ": econ_st}
        self.prev = None

    def __enter__(self):
        self.prev = _LIVE.get(self.key)
        _LIVE[self.key] = self.ent
        return self

    def __exit__(self, *exc):
        if self.prev is None:
            _LIVE.pop(self.key, None)
        else:
            _LIVE[self.key] = self.prev
        return False


def load(conn) -> dict:
    """Load GameState.econ_state with all top-level defaults filled."""
    if _LIVE:
        live = live_get(conn, "econ")
        if live is not None:
            return live
    with ECON_LOCK:
        ensure_schema(conn)
        row = _one(conn, "MATCH (g:GameState) RETURN g.econ_state, g.manpower_state")
        raw = (row[0] or "") if row else ""
        mp_raw = (row[1] or "") if row and len(row) > 1 else ""
        parsed = _loads(raw)
        raw_canon = (
            json.dumps(parsed, separators=(",", ":"), sort_keys=True) if raw else None
        )
        st = _fill_defaults(parsed)
        _backfill_county_xy(conn, st)
        _warm_people_from_mp(mp_raw, st)
        ensure_purses(st)
        _topup_baked_stores(st)
        _topup_bootstrap_piles(st)
        conn.__dict__["_sov_econ_raw"] = raw_canon
        conn.__dict__["_sov_econ_ver"] = _ECON_VER
        return st


def save(conn, st: dict) -> None:
    """Save GameState.econ_state outside any transaction; skips the write when
    the serialized JSON is unchanged. Deferred (a no-op) for the pass-scoped live object."""
    if _LIVE and live_get(conn, "econ") is st:
        return
    save_real(conn, st)


def save_real(conn, st: dict) -> None:
    global _ECON_VER
    with ECON_LOCK:
        ensure_schema(conn)
        _fill_defaults(st)
        s = json.dumps(st, separators=(",", ":"), sort_keys=True)
        if (conn.__dict__.get("_sov_econ_raw") == s
                and conn.__dict__.get("_sov_econ_ver") == _ECON_VER):
            return
        conn.execute("MATCH (g:GameState) SET g.econ_state = $s", {"s": s})
        _ECON_VER += 1
        conn.__dict__["_sov_econ_raw"] = s
        conn.__dict__["_sov_econ_ver"] = _ECON_VER


@contextmanager
def mutate(conn):
    """Serialize a short read-modify-write on GameState.econ_state under ECON_LOCK."""
    with ECON_LOCK:
        st = load(conn)
        is_live = bool(_LIVE and live_get(conn, "econ") is st)
        yield st
        if not is_live:
            save_real(conn, st)


def _apply_num_deltas(live_m: dict, disk_m: dict, base_m: dict, drop_zero: bool = False) -> bool:
    changed = False
    for g in set(disk_m) | set(base_m):
        dv, bv = float(disk_m.get(g) or 0.0), float(base_m.get(g) or 0.0)
        if abs(dv - bv) > 1e-6:
            nv = round(max(0.0, float(live_m.get(g) or 0.0) + (dv - bv)), 2)
            if drop_zero and nv <= 0.0:
                live_m.pop(g, None)
            else:
                live_m[g] = nv
            changed = True
    return changed


def _merge_external(live_st: dict, disk_st: dict, base_st: dict) -> None:
    """Three-way merge external HTTP edits (base -> disk) into live_st in place."""
    l_ctys, b_ctys = live_st.setdefault("counties", {}), base_st.get("counties") or {}
    for cid, dc in (disk_st.get("counties") or {}).items():
        if not isinstance(dc, dict):
            continue
        bc, lc = b_ctys.get(cid) or {}, l_ctys.get(cid)
        if lc is None:
            l_ctys[cid] = dc
            continue
        changed = _apply_num_deltas(lc.setdefault("stock", {}), dc.get("stock") or {}, bc.get("stock") or {})
        for pk in ("folk_d", "church_d"):
            if pk in dc and int(dc.get(pk) or 0) != int(bc.get(pk) or 0):
                lc[pk] = max(0, int(lc.get(pk) or 0) + int(dc.get(pk) or 0) - int(bc.get(pk) or 0))
        dew, bew = dc.get("extra_want") or {}, bc.get("extra_want") or {}
        if dew != bew:
            lew = lc.setdefault("extra_want", {})
            for k in set(dew) | set(bew):
                if dew.get(k) != bew.get(k):
                    if k in dew:
                        lew[k] = dew[k]
                    else:
                        lew.pop(k, None)
                    changed = True
        if changed:
            reprice_county(live_st, cid)
    l_barns, b_barns = live_st.setdefault("barns", {}), base_st.get("barns") or {}
    for fid, db in (disk_st.get("barns") or {}).items():
        if isinstance(db, dict) and db != (b_barns.get(fid) or {}):
            _apply_num_deltas(l_barns.setdefault(fid, {}), db, b_barns.get(fid) or {}, drop_zero=True)
    l_ed, b_ed = live_st.setdefault("edicts", {}), base_st.get("edicts") or {}
    for cid, ded in (disk_st.get("edicts") or {}).items():
        if isinstance(ded, dict) and ded != b_ed.get(cid):
            led = l_ed.setdefault(cid, {})
            for ename, until in ded.items():
                led[ename] = max(int(led.get(ename) or 0), int(until or 0))
    for sec in ("deed_marks", "wrecks", "carts", "cogs", "merchants", "supply_carts"):
        dm, bm = disk_st.get(sec), base_st.get(sec) or {}
        if isinstance(dm, dict) and dm != bm:
            lm = live_st.setdefault(sec, {})
            for k in set(dm) | set(bm):
                if dm.get(k) != bm.get(k) and lm.get(k) == bm.get(k):
                    if k in dm:
                        lm[k] = dm[k]
                    else:
                        lm.pop(k, None)
    for lkey in ("siege_cut", "siege_forts", "town_siege_counties"):
        dl, bl = list(disk_st.get(lkey) or ()), list(base_st.get(lkey) or ())
        if dl != bl and list(live_st.get(lkey) or ()) == bl:
            live_st[lkey] = dl


def refresh_if_stale(conn, live_st: dict, ver_box: list) -> bool:
    """Merge any external econ_state saves since `ver_box[0]` into `live_st` under ECON_LOCK."""
    if _ECON_VER == ver_box[0]:
        return False
    with ECON_LOCK:
        if _ECON_VER == ver_box[0]:
            return False
        row = _one(conn, "MATCH (g:GameState) RETURN g.econ_state")
        raw = (row[0] or "") if row else ""
        if raw:
            _merge_external(live_st, _fill_defaults(_loads(raw)), _loads(ver_box[1]) if ver_box[1] else {})
        ver_box[0] = _ECON_VER
        ver_box[1] = raw or ver_box[1]
        return True


def is_siege_cut(st: dict, county_id: str) -> bool:
    """True when `county_id` is cut off by an active siege (inland or coastal)."""
    if not isinstance(st, dict) or not county_id:
        return False
    return str(county_id) in (st.get("siege_cut") or ())


def is_fort_besieged(st: dict, fort_id: str) -> bool:
    """True when `fort_id` is currently under an active siege."""
    if not isinstance(st, dict) or not fort_id:
        return False
    return str(fort_id) in (st.get("siege_forts") or ())


def is_town_besieged(st: dict, county_id: str) -> bool:
    """True when `county_id` is under an active Stage-1 town siege (daily drain replaces weekly eat)."""
    if not isinstance(st, dict) or not county_id:
        return False
    return str(county_id) in (st.get("town_siege_counties") or ())


load_state = load
save_state = save


def world_date(conn) -> tuple:
    """Return (today_ord, today_date) from GameState.current_date."""
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(d, "date"):
        d = d.date()
    elif isinstance(d, str):
        try:
            d = datetime.date.fromisoformat(d[:10])
        except Exception:
            d = datetime.date(1066, 1, 1)
    elif not isinstance(d, datetime.date):
        d = datetime.date(1066, 1, 1)
    return d.toordinal(), d


def county(st: dict, cid: str) -> dict:
    """Return (or create) the default county record in `st['counties'][cid]`."""
    counties = st.setdefault("counties", {})
    c = counties.get(cid)
    if c is None:
        c = _fill_county_defaults({})
        counties[cid] = c
    else:
        _fill_county_defaults(c)
    return c


MULTURE_SHARE = 1.0 / 16.0   # the lord's mill keeps this share of the grain it grinds for the county (banalite)


def mill_ground(c: dict, month_key: str, units: float) -> None:
    """Note `units` of grain the county's mills ground in month `month_key` (v2.19 G, the multure's base).
    The tally `c['mill_acc']` = {mk, ground, struck} rolls over when a new month's first grinding comes: an
    older month's unstruck grain is not carried (a county with no lord to strike it owes none)."""
    if units is None or float(units) <= 0.0:
        return
    acc = c.get("mill_acc")
    if not isinstance(acc, dict) or acc.get("mk") != month_key:
        acc = {"mk": month_key, "ground": 0.0, "struck": (acc or {}).get("struck", "") if isinstance(acc, dict) else ""}
        c["mill_acc"] = acc
    acc["ground"] = round(float(acc.get("ground") or 0.0) + float(units), 2)


def mill_take_ground(c: dict, month_key: str) -> float:
    """The grain ground in the last CLOSED month, handed over once to the strike of month `month_key`
    (v2.19 G): the tally is zeroed and stamped `struck`, so a replayed month strikes nothing twice. A tally
    for `month_key` itself (the month still running) or later is not yet due. Returns units."""
    acc = c.get("mill_acc")
    if not isinstance(acc, dict) or acc.get("struck") == month_key or str(acc.get("mk") or "") >= month_key:
        return 0.0
    ground = max(0.0, float(acc.get("ground") or 0.0))
    acc["ground"] = 0.0
    acc["struck"] = month_key
    return ground


def edict_active(st: dict, cid: str, name: str, day_ord: int = None) -> bool:
    """True when edict `name` is in force in county `cid` on `day_ord` (until_day > day_ord)."""
    if not isinstance(st, dict) or not cid or not name:
        return False
    if day_ord is None:
        day_ord = int(st.get("last_day") or 0)
    edicts = st.get("edicts")
    if not isinstance(edicts, dict):
        return False
    c_edicts = edicts.get(cid)
    if not isinstance(c_edicts, dict):
        return False
    until = c_edicts.get(name)
    if until is None:
        return False
    return int(until) > int(day_ord)


def set_edict(st: dict, cid: str, name: str, until_day: int) -> int:
    """Set edict `name` in county `cid` until the later of old and `until_day`."""
    if not isinstance(st, dict) or not cid or not name:
        return 0
    edicts = st.setdefault("edicts", {})
    c_edicts = edicts.get(cid)
    if not isinstance(c_edicts, dict):
        c_edicts = {}
        edicts[cid] = c_edicts
    old_until = int(c_edicts.get(name) or 0)
    new_until = max(old_until, int(until_day or 0))
    c_edicts[name] = new_until
    return new_until


def _extra_want_of(c: dict, good: str, skip_work: bool = False) -> float:
    """Units of `good` the county has asked for on top of its ordinary demand. With
    `skip_work`, the county's own works orders (`work:*`) are left out - the PRICE does
    not rise for a lord's own building order (scarcity v2.2e, F11)."""
    if not isinstance(c, dict):
        return 0.0
    ew = c.get("extra_want")
    if not isinstance(ew, dict) or not ew:
        return 0.0
    total = 0.0
    for wkey, wants in ew.items():
        if skip_work and str(wkey).startswith("work:"):
            continue
        if isinstance(wants, dict):
            val = wants.get(good)
            if val is not None and float(val) > 0.0:
                total += float(val)
    return total


def set_extra_want(st: dict, cid: str, key: str, wants: dict) -> dict:
    """Set `extra_want[key] = {good: units}` on county `cid` and reprice."""
    c = county(st, cid)
    ew = c.setdefault("extra_want", {})
    key_s = str(key or "")
    if not key_s:
        return ew
    cleaned = {}
    if isinstance(wants, dict):
        for g, u in sorted(wants.items()):
            if g in ec.GOODS and u is not None and float(u) > 0.0:
                cleaned[g] = round(float(u), 2)
    if cleaned:
        ew[key_s] = cleaned
    else:
        ew.pop(key_s, None)
    reprice_county(st, cid)
    return ew


def clear_extra_want(st: dict, cid: str, key: str) -> None:
    """Remove `extra_want[key]` from county `cid` and reprice."""
    c = county(st, cid)
    ew = c.get("extra_want")
    if not isinstance(ew, dict):
        return
    key_s = str(key or "")
    removed = ew.pop(key_s, None) is not None
    if not removed and key_s:
        alt = key_s[5:] if key_s.startswith("work:") else f"work:{key_s}"
        if ew.pop(alt, None) is not None:
            removed = True
    if removed:
        reprice_county(st, cid)


def _county_meta(st: dict, cid: str) -> tuple:
    """(people_total, arms_pool, has_sea) for `cid`."""
    c_raw = (st.get("counties") or {}).get(cid) if isinstance(st, dict) else None
    c_sea = c_raw.get("has_sea") if isinstance(c_raw, dict) else None
    cached = _PEOPLE_CACHE.get(cid)
    if cached is not None:
        has_sea = bool(c_sea) if c_sea is not None else bool(cached[2])
        return cached[0], cached[1], has_sea
    c = county(st, cid)
    inds = c.get("industries") or []
    if c_sea is not None:
        has_sea = bool(c_sea) or any(isinstance(i, dict) and i.get("kind") == "saltern" for i in inds)
    else:
        has_sea = any(isinstance(i, dict) and i.get("kind") == "saltern" for i in inds)
    return 760, 76, has_sea


def _raw_target(good: str, total: int, arms: int, inds, has_sea: bool, works_n: int = 0,
                wants=(), prosper: float = 1.0) -> float:
    if total <= 0 and ec.is_food(good):
        return 0.0
    return ec.raw_target(good, total, arms, inds, has_sea=has_sea, works_n=works_n, wants=wants,
                         prosper=prosper)


def folk_people(st: dict, cid: str) -> int:
    """The county's head count as its folk's purse reckons it: `folk_people`, stamped on the county
    record by the week step (econ_step.week_step), else the people cache. The stamp lives in the econ
    state itself, so a month played day by day (which re-warms the cache from the saved manpower every
    day) and one jump (which does not) read the same number - the catch-up law."""
    c = ((st or {}).get("counties") or {}).get(cid)
    if isinstance(c, dict) and c.get("folk_people") is not None:
        return max(0, int(c.get("folk_people") or 0))
    total, _arms, _sea = _county_meta(st, cid)
    return max(0, int(total or 0))


def folk_reserve(st: dict, cid: str) -> int:
    """The pence the county's folk keep by them before they spend on comforts or buy at market
    (scarcity v2.19 item 5): people x FOLK_D_PER_HEAD - a small sum a head, no longer weeks of
    the town's board."""
    return int(folk_people(st, cid) * FOLK_D_PER_HEAD)


def folk_spare(st: dict, cid: str) -> int:
    """What the county's folk hold above their reserve (0 when under it or the county is unknown)."""
    c = ((st or {}).get("counties") or {}).get(cid)
    if not isinstance(c, dict):
        return 0
    return max(0, int(c.get("folk_d") or 0) - folk_reserve(st, cid))


def prosperity(st: dict, cid: str) -> float:
    """The county folk's means as a demand multiplier (econ_catalog.folk_prosperity): 0 under their
    reserve, 1 at it, rising smoothly above. A record with no folk purse yet is neutral (1.0)."""
    c = ((st or {}).get("counties") or {}).get(cid)
    if not isinstance(c, dict) or "folk_d" not in c:
        return 1.0
    return ec.folk_prosperity(int(c.get("folk_d") or 0), folk_people(st, cid), FOLK_D_PER_HEAD)


def named_wants_of(c: dict) -> tuple:
    """The luxuries county record `c` craves (scarcity v2.5): its named wants, () for a village."""
    return tuple(c.get("lux_wants") or ()) if isinstance(c, dict) else ()


def roll_wants(st: dict, cid: str, year: int, people_total: int) -> tuple:
    """Roll or drift county `cid`'s named luxury wants for calendar `year` (scarcity v2.5):
    a first roll when it has none on record, then once a year the keyed drift (~1 in 4 changes).
    Idempotent per (county, year): the year is stamped on the record, so a replayed month changes
    nothing, and a world last played several years ago catches up one year at a time (at most 5).
    A good newly craved starts with a clean met-history. Returns (added goods, dropped goods)."""
    c = county(st, cid)
    cur = list(c.get("lux_wants") or [])
    stamp = int(c.get("wants_year") or 0)
    year = int(year)
    if stamp >= year and "wants_year" in c:
        return (), ()
    if "wants_year" not in c:
        new = ec.roll_named_wants(cid, year, people_total)
    else:
        new = cur
        for y in range(max(stamp + 1, year - 4), year + 1):
            new = ec.drift_named_wants(cid, y, new, people_total)
    c["wants_year"] = year
    c["lux_wants"] = list(new)
    added = tuple(g for g in new if g not in cur)
    dropped = tuple(g for g in cur if g not in new)
    if added or dropped:
        hist = c.setdefault("wm_hist", {})
        for g in added:
            hist[g] = 0
        reprice_county(st, cid)
    return added, dropped


def raw_target_of(st: dict, cid: str, good: str, for_price: bool = False) -> float:
    """The county's target for `good` incl. extra wants. `for_price` leaves out the
    county's own `work:*` wants (they still count for trade routing and the ceiling)."""
    c = county(st, cid)
    total, arms, has_sea = _county_meta(st, cid)
    base_rt = _raw_target(good, total, arms, c.get("industries") or (), has_sea=has_sea,
                          works_n=int(c.get("works_n") or 0), wants=named_wants_of(c),
                          prosper=prosperity(st, cid))
    return base_rt + _extra_want_of(c, good, skip_work=for_price)


def prod_ceiling(st: dict, cid: str, good: str) -> float:
    """The most of `good` an industry in `cid` keeps in the store: max(1.5 x target, 30
    units) + the county's own wants for it (scarcity v2.2a). Above the surplus line, so
    trains still export the glut."""
    c = county(st, cid)
    return (max(ec.PROD_CEILING_MULT * target_of(st, cid, good), ec.PROD_CEILING_MIN)
            + _extra_want_of(c, good))


def target_of(st: dict, cid: str, good: str) -> float:
    rt = raw_target_of(st, cid, good)
    return rt if rt > 0.0 else 1.0


def _update_good_price(st: dict, cid: str, good: str):
    if good not in ec.GOODS:
        return
    c = county(st, cid)
    stk = float(c["stock"].get(good, 0.0) or 0.0)
    rt = raw_target_of(st, cid, good, for_price=True)
    tgt = rt if rt > 0.0 else 1.0
    c["price"][good] = round(ec.price_mult(stk, tgt, demanded=(rt > 0.0)), 2)


def _all_raw_targets(st: dict, cid: str, for_price: bool = False) -> dict:
    """Compute raw_target_of(st, cid, g, for_price) for every good in ec.GOODS in one pass."""
    c = county(st, cid)
    total, arms, has_sea = _county_meta(st, cid)
    inds = c.get("industries") or ()
    works_n = int(c.get("works_n") or 0)
    wants = named_wants_of(c)
    prosper = prosperity(st, cid)
    ind_in = ec.weekly_industry_input_demand(inds, has_sea=has_sea)
    nonfood = ec.weekly_nonfood_demand(total, arms, inds, works_n, wants=wants, prosper=prosper)
    need_wk = ec.weekly_food_need(total)
    p_hi = max(1.0, float(prosper))
    ew_totals = {}
    ew = c.get("extra_want")
    if isinstance(ew, dict) and ew:
        for wkey, wmap in ew.items():
            if for_price and str(wkey).startswith("work:"):
                continue
            if isinstance(wmap, dict):
                for g, val in wmap.items():
                    if val is not None and float(val) > 0.0:
                        ew_totals[g] = ew_totals.get(g, 0.0) + float(val)
    out = {}
    for g, spec in ec.GOODS.items():
        if ec.is_food(g):
            if total <= 0:
                base_rt = 0.0
            else:
                share = ec.FOOD_SHARES.get(g, 0.0)
                if g in ec.COMFORT_GOODS:
                    share *= p_hi
                base_rt = 8.0 * (need_wk * share) / float(spec[2]) + 4.0 * ind_in.get(g, 0.0)
        else:
            base_rt = 8.0 * nonfood.get(g, 0.0) + 4.0 * ind_in.get(g, 0.0)
        out[g] = base_rt + ew_totals.get(g, 0.0)
    return out


def reprice_county(st: dict, cid: str) -> dict:
    """Recompute and store `c['price']` for all catalog goods in `cid`."""
    c = county(st, cid)
    stock = c["stock"]
    price = c["price"]
    rts = _all_raw_targets(st, cid, for_price=True)
    for g in sorted(ec.GOODS):
        rt = rts[g]
        tgt = rt if rt > 0.0 else 1.0
        stk = float(stock.get(g, 0.0) or 0.0)
        price[g] = round(ec.price_mult(stk, tgt, demanded=(rt > 0.0)), 2)
    return price


def take(st: dict, cid: str, good: str, n: float) -> float:
    """Take up to `n` units of `good` from county `cid`'s store. Returns what
    was taken (rounded to 2 decimals)."""
    if n is None or float(n) <= 0:
        return 0.0
    c = county(st, cid)
    stock = c["stock"]
    have = float(stock.get(good, 0.0) or 0.0)
    if have <= 0:
        return 0.0
    taken = round(min(have, float(n)), 2)
    rem = round(max(0.0, have - taken), 2)
    stock[good] = rem
    _update_good_price(st, cid, good)
    return taken


def give(st: dict, cid: str, good: str, n: float) -> float:
    """Add `n` units of `good` to county `cid`'s store."""
    c = county(st, cid)
    stock = c["stock"]
    have = float(stock.get(good, 0.0) or 0.0)
    if n is None or float(n) <= 0:
        return round(have, 2)
    new_val = round(have + float(n), 2)
    stock[good] = new_val
    _update_good_price(st, cid, good)
    return new_val


def barn(st: dict, fort_id: str) -> dict:
    """Return (or create) the barn store dict `{good: float}` for `fort_id`."""
    barns = st.setdefault("barns", {})
    b = barns.get(fort_id)
    if not isinstance(b, dict):
        b = {}
        barns[fort_id] = b
    return b


def sync_larder(conn, st: dict, fort_id: str) -> int:
    """Sync LocationNode.larder on `fort_id` to `barn_food_pd(st, fort_id)`."""
    pd = barn_food_pd(st, fort_id)
    if conn is not None and fort_id:
        try:
            conn.execute(
                "MATCH (l:LocationNode {id: $id}) SET l.larder = $v",
                {"id": fort_id, "v": int(pd)},
            )
        except Exception:
            pass
    return pd


def barn_stock(st: dict, fort_id: str, good: str) -> float:
    """Units of `good` in `fort_id`'s barn (pure read; does not insert an empty barn)."""
    if not isinstance(st, dict) or not fort_id or not good:
        return 0.0
    barns = st.get("barns")
    b = barns.get(fort_id) if isinstance(barns, dict) else None
    if not isinstance(b, dict):
        return 0.0
    return round(max(0.0, float(b.get(good, 0.0) or 0.0)), 2)


def barn_has_ale(st: dict, fort_id: str) -> bool:
    """True when `fort_id`'s barn holds any ale_cask."""
    return barn_stock(st, fort_id, "ale_cask") > 0.0


def barn_has_wine(st: dict, fort_id: str) -> bool:
    """True when `fort_id`'s barn holds any wine_cask."""
    return barn_stock(st, fort_id, "wine_cask") > 0.0


def barn_take(st: dict, fort_id: str, good: str, n: float, conn=None) -> float:
    """Take up to `n` units of `good` from `fort_id`'s barn. Returns what was taken."""
    if n is None or float(n) <= 0 or not isinstance(st, dict):
        return 0.0
    barns = st.get("barns")
    b = barns.get(fort_id) if isinstance(barns, dict) else None
    if not isinstance(b, dict):
        return 0.0
    have = float(b.get(good, 0.0) or 0.0)
    if have <= 0:
        return 0.0
    taken = round(min(have, float(n)), 2)
    rem = round(max(0.0, have - taken), 2)
    if rem > 0:
        b[good] = rem
    else:
        b.pop(good, None)
    if conn is not None:
        sync_larder(conn, st, fort_id)
    return taken


def barn_give(st: dict, fort_id: str, good: str, n: float, conn=None) -> float:
    """Add `n` units of `good` to `fort_id`'s barn."""
    b = barn(st, fort_id)
    have = float(b.get(good, 0.0) or 0.0)
    if n is None or float(n) <= 0:
        return round(have, 2)
    new_val = round(have + float(n), 2)
    b[good] = new_val
    if conn is not None:
        sync_larder(conn, st, fort_id)
    return new_val


def food_pd(stock: dict) -> int:
    """Total food person-days in `stock`."""
    return ec.food_pd(stock)


def barn_food_pd(st: dict, fort_id: str) -> int:
    """Total food person-days in `fort_id`'s barn (pure read; does not insert an empty barn)."""
    if not isinstance(st, dict):
        return 0
    barns = st.get("barns")
    if not isinstance(barns, dict):
        return 0
    b = barns.get(fort_id)
    if not isinstance(b, dict):
        return 0
    return ec.food_pd(b)


def barn_eat(st: dict, fort_id: str, pd: int, conn=None) -> int:
    """Eat up to `pd` person-days from `fort_id`'s barn in EAT_ORDER.
    Returns integer person-days eaten."""
    if not isinstance(st, dict) or pd is None or pd <= 0:
        return 0
    barns = st.get("barns")
    b = barns.get(fort_id) if isinstance(barns, dict) else None
    if not isinstance(b, dict):
        return 0
    eaten = ec.eat_from_stock(b, pd, drop_zero=True)
    if conn is not None:
        sync_larder(conn, st, fort_id)
    return eaten


def price_d(st: dict, cid: str, good: str) -> int:
    """Current unit price in pence (base * mult, >= 1) of `good` in `cid`.
    While `assize` is in force in `cid`, `bread_batch` never exceeds catalog base."""
    if good not in ec.GOODS:
        return 1
    base = ec.good_base_d(good)
    c = county(st, cid)
    prices = c.get("price") or {}
    stk = float((c.get("stock") or {}).get(good, 0.0) or 0.0)
    if good in prices:
        stored = float(prices[good] or 1.0)
        # If stock was mutated directly to 0 while stored mult still says cheap/normal,
        # use the live computed multiplier.
        if stk <= 0.0 and stored <= 1.0:
            rt = raw_target_of(st, cid, good, for_price=True)
            if rt > 0.0:
                mult = round(ec.price_mult(stk, rt, demanded=True), 2)
            else:
                mult = stored
        else:
            mult = stored
    else:
        rt = raw_target_of(st, cid, good, for_price=True)
        tgt = rt if rt > 0.0 else 1.0
        mult = round(ec.price_mult(stk, tgt, demanded=(rt > 0.0)), 2)
    val = max(1, int(round(base * mult)))
    if good == "bread_batch" and edict_active(st, cid, "assize", int((st or {}).get("last_day") or 0)):
        val = min(val, base)
    return val


def band_of(st: dict, cid: str) -> str:
    """Current food band string of county `cid`."""
    c = county(st, cid)
    total, _arms, _sea = _county_meta(st, cid)
    if total <= 0:
        return ec.BAND_ENOUGH
    return str(c.get("band") or ec.BAND_ENOUGH)


def surplus_goods(st: dict, cid: str) -> list:
    """Sorted list of goods in `cid` whose stock > SURPLUS_MULT (1.2) * target."""
    c = county(st, cid)
    stock = c.get("stock") or {}
    rts = _all_raw_targets(st, cid, for_price=False)
    out = []
    for g in sorted(ec.GOODS):
        stk = float(stock.get(g, 0.0) or 0.0)
        rt = rts[g]
        tgt = rt if rt > 0.0 else 1.0
        if stk > ec.SURPLUS_MULT * tgt:
            out.append(g)
    return out


def wanted_goods(st: dict, cid: str) -> list:
    """Sorted list of demanded goods in `cid` whose stock < 0.6 * target."""
    c = county(st, cid)
    stock = c.get("stock") or {}
    rts = _all_raw_targets(st, cid, for_price=False)
    out = []
    for g in sorted(ec.GOODS):
        rt = rts[g]
        if rt <= 0.0:
            continue
        stk = float(stock.get(g, 0.0) or 0.0)
        if stk < 0.6 * rt:
            out.append(g)
    return out


def add_industry_level(st: dict, cid: str, kind: str, settlement_id: str = "") -> dict:
    """Add +1 level (up to 3) to an industry of `kind` in `cid` (or create one at
    level 1 if the county has none). A kind already at level 3 is returned as it is.
    Used by county works."""
    c = county(st, cid)
    inds = c.setdefault("industries", [])
    sid = str(settlement_id or "")
    # Prefer matching settlement_id when given, else any industry of `kind` with level < 3
    pick = None
    if sid:
        for ind in inds:
            if ind.get("kind") == kind and ind.get("settlement_id") == sid and int(ind.get("level") or 0) < 3:
                pick = ind
                break
    if pick is None:
        for ind in inds:
            if ind.get("kind") == kind and int(ind.get("level") or 0) < 3:
                pick = ind
                break
    if pick is not None:
        pick["level"] = min(3, int(pick.get("level") or 0) + 1)
        reprice_county(st, cid)
        return pick
    # One track per industry kind, levels 1-3: a kind already at level 3 never gets a
    # second row (scarcity v2.2c, F04).
    same = [ind for ind in inds if ind.get("kind") == kind]
    if same:
        return same[0]
    n = sum(1 for ind in inds if ind.get("kind") == kind)
    used_ids = {ind.get("id") for ind in inds}
    while f"ind|{cid}|{kind}|{n}" in used_ids:
        n += 1
    new_ind = {
        "id": f"ind|{cid}|{kind}|{n}",
        "kind": kind,
        "level": 1,
        "settlement_id": sid,
        "worked": 0,
        "master_cid": "",
        "vacant_since": 0,
    }
    inds.append(new_ind)
    reprice_county(st, cid)
    return new_ind


_INITIAL_BAKED_GOODS = (
    ("bakery", "bread_batch"),
    ("brewery", "ale_cask"),
    ("mill", "flour_sack"),
)


def _baked_weekly_output(inds: list, has_sea: bool = False) -> dict:
    """One week of bread_batch / ale_cask / flour_sack output from manned
    bakery / brewery / mill entries in `inds`."""
    out = {}
    for ind in (inds or ()):
        if not isinstance(ind, dict):
            continue
        if int(ind.get("vacant_since") or 0) > 0:
            continue
        lvl = int(ind.get("level") or 0)
        if lvl <= 0:
            continue
        kind = ind.get("kind")
        for ind_kind, good in _INITIAL_BAKED_GOODS:
            if kind == ind_kind:
                cap = float(lvl * ec.industry_cap(kind, has_sea=has_sea))
                out[good] = round(out.get(good, 0.0) + cap, 2)
                break
    return out


def _topup_baked_stores(st: dict) -> bool:
    """One-time top-up of one week of bread / ale / flour for each county with
    a manned bakery / brewery / mill on an already-seeded world, guarded by
    `st['baked_seeded']` so it never repeats."""
    if not isinstance(st, dict):
        return False
    if int(st.get("baked_seeded") or 0) > 0:
        return False
    counties = st.get("counties")
    if int(st.get("seeded_day") or 0) <= 0 or not isinstance(counties, dict) or not counties:
        return False
    for cid in sorted(counties):
        c = counties.get(cid)
        if not isinstance(c, dict):
            continue
        _fill_county_defaults(c)
        stock = c["stock"]
        inds = c.get("industries") or []
        has_sea = bool(c.get("has_sea"))
        for g, wk_u in sorted(_baked_weekly_output(inds, has_sea=has_sea).items()):
            if wk_u > 0.0:
                stock[g] = round(float(stock.get(g, 0.0) or 0.0) + wk_u, 2)
        reprice_county(st, cid)
    st["baked_seeded"] = 1
    return True


def _topup_bootstrap_piles(st: dict) -> bool:
    """One-time bootstrap pile of timber and stone in every county store of an already-seeded
    world, so the first camp can be built (scarcity v2.2d); guarded by
    `st['bootstrap_seeded']` so it never repeats."""
    if not isinstance(st, dict) or int(st.get("bootstrap_seeded") or 0) > 0:
        return False
    counties = st.get("counties")
    if int(st.get("seeded_day") or 0) <= 0 or not isinstance(counties, dict) or not counties:
        return False
    for cid in sorted(counties):
        c = counties.get(cid)
        if not isinstance(c, dict):
            continue
        _fill_county_defaults(c)
        for g, units in sorted(ec.BOOTSTRAP_PILE.items()):
            c["stock"][g] = round(float(c["stock"].get(g, 0.0) or 0.0) + float(units), 2)
        reprice_county(st, cid)
    st["bootstrap_seeded"] = 1
    return True


def industries_split(c: dict) -> tuple:
    """(built rows, potential kinds) of a county record: the Stores tab shows only industries
    that stand (level > 0), and the Works list shows as potentials the kinds the county has a
    site for but no level of. A level-0 row is an unbuilt potential, never "a cold works"
    (scarcity v2.4, F05)."""
    inds = [i for i in (c.get("industries") or []) if isinstance(i, dict)]
    built = [i for i in inds if int(i.get("level") or 0) > 0]
    standing = {i.get("kind") for i in built}
    potential = sorted({str(i.get("kind") or "") for i in inds
                        if int(i.get("level") or 0) <= 0 and i.get("kind") not in standing} - {""})
    return built, potential


def harbour_status(conn, county_id: str) -> str:
    """'port' (a City or a built harbour: ships call here), 'potential' (a coastal Town or City
    that could raise a harbour - the harbour work's gate) or '' (inland). For the Works list and
    the Stores tab: a coastal town with no harbour should read as one that could have it."""
    status = ""
    try:
        from db import sea_lanes
        for info in sea_lanes.potential_ports(conn).values():
            if info.get("county") == county_id:
                if info.get("active"):
                    return "port"
                status = "potential"
    except Exception:
        return ""
    return status


def _seed_harbours(conn, st: dict, today_ord: int, legacy: bool = False) -> list:
    """Write `harbour` into works.built of the counties that start with one (scarcity v2.4, F08):
    the rule is ec.plan_harbour_counties on sea_lanes.potential_ports. `legacy` (a world seeded
    before harbours existed) flags EVERY coastal Town's county instead, so no existing save
    loses a port. A City's county needs no flag (a City is a port by rank). The cache is dropped
    after. Stamped `st['harbours_seeded']` so it never repeats. Returns the county ids written."""
    from db import sea_lanes
    written = []
    try:
        sea_lanes.invalidate(conn)
        pot = sea_lanes.potential_ports(conn)
        if legacy:
            if any(i.get("active") and i.get("rank") != "City" for i in pot.values()):
                # some Town already has its harbour: this world was seeded under the new rule
                # (only its stamp was lost), so a legacy flag-everything would undo the scarcity
                want = set()
            else:
                want = {i["county"] for i in pot.values()}
        else:
            want = set(ec.plan_harbour_counties(pot))
        town_counties = {i["county"] for i in pot.values() if i.get("rank") != "City"}
        for cid in sorted(want & town_counties):
            row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": cid})
            blob = _loads(row[0] if row else None)
            works = blob.get("works") if isinstance(blob.get("works"), dict) else {}
            built = works.get("built") if isinstance(works.get("built"), dict) else {}
            if "harbour" in built:
                continue
            # "seeded": the harbour came with the land, not from a work - upkeep readers may skip it
            built["harbour"] = {"condition": 100, "day_done": int(today_ord), "seeded": 1}
            works["built"] = built
            blob["works"] = works
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                         {"id": cid, "b": json.dumps(blob)})
            written.append(cid)
    except Exception as exc:
        print(f"[econ] harbour seed skipped: {exc}")
    sea_lanes.invalidate(conn)
    st["harbours_seeded"] = 1
    return written


def ensure_seeded(conn, st: dict, today_ord: int = None, d: datetime.date = None) -> bool:
    """Seed every county once (industries from the durable table + wilderness
    landmarks + Iron Mines; stores by the date; barns from each seat fort's
    current larder; fold settlement market_stock and shop CLS_BULK units into
    the county store and delete market_stock). Idempotent; never writes a
    Structure blob."""
    _fill_defaults(st)
    if today_ord is None or d is None:
        w_ord, w_d = world_date(conn)
        if today_ord is None:
            today_ord = w_ord
        if d is None:
            d = w_d
    elif hasattr(d, "date"):
        d = d.date()

    # Check if already seeded
    if int(st.get("seeded_day") or 0) > 0 and st.get("counties"):
        _backfill_county_xy(conn, st)
        ensure_purses(st)
        _topup_baked_stores(st)
        _topup_bootstrap_piles(st)
        if int(st.get("harbours_seeded") or 0) <= 0 and not conn.__dict__.get("_sov_harbours_legacy"):
            # a world seeded before harbours existed: every coastal Town keeps its port. Once a
            # connection (callers that get False back may not save the stamp, so it cannot be the
            # only guard); the work itself is idempotent - it writes only what is missing.
            conn.__dict__["_sov_harbours_legacy"] = True
            _seed_harbours(conn, st, today_ord, legacy=True)
        return False

    try:
        fe.ensure_schema(conn)
    except Exception:
        pass
    mp_state = manpower.load_state(conn)

    # 1. All counties
    county_blobs = {}
    county_xys = {}
    for cid, raw_blob, cx, cy in _rows(
        conn,
        "MATCH (c:LocationNode) WHERE c.type = 'County' "
        "RETURN c.id, c.blob, c.x, c.y ORDER BY c.id",
    ):
        county_blobs[cid] = _loads(raw_blob)
        county_xys[cid] = [float(cx or 0.0), float(cy or 0.0)]

    if not county_blobs:
        return False

    # 2. All 1-hop county children: settlements, villages, mines, fortifications, direct structures
    settlements_by_c = {cid: [] for cid in county_blobs}
    mines_by_c = {cid: [] for cid in county_blobs}
    landmarks_by_c = {cid: [] for cid in county_blobs}
    folded_by_c = {cid: {} for cid in county_blobs}
    settlement_blob_updates = []
    forts_larder = []

    for cid, nid, ntype, nname, raw_blob, larder_val in _rows(
        conn,
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(n:LocationNode) "
        "WHERE n.type IN ['Settlement', 'Village', 'Mine', 'Fortification', 'Structure'] "
        "RETURN c.id, n.id, n.type, n.name, n.blob, coalesce(n.larder, -1) "
        "ORDER BY c.id, n.id",
    ):
        if cid not in county_blobs:
            continue
        b = _loads(raw_blob)
        if ntype in ("Settlement", "Village"):
            # Fold and delete settlement market_stock if present
            mstock = b.pop("market_stock", None)
            if isinstance(mstock, dict) and mstock:
                fmap = folded_by_c[cid]
                for g, units in mstock.items():
                    if g in ec.GOODS and units and float(units) > 0:
                        fmap[g] = fmap.get(g, 0.0) + float(units)
                settlement_blob_updates.append((nid, b))
            settlements_by_c[cid].append({
                "id": nid,
                "type": ntype,
                "name": nname or "",
                "blob": b,
            })
        elif ntype == "Mine":
            mines_by_c[cid].append({
                "id": nid,
                "name": nname or "",
                "blob": b,
            })
        elif ntype == "Fortification":
            try:
                lval = int(larder_val if larder_val is not None else -1)
            except Exception:
                lval = -1
            forts_larder.append((nid, lval))
        elif ntype == "Structure":
            landmarks_by_c[cid].append({
                "id": nid,
                "name": nname or "",
                "blob": b,
            })

    # 3. All 2-hop structures under counties (wilderness landmarks + settlement shops)
    _NON_WILD_PARENTS = {"Settlement", "Village", "Fortification", "Mine", "Traveler's Inn", "Hamlet"}
    for cid, ptype, sid, sname, raw_blob in _rows(
        conn,
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
        "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
        "RETURN c.id, p.type, s.id, s.name, s.blob ORDER BY c.id, s.id",
    ):
        if cid not in county_blobs:
            continue
        sb = _loads(raw_blob)
        if ptype in ("Settlement", "Village"):
            # Fold any CLS_BULK units on shop blobs (read-only; never write Structure blob)
            shop_stock = (sb.get("shop") or {}).get("stock") if isinstance(sb.get("shop"), dict) else None
            if isinstance(shop_stock, dict):
                fmap = folded_by_c[cid]
                for g in ec.LEGACY_BULK_GOODS:
                    units = shop_stock.get(g, 0)
                    if units and float(units) > 0:
                        fmap[g] = fmap.get(g, 0.0) + float(units)
        elif ptype not in _NON_WILD_PARENTS:
            landmarks_by_c[cid].append({
                "id": sid,
                "name": sname or "",
                "blob": sb,
            })

    # Persist deleted market_stock on Settlement blobs only (never Structure blobs)
    for nid, new_b in settlement_blob_updates:
        conn.execute(
            "MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
            {"id": nid, "b": json.dumps(new_b)},
        )

    w_to_h = ec.weeks_to_harvest(d)
    harvest_yr = d.year if d.month >= 9 else d.year - 1

    # Warm southern land may carry a vineyard (scarcity v2.5): weather's per-county climate row.
    try:
        from db import weather as _weather
        climate = (_weather.climate_table(conn) or {}).get("counties") or {}
    except Exception as exc:
        print(f"[econ] vineyard climate skipped: {exc}")
        climate = {}

    for cid in sorted(county_blobs):
        cblob = county_blobs[cid]
        setts = settlements_by_c[cid]
        p = (mp_state.get("counties") or {}).get(cid)
        if not isinstance(p, dict):
            base_p = 0
            for s in setts:
                if s.get("type") == "Village":
                    base_p += manpower.VILLAGE_PEOPLE
                else:
                    sb = s.get("blob") if isinstance(s.get("blob"), dict) else {}
                    base_p += manpower.CITY_PEOPLE if sb.get("kind") == "City" else manpower.TOWN_PEOPLE
            tot_p = int(round(base_p * manpower._terrain_factor(cblob if isinstance(cblob, dict) else {})))
            tgt_p = dict(manpower.DEFAULT_TARGET)
            arable_p = manpower.arable_for(tot_p, manpower.land_mult(
                cblob, [s.get("blob") for s in setts]))
            p = {
                "total": tot_p,
                "cap": max(tot_p, manpower.cap_for_arable(arable_p)),
                "arable_fields": arable_p,
                "jobs": manpower._split_by_target(tot_p, tgt_p),
                "target": tgt_p,
                "companies": [],
                "last_month": "",
            }
            manpower.ensure_cohorts(p)        # F5: the new county's children, on top of its adults
            mp_state.setdefault("counties", {})[cid] = p
        raw_tot = p.get("total")
        # the mouths (F5/S2), as econ_step.week_step reads them: adults plus 0.6 per child
        people_total = manpower.effective_mouths(p) if raw_tot is not None else 760
        heads_total = max(0, int(raw_tot)) if raw_tot is not None else 760
        jobs = p.get("jobs") or {}
        raw_fields = jobs.get("fields")
        fields_workers = int(raw_fields) if raw_fields is not None else 0
        raw_arms = jobs.get("arms")
        arms_pool = int(raw_arms) if raw_arms is not None else 0

        has_sea = bool(
            cblob.get("has_sea")
            or any((s.get("blob") or {}).get("has_sea") for s in setts)
        )
        _PEOPLE_CACHE[cid] = (people_total, arms_pool, has_sea)

        inds = ec.seed_industries(
            cid,
            setts,
            cblob,
            mines_by_c[cid],
            landmarks_by_c[cid],
            warm_land=ec.vine_land(climate.get(cid), cid),
        )
        # A town's named luxury wants, rolled with the seed (scarcity v2.5): they lift its demand,
        # so even its first prices carry the pull.
        lux_wants = ec.roll_named_wants(cid, d.year, people_total)

        # Stores by the date:
        # grain = fields_workers * 10 * harvest_mult * weeks_to_harvest/52,
        # plus 4 weeks of every other demanded good.
        c_xy = county_xys.get(cid, [0.0, 0.0])
        try:
            h_mult = fe.harvest_mult(cid, d, xy=c_xy)
        except TypeError:
            h_mult = fe.harvest_mult(cid, d)
        grain_units = round(
            fields_workers * ec.HARVEST_SACKS_PER_WORKER * h_mult * (w_to_h / 52.0),
            2,
        )
        stock = {"grain_sack": grain_units}
        for g, wk_u in sorted(_baked_weekly_output(inds, has_sea=has_sea).items()):
            if wk_u > 0.0:
                stock[g] = round(float(stock.get(g, 0.0) or 0.0) + wk_u, 2)

        cons_wk = ec.weekly_nonfood_demand(people_total, arms_pool, inds)
        ind_wk = ec.weekly_industry_input_demand(inds, has_sea=has_sea)
        for g in sorted(ec.GOODS):
            if g == "grain_sack" or ec.is_food(g) or ec.is_luxury(g):
                continue
            wk_dem = cons_wk.get(g, 0.0) + ind_wk.get(g, 0.0)
            if wk_dem > 0.0:
                stock[g] = round(4.0 * wk_dem, 2)

        for g, folded_u in sorted(folded_by_c[cid].items()):
            if g in ec.GOODS and folded_u > 0:
                stock[g] = round(float(stock.get(g, 0.0)) + float(folded_u), 2)

        # The bootstrap pile (scarcity v2.2d): enough timber and stone to raise a first camp.
        for g, units in sorted(ec.BOOTSTRAP_PILE.items()):
            stock[g] = round(float(stock.get(g, 0.0)) + float(units), 2)

        price = {}
        for g in sorted(ec.GOODS):
            rt = _raw_target(g, people_total, arms_pool, inds, has_sea=has_sea, wants=lux_wants)
            tgt = rt if rt > 0.0 else 1.0
            stk = float(stock.get(g, 0.0) or 0.0)
            price[g] = round(ec.price_mult(stk, tgt, demanded=(rt > 0.0)), 2)

        st["counties"][cid] = {
            "stock": stock,
            "industries": inds,
            "harvest_year": int(harvest_yr),
            "band": ec.BAND_ENOUGH,
            "band_since": int(today_ord),
            "has_sea": bool(has_sea),
            "price": price,
            "flow": {},
            "xy": c_xy,
            "granary": 0,
            "extra_want": {},
            "ravaged_week": 0,
            "lux_wants": list(lux_wants),
            "wants_year": int(d.year),
            "folk_people": int(heads_total),          # the head count folk_reserve reckons by
            "folk_d": int(heads_total * FOLK_D_PER_HEAD),
            "church_d": int(heads_total * CHURCH_D_PER_HEAD),
        }

    # Barns from each seat fort's current larder person-days as grain = larder/25
    for fort_id, lval in forts_larder:
        if lval >= 0:
            b = barn(st, fort_id)
            if lval > 0 and "grain_sack" not in b:
                b["grain_sack"] = round(float(lval) / 25.0, 2)

    st["v"] = 1
    st["seeded_day"] = int(today_ord)
    st["baked_seeded"] = 1
    st["bootstrap_seeded"] = 1
    _seed_harbours(conn, st, today_ord)
    if not st.get("last_day"):
        st["last_day"] = int(today_ord) - 1
    return True
