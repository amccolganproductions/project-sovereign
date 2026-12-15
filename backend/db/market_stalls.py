"""market_stalls.py — server-authored market stalls, hours, keepers, and banners.

ONE authoritative layout & staffing resolver shared by `/life`, trade_engine,
market_crimes, and trade_api. Zero duplicate stall geometry or trade rules.
"""
import datetime
import math
import threading
import zlib

import world_clock
from db import merchant_stay as ms
from db import peddlers
from db import trade_catalog as tc

_CORE_GROUPS = ("bread", "dairy and fowl", "ale", "cloth", "candles and rope", "pottery", "fish", "beasts")
_QUIET_LOCAL_CAP, _MAX_STALLS, _MIN_STALLS = 6, 14, 6
_CACHE_LOCK = threading.Lock()
_LIFE_CACHE: dict[tuple[str, int, bool], tuple[frozenset[str], dict]] = {}


def _loc_sig(settlement_id: str, market_sid: str | None) -> frozenset[str]:
    try:
        import move_engine, tick_engine
        mg = move_engine.entrance_room_of(market_sid) if market_sid else None
        return frozenset(str(c) for c, loc in list((tick_engine._get_locations() or {}).items())
                         if loc == settlement_id or (mg and loc == mg) or (market_sid and loc == market_sid))
    except Exception:
        return frozenset()


def note_life_pack(settlement_id: str, g_date, market_sid: str | None, pack: dict | None) -> None:
    """Record `/life`'s authoritative (unmasked) stall pack so trade_engine/market_crimes match 1:1."""
    if not settlement_id or not isinstance(pack, dict):
        return
    key = (str(settlement_id), _as_date(g_date).toordinal(), bool(pack.get("market_open")))
    snap = {**pack, "stalls": [dict(s) for s in (pack.get("stalls") or ())],
            "market_hours": dict(pack.get("market_hours") or {}),
            "market_cross": dict(pack.get("market_cross") or {})}
    sig = _loc_sig(str(settlement_id), market_sid)
    with _CACHE_LOCK:
        if len(_LIFE_CACHE) >= 24:
            _LIFE_CACHE.clear()
        _LIFE_CACHE[key] = (sig, snap)


def clear_cache() -> None:
    with _CACHE_LOCK:
        _LIFE_CACHE.clear()


def _h01(key: str) -> float:
    return (zlib.crc32(key.encode("utf-8")) % 100_000) / 100_000.0


def _as_date(g_date) -> datetime.date:
    if isinstance(g_date, datetime.datetime):
        return g_date.date()
    if isinstance(g_date, datetime.date):
        return g_date
    try:
        return datetime.date.fromisoformat(str(g_date)[:10]) if g_date else datetime.date(1066, 1, 1)
    except ValueError:
        return datetime.date(1066, 1, 1)


def _fmt_hm(minute: int) -> str:
    fn = getattr(world_clock, "format_hm", None)
    return str(fn(int(minute))) if callable(fn) else f"{(int(minute) % 1440) // 60:02d}:{int(minute) % 60:02d}"


def market_hours_for(g_date, is_fair: bool = False) -> dict:
    """Seasonal daylight market hours: delegates to world_clock.market_hours when present."""
    d, fn = _as_date(g_date), getattr(world_clock, "market_hours", None)
    if callable(fn):
        o_min, c_min = fn(d.isoformat(), is_fair=bool(is_fair))
    else:
        st = world_clock.sun_times(d)
        o_min = min(8 * 60 + 30, max(7 * 60, int(st["civil_dawn"]) + 30))
        c_min = min(18 * 60, int(st["civil_dusk"]) + 15) if is_fair else min(17 * 60 + 30, int(st["civil_dusk"]))
    o_min, c_min = int(o_min), max(int(o_min) + 60, int(c_min))
    return {"open_min": o_min, "close_min": c_min, "open_label": _fmt_hm(o_min),
            "close_label": _fmt_hm(c_min), "is_fair": bool(is_fair)}


def pronoun_of(gender) -> str:
    g = str(gender or "").strip().lower()
    return "she" if g.startswith("f") else "he" if g.startswith("m") else "they"


