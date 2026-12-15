"""holy_sites.py - where each faith's pilgrims go (scarcity plan v2.18 B).

ONE store: GameState.religion_state["holy_sites"] =
    {site_loc_id: {faith, rank: "great" | "shrine", county, name, relic, x, y}}
filled ONCE per world by `ensure`, deterministically (keyed hashes, no `random`), from places that
already exist. No new geography.

WHICH FAITHS. Every faith that is the state religion of at least one county (the county's Count
title's STATE_RELIGION, the same answer as religion.county_faith) and has houses of its own
(religion_catalog buildings; the secret-only atheism anchor has none).

HOW MANY. 1 site for a faith of up to 3 counties, 2 for up to 10, 3 above that (never more sites
than the faith has counties: one site to a county).

THE GREAT CHURCH. The faith's heartland is the one of its own counties nearest the centre of all of
them (the mean of their map coordinates; ties by id). Its great church is, in that county:
the Cathedral lot, else the largest Church lot, else the largest Chapel lot, else the county town.

THE LOTS ARE LAZY. A settlement's chartered lots (Cathedral, Church, Shrine...) are only built when
the player first walks into it (measured on two worlds: one settlement in 98 holds any), so a
fresh world holds almost no church lots. The site is therefore a real LocationNode that EXISTS
now: the lot where there is one, else the county's market town (its first Settlement) for the great
church and a village for a shrine. The id is stored, so a lot built later never moves a site.

THE SHRINES. In other counties of the faith: a Monastery lot, else a wild 'Isolated Monastery',
else a Shrine lot, else a village (keyed pick), else the county town. The county is picked by a
keyed hash that prefers one far from the sites already chosen.

THE RELIC is a short noun phrase in the faith's own vocabulary, from the word lists below. It is
fixed narration for a PLACE NAME: never a voice line, and it never goes into an LLM prompt.

READERS (pure, no DB): of_faith, nearest. `view(conn)` is the payload for the Rulers window's Faith
section and the map (GET /api/world/holy_sites in rulers_api). `sites_of(conn)` reads the store, or
computes it in memory (never writes) when the world has not been filled yet.

THE WRITE. `ensure(conn, rel_state)` with the econ/religion dict the enclosing pass already holds
MUTATES that dict and leaves the saving to its owner (a second load/save inside a pass is
clobbered by the pass's own save). With rel_state=None it loads, fills and saves the column itself
(the world doctor at boot, which holds nothing).
"""
import json
import math
import zlib

from db import religion_catalog as catalog

GREAT, SHRINE = "great", "shrine"

# up to this many counties -> that many sites
_SITE_STEPS = ((3, 1), (10, 2))
_MAX_SITES = 3

# charter subcategories that make a great church, best first, and a shrine, best first
_GREAT_KINDS = ("Cathedral", "Church", "Chapel")
_SHRINE_KINDS = ("Monastery", "Isolated Monastery", "Shrine")
_WILD_MONASTERY = "Isolated Monastery"


def _h(key):
    return zlib.crc32(key.encode())


def _h01(key):
    return (_h(key) % 100_000) / 100_000.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# the relic word lists - fixed narration for a place name (never a voice line)
# ---------------------------------------------------------------------------
# faith id -> (names, great templates, shrine templates). {n} is a name from the first list.
_SAINTS_W = ("Aldhelm", "Swithun", "Oswald", "Wilfrid", "Chad", "Dunstan", "Alban", "Hilda", "Bede",
             "Aidan", "Etheldreda", "Cuthbert", "Edmund", "Margaret", "Peter")
_SAINTS_E = ("Basil", "Nicholas", "Demetrios", "Cyril", "Methodius", "Clement", "Theodosius",
             "Gregory", "Sava", "Athanasius", "Photios")
