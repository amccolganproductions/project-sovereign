"""
feudal_dues — Feudal relief at inheritance (M2, R8) and the three customary aids (M3, R9).

1. RELIEF (M2, R8):
   When a title passes BY INHERITANCE (death_engine.resolve_succession -> post-commit
   in death_engine.kill; never on titles.transfer's grants or conquests), the new
   holder owes his liege (via db/lieges.py) RELIEF_MONTHS (3) x the title's monthly
   customary coin render for a Count, or x the monthly tribute sent up for a Duke.
   A King has no liege and owes nothing.
   Paid at once TITLE -> TITLE through purse.transfer as far as the chest holds;
   any unpaid remainder is stored in finance_state["relief_due"][title_id] =
   {"liege_tid", "owed_d", "inst_d" (ceil(owed / 12)), "since"} for the monthly
   finance step to collect in 12 instalments via relief_instalments(state, title_ids).
   A liege who forgives relief (NPC: high compassion, or the heir is his kin) gains
   the heir's opinion; an heir who still owes after 12 months loses the liege's.

2. CUSTOMARY AIDS (M3, R9):
   Three occasions in a lord's life, each asked ONCE (keyed in finance_state["aids_asked"]):
     - Knighting / coming of age of the eldest son / heir:
       `ask_aid(conn, lord_cid, "knighting", key, day)` for the player's dubbed heir;
       `aid_occasions_due(conn, day)` for NPC lords when their heir comes of age at 16.
     - Marriage of the eldest daughter (her FIRST marriage only):
       `on_wedding_aid` inside `feasts._on_wedding` before the dowry,
       key `aid_marry|{payer}|{bride}`.
     - Ransom of the lord's body:
       `on_ransom_aid` when the ransom is DEMANDED at capture in `dungeon.py`,
       key `aid_ransom|{cid}|{captivity_day}`, never when it is paid.
   Each direct vassal title pays AID_SHARE (0.10) of its chest above its reserve;
   a vassal at or under reserve pays nothing and minds more. Each named member of
   the lord's household and council whose purse holds more than 6 months of his own
   wage gives AID_GIFT_SHARE (0.10) of the excess. Every coin moves through
   purse.transfer to the lord's top title.
"""
import datetime
import zlib

from db import ages
from db import finance_model as fm
from db import lieges
from db import purse

# --- M2: Feudal relief constants (sim-tuned) ---------------------------------
RELIEF_MONTHS = 3
RELIEF_INSTALMENTS = 12
RELIEF_DEFAULT_DAYS = 360
RELIEF_FORGIVE_COMPASSION = 65
RELIEF_KIN_GREED_MAX = 30
RELIEF_FORGIVE_OPINION = 10
RELIEF_DEFAULT_OPINION = -10

# --- M3: Customary aids constants (sim-tuned) --------------------------------
AID_SHARE = 0.10
AID_GIFT_SHARE = 0.10
AID_WAGE_MONTHS = 6
AID_GREED_ALWAYS = 30
AID_RARE_P = 0.15
AID_BASE_P = 0.65
AID_PAYER_OPINION = -3
AID_UNDER_RESERVE_OPINION = -8


def h01(key: str) -> float:
    """Deterministic keyed hash in [0, 1)."""
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _rows(conn, query: str, params: dict | None = None) -> list:
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query: str, params: dict | None = None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _day_ord(conn, day=None) -> int:
    if isinstance(day, datetime.date):
        return day.toordinal()
    if day is not None:
        return int(day)
    r = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = r[0] if r and r[0] is not None else datetime.date(1066, 1, 1)
    return d.toordinal() if isinstance(d, datetime.date) else int(d)


def _date_of(conn, day=None) -> datetime.date:
    if isinstance(day, datetime.date):
        return day
    if day is not None:
        return datetime.date.fromordinal(int(day))
    r = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = r[0] if r and r[0] is not None else datetime.date(1066, 1, 1)
    return d if isinstance(d, datetime.date) else datetime.date.fromordinal(int(d))


def _bump_opinion(conn, frm: str, to: str, delta: int) -> None:
    """Adjust `frm`'s OPINION_OF `to` by `delta` via drama_engine._bump_edge."""
    if not frm or not to or frm == to or not int(delta):
        return
    try:
        if frm == lieges.player_id(conn):
            return
        from db import drama_engine as de
        de._bump_edge(conn, frm, to, "OPINION_OF", int(delta))
    except Exception:
        pass


def _is_kin(conn, a_cid: str, b_cid: str) -> bool:
    """True when `a_cid` and `b_cid` are close blood or marriage kin (parent,
    child, sibling, spouse, grandparent/grandchild, aunt/uncle/niece/nephew)."""
    if not a_cid or not b_cid or a_cid == b_cid:
        return False

    def _step(cid: str) -> set[str]:
        s: set[str] = set()
        for (p,) in _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(:Character {id: $c}) "
                                "RETURN p.id ORDER BY p.id", {"c": cid}):
            if p:
                s.add(p)
        for (k,) in _rows(conn, "MATCH (:Character {id: $c})-[:IS_PARENT_OF]->(k:Character) "
                                "RETURN k.id ORDER BY k.id", {"c": cid}):
            if k:
                s.add(k)
        for (sp,) in _rows(conn, "MATCH (:Character {id: $c})-[:MARRIED_TO]-(s:Character) "
                                 "RETURN s.id ORDER BY s.id", {"c": cid}):
            if sp:
                s.add(sp)
        return s

    first = _step(a_cid)
    if b_cid in first:
        return True
    for mid in list(first):
        if b_cid in _step(mid):
            return True
    return False


def _values_of(conn, cid: str) -> dict:
    if not cid:
        return {}
    try:
        from db import temperament
        return temperament.values_of(conn, cid) or {}
    except Exception:
        return {}