def visiting_stall_goods(cargo_good: str, cid: str, day_ord: int) -> list[str]:
    """Origin cargo retail goods + deterministic foreign curios for a visiting merchant."""
    out = [k for k in tc.stall_for_cargo(cargo_good) if k in tc.GOODS]
    curios = list(tc.VISITING_CURIO_GOODS)
    rot = zlib.crc32(f"vcurio|{cid}|{int(day_ord)}".encode("utf-8")) % len(curios)
    return (out + [k for k in curios[rot:] + curios[:rot] if k in tc.GOODS and k not in out])[:6]


def _stall_pitches(market_lot: dict | None, settlement_id: str):
    """Deterministic ((cx, cz), [(x, z, yaw), ...]) inside the Market lot rect.
    Pitch 0 sits beside the cross (warden post); remaining pitches ring inward toward the cross."""
    if not isinstance(market_lot, dict):
        return (0.0, 0.0), []
    mx, mz = float(market_lot.get("x") or 0.0), float(market_lot.get("z") or 0.0)
    w, l = max(10.0, float(market_lot.get("w") or 18.0)), max(10.0, float(market_lot.get("l") or 18.0))
    yaw = -math.radians(float(market_lot.get("angle") or 0.0))
    c, s = math.cos(yaw), math.sin(yaw)
    to_w = lambda ox, oz: (round(mx + ox * c + oz * s, 2), round(mz - ox * s + oz * c, 2))
    face = lambda px, pz, k: round(math.atan2(mx - px, mz - pz) + (_h01(k) - 0.5) * 0.14, 4)
    hw, hl = max(3.5, w * 0.5 - 2.1), max(3.5, l * 0.5 - 2.1)
    cap = min(_MAX_STALLS, max(_MIN_STALLS, int((w * l) / 28.0)))
    wx, wz = to_w(0.0, min(hl * 0.72, max(3.1, hl * 0.55)))
    pitches = [(wx, wz, face(wx, wz, f"{settlement_id}|w"))]
    cols = max(2, min(4, int(round((2.0 * hw) / 4.3))))
    rows = max(1, min(3, int(round((2.0 * hl - 4.4) / 4.4))))
    ring = [(((ci + 0.5) / cols - 0.5) * 2.0 * hw * 0.88, side * hl * 0.88)
            for side in (-1.0, 1.0) for ci in range(cols)]
    ring += [(side * hw * 0.90, ((ri + 0.5) / rows - 0.5) * 2.0 * hl * 0.56)
             for side in (-1.0, 1.0) for ri in range(rows)]
    for i, (ox, oz) in enumerate(ring):
        if len(pitches) >= cap:
            break
        px, pz = to_w(ox, oz)
        if math.hypot(px - mx, pz - mz) >= 3.0 and math.hypot(px - wx, pz - wz) >= 2.6:
            pitches.append((px, pz, face(px, pz, f"{settlement_id}|p|{i}")))
    return (round(mx, 2), round(mz, 2)), pitches


def _fetch_genders(conn, cids: list[str]) -> dict[str, str]:
    ids = sorted({str(c) for c in cids if c})
    if not ids or conn is None:
        return {}
    res = conn.execute("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.gender, '') ORDER BY c.id",
                       {"ids": ids})
    out = {}
    while res.has_next():
        r = res.get_next()
        out[str(r[0])] = str(r[1] or "")
    return out


