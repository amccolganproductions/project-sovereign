"""Reclaim git worktrees without destroying the toolchain.

THE HAZARD THIS TOOL EXISTS FOR
-------------------------------
Worktrees under `.claude/worktrees/` have no `.venv`, no `worlds/`, no `models/`
and no `node_modules`. The obvious workaround — junction the real ones in — turns
`git worktree remove` into a bomb: the recursive delete follows the junction and
empties the REAL directory in the main checkout. It has happened twice
(2026-07-30 emptied `game/node_modules`; an earlier run ate the venv). Plain
`git worktree remove`, with no `--force`, was enough to do it.

And the obvious pre-check does not work. A filtered recursive scan
(`Get-ChildItem -Recurse | Where Attributes -match 'ReparsePoint'`) returned
NOTHING on a worktree that demonstrably had one. So this tool never scans: it
probes the five known link sites BY NAME, with a direct lstat.

WHAT IT DOES, IN ORDER, PER WORKTREE
    1. lstat each of the five known paths; report any reparse point and target.
    2. Unlink the reparse points with `rmdir` (the link only — never a
       recursive delete, which is the very thing that follows the link).
    3. Re-verify the main checkout's real venv and node_modules survived.
    4. Only then `git worktree remove`.

Dry run is the DEFAULT. Nothing is touched without --apply.

    python tools/wt_clean.py                 # report only
    python tools/wt_clean.py --apply         # defuse + remove merged worktrees
    python tools/wt_clean.py --apply --prune-branches
"""
import argparse
import os
import stat
import subprocess
import sys

# The five sites anything ever gets linked into. Probed by name, never scanned.
LINK_SITES = (
    os.path.join("backend", ".venv"),
    os.path.join("backend", "worlds"),
    os.path.join("backend", "ai"),
    os.path.join("backend", "models"),
    os.path.join("game", "node_modules"),
)

# The two that MUST still be alive in the main checkout after every removal.
# If either of these stops being true, the bomb went off and we stop at once.
CANARIES = (
    os.path.join("backend", ".venv", "Scripts", "python.exe"),
    os.path.join("game", "node_modules", "@babylonjs"),
)

INTEGRATION_BRANCH = "worldtick-clock"


def git(args, cwd, check=True):
    r = subprocess.run(["git"] + args, cwd=cwd, capture_output=True,
                       text=True, check=False)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def main_checkout():
    """The main checkout, whether we are in it or in a worktree.

    THE TRAP, HIT ON THE FIRST RUN OF THIS FILE. From a worktree
    `--git-common-dir` answers an absolute path, but from the main checkout it
    answers a RELATIVE one — relative to the directory git ran in, which is
    `here`, not this process's cwd. Called from `tools/` it answers `../.git`.
    A bare os.path.abspath() resolves that against os.getcwd() instead, which
    landed one directory too high (`C:/Users/afoot/Documents`) and made every
    later path wrong. Join against `here` FIRST, then absolutise.

    (The canary check in main() caught this and refused to run — which is the
    whole reason that check exists.)
    """
    here = os.path.dirname(os.path.abspath(__file__))
    raw = git(["rev-parse", "--git-common-dir"], here).strip()
    common = raw if os.path.isabs(raw) else os.path.join(here, raw)
    common = os.path.abspath(common)
    if os.path.basename(common) != ".git":
        raise RuntimeError(f"unexpected git-common-dir: {common!r}")
    return os.path.dirname(common)


