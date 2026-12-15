"""word_spread.py - THE WORD: deed knowledge spreads by rules (deed reactions P4).

User, 2026-10-21: "I don't like omniscience in the game, so if a deed is public,
it should spread ... Rebuild [gossip] from scratch instead of retrofitting a very
old system."

A NEW, deed-only system. The old NPC-to-NPC rumour lane (drama_engine's
mechanical_chats / RUMOR_TOPIC_ODDS, shut since 2026-09-03) is NOT revived and
nothing here touches rumours (KNOWS_RUMOR / EventNode): it spreads KNOWLEDGE OF
DEEDS (KNOWS_DEED) and nothing else. No LLM, no spoken line - rules and keyed
dice only.

THE DAILY PASS (daily_pass, on the day tick - tick_engine.run_day_passes)
  per settled place (a Fortification, Settlement or Village; a soul's place is
  the nearest such place above its location, walked up a CONTAINS parent dict
  built once - LOCATED_IN does not nest):
    * the souls there who can talk: living, five or over, not a prisoner, not on
      the road, not the player;
    * the FRESH deeds they know (no older than matters.DEED_NEWS_DAYS), ONE
      batched query for the whole pass;
    * each teller talks to a few souls a day (PARTNERS_PER_DAY, picked by keyed
      hash - a private deed is told only among the teller's INTIMATES: spouse,
      close kin, a friend, a lover); a partner who does not know the deed hears
      it with probability  base(publicity) x juiciness x freshness x teller x
      wronged;
    * 'secret' (a secret kind, or a public kind carrying the fact 'secret' -
      deed_record._kept_secret) is NEVER told.
  Caps: MAX_PER_DEED_PLACE new hearers per deed per place per day, MAX_PER_PASS
  overall. Hearers are taught through deeds.learn(..., "told") - the one door -
  and so react as they do for any told deed. Never the PLAYER directly.
  The pass reads a SNAPSHOT: someone who heard a deed today tells it tomorrow.

THE LORD'S HOUSEHOLD  when the pass teaches a deed to a soul in the player's own
  place and the player does not know it, the juiciest such deed goes to
  word.send_word (scope household, a servant bearer) as FACTS - at most one a
  day. The servant says it in their own words; no line is written here.

CARRIERS  a courier landing (post_engine.on_rider_arrival), a travelling noble
  arriving (noble_travel.on_arrival) passes up to CARRIER_DEEDS fresh PUBLIC
  deeds THEY know to up to CARRIER_HEARERS souls at the destination (carry).
  Nothing crosses from one place to another any other way. (Merchant trains have
  no rider soul - merchant_travel's train char_id is its own, not a person - so
  there is nothing to carry; recorded in docs/OPEN_ITEMS.md.)

TRAITS that move a teller's odds, each cited:
  Gregarious - needs.py:187 (the social drain), annals.py _FRIEND_UP; up.
  Drunkard   - backend/prompt_ring/prompt_12.txt Visible Traits; loose tongue, up.
  Shy        - feel_words.READ_SHOWN_BY_OTHER, annals _FRIEND_DOWN; down.
  Deceitful  - feel_words.READ_SHOWN_BY_OTHER (the guarded); down.
  Paranoid   - council_door_probe / drama_engine trait vocabulary; down.
  Honest (prompt_ring prompt_12) is left neutral: honest about what, to whom,
  is a different dial.

THE SPAN / JUMPS: Span days spread too (no word to the lord); missed days replay (CATCHUP_DAYS). A soul who only glimpsed a deed (saw_unknown) never tells it.
TOWN KIN: a private deed reaches a teller's intimates in the same county at TOWN_KIN_ODDS.

Kuzu laws held: every query prepared WITH params, no CONTAINS in Cypher (walked
in Python), set differences in Python, deterministic keyed hashes (never
random), one batched read per pass, nothing written but through deeds.learn /
word.send_word.
"""
import datetime
import zlib

# ---- the dials ---------------------------------------------------------------
BASE_ODDS = {"public": 0.30, "private": 0.12, "secret": 0.06}
PARTNERS_PER_DAY = 5          # souls a teller talks to in a day
MAX_PER_DEED_PLACE = 6        # new hearers per deed per place per day
MAX_PER_PASS = 400            # new learnings per daily pass
WRONGED_LAST = 0.25           # the victim / betrayed spouse hears at x0.25
DOER_HUSH = 0.2               # a doer of a SHAMEFUL deed rarely broadcasts it
HOP_PENALTY = 0.1             # a teller at hop >= 3 passes on at x0.1
HOP_LIMIT = 3                 # hops threshold where HOP_PENALTY applies
SECRET_TRUST_MIN = 50         # minimum TRUST_OF for telling a secret to an intimate
ODDS_CAP = 0.9
SHAME_MULT = 1.5
TELLER_TRAIT = {"Gregarious": 1.5, "Drunkard": 1.25,
                "Shy": 0.6, "Deceitful": 0.85, "Paranoid": 0.7}
TELLER_MULT_MIN, TELLER_MULT_MAX = 0.4, 2.0
CARRIER_DEEDS = 3
CARRIER_HEARERS = 4
MIN_TALKING_AGE = 5           # infants do not carry or take word
TALE_MAKER_FACTOR = 0.6       # CASES C5g-2b: a deliberate tale's MAKER whispers it to hall souls he knows (not only intimates) at the private odds times this
TOWN_KIN_ODDS = 0.5           # a private deed told to kin in town: odds factor
CATCHUP_DAYS = 30             # missed days a late pass replays, at most

_PLACE_TYPES = ("Fortification", "Settlement", "Village")
_last_day = {"conn": None, "day": 0}


def _h01(key):
    """Deterministic 0..1 from a string key (drama_engine.h01's recipe)."""
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _news_days():
    try:
        from db import matters
        return int(matters.DEED_NEWS_DAYS)
    except Exception:
        return 90


# ---------------------------------------------------------------------------
# The world, read once
# ---------------------------------------------------------------------------

def _age_years(dob, today):
    if not dob:
        return 30
    try:
        return today.year - dob.year - ((today.month, today.day)
                                        < (dob.month, dob.day))
    except Exception:
        return 30


class _Snapshot:
    """Who is where, as of the pass. places: place_id -> sorted talking souls;
    place_of_soul; traits; the player."""

    def __init__(self, conn, day_ord, travelling=()):
        self.pid = ""
        try:
            from db import word
            self.pid = word._player(conn) or ""
        except Exception:
            pass
        today = datetime.date.fromordinal(int(day_ord))
        # CONTAINS parent dict (child -> first parent by id); LOCATED_IN does
        # not nest, so a soul's place is found by walking up this.
        self.parent = {}
        for p, c in _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                                "(c:LocationNode) RETURN p.id, c.id "
                                "ORDER BY p.id, c.id"):
            self.parent.setdefault(c, p)
        self.is_place = {r[0] for r in _rows(
            conn, "MATCH (l:LocationNode) WHERE l.type IN $t RETURN l.id",
            {"t": list(_PLACE_TYPES)})}
        is_county = {r[0] for r in _rows(
            conn, "MATCH (l:LocationNode) WHERE l.type = 'County' RETURN l.id")}
        prisoners, self.guarded = set(), set()
        try:
            from db import dungeon as _dg_ws
            prisoners = set(_dg_ws.celled_cids(conn) or ())
            self.guarded = {c for c in (_dg_ws.house_arrest_cids(conn) or ()) if _dg_ws.is_guarded(conn, c)}
        except Exception:
            try:
                prisoners = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(t:TitleNode) RETURN c.id")}
            except Exception: pass
        away = set(travelling or ())
        self.county_of = {}        # place -> its county (the town kin's road)
        self.county_souls = {}     # county -> set of talking souls in it
        self.place_of_soul = {}
        self.traits = {}
        self.places = {}
        memo = {}
        for cid, loc, dob, is_player, vis, hid in _rows(
                conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                      "WHERE NOT coalesce(c.is_dead, false) "
                      "AND NOT coalesce(c.is_placeholder, false) "
                      "RETURN c.id, l.id, c.dob, 'Player' IN c.roles, "
                      "c.visible_traits, c.hidden_traits "
                      "ORDER BY c.id"):
            if cid in self.place_of_soul:
                continue
            place = self._up(loc, memo)
            if not place:
                continue
            self.place_of_soul[cid] = place
            self.traits[cid] = set((vis or []) + (hid or []))
            if is_player or cid == self.pid:
                continue
            if cid in prisoners or cid in away:
                continue
            if _age_years(dob, today) < MIN_TALKING_AGE:
                continue
            self.places.setdefault(place, []).append(cid)
        for place, members in self.places.items():
            cty = self._county(place, is_county)
            if cty:
                self.county_of[place] = cty
                self.county_souls.setdefault(cty, set()).update(members)
        self.known_souls = {}      # cid -> set of cids (HAS_MET or KNOWS_NAME either way)
        self.knows_name = set()    # directed (knower, subject) KNOWS_NAME pairs
        self.opinion = {}          # (teller, target) -> score
        self.trust = {}            # (teller, target) -> score
        self.fear = {}             # (teller, target) -> score
        in_play = sorted({c for ms in self.places.values() for c in ms})
        if in_play:
            try:
                for a, b in _rows(
                        conn, "MATCH (a:Character)-[:HAS_MET]->(b:Character) "
                              "WHERE a.id IN $ids RETURN a.id, b.id",
                        {"ids": in_play}):
                    if a and b and a != b:
                        self.known_souls.setdefault(a, set()).add(b)
                        self.known_souls.setdefault(b, set()).add(a)
            except Exception:
                pass
            try:
                for a, b in _rows(
                        conn, "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
                              "WHERE a.id IN $ids RETURN a.id, b.id",
                        {"ids": in_play}):
                    if a and b and a != b:
                        self.knows_name.add((a, b))
                        self.known_souls.setdefault(a, set()).add(b)
                        self.known_souls.setdefault(b, set()).add(a)
            except Exception:
                pass

    def load_regard(self, conn, tellers):
        ids = sorted({c for c in (tellers or ()) if c})
        if not ids:
            return
        for attr, rel, both in (("opinion", "OPINION_OF", True),
                                ("trust", "TRUST_OF", False),
                                ("fear", "FEAR_OF", False)):
            dest = getattr(self, attr)
            where = ("WHERE a.id IN $ids OR b.id IN $ids"
                     if both else "WHERE a.id IN $ids")
            try:
                for a, b, sc in _rows(
                        conn,
                        f"MATCH (a:Character)-[r:{rel}]->(b:Character) "
                        f"{where} RETURN a.id, b.id, r.score",
                        {"ids": ids}):
                    if a and b and sc is not None and (a, b) not in dest:
                        dest[(a, b)] = int(sc)
            except Exception:
                pass

    def _county(self, place, is_county):
        cur = place
        for _hop in range(8):
            cur = self.parent.get(cur, "")
            if not cur:
                return ""
            if cur in is_county:
                return cur
        return ""

    def _up(self, loc, memo):
        if loc in memo:
            return memo[loc]
        cur, seen = loc, []
        out = ""
        for _hop in range(8):
            if not cur:
                break
            if cur in memo:
                out = memo[cur]
                break
            seen.append(cur)
            if cur in self.is_place:
                out = cur
                break
            cur = self.parent.get(cur, "")
        for s in seen:
            memo[s] = out
        return out