def build_market_stalls(conn, settlement_id: str, market_lot: dict | None, market_sid: str | None,
                        life_people: list[dict] | None, g_date, minute: int, *,
                        is_market_day: bool = False, is_fair: bool = False) -> dict:
    """Build the authoritative market stall list, open state, hours, and market cross anchor."""
    d = _as_date(g_date)
    day_ord = d.toordinal()
    mh = market_hours_for(d, is_fair=is_fair)
    frozen = tc.trade_frozen(conn, settlement_id) if (conn is not None and settlement_id) else None
    market_open = False if frozen else (mh["open_min"] <= (int(minute) % 1440) < mh["close_min"])
    market_hours = {**mh, "is_market_day": bool(is_market_day),
                    "closed_reason": frozen or (None if market_open else f"The market stalls are shut — opens at {mh['open_label']}.")}
    (cx, cz), pitches = _stall_pitches(market_lot, str(settlement_id or ""))
    cross = {"x": cx, "z": cz, "structure_id": market_sid or None}
    if not pitches:
        return {"market_open": market_open, "market_hours": market_hours, "market_cross": cross, "stalls": []}
    people = list(life_people or [])
    visiting = ms.staying_merchants_detail(conn, settlement_id, d) if (conn is not None and settlement_id) else []
    visiting_cids = {v["cid"] for v in visiting}
    warden = next(
        ({"cid": str(p["id"]), "name": str(p.get("name") or ""), "gender": p.get("gender")}
         for p in people if "market warden" in {str(r).strip().lower() for r in (p.get("roles") or [])}), None)
    if warden is None:
        warden = next(
            ({"cid": str(p["id"]), "name": str(p.get("name") or ""), "gender": p.get("gender")}
             for p in people if p.get("activity") == "Overseeing the market"), None)
    if warden is None and market_sid and conn is not None:
        from db import trade_engine as te
        m = te._master_of(conn, market_sid, "Market")
        if m:
            warden = {"cid": str(m["cid"]), "name": str(m.get("name") or ""), "gender": None}
    warden_cid = warden["cid"] if warden else None
    sellers = [p for p in people
               if p.get("id") and str(p["id"]) not in visiting_cids and str(p["id"]) != warden_cid
               and "player" not in {str(r).strip().lower() for r in (p.get("roles") or [])}
               and (str(p.get("activity") or "") in ("At the market", "Dinner at the market")
                    or "peddler" in {str(r).strip().lower() for r in (p.get("roles") or [])})]
    sellers.sort(key=lambda p: (_h01(f"mkeep|{settlement_id}|{day_ord}|{p['id']}"), str(p["id"])))
    need_g = [p["id"] for p in sellers if not p.get("gender")] + ([warden_cid] if warden_cid and not (warden or {}).get("gender") else [])
    genders = _fetch_genders(conn, need_g) if need_g else {}
    stalls, used = [], set()

    def _add(kind, group, label, goods, keeper, origin_county=None, origin_title_id=None, banner=None):
        idx = len(stalls)
        if idx >= len(pitches):
            return
        px, pz, pyaw = pitches[idx]
        cid, name, gender = keeper or (None, None, None)
        is_open = bool(market_open and cid)
        stalls.append({
            "id": f"stall_{idx}", "index": idx, "x": px, "z": pz, "yaw": pyaw, "kind": kind,
            "group": group, "label": label, "keeper_cid": str(cid) if is_open else None,
            "keeper_name": str(name or "") if is_open else None,
            "keeper_pronoun": pronoun_of(gender or genders.get(str(cid), "")) if is_open else "they",
            "open": is_open, "goods": list(goods), "origin_county": origin_county,
            "origin_title_id": origin_title_id, "banner": banner,
        })

    _add("warden", "warden", tc.STALL_LABELS["warden"], [k for k, _ in tc.SHOP_STOCK["Market"]],
         (warden["cid"], warden["name"], warden.get("gender")) if warden else None)
    for v in visiting:
        v_lbl = f"Trader of {v['origin_county_name']}" if v.get("origin_county_name") else tc.STALL_LABELS["visiting"]
        _add("visiting", "visiting", v_lbl, visiting_stall_goods(v.get("cargo_good") or "", v["cid"], day_ord),
             (v["cid"], v["name"], v.get("gender")), v.get("origin_county_name"), v.get("origin_title_id"), v.get("banner"))
    if (is_market_day or is_fair or _h01(f"pedopen|{settlement_id}|{day_ord}") < 0.45) and len(stalls) < len(pitches):
        ped_w = peddlers.peddler_stall_wares(conn, settlement_id, d) if conn is not None else {"goods": list(tc.PEDDLER_STALL_GOODS)}
        pick = next((p for p in sellers if p["id"] not in used and any(str(r).lower() in ("peddler", "merchant") for r in (p.get("roles") or []))),
                    next((p for p in sellers if p["id"] not in used), None))
        if pick:
            used.add(str(pick["id"]))
        _add("peddler", "peddler", tc.STALL_LABELS["peddler"], ped_w["goods"],
             (pick["id"], pick.get("name"), pick.get("gender")) if pick else None)
    rem = [p for p in sellers if str(p["id"]) not in used]
    local_slots = len(pitches) - len(stalls)
    open_cap = local_slots if (is_market_day or is_fair) else min(local_slots, _QUIET_LOCAL_CAP)
    rot = zlib.crc32(f"mgrp|{settlement_id}".encode("utf-8")) % len(_CORE_GROUPS)
    ring = list(_CORE_GROUPS[rot:]) + list(_CORE_GROUPS[:rot])
    for li in range(local_slots):
        grp = ring[li % len(ring)]
        k_t = (rem[li]["id"], rem[li].get("name"), rem[li].get("gender")) if (li < open_cap and li < len(rem)) else None
        _add("local", grp, tc.STALL_LABELS.get(grp, "Market Stall"), tc.stall_goods_for_group(grp), k_t)
    return {"market_open": market_open, "market_hours": market_hours, "market_cross": cross, "stalls": stalls}


