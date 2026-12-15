"""
knights_api.py — HTTP surface for the Military book's household knights leaf.

Routes:
  GET  /api/knights
  POST /api/knights/act   {action, cid?, duty?, muster_ids?}

Shares war_api's connection (and falls back to its own `_conn` when configured
standalone in an offline probe). Skills are exposed strictly as feeling bands
(`band` + `band_label`), never raw numbers.
"""
import json
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import war_api
from db import captain as cap_mod
from db import finance_engine as fe_mod
from db import finance_military as fmil_mod
from db import finance_model as fmodel_mod
from db import guests as guests_mod
from db import household_generator as hg_mod
from db import knights as kn_mod
from db import knights_make as km_mod
from db import lieges as lieges_mod
from db import offer_eligibility as oe_mod
from db import officer_missions as om_mod
from db import skills as skills_mod
from db import war_engine as we_mod

router = APIRouter()
_conn = None

_DUTY_LABELS = {
    "hall": "In the hall",
    "patrol": "On patrol",
    "escort": "On escort duty",
    "riding": "Riding with the host",
    "with_lord": "Riding with you",
    "captive": "Held captive",
}


def configure(conn):
    global _conn
    _conn = conn


def _c():
    if war_api._conn is not None:
        return war_api._conn
    return _conn


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    res = conn.execute(query, params or {})
    return res.get_next() if res.has_next() else None


class KnightsActBody(BaseModel):
    action: str = ""
    cid: Optional[str] = None
    duty: Optional[str] = None
    level: Optional[str] = None
    watch: Optional[str] = None
    muster_ids: Optional[list[str]] = None


def _squires_by_knight(conn, knight_cids):
    """Return `{knight_cid: {'cid': squire_cid, 'name': squire_name}}` for living
    squires bound to `knight_cids`."""
    cids = [str(c) for c in (knight_cids or []) if c]
    if not cids:
        return {}
    try:
        hg_mod._ensure_serves_column(conn)
    except Exception:
        return {}
    out = {}
    for k_cid, s_cid, s_name in _rows(
        conn,
        "MATCH (s:Character) "
        "WHERE s.serves_cid IN $ids AND coalesce(s.is_dead, false) = false "
        "  AND 'Squire' IN s.roles "
        "RETURN s.serves_cid, s.id, s.name ORDER BY s.id",
        {"ids": cids},
    ):
        if k_cid and k_cid not in out:
            out[k_cid] = {"cid": s_cid, "name": s_name or ""}
    return out


def _hedge_status(conn, pid, today):
    """Inspect `knights_make` state for an open pending hedge-knight offer."""
    _data, make_st = km_mod._load_make_state(conn)
    offers = make_st.get("offers") or {}
    for ocid, orec in sorted(offers.items()):
        if not isinstance(orec, dict) or orec.get("state") != "open":
            continue
        if orec.get("lord_id") and orec.get("lord_id") != pid:
            continue
        due = int(orec.get("due_day") or 0)
        if not km_mod._alive(conn, ocid) or (due and today > due):
            continue
        k_name = km_mod._name_of(conn, ocid) or "A hedge knight"
        return {
            "sent_for": True,
            "detail": f"{k_name} waits at your gatehouse for your word.",
        }
    return {"sent_for": False, "detail": ""}


def _guard_role_label(roles):
    """If `roles` belongs to the Captain of the Guard or a household guard,
    return the display role label; else None."""
    rlist = [str(r) for r in (roles or []) if r]
    rlower = {r.strip().lower(): r.strip() for r in rlist}
    if "captain of the guard" in rlower:
        return "Captain of the Guard"
    if "guard sergeant" in rlower:
        return "Guard Sergeant"
    rk = hg_mod.role_key_of(rlist)
    if rk == "guard_sergeant":
        return "Captain of the Guard"
    if "guard" in rlower or "gate guard" in rlower or rk == "guard":
        return rlower.get("guard") or rlower.get("gate guard") or "Guard"
    return None


