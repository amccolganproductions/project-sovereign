"""
The league admits acquaintances or higher — a rando holds no place.

The idle league is the player's story breathing around them: every league
turn is an LLM call, and a soul the player has never met spending those
turns on schemes and letters is noise the lord could not care less about.
So SPEAKING WITH the player is the entry fee, not a proximity bonus.
Strangers still live — schedules, seeded drama, canned colour — and they
earn a league place the moment the player actually talks to them. (It was
HAS_MET until the intentions epic; that edge is boot-seeded and carries no
provenance, so it let in half the shire on a technicality.)

Pins:
  1. Every soul the queue returns has SPOKEN WITH the player (or is kin,
     or sits on his council).
  2. The queue is not emptied by the gate — kin, spouse and the lord's own
     council keep their place unearned, so the home keep breathes on day
     one even before he has opened his mouth.
  3. Souls on the roster the player never met exist AND are all excluded —
     the gate is doing real work, not vacuously passing.
  4. FAVOURITES: a starred acquaintance's league score rides the ×1.5 boost
     exactly (met = entry fee, starred = priority) — and starring a STRANGER
     changes nothing: the door is not the ranking.
  5. DEFAULT STARS: the inner circle (kin, own council, trusted friends)
     is auto-starred by seed_inner_circle_stars — ONCE per soul, so the
     player's unstar survives every later sweep; and an acquaintance who
     RISES to the inner circle (opinion > 80, trust > 60) is starred by
     the next sweep.

Run with the game server STOPPED, on a world COPY:
    SOVEREIGN_WORLD_DIR=<copy> backend\\.venv\\Scripts\\python.exe backend\\db\\league_gate_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))

db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

# A copy taken from a world booted before the `starred` column shipped
# lacks it; boot applies these idempotently, so the probe does too. Then
# RESET the star ledger: a copy from a world that already seeded defaults
# would leave the boost/seeding pins measuring old state.
from db import schema  # noqa: E402
schema.ensure_migrations(conn)
conn.execute("MATCH (a:Character) SET a.starred = false, a.star_seeded = false")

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


fort, staff = pick_fort(conn)
assert fort, "no staffed fort with plan rooms found"
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
assert prow, "no player in this world"
player_id = prow[0][0]

roster = de._load_roster(conn, fort)
# The gate's own definition, recomputed independently: SPOKEN WITH, or
# family, or the lord's sworn council.
#
# The entry fee changed (intentions epic, user decision D4): HAS_MET is
# boot-seeded across the social fabric and carries no provenance, so it
# admitted people the lord had never addressed. SPOKE_WITH is written at a
# parley's close for every pair who actually spoke.
met = {r[0] for r in rows(
    "MATCH (a:Character)-[:SPOKE_WITH]-(b:Character {id: $b}) RETURN a.id",
    {"b": player_id})}
met |= {r[0] for r in rows(
    # BETROTHED_TO is NOT here (wave 3, Argon F1): a promise is not family
    "MATCH (a:Character)-[:IS_PARENT_OF|MARRIED_TO|CONCUBINE_OF]"
    "-(p:Character {id: $p}) RETURN a.id", {"p": player_id})}
met |= {r[0] for r in rows(
    "MATCH (a:Character)<-[:IS_PARENT_OF]-(:Character)-[:IS_PARENT_OF]->"
    "(p:Character {id: $p}) RETURN DISTINCT a.id", {"p": player_id})}
met |= {r[0] for r in rows(
    "MATCH (a:Character) WHERE a.council_of = $p RETURN a.id",
    {"p": player_id})}

# Mid-morning, so sleep does not empty the queue and hide the gate's work.
now_min = (de.now_abs(conn) // 1440) * 1440 + 10 * 60

league = ie.priority_queue(conn, fort, roster, player_id, {}, now_min)
league_ids = {m["cid"] for _s, m, _w in league}
strangers = {m["cid"] for m in roster if m["cid"] not in met}

print(f"[probe] fort {fort}: roster {len(roster)}, met {len(met & {m['cid'] for m in roster})}, "
      f"strangers {len(strangers)}, league {len(league)}")

check("every league place is held by someone the player has SPOKEN with",
      league_ids <= met, f"interlopers: {sorted(league_ids - met)[:3]}")
check("the gate does not empty the keep (kin and council keep their place "
      "unearned, so the home household still breathes on day one)",
      len(league) > 0)
check("the roster holds true strangers, so the gate is doing real work",
      len(strangers) > 0)
check("...and every one of them is outside the league",
      not (strangers & league_ids))

# --- Favourites: the ★ is the priority, the door stays the door -----------
# Star a league member, re-run the queue, and demand the exact ×1.5 on their
# score. Then star a stranger and demand the door still holds. The world is
# a disposable copy, but be a good guest anyway: unstar on the way out.


def set_star(cid, on):
    # ($on is unusable: ON is a Cypher keyword and kuzu's parser balks)
    conn.execute("MATCH (c:Character {id: $id}) SET c.starred = $flag",
                 {"id": cid, "flag": on})


pre = {m["cid"]: s for s, m, _w in league}
pre_rank = {m["cid"]: i for i, (_s, m, _w) in enumerate(league)}
subject = league[-1][1]["cid"] if league else None
if subject:
    # (a) The MULTIPLIER, isolated: with the standing urgency dialled to
    # zero, the star is exactly STAR_PROX on the score and nothing else.
    keep = ie.STAR_URGENCY
    ie.STAR_URGENCY = 0.0
    set_star(subject, True)
    mult_only = {m["cid"]: s for s, m, _w in
                 ie.priority_queue(conn, fort, roster, player_id, {}, now_min)}
    check("the star's proximity boost is exactly STAR_PROX on the score",
          mult_only.get(subject) is not None
          and abs(mult_only[subject] - pre[subject] * ie.STAR_PROX) < 1e-9,
          f"{pre[subject]} -> {mult_only.get(subject)}, "
          f"wanted {pre[subject] * ie.STAR_PROX}")
    check("...and nobody else's score moved (the boost is personal)",
          all(abs(mult_only[c] - s) < 1e-9 for c, s in pre.items()
              if c != subject and c in mult_only))
    ie.STAR_URGENCY = keep

    # (b) The WHOLE star, as shipped: a favourite must actually CLIMB. The
    # multiplier alone was decorative — a x1.5 on proximity cannot lift an
    # idle confidant over a stranger's +8 letter, so the star also pays a
    # standing urgency. The soak measured the difference: 20% of idle turns
    # (prox only, i.e. no change at all) vs 55% (with STAR_URGENCY).
    boosted = ie.priority_queue(conn, fort, roster, player_id, {}, now_min)
    post = {m["cid"]: s for s, m, _w in boosted}
    post_rank = {m["cid"]: i for i, (_s, m, _w) in enumerate(boosted)}
    check("a starred favourite's score strictly rises",
          post.get(subject, 0) > pre[subject],
          f"{pre[subject]} -> {post.get(subject)}")
    check("...and they CLIMB the table (the star is a lever, not a bow)",
          post_rank.get(subject, 99) < pre_rank[subject],
          f"rank {pre_rank[subject] + 1} -> {post_rank.get(subject, 99) + 1}")
    set_star(subject, False)
else:
    check("the star's proximity boost is exactly STAR_PROX on the score",
          False, "league empty — no subject to star")

rando = sorted(strangers)[0] if strangers else None
if rando:
    set_star(rando, True)
    still = ie.priority_queue(conn, fort, roster, player_id, {}, now_min)
    check("a starred STRANGER is still outside the league (met is the fee)",
          rando not in {m["cid"] for _s, m, _w in still})
    set_star(rando, False)
else:
    check("a starred STRANGER is still outside the league (met is the fee)",
          False, "no strangers on this roster")

# --- Default stars: the inner circle wears the ★ from the first day -------
# The inner circle is now whatever db/familiarity.py says it is — earned by
# what the lord has LEARNED of a soul and the hours he has spent, with kin and
# sworn men given. (It used to be "kin, council, or they like you a great deal",
# and warmth alone no longer promotes anyone: see familiarity_probe.)
from db import familiarity as fam  # noqa: E402

living = [r[0] for r in rows(
    "MATCH (a:Character) WHERE NOT coalesce(a.is_dead, false) AND a.id <> $p "
    "RETURN a.id", {"p": player_id})]
expected = {c for c, t in fam.tiers_for(conn, player_id, living).items()
            if t >= 2}

n_seeded = ie.seed_inner_circle_stars(conn)
starred_now = {r[0] for r in rows(
    "MATCH (a:Character) WHERE coalesce(a.starred, false) RETURN a.id")}
check("the sweep stars exactly the inner circle (the shared familiarity rule)",
      starred_now == expected,
      f"seeded {n_seeded}; missing {sorted(expected - starred_now)[:3]}, "
      f"extra {sorted(starred_now - expected)[:3]}")

# The player's unstar is forever: the sweep must never re-star them.
if starred_now:
    veto = sorted(starred_now)[0]
    conn.execute("MATCH (a:Character {id: $id}) SET a.starred = false",
                 {"id": veto})
    again = ie.seed_inner_circle_stars(conn)
    still_off = not rows(
        "MATCH (a:Character {id: $id}) WHERE coalesce(a.starred, false) "
        "RETURN a.id", {"id": veto})
    check("an unstarred kinsman STAYS unstarred through the next sweep",
          still_off and again == 0,
          f"re-starred={not still_off}, sweep touched {again}")
else:
    check("an unstarred kinsman STAYS unstarred through the next sweep",
          False, "nothing was seeded — no soul to veto")

# An acquaintance RISES to the inner circle — the way the game now promotes:
# by what the lord has come to KNOW of them, and the hours he has spent. (Being
# LIKED no longer promotes anyone, which is the whole point of the new rule.)
riser = next((c for c in sorted(
    {m["cid"] for m in roster} & met - expected)), None)
if riser is None and strangers:
    # An unplayed world has no non-inner acquaintance yet (only kin and council
    # start spoken-with, and both are already tier 2). Introduce one roster
    # stranger through a brief first talk so they stand at tier 1 (acquaintance)
    # before testing promotion.
    riser = sorted(strangers)[0]
    if not fam.has_met(conn, player_id, riser):
        conn.execute(
            "MATCH (p:Character {id: $p}), (a:Character {id: $a}) "
            "CREATE (p)-[:HAS_MET]->(a)",
            {"p": player_id, "a": riser})
    fam.note_talk(conn, player_id, riser, 5, 1, now_min)
if riser:
    # Ensure riser carries enough provable graph fields (>= FACTS_FOR_INNER)
    # for ensure_fact to validate when the lord learns of them below.
    if not rows("MATCH (c:Character {id: $id}) WHERE size(coalesce(c.visible_traits, [])) > 0 RETURN c.id",
                {"id": riser}):
        conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = $v",
                     {"id": riser, "v": ["Patient", "Honest"]})
    if not rows("MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.id",
                {"id": riser}):
        rel_r = rows("MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id LIMIT 1")
        if rel_r:
            conn.execute("MATCH (c:Character {id: $id}), (r:ReligionNode {id: $r}) "
                         "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                         {"id": riser, "r": rel_r[0][0]})
    warmed = 0
    for table, score in (("OPINION_OF", 95), ("TRUST_OF", 90)):
        if rows(f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                f"(p:Character {{id: $p}}) RETURN r.score",
                {"a": riser, "p": player_id}):
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                         f"(p:Character {{id: $p}}) SET r.score = $s",
                         {"a": riser, "p": player_id, "s": score})
        else:
            conn.execute(f"MATCH (a:Character {{id: $a}}), "
                         f"(p:Character {{id: $p}}) "
                         f"CREATE (a)-[:{table} {{score: $s}}]->(p)",
                         {"a": riser, "p": player_id, "s": score})
    ie.seed_inner_circle_stars(conn)
    check("ADORATION ALONE no longer promotes anyone (they like the lord; "
          "they do not KNOW him)",
          not rows("MATCH (a:Character {id: $id}) WHERE coalesce(a.starred, false) "
                   "RETURN a.id", {"id": riser}))

    for k in ("name", "age", "birthday", "faith", "trade", "home", "kin", "trait"):
        fam.ensure_fact(conn, player_id, riser, k, via="said", minute=now_min)
    fam.note_talk(conn, player_id, riser, fam.MINUTES_FOR_INNER, 12, now_min)
    ie.seed_inner_circle_stars(conn)
    rose = bool(rows(
        "MATCH (a:Character {id: $id}) WHERE coalesce(a.starred, false) "
        "RETURN a.id", {"id": riser}))
    check("...but an acquaintance the lord comes to KNOW is auto-starred",
          rose and fam.tier(conn, player_id, riser) == 2)
else:
    check("an acquaintance promoted to the inner circle is auto-starred",
          False, "no met non-inner soul on the roster to promote")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