def stall_for_keeper(stalls: list[dict] | None, cid: str | None) -> dict | None:
    return next((s for s in (stalls or ()) if s and s.get("keeper_cid") == str(cid)), None) if cid else None


def get_stall_by_id(stalls: list[dict] | None, stall_id: str | None) -> dict | None:
    return next((s for s in (stalls or ()) if s and s.get("id") == str(stall_id)), None) if stall_id else None


def market_lot_from_layout(layout: dict | None) -> dict | None:
    """Resolve market lot rect from layout buildings (excluding Fish Market) or v2 market greens."""
    if not isinstance(layout, dict):
        return None
    blds = layout.get("buildings") or []
    exact = next((b for b in blds if str((b or {}).get("name") or "") == "Market"), None)
    if exact is not None:
        return exact
    fuzzy = next((b for b in blds
                  if "market" in str((b or {}).get("name") or "").lower()
                  and "fish" not in str((b or {}).get("name") or "").lower()), None)
    if fuzzy is not None:
        return fuzzy
    for g in layout.get("greens") or ():
        poly = (g or {}).get("poly") if isinstance(g, dict) else None
        if isinstance(g, dict) and g.get("kind") == "market" and isinstance(poly, list) and len(poly) >= 3:
            xs, zs = [float(pt[0]) for pt in poly], [float(pt[1]) for pt in poly]
            return {"name": "Market", "x": round((min(xs) + max(xs)) * 0.5, 2),
                    "z": round((min(zs) + max(zs)) * 0.5, 2),
                    "w": round(max(12.0, max(xs) - min(xs)), 2),
                    "l": round(max(12.0, max(zs) - min(zs)), 2), "angle": 0.0}
    return None


def _market_lot_for(settlement_id: str) -> dict | None:
    try:
        from db import generate_on_demand as god
        return market_lot_from_layout(god.load_cached_layout(settlement_id))
    except Exception:
        return None


