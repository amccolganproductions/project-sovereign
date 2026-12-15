"""A soul's secrets — the ONE door (backend/db/secret_store.py).

NAMED `secret_store`, NOT `secrets`. `backend/db` goes on sys.path, and a
module called `secrets` there SHADOWS the standard library's — which numpy's
`random/bit_generator.pyx` imports (`from secrets import randbits`). The first
run of this module under that name took scipy, numpy, map_generator and the
whole of world-gen down with an ImportError that named none of them. Do not
rename it back.

WHY A LIST.
A soul used to hold exactly one secret, because `Character.secret` was one
STRING and nothing had ever needed a second. That is not how a life works, and
it is not how this game will work: the user's rule (2026-09-03) is that souls
will pick secrets up as they go — an affair begun in play, a killing witnessed,
a debt hidden — so the shape has to hold more than one from the start, before
fifteen readers grow used to a bare string.

WHY NOT A NEW COLUMN.
`Character.secret` stays a STRING and now carries a JSON array. That is exactly
what `Character.soul` already does (db/soul.py), so it is a shape this codebase
already knows, and it means:

  * no Kuzu column migration, and no lazy-column fallback to get wrong (the
    bond-history epic proved those degrade PER COLUMN and silently);
  * every world forged before today keeps working — `load` reads a bare
    non-JSON string as a one-secret list, which is precisely what it was.

THE ENTRY SHAPE.
    {
      "text":  "the secret itself, first person, with its particulars",
      "kind":  "Incestuous" | "Adulterer" | ... | a secret_domain key | None,
      "with":  cid of the other party to a two-way secret, else None,
      "since": "1064" or a season phrase, else None,
      "known_to": [cid, ...]   # who ELSE has learned it. See add_knower.
    }

`known_to` HAS NO WRITER YET, and that is a narrower statement than the one
that stood here. A secret IS already learned in play — the parley referee
reports one and `reckoning.py` writes a KNOWS_FACT edge for it — but that
writer records only THAT a secret was learned, never WHICH. `known_to` is the
per-secret half, and it waits on the one exposure door that will write the
edge and this list together so the two cannot drift apart.

`kind` IS THE FIELD TRUTH IS TESTED ON — see `truth_of` at the foot of this
module. It is a token to be compared, never prose to be read: a hidden trait
verbatim ("Adulterer"), or the domain KEY ("coin"), never the domain's
descriptive line.

(Its first writer, 2026-09-29: `add_knower_and_write`, when a bite is seen —
the witness learns the biter's Vampire secret; the KNOWS_FACT half is written
beside it by crime_actions.bite.)

NOTHING HERE TOUCHES THE GRAPH except the five that take a live connection:
`read`, `write`, `add_and_write`, `add_knower_and_write` and `secret_truth_of`. (The old note named
`add`, which is pure, and missed `read`, which is not.) Everything else is
pure and safe to call from a prompt builder.
"""

import json

# The dossier and the prompts both cap what they show; a soul with forty
# secrets is a bug upstream, not something to render.
MAX_SECRETS = 8


def load(raw):
    """Read a soul's secrets from whatever `c.secret` actually holds.

    Tolerant BY DESIGN — this is the only place that has to know the column
    was once a bare string:
      * a JSON array  -> that list, each entry normalised
      * a JSON object -> a one-entry list
      * plain prose   -> a one-entry list (every world forged before today)
      * empty / None  -> []
    """
    if not raw:
        return []
    if isinstance(raw, (list, tuple)):
        return [_entry(x) for x in raw if x]
    if isinstance(raw, dict):
        return [_entry(raw)]
    text = str(raw).strip()
    if not text:
        return []
    if text[0] in "[{":
        try:
            parsed = json.loads(text)
        except Exception:
            return [_entry(text)]
        if isinstance(parsed, list):
            return [_entry(x) for x in parsed if x]
        if isinstance(parsed, dict):
            return [_entry(parsed)]
        return [_entry(text)]
    return [_entry(text)]


