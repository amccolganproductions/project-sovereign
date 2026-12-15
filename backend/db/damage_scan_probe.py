"""DAMAGE-SCAN PROBE: does the boot-time world scan catch SILENT corruption?

THE BUG IT GUARDS (AGENTS.md Kuzu law 10; Kuzu 0.11.3, the final release). A
STRING column is a dictionary plus a bit-packed per-row index. Once every row of
the column has been rewritten the index minimum is above 0, and ONE insert that
leaves the column NULL makes the next checkpoint re-encode the index in place
without re-packing it: every existing row then reads ANOTHER row's string. A
full read of such a column usually SUCCEEDS -- 9 of 11 worlds were damaged this
way and nothing crashed -- so a crash-only scan calls the world clean. The scan
(db/damage_scan.py, run by main.py before the world opens, served as
`world_damaged` / `world_damage` on /api/health) therefore also checks the
content invariants that every clean world satisfies.

WHAT THIS PROBE DOES, on a COPY of the world (the runner's copy; never the live
one): it MANUFACTURES the real damage itself, with no file outside the repo:

  (a) the pristine copy scans clean;
  (b) PRIME LocationNode.footprint -- every Fortification gets a new distinct
      non-empty value, every other row '' (the invariant stays TRUE, the
      dictionary's old entries are orphaned, the index minimum goes above 0),
      checkpoint, close; the primed-but-undamaged world still scans clean;
      then INSERT one LocationNode with footprint omitted (NULL) -- the exact
      bug -- every OTHER string column written '', checkpoint, close;
  (c) the scan now says damaged: kind "scrambled", naming footprint, while the
      crash-only scan (content_check=False, the pre-2026-10-05 guard) still says
      clean -- proof that the verdict comes from the content check, and that
      this probe fails if the content check is disabled;
  (d) the scan function never raises: bad paths, empty or garbage files, a
      database with no LocationNode table or no rows, a timeout -- all return a
      "skipped" (or at worst a verdict) dict; the parent classifier is also
      driven with synthetic child output (a crash, the threshold edges).

NOTE ON null_insert_probe: that static guard scans RUNTIME code only and
excludes *_probe.py files, so the deliberate NULL-footprint CREATE below is
exactly the bug on purpose and is fine here. It must never be copied into
runtime code.

Prints `N passed, M failed`; exits nonzero on failure. Scratch goes under
SOVEREIGN_PROBE_WORK_DIR when the runner sets it.
"""
import os
import shutil
import sys
import tempfile
import types

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import damage_scan  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


def _open(path):
    db = kuzu.Database(path)
    return db, kuzu.Connection(db)


def _close(db, conn):
    for obj in (conn, db):
        try:
            obj.close()
        except Exception:
            pass


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _footprint_index_min(conn):
    """The frame-of-reference minimum of footprint's bit-packed index chunk."""
    for row in _rows(conn, "CALL storage_info('LocationNode') "
                           "RETURN column_name, min"):
        if row[0] == "footprint_index":
            return int(row[1])
    return None


def _string_columns(conn, table):
    return [r[1] for r in _rows(conn, f"CALL table_info('{table}') RETURN *")
            if r[2] == "STRING"]


def _brief(v):
    return f"{v['kind']} {v['columns']} locations={v['locations']}"


