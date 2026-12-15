"""
known_places.py - per-player learned directory of strange towns (Towns M6 P10).

THE RULE. In the player's own realm (every county of titles he holds and every
de facto vassal beneath them: realm_knowledge.mine_counties) and on castle
grounds (Fortification / castle_grounds layouts), every place is known at once.
Elsewhere, a working building in a Settlement or Village becomes known when the
lord walks within sign range of its door ('sign'), steps inside ('enter'), is
told the way by a townsman ('told'), or buys/books there ('trade').

THE STORE. GameState.known_places_state (STRING DEFAULT ''), JSON dict:

    {player_id: {settlement_id: [sorted lot indexes]}}

Keyed by LOT index within the settlement's layout (unmaterialised lots have no
structure_id yet). A county gained later becomes fully known through
mine_counties with no migration; individually learned lots stay recorded per
player. Post-commit writes only; ensure_schema is guarded by
outfit_store.has_column, never by a speculative query inside a transaction.
"""
import json
import math
import re

from db import outfit_store
from db import realm_knowledge

_COLUMN = "known_places_state"
HOW_KINDS = ("sign", "enter", "told", "trade")
_MAX_LOT = 10_000

# Mirrors game/src/render/townTrades.ts so server-side "Ask the way to <kind>"
# facts agree with the client's directory kinds and compass bearings.
_FAITH_RE = re.compile(
    r"church|chapel|cathedral|abbey|priory|minster|shrine|monastery|mosque|"
    r"masjid|musalla|synagogue|mikveh|beth midrash|yeshiva|madrasa|\bhof\b|"
    r"h[öo]rgr|\bv[ée]\b|bl[óo]t hall|temple|ovoo|spirit tent|ancestor lodge|"
    r"meeting house|gathering hall|hospice of the perfect|chur post|kapishche|"
    r"sacred grove|sisterhouse|kirk",
    re.IGNORECASE,
)
_MEETING_HOUSE_RE = re.compile(r"meeting house", re.IGNORECASE)
_HOUSE_WORD_RE = re.compile(r"house\b", re.IGNORECASE)

_TRADE_RULES = (
    (re.compile(r"guild ?hall", re.I), "Guildhall"),
    (re.compile(r"town hall|city hall|moot ?hall", re.I), "Town hall"),
    (re.compile(r"port authority", re.I), "Harbour office"),
    (re.compile(r"customs", re.I), "Customs house"),
    (re.compile(r"gaol|jail|prison", re.I), "Gaol"),
    (re.compile(r"post ?house", re.I), "Post house"),
    (re.compile(r"poor ?house|almshouse", re.I), "Poorhouse"),
    (re.compile(r"well ?house", re.I), "Well"),
    (re.compile(r"academy", re.I), "Academy"),
    (re.compile(r"fish ?market", re.I), "Fish market"),
    (re.compile(r"market", re.I), "Market square"),
    (re.compile(r"\bbank\b|money ?changer", re.I), "Moneychanger"),
    (re.compile(r"jewel", re.I), "Jeweller"),
    (re.compile(r"store ?house|warehouse", re.I), "Storehouse"),
    (re.compile(r"granary", re.I), "Granary"),
    (re.compile(r"\binn\b|hostel", re.I), "Inn"),
    (re.compile(r"brothel|stews", re.I), "Bawdy house"),
    (re.compile(r"brew|distill", re.I), "Brewhouse"),
    (re.compile(r"tavern|alehouse", re.I), "Alehouse"),
    (re.compile(r"bak(er|ery|ehouse)", re.I), "Bakery"),
    (re.compile(r"fisher|fishing", re.I), "Fisher"),
    (re.compile(r"apiary|bee", re.I), "Beekeeper"),
    (re.compile(r"water ?mill", re.I), "Watermill"),
    (re.compile(r"wind ?mill|\bmill\b", re.I), "Windmill"),
    (re.compile(r"chandler|candle", re.I), "Chandler"),
    (re.compile(r"smith|forge", re.I), "Smithy"),
    (re.compile(r"draper", re.I), "Draper"),
    (re.compile(r"mercer", re.I), "Mercer"),
    (re.compile(r"weaver|cloth", re.I), "Weaver"),
    (re.compile(r"tailor|seamst", re.I), "Tailor"),
    (re.compile(r"tann|cobbler|cordwain|shoe", re.I), "Tannery"),
    (re.compile(r"cooper", re.I), "Cooperage"),
    (re.compile(r"wheelwright|cartwright", re.I), "Wheelwright"),
    (re.compile(r"carpent|joiner", re.I), "Carpenter"),
    (re.compile(r"mason|stone ?cutter|quarry", re.I), "Mason"),
    (re.compile(r"potter", re.I), "Potter"),
    (re.compile(r"glass", re.I), "Glassblower"),
    (re.compile(r"scribe|scriptor|cartograph", re.I), "Scribe"),
    (re.compile(r"salt", re.I), "Salt pans"),
    (re.compile(r"boat ?house|dockyard|docks|wharf|pier", re.I), "Boatyard"),
    (re.compile(r"woodcutter", re.I), "Woodcutter"),
    (re.compile(r"charcoal", re.I), "Charcoal burner"),
    (re.compile(r"hunter", re.I), "Hunter"),
    (re.compile(r"shepherd", re.I), "Shepherd"),
    (re.compile(r"fletcher|bowyer", re.I), "Fletcher"),
    (re.compile(r"armou?ry", re.I), "Armoury"),
    (re.compile(r"stable", re.I), "Stables"),
    (re.compile(r"barracks|guard ?house|training yard", re.I), "Guardhouse"),
    (re.compile(r"watch ?tower|gatehouse", re.I), "The watch"),
    (re.compile(r"lighthouse", re.I), "Lighthouse"),
    (re.compile(r"alchemist|apothecar|herbal", re.I), "Apothecary"),
    (re.compile(r"barber|surgeon|leech", re.I), "Barber-surgeon"),
    (re.compile(r"infirmary|hospital|hospice", re.I), "Infirmary"),
    (re.compile(r"bath ?house", re.I), "Bathhouse"),
)

