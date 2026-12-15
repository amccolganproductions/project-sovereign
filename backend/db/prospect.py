"""prospect.py — Package P5d1: the lord sends men to look for what the land hides (R4, R5, D7, D8).

One active prospect per county in `finance_state["prospects"][county_id]`. Costs
`PROSPECT_COST_D` pence paid upfront to the county's folk (`finance_works._payers`,
`_folk_ep`, `purse.transfer`) and resolves after `PROSPECT_WEEKS` weeks on the
steward's effective skill (`finance_works._eff_skill`), teaching at most one
unworked hidden site of the county to `lord_cid` (`sites.learn`).
"""
from db import finance_engine as fe
from db import finance_works as fw
from db import purse
from db import sites
from db import work_sites

PROSPECT_COST_D = 600
PROSPECT_WEEKS = 4
PROSPECTS_KEY = "prospects"


def h01(key) -> float:
    return fe.h01(str(key))


def _holds_county(conn, lord_cid, county_id) -> bool:
    if conn is None or not lord_cid or not county_id:
        return False
    return bool(fw._one(
        conn,
        "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode)"
        "-[:CAPITAL_LOCATION]->(l:LocationNode {id: $l, type: 'County'}) "
        "RETURN t.id ORDER BY t.id LIMIT 1",
        {"c": str(lord_cid), "l": str(county_id)},
    ))


def view_of(conn, state, holder_cid, county_id) -> dict:
    prospects = (state or {}).get(PROSPECTS_KEY) if isinstance(state, dict) else None
    rec = prospects.get(county_id) if isinstance(prospects, dict) else None
    is_out = False
    if isinstance(rec, dict) and rec.get("due_day") is not None:
        lord = str(rec.get("lord_cid") or "")
        if (not holder_cid or lord == str(holder_cid)) and (
            conn is None or _holds_county(conn, lord, county_id)
        ):
            is_out = True
    return {
        "out": is_out,
        "due_day": int(rec["due_day"]) if is_out else None,
        "cost_d": PROSPECT_COST_D,
    }


def start(conn, pid, title_id, county_id) -> dict:
    """Pay `PROSPECT_COST_D` to the county's folk and send prospectors out for `PROSPECT_WEEKS` weeks."""
    if not pid or not title_id or not county_id:
        return {"ok": False, "reason": "not_yours"}
    if not fw._held(conn, pid, title_id) or not _holds_county(conn, pid, county_id):
        return {"ok": False, "reason": "not_yours"}
    state = fe._load_state(conn)
    prospects = state.get(PROSPECTS_KEY)
    existing = prospects.get(county_id) if isinstance(prospects, dict) else None
    if isinstance(existing, dict) and _holds_county(conn, existing.get("lord_cid"), county_id):
        return {"ok": False, "reason": "already_prospecting"}
    county_title, top = fw._payers(conn, pid, title_id, county_id)
    pool = {t for t in (county_title, top) if t} or {title_id}
    if sum(fw._gold_of(conn, t) for t in pool) < PROSPECT_COST_D:
        return {"ok": False, "reason": "short_coin"}
    cname = fw._county_name(conn, county_id) or county_id
    why = f"Prospecting in {cname}"
    folk = fw._folk_ep(conn, county_id)
    if folk is None:
        # H9: the prospectors' pay goes to the county's folk; a county the economy does not keep has
        # no such purse, and coin is never paid into nothing - refused, nothing moves
        return {"ok": False, "reason": "not_seeded"}
    ct_take = min(PROSPECT_COST_D, fw._gold_of(conn, county_title)) if county_title else 0
    paid = purse.transfer(conn, ("title", county_title), folk, ct_take, why) if ct_take > 0 else 0
    if paid < PROSPECT_COST_D and top and top != county_title:
        extra = purse.transfer(conn, ("title", top), folk, PROSPECT_COST_D - paid, why)
        if paid + extra < PROSPECT_COST_D:
            if paid > 0:
                purse.transfer(conn, folk, ("title", county_title), paid, why, partial=True)
            if extra > 0:
                purse.transfer(conn, folk, ("title", top), extra, why, partial=True)
            return {"ok": False, "reason": "short_coin"}
        paid += extra
    if paid < PROSPECT_COST_D:
        if paid > 0 and county_title:
            purse.transfer(conn, folk, ("title", county_title), paid, why, partial=True)
        return {"ok": False, "reason": "short_coin"}
    started_day = fw._today_ord(conn)
    due_day = started_day + PROSPECT_WEEKS * 7
    state.setdefault(PROSPECTS_KEY, {})[str(county_id)] = {
        "title_id": str(title_id),
        "lord_cid": str(pid),
        "started_day": int(started_day),
        "due_day": int(due_day),
    }
    fe._save_state(conn, state)
    return {"ok": True, "paid_d": int(paid), "due_day": int(due_day)}


