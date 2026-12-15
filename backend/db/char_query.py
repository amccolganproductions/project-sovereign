"""The Character row, once.

main.py carried three near-identical 20/22-column Character RETURN clauses
(fetch_characters, the dialogue world-pull, the character sheet), each
consumed by positional index — the physique epic's "keep rows [20]/[21] in
sync" trap. The column order lives HERE now; consumers read by name.

Add a new column: append to FIELDS (or FIELDS_FULL for enrichment-only
tails) and every query and mapper follows.
"""

# The base sheet — every consumer wants these twenty.
FIELDS = [
    "id", "name", "dob", "gender", "sexuality", "health", "piety", "stress",
    "gold", "military_strength", "roles", "visible_traits", "hidden_traits",
    "goals", "voice_profile", "physical_description",
    "personality_description", "clothing", "is_noble",
]
# `secret` is NOT a column here any more (Crimes & Punishment C1): a soul's
# secrets are Deeds, read through secret_store.read. A row dict carries
# rec["secret"] = [] until `attach_secrets` fills it with the soul's entries
# (the list shape secret_store's pure functions all accept).
# The full pull adds the body (ghost figures / appearance fallback) and the
# soul sheet (db/soul.py): `values` are the poles this soul ADMIRES (a closed
# vocabulary drawn from traits.json's axes — NOT the poles they embody, which
# are visible_traits), `soul` is the JSON sheet, `outlook` is the hidden
# 0..100 temperament that never reaches the dialogue prompt.
FIELDS_FULL = FIELDS + ["physical_traits", "physique",
                        "values", "soul", "outlook"]

# A STRING[] ALTER with no DEFAULT reads back as NULL, not [] — kuzu 0.11.3.
_COL_EXPR = {
    "physique": "coalesce(c.physique, '')",
    "soul": "coalesce(c.soul, '')",
    "outlook": "coalesce(c.outlook, 50)",
}


def _col(f):
    return _COL_EXPR.get(f, f"c.{f}")


CHAR_RETURN = ", ".join(_col(f) for f in FIELDS_FULL)   # 24 columns
CHAR_RETURN_BASE = ", ".join(_col(f) for f in FIELDS)   # the 19-column prefix

# Tails absent from the 20-column base rows, and what they read as when absent.
_TAIL_DEFAULTS = {"physical_traits": None, "physique": None,
                  "values": None, "soul": None, "outlook": None}


def char_row_to_dict(row):
    """Positional row → named dict. Tolerates the 20-column base rows (the
    physique/soul tails default to None)."""
    rec = dict(zip(FIELDS_FULL, row))
    for k, v in _TAIL_DEFAULTS.items():
        rec.setdefault(k, v)
    # kuzu hands back NULL for a never-written STRING[]; every consumer wants
    # a list it can iterate without a None guard.
    if rec.get("values") is None:
        rec["values"] = []
    rec["secret"] = []
    return rec


def attach_secrets(conn, recs, joined=False, ids=None):
    """Fill rec["secret"] on each row dict from the Deed store: the soul's
    secret_store entries (a LIST — every pure secret_store function takes one
    in place of the old raw column), or the prose joined when `joined`.

    BULK: one query names the souls that are in any deed at all; only those
    are read(), so a pull of every soul in the world costs one query plus a
    read per soul that has a deed — a soul with none has no secret, exactly
    as read() would say.

    `ids` (perf 11-22): only these souls are asked about, so a scoped pull
    (fetch_characters only_ids) does not read the world's deeds to fill a
    room's handful of rows. None = every soul."""
    from db import secret_store
    got = secrets_map(conn, ids)
    for rec in recs:
        entries = got.get(rec.get("id"), [])
        rec["secret"] = secret_store.joined(entries) if joined else entries
    return recs


def secrets_map(conn, ids=None):
    """{cid: secret_store entries} for every soul that holds any (souls with
    none are absent) — the bulk read, a fixed handful of queries."""
    from db import secret_store
    holders = sorted(involved_souls(conn, ids))
    got = secret_store.read_bulk(conn, holders)
    return {c: e for c, e in got.items() if e}


def involved_souls(conn, ids=None):
    """The ids of every soul that is in any Deed at all — the only souls
    whose secret_store.read can be non-empty. One query."""
    # THE RECORD IS NOT A SECRET (Past as Deeds, 2026-10-19). Once the Annals
    # give every soul a birth, a wedding, a hunt, "every soul in any deed" is
    # every soul, and fetch_characters would read secrets for the whole world
    # on every prompt (120 souls was already 1.7 s). Deeds of the blameless
    # record families — life, bond, rite, gathering, service, calamity — can
    # never be a secret entry, so they do not make a soul a holder.
    from db import deed_catalog as _dc
    benign = sorted(k for k, s in _dc.CATALOG.items()
                    if s.family in ("life", "bond", "rite", "gathering",
                                    "service", "calamity"))
    out = set()
    if ids is not None and not ids:
        return out              # nobody asked about: nothing to read
    try:
        if ids is None:
            res = conn.execute("MATCH (c:Character)-[:INVOLVED_IN]->(d:Deed) "
                               "WHERE NOT d.kind IN $benign "
                               "RETURN DISTINCT c.id", {"benign": benign})
        else:
            res = conn.execute("MATCH (c:Character)-[:INVOLVED_IN]->(d:Deed) "
                               "WHERE c.id IN $ids AND NOT d.kind IN $benign "
                               "RETURN DISTINCT c.id",
                               {"benign": benign, "ids": sorted(ids)})
        while res.has_next():
            out.add(res.get_next()[0])
    except Exception:
        pass
    return out