_DWELLING_RE = re.compile(
    r"\b(small|big|large) (farm ?)?house\b|farm ?house|farmhouse|farmstead|"
    r"cottage(?!.*(stone|mason))|^house\b|manor|hall house|croft|dwelling",
    re.IGNORECASE,
)

_DIRS = (
    "east", "north-east", "north", "north-west",
    "west", "south-west", "south", "south-east",
)


# --------------------------------------------------------------- tiny helpers

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _is_lot_int(x):
    return isinstance(x, int) and not isinstance(x, bool) and 0 <= x < _MAX_LOT


def _sanitize_lots(raw):
    if not isinstance(raw, list):
        return []
    return sorted({x for x in raw if _is_lot_int(x)})


# ---------------------------------------------------------------------- store

def ensure_schema(conn):
    """DDL: never inside a transaction. Guarded by has_column, not by a
    speculative query (realm_knowledge.ensure_schema pattern)."""
    if conn is None or conn.__dict__.get("_sov_ddl_known_places"):
        return
    if not outfit_store.has_column(conn, "GameState", _COLUMN):
        conn.execute("ALTER TABLE GameState ADD known_places_state STRING DEFAULT ''")
    conn.__dict__["_sov_ddl_known_places"] = True


def _load(conn):
    """Return {player_id: {settlement_id: [sorted int lot indexes]}}."""
    if conn is None or not outfit_store.has_column(conn, "GameState", _COLUMN):
        return {}
    row = _one(conn, "MATCH (g:GameState) RETURN g.known_places_state")
    raw = row[0] if row else ""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    out = {}
    for pid, by_sid in parsed.items():
        if not pid or not isinstance(pid, str) or not isinstance(by_sid, dict):
            continue
        cleaned_sids = {}
        for sid, lots in by_sid.items():
            if not sid or not isinstance(sid, str):
                continue
            cl = _sanitize_lots(lots)
            if cl:
                cleaned_sids[sid] = cl
        if cleaned_sids:
            out[pid] = cleaned_sids
    return out


def _save(conn, st):
    ensure_schema(conn)
    text = json.dumps(st, separators=(",", ":"), sort_keys=True) if st else ""
    conn.execute("MATCH (g:GameState) SET g.known_places_state = $s", {"s": text})


# ------------------------------------------------------------------ the gates

