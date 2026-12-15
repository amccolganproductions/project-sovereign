"""
witness_probe.py - WITNESSES OF ONGOING SECRETS (Past as Deeds D5), through the
REAL entry points on souls minted into the world copy.

Pins:
  A. OCCURRENCE -> PARENT  two live acts of one pair share ONE parent (minted by
                  the first act, origin 'play', ongoing, its crime from law_of);
                  a world-gen incest secret becomes the parent of a new act and
                  its crime_key is law_of's, not '' (a pressed affair has
                  something to press); a kiss joins an affair, never starts one
  B. KNOWING ONLY WHAT YOU SAW  a witness of one act knows the OCCURRENCE and not
                  the affair; a second sighting writes KNOWS_DEED(parent,
                  'pieced') - which is not a reacting via; opinion drops ONCE for
                  two sightings (a betrayed spouse), not once per sighting
  C. SECRECY      the parent counts the knowers of its occurrences (5 witnesses of
                  5 acts: no secret); occurrences never list as secrets
  D. REGARD       catalogue regard for the new kinds (glad / grief by role); the
                  PLAYER as knower changes no regard
  E. COMPLICITY   abet mints ONE complicity deed per (witness, affair), the pair
                  warm to the witness ONCE; pressing the affair also cases the
                  abettor; witness_choice can land on abet
  F. THE PLAYER CAUGHT  check_caught_lord gives the servant a deed (the lord a
                  doer) and the servant never presses or bursts in
  G. THE PLAYER WITNESSING  a matter with the six choices (press disabled with no
                  crime key); both lovers and the wronged in `about`; each choice
                  does its work; the private hour is a self_pleasure deed the
                  lord may see (no MemoryNode of his)
  H. DOSSIER      "What they hide" lists only the secret whose deed the lord
                  knows; ensure_fact('secret') bridges into that deed
  I. BLAMELESS    a deed of a blameless record family is never a secret entry
  J. KUZU 10      no NULL string on the rows this adds

Runs on a COPY of the world (never the live file), through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe witness_probe
"""
import contextlib
import datetime
import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import main as m  # noqa: E402
import player_api  # noqa: E402

from db import deed_catalog  # noqa: E402
from db import deed_witness as dw  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import eyeshot  # noqa: E402
from db import familiarity as fam  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import matters  # noqa: E402
from db import probe_harness  # noqa: E402
from db import secret_store  # noqa: E402
from db import send_out  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        return fn(*a, **kw)


probe_harness.assert_single_identity()
conn = m.conn
pid = matters.player_id(conn)
if not pid:
    print("SKIP: no player character")
    sys.exit(0)

TODAY = matters._today(conn)
GAME_YEAR = datetime.date.fromordinal(TODAY).year
NOW = TODAY * 1440 + 600
_n = {"i": 0}


def soul(tag, age=30, gender="Male"):
    _n["i"] += 1
    cid = f"wp_{tag}_{_n['i']}"
    insert_placeholder_char(conn, cid, f"Name of {cid}",
                            datetime.date(GAME_YEAR - age, 3, 3), gender,
                            roles=["Resident"])
    return cid


def marry(a, b):
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:MARRIED_TO {wed: date('1060-01-01')}]->(y)",
                 {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:MARRIED_TO {wed: date('1060-01-01')}]->(y)",
                 {"a": b, "b": a})


def know_name(a, b):
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(y)",
                 {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:HAS_MET]->(y)", {"a": a, "b": b})


def edge(table, a, b, score):
    got = rows(f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character "
               f"{{id: $b}}) RETURN r.score", {"a": a, "b": b})
    if got:
        conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                     f"(y:Character {{id: $b}}) SET r.score = $s",
                     {"a": a, "b": b, "s": score})
    else:
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                     f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                     {"a": a, "b": b, "s": score})


def score(table, a, b):
    return deeds._score(conn, a, b, table)


def knows_via(cid, did):
    return deeds.via_of(conn, cid, did)


def act(a, b, hour, witnesses=(), kind="intimacy", place=""):
    """One live act of the pair at game hour `hour` of today."""
    return deeds.record_intimacy(conn, a, b, place_id=place,
                                 minute=TODAY * 1440 + hour * 60 + 5,
                                 kind=kind, witnesses=list(witnesses))


def part_of(did):
    r = rows("MATCH (d:Deed {id: $d}) RETURN d.part_of", {"d": did})
    return r[0][0] if r else None


# ===========================================================================
print("\n--- A: occurrence -> parent ---")
# ===========================================================================
A1, B1 = soul("a1"), soul("b1", gender="Female")
o1 = act(A1, B1, 8)
o2 = act(A1, B1, 11)
check("A two live acts are two deeds", o1 and o2 and o1 != o2, f"{o1} {o2}")
par = part_of(o1)
check("A each act is stamped with a parent", bool(par) and part_of(o2) == par,
      f"{par} {part_of(o2)}")
pd = deeds.get(conn, par) if par else None
check("A the parent is an ONGOING play 'intimacy' of the pair, itself no occurrence",
      bool(pd) and pd["kind"] == "intimacy" and pd["ongoing"]
      and pd["origin"] == "play" and not pd["part_of"]
      and {c for c, r in deeds.involved(conn, par) if r in ("actor", "partner")}
      == {A1, B1}, str(pd))
check("A the parent is minted at the FIRST act", pd and pd["minute"] == TODAY * 1440 + 8 * 60 + 5,
      str(pd and pd["minute"]))
