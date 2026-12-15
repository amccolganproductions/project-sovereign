"""NULL-INSERT GUARD (Kuzu 0.11.3).

THE BUG. A STRING column is a dictionary plus a bit-packed per-row index with a
frame of reference. Once every row of a column has been rewritten, the index
minimum is above 0; INSERTING one node with that column NULL (omitted from the
CREATE map, or a parameter that is None) makes the next checkpoint re-encode
the index IN PLACE without re-packing the old values, and ~every existing row
then reads another row's string (or the scan dies with 0xC0000005). Proven by
a standalone repro; `''` inserted instead is clean, `SET x = NULL` (an
UPDATE) is clean, and a column declared `DEFAULT ''` is safe when omitted.
Nine of eleven worlds were silently damaged this way (LocationNode footprint /
visual_buildings / visual_roads, fixed in deb43f1); Character and MemoryNode
were the other at-risk tables.

THE RULE. Every runtime node CREATE writes every STRING / STRING[] column
non-null ('' / [] when there is nothing to write), unless the column was
declared with a DEFAULT in EVERY place it is declared.

TWO HALVES.

  (1) STATIC. Learn each node table's STRING / STRING[] columns from the
      CREATE NODE TABLE statements and every `ALTER TABLE <T> ADD <col>
      STRING...` under backend/, then find every `CREATE (x:<Table> {...})`
      property map (UNWIND ... CREATE included) in the runtime code and fail
      any that omits a no-DEFAULT STRING column. Probe / smoke / scenario
      files are exempt (they build throwaway worlds). A site that is proven
      forge-time on an EMPTY table may be listed in FORGE_TIME_ALLOW below,
      with the proof beside it - nowhere else.

      What a static scan cannot see: a key that IS in the map but whose
      parameter can be None at run time (that is the dynamic half's job for
      the writers it drives, and a reviewer's for the rest: write `x or ''`,
      never `x or None`), and the SECOND node of a comma-joined
      `CREATE (a:T {...}), (b:T {...})` (none exists today; it would need a
      MATCH-aware reader to tell from a MATCH pattern).

  (2) DYNAMIC. On a pristine copy of a real world: mint a placeholder soul
      through the real placeholder_generator door (single-row and batched),
      and write a memory through the real memory_gen writer (with an empty
      narrative, the case that used to pass NULL) and the real edge-memory
      writer (with no defining_moments, which used to pass NULL); then read
      every STRING / STRING[] column of every new row back and fail on any
      NULL.

Prints `N passed, M failed`; exits nonzero on failure. Scratch goes under
SOVEREIGN_PROBE_WORK_DIR when the runner sets it.
"""
import datetime
import os
import re
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


# --------------------------------------------------------------------------
# The forge-time allow-list. EMPTY BY DESIGN: an entry needs a proof that the
# CREATE only ever runs against a table with no rows (world forge), where
# there is no rewritten column to scramble. Format: (relative path, table,
# column) -> the proof.
# --------------------------------------------------------------------------
FORGE_TIME_ALLOW = {
}

# Columns whose CURRENT declaration carries a DEFAULT but which exist, WITHOUT
# one, in every world forged before the declaration changed (ALTER cannot add
# a DEFAULT to an existing column). Omitting them from a CREATE is only safe on
# a new world, and a probe cannot tell which world a save came from, so they
# stay in the at-risk set until a doctor has rebuilt the column everywhere.
LEGACY_NO_DEFAULT = {
    ("MemoryNode", "moments"):
        "was a bare `STRING` until 2026-10-05; every older world still has it so",
}

SKIP_DIRS = {".venv", "node_modules", "worlds", "__pycache__", ".probe_cache",
             "models", "ai", "prompt_ring", "logs"}
STRING_TYPES = ("STRING", "STRING[]")


def _is_exempt_file(fname):
    """Probes, smokes and scenarios build throwaway worlds."""
    stem = os.path.splitext(fname)[0]
    return (stem.endswith(("_probe", "_smoke", "_scenario"))
            or stem.startswith(("probe_", "test_")))


def _py_files(backend):
    for root, dirs, files in os.walk(backend):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f.endswith(".py"):
                yield os.path.join(root, f)


