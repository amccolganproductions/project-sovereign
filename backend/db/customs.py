"""PORT CUSTOMS — the ledger and the search (`db/customs.py`, `customs_api.py`).

Inside a Customs House, Port Authority, or Docks of a town in HIS OWN county,
with its officer present at his post:
  * `ledger` reads `econ['cog_log']` for cogs landed at this port (by `port_sid`
    when recorded, falling back to `port_county` for older entries that predate
    `port_sid`), showing cargo (`'cargo not recorded'` on older rows without
    `good`/`units`) and customs paid (`customs_d` / `exempt`).
  * `search_ship` searches one logged landing once (`econ['deed_marks']`). No
    second roll: unpaid and not exempt (`customs_d == 0 and not exempt`) is
    smuggled, recorded via `market_crimes.record_crime` with the same
    `cog_{cog_id}_d{day}` tag `market_crimes.weekly()` uses (one store, never
    double-minted), taught to the lord via `deeds.learn(..., 'saw')`, and marked
    told via `justice_engine.mark_lord_told`. A ship that paid or is exempt is
    clean.

A lord standing in another lord's county gets a clear refusal (`not_yours`).
"""
import datetime
import json

from db import (
    cogs,
    deeds,
    drama_engine,
    econ,
    econ_catalog as ec,
    finance_model as fm,
    justice_engine as je,
    market_crimes,
    tolls,
)

CUSTOMS_SUBCATS = ("Customs House", "Port Authority", "Docks")

OFFICER_ROLES = {
    "Customs House": ("Customs Officer",),
    "Port Authority": ("Harbormaster", "Harbourmaster"),
    "Docks": ("Dockmaster",),
}

OFFICER_WORDS = {
    "Customs House": "customs officer",
    "Port Authority": "harbourmaster",
    "Docks": "dockmaster",
}


def _rows(conn, query: str, params: dict | None = None) -> list:
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query: str, params: dict | None = None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _blob(raw) -> dict:
    try:
        b = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return b if isinstance(b, dict) else {}


def _ancestry(conn, node_id: str, max_hops: int = 8) -> list[str]:
    """Walk CONTAINS upward from `node_id` (leaf -> root, `node_id` first)."""
    chain: list[str] = []
    cur = str(node_id or "")
    while cur and cur not in chain and len(chain) < max_hops:
        chain.append(cur)
        up = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id ORDER BY p.id LIMIT 1",
            {"id": cur},
        )
        cur = str(up[0]) if up and up[0] else ""
    return chain


def _spot_of(conn, cid: str, locations: dict | None = None) -> str:
    if not cid:
        return ""
    if isinstance(locations, dict):
        live = locations.get(cid)
        if live:
            return str(live)
    row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"c": cid},
    )
    return str(row[0]) if row and row[0] else ""


def _resolve_customs_building(conn, loc_or_sid: str) -> dict | None:
    """Resolve a Structure (or Room inside one) to its customs building metadata,
    parent town (`Settlement` / `Village`), and `County`, or None."""
    if not loc_or_sid:
        return None
    chain = _ancestry(conn, loc_or_sid)
    sid = ""
    sname = ""
    sblob: dict = {}
    for nid in chain:
        row = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) "
            "RETURN l.type, coalesce(l.name, ''), l.blob ORDER BY l.id LIMIT 1",
            {"id": nid},
        )
        if not row:
            continue
        if row[0] == "Structure":
            sid = nid
            sname = str(row[1] or "")
            sblob = _blob(row[2])
            break
        if row[0] in ("Settlement", "Village", "County", "Fortification"):
            return None
    if not sid:
        return None
    subcat = str(sblob.get("charter_subcategory") or "")
    if subcat not in CUSTOMS_SUBCATS:
        return None

    up_chain = _ancestry(conn, sid)
    town_id = ""
    town_name = ""
    county_id = ""
    county_name = ""
    for nid in up_chain[1:]:
        row = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) "
            "RETURN l.type, coalesce(l.name, ''), l.blob ORDER BY l.id LIMIT 1",
            {"id": nid},
        )
        if not row:
            continue
        ltype, lname, lraw = str(row[0] or ""), str(row[1] or ""), row[2]
        if not town_id and ltype in ("Settlement", "Village"):
            town_id, town_name = nid, lname
            tblob = _blob(lraw)
            if not county_id and tblob.get("county_id"):
                cand = str(tblob["county_id"])
                crow = _one(
                    conn,
                    "MATCH (c:LocationNode {id: $id}) WHERE c.type = 'County' "
                    "RETURN coalesce(c.name, '') ORDER BY c.id LIMIT 1",
                    {"id": cand},
                )
                if crow is not None:
                    county_id, county_name = cand, str(crow[0] or "")
        elif not county_id and ltype == "County":
            county_id, county_name = nid, lname

    if not town_id or not county_id:
        return None
    return {
        "structure_id": sid,
        "structure_name": sname or subcat,
        "subcategory": subcat,
        "town_id": town_id,
        "town_name": town_name,
        "county_id": county_id,
        "county_name": county_name,
    }


