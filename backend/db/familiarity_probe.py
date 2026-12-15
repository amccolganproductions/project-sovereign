"""
Familiarity — the ledger, the rule, and the promise that nobody is demoted.

The one pin that matters more than all the others: MONOTONICITY IS A PROMISE
ABOUT THE WORLD. Every soul the player already held close under the old rule
(kin, council, or opinion > 80 and trust > 60) must still be inner circle under
the new one. Break that and the dossier visibly forgets a lifelong friend.

Run with the game server STOPPED, on a world COPY:
    SOVEREIGN_WORLD_DIR=<copy> backend\\.venv\\Scripts\\python.exe backend\\db\\familiarity_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import familiarity as fam  # noqa: E402
from db import schema  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))

db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)
schema.ensure_migrations(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")[0][0]

# --- The OLD rule, recomputed independently BEFORE we touch anything --------
old_inner = set()
old_inner |= {r[0] for r in rows(
    # BETROTHED_TO is NOT here (wave 3, Argon F1): a promise is not family
    "MATCH (c:Character)-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|CONCUBINE_OF]"
    "-(p:Character {id: $p}) RETURN DISTINCT c.id", {"p": pid})}
old_inner |= {r[0] for r in rows(
    "MATCH (c:Character)<-[:IS_PARENT_OF]-(:Character)-[:IS_PARENT_OF]->"
    "(p:Character {id: $p}) WHERE c.id <> $p RETURN DISTINCT c.id", {"p": pid})}
old_inner |= {r[0] for r in rows(
    "MATCH (c:Character) WHERE c.council_of = $p RETURN c.id", {"p": pid})}
old_inner |= {r[0] for r in rows(
    "MATCH (c:Character)-[:HAS_MET]-(p:Character {id: $p}) "
    "MATCH (c)-[o:OPINION_OF]->(p) MATCH (c)-[t:TRUST_OF]->(p) "
    "WHERE o.score > 80 AND t.score > 60 RETURN DISTINCT c.id", {"p": pid})}
old_inner.discard(pid)
# His bonds: the lover, friend and a storied rival are seeded with the plain
# facts and the hours at every boot (2026-10-20), so none of them can stand in
# for the met stranger the earned-rule checks below need.
bonded = {r[0] for r in rows(
    "MATCH (c:Character)-[:IS_LOVER|IS_FRIEND|IS_RIVAL]-(p:Character {id: $p}) "
    "RETURN DISTINCT c.id", {"p": pid})}

made = fam.backfill(conn, now_min=0)
print(f"[probe] player {pid[:8]}: {len(old_inner)} soul(s) inner-circle under the "
      f"OLD rule; backfill wrote {made} fact(s)")

# 1. THE PROMISE ------------------------------------------------------------
demoted = [c for c in old_inner if fam.tier(conn, pid, c) < 2]
check("nobody the lord already held close is demoted by the new rule",
      not demoted, f"{len(demoted)} demoted, e.g. {demoted[:3]}")

# 2. The backfill is idempotent ---------------------------------------------
before = rows("MATCH (:Character)-[r:KNOWS_FACT]->(:Character) RETURN count(r)")[0][0]
fam.backfill(conn, now_min=0)
after = rows("MATCH (:Character)-[r:KNOWS_FACT]->(:Character) RETURN count(r)")[0][0]
check("the backfill is idempotent (a second run writes nothing)",
      before == after, f"{before} -> {after}")

# 3. The name has exactly one home ------------------------------------------
name_rows = rows("MATCH (:Character)-[r:KNOWS_FACT]->(:Character) "
                 "WHERE r.key = 'name' AND r.via <> 'claimed' RETURN count(r)")[0][0]
kin = sorted(old_inner)[0] if old_inner else None
check("`name` is NEVER a KNOWS_FACT row (KNOWS_NAME is its only home)",
      name_rows == 0, f"{name_rows} rows")
check("...yet learned_facts still reports the name it knows",
      kin is None or "name" in fam.learned_facts(conn, pid, kin))

# 4. Idempotent writes, and the graph disposes -------------------------------
if kin:
    first = fam.ensure_fact(conn, pid, kin, "age", via="said", minute=1)
    second = fam.ensure_fact(conn, pid, kin, "age", via="said", minute=2)
    check("a fact is learned once and never re-learned",
          not second, f"second write returned {second}")

# A soul with no secret cannot have confessed one, whatever a model believes.
from db import secret_store as _ss_fp  # noqa: E402
# The secrets are Deeds now (db/deeds.py): "no secret" is an empty read().
secretless = [r for r in rows(
    "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
    "RETURN c.id ORDER BY c.id LIMIT 600")
    if not _ss_fp.read(conn, r[0])][:1]
if secretless:
    s = secretless[0][0]
    wrote = fam.ensure_fact(conn, pid, s, "secret", via="said", minute=1)
    check("a soul with NO secret cannot have confessed one (the graph disposes)",
          not wrote and "secret" not in fam.learned_facts(conn, pid, s))
else:
    check("a soul with NO secret cannot have confessed one (the graph disposes)",
          True)  # vacuous: every soul in this world holds something back

check("a key outside the vocabulary is unwritable",
      not fam.ensure_fact(conn, pid, kin or pid, "shoe_size", via="said"))

# 5. The earned rule, at every boundary --------------------------------------
# A met stranger with facts but not hours, and hours but not facts.
# ORDER BY, or the cast of this probe is whatever order Kuzu happens to return —
# which differs per world, so `subject` and `teacher` below were being drawn from
# a shuffled bag and could land on the SAME soul (see the guard at `teacher`).
strangers = rows(
    "MATCH (c:Character)-[:HAS_MET]-(p:Character {id: $p}) "
    "WHERE NOT coalesce(c.is_dead, false) RETURN c.id ORDER BY c.id", {"p": pid})
subject = next((r[0] for r in strangers
                if r[0] not in old_inner and r[0] not in bonded
                and r[0] != pid), None)
if subject:
    check("a met soul with neither facts nor hours is an acquaintance",
          fam.tier(conn, pid, subject) == 1)

    # facts, but not the hours
    for k in ("age", "faith", "trade", "home", "kin", "trait"):
        fam.ensure_fact(conn, pid, subject, k, via="said", minute=1)
    n = fam.fact_count(conn, pid, subject)
    check("facts WITHOUT the hours do not make a confidant",
          n >= fam.FACTS_FOR_INNER and fam.tier(conn, pid, subject) == 1,
          f"{n} facts, {fam.minutes_together(conn, pid, subject)} min, "
          f"tier {fam.tier(conn, pid, subject)}")

    # One minute short. This probe runs against a COPY OF THE LIVE WORLD, and
    # in a world that has actually been played the lord may already have sat
    # with this soul — so adding MINUTES_FOR_INNER - 1 to a ledger that was
    # never empty overshoots and the pair is already a confidant. (Seen: 181
    # minutes where the assertion wanted 179.) Top up to exactly one short of
    # the threshold instead of assuming a pristine pair.
    _short = fam.MINUTES_FOR_INNER - 1 - fam.minutes_together(conn, pid, subject)
    if _short > 0:
        fam.note_talk(conn, pid, subject, _short, 1, 0)
    check("...and one minute short of the hours is still one minute short",
          fam.tier(conn, pid, subject) == 1,
          f"{fam.minutes_together(conn, pid, subject)} min")

    # the hour strikes
    fam.note_talk(conn, pid, subject, 1, 1, 0)
    check("facts AND hours together earn the inner circle",
          fam.tier(conn, pid, subject) == 2,
          f"{fam.fact_count(conn, pid, subject)} facts, "
          f"{fam.minutes_together(conn, pid, subject)} min")

    # 6. MONOTONICITY: drive the regard into the floor. He hates the lord now.
    for table, score in (("OPINION_OF", -100), ("TRUST_OF", -100)):
        if rows(f"MATCH (a:Character {{id: $a}})-[r:{table}]->(p:Character {{id: $p}}) "
                f"RETURN r.score", {"a": subject, "p": pid}):
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                         f"(p:Character {{id: $p}}) SET r.score = $s",
                         {"a": subject, "p": pid, "s": score})
        else:
            conn.execute(f"MATCH (a:Character {{id: $a}}), (p:Character {{id: $p}}) "
                         f"CREATE (a)-[:{table} {{score: $s}}]->(p)",
                         {"a": subject, "p": pid, "s": score})
    check("a soul who comes to HATE the lord is still known to him "
          "(you know your rival intimately)",
          fam.tier(conn, pid, subject) == 2)

    # ...and the strongbox shuts anyway.
    conn.execute("MATCH (a:Character {id: $a}), (p:Character {id: $p}) "
                 "CREATE (a)-[:IS_RIVAL]->(p)", {"a": subject, "p": pid})
    check("...but a RIVAL slams the strongbox shut (knowledge != access)",
          not fam.access(conn, pid, subject)
          and fam.tier(conn, pid, subject) == 2)
    conn.execute("MATCH (a:Character {id: $a})-[r:IS_RIVAL]->(p:Character {id: $p}) "
                 "DELETE r", {"a": subject, "p": pid})
else:
    check("a met soul with neither facts nor hours is an acquaintance", False,
          "no met non-inner soul to test with")

# 7. The hours are symmetric -------------------------------------------------
if subject:
    check("the hours read the same from either end",
          fam.minutes_together(conn, pid, subject)
          == fam.minutes_together(conn, subject, pid))

# 8. Day one: what the household knows — and what it does NOT ----------------
close = fam._close_kin_ids(conn, pid)
sworn = {r[0] for r in rows("MATCH (c:Character) WHERE c.council_of = $p RETURN c.id",
                            {"p": pid})}
if close:
    m = sorted(close)[0]
    f = fam.learned_facts(conn, pid, m)
    # Only what the graph can actually support: a soul whose sheet was never
    # written has no `like` to know, and provable() rightly refuses to invent one.
    want = {k for k in fam.PLAIN_KEYS + fam.CLOSE_KIN_KEYS
            if fam.provable(conn, m, k)}
    check("the lord's blood comes with every plain fact the graph can support "
          "(and their small things, where the soul sheet has any)",
          want <= f, f"missing {sorted(want - f)}; has {sorted(f)}")
    check("...but NOT their wound, and NOT their secret — those are confided",
          not ({"wound", "secret", "value", "goal", "never_would", "hidden_trait"} & f),
          f"leaked {sorted({'wound', 'secret', 'value', 'goal', 'never_would', 'hidden_trait'} & f)}")
    check("...and a kinsman is a confidant from the first day",
          fam.tier(conn, pid, m) == 2)
# an officer who is a party of the opening hook's affair was TOLD that secret on day one (via 'opening'): he is
# not the plain sworn officer this checks, so the world's own hook must not pick him
_told = {r[0] for r in rows("MATCH (a:Character {id: $p})-[r:KNOWS_FACT]->(b:Character) "
                            "WHERE r.via = 'opening' RETURN DISTINCT b.id", {"p": pid})}
_plain_sworn = sorted(sworn - _told)
if _plain_sworn:
    s = _plain_sworn[0]
    f = fam.learned_facts(conn, pid, s)
    check("a sworn officer comes with the plain facts only (no small things)",
          "age" in f and not ({"like", "dislike", "wound", "secret"} & f),
          f"has {sorted(f)}")

# 9. A dismissed officer keeps what he was given ------------------------------
if sworn:
    s = sorted(sworn)[0]
    conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = ''", {"id": s})
    check("a DISMISSED officer is not forgotten (the ledger outlives the office)",
          fam.tier(conn, pid, s) == 2)
    conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = $p",
                 {"id": s, "p": pid})

# 9b. Swearing a stranger in play does NOT grant automatic Inner Circle to the
# player (bug 20261120-124102); NPC lords keep their sworn-council tier-2 rule.
new_hire = next((r[0] for r in strangers
                 if r[0] not in old_inner and r[0] not in bonded
                 and r[0] not in (pid, subject)), None)
if new_hire:
    conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = $p",
                 {"id": new_hire, "p": pid})
    try:
        check("a newly sworn stranger is NOT automatic given/Inner Circle for the player",
              not fam.given(conn, pid, new_hire)
              and fam.tier(conn, pid, new_hire) == 1
              and fam.tiers_for(conn, pid, [new_hire]).get(new_hire) == 1,
              f"given={fam.given(conn, pid, new_hire)} "
              f"tier={fam.tier(conn, pid, new_hire)} "
              f"batched={fam.tiers_for(conn, pid, [new_hire]).get(new_hire)}")
    finally:
        conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = ''",
                     {"id": new_hire})

npc_sworn = rows(
    "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' "
    "AND c.council_of <> $p AND c.id <> $p "
    "RETURN c.council_of, c.id ORDER BY c.council_of, c.id LIMIT 1", {"p": pid})
if npc_sworn:
    nl, nc = npc_sworn[0]
    check("an NPC viewer STILL knows their sworn council as inner circle",
          fam.given(conn, nl, nc)
          and fam.tier(conn, nl, nc) == 2
          and fam.tiers_for(conn, nl, [nc]).get(nc) == 2,
          f"given={fam.given(conn, nl, nc)} tier={fam.tier(conn, nl, nc)}")

# 10. An NPC reads a bonded soul as inner circle (The Word W1: the warmth
# bypass is gone - NPCs reach tier 2 by kin, oath, bond or earned facts, the
# way the lord does; npc_familiarity_probe covers the rest) ------------------
npc_pair = rows(
    "MATCH (a:Character)-[:IS_FRIEND]->(b:Character) "
    "WHERE a.id <> $p AND b.id <> $p "
    "RETURN a.id, b.id ORDER BY a.id, b.id LIMIT 1", {"p": pid})
if npc_pair:
    a, b = npc_pair[0]
    check("an NPC knows a friend as inner circle (prompts keep their depth)",
          fam.tier(conn, a, b) == 2)
else:
    print("[probe] (no NPC->NPC friendship in this world to test the bond path)")

# --- The referee's lessons (M3) — scripted verdicts, no model involved -------
from db import reckoning as rk  # noqa: E402

pl_row = rows("MATCH (p:Character {id: $p}) RETURN p.name", {"p": pid})[0]
# NEVER `subject`. `forget()` below WIPES every fact the lord holds about this
# soul, and `subject` is the pair whose five earned facts and three earned hours
# the bond section at the foot of this file depends on. Both were drawn from the
# same list with no exclusion, so in any world where the first met stranger was
# not already an inner-circle soul they were the SAME PERSON: the ledger was
# wiped mid-probe, tier fell back to 1, `settle_bonds` saw a pair who did not
# know each other, and three checks about friendship failed for a reason none of
# them mentioned.
teacher = next((r[0] for r in strangers if r[0] not in (pid, subject)), None)
t_row = rows("MATCH (c:Character {id: $c}) RETURN c.name", {"c": teacher})[0]
PARTS = [{"id": pid, "name": pl_row[0], "is_player": True},
         {"id": teacher, "name": t_row[0], "is_player": False}]
LINE = [(t_row[0], "I am forty-two, and my father kept the mill at Ely.")]


def verdict(who, about, facts, quote="forty-two father mill Ely"):
    return {"deltas": [], "self": [],
            "learned": [{"who": who, "about": about, "facts": facts,
                         "quote": quote}]}


# Wipe what this pair knows, so each pin starts from nothing.
def forget():
    conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                 "(b:Character {id: $b}) DELETE r", {"a": pid, "b": teacher})


forget()
rk.score_and_apply(conn, verdict(pl_row[0], t_row[0], ["age"]), PARTS, {},
                   transcript_lines=LINE)
check("THE PLAYER LEARNS — a lesson with the player as learner is written "
      "(score_and_apply drops them as an OBSERVER; it must not drop them here)",
      "age" in fam.learned_facts(conn, pid, teacher))

forget()
rk.score_and_apply(conn, verdict(pl_row[0], t_row[0], ["age"],
                                 quote="the moon is a great cheese entire"),
                   PARTS, {}, transcript_lines=LINE)
check("a fact nobody actually SAID is dropped (the quote must be anchored)",
      "age" not in fam.learned_facts(conn, pid, teacher))

# One's own assertion teaches nothing: the player TYPES the fact, the referee
# (wrongly) files it as a lesson, and the quote anchors only in the player's
# own line — the speaker gate must drop it, or a typed guess would unlock the
# TRUE figure from the graph.
ASSERT = [(pl_row[0], "You are forty-two, are you not? And your father "
                      "kept the mill at Ely, I hear.")]
forget()
rk.score_and_apply(conn, verdict(pl_row[0], t_row[0], ["age"]), PARTS, {},
                   transcript_lines=ASSERT)
check("a quote anchored ONLY in the learner's own line is dropped "
      "(a typed assertion must not unlock the true value)",
      "age" not in fam.learned_facts(conn, pid, teacher))

# ...but the subject CONFIRMING in their own words re-anchors it: with both
# lines on the table the lesson stands.
forget()
rk.score_and_apply(conn, verdict(pl_row[0], t_row[0], ["age"]), PARTS, {},
                   transcript_lines=ASSERT + LINE)
check("the subject's own confirming words still teach (mixed anchors pass)",
      "age" in fam.learned_facts(conn, pid, teacher))

# --- Multi-item disclosure: one goal confided reveals ONE goal ---------------
# The quote rides the fact edge; disclosed_items shows only the item it
# carries. Pick a soul whose goals do not cross-match each other's words, or
# the overlap check cannot tell them apart (world-data guard, not a skip).
g_pick = None
for r in rows("MATCH (c:Character) WHERE c.id <> $p AND c.name IS NOT NULL "
              "AND size(coalesce(c.goals, [])) >= 2 "
              "AND coalesce(c.is_dead, false) = false "
              "RETURN c.id, c.name, c.goals ORDER BY c.id LIMIT 25", {"p": pid}):
    if r[0] == subject:
        continue        # this one's ledger is wiped below; not `subject`'s
    g0, g1 = fam._content_words(r[2][0]), fam._content_words(r[2][1])
    if len(g0 & g1) < 2 and len(g0) >= 2 and len(g1) >= 2:
        g_pick = r
        break
if g_pick:
    g_cid, g_name, g_goals = g_pick
    conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                 "(b:Character {id: $b}) DELETE r", {"a": pid, "b": g_cid})
    PARTS_G = [{"id": pid, "name": pl_row[0], "is_player": True},
               {"id": g_cid, "name": g_name, "is_player": False}]
    LINE_G = [(g_name, f"If you must know: {g_goals[0]}. That is all I want.")]
    rk.score_and_apply(conn, verdict(pl_row[0], g_name, ["goal"],
                                     quote=str(g_goals[0])),
                       PARTS_G, {}, transcript_lines=LINE_G)
    sub = fam.disclosed_items(conn, pid, g_cid, "goal", list(g_goals))
    check("ONE confided goal reveals ONE goal (not the whole list)",
          sub == [g_goals[0]], f"got {sub!r}")
    # A second confidence appends its quote: both items now show.
    LINE_G2 = [(g_name, f"And in truth, also this: {g_goals[1]}.")]
    rk.score_and_apply(conn, verdict(pl_row[0], g_name, ["goal"],
                                     quote=str(g_goals[1])),
                       PARTS_G, {}, transcript_lines=LINE_G2)
    sub2 = fam.disclosed_items(conn, pid, g_cid, "goal", list(g_goals))
    check("a later confidence adds its item (quotes accumulate on the edge)",
          set(sub2) == {g_goals[0], g_goals[1]}, f"got {sub2!r}")
    # Legacy edge (no stored quote) fails OPEN: the whole list, never a blank.
    conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                 "(b:Character {id: $b}) WHERE r.key = 'goal' "
                 "SET r.claim = ''", {"a": pid, "b": g_cid})
    check("a legacy edge with no quote fails open to the whole list",
          fam.disclosed_items(conn, pid, g_cid, "goal", list(g_goals))
          == list(g_goals))
else:
    check("multi-item disclosure (no distinguishable-goals soul in this world)",
          True)

forget()
rk.score_and_apply(conn, verdict(pl_row[0], t_row[0], ["shoe_size"]), PARTS, {},
                   transcript_lines=LINE)
check("a fact outside the vocabulary is dropped",
      not fam.learned_facts(conn, pid, teacher) - {"name"})

# The graph disposes: claim something of a soul who has no such thing.
forget()
barren = next((k for k in ("secret", "wound", "hidden_trait", "goal")
               if not fam.provable(conn, teacher, k)), None)
if barren:
    rk.score_and_apply(conn, verdict(pl_row[0], t_row[0], [barren]), PARTS, {},
                       transcript_lines=LINE)
    check(f"the GRAPH disposes: a {barren} that does not exist cannot be learned",
          barren not in fam.learned_facts(conn, pid, teacher))
else:
    check("the GRAPH disposes: a fact that does not exist cannot be learned",
          True)  # this soul happens to hold every kind of thing

# Non-participants are not taught.
forget()
outsider = next((r[0] for r in strangers if r[0] not in (pid, teacher)), None)
if outsider:
    o_name = rows("MATCH (c:Character {id: $c}) RETURN c.name",
                  {"c": outsider})[0][0]
    # Compare before/after: the outsider may be kin, and already carry facts the
    # lord was born knowing. What must not happen is a NEW one appearing.
    was = fam.learned_facts(conn, pid, outsider)
    rk.score_and_apply(conn, verdict(pl_row[0], o_name, ["secret", "wound"]),
                       PARTS, {}, transcript_lines=LINE)
    check("a soul who was not in the room is not learned about",
          fam.learned_facts(conn, pid, outsider) == was,
          f"gained {sorted(fam.learned_facts(conn, pid, outsider) - was)}")

# EVERY key in the vocabulary is reachable by the referee — the direct test of
# "the reckoner CAN reveal everything". Only keys this soul actually HAS.
forget()
reachable, unreachable = [], []
for key in fam.FACTS:
    if not fam.provable(conn, teacher, key):
        continue  # nothing behind it in THIS soul; not the referee's fault
    rk.score_and_apply(conn, verdict(pl_row[0], t_row[0], [key]), PARTS, {},
                       transcript_lines=LINE)
    (reachable if key in fam.learned_facts(conn, pid, teacher)
     else unreachable).append(key)
check("EVERY fact the soul actually holds is reachable by the referee "
      "(the reckoner can reveal everything)",
      not unreachable, f"unreachable: {unreachable}")
print(f"[probe] the referee reached: {', '.join(reachable)}")

forget()

# --- M5: bonds mend and break ------------------------------------------------
# Before this, the world could not MAKE a friend (IS_FRIEND was created at
# worldgen and nowhere else) and could not FORGIVE (nothing ever deleted an
# IS_RIVAL). Both ends now move.


def set_regard(a, b, opinion, trust):
    for table, score in (("OPINION_OF", opinion), ("TRUST_OF", trust)):
        if rows(f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) "
                f"RETURN r.score", {"a": a, "b": b}):
            conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                         f"(y:Character {{id: $b}}) SET r.score = $s",
                         {"a": a, "b": b, "s": score})
        else:
            conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                         f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                         {"a": a, "b": b, "s": score})


def bonded(a, b, table):
    return bool(rows(f"MATCH (x:Character {{id: $a}})-[r:{table}]-"
                     f"(y:Character {{id: $b}}) RETURN r LIMIT 1", {"a": a, "b": b}))


def unbond(a, b, table):
    for x, y in ((a, b), (b, a)):
        conn.execute(f"MATCH (p:Character {{id: $a}})-[r:{table}]->"
                     f"(q:Character {{id: $b}}) DELETE r", {"a": x, "b": y})


if subject:  # the soul we earned our way into the inner circle of, above
    unbond(pid, subject, "IS_FRIEND")
    unbond(pid, subject, "IS_RIVAL")

    # One point short of the bar is one point short.
    set_regard(subject, pid, fam.FRIEND_OPINION - 1, fam.FRIEND_TRUST)
    fam.settle_bonds(conn, pid, subject)
    check("a friendship does not form one point below the bar",
          not bonded(pid, subject, "IS_FRIEND"))

    set_regard(subject, pid, fam.FRIEND_OPINION, fam.FRIEND_TRUST)
    fam.settle_bonds(conn, pid, subject)
    check("A FRIENDSHIP FORMS — the world could not make one before today",
          bonded(pid, subject, "IS_FRIEND"))

    # A friendship survives a cooling. It dies only on a long fall.
    set_regard(subject, pid, 10, 5)
    fam.settle_bonds(conn, pid, subject)
    check("...and it survives a mere cooling (10/5 is a bad year, not an end)",
          bonded(pid, subject, "IS_FRIEND"))

    set_regard(subject, pid, fam.BREAK_OPINION, fam.BREAK_TRUST)
    fam.settle_bonds(conn, pid, subject)
    check("...but a fall all the way to nothing ends it",
          not bonded(pid, subject, "IS_FRIEND"))

    # And the knowledge is untouched by any of it.
    check("...while everything the lord LEARNED of them survives the falling-out",
          fam.tier(conn, pid, subject) == 2
          and fam.fact_count(conn, pid, subject) >= fam.FACTS_FOR_INNER)

    # Rivalry: it could never end. Now it can — but forgiveness is dear.
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_RIVAL]->(b)", {"a": subject, "b": pid})
    set_regard(subject, pid, fam.FORGIVE_OPINION - 1, fam.FORGIVE_TRUST)
    fam.settle_bonds(conn, pid, subject)
    check("a rivalry is not forgiven by drifting back toward the middle",
          bonded(pid, subject, "IS_RIVAL"))

    set_regard(subject, pid, fam.FORGIVE_OPINION, fam.FORGIVE_TRUST)
    fam.settle_bonds(conn, pid, subject)
    check("A RIVALRY CAN END — nothing in the world could forgive before today",
          not bonded(pid, subject, "IS_RIVAL"))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