def _read(path):
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _flatten(s):
    """A statement spread over Python string literals as ONE line: the joins
    between adjacent literals (quote, newline, quote) and runs of space gone."""
    s = re.sub(r"[\"']\s*\n\s*(?:f)?[\"']", " ", s)
    s = s.replace("\n", " ")
    return re.sub(r"\s+", " ", s)


def _split_top(s, sep=","):
    """Split on `sep` outside () [] {} and Cypher single-quoted strings."""
    parts, depth, cur, q = [], 0, [], None
    for ch in s:
        if q:
            cur.append(ch)
            if ch == q:
                q = None
            continue
        if ch in "'\"":
            q = ch
            cur.append(ch)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


# --------------------------------------------------------------------------
# (1a) Learn the schema.
# --------------------------------------------------------------------------
_RE_NODE_TABLE = re.compile(r"CREATE NODE TABLE\s+(?:IF NOT EXISTS\s+)?(\w+)\s*\(")
_RE_ALTER = re.compile(
    r"ALTER TABLE\s+(\w+)\s+ADD\s+(?:IF NOT EXISTS\s+)?(\w+)\s+"
    r"(STRING(?:\[\])?|[A-Z0-9_]+(?:\[\])?)(\s+DEFAULT)?")


def learn_schema(backend):
    """-> (columns, nodes) where columns[table][col] = {'type', 'defaults': [bool..]}
    for every STRING / STRING[] column; nodes is the set of node-table names.
    A column's `defaults` holds one bool per DECLARATION (create or alter);
    it is safe to omit only if all are True."""
    cols, nodes = {}, set()
    for path in _py_files(backend):
        if _is_exempt_file(os.path.basename(path)):
            continue
        src = _read(path)
        flat = _flatten(src)
        for m in _RE_NODE_TABLE.finditer(flat):
            table = m.group(1)
            nodes.add(table)
            depth, i = 1, m.end()
            while i < len(flat) and depth:
                depth += {"(": 1, ")": -1}.get(flat[i], 0)
                i += 1
            body = flat[m.end():i - 1].replace('"', "")
            for decl in _split_top(body):
                toks = decl.split()
                if len(toks) < 2 or toks[0].upper() == "PRIMARY":
                    continue
                name, typ = toks[0], toks[1].upper()
                if typ not in STRING_TYPES:
                    continue
                has_default = bool(re.search(r"\bDEFAULT\b", decl, re.I))
                cols.setdefault(table, {}).setdefault(
                    name, {"type": typ, "defaults": []})["defaults"].append(has_default)
        for m in _RE_ALTER.finditer(flat):
            table, name, typ = m.group(1), m.group(2), m.group(3).upper()
            if typ not in STRING_TYPES:
                continue
            cols.setdefault(table, {}).setdefault(
                name, {"type": typ, "defaults": []})["defaults"].append(
                    m.group(4) is not None)
    # Only node tables: an ALTER on a REL table (CONNECTS_TO.kind, ...) is not
    # a node insert. A table a CREATE NODE TABLE statement declared is a node.
    cols = {t: c for t, c in cols.items() if t in nodes}
    # A primary key can never be NULL; drop `id` from consideration.
    for t in cols:
        cols[t].pop("id", None)
    return cols, nodes


def at_risk(cols):
    """table -> {col: type} for every column some declaration leaves without
    a DEFAULT: the columns an insert must always write."""
    out = {}
    for t, c in cols.items():
        risky = {n: d["type"] for n, d in c.items()
                 if not all(d["defaults"]) or (t, n) in LEGACY_NO_DEFAULT}
        if risky:
            out[t] = risky
    return out


# --------------------------------------------------------------------------
# (1b) Find every CREATE (x:Table {...}).
# --------------------------------------------------------------------------
_RE_CREATE = re.compile(r"\b(?:CREATE|MERGE)\s*\(\s*\w*\s*:\s*(\w+)\s*(\{+|\$)")