_RELICS = {
    "rel_catholic": (
        _SAINTS_W,
        ("the bones of Saint {n}", "a thorn of the Holy Crown", "a nail of the True Cross",
         "the shroud of Saint {n}", "a splinter of the True Cross", "the head of Saint {n}"),
        ("the hand of Saint {n}", "the well of Saint {n}", "the bones of Saint {n}",
         "the girdle of Our Lady", "the staff of Saint {n}", "the tomb of Saint {n}"),
    ),
    "rel_orthodox": (
        _SAINTS_E,
        ("the wonder-working icon of the Theotokos", "the relics of Saint {n}",
         "the holy mandylion", "a fragment of the Holy Cross"),
        ("the icon of Saint {n}", "the relics of Saint {n}", "the spring of Saint {n}",
         "the cell of Saint {n}", "the myrrh-streaming tomb of Saint {n}"),
    ),
    "rel_sunni": (
        ("Bilal", "Salman", "Abu Dharr", "Khalid", "Ammar", "Sa'd", "Mus'ab", "Ubayy"),
        ("a hair of the Prophet's beard", "the footprint of the Prophet in stone",
         "the Prophet's mantle", "the tomb of the Companion {n}"),
        ("the tomb of the Companion {n}", "the well of the Companion {n}",
         "the tomb of a martyr of the first conquests", "the mosque where the Companion {n} prayed"),
    ),
    "rel_jewish": (
        ("Akiva", "Hillel", "Shammai", "Gamaliel", "Yochanan", "Meir", "Eliezer", "Yehuda"),
        ("a scroll of the Law saved from the fire", "the ark of the first synagogue",
         "the cave of the sages", "the seat of Rabbi {n}"),
        ("the tomb of Rabbi {n}", "the study-house of Rabbi {n}", "the spring of the sages",
         "a scroll of the Law saved from the fire"),
    ),
    "rel_norse": (
        ("Odin", "Thor", "Freyja", "Tyr", "Frigg", "Freyr", "Baldr", "Njord"),
        ("the Golden Ring of the Aesir", "the Well of Frigg", "the Sacred Oak of Thor",
         "the Stone of Odin"),
        ("the Grove of {n}", "the Well of {n}", "the Stone of {n}", "the Oak of {n}",
         "the Mound of {n}"),
    ),
    "rel_slavic": (
        ("Perun", "Veles", "Mokosh", "Svantevit", "Dazhbog", "Stribog", "Rod", "Svarog"),
        ("the Grove of Perun", "the Stone of Svantevit", "the Sacred Oak of Perun",
         "the Great Idol of the Four Faces"),
        ("the Grove of {n}", "the Spring of {n}", "the Stone of {n}", "the Oak of {n}",
         "the Idol of {n}"),
    ),
    "rel_tengri": (
        ("the Blue Sky", "the Eternal Sky", "Umay", "Erlik", "the Earth-Water", "the Wolf Mother"),
        ("the Great Ovoo of the Blue Sky", "the sacred peak of the Eternal Sky",
         "the Standing Stones of the Khans"),
        ("the Ovoo of {n}", "the sacred spring of {n}", "the cairn of {n}",
         "the stone of the ancestors"),
    ),
    "rel_cathar": (
        ("the first Perfect", "the Grand Perfect"),
        ("the house where the first Perfect taught", "the hidden spring of the Perfect",
         "the graves of the martyrs of the faith"),
        ("the spring where {n} taught", "the cave of {n}", "the grave of {n}",
         "the hearth where {n} broke bread"),
    ),
    "rel_matriarchal": (
        ("the Mother", "the Eldest Sister", "the Silver Maiden"),
        ("the Moon Well", "the Silver Grove", "the Stone of the First Sister"),
        ("the Moon Pool of {n}", "the Grove of {n}", "the Stone of {n}"),
    ),
}
# any other faith with houses of its own draws on the group's lists
_GROUP_FALLBACK = {"christian": "rel_catholic", "abrahamic": "rel_sunni", "pagan": "rel_norse"}


def _relic_pool(rid, rank):
    """Every relic phrase this faith can hold for this rank, sorted (a stable pool)."""
    entry = _RELICS.get(rid)
    if entry is None:
        grp = (catalog.CATALOG.get(rid) or {}).get("group")
        entry = _RELICS.get(_GROUP_FALLBACK.get(grp, "rel_catholic"))
    names, great, shrine = entry
    templates = great if rank == GREAT else shrine
    out = set()
    for t in templates:
        if "{n}" in t:
            for n in names:
                out.add(t.replace("{n}", n))
        else:
            out.add(t)
    return sorted(out)


