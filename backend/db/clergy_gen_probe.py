"""Probe for the church court's people — db/clergy_gen.py, the charter's
guaranteed Cathedral/Church, and religion_catalog's church_forum.

Crimes & Punishment, user decision 2026-10-10. Two halves:

  PURE   the charter (a seeded call: every City has a Cathedral, every Town a
         Church and never a Chapel, a Village is unchanged) and the catalog
         (which faiths keep a church court, and the head's title).
  WORLD  a pristine copy of the harness world: the stamping function run on
         it, the rows it made, a second run that makes nothing, the finders,
         the chaplain's liaison edge, and the lazy staffing path that must not
         mint a second Bishop in a cathedral that already has the stamped one.

New world-gen only shows on NEW worlds, so the stamping is run here on a copy
of an existing one (counties, faiths and chaplains are all already painted);
the charter, which only a fresh forge calls, is exercised directly.

  C1-C3  charter: City -> Cathedral, Town -> Church (no Chapel), Village same
  K1-K3  catalog: forum faiths, head titles, bishop title
  S1     church heads exist EXACTLY for the counties whose faith keeps a forum
  S2     the head's title matches the faith; role is findable; faith followed
  S3     bishops exist for exactly the forum-faith cities
  S4     no STRING NULL on a new row that a comparable placeholder does not share
  S5     a second run mints nothing
  S6     church_head_of / bishop_of find them; a faithless county has none
  L1     a court chaplain is linked (LIAISON_OF) to his county's head
  P1-P3  the lazy path seats the stamped clergy and mints no second Bishop

SOVEREIGN_WORLD_DIR is repointed at the probe's own tempdir before any
world_paths lookup, so nothing this probe writes can land in a real world.
"""
import json
import os
import random
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph

PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"PASS: {name}" + (f" - {detail}" if detail else ""))
    else:
        FAILED += 1
        print(f"FAIL: {name}" + (f" - {detail}" if detail else ""))


# ---------------------------------------------------------------------------
# PURE
# ---------------------------------------------------------------------------

def run_pure():
    from db import religion_catalog as cat
    from db.settlement_charter import SettlementCharter

    # K1-K3: the catalog
    forum = {rid for rid in cat.CATALOG if cat.church_forum(rid)}
    check("K1 the faiths with a church court are Catholic, Orthodox, Sunni, "
          "Jewish", forum == {"rel_catholic", "rel_orthodox", "rel_sunni",
                              "rel_jewish"}, str(sorted(forum)))
    want = {"rel_catholic": "Archdeacon", "rel_orthodox": "Protopresbyter",
            "rel_sunni": "Qadi", "rel_jewish": "Av Beth Din"}
    check("K2 county church head titles",
          all(cat.church_head_title(r) == t for r, t in want.items()),
          str({r: cat.church_head_title(r) for r in want}))
    nohead = [r for r in cat.CATALOG if r not in want]
    check("K2b no forum -> no church head title anywhere else",
          all(cat.church_head_title(r) == "" and not cat.church_forum(r)
              for r in nohead), str(nohead))
    check("K3 a bishop takes the faith's own prelate title",
          [cat.bishop_title(r) for r in ("rel_catholic", "rel_orthodox",
                                         "rel_sunni", "rel_jewish")]
          == ["Bishop", "Metropolitan", "Grand Mufti", "Chief Rabbi"])
    check("K4 the old alias resolves (rel_pagan has no forum)",
          not cat.church_forum("rel_pagan"))
    check("K5 church heads are clergy to the schedule",
          {"Archdeacon", "Protopresbyter", "Qadi", "Av Beth Din"}
          <= cat.all_clergy_titles())

    # C1-C3: the charter, seeded. 120 draws per case: the old sample missed the
    # Cathedral 16-50% of the time, so 120 misses it many times over.
    city_bad, town_bad, vill_bad, flavours = [], [], [], 0
    for seed in range(120):
        for faith in ("rel_catholic", "rel_sunni", "rel_norse"):
            flags = dict(has_river=bool(seed & 1), has_sea=bool(seed & 2),
                         has_mountain=bool(seed & 4))
            random.seed(seed)
            city = SettlementCharter("City", faith_id=faith, **flags).generate_buildings()
            n_cath = sum(1 for b in city if b["subcategory"] == "Cathedral")
            keys = sum(1 for b in city if b["category"] == "Key")
            if n_cath != 1 or not 3 <= keys <= 5:
                city_bad.append((seed, faith, n_cath, keys))
            random.seed(seed)
            town = SettlementCharter("Town", faith_id=faith, **flags).generate_buildings()
            subs = [b["subcategory"] for b in town]
            if subs.count("Church") != 1 or "Chapel" in subs or "Cathedral" in subs:
                town_bad.append((seed, faith, subs.count("Church"), subs.count("Chapel")))
            random.seed(seed)
            vill = SettlementCharter("Village", faith_id=faith, **flags).generate_buildings()
            vs = [b["subcategory"] for b in vill]
            if vs.count("Shrine") != 1 or "Church" in vs or "Cathedral" in vs:
                vill_bad.append((seed, faith))
            flavours += 1
    check("C1 every City has exactly one Cathedral (3-5 key buildings kept)",
          not city_bad, f"{flavours} charters; bad: {city_bad[:4]}")
    check("C2 every Town has exactly one Church and never a Chapel",
          not town_bad, f"bad: {town_bad[:4]}")
    check("C3 a Village is unchanged: one Shrine, no Church",
          not vill_bad, f"bad: {vill_bad[:4]}")
    random.seed()

    # the Cathedral/Church take the faith's words, subcategory canonical
    random.seed(7)
    sunni_city = SettlementCharter("City", faith_id="rel_sunni").generate_buildings()
    check("C4 a Sunni city's cathedral is a Great Mosque",
          [b["name"] for b in sunni_city if b["subcategory"] == "Cathedral"]
          == ["Great Mosque"])
    random.seed(7)
    sunni_town = SettlementCharter("Town", faith_id="rel_sunni").generate_buildings()
    check("C5 a Sunni town's church is a Mosque",
          [b["name"] for b in sunni_town if b["subcategory"] == "Church"]
          == ["Mosque"])
    random.seed()


