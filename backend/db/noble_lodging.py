"""Noble lodging — the ONE door for a noble's bed (castle-beds epic, B2).

Laws:
  * Tower bedrooms and spare chambers (`room_role` in `'lodging'`, etc.,
    including reserved planner spares `ct*`/`gt*`) house the keep's nobles.
  * The ruler and consort KEEP the lord's chamber / solar.
  * Every noble lodger (`is_noble_lodger`) gets a room OF THEIR OWN while ANY
    free private room lasts, tower or not; pair only once free rooms run out.
  * Married couples share their private chamber.
  * A free room with no bed gets ONE bed placed through `room_catalog.Fitter`
    (the footprint law; if none fits, try the next room), is un-reserved,
    records `owner_cids`, and receives `SLEEPS_AT`.
  * Keep at least one `guest_chamber` free for guests where the keep has one;
    never put a non-guest in a `guest_chamber`.
  * Attendant pallets (pages, handmaids at their lord's or lady's bedside via
    `valet_engine.ensure_pallets`) are intended and left at their master's
    bedside.
"""
import json
import math
import uuid


NOBLE_LODGING_VERSION = 1

# Bed assets that count as a real bed in a private chamber (never Straw Pallet,
# which is floor straw or a valet attendant pallet).
NOBLE_BED_ASSETS = frozenset({
    "Bed", "Bedstead", "Canopy Bed", "Lord's Bed", "Cot",
    "Trundle Bed", "Bunk", "Bunk Bed", "High-density Bed", "Infirmary Bed",
})

# Roles that are never private noble chambers.
_FORBIDDEN_ROLES = frozenset({
    "great_hall", "hall", "entrance_hall", "servants_hall",
    "guard_room", "barracks", "garrison_quarters",
    "servant_dorm", "servants_quarters",
    "kitchen", "scullery", "pantry", "buttery", "larder", "servery",
    "bakehouse", "brewhouse", "laundry", "dairy", "still_room",
    "cellar", "wine_cellar", "undercroft", "well_chamber",
    "chapel", "armory", "armoury", "mews", "stables", "stable", "kennels",
    "smithy", "workshop", "bathhouse", "counting", "steward_room",
    "muniment_room", "treasury", "closet", "wardrobe", "garderobe",
    "latrine", "privy", "store", "storeroom", "granary",
    "dungeon", "gaol", "prison", "cell", "loft",
    "passage", "mural_passage", "gate_passage", "porter_lodge", "screens",
    "long_gallery", "gallery", "stairs", "stairwell", "landing",
    "courtyard", "inner_court", "kitchen_court", "pleasance", "plaza",
    "battlements", "walk", "gatehouse", "outer_gate", "bay",
    "council", "council_chamber", "war_room", "parlour", "withdrawing_chamber",
    "state_chamber", "antechamber", "library", "study",
    "solar", "lord_chamber", "lords_chamber", "great_chamber",
    "nursery",
})

_SOLAR_ROLES = frozenset({
    "solar", "lord_chamber", "lords_chamber", "great_chamber",
})

_PRIVATE_LODGING_ROLES = frozenset({
    "lodging", "lodging_chamber", "chamber", "private_chamber",
    "bedchamber", "bedroom", "retainer_chamber",
})

_GUEST_ROLES = frozenset({
    "guest_chamber", "guest_room",
})

# Guard and menial servant keys in ROLE_CATALOG: never noble lodgers.
_SERVANT_OR_GUARD_KEYS = frozenset({
    "guard", "man_at_arms", "watchman", "crossbowman", "archer",
    "sergeant", "porter",
    "cook", "scullion", "kitchen_maid", "laundress", "chambermaid",
    "maidservant", "servant", "footman", "valet", "body_servant",
    "groom", "stablehand", "stable_boy", "kennel_boy",
    "nursemaid", "wet_nurse", "midwife", "messenger", "carter",
    "woodcutter", "water_carrier", "turnspit", "cellarer",
    "keeper_of_linen",
})

_SERVANT_OR_GUARD_TITLES = frozenset({
    "guard", "man-at-arms", "man at arms", "watchman", "crossbowman",
    "archer", "sergeant", "porter", "cook", "scullion", "kitchen maid",
    "laundress", "chambermaid", "maidservant", "servant", "footman",
    "valet", "body servant", "groom", "stablehand", "stable boy",
    "kennel boy", "nursemaid", "wet nurse", "wet-nurse", "midwife", "messenger",
    "carter", "woodcutter", "water carrier", "turnspit", "cellarer",
})

# Roles whoseROLE_CATALOG rank is 'courtier' (plus Companion per spec).
_COURTIER_KEYS = frozenset({
    "household_knight", "lady_in_waiting", "companion", "courtier",
    "physician", "tutor", "advisor", "astrologer", "antiquarian",
    "squire",
})

_ATTENDANT_ROLES = frozenset({
    "Page", "Handmaid", "Body Servant", "Valet",
})


# THE FACTS PASS (2026-11-06, measured): a keep's lodging pass asked the same
# per-soul FACTS (roles, is_dead, serves_cid, spouses, kin, the fort's lord,
# the guest / visit / diplomacy blobs) once per room per noble - on the testbed
# a keep build issued ~300k extra point queries (plot_facade_probe, 64 keeps:
# 153k queries on worldtick-clock, 458k with castle-beds; 310 s -> 640 s, past
# the 600 s gate timeout). Inside `facts_pass()` those reads are memoised for the
# pass. ONLY facts lodging never writes are memoised (call sites pass memo=True):
# never a room's sleepers, beds, owners or blob, which every lodge() changes.
# The memo is per thread and dies with the outermost pass.
import contextlib as _contextlib
import threading as _threading

_FACTS = _threading.local()


@_contextlib.contextmanager
def facts_pass():
    """Memoise the per-soul facts (memo=True reads) for the duration of a lodging pass.
    Re-entrant: the outermost pass owns the memo."""
    outer = getattr(_FACTS, "memo", None) is None
    if outer:
        _FACTS.memo = {}
    try:
        yield
    finally:
        if outer:
            _FACTS.memo = None


def _in_facts_pass(fn):
    import functools

    @functools.wraps(fn)
    def wrapped(*a, **k):
        with facts_pass():
            return fn(*a, **k)
    return wrapped


def _memo_key(conn, kind, query, params):
    try:
        p = json.dumps(params or {}, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return None
    return (id(conn), kind, query, p)


def _memoised(conn, kind, query, params, compute):
    memo = getattr(_FACTS, "memo", None)
    key = _memo_key(conn, kind, query, params) if memo is not None else None
    if key is None:
        return compute()
    if key in memo:
        return memo[key]
    val = memo[key] = compute()
    return val


def _one(conn, query, params=None, memo=False):
    def compute():
        res = conn.execute(query, params or {})
        return res.get_next() if res.has_next() else None
    if memo:
        return _memoised(conn, "one", query, params, compute)
    return compute()


def _rows(conn, query, params=None, memo=False):
    def compute():
        res = conn.execute(query, params or {})
        out = []
        while res.has_next():
            out.append(res.get_next())
        return out
    if memo:
        return list(_memoised(conn, "rows", query, params, compute))
    return compute()


def _fone(conn, query, params=None):
    """A memoised FACT read (see facts_pass)."""
    return _one(conn, query, params, memo=True)


def _frows(conn, query, params=None):
    """A memoised FACT read (see facts_pass)."""
    return _rows(conn, query, params, memo=True)


def _infants_memo(conn, cids):
    """sleep_assign._infants_among, memoised per soul inside a facts pass (age does not
    change within one)."""
    from db.sleep_assign import _infants_among
    cids = [c for c in (cids or []) if c]
    memo = getattr(_FACTS, "memo", None)
    if memo is None:
        return set(_infants_among(conn, cids))
    known = memo.setdefault((id(conn), "infant"), {})
    todo = [c for c in cids if c not in known]
    if todo:
        found = set(_infants_among(conn, todo))
        for c in todo:
            known[c] = c in found
    return {c for c in cids if known.get(c)}


def _parse_blob(blob_str):
    if not blob_str:
        return {}
    try:
        data = json.loads(blob_str)
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def _has_table(conn, name):
    cache = conn.__dict__.setdefault("_sov_nl_tables", {})
    if name in cache:
        return cache[name]
    found = False
    res = conn.execute("CALL show_tables() RETURN *")
    while res.has_next():
        row = res.get_next()
        if len(row) > 1 and str(row[1]) == name:
            found = True
            break
    cache[name] = found
    return found


def _has_column(conn, table, col):
    cache = conn.__dict__.setdefault("_sov_nl_cols", {})
    key = (table, col)
    if key in cache:
        return cache[key]
    found = False
    if _has_table(conn, table):
        res = conn.execute(f"CALL table_info('{table}') RETURN *")
        while res.has_next():
            row = res.get_next()
            if len(row) > 1 and str(row[1]) == col:
                found = True
                break
    cache[key] = found
    return found


def _safe_spouses_of(conn, cid):
    if not cid or conn is None or not _has_table(conn, "MARRIED_TO"):
        return set()
    out = set()
    for (sid,) in _frows(
        conn,
        "MATCH (:Character {id: $c})-[:MARRIED_TO]-(s:Character) "
        "WHERE coalesce(s.is_dead, false) = false "
        "RETURN DISTINCT s.id ORDER BY s.id",
        {"c": cid},
    ):
        if sid and sid != cid:
            out.add(sid)
    return out


def _safe_family_links(conn, cid):
    """Return living spouses, parents, and children of `cid` without DDL."""
    out = set(_safe_spouses_of(conn, cid))
    if not cid or conn is None:
        return out
    if _has_table(conn, "IS_PARENT_OF"):
        for q in (
            "MATCH (p:Character)-[:IS_PARENT_OF]->(:Character {id: $c}) "
            "WHERE coalesce(p.is_dead, false) = false RETURN DISTINCT p.id ORDER BY p.id",
            "MATCH (:Character {id: $c})-[:IS_PARENT_OF]->(k:Character) "
            "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id ORDER BY k.id",
        ):
            for (oid,) in _frows(conn, q, {"c": cid}):
                if oid and oid != cid:
                    out.add(oid)
    if _has_table(conn, "IS_CHILD_OF"):
        for q in (
            "MATCH (:Character {id: $c})-[:IS_CHILD_OF]->(p:Character) "
            "WHERE coalesce(p.is_dead, false) = false RETURN DISTINCT p.id ORDER BY p.id",
            "MATCH (k:Character)-[:IS_CHILD_OF]->(:Character {id: $c}) "
            "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id ORDER BY k.id",
        ):
            for (oid,) in _frows(conn, q, {"c": cid}):
                if oid and oid != cid:
                    out.add(oid)
    return out


def _seat_fort_of_char(conn, cid):
    """Resolve the seat Fortification for a title-holding character `cid`
    without issuing DDL."""
    if not cid or conn is None or not _has_table(conn, "HOLDS_TITLE"):
        return ""
    if not _has_table(conn, "CAPITAL_LOCATION"):
        return ""
    for q in (
        "MATCH (:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode)"
        "-[:CAPITAL_LOCATION]->(f:LocationNode) "
        "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
        "MATCH (:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode)"
        "-[:CAPITAL_LOCATION]->(:LocationNode)-[:CONTAINS]->(f:LocationNode) "
        "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
    ):
        row = _fone(conn, q, {"c": cid})
        if row and row[0]:
            return row[0]
    return ""


def _resolve_fort_and_keep(conn, keep_or_fort_id=None, cid=None):
    """Resolve `(fort_id, keep_id)` from a Keep Structure id, a Fortification
    id, a Room id, or `cid`'s home/location."""
    from db import knights
    if keep_or_fort_id:
        row = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) RETURN l.type ORDER BY l.id LIMIT 1",
            {"id": keep_or_fort_id},
        )
        ltype = row[0] if row else None
        if ltype == "Structure":
            frow = _one(
                conn,
                "MATCH (f:LocationNode)-[:CONTAINS]->(:LocationNode {id: $id}) "
                "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                {"id": keep_or_fort_id},
            )
            return (frow[0] if frow else None), keep_or_fort_id
        if ltype == "Fortification":
            kid = knights.keep_of_fort(conn, keep_or_fort_id)
            return keep_or_fort_id, kid
        if ltype == "Room":
            srow = _one(
                conn,
                "MATCH (s:LocationNode)-[:CONTAINS]->(:LocationNode {id: $id}) "
                "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
                {"id": keep_or_fort_id},
            )
            sid = srow[0] if srow else None
            fid = knights.fort_of_node(conn, sid or keep_or_fort_id)
            return fid, sid
        fid = knights.fort_of_node(conn, keep_or_fort_id)
        if fid:
            return fid, knights.keep_of_fort(conn, fid)

    if cid:
        home_id = ""
        if _has_column(conn, "Character", "home_id"):
            hrow = _one(
                conn,
                "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '') "
                "ORDER BY c.id LIMIT 1",
                {"c": cid},
            )
            home_id = hrow[0] if hrow and hrow[0] else ""
        if home_id:
            fid, kid = _resolve_fort_and_keep(conn, home_id)
            if kid or fid:
                return fid, kid
        for edge in ("SLEEPS_AT", "LOCATED_IN"):
            if not _has_table(conn, edge):
                continue
            erow = _one(
                conn,
                f"MATCH (:Character {{id: $c}})-[:{edge}]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id LIMIT 1",
                {"c": cid},
            )
            if erow and erow[0]:
                fid, kid = _resolve_fort_and_keep(conn, erow[0])
                if kid or fid:
                    return fid, kid
        fid = _seat_fort_of_char(conn, cid)
        if fid:
            return fid, knights.keep_of_fort(conn, fid)
    return None, None


