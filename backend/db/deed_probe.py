"""
Deed-engine probe - what is left after the free-text solo deed box was retired.

THE BOX IS GONE (user decision, 2026-10-06): the lord's typed free-text deed
(core/solo.ts -> POST /api/solo/act -> deed_engine.resolve_deed, reading his
words with act_engine.try_prose_act, the take matcher and the LLM referee) was
the last lane on which prose changed the world. This probe used to pin that box
end to end: the understudy's keyword resolution, the ledger clamps, the endpoint
contract (409 mid-parley, 422 empty), sneak surviving a deed, the keyed dice, the
120-minute cap and pastime handoff, the witnessed-deed event, the take
short-circuit and the retired prose door lane. Every one of those checks pinned
the box and went with it. The behaviours a chip still reaches (take, drink,
posture, doors, sleep) are pinned by their own probes (action_surfaces_probe,
act_probe, door_probe, trespass_probe, pastime_probe).

What it pins now:
  1. DECAY   - affect.daily_decay's once-a-day cursor lives in the SAVE
               (GameState.affect_decay_day). These two checks lived here because a
               deed's tick was the first thing to cross a day pass; the behaviour
               is the affect engine's, not the box's, and pastime_probe's drift
               arithmetic leans on it.
  2. RETIRED - the box is not quietly coming back: no route, no resolver, no
               referee and no free-text matchers on the server; no client file, no
               BackendAPI call and no "Do something" menu row on the client. The
               PRIVATE HOUR's machinery (no door in front of it - see
               docs/OPEN_ITEMS.md, "Deeds that lost their only door with the solo
               box") is still there.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\deed_probe.py
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

BACKEND = os.path.join(os.path.dirname(__file__), "..")
REPO = os.path.abspath(os.path.join(BACKEND, ".."))


def _src_db():
    """The world to copy from. `worlds/legacy` was hardcoded and has not
    existed in this checkout for a long time, so the whole probe died at
    setup with "Table Character does not exist" — a dead probe reads exactly
    like a passing one until you run it. Fall through to the active world,
    then to any world at all; still overridable for a specific save."""
    env = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env:
        return env
    worlds = os.path.join(BACKEND, "worlds")
    legacy = os.path.join(worlds, "legacy", "world.kuzu")
    if os.path.exists(legacy):
        return legacy
    try:
        import json
        with open(os.path.join(worlds, "active_world.json"),
                  encoding="utf-8") as fh:
            wid = json.load(fh).get("world_id")
        if wid and os.path.exists(os.path.join(worlds, wid, "world.kuzu")):
            return os.path.join(worlds, wid, "world.kuzu")
    except Exception:
        pass
    for name in sorted(os.listdir(worlds) if os.path.isdir(worlds) else []):
        cand = os.path.join(worlds, name, "world.kuzu")
        if os.path.exists(cand):
            return cand
    return legacy   # nothing to run against; the copy below reports it


SRC_DB = _src_db()
# Scratch lives in the per-probe dir the runner hands out
# (SOVEREIGN_PROBE_WORK_DIR), so parallel jobs and concurrent runs never
# share it and a green run leaves no litter behind.
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or os.path.dirname(__file__), "deed_probe_tmp")

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def fresh_world(tag):
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    return dst


def open_world(path):
    db = kuzu.Database(path)
    return db, kuzu.Connection(db)


def close_world(db, conn):
    try:
        conn.close()
    except Exception:
        pass
    try:
        db.close()
    except Exception:
        pass


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def stat(conn, pid, key):
    return rows(conn, f"MATCH (c:Character {{id: $id}}) RETURN c.{key}",
                {"id": pid})[0][0] or 0


def set_stat(conn, pid, key, val):
    conn.execute(f"MATCH (c:Character {{id: $id}}) SET c.{key} = $v",
                 {"id": pid, "v": int(val)})


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


def _code(src):
    """The source with its comment lines dropped: a retired name may still be
    spoken of in a comment that says why it is gone."""
    return "\n".join(ln for ln in src.splitlines()
                     if not ln.lstrip().startswith("#"))


def main():
    print(f"source world: {SRC_DB}")
    db, conn = open_world(fresh_world("deed"))
    try:
        prow = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                          "RETURN c.id, c.name")[0]
        pid = prow[0]

        conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo', "
                     "g.current_time = 600")
        set_stat(conn, pid, "piety", 50)
        set_stat(conn, pid, "stress", 40)

        # ---- 1. DECAY ------------------------------------------------------
        # A RESTART DOES NOT SLEEP THE DAY OFF AGAIN (2026-09-22). The first
        # tick of every session — this probe's included, a probe IS a restart —
        # took a night's stress off every soul ("stress landed" read 35, not 38,
        # parked in the baseline for weeks), because affect.daily_decay kept its
        # once-a-day cursor only in memory. The cursor lives in the save now
        # (GameState.affect_decay_day); pin both halves of that.
        from db import affect as _affect
        _today = rows(conn, "MATCH (g:GameState) "
                            "RETURN g.current_date")[0][0].toordinal()
        conn.execute("MATCH (g:GameState) SET g.affect_decay_day = $d",
                     {"d": _today})
        _affect._DECAY_ORD = None          # a fresh process remembers nothing
        _affect.daily_decay(conn, _today)
        check("decay: a restart does not sleep today off again",
              stat(conn, pid, "stress") == 40)
        _affect._DECAY_ORD = None
        _affect.daily_decay(conn, _today + 1)
        check("decay: the next night still takes the edge off",
              stat(conn, pid, "stress") < 40)
    finally:
        close_world(db, conn)

    # ---- 2. RETIRED: the free-text solo deed box is gone --------------------
    # Pure source and attribute checks; no world needed. Comment lines are
    # dropped before a name is searched for, so a note saying why a thing was
    # removed does not count as the thing.
    import act_engine
    import deed_engine

    gone_from_deed_engine = (
        "resolve_deed", "classify_deed", "post_solo_act", "SoloActRequest",
        "router", "_match_item_take", "run_deed_resolution",
        "evaluate_npc_reaction", "_mint_deed_event", "_apply_stat_effects",
        "_apply_deed_needs", "_resolve_understudy", "_understudy_needs",
        "_parse_tended", "_DEED_SYS", "_DEED_CLASSIFY_SYS", "DEED_TIME_CAP")
    check("retired: deed_engine carries no free-text deed lane",
          not any(hasattr(deed_engine, n) for n in gone_from_deed_engine),
          str([n for n in gone_from_deed_engine if hasattr(deed_engine, n)]))
    check("retired: the act lane no longer reads typed prose "
          "(try_prose_act is gone)",
          not hasattr(act_engine, "try_prose_act"))
    check("retired: the private hour's machinery is kept, door-less",
          callable(getattr(deed_engine, "_spend_private_hour", None))
          and callable(getattr(deed_engine, "release_fill_for", None))
          and deed_engine.release_fill_for(60) == (30, -8, True))

    main_code = _code(_read("backend", "main.py"))
    check("retired: main.py mounts no deed route and calls no resolve_deed",
          "/api/solo/act" not in main_code
          and "deed_engine.router" not in main_code
          and "resolve_deed" not in main_code)
    check("retired: deed_engine.py declares no route",
          "@router" not in _code(_read("backend", "deed_engine.py")))

    check("retired: the client's solo scene file is gone",
          not os.path.exists(os.path.join(REPO, "game", "src", "core",
                                          "solo.ts")))
    api_src = _read("game", "src", "net", "BackendAPI.ts")
    check("retired: BackendAPI makes no solo deed call",
          "/api/solo/act" not in api_src and "soloAction" not in api_src
          and "SoloActionPayload" not in api_src)
    tier_src = (_read("game", "src", "tiers", "InteriorTier.ts")
                + _read("game", "src", "tiers", "SettlementTier.ts"))
    check("retired: no tier opens the solo scene or offers 'Do something'",
          "openSoloScene" not in tier_src and "Do something" not in tier_src
          and "doSomething" not in tier_src)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for name in FAILED:
            print("  FAILED: " + name)
        sys.exit(1)


if __name__ == "__main__":
    main()
