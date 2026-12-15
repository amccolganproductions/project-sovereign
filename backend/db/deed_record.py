"""deed_record.py — the RECORD: deeds rendered as compact dated lines (Past as Deeds 4e).

The record is what the model draws on instead of inventing a past: one short line
per deed, oldest first, ~10-15 tokens each —

    1061 · Aldric wed Matilda · Hollin chapel · 40 guests
    1063 · a boar hunt with you · a tusk to the thigh

Lines come from each kind's catalogue `render_line` (deed_kinds_new.py). Placeholders
are ROLE names (filled with the souls INVOLVED_IN that role, named through
deeds.viewer_namer so a stranger stays "a girl" until the name is learned, and "you"
for the reader) plus {year} {place} {what} {how} {n} from the deed and its facts
(`key:value` facts, comma-free: what:/how:/n:/place:). A segment that cannot be
filled is DROPPED, never guessed — a gap in the record must read as silence, not
as an invitation to invent.

Legacy kinds (crimes, statecraft) carry a render_line too (deed_catalog._LEGACY_FIELDS);
deeds.render_known still words them for the Tell paths. A line may offer ALTERNATIVES
joined by " || ": the first that can be filled is told.

WHO IS TOLD (the knowledge law, deeds_api): a SECRET kind is told to its own parties and
to those holding KNOWS_DEED on it, never to anyone else, never to the house (viewer None).
A legacy PRIVATE kind (a crime) is told to knowers and doers only - INVOLVED_IN as the
victim is not knowing. Everything else (public, and the Past-as-Deeds kinds) is told as
before. `lines`/`shared_with_many`/`salient_ids` apply it (`_tellable`); `render` itself
shows a secret only to a viewer who is a party in `inv`, or when told secret_ok=True.

Read-only. Callers own where the lines go in a prompt (cache law: per-pair and
per-turn lists ride the VOLATILE tail).
"""
import re

from db import deeds
from db import deed_catalog
from db import recall

SEP = " · "
_PH = re.compile(r"\{(\w+)\}")
_ROLE_CAP = 2          # names per role before "and N others"


def _year(minute):
    d = deeds.date_of_abs_or_none(minute)
    return str(d.year) if d else ""


def _kept_secret(deed):
    """A deed of a public kind kept secret all the same (fact 'secret': vows
    taken under a secret faith, annals._k_vows) - gated like a secret kind."""
    return "secret" in (deed.get("facts") or [])


def _facts(deed):
    out = {}
    for f in deed.get("facts") or []:
        if ":" in f:
            k, v = f.split(":", 1)
            out.setdefault(k.strip(), v.strip())
    return out


def _names(cids, nm, viewer):
    named = []
    for c in cids:
        named.append("you" if viewer and c == viewer else (nm(c) if nm else c))
    if not named:
        return ""
    if len(named) <= _ROLE_CAP:
        return " and ".join(named)
    head = ", ".join(named[:_ROLE_CAP])
    more = len(named) - _ROLE_CAP
    return f"{head} and {more} other{'s' if more > 1 else ''}"


_PARTY_ROLES = ("actor", "partner", "turner")


def _is_party(spec, inv, viewer):
    if not viewer:
        return False
    own = set(_PARTY_ROLES) | set(getattr(spec, "roles", ()) or ())
    return any(c == viewer and (r or "") in own for c, r in inv or [])


