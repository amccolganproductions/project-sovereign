"""Batch probe runner and baseline diffing suite.

Discovers the headless probes in backend/db, runs each in its own process
against its own copy of a world database, parses what each one reports, and
diffs the failures against a versioned baseline so that only NEW breakage
fails the run.

Key invariants:
  1. Main vs Worktree path derivation: resolves git common-dir to locate the
     main checkout venv Python and world files, even when invoked from a worktree.
     The CODE under test is always this checkout's backend/ — every child runs
     with its working directory inside it.
  2. Booted master (the default): the chosen world is copied and booted ONCE
     with `import main` (the boot IS the import; its doctors add every column
     the engine now expects), and every probe gets a copy of that booted world.
     The booted world is cached at MAIN/backend/db/.probe_cache/<key>/, keyed
     on the source world's path, size and mtime and on the contents of every
     non-probe .py under this checkout's backend/, so it is paid once per
     engine change. A cache entry is only ever COPIED, never opened in place.
     --raw-world skips the boot and copies the source world as-is.
  3. Copy isolation: every job gets its own directory, probe_<job>, holding its
     own copy of the master; SOVEREIGN_WORLD_DIR, SOVEREIGN_PROBE_SRC_DB,
     SOVEREIGN_PROBE_WORK_DIR and SOVEREIGN_PROMPT_LOG_DIR all point into it.
     Probes open Kuzu read-write, which mutates the WAL; no two jobs ever share
     a world, a scratch dir or a prompt log. Every child also gets
     probe_site/ on PYTHONPATH, whose sitecustomize installs the game's
     prepared-statement cache (kuzu_stmt_cache) before the probe runs.
  4. The exit code is the arbiter. A probe that exits nonzero without an
     'N passed, M failed' summary line is CRASHED, and so is one that times
     out; a summary line, where one exists, only supplies the counts and the
     failure names. A probe that exits 0 having passed nothing and failed
     nothing is SKIPPED, with its SKIP line as the reason or "checked
     nothing" if it printed none: not green, not an error.
     Crashes are never baseline-able; a SKIPPED probe's entry is left alone.
  5. Parallel jobs (-j): jobs run in a thread pool, longest first by the
     durations remembered in MAIN/backend/db/.probe_timings.json. A timeout
     kills the child's whole process TREE, never just the launcher shim.
  6. Split probes (SPLIT_PROBES): war_probe runs as N shard jobs, each told
     SOVEREIGN_PROBE_SHARD="k/n"; the probe decides what a shard holds. The
     shards are merged back into ONE result per probe before the summary, the
     baseline, the stale-entry check and the exit code see them.
  7. Soak tier (SOAK_PROBES, SOAK_SHARDS): lifecycle_probe is left out of the
     default selection, --all, --only and --changed unless --soak is given;
     naming it with --probe always runs it. So is war_probe's shard 5 of 5,
     its ten-game-year war pacing decade (~18 min): that job is not built
     without --soak, EVEN when war_probe is named with --probe, and the other
     four shards still run as k/5. --no-split runs war_probe whole, decade and
     all, and says so.
  8. Partial baseline updates: --update-baseline mutates entries only for probes
     executed in the current invocation, preserving baseline entries of unrun probes.
  9. LLM lane (LLM_PROBES): at most one job whose probe talks to llama-server
     runs at a time. The wait is in the dispatcher, never in a worker, so a
     waiting job holds no slot and every other job runs around it.
 10. Memory gate (MIN_FREE_RAM_GB, --min-free-ram): before each launch the free
     physical RAM is read; below the threshold, with another job running, the
     launch waits for RAM to recover (finished jobs are not replaced
     meanwhile). An idle suite always starts. Startup prints free RAM and warns about a bloated llama-server.
 11. --changed [BASE]: runs only the probes whose own file changed or whose
     source mentions a changed backend module (git diff from the merge-base of
     BASE and HEAD, plus uncommitted and untracked files).
 12. Tiers (--tier core|weekly|soak, combinable): CORE is the list in
     probe_tiers.json, run before every merge; SOAK is SOAK_PROBES plus the
     SOAK_SHARDS jobs and nothing else; WEEKLY is every other discovered probe,
     so a probe nobody has placed is WEEKLY. --tier soak builds a split probe's
     soak shard(s) only, and --tier weekly its other shards.
"""
import argparse
import concurrent.futures
import csv
import ctypes
import fnmatch
import glob
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Dict, List, Optional, Set, Tuple


def locate_main_and_paths() -> Tuple[str, str, str, str]:
    """Locate the main checkout root and derive key directories/executables.

    Works identically whether executed from the main repository checkout or an
    isolated git worktree.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    raw = subprocess.run(
        ["git", "rev-parse", "--git-common-dir"],
        cwd=here,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    # From a WORKTREE this is absolute. From the MAIN checkout it is RELATIVE, and
    # relative to `here` (the directory git ran in) -- NOT to os.getcwd(). Calling
    # os.path.abspath() on it directly resolves against the wrong base and silently
    # lands one directory too high. Join against `here` first.
    common = raw if os.path.isabs(raw) else os.path.join(here, raw)
    common = os.path.abspath(common)
    assert os.path.basename(common) == ".git", f"Expected .git directory, got {common}"
    main_checkout = os.path.dirname(common)

    python_exe = os.path.join(main_checkout, "backend", ".venv", "Scripts", "python.exe")
    worlds_dir = os.path.join(main_checkout, "backend", "worlds")
    return here, main_checkout, python_exe, worlds_dir


def normalize_windows_path(p: Optional[str]) -> Optional[str]:
    """Convert MSYS /c/foo paths to C:\\foo.

    Kuzu native binary rejects POSIX/MSYS path syntax on Windows with
    opaque file-not-found / invalid drive errors.
    """
    if not p:
        return p
    p = str(p).strip()
    m = re.match(r"^/([a-zA-Z])(/.*)?$", p)
    if m:
        drive = m.group(1).upper()
        rest = (m.group(2) or "").replace("/", "\\")
        p = f"{drive}:{rest}"
    return os.path.normpath(p)


def is_game_server_running(host: str = "127.0.0.1", port: int = 8000, timeout: float = 0.3) -> bool:
    """Check if the Sovereign backend is actively listening on host:port.

    Opening an active world database read-write while uvicorn holds the single-writer
    lock causes Kuzu lock collision and database corruption.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        s.close()
        return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


def select_world_db(
    here: str,
    main_checkout: str,
    worlds_dir: str,
    world_arg: Optional[str] = None,
    world_db_arg: Optional[str] = None,
) -> Tuple[str, str]:
    """Select the world database to test against.

    Priority order:
      1. --world-db PATH or --world ID
      2. MAIN/backend/db/probe_testbed.json or ./probe_testbed.json ({"world_id": "..."})
      3. MAIN/backend/worlds/active_world.json (only if game is NOT running on 127.0.0.1:8000)
    Returns (src_db_path, world_id_or_label).
    """
    if world_db_arg:
        p = normalize_windows_path(world_db_arg)
        if not os.path.exists(p):
            print(f"Error: Specified --world-db does not exist: {p}", file=sys.stderr)
            sys.exit(2)
        world_id = os.path.basename(os.path.dirname(p)) or "custom"
        return p, world_id

    if world_arg:
        candidate = normalize_windows_path(os.path.join(worlds_dir, world_arg, "world.kuzu"))
        if not os.path.exists(candidate):
            print(f"Error: Specified --world '{world_arg}' not found at {candidate}", file=sys.stderr)
            sys.exit(2)
        return candidate, world_arg

    # Check probe_testbed.json in main checkout and local here
    for testbed_loc in [
        os.path.join(main_checkout, "backend", "db", "probe_testbed.json"),
        os.path.join(here, "probe_testbed.json"),
    ]:
        if os.path.exists(testbed_loc):
            try:
                with open(testbed_loc, "r", encoding="utf-8") as f:
                    data = json.load(f)
                wid = data.get("world_id")
                if wid:
                    candidate = normalize_windows_path(os.path.join(worlds_dir, wid, "world.kuzu"))
                    if os.path.exists(candidate):
                        return candidate, wid
            except Exception as ex:
                print(f"Warning: Failed to read {testbed_loc}: {ex}", file=sys.stderr)

    # Check active_world.json
    active_ptr = os.path.join(worlds_dir, "active_world.json")
    if os.path.exists(active_ptr):
        if is_game_server_running():
            print(
                "Error: Game server is running on 127.0.0.1:8000 (the active world is locked).\n"
                "Refusing to use active world while server is running.\n"
                "Pass --world <id>, --world-db <path>, or configure backend/db/probe_testbed.json.",
                file=sys.stderr,
            )
            sys.exit(2)
        try:
            with open(active_ptr, "r", encoding="utf-8") as f:
                wid = json.load(f).get("world_id")
            if wid:
                candidate = normalize_windows_path(os.path.join(worlds_dir, wid, "world.kuzu"))
                if os.path.exists(candidate):
                    return candidate, wid
        except Exception as ex:
            print(f"Warning: Failed to read {active_ptr}: {ex}", file=sys.stderr)

    print(
        "Error: No world database found. Please pass --world <id> or --world-db <path>, "
        "or create backend/db/probe_testbed.json.",
        file=sys.stderr,
    )
    sys.exit(2)


def discover_probe_files(here: str) -> List[str]:
    """Discover all executable probe test files in the given directory.

    Excludes harness utilities and runner files.
    """
    excluded = {"probe_harness.py", "run_probes.py", "probe_fixtures.py"}
    probes = []
    for fname in os.listdir(here):
        if not fname.endswith(".py"):
            continue
        if fname in excluded:
            continue
        if "probe" in fname:
            probes.append(fname)
    probes.sort()
    return probes


def filter_probes(
    all_probes: List[str],
    probe_args: Optional[List[str]] = None,
    only_pattern: Optional[str] = None,
) -> List[str]:
    """Filter discovered probes based on CLI arguments."""
    if probe_args:
        selected = []
        for arg in probe_args:
            base = os.path.basename(arg)
            if not base.endswith(".py"):
                base += ".py"
            matched = False
            for p in all_probes:
                if p.lower() == base.lower():
                    selected.append(p)
                    matched = True
                    break
            if not matched:
                print(f"Warning: Requested probe '{arg}' ({base}) not found in discovered probes.", file=sys.stderr)
        return selected

    if only_pattern:
        selected = []
        for p in all_probes:
            stem = os.path.splitext(p)[0]
            if fnmatch.fnmatch(p, only_pattern) or fnmatch.fnmatch(stem, only_pattern):
                selected.append(p)
        return selected

    return list(all_probes)


# --changed: ONLY THE PROBES RELEVANT TO WHAT YOU CHANGED (2026-10-14). The
# whole suite is for the merge; mid-work you want the probes that can see your
# edit. A probe is relevant when its own file changed, or when its source text
# mentions a changed backend module by name — that is how a probe reaches an
# engine (`import war_engine`, `from main import ...`), so it over-selects a
# little and never under-selects an importer. What git reports is judged in
# THIS checkout (it may be a worktree), against the merge-base of BASE and HEAD
# so that a branch's own commits count and the other side's do not.
DEFAULT_CHANGED_BASE = "worldtick-clock"

