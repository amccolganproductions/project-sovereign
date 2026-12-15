"""My Father's Journal (Epic A — The Heir, phase A6).

When a player character dies and play continues as his successor, the dead
lord's knowledge dies with him, but his journal survives as an ordinary book
item in the new lord's satchel ("The Journal of <father's name>"). Whoever
owns the item can open and read the author's memories, dated as they were
lived, with names masked through the AUTHOR's own knowledge (perceived_npc
keyed on author_cid).
"""
import json

from db.name_knowledge import perceived_npc

JOURNAL_KIND = "journal"
BONUS_JOURNAL = "journal"
JOURNAL_VALUE = 10


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _parse_blob(raw):
    try:
        if isinstance(raw, str) and raw:
            b = json.loads(raw)
            return b if isinstance(b, dict) else {}
        return dict(raw) if isinstance(raw, dict) else {}
    except Exception:
        return {}


def item_id_for(old_pid):
    """Deterministic ItemNode id for `old_pid`'s journal."""
    return f"item_journal_{str(old_pid or '')[:12]}"


def is_journal(item_or_blob):
    """True when an item dict or raw/parsed blob is a minted journal."""
    if not item_or_blob:
        return False
    if isinstance(item_or_blob, dict):
        if item_or_blob.get("kind") == JOURNAL_KIND:
            return True
        if item_or_blob.get("bonus") == BONUS_JOURNAL:
            return True
        if str(item_or_blob.get("id") or "").startswith("item_journal_"):
            return True
        return _parse_blob(item_or_blob.get("blob")).get("kind") == JOURNAL_KIND
    if isinstance(item_or_blob, str):
        return _parse_blob(item_or_blob).get("kind") == JOURNAL_KIND
    return False


def _fmt_clock(g_date, g_time):
    g_time = 480 if g_time is None else g_time
    hour, minute = g_time // 60, g_time % 60
    ampm = "AM" if hour < 12 else "PM"
    display_hour = hour % 12 or 12
    months = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    date_s = (f"{g_date.day} {months[g_date.month]}, {g_date.year}"
              if g_date else "1 Jan, 1066")
    return date_s, f"{display_hour:02d}:{minute:02d} {ampm}"


def _family_of(conn, pid):
    """Deduped family map for `pid` (mirrors player_api._family_of)."""
    fam = {"Spouse": [], "Parent": [], "Child": [], "Sibling": [],
           "Concubine": [], "Patron": [], "Betrothed": []}
    seen = set()

    def add(bucket, rows):
        for r in rows:
            if r[0] not in seen and r[0] != pid:
                seen.add(r[0])
                fam[bucket].append((r[0], r[1]))

    add("Spouse", _rows(
        conn,
        "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
        "RETURN DISTINCT s.id, s.name",
        {"id": pid}))
    try:
        add("Spouse", _rows(
            conn,
            "MATCH (c:Character {id: $id})-[:WIDOW_OF]-(s:Character) "
            "RETURN DISTINCT s.id, s.name",
            {"id": pid}))
    except Exception:
        pass
    try:
        add("Concubine", _rows(
            conn,
            "MATCH (k:Character)-[:CONCUBINE_OF]->(c:Character {id: $id}) "
            "RETURN DISTINCT k.id, k.name", {"id": pid}))
        add("Patron", _rows(
            conn,
            "MATCH (c:Character {id: $id})-[:CONCUBINE_OF]->(p:Character) "
            "RETURN DISTINCT p.id, p.name", {"id": pid}))
        add("Betrothed", _rows(
            conn,
            "MATCH (c:Character {id: $id})-[:BETROTHED_TO]-(b:Character) "
            "RETURN DISTINCT b.id, b.name", {"id": pid}))
    except Exception:
        pass
    add("Parent", _rows(
        conn,
        "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character) "
        "RETURN DISTINCT p.id, p.name",
        {"id": pid}))
    add("Parent", _rows(
        conn,
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) "
        "RETURN DISTINCT p.id, p.name",
        {"id": pid}))
    add("Child", _rows(
        conn,
        "MATCH (c:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
        "RETURN DISTINCT k.id, k.name",
        {"id": pid}))
    add("Child", _rows(
        conn,
        "MATCH (k:Character)-[:IS_CHILD_OF]->(c:Character {id: $id}) "
        "RETURN DISTINCT k.id, k.name",
        {"id": pid}))
    add("Sibling", _rows(
        conn,
        "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character)"
        "<-[:IS_CHILD_OF]-(s:Character) RETURN DISTINCT s.id, s.name",
        {"id": pid}))
    add("Sibling", _rows(
        conn,
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}), "
        "(p)-[:IS_PARENT_OF]->(s:Character) RETURN DISTINCT s.id, s.name",
        {"id": pid}))
    return fam


def _family_ids(fam):
    return {cid for label, members in fam.items() if label != "Betrothed"
            for cid, _n in members}


