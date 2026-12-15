"""town_character.py - A TOWN'S CHARACTER (Towns M2+M6, P8).

Each Settlement (Town or City) and Village has a durable local character dealt lazily
and deterministically from its settlement id on first read and stored once on its
LocationNode blob under ``blob["character"]`` via a fresh read-modify-write (the
``town_liberties._write`` pattern, preserving ``liberties`` and terrain flags).

Stored shapes (plain structured data, no prose sentences):

  Settlement (Town / City):
    {
      "trade":       {"kind": str, "name": str},
      "famous_good": {"key": str, "name": str},
      "patron":      {"name": str, "kind": str} | None,
      "rival":       {"sid": str, "name": str} | None,
      "grievance":   {"kind": str, "with": str | None, "years_ago": int},
    }

  Village (smaller character):
    {
      "trade":  {"kind": str, "name": str},
      "patron": {"name": str, "kind": str} | None,
      "rival":  {"sid": str, "name": str} | None,
    }

``facts(conn, sid)`` turns the stored record into short neutral fact strings (facts,
never spoken voice) for a dialogue prompt hook owned by the orchestrator.
"""
import copy
import json
import zlib

from db import econ
from db import econ_catalog as ec
from db import holy_day
from db import post_engine
from db import religion
from db import religion_catalog
from db import sites
from db import trade_catalog as tc
from db import weather

GRIEVANCE_KINDS = (
    "market_taken",
    "flood",
    "fire",
    "toll",
    "boundary",
    "fair_slight",
)

_SETTLEMENT_KEYS = ("trade", "famous_good", "patron", "rival", "grievance")
_VILLAGE_KEYS = ("trade", "patron", "rival")

_NON_WILD_PARENTS = frozenset({
    "Settlement", "Village", "Fortification", "Mine", "Traveler's Inn",
})

_TRADE_ACTIVITY = {
    "mill": "milling",
    "bakery": "baking",
    "brewery": "brewing",
    "fishery": "fishing",
    "saltern": "salt-making",
    "salter": "fish-salting",
    "woodcutter": "woodcutting",
    "kiln": "charcoal-burning",
    "quarry": "stone-quarrying",
    "shepherds": "sheep-keeping",
    "hunting_lodge": "hunting and trapping",
    "vineyard": "vine-growing",
    "mine": "mining",
    "smith": "smithing",
    "weaver": "weaving",
}


def _h(key) -> int:
    return zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF


def _h01(key) -> float:
    return _h(key) / 4294967296.0


def _pick(seq, key):
    return seq[_h(key) % len(seq)]


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _blob(raw) -> dict:
    try:
        v = json.loads(raw or "{}")
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def _valid_stored(ch, stype: str) -> bool:
    if not isinstance(ch, dict):
        return False
    want = _SETTLEMENT_KEYS if stype == "Settlement" else _VILLAGE_KEYS
    if set(ch.keys()) != set(want):
        return False
    tr = ch.get("trade")
    if not (isinstance(tr, dict) and tr.get("kind") and tr.get("name")):
        return False
    pat = ch.get("patron")
    if pat is not None and not (isinstance(pat, dict) and pat.get("name") and pat.get("kind")):
        return False
    riv = ch.get("rival")
    if riv is not None and not (isinstance(riv, dict) and riv.get("sid") and riv.get("name")):
        return False
    if stype == "Settlement":
        fg = ch.get("famous_good")
        if not (isinstance(fg, dict) and fg.get("key") and fg.get("name")):
            return False
        gr = ch.get("grievance")
        if not (isinstance(gr, dict) and gr.get("kind") in GRIEVANCE_KINDS
                and isinstance(gr.get("years_ago"), int)):
            return False
        w = gr.get("with")
        if w is not None and not (isinstance(w, str) and w):
            return False
    return True


def _write_character(conn, sid: str, ch: dict, overwrite: bool = False):
    """Fresh read-modify-write of ``LocationNode.blob['character']`` (the
    ``town_liberties._write`` pattern): re-reads the blob immediately before
    writing so concurrent keys (``liberties``, ``seat``, terrain flags) are kept."""
    rows = _rows(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN l.blob, l.type, l.name",
        {"id": sid},
    )
    if not rows or rows[0][1] not in ("Settlement", "Village"):
        return None
    stype = rows[0][1]
    blob = _blob(rows[0][0])
    existing = blob.get("character")
    if not overwrite and _valid_stored(existing, stype):
        return copy.deepcopy(existing)
    blob["character"] = ch
    conn.execute(
        "MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
        {"id": sid, "b": json.dumps(blob)},
    )
    return copy.deepcopy(ch)


def _hidden_of(conn, hidden) -> frozenset:
    # ANONYMOUS (P5 fix H1): a town's character is dealt once, stored on the node and spoken by its
    # souls in talk (facts_for_char), so it never learns a site only one lord has found
    return sites.hidden_ids(conn, viewer_cid="") if hidden is None else hidden


def _structure_ind_pair(sid_s: str, sname: str, sb: dict):
    if sites._resolve_landmark_kind(sname, sb) == "Iron Bog":
        return ("mine", "iron")
    k = ec._landmark_kind({"id": sid_s, "name": sname or "", "blob": sb})
    if k:
        return (str(k), "")
    return None


