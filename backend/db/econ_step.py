"""Commodities & Production v3 — daily roll call, weekly production/consumption/rot/prices/bands,
and monthly people & unrest effects (db/econ_step.py).

See plans/commodities-w1-build.md (Phase P1) and plans/commodities.md.
"""
import datetime
import json
import math

from db import econ
from db import econ_catalog as ec
from db import journey_runtime
from db import manpower
from db.placeholder_generator import OCCUPATIONS
try:
    from db import workplace as _wp
except ImportError:
    _wp = None


# Raw -> Processed -> Finished order for weekly production
INDUSTRY_ORDER = (
    # Raw
    "fishery",
    "saltern",
    "woodcutter",
    "quarry",
    "shepherds",
    "hunting_lodge",
    "vineyard",
    "mine",
    # Processed
    "mill",
    "brewery",
    "salter",
    "kiln",
    "weaver",
    # Finished
    "bakery",
    "smith",
)
_IND_RANK = {k: i for i, k in enumerate(INDUSTRY_ORDER)}

# Production dues are gone (coin-conservation, 2026-10-25): a workshop's output goes into the
# COUNTY STORE, which the county's Count title sells to the merchants (merchant_travel pays the
# title for the cargo), so the lord already owns it; a coin toll on top counted it twice and
# minted coin nobody paid. finance_engine still pops st["prod_dues"] and finds nothing.

# Band rank for migration (higher = better fed)
_FED_BANDS = (ec.BAND_ENOUGH, ec.BAND_PLENTY)    # the only bands people walk TO (F5, S5)


_BORDERS = {"conn": None, "map": {}}


def _county_borders(conn):
    """{county: set(bordering counties)} from the map's BORDERS edges - static, read once per
    connection (a fold reopens the world and so re-reads it)."""
    if _BORDERS["conn"] is conn:
        return _BORDERS["map"]
    out = {}
    try:
        res = conn.execute("MATCH (a:LocationNode {type: 'County'})-[:BORDERS]-"
                           "(b:LocationNode {type: 'County'}) RETURN DISTINCT a.id, b.id")
        while res.has_next():
            a, b = res.get_next()
            if a and b and a != b:
                out.setdefault(str(a), set()).add(str(b))
                out.setdefault(str(b), set()).add(str(a))
    except Exception as exc:
        print(f"[econ] county borders unread: {exc}")
    _BORDERS["conn"], _BORDERS["map"] = conn, out
    return out


def _food_room(c, p, d):
    """People a county's barn can take on and still be 'enough' at the next harvest (S5): its
    store person-days over the weeks to harvest (at least MIGRATE_MIN_WEEKS), less its mouths."""
    w = max(ec.weeks_to_harvest(d), manpower.MIGRATE_MIN_WEEKS)
    fed = ec.food_pd(c.get("stock") or {}) / (ec.WEEKLY_NEED_PER_PERSON * w)
    return max(0, int(fed - manpower.effective_mouths(p)))


_BAND_FEED_RANK = {
    ec.BAND_FAMINE: 0,
    ec.BAND_DEARTH: 1,
    ec.BAND_LEAN: 2,
    ec.BAND_ENOUGH: 3,
    ec.BAND_PLENTY: 4,
}

# Monthly unrest delta by food band
_BAND_UNREST_DELTA = {
    ec.BAND_PLENTY: -1,
    ec.BAND_ENOUGH: 0,
    ec.BAND_LEAN: 2,
    ec.BAND_DEARTH: 5,
    ec.BAND_FAMINE: 10,
}


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _jload(raw):
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def _to_ord(val):
    if val is None or val == "":
        return 0
    if hasattr(val, "toordinal"):
        try:
            return int(val.toordinal())
        except Exception:
            return 0
    try:
        return int(val)
    except Exception:
        return 0


def _master_roles_for(kind, subcat=""):
    roles = set()
    if subcat and subcat in OCCUPATIONS and OCCUPATIONS[subcat]:
        roles.add(OCCUPATIONS[subcat][0])
    ind_spec = ec.INDUSTRIES.get(kind) or {}
    if ind_spec.get("master_role"):
        roles.add(ind_spec["master_role"])
    for r in ind_spec.get("master_roles") or ():
        roles.add(r)
    return roles


def _primary_master_role(kind, subcat=""):
    if subcat and subcat in OCCUPATIONS and OCCUPATIONS[subcat]:
        return OCCUPATIONS[subcat][0]
    return (ec.INDUSTRIES.get(kind) or {}).get("master_role") or ""


def _master_banished(struct_id, home_id, workplace_id=""):
    """True when a master has been banished from `struct_id`: a commuter whose
    WORKS_AT still points at `struct_id` is NOT banished by living in a house."""
    if not struct_id:
        return False
    if workplace_id and workplace_id == struct_id:
        return False
    return bool(home_id and home_id != struct_id)


# ---------------------------------------------------------------------------
# 1. Master status & binding
# ---------------------------------------------------------------------------

def read_master_status(conn, st):
    """Batch-read status for all currently bound master_cids across st['counties'].
    Called ONCE per daily_pass call before the day loop.
    Executes NO query at all if no industry has a bound master_cid.
    """
    if conn is None or not isinstance(st, dict):
        return {"_travelling": set()}
    ids = sorted({
        str(ind.get("master_cid") or "")
        for c in (st.get("counties") or {}).values()
        for ind in (c.get("industries") or [])
        if ind.get("master_cid")
    })
    if not ids:
        return {"_travelling": set()}
    rows = _rows(
        conn,
        "MATCH (g:GameState), (c:Character) WHERE c.id IN $ids "
        "RETURN c.id, coalesce(c.is_dead, false), c.died_on, "
        "coalesce(c.sick_until_day, 0), coalesce(c.gaoled_until_day, 0), "
        "coalesce(c.outlawed, false), coalesce(c.home_id, ''), "
        "coalesce(g.journeys, '') "
        "ORDER BY c.id",
        {"ids": ids},
    )
    trav_set = set()
    if rows:
        # g.journeys is a JSON string; travelling_cids wants the parsed rows.
        try:
            jlist = json.loads(rows[0][7]) if rows[0][7] else []
        except Exception:
            jlist = []
        trav_set = journey_runtime.travelling_cids(jlist if isinstance(jlist, list) else [])
    wp_map = _wp.bulk_workplaces(conn, ids) if _wp is not None else {}
    status = {"_travelling": trav_set}
    for cid, is_dead, died_on, sick_d, gaoled_d, outlawed, home_id, _j in rows:
        cid_s = str(cid or "")
        died_ord = _to_ord(died_on)
        status[cid_s] = {
            "is_dead": bool(is_dead),
            "died_ord": died_ord,
            "died_on": died_ord,
            "sick_until_day": int(sick_d or 0),
            "gaoled_until_day": int(gaoled_d or 0),
            "outlawed": bool(outlawed),
            "home_id": str(home_id or ""),
            "workplace_id": wp_map.get(cid_s, ""),
            "travelling": cid_s in trav_set,
        }
    return status


def bind_masters(conn, st, status=None):
    """Bind generated work/home Structure nodes and their master Characters to
    matching county industry entries via ONE 2-hop query from County.
    Leaves already-bound or vacant industries untouched.
    """
    if conn is None or not isinstance(st, dict):
        return 0
    counties = st.get("counties") or {}
    if not counties:
        return 0
    # Quick check: if every industry is already bound or vacant, skip query
    # An unbuilt (level 0) site keeps no keeper, so it never asks for a bind (scarcity v2.4)
    # ... nor does a kind with no structure face (the vineyard: keeperless, nothing to bind to)
    needs_bind = any(
        not ind.get("master_cid") and int(ind.get("vacant_since") or 0) <= 0
        and int(ind.get("level") or 0) > 0
        and (ec.INDUSTRIES.get(ind.get("kind")) or {}).get("faces", True)
        for c in counties.values()
        for ind in (c.get("industries") or [])
    )
    if not needs_bind:
        return 0

    _bind_tail = (
        "RETURN cty.id, p.id, p.type, p.name, p.blob, b.id, b.name, b.blob, "
        "c.id, c.roles, coalesce(c.is_dead, false), c.died_on, "
        "coalesce(c.sick_until_day, 0), coalesce(c.gaoled_until_day, 0), "
        "coalesce(c.outlawed, false), coalesce(c.home_id, '') "
        "ORDER BY cty.id, p.id, b.id, c.id"
    )
    try:
        wp_rows = _rows(
            conn,
            "MATCH (cty:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
            "-[:CONTAINS]->(b:LocationNode {type: 'Structure'})<-[:WORKS_AT]-(c:Character) "
            + _bind_tail,
        )
    except Exception:
        wp_rows = []
    loc_rows = _rows(
        conn,
        "MATCH (cty:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
        "-[:CONTAINS]->(b:LocationNode {type: 'Structure'})<-[:LOCATED_IN]-(c:Character) "
        + _bind_tail,
    )
    bound_count = 0
    trav_set = (status or {}).get("_travelling") or set()

    # Track already-bound structures and characters per county
    used_structs = {}
    used_cids = {}
    for cid, cty in counties.items():
        s_set = set()
        c_set = set()
        for ind in cty.get("industries") or []:
            if ind.get("structure_id"):
                s_set.add(str(ind["structure_id"]))
            if ind.get("master_cid"):
                c_set.add(str(ind["master_cid"]))
        used_structs[cid] = s_set
        used_cids[cid] = c_set

    seen_pairs = set()
    p_blob_cache = {}
    b_blob_cache = {}
    for (
        cty_id, p_id, p_type, p_name, p_blob_raw,
        b_id, b_name, b_blob_raw,
        c_id, c_roles, is_dead, died_on,
        sick_d, gaoled_d, outlawed, home_id,
    ), from_wp in [(r, True) for r in wp_rows] + [(r, False) for r in loc_rows]:
        cty_s = str(cty_id or "")
        if cty_s not in counties:
            continue
        b_s = str(b_id or "")
        c_s = str(c_id or "")
        if not b_s or not c_s or (b_s, c_s) in seen_pairs:
            continue
        seen_pairs.add((b_s, c_s))
        if b_s in used_structs[cty_s] or c_s in used_cids[cty_s]:
            continue
        # Do not bind a dead, outlawed, or banished character as a live master
        home_s = str(home_id or "")
        wp_id = b_s if from_wp else ""
        if bool(is_dead) or bool(outlawed) or _master_banished(b_s, home_s, wp_id):
            continue

        p_type_s = str(p_type or "")
        p_key = str(p_id or "")
        if p_key in p_blob_cache:
            p_blob = p_blob_cache[p_key]
        else:
            p_blob = _jload(p_blob_raw)
            p_blob_cache[p_key] = p_blob
        if b_s in b_blob_cache:
            b_blob = b_blob_cache[b_s]
        else:
            b_blob = _jload(b_blob_raw)
            b_blob_cache[b_s] = b_blob
        subcat = str(b_blob.get("charter_subcategory") or b_blob.get("kind") or b_name or "")

        if p_type_s in ("Settlement", "Village"):
            settlement_id = str(p_id or "")
            kind = (
                ec.kind_for_face(subcat, b_blob, include_mine=False)
                or ec.kind_for_face(str(b_name or ""), b_blob, include_mine=False)
            )
        elif p_type_s == "Mine" or ec.kind_for_face(p_type_s, p_blob, include_mine=True) == "mine":
            if ec.mine_ore_of({"name": str(p_name or ""), "blob": p_blob}) is None:
                continue   # a mine of any of the five ores keeps a foreman (scarcity v2.4, F06)
            settlement_id = ""
            if not subcat:
                subcat = "Mine"
            kind = "mine"
        else:
            settlement_id = ""
            kind = (
                ec.kind_for_face(subcat, b_blob, include_mine=False)
                or ec.kind_for_face(str(b_name or ""), b_blob, include_mine=False)
                or ec.kind_for_face(p_type_s, p_blob, include_mine=False)
            )
        if not kind:
            continue

        roles_list = list(c_roles) if isinstance(c_roles, (list, tuple)) else []
        want_roles = _master_roles_for(kind, subcat)
        if not any(r in want_roles for r in roles_list):
            continue

        # Find matching unbound, non-vacant industry in this county
        inds = counties[cty_s].get("industries") or []
        p_s = str(p_id or "").strip()
        site_ids = {s for s in (b_s.strip(), p_s) if s}
        target_ind = None
        site_matched = False
        if site_ids:
            for ind in inds:
                if ind.get("kind") == kind and str(ind.get("site_id") or "").strip() in site_ids:
                    site_matched = True    # H8: this structure IS that site's: never another row's master
            for ind in inds:
                ind_site = str(ind.get("site_id") or "").strip()
                if (
                    ind.get("kind") == kind
                    and ind_site
                    and ind_site in site_ids
                    and not ind.get("master_cid")
                    and int(ind.get("vacant_since") or 0) <= 0
                    and int(ind.get("level") or 0) > 0
                ):
                    target_ind = ind
                    break
        if target_ind is None and not site_matched:
            for ind in inds:
                if (
                    ind.get("kind") == kind
                    and not str(ind.get("site_id") or "").strip()
                    and str(ind.get("settlement_id") or "") == settlement_id
                    and not ind.get("master_cid")
                    and int(ind.get("vacant_since") or 0) <= 0
                    and int(ind.get("level") or 0) > 0
                ):
                    target_ind = ind
                    break
        if target_ind is None and not site_matched:
            for ind in inds:
                if (
                    ind.get("kind") == kind
                    and not str(ind.get("site_id") or "").strip()
                    and not ind.get("master_cid")
                    and int(ind.get("vacant_since") or 0) <= 0
                    and int(ind.get("level") or 0) > 0
                ):
                    target_ind = ind
                    break
        if target_ind is None:
            continue

        target_ind["master_cid"] = c_s
        target_ind["structure_id"] = b_s
        target_ind["subcat"] = subcat or (ec.INDUSTRIES[kind]["faces"][0] if ec.INDUSTRIES.get(kind) else "")
        used_structs[cty_s].add(b_s)
        used_cids[cty_s].add(c_s)
        bound_count += 1

        if isinstance(status, dict):
            status.setdefault("_travelling", trav_set)
            died_ord = _to_ord(died_on)
            status[c_s] = {
                "is_dead": bool(is_dead),
                "died_ord": died_ord,
                "died_on": died_ord,
                "sick_until_day": int(sick_d or 0),
                "gaoled_until_day": int(gaoled_d or 0),
                "outlawed": bool(outlawed),
                "home_id": home_s,
                "workplace_id": wp_id,
                "travelling": c_s in trav_set,
            }
    return bound_count


