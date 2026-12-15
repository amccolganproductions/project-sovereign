"""
Headless death-engine harness (death & succession epic, M1).

Asserts the invariants no playtest can prove:
  1. LAW ORDER        — agnatic-cognatic vs primogeniture, representation
                        (a dead heir's child stands in their place), sibling
                        fallback.
  2. KILL BASICS      — mark set, presence severed, roster/street exclusion,
                        memories about the dead still readable, double-kill
                        is a no-op.
  3. SUCCESSION       — title passes atomically, heirs re-ranked living-only,
                        roles and styled name updated.
  4. EXTINCTION       — serial deaths walk the line, then escheat to the
                        liege, then mint the deterministic cousin; no title
                        is ever observable unheld.
  5. RESURRECTION     — ensure_home_anchors/ensure_rulers after deaths
                        re-anchor nobody and crown no usurper.
  6. CRASH AUDIT      — a bare is_dead mark (no cleanup) is fully repaired
                        by startup_audit before the generators run.
  7. WIDOW & BEQUEST  — MARRIED_TO severed both ways, WIDOW_OF minted, gold
                        conserved, items re-pointed.
  8. PARLEY DEFERRAL  — a blocked kill queues; the queue lands it later.
  9. PLAYER GUARD     — kill(player) mutates nothing.
 10. ROAD SCRUB       — dead riders leave journey and visit blobs.

Run under the wrapper, which copies the ACTIVE world to a temp dir and
points SOVEREIGN_WORLD_DIR at it (the live world is never opened, so this
is safe even while the server runs):
    powershell -File backend\\db\\run_probe.ps1 death_probe.py
"""
import datetime
import os
import sys
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import probe_fixtures  # noqa: E402
from db import death_engine as dth  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import world_paths  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

DB_PATH = world_paths.db_file()

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label} {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


# ---------------------------------------------------------------------------
# Fixture dynasty — deterministic ids, all placeholder-class.
#
#   liege title  t_probe_duchy  (Duke, Primogeniture)      <- holder DUKE
#   vassal title t_probe_county (Count, Agnatic-Cognatic)  <- holder ALDRIC
#   Aldric m. Berta; kids: Cecily (F, eldest), Edwin (M), Fastred (M, dead
#   before the story starts, leaving son Godwin - representation case).
#   Aldric's brother: Hemming (sibling-fallback case, via shared father Osric).
# ---------------------------------------------------------------------------

P = "probe_dyn_"


def fx(conn, cid, name, age, gender, dead=False):
    full = P + cid
    if not one(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": full}):
        dob = datetime.date(1066 - age, 6, 15)
        insert_placeholder_char(conn, full, name, dob, gender, is_noble=True,
                                roles=["Resident"])
    if dead:
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true, "
                     "c.death_cause = 'illness'", {"id": full})
    return full


def parent(conn, p, k):
    if not one(conn, "MATCH (a:Character {id: $p})-[r:IS_PARENT_OF]->"
                     "(b:Character {id: $k}) RETURN r LIMIT 1", {"p": p, "k": k}):
        conn.execute("MATCH (a:Character {id: $p}), (b:Character {id: $k}) "
                     "CREATE (a)-[:IS_PARENT_OF]->(b)", {"p": p, "k": k})


def marry(conn, a, b):
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:MARRIED_TO]->(y)", {"a": a, "b": b})


def title(conn, tid, name, tier, law):
    if not one(conn, "MATCH (t:TitleNode {id: $id}) RETURN t.id", {"id": tid}):
        conn.execute(
            "CREATE (t:TitleNode {id: $id, name: $name, tier: $tier, gold: 0, "
            "military_strength: 0, succession_law: $law, polygon: ''})",
            {"id": tid, "name": name, "tier": tier, "law": law})


def hold(conn, cid, tid):
    conn.execute("MATCH (c:Character {id: $c})-[r:HOLDS_TITLE]->"
                 "(t:TitleNode {id: $t}) DELETE r", {"c": cid, "t": tid})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": cid, "t": tid})


def holder_of(conn, tid):
    r = one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                  "RETURN c.id", {"t": tid})
    return r[0] if r else None