def _pick_relic(rid, rank, county, used):
    """A relic for this site, never one of the faith's `used` ones while a fresh one is left."""
    pool = _relic_pool(rid, rank)
    fresh = [r for r in pool if r not in used]
    if not fresh:
        fresh = [r for r in sorted(set(_relic_pool(rid, GREAT) + _relic_pool(rid, SHRINE)))
                 if r not in used] or pool
    return fresh[_h(f"holy|relic|{rid}|{rank}|{county}") % len(fresh)]


def site_count(n_counties):
    """How many holy sites a faith with this many state-religion counties has."""
    n = int(n_counties or 0)
    if n <= 0:
        return 0
    want = _MAX_SITES
    for cap, k in _SITE_STEPS:
        if n <= cap:
            want = k
            break
    return min(want, n)


# ---------------------------------------------------------------------------
# reading the world (batched reads)
# ---------------------------------------------------------------------------

def _jload(raw):
    try:
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def _county_faiths(conn):
    """{county id: faith id}: the state religion of the county's Count title. One read; a county
    with no Count title of its own falls to religion.county_faith (the same answer)."""
    out = {}
    for lid, rid in _rows(
            conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                  "(l:LocationNode {type: 'County'}), (t)-[:STATE_RELIGION]->(r:ReligionNode) "
                  "RETURN l.id, r.id ORDER BY l.id, r.id"):
        out.setdefault(lid, rid)           # the lowest faith id wins a tie, as county_faith does
    return out


def _read_world(conn):
    """Everything compute needs, in four reads: counties, their faith, their places, their lots."""
    counties = {}
    for cid, name, x, y in _rows(
            conn, "MATCH (c:LocationNode {type: 'County'}) RETURN c.id, c.name, c.x, c.y "
                  "ORDER BY c.id"):
        counties[cid] = {"name": name or cid,
                         "x": float(x) if x is not None else None,
                         "y": float(y) if y is not None else None}
    faith = _county_faiths(conn)
    missing = [c for c in counties if c not in faith]
    if missing:
        from db import religion
        for cid in missing:
            faith[cid] = religion.county_faith(conn, cid)
    towns, villages = {}, {}
    for cid, pid, ptype, pname, px, py in _rows(
            conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode) "
                  "WHERE p.type IN ['Settlement', 'Village'] "
                  "RETURN c.id, p.id, p.type, p.name, p.x, p.y ORDER BY c.id, p.id"):
        rec = {"id": pid, "name": pname or "", "x": px, "y": py}
        (towns if ptype == "Settlement" else villages).setdefault(cid, []).append(rec)
    lots = {}
    for cid, pname, sid, sname, blob, w, h, sx, sy in _rows(
            conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
                  "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
                  "WHERE s.name = 'Isolated Monastery' OR s.blob CONTAINS 'Cathedral' "
                  "OR s.blob CONTAINS 'Church' "
                  "OR s.blob CONTAINS 'Chapel' OR s.blob CONTAINS 'Monastery' "
                  "OR s.blob CONTAINS 'Shrine' "
                  "RETURN c.id, p.name, s.id, s.name, s.blob, s.width, s.height, s.x, s.y "
                  "ORDER BY c.id, s.id"):
        kind = _jload(blob).get("charter_subcategory")
        if sname == _WILD_MONASTERY:
            kind = _WILD_MONASTERY
        if kind not in _GREAT_KINDS and kind not in _SHRINE_KINDS:
            continue
        area = float(w or 0.0) * float(h or 0.0)
        lots.setdefault(cid, []).append({"id": sid, "kind": kind, "area": area, "x": sx, "y": sy,
                                         "place": pname if kind != _WILD_MONASTERY else ""})
    return counties, faith, towns, villages, lots


def _xy(rec, fallback):
    x, y = rec.get("x"), rec.get("y")
    if x is None or y is None:
        x, y = fallback.get("x"), fallback.get("y")
    return (round(float(x), 1), round(float(y), 1)) if x is not None and y is not None else (None, None)


def _dist(a, b):
    if a is None or b is None or a["x"] is None or b["x"] is None:
        return 0.0
    return math.hypot(a["x"] - b["x"], a["y"] - b["y"])


def _heartland(members, counties):
    """The county of `members` nearest the centre (the mean map position) of them all; ties by id."""
    pts = [counties[c] for c in members if counties[c]["x"] is not None]
    if not pts:
        return sorted(members)[0]
    cx = sum(p["x"] for p in pts) / len(pts)
    cy = sum(p["y"] for p in pts) / len(pts)
    return min(sorted(members), key=lambda c: (
        math.hypot(counties[c]["x"] - cx, counties[c]["y"] - cy)
        if counties[c]["x"] is not None else float("inf"), c))


