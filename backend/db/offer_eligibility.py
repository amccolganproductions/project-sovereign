"""
offer_eligibility.py — ONE eligibility door for the player's offers (Knights epic, S1).

Public entry points:
  eligible(conn, player_id, target_id, today=None) -> list[dict]
      One dict per offer kind in OFFER_KINDS:
      {"kind": str, "ok": bool, "reason": str, "detail": dict}
      `reason` is '' when `ok` is True, and a short fixed narration string for a
      tooltip when `ok` is False.

  one(conn, player_id, target_id, kind, today=None) -> dict
      Single-kind read with the same shape.

All checks reuse the game's existing rules and gates across `dungeon`,
`household_roles`, `household_generator`, `religion_catalog`,
`religion_mechanics`, `matches`, `lieges`, `kin`, `ages`, `annals`,
`peace_terms`, `finance_military`, and `war_engine`.

THRESHOLD NOTE (knighting — female martial office):
  `religion_catalog.FEMALE_OFFICER_SHARE` maps doctrine `female_rulers` values:
      "no" -> 0.05, "grudging" -> 0.15, "yes" -> 0.45, "required" -> 0.75.
  `KNIGHT_FEMALE_SHARE_MIN = 0.05`: a share <= 0.05 ("no") means men only;
  any share > 0.05 ("grudging", "yes", "required") permits women to be dubbed.
"""
import contextlib
import datetime
import json

from db import (
    ages,
    annals,
    captain,
    dungeon,
    household_generator,
    household_roles,
    kin,
    lieges,
    matches,
    name_knowledge,
    outfit_store,
    peace_terms,
    placeholder_generator,
    religion,
    religion_catalog,
    religion_mechanics as rm,
    war_engine,
)

OFFER_KINDS = (
    "knighting",
    "concubine",
    "household_service",
    "fostering",
    "proposal",
    "fealty",
    "peace_terms",
    "faith_petition",
    "ransom",
    # marriage under strain P4 (db/marriage_player.py): the player's own doors
    "end_marriage",
    "put_aside_concubine",
    "ask_khul",
    # CONVERSION V3 (db/conversion.py): ask a soul of another faith to take yours
    "conversion",
)

# Contract-kind and legacy aliases accepted by `one()` (P5a).
KIND_ALIASES = {
    "concubinage": "concubine",
    "fosterage": "fostering",
    "service": "household_service",
    "offer_post": "household_service",       # C6b: 'Offer a post' is the household_service door
    "betrothal": "proposal",
}


def canonical_kind(kind):
    """Normalise an offer or contract kind name to its canonical OFFER_KINDS key."""
    k = str(kind or "").strip()
    return KIND_ALIASES.get(k, k)


def _top_title_and_tier(conn, cid):
    """Return `(top_title_id, top_tier_str)` for `cid`. `lieges.top_title` returns
    `str | None` (never a tuple); handle tuple defensively if ever mocked."""
    if not cid:
        return None, ""
    top = lieges.top_title(conn, cid)
    if isinstance(top, (tuple, list)):
        tid = top[0] if len(top) > 0 else None
        tier = top[1] if len(top) > 1 and top[1] else (lieges.top_tier_of(conn, cid) or "")
        return tid, tier
    if not top:
        return None, ""
    return top, (lieges.top_tier_of(conn, cid) or "")

# `religion_catalog.female_officer_share(faith_id)` returns 0.05 when
# `female_rulers == "no"`, and >= 0.15 for "grudging" / "yes" / "required".
# A share <= 0.05 bars women from martial office (men only).
KNIGHT_FEMALE_SHARE_MIN = 0.05


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _norm_today(conn, today=None):
    """Normalise `today` into `(datetime.date, int_ordinal)`."""
    if isinstance(today, datetime.datetime):
        d = today.date()
        return d, d.toordinal()
    if isinstance(today, datetime.date):
        return today, today.toordinal()
    if isinstance(today, int) and today > 0:
        return datetime.date.fromordinal(today), today
    if isinstance(today, str) and today:
        try:
            d = datetime.date.fromisoformat(today[:10])
            return d, d.toordinal()
        except ValueError:
            pass
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    if row and row[0]:
        d = row[0].date() if isinstance(row[0], datetime.datetime) else row[0]
        if isinstance(d, datetime.date):
            return d, d.toordinal()
    d = datetime.date(1066, 1, 1)
    return d, d.toordinal()


def _char_info(conn, cid):
    if not cid:
        return None
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN c.id, c.name, c.gender, c.dob, coalesce(c.is_dead, false), "
        "coalesce(c.is_noble, false), c.roles, coalesce(c.serves_cid, ''), "
        "coalesce(c.council_of, ''), coalesce(c.home_id, ''), "
        "coalesce(c.dynasty, ''), coalesce(c.is_placeholder, false)",
        {"id": cid},
    )
    if not row:
        return None
    return {
        "cid": row[0],
        "name": row[1] or "",
        "gender": row[2] or "",
        "dob": row[3],
        "dead": bool(row[4]),
        "is_noble": bool(row[5]),
        "roles": list(row[6] or []),
        "serves_cid": row[7] or "",
        "council_of": row[8] or "",
        "home_id": row[9] or "",
        "dynasty": row[10] or "",
        "is_placeholder": bool(row[11]),
    }


def _faith_of(conn, cid):
    if not cid:
        return None
    fid, _ = religion.religion_of(conn, cid)
    return fid


def _is_clergy(conn, cid, roles, faith_id=None):
    rset = {str(r).strip() for r in (roles or [])}
    if rset & {"Ruler", "Count", "Duke", "King", "Emperor"}:
        return False
    if household_roles._is_chaplain(roles):
        return True
    all_titles = religion_catalog.all_clergy_titles()
    return any(r in all_titles for r in rset)


def _default_detail(kind):
    if kind == "knighting":
        return {"cap": None, "count": 0}
    if kind == "concubine":
        return {"guardian": None}
    if kind == "household_service":
        return {"roles": [], "posts": []}
    if kind == "fostering":
        return {"direction": None, "child_ids": []}
    if kind == "proposal":
        return {"guardian": None}
    if kind == "fealty":
        return {"player_top": None, "target_top": None}
    if kind == "peace_terms":
        return {"war_id": None}
    if kind == "faith_petition":
        return {"kinds": []}
    if kind == "ransom":
        return {"prisoner_ids": []}
    if kind == "end_marriage":
        return {"how": None, "piety": 0}
    if kind == "put_aside_concubine":
        return {"concubine": None}
    if kind == "ask_khul":
        return {"husband": None, "giver": None, "role": None, "direct": False}
    if kind == "conversion":
        return {"faith": None, "faith_name": None, "their_faith": None, "their_faith_name": None}
    return {}


def _ok(kind, detail=None):
    d = _default_detail(kind)
    if detail:
        d.update(detail)
    return {"kind": kind, "ok": True, "reason": "", "detail": d}


def _refuse(kind, reason, detail=None):
    d = _default_detail(kind)
    if detail:
        d.update(detail)
    return {"kind": kind, "ok": False, "reason": str(reason or "not eligible"), "detail": d}


