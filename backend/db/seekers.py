"""seekers.py - departures from a lord's service (macro-economy M1a records; M1b routes them).

When a councillor, attendant, household servant or knight leaves a lord's service (retrenched by a
lord under his reserve, or quitting after 3+ months of unpaid wages at opinion <= ARREARS_QUIT_OPINION),
`leave_service(conn, state, cid, lord_cid, why, day)` records the departure in the caller's finance state
(`state["seekers"][cid]`) and syncs `state["npc_debt"][top_tid]["deserted"]` to the count of real
departures from that lord. Where the departed soul goes (M1b): nobody vanishes. `daily` (called from noble_travel.daily_pass)
walks each live record: he rides ONE WAY to a court that pays and has an open post of his kind (his
kin's court first), lodging there as a GameState.noble_visits row of reason `seek_service` (the one
store: appoint_candidates and offer_eligibility already count a lodged guest); the lord may take him
on (council_engine.appoint, a household post, a knight's place) which moves him for good through
contracts._move_to_household; a season unplaced he moves on once, then settles in the nearest town
(a noble stays a landless gentleman, staff are townsfolk), his purse with him and his arrears claim
still owed. An old or homesick man may go to kin keeping a household elsewhere instead.

A wife whose marriage ended and a concubine put aside (db/marriage_end.py) are registered here with why
'divorced' / 'put_aside' (EX_WHYS): not deserters (no lord, no top title; `ex_of` names the house), and they
ALWAYS try their blood house's court first (portions.blood_house_head_of), then the rest of their kin, then
the dismissed knight's search for a place (a court with a lady's post), then a town.
"""
import datetime
import json
import os
import zlib

STORE_KEY = "seekers"
EX_WHYS = ("divorced", "put_aside", "seek_fortune")  # honourable departures (not deserters in npc_debt): ex-spouses try blood house first; seek_fortune rides out to courts
SEEK_REASON = "seek_service"       # the noble_visits `reason` that marks a seeker's lodging
SEASON_DAYS = 90                   # a season lodged unplaced, then he moves on (sim-tuned)
TRIES_MAX = 2                      # courts tried before he settles in a town (sim-tuned)
RETRY_DAYS = 10                    # no court has a place today: look again after this many days (sim-tuned)
DEPARTURES_PER_DAY = 8             # seekers sent on the road a day, apart from the visits' caps (sim-tuned)
TAKE_ON_PER_100 = 4                # a lodged seeker's daily chance a court with a post takes him on (sim-tuned)
GO_HOME_BASE = 10                  # per 100: a man with kin elsewhere goes to them (sim-tuned)
GO_HOME_OLD = (50, 30), (65, 30)   # (age, extra per 100): the old go home (sim-tuned)
GO_HOME_HOMESICK = (-20, 20)       # (ambition at or under, extra per 100) (sim-tuned)
PLAYER_SEEKER_WAIT_DAYS = 14       # days an unanswered seeker waits at the player's court after the lord knows of him
GUEST_RIGHT_ASK_DAYS = 2           # days a refused seeker waits at the gate for a guest-right answer
GUEST_RIGHT_DAYS = 2               # nights of guest-right granted in a guest chamber before riding on
GUEST_RIGHT_FOOD_UNITS = 0.2       # food units drawn from the seat county's store when granting guest-right
GUEST_RIGHT_BOARD_D = 4            # fallback pence transferred from (TITLE, top_tid) to (FOLK, seat_county)
TURN_OUT_OPINION_DELTA = -12       # OPINION_OF drop (cid -> pid) when turned out without guest-right
_TIER_ORDER = {"Baron": 0, "Count": 1, "Duke": 2, "King": 3, "Emperor": 4}

_GUEST_RIGHT_SYSTEM = (
    "You are one soul in the year 1066 who came to this lord's hall seeking service, and he has just said no. You will\n"
    "ride on to try another court, but the road is long, and by old custom you may ask the lord of the hall for a roof\n"
    "and a place at his board for a night or two before you go. Ask it of him now, aloud, in one or two sentences, in\n"
    "your own voice and station, as the facts below make you. Speech only: nothing the narrator would say, no\n"
    "asterisks, no name tag. Add nothing the facts do not give you. Reply with JSON only: {\"line\": \"<your words>\"}."
)

_GUEST_RIGHT_USER = (
    "Who you are: {name}, {station_or_trade}.\n"
    "Your nature: {visible_traits}.\n"
    "How you left your last lord: {left_how}.\n"
    "Your regard for this lord: {regard_words}.\n"
    "He has just refused to take you into his service."
)


def _top_title_of(conn, state, lord_cid):
    """Return `lord_cid`'s top held TitleNode id (highest tier, then greatest id)."""
    if not lord_cid:
        return ""
    lord_cid = str(lord_cid)
    if conn is not None:
        res = conn.execute(
            "MATCH (c:Character {id: $cid})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id, t.tier ORDER BY t.id",
            {"cid": lord_cid},
        )
        best_tid, best_rank = "", -1
        while res.has_next():
            tid, tier = res.get_next()
            tid = str(tid or "")
            rank = _TIER_ORDER.get(str(tier or ""), 0)
            if rank > best_rank or (rank == best_rank and tid > best_tid):
                best_tid, best_rank = tid, rank
        if best_tid:
            return best_tid
    if isinstance(state, dict):
        for tid, rec in sorted((state.get("npc_debt") or {}).items()):
            if isinstance(rec, dict) and str(rec.get("holder") or "") == lord_cid:
                return str(tid)
        rulers_mem = ((state.get("ruler_ai") or {}).get("rulers")) or {}
        for tid, rm in sorted(rulers_mem.items()):
            if isinstance(rm, dict) and str(rm.get("holder") or "") == lord_cid:
                return str(tid)
    return ""


def departures_of(state, lord_cid="", top_tid=""):
    """Return sorted list of cids that left `lord_cid` / `top_tid` and have not been replaced."""
    if not isinstance(state, dict):
        return []
    store = state.get(STORE_KEY)
    if not isinstance(store, dict):
        return []
    lord_cid = str(lord_cid or "")
    top_tid = str(top_tid or "")
    out = []
    for cid, rec in sorted(store.items()):
        if not isinstance(rec, dict) or rec.get("replaced"):
            continue
        r_lord = str(rec.get("lord") or rec.get("from_lord") or "")
        r_top = str(rec.get("top") or "")
        if (lord_cid and r_lord == lord_cid) or (top_tid and r_top == top_tid):
            out.append(str(cid))
    return out


def departure_count(state, lord_cid="", top_tid=""):
    """Number of real departures recorded for `lord_cid` / `top_tid`."""
    return len(departures_of(state, lord_cid=lord_cid, top_tid=top_tid))


def _sync_debt_deserted(state, lord_cid, top_tid):
    """Keep `state['npc_debt'][top_tid]['deserted']` equal to the real departure count."""
    if not isinstance(state, dict) or not top_tid:
        return
    from db import npc_debt
    rec = npc_debt.record_of(state, top_tid)
    if lord_cid:
        rec["holder"] = str(lord_cid)
    rec["deserted"] = departure_count(state, lord_cid=lord_cid, top_tid=top_tid)


def clear_departures(state, lord_cid="", top_tid=""):
    """Mark departures from `lord_cid` / `top_tid` as replaced when the court recovers and refills."""
    if not isinstance(state, dict):
        return 0
    store = state.get(STORE_KEY)
    if not isinstance(store, dict):
        return 0
    lord_cid = str(lord_cid or "")
    top_tid = str(top_tid or "")
    cleared = 0
    for _cid, rec in sorted(store.items()):
        if not isinstance(rec, dict) or rec.get("replaced"):
            continue
        r_lord = str(rec.get("lord") or rec.get("from_lord") or "")
        r_top = str(rec.get("top") or "")
        if (lord_cid and r_lord == lord_cid) or (top_tid and r_top == top_tid):
            rec["replaced"] = True
            cleared += 1
    if top_tid:
        _sync_debt_deserted(state, lord_cid, top_tid)
    return cleared


def _record_in_state(state, cid, lord_cid, top_tid, why, day):
    if not isinstance(state, dict):
        return None
    store = state.setdefault(STORE_KEY, {})
    rec = {
        "cid": str(cid),
        "lord": str(lord_cid or ""),
        "from_lord": str(lord_cid or ""),
        "top": str(top_tid or ""),
        "why": str(why or ""),
        "day": int(day or 0),
        "since": int(day or 0),
    }
    store[str(cid)] = rec
    if top_tid:
        _sync_debt_deserted(state, lord_cid, top_tid)
    return rec


def leave_service(conn, state, cid, lord_cid, why, day):
    """Record that `cid` left `lord_cid`'s service on ordinal `day` for reason `why`
    ('retrenched' | 'unpaid' | 'deserted') in the CALLER's finance `state`
    (state["seekers"][cid]), and keep state["npc_debt"][top]["deserted"] equal to the
    real departure count. The caller holds and saves `state`; nothing here reads or
    writes GameState. `conn` is only used to find the lord's top title and former role."""
    if not cid or not isinstance(state, dict):
        return None
    ex = str(why or "") in EX_WHYS
    # An ex-wife / put-aside concubine is NOT a deserter: she is recorded with no lord and no top
    # title (so npc_debt's `deserted` count and departures_of never see her) and `ex_of` names the
    # house she left (_home_fort reads it).
    top_tid = "" if ex else _top_title_of(conn, state, str(lord_cid or ""))
    rec = _record_in_state(state, str(cid), "" if ex else str(lord_cid or ""), top_tid, str(why or ""), int(day or 0))
    if rec is not None and ex:
        rec["ex_of"] = str(lord_cid or "")
    if rec is not None:
        role_k = ""
        was_herald = False
        stale_bind = None
        if conn is not None:
            try:
                from db.household_generator import role_key_of
                rrow = _rows(
                    conn,
                    "MATCH (c:Character {id: $c}) "
                    "RETURN coalesce(c.roles, []), coalesce(c.serves_cid, ''), coalesce(c.council_of, '')",
                    {"c": str(cid)},
                )
                roles = list((rrow[0][0] if rrow else None) or [])
                serves_now = str((rrow[0][1] if rrow and len(rrow[0]) > 1 else "") or "")
                council_now = str((rrow[0][2] if rrow and len(rrow[0]) > 2 else "") or "")
                was_herald = "Herald" in roles
                has_hk = "Household Knight" in roles
                role_k = "herald" if was_herald else (role_key_of(roles) or "")
                if serves_now or council_now or has_hk or was_herald:
                    stale_bind = [serves_now, council_now, has_hk, was_herald]
            except Exception:
                role_k = ""
        rec["role"] = role_k
        if was_herald:
            rec["was_herald"] = True
        if stale_bind is not None:
            rec["stale_bind"] = stale_bind
        _left_service_deed(conn, str(cid), str(lord_cid or ""), str(why or ""), int(day or 0))
    return rec