# ---------------------------------------------------------------------------
# WORLD
# ---------------------------------------------------------------------------

def _string_cols(conn):
    return [r[1] for r in ph.rows(conn, "CALL TABLE_INFO('Character') RETURN *")
            if r[2] == "STRING"]


def _null_cols(conn, cid, cols):
    row = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN "
                  + ", ".join(f"c.{c}" for c in cols), {"id": cid})
    return {c for c, v in zip(cols, row[0]) if v is None} if row else set(cols)


def _loc(conn, cid):
    r = ph.rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                      "(l:LocationNode) RETURN l.id ORDER BY l.id", {"id": cid})
    return r[0][0] if r else None


def _make_structure(conn, settlement_id, name, subcategory):
    """A charter structure under a settlement, every STRING column written
    (Kuzu law 10)."""
    bid = f"loc_probe_{subcategory.lower()}_{abs(hash(settlement_id)) % 10**8}"
    conn.execute(
        "CREATE (b:LocationNode {id: $id, name: $name, type: 'Structure', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
        "width: 20.0, height: 20.0, z_level: 0, polygon: '', footprint: '', "
        "blob: $blob, visual_buildings: '', visual_roads: ''})",
        {"id": bid, "name": name,
         "blob": json.dumps({"charter_subcategory": subcategory})})
    conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) "
                 "CREATE (s)-[:CONTAINS]->(b)", {"s": settlement_id, "b": bid})
    return bid