def is_reparse_point(path):
    """True if `path` is a junction/symlink. lstat, so we inspect the LINK and
    never follow it."""
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    return bool(getattr(st, "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def link_target(path):
    try:
        return os.readlink(path)
    except OSError:
        return "<unreadable>"


def worktrees(main):
    """Every registered worktree except the main checkout itself."""
    out, cur, found = git(["worktree", "list", "--porcelain"], main), {}, []
    for line in out.splitlines() + [""]:
        if not line.strip():
            if cur.get("worktree"):
                found.append(cur)
            cur = {}
            continue
        key, _, val = line.partition(" ")
        cur[key] = val
    return [w for w in found
            if os.path.abspath(w["worktree"]) != os.path.abspath(main)]


def merged_branches(main):
    out = git(["branch", "--merged", INTEGRATION_BRANCH], main)
    names = set()
    for line in out.splitlines():
        n = line.replace("*", "").replace("+", "").strip()
        if n and n != INTEGRATION_BRANCH:
            names.add(n)
    return names


def canaries_alive(main):
    return [c for c in CANARIES if not os.path.exists(os.path.join(main, c))]


def scan(main, wt_path):
    """The by-name probe. Returns [(relative_path, target)] for each link."""
    hits = []
    for rel in LINK_SITES:
        p = os.path.join(wt_path, rel)
        if is_reparse_point(p):
            hits.append((rel, link_target(p)))
    return hits


def unlink_dir(path):
    """Remove a directory REPARSE POINT and nothing else.

    `rmdir` on a junction removes the link and leaves the target alone.
    shutil.rmtree / `Remove-Item -Recurse` would walk THROUGH it and delete
    the target's contents — the exact accident this file exists to prevent.
    """
    r = subprocess.run(["cmd", "/c", "rmdir", path],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"could not unlink {path}: {r.stderr.strip()}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true",
                    help="actually defuse and remove (default: report only)")
    ap.add_argument("--prune-branches", action="store_true",
                    help="also delete branches merged into "
                         + INTEGRATION_BRANCH)
    ap.add_argument("--force", action="store_true",
                    help="pass --force to `git worktree remove` (discards "
                         "uncommitted files). ONLY meaningful after the "
                         "junctions are defused — which this tool does first, "
                         "in the same run, precisely so --force stops being "
                         "the thing that eats the real venv.")
    ap.add_argument("--keep", action="append", default=[],
                    help="worktree directory name to keep regardless")
    args = ap.parse_args()

    main_dir = main_checkout()
    print(f"main checkout: {main_dir}")

    dead = canaries_alive(main_dir)
    if dead:
        print("REFUSING TO START — the main checkout is already missing:")
        for d in dead:
            print(f"    {d}")
        print("Repair that first (npm ci / recreate the venv); a run now would "
              "hide the damage.")
        return 2

    merged = merged_branches(main_dir)
    wts = worktrees(main_dir)
    print(f"{len(wts)} worktrees registered, "
          f"{len(merged)} branches merged into {INTEGRATION_BRANCH}\n")

    removable, keep, armed = [], [], 0
    for w in wts:
        path = w["worktree"]
        name = os.path.basename(path)
        branch = (w.get("branch") or "").replace("refs/heads/", "") or "(detached)"
        links = scan(main_dir, path)
        armed += bool(links)
        locked = "locked" in w
        why = None
        if name in args.keep:
            why = "kept by request"
        elif locked:
            why = "LOCKED (live session)"
        elif branch not in merged:
            why = f"branch not merged into {INTEGRATION_BRANCH}"
        (keep if why else removable).append((path, name, branch, links, why))

    def show(rows, heading):
        print(heading)
        if not rows:
            print("    (none)")
        for path, name, branch, links, why in rows:
            tail = f"  [{why}]" if why else ""
            print(f"  {name}  ->  {branch}{tail}")
            for rel, target in links:
                print(f"        JUNCTION {rel}  ->  {target}")
        print()

    show(keep, "KEEP:")
    show(removable, "REMOVE:")
    print(f"{armed} worktree(s) carry at least one junction.\n")

    if not args.apply:
        print("dry run — nothing touched. Re-run with --apply to act.")
        return 0

    # DEFUSE EVERY WORKTREE, not just the ones being removed. A junction left
    # inside a KEPT worktree is still a live bomb for whoever removes it next
    # — which is the whole accident this tool exists to stop.
    for path, name, branch, links, _why in keep + removable:
        for rel, target in links:
            p = os.path.join(path, rel)
            print(f"  unlink {name}/{rel}  (target stays: {target})")
            unlink_dir(p)
        if links:
            dead = canaries_alive(main_dir)
            if dead:
                print(f"STOPPING — unlinking {name} destroyed: {dead}")
                return 2

    removed = 0
    failed = []
    for path, name, branch, links, _why in removable:
        cmd = ["worktree", "remove"] + (["--force"] if args.force else [])
        try:
            git(cmd + [path], main_dir)
        except RuntimeError as exc:
            # A shell parked in the directory or a python still running holds
            # a handle and git cannot unlink it. Carry on with the rest; the
            # report below names the survivors so nothing is silently left.
            print(f"  FAILED to remove worktree {name}: {exc}")
            failed.append((name, path))
            continue
        print(f"  removed worktree {name}")
        removed += 1
        dead = canaries_alive(main_dir)
        if dead:
            print(f"STOPPING — removing {name} destroyed: {dead}")
            return 2

    git(["worktree", "prune"], main_dir)
    print(f"\n{removed} worktrees removed; canaries intact.")
    if failed:
        print(f"{len(failed)} could NOT be removed and are STILL ON DISK:")
        for nm, pth in failed:
            print(f"    {nm}  {pth}")
        print("  Check nothing holds a handle (a shell sitting in the "
              "directory, a python still running), then re-run. Their link "
              "sites were already defused, so deleting by hand is safe.")

    if args.prune_branches:
        live = {(w.get("branch") or "").replace("refs/heads/", "")
                for w in worktrees(main_dir)}
        gone = 0
        for b in sorted(merged):
            if b in live:
                continue
            git(["branch", "-d", b], main_dir)
            gone += 1
        print(f"{gone} merged branches deleted.")

    dead = canaries_alive(main_dir)
    print("canary check:", "OK" if not dead else f"MISSING {dead}")
    return 0 if not dead else 2


if __name__ == "__main__":
    sys.exit(main())