def _is_nameless_soul(conn, player_id, t_info):
    """Return True when `t_info` is a nameless placeholder soul (bench B-3):
    either their stored name is empty / id-like / an unparsed role descriptor
    ('A guard', etc.), or they are an unnamed placeholder commoner whose name
    the player has not yet learned (`KNOWS_NAME`, honest-stranger split)."""
    raw_name = (t_info.get("name") or "").strip()
    if not raw_name:
        return True
    if placeholder_generator.is_idlike_name(raw_name):
        return True
    if raw_name.lower().startswith(("a ", "an ", "the ")):
        return True
    if name_knowledge._name_pattern(raw_name) is None:
        return True
    if t_info.get("is_placeholder") and not t_info.get("is_noble"):
        cid = t_info["cid"]
        if (
            t_info.get("council_of") == player_id
            or t_info.get("serves_cid") == player_id
            or cid in kin.close_kin(conn, player_id)
        ):
            return False
        p_faith = _faith_of(conn, player_id) or "rel_catholic"
        if household_roles.is_gentle_born(conn, cid) or rm.is_faith_clergy(conn, cid, p_faith):
            return False
        try:
            seeded = (
                _one(
                    conn,
                    "MATCH (:Character)-[r:KNOWS_NAME]->(:Character) "
                    "RETURN r.via ORDER BY r.via LIMIT 1",
                )
                is not None
            )
        except Exception:
            seeded = False
        if seeded and not name_knowledge.knows_name(conn, player_id, cid):
            return True
    return False


def _base_guard(conn, player_id, target_id, kind=None):
    """Universal checks that refuse every offer kind when violated.
    Returns `(p_info, t_info, err_reason)`."""
    if not player_id or not target_id:
        return None, None, "unknown soul"
    if str(player_id) == str(target_id):
        return None, None, "you cannot offer that to yourself"
    p = _char_info(conn, player_id)
    t = _char_info(conn, target_id)
    if not p or not t:
        return p, t, "unknown soul"
    if p["dead"]:
        return p, t, "you are dead"
    if t["dead"]:
        return p, t, "the dead take no offers"
    if _is_nameless_soul(conn, player_id, t):
        return p, t, "you do not know their name"
    if dungeon.edge_of(conn, player_id) is not None:
        return p, t, "you are held in captivity"
    if dungeon.edge_of(conn, target_id) is not None:
        if kind == "fealty" and dungeon._captor_ok(conn, player_id, target_id):
            return p, t, None
        return p, t, "they are held in captivity"
    return p, t, None


_INST_KINDS_BY_OFFER = {
    "knighting": ("knighting",),
    "concubine": ("concubinage", "concubine"),
    "household_service": ("service", "household_service"),
    "fostering": ("fosterage", "fostering"),
    "proposal": ("match_offer", "proposal", "betrothal"),
    "fealty": ("fealty", "fealty_demand", "fealty_offer"),
    "peace_terms": ("peace_offer", "peace_terms"),
    "faith_petition": ("faith_petition",),
    "ransom": ("ransom", "ransom_demand", "ransom_offer"),
    "end_marriage": (),
    "put_aside_concubine": (),
    "ask_khul": ("khul_ask",),
    "conversion": ("conversion",),
}


def _has_duplicate_offer(conn, player_id, target_id, kind):
    """Guard 1 & Guard 7 (P5a): refuse when an open contract, riding/pending
    instrument, or (for 'knighting') scheduled knighting ceremony already
    exists for `(kind, target_id)`."""
    kind = canonical_kind(kind)
    if kind == "knighting":
        try:
            from db import knights_make
            if knights_make.ceremony_for(conn, target_id):
                return "a knighting ceremony is already scheduled"
        except ImportError:
            pass
        except Exception:
            pass
        try:
            cer_row = _one(
                conn,
                "MATCH (e:EventNode) WHERE e.type = 'knighting' "
                "AND e.state IN ['scheduled', 'gathering', 'open'] "
                "AND (e.subject_id = $cid OR e.target_id = $cid) "
                "RETURN e.id ORDER BY e.id LIMIT 1",
                {"cid": target_id},
            )
            if cer_row:
                return "a knighting ceremony is already scheduled"
        except Exception:
            pass

    try:
        from db import contracts, diplomacy
        st = diplomacy.load_state(conn)
    except Exception:
        return None

    inst_kinds = _INST_KINDS_BY_OFFER.get(kind, (kind,))
    for inst in (st.get("instruments") or {}).values():
        if not isinstance(inst, dict):
            continue
        pl = inst.get("payload") or {}
        c = contracts.contract_of(inst)
        if c and c.get("state") == "open":
            raw_ck = c.get("kind") or pl.get("kind") or "proposal"
            c_kind = canonical_kind(raw_ck)
            c_det = c.get("detail") or pl.get("detail") or {}
            involved = {
                x for x in (
                    c.get("ours"),
                    c.get("theirs"),
                    c_det.get("child_id") if isinstance(c_det, dict) else None,
                    c_det.get("child_cid") if isinstance(c_det, dict) else None,
                    c_det.get("ward") if isinstance(c_det, dict) else None,
                    c_det.get("subject_cid") if isinstance(c_det, dict) else None,
                    pl.get("ours"),
                    pl.get("theirs"),
                    pl.get("child_id"),
                    pl.get("target_id"),
                )
                if x
            }
            if c_kind == "fostering":
                for x in (c.get("counterparty"), inst.get("to_cid")):
                    if x:
                        involved.add(x)
            for prow in c.get("parties") or []:
                if not isinstance(prow, dict) or not prow.get("cid"):
                    continue
                if prow.get("role") == "subject":
                    involved.add(prow["cid"])
                elif prow.get("role") == "counterparty" and c_kind == "fostering":
                    involved.add(prow["cid"])
            player_in = player_id in {
                c.get("proposer"),
                c.get("counterparty"),
                inst.get("from_cid"),
                inst.get("to_cid"),
            }
            if player_in and target_id in involved:
                if c_kind == kind:
                    return f"an offer of {kind.replace('_', ' ')} is already open"
                if kind == "concubine" and c_kind == "proposal":
                    return "already promised in an open marriage contract"
                if kind == "proposal" and c_kind == "concubine":
                    return "an offer of concubinage is already open"

        if inst.get("state") in ("riding", "arrived", "waiting"):
            i_kind = str(inst.get("kind") or "")
            p_kind = str(pl.get("kind") or pl.get("offer_kind") or "")
            matches_kind = (
                i_kind in inst_kinds
                or canonical_kind(i_kind) == kind
                or (p_kind and canonical_kind(p_kind) == kind)
            )
            if not matches_kind:
                continue
            if kind == "ransom":
                t_cids = {
                    x for x in (pl.get("cid"), pl.get("prisoner_id"))
                    if x and x != player_id
                }
            elif kind in ("concubine", "household_service", "proposal"):
                subj_cids = {
                    x for x in (
                        pl.get("theirs"),
                        pl.get("ours"),
                        pl.get("target_id"),
                    )
                    if x and x != player_id
                }
                t_cids = subj_cids if subj_cids else (
                    {inst.get("to_cid")} if inst.get("to_cid") and inst.get("to_cid") != player_id else set()
                )
            else:
                t_cids = {
                    x for x in (
                        inst.get("to_cid"),
                        pl.get("theirs"),
                        pl.get("ours"),
                        pl.get("child_id"),
                        pl.get("target_id"),
                        pl.get("prisoner_id"),
                    )
                    if x and x != player_id
                }
            if inst.get("from_cid") == player_id and target_id in t_cids:
                return f"an offer of {kind.replace('_', ' ')} is already on the road"
    return None