# `main` alone is a word in every probe (`def main():`, `__main__`), so the
# backend entry point is matched only the way a probe actually reaches it.
RE_MAIN_MODULE = re.compile(r"\bimport\s+main\b|\bfrom\s+main\b|\bmain\.")


def _git(here: str, args: List[str]) -> str:
    """stdout of `git <args>` run in `here`; RuntimeError carrying git's own words if it fails."""
    r = subprocess.run(["git"] + args, cwd=here, capture_output=True)
    if r.returncode != 0:
        why = r.stderr.decode("utf-8", errors="replace").strip() or f"exit {r.returncode}"
        raise RuntimeError(f"git {' '.join(args)}: {why}")
    return r.stdout.decode("utf-8", errors="replace")


def changed_files(here: str, base: str) -> Tuple[List[str], str]:
    """(absolute path of every changed file, merge-base commit).

    Changed = what differs from the merge-base of `base` and HEAD (committed
    work, plus uncommitted edits to tracked files) plus everything
    `git status` lists, untracked files included. NUL-separated throughout, so
    a path with a space or a non-ASCII letter is never quoted; renames are
    listed under both names.
    """
    top = os.path.normpath(_git(here, ["rev-parse", "--show-toplevel"]).strip())
    merge_base = _git(here, ["merge-base", base, "HEAD"]).strip()
    names = [n for n in _git(
        here, ["diff", "--name-only", "--no-renames", "-z", merge_base]).split("\0") if n]
    entries = _git(here, ["status", "--porcelain", "-z", "--untracked-files=all"]).split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        names.append(entry[3:])
        if (entry[0] in "RC" or entry[1] in "RC") and i < len(entries):
            names.append(entries[i])   # a rename/copy lists its source as the next entry
            i += 1
    unique = list(dict.fromkeys(names))
    return [os.path.normpath(os.path.join(top, n)) for n in unique], merge_base


def module_pattern(path: str) -> "re.Pattern[str]":
    """The regex that means 'this probe mentions the module at `path`'."""
    stem = os.path.splitext(os.path.basename(path))[0]
    if stem == "__init__":
        # A package's __init__ is imported by the package's name, and
        # `__init__` itself is a word in every class body.
        stem = os.path.basename(os.path.dirname(path))
    if stem == "main":
        return RE_MAIN_MODULE
    return re.compile(r"\b" + re.escape(stem) + r"\b")


def select_changed_probes(here: str, backend_dir: str, base: str,
                          all_probes: List[str]) -> List[str]:
    """The probes --changed picks, printing what it based the choice on."""
    try:
        changed, merge_base = changed_files(here, base)
    except (RuntimeError, OSError) as ex:
        print(f"Error: --changed {base}: {ex}", file=sys.stderr)
        sys.exit(2)
    print(f"--changed vs {base} (merge-base {merge_base[:10]}): "
          f"{len(changed)} changed file(s)")

    backend_norm = os.path.normcase(os.path.abspath(backend_dir))
    probe_by_path = {os.path.normcase(os.path.abspath(os.path.join(here, p))): p
                     for p in all_probes}
    texts: Dict[str, str] = {}

    def text_of(probe: str) -> str:
        if probe not in texts:
            try:
                with open(os.path.join(here, probe), "r", encoding="utf-8", errors="replace") as f:
                    texts[probe] = f.read()
            except OSError:
                texts[probe] = ""
        return texts[probe]

    selected: Set[str] = set()
    modules: List[Tuple[str, int]] = []
    outside = 0
    non_python = 0
    runner_changed = 0
    runner_files = {os.path.normcase(os.path.abspath(os.path.join(here, "run_probes.py")))}
    probe_site = os.path.normcase(os.path.abspath(os.path.join(here, "probe_site")))
    for path in sorted(changed):
        norm = os.path.normcase(os.path.abspath(path))
        if not norm.startswith(backend_norm + os.sep):
            outside += 1
            continue
        if not path.endswith(".py"):
            non_python += 1
            continue
        if norm in runner_files or norm.startswith(probe_site + os.sep):
            runner_changed += 1   # the runner itself: every probe mentions it in a docstring
            continue
        hits: Set[str] = set()
        if norm in probe_by_path:
            hits.add(probe_by_path[norm])   # the probe itself changed
        pattern = module_pattern(path)
        hits.update(p for p in all_probes if pattern.search(text_of(p)))
        selected |= hits
        modules.append((os.path.relpath(path, backend_dir).replace(os.sep, "/"), len(hits)))

    if modules:
        print("Changed backend modules -> probes selected:")
        for rel, n in modules:
            # A module no probe names is still run by every probe that reaches
            # it through another (kuzu_stmt_cache through main): the text test
            # cannot see that, so say so instead of reporting a quiet zero.
            note = ("  <- no probe names it; if main or an engine imports it, "
                    "only --all covers it") if n == 0 else ""
            print(f"  {rel}: {n} probe(s){note}")
    if runner_changed:
        print(f"{runner_changed} probe-runner file{'s' if runner_changed != 1 else ''} changed "
              f"(run_probes.py, probe_site/) — selects no probe; any run exercises it")
    if outside:
        print(f"{outside} changed file{'s' if outside != 1 else ''} outside backend/ — "
              f"no probe covers them; typecheck / hand-test those")
    if non_python:
        print(f"{non_python} changed non-Python file{'s' if non_python != 1 else ''} "
              f"under backend/ — no probe covers them either")
    return sorted(selected)


# THE SOAK TIER. lifecycle_probe fast-forwards 20 game-years of demography and
# took ~1,550 s on 2026-09-22 — as long as the whole rest of the suite run
# serially, and far longer than all of it run in parallel. With it inside
# --all, a full run cost ~55 min and sessions stopped running the suite at
# all. It runs on --soak, or whenever it is named with --probe.
# probe_finances joined it 2026-10-22 (user): its ten-year catch-up (section K,
# the ruler AI in every month) passed 147/0 solo but took 1,862 s and was
# killed at its 2,400 s ceiling under the eight-way --changed run.
# span_probe joined it 2026-10-27 (the probe tiers): 1,421-1,688 s under the
# eight-way suite, the longest job after probe_finances, so it set the wall
# clock of every run it was in.
SOAK_PROBES = {"lifecycle_probe", "probe_finances", "span_probe"}

# SOAK SHARDS (2026-10-14). war_probe runs as 5 shards, and shard 5 of 5 is its
# section "0": a ten-game-year AI-war pacing simulation that alone takes ~18
# minutes, which made the whole suite ~20 minutes with every other job done in
# a fraction of that. Probe name -> the 1-based shard indexes that belong to
# the soak tier. Those jobs are NOT BUILT without --soak, even when the probe
# is named with --probe (naming war_probe asks for the regression gate; the
# decade is soak). The other shards still launch as k/5: the probe's shard
# table has 5 groups and refuses any other n. --no-split runs the probe whole,
# decade included.
SOAK_SHARDS = {"war_probe": {5}}

# What a left-out soak shard is, for the "Skipping soak shard(s)" line.
SOAK_SHARD_WHAT = {"war_probe": "war pacing decade"}


def soak_shard_names() -> List[str]:
    """Every soak shard as its job name, e.g. ['war_probe[5/5]']."""
    return [f"{name}[{k}/{SPLIT_PROBES[name]}]"
            for name in sorted(SOAK_SHARDS) if name in SPLIT_PROBES
            for k in sorted(SOAK_SHARDS[name])]


def soak_shard_label(job_name: str) -> str:
    """'war_probe[5/5]' -> 'war_probe[5/5] (war pacing decade)'."""
    what = SOAK_SHARD_WHAT.get(job_name.split("[", 1)[0])
    return f"{job_name} ({what})" if what else job_name


# THE TIERS (2026-10-27). A suite of ~380 probes that took hours and was red on
# the base meant nothing, so the merge gate became a CORE tier: a short list in
# probe_tiers.json (money, food, death and succession, the parley, doors,
# saves) that must stay under 15 minutes at -j 8. SOAK is the table above.
# WEEKLY is everything else, worked out from discovery rather than listed, so
# a new probe is never silently left out of every tier.
TIERS = ("core", "weekly", "soak")
TIERS_FILE = "probe_tiers.json"


def load_core_tier(here: str) -> Dict[str, str]:
    """The CORE tier as {probe name: what it guards}, from probe_tiers.json.

    The file groups probes by area; keys beginning with '_' are notes.
    """
    path = os.path.join(here, TIERS_FILE)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    core: Dict[str, str] = {}
    for area, probes in data.get("core", {}).items():
        if area.startswith("_"):
            continue
        for name, why in probes.items():
            core[name] = why
    return core


def select_tier_probes(here: str, all_probes: List[str],
                       tiers: List[str]) -> Tuple[List[str], Set[str]]:
    """The probe files of the named tiers, and the split probes that must build
    their soak shard(s) ONLY (--tier soak without weekly).

    A core name that is not a discovered probe, or that is in the soak tier, is
    an error: a core tier that quietly shrank would pass a merge it never saw.
    """
    core = load_core_tier(here)
    stems = {os.path.splitext(p)[0]: p for p in all_probes}
    missing = sorted(n for n in core if n not in stems)
    if missing:
        sys.exit(f"Error: {TIERS_FILE} names probe(s) that do not exist: " + ", ".join(missing))
    soaky = sorted(n for n in core if n in SOAK_PROBES or n in SOAK_SHARDS)
    if soaky:
        sys.exit(f"Error: {TIERS_FILE} puts soak probe(s) in core: " + ", ".join(soaky))
    chosen: Set[str] = set()
    if "core" in tiers:
        chosen |= set(core)
    if "weekly" in tiers:
        chosen |= {n for n in stems if n not in core and n not in SOAK_PROBES}
    soak_only: Set[str] = set()
    if "soak" in tiers:
        chosen |= {n for n in SOAK_PROBES if n in stems}
        for n in SOAK_SHARDS:
            if n in stems and n not in chosen:
                soak_only.add(n)
            chosen.add(n)
    return sorted(stems[n] for n in chosen if n in stems), soak_only


def drop_soak_probes(selected: List[str], explicit: bool, include_soak: bool) -> Tuple[List[str], List[str]]:
    """Take the soak tier out of a selection unless it was asked for.

    Returns (kept, dropped). An explicit --probe list is never trimmed.
    """
    if explicit or include_soak:
        return list(selected), []
    kept: List[str] = []
    dropped: List[str] = []
    for p in selected:
        (dropped if os.path.splitext(p)[0] in SOAK_PROBES else kept).append(p)
    return kept, dropped


# THE SUITE IS AS SLOW AS ITS SLOWEST JOB. Run in parallel, the 85 ordinary
# probes finished in 263 s of wall clock (2026-09-22) while war_probe alone
# took ~475 s, so war_probe WAS the wall clock. A split probe runs as N jobs,
# each on its own world copy with SOVEREIGN_PROBE_SHARD="k/n" (1-based). The
# PROBE decides what a shard contains (war_probe.SHARD_GROUPS); the runner only
# knows the count. --no-split runs it whole, exactly as before.
SPLIT_PROBES = {"war_probe": 5}

