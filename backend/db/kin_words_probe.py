"""
Kin-words probe — a soul's own kin are named as what they are to her.

THE LAW THIS PINS (2026-10-06 playtest: Thordis Hayward, mother of a son and
a daughter, spoke of "my boys" — her prompt's kin line called both "your
child"): the dialogue prompt's "Your Kin" line says son or daughter, husband
or wife, brother or sister, and keeps the plain "child" / "spouse" /
"sibling" only for a soul whose gender is not recorded.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe kin_words_probe
"""
import os

import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


import main  # noqa: E402  — boots the world copy exactly as uvicorn would


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _uuidish(n):
    return not n or (len(n) == 36 and n.count("-") == 4)


# A parent with at least one named son and one named daughter, read both edge
# conventions, never the player.
pairs = rows(
    "MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character) "
    "WHERE NOT 'Player' IN p.roles AND coalesce(p.is_dead, false) = false "
    "RETURN p.id, p.name, k.name, k.gender ORDER BY p.id, k.name")
pairs += rows(
    "MATCH (k:Character)-[:IS_CHILD_OF]->(p:Character) "
    "WHERE NOT 'Player' IN p.roles AND coalesce(p.is_dead, false) = false "
    "RETURN p.id, p.name, k.name, k.gender ORDER BY p.id, k.name")
kids = {}
for pid_, pname, kname, kg in pairs:
    if _uuidish(kname):
        continue
    kids.setdefault((pid_, pname), {}).setdefault(kname, kg)
parent = next(((p, k) for p, k in sorted(kids.items())
               if "Male" in k.values() and "Female" in k.values()), None)
check("stage: the world holds a parent with a named son and a named daughter",
      parent is not None)

# The kin line is built for the SPEAKER from the graph alone, so the line can
# be read off main's own builder without a scene: it is the same function
# run_dialogue_generation calls for every soul.
if parent:
    (p_id, p_name), children = parent


    class _Msg:
        content = ('{"thought": "t", "speech": "Aye.", "beat": "", '
                   '"acts": [], "feelings": [], "voice": "normal"}')
        reasoning_content = ""

    class _Choice:
        message = _Msg()

    class _Resp:
        choices = [_Choice()]

    SENT = []

    class _Comp:
        @staticmethod
        def create(**kw):
            SENT.append(kw)
            return _Resp()

    class _Fake:
        chat = type("C", (), {"completions": _Comp})()

    # Stand the player and the parent in one real room (as address_check_probe
    # does), so the parent is in the fetched cast with every field the
    # builder reads.
    import move_engine  # noqa: E402
    from db import noble_travel  # noqa: E402
    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
               "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    fort_id = noble_travel._fort_of(pid)
    keep_rows = rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
        {"f": fort_id})
    keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
                   keep_rows[0][0] if keep_rows else None)
    main.travel_to_room(main.TravelRequest(room_id=keep_id))
    room_id = main.character_locations.get(pid)
    main.conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
                      {"id": p_id})
    move_engine._write_both(pid, room_id)
    move_engine._write_both(p_id, room_id)
    player, npcs = main.fetch_characters(main.conn)
    npc = next((n for n in npcs if n["id"] == p_id), None)
    check("stage: the parent stands in the cast beside the player",
          npc is not None)
    if npc is None:
        npc = {"id": p_id, "name": p_name}
    try:
        main.run_dialogue_generation(_Fake, npc, [], main.conn, [player] + npcs)
    except Exception as exc:
        print(f"   (generation raised after the prompt was built: {exc!r})")
    text = "\n".join(m.get("content", "") for kw in SENT
                     for m in kw.get("messages", []))
    kin_line = next((l for l in text.splitlines() if "Your Kin:" in l), "")
    check("the prompt carries a 'Your Kin' line", bool(kin_line), kin_line[:200])
    for kname, kg in sorted(children.items()):
        want = "son" if kg == "Male" else "daughter" if kg == "Female" else "child"
        check(f"{kname} is named '(your {want})', never '(your child)' when "
              f"the gender is known",
              f"{kname} (your {want})" in kin_line
              and (want == "child" or f"{kname} (your child)" not in kin_line),
              kin_line[:300])
    # A spouse with a recorded gender is husband or wife, never "spouse".
    for sname, sg in rows(
            "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
            "RETURN DISTINCT s.name, s.gender ORDER BY s.name", {"id": p_id}):
        if _uuidish(sname) or sg not in ("Male", "Female"):
            continue
        want = "husband" if sg == "Male" else "wife"
        check(f"{sname} is named '(your {want})', never '(your spouse)'",
              f"{sname} (your {want})" in kin_line, kin_line[:300])

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    sys.exit(1)