def _child_ids_in_open_fosterage(conn):
    """Return set of child_ids already in an open fosterage contract or riding offer."""
    out = set()
    try:
        from db import contracts, diplomacy
        st = diplomacy.load_state(conn)
        for inst in (st.get("instruments") or {}).values():
            if not isinstance(inst, dict):
                continue
            pl = inst.get("payload") or {}
            c = contracts.contract_of(inst)
            if c and c.get("state") == "open":
                raw_ck = c.get("kind") or pl.get("kind") or ""
                if canonical_kind(raw_ck) == "fostering":
                    c_det = c.get("detail") or pl.get("detail") or {}
                    for x in (
                        c.get("ours"),
                        c.get("theirs"),
                        c_det.get("child_id") if isinstance(c_det, dict) else None,
                        pl.get("child_id"),
                    ):
                        if x:
                            out.add(x)
            elif inst.get("state") in ("riding", "arrived", "waiting"):
                raw_ik = inst.get("kind") or pl.get("kind") or pl.get("offer_kind") or ""
                if canonical_kind(raw_ik) == "fostering":
                    for x in (pl.get("child_id"), pl.get("ours"), pl.get("theirs")):
                        if x:
                            out.add(x)
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# 1. knighting
# ---------------------------------------------------------------------------

def _is_already_knight(conn, cid, roles):
    if household_generator.role_key_of(roles) == "household_knight":
        return True
    for r in roles or []:
        if str(r).strip().lower() in ("knight", "household knight", "household_knight"):
            return True
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'knight'}]->(d:Deed) "
            "WHERE d.kind = 'knighting' RETURN d.id ORDER BY d.id LIMIT 1",
            {"c": cid},
        )
        if row:
            return True
    except Exception:
        pass
    return False


def _county_of_char(conn, cid, home_id=""):
    """Walk CONTAINS upward in Python (Kuzu Law 3) to find cid's County node."""
    starts = []
    row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
        {"c": cid},
    )
    if row:
        starts.append((row[0], row[1] or ""))
    if home_id:
        hrow = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.type",
            {"id": home_id},
        )
        if hrow:
            starts.append((hrow[0], hrow[1] or ""))
    for loc_id, loc_type in starts:
        cur_id, cur_type = loc_id, loc_type
        seen = set()
        for _ in range(7):
            if cur_type == "County":
                return cur_id
            if not cur_id or cur_id in seen:
                break
            seen.add(cur_id)
            up = _one(
                conn,
                "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                "RETURN p.id, p.type ORDER BY p.id LIMIT 1",
                {"id": cur_id},
            )
            if not up:
                break
            cur_id, cur_type = up[0], up[1] or ""
    return None


def _is_guest_at_player_court(conn, player_id, p_fort, p_top, target_id):
    row = _one(conn, "MATCH (g:GameState) RETURN g.noble_visits")
    if row and row[0]:
        try:
            visits = json.loads(row[0]) or []
        except (TypeError, ValueError):
            visits = []
        for v in visits:
            if not isinstance(v, dict):
                continue
            if (p_fort and v.get("dest") == p_fort) or v.get("host") == player_id:
                party = (
                    {v.get("leader")}
                    | set(v.get("companions") or ())
                    | set(v.get("guards") or ())
                )
                if target_id in party:
                    return True
    try:
        from db import diplomacy
        st = diplomacy.load_state(conn)
        for e in (st.get("envoys") or {}).values():
            if not isinstance(e, dict):
                continue
            if e.get("cid") == target_id and e.get("state") == "posted":
                if e.get("to_cid") == player_id or (p_top and e.get("to_top") == p_top):
                    return True
    except Exception:
        pass
    return False


def _in_player_household_guest_or_realm(conn, player_id, t_info, today_ord):
    target_id = t_info["cid"]
    p_fort = household_roles.fort_of(conn, player_id)
    if t_info["serves_cid"] == player_id or t_info["council_of"] == player_id:
        return True
    if p_fort:
        if target_id in household_roles._fort_resident_ids(conn, p_fort):
            return True
        if household_roles.fort_of(conn, target_id) == p_fort:
            return True
    p_top, _ = _top_title_and_tier(conn, player_id)
    if _is_guest_at_player_court(conn, player_id, p_fort, p_top, target_id):
        return True
    if p_top:
        ctx = war_engine.WarContext(conn, today_ord)
        if ctx.char_in_realm(target_id, p_top):
            return True
        realm_counties = {loc for _tid, loc in ctx.counties(p_top)}
        t_county = _county_of_char(conn, target_id, t_info["home_id"])
        if t_county and t_county in realm_counties:
            return True
    return False


def _m(ctx, key, compute):
    """Request-scoped reuse of a read (menus-perf P5). `ctx` is the dict `eligible` / `one` makes for
    ONE request; None computes every time. Same contract as knights_make._cx (it is the same shape)."""
    if ctx is None:
        return compute()
    if key not in ctx:
        ctx[key] = compute()
    return ctx[key]


def _player_knight_count_and_cap(conn, player_id, ctx=None):
    _cx = _m
    p_fort = _cx(ctx, ("fort", player_id), lambda: household_roles.fort_of(conn, player_id))
    p_top, _p_tier_str = _cx(ctx, ("tt", player_id), lambda: _top_title_and_tier(conn, player_id))
    p_top = p_top or ""

    roster_cids = set()
    seat_homes = set()
    try:
        from db import knights
        if p_fort:
            seat_homes = set(knights.seat_homes(conn, p_fort) or ())
        if p_top:
            for r in _cx(ctx, ("roster", p_top), lambda: knights.roster(conn, p_top)):
                if not r.get("captive") and r.get("duty") != "captive" and r.get("cid"):
                    roster_cids.add(r["cid"])
    except Exception:
        pass

    cids = set(roster_cids)
    if p_fort:
        cids |= set(_cx(ctx, ("fres", p_fort), lambda: household_roles._fort_resident_ids(conn, p_fort)))
    for (scid,) in _rows(
        conn,
        "MATCH (c:Character) WHERE c.serves_cid = $p "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"p": player_id},
    ):
        cids.add(scid)

    count = 0
    if cids:
        for cid, roles, dead, serves_cid, home_id in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.roles, coalesce(c.is_dead, false), "
            "coalesce(c.serves_cid, ''), coalesce(c.home_id, '') ORDER BY c.id",
            {"ids": sorted(cids)},
        ):
            if dead or cid == player_id:
                continue
            if household_generator.role_key_of(roles or []) != "household_knight":
                continue
            if dungeon.edge_of(conn, cid) is not None:
                continue
            if cid not in roster_cids and serves_cid != player_id:
                if serves_cid:
                    continue
                if seat_homes and home_id and home_id not in seat_homes:
                    continue
            count += 1
    return count, None


