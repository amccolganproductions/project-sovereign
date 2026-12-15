"""
shop_names_probe.py — probe for working-building titles (db/shop_names.py).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe shop_names_probe

Checks:
  S1. after `ensure_titles` on a settlement with working buildings: every titled
      building is a working kind with a living keeper or a SIGN kind; no dwelling
      and no civic or holy kind has a title; all titles in the settlement are
      distinct;
  S2. a second `ensure_titles` writes 0 and changes nothing; the same world copy
      gives the same titles on a fresh computation (`title_for` equals the stored
      title for each);
  S3. rule a, b (two sons, and exactly one), c: stage each on the copy (add a
      WIDOW_OF edge the way the code that owns it does; mint sons with the
      placeholder household helper) and assert the exact string;
  S4. a SIGN kind's title starts with "The ", uses only the given words, and a
      Brothel never gets "Hanged" or "Drowned";
  S5. kill a keeper (set is_dead as another probe does) AFTER the title exists:
      the title is unchanged;
  S6. two buildings forced to the same first choice get different titles by rule 4;
  S7. `display_name` falls back to the node's name for a building with no title;
      no function here ever changes `LocationNode.name` (compare names before and
      after).
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import death_engine  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import schema  # noqa: E402
from db import shop_names  # noqa: E402
from db import venues  # noqa: E402
from db import world_paths  # noqa: E402
from db.placeholder_generator import (  # noqa: E402
    OCCUPATIONS,
    generate_dob,
    generate_placeholder_household,
    generate_placeholder_staff,
    insert_placeholder_char,
)

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _today(conn):
    row = _one(
        conn,
        "MATCH (g:GameState) RETURN g.current_date ORDER BY g.current_date LIMIT 1",
    )
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(d, "date"):
        d = d.date()
    return d if isinstance(d, datetime.date) else datetime.date(1066, 1, 1)


def _insert_structure(conn, settlement_id, sid, name, category, subcategory, names_before):
    blob = {
        "charter_category": category,
        "charter_subcategory": subcategory,
        "parent_settlement_id": settlement_id,
        "local_x": 0.0,
        "local_y": 0.0,
    }
    god._insert_nodes_edges(
        conn,
        [
            {
                "id": sid,
                "name": name,
                "type": "Structure",
                "x": 100.0,
                "y": 100.0,
                "elevation": 10.0,
                "local_x": 0.0,
                "local_y": 0.0,
                "width": 8.0,
                "height": 8.0,
                "z_level": 0,
                "polygon": "",
                "blob": blob,
            }
        ],
        [{"type": "CONTAINS", "from": settlement_id, "to": sid}],
    )
    names_before[sid] = name


def _insert_room(conn, structure_id, rid, name, names_before):
    god._insert_nodes_edges(
        conn,
        [
            {
                "id": rid,
                "name": name,
                "type": "Room",
                "x": 100.0,
                "y": 100.0,
                "elevation": 10.0,
                "local_x": 0.0,
                "local_y": 0.0,
                "width": 4.0,
                "height": 4.0,
                "z_level": 0,
                "polygon": "",
                "blob": {},
            }
        ],
        [{"type": "CONTAINS", "from": structure_id, "to": rid}],
    )
    names_before[rid] = name


def _locate(conn, cid, lid):
    conn.execute(
        "MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"cid": cid},
    )
    conn.execute(
        "MATCH (c:Character {id: $cid}), (l:LocationNode {id: $lid}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"cid": cid, "lid": lid},
    )


def _prepare_settlement(conn, names_before):
    """Find a Settlement on the copy and ensure it has populated working
    structures (keeper-named and sign-named), a residential dwelling, a
    civic/holy structure, and a keeperless working structure."""
    today = _today(conn)
    built = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
            "WHERE s.type = 'Settlement' AND b.type = 'Structure' "
            "RETURN DISTINCT s.id ORDER BY s.id",
        )
    ]
    if built:
        sid = built[0]
    else:
        any_s = _rows(
            conn,
            "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id ORDER BY s.id LIMIT 1",
        )
        sid = any_s[0][0] if any_s else None
    if not sid:
        return None

    structs = god.existing_structures(conn, sid)
    if not structs:
        try:
            lay, _ = god.ensure_layout_geometry(conn, sid)
            for idx, slot in enumerate(lay.get("buildings", [])[:12]):
                if slot.get("shape") not in god.NON_ENTERABLE_SHAPES:
                    god.materialize_single_lot(conn, sid, idx)
        except Exception:
            pass
        structs = god.existing_structures(conn, sid)

    has_keeper_shop = False
    has_sign_shop = False
    has_dwelling = False
    has_civic_holy = False

    for st in structs:
        bid = st["id"]
        blob = st.get("blob") or {}
        cat = str(blob.get("charter_category") or "").strip()
        sub = str(blob.get("charter_subcategory") or "").strip()
        if cat == "Residential":
            has_dwelling = True
            continue
        if sub in shop_names.CIVIC_HOLY_KINDS:
            has_civic_holy = True
            continue
        if sub in shop_names.SIGN_KINDS:
            has_sign_shop = True
            continue
        if sub in shop_names.KEEPER_KINDS:
            if not shop_names._living_keeper(conn, bid, sub):
                generate_placeholder_staff(conn, bid, sub, today)
            if shop_names._living_keeper(conn, bid, sub):
                has_keeper_shop = True

    if not has_keeper_shop:
        bid = "loc_shop_probe_s1_bakery"
        _insert_structure(conn, sid, bid, "Bakery", "Function", "Bakery", names_before)
        generate_placeholder_staff(conn, bid, "Bakery", today)
    if not has_sign_shop:
        bid = "loc_shop_probe_s1_tavern"
        _insert_structure(conn, sid, bid, "Tavern", "Function", "Tavern", names_before)
        generate_placeholder_staff(conn, bid, "Tavern", today)
    if not has_dwelling:
        bid = "loc_shop_probe_s1_house"
        _insert_structure(conn, sid, bid, "Small House #1", "Residential", "Small House", names_before)
    if not has_civic_holy:
        bid = "loc_shop_probe_s1_church"
        _insert_structure(conn, sid, bid, "Church", "Function", "Church", names_before)

    # Also stage one keeperless working building so S1 & S7 verify it stays ''
    empty_bid = "loc_shop_probe_s1_empty_cooper"
    _insert_structure(conn, sid, empty_bid, "Cooperage", "Function", "Cooper", names_before)
    return sid


def _valid_sign_words(title, kind):
    if not title.startswith("The "):
        return False
    rest = title[4:]
    for adj in shop_names.ADJECTIVES:
        if kind == "Brothel" and adj in ("Hanged", "Drowned"):
            continue
        if not rest.startswith(adj + " "):
            continue
        noun_part = rest[len(adj) + 1:]
        for noun in shop_names.NOUNS:
            expected_noun = (
                shop_names._NOUN_PLURALS.get(noun, f"{noun}s")
                if adj in ("Three", "Twin")
                else noun
            )
            if noun_part == expected_noun:
                return True
    return False


def run_probe(conn):
    schema.ensure_migrations(conn)
    death_engine.ensure_schema(conn)
    today = _today(conn)

    names_before = {
        r[0]: r[1]
        for r in _rows(conn, "MATCH (l:LocationNode) RETURN l.id, l.name ORDER BY l.id")
    }

    sid = _prepare_settlement(conn, names_before)
    check("world has a Settlement for shop_names probe", bool(sid), str(sid))
    if not sid:
        return

    # S1. ensure_titles on a settlement with working buildings
    print("\nS1. ensure_titles on a settlement with working buildings")
    wrote1 = shop_names.ensure_titles(conn, sid)
    check("ensure_titles wrote at least one title", wrote1 > 0, f"wrote1={wrote1}")

    s1_rows = _rows(
        conn,
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' "
        "RETURN b.id, b.name, b.blob, coalesce(b.title, '') ORDER BY b.id",
        {"sid": sid},
    )
    bad_titled = []
    bad_untitled = []
    bad_dwelling_or_civic = []
    titles_list = []

    for bid, bname, raw_blob, btitle in s1_rows:
        try:
            blob = json.loads(raw_blob) if raw_blob else {}
        except Exception:
            blob = {}
        cat = str(blob.get("charter_category") or "").strip()
        sub = str(blob.get("charter_subcategory") or "").strip()
        is_dwelling = cat == "Residential"
        is_civic = sub in shop_names.CIVIC_HOLY_KINDS or str(bname or "").strip() in shop_names.CIVIC_HOLY_KINDS
        is_sign = sub in shop_names.SIGN_KINDS and not is_dwelling and not is_civic
        has_keeper = (
            bool(sub)
            and not is_dwelling
            and not is_civic
            and not is_sign
            and shop_names._living_keeper(conn, bid, sub) is not None
        )
        if btitle:
            titles_list.append(btitle)
            if is_dwelling or is_civic:
                bad_dwelling_or_civic.append((bid, bname, cat, sub, btitle))
            elif not (is_sign or has_keeper):
                bad_titled.append((bid, bname, cat, sub, btitle))
        else:
            if is_sign or has_keeper:
                bad_untitled.append((bid, bname, cat, sub))

    check(
        "S1: every titled building is a working kind with a living keeper or a SIGN kind",
        not bad_titled and not bad_untitled and len(titles_list) > 0,
        f"bad_titled={bad_titled[:3]} bad_untitled={bad_untitled[:3]}",
    )
    check(
        "S1: no dwelling and no civic or holy kind has a title",
        not bad_dwelling_or_civic,
        str(bad_dwelling_or_civic[:3]),
    )
    check(
        "S1: all titles in the settlement are distinct",
        len(titles_list) == len(set(titles_list)),
        f"count={len(titles_list)} distinct={len(set(titles_list))}",
    )

    # S2. second ensure_titles writes 0 and changes nothing; fresh title_for matches stored
    print("\nS2. idempotence of ensure_titles and determinism of title_for")
    stored_before_s2 = {bid: btitle for bid, _n, _b, btitle in s1_rows}
    wrote2 = shop_names.ensure_titles(conn, sid)
    stored_after_s2 = {
        r[0]: r[1]
        for r in _rows(
            conn,
            "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' "
            "RETURN b.id, coalesce(b.title, '') ORDER BY b.id",
            {"sid": sid},
        )
    }
    check(
        "S2: second ensure_titles writes 0 and changes nothing",
        wrote2 == 0 and stored_after_s2 == stored_before_s2,
        f"wrote2={wrote2}",
    )

    fresh_taken = set()
    mismatches_s2 = []
    for bid, _n, _b, stored_t in s1_rows:
        computed_t = shop_names.title_for(conn, bid, taken=fresh_taken)
        if computed_t:
            fresh_taken.add(computed_t)
        if computed_t != stored_t or shop_names.title_of(conn, bid) != stored_t:
            mismatches_s2.append((bid, stored_t, computed_t))
    check(
        "S2: fresh title_for computation equals stored title for every structure",
        not mismatches_s2,
        str(mismatches_s2[:3]),
    )

    # S3. rules a (widow), b (one son and two sons), c (first name + 's)
    print("\nS3. rules a, b (one son and two sons), and c")
    probe_sid = "loc_shop_probe_s3_settlement"
    god._insert_nodes_edges(
        conn,
        [
            {
                "id": probe_sid,
                "name": "Probe Stead",
                "type": "Settlement",
                "x": 120.0,
                "y": 120.0,
                "elevation": 10.0,
                "local_x": 0.0,
                "local_y": 0.0,
                "width": 50.0,
                "height": 50.0,
                "z_level": 0,
                "polygon": "",
                "blob": {"kind": "Town"},
            }
        ],
        [],
    )
    names_before[probe_sid] = "Probe Stead"

    # Rule a: widow with WIDOW_OF edge (created the way death_engine.py owns it)
    widow_struct = "loc_shop_probe_s3_widow_bakery"
    _insert_structure(conn, probe_sid, widow_struct, "Bakery", "Function", "Bakery", names_before)
    widow_cid = "ch_shop_probe_widow"
    dead_husband_cid = "ch_shop_probe_husband"
    insert_placeholder_char(
        conn, widow_cid, "Edith Fletcher", generate_dob(38, today), "Female",
        roles=["Resident", "Baker"],
    )
    insert_placeholder_char(
        conn, dead_husband_cid, "Thomas Fletcher", generate_dob(40, today), "Male",
        roles=["Resident"],
    )
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": dead_husband_cid})
    _locate(conn, widow_cid, widow_struct)
    conn.execute(
        "MATCH (s:Character {id: $s}), (c:Character {id: $c}) "
        "CREATE (s)-[:WIDOW_OF]->(c)",
        {"s": widow_cid, "c": dead_husband_cid},
    )
    got_a = shop_names.title_for(conn, widow_struct)
    check(
        "S3 (rule a): female keeper with WIDOW_OF edge -> \"Widow Fletcher's\"",
        got_a == "Widow Fletcher's",
        f"got={got_a!r}",
    )

    # Rule b: mint household with generate_placeholder_household, then stage 1 son and 2 sons
    sons_struct = "loc_shop_probe_s3_sons_bakery"
    sons_room = "loc_shop_probe_s3_sons_room"
    _insert_structure(conn, probe_sid, sons_struct, "Bakery", "Function", "Bakery", names_before)
    _insert_room(conn, sons_struct, sons_room, "Bakehouse", names_before)
    fam = generate_placeholder_household(conn, sons_struct, today)
    leader_cid = fam[0]["id"]
    for member in fam[1:]:
        conn.execute(
            "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
            {"id": member["id"]},
        )
        conn.execute(
            "MATCH (p:Character {id: $p})-[r:IS_PARENT_OF]->(c:Character {id: $c}) DELETE r",
            {"p": leader_cid, "c": member["id"]},
        )
    conn.execute(
        "MATCH (c:Character {id: $id}) "
        "SET c.name = 'Wat Miller', c.gender = 'Male', c.roles = $roles",
        {"id": leader_cid, "roles": ["Resident", "Baker"]},
    )
    son1_cid = "ch_shop_probe_son1"
    insert_placeholder_char(
        conn, son1_cid, "Hal Miller", generate_dob(16, today), "Male",
        roles=["Resident"],
    )
    _locate(conn, son1_cid, sons_struct)
    conn.execute(
        "MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) "
        "CREATE (p)-[:IS_PARENT_OF]->(c)",
        {"pid": leader_cid, "cid": son1_cid},
    )
    conn.execute(
        "MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) "
        "CREATE (c)-[:IS_CHILD_OF]->(p)",
        {"pid": leader_cid, "cid": son1_cid},
    )
    # Also a boy aged 12 (under 14) and a daughter aged 18 to verify they don't count as adult sons
    young_son_cid = "ch_shop_probe_son_young"
    insert_placeholder_char(
        conn, young_son_cid, "Pip Miller", generate_dob(12, today), "Male",
        roles=["Resident"],
    )
    _locate(conn, young_son_cid, sons_struct)
    conn.execute(
        "MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) "
        "CREATE (p)-[:IS_PARENT_OF]->(c)",
        {"pid": leader_cid, "cid": young_son_cid},
    )
    got_b1 = shop_names.title_for(conn, sons_struct)
    check(
        "S3 (rule b, one son): keeper with 1 living son >= 14 -> \"Miller and Son, Bakers\"",
        got_b1 == "Miller and Son, Bakers",
        f"got={got_b1!r}",
    )

    son2_cid = "ch_shop_probe_son2"
    insert_placeholder_char(
        conn, son2_cid, "Rob Miller", generate_dob(14, today), "Male",
        roles=["Resident"],
    )
    # Place second son in a room of the structure to verify room containment works
    _locate(conn, son2_cid, sons_room)
    conn.execute(
        "MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) "
        "CREATE (p)-[:IS_PARENT_OF]->(c)",
        {"pid": leader_cid, "cid": son2_cid},
    )
    conn.execute(
        "MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) "
        "CREATE (c)-[:IS_CHILD_OF]->(p)",
        {"pid": leader_cid, "cid": son2_cid},
    )
    got_b2 = shop_names.title_for(conn, sons_struct)
    check(
        "S3 (rule b, two sons): keeper with 2 living sons >= 14 -> \"Miller and Sons, Bakers\"",
        got_b2 == "Miller and Sons, Bakers",
        f"got={got_b2!r}",
    )

    # Rule c: ordinary keeper ("Dewi's Bakery") and keeper ending in 's' ("Rhys's Bakery")
    c_struct1 = "loc_shop_probe_s3_c_dewi"
    _insert_structure(conn, probe_sid, c_struct1, "Bakery", "Function", "Bakery", names_before)
    dewi_cid = "ch_shop_probe_dewi"
    insert_placeholder_char(
        conn, dewi_cid, "Dewi Marsh", generate_dob(35, today), "Male",
        roles=["Resident", "Baker"],
    )
    _locate(conn, dewi_cid, c_struct1)
    got_c1 = shop_names.title_for(conn, c_struct1)
    check(
        "S3 (rule c): keeper Dewi Marsh -> \"Dewi's Bakery\"",
        got_c1 == "Dewi's Bakery",
        f"got={got_c1!r}",
    )

    c_struct2 = "loc_shop_probe_s3_c_rhys"
    _insert_structure(conn, probe_sid, c_struct2, "Bakery", "Function", "Bakery", names_before)
    rhys_cid = "ch_shop_probe_rhys"
    insert_placeholder_char(
        conn, rhys_cid, "Rhys Marsh", generate_dob(35, today), "Male",
        roles=["Resident", "Baker"],
    )
    _locate(conn, rhys_cid, c_struct2)
    got_c2 = shop_names.title_for(conn, c_struct2)
    check(
        "S3 (rule c, name ending in s): keeper Rhys Marsh -> \"Rhys's Bakery\"",
        got_c2 == "Rhys's Bakery",
        f"got={got_c2!r}",
    )

    # S4. SIGN kinds: venue kinds take their venue sign; non-venue SIGN kinds use shop_names sign words
    print("\nS4. SIGN kinds vocabulary and Brothel restriction")
    bad_signs = []
    bad_brothels = []
    for k_idx, skind in enumerate(shop_names.SIGN_KINDS):
        s_id = f"loc_shop_probe_s4_{k_idx}_{skind.replace(' ', '_')}"
        _insert_structure(conn, probe_sid, s_id, skind, "Function", skind, names_before)
        t = shop_names.title_for(conn, s_id)
        if venues.kind_for_subcategory(skind) is not None:
            if t != venues.sign_name(s_id):
                bad_signs.append((skind, s_id, t))
        else:
            if not _valid_sign_words(t, skind):
                bad_signs.append((skind, s_id, t))
    for i in range(250):
        fake_id = f"loc_shop_probe_brothel_scan_{i}"
        bt = shop_names._sign_title(fake_id, "Brothel", set())
        if (
            not _valid_sign_words(bt, "Brothel")
            or "Hanged" in bt
            or "Drowned" in bt
            or "Brothel" in bt
        ):
            bad_brothels.append((fake_id, bt))
        tt = shop_names._sign_title(fake_id, "Tavern", set())
        if not _valid_sign_words(tt, "Tavern"):
            bad_signs.append(("Tavern", fake_id, tt))
    check(
        "S4: venue SIGN kinds equal venues.sign_name and non-venue SIGN kinds start with 'The ' using shop_names sign words",
        not bad_signs,
        str(bad_signs[:3]),
    )
    check(
        "S4: a Brothel never gets 'Hanged' or 'Drowned' and never ends in 'Brothel'",
        not bad_brothels,
        str(bad_brothels[:3]),
    )

    # S5. kill a keeper AFTER the title exists: the title is unchanged
    print("\nS5. title survives keeper death")
    shop_names.ensure_titles(conn, probe_sid)
    title_before_death = shop_names.title_of(conn, c_struct1)
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": dewi_cid})
    shop_names.ensure_titles(conn, probe_sid)
    title_after_death = shop_names.title_of(conn, c_struct1)
    check(
        "S5: killing the keeper after ensure_titles leaves the stored title unchanged",
        title_before_death == "Dewi's Bakery" and title_after_death == "Dewi's Bakery",
        f"before={title_before_death!r} after={title_after_death!r}",
    )

    # S6. two buildings forced to the same first choice get different titles by rule 4
    print("\nS6. clash resolution within a settlement (keeper full name, roman numerals, sign sequence)")
    clash_sid = "loc_shop_probe_s6_settlement"
    god._insert_nodes_edges(
        conn,
        [
            {
                "id": clash_sid,
                "name": "Clash Town",
                "type": "Settlement",
                "x": 140.0,
                "y": 140.0,
                "elevation": 10.0,
                "local_x": 0.0,
                "local_y": 0.0,
                "width": 50.0,
                "height": 50.0,
                "z_level": 0,
                "polygon": "",
                "blob": {"kind": "Town"},
            }
        ],
        [],
    )
    names_before[clash_sid] = "Clash Town"

    # Three Bakeries whose keepers are all named "Dewi Marsh"
    b_ids = [
        "loc_shop_probe_s6_bakery_1",
        "loc_shop_probe_s6_bakery_2",
        "loc_shop_probe_s6_bakery_3",
    ]
    for idx, bid in enumerate(b_ids):
        _insert_structure(conn, clash_sid, bid, f"Bakery #{idx + 1}", "Function", "Bakery", names_before)
        kcid = f"ch_shop_probe_s6_dewi_{idx}"
        insert_placeholder_char(
            conn, kcid, "Dewi Marsh", generate_dob(30 + idx, today), "Male",
            roles=["Resident", "Baker"],
        )
        _locate(conn, kcid, bid)

    # Two non-venue SIGN buildings (Brothels) whose structure ids collide on their first sign choice
    clash_sign_kind = next(
        k for k in shop_names.SIGN_KINDS if venues.kind_for_subcategory(k) is None
    )
    seen_first_sign = {}
    sign_pair = None
    for i in range(1000):
        cand_id = f"loc_shop_probe_s6_brothel_{i:04d}"
        first_sign = shop_names._sign_title(cand_id, clash_sign_kind, set())
        if first_sign in seen_first_sign:
            sign_pair = (seen_first_sign[first_sign], cand_id, first_sign)
            break
        seen_first_sign[first_sign] = cand_id

    br1_id, br2_id, shared_sign = sign_pair
    _insert_structure(
        conn, clash_sid, br1_id, f"{clash_sign_kind} #1", "Function", clash_sign_kind, names_before
    )
    _insert_structure(
        conn, clash_sid, br2_id, f"{clash_sign_kind} #2", "Function", clash_sign_kind, names_before
    )

    t1_id = "loc_shop_probe_s6_tavern_0001"
    t2_id = "loc_shop_probe_s6_tavern_0002"
    _insert_structure(conn, clash_sid, t1_id, "Tavern #1", "Function", "Tavern", names_before)
    _insert_structure(conn, clash_sid, t2_id, "Tavern #2", "Function", "Tavern", names_before)

    shop_names.ensure_titles(conn, clash_sid)
    got_b_titles = [shop_names.title_of(conn, bid) for bid in b_ids]
    check(
        "S6 (keeper clash): 1st gets 'Dewi's Bakery', 2nd 'Dewi Marsh's Bakery', 3rd 'Dewi Marsh's Bakery II'",
        got_b_titles == ["Dewi's Bakery", "Dewi Marsh's Bakery", "Dewi Marsh's Bakery II"],
        f"got={got_b_titles}",
    )

    got_br1 = shop_names.title_of(conn, br1_id)
    got_br2 = shop_names.title_of(conn, br2_id)
    expected_br2 = shop_names.title_for(conn, br2_id, taken={got_br1})
    check(
        "S6 (sign clash): two Brothels with the same 1st sign get distinct valid sign titles",
        got_br1 == shared_sign
        and got_br2 != got_br1
        and got_br2 == expected_br2
        and _valid_sign_words(got_br2, clash_sign_kind),
        f"br1={got_br1!r} br2={got_br2!r} expected_br2={expected_br2!r}",
    )
    check(
        "S6 (venue signs): two Taverns each carry their own venue sign",
        shop_names.title_of(conn, t1_id) == venues.sign_name(t1_id)
        and shop_names.title_of(conn, t2_id) == venues.sign_name(t2_id),
        f"t1={shop_names.title_of(conn, t1_id)!r} t2={shop_names.title_of(conn, t2_id)!r}",
    )

    # S7. display_name falls back to LocationNode.name when untitled; LocationNode.name never changes
    print("\nS7. display_name fallback and LocationNode.name preservation")
    house_id = "loc_shop_probe_s1_house" if "loc_shop_probe_s1_house" in names_before else None
    if not house_id:
        for bid, bname, raw_blob, btitle in s1_rows:
            if not btitle:
                house_id = bid
                break
    empty_cooper = "loc_shop_probe_s1_empty_cooper"
    check(
        "S7: display_name returns title when titled, and falls back to LocationNode.name when untitled",
        shop_names.display_name(conn, b_ids[0]) == "Dewi's Bakery"
        and shop_names.title_of(conn, empty_cooper) == ""
        and shop_names.display_name(conn, empty_cooper) == names_before[empty_cooper]
        and (
            not house_id
            or (
                shop_names.title_of(conn, house_id) == ""
                and shop_names.display_name(conn, house_id) == names_before[house_id]
            )
        ),
        f"cooper={shop_names.display_name(conn, empty_cooper)!r}",
    )

    names_after = {
        r[0]: r[1]
        for r in _rows(conn, "MATCH (l:LocationNode) RETURN l.id, l.name ORDER BY l.id")
    }
    changed_names = [
        (nid, names_before[nid], names_after.get(nid))
        for nid in names_before
        if names_after.get(nid) != names_before[nid]
    ]
    check(
        "S7: no function ever changes LocationNode.name",
        not changed_names,
        str(changed_names[:5]),
    )

    # B1. ensure_keepers_and_titles peoples at most budget; repeated calls reach a fixed point
    print("\nB1. ensure_keepers_and_titles bounded budget and fixed point")
    real_settlements = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
            "AND NOT s.id STARTS WITH 'loc_shop_probe_' "
            "RETURN s.id ORDER BY s.id",
        )
    ]
    b_sid = next((cand for cand in real_settlements if cand != sid), sid)
    lay_b, _ = god.ensure_layout_geometry(conn, b_sid)
    conn.execute(
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' SET b.title = ''",
        {"sid": b_sid},
    )

    def _unpeopled_working(settlement_id):
        out_ids = []
        for bid, raw_blob in _rows(
            conn,
            "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id",
            {"sid": settlement_id},
        ):
            try:
                bdict = json.loads(raw_blob) if raw_blob else {}
            except Exception:
                bdict = {}
            if str(bdict.get("charter_category") or "").strip() == "Residential":
                continue
            if not shop_names._occupant_ids_of_structure(conn, bid):
                out_ids.append(bid)
        return out_ids

    if len(_unpeopled_working(b_sid)) < 4:
        for bid, raw_blob in _rows(
            conn,
            "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id",
            {"sid": b_sid},
        ):
            try:
                bdict = json.loads(raw_blob) if raw_blob else {}
            except Exception:
                bdict = {}
            if str(bdict.get("charter_category") or "").strip() == "Residential":
                continue
            for occ_id in shop_names._occupant_ids_of_structure(conn, bid):
                conn.execute(
                    "MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                    {"cid": occ_id},
                )

    fallback_crafts = ["Bakery", "Blacksmith", "Weaver", "Cooper"]
    craft_idx = 0
    while len(_unpeopled_working(b_sid)) < 4 and craft_idx < len(fallback_crafts):
        sub_kind = fallback_crafts[craft_idx]
        craft_idx += 1
        new_bid = f"loc_shop_probe_b1_{sub_kind.lower()}_{craft_idx}"
        _insert_structure(conn, b_sid, new_bid, sub_kind, "Function", sub_kind, names_before)
        for slot in lay_b.get("buildings", []):
            if not slot.get("structure_id") and slot.get("shape") not in god.NON_ENTERABLE_SHAPES:
                slot["structure_id"] = new_bid
                god.save_layout(b_sid, lay_b)
                break

    before_b1 = _unpeopled_working(b_sid)
    r1 = god.ensure_keepers_and_titles(conn, b_sid, budget=3)
    after_b1 = _unpeopled_working(b_sid)
    peopled_b1 = len(set(before_b1) - set(after_b1))
    check(
        "B1: ensure_keepers_and_titles(conn, sid, budget=3) peoples at most 3",
        isinstance(r1, dict)
        and 1 <= r1.get("staffed", 0) <= 3
        and peopled_b1 == r1.get("staffed", 0)
        and len(after_b1) >= 1,
        f"r1={r1} before={len(before_b1)} after={len(after_b1)}",
    )

    step_results = []
    reached_zero = False
    for _ in range(40):
        sr = god.ensure_keepers_and_titles(conn, b_sid, budget=3)
        step_results.append(sr)
        if sr == {"staffed": 0, "titled": 0}:
            reached_zero = True
            break
    r_fixed = god.ensure_keepers_and_titles(conn, b_sid, budget=3)
    check(
        "B1: repeated calls reach a fixed point where a further call returns {'staffed': 0, 'titled': 0}",
        reached_zero
        and r_fixed == {"staffed": 0, "titled": 0}
        and all(0 <= s.get("staffed", 0) <= 3 for s in step_results),
        f"r_fixed={r_fixed} steps={step_results[:6]}",
    )

    # B2. at the fixed point at least one keeper-named title exists and every title is unique
    print("\nB2. keeper-named titles and uniqueness at the fixed point")
    b2_rows = _rows(
        conn,
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' "
        "RETURN b.id, b.blob, coalesce(b.title, '') ORDER BY b.id",
        {"sid": b_sid},
    )
    b2_titles = [t for _bid, _b, t in b2_rows if t]
    keeper_titles = [t for t in b2_titles if not t.startswith("The ")]
    has_keeper_craft = False
    for bid, raw_blob, _t in b2_rows:
        try:
            bdict = json.loads(raw_blob) if raw_blob else {}
        except Exception:
            bdict = {}
        sub = str(bdict.get("charter_subcategory") or "").strip()
        if sub in shop_names.KEEPER_KINDS and shop_names._living_keeper(conn, bid, sub):
            has_keeper_craft = True
            break
    check(
        "B2: at the fixed point at least one keeper-named title exists and every title is unique",
        has_keeper_craft
        and len(keeper_titles) >= 1
        and len(b2_titles) == len(set(b2_titles)),
        f"keeper_titles={keeper_titles[:4]} total={len(b2_titles)} distinct={len(set(b2_titles))}",
    )

    # B3. world_settlement returns kind and title on every slot without writing them to the cached layout json
    print("\nB3. world_settlement slot kind/title fields and clean on-disk cache")
    import world_api

    world_api._conn = conn
    payload_b3 = world_api.world_settlement(b_sid)
    slots_b3 = ((payload_b3 or {}).get("layout") or {}).get("buildings") or []
    stored_meta_b3 = {}
    for bid, raw_blob, btitle in _rows(
        conn,
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' "
        "RETURN b.id, b.blob, coalesce(b.title, '') ORDER BY b.id",
        {"sid": b_sid},
    ):
        try:
            bdict = json.loads(raw_blob) if raw_blob else {}
        except Exception:
            bdict = {}
        sub = str(bdict.get("charter_subcategory") or "").strip()
        stored_meta_b3[bid] = (sub, str(btitle or ""))

    all_have_keys = bool(slots_b3) and all("kind" in s and "title" in s for s in slots_b3)
    linked_titled_matches = [
        s
        for s in slots_b3
        if s.get("structure_id") in stored_meta_b3
        and stored_meta_b3[s["structure_id"]][1]
        and s.get("title") == stored_meta_b3[s["structure_id"]][1]
    ]
    kind_title_exact = all(
        s.get("kind")
        == (
            stored_meta_b3[s["structure_id"]][0]
            if s.get("structure_id") in stored_meta_b3 and stored_meta_b3[s["structure_id"]][0]
            else str(s.get("name") or "")
        )
        and s.get("title")
        == (
            stored_meta_b3[s["structure_id"]][1]
            if s.get("structure_id") in stored_meta_b3
            else ""
        )
        for s in slots_b3
    )
    lpath = god.layout_path(b_sid)
    disk_buildings = (
        json.loads(open(lpath, "r", encoding="utf-8").read()).get("buildings", [])
        if os.path.exists(lpath)
        else []
    )
    disk_clean = bool(disk_buildings) and all(
        "kind" not in b and "title" not in b for b in disk_buildings
    )
    check(
        "B3: every returned slot has kind and title, linked titled slots carry their title, and cached layout json has neither key",
        all_have_keys and len(linked_titled_matches) >= 1 and kind_title_exact and disk_clean,
        f"all_have_keys={all_have_keys} linked_titled={len(linked_titled_matches)} exact={kind_title_exact} disk_clean={disk_clean}",
    )

    # B4. world_settlement still returns its payload when ensure_keepers_and_titles raises
    print("\nB4. world_settlement resilience when ensure_keepers_and_titles raises")
    orig_ekat = god.ensure_keepers_and_titles

    def _raise_ekat(*_args, **_kwargs):
        raise RuntimeError("simulated ensure_keepers_and_titles failure")

    god.ensure_keepers_and_titles = _raise_ekat
    try:
        payload_b4 = world_api.world_settlement(b_sid)
        b4_err = None
    except Exception as exc:
        payload_b4 = None
        b4_err = exc
    finally:
        god.ensure_keepers_and_titles = orig_ekat
    check(
        "B4: world_settlement still returns its payload when ensure_keepers_and_titles raises",
        isinstance(payload_b4, dict)
        and (payload_b4.get("settlement") or {}).get("id") == b_sid
        and isinstance((payload_b4.get("layout") or {}).get("buildings"), list)
        and len(payload_b4["layout"]["buildings"]) > 0,
        f"err={b4_err}",
    )

    # RV1–RV5. ONE STORE (review 2026-11-10): venue sign_name is the street title
    print("\nRV1–RV5. ONE STORE venue sign_name parity with shop_names titles")

    def _collect_sign_structs(town_id):
        found = []
        for bid, _bname, raw_blob in _rows(
            conn,
            "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' "
            "RETURN b.id, b.name, b.blob ORDER BY b.id",
            {"sid": town_id},
        ):
            try:
                bdict = json.loads(raw_blob) if raw_blob else {}
            except Exception:
                bdict = {}
            if not isinstance(bdict, dict):
                bdict = {}
            sname = str(bdict.get("sign_name") or "").strip()
            if sname:
                found.append((bid, sname, bdict, raw_blob or ""))
        return found

    rv_town_id = sid
    rv_sign_structs = _collect_sign_structs(rv_town_id)
    if not rv_sign_structs:
        for (cand_sid,) in _rows(
            conn,
            "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
            "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' "
            "AND NOT s.id STARTS WITH 'loc_shop_probe_' "
            "RETURN DISTINCT s.id ORDER BY s.id",
        ):
            cand_found = _collect_sign_structs(cand_sid)
            if cand_found:
                rv_town_id = cand_sid
                rv_sign_structs = cand_found
                break

    if not rv_sign_structs:
        for (cand_sid,) in _rows(
            conn,
            "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
            "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' "
            "AND NOT s.id STARTS WITH 'loc_shop_probe_' "
            "RETURN DISTINCT s.id ORDER BY s.id",
        ):
            for bid, raw_blob in _rows(
                conn,
                "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
                "WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id",
                {"sid": cand_sid},
            ):
                try:
                    bdict = json.loads(raw_blob) if raw_blob else {}
                except Exception:
                    bdict = {}
                sub = str((bdict or {}).get("charter_subcategory") or "").strip()
                if venues.kind_for_subcategory(sub) is not None:
                    venues.venue_of(conn, bid)
            cand_found = _collect_sign_structs(cand_sid)
            if cand_found:
                rv_town_id = cand_sid
                rv_sign_structs = cand_found
                break

    # RV1: for every Structure in the town whose blob has a non-empty sign_name,
    # title_for(conn, sid) equals that sign_name.
    rv1_mismatches = []
    for bid, sname, _bdict, _raw in rv_sign_structs:
        got_t = shop_names.title_for(conn, bid)
        if got_t != sname:
            rv1_mismatches.append((bid, sname, got_t))
    check(
        "RV1: every Structure in the town with a non-empty blob.sign_name has title_for == sign_name",
        len(rv_sign_structs) >= 1 and not rv1_mismatches,
        f"town={rv_town_id} count={len(rv_sign_structs)} mismatches={rv1_mismatches[:3]}",
    )

    # RV2: clear stored titles of the sign houses to '', run ensure_titles, and verify
    # each stored title (title_of) equals its sign_name and equals venues.venue_of's sign_name.
    for bid, _sname, _bdict, _raw in rv_sign_structs:
        conn.execute(
            "MATCH (l:LocationNode {id: $id}) SET l.title = ''",
            {"id": bid},
        )
    shop_names.ensure_titles(conn, rv_town_id)
    rv2_mismatches = []
    for bid, sname, _bdict, _raw in rv_sign_structs:
        stored_t = shop_names.title_of(conn, bid)
        v_prof = venues.venue_of(conn, bid)
        v_sign = (v_prof or {}).get("sign_name") if isinstance(v_prof, dict) else None
        if stored_t != sname or stored_t != v_sign:
            rv2_mismatches.append((bid, stored_t, sname, v_sign))
    check(
        "RV2: after clearing sign house titles and calling ensure_titles, title_of equals sign_name and venues.venue_of sign_name",
        len(rv_sign_structs) >= 1 and not rv2_mismatches,
        f"count={len(rv_sign_structs)} mismatches={rv2_mismatches[:3]}",
    )

    # RV3: a tavern or inn Structure whose blob has venue_kind but NO sign_name key:
    # title_for equals venues.sign_name(structure_id).
    rv3_bid = rv_sign_structs[0][0]
    rv3_orig_row = _one(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN l.blob",
        {"id": rv3_bid},
    )
    rv3_orig_raw = rv3_orig_row[0] if rv3_orig_row else ""
    rv3_blob = json.loads(rv3_orig_raw) if rv3_orig_raw else {}
    rv3_blob.pop("sign_name", None)
    try:
        conn.execute(
            "MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
            {"id": rv3_bid, "b": json.dumps(rv3_blob)},
        )
        got_rv3 = shop_names.title_for(conn, rv3_bid)
        expected_rv3 = venues.sign_name(rv3_bid)
    finally:
        conn.execute(
            "MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
            {"id": rv3_bid, "b": rv3_orig_raw or ""},
        )
    check(
        "RV3: tavern/inn with venue_kind and no sign_name key gets title_for == venues.sign_name(structure_id)",
        bool(rv3_blob.get("venue_kind"))
        and "sign_name" not in rv3_blob
        and got_rv3 == expected_rv3,
        f"bid={rv3_bid} got={got_rv3!r} expected={expected_rv3!r}",
    )

    # RV4: a sign house venues does NOT know (subcategory "Brothel") gets a non-empty
    # title beginning with "The ".
    brothel_unknown = venues.kind_for_subcategory("Brothel") is None
    existing_brothel_id = None
    for bid, raw_blob in _rows(
        conn,
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id",
        {"sid": rv_town_id},
    ):
        try:
            bdict = json.loads(raw_blob) if raw_blob else {}
        except Exception:
            bdict = {}
        if str((bdict or {}).get("charter_subcategory") or "").strip() == "Brothel":
            existing_brothel_id = bid
            break

    if existing_brothel_id:
        got_rv4 = shop_names.title_for(conn, existing_brothel_id)
    else:
        rv4_bid = rv3_bid
        rv4_orig_row = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) RETURN l.blob",
            {"id": rv4_bid},
        )
        rv4_orig_raw = rv4_orig_row[0] if rv4_orig_row else ""
        rv4_blob = json.loads(rv4_orig_raw) if rv4_orig_raw else {}
        rv4_blob["charter_subcategory"] = "Brothel"
        rv4_blob.pop("sign_name", None)
        rv4_blob.pop("venue_kind", None)
        try:
            conn.execute(
                "MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                {"id": rv4_bid, "b": json.dumps(rv4_blob)},
            )
            got_rv4 = shop_names.title_for(conn, rv4_bid)
        finally:
            conn.execute(
                "MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                {"id": rv4_bid, "b": rv4_orig_raw or ""},
            )
    check(
        "RV4: sign house unknown to venues (Brothel) gets a non-empty title beginning with 'The '",
        brothel_unknown and bool(got_rv4) and got_rv4.startswith("The "),
        f"brothel_unknown={brothel_unknown} got={got_rv4!r}",
    )

    # RV5: no two working structures of the town share a title EXCEPT where two venues
    # carry the same venue sign.
    rv5_working = []
    for bid, bname, raw_blob, btitle in _rows(
        conn,
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' "
        "RETURN b.id, b.name, b.blob, coalesce(b.title, '') ORDER BY b.id",
        {"sid": rv_town_id},
    ):
        try:
            bdict = json.loads(raw_blob) if raw_blob else {}
        except Exception:
            bdict = {}
        cat = str((bdict or {}).get("charter_category") or "").strip()
        sub = str((bdict or {}).get("charter_subcategory") or "").strip()
        if not sub or not cat or cat == "Residential":
            continue
        if sub in shop_names.CIVIC_HOLY_KINDS or str(bname or "").strip() in shop_names.CIVIC_HOLY_KINDS:
            continue
        t = str(btitle or "").strip()
        if t:
            rv5_working.append((bid, t))

    same_venue_sign_pairs = []
    bad_shared_pairs = []
    for i in range(len(rv5_working)):
        bid_a, t_a = rv5_working[i]
        for j in range(i + 1, len(rv5_working)):
            bid_b, t_b = rv5_working[j]
            if t_a != t_b:
                continue
            va = venues.venue_of(conn, bid_a)
            vb = venues.venue_of(conn, bid_b)
            sa = (va or {}).get("sign_name") if isinstance(va, dict) else None
            sb = (vb or {}).get("sign_name") if isinstance(vb, dict) else None
            if sa and sb and sa == sb == t_a:
                same_venue_sign_pairs.append((bid_a, bid_b, t_a))
            else:
                bad_shared_pairs.append((bid_a, bid_b, t_a))
    check(
        "RV5: no two working structures of the town share a title except venues carrying the same venue sign",
        len(rv5_working) >= 1 and not bad_shared_pairs,
        f"same_venue_sign_pairs={len(same_venue_sign_pairs)} bad_shared_pairs={bad_shared_pairs}",
    )


def main():
    print("=== shop_names probe ===")
    db_dir = world_paths.db_file()
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        run_probe(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