def _judge_for_leaf(conn, pid, marshal_cid, cid):
    """Return `(band_word, band_slug, judged_by)` for `cid` on the knights leaf."""
    if not cid:
        return ("untried", "", "none")
    lord_knows = bool(pid and skills_mod.knows_skill(conn, pid, cid, "martial"))
    word, slug = skills_mod.marshal_judgement(conn, marshal_cid, cid, lord_cid=pid)
    if lord_knows:
        judged_by = "self"
    elif marshal_cid:
        judged_by = "marshal"
    else:
        judged_by = "none"
    return (word, slug, judged_by)


def _worthy_candidates(conn, pid, seat_fort, today, marshal_cid=None):
    """Men `knights_make.raise_worthy` would accept - the ONE worthiness rule
    lives in knights_make (is_worthy_guard / worthy_candidates); this only
    passes it through so the list and the act can never disagree, and stamps
    each candidate's band_word / band_slug / judged_by via skills.marshal_judgement."""
    if not pid:
        return []
    if marshal_cid is None:
        marshal_cid = om_mod.seat_holder(conn, pid, "marshal") or ""
    raw_list = km_mod.worthy_candidates(conn, pid, seat_fort, today)
    out = []
    for item in (raw_list or []):
        if not isinstance(item, dict):
            continue
        w_cid = str(item.get("cid") or "")
        b_word, b_slug, j_by = _judge_for_leaf(conn, pid, marshal_cid, w_cid)
        row = {k: v for k, v in item.items() if k != "martial"}
        row["band"] = b_slug
        row["band_label"] = b_word
        row["band_slug"] = b_slug
        row["band_word"] = b_word
        row["judged_by"] = j_by
        out.append(row)
    return out


def _home_cids(conn, seat_fort):
    """Living characters whose home_id is `seat_fort` or one of its structures."""
    homes = kn_mod.seat_homes(conn, seat_fort)
    if not homes:
        return set()
    return {r[0] for r in _rows(
        conn,
        "MATCH (c:Character) WHERE c.home_id IN $homes "
        "AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"homes": homes},
    ) if r[0]}


def _squires_of_age(conn, pid, seat_fort, roster_cids, today):
    """Squires who could be dubbed now, filtered through
    `offer_eligibility.one(conn, pid, cid, 'knighting', today)`."""
    if not pid:
        return []
    cand_ids = set()
    if seat_fort:
        cand_ids |= set(km_mod._fort_resident_cids(conn, seat_fort))
        cand_ids |= _home_cids(conn, seat_fort)
    serve_targets = sorted({pid} | set(roster_cids or []))
    if serve_targets:
        try:
            hg_mod._ensure_serves_column(conn)
            for (scid,) in _rows(
                conn,
                "MATCH (s:Character) WHERE s.serves_cid IN $targets "
                "AND coalesce(s.is_dead, false) = false RETURN s.id ORDER BY s.id",
                {"targets": serve_targets},
            ):
                if scid:
                    cand_ids.add(scid)
        except Exception:
            pass

    if not cand_ids:
        return []

    out = []
    for cid, cname in _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids "
        "AND coalesce(c.is_dead, false) = false AND 'Squire' IN c.roles "
        "RETURN c.id, c.name ORDER BY c.id",
        {"ids": sorted(cand_ids)},
    ):
        el = oe_mod.one(conn, pid, cid, "knighting", today)
        if isinstance(el, dict) and el.get("ok") is True:
            out.append({"cid": cid, "name": cname or ""})
    return out