def build_fixture(conn):
    duke = fx(conn, "duke", "Duke Sigbert of Probemark", 55, "Male")
    osric = fx(conn, "osric", "Osric of Probeshire", 80, "Male", dead=True)
    aldric = fx(conn, "aldric", "Count Aldric of Probeshire", 52, "Male")
    berta = fx(conn, "berta", "Countess Berta of Probeshire", 48, "Female")
    cecily = fx(conn, "cecily", "Cecily of Probeshire", 26, "Female")
    edwin = fx(conn, "edwin", "Edwin of Probeshire", 24, "Male")
    fastred = fx(conn, "fastred", "Fastred of Probeshire", 30, "Male", dead=True)
    godwin = fx(conn, "godwin", "Godwin of Probeshire", 8, "Male")
    hemming = fx(conn, "hemming", "Hemming of Probeshire", 45, "Male")

    parent(conn, osric, aldric)
    parent(conn, osric, hemming)
    for kid in (cecily, edwin, fastred):
        parent(conn, aldric, kid)
        parent(conn, berta, kid)
    parent(conn, fastred, godwin)
    marry(conn, aldric, berta)

    title(conn, P + "t_duchy", "Duchy of Probemark", "Duke", "Primogeniture")
    title(conn, P + "t_county", "County of Probeshire", "Count",
          "Agnatic-Cognatic Primogeniture")
    conn.execute("MATCH (a:TitleNode {id: $a})-[r:DE_FACTO_VASSAL_OF]->"
                 "(b:TitleNode {id: $b}) DELETE r",
                 {"a": P + "t_county", "b": P + "t_duchy"})
    conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                 "CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)",
                 {"a": P + "t_county", "b": P + "t_duchy"})
    hold(conn, duke, P + "t_duchy")
    hold(conn, aldric, P + "t_county")
    return locals()


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------

def s1_law_order(conn, f):
    print("[1] law order, representation, sibling fallback")
    line = dth.line_of_succession(conn, f["aldric"],
                                  "Agnatic-Cognatic Primogeniture")
    # Males by age first: Fastred(30) is eldest but dead — his son Godwin
    # stands in his place, AHEAD of the younger Edwin(24); females after.
    check("agnatic order", line[:3] == [f["godwin"], f["edwin"], f["cecily"]],
          str(line))
    line_p = dth.line_of_succession(conn, f["aldric"], "Primogeniture")
    # Absolute primogeniture by age: Fastred's line (Godwin), Cecily(26),
    # Edwin(24).
    check("primogeniture order",
          line_p[:3] == [f["godwin"], f["cecily"], f["edwin"]], str(line_p))
    check("representation", f["godwin"] in line and f["fastred"] not in line)
    # A childless holder falls to the brother via the shared (dead) father.
    line_h = dth.line_of_succession(conn, f["hemming"], "Primogeniture")
    check("sibling fallback", f["aldric"] in line_h, str(line_h))


def s2_kill_basics(conn, f):
    print("[2] kill basics")
    victim = f["hemming"]
    # Anchor him somewhere real so presence-severing is observable.
    loc = one(conn, "MATCH (l:LocationNode) WHERE l.type = 'Room' RETURN l.id LIMIT 1")
    if loc:
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->() DELETE r",
                     {"id": victim})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": victim, "l": loc[0]})
    # A memory about him, minted before death, must survive it.
    probe_fixtures.create_cypher(conn, "CREATE (m:MemoryNode {id: 'probe_mem_hemming', "
                 "subjective_summary: 'Hemming laughed too loud at supper.', "
                 "memory_type: 'long_term', current_date: date('1066-01-01'), "
                 "current_time: 480, importance: 3, emotional_resonance: 2, deed_id: ''})")
    conn.execute("MATCH (m:MemoryNode {id: 'probe_mem_hemming'}), "
                 "(c:Character {id: $id}) CREATE (m)-[:ABOUT_CHARACTER]->(c)",
                 {"id": victim})

    locations = {victim: "somewhere"}
    r = dth.kill(conn, victim, "illness", at_minute=389000 * 1440 + 600,
                 locations=locations)
    check("kill returns", bool(r) and r["dead"] == victim and not r["deferred"])
    row = one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, "
                    "false), c.death_cause, c.died_on", {"id": victim})
    check("mark set", bool(row[0]) and row[1] == "illness" and row[2] is not None)
    check("presence severed", not rows(
        conn, "MATCH (c:Character {id: $id})-[r:LOCATED_IN|SLEEPS_AT]->() "
              "RETURN r", {"id": victim}))
    check("locations dict cleared", victim not in locations)
    mem = one(conn, "MATCH (m:MemoryNode {id: 'probe_mem_hemming'})"
                    "-[:ABOUT_CHARACTER]->(c:Character) RETURN c.name")
    check("memory of the dead readable", mem is not None)
    ev = one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state, e.template_key",
             {"id": f"ev_death_{victim}"})
    check("carrier event minted", ev is not None and ev[0] == "occurred"
          and ev[1] == "death_illness")
    check("double kill is no-op", dth.kill(conn, victim, "duel") is None)