class _Ties:
    """Intimates, read once and lazily: spouses, friends, lovers, close kin
    (parent / child / sibling). household_generator._close_kin is the single
    pair test; this is the same three patterns for the whole world in a
    handful of queries (read, never edited)."""

    def __init__(self, conn):
        self.spouse = {}
        self.near = {}
        for a, b in self._edges(conn, "MARRIED_TO"):
            self.spouse.setdefault(a, set()).add(b)
            self.spouse.setdefault(b, set()).add(a)
        for table in ("IS_FRIEND", "IS_LOVER", "CONCUBINE_OF"):
            for a, b in self._edges(conn, table):
                self.near.setdefault(a, set()).add(b)
                self.near.setdefault(b, set()).add(a)
        kids = {}
        for p, c in self._edges(conn, "IS_PARENT_OF"):
            kids.setdefault(p, set()).add(c)
        for c, p in self._edges(conn, "IS_CHILD_OF"):
            kids.setdefault(p, set()).add(c)
        for p, cs in kids.items():
            for c in cs:
                self.near.setdefault(p, set()).add(c)
                self.near.setdefault(c, set()).add(p)
                for s in cs:
                    if s != c:
                        self.near.setdefault(c, set()).add(s)

    @staticmethod
    def _edges(conn, table):
        try:
            return [(a, b) for a, b in _rows(
                conn, f"MATCH (a:Character)-[:{table}]->(b:Character) "
                      "RETURN a.id, b.id ORDER BY a.id, b.id") if a != b]
        except Exception:
            return []

    def intimates(self, cid):
        return self.near.get(cid, set()) | self.spouse.get(cid, set())


# ---------------------------------------------------------------------------
# The fresh deeds
# ---------------------------------------------------------------------------

_DEED_Q_BASE = ("MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                "WHERE d.minute >= $lo AND d.minute <= $hi "
                "AND coalesce(r.minute, 0) <= $hi "     # crime-flow H: none tells what he has not yet learned
                "AND coalesce(d.part_of, '') = '' AND d.kind <> 'testified' "   # testimony travels by ears only
                "AND NOT (d.kind = 'unjust_arrest' AND coalesce(d.absolved, false) = true) "
                "RETURN c.id, d.id, d.kind, d.minute, d.severity, d.facts, "
                "d.victim_id, d.crime_key, d.origin, d.place_id, d.fort_id, "
                "d.ongoing, r.via, r.minute")
_DEED_Q = (_DEED_Q_BASE
           + ", r.hops, r.sources, r.belief, r.hushed_by ORDER BY d.id, c.id")
_DEED_Q_STANCE = (_DEED_Q_BASE
                  + ", r.hops, r.sources, r.belief, r.hushed_by, r.stance "
                  "ORDER BY d.id, c.id")
_DEED_Q_OLD = _DEED_Q_BASE + " ORDER BY d.id, c.id"


def _deed_fresh_days(deed):
    sev = int((deed or {}).get("severity") or 0)
    scale = max(0.5, min(2.5, sev / 4.0))
    return _news_days() * scale


def _fresh(conn, day_start, day_end, edges_out=None):
    """({did: deed dict}, {did: set(knowers)}, {did: set(tellers)}) for every
    deed inside the news window (up to the END of the day passed - a deed
    minted at noon is news by evening) that somebody knows - one query.
    A TELLER is a knower who may talk of it today: not one who saw it and
    could not tell who did it ('saw_unknown' - telling it 'told' would unmask
    the doer), and not one who was TOLD it today (a pass reopened on the same
    day must not double the caps)."""
    from db import deeds
    wc = deeds.has_word_cols(conn)
    sc = wc and deeds.has_stance_cols(conn)
    lo = int(int(day_start) - _news_days() * 2.5 * 1440)
    deeds_by, knowers, tellers = {}, {}, {}
    stale = set()
    hidden_open = {}
    q = _DEED_Q_STANCE if sc else (_DEED_Q if wc else _DEED_Q_OLD)
    for row in _rows(conn, q, {"lo": lo, "hi": int(day_end)}):
        (cid, did, kind, minute, sev, facts, victim, crime, origin, place,
         fort, ongoing, via, rmin) = row[:14]
        if did in stale:
            continue
        if did not in deeds_by:
            d = {
                "id": did, "kind": kind or "", "minute": int(minute or 0),
                "severity": int(sev or 0),
                "facts": [f for f in (facts or "").split(",") if f],
                "victim_id": victim or "", "crime_key": crime or "",
                "origin": origin or "", "place_id": place or "",
                "fort_id": fort or "", "ongoing": bool(ongoing)}
            if d["minute"] < int(day_start) - _deed_fresh_days(d) * 1440:
                stale.add(did)
                continue
            deeds_by[did] = d
        if wc:
            hops = int(row[14] or 0)
            raw_srcs = row[15] or ""
            raw_bel = row[16] or ""
            hushed_by = row[17] or ""
            stance = (row[18] or "") if sc else ""
        else:
            hops, raw_srcs, raw_bel, hushed_by, stance = 0, "", "", "", ""
        bel = deeds.belief_of(via or "", raw_bel)
        srcs = {s for s in raw_srcs.split(",") if s}
        if edges_out is not None:
            edges_out[(did, cid)] = {
                "via": via or "",
                "minute": int(rmin or 0),
                "hops": hops,
                "sources": srcs,
                "belief": bel,
                "hushed_by": hushed_by,
                "stance": stance,
            }
        knowers.setdefault(did, set()).add(cid)
        if did.startswith("deed_opening_") and _opening_dark(conn, hidden_open):
            continue                # crime-flow FR1: an opening crime not yet brought is told by no one
        if (via or "") == "did" and did.startswith(_OPENING_WHODUNNITS):
            continue                # crime-flow FR8b (O5): the whodunnit's secret doer never tells it
        if (via or "") in ("saw_unknown", "told_unknown", "pieced_unknown"):
            continue
        if bel == "disbelieved":
            continue
        if (via or "") == "told" and int(rmin or 0) >= int(day_start):
            continue
        tellers.setdefault(did, set()).add(cid)
    return deeds_by, knowers, tellers


# crime-flow FR8b (O5): the opening whodunnits - their doer is found by inquiry, never by gossip
# (DOER_HUSH stays as it is for every other deed)
_OPENING_WHODUNNITS = ("deed_opening_chest_", "deed_opening_strongbox_", "deed_opening_chamber_")


def _opening_dark(conn, memo):
    """Is the opening crime still unsurfaced (opening_hook.is_surfaced)? Read once per pass."""
    if "v" not in memo:
        try:
            from db import opening_hook
            memo["v"] = not opening_hook.is_surfaced(opening_hook._player_county_blob(conn)[2])
        except Exception:
            memo["v"] = False
    return memo["v"]


def _publicity(deed):
    """'public' | 'private' | 'secret' | '' (no catalogue spec: not spread)."""
    from db import deed_catalog, deed_record
    spec = deed_catalog.CATALOG.get(deed.get("kind") or "")
    if spec is None:
        return ""
    if spec.publicity == "secret" or deed_record._kept_secret(deed):
        return "secret"
    return spec.publicity or "private"


