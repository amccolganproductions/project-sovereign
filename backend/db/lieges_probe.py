"""
lieges_probe.py - whose man is he? db/lieges.py derives a liege from the title
chain; the stamped 'Liege' role is a legacy marker, never read for it.
Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe lieges_probe

  A  the player's liege is the living holder of the title above his top title
  B  the batch lieges_of agrees with liege_of for every landed soul, and
     nobody is his own liege
  C  a soul holding a county AND the duchy above it answers to the duchy's liege
  D  the facade: the roles SENT start with 'Liege' for the derived liege only;
     a stale 'Liege' carrier who is not the liege has none (circle row and
     dossier); the liege's dossier stays 'close'
  E  the liege dies -> none; the title passes to another living soul -> he is
     the liege, wears the chip, and _ensure_liege_house_names follows him
  F  independent_since > 0 on the top title -> none; a top title with no de
     facto edge (a King) -> none
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import player_api  # noqa: E402
from db import lieges  # noqa: E402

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


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def run():
    conn = main.conn
    pid = lieges.player_id(conn)
    ptop = lieges.top_title(conn, pid)
    lt = lieges.liege_title_of(conn, pid)
    L = lieges.player_liege(conn)
    if not (pid and ptop and lt and L):
        print("SKIP: this world's player has no liege to derive "
              f"(pid={pid} top={ptop} liege_title={lt} liege={L})")
        return

    print("--- A: the player's liege")
    up = rows("MATCH (:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(u:TitleNode) "
              "RETURN u.id ORDER BY u.id", {"t": ptop})
    check("liege title is the title above his top title",
          bool(up) and up[0][0] == lt, f"{up} vs {lt}")
    holders = [r[0] for r in rows(
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
        "WHERE coalesce(h.is_dead, false) = false RETURN h.id ORDER BY h.id",
        {"t": lt})]
    check("the liege is that title's living holder", bool(holders) and L == holders[0],
          f"{L} vs {holders}")
    check("the player is not his own liege", L != pid)

    print("--- B: batch == single, nobody his own liege")
    landed = [r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
        "WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id ORDER BY c.id")]
    batch = lieges.lieges_of(conn)
    bad = [c for c in landed if batch.get(c) != lieges.liege_of(conn, c)]
    check(f"lieges_of == liege_of for all {len(landed)} landed souls", not bad, str(bad[:5]))
    check("nobody is his own liege", all(k != v for k, v in batch.items()))
    sub = lieges.lieges_of(conn, [pid, L])
    check("lieges_of(cids) restricts to those asked", set(sub) <= {pid, L}
          and sub.get(pid) == L, str(sub))

    print("--- C: a county AND the duchy above it")
    held_by_liege = rows("MATCH (:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                         "RETURN t.id ORDER BY t.id", {"c": L})
    rows("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
         "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": L, "t": ptop})
    lt_of_L = lieges.liege_title_of(conn, L)
    up_of_duchy = rows("MATCH (:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(u:TitleNode) "
                       "RETURN u.id ORDER BY u.id", {"t": lt})
    expect = up_of_duchy[0][0] if up_of_duchy else None
    check("holding the county too, he answers for the DUCHY (its liege title)",
          lt_of_L == expect, f"{lt_of_L} vs {expect}")
    check("and is never his own liege", lieges.liege_of(conn, L) != L)
    rows("MATCH (:Character {id: $c})-[r:HOLDS_TITLE]->(:TitleNode {id: $t}) DELETE r",
         {"c": L, "t": ptop})
    check("the player's liege is unchanged after the probe edit",
          lieges.player_liege(conn) == L)

    print("--- D: the facade")
    stale = rows("MATCH (c:Character) WHERE c.id <> $p AND c.id <> $l "
                 "AND coalesce(c.is_dead, false) = false RETURN c.id, c.name "
                 "ORDER BY c.id LIMIT 1", {"p": pid, "l": L})[0]
    S = stale[0]
    rows("MATCH (c:Character {id: $c}) SET c.roles = ['Noble', 'Liege']", {"c": S})
    rows("MATCH (c:Character {id: $c}) SET c.roles = ['Ruler', 'Duke', 'Liege']", {"c": L})
    fam = set()
    row_l = player_api._circle_row(pid, L, "Lord", fam, roles=['Ruler', 'Duke', 'Liege'])
    row_s = player_api._circle_row(pid, S, stale[1], fam, roles=['Noble', 'Liege'])
    check("circle row: the derived liege's roles start with Liege",
          row_l["roles"][:1] == ["Liege"] and row_l["roles"].count("Liege") == 1,
          str(row_l["roles"]))
    check("circle row: a stale Liege carrier has none", "Liege" not in row_s["roles"],
          str(row_s["roles"]))
    d_l = player_api.character_dossier(L)
    d_s = player_api.character_dossier(S)
    check("dossier: the derived liege's roles start with Liege",
          (d_l.get("roles") or [])[:1] == ["Liege"], str(d_l.get("roles")))
    check("dossier: a stale Liege carrier has none",
          "Liege" not in (d_s.get("roles") or []), str(d_s.get("roles")))
    hud = player_api.player_hud()
    check("HUD liege line names the derived liege",
          (hud.get("liege") or {}).get("id") == L, str(hud.get("liege")))

    print("--- E: death and succession")
    rows("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": L})
    check("the liege dies -> the player has no liege", lieges.liege_of(conn, pid) is None)
    check("the HUD shows no dead liege", player_api.player_hud().get("liege") is None)
    X = rows("MATCH (c:Character) WHERE c.id <> $p AND c.id <> $l AND c.id <> $s "
             "AND coalesce(c.is_dead, false) = false AND coalesce(c.is_noble, false) = true "
             "RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid, "l": L, "s": S})
    X = X[0][0] if X else None
    check("a living heir-candidate exists", X is not None)
    if X:
        rows("MATCH (:Character {id: $c})-[r:HOLDS_TITLE]->(:TitleNode {id: $t}) DELETE r",
             {"c": L, "t": lt})
        rows("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
             "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": X, "t": lt})
        check("the title passes -> the new holder is the liege",
              lieges.liege_of(conn, pid) == X)
        check("the HUD follows him", (player_api.player_hud().get("liege") or {}).get("id") == X)
        rows("MATCH (:Character {id: $p})-[r:KNOWS_NAME {via: 'liege-house'}]->"
             "(:Character {id: $x}) DELETE r", {"p": pid, "x": X})
        player_api._ensure_liege_house_names(pid)
        seeded = rows("MATCH (:Character {id: $p})-[:KNOWS_NAME]->(b:Character {id: $x}) "
                      "RETURN b.id", {"p": pid, "x": X})
        check("_ensure_liege_house_names follows the derived liege", bool(seeded))
        d_x = player_api.character_dossier(X)
        check("the heir's dossier wears Liege first",
              (d_x.get("roles") or [])[:1] == ["Liege"], str(d_x.get("roles")))

    print("--- G: the liege is no council office; only he holds the crown's station")
    check("COUNCIL_ROLES no longer holds 'Liege'", "Liege" not in player_api.COUNCIL_ROLES)
    from db import eyeshot, posture
    crown = lieges.player_liege(conn)
    others = [r[0] for r in rows(
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE t.tier IN ['Duke', 'King'] AND coalesce(h.is_dead, false) = false "
        "RETURN DISTINCT h.id ORDER BY h.id") if r[0] != crown][:3]
    ranks = eyeshot._station_ranks(conn, ([crown] if crown else []) + others)
    ruler = posture.STATION_RANK.get("ruler")
    check("the derived liege ranks as ruler",
          bool(crown) and ranks.get(crown) == ruler, str(ranks))
    check("another duke or king does NOT (a visitor may not take the throne)",
          bool(others) and all(ranks.get(o) != ruler for o in others), str(ranks))

    print("--- F: independence, and a crowned head")
    rows("MATCH (t:TitleNode {id: $t}) SET t.independent_since = 5", {"t": ptop})
    check("independent_since > 0 -> no liege", lieges.liege_of(conn, pid) is None)
    check("the HUD shows none", player_api.player_hud().get("liege") is None)
    rows("MATCH (t:TitleNode {id: $t}) SET t.independent_since = 0", {"t": ptop})
    check("restored -> a liege again", lieges.liege_of(conn, pid) is not None)
    rows("MATCH (:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r",
         {"t": ptop})
    check("a top title with no de facto edge (a King) -> no liege",
          lieges.liege_of(conn, pid) is None and lieges.liege_title_of(conn, pid) is None)


if __name__ == "__main__":
    print("=== lieges probe ===")
    run()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)