def _inside_nodes_of(conn, structure_id: str) -> set[str]:
    """The Structure node itself plus any 1-hop or 2-hop CONTAINS children."""
    nodes = {structure_id}
    for (rid,) in _rows(
        conn,
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
        "RETURN r.id ORDER BY r.id",
        {"s": structure_id},
    ):
        if rid:
            nodes.add(str(rid))
    for (rid,) in _rows(
        conn,
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) RETURN r.id ORDER BY r.id",
        {"s": structure_id},
    ):
        if rid:
            nodes.add(str(rid))
    return nodes


def _is_county_lord(conn, pid: str, county_id: str) -> bool:
    """True iff `pid` holds THIS county's Count title (with `_county_lord` fallback)."""
    if not pid or not county_id:
        return False
    ct = tolls.county_title(conn, county_id)
    if ct:
        return ct in tolls.held_titles(conn, pid)
    lord_cid, _tid, _is_p, _liege = je._county_lord(conn, county_id)
    return bool(lord_cid and lord_cid == pid)


def _present_officer(
    conn,
    structure_id: str,
    subcat: str,
    today_ord: int,
    locations: dict | None = None,
) -> dict | None:
    """Return `{cid, name, role}` for the living, available officer currently inside
    `structure_id` (or its rooms), else None."""
    wanted_roles = OFFICER_ROLES.get(subcat) or ()
    wanted_lc = {r.casefold(): r for r in wanted_roles}
    if not wanted_lc:
        return None

    inside = _inside_nodes_of(conn, structure_id)
    candidates: dict[str, tuple[list, str]] = {}

    for cid, roles in _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
        "RETURN c.id, c.roles ORDER BY c.id",
        {"s": structure_id},
    ):
        if cid:
            candidates.setdefault(str(cid), (list(roles or []), structure_id))

    for pattern in (
        "(s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)",
        "(s:LocationNode {id: $s})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode)",
    ):
        for cid, roles, rid in _rows(
            conn,
            f"MATCH {pattern}<-[:LOCATED_IN]-(c:Character) "
            "RETURN c.id, c.roles, r.id ORDER BY c.id",
            {"s": structure_id},
        ):
            if cid and rid:
                candidates.setdefault(str(cid), (list(roles or []), str(rid)))

    if isinstance(locations, dict):
        for cid, loc in sorted(locations.items()):
            if loc and str(loc) in inside and str(cid) not in candidates:
                row = _one(
                    conn,
                    "MATCH (c:Character {id: $c}) RETURN c.id, c.roles ORDER BY c.id LIMIT 1",
                    {"c": str(cid)},
                )
                if row and row[0]:
                    candidates[str(row[0])] = (list(row[1] or []), str(loc))

    if not candidates:
        return None

    away = cogs._away_cids(conn)
    for cid in sorted(candidates.keys()):
        if cid in away:
            continue
        roles, db_spot = candidates[cid]
        matched_role = ""
        for r in roles:
            canon = wanted_lc.get(str(r or "").strip().casefold())
            if canon:
                matched_role = canon
                break
        if not matched_role:
            continue
        spot = (
            str(locations[cid])
            if isinstance(locations, dict) and locations.get(cid)
            else db_spot
        )
        if spot not in inside:
            continue
        alive, avail, name = cogs._char_status(conn, cid, today_ord)
        if not alive or not avail:
            continue
        return {"cid": cid, "name": name or matched_role, "role": matched_role}
    return None