check("A the parent's crime is law_of's own answer, not a blank stamp",
      pd and pd["crime_key"] == deeds.law_of(conn, "intimacy", pd["facts"],
                                             pd["county_id"], doers=[A1, B1])[0], str(pd))
check("A a third act at another hour still joins it",
      part_of(act(A1, B1, 14)) == par)

# a kiss never starts an affair, and joins one that exists
A1k, B1k = soul("a1k"), soul("b1k", gender="Female")
k = act(A1k, B1k, 9, kind="tenderness")
check("A a lone kiss between the unwed is no deed at all, or a parentless one",
      (k is None) or part_of(k) == "", str(k and part_of(k)))
kk = act(A1, B1, 15, kind="tenderness")
check("A a kiss between lovers of an open affair joins it", part_of(kk) == par)

# a world-gen secret is the parent
A2, B2 = soul("a2"), soul("b2", gender="Female")
secret_store.write(conn, A2, [{"text": "I lie with my sister.", "kind": "Incestuous",
                               "with": B2, "since": "1060", "known_to": []}])
wg = [e for e in secret_store.read(conn, A2) if e.get("with") == B2]
wg_id = wg[0]["deed_id"] if wg else ""
check("A a world-gen incest secret exists as a deed", bool(wg_id))
wd = deeds.get(conn, wg_id) if wg_id else None
check("A ...and carries a crime from law_of (incest), not ''",
      bool(wd) and wd["crime_key"] == "incest", str(wd and wd["crime_key"]))
o3 = act(A2, B2, 10)
check("A the world-gen secret becomes the parent of a new act",
      bool(o3) and part_of(o3) == wg_id, f"{o3} {part_of(o3)} vs {wg_id}")

# ===========================================================================
print("\n--- B: knowing only what you saw ---")
# ===========================================================================
SP = soul("spouse", gender="Female")
A3, B3 = soul("a3"), soul("b3", gender="Female")
marry(SP, A3)
for d_ in (A3, B3):
    edge("OPINION_OF", SP, d_, 20)
    edge("TRUST_OF", SP, d_, 20)
w1 = act(A3, B3, 8, witnesses=[SP])
parent3 = part_of(w1)
check("B the witness of one act knows the OCCURRENCE (saw)", knows_via(SP, w1) == "saw")
check("B ...and does NOT know the affair", knows_via(SP, parent3) == "",
      knows_via(SP, parent3))
op1 = score("OPINION_OF", SP, A3)
check("B the first sighting moves the betrayed heart", op1 < 20, str(op1))
w2 = act(A3, B3, 12, witnesses=[SP])
check("B a second sighting of the same pair pieces the affair together",
      knows_via(SP, parent3) == "pieced", knows_via(SP, parent3))
check("B pieced is not a reacting via", "pieced" not in deeds.REACT_VIAS)
op2 = score("OPINION_OF", SP, A3)
check("B opinion dropped ONCE for two sightings", op2 == op1, f"{op1} -> {op2}")
w3 = act(A3, B3, 16, witnesses=[SP])
check("B ...and still once for a third", score("OPINION_OF", SP, A3) == op1)
# a different soul seeing only ONE act of the same affair does not piece it
ONE = soul("one")
act(A3, B3, 18, witnesses=[ONE])
check("B one sighting by another soul pieces nothing", knows_via(ONE, parent3) == "")
# told the affair after having seen an act: no second reaction
deeds.learn(conn, SP, parent3, "told", queue=False)
check("B being told the affair after seeing it does not move the heart again",
      score("OPINION_OF", SP, A3) == op1)
line = deeds.render_known(conn, SP, deeds.get(conn, parent3), "pieced", NOW)
check("B pieced renders as an ongoing affair with no start year",
      "carrying on an affair" in line and "pieced together" in line
      and not any(str(y) in line for y in range(1000, 1100)), line)
lines = deeds.known_lines(conn, SP, present_ids=[A3], now=NOW)
check("B known_lines gives the affair once, not its acts besides",
      sum("affair" in x or "lie with" in x or "lay with" in x for x in lines) == 1,
      str(lines))

# ===========================================================================
print("\n--- C: parent secrecy counts the occurrences ---")
# ===========================================================================
A4, B4 = soul("a4"), soul("b4", gender="Female")
o = act(A4, B4, 7, witnesses=[soul("w4a")])
p4 = part_of(o)
pd4 = deeds.get(conn, p4)
check("C a liaison seen by ONE is still a secret", deeds.is_secret(conn, pd4))
ents = {e["deed_id"] for e in secret_store.read(conn, A4)}
check("C ...the parent lists in the lover's secrets, its acts do not",
      p4 in ents and o not in ents, str(ents))
for h_ in (9, 11, 13, 15):
    act(A4, B4, h_, witnesses=[soul("w4x")])
check("C 5 witnesses of 5 acts: not a secret any more", not deeds.is_secret(conn, pd4))
ents = {e["deed_id"] for e in secret_store.read(conn, A4)}
check("C ...and no longer listed as one", p4 not in ents, str(ents))
check("C secrets_of agrees", p4 not in {d["id"] for d in deeds.secrets_of(conn, A4)})
# occurrences never crowd the parent out of the newest 40
A4b, B4b = soul("a4b"), soul("b4b", gender="Female")
first = act(A4b, B4b, 1)
for dd in range(1, 4):
    for h_ in range(0, 24, 1):
        deeds.record_intimacy(conn, A4b, B4b, minute=(TODAY + dd) * 1440 + h_ * 60 + 5)
