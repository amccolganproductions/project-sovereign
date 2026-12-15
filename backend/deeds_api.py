"""
deeds_api.py - the DEEDS WINDOW's data (bug inbox 2026-10-20).

Pure functions over a Kuzu connection; the two routes (`GET /api/deeds`,
`GET /api/deed/{id}`) live in justice_api.py so they ride its registration and
its world-swap reconfigure. Plan: ~/.claude/plans/deeds-window.md (v2 R1-R5).

THE KNOWLEDGE LAW (R1). A deed is the lord's only if
  * he holds a KNOWS_DEED edge to it, or
  * he is INVOLVED_IN it as actor / partner / turner (deeds.record pairs
    those with a 'did' KNOWS edge; world-gen's secrets write INVOLVED_IN
    only), or
  * it is a NON-SECRET catalogue milestone (a kind with a render_line) he is
    INVOLVED_IN in any role - the dossier's old "From the record" rule.
INVOLVED_IN as victim / subject / beneficiary / heir alone is NOT knowing: a
crime done to him that nobody told him of stays unknown to him.

ONE RENDERABLE SET (R2). `_build` is the single door: total, deeds_known and
the endpoint all count what it returns. A deed that cannot be worded (no
record template, no wrong-kind sentence, no stored text) is dropped.

COST (R5). Everything is batched: the lord's known set is two queries, the
render context one handful, place names one query, names one prefetch. Never
deed_record.lines in a loop.
"""
from db import deed_catalog
from db import deed_record
from db import deeds
from db import justice_model

GROUPS = (("wrongs", "Wrongs and grievances"),
          ("life", "Your own life"),
          ("realm", "The household and realm"))
GROUP_LABEL = dict(GROUPS)

DOER_ROLES = ("actor", "partner", "turner")

# The wrongs, DERIVED from the law (deeds book P1.3): every kind whose crime
# the doom book names (deed_catalog's crime_key is a justice_model.CRIMES key -
# the book is keyed by crime_key, never by Deed.kind), plus the wrongs no court
# names (a liaison, a tenderness, a secret kept, a duel, an unlawful act done
# by an officer). The hand list this replaced (theft ... pledged) is wholly
# inside the derivation or this tail. A kind in the set groups under "wrongs";
# _render words it from deeds.render_known and falls back to deed_record.render
# where that has no sentence for it.
_NON_CRIME_WRONGS = deeds.NON_CRIME_WRONGS      # one list (deeds.py), also the arrival rule's
WRONG_KINDS = frozenset(
    {k for k, sp in deed_catalog.CATALOG.items()
     if sp.crime_key in justice_model.CRIMES}) | _NON_CRIME_WRONGS


def is_mundane_gathering(deed, via=""):
    """True for low-salience worldgen Annals gatherings (fairs, routine feasts, hunts:
    salience <= 3, public, not a wrong/secret/rumour). Kept for prompts & dossiers;
    excluded from Matters of This Talk by default and toggleable in DeedsPanel."""
    if not isinstance(deed, dict) or deed.get("rumour"):
        return False
    kind = deed.get("kind") or ""
    if kind in WRONG_KINDS:
        return False
    origin = (deed.get("origin") or "").lower()
    if origin not in ("annals", "worldgen") and (via or "") != "worldgen":
        return False
    spec = deed_catalog.CATALOG.get(kind)
    return bool(spec and getattr(spec, "family", "") == "gathering"
                and getattr(spec, "publicity", "") == "public"
                and int(getattr(spec, "salience", 5) or 0) <= 3)

_KIND_LABELS = {
    "work_built": "A building finished",
    "theft": "Theft", "embezzlement": "Embezzlement",
    "cheating": "Cheating at dice", "debt_default": "A debt unpaid",
    "perjury": "A false oath", "bribery": "Bribery",
    "murder": "Murder", "poison": "Poisoning", "bite": "A bite",
    "assault": "Assault", "duel_slaying": "A duel to the death",
    "lawful_kill": "A lawful killing",
    "intimacy": "A liaison", "tenderness": "A tenderness",
    "self_pleasure": "A private act", "complicity": "A secret kept",
    "trespass": "Trespass", "housebreak": "Housebreaking",
    "concealment": "A secret kept hidden", "slander": "Slander",
    "affair_ended": "An affair ended", "brawl": "A brawl",
    "plot_begun": "Secret plot", "conspired": "Conspiracy",
    "pledged": "Pledged to a plot", "informed": "Plot informed",
    "declared_war": "War declared", "gift": "A gift",
    "escape_attempt": "An escape attempted",
    "officer_dismissed": "An officer dismissed",
    "prisoner_released": "A prisoner released",
    "prisoner_ransomed": "A prisoner ransomed",
    "prisoner_executed": "A prisoner executed",
    "prisoner_sacrificed": "A prisoner sacrificed",
    "prisoner_concubine": "A prisoner taken to bed",
    "prisoner_converted": "A prisoner converted",
    "prisoner_tortured": "A prisoner tortured",
    "prisoner_price": "A prisoner's price set",
    "prisoner_banished": "A prisoner banished",
    "prisoner_recruited": "A prisoner recruited",
    "birth": "A birth", "stillbirth": "A stillbirth",
    "miscarriage": "A child lost unborn", "death_natural": "A death",
    "death_childbirth": "A death in childbed", "death_war": "Fell in battle",
    "illness_survived": "An illness survived",
    "betrothal": "A betrothal", "wedding": "A wedding",
    "betrothal_broken": "A match broken", "widowed": "Widowed",
    "appeal": "An appeal against a match",
    "funeral": "A funeral", "naming": "A naming", "knighting": "A knighting",
    "vows": "Holy vows", "oath_of_fealty": "An oath of fealty",
    "investiture": "A seat taken", "feast": "A feast", "feast_modest": "A modest feast", "feast_grand": "A great feast", "feast_lavish": "A lavish feast", "feast_in_dearth": "A feast in a hungry season", "hunt": "A hunt",
    "tournament": "A tourney", "fair": "A fair", "pilgrimage": "A pilgrimage",
    "calamity": "A calamity",
}

_ROLE_LABELS = {
    "actor": "Did it", "partner": "With", "turner": "Turned it",
    "victim": "Wronged", "subject": "Spoken of", "beneficiary": "Gained by it",
    "heir": "Heir", "child": "Child",
}

_VIA_WORDS = {
    "did": "You did it",
    "saw": "You saw it",
    "saw_unknown": "You saw it, but not who did it",
    "told": "You were told of it",
    "told_unknown": "You were told of it, but not who did it",
    "pieced_unknown": "You pieced it together, but not who did it",
    "said": "You were told of it",
    "scene": "You were told of it",
    "present": "You were there",
    "letter": "A letter told you of it",
    "moot": "It was read out at the moot",
    "confessed": "It was confessed to you",
    "evidence": "You found signs of it",
    "pieced": "You pieced it together",
    "worldgen": "You have always known of it",
    "opening": "You have always known of it",
    "claimed": "You were told of it",
    "reckoning": "You were told of it",
    "rumor": "You heard it spoken of",
    "heard": "You heard it spoken of",
}

_BARE_FACTS = {
    "married_other": "One of them is wed to another",
    "kin": "They are kin",
    "unwed": "They are not wed",
    "minor": "A child was involved",
}
# a deed's internal fact tokens (testimony / case board bookkeeping) are never shown to a reader
_INTERNAL_FACTS = frozenset(("topic", "card", "claim", "at", "who", "doer", "source", "descriptor",
                             "record", "story", "for", "lord"))
_MINOR_ROLES = ("guest", "mourner", "companion", "attendee", "witness")
_PARTY_CAP = 30

# HOW THEY TOOK IT (deed reactions P6): deeds.STANCE_WORDS in the third
# person - the sheet writes "<name> <words>." Fixed narration of a stance the
# soul made known to the lord, never their voice.
STANCE_THIRD = {
    "glad": "is glad of it",
    "dutiful": "accepts it as a duty",
    "neutral": "takes no side in it",
    "reluctant": "goes along with it reluctantly",
    "unwilling": "is set against it",
    "aggrieved": "holds it a wrong done to them",
    "approving": "approves of it",
    "against": "thinks ill of it",
    "grieving": "grieves over it",
}
REACTIONS_MAX = 12


class NotFound(Exception):
    """The lord does not know this deed (or there is no such soul/deed)."""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _cap(text):
    text = (text or "").strip()
    return text[:1].upper() + text[1:]


def kind_label(kind):
    kind = kind or ""
    return _KIND_LABELS.get(kind) or _cap(kind.replace("_", " ")) or "A deed"


def _is_milestone(kind):
    spec = deed_catalog.CATALOG.get(kind or "")
    # a legacy crime's INVOLVED_IN (as its victim) is not knowing: only the
    # by-nature-public legacy kinds are milestones (deed_catalog._LEGACY_FIELDS)
    return bool(spec and spec.render_line and spec.publicity != "secret"
                and (kind not in deed_catalog.LEGACY_KINDS
                     or spec.publicity == "public"))


def viewer_namer(conn, pid):
    """deeds.viewer_namer plus the lord's own FAMILY (blood and marriage -
    a soul always knows its kin) - and nothing wider (R4: deed_record's
    co-participant widening would name an unmet tourney champion)."""
    base = deeds.viewer_namer(conn, pid)
    fam = deed_record._family_of(conn, pid)
    raw = deeds.viewer_namer(conn, None)

    def nm(cid):
        return raw(cid) if cid in fam else base(cid)
    nm.knows = lambda cid: cid in fam or base.knows(cid)

    def prefetch(cids):
        base.prefetch(cids)
        raw.prefetch([c for c in cids if c in fam])
    nm.prefetch = prefetch
    nm.family = fam
    return nm


def _places(conn, deed_list):
    """{deed_id: (location id, name)} - the deed's room, else fort, else
    county, in ONE query. A name with a comma is left out (record law)."""
    want = {d["id"]: (d.get("place_id") or d.get("fort_id")
                      or d.get("county_id") or "") for d in deed_list}
    locs = sorted({v for v in want.values() if v})
    names = {}
    if locs:
        try:
            names = {r[0]: r[1] for r in deeds._rows(
                conn, "MATCH (l:LocationNode) WHERE l.id IN $ids "
                      "RETURN l.id, l.name", {"ids": locs})}
        except Exception:
            names = {}
    out = {}
    for did, lid in want.items():
        nmx = names.get(lid) or ""
        out[did] = (lid, nmx) if (lid and nmx) else None
    return out


def _own_text_bulk(conn, pid, ids):
    """{deed_id: the lord's own first-person words} - INVOLVED_IN.text, in one
    query (world-gen's secrets and Annals entries carry them)."""
    out = {}
    if not ids:
        return out
    for did, text in deeds._rows(
            conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                  "WHERE d.id IN $ids AND r.text <> '' "
                  "RETURN d.id, r.text ORDER BY d.id, r.seq, r.role",
            {"c": pid, "ids": sorted(ids)}):
        t = (text or "").strip()
        if t and did not in out:
            out[did] = t
    return out


# ---------------------------------------------------------------------------
# the lord's known set (R1) and its rendering (R2, R4, R5)
# ---------------------------------------------------------------------------