# ===========================================================================
# M2 — FEUDAL RELIEF
# ===========================================================================

def relief_amount(conn, title_id: str, *, state: dict | None = None) -> int:
    """RELIEF_MONTHS (3) x the title's monthly customary coin render for a Count,
    or x the monthly tribute it sends up for a Duke. 0 when the title has no liege."""
    if not title_id:
        return 0
    liege_tid = lieges.title_liege(conn, title_id)
    if not liege_tid or liege_tid == title_id:
        return 0
    from db import finance_engine as fe
    st = state if state is not None else fe._load_state(conn)
    titles, lieges_map, demesne = fe._bulk_world(conn)
    info = titles.get(title_id)
    if not info:
        return 0
    stw_map = (st or {}).get("steward") or {}

    def _customary_coin(tid: str) -> int:
        drow = demesne.get(tid)
        if not drow:
            return 0
        snap = stw_map.get(tid) or {"stw": 8}
        _tot, coin, _k, _h = fe._render_month(tid, drow, 1066, 6, "customary", snap.get("stw", 8))
        return max(0, int(coin))

    tier = str(info.get("tier") or "")
    if tier == "Count":
        monthly = _customary_coin(title_id)
        return int(RELIEF_MONTHS * monthly)

    # Duke (or intermediate vassal title): estimate the monthly tribute it sends up
    # from state["npc_intake"] x TRIBUTE_UP_PCT, or from its vassal counties' customary
    # tribute when npc_intake has not yet been recorded. Never mutates engine dicts.
    npc_intake = (st or {}).get("npc_intake") or {}
    rec_intake = npc_intake.get(title_id)
    if rec_intake is not None and float(rec_intake) > 0:
        monthly = int(round(float(rec_intake) * float(fm.TRIBUTE_UP_PCT)))
    else:
        holder = info.get("holder")
        gross = 0
        for tid, t in titles.items():
            if t.get("tier") != "Count" or tid not in demesne:
                continue
            if holder and t.get("holder") == holder:
                gross += _customary_coin(tid)
            elif lieges_map.get(tid) == title_id:
                gross += int(round(_customary_coin(tid) * float(fm.TRIBUTE_PCT)))
        monthly = int(round(max(0, gross) * float(fm.TRIBUTE_UP_PCT)))
    return int(RELIEF_MONTHS * max(0, monthly))


def should_forgive_relief(conn, liege_cid: str, heir_cid: str, *, vals: dict | None = None) -> bool:
    """True when an NPC liege forgives relief: high compassion (and not greedy),
    or the heir is his close kin (and the liege is not greedy)."""
    if not liege_cid or not heir_cid or liege_cid == heir_cid:
        return False
    if liege_cid == lieges.player_id(conn):
        return False
    v = vals if vals is not None else _values_of(conn, liege_cid)
    greed = int(v.get("greed", 0) or 0)
    comp = int(v.get("compassion", 0) or 0)
    if _is_kin(conn, liege_cid, heir_cid) and greed < RELIEF_KIN_GREED_MAX:
        return True
    if comp >= RELIEF_FORGIVE_COMPASSION and greed <= 0:
        return True
    return False


def _relief_deed(conn, heir, liege, pence, forgiven, d_ord):
    """Mint the relief deed and, if the PLAYER is the heir paying it or the liege
    receiving it (or forgiving it), have his steward report it - a word, never a
    toast. Post-commit callers only."""
    if not heir or not liege:
        return
    try:
        from db import life_deeds, word
        did = life_deeds.relief(conn, heir, liege, pence, forgiven, d_ord)
        pid = life_deeds._player(conn)
        if not pid or pid not in (heir, liege):
            return
        if forgiven:
            fact = (f"{word.tok(liege)} has forgiven {word.tok(heir)} the relief "
                    f"on an inheritance.")
        else:
            if int(pence or 0) <= 0:
                return
            fact = (f"{word.tok(heir)} has paid {word.tok(liege)} the relief on "
                    f"an inheritance, {fm.fmt_lsd(int(pence))}.")
        seat = word.seat_of(conn, pid) or ""
        life_deeds.tell_player(conn, "relief", [fact], seat, deed_id=did,
                               bearer=word.steward_of(conn, seat), scope="household")
    except Exception as exc:
        print(f"[relief] deed/word skipped: {exc}")