check("C the parent still lists after 70+ hourly acts",
      part_of(first) in {e["deed_id"] for e in secret_store.read(conn, A4b)})
bulk = secret_store.read_bulk(conn, [A4, A4b])
check("C entries_bulk and entries_of agree",
      [e["deed_id"] for e in bulk[A4]] == [e["deed_id"] for e in secret_store.read(conn, A4)]
      and [e["deed_id"] for e in bulk[A4b]] == [e["deed_id"] for e in secret_store.read(conn, A4b)])

# ===========================================================================
print("\n--- D: catalogue regard, and the player's heart ---")
# ===========================================================================
KNT, LRD = soul("knight"), soul("lord")
edge("OPINION_OF", KNT, LRD, 0)
spec = deed_catalog.CATALOG["knighting"]
check("D knighting is catalogued as glad for the knight", spec.regard == ("glad", "knight"))
kn_id = deeds.record(conn, "knighting", LRD, minute=NOW - 100, origin="play",
                     roles={KNT: "knight"})
deeds.learn(conn, KNT, kn_id, "told", queue=False)
check("D a ('glad', role) kind warms the soul in that role to the actor",
      score("OPINION_OF", KNT, LRD) > 0, str(score("OPINION_OF", KNT, LRD)))
JIL, JLD = soul("jilter"), soul("jilted", gender="Female")
edge("OPINION_OF", JLD, JIL, 0)
bb = deeds.record(conn, "betrothal_broken", JIL, minute=NOW - 90, origin="play",
                  roles={JLD: "jilted"})
deeds.learn(conn, JLD, bb, "told", queue=False)
check("D a ('grief', role) kind cools the soul in that role",
      score("OPINION_OF", JLD, JIL) < 0, str(score("OPINION_OF", JLD, JIL)))
BYS = soul("bystander")
edge("OPINION_OF", BYS, LRD, 5)
deeds.learn(conn, BYS, kn_id, "told", queue=False)
check("D a catalogued kind with no regard for this soul moves no heart",
      score("OPINION_OF", BYS, LRD) == 5)
# legacy kind: unchanged (a theft victim still cools)
TH, VIC = soul("thief"), soul("victim")
edge("OPINION_OF", VIC, TH, 0)
td = deeds.record(conn, "theft", TH, victim_id=VIC, minute=NOW - 50, origin="play")
deeds.learn(conn, VIC, td, "saw", queue=False)
check("D legacy kinds behave as ever (a victim cools)", score("OPINION_OF", VIC, TH) < 0)
# the player as knower
PA, PB = soul("pa"), soul("pb", gender="Female")
for tbl in ("OPINION_OF", "TRUST_OF"):
    edge(tbl, pid, PA, 11)
    edge(tbl, pid, PB, 11)
pdx = act(PA, PB, 6, witnesses=[pid])
check("D the lord saw it", knows_via(pid, pdx) == "saw")
check("D THE PLAYER'S HEART IS NEVER SCORED (no regard moved)",
      all(score(t, pid, c) == 11 for t in ("OPINION_OF", "TRUST_OF") for c in (PA, PB)))

# ===========================================================================
print("\n--- E: complicity ---")
# ===========================================================================
A5, B5 = soul("a5"), soul("b5", gender="Female")
ABT, PRS = soul("abettor"), soul("presser")
secret_store.write(conn, A5, [{"text": "I lie with my sister.", "kind": "Incestuous",
                               "with": B5, "since": "1060", "known_to": []}])
parent5 = [e for e in secret_store.read(conn, A5) if e.get("with") == B5][0]["deed_id"]
o5 = act(A5, B5, 9, witnesses=[ABT])
for d_ in (A5, B5):
    edge("OPINION_OF", d_, ABT, 0)
    edge("TRUST_OF", d_, ABT, 0)
comp = deeds.abet(conn, ABT, o5, NOW)
check("E abet mints a complicity deed", bool(comp) and deeds.get(conn, comp)["kind"] == "complicity")
check("E ...its id is the (witness, parent) hash",
      comp == f"deed_complicity_{deeds.h(f'{ABT}|{parent5}')}", comp)
cd = deeds.get(conn, comp)
check("E ...actor the witness, ref the parent, crime the parent's",
      cd["ref_id"] == parent5 and cd["crime_key"] == deeds.get(conn, parent5)["crime_key"]
      and [c for c, r in deeds.involved(conn, comp) if r == "actor"] == [ABT], str(cd))
check("E ...a beneficiary each doer",
      sorted(c for c, r in deeds.involved(conn, comp) if r == "beneficiary")
      == sorted((A5, B5)))
up = [score("OPINION_OF", d_, ABT) for d_ in (A5, B5)]
check("E both lovers' opinion of the witness rose", all(u > 0 for u in up), str(up))
again = deeds.abet(conn, ABT, o5, NOW + 5)
check("E abetting again is the same deed and warms nobody twice",
      again == comp and [score("OPINION_OF", d_, ABT) for d_ in (A5, B5)] == up
      and len(rows("MATCH (d:Deed) WHERE d.kind = 'complicity' AND d.ref_id = $r "
                   "RETURN d.id", {"r": parent5})) == 1)
# The Word W7a: press chains only an abettor whose part the presser KNOWS
# (an unknown accomplice is not charged) - so he is told of it first.
quiet(deeds.learn, conn, PRS, comp, "told", NOW + 5, feel=False, queue=False)
case = quiet(deeds.press, conn, PRS, parent5, NOW + 10)
check("E pressing the affair cases the doer", bool(case))
ab_case = rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id, k.accused_id, "
               "k.accuser_id", {"d": comp})