def _is_lodged_guest(conn, cid, fort_id=None):
    """True when `cid` is currently an arrived/lodged guest at `fort_id` (or at
    any host fort away from home when `fort_id` is None)."""
    if not cid or conn is None:
        return False
    crow = _fone(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles ORDER BY c.id LIMIT 1",
        {"c": cid},
    )
    roles = list((crow[0] if crow else None) or [])
    if "Guest" in roles:
        return True
    if _has_column(conn, "GameState", "guests_state"):
        grow = _fone(conn, "MATCH (g:GameState) RETURN g.guests_state")
        raw_g = grow[0] if grow and grow[0] else ""
        if raw_g:
            st = _parse_blob(raw_g)
            for g in (st.get("guests") or {}).values():
                if isinstance(g, dict) and g.get("cid") == cid and g.get("status") == "arrived":
                    if not fort_id or str(g.get("host_fort_id") or "") == str(fort_id):
                        return True
    if _has_column(conn, "GameState", "noble_visits"):
        vrow = _fone(conn, "MATCH (g:GameState) RETURN g.noble_visits")
        raw_v = vrow[0] if vrow and vrow[0] else ""
        if raw_v:
            try:
                visits = json.loads(raw_v)
            except (TypeError, ValueError):
                visits = []
            if isinstance(visits, list):
                for v in visits:
                    if not isinstance(v, dict):
                        continue
                    if v.get("leader") == cid or cid in (v.get("party") or []):
                        dest = v.get("dest")
                        home = v.get("home")
                        if dest and dest != home:
                            if not fort_id or dest == fort_id:
                                return True
    return False


def _is_ward(conn, cid):
    """True when `cid` is a ward / foster child at court."""
    if not cid or conn is None:
        return False
    crow = _fone(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles ORDER BY c.id LIMIT 1",
        {"c": cid},
    )
    roles = list((crow[0] if crow else None) or [])
    for r in roles:
        if str(r).strip().lower() in ("ward", "foster child", "fosterling"):
            return True
    if _has_column(conn, "GameState", "diplomacy_state"):
        drow = _fone(conn, "MATCH (g:GameState) RETURN g.diplomacy_state")
        raw_d = drow[0] if drow and drow[0] else ""
        if raw_d:
            st = _parse_blob(raw_d)
            for inst in (st.get("instruments") or {}).values():
                if not isinstance(inst, dict):
                    continue
                pl = inst.get("payload") or {}
                c = pl.get("contract") or {}
                kind = c.get("kind") or pl.get("contract_kind")
                if kind == "fosterage" and c.get("state") == "sealed":
                    det = c.get("detail") or c.get("terms") or pl
                    ward = (det.get("child_cid") or det.get("child_id")
                            or det.get("ward") or c.get("theirs") or c.get("ours"))
                    if ward == cid:
                        return True
    return False


def _is_concubine(conn, cid):
    """True when `cid` is a concubine kept by a living patron."""
    if not cid or conn is None:
        return False
    crow = _fone(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles ORDER BY c.id LIMIT 1",
        {"c": cid},
    )
    roles = list((crow[0] if crow else None) or [])
    if any(str(r).strip().lower() == "concubine" for r in roles):
        return True
    if _has_table(conn, "CONCUBINE_OF"):
        prow = _fone(
            conn,
            "MATCH (:Character {id: $c})-[:CONCUBINE_OF]->(p:Character) "
            "WHERE coalesce(p.is_dead, false) = false "
            "RETURN p.id ORDER BY p.id LIMIT 1",
            {"c": cid},
        )
        if prow is not None:
            return True
    return False


def _lord_of_fort_safe(conn, fort_id):
    """Return the living ruler cid of `fort_id` without issuing DDL or touching
    missing tables."""
    if not fort_id or conn is None:
        return None
    if _has_table(conn, "HOLDS_TITLE") and _has_table(conn, "CAPITAL_LOCATION"):
        tier_rank = {"Count": 2, "Duke": 3, "King": 4, "Emperor": 5}
        best_id, best_rank = None, -1
        for q in (
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
            "(t)-[:CAPITAL_LOCATION]->(:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, t.tier ORDER BY c.id",
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(f:LocationNode {id: $fid}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, t.tier ORDER BY c.id",
        ):
            for cid, tier in _frows(conn, q, {"fid": fort_id}):
                rk = tier_rank.get(tier, 1)
                if rk > best_rank:
                    best_id, best_rank = cid, rk
        if best_id:
            return best_id
    # Fallback: check for Player in the fort's tree
    prow = _fone(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1",
    )
    return prow[0] if prow else None


def _is_ruler_or_consort(conn, cid, fort_id=None):
    """True when `cid` is a ruler or the consort (spouse) of a ruler.
    A ruler visiting ANOTHER fort as a lodged guest is treated as a guest at
    that host fort, never as the host keep's ruler."""
    if not cid or conn is None:
        return False
    if fort_id and _is_lodged_guest(conn, cid, fort_id):
        host_lord = _lord_of_fort_safe(conn, fort_id)
        if host_lord and cid != host_lord:
            if cid not in _safe_spouses_of(conn, host_lord):
                return False
        elif not host_lord:
            return False

    # Direct title holder
    if _has_table(conn, "HOLDS_TITLE"):
        trow = _fone(
            conn,
            "MATCH (:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id ORDER BY t.id LIMIT 1",
            {"c": cid},
        )
        if trow is not None:
            if not fort_id and _is_lodged_guest(conn, cid):
                seat = _seat_fort_of_char(conn, cid)
                if seat and not _is_lodged_guest(conn, cid, seat):
                    return False
            return True

        # Married to a living title holder
        if _has_table(conn, "MARRIED_TO"):
            srow = _fone(
                conn,
                "MATCH (:Character {id: $c})-[:MARRIED_TO]-(s:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                "WHERE coalesce(s.is_dead, false) = false "
                "RETURN s.id ORDER BY s.id LIMIT 1",
                {"c": cid},
            )
            if srow is not None:
                return True

    # Check fort's lord and their spouse
    fid = fort_id
    if not fid:
        fid, _ = _resolve_fort_and_keep(conn, None, cid)
    if fid:
        lord_id = _lord_of_fort_safe(conn, fid)
        if lord_id:
            if cid == lord_id:
                return True
            if cid in _safe_spouses_of(conn, lord_id):
                return True

    crow = _fone(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles ORDER BY c.id LIMIT 1",
        {"c": cid},
    )
    roles = [str(r).strip() for r in ((crow[0] if crow else None) or [])]
    if any(r in ("Player", "Ruler", "Consort", "Lady Consort") for r in roles):
        return True
    return False


def _is_servant_or_guard_roles(roles):
    """True when `roles` names a guard or menial servant."""
    from db.household_generator import ROLE_CATALOG, role_key_of
    norm_roles = [str(r).strip().lower() for r in (roles or [])]
    # If they hold an explicit courtier or officer role, they are not a menial servant/guard.
    rk = role_key_of(roles or [])
    if rk:
        cat = ROLE_CATALOG.get(rk) or {}
        if cat.get("rank") in ("courtier", "officer") or rk in _COURTIER_KEYS:
            return False
        if rk in _SERVANT_OR_GUARD_KEYS:
            return True
    for nr in norm_roles:
        if nr in _SERVANT_OR_GUARD_TITLES:
            return True
    return False


def _is_bedside_attendant(conn, cid, fort_id=None):
    """True when `cid` is a Page/Handmaid/Valet/Body Servant bound to a living
    master (`serves_cid`) at the keep (whose pallet is managed by
    `valet_engine.ensure_pallets`)."""
    if not cid or conn is None:
        return False
    has_serves = _has_column(conn, "Character", "serves_cid")
    if not has_serves:
        return False
    row = _fone(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN c.roles, coalesce(c.serves_cid, '') ORDER BY c.id LIMIT 1",
        {"c": cid},
    )
    if not row:
        return False
    roles = list(row[0] or [])
    serves_cid = str(row[1] or "").strip()
    if not any(r in _ATTENDANT_ROLES for r in roles):
        return False
    if not serves_cid or serves_cid == cid:
        return False
    mrow = _fone(
        conn,
        "MATCH (m:Character {id: $m}) RETURN coalesce(m.is_dead, false) "
        "ORDER BY m.id LIMIT 1",
        {"m": serves_cid},
    )
    if not mrow or bool(mrow[0]):
        return False
    return True


def is_noble_lodger(conn, cid) -> bool:
    """True if `cid` is a noble lodger:
      * `is_noble`, OR
      * has a household role whose `household_generator.ROLE_CATALOG` rank is
        `'courtier'` (Household Knight, Lady-in-waiting, Companion, Courtier,
        Physician, Tutor, Advisor, Astrologer, Antiquarian, ...), OR
      * is a lodged noble guest / ward / concubine.
    Never the ruler or consort; never servants or guards."""
    if not cid or conn is None:
        return False
    row = _fone(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN coalesce(c.is_dead, false), coalesce(c.is_noble, false), c.roles "
        "ORDER BY c.id LIMIT 1",
        {"c": cid},
    )
    if not row or bool(row[0]):
        return False
    is_noble = bool(row[1])
    roles = list(row[2] or [])

    if _is_ruler_or_consort(conn, cid):
        return False
    if _is_servant_or_guard_roles(roles):
        return False

    from db.household_generator import ROLE_CATALOG, ROLE_SYNONYMS, role_key_of
    rk = role_key_of(roles)
    if rk:
        cat = ROLE_CATALOG.get(rk) or {}
        if cat.get("rank") == "courtier" or rk in _COURTIER_KEYS:
            return True
    for r in roles:
        sk = ROLE_SYNONYMS.get(str(r).strip().lower())
        if sk and ((ROLE_CATALOG.get(sk) or {}).get("rank") == "courtier" or sk in _COURTIER_KEYS):
            return True

    if _is_lodged_guest(conn, cid):
        return True
    if _is_ward(conn, cid):
        return True
    if _is_concubine(conn, cid):
        return True
    if is_noble:
        return True
    return False


def _char_info(conn, cid):
    has_serves = _has_column(conn, "Character", "serves_cid")
    q = (
        "MATCH (c:Character {id: $c}) "
        "RETURN c.id, c.name, c.gender, coalesce(c.is_dead, false), "
        "coalesce(c.is_noble, false), c.roles, "
        + ("coalesce(c.serves_cid, '') " if has_serves else "'' ")
        + "ORDER BY c.id LIMIT 1"
    )
    row = _fone(conn, q, {"c": cid})
    if not row:
        return None
    from db.household_generator import ROLE_CATALOG, role_key_of
    roles = list(row[5] or [])
    rk = role_key_of(roles)
    cat_rank = (ROLE_CATALOG.get(rk) or {}).get("rank") if rk else None
    if rk == "companion":
        cat_rank = "courtier"
    return {
        "cid": row[0],
        "name": row[1] or "",
        "gender": row[2] or "",
        "dead": bool(row[3]),
        "is_noble": bool(row[4]),
        "roles": roles,
        "role_key": rk,
        "cat_rank": cat_rank,
        "serves_cid": str(row[6] or "").strip(),
    }


def _rank_bucket(info):
    """Rank bucket for pairing like-rank noble lodgers when free rooms run out."""
    if not info:
        return "courtier"
    if info["cat_rank"] == "officer":
        return "officer"
    if info["cat_rank"] == "courtier" or info["role_key"] in _COURTIER_KEYS:
        return "courtier"
    return "noble"


def _is_ruler_kin(conn, cid, fort_id):
    """True when `cid` is close kin / family of the fort's ruler."""
    if not cid or not fort_id:
        return False
    lord_id = _lord_of_fort_safe(conn, fort_id)
    if lord_id:
        if cid == lord_id:
            return True
        if cid in _safe_family_links(conn, lord_id):
            return True
        for sp_id in _safe_spouses_of(conn, lord_id):
            if cid in _safe_family_links(conn, sp_id):
                return True
        try:
            from db import kin
            if cid in _memoised(conn, "close_kin", lord_id, None,
                                lambda: set(kin.close_kin(conn, lord_id))):
                return True
        except Exception:
            pass
    crow = _fone(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles ORDER BY c.id LIMIT 1",
        {"c": cid},
    )
    roles = [str(r).strip().lower() for r in ((crow[0] if crow else None) or [])]
    return any(r in ("heir", "child", "sibling", "parent", "kin", "noble kin") for r in roles)


def _is_solar_room(r_name, r_blob):
    role = str(r_blob.get("room_role") or "").strip().lower()
    pkey = str(r_blob.get("plan_key") or "").strip().lower()
    nl = str(r_name or "").strip().lower()
    if role in _SOLAR_ROLES or pkey in _SOLAR_ROLES:
        return True
    if "solar" in nl or "lord's chamber" in nl or "lord's bedchamber" in nl:
        return True
    return False


def _is_nursery_room(r_name, r_blob):
    role = str(r_blob.get("room_role") or "").strip().lower()
    pkey = str(r_blob.get("plan_key") or "").strip().lower()
    nl = str(r_name or "").strip().lower()
    return (
        role == "nursery"
        or pkey == "nursery"
        or "nursery" in nl
        or "children's chamber" in nl
        or "childrens chamber" in nl
    )


def _is_guest_room(r_name, r_blob):
    role = str(r_blob.get("room_role") or "").strip().lower()
    pkey = str(r_blob.get("plan_key") or "").strip().lower()
    return role in _GUEST_ROLES or pkey.startswith("guest")


def _is_private_candidate_room(r_name, r_blob, is_guest=False):
    """True if this room's role is an eligible private chamber for `lodge`."""
    if _is_solar_room(r_name, r_blob) or _is_nursery_room(r_name, r_blob):
        return False
    if _is_guest_room(r_name, r_blob):
        return bool(is_guest)
    role = str(r_blob.get("room_role") or "").strip().lower()
    if role in _FORBIDDEN_ROLES:
        return False
    if role in _PRIVATE_LODGING_ROLES or role in ("officer_chamber", "family_chamber"):
        return True
    return False


def _keep_room_state(conn, keep_id):
    """Load all Room nodes of `keep_id`, their bed AssetPoints, and their living
    sleepers."""
    rooms = {}
    for rid, rname, rpoly, rz, relev, rblob in _rows(
        conn,
        "MATCH (:LocationNode {id: $kid})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' "
        "RETURN r.id, r.name, r.polygon, r.z_level, r.elevation, r.blob "
        "ORDER BY r.id",
        {"kid": keep_id},
    ):
        blob = _parse_blob(rblob)
        rooms[rid] = {
            "id": rid,
            "name": rname or "",
            "polygon": rpoly or "[]",
            "z": int(rz or 0),
            "elevation": float(relev or 0.0),
            "blob": blob,
            "role": str(blob.get("room_role") or "").strip().lower(),
            "plan_key": str(blob.get("plan_key") or "").strip(),
            "reserved": bool(blob.get("reserved")),
            "owner_cids": [str(x) for x in (blob.get("owner_cids") or []) if x],
            "beds": [],
            "sleepers": [],
        }

    for rid, aid, aname in _rows(
        conn,
        "MATCH (:LocationNode {id: $kid})-[:CONTAINS]->(r:LocationNode)"
        "-[:CONTAINS]->(a:LocationNode) "
        "WHERE r.type = 'Room' AND a.type = 'AssetPoint' "
        "RETURN r.id, a.id, a.name ORDER BY r.id, a.id",
        {"kid": keep_id},
    ):
        if rid in rooms and aname in NOBLE_BED_ASSETS:
            rooms[rid]["beds"].append((aid, aname))

    if _has_table(conn, "SLEEPS_AT"):
        for rid, scid in _rows(
            conn,
            "MATCH (:LocationNode {id: $kid})-[:CONTAINS]->(r:LocationNode)"
            "<-[:SLEEPS_AT]-(c:Character) "
            "WHERE r.type = 'Room' AND coalesce(c.is_dead, false) = false "
            "RETURN r.id, c.id ORDER BY r.id, c.id",
            {"kid": keep_id},
        ):
            if rid in rooms:
                rooms[rid]["sleepers"].append(scid)

    return rooms


def _active_other_owners(conn, owner_cids, exclude_cids, role=None):
    """Return owner ids in `owner_cids` (not in `exclude_cids`) that still hold
    a claim on the room. Synthetic owner ids (not in Character table) are kept
    so probe fixtures with synthetic owner ids (`'ch_other_k'`) are respected;
    Character rows that are dead are ignored. For `officer_chamber`, an owner
    who is dead or not an officer holds no officer claim."""
    out = []
    for oid in owner_cids or []:
        if not oid or oid in exclude_cids:
            continue
        row = _fone(
            conn,
            "MATCH (c:Character {id: $c}) "
            "RETURN coalesce(c.is_dead, false), c.roles ORDER BY c.id LIMIT 1",
            {"c": oid},
        )
        if row is not None:
            if bool(row[0]):
                continue
            if role == "officer_chamber":
                from db.household_generator import ROLE_CATALOG, role_key_of
                rk = role_key_of(row[1] or [])
                if (ROLE_CATALOG.get(rk) or {}).get("rank") != "officer":
                    continue
        out.append(oid)
    return out


def _non_attendant_sleepers(conn, sleeper_cids, exclude_cids=()):
    """Living sleepers in a room excluding `exclude_cids`, infants, and any
    bedside attendant (`Page`, `Handmaid`, `Valet`, `Body Servant`) bound to a
    living master (`serves_cid`)."""
    try:
        infants = _infants_memo(conn, list(sleeper_cids))
    except Exception:
        infants = set()
    out = []
    for scid in sleeper_cids:
        if scid in exclude_cids or scid in infants:
            continue
        info = _char_info(conn, scid)
        if not info or info["dead"]:
            continue
        if _is_bedside_attendant(conn, scid):
            continue
        out.append(scid)
    return out


# Rooms whose beds stand in rows (room_catalog THE BEDS STAND AGAINST THE
# WALLS): one more bed there lengthens a row.
_COMMON_BED_ROLES = frozenset({"servant_dorm", "barracks", "guard_room", "great_hall",
                               "servants_hall", "garrison_quarters", "servants_quarters"})


def _lay_one_bed(fit, rect, bed_asset, outer, avoid, common):
    """Where ONE more bed stands in a room, into `fit`: in a common room
    beside a bed of its rows (room_catalog.extend_row), else head to a wall
    (bed_positions) -- never in the middle of the floor; None when no wall
    has room for it. Returns (x, y, facing) or None."""
    from db.room_catalog import _ROW_BED_NAMES, bed_positions, extend_row
    if common:
        beds = [s for s in fit.placed if s.name in _ROW_BED_NAMES and s.r is None]
        if beds:
            spot = extend_row(fit, bed_asset, beds)
            if spot is not None:
                fit.add(bed_asset, *spot)
                return spot
    laid = bed_positions("common" if common else "canopy_chamber", rect,
                         [[bed_asset, 1]], outer=outer, avoid=avoid, fit=fit)
    if laid:
        _, rx, ry, rfacing = laid[0]
        return rx, ry, rfacing
    return None


def _lay_roll_rack(fit, rect, asset, outer, avoid, common):
    """_place_bed_in_room's `lay` for a Roll Rack (room_catalog.rack_spot):
    (x, y, facing) recorded in `fit`, or None."""
    from db.room_catalog import rack_spot
    spot = rack_spot(fit)
    if spot is not None:
        fit.add(asset, *spot)
    return spot


def _rack_room(name, blob):
    """A room whose rolled pallets go on a Roll Rack by day: a common room
    or a workroom, never a private chamber (an attendant's lone roll keeps
    to its own wall there)."""
    if _is_solar_room(name, blob) or _is_nursery_room(name, blob) or _is_guest_room(name, blob):
        return False
    role = str(blob.get("room_role") or "").strip().lower()
    return role not in _PRIVATE_LODGING_ROLES and role not in ("officer_chamber", "family_chamber")


def ensure_roll_rack(conn, keep_id, room_id, fort_id=None):
    """THE ROLLS ARE PUT AWAY (room_catalog.rack_spot) in a room that has come
    to lay two or more straw pallets since it was built (a visiting train's
    men, the guard room's overflow in the hall, an old save's kitchen): one
    Roll Rack, fitted against a wall by the same footprint law as the beds --
    and a second when it lays more rolls than one rack holds
    (room_catalog.racks_wanted). True when the room has (or now has) a rack."""
    from db.room_catalog import ROLL_RACK, ROLL_RACK_MIN, racks_wanted
    if conn is None or not room_id:
        return False
    row = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.name, r.blob ORDER BY r.id LIMIT 1",
               {"r": room_id})
    if not row or not _rack_room(row[0] or "", _parse_blob(row[1])):
        return False
    names = [n for (n,) in _rows(
        conn,
        "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
        "WHERE a.type = 'AssetPoint' AND a.name IN $n RETURN a.name ORDER BY a.id",
        {"r": room_id, "n": ["Straw Pallet", ROLL_RACK]})]
    have = names.count(ROLL_RACK)
    want = racks_wanted(names.count("Straw Pallet"))
    if have >= want:
        return have > 0
    if names.count("Straw Pallet") < ROLL_RACK_MIN:
        return False
    if fort_id is None:
        fort_id, keep_id = _resolve_fort_and_keep(conn, keep_id)
    for _ in range(want - have):
        if not _place_bed_in_room(conn, keep_id, fort_id, room_id, ROLL_RACK, lay=_lay_roll_rack):
            break
        have += 1
    return have > 0