LEFT_SERVICE_NOUN = {"unpaid": "wages unpaid", "retrenched": "let go"}   # the deed's `what:` (noun phrase)


def _left_service_deed(conn, cid, lord_cid, why, day):
    """Mint `left_service` for a servant or officer who quit or was let go (post-commit callers). NOT a
    knight: knights.leave_unpaid mints `left_unpaid` for them. Never raises."""
    try:
        if not day or not lord_cid or not why:
            return
        if why == "deserted" or why in EX_WHYS:
            return                        # finance_military's knight desertion; a marriage ended has its own deed (marriage_end)
        row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
        roles = {str(r) for r in ((row[0][0] if row else None) or [])}
        if roles & {"Knight", "Household Knight"}:
            return
        from db import life_deeds
        life_deeds.left_service(conn, cid, lord_cid, LEFT_SERVICE_NOUN.get(why, "let go"), day)
    except Exception as exc:
        print(f"[seekers] left_service deed skipped: {exc}")


# ---------------------------------------------------------------------------
# M1b - where the departed go
# ---------------------------------------------------------------------------

def _h100(*parts):
    """A keyed 0..99 roll (never a shared random stream)."""
    return zlib.crc32("|".join(str(p) for p in parts).encode("utf-8")) % 100


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _load_visits(conn):
    """noble_visits straight off GameState (as council_engine._visit_guests reads it), so a probe
    or a hook without noble_travel configured still sees the lodging."""
    try:
        r = _rows(conn, "MATCH (g:GameState) RETURN g.noble_visits")
        return json.loads(r[0][0]) if r and r[0][0] else []
    except Exception:
        return []


def _save_visits(conn, visits):
    conn.execute("MATCH (g:GameState) SET g.noble_visits = $v", {"v": json.dumps(visits)})


def is_seek_visit(v):
    return isinstance(v, dict) and v.get("reason") == SEEK_REASON


def seek_row(conn, cid):
    """The noble_visits row that lodges seeker `cid`, or None."""
    if conn is None or not cid:
        return None
    for v in _load_visits(conn):
        if is_seek_visit(v) and v.get("leader") == cid:
            return v
    return None


def is_active_seeker(conn, cid) -> bool:
    """True if `cid` has an active seek_service lodging row or an unresolved seekers record."""
    if conn is None or not cid:
        return False
    if seek_row(conn, cid) is not None:
        return True
    try:
        from db import finance_engine as fe
        st = fe._load_state(conn)
        rec = ((st or {}).get(STORE_KEY) or {}).get(str(cid))
        return isinstance(rec, dict) and not _done(rec)
    except Exception:
        return False


def _drop_row(conn, cid):
    vs = _load_visits(conn)
    keep = [v for v in vs if not (is_seek_visit(v) and v.get("leader") == cid)]
    if len(keep) != len(vs):
        _save_visits(conn, keep)
        return True
    return False


def _done(rec):
    return bool(rec.get("resolved") or rec.get("settled"))


def resolve(state, cid, ruler_cid="", day=0, how="taken"):
    """Mark `cid`'s departure record resolved (taken on at a court, gone home, dead). The record stays:
    he still left the old lord's service, and npc_debt counts it."""
    rec = ((state or {}).get(STORE_KEY) or {}).get(str(cid)) if isinstance(state, dict) else None
    if not isinstance(rec, dict) or _done(rec):
        return False
    rec.update(phase="resolved", resolved=True, how=str(how), by=str(ruler_cid or ""), end_day=int(day or 0))
    return True


def taken_on(conn, ruler_cid, cid):
    """A lord takes seeker `cid` into his service: free his guest chamber, drop his lodging row, move
    him for good through contracts._move_to_household (the one relocation door), and resolve his seeker
    record immediately. False when `cid` is no lodged seeker (or the lord has no keep to house him)."""
    row = seek_row(conn, cid)
    if row is None or not ruler_cid:
        return False
    from db import contracts, knights
    try:
        knights._strip_from_room_owners(conn, row.get("dest"), cid)
    except Exception:
        pass
    keep = contracts._move_to_household(conn, ruler_cid, cid)
    if not keep:
        return False
    _drop_row(conn, cid)
    try:
        how = "home" if row.get("goal") == "home" else "taken"
        resolve_conn(conn, cid, ruler_cid, _now_and_today(conn)[1], how)
    except Exception:
        pass
    return True


def _player_cid_and_fort(conn) -> tuple[str, str]:
    """Return `(pid, primary_seat_fort)` for the living player, or `('', '')`."""
    if conn is None:
        return "", ""
    prows = _rows(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 1",
    )
    pid = str(prows[0][0] or "") if prows and prows[0] else ""
    if not pid:
        return "", ""
    fort = ""
    try:
        import player_api
        seat_tid, seat_county = player_api.primary_seat(conn, pid)
        if seat_county:
            frows = _rows(
                conn,
                "MATCH (:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
                "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                {"c": seat_county},
            )
            if frows and frows[0] and frows[0][0]:
                fort = str(frows[0][0])
        if not fort and seat_tid:
            from db import knights
            fort = str(knights.seat_fort_of(conn, seat_tid, holder_cid=pid) or "")
    except Exception:
        pass
    try:
        from db import knights
        if not fort or not knights.is_player_fort(conn, fort):
            top_tid = _top_title_of(conn, None, pid)
            top_fort = str(knights.seat_fort_of(conn, top_tid, holder_cid=pid) or "") if top_tid else ""
            if top_fort:
                fort = top_fort
            elif not fort:
                fort = str(knights.seat_fort_of(conn, pid, holder_cid=pid) or "")
    except Exception:
        if not fort:
            fort = ""
    if not fort:
        return "", ""
    return pid, fort


def _ensure_travel(conn):
    from db import noble_travel as nt
    if getattr(nt, "_conn", None) is not conn or getattr(nt, "_engine", None) is None:
        try:
            from db.travel_routing import RouteEngine
            nt.configure(conn, RouteEngine(conn))
        except Exception:
            nt._conn = conn
    return nt


# ---- the daily pass

def _context(conn, state, today, travel):
    pid, p_fort = _player_cid_and_fort(conn)
    return {"conn": conn, "state": state, "today": int(today), "travel": travel, "sent": 0,
            "courts": None, "pays": {}, "seats": {}, "pid": pid, "p_fort": p_fort}


def _courts(ctx):
    """[(host_cid, fort_id)] of every landed ruler with a seat (including the player), sorted; built once a pass."""
    if ctx["courts"] is None:
        tr = ctx["travel"]
        out = []
        seen_hosts = set()
        for cid, _name, _tier in sorted(tr._rulers(), key=lambda r: r[0]):
            fort = tr._fort_of(cid)
            if fort:
                out.append((cid, fort))
                seen_hosts.add(cid)
        pid, p_fort = ctx.get("pid") or "", ctx.get("p_fort") or ""
        if pid and p_fort and pid not in seen_hosts:
            out.append((pid, p_fort))
        out.sort(key=lambda r: r[0])
        ctx["courts"] = out
    return ctx["courts"]


def court_pays(ctx, host):
    """Does `host` pay his people? Reuses ruler_ai's own reading for NPCs, and checks chest/arrears/paymaster
    solvency for the player."""
    if host in ctx["pays"]:
        return ctx["pays"][host]
    from db import npc_debt
    conn = ctx["conn"]
    state = ctx["state"]
    pid = ctx.get("pid") or ""
    if pid and host == pid:
        ok = npc_debt.arrears_owed(state, pid) <= 0
        if ok:
            ok = not any(
                isinstance(r, dict) and r.get("by") == pid and int(r.get("owed") or 0) > 0
                for r in ((state or {}).get("wage_arrears") or {}).values()
            )
        if ok:
            try:
                from db import knights
                ok = int(knights.paymaster_name(conn, pid) or 0) <= 0
            except Exception:
                pass
        if ok:
            tid = _top_title_of(conn, state, pid)
            if not tid:
                ok = False
            elif int((((state or {}).get("arrears") or {}).get(tid, 0)) or 0) > 0:
                ok = False
            else:
                grows = _rows(
                    conn,
                    "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                    {"t": tid},
                )
                ok = bool(grows and int(grows[0][0] or 0) > 0)
                if ok:
                    rulers_mem = (((state or {}).get("ruler_ai") or {}).get("rulers")) or {}
                    rm = rulers_mem.get(tid) or {}
                    if "under_m" in rm:
                        ok = int(rm.get("under_m") or 0) <= 0
                    elif any(isinstance(v, dict) and "holder" in v for v in rulers_mem.values()):
                        ok = False
        ctx["pays"][pid] = ok
        return ok
    from db import ruler_ai as ra
    ok = not ra.is_retrenched_under_reserve(state, ruler=host) and npc_debt.arrears_owed(state, host) <= 0
    if ok:
        tid = _top_title_of(conn, state, host)
        rm = (((state.get("ruler_ai") or {}).get("rulers")) or {}).get(tid) or {}
        ok = int(rm.get("under_m") or 0) <= 0
    ctx["pays"][host] = ok
    return ok


def _open_seats(ctx, host):
    if host not in ctx["seats"]:
        from db import officer_missions as om
        from db import ruler_ai as ra
        ctx["seats"][host] = [s for s in ra.COUNCIL_LAY_SEATS if not om.seat_holder(ctx["conn"], host, s)]
    return ctx["seats"][host]


def _player_knight_quota(conn, fort, top_tid):
    """Base household-knight target for `fort` (Turn-0 castle tier quota + standing barracks bonus)."""
    from db import finance_military as fmil
    from db.castle_tier import castle_tier
    tier = max(1, min(5, int(castle_tier(conn, fort))))
    cap = int(fmil.base_retinue_cap(tier))
    try:
        crow = _rows(
            conn,
            "MATCH (cnty:LocationNode)-[:CONTAINS]->(:LocationNode {id: $f}) "
            "WHERE cnty.type = 'County' RETURN cnty.blob ORDER BY cnty.id LIMIT 1",
            {"f": fort},
        )
        if crow and crow[0] and crow[0][0]:
            cblob = json.loads(crow[0][0])
            if isinstance(cblob, dict) and fmil._blob_has_barracks(cblob):
                cap += int(fmil.BARRACKS_CAP_BONUS)
    except Exception:
        pass
    return cap


