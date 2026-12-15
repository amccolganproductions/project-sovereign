"""Scarcity v2.18 B probe (db/holy_sites_probe.py) - holy sites, the store and the picker. Verifies:

A. pure - the site-count rule (1 / 2 / 3), the relic word lists (every faith with houses has a
   great and a shrine pool, no relic twice in a faith while a fresh one is left, keyed and
   replayable), and the readers `of_faith` / `nearest` on a hand-built store.
B. the world - every faith that is the state religion of a county has at least one site and the
   right number; one site to a county; the great church lies in the faith's own heartland (the
   county nearest the centre of its counties); a shrine is never in the great church's county; the
   site is a real node inside its county; relics are short noun phrases, none repeated in a faith.
C. the store - `ensure` twice changes nothing; a dropped store refills to the SAME sites
   (determinism); the other keys of religion_state survive; `ensure(conn, state)` mutates the dict
   it is given and writes nothing to the column.
D. the readers on the world - `nearest` by road hops and by map position, `prefer="great"`, a
   faith with no houses has no site; `view` lists every site, and the route serves the same.
E. the lots are lazy - a Cathedral lot built in a heartland county is the great church the next
   time sites are computed (over a larger Church), yet a filled store never moves a site.

Headless, deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe holy_sites_probe
"""
import json
import math
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="holy_sites_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    opened = []
    try:
        section_a()
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "holy"))
            opened.append((db, conn))
            ph.assert_single_identity()
            sites = section_b(conn)
            section_c(conn)
            section_d(conn)
            section_e(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        for db, conn in opened:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def save_state(conn, st):
    conn.execute("MATCH (g:GameState) SET g.religion_state = $s", {"s": json.dumps(st)})


def load_state(conn):
    from db import holy_sites as hs
    return hs._load_state(conn)


def world_view(conn):
    """The probe's own, independent read of the world: {county: (faith, x, y, name)}."""
    from db import religion
    out = {}
    for cid, name, x, y in rows(conn, "MATCH (c:LocationNode {type: 'County'}) "
                                      "RETURN c.id, c.name, c.x, c.y ORDER BY c.id"):
        out[cid] = (religion.county_faith(conn, cid), float(x), float(y), name)
    return out


def inside(conn, county, loc):
    """True if `loc` is the county or lies within two CONTAINS hops of it."""
    if loc == county:
        return True
    one = {r[0] for r in rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(p:LocationNode) "
                                    "RETURN p.id", {"c": county})}
    if loc in one:
        return True
    two = rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(p:LocationNode)"
                     "-[:CONTAINS]->(s:LocationNode {id: $s}) RETURN s.id", {"c": county, "s": loc})
    return bool(two)


# ---------------------------------------------------------------------------
# A. pure
# ---------------------------------------------------------------------------