def find_creates(src):
    """Yield (line, table, keys) for every node CREATE with a property map in
    `src`; `keys` is None for a parameter map (`CREATE (x:T $props)`), which a
    scan cannot read. A trailing `SET x.col = ...` does NOT count as writing
    `col`: it is a second statement over a row that was inserted NULL."""
    for m in _RE_CREATE.finditer(src):
        line = src.count("\n", 0, m.start()) + 1
        table = m.group(1)
        if m.group(2) == "$":
            yield line, table, None
            continue
        # Balanced scan of the map, counting every brace (an f-string's
        # doubled braces just count twice and still balance).
        depth, i, q = 0, m.end() - len(m.group(2)), None
        start = i
        while i < len(src):
            ch = src[i]
            if q:
                if ch == q:
                    q = None
            elif ch == "'":
                q = "'"
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            i += 1
        raw = src[start:i]
        flat = _flatten(raw).replace('"', "")
        # f-string doubled braces -> single, then strip the outer pair.
        flat = flat.replace("{{", "{").replace("}}", "}")
        flat = flat.strip()
        if flat.startswith("{") and flat.endswith("}"):
            flat = flat[1:-1]
        keys = set()
        for item in _split_top(flat):
            km = re.match(r"(\w+)\s*:", item)
            if km:
                keys.add(km.group(1))
        yield line, table, keys


# Probe / smoke / scenario files ARE scanned too: almost all of them run on a copy
# of a REAL world (run_probes.py gives each a pristine copy), where a NULL string
# column in a fixture node corrupts the index at the next checkpoint (probe_finances,
# 2026-11-10: a native 0xC0000005). Fixtures go through probe_fixtures.create_full
# (it reads table_info and writes '' / []). A probe file may be exempt ONLY if it
# provably builds its own empty schema world and never touches a real one; each entry
# names the reason. Format: file name -> reason.
PROBE_EXEMPT = {
    "probe_fixtures.py": "the shared helper itself: it builds its CREATE from table_info at run time",
    "null_insert_probe.py": "this file: CREATE text only in docstrings and regexes; its dynamic half uses the real writers",
    "probe_harness.py": "harness utility, not a probe; it creates no fixture nodes",
}


def _line_offset(src, line):
    """Character offset of the start of 1-based `line`."""
    off = 0
    for _ in range(line - 1):
        off = src.index("\n", off) + 1
    return off


# A probe CREATE routed through probe_fixtures.create_cypher(<conn>, "CREATE (...)")
# gets every unset STRING column written at run time: the statement's own map may omit
# them. The CREATE text must be the helper call's statement argument.
_RE_HELPER_PREFIX = re.compile(
    r"create_cypher\(\s*[\w.\[\]]+\s*,\s*(?:[rfbu]{0,2}(?:\"\"\"|\"|'))?\s*$")


def _routed_through_helper(src, line_start, table):
    """True when the CREATE on the line starting at `line_start` is the statement
    argument of create_cypher(...)."""
    m = _RE_CREATE.search(src, line_start)
    if not m:
        return False
    return bool(_RE_HELPER_PREFIX.search(src[max(0, m.start() - 160):m.start()]))


def static_violations(backend):
    """-> (found, unreadable, sites, risky). Production AND probe files; a hit's
    `rel` is the path under backend/ (probe hits are under db/)."""
    cols, nodes = learn_schema(backend)
    risky = at_risk(cols)
    found, unreadable, sites = [], [], 0
    for path in _py_files(backend):
        fname = os.path.basename(path)
        if fname in PROBE_EXEMPT:
            continue
        src = _read(path)
        rel = os.path.relpath(path, backend).replace("\\", "/")
        # A table this FILE declares itself (a bare CREATE NODE TABLE, no IF NOT
        # EXISTS) lives in the file's own empty throwaway database: no real rows,
        # no rewritten column to scramble. That is the one per-table exemption a
        # probe gets; it is derived, so it cannot go stale.
        own = set(re.findall(r"CREATE NODE TABLE\s+(?!IF\b)(\w+)", _flatten(src))) \
            if _is_exempt_file(fname) else set()
        for line, table, keys in find_creates(src):
            if table not in nodes or table in own:
                continue
            if _routed_through_helper(src, line_start=_line_offset(src, line), table=table):
                sites += 1
                continue
            sites += 1
            if keys is None:
                unreadable.append((rel, line, table))
                continue
            for col in sorted(risky.get(table, {})):
                if col in keys:
                    continue
                if (rel, table, col) in FORGE_TIME_ALLOW:
                    continue
                found.append((rel, line, table, col))
    return found, unreadable, sites, risky