def _player_has_open_post(ctx, pid, fort, cid, knight):
    """True iff the player's court at `fort` holds a genuine under-quota vacancy that `cid` can fill."""
    conn = ctx["conn"]
    state = ctx["state"]
    today = ctx["today"]
    if knight:
        from db import knights
        top_tid = _top_title_of(conn, state, pid)
        if not top_tid:
            return False
        return bool(knights.count_at_fort(conn, fort) < _player_knight_quota(conn, fort, top_tid))

    from db import ages, council_engine as ce, household_roles as hr, lieges, officer_missions as om
    from db.castle_tier import castle_tier
    from db.household_generator import ROLE_CATALOG, _fort_nobles, _pages_of

    soul = _soul(conn, cid) or {}
    if soul.get("dead") or cid == pid:
        return False
    roles = list(soul.get("roles") or [])
    cur_date = datetime.date.fromordinal(int(today))
    age = hr._age_on(soul.get("dob"), cur_date)
    rec = ((state or {}).get(STORE_KEY) or {}).get(str(cid)) or {}
    former_lord = str(rec.get("lord") or rec.get("from_lord") or "")

    # 2. Vacant council seat where `cid` is directly eligible without displacing anyone.
    open_council_seats = [
        s for s in ("steward", "marshal", "chancellor", "spymaster", "chaplain", "captain")
        if not om.seat_holder(conn, pid, s)
    ]
    if open_council_seats:
        for seat in open_council_seats:
            try:
                cands = ce.appoint_candidates(conn, pid, seat, day=today, state=state, cap=10 ** 6).get("candidates") or []
                if any(c.get("cid") == cid and not c.get("why_not") and not c.get("swap") for c in cands):
                    return True
            except Exception:
                pass
        # When `cid` has not yet arrived at `fort` (`appoint_candidates` scans only souls already
        # at `fort`), mirror `appoint_candidates`'s own lay/chaplain eligibility check so a seeker
        # abroad can route toward the player's vacant council seat.
        non_cap_open = [s for s in open_council_seats if s != "captain"]
        if (
            non_cap_open
            and "Player" not in roles
            and age is not None
            and not ages.is_minor(age)
            and (not soul.get("council_of") or soul.get("council_of") == former_lord)
            and not lieges.is_ruler(conn, cid)
        ):
            held_p = bool(_rows(
                conn,
                "MATCH (:Character {id: $c})-[:PRISONER_OF]->(:TitleNode) RETURN 1 ORDER BY 1 LIMIT 1",
                {"c": cid},
            ))
            foreign_p = bool(ce._foreign_landed(conn, pid, {cid}))
            if not held_p and not foreign_p:
                from db.generate_rulers import _clergy_titles, _is_clergy
                from db.household_generator import role_key_of
                post_roles = [
                    r for r in roles
                    if r not in ("Household", "Herald", "Chancellor", "Spymaster", "Bailiff", "Captain of the Guard")
                    and r not in hr.SERVICE_TITLES
                    and (r == "Courtier" or role_key_of([r]) is None)
                ]
                if not _is_clergy(post_roles, _clergy_titles(conn)):
                    _chap_t, chap_gender = ce._chaplain_faith(conn, pid)
                    for seat in non_cap_open:
                        if seat == "chaplain" and chap_gender and soul.get("gender") != chap_gender:
                            continue
                        return True

    res_ids = hr._fort_resident_ids(conn, fort)
    rmap = hr._char_map(conn, res_ids)

    # 3. Vacant herald office.
    try:
        from db import herald
        if (
            herald.herald_of(conn, pid) is None
            and age is not None
            and not ages.is_minor(age)
            and not hr._is_chaplain(roles)
            and not lieges.is_ruler(conn, cid)
        ):
            # On a Turn-0 world where the player simply has not named a herald from his full hall yet,
            # only a former herald (or a hall whose herald died / lacks local candidates) advertises a
            # realm-wide herald vacancy — preserving Turn-0 full-quota behavior for seekers_probe.
            hmap_entry = (herald._map(conn) or {}).get(pid)
            if hr.fort_of(conn, pid) == fort:
                has_local_cands = any(not c.get("seeking_service") for c in herald.candidates(conn, pid))
            else:
                has_local_cands = any(
                    rid != pid
                    and not r["dead"]
                    and "Player" not in r["roles"]
                    and not hr._is_officer_char(r)
                    and not hr._is_chaplain(r["roles"])
                    and not any(rt in hr.SERVICE_TITLES for rt in r["roles"])
                    and not ages.is_minor(hr._age_on(r["dob"], cur_date))
                    for rid, r in rmap.items()
                )
            if rec.get("was_herald") or rec.get("role") == "herald" or bool(hmap_entry) or not has_local_cands:
                return True
    except Exception:
        pass

    # 4. Genuine under-quota SERVICE_TITLES vacancy among roles `cid` is eligible to take.
    roles_ok, _why = hr.eligible_service_roles(conn, fort, cid, current_date=cur_date)
    if not roles_ok:
        return False

    nobles = sorted(_fort_nobles(conn, fort, include_ladies_in_waiting=False))
    nmap = hr._char_map(conn, nobles)
    pages = _pages_of(conn, nobles) if nobles else {}
    tier_idx = max(0, min(4, int(castle_tier(conn, fort)) - 1))

    if "Page" in roles_ok:
        if any(nid != cid and nid in nmap and nmap[nid]["gender"] == "Male" and not pages.get(nid) for nid in nobles):
            return True
    if "Handmaid" in roles_ok:
        if any(nid != cid and nid in nmap and nmap[nid]["gender"] == "Female" and not pages.get(nid) for nid in nobles):
            return True
    if "Companion" in roles_ok:
        charge = hr.companion_charge_for(conn, fort, cid, soul.get("dob"), exclude_cids={cid})
        if charge:
            has_comp = any(
                not r["dead"] and "Companion" in r["roles"] and r["serves_cid"] == charge
                for r in rmap.values()
            )
            if not has_comp:
                return True
    if "Squire" in roles_ok:
        living_squires = sum(1 for r in rmap.values() if not r["dead"] and "Squire" in r["roles"])
        squire_quota = int(ROLE_CATALOG["squire"]["counts"][tier_idx])
        if living_squires < squire_quota:
            return True
    if "Lady-in-waiting" in roles_ok and hr.lady_of_keep(conn, fort, allow_noble_fallback=False):
        living_liw = sum(1 for r in rmap.values() if not r["dead"] and "Lady-in-waiting" in r["roles"])
        liw_quota = int(ROLE_CATALOG["lady_in_waiting"]["counts"][tier_idx])
        if living_liw < liw_quota:
            return True
    return False


def _has_post(ctx, host, fort, cid, knight):
    """An open seat or post of his kind at this court: a knight's place below the lord's target, a vacant
    lay council seat, or a household service role he is eligible for."""
    pid = ctx.get("pid") or ""
    if pid and host == pid:
        return _player_has_open_post(ctx, pid, fort, cid, knight)
    conn = ctx["conn"]
    if knight:
        from db import ruler_ai as ra
        return bool(ra.fort_needs_knight_refill(conn, fort))
    if _open_seats(ctx, host):
        return True
    from db import household_roles as hr
    roles, _why = hr.eligible_service_roles(conn, fort, cid)
    return bool(roles)


def _soul(conn, cid):
    from db import household_roles as hr
    return hr._char_map(conn, [cid]).get(cid)


def _is_knight(rec, soul):
    roles = (soul or {}).get("roles") or []
    return (rec or {}).get("why") == "deserted" or "Household Knight" in roles or "Knight" in roles


def _in_service(soul, *, lodged=False, rec=None):
    """Sworn to a court again. Before road departure (`lodged=False`), `soul` may still carry stale
    employer bindings recorded at `leave_service` (`rec['stale_bind']`) or `'Household'` until
    `_strip_former_household_tags` strips them; once lodged (`lodged=True`), `'Household'` in `roles`
    (e.g. `'Keeper of the linen'`) or `'Herald'` signals a new hire."""
    roles = (soul or {}).get("roles") or []
    council_of = str((soul or {}).get("council_of") or "")
    serves_cid = str((soul or {}).get("serves_cid") or "")
    has_hk = "Household Knight" in roles
    has_herald = "Herald" in roles
    stale = (rec or {}).get("stale_bind") if (not lodged and isinstance(rec, dict)) else None
    if isinstance(stale, (list, tuple)) and len(stale) == 4:
        st_serves, st_council, st_hk, st_herald = (
            str(stale[0] or ""),
            str(stale[1] or ""),
            bool(stale[2]),
            bool(stale[3]),
        )
        if council_of and council_of != st_council:
            return True
        if serves_cid and serves_cid != st_serves:
            return True
        if has_hk and not st_hk:
            return True
        if has_herald and not st_herald:
            return True
        return False
    if council_of or serves_cid or has_hk or has_herald:
        return True
    if lodged and "Household" in roles:
        return True
    return False


def _wants_home(conn, cid, rec, soul, today):
    from db import household_roles as hr
    from db import temperament
    age = hr._age_on(soul.get("dob"), datetime.date.fromordinal(int(today))) or 0
    pct = GO_HOME_BASE + sum(x for a, x in GO_HOME_OLD if age >= a)
    try:
        if int(temperament.values_of(conn, cid).get("ambition", 0)) <= GO_HOME_HOMESICK[0]:
            pct += GO_HOME_HOMESICK[1]
    except Exception:
        pass
    return _h100("seek_home", cid, rec.get("day", 0)) < pct


def _kin_hosts(ctx, cid, src_fort):
    """[(lord_cid, fort)] of living kin who keep or belong to a landed court in another fort, sorted."""
    conn = ctx["conn"]
    tr = ctx.get("travel")
    from db import household_roles as hr

    kin_ids = {
        r[0]
        for r in _rows(
            conn,
            "MATCH (:Character {id: $id})-[:MARRIED_TO|IS_PARENT_OF|IS_CHILD_OF]-(k:Character) "
            "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id ORDER BY k.id",
            {"id": cid},
        )
        if r and r[0] and r[0] != cid
    }
    parents = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (:Character {id: $id})-[:IS_CHILD_OF]->(p:Character) RETURN DISTINCT p.id ORDER BY p.id",
            {"id": cid},
        )
        if r and r[0]
    ]
    if parents:
        for (sid,) in _rows(
            conn,
            "MATCH (p:Character)<-[:IS_CHILD_OF]-(s:Character) "
            "WHERE p.id IN $pids AND s.id <> $id AND coalesce(s.is_dead, false) = false "
            "RETURN DISTINCT s.id ORDER BY s.id",
            {"pids": parents, "id": cid},
        ):
            if sid:
                kin_ids.add(sid)

    fort_to_host = {f: h for h, f in _courts(ctx)}
    seen_forts = set()
    out = []
    for kid in sorted(kin_ids):
        k = _soul(conn, kid)
        if not k or k["dead"]:
            continue
        kf = hr.fort_of(conn, kid) or (tr._fort_of(kid) if tr else None)
        if not kf or kf == src_fort or kf in seen_forts:
            continue
        lord = hr.lord_of_keep(conn, kf) or fort_to_host.get(kf)
        if not lord:
            continue
        # A kinsman who is only a TOWNSMAN of that fort's county is not a door a lady can ride to: the
        # kin must be the lord himself or of the gentry housed there (OPEN_ITEMS: _kin_hosts townsman).
        if kid != lord and not k.get("is_noble"):
            continue
        seen_forts.add(kf)
        out.append((lord, kf))
    out.sort(key=lambda r: (r[0], r[1]))
    return out


