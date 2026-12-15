"""
Capital-chain probe: a lord who holds a Kingdom AND a Duchy AND a County.

`player_api._capital_chain` and `_home_fort_of` used to take the FIRST
HOLDS_TITLE row (no ORDER BY). A Duke's or King's first row is his duchy or
kingdom, whose capital holds no county and no fort, so such a lord had no
county, no home fort (player_circle("court") could not filter to his own
castle) and no neighbours. Both now walk the lord's capitals lowest tier
first (County, Duchy, Kingdom), then title id, via `_capital_rows`.

Staged here: title rows inserted KINGDOM FIRST, then Duchy, then County. The
county's chain / home fort must come back; a single-County lord must be
unchanged; a duke with no county title keeps the old (countyless) chain.

    powershell -ExecutionPolicy Bypass -File backend/db/run_probe.ps1 capital_chain_probe.py -World <id>
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db import probe_fixtures  # noqa: E402

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import player_api as pa  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if not cond and detail else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def hold(pid, tid):
    rows("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
         "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": tid})


def make_title(tid, tier, cap_id):
    probe_fixtures.create_cypher(main.conn, "CREATE (t:TitleNode {id: $t, name: $n, tier: $tier, gold: 0})",
         {"t": tid, "n": f"Probe {tier}", "tier": tier})
    rows("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) "
         "CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": tid, "l": cap_id})


def drop_holds(pid):
    for (tid,) in rows("MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                       "RETURN t.id", {"c": pid}):
        rows("MATCH (c:Character {id: $c})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
             "DELETE r", {"c": pid, "t": tid})


def run():
    print(f"world copy: {os.environ['SOVEREIGN_WORLD_DIR']}")
    player, _ = main.fetch_characters(main.conn)
    pid = player["id"]

    # --- the world's own baseline: the player's real county and keep -------
    base_chain = pa._capital_chain(pid)
    county = pa._county_of_chain(base_chain)
    base_fort = (pa._home_fort_of(pid) or {}).get("id")
    check("baseline: the player's own chain holds a county and a keep",
          bool(county) and bool(base_fort), f"county={county} fort={base_fort}")
    if not (county and base_fort):
        print(f"{len(PASSED)} passed, {len(FAILED)} failed")
        return 1
    base_ids = [l["id"] for l in base_chain]

    duchy = rows("MATCH (l:LocationNode) WHERE l.type = 'Duchy' "
                 "RETURN l.id ORDER BY l.id")
    kingdom = rows("MATCH (l:LocationNode) WHERE l.type = 'Kingdom' "
                   "RETURN l.id ORDER BY l.id")
    check("the world has a Duchy and a Kingdom to stage with",
          bool(duchy) and bool(kingdom))
    if not (duchy and kingdom):
        print(f"{len(PASSED)} passed, {len(FAILED)} failed")
        return 1
    duchy, kingdom = duchy[0][0], kingdom[0][0]
    # The premise: the chain UP from a duchy's / kingdom's capital holds no
    # County, and the capital itself holds no Fortification.
    def _up(lid):
        r = rows("MATCH (l:LocationNode {id: $d}) RETURN l.id, l.name, "
                 "l.type, l.x, l.y", {"d": lid})[0]
        return pa._chain_from(tuple(r))

    check("premise: a duchy's / kingdom's capital chain holds no county and no keep",
          pa._county_of_chain(_up(duchy)) is None
          and pa._county_of_chain(_up(kingdom)) is None
          and not rows("MATCH (l:LocationNode)-[:CONTAINS]->(f:LocationNode) "
                       "WHERE l.id IN [$d, $k] AND f.type = 'Fortification' "
                       "RETURN f.id", {"d": duchy, "k": kingdom}))

    # --- stage: Kingdom FIRST, then Duchy, then County ----------------------
    drop_holds(pid)
    make_title("probe_t_king", "King", kingdom)
    make_title("probe_t_duke", "Duke", duchy)
    make_title("probe_t_count", "Count", county)
    hold(pid, "probe_t_king")
    hold(pid, "probe_t_duke")
    hold(pid, "probe_t_count")
    first = rows("MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                 "RETURN t.id", {"c": pid})[0][0]
    print(f"first HOLDS_TITLE row returned: {first}")

    chain = pa._capital_chain(pid)
    check("King+Duke+Count lord: _capital_chain finds the COUNTY's chain",
          pa._county_of_chain(chain) == county and [l["id"] for l in chain] == base_ids,
          str([l["id"] for l in chain]))
    fort = (pa._home_fort_of(pid) or {}).get("id")
    check("King+Duke+Count lord: _home_fort_of finds the county's keep",
          fort == base_fort, str(fort))
    check("the capitals come lowest tier first, then title id",
          [r[0] for r in pa._capital_rows(pid)] == [county, duchy, kingdom],
          str([r[0] for r in pa._capital_rows(pid)]))

    # the other readers of the same helper
    realm = pa.player_realms()["realms"]
    check("the neighbour-county reader works from the county capital",
          any(r["relation"] == "mine" and r["tier"] == "Count" for r in realm))

    # --- Duke + King, NO county title: the countyless lord is unchanged -----
    drop_holds(pid)
    hold(pid, "probe_t_king")
    hold(pid, "probe_t_duke")
    chain = pa._capital_chain(pid)
    check("a King+Duke lord with no county title: duchy chain, no county, no fort, no crash",
          bool(chain) and chain[0]["id"] == duchy
          and pa._county_of_chain(chain) is None and pa._home_fort_of(pid) is None,
          str([l["id"] for l in chain]))

    # --- a single-County lord is unchanged ----------------------------------
    drop_holds(pid)
    hold(pid, "probe_t_count")
    check("single-County lord: chain unchanged",
          [l["id"] for l in pa._capital_chain(pid)] == base_ids)
    check("single-County lord: home fort unchanged",
          (pa._home_fort_of(pid) or {}).get("id") == base_fort)

    # --- a landless soul ----------------------------------------------------
    drop_holds(pid)
    check("a landless soul: no chain, no keep",
          pa._capital_chain(pid) == [] and pa._home_fort_of(pid) is None)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED: " + f)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(run())
