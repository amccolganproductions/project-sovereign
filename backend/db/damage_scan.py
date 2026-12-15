"""World damage scan: is this Kuzu file readable, AND does it hold the right data?

Two kinds of damage, one child process.

CRASH. A damaged column in a Kuzu file can be a native access violation, not an
exception (grimstead-788e91, 2026-09-22: a read of LocationNode.visual_buildings
killed the backend mid-play with nothing in the log). Nothing in-process can
catch that, so the scan reads the tables in a CHILD interpreter, read-only, and
the child dies in our place.

SCRAMBLED. Kuzu 0.11.3 has a storage bug (AGENTS.md Kuzu law 10): inserting a
node with a STRING column NULL, after every value of that column was rewritten,
re-encodes the column's index in place without re-packing it, and every
existing row then reads ANOTHER row's string. A full scan of such a column
often SUCCEEDS (9 of 11 worlds were damaged this way on 2026-10-05, mostly
silently): only the content is wrong. So after the full reads the child checks
the content invariants that every clean world satisfies (proven on 11 clean
saves, 0 violations; every damaged file, thousands):

  * `footprint` is non-empty only on rows of type Fortification;
  * `visual_buildings` and `visual_roads` are non-empty only on rows of type
    Village / Settlement, and there their first coordinate lies within 30 units
    of the row's own x / y.

The check costs no extra read: it runs on the very rows the full read already
returns (~0.01 s for 13,684 LocationNode rows on top of the ~0.2 s read).

A column is called SCRAMBLED when it has at least VIOLATION_THRESHOLD
violations. Chosen from the data: all 8 clean worlds measured 2026-10-05 have
exactly 0 violations in every column, and the one silently damaged world
measured (wyndmerefell) has 6709 / 6488 / 6496 -- 98-99 % of the rows, because
the scramble rewrites the WHOLE column, never a few rows. Any threshold from 1
to ~1000 separates the two; 10 tolerates a handful of oddly generated rows
(one settlement with an empty visual_buildings is already not counted, and a
stray hand-edited row should not condemn a world) while staying ~600x below
the smallest damage ever seen.

THE VERDICT is a dict, always, never an exception:

    {"kind": "clean" | "crash" | "scrambled" | "skipped",
     "columns": {column: violation count},   # "scrambled": the columns over threshold
     "note": str, "secs": float, "locations": int, "characters": int}

"skipped" is never a verdict on the world: no kuzu, a refused open, a timeout,
a world with no LocationNode rows. A scan that could not run says nothing.
"""
import json
import re
import subprocess
import sys
import time

# A column with at least this many invariant violations is scrambled.
VIOLATION_THRESHOLD = 10

# 0xC0000005 (STATUS_ACCESS_VIOLATION) as a Windows exit code, both spellings.
_ACCESS_VIOLATION_CODES = (-1073741819, 3221225477)

SCAN_TIMEOUT_S = 90

_CHILD_SRC = r'''
import json, math, sys
import kuzu

FORT = {"Fortification"}
SETT = {"Village", "Settlement"}
NEAR = 30.0

db = kuzu.Database(sys.argv[1], read_only=True)
conn = kuzu.Connection(db)
check = sys.argv[2] == "1"

# Violations per column. Mirrors the audit's loc_check.py exactly:
#  footprint        non-empty on a row that is not a Fortification
#  visual_*         non-empty on a row that is not a Village / Settlement, or
#                   (on one that is) a first coordinate more than NEAR from the
#                   row's own x / y -- or a value that does not parse at all
bad = {"footprint": 0, "visual_buildings": 0, "visual_roads": 0}
seen = set()   # columns this world's schema actually has

print("SCAN LocationNode", flush=True)
res = conn.execute("MATCH (n:LocationNode) RETURN n")
locations = 0
while res.has_next():
    n = res.get_next()[0]
    locations += 1
    if not check:
        continue
    ty = n.get("type")
    if "footprint" in n:
        seen.add("footprint")
        if n["footprint"] and ty not in FORT:
            bad["footprint"] += 1
    for col in ("visual_buildings", "visual_roads"):
        if col not in n:
            continue
        seen.add(col)
        v = n[col]
        if not v:
            continue
        if ty not in SETT:
            bad[col] += 1
            continue
        try:
            j = json.loads(v)
            if col == "visual_buildings":
                px, py = j[0][0], j[0][1]
            else:
                px, py = j[0][0][0], j[0][0][1]
            if math.hypot(px - n["x"], py - n["y"]) > NEAR:
                bad[col] += 1
        except Exception:
            bad[col] += 1

print("SCAN Character", flush=True)
res = conn.execute("MATCH (n:Character) RETURN n")
characters = 0
while res.has_next():
    res.get_next()
    characters += 1

print("SCAN_RESULT " + json.dumps({
    "locations": locations, "characters": characters,
    "columns": {c: bad[c] for c in sorted(seen)},
}), flush=True)
'''