def s3_succession(conn, f):
    print("[3] succession end-to-end")
    r = dth.kill(conn, f["aldric"], "old_age", at_minute=389001 * 1440 + 300)
    succ = r["successions"]
    check("one title passed", len(succ) == 1 and succ[0]["title_id"] == P + "t_county")
    # Representation crowns the dead eldest son's boy — a child ruler.
    check("agnatic heir inherits", succ[0]["successor_id"] == f["godwin"])
    check("title held", holder_of(conn, P + "t_county") == f["godwin"])
    row = one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.roles",
              {"id": f["godwin"]})
    check("styled name", row[0].startswith("Count Godwin"), row[0])
    check("roles updated", "Ruler" in (row[1] or []) and "Count" in (row[1] or []))
    heirs = rows(conn, "MATCH (h:Character)-[r:HEIR_TO]->(t:TitleNode {id: $t}) "
                       "RETURN h.id, r.line_of_succession ORDER BY "
                       "r.line_of_succession", {"t": P + "t_county"})
    # The boy count's own heirs are his uncle then aunt (collateral climb).
    check("heirs re-ranked from new holder",
          [h for h, _r in heirs][:2] == [f["edwin"], f["cecily"]], str(heirs))
    dead_in_line = [h for h, _r in heirs if one(
        conn, "MATCH (c:Character {id: $id}) WHERE coalesce(c.is_dead, false) "
              "RETURN c.id", {"id": h})]
    check("no dead in line", not dead_in_line, str(dead_in_line))
    # Widow & bequest landed with the same kill.
    check("widowed", one(conn, "MATCH (s:Character {id: $s})-[:WIDOW_OF]->"
                               "(c:Character {id: $c}) RETURN s.id",
                         {"s": f["berta"], "c": f["aldric"]}) is not None)
    check("marriage severed", not rows(
        conn, "MATCH (a:Character {id: $id})-[r:MARRIED_TO]-() RETURN r",
        {"id": f["aldric"]}))


def s4_extinction(conn, f):
    print("[4] extinction: line, escheat, cousin")
    # Kill down the county line. Edwin (first heir) dies untitled; boy-count
    # Godwin's death crowns his aunt Cecily (the collateral climb); her
    # death exhausts the blood and the county escheats to the liege.
    dth.kill(conn, f["edwin"], "illness", at_minute=389002 * 1440)
    check("county never unheld (after edwin)",
          holder_of(conn, P + "t_county") == f["godwin"])
    dth.kill(conn, f["godwin"], "illness", at_minute=389002 * 1440 + 60)
    check("aunt inherits (after godwin)",
          holder_of(conn, P + "t_county") == f["cecily"])
    dth.kill(conn, f["cecily"], "illness", at_minute=389002 * 1440 + 120)
    check("county never unheld (after cecily)",
          holder_of(conn, P + "t_county") is not None)
    check("escheat to liege holder", holder_of(conn, P + "t_county") == f["duke"])
    # Berta is a widow, not blood - she must never have inherited.
    # Now the duke dies heirless and liege-less: the cousin is minted.
    dth.kill(conn, f["duke"], "old_age", at_minute=389003 * 1440)
    duchy_holder = holder_of(conn, P + "t_duchy")
    check("duchy held after heirless death", duchy_holder is not None)
    seed = f"{P}t_duchy|cousin|{f['duke']}"
    expected = f"ch_{zlib.crc32(seed.encode()) & 0xFFFFFFFF:08x}"
    check("cousin id deterministic", duchy_holder == expected,
          f"{duchy_holder} != {expected}")
    check("county followed to new duke or cousin",
          holder_of(conn, P + "t_county") is not None)


def s5_resurrection_guard(conn, f):
    print("[5] resurrection guard (generators after deaths)")
    from db.generate_rulers import ensure_home_anchors, ensure_rulers
    before = {tid: holder_of(conn, tid)
              for tid in (P + "t_duchy", P + "t_county")}
    ensure_rulers(conn)
    ensure_home_anchors(conn)
    after = {tid: holder_of(conn, tid)
             for tid in (P + "t_duchy", P + "t_county")}
    check("no usurper", before == after, f"{before} -> {after}")
    revived = rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->() "
                         "WHERE coalesce(c.is_dead, false) "
                         "AND c.id STARTS WITH 'probe_dyn_' RETURN c.id")
    check("no re-anchored corpses", not revived, str(revived))


def s6_crash_audit(conn, f):
    print("[6] crash audit")
    # A new holder dies WITHOUT any cleanup (simulated crash mid-death).
    crashed = fx(conn, "crashed", "Count Wulf of Probeshire", 60, "Male")
    kid = fx(conn, "wulfson", "Wulfstan of Probeshire", 20, "Male")
    wife = fx(conn, "wulfwife", "Aefled of Probeshire", 50, "Female")
    parent(conn, crashed, kid)
    marry(conn, crashed, wife)
    title(conn, P + "t_crash", "County of Crashire", "Count", "Primogeniture")
    hold(conn, crashed, P + "t_crash")
    loc = one(conn, "MATCH (l:LocationNode) WHERE l.type = 'Room' RETURN l.id LIMIT 1")
    if loc:
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": crashed, "l": loc[0]})
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true, "
                 "c.died_minute = $m", {"id": crashed, "m": 389004 * 1440})

    dth.startup_audit(conn)
    check("audit passed title", holder_of(conn, P + "t_crash") == kid)
    check("audit cleaned presence", not rows(
        conn, "MATCH (c:Character {id: $id})-[r:LOCATED_IN|SLEEPS_AT]->() "
              "RETURN r", {"id": crashed}))
    check("audit widowed", one(
        conn, "MATCH (s:Character {id: $s})-[:WIDOW_OF]->(c:Character {id: $c}) "
              "RETURN s.id", {"s": wife, "c": crashed}) is not None)