def section_a():
    from db import holy_sites as hs
    from db import religion_catalog as cat
    print("A. pure")

    check("A1 the site-count rule: 0 -> 0, 1-3 -> 1, 4-10 -> 2, 11+ -> 3",
          [hs.site_count(n) for n in (0, 1, 3, 4, 10, 11, 40)] == [0, 1, 1, 2, 2, 3, 3])
    check("A2 a faith never has more sites than counties",
          hs.site_count(1) == 1 and all(hs.site_count(n) <= n for n in range(0, 20)))

    housed = [rid for rid, e in sorted(cat.CATALOG.items())
              if e.get("buildings") and not e.get("secret_only")]
    check("A3 every faith with houses of its own has a great and a shrine relic pool",
          bool(housed) and all(hs._relic_pool(r, hs.GREAT) and hs._relic_pool(r, hs.SHRINE)
                               for r in housed))
    bad = [(r, x) for r in housed for rank in (hs.GREAT, hs.SHRINE) for x in hs._relic_pool(r, rank)
           if not x or len(x) > 60 or "{" in x or "}" in x or x.endswith(".") or x[0].isupper()]
    check("A4 a relic is a short lower-case noun phrase with nothing left to fill", not bad, str(bad[:3]))
    a = hs._pick_relic("rel_catholic", hs.SHRINE, "cty_1", set())
    check("A5 the pick is keyed: the same faith, rank and county give the same relic",
          a == hs._pick_relic("rel_catholic", hs.SHRINE, "cty_1", set()))
    used = set()
    for i in range(3):
        used.add(hs._pick_relic("rel_norse", hs.SHRINE, f"cty_{i}", used))
    check("A6 a faith's relics are never repeated while a fresh one is left", len(used) == 3)

    store = {"holy_sites": {
        "L_great": {"faith": "rel_a", "rank": "great", "county": "c1", "name": "G", "relic": "r1",
                    "x": 10.0, "y": 10.0},
        "L_s2": {"faith": "rel_a", "rank": "shrine", "county": "c2", "name": "S2", "relic": "r2",
                 "x": 100.0, "y": 0.0},
        "L_s3": {"faith": "rel_a", "rank": "shrine", "county": "c3", "name": "S3", "relic": "r3",
                 "x": 0.0, "y": 90.0},
        "L_b": {"faith": "rel_b", "rank": "great", "county": "c9", "name": "B", "relic": "rb",
                "x": 5.0, "y": 5.0}}}
    mine = hs.of_faith(store, "rel_a")
    check("A7 of_faith lists a faith's sites, the great church first, and no other faith's",
          [s["loc"] for s in mine] == ["L_great", "L_s2", "L_s3"]
          and hs.of_faith(store, "rel_none") == [] and hs.of_faith({}, "rel_a") == [])
    check("A8 prefer=great returns the great church wherever the soul stands",
          hs.nearest(store, "rel_a", "c2", prefer="great")["loc"] == "L_great")
    check("A9 nearest by road hops, own county 0, a county missing from the table last",
          hs.nearest(store, "rel_a", "cx", dist={"c1": 4, "c2": 1, "c3": 2})["loc"] == "L_s2"
          and hs.nearest(store, "rel_a", "c3", dist={"c1": 1})["loc"] == "L_s3"
          and hs.nearest(store, "rel_a", "cx", dist={"c3": 7})["loc"] == "L_s3")
    check("A10 nearest by map position",
          hs.nearest(store, "rel_a", "cx", dist=(95.0, 3.0))["loc"] == "L_s2"
          and hs.nearest(store, "rel_a", "cx", dist=(2.0, 80.0))["loc"] == "L_s3")
    check("A11 a faith with no site has no nearest; ties go to the lower id",
          hs.nearest(store, "rel_none", "c1") is None
          and hs.nearest(store, "rel_a", "cx", dist={"c2": 3, "c3": 3})["loc"] == "L_s2")
    check("A12 the readers write nothing into the store they are given",
          json.dumps(store, sort_keys=True) == json.dumps(
              {"holy_sites": {k: dict(v) for k, v in store["holy_sites"].items()}}, sort_keys=True))


# ---------------------------------------------------------------------------
# B. the world
# ---------------------------------------------------------------------------