def render(deed, inv, nm=None, viewer=None, secret_ok=False):
    """One record line for `deed` given its [(cid, role)] — "" when the kind has no
    record template or its main clause cannot be filled. A SECRET kind is told only
    when the viewer is a party in `inv` or the caller vouches (secret_ok: the viewer
    holds KNOWS_DEED); viewer None (the house) never gets one."""
    spec = deed_catalog.CATALOG.get(deed.get("kind") or "")
    tmpl = getattr(spec, "render_line", "") if spec else ""
    if not tmpl:
        return ""
    if getattr(spec, "publicity", "") == "secret" or _kept_secret(deed):
        if not viewer or not (secret_ok or _is_party(spec, inv, viewer)):
            return ""    # a secret is never a line of the public record (Argon 10-19)
    for alt in tmpl.split(" || "):
        ln = _render_one(deed, spec, alt, inv, nm, viewer)
        if ln:
            return ln
    if deed.get("rumour") and inv:
        # W6a: a rumour with one ALLEGED_IN role falls back to "someone" when
        # every template alternative needs a second role.
        for alt in tmpl.split(" || "):
            ln = _render_one(deed, spec, alt, inv, nm, viewer,
                             rumour_fallback=True)
            if ln:
                return ln   # the FIRST alternative that renders (W6a audit)
    return ""


def _render_one(deed, spec, tmpl, inv, nm, viewer, rumour_fallback=False):
    roles = tuple(getattr(spec, "roles", ()) or ())
    by_role = {}
    for cid, role in inv or []:
        role = role or ""
        # deeds.record gives the doer the generic 'actor' edge: it is the
        # catalogue's FIRST role (the dead, the mother, the host...), and a
        # second 'partner' the second. Without this every live-minted deed
        # rendered "" (Argon 10-19).
        if role == "actor" and roles and "actor" not in roles:
            role = roles[0]
        elif role == "partner" and len(roles) > 1 and "partner" not in roles:
            role = roles[1]
        by_role.setdefault(role, []).append(cid)
    facts = _facts(deed)
    values = {
        "year": _year(deed.get("minute")),
        "place": facts.get("place", "") or deed.get("_place_name", ""),
        # older live deeds wrote cause:/rite:/why: for the particular
        "what": (facts.get("what") or facts.get("cause") or facts.get("rite")
                 or facts.get("why") or ""),
        "how": facts.get("how", ""),
        "n": facts.get("n", ""),
    }
    out = []
    # R2a: a birth with no mother on record still happened - say so, never "".
    if rumour_fallback:
        if not values["what"]:
            parts = getattr(spec, "particulars", None) or ()
            if parts and len(parts[0]) > 1 and parts[0][1]:
                values["what"] = parts[0][1][0]
        if not values["place"]:
            values["place"] = "here"
    birth_fallback = (deed.get("kind") == "birth"
                      and not by_role.get("mother"))
    for i, seg in enumerate(tmpl.split(SEP)):
        if birth_fallback:
            break
        missing_role = missing_value = False

        def fill(m):
            nonlocal missing_role, missing_value
            key = m.group(1)
            if key in values:
                v = values[key]
                missing_value |= not v
            else:
                # a role nobody holds may still be told by a same-named fact
                # (a tourney's champion: "a stranger knight")
                v = (_names(by_role.get(key, []), nm, viewer)
                     or facts.get(key, ""))
                if not v and rumour_fallback and key not in _MINOR_ROLES:
                    v = "someone"
                missing_role |= not v
            return v
        text = _PH.sub(fill, seg)
        text = re.sub(r"\byou's\b", "your", text)
        # "(what)" with an empty what leaves "()": drop the brackets, keep the clause
        text = re.sub(r"\s*\(\s*\)", "", text).strip()
        if i == 0:                       # the year: undated is not a record
            if missing_value or missing_role or not text:
                return ""
        elif i == 1:                     # the main clause: nobody in it, no line
            if missing_role or not text:
                return ""
        elif missing_role or missing_value:
            continue                     # a trailing particular we do not have
        if text:
            out.append(text)
    if birth_fallback:
        year = values["year"]
        child = _names(by_role.get("child", []), nm, viewer)
        if not year or not child:
            return ""
        parts = [year, f"{child} born"]
        father = _names(by_role.get("father", []), nm, viewer)
        if father:
            parts.append(f"{father} the father")
        if values["place"]:
            parts.append(values["place"])
        return SEP.join(parts)
    return SEP.join(out) if len(out) > 1 else ""


