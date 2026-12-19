"""swearing.py — the swearing of fealty and the coronation (Epic A, phase A9).

When a ruler succeeds to his titles, his vassal rulers, household officers and
household knights come to the great hall of his seat and swear fealty to him
one by one. A King or Emperor is first crowned and anointed by the realm's
church head (or court chaplain) before the same hall.

Each oath is decided by keyed dice (`verdict`) and the swearer's nature and
ties — never by the model:
  - sworn     -> `life_deeds.oath_of_fealty`
  - grudging  -> `life_deeds.oath_of_fealty` + reluctant stance / opinion note
  - delay     -> recorded on the event; `daily()` re-rolls and turns a delay
                 past 30 days into a refusal
  - refused   -> a public `refused_fealty` deed (witnessed by the hall's awake
                 souls; betrays Loyal) + `IS_RIVAL` between refuser and lord

After each oath in the hall, the lord answers by chip (`answer`):
  - `raise`   (after sworn / grudging / delay)
  - `seize`   (after refused -> `dungeon.capture(..., reason="refused fealty")`)
  - `release` (after refused -> leaves the hall; the grudge stands)

At `close()`, any remaining or overflow swearers resolve headless by dice,
homage to the lord's own liege is recorded (`life_deeds.oath_of_fealty` +
homage letter), a coronation records the `crowned` deed, the hall is released,
and minutes reach the lord via `word.send_word`. Letting a ceremony lapse
(`mechanical=True`) resolves it headless and costs standing (`LAPSE_OPINION_COST`).
"""
import datetime
import json
import zlib

import swearing_prompts

TYPES = ("swearing", "coronation")
SWEAR_CAP = 12
NPC_SWEAR_CAP = 6

CEREMONY_HOUR = 10
CEREMONY_DURATION_MIN = 120
CEREMONY_LEAD_DAYS = 2
CEREMONY_GRACE_MIN = 120
DELAY_MAX_DAYS = 30

LAPSE_OPINION_COST = -10
GRUDGING_OPINION_COST = -5

VERDICTS = ("sworn", "grudging", "delay", "refused")

# Module weight constants for verdict(). A Loyal swearer never refuses; a
# claimant rarely swears gladly.
BASE_WEIGHTS = {
    "sworn": 72.0,
    "grudging": 16.0,
    "delay": 8.0,
    "refused": 4.0,
}

TAG_WEIGHTS = {
    "claim": {"sworn": -55.0, "grudging": 15.0, "delay": 15.0, "refused": 35.0},
    "rival": {"sworn": -50.0, "grudging": 10.0, "delay": 12.0, "refused": 35.0},
    "hates": {"sworn": -50.0, "grudging": 12.0, "delay": 12.0, "refused": 30.0},
    "cold": {"sworn": -25.0, "grudging": 22.0, "delay": 8.0, "refused": 5.0},
    "ambitious": {"sworn": -18.0, "grudging": 12.0, "delay": 10.0, "refused": 8.0},
    "deceitful": {"sworn": -10.0, "grudging": 8.0, "delay": 15.0, "refused": 2.0},
    "loyal": {"sworn": 60.0, "grudging": -8.0, "delay": -6.0, "refused": -1000.0},
    "admires": {"sworn": 35.0, "grudging": -10.0, "delay": -5.0, "refused": -10.0},
    "envious": {"sworn": -22.0, "grudging": 18.0, "delay": 10.0, "refused": 8.0},
    "child_lord": {"sworn": -15.0, "grudging": 10.0, "delay": 12.0, "refused": 5.0},
    "captive_lord": {"sworn": -20.0, "grudging": 10.0, "delay": 18.0, "refused": 8.0},
    "excommunicated_lord": {"sworn": -35.0, "grudging": 14.0, "delay": 18.0, "refused": 22.0},
}

TIER_RANK = {"Emperor": 5, "King": 4, "Duke": 3, "Count": 2, "Baron": 1}

OFFICE_PRECEDENCE = (
    "chancellor",
    "marshal",
    "steward",
    "spymaster",
    "chaplain",
    "seneschal",
    "captain_of_guard",
    "advisor",
    "court_physician",
    "herald",
)

OFFICE_LABELS = {
    "chancellor": "Chancellor",
    "marshal": "Marshal",
    "steward": "Steward",
    "spymaster": "Spymaster",
    "chaplain": "Chaplain",
    "seneschal": "Seneschal",
    "captain_of_guard": "Captain of the Guard",
    "advisor": "Advisor",
    "court_physician": "Court Physician",
    "herald": "Herald",
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def h01(key):
    """Deterministic 0..1 (matches drama_engine.h01: crc32 mod 100000)."""
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _now_abs(conn):
    try:
        from db import drama_engine as de
        return int(de.now_abs(conn))
    except Exception:
        return 0


def _today_ord(conn):
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        if row and row[0] is not None:
            return int(row[0].toordinal())
    except Exception:
        pass
    now = _now_abs(conn)
    return max(1, now // 1440) if now > 0 else datetime.date(1066, 1, 1).toordinal()


def _game_date(conn, day_ord=None):
    if day_ord is not None and int(day_ord) > 0:
        try:
            return datetime.date.fromordinal(int(day_ord))
        except Exception:
            pass
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        if row and row[0] is not None:
            return row[0]
    except Exception:
        pass
    return datetime.date(1066, 1, 1)


def _player_id(conn):
    row = _one(
        conn,
        "MATCH (p:Character) WHERE 'Player' IN p.roles "
        "RETURN p.id ORDER BY p.id LIMIT 1",
    )
    return (row[0] if row else "") or ""


def _alive(conn, cid):
    if not cid:
        return False
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
        {"c": cid},
    )
    return bool(row) and not bool(row[0])


def _name_of(conn, cid):
    if not cid:
        return ""
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.name",
        {"c": cid},
    )
    return (row[0] if row else "") or ""


def _age_of(conn, cid, day_ord=None):
    if not cid:
        return None
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.dob",
        {"c": cid},
    )
    if not row or row[0] is None:
        return None
    dob = row[0]
    d = _game_date(conn, day_ord)
    try:
        return d.year - dob.year - ((d.month, d.day) < (dob.month, dob.day))
    except Exception:
        return None


def _is_infant(conn, cid, day_ord=None):
    age = _age_of(conn, cid, day_ord)
    if age is None:
        return False
    try:
        from db import ages
        return bool(ages.is_infant(age))
    except Exception:
        return age < 2


def _is_minor(conn, cid, day_ord=None):
    age = _age_of(conn, cid, day_ord)
    if age is None:
        return False
    try:
        from db import ages
        return bool(ages.is_minor(age))
    except Exception:
        return age < 16


def _is_captive(conn, cid):
    if not cid:
        return False
    try:
        from db import dungeon
        return bool(dungeon.edge_of(conn, cid))
    except Exception:
        return False


def _next_clear_ceremony_day(day_ord):
    """Advance `day_ord` to the first day on which neither the council
    (`council_session.COUNCIL_DAYS`) nor the moot (`moot_session.MOOT_DAYS`)
    sits in the great hall."""
    busy = set()
    try:
        from db import council_session, moot_session
        busy |= set(getattr(council_session, "COUNCIL_DAYS", ()) or ())
        moot_days = getattr(
            moot_session, "MOOT_DAYS", getattr(council_session, "MOOT_DAYS", ())
        )
        busy |= set(moot_days or ())
    except Exception:
        busy = {0, 2, 4}
    d = max(1, int(day_ord))
    for _ in range(7):
        if datetime.date.fromordinal(d).weekday() not in busy:
            return d
        d += 1
    return d


def _char_at_fort(conn, cid, seat_fort):
    """True when `cid` stands inside `seat_fort`'s location tree."""
    if not cid or not seat_fort:
        return False
    try:
        from db import knights
        tree = knights._fort_node_tree(conn, seat_fort)
        row = _one(
            conn,
            "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"c": cid},
        )
        return bool(row and row[0] in tree)
    except Exception:
        return False


def _seat_guests(conn, seat_fort):
    """Return the set of character IDs who are guests (or in a guest retinue)
    at `seat_fort`."""
    if not seat_fort:
        return set()
    out = set()
    try:
        from db import guests
        out |= set(guests.lodged_at(conn, seat_fort) or ())
        st = guests.load_state(conn) or {}
        for g in (st.get("guests") or {}).values():
            if (
                g.get("host_fort_id") == seat_fort
                and g.get("status") in ("invited", "accepted", "riding", "arrived")
                and g.get("cid")
            ):
                out.add(g["cid"])
    except Exception:
        pass
    try:
        from db import noble_travel
        for v in noble_travel._load_visits():
            if v.get("dest") == seat_fort and v.get("home") != seat_fort:
                if v.get("leader"):
                    out.add(v["leader"])
                out.update(v.get("companions") or [])
                out.update(v.get("guards") or [])
    except Exception:
        pass
    out.discard(None)
    out.discard("")
    return out


def _rel_tables(conn):
    try:
        return {
            str(r[0])
            for r in _rows(conn, "CALL show_tables() RETURN name, type")
            if str(r[1]).upper() == "REL"
        }
    except Exception:
        return set()


# ---------------------------------------------------------------------------
# Seat, Great Hall, Regent, Officiant
# ---------------------------------------------------------------------------

def _seat_fort_of_ruler(conn, ruler_cid, successions=None):
    if not ruler_cid:
        return ""
    try:
        from db import knights, lieges
        top_tid = lieges.top_title(conn, ruler_cid)
        if not top_tid and successions:
            for s in successions:
                if s.get("successor_id") == ruler_cid and s.get("title_id"):
                    top_tid = s["title_id"]
                    break
        if top_tid:
            sf = knights.seat_fort_of(conn, top_tid, holder_cid=ruler_cid)
            if sf:
                return sf
    except Exception:
        pass
    try:
        from db import post_engine
        pl = post_engine.place_of_char(conn, ruler_cid)
        if pl:
            row = _one(
                conn,
                "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                {"id": pl},
            )
            if row and row[0] == "Fortification":
                return pl
    except Exception:
        pass
    return ""


def _find_great_hall(conn, fort_id):
    """Return (room_id, room_name) for the Great Hall of `fort_id`, or ('', '')."""
    if not fort_id:
        return "", ""
    rows = _rows(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE s.type = 'Structure' AND r.type = 'Room' "
        "RETURN r.id, r.name, r.blob ORDER BY r.id",
        {"f": fort_id},
    )
    fallback_id, fallback_name = "", ""
    for rid, rname, rblob in rows:
        role = ""
        if rblob:
            try:
                role = (json.loads(rblob) or {}).get("room_role") or ""
            except Exception:
                role = ""
        if role == "great_hall":
            return rid or "", rname or "Great Hall"
        if not fallback_id and "hall" in str(rname or "").lower():
            fallback_id, fallback_name = rid or "", rname or "Great Hall"
    if fallback_id:
        return fallback_id, fallback_name
    if rows:
        return rows[0][0] or "", rows[0][1] or "Great Hall"
    return "", ""


def _regent_of(conn, ruler_cid):
    """Return (regent_cid, regent_name) if `ruler_cid` is under a regent."""
    if not ruler_cid:
        return "", ""
    try:
        from db import regency
        if hasattr(regency, "regent_of"):
            res = regency.regent_of(conn, ruler_cid)
            rcid = (
                str(res.get("regent_cid") or "")
                if isinstance(res, dict)
                else str(res or "")
            )
            if rcid and _alive(conn, rcid):
                return rcid, _name_of(conn, rcid)
    except Exception:
        pass
    # Fallback if ruler is a minor or captive: check spouse/parent/chancellor at seat
    if _is_minor(conn, ruler_cid) or _is_captive(conn, ruler_cid):
        row = _one(
            conn,
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
            "WHERE coalesce(p.is_dead, false) = false "
            "RETURN p.id, p.name ORDER BY p.id LIMIT 1",
            {"c": ruler_cid},
        )
        if row and row[0]:
            return row[0], row[1] or ""
    return "", ""