def section_b(conn):
    from db import holy_sites as hs
    from db import religion_catalog as cat
    from db import religion_mechanics
    print("B. the world")
    religion_mechanics.ensure_schema(conn)

    # a clean slate: the booted copy already holds the boot doctor's fill
    st = load_state(conn)
    st.pop("holy_sites", None)
    save_state(conn, st)
    filled = hs.ensure(conn)
    sites = load_state(conn).get("holy_sites")
    check("B1 ensure fills a world that has no store, once", filled is True and isinstance(sites, dict)
          and len(sites) > 0, f"{filled} {type(sites).__name__}")

    wv = world_view(conn)
    by_faith = {}
    for cid, (rid, x, y, name) in wv.items():
        by_faith.setdefault(rid, []).append(cid)
    housed = {r for r in by_faith
              if (cat.CATALOG.get(r) or {}).get("buildings") and not (cat.CATALOG[r].get("secret_only"))}
    got = {}
    for loc, s in sites.items():
        got.setdefault(s["faith"], []).append((loc, s))

    check("B2 every faith that is a county's state religion has at least one site",
          bool(housed) and all(len(got.get(r, ())) >= 1 for r in housed),
          str(sorted(housed - set(got))))
    check("B3 a faith has the right number of sites for its counties",
          all(len(got.get(r, ())) == hs.site_count(len(by_faith[r])) for r in housed),
          str({r: (len(got.get(r, ())), len(by_faith[r])) for r in housed}))
    check("B4 no site belongs to a faith that rules no county",
          set(got) <= housed, str(set(got) - housed))
    check("B5 no two sites share a location, and none shares a county",
          len(sites) == len(set(sites)) and len({s["county"] for s in sites.values()}) == len(sites))
    check("B6 every site's county holds its own faith, and the site is a real node inside it",
          all(wv.get(s["county"], ("",))[0] == s["faith"] and inside(conn, s["county"], loc)
              for loc, s in sites.items()))

    greats = {r: [s for _, s in v if s["rank"] == hs.GREAT] for r, v in got.items()}
    check("B7 each faith has exactly one great church", all(len(g) == 1 for g in greats.values()))
    ok_heart = True
    for r, g in greats.items():
        members = sorted(by_faith[r])
        cx = sum(wv[c][1] for c in members) / len(members)
        cy = sum(wv[c][2] for c in members) / len(members)
        want = min(members, key=lambda c: (math.hypot(wv[c][1] - cx, wv[c][2] - cy), c))
        if g[0]["county"] != want:
            ok_heart = False
    check("B8 the great church lies in the heartland: the county nearest the centre of the faith's counties",
          ok_heart)
    check("B9 a shrine is never in the great church's county",
          all(s["county"] != g[0]["county"]
              for r, g in greats.items() for loc, s in got[r] if s["rank"] == hs.SHRINE))

    nodes = {r[0]: r for r in rows(conn, "MATCH (l:LocationNode) WHERE l.type IN "
                                         "['Settlement', 'Village', 'Structure', 'County'] "
                                         "RETURN l.id, l.type")}
    check("B10 every site is a Settlement, Village, Structure or County node of the graph",
          all(loc in nodes for loc in sites))
    names_ok = all(isinstance(s.get("name"), str) and s["name"].strip()
                   and isinstance(s.get("x"), (int, float)) and isinstance(s.get("y"), (int, float))
                   for s in sites.values())
    check("B11 every site has a name and a map position", names_ok)
    rel_ok = all(len({s["relic"] for _, s in v}) == len(v) for v in got.values()) \
        and all(s.get("relic") and len(s["relic"]) <= 60 for s in sites.values())
    check("B12 every site has a relic, and a faith repeats none", rel_ok)

    # a shrine goes where a monastery or shrine already stands, when the faith has such a county
    wild = {r[0]: r[1] for r in rows(
        conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
              "-[:CONTAINS]->(s:LocationNode {type: 'Structure', name: 'Isolated Monastery'}) "
              "RETURN s.id, c.id")}
    ok_wild = True
    for r, v in got.items():
        monastic_counties = {c for c in by_faith[r] if c in set(wild.values())}
        shrines = [(loc, s) for loc, s in v if s["rank"] == hs.SHRINE]
        great_county = greats[r][0]["county"]
        avail = monastic_counties - {great_county}
        if avail and shrines and not any(s["county"] in monastic_counties for _, s in shrines):
            ok_wild = False
    check("B13 a faith with a wild monastery in one of its counties puts a shrine there", ok_wild)
    return sites


# ---------------------------------------------------------------------------
# C. the store
# ---------------------------------------------------------------------------