def _is_crime_side(deed, pub, shameful):
    """Crime side = the deed has a crime_key, OR its catalogue kind is shame,
    OR its publicity is secret (plus shameful deeds by fact/origin)."""
    from db import deed_catalog
    if deed.get("crime_key") or shameful or pub == "secret":
        return True
    spec = deed_catalog.CATALOG.get(deed.get("kind") or "")
    return bool(spec and spec.shame)


def _salience(deed):
    from db import deed_catalog
    spec = deed_catalog.CATALOG.get(deed.get("kind") or "")
    return int(getattr(spec, "salience", 0) or 0)


def _juicy(deed, shameful):
    return (1.0 + max(0, int(deed.get("severity") or 0)) / 10.0) \
        * (SHAME_MULT if shameful else 1.0)


def _fresh_mult(deed, now_min):
    age_days = (int(now_min) - int(deed.get("minute") or 0)) / 1440.0
    fd = float(_deed_fresh_days(deed))
    if fd <= 0:
        return 0.0
    return max(0.0, min(1.0, 1.0 - age_days / fd))


def _feel_for(deed, shameful=None):
    """How a hearer's heart is moved: life_deeds.know's rule, widened to the
    crimes and statecraft the old default (feel=True) always moved - a feast
    heard of moves no heart; a regard / shameful / statecraft kind does; a kind
    that only says something about CHARACTER is felt for esteem alone."""
    from db import deed_catalog, deeds, virtues
    kind = deed.get("kind") or ""
    if kind == "bound_over":        # cases C5h: the household's regard moves (the -4 is deeds.react's own)
        return True
    spec = deed_catalog.CATALOG.get(kind)
    if spec is not None and (spec.regard or spec.shame
                             or spec.family == "statecraft"):
        return True
    if shameful is None:
        shameful = deeds.is_shameful(deed)
    if shameful:
        return True
    if not deed.get("rumour") and kind in virtues.DEED_VIRTUES_LIVE:
        return "esteem"
    return False


def _teller_mult(traits):
    m = 1.0
    for t in traits or ():
        m *= TELLER_TRAIT.get(t, 1.0)
    return max(TELLER_MULT_MIN, min(TELLER_MULT_MAX, m))


def _wronged(deed, doers, ties):
    """The victim and a betrayed spouse (an intimacy with married_other): the
    souls a shameful deed wrongs, who hear of it LAST."""
    out = set()
    if deed.get("victim_id"):
        out.add(deed["victim_id"])
    if "married_other" in (deed.get("facts") or []):
        for d in doers:
            out |= ties.spouse.get(d, set())
        out -= set(doers)
    return out


def _odds_terms(deed, pub, crime, shame, teller, hearer, now_min=0, *,
                doer_list=(), wronged=(), t_hops=0, hushed_by="",
                teller_traits=(), fear_map=None, opinion_map=None,
                fac=1.0, fresh=None):
    """Pure telling-odds formula shared by `_spread` and `tell_odds`."""
    if hushed_by or hearer in doer_list:
        return 0.0
    base = BASE_ODDS.get(pub, 0.0)
    if fresh is None:
        fresh = _fresh_mult(deed, now_min)
    if base <= 0 or fresh <= 0:
        return 0.0
    hop_term = HOP_PENALTY if int(t_hops or 0) >= HOP_LIMIT else 1.0
    if crime:
        shame_term = SHAME_MULT if shame else 1.0
        trait_term = _teller_mult(teller_traits)
        doer_hush = DOER_HUSH if teller in doer_list else 1.0
        if doer_list:
            fmap = fear_map or {}
            omap = opinion_map or {}
            fear_val = max(0, max(fmap.get((teller, d), 0) for d in doer_list))
            fear_term = 1.0 - min(fear_val, 100) / 150.0
            ops = [omap.get((teller, d), 0) for d in doer_list]
            op_val = max(ops, key=lambda x: (abs(x), -x))
            op_term = max(0.4, min(1.6, 1.0 - op_val / 150.0))
        else:
            fear_term = 1.0
            op_term = 1.0
        mult = (base * shame_term * fresh * trait_term * doer_hush
                * fear_term * op_term * hop_term)
    else:
        mult = base * fresh * hop_term
    p = mult * fac * (WRONGED_LAST if (crime and hearer in wronged) else 1.0)
    p = min(ODDS_CAP, p)
    return p if p > 0 else 0.0


def _knows_each_other(conn, a, b):
    if not a or not b or a == b:
        return False
    for rel in ("HAS_MET", "KNOWS_NAME"):
        if _rows(conn,
                 f"MATCH (x:Character)-[r:{rel}]->(y:Character) "
                 "WHERE (x.id = $a AND y.id = $b) "
                 "OR (x.id = $b AND y.id = $a) "
                 "RETURN x.id ORDER BY x.id LIMIT 1",
                 {"a": a, "b": b}):
            return True
    return False


def _is_intimate(conn, a, b):
    if not a or not b or a == b:
        return False
    for rel in ("MARRIED_TO", "IS_FRIEND", "IS_LOVER", "CONCUBINE_OF",
                "IS_PARENT_OF", "IS_CHILD_OF"):
        if _rows(conn,
                 f"MATCH (x:Character {{id: $a}})-[:{rel}]-(y:Character {{id: $b}}) "
                 "RETURN x.id ORDER BY x.id LIMIT 1",
                 {"a": a, "b": b}):
            return True
    pa = ({r[0] for r in _rows(
        conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
              "RETURN p.id", {"c": a})}
        | {r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(p:Character) "
                  "RETURN p.id", {"c": a})})
    if not pa:
        return False
    pb = ({r[0] for r in _rows(
        conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
              "RETURN p.id", {"c": b})}
        | {r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(p:Character) "
                  "RETURN p.id", {"c": b})})
    return bool(pa & pb)


def _tale_makers(conn, dids):
    """{deed id: maker cid} for the deliberate tales (rumour_origin invented / planted) among `dids`."""
    ids = sorted({d for d in dids if d})
    if not ids:
        return {}
    return {r[0]: r[1] for r in _rows(
        conn, "MATCH (d:Deed) WHERE d.id IN $ids AND coalesce(d.rumour, false) = true "
              "AND coalesce(d.rumour_origin, '') IN ['invented', 'planted'] "
              "RETURN d.id, d.rumour_by ORDER BY d.id", {"ids": ids}) if r[1]}


def _same_room(conn, a, b):
    """Do two souls stand in the same room (the hall)?"""
    ra = {r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                                    "RETURN l.id ORDER BY l.id", {"c": a})}
    return bool(ra) and bool(_rows(
        conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids "
              "RETURN l.id ORDER BY l.id LIMIT 1", {"c": b, "ids": sorted(ra)}))


def tell_odds(conn, teller, hearer, deed_id, now_min) -> float:
    """The telling odds `_spread` uses for one `(teller, hearer, deed_id)` at
    `now_min` (0.0 when `teller` may not tell `hearer`)."""
    from db import deeds
    if not teller or not hearer or teller == hearer or not deed_id:
        return 0.0
    wc = deeds.has_word_cols(conn)
    q = ("MATCH (c:Character {id: $t})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
         "WHERE coalesce(d.part_of, '') = '' "
         "AND NOT (d.kind = 'unjust_arrest' AND coalesce(d.absolved, false) = true) "
         "RETURN d.id, d.kind, d.minute, d.severity, d.facts, "
         "d.victim_id, d.crime_key, d.origin, d.place_id, d.fort_id, "
         "d.ongoing, r.via"
         + (", r.hops, r.belief, r.hushed_by" if wc else ""))
    rows = _rows(conn, q, {"t": teller, "d": deed_id})
    if not rows:
        return 0.0
    row = rows[0]
    (did, kind, minute, sev, facts, victim, crime_key, origin, place,
     fort, ongoing, via) = row[:12]
    if wc:
        t_hops = int(row[12] or 0)
        raw_bel = row[13] or ""
        hushed_by = row[14] or ""
    else:
        t_hops, raw_bel, hushed_by = 0, "", ""
    if (via or "") in ("saw_unknown", "told_unknown", "pieced_unknown") or hushed_by:
        return 0.0
    if (via or "") == "did" and str(did or "").startswith(_OPENING_WHODUNNITS):
        return 0.0              # crime-flow FR8b (O5): the whodunnit's secret doer never tells it
    if deeds.belief_of(via or "", raw_bel) == "disbelieved":
        return 0.0
    deed = {
        "id": did, "kind": kind or "", "minute": int(minute or 0),
        "severity": int(sev or 0),
        "facts": [f for f in (facts or "").split(",") if f],
        "victim_id": victim or "", "crime_key": crime_key or "",
        "origin": origin or "", "place_id": place or "",
        "fort_id": fort or "", "ongoing": bool(ongoing)}
    pub = _publicity(deed)
    if pub not in ("public", "private", "secret"):
        return 0.0
    fresh = _fresh_mult(deed, now_min)
    if fresh <= 0:
        return 0.0
    inv = deeds.cast_bulk(conn, [deed_id]).get(deed_id, [])
    doer_list = [c for c, r in inv if r in ("actor", "partner", "turner")]
    if hearer in doer_list:
        return 0.0
    if not _knows_each_other(conn, teller, hearer):
        return 0.0
    maker_fac = 1.0
    if pub in ("private", "secret"):
        if not _is_intimate(conn, teller, hearer):
            # the MAKER of a deliberate tale may whisper it to a hall soul he knows (C5g-2b)
            if (_tale_makers(conn, [deed_id]).get(deed_id) == teller
                    and _same_room(conn, teller, hearer)):
                pub, maker_fac = "private", TALE_MAKER_FACTOR
            else:
                return 0.0
        if pub == "secret":
            t_rows = _rows(
                conn,
                "MATCH (a:Character {id: $a})-[r:TRUST_OF]->"
                "(b:Character {id: $b}) RETURN r.score "
                "ORDER BY r.score DESC LIMIT 1",
                {"a": teller, "b": hearer})
            trust_sc = (int(t_rows[0][0] or 0)
                        if (t_rows and t_rows[0][0] is not None) else 0)
            if trust_sc < SECRET_TRUST_MIN:
                return 0.0
    shameful = deeds.is_shameful(deed)
    crime = _is_crime_side(deed, pub, shameful)
    teller_traits = set()
    fear_map, opinion_map = {}, {}
    wr = set()
    if crime:
        t_row = _rows(conn,
                      "MATCH (c:Character {id: $c}) "
                      "RETURN c.visible_traits, c.hidden_traits",
                      {"c": teller})
        if t_row:
            teller_traits = set((t_row[0][0] or []) + (t_row[0][1] or []))
        if doer_list:
            for rel, dest in (("FEAR_OF", fear_map),
                              ("OPINION_OF", opinion_map)):
                for b, sc in _rows(
                        conn,
                        f"MATCH (a:Character {{id: $a}})-[r:{rel}]->"
                        "(b:Character) WHERE b.id IN $ids "
                        "RETURN b.id, r.score",
                        {"a": teller, "ids": list(doer_list)}):
                    if b and sc is not None and (teller, b) not in dest:
                        dest[(teller, b)] = int(sc)
        if deed.get("victim_id"):
            wr.add(deed["victim_id"])
        if "married_other" in (deed.get("facts") or []) and doer_list:
            for _a, b in _rows(
                    conn,
                    "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) "
                    "WHERE a.id IN $ids RETURN a.id, b.id",
                    {"ids": list(doer_list)}):
                if b:
                    wr.add(b)
            wr -= set(doer_list)
    return _odds_terms(
        deed, pub, crime, shameful, teller, hearer, now_min,
        doer_list=doer_list, wronged=wr, t_hops=t_hops,
        hushed_by=hushed_by, teller_traits=teller_traits,
        fear_map=fear_map, opinion_map=opinion_map,
        fac=maker_fac, fresh=fresh)