def s7_widow_bequest(conn, f):
    print("[7] gold and item bequest")
    rich = fx(conn, "rich", "Odo of Probeshire", 58, "Male")
    heir = fx(conn, "richson", "Osgar of Probeshire", 30, "Male")
    parent(conn, rich, heir)
    conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 250", {"id": rich})
    conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 10", {"id": heir})
    if not one(conn, "MATCH (i:ItemNode {id: 'probe_item_ring'}) RETURN i.id"):
        conn.execute("CREATE (i:ItemNode {id: 'probe_item_ring', "
                     "name: 'a signet ring', value: 40, bonus: ''})")
    conn.execute("MATCH (c:Character {id: $c})-[r:OWNS_ITEM]->() DELETE r",
                 {"c": rich})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: 'probe_item_ring'}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": rich})

    dth.kill(conn, rich, "old_age", at_minute=389005 * 1440)
    g = one(conn, "MATCH (c:Character {id: $id}) RETURN c.gold", {"id": heir})
    check("gold conserved to heir", g and int(g[0]) == 260, str(g))
    g0 = one(conn, "MATCH (c:Character {id: $id}) RETURN c.gold", {"id": rich})
    check("corpse penniless", g0 and int(g0[0] or 0) == 0)
    owner = one(conn, "MATCH (c:Character)-[:OWNS_ITEM]->"
                      "(i:ItemNode {id: 'probe_item_ring'}) RETURN c.id")
    check("item re-pointed", owner and owner[0] == heir, str(owner))


def _gold(conn, cid):
    r = one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)", {"id": cid})
    return int(r[0]) if r else 0


def s7b_inheritance_splits(conn, f):
    print("[7b] the purse is divided by custom (comb f4)")
    # pure: a third to the widow, the children share the rest, the remainder to the principal heir
    check("shares: widow a third, three children equally, the odd pence to the principal",
          dict(dth.inheritance_shares(1000, ["w"], ["a", "b", "c"], None, "w"))
          == {"w": 334, "a": 222, "b": 222, "c": 222})
    check("shares: no widow - the children share all of it",
          dict(dth.inheritance_shares(101, [], ["a", "b"], "a", "a")) == {"a": 51, "b": 50})
    check("shares: a widow and no child - her third, the rest to the title successor",
          dict(dth.inheritance_shares(300, ["w"], [], "s", "s")) == {"w": 100, "s": 200})
    check("shares: a widow alone keeps it all",
          dict(dth.inheritance_shares(300, ["w"], [], None, "w")) == {"w": 300})
    check("shares: a successor alone takes the lot (no widow, no child)",
          dict(dth.inheritance_shares(300, [], [], "s", "s")) == {"s": 300})
    # live: a widow and three children
    lord = fx(conn, "split_lord", "Wulf of Probeshire", 50, "Male")
    wife = fx(conn, "split_wife", "Hild of Probeshire", 45, "Female")
    kids = [fx(conn, f"split_kid{i}", f"Kid{i} of Probeshire", 20 - i, "Male") for i in range(3)]
    marry(conn, lord, wife)
    for k in kids:
        parent(conn, lord, k)
        parent(conn, wife, k)
    for c, g in [(lord, 1000), (wife, 5), *[(k, 7) for k in kids]]:
        conn.execute("MATCH (c:Character {id: $id}) SET c.gold = $g", {"id": c, "g": g})
    total0 = sum(_gold(conn, c) for c in [lord, wife, *kids])
    dth.kill(conn, lord, "old_age", at_minute=389005 * 1440)
    gains = {c: _gold(conn, c) - (5 if c == wife else 7) for c in [wife, *kids]}
    check("the widow had her third (and the odd pence, as principal heir)",
          gains[wife] == 334, str(gains))
    check("each of the three children had an equal share of the rest",
          all(gains[k] == 222 for k in kids), str(gains))
    check("the corpse is penniless and the coin is conserved",
          _gold(conn, lord) == 0 and sum(_gold(conn, c) for c in [lord, wife, *kids]) == total0)
    # no heir at all: two living brothers share the estate equally (the sibling tier)
    father = fx(conn, "split_father", "Eadric of Probeshire", 80, "Male", dead=True)
    b1 = fx(conn, "split_b1", "Brand of Probeshire", 40, "Male")
    b2 = fx(conn, "split_b2", "Beorn of Probeshire", 38, "Male")
    solo = fx(conn, "split_solo", "Ceol of Probeshire", 35, "Male")
    for k in (b1, b2, solo):
        parent(conn, father, k)
    for c, g in [(solo, 101), (b1, 0), (b2, 0)]:
        conn.execute("MATCH (c:Character {id: $id}) SET c.gold = $g", {"id": c, "g": g})
    dth.kill(conn, solo, "old_age", at_minute=389005 * 1440)
    got = sorted([_gold(conn, b1), _gold(conn, b2)])
    check("no wife, no child, no parent: the brothers share the estate equally, odd pence to one",
          got == [50, 51] and _gold(conn, solo) == 0, str(got))