def _county_site_pairs(conn, county_id: str, hidden: frozenset) -> tuple[frozenset, frozenset]:
    """Return ``(visible_pairs, hidden_pairs)`` of ``(industry_kind, ore)`` across economic
    sites of ``county_id`` when ``hidden`` is non-empty; ``(frozenset(), frozenset())`` otherwise."""
    if not county_id or not hidden:
        return frozenset(), frozenset()
    vis_pairs = set()
    hid_pairs = set()
    for nid, ntype, nname, raw_b in _rows(
        conn,
        "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(n:LocationNode) "
        "WHERE n.type IN ['Mine', 'Structure'] "
        "RETURN n.id, n.type, n.name, n.blob ORDER BY n.id",
        {"cid": county_id},
    ):
        nb = _blob(raw_b)
        if ntype == "Mine":
            ore = ec.mine_ore_of({"id": nid, "name": nname or "", "blob": nb}) or "iron"
            (hid_pairs if nid in hidden else vis_pairs).add(("mine", ore))
        elif ntype == "Structure":
            pair = _structure_ind_pair(str(nid or ""), str(nname or ""), nb)
            if pair:
                (hid_pairs if nid in hidden else vis_pairs).add(pair)

    for pid, ptype, sid_s, sname, raw_b in _rows(
        conn,
        "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(p:LocationNode)"
        "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
        "RETURN p.id, p.type, s.id, s.name, s.blob ORDER BY p.id, s.id",
        {"cid": county_id},
    ):
        if ptype in sites._NON_WILD_PARENTS:
            continue
        sb = _blob(raw_b)
        pair = _structure_ind_pair(str(sid_s or ""), str(sname or ""), sb)
        if pair:
            is_hid = (sid_s in hidden) or (pid in hidden)
            (hid_pairs if is_hid else vis_pairs).add(pair)
    return frozenset(vis_pairs), frozenset(hid_pairs)


def _filter_hidden_ind_rows(inds: list, hidden: frozenset, hidden_only: frozenset) -> list:
    if not hidden or not inds:
        return inds
    out = []
    for r in inds:
        if not isinstance(r, dict):
            continue
        r_sid = str(r.get("settlement_id") or "")
        if r_sid:
            if r_sid in hidden:
                continue
            out.append(r)
            continue
        if hidden_only:
            rk = str(r.get("kind") or "")
            rore = str(r.get("ore") or "iron").lower() if rk == "mine" else ""
            if (rk, rore) in hidden_only and (
                int(r.get("level") or 0) < 1
                or bool(r.get("bog"))
                or str(r.get("id") or "").startswith("ind|")
            ):
                continue
        out.append(r)
    return out


# ---------------------------------------------------------------------------
# trade & famous good
# ---------------------------------------------------------------------------

def _county_of_place(conn, sid: str):
    row = _one(
        conn,
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {id: $id}) "
        "RETURN c.id, c.blob ORDER BY c.id LIMIT 1",
        {"id": sid},
    )
    if not row:
        return "", {}
    return str(row[0] or ""), _blob(row[1])


def _seed_county_industries_pure(conn, county_id: str, cblob: dict,
                                 hidden: frozenset = frozenset()) -> list:
    """Pure fallback when ``GameState.econ_state`` has not seeded this county yet
    (matches ``econ.ensure_seeded`` inputs without mutating ``GameState``)."""
    settlements = []
    mines = []
    landmarks = []
    for nid, ntype, nname, raw_b in _rows(
        conn,
        "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(n:LocationNode) "
        "WHERE n.type IN ['Settlement', 'Village', 'Mine', 'Structure'] "
        "RETURN n.id, n.type, n.name, n.blob ORDER BY n.id",
        {"cid": county_id},
    ):
        if nid in hidden:
            continue
        nb = _blob(raw_b)
        if ntype in ("Settlement", "Village"):
            settlements.append({"id": nid, "type": ntype, "name": nname or "", "blob": nb})
        elif ntype == "Mine":
            mines.append({"id": nid, "name": nname or "", "blob": nb})
        elif ntype == "Structure":
            landmarks.append({"id": nid, "name": nname or "", "blob": nb})

    for pid, ptype, nid, nname, raw_b in _rows(
        conn,
        "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(p:LocationNode)"
        "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
        "RETURN p.id, p.type, s.id, s.name, s.blob ORDER BY s.id",
        {"cid": county_id},
    ):
        if pid in hidden or nid in hidden:
            continue
        if ptype not in _NON_WILD_PARENTS:
            landmarks.append({"id": nid, "name": nname or "", "blob": _blob(raw_b)})

    warm_land = False
    try:
        crow = (weather.climate_table(conn).get("counties") or {}).get(county_id)
        warm_land = ec.vine_land(crow, county_id)
    except Exception:
        warm_land = False

    return ec.seed_industries(
        county_id,
        settlements,
        county_flags=cblob,
        mines=mines,
        landmarks=landmarks,
        warm_land=warm_land,
    )