# ---------------------------------------------------------------------------
# 2. Succession scheduling & daily roll call
# ---------------------------------------------------------------------------

def _fill_due_successions(conn, st, d_ord, status=None):
    """Execute due successions in st['succession'] whose due <= d_ord (Phase P1b)."""
    if not isinstance(st, dict):
        return 0
    succ = st.get("succession")
    if not isinstance(succ, dict) or not succ:
        return 0
    d_ord = int(d_ord)
    due_ids = [
        iid for iid in sorted(succ.keys())
        if isinstance(succ.get(iid), dict) and int(succ[iid].get("due") or 0) <= d_ord
    ]
    if not due_ids:
        return 0

    from db.placeholder_generator import mint_master

    ind_by_id = {}
    for cid, cty in sorted((st.get("counties") or {}).items()):
        for ind in (cty.get("industries") or ()):
            if isinstance(ind, dict) and ind.get("id"):
                ind_by_id[str(ind["id"])] = (cid, ind)

    cur_date = datetime.date.fromordinal(d_ord)
    filled = 0
    trav_set = (status or {}).get("_travelling") if isinstance(status, dict) else None
    if not isinstance(trav_set, (set, frozenset, list, tuple)):
        trav_set = set()

    for iid in due_ids:
        entry = succ.get(iid)
        if not isinstance(entry, dict):
            succ.pop(iid, None)
            continue
        target = ind_by_id.get(iid)
        if target is None:
            succ.pop(iid, None)
            continue
        cid, ind = target
        if int(ind.get("vacant_since") or 0) <= 0 and ind.get("master_cid"):
            succ.pop(iid, None)
            continue
        if int(ind.get("level") or 0) <= 0:
            succ.pop(iid, None)     # no master is minted for an unbuilt site (scarcity v2.4)
            continue

        kind = str(ind.get("kind") or "")
        subcat = str(ind.get("subcat") or "")
        master_role = _primary_master_role(kind, subcat) or "Keeper"
        struct_id = str(ind.get("structure_id") or "")
        how = str(entry.get("how") or "newcomer")
        cand_cid = str(entry.get("cid") or "")
        due = int(entry.get("due") or d_ord)

        new_cid = ""
        promoted = False
        p_is_dead = False
        p_died_ord = 0
        p_sick_d = 0
        p_gaoled_d = 0
        p_outlawed = False
        p_home_s = struct_id
        p_wp_s = ""
        if how == "promote" and cand_cid and struct_id and conn is not None:
            _cand_ret = (
                "RETURN c.id, c.roles, coalesce(c.is_dead, false), c.died_on, "
                "coalesce(c.sick_until_day, 0), coalesce(c.gaoled_until_day, 0), "
                "coalesce(c.outlawed, false), coalesce(c.home_id, '') "
                "ORDER BY c.id"
            )
            try:
                rows = _rows(
                    conn,
                    "MATCH (c:Character {id: $cid})-[:WORKS_AT]->(b:LocationNode {id: $bid}) "
                    + _cand_ret,
                    {"cid": cand_cid, "bid": struct_id},
                )
            except Exception:
                rows = []
            from_wp = bool(rows)
            if not rows:
                rows = _rows(
                    conn,
                    "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(b:LocationNode {id: $bid}) "
                    + _cand_ret,
                    {"cid": cand_cid, "bid": struct_id},
                )
            if rows:
                _c_id, c_roles, is_dead, died_on, sick_d, gaoled_d, outlawed, home_id = rows[0]
                died_ord = _to_ord(died_on)
                dead_now = 0 < died_ord <= d_ord
                outlawed_now = bool(outlawed)
                home_s = str(home_id or "")
                wp_s = struct_id if from_wp else ((_wp.workplace_of(conn, cand_cid) or "") if _wp is not None else "")
                banished_now = _master_banished(struct_id, home_s, wp_s)
                if not dead_now and not outlawed_now and not banished_now:
                    old_roles = [str(r) for r in (c_roles or []) if r is not None]
                    sub_targets = {f"{master_role}'s Apprentice", f"{master_role}'s Hand"}
                    new_roles = []
                    replaced = False
                    for r in old_roles:
                        if r in sub_targets or r.endswith("'s Apprentice") or r.endswith("'s Hand"):
                            if master_role not in new_roles:
                                new_roles.append(master_role)
                            replaced = True
                        else:
                            if r not in new_roles:
                                new_roles.append(r)
                    if not replaced and master_role not in new_roles:
                        new_roles.append(master_role)
                    conn.execute(
                        "MATCH (c:Character {id: $cid}) SET c.roles = $roles",
                        {"cid": cand_cid, "roles": new_roles},
                    )
                    if _wp is not None and hasattr(_wp, "set_workplace"):
                        _wp.set_workplace(conn, cand_cid, struct_id, role=master_role)
                    new_cid = cand_cid
                    promoted = True
                    p_is_dead = bool(is_dead)
                    p_died_ord = died_ord
                    p_sick_d = int(sick_d or 0)
                    p_gaoled_d = int(gaoled_d or 0)
                    p_outlawed = bool(outlawed)
                    p_home_s = home_s
                    p_wp_s = wp_s or struct_id

        if not new_cid:
            from db import keeper_franchises as _kf
            if conn is not None and _kf.is_finite_county(conn, cid):
                face = _kf.econ_kind_to_face(kind, subcat); tier = _kf.tier_of(face)
                if (how == "franchise" and bool(_county_meta(conn).get(cid, (cid, False))[1])) or tier == 3:
                    entry["due"] = d_ord + 14; continue
                cands = _kf.list_candidates(conn, cid, struct_id, face, master_role, day_ord=d_ord, limit=8)
                chosen = next((x for x in cands if cand_cid and x["cid"] == cand_cid), cands[0] if cands else None)
                if not chosen: entry["how"], entry["cid"], entry["due"] = "vacant", "", d_ord + 14; continue
                chosen_cid = str(chosen["cid"])
                if struct_id:
                    fine_d = _kf.entry_fine_for(face, chosen["relation"]) if tier == 1 else 0
                    if not _kf.apply_franchise_grant(conn, "", struct_id, chosen_cid, fine_d=fine_d, waive=(tier != 1), day_ord=d_ord, econ_st=st).get("ok"):
                        entry["how"], entry["cid"], entry["due"] = "vacant", "", d_ord + 14; continue
                else:
                    r_ch = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": chosen_cid})
                    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": chosen_cid, "r": list(dict.fromkeys([str(x) for x in ((r_ch[0][0] if r_ch else None) or []) if x] + ["Resident", master_role]))})
                new_cid = chosen_cid
            else:
                new_cid = mint_master(conn, struct_id, master_role, f"succ|{iid}|{due}", current_date=cur_date)

        ind["master_cid"] = new_cid
        ind["vacant_since"] = 0
        if isinstance(status, dict):
            status.setdefault("_travelling", trav_set)
            if promoted:
                status[new_cid] = {
                    "is_dead": p_is_dead,
                    "died_ord": p_died_ord,
                    "died_on": p_died_ord,
                    "sick_until_day": p_sick_d,
                    "gaoled_until_day": p_gaoled_d,
                    "outlawed": p_outlawed,
                    "home_id": p_home_s,
                    "workplace_id": p_wp_s or struct_id,
                    "travelling": new_cid in trav_set,
                }
            else:
                status[new_cid] = {
                    "is_dead": False,
                    "died_ord": 0,
                    "died_on": 0,
                    "sick_until_day": 0,
                    "gaoled_until_day": 0,
                    "outlawed": False,
                    "home_id": struct_id,
                    "workplace_id": struct_id,
                    "travelling": new_cid in trav_set,
                }
        succ.pop(iid, None)
        filled += 1

        meta = _county_meta(conn)
        cname, is_player = meta.get(cid, (cid, False))
        if is_player:
            sid = str(ind.get("settlement_id") or "")
            snames = _settlement_names(conn)
            place = snames.get(sid, sid) if sid else cname
            works = str((ec.INDUSTRIES.get(kind) or {}).get("name") or subcat or kind).lower()
            if promoted:
                msg = f"An apprentice has taken over the {works} in {place} as the new {master_role.lower()}."
            else:
                msg = f"A new {master_role.lower()} has arrived to keep the {works} in {place}."
            st.setdefault("tidings", []).append(msg)

    return filled