def ensure_keep_roll_racks(conn, keep_id):
    """ensure_roll_rack for every room of `keep_id`. Returns racks stood."""
    if conn is None or not keep_id:
        return 0
    from db.room_catalog import ROLL_RACK

    def _racks(rid):
        return len(_rows(conn, "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                               "WHERE a.type = 'AssetPoint' AND a.name = $n RETURN a.id",
                         {"r": rid, "n": ROLL_RACK}))
    fort_id, keep_id = _resolve_fort_and_keep(conn, keep_id)
    if not keep_id:
        return 0
    n = 0
    for (rid,) in _rows(
        conn,
        "MATCH (:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
        "WHERE r.type = 'Room' AND a.type = 'AssetPoint' AND a.name = 'Straw Pallet' "
        "RETURN DISTINCT r.id ORDER BY r.id",
        {"k": keep_id},
    ):
        had = _racks(rid)
        ensure_roll_rack(conn, keep_id, rid, fort_id=fort_id)
        n += max(0, _racks(rid) - had)
    return n


def _place_bed_in_room(conn, keep_id, fort_id, room_id, bed_asset="Bed", tag=None,
                       extra_blob=None, lay=None) -> bool:
    """Place ONE `bed_asset` into `room_id` using `room_catalog.Fitter` (the
    footprint law), head to a wall -- in a common room beside its rows.
    Returns True when the bed fits and its `AssetPoint` node is created, or
    False when no clear spot exists. `tag` (a visit's key) is written on the
    AssetPoint as `visit_bed`, so release_visit_beds can take it up again.
    `lay` (fit, rect, asset, outer, avoid, common) -> (x, y, facing) | None
    stands some other piece instead (_lay_roll_rack); default _lay_one_bed."""
    from db.room_catalog import (
        FOOTPRINT,
        INWARD,
        SIDE_OPP,
        Fitter,
        bed_positions,
        keepout_box,
        wall_order,
    )

    rrow = _one(
        conn,
        "MATCH (r:LocationNode {id: $rid}) "
        "RETURN r.name, r.polygon, r.z_level, r.elevation, r.blob, r.x, r.y "
        "ORDER BY r.id LIMIT 1",
        {"rid": room_id},
    )
    if not rrow:
        return False
    _rname, rpoly_str, rz, relev, rblob_str, rx_world, ry_world = rrow
    rblob = _parse_blob(rblob_str)
    plan_key = str(rblob.get("plan_key") or "").strip()
    # a pallet lies beside the room's beds in their row (an attendant's at
    # his master's bedside, a visiting man's at the end of the hall's row)
    common = (str(rblob.get("room_role") or "").strip().lower() in _COMMON_BED_ROLES
              or bed_asset == "Straw Pallet")

    brow = _one(
        conn,
        "MATCH (b:LocationNode {id: $bid}) "
        "RETURN b.local_x, b.local_y, b.elevation, b.blob, b.x, b.y "
        "ORDER BY b.id LIMIT 1",
        {"bid": keep_id},
    )
    b_lx = float(brow[0] or 0.0) if brow and brow[0] is not None else 0.0
    b_ly = float(brow[1] or 0.0) if brow and brow[1] is not None else 0.0
    b_elev = float(brow[2] or relev or 0.0) if brow else float(relev or 0.0)
    b_blob = _parse_blob(brow[3] if brow else "")
    b_wx = float(brow[4] or rx_world or 0.0) if brow else float(rx_world or 0.0)
    b_wy = float(brow[5] or ry_world or 0.0) if brow else float(ry_world or 0.0)
    angle = float(b_blob.get("angle", 0.0) or 0.0)

    existing_assets = _rows(
        conn,
        "MATCH (:LocationNode {id: $rid})-[:CONTAINS]->(a:LocationNode) "
        "WHERE a.type = 'AssetPoint' "
        "RETURN a.name, a.local_x, a.local_y, a.blob ORDER BY a.id",
        {"rid": room_id},
    )

    plan = None
    plan_r = None
    keep_lx = b_lx
    keep_ly = b_ly
    if fort_id and plan_key:
        try:
            from shapely import affinity
            from shapely.geometry import Polygon
            from db import castle_plan
            plan = castle_plan.load_cached_plan(fort_id)
            if plan and isinstance(plan.get("rooms"), list):
                cand_r = next((r for r in plan["rooms"] if r.get("key") == plan_key), None)
                if cand_r is not None:
                    anchor_default = float(plan.get("grounds_size") or 100.0) / 2.0
                    keep_lx = b_lx if abs(b_lx) > 1e-6 else float(b_blob.get("local_x", anchor_default))
                    keep_ly = b_ly if abs(b_ly) > 1e-6 else float(b_blob.get("local_y", anchor_default))
                    poly_rings = json.loads(rpoly_str or "[]")
                    if poly_rings and len(poly_rings[0]) >= 3:
                        db_poly = Polygon(poly_rings[0])
                        p_shape = affinity.rotate(
                            castle_plan._plan_shape(cand_r), angle, origin=(0, 0), use_radians=False
                        )
                        if abs(db_poly.area - p_shape.area) <= 1.0:
                            plan_r = cand_r
                            keep_lx = float(db_poly.centroid.x - p_shape.centroid.x)
                            keep_ly = float(db_poly.centroid.y - p_shape.centroid.y)
        except Exception:
            plan = None
            plan_r = None

    if plan is not None and plan_r is not None:
        from db import castle_plan
        from db.castle_grammar import geometry as _geo

        try:
            from db.keep_dims import _Classes
            wall_classes = _Classes(plan)
        except Exception:
            wall_classes = None

        rect = castle_plan._furnish_rect(plan_r, plan_r["rect"], wall_classes)
        keepouts_by_room = castle_plan._door_keepouts_by_room(plan)
        door_pts_by_room = castle_plan._door_points_by_room(plan)
        keepouts = castle_plan._local_keepouts(
            plan_r, plan_r["rect"], keepouts_by_room.get(plan_key, ())
        )
        avoid = castle_plan._room_door_pts(plan_r, rect, door_pts_by_room)
        fit = Fitter(rect, keepouts)

        th_inv = math.radians(-angle)
        ca_inv, sa_inv = math.cos(th_inv), math.sin(th_inv)
        r_yaw = float(plan_r.get("yaw", 0.0) or 0.0)
        r_pivot = plan_r.get("pivot") or (
            (plan_r["rect"][0] + plan_r["rect"][2]) / 2.0,
            (plan_r["rect"][1] + plan_r["rect"][3]) / 2.0,
        )
        ry_inv = math.radians(-r_yaw)
        cry, sry = math.cos(ry_inv), math.sin(ry_inv)

        for aname, alx, aly, ablob_s in existing_assets:
            if aname not in FOOTPRINT:
                continue
            dx = float(alx or 0.0) - keep_lx
            dy = float(aly or 0.0) - keep_ly
            px = dx * ca_inv - dy * sa_inv
            py = dx * sa_inv + dy * ca_inv
            ablob = _parse_blob(ablob_s)
            fc = None
            if "yaw" in ablob and ablob["yaw"] is not None:
                ayaw = float(ablob["yaw"])
                lfx, lfy = math.sin(ayaw), math.cos(ayaw)
                pfx = lfx * ca_inv - lfy * sa_inv
                pfy = lfx * sa_inv + lfy * ca_inv
                if abs(r_yaw) > 1e-9:
                    fc = (pfx * cry - pfy * sry, pfx * sry + pfy * cry)
                else:
                    fc = (pfx, pfy)
            if abs(r_yaw) > 1e-9:
                ddx, ddy = px - float(r_pivot[0]), py - float(r_pivot[1])
                lx = float(r_pivot[0]) + ddx * cry - ddy * sry
                ly = float(r_pivot[1]) + ddx * sry + ddy * cry
            else:
                lx, ly = px, py
            fit.add(aname, lx, ly, fc)

        outer = plan_r.get("outer", "N")
        if outer not in ("N", "S", "E", "W"):
            outer = "N"
        placed_spot = (lay or _lay_one_bed)(fit, rect, bed_asset, outer, avoid, common)

        if placed_spot is None:
            return False

        rx, ry, rfacing = placed_spot
        if _geo.has_shape(plan_r):
            px, py = _geo.local_to_plan(plan_r, rx, ry)
            pfacing = (
                _geo.rotate_vec(plan_r, rfacing[0], rfacing[1])
                if rfacing is not None else (0.0, -1.0)
            )
        else:
            px, py = rx, ry
            pfacing = rfacing if rfacing is not None else (0.0, -1.0)

        th = math.radians(angle)
        ca, sa = math.cos(th), math.sin(th)
        final_lx = keep_lx + px * ca - py * sa
        final_ly = keep_ly + px * sa + py * ca
        fdx = pfacing[0] * ca - pfacing[1] * sa
        fdy = pfacing[0] * sa + pfacing[1] * ca
        final_yaw = math.atan2(fdx, fdy)
        wx = keep_lx * 0.015 if abs(b_wx) < 1e-9 else b_wx
        wy = keep_ly * 0.015 if abs(b_wy) < 1e-9 else b_wy
    else:
        # Layout-frame fallback when no cached plan matches `plan_key`.
        ring = []
        try:
            parsed = json.loads(rpoly_str or "[]")
            if parsed and isinstance(parsed[0], list):
                ring = [(float(p[0]), float(p[1])) for p in parsed[0] if len(p) >= 2]
        except Exception:
            ring = []

        if len(ring) >= 3:
            xs = [p[0] for p in ring]
            ys = [p[1] for p in ring]
            x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
            if len(ring) > 5:
                # Polygon/drum room: use inscribed square around centroid
                cx = (x1 + x2) / 2.0
                cy = (y1 + y2) / 2.0
                apothem = min(x2 - x1, y2 - y1) / 2.0
                half = max(1.5, apothem / math.sqrt(2.0) - 0.1)
                rect = [cx - half, cy - half, cx + half, cy + half]
            else:
                rect = [x1, y1, x2, y2]
        else:
            rect = [b_lx - 2.5, b_ly - 2.5, b_lx + 2.5, b_ly + 2.5]

        cx = (rect[0] + rect[2]) / 2.0
        cy = (rect[1] + rect[3]) / 2.0
        keepouts = []
        avoid = []
        for dpath_s, dkind in _rows(
            conn,
            "MATCH (:LocationNode {id: $rid})-[e:CONNECTS_TO]->(:LocationNode) "
            "RETURN e.path, e.kind ORDER BY e.path",
            {"rid": room_id},
        ):
            if not dpath_s:
                continue
            try:
                pts = json.loads(dpath_s)
                if pts and len(pts[0]) >= 2:
                    dx, dy = float(pts[0][0]), float(pts[0][1])
                    from db.castle_grammar import doors as _doors
                    hw = _doors.half_w(dkind or "normal") + 0.3
                    cr = _doors.clear_r(dkind or "normal")
                    vnx, vny = cx - dx, cy - dy
                    vlen = math.hypot(vnx, vny) or 1.0
                    keepouts.append(
                        keepout_box(dx, dy, vnx / vlen, vny / vlen, hw, cr, opening_hw=hw - 0.3)
                    )
                    avoid.append((dx, dy, cr))
            except Exception:
                pass

        fit = Fitter(rect, keepouts)
        for aname, alx, aly, ablob_s in existing_assets:
            if aname not in FOOTPRINT:
                continue
            ablob = _parse_blob(ablob_s)
            fc = None
            if "yaw" in ablob and ablob["yaw"] is not None:
                ayaw = float(ablob["yaw"])
                fc = (math.sin(ayaw), math.cos(ayaw))
            fit.add(aname, float(alx or 0.0), float(aly or 0.0), fc)

        placed_spot = (lay or _lay_one_bed)(fit, rect, bed_asset, "N", avoid, common)
        if placed_spot is None:
            return False

        final_lx, final_ly, rfacing = placed_spot
        rfacing = rfacing if rfacing is not None else (0.0, -1.0)
        final_yaw = math.atan2(rfacing[0], rfacing[1])
        wx, wy = b_wx, b_wy

    aid = f"loc_{uuid.uuid4()}"
    conn.execute(
        "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', "
        "x: $wx, y: $wy, elevation: $elev, local_x: $lx, local_y: $ly, "
        "width: 0.0, height: 0.0, z_level: $z, polygon: '[]', "
        "footprint: '', blob: $blob, visual_buildings: '', visual_roads: ''})",
        {
            "id": aid,
            "n": str(bed_asset),
            "wx": float(wx),
            "wy": float(wy),
            "elev": float(b_elev),
            "lx": float(final_lx),
            "ly": float(final_ly),
            "z": int(rz or 0),
            "blob": json.dumps(dict({"yaw": float(final_yaw)},
                                    **({"visit_bed": str(tag)} if tag else {}),
                                    **(extra_blob or {}))),
        },
    )
    conn.execute(
        "MATCH (r:LocationNode {id: $rid}), (a:LocationNode {id: $aid}) "
        "CREATE (r)-[:CONTAINS]->(a)",
        {"rid": room_id, "aid": aid},
    )
    if bed_asset == "Straw Pallet":
        # the room's second pallet brings its Roll Rack (THE ROLLS ARE PUT AWAY)
        try:
            ensure_roll_rack(conn, keep_id, room_id, fort_id=fort_id)
        except Exception as exc:
            print(f"[lodging] roll rack for {room_id} skipped: {exc}")
    return True