def _county_econ_context(conn, county_id: str, cblob: dict,
                         hidden: frozenset = frozenset(),
                         hidden_only: frozenset = frozenset()):
    """Return ``(industries_list, stock_dict)`` for ``county_id`` without running DDL."""
    if not county_id:
        return [], {}
    st = econ.live_get(conn, "econ")
    if st is None:
        try:
            row = _one(
                conn,
                "MATCH (g:GameState) RETURN g.econ_state ORDER BY g.id LIMIT 1",
            )
            raw = (row[0] or "") if row else ""
            st = json.loads(raw) if raw else {}
        except Exception:
            st = {}
    counties = (st.get("counties") or {}) if isinstance(st, dict) else {}
    cty = counties.get(county_id) if isinstance(counties, dict) else None
    if isinstance(cty, dict):
        inds = cty.get("industries")
        stock = cty.get("stock") if isinstance(cty.get("stock"), dict) else {}
        if isinstance(inds, list) and inds:
            return _filter_hidden_ind_rows(inds, hidden, hidden_only), stock
    seeded = _seed_county_industries_pure(conn, county_id, cblob, hidden=hidden)
    return _filter_hidden_ind_rows(seeded, hidden, hidden_only), {}


def _trade_display_name(kind: str, ore: str = "") -> str:
    if kind == "mine" and ore in ec.ORE_RICHNESS and ore != "iron":
        return f"{ore.capitalize()} Mine"
    spec = ec.INDUSTRIES.get(kind)
    return str(spec["name"]) if spec else kind.replace("_", " ").title()


def _pick_trade(conn, sid: str, stype: str, sname: str, sblob: dict,
                county_id: str, cblob: dict, ind_rows: list,
                hidden: frozenset = frozenset(),
                hidden_only: frozenset = frozenset()):
    """AFTER ARGON revA2 P8 priority:
      1. county industries rows with ``settlement_id == sid`` and ``level >= 1``;
      2. county industries rows with ``settlement_id == sid`` and ``level < 1`` (potentials);
      3. county rows (unassigned built rows first, then any built county row, then any county row);
      4. fallback to child structures of ``sid`` or local ``seed_industries`` or ``mill``."""
    valid = [
        r for r in (ind_rows or ())
        if isinstance(r, dict) and r.get("kind") in ec.INDUSTRIES
    ]
    tiers = (
        [r for r in valid if str(r.get("settlement_id") or "") == sid and int(r.get("level") or 0) >= 1],
        [r for r in valid if str(r.get("settlement_id") or "") == sid and int(r.get("level") or 0) < 1],
        [r for r in valid if not str(r.get("settlement_id") or "") and int(r.get("level") or 0) >= 1],
        [r for r in valid if int(r.get("level") or 0) >= 1],
        valid,
    )
    for tier in tiers:
        if tier:
            cands = sorted({
                (str(r["kind"]), str(r.get("ore") or "") if r["kind"] == "mine" else "")
                for r in tier
            })
            kind, ore = _pick(cands, f"char|trade|{sid}")
            return {"kind": kind, "name": _trade_display_name(kind, ore)}, ore

    struct_kinds = set()
    for bid, bname, raw_b in _rows(
        conn,
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode {type: 'Structure'}) "
        "RETURN b.id, b.name, b.blob ORDER BY b.id",
        {"id": sid},
    ):
        if bid in hidden:
            continue
        k = ec.kind_for_face(bname or "", _blob(raw_b), include_mine=True)
        if k in ec.INDUSTRIES:
            struct_kinds.add((k, ""))
    if struct_kinds:
        kind, ore = _pick(sorted(struct_kinds), f"char|trade|{sid}")
        return {"kind": kind, "name": _trade_display_name(kind, ore)}, ore

    local = _filter_hidden_ind_rows(
        ec.seed_industries(
            county_id or sid,
            [{"id": sid, "type": stype, "name": sname, "blob": sblob}],
            county_flags=cblob,
        ),
        hidden,
        hidden_only,
    )
    local_cands = sorted({
        (str(r["kind"]), str(r.get("ore") or "") if r["kind"] == "mine" else "")
        for r in local if isinstance(r, dict) and r.get("kind") in ec.INDUSTRIES
    })
    if local_cands:
        kind, ore = _pick(local_cands, f"char|trade|{sid}")
        return {"kind": kind, "name": _trade_display_name(kind, ore)}, ore

    return {"kind": "mill", "name": ec.INDUSTRIES["mill"]["name"]}, ""


def _good_display_name(key: str, ore: str = "") -> str:
    if key == "ore_load" and ore in ec.ORE_RICHNESS and ore != "iron":
        return "gemstones" if ore == "gemstone" else f"{ore} ore"
    if key in ec.GOODS:
        return str(ec.good_name(key))
    raw = str(tc.good_name(key)).split(",", 1)[0].strip()
    low = raw.lower()
    for prefix in ("a ", "an "):
        if low.startswith(prefix):
            return raw[len(prefix):].strip().lower()
    return low