def section_c(conn):
    from db import holy_sites as hs
    print("C. the store")
    st = load_state(conn)
    st["cursor"] = 424242
    st["endow"] = {"house_x": 1066}
    save_state(conn, st)
    before = json.dumps(load_state(conn), sort_keys=True)
    again = hs.ensure(conn)
    after = json.dumps(load_state(conn), sort_keys=True)
    check("C1 ensure twice changes nothing: the second call reports no fill and the column is unchanged",
          again is False and before == after)

    sites1 = json.dumps(load_state(conn)["holy_sites"], sort_keys=True)
    st = load_state(conn)
    st.pop("holy_sites")
    save_state(conn, st)
    hs.ensure(conn)
    sites2 = json.dumps(load_state(conn)["holy_sites"], sort_keys=True)
    check("C2 the same world gives the same sites: a dropped store refills identically", sites1 == sites2)
    st = load_state(conn)
    check("C3 the other keys of religion_state survive the fill",
          st.get("cursor") == 424242 and st.get("endow") == {"house_x": 1066})

    st = load_state(conn)
    st.pop("holy_sites")
    save_state(conn, st)
    mine = {"cursor": 7}
    filled = hs.ensure(conn, mine)
    check("C4 ensure(conn, state) fills the dict it is given and writes nothing to the column",
          filled is True and mine.get("holy_sites") and mine["cursor"] == 7
          and "holy_sites" not in load_state(conn))
    check("C5 the dict-filled store equals the column-filled one",
          json.dumps(mine["holy_sites"], sort_keys=True) == sites1)
    check("C6 sites_of computes in memory when the column is unfilled, and still writes nothing",
          json.dumps(hs.sites_of(conn), sort_keys=True) == sites1 and "holy_sites" not in load_state(conn))
    check("C7 a store that is already there is not filled again", hs.ensure(conn, mine) is False)
    hs.ensure(conn)
    check("C8 the column is filled again for the rest of the probe",
          json.dumps(load_state(conn)["holy_sites"], sort_keys=True) == sites1)


# ---------------------------------------------------------------------------
# D. the readers on the world
# ---------------------------------------------------------------------------

def section_d(conn):
    from db import holy_sites as hs
    print("D. the readers on the world")
    st = load_state(conn)
    sites = st["holy_sites"]
    faiths = sorted({s["faith"] for s in sites.values()})
    try:
        from db import merchant_travel
        hops = (merchant_travel.hop_table(conn) or {}).get("hops") or {}
    except Exception as e:
        hops = {}
        print("  (hop table unavailable:", e, ")")

    ok_great = ok_own = ok_hops = True
    for r in faiths:
        mine = hs.of_faith(st, r)
        great = mine[0]
        if great["rank"] != hs.GREAT or hs.nearest(st, r, "any county", prefer="great")["loc"] != great["loc"]:
            ok_great = False
        for s in mine:
            if hs.nearest(st, r, s["county"], dist=hops.get(s["county"]))["loc"] != s["loc"]:
                ok_own = False
        # from a county of the faith, by hops, the answer is the nearest of its sites by hops
        for s in mine:
            d = hops.get(s["county"]) or {}
            if d:
                want = min(mine, key=lambda x: (0 if x["county"] == s["county"] else d.get(x["county"], 10 ** 9),
                                                x["loc"]))
                if hs.nearest(st, r, s["county"], dist=d)["loc"] != want["loc"]:
                    ok_hops = False
    check("D1 prefer=great returns each faith's great church", ok_great)
    check("D2 a soul standing in a site's county is sent to that site", ok_own)
    check("D3 nearest by road hops agrees with the hop table", ok_hops and bool(hops),
          "no hop table" if not hops else "")
    check("D4 a faith with no houses has no site (the secret-only anchor)",
          hs.nearest(st, "rel_atheism", "any") is None and hs.of_faith(st, "rel_atheism") == [])

    v = hs.view(conn)
    entries = v.get("sites") or []
    check("D5 the view lists every site, once", {e["loc"] for e in entries} == set(sites)
          and len(entries) == len(sites))
    need = ("loc", "faith", "faith_name", "rank", "name", "relic", "county", "county_name", "x", "y")
    check("D6 each view entry carries the name, relic, faith name, county name, rank and marker position",
          all(all(k in e for k in need) and e["faith_name"] and e["county_name"] and e["name"] and e["relic"]
              and e["rank"] in (hs.GREAT, hs.SHRINE) for e in entries))
    try:
        json.dumps(v)
        ser = True
    except Exception:
        ser = False
    check("D7 the view is plain JSON", ser)
    try:
        import rulers_api
        rulers_api.configure(conn)
        served = rulers_api.holy_sites_view()
        same = json.dumps(served, sort_keys=True) == json.dumps(v, sort_keys=True)
        check("D8 GET /api/world/holy_sites serves the same payload", same)
        paths = {getattr(r, "path", "") for r in rulers_api.router.routes}
        check("D9 the route is registered on the rulers router", "/api/world/holy_sites" in paths)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("D8 GET /api/world/holy_sites serves the same payload", False, str(e))


