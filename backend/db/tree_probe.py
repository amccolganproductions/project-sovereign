"""
Family-tree endpoint probe (PHASE 2 E1) — /api/character/{cid}/tree.

The tree is a FOG-OF-WAR document, and that is the whole of what this pins:

  * the lord's own tree shows his blood by name, and nobody else's household;
  * a courtier he has never met, and whose kin he has never learned, is VEILED
    — not a shaped tree, an empty one;
  * once he has met the man AND learned that he has kin, the tree opens — but
    each relative still has to be someone the lord knows OF. The wife he has
    never met and cannot name is OMITTED, and appears the moment he learns
    her name;
  * a relative hanging off an OMITTED card goes with it (an unknown mother
    takes her own mother off the page with her — the chain breaks on purpose);
  * a noble he has merely met opens the HOUSE SHAPE and no more: one hop, no
    in-laws, no grandchildren, and no names.

Every fixture soul is minted here, so the probe does not depend on what the
master world happens to contain — only the player's own kin are read live.

    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 tree_probe.py -World <id>
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import player_api  # noqa: E402
from db import acquaintance  # noqa: E402
from db import familiarity  # noqa: E402
from db import name_knowledge  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def mint(cid, name, gender, year, roles=None, noble=False):
    """A bare soul through the ONE placeholder writer (a hand-rolled CREATE
    guessed a column's type wrong and died at the first mint), then promoted
    to a named, non-placeholder soul so the readers treat it as real."""
    from db.placeholder_generator import insert_placeholder_char
    insert_placeholder_char(main.conn, cid, name, datetime.date(year, 6, 1),
                            gender, is_noble=noble, roles=roles or ["Guard"])
    main.conn.execute(
        "MATCH (c:Character {id: $id}) SET c.is_placeholder = false, "
        "c.visible_traits = ['Diligent']", {"id": cid})


def rel(table, a, b):
    main.conn.execute(
        f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
        f"CREATE (a)-[:{table}]->(b)", {"a": a, "b": b})


def parent_of(parent, child):
    """Both conventions, because the graph carries both and readers split."""
    rel("IS_PARENT_OF", parent, child)
    rel("IS_CHILD_OF", child, parent)


def ids_of(payload):
    return {n["id"] for n in payload.get("nodes") or []}


def node_of(payload, cid):
    return next((n for n in (payload.get("nodes") or []) if n["id"] == cid),
                None)


def via_sound(payload):
    """Every card hangs off the root or off another card ON THE PAGE."""
    root_id = (payload.get("root") or {}).get("id")
    seen = {root_id}
    for n in payload.get("nodes") or []:
        if n.get("via") not in seen:
            return False, n
        seen.add(n["id"])
    return True, None


def run():
    print(f"world copy: {os.environ['SOVEREIGN_WORLD_DIR']}")
    player, _ = main.fetch_characters(main.conn)
    pid = player["id"]
    trees = []
    # KNOWS_FACT / KNOWS_NAME are lazy tables — a world copy that predates
    # them would fail every stage below for the wrong reason.
    for mod in (familiarity, name_knowledge):
        try:
            mod.ensure_schema(main.conn)
        except Exception as ex:
            print(f"  ({mod.__name__}.ensure_schema skipped: {ex})")

    # ------------------------------------------------------------------
    # Fixture A — a plain courtier's household. Nothing noble, nothing
    # titled, no council seat: the lord's only way in is knowledge.
    # ------------------------------------------------------------------
    mint("tr_lord", "Osgar the Probe", "Male", 1030)
    mint("tr_wife", "Wulfrun the Probe", "Female", 1034)
    mint("tr_son", "Leofric the Probe", "Male", 1052)
    mint("tr_father", "Beorn the Probe", "Male", 1005)
    mint("tr_gran", "Aelfric the Probe", "Male", 980)
    mint("tr_mother", "Eadgifu the Probe", "Female", 1008)
    mint("tr_grandma", "Sunngifu the Probe", "Female", 985)
    rel("MARRIED_TO", "tr_lord", "tr_wife")
    parent_of("tr_father", "tr_lord")
    parent_of("tr_mother", "tr_lord")
    parent_of("tr_gran", "tr_father")
    parent_of("tr_grandma", "tr_mother")
    parent_of("tr_lord", "tr_son")

    # ------------------------------------------------------------------
    # Fixture B — a noble house. Met, so tier 1; never learned, so only
    # its shape may show.
    # ------------------------------------------------------------------
    mint("tr_earl", "Godwin the Probe", "Male", 1020, roles=["Noble"],
         noble=True)
    mint("tr_countess", "Emma the Probe", "Female", 1025, roles=["Noble"],
         noble=True)
    mint("tr_earlfather", "Harold the Probe", "Male", 995, roles=["Noble"],
         noble=True)
    mint("tr_earlgran", "Cnut the Probe", "Male", 970, roles=["Noble"],
         noble=True)
    mint("tr_brother", "Tostig the Probe", "Male", 1022, roles=["Noble"],
         noble=True)
    mint("tr_heir", "Edmund the Probe", "Male", 1045, roles=["Noble"],
         noble=True)
    mint("tr_heirwife", "Gytha the Probe", "Female", 1047, roles=["Noble"],
         noble=True)
    mint("tr_babe", "Wulfstan the Probe", "Male", 1064, roles=["Noble"],
         noble=True)
    rel("MARRIED_TO", "tr_earl", "tr_countess")
    parent_of("tr_earlgran", "tr_earlfather")
    parent_of("tr_earlfather", "tr_earl")
    parent_of("tr_earlfather", "tr_brother")
    parent_of("tr_earl", "tr_heir")
    rel("MARRIED_TO", "tr_heir", "tr_heirwife")
    parent_of("tr_heir", "tr_babe")

    # ------------------------------------------------------------------
    # Fixture C — the LORD'S OWN womb (2026-09-29, the twin label). The user:
    # "unless they are MY twin or triplet, they should just be brother or
    # sister." Two of his sisters were born together but not with him; two
    # more souls were born WITH him (he is one of triplets); one brother is
    # simply older. Only the two born with him may wear "twin".
    # ------------------------------------------------------------------
    lord_dob = rows("MATCH (c:Character {id: $id}) RETURN c.dob",
                    {"id": pid})[0][0]
    pair_dob = datetime.date(1043, 3, 3)      # a birth that is NOT the lord's
    mint("tr_cpar", "Cwen the Probe", "Female", 1015)
    mint("tr_ctwin", "Aelfgar the Probe", "Male", 1040)
    mint("tr_ctrip", "Aelfgyth the Probe", "Female", 1040)
    mint("tr_csis1", "Hild the Probe", "Female", 1043)
    mint("tr_csis2", "Hilda the Probe", "Female", 1043)
    mint("tr_cbro", "Oswin the Probe", "Male", 1038)
    for cid, dob in (("tr_ctwin", lord_dob), ("tr_ctrip", lord_dob),
                     ("tr_csis1", pair_dob), ("tr_csis2", pair_dob)):
        main.conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                          {"id": cid, "d": dob})
    for kid in ("tr_ctwin", "tr_ctrip", "tr_csis1", "tr_csis2", "tr_cbro"):
        parent_of("tr_cpar", kid)
    parent_of("tr_cpar", pid)

    fixture_ids = {"tr_lord", "tr_wife", "tr_son", "tr_father", "tr_gran",
                   "tr_mother", "tr_grandma", "tr_earl", "tr_countess",
                   "tr_earlfather", "tr_earlgran", "tr_brother", "tr_heir",
                   "tr_heirwife", "tr_babe"}

    # ==================================================================
    # (a) the lord's own tree
    # ==================================================================
    mine = player_api.character_tree(pid)
    trees.append(("player", mine))
    check("(a) the lord's own tree is not veiled", mine["veiled"] is False)
    check("(a) the root card is the lord himself",
          (mine["root"] or {}).get("id") == pid and mine["root"]["named"])

    fam = player_api._family_of(pid)
    want = []
    for bucket in ("Parent", "Spouse", "Child", "Sibling"):
        want += [c for c, _n in fam.get(bucket, [])]
    got = ids_of(mine)
    missing = [c for c in want if c not in got]
    check(f"(a) every soul on the family map is on the tree "
          f"(kin={len(want)}, missing={len(missing)})", not missing)
    unnamed = [n["id"] for n in mine["nodes"]
               if n["id"] in set(want) and not n["named"]]
    check("(a) the lord's own blood is named, never shaped", not unnamed)
    check("(a) a courtier's household is NOT on the lord's tree",
          not (got & fixture_ids))
    rels_seen = {n["rel"] for n in mine["nodes"]}
    check(f"(a) the payload carries generations, not one flat row "
          f"(rels={sorted(rels_seen)})", bool(rels_seen))

    # (a2) THE TWIN FLAG AND LITTER: `twin` = born on the same day as another
    # of the womb (two sisters born together are twins of EACH OTHER — the
    # chart says so, and says WHOSE twin from the dobs); `litter` = the size of
    # the birth, so three say "triplet".
    nd = {c: node_of(mine, c) for c in
          ("tr_ctwin", "tr_ctrip", "tr_csis1", "tr_csis2", "tr_cbro")}
    check("(a2) every fixture-C sibling is on the lord's tree",
          all(nd.values()))
    born_with = [n for n in mine["nodes"]
                 if n["rel"] == "sibling" and n["dob"] == mine["root"]["dob"]]
    check("(a2) the souls born WITH the lord are twins, and their litter is "
          "the lord plus every one of them "
          f"(got={[(n['id'], n['twin'], n['litter']) for n in born_with]})",
          {"tr_ctwin", "tr_ctrip"} <= {n["id"] for n in born_with}
          and all(n["twin"] and n["litter"] == len(born_with) + 1
                  for n in born_with))
    check("(a2) two sisters born together but NOT with the lord are still "
          "twins of each other: twin True, litter 2 (the chart names whose)",
          all(nd[c]["twin"] is True and nd[c]["litter"] == 2
              for c in ("tr_csis1", "tr_csis2")))
    check("(a2) a lone older brother is neither: twin False, litter 1",
          nd["tr_cbro"]["twin"] is False and nd["tr_cbro"]["litter"] == 1)
    circ = player_api.player_circle("family")
    crow = {r["id"]: r for r in circ["rows"]}
    check("(a2) /circle/family agrees with the tree on twin and litter "
          f"(got={[(c, crow.get(c, {}).get('twin'), crow.get(c, {}).get('litter')) for c in nd]})",
          all(c in crow for c in nd)
          and all(crow[c]["twin"] == nd[c]["twin"]
                  and crow[c]["litter"] == nd[c]["litter"] for c in nd)
          and circ["you"]["twin"] is True)

    # ==================================================================
    # (b) an unmet courtier, no kin fact — VEILED
    # ==================================================================
    # Give tr_lord and tr_wife a dynasty so we can pin that debug=False masks
    # house on unnamed cards while debug=True reveals it.
    main.conn.execute(
        "MATCH (c:Character) WHERE c.id IN ['tr_lord', 'tr_wife'] "
        "SET c.dynasty = 'ProbeHouse'")
    veiled = player_api.character_tree("tr_lord")
    trees.append(("veiled", veiled))
    check("(b) the unmet courtier's tree is veiled",
          veiled["veiled"] is True)
    check("(b) a veiled tree carries no cards at all",
          veiled["nodes"] == [])
    check("(b) a veiled tree still names its root card",
          (veiled["root"] or {}).get("id") == "tr_lord")
    check("(b) a veiled root masks house and dob",
          (veiled["root"] or {}).get("named") is False
          and (veiled["root"] or {}).get("house") is None
          and (veiled["root"] or {}).get("dob") is None)

    # (b-debug) debug=True lifts the veil and fog of war completely, revealing
    # 2-hop kin, true names, houses and unions while preserving debug_only tags.
    veiled_dbg = player_api.character_tree("tr_lord", debug=True)
    dbg_ids = ids_of(veiled_dbg)
    want_dbg = {"tr_wife", "tr_son", "tr_father", "tr_gran", "tr_mother", "tr_grandma"}
    check("(b-debug) debug lifts veiled on an unmet commoner",
          veiled_dbg["veiled"] is False)
    check(f"(b-debug) debug reveals full 2-hop kin (got={sorted(dbg_ids)})",
          want_dbg <= dbg_ids)
    check("(b-debug) debug unmasks root name, house and dob",
          (veiled_dbg["root"] or {}).get("named") is True
          and (veiled_dbg["root"] or {}).get("name") == "Osgar the Probe"
          and (veiled_dbg["root"] or {}).get("house") == "ProbeHouse"
          and (veiled_dbg["root"] or {}).get("dob") == "1030-06-01")
    check("(b-debug) debug unmasks every kin card name and house, tagging debug_only",
          all(n["named"] is True and n.get("debug_only") is True
              for n in veiled_dbg["nodes"])
          and (node_of(veiled_dbg, "tr_wife") or {}).get("name") == "Wulfrun the Probe"
          and (node_of(veiled_dbg, "tr_wife") or {}).get("house") == "ProbeHouse"
          and (node_of(veiled_dbg, "tr_mother") or {}).get("name") == "Eadgifu the Probe"
          and (node_of(veiled_dbg, "tr_grandma") or {}).get("name") == "Sunngifu the Probe")
    check("(b-debug) debug populates unions on a veiled commoner",
          any({u["a"], u["b"]} == {"tr_lord", "tr_wife"}
              for u in veiled_dbg.get("unions") or []))
    ok_vdbg, bad_vdbg = via_sound(veiled_dbg)
    check(f"(b-debug) via chain is sound under debug (bad={bad_vdbg})", ok_vdbg)

    # ==================================================================
    # (c) met + the kin fact learned — the tree opens, one soul at a time
    # ==================================================================
    acquaintance.ensure_has_met(main.conn, pid, "tr_lord")
    learned = familiarity.ensure_fact(main.conn, pid, "tr_lord", "kin",
                                      via="said", minute=0)
    check("(c) stage: the lord learns that Osgar has kin",
          learned and "kin" in familiarity.learned_facts(
              main.conn, pid, "tr_lord"))
    # He knows the son by sight and the father by name. The wife, the
    # mother and both grandmothers are strangers to him.
    acquaintance.ensure_has_met(main.conn, pid, "tr_son")
    name_knowledge.ensure_knows_name(main.conn, pid, "tr_father", "probe", 0)
    name_knowledge.ensure_knows_name(main.conn, pid, "tr_gran", "probe", 0)
    # The grandmother is known — but her daughter, the lord's way to her, is
    # not. She must fall off the page with the card she hangs on.
    name_knowledge.ensure_knows_name(main.conn, pid, "tr_grandma", "probe", 0)

    opened = player_api.character_tree("tr_lord")
    trees.append(("opened", opened))
    got = ids_of(opened)
    check("(c) the tree is no longer veiled", opened["veiled"] is False)
    check(f"(c) the kin he knows of are on it (got={sorted(got)})",
          {"tr_father", "tr_son"} <= got)
    check("(c) the wife he has never met and cannot name is OMITTED",
          "tr_wife" not in got)
    gran = node_of(opened, "tr_gran")
    check("(c) the grandfather behind a KNOWN father hangs off that father",
          bool(gran) and gran["rel"] == "grandparent"
          and gran["via"] == "tr_father")
    check("(c) an unknown mother is omitted",
          "tr_mother" not in got)
    check("(c) her own mother goes with her — the chain breaks on purpose",
          "tr_grandma" not in got)
    son = node_of(opened, "tr_son")
    check("(c) a met-but-unnamed son shows as a shape, not a name",
          bool(son) and son["named"] is False
          and son["name"] != "Leofric the Probe")
    father = node_of(opened, "tr_father")
    check("(c) a named father shows his true name",
          bool(father) and father["named"] is True
          and father["name"] == "Beorn the Probe")
    check("(c) the son hangs off the root and carries a rel",
          bool(son) and son["via"] == "tr_lord" and son["rel"] == "child")

    # ...and the wife appears the moment he can put a name to her.
    name_knowledge.ensure_knows_name(main.conn, pid, "tr_wife", "probe", 0)
    after = player_api.character_tree("tr_lord")
    trees.append(("after-name", after))
    wife = node_of(after, "tr_wife")
    check("(c) once named, the wife is on the tree",
          bool(wife) and wife["named"] is True
          and wife["name"] == "Wulfrun the Probe")
    check("(c) she is the root's spouse, hung off the root",
          bool(wife) and wife["rel"] == "spouse" and wife["via"] == "tr_lord")

    # ==================================================================
    # (d) a noble merely MET — the house shape, one hop, no names
    # ==================================================================
    acquaintance.ensure_has_met(main.conn, pid, "tr_earl")
    for kid in ("tr_countess", "tr_earlfather", "tr_earlgran", "tr_brother",
                "tr_heir", "tr_heirwife", "tr_babe"):
        acquaintance.ensure_has_met(main.conn, pid, kid)
    tier = player_api._tier_of(pid, "tr_earl",
                               player_api._family_ids(fam))
    check(f"(d) stage: the earl is an acquaintance (tier={tier})", tier >= 1)

    shape = player_api.character_tree("tr_earl")
    trees.append(("shape", shape))
    got = ids_of(shape)
    check("(d) a met public figure's tree is not veiled",
          shape["veiled"] is False)
    check(f"(d) the one-hop house is shown (got={sorted(got)})",
          {"tr_countess", "tr_earlfather", "tr_brother", "tr_heir"} <= got)
    check("(d) no grandchildren on a shape-only tree",
          "tr_babe" not in got
          and not any(n["rel"] == "grandchild" for n in shape["nodes"]))
    check("(d) no in-laws on a shape-only tree",
          "tr_heirwife" not in got
          and not any(n["rel"] in ("child_spouse", "sibling_spouse")
                      for n in shape["nodes"]))
    check("(d) no second generation upward either — the earl's own "
          "grandfather is known of and still off the page",
          "tr_earlgran" not in got
          and not any(n["rel"] == "grandparent" for n in shape["nodes"]))
    shaped = [n for n in shape["nodes"] if n["named"]]
    check(f"(d) the house shows its SHAPE, never its names "
          f"(named={[n['id'] for n in shaped]})", not shaped)
    check("(d) every shape card still carries a rel and a via",
          all(n.get("rel") and n.get("via") for n in shape["nodes"]))

    # (d-debug) debug=True lifts shape_only too: 2-hop kin + true names/houses.
    main.conn.execute(
        "MATCH (c:Character {id: 'tr_earlgran'}) SET c.dynasty = 'EarlHouse'")
    shape_dbg = player_api.character_tree("tr_earl", debug=True)
    sdbg_ids = ids_of(shape_dbg)
    check(f"(d-debug) debug lifts shape_only to include 2-hop kin (got={sorted(sdbg_ids)})",
          shape_dbg["veiled"] is False
          and {"tr_countess", "tr_earlfather", "tr_earlgran", "tr_brother",
               "tr_heir", "tr_heirwife", "tr_babe"} <= sdbg_ids)
    check("(d-debug) debug unmasks every noble kin name and house",
          all(n["named"] is True for n in shape_dbg["nodes"])
          and (node_of(shape_dbg, "tr_earlgran") or {}).get("name") == "Cnut the Probe"
          and (node_of(shape_dbg, "tr_earlgran") or {}).get("house") == "EarlHouse"
          and all((node_of(shape_dbg, k) or {}).get("debug_only") is True
                  for k in ("tr_earlgran", "tr_heirwife", "tr_babe")))
    ok_sdbg, bad_sdbg = via_sound(shape_dbg)
    check(f"(d-debug) via chain is sound under debug (bad={bad_sdbg})", ok_sdbg)

    # ==================================================================
    # (e) the via chain is sound on every tree drawn above
    # ==================================================================
    bad = []
    for label, payload in trees:
        ok, offender = via_sound(payload)
        if not ok:
            bad.append((label, offender))
    check(f"(e) every card's via is the root or another card on the page "
          f"(trees={len(trees)}, bad={bad[:1]})", not bad)

    # `placeholder` joined the card in "An empty chart is not fog" (d88740b):
    # a soul the world has not written yet is a FACT about the world, sent
    # always and not only under debug, so the chart can mark the unwritten kin
    # instead of drawing an empty panel. The exact-set match below is the
    # payload-drift guard doing its job — it caught a deliberate addition, so
    # the contract moves to meet it.
    # `litter` (2026-09-29): the size of the birth a card shares, so the chart
    # can say "triplet" where the boolean `twin` only says "twin".
    contract = {"id", "name", "named", "gender", "dob", "died", "age",
                "deceased", "is_noble", "house", "twin", "litter", "rel",
                "via", "parents", "placeholder"}
    stray = []
    for _label, payload in trees:
        for n in payload.get("nodes") or []:
            if set(n) != contract:
                stray.append((n["id"], sorted(set(n) ^ contract)))
    check(f"(e) every card carries exactly the payload contract "
          f"(stray={stray[:1]})", not stray)
    # The root is built by the same `_card`, so it gained `placeholder` too.
    root_contract = {"id", "name", "named", "gender", "dob", "died", "age",
                     "deceased", "is_noble", "house", "parents", "placeholder"}
    bad_roots = [label for label, payload in trees
                 if set(payload.get("root") or {}) != root_contract]
    check(f"(e) every root card carries exactly the root contract "
          f"(bad={bad_roots})", not bad_roots)

    player_shown = {mine["root"]["id"]} | ids_of(mine)
    unions_ok = (
        all(isinstance(payload.get("unions"), list) for _label, payload in trees)
        and all(u.get("a") in player_shown and u.get("b") in player_shown
                for u in mine.get("unions", []))
    )
    check("(e) unions is a list on every payload and references shown ids", unions_ok)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print("  FAILED: " + f)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(run())