def _schedule_succession(conn, st, ind, d_ord, vacated_cid="", county_id=""):
    succ = st.setdefault("succession", {})
    iid = str(ind.get("id") or "")
    if not iid or iid in succ or int(ind.get("level") or 0) <= 0:
        return
    kind = str(ind.get("kind") or "")
    subcat = str(ind.get("subcat") or "")
    master_role = _primary_master_role(kind, subcat)
    struct_id = str(ind.get("structure_id") or "")
    app_role = f"{master_role}'s Apprentice" if master_role else ""
    hand_role = f"{master_role}'s Hand" if master_role else ""

    promote_cid = ""
    if conn is not None and struct_id and master_role:
        srows = []
        seen_s = set()
        for rel in ("WORKS_AT", "LOCATED_IN"):
            try:
                for r in _rows(
                    conn,
                    f"MATCH (c:Character)-[:{rel}]->(b:LocationNode {{id: $bid}}) "
                    "WHERE coalesce(c.outlawed, false) = false "
                    "RETURN c.id, c.roles, c.died_on ORDER BY c.id",
                    {"bid": struct_id},
                ):
                    if r[0] not in seen_s:
                        srows.append(r)
                        seen_s.add(r[0])
            except Exception:
                continue
        # Prefer Apprentice first, then Hand
        for cand_role in (app_role, hand_role):
            if not cand_role:
                continue
            for c_id, c_roles, died_on in srows:
                c_s = str(c_id or "")
                if not c_s or c_s == vacated_cid:
                    continue
                died_ord = _to_ord(died_on)
                if 0 < died_ord <= int(d_ord):
                    continue
                rlist = list(c_roles) if isinstance(c_roles, (list, tuple)) else []
                if cand_role in rlist:
                    promote_cid = c_s
                    break
            if promote_cid:
                break

    roll = ec.h01(f"succ|{iid}|{int(d_ord)}")
    if promote_cid:
        span = 14 + int(roll * 15)  # 14..28 days
        succ[iid] = {"due": int(d_ord) + span, "how": "promote", "cid": promote_cid}
        return
    cid = str(county_id or "") or next((str(ck) for ck, cv in (st.get("counties") or {}).items() if any(x is ind or str((x or {}).get("id") or "") == iid for x in (cv.get("industries") or ()))), "")
    if conn is not None and cid:
        from db import keeper_franchises as _kf
        if _kf.is_finite_county(conn, cid):
            face = _kf.econ_kind_to_face(kind, subcat); tier = _kf.tier_of(face)
            vres = _kf.on_keeper_vacated(conn, struct_id, face, vacated_cid, int(d_ord)) if struct_id else {}
            if tier == 1: succ[iid] = {"due": int(d_ord) + 28 + int(roll * 29), "how": "franchise", "cid": str((vres or {}).get("candidate_cid") or "")}
            elif tier == 3: succ[iid] = {"due": int(d_ord) + 28 + int(roll * 29), "how": "vacant", "cid": ""}
            elif cand := _kf.select_living_candidate(conn, cid, struct_id, face, master_role or "Keeper", dead_cid=vacated_cid, day_ord=int(d_ord)):
                succ[iid] = {"due": int(d_ord) + 14 + int(roll * 15), "how": "local", "cid": str(cand["cid"])}
            else: succ[iid] = {"due": int(d_ord) + 28 + int(roll * 29), "how": "vacant", "cid": ""}
            return
    span = 28 + int(roll * 29)  # 28..56 days (unvisited distant NPC counties only)
    succ[iid] = {"due": int(d_ord) + span, "how": "newcomer", "cid": ""}


def roll_call_day(conn, st, d_ord, status=None):
    """Advance daily work tally (`ind['worked']`) for all counties' industries on `d_ord`.
    Idempotent on `st['last_day']`.
    """
    if not isinstance(st, dict):
        return
    d_ord = int(d_ord)
    if d_ord <= int(st.get("last_day") or 0):
        return
    st["last_day"] = d_ord

    if status is None:
        status = read_master_status(conn, st)

    _fill_due_successions(conn, st, d_ord, status)

    is_sunday = datetime.date.fromordinal(d_ord).weekday() == 6
    counties = st.get("counties") or {}

    for cid in sorted(counties):
        cty = counties[cid]
        for ind in cty.get("industries") or []:
            if int(ind.get("vacant_since") or 0) > 0:
                continue
            if int(ind.get("level") or 0) <= 0:
                continue    # an unbuilt site has no crew, no vacancy and no succession (scarcity v2.4)

            mcid = str(ind.get("master_cid") or "")
            info = (status or {}).get(mcid) if mcid else None
            if mcid and info is not None:
                died_ord = int(info.get("died_ord") or 0)
                dead_now = bool(info.get("is_dead")) and (died_ord <= 0 or died_ord <= d_ord)
                outlawed_now = bool(info.get("outlawed"))
                struct_id = str(ind.get("structure_id") or "")
                home_id = str(info.get("home_id") or "")
                workplace_id = str(info.get("workplace_id") or "")
                banished_now = _master_banished(struct_id, home_id, workplace_id)
                if dead_now or outlawed_now or banished_now:
                    ind["vacant_since"] = d_ord
                    _schedule_succession(conn, st, ind, d_ord, vacated_cid=mcid, county_id=cid)
                    continue

            if is_sunday:
                continue

            iid = str(ind.get("id") or "")
            if ec.h01(f"crew|{iid}|{d_ord}") < 0.04:
                continue

            if mcid and info is not None:
                if (
                    int(info.get("sick_until_day") or 0) > d_ord
                    or int(info.get("gaoled_until_day") or 0) > d_ord
                    or bool(info.get("travelling"))
                ):
                    continue

            ind["worked"] = int(ind.get("worked") or 0) + 1


# ---------------------------------------------------------------------------
# 3. Weekly step: harvest, production, consumption, rot, prices & food bands
# ---------------------------------------------------------------------------

def _county_meta(conn):
    """Cached {county_id: (name, is_player_held)} on conn."""
    if conn is None:
        return {}
    cached = conn.__dict__.get("_sov_econ_county_meta")
    if cached is not None:
        return cached
    meta = {}
    try:
        rows = _rows(
            conn,
            "MATCH (l:LocationNode {type: 'County'}) "
            "OPTIONAL MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(l) "
            "WHERE 'Player' IN p.roles "
            "RETURN l.id, l.name, count(p) ORDER BY l.id",
        )
        for lid, lname, pcnt in rows:
            meta[str(lid)] = (str(lname or lid), int(pcnt or 0) > 0)
        conn.__dict__["_sov_econ_county_meta"] = meta
    except Exception:
        pass
    return meta


def _band_tiding(cname, new_band):
    if new_band == ec.BAND_FAMINE:
        return f"Famine grips {cname}; the granaries stand bare."
    if new_band == ec.BAND_DEARTH:
        return f"Dearth has come to {cname}; grain grows scarce and dear."
    if new_band == ec.BAND_LEAN:
        return f"Stores run lean in {cname} before the harvest."
    if new_band == ec.BAND_PLENTY:
        return f"Plenty fills the barns and markets of {cname}."
    return f"The larder of {cname} is steadied."


def _built_work_counts(conn, charters=None):
    """{county_id: built works} from the county blobs' works.built - one read a week. The
    county pays stone and timber upkeep in kind for each (scarcity v2.2b). Given a set in `charters`,
    it also collects the counties that have built the market charter (v2.19 G: a chartered market
    takes bigger dues), so the week step learns them from this same read."""
    out = {}
    if conn is None:
        return out
    try:
        for cid, raw in _rows(
            conn,
            "MATCH (l:LocationNode {type: 'County'}) RETURN l.id, l.blob ORDER BY l.id",
        ):
            if not raw or '"built"' not in raw:
                continue
            works = _jload(raw).get("works")
            built = works.get("built") if isinstance(works, dict) else None
            if isinstance(built, dict) and built:
                out[str(cid)] = len(built)
                if charters is not None and built.get("market_charter"):
                    charters.add(str(cid))
    except Exception:
        pass
    return out


def _recipe_runs(stock, ins, want):
    """How many units of a recipe the store can feed, up to `want`."""
    runs = float(want)
    for g, q in ins.items():
        runs = min(runs, float(stock.get(g) or 0.0) / float(q))
    return max(0.0, runs)


def _store_price(c, g):
    """The store's price of one unit of `g` in county record `c`, in pence (fractional): the
    catalog base x the county's stored price multiplier. Cheap - no target recompute."""
    return float(ec.good_base_d(g)) * float((c.get("price") or {}).get(g, 1.0) or 1.0)


def _folk_acc(c):
    """The county's running tally of the month's folk accounts (scarcity v2.15 B), settled and
    zeroed by settle_folk_month: `va` workshop value added, `food` the town's board eaten,
    `nf` the household goods drawn - all pence at store prices."""
    acc = c.get("folk_acc")
    if not isinstance(acc, dict):
        acc = {}
        c["folk_acc"] = acc
    for k in ("va", "food", "nf"):
        acc.setdefault(k, 0.0)
    return acc


def _apply_recipe(st, cid, ins, outs, runs, made, used):
    c = st["counties"][cid]
    va = 0.0            # the works' VALUE ADDED this run: outputs less the inputs it ate (v2.15 B)
    # A content county's workshops turn out more (v2.19 P3 item 4): the wants modifier `render_mod`
    # (+5% / +10%, read a month behind) no longer pays a wage, it raises what the craftsmen MAKE; the
    # extra wares are the folk's to sell, so the lord's market dues rise with them. Goods, not coin.
    out_mult = 1.0 + max(0.0, float(c.get("render_mod") or 0.0))
    for g, q in sorted(ins.items()):
        got = econ.take(st, cid, g, round(runs * float(q), 2))
        used[g] = round(used[g] + got, 2)
        va -= got * _store_price(c, g)
    for g, q in sorted(outs.items()):
        amt = round(runs * float(q) * out_mult, 2)
        econ.give(st, cid, g, amt)
        made[g] = round(made[g] + amt, 2)
        va += amt * _store_price(c, g)
    acc = _folk_acc(c)
    acc["va"] = round(acc["va"] + va, 2)


_FOOD_PROCESSING_KINDS = ("mill", "bakery", "brewery", "salter")


def _run_recipes(st, cid, ind, kind, cap_units, made, used, d_ord=None):
    """Run a works' catalog recipes ((inputs, outputs) per unit of capacity)
    only as far as the county store holds the inputs - the TF rule: break a
    link and the chain stops. One recipe runs in one go. A works with several
    (the smith: ore+charcoal -> iron, iron+timber -> tools, iron+charcoal ->
    arms) spends its capacity in ~20 chunks, each on the runnable recipe whose
    output fetches the best price here against its base, damped by what it has
    already made this week so one good does not take it all."""
    stock = st["counties"][cid]["stock"]
    recipes = list(ec.INDUSTRIES[kind]["recipes"])
    want_units = float(cap_units)
    ceil_of = {}
    if kind in _FOOD_PROCESSING_KINDS and len(recipes) == 1:
        # The food crafts keep their stop at the plain target (1.0x, not the ceiling): their
        # bread and ale rot and their flour eats the people's own grain, so a 30-unit floor
        # would grind the county's grain into spoiling stock (commodities RD1).
        _ins0, outs0 = recipes[0]
        for out_good, out_q in sorted(outs0.items()):
            tgt = float(econ.target_of(st, cid, out_good))
            cur = float(stock.get(out_good) or 0.0)
            room = max(0.0, (tgt - cur) / float(out_q))
            want_units = min(want_units, room)
    else:
        # Every other industry stops at the production ceiling of each good it makes
        # (scarcity v2.2a): max(1.5 x target, 30 units) + the county's own wants.
        for _ins, _outs in recipes:
            for out_good in _outs:
                if out_good not in ceil_of:
                    ceil_of[out_good] = float(econ.prod_ceiling(st, cid, out_good))
        if len(recipes) == 1:
            _ins0, outs0 = recipes[0]
            for out_good, out_q in sorted(outs0.items()):
                cur = float(stock.get(out_good) or 0.0)
                room = max(0.0, (ceil_of[out_good] - cur) / float(out_q))
                want_units = min(want_units, room)
    lacks = []
    for ins, _outs in recipes:
        for g, q in sorted(ins.items()):
            if float(stock.get(g) or 0.0) + 1e-9 < want_units * float(q) and g not in lacks:
                lacks.append(g)
    # A many-recipe works lacks an input only when no recipe can run at all.
    if len(recipes) > 1 and any(_recipe_runs(stock, i, 1.0) >= 1.0 for i, _o in recipes):
        lacks = []
    ind["lacks"] = lacks
    if len(recipes) == 1:
        ins, outs = recipes[0]
        runs = round(_recipe_runs(stock, ins, want_units), 2)
        if kind in _FOOD_PROCESSING_KINDS and runs > 0.0:
            for out_good, out_q in sorted(outs.items()):
                tgt = float(econ.target_of(st, cid, out_good))
                cur = float(stock.get(out_good) or 0.0)
                if cur + round(runs * float(out_q), 2) > tgt + 1e-9:
                    runs = round(max(0.0, runs - 0.01), 2)
        if kind == "bakery" and runs > 0.0 and econ.edict_active(st, cid, "assize", d_ord):
            runs = round(runs * ec.ASSIZE_BAKERY_MULT, 2)
        if runs > 0.0:
            ground_before = float(used.get("grain_sack") or 0.0)
            _apply_recipe(st, cid, ins, outs, runs, made, used)
            if kind == "mill" and d_ord is not None:
                # The grain this mill ground is the lord's MULTURE base (v2.19 G, banalité): the month's
                # tally rides the county record, struck at the render (castellans.strike_multure). A mill
                # that is idle, unmanned or short of grain never reaches here, so it grinds - and owes - nothing.
                econ.mill_ground(st["counties"][cid], datetime.date.fromordinal(int(d_ord)).strftime("%Y-%m"),
                                 float(used.get("grain_sack") or 0.0) - ground_before)
        return
    rem = round(cap_units, 2)
    chunk = max(1.0, round(cap_units / 20.0, 2))
    done = {}
    while rem > 1e-9:
        step = min(chunk, rem)
        runnable = [
            (i, o) for i, o in recipes
            if _recipe_runs(stock, i, step) >= step - 1e-9
            and all(float(stock.get(g) or 0.0) < ceil_of.get(g, float("inf")) for g in o)
        ]
        if not runnable:
            break

        def _score(r):
            g = sorted(r[1])[0]
            ratio = econ.price_d(st, cid, g) / float(max(1, ec.good_base_d(g)))
            return (round(ratio / (1.0 + done.get(g, 0.0) / max(1.0, cap_units)), 4), g)

        ins, outs = max(runnable, key=_score)
        _apply_recipe(st, cid, ins, outs, step, made, used)
        for g in outs:
            done[g] = done.get(g, 0.0) + step
        rem = round(rem - step, 2)


