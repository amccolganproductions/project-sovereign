"""Unified Work & Play endeavours -- ONE ruleset for Idle Engine, Pastime, Span,
and Wednesday's off-screen batch. 1 live hour = 1 unit; 1 weekly beat = 6 units.
Hard rules: 1:1 coin conservation, 0 daily Kuzu writes, 0 extra finance_state saves.
"""
import datetime
import re
import zlib

UNITS_PER_BEAT = 6

ENDEAVOURS = {
    "work_craft":    {"domain": "work", "label": "Tend craft or trade", "energy": -18, "stress": 2, "coin_d": 12, "work_effort": 1, "skill": "stewardship"},
    "work_steward":  {"domain": "work", "label": "Oversee estate and accounts", "energy": -15, "stress": 3, "coin_d": 18, "work_effort": 1, "skill": "stewardship"},
    "work_labour":   {"domain": "work", "label": "Hard labour and chores", "energy": -24, "stress": 3, "coin_d": 8, "work_effort": 1, "exert": True},
    "oversee_works": {"domain": "work", "label": "Oversee county works", "energy": -15, "stress": 2, "works_weeks": 1, "skill": "stewardship"},
    "train":         {"domain": "work", "label": "Train at arms", "energy": -24, "stress": 2, "skill": "martial", "exert": True},
    "study":         {"domain": "work", "label": "Study books and reckoning", "energy": -12, "stress": -2, "skill": "learning", "comfort": "pastime"},
    "devotion":      {"domain": "self", "label": "Prayer and devotion", "energy": -6, "stress": -6, "piety": 4, "comfort": "rest"},
    "rest_mend":     {"domain": "self", "label": "Rest and mend", "energy": 36, "stress": -8, "health": 3, "bed_min": 360, "comfort": "rest"},
    "play_social":   {"domain": "play", "label": "Keep easy company", "energy": -6, "stress": -5, "opinion": 4, "trust": 2, "spend_d": 4, "comfort": "company"},
    "play_pastime":  {"domain": "play", "label": "Quiet pastime", "energy": 6, "stress": -4, "comfort": "pastime"},
    "feast":         {"domain": "play", "label": "Feast the hall", "energy": -12, "stress": -6, "opinion": 4, "comfort": "feast"},
    "hunt":          {"domain": "play", "label": "Ride to the hunt", "energy": -24, "stress": -8, "opinion": 4, "exert": True},
}

PURSUIT_TO_ENDEAVOUR = {
    "work_trade": "work_craft", "oversee_works": "oversee_works", "hold_court": "work_steward",
    "drill": "train", "train": "train", "study": "study", "devotion": "devotion",
    "proselytise": "devotion", "rest": "rest_mend", "befriend": "play_social",
    "family": "play_social", "feast": "feast", "hunt": "hunt",
}

_PASTIME_MAP = (
    (("pray", "psalter", "devotion", "vigil", "mass", "chapel"), "devotion"),
    (("read", "study", "scripture", "chronicle", "letters", "book"), "study"),
    (("train", "spar", "drill", "practice", "arms", "sword"), "train"),
    (("rest", "sleep", "doze", "nap", "abed", "bed", "retire"), "rest_mend"),
    (("work", "craft", "steward", "account", "ledger", "forge", "sew", "weave", "whittle", "carve", "tend", "mend"), "work_craft"),
    (("social", "drink", "ale", "tavern", "company", "dice", "music", "play"), "play_social"),
    (("walk", "stroll", "garden"), "play_pastime"),
)
_SOLDIER_ROLES = frozenset({"Knight", "Household Knight", "Guard", "Marshal", "Captain of the Guard", "Man-at-Arms", "Squire"})
_CLERGY_ROLES = frozenset({"Chaplain", "Priest", "Bishop", "Monk", "Nun", "Abbot"})
_CLERK_ROLES = frozenset({"Steward", "Chancellor", "Clerk", "Scribe", "Tutor", "Physician", "Seneschal", "Reeve", "Bailiff"})
_CRAFT_ROLES = frozenset({"Blacksmith", "Smith", "Baker", "Brewer", "Miller", "Carpenter", "Mason", "Weaver", "Tanner", "Tailor", "Merchant", "Shopkeeper", "Innkeeper", "Artisan"})


def h01(key):
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0