def _blood_house_first(ctx, cid, kin, src_fort):
    """`kin` ([(lord, fort)]) with the court of cid's BLOOD house head (portions.blood_house_head_of: her
    marriage links stripped) put first. A head whose seat is not among the kin hosts is added when it is a
    landed court other than the one she leaves."""
    conn = ctx["conn"]
    try:
        from db import household_roles as hr
        from db import portions
        head, _why = portions.blood_house_head_of(conn, cid)
        hf = (hr.fort_of(conn, head) or (ctx["travel"]._fort_of(head) if ctx.get("travel") else None)) if head else None
    except Exception:
        return kin
    if not head or not hf or hf == src_fort:
        return kin
    lord = hr.lord_of_keep(conn, hf) or head
    first = [(h, f) for h, f in kin if f == hf]
    rest = [(h, f) for h, f in kin if f != hf]
    return (first or [(lord, hf)]) + rest


def _strip_former_household_tags(conn, cid, rec=None):
    """Strip stale employer tags (`Household`, former post titles, `serves_cid`, `council_of`) when a
    seeker actually takes the road so parley service offers and candidate pools treat him as unattached."""
    if conn is None or not cid:
        return
    from db import household_generator as hg
    from db import household_roles as hr

    rrows = _rows(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN coalesce(c.roles, []), coalesce(c.is_noble, false), "
        "coalesce(c.serves_cid, ''), coalesce(c.council_of, '')",
        {"c": str(cid)},
    )
    if not rrows:
        return
    roles = [str(r) for r in (rrows[0][0] or []) if r]
    is_noble = bool(rrows[0][1])
    serves_cid = str(rrows[0][2] or "")
    council_of = str(rrows[0][3] or "")
    new_serves = ""
    new_council = ""

    if "Knight" in roles or "Household Knight" in roles or (rec or {}).get("why") == "deserted":
        new_roles = [
            r for r in roles
            if r not in ("Household", "Household Knight", "Herald")
            and r not in hr.SERVICE_TITLES
        ]
        if "Resident" not in new_roles:
            new_roles.insert(0, "Resident")
        if "Knight" not in new_roles:
            new_roles.append("Knight")
    else:
        stale_council_titles = {
            "Chancellor", "Spymaster", "Bailiff", "Captain of the Guard",
            "Steward", "Marshal", "Chaplain", "Court Chaplain",
        }
        new_roles = []
        for r in roles:
            if r in ("Household", "Herald") or r in hr.SERVICE_TITLES:
                continue
            if not new_council and r in stale_council_titles:
                continue
            rk = hg.role_key_of([r])
            if rk is not None and not (rk == "courtier" and is_noble):
                continue
            if r not in new_roles:
                new_roles.append(r)
        if is_noble and "Courtier" in roles and "Courtier" not in new_roles:
            new_roles.append("Courtier")
        if "Resident" not in new_roles:
            new_roles.insert(0, "Resident")

    if new_roles != roles or new_serves != serves_cid or new_council != council_of:
        conn.execute(
            "MATCH (c:Character {id: $c}) "
            "SET c.roles = $r, c.serves_cid = $s, c.council_of = $co",
            {"c": str(cid), "r": new_roles, "s": new_serves, "co": new_council},
        )


def _besieged(conn, loc, day_ord=None):
    try:
        from db import conditions as _cond_s
        return _cond_s.besieged_at_safe(conn, loc, day_ord)
    except Exception:
        return None


def _destinations(ctx, cid, rec, src_fort, knight):
    """Ranked [(host, fort, goal)] to try: his kin's courts first, then courts that pay and have a
    post of his kind, in a keyed order. Courts already tried and his own fort are left out."""
    visited = set(rec.get("visited") or ())
    visited.add(src_fort)
    kin = {k for k, _f in _kin_hosts(ctx, cid, src_fort)}
    ranked = []
    for host, fort in _courts(ctx):
        if fort in visited or host == cid or _besieged(ctx["conn"], fort, ctx["today"]) is not None:
            continue
        ranked.append((0 if host in kin else 1,
                       zlib.crc32(f"seek|{cid}|{host}|{rec.get('day', 0)}".encode("utf-8")), host, fort))
    ranked.sort()
    out = []
    for rank, _k, host, fort in ranked:
        if not court_pays(ctx, host):
            continue
        if rank == 1 and not _has_post(ctx, host, fort, cid, knight):
            continue
        out.append((host, fort, "seek"))
        if len(out) >= 3:
            break
    return out


def _note_sent(rec, host, fort, goal, today):
    rec["phase"] = "riding"
    rec["host"] = host
    rec["fort"] = fort
    rec["goal"] = goal
    rec["tries"] = int(rec.get("tries") or 0) + 1
    rec["visited"] = list(rec.get("visited") or []) + [fort]
    rec["sent_day"] = int(today)


def _send(ctx, cid, rec, soul, src_fort, knight, today):
    """Put him on the road to the first reachable destination. -> 'riding' | 'lodged' | 'none'."""
    if _besieged(ctx["conn"], src_fort, today) is not None:
        return "none"
    tr = ctx["travel"]
    import tick_engine
    cands = []
    why_s = str(rec.get("why") or "")
    ex_spouse = why_s in ("divorced", "put_aside")
    if int(rec.get("tries") or 0) == 0 and (ex_spouse or (why_s != "seek_fortune" and _wants_home(ctx["conn"], cid, rec, soul, today))):
        kin = _kin_hosts(ctx, cid, src_fort)
        if ex_spouse:
            # an ex-wife / put-aside concubine ALWAYS tries her blood house first (user, D4), then the rest of her kin
            kin = _blood_house_first(ctx, cid, kin, src_fort)
        kin = [(kid, kf) for kid, kf in kin if _besieged(ctx["conn"], kf, today) is None]
        if kin:
            kid, kf = kin[0] if ex_spouse else kin[_h100("seek_kin", cid, rec.get("day", 0)) % len(kin)]
            cands.append((kid, kf, "home"))
    if not cands:
        cands = _destinations(ctx, cid, rec, src_fort, knight)
    first = None
    for host, fort, goal in cands:
        if _besieged(ctx["conn"], fort, today) is not None:
            continue
        visit = {"leader": cid, "name": soul.get("name") or "A man", "tier": 1, "reason": SEEK_REASON,
                 "home": src_fort, "dest": fort, "host": host, "stay_days": 9999, "guards": [],
                 "companions": [], "home_locs": {}, "beds": {}, "goal": goal}
        first = first or (host, fort, goal, visit)
        row = None
        try:
            row = tr._build_trip(cid, visit["name"], 1, src_fort, fort, "npc_visit",
                                 f"trip_{cid[:8]}_{today}_seek{int(rec.get('tries') or 0)}",
                                 {"leader": cid, "companions": [], "guards": []}, visit)
        except Exception as exc:
            print(f"[seekers] road for {cid} not built: {exc}")
        if row is None:
            continue
        _strip_former_household_tags(ctx["conn"], cid, rec)
        row["public"] = False          # a poor man's ride is not a lord's train
        tick_engine.register_journey(row)
        _note_sent(rec, host, fort, goal, today)
        return "riding"
    if first is not None:                  # courts exist but no road reaches them: he is simply there
        host, fort, goal, visit = first
        _strip_former_household_tags(ctx["conn"], cid, rec)
        from db import noble_travel
        j = {"to": fort, "char_id": cid, "party": {"leader": cid, "companions": [], "guards": []},
             "visit": visit}
        noble_travel.on_arrival(ctx["conn"], j, [], int(today))
        _note_sent(rec, host, fort, goal, today)
        return "lodged"
    return "none"


def _settle(ctx, cid, rec, fort_hint, today):
    """No court took him: he settles in the nearest town. Home, location and bed through the same writes
    castellans.release makes; is_noble is never touched (a noble is a landless gentleman there); his purse
    comes with him and his arrears claim stays owed in wages_pay's store."""
    conn = ctx["conn"]
    from db import knights
    row = seek_row(conn, cid)
    fort = (row or {}).get("dest") or fort_hint
    if row is not None:
        try:
            knights._strip_from_room_owners(conn, row.get("dest"), cid)
        except Exception:
            pass
        _drop_row(conn, cid)
    try:
        from db import knights_make
        knights_make.close_seeker_offer(conn, cid, "departed")
    except Exception:
        pass
    town = knights._fallback_settlement_outside_fort(conn, fort) if fort else ""
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
    if town:
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": town})
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": town})
        try:
            from db import castellans
            castellans._live(conn, cid, town)
        except Exception:
            pass
    rec.update(phase="settled", settled=True, town=town or "", end_day=int(today))


def _home_fort(ctx, rec):
    lord = rec.get("lord") or rec.get("from_lord") or rec.get("ex_of") or ""
    return ctx["travel"]._fort_of(lord) if lord else None


def _depart(ctx, cid, rec, soul):
    conn, today, state = ctx["conn"], ctx["today"], ctx["state"]
    if _in_service(soul, rec=rec):
        resolve(state, cid, soul.get("council_of") or soul.get("serves_cid"), today, "rehired")
        return True
    if today <= int(rec.get("day") or 0) or int(rec.get("retry") or 0) > today:
        return False
    if ctx["sent"] >= DEPARTURES_PER_DAY:
        return False                                   # a full day: he leaves tomorrow, never never
    import tick_engine
    from db.journey_runtime import travelling_cids
    if cid in travelling_cids(tick_engine._load_journeys(hydrate=False)):
        return False
    if str(rec.get("why") or "") in EX_WHYS:
        from db import dungeon
        if dungeon._in_parley(cid):
            return False          # she is in the lord's live conversation: she rides when the parley closes
    from db import household_roles as hr
    src = hr.fort_of(conn, cid) or _home_fort(ctx, rec)
    if src and _besieged(conn, src, today) is not None:
        return False          # held inside the besieged enclosure until the siege lifts
    knight = _is_knight(rec, soul)
    _strip_former_household_tags(conn, cid, rec)
    rec.pop("stale_bind", None)
    soul = _soul(conn, cid) or soul
    if not src:
        _settle(ctx, cid, rec, None, today)
        return True
    rec.setdefault("first_try", today)
    if _send(ctx, cid, rec, soul, src, knight, today) != "none":
        ctx["sent"] += 1
        if str(rec.get("why") or "") in EX_WHYS:
            try:
                # she has left the keep: whoever served her is re-pointed, the lady of the keep re-chosen
                hr.reassign(conn, cid, fort_id=src)
                hr.ensure_fort_household_roles(conn, src, is_doctor=True)
            except Exception as exc:
                print(f"[seekers] old keep of {cid} not refreshed: {exc}")
        return True
    if today - int(rec.get("first_try") or today) >= SEASON_DAYS or int(rec.get("tries") or 0) >= TRIES_MAX:
        _settle(ctx, cid, rec, src, today)
    else:
        rec["retry"] = today + RETRY_DAYS
    return True