def _refusal(
    code: str,
    reason: str,
    binfo: dict | None = None,
    *,
    here: bool = False,
) -> dict:
    b = binfo or {}
    return {
        "ok": False,
        "here": bool(here),
        "open": False,
        "code": code,
        "reason": reason,
        "not_here": code in ("not_customs", "not_inside"),
        "not_yours": code == "wrong_county",
        "no_officer": code == "no_officer",
        "structure_id": str(b.get("structure_id") or ""),
        "structure_name": str(b.get("structure_name") or ""),
        "subcategory": str(b.get("subcategory") or ""),
        "town_id": str(b.get("town_id") or ""),
        "town_name": str(b.get("town_name") or ""),
        "county_id": str(b.get("county_id") or ""),
        "county_name": str(b.get("county_name") or ""),
        "officer": None,
        "entries": [],
    }


def _access_gate(
    conn,
    pid: str,
    structure_id: str = "",
    *,
    locations: dict | None = None,
) -> tuple[dict | None, dict | None, int]:
    """Validate building, live indoor presence, county lordship, and officer presence.
    Returns `(gate_info, None, today_ord)` when allowed, or `(None, refusal_dict, today_ord)`."""
    today_ord = int(econ.world_date(conn)[0])
    if not pid:
        return None, _refusal("no_player", "No player character was found."), today_ord

    player_spot = _spot_of(conn, pid, locations)
    player_chain = _ancestry(conn, player_spot) if player_spot else []

    target = str(structure_id or "").strip()
    if target:
        binfo = _resolve_customs_building(conn, target)
        if not binfo:
            return (
                None,
                _refusal(
                    "not_customs",
                    "That building keeps no port customs ledger.",
                ),
                today_ord,
            )
        if binfo["structure_id"] not in player_chain:
            return (
                None,
                _refusal(
                    "not_inside",
                    "You must stand inside the building to inspect its customs ledger.",
                    binfo,
                    here=False,
                ),
                today_ord,
            )
    else:
        binfo = _resolve_customs_building(conn, player_spot)
        if not binfo or binfo["structure_id"] not in player_chain:
            return (
                None,
                _refusal(
                    "not_customs",
                    "You are not inside a customs house, port authority, or docks.",
                    here=False,
                ),
                today_ord,
            )

    if not _is_county_lord(conn, pid, binfo["county_id"]):
        place_label = binfo["town_name"] or binfo["structure_name"] or "this port"
        cty_label = binfo["county_name"] or "another lord's county"
        return (
            None,
            _refusal(
                "wrong_county",
                f"The customs ledger of {place_label} answers to the lord of {cty_label}, not to you.",
                binfo,
                here=True,
            ),
            today_ord,
        )

    officer = _present_officer(
        conn,
        binfo["structure_id"],
        binfo["subcategory"],
        today_ord,
        locations=locations,
    )
    if not officer:
        word = OFFICER_WORDS.get(binfo["subcategory"], "officer")
        return (
            None,
            _refusal(
                "no_officer",
                f"No {word} is present at the desk to produce the ledger.",
                binfo,
                here=True,
            ),
            today_ord,
        )

    # F27: the customs house keeps the same hours as the muster yard and the mill: shut for the
    # night, shut under leaguer / a frozen trade (one reading: town_muster.closed_reason)
    from db import town_muster
    shut_code, shut_why = town_muster.closed_reason(conn, {"settlement_id": binfo["town_id"]})
    if shut_code:
        return (
            None,
            _refusal(
                shut_code,
                shut_why.replace("The muster yard", "The customs house"),
                binfo,
                here=True,
            ),
            today_ord,
        )

    out = dict(binfo)
    out["officer"] = town_muster.shown_officer(conn, pid, officer)
    return out, None, today_ord


def _cargo_fields(entry: dict) -> tuple[str, str, float | None, str]:
    """Extract `(good_key, good_name, units_val, cargo_text)` from a `cog_log` row.
    Old entries missing `good` or `units` never crash and read `'cargo not recorded'`."""
    goods = entry.get("goods")
    if isinstance(goods, dict) and goods:
        parts, first_key, first_u = [], "", None
        for gk, gu in sorted(goods.items()):
            try:
                uv = round(float(gu), 2)
            except (TypeError, ValueError):
                continue
            if uv <= 0:
                continue
            gname = ec.good_name(gk) if gk in ec.GOODS else str(gk).replace("_", " ")
            utxt = str(int(round(uv))) if abs(uv - round(uv)) < 1e-6 else f"{uv:.2f}".rstrip("0").rstrip(".")
            parts.append(f"{utxt} of {gname}")
            if first_u is None:
                first_key, first_u = str(gk), uv
        if parts:
            return first_key, "", first_u, ", ".join(parts)
    raw_good = entry.get("good")
    good_key = str(raw_good).strip() if isinstance(raw_good, str) else ""
    raw_units = entry.get("units")
    if not good_key or raw_units is None or isinstance(raw_units, bool):
        return "", "", None, "cargo not recorded"
    try:
        u_val = round(float(raw_units), 2)
    except (TypeError, ValueError):
        return "", "", None, "cargo not recorded"
    if u_val <= 0:
        return "", "", None, "cargo not recorded"
    g_name = ec.good_name(good_key) if good_key in ec.GOODS else good_key.replace("_", " ")
    u_txt = str(int(round(u_val))) if abs(u_val - round(u_val)) < 1e-6 else f"{u_val:.2f}".rstrip("0").rstrip(".")
    return good_key, g_name, u_val, f"{u_txt} of {g_name}"