def _scheduled_ceremonies(conn, pid):
    """Scheduled/gathering/open knighting ceremonies for `pid`."""
    if not pid:
        return []
    out = []
    for ev_id, target_id, state, at_min, raw_det in _rows(
        conn,
        "MATCH (e:EventNode) WHERE e.type = 'knighting' AND e.subject_id = $p "
        "AND e.state IN ['scheduled', 'gathering', 'open'] "
        "RETURN e.id, e.target_id, e.state, e.abs_minute, e.detail "
        "ORDER BY e.abs_minute, e.id",
        {"p": pid},
    ):
        try:
            det = json.loads(raw_det) if raw_det else {}
        except Exception:
            det = {}
        if not isinstance(det, dict) or det.get("dubbed"):
            continue
        cid = target_id or det.get("candidate_cid") or ""
        if not cid or not km_mod._alive(conn, cid) or km_mod._is_knight(conn, cid):
            continue
        if not km_mod.ceremony_for(conn, cid):
            continue
        at_val = int(at_min or 0)
        eff_state = km_mod.ceremony_effective_state(conn, ev_id, state, at_val)
        if eff_state == "lapsed":
            continue
        out.append({
            "event_id": ev_id,
            "cid": cid,
            "name": km_mod._name_of(conn, cid) or "",
            "day": at_val // 1440,
            "hour": (at_val % 1440) // 60,
            "state": str(eff_state or "scheduled"),
        })
    return out


def _build_payload(conn):
    pid = kn_mod.player_id(conn)
    title_id = lieges_mod.top_title(conn, pid) if pid else None
    if not pid or not title_id:
        empty_cap = {
            "cid": None,
            "name": "",
            "gender": "",
            "band": "",
            "band_label": "",
            "watch": "steady",
            "candidates": [],
        }
        return {
            "title_id": title_id or "",
            "title_name": "",
            "cap": None,
            "count": 0,
            "barracks": False,
            "cost_month": 0,
            "wage_month": fmodel_mod.fmt_lsd(0),
            "knights": [],
            "muster_ids": [],
            "captain": empty_cap,
            "captain_candidates": [],
            "candidates": [],
            "watch": "steady",
            "hedge": {"sent_for": False, "detail": ""},
            "worthy": [],
            "squires_of_age": [],
            "ceremonies": [],
            "room": {"free": None},
        }

    trow = _one(
        conn,
        "MATCH (t:TitleNode {id: $t}) RETURN t.name, t.tier",
        {"t": title_id},
    )
    title_name = (trow[0] or title_id) if trow else title_id

    st = fe_mod._load_state(conn)
    kn_mod.migrate_player(conn, st, title_id)
    kn_mod.sync(conn, st, title_id)

    barracks = bool(fmil_mod.has_barracks(conn, title_id))
    ros = kn_mod.roster(conn, title_id, state=st)
    count = sum(1 for k in ros if k.get("duty") != "captive")
    roster_cids = [k["cid"] for k in ros if k.get("cid")]
    lance_men_map = {}
    if roster_cids:
        kn_mod._ensure_lance_col(conn)
        for cid_, raw_m in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, coalesce(c.lance_men, -1)",
            {"ids": sorted(set(roster_cids))},
        ):
            v = int(raw_m if raw_m is not None else -1)
            lance_men_map[cid_] = v if v >= 0 else int(kn_mod.lance_men(conn, cid_))
    kwage = int(fmodel_mod.WAGE_BY_ROLE["household_knight"])
    mwage = int(fmodel_mod.WAGE_BY_ROLE["guard"])
    # The real bill: each knight's lance wage (knight + his men-at-arms), the
    # same sum finance_military.month_step bills and view() shows - never a
    # flat knight's wage (Knights II K1b; the leaf read 2s 6d for a lance).
    cost_month = sum(kwage + lance_men_map.get(k["cid"], 0) * mwage for k in ros
                     if k.get("cid") and k.get("duty") != "captive")
    wage_month = fmodel_mod.fmt_lsd(cost_month)

    muster_ids = list(we_mod.muster_ids_of(conn, title_id=title_id, state=st))
    muster_set = set(muster_ids)

    squire_map = _squires_by_knight(conn, roster_cids)
    marshal_cid = om_mod.seat_holder(conn, pid, "marshal") or ""

    knight_rows = []
    for k in ros:
        k_cid = str(k.get("cid") or "")
        k_name = str(k.get("name") or "")
        duty = str(k.get("duty") or "hall")
        b_word, b_slug, j_by = _judge_for_leaf(conn, pid, marshal_cid, k_cid)
        knight_rows.append({
            "cid": k_cid,
            "name": k_name,
            "duty": duty,
            "duty_label": _DUTY_LABELS.get(duty, "In the hall"),
            "band": b_slug,
            "band_label": b_word,
            "band_slug": b_slug,
            "band_word": b_word,
            "judged_by": j_by,
            # K4: a patrolling knight riding (out) or riding home (recalled);
            # K3: his men-at-arms (a count on the knight, words in the UI).
            "out": bool(k.get("out")),
            "recalled": bool(k.get("recalled")),
            "lance_men": lance_men_map.get(k_cid, 0) if k_cid else 0,
            "squire": squire_map.get(k_cid),
            "rides": bool(k_cid in muster_set),
            "can_let_go": bool(duty == "hall"),
            "can_assign": bool(duty in ("hall", "patrol", "escort")),
        })

    today = km_mod._today_ord(conn)
    seat_fort = km_mod._lord_seat_fort(conn, pid)
    cap_summary = cap_mod.captain_summary(
        conn, title_id=title_id, fort_id=seat_fort, state=st
    )
    cap_candidates = list(cap_summary.get("candidates") or [])

    return {
        "title_id": title_id,
        "title_name": title_name,
        "cap": None,
        "count": count,
        "barracks": barracks,
        "cost_month": cost_month,
        "wage_month": wage_month,
        "knights": knight_rows,
        "muster_ids": muster_ids,
        "captain": cap_summary,
        "captain_candidates": cap_candidates,
        "candidates": cap_candidates,
        "watch": cap_summary.get("watch") or "steady",
        "hedge": _hedge_status(conn, pid, today),
        "worthy": _worthy_candidates(conn, pid, seat_fort, today, marshal_cid=marshal_cid),
        "squires_of_age": _squires_of_age(conn, pid, seat_fort, roster_cids, today),
        "ceremonies": _scheduled_ceremonies(conn, pid),
        "room": {"free": None},
    }