def s8_parley_deferral(conn, f):
    print("[8] parley deferral")
    talker = fx(conn, "talker", "Sibyl of Probeshire", 40, "Female")
    r = dth.kill(conn, talker, "illness", blocked={talker})
    check("deferred", bool(r) and r.get("deferred") is True)
    row = one(conn, "MATCH (c:Character {id: $id}) RETURN "
                    "coalesce(c.is_dead, false)", {"id": talker})
    check("still alive while blocked", not row[0])
    n = dth.process_pending_deaths(conn, blocked=set())
    check("queue landed", n >= 1)
    row = one(conn, "MATCH (c:Character {id: $id}) RETURN "
                    "coalesce(c.is_dead, false)", {"id": talker})
    check("dead after scene", bool(row[0]))


def s9_player_guard(conn, f):
    print("[9] player guard + game over / heir handoff")
    prow = one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id, coalesce(c.is_dead, false)")
    if not prow:
        print("  skip (no player in this world)")
        return
    from db import death_narrative as dn
    # 9a. With no candidate: game over and nothing mutated on the player.
    orig_dyn = one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.dynasty, '')",
                   {"id": prow[0]})
    orig_kids = rows(conn, "MATCH (c:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
                           "RETURN k.id ORDER BY k.id", {"id": prow[0]})
    # collaterals count in the line of succession (a sister inherits), so a man
    # with NO blood successor has no parents on record either.
    orig_parents = rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) "
                              "RETURN p.id ORDER BY p.id", {"id": prow[0]})
    conn.execute("MATCH (:Character)-[r:IS_PARENT_OF]->(c:Character {id: $id}) DELETE r",
                 {"id": prow[0]})
    conn.execute("MATCH (c:Character {id: $id})-[r:IS_CHILD_OF]->(:Character) DELETE r",
                 {"id": prow[0]})
    conn.execute("MATCH (c:Character {id: $id})-[r:IS_PARENT_OF]->(:Character) DELETE r",
                 {"id": prow[0]})
    conn.execute("MATCH (:Character)-[r:IS_CHILD_OF]->(c:Character {id: $id}) DELETE r",
                 {"id": prow[0]})
    conn.execute("MATCH (c:Character {id: $id}) SET c.dynasty = 'House_S9_Lone_Probe'",
                 {"id": prow[0]})
    r = dth.kill(conn, prow[0], "old_age")
    check("no-candidate short-circuits",
          bool(r) and r.get("player_death") is True and not r.get("new_player_cid"))
    row = one(conn, "MATCH (c:Character {id: $id}) RETURN "
                    "coalesce(c.is_dead, false)", {"id": prow[0]})
    check("no-candidate player untouched", not row[0])
    go = dn.game_over_payload(conn)
    check("game over frozen", go is not None and go.get("cause") == "old_age",
          str(go))
    check("epitaph never overwritten",
          dn.trigger_game_over(conn, "duel", 1) and
          dn.game_over_payload(conn).get("cause") == "old_age")
    conn.execute("MATCH (g:GameState) SET g.game_over = false, "
                 "g.game_over_payload = '', g.succession = ''")
    conn.execute("MATCH (c:Character {id: $id}) SET c.dynasty = $d",
                 {"id": prow[0], "d": (orig_dyn[0] if orig_dyn else "") or ""})
    for (kid_id,) in orig_kids:
        parent(conn, prow[0], kid_id)
    for (par_id,) in orig_parents:
        parent(conn, par_id, prow[0])

    # 9b. With an heir: kill(player) hands play on to the successor.
    if not one(conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                     "RETURN t.id ORDER BY t.id LIMIT 1", {"id": prow[0]}):
        title(conn, P + "t_s9", "County of S9Probe", "Count", "Primogeniture")
        hold(conn, prow[0], P + "t_s9")
    heir9 = fx(conn, "p9_heir", "Edric of Probeshire", 22, "Male")
    parent(conn, prow[0], heir9)
    r2 = dth.kill(conn, prow[0], "old_age")
    new_pid = (r2 or {}).get("new_player_cid")
    dead_after = one(conn, "MATCH (c:Character {id: $id}) RETURN "
                           "coalesce(c.is_dead, false), 'Player' IN c.roles",
                     {"id": prow[0]})
    heir_after = one(conn, "MATCH (c:Character {id: $id}) RETURN "
                           "coalesce(c.is_dead, false), 'Player' IN c.roles",
                     {"id": new_pid or ""}) if new_pid else None
    check("kill(player) with heir hands play on",
          bool(r2) and r2.get("player_death") is True and bool(new_pid)
          and bool(dead_after and dead_after[0]) and not bool(dead_after and dead_after[1])
          and bool(heir_after) and not bool(heir_after[0]) and bool(heir_after[1]),
          str(r2))
    # The probe world is discarded; the flag never reaches the live game.
    conn.execute("MATCH (g:GameState) SET g.game_over = false, "
                 "g.game_over_payload = '', g.succession = ''")