def _pick_famous_good(sid: str, trade_kind: str, trade_ore: str,
                      sblob: dict, cblob: dict, ind_rows: list, stock: dict,
                      no_visible_mine: bool = False) -> dict:
    """Pick a real ``trade_catalog.GOODS`` key made by ``trade_kind``; if none, a
    good the county produces."""
    cands = []
    spec = ec.INDUSTRIES.get(trade_kind)
    if spec:
        for _inputs, outputs in spec.get("recipes") or ():
            for g in outputs:
                if g in tc.GOODS and g not in cands:
                    cands.append(g)
        if not cands:
            for face in spec.get("faces") or ():
                for g, _qty in tc.SHOP_STOCK.get(face, ()):
                    if g in tc.GOODS and g != "provisions_day" and g not in cands:
                        cands.append(g)

    if not cands:
        merged = dict(cblob or {})
        merged.update(sblob or {})
        built_works = ((cblob.get("works") or {}).get("built") or {}) if isinstance((cblob or {}).get("works"), dict) else {}
        has_mine = (not no_visible_mine) and bool(
            merged.get("has_mine_works")
            or built_works.get("mine_works")
            or built_works.get("ind:mine")
            or any(isinstance(r, dict) and r.get("kind") == "mine" and int(r.get("level") or 0) >= 1
                   for r in (ind_rows or ()))
        )
        if no_visible_mine:
            merged["has_mine_works"] = False
        cands = [g for g in tc.produce_of(merged, has_mine_works=has_mine) if g in tc.GOODS]

    if not cands and isinstance(stock, dict):
        cands = sorted(
            g for g, qty in stock.items()
            if g in tc.GOODS
            and g != "provisions_day"
            and (not no_visible_mine or g != "ore_load")
            and float(qty or 0) > 0
        )

    if not cands:
        cands = ["grain_sack"]

    key = _pick(cands, f"char|good|{sid}")
    return {"key": key, "name": _good_display_name(key, trade_ore)}


# ---------------------------------------------------------------------------
# faith & patron
# ---------------------------------------------------------------------------

def _place_locs(conn, sid: str) -> list:
    """``sid`` and its Structure / Room children (2 CONTAINS hops; Kuzu law 3)."""
    ids, frontier = {sid}, [sid]
    for _hop in range(2):
        kids = [
            r[0] for r in _rows(
                conn,
                "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode) "
                "WHERE p.id IN $ids RETURN DISTINCT l.id ORDER BY l.id",
                {"ids": frontier},
            )
        ]
        kids = [k for k in kids if k and k not in ids]
        if not kids:
            break
        ids.update(kids)
        frontier = kids
    return sorted(ids)


def _majority_faith(conn, sid: str, county_id: str) -> str:
    """Majority open faith of living non-Player souls located under ``sid`` when
    populated (>= 2 souls, or >= 1 when standalone), else ``holy_day.place_faith``
    / ``religion.county_faith``."""
    ids = _place_locs(conn, sid)
    tally = {}
    try:
        rel_rows = _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
            "AND NOT 'Player' IN c.roles "
            "MATCH (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.id",
            {"ids": ids},
        )
    except Exception:
        rel_rows = _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.id IN $ids AND NOT 'Player' IN c.roles "
            "MATCH (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.id",
            {"ids": ids},
        )
    for (rid,) in rel_rows:
        fid = religion_catalog.resolve_id(rid)
        tally[fid] = tally.get(fid, 0) + 1

    total = sum(tally.values())
    if total >= 2 or (total >= 1 and not county_id):
        return sorted(tally, key=lambda f: (-tally[f], f))[0]

    base = holy_day.place_faith(conn, sid) or religion.county_faith(conn, sid) or "rel_catholic"
    return religion_catalog.resolve_id(base)


def _pick_patron(sid: str, faith_id: str):
    """Patron or chief holy observance from ``religion_catalog.CATALOG``:
      - Christian ``dedications``: ``kind == 'saint'`` (or ``'dedication'`` for Hagia Sophia);
      - Sisters of the Moon ``dedications``: ``kind == 'aspect'``;
      - Pagan ``dedications`` (Norse, Slavic): ``kind == 'god'``;
      - Faiths without ``dedications`` that keep ``holy_days.festivals``
        (Sunni, Jewish, Tengri, Bogomil): ``kind == 'holy_day'``;
      - Faiths with neither (Atheism): ``None``."""
    rid = religion_catalog.resolve_id(faith_id)
    entry = religion_catalog.get(rid)
    dedications = list(entry.get("dedications") or [])
    if dedications:
        name = str(_pick(dedications, f"char|patron|{sid}"))
        group = entry.get("group")
        if group == "christian":
            kind = "dedication" if name == "Hagia Sophia" else "saint"
        elif rid == "rel_matriarchal":
            kind = "aspect"
        else:
            kind = "god"
        return {"name": name, "kind": kind}

    festivals = list((entry.get("holy_days") or {}).get("festivals") or [])
    if festivals:
        fest = _pick(festivals, f"char|patron|{sid}")
        return {"name": str(fest["name"]), "kind": "holy_day"}

    return None


# ---------------------------------------------------------------------------
# rival & grievance
# ---------------------------------------------------------------------------

def _dedup_places(rows, exclude_sid: str, hidden: frozenset = frozenset()) -> list:
    seen = set()
    out = []
    for r_sid, r_name in rows:
        if not r_sid or r_sid == exclude_sid or r_sid in seen or r_sid in hidden:
            continue
        seen.add(r_sid)
        out.append((str(r_sid), str(r_name or r_sid)))
    return out