check("E ...and ALSO the abettor, through the same door",
      len(ab_case) == 1 and ab_case[0][1] == ABT and ab_case[0][2] == PRS, str(ab_case))
# reachable through the die
reach = set()
KN2, KP2 = soul("keen"), soul("keen2", gender="Female")
for i in range(40):
    wx = soul("wx")
    for d_ in (KN2, KP2):
        edge("OPINION_OF", wx, d_, 80)
    ox = deeds.record_intimacy(conn, KN2, KP2, minute=NOW - 3000 - i * 61)
    reach.add(deeds.witness_choice(conn, wx, deeds.get(conn, ox)))
check("E witness_choice can land on abet for a witness fond of both", "abet" in reach,
      str(reach))
frd = soul("fondone")
edge("OPINION_OF", frd, KN2, 90)
edge("OPINION_OF", frd, KP2, -50)
ow = deeds.record_intimacy(conn, KN2, KP2, minute=NOW - 9999)
w_ab = deeds._abet_weight(conn, frd, deeds.get(conn, ow), "bystander", set(), [KN2, KP2])
check("E ...fond of only ONE lover, the abet weight is nothing (MIN of both)", w_ab == 0.0)
res = dw.resolve(conn, ABT, o5, NOW, choice="abet")
check("E resolve(abet) executes it", res.get("choice") == "abet"
      and res.get("complicity") == comp, str(res))

# ===========================================================================
print("\n--- F: the player caught (check_caught_lord) ---")
# ===========================================================================
import world_clock  # noqa: E402

night = next((mi for mi in range(TODAY * 1440, TODAY * 1440 + 1440, 30)
              if world_clock.household_night_at(mi)), None)
room = rows("MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id")[0][0]
LOV, SERV = soul("lover", gender="Female"), soul("servant")
conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
             "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": pid, "r": room})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "CREATE (a)-[:IS_LOVER]->(b)", {"a": pid, "b": LOV})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "CREATE (a)-[:IS_LOVER]->(b)", {"a": LOV, "b": pid})
locs = {pid: room, LOV: room, SERV: room}
roster = [{"cid": LOV, "name": "the lover"}, {"cid": SERV, "name": "the servant"}]
got = None
if night is not None:
    got = quiet(de.check_caught_lord, conn, "wp_fort", locs, roster, pid, night)
check("F the lord is walked in on (the legacy event still fires)", bool(got), str(got))
cdeed = None
if got:
    ids = [r[0] for r in rows("MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) "
                              "WHERE d.kind = 'intimacy' RETURN d.id ORDER BY d.id",
                              {"c": SERV})]
    cdeed = ids[0] if ids else None