def _entries(conn, pid, only=None):
    """{deed_id: entry} for every deed the lord KNOWS (R1). Entry: deed, via,
    pressed, learned, roles (his INVOLVED_IN roles), edge (a KNOWS_DEED
    edge). `only` limits to those ids (the per-deed route)."""
    ents = {}
    if only is None:
        known = deeds.known_by(conn, pid, limit=None, include_disbelieved=True)
        mine = deeds.deeds_of(conn, pid, limit=None)
    else:
        ids = sorted(only)
        known, mine = [], []
        for row in deeds._rows(
                conn, f"MATCH (c:Character {{id: $c}})-[r:KNOWS_DEED]->"
                      f"(d:Deed) WHERE d.id IN $ids "
                      f"RETURN {deeds._DEED_COLS}, r.via, r.pressed, r.minute",
                {"c": pid, "ids": ids}):
            d = deeds._as_deed(row[:-3])
            d["via"], d["pressed"], d["learned"] = (
                row[-3] or "", bool(row[-2]), int(row[-1] or 0))
            known.append(d)
        for row in deeds._rows(
                conn, f"MATCH (c:Character {{id: $c}})-[r:INVOLVED_IN]->"
                      f"(d:Deed) WHERE d.id IN $ids "
                      f"RETURN {deeds._DEED_COLS}, r.role", {"c": pid, "ids": ids}):
            d = deeds._as_deed(row[:-1])
            d["role"] = row[-1] or ""
            mine.append(d)
    for d in known:
        ents[d["id"]] = {"deed": d, "via": d.get("via") or "",
                         "pressed": bool(d.get("pressed")),
                         "learned": int(d.get("learned") or 0),
                         "roles": set(), "edge": True}
    for d in mine:
        e = ents.setdefault(d["id"], {"deed": d, "via": "", "pressed": False,
                                      "learned": 0, "roles": set(),
                                      "edge": False})
        if d.get("role"):
            e["roles"].add(d["role"])
    out = {}
    for did, e in ents.items():
        # PATERNITY: a Secret Child deed is minted at CONCEPTION with no
        # knowers; the sire is cast in it long before (or without ever) being
        # told. Being IN it is not knowing it - only an edge lists it.
        if not e["edge"] and (e["deed"].get("ref_id") or "") == "Secret Child":
            continue
        # The Word W7c: a milestone he is only a PARTY to (the victim of a
        # war declared on him, the jilted of a broken match, the captive of a
        # ransom paid...) waits for a letter or a teller like any other deed;
        # those he was there for are taught 'did' at mint and have an edge.
        # The world-gen past - the life he lived before play - stays on the
        # record without one.
        if (e["edge"] or e["roles"] & set(DOER_ROLES)
                or (e["roles"] and _is_milestone(e["deed"].get("kind"))
                    and e["deed"].get("origin") == "worldgen")):
            out[did] = e
    return out


def _fold(ents):
    """R3: an occurrence whose parent (the affair) is also known is not a row
    of its own. Returns (kept ents, {occurrence id: parent id})."""
    folded = {did: e["deed"]["part_of"] for did, e in ents.items()
              if e["deed"].get("part_of") and e["deed"]["part_of"] in ents}
    return {d: e for d, e in ents.items() if d not in folded}, folded


def _strip_lead(text):
    for lead in ("You know that ", "You were told that ", "You saw ",
                 "A letter told you that ", "You heard it confessed that ",
                 "You found signs that ", "It was read out at the moot that ",
                 "You have pieced together that "):
        if text.startswith(lead):
            return _cap(text[len(lead):])
    return text


# ---------------------------------------------------------------------------
# what the lord may know of the law's hand on a deed (deeds book P1)
# ---------------------------------------------------------------------------

# The book draws a deed's kind mark, and the bars under a name, in eight families:
# blood | coin | bed | word | crown | grace | life | realm (game/src/ui/deedRow.ts, the dr-f-*
# rules in folio.css). deed_catalog has its own, finer families; ONE table maps them, so the
# client never guesses (Carbon's review 11-26: every mark drew grey on real data).
_BOOK_FAMILY = {
    "violence": "blood", "theft": "coin", "trespass": "coin",
    "intimacy": "bed", "lust": "bed",
    "tongue": "word", "witness": "word", "concealment": "word",
    "statecraft": "crown", "favour": "grace", "service": "grace",
}


def _book_family(kind, group):
    """A wrong takes its catalog family's colour (a wrong with no mapped family is a 'word': a
    thing said or kept). A good turn is 'grace'. Everything else is the group it is filed
    under: his own 'life', or the 'realm'."""
    fam = _BOOK_FAMILY.get(getattr(deed_catalog.CATALOG.get(kind), "family", "") or "", "")
    if group == "wrongs":
        return fam or "word"
    if fam == "grace":
        return "grace"
    return "life" if group == "life" else "realm"


def _beliefs(conn, pid, ents):
    """{deed_id: belief} as _word_holding words it: a deed with no KNOWS_DEED
    edge (his own, a milestone) is 'certain'; else his edge's belief. One
    query."""
    out = {did: "certain" for did in ents}
    ids = sorted(did for did, e in ents.items() if e.get("edge"))
    if not ids or not deeds.has_word_cols(conn):
        return out
    try:
        for did, via, bel in deeds._rows(
                conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
                      "WHERE d.id IN $ids RETURN d.id, coalesce(r.via, ''), "
                      "coalesce(r.belief, '')", {"c": pid, "ids": ids}):
            out[did] = deeds.belief_of(via or "", bel or "")
    except Exception as exc:
        print(f"[deeds] beliefs skipped: {exc}")
    return out


def _markable(via):
    return bool(via) and via not in deeds._CERTAIN_VIAS and via != "saw_unknown"


def _lord_missions(conn, pid):
    """The lord's OWN look_into / inquire orders (never another soul's): his
    spymaster's work is work he ordered. [] when the state will not read."""
    try:
        from db import officer_missions as om
        state = om._fe()._load_state(conn)
        return [m for m in om._missions(state)
                if m.get("owner_pid") == pid
                and m.get("kind") in ("look_into", "inquire")]
    except Exception as exc:
        print(f"[deeds] missions skipped: {exc}")
        return []


def _looking(missions, deed_id):
    """0 | 1 (his spymaster is looking into this deed now) | 2 (he did, and is
    done) from the lord's own look_into orders."""
    from db import officer_missions as om
    got = 0
    for m in missions:
        if m.get("kind") != "look_into" or m.get("deed_id") != deed_id:
            continue
        if m.get("state") in om.ACTIVE:
            return 1
        if m.get("state") == "done":
            got = 2
    return got


def _officer_on(missions, namer, deed_id, case_id):
    """(officer name, due day) of the lord's running order on this deed or its
    known case, else ("", 0). The man is the lord's own councillor."""
    from db import officer_missions as om
    for m in missions:
        if m.get("state") not in om.ACTIVE:
            continue
        if (m.get("kind") == "look_into" and m.get("deed_id") == deed_id) or (
                m.get("kind") == "inquire" and case_id
                and m.get("case_id") == case_id):
            off = m.get("officer_cid") or ""
            name = (_cap(namer(off) or "") if off and namer.knows(off) else "")
            return name or "An officer", int(m.get("due_day") or 0)
    return "", 0


def _render(conn, pid, ents, namer=None):
    """Render entries in O(1) queries. Returns {deed_id: item}; a deed with no
    wording is absent (R2c). item: row (the DeedRow), group, e, inv, own,
    names ({cid: shown name})."""
    import justice_api
    if not ents:
        return {}
    if justice_api._conn is None:
        justice_api.configure(conn)
    now = justice_api._now_abs()
    today = justice_api._today_ord()
    next_moot = justice_api._next_moot_day(today, now)
    deed_list = [e["deed"] for e in ents.values()]
    ctx = deeds.render_ctx(conn, deed_list)
    inv_all = ctx["inv"]
    namer = namer or viewer_namer(conn, pid)
    cids = {c for v in inv_all.values() for c, _r in v}
    cids |= {d["victim_id"] for d in deed_list if d.get("victim_id")}
    namer.prefetch(sorted(cids))
    names = {c: (namer(c) or "someone") for c in cids}
    places = _places(conn, deed_list)
    own_ids = [d for d, e in ents.items() if e["roles"] & set(DOER_ROLES)
               and e["deed"].get("kind") in WRONG_KINDS]
    own_text = _own_text_bulk(conn, pid, own_ids)
    beliefs = _beliefs(conn, pid, ents)
    lazy = {}                # spots / missions, read once and only if a row needs them
    from db import matter_post
    obook = matter_post.order_book(conn, pid, namer, today)     # one read of the orders for the whole window

    items = {}
    for did, e in ents.items():
        d = e["deed"]
        kind = d.get("kind") or ""
        roles = e["roles"]
        inv = inv_all.get(did, [])
        if kind == "pledged":
            # RING COMPARTMENTALISATION: a supporter's pledge records the
            # ringleader as its 'partner' only to quiet onlookers; the sheet
            # names the supporter alone (the leader himself still sees his).
            inv = [(c, r) for c, r in inv if r != "partner" or c == pid]
        own = bool(roles & set(DOER_ROLES))
        group = ("wrongs" if kind in WRONG_KINDS
                 else ("life" if roles else "realm"))
        place = places.get(did)
        if place and "," not in place[1]:
            d["_place_name"] = place[1]
        text, year_txt, own_words = "", "", None
        if group == "wrongs":
            if own:
                text = own_text.get(did, "")
                if not text:
                    try:
                        text = justice_api._clean_sentence(
                            deeds.render_secret(conn, pid, d, inv, names))
                    except Exception:
                        text = ""
                # his own words are only ever his own: INVOLVED_IN text or
                # the secret's first-person wording, never the third-person
                # fallback below
                own_words = text or None
                if not text:
                    # the lord's own deed never names him in the third person
                    text = _strip_lead(justice_api._clean_sentence(
                        deeds.render_known(
                            conn, pid, d, "told", now,
                            {**names, pid: "you"}, when=False, namer=namer,
                            ctx=ctx, pressed=e["pressed"])))
            else:
                text = justice_api._clean_sentence(deeds.render_known(
                    conn, pid, d, e["via"] or "told", now, names, when=False,
                    namer=namer, ctx=ctx, pressed=e["pressed"]))
        else:
            line = deed_record.render(d, inv, namer, pid)
            if line:
                head, _s, rest = line.partition(deed_record.SEP)
                year_txt, text = head, rest
        if not text and group == "wrongs":
            # a kind the law now names as a wrong that render_known has no
            # sentence for still reads from its record template (P1.3)
            line = deed_record.render(d, inv, namer, pid)
            if line:
                head, _s, rest = line.partition(deed_record.SEP)
                year_txt, text = head, rest
        if not text:
            text = (d.get("text") or "").strip()      # R2b stored wording
        if not text:
            continue                                  # R2c unrenderable
        text = _cap(text)
        own_first = bool(own_words)       # `text` is his own first-person wording
        if own_words and _cap(own_words) == text:
            own_words = None                  # the sheet already says it
        dt = deeds.date_of_abs_or_none(d.get("minute"))
        if (d.get("origin") == "worldgen" and kind == "concealment"
                and not d.get("since_year")):
            # world-gen gave it a stand-in day in 1065: only its own words
            # know the year (matches _date_label showing no date)
            year = deeds._year_from_text(text) or None
        else:
            year = int(d.get("since_year") or 0) or (dt.year if dt else None)
        if year is None and year_txt.isdigit():
            year = int(year_txt)
        hide = (e["via"] in ("saw_unknown", "told_unknown", "pieced_unknown") and not e["pressed"])
        shown = []
        for c, _r in inv:
            if c == pid or not namer.knows(c):
                continue                     # a stranger's descriptor is no name
            if hide and _r == "actor":
                continue
            if not _party_shown(c, _r, pid, own, hide, group, e):
                continue                     # a hidden role is no name in search either
            n = names.get(c) or ""
            if n and n != "someone" and n not in shown:
                shown.append(n)
        extra = {}
        row = justice_api._deed_row(conn, d, text, next_moot, today, extra, ctx)
        if kind == "concealment":
            c_sev = deed_catalog.concealment_severity(
                d.get("ref_id") or own_text.get(did) or text or d.get("text"))
            if c_sev > int(row.get("severity") or 0):
                row["severity"] = c_sev
        # KNOWLEDGE GATE (P1.1): the case the row carries is the one the lord
        # KNOWS (cases_api's /known rule; a settled or moot one he was told
        # of), never the raw CaseNode _deed_row read for the old status keys.
        kcase, hidden = None, False
        raw_case = (ctx.get("case_obj") or {}).get(did)
        if raw_case:
            if "spots" not in lazy:
                try:
                    pl, co = justice_api._player_counties(pid, conn)
                except Exception:
                    pl, co = [], []
                lazy["spots"] = set(pl) | set(co)
            kcase, hidden = justice_api.case_view(
                conn, pid, raw_case, lazy["spots"], namer)
        if raw_case and kcase is None:
            # the old keys too (review 11-26): the row is searched by status_label, so a case he
            # does not know must not word it. A grievance / lapsed case reads "Unpressed" either way.
            _d2 = dict(d)
            if hidden:
                _d2["punishment"], _d2["absolved"] = "", False
            row["status"], row["status_label"] = justice_api._deed_status(
                _d2, None, next_moot, today)
        looking = 0
        if kcase is None and e["edge"]:
            if "missions" not in lazy:
                lazy["missions"] = _lord_missions(conn, pid)
            looking = _looking(lazy["missions"], did)
        # P1-C: the row's HEAD - the bare line with no how-I-know lead ("Godwin
        # took coin from Edith's purse"), the lord's own deed as "You ..."
        # (never his first-person words: those stay on the sheet). Same fog as
        # `text`: it is the same sentence, stripped.
        head = _strip_lead(text)
        if own and group == "wrongs" and own_first:
            try:
                head = _strip_lead(_cap(justice_api._clean_sentence(
                    deeds.render_known(
                        conn, pid, d, "told", now, {**names, pid: "you"},
                        when=False, namer=namer, ctx=ctx,
                        pressed=e["pressed"])))) or head
            except Exception as exc:
                print(f"[deeds] head of {did} kept its own words: {exc}")
        kcid = kcase["id"] if kcase else ""
        rids, ofls = matter_post.lists_for_deed(obook, did, kcid)
        rid = rids[0] if rids else None
        ofl = None if rid else (ofls[0] if ofls else None)
        items[did] = {
            "row": {"id": did, "kind": kind, "kind_label": kind_label(kind),
                    "year": year, "date": row["date"],
                    "place": place[1] if place else None, "text": text,
                    "status": row["status"],
                    "status_label": row["status_label"],
                    "names": shown[:6],
                    "head": head,
                    "family": _book_family(kind, group),
                    # may he mark it Believe / Disbelieve? Not what he knows at first hand,
                    # nor a deed he saw without its doer (POST /api/deeds/belief's own rule)
                    "can_mark": bool(e["edge"]) and _markable(e["via"] or ""),
                    "tier": _tier(d, int(row["severity"] or 0)),
                    "case_id": kcid,
                    "case_state": kcase["state"] if kcase else "",
                    "severity": row["severity"],
                    "belief": beliefs.get(did, "certain"),
                    "learned_min": int(e["learned"] or 0),
                    "via": e["via"] or "",
                    "mundane_gathering": is_mundane_gathering(d, e["via"] or ""),
                    "riding": rid,
                    "order_failed": ofl,
                    "ridings": rids,            # EVERY order on the road about it: [{kind, to_name}]
                    "orders_failed": ofls,      # every one that did not land: [{kind, to_name, reason}]
                    "standing": justice_api.standing(
                        d, kcase, pid=pid, hidden=hidden, looking=looking,
                        next_moot=next_moot, today=today)},
            "minute": int(d.get("minute") or 0),
            "group": group, "e": e, "inv": inv, "own_words": own_words,
            "names": names, "place": place, "today": today, "case": kcase,
        }
    return items