def _found_tiding(conn, cname: str, picked: dict) -> str:
    names = work_sites._names_of(conn, [picked.get("id"), picked.get("point_id")])
    sname = names.get(str(picked.get("id") or ""), "")
    pname = names.get(str(picked.get("point_id") or ""), "")
    if picked.get("kind") == "Mine":
        ore = str(picked.get("ore") or "").strip().lower()
        kind_words = f"{ore} mine" if ore else "mine"
    else:
        kind_words = str(picked.get("kind") or "site").strip().lower()
    if kind_words.endswith("s"):
        phrase = f"{kind_words} are to be had"
    else:
        art = "an" if kind_words[:1] in "aeiou" else "a"
        phrase = f"{art} {kind_words} is to be had"
    where = f"at {pname}" if pname else (f"at {sname}" if sname else f"in {cname}")
    return f"The men sent to prospect {cname} bring word that {phrase} {where}."


def step(conn, state, title, ctx, out=None):
    """Weekly: settle due prospects of `title` (and drop any whose county is no longer held)."""
    if out is None:
        out = {"tidings": []}
    prospects = state.get(PROSPECTS_KEY) if isinstance(state, dict) else None
    if not isinstance(prospects, dict) or not prospects:
        return out
    tid = str((title or {}).get("id") or "")
    cids = {str(x) for x in ((ctx or {}).get("county_ids") or (title or {}).get("county_ids") or ()) if x}
    day_ord = int((ctx or {}).get("day_ord") if isinstance(ctx, dict) and ctx.get("day_ord") is not None
                  else fw._today_ord(conn))
    worked = None
    for cid in sorted(list(prospects.keys())):
        rec = prospects.get(cid)
        if not isinstance(rec, dict):
            prospects.pop(cid, None)
            continue
        lord_cid = str(rec.get("lord_cid") or "").strip()
        if not lord_cid or (conn is not None and not _holds_county(conn, lord_cid, cid)):
            prospects.pop(cid, None)
            continue
        p_tid = str(rec.get("title_id") or tid)
        if p_tid != tid and cid not in cids:
            continue
        due_day = int(rec.get("due_day") or 0)
        if day_ord < due_day:
            continue
        if worked is None:
            worked = sites.worked_ids(conn)
        known = sites.known_ids(state, lord_cid)
        cands = sorted(
            (s for s in sites.county_sites(conn, cid)
             if s.get("id") and s.get("hidden_at_forge")
             and not sites.is_visible(s["blob"], s["id"], known, worked)),
            key=lambda s: str(s["id"]),
        )
        cname = fw._county_name(conn, cid) or cid
        empty_line = f"The men sent to prospect {cname} have come back with nothing to show for it."
        if cands:
            eff_skill = fw._eff_skill(conn, state, lord_cid, p_tid, cid)
            chance = min(0.90, 0.35 + 0.025 * float(eff_skill or 0))
            if h01(f"prospect|{p_tid}|{cid}|{due_day}") < chance:
                idx = min(len(cands) - 1, max(0, int(h01(f"prospect_pick|{p_tid}|{cid}|{due_day}") * len(cands))))
                picked = cands[idx]
                sites.learn(state, lord_cid, picked["id"], how="prospect", day=day_ord)
                out.setdefault("tidings", []).append(_found_tiding(conn, cname, picked))
            else:
                out.setdefault("tidings", []).append(empty_line)
        else:
            out.setdefault("tidings", []).append(empty_line)
        prospects.pop(cid, None)
    return out