# THE LLM LANE (2026-10-14). Some probes send real requests to a llama-server
# on :8080 when one is up. One model server answering two probes at once makes
# each of them slower and their output interleave in time, so at most ONE job
# whose probe is in this set runs at any moment (next_launchable); everything
# else keeps running around it. THIS TABLE IS FILLED FROM A MEASURED RUN — the
# probes that actually reached :8080 — not from reading the code: add a probe
# when a run shows it hitting the server, drop one when it stops.
# Measured 2026-10-14: a full --all run against a fake llama-server on :8080
# that named each caller by its process. Seven probes, 14 requests in all,
# every one a /v1/chat/completions from an engine path that does not read
# SOVEREIGN_NO_LLM (the dialogue turn, the conversation-memory summary, the
# soul writer, the idle will). So the LLM was NEVER the suite's memory
# problem; the war_probe shards were (see probe_site/sitecustomize.py).
LLM_PROBES = {
    "act_probe",
    "door_law_probe",
    "drink_probe",
    "membership_block_probe",
    "parley_invite_probe",
    "street_body_probe",
    "venue_coin_probe",
}


class Job:
    """One child process: a whole probe, or one shard of a split probe."""

    def __init__(self, probe_name: str, probe_file: str,
                 shard_k: Optional[int] = None, shard_n: Optional[int] = None):
        self.probe_name = probe_name
        self.probe_file = probe_file
        self.shard: Optional[str] = f"{shard_k}/{shard_n}" if shard_k else None
        self.name = f"{probe_name}[{self.shard}]" if self.shard else probe_name
        self.weight = 0.0


def build_jobs(probe_files: List[str], split: bool,
               include_soak: bool = False,
               soak_only: Optional[Set[str]] = None) -> Tuple[List[Job], List[str]]:
    """One job per probe; a split probe becomes one job per shard.

    Returns (jobs, soak_shards_left_out). A shard in SOAK_SHARDS is not built
    unless include_soak is set, however its probe was selected; the shards that
    ARE built keep their k/n of the full count. The second list holds the names
    of the shards left out, e.g. ['war_probe[5/5]']. A probe named in soak_only
    (--tier soak) builds its soak shard(s) and nothing else.
    """
    jobs: List[Job] = []
    left_out: List[str] = []
    soak_only = soak_only or set()
    for pf in probe_files:
        name = os.path.splitext(pf)[0]
        n = SPLIT_PROBES.get(name, 1) if split else 1
        if n > 1:
            for k in range(1, n + 1):
                is_soak = k in SOAK_SHARDS.get(name, ())
                if name in soak_only and not is_soak:
                    continue
                if not include_soak and is_soak:
                    left_out.append(f"{name}[{k}/{n}]")
                    continue
                jobs.append(Job(name, pf, k, n))
        else:
            jobs.append(Job(name, pf))
    return jobs, left_out


def safe_dir_name(job_name: str) -> str:
    """war_probe[2/4] -> war_probe_2of4: a job name as a directory name."""
    s = re.sub(r"\[(\d+)/(\d+)\]", r"_\1of\2", job_name)
    return re.sub(r"[^A-Za-z0-9_.-]", "_", s)


def shard_index(shard: Optional[str]) -> int:
    try:
        return int((shard or "0").split("/", 1)[0])
    except ValueError:
        return 0


class ProbeResult:
    """Execution results and parsed test counts for one job, or for one probe
    once the results of its shards have been merged."""

    def __init__(self, probe_name: str, probe_file: str, job_name: Optional[str] = None):
        self.probe_name = probe_name
        self.probe_file = probe_file
        self.job_name = job_name or probe_name
        self.shard: Optional[str] = None
        self.shard_count = 1
        self.ran = False
        self.crashed = False
        self.crash_reason = ""
        self.timed_out = False
        self.timeout_s = 0.0
        self.skipped = False
        self.skip_reason = ""
        self.passed_count = 0
        self.failed_count = 0
        self.failures: List[str] = []
        self.duration = 0.0
        self.summed_seconds = 0.0   # over every shard; == duration for a whole probe
        self.raw_stdout = ""
        self.raw_stderr = ""
        self.work_dir = ""


RE_RATIO = re.compile(r"\b(\d+)\s*/\s*(\d+)\b")

# A PROBE THAT CHECKED NOTHING IS NOT GREEN. bed_referee_probe and
# order_referee_probe print "SKIP: no llama-server on
# :8080 ..." and exit 0 having checked nothing at all, and the runner used to
# file each of them as PASS with 0 checks — a green line for a test that never
# ran. Such a probe is now SKIPPED, with its SKIP line as the reason.
RE_SKIP = re.compile(r"^\s*(\[probe\]\s*)?SKIP\b")

DEFAULT_TIMEOUT = 600.0

# THE HEAVYWEIGHTS, AND WHY ONE FLAT CEILING LIED ABOUT THEM.
# A probe that outlives the timeout is filed as CRASHED, which reads exactly
# like one that died on import — so the suite's loudest failure was a probe
# doing precisely what it was written to do, only slowly.
# lifecycle_probe fast-forwards SOVEREIGN_PROBE_YEARS (default 20) game-years
# and carries its OWN 1800s watchdog; cutting it off at 600 was the runner
# disagreeing with the probe about how long the probe is allowed to take.
# war_probe runs 234 checks and lands near 475s — inside the old ceiling, but
# not by a margin worth trusting on a busy machine.
# An explicit --timeout still wins, for a deliberately short sweep.
SLOW_PROBES = {
    "lifecycle_probe": 2400.0,
    # siege_stages_probe invests ~9 sieges (28 day passes each) plus two stages walked day by day: ~400 s solo
    # (11-16, P11 fix round's crash replays), past 600 under -j 8. Honest work.
    "siege_stages_probe": 1200.0,
    "war_probe": 2400.0,   # PER SHARD: ~1000 s solo each (10-28 measured: [1/5] 999-1075 s, [3/5] 968 s), x1.3 under -j - 1200 timed out every shard
    # span_probe steps ~10 spans of 7-30 game days on fresh copies (~2 s a
    # span-day) and the plain-waiting control: ~600 s solo. Honest work.
    # Past as Deeds (2026-10-19) added ~23% to a span day: every betrothal,
    # birth and death now mints a deed and tells its kin circle (21 solo days
    # measured 49.8 s before, 61.3 s after; two concurrent runs 887 s vs
    # 1100 s), and the full suite's eight-way load doubles that - 1500 s
    # was killed mid-run there.
    "span_probe": 5400.0,   # 2372 s alone on 11-04, 3236 s alone on 11-10 (3600 timed out under load)
    # world_fold_probe runs ~65 day passes; Epic C added the off-screen plot, blackmail, spy and post engines to each
    # day (11-01 measured: 266 s base -> 538 s after the blackmail scan fix, loaded). Honest work.
    # 11-10: 399 s alone, 1944 s at 100% CPU beside other runs (R5): 900 s killed it mid-run.
    "world_fold_probe": 2400.0,
    # court_plots_handoff_probe steps a court across a lord's handoff day by day: ~500-600 s solo (11-01).
    "court_plots_handoff_probe": 1200.0,
    # probe_finances runs a ten-year catch-up (section K). Since the military
    # options epic a county's strength is its people's men in arms — a smaller
    # figure than genesis at the rich seats — so the roads see more banditry
    # there and the decade carries more drift, more trains lost, more unrest:
    # ~360 s solo (171 s before), ~500 s under an eight-way suite. Honest work,
    # not a hang; one flat ceiling would file it as CRASHED.
    # Wave 3 (10-15): the ruler AI runs in every month of the decade and the
    # probe reopens its Database after section G: 889-1178 s solo.
    # 10-28 (economy): ~60 min solo - K's 3 years 2154 s (chunked with a reopen every 30
    # days), G's two 130-day jumps 8-13 min each. Measured equal per day on the base
    # d65b553a (30 days: 0.58 s vs 0.61 s), so this is the realm's size, not a regression;
    # the daily pass's speed is the perf epic's (OPEN_ITEMS). SOAK only.
    "probe_finances": 5400.0,
    "castle_terrain_probe": 2400.0,   # 1241 s alone on 11-17 after CT-1bp (692 s before); timed out at 600 under -j 6
    # castle_paths_probe runs the same 111-fort fixture (x2 grounds builds + served keep + moat + 53 scene_ground
    # passes) after PLAN_FIT/CT-1bp/lofts; hit the 600 s default timeout on both branches.
    "castle_paths_probe": 1800.0,
    # castle_walls_probe runs 98 synthetic forts (x2) + 135 fixture forts (x2 + served grounds + moat): 543 s solo
    # (12-07), crossing the 600 s default timeout under parallel -j runs.
    "castle_walls_probe": 1800.0,
    "religion_gen_probe": 900.0,   # forges a whole world in a subprocess
    "religion_probe": 900.0,       # section K simulates 120 matchmaking days (~558 s under -j 8)
    "gen_dead_probe": 900.0,       # forges its dead-parents world, then boots it
    "starting_lineage_probe": 900.0,  # forges a whole world in a subprocess
    # house_forms_probe plans every house form of seven kinds on many lots and fits each: ~8-10 min solo (11-15)
    "house_forms_probe": 1500.0,
    # shop_forms_probe plans every shop form of 18 kinds across all lot sizes and fits each: ~10-11 min solo (12-06)
    "shop_forms_probe": 1500.0,
}

