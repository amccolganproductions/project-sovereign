"""
unmet_rival_probe.py - a rival the lord has never met is a NAME-LESS enemy (10-23).

The lord may hold an IS_RIVAL bond with a soul he has never met and whose name
he does not know (his wife's lover, an officer dismissed unseen). What he
PERCEIVES of her stays fogged: no regard bars, no location, no true name in the
dossier, the tree, his own page's rival entry or the calendar. The moment he
meets her and learns her name she reads like any other rival.

Pins:
  A. dossier while unmet   B. tree while unmet   C. the lord's own page
  D. calendar on her birthday   E. nothing minted acquaintance
  F. after meeting + name: dossier opens, bars "known", tree named.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe unmet_rival_probe
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import drama_engine, name_knowledge, physique, placeholder_generator  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def has_edge(table, a, b):
    return bool(rows(
        f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN count(r)",
        {"a": a, "b": b})[0][0])


def find_entry(node, soul, path="$"):
    """First dict holding {"id": soul, "kind": ...}; returns (path, dict)."""
    if isinstance(node, dict):
        if node.get("id") == soul and "kind" in node:
            return path, node
        for k, v in node.items():
            got = find_entry(v, soul, f"{path}.{k}")
            if got:
                return got
    elif isinstance(node, list):
        for i, v in enumerate(node):
            got = find_entry(v, soul, f"{path}[{i}]")
            if got:
                return got
    return None


def pick_soul(pid):
    q = (
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "AND coalesce(c.is_noble, false) = false AND c.dob IS NOT NULL "
        "AND c.id <> $pid "
        "AND (c.council_of IS NULL OR c.council_of <> $pid) "
        "AND NOT (c)-[:HOLDS_TITLE]->(:TitleNode) "
        "AND NOT (c)-[:MARRIED_TO]-(:Character {id: $pid}) "
        "AND NOT (c)-[:IS_PARENT_OF]->(:Character {id: $pid}) "
        "AND NOT (c)<-[:IS_PARENT_OF]-(:Character {id: $pid}) "
        "AND NOT (c)-[:IS_CHILD_OF]->(:Character {id: $pid}) "
        "AND NOT (c)<-[:IS_CHILD_OF]-(:Character {id: $pid}) "
        "AND NOT (c)-[:HAS_MET]-(:Character {id: $pid}) "
        "AND NOT (:Character {id: $pid})-[:KNOWS_NAME]->(c) "
        "RETURN c.id, c.name, c.dob, c.roles ORDER BY c.id")
    import player_api
    today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    for cid, name, dob, roles in rows(q, {"pid": pid}):
        # not seated at his board by role (the dossier's on_council), and grown
        if any(r in player_api.COUNCIL_ROLES for r in (roles or [])):
            continue
        if (today - dob).days // 365 < 16:
            continue
        # shared parent with the lord (sibling / half-sibling)
        sib = rows(
            "MATCH (a:Character {id: $a})<-[:IS_PARENT_OF]-(p:Character)"
            "-[:IS_PARENT_OF]->(b:Character {id: $b}) RETURN count(p)",
            {"a": cid, "b": pid})[0][0]
        sib2 = rows(
            "MATCH (a:Character {id: $a})-[:IS_CHILD_OF]->(p:Character)"
            "<-[:IS_CHILD_OF]-(b:Character {id: $b}) RETURN count(p)",
            {"a": cid, "b": pid})[0][0]
        if sib or sib2:
            continue
        return cid, name, dob
    return None


def _mint_unmet_commoner(pid):
    """Pristine unplayed worlds hold no enriched commoners outside the lord's
    known household (townsfolk are placeholders until met in play). Mint one
    private adult commoner on the probe's copy so the fog contract runs on any
    world."""
    today_rows = rows("MATCH (g:GameState) RETURN g.current_date")
    today = today_rows[0][0] if today_rows and today_rows[0][0] else datetime.date(1066, 9, 15)
    taken = {r[0] for r in rows("MATCH (c:Character) RETURN c.name") if r[0]}
    taken |= {r[0] for r in rows("MATCH (l:LocationNode) RETURN l.name") if r[0]}
    name = next(
        (n for n in ("Elswyth Underhill", "Aldith Fenbarrow",
                     "Wulfrun Coppice", "Godiva Millbrook")
         if all(n not in t and t not in n for t in taken)),
        "Elswyth Underhill",
    )
    cid = "ch_probe_unmet_rival"
    dob = datetime.date(today.year - 29, 7, 19)
    have = rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid})
    if not have:
        placeholder_generator.insert_placeholder_char(
            main.conn, cid, name, dob, "Female", is_noble=False,
            roles=["Resident", "Weaver"], religion_id=physique.SECULAR)
        main.conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
            {"id": cid})
        loc_rows = rows(
            "MATCH (l:LocationNode) WHERE l.type IN ['Village', 'Settlement'] "
            "RETURN l.id ORDER BY l.id LIMIT 1")
        if loc_rows:
            main.conn.execute(
                "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                "CREATE (c)-[:LOCATED_IN]->(l)",
                {"c": cid, "l": loc_rows[0][0]})
    return pick_soul(pid)


def run():
    player, _ = main.fetch_characters(main.conn)
    pid = player["id"]
    got = pick_soul(pid)
    if got is None:
        got = _mint_unmet_commoner(pid)
    check("substrate: an unmet private commoner exists", got is not None)
    if not got:
        return
    soul, true_name, dob = got

    # clear any bond, both directions (Kuzu refuses an undirected DELETE)
    for t in ("IS_FRIEND", "IS_LOVER", "IS_RIVAL"):
        for a, b in ((soul, pid), (pid, soul)):
            main.conn.execute(
                f"MATCH (a:Character {{id: $a}})-[r:{t}]->(b:Character {{id: $b}}) DELETE r",
                {"a": a, "b": b})
    drama_engine._ensure_flag_edge(main.conn, soul, pid, "IS_RIVAL")
    check("setup: the rival bond stands",
          has_edge("IS_RIVAL", soul, pid) or has_edge("IS_RIVAL", pid, soul))
    print(f"  soul={soul} name={true_name!r} dob={dob}")

    client = TestClient(main.app)

    def get(url):
        r = client.get(url)
        try:
            body = r.json()
        except Exception:
            body = None
        return r.status_code, body, (json.dumps(body) if body is not None else r.text)

    # A. dossier while unmet
    sc, d, txt = get(f"/api/character/{soul}/dossier")
    check("A. dossier HTTP 200", sc == 200, f"{sc} {txt[:200]}")
    d = d or {}
    badges = d.get("badges") or {}
    check("A. badges: rival True, met False",
          badges.get("rival") is True and badges.get("met") is False, str(badges))
    check("A. name is not her true name", d.get("name") != true_name, repr(d.get("name")))
    check("A. her true name appears nowhere in the dossier", true_name not in txt,
          f"found in: {txt[max(0, txt.find(true_name) - 80):txt.find(true_name) + 80]}")
    bars = d.get("their_regard_bars") or []
    known = [b for b in bars if isinstance(b, dict) and b.get("state") == "known"]
    check("A. no regard bar is 'known'", not known, str(known))
    check("A. no location", not d.get("location"), repr(d.get("location")))

    # B. tree while unmet
    sc, t, txt = get(f"/api/character/{soul}/tree")
    check("B. tree HTTP 200", sc == 200, f"{sc} {txt[:200]}")
    root = (t or {}).get("root") or {}
    check("B. root card named False, name not true", root.get("named") is False
          and root.get("name") != true_name, str(root))
    check("B. her true name appears nowhere in the tree", true_name not in txt,
          f"found in: {txt[max(0, txt.find(true_name) - 80):txt.find(true_name) + 80]}")
    check("B. root card carries no house", not root.get("house"), repr(root.get("house")))
    check("B. root card carries no birth date or age (the chart prints 'b. YYYY')",
          root.get("dob") is None and root.get("age") is None,
          f"dob={root.get('dob')!r} age={root.get('age')!r}")

    # C. the lord's own page
    sc, own, txt = get(f"/api/character/{pid}/dossier")
    check("C. lord's dossier HTTP 200", sc == 200, f"{sc} {txt[:200]}")
    ent = find_entry(own, soul)
    check("C. a rival entry for her exists",
          bool(ent) and ent[1].get("kind") == "rival", str(ent))
    if ent:
        check("C. that entry's name is not her true name",
              ent[1].get("name") != true_name, f"{ent[0]}: {ent[1]}")

    # D. the MONTH calendar on her next birthday - the day view never lists
    # birthdays (with_birthdays=False), so asking it proved nothing (Argon 10-23).
    today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]

    def _on(year):
        dd = dob.day
        if (dob.month, dd) == (2, 29):
            try:
                datetime.date(year, 2, 29)
            except ValueError:
                dd = 28
        return datetime.date(year, dob.month, dd)

    bday = _on(today.year)
    if bday < today:
        bday = _on(today.year + 1)
    cal_url = f"/api/calendar?from={bday.isoformat()}&days=1"

    def _bday_entries(cal):
        out = []

        def walk(n):
            if isinstance(n, dict):
                if n.get("kind") == "birthday" or "birthday" in str(n.get("title", "")):
                    out.append(n)
                for v in n.values():
                    walk(v)
            elif isinstance(n, list):
                for v in n:
                    walk(v)
        walk(cal)
        return [e for e in out if soul in json.dumps(e)]

    sc, cal, txt = get(cal_url)
    check("D. month calendar HTTP 200", sc == 200, f"{sc} {txt[:200]}")
    check("D. her true name appears nowhere on her birthday", true_name not in txt,
          f"found in: {txt[max(0, txt.find(true_name) - 80):txt.find(true_name) + 80]}")
    check("D. no birthday entry for her", not _bday_entries(cal), str(_bday_entries(cal))[:300])

    # E. nothing minted acquaintance
    check("E. still no HAS_MET either way",
          not has_edge("HAS_MET", pid, soul) and not has_edge("HAS_MET", soul, pid))
    check("E. still no KNOWS_NAME lord->her", not has_edge("KNOWS_NAME", pid, soul))

    # G. MET BUT NOT NAMED (a face in the dark, a masked hail): still fogged
    main.ensure_has_met(main.conn, pid, soul)
    check("G. setup: met, still unnamed",
          (has_edge("HAS_MET", pid, soul) or has_edge("HAS_MET", soul, pid))
          and not has_edge("KNOWS_NAME", pid, soul))
    sc, dg, txt = get(f"/api/character/{soul}/dossier")
    check("G. dossier: her true name appears nowhere", true_name not in txt,
          f"found in: {txt[max(0, txt.find(true_name) - 80):txt.find(true_name) + 80]}")
    known = [b for b in ((dg or {}).get("their_regard_bars") or [])
             if isinstance(b, dict) and b.get("state") == "known"]
    check("G. dossier: no regard bar is 'known'", not known, str(known))
    sc, tg, txt = get(f"/api/character/{soul}/tree")
    rg = (tg or {}).get("root") or {}
    check("G. tree: root not named, no true name, no birth date",
          rg.get("named") is False and true_name not in txt and rg.get("dob") is None,
          str(rg))
    sc, cal, txt = get(cal_url)
    check("G. calendar: no birthday entry and no true name",
          true_name not in txt and not _bday_entries(cal), str(_bday_entries(cal))[:300])

    # F. ...and learn her name: now she reads like any other rival
    name_knowledge.ensure_knows_name(main.conn, pid, soul, "probe", 0)
    sc, d2, txt = get(f"/api/character/{soul}/dossier")
    d2 = d2 or {}
    check("F. dossier HTTP 200", sc == 200, f"{sc} {txt[:200]}")
    check("F. dossier name IS her true name", d2.get("name") == true_name, repr(d2.get("name")))
    known = [b for b in (d2.get("their_regard_bars") or [])
             if isinstance(b, dict) and b.get("state") == "known"]
    check("F. at least one regard bar is 'known'", bool(known),
          str(d2.get("their_regard_bars")))
    sc, t2, txt = get(f"/api/character/{soul}/tree")
    root2 = (t2 or {}).get("root") or {}
    check("F. tree root card named True with her true name",
          root2.get("named") is True and root2.get("name") == true_name, str(root2))
    check("F. tree root card carries her birth date and age again",
          root2.get("dob") is not None and root2.get("age") is not None, str(root2))
    sc, cal, txt = get(cal_url)
    ents = _bday_entries(cal)
    check("F. calendar: her birthday is on his days, by name",
          bool(ents) and true_name in json.dumps(ents), str(ents)[:300])


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    try:
        run()
    finally:
        finish()