def _border_counties(conn, county_id: str) -> list:
    if not county_id:
        return []
    return [
        r[0] for r in _rows(
            conn,
            "MATCH (c:LocationNode {id: $cid})-[:BORDERS]-(n:LocationNode {type: 'County'}) "
            "WHERE n.id <> $cid RETURN DISTINCT n.id ORDER BY n.id",
            {"cid": county_id},
        )
        if r[0]
    ]


def _sea_neighbour_counties(conn, county_id: str) -> list:
    if not county_id:
        return []
    return [
        r[0] for r in _rows(
            conn,
            "MATCH (c:LocationNode {id: $cid})-[:BORDERS]-(sea:LocationNode {type: 'Sea'})"
            "-[:BORDERS]-(n:LocationNode {type: 'County'}) "
            "WHERE n.id <> $cid RETURN DISTINCT n.id ORDER BY n.id",
            {"cid": county_id},
        )
        if r[0]
    ]


def _places_in_counties(conn, cids: list, ntype: str, exclude_sid: str,
                        hidden: frozenset = frozenset()) -> list:
    if not cids:
        return []
    rows = _rows(
        conn,
        "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode {type: $t}) "
        "WHERE c.id IN $cids AND s.id <> $sid "
        "RETURN s.id, s.name ORDER BY s.id",
        {"cids": cids, "t": ntype, "sid": exclude_sid},
    )
    return _dedup_places(rows, exclude_sid, hidden)


def _pick_rival(conn, sid: str, stype: str, county_id: str,
                hidden: frozenset = frozenset()):
    """AFTER ARGON revA2 P8 rule:
      - Settlement: another Settlement of the same county, else one in a BORDERS
        county (ORDER BY id), else across bordering Sea / elsewhere in the world.
      - Village: another Village of the same county, else one in a BORDERS county,
        else a Settlement in the same or BORDERS county (ORDER BY id), else elsewhere."""
    b_cids = _border_counties(conn, county_id)
    if stype == "Settlement":
        cands = _places_in_counties(conn, [county_id] if county_id else [], "Settlement", sid, hidden)
        if not cands:
            cands = _places_in_counties(conn, b_cids, "Settlement", sid, hidden)
        if not cands:
            sea_cids = _sea_neighbour_counties(conn, county_id)
            cands = _places_in_counties(conn, sea_cids, "Settlement", sid, hidden)
        if not cands:
            cands = _dedup_places(
                _rows(
                    conn,
                    "MATCH (s:LocationNode {type: 'Settlement'}) WHERE s.id <> $sid "
                    "RETURN s.id, s.name ORDER BY s.id",
                    {"sid": sid},
                ),
                sid,
                hidden,
            )
    else:
        cands = _places_in_counties(conn, [county_id] if county_id else [], "Village", sid, hidden)
        if not cands:
            cands = _places_in_counties(conn, b_cids, "Village", sid, hidden)
        if not cands:
            near = ([county_id] if county_id else []) + b_cids
            cands = _places_in_counties(conn, near, "Settlement", sid, hidden)
        if not cands:
            sea_cids = _sea_neighbour_counties(conn, county_id)
            cands = (
                _places_in_counties(conn, sea_cids, "Village", sid, hidden)
                or _places_in_counties(conn, sea_cids, "Settlement", sid, hidden)
            )
        if not cands:
            cands = _dedup_places(
                _rows(
                    conn,
                    "MATCH (s:LocationNode) "
                    "WHERE (s.type = 'Village' OR s.type = 'Settlement') AND s.id <> $sid "
                    "RETURN s.id, s.name ORDER BY s.id",
                    {"sid": sid},
                ),
                sid,
                hidden,
            )

    if not cands:
        return None
    rsid, rname = _pick(cands, f"char|rival|{sid}")
    return {"sid": rsid, "name": rname}


def _pick_grievance(sid: str, rival, merged_blob: dict) -> dict:
    wet = bool(merged_blob.get("has_river") or merged_blob.get("has_sea"))
    rsid = rival["sid"] if isinstance(rival, dict) and rival.get("sid") else None
    kinds = [
        k for k in GRIEVANCE_KINDS
        if (k != "flood" or wet) and (k != "fair_slight" or rsid is not None)
    ]
    kind = _pick(kinds, f"char|griev_kind|{sid}")
    if kind in ("flood", "fire"):
        with_who = None
    elif kind == "fair_slight":
        with_who = rsid
    elif kind == "boundary":
        with_who = rsid if (rsid and _h01(f"char|griev_with|{sid}") < 0.75) else "lord"
    elif kind == "market_taken":
        with_who = rsid if (rsid and _h01(f"char|griev_with|{sid}") < 0.65) else "lord"
    else:  # toll
        with_who = "lord" if (not rsid or _h01(f"char|griev_with|{sid}") < 0.70) else rsid

    years_ago = 3 + (_h(f"char|griev_yr|{sid}") % 22)
    return {"kind": kind, "with": with_who, "years_ago": int(years_ago)}