# HOW MANY AT ONCE. 36 probes `import main`, which boots the backend: ~13 s on
# an idle machine, ~23 s under 13-way load (2026-09-22, 32 cores / 62 GB).
# Each probe process holds 1-2 GB, religion_gen_probe's forge child ~3.2 GB.
# A quarter of the cores, capped at 8, keeps the boots from starving each
# other. -j 1 is the old serial runner.
# 2026-10-14: by then ~250 jobs averaged ~2.75 GB each; -j 12 took free RAM
# down to 6 GB, so 8 stays the default and the memory gate (MIN_FREE_RAM_GB)
# backs off below it rather than letting a short machine kill the suite.
DEFAULT_JOBS = min(8, max(1, (os.cpu_count() or 4) // 4))

# THE MEMORY GATE (2026-10-14): with another job running, no new job starts
# while free physical RAM is below this many GB. --min-free-ram GB overrides
# it; 0 turns the gate off. See MemoryGate.
# Measured 2026-10-14: a -j 12 suite took free RAM from 39 GB to 5.98 GB,
# ~2.75 GB a job on average, more for the forge and decade jobs, and a job
# keeps growing AFTER its launch, so the margin must cover one more job plus
# the growth of the ones already running.
MIN_FREE_RAM_GB = 8.0

# A llama-server.exe using more than this many GB at startup is stale: one this
# size has killed a suite run before. Warned about, never acted on.
LLAMA_STALE_WARN_GB = 8.0

# A job the timing cache has never seen is scheduled as if it took this long.
DEFAULT_WEIGHT = 30.0

# `import main` against a copy of the source world is the boot; it normally
# takes ~15 s. The ceiling is for a doctor that hangs, not for a slow one.
BOOT_TIMEOUT = 900.0

# How many booted worlds .probe_cache keeps (most recently used first).
BOOT_CACHE_KEEP = 3

# Scratch older than this belongs to a run that is over (or died): a
# sovereign_probe_run_* dir, or a boot that never published into the cache.
# Anything younger may be another session's run in progress.
STALE_SCRATCH_SECONDS = 24 * 3600

# The engine code the boot key covers: every *.py under backend/ except
# probes, and except these directories (environments, data, scratch).
BOOT_KEY_SKIP_DIRS = {".venv", "node_modules", "worlds", "__pycache__", "prompt_ring",
                      ".probe_cache", "models", "ai"}


def timeout_for(probe_name: str, override: Optional[float]) -> float:
    """Seconds this probe is allowed. An explicit --timeout beats the table."""
    if override is not None:
        return override
    return SLOW_PROBES.get(probe_name, DEFAULT_TIMEOUT)


def parse_probe_output(stdout: str, stderr: str, returncode: int) -> Tuple[bool, str, int, int, List[str]]:
    """Parse stdout/stderr of a probe run.

    Returns (crashed, crash_reason, passed_count, failed_count, failures_list).
    The exit code is the arbiter: with no 'N passed, M failed' summary line a
    probe is CRASHED only if it exited nonzero. (SKIPPED is decided by the
    caller, from find_skip_line, once the counts are known.)
    """
    combined = stdout + "\n" + stderr
    lines = [line.strip() for line in combined.splitlines() if line.strip()]

    summary_match = None
    for line in reversed(lines):
        m = re.search(r"\b(\d+)\s+passed,\s+(\d+)\s+failed\b", line, re.IGNORECASE)
        if m:
            summary_match = m
            break

    if not summary_match:
        # NOT EVERY PROBE SIGNS THE CONTRACT, AND A MISSING SIGNATURE IS NOT A
        # CRASH. Roughly a third of the suite predates "N passed, M failed":
        # station_probe ended on a bare "station_probe 39/39" (it signs since
        # 2026-10-05), temp_traits_probe on "ALL ... PASSED CLEANLY (6/6)!",
        # perf_baseline_probe printed raw JSON (retired 2026-10-05), and
        # drama_probe prints its own PASS / ok
        # lines and stop. The first full-suite run called all of those CRASHED
        # and buried the four that had really died.
        #
        # The exit code is the arbiter, because it is the one thing every probe
        # in the suite really does mean: they all sys.exit(1) on failure. A
        # summary line, where one exists, only supplies nicer counts.
        if returncode == 0:
            passed = 0
            for line in reversed(lines):
                m2 = RE_RATIO.search(line)
                if m2 and int(m2.group(2)) > 0:
                    passed = int(m2.group(1))
                    break
            if not passed:
                passed = sum(1 for ln in lines
                             if ln.startswith(("PASS", "ok ", "[probe] PASS")))
            return False, "", passed, 0, []

        reason = ("Exited %d with no test summary (crashed, or died before it "
                  "could report)" % returncode)
        if stderr.strip():
            reason += ":\n" + stderr.strip()[-1500:]
        elif lines:
            reason += ":\n" + "\n".join(lines[-5:])
        return True, reason, 0, 0, []

    passed_count = int(summary_match.group(1))
    failed_count = int(summary_match.group(2))

    failures: List[str] = []
    orig_lines = (stdout + "\n" + stderr).splitlines()

    # Method 1: Look for FAILED: header followed by indented lines
    in_failed_block = False
    for line in orig_lines:
        sline = line.strip()
        if sline == "FAILED:":
            in_failed_block = True
            continue
        if in_failed_block:
            if line.startswith("  ") or line.startswith("\t"):
                test_name = sline
                if test_name.startswith("FAILED:"):
                    test_name = test_name.split("FAILED:", 1)[1].strip()
                if test_name and test_name not in failures:
                    failures.append(test_name)
            else:
                in_failed_block = False

    # Method 2: Look for 'FAILED: <name>' lines
    if len(failures) < failed_count:
        for line in orig_lines:
            sline = line.strip()
            if sline.startswith("FAILED:") and sline != "FAILED:":
                test_name = sline.split("FAILED:", 1)[1].strip()
                if test_name and test_name not in failures:
                    failures.append(test_name)

    # Method 3: Look for 'FAIL <name>' lines from check()
    if len(failures) < failed_count:
        for line in orig_lines:
            sline = line.strip()
            m = re.match(r"^FAIL(?:\s*:\s*|\s+)(.+)$", sline)
            if m:
                raw_fail = m.group(1).strip()
                if " — " in raw_fail:
                    test_name = raw_fail.split(" — ", 1)[0].strip()
                elif " -- " in raw_fail:
                    test_name = raw_fail.split(" -- ", 1)[0].strip()
                else:
                    test_name = raw_fail
                if test_name and test_name not in failures:
                    failures.append(test_name)

    if failed_count > 0 and not failures:
        failures = [f"unnamed failure (probe reported {failed_count} failed)"]

    return False, "", passed_count, failed_count, failures


def find_skip_line(stdout: str, stderr: str) -> str:
    """The first line a probe printed that says it SKIPPED, or ''."""
    for line in (stdout + "\n" + stderr).splitlines():
        if RE_SKIP.match(line):
            return line.strip()
    return ""


def load_baseline(baseline_path: str, world_id: str) -> dict:
    """Load baseline dictionary from JSON file."""
    if os.path.exists(baseline_path):
        try:
            with open(baseline_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("schema_version", 1)
                data.setdefault("known_failures", {})
                return data
        except Exception as ex:
            print(f"Warning: Failed to load baseline from {baseline_path}: {ex}", file=sys.stderr)
    return {
        "schema_version": 1,
        "generated_from_world": world_id,
        "known_failures": {},
    }


def save_baseline(baseline_path: str, baseline_data: dict):
    """Save baseline dictionary to JSON file."""
    os.makedirs(os.path.dirname(os.path.abspath(baseline_path)), exist_ok=True)
    with open(baseline_path, "w", encoding="utf-8") as f:
        json.dump(baseline_data, f, indent=2)
        f.write("\n")


# ---------------------------------------------------------------------------
# Timing cache: {job_name: seconds}, shared by every checkout through MAIN.
# ---------------------------------------------------------------------------

def load_timings(path: str) -> Dict[str, float]:
    """The remembered duration of every job, or {} if the cache is missing or corrupt."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    out: Dict[str, float] = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            out[k] = float(v)
    return out


def save_timings(path: str, fresh: Dict[str, float]):
    """Merge this run's durations into the cache on disk and write it back.

    The file is re-read first so a concurrent run's entries survive, and
    replaced atomically so a reader never sees half a file.
    """
    if not fresh:
        return
    merged = load_timings(path)
    merged.update({k: round(v, 1) for k, v in fresh.items()})
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(merged.items())), f, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except Exception as ex:
        print(f"Warning: could not write the timing cache {path}: {ex}", file=sys.stderr)
        try:
            os.remove(tmp)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Child processes
# ---------------------------------------------------------------------------

_LOCK = threading.Lock()
_LIVE: Set[subprocess.Popen] = set()
_STOPPING = threading.Event()


class _Stopped(Exception):
    """The run is being interrupted: the job must not start a child."""


def kill_tree(p: subprocess.Popen):
    """Kill a child AND everything it spawned.

    KILL THE TREE, NOT THE SHIM. The venv python.exe is a launcher that starts
    the real interpreter as its CHILD, so p.kill() on Windows ends only the
    launcher: the real probe is orphaned, keeps running, and keeps its world
    copy locked. religion_gen_probe also spawns a forge grandchild.
    """
    if p.poll() is not None:
        return
    if os.name == "nt":
        r = subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
        if r.returncode == 0:
            return
    try:
        p.kill()
    except Exception:
        pass


def stop_all_children() -> int:
    """Refuse any new child, then tree-kill every live one. Returns how many."""
    with _LOCK:
        _STOPPING.set()
        live = list(_LIVE)
    for p in live:
        kill_tree(p)
    return len(live)


def run_child(cmd: List[str], cwd: str, env: Dict[str, str],
              timeout: float) -> Tuple[Optional[int], str, str, bool]:
    """Run one child to completion, or to its timeout and a tree kill.

    Returns (returncode, stdout, stderr, timed_out). Output is decoded as
    UTF-8 whatever the console's codepage is (the children are told to write
    UTF-8 through PYTHONIOENCODING). Raises _Stopped if the run is stopping.
    """
    with _LOCK:
        if _STOPPING.is_set():
            raise _Stopped()
        p = subprocess.Popen(
            cmd, cwd=cwd, env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
        )
        _LIVE.add(p)
    try:
        try:
            out, err = p.communicate(timeout=timeout)
            return p.returncode, out or "", err or "", False
        except subprocess.TimeoutExpired:
            kill_tree(p)
            try:
                out, err = p.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                out, err = "", "(output lost: the pipes were still open 60s after the tree kill)"
            return p.returncode, out or "", err or "", True
    except BaseException:
        # Ctrl+C lands on the main thread, i.e. during the boot: the boot's
        # tree must not outlive the runner.
        kill_tree(p)
        raise
    finally:
        with _LOCK:
            _LIVE.discard(p)


# ---------------------------------------------------------------------------
# The booted master and its cache
# ---------------------------------------------------------------------------
#
# THE TESTBED PREDATES THE SCHEMA. Probes that do not `import main` open the
# world exactly as it was saved, and the 2026-09-07 testbed has no
# Character.needs_live, seen_by_lord_min or drink_cups: the engine logged
# "[needs] read skipped: Binder exception: Cannot find property needs_live"
# ~580 times in one run and silently took a degraded path, so those probes
# were testing an engine the game never runs. One boot (`import main` against
# a copy) adds the columns and leaves a clean world.kuzu. A second boot is NOT
# cheaper (13.1 s then 13.3 s — the doctors redo their work), so booting the
# master buys FIDELITY, not speed; the cache is what makes it free.

def boot_cache_key(src_db: str, backend_dir: str) -> str:
    """First 16 hex of sha1 over the source world's identity and the engine code.

    Probe files are left out, so iterating on a probe does not force a
    re-boot; engine code is in, because the boot's doctors ARE engine code.
    """
    h = hashlib.sha1()
    st = os.stat(src_db)
    h.update(f"src|{os.path.normcase(os.path.abspath(src_db))}|{st.st_size}|{st.st_mtime_ns}\n"
             .encode("utf-8"))
    wal = src_db + ".wal"
    if os.path.exists(wal):
        wst = os.stat(wal)
        h.update(f"wal|{wst.st_size}|{wst.st_mtime_ns}\n".encode("utf-8"))
    for root, dirs, files in os.walk(backend_dir):
        dirs[:] = sorted(d for d in dirs
                         if d not in BOOT_KEY_SKIP_DIRS and not d.startswith("sovereign_probe_run_"))
        for fname in sorted(files):
            if not fname.endswith(".py") or "probe" in fname:
                continue
            full = os.path.join(root, fname)
            try:
                with open(full, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            rel = os.path.relpath(full, backend_dir).replace(os.sep, "/")
            h.update(rel.encode("utf-8") + b"\0" + data + b"\0")
    return h.hexdigest()[:16]


# A RUN'S LEASE ON ITS BOOT (10-28, world-titles): two runs at once (two sessions, or a base
# A/B beside a branch run) pruned each other's master mid-run - 328 jobs "crashed" on a vanished
# world.kuzu. A run now holds .lease-<pid> in the entry it uses; the prune skips any entry with a
# lease younger than LEASE_MAX_AGE (a run that died leaves one that expires), and the run removes
# its lease at exit.
LEASE_MAX_AGE = 12 * 3600.0


def _take_lease(entry: str):
    lease = os.path.join(entry, f".lease-{os.getpid()}")
    try:
        with open(lease, "w", encoding="utf-8") as f:
            f.write(str(time.time()))
    except OSError:
        return
    import atexit

    def _drop():
        try:
            os.remove(lease)
        except OSError:
            pass
    atexit.register(_drop)


def _leased(entry: str) -> bool:
    now = time.time()
    try:
        names = os.listdir(entry)
    except OSError:
        return False
    for n in names:
        if n.startswith(".lease-"):
            try:
                if now - os.path.getmtime(os.path.join(entry, n)) < LEASE_MAX_AGE:
                    return True
            except OSError:
                continue
    return False


def prune_boot_cache(cache_root: str, keep_key: str):
    """Keep the BOOT_CACHE_KEEP most recently modified entries, delete the rest.

    Also clears a boot temp dir that has sat unpublished for a day: its run
    died mid-boot. A younger one may be another run booting right now.
    """
    try:
        names = os.listdir(cache_root)
    except OSError:
        return
    now = time.time()
    entries = []
    for name in names:
        path = os.path.join(cache_root, name)
        if not os.path.isdir(path):
            continue
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        if re.fullmatch(r"[0-9a-f]{16}", name):
            entries.append((mtime, name, path))
        elif name.startswith("_boot_") and now - mtime > STALE_SCRATCH_SECONDS:
            shutil.rmtree(path, ignore_errors=True)
    entries.sort(reverse=True)
    for _mtime, name, path in entries[BOOT_CACHE_KEEP:]:
        if name == keep_key or _leased(path):
            continue
        shutil.rmtree(path, ignore_errors=True)
        print(f"boot cache: pruned {name}")


def boot_master(python_exe: str, backend_dir: str, src_db: str,
                cache_root: str, fallback_dir: str) -> Tuple[str, str]:
    """Return (master_db, header_label) for a BOOTED copy of src_db.

    On a cache hit the cached world is used as the master directly. On a miss
    the source is copied into a temp dir under the cache, booted there with
    `import main` (this checkout's code), and os.replace()d into place.
    """
    key = boot_cache_key(src_db, backend_dir)
    entry = os.path.join(cache_root, key)
    entry_db = os.path.join(entry, "world.kuzu")
    if os.path.exists(entry_db):
        print(f"boot cache: hit {key}")
        try:
            os.utime(entry, None)   # most recently USED survives the prune
        except OSError:
            pass
        _take_lease(entry)
        prune_boot_cache(cache_root, key)
        return entry_db, f"booted (cache hit {key})"

    print(f"boot cache: miss {key} — booting (~15 s)")
    os.makedirs(cache_root, exist_ok=True)
    boot_dir: Optional[str] = tempfile.mkdtemp(prefix=f"_boot_{key}_", dir=cache_root)
    try:
        boot_db = os.path.join(boot_dir, "world.kuzu")
        shutil.copyfile(src_db, boot_db)
        if os.path.exists(src_db + ".wal"):
            shutil.copyfile(src_db + ".wal", boot_db + ".wal")

        env = os.environ.copy()
        env["SOVEREIGN_WORLD_DIR"] = normalize_windows_path(boot_dir)
        env["SOVEREIGN_PROBE_SRC_DB"] = normalize_windows_path(boot_db)
        env["SOVEREIGN_PROMPT_LOG_DIR"] = normalize_windows_path(boot_dir)
        env["SOVEREIGN_NO_LLM"] = "1"
        env.setdefault("SOVEREIGN_LLM", "local")
        env["PYTHONIOENCODING"] = "utf-8"
        # `import main` IS the boot (boot_perf_probe: "THE IMPORT IS THE BOOT").
        rc, out, err, timed_out = run_child(
            [python_exe, "-u", "-c",
             "import main; from db import first_arrival; first_arrival.run(main)"],
            cwd=backend_dir, env=env, timeout=BOOT_TIMEOUT,
        )
        if timed_out or rc != 0 or not os.path.exists(boot_db):
            tail = (out + "\n" + err).strip().splitlines()[-60:]
            if tail:
                print("\n".join(tail))
            if timed_out:
                why = f"timed out after {BOOT_TIMEOUT:.0f}s"
            elif rc != 0:
                why = f"exited {rc}"
            else:
                why = "left no world.kuzu behind"
            print(f"Error: the world does not boot on this code (`import main` {why}). "
                  f"Nothing downstream would mean anything; pass --raw-world to run "
                  f"the probes on the unbooted source anyway.", file=sys.stderr)
            sys.exit(2)

        total_line = next((ln.strip() for ln in (out + "\n" + err).splitlines()
                           if ln.strip().startswith("[boot]") and "TOTAL" in ln), "")
        print(total_line or "(the boot printed no [boot] ... TOTAL line)")

        # Publish. A concurrent run that missed the same key may have
        # published first; theirs is the same boot of the same code, so use it.
        # A virus scanner can hold a handle for a moment, hence the retries.
        last_err: Optional[OSError] = None
        for _attempt in range(5):
            try:
                os.replace(boot_dir, entry)
                boot_dir = None
                break
            except OSError as ex:
                if os.path.exists(entry_db):
                    print(f"boot cache: a concurrent run published {key} first — using theirs")
                    break
                last_err = ex
                time.sleep(0.5)
        if boot_dir is not None and not os.path.exists(entry_db):
            # Could not publish: run on this boot anyway, uncached.
            os.makedirs(fallback_dir, exist_ok=True)
            fb_db = os.path.join(fallback_dir, "world.kuzu")
            shutil.copyfile(boot_db, fb_db)
            if os.path.exists(boot_db + ".wal"):
                shutil.copyfile(boot_db + ".wal", fb_db + ".wal")
            print(f"Warning: could not publish the booted world into the cache "
                  f"({last_err}); using an uncached copy for this run.", file=sys.stderr)
            return fb_db, f"booted now (NOT cached: {key})"
        _take_lease(entry)
        prune_boot_cache(cache_root, key)
        return entry_db, f"booted now ({key})"
    finally:
        if boot_dir and os.path.isdir(boot_dir):
            shutil.rmtree(boot_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Scratch housekeeping
# ---------------------------------------------------------------------------

def dir_size_bytes(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for fname in files:
            try:
                total += os.path.getsize(os.path.join(root, fname))
            except OSError:
                pass
    return total


def sweep_stale_scratch(here: str):
    """Delete sovereign_probe_run_* dirs over a day old; never a younger one.

    Failed and crashed jobs' copies are kept for autopsy after a run, and a
    run killed outright leaves its whole scratch behind. A younger dir may be
    another session's run in progress.
    """
    now = time.time()
    try:
        names = sorted(os.listdir(here))
    except OSError:
        return
    for name in names:
        if not name.startswith("sovereign_probe_run_"):
            continue
        path = os.path.join(here, name)
        if not os.path.isdir(path):
            continue
        try:
            age = now - os.path.getmtime(path)
        except OSError:
            continue
        if age < STALE_SCRATCH_SECONDS:
            continue
        size_mb = dir_size_bytes(path) / (1024 * 1024)
        shutil.rmtree(path, ignore_errors=True)
        note = " (partly: some files were locked)" if os.path.exists(path) else ""
        print(f"Removed stale scratch: {path} ({size_mb:.1f} MB, {age / 3600:.0f} h old){note}")


def cleanup_scratch(tmp_root: str, job_results: List["ProbeResult"], keep_temp: bool):
    """End-of-run cleanup of this run's scratch.

    CLEAN UP AFTERWARDS (user rule, 2026-11-03). This used to keep failed and
    crashed jobs' copies for autopsy until the 24-hour sweep, and the sweep
    only looked in the checkout it ran from: by 11-03 443 kept dirs held
    324 GB across the worktrees and a core run died of ENOSPC. Every run now
    removes ALL of its scratch, failed copies included; pass --keep-temp to
    keep the run's worlds for autopsy (and delete them yourself when done).
    """
    if keep_temp:
        print(f"\nTemporary probe runs preserved at: {tmp_root} (delete it when done)")
        return
    shutil.rmtree(tmp_root, ignore_errors=True)
    if os.path.exists(tmp_root):
        print(f"\nScratch partly left behind (locked files): {tmp_root}")
    elif any(r.crashed or r.failures for r in job_results):
        print("\nScratch removed; re-run a red probe with --keep-temp to keep its world.")


# ---------------------------------------------------------------------------
# Machine memory: the free-RAM gate and the stale-llama-server warning
# ---------------------------------------------------------------------------
#
# LOW MEMORY MUST NOT BE ANSWERED WITH MORE PROCESSES (2026-10-14). Every probe
# process holds ~2-4 GB (2.75 GB on average, measured at -j 12) and religion_gen_probe's forge child ~3.2 GB, and a
# stale llama-server that has grown large has killed a suite run before. The
# runner now looks at free physical RAM before every launch and, while it is
# short, waits for a running job to finish instead of piling another on. It
# never holds an idle suite, so it cannot deadlock.

class _MemoryStatusEx(ctypes.Structure):
    """Win32 MEMORYSTATUSEX, for GlobalMemoryStatusEx."""
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def free_ram_bytes() -> Optional[int]:
    """Free memory in bytes, or None if this platform cannot say.

    Windows: GlobalMemoryStatusEx through ctypes (psutil is not installed here
    and must not become a dependency) - the LESSER of the available physical
    RAM (ullAvailPhys) and the available COMMIT (ullAvailPageFile: the commit
    limit less the commit charge). Windows refuses allocations, and programs
    die, when the commit runs out even with RAM free: on 2026-10-24/25 night
    processes were stopped for low memory while this gate, reading RAM only,
    saw plenty (61.6 GB RAM, 74.6 GB commit limit; three sims, eight probes and
    llama-server held ~57 GB of commit). Elsewhere: SC_AVPHYS_PAGES * SC_PAGE_SIZE.
    """
    try:
        if os.name == "nt":
            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(stat)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return None
            return int(min(stat.ullAvailPhys, stat.ullAvailPageFile))
        return int(os.sysconf("SC_AVPHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, ValueError, OSError):
        return None


def free_ram_gb() -> Optional[float]:
    b = free_ram_bytes()
    return None if b is None else b / (1024 ** 3)


def llama_server_memory() -> Optional[Tuple[int, float]]:
    """(process count, summed working set in GB) of llama-server.exe, or None.

    None means none is running or this platform has no tasklist. Uses
    `tasklist` (psutil is not installed): its CSV row is
    "name","pid","session","session#","mem usage" with the last column like
    "12,345,678 K", so only the digits of it are read.
    """
    if os.name != "nt":
        return None
    try:
        r = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq llama-server.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    count = 0
    total_kb = 0
    for row in csv.reader(r.stdout.splitlines()):
        if len(row) >= 5 and row[0].strip().lower() == "llama-server.exe":
            digits = re.sub(r"\D", "", row[4])
            if digits:
                count += 1
                total_kb += int(digits)
    return (count, total_kb / (1024 * 1024)) if count else None


def report_memory(gate: "MemoryGate"):
    """Startup lines: free RAM, the gate's threshold, and a bloated llama-server."""
    free = gate._read()
    if free is None:
        print("Free RAM: unreadable on this platform — memory gate off")
    elif gate.enabled:
        print(f"Free RAM: {free:.1f} GB (memory gate: no new job while below "
              f"{gate.min_free_gb:.1f} GB with another running)")
    else:
        print(f"Free RAM: {free:.1f} GB (memory gate off)")
    llama = llama_server_memory()
    if llama is not None:
        count, gb = llama
        print(f"llama-server.exe: {gb:.1f} GB in use"
              + (f" across {count} processes" if count > 1 else ""))
        if gb > LLAMA_STALE_WARN_GB:
            print(f"WARNING: llama-server.exe is using {gb:.1f} GB (over {LLAMA_STALE_WARN_GB:.0f} GB) — "
                  f"a stale llama-server this size has killed a suite run before; "
                  f"consider restarting it.")


class MemoryGate:
    """Decides, before each launch, whether low free RAM should hold it.

    must_hold() is asked by the dispatcher only (one thread), so it keeps its
    counters without a lock. A hold lasts until free RAM recovers; jobs that
    finish meanwhile are NOT replaced, so a short machine sheds parallelism
    until it has room again. It never applies with nothing running, which is
    what keeps it from deadlocking the suite.
    """

    def __init__(self, min_free_gb: float, read_free_gb=None):
        self.min_free_gb = min_free_gb
        self._read = read_free_gb or free_ram_gb
        # 0 turns the gate off, and so does a platform that cannot read RAM.
        self.enabled = min_free_gb > 0 and self._read() is not None
        self.holds = 0
        self.held_seconds = 0.0
        self._since: Optional[float] = None

    def must_hold(self, n_running: int) -> bool:
        """True if the launch about to happen must wait a little longer."""
        if not self.enabled or n_running < 1:
            return False   # an idle suite always starts: the gate must not deadlock it
        free = self._read()
        if free is None or free >= self.min_free_gb:
            return False
        # NO ONE-FOR-ONE SWAP. Letting a finished job's slot refill while RAM is
        # still short (the first cut did) only ever shed ONE slot: the suite sat
        # at n-1 jobs on a starving machine instead of backing off.
        if self._since is None:
            self._since = time.time()
            self.holds += 1
            if self.holds == 1:
                with _LOCK:
                    print(f"Memory gate: free RAM {free:.1f} GB is below "
                          f"{self.min_free_gb:.1f} GB with {n_running} job(s) running — "
                          f"holding new launches until it recovers.")
        return True

    def released(self):
        """A launch went ahead (or nothing was waiting): close any open hold."""
        if self._since is not None:
            self.held_seconds += time.time() - self._since
            self._since = None

    def summary(self) -> str:
        if not self.enabled:
            return "off"
        return (f"held a launch {self.holds} time(s), {self.held_seconds:.1f}s in total "
                f"(below {self.min_free_gb:.1f} GB free)")


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

class RunContext:
    """What every worker needs, read-only apart from the completion counter."""

    def __init__(self, here: str, python_exe: str, master_db: str, tmp_root: str,
                 timeout_override: Optional[float], keep_temp: bool, verbose: bool,
                 known_failures: Dict[str, List[str]], total: int):
        self.here = here
        self.python_exe = python_exe
        self.master_db = master_db
        self.tmp_root = tmp_root
        self.timeout_override = timeout_override
        self.keep_temp = keep_temp
        self.verbose = verbose
        self.known_failures = known_failures
        self.total = total
        self.done = 0   # guarded by _LOCK


def classify(r: ProbeResult, expected: Set[str]) -> Tuple[str, List[str], List[str], List[str]]:
    """(status, new_fails, known_fails, stale_entries) against a baseline entry."""
    if r.crashed:
        return "CRASHED", [], [], []
    if r.skipped:
        return "SKIPPED", [], [], []
    actual = set(r.failures)
    new_fails = sorted(actual - expected)
    known_fails = sorted(actual & expected)
    stale_entries = sorted(expected - actual)
    if new_fails:
        status = "NEW-FAIL"
    elif known_fails:
        status = "KNOWN-FAIL"
    else:
        status = "PASS"
    return status, new_fails, known_fails, stale_entries


def job_report_lines(r: ProbeResult, ctx: RunContext, done: int) -> List[str]:
    """The completion line of one job (and its -v output block)."""
    # A shard is classified against its PARENT probe's baseline entry.
    expected = set(ctx.known_failures.get(r.probe_name, []))
    status, new_fails, known_fails, stale_entries = classify(r, expected)
    tag = f"[{done}/{ctx.total}] {r.job_name:<30}"
    dur = f"({r.duration:.1f}s)"
    lines: List[str] = []
    if status == "CRASHED":
        lines.append(f"{tag} CRASHED {dur}")
        first_reason_line = r.crash_reason.strip().splitlines()[0] if r.crash_reason.strip() else "Unknown crash"
        lines.append(f"       Crash reason: {first_reason_line}")
    elif status == "SKIPPED":
        lines.append(f"{tag} SKIPPED (0 passed, 0 failed) {dur}")
        lines.append(f"       Skip reason: {r.skip_reason}")
    else:
        if status == "PASS":
            lines.append(f"{tag} PASS ({r.passed_count} passed, 0 failed) {dur}")
        else:
            lines.append(f"{tag} {status} ({r.passed_count} passed, {r.failed_count} failed) {dur}")
        for nf in new_fails:
            lines.append(f"       NEW FAIL: {nf}")
        for kf in known_fails:
            lines.append(f"       [known]   {kf}")
        # A shard's missing baseline entry is not stale: another shard may
        # hold it. Stale entries are judged on the merged result only.
        if r.shard is None:
            for se in stale_entries:
                lines.append(f"       [stale baseline - now passing] {se}")
    if ctx.verbose:
        if r.raw_stdout.strip():
            lines.append(f"--- stdout: {r.job_name} ---")
            lines.append(r.raw_stdout.strip())
        if r.raw_stderr.strip():
            lines.append(f"--- stderr: {r.job_name} ---")
            lines.append(r.raw_stderr.strip())
        lines.append("--------------")
    return lines


def run_job(job: Job, ctx: RunContext) -> Optional[ProbeResult]:
    """Copy the master, run one probe (or shard) on the copy, parse, report.

    Returns None when the run is being interrupted: that job did not finish
    on its own terms and must not be reported or remembered.
    """
    if _STOPPING.is_set():
        return None
    r = ProbeResult(job.probe_name, job.probe_file, job.name)
    r.shard = job.shard
    work_dir = os.path.join(ctx.tmp_root, "probe_" + safe_dir_name(job.name))
    r.work_dir = work_dir
    probe_timeout = timeout_for(job.probe_name, ctx.timeout_override)
    r.timeout_s = probe_timeout
    t0 = time.time()
    try:
        os.makedirs(work_dir, exist_ok=True)
        probe_db = os.path.join(work_dir, "world.kuzu")
        # Mark the master USED at every job, not only at the run's start: the
        # cache keeps the BOOT_CACHE_KEEP most recently used entries, and a
        # long -j 1 run used to be pruned from under itself when other
        # sessions booted other code meanwhile (10-27: every later job
        # "crashed" in 0.0s on a vanished world.kuzu).
        try:
            os.utime(os.path.dirname(ctx.master_db), None)
        except OSError:
            pass
        shutil.copyfile(ctx.master_db, probe_db)
        if os.path.exists(ctx.master_db + ".wal"):
            shutil.copyfile(ctx.master_db + ".wal", probe_db + ".wal")

        env = os.environ.copy()
        env["SOVEREIGN_WORLD_DIR"] = normalize_windows_path(work_dir)
        env["SOVEREIGN_PROBE_SRC_DB"] = normalize_windows_path(probe_db)
        # Scratch worlds and prompt forensics land in the job's OWN dir: fixed
        # dirs beside the probes were shared by every parallel job and every
        # concurrent run, and the prompt ring overwrote the live game's.
        env["SOVEREIGN_PROBE_WORK_DIR"] = normalize_windows_path(work_dir)
        env["SOVEREIGN_PROMPT_LOG_DIR"] = normalize_windows_path(work_dir)
        # FORCE UTF-8 BOTH ENDS. Launched from PowerShell, a child's "£" came
        # back as "Â£", so a KNOWN failure ("narrator gold clamp present (£3 a
        # scene)") was filed as NEW plus a stale baseline entry. Not PYTHONUTF8:
        # that changes the default encoding of every open() inside the probes.
        env["PYTHONIOENCODING"] = "utf-8"
        env.setdefault("SOVEREIGN_NO_LLM", "1")
        env.setdefault("SOVEREIGN_LLM", "local")   # a probe never reads the player's provider
        # THE GAME'S KUZU IN EVERY CHILD (2026-10-14): probe_site/sitecustomize.py
        # installs kuzu_stmt_cache before the probe's first line. Without it a
        # probe that never imports main leaked ~230 KB per parameterised
        # execute; each war_probe shard reached 7-8 GB and ran the suite out of
        # memory. PYTHONPATH reaches the probe's own children (the forge) too.
        env["PYTHONPATH"] = os.pathsep.join(
            p for p in (os.path.join(ctx.here, "probe_site"), env.get("PYTHONPATH")) if p)
        if job.shard:
            env["SOVEREIGN_PROBE_SHARD"] = job.shard
        else:
            env.pop("SOVEREIGN_PROBE_SHARD", None)

        t0 = time.time()
        rc, out, err, timed_out = run_child(
            [ctx.python_exe, "-u", os.path.join(ctx.here, job.probe_file)],
            cwd=ctx.here, env=env, timeout=probe_timeout,
        )
        r.duration = time.time() - t0
        r.ran = True
        if _STOPPING.is_set():
            return None
        r.raw_stdout = out
        r.raw_stderr = err
        if timed_out:
            r.crashed = True
            r.timed_out = True
            r.crash_reason = f"Process timed out after {probe_timeout}s (process tree killed)"
        else:
            crashed, crash_reason, passed_count, failed_count, failures = parse_probe_output(
                out, err, rc if rc is not None else 1
            )
            r.crashed = crashed
            r.crash_reason = crash_reason
            r.passed_count = passed_count
            r.failed_count = failed_count
            r.failures = failures
            if not crashed and rc == 0 and passed_count == 0 and failed_count == 0:
                skip_line = find_skip_line(out, err)
                # CHECKED NOTHING IS NOT GREEN (2026-10-05). clock_perf and
                # perf_baseline exited 0 having asserted nothing and were
                # counted PASS (0 passed, 0 failed) in every suite run. With or
                # without a SKIP line, a probe that checked nothing is SKIPPED.
                r.skipped = True
                r.skip_reason = skip_line or (
                    "checked nothing: exited 0 with 0 passed, 0 failed and no SKIP line")
    except _Stopped:
        return None
    except Exception as ex:
        r.duration = time.time() - t0
        r.crashed = True
        r.crash_reason = f"Execution error: {ex}"
    r.summed_seconds = r.duration

    with _LOCK:
        if _STOPPING.is_set():
            return None
        ctx.done += 1
        print("\n".join(job_report_lines(r, ctx, ctx.done)))

    # FREE THE COPY AS SOON AS THE PROBE IS DONE WITH IT. Each copy is a
    # whole ~250 MB world and the suite is 68 probes: keeping them all
    # until the end peaked at ~17 GB of scratch for no reason at all.
    # Kept on --keep-temp; a FAILED or CRASHED probe's copy lives until the
    # end of the run (cleanup_scratch removes it then: clean up afterwards).
    if not ctx.keep_temp and not r.crashed and not r.failures:
        shutil.rmtree(work_dir, ignore_errors=True)
    return r


def next_launchable(queue: List[Job], running: List[Job]) -> Optional[int]:
    """Index in queue of the job to start next, or None if nothing may start.

    THE LLM LANE (2026-10-14). The queue is longest-first and stays that way:
    this only SKIPS a job whose probe is in LLM_PROBES while another such job
    is running, so the rest of the queue keeps flowing around it and the
    skipped job is the first one taken once the lane is free. The wait lives
    HERE, in the dispatcher, not in a worker thread: a job parked in a worker
    would hold a slot while it waited, and LLM probes with similar durations
    sit next to each other in longest-first order.
    """
    lane_busy = any(j.probe_name in LLM_PROBES for j in running)
    for i, job in enumerate(queue):
        if lane_busy and job.probe_name in LLM_PROBES:
            continue
        return i
    return None


def run_pool(ordered: List[Job], ctx: RunContext, n_jobs: int,
             gate: Optional["MemoryGate"] = None) -> Tuple[List[ProbeResult], bool]:
    """Run every job, n_jobs at a time, in the order given.

    Returns (job_results, interrupted). The main thread dispatches: it hands a
    job to the pool only when a worker is free, the LLM lane allows it and the
    memory gate lets it start, and otherwise waits, in short slices, so Ctrl+C
    reaches it promptly; on Ctrl+C every live child TREE is killed and no
    queued job starts.
    """
    if gate is None:
        gate = MemoryGate(0.0)
    results: List[ProbeResult] = []
    interrupted = False
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=n_jobs, thread_name_prefix="probe")
    queue: List[Job] = list(ordered)
    running: Dict[concurrent.futures.Future, Job] = {}
    try:
        while queue or running:
            while queue and len(running) < n_jobs:
                idx = next_launchable(queue, list(running.values()))
                if idx is None:
                    gate.released()   # the lane, not the gate, is what holds it
                    break
                if gate.must_hold(len(running)):
                    break
                gate.released()
                job = queue.pop(idx)
                running[executor.submit(run_job, job, ctx)] = job
            if not running:
                # Unreachable: the lane needs a running job to block and the
                # gate never holds an idle suite. A silent spin would be worse.
                raise RuntimeError("scheduler stalled: %d queued, nothing running" % len(queue))
            # This wait is also the gate's ~1 s poll.
            done, _still = concurrent.futures.wait(
                set(running), timeout=1.0, return_when=concurrent.futures.FIRST_COMPLETED)
            for fut in done:
                job = running.pop(fut)
                try:
                    res = fut.result()
                except Exception as ex:
                    res = ProbeResult(job.probe_name, job.probe_file, job.name)
                    res.shard = job.shard
                    res.crashed = True
                    res.crash_reason = f"Runner error: {ex}"
                    with _LOCK:
                        ctx.done += 1
                        print("\n".join(job_report_lines(res, ctx, ctx.done)))
                if res is not None:
                    results.append(res)
    except KeyboardInterrupt:
        interrupted = True
        killed = stop_all_children()
        print(f"\nInterrupted: killed {killed} running probe process tree(s); "
              f"no queued probe will start.")
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
        gate.released()
    return results, interrupted


def merge_results(job_results: List[ProbeResult]) -> List[ProbeResult]:
    """One result per PROBE, sorted by name: a split probe's shards folded together.

    passed/failed are summed, failures unioned in shard order, crashed if ANY
    shard crashed (the reason names each crashed shard), duration is the
    slowest shard and summed_seconds the total.
    """
    by_probe: Dict[str, List[ProbeResult]] = {}
    for r in job_results:
        by_probe.setdefault(r.probe_name, []).append(r)
    merged: List[ProbeResult] = []
    for name in sorted(by_probe):
        parts = by_probe[name]
        if len(parts) == 1 and parts[0].shard is None:
            merged.append(parts[0])
            continue
        parts.sort(key=lambda p: shard_index(p.shard))
        m = ProbeResult(name, parts[0].probe_file)
        m.shard_count = len(parts)
        m.ran = any(p.ran for p in parts)
        m.passed_count = sum(p.passed_count for p in parts)
        m.failed_count = sum(p.failed_count for p in parts)
        for p in parts:
            for f in p.failures:
                if f not in m.failures:
                    m.failures.append(f)
        crashed = [p for p in parts if p.crashed]
        if crashed:
            m.crashed = True
            m.timed_out = any(p.timed_out for p in crashed)
            m.crash_reason = "\n".join(
                f"{p.job_name}: {p.crash_reason.strip() or 'Unknown crash'}" for p in crashed)
        elif all(p.skipped for p in parts):
            m.skipped = True
            m.skip_reason = parts[0].skip_reason
        m.duration = max(p.duration for p in parts)
        m.summed_seconds = sum(p.duration for p in parts)
        merged.append(m)
    return merged


def build_arg_parser() -> argparse.ArgumentParser:
    """Construct CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Run Sovereign probe test suite against an isolated world snapshot.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--probe",
        nargs="+",
        help="Specific probe name(s) or file(s) to run (e.g. act_probe door_probe.py). "
             "Naming a soak probe runs it; naming a split probe runs all its shards "
             "except its soak shard(s), which still need --soak.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Run all discovered probes in backend/db (default behavior) EXCEPT the "
             "soak tier (" + ", ".join(sorted(SOAK_PROBES)) + ") and the soak shards ("
             + ", ".join(soak_shard_names()) + "); add --soak for those.",
    )
    parser.add_argument(
        "--only",
        metavar="PATTERN",
        help="Run probes matching a glob pattern (fnmatch, e.g. '*door*' or 'drama*'). "
             "The soak tier is still excluded unless --soak is given.",
    )
    parser.add_argument(
        "--changed",
        nargs="?",
        const=DEFAULT_CHANGED_BASE,
        default=None,
        metavar="BASE",
        help="Run only the probes relevant to what changed since the merge-base of BASE "
             "and HEAD, plus uncommitted and untracked files (BASE defaults to "
             + DEFAULT_CHANGED_BASE + "). A probe is picked if its own file changed or "
             "its source mentions a changed backend module. Cannot be combined with "
             "--all, --probe or --only; the soak rules are the same as --all's.",
    )
    parser.add_argument(
        "--tier",
        nargs="+",
        choices=TIERS,
        metavar="TIER",
        help="Run whole tiers: core (probe_tiers.json, the merge gate, under 15 min "
             "at -j 8), weekly (every probe in neither core nor soak) and soak ("
             + ", ".join(sorted(SOAK_PROBES)) + " and " + ", ".join(soak_shard_names())
             + ", overnight). Combinable, e.g. --tier core weekly. Cannot be combined "
             "with --all, --probe, --only or --changed.",
    )
    parser.add_argument(
        "--soak",
        action="store_true",
        help="Include the soak tier (" + ", ".join(sorted(SOAK_PROBES)) + ", ~13 + ~12 + ~25 min (5 / 3 game-years, ~10 spans; SOVEREIGN_PROBE_YEARS for longer)) "
             "and the soak shards (" + ", ".join(soak_shard_names()) + ", the ten-game-year "
             "war pacing decade, ~18 min) in the default, --all, --only or --changed "
             "selection. A soak shard is left out even when its probe is named with "
             "--probe, unless --soak is given.",
    )
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=DEFAULT_JOBS,
        metavar="N",
        help="Run N jobs at once, longest first. -j 1 runs them one at a time.",
    )
    parser.add_argument(
        "--min-free-ram",
        type=float,
        default=MIN_FREE_RAM_GB,
        metavar="GB",
        help="Memory gate: do not start a new job while free physical RAM is below this "
             "many GB and another job is running. 0 turns the gate off.",
    )
    parser.add_argument(
        "--no-split",
        action="store_true",
        help="Run split probes (" + ", ".join(sorted(SPLIT_PROBES)) + ") as ONE job "
             "each instead of one job per shard.",
    )
    parser.add_argument(
        "--raw-world",
        action="store_true",
        help="Hand probes copies of the source world as-is: no boot, no boot cache.",
    )
    parser.add_argument(
        "--world",
        metavar="ID",
        help="World ID in backend/worlds/ to probe.",
    )
    parser.add_argument(
        "--world-db",
        metavar="PATH",
        help="Explicit path to world.kuzu database file.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Per-probe execution timeout in seconds. Overrides the per-probe "
             "SLOW_PROBES table; omit it to let each probe have its own.",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="Update the baseline file with results from executed probes.",
    )
    parser.add_argument(
        "--baseline",
        metavar="PATH",
        help="Custom path to probe_baseline.json.",
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        help="Preserve temporary world directories after execution.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print verbose stdout/stderr per probe.",
    )
    return parser


def main():
    # A runner piped to a file showed nothing until 8 KB had accumulated.
    # errors="replace": child output now arrives as real UTF-8, and a cp1252
    # console must not kill the runner over one arrow in a -v block.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(line_buffering=True, errors="replace")
        except (AttributeError, ValueError):
            pass
    t_start = time.time()

    parser = build_arg_parser()
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.min_free_ram < 0:
        parser.error("--min-free-ram must be 0 (gate off) or a positive number of GB")
    if args.changed is not None and (args.all or args.probe or args.only):
        parser.error("--changed selects probes by itself; it cannot be combined "
                     "with --all, --probe or --only")
    if args.tier and (args.all or args.probe or args.only or args.changed is not None):
        parser.error("--tier selects probes by itself; it cannot be combined "
                     "with --all, --probe, --only or --changed")

    here, main_checkout, python_exe, worlds_dir = locate_main_and_paths()
    backend_dir = os.path.dirname(here)
    cache_root = os.path.join(main_checkout, "backend", "db", ".probe_cache")
    timings_path = os.path.join(main_checkout, "backend", "db", ".probe_timings.json")

    if not os.path.exists(python_exe):
        print(f"Error: Python venv interpreter not found at: {python_exe}", file=sys.stderr)
        sys.exit(2)

    # Every checkout's scratch, not just this one's: a run killed outright in a
    # worktree (or a --keep-temp left lying) is otherwise never swept again.
    scratch_homes = [here, os.path.join(main_checkout, "backend", "db")]
    scratch_homes += glob.glob(os.path.join(main_checkout, ".claude", "worktrees", "*", "backend", "db"))
    seen_homes = set()
    for home in scratch_homes:
        key = os.path.normcase(os.path.abspath(home))
        if key not in seen_homes and os.path.isdir(home):
            seen_homes.add(key)
            sweep_stale_scratch(home)

    src_db, chosen_world_id = select_world_db(
        here=here,
        main_checkout=main_checkout,
        worlds_dir=worlds_dir,
        world_arg=args.world,
        world_db_arg=args.world_db,
    )

    all_probes = discover_probe_files(here)
    soak_only: Set[str] = set()
    if args.tier:
        probes_to_run, soak_only = select_tier_probes(here, all_probes, args.tier)
        # The soak tier asked for is the soak tier included; without it a
        # weekly run leaves the soak probes and shards out, as --all does.
        args.soak = args.soak or "soak" in args.tier
        print("Tier(s): " + ", ".join(t for t in TIERS if t in args.tier))
    elif args.changed is not None:
        probes_to_run = select_changed_probes(here, backend_dir, args.changed, all_probes)
    else:
        probes_to_run = filter_probes(all_probes, probe_args=args.probe, only_pattern=args.only)
    probes_to_run, soak_dropped = drop_soak_probes(
        probes_to_run, explicit=bool(args.probe), include_soak=args.soak)
    if soak_dropped:
        print("Skipping soak probe(s): "
              + ", ".join(os.path.splitext(p)[0] for p in soak_dropped)
              + " — pass --soak to include (~25 min, in parallel).")

    if not probes_to_run:
        print("No probes matched the specified selection criteria.")
        sys.exit(0)

    jobs, soak_shards_dropped = build_jobs(
        probes_to_run, split=not args.no_split, include_soak=args.soak,
        soak_only=soak_only)
    if soak_shards_dropped:
        print("Skipping soak shard(s): "
              + ", ".join(soak_shard_label(j) for j in soak_shards_dropped)
              + " — pass --soak to include (~18 min).")
    if args.no_split and not args.soak:
        whole_with_decade = [os.path.splitext(p)[0] for p in probes_to_run
                             if os.path.splitext(p)[0] in SOAK_SHARDS
                             and os.path.splitext(p)[0] in SPLIT_PROBES]
        if whole_with_decade:
            print("Note: --no-split runs " + ", ".join(whole_with_decade)
                  + " whole, so it INCLUDES its soak shard (the ~18 min war pacing decade).")

    timings = load_timings(timings_path)
    for job in jobs:
        # Cold cache (a fresh checkout, a renamed probe): the heavyweights'
        # ceilings are a fair guess at their ORDER, so they still start first.
        job.weight = timings.get(job.name,
                                 SLOW_PROBES.get(job.probe_name, DEFAULT_WEIGHT))
    # LONGEST FIRST, so the slowest job starts at once instead of last.
    ordered = sorted(jobs, key=lambda j: (-j.weight, j.name))
    n_workers = min(args.jobs, len(jobs))

    baseline_path = normalize_windows_path(
        args.baseline or os.path.join(here, "probe_baseline.json")
    )
    baseline_data = load_baseline(baseline_path, chosen_world_id)
    known_failures: Dict[str, List[str]] = baseline_data.get("known_failures", {})

    print(f"Runner: {os.path.basename(sys.argv[0])}")
    print(f"Interpreter: {python_exe}")
    print(f"Code under test: {backend_dir}")
    print(f"Source world: {src_db} ({chosen_world_id})")
    print(f"Probes selected: {len(probes_to_run)} / {len(all_probes)}")
    split_names = sorted({j.probe_name for j in jobs if j.shard})
    split_parts = []
    for n in split_names:
        ran = sum(1 for j in jobs if j.probe_name == n and j.shard)
        split_parts.append(f"{n} x{ran}" if ran == SPLIT_PROBES[n]
                           else f"{n} x{ran} of {SPLIT_PROBES[n]}")
    split_note = ("; split: " + ", ".join(split_parts)) if split_parts else ""
    timed = sum(1 for j in jobs if j.name in timings)
    print(f"Jobs: {len(jobs)}{split_note}; {n_workers} at a time, longest first "
          f"({timed} of {len(jobs)} timed before)")
    lane_names = sorted({j.probe_name for j in jobs if j.probe_name in LLM_PROBES})
    if lane_names:
        print("LLM lane: " + ", ".join(lane_names) + " run one at a time")
    gate = MemoryGate(args.min_free_ram)
    report_memory(gate)
    if args.timeout is not None:
        print(f"Per-probe timeout: {args.timeout}s (forced for every probe)")
    else:
        print(f"Per-probe timeout: {DEFAULT_TIMEOUT}s, except "
              + ", ".join(f"{n} {t:.0f}s"
                          for n, t in sorted(SLOW_PROBES.items())))

    tmp_root = tempfile.mkdtemp(prefix="sovereign_probe_run_", dir=here)
    job_results: List[ProbeResult] = []
    interrupted = False
    t_master = 0.0

    try:
        try:
            t0 = time.time()
            if args.raw_world:
                master_dir = os.path.join(tmp_root, "_master")
                os.makedirs(master_dir, exist_ok=True)
                master_db = os.path.join(master_dir, "world.kuzu")
                print(f"Staging master snapshot at: {master_db}...")
                shutil.copyfile(src_db, master_db)
                if os.path.exists(src_db + ".wal"):
                    shutil.copyfile(src_db + ".wal", master_db + ".wal")
                master_label = "RAW"
            else:
                master_db, master_label = boot_master(
                    python_exe, backend_dir, src_db, cache_root,
                    fallback_dir=os.path.join(tmp_root, "_master"))
            t_master = time.time() - t0
            print(f"Master: {master_label}")
            print(f"Master world: {master_db}")
            print()

            ctx = RunContext(
                here=here,
                python_exe=python_exe,
                master_db=master_db,
                tmp_root=tmp_root,
                timeout_override=args.timeout,
                keep_temp=args.keep_temp,
                verbose=args.verbose,
                known_failures=known_failures,
                total=len(jobs),
            )
            job_results, interrupted = run_pool(ordered, ctx, n_workers, gate)
        except KeyboardInterrupt:
            interrupted = True
            killed = stop_all_children()
            print(f"\nInterrupted: killed {killed} running process tree(s).")
    finally:
        cleanup_scratch(tmp_root, job_results, args.keep_temp)

    # A timed-out job is remembered at its timeout: that is what it will cost.
    save_timings(timings_path, {
        r.job_name: (r.timeout_s if r.timed_out else r.duration)
        for r in job_results if r.ran
    })

    if interrupted:
        print(f"Interrupted: {len(job_results)} of {len(jobs)} jobs finished; "
              f"no summary, baseline untouched.")
        sys.exit(130)

    wall = time.time() - t_start
    results = merge_results(job_results)

    total_green = 0
    total_known_fail = 0
    total_new_fail = 0
    total_crashed = 0
    total_skipped = 0

    all_new_failures: Dict[str, List[str]] = {}
    all_known_failures: Dict[str, List[str]] = {}
    all_stale_baseline: Dict[str, List[str]] = {}
    statuses: Dict[str, str] = {}

    for r in results:
        status, new_fails, known_fails, stale_entries = classify(
            r, set(known_failures.get(r.probe_name, [])))
        statuses[r.probe_name] = status
        if status == "CRASHED":
            total_crashed += 1
        elif status == "SKIPPED":
            total_skipped += 1
        elif status == "NEW-FAIL":
            total_new_fail += 1
            all_new_failures[r.probe_name] = new_fails
        elif status == "KNOWN-FAIL":
            total_known_fail += 1
            all_known_failures[r.probe_name] = known_fails
        else:
            total_green += 1
        if stale_entries:
            all_stale_baseline[r.probe_name] = stale_entries

    # Summary Report
    print("\n" + "=" * 70)
    print("PROBE SUITE SUMMARY")
    print("=" * 70)
    print(f"Total probes:   {len(results)}  ({len(job_results)} jobs, {n_workers} at a time)")
    print(f"Green:          {total_green}")
    print(f"Known-fail:     {total_known_fail}")
    print(f"NEW-fail:       {total_new_fail}")
    print(f"Crashed:        {total_crashed}")
    print(f"Skipped:        {total_skipped}")
    print(f"Wall clock:     {wall:.1f}s  (master: {t_master:.1f}s)")
    print(f"Probe seconds:  {sum(r.duration for r in job_results):.1f}s summed over every job")
    print(f"Memory gate:    {gate.summary()}")
    print("-" * 70)

    slowest = sorted(job_results, key=lambda r: r.duration, reverse=True)[:8]
    if slowest:
        print("\nSLOWEST JOBS:")
        for r in slowest:
            print(f"  {r.job_name:<30} {r.duration:8.1f}s")

    split_results = [r for r in results if r.shard_count > 1]
    if split_results:
        print("\nSPLIT PROBES (shards merged):")
        for r in split_results:
            print(f"  {r.probe_name}: {r.shard_count} shards, {statuses[r.probe_name]} "
                  f"({r.passed_count} passed, {r.failed_count} failed), "
                  f"{r.duration:.1f}s slowest shard, {r.summed_seconds:.1f}s summed")

    if all_new_failures:
        print("\nNEW FAILURES:")
        for p in sorted(all_new_failures):
            print(f"  {p}:")
            for f in all_new_failures[p]:
                print(f"    - {f}")

    if any(r.crashed for r in results):
        print("\nCRASHED PROBES:")
        for r in results:
            if r.crashed:
                print(f"  {r.probe_name}:")
                for line in r.crash_reason.strip().splitlines():
                    print(f"    {line}")

    if total_skipped:
        print("\nSKIPPED PROBES (checked nothing — not green):")
        for r in results:
            if statuses[r.probe_name] == "SKIPPED":
                print(f"  {r.probe_name}: {r.skip_reason}")

    if all_stale_baseline:
        print("\nSTALE BASELINE ENTRIES (previously known failures that now PASS):")
        for p in sorted(all_stale_baseline):
            print(f"  {p}:")
            for s in all_stale_baseline[p]:
                print(f"    - {s}")

    if args.update_baseline:
        for r in results:
            if r.crashed:
                # Crashes are never baseline-able
                continue
            if r.skipped:
                # It checked nothing: neither adds nor deletes an entry.
                continue
            if r.failures:
                baseline_data.setdefault("known_failures", {})[r.probe_name] = sorted(r.failures)
            else:
                if r.probe_name in baseline_data.get("known_failures", {}):
                    del baseline_data["known_failures"][r.probe_name]
        baseline_data["generated_from_world"] = chosen_world_id
        baseline_data["schema_version"] = 1
        save_baseline(baseline_path, baseline_data)
        print(f"\nBaseline successfully updated at: {baseline_path}")

    if total_crashed > 0 or total_new_fail > 0:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