def _town_share(p):
    """The share of a county's people who buy their board: its craftsmen and traders (the
    manpower pools `crafts` and `trade`). From the manpower record when it has jobs, else the
    default target mix. 0..1."""
    jobs = p.get("jobs") if isinstance(p, dict) and isinstance(p.get("jobs"), dict) else None
    if not jobs:
        jobs = manpower.DEFAULT_TARGET
    total = sum(max(0, int(jobs.get(q, 0) or 0)) for q in manpower.POOLS)
    if total <= 0:
        return 0.0
    town = sum(max(0, int(jobs.get(q, 0) or 0)) for q in econ.TOWN_POOLS)
    return min(1.0, town / float(total))


def garden_land(conn, cid):
    """The county's land factor for gardens and forage (economy round 2, G): a forest or a river
    (or the sea) a little more, a mountain less, 1.0 with no terrain on record. Read once per
    connection (terrain never changes); the same county and settlement flags manpower's
    land_mult reads."""
    if conn is None:
        return 1.0
    cache = conn.__dict__.setdefault("_sov_garden_land", {})
    if cid in cache:
        return cache[cid]
    f = 1.0
    try:
        row = manpower._one(conn, "MATCH (c:LocationNode {id: $i}) RETURN c.blob", {"i": cid})
        flags = {}
        try:
            cb = json.loads(row[0]) if row and row[0] else {}
        except Exception:
            cb = {}
        flags.update({k: bool(v) for k, v in (cb if isinstance(cb, dict) else {}).items()
                      if k in ("has_river", "has_sea", "has_mountain", "has_forest") and v})
        for (sb,) in manpower._rows(
                conn, "MATCH (c:LocationNode {id: $i})-[:CONTAINS]->(s:LocationNode) "
                      "WHERE s.type IN ['Settlement','Village'] RETURN s.blob ORDER BY s.id", {"i": cid}):
            try:
                sbd = json.loads(sb) if sb else {}
            except Exception:
                sbd = {}
            for k in ("has_river", "has_sea", "has_mountain", "has_forest"):
                if isinstance(sbd, dict) and sbd.get(k):
                    flags[k] = True
        if flags.get("has_forest"):
            f += GARDEN_FOREST
        if flags.get("has_river") or flags.get("has_sea"):
            f += GARDEN_WATER
        if flags.get("has_mountain"):
            f -= GARDEN_MOUNTAIN
    except Exception:
        f = 1.0
    cache[cid] = f
    return f


GARDEN_FOREST, GARDEN_WATER, GARDEN_MOUNTAIN = 0.10, 0.10, 0.20
RAVAGE_HARVEST_MULT = 0.72    # harvest yield cut when ravaged during growing/harvest season
RAVAGE_HARVEST_WEEKS = 16     # weeks before/at harvest where ravaged_week cuts yield
RAVAGE_SOW_MULT = 0.80        # 20% of newly sown seed lost when ravaged during sowing
RAVAGE_SOW_WEEKS = 6


def worked_land(w, A):
    """Land actually worked by `w` field hands on `A` arable holdings, including vacant
    holdings each hand stretches to work up to HOLDING_STRETCH (F3/F4)."""
    w = max(0.0, float(w or 0.0))
    a = max(0.0, float(A or 0.0))
    return min(a, w * ec.HOLDING_STRETCH)


def _sow_loan(st, cid, c, half, shortfall, d, conn=None, fin_state=None, county_info=None):
    """F2: when a county cannot sow its half, the lord lends the shortfall in grain from the
    barn that `strike_kind` fills for this county straight into the ground (`sown`)."""
    from db import castellans
    return float(
        castellans.sow_loan(
            conn, st, cid, c, half, shortfall, d,
            fin_state=fin_state, county_info=county_info,
        ) or 0.0
    )


def _sow(st, cid, c, half, d, conn=None, fin_state=None, county_info=None):
    """Sow one half ('winter' on/after 1 Nov, 'spring' on/after 1 Apr) of the county's seed
    corn, moving unsown c['seed'] into c['sown'] (in the ground, safe from famine)."""
    seed_want = max(0.0, float(c.get("seed_want") or 0.0))
    seed_u = max(0.0, float(c.get("seed") or 0.0))
    sown_u = max(0.0, float(c.get("sown") or 0.0))
    winter_want = round(0.5 * seed_want, 2)
    if half == "winter":
        want_u = winter_want
    else:
        want_u = round(max(0.0, seed_want - winter_want), 2)
    take_u = round(min(seed_u, want_u), 2)
    if take_u > 0.0:
        c["seed"] = round(max(0.0, seed_u - take_u), 2)
        sown_u = round(sown_u + take_u, 2)
    c["sown"] = sown_u
    shortfall = round(max(0.0, want_u - take_u), 2)
    if shortfall > 0.0:
        lent = float(_sow_loan(st, cid, c, half, shortfall, d, conn, fin_state, county_info) or 0.0)
        if lent > 0.0:
            c["sown"] = round(float(c.get("sown") or 0.0) + lent, 2)


def _backfill_seed(c, w_land, d):
    """Backfill `seed_want` and `sown` on a county from an older world (F1, R1)."""
    full_want = round(float(w_land) * ec.HARVEST_SACKS_PER_WORKER * ec.SEED_SHARE, 2)
    no_want = "seed_want" not in c or float(c.get("seed_want") or 0.0) <= 0.0
    if no_want:
        c["seed_want"] = full_want
        if "seed" not in c and "sown" not in c:
            c["seed"] = full_want
    if "sown" not in c or (no_want and float(c.get("sown") or 0.0) <= 0.0):
        sw = float(c.get("seed_want") or 0.0)
        has_seed = "seed" in c and float(c.get("seed") or 0.0) > 0.0
        seed_hold = float(c.get("seed") or 0.0) if has_seed else sw
        if d.month in (11, 12, 1, 2, 3):
            sown_init = round(0.5 * sw, 2)
            c["sown"] = sown_init
            c["seed"] = round(max(0.0, seed_hold - sown_init), 2)
            c["sow_winter_year"] = int(d.year if d.month >= 11 else d.year - 1)
        elif d.month in (4, 5, 6, 7, 8):
            c["sown"] = round(seed_hold, 2)
            c["seed"] = 0.0
            c["sow_winter_year"] = int(d.year - 1)
            c["sow_spring_year"] = int(d.year)
        elif int(c.get("harvest_year") or 0) < d.year:
            # Never let a September harvest see sown = 0 on a world that simply predates
            # this change or had no seed_want (R1).
            c["sown"] = round(seed_hold, 2)
            c["seed"] = 0.0
        else:
            c["sown"] = 0.0
            if "seed" not in c:
                c["seed"] = round(sw, 2)