# --------------------------------------------------------------------------
# The parent classifier, on synthetic child output (no Kuzu at all).
# --------------------------------------------------------------------------
def run_classifier():
    import json
    thr = damage_scan.VIOLATION_THRESHOLD

    def proc(rc=0, out="", err=""):
        return types.SimpleNamespace(returncode=rc, stdout=out, stderr=err)

    def result(locations=100, **cols):
        return "SCAN LocationNode\nSCAN Character\nSCAN_RESULT " + json.dumps(
            {"locations": locations, "characters": 5, "columns": cols}) + "\n"

    cls = damage_scan._classify
    v = cls(proc(3221225477, "SCAN LocationNode\n"), 0.1, True)
    check("classifier: a native access violation is kind crash, naming the table it died in",
          v["kind"] == "crash" and "LocationNode" in v["note"], _brief(v) + " " + v["note"])
    v = cls(proc(-1073741819, "SCAN Character\n"), 0.1, True)
    check("classifier: the signed spelling of the access violation is a crash too",
          v["kind"] == "crash" and "Character" in v["note"], _brief(v))
    v = cls(proc(1, "", "RuntimeError: no such table"), 0.1, True)
    check("classifier: an ordinary failure is skipped, never a verdict", v["kind"] == "skipped", _brief(v))
    v = cls(proc(0, "SCAN LocationNode\n"), 0.1, True)
    check("classifier: a clean exit with no result line is skipped", v["kind"] == "skipped", _brief(v))
    v = cls(proc(0, result(locations=0)), 0.1, True)
    check("classifier: a world with no LocationNode rows is skipped", v["kind"] == "skipped", _brief(v))
    v = cls(proc(0, result(footprint=0, visual_buildings=0, visual_roads=0)), 0.1, True)
    check("classifier: zero violations is clean", v["kind"] == "clean", _brief(v))
    v = cls(proc(0, result(footprint=thr - 1, visual_buildings=thr - 1)), 0.1, True)
    check("classifier: just under the threshold is still clean", v["kind"] == "clean", _brief(v))
    v = cls(proc(0, result(footprint=thr, visual_buildings=0, visual_roads=thr + 5)), 0.1, True)
    check("classifier: at the threshold a column is scrambled; only the columns over it are named",
          v["kind"] == "scrambled"
          and v["columns"] == {"footprint": thr, "visual_roads": thr + 5}, _brief(v))
    v = cls(proc(0, result(footprint=5000)), 0.1, False)
    check("classifier: with the content check off, violations are never a verdict",
          v["kind"] == "clean", _brief(v))
    h = damage_scan.health_detail(cls(proc(0, result(footprint=5000)), 0.1, True))
    check("health_detail: a damaged verdict becomes {kind, columns, note}",
          isinstance(h, dict) and set(h) == {"kind", "columns", "note"}
          and h["kind"] == "scrambled" and h["columns"] == {"footprint": 5000}, str(h))
    check("health_detail: a clean or skipped verdict is None",
          damage_scan.health_detail(cls(proc(0, result()), 0.1, True)) is None
          and damage_scan.health_detail(cls(proc(1), 0.1, True)) is None)

    # /api/health must carry the detail beside the bool (a source-level check:
    # importing world_api needs a booted app).
    src = open(os.path.join(_BACKEND, "world_api.py"), encoding="utf-8").read()
    check("/api/health serves world_damage beside world_damaged",
          '"world_damaged"' in src and '"world_damage"' in src)
    main_src = open(os.path.join(_BACKEND, "main.py"), encoding="utf-8").read()
    check("main.py runs the shared scan and keeps the SOVEREIGN_NO_DAMAGE_SCAN gate",
          "damage_scan.scan_world" in main_src and "SOVEREIGN_NO_DAMAGE_SCAN" in main_src)


# --------------------------------------------------------------------------
# (d) the scan function never raises.
# --------------------------------------------------------------------------
def run_never_raises(work):
    def attempt(label, fn, want_skipped=True):
        try:
            v = fn()
        except Exception as exc:
            check(f"never raises: {label}", False, f"raised {type(exc).__name__}: {exc}")
            return
        ok = isinstance(v, dict) and v.get("kind") in ("clean", "crash", "scrambled", "skipped")
        if want_skipped:
            ok = ok and v["kind"] == "skipped"
        check(f"never raises: {label}", ok, _brief(v) if isinstance(v, dict) else repr(v))

    attempt("a path that does not exist", lambda: damage_scan.scan_world(os.path.join(work, "nope.kuzu")))
    empty_dir = os.path.join(work, "empty_dir")
    os.makedirs(empty_dir, exist_ok=True)
    attempt("an empty directory", lambda: damage_scan.scan_world(empty_dir))
    garbage = os.path.join(work, "garbage.kuzu")
    with open(garbage, "wb") as fh:
        fh.write(os.urandom(4096))
    attempt("a garbage file (any verdict but no exception)",
            lambda: damage_scan.scan_world(garbage), want_skipped=False)

    # A real database that lacks the table, and one with the table but no rows.
    no_table = os.path.join(work, "no_table.kuzu")
    db, conn = _open(no_table)
    conn.execute("CREATE NODE TABLE Other(id STRING, PRIMARY KEY(id))")
    _close(db, conn)
    attempt("a database with no LocationNode table", lambda: damage_scan.scan_world(no_table))
    no_rows = os.path.join(work, "no_rows.kuzu")
    db, conn = _open(no_rows)
    conn.execute("CREATE NODE TABLE LocationNode(id STRING, type STRING, x FLOAT, y FLOAT, "
                 "footprint STRING, visual_buildings STRING, visual_roads STRING, PRIMARY KEY(id))")
    conn.execute("CREATE NODE TABLE Character(id STRING, PRIMARY KEY(id))")
    _close(db, conn)
    v = damage_scan.scan_world(no_rows)
    check("a world with no LocationNode rows is skipped, never a verdict",
          v["kind"] == "skipped" and "no LocationNode rows" in v["note"], _brief(v) + " " + v["note"])
    attempt("a timeout", lambda: damage_scan.scan_world(no_rows, timeout=0.001))
    attempt("a content_check=False scan of the empty world", lambda: damage_scan.scan_world(no_rows, content_check=False))