@router.get("/api/knights")
def get_knights():
    conn = _c()
    if conn is None:
        raise HTTPException(status_code=503, detail="Database connection not initialized")
    return _build_payload(conn)


@router.post("/api/knights/act")
def post_knights_act(body: KnightsActBody):
    conn = _c()
    if conn is None:
        raise HTTPException(status_code=503, detail="Database connection not initialized")

    act = str(body.action or "").strip()
    pid = kn_mod.player_id(conn)
    title_id = lieges_mod.top_title(conn, pid) if pid else None
    if not pid or not title_id:
        return {
            "ok": False,
            "reason": "No ruling lord holds the hall.",
            "knights": _build_payload(conn),
        }

    trow = _one(
        conn,
        "MATCH (t:TitleNode {id: $t}) RETURN t.tier",
        {"t": title_id},
    )
    tier = (trow[0] or "Count") if trow else "Count"
    today = km_mod._today_ord(conn)

    if act == "let_go":
        cid = str(body.cid or "").strip()
        st = fe_mod._load_state(conn)
        kn_mod.migrate_player(conn, st, title_id)
        kn_mod.sync(conn, st, title_id)
        ros = kn_mod.roster(conn, title_id, state=st)
        k_entry = next((k for k in ros if k.get("cid") == cid), None)
        if not cid or k_entry is None:
            return {
                "ok": False,
                "reason": "No such knight is sworn to your hall.",
                "knights": _build_payload(conn),
            }
        if k_entry.get("duty") != "hall":
            return {
                "ok": False,
                "reason": "Only a knight in the hall may be let go.",
                "knights": _build_payload(conn),
            }
        res = km_mod.let_go(conn, pid, cid, today)
        kn_mod.sync(conn, title_id=title_id)
        if not res.get("ok"):
            return {
                "ok": False,
                "reason": str(res.get("reason") or "Could not let that knight go."),
                "knights": _build_payload(conn),
            }
        return {"ok": True, "knights": _build_payload(conn)}

    if act == "send_for":
        st = fe_mod._load_state(conn)
        kn_mod.migrate_player(conn, st, title_id)
        kn_mod.sync(conn, st, title_id)
        if _hedge_status(conn, pid, today)["sent_for"]:
            return {
                "ok": False,
                "reason": "A hedge knight has already been sent for.",
                "knights": _build_payload(conn),
            }
        res = km_mod.hedge_knight_offer(conn, pid, today)
        if not res.get("ok"):
            return {
                "ok": False,
                "reason": str(res.get("reason") or "Could not send for a hedge knight."),
                "knights": _build_payload(conn),
            }
        return {"ok": True, "knights": _build_payload(conn)}

    if act == "raise":
        cid = str(body.cid or "").strip()
        if not cid:
            return {
                "ok": False,
                "reason": "No candidate named.",
                "knights": _build_payload(conn),
            }
        _data, make_st = km_mod._load_make_state(conn)
        if ((make_st.get("worthy") or {}).get(cid) or {}).get("state") == "open":
            return {
                "ok": False,
                "reason": "He has already been commended for his spurs.",
                "knights": _build_payload(conn),
            }
        res = km_mod.raise_worthy(conn, pid, cid, today)
        if not res.get("ok"):
            return {
                "ok": False,
                "reason": str(res.get("reason") or "Candidate is not eligible."),
                "knights": _build_payload(conn),
            }
        return {"ok": True, "knights": _build_payload(conn)}

    if act == "duty":
        cid = str(body.cid or "").strip()
        duty = str(body.duty or "").strip()
        if duty not in ("hall", "patrol", "escort"):
            return {
                "ok": False,
                "reason": "Duty must be hall, patrol, or escort.",
                "knights": _build_payload(conn),
            }
        st = fe_mod._load_state(conn)
        kn_mod.migrate_player(conn, st, title_id)
        kn_mod.sync(conn, st, title_id)
        ros = kn_mod.roster(conn, title_id, state=st)
        k_entry = next((k for k in ros if k.get("cid") == cid), None)
        if not cid or k_entry is None:
            return {
                "ok": False,
                "reason": "No such knight is sworn to your hall.",
                "knights": _build_payload(conn),
            }
        if k_entry.get("duty") not in ("hall", "patrol", "escort"):
            return {
                "ok": False,
                "reason": "He is away from the keep and cannot be assigned.",
                "knights": _build_payload(conn),
            }
        m = fmil_mod.military_of(st, title_id, tier)
        p_cids = [c for c in (m.get("patrol_cids") or []) if c != cid]
        e_cids = [c for c in (m.get("escort_cids") or []) if c != cid]
        if duty == "patrol":
            p_cids.append(cid)
        elif duty == "escort":
            e_cids.append(cid)
        res = fmil_mod.assign(
            conn,
            pid,
            title_id,
            len(p_cids),
            len(e_cids),
            patrol_cids=p_cids,
            escort_cids=e_cids,
        )
        kn_mod.sync(conn, title_id=title_id)
        if not res.get("ok"):
            return {
                "ok": False,
                "reason": str(res.get("error") or res.get("reason") or "Could not assign duty."),
                "knights": _build_payload(conn),
            }
        return {"ok": True, "knights": _build_payload(conn)}

    if act == "muster":
        res = we_mod.set_muster_ids(conn, body.muster_ids, title_id=title_id)
        if not res.get("ok"):
            return {
                "ok": False,
                "reason": str(res.get("reason") or "Could not update the muster roll."),
                "knights": _build_payload(conn),
            }
        return {"ok": True, "knights": _build_payload(conn)}

    if act == "watch":
        level = str(body.level or body.watch or body.duty or "").strip().lower()
        res = cap_mod.set_watch(conn, title_id, level)
        if not res.get("ok"):
            return {
                "ok": False,
                "reason": str(res.get("reason") or "Could not set the watch."),
                "knights": _build_payload(conn),
            }
        return {"ok": True, "watch": res.get("watch"), "knights": _build_payload(conn)}

    if act == "appoint_captain":
        cid = str(body.cid or "").strip()
        res = cap_mod.appoint(conn, pid, cid)
        if not res.get("ok"):
            return {
                "ok": False,
                "reason": str(res.get("reason") or "Could not appoint Captain of the Guard."),
                "knights": _build_payload(conn),
            }
        return {"ok": True, "cid": res.get("cid"), "knights": _build_payload(conn)}

    if act == "dismiss_captain":
        res = cap_mod.dismiss(conn, pid)
        if not res.get("ok"):
            return {
                "ok": False,
                "reason": str(res.get("reason") or "Could not dismiss Captain of the Guard."),
                "knights": _build_payload(conn),
            }
        return {"ok": True, "cid": res.get("cid"), "knights": _build_payload(conn)}

    return {
        "ok": False,
        "reason": f"Unknown action: {act}",
        "knights": _build_payload(conn),
    }


