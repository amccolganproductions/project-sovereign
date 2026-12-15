"""Arms in the world: the one place a coat is MINTED, and the reads.

The generator (db/heraldry.py) is pure; this module is its only writer. Two
stores, one each, no third:
  - `House.arms`     a noble house's arms (House.name = Character.dynasty, the
                     house db/houses.py guarantees for nobles and the titled);
  - `TitleNode.arms` a title's own, territorial arms (field = its map colour).
Both hold the spec JSON (< 1.5 KB) or ''.

MINTING HAPPENS ON WRITE PATHS ONLY (heraldry plan D3): `ensure_world_arms`
runs as a RUNTIME doctor each boot (cheap when nothing is missing: two reads)
and after the forge. It is never called from a request that only reads -
character_dossier runs on a reader connection that must never write - and
never inside an open transaction (a rolled-back big STRING wedges the row).
A house founded in play (titles.transfer) gets its arms at the next pass; until
then it reads as having none, and the face keeps its initial disc.

Order is deterministic: houses sorted by name, then titles by id, each rolled
against every coat already in the world, so the same world mints the same arms.
"""
import json

from db import heraldry as H
from db import houses


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _load(text):
    if not text:
        return None
    try:
        spec = json.loads(text)
    except (TypeError, ValueError):
        return None
    return spec if isinstance(spec, dict) and spec.get("field") else None


def _world_seed(conn):
    row = _rows(conn, "MATCH (g:GameState) RETURN g.id, coalesce(g.world_name, '')")
    return f"{row[0][0]}|{row[0][1]}" if row else "world"


_TIER_RANK = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}


def _realm_index(conn):
    """(tier by title, de facto liege by title, top title by holder)."""
    tier = dict(_rows(conn, "MATCH (t:TitleNode) RETURN t.id, t.tier"))
    liege = dict(_rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
                             "RETURN a.id, b.id ORDER BY a.id, b.id"))
    top = {}
    for cid, tid in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                "WHERE coalesce(c.is_dead, false) = false "
                                "RETURN c.id, t.id ORDER BY c.id, t.id"):
        best = top.get(cid)
        if best is None or _TIER_RANK.get(tier.get(tid), 0) > _TIER_RANK.get(tier.get(best), 0):
            top[cid] = tid
    return tier, liege, top


def _kingdom_of(tid, tier, liege):
    seen = set()
    while tid and tid not in seen:
        seen.add(tid)
        if tier.get(tid) in ("King", "Emperor"):
            return tid
        tid = liege.get(tid)
    return ""


def _houses_in_world(conn):
    """{house: kingdom title id or ''} for every house a living noble or a
    living title holder belongs to. The kingdom is that of the house member
    holding the highest title (the neighbour preference groups by it)."""
    tier, liege, top = _realm_index(conn)
    best = {}  # house -> (rank, kingdom)
    # Nobles, plus the titled (`top`, living holders) - joined in Python, not
    # by a correlated EXISTS (unreliable in Kuzu 0.11).
    souls = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                        "AND coalesce(c.is_noble, false) = true "
                        "RETURN c.id, coalesce(c.dynasty, ''), c.name, true ORDER BY c.id")
    seen = {r[0] for r in souls}
    lowborn = sorted(set(top) - seen)
    if lowborn:
        souls += _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                             "RETURN c.id, coalesce(c.dynasty, ''), c.name, "
                             "coalesce(c.is_noble, false) ORDER BY c.id", {"ids": lowborn})
    for cid, dyn, name, noble in souls:
        house = houses.house_of_row(dyn, name, noble, titled=cid in top)
        if not house:
            continue
        t = top.get(cid)
        rank = _TIER_RANK.get(tier.get(t), 0) if t else 0
        kingdom = _kingdom_of(t, tier, liege) if t else ""
        if house not in best or rank > best[house][0]:
            best[house] = (rank, kingdom)
    return {h: k for h, (_r, k) in best.items()}


def _title_field(conn):
    """{title id: tincture} - a title's field is its realm's MAP colour (the
    political overlay's, through castle_style's mirror of it)."""
    from db.castle_style import realm_colour
    out = {}
    for tid, lid, ltype in _rows(
            conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                  "RETURN t.id, l.id, l.type ORDER BY t.id, l.id"):
        if tid not in out and ltype in ("County", "Duchy", "Kingdom"):
            out[tid] = H.tincture_of_rgb(realm_colour(lid))
    return out