# Roles that are only BEING THERE: a guest does not thereby learn the bride's
# name, but the bride knows her groom.
_MINOR_ROLES = {"guest", "mourner", "companion", "attendee", "officiant", "witness",
                "sufferer"}


def _family_of(conn, viewer):
    # in a daily pass the kin index answers (db/kin.py, db/pass_memo.py); the queries below
    # are the per-call path every live request still takes
    from db import kin as _kin
    return _kin.answer(conn, "deed_record.family_of", viewer, _kin.g_family, _family_of_q)


def _family_of_q(conn, viewer):
    """Blood and marriage: parents, children, spouses and siblings. A soul
    always knows its own family's names — KNOWS_NAME is seeded at first boot,
    AFTER the forge writes every first memory, and for NPCs only along
    HAS_MET; without this a widow's record said 'a noble gentleman' for her
    own husband (live smoke 2026-10-19)."""
    out = set()
    try:
        for (c,) in deeds._rows(
                conn, "MATCH (a:Character {id: $v})-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-"
                      "(k:Character) RETURN DISTINCT k.id", {"v": viewer}):
            out.add(c)
        for (c,) in deeds._rows(
                conn, "MATCH (a:Character {id: $v})<-[:IS_PARENT_OF]-(:Character)"
                      "-[:IS_PARENT_OF]->(s:Character) RETURN DISTINCT s.id", {"v": viewer}):
            out.add(c)
    except Exception:
        pass
    out.discard(viewer)
    return out


def _namer_for(conn, viewer, inv_by_deed):
    """deeds.viewer_namer, widened: the viewer's family, and anyone who shared
    a deed with the viewer in a principal (non-minor) role, are named."""
    nm = deeds.viewer_namer(conn, viewer or None)
    if not viewer:
        return nm
    known = _family_of(conn, viewer)
    for inv in inv_by_deed.values():
        mine = [r for c, r in inv if c == viewer]
        if mine and any(r not in _MINOR_ROLES for r in mine):
            known |= {c for c, r in inv if r not in _MINOR_ROLES}
    known.discard(viewer)
    raw = deeds.viewer_namer(conn, None)
    if hasattr(nm, "prefetch"):
        nm.prefetch([c for v in inv_by_deed.values() for c, _r in v])
    if hasattr(raw, "prefetch"):
        raw.prefetch(list(known))

    def wide(cid):
        return raw(cid) if cid in known else nm(cid)
    wide.knows = lambda cid: cid in known or nm.knows(cid)
    wide.prefetch = getattr(nm, "prefetch", lambda _c: None)
    return wide


def _rows_for(conn, deed_ids):
    ids = sorted({d for d in deed_ids if d})
    if not ids:
        return []
    rows = deeds._rows(conn, f"MATCH (d:Deed) WHERE d.id IN $ids RETURN {deeds._DEED_COLS}",
                       {"ids": ids})
    out = [deeds._as_deed(r) for r in rows]
    # {place}: a deed with no place: fact is told by its place node's name
    # (room, else fort, else county) — one batched read.
    want = {d["id"]: (d.get("place_id") or d.get("fort_id") or d.get("county_id") or "")
            for d in out}
    locs = sorted({v for v in want.values() if v})
    if locs:
        try:
            names = {r[0]: r[1] for r in deeds._rows(
                conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.name",
                {"ids": locs})}
        except Exception:
            names = {}
        for d in out:
            nmx = names.get(want[d["id"]]) or ""
            if nmx and "," not in nmx:
                d["_place_name"] = nmx
    return out