_GUEST_REFUSAL_REASONS = {
    "at_war": "at war with him",
    "captive": "captive",
    "in_field": "in the field",
    "too_far": "too far for the lead time",
    "dead": "dead",
}


def _outside_noble_guests(
    conn,
    pid,
    seat_fort,
    exclude_cid="",
    lead_days=None,
    day_ord=None,
):
    """Outside nobles the player could invite to a knighting ceremony (rulers
    and noble heads of houses he knows of), evaluated with `guests.road_days`
    and `guests.invite`'s own refusal rules (`guests._rules_verdict` + lead-time
    check)."""
    if not pid or not seat_fort:
        return []

    today = km_mod._today_ord(conn)
    seat_cids = set(km_mod._fort_resident_cids(conn, seat_fort)) | _home_cids(conn, seat_fort)

    known_ids = set()
    try:
        for (kcid,) in _rows(
            conn,
            "MATCH (:Character {id: $p})-[:HAS_MET|KNOWS_NAME]-(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.id ORDER BY c.id",
            {"p": pid},
        ):
            if kcid:
                known_ids.add(kcid)
    except Exception:
        for (kcid,) in _rows(
            conn,
            "MATCH (:Character {id: $p})-[:HAS_MET]-(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.id ORDER BY c.id",
            {"p": pid},
        ):
            if kcid:
                known_ids.add(kcid)

    candidates = {}

    # 1. Living titled rulers (outside the player's seat)
    titled = [
        (cid, cname)
        for cid, cname in _rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.id, c.name ORDER BY c.id",
        )
        if cid and cid != pid and cid != exclude_cid and cid not in seat_cids
    ]
    if titled:
        top_map = lieges_mod._top_titles(conn, [cid for cid, _ in titled])
        top_tids = sorted({t for t in top_map.values() if t})
        tnames = ({r[0]: (r[1] or "") for r in _rows(
            conn,
            "MATCH (t:TitleNode) WHERE t.id IN $ids RETURN t.id, t.name",
            {"ids": top_tids},
        )} if top_tids else {})
        for cid, cname in titled:
            top_tid = top_map.get(cid)
            tname = (tnames.get(top_tid) or top_tid) if top_tid else ""
            candidates[cid] = (cname or cid, tname or "Noble")

    # 2. Living noble heads of houses & known outside nobles
    house_heads = {}
    for cid, cname, dyn, dob in _rows(
        conn,
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "  AND coalesce(c.is_noble, false) = true "
        "RETURN c.id, c.name, coalesce(c.dynasty, ''), c.dob "
        "ORDER BY c.dob, c.id",
    ):
        if not cid or cid == pid or cid == exclude_cid or cid in seat_cids:
            continue
        if dyn and dyn not in house_heads:
            house_heads[dyn] = (cid, cname or cid, f"House {dyn}")
        elif cid in known_ids and cid not in candidates:
            tlabel = f"House {dyn}" if dyn else "Noble"
            candidates[cid] = (cname or cid, tlabel)

    for _dyn, (hcid, hname, htitle) in sorted(house_heads.items()):
        if hcid not in candidates:
            candidates[hcid] = (hname, htitle)

    ev_day = None
    if day_ord is not None:
        try:
            ev_day = int(day_ord)
        except (TypeError, ValueError):
            ev_day = None
    elif lead_days is not None:
        try:
            ev_day = today + int(lead_days)
        except (TypeError, ValueError):
            ev_day = None

    rows = []
    for cid in sorted(candidates):
        cname, title_name = candidates[cid]
        c_fort = guests_mod._fort_of_char(conn, cid)
        if c_fort and c_fort == seat_fort:
            continue

        rd = int(guests_mod.road_days(conn, cid, seat_fort))
        ok, code = guests_mod._rules_verdict(conn, pid, cid)
        if ok and ev_day is not None:
            lead = int(ev_day) - int(today)
            depart_day = int(ev_day) - 1 - int(rd)
            if lead < 1 or depart_day < int(today):
                ok = False
                code = "too_far"
        elif ok and rd > 28:
            ok = False
            code = "too_far"

        reason = _GUEST_REFUSAL_REASONS.get(code, code) if not ok else ""
        rows.append({
            "cid": cid,
            "name": cname,
            "title_name": title_name,
            "road_days": rd,
            "ok": bool(ok),
            "reason": reason,
        })

    rows.sort(
        key=lambda r: (
            0 if r["ok"] else 1,
            0 if r["cid"] in known_ids else 1,
            int(r["road_days"]),
            str(r["name"]),
            str(r["cid"]),
        )
    )
    return rows