def _check_knighting(conn, p_info, t_info, today_date, today_ord, ctx=None):
    from db import knights_make, skills

    target_id = t_info["cid"]
    player_id = p_info["cid"]
    count, cap = _player_knight_count_and_cap(conn, player_id, ctx)
    roles = t_info["roles"]
    is_squire = ("Squire" in roles) or (household_generator.role_key_of(roles) == "squire")
    cost_d = 0 if is_squire else int(knights_make.HORSE_AND_HARNESS_COST)
    det = {"cap": cap, "count": count, "cost_d": cost_d}

    if _is_already_knight(conn, target_id, roles):
        return _refuse("knighting", "already a knight", det)
    dup = _has_duplicate_offer(conn, player_id, target_id, "knighting")
    if dup:
        return _refuse("knighting", dup, det)
    if _is_clergy(conn, target_id, roles):
        return _refuse("knighting", "the clergy do not take the spurs", det)

    age = household_roles._age_on(t_info["dob"], today_date) if t_info["dob"] else None
    if age is None or ages.is_minor(age):
        return _refuse("knighting", "too young to be dubbed a knight", det)

    if t_info["gender"] not in ("Male", "Female"):
        return _refuse("knighting", "not eligible for martial office", det)
    if t_info["gender"] == "Female" and not knights_make._faith_allows_female_knights(conn, player_id, target_id):
        return _refuse("knighting", "your faith bars women from martial office", det)

    if not knights_make._in_lord_household(
        conn,
        player_id,
        target_id,
        roles=roles,
        home_id=t_info["home_id"],
        serves_cid=t_info["serves_cid"],
        council_of=t_info["council_of"],
        ctx=ctx,
    ):
        return _refuse("knighting", "not of your household", det)

    if not knights_make.is_worthy(conn, player_id, target_id, today=today_ord, ctx=ctx):
        return _refuse("knighting", "has not proved worthy of knight's spurs", det)

    arms_label = knights_make._arms_role_label(roles)
    is_commended = target_id in knights_make._commended_cids(conn, ctx=ctx)
    # An OR of three: the captain test (a whole fort's residents) is the dearest, so it is asked last.
    knows_seasoned = arms_label is None and not is_commended and (
        skills.knows_skill(conn, player_id, target_id, "martial")
        and int(knights_make._cx(ctx, ("martial", target_id), lambda: war_engine.martial_of(conn, target_id)))
        >= knights_make.WORTHY_MIN_MARTIAL
    )
    if not (
        arms_label is not None
        or is_commended
        or knows_seasoned
        or knights_make._is_fort_captain(conn, player_id, target_id, ctx)
    ):
        return _refuse("knighting", "you do not know their mettle in arms", det)

    return _ok("knighting", det)


# ---------------------------------------------------------------------------
# 2. concubine
# ---------------------------------------------------------------------------

def _guardian_for_concubine(conn, player_id, target_id, ctx=None):
    """Find the guardian who must consent (her house head / father / guardian),
    reusing `lieges._house_ruler`, `kin.parents_of` (father first), and
    `lieges.ruler_of_subject`."""
    head = _m(ctx, ("hr", target_id, None), lambda: lieges._house_ruler(conn, target_id, None))
    if head and head not in (player_id, target_id):
        return head
    parents = sorted(_m(ctx, ("par", target_id), lambda: kin.parents_of(conn, target_id)))
    if parents:
        genders = {
            r[0]: (r[1] or "")
            for r in _rows(
                conn,
                "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                "RETURN c.id, c.gender ORDER BY c.id",
                {"ids": parents},
            )
        }
        living = [p for p in parents if p in genders and p not in (player_id, target_id)]
        if living:
            living.sort(key=lambda p: (0 if genders.get(p) == "Male" else 1, p))
            return living[0]
    subj_ruler = _m(ctx, ("ros", target_id), lambda: lieges.ruler_of_subject(conn, target_id))
    if subj_ruler and subj_ruler not in (player_id, target_id):
        return subj_ruler
    return None


def _check_concubine(conn, p_info, t_info, today_date, ctx=None):
    player_id = p_info["cid"]
    target_id = t_info["cid"]
    guardian = _guardian_for_concubine(conn, player_id, target_id, ctx)
    det = {"guardian": guardian}

    age = household_roles._age_on(t_info["dob"], today_date) if t_info["dob"] else None
    if age is None or ages.is_romance_minor(age) or dungeon._minor(conn, target_id):
        return _refuse("concubine", "too young to be taken as a concubine", det)

    why = dungeon._concubine_why_not(conn, player_id, target_id)
    if why:
        return _refuse("concubine", why, det)

    if lieges.is_ruler(conn, target_id):
        return _refuse("concubine", "a landed ruler will not become a concubine", det)
    if _is_clergy(conn, target_id, t_info["roles"]):
        return _refuse("concubine", "bound to holy orders", det)
    if rm.patron_of(conn, target_id):
        return _refuse("concubine", "already a concubine", det)
    if rm.spouses_of(conn, target_id):
        return _refuse("concubine", "already married", det)
    if rm.betrothed_of(conn, target_id) or target_id in matches.souls_in_flight(conn):
        return _refuse("concubine", "already promised in marriage", det)
    dup = _has_duplicate_offer(conn, player_id, target_id, "concubine")
    if dup:
        return _refuse("concubine", dup, det)

    return _ok("concubine", det)


# ---------------------------------------------------------------------------
# 3. household_service
# ---------------------------------------------------------------------------