def week_step(conn, st, people, d_ord, d=None, fin_state=None, county_info=None):
    """Weekly economy pass across all counties:
    September harvest turn -> industry production -> food & non-food consumption
    -> rot -> price & food_band update -> flow recording.
    """
    if not isinstance(st, dict):
        return {"tidings": [], "bands": {}}
    d_ord = int(d_ord)
    if d is None:
        d = datetime.date.fromordinal(d_ord)
    wk = d_ord // 7
    last_wk = st.get("last_week")
    if (int(last_wk) if last_wk is not None else -1) >= wk:
        return {
            "tidings": [],
            "bands": {cid: c.get("band", ec.BAND_ENOUGH) for cid, c in sorted((st.get("counties") or {}).items())},
        }
    st["last_week"] = wk

    if isinstance(people, dict) and "counties" in people and isinstance(people["counties"], dict):
        people_map = people["counties"]
    elif isinstance(people, dict):
        people_map = people
    else:
        people_map = {}

    from db import finance_engine as _fe

    tidings = []
    counties = st.get("counties") or {}
    charter_set = set()
    works_map = _built_work_counts(conn, charter_set)
    if county_info is None and counties:
        _w_yr = int(d.year if d.month >= 11 else d.year - 1)
        if any(
            isinstance(_c, dict) and (
                "sown" not in _c or "seed_want" not in _c
                or (d.month in (11, 12, 1, 2, 3) and int(_c.get("sow_winter_year") or 0) < _w_yr)
                or (4 <= d.month < 9 and int(_c.get("sow_spring_year") or 0) < int(d.year))
                or (d.month >= 9 and int(_c.get("harvest_year") or 0) < int(d.year) and bool(_c.get("seed_loan")))
            )
            for _c in counties.values()
        ):
            from db import castellans as _cs_info
            county_info = _cs_info.county_seed_info(conn, fin_state=fin_state, econ=st)

    for cid in sorted(counties):
        c = counties[cid]
        stock = c.setdefault("stock", {g: 0.0 for g in ec.GOODS})
        industries = c.get("industries") or []
        c.setdefault("econ_first", d_ord)       # the grace for the staples' unrest counts from here
        # The first week of a new month closes the folk's accounts for the one just ended
        # (scarcity v2.15 B), BEFORE this week adds to the tally: the week step runs outside the
        # month's transaction, so the title's chest can move here (the month step's cannot).
        acc = _folk_acc(c)
        wk_month = d.strftime("%Y-%m")
        if acc.get("mk") and acc["mk"] != wk_month:
            ctid = ""
            if conn is not None:
                ctid = (_county_titles_map(conn).get(cid) or manpower.title_of_county(conn, cid) or "")
            settle_folk_month(conn, st, cid, ctid, acc["mk"], d_ord)
        acc["mk"] = wk_month
        if conn is not None:
            works_n = int(works_map.get(cid, 0))
            if works_n or "works_n" in c:
                c["works_n"] = works_n
            # a chartered market takes bigger dues (v2.19 G): merchant_travel.charter_mult reads this flag
            if cid in charter_set:
                c["charter"] = 1
            else:
                c.pop("charter", None)
        else:
            works_n = int(c.get("works_n") or 0)

        p = people_map.get(cid)
        cached_tuple = econ._PEOPLE_CACHE.get(cid)
        if isinstance(p, dict):
            raw_tot = p.get("total")
            heads_total = max(0, int(raw_tot) if raw_tot is not None else 760)
            # F5/S2: everything below that multiplies people by need reads the mouths - adults
            # plus 0.6 per child - so a county with children eats, bands and rots by one figure.
            people_total = (manpower.effective_mouths(p) if raw_tot is not None else heads_total)
            jobs = p.get("jobs") if isinstance(p.get("jobs"), dict) else {}
            raw_fields = jobs.get("fields")
            fields_workers = max(0, int(raw_fields) if raw_fields is not None else int(round(people_total * 0.60)))
            # F5: the field families' children of 7 to 13 glean, weed and herd - half a hand each,
            # in the county's own share of adults in the fields (a fishing county's children help
            # with the fish). The mouths came with the children; so do these hands.
            cohorts = p.get("cohorts")
            adults = manpower.adults_of(p)
            if isinstance(cohorts, list) and adults > 0 and raw_fields is not None:
                older = sum(int(x or 0) for x in cohorts[manpower.CHILD_HAND_FROM:])
                fields_workers += int(round(manpower.CHILD_FIELD_HAND * older
                                            * min(1.0, fields_workers / adults)))
            raw_arms = jobs.get("arms")
            arms_pool = max(0, int(raw_arms) if raw_arms is not None else int(round(people_total * 0.10)))
        elif cached_tuple is not None:
            people_total = max(0, int(cached_tuple[0]) if cached_tuple[0] is not None else 760)
            heads_total = people_total
            fields_workers = max(0, int(round(people_total * 0.60)))
            arms_pool = max(0, int(cached_tuple[1]) if cached_tuple[1] is not None else int(round(people_total * 0.10)))
        else:
            people_total = 760
            heads_total = people_total
            fields_workers = int(round(people_total * 0.60))
            arms_pool = int(round(people_total * 0.10))

        if c.get("has_sea") is not None:
            has_sea = bool(c.get("has_sea"))
        elif cached_tuple is not None:
            has_sea = bool(cached_tuple[2])
        else:
            has_sea = any(isinstance(i, dict) and i.get("kind") == "saltern" for i in industries)
        econ._PEOPLE_CACHE[cid] = (people_total, arms_pool, has_sea)
        # the head count the folk's purse reckons by (econ.folk_people): kept in the econ state so a
        # day-by-day month and a jump read the same reserve and the same means (v2.19 item 5)
        c["folk_people"] = int(heads_total)      # heads, not mouths: the purse is per head

        made = {g: 0.0 for g in ec.GOODS}
        used = {g: 0.0 for g in ec.GOODS}

        harvest_due = d.month >= 9 and int(c.get("harvest_year") or 0) < d.year
        need_backfill = "sown" not in c or "seed_want" not in c
        if harvest_due or need_backfill:
            if isinstance(p, dict):
                arable = manpower.ensure_arable(conn, p, cid)
            else:
                arable = manpower.arable_for(people_total)
            w_land = worked_land(fields_workers, arable)
            if need_backfill:
                _backfill_seed(c, w_land, d)

        # 1. September turn (harvest)
        if harvest_due:
            tools_need = round(float(fields_workers) / ec.HARVEST_TOOLS_DIVISOR, 2)
            if tools_need > 0.0 and float(stock.get("tools_crate") or 0.0) >= tools_need:
                taken_tools = econ.take(st, cid, "tools_crate", tools_need)
                used["tools_crate"] = round(used["tools_crate"] + taken_tools, 2)
                tools_mult = ec.HARVEST_TOOLS_MULT
            else:
                tools_mult = 1.0
            try:
                h_mult = float(_fe.harvest_mult(cid, d, xy=c.get("xy")))
            except TypeError:
                h_mult = float(_fe.harvest_mult(cid, d))
            # Survivors take up vacant holdings up to HOLDING_STRETCH at STRETCH_YIELD (F3);
            # hands above the county's arable yield a quarter (scarcity v2.1, F01).
            w_f = float(fields_workers)
            a_f = float(arable)
            eff_fields = (
                min(w_f, a_f)
                + ec.STRETCH_YIELD * min(max(0.0, a_f - w_f), (ec.HOLDING_STRETCH - 1.0) * w_f)
                + 0.25 * max(0.0, w_f - a_f)
            )
            # Harvest scales with the seed actually SOWN in Nov/Apr against what the land wanted (F1, R1).
            seed_want = float(c.get("seed_want") or 0.0)
            if seed_want > 0.0:
                seed_mult = ec.SEED_FLOOR + (1.0 - ec.SEED_FLOOR) * min(
                    1.0, float(c.get("sown") or 0.0) / seed_want)
            else:
                seed_mult = 1.0
            rw = int(c.get("ravaged_week") or 0)
            ravage_mult = (RAVAGE_HARVEST_MULT
                           if (rw > 0 and 0 <= wk - rw <= RAVAGE_HARVEST_WEEKS) else 1.0)
            grain_lump = round(
                eff_fields * ec.HARVEST_SACKS_PER_WORKER * h_mult * tools_mult * seed_mult * ravage_mult,
                2,
            )
            c["sown"] = 0.0
            if c.get("seed_loan"):
                from db import castellans as _cs_loan
                repaid_u = _cs_loan.repay_seed_loan(
                    conn, st, cid, c, grain_lump, d,
                    fin_state=fin_state, county_info=county_info)
            else:
                repaid_u = 0.0
            rem_lump = round(max(0.0, grain_lump - repaid_u), 2)
            new_seed_want = round(w_land * ec.HARVEST_SACKS_PER_WORKER * ec.SEED_SHARE, 2)
            c["seed_want"] = new_seed_want
            if grain_lump > 0.0:
                # SEED_SHARE of the lump after loan repayment (capped at what the worked land
                # wants) is set aside as unsown seed corn, out of the eating stock (R1, R2).
                seed_set = min(new_seed_want, round(rem_lump * ec.SEED_SHARE, 2))
                econ.give(st, cid, "grain_sack", round(rem_lump - seed_set, 2))
                made["grain_sack"] = round(made["grain_sack"] + grain_lump, 2)
                c["seed"] = seed_set
            else:
                c["seed"] = 0.0
            c["harvest_year"] = int(d.year)

        # 1b. Sowing turns: winter corn on/after 1 Nov, spring corn on/after 1 Apr (F1).
        rw_sow = int(c.get("ravaged_week") or 0)
        sowed_half = ""
        sown_before = float(c.get("sown") or 0.0)
        if d.month in (11, 12, 1, 2, 3):
            winter_yr = int(d.year if d.month >= 11 else d.year - 1)
            if int(c.get("sow_winter_year") or 0) < winter_yr:
                _sow(st, cid, c, "winter", d, conn, fin_state, county_info)
                c["sow_winter_year"] = winter_yr
                sowed_half = f"w{winter_yr}"
        elif 4 <= d.month < 9:
            if int(c.get("sow_spring_year") or 0) < int(d.year):
                _sow(st, cid, c, "spring", d, conn, fin_state, county_info)
                c["sow_spring_year"] = int(d.year)
                sowed_half = f"s{d.year}"
        if sowed_half and rw_sow > 0 and 0 <= wk - rw_sow <= RAVAGE_SOW_WEEKS:
            newly = max(0.0, float(c.get("sown") or 0.0) - sown_before)
            if newly > 0.0 and c.get("sow_ravaged_half") != sowed_half:
                c["sown"] = round(sown_before + newly * RAVAGE_SOW_MULT, 2)
                c["sow_ravaged_half"] = sowed_half
        elif d.month in (11, 4) and rw_sow > 0 and rw_sow == wk:
            cur_half = f"w{d.year}" if d.month == 11 else f"s{d.year}"
            cur_sown = float(c.get("sown") or 0.0)
            if cur_sown > 0.0 and c.get("sow_ravaged_half") != cur_half:
                half_u = min(cur_sown, 0.5 * float(c.get("seed_want") or cur_sown))
                c["sown"] = round(max(0.0, cur_sown - half_u * (1.0 - RAVAGE_SOW_MULT)), 2)
                c["sow_ravaged_half"] = cur_half

        # 2. Production: raw -> processed -> finished
        ordered_inds = sorted(
            industries,
            key=lambda ind: (_IND_RANK.get(ind.get("kind"), 99), str(ind.get("id") or "")),
        )
        for ind in ordered_inds:
            kind = str(ind.get("kind") or "")
            if kind not in ec.INDUSTRIES:
                ind["worked"] = 0
                continue
            level = max(0, int(ind.get("level") or 0))
            worked = min(6, max(0, int(ind.get("worked") or 0)))
            vacant = int(ind.get("vacant_since") or 0) > 0
            ind["idle_days"] = 6 if vacant else (6 - worked)
            ind["worked"] = 0
            if level <= 0 or worked <= 0 or vacant:
                ind["lacks"] = []
                continue

            base_cap = ec.industry_cap(kind, has_sea=has_sea)
            if kind == "mine":
                # iron and copper x (1 + richness); silver, gold, gems 1 ore a level (scarcity v2.4, F06)
                base_cap = base_cap * ec.mine_yield_mult(ind)
            cap_units = float(level * base_cap) * (float(worked) / 6.0)
            if cap_units <= 0.0:
                ind["lacks"] = []
                continue

            # In dearth or famine the brewers do not turn bread-grain into ale.
            if kind == "brewery" and c.get("band") in (ec.BAND_DEARTH, ec.BAND_FAMINE):
                ind["lacks"] = []
                continue

            _run_recipes(st, cid, ind, kind, cap_units, made, used, d_ord=d_ord)

        # 3. Consumption: food first (in EAT_ORDER), then non-food household demand
        # Economy round 2 (G, R8): the gardens and the wild forage meet a share of THIS week's need
        # before anyone touches the barn - scaled by the heads, so a famine county still gardens
        # on what folk are left. Same factor as ec.food_band, so the band and the board agree. It
        # sits before the famine seed-eating check below: a summer county with a small pot is not
        # driven to eat its seed corn for food the hedgerows are already giving.
        garden_f = garden_land(conn, cid)
        need_pd = 0.0 if (people_total <= 0 or econ.is_town_besieged(st, cid)) else (
            float(people_total) * ec.WEEKLY_NEED_PER_PERSON
            * (1.0 - ec.garden_share(d.month, garden_f)))
        comfort_have = {}       # the comforts on the shelf before the folk eat (scarcity v2.5)
        if need_pd > 0.0:
            # Seed corn is not eaten - unless the county is in famine and the store cannot
            # cover the week, then the seed goes into the pot (scarcity v2.1).
            seed_u = float(c.get("seed") or 0.0)
            if seed_u > 0.0 and c.get("band") == ec.BAND_FAMINE:
                short_pd = need_pd - float(ec.food_pd(stock))
                if short_pd > 0.0:
                    eat_seed = round(min(seed_u, math.ceil(short_pd / ec.good_food_pd("grain_sack") * 100.0) / 100.0), 2)
                    if eat_seed > 0.0:
                        c["seed"] = round(seed_u - eat_seed, 2)
                        econ.give(st, cid, "grain_sack", eat_seed)
            before_food = {g: float(stock.get(g) or 0.0) for g in ec.EAT_ORDER}
            comfort_have = {g: before_food.get(g, 0.0) for g in ec.COMFORT_GOODS}
            ec.eat_from_stock(stock, need_pd)
            food_val = 0.0
            for g in ec.EAT_ORDER:
                eaten_u = round(max(0.0, before_food[g] - float(stock.get(g) or 0.0)), 2)
                if eaten_u > 0.0:
                    used[g] = round(used[g] + eaten_u, 2)
                    food_val += eaten_u * _store_price(c, g)
            # The TOWN's share of that one draw is bought, not grown (scarcity v2.15 C): the
            # craftsmen and traders pay for it out of folk_d, at the store's price, when the
            # month is settled. The peasants' own grain is not paid for. No second draw.
            if food_val > 0.0:
                acc = _folk_acc(c)
                acc["food"] = round(acc["food"] + food_val * _town_share(p), 4)

        named_wants = econ.named_wants_of(c)
        # Prosperous commons buy more (v2.19 item 5): the folk's means above their reserve lift the
        # households' draw and the luxuries'; under the reserve the luxuries are not drawn at all.
        prosper = econ.prosperity(st, cid)
        nf_demand = ec.weekly_nonfood_demand(
            people_total, arms_pool=arms_pool, industries=industries,
            works_n=works_n, month=d.month, wants=named_wants, prosper=prosper)
        staple_met = {}
        lux_met = {}
        for g, want_u in sorted(nf_demand.items()):
            if want_u > 0.0:
                taken = econ.take(st, cid, g, want_u)
                if taken > 0.0:
                    used[g] = round(used[g] + taken, 2)
                    # What the folk drew from the shelf, at the shelf's price: the folk pay for it
                    # out of what they hold above their reserve at settlement (v2.15 B, 5).
                    acc = _folk_acc(c)
                    acc["nf"] = round(acc["nf"] + taken * _store_price(c, g), 2)
                if g in ec.STAPLE_GOODS:
                    staple_met[g] = taken + 1e-9 >= ec.STAPLE_MET_FRACTION * want_u
                elif g in named_wants:
                    lux_met[g] = taken + 1e-9 >= ec.STAPLE_MET_FRACTION * want_u
        if people_total > 0:
            # goods_met 0-4: a staple counts for the month when it was met in at least half
            # of the last four weeks (scarcity v2.2f); the month step reads it for unrest.
            hist = c.setdefault("gm_hist", {})
            met_n = 0
            for g in ec.STAPLE_GOODS:
                bits = ((int(hist.get(g, 0xF)) << 1) | (1 if staple_met.get(g) else 0)) & 0xF
                hist[g] = bits
                if bin(bits).count("1") * 2 >= ec.STAPLE_WINDOW_WEEKS:
                    met_n += 1
            c["goods_met"] = met_n
            # The comforts (ale, bread, salt fish) and the town's named luxury wants keep the same
            # four-week history, one bit a week; the month step turns it into prosperity. A comfort
            # is met for a week when the shelf held half the folk's share of it (scarcity v2.5).
            wh = c.setdefault("wm_hist", {})
            for g in ec.COMFORT_GOODS:
                dem_u = ec.comfort_week_demand(g, people_total, prosper)
                ok = dem_u > 0.0 and float(comfort_have.get(g, 0.0)) + 1e-9 >= ec.STAPLE_MET_FRACTION * dem_u
                wh[g] = ((int(wh.get(g, 0)) << 1) | (1 if ok else 0)) & 0xF
            for g in named_wants:
                wh[g] = ((int(wh.get(g, 0)) << 1) | (1 if lux_met.get(g) else 0)) & 0xF

        # 4. Rot on remaining perishable stocks
        granary_mult = ec.GRANARY_ROT_MULT if int(c.get("granary") or 0) > 0 else 1.0
        # R1/S1: the county's lord's steward (the weekly map finance_sweep writes: 0 = none = neutral)
        # keeps the stores dry; stacks with the granary. Takes effect the week after he is named.
        stw_rot = ec.rot_steward_mult((st.get("stw") or {}).get(cid, 0))
        for g in sorted(ec.GOODS):
            rot_rate = ec.good_rot(g)
            if rot_rate > 0.0:
                if ec.is_food(g):
                    rot_rate = rot_rate * granary_mult
                rot_rate = rot_rate * stw_rot
                cur_u = float(stock.get(g) or 0.0)
                if cur_u > 0.0:
                    rot_u = round(cur_u * rot_rate, 2)
                    if rot_u > 0.0:
                        taken = econ.take(st, cid, g, rot_u)
                        used[g] = round(used[g] + taken, 2)
        # Grain above 11 months of the county's need (18 with a granary) rots 5% a week of
        # the excess: a barn holds only so much (scarcity v2.1, F09).
        if people_total > 0:
            month_need_u = (float(people_total) * ec.WEEKLY_NEED_PER_PERSON * (52.0 / 12.0)
                            / float(ec.good_food_pd("grain_sack")))
            cap_u = month_need_u * (ec.STORE_CAP_MONTHS_GRANARY if int(c.get("granary") or 0) > 0
                                    else ec.STORE_CAP_MONTHS)
            grain_u = float(stock.get("grain_sack") or 0.0)
            if grain_u > cap_u:
                over_u = round((grain_u - cap_u) * ec.OVERFLOW_ROT, 2)
                if over_u > 0.0:
                    taken = econ.take(st, cid, "grain_sack", over_u)
                    used["grain_sack"] = round(used["grain_sack"] + taken, 2)

        # 5. Prices, food_band, and flow
        econ.reprice_county(st, cid)
        old_band = c.get("band") or ec.BAND_ENOUGH
        if people_total <= 0:
            new_band = ec.BAND_ENOUGH
            c["band"] = new_band
        else:
            new_band = ec.food_band(stock, people_total, d, garden_f)
        if new_band != old_band:
            c["band"] = new_band
            c["band_since"] = d_ord
            meta = _county_meta(conn)
            cname, is_player = meta.get(cid, (cid, False))
            if is_player:
                tidings.append(_band_tiding(cname, new_band))

        c["flow"] = {
            g: [round(made.get(g, 0.0), 1), round(used.get(g, 0.0), 1)]
            for g in sorted(ec.GOODS)
        }

    # Apply weekly rot to every barn as well
    barns = st.get("barns")
    if isinstance(barns, dict):
        fort_county = {}
        if conn is not None and barns:
            try:
                from db import econ_edicts   # lazy: no import cycle
                fort_county = {f: k for k, f in econ_edicts._county_forts_map(conn).items()}
            except Exception:
                fort_county = {}
        for fort_id in sorted(barns):
            b = barns.get(fort_id)
            if not isinstance(b, dict):
                continue
            # A castle barn rots like the county's granary when the fort's county has one.
            barn_granary = int((counties.get(fort_county.get(fort_id)) or {}).get("granary") or 0) > 0
            barn_stw = ec.rot_steward_mult((st.get("stw") or {}).get(fort_county.get(fort_id), 0))
            for g in sorted(ec.GOODS):
                rot_rate = ec.good_rot(g)
                if rot_rate > 0.0 and barn_granary and ec.is_food(g):
                    rot_rate = rot_rate * ec.GRANARY_ROT_MULT
                if rot_rate > 0.0:
                    # S1: the barn's holder's steward = the fort's county's lord's steward (the weekly map)
                    rot_rate = rot_rate * barn_stw
                if rot_rate > 0.0:
                    cur_u = float(b.get(g) or 0.0)
                    if cur_u > 0.0:
                        rot_u = round(cur_u * rot_rate, 2)
                        if rot_u > 0.0:
                            econ.barn_take(st, fort_id, g, rot_u)

    return {
        "tidings": tidings,
        "bands": {cid: c.get("band", ec.BAND_ENOUGH) for cid, c in sorted(counties.items())},
    }


