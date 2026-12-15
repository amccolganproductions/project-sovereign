"""Authoritative workplace relation (`WORKS_AT`) and commuter/trader home helpers.

`WORKS_AT` is the ONE workplace edge across towns, villages, hamlets, and castles.
Home lives on `LOCATED_IN` / `Character.home_id` / `SLEEPS_AT`; workplace lives on
`(c:Character)-[:WORKS_AT {role}]->(s:LocationNode)`. Never runs DDL inside txns.
"""
import json, zlib

COMMUTER_SUBCATS = frozenset({
    "Market", "Watchtower", "Gatehouse", "Barracks", "Town Hall", "City Hall",
    "Quarry", "Wellhouse", "Docks", "Storehouse", "Granary"})
RESIDENTIAL_SUBCATS = frozenset({
    "Small House", "Big House", "Cottage", "Townhouse",
    "Large Farm House", "Farmhouse", "Farmstead", "Longhouse"})
PREF_HOUSE_SUBCATS = frozenset({"Small House", "Big House", "Cottage", "Townhouse"})
HOUSE_CAP = 12

def _rows(conn, q, params=None):
    res, out = conn.execute(q, params or {}), []
    while res.has_next():
        out.append(res.get_next())
    return out

def _blob(raw) -> dict:
    try:
        return d if isinstance(d := json.loads(raw) if raw else {}, dict) else {}
    except Exception:
        return {}

def has_table(conn) -> bool:
    if conn is None:
        return False
    if conn.__dict__.get("_sov_works_at"):
        return True
    try:
        if any("WORKS_AT" in [str(x) for x in r] for r in _rows(conn, "CALL show_tables() RETURN *")):
            conn.__dict__["_sov_works_at"] = True; return True
    except Exception:
        pass
    return False

def ensure_schema(conn) -> bool:
    if not has_table(conn):
        try: conn.execute("CREATE REL TABLE WORKS_AT (FROM Character TO LocationNode, role STRING DEFAULT '')")
        except Exception: pass
    return has_table(conn)

def _wrow(cid, name, roles, edge_role, gender, is_ph) -> dict:
    rlist = list(roles or [])
    role = str(edge_role or "") or next((x for x in rlist if x not in ("Resident", "Household", "Noble", "Player")), "")
    return {"id": str(cid), "name": str(name or ""), "roles": rlist,
            "role": role, "gender": str(gender or ""), "is_placeholder": bool(is_ph)}

def workplace_of(conn, cid: str) -> str | None:
    if not cid or not has_table(conn):
        return None
    r = _rows(conn, "MATCH (c:Character {id: $cid})-[:WORKS_AT]->(s:LocationNode) RETURN s.id ORDER BY s.id LIMIT 1",
              {"cid": str(cid)})
    return str(r[0][0]) if r else None

def workers_at(conn, struct_id: str) -> list[dict]:
    if not struct_id or not has_table(conn):
        return []
    q = ("MATCH (c:Character)-[w:WORKS_AT]->(s:LocationNode {id: $sid}) WHERE coalesce(c.is_dead, false) = false "
         "RETURN c.id, c.name, c.roles, coalesce(w.role, ''), c.gender, c.is_placeholder ORDER BY c.id")
    return [_wrow(*r) for r in _rows(conn, q, {"sid": str(struct_id)})]

def workers_or_located(conn, struct_id: str) -> list[dict]:
    if not struct_id:
        return []
    out, sid = workers_at(conn, struct_id), str(struct_id)
    seen = {w["id"] for w in out}
    for pat in ("(c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $sid})",
                "(s:LocationNode {id: $sid})-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(c:Character)"):
        for r in _rows(conn, f"MATCH {pat} WHERE coalesce(c.is_dead, false) = false "
                             "RETURN c.id, c.name, c.roles, '', c.gender, c.is_placeholder ORDER BY c.id", {"sid": sid}):
            if str(r[0]) not in seen:
                seen.add(str(r[0])); out.append(_wrow(*r))
    return out

def set_workplace(conn, cid: str, struct_id: str, role: str = "") -> None:
    if not cid or not struct_id or not has_table(conn):
        return
    p = {"cid": str(cid), "sid": str(struct_id), "role": str(role or "")}
    conn.execute("MATCH (c:Character {id: $cid})-[w:WORKS_AT]->(:LocationNode) DELETE w", {"cid": p["cid"]})
    conn.execute("MATCH (c:Character {id: $cid}), (s:LocationNode {id: $sid}) CREATE (c)-[:WORKS_AT {role: $role}]->(s)", p)

def clear_workplace(conn, cid: str) -> None:
    if cid and has_table(conn):
        conn.execute("MATCH (c:Character {id: $cid})-[w:WORKS_AT]->(:LocationNode) DELETE w", {"cid": str(cid)})