def _build(conn, pid, about=None, judged_only=False):
    """The single renderable-set door. Returns (items-by-group, yours_seen
    items, namer). Group lists are sorted newest first. With `about`, only
    that soul's candidate deeds (and their affair parents) are loaded - the
    dossier asks this on every open. judged_only: only the judgements `about`
    stands doomed in (the lord's own record: his own deeds are not rendered)."""
    only = None
    inv_ids = set()
    alleged_ids = set()
    saw_ids = set()
    if about:
        cand = {}
        for did, part, dkind, drole in deeds._rows(
                conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                      "RETURN DISTINCT d.id, d.part_of, d.kind, r.role",
                {"c": about}):
            if judged_only and not (dkind == "judgement" and drole == "victim"):
                continue
            if dkind == "pledged" and drole == "partner" and about != pid:
                continue          # ring compartmentalisation: the leader is
                                  # no one's dossier entry through a pledge
            inv_ids.add(did)
            cand[did] = part or ""
        if not judged_only and deeds.has_word_cols(conn) and deeds.has_alleged_in(conn):
            for did, part in deeds._rows(
                    conn, "MATCH (p:Character {id: $p})-[:KNOWS_DEED]->"
                          "(d:Deed)<-[:ALLEGED_IN]-(c:Character {id: $c}) "
                          "RETURN DISTINCT d.id, d.part_of",
                    {"p": pid, "c": about}):
                inv_ids.add(did)
                alleged_ids.add(did)
                cand[did] = part or ""
        if about != pid and not judged_only:
            for did, part in deeds._rows(
                    conn, "MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->"
                          "(d:Deed)<-[r:INVOLVED_IN]-(p:Character {id: $p}) "
                          "WHERE r.role IN $roles AND k.via = 'saw' "
                          "RETURN DISTINCT d.id, d.part_of ORDER BY d.id",
                    {"c": about, "p": pid, "roles": list(DOER_ROLES)}):
                saw_ids.add(did)
                cand[did] = part or ""
        only = set(cand) | {p for p in cand.values() if p}
        if not only:
            return {k: [] for k, _l in GROUPS}, [], None
    ents = _entries(conn, pid, only=only)
    kept, folded = _fold(ents)
    sel = kept
    if about:
        sel = {d: e for d, e in kept.items() if d in inv_ids}
    seen_ids = sorted({folded.get(did, did) for did in saw_ids if did in ents})
    need = dict(sel)
    for did in seen_ids:
        if did in ents:
            need[did] = ents[did]
    namer = viewer_namer(conn, pid) if need else None
    items = _render(conn, pid, need, namer) if need else {}
    grouped = {k: [] for k, _l in GROUPS}
    for did in sel:
        it = items.get(did)
        if it and about and about != pid and did not in alleged_ids and not _about_shown(it, pid, about):
            continue                          # never a deed through a role HIS knowledge does not name
        if it:
            grouped[it["group"]].append(it)
    newest = lambda it: (-it["minute"], it["row"]["id"])
    for k in grouped:
        grouped[k].sort(key=newest)
    yours = sorted((items[d] for d in seen_ids if d in items), key=newest)
    return grouped, yours, namer


def dossier_deeds(conn, pid, cid):
    """(deeds_known, public_record) for a dossier page from ONE build of the lord's deeds about
    `cid` (the page opens on it; asked separately the same work was done twice)."""
    if not cid or cid == pid:
        return 0, []
    built = _build(conn, pid, cid)
    return deeds_known(conn, pid, cid, built), public_record(conn, pid, cid, built)


def deeds_known(conn, pid, cid, built=None):
    """How many deeds about `cid` the lord knows, excluding disbelieved deeds
    (the book's /api/deeds?about= still lists them)."""
    if not cid or cid == pid:
        return 0
    grouped, yours, _n = built or _build(conn, pid, cid)
    ids = {it["row"]["id"] for v in grouped.values() for it in v
           if it["row"].get("belief") != "disbelieved"}
    ids |= {it["row"]["id"] for it in yours
            if it["row"].get("belief") != "disbelieved"}
    return len(ids)


# The doom in a record's plain words (the keys are town_court.canon_doom's; an unknown key falls back to
# itself with spaces). A record, not a sentence spoken: no "doomed to" (the line already says Doomed).
_RECORD_DOOM = {
    "bot": "bot to the wronged", "wite": "a wite to the hall", "guilty": "bot and wite",
    "wergild": "the blood-price", "guilty_wergild": "the blood-price", "gaol": "the cells",
    "stocks": "a day in the stocks", "flog": "a flogging", "brand": "the brand",
    "banish": "banishment from the county", "outlawed": "outlawry", "outlaw": "outlawry",
    "executed": "the rope", "condemned": "the rope", "hang": "the rope",
    "bind_over": "bound over to the shire",
    # the church court's (town_court._CHURCH_PLAIN / _CHURCH_SEVERE)
    "penance": "penance to the holy house", "public_penance": "public penance before the congregation",
    "excommunicate": "cast out of the faith", "heresy_recant": "made to renounce the hidden faith",
    "heresy_fine": "a fine for the hidden faith", "heresy_gaol": "the cells, for the hidden faith",
    "heresy_exile": "driven out for the hidden faith", "heresy_excommunicate": "cast out of the faith",
    "heresy_execution": "the fire",
}


def _own_moot(conn, deed):
    """Was this judgement spoken at a moot of the PLAYER's own county (by him or by his chair)? The deed's
    `ref_id` is its case; the case's county says whose hall it was."""
    try:
        from db import justice_engine as je
        case = je.case_of(conn, deed.get("ref_id") or "")
        return bool(case) and bool(je._county_lord_is_player(conn, case.get("county_id")))
    except Exception:
        return False


def public_record(conn, pid, about, built=None):
    """Public record of court dooms the viewer `pid` holds in which `about` is
    the doomed victim -> [{deed_id, line, minute}], newest first."""
    try:
        if conn is None or not pid or not about:
            return []
        grouped, _yours, _namer = built or _build(conn, pid, about=about,
                                                  judged_only=(about == pid))
        out, seen = [], set()
        for rows in grouped.values():
            for it in rows:
                e = it["e"]
                d = e["deed"]
                did = str(d["id"])
                if did in seen or (d.get("kind") or "") != "judgement":
                    continue
                if it["row"].get("belief") == "disbelieved":
                    continue
                if not any(c == about and r == "victim" for c, r in it["inv"]):
                    continue
                facts = [str(f) for f in (d.get("facts") or ()) if f]
                reading = next((f for f in facts
                                if f in ("mercy", "cleared", "severe", "plain")), "")
                doom_key = next((f.split(":", 1)[1].strip()
                                 for f in facts if f.startswith("doom:")), "")
                if reading != "cleared" and not doom_key:
                    continue
                crime_key = next((f.split(":", 1)[1].strip()
                                  for f in facts if f.startswith("crime:")), "")
                court_key = next((f.split(":", 1)[1].strip()
                                  for f in facts if f.startswith("court:")), "")
                what = justice_model.case_word(crime_key) if crime_key else "a wrong"
                if court_key == "town":
                    court = "the town court"
                # the courts he does not sit in, by their own fact, BEFORE _own_moot: a shire or a
                # church hearing a matter of his county is never "your moot" (11-29)
                elif court_key == "shire":
                    court = "the shire"
                elif court_key == "church":
                    court = "the church court"
                elif court_key == "npc_moot":
                    court = "the lord's moot"
                elif any(c == pid and r == "actor" for c, r in it["inv"]) \
                        or "actor" in e["roles"] or _own_moot(conn, d):
                    court = "your moot"
                else:
                    court = "the lord's moot"
                minute = int(d.get("minute") or 0)
                dt = deeds.date_of_abs_or_none(minute)
                year = dt.year if dt else (it["row"].get("year") or "")
                if reading == "cleared":
                    line = f"Cleared of {what} at {court}, {year}."
                elif reading == "mercy":
                    line = f"Pardoned of {what} at {court}, {year}."
                else:
                    doom = _RECORD_DOOM.get(doom_key) or doom_key.replace("_", " ")
                    line = f"Doomed for {what} at {court}, {year}: {doom}."
                seen.add(did)
                out.append({"deed_id": did, "line": line, "minute": minute})
        out.sort(key=lambda r: (-r["minute"], r["deed_id"]))
        return out
    except Exception as exc:
        print(f"[deeds_api] public record skipped: {exc}")
        return []