# ---------------------------------------------------------------------------
# 3b. Wants and prosperity (scarcity v2.5): the three tiers a county's folk want
# ---------------------------------------------------------------------------

def _hist_met(bits):
    """A good counts as met for the month when it was met in at least half of the last four weeks."""
    return bin(int(bits) & 0xF).count("1") * 2 >= ec.STAPLE_WINDOW_WEEKS


def wants_status(c):
    """The tiers of want of county record `c`, read off its weekly histories (pure):
    needs (the four staples, goods_met), comforts (ale, bread, salt fish: met when
    COMFORTS_MET_MIN of the three are) and luxuries (the town's named wants). `all_met` = needs
    met (3 of 4 staples), the comforts met and EVERY named want met - and a county with no named
    want is never `all_met`: the full ladder is the town's. The Stores view, the month step and
    the Economy map all read this one function."""
    c = c if isinstance(c, dict) else {}
    gm = c.get("gm_hist") or {}
    wh = c.get("wm_hist") or {}
    needs = [{"good": g, "name": ec.good_name(g), "met": _hist_met(gm.get(g, 0xF))}
             for g in ec.STAPLE_GOODS]
    needs_met = sum(1 for it in needs if it["met"])
    comforts = [{"good": g, "name": ec.good_name(g), "met": _hist_met(wh.get(g, 0))}
                for g in ec.COMFORT_GOODS]
    comforts_met = sum(1 for it in comforts if it["met"]) >= ec.COMFORTS_MET_MIN
    inds = [i for i in (c.get("industries") or []) if isinstance(i, dict)]

    def _site(g):
        """Where the county itself could make the good: 'built' (a lodge or vineyard stands),
        'potential' (the land has the site, nothing is built) or '' (imported only, as spices)."""
        kind = ec.LUXURY_MAKERS.get(g)
        rows = [i for i in inds if i.get("kind") == kind] if kind else []
        if any(int(i.get("level") or 0) > 0 for i in rows):
            return "built"
        return "potential" if rows else ""

    lux = [{"good": g, "name": ec.good_name(g), "met": _hist_met(wh.get(g, 0)), "site": _site(g)}
           for g in econ.named_wants_of(c)]
    lux_met = sum(1 for it in lux if it["met"])
    all_met = bool(lux) and lux_met == len(lux) and comforts_met and needs_met >= 3
    return {
        "needs": {"met": needs_met, "of": len(needs), "items": needs},
        "comforts": {"met": comforts_met, "items": comforts},
        "luxuries": lux,
        "luxuries_met": lux_met,
        "all_met": all_met,
    }


def court_table_draw(st, county_id, table, heads, month, scale=1.0, purse_d=0, month_key="",
                     price_drawn=False, fort_id=""):
    """The court eats (scarcity v2.5 + F1 cellar/no-phantom): draws cellar goods from
    `barns[fort_id]` first, then (when unbesieged) real stock from `county_id` at live
    `econ.price_d` (up to COURT_STORE_SHARE of county stock). Never conjures missing
    luxuries at 1.5x base: any luxury short forfeits the lordly renown gain."""
    out = {"drew": {}, "bought": {}, "cost_d": 0, "forfeit": False, "drew_d": 0}
    spec = ec.COURT_TABLE_PER_HEAD.get(str(table))
    if not spec or not county_id or heads <= 0:
        return out
    c = econ.county(st, county_id)
    if month_key:
        if c.get("court_month") == month_key:
            return out
        c["court_month"] = month_key
    stock = c.get("stock") or {}
    siege_cut = econ.is_siege_cut(st, county_id)
    left = max(0, int(purse_d))
    drew_val = 0.0
    for g in sorted(spec):
        if g == "furs_bale" and int(month) not in ec.WINTER_MONTHS:
            continue
        want = round(float(heads) * float(scale) * float(spec[g]), 2)
        if want <= 0.0:
            continue
        got_barn = 0.0
        if fort_id and g in econ.CELLAR_GOODS:
            got_barn = econ.barn_take(st, fort_id, g, want)
        rem_want = round(max(0.0, want - got_barn), 2)
        got_store = 0.0
        if rem_want > 0.0 and not siege_cut:
            have = float(stock.get(g) or 0.0)
            take_q = min(rem_want, have * ec.COURT_STORE_SHARE)
            unit_d = float(econ.price_d(st, county_id, g)) if price_drawn else 0.0
            if unit_d > 0.0:
                take_q = min(take_q, math.floor(max(0.0, left) / unit_d * 100.0 + 1e-9) / 100.0)
            got_store = econ.take(st, county_id, g, round(take_q, 2))
            if got_store > 0.0 and unit_d > 0.0:
                drew_val += got_store * unit_d
                left = max(0, left - int(math.ceil(got_store * unit_d)))
        got = round(got_barn + got_store, 2)
        if got > 0.0:
            out["drew"][g] = got
        if round(want - got, 2) > 0.0 and ec.is_luxury(g):
            out["forfeit"] = True
    out["drew_d"] = int(math.ceil(drew_val - 1e-9)) if drew_val > 0.0 else 0
    return out


# ---------------------------------------------------------------------------
# 4. Monthly people & unrest effects
# ---------------------------------------------------------------------------

def _county_titles_map(conn):
    if conn is None:
        return {}
    cached = conn.__dict__.get("_sov_econ_county_titles")
    if cached is not None:
        return cached
    out = {}
    try:
        rows = _rows(
            conn,
            "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
            "WHERE t.tier = 'Count' RETURN l.id, t.id ORDER BY l.id, t.id",
        )
        for lid, tid in rows:
            out.setdefault(str(lid), str(tid))
        conn.__dict__["_sov_econ_county_titles"] = out
    except Exception:
        pass
    return out


def _wage_top(conn, tid):
    """The highest title (tier, then lowest id) held by the holder of title `tid`; '' when the
    title has no holder."""
    from db import finance_engine as _fe
    rows = _rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode {id: $t}) "
                       "MATCH (h)-[:HOLDS_TITLE]->(x:TitleNode) "
                       "RETURN x.id, x.tier ORDER BY x.id", {"t": tid})
    if not rows:
        return ""
    return min(rows, key=lambda r: (-_fe._TIER_ORDER.get(r[1], 0), r[0]))[0]