def knows_all(conn, pid, sid, layout=None):
    """True when every lot in `sid` is known to `pid`: always True for castle
    grounds (Fortification nodes / castle_grounds layouts - never gated), and
    True when `sid`'s parent County is in realm_knowledge.mine_counties."""
    if not sid or conn is None:
        return False
    if isinstance(layout, dict) and layout.get("kind") == "castle_grounds":
        return True
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.type", {"id": sid})
    if row is None:
        return False
    stype = row[0]
    if stype == "Fortification":
        return True
    if stype not in ("Settlement", "Village"):
        return True
    if layout is None:
        from db import generate_on_demand as _god
        cached = _god.load_cached_layout(sid)
        if isinstance(cached, dict) and cached.get("kind") == "castle_grounds":
            return True
    if not pid:
        return False
    crow = _one(
        conn,
        "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) "
        "WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1",
        {"id": sid},
    )
    if not crow or not crow[0]:
        return False
    return crow[0] in realm_knowledge.mine_counties(conn, pid)


def known_lots(conn, pid, sid):
    """Sorted list[int] of explicitly learned lot indexes for `(pid, sid)`."""
    if not pid or not sid or conn is None:
        return []
    st = _load(conn)
    return list((st.get(pid) or {}).get(sid) or [])


def known_for(conn, pid, sid, layout=None):
    """The settlement payload's `known` block: `{'all': bool, 'lots': [int]}`."""
    return {
        "all": knows_all(conn, pid, sid, layout=layout),
        "lots": known_lots(conn, pid, sid),
    }


def learn(conn, pid, sid, lots, how="sign"):
    """Record `lots` learned in `sid` by `pid` via `how` ('sign'|'enter'|'told'|'trade').
    Idempotent: duplicate or already-known lots do not rewrite GameState.
    Returns the sorted list[int] of known lots for `(pid, sid)`."""
    if how not in HOW_KINDS:
        raise ValueError(f"Unknown learn how {how!r}; expected one of {HOW_KINDS}")
    if lots is None:
        clean = []
    elif _is_lot_int(lots):
        clean = [lots]
    elif isinstance(lots, int) and not isinstance(lots, bool):
        raise ValueError(f"Invalid lot index {lots!r}")
    elif isinstance(lots, (list, tuple, set, frozenset)):
        clean = []
        for x in lots:
            if not _is_lot_int(x):
                raise ValueError(f"Invalid lot index {x!r}")
            clean.append(x)
        clean = sorted(set(clean))
    else:
        raise ValueError("'lots' must be a list of non-negative integers")

    if not pid or not sid or conn is None:
        return []
    st = _load(conn)
    prev = list((st.get(pid) or {}).get(sid) or [])
    if not clean:
        return prev
    merged = sorted(set(prev) | set(clean))
    if merged == prev:
        return prev
    st.setdefault(pid, {})[sid] = merged
    _save(conn, st)
    return merged


def learn_one(conn, pid, sid, lot, how="sign"):
    """Convenience single-lot wrapper around `learn`."""
    return learn(conn, pid, sid, [lot], how)


def lot_of_structure(conn, sid, structure_id, gen_lock=None):
    """Lot index of `structure_id` in `sid`'s layout, or None."""
    if not sid or not structure_id or conn is None:
        return None
    from db import generate_on_demand as _god
    layout = _god.load_cached_layout(sid)
    if isinstance(layout, dict):
        for idx, slot in enumerate(layout.get("buildings") or ()):
            if isinstance(slot, dict) and slot.get("structure_id") == structure_id:
                return idx
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.type", {"id": sid})
    if not row or row[0] not in ("Settlement", "Village"):
        return None
    if gen_lock is not None:
        with gen_lock:
            layout, _ = _god.ensure_layout_geometry(conn, sid)
    else:
        layout, _ = _god.ensure_layout_geometry(conn, sid)
    if isinstance(layout, dict):
        for idx, slot in enumerate(layout.get("buildings") or ()):
            if isinstance(slot, dict) and slot.get("structure_id") == structure_id:
                return idx
    return None


def learn_structure(conn, pid, structure_id, how="enter", gen_lock=None):
    """Resolve `structure_id` to its parent Settlement/Village lot and learn it.
    No-op (returns []) when `structure_id` is not a town/village lot."""
    if not pid or not structure_id or conn is None:
        return []
    srow = _one(
        conn,
        "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
        "WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN s.id ORDER BY s.id LIMIT 1",
        {"id": structure_id},
    )
    if not srow or not srow[0]:
        return []
    sid = srow[0]
    lot = lot_of_structure(conn, sid, structure_id, gen_lock=gen_lock)
    if lot is None:
        return known_lots(conn, pid, sid)
    return learn(conn, pid, sid, [lot], how)


