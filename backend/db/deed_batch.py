"""deed_batch.py - the UNWIND batch writer for Deeds (Past as Deeds D4; the
OPEN_ITEMS:642 wish).

deeds.record costs 5-15 queries per deed (a check, the CREATE, one MATCH +
CREATE per INVOLVED_IN, one per KNOWS_DEED, the glad rules, the reactions).
The Annals write thousands of deeds at the forge, so this writes them in a
handful of UNWIND queries per chunk instead.

WHAT IT NEVER DOES (plan R2): it never calls deeds.record, glad_for, learn or
react. A past deed recorded by the Annals is not news to anyone - the rolled
regard already holds the feeling - so no heart moves and no witness turn is
queued. KNOWS_DEED is written directly.

Kuzu law 10: every STRING column of Deed is written on every CREATE - the
column list is read from the live table (CALL table_info), so a column added
later (end_minute / part_of came in D1) can never be left NULL by a writer that
did not know it existed. '' for a missing string, 0 for a number, false for a
boolean; never None.

Idempotent: the ids that already exist are read once per chunk and skipped (a
set difference in Python - law 1); for a deed that already exists only the
INVOLVED_IN and KNOWS_DEED rows it lacks are added, so a rerun converges and a
late soul can join an old deed (a calamity's new knower) without a duplicate.

Never call this inside an open transaction you cannot afford to lose: a failed
statement inside a Kuzu transaction aborts it (the birth-doctor lesson). The
writer does no DDL.

Input: a list of dicts
  {id, kind, minute, end_minute, since_year, ongoing, place_id, fort_id,
   county_id, facts (list[str]), origin, text, severity, part_of,
   parties [(cid, role)], knowers [(cid, via, minute)]}
Any other Deed column (crime_key, forum, victim_id, ref_id, ...) may be given
too; anything absent is written as its type's empty value.
"""

CHUNK = 500


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _deed_columns(conn):
    """[(name, type)] of the Deed table, read from the live schema on every
    write - never cached: an ALTER between two writes (deeds.ensure_schema on
    an older world) must not leave its new column out of the next CREATE."""
    return [(str(r[1]), str(r[2]).upper())
            for r in _rows(conn, "CALL table_info('Deed') RETURN *")]


def _stance_blank(conn):
    """The KNOWS_DEED stance and word columns (deed reactions P1, the Word W0a)
    as literal empties for a raw CREATE - '' / 0, never NULL (Kuzu law 10). A
    past deed of the Annals holds no view: '' is "has not taken one" (no heart
    moves here, R2). Read from the live table like _deed_columns: a world whose
    KNOWS_DEED predates the columns gets '' (the old CREATE)."""
    cols = {str(r[1]) for r in _rows(conn, "CALL table_info('KNOWS_DEED') RETURN *")}
    out = ""
    for name in ("stance", "stance_by", "stance_why",
                 "source", "sources", "belief", "hushed_by", "hush_how"):
        if name in cols:
            out += f", {name}: ''"
    for name in ("stance_day", "echo_day", "hops", "react_w", "hush_day"):
        if name in cols:
            out += f", {name}: 0"
    return out


def _empty(typ):
    if typ.startswith("STRING"):
        return ""
    if typ.startswith("BOOL"):
        return False
    if typ.startswith("INT") or typ.startswith("SERIAL"):
        return 0
    if typ.startswith("DOUBLE") or typ.startswith("FLOAT"):
        return 0.0
    return None


def _clean_facts(facts):
    """Deed.facts is stored comma-joined (deeds.record): a fact may hold no
    comma, or it would split into two on read."""
    out = []
    for f in facts or ():
        f = str(f or "").replace(",", " ").strip()
        if f:
            out.append(f)
    return ",".join(out)


def _node_row(d, cols):
    row = {}
    for name, typ in cols:
        if name == "facts":
            v = d.get("facts")
            row[name] = v if isinstance(v, str) else _clean_facts(v)
            continue
        v = d.get(name)
        if v is None:
            v = _empty(typ)
        elif typ.startswith("STRING"):
            v = str(v)
        elif typ.startswith("BOOL"):
            v = bool(v)
        elif typ.startswith("INT"):
            v = int(v)
        row[name] = v
    return row