def _goods_view(entry: dict) -> list[dict]:
    """The goods aboard as [{good, name, units}] - the `goods` map when the entry has one (an outland
    cog's whole cargo), else the one logged `good`/`units`, else []."""
    out = []
    goods = entry.get("goods")
    if isinstance(goods, dict) and goods:
        items = sorted(goods.items())
    elif entry.get("good") and entry.get("units") is not None:
        items = [(entry.get("good"), entry.get("units"))]
    else:
        items = []
    for gk, gu in items:
        try:
            uv = round(float(gu), 2)
        except (TypeError, ValueError):
            continue
        if uv > 0:
            out.append({"good": str(gk), "units": uv,
                        "name": ec.good_name(gk) if gk in ec.GOODS else str(gk).replace("_", " ")})
    return out


def _master_names(conn, cids: set[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for cid in sorted(cids):
        if not cid:
            continue
        row = _one(
            conn,
            "MATCH (c:Character {id: $c}) RETURN coalesce(c.name, '') ORDER BY c.id LIMIT 1",
            {"c": cid},
        )
        if row and row[0]:
            out[cid] = str(row[0])
    return out


def _smuggling_ids(county_id: str, master: str, cog_id: str, arr_day: int) -> tuple[str, str, str]:
    tag = f"cog_{cog_id}_d{arr_day}" if cog_id else f"d{arr_day}"
    ev_key = f"smuggling_{county_id}_{master}_{tag}"
    return tag, f"deed_{ev_key}", f"case_{ev_key}"


def _port_landings(
    conn,
    econ_st: dict,
    pid: str,
    town_id: str,
    county_id: str,
    today_ord: int,
) -> list[dict]:
    """Build this port's landing rows from `econ_st['cog_log']`, newest arrival first."""
    cog_log = econ_st.get("cog_log")
    if not isinstance(cog_log, list) or not cog_log:
        return []
    marks = econ_st.get("deed_marks") if isinstance(econ_st.get("deed_marks"), dict) else {}

    seen_counts: dict[tuple[str, str, str, str, int], int] = {}
    matched: list[tuple[int, dict, str, str, str, str, int, int, bool, int]] = []

    for idx, entry in enumerate(cog_log):
        if not isinstance(entry, dict):
            continue
        # Skip non-landing log rows: `sell_cog` (`sold_d`, no `customs_d`) and
        # `accept_lifeline` (`offer` row with no shipmaster).
        if "sold_d" in entry or entry.get("offer") or entry.get("customs_d") is None:
            continue
        try:
            customs_d = int(entry.get("customs_d") or 0)
        except (TypeError, ValueError):
            continue

        entry_port_sid = str(entry.get("port_sid") or "").strip()
        entry_county = str(entry.get("port_county") or entry.get("county_id") or "").strip()
        if entry_port_sid:
            if entry_port_sid != town_id:
                continue
        else:
            if entry_county != county_id:
                continue

        master = str(entry.get("master") or entry.get("master_cid") or "").strip()
        cog_id = str(entry.get("cog_id") or "").strip()
        try:
            arr_day = int(entry.get("day") if entry.get("day") is not None else today_ord)
        except (TypeError, ValueError):
            arr_day = today_ord
        exempt = bool(entry.get("exempt"))
        port_county = entry_county or county_id

        base_tuple = (port_county, entry_port_sid, master, cog_id, arr_day)
        occ = seen_counts.get(base_tuple, 0)
        seen_counts[base_tuple] = occ + 1
        matched.append((idx, entry, port_county, entry_port_sid, master, cog_id, arr_day, customs_d, exempt, occ))

    if not matched:
        return []

    names = _master_names(conn, {m[4] for m in matched if m[4]})
    matched.sort(key=lambda m: (-m[6], -m[0]))

    rows: list[dict] = []
    for _idx, entry, port_county, entry_port_sid, master, cog_id, arr_day, customs_d, exempt, occ in matched:
        landing_id = f"{port_county}:{entry_port_sid}:{master}:{cog_id}:{arr_day}:{occ}"
        search_key = f"customs_search:{landing_id}"
        searched = bool(marks.get(search_key))
        good_key, good_name, units_val, cargo_txt = _cargo_fields(entry)
        try:
            iso_date = datetime.date.fromordinal(max(1, arr_day)).isoformat() if arr_day > 0 else ""
        except ValueError:
            iso_date = ""
        customs_s = "exempt" if (exempt and customs_d == 0) else fm.fmt_lsd(customs_d)

        outcome = ""
        deed_id = ""
        case_id = ""
        if searched:
            if market_crimes.entry_smuggled(entry) and master and master != pid:
                _tag, deed_id, case_id = _smuggling_ids(port_county, master, cog_id, arr_day)
                outcome = "smuggled"
            else:
                outcome = "clean"

        rows.append({
            "landing_id": landing_id,
            "_search_key": search_key,
            "cog_id": cog_id,
            "master": master,
            "master_name": names.get(master, "Unknown shipmaster" if master else "Unknown"),
            "port_sid": entry_port_sid,
            "port_county": port_county,
            "day": arr_day,
            "date": iso_date,
            "days_ago": max(0, today_ord - arr_day),
            "good": good_key,
            "good_name": good_name,
            "units": units_val,
            "cargo": cargo_txt,
            "customs_d": customs_d,
            "customs_s": customs_s,
            "exempt": exempt,
            "evaded": bool(entry.get("evaded")) if "evaded" in entry else None,
            "smuggler": market_crimes.entry_smuggled(entry),
            "goods": _goods_view(entry),
            "searched": searched,
            "searchable": (not searched) and bool(master),
            "outcome": outcome,
            "deed_id": deed_id,
            "case_id": case_id,
        })
    return rows


def ledger(
    conn,
    pid: str,
    structure_id: str = "",
    *,
    locations: dict | None = None,
) -> dict:
    """GET /api/customs/ledger: cogs landed lately at this port with cargo and customs paid."""
    gate, err, today_ord = _access_gate(conn, pid, structure_id, locations=locations)
    if err is not None:
        return err

    econ_st = econ.load(conn)
    raw_rows = _port_landings(
        conn,
        econ_st,
        pid,
        gate["town_id"],
        gate["county_id"],
        today_ord,
    )
    entries = [{k: v for k, v in r.items() if not k.startswith("_")} for r in raw_rows]
    return {
        "ok": True,
        "here": True,
        "open": True,
        "code": "",
        "reason": "",
        "not_here": False,
        "not_yours": False,
        "no_officer": False,
        "structure_id": gate["structure_id"],
        "structure_name": gate["structure_name"],
        "subcategory": gate["subcategory"],
        "town_id": gate["town_id"],
        "town_name": gate["town_name"],
        "county_id": gate["county_id"],
        "county_name": gate["county_name"],
        "officer": gate["officer"],
        "entries": entries,
    }


def search_ship(
    conn,
    pid: str,
    structure_id: str = "",
    *,
    landing_id: str = "",
    cog_id: str = "",
    day: int | None = None,
    locations: dict | None = None,
) -> dict:
    """POST /api/customs/search: search one logged landing at this port once."""
    gate, err, today_ord = _access_gate(conn, pid, structure_id, locations=locations)
    if err is not None:
        return err

    lid = str(landing_id or "").strip()
    cid_arg = str(cog_id or "").strip()
    if not lid and not cid_arg:
        return {
            "ok": False,
            "code": "missing_target",
            "reason": "Choose a landed ship from the ledger to search.",
        }

    econ_st = econ.load(conn)
    marks = econ_st.setdefault("deed_marks", {})
    rows = _port_landings(
        conn,
        econ_st,
        pid,
        gate["town_id"],
        gate["county_id"],
        today_ord,
    )

    target_row = None
    if lid:
        for r in rows:
            if r["landing_id"] == lid:
                target_row = r
                break
    else:
        day_filter = int(day) if day is not None else None
        for r in rows:
            if r["cog_id"] == cid_arg and (day_filter is None or r["day"] == day_filter):
                target_row = r
                break

    if target_row is None:
        return {
            "ok": False,
            "code": "not_found",
            "reason": "No such landing is recorded in this port's customs ledger.",
        }

    search_key = target_row["_search_key"]
    if marks.get(search_key):
        return {
            "ok": False,
            "code": "already_searched",
            "already_searched": True,
            "landing_id": target_row["landing_id"],
            "cog_id": target_row["cog_id"],
            "day": target_row["day"],
            "reason": "That landing has already been searched.",
        }

    master = target_row["master"]
    arr_day = int(target_row["day"])
    row_cog_id = target_row["cog_id"]
    port_county = gate["county_id"]

    if target_row["smuggler"] and master != pid:
        if not master:
            return {
                "ok": False,
                "code": "no_master",
                "reason": "No shipmaster is recorded for that landing.",
            }
        mrow = _one(
            conn,
            "MATCH (c:Character {id: $c}) RETURN c.id ORDER BY c.id LIMIT 1",
            {"c": master},
        )
        if not mrow:
            return {
                "ok": False,
                "code": "no_master",
                "reason": "No shipmaster can be found for that landing.",
            }

        tag, _exp_deed, _exp_case = _smuggling_ids(port_county, master, row_cog_id, arr_day)
        crime_res = market_crimes.record_crime(
            conn,
            "smuggling",
            master,
            port_county,
            arr_day if arr_day > 0 else today_ord,
            tag=tag,
            extra_detail={
                "cog_id": row_cog_id,
                "arrival_day": arr_day,
                "customs_d": 0,
            },
        )
        if not crime_res:
            return {
                "ok": False,
                "code": "record_failed",
                "reason": "The smuggling charge could not be entered.",
            }

        deed_id = str(crime_res["deed"])
        case_id = str(crime_res["case"])
        alive, _avail, _mname = cogs._char_status(conn, master, today_ord)
        if not alive:
            je._set_case(conn, case_id, state="moot")

        now_min = max(1, int(drama_engine.now_abs(conn) or 0))
        deeds.learn(conn, pid, deed_id, "saw", minute=now_min)
        je.mark_lord_told(conn, case_id, now_min)

        smug_mark_key = f"market_crime:smuggling:{port_county}:{master}:{row_cog_id}:{arr_day}"
        marks[smug_mark_key] = int(today_ord)
        marks[market_crimes._cooldown_mark_key(master)] = int(today_ord)
        marks[search_key] = int(today_ord)
        econ.save(conn, econ_st)

        return {
            "ok": True,
            "reason": "",
            "structure_id": gate["structure_id"],
            "town_id": gate["town_id"],
            "county_id": port_county,
            "landing_id": target_row["landing_id"],
            "cog_id": row_cog_id,
            "day": arr_day,
            "master": master,
            "master_name": target_row["master_name"],
            "cargo": target_row["cargo"],
            "customs_d": target_row["customs_d"],
            "exempt": target_row["exempt"],
            "searched": True,
            "smuggled": True,
            "clean": False,
            "outcome": "smuggled",
            "deed_id": deed_id,
            "case_id": case_id,
            "message": (
                f"Unpaid wares are found aboard {target_row['master_name']}'s cog; "
                "a smuggling case is entered for the hall."
            ),
        }

    marks[search_key] = int(today_ord)
    econ.save(conn, econ_st)
    if target_row["exempt"]:
        msg = "The hold matches the manifest; her cargo was exempt from port customs."
    elif int(target_row["customs_d"]) == 0:
        msg = "The hold matches the manifest; nothing was owed in customs on this landing."
    else:
        msg = f"The hold matches the manifest; {fm.fmt_lsd(target_row['customs_d'])} in customs was duly paid."

    return {
        "ok": True,
        "reason": "",
        "structure_id": gate["structure_id"],
        "town_id": gate["town_id"],
        "county_id": port_county,
        "landing_id": target_row["landing_id"],
        "cog_id": row_cog_id,
        "day": arr_day,
        "master": master,
        "master_name": target_row["master_name"],
        "cargo": target_row["cargo"],
        "customs_d": target_row["customs_d"],
        "exempt": target_row["exempt"],
        "searched": True,
        "smuggled": False,
        "clean": True,
        "outcome": "clean",
        "deed_id": "",
        "case_id": "",
        "message": msg,
    }