def bulk_workplaces(conn, cids: list[str] | None = None) -> dict[str, str]:
    if not has_table(conn):
        return {}
    if cids is None:
        rows = _rows(conn, "MATCH (c:Character)-[:WORKS_AT]->(s:LocationNode) WHERE coalesce(c.is_dead, false) = false RETURN c.id, s.id ORDER BY c.id, s.id")
    else:
        ids = [str(c) for c in cids if c]
        rows = _rows(conn, "MATCH (c:Character)-[:WORKS_AT]->(s:LocationNode) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, s.id ORDER BY c.id, s.id", {"ids": ids}) if ids else []
    out = {}
    for cid, sid in rows:
        out.setdefault(str(cid), str(sid))
    return out

def is_workplace_occupied(conn, struct_id: str) -> bool:
    if not struct_id:
        return False
    pats = (["(c:Character)-[:WORKS_AT]->(s:LocationNode {id: $sid})"] if has_table(conn) else []) + [
        "(c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $sid})",
        "(s:LocationNode {id: $sid})-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(c:Character)",
    ]
    return any(_rows(conn, f"MATCH {p} WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1",
                     {"sid": str(struct_id)}) for p in pats)

def _live_structs(conn, sid: str):
    return [(str(b), str(n or ""), bl) for b, n, raw in _rows(
        conn, "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' RETURN b.id, b.name, b.blob ORDER BY b.id",
        {"sid": str(sid)}) if (bl := _blob(raw)).get("plot_state") not in ("burnt", "fallen")]

def pick_residential_house(conn, settlement_id: str, prefer_empty: bool = False, seed_key: str = "",
                           deterministic: bool = False) -> tuple[str | None, bool]:
    if not settlement_id:
        return None, False
    sid = str(settlement_id)
    try:
        from db import town_plots
        shut = town_plots.unrefillable(conn, sid)
    except Exception:
        shut = set()
    cands = [(b, sub in PREF_HOUSE_SUBCATS) for b, n, bl in _live_structs(conn, sid)
             if b not in shut and ((sub := str(bl.get("charter_subcategory") or n)) in RESIDENTIAL_SUBCATS or bl.get("charter_category") == "Residential")]
    if not cands:
        return None, False
    occ = {}
    for pat in ("(s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)",
                "(s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(c:Character)"):
        for bid, cid in _rows(conn, f"MATCH {pat} WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false RETURN b.id, c.id", {"sid": sid}):
            occ.setdefault(str(bid), set()).add(str(cid))
    if deterministic and seed_key:
        ranked = [(0 if pref else 1, zlib.crc32(f"{seed_key}|{b}".encode("utf-8")), b)
                  for b, pref in cands if len(occ.get(b, ())) < HOUSE_CAP]
        return (best := min(ranked)[2], len(occ.get(best, ())) == 0) if ranked else (None, False)
    ranked = [(0 if pref else 1, 0 if (prefer_empty and n == 0) else (1 if prefer_empty else n), n,
               zlib.crc32(f"{seed_key}|{b}".encode("utf-8")) if seed_key else 0, b)
              for b, pref in cands if (n := len(occ.get(b, ()))) < HOUSE_CAP]
    return (best := min(ranked)[4], len(occ.get(best, ())) == 0) if ranked else (None, False)

def find_workplace_in(conn, settlement_id: str, subcats: tuple[str, ...]) -> str | None:
    if not settlement_id or not subcats:
        return None
    rank = {s: i for i, s in enumerate(subcats)}
    hits = [(rank[k], b) for b, n, bl in _live_structs(conn, str(settlement_id))
            for k in (str(bl.get("charter_subcategory") or n), n) if k in rank]
    return min(hits)[1] if hits else None

def anchor_home(conn, cid: str, house_id: str, assign_bed: bool = True) -> None:
    if not cid or not house_id:
        return
    p = {"cid": str(cid), "hid": str(house_id)}
    conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $hid", p)
    conn.execute("MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"cid": p["cid"]})
    conn.execute("MATCH (c:Character {id: $cid}), (l:LocationNode {id: $hid}) CREATE (c)-[:LOCATED_IN]->(l)", p)
    conn.execute("MATCH (c:Character {id: $cid})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"cid": p["cid"]})
    if assign_bed:
        try:
            if (r := _rows(conn, "MATCH (l:LocationNode {id: $hid}) RETURN l.type", {"hid": p["hid"]})) and r[0][0] == "Structure":
                from db.sleep_assign import ensure_sleep_assignments
                ensure_sleep_assignments(conn, p["hid"])
        except Exception: pass

def home_loc_of(conn, cid: str, fallback_sid: str = "") -> str:
    if cid and (r := _rows(conn, "MATCH (c:Character {id: $cid}) RETURN coalesce(c.home_id, '')", {"cid": str(cid)})) and r[0][0]:
        hid = str(r[0][0])
        lr = _rows(conn, "MATCH (l:LocationNode {id: $hid}) RETURN l.type, l.blob", {"hid": hid})
        if lr and (lr[0][0] != "Structure" or _blob(lr[0][1]).get("plot_state") not in ("burnt", "fallen")):
            if not fallback_sid or hid == str(fallback_sid) or _rows(
                conn, "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(l:LocationNode {id: $hid}) RETURN l.id ORDER BY l.id LIMIT 1",
                {"sid": str(fallback_sid), "hid": hid}):
                return hid
    return str(fallback_sid or "")