def _kin_first(conn, host, seat):
    """The lord's own blood is seated first, by the same keyed odds ensure_council uses: true when
    his nepotism roll for this seat fires and a kinsman under his roof could take it."""
    from db import council_engine as ce
    from db.religion import h01
    if h01(f"nepotism|{host}|{seat.capitalize()}") >= ce._NEPOTISM_P:
        return False
    row = _rows(conn, "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                      "RETURN r.chaplain_title", {"id": host})
    return bool(ce._appointable_kin(conn, host, ce._ruler_seat(conn, host), row[0][0] if row else None))


def lodged_for(conn, ruler_cid, role):
    """ensure_council's door: the seeker lodged at `ruler_cid`'s court best fitted for the vacant core
    seat `role` (a title-cased role: 'Steward'...), or ''. The lord takes a man who is here before he
    mints a stranger. Only a court that pays takes him (a retrenched lord's seats stay empty anyway)."""
    seat = str(role or "").lower()
    from db import skills
    if seat not in skills.SEAT_SKILL or seat in ("captain", "chaplain"):
        return ""
    rows_ = [v for v in _load_visits(conn) if is_seek_visit(v) and v.get("host") == ruler_cid]
    if not rows_:
        return ""
    from db import council_engine as ce
    cands = ce.appoint_candidates(conn, ruler_cid, seat, cap=10 ** 6)["candidates"]
    ok = {c["cid"] for c in cands if not c.get("why_not") and not c.get("swap")}
    mine = sorted(v["leader"] for v in rows_ if v.get("leader") in ok)
    if not mine:
        return ""
    sk = skills.skills_of(conn, mine)
    return max(mine, key=lambda c: (int((sk.get(c) or {}).get(skills.SEAT_SKILL[seat], 0)), c))


def _hire(ctx, cid, rec, soul, host, fort):
    """The court takes him on: a knight's place, a vacant lay seat, or a household post."""
    conn, today, state = ctx["conn"], ctx["today"], ctx["state"]
    from db import household_roles as hr
    if _is_knight(rec, soul):
        from db import ruler_ai as ra
        if not ra.fort_needs_knight_refill(conn, fort) or not taken_on(conn, host, cid):
            return False
        roles = list(soul.get("roles") or [])
        for r in ("Household", "Household Knight"):
            if r not in roles:
                roles.append(r)
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cid, "r": roles})
        return True
    seats = _open_seats(ctx, host)
    if seats:
        from db import council_engine as ce
        from db import skills
        sk = skills.skills_of(conn, [cid]).get(cid) or {}
        for seat in sorted(seats, key=lambda s: (-int(sk.get(skills.SEAT_SKILL[s], 0)), s)):
            cands = ce.appoint_candidates(conn, host, seat, day=today, state=state,
                                          cap=10 ** 6)["candidates"]
            ok = {c["cid"] for c in cands if not c.get("why_not") and not c.get("swap")}
            if cid not in ok or _kin_first(conn, host, seat):
                continue
            if ce.appoint(conn, host, seat, cid, day=today, state=state).get("ok"):
                ctx["seats"].pop(host, None)
                return True
    roles, _why = hr.eligible_service_roles(conn, fort, cid)
    if roles and hr.take_into_service(conn, host, cid, roles[0], day=today).get("ok"):
        taken_on(conn, host, cid)
        return True
    return False


def _advance_from_court(ctx, cid, rec, soul, row, fort, today):
    """Leave `fort` along the seeker's route (next court if `tries < TRIES_MAX` and one is open, else settle)."""
    conn = ctx["conn"]
    if fort and _besieged(conn, fort, today) is not None:
        return False          # held inside the besieged enclosure until the gates open
    rec["offer_state"] = ""
    rec["guest_right_until_day"] = 0
    rec["guest_right_plea"] = ""
    rec["lord_told"] = False
    rec["told_day"] = 0
    try:
        from db import knights_make
        knights_make.close_seeker_offer(conn, cid, "departed")
    except Exception:
        pass
    if row is not None:
        try:
            from db import knights
            knights._strip_from_room_owners(conn, row.get("dest"), cid)
        except Exception:
            pass
    _drop_row(conn, cid)
    if int(rec.get("tries") or 0) >= TRIES_MAX:
        _settle(ctx, cid, rec, fort, today)
        return True
    if _send(ctx, cid, rec, soul, fort, _is_knight(rec, soul), today) == "none":
        _settle(ctx, cid, rec, fort, today)
    else:
        ctx["sent"] += 1
    return True


def _lodged(ctx, cid, rec, soul):
    conn, today, state = ctx["conn"], ctx["today"], ctx["state"]
    host, fort = rec.get("host") or "", rec.get("fort") or ""
    pid = ctx.get("pid") or ""
    row = seek_row(conn, cid)
    if row is None:
        # Taken on by a path that dropped the row (council_engine._appoint_officer's hook): close it.
        if _in_service(soul, lodged=True):
            try:
                from db import knights_make
                knights_make.close_seeker_offer(conn, cid, "taken")
            except Exception:
                pass
            resolve(state, cid, soul.get("council_of") or soul.get("serves_cid") or host, today, "taken")
        else:
            _settle(ctx, cid, rec, fort, today)
        return True

    if pid and host == pid:
        if _in_service(soul, lodged=True):
            taken_on(conn, pid, cid)
            try:
                from db import knights_make
                knights_make.close_seeker_offer(conn, cid, "taken")
            except Exception:
                pass
            resolve(state, cid, pid, today, "taken")
            return True
        lord_knows_seeker_at_court(conn, pid, cid, state=state, today=today)
        if _is_knight(rec, soul):
            try:
                from db import knights_make
                knights_make.sync_seeker_offer(conn, pid, cid, today, fin_state=state)
            except Exception:
                pass
        offer_state = str(rec.get("offer_state") or "")
        if offer_state == "guest_right":
            until_day = int(rec.get("guest_right_until_day") or 0)
            if today < until_day:
                return False
            return _advance_from_court(ctx, cid, rec, soul, row, fort, today)
        if offer_state == "asking_guest_right":
            ref_day = int(rec.get("refused_day") or today)
            if today < ref_day + GUEST_RIGHT_ASK_DAYS:
                return False
            return _advance_from_court(ctx, cid, rec, soul, row, fort, today)
        if rec.get("lord_told"):
            told_d = int(rec.get("told_day") or rec.get("lodged_day") or today)
            if today - told_d < PLAYER_SEEKER_WAIT_DAYS:
                return False
        else:
            if today - int(rec.get("lodged_day") or today) < SEASON_DAYS:
                return False
        return _advance_from_court(ctx, cid, rec, soul, row, fort, today)

    if host and (soul.get("serves_cid") == host or _in_service(soul, lodged=True)):
        taken_on(conn, host, cid)
        resolve(state, cid, host, today, "taken")
        return True
    if host and court_pays(ctx, host) and _h100("seek_hire", cid, today) < TAKE_ON_PER_100:
        if _hire(ctx, cid, rec, soul, host, fort):
            resolve(state, cid, host, today, "taken")
            return True
    if today - int(rec.get("lodged_day") or today) < SEASON_DAYS:
        return False
    return _advance_from_court(ctx, cid, rec, soul, row, fort, today)


def _step(ctx, cid, rec):
    conn, today, state = ctx["conn"], ctx["today"], ctx["state"]
    pid = ctx.get("pid") or ""
    soul = _soul(conn, cid)
    if not soul or soul["dead"]:
        _drop_row(conn, cid)
        try:
            from db import knights_make
            knights_make.close_seeker_offer(conn, cid, "died")
        except Exception:
            pass
        rec.update(phase="resolved", resolved=True, how="died", end_day=today)
        return True
    from db import dungeon
    if dungeon.edge_of(conn, cid) is not None:
        return False                                   # held in captivity: he waits for his freedom
    phase = rec.get("phase") or ""
    if phase == "":
        return _depart(ctx, cid, rec, soul)
    if phase == "riding":
        v = seek_row(conn, cid)
        if v is not None:
            rec.update(
                phase="lodged",
                lodged_day=int(v.get("arrive_day") or today),
                fort=v.get("dest"),
                host=v.get("host"),
                offer_state=str(rec.get("offer_state") or ""),
                guest_right_until_day=int(rec.get("guest_right_until_day") or 0),
                guest_right_plea=str(rec.get("guest_right_plea") or ""),
            )
            if v.get("goal") == "home" and taken_on(conn, v.get("host"), cid):
                # kin take her in at their door - the PLAYER's blood house too: an ex-wife / put-aside
                # concubine of his own family arriving home is no job-seeker to be turned out in 14 days
                resolve(state, cid, v.get("host"), today, "home")
                return True
            if pid and v.get("host") == pid:
                lord_knows_seeker_at_court(conn, pid, cid, state=state, today=today)
                if _is_knight(rec, soul):
                    try:
                        from db import knights_make
                        knights_make.sync_seeker_offer(conn, pid, cid, today, fin_state=state)
                    except Exception:
                        pass
                return True
            if v.get("goal") == "home" and taken_on(conn, v.get("host"), cid):
                resolve(state, cid, v.get("host"), today, "home")   # kin took him in at their door
            return True
        import tick_engine
        if any(j.get("char_id") == cid for j in tick_engine._load_journeys(hydrate=False)):
            return False                               # still on the road (a save mid-journey resumes)
        if rec.get("fort") and _besieged(conn, rec.get("fort"), today) is not None:
            rec["phase"] = ""
            rec["retry"] = today + 1
            return True                                # halted outside a besieged court: re-route
        _settle(ctx, cid, rec, rec.get("fort") or _home_fort(ctx, rec), today)   # the road was lost
        return True
    if phase == "lodged":
        return _lodged(ctx, cid, rec, soul)
    return False


def daily(conn, today_ord, travel):
    """Walk every live departure record one day (called from noble_travel.daily_pass, post-commit).
    -> number of records that changed. An old world with no store has nothing to route."""
    from db import finance_engine as fe
    state = fe._load_state(conn)
    store = state.get(STORE_KEY) if isinstance(state, dict) else None
    if not isinstance(store, dict) or not store:
        return 0
    live = [(cid, rec) for cid, rec in sorted(store.items()) if isinstance(rec, dict) and not _done(rec)]
    if not live:
        return 0
    ctx = _context(conn, state, today_ord, travel)
    changed = 0
    for cid, rec in live:
        try:
            if _step(ctx, cid, rec):
                changed += 1
        except Exception as exc:
            print(f"[seekers] {cid} skipped: {exc}")
    if changed:
        fe._save_state(conn, state)
    return changed