def _shift_stance(h_stance, t_stance, opinion):
    """Tilt `h_stance` one band toward `t_stance` when `opinion >= 40`, or one
    band away when `opinion <= -40`, using `deeds.ONLOOKER_STANCES` /
    `deeds.PARTY_STANCES`."""
    from db import deeds
    if not h_stance or not t_stance:
        return h_stance or ""
    op = int(opinion or 0)
    if -40 < op < 40:
        return h_stance
    # Grief and a victim's grievance sit OFF the ladders: a friend's view of
    # the news does not talk a widow out of mourning or a wronged soul out of
    # the wrong (orchestrator, W2b audit).
    if h_stance in ("grieving", "aggrieved"):
        return h_stance
    if h_stance in deeds.ONLOOKER_STANCES:
        bands = deeds.ONLOOKER_STANCES[:3]
        h_idx = bands.index(h_stance) if h_stance in bands else len(bands) - 1
        if t_stance in bands:
            t_idx = bands.index(t_stance)
        elif t_stance in ("glad", "dutiful", "approving"):
            t_idx = 0
        elif t_stance == "neutral":
            t_idx = 1
        else:
            t_idx = len(bands) - 1
    elif h_stance in deeds.PARTY_STANCES:
        bands = deeds.PARTY_STANCES[:5]
        h_idx = bands.index(h_stance) if h_stance in bands else len(bands) - 1
        if t_stance in bands:
            t_idx = bands.index(t_stance)
        elif t_stance == "approving":
            t_idx = 0
        elif t_stance == "neutral":
            t_idx = 2
        else:
            t_idx = len(bands) - 1
    else:
        return h_stance
    if op >= 40:
        if t_idx > h_idx:
            new_idx = h_idx + 1
        elif t_idx < h_idx:
            new_idx = h_idx - 1
        else:
            return h_stance
    else:
        if h_idx > t_idx:
            new_idx = h_idx + 1
        elif h_idx < t_idx:
            new_idx = h_idx - 1
        elif t_idx == 0:
            new_idx = h_idx + 1
        elif t_idx == len(bands) - 1:
            new_idx = h_idx - 1
        else:
            return h_stance
    new_idx = max(0, min(len(bands) - 1, new_idx))
    if new_idx == h_idx:
        return h_stance
    return bands[new_idx]


def _ride_stance(conn, hearer, did, t_stance, h_stance, opinion, now_min):
    """Apply the stance tilt on a new learning when the teller holds a stance
    and the hearer's opinion of the teller is >= 40 or <= -40."""
    from db import deeds
    if not t_stance or (-40 < int(opinion or 0) < 40):
        return
    cur = h_stance or (deeds.stance_of(conn, hearer, did).get("stance") or "")
    if not cur:
        return
    nxt = _shift_stance(cur, t_stance, opinion)
    if nxt and nxt != cur:
        deeds.restance(conn, hearer, did, nxt, why="told", by="rule",
                       minute=now_min)


def _queue_cast_names(hearer, cast_rows, knows_name, name_todo):
    from db import name_knowledge as nk
    for cast_cid, _r in cast_rows or ():
        if (cast_cid and cast_cid != hearer
                and (hearer, cast_cid) not in knows_name
                and not nk.is_masked(hearer, cast_cid)):
            knows_name.add((hearer, cast_cid))
            name_todo.append({"a": hearer, "b": cast_cid})


def _flush_names(conn, name_todo, now_min):
    if not name_todo:
        return
    from db import name_knowledge as nk
    nk.ensure_schema(conn)
    chunk = 1000
    for i in range(0, len(name_todo), chunk):
        batch = name_todo[i:i + chunk]
        try:
            conn.execute(
                "UNWIND $rows AS r "
                "MATCH (a:Character {id: r.a}), (b:Character {id: r.b}) "
                "CREATE (a)-[:KNOWS_NAME {via: 'told', "
                "learned_minute: $m}]->(b)",
                {"rows": batch, "m": int(now_min)})
        except Exception:
            for r in batch:
                nk.ensure_knows_name(conn, r["a"], r["b"], "told",
                                     int(now_min))


def _ran_today(conn, day_ord):
    """A pass already taught someone on this day (the world was reopened):
    its learnings are stamped exactly at the day's first minute."""
    try:
        return bool(_rows(
            conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                  "WHERE r.via = 'told' AND r.minute = $m "
                  "RETURN c.id LIMIT 1", {"m": int(day_ord) * 1440}))
    except Exception:
        return False


_lapsed_husher = {}   # (knower_cid, deed_id) -> old husher cid


def lapse_hushes(conn, day_ord):
    """Lapse hushes whose regard no longer holds (ONE batched read of hushed
    KNOWS_DEED rows + the regard they need): 'threatened' (and reserved 'steel')
    holds while FEAR_OF >= 40; 'asked' and 'paid' hold while OPINION_OF >= 0.
    When it no longer holds, clear `hushed_by` and set `hush_how` =
    'lapsed:' + old how (keep `hush_day`)."""
    from db import deeds
    if not deeds.has_word_cols(conn):
        return 0
    rows = _rows(
        conn,
        "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
        "WHERE coalesce(r.hushed_by, '') <> '' "
        "RETURN c.id, d.id, r.hushed_by, coalesce(r.hush_how, '') "
        "ORDER BY c.id, d.id")
    if not rows:
        return 0
    fear_a, fear_b, op_a, op_b = set(), set(), set(), set()
    for cid, _did, husher, how in rows:
        if not cid or not husher:
            continue
        old_how = (how or "asked").split(":", 1)[-1] \
            if (how or "").startswith("lapsed:") else (how or "asked")
        if old_how == "seal":
            continue
        if old_how in ("threatened", "steel"):
            fear_a.add(cid)
            fear_b.add(husher)
        else:
            op_a.add(cid)
            op_b.add(husher)
    fear_map, op_map = {}, {}
    if fear_a and fear_b:
        try:
            for a, b, sc in _rows(
                    conn,
                    "MATCH (a:Character)-[r:FEAR_OF]->(b:Character) "
                    "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id, r.score",
                    {"a": sorted(fear_a), "b": sorted(fear_b)}):
                if a and b and sc is not None and (a, b) not in fear_map:
                    fear_map[(a, b)] = int(sc)
        except Exception:
            pass
    if op_a and op_b:
        try:
            for a, b, sc in _rows(
                    conn,
                    "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) "
                    "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id, r.score",
                    {"a": sorted(op_a), "b": sorted(op_b)}):
                if a and b and sc is not None and (a, b) not in op_map:
                    op_map[(a, b)] = int(sc)
        except Exception:
            pass
    todo = []
    for cid, did, husher, how in rows:
        if not cid or not did or not husher:
            continue
        old_how = (how or "asked").split(":", 1)[-1] \
            if (how or "").startswith("lapsed:") else (how or "asked")
        if old_how == "seal":
            continue
        if old_how in ("threatened", "steel"):
            holds = fear_map.get((cid, husher), 0) >= 40
        else:
            holds = op_map.get((cid, husher), 0) >= 0
        if not holds:
            _lapsed_husher[(cid, did)] = husher
            todo.append({"c": cid, "d": did, "how": f"lapsed:{old_how}"})
    if todo:
        try:
            conn.execute(
                "UNWIND $rows AS u "
                "MATCH (c:Character {id: u.c})-[r:KNOWS_DEED]->(d:Deed {id: u.d}) "
                "SET r.hushed_by = '', r.hush_how = u.how",
                {"rows": todo})
        except Exception:
            for u in todo:
                conn.execute(
                    "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                    "SET r.hushed_by = '', r.hush_how = $how",
                    u)
    return len(todo)