def window(conn, pid, about=None, include_gatherings=True):
    """GET /api/deeds payload (see the plan's Payload contract)."""
    meta = None
    if about:
        row = deeds._one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                         {"c": about})
        if not row:
            raise NotFound("no such soul")
    grouped, yours, namer = _build(conn, pid, about or None)
    if not include_gatherings:
        grouped = {k: [it for it in v if not it["row"].get("mundane_gathering")]
                   for k, v in grouped.items()}
    if about and namer is None:
        namer = viewer_namer(conn, pid)
    if about:
        shown = "You" if about == pid else _cap(namer(about) or "")
        word = ""
        if about != pid:
            try:
                word = deeds.infamy_word_of(conn, pid, about)
            except Exception:
                word = ""
        meta = {"cid": about, "name": shown, "infamy_word": word or None}
        if about != pid:
            # ORDERS TRAVEL: his orders on THIS soul, on the road or not landed. The People list
            # carries them only for souls with a deed in the book; a file opened from a dossier
            # for a soul with none would otherwise forget an order the moment it is reopened.
            try:
                from db import matter_post
                _ob = matter_post.order_book(conn, pid, namer, int(matter_post._mt()._clock(conn)[0]))
                meta["ridings"] = _ob["soul_r"].get(about, [])
                meta["orders_failed"] = _ob["soul_f"].get(about, [])
            except Exception as exc:
                print(f"[deeds] person orders skipped: {exc}")
    if about:
        # P1.5: how the lord holds this soul in each row (his own knowledge
        # only: a doer he is told of, one he has heard said, one wronged, or a
        # witness of his own deed)
        for it in yours:
            it["row"]["part"] = "knows"
        for k in grouped:
            for it in grouped[k]:
                it["row"]["part"] = _part_of(it, pid, about)
    groups = [{"key": k, "label": lab, "rows": [it["row"] for it in grouped[k]]}
              for k, lab in GROUPS]
    ids = {r["id"] for g in groups for r in g["rows"]}
    ids |= {it["row"]["id"] for it in yours}
    # AWAITING (deed reactions P6): the matches on his docket. A match lives
    # in Before You; this window only flags it - on its sealed deed's row,
    # and (filtered to a soul) on the soul it touches - with a link there.
    try:
        awaiting = _awaiting(conn, pid)
    except Exception as exc:
        print(f"[deeds] awaiting skipped: {exc}")
        awaiting = []
    if about:
        awaiting = [a for a in awaiting if about in a["cids"]]
    by_deed = {a["deed_id"]: a["matter_id"] for a in awaiting if a["deed_id"]}
    if by_deed:
        for g in groups:
            for r in g["rows"]:
                if r["id"] in by_deed:
                    r["awaiting"] = by_deed[r["id"]]
    return {"about": meta, "groups": groups,
            "yours_seen": [it["row"] for it in yours], "total": len(ids),
            "awaiting": awaiting}


# ---------------------------------------------------------------------------
# the people index (deeds book P1.4): built ONLY from _render's own rows
# ---------------------------------------------------------------------------

BARS_MAX = 8
_OPEN_CASE = ("inquiry", "accused", "bound_over", "tried")   # cases_api.KNOWN_STATES


def _shown_cast(it, pid):
    """[(cid, role)] of a rendered item the lord's knowledge NAMES: the cast
    _party_shown lets through, a hidden doer left out (the sheet's own rule,
    so no count or bar can name a soul the row does not)."""
    e = it["e"]
    own = bool(e["roles"] & set(DOER_ROLES))
    hide = (e["via"] in ("saw_unknown", "told_unknown", "pieced_unknown")
            and not e["pressed"])
    return [(c, r) for c, r in it["inv"]
            if _party_shown(c, r, pid, own, hide, it["group"], e)
            and not (hide and r == "actor")]


def _part_of(it, pid, about):
    """did | suffered | said_of | knows - how the lord holds `about` in this
    row. said_of is a doer the lord holds only as HEARD (his own belief, the
    edge's word; never the deed's own rumour flag: a tale and a true deed read
    alike)."""
    roles = {r for c, r in _shown_cast(it, pid) if c == about}
    if roles & set(DOER_ROLES):
        return "said_of" if it["row"].get("belief") in ("heard", "disbelieved") else "did"
    if "victim" in roles:
        return "suffered"
    return "knows"


def _tier(deed, severity):
    if not deed.get("crime_key"):
        return 0
    return 1 if severity < 4 else (2 if severity < 8 else 3)


def _household(conn, pid, namer):
    """Blood and marriage (the namer's own family set), widened by the player
    dossier's household ties (concubine, betrothed, late spouse) when that
    module reads this same connection."""
    fam = set(getattr(namer, "family", ()) or ())
    try:
        import player_api
        if getattr(player_api, "_conn", None) is conn:
            for lst in player_api._family_of(pid).values():
                fam |= {c for c, _n in lst}
    except Exception as exc:
        print(f"[deeds] household widening skipped: {exc}")
    return fam


def _has_face(conn, cid):
    try:
        import portrait_engine
        return bool(portrait_engine.face_known(conn, cid))
    except Exception:
        return False


_TIE_WORDS = {
    "Spouse": ("your wife", "your husband", "your spouse"),
    "Parent": ("your mother", "your father", "your parent"),
    "Child": ("your daughter", "your son", "your child"),
    "Sibling": ("your sister", "your brother", "your sibling"),
    "Concubine": ("your concubine",) * 3,
    "Patron": ("your patron",) * 3,
    "Betrothed": ("your betrothed",) * 3,
}
_COVERT_ROLES = ("shadow", "contact")


def _household_and_ties(conn, pid, namer):
    """Household set (as `_household`) plus {cid: family bucket} from ONE `_family_of` call."""
    fam = set(getattr(namer, "family", ()) or ())
    ties = {}
    try:
        import player_api
        if getattr(player_api, "_conn", None) is conn:
            for bucket, lst in player_api._family_of(pid).items():
                for c, _n in lst:
                    fam.add(c)
                    ties.setdefault(c, bucket)
    except Exception as exc:
        print(f"[deeds] household widening skipped: {exc}")
    return fam, ties


def _tie_words(bucket, gender):
    pair = _TIE_WORDS.get(bucket or "")
    if not pair:
        return ""
    g = (gender or "").strip().lower()
    return pair[0] if g.startswith("f") else (pair[1] if g.startswith("m") else pair[2])


def _station_word(roles, tier, gender):
    from db import death_engine, lieges, masked_presence
    clean = [r for r in (roles or ())
             if r and not any(cv in str(r).lower() for cv in _COVERT_ROLES)]
    clean = lieges.strip_title_roles(clean)
    if tier:
        st = death_engine.TIER_STYLE.get(tier)
        styled = (st[1] if (gender or "").strip().lower().startswith("f") else st[0]) if st else tier
        clean = [styled] + [r for r in clean if str(r).strip().lower() != str(styled).lower()]
    got = masked_presence.station_role(clean, None, title_tier=tier)
    return got.strip().lower() if got else ""


def _infamy_totals(grouped, pid, namer, conn=None):
    """Per-soul infamy sum matching `deeds.infamy` over already-built rows (hidden doers stay hidden).
    crime-flow C1 (Q3): a merely heard claim counts only toward "talked of" (deeds.infamy_blend);
    a believed / certain one, one a court ruled or a charge stands on counts in full."""
    firm, heard = {}, {}
    unsure = [it["e"]["deed"]["id"] for rows in grouped.values() for it in rows
              if it["row"].get("belief") not in ("certain", "believed")]
    standing = deeds._infamy_standing(conn, unsure, viewer=pid, pairs=True) if conn is not None else set()
    for rows in grouped.values():
        for it in rows:
            e, row = it["e"], it["row"]
            d = e["deed"]
            if (not e.get("edge") or d.get("absolved")
                    or row.get("belief") == "disbelieved" or not deeds.is_shameful(d)):
                continue
            sev = max(0, int(d.get("severity") or 0), int(row.get("severity") or 0))
            if not sev:
                continue
            if e["via"] in ("saw_unknown", "told_unknown", "pieced_unknown") and not e["pressed"]:
                continue        # an unknown doer's deed adds to NOBODY's repute (deeds._INFAMY_KNOWN_DOER)
            sure = row.get("belief") in ("certain", "believed") or deeds.punished(d)
            seen = set()
            for c, r in _shown_cast(it, pid):
                if c == pid or c in seen or not namer.knows(c):
                    continue
                if r not in ("actor", "partner") or (r == "partner" and d.get("kind") == "pledged"):
                    continue
                seen.add(c)
                # FR2 [10]: a standing charge counts against ITS accused only
                totals = firm if (sure or (d.get("id"), c) in standing) else heard
                totals[c] = totals.get(c, 0) + sev
    return {c: deeds.infamy_blend(firm.get(c, 0), heard.get(c, 0)) for c in set(firm) | set(heard)}


def _who_lines(conn, pid, cids, grouped, namer, house, council, ties):
    """{cid: who line} for `people()` in a fixed number of bulk reads; fail-soft."""
    if not cids:
        return {}
    try:
        from db import bulk_reads, household_roles, kin, lieges
        cmap = household_roles._char_map(conn, cids)
        tiers = lieges.top_tiers_of(conn, cids)
        known_face = bulk_reads.met_set(conn, pid, cids) | house | council
        totals = _infamy_totals(grouped, pid, namer, conn)
        parts, need_spouse = {}, []
        for c in cids:
            ch = cmap.get(c) or {}
            gender = ch.get("gender") or ""
            tie = _tie_words(ties.get(c), gender)
            station = _station_word(ch.get("roles"), tiers.get(c), gender) if c in known_face else ""
            parts[c] = (station, tie, gender)
            if not station and not tie and c in known_face:
                need_spouse.append(c)
        sp_tie = {}
        if need_spouse:
            fwd, back = kin._edge_maps(conn, "MARRIED_TO")
            cand = {}
            for c in need_spouse:
                sps = sorted((set(fwd.get(c, ())) | set(back.get(c, ()))) - {c, pid})
                known_sp = [s for s in sps if namer.knows(s)]
                if known_sp:
                    cand[c] = known_sp[0]
            if cand:
                namer.prefetch(sorted(set(cand.values())))
                for c, sp in cand.items():
                    sname = _cap(namer(sp) or "")
                    if not sname or sname.lower() == "someone":
                        continue
                    g = parts[c][2].strip().lower()
                    mate = "wife" if g.startswith("f") else ("husband" if g.startswith("m") else "spouse")
                    sp_tie[c] = f"{sname}'s {mate}"
        out = {}
        for c in cids:
            station, tie, _g = parts[c]
            left = ", ".join(p for p in (station, tie) if p) or sp_tie.get(c, "")
            repute = deeds.infamy_word(totals.get(c, 0))
            out[c] = " · ".join(p for p in (left, repute) if p)
        return out
    except Exception as exc:
        print(f"[deeds] who line skipped: {exc}")
        return {}