def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next():
        out.append(res.get_next())
    return out

def _safe(tag, fn):
    try:
        return fn()
    except Exception as exc:
        print(f"[endeavours] {tag} skipped: {exc}")
        return None

_PASTIME_RE = tuple((re.compile(r"\b(?:" + "|".join(re.escape(w) for w in ws) + r")\b"), k) for ws, k in _PASTIME_MAP)

def resolve_pastime_kind(activity):
    low = (activity or "").lower()
    return next((k for rx, k in _PASTIME_RE if rx.search(low)), None)

# --- Weekly effort ledger (finance_state["effort_wk"] + conn-scoped mirror) ---
def week_of(day_ord):
    return (int(day_ord or 0) + 3) // 7

def _conn_store(conn):
    return conn.__dict__.setdefault("_sov_effort_state", {}) if conn is not None else None

def _used_in(store, cid, week_idx):
    if not isinstance(store, dict) or int(store.get("effort_wk_week") or 0) != int(week_idx or 0):
        return 0
    rec = (store.get("effort_wk") or {}).get(str(cid))
    return sum(max(0, int(v or 0)) for v in rec.values()) if isinstance(rec, dict) else 0

def remaining_units(finance_state, cid, week_idx, *, conn=None):
    return 0 if not cid else max(0, UNITS_PER_BEAT - max(_used_in(finance_state, cid, week_idx), _used_in(_conn_store(conn), cid, week_idx)))

def mark_units(finance_state, cid, week_idx, kind, n=1, *, conn=None):
    if not cid or int(n or 0) <= 0:
        return 0
    cid_s, kind_s = str(cid), PURSUIT_TO_ENDEAVOUR.get(kind, kind)
    add = min(max(0, int(n)), remaining_units(finance_state, cid_s, week_idx, conn=conn))
    targets = [t for t in (finance_state if isinstance(finance_state, dict) else None, _conn_store(conn)) if isinstance(t, dict)]
    if add <= 0 or not targets:
        return 0
    wk = int(week_idx or 0)
    for target in targets:
        if int(target.get("effort_wk_week") or 0) != wk or not isinstance(target.get("effort_wk"), dict):
            target["effort_wk_week"], target["effort_wk"] = wk, {}
        rec = target["effort_wk"].setdefault(cid_s, {})
        rec[kind_s] = int(rec.get(kind_s) or 0) + add
    return add

def mark_full(finance_state, cid, week_idx, kind, *, conn=None):
    rem = remaining_units(finance_state, cid, week_idx, conn=conn)
    return mark_units(finance_state, cid, week_idx, kind, rem, conn=conn) if rem > 0 else 0