# ------------------------------------------- plain-data hooks for "Ask the way"

def slot_trade(slot, subcat="", title=""):
    """Classify a layout building slot into `(working: bool, kind: str, called: str)`,
    matching game/src/render/townTrades.ts."""
    raw_name = str((slot or {}).get("name") or "")
    kind_src = (str(subcat or "").strip()
                or str((slot or {}).get("kind") or "").strip()
                or raw_name)
    called = str(title or (slot or {}).get("title") or "").strip() or raw_name
    district = str((slot or {}).get("district") or "")
    if _FAITH_RE.search(kind_src) and not _HOUSE_WORD_RE.search(_MEETING_HOUSE_RE.sub("", kind_src)):
        return True, "House of worship", called
    for rx, label in _TRADE_RULES:
        if rx.search(kind_src):
            return True, label, called
    if _DWELLING_RE.search(kind_src) or district == "Residential":
        return False, "Dwelling", called
    if not kind_src:
        return False, "Dwelling", called
    return True, kind_src, called


def _enriched_slots(conn, sid, gen_lock=None):
    """Return `(layout_size, [(lot_idx, slot, working, kind, called), ...])` for
    enterable slots of a Settlement/Village."""
    from db import generate_on_demand as _god
    layout = _god.load_cached_layout(sid)
    if not isinstance(layout, dict):
        row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.type", {"id": sid})
        if not row or row[0] not in ("Settlement", "Village"):
            return 100.0, []
        if gen_lock is not None:
            with gen_lock:
                layout, _ = _god.ensure_layout_geometry(conn, sid)
        else:
            layout, _ = _god.ensure_layout_geometry(conn, sid)
    if not isinstance(layout, dict) or layout.get("kind") == "castle_grounds":
        return 100.0, []
    meta = {}
    for b_id, b_blob, b_title in _rows(
        conn,
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' "
        "RETURN b.id, b.blob, coalesce(b.title, '') ORDER BY b.id",
        {"id": sid},
    ):
        sub = ""
        if b_blob:
            try:
                parsed = json.loads(b_blob)
                if isinstance(parsed, dict):
                    sub = str(parsed.get("charter_subcategory") or "").strip()
            except (TypeError, ValueError):
                sub = ""
        meta[b_id] = (sub, str(b_title or ""))
    out = []
    for idx, slot in enumerate(layout.get("buildings") or ()):
        if not isinstance(slot, dict) or slot.get("shape") in _god.NON_ENTERABLE_SHAPES:
            continue
        if not _god.town_layout.has_door(slot):
            # a v2 town's spare plot, or a fallen or burnt house (db/town_plots): nobody is sent
            # the way to it (fix round L4); a v1 slot has no plot_state and stays
            continue
        st_id = slot.get("structure_id")
        sub, ttl = meta.get(st_id, ("", "")) if st_id else ("", "")
        working, kind, called = slot_trade(slot, sub, ttl)
        out.append((idx, slot, working, kind, called))
    size = float(layout.get("size") or 100.0)
    return size, out