def people(conn, pid):
    """GET /api/deeds/people: one row per soul the lord holds a deed about,
    from the rows `_render` already produced (so _party_shown and the hidden
    doer are already applied). The lord is row 0. No "fresh": rows carry
    learned_min and the client keeps its own watermark."""
    grouped, _yours, namer = _build(conn, pid, None)
    namer = namer or viewer_namer(conn, pid)
    acc = {pid: {"deeds": 0, "bars": [], "weight": 0, "in_hand": False,
                 "name": "You"}}
    for k in grouped:
        for it in grouped[k]:
            row, d = it["row"], it["e"]["deed"]
            sev = int(row.get("severity") or 0)
            fam = row.get("family") or ""
            counted, barred = set(), set()
            for c, r in _shown_cast(it, pid):
                if c != pid and not namer.knows(c):
                    continue
                a = acc.setdefault(c, {
                    "deeds": 0, "bars": [], "weight": 0, "in_hand": False,
                    "name": _cap(it["names"].get(c) or namer(c) or "")})
                if c not in counted:
                    counted.add(c)
                    a["deeds"] += 1
                    a.setdefault("ids", []).append(row["id"])
                    a["newest"] = max(int(a.get("newest") or 0),
                                      int(row.get("learned_min") or 0))
                    if row.get("case_state") in _OPEN_CASE:
                        a["in_hand"] = True
                if r in DOER_ROLES and c not in barred:
                    barred.add(c)
                    a["bars"].append((-_tier(d, sev), -sev, -it["minute"],
                                      row["id"], fam, _tier(d, sev)))
                    if row.get("belief") != "disbelieved":
                        a["weight"] += sev
    cids = [c for c in acc if c != pid]
    council = set()
    try:
        council = {r[0] for r in deeds._rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
                  "RETURN c.id", {"p": pid})}
    except Exception as exc:
        print(f"[deeds] council roster skipped: {exc}")
    house, ties = _household_and_ties(conn, pid, namer) if cids else (set(), {})
    who = _who_lines(conn, pid, cids, grouped, namer, house, council, ties)
    try:
        from db import matter_post
        obook = matter_post.order_book(conn, pid, namer, int(matter_post._mt()._clock(conn)[0]))
    except Exception as exc:
        print(f"[deeds] person orders skipped: {exc}")
        obook = {"soul_r": {}, "soul_f": {}}
    out = []
    for c in [pid] + sorted(cids, key=lambda x: (-acc[x]["weight"],
                                                 acc[x]["name"].lower(), x)):
        a = acc[c]
        bars = sorted(a["bars"])
        groups = ["you"] if c == pid else (
            (["household"] if c in house else [])
            + (["council"] if c in council else [])) or ["beyond"]
        out.append({
            "cid": c, "name": a["name"],
            "who": "" if c == pid else who.get(c, ""),
            "has_face": True if c == pid else _has_face(conn, c),
            "group": groups[0], "groups": groups,
            "bars": [{"deed_id": b[3], "family": b[4], "tier": b[5]}
                     for b in bars[:BARS_MAX]],
            "bars_more": max(0, len(bars) - BARS_MAX),
            "weight": a["weight"], "in_hand": a["in_hand"],
            "deeds": a["deeds"],
            # every row naming them (search, "newest word"): the bars are only the gravest eight
            "deed_ids": list(a.get("ids") or [])[:200],
            "newest_min": int(a.get("newest") or 0),
            # orders of his on the road against them (watch / read_letters / search), and those that
            # did not land: [{kind, to_name}] / [{kind, to_name, reason}]
            "ridings": obook["soul_r"].get(c, []), "orders_failed": obook["soul_f"].get(c, [])})
    return {"people": out}


# ---------------------------------------------------------------------------
# one deed
# ---------------------------------------------------------------------------

def _role_label(kind, role):
    spec = deed_catalog.CATALOG.get(kind or "")
    roles = tuple(getattr(spec, "roles", ()) or ()) if spec else ()
    if role == "actor" and roles and "actor" not in roles:
        role = roles[0]
    elif role == "partner" and len(roles) > 1 and "partner" not in roles:
        role = roles[1]
    return _ROLE_LABELS.get(role) or _cap((role or "present").replace("_", " "))


def _fact_words(deed):
    out = []
    for f in deed.get("facts") or []:
        if ":" in f:
            k, v = f.split(":", 1)
            k, v = k.strip(), v.strip()
            if not v or k == "place" or k in _INTERNAL_FACTS:
                continue
            if k == "n":
                out.append(f"{v} present")
            elif k in ("what", "cause", "rite", "why", "how"):
                out.append(_cap(v))
            elif k == "pence" and v.lstrip("-").isdigit():
                # a sum of money reads as the period writes it, never
                # "Pence: 912" (crime-flow A2 item 8)
                from db.finance_model import fmt_lsd
                out.append(f"Sum: {fmt_lsd(int(v))}")
            else:
                out.append(f"{_cap(k.replace('_', ' '))}: {v}")
        elif f in _BARE_FACTS:
            out.append(_BARE_FACTS[f])
    seen, uniq = set(), []
    for f in out:
        if f not in seen:
            seen.add(f)
            uniq.append(f)
    return uniq


def _how_you_know(e, group):
    via = e["via"]
    if not e["edge"]:
        # no KNOWS_DEED: his own doing (R1 roles) or a milestone of the record
        return "You did it" if (e["roles"] & set(DOER_ROLES)
                                and group == "wrongs") else (
            "You were part of it" if e["roles"] else "It is on the record")
    if via == "did" and group != "wrongs":
        return "You were part of it"
    return _VIA_WORDS.get(via) or "You came to know of it"


def _counterplay(conn, pid, d, inv, namer):
    """What the lord may do about the souls a secret plot deed exposes (a
    pledged deed exposes its supporter only): the server's flags for the
    sheet's buttons - accuse (press at court), seize (arrest) with its
    lawful/tyranny warning, or why not. [] for any other deed."""
    import justice_api
    from db import dungeon, plots
    if (d.get("kind") or "") not in plots.PLOT_DEED_KINDS:
        return []
    out = []
    for doer in plots.exposed_doers_of_deed(conn, d, inv):
        if (doer == pid or not namer.knows(doer)
                or not dungeon._alive(conn, doer)):
            continue          # a face he cannot name is not his to charge
        acc = next((x for x in justice_api.accusable_deeds(
                        conn, pid, [doer], only_id=d["id"])
                    if x["deed_id"] == d["id"]), None)
        # the live room map, as POST /api/dungeon/arrest reads it - else the
        # sheet could offer a seizure the POST then refuses (or hide one)
        arr = dungeon.can_arrest(conn, pid, doer, deed_id=d["id"],
                                 locations=dungeon._live_locations())
        why = "" if arr.get("ok") else arr.get("reason", "")
        if arr.get("court_only"):
            why = "Not here to seize; lay it before the court."
        elif arr.get("ok") and dungeon._in_parley(doer):
            # the POST refuses mid-talk (PARLEY_REFUSAL); the talk's own
            # arrest chip is the door while words pass between them
            arr = {"ok": False}
            why = "You are in talk already; have the arrest made there."
        out.append({
            "cid": doer,
            "name": _cap(namer(doer) or "someone"),
            "can_accuse": bool(acc and acc.get("pressable")),
            "matter": (acc or {}).get("matter", ""),
            "court_can_arrest": bool(arr.get("ok")),
            "arrest_lawful": bool(arr.get("lawful")),
            "arrest_cause": arr.get("cause", "") if arr.get("ok") else "",
            "arrest_warning": arr.get("warning", ""),
            "arrest_why_not": why,
        })
    return out


def _knowers(conn, pid, deed_id, namer, own):
    """bf1107 H-REQ-2 (user 11-06: a soul he had told did not appear on the deed's sheet): who ELSE
    knows the deed, as far as the LORD can know it - [{cid, name, told_by_you, via_you}].
    FOG LAW (R1-R5): never a knower the lord has no basis to know. The two bases, and only these:
      * he TOLD them (KNOWS_DEED source / sources names him) - told_by_you True;
      * on a deed that is his own, those who SAW it done (deeds.seen_by - the same set the sheet
        already lists as witnesses).
    Every other holder of the deed (gossip that went on without him, a secret kept by a stranger) is
    NOT listed. Names go through the lord's namer (a stranger stays 'a girl'); a soul he cannot put a
    name to carries cid None. Never the knower's belief or stance (their heart is not his to read).
    Cap _PARTY_CAP; never raises."""
    out = []
    try:
        told = {}
        if deeds.has_word_cols(conn):
            for c, src, srcs in deeds._rows(
                    conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                          "WHERE c.id <> $p RETURN c.id, r.source, r.sources ORDER BY c.id",
                    {"d": deed_id, "p": pid}):
                chain = [s for s in str(srcs or "").split(",") if s]
                if str(src or "") == pid or pid in chain:
                    told[c] = True
        seers = []
        if own:
            seers = [c for c in deeds.seen_by(conn, deed_id) if c != pid]
        ids = list(told) + [c for c in seers if c not in told]
        if not ids:
            return out
        namer.prefetch(ids)
        for c in ids[:_PARTY_CAP]:
            out.append({"cid": c if namer.knows(c) else None,
                        "name": _cap(namer(c) or "someone"),
                        "told_by_you": bool(told.get(c))})
    except Exception as exc:
        print(f"[deeds] knowers of {deed_id} skipped: {exc}")
    return out