def _write_sleeps_at_and_owners(conn, cid, keep_id, target_rid, new_owners):
    """Set `(cid)-[:SLEEPS_AT]->(target_rid)`, un-reserve `target_rid`, update
    its `owner_cids` to `new_owners`, and remove `cid` from `owner_cids` of any
    other room in `keep_id`."""
    from db.sleep_assign import ensure_schema as _ensure_sleep_schema
    _ensure_sleep_schema(conn)

    # Remove cid from any other room's owner_cids in keep_id
    for rid, rblob_s in _rows(
        conn,
        "MATCH (:LocationNode {id: $kid})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' AND r.id <> $trid "
        "RETURN r.id, r.blob ORDER BY r.id",
        {"kid": keep_id, "trid": target_rid},
    ):
        rblob = _parse_blob(rblob_s)
        owners = [str(x) for x in (rblob.get("owner_cids") or []) if x]
        if cid in owners:
            rblob["owner_cids"] = [x for x in owners if x != cid]
            # If a guest_chamber now has no owners and no sleepers, restore reserved: True
            if _is_guest_room("", rblob) and not rblob["owner_cids"]:
                srow = _one(
                    conn,
                    "MATCH (c:Character)-[:SLEEPS_AT]->(:LocationNode {id: $rid}) "
                    "WHERE coalesce(c.is_dead, false) = false "
                    "RETURN c.id ORDER BY c.id LIMIT 1",
                    {"rid": rid},
                )
                if not srow:
                    rblob["reserved"] = True
            conn.execute(
                "MATCH (r:LocationNode {id: $rid}) SET r.blob = $b",
                {"rid": rid, "b": json.dumps(rblob)},
            )

    # Update target_rid's blob (un-reserve + set owner_cids)
    trow = _one(
        conn,
        "MATCH (r:LocationNode {id: $rid}) RETURN r.blob ORDER BY r.id LIMIT 1",
        {"rid": target_rid},
    )
    tblob = _parse_blob(trow[0] if trow else "")
    tblob.pop("reserved", None)
    dedup_owners = []
    for o in new_owners:
        if o and o not in dedup_owners:
            dedup_owners.append(str(o))
    tblob["owner_cids"] = dedup_owners
    conn.execute(
        "MATCH (r:LocationNode {id: $rid}) SET r.blob = $b",
        {"rid": target_rid, "b": json.dumps(tblob)},
    )

    # Update SLEEPS_AT edge
    cur = _one(
        conn,
        "MATCH (:Character {id: $cid})-[:SLEEPS_AT]->(r:LocationNode) "
        "RETURN r.id ORDER BY r.id LIMIT 1",
        {"cid": cid},
    )
    if not cur or cur[0] != target_rid:
        conn.execute(
            "MATCH (:Character {id: $cid})-[s:SLEEPS_AT]->(:LocationNode) DELETE s",
            {"cid": cid},
        )
        conn.execute(
            "MATCH (c:Character {id: $cid}), (r:LocationNode {id: $rid}) "
            "CREATE (c)-[:SLEEPS_AT]->(r)",
            {"cid": cid, "rid": target_rid},
        )
        # Keep any bound bedside attendant (Page / Handmaid) anchored to their
        # master's new chamber immediately.
        if _has_column(conn, "Character", "serves_cid"):
            for att_id, att_roles in _rows(
                conn,
                "MATCH (a:Character) "
                "WHERE coalesce(a.serves_cid, '') = $cid "
                "AND coalesce(a.is_dead, false) = false "
                "RETURN a.id, a.roles ORDER BY a.id",
                {"cid": cid},
            ):
                if any(r in _ATTENDANT_ROLES for r in (att_roles or [])):
                    conn.execute(
                        "MATCH (:Character {id: $aid})-[s:SLEEPS_AT]->(:LocationNode) DELETE s",
                        {"aid": att_id},
                    )
                    conn.execute(
                        "MATCH (a:Character {id: $aid}), (r:LocationNode {id: $rid}) "
                        "CREATE (a)-[:SLEEPS_AT]->(r)",
                        {"aid": att_id, "rid": target_rid},
                    )
    return target_rid


# THE GUEST RESERVE (user, 11-05): every castle always keeps at least this
# many of its spare rooms (its guest chambers and its unclaimed lodgings,
# tower rooms included) FREE for guests. Only the spare rooms beyond the
# reserve are divided among the household, by rank; a castle with this many
# or fewer keeps them all for guests and hands none out.
GUEST_RESERVE = 4


def _is_pool_room(rm):
    """A SPARE room: a guest chamber or a lodging (the rooms the reserve is
    counted in), never an officer's or a family chamber, a nursery or the
    solar."""
    if _is_nursery_room(rm["name"], rm["blob"]) or _is_solar_room(rm["name"], rm["blob"]):
        return False
    return _is_guest_room(rm["name"], rm["blob"]) or rm["role"] in _PRIVATE_LODGING_ROLES


def _room_is_free(conn, rm, exclude=()):
    """No living non-attendant sleeper and no other active owner but
    `exclude` (the asker and his spouse)."""
    exclude = set(exclude)
    if _non_attendant_sleepers(conn, rm["sleepers"], exclude):
        return False
    if _active_other_owners(conn, rm["owner_cids"], exclude, role=rm["role"]):
        return False
    return True


def _free_pool(conn, rooms, exclude=()):
    """The free spare rooms of a keep (THE GUEST RESERVE), room-id order."""
    return [rid for rid in sorted(rooms)
            if _is_pool_room(rooms[rid]) and _room_is_free(conn, rooms[rid], exclude)]


def _household_may_take(conn, rooms, rid, exclude=()):
    """True when a household member may take room `rid`: any free private
    room that is not spare, and a spare room only while taking it leaves
    GUEST_RESERVE spare rooms free."""
    rm = rooms[rid]
    if not _is_pool_room(rm):
        return True
    pool = _free_pool(conn, rooms, exclude)
    return rid in pool and len(pool) - 1 >= GUEST_RESERVE


def _give_guest_room_to_household(conn, rid):
    """A spare guest chamber beyond the reserve becomes a household member's
    lodging: its role turns `lodging` (remembered as `was_guest_chamber`), so
    the visits' guest-room pick and the reserve count read it rightly."""
    row = _one(conn, "MATCH (r:LocationNode {id: $rid}) RETURN r.blob ORDER BY r.id LIMIT 1",
               {"rid": rid})
    blob = _parse_blob(row[0] if row else "")
    if str(blob.get("room_role") or "").lower() in _GUEST_ROLES:
        blob["was_guest_chamber"] = True
        blob["room_role"] = "lodging"
        blob.pop("reserved", None)
        conn.execute("MATCH (r:LocationNode {id: $rid}) SET r.blob = $b",
                     {"rid": rid, "b": json.dumps(blob)})