check("F the servant now knows a deed (saw)", bool(cdeed) and knows_via(SERV, cdeed) == "saw")
if cdeed:
    inv = {c for c, r in deeds.involved(conn, cdeed) if r in ("actor", "partner")}
    check("F ...the lord and his lover its doers", inv == {pid, LOV}, str(inv))
    picks = set()
    for i in range(30):
        s_ = soul("sv")
        deeds.learn(conn, s_, cdeed, "saw", queue=False)
        for d_ in (pid, LOV):
            edge("OPINION_OF", s_, d_, 10 + 3 * i)
        picks.add(quiet(dw.resolve, conn, s_, cdeed, night)["choice"])
    check("F an NPC witness of the lord never presses or bursts in",
          not (picks & {"press", "confront"}), str(picks))
    check("F ...and has real options (tell / leverage / abet / silent)",
          picks <= {"tell", "leverage", "abet", "silent"} and len(picks) >= 2, str(picks))
    forced = quiet(dw.resolve, conn, SERV, cdeed, night, choice="press")
    check("F a forced press of the lord's deed falls to silence",
          forced["choice"] == "silent"
          and not rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": cdeed}))
    # his crimes keep their own lanes
    pt = deeds.record(conn, "theft", pid, victim_id=VIC, minute=night, origin="play")
    check("F a theft of the lord's is still not this lane's",
          quiet(dw.resolve, conn, SERV, pt, night)["choice"] == "silent")

# ===========================================================================
print("\n--- G: the player witnessing ---")
# ===========================================================================
today = matters._today(conn)


def docket():
    return {x["id"]: x for x in quiet(matters.docket, conn, pid)}


A6, B6 = soul("a6"), soul("b6", gender="Female")
WR = soul("wronged", gender="Female")
marry(WR, A6)
for c in (A6, B6, WR):
    know_name(pid, c)
o6 = act(A6, B6, 6)
quiet(deeds.learn, conn, pid, o6, "saw", queue=False)
card = docket().get(f"deed:{o6}")
check("G a private act the lord saw is a matter", card is not None
      and card["kind"] == "witnessed_deed", str(card and card["kind"]))
if card:
    vs = {v["id"]: v for v in card["verbs"]}
    ch = {c["id"]: c for c in vs["decree"]["choices"]}
    check("G ...with the six choices, in order",
          [c["id"] for c in vs["decree"]["choices"]]
          == ["look_away", "confront", "tell", "press", "keep_secret", "use_it"],
          str(list(ch)))
    pd6 = deeds.get(conn, part_of(o6))
    check("G ...press disabled where the law names no crime (and there is none)",
          not pd6["crime_key"] and not ch["press"]["enabled"], str((pd6["crime_key"], ch["press"])))
    check("G ...about = both lovers and the wronged spouse",
          {A6, B6, WR} <= set(card["about"]), str(card["about"]))
    chips = matters.for_members(conn, pid, [B6], fresh=True)
    check("G ...the chip is offered in a talk with EITHER lover",
          any(c["id"] == f"deed:{o6}" for c in chips))
    chips = matters.for_members(conn, pid, [WR], fresh=True)
    check("G ...and with the wronged spouse",
          any(c["id"] == f"deed:{o6}" for c in chips))
    rd = matters.resolve_chip(conn, pid, B6, f"deed:{o6}", "decree", "tell")
    check("G resolve_chip carries the choice and its label",
          rd.get("ok") and rd["args"].get("choice") == "tell"
          and rd["choice_label"] == "Tell the wronged", str(rd))
    r = quiet(matters.act, conn, pid, f"deed:{o6}", "decree", {"choice": "press"})
    check("G a disabled press is refused with its reason",
          not r["ok"] and "crime" in r["reason"], str(r))
    r = quiet(matters.act, conn, pid, f"deed:{o6}", "decree", {"choice": "confront"})
    check("G confront names the doer to face and leaves the matter standing",
          r["ok"] and r["confront"]["cid"] in (A6, B6) and f"deed:{o6}" in docket(), str(r))
    r = quiet(matters.act, conn, pid, f"deed:{o6}", "decree", {"choice": "tell"})
    check("G tell: the wronged learn it 'told' (from the occurrence he saw)",
          r["ok"] and knows_via(WR, o6) == "told", str(r))
    check("G ...and the matter leaves the docket", f"deed:{o6}" not in docket())

# look away
A7, B7 = soul("a7"), soul("b7", gender="Female")
o7 = act(A7, B7, 6)
quiet(deeds.learn, conn, pid, o7, "saw", queue=False)
r = quiet(matters.act, conn, pid, f"deed:{o7}", "decree", {"choice": "look_away"})
check("G look away: it leaves the docket for good", r["ok"] and f"deed:{o7}" not in docket())
check("G ...and tells no one", not [c for c, v, _p in deeds.knowers(conn, o7)
                                    if c not in (A7, B7, pid)])

# keep their secret
A8, B8 = soul("a8"), soul("b8", gender="Female")
o8 = act(A8, B8, 6)
quiet(deeds.learn, conn, pid, o8, "saw", queue=False)
for d_ in (A8, B8):
    edge("OPINION_OF", d_, pid, 0)
r = quiet(matters.act, conn, pid, f"deed:{o8}", "decree", {"choice": "keep_secret"})
par8 = part_of(o8)
cid8 = deeds.complicity_id(pid, par8)
check("G keep their secret: the lord is the abettor of a complicity deed",
      r["ok"] and bool(deeds.get(conn, cid8))
      and [c for c, rr in deeds.involved(conn, cid8) if rr == "actor"] == [pid], str(r))
check("G ...and the pair warm to him",
      all(score("OPINION_OF", d_, pid) > 0 for d_ in (A8, B8)))
check("G ...and the matter is done", f"deed:{o8}" not in docket())

# use it
A9, B9 = soul("a9"), soul("b9", gender="Female")
o9 = act(A9, B9, 6)
quiet(deeds.learn, conn, pid, o9, "saw", queue=False)
nj = rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(x:MemoryNode) "
          "WHERE x.memory_type = 'journal' RETURN count(x)", {"c": pid})[0][0]
r = quiet(matters.act, conn, pid, f"deed:{o9}", "decree", {"choice": "use_it"})
nj2 = rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(x:MemoryNode) "
           "WHERE x.memory_type = 'journal' RETURN count(x)", {"c": pid})[0][0]
check("G use it: a line in the lord's journal, linked to the deed",
      r["ok"] and nj2 == nj + 1 and rows(
          "MATCH (x:MemoryNode) WHERE x.deed_id = $d RETURN x.id", {"d": o9}), str(r))

# press where the law names a crime: the incest parent, pieced
A10, B10 = soul("a10"), soul("b10", gender="Female")
secret_store.write(conn, A10, [{"text": "I lie with my sister.", "kind": "Incestuous",
                                "with": B10, "since": "1060", "known_to": []}])
for c in (A10, B10):
    know_name(pid, c)
oa, ob = act(A10, B10, 6), act(A10, B10, 9)
quiet(deeds.learn, conn, pid, oa, "saw", queue=False)
quiet(deeds.learn, conn, pid, ob, "saw", queue=False)
p10 = part_of(oa)
check("G the lord pieced the affair together", knows_via(pid, p10) == "pieced")
d10 = docket()
c10 = d10.get(f"deed:{p10}")
check("G ...the matter is the AFFAIR (its acts yield to it)",
      c10 is not None and f"deed:{oa}" not in d10 and f"deed:{ob}" not in d10)
if c10:
    ch10 = {c["id"]: c for c in c10["verbs"][0]["choices"]} if c10["verbs"][0]["id"] == "decree" \
        else {c["id"]: c for v in c10["verbs"] if v["id"] == "decree" for c in v["choices"]}
    check("G ...press is enabled where the law names a crime", ch10["press"]["enabled"])
    r = quiet(matters.act, conn, pid, f"deed:{p10}", "decree", {"choice": "press"})
    check("G ...and presses it (a case now stands)", r["ok"] and r.get("case_id"), str(r))