def _check_household_service(conn, p_info, t_info, today_date, detail=None):
    player_id = p_info["cid"]
    target_id = t_info["cid"]
    empty = {"roles": [], "posts": []}

    # Guard 6 (P5a): service to a soul who serves another lord or is already bound
    # (landed, councillor, herald, posted envoy, captive, spouse living at another
    # court, already in your household).
    if lieges.is_ruler(conn, target_id):
        return _refuse("household_service", "a landed ruler does not take household service", empty)
    if dungeon.edge_of(conn, target_id) is not None:
        return _refuse("household_service", "a captive cannot enter household service", empty)
    # C6b 'Offer a post': clergy are no longer refused outright - eligible_posts_for narrows them
    # to the chaplain's seat, an envoy, physician or tutor; with none open they are refused below.
    clergy = _is_clergy(conn, target_id, t_info["roles"])
    if t_info.get("council_of"):
        return _refuse("household_service", "already sits on a council", empty)
    if "Herald" in (t_info.get("roles") or []):
        return _refuse("household_service", "already serves as a herald", empty)
    try:
        from db import herald
        if target_id in set((herald._map(conn) or {}).values()):
            return _refuse("household_service", "already serves as a herald", empty)
    except Exception:
        pass
    try:
        from db import diplomacy
        if target_id in diplomacy.envoy_cids(conn):
            return _refuse("household_service", "posted abroad as an envoy", empty)
    except Exception:
        pass

    p_fort = household_roles.fort_of(conn, player_id)
    t_fort = household_roles.fort_of(conn, target_id)
    spouses = rm.spouses_of(conn, target_id)
    if spouses:
        for sp_id in spouses:
            sp_fort = household_roles.fort_of(conn, sp_id)
            if (
                (p_fort and sp_fort and sp_fort != p_fort)
                or (p_fort and t_fort and t_fort != p_fort)
                or lieges.is_ruler(conn, sp_id)
            ):
                return _refuse("household_service", "wed and keeping another court", empty)

    # bf1104-b: naming an attendant of the PLAYER'S OWN household (a companion, a page, a squire, a
    # lady-in-waiting: a SERVES edge to the lord and/or a service title) the lord's ENVOY is a
    # reassignment, not a second hiring - the chancellor's suggestion offered exactly this and the
    # card failed 'already in household service'. All three household refusals below (serves the
    # lord / service title / not a promotable household post) are skipped for the envoy post only.
    # eligible_posts_for refuses every attendant, so the envoy post is built by
    # diplomacy.envoy_post_for (same gate: pool, room, a court that takes one). A soul bound to
    # ANOTHER master stays refused.
    _svc = any(r in household_roles.SERVICE_TITLES for r in (t_info.get("roles") or []))
    if (detail or {}).get("post") == "envoy" and (t_info.get("serves_cid") in ("", None, player_id))             and (_svc or t_info.get("serves_cid") == player_id):
        dup = _has_duplicate_offer(conn, player_id, target_id, "household_service")
        if dup:
            return _refuse("household_service", dup, empty)
        from db import diplomacy
        ep = diplomacy.envoy_post_for(conn, player_id, target_id)
        if ep is None:
            return _refuse("household_service", "no court is open for an envoy", empty)
        return _ok("household_service", {"roles": [], "posts": [ep]})

    if t_info.get("serves_cid"):
        if t_info["serves_cid"] == player_id:
            return _refuse("household_service", "already serves in your household", empty)
        return _refuse("household_service", "already bound in service", empty)
    if any(r in household_roles.SERVICE_TITLES for r in (t_info.get("roles") or [])):
        return _refuse("household_service", "already in household service", empty)
    rk = household_generator.role_key_of(t_info.get("roles") or [])
    # C6b (user 11-01): SEATED COURT STAFF (physician, tutor, ...) and a free household knight may be
    # offered a HIGHER post; their old post falls vacant. Servants and attendants never.
    promotable = (
        rk in household_roles.OFFER_STAFF_KEYS
        or (rk == "household_knight" and not t_info.get("serves_cid"))
    )
    if rk is not None and rk != "courtier" and not promotable:
        return _refuse("household_service", "already holds a household post", empty)
    if (
        "Household" in (t_info.get("roles") or [])
        and "Courtier" not in (t_info.get("roles") or [])
        and not promotable
    ):
        return _refuse("household_service", "already in your household", empty)

    dup = _has_duplicate_offer(conn, player_id, target_id, "household_service")
    if dup:
        return _refuse("household_service", dup, empty)

    if (detail or {}).get("post") == "envoy":
        # bf1104: the ENVOY post alone is asked - diplomacy.envoy_post_for is the very gate
        # eligible_posts_for applies to its envoy family (pool, room, a court that takes one),
        # without walking every other post (~3 s a soul: the chancellor's daily suggestion asked it
        # and envoy_tasks_probe / contract_probe ran past their 600 s timeout).
        from db import diplomacy
        ep = diplomacy.envoy_post_for(conn, player_id, target_id)
        if ep is None:
            return _refuse("household_service", "no envoy's post is open to them", empty)
        return _ok("household_service", {"roles": [], "posts": [ep]})

    # menus-perf round 2: the envoy pools (the hall's candidate ids) are judged by eligible_posts_for and
    # again by the 'envoy_closed' note below; hold them for this one evaluation (read-only; exited in
    # finally by the context manager). A failure to open it only means today's unshared reads.
    with _envoy_scope(conn, player_id):
        return _household_service_posts(conn, player_id, target_id, today_date, p_fort, empty, clergy, detail)


@contextlib.contextmanager
def _envoy_scope(conn, player_id):
    cm = None
    try:
        from db import diplomacy
        if diplomacy._pass_for(conn, player_id) is None:   # else an outer pass is open: reuse it
            cm = diplomacy.envoy_pass(conn, player_id)  # nothing is read until an envoy question asks
            cm.__enter__()
    except Exception as exc:
        print(f"[offers] envoy pass skipped: {exc}")
        cm = None
    # ONE yield, outside the setup's try (a body that raises must not reach a second yield)
    try:
        yield
    finally:
        if cm is not None:
            cm.__exit__(None, None, None)


def _household_service_posts(conn, player_id, target_id, today_date, p_fort, empty, clergy, detail):
    roles_list, why = household_roles.eligible_service_roles(
        conn, p_fort, target_id, current_date=today_date
    )
    posts = household_roles.eligible_posts_for(
        conn, player_id, target_id, today_date, roles_list=list(roles_list or [])
    )
    if not posts:
        if clergy:
            return _refuse("household_service", "bound to holy orders", empty)
        return _refuse("household_service", why or "no suitable household post", empty)
    if (detail or {}).get("post") == "envoy" and not any(p.get("family") == "envoy" for p in posts):
        # bf1104-b: other posts being open does not make the ENVOY post open (no free court, envoys
        # at their number); offers.make would only fail later with 'that post is not open to them'.
        return _refuse("household_service", "no envoy's post is open to them", empty)
    out = {"roles": roles_list, "posts": posts}
    # Bug inbox 20261120-144715 ("Can I not offer her to be an envoy?"): the post was simply
    # missing for a commoner. Say why when it is her BIRTH that bars it (the envoy pools,
    # diplomacy._envoy_pool), never for a full roster or no court to receive one.
    if not any(p.get("family") == "envoy" for p in posts):
        try:
            from db import diplomacy
            if (target_id not in diplomacy.envoy_cids(conn)
                    and not diplomacy.envoy_pool_ok(conn, player_id, target_id)):
                out["envoy_closed"] = "birth"
        except Exception as exc:
            print(f"[offers] envoy note skipped: {exc}")
    return _ok("household_service", out)


# ---------------------------------------------------------------------------
# 4. fostering
# ---------------------------------------------------------------------------

def _already_fostered(conn, child_cid):
    if not child_cid:
        return False
    try:
        from db import contracts
        if child_cid in contracts.souls_bound(conn, kinds={"fosterage"}):
            return True
    except Exception:
        pass
    try:
        from db import contracts, diplomacy
        st = diplomacy.load_state(conn)
        for inst in (st.get("instruments") or {}).values():
            if not isinstance(inst, dict):
                continue
            c = contracts.contract_of(inst)
            if not c or c.get("state") != contracts.SEALED:
                continue
            if contracts._kind(c, inst) != "fosterage":
                continue
            det = c.get("detail") or c.get("terms") or (inst.get("payload") or {}).get("detail") or {}
            ward = (
                det.get("child_cid")
                or det.get("child_id")
                or det.get("ward")
                or det.get("subject_cid")
                or ""
            )
            if not ward:
                pl = inst.get("payload") or {}
                ward = pl.get("child_id") or pl.get("theirs") or pl.get("ours") or ""
            if ward == child_cid and contracts._still_sealed(conn, c, inst):
                return True
    except Exception:
        pass
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
            "WHERE d.kind = 'fosterage' AND r.role IN ['ward', 'actor'] "
            "RETURN d.id ORDER BY d.id LIMIT 1",
            {"c": child_cid},
        )
        return bool(row)
    except Exception:
        return False