def detail(conn, pid, deed_id):
    """GET /api/deed/{id} payload; NotFound unless the lord knows the deed
    (R1) and it can be worded (R2)."""
    deed_id = (deed_id or "").strip()
    if not deed_id or len(deed_id) > 200:
        raise NotFound("no such deed")
    ents = _entries(conn, pid, only=[deed_id])
    if deed_id not in ents:
        raise NotFound("not a deed you know")
    namer = viewer_namer(conn, pid)
    items = _render(conn, pid, ents, namer)
    it = items.get(deed_id)
    if not it:
        raise NotFound("a deed with no record")
    e, d, row = it["e"], it["e"]["deed"], it["row"]
    own = bool(e["roles"] & set(DOER_ROLES))
    hide_actor = (e["via"] in ("saw_unknown", "told_unknown", "pieced_unknown") and not e["pressed"])
    names = it["names"]
    inv = list(it["inv"])
    inv.sort(key=lambda cr: (0 if cr[1] == "actor" else
                             (2 if cr[1] in _MINOR_ROLES else 1), cr[1], cr[0]))
    parties, seen_c = [], set()
    minor_n = 0
    for c, r in inv:
        if (c, r) in seen_c:
            continue
        seen_c.add((c, r))
        if not _party_shown(c, r, pid, own, hide_actor, it["group"], e):
            continue          # C5e-1: only the cast HIS knowledge names (never the beneficiary)
        if r in _MINOR_ROLES:
            minor_n += 1
            if len(parties) >= _PARTY_CAP:
                continue
        if c == pid:
            parties.append({"cid": c, "name": "You",
                            "role_label": _role_label(d.get("kind"), r),
                            "is_you": True})
            continue
        if hide_actor and r == "actor":
            parties.append({"cid": None, "name": "Someone",
                            "role_label": _role_label(d.get("kind"), r),
                            "is_you": False})
            continue
        known = bool(namer.knows(c))
        parties.append({"cid": c if known else None,
                        "name": _cap(names.get(c) or "someone"),
                        "role_label": _role_label(d.get("kind"), r),
                        "is_you": False})
    witnesses = []
    if own:
        seers = [c for c in deeds.seen_by(conn, deed_id) if c != pid]
        namer.prefetch(seers)
        for c in seers:
            nmx = namer(c) or "someone"
            witnesses.append({"cid": c if namer.knows(c) else None,
                              "name": _cap(nmx)})
    place = it["place"]
    learned = None
    if e["edge"] and e["via"] not in ("did", "worldgen", "opening") \
            and e["learned"] >= 1440 and d.get("origin") != "worldgen":
        import justice_api
        learned = justice_api._date_label(e["learned"], 0, it["today"]) or None
    try:
        reactions = _reactions(conn, pid, d, e, inv, namer, parties, hide_actor)
    except Exception as exc:
        print(f"[deeds] reactions of {deed_id} skipped: {exc}")
        reactions = []
    try:
        awaiting = [a for a in _awaiting(conn, pid) if a["deed_id"] == deed_id]
    except Exception as exc:
        print(f"[deeds] awaiting of {deed_id} skipped: {exc}")
        awaiting = []
    try:
        counterplay = _counterplay(conn, pid, d, inv, namer)
    except Exception as exc:
        print(f"[deeds] counterplay of {deed_id} skipped: {exc}")
        counterplay = []
    # deeds book P6.2: "Lay it before the court" on ANY crime whose doer he holds
    # (it was offered on plot deeds only), and "Withdraw the charge" on a case he
    # himself pressed. Both from what he knows: the cast as his sheet shows it,
    # the case only when he knows it (it["case"], the P1.1 gate). `accuse` is sent
    # only when the press would be taken (justice_api.accusable_deeds, the same
    # rules the parley's Accuse chip is judged by), so no dead button is drawn.
    accuse, can_withdraw = None, False
    try:
        import justice_api
        kcase = it.get("case")
        if kcase and kcase.get("accuser_id") == pid \
                and kcase.get("state") in ("accused", "bound_over"):
            from db import justice_engine as _je_w
            can_withdraw = not _je_w._sitting_holds(conn, kcase["id"])
        elif kcase and kcase.get("state") == "inquiry" and (
                kcase.get("accuser_id") == pid
                or ((kcase.get("detail_obj") or {}).get("inquiry") or {}).get("by") == pid):
            can_withdraw = True     # crime-flow D8: an inquiry he opened himself (it lapses; he may open it again)
        charged = bool(kcase and kcase.get("state") != "inquiry")
        if not counterplay and not own and not hide_actor and not charged \
                and d.get("crime_key"):
            for c, r in inv:
                if r not in DOER_ROLES or c == pid or not namer.knows(c):
                    continue
                rows_c = [x for x in justice_api.accusable_deeds(conn, pid, [c], only_id=d["id"])
                          if x["deed_id"] == d["id"]]
                acc = next((x for x in rows_c if x.get("pressable")), None)
                if acc:
                    accuse = {"doer_id": c, "doer": _cap(namer(c) or ""),
                              "matter": acc.get("matter", ""), "pressable": True}
                    break
                # an `accuse` order of his already rides: the sheet still names it, shut, so the chip shows why
                shut = next((x for x in rows_c if x.get("matter")), None)
                if shut and any(r.get("kind") == "accuse" for r in row.get("ridings") or []):
                    accuse = {"doer_id": c, "doer": _cap(namer(c) or ""),
                              "matter": shut.get("matter", ""), "pressable": False}
                    break
    except Exception as exc:
        print(f"[deeds] press offer of {deed_id} skipped: {exc}")
    officer_name, due_day = "", 0
    if row["case_id"] or e["edge"]:
        try:
            officer_name, due_day = _officer_on(
                _lord_missions(conn, pid), namer, deed_id, row["case_id"])
        except Exception as exc:
            print(f"[deeds] officer of {deed_id} skipped: {exc}")
    # WP-JUSTICE (3): a told paternity suspicion he holds as only 'heard' gets no own/deny card
    # (paternity.decisions_for gates it on belief); the sheet says why, beside the belief marks
    needs_belief = False
    if d.get("ref_id") == "Secret Child":
        try:
            from db import paternity as _pat
            needs_belief = any(x.get("kind") == "own_or_deny_unbelieved" and x.get("deed_id") == deed_id
                               for x in _pat.decisions_for(conn, pid, unbelieved=True))
        except Exception as exc:
            print(f"[deeds] paternity belief line of {deed_id} skipped: {exc}")
    # crime-flow D2: "Open a case" - a crime he holds (not his own), in his lands, no case he knows of
    # on it (cases_api.open_case's own rule; it reuses any case standing on the deed, never a second)
    can_open = False
    try:
        # FR2 [11]: never on a settled crime (pardoned / absolved, or a doom that stands; an
        # acquittal may be looked into again - open_inquiry reopens it)
        import cases_api
        if not row["case_id"] and e.get("edge") and not own and _in_lands(conn, pid, d)                 and not cases_api.settled_shown(conn, pid, d) and deeds.effective_crime_key(d):
            can_open = True
        elif row["case_id"] and e.get("edge") and not own and _in_lands(conn, pid, d):
            # FR13 E2: a case he knows was closed "no fault" may be opened again (in place:
            # cases_api.open_case -> je.open_inquiry reopens it; one case per deed)
            from db import justice_engine as _je_co
            if _je_co._no_fault_closed(_je_co.case_of(conn, row["case_id"])):
                can_open = True
    except Exception as exc:
        print(f"[deeds] open-a-case offer of {deed_id} skipped: {exc}")
    return {
        "paternity_needs_belief": needs_belief,
        "can_open_case": can_open,
        # crime-flow D7: who told him of it (his own KNOWS_DEED source / sources; never the cast)
        "spoke_of_it": spoke_of_it(conn, pid, deed_id, namer),
        "counterplay": counterplay,
        "accuse": accuse, "can_withdraw": can_withdraw,
        "head": row.get("head") or "", "family": row.get("family") or "",
        "tier": row.get("tier") or 0, "can_mark": bool(row.get("can_mark")),
        "today": int(it.get("today") or 0),
        # P1.1/1.2: the law's hand on it as the lord may know it (a case he
        # does not know marks nothing here); `belief` rides in _word_holding
        "case_id": row["case_id"], "case_state": row["case_state"],
        "riding": row["riding"], "order_failed": row["order_failed"],
        "ridings": row["ridings"], "orders_failed": row["orders_failed"],
        "severity": row["severity"], "learned_min": row["learned_min"],
        "via": row["via"], "standing": row["standing"],
        "officer_name": officer_name, "due_day": due_day,
        "id": deed_id, "kind": row["kind"], "kind_label": row["kind_label"],
        "group": it["group"], "year": row["year"], "date": row["date"],
        "place": ({"id": place[0], "name": place[1]} if place else None),
        "text": row["text"], "own_words": it["own_words"],
        "parties": parties, "witnesses": witnesses,
        "knowers": _knowers(conn, pid, deed_id, namer, own),
        "facts": _fact_words(d), "status": row["status"],
        "status_label": row["status_label"],
        "how_you_know": _how_you_know(e, it["group"]),
        "learned_date": learned,
        "your_memory": _memory_of(conn, pid, deed_id),
        # deed reactions P6: how they took it (only what he could know),
        # the open match it waits on, and whether his herald may cry it
        # (herald.proclaim wants a KNOWS_DEED edge, not a record milestone;
        # The Word W0b: never a rumour or a 'heard'/'disbelieved' holding)
        "reactions": reactions, "awaiting": awaiting,
        "can_cry": _can_cry(conn, pid, d, e),
        # The Word W6: how he holds it and who first told him (never whether
        # it is TRUE), and whether his spymaster may look into it
        **_word_holding(conn, pid, d, e, namer),
    }


_BELIEF_WORDS = {
    "believed": "You believe it",
    "heard": "You have not made up your mind",       # crime-flow D1: the Undecided mark
    "disbelieved": "You do not believe it",
}


def spoke_of_it(conn, pid, deed_id, namer):
    """crime-flow D7: the souls who told the lord of this deed - his OWN KNOWS_DEED `source` and
    `sources`, never the deed's cast, its seers or its other knowers - as [{cid, name}], only souls
    he knows (the namer's test), himself left out. Shared with the case file's People. Fail-soft: []."""
    try:
        if not deed_id or not deeds.has_word_cols(conn):
            return []
        row = deeds._one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                               "RETURN coalesce(r.source, ''), coalesce(r.sources, '')",
                         {"c": pid, "d": deed_id})
        if not row:
            return []
        ids = [x for x in dict.fromkeys([row[0] or ""] + (row[1] or "").split(",")) if x and x != pid][:8]
        if hasattr(namer, "prefetch"):
            namer.prefetch(ids)
        return [{"cid": c, "name": _cap(namer(c) or "someone")} for c in ids if namer.knows(c)]
    except Exception as exc:
        print(f"[deeds] who spoke of {deed_id} skipped: {exc}")
        return []


def _word_holding(conn, pid, d, e, namer):
    """{belief, belief_words, told_by, can_look_into, looking_into} for the
    sheet. A deed he did or saw is certain and has no teller."""
    out = {"belief": "certain", "belief_words": "", "told_by": "", "told_by_cid": "", "told_by_name": "",
           "can_look_into": False, "looking_into": False}
    if not e.get("edge") or not deeds.has_word_cols(conn):
        return out
    try:
        row = deeds._one(
            conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                  "(d:Deed {id: $d}) RETURN coalesce(r.via, ''), "
                  "coalesce(r.belief, ''), coalesce(r.source, ''), "
                  "coalesce(r.sources, '')",
            {"c": pid, "d": d["id"]})
        if not row:
            return out
        via, bel = row[0] or "", deeds.belief_of(row[0] or "", row[1] or "")
        out["belief"] = bel
        out["belief_words"] = _BELIEF_WORDS.get(bel, "")
        if via not in ("saw", "did"):
            first = row[2] or next(
                (s for s in (row[3] or "").split(",") if s), "")
            if first and first != pid and namer.knows(first):
                out["told_by_cid"], out["told_by_name"] = first, _cap(namer(first) or "")
                # crime-flow FR8b (C4): only the lord's own teller - no walk of other souls' private
                # KNOWS_DEED edges (that is what an inquiry's tale-tracing is for), and nothing read
                # off the deed's `rumour` flag: a tale and a true deed with the same telling read alike.
                out["told_by"] = out["told_by_name"]
        from db import officer_missions as om
        import justice_api
        # CASES C5a: a held CRIME with an inquiry on it, or one in his lands that
        # can have one, is looked into as an inquiry (look_into, below). crime-flow
        # C1: belief gates nothing he may do, and the case is read through his gate
        # (case_view): a case he does not know of is no case to him.
        raw = justice_api._case_of_deed(conn, d["id"])
        kv = justice_api.case_view(conn, pid, raw, namer=namer)[0] if raw else None
        if kv and kv["state"] != "inquiry":
            return out          # a matter he knows is before a court or done is not looked into
        kase = (kv["id"], kv["state"]) if kv else None
        as_case = bool(kase) or (bool(d.get("crime_key")) and _in_lands(conn, pid, d))
        if bel == "certain" and not as_case:
            return out          # nothing left to find out, and no case to work
        spy = om.seat_holder(conn, pid, "spymaster")
        if not spy:
            return out
        state = om._fe()._load_state(conn)
        running = any(
            m.get("state") in om.ACTIVE and m.get("owner_pid") == pid
            and ((m.get("kind") == "look_into" and m.get("deed_id") == d["id"])
                 or (m.get("kind") == "inquire" and kase
                     and m.get("case_id") == kase[0]))
            for m in om._missions(state))
        if not running and as_case and _inquiry_block(conn, pid, d, spy, state):
            return out          # the inquiry could not be ordered: do not offer the button
        out["can_look_into"] = True
        out["looking_into"] = running
    except Exception as exc:
        print(f"[deeds] word holding of {d.get('id')} skipped: {exc}")
    return out