def _best_lot(lots, kinds):
    """The best lot of the wanted kinds: by kind order, then the largest, then id."""
    for kind in kinds:
        cands = [l for l in lots if l["kind"] == kind]
        if cands:
            return sorted(cands, key=lambda l: (-l["area"], l["id"]))[0]
    return None


def _site_at(rid, rank, cid, counties, towns, villages, lots):
    """(loc id, display name, x, y) for a faith's site in county `cid`."""
    cty = counties[cid]
    town = (towns.get(cid) or [None])[0]
    place_town = (town or {}).get("name") or cty["name"]
    if rank == GREAT:
        lot = _best_lot(lots.get(cid, ()), _GREAT_KINDS)
        if lot is not None:
            canon = "Cathedral" if lot["kind"] == "Cathedral" else lot["kind"]
            x, y = _xy(lot, town or cty)
            return (lot["id"], f'{catalog.building_name(rid, canon)} of {lot["place"] or place_town}', x, y)
        if town is not None:
            x, y = _xy(town, cty)
            return (town["id"], f'{catalog.building_name(rid, "Cathedral")} of {place_town}', x, y)
        x, y = _xy({}, cty)
        return (cid, f'{catalog.building_name(rid, "Cathedral")} of {cty["name"]}', x, y)
    lot = _best_lot(lots.get(cid, ()), _SHRINE_KINDS)
    if lot is not None:
        canon = "Monastery" if lot["kind"] in ("Monastery", _WILD_MONASTERY) else lot["kind"]
        x, y = _xy(lot, town or cty)
        return (lot["id"], f'{catalog.building_name(rid, canon)} of {lot["place"] or cty["name"]}', x, y)
    vil = villages.get(cid) or []
    if vil:
        v = vil[_h(f"holy|village|{rid}|{cid}") % len(vil)]
        x, y = _xy(v, cty)
        return (v["id"], f'{catalog.building_name(rid, "Shrine")} of {v["name"] or cty["name"]}', x, y)
    if town is not None:
        x, y = _xy(town, cty)
        return (town["id"], f'{catalog.building_name(rid, "Shrine")} of {place_town}', x, y)
    x, y = _xy({}, cty)
    return (cid, f'{catalog.building_name(rid, "Shrine")} of {cty["name"]}', x, y)


def compute(conn):
    """The whole holy_sites dict for this world, from the graph. Pure of writes, deterministic."""
    counties, faith, towns, villages, lots = _read_world(conn)
    by_faith = {}
    for cid in sorted(counties):
        rid = faith.get(cid)
        ent = catalog.CATALOG.get(rid) if rid else None
        if not ent or ent.get("secret_only") or not ent.get("buildings"):
            continue
        by_faith.setdefault(rid, []).append(cid)
    sites = {}
    for rid in sorted(by_faith):
        members = by_faith[rid]
        want = site_count(len(members))
        if not want:
            continue
        heart = _heartland(members, counties)
        chosen = [heart]
        used_relics = set()
        picks = [(GREAT, heart)]
        while len(chosen) < want:
            rest = [c for c in members if c not in chosen]
            # a county that already holds a monastery or shrine lot is the place for a shrine
            rest = [c for c in rest if _best_lot(lots.get(c, ()), _SHRINE_KINDS)] or rest
            # far from every site chosen so far, with a keyed shake so no two worlds agree
            best = max(rest, key=lambda c: (
                min(_dist(counties[c], counties[s]) for s in chosen)
                * (0.5 + _h01(f"holy|far|{rid}|{c}")), c))
            chosen.append(best)
            picks.append((SHRINE, best))
        for rank, cid in picks:
            loc, name, x, y = _site_at(rid, rank, cid, counties, towns, villages, lots)
            if loc in sites:                     # one site to a place
                continue
            relic = _pick_relic(rid, rank, cid, used_relics)
            used_relics.add(relic)
            sites[loc] = {"faith": rid, "rank": rank, "county": cid, "name": name,
                          "relic": relic, "x": x, "y": y}
    return sites


# ---------------------------------------------------------------------------
# the store
# ---------------------------------------------------------------------------