def on_told_by(conn, teller, deed_id, minute=None):
    """When a soul whose KNOWS_DEED of `deed_id` has `hush_how` starting
    'lapsed:' tells that deed, mint ONE `broken_confidence` deed (actor = the
    teller, victim = the old husher, ref_id = the deed id, deterministic id
    from teller + deed)."""
    if not teller or not deed_id:
        return None
    try:
        from db import deeds, drama_engine as de
        if not deeds.has_word_cols(conn):
            return None
        rows = _rows(
            conn,
            "MATCH (c:Character {id: $t})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "RETURN coalesce(r.hush_how, ''), coalesce(r.hushed_by, ''), "
            "coalesce(d.place_id, '')",
            {"t": teller, "d": deed_id})
        if not rows:
            return None
        how = rows[0][0] or ""
        hushed_by = rows[0][1] or ""
        place_id = rows[0][2] or ""
        if not how.startswith("lapsed:"):
            return None
        parts = how.split(":", 2)
        husher = (parts[2] if len(parts) > 2 and parts[2] else "") \
            or _lapsed_husher.get((teller, deed_id), "") \
            or hushed_by
        if not husher:
            inv = deeds.cast_bulk(conn, [deed_id]).get(deed_id, ())
            for cid, role in inv:
                if role in ("actor", "partner", "turner") and cid and cid != teller:
                    husher = cid
                    break
        if not husher:
            try:
                from db import word
                pid = word._player(conn) or ""
                if pid and pid != teller:
                    husher = pid
            except Exception:
                pass
        now_min = int(minute if minute is not None else de.now_abs(conn))
        bc_id = f"deed_broken_confidence_{deeds.h(f'broken_confidence|{teller}|{deed_id}')}"
        return deeds.record(
            conn, "broken_confidence", teller,
            victim_id=husher or "", ref_id=deed_id,
            place_id=place_id, minute=now_min,
            crime_key="", deed_id=bc_id)
    except Exception as exc:
        print(f"[word_spread] on_told_by ({teller}, {deed_id}) skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# THE DAILY PASS
# ---------------------------------------------------------------------------

def daily_pass(conn, day_ord, events=None, travelling=(), from_day=None):
    """Spread the news of fresh deeds inside each settled place. Returns
    {'places', 'deeds', 'learned', 'word'}; never raises. Once per day (an
    in-memory cursor, and a day whose pass already taught is not run again
    after a reopen). A day the clock jumped over is replayed (at most
    CATCHUP_DAYS), and the lord hears of ONE deed, on the last day only.
    The Span (needs.SPAN_SUSPEND) spreads the news as well - its days are real
    days - but sends the lord no word: no pile of walk-ups after it."""
    stats = {"places": 0, "deeds": 0, "learned": 0, "word": ""}
    day_ord = int(day_ord)
    try:
        lapse_hushes(conn, day_ord)
    except Exception as exc:
        print(f"[word_spread] lapse_hushes skipped: {exc}")
    span = False
    try:
        from db import needs
        span = bool(needs.SPAN_SUSPEND)
    except Exception:
        pass
    last = _last_day["day"] if _last_day["conn"] is conn else None
    if last is not None and last >= day_ord:
        return stats
    if last is None:
        last = int(from_day) if from_day is not None else day_ord - 1
    first = max(last + 1, day_ord - CATCHUP_DAYS + 1)
    _last_day["conn"], _last_day["day"] = conn, day_ord
    for d in range(first, day_ord + 1):
        if _ran_today(conn, d):
            continue
        try:
            st = _spread(conn, d, {"places": 0, "deeds": 0, "learned": 0,
                                   "word": ""}, travelling,
                         tell_lord=(d == day_ord and not span))
        except Exception as exc:
            print(f"[word_spread] day {d} skipped: {exc}")
            continue
        for k in ("places", "deeds", "learned"):
            stats[k] += st[k]
        stats["word"] = st.get("word") or stats["word"]
    return stats


def plan(conn, day_ord, travelling=()):
    """What the pass WOULD teach on `day_ord`, without teaching or telling the
    lord: [(place, deed_id, teller, hearer)] in teaching order. Pure of the
    graph's state (keyed hashes only) - the determinism probe's door."""
    stats = {"places": 0, "deeds": 0, "learned": 0, "word": "", "plan": []}
    return _spread(conn, int(day_ord), stats, travelling, dry=True)["plan"]


def _spread(conn, day_ord, stats, travelling, dry=False, tell_lord=True):
    from db import deeds
    now_min = day_ord * 1440
    snap = _Snapshot(conn, day_ord, travelling)
    if not snap.places:
        return stats
    if not dry:
        try:
            from db import rumours
            rumours.invent_daily(
                conn, day_ord,
                sorted({c for ms in snap.places.values() for c in ms}),
                place_of_soul=snap.place_of_soul, county_of=snap.county_of)
        except Exception as exc:
            print(f"[word_spread] invent_daily skipped: {exc}")
    edge_info = {}
    deeds_by, knowers, tell_ok = _fresh(conn, now_min, now_min + 1439,
                                        edge_info)
    if not deeds_by:
        return stats
    kind_pub = {did: _publicity(d) for did, d in deeds_by.items()}
    live = {did for did, pub in kind_pub.items()
            if pub in ("public", "private", "secret")}
    if not live:
        return stats
    all_in_play = {c for ms in snap.places.values() for c in ms}
    snap.load_regard(
        conn, [c for did in live for c in tell_ok.get(did, ())
               if c in all_in_play])
    shame = {did: deeds.is_shameful(deeds_by[did]) for did in live}
    crime_side = {did: _is_crime_side(deeds_by[did], kind_pub[did], shame[did])
                  for did in live}
    inv = deeds.cast_bulk(conn, live)
    doers = {did: [c for c, r in inv.get(did, [])
                   if r in ("actor", "partner", "turner")] for did in live}
    # a PARTY is anyone with a role on the deed, or its victim
    parties = {did: {c for c, _r in inv.get(did, [])}
               | ({deeds_by[did]["victim_id"]} if deeds_by[did]["victim_id"]
                  else set()) for did in live}
    ties = _Ties(conn)
    makers = _tale_makers(conn, live)     # C5g-2b: deed -> its deliberate maker
    feel_of = {}
    name_todo = []

    learned_by_place = {}      # hearer's place -> [(did, teller, hearer)]
    total = 0
    for place in sorted(snap.places):
        souls = snap.places[place]
        in_place = set(souls)
        # (deed -> tellers here), only deeds somebody here may tell
        tellers = {}
        for did in sorted(live):
            here = sorted(tell_ok.get(did, set()) & in_place)
            if here:
                tellers[did] = here
        if not tellers:
            continue
        stats["places"] += 1
        partners_cache = {"public": {}, "private": {}, "secret": {}, "maker": {}}
        county = snap.county_of.get(place, "")
        kin_town = (snap.county_souls.get(county, set()) - in_place) \
            if county else set()

        def partners(teller, pub):
            """[(hearer, odds factor)]: the souls a teller talks to today."""
            cache = partners_cache[pub]
            if teller in cache:
                return cache[teller]
            known_to_teller = snap.known_souls.get(teller, set())
            if pub == "secret":
                near = {s for s in (ties.intimates(teller) & known_to_teller)
                        if snap.trust.get((teller, s), 0) >= SECRET_TRUST_MIN}
                pool = [(s, 1.0) for s in sorted(near & in_place)]
                pool += [(s, TOWN_KIN_ODDS) for s in sorted(near & kin_town)]
            elif pub == "private":
                near = ties.intimates(teller) & known_to_teller
                pool = [(s, 1.0) for s in sorted(near & in_place)]
                # castle servants are the county's townsfolk on purpose
                # (household_generator.restaff_with_locals: "the kin threads
                # into town are the point - gossip needs a road to travel")
                pool += [(s, TOWN_KIN_ODDS) for s in sorted(near & kin_town)]
            elif pub == "maker":
                # C5g-2b: a deliberate tale's maker: his intimates as for any private deed, and
                # the hall souls he knows at the slanderer factor
                near = ties.intimates(teller) & known_to_teller
                pool = [(s, 1.0) for s in sorted(near & in_place)]
                pool += [(s, TOWN_KIN_ODDS) for s in sorted(near & kin_town)]
                pool += [(s, TALE_MAKER_FACTOR) for s in sorted(in_place & known_to_teller)
                         if s != teller and s not in near]
            else:
                pool = [(s, 1.0) for s in souls
                        if s != teller and s in known_to_teller]
            pool.sort(key=lambda t: (_h01(f"word|{day_ord}|{teller}|{t[0]}"),
                                     t[0]))
            cache[teller] = pool[:PARTNERS_PER_DAY]
            return cache[teller]

        for did in sorted(tellers):
            deed = deeds_by[did]
            pub = kind_pub[did]
            if makers.get(did) and pub in ("private", "secret"):
                pub = "private"         # a made-up tale is told at the private odds
            base = BASE_ODDS.get(pub, 0.0)
            fresh = _fresh_mult(deed, now_min)
            if base <= 0 or fresh <= 0:
                continue
            crime = crime_side[did]
            doer_list = doers.get(did, [])
            doer_set = set(doer_list)
            wr = _wronged(deed, doer_list, ties) if crime else set()
            known = knowers.get(did, set())
            wins = {}                                  # hearer -> (score, teller)
            for teller in tellers[did]:
                t_edge = edge_info.get((did, teller)) or {}
                hushed_by = t_edge.get("hushed_by") or ""
                if hushed_by:
                    continue
                t_hops = int(t_edge.get("hops") or 0)
                t_traits = snap.traits.get(teller)
                for hearer, fac in partners(
                        teller, "maker" if (makers.get(did) == teller and pub == "private") else pub):
                    if hearer in doer_set:
                        continue
                    if hearer in known:
                        he = edge_info.get((did, hearer))
                        if (not he or he.get("belief") != "heard"
                                or teller in he.get("sources", ())):
                            continue
                    p = _odds_terms(
                        deed, pub, crime, shame[did], teller, hearer,
                        now_min, doer_list=doer_list, wronged=wr,
                        t_hops=t_hops, hushed_by=hushed_by,
                        teller_traits=t_traits, fear_map=snap.fear,
                        opinion_map=snap.opinion, fac=fac, fresh=fresh)
                    if teller in snap.guarded:
                        p *= 0.5
                    if p <= 0:
                        continue
                    roll = _h01(f"word|{day_ord}|{teller}|{hearer}|{did}")
                    if roll >= p:
                        continue
                    score = roll / p
                    cur = wins.get(hearer)
                    if cur is None or (score, teller) < cur:
                        wins[hearer] = (score, teller)
            if not wins:
                continue
            order = sorted(wins.items(), key=lambda kv: (kv[1][0], kv[0]))
            place_new = 0
            sctx = {}
            told_tellers = set()
            for hearer, (_s, teller) in order:
                if total >= MAX_PER_PASS:
                    break
                is_corrob = hearer in known
                if not is_corrob and place_new >= MAX_PER_DEED_PLACE:
                    continue
                t_edge = edge_info.get((did, teller)) or {}
                t_hops = int(t_edge.get("hops") or 0)
                learn_did = did
                cur_sctx = sctx
                try:
                    if dry:
                        if not is_corrob:
                            stats["plan"].append((place, did, teller, hearer))
                            new = True
                        else:
                            new = False
                    else:
                        from db import rumours
                        learn_did = (
                            did if is_corrob else
                            rumours.maybe_garble(conn, teller, hearer, deed,
                                                 day_ord))
                        learn_deed = (deed if learn_did == did
                                      else (deeds.get(conn, learn_did) or deed))
                        cur_sctx = sctx if learn_did == did else {}
                        if learn_did not in feel_of:
                            feel_of[learn_did] = _feel_for(
                                learn_deed,
                                shame[did] if learn_did == did
                                else deeds.is_shameful(learn_deed))
                        new = deeds.learn(conn, hearer, learn_did, "told",
                                          now_min, feel=feel_of[learn_did],
                                          queue=False, sctx=cur_sctx,
                                          source=teller, hops=t_hops + 1)
                except Exception as exc:
                    print(f"[word_spread] {hearer} told of {did} skipped: {exc}")
                    new = False
                if new:
                    place_new += 1
                    total += 1
                    if not dry and learn_did != did:
                        deeds_by.setdefault(learn_did, learn_deed)
                        shame.setdefault(learn_did,
                                         deeds.is_shameful(learn_deed))
                        if learn_did not in inv:
                            inv[learn_did] = deeds.cast_of(conn, learn_deed)
                        parties.setdefault(
                            learn_did,
                            {c for c, _r in inv[learn_did]}
                            | ({learn_deed["victim_id"]}
                               if learn_deed.get("victim_id") else set()))
                        knowers.setdefault(learn_did, set()).add(hearer)
                    learned_by_place.setdefault(
                        snap.place_of_soul.get(hearer, place), []).append(
                        (learn_did, teller, hearer))
                    if not dry:
                        told_tellers.add(teller)
                        _ride_stance(
                            conn, hearer, learn_did,
                            t_edge.get("stance") or "",
                            (cur_sctx.get("written") or {}).get(hearer) or "",
                            snap.opinion.get((hearer, teller), 0),
                            now_min)
                        _queue_cast_names(hearer, inv.get(learn_did, []),
                                          snap.knows_name, name_todo)
            for t_cid in sorted(told_tellers):
                on_told_by(conn, t_cid, did, now_min)
            if place_new:
                stats["deeds"] += 1
            if total >= MAX_PER_PASS:
                break
        if total >= MAX_PER_PASS:
            break
    stats["learned"] = total
    if dry:
        return stats
    _flush_names(conn, name_todo, now_min)
    if tell_lord:
        try:
            stats["word"] = _tell_the_lord(conn, snap, learned_by_place,
                                           deeds_by, knowers, parties, inv,
                                           shame, now_min) or ""
        except Exception as exc:
            print(f"[word_spread] word to the lord skipped: {exc}")
    if total:
        print(f"[word_spread] day {day_ord}: {total} told of "
              f"{stats['deeds']} deeds in {stats['places']} places")
    return stats


# ---------------------------------------------------------------------------
# The lord's household
# ---------------------------------------------------------------------------

def _lord_fact(conn, did, inv_rows):
    """The deed as a FACT for the lord's servant: the catalogue's record line
    (name slots, word.tok) - a wedding is a wedding - else deed_witness's
    description for the crimes and secrets it truly covers. '' when neither
    can say it (never the 'did a wrong' fallback)."""
    from db import deed_record, deed_witness, word
    full = deed_record._rows_for(conn, [did])
    if not full:
        return ""
    deed = full[0]
    line = deed_record.render(deed, inv_rows, nm=word.tok, viewer=None)
    if line:
        return line.replace(deed_record.SEP, ", ")
    dl = [c for c, r in inv_rows if r in ("actor", "partner", "turner")]
    text = deed_witness.describe(deed, conn, dl)
    return "" if "did a wrong" in text else text


def _already_reported(conn, did):
    """The lord has already been sent word of this deed (one word per deed,
    however many days it stays news)."""
    try:
        return bool(_rows(
            conn, "MATCH (e:EventNode) WHERE e.template_key = 'word_deed_report' "
                  "AND e.detail CONTAINS $d RETURN e.id LIMIT 1",
            {"d": f'"deed_id": "{did}"'}))
    except Exception:
        return False


BEARER_SERVANT_OPINION_MIN = -20   # dutiful household servants stop carrying gossip below this
BEARER_OTHER_OPINION_MIN = 0       # councillors / nobles never carry news to a lord they dislike
LORD_NEWS_MIN_SEVERITY = 3         # non-crime / non-shame walk-up floor outside close circle
LORD_NEWS_MIN_SALIENCE = 7         # major life/realm milestones (wedding, birth, death, war)


def _is_office_deed(deed):
    """A crime or statecraft deed relevant to a councillor's office (the only
    deed_report a councillor or noble may carry up to the lord)."""
    if not deed:
        return False
    if deed.get("crime_key"):
        return True
    from db import deed_catalog
    spec = deed_catalog.CATALOG.get(deed.get("kind") or "")
    return bool(spec and spec.family == "statecraft")


def _pick_household_bearer(conn, snap, seat, did, fallback="", exclude=(),
                           deed=None):
    """A soul of the lord's household at `seat` who holds `did` (preferring
    the lord's page or a dutiful household servant over a councillor/noble,
    and the one who learned it most recently). Councillors (`council_of == pid`)
    and nobles are excluded from carrying mundane gossip (they may carry a deed
    only when it is a crime or statecraft deed relevant to their office), and
    hostile souls never hunt the lord down with household gossip (opinion < -20
    for dutiful servants, < 0 for councillors/nobles). Falls back to `fallback`
    only when it also passes the role and hostility checks; returns '' when no
    willing eligible soul can carry it. `exclude`: souls who may not carry it
    (the deed's own parties - hearsay about yourself is no hearsay)."""
    from db import deeds
    exclude = set(exclude or ())
    pid = getattr(snap, "pid", "") or ""
    in_seat = [c for c in (snap.places.get(seat) or ())
               if c and c != pid and c not in exclude]
    if not did:
        return ""
    if deed is None:
        try:
            deed = deeds.get(conn, did)
        except Exception:
            deed = None
    office_deed = _is_office_deed(deed)
    councillors = set()
    if pid:
        try:
            councillors = {r[0] for r in _rows(
                conn,
                "MATCH (c:Character) WHERE c.council_of = $p RETURN c.id",
                {"p": pid}) if r and r[0]}
        except Exception:
            pass
    pg = ""
    if pid:
        try:
            from db.household_generator import page_of
            pg = page_of(conn, pid) or ""
        except Exception:
            pg = ""
    check_ids = list(in_seat)
    if fallback and fallback != pid and fallback not in exclude \
            and fallback not in check_ids:
        check_ids.append(fallback)
    op_to_lord = {}
    if pid and check_ids:
        try:
            for cid, sc in _rows(
                    conn,
                    "MATCH (a:Character)-[r:OPINION_OF]->(b:Character {id: $p}) "
                    "WHERE a.id IN $ids RETURN a.id, r.score",
                    {"p": pid, "ids": check_ids}):
                if cid and sc is not None:
                    op_to_lord[cid] = int(sc)
        except Exception:
            pass

    def _eligible(cid, is_noble):
        is_councillor = cid in councillors
        is_servant = not is_noble and not is_councillor
        if not office_deed and (is_councillor or is_noble):
            return False, -1
        op = op_to_lord.get(cid, 0)
        if is_servant:
            if op < BEARER_SERVANT_OPINION_MIN:
                return False, -1
            return True, 2
        if op < BEARER_OTHER_OPINION_MIN:
            return False, -1
        return True, (1 if is_councillor else 0)

    best_key, best_cid = None, ""
    if in_seat:
        wc = deeds.has_word_cols(conn)
        q = ("MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
             "WHERE c.id IN $ids "
             "RETURN c.id, r.via, r.minute, coalesce(c.is_noble, false)"
             + (", r.belief" if wc else "")
             + " ORDER BY c.id")
        for row in _rows(conn, q, {"d": did, "ids": in_seat}):
            cid = row[0]
            via = row[1] or ""
            rmin = int(row[2] or 0)
            is_noble = bool(row[3])
            if via in ("saw_unknown", "told_unknown", "pieced_unknown"):
                continue
            if wc and deeds.belief_of(via, row[4] or "") == "disbelieved":
                continue
            ok, tier = _eligible(cid, is_noble)
            if not ok:
                continue
            is_page = 1 if (pg and cid == pg) else 0
            key = (tier, is_page, rmin, cid)
            if best_key is None or key > best_key:
                best_key, best_cid = key, cid
    if best_cid:
        return best_cid
    if fallback and fallback != pid and fallback not in exclude:
        fb_noble = False
        try:
            r = _rows(conn,
                      "MATCH (c:Character {id: $c}) "
                      "RETURN coalesce(c.is_noble, false)",
                      {"c": fallback})
            if r:
                fb_noble = bool(r[0][0])
        except Exception:
            pass
        ok, _tier = _eligible(fallback, fb_noble)
        if ok:
            return fallback
    return ""


def _tell_the_lord(conn, snap, learned_by_place, deeds_by, knowers, parties,
                   inv, shame, now_min):
    """ONE deed a day goes to the lord by a servant's mouth: the juiciest
    deed newly taught to his own household that he does not know, is no party
    to (any role, or the victim) and has not been reported to him before.
    FACTS only (word.send_word); the servant finds the words.

    HOME on purpose (lord-abroad 11-05): his own servants are at his seat, so
    this stays keyed to the seat even while he lodges elsewhere; host-castle
    gossip reaches him by talk."""
    from db import bearer as _bearer_mod
    from db import word
    pid = snap.pid
    if not pid:
        return ""
    seat = word.seat_of(conn, pid)
    fresh = learned_by_place.get(seat) or []
    if not fresh:
        return ""
    try:
        close_ids = _bearer_mod.close_circle(conn, pid)
    except Exception:
        close_ids = {pid}
    cands = {}
    for did, teller, hearer in fresh:
        if pid in knowers.get(did, set()) or pid in parties.get(did, set()):
            continue
        d = deeds_by[did]
        # World-gen backstory ('annals') stays in KNOWS_DEED for organic talk;
        # never walked up as breaking Day-1 household news.
        if (d.get("origin") or "") == "annals":
            continue
        key = (int(d.get("severity") or 0), _salience(d),
               1 if shame.get(did) else 0)
        if did not in cands or (key, teller) > cands[did]:   # (key, teller) vs (key, teller) - not vs key
            cands[did] = (key, teller)
    ranked = sorted(cands.items(), key=lambda kv: (kv[1][0], kv[0]),
                    reverse=True)
    # The top 8 deeds that can be TOLD - a deed with no sentence (or one already
    # reported) no longer uses up a place: when the top 8 had no line the lord
    # heard nothing that day though lower ones did (the Word, probe re-pin).
    tried = 0
    for did, (_key, teller) in ranked:
        if tried >= 8:
            break
        if _already_reported(conn, did):
            continue
        d = deeds_by[did]
        _cast = ({c for c, _r in inv.get(did, [])}
                 | set(parties.get(did, set()))
                 | ({d["victim_id"]} if d.get("victim_id") else set()))
        # Importance floor: petty severity=0 commoner slights stay in gossip
        # unless they are a crime, shameful, weighty (severity >= 3 or major
        # life/realm milestone salience >= 7), or touch the lord's close circle.
        if not (d.get("crime_key")
                or shame.get(did)
                or int(d.get("severity") or 0) >= LORD_NEWS_MIN_SEVERITY
                or _salience(d) >= LORD_NEWS_MIN_SALIENCE
                or (_cast & close_ids)):
            continue
        # Only news that concerns the lord, his kin, his household or the
        # lands of his titles is carried up to him (user, 2026-11-03: "people
        # come up to him all the time with some random gossip"). Other
        # hearsay waits for a chance meeting in a talk.
        try:
            if not _bearer_mod.concerns_lord(
                    conn, pid, _cast, did,
                    household=set(snap.places.get(seat) or ()) - {pid}):
                continue
        except Exception as exc:
            print(f"[word_spread] concern check skipped (told as before): {exc}")
        line = _lord_fact(conn, did, inv.get(did, []))
        if not line:
            continue
        tried += 1
        facts = [f"Word of this is going about your household: "
                 f"{line.rstrip('.')}."]
        subjects = [c for c, r in inv.get(did, [])
                    if r in ("actor", "partner", "turner") and c != pid]
        origin = d.get("place_id") or d.get("fort_id") or seat
        # NOT ONE OF ITS OWN PARTIES. The man saved from the river was picked
        # to bring "word going about the household" of his own rescue, and
        # said "there be talk that Cwenburh pulled me from the river" (bug
        # inbox 11-03).
        _parties = ({c for c, r in inv.get(did, [])}
                    | set(parties.get(did, set()))
                    | ({d["victim_id"]} if d.get("victim_id") else set()))
        chosen_bearer = _pick_household_bearer(
            conn, snap, seat, did,
            fallback=("" if teller in _parties else teller),
            exclude=_parties, deed=d)
        if not chosen_bearer:
            continue        # no willing eligible household bearer
        ev = word.send_word(conn, facts=facts, subjects=subjects,
                            origin_id=origin, scope=word.HOUSEHOLD,
                            kind="deed_report", bearer=chosen_bearer,
                            at_minute=int(now_min), deed_id=did)
        return ev or ""
    return ""


# ---------------------------------------------------------------------------
# Carriers between places
# ---------------------------------------------------------------------------

def _on_the_road():
    """Every soul now riding a journey: they are in no place to hear."""
    try:
        import tick_engine
        from db.journey_runtime import travelling_cids
        return travelling_cids(tick_engine._load_journeys(hydrate=False))
    except Exception:
        return set()


def _souls_at(conn, dest, day_ord, away=()):
    """(place id, [talking souls]) at `dest` (a place or any location in one),
    read from that place alone - no world-wide snapshot per arrival."""
    cur, place = dest, ""
    for _hop in range(8):
        if not cur:
            break
        row = _rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.type",
                    {"i": cur})
        if row and row[0][0] in _PLACE_TYPES:
            place = cur
            break
        up = _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                         "(c:LocationNode {id: $i}) RETURN p.id ORDER BY p.id",
                   {"i": cur})
        cur = up[0][0] if up else ""
    if not place:
        return "", []
    locs, frontier = {place}, [place]
    for _lvl in range(8):
        if not frontier or len(locs) > 5000:
            break
        nxt = []
        for cid_, ctype in _rows(
                conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
                      "WHERE p.id IN $f RETURN c.id, c.type ORDER BY c.id",
                {"f": sorted(frontier)}):
            if cid_ in locs or ctype in _PLACE_TYPES:
                continue                      # another place's own souls
            locs.add(cid_)
            nxt.append(cid_)
        frontier = nxt
    today = datetime.date.fromordinal(int(day_ord))
    pid = ""
    try:
        from db import word
        pid = word._player(conn) or ""
    except Exception:
        pass
    rows = _rows(conn,
                 "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                 "WHERE l.id IN $l AND NOT coalesce(c.is_dead, false) "
                 "AND NOT coalesce(c.is_placeholder, false) "
                 "RETURN c.id, c.dob, 'Player' IN c.roles ORDER BY c.id",
                 {"l": sorted(locs)})
    ids = sorted({r[0] for r in rows})
    prisoners = set()
    if ids:
        try:
            from db import dungeon as _dg_wh
            prisoners = set(_dg_wh.celled_cids(conn) or ()) & set(ids)
        except Exception:
            try:
                prisoners = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(t:TitleNode) WHERE c.id IN $i RETURN c.id", {"i": ids})}
            except Exception: pass
    away = set(away or ())
    out = []
    for cid, dob, is_player in rows:
        if (is_player or cid == pid or cid in prisoners or cid in away
                or cid in out
                or _age_years(dob, today) < MIN_TALKING_AGE):
            continue
        out.append(cid)
    return place, out