def mint(conn, old_pid, new_pid):
    """Mint `old_pid`'s journal as an ItemNode in `new_pid`'s satchel.

    Idempotent: checks before creating the ItemNode (`item_journal_<old_pid[:12]>`)
    and ensures `new_pid` owns it via OWNS_ITEM. Sets every STRING column on
    ItemNode explicitly (Kuzu law 10). Returns the item id, or None if either
    character is missing.
    """
    if not conn or not old_pid or not new_pid or old_pid == new_pid:
        return None
    old_row = _one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN c.id, c.name",
        {"id": str(old_pid)},
    )
    new_row = _one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN c.id",
        {"id": str(new_pid)},
    )
    if not old_row or not new_row:
        return None
    author_cid = str(old_row[0])
    author_name = str(old_row[1] or "").strip() or "a Former Lord"
    iid = item_id_for(author_cid)
    name = f"The Journal of {author_name}"
    blob_str = json.dumps({
        "kind": JOURNAL_KIND,
        "author_cid": author_cid,
        "author_name": author_name,
    })
    if not _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.id", {"id": iid}):
        conn.execute(
            "CREATE (i:ItemNode {id: $id, name: $name, value: $value, "
            "bonus: $bonus, blob: $blob})",
            {
                "id": iid,
                "name": name,
                "value": JOURNAL_VALUE,
                "bonus": BONUS_JOURNAL,
                "blob": blob_str,
            },
        )
    if not _one(
        conn,
        "MATCH (c:Character {id: $cid})-[:OWNS_ITEM]->(i:ItemNode {id: $iid}) "
        "RETURN i.id",
        {"cid": str(new_pid), "iid": iid},
    ):
        conn.execute(
            "MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $iid}) DELETE r",
            {"iid": iid},
        )
        conn.execute(
            "MATCH (c:Character {id: $cid}), (i:ItemNode {id: $iid}) "
            "CREATE (c)-[:OWNS_ITEM]->(i)",
            {"cid": str(new_pid), "iid": iid},
        )
    return iid


def _author_entries(conn, author_cid):
    """Read `author_cid`'s journal memories in `/api/player/journal` shape,
    with names masked through `author_cid`'s knowledge and ordered newest last.
    """
    fam_ids = _family_ids(_family_of(conn, author_cid))
    by_id = {}
    _jq = (
        "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
        "OPTIONAL MATCH (m)-[:ABOUT_CHARACTER]->(a:Character) "
        "OPTIONAL MATCH (m)-[:OCCURRED_AT]->(l:LocationNode) "
        "RETURN m.id, m.subjective_summary, m.memory_type, m.current_date, "
        "m.current_time, m.importance, a.id, a.name, a.roles, a.is_noble, "
        "l.name, m.narrative"
    )
    try:
        _jrows = _rows(conn, _jq + ", m.deed_id", {"id": author_cid})
    except Exception:
        # a world forged before MemoryNode.deed_id: no entry has a deed
        _jrows = [tuple(x) + ("",) for x in _rows(conn, _jq, {"id": author_cid})]
    for r in _jrows:
        entry = by_id.setdefault(r[0], {
            "id": r[0],
            "summary": r[1],
            "type": r[2],
            "date": (None if r[2] == "edge_history"
                     else (_fmt_clock(r[3], r[4])[0] if r[3] else None)),
            "narrative": (r[11] if r[11] and r[11] != r[1] else None),
            "sort": (0 if r[2] == "edge_history" else 1,
                     str(r[3] or ""), r[4] or 0, str(r[0] or "")),
            "importance": r[5],
            "about": [],
            "place": r[10],
        })
        if r[12] and "deed_id" not in entry:
            entry["deed_id"] = r[12]
        if r[6]:
            shown = perceived_npc(
                conn, author_cid, r[6], r[7], roles=r[8], fam_ids=fam_ids
            )["name"]
            if shown and shown not in entry["about"]:
                entry["about"].append(shown)
    # Chronological order (oldest first, newest last); keep the same per-section
    # caps as /api/player/journal (60 newest short_term, 100 newest events,
    # all edge_history standings).
    all_entries = sorted(by_id.values(), key=lambda e: e["sort"])
    convs = [e for e in all_entries if e["type"] == "short_term"][-60:]
    events = [e for e in all_entries
              if e["type"] not in ("edge_history", "short_term")][-100:]
    standings = [e for e in all_entries if e["type"] == "edge_history"]
    entries = sorted(standings + events + convs, key=lambda e: e["sort"])
    for e in entries:
        del e["sort"]
    return entries


def read(conn, item_id, pid):
    """Read a journal item owned by `pid`.

    Verifies `(pid)-[:OWNS_ITEM]->(item_id)` and that the item is a journal,
    then returns the author's journal entries masked through the author's own
    name knowledge, ordered newest last.
    """
    if not conn or not item_id or not pid:
        return {
            "ok": False,
            "refused": True,
            "reason": "not_owned",
            "narration": "You do not carry that journal.",
            "item_id": str(item_id or ""),
            "name": None,
            "author_cid": None,
            "author_name": None,
            "entries": [],
        }
    row = _one(
        conn,
        "MATCH (c:Character {id: $cid})-[:OWNS_ITEM]->(i:ItemNode {id: $iid}) "
        "RETURN i.id, i.name, coalesce(i.blob, '')",
        {"cid": str(pid), "iid": str(item_id)},
    )
    if not row:
        return {
            "ok": False,
            "refused": True,
            "reason": "not_owned",
            "narration": "You do not carry that journal.",
            "item_id": str(item_id),
            "name": None,
            "author_cid": None,
            "author_name": None,
            "entries": [],
        }
    blob = _parse_blob(row[2])
    if blob.get("kind") != JOURNAL_KIND or not blob.get("author_cid"):
        return {
            "ok": False,
            "refused": True,
            "reason": "not_journal",
            "narration": "That is not a journal.",
            "item_id": str(item_id),
            "name": row[1],
            "author_cid": None,
            "author_name": None,
            "entries": [],
        }
    author_cid = str(blob["author_cid"])
    author_name = str(blob.get("author_name") or "").strip()
    if not author_name:
        arow = _one(
            conn,
            "MATCH (c:Character {id: $id}) RETURN c.name",
            {"id": author_cid},
        )
        author_name = str(arow[0] if arow and arow[0] else "").strip()
    entries = _author_entries(conn, author_cid)
    return {
        "ok": True,
        "refused": False,
        "item_id": row[0],
        "name": row[1] or (f"The Journal of {author_name}" if author_name else "A Journal"),
        "author_cid": author_cid,
        "author_name": author_name,
        "entries": entries,
    }