def _is_another_house_child(conn, player_id, p_info, t_info, p_fort, ctx=None):
    target_id = t_info["cid"]
    if target_id in _m(ctx, ("kids", player_id), lambda: kin.children_of(conn, player_id)):
        return False
    if target_id in _m(ctx, ("ck", player_id), lambda: kin.close_kin(conn, player_id)):
        return False
    t_fort = _m(ctx, ("fort", target_id), lambda: household_roles.fort_of(conn, target_id))
    if p_fort and t_fort == p_fort and t_info["dynasty"] == p_info["dynasty"] and p_info["dynasty"]:
        return False
    head = _m(ctx, ("hr", target_id, player_id), lambda: lieges._house_ruler(conn, target_id, player_id))
    if head == player_id:
        return False
    if head and head != player_id:
        return True
    parents = _m(ctx, ("par", target_id), lambda: kin.parents_of(conn, target_id))
    if parents and player_id not in parents:
        return True
    if t_info["is_noble"] and (not p_info["dynasty"] or t_info["dynasty"] != p_info["dynasty"]):
        return True
    return False


def _is_other_house_guardian(conn, player_id, p_info, t_info, p_fort, ctx=None):
    target_id = t_info["cid"]
    if target_id in _m(ctx, ("ck", player_id), lambda: kin.close_kin(conn, player_id)):
        return False
    if lieges.is_ruler(conn, target_id):
        return True
    for sp in rm.spouses_of(conn, target_id):
        if sp != player_id and lieges.is_ruler(conn, sp):
            return True
    head = _m(ctx, ("hr", target_id, player_id), lambda: lieges._house_ruler(conn, target_id, player_id))
    if head == target_id:
        return True
    t_fort = _m(ctx, ("fort", target_id), lambda: household_roles.fort_of(conn, target_id))
    if t_info["is_noble"] and (not p_fort or t_fort != p_fort):
        return True
    return False


def _check_fostering(conn, p_info, t_info, today_date, ctx=None):
    player_id = p_info["cid"]
    target_id = t_info["cid"]
    lo_age, hi_age = annals.FOSTER_AGE_RANGE
    p_fort = _m(ctx, ("fort", player_id), lambda: household_roles.fort_of(conn, player_id))

    dup = _has_duplicate_offer(conn, player_id, target_id, "fostering")
    if dup:
        return _refuse("fostering", dup, {"direction": None, "child_ids": []})

    t_age = household_roles._age_on(t_info["dob"], today_date) if t_info["dob"] else None
    if t_age is not None and ages.is_minor(t_age):
        if not (lo_age <= t_age <= hi_age):
            return _refuse(
                "fostering",
                f"wards are fostered between ages {lo_age} and {hi_age}",
                {"direction": "take", "child_ids": []},
            )
        if _already_fostered(conn, target_id):
            return _refuse(
                "fostering",
                "already placed as a ward",
                {"direction": "take", "child_ids": []},
            )
        if not _is_another_house_child(conn, player_id, p_info, t_info, p_fort, ctx):
            return _refuse(
                "fostering",
                "a ward must be of another house",
                {"direction": "take", "child_ids": []},
            )
        return _ok("fostering", {"direction": "take", "child_ids": [target_id]})

    if t_age is None or ages.is_minor(t_age):
        return _refuse("fostering", "not of age to foster a ward", {"direction": None, "child_ids": []})
    if _is_clergy(conn, target_id, t_info["roles"]):
        return _refuse("fostering", "the clergy do not keep noble wards", {"direction": "send", "child_ids": []})
    if not _is_other_house_guardian(conn, player_id, p_info, t_info, p_fort, ctx):
        return _refuse("fostering", "not the head or guardian of another house", {"direction": "send", "child_ids": []})

    in_open_fosterage = _child_ids_in_open_fosterage(conn)
    my_kids = sorted(kin.children_of(conn, player_id))
    eligible_kids = []
    for kcid in my_kids:
        if kcid in in_open_fosterage:
            continue
        kinfo = _char_info(conn, kcid)
        if not kinfo or kinfo["dead"]:
            continue
        if dungeon.edge_of(conn, kcid) is not None:
            continue
        kage = household_roles._age_on(kinfo["dob"], today_date) if kinfo["dob"] else None
        if kage is None or not (lo_age <= kage <= hi_age):
            continue
        if _already_fostered(conn, kcid):
            continue
        eligible_kids.append(kcid)

    if not eligible_kids:
        return _refuse(
            "fostering",
            f"you have no child aged {lo_age} to {hi_age} to send as a ward",
            {"direction": "send", "child_ids": []},
        )
    return _ok("fostering", {"direction": "send", "child_ids": eligible_kids})


# ---------------------------------------------------------------------------
# 5. proposal
# ---------------------------------------------------------------------------

def _proposal_guardian(conn, player_id, target_id, ctx=None):
    """House head who must consent on the `matches.offer` path, or None when
    `target_id` is their own ruler / has no separate house head."""
    if lieges.is_ruler(conn, target_id):
        return None
    head = _m(ctx, ("hr", target_id, None), lambda: lieges._house_ruler(conn, target_id, None))
    if head and head not in (player_id, target_id):
        return head
    subj_ruler = _m(ctx, ("ros", target_id), lambda: lieges.ruler_of_subject(conn, target_id))
    if subj_ruler and subj_ruler not in (player_id, target_id):
        return subj_ruler
    return None


def _check_proposal(conn, p_info, t_info, today_date, today_ord, ctx=None):
    player_id = p_info["cid"]
    target_id = t_info["cid"]
    guardian = _proposal_guardian(conn, player_id, target_id, ctx)
    det = {"guardian": guardian}

    p_age = household_roles._age_on(p_info["dob"], today_date) if p_info["dob"] else None
    t_age = household_roles._age_on(t_info["dob"], today_date) if t_info["dob"] else None
    if (p_age is None or ages.is_romance_minor(p_age) or t_age is None
            or ages.is_romance_minor(t_age)):
        return _refuse("proposal", "too young to wed", det)

    in_flight = matches.souls_in_flight(conn)
    if rm.spouses_of(conn, player_id) or rm.spouses_of(conn, target_id):
        return _refuse("proposal", "already married", det)
    if (
        rm.betrothed_of(conn, player_id)
        or rm.betrothed_of(conn, target_id)
        or player_id in in_flight
        or target_id in in_flight
    ):
        return _refuse("proposal", "a promise already stands", det)
    dup = _has_duplicate_offer(conn, player_id, target_id, "proposal")
    if dup:
        return _refuse("proposal", dup, det)

    for cid, roles in ((player_id, p_info["roles"]), (target_id, t_info["roles"])):
        if _is_clergy(conn, cid, roles):
            fid = _faith_of(conn, cid) or "rel_catholic"
            if not religion_catalog.clergy_may_marry(fid):
                return _refuse("proposal", "bound to holy vows", det)

    ok_m, why_m = rm.can_marry(conn, player_id, target_id)
    if not ok_m:
        # Cross-faith proposals are weighed by the house unless can_betroth also
        # refuses them; check can_betroth when can_marry refused only on cross-faith.
        if why_m == "no altar would have them both":
            ok_b, why_b, _wed = rm.can_betroth(conn, player_id, target_id)
            if not ok_b:
                return _refuse("proposal", why_b or why_m, det)
        else:
            return _refuse("proposal", why_m, det)

    to_ruler = guardian or (target_id if lieges.is_ruler(conn, target_id) else None)
    if to_ruler and to_ruler != player_id:
        w = matches._world(conn, today_ord)
        if matches._at_war(w, player_id, to_ruler):
            return _refuse("proposal", "the two houses are at war", det)

    return _ok("proposal", det)