def s10_road_scrub(conn, f):
    print("[10] journeys / visits scrub")
    rider = fx(conn, "rider", "Turold of Probeshire", 35, "Male")
    lead = fx(conn, "leader", "Count Ranulf of Probeshire", 50, "Male")
    import json as _json
    orig = one(conn, "MATCH (g:GameState) RETURN g.journeys")
    blob = [
        {"v": 2, "char_id": lead, "char_name": "Count Ranulf", "kind": "npc_visit",
         "from": "loc_a", "to": "loc_b", "path": [], "minutes_total": 600,
         "minutes_done": 60,
         "party": {"leader": lead, "companions": [], "guards": [rider],
                   "wounded": []},
         "visit": {"leader": lead, "guards": [rider], "home_locs": {},
                   "beds": {}}},
        {"char_id": rider, "char_name": "Turold", "from": "loc_a", "to": "loc_b",
         "path": [], "minutes_total": 100, "minutes_done": 5},
    ]
    conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                 {"j": _json.dumps(blob)})
    dth.kill(conn, rider, "road", at_minute=389006 * 1440)
    after = _json.loads(one(conn, "MATCH (g:GameState) RETURN g.journeys")[0])
    v2 = next((j for j in after if j.get("v") == 2), None)
    check("guard struck from party",
          v2 is not None and rider not in (v2["party"]["guards"] or []))
    check("legacy row dropped",
          not any(j.get("char_id") == rider for j in after))
    dth.kill(conn, lead, "road", at_minute=389006 * 1440 + 60)
    after2 = _json.loads(one(conn, "MATCH (g:GameState) RETURN g.journeys")[0])
    check("dead leader dissolves journey",
          not any(j.get("v") == 2 and (j.get("party") or {}).get("leader") == lead
                  for j in after2))
    conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                 {"j": (orig[0] if orig else "") or ""})


def pick_fort(conn):
    """A fort with real structures + castle pools (drama_probe's criterion)."""
    from db.schedule_model import build_castle_pools
    best, best_n = None, 0
    for fid, in rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                           "RETURN f.id"):
        n = rows(conn,
                 "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                 "<-[:LOCATED_IN]-(c:Character) "
                 "WHERE b.type = 'Structure' RETURN count(c)", {"f": fid})[0][0]
        if n > best_n:
            try:
                if build_castle_pools(conn, fid)[0]:
                    best, best_n = fid, n
            except Exception:
                continue
    return best