def run_static(backend):
    found, unreadable, sites, risky = static_violations(backend)
    print(f"[static] {sites} node CREATE sites; at-risk columns: "
          + "; ".join(f"{t}({', '.join(sorted(c))})" for t, c in sorted(risky.items())))
    check("the scan found the node CREATE sites it exists to police", sites >= 40,
          f"only {sites}")
    check("the scan learned Character and MemoryNode's at-risk columns",
          {"values", "dynasty", "council_of", "soul"} <= set(risky.get("Character", {}))
          and "moments" in risky.get("MemoryNode", {}),
          str({t: sorted(c) for t, c in risky.items() if t in ("Character", "MemoryNode")}))
    check("no node CREATE is a parameter map the scan cannot read",
          not unreadable, "; ".join(f"{r}:{l} {t}" for r, l, t in unreadable))
    by_site = {}
    for rel, line, table, col in found:
        by_site.setdefault((rel, line, table), []).append(col)
    for (rel, line, table), cs in sorted(by_site.items()):
        check(f"{rel}:{line} CREATE {table} writes every STRING column", False,
              "omits " + ", ".join(cs))
    if not by_site:
        check("every node CREATE writes every no-DEFAULT STRING column", True)
    return risky


# --------------------------------------------------------------------------
# (2) Dynamic: the real writers, then read every STRING column back.
# --------------------------------------------------------------------------
def _string_columns(conn, table):
    res = conn.execute(f"CALL TABLE_INFO('{table}') RETURN *")
    out = []
    while res.has_next():
        row = res.get_next()
        if str(row[2]).upper() in STRING_TYPES and not row[4]:
            out.append((row[1], str(row[2]).upper()))
    return out


def _null_columns(conn, table, ids):
    """(id, column) for every STRING / STRING[] column that reads back NULL on
    any of `ids`."""
    bad = []
    for col, _typ in _string_columns(conn, table):
        res = conn.execute(
            f"MATCH (n:{table}) WHERE n.id IN $ids RETURN n.id, n.{col}", {"ids": list(ids)})
        seen = set()
        while res.has_next():
            nid, val = res.get_next()
            seen.add(nid)
            if val is None:
                bad.append((nid, col))
        for nid in set(ids) - seen:
            bad.append((nid, "(row missing)"))
    return bad


def run_dynamic():
    from db import probe_harness as ph

    work = tempfile.mkdtemp(prefix="null_insert_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "null_insert_probe"))
        from db import edge_memory_engine as eme
        from db import memory_gen as mg
        from db import placeholder_generator as pg
        eme.ensure_memory_node_narrative_column(conn)

        # --- Character: the placeholder mint, single and batched. ---
        dob = datetime.date(1040, 6, 1)
        pg.insert_placeholder_char(conn, "ch_nullprobe_a", "Probe Alpha", dob, "Male")
        pg.insert_placeholder_chars(conn, [
            {"char_id": "ch_nullprobe_b", "name": "Probe Beta", "dob": dob,
             "gender": "Female"},
            {"char_id": "ch_nullprobe_c", "name": "Probe Gamma", "dob": dob,
             "gender": "Male", "roles": ["Resident"]},
        ])
        ids = ["ch_nullprobe_a", "ch_nullprobe_b", "ch_nullprobe_c"]
        bad = _null_columns(conn, "Character", ids)
        check("the placeholder mint writes no NULL into any Character STRING column",
              not bad, str(sorted({c for _, c in bad})))

        # --- MemoryNode: the long-memory writer (empty narrative) and the
        #     edge-memory writer (no defining_moments). ---
        mem_a = mg._write_memory_node(conn, "ch_nullprobe_a", "He kept the tally.",
                                      5, datetime.date(1060, 1, 1), narrative="")
        m1, m2 = eme.write_edge_memories(
            conn, "ch_nullprobe_a", "ch_nullprobe_b",
            {"summary_a_to_b": "A knows B.", "person_a_perspective": "I know her.",
             "summary_b_to_a": "B knows A.", "person_b_perspective": "I know him."},
            datetime.date(1066, 1, 1))
        bad = _null_columns(conn, "MemoryNode", [mem_a, m1, m2])
        check("memory_gen and edge_memory_engine write no NULL into any MemoryNode STRING column",
              not bad, str(sorted({c for _, c in bad})))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("the dynamic half ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)


def main():
    run_static(_BACKEND)
    run_dynamic()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