def _deed_from_row(did, kind, minute_, sev, facts, victim, crime, origin):
    return {"id": did, "kind": kind or "", "minute": int(minute_ or 0),
            "severity": int(sev or 0),
            "facts": [f for f in (facts or "").split(",") if f],
            "victim_id": victim or "", "crime_key": crime or "",
            "origin": origin or ""}


def carry(conn, carrier, dest, minute=None, exclude=(), travelling=None):
    """A courier / travelling noble lands at `dest` (a place or any location
    in one): `carrier` passes up to CARRIER_DEEDS fresh PUBLIC deeds they know
    to up to CARRIER_HEARERS souls there, via deeds.learn(..., 'told').
    -> the number of new learnings. Never raises, never teaches the player or
    a soul on the road, and never tells what the carrier only glimpsed."""
    try:
        return _carry(conn, carrier, dest, minute, exclude, travelling)
    except Exception as exc:
        print(f"[word_spread] carrier {carrier} skipped: {exc}")
        return 0


def _carry(conn, carrier, dest, minute, exclude, travelling):
    from db import deeds, drama_engine as de
    if not carrier or not dest:
        return 0
    now_min = int(minute if minute is not None else de.now_abs(conn))
    day_ord = now_min // 1440
    lo = int(now_min - _news_days() * 2.5 * 1440)
    wc = deeds.has_word_cols(conn)
    sc = deeds.has_stance_cols(conn)
    extra = ""
    if wc:
        extra += ", r.hops, r.belief, r.hushed_by"
    if sc:
        extra += ", r.stance"
    rows = _rows(
        conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
              "WHERE d.minute >= $lo AND d.minute <= $hi "
              "AND coalesce(d.part_of, '') = '' "
              "AND NOT (d.kind = 'unjust_arrest' AND coalesce(d.absolved, false) = true) "
              "RETURN d.id, d.kind, d.minute, d.severity, d.facts, "
              f"d.victim_id, d.crime_key, d.origin, r.via{extra} ORDER BY d.id",
        {"c": carrier, "lo": lo, "hi": now_min})
    picks, deed_of, hops_of, stance_of = [], {}, {}, {}
    for row in rows:
        did, kind, minute_, sev, facts, victim, crime, origin, via = row[:9]
        if (via or "") in ("saw_unknown", "told_unknown", "pieced_unknown"):
            continue          # saw it, could not tell who: telling unmasks
        idx = 9
        if wc:
            c_hops = int(row[idx] or 0)
            raw_bel = row[idx + 1] or ""
            hushed_by = row[idx + 2] or ""
            idx += 3
        else:
            c_hops, raw_bel, hushed_by = 0, "", ""
        c_stance = (row[idx] or "") if sc else ""
        if hushed_by or deeds.belief_of(via or "", raw_bel) == "disbelieved":
            continue
        d = _deed_from_row(did, kind, minute_, sev, facts, victim, crime,
                           origin)
        if _publicity(d) != "public":
            continue
        fresh = _fresh_mult(d, now_min)
        if fresh <= 0:
            continue
        jf = _juicy(d, deeds.is_shameful(d)) * fresh
        if jf > 0:
            picks.append((-int(d.get("severity") or 0), -jf,
                          _h01(f"carry|{day_ord}|{carrier}|{did}"), did))
            deed_of[did] = d
            hops_of[did] = c_hops
            stance_of[did] = c_stance
    if not picks:
        return 0
    picks.sort()
    carried = [did for i, (_s, _j, _h, did) in enumerate(picks)
               if i < CARRIER_DEEDS or int(deed_of[did].get("severity") or 0) >= 7]
    away = _on_the_road() if travelling is None else set(travelling)
    place, present = _souls_at(conn, dest, day_ord, away)
    if not place:
        return 0
    skip = set(exclude or ()) | {carrier}
    pool = [s for s in present if s not in skip]
    pool.sort(key=lambda s: (_h01(f"carry|{day_ord}|{carrier}|{s}"), s))
    max_h = (CARRIER_HEARERS * 2
             if any(int(deed_of[d].get("severity") or 0) >= 7 for d in carried)
             else CARRIER_HEARERS)
    targets = pool[:max_h]
    if not targets:
        return 0
    inv = deeds.cast_bulk(conn, carried)
    cast_ids = sorted({c for d in carried for c, _r in inv.get(d, ()) if c})
    knows_name = set()
    if cast_ids:
        try:
            for a, b in _rows(
                    conn,
                    "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
                    "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id",
                    {"a": targets, "b": cast_ids}):
                if a and b:
                    knows_name.add((a, b))
        except Exception:
            pass
    op_to_carrier = {}
    if any(stance_of.get(d) for d in carried):
        try:
            for a, sc_val in _rows(
                    conn,
                    "MATCH (a:Character)-[r:OPINION_OF]->"
                    "(b:Character {id: $b}) WHERE a.id IN $a "
                    "RETURN a.id, r.score",
                    {"a": targets, "b": carrier}):
                if a and sc_val is not None and a not in op_to_carrier:
                    op_to_carrier[a] = int(sc_val)
        except Exception:
            pass
    name_todo = []
    n = 0
    for did in carried:
        d = deed_of[did]
        limit = (CARRIER_HEARERS * 2 if int(d.get("severity") or 0) >= 7
                 else CARRIER_HEARERS)
        feel = _feel_for(d)
        c_hops = int(hops_of.get(did) or 0)
        c_stance = stance_of.get(did) or ""
        sctx = {}
        did_told = False
        for hearer in pool[:limit]:
            if deeds.learn(conn, hearer, did, "told", now_min,
                           feel=feel, queue=False, sctx=sctx,
                           source=carrier, hops=c_hops + 1):
                n += 1
                did_told = True
                _ride_stance(conn, hearer, did, c_stance,
                             (sctx.get("written") or {}).get(hearer) or "",
                             op_to_carrier.get(hearer, 0), now_min)
                _queue_cast_names(hearer, inv.get(did, ()), knows_name,
                                  name_todo)
        if did_told:
            on_told_by(conn, carrier, did, now_min)
    _flush_names(conn, name_todo, now_min)
    if n:
        print(f"[word_spread] {carrier} carried {len(carried)} deeds to {place}"
              f": {n} told")
    return n


