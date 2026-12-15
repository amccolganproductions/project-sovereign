"""Shared fixture helpers for probes (Kuzu Law #10, AGENTS.md).

Most probes run on a COPY OF A REAL WORLD, where a node CREATE that leaves a STRING /
STRING[] column NULL makes the next checkpoint (a save, a close) re-encode that column's
index without re-packing it; a later string scan then reads another row's value or dies
natively (0xC0000005). Every fixture node a probe CREATEs goes through `create_full`, which
reads the live schema (`CALL table_info`) and writes '' / [] into every STRING / STRING[]
column the caller did not set. null_insert_probe's static scan polices probe files too.
"""


def create_full(conn, table, props):
    """CREATE one `table` node with `props`, writing '' into every other STRING column and
    [] into every other STRING[] column the live schema has (a column added later is covered
    too). Values the caller gave are written unchanged (a None is replaced the same way)."""
    m = {k: v for k, v in props.items() if v is not None}
    res = conn.execute(f"CALL table_info('{table}') RETURN *")
    while res.has_next():
        r = res.get_next()
        # (property id, name, type, default, primary key)
        name, typ = str(r[1]), str(r[2]).upper()
        if name not in m and typ.startswith("STRING"):
            m[name] = [] if typ.endswith("[]") else ""
    conn.execute(f"CREATE (x:{table} {{" + ", ".join(f"{k}: ${k}" for k in m) + "})", m)


def _scan_map(cy, open_i):
    """Index just past the `}` that closes the `{` at cy[open_i] (quotes respected)."""
    depth, q, i = 0, None, open_i
    while i < len(cy):
        ch = cy[i]
        if q:
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced property map in: " + cy[:120])


def _top_keys(body):
    """The property names written in a Cypher map body (top level only)."""
    keys, depth, q, cur = set(), 0, None, []
    parts = []
    for ch in body:
        if q:
            cur.append(ch)
            if ch == q:
                q = None
            continue
        if ch in "'\"":
            q = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    for p in parts:
        name, sep, _ = p.partition(":")
        if sep and name.strip().isidentifier():
            keys.add(name.strip())
    return keys


def string_columns(conn, table):
    """[(name, type)] of every STRING / STRING[] column `table` has right now."""
    out = []
    res = conn.execute(f"CALL table_info('{table}') RETURN *")
    while res.has_next():
        r = res.get_next()
        if str(r[2]).upper().startswith("STRING"):
            out.append((str(r[1]), str(r[2]).upper()))
    return out


def fill_cypher(conn, cypher):
    """`cypher` with every STRING / STRING[] column of the CREATEd node table that its
    property map leaves unset written as '' / [] (literals, so no parameter can clash).
    Statement text and parameters are otherwise untouched."""
    import re
    m = re.search(r"\bCREATE\s*\(\s*\w*\s*:\s*(\w+)\s*\{", cypher)
    if not m:
        return cypher
    open_i = m.end() - 1
    end = _scan_map(cypher, open_i)
    have = _top_keys(cypher[open_i + 1:end - 1])
    add = [f"{n}: " + ("[]" if t.endswith("[]") else "''")
           for n, t in string_columns(conn, m.group(1)) if n not in have]
    if not add:
        return cypher
    body = cypher[open_i + 1:end - 1]
    sep = ", " if body.strip() else ""
    return cypher[:end - 1] + sep + ", ".join(add) + cypher[end - 1:]


def ensure_node(conn, table, node_id):
    """The drop-in for `MERGE (x:T {id: $id})` in a probe: create the node (every STRING
    column written) when there is no such row, leave an existing one alone. A MERGE that
    creates writes only its key map, which is a NULL-string insert (Kuzu Law #10)."""
    res = conn.execute(f"MATCH (x:{table} {{id: $id}}) RETURN count(x)", {"id": node_id})
    if int(res.get_next()[0]) == 0:
        create_full(conn, table, {"id": node_id})


def create_cypher(conn, cypher, params=None):
    """Run a hand-written node CREATE statement with every unset STRING / STRING[] column
    written ('' / []): the drop-in for `conn.execute("CREATE (x:T {...})", params)` in a
    probe that has literals and parameters in its map. Returns the query result."""
    full = fill_cypher(conn, cypher)
    return conn.execute(full, params) if params is not None else conn.execute(full)


def step_to_ordinary_day(conn, label="probe"):
    """Move the world copy's clock forward to the next day NO faith keeps (calm-tide, user 11-26:
    New Year is a full rest day for every soul, and every fresh world opens on 1 January). A probe
    whose checks assume a working day (shops open, keepers serving, servants at their posts)
    calls this once before it stages anything. Returns the date it now stands on."""
    import datetime as _dt
    from db import holy_day as _hd
    res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    if not res.has_next():
        return None
    start = res.get_next()[0]
    if start is None:
        return None
    day = start
    while _hd.any_day_on(day):
        day += _dt.timedelta(days=1)
    if day != start:
        conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": day})
        print(f"[{label}] runs on an ordinary working day: {start} -> {day}")
    return day