def _has_any_free_private_room(conn, keep_id, rooms=None):
    """True when `keep_id` has a private room a household member may take: a
    free officer's or family chamber, or a spare room beyond THE GUEST
    RESERVE (never the solar, a nursery or a workroom)."""
    if rooms is None:
        rooms = _keep_room_state(conn, keep_id)
    pool = _free_pool(conn, rooms)
    if len(pool) > GUEST_RESERVE:
        return True
    for rid in sorted(rooms):
        rm = rooms[rid]
        if _is_pool_room(rm):
            continue
        if not _is_private_candidate_room(rm["name"], rm["blob"], is_guest=False):
            continue
        if _room_is_free(conn, rm):
            return True
    return False


_GARRISON_ROLES = ("guard_room", "barracks", "garrison_quarters")
_DORM_ROLES = ("servant_dorm", "servants_quarters")
_HALL_ROLES = ("great_hall", "servants_hall")


def bed_visitor_common(conn, cid, keep_id, tag, garrison_first=False):
    """A visiting lord's man (a guard, a knight, a companion) gets a COMMON
    bed in the keep he is lodged in: a free bed in a guard room, barracks or
    dorm (the garrison's rooms first for a guard or a knight), else a pallet
    laid at the end of a row along the hall's wall, tagged `tag` so
    release_visit_beds takes it up when the party rides home. Writes his
    SLEEPS_AT; returns the room id or None (the keep has no room at all)."""
    if conn is None or not cid or not keep_id:
        return None
    from db.sleep_assign import BED_CAPACITY, ensure_schema as _ens
    _ens(conn)
    rooms = _keep_room_state(conn, keep_id)
    if not rooms:
        return None
    fort_id, _k = _resolve_fort_and_keep(conn, keep_id)
    cap = {}
    for (rid, aname) in _rows(
        conn,
        "MATCH (:LocationNode {id: $kid})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
        "WHERE r.type = 'Room' AND a.type = 'AssetPoint' AND a.name IN $beds "
        "RETURN r.id, a.name ORDER BY r.id, a.id",
        {"kid": keep_id, "beds": list(BED_CAPACITY)},
    ):
        cap[rid] = cap.get(rid, 0) + BED_CAPACITY.get(aname, 1)
    order = (_GARRISON_ROLES + _DORM_ROLES) if garrison_first else (_DORM_ROLES + _GARRISON_ROLES)
    target = None
    for role in order:
        for rid in sorted(rooms):
            rm = rooms[rid]
            if rm["role"] != role or rm["reserved"]:
                continue
            if cid in rm["sleepers"]:
                return rid
            if cap.get(rid, 0) - len(rm["sleepers"]) > 0:
                target = rid
                break
        if target:
            break
    if target is None:
        for role in _HALL_ROLES:
            for rid in sorted(rooms):
                if rooms[rid]["role"] == role and _place_bed_in_room(
                        conn, keep_id, fort_id, rid, "Straw Pallet", tag=tag):
                    target = rid
                    break
            if target:
                break
    if target is None:
        # the hall's walls hold no more pallets: the keep is full, and he
        # sleeps in the hall's rushes as an overflowing household always has
        target = next((rid for role in _HALL_ROLES for rid in sorted(rooms)
                       if rooms[rid]["role"] == role), None)
    if target is None:
        return None
    conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                 "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": cid, "r": target})
    return target


# A keep built before THE BEDS STAND AGAINST THE WALLS keeps the furniture it
# was built with (its plan is cached, its AssetPoints written), so a save's own
# castle never showed the new rows (user, 11-05 A/B: "I see no difference
# here"). Its common rooms' beds are laid again ONCE, rows along the walls;
# a keep is stamped `bed_rows_v` when done.
# v2 (castle-beds round 3): a guard room keeps its table and chair, so it may
# stand fewer bunks than its plan gave it (castle_plan THE GUARD'S TABLE
# KEEPS ITS FLOOR); the guards its bunks no longer hold are re-homed
# (rehome_guard_overflow). A keep built since v1 is stamped 1 and so gets
# this pass once too: its plan may have been fitted before the table rule.
# v3 (castle-beds round 4, THE ROLLS ARE PUT AWAY): every room laying two or
# more straw pallets stands its Roll Rack (ensure_keep_roll_racks). A keep
# already at v2 takes only that; an older one is re-laid first (the relay
# itself lays the plan's racks, castle_plan._furnish_rooms).
# v4 (castle-beds, last pass): a room of more rolls than one rack holds
# stands a second (room_catalog.racks_wanted). A keep at v2 or v3 takes only
# ensure_keep_roll_racks, which stands what is missing and nothing else.
BED_ROWS_VERSION = 4
_RACKS_ONLY_FROM = (2, 3)       # the stamps that need no relay first
_RELAY_BED_NAMES = ("Bunk Bed", "Cot", "Bed", "Straw Pallet", "Trundle Bed")


def relay_common_beds(conn, keep_id):
    """Furnish `keep_id`'s common rooms (dorms, barracks, guard rooms, the
    halls) again from the keep's cached plan, exactly as a keep built today
    is furnished (castle_plan._furnish_rooms for those rooms alone, lights
    left as they hang): the beds in rows head to the walls, the room's own
    furniture fitted round them. The pieces that pass lays are replaced;
    attendants' and visitors' pallets, the lights and anything else are
    left. A room whose outline no longer matches its plan is not touched.
    Returns the rooms re-furnished."""
    import math as _m
    from shapely import affinity
    from shapely.geometry import Point, Polygon
    from db import castle_plan

    fort_id, keep_id = _resolve_fort_and_keep(conn, keep_id)
    if not keep_id or not fort_id:
        return 0
    plan = castle_plan.load_cached_plan(fort_id)
    if not plan or not isinstance(plan.get("rooms"), list):
        return -1           # no plan to lay from (yet): try again another boot
    brow = _one(conn, "MATCH (b:LocationNode {id: $b}) RETURN b.local_x, b.local_y, b.elevation, "
                      "b.blob, b.x, b.y ORDER BY b.id LIMIT 1", {"b": keep_id})
    if not brow:
        return 0
    bblob = _parse_blob(brow[3])
    angle = float(bblob.get("angle", 0.0) or 0.0)
    lx0 = float(brow[0]) if brow[0] is not None and abs(float(brow[0])) > 1e-6 else float(bblob.get("local_x", 0.0) or 0.0)
    ly0 = float(brow[1]) if brow[1] is not None and abs(float(brow[1])) > 1e-6 else float(bblob.get("local_y", 0.0) or 0.0)
    elev = float(brow[2] or 0.0)
    wx, wy = float(brow[4] or lx0 * 0.015), float(brow[5] or ly0 * 0.015)

    def to_layout(px, py):
        p = affinity.translate(affinity.rotate(Point(px, py), angle, origin=(0, 0), use_radians=False),
                               xoff=lx0, yoff=ly0)
        return float(p.x), float(p.y)

    rooms = _keep_room_state(conn, keep_id)
    by_key = {r.get("key"): r for r in plan["rooms"]}
    targets = {}
    for rid, rm in rooms.items():
        if rm["role"] not in _COMMON_BED_ROLES:
            continue
        pr = by_key.get(rm["plan_key"])
        if pr is None or not pr.get("beds"):
            continue
        try:
            db_poly = Polygon(json.loads(rm["polygon"] or "[]")[0])
            p_shape = affinity.translate(affinity.rotate(castle_plan._plan_shape(pr), angle, origin=(0, 0),
                                                         use_radians=False), xoff=lx0, yoff=ly0)
            if db_poly.centroid.distance(p_shape.centroid) > 0.5 or abs(db_poly.area - p_shape.area) > 1.0:
                continue
        except Exception:
            continue
        targets[rm["plan_key"]] = rid
    if not targets:
        return 0
    pieces = {}

    def emit(name, x, y, z, room_key, facing=None):
        pieces.setdefault(room_key, []).append((name, float(x), float(y), int(z), facing))

    castle_plan._furnish_rooms(plan, lambda k: k, castle_plan._door_points_by_room(plan), emit,
                               castle_plan._MidDraws(), only=set(targets), lights=False)
    n = 0
    for key, rid in targets.items():
        laid = pieces.get(key) or []
        names = {nm for nm, *_ in laid}
        # (a guard room may now stand its table and no bunk at all: its old
        # bunks are taken up all the same, the guards re-homed after)
        guard = by_key[key].get("kind") == "guard_room" and "Table" in names
        if not guard and not any(nm in _RELAY_BED_NAMES for nm in names):
            continue
        if guard:
            names |= set(_RELAY_BED_NAMES)
        for aid, aname, ablob in _rows(
            conn,
            "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' RETURN a.id, a.name, a.blob ORDER BY a.id",
            {"r": rid},
        ):
            b = _parse_blob(ablob)
            if b.get("valet") or b.get("visit_bed") or b.get("overflow") or aname not in names:
                continue
            conn.execute("MATCH (a:LocationNode {id: $a}) DETACH DELETE a", {"a": aid})
        for nm, px, py, z, facing in laid:
            llx, lly = to_layout(px, py)
            blob = {}
            if facing is not None:
                th = _m.radians(angle)
                fdx = facing[0] * _m.cos(th) - facing[1] * _m.sin(th)
                fdy = facing[0] * _m.sin(th) + facing[1] * _m.cos(th)
                blob["yaw"] = _m.atan2(fdx, fdy)
            aid = f"loc_{uuid.uuid4()}"
            conn.execute(
                "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', x: $x, y: $y, "
                "elevation: $e, local_x: $lx, local_y: $ly, width: 0.0, height: 0.0, z_level: $z, "
                "polygon: '[]', footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
                {"id": aid, "n": nm, "x": wx, "y": wy, "e": elev, "lx": llx, "ly": lly,
                 "z": int(z), "b": json.dumps(blob)})
            conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
                         "CREATE (r)-[:CONTAINS]->(a)", {"r": rid, "a": aid})
        n += 1
    return n


def rehome_guard_overflow(conn, keep_id):
    """A built keep's guard room that now stands fewer bunks than it has
    sleepers (THE GUARD'S TABLE KEEPS ITS FLOOR, castle_plan) sends the guards
    its bunks no longer hold where THE SLEEPERS FIT sends a new castle's: a
    free bed in a barracks or another guard room (never a dorm), else a
    pallet at the end of a row along a hall's wall (stamped `overflow`, kept by any
    later relay_common_beds). The captain of the guard, a bedside attendant
    and a babe in arms stay. Returns the guards moved."""
    if conn is None or not keep_id:
        return 0
    from db.sleep_assign import BED_CAPACITY
    rooms = _keep_room_state(conn, keep_id)
    if not rooms:
        return 0
    fort_id, _k = _resolve_fort_and_keep(conn, keep_id)
    cap = {}
    for (rid, aname) in _rows(
        conn,
        "MATCH (:LocationNode {id: $kid})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
        "WHERE r.type = 'Room' AND a.type = 'AssetPoint' AND a.name IN $beds "
        "RETURN r.id, a.name ORDER BY r.id, a.id",
        {"kid": keep_id, "beds": list(BED_CAPACITY)},
    ):
        cap[rid] = cap.get(rid, 0) + BED_CAPACITY.get(aname, 1)
    try:
        from db.sleep_assign import _infants_among
    except Exception:
        _infants_among = None
    moved = 0
    for src in sorted(rooms):
        rm = rooms[src]
        if rm["role"] != "guard_room":
            continue
        over = len(rm["sleepers"]) - cap.get(src, 0)
        if over <= 0:
            continue
        infants = set(_infants_among(conn, list(rm["sleepers"]))) if _infants_among else set()
        movable = []
        for cid in sorted(rm["sleepers"], reverse=True):
            if cid in infants or _is_bedside_attendant(conn, cid):
                continue
            roles = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
            if roles and any("captain" in str(x).lower() for x in (roles[0] or [])):
                continue
            movable.append(cid)
        for cid in movable[:over]:
            target = None
            for role in _GARRISON_ROLES:     # (never a dorm: castle_plan _SLEEP_SPILL)
                for rid in sorted(rooms):
                    t = rooms[rid]
                    if rid == src or t["role"] != role or t["reserved"]:
                        continue
                    if cap.get(rid, 0) - len(t["sleepers"]) > 0:
                        target = rid
                        break
                if target:
                    break
            if target is None:
                for role in _HALL_ROLES:
                    for rid in sorted(rooms):
                        if rooms[rid]["role"] == role and _place_bed_in_room(
                                conn, keep_id, fort_id, rid, "Straw Pallet",
                                extra_blob={"overflow": True}):
                            target = rid
                            cap[rid] = cap.get(rid, 0) + 1
                            break
                    if target:
                        break
            if target is None:
                break           # the keep has no floor left: he keeps his room
            conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                         "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": cid, "r": target})
            # the rooms' owner_cids are the record every building serve
            # re-writes SLEEPS_AT from (castle_household_assign): move him
            # there too, or the next serve deals him back to the guard room
            for rid_, add in ((src, False), (target, True)):
                b_ = rooms[rid_]["blob"]
                owners_ = [str(x) for x in (b_.get("owner_cids") or []) if x and str(x) != cid]
                if add:
                    owners_.append(cid)
                b_["owner_cids"] = owners_
                conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                             {"r": rid_, "b": json.dumps(b_)})
            rm["sleepers"].remove(cid)
            rooms[target]["sleepers"].append(cid)
            moved += 1
    return moved


