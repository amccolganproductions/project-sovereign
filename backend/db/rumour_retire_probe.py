"""
Headless probe for W5 (retire KNOWS_RUMOR as a knowledge store):
  (a) Pure-text check over every backend .py file (skipping *_probe.py and
      *_scenario.py): the string KNOWS_RUMOR appears only in drama_engine.py's
      DDL (_REL_CREATES) and its two helpers (mark_event_seen, event_seen).
  (b) mark_event_seen then event_seen is True; a second mark returns False
      (dedupe holds); _pin_rumor and rumor_pinned alias them.
  (c) drama_engine.drift is retired (None) and no caller of it remains outside
      drama_engine.py (text check).
  (d) drama_engine._REL_CREATES holds no KNOWS_OF.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe rumour_retire_probe
"""
import ast
import os
import re
import sys
import tempfile

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def _iter_backend_py():
    skip_dirs = {".venv", "__pycache__", ".git", "worlds", "probe_site"}
    for root, dirs, files in os.walk(_BACKEND):
        dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
        for fn in sorted(files):
            if not fn.endswith(".py"):
                continue
            if fn.endswith("_probe.py") or fn.endswith("_scenario.py"):
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, _BACKEND).replace("\\", "/")
            yield full, rel


def _allowed_drama_engine_lines(src):
    tree = ast.parse(src)
    allowed = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == "_REL_CREATES"
                   for t in node.targets):
                for ln in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                    allowed.add(ln)
        elif isinstance(node, ast.FunctionDef) and node.name in (
                "mark_event_seen", "event_seen"):
            for ln in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                allowed.add(ln)
    return allowed


def _docstring_nodes(tree):
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef,
                             ast.AsyncFunctionDef, ast.ClassDef)):
            if (node.body and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)):
                docs.add(id(node.body[0].value))
    return docs


def _scan_text_checks():
    kr_offenders = []
    drift_offenders = []
    drift_re = re.compile(r"\b(?:drama_engine|de|_de\w*)\.drift\s*\(")
    for full, rel in _iter_backend_py():
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            src = f.read()
        lines = src.splitlines()
        allowed_kr = (
            _allowed_drama_engine_lines(src)
            if rel == "db/drama_engine.py" else set()
        )
        try:
            tree = ast.parse(src)
            doc_ids = _docstring_nodes(tree)
            for node in ast.walk(tree):
                if (isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and id(node) not in doc_ids
                        and "KNOWS_RUMOR" in node.value):
                    ln = node.lineno
                    if ln not in allowed_kr:
                        text = lines[ln - 1].strip() if 1 <= ln <= len(lines) else node.value
                        kr_offenders.append(f"{rel}:{ln}: {text}")
        except SyntaxError:
            for idx, line in enumerate(lines, start=1):
                code_part = line.split("#", 1)[0]
                if "KNOWS_RUMOR" in code_part and idx not in allowed_kr:
                    kr_offenders.append(f"{rel}:{idx}: {line.strip()}")
        for idx, line in enumerate(lines, start=1):
            if rel != "db/drama_engine.py":
                code_part = line.split("#", 1)[0]
                if drift_re.search(code_part):
                    drift_offenders.append(f"{rel}:{idx}: {line.strip()}")
    return kr_offenders, drift_offenders


def run():
    kr_offenders, drift_offenders = _scan_text_checks()
    check("(a) KNOWS_RUMOR appears only in drama_engine DDL and helpers",
          not kr_offenders,
          f"{len(kr_offenders)} offender(s): " + "; ".join(kr_offenders[:20]))

    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="rumour_retire_probe_")
    print(f"source world: {src}")
    db = conn = None
    try:
        dst = ph.fresh_world(os.path.join(base, "rumour_retire_tmp"),
                             src, "rumour_retire")
        db, conn = ph.open_world(dst)
        ph.wire(conn)
        from db import drama_engine as de
        de.ensure_schema(conn)

        pid, seat = ph.world_ids(conn)
        check("world: player id resolved", bool(pid))
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        ev_id = "ev_probe_retire_bookkeeping"
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: 'probe event', "
            "type: 'drama_beat', fort_id: $fort, room_id: '', room_name: '', "
            "subject_id: $subj, target_id: '', thread_id: '', "
            "template_key: 'approach_beat', state: 'scheduled', juiciness: 1, "
            "is_public: false, abs_minute: 600, duration_min: 10, "
            "created_date: $day, rumor_t0: 0, detail: '{}'})",
            {"id": ev_id, "fort": seat or "", "subj": pid, "day": today})

        check("(b1) event_seen is False before mark_event_seen",
              de.event_seen(conn, pid, ev_id) is False
              and de.rumor_pinned(conn, pid, ev_id) is False)
        first = de.mark_event_seen(conn, pid, ev_id, 600, "eyewitness")
        check("(b2) first mark_event_seen returns True", first is True)
        check("(b3) event_seen and rumor_pinned are True after mark",
              de.event_seen(conn, pid, ev_id) is True
              and de.rumor_pinned(conn, pid, ev_id) is True)
        second = de.mark_event_seen(conn, pid, ev_id, 610, "eyewitness")
        alias_second = de._pin_rumor(conn, pid, ev_id, 615, "eyewitness")
        check("(b4) second mark_event_seen returns False (dedupe holds)",
              second is False and alias_second is False)

        other_rows = ph.rows(
            conn,
            "MATCH (c:Character) WHERE c.id <> $p RETURN c.id "
            "ORDER BY c.id LIMIT 1",
            {"p": pid})
        other_cid = other_rows[0][0] if other_rows else pid
        check("(c1) drama_engine.drift is retired (returns None)",
              de.drift(conn, pid, other_cid) is None)
        check("(c2) no caller of drama_engine.drift remains outside drama_engine.py",
              not drift_offenders,
              f"{len(drift_offenders)} offender(s): " + "; ".join(drift_offenders))

        check("(d) _REL_CREATES holds no KNOWS_OF",
              not any("KNOWS_OF" in s for s in de._REL_CREATES),
              str(de._REL_CREATES))

        ph.assert_single_identity()
    finally:
        if conn is not None:
            ph.close_world(db, conn)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + "; ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    run()