def _entry(x):
    """One secret, in the canonical shape, from a string or a partial dict."""
    if isinstance(x, str):
        return {"text": x.strip(), "kind": None, "with": None,
                "since": None, "known_to": []}
    if not isinstance(x, dict):
        return {"text": str(x).strip(), "kind": None, "with": None,
                "since": None, "known_to": []}
    known = x.get("known_to")
    out = {
        "text": str(x.get("text") or "").strip(),
        "kind": x.get("kind") or None,
        "with": x.get("with") or None,
        "since": x.get("since") or None,
        "known_to": list(known) if isinstance(known, (list, tuple)) else [],
    }
    # The deed the entry stands for (Crimes & Punishment C1): carried so a
    # read -> change -> write round trip lands on the same deed.
    if x.get("deed_id"):
        out["deed_id"] = x["deed_id"]
    # A PAST DEED's shape (db/past_dealer, drama arcs Stage S): its kind,
    # minute, end, victim and the marriage years, carried from the forge's
    # staging to deeds.write_entries. Absent on every other entry.
    if isinstance(x.get("past"), dict):
        out["past"] = dict(x["past"])
    return out


def dump(entries):
    """Serialise for the column. Empty list -> empty string, so a secretless
    soul reads falsy exactly as it always did.

    NORMALISES THROUGH `load` FIRST, and that is not decoration. Handed a bare
    prose string this used to iterate it CHARACTER BY CHARACTER and store eight
    one-letter secrets; handed a single dict it stored the dict's KEYS. `add`
    and `add_knower` already went through `load`; this one did not, and it is
    the function every writer reaches for.
    """
    clean = [e for e in load(entries) if e["text"]]
    if not clean:
        return ""
    return json.dumps(clean[:MAX_SECRETS], ensure_ascii=False)


# KINDS NO WHOLE-LIST REWRITE MAY DROP. The enrichment writes (world-gen's
# `_apply_enrichment`, main's lazy `_ondemand_write`) assign a soul's WHOLE
# list from one fresh secret; an entry of one of these kinds was added by a
# pass of its own (db/lover_child.py: the lover's child, IN ADDITION to the
# soul's own secret) and must be carried over, or a later lazy enrichment of
# the lover would erase it (the wizard book, E10).
PRESERVED_KINDS = ("Secret Child",)


def preserved(raw):
    """The entries of `raw` a whole-list rewrite must keep, in order. Pure."""
    keep = {kind_key(k) for k in PRESERVED_KINDS}
    return [e for e in load(raw) if e["text"] and kind_key(e.get("kind")) in keep]


def texts(raw):
    """Just the prose, in order — what a prompt or a dossier wants."""
    return [e["text"] for e in load(raw) if e["text"]]


def joined(raw, sep=" "):
    """Every secret as one string, for the readers that still want one.

    Deliberately NOT a truncation to the first: a reader that shows one of
    three secrets is lying by omission, and the old single-secret readers were
    all written to show 'the secret', not 'a secret'.
    """
    return sep.join(texts(raw))


def first(raw):
    """The first secret's prose, or '' — for a reader that genuinely wants one
    (a single-line caption, say), and knows it is choosing."""
    t = texts(raw)
    return t[0] if t else ""


def of_kind(raw, kind):
    """Every secret dealt by a particular trait or domain."""
    return [e for e in load(raw) if e.get("kind") == kind]


def revealed_by(raw, known_kinds):
    """The prose a listener learns when they have discovered these hidden
    traits of a soul: the secrets OF THOSE KINDS, joined. Pure.

    Discovering one trait used to hand over the soul's whole list (plan E13):
    learning a lord's Secret Child also told his Incestuous prose. A list with
    no kinds at all (a world forged before secrets had them: one prose secret)
    still reads whole, as it always did."""
    ents = [e for e in load(raw) if e["text"]]
    if not ents:
        return ""
    if not any(e.get("kind") for e in ents):
        return " ".join(e["text"] for e in ents)
    want = {kind_key(k) for k in (known_kinds or ())}
    return " ".join(e["text"] for e in ents if kind_key(e.get("kind")) in want)