def settle_folk_month(conn, st, cid, tid, month_key, d_ord):
    """Close the month's folk accounts for county `cid` (scarcity v2.15 B and C), once per month
    (stamp `folk_mo`). The county's STOCK is its folk's (v2.19 B, the market belongs to its folk), so:
      1. VALUE ADDED  no coin: the month's workshop value added is the folk's own and reaches them
                when its wares SELL out of the stock (every sale pays the folk, the Count taking his
                market dues: merchant_travel.folk_sell / pay_origin, soul_spend.pay_market). The old
                FOLK_WAGE_SHARE wage out of the lord's chest is gone; `va_d` stays as a book metric;
      2. BOARD  (since 10-26 paid within the county's folk, nothing moves; see below) the town's share of the food the week_step draw already
                took from the store, at store prices;
      3. COMFORTS folk_d -> title: the MARKET DUES (merchant_travel.market_dues, the one rate) on the
                household goods the folk drew from their own stock this month - the goods are theirs,
                only the dues are owed - paid out of what they hold above their reserve
                (econ.folk_reserve: people x FOLK_D_PER_HEAD);
      4. CHURCH church_d -> folk_d: CHURCH_SPEND_SHARE of the parish purse, in alms, wax and
                fabric labour.
    The folk's view for the county payload is left on `c['folk_last']`. A county with no Count
    title, or no connection, only zeroes its tally: nothing changes hands. Returns folk_last."""
    from db import purse
    c = st["counties"][cid]
    if c.get("folk_mo") == month_key:
        return c.get("folk_last") or {}
    c["folk_mo"] = month_key
    acc = _folk_acc(c)
    # The workshops' value added is a book metric only (v2.19 B): the wares are the folk's and pay
    # them when they sell, so no lord's chest pays a wage on it (the wants modifier `render_mod` that
    # once raised that wage moves no coin now; a content county's folk earn by their own trade).
    va = max(0.0, float(acc["va"]))
    bill = int(round(float(acc["food"])))
    nf = int(round(float(acc["nf"])))
    acc["va"], acc["food"], acc["nf"] = 0.0, 0.0, 0.0
    last = {"month": month_key, "wage_d": 0, "va_d": int(va), "bill_d": bill, "board_d": 0, "short_d": 0,
            "nf_d": nf, "comforts_d": 0, "church_d": 0}
    if conn is not None and tid:
        k = f"folk|{cid}|{month_key}"
        # THE TOWN'S BREAD IS BOUGHT OF THE COUNTY'S OWN PEASANTS (2026-10-26, s10): since fix1 the commons pay
        # their lord the render; their board was ALSO paid to the Count title, as if the lord owned every bite
        # the county grew, and the town ran short every month (s10: board billed 307k a month against 123k of
        # wages; render median 912 -> 77; riots everywhere). The store's food is the county's harvest after
        # the render in kind (the barns are the lord's), so the craftsmen pay the villagers for it: coin moving
        # within folk_d, nothing to the title. The bill stays on the books (the comforts reserve, the payload);
        # poverty is now the render or tallage they cannot meet (finance_engine's _folk_take).
        last["board_d"] = bill
        last["short_d"] = 0
        # The household goods were drawn from the folk's OWN stock: only the lord's market dues on them
        # are owed (v2.19 B), out of what the folk hold above their small reserve (v2.19 item 5). The
        # plain rate: the week step holds no finance state, and reading the saved one here (for the
        # 'trade' focus) made a month played day by day differ from one jump (probe_finances G) - the
        # focus raises the dues on trade, which is struck where the finance state is held. A chartered
        # market's bigger dues (v2.19 G) ride the econ state itself (c['charter']), so they are read here.
        # The dues are owed on the whole draw (not on the draw cut to the spare): what the folk hold at
        # the turn of the month depends on whether the render was taken first, which differs between a
        # month played day by day and one jump - the dues, a tenth of the draw, must not.
        surplus = econ.folk_spare(st, cid)
        if nf > 0 and surplus > 0:
            from db import merchant_travel as _mt
            dues = min(_mt.market_dues(nf, _mt.charter_mult(st, cid)), surplus)
            last["comforts_d"] = purse.transfer(
                conn, (purse.FOLK, cid), (purse.TITLE, tid), dues, "folk_comforts",
                partial=True, key=f"{k}|comforts", day_ord=d_ord, econ_st=st)
        alms = int(int(c.get("church_d") or 0) * econ.CHURCH_SPEND_SHARE)
        last["church_d"] = purse.transfer(
            conn, (purse.CHURCH, cid), (purse.FOLK, cid), alms, "church_alms", partial=True,
            econ_st=st)
    last["folk_d"] = int(c.get("folk_d") or 0)
    c["folk_last"] = last
    return last


def poverty_unrest(last):
    """The monthly unrest the folk's unpaid board adds (scarcity v2.15 B, the poverty politics
    of 10-24): FOLK_POVERTY_UNREST by the share of the town's board they could not pay for.
    Pure and deterministic; 0 when the board was paid."""
    bill = int((last or {}).get("bill_d") or 0)
    short = int((last or {}).get("short_d") or 0)
    if bill <= 0 or short <= 0:
        return 0
    ratio = short / float(bill)
    for floor, add in econ.FOLK_POVERTY_UNREST:
        if ratio >= floor:
            return add
    return 0


def month_people(conn, st, mp_state, fin_state, d):
    """Apply monthly population growth/shrink/migration and unrest deltas by county food band.
    Idempotent on st['last_month'] ('YYYY-MM') and per-county p['econ_month'].
    """
    if not isinstance(st, dict) or not isinstance(mp_state, dict):
        return {"tidings": [], "migrated": {}, "shrunk": {}}
    month_key = d.strftime("%Y-%m") if hasattr(d, "strftime") else str(d)[:7]

    if not mp_state.get("counties") and conn is not None:
        manpower.ensure_all(conn, mp_state)

    mp_counties = mp_state.get("counties") or {}
    econ_counties = st.get("counties") or {}
    already_month = (st.get("last_month") or "") >= month_key
    if already_month and all(
        not isinstance(mp_counties.get(cid), dict)
        or (mp_counties[cid].get("econ_month") or "") >= month_key
        for cid in econ_counties
    ):
        return {"tidings": [], "migrated": {}, "shrunk": {}}
    st["last_month"] = month_key

    unrest = fin_state.setdefault("unrest", {}) if isinstance(fin_state, dict) else {}
    ctitle_map = _county_titles_map(conn)
    d_month_ord = d.toordinal() if hasattr(d, "toordinal") else 0
    year_n = int(getattr(d, "year", 0) or int(month_key[:4] or 0))
    tidings = []

    # Pass 1: settle each county's own drift and its births and deaths by food band (F5), and
    # note the hungry counties whose people may walk away.
    flight_from = []
    processed = []
    for cid in sorted(econ_counties):
        c = econ_counties[cid]
        p = mp_counties.get(cid)
        if isinstance(p, dict):
            if (p.get("econ_month") or "") >= month_key:
                continue
        elif already_month:
            continue

        raw_tot_c = p.get("total") if isinstance(p, dict) else None
        band = ec.BAND_ENOUGH if (raw_tot_c is not None and int(raw_tot_c) <= 0) else (c.get("band") or ec.BAND_ENOUGH)

        # The folk's last settled month (scarcity v2.15 B; week_step settles it): what they could
        # not pay for is poverty, and poverty is unrest. Counted once per settlement.
        folk = c.get("folk_last") or {}
        if folk.get("month") and folk.get("month") == c.get("folk_pov_done"):
            folk = {}
        elif folk.get("month"):
            c["folk_pov_done"] = folk["month"]

        # Unrest delta on the county's Count title: the food band, plus the household staples
        # (timber, salt, cloth, tools) met this month, after a 90-day grace from the county's
        # first economy week (scarcity v2.2f). The two measure different things: no double count.
        delta_u = _BAND_UNREST_DELTA.get(band, 0)
        wants_u = 0       # needs + comforts + luxuries together, clamped once below (never the food band)
        first_d = int(c.get("econ_first") or 0)
        if first_d > 0 and d_month_ord - first_d >= ec.GOODS_MET_GRACE_DAYS and "goods_met" in c:
            wants_u += int(ec.GOODS_MET_UNREST.get(max(0, min(4, int(c.get("goods_met") or 0))), 0))

        # Wants and prosperity (scarcity v2.5), the ONE place the comforts and the town's named
        # luxury wants move the people: the needs tier above is goods_met, the food band is
        # `band`, so each is counted once. Only boons - an unmet want costs nothing - and none
        # for a county in dearth or famine (the band already speaks for it).
        people_now = int(p.get("total") or 0) if isinstance(p, dict) else int(
            (econ._PEOPLE_CACHE.get(cid) or (0,))[0] or 0)
        had_prev = "lux_met_prev" in c
        w_added, _w_dropped = econ.roll_wants(st, cid, year_n, people_now)
        wst = wants_status(c)
        content = band not in (ec.BAND_DEARTH, ec.BAND_FAMINE)
        comforts_ok = bool(content and wst["comforts"]["met"])
        named_met = int(wst["luxuries_met"]) if content else 0
        if comforts_ok:
            wants_u += ec.WANT_UNREST_COMFORTS
        if named_met > 0:
            wants_u += ec.WANT_UNREST_NAMED
        # The ONE clamp on what the three tiers of want do to unrest in a month; an unmet luxury adds nothing.
        delta_u += max(ec.WANTS_UNREST_MIN, min(ec.WANTS_UNREST_MAX, wants_u))
        delta_u += poverty_unrest(folk)         # next to the wants term, outside its clamp (v2.15 B)
        c["render_mod"] = ec.render_mod_of(named_met, wst["all_met"], band)
        now_met = sorted(it["good"] for it in wst["luxuries"] if it["met"])
        if had_prev and conn is not None and (w_added or now_met != list(c.get("lux_met_prev") or [])):
            cname, is_player = _county_meta(conn).get(cid, (cid, False))
            if is_player:
                prev_met = set(c.get("lux_met_prev") or [])
                for g in w_added:
                    tidings.append(f"{cname} has taken a fancy to {ec.good_name(g)}; "
                                   "its townsfolk will pay dear for it.")
                for g in now_met:
                    if g not in prev_met:
                        tidings.append(f"{cname} has its {ec.good_name(g)}, and the townsfolk are content.")
                for g in sorted(prev_met - set(now_met)):
                    if g in econ.named_wants_of(c):
                        tidings.append(f"{cname} has run short of {ec.good_name(g)}.")
        c["lux_met_prev"] = now_met

        if delta_u != 0 and isinstance(fin_state, dict):
            tid = ctitle_map.get(cid) or (manpower.title_of_county(conn, cid) if conn is not None else None)
            if tid:
                unrest[tid] = max(0, min(100, int(unrest.get(tid) or 0) + delta_u))

        if not isinstance(p, dict):
            continue

        jobs = p.get("jobs")
        if not isinstance(jobs, dict):
            jobs = {}
            p["jobs"] = jobs
        target = p.get("target")
        if not isinstance(target, dict):
            target = dict(manpower.DEFAULT_TARGET)

        p["target"] = target
        for q in manpower.POOLS:
            jobs.setdefault(q, 0)

        # F5 demography: the year's births and deaths a twelfth at a time by the county's food
        # band (children are born into cohort 0 and work after 14 Januaries; hunger kills the
        # children first). This REPLACES the old band growth and the dearth/famine shrink.
        manpower.ensure_cohorts(p)
        if (p.get("last_month") or "") < month_key:
            # month_people called standalone without manpower.month_step first
            manpower._drift(p)
            p["last_month"] = month_key
        # B (R9): the unworked share of the arable, the same measure settlement uses below; 0 with no
        # arable on record (old record / unit probe), so such a county gets no bonus.
        _arable_b = manpower.ensure_arable(conn, p, cid) if conn is not None else int(p.get("arable_fields") or 0)
        vacancy_b = 0.0 if _arable_b <= 0 else max(0.0, 1.0 - float(jobs.get("fields", 0) or 0) / _arable_b)
        manpower.demography_month(p, band, month_key, comforts=comforts_ok, vacancy=vacancy_b)
        p["econ_month"] = month_key
        processed.append(cid)
        if band in manpower.FLIGHT_RATE:
            flight_from.append(cid)

    # Pass 2 and 3: people walk. Destinations are hop-1 neighbours in enough or plenty ONLY (never
    # a swap between hungry counties), and no more than their food surplus can take in without
    # slipping below "enough" (S5). Hungry counties send a trickle away; a fed county with
    # UNWORKED ARABLE draws adult settlers from crowded neighbours (S4) - good stewardship
    # refills an emptied county in a few game-years, as vacant holdings were re-let.
    hops_all = {}
    borders = {}
    if (flight_from or any(isinstance(c, dict) and c.get("band") in _FED_BANDS for c in econ_counties.values())) \
            and conn is not None:
        try:
            from db import merchant_travel  # lazy: only the hop table, no import cycle
            hops_all = (merchant_travel.hop_table(conn) or {}).get("hops") or {}
        except Exception:
            hops_all = {}
        borders = _county_borders(conn)

    def _hop1(cid):
        # The folk walk over the BORDER, not along a merchant road: the road hop table counts
        # market to market through every village and waypoint, so only 2 of 99 counties had a
        # county one hop away and flight/settle (F5) never found a neighbour (10-28 harness:
        # 368 of 371 hungry county-months had none). Bordering counties, plus a market one road
        # hop away (a county the border table misses).
        near = set(borders.get(cid) or ())
        near.update(nb for nb, dist in (hops_all.get(cid) or {}).items() if dist == 1)
        return [nb for nb in sorted(near)
                if nb != cid
                and isinstance(mp_counties.get(nb), dict)
                and isinstance(econ_counties.get(nb), dict)]

    def _fed(nb):
        return (econ_counties[nb].get("band") or ec.BAND_ENOUGH) in _FED_BANDS

    def _room(nb):
        """People the neighbour's barn can take on and still be 'enough' at harvest."""
        return _food_room(econ_counties[nb], mp_counties[nb], d)

    migrated_out = {}
    shrunk_out = {}
    for cid in sorted(flight_from):
        p_src = mp_counties.get(cid)
        if not isinstance(p_src, dict):
            continue
        band = econ_counties[cid].get("band") or ec.BAND_ENOUGH
        x = manpower.FLIGHT_RATE.get(band, 0.0) * int(p_src.get("total") or 0) \
            + float(p_src.get("flight_rem") or 0.0)
        want = int(math.floor(x + 1e-9))
        p_src["flight_rem"] = round(x - want, 6)
        if want <= 0:
            continue
        dests = [nb for nb in _hop1(cid) if _fed(nb) and _room(nb) > 0]
        if not dests:
            p_src["flight_rem"] = 0.0       # nowhere fed to walk to: they stay, and hunger takes its toll
            continue
        best = min(dests, key=lambda nb: (
            -_BAND_FEED_RANK.get(econ_counties[nb].get("band") or ec.BAND_ENOUGH, 3),
            -ec.food_pd(econ_counties[nb].get("stock") or {}), nb))
        moved = manpower.migrate(mp_state, cid, best, want, room=_room(best))
        if moved:
            migrated_out[cid] = moved
            shrunk_out[cid] = moved

    settled_out = {}
    for cid in sorted(processed):
        p_dst = mp_counties.get(cid)
        c_dst = econ_counties.get(cid)
        if not isinstance(p_dst, dict) or not isinstance(c_dst, dict) or not _fed(cid):
            continue
        arable = manpower.ensure_arable(conn, p_dst, cid) if conn is not None \
            else int(p_dst.get("arable_fields") or 0)
        unworked = arable - int((p_dst.get("jobs") or {}).get("fields", 0) or 0)
        if unworked <= 0:
            p_dst["settle_rem"] = 0.0
            continue
        x = manpower.SETTLE_RATE * unworked + float(p_dst.get("settle_rem") or 0.0)
        want = int(math.floor(x + 1e-9))
        p_dst["settle_rem"] = round(x - want, 6)
        if want <= 0:
            continue
        want = min(want, _room(cid))
        got = 0
        donors = []
        for nb in _hop1(cid):
            p_nb = mp_counties[nb]
            a_nb = manpower.ensure_arable(conn, p_nb, nb) if conn is not None \
                else int(p_nb.get("arable_fields") or 0)
            crowd = int((p_nb.get("jobs") or {}).get("fields", 0) or 0) - a_nb
            if crowd > 0:
                donors.append((-crowd, nb))
        for _neg, nb in sorted(donors):
            if got >= want:
                break
            a_nb = manpower.ensure_arable(conn, mp_counties[nb], nb) if conn is not None \
                else int(mp_counties[nb].get("arable_fields") or 0)
            crowd = int(mp_counties[nb]["jobs"].get("fields", 0) or 0) - a_nb
            got += manpower.settle(mp_state, nb, cid, min(want - got, crowd))
        if got:
            settled_out[cid] = got

    return {"tidings": tidings, "migrated": migrated_out, "shrunk": shrunk_out, "settled": settled_out}