def ensure_world_bed_rows(conn) -> int:
    """World doctor helper: relay_common_beds once per materialised keep
    (stamped `bed_rows_v` on the keep Structure). Returns keeps re-laid."""
    if conn is None:
        return 0
    done = 0
    for keep_id, bblob_s in _rows(
        conn,
        "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode) "
        "WHERE f.type = 'Fortification' AND b.type = 'Structure' "
        "RETURN DISTINCT b.id, b.blob ORDER BY b.id",
    ):
        bblob = _parse_blob(bblob_s)
        if bblob.get("bed_rows_v") == BED_ROWS_VERSION:
            continue
        if not _one(conn, "MATCH (:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
                          "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"b": keep_id}):
            continue
        try:
            if bblob.get("bed_rows_v") not in _RACKS_ONLY_FROM:
                if relay_common_beds(conn, keep_id) < 0:
                    continue
                rehome_guard_overflow(conn, keep_id)
            ensure_keep_roll_racks(conn, keep_id)
        except Exception as exc:
            print(f"[lodging] bed rows for {keep_id} skipped: {exc}")
            continue
        brow = _one(conn, "MATCH (b:LocationNode {id: $b}) RETURN b.blob ORDER BY b.id LIMIT 1",
                    {"b": keep_id})
        bblob = _parse_blob(brow[0] if brow else "")
        bblob["bed_rows_v"] = BED_ROWS_VERSION
        conn.execute("MATCH (b:LocationNode {id: $b}) SET b.blob = $v",
                     {"b": keep_id, "v": json.dumps(bblob)})
        done += 1
    return done


def release_visit_beds(conn, tag):
    """Take up the pallets laid for a visiting party (`visit_bed` = `tag`),
    and take down any Roll Racks those rooms no longer need (racks_wanted).
    Returns how many beds were taken up."""
    if conn is None or not tag:
        return 0
    n = 0
    seen_aids = set()
    touched = set()
    for (aid, ablob, rid) in _rows(
        conn,
        "MATCH (a:LocationNode) WHERE a.type = 'AssetPoint' AND a.blob CONTAINS $t "
        "OPTIONAL MATCH (r:LocationNode {type: 'Room'})-[:CONTAINS]->(a) "
        "RETURN a.id, a.blob, r.id ORDER BY a.id, r.id",
        {"t": str(tag)},
    ):
        if aid in seen_aids:
            continue
        if _parse_blob(ablob).get("visit_bed") != str(tag):
            continue
        seen_aids.add(aid)
        conn.execute("MATCH (a:LocationNode {id: $a}) DETACH DELETE a", {"a": aid})
        if rid:
            touched.add(rid)
        n += 1
    if touched:
        from db.room_catalog import ROLL_RACK, racks_wanted
        for rid in sorted(touched):
            racks, pallets = [], 0
            for (aid, aname) in _rows(
                conn,
                "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                "WHERE a.type = 'AssetPoint' AND a.name IN $n "
                "RETURN a.id, a.name ORDER BY a.id DESC",
                {"r": rid, "n": ["Straw Pallet", ROLL_RACK]},
            ):
                if aname == ROLL_RACK:
                    racks.append(aid)
                else:
                    pallets += 1
            excess = len(racks) - racks_wanted(pallets)
            for aid in racks[:max(0, excess)]:
                conn.execute("MATCH (a:LocationNode {id: $a}) DETACH DELETE a", {"a": aid})
    return n


def _rank_order(conn, cid, fort_id):
    """A household member's place in the queue for rooms (user, 11-05:
    "nobles first, then knights/courtiers"): 0 an officer (his own chamber),
    1 the ruler's kin or concubine, 2 another noble, 3 a knight, courtier or
    any other lodger. Lower is first."""
    info = _char_info(conn, cid)
    if info and info["cat_rank"] == "officer":
        return 0
    if _is_ruler_kin(conn, cid, fort_id) or _is_concubine(conn, cid):
        return 1
    if info and info["is_noble"] and not (
            info["cat_rank"] == "courtier" or info["role_key"] in _COURTIER_KEYS):
        return 2
    return 3


def _lone_resident(conn, rm, fort_id):
    """The one resident household lodger sleeping alone in lodging `rm`
    (no spouse with him, not a guest, not the ruler or consort), or None."""
    if rm["role"] not in _PRIVATE_LODGING_ROLES:
        return None
    occ = _non_attendant_sleepers(conn, rm["sleepers"])
    if len(occ) != 1:
        return None
    rid_cid = occ[0]
    if _is_lodged_guest(conn, rid_cid, fort_id) or _is_ruler_or_consort(conn, rid_cid, fort_id):
        return None
    if not is_noble_lodger(conn, rid_cid):
        return None
    return rid_cid


def _lend_room_to_guest(conn, guest, keep_id, fort_id):
    """A guest finds no free room: the LOWEST-ranked resident lodger who
    sleeps alone moves in with a resident of his own sex (a second bed laid
    against a wall for him), and the guest has his room for the stay; the
    room records `lent_to` / `lent_from` so return_lent_rooms gives it back.
    Returns the room id, or None (nobody can double up: the keep is full)."""
    rooms = _keep_room_state(conn, keep_id)
    lone = {}
    for rid in sorted(rooms):
        if rooms[rid]["blob"].get("lent_to"):
            continue
        who = _lone_resident(conn, rooms[rid], fort_id)
        if who and who != guest:
            lone[rid] = who
    order = sorted(lone.items(), key=lambda kv: (-_rank_order(conn, kv[1], fort_id),
                                                 rooms[kv[0]]["plan_key"], kv[0]))
    for rid, d in order:
        d_info = _char_info(conn, d)
        if not d_info:
            continue
        mates = []
        for rid2, p in lone.items():
            if rid2 == rid:
                continue
            p_info = _char_info(conn, p)
            if not p_info or (d_info["gender"] and p_info["gender"]
                              and p_info["gender"] != d_info["gender"]):
                continue
            mates.append((0 if _rank_bucket(p_info) == _rank_bucket(d_info) else 1,
                          0 if len(rooms[rid2]["beds"]) >= 2 else 1, rid2, p))
        for _sr, _hb, rid2, p in sorted(mates):
            if len(rooms[rid2]["beds"]) < 2 and not _place_bed_in_room(
                    conn, keep_id, fort_id, rid2, "Bed"):
                continue
            _write_sleeps_at_and_owners(conn, d, keep_id, rid2, [p, d])
            _write_sleeps_at_and_owners(conn, guest, keep_id, rid, [guest])
            row = _one(conn, "MATCH (r:LocationNode {id: $rid}) RETURN r.blob ORDER BY r.id LIMIT 1",
                       {"rid": rid})
            blob = _parse_blob(row[0] if row else "")
            blob["lent_to"] = guest
            blob["lent_from"] = [d]
            conn.execute("MATCH (r:LocationNode {id: $rid}) SET r.blob = $b",
                         {"rid": rid, "b": json.dumps(blob)})
            print(f"[lodging] {d} doubles up with {p} while guest {guest} has his room")
            return rid
    return None


def return_lent_rooms(conn, guest):
    """The guest rode home: every room lent to him goes back to the resident
    who doubled up for the stay (he sleeps in it again and owns it). Returns
    the number of rooms given back."""
    if conn is None or not guest:
        return 0
    n = 0
    for rid, rblob_s in _rows(
        conn,
        "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.blob CONTAINS $g "
        "RETURN r.id, r.blob ORDER BY r.id",
        {"g": str(guest)},
    ):
        blob = _parse_blob(rblob_s)
        if blob.get("lent_to") != guest:
            continue
        krow = _one(conn, "MATCH (k:LocationNode)-[:CONTAINS]->(:LocationNode {id: $rid}) "
                          "RETURN k.id ORDER BY k.id LIMIT 1", {"rid": rid})
        back = [d for d in (blob.get("lent_from") or []) if d]
        blob.pop("lent_to", None)
        blob.pop("lent_from", None)
        blob["owner_cids"] = [x for x in (blob.get("owner_cids") or []) if x != guest]
        conn.execute("MATCH (r:LocationNode {id: $rid}) SET r.blob = $b",
                     {"rid": rid, "b": json.dumps(blob)})
        for d in back:
            info = _char_info(conn, d)
            if krow and info and not info["dead"]:
                _write_sleeps_at_and_owners(conn, d, krow[0], rid, [d])
        n += 1
    return n


def _ruler_room_ok(rm):
    """A room the ruler or a consort may be left in: a solar, or a private
    chamber of their own (a family or officer chamber, a lodging, a guest
    chamber) -- never a common room (a dorm, the hall, a guard room, a
    workroom)."""
    return (_is_solar_room(rm["name"], rm["blob"])
            or _is_private_candidate_room(rm["name"], rm["blob"], is_guest=True))


def _ruler_solar(conn, cid, rooms):
    """The solar a ruler or consort `cid` sleeps in: the one a living spouse
    already sleeps in (a consort shares the ruler's, whichever of them is the
    woman), else one naming `cid` or a spouse among its owners, else the first
    with a bed, else the first. None when the keep has no solar."""
    from db.sleep_assign import BED_CAPACITY
    solars = [rid for rid in sorted(rooms) if _is_solar_room(rooms[rid]["name"], rooms[rid]["blob"])]
    if not solars:
        return None
    mates = _safe_spouses_of(conn, cid)
    for rid in solars:
        if mates & set(rooms[rid]["sleepers"]):
            return rid
    for rid in solars:
        if ({cid} | mates) & set(rooms[rid]["owner_cids"]):
            return rid
    for rid in solars:
        if _one(conn, "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                      "WHERE a.type = 'AssetPoint' AND a.name IN $b RETURN a.id LIMIT 1",
                {"r": rid, "b": list(BED_CAPACITY)}):
            return rid
    return solars[0]


def rehouse_ruler_and_consort(conn, fort_id, keep_id):
    """The fort's ruler and every living spouse of theirs found sleeping in a
    COMMON room of `keep_id` go to the ruler's solar through lodge (the
    ruler-and-consort rule). rehouse_keep's own pass never sees them
    (is_noble_lodger leaves the ruler and consort out). Returns moved."""
    if conn is None or not fort_id or not keep_id or not _has_table(conn, "SLEEPS_AT"):
        return 0
    lord = _lord_of_fort_safe(conn, fort_id)
    if not lord:
        return 0
    moved = 0
    for rc in [lord] + sorted(_safe_spouses_of(conn, lord)):
        rooms = _keep_room_state(conn, keep_id)
        cur = _one(conn, "MATCH (:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                         "RETURN r.id ORDER BY r.id LIMIT 1", {"c": rc})
        if not cur or cur[0] not in rooms or _ruler_room_ok(rooms[cur[0]]):
            continue
        if _is_lodged_guest(conn, rc, fort_id):
            continue
        new = lodge(conn, rc, keep_id)
        if new and new != cur[0]:
            moved += 1
    return moved


@_in_facts_pass
def lodge(conn, cid, keep_id=None, day=None):
    """The ONE door for a noble's bed.
      * Never moves the ruler or consort out of the lord's chamber / solar.
      * Married couples share their private chamber.
      * Keeps a room that is already `cid`'s own.
      * Otherwise picks the first FREE private room (no living sleeper, no
        other owner) in deterministic room-id order — never `guest_chamber`
        unless `cid` is a guest, never `great_hall` / `guard_room` /
        `servant_dorm` / `kitchen` / the lord's chamber / a `nursery`.
      * Places ONE bed through `room_catalog.Fitter` if the room has none (if
        none fits, tries the next room), un-reserves it, sets `owner_cids`, and
        writes `SLEEPS_AT`.
      * When no free room remains, pairs with a same-sex noble lodger of like
        rank in a room with a second bed or floor room for one — never with a
        servant."""
    if conn is None or not cid:
        return None
    info = _char_info(conn, cid)
    if not info or info["dead"]:
        return None

    fort_id, resolved_keep_id = _resolve_fort_and_keep(conn, keep_id, cid)
    if not resolved_keep_id:
        return None
    keep_id = resolved_keep_id

    # Ruler and consort keep the lord's chamber / solar untouched -- or a
    # private chamber of their own. One found in a COMMON room (a dorm, the
    # hall: castle-beds round 3 found the long house's Count Egil, consort of
    # its ruling countess, on a dormitory bunk because the plan had no chamber
    # left for him and spilled him to the dorm) is taken to the ruler's solar:
    # a consort of either sex shares the ruler's (_ruler_solar).
    if _is_ruler_or_consort(conn, cid, fort_id):
        cur = (
            _one(
                conn,
                "MATCH (:Character {id: $cid})-[:SLEEPS_AT]->(r:LocationNode) "
                "RETURN r.id ORDER BY r.id LIMIT 1",
                {"cid": cid},
            )
            if _has_table(conn, "SLEEPS_AT")
            else None
        )
        rooms = _keep_room_state(conn, keep_id)
        if cur and cur[0]:
            crm = rooms.get(cur[0])
            if crm is None or _ruler_room_ok(crm):
                return cur[0]
        rid = _ruler_solar(conn, cid, rooms)
        if rid is None:
            return cur[0] if cur and cur[0] else None
        owners = list(rooms[rid]["owner_cids"])
        if cid not in owners:
            owners.append(cid)
        return _write_sleeps_at_and_owners(conn, cid, keep_id, rid, owners)

    if _is_servant_or_guard_roles(info["roles"]):
        return None

    spouses = _safe_spouses_of(conn, cid)
    family_links = _safe_family_links(conn, cid)
    self_and_spouses = {cid} | spouses
    is_guest = _is_lodged_guest(conn, cid, fort_id)
    is_officer = info["cat_rank"] == "officer"
    is_family = _is_ruler_kin(conn, cid, fort_id) or _is_concubine(conn, cid)

    rooms = _keep_room_state(conn, keep_id)
    if not rooms:
        return None

    cur_row = (
        _one(
            conn,
            "MATCH (:Character {id: $cid})-[:SLEEPS_AT]->(r:LocationNode) "
            "RETURN r.id ORDER BY r.id LIMIT 1",
            {"cid": cid},
        )
        if _has_table(conn, "SLEEPS_AT")
        else None
    )
    cur_rid = cur_row[0] if cur_row and cur_row[0] in rooms else None

    # A child assigned to the Nursery / Children's Chamber stays there.
    if cur_rid and _is_nursery_room(rooms[cur_rid]["name"], rooms[cur_rid]["blob"]):
        if cid in rooms[cur_rid]["owner_cids"]:
            return cur_rid

    # 1. Married couples share: if a living spouse already holds a valid
    #    private room in `keep_id` (with no unrelated non-attendant sleepers),
    #    join that spouse's chamber.
    for sp_id in sorted(spouses):
        sp_row = (
            _one(
                conn,
                "MATCH (:Character {id: $sid})-[:SLEEPS_AT]->(r:LocationNode) "
                "RETURN r.id ORDER BY r.id LIMIT 1",
                {"sid": sp_id},
            )
            if _has_table(conn, "SLEEPS_AT")
            else None
        )
        sp_rid = sp_row[0] if sp_row and sp_row[0] in rooms else None
        if not sp_rid:
            continue
        sp_rm = rooms[sp_rid]
        if not _is_private_candidate_room(
            sp_rm["name"], sp_rm["blob"],
            is_guest=(is_guest or _is_lodged_guest(conn, sp_id, fort_id)),
        ):
            continue
        other_sleepers = _non_attendant_sleepers(conn, sp_rm["sleepers"], self_and_spouses)
        other_owners = _active_other_owners(
            conn, sp_rm["owner_cids"], self_and_spouses, role=sp_rm["role"]
        )
        if not other_sleepers and not other_owners:
            if not sp_rm["beds"]:
                if not _place_bed_in_room(conn, keep_id, fort_id, sp_rid, "Bed"):
                    continue
            new_owners = [x for x in sp_rm["owner_cids"] if x in self_and_spouses]
            for x in (sp_id, cid):
                if x not in new_owners:
                    new_owners.append(x)
            return _write_sleeps_at_and_owners(conn, cid, keep_id, sp_rid, new_owners)

    # 2. Keep a room that is already `cid`'s own.
    if cur_rid:
        cur_rm = rooms[cur_rid]
        if _is_private_candidate_room(cur_rm["name"], cur_rm["blob"], is_guest=is_guest):
            co_family = self_and_spouses | (
                {x for x in cur_rm["owner_cids"] if x in family_links}
                if cid in cur_rm["owner_cids"]
                else set()
            )
            other_sleepers = _non_attendant_sleepers(conn, cur_rm["sleepers"], co_family)
            other_owners = _active_other_owners(
                conn, cur_rm["owner_cids"], co_family, role=cur_rm["role"]
            )
            # A non-officer sitting in an officer_chamber or a non-family member
            # sitting in a family_chamber does not keep it while a free lodging
            # room exists; and an officer in a non-officer_chamber moves to a
            # free officer_chamber when one is available.
            wrong_specialty = False
            if cur_rm["role"] == "officer_chamber" and not is_officer:
                if any(
                    r["role"] in _PRIVATE_LODGING_ROLES
                    and not _non_attendant_sleepers(conn, r["sleepers"], self_and_spouses)
                    and not _active_other_owners(conn, r["owner_cids"], self_and_spouses, role=r["role"])
                    for r in rooms.values()
                ):
                    wrong_specialty = True
            elif is_officer and cur_rm["role"] != "officer_chamber":
                if any(
                    r["role"] == "officer_chamber"
                    and not _non_attendant_sleepers(conn, r["sleepers"], self_and_spouses)
                    and not _active_other_owners(conn, r["owner_cids"], self_and_spouses, role=r["role"])
                    for r in rooms.values()
                ):
                    wrong_specialty = True
            elif cur_rm["role"] == "family_chamber" and not (is_family or cid in cur_rm["owner_cids"]):
                if any(
                    r["role"] in _PRIVATE_LODGING_ROLES
                    and not _non_attendant_sleepers(conn, r["sleepers"], self_and_spouses)
                    and not _active_other_owners(conn, r["owner_cids"], self_and_spouses, role=r["role"])
                    for r in rooms.values()
                ):
                    wrong_specialty = True

            if not other_sleepers and not other_owners and not wrong_specialty:
                has_bed = bool(cur_rm["beds"])
                if not has_bed:
                    has_bed = _place_bed_in_room(conn, keep_id, fort_id, cur_rid, "Bed")
                if has_bed:
                    owners = [x for x in cur_rm["owner_cids"] if x in co_family]
                    if cid not in owners:
                        owners.append(cid)
                    return _write_sleeps_at_and_owners(conn, cid, keep_id, cur_rid, owners)

    # 3. First FREE private room (no living sleeper, no other owner), in
    #    deterministic room_id order.
    free_candidates = []
    for rid in sorted(rooms):
        rm = rooms[rid]
        is_guest_rm = _is_guest_room(rm["name"], rm["blob"])
        # A household member may take a guest chamber only from the spare
        # rooms beyond THE GUEST RESERVE (checked below), never a guest's.
        if not _is_private_candidate_room(rm["name"], rm["blob"],
                                          is_guest=(is_guest or is_guest_rm)):
            continue
        other_sleepers = _non_attendant_sleepers(conn, rm["sleepers"], self_and_spouses)
        if other_sleepers:
            continue
        other_owners = _active_other_owners(
            conn, rm["owner_cids"], self_and_spouses, role=rm["role"]
        )
        if other_owners:
            continue

        # Tier ordering so role-appropriate chambers and standard/tower
        # lodgings come before specialty chambers (`family_chamber` /
        # `officer_chamber`), and deterministic `rid` breaks ties.
        role = rm["role"]
        if cid in rm["owner_cids"] and (
            role in _PRIVATE_LODGING_ROLES
            or (role == "officer_chamber" and is_officer)
            or (role == "family_chamber" and is_family)
            or (_is_guest_room(rm["name"], rm["blob"]) and is_guest)
        ):
            tier = 0
        elif is_guest and _is_guest_room(rm["name"], rm["blob"]):
            tier = 1
        elif is_officer and role == "officer_chamber":
            tier = 1
        elif is_family and role == "family_chamber":
            tier = 1
        elif role in _PRIVATE_LODGING_ROLES:
            tier = 2
        elif is_guest_rm:
            tier = 2.5          # a spare guest chamber after the spare lodgings
        elif role == "officer_chamber":
            tier = 3
        elif role == "family_chamber":
            tier = 4
        else:
            tier = 5
        if tier > 0 and not is_guest and not _household_may_take(conn, rooms, rid, self_and_spouses):
            continue            # THE GUEST RESERVE: this spare stays a guest room
        free_candidates.append((tier, rid))

    # by tier, then by the room's PLAN key (stable from one build of the keep
    # to the next: room ids are minted afresh each time a keep is built, so
    # an id order gave the same household different rooms in each world)
    free_candidates.sort(key=lambda x: (x[0], rooms[x[1]]["plan_key"], x[1]))

    for _tier, rid in free_candidates:
        rm = rooms[rid]
        has_bed = bool(rm["beds"])
        if not has_bed:
            has_bed = _place_bed_in_room(conn, keep_id, fort_id, rid, "Bed")
        if not has_bed:
            continue
        if not is_guest and _is_guest_room(rm["name"], rm["blob"]):
            _give_guest_room_to_household(conn, rid)
        owners = [x for x in rm["owner_cids"] if x in self_and_spouses]
        if cid not in owners:
            owners.append(cid)
        return _write_sleeps_at_and_owners(conn, cid, keep_id, rid, owners)

    # 3b. A GUEST with no free room: the lowest-ranked resident doubles up
    #     with a resident of his own sex and rank for the stay, and the guest
    #     has his room (given back when the guest rides home:
    #     return_lent_rooms). Nobody goes to the hall unless the keep is full.
    if is_guest:
        lent = _lend_room_to_guest(conn, cid, keep_id, fort_id)
        if lent:
            return lent

    # 4. No free room left: pair with a same-sex noble lodger of like rank in a
    #    room with a second bed or floor room for one — never with a servant.
    #     First check if cid is ALREADY paired in `cur_rid` under those exact
    #    rules so repeated calls are idempotent!
    my_bucket = _rank_bucket(info)
    my_gender = info["gender"]

    def _valid_pair_partner(rm):
        occupants = set(_non_attendant_sleepers(conn, rm["sleepers"], {cid}))
        for oid in _active_other_owners(conn, rm["owner_cids"], {cid}, role=rm["role"]):
            if _char_info(conn, oid) is not None:
                occupants.add(oid)
        if len(occupants) != 1:
            return None
        partner_id = next(iter(occupants))
        if not is_noble_lodger(conn, partner_id):
            return None
        p_info = _char_info(conn, partner_id)
        if not p_info or p_info["dead"] or _is_servant_or_guard_roles(p_info["roles"]):
            return None
        if my_gender and p_info["gender"] and p_info["gender"] != my_gender:
            return None
        # Do not intrude on a married couple's chamber
        p_spouses = _safe_spouses_of(conn, partner_id)
        if p_spouses & set(rm["sleepers"]):
            return None
        return p_info

    if cur_rid:
        cur_rm = rooms[cur_rid]
        if _is_private_candidate_room(cur_rm["name"], cur_rm["blob"], is_guest=is_guest):
            p_info = _valid_pair_partner(cur_rm)
            if p_info is not None:
                has_two = len(cur_rm["beds"]) >= 2
                if not has_two:
                    has_two = _place_bed_in_room(conn, keep_id, fort_id, cur_rid, "Bed")
                if has_two:
                    pair_set = {p_info["cid"], cid}
                    owners = [x for x in cur_rm["owner_cids"] if x in pair_set]
                    for x in (p_info["cid"], cid):
                        if x not in owners:
                            owners.append(x)
                    return _write_sleeps_at_and_owners(conn, cid, keep_id, cur_rid, owners)

    pair_candidates = []
    for rid in sorted(rooms):
        rm = rooms[rid]
        if not _is_private_candidate_room(rm["name"], rm["blob"], is_guest=is_guest):
            continue
        if _is_guest_room(rm["name"], rm["blob"]) and not is_guest:
            continue
        p_info = _valid_pair_partner(rm)
        if p_info is None:
            continue
        same_rank = 0 if _rank_bucket(p_info) == my_bucket else 1
        has_second_bed_already = 0 if len(rm["beds"]) >= 2 else 1
        pair_candidates.append((same_rank, has_second_bed_already, rid, p_info["cid"]))

    pair_candidates.sort(key=lambda x: (x[0], x[1], x[2]))
    for _sr, _hb, rid, partner_cid in pair_candidates:
        rm = rooms[rid]
        has_two = len(rm["beds"]) >= 2
        if not has_two:
            has_two = _place_bed_in_room(conn, keep_id, fort_id, rid, "Bed")
        if not has_two:
            continue
        owners = [partner_cid, cid]
        return _write_sleeps_at_and_owners(conn, cid, keep_id, rid, owners)

    return None


def _collect_keep_nobles(conn, fort_id, keep_id):
    """Return sorted list of living `is_noble_lodger` character IDs belonging to
    `fort_id` / `keep_id` (excluding captives, away commanders, unlodged guests,
    and bedside attendants whose pallets are managed by
    `valet_engine.ensure_pallets`)."""
    cids = set()
    tree_nodes = {keep_id}
    if fort_id:
        tree_nodes.add(fort_id)
        for (sid,) in _rows(
            conn,
            "MATCH (:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode) "
            "RETURN b.id ORDER BY b.id",
            {"fid": fort_id},
        ):
            tree_nodes.add(sid)
        for (rid,) in _rows(
            conn,
            "MATCH (:LocationNode {id: $fid})-[:CONTAINS]->(:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) RETURN r.id ORDER BY r.id",
            {"fid": fort_id},
        ):
            tree_nodes.add(rid)
    else:
        for (rid,) in _rows(
            conn,
            "MATCH (:LocationNode {id: $kid})-[:CONTAINS]->(r:LocationNode) "
            "RETURN r.id ORDER BY r.id",
            {"kid": keep_id},
        ):
            tree_nodes.add(rid)

    tree_list = sorted(tree_nodes)
    if _has_table(conn, "LOCATED_IN"):
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"ids": tree_list},
        ):
            cids.add(cid)

    sleeping_in_keep = set()
    if _has_table(conn, "SLEEPS_AT"):
        for (cid,) in _rows(
            conn,
            "MATCH (:LocationNode {id: $kid})-[:CONTAINS]->(r:LocationNode)"
            "<-[:SLEEPS_AT]-(c:Character) "
            "WHERE r.type = 'Room' AND coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"kid": keep_id},
        ):
            cids.add(cid)
            sleeping_in_keep.add(cid)

    if _has_column(conn, "Character", "home_id"):
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character) "
            "WHERE c.home_id IN $ids AND coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"ids": tree_list},
        ):
            if _has_table(conn, "LOCATED_IN"):
                loc = _one(
                    conn,
                    "MATCH (:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                    "RETURN l.id ORDER BY l.id LIMIT 1",
                    {"id": cid},
                )
                if loc and loc[0] not in tree_nodes:
                    continue
            cids.add(cid)

    away = set()
    if _has_table(conn, "HostNode"):
        for (cmd_id,) in _rows(
            conn,
            "MATCH (h:HostNode) WHERE h.state <> 'disbanded' "
            "RETURN h.commander_cid ORDER BY h.id",
        ):
            if cmd_id:
                away.add(cmd_id)

    captives = set()
    if _has_table(conn, "PRISONER_OF"):
        for (cap_id,) in _rows(
            conn,
            "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
            "RETURN DISTINCT c.id ORDER BY c.id",
        ):
            if cap_id:
                captives.add(cap_id)

    out = []
    for cid in sorted(cids):
        if cid in away or cid in captives:
            continue
        if _is_bedside_attendant(conn, cid, fort_id):
            continue
        # An arriving guest is lodged explicitly via lodge(); rehouse_keep only
        # touches a guest if they already have a SLEEPS_AT edge in the keep.
        if _is_lodged_guest(conn, cid, fort_id) and cid not in sleeping_in_keep:
            continue
        if is_noble_lodger(conn, cid):
            out.append(cid)
    return out