def _tellable(conn, viewer, ds):
    """The ids of `ds` that `viewer` may be shown (see the module docstring).
    Only the gated kinds cost a query: a secret kind, or a legacy kind that is not
    public. viewer None = the house: public only."""
    gated = {}
    ok = set()
    for d in ds:
        sp = deed_catalog.CATALOG.get(d.get("kind") or "")
        if sp is None:
            continue
        if sp.publicity == "secret" or _kept_secret(d) or (
                d["kind"] in deed_catalog.LEGACY_KINDS and sp.publicity != "public"):
            gated[d["id"]] = sp
        else:
            ok.add(d["id"])
    if not gated:
        return ok
    if not viewer:
        # The house knows only what is public: a private crime is shown to those
        # who know of it, never to nobody-in-particular (orchestrator, 2026-10-20).
        return ok
    ids = sorted(gated)
    try:
        mine = {}
        for did, role in deeds._rows(
                conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                      "WHERE d.id IN $ids RETURN d.id, r.role", {"c": viewer, "ids": ids}):
            mine.setdefault(did, set()).add(role or "")
        knows = {r[0] for r in deeds._rows(
            conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) "
                  "WHERE d.id IN $ids RETURN d.id", {"c": viewer, "ids": ids})}
    except Exception:
        return ok
    for did, sp in gated.items():
        own = set(_PARTY_ROLES) | set(sp.roles or ())
        if did in knows or (mine.get(did, set()) & own):
            ok.add(did)
    return ok


def lines(conn, viewer, deed_ids, *, limit=None, as_you=True, milestones_only=False):
    """Record lines for these deeds as `viewer` may tell them, oldest first.
    `viewer` decides which names are known (deeds.viewer_namer; None = the
    house's own record, every true name). as_you=False keeps the viewer in the
    third person (a prompt that names its remembrer)."""
    ds = [d for d in _rows_for(conn, deed_ids)
          if deed_catalog.CATALOG.get(d.get("kind") or "")
          and deed_catalog.CATALOG[d["kind"]].render_line]
    if milestones_only:
        ds = [d for d in ds if d["kind"] not in deed_catalog.LEGACY_KINDS
              or deed_catalog.CATALOG[d["kind"]].publicity == "public"]
    if ds:
        okset = _tellable(conn, viewer, ds)
        ds = [d for d in ds if d["id"] in okset]
    if not ds:
        return []
    inv = deeds.cast_bulk(conn, [d["id"] for d in ds])
    nm = _namer_for(conn, viewer, inv)
    if limit and len(ds) > limit:
        # THE MOST MEMORABLE, NOT THE NEWEST: a cap used to keep the last N,
        # and a couple's shared record lost its own wedding to five christenings.
        ds = sorted(ds, key=lambda d: (-_salience(d), -int(d.get("minute") or 0),
                                       d["id"]))[:limit]
    ds.sort(key=lambda d: (int(d.get("minute") or 0), d["id"]))
    out = []
    for d in ds:
        ln = render(d, inv.get(d["id"], []), nm, viewer if as_you else None,
                    secret_ok=bool(viewer))
        if ln:
            out.append(ln)
    return out


def _salience(d):
    sp = deed_catalog.CATALOG.get(d.get("kind") or "")
    return int(getattr(sp, "salience", 0) or 0)


def _party_deeds(conn, cid):
    return {r[0]: (r[1] or "") for r in deeds._rows(
        conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
              "RETURN d.id, r.role", {"c": cid})}


def pair_ids(conn, a, b):
    """Deeds BOTH souls were party to (any role: groom and guest, hunter and
    companion, mourner and mourned)."""
    pa, pb = _party_deeds(conn, a), _party_deeds(conn, b)
    return sorted(set(pa) & set(pb))