def run_world():
    src = ph.resolve_src_db(_BACKEND)
    tmp = tempfile.mkdtemp(prefix="clergy_gen_probe_")
    os.environ["SOVEREIGN_WORLD_DIR"] = ph._normalize_windows_path(tmp)
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    random.seed(20261010)
    db = conn = None
    try:
        dst = ph.fresh_world(tmp, src, "clergy_gen")
        db, conn = ph.open_world(dst)
        ph.assert_single_identity()

        from db import clergy_gen
        from db import death_engine
        from db import religion
        from db import religion_catalog as cat
        from db.placeholder_generator import (generate_placeholder_staff,
                                              insert_placeholder_char,
                                              generate_dob)
        death_engine.ensure_schema(conn)      # is_dead, as a booted world has

        counties = [r[0] for r in ph.rows(
            conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                  "RETURN c.id ORDER BY c.id")]
        check("the world has counties", bool(counties), str(len(counties)))
        town_of = {}
        for cid in counties:
            r = ph.rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                              "(s:LocationNode) WHERE s.type = 'Settlement' "
                              "RETURN s.id, s.name, s.blob ORDER BY s.id", {"c": cid})
            if r:
                town_of[cid] = r[0]
        faith_of = {c: cat.resolve_id(religion.county_faith(conn, c))
                    for c in town_of}
        forum_counties = sorted(c for c, f in faith_of.items() if cat.church_forum(f))
        non_forum = sorted(c for c, f in faith_of.items() if not cat.church_forum(f))
        check("the fixture holds forum and non-forum counties",
              bool(forum_counties) and bool(non_forum),
              f"{len(forum_counties)} forum / {len(non_forum)} none")

        # FIXTURE: make the first TWO forum counties' towns Cities (blob.kind),
        # the way a fresh forge's promotion does; the harness world is old and
        # has none. Everything else stays a Town.
        cities = forum_counties[:2]
        for cid in cities:
            sid, sname, sblob = town_of[cid]
            blob = json.loads(sblob or "{}")
            blob["kind"] = "City"
            conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                         {"id": sid, "b": json.dumps(blob)})
        # The harness world has a few Cities of its own (named "... City"):
        # the expectation is every forum county whose town is one by the rule.
        town_of = {c: (v[0], v[1], json.dumps({**json.loads(v[2] or "{}"),
                                               **({"kind": "City"} if c in cities else {})}))
                   for c, v in town_of.items()}
        all_cities = [c for c in forum_counties
                      if clergy_gen._kind(town_of[c][1], json.loads(town_of[c][2])) == "City"]
        plain_towns = [c for c in forum_counties if c not in all_cities]

        # A court chaplain, minted as generate_court mints one: the faith's
        # court title, council_of his lord, anchored at the county's fort.
        chap_county = forum_counties[0]
        chap_faith = faith_of[chap_county]
        fort = ph.rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                             "(f:LocationNode) WHERE f.type = 'Fortification' "
                             "RETURN f.id ORDER BY f.id", {"c": chap_county})
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        chap_id = "ch_probechaplain"
        insert_placeholder_char(
            conn, chap_id, "Probe Chaplain", generate_dob(40, today), "Male",
            roles=["Resident", cat.clergy_title(chap_faith, "court")],
            religion_id=chap_faith)
        religion.follow(conn, chap_id, chap_faith)
        conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = 'lord_x'",
                     {"id": chap_id})
        anchor = fort[0][0] if fort else town_of[chap_county][0]
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": chap_id, "l": anchor})
        # ...and one of the OTHER faith kind: a chaplain in a county with no
        # forum must be linked to nobody.
        other_id = None
        if non_forum:
            nf = non_forum[0]
            nf_faith = faith_of[nf]
            nf_fort = ph.rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                                    "(f:LocationNode) WHERE f.type = 'Fortification' "
                                    "RETURN f.id ORDER BY f.id", {"c": nf})
            other_id = "ch_probechaplain2"
            insert_placeholder_char(
                conn, other_id, "Probe Heathen Priest", generate_dob(40, today),
                "Male", roles=["Resident", cat.clergy_title(nf_faith, "court")],
                religion_id=nf_faith)
            religion.follow(conn, other_id, nf_faith)
            conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = 'lord_y'",
                         {"id": other_id})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)",
                         {"c": other_id,
                          "l": nf_fort[0][0] if nf_fort else town_of[nf][0]})

        before_n = ph.rows(conn, "MATCH (c:Character) RETURN count(c)")[0][0]
        made = clergy_gen.ensure_church_clergy(conn)
        after_n = ph.rows(conn, "MATCH (c:Character) RETURN count(c)")[0][0]
        # The world copy has ALREADY been through the revision-6
        # clergy-backfill doctor at boot (world_doctors), so its forum
        # counties may have their heads before this call; the stamp must
        # leave heads in place and make the fixture city's bishops.
        _heads_now = ph.rows(conn, "MATCH (c:Character) WHERE "
                                   "'Church Head' IN c.roles RETURN count(c)")[0][0]
        check("S0 the stamp made rows (or the boot doctor already had)",
              (made["heads"] > 0 or _heads_now > 0) and made["bishops"] > 0,
              f"{made} heads_now={_heads_now}")
        check("S0b row count grew by exactly heads + bishops",
              after_n - before_n == made["heads"] + made["bishops"],
              f"{after_n - before_n} vs {made}")

        # S1 heads exist exactly for forum counties
        heads = {}
        for cid in counties:
            h = clergy_gen.church_head_of(conn, cid)
            if h:
                heads[cid] = h
        check("S1 church heads exist exactly for the counties whose faith keeps "
              "a forum", set(heads) == set(forum_counties),
              f"{len(heads)} heads / {len(forum_counties)} forum counties")
        check("S1b one head per county, no two counties share one",
              len(set(heads.values())) == len(heads))

        # S2 titles + roles + faith
        bad = []
        for cid, hid in heads.items():
            row = ph.rows(conn, "MATCH (c:Character {id: $id}) "
                                "RETURN c.roles, c.is_placeholder", {"id": hid})
            roles, thin = row[0]
            f = religion.religion_of(conn, hid)[0]
            if (cat.church_head_title(faith_of[cid]) not in roles
                    or "Church Head" not in roles or not thin
                    or cat.resolve_id(f) != faith_of[cid]):
                bad.append((cid, roles, f))
        check("S2 each head holds the faith's title, the 'Church Head' role, is a "
              "placeholder and follows the county's faith", not bad, str(bad[:3]))

        # where they stand: the county town (no structures exist in the old
        # world, so the settlement itself)
        stray = [c for c, h in heads.items()
                 if _loc(conn, h) != town_of[c][0]]
        check("S2b heads stand at their county town", not stray, str(stray[:3]))

        # S3 bishops exactly for forum-faith cities
        bishops = {}
        for cid in counties:
            if cid not in town_of:
                continue
            b = clergy_gen.bishop_of(conn, town_of[cid][0])
            if b:
                bishops[cid] = b
        check("S3 bishops exist exactly for the forum-faith cities",
              set(bishops) == set(all_cities),
              f"{len(bishops)} bishops / {len(all_cities)} forum cities")
        bad = []
        for cid, bid in bishops.items():
            roles = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                            {"id": bid})[0][0]
            if "Bishop" not in roles or cat.bishop_title(faith_of[cid]) not in roles:
                bad.append((cid, roles))
        check("S3b a bishop carries the 'Bishop' role and the faith's prelate "
              "title", not bad, str(bad[:3]))
        check("S3c a city's head and bishop are two people",
              all(heads[c] != bishops[c] for c in bishops))

        # S4 no STRING NULLs on the new rows beyond what a plain placeholder shares
        cols = _string_cols(conn)
        control = _null_cols(conn, chap_id, cols)
        new_ids = list(heads.values()) + list(bishops.values())
        worst = set()
        for nid in new_ids:
            worst |= (_null_cols(conn, nid, cols) - control)
        check("S4 no STRING column is NULL on a stamped row (beyond what the "
              "standard placeholder insert leaves, shared with the control)",
              not worst, f"extra NULLs: {sorted(worst)}; control: {sorted(control)}")

        # L1 the chaplain's liaison
        check("L1 the court chaplain is liaison to his county's church head",
              clergy_gen.liaison_of(conn, chap_id) == heads[chap_county],
              str(clergy_gen.liaison_of(conn, chap_id)))
        check("L1b the head knows his chaplains",
              chap_id in clergy_gen.chaplains_of(conn, heads[chap_county]))
        if other_id:
            check("L2 a chaplain in a county with no forum is linked to nobody",
                  clergy_gen.liaison_of(conn, other_id) is None)

        # S5 idempotent
        snap = ph.rows(conn, "MATCH (c:Character) RETURN count(c)")[0][0]
        edges = ph.rows(conn, "MATCH ()-[l:LIAISON_OF]->() RETURN count(l)")[0][0]
        again = clergy_gen.ensure_church_clergy(conn)
        snap2 = ph.rows(conn, "MATCH (c:Character) RETURN count(c)")[0][0]
        edges2 = ph.rows(conn, "MATCH ()-[l:LIAISON_OF]->() RETURN count(l)")[0][0]
        check("S5 a second run mints nothing", snap2 == snap and edges2 == edges
              and again == {"heads": 0, "bishops": 0, "liaisons": 0},
              f"{again}; characters {snap}->{snap2}; edges {edges}->{edges2}")

        # S6 finders
        if non_forum:
            check("S6 a county whose faith keeps no forum has no church head",
                  clergy_gen.church_head_of(conn, non_forum[0]) is None)
        check("S6b bishop_of a town (not a city) is None",
              all(clergy_gen.bishop_of(conn, town_of[c][0]) is None
                  for c in plain_towns[:3]))
        gone = heads[forum_counties[-1]]
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true",
                     {"id": gone})
        check("S6c a dead church head is not returned",
              clergy_gen.church_head_of(conn, forum_counties[-1]) is None)
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = false",
                     {"id": gone})

        # P1-P3: the lazy path. A city's Cathedral...
        ccounty = cities[0]
        csid = town_of[ccounty][0]
        cfaith = faith_of[ccounty]
        cath = _make_structure(conn, csid, "Probe Cathedral", "Cathedral")
        staff = generate_placeholder_staff(conn, cath, "Cathedral", today)
        here = ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->"
                             "(b:LocationNode {id: $b}) RETURN c.id, c.roles "
                             "ORDER BY c.id", {"b": cath})
        prelate = cat.bishop_title(cfaith)
        masters = [r for r in here if "Bishop" in r[1]]
        hands = [r for r in here if any(x.endswith("'s Hand") for x in r[1])]
        check("P1 the cathedral holds exactly ONE Bishop - the stamped one, "
              "moved in from the settlement",
              [m[0] for m in masters] == [bishops[ccounty]],
              f"{[(m[0], m[1]) for m in masters]}")
        check("P2 the stamped Bishop's hands still come (two) and the church "
              "head of the city sits there too",
              len(hands) == 2 and heads[ccounty] in [r[0] for r in here]
              and len(staff) == 2, f"hands={len(hands)} here={len(here)} staff={len(staff)}")
        check("P2b the Bishop is no longer at the settlement level",
              _loc(conn, bishops[ccounty]) == cath)

        # ...and a town's Church: the head moves in, the parish priest is minted.
        tcounty = plain_towns[0]
        tsid = town_of[tcounty][0]
        tfaith = faith_of[tcounty]
        church = _make_structure(conn, tsid, "Probe Church", "Church")
        generate_placeholder_staff(conn, church, "Church", today)
        here = ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->"
                             "(b:LocationNode {id: $b}) RETURN c.id, c.roles "
                             "ORDER BY c.id", {"b": church})
        parish = cat.clergy_title(tfaith, "parish")
        check("P3 a town's Church seats its church head and still gets its "
              "parish priest",
              heads[tcounty] in [r[0] for r in here]
              and sum(1 for r in here if parish in r[1]) == 1,
              f"{[(r[0], r[1]) for r in here]}")

        # a Church in a CITY does not take the head (he sits in the Cathedral)
        c2 = _make_structure(conn, csid, "Probe City Church", "Church")
        generate_placeholder_staff(conn, c2, "Church", today)
        check("P4 a city's parish church does not take the church head",
              heads[ccounty] not in [r[0] for r in ph.rows(
                  conn, "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode "
                        "{id: $b}) RETURN c.id", {"b": c2})])

        # a cathedral with NO stamped bishop (a pagan city) still gets its master
        if non_forum:
            nsid = town_of[non_forum[0]][0]
            ncath = _make_structure(conn, nsid, "Probe Temple", "Cathedral")
            nstaff = generate_placeholder_staff(conn, ncath, "Cathedral", today)
            check("P5 a cathedral with no stamped bishop keeps its own master "
                  "and hands (3)", len(nstaff) == 3, str(len(nstaff)))
    finally:
        ph.close_world(db, conn)
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    run_pure()
    run_world()
    print(f"\n{PASSED} passed, {FAILED} failed")
    sys.exit(0 if FAILED == 0 else 1)


if __name__ == "__main__":
    main()