def _in_lands(conn, pid, d):
    """Does the deed lie in the lord's own ground (his seats' places and counties)?"""
    import justice_api
    places, counties = justice_api._player_counties(pid, conn)
    return bool(({d.get("fort_id"), d.get("county_id")} - {None, ""}) & (set(places) | set(counties)))


def _inquiry_block(conn, pid, d, spy, state, day=None):
    """'' when the spymaster may be ordered to inquire into this deed, else the plain reason. A
    new inquiry only on the lord's own ground; the man free (on duty, not held)."""
    from db import officer_missions as om, dungeon
    import justice_api
    raw = justice_api._case_of_deed(conn, d["id"])
    kase = justice_api.case_view(conn, pid, raw)[0] if raw else None    # FR11a N16: only a case he knows
    if not kase:
        places, counties = justice_api._player_counties(pid, conn)
        if not ({d.get("fort_id"), d.get("county_id")} - {None, ""}) & (set(places) | set(counties)):
            return "that matter lies outside your lands"
    if dungeon.edge_of(conn, spy):
        return "your spymaster is held at another's pleasure"
    if not om.on_duty(state, spy, day):
        return "your spymaster is about another matter"
    return ""


def _can_cry(conn, pid, d, e):
    # User's rule (WP-TRUTH): the herald cries any deed or tale the lord holds
    # (crime-flow C1: his disbelief is his own note and gates nothing he may
    # do); never branch on d.rumour. A concealment where the viewer is the
    # actor (real or rumoured — cast_of is oracle-free) is never cried by his
    # own herald.
    if not e.get("edge"):
        return False
    if (d.get("kind") or "") == "concealment":
        if "actor" in (e.get("roles") or ()):
            return False
        if any(c == pid and r == "actor" for c, r in deeds.cast_of(conn, d)):
            return False
    return True


def _letter_tellers(conn, pid, deed_id):
    """Who wrote the lord a letter that made this deed known (post_api's
    deed_ids): the one teller the record keeps. Letters are few by design
    (post_engine.all_letters: one scan)."""
    try:
        from db import post_engine
        return {lt.get("sender_cid") for lt in post_engine.all_letters(conn)
                if lt.get("recipient_cid") == pid and lt.get("sender_cid")
                and deed_id in (lt.get("deed_ids") or [])}
    except Exception:
        return set()


def _party_shown(c, r, pid, own, hide_actor, group, e):
    """C5e-1 (plan 10h.1): is this cast member one HIS knowledge names? His own roles always; the
    actor unless hidden from him (hide_actor shows 'Someone'); a partner only when he holds the
    deed by a firsthand via (render_known names a partner for any knower, but a face seen and
    not named names no partner); the victim and the subject; his own accomplices (turner) only
    on his own deed; the public gathering roles (guest, mourner...) only off the wrongs. Never
    the beneficiary or any other hidden role. A tale (ALLEGED_IN cast) goes through the same rule."""
    if c == pid or r in ("actor", "victim", "subject"):
        return True
    if r == "partner":
        return not hide_actor and e.get("via") not in ("saw_unknown", "told_unknown", "pieced_unknown")
    if r == "turner":
        return own
    return r in _MINOR_ROLES and group != "wrongs"


def _about_shown(it, pid, about):
    """Is `about` a party the lord's knowledge names on this rendered deed (the sheet's rule)?"""
    e = it["e"]
    own = bool(e["roles"] & set(DOER_ROLES))
    hide = (e["via"] in ("saw_unknown", "told_unknown", "pieced_unknown") and not e["pressed"])
    return any(c == about and _party_shown(c, r, pid, own, hide, it["group"], e)
               and not (hide and r == "actor") for c, r in it["inv"])


_HOW_LABEL = {"They told you of it": "Told you of it", "You asked them of it": "You asked them of it",
              "They told you what they knew": "They told you what they knew",
              "They wrote of it to you": "Wrote to you of it"}
_COND = ("aggrieved", "against", "unwilling", "grieving")
_GLAD = ("glad", "approving")


def _of_deed(stance, victim):
    """The stored stance (deeds.PARTY_STANCES / ONLOOKER_STANCES) on the axis of the DEED:
    aggrieved / against / unwilling / grieving condemn; glad / approving are glad; dutiful /
    reluctant / neutral excuse it (they go along, or take no side) - unless the reactor is the
    wronged soul, whose silence is no excuse: he condemns. Unknown stance -> ''."""
    if stance in _COND:
        return "condemns"
    if stance in _GLAD:
        return "glad"
    if stance in ("dutiful", "reluctant", "neutral"):
        return "condemns" if victim else "excuses"
    return ""


def _reactors(conn, pid, d, e, parties):
    """{cid: how-he-saw-it} for the souls whose stance he could have seen (plan 10h.1): the souls
    who TOLD him (his edge's source / sources, a letter's writer) or who testified on a case of this
    deed he KNOWS (justice_api.case_view) and said something (not dont_know / refuse) - FR11a N10: never
    detail.asked (an officer's undelivered questioning, an evasive soul: his private stance would name a
    hidden witness or beneficiary). A shown party is no reactor unless he is one of these.
    Bulk queries; never anyone else."""
    import justice_api
    from db import justice_engine as je
    did = d["id"]
    out = {}
    if deeds.has_word_cols(conn):
        row = deeds._one(conn, "MATCH (c:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                               "RETURN r.source, r.sources", {"p": pid, "d": did})
        for c in ([str(row[0] or "")] + str(row[1] or "").split(",")) if row else []:
            if c:
                out.setdefault(c, "They told you of it")
    for c in sorted(_letter_tellers(conn, pid, did)) if e.get("via") == "letter" else ():
        out.setdefault(c, "They wrote of it to you")
    cases = [k for (k,) in deeds._rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id "
                                             "ORDER BY k.id", {"d": did})
             if justice_api.case_view(conn, pid, je.case_of(conn, k))[0]]
    if cases:
        for c, facts in deeds._rows(
                conn, "MATCH (p:Character {id: $p})-[:KNOWS_DEED]->(t:Deed)<-[r:INVOLVED_IN]-(c:Character) "
                      "WHERE t.kind = 'testified' AND t.ref_id IN $ids AND r.role = 'actor' "
                      "RETURN c.id, t.facts ORDER BY c.id", {"p": pid, "ids": cases}):
            # FR13 N5: an allowlist - only an answer that TOLD the deed (saw / saw_unknown / told /
            # confess); a deny / at / keys answerer showing a stance would be a secret knower or the doer
            if {f"claim:{x}" for x in ("saw", "saw_unknown", "told", "confess")} & set(str(facts or "").split(",")):
                out.setdefault(c, "They told you what they knew")
    out.pop(pid, None)   # a shown party is no reactor merely for being shown: he must have told / been asked
    return out


def _reactions(conn, pid, d, e, inv, namer, parties=(), hide_actor=False):
    """HOW THEY TOOK IT - ONLY the stances the lord could know (no omniscience; plan 10h.1-2):
    the souls _reactors names. -> [{cid, name, words, role_label, how, of_deed, of_doer}].
    `of_deed` condemns / excuses / glad from the stance; `of_doer` (only when he knows the doer: an
    actor not hidden from him) shield when the reactor's opinion of him is >= 40, punish when it is
    <= -20 and the stance condemns, else ''. One opinion query for all."""
    if not deeds.has_stance_cols(conn):
        return []
    did = d["id"]
    roles = {p["cid"]: p.get("role_label") or "" for p in parties
             if p.get("cid") and not p.get("is_you")}      # ONLY the filtered parties, never raw inv
    who = _reactors(conn, pid, d, e, parties)
    ids = sorted(who)
    if not ids:
        return []
    since = int(d.get("minute") or 0)
    talked = {}
    for cid, last in deeds._rows(
            conn, "MATCH (p:Character {id: $p})-[s:SPOKE_WITH]-(c:Character) "
                  "WHERE c.id IN $ids RETURN c.id, max(s.last_min)",
            {"p": pid, "ids": ids}):
        talked[cid] = int(last or 0)
    doer = next((c for c, r in inv if r == "actor"), "") if not hide_actor else ""
    ops = {}
    if doer:
        for cid, sc in deeds._rows(
                conn, "MATCH (x:Character)-[o:OPINION_OF]->(y:Character {id: $y}) "
                      "WHERE x.id IN $ids RETURN x.id, o.score", {"y": doer, "ids": ids}):
            ops[cid] = int(sc or 0)
    victims = {c for c, r in inv if r == "victim"} | {d.get("victim_id") or ""}
    out = []
    for cid, stance, kmin in deeds._rows(
            conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                  "WHERE c.id IN $ids AND k.stance <> '' "
                  "RETURN c.id, k.stance, k.minute ORDER BY c.id",
            {"d": did, "ids": ids}):
        words = STANCE_THIRD.get(stance or "")
        if not words:
            continue
        how = who.get(cid) or ""
        met = _HOW_LABEL.get(how, "Told you of it")
        if cid in roles and talked.get(cid, -1) >= max(since, int(kmin or 0)):
            how = "They said as much to you"
        name = namer(cid) if namer.knows(cid) else ""
        if not name:
            continue                  # a soul he cannot name is no one to quote
        of_deed = _of_deed(stance, cid in victims)
        of_doer = ""
        if doer and cid != doer and cid in ops:
            if ops[cid] >= 40:
                of_doer = "shield"
            elif ops[cid] <= -20 and of_deed == "condemns":
                of_doer = "punish"
        out.append({"cid": cid, "name": _cap(name), "words": words,
                    "role_label": roles.get(cid) or met,
                    "how": how, "of_deed": of_deed, "of_doer": of_doer})
    return out[:REACTIONS_MAX]


def _awaiting(conn, pid):
    """The matches that wait on the lord's word (deed reactions P6): every
    contract card on his docket, as the Deeds window flags it - the souls it
    touches, and the sealed betrothal's deed when it is sealed and some of his
    side are still untold. [{matter_id, line, state, cids, deed_id}]."""
    from db import contracts
    out = []
    for cd in contracts.cards(conn, pid):
        cids = []
        for p in (cd.get("parties") or []) + (cd.get("pair") or []):
            c = p.get("cid") or ""
            if c and c != pid and c not in cids:
                cids.append(c)
        out.append({"matter_id": f"contract:{cd['iid']}", "line": cd["line"],
                    "state": cd["state"], "cids": cids,
                    "deed_id": cd.get("deed_id") or ""})
    return out


