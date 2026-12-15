"""
world_reseed.py - a DEV TOOL (scarcity v2.4 / F12), not wired into play.

Re-seeds a COPY of a booted world under the scarcity rules, so the balance sim (and the probe
testbed) can start from a world that was not generated with them:

  * the economy state is wiped (GameState.econ_state = ''), so the next load re-seeds every county's
    industries, harbours, mines and stores under the new rules (econ.ensure_seeded);
  * every NPC title's gold is re-rolled from the new seed bands, keyed by the title id
    (finance_model.seed_gold_roll: a county 2,400-4,800d x its wealth, a duchy 7,200-14,400d, a king
    18,000-36,000d, an emperor 36,000-72,000d; ~5% of counts old money at x3, ~5% start owing a
    modest debt - an npc_debt record on the holder's top title). A player's titles are left alone;
  * the built works are cleared off every county blob (works.built / works.active), and the NPC
    rulers' memory (finance_state ruler_ai - the works in hand, the savings goals) and the NPC debt
    store are reset, so nothing stale survives the new rules;
  * and it prints what it changed.

SAFETY: it refuses the live/active world. The path must be a world.kuzu COPY under a `logs` folder
(this checkout's or the main checkout's) or under the system temp dir, and never under `worlds/`
or a game listening on :8000. Opening a Kuzu database read-write mutates it (the WAL is replayed and
folded) - which is exactly why it only ever touches a copy.

    backend\\.venv\\Scripts\\python.exe backend\\db\\world_reseed.py --world <copy>\\world.kuzu [--dry-run]

Deterministic: rolls are keyed on ids, so reseeding the same copy twice gives the same world.
"""
import argparse
import json
import os
import socket
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

_REPO = os.path.dirname(_BACKEND)


def _main_checkout(repo):
    """The main checkout when `repo` is a worktree (<main>/.claude/worktrees/<name>), else repo."""
    parts = os.path.normpath(repo).split(os.sep)
    if ".claude" in parts:
        i = parts.index(".claude")
        return os.sep.join(parts[:i]) or repo
    return repo


def _real(p):
    return os.path.normcase(os.path.realpath(p))


def _under(path, root):
    path, root = _real(path), _real(root)
    return path == root or path.startswith(root + os.sep)


def allowed_roots():
    """The only places a world may be reseeded: a logs folder of this checkout or the main one,
    or the system temp dir."""
    roots = [os.path.join(_REPO, "logs"), os.path.join(_main_checkout(_REPO), "logs"),
             tempfile.gettempdir()]
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    if work:
        roots.append(work)
    return roots


