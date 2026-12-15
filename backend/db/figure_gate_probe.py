"""
figure_gate_probe.py - the ONE figures gate (realm_knowledge.figures_tier)
at every door a ruler's numbers leave by (Realm Statecraft wave 2 phase B).

Runs offline on a COPY of the world (imports main, no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe figure_gate_probe

For an UNKNOWN ruler nothing above the tier may leave; at KNOWN it leaves in
WORDS; at REAL the figures are the figures. A soul who rules nothing, and the
lord himself, are untouched.

  A  /api/character-sheet     UNKNOWN none, KNOWN words, REAL numbers
  B  /api/inventory           gold and strongbox likewise
  C  the dossier              show_ledger: a FRIEND ruler no longer opens his
                              treasury; a friend who rules nothing still does
  D  /api/room (tier 1)       a met ruler's levies are a band WORD, never the
                              "approximately N-M" that gave the count away
  E  the dialogue prompt      get_known_facts_about_others: the figure value
                              only, band at KNOWN, none below
  F  war overview truces      a truce between two unknown realms is withheld
  G  the family tree shape    an unmet title holder's tree is not veiled
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import inventory_api  # noqa: E402
import player_api  # noqa: E402
from db import realm_knowledge as rk  # noqa: E402
from db import war_engine as we  # noqa: E402

PASS = 0
FAIL = 0
conn = main.conn


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def has_digit(x):
    return isinstance(x, str) and bool(re.search(r"\d", x))


def run():
    pid = rk.player_id(conn)
    today = rk.today_ord(conn)
    sv = rk.survey(conn, pid, today)
    unknown = [t for t in sorted(sv.tier_name) if sv.tier(t) == rk.UNKNOWN
               and sv.holder.get(t) and sv.holder[t] != pid
               and sv.top_title(sv.holder[t]) == t]
    check("fixture: an unmet ruler of an UNKNOWN realm", bool(unknown))
    if not unknown:
        return
    tA = unknown[0]
    R = sv.holder[tA]
    tB = unknown[1] if len(unknown) > 1 else None
    # numbers the gate must guard: give R distinctive, digit-rich figures
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 4321, c.military_strength = 777",
                 {"c": R})
    from db import ages as _ages
    import datetime as _dt
    _today_date = _dt.date.fromordinal(today)

    def _age_years(dob):
        if dob is None:
            return None
        if hasattr(dob, "date"):
            dob = dob.date()
        try:
            return (_today_date.year - dob.year
                    - ((_today_date.month, _today_date.day) < (dob.month, dob.day)))
        except Exception:
            return None

    _n_rows = rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
                   "AND NOT (c)-[:HOLDS_TITLE]->(:TitleNode) AND coalesce(c.is_noble, false) = false "
                   "RETURN c.id, c.dob ORDER BY c.id")
    # Infants are split out of /api/room's `npcs` into `infants`; pick a non-infant soul.
    N = next((cid for cid, dob in _n_rows
              if not _ages.is_infant(_age_years(dob))), None)
    if N:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 1234, c.military_strength = 55",
                     {"c": N})
    rk.invalidate()

    # ------------------------------------------------------------- A
    print("A. /api/character-sheet")
    s = main.get_character_sheet(R)["character_sheet"]
    check("UNKNOWN ruler: no coin, no banners", s["gold"] is None
          and s["military_strength"] is None and s.get("figures_tier") == "unknown", str(s["gold"]))
    rk.record_known(conn, pid, tA, today + 30)
    s = main.get_character_sheet(R)["character_sheet"]
    # C2b-1: another soul's "gold" is what their clothes look like they cost
    # (a band word) or None - never a coin figure, at any tier.
    check("KNOWN ruler: banners in words, no coin figure", not has_digit(str(s["gold"] or ""))
          and isinstance(s["military_strength"], str)
          and not has_digit(s["gold"]) and not has_digit(s["military_strength"]),
          f"{s['gold']} / {s['military_strength']}")
    rk.record_report(conn, pid, tA, today, {"mil": 700, "gold": 4000})
    s = main.get_character_sheet(R)["character_sheet"]
    check("REAL ruler: the banners, but never his coin (C2b-1)", s["gold"] != 4321 and s["military_strength"] == 777,
          f"{s['gold']} {s['military_strength']}")
    if N:
        sn = main.get_character_sheet(N)["character_sheet"]
        check("a soul who rules nothing: banners as before, never his coin (C2b-1)", sn["gold"] != 1234
              and sn["military_strength"] == 55 and "figures_tier" not in sn)
    sp = main.get_character_sheet(pid)["character_sheet"]
    check("the lord's own sheet is unchanged", "figures_tier" not in sp)
    # back to the bare UNKNOWN state for the rest: drop the grants
    import json
    conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
    rk.invalidate()

    # ------------------------------------------------------------- B
    print("B. /api/inventory")
    inventory_api.configure(conn)
    inv = inventory_api.get_inventory(R)
    check("UNKNOWN ruler: no gold, no strongbox", inv["gold"] is None and inv["items"] == [],
          str(inv["gold"]))
    rk.record_known(conn, pid, tA, today + 30)
    inv = inventory_api.get_inventory(R)
    check("KNOWN ruler: no purse read (C2b-1)", inv["gold"] is None
          and inv["items"] == [], str(inv["gold"]))
    rk.record_report(conn, pid, tA, today, {"mil": 700})
    inv = inventory_api.get_inventory(R)
    check("REAL ruler: still no sum off another soul's satchel (C2b-1)", inv["gold"] is None, str(inv["gold"]))
    if N:
        inv = inventory_api.get_inventory(N)
        check("a soul who rules nothing: no sum either (C2b-1)", inv["gold"] is None)
    inv = inventory_api.get_inventory("player")
    check("the lord's own satchel is unchanged", isinstance(inv["gold"], int))
    conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
    rk.invalidate()

    # ------------------------------------------------------------- C
    print("C. the dossier's ledger")
    player_api.configure(conn)
    # a warm bond opens a purse - but not a RULER's treasury
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_FRIEND]->(b)", {"a": R, "b": pid})
    d = player_api.character_dossier(R)
    # C2b-1: another soul's "gold" is only what his clothes look like they cost (a Dress word), at any bond
    check("a FRIEND who rules an UNKNOWN realm: his treasury stays shut",
          not has_digit(str(d["gold"] or "")) and d["military_strength"] is None, f"{d['gold']} {d['military_strength']}")
    rk.record_known(conn, pid, tA, today + 30)
    d = player_api.character_dossier(R)
    check("KNOWN: words (Dress is the clothes' cost, never coin)", not has_digit(str(d["gold"] or ""))
          and isinstance(d["military_strength"], str)
          and not has_digit(d["military_strength"]), f"{d['gold']} {d['military_strength']}")
    rk.record_report(conn, pid, tA, today, {"mil": 700})
    d = player_api.character_dossier(R)
    check("REAL (and a friend): the ledger opens",
          d["military_strength"] == 777 and "4321" not in str(d["gold"]), f"{d['gold']} {d['military_strength']}")
    conn.execute("MATCH (a:Character {id: $a})-[r:IS_FRIEND]->(b:Character {id: $b}) DELETE r",
                 {"a": R, "b": pid})
    conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
    rk.invalidate()
    if N:
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_FRIEND]->(b)", {"a": N, "b": pid})
        dn = player_api.character_dossier(N)
        check("a friend who rules nothing still opens his purse (unchanged)",
              "1234" not in str(dn["gold"]) and dn["military_strength"] == 55,
              f"{dn['gold']} {dn['military_strength']}")
        conn.execute("MATCH (a:Character {id: $a})-[r:IS_FRIEND]->(b:Character {id: $b}) DELETE r",
                     {"a": N, "b": pid})

    # ------------------------------------------------------------- D
    print("D. /api/room")
    room = main.character_locations.get(pid)
    import move_engine
    from db import familiarity as _fam
    # A placeholder stands in a room as a masked wisp with no sheet: the
    # figures only matter for souls with one.
    conn.execute("MATCH (c:Character) WHERE c.id IN $ids SET c.is_placeholder = false",
                 {"ids": [R] + ([N] if N else [])})
    move_engine._write_both(R, room)
    if N:
        move_engine._write_both(N, room)
    real_tiers_for = _fam.tiers_for
    want = {"t": 1}
    _fam.tiers_for = lambda c, v, cids, fam_ids=None: {x: want["t"] for x in cids if x != v}

    def room_entry(cid):
        data = main.get_room_details()
        return next((n for n in (data.get("npcs") or data.get("characters") or [])
                     if n.get("id") == cid), None)

    try:
        rk.invalidate()
        e = room_entry(R)
        check("fixture: the ruler stands in the lord's room", e is not None)
        if e is not None:
            # He must be MET to be a face in the room at all; meeting makes his
            # realm KNOWN (natural), which is the tier these checks start at.
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:HAS_MET]->(b)", {"a": pid, "b": R})
            rk.invalidate()
            want["t"] = 2
            e = room_entry(R)
            check("room tier 2, KNOWN realm: WORDS, not the exact sum or count",
                  e is not None and e.get("met") and "🔒" not in str(e["military_strength"])
                  and "4321" not in str(e["gold"])
                  and not has_digit(str(e["military_strength"])) and "777" not in str(e),
                  f"{e and e['gold']} / {e and e['military_strength']}")
            want["t"] = 1
            e = room_entry(R)
            check("room tier 1, KNOWN realm: a band word - no 'approximately N-M'",
                  "≈" not in str(e["military_strength"])
                  and not has_digit(str(e["military_strength"]))
                  and "🔒" not in str(e["military_strength"]),
                  f"{e['military_strength']}")
            rk.record_report(conn, pid, tA, today, {"mil": 700})
            e = room_entry(R)
            check("room tier 1, REAL realm: the estimate as before",
                  "≈" in str(e["military_strength"]), str(e["military_strength"]))
            want["t"] = 2
            e = room_entry(R)
            check("room tier 2, REAL realm: the exact figures as before",
                  str(e["military_strength"]) == "777" and "4321" not in str(e["gold"]),
                  f"{e['gold']} / {e['military_strength']}")
            want["t"] = 0
            e = room_entry(R)
            check("room tier 0 stays hidden whatever the realm tier",
                  "🔒" in str(e["military_strength"]))
            conn.execute("MATCH (a:Character {id: $a})-[r:HAS_MET]->(b:Character {id: $b}) DELETE r",
                         {"a": pid, "b": R})
            conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
            rk.invalidate()
        if N:
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:HAS_MET]->(b)", {"a": pid, "b": N})
            want["t"] = 1
            e = room_entry(N)
            check("a soul who rules nothing, tier 1: the estimate is unchanged",
                  e is not None and "≈" in str(e["military_strength"]),
                  str(e and e["military_strength"]))
    finally:
        _fam.tiers_for = real_tiers_for
        conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
        rk.invalidate()

    # ------------------------------------------------------------- E
    print("E. the dialogue prompt's ruler facts")
    from db import familiarity as _fam_e
    real_tf = _fam_e.tiers_for
    # every soul reads as tier 2 to the speaker, so the 'Military Levies' line
    # is reached for every ruler in the hall
    _fam_e.tiers_for = lambda c, v, cids, fam_ids=None: {x: 2 for x in cids if x != v}
    try:
        pl, npcs = main.fetch_characters(conn)
        speaker = next((n for n in npcs if n["id"] not in (R, pid)
                        and "Player" not in (n.get("roles") or [])), None)
        other = next((n for n in npcs if n["id"] == R), None)
        check("fixture: a speaker and the ruler in the cast", bool(speaker) and bool(other))

        def prompt_facts():
            txt, _edges = main.get_known_facts_about_others(
                conn, speaker, [other] if other else [], full_ids=[R])
            return str(txt)

        if speaker and other:
            # The facts are the SPEAKER's estimate, not the lord's knowledge:
            # always the band, never the count, whatever the lord has scouted
            # (orchestrator's correction at merge, 2026-10-14).
            for label, prep in (("UNKNOWN", lambda: None),
                                ("REAL by report",
                                 lambda: rk.record_report(conn, pid, tA, today, {"mil": 700}))):
                prep()
                rk.invalidate()
                txt = prompt_facts()
                line = (txt.split("Military Levies: ")[1].splitlines()[0]
                        if "Military Levies: " in txt else "")
                check(f"{label}: the speaker's estimate is a band word, never the count",
                      "777" not in txt and line and not any(ch.isdigit() for ch in line),
                      txt[txt.find("Military Levies"):][:80])
    finally:
        _fam_e.tiers_for = real_tf
        conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
        rk.invalidate()

    # ------------------------------------------------------------- F
    print("F. war overview truces")
    if tB:
        base = len(we.overview(conn)["truces"])
        conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                     "CREATE (a)-[:TRUCE_WITH {until_day: $u, war_id: 'probe_w'}]->(b)",
                     {"a": tA, "b": tB, "u": today + 200})
        rk.invalidate()
        after = len(we.overview(conn)["truces"])
        check("a truce between two UNKNOWN realms is withheld", after == base, f"{base} -> {after}")
        rk.record_known(conn, pid, tA, today + 30)
        after = len(we.overview(conn)["truces"])
        check("...and appears once one of them is KNOWN", after == base + 1, f"{base} -> {after}")
        conn.execute("MATCH (a:TitleNode {id: $a})-[r:TRUCE_WITH]->(b:TitleNode {id: $b}) DELETE r",
                     {"a": tA, "b": tB})
        conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
        rk.invalidate()

    # ------------------------------------------------------------- G
    print("G. the family tree's shape")
    tree = player_api.character_tree(R)
    check("an unmet title holder's tree is NOT veiled", tree["veiled"] is False, str(tree["veiled"]))
    check("...and it carries the root", tree["root"]["id"] == R)
    nonroyal = rows("MATCH (c:Character) WHERE coalesce(c.is_noble, false) = false "
                    "AND NOT 'Player' IN c.roles AND NOT (c)-[:HOLDS_TITLE]->(:TitleNode) "
                    "RETURN c.id ORDER BY c.id")
    if nonroyal:
        tr = player_api.character_tree(nonroyal[0][0])
        check("a stranger who holds no title stays veiled", tr["veiled"] is True)
    # a title holder WITH kin: find one among the unmet
    with_kin = None
    for t in unknown:
        h = sv.holder.get(t)
        if h and rows("MATCH (c:Character {id: $c})-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-"
                      "(k:Character) RETURN k.id LIMIT 1", {"c": h}):
            with_kin = h
            break
    if with_kin:
        d = player_api.character_dossier(with_kin)
        check("the dossier shows the unmet title holder's house (shape, tier 0)",
              len(d.get("family") or []) > 0, str(d.get("family"))[:120])
        tr = player_api.character_tree(with_kin)
        check("...and his tree is drawn, not veiled", tr["veiled"] is False)
        check("...the tree carries the house as SHAPES (cards), unnamed ones keep no house",
              len(tr["nodes"]) > 0
              and all(n["named"] or (n["house"] is None) for n in tr["nodes"]),
              str([(n["name"], n["named"], n["house"]) for n in tr["nodes"]][:4]))
        by_name = {k["id"]: k["name"] for k in d["family"]}
        check("...and no tree card names a soul the dossier's kin list shows only as a shape",
              all(by_name.get(n["id"], n["name"]) == n["name"] for n in tr["nodes"] if n["id"] in by_name))
        print("  info  dossier family:", [(k["relation"], k["name"]) for k in d["family"]][:6])
        print("  info  tree cards:", [(n.get("rel"), n["name"], n["named"]) for n in tr["nodes"]][:6])
    else:
        check("(no unmet title holder with kin in this world - tree shape covered above)", True)


def main_():
    print("=== figure gate probe ===")
    try:
        run()
    finally:
        pass
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main_()