def _memory_of(conn, pid, deed_id):
    """The lord's own MemoryNode dealt from this deed, else None."""
    rows = None
    for q in ("MATCH (p:Character {id: $p})-[:HAS_MEMORY]->(m:MemoryNode) "
              "WHERE m.deed_id = $d RETURN m.subjective_summary, m.narrative "
              "ORDER BY m.importance DESC, m.id LIMIT 1",
              "MATCH (p:Character {id: $p})-[:HAS_MEMORY]->(m:MemoryNode) "
              "WHERE m.deed_id = $d RETURN m.subjective_summary, '' "
              "ORDER BY m.importance DESC, m.id LIMIT 1"):
        try:
            rows = deeds._rows(conn, q, {"p": pid, "d": deed_id})
            break
        except Exception:
            continue
    if not rows:
        return None
    summary, narrative = rows[0][0] or "", rows[0][1] or ""
    if not summary and not narrative:
        return None
    return {"summary": summary,
            "narrative": narrative if narrative and narrative != summary
            else None}


# ---------------------------------------------------------------------------
# POST /api/deeds/look_into — set the spymaster to look into a held deed
# ---------------------------------------------------------------------------

# a standing case open_inquiry walks back into an inquiry (an unanswered moot only when no one
# was charged and no doom stands: open_inquiry's own refusal says so)
_PROMOTABLE = ("grievance", "lapsed", "moot")


def look_into(conn, pid, deed_id, day_ord=None):
    """Start a `look_into` mission for `pid` on `deed_id`. CASES C5a: a deed
    with an inquiry case on it (or a certain crime that can have one, opened
    here) goes to the seated spymaster as an `inquire`, as the council's motion
    does; a rumour (no case, belief short of certain) keeps the old look_into.
    start_inquiry is the engine builder's; until it lands the old path runs."""
    from db import officer_missions as om
    start = getattr(om, "start_inquiry", None)
    spy = om.seat_holder(conn, pid, "spymaster") if (pid and deed_id) else ""
    if callable(start) and spy:
        from db import justice_engine as je
        row = deeds._one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                               "RETURN k.id, k.state ORDER BY k.id", {"d": deed_id})
        if row and row[1] == "settled" and je._no_fault_closed(je.case_of(conn, row[0])):
            # FR13 E2: a case closed "no fault" (known to him or hidden) is reopened in place -
            # one case per deed; never the old look_into beside it, never the court refusal
            d_nf = deeds.get(conn, deed_id)
            if not d_nf:
                return {"ok": False, "reason": "that matter cannot be looked into"}
            import justice_api as _ja_nf
            if _ja_nf.case_view(conn, pid, je.case_of(conn, row[0]))[1] and not _in_lands(conn, pid, d_nf):
                # a hidden case outside his lands: as any uncased matter there, the old way
                return om.start_look_into(conn, pid, deed_id, day_ord=day_ord)
            block = _inquiry_block(conn, pid, d_nf, spy, om._fe()._load_state(conn), day_ord)
            if block:
                return {"ok": False, "reason": block}
            op = je.open_inquiry(conn, deed_id, investigator_cid=spy, opened_by=pid)
            if not op.get("ok"):
                return {"ok": False, "reason": op.get("reason") or "that matter cannot be looked into"}
            row = [op.get("case_id") or row[0], "inquiry"]
        if row and row[1] not in ("inquiry",) + _PROMOTABLE:
            # FR2 [4]: a case he may not see (a charge never told him) is no case to him - the refusal
            # would betray it; he looks into it the old way, as any uncased matter
            import justice_api as _ja_li
            _v, _hid = _ja_li.case_view(conn, pid, je.case_of(conn, row[0]))
            if _hid:
                return om.start_look_into(conn, pid, deed_id, day_ord=day_ord)
            return {"ok": False, "reason": "that matter is already before a court or done"}
        case_id = row[0] if row and row[1] == "inquiry" else ""
        if case_id:
            # FR11a N16: a covert inquiry he does not know of is no case to him - never joined
            # silently (that would bypass _inquiry_block's lands rule and betray it); the old way
            import justice_api as _ja_li
            if not _ja_li.case_view(conn, pid, je.case_of(conn, case_id))[0]:
                return om.start_look_into(conn, pid, deed_id, day_ord=day_ord)
        if not case_id:
            # crime-flow C1: belief-blind - a crime he holds in his lands, with no case or only an
            # unpressed grievance / a lapsed or unanswered one, becomes THE inquiry (open_inquiry
            # promotes the standing case). Outside his lands it keeps the old look_into below.
            d = deeds.get(conn, deed_id)
            h = deeds._one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                                 "(d:Deed {id: $d}) RETURN d.id", {"c": pid, "d": deed_id})
            if d and d.get("crime_key") and h and _in_lands(conn, pid, d):
                block = _inquiry_block(conn, pid, d, spy, om._fe()._load_state(conn), day_ord)
                if block:       # judged BEFORE the graph is touched: a refusal opens nothing
                    return {"ok": False, "reason": block}
                op = je.open_inquiry(conn, deed_id, investigator_cid=spy,
                                     opened_by=pid)
                if not op.get("ok"):
                    return {"ok": False, "reason": op.get("reason") or "that matter cannot be looked into"}
                case_id = op.get("case_id") or ""
        if case_id:
            res = start(conn, pid, case_id, spy, day_ord=day_ord)
            if res.get("ok"):
                res.setdefault("id", res.get("mission_id"))
                res.setdefault("deed_id", deed_id)
                res.setdefault("officer_cid", spy)
                res.setdefault("due_day", 0)
            return res
    return om.start_look_into(conn, pid, deed_id, day_ord=day_ord)


def post_look_into(body: dict):
    import sys
    from fastapi import HTTPException
    import justice_api
    conn = justice_api._conn
    if conn is None:
        m = sys.modules.get("main")
        conn = getattr(m, "conn", None) if m is not None else None
        if conn is not None:
            justice_api.configure(conn)
    if conn is None:
        raise HTTPException(status_code=503, detail="World database not initialized")
    pid = justice_api._player_id()
    if not pid:
        raise HTTPException(status_code=404, detail="Player character not found")
    deed_id = str((body or {}).get("deed_id") or "").strip()
    if not deed_id: raise HTTPException(status_code=400, detail="no deed named")
    wc = deeds.has_word_cols(conn)
    h = deeds._one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                         "RETURN coalesce(r.via, '')" + (", coalesce(r.belief, '')" if wc else ", ''"), {"c": pid, "d": deed_id})
    if not h: raise HTTPException(status_code=400, detail="you do not hold that deed")
    d = deeds.get(conn, deed_id)
    if deeds.belief_of(h[0] or "", h[1] or "") == "certain" and not (d and d.get("crime_key")):
        raise HTTPException(status_code=400, detail="you are already certain of that deed")
    raw_c = justice_api._case_of_deed(conn, deed_id)
    kcase = justice_api.case_view(conn, pid, raw_c, namer=viewer_namer(conn, pid))[0] if raw_c else None
    if kcase and kcase.get("state") not in ("inquiry",) + _PROMOTABLE:
        raise HTTPException(status_code=400, detail="that matter is already before a court or done")
    from db import matter_post
    g = matter_post.order_gate(conn, pid, "look_into", {"deed_id": deed_id})
    if g is not None: return g
    res = look_into(conn, pid, deed_id)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("reason") or "cannot look into that deed")
    matter_post.clear_order_failure(conn, matter_post.order_key("look_into", {"deed_id": deed_id}))
    return {"ok": True, "id": res["id"], "mission_id": res["id"],
            "due_day": res["due_day"], "deed_id": res["deed_id"],
            "officer_cid": res["officer_cid"], "line": res.get("line") or ""}


# ---------------------------------------------------------------------------
# POST /api/deeds/belief — the lord sets his own belief on a held deed (P5)
# ---------------------------------------------------------------------------

_PLAYER_BELIEFS = ("believed", "disbelieved", "heard")


def set_belief(conn, pid, deed_id, belief):
    """Set the player's own belief on a held deed (KNOWS_DEED).
    Returns (status_code, detail_or_payload): 400 on invalid belief, 404 when
    lacking KNOWS_DEED (indistinguishable from an unknown deed), 409 when
    held at first hand (via in deeds._CERTAIN_VIAS), else 200 {ok, belief}."""
    bel = str(belief or "").strip()
    if bel not in _PLAYER_BELIEFS:
        return 400, "belief must be believed, disbelieved, or heard"
    did = str(deed_id or "").strip()
    if not did or len(did) > 200:
        return 404, "no such deed"
    row = deeds._one(
        conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
              "(d:Deed {id: $d}) RETURN coalesce(r.via, '')",
        {"c": pid, "d": did})
    if not row:
        return 404, "no such deed"
    if not _markable(row[0] or ""):
        return 409, "You know it at first hand."
    deeds.set_belief(conn, pid, did, bel)
    try:
        from db import matters
        matters.bump_epoch()
    except Exception as exc:
        print(f"[matters] epoch bump skipped: {exc}")
    return 200, {"ok": True, "belief": bel}


def post_belief(body: dict):
    import sys
    from fastapi import HTTPException
    import justice_api
    conn = justice_api._conn
    if conn is None:
        m = sys.modules.get("main")
        conn = getattr(m, "conn", None) if m is not None else None
        if conn is not None:
            justice_api.configure(conn)
    if conn is None:
        raise HTTPException(status_code=503, detail="World database not initialized")
    pid = justice_api._player_id()
    if not pid:
        raise HTTPException(status_code=404, detail="Player character not found")
    b = body or {}
    code, res = set_belief(conn, pid, b.get("deed_id"), b.get("belief"))
    if code != 200:
        raise HTTPException(status_code=code, detail=res)
    return res


# ---------------------------------------------------------------------------
# GET /api/deeds/kinds — the tales the lord may spread ("Spread word that…")
# ---------------------------------------------------------------------------

_PLANT_SLOTS = ("year", "actor", "place", "what")
# a rumour has no particulars to fill {what} with: a finished building is a real
# work the lord's own week_step mints (bugs/triaged/20261120-124656-...-a-building-to-be-a)
_UNPLANTABLE = frozenset({"work_built"})


def plantable_kinds():
    """Every catalogue kind the lord may plant as a rumour (no limits — user,
    10-26: "let's see what happens"): it has a doer and a line to render.
    `second_role` is the other soul the line names ('' when it names none) —
    the client offers a second picker for it, and an empty pick renders as
    "someone" (rumours.second_role_of is the role the chip mints)."""
    import re
    from db import deed_catalog as dc
    from db import rumours
    out = []
    for k, sp in dc.CATALOG.items():
        if not sp.render_line or "actor" not in (sp.roles or ("actor",)):
            continue
        if k in _UNPLANTABLE:
            continue
        first = sp.render_line.split("||")[0]
        named = [m for m in re.findall(r"\{(\w+)\}", first)
                 if m not in _PLANT_SLOTS]
        out.append({"kind": k, "label": kind_label(k), "family": sp.family,
                    "shame": bool(sp.shame),
                    "second_role": rumours.second_role_of(k) if named else ""})
    out.sort(key=lambda r: (not r["shame"], r["label"].lower()))
    return out


def get_kinds():
    return {"kinds": plantable_kinds()}