def ensure_world_arms(conn, day_ord=0):
    """Mint the arms every house and title lacks. Idempotent; no transaction
    (each write auto-commits). Returns {'houses': n, 'titles': n, 'crowded': n}."""
    seed = _world_seed(conn)
    have_house = {n: _load(a) for n, a in _rows(
        conn, "MATCH (h:House) RETURN h.name, coalesce(h.arms, '') ORDER BY h.name")}
    have_title = {t: _load(a) for t, a in _rows(
        conn, "MATCH (t:TitleNode) RETURN t.id, coalesce(t.arms, '') ORDER BY t.id")}
    taken = [s for s in list(have_house.values()) + list(have_title.values()) if s]
    world_houses = _houses_in_world(conn)
    kingdom_charges = {}
    for h, k in world_houses.items():
        s = have_house.get(h)
        if s and k and s.get("charge"):
            kingdom_charges.setdefault(k, set()).add(s["charge"]["kind"])

    tally = {"houses": 0, "titles": 0, "crowded": 0}
    for house in sorted(world_houses):
        if have_house.get(house):
            continue
        k = world_houses[house]
        spec = H.roll_arms(f"{seed}|house|{house}", taken=taken,
                           avoid_charges=tuple(sorted(kingdom_charges.get(k, ()))))
        tally["crowded"] += bool(spec.pop("_crowded", False))
        text = json.dumps(spec, separators=(",", ":"))
        if house in have_house:  # a row with empty or unreadable arms
            conn.execute("MATCH (h:House {name: $n}) SET h.arms = $a",
                         {"n": house, "a": text})
        else:
            conn.execute("CREATE (h:House {name: $n, arms: $a, minted_day: $d})",
                         {"n": house, "a": text, "d": int(day_ord or 0)})
        taken.append(spec)
        if k and spec.get("charge"):
            kingdom_charges.setdefault(k, set()).add(spec["charge"]["kind"])
        tally["houses"] += 1

    fields = _title_field(conn)
    for tid in sorted(have_title):
        if have_title[tid]:
            continue
        spec = H.roll_arms(f"{seed}|title|{tid}", field_tincture=fields.get(tid),
                           taken=taken)
        tally["crowded"] += bool(spec.pop("_crowded", False))
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.arms = $a",
                     {"t": tid, "a": json.dumps(spec, separators=(",", ":"))})
        taken.append(spec)
        tally["titles"] += 1
    return tally


# ------------------------------------------------------------------ reads

def house_arms(conn, names):
    """{house: spec} for those of `names` that have arms. Read-only."""
    names = sorted({n for n in names if n})
    if not names:
        return {}
    out = {}
    for n, a in _rows(conn, "MATCH (h:House) WHERE h.name IN $ns "
                            "RETURN h.name, coalesce(h.arms, '')", {"ns": names}):
        s = _load(a)
        if s:
            out[n] = s
    return out


def title_arms(conn, tids):
    """{title id: spec} for those of `tids` that have arms. Read-only."""
    tids = sorted({t for t in tids if t})
    if not tids:
        return {}
    out = {}
    for t, a in _rows(conn, "MATCH (t:TitleNode) WHERE t.id IN $ts "
                            "RETURN t.id, coalesce(t.arms, '')", {"ts": tids}):
        s = _load(a)
        if s:
            out[t] = s
    return out


def houses_of(conn, cids):
    """{cid: house} for those of `cids` who have a house (noble or titled).
    Read-only; no knowledge gate - callers apply theirs."""
    cids = sorted({c for c in cids if c})
    if not cids:
        return {}
    titled = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id IN $ids "
              "RETURN DISTINCT c.id", {"ids": cids})}
    out = {}
    for cid, dyn, name, noble in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "RETURN c.id, coalesce(c.dynasty, ''), c.name, "
                  "coalesce(c.is_noble, false)", {"ids": cids}):
        h = houses.house_of_row(dyn, name, noble, titled=cid in titled)
        if h:
            out[cid] = h
    return out


def arms_of_characters(conn, cids):
    """{cid: {"house": name, "arms": spec}} for those of `cids` whose house
    has arms. Read-only; NO knowledge gate (the API applies it)."""
    hs = houses_of(conn, cids)
    arms = house_arms(conn, hs.values())
    return {cid: {"house": h, "arms": arms[h]} for cid, h in hs.items() if h in arms}