# ---------------------------------------------------------------------------
# Player-court non-omniscience, dossier readers, refusal & guest-right doors
# ---------------------------------------------------------------------------

def _now_and_today(conn, today=None) -> tuple[int, int]:
    now_min = 0
    try:
        from db import drama_engine as de
        now_min = int(de.now_abs(conn) or 0)
    except Exception:
        now_min = 0
    if today is not None and int(today or 0) > 0:
        t_ord = int(today)
        if now_min // 1440 != t_ord:
            tod = (now_min % 1440) if now_min > 0 else 480
            now_min = t_ord * 1440 + tod
        return now_min, t_ord
    if now_min > 0:
        return now_min, now_min // 1440
    r = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    if r and r[0] and r[0][0]:
        t_ord = int(r[0][0].toordinal())
        return t_ord * 1440, t_ord
    t_ord = datetime.date(1066, 1, 1).toordinal()
    return t_ord * 1440, t_ord


def _char_node(conn, cid) -> str:
    if conn is None or not cid:
        return ""
    cid = str(cid)
    try:
        import tick_engine
        if getattr(tick_engine, "_conn", None) is conn:
            locs = tick_engine._get_locations()
            if isinstance(locs, dict) and locs.get(cid):
                return str(locs[cid])
    except Exception:
        pass
    try:
        import mainref
        m = mainref.live_main()
        if m is not None and getattr(m, "conn", None) is conn:
            locs = getattr(m, "character_locations", None)
            if isinstance(locs, dict) and locs.get(cid):
                return str(locs[cid])
    except Exception:
        pass
    r = _rows(
        conn,
        "MATCH (:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"c": cid},
    )
    return str(r[0][0] or "") if r and r[0] else ""


def _in_cell_or_captive(conn, cid) -> bool:
    if conn is None or not cid:
        return False
    cid = str(cid)
    try:
        from db import dungeon
        if dungeon.edge_of(conn, cid) is not None:
            return True
    except Exception:
        pass
    node_id = _char_node(conn, cid)
    if node_id:
        try:
            from db import door_locks
            rrow = door_locks._room_row(conn, node_id)
            blob = (rrow or {}).get("blob") or {}
            if (
                blob.get("room_role") in door_locks.GAOL_ROLES
                or blob.get("plan_key") in door_locks.GAOL_ROLES
            ):
                return True
        except Exception:
            pass
    return False


def lord_knows_seeker_at_court(conn, pid, cid, state=None, today=None) -> bool:
    """True iff `cid` is an active seeker lodged at `pid`'s court AND `pid` has learned of him at the
    speed of word: hearing the arrival cry (awake, inside the walls, not in a cell), meeting face-to-face,
    or receiving delivered word/letter. Latches `rec['lord_told'] = True` once known."""
    if conn is None or not cid:
        return False
    cid = str(cid)
    if not pid:
        pid, _pf = _player_cid_and_fort(conn)
    pid = str(pid or "")
    if not pid:
        return False

    from db import finance_engine as fe
    own_state = state is None
    if own_state:
        state = fe._load_state(conn)
    v = seek_row(conn, cid)
    if not v or str(v.get("host") or "") != pid:
        return False
    store = state.setdefault(STORE_KEY, {}) if isinstance(state, dict) else {}
    rec = store.get(cid)
    if not isinstance(rec, dict):
        now_m, t_ord = _now_and_today(conn, today)
        rec = {
            "cid": cid,
            "lord": "",
            "from_lord": "",
            "top": "",
            "why": "retrenched",
            "day": int(v.get("arrive_day") or t_ord),
            "since": int(v.get("arrive_day") or t_ord),
            "phase": "lodged",
            "lodged_day": int(v.get("arrive_day") or t_ord),
            "fort": str(v.get("dest") or ""),
            "host": pid,
            "goal": str(v.get("goal") or "seek"),
            "tries": 1,
            "visited": [str(v.get("dest") or "")] if v.get("dest") else [],
        }
        store[cid] = rec
        if own_state:
            fe._save_state(conn, state)
    if _done(rec):
        return False
    if rec.get("lord_told"):
        return True

    now_min, today_ord = _now_and_today(conn, today)
    dest = str(v.get("dest") or "")
    arrive_day = int(v.get("arrive_day") or 0)
    arrive_min = arrive_day * 1440
    knows = False

    try:
        import world_clock
        from db import word
        travelling = bool(word._lord_travelling(conn, pid))
        captive = _in_cell_or_captive(conn, pid)
        is_night_now = bool(world_clock.household_night_at(int(now_min)))

        # 1. Arrival cry heard (awake, inside the walls, not in a cell) or court reception/delegation.
        if dest and not travelling and not captive:
            hrows = _rows(
                conn,
                "MATCH (:Character {id: $a})-[r:KNOWS_NAME]->(:Character {id: $b}) "
                "WHERE coalesce(r.via, '') = 'herald' AND coalesce(r.learned_minute, 0) >= $m "
                "RETURN coalesce(r.learned_minute, 0) ORDER BY r.learned_minute DESC LIMIT 1",
                {"a": pid, "b": cid, "m": arrive_min},
            )
            if hrows and not world_clock.household_night_at(int(hrows[0][0] or 0)):
                knows = True
            if not knows:
                try:
                    from db import guests
                    cmap = (guests.load_state(conn) or {}).get("court_arrivals") or {}
                    for ca in cmap.values():
                        if not isinstance(ca, dict):
                            continue
                        if str(ca.get("visitor_cid") or "") != cid or str(ca.get("fort_id") or "") != dest:
                            continue
                        if int(ca.get("arrive_day") or 0) < arrive_day:
                            continue
                        if bool(ca.get("cried_in_hall")) or str(ca.get("state") or "") in ("received", "delegated"):
                            knows = True
                            break
                except Exception:
                    pass
            if not knows:
                try:
                    from db import idle_engine as ie, knights
                    sight = ie._recall_sighting(pid, cid)
                    if sight and len(sight) >= 2:
                        s_room, s_min = str(sight[0] or ""), int(sight[1] or 0)
                        if (
                            s_room
                            and s_min >= arrive_min
                            and not world_clock.household_night_at(s_min)
                            and knights.fort_of_node(conn, s_room) == dest
                        ):
                            knows = True
                except Exception:
                    pass

        # 2. Face-to-face meeting (live parley together, or same room awake with HAS_MET).
        if not knows:
            in_parley = False
            try:
                import mainref
                m = mainref.live_main()
                members = getattr(m, "active_parley_members", None) if m is not None else None
                if members and pid in members and cid in members:
                    in_parley = True
            except Exception:
                in_parley = False
            if in_parley:
                knows = True
            elif not travelling and not captive and not is_night_now:
                p_node = _char_node(conn, pid)
                if p_node and p_node == _char_node(conn, cid):
                    met = _rows(
                        conn,
                        "MATCH (:Character {id: $a})-[:HAS_MET]-(:Character {id: $b}) "
                        "RETURN 1 ORDER BY 1 LIMIT 1",
                        {"a": pid, "b": cid},
                    )
                    if met:
                        knows = True
    except Exception:
        pass

    # 3. Delivered word or letter mentioning `cid` since arrival.
    if not knows:
        try:
            for _ev_id, raw_det in _rows(
                conn,
                "MATCH (e:EventNode) WHERE e.detail CONTAINS $cid RETURN e.id, e.detail ORDER BY e.id",
                {"cid": cid},
            ):
                if not raw_det:
                    continue
                try:
                    det = json.loads(raw_det)
                except (TypeError, ValueError):
                    continue
                if not isinstance(det, dict):
                    continue
                w = det.get("word")
                if (
                    isinstance(w, dict)
                    and w.get("state") == "delivered"
                    and cid in (w.get("subjects") or [])
                    and int(det.get("news_at") or 0) >= arrive_min
                ):
                    knows = True
                    break
        except Exception:
            pass

    if not knows:
        return False

    rec["lord_told"] = True
    rec["told_day"] = int(rec.get("told_day") or today_ord)
    if rec.get("phase") != "lodged":
        rec["phase"] = "lodged"
        rec["lodged_day"] = int(rec.get("lodged_day") or v.get("arrive_day") or today_ord)
        rec["fort"] = dest
        rec["host"] = pid
    if own_state:
        fe._save_state(conn, state)
    try:
        from db import name_knowledge
        name_knowledge.ensure_knows_name(conn, pid, cid, "arrival", int(now_min))
    except Exception:
        pass
    try:
        soul = _soul(conn, cid)
        if _is_knight(rec, soul):
            from db import knights_make
            knights_make.sync_seeker_offer(conn, pid, cid, today_ord, fin_state=state)
    except Exception:
        pass
    return True


def mark_lord_told(conn, cid, day=None) -> bool:
    """Explicitly latch `rec['lord_told'] = True` for a seeker lodged at the player's court."""
    if conn is None or not cid:
        return False
    cid = str(cid)
    pid, _pf = _player_cid_and_fort(conn)
    if not pid:
        return False
    v = seek_row(conn, cid)
    if not v or str(v.get("host") or "") != pid:
        return False
    from db import finance_engine as fe
    state = fe._load_state(conn)
    store = state.setdefault(STORE_KEY, {})
    now_min, today_ord = _now_and_today(conn, day)
    rec = store.get(cid)
    if not isinstance(rec, dict):
        rec = {
            "cid": cid,
            "lord": "",
            "from_lord": "",
            "top": "",
            "why": "retrenched",
            "day": int(v.get("arrive_day") or today_ord),
            "since": int(v.get("arrive_day") or today_ord),
            "phase": "lodged",
            "lodged_day": int(v.get("arrive_day") or today_ord),
            "fort": str(v.get("dest") or ""),
            "host": pid,
            "goal": str(v.get("goal") or "seek"),
            "tries": 1,
        }
        store[cid] = rec
    if _done(rec):
        return False
    rec["lord_told"] = True
    rec["told_day"] = int(rec.get("told_day") or today_ord)
    fe._save_state(conn, state)
    try:
        from db import name_knowledge
        name_knowledge.ensure_knows_name(conn, pid, cid, "arrival", int(now_min))
    except Exception:
        pass
    try:
        soul = _soul(conn, cid)
        if _is_knight(rec, soul):
            from db import knights_make
            knights_make.sync_seeker_offer(conn, pid, cid, today_ord, fin_state=state)
            from db import matters
            matters.bump_epoch()
    except Exception:
        pass
    return True