def levy_relief(conn, title_id: str, heir_cid: str, day, *,
                state: dict | None = None, forgive: bool | None = None) -> dict:
    """Levy feudal relief when `title_id` passes by inheritance to `heir_cid`.
    Paid at once TITLE -> TITLE via purse.transfer as far as the chest holds;
    any remainder is recorded in finance_state['relief_due'][title_id]."""
    from db import finance_engine as fe
    own_state = state is None
    st = fe._load_state(conn) if own_state else state
    d_ord = _day_ord(conn, day)

    if not title_id or not heir_cid:
        return {"ok": False, "relief_d": 0, "paid_d": 0, "owed_d": 0,
                "forgiven": False, "liege_tid": ""}

    liege_tid = lieges.title_liege(conn, title_id)
    if not liege_tid or liege_tid == title_id:
        return {"ok": True, "relief_d": 0, "paid_d": 0, "owed_d": 0,
                "forgiven": False, "liege_tid": ""}

    liege_cid = lieges.holder_of(conn, liege_tid)
    if liege_cid and liege_cid == heir_cid:
        return {"ok": True, "relief_d": 0, "paid_d": 0, "owed_d": 0,
                "forgiven": False, "liege_tid": liege_tid}

    relief = relief_amount(conn, title_id, state=st)
    if relief <= 0:
        return {"ok": True, "relief_d": 0, "paid_d": 0, "owed_d": 0,
                "forgiven": False, "liege_tid": liege_tid}

    do_forgive = bool(forgive) if forgive is not None else should_forgive_relief(
        conn, liege_cid or "", heir_cid
    )
    due_map = st.setdefault("relief_due", {})
    if do_forgive:
        due_map.pop(title_id, None)
        if liege_cid:
            _bump_opinion(conn, heir_cid, liege_cid, RELIEF_FORGIVE_OPINION)
        if own_state:
            fe._save_state(conn, st)
        if liege_cid:
            _relief_deed(conn, heir_cid, liege_cid, relief, True, d_ord)
        return {"ok": True, "relief_d": relief, "paid_d": 0, "owed_d": 0,
                "forgiven": True, "liege_tid": liege_tid}

    paid = purse.transfer(
        conn,
        ("title", title_id),
        ("title", liege_tid),
        relief,
        "feudal relief",
        partial=True,
        key=f"relief|{title_id}|{heir_cid}|{d_ord}",
        day_ord=d_ord,
    )
    owed = max(0, int(relief) - int(paid))
    if owed > 0:
        inst_d = (owed + RELIEF_INSTALMENTS - 1) // RELIEF_INSTALMENTS
        due_map[title_id] = {
            "liege_tid": liege_tid,
            "owed_d": int(owed),
            "inst_d": int(inst_d),
            "since": int(d_ord),
        }
    else:
        due_map.pop(title_id, None)

    if own_state:
        fe._save_state(conn, st)
    if liege_cid and int(paid) > 0:
        _relief_deed(conn, heir_cid, liege_cid, int(paid), False, d_ord)
    return {
        "ok": True,
        "relief_d": int(relief),
        "paid_d": int(paid),
        "owed_d": int(owed),
        "forgiven": False,
        "liege_tid": liege_tid,
    }


def forgive_relief(conn, title_id: str, day=None, *, state: dict | None = None) -> dict:
    """Forgive any pending relief on `title_id` and grant the liege the heir's opinion."""
    from db import finance_engine as fe
    own_state, st = state is None, fe._load_state(conn) if state is None else state
    rec = st.setdefault("relief_due", {}).pop(title_id, None) or {}
    owed_d = int(rec.get("owed_d") or 0)
    liege_tid = str(rec.get("liege_tid") or lieges.title_liege(conn, title_id) or "")
    liege_cid, heir_cid = (lieges.holder_of(conn, liege_tid) if liege_tid else None), (lieges.holder_of(conn, title_id) if title_id else None)
    if owed_d <= 0:
        if own_state and rec: fe._save_state(conn, st)
        return {"ok": False, "reason": "no_relief_due", "title_id": title_id, "liege_tid": liege_tid, "forgiven_d": 0}
    if heir_cid and liege_cid: _bump_opinion(conn, heir_cid, liege_cid, RELIEF_FORGIVE_OPINION)
    if own_state: fe._save_state(conn, st)
    if heir_cid and liege_cid: _relief_deed(conn, heir_cid, liege_cid, 0, True, _day_ord(conn, day))
    return {"ok": True, "title_id": title_id, "liege_tid": liege_tid, "forgiven_d": owed_d}