def unlearned_kinds(conn, pid, sid, gen_lock=None):
    """Plain-data hook for talk chips: sorted distinct working `kind` names in
    `sid` that `pid` has not yet learned (`[]` when `knows_all` is True)."""
    if not pid or not sid or conn is None:
        return []
    if knows_all(conn, pid, sid):
        return []
    from db import generate_on_demand as _god
    layout = _god.load_cached_layout(sid)
    if not isinstance(layout, dict):
        row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.type", {"id": sid})
        if not row or row[0] not in ("Settlement", "Village"):
            return []
        if gen_lock is not None:
            with gen_lock:
                layout, _ = _god.ensure_layout_geometry(conn, sid)
        else:
            layout, _ = _god.ensure_layout_geometry(conn, sid)
    if not isinstance(layout, dict) or layout.get("kind") == "castle_grounds":
        return []
    known = set(known_lots(conn, pid, sid))
    unknown_slots = []
    for idx, slot in enumerate(layout.get("buildings") or ()):
        if idx in known:
            continue
        if not isinstance(slot, dict) or slot.get("shape") in _god.NON_ENTERABLE_SHAPES:
            continue
        if not _god.town_layout.has_door(slot):
            continue
        unknown_slots.append((idx, slot))
    if not unknown_slots:
        return []
    sids = sorted({str(sl.get("structure_id")) for _i, sl in unknown_slots
                   if sl.get("structure_id")})
    meta = {}
    if sids:
        for b_id, b_blob, b_title in _rows(
            conn,
            "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.id IN $ids AND b.type = 'Structure' "
            "RETURN b.id, b.blob, coalesce(b.title, '') ORDER BY b.id",
            {"id": sid, "ids": sids},
        ):
            sub = ""
            if b_blob:
                try:
                    parsed = json.loads(b_blob)
                    if isinstance(parsed, dict):
                        sub = str(parsed.get("charter_subcategory") or "").strip()
                except (TypeError, ValueError):
                    sub = ""
            meta[b_id] = (sub, str(b_title or ""))
    kinds = set()
    for _idx, slot in unknown_slots:
        st_id = slot.get("structure_id")
        sub, ttl = meta.get(st_id, ("", "")) if st_id else ("", "")
        working, kind, _called = slot_trade(slot, sub, ttl)
        if working:
            kinds.add(kind)
    return sorted(kinds)


_TOWN_TYPES = ("Settlement", "Village")


def place_of_location(conn, node_id):
    """`(settlement_id, structure_id)` of a location node: the town or village it IS or lies in,
    and the building (Structure) it is, or its room lies in ('' on the street). ('', '') when the
    node is in no town (a fort, the road, the open country). Two fixed CONTAINS hops, never a
    variable-length path (Kuzu law 2)."""
    if not node_id or conn is None:
        return "", ""
    row = _one(conn, "MATCH (x:LocationNode {id: $id}) RETURN x.type", {"id": node_id})
    if not row:
        return "", ""
    if row[0] in _TOWN_TYPES:
        return node_id, ""
    if row[0] == "Structure":
        up = _one(
            conn,
            "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
            "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id LIMIT 1",
            {"id": node_id},
        )
        return (up[0], node_id) if up else ("", "")
    up2 = _one(
        conn,
        "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(x:LocationNode {id: $id}) "
        "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' "
        "RETURN s.id, b.id ORDER BY s.id, b.id LIMIT 1",
        {"id": node_id},
    )
    return (up2[0], up2[1]) if up2 else ("", "")


def _is_traveller_or_trip_company(conn, cid):
    """True when `cid` is riding on an active journey (`GameState.journeys` /
    `journey_runtime.travelling_cids`) or lodged as part of someone else's trip
    (`GameState.noble_visits`, or `GameState.last_trip`)."""
    try:
        from db import journey_runtime as _jr
        if cid in (_jr.last_trip_company(conn)[1] or ()):
            return True
    except Exception:
        pass
    try:
        from db import journey_runtime as _jr
        if outfit_store.has_column(conn, "GameState", "journeys"):
            jrow = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
            jraw = jrow[0] if jrow and jrow[0] else ""
            if jraw:
                js = json.loads(jraw)
                if isinstance(js, list):
                    if cid in _jr.travelling_cids(js):
                        return True
                    for j in js:
                        if isinstance(j, dict) and j.get("char_id") == cid:
                            return True
    except Exception:
        pass
    try:
        if outfit_store.has_column(conn, "GameState", "noble_visits"):
            vrow = _one(conn, "MATCH (g:GameState) RETURN g.noble_visits")
            vraw = vrow[0] if vrow and vrow[0] else ""
            if vraw:
                vs = json.loads(vraw)
                if isinstance(vs, list):
                    for v in vs:
                        if not isinstance(v, dict):
                            continue
                        if (cid == v.get("leader")
                                or cid in (v.get("companions") or ())
                                or cid in (v.get("knights") or ())
                                or cid in (v.get("guards") or ())):
                            return True
    except Exception:
        pass
    return False