def sync_player_knight_seekers(conn, pid, today=None):
    """Ensure every knight seeker currently lodged at `pid`'s court has an up-to-date `knights_make` offer
    record (called from `knights_make.matter_cards`)."""
    if conn is None or not pid:
        return
    pid = str(pid)
    from db import finance_engine as fe
    from db import knights_make
    state = fe._load_state(conn)
    store = state.setdefault(STORE_KEY, {}) if isinstance(state, dict) else {}
    _now_m, today_ord = _now_and_today(conn, today)
    dirty_fin = False
    for v in _load_visits(conn):
        if not is_seek_visit(v) or str(v.get("host") or "") != pid:
            continue
        cid = str(v.get("leader") or "")
        if not cid:
            continue
        rec = store.get(cid)
        if isinstance(rec, dict) and _done(rec):
            continue
        if not isinstance(rec, dict):
            rec = {
                "cid": cid,
                "lord": "",
                "from_lord": "",
                "top": "",
                "why": "retrenched",
                "day": int(v.get("arrive_day") or today_ord),
                "since": int(v.get("arrive_day") or today_ord),
                "phase": "lodged",
                "lodged_day": int(v.get("arrive_day") or today_ord),
                "fort": str(v.get("dest") or ""),
                "host": pid,
                "goal": str(v.get("goal") or "seek"),
                "tries": 1,
            }
            store[cid] = rec
            dirty_fin = True
        elif rec.get("phase") != "lodged":
            rec["phase"] = "lodged"
            rec["lodged_day"] = int(rec.get("lodged_day") or v.get("arrive_day") or today_ord)
            rec["fort"] = str(v.get("dest") or "")
            rec["host"] = pid
            dirty_fin = True
        was_told = bool(rec.get("lord_told"))
        lord_knows_seeker_at_court(conn, pid, cid, state=state, today=today_ord)
        if bool(rec.get("lord_told")) != was_told:
            dirty_fin = True
        soul = _soul(conn, cid)
        if soul and not soul.get("dead") and _is_knight(rec, soul):
            knights_make.sync_seeker_offer(conn, pid, cid, today_ord, fin_state=state)
    if dirty_fin:
        fe._save_state(conn, state)


def seeking_service_info(conn, cid, viewer_cid="") -> dict | None:
    """Return seeker lodging/court metadata for `cid`, or `None` if not an active lodged seeker (or
    withheld by fog-of-war when `viewer_cid == pid` has not yet learned of `cid`)."""
    if conn is None or not cid:
        return None
    cid = str(cid)
    v = seek_row(conn, cid)
    if not v:
        return None
    from db import finance_engine as fe
    state = fe._load_state(conn)
    rec = ((state or {}).get(STORE_KEY) or {}).get(cid)
    if isinstance(rec, dict) and _done(rec):
        return None
    if not isinstance(rec, dict):
        rec = {}
    soul = _soul(conn, cid)
    if not soul or soul.get("dead"):
        return None
    pid, _pf = _player_cid_and_fort(conn)
    host = str(v.get("host") or "")
    viewer_cid = str(viewer_cid or "")
    if pid and host == pid and viewer_cid == pid:
        if not lord_knows_seeker_at_court(conn, pid, cid, state=state):
            return None
    offer_state = str(rec.get("offer_state") or "")
    at_player_court = bool(pid and host == pid)
    return {
        "cid": cid,
        "host": host,
        "fort_id": str(v.get("dest") or ""),
        "at_player_court": at_player_court,
        "is_knight": bool(_is_knight(rec, soul)),
        "former_role": str(rec.get("role") or ""),
        "why": str(rec.get("why") or ""),
        "goal": str(v.get("goal") or rec.get("goal") or "seek"),
        "offer_state": offer_state,
        "guest_right": offer_state == "guest_right",
        "guest_right_until_day": int(rec.get("guest_right_until_day") or 0),
        "guest_right_plea": str(rec.get("guest_right_plea") or ""),
        "can_hire": offer_state in ("", "guest_right"),
        "can_refuse": bool(at_player_court and offer_state == ""),
        "asking_guest_right": bool(at_player_court and offer_state == "asking_guest_right"),
        "lodged_day": int(rec.get("lodged_day") or v.get("arrive_day") or 0),
        "told_day": int(rec.get("told_day") or 0),
        "refused_day": int(rec.get("refused_day") or 0),
        "lord_told": bool(rec.get("lord_told")),
    }


def on_hired_into_household(conn, ruler_cid, cid, day):
    """Close seeker lodging and resolve `state['seekers'][cid]` when a household/knight hire door has
    already relocated and bedded `cid`."""
    if conn is None or not cid:
        return False
    cid = str(cid)
    row = seek_row(conn, cid)
    if row is not None:
        try:
            from db import knights
            knights._strip_from_room_owners(conn, row.get("dest"), cid)
        except Exception:
            pass
        _drop_row(conn, cid)
    try:
        from db import knights_make
        knights_make.close_seeker_offer(conn, cid, "taken")
    except Exception:
        pass
    from db import finance_engine as fe
    state = fe._load_state(conn)
    if resolve(state, cid, ruler_cid, int(day or 0), "taken"):
        fe._save_state(conn, state)
        return True
    return row is not None


def resolve_conn(conn, cid, ruler_cid="", day=0, how="taken") -> bool:
    """Resolve `state['seekers'][cid]` directly against `conn` and close any `knights_make` seeker offer."""
    if conn is None or not cid:
        return False
    cid = str(cid)
    try:
        from db import knights_make
        knights_make.close_seeker_offer(conn, cid, "taken" if how == "taken" else "closed")
    except Exception:
        pass
    from db import finance_engine as fe
    state = fe._load_state(conn)
    if resolve(state, cid, ruler_cid, int(day or 0), how):
        fe._save_state(conn, state)
        return True
    return False


def _generate_guest_right_plea(conn, pid, cid, rec, soul) -> str:
    """Generate the refused seeker's spoken plea for guest-right, or `''` when `SOVEREIGN_NO_LLM=1`
    or the voice model is unavailable (never canned dialogue)."""
    if os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return ""
    try:
        from db import word
        client = word._voice()
    except Exception:
        client = None
    if client is None:
        return ""

    from db import household_generator as hg
    name = str((soul or {}).get("name") or "A traveller").strip()
    if _is_knight(rec, soul):
        station_or_trade = "a knight without a hall"
    elif (rec or {}).get("role") == "herald" or (rec or {}).get("was_herald"):
        station_or_trade = "formerly a herald"
    elif (rec or {}).get("role"):
        rk = str(rec["role"])
        title = ((hg.ROLE_CATALOG.get(rk) or {}).get("title") or rk.replace("_", " ")).strip().lower()
        station_or_trade = f"formerly {title}" if title else ""
    elif (soul or {}).get("is_noble"):
        station_or_trade = (
            "a landless gentlewoman" if (soul or {}).get("gender") == "Female" else "a landless gentleman"
        )
    else:
        station_or_trade = "a commoner"

    vtraits = []
    try:
        trows = _rows(
            conn,
            "MATCH (c:Character {id: $c}) RETURN coalesce(c.visible_traits, [])",
            {"c": str(cid)},
        )
        if trows and trows[0] and trows[0][0]:
            vtraits = [str(t).strip() for t in trows[0][0] if str(t).strip()]
    except Exception:
        vtraits = []
    visible_traits = ", ".join(vtraits)

    why = str((rec or {}).get("why") or "")
    left_how = {
        "unpaid": "quit after wages went unpaid",
        "deserted": "rode away after wages went unpaid",
        "retrenched": "let go when the household retrenched",
        "seek_fortune": "bought a horse and set out to seek service",
    }.get(why, "")

    regard_words = ""
    try:
        from db import familiarity
        import relationship_text
        prow = _rows(conn, "MATCH (c:Character {id: $p}) RETURN c.gender", {"p": str(pid)})
        lord_female = bool(prow and prow[0] and str(prow[0][0] or "") == "Female")
        scores = familiarity.regard(conn, str(cid), str(pid)) or {}
        rw = relationship_text.regard_words_third(
            scores,
            pronoun_object="her" if lord_female else "him",
            reproach=bool(scores.get("reproach")),
            admires=bool(scores.get("admires")),
        )
        regard_words = "; ".join(
            str(rw[k]).strip() for k in ("opinion", "trust", "fear", "esteem") if rw.get(k)
        )
    except Exception:
        regard_words = ""

    raw_user = _GUEST_RIGHT_USER.format(
        name=name,
        station_or_trade=station_or_trade,
        visible_traits=visible_traits,
        left_how=left_how,
        regard_words=regard_words,
    )
    cleaned_lines = []
    for ln in raw_user.splitlines():
        s = ln.strip()
        if not s or s.endswith(": ."):
            continue
        if s.endswith(", ."):
            s = s[:-3] + "."
        cleaned_lines.append(s)
    user_msg = "\n".join(cleaned_lines)

    try:
        import llm_util
        data = llm_util.chat_json(
            client,
            _GUEST_RIGHT_SYSTEM,
            user_msg,
            temperature=0.7,
            max_tokens=220,
            timeout=20.0,
            thinking_budget=0,
        )
        line = str((data or {}).get("line") or "").strip()
        if len(line) >= 2 and line[0] == '"' and line[-1] == '"':
            line = line[1:-1].strip()
        return line.replace("*", "").strip()
    except Exception as exc:
        print(f"[seekers] guest-right plea skipped for {cid}: {exc}")
        return ""


def refuse_seeker(conn, pid, cid, day=None) -> dict:
    """Refuse household/council/knight service to a seeker lodged at `pid`'s court, transitioning him
    to `asking_guest_right` with a model-written plea (or empty string under `SOVEREIGN_NO_LLM=1`)."""
    if conn is None or not cid:
        return {"ok": False, "reason": "No seeker named."}
    cid = str(cid)
    if not pid:
        pid, _pf = _player_cid_and_fort(conn)
    pid = str(pid or "")
    if not pid:
        return {"ok": False, "reason": "You hold no court."}

    from db import finance_engine as fe
    state = fe._load_state(conn)
    _now_m, today = _now_and_today(conn, day)
    v = seek_row(conn, cid)
    soul = _soul(conn, cid)
    if not v or str(v.get("host") or "") != pid or not soul or soul.get("dead"):
        return {"ok": False, "reason": "That seeker is not at your court."}
    if not lord_knows_seeker_at_court(conn, pid, cid, state=state, today=today):
        return {"ok": False, "reason": "Word of that seeker has not yet reached you."}

    rec = state.setdefault(STORE_KEY, {}).get(cid)
    if not isinstance(rec, dict) or _done(rec):
        return {"ok": False, "reason": "That seeker has already moved on."}
    if rec.get("offer_state") == "guest_right":
        return {"ok": False, "reason": "Already lodging under your guest-right."}

    name = str(soul.get("name") or "The traveller")
    narration = f"Refused service, {name} asks guest-right for a night or two before taking the road."
    if rec.get("offer_state") != "asking_guest_right":
        plea = _generate_guest_right_plea(conn, pid, cid, rec, soul)
        rec["offer_state"] = "asking_guest_right"
        rec["refused_day"] = int(today)
        rec["guest_right_plea"] = plea
        fe._save_state(conn, state)
    else:
        plea = str(rec.get("guest_right_plea") or "")

    if _is_knight(rec, soul):
        try:
            from db import knights_make
            knights_make.sync_seeker_offer(conn, pid, cid, today, fin_state=state)
        except Exception as exc:
            print(f"[seekers] sync_seeker_offer on refuse skipped: {exc}")
    try:
        from db import matters
        matters.bump_epoch()
    except Exception:
        pass

    return {
        "ok": True,
        "cid": cid,
        "name": name,
        "state": "asking_guest_right",
        "plea": plea,
        "narration": narration,
        "guest_right_days": GUEST_RIGHT_DAYS,
        "table_cost_food": GUEST_RIGHT_FOOD_UNITS,
        "table_cost_d": GUEST_RIGHT_BOARD_D,
        "chips": ["grant_guest_right", "turn_out"],
    }