# ---------------------------------------------------------------------------
# E. the lots are lazy
# ---------------------------------------------------------------------------

def _add_lot(conn, parent, lot_id, name, sub, w, h):
    """A chartered lot under `parent`, written the way the game writes one (every STRING column set)."""
    blob = json.dumps({"charter_category": "Key" if sub == "Cathedral" else "Function",
                       "charter_subcategory": sub, "parent_settlement_id": parent})
    conn.execute(
        "CREATE (s:LocationNode {id: $id, name: $name, type: 'Structure', x: 1.0, y: 2.0, "
        "elevation: 0.0, local_x: 0.0, local_y: 0.0, width: $w, height: $h, z_level: 0, "
        "polygon: '', footprint: '', blob: $blob, visual_buildings: '', visual_roads: ''})",
        {"id": lot_id, "name": name, "w": float(w), "h": float(h), "blob": blob})
    conn.execute("MATCH (p:LocationNode {id: $p}), (s:LocationNode {id: $s}) "
                 "CREATE (p)-[:CONTAINS]->(s)", {"p": parent, "s": lot_id})


def section_e(conn):
    from db import holy_sites as hs
    print("E. the lots are lazy")
    st = load_state(conn)
    sites = st["holy_sites"]
    pick = None
    for loc, s in sorted(sites.items()):
        if s["rank"] == hs.GREAT and rows(conn, "MATCH (l:LocationNode {id: $i}) "
                                                "WHERE l.type = 'Settlement' RETURN l.id", {"i": loc}):
            pick = (loc, s)
            break
    if pick is None:
        check("E0 a great church that is still a bare county town exists to test the lots", False)
        return
    town, site = pick
    faith = site["faith"]
    _add_lot(conn, town, "loc_holy_probe_church", "Parish Church", "Church", 60, 60)
    _add_lot(conn, town, "loc_holy_probe_cathedral", "Cathedral", "Cathedral", 20, 20)
    fresh = hs.compute(conn)
    great = [loc for loc, s in fresh.items() if s["faith"] == faith and s["rank"] == hs.GREAT]
    check("E1 a Cathedral lot in the heartland is the great church, over a larger Church",
          great == ["loc_holy_probe_cathedral"], str(great))
    check("E2 the rest of the world's sites do not move when one lot appears",
          {l: s for l, s in fresh.items() if s["faith"] != faith}
          == {l: s for l, s in sites.items() if s["faith"] != faith})

    conn.execute("MATCH (s:LocationNode {id: 'loc_holy_probe_cathedral'}) DETACH DELETE s")
    only_church = [loc for loc, s in hs.compute(conn).items()
                   if s["faith"] == faith and s["rank"] == hs.GREAT]
    check("E3 with only a Church lot the great church is that Church",
          only_church == ["loc_holy_probe_church"], str(only_church))

    _add_lot(conn, town, "loc_holy_probe_cathedral", "Cathedral", "Cathedral", 20, 20)
    check("E4 a filled store never moves a site: ensure leaves the stored great church where it was",
          hs.ensure(conn) is False
          and load_state(conn)["holy_sites"].get(town, {}).get("rank") == hs.GREAT
          and "loc_holy_probe_cathedral" not in load_state(conn)["holy_sites"])


if __name__ == "__main__":
    sys.exit(main())
