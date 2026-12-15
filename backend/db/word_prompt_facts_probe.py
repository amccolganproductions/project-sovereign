"""
word_prompt_facts_probe.py - what an NPC is TOLD about another soul in the
dialogue prompt follows what it KNOWS (The Word W1, 2026-10-26).

Runs offline on a COPY of the world (imports main, no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe word_prompt_facts_probe

  A  a secret deed the speaker holds shows as "Scandalous Secret You Know"
     at ANY tier (it used to show to the inner circle only)
  B  the same deed set to 'disbelieved' is not shown
  C  a deed the speaker does not hold is not shown
  D  kin see an EXACT age (implied by the tier); a mere acquaintance an
     approximate one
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
from db import deeds  # noqa: E402
from db import familiarity as fam  # noqa: E402
from db import name_knowledge as nk  # noqa: E402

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


def facts_for(speaker, other):
    """The block about `other` only (the speaker's own profile also says
    'Exact Age', so the whole text would prove nothing)."""
    txt, _edges = main.get_known_facts_about_others(
        conn, speaker, [other], full_ids=[other["id"]])
    txt = str(txt)
    starts = [m.start() for m in re.finditer(r"^- About ", txt, re.M)]
    for i, s in enumerate(starts):
        head = txt[s:s + 200]
        if "Your Own Profile" in head:
            continue
        # SECTION 3 (the absent) now prints before SECTION 2 (KV order, 11-08):
        # take the block that is about THIS other, not merely the first one.
        if not head.startswith(f"- About {other.get('name') or ''}"):
            continue
        end = starts[i + 1] if i + 1 < len(starts) else len(txt)
        return txt[s:end]
    return ""


def q(query, p=None):
    res = conn.execute(query, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


LIVING = ("coalesce(x.is_placeholder, false) = false "
          "AND coalesce(x.is_dead, false) = false AND NOT 'Player' IN x.roles")


def cast_of(ids):
    """Full prompt dicts for these souls (fetch_characters only enriches the
    player's room unless given the scene)."""
    _pl, got = main.fetch_characters(conn, scene_ids=list(ids))
    return {n["id"]: n for n in got if "Player" not in (n.get("roles") or [])}


# --- A/B/C: a soul with a secret deed, and a speaker outside her circle ------
# Secrets are deeds now: the soul's own sentence rides its INVOLVED_IN edge,
# read by deeds.entries_bulk (what fetch_characters' secret_entries come from).
_living_all = [r[0] for r in q(
    f"MATCH (x:Character) WHERE {LIVING} RETURN x.id ORDER BY x.id")]
from db.char_query import secrets_map  # noqa: E402  (the prompt's own read)
_smap = secrets_map(conn)
_ents = {c: [e for e in (_smap.get(c) or []) if isinstance(e, dict)]
         for c in _living_all}
cand = [c for c in _living_all
        if any(isinstance(e, dict) and e.get("deed_id")
               and (e.get("text") or "").strip() for e in (_ents.get(c) or []))][:20]
print(f"[probe] souls holding a written secret deed: {len(cand)}")
others = [r[0] for r in q(
    f"MATCH (x:Character) WHERE {LIVING} RETURN x.id ORDER BY x.id LIMIT 80")]
by_id = cast_of(set(cand) | set(others))
npcs = [by_id[c] for c in sorted(by_id)]
holder, sec = None, None
for n in [by_id[c] for c in cand if c in by_id]:
    for e in (_ents.get(n["id"]) or []):
        if isinstance(e, dict) and e.get("deed_id") and (e.get("text") or "").strip():
            holder, sec = n, e
            break
    if holder:
        break
check("fixture: a soul holding a secret deed", bool(holder),
      f"cand={len(cand)} fetched={len([c for c in cand if c in by_id])}")

if holder:
    did = sec["deed_id"]
    knowers = {k[0] for k in deeds.knowers(conn, did)}
    speaker = None
    for n in npcs:
        if n["id"] == holder["id"] or n["id"] in knowers:
            continue
        if fam.tier(conn, n["id"], holder["id"]) <= 1:
            speaker = n
            break
    check("fixture: a speaker who does not hold it and is not inner circle",
          bool(speaker))
    if speaker:
        # The speaker must be able to NAME her (a masked stranger is never
        # unmasked by her secret's words - that is its own rule).
        nk.ensure_knows_name(conn, speaker["id"], holder["id"], "told", 0)
        txt = facts_for(speaker, holder)
        check("C  a deed the speaker does not hold is not shown",
              "Scandalous Secret You Know" not in txt)
        deeds.learn(conn, speaker["id"], did, "told", feel=False, queue=False)
        txt = facts_for(speaker, holder)
        check("A  a held secret shows below the inner circle",
              "Scandalous Secret You Know" in txt,
              txt[:1200] + f" | tier={fam.tier(conn, speaker['id'], holder['id'])}"
              f" via={deeds.via_of(conn, speaker['id'], did)!r}")
        if deeds.has_word_cols(conn):
            deeds.set_belief(conn, speaker["id"], did, "disbelieved", feel=False)
            txt = facts_for(speaker, holder)
            check("B  a disbelieved secret is not shown",
                  "Scandalous Secret You Know" not in txt)
        else:
            check("B  (world lacks the Word columns)", False)

# --- D: kin see an exact age; an acquaintance an approximate one -------------
kin_rows = q(
    "MATCH (x:Character)-[:IS_PARENT_OF]->(y:Character) "
    f"WHERE {LIVING} AND coalesce(y.is_placeholder, false) = false "
    "AND coalesce(y.is_dead, false) = false AND NOT 'Player' IN y.roles "
    "RETURN x.id, y.id ORDER BY x.id, y.id LIMIT 1")
kin_pair = kin_rows[0] if kin_rows else None
check("fixture: an NPC parent and child", bool(kin_pair))
if kin_pair:
    pair = cast_of(kin_pair)
    if kin_pair[0] in pair and kin_pair[1] in pair:
        txt = facts_for(pair[kin_pair[0]], pair[kin_pair[1]])
        check("D  kin are told the exact age",
              "Exact Age:" in txt or bool(re.search(r"\| Age: \d+ years old", txt)),
              txt[:600])

acq = None
for x, y in q(
        "MATCH (x:Character)-[:HAS_MET]->(y:Character) "
        f"WHERE {LIVING} AND coalesce(y.is_placeholder, false) = false "
        "AND coalesce(y.is_dead, false) = false AND NOT 'Player' IN y.roles "
        "RETURN x.id, y.id ORDER BY x.id, y.id LIMIT 400"):
    if x != y and fam.tier(conn, x, y) == 1:
        acq = (x, y)
        break
if not acq:
    # No ready-made acquaintance pair in this world: seed one (two living
    # NPCs who have met, and are neither kin nor sworn - tier 1 exactly).
    from db import acquaintance  # noqa: E402
    for i, x in enumerate(others):
        for y in others[i + 1:i + 12]:
            if fam.tier(conn, x, y) == 0 and fam.tier(conn, y, x) == 0:
                acquaintance.ensure_has_met(conn, x, y)
                if fam.tier(conn, x, y) == 1:
                    acq = (x, y)
                    break
        if acq:
            break
check("fixture: an NPC acquaintance pair (tier 1)", bool(acq))
if acq:
    pair = cast_of(acq)
    txt = facts_for(pair[acq[0]], pair[acq[1]])
    check("D  an acquaintance is told an approximate age",
          ("Approximate Age" in txt or "Age: around" in txt)
          and "Exact Age:" not in txt
          and not re.search(r"\| Age: \d+ years old", txt),
          txt[txt.find("- About", txt.find("- About") + 5):][:900]
          + f" | tier={fam.tier(conn, acq[0], acq[1])}"
          f" keys={sorted(fam.known_keys_for(conn, acq[0], [acq[1]]).get(acq[1]) or [])}")

print(f"\n=== {PASS} passed, {FAIL} failed ===")
sys.exit(0 if FAIL == 0 else 1)
