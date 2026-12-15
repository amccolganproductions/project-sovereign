"""Regression probe: custom-family DEAD PARENTS still anchor the lineage.

User repro (Larkhold, 2026-07-17): wizard custom family with "Father lives" /
"Mother lives" both unchecked + 3 sisters + a twin sister. The edge-injection
pass wired siblings through the anchor's parent NODES — with no parents made,
zero kin edges were written: the sisters walked the court as unmet strangers,
the twin chancellor was no twin, and the family tab was empty.

The fix generates the parents anyway, stamped dead-before-start; this probe
boots a world generated with those exact wizard choices and asserts the
lineage is real and the dead are inert.

Forges its own disposable world with the repro wizard choices before booting.
To re-run against a kept world without forging:
    $env:SOVEREIGN_GEN_DEAD_WORLD_DIR = "<gen-dead world dir>"; python db\\gen_dead_probe.py
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {label}")
    else:
        FAIL += 1
        suffix = f" {detail}" if detail else ""
        print(f"FAIL {label}{suffix}")


PARAMS = {
    "world_name": "DeadParentsProbe",
    "seed": 717,
    "map": {"num_counties": 20, "num_duchies": 2, "num_kingdoms": 1},
    "player": {
        "first_name": "Aldric",
        "gender": "Male",
        "age": 30,
        "ruler_tier": "Count",
        "capital_name": "Larkhold",
        "marital_status": "single",
        "family_preset": "custom",
        "family_custom": {
            "father": False,
            "mother": False,
            "brothers": 0,
            "sisters": 3,
            "children": 0,
            "twin": "sister",
        },
    },
    "enrich": False,
    # No painter: a probe forge that paints its intro cast borrows whatever
    # ComfyUI is up on :8188 and blew the runner's timeout under load
    # (2026-09-28) — faces are not what this probe checks.
    "portraits": False,
}


def main():
    kept_dir = os.environ.get("SOVEREIGN_GEN_DEAD_WORLD_DIR")
    if kept_dir:
        world_dir = kept_dir
        print(f"using existing probe world in {world_dir} ...")
    else:
        if os.environ.get("SOVEREIGN_WORLD_DIR"):
            world_dir = os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "gen_dead_world")
        else:
            world_dir = tempfile.mkdtemp(prefix="gendeadprobe_")
        os.makedirs(os.path.join(world_dir, "gen"), exist_ok=True)
        params_path = os.path.join(world_dir, "params.json")
        with open(params_path, "w", encoding="utf-8") as f:
            json.dump(PARAMS, f)

        env = dict(os.environ)
        env["SOVEREIGN_WORLD_DIR"] = world_dir
        env["SOVEREIGN_NO_LLM"] = "1"
        python = sys.executable
        print(f"generating probe world in {world_dir} ...")
        proc = subprocess.run(
            [python, "-u", os.path.join(HERE, "population_engine.py"),
             "--params", params_path],
            cwd=HERE, env=env, capture_output=True, text=True, timeout=540)
        if proc.returncode != 0:
            if proc.stdout:
                print(proc.stdout[-4000:])
            if proc.stderr:
                print(proc.stderr[-4000:])
            check("world generation succeeds", False, f"rc={proc.returncode}")
            print(f"\n{PASS} passed, {FAIL} failed")
            sys.exit(1)
        check("world generation succeeds", True)
        for line in proc.stdout.splitlines():
            if "[gen] wizard kin" in line:
                print(f"  gen: {line.strip()}")

    os.environ["SOVEREIGN_WORLD_DIR"] = world_dir
    os.environ["SOVEREIGN_PROBE_SRC_DB"] = os.path.join(world_dir, "world.kuzu")

    import main as m  # boots the world: migrations + HAS_MET seeding run here
    import player_api
    import portrait_engine

    def rows(q, p=None):
        res = m.conn.execute(q, p or {})
        out = []
        while res.has_next():
            out.append(res.get_next())
        return out

    pid = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id, p.name, p.dob, p.dynasty")[0]
    player_id, player_name, player_dob, player_dyn = pid

    # ---- the dead parents exist and are stamped ----
    dead = rows(
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) "
        "RETURN p.id, p.name, coalesce(p.is_dead, false), p.died_on, "
        "p.death_cause, p.gender, p.dynasty", {"id": player_id})
    check("two parents exist in the graph", len(dead) == 2)
    check("both parents are stamped dead", all(r[2] for r in dead))
    check("both carry a death date", all(r[3] is not None for r in dead))
    check("both carry a death cause", all(r[4] for r in dead))
    check("one father, one mother", {r[5] for r in dead} == {"Male", "Female"})
    check("parents carry the player's dynasty",
          all(r[6] == player_dyn for r in dead))
    check("parents are truly NAMED (no placeholder label)",
          all("Player's" not in (r[1] or "") for r in dead))
    dead_ids = {r[0] for r in dead}

    # ---- the sisters are siblings through them ----
    sibs = rows(
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}), "
        "(p)-[:IS_PARENT_OF]->(s:Character) WHERE s.id <> $id "
        "RETURN DISTINCT s.id, s.name, s.gender, s.dob", {"id": player_id})
    check("four siblings hang off the lineage (3 sisters + the twin)",
          len(sibs) == 4)
    check("all four are sisters", all(r[2] == "Female" for r in sibs))
    # AT LEAST one, not exactly one (2026-09-22, the user's ruling): the
    # ordinary siblings keep their own TWIN_CHANCE roll against every birth,
    # the anchor's included, so the chosen twin may arrive as one of triplets,
    # and that is by design. What the wizard promises is that the twin exists.
    twins = [r for r in sibs if r[3] == player_dob]
    check("the chosen twin sister shares the player's very birth",
          len(twins) >= 1)

    # ---- the family circle sees them ----
    fam = player_api._family_of(player_id)
    check("family map: 4 siblings", len(fam["Sibling"]) == 4)
    check("family map: both late parents present", len(fam["Parent"]) == 2)

    # ---- HAS_MET: sisters yes, corpses no ----
    sib_ids = {r[0] for r in sibs}
    met = {r[0] for r in rows(
        "MATCH (p:Character {id: $id})-[:HAS_MET]-(k:Character) "
        "RETURN DISTINCT k.id", {"id": player_id})}
    check("the player has MET all four sisters (boot kin seed)",
          sib_ids <= met)
    check("the player has NOT met the dead parents", not (dead_ids & met))

    # ---- the dead are inert ----
    for label, q in (
        ("no council seat", "MATCH (c:Character) WHERE c.id IN $ids AND c.council_of <> '' RETURN c.id"),
        ("no location", "MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode) WHERE c.id IN $ids RETURN c.id"),
        ("no bed", "MATCH (c:Character)-[:SLEEPS_AT]->(:LocationNode) WHERE c.id IN $ids RETURN c.id"),
        ("no opinions held", "MATCH (c:Character)-[:OPINION_OF]->(:Character) WHERE c.id IN $ids RETURN c.id"),
        ("no opinions received", "MATCH (:Character)-[:OPINION_OF]->(c:Character) WHERE c.id IN $ids RETURN c.id"),
        ("no lovers", "MATCH (c:Character)-[:IS_LOVER]-(:Character) WHERE c.id IN $ids RETURN c.id"),
        ("no memories of their own", "MATCH (c:Character)-[:HAS_MEMORY]->(:MemoryNode) WHERE c.id IN $ids RETURN c.id"),
        ("no heir slot", "MATCH (c:Character)-[:HEIR_TO]->(:TitleNode) WHERE c.id IN $ids RETURN c.id"),
    ):
        check(f"the dead are inert: {label}",
              len(rows(q, {"ids": sorted(dead_ids)})) == 0)

    check("the forge will not paint a dead parent",
          not portrait_engine.may_paint(m.conn, sorted(dead_ids)[0]))

    # ---- the living twin DID get her council seat and kin standing ----
    council = {r[0] for r in rows(
        "MATCH (c:Character) WHERE c.council_of = $id RETURN c.id",
        {"id": player_id})}
    # NOT A CHECK (2026-10-19): generate_court seats kin on a council seat by a
    # 20% roll per seat (population_engine.generate_court), so this held only
    # while seed 717's stream happened to roll it; drawing the liege's house
    # (no longer a fixed "de Valerius") shifted the stream and the dice fell
    # the other way. The lineage the repro was about is asserted above.
    print(f"  note: sisters on the player's council: {len(sib_ids & council)} "
          "(a 20%-per-seat roll, informational)")

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