def _settlement_has_own_kind(sid: str, stype: str, sblob: dict, tk: str) -> bool:
    if tk == "vineyard":
        return True
    fl = ec._settlement_flags({"blob": sblob})
    if tk == "hunting_lodge":
        return bool(fl["has_forest"])
    if stype == "Village":
        if tk == "mill":
            return bool(fl["has_river"] or fl["has_plains"])
        if tk == "fishery":
            return bool(fl["has_river"] or fl["has_sea"])
        if tk == "saltern":
            return bool(fl["has_sea"])
        if tk == "woodcutter":
            return bool(fl["has_forest"])
        if tk == "kiln":
            return bool(fl["has_forest"] and ec.h01(f"ind|{sid}|kiln") < 0.6)
        if tk == "shepherds":
            return bool(fl["on_hills"] or fl["has_mountain"])
        return False
    if tk in ("bakery", "smith"):
        return True
    if tk == "mill":
        return bool(fl["has_river"] or fl["has_plains"])
    if tk in ("fishery", "salter"):
        return bool(fl["has_river"] or fl["has_sea"])
    if tk == "quarry":
        return bool(fl["has_mountain"])
    if tk in ("brewery", "weaver"):
        return bool(sblob.get("kind") == "City" or ec.h01(f"ind|{sid}|{tk}") < 0.6)
    return False


def _county_visible_settlement_kinds(conn, county_id: str, hidden: frozenset) -> frozenset:
    if not county_id or not hidden:
        return frozenset()
    kinds = set()
    has_town = False
    for s_id, s_type, raw_sb in _rows(
        conn,
        "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN s.id, s.type, s.blob ORDER BY s.id",
        {"cid": county_id},
    ):
        if s_id in hidden:
            continue
        if s_type == "Settlement":
            has_town = True
        sb = _blob(raw_sb)
        for k in ec.INDUSTRIES:
            if k != "vineyard" and _settlement_has_own_kind(str(s_id or ""), str(s_type or ""), sb, k):
                kinds.add(k)
    if has_town:
        kinds.add("mill")
    return frozenset(kinds)


def _famous_good_ore(fg: dict) -> str:
    low = str(fg.get("name") or "").strip().lower()
    if "gemstone" in low:
        return "gemstone"
    for ore in ("gold", "silver", "copper", "iron"):
        if ore in low:
            return ore
    return ""


def _stored_character_leaks_hidden(conn, sid: str, stype: str, sblob: dict,
                                   ch: dict, hidden: frozenset) -> bool:
    if not hidden or not isinstance(ch, dict):
        return False
    riv = ch.get("rival")
    if isinstance(riv, dict) and riv.get("sid") in hidden:
        return True
    gr = ch.get("grievance")
    if isinstance(gr, dict) and gr.get("with") in hidden:
        return True
    tr = ch.get("trade") or {}
    tk = str(tr.get("kind") or "")
    trade_own = _settlement_has_own_kind(sid, stype, sblob, tk)
    fg = ch.get("famous_good")
    fg_is_ore = isinstance(fg, dict) and fg.get("key") == "ore_load"
    if trade_own and not fg_is_ore:
        return False
    county_id, _cblob = _county_of_place(conn, sid)
    if not county_id:
        return False
    vis_pairs, hid_pairs = _county_site_pairs(conn, county_id, hidden)
    hidden_only = hid_pairs - vis_pairs
    if fg_is_ore:
        no_vis_mine = (
            any(p[0] == "mine" for p in hid_pairs)
            and not any(p[0] == "mine" for p in vis_pairs)
        )
        if no_vis_mine:
            return True
        fg_ore = _famous_good_ore(fg)
        if fg_ore and ("mine", fg_ore) in hidden_only:
            return True
    if trade_own or not hidden_only:
        return False
    tore = (ec.mine_ore_of(str(tr.get("name") or "")) or "iron") if tk == "mine" else ""
    if (tk, tore) not in hidden_only:
        return False
    if tk != "mine" and tk in _county_visible_settlement_kinds(conn, county_id, hidden):
        return False
    return True


def _deal(conn, sid: str, stype: str, sname: str, sblob: dict,
          hidden: frozenset = frozenset()) -> dict:
    county_id, cblob = _county_of_place(conn, sid)
    vis_pairs, hid_pairs = _county_site_pairs(conn, county_id, hidden)
    hidden_only = hid_pairs - vis_pairs
    no_vis_mine = (
        any(p[0] == "mine" for p in hid_pairs)
        and not any(p[0] == "mine" for p in vis_pairs)
    )
    ind_rows, stock = _county_econ_context(conn, county_id, cblob, hidden, hidden_only)
    trade, trade_ore = _pick_trade(
        conn, sid, stype, sname, sblob, county_id, cblob, ind_rows, hidden, hidden_only
    )
    faith_id = _majority_faith(conn, sid, county_id)
    patron = _pick_patron(sid, faith_id)
    rival = _pick_rival(conn, sid, stype, county_id, hidden)

    if stype == "Village":
        return {
            "trade": trade,
            "patron": patron,
            "rival": rival,
        }

    famous_good = _pick_famous_good(
        sid, trade["kind"], trade_ore, sblob, cblob, ind_rows, stock, no_vis_mine
    )
    merged_blob = dict(cblob)
    merged_blob.update(sblob)
    grievance = _pick_grievance(sid, rival, merged_blob)
    return {
        "trade": trade,
        "famous_good": famous_good,
        "patron": patron,
        "rival": rival,
        "grievance": grievance,
    }


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def _guard():
    """tick_engine's Kuzu guard when the engine is importable (always in the game; a bare
    probe may lack it), else a no-op."""
    try:
        import tick_engine
        return tick_engine.kuzu_guard()
    except Exception:
        import contextlib
        return contextlib.nullcontext()