def partner_ids(raw):
    """The other party to every two-way secret this soul holds."""
    return [e["with"] for e in load(raw) if e.get("with")]


def add(entries, text, *, kind=None, with_id=None, since=None, past=None,
        deed_id=None):
    """Append one secret to a list, in place-ish (returns the new list).

    Pure — no connection, no write. `write` is what persists. `past` and
    `deed_id` (db/past_dealer's forge-dealt past deeds only) ride the entry
    to deeds.write_entries; every other caller leaves them out.
    """
    out = list(load(entries))
    text = str(text or "").strip()
    if not text:
        return out
    _x = {"text": text, "kind": kind, "with": with_id, "since": since}
    if past:
        _x["past"] = past
    if deed_id:
        _x["deed_id"] = deed_id
    out.append(_entry(_x))
    return out[:MAX_SECRETS]


def add_knower(entries, index, cid):
    """PLACEHOLDER for the day secrets are learned in play.

    Records that `cid` now knows secret `index`. Nothing calls this yet; when
    a mechanism arrives (a witness, a confession, a letter read) this is where
    it writes, and `known_to` is what the fog-of-war reader will consult.
    """
    out = list(load(entries))
    if 0 <= index < len(out) and cid and cid not in out[index]["known_to"]:
        out[index]["known_to"].append(cid)
    return out


# --- the graph ---------------------------------------------------------------

def read(conn, cid):
    """Every secret this soul holds, from the graph — THE DEEDS (Crimes &
    Punishment C1). A secret is no longer a list kept on the soul: it is a
    deed the soul is in that would shame it and that few know, and the
    soul's own sentence about it rides its INVOLVED_IN edge (db/deeds.py,
    entries_of). One store: a deed done in play reaches every reader of this
    function with no extra wiring."""
    try:
        from db import deeds
        return [_entry(e) for e in deeds.entries_of(conn, cid)][:MAX_SECRETS]
    except Exception as exc:
        print(f"[secrets] read {cid} failed: {exc}")
    return []


def read_bulk(conn, cids):
    """{cid: read(conn, cid)} for many souls in a fixed handful of queries
    (deeds.entries_bulk) — for the pulls that need every soul's secrets at
    once (fetch_characters). Same answer as `read`, soul for soul."""
    try:
        from db import deeds
        got = deeds.entries_bulk(conn, cids)
        return {c: [_entry(e) for e in ents][:MAX_SECRETS]
                for c, ents in got.items()}
    except Exception as exc:
        print(f"[secrets] bulk read failed: {exc}")
    return {c: [] for c in (cids or ())}


def write(conn, cid, entries):
    """Replace this soul's OWN sentences about its secrets (deeds.
    write_entries). Deeds done in play are never erased by a rewrite.
    Returns how many were written."""
    from db import deeds
    clean = [e for e in load(entries) if e["text"]][:MAX_SECRETS]
    return deeds.write_entries(conn, cid, clean)


def add_and_write(conn, cid, text, *, kind=None, with_id=None, since=None):
    """Give a soul one more secret and persist it. THE in-play door — the one
    a future 'she saw you leave the solar' mechanic should call."""
    return write(conn, cid,
                 add(read(conn, cid), text, kind=kind, with_id=with_id,
                     since=since))


def add_knower_and_write(conn, holder, kind, knower, *, text_if_missing=None):
    """`knower` has learned `holder`'s secret of this `kind` — PERSISTED.

    `add_knower` is pure and in-memory; this is its graph door (vampires R10:
    a witness to a bite learns the biter's Vampire secret). Read once, find
    the secret by `truth_of`, mark the knower, write once.

    A holder with no entry of that kind gets one first when `text_if_missing`
    is given (a soul turned in play was never dealt a Vampire secret) —
    otherwise nothing is written. Returns the secret's index, or None when
    there was nothing to mark (test with `is None`: index 0 is a real
    answer)."""
    if not holder or not knower or holder == knower:
        return None
    entries = read(conn, holder)
    idx = truth_of(entries, kind)
    if idx is None and text_if_missing:
        entries = add(entries, text_if_missing, kind=kind)
        idx = truth_of(entries, kind)
    if idx is None:
        return None
    entries = add_knower(entries, idx, knower)
    write(conn, holder, entries)
    return idx