# the Accuse lane
A11, B11 = soul("a11"), soul("b11", gender="Female")
o11 = act(A11, B11, 6)
quiet(deeds.learn, conn, pid, o11, "saw", queue=False)
import justice_api  # noqa: E402

acc = quiet(justice_api.accusable_deeds, conn, pid, [B11])
row11 = next((x for x in acc if x["deed_id"] == o11), None)
check("G accusable_deeds lists it for either lover, press disabled",
      row11 is not None and row11["pressable"] is False, str(row11))
check("G ...and accuse refuses it",
      not quiet(justice_api.accuse, conn, pid, B11, o11)["ok"])

# the private hour
SOLO, SEER = soul("solo"), soul("seer")
before = rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(x:MemoryNode) RETURN count(x)",
              {"c": pid})[0][0]
quiet(send_out.record_witnessing, conn, room, SOLO, "the soul",
      [{"cid": SEER, "name": "the seer"}, {"cid": pid, "name": "the lord", "player": True}],
      NOW + 20)
sp = [r[0] for r in rows("MATCH (d:Deed) WHERE d.kind = 'self_pleasure' AND d.place_id = $p "
                         "RETURN d.id ORDER BY d.id", {"p": room})]
check("G the private hour seen is a solo self_pleasure deed", len(sp) >= 1)
if sp:
    check("G ...the seers its witnesses, the lord one of them",
          knows_via(SEER, sp[-1]) == "saw" and knows_via(pid, sp[-1]) == "saw")
    check("G ...the doer alone is in it",
          [c for c, r in deeds.involved(conn, sp[-1])] == [SOLO])
after = rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(x:MemoryNode) RETURN count(x)",
             {"c": pid})[0][0]
check("G ...and the lord has NO MemoryNode of it", after == before, f"{before} -> {after}")
check("G ...the NPC seer has one",
      rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(x:MemoryNode) RETURN count(x)",
           {"c": SEER})[0][0] >= 1)
if sp:
    quiet(deeds.learn, conn, pid, sp[-1], "saw", queue=False)
    card = docket().get(f"deed:{sp[-1]}")
    check("G the lord seeing a private hour has a matter with a doer to face",
          card is not None and card["kind"] == "witnessed_deed" and SOLO in card["about"])

# romantic sight: the player outside the cap, no NPC memory
RA, RB = soul("ra"), soul("rb", gender="Female")
NPC1, NPC2, NPC3 = soul("n1"), soul("n2"), soul("n3")
for c in (NPC1, NPC2, NPC3, pid):
    for t in (RA, RB):
        know_name(c, t)
roomx = rows("MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id")[1][0]
locs = {RA: roomx, RB: roomx, NPC1: roomx, NPC2: roomx, NPC3: roomx, pid: roomx}


class _M:      # the minimal "main module" eyeshot reads
    witnessed_history = {}
    active_parley_members = ()


mem_before = rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(x:MemoryNode) "
                  "RETURN count(x)", {"c": pid})[0][0]
wrote = quiet(eyeshot.remember_romantic_sight, conn, _M(), roomx, RA, RB, "be_intimate",
              locs, TODAY * 1440 + 13 * 60)
sight = [r[0] for r in rows("MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) "
                            "WHERE d.kind = 'intimacy' AND d.place_id = $p RETURN d.id",
                            {"c": pid, "p": roomx})]
check("G the lord, standing there, is a witness of the sight (outside the 2-NPC cap)",
      bool(sight), f"wrote {wrote}")
check("G ...at most two NPC memories were written, none for the lord",
      wrote <= eyeshot.MAX_NAMED_WITNESSES
      and rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(x:MemoryNode) "
               "RETURN count(x)", {"c": pid})[0][0] == mem_before)

# ===========================================================================
print("\n--- H: the dossier lists per deed ---")
# ===========================================================================
S, X1, X2 = soul("hider"), soul("x1", gender="Female"), soul("x2", gender="Female")
secret_store.write(conn, S, [
    {"text": "I keep a lover in the tannery, though I am wed.", "kind": "Adulterer",
     "with": X1, "since": "1062", "known_to": []},
    {"text": "I lie with my own sister at night.", "kind": "Incestuous",
     "with": X2, "since": "1063", "known_to": []}])
ents = secret_store.read(conn, S)
check("H a soul with two secrets", len(ents) == 2, str(ents))
by_kind = {e["kind"]: e["deed_id"] for e in ents}
player_api._conn = conn
quiet(deeds.learn, conn, pid, by_kind["Adulterer"], "told", queue=False)
rows_ = player_api._soul_rows(pid, S, lambda k: False)
hide = next((r_ for r_ in rows_ if r_["key"] == "secret"), None)
check("H a told secret deed does NOT show in the dossier without the legacy flag",
      hide is None, str(hide))
quiet(deeds.learn, conn, pid, by_kind["Incestuous"], "told", queue=False)
hide = next((r_ for r_ in player_api._soul_rows(pid, S, lambda k: False)
             if r_["key"] == "secret"), None)
check("H ...nor does a second told secret deed", hide is None, str(hide))
conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
             {"c": pid, "d": by_kind["Adulterer"]})
quiet(deeds.learn, conn, pid, by_kind["Adulterer"], "saw", queue=False)
rows_ = player_api._soul_rows(pid, S, lambda k: True)
hide = next((r_ for r_ in rows_ if r_["key"] == "secret"), None)
check("H the dossier shows the secret whose deed the lord saw",
      bool(hide) and "tannery" in hide["text"], str(hide))
check("H ...and NOT the other behind the same flag",
      bool(hide) and "sister" not in hide["text"], str(hide))
conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
             {"c": pid, "d": by_kind["Incestuous"]})
quiet(deeds.learn, conn, pid, by_kind["Incestuous"], "saw", queue=False)
hide = next((r_ for r_ in player_api._soul_rows(pid, S, lambda k: True)
             if r_["key"] == "secret"), None)
check("H once he saw both, both show", bool(hide) and "tannery" in hide["text"]
      and "sister" in hide["text"])
# the bridge: ensure_fact('secret') -> the deed the claim names
S2, Y1, Y2 = soul("hider2"), soul("y1", gender="Female"), soul("y2", gender="Female")
secret_store.write(conn, S2, [
    {"text": "I keep a lover in the tannery, though I am wed.", "kind": "Adulterer",
     "with": Y1, "since": "1062", "known_to": []},
    {"text": "I lie with my own sister at night.", "kind": "Incestuous",
     "with": Y2, "since": "1063", "known_to": []}])
e2 = {e["kind"]: e["deed_id"] for e in secret_store.read(conn, S2)}
fam.ensure_fact(conn, pid, S2, "secret", via="reckoning", minute=NOW,
                claim="she lies with her own sister at night")
check("H ensure_fact('secret') bridges into the deed the claim names",
      knows_via(pid, e2["Incestuous"]) == "told" and knows_via(pid, e2["Adulterer"]) == "",
      f"{knows_via(pid, e2['Incestuous'])!r} {knows_via(pid, e2['Adulterer'])!r}")
S3, Z1 = soul("hider3"), soul("z1", gender="Female")
secret_store.write(conn, S3, [
    {"text": "I keep a lover in the tannery, though I am wed.", "kind": "Adulterer",
     "with": Z1, "since": "1062", "known_to": []}])
fam.ensure_fact(conn, pid, S3, "secret", via="reckoning", minute=NOW, claim="")
e3 = secret_store.read(conn, S3)[0]["deed_id"]
check("H ...and with no claim, the oldest", knows_via(pid, e3) == "told")

# ===========================================================================
print("\n--- I: the blameless families are never secrets ---")
# ===========================================================================
BS, BP = soul("bs"), soul("bp", gender="Female")
fams = {}
for kind_, org in (("wedding", "annals"), ("birth", "play"), ("feast", "annals"),
                   ("funeral", "play"), ("fosterage", "annals"), ("calamity", "annals")):
    if kind_ not in deed_catalog.CATALOG:
        continue
    bd = deeds.record(conn, kind_, BS, partner_ids=[BP], facts=["kin", "married_other"],
                      origin=org, minute=NOW - 777, deed_id=f"deed_wp_bl_{kind_}")
    fams[kind_] = bd
    conn.execute("MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                 "SET r.text = 'a sentence', r.seq = 0", {"c": BS, "d": bd})
listed = {e["deed_id"] for e in secret_store.read(conn, BS)}
listed |= {e["deed_id"] for e in secret_store.read_bulk(conn, [BS, BP])[BS]}
listed |= {d["id"] for d in deeds.secrets_of(conn, BS)}
check("I deeds of the blameless families (life, bond, rite, gathering, service, "
      "calamity) never list as secrets, whatever their origin",
      len(fams) >= 3 and not (listed & set(fams.values())), f"{fams} {listed}")
check("I ...and none of them IS a secret", not any(
    deeds.is_secret(conn, deeds.get(conn, d)) for d in fams.values()))

# ===========================================================================
print("\n--- K: review fixes (dossier by deed, crime key backfill, accusations, "
      "regard, chained abettors, one card per affair) ---")
# ===========================================================================
import justice_api  # noqa: E402

# K1 - a secret learned by DEED shows in "What they hide" with no KNOWS_FACT
KS, KP = soul("ks"), soul("kp", gender="Female")
secret_store.write(conn, KS, [
    {"text": "I lie with my brother's wife by the old well.", "kind": "Adulterer",
     "with": KP, "since": "1062", "known_to": []}])
kd = secret_store.read(conn, KS)[0]["deed_id"]
player_api._conn = conn


def hide_text(cid, flag=False):
    got = next((r_ for r_ in player_api._soul_rows(pid, cid, lambda k: flag)
                if r_["key"] == "secret"), None)
    return got["text"] if got else ""


check("K1 a secret he knows by no fact and no deed shows nothing", hide_text(KS) == "")
quiet(deeds.learn, conn, pid, kd, "saw_unknown", queue=False)
check("K1 a stranger glimpsed ('saw_unknown') does not unveil it", hide_text(KS) == "")
conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
             {"c": pid, "d": kd})
quiet(deeds.learn, conn, pid, kd, "saw", queue=False)
check("K1 a secret he SAW (KNOWS_DEED, no KNOWS_FACT) shows in What they hide",
      "well" in hide_text(KS), hide_text(KS))