def of(conn, sid, *, hidden=None) -> dict | None:
    """Return the character dict of settlement/village ``sid``, dealing and
    storing it lazily on ``blob['character']`` on first read. Returns ``None``
    when ``sid`` is missing or is neither a ``Settlement`` nor a ``Village``."""
    if not sid or not isinstance(sid, str):
        return None
    row = _one(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.name, l.blob",
        {"id": sid},
    )
    if not row or row[0] not in ("Settlement", "Village"):
        return None
    hid = _hidden_of(conn, hidden)
    if sid in hid:
        return None
    stype = row[0]
    sname = str(row[1] or sid)
    sblob = _blob(row[2])
    existing = sblob.get("character")
    if _valid_stored(existing, stype) and not _stored_character_leaks_hidden(
        conn, sid, stype, sblob, existing, hid
    ):
        return copy.deepcopy(existing)
    # The first read DEALS and WRITES the blob, and this is reached from the chat-stream worker
    # thread (dialogue prompt assembly) as well as the request thread: the multi-statement
    # read-deal-write takes the connection's guard like every other background Kuzu writer
    # (tick_engine.kuzu_guard, an RLock: free on a thread that already holds it), and re-reads
    # the blob inside it so two threads never deal one town twice. Never called inside an open
    # transaction (callers: the dialogue builder, the Towns book, the town panel).
    with _guard():
        row2 = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": sid})
        leaked = False
        if row2:
            sblob = _blob(row2[0])
            existing = sblob.get("character")
            if _valid_stored(existing, stype):
                if not _stored_character_leaks_hidden(conn, sid, stype, sblob, existing, hid):
                    return copy.deepcopy(existing)
                leaked = True
        ch = _deal(conn, sid, stype, sname, sblob, hidden=hid)
        return _write_character(conn, sid, ch, overwrite=leaked)


def _loc_name(conn, loc_id: str, fallback: str = "") -> str:
    if not loc_id:
        return fallback
    row = _one(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN l.name",
        {"id": loc_id},
    )
    return str(row[0]) if row and row[0] else fallback


def _years_phrase(years_ago: int) -> str:
    if years_ago <= 5:
        return "a few years ago"
    if years_ago <= 12:
        return "some years ago"
    return "many years ago"


# PROMPT TEXT - orchestrator owns wording when wired into dialogue prompts.
def facts(conn, sid, *, hidden=None, _ch=None) -> list[str]:
    """Short neutral fact strings describing ``sid``'s local character (facts,
    not spoken voice; no raw node ids). Returns ``[]`` for unknown / non-town ids."""
    hid = _hidden_of(conn, hidden)
    if not sid or not isinstance(sid, str) or sid in hid:
        return []
    ch = _ch if _ch is not None else of(conn, sid, hidden=hid)
    if not ch:
        return []
    place = _loc_name(conn, sid, "this place")
    out = []

    tr = ch["trade"]
    activity = _TRADE_ACTIVITY.get(tr["kind"], tr["name"].lower())
    fg = ch.get("famous_good")
    if isinstance(fg, dict) and fg.get("name"):
        out.append(f"{place} lives by {activity} and is known for {fg['name']}.")
    else:
        out.append(f"{place} lives chiefly by {activity}.")

    pat = ch.get("patron")
    if isinstance(pat, dict) and pat.get("name"):
        pkind = pat.get("kind")
        pname = pat["name"]
        if pkind == "saint":
            out.append(f"Patron of {place}: {pname}.")
        elif pkind == "dedication":
            out.append(f"Church dedication of {place}: {pname}.")
        elif pkind == "god":
            out.append(f"Chief god honoured in {place}: {pname}.")
        elif pkind == "aspect":
            out.append(f"Face of the Moon honoured in {place}: {pname}.")
        else:
            out.append(f"Chief holy day kept in {place}: {pname}.")

    riv = ch.get("rival")
    rival_name = ""
    if isinstance(riv, dict) and riv.get("sid") and riv["sid"] not in hid:
        rival_name = _loc_name(conn, riv["sid"], riv.get("name") or "")
        if rival_name:
            out.append(f"Neighbouring rival of {place}: {rival_name}.")

    gr = ch.get("grievance")
    if isinstance(gr, dict) and gr.get("kind") in GRIEVANCE_KINDS:
        gkind = gr["kind"]
        gwith = gr.get("with")
        span = _years_phrase(int(gr.get("years_ago") or 5))
        other = ""
        if gwith and gwith != "lord" and gwith not in hid:
            if isinstance(riv, dict) and gwith == riv.get("sid") and rival_name:
                other = rival_name
            else:
                other = _loc_name(conn, gwith, "")
        if gkind == "flood":
            out.append(f"Old calamity in {place}: a flood {span}.")
        elif gkind == "fire":
            out.append(f"Old calamity in {place}: a fire {span}.")
        elif gkind == "market_taken":
            if gwith == "lord" or not other:
                out.append(f"Old grievance in {place}: market custom taken by the lord's house {span}.")
            else:
                out.append(f"Old grievance in {place}: trade drawn away to {other}'s market {span}.")
        elif gkind == "toll":
            if gwith == "lord" or not other:
                out.append(f"Old grievance in {place}: a toll laid by the lord's house {span}.")
            else:
                out.append(f"Old grievance in {place}: a toll exacted at {other} {span}.")
        elif gkind == "boundary":
            if gwith == "lord" or not other:
                out.append(f"Old grievance in {place}: a boundary dispute with the lord's demesne from {span}.")
            else:
                out.append(f"Old grievance in {place}: a boundary dispute with {other} from {span}.")
        elif gkind == "fair_slight" and other:
            out.append(f"Old grievance in {place}: a slight by folk of {other} at a fair {span}.")

    wall = _wall_fact(conn, sid, place)
    if wall:
        out.append(wall)
    return out