# --- Is a claim about this soul TRUE? ----------------------------------------
#
# THE MECHANICAL TEST, IN ONE DOOR. A rumour that can only be judged by reading
# prose cannot be judged at all, and `familiarity.provable("secret")` is the
# proof: it answers "does this soul hold ANY secret?", so a FALSE rumour about
# anyone who holds any secret at all resolved TRUE, and a rumour that could be
# found false was not constructible.
#
# So truth is a COMPARISON of the fields the forge already stores, and never a
# reading of the text:
#
#     kind    what the secret grew out of -- a hidden trait ("Adulterer"), or
#             the domain key a quiet secret was dealt ("coin")
#     with    the other party, when the dice chose one
#
# The rules, and each one is a hole that would otherwise open:
#
#   * A KINDLESS ENTRY NEVER MATCHES. Every world forged before `kind` existed
#     holds bare prose, which `load` normalises to kind=None. Let those match
#     loosely and one legacy secret makes its holder guilty of everything --
#     which is precisely the defect provable() has.
#   * A KINDLESS QUESTION IS NOT A QUESTION: `kind=None` returns None. There is
#     nothing to test, and "no" is a safer answer than "yes".
#   * NO PARTNER NAMED means the partner is not part of the claim ("she is an
#     adulteress") -- kind alone decides.
#   * A NAMED PARTNER MUST MATCH EXACTLY, and an entry naming NO partner does
#     not satisfy one. "She lay with Reynold" is not proven by a secret that
#     says only that she lay with someone; UNPROVEN is the honest verdict, and
#     a false positive here convicts the innocent.
#   * FIRST MATCH WINS, in stored order.
#
# THE INDEX IS AN INDEX INTO `load(...)`, which is what `add_knower` indexes
# too, so the two compose: find the secret, then record who learned it. Safe
# because `dump` drops empty entries, so a list read back from the graph has no
# holes for the two to disagree about.


def kind_key(kind):
    """The comparable form of a `kind` -- case and edge whitespace, nothing
    else. This is not a reading of prose and must never become one."""
    return str(kind or "").strip().casefold()


def truth_of(entries, kind, with_id=None):
    """Index of the secret that makes this claim TRUE, or None. Pure.

    TEST THE RESULT WITH `is None`, NEVER FOR TRUTHINESS. The commonest true
    answer is 0 — the soul's first secret — and `if truth_of(...)` reads that
    as false. A falsy zero has cost this codebase a mechanic before (the
    justice epic), and here it would brand an honest source a liar.

    `since` IS DELIBERATELY NOT TESTED, and a caller must not pass it. The
    stored value is prose ("1064", or a season phrase), and comparing prose is
    the one thing this door exists to avoid. A rumour may CARRY a `since` for
    the telling; it is not part of what makes the rumour true.
    """
    want = kind_key(kind)
    if not want:
        return None
    want_with = str(with_id or "").strip() or None
    for i, e in enumerate(load(entries)):
        if not e["text"] or kind_key(e.get("kind")) != want:
            continue
        if want_with is not None and str(e.get("with") or "") != want_with:
            continue
        return i
    return None


def secret_truth_of(conn, holder, kind, with_id=None):
    """The graph door onto `truth_of` -- THE test a rumour is resolved by.

    Returns the index of the matching secret, or None when the claim is not
    borne out by what this soul actually holds. Test it with `is None`; see
    `truth_of` for why that is not a style preference.

    A CALLER THAT ALREADY HOLDS THE LIST SHOULD CALL `truth_of` INSTEAD. This
    reads the column and then throws the entries away, so an exposure door
    written on top of it would read the same soul twice: once to find the
    secret, once to mark who now knows it. Read once, then work on the list.
    """
    return truth_of(read(conn, holder), kind, with_id)