# ---------------------------------------------------------------------------
# 5. View helper for finance_sweep.economy_view (t["stores"])
# ---------------------------------------------------------------------------

def _settlement_names(conn):
    if conn is None:
        return {}
    cached = conn.__dict__.get("_sov_econ_settlement_names")
    if cached is not None:
        return cached
    out = {}
    try:
        rows = _rows(
            conn,
            "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id, s.name ORDER BY s.id",
        )
        for sid, sname in rows:
            out[str(sid)] = str(sname or sid)
        conn.__dict__["_sov_econ_settlement_names"] = out
    except Exception:
        pass
    return out


def folk_view(c):
    """The county's common folk for the player's Stores view (scarcity v2.15 B, 6): the purses
    (`folk_d`, `church_d`), the last settled month (wage paid in, board bought, comforts, what
    they could not pay for) and this month so far. `short` is True when the last board went
    unpaid in part - the folk are poor. Pence are ints; the client formats them."""
    c = c if isinstance(c, dict) else {}
    last = c.get("folk_last") if isinstance(c.get("folk_last"), dict) else {}
    acc = c.get("folk_acc") if isinstance(c.get("folk_acc"), dict) else {}
    wage = int(last.get("wage_d") or 0)
    return {
        "folk_d": int(c.get("folk_d") or 0),
        "church_d": int(c.get("church_d") or 0),
        "month": str(last.get("month") or ""),
        "wage_d": wage,                                  # (v2.19 B: no wage now - 0; their wares pay them)
        "weekly_wage_d": int(round(wage / (52.0 / 12.0))),
        "va_d": int(last.get("va_d") or 0),              # the month's workshop value added (theirs; a metric)
        "food_bought_d": int(last.get("board_d") or 0),  # the town's board paid for
        "food_bill_d": int(last.get("bill_d") or 0),
        "short_d": int(last.get("short_d") or 0),        # board they could not pay for
        "comforts_d": int(last.get("comforts_d") or 0),  # the market dues on their household goods
        "short": int(last.get("short_d") or 0) > 0,
        "month_food_d": int(round(float(acc.get("food") or 0.0))),    # this month so far
        "month_va_d": int(round(max(0.0, float(acc.get("va") or 0.0)))),
    }


def stores_view_for_counties(conn, st, county_ids, d=None):
    """Build the `t['stores']` list for a held title's counties in `economy_view`."""
    if not isinstance(st, dict) or not county_ids:
        return []
    if d is None:
        _, d = econ.world_date(conn)
    meta = _county_meta(conn)
    snames = _settlement_names(conn)
    w_to_harvest = round(ec.weeks_to_harvest(d), 1)
    counties = st.get("counties") or {}
    out = []

    for cid in county_ids:
        c = counties.get(cid)
        if not isinstance(c, dict):
            continue
        cname = meta.get(cid, (cid, False))[0]
        stock = c.get("stock") or {}
        flow = c.get("flow") or {}
        cached_p = econ._PEOPLE_CACHE.get(cid)
        people_total = max(0, int(cached_p[0]) if (cached_p is not None and cached_p[0] is not None) else 760)
        need_wk = 0.0 if people_total <= 0 else float(people_total) * ec.WEEKLY_NEED_PER_PERSON
        # Economy round 2: the weeks are counted at THIS month's draw - what the gardens and forage do
        # not cover - the same need the band is judged on, so the two never disagree on the page.
        g_share = ec.garden_share(d.month, garden_land(conn, cid))
        need_wk *= (1.0 - g_share)
        w_left = round(ec.food_pd(stock) / need_wk, 1) if need_wk > 0.0 else 0.0
        stw_eff = float((st.get("stw") or {}).get(cid, 0) or 0)

        stock_rows = []
        for g in ec.GOODS:
            fl = flow.get(g)
            made_wk = float(fl[0] or 0.0) if isinstance(fl, (list, tuple)) and len(fl) >= 2 else 0.0
            used_wk = float(fl[1] or 0.0) if isinstance(fl, (list, tuple)) and len(fl) >= 2 else 0.0
            if made_wk > used_wk + 0.05:
                trend = 1
            elif used_wk > made_wk + 0.05:
                trend = -1
            else:
                trend = 0
            stock_rows.append({
                "good": g,
                "name": ec.good_name(g),
                "units": round(float(stock.get(g) or 0.0), 1),
                "price_d": int(econ.price_d(st, cid, g)),
                "trend": trend,
            })

        ind_rows = []
        # Only industries that stand are listed; unbuilt level-0 sites go out as `potential`
        # (scarcity v2.4, F05) so the Stores tab never shows a cold works that was never built.
        built_inds, potential_kinds = econ.industries_split(c)
        for ind in built_inds:
            kind = str(ind.get("kind") or "")
            sid = str(ind.get("settlement_id") or "")
            vacant = int(ind.get("vacant_since") or 0) > 0
            idle_days = ind.get("idle_days")
            if idle_days is None:
                idle_days = 6 if vacant else 0
            lacks = ind.get("lacks")
            if lacks is None:
                recipes = (ec.INDUSTRIES.get(kind) or {}).get("recipes") or ()
                if recipes:
                    lacks = [
                        in_g for in_g, in_qty in sorted(recipes[0][0].items())
                        if float(stock.get(in_g) or 0.0) < float(in_qty)
                    ]
                else:
                    lacks = []
            ind_rows.append({
                "kind": kind,
                "level": int(ind.get("level") or 1),
                **({"ore": str(ind.get("ore"))} if ind.get("ore") else {}),
                "settlement": snames.get(sid, sid) if sid else "",
                "manned": not vacant,
                "idle_days": int(idle_days),
                "lacks": list(lacks),
            })

        out.append({
            "county_id": cid,
            "name": cname,
            "band": ec.BAND_ENOUGH if people_total <= 0 else (c.get("band") or ec.BAND_ENOUGH),
            "weeks_left": w_left,
            "weeks_to_harvest": w_to_harvest,
            # what the player can SEE of the season and the steward (economy round 2): the share of the
            # month's need the gardens and forage cover, and how much less spoils in store for his care
            "gardens_pct": int(round(g_share * 100)),
            "rot_cut_pct": int(round((1.0 - ec.rot_steward_mult(stw_eff)) * 100)),
            "stock": stock_rows,
            "industries": ind_rows,
            "potential": potential_kinds,
            # 'port' | 'potential' | '': a coastal town without a harbour reads as one that could build it
            "harbour": econ.harbour_status(conn, cid),
            "potential_ore": {str(i.get("kind")): str(i.get("ore")) for i in (c.get("industries") or [])
                              if i.get("kind") in potential_kinds and i.get("ore")},
            # What the folk want and whether they get it (scarcity v2.5): needs / comforts /
            # luxuries, each with its met flag, and the render the wants are earning
            "wants": {**wants_status(c),
                      "render_pct": int(round(float(c.get("render_mod") or 0.0) * 100)),
                      # the same number, now the RISE IN THE WORKSHOPS' OUTPUT (v2.19 P3: no wage, no render;
                      # the extra wares sell for the folk, and the lord takes dues). Key kept for the UI.
                      "wage_pct": int(round(float(c.get("render_mod") or 0.0) * 100))},
            # "the common purse" (scarcity v2.15 B): the folk's coin, wage and board
            "folk": folk_view(c),
        })
    return out