@_in_facts_pass
def rehouse_keep(conn, keep_id) -> int:
    """Move every BADLY lodged noble in `keep_id` (in the hall, guard room, a
    dorm, the kitchen, another officer's or kinsman's chamber, a guest chamber
    when not a guest, or sharing while a free room exists) through `lodge()`.
    Leaves attendant pallets (`valet_engine.ensure_pallets`) intact.
    Idempotent."""
    if conn is None or not keep_id:
        return 0
    fort_id, resolved_keep_id = _resolve_fort_and_keep(conn, keep_id)
    if not resolved_keep_id:
        return 0
    keep_id = resolved_keep_id

    # Anchor bedside attendants (pages, handmaids) to their masters first so an
    # attendant misplaced by round-robin is not mistaken for a room-sharer.
    if fort_id:
        try:
            from db import valet_engine
            valet_engine.ensure_pallets(conn, fort_id)
        except Exception:
            pass

    # the ruler and consort first: one found in a common room takes the solar
    try:
        ruler_moved = rehouse_ruler_and_consort(conn, fort_id, keep_id)
    except Exception as exc:
        print(f"[lodging] ruler/consort rehouse skipped for {keep_id}: {exc}")
        ruler_moved = 0

    nobles = _collect_keep_nobles(conn, fort_id, keep_id)
    rooms = _keep_room_state(conn, keep_id)
    if not rooms:
        return ruler_moved

    # Ensure at least one guest_chamber stays free for guests where the keep has one.
    # Any non-guest sitting in a guest_chamber is badly lodged.
    # For rooms shared by 2+ non-spouse nobles, choose at most one primary holder
    # (plus their spouse) who may keep the room if it is otherwise valid for them,
    # and mark the other sharers to be moved while free rooms exist.
    primary_holder_by_room = {}
    for rid, rm in sorted(rooms.items()):
        if not _is_private_candidate_room(rm["name"], rm["blob"], is_guest=False):
            continue
        noble_sleepers = [c for c in rm["sleepers"] if c in nobles]
        if not noble_sleepers:
            continue
        # Prefer a sleeper already in owner_cids, or an officer in officer_chamber,
        # or family in family_chamber, else first by cid.
        def _holder_key(c):
            in_owners = 0 if c in rm["owner_cids"] else 1
            c_info = _char_info(conn, c)
            role_match = 0
            if rm["role"] == "officer_chamber" and (not c_info or c_info["cat_rank"] != "officer"):
                role_match = 1
            elif rm["role"] == "family_chamber" and not (
                _is_ruler_kin(conn, c, fort_id) or _is_concubine(conn, c) or c in rm["owner_cids"]
            ):
                role_match = 1
            return (role_match, in_owners, c)

        noble_sleepers.sort(key=_holder_key)
        primary_holder_by_room[rid] = noble_sleepers[0]

    moved = 0
    # Process badly-lodged nobles: first non-officers/non-family occupying
    # specialty chambers (so they vacate officer_chamber / family_chamber first),
    # then officers and family (so they reclaim their specialty chamber), then
    # courtiers and other nobles, in deterministic order.
    sleeper_room_init = {}
    for rid, rm in rooms.items():
        for scid in rm["sleepers"]:
            sleeper_room_init[scid] = rid

    def _rehouse_order(cid):
        info = _char_info(conn, cid)
        init_rid = sleeper_room_init.get(cid)
        init_rm = rooms.get(init_rid) if init_rid else None
        if init_rm is not None:
            if init_rm["role"] == "officer_chamber" and (not info or info["cat_rank"] != "officer"):
                return (-1, cid)
            if init_rm["role"] == "family_chamber" and not (
                _is_ruler_kin(conn, cid, fort_id)
                or _is_concubine(conn, cid)
                or cid in init_rm["owner_cids"]
            ):
                return (-1, cid)
        # then by rank (user, 11-05): officers, the ruler's kin, other
        # nobles, then knights and courtiers - the spare rooms beyond THE
        # GUEST RESERVE go to them in that order
        return (_rank_order(conn, cid, fort_id), cid)

    ordered_nobles = sorted(nobles, key=_rehouse_order)

    # Two passes at most so that if a lady-in-waiting vacates an officer_chamber
    # in pass 1, the officer in the great hall can also claim it cleanly, or
    # vice-versa.
    for _pass in range(2):
        rooms = _keep_room_state(conn, keep_id)
        free_exists = _has_any_free_private_room(conn, keep_id, rooms)
        pass_moved = 0
        for cid in ordered_nobles:
            cur_row = (
                _one(
                    conn,
                    "MATCH (:Character {id: $cid})-[:SLEEPS_AT]->(r:LocationNode) "
                    "RETURN r.id ORDER BY r.id LIMIT 1",
                    {"cid": cid},
                )
                if _has_table(conn, "SLEEPS_AT")
                else None
            )
            cur_rid = cur_row[0] if cur_row and cur_row[0] in rooms else None
            # A child assigned to the Nursery / Children's Chamber is never moved out.
            if cur_rid and _is_nursery_room(rooms[cur_rid]["name"], rooms[cur_rid]["blob"]):
                if cid in rooms[cur_rid]["owner_cids"]:
                    continue

            is_guest = _is_lodged_guest(conn, cid, fort_id)
            info = _char_info(conn, cid)
            is_officer = bool(info and info["cat_rank"] == "officer")
            is_family = _is_ruler_kin(conn, cid, fort_id) or _is_concubine(conn, cid)
            spouses = _safe_spouses_of(conn, cid)
            family_links = _safe_family_links(conn, cid)
            self_and_spouses = {cid} | spouses

            badly_lodged = False
            if not cur_rid:
                badly_lodged = True
            else:
                rm = rooms[cur_rid]
                if not _is_private_candidate_room(rm["name"], rm["blob"], is_guest=is_guest):
                    badly_lodged = True
                elif not rm["beds"]:
                    badly_lodged = True
                else:
                    co_family = self_and_spouses | (
                        {x for x in rm["owner_cids"] if x in family_links}
                        if cid in rm["owner_cids"]
                        else set()
                    )
                    other_sleepers = _non_attendant_sleepers(
                        conn, rm["sleepers"], co_family
                    )
                    other_owners = _active_other_owners(
                        conn, rm["owner_cids"], co_family, role=rm["role"]
                    )
                    # Sharing with a servant or guard (non-attendant) is ALWAYS bad
                    for oscid in other_sleepers:
                        oinfo = _char_info(conn, oscid)
                        if oinfo and (
                            _is_servant_or_guard_roles(oinfo["roles"])
                            or not is_noble_lodger(conn, oscid)
                        ):
                            badly_lodged = True
                            break
                        if info and oinfo and info["gender"] and oinfo["gender"] and info["gender"] != oinfo["gender"]:
                            badly_lodged = True
                            break

                    # Another officer's or kinsman's chamber
                    if not badly_lodged and other_owners and not other_sleepers:
                        badly_lodged = True
                    if not badly_lodged and rm["role"] == "officer_chamber" and not is_officer and free_exists:
                        badly_lodged = True
                    if not badly_lodged and is_officer and rm["role"] != "officer_chamber":
                        if any(
                            r["role"] == "officer_chamber"
                            and not _non_attendant_sleepers(conn, r["sleepers"], self_and_spouses)
                            and not _active_other_owners(conn, r["owner_cids"], self_and_spouses, role=r["role"])
                            for r in rooms.values()
                        ):
                            badly_lodged = True
                    if (
                        not badly_lodged
                        and rm["role"] == "family_chamber"
                        and not (is_family or cid in rm["owner_cids"])
                        and free_exists
                    ):
                        badly_lodged = True

                    # Sharing with another noble while a free room exists, or
                    # >2 non-spouse nobles in one room, or paired without a 2nd bed
                    if not badly_lodged and other_sleepers:
                        if len(other_sleepers) > 1 or len(rm["beds"]) < 2:
                            badly_lodged = True
                        elif free_exists:
                            primary = primary_holder_by_room.get(cur_rid)
                            # (the PRIMARY not of his family: `cid` itself is
                            # always in co_family, so testing cid made this
                            # branch dead and no sharer ever moved out)
                            if primary and cid != primary and primary not in co_family:
                                badly_lodged = True
                            elif not primary:
                                badly_lodged = True

                    # Spouse is in another private room in keep_id that they can share
                    if not badly_lodged and spouses and _has_table(conn, "SLEEPS_AT"):
                        for sp_id in sorted(spouses):
                            sp_row = _one(
                                conn,
                                "MATCH (:Character {id: $sid})-[:SLEEPS_AT]->(r:LocationNode) "
                                "RETURN r.id ORDER BY r.id LIMIT 1",
                                {"sid": sp_id},
                            )
                            sp_rid = sp_row[0] if sp_row and sp_row[0] in rooms else None
                            if sp_rid and sp_rid != cur_rid:
                                sp_rm = rooms[sp_rid]
                                if _is_private_candidate_room(
                                    sp_rm["name"], sp_rm["blob"],
                                    is_guest=(is_guest or _is_lodged_guest(conn, sp_id, fort_id)),
                                ):
                                    badly_lodged = True
                                    break

            if badly_lodged:
                new_rid = lodge(conn, cid, keep_id)
                if new_rid and new_rid != cur_rid:
                    moved += 1
                    pass_moved += 1
                rooms = _keep_room_state(conn, keep_id)
                free_exists = _has_any_free_private_room(conn, keep_id, rooms)
            elif cur_rid:
                # Ensure owner_cids on their own room includes cid and has no stale owners
                rm = rooms[cur_rid]
                co_family = self_and_spouses | (
                    {x for x in rm["owner_cids"] if x in family_links}
                    if cid in rm["owner_cids"]
                    else set()
                )
                other_sleepers = _non_attendant_sleepers(conn, rm["sleepers"], co_family)
                if not other_sleepers and (cid not in rm["owner_cids"] or rm["reserved"]):
                    owners = [x for x in rm["owner_cids"] if x in co_family]
                    if cid not in owners:
                        owners.append(cid)
                    _write_sleeps_at_and_owners(conn, cid, keep_id, cur_rid, owners)
                    rooms = _keep_room_state(conn, keep_id)

        if pass_moved == 0:
            break

    # Ensure at least one guest_chamber is reserved/free for guests when the keep has one
    rooms = _keep_room_state(conn, keep_id)
    guest_rids = sorted(
        rid for rid, r in rooms.items() if _is_guest_room(r["name"], r["blob"])
    )
    if guest_rids:
        free_guest_rids = [
            rid for rid in guest_rids
            if not _non_attendant_sleepers(conn, rooms[rid]["sleepers"])
        ]
        for rid in free_guest_rids:
            rblob = rooms[rid]["blob"]
            if rblob.get("owner_cids") or not rblob.get("reserved"):
                rblob["owner_cids"] = []
                rblob["reserved"] = True
                conn.execute(
                    "MATCH (r:LocationNode {id: $rid}) SET r.blob = $b",
                    {"rid": rid, "b": json.dumps(rblob)},
                )

    # Stamp idempotent flag on the keep Structure node
    brow = _one(
        conn,
        "MATCH (b:LocationNode {id: $bid}) RETURN b.blob ORDER BY b.id LIMIT 1",
        {"bid": keep_id},
    )
    if brow is not None:
        bblob = _parse_blob(brow[0])
        if bblob.get("noble_lodging_v") != NOBLE_LODGING_VERSION:
            bblob["noble_lodging_v"] = NOBLE_LODGING_VERSION
            conn.execute(
                "MATCH (b:LocationNode {id: $bid}) SET b.blob = $b",
                {"bid": keep_id, "b": json.dumps(bblob)},
            )

    # The pallets were already anchored at the top of this pass; a second pass
    # is only owed when a noble was moved since (a room-sharer's attendant must
    # follow them). menus-perf P3: on a settled keep nothing moved, and the
    # second pass was pure repeat reads.
    if fort_id and (moved or ruler_moved):
        try:
            from db import valet_engine
            valet_engine.ensure_pallets(conn, fort_id)
        except Exception:
            pass

    try:
        from db import infant_care as _ic_nl
        _ic_nl.ensure_cradles_and_nursery(conn, keep_id)
    except Exception:
        pass

    return moved + ruler_moved


def ensure_world_noble_lodging(conn) -> int:
    """World doctor helper: run `rehouse_keep` once per materialised keep
    (gated by the per-keep idempotent flag `noble_lodging_v` in the keep
    Structure's `blob`). Returns the number of keeps rehoused."""
    if conn is None:
        return 0
    keeps = _rows(
        conn,
        "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode) "
        "WHERE f.type = 'Fortification' AND b.type = 'Structure' "
        "RETURN DISTINCT b.id, b.blob ORDER BY b.id",
    )
    rehoused = 0
    for keep_id, bblob_s in keeps:
        bblob = _parse_blob(bblob_s)
        if bblob.get("noble_lodging_v") == NOBLE_LODGING_VERSION:
            continue
        has_room = _one(
            conn,
            "MATCH (:LocationNode {id: $bid})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
            {"bid": keep_id},
        )
        if not has_room:
            continue
        rehouse_keep(conn, keep_id)
        rehoused += 1
    return rehoused