def refusal(world_path, check_port=True):
    """Why `world_path` must NOT be reseeded, or '' when it may be. Pure but for the port check."""
    if not world_path or not os.path.isfile(world_path):
        return f"{world_path!r} is not a file (give the world.kuzu COPY)"
    base = os.path.basename(world_path).lower()
    if not base.endswith(".kuzu"):
        return "the path must be a world.kuzu file"
    for bad in (os.path.join(_REPO, "worlds"), os.path.join(_main_checkout(_REPO), "worlds")):
        if _under(world_path, bad):
            return f"{world_path} is under worlds/ - that is a live save, never reseed it"
    if not any(_under(world_path, r) for r in allowed_roots()):
        return ("the world must be a COPY under logs/ or the system temp dir; "
                f"{world_path} is neither")
    if check_port:
        try:
            with socket.create_connection(("127.0.0.1", 8000), timeout=0.3):
                return "a game is listening on :8000 - stop it (the active world is locked)"
        except OSError:
            pass
    return ""


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def reseed(conn, dry_run=False, log=print):
    """Reseed the world behind `conn` (a COPY). Returns a summary dict."""
    from db import finance_engine as fe
    from db import finance_model as fm
    from db import npc_debt
    summary = {"titles_rerolled": 0, "titles_kept_player": 0, "old_money": 0, "indebted": 0,
               "gold_before": 0, "gold_after": 0, "county_blobs_cleared": 0, "works_cleared": 0,
               "econ_state_wiped": False, "by_tier": {}}

    titles, _lieges, demesne = fe._bulk_world(conn)
    state = fe._load_state(conn)
    row = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    cd = row[0][0] if row and row[0] else None
    today = (cd.date() if hasattr(cd, "date") else cd).toordinal() if cd else 0

    # 1) re-roll every NPC title's gold from the new bands, keyed by the title id
    held_by = {}
    for tid in sorted(titles):
        t = titles[tid]
        if t.get("holder"):
            held_by.setdefault(t["holder"], []).append(t)
    top_of_holder = {}
    for holder, ts in held_by.items():
        top_of_holder[holder] = max(ts, key=lambda x: (fe._TIER_ORDER.get(x["tier"], 0), x["id"]))["id"]
    new_debts = {}
    for tid in sorted(titles):
        t = titles[tid]
        if t.get("is_player"):
            summary["titles_kept_player"] += 1
            continue
        mult = fe._county_wealth_mult(demesne[tid]) if tid in demesne else 1.0
        gold, debt = fm.seed_gold_roll(tid, t["tier"], mult)
        summary["gold_before"] += int(t["gold"])
        summary["gold_after"] += gold
        summary["titles_rerolled"] += 1
        bt = summary["by_tier"].setdefault(t["tier"], [0, 0])
        bt[0] += 1
        bt[1] += gold
        if t["tier"] == "Count":
            if fm._seed_h01(f"seed_variance|{tid}") < fm.SEED_OLD_MONEY_SHARE:
                summary["old_money"] += 1
        if debt and t.get("holder"):
            new_debts[top_of_holder.get(t["holder"], tid)] = (
                new_debts.get(top_of_holder.get(t["holder"], tid), 0) + debt)
        if not dry_run:
            conn.execute("MATCH (x:TitleNode {id: $i}) SET x.gold = $g", {"i": tid, "g": int(gold)})

    # 2) the NPC debt store and the rulers' memory start clean; the keyed few start owing
    if not dry_run:
        state["npc_debt"] = {}
        state["npc_debt_log"] = []
        state.pop("npc_debt_month", None)
        state["ruler_ai"] = {}
        state["npc_ai_log"] = []
        state["works_week"] = {}
        for tid, owed in sorted(new_debts.items()):
            rec = npc_debt._new_rec()
            rec["d"] = int(owed)
            rec["since"] = int(today)
            rec["status"] = npc_debt.INDEBTED
            state["npc_debt"][tid] = rec
        fe._save_state(conn, state)
    summary["indebted"] = len(new_debts)

    # 3) built works off every county blob (one statement each: no big JSON in a transaction)
    for cid, raw in _rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                                "RETURN c.id, c.blob ORDER BY c.id"):
        try:
            blob = json.loads(raw) if raw else {}
        except Exception:
            blob = {}
        if not isinstance(blob, dict) or "works" not in blob:
            continue
        summary["works_cleared"] += len((blob.get("works") or {}).get("built") or {})
        summary["county_blobs_cleared"] += 1
        if not dry_run:
            blob.pop("works", None)
            conn.execute("MATCH (c:LocationNode {id: $i}) SET c.blob = $b",
                         {"i": cid, "b": json.dumps(blob)})

    # 4) the economy is wiped: the next load seeds it under the scarcity rules
    if not dry_run:
        try:
            conn.execute("MATCH (g:GameState) SET g.econ_state = ''")
            summary["econ_state_wiped"] = True
        except Exception as exc:
            log(f"[reseed] econ_state not wiped: {exc}")

    log(("[reseed] DRY RUN - nothing written" if dry_run else "[reseed] done"))
    log(f"[reseed] NPC titles re-rolled: {summary['titles_rerolled']} "
        f"(player titles kept: {summary['titles_kept_player']})")
    log(f"[reseed] title gold: {summary['gold_before']:,}d -> {summary['gold_after']:,}d")
    for tier in sorted(summary["by_tier"], key=lambda k: fe._TIER_ORDER.get(k, 0)):
        n, g = summary["by_tier"][tier]
        log(f"[reseed]   {tier}: {n} titles, mean {g // max(1, n):,}d")
    log(f"[reseed] old-money counts (x{fm.SEED_OLD_MONEY_MULT}): {summary['old_money']}; "
        f"rulers starting in debt: {summary['indebted']}")
    log(f"[reseed] county blobs with works cleared: {summary['county_blobs_cleared']} "
        f"({summary['works_cleared']} built works)")
    log(f"[reseed] econ state wiped: {summary['econ_state_wiped']} "
        "(the next load re-seeds industries, harbours, mines and stores)")
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--world", required=True, help="path to a world.kuzu COPY under logs/ or temp")
    ap.add_argument("--dry-run", action="store_true", help="read and report; write nothing")
    ap.add_argument("--skip-port-check", action="store_true",
                    help="do not refuse because a game listens on :8000 (the copy is still checked)")
    a = ap.parse_args(argv)
    why = refusal(a.world, check_port=not a.skip_port_check)
    if why:
        print(f"REFUSING: {why}")
        return 2
    import kuzu
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
    path = os.path.abspath(a.world)
    os.environ.setdefault("SOVEREIGN_WORLD_DIR", os.path.dirname(path))
    db = kuzu.Database(path)
    conn = kuzu.Connection(db)
    try:
        reseed(conn, dry_run=a.dry_run)
    finally:
        conn.close()
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