def shared_with_many(conn, speaker, others, limit_each=4, origins=None):
    """{other_id: [record lines]} — what `speaker` and each of `others` were
    both part of, as the speaker tells it, the most memorable `limit_each`
    per person. A FIXED handful of queries however full the room (the
    dialogue prompt calls this for every present soul on every turn).
    `origins` limits it to deeds of those origins — the dialogue prompt asks
    for the pre-play record only, so its CACHED half stays byte-stable."""
    others = sorted({o for o in others if o and o != speaker})
    if not others:
        return {}
    mine = _party_deeds(conn, speaker)
    if not mine:
        return {}
    pairs = deeds._rows(
        conn, "MATCH (c:Character)-[:INVOLVED_IN]->(d:Deed) "
              "WHERE c.id IN $o AND d.id IN $mine RETURN DISTINCT c.id, d.id",
        {"o": others, "mine": sorted(mine)})
    by_other = {}
    for oid, did in pairs:
        by_other.setdefault(oid, set()).add(did)
    if not by_other:
        return {}
    ds = {d["id"]: d for d in _rows_for(conn, {x for v in by_other.values() for x in v})
          if deed_catalog.CATALOG.get(d.get("kind") or "")
          and deed_catalog.CATALOG[d["kind"]].render_line
          and (origins is None or (d.get("origin") or "") in origins)}
    if ds:
        okset = _tellable(conn, speaker, list(ds.values()))
        ds = {k: v for k, v in ds.items() if k in okset}
    if not ds:
        return {}
    inv = deeds.cast_bulk(conn, list(ds))
    nm = _namer_for(conn, speaker, inv)
    out = {}
    for oid, dids in by_other.items():
        rows = [ds[x] for x in dids if x in ds]
        # the most memorable `limit_each`, then told oldest first
        rows = sorted(rows, key=lambda d: (-_salience(d), -int(d.get("minute") or 0),
                                           d["id"]))[:limit_each]
        rows.sort(key=lambda d: (int(d.get("minute") or 0), d["id"]))
        lines_ = [ln for ln in (render(d, inv.get(d["id"], []), nm, speaker,
                                       secret_ok=True) for d in rows) if ln]
        if lines_:
            out[oid] = lines_
    return out


def pair_record(conn, a, b, viewer=None, limit=12, as_you=True):
    """The record two souls share, as `viewer` (default a) tells it."""
    return lines(conn, viewer or a, pair_ids(conn, a, b), limit=limit,
                 as_you=as_you)


def salient_ids(conn, cid, n, today_minute=None, viewer=None):
    """The `n` deeds most worth remembering for `cid`: catalogue salience weighted
    by the soul's role (a guest remembers a wedding less than the bride), faded by
    recall's LOGARITHMIC age so a wedding still stands thirty years on."""
    parts = _party_deeds(conn, cid)
    if not parts:
        return []
    ds = _rows_for(conn, list(parts))
    # the soul's own record, as `viewer` (default the soul) may be told it: its
    # secret affair is its own, another's is not (the knowledge law)
    okset = _tellable(conn, viewer or cid, ds)
    ds = [d for d in ds if d["id"] in okset]
    try:
        from db.deed_kinds_new import ROLE_WEIGHT
    except Exception:
        ROLE_WEIGHT = {}
    scored = []
    for d in ds:
        spec = deed_catalog.CATALOG.get(d.get("kind") or "")
        if not spec or not spec.render_line or not spec.salience:
            continue
        w = ROLE_WEIGHT.get(parts.get(d["id"], ""), 1.0)
        days = 0
        if today_minute:
            days = max(0, (int(today_minute) - int(d.get("minute") or 0)) // 1440)
        s = spec.salience * w
        scored.append((s if s >= recall.CORE_IMPORTANCE else s * recall.age_factor(days),
                       int(d.get("minute") or 0), d["id"]))
    scored.sort(key=lambda t: (-t[0], -t[1], t[2]))
    return [t[2] for t in scored[:n]]


def life_record(conn, cid, viewer=None, n=10, today_minute=None, as_you=True):
    """A soul's own record: its most salient deeds, told oldest first."""
    return lines(conn, viewer or cid,
                 salient_ids(conn, cid, n, today_minute, viewer=viewer or cid),
                 as_you=as_you)
