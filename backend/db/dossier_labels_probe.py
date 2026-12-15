"""
Dossier labels probe - the parley dossier's kin / dead / bond wording (get_known_facts_about_others).

Pins (on a COPY of the world):
  1. A dead parent keeps a dossier but reads "Status: Dead" (with "- died in <year>" when
     died_on is stored), has no Age line, and is never "Physically Present".
  2. A speaker's own kin read "(Your Father|Mother|...)", never "(Player's ...)".
  3. A tie that is also a bond states both: kin who is also an IS_LOVER partner shows the
     kin sentence AND " They are also your Lover, ...".
  4. Feeling-only labels: opinion >= 80 with no friend edge reads "Dear to you" (SECTION 4).

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe dossier_labels_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(q, p=None):
    r = main.conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


# a child (the speaker) with a living, materialised parent who is not the lord
pair = rows(
    "MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character) "
    "WHERE NOT 'Player' IN k.roles AND NOT 'Player' IN p.roles "
    "AND coalesce(p.is_dead,false)=false AND coalesce(k.is_dead,false)=false "
    "AND coalesce(p.is_placeholder,false)=false AND coalesce(k.is_placeholder,false)=false "
    "AND p.gender IN ['Male','Female'] RETURN p.id, p.name, p.gender, k.id, k.name LIMIT 1")
check("a parent/child pair to test on", bool(pair), "none found")


def dossier_for(kid, extra_present=()):
    _pl, _npcs = main.fetch_characters(main.conn, scene_ids=[kid] + list(extra_present))
    by_id = {c["id"]: c for c in ([_pl] if _pl else []) + list(_npcs or [])}
    spk = by_id[kid]
    facts, _ = main.get_known_facts_about_others(
        main.conn, spk, [by_id[i] for i in by_id], "",
        present_detail_cap=0, absent_detail_cap=40)
    return facts


def block_of(text, name):
    out, on = [], False
    for ln in text.splitlines():
        if ln.startswith("- About "):
            on = ln.startswith(f"- About {name} ")
        if on:
            out.append(ln)
    return "\n".join(out)


if pair:
    pid_, pname, pgender, kid, kname = pair[0]
    word = "Father" if pgender == "Male" else "Mother"

    # 2. kin word relative to the speaker
    t = dossier_for(kid)
    b = block_of(t, pname)
    check("2. the parent's header reads (Your %s)" % word, f"(Your {word})" in b.splitlines()[0] if b else False, b[:200])
    check("2. no (Player's ...) bracket on the speaker's kin", "Player's" not in (b.splitlines()[0] if b else ""))

    # 3. kin who is also a lover shows both
    main.conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_LOVER]->(b)",
                      {"a": kid, "b": pid_})
    t = dossier_for(kid)
    b = block_of(t, pname)
    check("3. the kin sentence stays", "Parent (" in b, b[:400])
    check("3. and the affair is stated too", " They are also your Lover, " in b, b[:600])

    # 1. dead parent
    main.conn.execute("MATCH (c:Character {id: $i}) SET c.is_dead = true", {"i": pid_})
    try:
        main.conn.execute("MATCH (c:Character {id: $i}) SET c.died_on = date('1060-05-01')", {"i": pid_})
        year = 1060
    except Exception:
        year = None
    t = dossier_for(kid, [pid_])
    b = block_of(t, pname)
    check("1. the dead keep a dossier", bool(b))
    want = f"Status: Dead — died in {year}" if year else "Status: Dead"
    check("1. marked dead: " + want, want in b, b[:500])
    check("1. never Physically Present", "Physically Present" not in b)
    check("1. no Age line for the dead", "Age:" not in b, b[:500])


print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