# ---------------------------------------------------------------------------
# 6. fealty
# ---------------------------------------------------------------------------

def _check_fealty(conn, p_info, t_info, today_ord=None):
    player_id = p_info["cid"]
    target_id = t_info["cid"]
    p_top, _ = _top_title_and_tier(conn, player_id)
    t_top, _ = _top_title_and_tier(conn, target_id)
    det = {"player_top": p_top, "target_top": t_top}

    dup = _has_duplicate_offer(conn, player_id, target_id, "fealty")
    if dup:
        return _refuse("fealty", dup, det)

    dungeon._ctx_reset()
    if dungeon.edge_of(conn, target_id) is not None:
        if not dungeon._captor_ok(conn, player_id, target_id):
            return _refuse("fealty", "they are held in captivity", det)
        why_f = dungeon._why(dungeon.fate_options(conn, player_id, target_id, today_ord), "price")
        if why_f:
            return _refuse("fealty", why_f, det)
        rec = dungeon.rec_of(conn, target_id, player_id, adopt=False)
        why = dungeon.fealty_why_not(
            conn, player_id, target_id, cap_top=rec.get("top") or p_top or ""
        )
        if why is not None:
            return _refuse("fealty", why, det)
        return _ok("fealty", {**det, "captive": True})

    why = dungeon.fealty_why_not(conn, player_id, target_id, cap_top=p_top or "")
    if why is not None:
        return _refuse("fealty", why, det)
    return _ok("fealty", det)


# ---------------------------------------------------------------------------
# 7. peace_terms
# ---------------------------------------------------------------------------

def _check_peace_terms(conn, p_info, t_info, today_ord):
    player_id = p_info["cid"]
    target_id = t_info["cid"]
    my_top, _ = _top_title_and_tier(conn, player_id)
    if not my_top:
        return _refuse("peace_terms", "you hold no war seal", {"war_id": None})

    dup = _has_duplicate_offer(conn, player_id, target_id, "peace_terms")
    if dup:
        return _refuse("peace_terms", dup, {"war_id": None})

    candidate_tops = [my_top]
    if len(my_top) > 1 and my_top[:1] not in candidate_tops:
        candidate_tops.append(my_top[:1])

    war_rows = _rows(
        conn,
        "MATCH (w:WarNode) WHERE w.status = 'raging' "
        "AND (w.attacker_title IN $ts OR w.defender_title IN $ts) "
        "RETURN w.id, w.attacker_title, w.defender_title ORDER BY w.id",
        {"ts": candidate_tops},
    )
    matched_war_id = None
    matched_synthetic = False
    for wid, atk_t, def_t in war_rows:
        w, side, err = peace_terms._my_war(conn, wid)
        if err or not w or not side:
            w = peace_terms._live_war(conn, wid)
            if not w:
                continue
            if atk_t in candidate_tops:
                side = "attacker"
                if atk_t != my_top:
                    matched_synthetic = True
            elif def_t in candidate_tops:
                side = "defender"
                if def_t != my_top:
                    matched_synthetic = True
            else:
                continue
        _es, _enemy_top, enemy_cid = peace_terms._enemy(conn, w, side)
        if enemy_cid == target_id:
            matched_war_id = wid
            break

    if not matched_war_id:
        return _refuse("peace_terms", "you are not at war with their house", {"war_id": None})

    det = {"war_id": matched_war_id}
    if peace_terms._riding_offer(conn, player_id, matched_war_id):
        return _refuse("peace_terms", "an offer of peace is already on the road", det)
    if peace_terms._recent_offer(
        conn, player_id, matched_war_id, today_ord, peace_terms.PLAYER_RETRY_DAYS
    ):
        return _refuse("peace_terms", "an offer was sent within the fortnight", det)

    if not matched_synthetic:
        comp = peace_terms.compose(conn, matched_war_id)
        if not comp.get("ok"):
            return _refuse("peace_terms", comp.get("reason") or "peace terms cannot be composed", det)

    return _ok("peace_terms", det)


# ---------------------------------------------------------------------------
# 8. faith_petition
# ---------------------------------------------------------------------------

def _check_faith_petition(conn, p_info, t_info):
    player_id = p_info["cid"]
    target_id = t_info["cid"]
    p_rid = _faith_of(conn, player_id) or "rel_catholic"
    t_rid = _faith_of(conn, target_id)

    if not t_rid or religion_catalog.resolve_id(t_rid) != religion_catalog.resolve_id(p_rid):
        return _refuse("faith_petition", "not a cleric of your faith", {"kinds": []})

    if not rm.is_faith_clergy(conn, target_id, p_rid):
        return _refuse("faith_petition", "not a cleric of your faith", {"kinds": []})

    dup = _has_duplicate_offer(conn, player_id, target_id, "faith_petition")
    if dup:
        return _refuse("faith_petition", dup, {"kinds": []})

    kinds = rm.eligible_petition_kinds(conn, player_id)
    if not kinds:
        return _refuse("faith_petition", "no petition is open to you now", {"kinds": []})

    return _ok("faith_petition", {"kinds": kinds})


# ---------------------------------------------------------------------------
# 10-12. the player's own marriage doors (marriage under strain P4)
# ---------------------------------------------------------------------------

def _check_end_marriage(conn, p_info, t_info):
    from db import marriage_player
    why, det = marriage_player.end_marriage_check(conn, p_info["cid"], t_info["cid"])
    if why:
        return _refuse("end_marriage", why, det)       # det carries decree_pending (offers.eligible_for shows it)
    return _ok("end_marriage", det)


def _check_put_aside_concubine(conn, p_info, t_info):
    from db import marriage_player
    why, det = marriage_player.put_aside_check(conn, p_info["cid"], t_info["cid"])
    if why:
        return _refuse("put_aside_concubine", why)
    return _ok("put_aside_concubine", det)


def _check_conversion(conn, p_info, t_info, today_ord):
    """'Ask them to take your faith': the target keeps ANOTHER faith, is not a child, and the player's own faith
    is professed (a faith kept in secret cannot be preached: declare it first). One rule store -
    conversion.ask_check, shared with the NPC door."""
    from db import conversion
    why, det = conversion.ask_check(conn, p_info["cid"], t_info["cid"], today_ord)
    if why:
        return _refuse("conversion", why, det)
    dup = _has_duplicate_offer(conn, p_info["cid"], t_info["cid"], "conversion")
    if dup:
        return _refuse("conversion", dup, det)
    return _ok("conversion", det)