def pick_up(conn, carrier, here, minute=None, travelling=None):
    """A post rider who has landed at `here` and turns for home first hears
    the news of the place: up to CARRIER_DEEDS fresh PUBLIC deeds the souls
    there know, taught to the rider ('told'), so the road home carries news
    back. Not what a soul there only glimpsed. -> the number learned."""
    try:
        return _pick_up(conn, carrier, here, minute, travelling)
    except Exception as exc:
        print(f"[word_spread] pick-up for {carrier} skipped: {exc}")
        return 0


def _pick_up(conn, carrier, here, minute, travelling):
    from db import deeds, drama_engine as de
    if not carrier or not here:
        return 0
    now_min = int(minute if minute is not None else de.now_abs(conn))
    day_ord = now_min // 1440
    away = _on_the_road() if travelling is None else set(travelling)
    place, present = _souls_at(conn, here, day_ord, away)
    present = [s for s in present if s != carrier]
    if not place or not present:
        return 0
    lo = now_min - _news_days() * 1440
    mine = {r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) "
              "RETURN d.id", {"c": carrier})}
    seen, picks, deed_of = set(), [], {}
    for did, kind, minute_, sev, facts, victim, crime, origin, via in _rows(
            conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                  "WHERE c.id IN $ids AND d.minute >= $lo AND d.minute <= $hi "
                  "AND coalesce(d.part_of, '') = '' "
                  "AND NOT (d.kind = 'unjust_arrest' AND coalesce(d.absolved, false) = true) "
                  "RETURN d.id, d.kind, d.minute, d.severity, d.facts, "
                  "d.victim_id, d.crime_key, d.origin, r.via "
                  "ORDER BY d.id, c.id",
            {"ids": present, "lo": lo, "hi": now_min}):
        if did in mine or did in seen or (via or "") in (
                "saw_unknown", "told_unknown", "pieced_unknown"):
            continue
        d = _deed_from_row(did, kind, minute_, sev, facts, victim, crime,
                           origin)
        if _publicity(d) != "public":
            continue
        seen.add(did)
        jf = _juicy(d, deeds.is_shameful(d)) * _fresh_mult(d, now_min)
        if jf > 0:
            picks.append((-jf, _h01(f"pickup|{day_ord}|{carrier}|{did}"), did))
            deed_of[did] = d
    picks.sort()
    n = 0
    for _j, _h, did in picks[:CARRIER_DEEDS]:
        if deeds.learn(conn, carrier, did, "told", now_min,
                       feel=_feel_for(deed_of[did]), queue=False):
            n += 1
    if n:
        print(f"[word_spread] {carrier} heard {n} deeds at {place} for the road home")
    return n