def officiant_of(conn, ruler_cid, seat_fort="", *, venue=None):
    """Return (officiant_cid, officiant_name) for a coronation."""
    if not seat_fort:
        seat_fort = _seat_fort_of_ruler(conn, ruler_cid)
    if isinstance(venue, dict) and venue.get("kind") == "cathedral":
        try:
            from db import clergy_gen
            for cand in (venue.get("bishop_cid"), clergy_gen.bishop_of(conn, venue["settlement_id"]) if venue.get("settlement_id") else None, clergy_gen.church_head_of(conn, venue["county_id"]) if venue.get("county_id") else None):
                if cand and cand != ruler_cid and _alive(conn, cand) and not _is_captive(conn, cand): return cand, _name_of(conn, cand)
        except Exception: pass
    # 1. County church head of the seat's county
    if seat_fort:
        try:
            crow = _one(
                conn,
                "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                "WHERE county.type = 'County' "
                "RETURN county.id ORDER BY county.id LIMIT 1",
                {"f": seat_fort},
            )
            county_id = crow[0] if crow else ""
            if county_id:
                from db import clergy_gen
                head_cid = clergy_gen.church_head_of(conn, county_id)
                if (
                    head_cid
                    and head_cid != ruler_cid
                    and _alive(conn, head_cid)
                    and not _is_captive(conn, head_cid)
                ):
                    return head_cid, _name_of(conn, head_cid)
        except Exception:
            pass
    # 2. Court chaplain on the ruler's council or at the seat fort
    try:
        from db import council_engine, household_generator as hg
        extra = _chaplain_title(conn, ruler_cid)
        for cid, name, roles in _rows(
            conn,
            "MATCH (c:Character) WHERE c.council_of = $r "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, c.roles ORDER BY c.id",
            {"r": ruler_cid},
        ):
            if cid == ruler_cid or _is_captive(conn, cid):
                continue
            if (
                _seat_of_roles(roles or [], extra) == "chaplain"
                or hg.role_key_of(roles or []) == "chaplain"
            ):
                return cid, name or ""
        if seat_fort:
            from db import knights
            tree = sorted(knights._fort_node_tree(conn, seat_fort))
            if tree:
                for cid, name, roles in _rows(
                    conn,
                    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                    "WHERE l.id IN $locs AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, c.name, c.roles ORDER BY c.id",
                    {"locs": tree},
                ):
                    if cid == ruler_cid or _is_captive(conn, cid):
                        continue
                    if (
                        _seat_of_roles(roles or [], extra) == "chaplain"
                        or hg.role_key_of(roles or []) == "chaplain"
                    ):
                        return cid, name or ""
    except Exception:
        pass
    return "", ""


# ---------------------------------------------------------------------------
# Roster construction (precedence: vassals by tier -> officers -> knights)
# ---------------------------------------------------------------------------

def _chaplain_title(conn, ruler_cid):
    """The faith's word for the court chaplain under this ruler (council_engine
    reads the seat the same way)."""
    try:
        from db import council_engine
        return council_engine._chaplain_faith(conn, ruler_cid)[0] or "Chaplain"
    except Exception:
        return "Chaplain"


def _seat_of_roles(roles, chaplain_title=""):
    """The council seat a soul's roles name ('chancellor', 'chaplain', ...),
    or '' - council_engine._seat_of_role over each role."""
    from db import council_engine
    for r in roles or []:
        seat = council_engine._seat_of_role(r, chaplain_title)
        if seat in council_engine.SEATS:
            return seat
    return ""


def _office_key_and_rank(roles, extra_chaplain=""):
    roles = [str(r) for r in (roles or []) if r]
    try:
        from db import council_engine
        seat = _seat_of_roles(roles, extra_chaplain)
        if seat in OFFICE_PRECEDENCE:
            return seat, OFFICE_LABELS.get(seat, seat.title())
    except Exception:
        pass
    try:
        from db import household_generator as hg
        rk = hg.role_key_of(roles)
        if rk in OFFICE_PRECEDENCE:
            return rk, OFFICE_LABELS.get(rk, rk.title())
    except Exception:
        pass
    low_map = {r.lower(): r for r in roles}
    for ok in OFFICE_PRECEDENCE:
        lbl = OFFICE_LABELS.get(ok, ok).lower()
        if lbl in low_map:
            return ok, OFFICE_LABELS.get(ok, low_map[lbl])
    return "", ""


def _gather_all_swearers(conn, ruler_cid, seat_fort="", predecessor_ids=()):
    """Gather all living swearers for `ruler_cid` in strict precedence order:
    1. Vassals first by tier (King > Duke > Count > Baron, then cid)
    2. Household / council officers by council precedence (OFFICE_PRECEDENCE, then cid)
    3. Household knights (by cid)
    Returns a full list of `{cid, name, kind, rank}` (caller slices SWEAR_CAP).
    """
    if not ruler_cid:
        return []
    if not seat_fort:
        seat_fort = _seat_fort_of_ruler(conn, ruler_cid)

    seen = {ruler_cid}
    vassals = []
    officers = []
    knights_list = []
    seat_guest_cids = _seat_guests(conn, seat_fort) if seat_fort else set()

    # 1. Vassal rulers
    try:
        from db import lieges
        v_cids = set()
        for (vcid,) in _rows(
            conn,
            "MATCH (v:Character)-[:HOLDS_TITLE]->(vt:TitleNode)"
            "-[:DE_FACTO_VASSAL_OF]->(lt:TitleNode)"
            "<-[:HOLDS_TITLE]-(r:Character {id: $r}) "
            "WHERE coalesce(v.is_dead, false) = false AND v.id <> $r "
            "AND coalesce(vt.independent_since, 0) = 0 "
            "RETURN DISTINCT v.id ORDER BY v.id",
            {"r": ruler_cid},
        ):
            if vcid and lieges.liege_of(conn, vcid) in (ruler_cid, None):
                v_cids.add(vcid)
        tiers = lieges.top_tiers_of(conn, sorted(v_cids)) if v_cids else {}
        v_rows = []
        for vcid in sorted(v_cids):
            if vcid in seen or not _alive(conn, vcid):
                continue
            age = _age_of(conn, vcid)
            if age is not None and age < 6:
                continue
            tier = tiers.get(vcid) or "Baron"
            v_rows.append((-TIER_RANK.get(tier, 1), vcid, _name_of(conn, vcid), tier))
        v_rows.sort(key=lambda t: (t[0], t[1]))
        for _neg_r, vcid, vname, tier in v_rows:
            seen.add(vcid)
            vassals.append({
                "cid": vcid,
                "name": vname or "someone",
                "kind": "vassal",
                "rank": tier,
            })
    except Exception as exc:
        print(f"[swearing] vassals gather skipped: {exc}")

    # 2. Council & high household officers
    try:
        from db import council_engine, knights
        extra_chaplain = _chaplain_title(conn, ruler_cid)
        lords = [c for c in dict.fromkeys([ruler_cid, *(predecessor_ids or ())]) if c]
        lords_set = set(lords)
        cand_map = {}  # cid -> (name, roles, council_of)
        if lords:
            for cid, name, roles, c_of in _rows(
                conn,
                "MATCH (c:Character) WHERE c.council_of IN $lords "
                "AND coalesce(c.is_dead, false) = false "
                "RETURN c.id, c.name, c.roles, coalesce(c.council_of, '') ORDER BY c.id",
                {"lords": lords},
            ):
                if cid and cid not in seen:
                    cand_map[cid] = (name or "", list(roles or []), str(c_of or ""))
        if seat_fort:
            tree = sorted(knights._fort_node_tree(conn, seat_fort))
            homes = knights.seat_homes(conn, seat_fort)
            if tree:
                for cid, name, roles, c_of in _rows(
                    conn,
                    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                    "WHERE l.id IN $locs AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, c.name, c.roles, coalesce(c.council_of, '') ORDER BY c.id",
                    {"locs": tree},
                ):
                    if cid and cid not in seen and cid not in cand_map:
                        cand_map[cid] = (name or "", list(roles or []), str(c_of or ""))
            if homes:
                knights._ensure_home_col(conn)
                for cid, name, roles, c_of in _rows(
                    conn,
                    "MATCH (c:Character) WHERE c.home_id IN $homes "
                    "AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, c.name, c.roles, coalesce(c.council_of, '') ORDER BY c.id",
                    {"homes": homes},
                ):
                    if cid and cid not in seen and cid not in cand_map:
                        cand_map[cid] = (name or "", list(roles or []), str(c_of or ""))

        o_rows = []
        for cid, (name, roles, c_of) in cand_map.items():
            if cid in seen:
                continue
            if c_of and c_of not in lords_set:
                continue
            if cid in seat_guest_cids:
                continue
            if _is_captive(conn, cid):
                continue
            age = _age_of(conn, cid)
            if age is not None and age < 12:
                continue
            okey, orank = _office_key_and_rank(roles, extra_chaplain)
            if not okey:
                continue
            prec = (
                OFFICE_PRECEDENCE.index(okey)
                if okey in OFFICE_PRECEDENCE
                else len(OFFICE_PRECEDENCE)
            )
            o_rows.append((prec, cid, name, orank))
        o_rows.sort(key=lambda t: (t[0], t[1]))
        for _prec, cid, name, orank in o_rows:
            seen.add(cid)
            officers.append({
                "cid": cid,
                "name": name or "someone",
                "kind": "officer",
                "rank": orank,
            })
    except Exception as exc:
        print(f"[swearing] officers gather skipped: {exc}")

    # 3. Household knights
    try:
        from db import household_generator as hg, knights
        lords_set = {c for c in [ruler_cid, *(predecessor_ids or ())] if c}
        k_map = {}
        if seat_fort:
            tree = sorted(knights._fort_node_tree(conn, seat_fort))
            homes = knights.seat_homes(conn, seat_fort)
            if homes:
                knights._ensure_home_col(conn)
                for cid, name, roles, c_of in _rows(
                    conn,
                    "MATCH (c:Character) WHERE c.home_id IN $homes "
                    "AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, c.name, c.roles, coalesce(c.council_of, '') ORDER BY c.id",
                    {"homes": homes},
                ):
                    if cid and cid not in seen:
                        k_map[cid] = (name or "", list(roles or []), str(c_of or ""))
            if tree:
                for cid, name, roles, c_of in _rows(
                    conn,
                    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                    "WHERE l.id IN $locs AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, c.name, c.roles, coalesce(c.council_of, '') ORDER BY c.id",
                    {"locs": tree},
                ):
                    if cid and cid not in seen and cid not in k_map:
                        k_map[cid] = (name or "", list(roles or []), str(c_of or ""))
        for cid in sorted(k_map):
            name, roles, c_of = k_map[cid]
            if cid in seen:
                continue
            if c_of and c_of not in lords_set:
                continue
            if cid in seat_guest_cids:
                continue
            if "Household Knight" not in roles and hg.role_key_of(roles) != "household_knight":
                continue
            if _is_captive(conn, cid):
                continue
            seen.add(cid)
            knights_list.append({
                "cid": cid,
                "name": name or "someone",
                "kind": "knight",
                "rank": "Household Knight",
            })
    except Exception as exc:
        print(f"[swearing] knights gather skipped: {exc}")

    return vassals + officers + knights_list


# ---------------------------------------------------------------------------
# EventNode storage helpers
# ---------------------------------------------------------------------------

def _load_event(conn, ev_id):
    if not ev_id:
        return None, None
    row = _one(
        conn,
        "MATCH (e:EventNode {id: $id}) "
        "RETURN e.id, e.type, e.fort_id, e.room_id, e.room_name, "
        "e.subject_id, e.target_id, e.state, e.abs_minute, e.duration_min, e.detail",
        {"id": ev_id},
    )
    if not row:
        return None, None
    node = {
        "id": row[0] or "",
        "type": row[1] or "swearing",
        "fort_id": row[2] or "",
        "room_id": row[3] or "",
        "room_name": row[4] or "Great Hall",
        "subject_id": row[5] or "",
        "target_id": row[6] or "",
        "state": row[7] or "",
        "abs_minute": int(row[8] or 0),
        "duration_min": int(row[9] or CEREMONY_DURATION_MIN),
        "detail": row[10] or "",
    }
    try:
        det = json.loads(node["detail"]) if node["detail"] else {}
    except Exception:
        det = {}
    if not isinstance(det, dict):
        det = {}
    return node, det


def _save_detail(conn, ev_id, det, state=None, abs_minute=None):
    if not ev_id:
        return
    if state is not None and abs_minute is not None:
        conn.execute(
            "MATCH (e:EventNode {id: $id}) "
            "SET e.detail = $d, e.state = $s, e.abs_minute = $at",
            {"id": ev_id, "d": json.dumps(det), "s": str(state), "at": int(abs_minute)},
        )
    elif state is not None:
        conn.execute(
            "MATCH (e:EventNode {id: $id}) SET e.detail = $d, e.state = $s",
            {"id": ev_id, "d": json.dumps(det), "s": str(state)},
        )
    else:
        conn.execute(
            "MATCH (e:EventNode {id: $id}) SET e.detail = $d",
            {"id": ev_id, "d": json.dumps(det)},
        )


def _write_seat_pending(conn, fort_id, pending_obj):
    if not fort_id:
        return
    try:
        from db import drama_engine as de
        blob = de._fort_blob(conn, fort_id)
        if pending_obj is None:
            blob.pop("swearing_pending", None)
        else:
            blob["swearing_pending"] = pending_obj
        de._write_fort_blob(conn, fort_id, blob)
    except Exception:
        pass


def active_ceremony_for(conn, ruler_cid=None):
    """Return the active or pending ceremony `ev_id` for `ruler_cid`
    (defaulting to the player), or None."""
    pid = _player_id(conn)
    ruler_cid = str(ruler_cid or pid or "")
    if not ruler_cid:
        return None
    row = _one(
        conn,
        "MATCH (e:EventNode) "
        "WHERE e.type IN ['swearing', 'coronation'] AND e.subject_id = $r "
        "AND e.state IN ['pending', 'scheduled', 'gathering', 'open'] "
        "RETURN e.id ORDER BY e.abs_minute DESC, e.id LIMIT 1",
        {"r": ruler_cid},
    )
    if row:
        return row[0]
    if pid and ruler_cid == pid:
        row = _one(
            conn,
            "MATCH (e:EventNode) "
            "WHERE e.type IN ['swearing', 'coronation'] "
            "AND e.state = 'pending' "
            "RETURN e.id ORDER BY e.abs_minute DESC, e.id LIMIT 1",
        )
        if row:
            return row[0]
    return None


