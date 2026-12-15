"""
Address wishes — "call me by my name" outlives the turn it was spoken in.

The honorific style line is rebuilt from the player's gender every turn,
so an NPC who agreed to drop the 'm'lord' was overridden by the very next
prompt. A spoken wish about HOW to be addressed is now a record
(GameState.address_pref_state, the orders_state pattern) keyed by the NPC
who accepted it. The wish is stored as the player's OWN spoken line, not
a flag — nuance like "use my name when we are alone" stays intact and the
model is trusted to honor it with judgment.

Wishes come from the parley turn itself: the dialogue JSON's 'order' key
carries do='address' when the NPC's speech accepts the command (rule 8c);
parley_turn then stores the player's actual words. Newest wish wins; a
wish that restores the proper style simply clears the record.
"""
import json
import re

WISH_MAX_CHARS = 160

# "Call me m'lord again, as is proper" — restoring the DEFAULT style is a
# clear, not a wish to carry. Nuanced restores ("call me m'lord when others
# are near") stay stored as wishes: the quoted words carry the nuance.
_RESTORE_RE = re.compile(
    r"call me\s+(?:m'?\s?lord|my lord|m'?\s?lady|my lady|sire|madam)", re.I)
_NUANCE_RE = re.compile(
    r"\b(when|alone|company|public|others|unless|except|save)\b", re.I)


def is_restore_line(text):
    """True when a spoken line plainly restores the proper style."""
    t = " ".join(str(text or "").split())
    return bool(_RESTORE_RE.search(t)) and not _NUANCE_RE.search(t)


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_address_pref"):
        return
    try:
        conn.execute(
            "ALTER TABLE GameState ADD address_pref_state STRING DEFAULT ''")
        print("Added GameState.address_pref_state column.")
    except Exception:
        pass
    conn.__dict__["_sov_ddl_address_pref"] = True


def _load(conn):
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.address_pref_state")
        raw = row[0] if row else ""
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def _save(conn, blob):
    try:
        conn.execute("MATCH (g:GameState) SET g.address_pref_state = $s",
                     {"s": json.dumps(blob) if blob else ""})
    except Exception:
        ensure_schema(conn)
        conn.execute("MATCH (g:GameState) SET g.address_pref_state = $s",
                     {"s": json.dumps(blob) if blob else ""})


def set_wish(conn, cid, wish, by_cid, now_min):
    """Record a standing address wish for one NPC. Newest wins."""
    wish = " ".join(str(wish or "").split())[:WISH_MAX_CHARS]
    if not cid or not wish:
        return None
    ensure_schema(conn)
    blob = _load(conn)
    rec = {"wish": wish, "by": by_cid or "", "since": int(now_min or 0)}
    blob[cid] = rec
    _save(conn, blob)
    return rec


def clear_wish(conn, cid):
    blob = _load(conn)
    if cid in blob:
        del blob[cid]
        _save(conn, blob)


def get_wish(conn, cid):
    """This NPC's standing address wish, or None."""
    rec = _load(conn).get(cid)
    if not rec or not rec.get("wish"):
        return None
    return rec