# K2 - strict county, affair begun with no place: the crime key comes anyway
_old_law, _old_home = deeds.county_law, deeds._home_county
deeds.county_law = lambda c_, cty: ("rid_probe", bool(cty))
deeds._home_county = lambda c_, cid_: ""
try:
    LA, LB = soul("la"), soul("lb", gender="Female")
    lo = act(LA, LB, 9)
    lpar = part_of(lo)
    check("K2 an affair begun with no county has no crime key yet",
          deeds.get(conn, lpar)["crime_key"] == "", str(deeds.get(conn, lpar)))
    quiet(deeds.affair_of, conn, LA, LB, county_id="cty_probe")
    lp = deeds.get(conn, lpar)
    want = deeds.law_of(conn, "intimacy", lp["facts"], "cty_probe", doers=[LA, LB])
    check("K2 the first placed sighting back-fills county, crime key and forum",
          lp["county_id"] == "cty_probe" and bool(want[0])
          and (lp["crime_key"], lp["forum"]) == want, f"{lp} {want}")
    deeds._home_county = lambda c_, cid_: "cty_home"
    HA, HB = soul("ha"), soul("hb", gender="Female")
    ho = act(HA, HB, 9)
    hp = deeds.get(conn, part_of(ho))
    check("K2 with no place the lovers' HOME county's law runs",
          hp["county_id"] == "cty_home" and bool(hp["crime_key"]), str(hp))

    # K3 - accusable: the partner, and not an act whose affair is pieced
    XA, XB = soul("xa"), soul("xb", gender="Female")
    for c_ in (XA, XB):
        know_name(pid, c_)
    x1, x2 = act(XA, XB, 8), act(XA, XB, 12)
    for o_ in (x1, x2):
        quiet(deeds.learn, conn, pid, o_, "saw", queue=False)
    xpar = part_of(x1)
    check("K3 two sightings piece the affair", knows_via(pid, xpar) == "pieced")
    lst = justice_api.accusable_deeds(conn, pid, [XB])
    ids_ = {r_["deed_id"]: r_ for r_ in lst}
    check("K3 accusable lists the AFFAIR against the partner of the talk",
          xpar in ids_ and ids_[xpar]["doer_id"] == XB, str(lst))
    check("K3 ...and NOT an act whose affair he holds whole",
          x1 not in ids_ and x2 not in ids_, str(list(ids_)))
    cs = quiet(deeds.press, conn, PRS, xpar, NOW + 20, against=XB)
    acc = rows("MATCH (k:CaseNode {id: $k}) RETURN k.accused_id", {"k": cs}) if cs else []
    check("K3 pressed against the partner, the case names the partner",
          bool(acc) and acc[0][0] == XB, str(acc))

    # K5 - a chained abettor's pact is learned 'told', and moves no heart
    CA, CB = soul("ca"), soul("cb", gender="Female")
    CW, CP = soul("cw"), soul("cp")
    co = act(CA, CB, 9, witnesses=[CW])
    ccomp = deeds.abet(conn, CW, co, NOW)
    edge("OPINION_OF", CP, CW, 7)
    quiet(deeds.press, conn, CP, part_of(co), NOW + 30)
    # The Word W7a: an accomplice the presser never knew of is not charged
    # and his part is not learned by the pressing (it once was, 'told').
    check("K5 an abettor the accuser never knew of is not learned by the pressing",
          bool(ccomp) and knows_via(CP, ccomp) in (None, ""), str(knows_via(CP, ccomp)))
    check("K5 ...nor charged",
          not rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": ccomp}))
    check("K5 ...and it moved no heart of the accuser", score("OPINION_OF", CP, CW) == 7)

    # K6 - keeping one act's secret keeps the affair's card off the docket
    YA, YB = soul("ya"), soul("yb", gender="Female")
    for c_ in (YA, YB):
        know_name(pid, c_)
    y1 = act(YA, YB, 6)
    quiet(deeds.learn, conn, pid, y1, "saw", queue=False)
    r = quiet(matters.act, conn, pid, f"deed:{y1}", "decree", {"choice": "keep_secret"})
    y2 = act(YA, YB, 10)
    quiet(deeds.learn, conn, pid, y2, "saw", queue=False)
    ypar = part_of(y1)
    check("K6 keep_secret on an act", r.get("ok"), str(r))
    check("K6 ...the later pieced affair (and act) bring no matter back",
          knows_via(pid, ypar) == "pieced"
          and f"deed:{ypar}" not in docket() and f"deed:{y2}" not in docket(),
          str([k for k in docket() if k.startswith("deed:")]))
finally:
    deeds.county_law, deeds._home_county = _old_law, _old_home

# K4 - a knighting recorded with the knight as ACTOR still warms him to his lord
KN, LD = soul("kn4"), soul("ld4")
edge("OPINION_OF", KN, LD, 0)
kn4 = deeds.record(conn, "knighting", KN, minute=NOW - 140, origin="play",
                   roles={LD: "lord"})
deeds.react(conn, KN, kn4)    # the actor knows it by 'did' (no new learn): react directly
check("K4 the knight (stored as actor) warms to his lord",
      score("OPINION_OF", KN, LD) > 0, str(score("OPINION_OF", KN, LD)))
check("K4 ...and the lord does not warm to the knight for it",
      score("OPINION_OF", LD, KN) == 0)

# ===========================================================================
print("\n--- J: Kuzu law 10 ---")
# ===========================================================================
for tbl, cols in (("Deed", ("kind", "place_id", "fort_id", "county_id", "crime_key",
                            "forum", "victim_id", "facts", "ref_id", "origin", "text",
                            "since_text", "part_of")),):
    bad = []
    for col in cols:
        n = rows(f"MATCH (x:{tbl}) WHERE x.{col} IS NULL RETURN count(x)")[0][0]
        if n:
            bad.append((col, n))
    check(f"J no NULL string on {tbl}", not bad, str(bad))
n = rows("MATCH (x:MemoryNode) WHERE x.deed_id IS NULL RETURN count(x)")[0][0]
check("J no NULL deed_id on MemoryNode", n == 0, str(n))

finish()
