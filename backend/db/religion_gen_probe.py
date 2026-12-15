"""
End-to-end world-generation smoke for the religion epic (M2).

Generates a SMALL fresh world (30 counties, no enrichment) into a throwaway
dir via the real pipeline, then asserts the painted religious geography:
every title has exactly one state religion, the map holds several contiguous
faiths, every generated soul has exactly one faith, the wizard's picks win,
and households worship together.

    powershell:  $env:SOVEREIGN_WORLD_DIR = <tmp>; python religion_gen_probe.py
or just run it — it builds its own temp world dir.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label} {detail}")


PARAMS = {
    "world_name": "FaithProbe",
    "seed": 12345,
    "map": {"num_counties": 30, "num_duchies": 4, "num_kingdoms": 2},
    "player": {
        "first_name": "Sigurd", "gender": "Male", "age": 30,
        "religion_id": "rel_norse", "realm_religion_id": "rel_sunni",
        "ruler_tier": "Count", "capital_name": "Probeholm",
        "marital_status": "married",
    },
    "enrich": False,
    # No painter: a probe forge that paints its intro cast borrows whatever
    # ComfyUI is up on :8188 and blew the runner's timeout under load
    # (2026-09-28) — faces are not what this probe checks.
    "portraits": False,
    "world_faith_mix": "historical",
}


def main():
    world_dir = tempfile.mkdtemp(prefix="faithprobe_")
    os.makedirs(os.path.join(world_dir, "gen"), exist_ok=True)
    params_path = os.path.join(world_dir, "params.json")
    with open(params_path, "w", encoding="utf-8") as f:
        json.dump(PARAMS, f)

    env = dict(os.environ)
    env["SOVEREIGN_WORLD_DIR"] = world_dir
    env["SOVEREIGN_NO_LLM"] = "1"
    # THE INTERPRETER ALREADY RUNNING THIS, never a path built from __file__.
    # `BACKEND/.venv/Scripts/python.exe` does not exist in a WORKTREE — there is
    # no venv there by law (junctioning one in destroys the real one) — so from
    # a worktree this spawn died on CreateProcess with a bare
    # "FileNotFoundError: [WinError 2]" naming nothing, before the probe could
    # print its summary line, and run_probes read that as a CRASH. run_probes
    # already resolves the MAIN checkout's venv and runs us under it, so
    # sys.executable is that interpreter and is right from either checkout.
    python = sys.executable
    print(f"generating probe world in {world_dir} ...")
    proc = subprocess.run(
        [python, "-u", os.path.join(HERE, "population_engine.py"),
         "--params", params_path],
        cwd=HERE, env=env, capture_output=True, text=True, timeout=540)
    if proc.returncode != 0:
        print(proc.stdout[-4000:])
        print(proc.stderr[-4000:])
        check("world generation succeeds", False, f"rc={proc.returncode}")
        print(f"\n{PASS} passed, {FAIL} failed")
        sys.exit(1)
    check("world generation succeeds", True)
    for line in proc.stdout.splitlines():
        if "[faith]" in line:
            print(f"  gen: {line.strip()}")

    import kuzu
    db = kuzu.Database(os.path.join(world_dir, "world.kuzu"))
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        res = conn.execute(q, p or {})
        out = []
        while res.has_next():
            out.append(res.get_next())
        return out

    bare = rows("MATCH (t:TitleNode) WHERE NOT EXISTS "
                "{ MATCH (t)-[:STATE_RELIGION]->(:ReligionNode) } RETURN t.id")
    check("every title has a state religion", not bare,
          f"{len(bare)} bare: {bare[:4]}")
    multi = rows("MATCH (t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
                 "WITH t, count(r) AS n WHERE n > 1 RETURN t.id, n")
    check("no title has two state religions", not multi, str(multi[:4]))

    county_faiths = rows("MATCH (t:TitleNode {tier: 'Count'})-[:STATE_RELIGION]->"
                         "(r:ReligionNode) RETURN t.id, r.id")
    distinct = {r[1] for r in county_faiths}
    check("30-county map holds 4+ faiths", len(distinct) >= 4, str(distinct))

    faithless = rows("MATCH (c:Character) WHERE NOT EXISTS "
                     "{ MATCH (c)-[:FOLLOWS_RELIGION]->(:ReligionNode) } "
                     "RETURN c.id, c.name, c.roles")
    check("every generated soul has a faith", not faithless,
          f"{len(faithless)}: {[(r[1], r[2]) for r in faithless[:4]]}")
    if faithless:
        where = rows(
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE NOT EXISTS { MATCH (c)-[:FOLLOWS_RELIGION]->(:ReligionNode) } "
            "RETURN l.id, l.type, l.name, count(c) ORDER BY count(c) DESC LIMIT 8")
        for r in where:
            print(f"    faithless at: {r}")
    twofaithed = rows("MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                      "WITH c, count(r) AS n WHERE n > 1 RETURN c.id, n")
    check("no soul has two open faiths", not twofaithed, str(twofaithed[:4]))

    player = rows("MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                  "WHERE list_contains(c.roles, 'Player') RETURN r.id")
    check("player keeps the wizard's faith (Norse)",
          player and player[0][0] == "rel_norse", str(player))
    from db import lieges as _lieges
    _lg = _lieges.player_liege(conn)  # derived from the title chain
    liege = rows("MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                 "RETURN r.id", {"id": _lg}) if _lg else []
    check("liege keeps the realm faith (Sunni)",
          liege and liege[0][0] == "rel_sunni", str(liege))
    tp = rows("MATCH (t:TitleNode {id: 'title_player'})-[:STATE_RELIGION]->"
              "(r:ReligionNode) RETURN r.id")
    check("player county state religion is the player's",
          tp and tp[0][0] == "rel_norse", str(tp))
    tl = rows("MATCH (t:TitleNode {id: 'title_liege'})-[:STATE_RELIGION]->"
              "(r:ReligionNode) RETURN r.id")
    check("liege realm state religion is the realm faith",
          tl and tl[0][0] == "rel_sunni", str(tl))

    # the land's law follows the land's faith (M9)
    from db import religion_catalog as cat
    pl = rows("MATCH (t:TitleNode {id: 'title_player'}) RETURN t.succession_law")
    check("player title law follows Norse doctrine",
          pl and pl[0][0] == cat.doctrine("rel_norse", "succession_law"),
          str(pl))
    mismatched = []
    for tid, law, rid in rows(
            "MATCH (t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
            "RETURN t.id, t.succession_law, r.id"):
        if law != cat.doctrine(rid, "succession_law", law):
            mismatched.append((tid, law, rid))
    check("every title's law matches its faith's doctrine",
          not mismatched, str(mismatched[:3]))

    # households worship together: every MARRIED_TO placeholder pair shares faith
    mixed = rows(
        "MATCH (a:Character)-[:MARRIED_TO]->(b:Character), "
        "(a)-[:FOLLOWS_RELIGION]->(ra:ReligionNode), "
        "(b)-[:FOLLOWS_RELIGION]->(rb:ReligionNode) "
        "WHERE a.is_placeholder = true AND ra.id <> rb.id RETURN a.id, ra.id, rb.id")
    check("households worship together", not mixed, str(mixed[:4]))

    # contiguity sanity: the modal faith holds a plurality (homelands, not
    # noise). The map generator lands well under the requested county target
    # (water eats some), so scale the bar to what actually exists.
    counts = {}
    for _, rid in county_faiths:
        counts[rid] = counts.get(rid, 0) + 1
    n_real = sum(counts.values())
    top = max(counts.values()) if counts else 0
    check(f"faiths form homelands (modal holds >= {max(3, n_real // 6)} of {n_real})",
          top >= max(3, n_real // 6), str(counts))

    if FAIL == 0:
        shutil.rmtree(world_dir, ignore_errors=True)
    else:
        print(f"world kept for autopsy: {world_dir}")
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