# --------------------------------------------------------------------------
# (a) (b) (c): manufacture the real silent damage on a world copy.
# --------------------------------------------------------------------------
def run_manufactured_damage(work):
    src = ph.resolve_src_db()
    if not os.path.exists(src):
        check("source world exists", False, f"no world at {src}")
        return
    path = ph.fresh_world(work, src, "damage_scan_probe")

    # --- (a) the pristine copy ---------------------------------------------
    v = damage_scan.scan_world(path)
    check("(a) the pristine world copy scans clean", v["kind"] == "clean", _brief(v) + " " + v["note"])
    clean_locations = v["locations"]
    check("(a) the scan read the world's LocationNode rows", clean_locations > 0, _brief(v))

    # --- (b) prime footprint ----------------------------------------------
    # Whether the broken index decodes to a STRING (silent: what the content check exists for) or to an offset
    # past the dictionary (a native crash, which the crash scan already catches) depends on the width of the
    # dictionary the world happens to have: the in-place re-encode widens the packed index by a bit, so the
    # misread values reach up to the next power of two, and they land inside the dictionary only when it is
    # big enough. One world copy is silent with every Fortification primed; another (northwatchmoor) crashes.
    # So the damage is manufactured with a ladder of prime sizes, on a fresh copy each time, and the first
    # that is SILENT (the crash-only scan calls it clean) is the one the checks run on. Priming fewer forts
    # leaves the rest at '' (the invariant holds).
    primed_min = after_min = primed_kind = None
    for n_prime in (None, 80, 64, 50, 40, 32, 28, 24, 20):
        path = ph.fresh_world(work, src, "damage_scan_probe")
        db, conn = _open(path)
        try:
            forts = [r[0] for r in _rows(
                conn, "MATCH (n:LocationNode) WHERE n.type = 'Fortification' RETURN n.id ORDER BY n.id")]
            if len(forts) < 20:
                print(f"SKIP: the world has only {len(forts)} Fortification rows; the manufactured "
                      "scramble needs a world with at least 20")
                return
            if n_prime is not None and n_prime >= len(forts):
                continue
            primed = forts if n_prime is None else forts[:n_prime]
            # Every primed Fortification gets a NEW distinct non-empty footprint (so the old
            # dictionary entries are orphaned and each row has its own index value);
            # every other row gets ''. The invariant holds throughout.
            for fid in primed:
                conn.execute("MATCH (n:LocationNode {id: $id}) SET n.footprint = $fp",
                             {"id": fid, "fp": '{"outer":[[0,0],[10,0],[10,10]],"probe":"%s"}' % fid})
            conn.execute("MATCH (n:LocationNode) WHERE NOT n.id IN $p SET n.footprint = ''", {"p": primed})
            conn.execute("CHECKPOINT")
            primed_min = _footprint_index_min(conn)
        finally:
            _close(db, conn)
        v = damage_scan.scan_world(path)
        primed_kind = v["kind"]
        if not (primed_min is not None and primed_min > 0) or primed_kind != "clean":
            continue
        # The exact bug: INSERT one LocationNode with footprint omitted (NULL).
        # Every other STRING column is written '' so ONLY footprint is the victim.
        db, conn = _open(path)
        try:
            others = [c for c in _string_columns(conn, "LocationNode")
                      if c not in ("id", "name", "type", "footprint")]
            props = {"id": "'damage_scan_probe_node'", "name": "'probe'", "type": "'Settlement'"}
            props.update({c: "''" for c in others})
            conn.execute("CREATE (:LocationNode {%s})"
                         % ", ".join(f"{k}: {v}" for k, v in props.items()))
            conn.execute("CHECKPOINT")
            after_min = _footprint_index_min(conn)
        finally:
            _close(db, conn)
        if damage_scan.scan_world(path, content_check=False)["kind"] == "clean":
            v_try = damage_scan.scan_world(path)
            if (v_try["kind"] == "scrambled"
                    and v_try["columns"].get("footprint", 0) >= 10 * damage_scan.VIOLATION_THRESHOLD):
                print(f"NOTE: silent damage manufactured with {n_prime or 'all'} forts primed")
                break
    check("(b) priming leaves footprint's index minimum above 0 (the precondition of the bug)",
          primed_min is not None and primed_min > 0, f"min={primed_min}")
    check("(b) a primed but undamaged world still scans clean (priming alone is not damage)",
          primed_kind == "clean", f"{primed_kind}")
    check("(b) the NULL insert re-encodes the index in place (minimum back to 0): the bug fired",
          after_min == 0, f"min={after_min}")

    # --- (c) the scan now says damaged ---------------------------------------
    v = damage_scan.scan_world(path)
    check("(c) the scan says damaged, kind scrambled",
          v["kind"] == "scrambled", _brief(v) + " " + v["note"])
    check("(c) it names footprint, and only footprint",
          set(v["columns"]) == {"footprint"}, _brief(v))
    check("(c) the violation count is far above the threshold (the whole column is scrambled)",
          v["columns"].get("footprint", 0) >= 10 * damage_scan.VIOLATION_THRESHOLD,
          str(v["columns"]))
    h = damage_scan.health_detail(v)
    check("(c) /api/health's world_damage detail carries the kind, the columns and a note",
          bool(h) and h["kind"] == "scrambled" and "footprint" in h["columns"] and h["note"], str(h))
    v0 = damage_scan.scan_world(path, content_check=False)
    check("(c) the crash-only scan (content check off, the old guard) calls the SAME file clean: "
          "the damage is silent, and only the content check sees it",
          v0["kind"] == "clean", _brief(v0))


def main():
    work = tempfile.mkdtemp(prefix="damage_scan_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    try:
        run_classifier()
        run_never_raises(work)
        run_manufactured_damage(work)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("the probe ran without crashing", False, f"{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