# --- Shared economic, county-work & goal helpers ---
def _county_of_char(conn, cid):
    if conn is None or not cid:
        return ""
    r = _rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')", {"id": cid})
    home = str(r[0][0] or "") if r else ""
    if not home:
        loc = _rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
        home = str(loc[0][0] or "") if loc else ""
    if not home:
        return ""
    cache = conn.__dict__.setdefault("_sov_endeavour_co_map", {})
    if home not in cache:
        hit = _rows(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->(l:LocationNode {id: $h}) RETURN co.id ORDER BY co.id LIMIT 1", {"h": home})
        co = str(hit[0][0] or "") if hit else ""
        if not co:
            sc = _rows(conn, "MATCH (l:LocationNode {id: $h, type: 'County'}) RETURN l.id", {"h": home})
            co = str(sc[0][0] or "") if sc else ""
        cache[home] = co
    return cache[home]

def credit_work_effort(conn, econ_state, cid, county_id=None, units=1):
    """Nudge an active county industry's `worked` tally (goods, never fake coin)."""
    if not isinstance(econ_state, dict) or int(units or 0) <= 0:
        return 0
    cty = (econ_state.get("counties") or {}).get(county_id or _county_of_char(conn, cid))
    inds = [i for i in ((cty or {}).get("industries") or []) if int(i.get("level") or 0) > 0 and int(i.get("vacant_since") or 0) <= 0]
    pick = next((i for i in inds if str(i.get("master_cid") or "") == str(cid)), inds[0]) if inds else None
    if not pick or int(pick.get("worked") or 0) >= 7:
        return 0
    pick["worked"] = min(7, int(pick.get("worked") or 0) + 1)
    return 1


def advance_county_work(conn, actor_cid, fort_id="", weeks=1):
    """Advance an active county work by `weeks` weeks (normal success or triumph)."""
    if conn is None or not actor_cid or int(weeks or 0) <= 0:
        return 0
    def _run():
        from db import finance_works as fw, justice_engine
        co_ids = list(dict.fromkeys(
            [str(co) for (tid,) in _rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id", {"p": actor_cid})
             for co in fw._county_ids_of(conn, tid) if co]
            + ([str(fc)] if fort_id and (fc := justice_engine.county_of(conn, fort_id)) else [])))
        best = None
        for co in co_ids:
            blob = fw._county_blob(conn, co)
            w = fw.works_of(blob)
            cands = ([w["active"]] if isinstance(w.get("active"), dict) else []) + [x for x in (w.get("works") if isinstance(w.get("works"), list) else []) if isinstance(x, dict)]
            for c in cands:
                rem = (float(c.get("months_left") or 0) * 4.0 if c.get("months_left") is not None
                       else float(max(0, int(fw.WORKS[c["key"]]["weeks"]) - int(c.get("weeks_done") or 0))) if c.get("key") in fw.WORKS else 0.0)
                if rem > 0 and (best is None or rem > best[0]):
                    best = (rem, co, blob, w, c)
        if not best:
            return 0
        _, co, blob, w, c = best
        add_w = int(weeks)
        if c.get("key") in fw.WORKS or "weeks_done" in c:
            c["weeks_done"] = int(c.get("weeks_done") or 0) + add_w
        if c.get("months_left") is not None and add_w >= 4:
            c["months_left"] = max(0, int(c["months_left"]) - (add_w // 4))
        fw._save_works(conn, str(co), w, blob)
        return add_w
    return int(_safe("advance_county_work", _run) or 0)

def _credit_goal(finance_state, cid, pence, ym=0):
    goals = finance_state.get("soul_goals") if isinstance(finance_state, dict) else None
    g = goals.get(str(cid)) if isinstance(goals, dict) else None
    if isinstance(g, list) and len(g) >= 3 and int(pence or 0) > 0 and g[0] not in ("hoard", "keep") and int(g[1] or 0) > int(g[2] or 0):
        g[2] = min(int(g[1]), int(g[2] or 0) + int(pence))
        if ym and len(g) >= 8:
            g[7] = int(ym)

# --- Live hourly application (Idle Engine + sub-day Pastime) ---
def apply_live_unit(conn, cid, kind, *, companion_cid=None, day_ord=None,
                    now_min=None, finance_state=None, units=1, skip_stats=(),
                    allow_coin=True, econ_state=None):
    """Apply `units` live hours (1 unit = 1/6 beat), hard-capped at 6u/week."""
    kind = PURSUIT_TO_ENDEAVOUR.get(kind, kind)
    spec = ENDEAVOURS.get(kind) or ENDEAVOURS["play_pastime"]
    if conn is None or not cid:
        return {"ok": False, "capped": False, "kind": kind, "units": 0, "remaining": 0, "applied": {}}
    if now_min is None:
        now_min = int(_safe("clock", lambda: __import__("db.drama_engine", fromlist=["now_abs"]).now_abs(conn)) or 0)
    day_ord = int(day_ord) if day_ord is not None else (int(now_min) // 1440 if now_min else 0)
    week_idx = week_of(day_ord)
    n = mark_units(finance_state, cid, week_idx, kind, max(1, int(units or 1)), conn=conn)
    if n <= 0:
        return {"ok": True, "capped": True, "kind": kind, "units": 0, "remaining": 0, "applied": {}}
    skip, frac, applied = set(skip_stats or ()), n / float(UNITS_PER_BEAT), {}
    if spec.get("energy") and (e_d := int(round(spec["energy"] * frac))):
        _safe("energy", lambda: (__import__("db.needs", fromlist=["fill"]).fill(conn, cid, int(now_min), why=f"endeavour:{kind}", tag="endeavours", energy=e_d), applied.__setitem__("energy", e_d)))
    if spec.get("bed_min"):
        bm = max(30, int(round(spec["bed_min"] * frac)))
        _safe("note_bed", lambda: (__import__("db.conditions", fromlist=["note_bed"]).note_bed(conn, cid, bm, int(now_min)), applied.__setitem__("bed_min", bm)))
    if spec.get("exert"):
        _safe("note_exertion", lambda: ((cd := __import__("db.conditions", fromlist=["conditions_of", "note_exertion"])), cd.conditions_of(conn, cid) and (cd.note_exertion(conn, cid, day_ord), applied.__setitem__("exertion", True))))
    if spec.get("health") and "health" not in skip:
        row = _rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.health, 80)", {"id": cid})
        h0 = int(row[0][0]) if (row and row[0][0] is not None) else 80
        if row and (nh := max(1, min(100, h0 + max(1, int(round(spec["health"] * frac)))))) != h0:
            conn.execute("MATCH (c:Character {id: $id}) SET c.health = $v", {"id": cid, "v": nh})
            applied["health"] = nh - h0
    if spec.get("stress") and "stress" not in skip:
        s_d = int(round(spec["stress"] * frac)) or (1 if spec["stress"] > 0 else -1)
        _safe("stress", lambda: ((af := __import__("db.affect", fromlist=["feel", "comfort"])),
              af.comfort(conn, cid, spec["comfort"], now_min=int(now_min)) if (s_d < 0 and spec.get("comfort"))
              else af.feel(conn, cid, stress=s_d, now_min=int(now_min), why=f"endeavour:{kind}", tag="endeavours"),
              applied.__setitem__("stress", s_d)))
    if spec.get("piety") and "piety" not in skip:
        p_d = max(1, int(round(spec["piety"] * frac)))
        _safe("piety", lambda: (__import__("db.religion", fromlist=["grant_piety"]).grant_piety(conn, cid, p_d, reason=f"endeavour:{kind}"), applied.__setitem__("piety", p_d)))
    if (allow_coin and (spec.get("coin_d") or spec.get("spend_d"))) or (spec.get("work_effort") and isinstance(econ_state, dict)):
        def _coin():
            co = _county_of_char(conn, cid)
            if not co:
                return
            from db import econ, purse
            est = econ_state if isinstance(econ_state, dict) else econ.load_state(conn)
            dirty = False
            if spec.get("work_effort") and credit_work_effort(conn, est, cid, county_id=co, units=n):
                applied["work_effort"], dirty = 1, True
            if allow_coin and (spec.get("coin_d") or spec.get("spend_d")):
                earn = bool(spec.get("coin_d"))
                amt = max(1, int(round(spec["coin_d" if earn else "spend_d"] * frac)))
                if earn:
                    amt = min(amt, econ.folk_spare(est, co))
                src, dst = ((purse.FOLK, co), (purse.CHAR, cid)) if earn else ((purse.CHAR, cid), (purse.FOLK, co))
                paid = purse.transfer(conn, src, dst, amt, f"endeavour_{kind}", partial=True, econ_st=est) if amt > 0 else 0
                if paid > 0:
                    dirty = True
                    applied["coin_d" if earn else "spend_d"] = paid
                    if earn:
                        _credit_goal(finance_state, cid, paid)
            if dirty and not isinstance(econ_state, dict):
                econ.save_state(conn, est)
        _safe("coin", _coin)
    if companion_cid and companion_cid != cid and (spec.get("opinion") or spec.get("trust")):
        def _soc():
            from db import drama_engine as _de
            items = [x for key, tbl in (("opinion", "OPINION_OF"), ("trust", "TRUST_OF")) if spec.get(key)
                     for dv in (max(1, int(round(int(spec[key]) * frac))),)
                     for x in ((companion_cid, cid, tbl, dv), (cid, companion_cid, tbl, dv))]
            if items:
                _de.bump_edges_batch(conn, items)
                applied["social"] = len(items)
        _safe("social", _soc)
    return {"ok": True, "capped": False, "kind": kind, "units": n,
            "remaining": remaining_units(finance_state, cid, week_idx, conn=conn), "applied": applied}

# --- Wednesday weekly off-screen batch (zero LLM, <= 3 UNWINDs, zero extra saves) ---
def _pick_pair(cid, rs, ts, has_goal, sick, health, stress, piety, wk):
    if sick or health < 55:
        return None, "rest_mend", 0
    rw, rp = h01(f"wk|{cid}|{wk}|w"), h01(f"wk|{cid}|{wk}|p")
    w = ("train" if rw < 0.6 else "work_labour") if (rs & _SOLDIER_ROLES) else (
        ("study" if (rw < 0.45 and not has_goal) else "work_steward") if (rs & _CLERK_ROLES) else (
        ("study" if rw < 0.5 else "devotion") if (rs & _CLERGY_ROLES) else (
        "work_craft" if (rs & _CRAFT_ROLES or has_goal or rw < 0.45) else "work_labour")))
    p = ("rest_mend" if (stress >= 65 or "Lazy" in ts) else
         "devotion" if (("Zealous" in ts or (rs & _CLERGY_ROLES) or piety < 35) and rp < 0.55) else
         "play_social" if ("Gregarious" in ts or rp < 0.45) else "play_pastime")
    return w, p, (4 if has_goal else 3)

def weekly_offscreen_pass(conn, finance_state, econ_state, day_ord, week_idx):
    """Run ONCE weekly (Wed) inside finance_sweep.weekly. Mutates finance_state &
    econ_state in place (caller persists once); commits in <= 3 UNWINDs."""
    if conn is None or not isinstance(finance_state, dict):
        return {"skipped": True}
    wk = int(week_idx)
    if int(finance_state.get("endeavour_week") or 0) >= wk:
        return {"skipped": True, "week": wk}
    finance_state["endeavour_week"], used_map = wk, {}
    wk_match = {wk, week_of(day_ord)}
    for src in (finance_state, _conn_store(conn)):
        if isinstance(src, dict):
            if int(src.get("effort_wk_week") or 0) in wk_match:
                for c_id, rec in (src.get("effort_wk") or {}).items():
                    if isinstance(rec, dict):
                        used_map[str(c_id)] = max(used_map.get(str(c_id), 0), sum(max(0, int(v or 0)) for v in rec.values()))
            src.pop("effort_wk", None)
            src.pop("effort_wk_week", None)
    d_ord = int(day_ord)
    d_obj = datetime.date.fromordinal(max(1, d_ord))
    ym, adult_cut = d_obj.year * 12 + d_obj.month, datetime.date.fromordinal(max(1, d_ord - 14 * 365))
    rows = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND coalesce(c.outlawed, false) = false AND NOT 'Player' IN c.roles "
                 "RETURN c.id, c.dob, c.roles, coalesce(c.visible_traits, []), coalesce(c.gold, 0), coalesce(c.health, 80), coalesce(c.stress, 0), "
                 "coalesce(c.piety, 50), coalesce(c.home_id, ''), coalesce(c.sick_until_day, 0), coalesce(c.gaoled_until_day, 0), coalesce(c.is_placeholder, false) ORDER BY c.id")
    if not rows:
        return {"week": wk, "souls": 0}
    co_map = conn.__dict__.setdefault("_sov_endeavour_co_map", {})
    need_homes = sorted({str(r[8] or "") for r in rows if r[8] and str(r[8]) not in co_map})
    if need_homes:
        for loc, co in _rows(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->(l:LocationNode) WHERE l.id IN $l RETURN l.id, co.id ORDER BY l.id, co.id", {"l": need_homes}):
            co_map.setdefault(str(loc), str(co))
        for (loc,) in _rows(conn, "MATCH (l:LocationNode {type: 'County'}) WHERE l.id IN $l RETURN l.id", {"l": need_homes}):
            co_map[str(loc)] = str(loc)
    goals = finance_state.get("soul_goals") if isinstance(finance_state.get("soul_goals"), dict) else {}
    counties = (econ_state.get("counties") or {}) if isinstance(econ_state, dict) else {}
    master_ind = {str(ind.get("master_cid") or ""): ind for cty in counties.values() if isinstance(cty, dict)
                  for ind in (cty.get("industries") or []) if ind.get("master_cid") and int(ind.get("level") or 0) > 0 and int(ind.get("vacant_since") or 0) <= 0}
    from db import econ as _econ
    folk_res = {co: _econ.folk_reserve(econ_state, co) for co in counties} if counties else {}
    folk_spare = {co: _econ.folk_spare(econ_state, co) for co in counties} if counties else {}
    stat_rows, gold_rows, edge_items, by_home_social, souls_done = [], [], [], {}, 0
    for cid, dob, roles, vtraits, gold, health, stress, piety, home, sick_u, gaoled_u, is_ph in rows:
        if int(gaoled_u or 0) > d_ord or (dob is not None and (dob.date() if hasattr(dob, "date") else dob) > adult_cut):
            continue
        rem = max(0, UNITS_PER_BEAT - int(used_map.get(cid, 0)))
        if rem <= 0:
            continue
        souls_done += 1
        g_rec = goals.get(cid)
        has_goal = bool(isinstance(g_rec, list) and len(g_rec) >= 3 and g_rec[0] not in ("hoard", "keep") and int(g_rec[2] or 0) < int(g_rec[1] or 0))
        h0 = int(health) if health is not None else 80
        s0 = int(stress) if stress is not None else 0
        p0 = int(piety) if piety is not None else 50
        wk_k, pl_k, w_pref = _pick_pair(cid, {str(x) for x in (roles or [])}, {str(x) for x in (vtraits or [])}, has_goal, int(sick_u or 0) > d_ord, h0, s0, p0, wk)
        w_u, dh, ds, dp, dg = (min(rem, w_pref) if wk_k else 0), 0, 0, 0, 0
        g0, co = int(gold or 0), co_map.get(str(home or ""), "")
        for k, u in ((wk_k, w_u), (pl_k, rem - w_u)):
            if not k or u <= 0:
                continue
            sp, f = ENDEAVOURS[k], u / float(UNITS_PER_BEAT)
            dh, ds, dp = dh + int(round(int(sp.get("health") or 0) * f)), ds + int(round(int(sp.get("stress") or 0) * f)), dp + int(round(int(sp.get("piety") or 0) * f))
            if sp.get("work_effort") and cid in master_ind and int(master_ind[cid].get("worked") or 0) < 7:
                master_ind[cid]["worked"] = int(master_ind[cid].get("worked") or 0) + 1
            if co in counties and sp.get("coin_d"):
                take = min(max(1, int(round(sp["coin_d"] * f))), folk_spare.get(co, 0))
                if take > 0:
                    folk_spare[co] -= take
                    counties[co]["folk_d"] = int(counties[co].get("folk_d") or 0) - take
                    dg += take
                    _credit_goal(finance_state, cid, take, ym=ym)
            elif co in counties and sp.get("spend_d") and g0 + dg > 4:
                pay = min(max(1, int(round(sp["spend_d"] * f))), g0 + dg)
                if pay > 0:
                    counties[co]["folk_d"] = int(counties[co].get("folk_d") or 0) + pay
                    counties[co]["folk_in_acc"] = int(counties[co].get("folk_in_acc") or 0) + pay
                    folk_spare[co] = max(0, counties[co]["folk_d"] - folk_res.get(co, 0))
                    dg -= pay
            if k == "play_social" and home and not is_ph:
                by_home_social.setdefault(str(home), []).append(cid)
        nh, np_, ns = max(1, min(100, h0 + dh)), max(0, min(100, p0 + dp)), max(10 if ds < 0 and s0 >= 10 else 0, min(100, s0 + ds))
        if nh != h0 or ns != s0 or np_ != p0:
            stat_rows.append({"id": cid, "h": nh, "s": ns, "p": np_})
        if dg != 0:
            gold_rows.append({"id": cid, "g": g0 + dg})
    for home in sorted(by_home_social):
        grp = by_home_social[home]
        if len(grp) >= 2 and len(edge_items) < 160:
            i = int(h01(f"wksoc|{home}|{wk}") * len(grp)) % len(grp)
            a, b = grp[i], grp[(i + 1) % len(grp)]
            if a != b:
                edge_items.extend([(a, b, "OPINION_OF", 2), (b, a, "OPINION_OF", 2)])
    if stat_rows:
        conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.id}) SET c.health = r.h, c.stress = r.s, c.piety = r.p", {"rows": stat_rows})
    if gold_rows:
        conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.id}) SET c.gold = r.g", {"rows": gold_rows})
    if edge_items:
        __import__("db.drama_engine", fromlist=["bump_edges_batch"]).bump_edges_batch(conn, edge_items)
    return {"week": wk, "souls": souls_done, "stats": len(stat_rows), "gold": len(gold_rows), "edges": len(edge_items)}