def write(conn, deeds):
    """Write `deeds` (see the module docstring). Returns
    {'deeds': new deed nodes, 'involved': new INVOLVED_IN, 'knows': new
    KNOWS_DEED}. Raises on a database error (the caller decides; the Annals
    print and go on)."""
    out = {"deeds": 0, "involved": 0, "knows": 0}
    if not deeds:
        return out
    cols = _deed_columns(conn)
    if not cols:
        raise RuntimeError("no Deed table")
    # One spec per id (a caller that dealt one twice keeps the first) - and
    # the parties/knowers of a repeat are folded into it.
    by_id = {}
    for d in deeds:
        did = d.get("id")
        if not did:
            continue
        if did in by_id:
            by_id[did]["parties"] = (list(by_id[did].get("parties") or [])
                                     + list(d.get("parties") or []))
            by_id[did]["knowers"] = (list(by_id[did].get("knowers") or [])
                                     + list(d.get("knowers") or []))
            continue
        by_id[did] = dict(d)
    ids = list(by_id)
    col_list = ", ".join(f"{n}: r.{n}" for n, _t in cols)
    create_q = f"UNWIND $rows AS r CREATE (:Deed {{{col_list}}})"
    blank = None          # the KNOWS_DEED stance empties, read at first need
    for i in range(0, len(ids), CHUNK):
        chunk = ids[i:i + CHUNK]
        have = {r[0] for r in _rows(
            conn, "MATCH (d:Deed) WHERE d.id IN $ids RETURN d.id", {"ids": chunk})}
        new = [x for x in chunk if x not in have]
        if new:
            conn.execute(create_q, {"rows": [_node_row(by_id[x], cols) for x in new]})
            out["deeds"] += len(new)
        # What the existing deeds already hold (new deeds hold nothing yet).
        inv_have, know_have = set(), set()
        if have:
            old = sorted(have)
            for c, d, role in _rows(
                    conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                          "WHERE d.id IN $ids RETURN c.id, d.id, r.role",
                    {"ids": old}):
                inv_have.add((c, d, role or ""))
            for c, d in _rows(
                    conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed) "
                          "WHERE d.id IN $ids RETURN c.id, d.id", {"ids": old}):
                know_have.add((c, d))
        inv_rows, know_rows = [], []
        for did in chunk:
            d = by_id[did]
            for cid, role in d.get("parties") or ():
                key = (cid, did, role or "")
                if not cid or key in inv_have:
                    continue
                inv_have.add(key)
                inv_rows.append({"c": str(cid), "d": did, "role": str(role or "")})
            for k in d.get("knowers") or ():
                cid, via, minute = k[0], k[1], k[2]
                if not cid or (cid, did) in know_have:
                    continue
                know_have.add((cid, did))
                know_rows.append({"c": str(cid), "d": did, "via": str(via or ""),
                                  "m": int(minute or d.get("minute") or 0)})
        for j in range(0, len(inv_rows), CHUNK * 4):
            part = inv_rows[j:j + CHUNK * 4]
            conn.execute(
                "UNWIND $rows AS r MATCH (c:Character {id: r.c}), (d:Deed {id: r.d}) "
                "CREATE (c)-[:INVOLVED_IN {role: r.role, text: '', seq: -1}]->(d)",
                {"rows": part})
            out["involved"] += len(part)
        if know_rows and blank is None:
            blank = _stance_blank(conn)     # once per write, not per chunk
        for j in range(0, len(know_rows), CHUNK * 4):
            part = know_rows[j:j + CHUNK * 4]
            conn.execute(
                "UNWIND $rows AS r MATCH (c:Character {id: r.c}), (d:Deed {id: r.d}) "
                "CREATE (c)-[:KNOWS_DEED {via: r.via, minute: r.m, pressed: false"
                + blank + "}]->(d)",
                {"rows": part})
            out["knows"] += len(part)
    return out


def add_knowers(conn, rows):
    """KNOWS_DEED only, for deeds that already exist: rows [(cid, deed_id,
    via, minute)]. Skips a (cid, deed) already known. Returns how many were
    written."""
    rows = [r for r in rows or () if r[0] and r[1]]
    if not rows:
        return 0
    n = 0
    dids = sorted({r[1] for r in rows})
    have = set()
    for i in range(0, len(dids), CHUNK):
        for c, d in _rows(conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed) "
                                "WHERE d.id IN $ids RETURN c.id, d.id",
                          {"ids": dids[i:i + CHUNK]}):
            have.add((c, d))
    todo = []
    for cid, did, via, minute in rows:
        if (cid, did) in have:
            continue
        have.add((cid, did))
        todo.append({"c": str(cid), "d": str(did), "via": str(via or ""),
                     "m": int(minute or 0)})
    blank = _stance_blank(conn) if todo else ""     # once, not per chunk
    for j in range(0, len(todo), CHUNK * 4):
        part = todo[j:j + CHUNK * 4]
        conn.execute(
            "UNWIND $rows AS r MATCH (c:Character {id: r.c}), (d:Deed {id: r.d}) "
            "CREATE (c)-[:KNOWS_DEED {via: r.via, minute: r.m, pressed: false"
            + blank + "}]->(d)",
            {"rows": part})
        n += len(part)
    return n
