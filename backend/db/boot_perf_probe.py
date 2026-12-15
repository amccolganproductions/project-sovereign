"""What the BOOT actually costs, doctor by doctor.

The import of main.py IS the game's boot, so this probe measures a boot simply
by importing main and reading the marks it left behind. Nothing is simulated.

WHY THIS EXISTS
---------------
A freshly forged world's first entry looks like the game has hung. It has not:
the world switch is fast, and what the player is waiting on is the new world's
FIRST boot running every one-time pass at once. Measured on a live pair:

    ordinary boot:      realm-doctors  1.86s | social-fabric 0.27s | TOTAL  4.36s
    fresh world's 1st:  realm-doctors 43.67s | social-fabric 9.97s | TOTAL 55.77s

But "realm-doctors" is one label over ~6,000 lines and ~37 doctor blocks — it
names the room, not the man. main.py now bills each block separately
(_doc_mark), and this probe freezes those numbers to disk so a change can be
argued from two snapshots instead of from memory.

READ THE OUTPUT THIS WAY
------------------------
A doctor that is expensive on a FRESH world and free on a played one is doing
BIRTH work — minting world content generation never made. A doctor that costs
the same on both is doing it unconditionally, and on a fresh world that is
usually a full table scan looking for damage that cannot exist yet.

Writes boot_perf_latest.json beside clock_perf_latest.json.

    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 \
        boot_perf_probe.py -World <a freshly generated world>
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — point it at a "
          "disposable world copy (never the live one).")
    sys.exit(2)
# The doctors must not be able to reach the model: this probe measures Kuzu and
# Python, and an LLM stall would be charged to whichever doctor was unlucky.
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — THE IMPORT IS THE BOOT

PASS = 0
FAIL = 0


def check(label, ok):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {label}")
    else:
        FAIL += 1
        print(f"FAIL {label}")


def _spans(marks, t0):
    """Marks are timestamps; what we want is the gap since the previous one."""
    out, prev = [], t0
    for label, ts in marks:
        out.append((label, ts - prev))
        prev = ts
    return out


def main_probe():
    t0 = main._BOOT_T0
    phases = _spans(main._BOOT_MARKS, t0)
    doctors = _spans(main._DOCTOR_MARKS, t0)
    total = (main._BOOT_MARKS[-1][1] - t0) if main._BOOT_MARKS else 0.0

    # How big a world is this? A cost means nothing without the roster it ran
    # against — 43s over 650 souls and 43s over 40 are different bugs.
    def _count(q):
        try:
            res = main.conn.execute(q)
            return res.get_next()[0] if res.has_next() else 0
        except Exception:
            return -1

    scale = {
        "characters": _count("MATCH (c:Character) RETURN count(c)"),
        "placeholders": _count("MATCH (c:Character) WHERE "
                               "coalesce(c.is_placeholder, false) = true "
                               "RETURN count(c)"),
        "titles": _count("MATCH (t:TitleNode) RETURN count(t)"),
        "locations": _count("MATCH (l:LocationNode) RETURN count(l)"),
        "has_met": _count("MATCH (:Character)-[r:HAS_MET]->(:Character) "
                          "RETURN count(r)"),
    }

    print()
    print(f"--- BOOT {total:.2f}s   "
          f"({scale['characters']} souls, {scale['placeholders']} of them thin, "
          f"{scale['titles']} titles)")
    print()
    print("PHASES")
    for label, secs in phases:
        print(f"  {secs:7.2f}s  {label}")
    print()
    print("DOCTORS, worst first")
    for label, secs in sorted(doctors, key=lambda x: -x[1]):
        if secs >= 0.01:
            print(f"  {secs:7.2f}s  {label}")

    # The probe's own assertions. These are deliberately loose: this is a
    # measurement tool first, and a regression gate second. The numbers that
    # matter are in the JSON.
    check("the boot left phase marks", len(phases) >= 5)
    check("the boot left per-doctor marks", len(doctors) >= 20)
    check("every doctor span is non-negative (marks are in order)",
          all(s >= -1e-6 for _, s in doctors))
    check("the doctor spans sum to no more than the whole boot",
          sum(s for _, s in doctors) <= total + 0.5)
    # The one real regression gate: nothing should be able to cost a MINUTE.
    worst = max(doctors, key=lambda x: x[1]) if doctors else ("none", 0.0)
    check(f"no single doctor exceeds 60s (worst: {worst[0]} {worst[1]:.2f}s)",
          worst[1] < 60.0)

    out = {
        "world": os.path.basename(os.environ["SOVEREIGN_WORLD_DIR"].rstrip("\\/")),
        "total_s": round(total, 3),
        "scale": scale,
        "phases": [{"label": l, "s": round(s, 3)} for l, s in phases],
        "doctors": [{"label": l, "s": round(s, 3)}
                    for l, s in sorted(doctors, key=lambda x: -x[1])],
    }
    dest = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or os.path.dirname(__file__), "boot_perf_latest.json")
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(f"\nwrote {dest}")

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


main_probe()