@router.get("/api/knights/guests")
def get_knights_guests(
    cid: Optional[str] = None,
    candidate_id: Optional[str] = None,
    lead_days: Optional[int] = None,
    day_ord: Optional[int] = None,
    day: Optional[int] = None,
):
    conn = _c()
    if conn is None:
        raise HTTPException(status_code=503, detail="Database connection not initialized")
    pid = kn_mod.player_id(conn)
    if not pid:
        return []
    seat_fort = km_mod._lord_seat_fort(conn, pid)
    excl = str(cid or candidate_id or "").strip()
    eff_day = day_ord if day_ord is not None else day
    return _outside_noble_guests(
        conn,
        pid,
        seat_fort,
        exclude_cid=excl,
        lead_days=lead_days,
        day_ord=eff_day,
    )


@router.get("/api/knights/lead")
def get_knights_lead(
    guest_ids: Optional[str] = "",
    cid: Optional[str] = None,
):
    conn = _c()
    if conn is None:
        raise HTTPException(status_code=503, detail="Database connection not initialized")
    pid = kn_mod.player_id(conn)
    today = km_mod._today_ord(conn)
    seat_fort = km_mod._lord_seat_fort(conn, pid) if pid else None
    ids = [g.strip() for g in str(guest_ids or "").split(",") if g and g.strip()]
    mld = int(guests_mod.min_lead_days(conn, seat_fort, ids)) if seat_fort else 0
    earliest = today + max(1, mld)
    return {
        "ok": True,
        "min_lead_days": mld,
        "earliest_day": earliest,
        "earliest_day_ord": earliest,
    }