def _live_market_people(conn, settlement_id: str, market_sid: str | None) -> list[dict]:
    cids = set(_loc_sig(settlement_id, market_sid))
    if not cids:
        return []
    res = conn.execute("MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                       "RETURN c.id, c.name, coalesce(c.gender, ''), c.roles ORDER BY c.id", {"ids": sorted(cids)})
    rows = []
    while res.has_next():
        r = res.get_next()
        roles = list(r[3] or [])
        if "Player" not in roles:
            rows.append((str(r[0]), str(r[1] or ""), str(r[2] or ""), roles))
    if not rows:
        return []
    from db import schedule_model as sm, street_crowd as sc
    try:
        ctx = sc.street_ctx(conn, settlement_id, [r[0] for r in rows])
    except Exception:
        ctx = None
    out = []
    for cid, name, gender, roles in rows:
        rlow = {str(x).strip().lower() for x in roles}
        try:
            sched = sm.resolve_schedule(conn, cid, roles=roles, ctx=ctx)
        except Exception:
            sched = None
        act = str((sched or {}).get("activity") or "")
        if not act and "market warden" in rlow:
            act = "Overseeing the market"
        if act in ("At the market", "Dinner at the market", "Overseeing the market") or (rlow & {"market warden", "peddler", "visiting"}):
            out.append({"id": cid, "name": name, "gender": gender, "roles": roles, "activity": act or "At the market"})
    return out


def resolve_market_stalls(conn, settlement_id: str, market_sid: str | None,
                          g_date=None, minute: int | None = None, life_people: list[dict] | None = None) -> dict:
    """Resolve current market stalls from `/life` snapshot cache or live scheduled DB state."""
    if g_date is None or minute is None:
        r = conn.execute("MATCH (g:GameState) RETURN g.current_date, g.current_time")
        row = r.get_next() if r.has_next() else None
        g_date = g_date if g_date is not None else (row[0] if row and row[0] else datetime.date(1066, 1, 1))
        minute = minute if minute is not None else (480 if (not row or row[1] is None) else int(row[1]) % 1440)
    d = _as_date(g_date)
    is_mkt = is_fair = False
    try:
        from db import schedule_model as sm, town_fair as tf
        is_fair, is_mkt = bool(tf.fair_on(conn, settlement_id, d)), bool(sm._is_market_day(settlement_id, d))
    except Exception:
        pass
    mh = market_hours_for(d, is_fair=is_fair)
    frozen = tc.trade_frozen(conn, settlement_id) if (conn is not None and settlement_id) else None
    m_open = False if frozen else (mh["open_min"] <= (int(minute) % 1440) < mh["close_min"])
    if not frozen and life_people is None and settlement_id:
        ckey = (str(settlement_id), d.toordinal(), bool(m_open))
        with _CACHE_LOCK:
            hit = _LIFE_CACHE.get(ckey)
        if hit is not None and hit[0] == _loc_sig(str(settlement_id), market_sid):
            snap = hit[1]
            return {**snap, "stalls": [dict(s) for s in snap.get("stalls") or ()]}
    people = life_people if life_people is not None else (_live_market_people(conn, settlement_id, market_sid) if settlement_id else [])
    return build_market_stalls(conn, settlement_id, _market_lot_for(settlement_id), market_sid,
                               people, d, int(minute), is_market_day=is_mkt, is_fair=is_fair)


def visiting_price_mult(econ_st, origin_county: str | None, local_county: str | None,
                        good_key: str, quarter_key: str, local_wealth: float = 1.0) -> float:
    """County price spread (0.85..1.35) reflecting origin vs local supply/value."""
    if not origin_county or origin_county == local_county:
        return 1.0
    from db import econ
    comm = tc.RETAIL_OF.get(good_key) or (tc.MACRO_BACKING[good_key][0][0] if good_key in tc.MACRO_BACKING else None)
    ctys = (econ_st or {}).get("counties") or {}
    if comm and origin_county in ctys and local_county in ctys:
        p_o, p_l = float(econ.price_d(econ_st, origin_county, comm) or 1), float(econ.price_d(econ_st, local_county, comm) or 1)
        return max(0.85, min(1.35, 0.5 + 0.5 * (p_l / max(1.0, p_o))))
    cls = tc.good_class(good_key)
    return max(0.85, min(1.35, tc.local_factor(local_county or "", cls, quarter_key, local_wealth)
                         / max(0.5, tc.local_factor(origin_county, cls, quarter_key, local_wealth))))


def stall_stock_seed(goods: list[str], tag: str, day_ord: int, econ_st=None, county: str | None = None) -> dict[str, int]:
    """Deterministic daily stock counts for stall-specific or visiting merchant wares."""
    from db import trade_engine as te
    cap_local = bool(econ_st and county and not str(tag).startswith("v:"))
    out = {}
    for k in goods or ():
        if k in tc.GOODS:
            cls = tc.good_class(k)
            lo, hi = (1, 2) if cls == tc.CLS_LUXURY else (2, 4) if cls in (tc.CLS_CLOTH, tc.CLS_TOOL) else (3, 6)
            base = lo + int(_h01(f"sstock|{tag}|{k}|{int(day_ord)}") * (hi - lo + 1))
            if cap_local:
                cap = te._store_retail_cap(econ_st, county, k, base_qty=base)
                base = min(base, cap) if cap is not None else base
            out[k] = base
    return out


def stall_facts_text(conn, stall: dict, settlement_id: str, county_id: str | None, g_date) -> str:
    """Compact <=2 short-sentence YOUR STALL prompt block (no examples, no parrotable verbs)."""
    if not stall or not stall.get("open"):
        return ""
    wares = ", ".join(tc.good_name(k).lower() for k in (stall.get("goods") or [])[:4] if k in tc.GOODS)
    s1 = (f"You keep a visiting stall from {stall['origin_county']} with {wares}."
          if stall.get("kind") == "visiting" and stall.get("origin_county")
          else f"You keep the {stall.get('label', 'market stall')} with {wares}.")
    s2 = ""
    if stall.get("kind") == "peddler":
        try:
            s2 = peddlers.peddler_stall_wares(conn, settlement_id, g_date, county_id=county_id).get("border_news") or ""
        except Exception:
            s2 = ""
    if not s2 and county_id:
        try:
            from db import econ, econ_facts as ef
            cty = (econ.load(conn).get("counties") or {}).get(county_id)
            if cty:
                dear, cheap = ef._market_words(cty)
                d_list = dear[:2]
                s2 = (f"{ef._goods_list(d_list).capitalize()} {'are' if len(d_list) > 1 else 'is'} dear here this week." if d_list
                      else f"{ef._goods_list(cheap[:1]).capitalize()} is cheap here this week." if cheap else "")
        except Exception:
            s2 = ""
    return f"{s1} {s2}".strip()


def market_board_view(conn, pid: str, settlement_id: str) -> dict:
    """Data for GET /api/trade/market_board/{settlement_id}: hours, charters, notices, bulk lots."""
    from db import econ, econ_facts as ef, merchant_travel as mt, public_justice as pj
    from db import schedule_model as sm, town_fair as tf, town_liberties as tl, trade_engine as te
    r = conn.execute("MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": settlement_id})
    sname = str(r.get_next()[0] or "") if r.has_next() else ""
    if not sname:
        return {"ok": False, "reason": "no such settlement"}
    gr = conn.execute("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    grow = gr.get_next() if gr.has_next() else None
    d, minute = _as_date(grow[0] if grow and grow[0] else None), 480 if (not grow or grow[1] is None) else int(grow[1]) % 1440
    is_fair, is_mkt = bool(tf.fair_on(conn, settlement_id, d)), bool(sm._is_market_day(settlement_id, d))
    mh = market_hours_for(d, is_fair=is_fair)
    frozen = tc.trade_frozen(conn, settlement_id)
    m_open = False if frozen else (mh["open_min"] <= minute < mh["close_min"])
    mh_full = {**mh, "is_market_day": is_mkt,
               "closed_reason": frozen or (None if m_open else f"The market stalls are shut — opens at {mh['open_label']}.")}
    tl.ensure_synced(conn)
    held = {k: bool(tl.held(conn, settlement_id, k)) for k in tl.KEYS}
    parts = [tl.BOOK[k] for k in ("market", "fair", "election", "farm") if held.get(k)]
    fd = () if (is_fair or is_mkt) else tf.fair_dates(conn, settlement_id, d.year)
    next_fd = next((f for f in fd if f > d), None)
    notices = ([{"kind": "fair", "title": "Yearly Fair", "detail": f"Open today ({mh['open_label']}–{mh['close_label']})."}] if is_fair
               else [{"kind": "market", "title": "Weekly Market Day", "detail": "Country folk and peddlers are in the square today."}] if is_mkt
               else ([{"kind": "fair", "title": "Upcoming Fair", "detail": f"Opens on {next_fd.isoformat()}."}] if next_fd else []))
    cty = ms.county_of(conn, settlement_id)
    if cty:
        notices += [{"kind": "prices", "title": "Market Tidings", "detail": ln}
                    for ln in ef.county_lines(conn, econ.load(conn), cty, d, subject="board")[:2]]
    for v in ms.staying_merchants_detail(conn, settlement_id, d)[:3]:
        if v.get("origin_county_name"):
            v_w = tc.good_name(v["cargo_good"]).lower() if v.get("cargo_good") in tc.GOODS else "foreign wares"
            notices.append({"kind": "merchant", "title": f"Trader from {v['origin_county_name']}",
                            "detail": f"Stall open with {v_w}." if m_open else f"In town with {v_w} (opens at {mh['open_label']})."})
    notices += [{"kind": "justice", "title": "Public Justice", "detail": title}
                for _m, title, _pl, _pid, _who in pj.calendar_entries(conn, pid, d.toordinal()) if _pid == settlement_id]
    msid = mt.market_structure_of(conn, settlement_id)
    ctxt = te.shop_of(conn, msid, lord_cid=pid) if msid else None
    return {"ok": True, "settlement_id": settlement_id, "settlement_name": sname, "structure_id": msid,
            "market_open": m_open, "market_hours": mh_full,
            "charter_status": {**held, "summary": ", ".join(parts) if parts else "No chartered liberties"},
            "notices": notices, "bulk_lots": te._market_bulk_lots(ctxt) if ctxt else []}