def _load_state(conn):
    try:
        rows = _rows(conn, "MATCH (g:GameState) RETURN g.religion_state")
        raw = rows[0][0] if rows else ""
        st = json.loads(raw) if raw else {}
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}


def ensure(conn, rel_state=None):
    """Fill religion_state["holy_sites"] once; True if it filled it now. Idempotent.

    With `rel_state` (the dict the enclosing pass already holds) it only mutates that dict: the
    pass saves it, and a second load/save here would be clobbered by the pass's own. With None it
    loads, fills and saves the column itself (the boot doctor)."""
    own = rel_state is None
    st = _load_state(conn) if own else rel_state
    if isinstance(st.get("holy_sites"), dict):
        return False
    st["holy_sites"] = compute(conn)
    if own:
        conn.execute("MATCH (g:GameState) SET g.religion_state = $s", {"s": json.dumps(st)})
    return True


def sites_of(conn, rel_state=None):
    """The world's holy sites: the stored dict, else computed in memory (never written)."""
    st = rel_state if rel_state is not None else _load_state(conn)
    got = st.get("holy_sites")
    return got if isinstance(got, dict) else compute(conn)


# ---------------------------------------------------------------------------
# pure readers (no DB)
# ---------------------------------------------------------------------------

def _entries(sites):
    out = []
    for loc, s in (sites or {}).items():
        out.append({"loc": loc, "faith": s.get("faith"), "county": s.get("county"),
                    "rank": s.get("rank"), "name": s.get("name"), "relic": s.get("relic"),
                    "x": s.get("x"), "y": s.get("y")})
    return out


def of_faith(rel_state, faith_id):
    """[{loc, county, rank, name, relic, x, y}] for a faith, its great church first."""
    got = _entries((rel_state or {}).get("holy_sites"))
    mine = [e for e in got if e["faith"] == faith_id]
    mine.sort(key=lambda e: (0 if e["rank"] == GREAT else 1, e["loc"]))
    for e in mine:
        del e["faith"]
    return mine


def nearest(rel_state, faith_id, county_id, dist=None, prefer=None):
    """One site of the faith for a soul in `county_id`, or None when the faith has none.

    prefer="great" -> the great church, wherever it lies (a grave penance, a second vow).
    Otherwise the nearest site. `dist` says how far: a dict {county id: distance} from the
    soul's county (merchant_travel.hop_table(conn)["hops"][county_id], in road hops), or an
    (x, y) pair (map distance to each site). A county missing from the dict is farthest; the
    soul's own county is 0; with no `dist` only that own county counts, else the first by id."""
    sites = of_faith(rel_state, faith_id)
    if not sites:
        return None
    if prefer == GREAT:
        for s in sites:
            if s["rank"] == GREAT:
                return s

    def far(s):
        if s["county"] == county_id:
            return 0.0
        if isinstance(dist, dict):
            d = dist.get(s["county"])
            return float(d) if d is not None else float("inf")
        if isinstance(dist, (tuple, list)) and len(dist) == 2 and s.get("x") is not None:
            return math.hypot(s["x"] - dist[0], s["y"] - dist[1])
        return float("inf")
    return min(sites, key=lambda s: (far(s), s["loc"]))


def view(conn):
    """The Rulers window's Faith section and the map markers: one entry per site, read-only.
    {"sites": [{loc, faith, faith_name, rank, name, relic, county, county_name, x, y}]}."""
    sites = sites_of(conn)
    names = {}
    for cid, name in _rows(
            conn, "MATCH (c:LocationNode {type: 'County'}) RETURN c.id, c.name ORDER BY c.id"):
        n = name or cid
        names[cid] = n[len("County of "):] if n.startswith("County of ") else n
    out = []
    for loc, s in sites.items():
        rid = s.get("faith")
        ent = catalog.CATALOG.get(rid) or {}
        out.append({"loc": loc, "faith": rid, "faith_name": ent.get("name") or rid,
                    "rank": s.get("rank"), "name": s.get("name"), "relic": s.get("relic"),
                    "county": s.get("county"), "county_name": names.get(s.get("county"), ""),
                    "x": s.get("x"), "y": s.get("y")})
    out.sort(key=lambda e: (e["faith_name"], 0 if e["rank"] == GREAT else 1, e["loc"]))
    return {"sites": out}