def ceremony_at_room(conn, room_id, now_min=None):
    """Return `{ev_id, type, hour, can_convene, abs_minute, ends_abs, room_id,
    room_name, fort_id}` when today's ceremony for the player stands in
    `room_id`, else None. Used by `main.py` `room_view`."""
    if not room_id:
        return None
    pid = _player_id(conn)
    if not pid:
        return None
    now_min = int(now_min if now_min is not None else _now_abs(conn))
    today = now_min // 1440
    rows = _rows(
        conn,
        "MATCH (e:EventNode) "
        "WHERE e.type IN ['swearing', 'coronation'] AND e.subject_id = $p "
        "AND e.state IN ['scheduled', 'gathering', 'open'] "
        "RETURN e.id, e.type, e.abs_minute, e.duration_min, e.room_id, e.room_name, "
        "e.fort_id, e.detail ORDER BY e.abs_minute, e.id",
        {"p": pid},
    )
    from db import liege_homage as _lh
    for ev_id, ev_type, abs_min, dur_min, eroom, rname, fort_id, raw_det in rows:
        abs_min = int(abs_min or 0)
        dur_min = int(dur_min or CEREMONY_DURATION_MIN)
        if abs_min // 1440 != today:
            continue
        try:
            det = json.loads(raw_det) if raw_det else {}
        except Exception:
            det = {}
        if isinstance(det, dict) and (det.get("phase") == "done" or det.get("closed")):
            continue
        if eroom != room_id:
            if ev_type != "coronation" or not _lh.matches_cathedral_room(conn, room_id, det.get("venue")): continue
            conn.execute("MATCH (e:EventNode {id: $i}) SET e.room_id = $r", {"i": ev_id, "r": room_id})
        can_convene = (
            abs_min - 30 <= now_min <= abs_min + CEREMONY_GRACE_MIN
            and not _is_captive(conn, pid)
            and not _is_infant(conn, pid, today)
        )
        return {
            "ev_id": ev_id,
            "type": ev_type or "swearing",
            "hour": (abs_min % 1440) // 60,
            "can_convene": bool(can_convene),
            "abs_minute": abs_min,
            "ends_abs": abs_min + dur_min,
            "room_id": room_id,
            "room_name": rname or "Great Hall",
            "fort_id": fort_id or "",
        }
    return None


# ---------------------------------------------------------------------------
# 1. roster(conn, ev_id)
# ---------------------------------------------------------------------------

def roster(conn, ev_id):
    """Return `[{cid, name, kind: 'officer'|'knight'|'vassal', rank}, ...]` in
    precedence order (vassals first by tier, then officers by council
    precedence, then knights), at most `SWEAR_CAP = 12` in the hall."""
    node, det = _load_event(conn, ev_id)
    if not node or det is None:
        return []
    saved = det.get("roster")
    if isinstance(saved, list) and saved:
        out = []
        for item in saved[:SWEAR_CAP]:
            if not isinstance(item, dict) or not item.get("cid"):
                continue
            cid = item["cid"]
            if not _alive(conn, cid):
                continue
            out.append({
                "cid": cid,
                "name": item.get("name") or _name_of(conn, cid) or "someone",
                "kind": item.get("kind") or "officer",
                "rank": item.get("rank") or "",
            })
        return out
    all_sw = _gather_all_swearers(
        conn,
        node["subject_id"],
        seat_fort=node["fort_id"],
        predecessor_ids=det.get("predecessor_ids") or (),
    )
    det["roster"] = all_sw[:SWEAR_CAP]
    det["overflow"] = all_sw[SWEAR_CAP:]
    _save_detail(conn, ev_id, det)
    return list(det["roster"])


# ---------------------------------------------------------------------------
# 2. verdict(conn, ev_id, cid)
# ---------------------------------------------------------------------------

def _is_excommunicated_to(conn, lord_cid, cid):
    try:
        from db import outfit_store, religion, religion_catalog as _rc
        if not outfit_store.has_column(conn, "Character", "excommunicated"): return False
        row = _one(conn, "MATCH (c:Character {id: $l}) RETURN coalesce(c.excommunicated, false)", {"l": lord_cid})
        if not row or not bool(row[0]): return False
        lf, cf = religion.religion_of(conn, lord_cid)[0], religion.religion_of(conn, cid)[0]
        return not (lf and cf and _rc.resolve_id(lf) != _rc.resolve_id(cf))
    except Exception: return False


def _why_tags(conn, lord_cid, cid):
    """Compute the reason tags for `cid` swearing to `lord_cid`:
    "claim", "rival", "hates", "cold", "ambitious", "deceitful", "loyal",
    "admires", "envious", "child_lord", "captive_lord", "excommunicated_lord"."""
    why = []
    if not cid or not lord_cid:
        return why
    rels = _rel_tables(conn)

    # 1. "claim": holds CLAIM_ON one of the lord's titles
    if "CLAIM_ON" in rels:
        crow = _one(
            conn,
            "MATCH (c:Character {id: $c})-[:CLAIM_ON]->(t:TitleNode)"
            "<-[:HOLDS_TITLE]-(l:Character {id: $l}) "
            "RETURN t.id ORDER BY t.id LIMIT 1",
            {"c": cid, "l": lord_cid},
        )
        if crow:
            why.append("claim")

    # 2. "rival": IS_RIVAL between cid and lord_cid
    if "IS_RIVAL" in rels:
        rrow = _one(
            conn,
            "MATCH (a:Character {id: $c})-[:IS_RIVAL]-(b:Character {id: $l}) "
            "RETURN b.id ORDER BY b.id LIMIT 1",
            {"c": cid, "l": lord_cid},
        )
        if rrow:
            why.append("rival")

    # 3. "hates" (<= -40) / "cold" (<= -10)
    op = 0
    if "OPINION_OF" in rels:
        orow = _one(
            conn,
            "MATCH (a:Character {id: $c})-[r:OPINION_OF]->(b:Character {id: $l}) "
            "RETURN r.score",
            {"c": cid, "l": lord_cid},
        )
        op = int(orow[0] or 0) if orow else 0
    if op <= -40:
        why.append("hates")
    elif op <= -10:
        why.append("cold")

    # 4. Character traits & values: "ambitious", "deceitful", "loyal"
    trow = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN c.visible_traits, c.hidden_traits, c.values",
        {"c": cid},
    )
    poles = set()
    if trow:
        poles = set((trow[0] or []) + (trow[1] or []) + (trow[2] or []))
    if "Ambitious" in poles:
        why.append("ambitious")
    if "Deceitful" in poles:
        why.append("deceitful")
    if "Loyal" in poles:
        why.append("loyal")

    # 5. "admires" / "envious": ESTEEM_OF flags
    try:
        from db import virtues
        erow = virtues.esteem_row(conn, cid, lord_cid)
        if erow and erow.get("admires"):
            why.append("admires")
        elif erow and erow.get("reproach"):
            why.append("envious")
    except Exception:
        pass

    # 6. "child_lord" / "captive_lord" / "excommunicated_lord"
    if _is_minor(conn, lord_cid):
        why.append("child_lord")
    if _is_captive(conn, lord_cid):
        why.append("captive_lord")
    if _is_excommunicated_to(conn, lord_cid, cid):
        why.append("excommunicated_lord")

    return why


def _roll_verdict(ev_id, cid, why, salt=""):
    """Deterministic weighted roll over VERDICTS for `(ev_id, cid)`."""
    weights = dict(BASE_WEIGHTS)
    for tag in why or ():
        deltas = TAG_WEIGHTS.get(tag)
        if deltas:
            for k, dv in deltas.items():
                weights[k] = weights.get(k, 0.0) + dv
    # Binding rule: a Loyal swearer never refuses.
    if "loyal" in (why or ()):
        weights["refused"] = 0.0
    for k in VERDICTS:
        weights[k] = max(0.0, float(weights.get(k, 0.0)))
    total = sum(weights[k] for k in VERDICTS)
    if total <= 0.0:
        return "sworn"
    key = f"swear|{ev_id}|{cid}" if not salt else f"swear|{ev_id}|{cid}|{salt}"
    u = h01(key) * total
    acc = 0.0
    for k in VERDICTS:
        acc += weights[k]
        if u < acc:
            return k
    return "sworn"


def verdict(conn, ev_id, cid):
    """Return `{"verdict": "sworn"|"grudging"|"delay"|"refused", "why": [tags]}`.
    Keyed dice `h01(f"swear|{ev_id}|{cid}")`, deterministic, computed ONCE and
    stored on the event."""
    cid = str(cid or "")
    ev_id = str(ev_id or "")
    node, det = _load_event(conn, ev_id)
    if det is not None:
        cached = (det.get("verdicts") or {}).get(cid)
        if isinstance(cached, dict) and cached.get("verdict") in VERDICTS:
            return {
                "verdict": cached["verdict"],
                "why": list(cached.get("why") or []),
            }
    lord_cid = (
        (node.get("subject_id") if node else "")
        or (det.get("lord_cid") if det else "")
        or _player_id(conn)
    )
    why = _why_tags(conn, lord_cid, cid)
    chosen = _roll_verdict(ev_id, cid, why)
    res = {"verdict": chosen, "why": why}
    if node is not None and det is not None and cid:
        det.setdefault("verdicts", {})[cid] = res
        _save_detail(conn, ev_id, det)
    return dict(res)


# ---------------------------------------------------------------------------
# 3. apply_oath(conn, ev_id, cid)
# ---------------------------------------------------------------------------

def _hall_witnesses(conn, room_id, fort_id, exclude=()):
    """Awake souls in the great hall (plus household fallback when off-screen)."""
    excl = {c for c in (exclude or ()) if c}
    out = []
    seen = set(excl)
    if room_id:
        try:
            import tick_engine
            locs = tick_engine._get_locations() or {}
            for cid, rloc in sorted(locs.items()):
                if rloc == room_id and cid not in seen and _alive(conn, cid):
                    seen.add(cid)
                    out.append(cid)
        except Exception:
            pass
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"r": room_id},
        ):
            if cid and cid not in seen:
                seen.add(cid)
                out.append(cid)
    if fort_id:
        try:
            from db import life_deeds
            for cid in life_deeds.household(conn, fort_id):
                if cid and cid not in seen:
                    seen.add(cid)
                    out.append(cid)
        except Exception:
            pass
    return out


def _ensure_rival(conn, refuser_cid, lord_cid):
    """Ensure IS_RIVAL exists between `refuser_cid` and `lord_cid` (idempotent)."""
    if not refuser_cid or not lord_cid or refuser_cid == lord_cid:
        return
    for a, b in ((refuser_cid, lord_cid), (lord_cid, refuser_cid)):
        row = _one(
            conn,
            "MATCH (x:Character {id: $a})-[r:IS_RIVAL]->(y:Character {id: $b}) "
            "RETURN y.id ORDER BY y.id LIMIT 1",
            {"a": a, "b": b},
        )
        if not row:
            conn.execute(
                "MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                "CREATE (x)-[:IS_RIVAL]->(y)",
                {"a": a, "b": b},
            )


def _council_knowers(conn, ruler_cid):
    """Living councillors of `ruler_cid` (`c.council_of = ruler_cid`)."""
    if not ruler_cid:
        return []
    try:
        return [
            r[0]
            for r in _rows(
                conn,
                "MATCH (c:Character) WHERE c.council_of = $r "
                "AND coalesce(c.is_dead, false) = false "
                "RETURN c.id ORDER BY c.id",
                {"r": ruler_cid},
            )
            if r[0] and r[0] != ruler_cid
        ]
    except Exception:
        return []


def _mint_oath_of_fealty(
    conn, vassal_cid, lord_cid, minute, place_id="", fort_id="", knowers=None
):
    if not vassal_cid or not lord_cid or vassal_cid == lord_cid:
        return ""
    try:
        from db import life_deeds
        minute = int(minute or _now_abs(conn))
        if knowers is None:
            return (
                life_deeds.oath_of_fealty(
                    conn, vassal_cid, lord_cid, minute, place_id=place_id
                )
                or ""
            )
        place = place_id or life_deeds.location_of(conn, lord_cid)
        fort = fort_id or life_deeds.home_fort(conn, place)
        did = life_deeds.mint(
            conn,
            "oath_of_fealty",
            vassal_cid,
            minute=minute,
            deed_id=f"deed_fealty_{life_deeds._h(f'{vassal_cid}|{lord_cid}|{minute // 1440}')}",
            roles={lord_cid: "lord"},
            parties=[vassal_cid, lord_cid],
            knowers=list(knowers),
            place_id=place,
            fort_id=fort,
            allow_player=(vassal_cid, lord_cid),
        )
        return did or ""
    except Exception as exc:
        print(f"[swearing] oath_of_fealty skipped: {exc}")
        return ""