def _check_ask_khul(conn, p_info, t_info, today_ord):
    from db import marriage_player
    why, det = marriage_player.ask_khul_check(conn, p_info["cid"], t_info["cid"], today_ord)
    if why:
        return _refuse("ask_khul", why)
    dup = _has_duplicate_offer(conn, p_info["cid"], t_info["cid"], "ask_khul")
    if dup:
        return _refuse("ask_khul", dup)
    return _ok("ask_khul", det)


# ---------------------------------------------------------------------------
# 9. ransom
# ---------------------------------------------------------------------------

def _check_ransom(conn, p_info, t_info, today_ord=None, ctx=None):
    player_id = p_info["cid"]
    target_id = t_info["cid"]
    if dungeon._minor(conn, target_id):
        return _refuse("ransom", "a minor cannot answer a ransom demand", {"prisoner_ids": []})

    dungeon._ctx_reset()
    st = dungeon.load_state(conn)
    t_kin = dungeon._kin_ids(conn, target_id) | set(_m(ctx, ("ck", target_id), lambda: kin.close_kin(conn, target_id)))
    t_titles = set(dungeon._titles_of(conn, target_id))

    captives = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.id ORDER BY c.id",
        )
    ]

    prisoner_ids = []
    in_flight_seen = False
    cooldown_seen = False
    for pcid in captives:
        if pcid in (player_id, target_id):
            continue
        if not dungeon._captor_ok(conn, player_id, pcid):
            continue
        rec = (st.get("p") or {}).get(pcid) or {}
        payer_cid, payer_top = dungeon._ransom_payer(conn, pcid, rec)
        if not payer_cid:
            continue
        is_target_kin_or_vassal = (
            payer_cid == target_id
            or (payer_top and payer_top in t_titles)
            or pcid in t_kin
            or lieges.liege_of(conn, pcid) == target_id
            or lieges.ruler_of_subject(conn, pcid) == target_id
        )
        if not is_target_kin_or_vassal:
            continue
        if dungeon.ransom_in_flight(conn, rec) or _has_duplicate_offer(conn, player_id, pcid, "ransom"):
            in_flight_seen = True
            continue
        if today_ord is not None and (int(today_ord) - int((rec.get("tried") or {}).get("ransom", -10**6))) < 14:
            cooldown_seen = True
            continue
        prisoner_ids.append(pcid)

    if not prisoner_ids:
        if in_flight_seen:
            return _refuse("ransom", "a ransom demand is already on the road", {"prisoner_ids": []})
        if cooldown_seen:
            return _refuse("ransom", "ransom was recently refused; ask again later", {"prisoner_ids": []})
        return _refuse("ransom", "you hold none of their kin or vassals captive", {"prisoner_ids": []})

    return _ok("ransom", {"prisoner_ids": prisoner_ids})


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def one(conn, player_id, target_id, kind, today=None, detail=None):
    """Evaluate eligibility for a single offer `kind` (accepting aliases)."""
    kind = canonical_kind(kind)
    if kind not in OFFER_KINDS:
        return {"kind": str(kind), "ok": False, "reason": "unknown offer kind", "detail": {}}
    today_date, today_ord = _norm_today(conn, today)
    p_info, t_info, err = _base_guard(conn, player_id, target_id, kind=kind)
    if err is not None:
        return _refuse(kind, err)

    ctx = {}
    with captain.request_scope(conn, ctx):
        return _one_kind(conn, kind, p_info, t_info, today_date, today_ord, detail, ctx)


def _one_kind(conn, kind, p_info, t_info, today_date, today_ord, detail, ctx=None):
    if kind == "knighting":
        return _check_knighting(conn, p_info, t_info, today_date, today_ord, ctx=ctx)
    if kind == "concubine":
        return _check_concubine(conn, p_info, t_info, today_date, ctx=ctx)
    if kind == "household_service":
        return _check_household_service(conn, p_info, t_info, today_date, detail)
    if kind == "fostering":
        return _check_fostering(conn, p_info, t_info, today_date, ctx=ctx)
    if kind == "proposal":
        return _check_proposal(conn, p_info, t_info, today_date, today_ord, ctx=ctx)
    if kind == "fealty":
        return _check_fealty(conn, p_info, t_info, today_ord)
    if kind == "peace_terms":
        return _check_peace_terms(conn, p_info, t_info, today_ord)
    if kind == "faith_petition":
        return _check_faith_petition(conn, p_info, t_info)
    if kind == "ransom":
        return _check_ransom(conn, p_info, t_info, today_ord, ctx=ctx)
    if kind == "end_marriage":
        return _check_end_marriage(conn, p_info, t_info)
    if kind == "put_aside_concubine":
        return _check_put_aside_concubine(conn, p_info, t_info)
    if kind == "ask_khul":
        return _check_ask_khul(conn, p_info, t_info, today_ord)
    if kind == "conversion":
        return _check_conversion(conn, p_info, t_info, today_ord)
    return _refuse(kind, "unknown offer kind")


def eligible(conn, player_id, target_id, today=None):
    """Evaluate all 9 offer kinds in canonical order for `(player_id, target_id)`."""
    today_date, today_ord = _norm_today(conn, today)
    p_info, t_info, err = _base_guard(conn, player_id, target_id)
    if err is not None:
        if (
            err == "they are held in captivity"
            and p_info
            and t_info
            and dungeon._captor_ok(conn, player_id, target_id)
        ):
            return [
                _check_fealty(conn, p_info, t_info, today_ord) if k == "fealty" else _refuse(k, err)
                for k in OFFER_KINDS
            ]
        return [_refuse(k, err) for k in OFFER_KINDS]
    ctx = {}  # request-scoped (menus-perf P5): dies with this call, never stored
    with captain.request_scope(conn, ctx):
        return _eligible_all(conn, p_info, t_info, today_date, today_ord, ctx)


def _eligible_all(conn, p_info, t_info, today_date, today_ord, ctx):
    return [
        _check_knighting(conn, p_info, t_info, today_date, today_ord, ctx=ctx),
        _check_concubine(conn, p_info, t_info, today_date, ctx=ctx),
        _check_household_service(conn, p_info, t_info, today_date),
        _check_fostering(conn, p_info, t_info, today_date, ctx=ctx),
        _check_proposal(conn, p_info, t_info, today_date, today_ord, ctx=ctx),
        _check_fealty(conn, p_info, t_info, today_ord),
        _check_peace_terms(conn, p_info, t_info, today_ord),
        _check_faith_petition(conn, p_info, t_info),
        _check_ransom(conn, p_info, t_info, today_ord, ctx=ctx),
        _check_end_marriage(conn, p_info, t_info),
        _check_put_aside_concubine(conn, p_info, t_info),
        _check_ask_khul(conn, p_info, t_info, today_ord),
        _check_conversion(conn, p_info, t_info, today_ord),
    ]