def player_reliefs_due(conn, pid: str, *, state: dict | None = None) -> list[dict]:
    """Pure reader: pending relief_due entries owed by vassals to player `pid`."""
    if not pid: return []
    from db import finance_engine as fe
    st = state if state is not None else fe._load_state(conn)
    out: list[dict] = []
    for tid, rec in sorted(((st or {}).get("relief_due") or {}).items()):
        if not isinstance(rec, dict) or rec.get("player_stance") == "collect": continue
        owed_d, liege_tid = int(rec.get("owed_d") or 0), str(rec.get("liege_tid") or "")
        heir_cid = lieges.holder_of(conn, tid) if (owed_d > 0 and liege_tid and lieges.holder_of(conn, liege_tid) == pid) else None
        if not heir_cid or heir_cid == pid: continue
        trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.name, t.id)", {"t": tid})
        inst_d = int(rec.get("inst_d") or (owed_d + RELIEF_INSTALMENTS - 1) // RELIEF_INSTALMENTS)
        out.append({"title_id": tid, "title_name": str(trow[0]) if trow else tid, "liege_tid": liege_tid,
                    "heir_cid": heir_cid, "owed_d": owed_d, "inst_d": min(owed_d, max(1, inst_d)), "since": int(rec.get("since") or 0)})
    return out


def collect_relief(conn, title_id: str, day=None, *, state: dict | None = None) -> dict:
    """Confirm instalment collection on `title_id`, collecting this month's instalment coin-conservingly."""
    from db import finance_engine as fe
    own_state, st = state is None, fe._load_state(conn) if state is None else state
    due_map = st.setdefault("relief_due", {})
    rec = due_map.get(title_id)
    if not isinstance(rec, dict) or int(rec.get("owed_d") or 0) <= 0:
        return {"ok": False, "reason": "no_relief_due", "title_id": title_id, "paid_d": 0, "owed_d": 0}
    liege_tid, d = str(rec.get("liege_tid") or lieges.title_liege(conn, title_id) or ""), _date_of(conn, day)
    d_ord, mkey = d.toordinal(), f"{d.year:04d}-{d.month:02d}"
    m_ord, inst_rows = datetime.date(d.year, d.month, 1).toordinal(), relief_instalments(st, [title_id])
    amt = 0 if rec.get("last_inst_m") == mkey else (int(inst_rows[0][2]) if inst_rows else 0)
    paid = int(purse.transfer(conn, ("title", title_id), ("title", liege_tid), amt, "feudal relief instalment",
                              partial=True, key=f"relief_inst|{title_id}|{mkey}", day_ord=m_ord) or 0) if (amt > 0 and liege_tid) else 0
    owed_left = max(0, int(rec.get("owed_d") or 0) - paid)
    if owed_left <= 0: due_map.pop(title_id, None)
    else:
        rec["owed_d"], rec["player_stance"] = owed_left, "collect"
        if paid > 0: rec["last_inst_m"] = mkey
    if own_state: fe._save_state(conn, st)
    if paid > 0 and liege_tid:
        hc, lc = lieges.holder_of(conn, title_id), lieges.holder_of(conn, liege_tid)
        if hc and lc:
            try: from db import life_deeds; life_deeds.relief(conn, hc, lc, paid, False, d_ord)
            except Exception as exc: print(f"[relief] deed skipped: {exc}")
    return {"ok": True, "title_id": title_id, "liege_tid": liege_tid, "paid_d": paid, "owed_d": owed_left}


def on_succession(conn, successions: list, day, *, state: dict | None = None) -> list[dict]:
    """Post-commit hook from death_engine.kill: levy relief on each inherited title."""
    if not successions:
        return []
    from db import finance_engine as fe
    own_state = state is None
    st = fe._load_state(conn) if own_state else state
    out = []
    for s in successions:
        tid = s.get("title_id") or ""
        heir = s.get("successor_id") or ""
        if not tid or not heir:
            continue
        out.append(levy_relief(conn, tid, heir, day, state=st))
    if own_state:
        fe._save_state(conn, st)
    return out


def relief_instalments(state: dict, title_ids=None) -> list[tuple[str, str, int]]:
    """Pure reader for the monthly finance step:
    returns [(payer_tid, liege_tid, amount), ...] for titles with relief_due."""
    due_map = (state or {}).get("relief_due") or {}
    if not due_map:
        return []
    if title_ids is None:
        keys = sorted(due_map.keys())
    else:
        allowed = set(title_ids)
        keys = [k for k in sorted(due_map.keys()) if k in allowed]
    withheld = (state or {}).get("plot_withheld_dues") or {}
    cur_day = int((state or {}).get("day") or 0)
    out: list[tuple[str, str, int]] = []
    for payer_tid in keys:
        rec = due_map.get(payer_tid) or {}
        liege_tid = str(rec.get("liege_tid") or "")
        owed = int(rec.get("owed_d") or 0)
        if not liege_tid or owed <= 0:
            continue
        inst = int(rec.get("inst_d") or 0)
        if inst <= 0:
            inst = (owed + RELIEF_INSTALMENTS - 1) // RELIEF_INSTALMENTS
        amount = min(owed, inst)
        # a plot that withholds dues (plot_strike.sync_withheld_dues_state prunes expired windows daily)
        w_rec = (withheld.get(liege_tid) or {}).get(f"title:{payer_tid}")
        # (a replayed month, or a morning the sync has not yet run, may meet an
        # expired window: it binds only up to its own until_day)
        if w_rec and (cur_day <= 0 or not w_rec.get("until_day")
                      or cur_day <= int(w_rec["until_day"])):
            amount = int(round(amount * float(w_rec.get("mult", 1.0))))
        if amount > 0:
            out.append((payer_tid, liege_tid, int(amount)))
    return out


def check_relief_defaults(conn, state: dict, day) -> list[str]:
    """An heir who still owes relief after 12 months (360 days) loses the liege's opinion."""
    due_map = (state or {}).get("relief_due") or {}
    if not due_map:
        return []
    d_ord = _day_ord(conn, day)
    penalized: list[str] = []
    for tid in sorted(due_map.keys()):
        rec = due_map.get(tid) or {}
        owed = int(rec.get("owed_d") or 0)
        since = int(rec.get("since") or 0)
        if owed <= 0 or rec.get("default_penalized"):
            continue
        if d_ord - since >= RELIEF_DEFAULT_DAYS:
            rec["default_penalized"] = True
            liege_tid = str(rec.get("liege_tid") or "")
            liege_cid = lieges.holder_of(conn, liege_tid) if liege_tid else None
            heir_cid = lieges.holder_of(conn, tid)
            if liege_cid and heir_cid:
                _bump_opinion(conn, liege_cid, heir_cid, RELIEF_DEFAULT_OPINION)
            penalized.append(tid)
    return penalized


# ===========================================================================
# M3 — THE CUSTOMARY AIDS
# ===========================================================================

def should_ask_aid(conn, lord_cid: str, key: str, vals: dict | None = None) -> bool:
    """Temperament gate for NPC lords: greed >= 30 always asks; compassion > greed
    rarely asks (keyed roll); otherwise asks by keyed base roll."""
    if not lord_cid:
        return False
    if lord_cid == lieges.player_id(conn):
        return True
    v = vals if vals is not None else _values_of(conn, lord_cid)
    greed = int(v.get("greed", 0) or 0)
    comp = int(v.get("compassion", 0) or 0)
    if greed >= AID_GREED_ALWAYS:
        return True
    if comp > greed:
        return h01(f"aid_ask|{lord_cid}|{key}") < AID_RARE_P
    return h01(f"aid_ask|{lord_cid}|{key}") < AID_BASE_P


def _direct_vassal_titles(conn, lord_cid: str) -> list[tuple[str, str, str]]:
    """Direct vassal titles of `lord_cid` via db/lieges.py:
    [(vassal_tid, vassal_tier, vassal_holder_cid), ...] in vassal_tid order."""
    lord_tids = {
        r[0] for r in _rows(
            conn,
            "MATCH (:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id ORDER BY t.id",
            {"c": lord_cid},
        ) if r and r[0]
    }
    if not lord_tids:
        return []
    candidates = _rows(
        conn,
        "MATCH (vt:TitleNode)-[:DE_FACTO_VASSAL_OF]->(lt:TitleNode) "
        "WHERE lt.id IN $ids "
        "RETURN DISTINCT vt.id, coalesce(vt.tier, 'Count') ORDER BY vt.id",
        {"ids": sorted(lord_tids)},
    )
    out: list[tuple[str, str, str]] = []
    for vt_id, vt_tier in candidates:
        if not vt_id or vt_id in lord_tids:
            continue
        parent_tid = lieges.title_liege(conn, vt_id)
        if parent_tid not in lord_tids:
            continue
        v_holder = lieges.holder_of(conn, vt_id) or ""
        if v_holder == lord_cid:
            continue
        out.append((vt_id, str(vt_tier or "Count"), v_holder))
    return out


def _vassal_reserve(conn, vt_id: str, vt_tier: str, v_holder: str,
                    state: dict, strengths: dict) -> int:
    """Reserve for direct vassal title `vt_id` using ruler_ai.reserve_of."""
    from db import feasts, ruler_ai
    vals = _values_of(conn, v_holder) if v_holder else {}
    rec = ((((state or {}).get("ruler_ai") or {}).get("rulers") or {}).get(vt_id) or {})
    intake = [int(x) for x in (rec.get("intake") or [])]
    if intake:
        income = max(0, intake[-1])
    else:
        h = {"cid": v_holder, "top": vt_id, "rank": vt_tier or "Count", "titles": [vt_id]}
        income = feasts.income_estimate(h, state)
    war_chest = ruler_ai.war_chest_of(
        int(strengths.get(vt_id, 0) or 0),
        ruler_ai.chest_goal_of(state, vt_id),
    )
    return int(ruler_ai.reserve_of(vals, income, 0, war_chest))


def _household_and_council_wages(conn, lord_cid: str, top_tid: str,
                                 state: dict, econ_st: dict | None = None) -> dict[str, int]:
    """Named members of `lord_cid`'s household and council -> monthly wage in pence,
    using wages_pay's read_book(conn, state, econ, specs), COUNCIL_FEE and rate_of."""
    from db import finance_engine as fe, wages_pay
    from db.household_generator import role_key_of
    wages: dict[str, int] = {}
    fort_id = fe._seat_fort(conn, top_tid) or ""
    t_row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.tier, 'Count')", {"t": top_tid})
    tier = str(t_row[0] or "Count") if t_row else "Count"
    spec = {
        "holder": lord_cid,
        "title": top_tid,
        "is_player": bool(lord_cid == lieges.player_id(conn)),
        "tier_n": int(fm.HOUSEHOLD_TIER.get(tier, 2)),
        "seat": fort_id,
        "county": "",
        "line": {},
        "knights_billed": False,
        "guard_delta": 0,
        "guard_quota": 0,
        "counties": [],
        "castles": [],
    }
    try:
        book = wages_pay.read_book(conn, state, econ_st or {}, [spec])
        plan = (book or {}).get(lord_cid) or {}
        for cid, entry in (plan.get("named") or {}).items():
            w = int(entry.get("due") or 0) + int(entry.get("line") or 0)
            if cid and cid != lord_cid and w > 0:
                wages[cid] = max(wages.get(cid, 0), w)
    except Exception:
        pass

    # Seated councillors of `lord_cid`.
    for (cid,) in _rows(
        conn,
        "MATCH (c:Character) WHERE c.council_of = $c "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"c": lord_cid},
    ):
        if cid and cid != lord_cid:
            wages[cid] = max(wages.get(cid, 0), int(wages_pay.COUNCIL_FEE))

    # Seat fort staff (walking CONTAINS*1..2 per Kuzu Law #3) in case a soul sits
    # at the seat fort without home_id set yet.
    if fort_id:
        for q in (
            "MATCH (f:LocationNode {id: $f})<-[:LOCATED_IN]-(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.roles ORDER BY c.id",
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->(:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id, c.roles ORDER BY c.id",
        ):
            for cid, roles in _rows(conn, q, {"f": fort_id}):
                if not cid or cid == lord_cid or cid in wages:
                    continue
                rkey = role_key_of(roles or [])
                if not rkey:
                    continue
                w = int(wages_pay.rate_of(rkey) or 0)
                if w > 0:
                    wages[cid] = w
    return wages


# What the customary aid is FOR, as a noun phrase (memory law: facts are nouns).
AID_OCCASION_NOUN = {"knighting": "the heir's knighting",
                     "marriage": "the eldest daughter's marriage",
                     "ransom": "a ransom"}


def _aid_deed(conn, lord_cid, occasion, d_ord, vassal_payers, household_payers,
              vassal_titles):
    """Mint `aid_asked` (coin WAS asked) and, if the player was asked - a direct
    vassal who paid, or a household member who gave - a letter from the asking
    lord (word, never a toast). Post-commit callers only."""
    try:
        from db import life_deeds, word
        noun = AID_OCCASION_NOUN.get(str(occasion), "a customary occasion")
        askers = [vassal_titles.get(t) for t, _p in vassal_payers if vassal_titles.get(t)]
        askers += [c for c, _p in household_payers]
        did = life_deeds.aid_asked(conn, lord_cid, noun, d_ord, askers=askers)
        pid = life_deeds._player(conn)
        if not pid or pid == lord_cid:
            return
        asked = ([p for t, p in vassal_payers if vassal_titles.get(t) == pid]
                 + [p for c, p in household_payers if c == pid])
        if not asked:
            return
        mine = sum(asked)
        if mine > 0:
            fact = (f"{word.tok(lord_cid)} has asked the customary aid for {noun}, "
                    f"and it falls on the player to give {fm.fmt_lsd(int(mine))}.")
        else:
            # asked, but too poor to give (ask_aid records his share as 0): he still
            # hears he was asked (OPEN_ITEMS OI-2165)
            fact = (f"{word.tok(lord_cid)} has asked the customary aid for {noun}; "
                    "it fell on the player too, but his chest could not spare it "
                    "and nothing was taken.")
        life_deeds.tell_player(conn, "aid_asked", [fact], life_deeds.location_of(conn, lord_cid),
                               deed_id=did, sender=lord_cid, scope="auto",
                               bearer=word.steward_of(conn, word.seat_of(conn, pid) or ""))
    except Exception as exc:
        print(f"[aid] deed/word skipped: {exc}")


def ask_aid(conn, lord_cid: str, occasion: str, key: str, day, *,
            state: dict | None = None, econ_st: dict | None = None,
            by_temper: bool = False) -> dict:
    """Levy a customary aid for `lord_cid` on `occasion` ('knighting' | 'marriage' | 'ransom'),
    keyed by `key` so each occasion is asked at most once.
    All coin moves through purse.transfer to `lord_cid`'s top title."""
    from db import finance_engine as fe, ruler_ai
    own_state = state is None
    st = fe._load_state(conn) if own_state else state
    d_ord = _day_ord(conn, day)

    if not lord_cid or not key:
        return {"ok": False, "reason": "invalid", "total_d": 0, "vassal_d": 0, "household_d": 0}

    asked = st.setdefault("aids_asked", {})
    if key in asked:
        return {"ok": False, "reason": "already_asked", "total_d": 0,
                "vassal_d": 0, "household_d": 0}

    top_tid = lieges.top_title(conn, lord_cid)
    if not top_tid:
        return {"ok": False, "reason": "no_title", "total_d": 0, "vassal_d": 0, "household_d": 0}

    if by_temper and not should_ask_aid(conn, lord_cid, key):
        return {"ok": False, "reason": "declined_by_temper", "total_d": 0,
                "vassal_d": 0, "household_d": 0}

    try:
        titles, lieges_map, _demesne = fe._bulk_world(conn)
        strengths = ruler_ai.realm_strengths(titles, lieges_map)
    except Exception:
        strengths = {}

    vassal_d = 0
    vassal_payers: list[tuple[str, int]] = []
    _vassal_holders: dict[str, str] = {}      # vassal title -> its holder (for the aid's word)
    for vt_id, vt_tier, v_holder in _direct_vassal_titles(conn, lord_cid):
        _vassal_holders[vt_id] = v_holder or ''

        chest = purse.balance(conn, ("title", vt_id))
        reserve = _vassal_reserve(conn, vt_id, vt_tier, v_holder, st, strengths)
        if chest > reserve:
            due = int(round((chest - reserve) * AID_SHARE))
            if due > 0 and v_holder:
                from db import plot_strike
                mult = plot_strike.withheld_dues_mult(conn, v_holder, lord_cid, d_ord)
                if mult < 1.0:
                    raw_due, due = due, int(round(due * mult))
                    plot_strike.note_withheld_aid(conn, v_holder, lord_cid, raw_due - due, occasion, d_ord)
                    # note_withheld_aid saved its own copy of the state; carry its record into ours,
                    # or the save at the end of this call (or the caller's) would erase it
                    st["plot_withheld_aids"] = (fe._load_state(conn) or {}).get("plot_withheld_aids") or []
            if due > 0:
                paid = purse.transfer(
                    conn,
                    ("title", vt_id),
                    ("title", top_tid),
                    due,
                    f"customary aid ({occasion})",
                    partial=True,
                    key=f"{key}|v|{vt_id}",
                    day_ord=d_ord,
                    econ_st=econ_st,
                )
                vassal_d += int(paid)
                vassal_payers.append((vt_id, int(paid)))
                if v_holder and paid > 0:
                    _bump_opinion(conn, v_holder, lord_cid, AID_PAYER_OPINION)
            elif v_holder:
                _bump_opinion(conn, v_holder, lord_cid, AID_UNDER_RESERVE_OPINION)
        else:
            vassal_payers.append((vt_id, 0))
            if v_holder:
                _bump_opinion(conn, v_holder, lord_cid, AID_UNDER_RESERVE_OPINION)

    household_d = 0
    household_payers: list[tuple[str, int]] = []
    wages = _household_and_council_wages(conn, lord_cid, top_tid, st, econ_st=econ_st)
    for cid in sorted(wages.keys()):
        wage = int(wages[cid])
        if wage <= 0:
            continue
        threshold = AID_WAGE_MONTHS * wage
        bal = purse.balance(conn, ("char", cid))
        if bal > threshold:
            gift = int(round((bal - threshold) * AID_GIFT_SHARE))
            if gift > 0:
                from db import plot_strike
                gift = int(round(gift * plot_strike.withheld_dues_mult(conn, cid, lord_cid, d_ord)))
            if gift > 0:
                paid = purse.transfer(
                    conn,
                    ("char", cid),
                    ("title", top_tid),
                    gift,
                    f"customary aid ({occasion})",
                    partial=True,
                    key=f"{key}|h|{cid}",
                    day_ord=d_ord,
                    econ_st=econ_st,
                )
                if paid > 0:
                    household_d += int(paid)
                    household_payers.append((cid, int(paid)))
                    _bump_opinion(conn, cid, lord_cid, AID_PAYER_OPINION)

    total_d = vassal_d + household_d
    # the player asked but too poor to give still hears he was asked (OI-2165), even
    # when no one else paid either
    _pid_asked = False
    _pid_a = ""
    try:
        from db import life_deeds as _ld_aid
        _pid_a = _ld_aid._player(conn) or ""
        _pid_asked = bool(_pid_a) and _pid_a != lord_cid and any(
            _vassal_holders.get(t) == _pid_a for t, _p in vassal_payers)
    except Exception:
        _pid_asked = False
    if total_d > 0 or _pid_asked or (bool(_pid_a) and lord_cid == _pid_a and bool(vassal_payers)):
        _aid_deed(conn, lord_cid, occasion, d_ord, vassal_payers, household_payers,
                  _vassal_holders)
    if isinstance(st.get("player_aids_due"), dict):
        st["player_aids_due"].pop(key, None)
    asked[key] = {
        "lord_cid": lord_cid,
        "title_id": top_tid,
        "occasion": str(occasion),
        "day": int(d_ord),
        "total_d": int(total_d),
        "vassal_d": int(vassal_d),
        "household_d": int(household_d),
    }
    if own_state:
        fe._save_state(conn, st)
    return {
        "ok": True,
        "key": key,
        "title_id": top_tid,
        "occasion": str(occasion),
        "total_d": int(total_d),
        "vassal_d": int(vassal_d),
        "household_d": int(household_d),
        "vassals": vassal_payers,
        "household": household_payers,
    }


def _is_eldest_daughter_first_marriage(conn, payer: str, bride: str, groom: str,
                                       state: dict) -> bool:
    """True when `bride` is `payer`'s eldest daughter and this is her first marriage."""
    if not payer or not bride:
        return False
    # Must be a female child of `payer`.
    row = _one(
        conn,
        "MATCH (:Character {id: $p})-[:IS_PARENT_OF]->(b:Character {id: $b}) "
        "RETURN coalesce(b.gender, '')",
        {"p": payer, "b": bride},
    )
    if not row or str(row[0]) != "Female":
        return False

    # Must be the eldest daughter of `payer` (earliest dob, tie-broken by id).
    daughters = _rows(
        conn,
        "MATCH (:Character {id: $p})-[:IS_PARENT_OF]->(d:Character) "
        "WHERE coalesce(d.gender, '') = 'Female' "
        "RETURN d.id, d.dob, coalesce(d.is_dead, false) "
        "ORDER BY d.dob ASC, d.id ASC",
        {"p": payer},
    )
    living = [r[0] for r in daughters if r and (not r[2] or r[0] == bride)]
    if not living or living[0] != bride:
        return False

    # Must be her FIRST marriage: not previously recorded in wed_daughters or aids_asked,
    # no WIDOW_OF edge, and no MARRIED_TO edge to anyone other than `groom`.
    wed_daughters = (state or {}).get("wed_daughters") or {}
    if bride in wed_daughters:
        return False
    asked = (state or {}).get("aids_asked") or {}
    if any(k.startswith(f"aid_marry|{payer}|") for k in asked):
        return False
    widow = _one(
        conn,
        "MATCH (:Character {id: $b})-[:WIDOW_OF]->(w:Character) RETURN w.id ORDER BY w.id LIMIT 1",
        {"b": bride},
    )
    if widow:
        return False
    other_sp = _one(
        conn,
        "MATCH (:Character {id: $b})-[:MARRIED_TO]-(s:Character) "
        "WHERE s.id <> $g RETURN s.id ORDER BY s.id LIMIT 1",
        {"b": bride, "g": groom or ""},
    )
    if other_sp:
        return False
    return True


def on_wedding_aid(conn, payer: str, bride: str, groom: str, day, *,
                   state: dict | None = None, econ_st: dict | None = None) -> dict:
    """Hook called inside feasts._on_wedding BEFORE the dowry: asks the marriage aid
    (`aid_marry|{payer}|{bride}`) if `bride` is `payer`'s eldest daughter and this is
    her first marriage. Always records `bride` in `state['wed_daughters']` afterwards so
    a second marriage of the same daughter never qualifies."""
    from db import finance_engine as fe
    own_state = state is None
    st = fe._load_state(conn) if own_state else state
    d_ord = _day_ord(conn, day)

    qualifies = _is_eldest_daughter_first_marriage(conn, payer, bride, groom, st)
    if bride:
        st.setdefault("wed_daughters", {})[bride] = int(d_ord)

    if not qualifies:
        if own_state:
            fe._save_state(conn, st)
        return {"ok": False, "reason": "not_eldest_first_marriage", "total_d": 0}

    key = f"aid_marry|{payer}|{bride}"
    if payer and payer == lieges.player_id(conn):
        _queue_player_aid(st, "marriage", key, d_ord, bride or "")
        if own_state: fe._save_state(conn, st)
        return {"ok": False, "reason": "player_asks_by_chip", "total_d": 0, "key": key}
    res = ask_aid(conn, payer, "marriage", key, d_ord, state=st, econ_st=econ_st, by_temper=True)
    if own_state: fe._save_state(conn, st)
    return res


def _queue_player_aid(st: dict, occasion: str, key: str, d_ord: int, subject_cid: str) -> bool:
    if key in (st.get("aids_asked") or {}) or key in (st.get("aids_declined") or {}): return False
    st.setdefault("player_aids_due", {})[key] = {"occasion": occasion, "key": key, "day": int(d_ord), "subject_cid": subject_cid}
    return True


def on_ransom_aid(conn, cid: str, captivity_day, *, day=None,
                  state: dict | None = None, econ_st: dict | None = None) -> dict:
    """Hook called in dungeon.py when a titled ruler `cid` is captured and his ransom
    is set/demanded (key `aid_ransom|{cid}|{captivity_day}`), never when paid."""
    if not cid or not lieges.top_title(conn, cid):
        return {"ok": False, "reason": "not_ruler", "total_d": 0}
    cap_d = _day_ord(conn, captivity_day)
    d_ord, key = _day_ord(conn, day if day is not None else cap_d), f"aid_ransom|{cid}|{cap_d}"
    if cid == lieges.player_id(conn):
        from db import finance_engine as fe
        own_state, st = state is None, fe._load_state(conn) if state is None else state
        if _queue_player_aid(st, "ransom", key, d_ord, cid) and own_state: fe._save_state(conn, st)
        return {"ok": False, "reason": "player_asks_by_chip", "total_d": 0, "key": key}
    return ask_aid(conn, cid, "ransom", key, d_ord, state=state, econ_st=econ_st, by_temper=True)


def decline_aid(conn, lord_cid: str, occasion: str, key: str, day=None, *, state: dict | None = None) -> dict:
    """Spare vassals on a customary aid occasion: clears trigger cleanly with no coin moved."""
    if not lord_cid or not key: return {"ok": False, "reason": "invalid"}
    from db import finance_engine as fe
    own_state, st = state is None, fe._load_state(conn) if state is None else state
    st.setdefault("aids_declined", {})[key] = {"lord_cid": lord_cid, "occasion": str(occasion), "day": _day_ord(conn, day)}
    if isinstance(st.get("player_aids_due"), dict): st["player_aids_due"].pop(key, None)
    if own_state: fe._save_state(conn, st)
    return {"ok": True, "key": key, "occasion": str(occasion), "declined": True}


def player_aid_occasions(conn, pid: str, day=None, *, state: dict | None = None) -> list[dict]:
    """Pure reader: open customary aid triggers for player `pid` (dubbed eldest son, eldest daughter marriage, ransom)."""
    top_tid = lieges.top_title(conn, pid) if pid else None
    if not pid or not top_tid: return []
    from db import finance_engine as fe
    st = state if state is not None else fe._load_state(conn)
    skip = set((st or {}).get("aids_asked") or ()) | set((st or {}).get("aids_declined") or ())
    d_ord, found = _day_ord(conn, day), {}
    def _add(occ, k, dy, sub):
        if k not in skip and k not in found and occ in AID_OCCASION_NOUN:
            found[k] = {"occasion": occ, "key": k, "day": int(dy or d_ord), "subject_cid": sub, "title_id": top_tid, "noun": AID_OCCASION_NOUN[occ]}
    for k, rec in sorted(((st or {}).get("player_aids_due") or {}).items()):
        if isinstance(rec, dict): _add(str(rec.get("occasion") or ""), k, rec.get("day"), str(rec.get("subject_cid") or ""))
    sons = _rows(conn, "MATCH (:Character {id: $p})-[:IS_PARENT_OF]->(s:Character) "
                       "WHERE coalesce(s.gender, '') = 'Male' AND coalesce(s.is_dead, false) = false "
                       "RETURN s.id ORDER BY s.dob ASC, s.id ASC", {"p": pid})
    if sons and (k_kn := f"aid_heir|{pid}|{sons[0][0]}") not in skip and k_kn not in found:
        kd = _one(conn, "MATCH (s:Character {id: $s})-[r:INVOLVED_IN]->(d:Deed) "
                        "WHERE r.role = 'actor' AND d.kind = 'knighting' AND d.origin = 'play' "
                        "RETURN d.id, coalesce(d.minute, 0) ORDER BY d.minute DESC, d.id ASC LIMIT 1", {"s": sons[0][0]})
        if kd: _add("knighting", k_kn, int(kd[1] // 1440) if kd[1] else d_ord, sons[0][0])
    try:
        from db import dungeon
        if (edge := dungeon.edge_of(conn, pid)): _add("ransom", f"aid_ransom|{pid}|{int(edge[2])}", int(edge[2]), pid)
    except Exception: pass
    return [found[k] for k in sorted(found)]


def aid_occasions_due(conn, day, state: dict | None = None) -> list[dict]:
    """Pure-ish reader for the monthly NPC pass: returns due coming-of-age (age 16)
    aid occasions for living NPC lords whose primary heir has reached adulthood (16)
    and has not yet been asked (`aid_heir|{lord_cid}|{heir_cid}`)."""
    from db import death_engine as de, finance_engine as fe, knights_make
    st = state if state is not None else fe._load_state(conn)
    asked = (st or {}).get("aids_asked") or {}
    today = _date_of(conn, day)
    d_ord = today.toordinal()
    pid = lieges.player_id(conn)

    rulers = _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN DISTINCT c.id ORDER BY c.id",
    )
    out: list[dict] = []
    for (lord_cid,) in rulers:
        if not lord_cid or lord_cid == pid:
            continue
        top_tid = lieges.top_title(conn, lord_cid)
        if not top_tid:
            continue
        law_row = _one(
            conn,
            "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.succession_law, '')",
            {"t": top_tid},
        )
        law = str(law_row[0] or "") if law_row else ""
        line = de.line_of_succession(conn, lord_cid, law)
        heir_cid = line[0] if line else None
        if not heir_cid:
            continue
        # Verify the heir is a child of `lord_cid` who is coming of age at 16.
        h_row = _one(
            conn,
            "MATCH (:Character {id: $p})-[:IS_PARENT_OF]->(h:Character {id: $h}) "
            "WHERE coalesce(h.is_dead, false) = false RETURN h.id",
            {"p": lord_cid, "h": heir_cid},
        )
        if not h_row:
            continue
        age = knights_make._age_of(conn, heir_cid, today)
        if age != ages.ADULT_AGE:
            continue
        key = f"aid_heir|{lord_cid}|{heir_cid}"
        if key in asked:
            continue
        out.append({
            "lord_cid": lord_cid,
            "heir_cid": heir_cid,
            "title_id": top_tid,
            "occasion": "knighting",
            "key": key,
            "day": int(d_ord),
        })
    return out