def _verdict(kind, note="", secs=0.0, columns=None, locations=0, characters=0):
    return {"kind": kind, "columns": dict(columns or {}), "note": note,
            "secs": round(secs, 2), "locations": locations, "characters": characters}


def scan_world(db_path, timeout=SCAN_TIMEOUT_S, content_check=True):
    """Scan one world.kuzu in a child interpreter and return the verdict dict.

    Never raises. `content_check=False` is the pre-2026-10-05 crash-only scan,
    kept so a probe can prove that silent damage is invisible to it."""
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _CHILD_SRC, str(db_path),
             "1" if content_check else "0"],
            capture_output=True, text=True, timeout=timeout,
        )
    except Exception as exc:
        return _verdict("skipped", f"scan could not run: {type(exc).__name__}: {exc}",
                        time.perf_counter() - t0)
    secs = time.perf_counter() - t0
    try:
        return _classify(proc, secs, content_check)
    except Exception as exc:  # a verdict function must not take the boot down
        return _verdict("skipped", f"scan output unreadable: {type(exc).__name__}: {exc}", secs)


def _classify(proc, secs, content_check):
    out = proc.stdout or ""
    err = (proc.stderr or "").strip()
    if proc.returncode in _ACCESS_VIOLATION_CODES or "access violation" in err:
        stage = ""
        for line in out.splitlines():
            if line.startswith("SCAN ") and not line.startswith("SCAN_RESULT"):
                stage = line[5:].strip()
        where = f" while reading {stage}" if stage else ""
        return _verdict(
            "crash",
            f"the scanner crashed{where} (exit {proc.returncode}); reads through a "
            "join (the county view, the dossier debug dump) will kill this backend",
            secs)
    if proc.returncode != 0:
        tail = err.splitlines()[-1] if err else f"exit {proc.returncode}"
        tail = re.sub(r"\x1b\[[0-9;]*m", "", tail)   # kuzu colours its errors
        return _verdict("skipped", f"scan failed: {tail}", secs)

    result = None
    for line in out.splitlines():
        if line.startswith("SCAN_RESULT "):
            result = json.loads(line[len("SCAN_RESULT "):])
    if result is None:
        return _verdict("skipped", "scan produced no result line", secs)
    locations = int(result.get("locations", 0))
    characters = int(result.get("characters", 0))
    counts = {c: int(n) for c, n in (result.get("columns") or {}).items()}
    if locations == 0:
        return _verdict("skipped", "no LocationNode rows to check", secs,
                        locations=0, characters=characters)
    over = {c: n for c, n in counts.items() if n >= VIOLATION_THRESHOLD}
    if content_check and over:
        total = sum(over.values())
        return _verdict(
            "scrambled",
            f"{total} rows hold another row's data (a Kuzu 0.11.3 storage bug, "
            "AGENTS.md Kuzu law 10): places may draw wrongly or the backend may crash",
            secs, over, locations, characters)
    return _verdict("clean", "", secs, {c: n for c, n in counts.items() if n},
                    locations, characters)


def health_detail(verdict):
    """The `world_damage` object /api/health serves: None when not damaged."""
    if verdict.get("kind") not in ("crash", "scrambled"):
        return None
    return {"kind": verdict["kind"], "columns": dict(verdict.get("columns") or {}),
            "note": verdict.get("note", "")}


def describe(verdict):
    """`kind: col n, col n` for the loud boot line."""
    cols = ", ".join(f"{c} {n}" for c, n in sorted((verdict.get("columns") or {}).items()))
    return verdict["kind"] + (f": {cols}" if cols else "")