def s11_narrative(conn, f):
    print("[11] narrative: enrichment, mourning, funeral, news (M2)")
    from db import drama_engine as de
    from db import death_narrative as dn

    fort = pick_fort(conn)
    if not fort:
        print("  skip (no staffed fort in this world)")
        return
    struct = one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                       "(b:LocationNode) WHERE b.type = 'Structure' "
                       "RETURN b.id", {"f": fort})[0]
    dead_cid = fx(conn, "n_dead", "Wystan of Probeshire", 62, "Male")
    wid_cid = fx(conn, "n_wid", "Maud of Probeshire", 58, "Female")
    marry(conn, dead_cid, wid_cid)
    for c in (dead_cid, wid_cid):
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->() DELETE r",
                     {"id": c})
        conn.execute("MATCH (c:Character {id: $id}), (b:LocationNode {id: $b}) "
                     "CREATE (c)-[:LOCATED_IN]->(b)", {"id": c, "b": struct})
    pid_row = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
    if pid_row:
        conn.execute("MATCH (p:Character {id: $p})-[r:HAS_MET]->"
                     "(c:Character {id: $c}) DELETE r",
                     {"p": pid_row[0], "c": dead_cid})
        conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
                     "CREATE (p)-[:HAS_MET]->(c)", {"p": pid_row[0], "c": dead_cid})

    wid_stress0 = int(one(conn, "MATCH (c:Character {id: $id}) RETURN c.stress",
                          {"id": wid_cid})[0] or 0)
    de.BUBBLE_FORT["id"] = fort
    at = de.now_abs(conn) or (389100 * 1440 + 14 * 60)
    dth.kill(conn, dead_cid, "old_age", at_minute=at)
    ev_id = f"ev_death_{dead_cid}"

    ev = one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.juiciness, e.detail",
             {"id": ev_id})
    # Fixture souls are placeholder-class: JUICE_PLACEHOLDER (4), raised
    # from the M1 mint's cap of 2 — proves the enrichment pass ran.
    check("juiciness enriched", ev is not None and int(ev[0]) == 4, str(ev))
    import json as _json
    det = _json.loads(ev[1])
    check("mourning applied flag", det.get("flags", {}).get("mourning_applied"))
    wid_stress1 = int(one(conn, "MATCH (c:Character {id: $id}) RETURN c.stress",
                          {"id": wid_cid})[0] or 0)
    check("widow grieves (+25)", wid_stress1 == min(100, wid_stress0 + 25),
          f"{wid_stress0} -> {wid_stress1}")
    check("kin memory written", one(
        conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id",
        {"id": f"mem_{ev_id}_kin_{wid_cid}"}) is not None)
    check("news_at set (HAS_MET makes it notable)",
          det.get("news_at") is not None, str(det.get("news_at")))

    fev_id = det.get("funeral_event_id")
    check("funeral scheduled", bool(fev_id), str(det.get("flags")))
    if fev_id:
        fev = one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.abs_minute, "
                        "e.state, e.detail", {"id": fev_id})
        check("funeral next morning 09:00",
              fev is not None and fev[0] % 1440 == 9 * 60
              and fev[0] // 1440 == at // 1440 + 1, str(fev and fev[0]))
        fdet = _json.loads(fev[2])
        mourners = fdet.get("mourners", [])
        check("mourners staged, widow among them",
              wid_cid in mourners and dead_cid not in mourners, str(mourners))
        if pid_row:
            check("player never a mourner", pid_row[0] not in mourners)
        # Resolve the funeral through the real advance machinery.
        de.advance_states(conn, fort, fev[0] + 200)
        fev2 = one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                   {"id": fev_id})
        check("funeral resolved", _json.loads(fev2[0]).get("flags", {})
              .get("funeral_resolved"))

    if pid_row:
        # WORD, NOT A BANNER (2026-09-23): the death is handed to the word
        # door (db/word.py) — a servant's mouth at his seat, a tied house's
        # letter far off, or nothing if no tie — and the news pass itself
        # returns no lines and writes no journal before the word is brought.
        wdet = _json.loads(one(conn, "MATCH (e:EventNode {id: $id}) "
                                     "RETURN e.detail", {"id": ev_id})[0])
        w = wdet.get("word") or {}
        check("the death is handed to the word door",
              w.get("kind") == "death"
              and w.get("state") in ("pending", "untold"), str(w))
        news = dn.world_news_for_player(conn, now_min=(det.get("news_at") or at) + 5)
        check("the news pass returns no lines (no banner)", news == [],
              str(news))
        check("no journal before the word is brought", one(
            conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id",
            {"id": f"mem_j_{pid_row[0]}_{ev_id}_news"}) is None)
    de.BUBBLE_FORT["id"] = None