def is_town_resident(conn, cid, settlement_id):
    """Would this soul KNOW the town `settlement_id` - may he be asked the way in it?

    His HOME is this settlement (`town_character._home_place`: home_id, else the roof of his
    bed) - never merely where he stands: a castle servant at the market, or a companion lodged
    at an inn, is a stranger there. A freshly raised town has NO homes recorded yet (a townsman
    minted in play has no home_id until the next boot's doctor runs), so a soul with NO home of
    any kind who is located in it counts as its own, unless he is a traveller on a journey, the
    company of someone else's trip, or a visiting merchant (merchant_stay's role marker). Fails
    closed (False)."""
    if not cid or not settlement_id or conn is None:
        return False
    try:
        from db import town_character as _tc
        hp = _tc._home_place(conn, cid)
        if hp:
            return hp == settlement_id
        hrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, ''), c.roles",
                    {"id": cid})
        if not hrow:
            return False
        if hrow[0]:
            return False        # a home is recorded and lies nowhere in a town: not his town
        from db import merchant_stay as _ms
        if _ms.is_visiting(list(hrow[1] or [])):
            return False
        if _is_traveller_or_trip_company(conn, cid):
            return False
        lrow = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(x:LocationNode) "
                          "RETURN x.id ORDER BY x.id LIMIT 1", {"id": cid})
        if not lrow:
            return False
        return place_of_location(conn, lrow[0])[0] == settlement_id
    except Exception as exc:
        print(f"[known_places] residency read skipped: {exc}")
        return False


def way_facts(conn, pid, sid, kind, learn_it=True, gen_lock=None, here_structure_id=None):
    """Plain-data hook for 'Ask the way to <kind>' (orchestrator owns prompt
    text). Finds the first unlearned (else first) working lot of `kind` in `sid`,
    optionally marks it learned with how='told', and returns structured facts
    matching SettlementTier.installTownReading's compass/pace geometry.

    `here_structure_id`: the building the asker stands in. When that very building is of
    the kind asked after (and it is not already known, or nothing else of the kind is left
    unfound), it is the answer and the facts say `in_here: True` - "it is here" - with no
    bearing; a second house of the trade elsewhere is not pointed to instead. The `in_here`
    key is on every found result."""
    target = str(kind or "").strip().lower()
    if not pid or not sid or not target or conn is None:
        return {"found": False, "settlement_id": sid or "", "kind": str(kind or "")}
    size, slots = _enriched_slots(conn, sid, gen_lock=gen_lock)
    known = set(known_lots(conn, pid, sid))
    market_slot = next((sl for _i, sl, w, k, _c in slots if w and k == "Market square"), None)
    market_idx = next((i for i, _sl, w, k, _c in slots if w and k == "Market square"), -1)
    cx = float(market_slot.get("x") or 0.0) if market_slot else size / 2.0
    cz = float(market_slot.get("z") or 0.0) if market_slot else size / 2.0

    matches = [(i, sl, k, called) for i, sl, w, k, called in slots
               if w and k.lower() == target]
    if not matches:
        return {"found": False, "settlement_id": sid, "kind": str(kind or "")}
    pick = next((m for m in matches if m[0] not in known), matches[0])
    in_here = False
    if here_structure_id:
        here = next((m for m in matches if m[1].get("structure_id") == here_structure_id), None)
        if here is not None and (here[0] not in known
                                 or all(m[0] in known for m in matches)):
            pick, in_here = here, True
    lot_idx, slot, matched_kind, called = pick

    if in_here:
        landmark, direction, paces = "here", "", 0
    elif lot_idx == market_idx:
        landmark, direction, paces = "heart", "", 0
    else:
        dx = float(slot.get("x") or 0.0) - cx
        dz = float(slot.get("z") or 0.0) - cz
        dist = math.hypot(dx, dz)
        if dist < 38.0:
            landmark = "market_square" if market_slot else "town_middle"
            direction = ""
            paces = 0
        else:
            k_dir = ((int(round(math.atan2(dz, dx) / (math.pi / 4.0))) % 8) + 8) % 8
            landmark = "market_square" if market_slot else "town_middle"
            direction = _DIRS[k_dir]
            paces = int(round(dist / 0.8 / 10.0) * 10)

    updated = (learn(conn, pid, sid, [lot_idx], "told")
               if learn_it else sorted(known))
    return {
        "found": True,
        "settlement_id": sid,
        "lot": lot_idx,
        "kind": matched_kind,
        "name": called,
        "slot_name": str(slot.get("name") or ""),
        "direction": direction,
        "paces": paces,
        "landmark": landmark,
        "in_here": in_here,
        "known_lots": updated,
    }