def _mint_refused_fealty(
    conn, vassal_cid, lord_cid, minute, room_id="", fort_id="", knowers=None
):
    if not vassal_cid or not lord_cid or vassal_cid == lord_cid:
        return ""
    try:
        from db import life_deeds
        minute = int(minute or _now_abs(conn))
        place = room_id or life_deeds.location_of(conn, lord_cid)
        fort = fort_id or life_deeds.home_fort(conn, place)
        if knowers is None:
            witnesses = _hall_witnesses(
                conn, place, fort, exclude=(vassal_cid, lord_cid)
            )
            knowers_list = (
                witnesses
                + life_deeds.kin_circle(conn, vassal_cid)
                + life_deeds.kin_circle(conn, lord_cid)
            )
        else:
            knowers_list = list(knowers)
        did = life_deeds.mint(
            conn,
            "refused_fealty",
            vassal_cid,
            minute=minute,
            deed_id=f"deed_refused_fealty_{life_deeds._h(f'{vassal_cid}|{lord_cid}|{minute // 1440}')}",
            roles={lord_cid: "lord"},
            parties=[vassal_cid, lord_cid],
            knowers=knowers_list,
            place_id=place,
            fort_id=fort,
            via="saw" if room_id and knowers is None else "told",
            allow_player=(vassal_cid, lord_cid),
        )
        return did or ""
    except Exception as exc:
        print(f"[swearing] refused_fealty mint skipped: {exc}")
        return ""


def _mint_crowned(
    conn, ruler_cid, officiant_cid, minute, room_id="", fort_id="", knowers=None
):
    if not ruler_cid:
        return ""
    try:
        from db import life_deeds
        minute = int(minute or _now_abs(conn))
        place = room_id or life_deeds.location_of(conn, ruler_cid)
        fort = fort_id or life_deeds.home_fort(conn, place)
        roles = {}
        parties = [ruler_cid]
        allow = [ruler_cid]
        if officiant_cid and officiant_cid != ruler_cid:
            roles[officiant_cid] = "officiant"
            parties.append(officiant_cid)
            allow.append(officiant_cid)
        if knowers is None:
            witnesses = _hall_witnesses(conn, place, fort, exclude=parties)
            knowers_list = witnesses + life_deeds.kin_circle(conn, ruler_cid)
        else:
            knowers_list = list(knowers)
        did = life_deeds.mint(
            conn,
            "crowned",
            ruler_cid,
            minute=minute,
            deed_id=f"deed_crowned_{life_deeds._h(f'{ruler_cid}|{minute // 1440}')}",
            roles=roles,
            parties=parties,
            knowers=knowers_list,
            place_id=place,
            fort_id=fort,
            via="saw" if room_id and knowers is None else "told",
            allow_player=tuple(allow),
        )
        return did or ""
    except Exception as exc:
        print(f"[swearing] crowned mint skipped: {exc}")
        return ""