def s12_lifecycle(conn, f):
    print("[12] lifecycle: daily pass, sickbeds, births (M3/M4)")
    from db import lifecycle_engine as lc

    lc.configure(conn)
    today = de.now_abs(conn) // 1440
    check("clock sane", today > 0, str(today))

    # A freshly-generated world's cursor already sits at today (daily_pass
    # would no-op and this section would fail for world-freshness, not code).
    # Rewind one day so the one-day contract is checkable on any world copy.
    st = lc._load_state(conn)
    st["day"] = today - 1
    lc._save_state(conn, st)

    n = lc.daily_pass(conn, today, [])
    check("first pass runs one day", n == 1, str(n))
    check("second pass is a no-op", lc.daily_pass(conn, today, []) == 0)

    # Illness: a doomed sickbed (the poison contract) kills at expiry, and
    # the public record says illness.
    sickman = fx(conn, "sick", "Aldwin of Probeshire", 45, "Male")
    lc.take_ill(conn, sickman, today, "probe", [])
    row = one(conn, "MATCH (c:Character {id: $id}) RETURN c.sick_until_day, "
                    "c.health", {"id": sickman})
    check("sickbed set", int(row[0]) == today + 1, str(row))
    # Epic B (the condition model): take_ill adds a sev-3 sickness, which costs
    # conditions.HP_COST_BY_SEV[3] = 20 health (80 -> 60), returned as it mends.
    check("illness bites health", int(row[1]) <= 60, str(row))
    conn.execute("MATCH (c:Character {id: $id}) SET c.sick_fate = 'doomed'",
                 {"id": sickman})
    days = lc.daily_pass(conn, today + lc.SICK_DAYS, [])
    check("catch-up runs missed days", days == lc.SICK_DAYS, str(days))
    row = one(conn, "MATCH (c:Character {id: $id}) RETURN "
                    "coalesce(c.is_dead, false), c.death_cause", {"id": sickman})
    check("doomed sickbed kills as illness", bool(row[0]) and row[1] == "illness",
          str(row))

    # Birth: a pregnancy due tomorrow delivers a deterministic child with
    # full kinship wiring, and a noble birth reshuffles the heir line.
    dad = fx(conn, "b_dad", "Lord Baldric of Probeshire", 30, "Male")
    mum = fx(conn, "b_mum", "Lady Osgith of Probeshire", 24, "Female")
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = true",
                 {"id": dad})
    marry(conn, dad, mum)
    struct = one(conn, "MATCH (b:LocationNode) WHERE b.type = 'Structure' "
                       "RETURN b.id LIMIT 1")[0]
    for c in (dad, mum):
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->() DELETE r",
                     {"id": c})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": c, "l": struct})
    title(conn, P + "t_birth", "County of Cradleshire", "Count", "Primogeniture")
    hold(conn, dad, P + "t_birth")

    birth_day = today + lc.SICK_DAYS + 1
    conn.execute("MATCH (c:Character {id: $id}) SET c.pregnant_due = $d, "
                 "c.pregnant_by = $b",
                 {"id": mum, "d": datetime.date.fromordinal(birth_day),
                  "b": dad})
    lc.daily_pass(conn, birth_day, [])

    kid = one(conn, "MATCH (m:Character {id: $m})-[:IS_PARENT_OF]->(k:Character) "
                    "RETURN k.id, k.name, k.dob", {"m": mum})
    check("child born", kid is not None, "no child")
    if kid:
        check("dob is birth day",
              kid[2] == datetime.date.fromordinal(birth_day), str(kid[2]))
        n_par = rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->"
                           "(k:Character {id: $k}) RETURN DISTINCT p.id",
                     {"k": kid[0]})
        check("both parents wired", {p[0] for p in n_par} == {dad, mum},
              str(n_par))
        loc = one(conn, "MATCH (k:Character {id: $k})-[:LOCATED_IN]->"
                        "(l:LocationNode) RETURN l.id", {"k": kid[0]})
        check("child anchored with mother", loc and loc[0] == struct, str(loc))
        heir1 = one(conn, "MATCH (h:Character)-[r:HEIR_TO {line_of_succession: 1}]"
                          "->(t:TitleNode {id: $t}) RETURN h.id",
                    {"t": P + "t_birth"})
        check("newborn stands heir", heir1 and heir1[0] == kid[0], str(heir1))
        # Replay convergence: the same (mother, due) yields the same child.
        replay_row = {"cid": mum, "name": "Lady Osgith of Probeshire",
                      "dob": datetime.date(1066 - 24, 6, 15),
                      "gender": "Female", "health": 80, "noble": False,
                      "placeholder": True, "roles": ["Resident"],
                      "sick_until": 0, "sick_fate": "",
                      "due": datetime.date.fromordinal(birth_day), "by": dad}
        lc._give_birth(conn, replay_row, birth_day, None, {})
        n_kids = rows(conn, "MATCH (m:Character {id: $m})-[:IS_PARENT_OF]->"
                            "(k:Character) RETURN DISTINCT k.id", {"m": mum})
        check("birth replay converges", len(n_kids) == 1, str(n_kids))
    cleared = one(conn, "MATCH (c:Character {id: $id}) RETURN c.pregnant_due",
                  {"id": mum})
    check("pregnancy cleared", cleared[0] is None, str(cleared))


def main():
    print("=== death engine probe (M1) ===")
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    dth.ensure_schema(conn)
    de.ensure_schema(conn)
    f = build_fixture(conn)

    s1_law_order(conn, f)
    s2_kill_basics(conn, f)
    s3_succession(conn, f)
    s4_extinction(conn, f)
    s5_resurrection_guard(conn, f)
    s6_crash_audit(conn, f)
    s7_widow_bequest(conn, f)
    s7b_inheritance_splits(conn, f)
    s8_parley_deferral(conn, f)
    s9_player_guard(conn, f)
    s10_road_scrub(conn, f)
    s11_narrative(conn, f)
    s12_lifecycle(conn, f)

    print(f"=== {PASS} passed, {FAIL} failed ===")
    del conn
    del db
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