def _wall_fact(conn, sid: str, place: str) -> str:
    """P10: one neutral line when the town stands walled (its wall_level, or the walls it was drawn with);
    derived on every read and never stored on the character."""
    try:
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob, l.name", {"id": sid})
        if not row or row[0] != "Settlement":
            return ""
        from db import town_layout, town_plots
        blob = _blob(row[1])
        lay = None
        city = town_layout.kind_for("Settlement", blob, row[2] or "") == "City"
        if town_plots.blob_wall_level(blob) is None and not city:
            # the cached layout, else the plan it would be drawn with (pure: an unvisited town has no file)
            lay = town_plots._layout_for(conn, sid, blob, None, "Settlement", row[2] or "")
        lvl = town_plots.wall_level(blob, lay if isinstance(lay, dict) else None, city=city)
    except Exception:
        return ""
    if lvl >= 2:
        return f"{place} stands within stone walls and gates."
    if lvl == 1:
        return f"{place} stands within a ditch and palisade."
    return ""


def _place_of_char_safe(conn, cid: str):
    try:
        return post_engine.place_of_char(conn, cid)
    except Exception:
        row = _one(
            conn,
            "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(x:LocationNode) "
            "RETURN x.id, x.type",
            {"id": cid},
        )
        if not row:
            return None
        xid, xtype = row
        if xtype in ("Fortification", "Settlement", "Village"):
            return xid
        for hops in ("-[:CONTAINS]->", "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"):
            up = _one(
                conn,
                f"MATCH (p:LocationNode){hops}(x:LocationNode {{id: $id}}) "
                "WHERE p.type IN ['Fortification', 'Settlement', 'Village'] "
                "RETURN p.id ORDER BY p.id LIMIT 1",
                {"id": xid},
            )
            if up:
                return up[0]
        return None


def _home_place(conn, cid: str, hidden=None):
    """The settlement-or-fort a soul's HOME lies in, or None (towns-m2m6 F3).

    `home_id` is "the address that survives" a soul being physically moved
    (schema.py, Durable home); the LOCATED_IN anchor is only where he stands now, and
    `place_of_char` falls back to it (a castle servant walking the market, a companion
    lodged at an inn would read as the town's own). So: home_id first, resolved up to its
    place; only a soul with NO home_id falls back to the roof his own bed (SLEEPS_AT) stands
    under, never to where he happens to stand."""
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')",
               {"id": cid})
    home = (row[0] if row else "") or ""
    if home:
        hid = _hidden_of(conn, hidden)
        if home in hid:
            return None
        hrow = _one(conn, "MATCH (x:LocationNode {id: $id}) RETURN x.type", {"id": home})
        if not hrow:
            return None
        if hrow[0] in ("Fortification", "Settlement", "Village"):
            return home
        for hops in ("-[:CONTAINS]->", "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"):
            up = _one(
                conn,
                f"MATCH (p:LocationNode){hops}(x:LocationNode {{id: $id}}) "
                "WHERE p.type IN ['Fortification', 'Settlement', 'Village'] "
                "RETURN p.id ORDER BY p.id LIMIT 1",
                {"id": home},
            )
            if up:
                return None if up[0] in hid else up[0]
        return None
    bed = _one(
        conn,
        "MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)"
        "<-[:SLEEPS_AT]-(c:Character {id: $id}) "
        "WHERE p.type IN ['Fortification', 'Settlement', 'Village'] "
        "RETURN p.id, b.id, r.id ORDER BY p.id, b.id, r.id LIMIT 1",
        {"id": cid},
    )
    if not bed:
        return None
    hid = _hidden_of(conn, hidden)
    if bed[0] in hid or bed[1] in hid or bed[2] in hid:
        return None
    return bed[0]


def facts_for_char(conn, cid, *, hidden=None) -> list[str]:
    """Convenience hook for dialogue assembly: ``facts(conn, sid)`` when the town is
    ``cid``'s OWN place (his home is that Settlement or Village), else ``[]``. Standing in
    a town, or lodging at its inn, does not make its character one's own."""
    if not cid or not isinstance(cid, str):
        return []
    hid = _hidden_of(conn, hidden)
    place_id = _home_place(conn, cid, hidden=hid)
    if not place_id or place_id in hid:
        return []
    return facts(conn, place_id, hidden=hid)