def _assign_guest_chamber(conn, fort_id, cid) -> str:
    """Place `cid` in an unoccupied guest chamber at `fort_id` (or keep his existing guest chamber if he
    already holds it), falling back to `knights.assign_bed_for` in the keep."""
    if not fort_id or not cid:
        return ""
    from db import knights
    room_rows = []
    for q in (
        "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.blob ORDER BY r.id",
        "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.blob ORDER BY r.id",
    ):
        room_rows.extend(_rows(conn, q, {"f": fort_id}))

    picked_room = ""
    picked_blob = None
    for rid, raw_blob in room_rows:
        if not rid or not raw_blob:
            continue
        try:
            blob = json.loads(raw_blob) if isinstance(raw_blob, str) else dict(raw_blob)
        except Exception:
            continue
        if not isinstance(blob, dict) or (blob.get("room_role") or blob.get("plan_key")) != "guest_chamber":
            continue
        occ = _rows(
            conn,
            "MATCH (c:Character)-[:SLEEPS_AT]->(:LocationNode {id: $r}) "
            "WHERE c.id <> $c AND coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id LIMIT 1",
            {"r": rid, "c": cid},
        )
        if not occ:
            picked_room = str(rid)
            picked_blob = blob
            break

    if picked_room:
        try:
            knights._strip_from_room_owners(conn, fort_id, cid)
        except Exception:
            pass
        if isinstance(picked_blob, dict):
            owners = [x for x in (picked_blob.get("owner_cids") or []) if x]
            if cid not in owners:
                owners.append(cid)
            picked_blob["owner_cids"] = owners
            conn.execute(
                "MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                {"r": picked_room, "b": json.dumps(picked_blob)},
            )
        conn.execute("MATCH (c:Character {id: $c})-[rel:SLEEPS_AT]->(:LocationNode) DELETE rel", {"c": cid})
        conn.execute(
            "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
            {"c": cid, "r": picked_room},
        )
        conn.execute("MATCH (c:Character {id: $c})-[rel:LOCATED_IN]->(:LocationNode) DELETE rel", {"c": cid})
        conn.execute(
            "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)",
            {"c": cid, "r": picked_room},
        )
        return picked_room

    keep_id = knights.keep_of_fort(conn, fort_id) or fort_id
    knights.assign_bed_for(conn, cid, keep_id)
    return keep_id


def answer_guest_right(conn, pid, cid, grant: bool, day=None) -> dict:
    """Grant or refuse guest-right to a refused seeker at `pid`'s court (`asking_guest_right`).
    - `grant=True`: lodges `cid` in a guest chamber for `GUEST_RIGHT_DAYS` nights, draws
      `GUEST_RIGHT_FOOD_UNITS` from the seat county store (or transfers `GUEST_RIGHT_BOARD_D` to
      `(purse.FOLK, seat_county)` — coin-conserving), and re-opens all hire chips at the unchanged fee.
    - `grant=False`: drops `cid`'s opinion of `pid` by `TURN_OUT_OPINION_DELTA`, mints public `'slight'`
      deed (moving witness esteem exclusively via `virtues.judge()` and carried by `word_spread.carry`),
      and puts `cid` straight on the road to the next court on his route."""
    if conn is None or not cid:
        return {"ok": False, "reason": "No seeker named."}
    cid = str(cid)
    if not pid:
        pid, _pf = _player_cid_and_fort(conn)
    pid = str(pid or "")
    if not pid:
        return {"ok": False, "reason": "You hold no court."}

    from db import finance_engine as fe
    state = fe._load_state(conn)
    _now_m, today = _now_and_today(conn, day)
    v = seek_row(conn, cid)
    soul = _soul(conn, cid)
    if not v or str(v.get("host") or "") != pid or not soul or soul.get("dead"):
        return {"ok": False, "reason": "That seeker is no longer at your gate."}
    rec = (state.get(STORE_KEY) or {}).get(cid)
    if not isinstance(rec, dict) or _done(rec):
        return {"ok": False, "reason": "That seeker has already moved on."}
    if rec.get("offer_state") != "asking_guest_right":
        return {"ok": False, "reason": "That seeker is not asking guest-right."}

    fort = str(v.get("dest") or rec.get("fort") or "")
    name = str(soul.get("name") or "The traveller")

    if grant:
        _assign_guest_chamber(conn, fort, cid)
        until_day = int(today) + GUEST_RIGHT_DAYS
        vs = _load_visits(conn)
        for row_v in vs:
            if is_seek_visit(row_v) and row_v.get("leader") == cid:
                row_v["depart_day"] = until_day
        _save_visits(conn, vs)

        # Conservation-safe table outlay: county food store first, else pence to (FOLK, seat_county).
        top_tid = _top_title_of(conn, state, pid)
        seat_county = ""
        if fort:
            try:
                from db import deeds
                seat_county = str(deeds.county_of_place(conn, fort) or "")
            except Exception:
                seat_county = ""
        if not seat_county:
            try:
                import player_api
                _s_tid, seat_county = player_api.primary_seat(conn, pid)
                seat_county = str(seat_county or "")
            except Exception:
                seat_county = ""

        took = 0.0
        paid_d = 0
        try:
            from db import econ
            from db import econ_catalog as ec
            from db import purse
            live_econ = conn.__dict__.get("_sov_econ_live")
            econ_st = live_econ if isinstance(live_econ, dict) else econ.load(conn)
            counties = econ_st.get("counties") or {}
            if seat_county not in counties:
                try:
                    from db import feasts
                    h_info = feasts.house_of(conn, pid)
                    sc_alt = feasts.seat_county(h_info, econ_st) or feasts.pay_county(conn, h_info, "", econ_st)
                    if sc_alt:
                        seat_county = str(sc_alt)
                except Exception:
                    pass
            if seat_county and seat_county in counties:
                food_order = ("grain_sack",) + tuple(g for g in ec.EAT_ORDER if g != "grain_sack")
                for g in food_order:
                    rem = round(GUEST_RIGHT_FOOD_UNITS - took, 4)
                    if rem <= 1e-6:
                        break
                    got = float(econ.take(econ_st, seat_county, g, rem) or 0.0)
                    took += got
                if took + 1e-6 < GUEST_RIGHT_FOOD_UNITS and top_tid:
                    paid_d = int(
                        purse.transfer(
                            conn,
                            (purse.TITLE, top_tid),
                            (purse.FOLK, seat_county),
                            GUEST_RIGHT_BOARD_D,
                            "guest_right_board",
                            partial=True,
                            key=f"guest_right_{cid}_{today}",
                            day_ord=int(today),
                            econ_st=econ_st,
                        )
                        or 0
                    )
            if live_econ is None and (took > 0 or paid_d > 0):
                econ.save(conn, econ_st)
        except Exception as exc:
            print(f"[seekers] guest-right table cost skipped: {exc}")

        rec["offer_state"] = "guest_right"
        rec["guest_right_until_day"] = until_day
        fe._save_state(conn, state)

        if _is_knight(rec, soul):
            try:
                from db import knights_make
                knights_make.sync_seeker_offer(conn, pid, cid, today, fin_state=state)
            except Exception as exc:
                print(f"[seekers] sync_seeker_offer on grant skipped: {exc}")
        try:
            from db import matters
            matters.bump_epoch()
        except Exception:
            pass

        return {
            "ok": True,
            "cid": cid,
            "granted": True,
            "state": "guest_right",
            "until_day": until_day,
            "food_drawn": round(took, 2),
            "board_paid_d": paid_d,
            "narration": f"You grant {name} guest-right for {GUEST_RIGHT_DAYS} nights.",
        }

    # Turn him out: opinion drop + public hospitality slight deed + immediate road departure.
    try:
        from db import drama_engine as de
        de._bump_edge(conn, cid, pid, "OPINION_OF", TURN_OUT_OPINION_DELTA)
    except Exception as exc:
        print(f"[seekers] opinion drop skipped for {cid}: {exc}")

    deed_id = ""
    try:
        from db import life_deeds
        knowers = [cid]
        for h_cid in (life_deeds.household(conn, fort) or []):
            if h_cid and h_cid not in knowers:
                knowers.append(h_cid)
        deed_min = int(_now_m) if (day is None or int(_now_m) // 1440 == int(today)) else int(today) * 1440
        deed_id = (
            life_deeds.mint(
                conn,
                "slight",
                pid,
                minute=deed_min,
                deed_id=f"deed_slight_{life_deeds._h(f'guest_right|{pid}|{cid}|{int(today)}')}",
                roles={cid: "offended"},
                parties=[pid],
                place_id=fort,
                fort_id=fort,
                knowers=knowers,
                facts=["what:turned from the gate without guest-right"],
                allow_player=(pid,),
            )
            or ""
        )
    except Exception as exc:
        print(f"[seekers] slight deed skipped for {cid}: {exc}")

    rec["offer_state"] = "turned_out"
    tr = _ensure_travel(conn)
    ctx = _context(conn, state, today, tr)
    _advance_from_court(ctx, cid, rec, soul, v, fort, today)
    fe._save_state(conn, state)
    try:
        from db import matters
        matters.bump_epoch()
    except Exception:
        pass

    return {
        "ok": True,
        "cid": cid,
        "granted": False,
        "state": str(rec.get("phase") or "riding"),
        "deed_id": deed_id,
        "opinion_delta": TURN_OUT_OPINION_DELTA,
        "next_fort": str(rec.get("fort") or ""),
        "settled_town": str(rec.get("town") or ""),
        "narration": f"You turn {name} from your gate.",
    }