def apply_oath(conn, ev_id, cid):
    """Apply the oath for `cid` on `ev_id` according to `verdict(conn, ev_id, cid)`:
      - sworn / grudging -> `life_deeds.oath_of_fealty` (grudging also records a
        small opinion note and reluctant stance)
      - delay            -> recorded on the event for `daily()`
      - refused          -> `refused_fealty` deed (hall's awake souls witness) +
                            `IS_RIVAL` between refuser and lord
    Idempotent."""
    ev_id = str(ev_id or "")
    cid = str(cid or "")
    node, det = _load_event(conn, ev_id)
    if not node or det is None or not cid:
        return {"ok": False, "error": "not_found"}

    v_info = verdict(conn, ev_id, cid)
    v = v_info["verdict"]
    why = v_info["why"]

    # Reload detail after verdict() stored the roll
    node, det = _load_event(conn, ev_id)
    done_map = det.setdefault("done", {})
    if cid in done_map:
        det["current"] = cid
        _save_detail(conn, ev_id, det)
        return {
            "ok": True,
            "ev_id": ev_id,
            "cid": cid,
            "verdict": done_map[cid],
            "why": why,
            "deed_id": (det.get("deed_ids") or {}).get(cid, ""),
            "already": True,
        }

    lord_cid = node["subject_id"] or det.get("lord_cid") or ""
    room_id = node["room_id"] or ""
    fort_id = node["fort_id"] or ""
    minute = (
        _now_abs(conn)
        or int(node.get("abs_minute") or 0)
        or (_today_ord(conn) * 1440 + CEREMONY_HOUR * 60)
    )
    today_ord = max(1, int(minute) // 1440)
    deed_id = ""

    if v in ("sworn", "grudging"):
        try:
            from db import life_deeds
            deed_id = (
                life_deeds.oath_of_fealty(
                    conn, cid, lord_cid, minute, place_id=room_id
                )
                or ""
            )
        except Exception as exc:
            print(f"[swearing] oath_of_fealty skipped: {exc}")
        if v == "grudging":
            if deed_id:
                try:
                    from db import deeds
                    deeds.restance(
                        conn, cid, deed_id, "reluctant", "grudging", minute=minute
                    )
                except Exception:
                    pass
            try:
                from db.drama_engine import _bump_edge
                _bump_edge(conn, cid, lord_cid, "OPINION_OF", GRUDGING_OPINION_COST)
                if lord_cid and lord_cid != _player_id(conn):
                    _bump_edge(
                        conn, lord_cid, cid, "OPINION_OF", GRUDGING_OPINION_COST
                    )
            except Exception:
                pass
    elif v == "delay":
        det.setdefault("delayed", {})[cid] = {
            "since_day": today_ord,
            "rerolls": 0,
        }
    elif v == "refused":
        deed_id = _mint_refused_fealty(
            conn, cid, lord_cid, minute, room_id=room_id, fort_id=fort_id
        )
        _ensure_rival(conn, cid, lord_cid)

    done_map[cid] = v
    if deed_id:
        det.setdefault("deed_ids", {})[cid] = deed_id
    det["current"] = cid
    if det.get("phase") in ("pending", "scheduled", None, ""):
        det["phase"] = "open"
    _save_detail(conn, ev_id, det)
    return {
        "ok": True,
        "ev_id": ev_id,
        "cid": cid,
        "verdict": v,
        "why": why,
        "deed_id": deed_id,
    }


# ---------------------------------------------------------------------------
# 4. answer(conn, ev_id, cid, choice)
# ---------------------------------------------------------------------------

def _release_attendee_hold(conn, cid, room_id=""):
    if not cid:
        return
    try:
        from db import order_engine as oe
        oe.clear(conn, cid)
    except Exception:
        pass
    try:
        from db import idle_engine as ie
        g = (ie._notes.get(cid) or {}).get("goto")
        if g and (not room_id or room_id in (g.get("dest"), g.get("final"))):
            ie._notes[cid].pop("goto", None)
    except Exception:
        pass


def _send_from_hall(conn, cid, fort_id, hall_id):
    """Let a released refuser walk out of the hall."""
    _release_attendee_hold(conn, cid, hall_id)
    if not cid or not fort_id:
        return
    try:
        from db import idle_engine as ie
        row = _one(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' AND r.id <> $h "
            "RETURN r.id, r.name ORDER BY r.id LIMIT 1",
            {"f": fort_id, "h": hall_id or ""},
        )
        if row and row[0]:
            locs = {}
            try:
                import tick_engine
                locs = tick_engine._get_locations() or {}
            except Exception:
                locs = {}
            ie.send_to(
                conn,
                fort_id,
                cid,
                _name_of(conn, cid),
                row[0],
                row[1] or "the courtyard",
                locs,
                _now_abs(conn),
                why="left_hall",
            )
    except Exception:
        pass


def _answer_narration(lord_name, swearer_name, choice):
    if choice == "raise":
        return swearing_prompts.RAISE_NARRATION.format(
            lord=lord_name, name=swearer_name
        )
    if choice == "seize":
        return swearing_prompts.SEIZE_NARRATION.format(
            lord=lord_name, name=swearer_name
        )
    if choice == "release":
        return swearing_prompts.RELEASE_NARRATION.format(
            lord=lord_name, name=swearer_name
        )
    return ""


def _close_guest_errand_for_seize(conn, ev_id, cid, today_ord):
    """End `cid`'s guest errand before `dungeon.capture` so his home bed is
    restored before capture snapshots it, and mark his guest entry closed
    (with no cancellation word) so `guests.tick`/`guests.close` never pops him
    out of his cell."""
    if not cid:
        return
    try:
        from db import guests, noble_travel
        guests._ensure_noble_travel(conn)
        state = guests.load_state(conn)
        guests_map = state.get("guests") or {}
        dirty = False
        dropped_mids = set()
        for mid in sorted(guests_map):
            g = guests_map[mid]
            if str(g.get("cid") or "") != str(cid):
                continue
            if ev_id and str(g.get("event_id") or "") not in ("", str(ev_id)):
                if g.get("status") in ("refused", "cancelled", "closed"):
                    continue
            guests._void_instrument(conn, g.get("inst_id"), today_ord, "seized")
            if g.get("status") not in ("refused", "cancelled", "closed"):
                noble_travel.drop_errand(mid)
                dropped_mids.add(mid)
                g["status"] = "closed"
                g["closed_day"] = int(today_ord)
                g["close_why"] = "seized"
                g["return_days"] = 0
                g["cancel_word_sent"] = True
                dirty = True
        if ev_id:
            ev_mid = guests._mission_id(ev_id, cid)
            if ev_mid not in dropped_mids:
                noble_travel.drop_errand(ev_mid)
        if dirty:
            guests.save_state(conn, state)
    except Exception as exc:
        print(f"[swearing] guest errand close on seize skipped: {exc}")


def answer(conn, ev_id, cid, choice):
    """The lord's chip after an oath:
      - 'raise'   (accept; valid after sworn / grudging / delay)
      - 'seize'   (valid after refused: `dungeon.capture` to the lord's top
                  title, reason 'refused fealty')
      - 'release' (valid after refused: he leaves the hall; the grudge stands)
    Idempotent; refuses a choice that does not fit."""
    ev_id = str(ev_id or "")
    choice = str(choice or "").strip().lower()
    node, det = _load_event(conn, ev_id)
    if not node or det is None:
        return {"ok": False, "error": "not_found", "reason": "No ceremony found."}
    cid = str(cid or det.get("current") or "")
    if not cid:
        return {"ok": False, "error": "no_swearer", "reason": "No swearer stands before you."}
    if choice not in ("raise", "seize", "release"):
        return {"ok": False, "error": "bad_choice", "reason": "Unknown answer."}

    done_map = det.get("done") or {}
    v = done_map.get(cid)
    if not v:
        v = verdict(conn, ev_id, cid)["verdict"]
        node, det = _load_event(conn, ev_id)

    if choice == "raise" and v not in ("sworn", "grudging", "delay"):
        return {
            "ok": False,
            "error": "wrong_choice",
            "reason": "He refused the oath; you cannot bid him rise.",
        }
    if choice in ("seize", "release") and v != "refused":
        return {
            "ok": False,
            "error": "wrong_choice",
            "reason": "He did not refuse the oath.",
        }

    lord_cid = node["subject_id"] or det.get("lord_cid") or ""
    lord_name = det.get("lord_name") or _name_of(conn, lord_cid) or "the lord"
    swearer_name = (
        (det.get("names") or {}).get(cid)
        or _name_of(conn, cid)
        or "someone"
    )

    answered_map = det.setdefault("answered", {})
    if cid in answered_map:
        prev = answered_map[cid]
        if prev == choice:
            return {
                "ok": True,
                "ev_id": ev_id,
                "cid": cid,
                "choice": prev,
                "verdict": v,
                "narration": _answer_narration(lord_name, swearer_name, prev),
                "already": True,
            }
        return {
            "ok": False,
            "error": "already_answered",
            "choice": prev,
            "reason": "You have already answered him.",
        }

    if cid not in (det.get("done") or {}):
        apply_oath(conn, ev_id, cid)
        node, det = _load_event(conn, ev_id)
        answered_map = det.setdefault("answered", {})

    minute = (
        _now_abs(conn)
        or int(node.get("abs_minute") or 0)
        or (_today_ord(conn) * 1440 + CEREMONY_HOUR * 60)
    )
    today_ord = max(1, int(minute) // 1440)

    if choice == "seize":
        _release_attendee_hold(conn, cid, node["room_id"])
        _close_guest_errand_for_seize(conn, ev_id, cid, today_ord)
        try:
            from db import dungeon, knights, lieges
            captor_top = (
                lieges.top_title(conn, lord_cid)
                or knights.top_title_of(conn, lord_cid)
                or ""
            )
            if captor_top:
                dungeon.capture(conn, cid, captor_top, today_ord, "refused fealty")
        except Exception as exc:
            print(f"[swearing] dungeon.capture failed: {exc}")
    elif choice == "release":
        _ensure_rival(conn, cid, lord_cid)
        _send_from_hall(conn, cid, node["fort_id"], node["room_id"])

    answered_map[cid] = choice
    if det.get("current") == cid:
        det["current"] = None
    narration = _answer_narration(lord_name, swearer_name, choice)
    _save_detail(conn, ev_id, det)
    return {
        "ok": True,
        "ev_id": ev_id,
        "cid": cid,
        "choice": choice,
        "verdict": v,
        "narration": narration,
    }


# ---------------------------------------------------------------------------
# 5. close(conn, ev_id, *, mechanical=False)
# ---------------------------------------------------------------------------

def _record_liege_homage(
    conn, lord_cid, ev_id, minute, room_id="", send_letter=True, knowers=None
):
    """Record homage to the lord's own liege (`life_deeds.oath_of_fealty` +
    a letter to the liege)."""
    if not lord_cid:
        return ""
    try:
        from db import lieges
        liege_cid = lieges.liege_of(conn, lord_cid)
        if not liege_cid or liege_cid == lord_cid or not _alive(conn, liege_cid):
            return ""
        did = _mint_oath_of_fealty(
            conn,
            lord_cid,
            liege_cid,
            minute,
            place_id=room_id,
            knowers=knowers,
        )
        if send_letter:
            try:
                from db import instrument_cover
                lord_nm = _name_of(conn, lord_cid) or "your vassal"
                liege_nm = _name_of(conn, liege_cid) or "my liege"
                # The record of homage is the clerk's narration (the seal);
                # a vassal's own words beneath it are model-written
                # (instrument_cover), or there are none.
                body = swearing_prompts.SILENT_NARRATION["sworn"].format(
                    name=lord_nm, lord=liege_nm
                )
                instrument_cover.mint_sealed(
                    conn,
                    "homage",
                    lord_cid,
                    liege_cid,
                    body,
                    drama_ev=ev_id or f"homage_{lord_cid}_{int(minute) // 1440}",
                )
            except Exception as exc:
                print(f"[swearing] homage letter skipped: {exc}")
        return did
    except Exception as exc:
        print(f"[swearing] liege homage skipped: {exc}")
        return ""


def _postpone_to_pending(conn, ev_id, node=None, det=None, d_ord=None):
    """Return a scheduled/gathering/open ceremony to `pending` (releasing holds
    and guest stays) when the lord is captive or an infant, so `daily()`
    reschedules it once he is free and of age."""
    if node is None or det is None:
        node, det = _load_event(conn, ev_id)
    if not node or det is None:
        return False
    d_ord = int(d_ord if d_ord is not None else _today_ord(conn))
    lord_cid = node["subject_id"] or det.get("lord_cid") or ""
    fort_id = node["fort_id"] or ""
    room_id = node["room_id"] or ""

    for acid in det.get("attendees") or ():
        _release_attendee_hold(conn, acid, room_id)
    try:
        from db import guests
        guests.close(conn, ev_id, d_ord, why="postponed")
    except Exception:
        pass

    det["phase"] = "pending"
    det["called"] = {}
    det["arrived"] = {}
    det["skipped"] = {}
    det["current"] = None
    postponed_day = _next_clear_ceremony_day(d_ord + CEREMONY_LEAD_DAYS)
    postponed_abs = postponed_day * 1440 + CEREMONY_HOUR * 60
    _save_detail(conn, ev_id, det, state="pending", abs_minute=postponed_abs)
    _write_seat_pending(
        conn,
        fort_id,
        {
            "ev_id": ev_id,
            "ruler_cid": lord_cid,
            "at_minute": int(det.get("succession_minute") or postponed_abs),
        },
    )
    return True


def postpone_if_incapable(conn, ev_id, now_min=None):
    """If the ceremony's lord is captive or an infant (`ages.is_infant`),
    postpone the ceremony back to `pending` instead of lapsing it. Returns True
    when postponed."""
    node, det = _load_event(conn, ev_id)
    if not node or det is None:
        return False
    if det.get("phase") == "done" or det.get("closed"):
        return False
    d_ord = (
        max(1, int(now_min) // 1440)
        if now_min is not None and int(now_min) > 0
        else _today_ord(conn)
    )
    lord_cid = node["subject_id"] or det.get("lord_cid") or _player_id(conn)
    if _is_captive(conn, lord_cid) or _is_infant(conn, lord_cid, d_ord):
        _postpone_to_pending(conn, ev_id, node, det, d_ord)
        return True
    return False


def close(conn, ev_id, *, mechanical=False):
    """Close the ceremony:
      - the rest of the roster (and overflow) sworn headless by dice
      - homage to the lord's own LIEGE recorded (`life_deeds.oath_of_fealty`
        lord -> liege + a letter to the liege)
      - a coronation's `crowned` deed for a King / Emperor
      - the hall released
      - minutes for the lord (word / letter)
      - `mechanical=True` for a lapsed or absent ceremony (+ standing cost)
    Idempotent."""
    ev_id = str(ev_id or "")
    node, det = _load_event(conn, ev_id)
    if not node or det is None:
        return {"ok": False, "error": "not_found"}

    if det.get("phase") == "done" or det.get("closed"):
        return {
            "ok": True,
            "ev_id": ev_id,
            "already": True,
            "sworn": int(det.get("sworn_count") or 0),
            "refused": int(det.get("refused_count") or 0),
            "delayed": int(det.get("delayed_count") or 0),
            "narration": det.get("close_narration") or "",
        }

    lord_cid = node["subject_id"] or det.get("lord_cid") or ""
    fort_id = node["fort_id"] or ""
    room_id = node["room_id"] or ""
    minute = (
        _now_abs(conn)
        or int(node.get("abs_minute") or 0)
        or (_today_ord(conn) * 1440 + CEREMONY_HOUR * 60)
    )
    today_ord = max(1, int(minute) // 1440)

    # Captive or infant lord: never lapse and never charge LAPSE_OPINION_COST;
    # return the ceremony to pending so daily() schedules it when free / of age.
    if mechanical and (
        _is_captive(conn, lord_cid) or _is_infant(conn, lord_cid, today_ord)
    ):
        _postpone_to_pending(conn, ev_id, node, det, today_ord)
        return {
            "ok": True,
            "ev_id": ev_id,
            "postponed": True,
            "state": "pending",
            "sworn": 0,
            "refused": 0,
            "delayed": 0,
            "mechanical": False,
            "narration": "",
        }

    # Ensure roster is populated
    if not det.get("roster"):
        roster(conn, ev_id)
        node, det = _load_event(conn, ev_id)

    all_swearers = list(det.get("roster") or []) + list(det.get("overflow") or [])
    headless_cids = []
    for item in all_swearers:
        scid = (item.get("cid") if isinstance(item, dict) else "") or ""
        if not scid or not _alive(conn, scid):
            continue
        if scid not in (det.get("done") or {}):
            apply_oath(conn, ev_id, scid)
            headless_cids.append(scid)
            node, det = _load_event(conn, ev_id)
        if scid not in (det.get("answered") or {}):
            sv = (det.get("done") or {}).get(scid) or "sworn"
            det.setdefault("answered", {})[scid] = (
                "release" if sv == "refused" else "raise"
            )

    homage_due, homage_ev_id = False, ""
    if not det.get("homage_done"):
        from db import liege_homage as _lh, lieges as _lg
        l_cid = _lg.liege_of(conn, lord_cid)
        if l_cid and l_cid != lord_cid and _alive(conn, l_cid):
            if det.get("envoy_cid") or mechanical:
                meth = "envoy" if det.get("envoy_cid") else "letter"
                _lh.settle_homage(conn, lord_cid, l_cid, meth, minute, room_id=room_id); det["homage_done"], det["homage_method"] = True, meth
            else:
                hres = _lh.open_homage_obligation(conn, lord_cid, l_cid, today_ord, ev_id)
                homage_due, homage_ev_id = bool(hres.get("ok")), hres.get("ev_id") or ""
                det.update(homage_due=homage_due, homage_ev_id=homage_ev_id, homage_due_day=int(hres.get("due_day") or (today_ord + _lh.HOMAGE_DEADLINE_DAYS)))

    # Coronation's "crowned" deed
    is_coronation = (
        node.get("type") == "coronation" or det.get("type") == "coronation"
    )
    if is_coronation and not det.get("crowned"):
        off_cid = det.get("officiant_cid") or ""
        if not off_cid:
            off_cid, off_name = officiant_of(conn, lord_cid, seat_fort=fort_id, venue=det.get("venue"))
            det["officiant_cid"] = off_cid
            det["officiant_name"] = off_name
        crowned_did = _mint_crowned(
            conn, lord_cid, off_cid, minute, room_id=room_id, fort_id=fort_id
        )
        det["crowned"] = True
        if crowned_did:
            det["crowned_deed_id"] = crowned_did

    # Standing cost when lapsed / skipped mechanically
    if (
        mechanical
        and not det.get("lapse_penalized")
        and not _is_captive(conn, lord_cid)
        and not _is_infant(conn, lord_cid, today_ord)
    ):
        try:
            from db.drama_engine import _bump_edge
            for item in all_swearers:
                scid = (item.get("cid") if isinstance(item, dict) else "") or ""
                if scid and scid != lord_cid and _alive(conn, scid):
                    _bump_edge(
                        conn, scid, lord_cid, "OPINION_OF", LAPSE_OPINION_COST
                    )
        except Exception as exc:
            print(f"[swearing] lapse standing cost skipped: {exc}")
        det["lapse_penalized"] = True

    done_map = det.get("done") or {}
    sworn_count = sum(1 for v in done_map.values() if v in ("sworn", "grudging"))
    refused_count = sum(1 for v in done_map.values() if v == "refused")
    delayed_count = sum(1 for v in done_map.values() if v == "delay")

    lord_name = det.get("lord_name") or _name_of(conn, lord_cid) or "the lord"
    ref_part = (
        swearing_prompts.CLOSE_REFUSED_PART.format(refused=refused_count)
        if refused_count > 0
        else ""
    )
    close_narration = swearing_prompts.CLOSE_NARRATION.format(
        sworn=sworn_count, lord=lord_name, refused_part=ref_part
    )

    det["phase"] = "done"
    det["closed"] = True
    det["mechanical"] = bool(mechanical)
    det["closed_at"] = int(minute)
    det["current"] = None
    det["sworn_count"] = sworn_count
    det["refused_count"] = refused_count
    det["delayed_count"] = delayed_count
    det["close_narration"] = close_narration

    new_state = "lapsed" if mechanical else "resolved"
    _save_detail(conn, ev_id, det, state=new_state)
    _write_seat_pending(conn, fort_id, None)

    # Release the hall holds and close guests
    for acid in det.get("attendees") or ():
        _release_attendee_hold(conn, acid, room_id)
    try:
        from db import guests
        guests.close(
            conn,
            ev_id,
            today_ord,
            why="lapsed" if mechanical else "completed",
        )
    except Exception:
        pass

    # Minutes for the lord via word.send_word
    try:
        from db import word
        refusers = [c for c, v in done_map.items() if v == "refused"]
        delayers = [c for c, v in done_map.items() if v == "delay"]
        facts = []
        if mechanical:
            facts.append(
                f"The hour set for the oaths in the hall passed without {word.tok(lord_cid)}; "
                f"{sworn_count} swore by the roll and the household noted the empty chair."
            )
        elif headless_cids or refusers or delayers:
            facts.append(
                f"The roll of oaths to {word.tok(lord_cid)} is closed: "
                f"{sworn_count} sworn."
            )
        for rcid in refusers:
            facts.append(
                f"{word.tok(rcid)} refused to swear fealty to {word.tok(lord_cid)}."
            )
        for dcid in delayers:
            facts.append(
                f"{word.tok(dcid)} asked leave to put off swearing fealty to {word.tok(lord_cid)}."
            )
        if facts:
            subjects = [c for c in [*refusers, *delayers, *headless_cids] if c]
            word.send_word(
                conn,
                facts=facts,
                subjects=subjects or [lord_cid],
                origin_id=fort_id,
                scope=word.HOUSEHOLD,
                kind=node["type"],
                bearer=word.steward_of(conn, fort_id),
                at_minute=minute,
                room_id="",
            )
    except Exception as exc:
        print(f"[swearing] close minutes word skipped: {exc}")

    return {
        "ok": True,
        "ev_id": ev_id,
        "sworn": sworn_count,
        "refused": refused_count,
        "delayed": delayed_count,
        "mechanical": bool(mechanical),
        "narration": close_narration,
        "homage_due": homage_due,
        "homage_ev_id": homage_ev_id,
        "coronation_feast_ready": bool(is_coronation and det.get("crowned")),
    }


# ---------------------------------------------------------------------------
# 6. state(conn, ev_id=None)
# ---------------------------------------------------------------------------

def state(conn, ev_id=None):
    """Return client state for `ev_id`:
    `{ev_id, type, phase, lord, regent, roster: [{cid, name, kind, rank,
    verdict|null, answered|null}], current: cid|null}`."""
    ev_id = str(ev_id or active_ceremony_for(conn) or "")
    if not ev_id:
        return {}
    node, det = _load_event(conn, ev_id)
    if not node or det is None:
        return {}

    lord_cid = node["subject_id"] or det.get("lord_cid") or ""
    lord_name = det.get("lord_name") or _name_of(conn, lord_cid) or ""
    regent_cid = det.get("regent_cid") or ""
    regent_name = det.get("regent_name") or ""
    if not regent_cid and (_is_minor(conn, lord_cid) or _is_captive(conn, lord_cid)):
        regent_cid, regent_name = _regent_of(conn, lord_cid)

    off_cid = det.get("officiant_cid") or ""
    off_name = det.get("officiant_name") or ""

    roster_list = roster(conn, ev_id)
    node, det = _load_event(conn, ev_id)
    done_map = det.get("done") or {}
    verdicts_map = det.get("verdicts") or {}
    answered_map = det.get("answered") or {}
    current_cid = det.get("current") or None

    out_roster = []
    for r in roster_list:
        rcid = r["cid"]
        v_done = done_map.get(rcid)
        why_list = (
            list((verdicts_map.get(rcid) or {}).get("why") or [])
            if v_done
            else []
        )
        out_roster.append({
            "cid": rcid,
            "name": r.get("name") or _name_of(conn, rcid) or "someone",
            "kind": r.get("kind") or "officer",
            "rank": r.get("rank") or "",
            "verdict": v_done if v_done else None,
            "why": why_list,
            "answered": answered_map.get(rcid),
        })

    abs_min = int(node.get("abs_minute") or 0)
    dur_min = int(node.get("duration_min") or CEREMONY_DURATION_MIN)
    phase = det.get("phase") or node.get("state") or "scheduled"

    return {
        "ev_id": ev_id,
        "type": node["type"],
        "coronation": node["type"] == "coronation",
        "phase": phase,
        "lord": lord_name,
        "lord_cid": lord_cid,
        "lord_name": lord_name,
        "regent": regent_name if regent_name else None,
        "regent_cid": regent_cid or None,
        "regent_name": regent_name or None,
        "officiant": off_name if off_name else None,
        "officiant_cid": off_cid or None,
        "officiant_name": off_name or None,
        "hall": node["room_name"] or "Great Hall",
        "room_id": node["room_id"],
        "room_name": node["room_name"] or "Great Hall",
        "fort_id": node["fort_id"],
        "abs_minute": abs_min,
        "ends_abs": abs_min + dur_min if abs_min > 0 else 0,
        "hour": (abs_min % 1440) // 60 if abs_min > 0 else CEREMONY_HOUR,
        "roster": out_roster,
        "current": current_cid,
        "awaiting_answer": (
            current_cid
            if (current_cid and current_cid in done_map and current_cid not in answered_map)
            else None
        ),
        "crowned": bool(det.get("crowned")),
        "venue": det.get("venue") or {},
        "homage_due": bool(det.get("homage_due") and not det.get("homage_done")),
        "homage_ev_id": det.get("homage_ev_id") or "",
        "coronation_feast_ready": bool(node["type"] == "coronation" and det.get("crowned")),
    }


def set_current(conn, ev_id, cid):
    """Set or clear the current swearer on the floor (`det['current']`)."""
    node, det = _load_event(conn, ev_id)
    if not node or det is None:
        return
    det["current"] = str(cid) if cid else None
    if cid and det.get("phase") in ("pending", "scheduled", "gathering", None, ""):
        det["phase"] = "open"
    _save_detail(conn, ev_id, det)


def mark_absent(conn, ev_id, cid):
    """Mark a swearer absent from the hall so `close()` resolves their oath by
    letter."""
    node, det = _load_event(conn, ev_id)
    if not node or det is None or not cid:
        return
    det.setdefault("absent", {})[str(cid)] = True
    if det.get("current") == cid:
        det["current"] = None
    _save_detail(conn, ev_id, det)


# ---------------------------------------------------------------------------
# 7. on_succession(conn, ruler_cid, successions, at_minute, *, is_player=False)
# ---------------------------------------------------------------------------

def _funeral_day_for_seat(conn, seat_fort, succession_day):
    """Find any scheduled/occurred funeral day at `seat_fort` on or after
    `succession_day`, else 0."""
    if not seat_fort:
        return 0
    rows = _rows(
        conn,
        "MATCH (e:EventNode) "
        "WHERE e.fort_id = $f AND (e.template_key IN ['funeral_beat', 'the_funeral'] OR e.type = 'funeral') "
        "RETURN e.abs_minute ORDER BY e.abs_minute DESC LIMIT 5",
        {"f": seat_fort},
    )
    best = 0
    for (abs_m,) in rows:
        d = int(abs_m or 0) // 1440
        if d >= int(succession_day or 0) and d > best:
            best = d
    return best


def _resolve_npc_headless(conn, ruler_cid, successions, at_minute, *, venue=None):
    """NPC ruler succession: resolve headless at once over his top <= 6
    notables (in-memory dict only — no EventNode created), record deeds and
    homage with only the parties and the new ruler's council as knowers, and
    send news where relevant."""
    from db import liege_homage as _lh, lieges

    minute = int(at_minute or _now_abs(conn) or (_today_ord(conn) * 1440 + 12 * 60))
    day_ord = max(1, minute // 1440)
    top_tier = lieges.top_tier_of(conn, ruler_cid) or ""
    if not top_tier and successions:
        for s in successions:
            if s.get("successor_id") == ruler_cid and s.get("tier"):
                if TIER_RANK.get(s["tier"], 0) > TIER_RANK.get(top_tier, 0):
                    top_tier = s["tier"]
    ceremony_type = "coronation" if top_tier in ("King", "Emperor") else "swearing"
    prefix = "cor" if ceremony_type == "coronation" else "swr"
    ev_id = f"{prefix}_npc_{ruler_cid}_{day_ord}"

    seat_fort = _seat_fort_of_ruler(conn, ruler_cid, successions=successions)
    v_info = (venue or _lh.coronation_venue(conn, ruler_cid, seat_fort=seat_fort)) if ceremony_type == "coronation" else None
    hall_id, _hall_name = (v_info["room_id"], v_info["room_name"]) if v_info else _find_great_hall(conn, seat_fort)
    lord_name = _name_of(conn, ruler_cid) or "the new lord"
    regent_cid, regent_name = _regent_of(conn, ruler_cid)
    off_cid, off_name = (
        officiant_of(conn, ruler_cid, seat_fort=seat_fort, venue=v_info)
        if ceremony_type == "coronation"
        else ("", "")
    )

    all_sw = _gather_all_swearers(conn, ruler_cid, seat_fort=seat_fort)
    notables = all_sw[:NPC_SWEAR_CAP]
    names_map = {r["cid"]: r["name"] for r in notables}
    council_cids = _council_knowers(conn, ruler_cid)

    det = {
        "v": 1,
        "type": ceremony_type,
        "headless": True,
        "purpose": (
            f"the coronation of {lord_name}"
            if ceremony_type == "coronation"
            else f"the swearing of fealty to {lord_name}"
        ),
        "lord_cid": ruler_cid,
        "lord_name": lord_name,
        "regent_cid": regent_cid,
        "regent_name": regent_name,
        "officiant_cid": off_cid,
        "officiant_name": off_name,
        "succession_minute": minute,
        "succession_day": day_ord,
        "phase": "open",
        "roster": notables,
        "overflow": [],
        "verdicts": {},
        "done": {},
        "answered": {},
        "delayed": {},
        "deed_ids": {},
        "names": names_map,
        "current": None,
        "crowned": False,
        "homage_done": False,
    }

    for item in notables:
        scid = item["cid"]
        if not scid or not _alive(conn, scid):
            continue
        why = _why_tags(conn, ruler_cid, scid)
        v = _roll_verdict(ev_id, scid, why)
        det["verdicts"][scid] = {"verdict": v, "why": why}
        det["done"][scid] = v
        det["answered"][scid] = "release" if v == "refused" else "raise"
        knowers = [scid, ruler_cid, *council_cids]
        deed_id = ""
        if v in ("sworn", "grudging"):
            deed_id = _mint_oath_of_fealty(
                conn,
                scid,
                ruler_cid,
                minute,
                place_id=hall_id,
                fort_id=seat_fort,
                knowers=knowers,
            )
            if v == "grudging":
                if deed_id:
                    try:
                        from db import deeds
                        deeds.restance(
                            conn, scid, deed_id, "reluctant", "grudging", minute=minute
                        )
                    except Exception:
                        pass
                try:
                    from db.drama_engine import _bump_edge
                    _bump_edge(conn, scid, ruler_cid, "OPINION_OF", GRUDGING_OPINION_COST)
                    if ruler_cid != _player_id(conn):
                        _bump_edge(
                            conn, ruler_cid, scid, "OPINION_OF", GRUDGING_OPINION_COST
                        )
                except Exception:
                    pass
        elif v == "delay":
            det["delayed"][scid] = {"since_day": day_ord, "rerolls": 0}
        elif v == "refused":
            deed_id = _mint_refused_fealty(
                conn,
                scid,
                ruler_cid,
                minute,
                room_id=hall_id,
                fort_id=seat_fort,
                knowers=knowers,
            )
            _ensure_rival(conn, scid, ruler_cid)
        if deed_id:
            det["deed_ids"][scid] = deed_id

    # Homage to the NPC ruler's own liege (knowers = parties + new ruler's council)
    liege_cid = lieges.liege_of(conn, ruler_cid)
    if liege_cid and liege_cid != ruler_cid and _alive(conn, liege_cid):
        _record_liege_homage(
            conn,
            ruler_cid,
            ev_id,
            minute,
            room_id=hall_id,
            send_letter=False,
            knowers=[ruler_cid, liege_cid, *council_cids],
        )
    det["homage_done"] = True

    # Coronation's "crowned" deed (knowers = parties + new ruler's council)
    if ceremony_type == "coronation":
        c_parties = [ruler_cid] + (
            [off_cid] if off_cid and off_cid != ruler_cid else []
        )
        crowned_did = _mint_crowned(
            conn,
            ruler_cid,
            off_cid,
            minute,
            room_id=hall_id,
            fort_id=seat_fort,
            knowers=[*c_parties, *council_cids],
        )
        det["crowned"] = True
        if crowned_did:
            det["crowned_deed_id"] = crowned_did

    done_map = det["done"]
    sworn_count = sum(1 for v in done_map.values() if v in ("sworn", "grudging"))
    refused_count = sum(1 for v in done_map.values() if v == "refused")
    delayed_count = sum(1 for v in done_map.values() if v == "delay")

    det["phase"] = "done"
    det["closed"] = True
    det["closed_at"] = int(minute)
    det["current"] = None
    det["sworn_count"] = sworn_count
    det["refused_count"] = refused_count
    det["delayed_count"] = delayed_count

    # Send news via word.send_word where relevant (word.py gates FAR by tie)
    try:
        from db import word
        refusers = [c for c, v in done_map.items() if v == "refused"]
        seat_name = ""
        if seat_fort:
            srow = _one(
                conn,
                "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                {"id": seat_fort},
            )
            seat_name = (srow[0] if srow else "") or ""
        where_str = f" at {v_info.get('structure_name') or v_info.get('room_name')}" if (v_info and v_info.get("kind") == "cathedral") else (f" at {seat_name}" if seat_name else "")
        facts = []
        if ceremony_type == "coronation":
            if refusers:
                r_toks = ", ".join(word.tok(c) for c in refusers)
                facts.append(
                    f"{word.tok(ruler_cid)} has been crowned{where_str} and received "
                    f"the oaths of the hall, though {r_toks} did not kneel."
                )
            else:
                facts.append(
                    f"{word.tok(ruler_cid)} has been crowned{where_str} and received "
                    f"the oaths of the realm."
                )
        else:
            if refusers:
                r_toks = ", ".join(word.tok(c) for c in refusers)
                facts.append(
                    f"The household and vassals{where_str} have sworn fealty to "
                    f"{word.tok(ruler_cid)}, though {r_toks} did not kneel."
                )
            else:
                facts.append(
                    f"The household and vassals{where_str} have sworn fealty to "
                    f"{word.tok(ruler_cid)}."
                )
        subjects = [ruler_cid, *refusers]
        ref_deed = ""
        if refusers:
            ref_deed = (det.get("deed_ids") or {}).get(refusers[0], "")
        word.send_word(
            conn,
            facts=facts,
            subjects=subjects,
            origin_id=seat_fort,
            scope="auto",
            kind=ceremony_type,
            at_minute=minute,
            deed_id=ref_deed,
        )
    except Exception as exc:
        print(f"[swearing] NPC word skipped: {exc}")

    return {
        "ok": True,
        "ev_id": ev_id,
        "type": ceremony_type,
        "headless": True,
        "sworn": sworn_count,
        "refused": refused_count,
        "delayed": delayed_count,
    }


def _venue_det(v_info, hall_id, hall_name, keep_id=""):
    return dict(v_info, id=v_info["room_id"], name=v_info["room_name"], structure=v_info["structure_id"]) if v_info else {"id": hall_id, "name": hall_name or "Great Hall", "structure": keep_id, "structure_name": "Keep", "kind": "great_hall"}
def _is_notable_npc_coronation(conn, ruler_cid, pid, top_tier):
    if top_tier not in ("King", "Emperor") or not pid or pid == ruler_cid or not _alive(conn, pid) or _is_captive(conn, pid): return False
    from db import lieges
    ptop = lieges.top_title(conn, pid)
    if lieges.liege_of(conn, pid) == ruler_cid or (ptop and lieges.realm_top_holder(conn, ptop) == ruler_cid): return True
    try:
        from db import alliances, kin
        return ruler_cid in kin.close_kin(conn, pid, include_self=False) or bool(ptop and any(alliances.ruler_of(conn, r.get("ally_top")) == ruler_cid for r in (alliances.rows_for(conn, ptop) or ())))
    except Exception: return False
def _schedule_npc_coronation(conn, ruler_cid, successions, at_minute, pid):
    """Schedule a real coronation EventNode + guests.invite for a notable NPC King/Emperor."""
    from db import guests, liege_homage as _lh, lieges, word
    minute = int(at_minute or _now_abs(conn) or (_today_ord(conn) * 1440 + 540)); day_ord = max(1, minute // 1440); ev_id = f"cor_npc_{ruler_cid}_{day_ord}"
    if _one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.id", {"i": ev_id}): return {"ok": True, "ev_id": ev_id, "type": "coronation", "already": True}
    seat_fort = _seat_fort_of_ruler(conn, ruler_cid, successions=successions); venue = _lh.coronation_venue(conn, ruler_cid, seat_fort=seat_fort)
    off_cid, off_name = officiant_of(conn, ruler_cid, seat_fort=seat_fort, venue=venue); lord_name = _name_of(conn, ruler_cid) or "the king"
    try: rd = int(guests.road_days(conn, pid, venue.get("settlement_id") or seat_fort) or 0)
    except Exception: rd = 2
    cer_day, v_det = _next_clear_ceremony_day(day_ord + max(5, min(14, rd + 2))), _venue_det(venue, venue["room_id"], venue["room_name"])
    det = {"v": 1, "type": "coronation", "npc_coronation": True, "invited_player": pid, "purpose": f"the coronation of {lord_name}", "lord_cid": ruler_cid, "lord_name": lord_name, "officiant_cid": off_cid, "officiant_name": off_name, "succession_minute": minute, "succession_day": day_ord, "ceremony_day": cer_day, "phase": "scheduled", "venue": v_det, "invitees": [pid], "answers": {pid: "sent"}, "word_at": {pid: minute}, "closed": False}
    conn.execute("CREATE (e:EventNode {id: $id, description: $descr, type: 'coronation', fort_id: $fort, room_id: $room, room_name: $rn, subject_id: $r, target_id: $p, thread_id: '', template_key: 'coronation', state: 'scheduled', juiciness: 3, is_public: true, abs_minute: $at, duration_min: $dur, created_date: $today, rumor_t0: -1, detail: $detail})", {"id": ev_id, "descr": f"The coronation of {lord_name}"[:240], "fort": seat_fort or "", "room": venue["room_id"] or "", "rn": venue["room_name"] or "Cathedral", "r": ruler_cid, "p": pid, "at": cer_day * 1440 + CEREMONY_HOUR * 60, "dur": CEREMONY_DURATION_MIN, "today": _game_date(conn, day_ord), "detail": json.dumps(det)})
    try: guests.invite(conn, ruler_cid, ev_id, [pid], cer_day, day_ord)
    except Exception as exc: print(f"[swearing] NPC coronation guests.invite skipped: {exc}")
    if lieges.liege_of(conn, pid) == ruler_cid: _lh.open_homage_obligation(conn, pid, ruler_cid, day_ord, ev_id)
    try:
        cd = _game_date(conn, cer_day); word.send_word(conn, facts=[f"The coronation of {word.tok(ruler_cid)} is set for {cd.day} {cd.strftime('%B')} at {venue.get('structure_name') or venue.get('room_name') or 'the cathedral'}."], subjects=[ruler_cid, pid], origin_id=seat_fort or "", scope="auto", kind="coronation", at_minute=minute)
    except Exception: pass
    return {"ok": True, "ev_id": ev_id, "type": "coronation", "state": "scheduled", "ceremony_day": cer_day, "venue": v_det}


def on_succession(conn, ruler_cid, successions, at_minute, *, is_player=False):
    """Handle succession for `ruler_cid`:
      - Player -> record a pending ceremony (GameState-free: on the ruler's
        seat EventNode + fort blob, scheduled by `daily()` once he is home).
      - Notable NPC King/Emperor (liege/ally/kin) -> scheduled coronation + invite.
      - Other NPC ruler -> resolve HEADLESS at once."""
    ruler_cid = str(ruler_cid or "")
    if not ruler_cid or not _alive(conn, ruler_cid):
        return None
    from db import liege_homage as _lh, lieges
    if not lieges.is_ruler(conn, ruler_cid) and not successions:
        return None

    pid = _player_id(conn)
    is_p = bool(is_player or (pid and ruler_cid == pid))
    if not is_p:
        ntier = max([lieges.top_tier_of(conn, ruler_cid) or ""] + [s.get("tier") or "" for s in (successions or ()) if s.get("successor_id") == ruler_cid], key=lambda t: TIER_RANK.get(t, 0))
        if _is_notable_npc_coronation(conn, ruler_cid, pid, ntier): return _schedule_npc_coronation(conn, ruler_cid, successions, at_minute, pid)
        return _resolve_npc_headless(conn, ruler_cid, successions, at_minute)

    minute = int(at_minute or _now_abs(conn) or (_today_ord(conn) * 1440 + 9 * 60))
    day_ord = max(1, minute // 1440)

    existing_ev = active_ceremony_for(conn, ruler_cid)
    if existing_ev:
        return {"ok": True, "ev_id": existing_ev, "already": True}

    top_tier = lieges.top_tier_of(conn, ruler_cid) or ""
    if not top_tier and successions:
        for s in successions:
            if s.get("successor_id") == ruler_cid and s.get("tier"):
                if TIER_RANK.get(s["tier"], 0) > TIER_RANK.get(top_tier, 0):
                    top_tier = s["tier"]
    ceremony_type = "coronation" if top_tier in ("King", "Emperor") else "swearing"
    seat_fort = _seat_fort_of_ruler(conn, ruler_cid, successions=successions)
    v_info = _lh.coronation_venue(conn, ruler_cid, seat_fort=seat_fort) if ceremony_type == "coronation" else None
    hall_id, hall_name = (v_info["room_id"], v_info["room_name"]) if v_info else _find_great_hall(conn, seat_fort)

    # Dead predecessors whose council_of may not yet have been handed over
    pred_ids = []
    if seat_fort:
        for (dcid,) in _rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = true "
            "AND c.died_minute = $m RETURN c.id ORDER BY c.id",
            {"m": minute},
        ):
            if dcid:
                pred_ids.append(dcid)

    all_sw = _gather_all_swearers(
        conn, ruler_cid, seat_fort=seat_fort, predecessor_ids=pred_ids
    )
    roster_list = all_sw[:SWEAR_CAP]
    overflow_list = all_sw[SWEAR_CAP:]

    lord_name = _name_of(conn, ruler_cid) or "the lord"
    regent_cid, regent_name = _regent_of(conn, ruler_cid)
    off_cid, off_name = (
        officiant_of(conn, ruler_cid, seat_fort=seat_fort, venue=v_info)
        if ceremony_type == "coronation"
        else ("", "")
    )
    funeral_day = _funeral_day_for_seat(conn, seat_fort, day_ord)

    attendees = [r["cid"] for r in roster_list if r.get("cid")]
    if regent_cid and regent_cid not in attendees and regent_cid != ruler_cid:
        attendees.append(regent_cid)
    if off_cid and off_cid not in attendees and off_cid != ruler_cid:
        attendees.append(off_cid)

    vassal_guest_ids = [r["cid"] for r in roster_list if r.get("kind") == "vassal"]
    off_is_guest = bool(
        off_cid and off_cid != ruler_cid and not _char_at_fort(conn, off_cid, seat_fort)
    )
    guest_ids = list(vassal_guest_ids)
    if off_is_guest and off_cid not in guest_ids:
        guest_ids.append(off_cid)
    obeys = [c for c in attendees if c not in guest_ids]
    names_map = {c: _name_of(conn, c) or "someone" for c in attendees}

    keep_id = ""
    if seat_fort:
        try:
            from db import knights
            keep_id = knights.keep_of_fort(conn, seat_fort) or ""
        except Exception:
            keep_id = ""

    purpose = (
        f"the coronation of {lord_name}"
        if ceremony_type == "coronation"
        else f"the swearing of fealty to {lord_name}"
    )
    detail = {
        "v": 1,
        "type": ceremony_type,
        "purpose": purpose,
        "door": "page",
        "lord_cid": ruler_cid,
        "lord_name": lord_name,
        "regent_cid": regent_cid,
        "regent_name": regent_name,
        "officiant_cid": off_cid,
        "officiant_name": off_name,
        "predecessor_ids": pred_ids,
        "succession_minute": minute,
        "succession_day": day_ord,
        "funeral_day": funeral_day,
        "phase": "pending",
        "roster": roster_list,
        "overflow": overflow_list,
        "verdicts": {},
        "done": {},
        "answered": {},
        "delayed": {},
        "deed_ids": {},
        "current": None,
        "crowned": False,
        "homage_done": False,
        "invitees": attendees,
        "attendees": attendees,
        "guest_ids": guest_ids,
        "obeys": obeys,
        "names": names_map,
        "answers": {c: "yes" for c in attendees},
        "answered_at": {c: minute for c in attendees},
        "answer_lines": {},
        "word_at": {c: minute for c in attendees},
        "arrived": {},
        "called": {},
        "skipped": {},
        "absent": {},
        "venue": _venue_det(v_info, hall_id, hall_name, keep_id),
        "created_at": minute,
    }

    prefix = "cor" if ceremony_type == "coronation" else "swr"
    base_ev_id = (
        f"{prefix}_{seat_fort or 'seat'}_{day_ord}_"
        f"{zlib.crc32(ruler_cid.encode()) & 0xFFFF:04x}"
    )
    ev_id = base_ev_id
    seq = 1
    while _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        seq += 1
        ev_id = f"{base_ev_id}_{seq}"

    descr = (
        f"The coronation of {lord_name}"
        if ceremony_type == "coronation"
        else f"The swearing of fealty to {lord_name}"
    )[:240]
    today_date = _game_date(conn, day_ord)

    provisional_day = _next_clear_ceremony_day(
        max(int(day_ord), int(funeral_day)) + CEREMONY_LEAD_DAYS
    )
    provisional_abs = provisional_day * 1440 + CEREMONY_HOUR * 60

    # Kuzu Law 10: every STRING column explicitly populated (never NULL).
    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr,
            type: $type, fort_id: $fort, room_id: $room,
            room_name: $rn, subject_id: $pid, target_id: '', thread_id: '',
            template_key: $tk, state: 'pending', juiciness: 3,
            is_public: true, abs_minute: $at, duration_min: $dur,
            created_date: $today, rumor_t0: -1, detail: $detail})
        """,
        {
            "id": ev_id,
            "descr": descr or "",
            "type": ceremony_type,
            "fort": seat_fort or "",
            "room": hall_id or "",
            "rn": hall_name or "Great Hall",
            "pid": ruler_cid or "",
            "tk": ceremony_type,
            "at": int(provisional_abs),
            "dur": int(CEREMONY_DURATION_MIN),
            "today": today_date,
            "detail": json.dumps(detail),
        },
    )

    _write_seat_pending(
        conn,
        seat_fort,
        {"ev_id": ev_id, "ruler_cid": ruler_cid, "at_minute": minute},
    )
    return {"ok": True, "ev_id": ev_id, "type": ceremony_type, "state": "pending"}


# ---------------------------------------------------------------------------
# 8. daily(conn, d_ord)
# ---------------------------------------------------------------------------

def _at_seat(conn, ruler_cid, seat_fort):
    """True when `ruler_cid` is at `seat_fort` and not on a road journey."""
    if not ruler_cid or not seat_fort:
        return False
    try:
        from db import post_engine
        if ruler_cid in post_engine._travelling(conn):
            return False
    except Exception:
        pass
    try:
        from db import word
        if word.lord_place(conn, ruler_cid) == seat_fort:
            return True
    except Exception:
        pass
    try:
        from db import knights
        tree = knights._fort_node_tree(conn, seat_fort)
        row = _one(
            conn,
            "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"c": ruler_cid},
        )
        if row and row[0] in tree:
            return True
    except Exception:
        pass
    return False


def _schedule_pending_ceremony(conn, ev_id, node, det, d_ord):
    """Transition a pending ceremony to `scheduled` once the lord is at his
    seat, not captive or an infant, and the funeral is accounted for:
    `ceremony_day = _next_clear_ceremony_day(max(arrival, funeral) + 2)` at
    10:00 in the great hall."""
    from db import lieges

    ruler_cid = node["subject_id"] or det.get("lord_cid") or ""
    # If the player switched candidates via heir.choose, align subject_id
    pid = _player_id(conn)
    ruler_changed = False
    if pid and ruler_cid != pid and lieges.is_ruler(conn, pid):
        ruler_cid = pid
        ruler_changed = True

    if not _alive(conn, ruler_cid):
        _save_detail(conn, ev_id, det, state="cancelled")
        return False

    seat_fort = _seat_fort_of_ruler(conn, ruler_cid) or node["fort_id"]
    top_tier = lieges.top_tier_of(conn, ruler_cid) or ""
    ceremony_type = "coronation" if top_tier in ("King", "Emperor") else "swearing"
    fort_changed = bool(seat_fort and seat_fort != node["fort_id"])
    type_changed = bool(ceremony_type != node["type"])

    from db import liege_homage as _lh
    v_info = _lh.coronation_venue(conn, ruler_cid, seat_fort=seat_fort) if ceremony_type == "coronation" else None
    hall_id, hall_name = (v_info["room_id"], v_info["room_name"]) if v_info else (node["room_id"], node["room_name"])
    if not v_info and (fort_changed or not hall_id) and seat_fort:
        hall_id, hall_name = _find_great_hall(conn, seat_fort)

    if ruler_changed or fort_changed or type_changed or hall_id != node["room_id"] or v_info:
        old_fort = node["fort_id"]
        node["subject_id"] = ruler_cid
        node["fort_id"] = seat_fort
        node["room_id"] = hall_id
        node["room_name"] = hall_name or "Great Hall"
        node["type"] = ceremony_type
        lord_name = _name_of(conn, ruler_cid) or det.get("lord_name") or "the lord"
        det["lord_cid"] = ruler_cid
        det["lord_name"] = lord_name
        det["type"] = ceremony_type
        det["purpose"] = (
            f"the coronation of {lord_name}"
            if ceremony_type == "coronation"
            else f"the swearing of fealty to {lord_name}"
        )
        keep_id = ""
        if seat_fort and not v_info:
            try:
                from db import knights
                keep_id = knights.keep_of_fort(conn, seat_fort) or ""
            except Exception:
                keep_id = ""
        det["venue"] = _venue_det(v_info, hall_id, hall_name, keep_id)
        descr = (
            f"The coronation of {lord_name}"
            if ceremony_type == "coronation"
            else f"The swearing of fealty to {lord_name}"
        )[:240]
        conn.execute(
            "MATCH (e:EventNode {id: $id}) "
            "SET e.subject_id = $p, e.fort_id = $f, e.room_id = $r, "
            "e.room_name = $rn, e.type = $t, e.template_key = $t, "
            "e.description = $descr, e.detail = $d",
            {
                "id": ev_id,
                "p": ruler_cid,
                "f": seat_fort or "",
                "r": hall_id or "",
                "rn": hall_name or "Great Hall",
                "t": ceremony_type,
                "descr": descr,
                "d": json.dumps(det),
            },
        )
        if fort_changed and old_fort:
            _write_seat_pending(conn, old_fort, None)
            _write_seat_pending(
                conn,
                seat_fort,
                {
                    "ev_id": ev_id,
                    "ruler_cid": ruler_cid,
                    "at_minute": int(det.get("succession_minute") or 0),
                },
            )

    if _is_captive(conn, ruler_cid) or _is_infant(conn, ruler_cid, d_ord):
        return False

    if not _at_seat(conn, ruler_cid, seat_fort):
        return False

    succ_day = int(det.get("succession_day") or d_ord)
    funeral_day = max(
        int(det.get("funeral_day") or 0),
        _funeral_day_for_seat(conn, seat_fort, succ_day),
    )
    arrival_day = max(int(d_ord), succ_day)
    ceremony_day = _next_clear_ceremony_day(
        max(arrival_day, funeral_day) + CEREMONY_LEAD_DAYS
    )
    at_min = ceremony_day * 1440 + CEREMONY_HOUR * 60

    # Refresh roster now that household handover and regency are settled
    all_sw = _gather_all_swearers(
        conn,
        ruler_cid,
        seat_fort=seat_fort,
        predecessor_ids=det.get("predecessor_ids") or (),
    )
    roster_list = all_sw[:SWEAR_CAP]
    overflow_list = all_sw[SWEAR_CAP:]
    regent_cid, regent_name = _regent_of(conn, ruler_cid)
    off_cid, off_name = (
        officiant_of(conn, ruler_cid, seat_fort=seat_fort, venue=v_info or det.get("venue"))
        if node["type"] == "coronation"
        else ("", "")
    )

    attendees = [r["cid"] for r in roster_list if r.get("cid")]
    if regent_cid and regent_cid not in attendees and regent_cid != ruler_cid:
        attendees.append(regent_cid)
    if off_cid and off_cid not in attendees and off_cid != ruler_cid:
        attendees.append(off_cid)

    vassal_guest_ids = [r["cid"] for r in roster_list if r.get("kind") == "vassal"]
    off_is_guest = bool(
        off_cid and off_cid != ruler_cid and not _char_at_fort(conn, off_cid, seat_fort)
    )
    guest_ids = list(vassal_guest_ids)
    if off_is_guest and off_cid not in guest_ids:
        guest_ids.append(off_cid)
    obeys = [c for c in attendees if c not in guest_ids]
    names_map = {c: _name_of(conn, c) or "someone" for c in attendees}
    now_min = _now_abs(conn) or (int(d_ord) * 1440 + 8 * 60)

    det["roster"] = roster_list
    det["overflow"] = overflow_list
    det["regent_cid"] = regent_cid
    det["regent_name"] = regent_name
    det["officiant_cid"] = off_cid
    det["officiant_name"] = off_name
    det["funeral_day"] = funeral_day
    det["ceremony_day"] = ceremony_day
    det["phase"] = "scheduled"
    det["invitees"] = attendees
    det["attendees"] = attendees
    det["guest_ids"] = guest_ids
    det["obeys"] = obeys
    det["names"] = names_map
    det["answers"] = {c: "yes" for c in attendees}
    det["answered_at"] = {c: now_min for c in attendees}
    det["word_at"] = {c: now_min for c in attendees}

    _save_detail(conn, ev_id, det, state="scheduled", abs_minute=at_min)
    _write_seat_pending(conn, seat_fort, None)

    if vassal_guest_ids:
        try:
            from db import guests
            guests.invite(
                conn, ruler_cid, ev_id, vassal_guest_ids, ceremony_day, int(d_ord)
            )
        except Exception as exc:
            print(f"[swearing] guests.invite skipped: {exc}")

    if off_is_guest and seat_fort:
        try:
            from db import guests
            guests.lodge(
                conn,
                seat_fort,
                off_cid,
                reason="ceremony",
                until_day=ceremony_day,
                ref_id=ev_id,
            )
        except Exception as exc:
            print(f"[swearing] officiant guests.lodge skipped: {exc}")

    try:
        from db import word
        cdate = _game_date(conn, ceremony_day)
        day_str = f"{cdate.day} {cdate.strftime('%B')}"
        v_label = (v_info.get("structure_name") or hall_name) if (v_info and v_info.get("kind") == "cathedral") else "the Great Hall"
        fact = (
            f"The coronation of {word.tok(ruler_cid)} and the swearing of oaths "
            f"at {v_label} has been set for {day_str} at the tenth hour."
            if node["type"] == "coronation"
            else f"The swearing of fealty to {word.tok(ruler_cid)} in the Great Hall "
                 f"has been set for {day_str} at the tenth hour."
        )
        word.send_word(
            conn,
            facts=[fact],
            subjects=[ruler_cid],
            origin_id=seat_fort,
            scope=word.HOUSEHOLD,
            kind=node["type"],
            bearer=word.steward_of(conn, seat_fort),
            at_minute=now_min,
        )
    except Exception:
        pass
    return True


def _resolve_delayed_oaths(conn, ev_id, node, det, d_ord):
    """Re-roll delayed oaths on `ev_id`; past 30 days a delay becomes a refusal."""
    delayed = det.get("delayed")
    if not isinstance(delayed, dict) or not delayed:
        return 0
    lord_cid = node["subject_id"] or det.get("lord_cid") or ""
    room_id = node["room_id"] or ""
    fort_id = node["fort_id"] or ""
    minute = int(d_ord) * 1440 + 12 * 60
    resolved = 0

    for cid in list(delayed.keys()):
        if not _alive(conn, cid):
            delayed.pop(cid, None)
            continue
        rec = delayed.get(cid) or {}
        since_day = int(rec.get("since_day") or d_ord)
        if int(d_ord) <= since_day:
            continue
        elapsed = int(d_ord) - since_day
        v_entry = (det.get("verdicts") or {}).get(cid) or {}
        why = list(v_entry.get("why") or _why_tags(conn, lord_cid, cid))

        if elapsed >= DELAY_MAX_DAYS:
            new_v = "refused"
        else:
            new_v = _roll_verdict(ev_id, cid, why, salt=f"delay|{int(d_ord)}")
            if new_v == "delay":
                rec["rerolls"] = int(rec.get("rerolls") or 0) + 1
                delayed[cid] = rec
                continue

        # Resolved into sworn, grudging, or refused
        delayed.pop(cid, None)
        det.setdefault("verdicts", {})[cid] = {"verdict": new_v, "why": why}
        det.setdefault("done", {})[cid] = new_v
        deed_id = ""
        if new_v in ("sworn", "grudging"):
            try:
                from db import life_deeds
                deed_id = (
                    life_deeds.oath_of_fealty(
                        conn, cid, lord_cid, minute, place_id=room_id
                    )
                    or ""
                )
            except Exception:
                deed_id = ""
            if new_v == "grudging":
                try:
                    from db.drama_engine import _bump_edge
                    _bump_edge(
                        conn, cid, lord_cid, "OPINION_OF", GRUDGING_OPINION_COST
                    )
                except Exception:
                    pass
            det.setdefault("answered", {})[cid] = "raise"
        else:
            deed_id = _mint_refused_fealty(
                conn, cid, lord_cid, minute, room_id="", fort_id=fort_id
            )
            _ensure_rival(conn, cid, lord_cid)
            det.setdefault("answered", {})[cid] = "release"

        if deed_id:
            det.setdefault("deed_ids", {})[cid] = deed_id
        resolved += 1

        try:
            from db import word
            fact = (
                f"{word.tok(cid)}, who had put off his oath, has now sworn fealty "
                f"to {word.tok(lord_cid)}."
                if new_v in ("sworn", "grudging")
                else f"{word.tok(cid)}, after delaying his oath, has refused fealty "
                     f"to {word.tok(lord_cid)}."
            )
            word.send_word(
                conn,
                facts=[fact],
                subjects=[cid, lord_cid],
                origin_id=fort_id,
                scope="auto",
                kind="swearing_delayed",
                at_minute=minute,
                deed_id=deed_id,
            )
        except Exception:
            pass

    _save_detail(conn, ev_id, det)
    return resolved


def daily(conn, d_ord=None):
    """Daily swearing pass:
      1. Schedule any pending ceremony once the lord is at his seat, not
         captive or an infant, and the funeral is accounted for.
      2. Resolve delayed oaths (re-roll; past 30 days -> refusal).
      3. Lapse any ceremony the lord never held past its grace window ->
         `close(conn, ev_id, mechanical=True)` (+ standing cost)."""
    d_ord = int(d_ord if d_ord is not None else _today_ord(conn))
    now_min = _now_abs(conn) or (d_ord * 1440 + 8 * 60)

    rows = _rows(
        conn,
        "MATCH (e:EventNode) "
        "WHERE e.type IN ['swearing', 'coronation'] "
        "RETURN e.id, e.state, e.abs_minute ORDER BY e.id",
    )
    scheduled_n = 0
    delayed_n = 0
    lapsed_n = 0

    for ev_id, st, abs_min in rows:
        node, det = _load_event(conn, ev_id)
        if not node or det is None:
            continue
        abs_min = int(abs_min or 0)

        if det.get("npc_coronation"):
            if det.get("phase") != "done" and not det.get("closed") and st in ("scheduled", "gathering", "open"):
                if not _alive(conn, node["subject_id"]):
                    det.update(phase="done", closed=True); _save_detail(conn, ev_id, det, state="cancelled")
                    try: from db import guests; guests.close(conn, ev_id, d_ord, why="cancelled")
                    except Exception: pass
                elif abs_min > 0 and (now_min >= abs_min + CEREMONY_GRACE_MIN or d_ord > (abs_min // 1440)):
                    _resolve_npc_headless(conn, node["subject_id"], [], abs_min, venue=det.get("venue"))
                    det.update(phase="done", closed=True, closed_at=abs_min); _save_detail(conn, ev_id, det, state="resolved"); lapsed_n += 1
                    try: from db import guests; guests.close(conn, ev_id, d_ord, why="completed")
                    except Exception: pass
            continue

        # 1. Pending -> scheduled
        if st == "pending":
            if _schedule_pending_ceremony(conn, ev_id, node, det, d_ord):
                scheduled_n += 1
            continue

        # 2. Delayed oaths re-roll / 30-day refusal
        if det.get("delayed"):
            delayed_n += _resolve_delayed_oaths(conn, ev_id, node, det, d_ord)
            node, det = _load_event(conn, ev_id)

        # 3. Lapse check for unheld ceremonies
        if det.get("phase") != "done" and not det.get("closed"):
            lord_cid = node["subject_id"] or det.get("lord_cid") or ""
            if st == "lapsed":
                res = close(conn, ev_id, mechanical=True)
                if not (isinstance(res, dict) and res.get("postponed")):
                    lapsed_n += 1
            elif st in ("scheduled", "gathering", "open") and abs_min > 0:
                if _is_captive(conn, lord_cid) or _is_infant(conn, lord_cid, d_ord):
                    _postpone_to_pending(conn, ev_id, node, det, d_ord)
                elif (
                    now_min >= abs_min + CEREMONY_GRACE_MIN
                    or d_ord > (abs_min // 1440)
                ):
                    res = close(conn, ev_id, mechanical=True)
                    if not (isinstance(res, dict) and res.get("postponed")):
                        lapsed_n += 1

    hom_res = {}
    try: from db import liege_homage as _lh; hom_res = _lh.daily_homage_pass(conn, d_ord)
    except Exception as exc: print(f"[swearing] daily_homage_pass skipped: {exc}")
    return {"scheduled": scheduled_n, "delayed_resolved": delayed_n, "lapsed": lapsed_n,
            "homage_overdue": hom_res.get("overdue", 0), "homage_postponed": hom_res.get("postponed", 0)}
