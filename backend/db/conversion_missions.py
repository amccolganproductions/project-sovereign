"""
conversion_missions.py - THE CHAPLAIN'S CONVERSION MISSIONS (conversion epic V2, plan
~/.claude/plans/conversion.md sections 4-6: C2 + D2 and the chaplain's edge cases).

Two council mission kinds BORROWED from db/officer_missions.py (its table rows, its contest,
its road and stay, capture, recall, word on return, the watch); this module holds only what is
particular to turning souls:

  convert_county  the chaplain preaches in a COUNTY (a Count title, a foreign realm's or a
                  vassal's, whose state faith is not the lord's). Reach 'county': the lord's own
                  subtree plus every county within COUNTY_REACH hops of it. Destination: the
                  county's own fort (titles.county_fort). Success turns a SHARE of the county's
                  commoner souls to the lord's faith (religion.follow + religion.reprice_faith each);
                  never a ruler, a title holder, a councillor, a cleric, or a Zealous soul.
  convert_court   the chaplain preaches at a RULER'S court (reach 'realm', the ruler's seat).
                  Success turns a few of his household - spouse, close kin at court, courtiers
                  (Zealous resist). On a RARE top result the ruler himself is won; he then
                  decides in his own turn whether his realm follows (see step_pending).

THE FAITH IS THE LORD'S OWN (his public FOLLOWS_RELIGION edge), not his titles' state faith.
Both kinds are physical for the player (road + stay), in the weekly watch, recallable, and
report by word on return. A faith with no clergy (secret_only: atheism) sends no preacher:
eligible() answers [] and start_mission refuses (pulpitless).

THE CONTEST (officer_missions.contest + contest_extras here): the chaplain's `learning` against
the host chaplain's (the host ruler's own when none) + the host ruler's regard of the lord +
the host faith's fervour (a hot faith resists) + the host faith's conversion_stance (CLOSED
resists more) + the PREACHER's faith's stance (a PROSELYTIZING faith's missionary preaches
better, a closed one worse - never forbidden) + a woman preaching at a court of a faith that
bars women rulers ('no'): a penalty, and a higher capture risk. Capture is as a 'heretic'.

THE RULER'S DECISION is a keyed RULE today (Zealous never, Cynical and Content more likely)
recorded as a pending record in finance_state['conversion'] and decided STEP_DELAY days later.
# HOOK (conversion V3, the mind-lane upgrade): when an enriched ruler's own-turn decision exists
# (reaction_lane style), step_pending's `decide` is the one place to hand the pending record to it
# and fall back to the rule below when the model is silent.

THE AI: AI rulers of PROSELYTIZING faiths (never a closed, a secret_only or a commonly_secret
faith) send their chaplains - to the player's counties and court too - from their OWN monthly
helper (ai_missions, called by month_step): its own cap AI_CONV_CAP and cursor
finance_state['conversion']['ai_month']. officer_missions.ai_month, AI_MONTH_CAP and
state['ai_missions_last'] are untouched.

THE CHAPLAIN'S SEAT follows the faith: chaplain_check vacates a seated chaplain whom the seat's
faith (council_engine._chaplain_faith: the state faith of the ruler's titles, else his own) bars
by sex (clergy restriction 'male' / 'female'). on_faith_changed is the hook for every public
change of faith (religion_mechanics.declare_faith / declare_realm_faith / the rite of reception,
and a ruler won here); month_step sweeps every council monthly as a safety net, so a change that
came by any other door (the monthly drift) is caught within the month.
"""
import datetime

from db import officer_missions as om
from db import religion
from db import religion_catalog as catalog

CONVERSION_KINDS = om.CONVERSION_KINDS
h01 = om.h01

COUNTY_REACH = 3            # hops from the lord's own land a preacher is sent to a county
# the contest's faith terms (added to the table's skill / regard / base terms)
FERVOR_W = 0.25             # (host fervour - 50) / 100 x this, taken off
HOST_CLOSED = 0.08          # a closed host faith resists more
PREACHER_STANCE = 0.08      # + a proselytizing preacher's faith, - a closed one's
FEMALE_PENALTY = 0.20       # a woman preaching where female_rulers is 'no'
# the capture risk (added to the table's discovery roll)
DISC_CLOSED = 0.04
DISC_FEMALE = 0.15
DISC_ZEALOUS_HOST = 0.08
# outcomes
PARTIAL_BAND = 0.15         # r in [p, p + band): a few took the faith
FAIL_OPINION = -5           # the host ruler's regard of the lord after a failed sermon
COUNTY_SHARE = (0.05, 0.20)     # of the eligible souls, by success margin
COUNTY_CAP = 40
COUNTY_PARTIAL = 3          # a partial turns 1..3
COURT_MAX = 4               # a success at a court turns 1 .. 1 + 3 by margin
RULER_WIN_FRAC = 0.08       # the ruler himself: r < p x this x his temper
REALM_DELAY = (3, 23)       # days before the won ruler decides
REALM_FOLLOWS_BASE = 0.30
MIN_AGE = 12                # a child is not preached to
WATCH_P = 0.10              # the weekly chance the lord's watch takes a foreign preacher
PENDING_LOG_KEEP = 20
# the AI's own monthly helper
AI_CONV_CAP = 2             # conversion missions the AI starts world-wide a month
AI_CONV_P = 0.02            # a proselytizing ruler's monthly chance, by zeal

_FEMALE = "female"
_HELD = {"state": None}     # the finance_state a daily_step is holding, while it calls a door


# ---------------------------------------------------------------------------
# Faith reads
# ---------------------------------------------------------------------------

def _entry(rid):
    return catalog.CATALOG.get(catalog.resolve_id(rid or "")) or {}


def faith_name(rid):
    return _entry(rid).get("name") or rid or ""


def stance_of(rid):
    """'proselytizing' | 'closed' (a faith with no answer reads closed)."""
    if not rid:
        return "closed"
    return str(catalog.doctrine(rid, "conversion_stance", "closed") or "closed")


def lord_faith(conn, pid):
    """The faith a ruler PROFESSES (his public FOLLOWS_RELIGION edge): what his chaplain
    carries. A ruler with no edge falls back to the state faith of a title he holds."""
    if not pid:
        return ""
    rid = religion.religion_of(conn, pid)[0]
    if rid:
        return catalog.resolve_id(rid)
    for tid in om._held_titles(conn, pid):
        s = religion.state_religion_of_title(conn, tid)
        if s:
            return catalog.resolve_id(s)
    return ""


def pulpitless(conn, pid):
    """True when the lord's faith keeps no clergy at all (secret_only: atheism)."""
    return bool(_entry(lord_faith(conn, pid)).get("secret_only"))


def may_proselytise(rid):
    """An AI ruler's faith sends missionaries: stance 'proselytizing' and not a secret
    faith (secret_only / commonly_secret preach only where they are the official faith,
    which needs no conversion)."""
    if not rid:
        return False
    e = _entry(rid)
    if not e or e.get("secret_only"):
        return False
    if "commonly_secret" in (catalog.doctrine(rid, "special", []) or []):
        return False
    return stance_of(rid) == "proselytizing"


def host_faith(conn, g, kind, tid, ruler):
    """The faith the preacher is up against: a county's STATE faith (its count title's
    STATE_RELIGION, else the faith of the land), or the ruler's own profession."""
    if kind == "convert_county":
        f = g["faith"].get(tid)
        if not f and tid in g["loc"]:
            f = religion.county_faith(conn, g["loc"][tid])
        return catalog.resolve_id(f) if f else ""
    rid = religion.religion_of(conn, ruler)[0] if ruler else None
    if rid:
        return catalog.resolve_id(rid)
    f = g["faith"].get(tid)
    return catalog.resolve_id(f) if f else ""


def _gender(conn, cid):
    row = om._one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gender, '')",
                  {"c": cid})
    return str(row[0] or "").strip().lower() if row else ""


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------

def eligible(conn, pid, kind, title_id, g, state, day=None):
    """[{"id", "name", "ruler", "ruler_name", "tier", "faith", "faith_name", "scope"}] -
    where this ruler's chaplain could be sent. A faith with no clergy sends nobody; a
    target already keeping the lord's faith is not offered; a realm at war with his is
    not offered; a target a conversion mission of the kind is already about is not
    offered."""
    pf = lord_faith(conn, pid)
    if not pf or _entry(pf).get("secret_only"):
        return []
    mine = om._top_title_of(g, pid)
    busy = {m["target_tid"] for m in om._missions(state)
            if m.get("state") in om.ACTIVE and m.get("owner_pid") == pid
            and m.get("kind") == kind}
    out = []
    if kind == "convert_court":
        for t in om._realm_targets(conn, pid, kind, g, state, day):
            hf = host_faith(conn, g, kind, t["id"], t["ruler"])
            if not hf or hf == pf:
                continue
            out.append(dict(t, ruler_name=om._name(conn, t["ruler"]), faith=hf,
                            faith_name=faith_name(hf), scope="court"))
        return out
    held = [title_id] if title_id else om._held_titles(conn, pid)
    own = set()
    for t in held:
        own.update(om._subtree(g, t))
    own_locs = {g["loc"][t] for t in own if t in g["loc"]}
    if not own_locs:
        return []
    near = om._reach(g, own_locs, COUNTY_REACH)
    for tid in sorted(g["loc"]):
        holder = g["holder"].get(tid)
        if not holder or holder == pid or tid in busy:
            continue
        if not (tid in own or g["loc"][tid] in near):
            continue
        hf = host_faith(conn, g, kind, tid, holder)
        if not hf or hf == pf:
            continue
        if mine and om._at_war(conn, g, mine, tid):
            continue
        out.append({"id": tid, "name": om._title_name(g, tid), "ruler": holder,
                    "ruler_name": om._name(conn, holder),
                    "tier": g["tier"].get(tid) or "", "faith": hf,
                    "faith_name": faith_name(hf), "scope": "county"})
    return out


# ---------------------------------------------------------------------------
# The contest's faith terms
# ---------------------------------------------------------------------------

def contest_extras(conn, m, g, ruler):
    """({term: value}, disc_add) - the faith terms over the table's skill / regard terms.
    Pure reads. `m` needs kind, owner_pid, officer_cid, target_tid (faith optional)."""
    kind, lord = m["kind"], m.get("owner_pid") or ""
    officer = m.get("officer_cid") or ""
    pf = m.get("faith") or lord_faith(conn, lord)
    hf = host_faith(conn, g, kind, m.get("target_tid") or "", ruler)
    terms, disc = {}, 0.0
    if hf:
        terms["host_fervour"] = round(-(om._fervor(conn, hf) - 50) / 100.0 * FERVOR_W, 3)
        closed = stance_of(hf) == "closed"
        terms["host_stance"] = -HOST_CLOSED if closed else 0.0
        if closed:
            disc += DISC_CLOSED
    if pf:
        terms["preacher_stance"] = (PREACHER_STANCE if stance_of(pf) == "proselytizing"
                                    else -PREACHER_STANCE)
    if hf and officer and catalog.doctrine(hf, "female_rulers", "yes") == "no" \
            and _gender(conn, officer) == _FEMALE:
        terms["female_preacher"] = -FEMALE_PENALTY
        disc += DISC_FEMALE
    if ruler and "zealous" in om._traits_of(conn, ruler):
        disc += DISC_ZEALOUS_HOST
    return terms, disc


def watch_p(conn, m, pid_player):
    """The weekly odds the PLAYER's watch takes a foreign preacher at his court: nil when
    the preacher's faith is the player's own (no heretic to him); the player's Zealous
    temper doubles it."""
    pf = m.get("faith") or lord_faith(conn, m.get("owner_pid") or "")
    mine = lord_faith(conn, pid_player)
    if not pf or pf == mine:
        return 0.0
    p = WATCH_P
    if "zealous" in om._traits_of(conn, pid_player):
        p *= 2.0
    return p


# ---------------------------------------------------------------------------
# The souls
# ---------------------------------------------------------------------------

def _descend(conn, loc, hops=3):
    """loc and everything it CONTAINS, up to `hops` levels (Kuzu law 3: CONTAINS nests)."""
    ids, frontier = {loc}, [loc]
    for _ in range(hops):
        kids = [r[0] for r in om._rows(
            conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode) "
                  "WHERE p.id IN $ids RETURN DISTINCT l.id ORDER BY l.id",
            {"ids": sorted(frontier)})]
        kids = [k for k in kids if k not in ids]
        if not kids:
            break
        ids.update(kids)
        frontier = kids
    return ids


def _clergy_words():
    words = {"chaplain", "priest", "priestess", "monk", "nun", "cleric", "abbot",
             "abbess", "bishop", "imam", "rabbi", "volva", "perfect"}
    try:
        from db import religion_mechanics as rm
        for rid in catalog.CATALOG:
            words |= {t.lower() for t in rm.clergy_titles_of_faith(rid)}
            for rank in ("monk", "nun"):
                t = catalog.clergy_title(rid, rank)
                if t:
                    words.add(t.lower())
    except Exception as exc:
        print(f"[conversion] clergy words partly read: {exc}")
    return words


def _is_clergy(roles, words):
    return any(str(r).strip().lower() in words for r in (roles or []))


def _holders(conn, ids):
    if not ids:
        return set()
    return {r[0] for r in om._rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id IN $ids "
              "RETURN DISTINCT c.id", {"ids": sorted(ids)})}


def _order(conn, mid, rows, today_ord=None):
    """Sort candidate rows (cid, ...traits at [3], ...) by a keyed die, the Cynical first;
    a Zealous soul never reaches here."""
    keyed = []
    for r in rows:
        t = {str(x).strip().lower() for x in (r[3] or [])}
        k = h01(f"conv|{mid}|{r[0]}") * (0.6 if "cynical" in t else 1.0)
        keyed.append((k, r[0]))
    keyed.sort()
    return [cid for _k, cid in keyed]


def county_souls(conn, county_loc, faith, mid):
    """The county's COMMONER souls (named placeholders with a faith edge, no title, not
    noble, no council, no clergy, not the Player, not Zealous) who keep another faith,
    in the keyed order of this mission."""
    ids = _descend(conn, county_loc)
    rows = om._rows(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
              "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
              "AND coalesce(c.is_placeholder, false) = true "
              "AND coalesce(c.is_noble, false) = false "
              "AND coalesce(c.council_of, '') = '' "
              "MATCH (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
              "RETURN c.id, r.id, c.roles, c.visible_traits ORDER BY c.id",
        {"ids": sorted(ids)})
    words = _clergy_words()
    held = _holders(conn, {r[0] for r in rows})
    keep = []
    for r in rows:
        cid, rid, roles, traits = r
        if catalog.resolve_id(rid) == faith or cid in held:
            continue
        if "Player" in (roles or []) or _is_clergy(roles, words):
            continue
        if "zealous" in {str(x).strip().lower() for x in (traits or [])}:
            continue
        keep.append(r)
    return _order(conn, mid, keep)


def court_souls(conn, ruler, faith, mid, day):
    """The ruler's house at court that a preacher may reach: spouse(s), close kin at his
    seat, his councillors and the Courtiers at the seat - not himself, the Player, a
    title holder, a cleric, a child, a Zealous soul or one already of the faith."""
    from db import life_deeds
    seat = om._seat_fort(conn, ruler)
    at_seat = _descend(conn, seat) if seat else set()
    if not at_seat:
        return []                       # nobody is "at his court" when he has no seat to be at
    cands = set(life_deeds.spouses_of(conn, ruler))
    kin = life_deeds.kin_circle(conn, ruler)
    council = [r[0] for r in om._rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
              "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"p": ruler})]
    cands.update(council)
    here = {r[0] for r in om._rows(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
              "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
              "RETURN DISTINCT c.id", {"ids": sorted(at_seat)})}
    cands.update(k for k in kin if k in here)
    cands.update(r[0] for r in om._rows(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
              "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
              "AND 'Courtier' IN c.roles RETURN DISTINCT c.id ORDER BY c.id",
        {"ids": sorted(at_seat)}))
    cands &= here                       # a spouse or councillor away from the seat is not preached to
    cands.discard(ruler)
    if not cands:
        return []
    rows = om._rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
              "OPTIONAL MATCH (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
              "RETURN c.id, coalesce(r.id, ''), c.roles, c.visible_traits, c.dob ORDER BY c.id",
        {"ids": sorted(cands)})
    words = _clergy_words()
    held = _holders(conn, {r[0] for r in rows})
    today = datetime.date.fromordinal(int(day))
    from db import ages as _ages
    keep = []
    for r in rows:
        cid, rid, roles, traits, dob = r
        if cid in held or (rid and catalog.resolve_id(rid) == faith):
            continue
        if "Player" in (roles or []) or _is_clergy(roles, words):
            continue
        if "zealous" in {str(x).strip().lower() for x in (traits or [])}:
            continue
        # Match conversion.ask_check's child floor (ages.ADULT_AGE = 16, same as
        # faith_spread.PREACH_MIN_AGE_DAYS): a minor under 16 is neither silently
        # flipped nor handed to conversion.ask (which refuses minors).
        if dob is not None:
            age_y = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
            if _ages.is_minor(age_y):
                continue
        keep.append(r)
    return _order(conn, mid, keep)


def take_faith(conn, cid, faith):
    """One soul takes the faith: the open edge moves (religion.follow), a secret hold of the
    same faith goes, and the world's faith ire is re-priced (religion.reprice_faith).
    Returns the old faith."""
    old = religion.religion_of(conn, cid)[0] or ""
    religion.follow(conn, cid, faith)
    conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->"
                 "(t:ReligionNode {id: $t}) DELETE r", {"c": cid, "t": faith})
    religion.reprice_faith(conn, cid, old, faith)
    return old


# ---------------------------------------------------------------------------
# State: finance_state['conversion']
# ---------------------------------------------------------------------------

def _cstate(state):
    cs = state.setdefault("conversion", {})
    cs.setdefault("pending", [])
    cs.setdefault("log", [])
    return cs


# ---------------------------------------------------------------------------
# Resolution (called by officer_missions._resolve_travel at the due day)
# ---------------------------------------------------------------------------

def _ruler_mult(traits):
    if "zealous" in traits:
        return 0.0
    mult = 1.0
    if "cynical" in traits:
        mult *= 2.0
    if "content" in traits:
        mult *= 1.5
    return mult


def resolve(conn, state, m, g, day, pid_player, c, ruler):
    """The preaching, on its due day, at the host. Terminal state FIRST, then the effects
    (the engine's rule). -> 'done' | 'partial' | 'failed' | 'caught' | 'shut' | 'moot'."""
    kind, lord, tid = m["kind"], m["owner_pid"], m["target_tid"]
    due, mid = m["due_day"], m["id"]
    faith = lord_faith(conn, lord)
    if not faith or _entry(faith).get("secret_only"):
        m["state"], m["result"] = "moot", "his faith keeps no holy house"
        return "moot"
    hf = host_faith(conn, g, kind, tid, ruler)
    if not hf or hf == faith:
        m["state"], m["result"] = "moot", "nothing left to turn"
        return "moot"
    lord_top = om._top_title_of(g, lord)
    if lord_top and om._at_war(conn, g, lord_top, tid):
        m["state"], m["result"] = "failed", "the gates were shut"
        return "shut"
    # a chaplain who despises his lord preaches badly on purpose
    if c["betray"] and h01(f"betray|{mid}|{due}") < om.BETRAY_P:
        m["state"], m["result"] = "failed", "nothing came of it"
        out = _fail(conn, m, ruler, pid_player)
    elif h01(f"mission|{mid}|{due}|disc") < c["disc"]:
        m["state"], m["result"] = "caught", "taken as a heretic"
        om._guard("caught", om._caught_side_effects, conn, m, ruler, tid, day)
        return "caught"
    else:
        p = c["p"]
        r = h01(f"mission|{mid}|{due}")
        if r < p:
            margin = 1.0 - (r / p if p > 0 else 1.0)
            out = _success(conn, state, m, g, day, pid_player, faith, ruler, p, r,
                           margin)
        elif r < p + PARTIAL_BAND:
            out = _partial(conn, m, g, day, faith, ruler, pid_player)
        else:
            m["state"], m["result"] = "failed", "fell on deaf ears"
            out = _fail(conn, m, ruler, pid_player)
    if lord == pid_player and out in ("done", "partial", "failed"):
        om._guard("conversion word", _word, conn, m, g, day, ruler)
    return out


def _fail(conn, m, ruler, pid_player):
    """A sermon that turned nobody: some offence at the host's hearth (the Player's own
    mind is his own, so none is written onto him)."""
    if ruler and ruler != pid_player and ruler != m["owner_pid"]:
        om._guard("offence", om._fe()._bump_opinion, conn, ruler, m["owner_pid"],
                  FAIL_OPINION)
    m["converted"] = 0
    return "failed"


def _souls_for(conn, m, g, faith, ruler, day):
    if m["kind"] == "convert_county":
        loc = g["loc"].get(m["target_tid"])
        return county_souls(conn, loc, faith, m["id"]) if loc else []
    return court_souls(conn, ruler, faith, m["id"], day)


def _was_asked(got):
    """conversion.ask put the question (a contract exists, even if the answer was no) - not an
    ask_check refusal, which makes none."""
    return bool(got.get("ok") or got.get("contract_id") or got.get("inst_id"))


def _turn(conn, m, souls, faith, ruler, pid_player, day, limit=None):
    """Turn (or put the question to) up to `limit` souls of the list (or all of `souls` when
    `limit` is None). Every conversion goes through religion_mechanics.convert_soul (the one door:
    piety reset, the old church's ban cleared, the faith ire repriced, the `converted` deed). A thin
    placeholder turns by the mission's rule; an ENRICHED soul, and anyone at the PLAYER's court, is
    ASKED instead (conversion.ask: his own turn, or the player's chips) - never silently flipped.
    When an ask is refused by ask_check (e.g. a recent refusal hold), keep going so eligible souls
    behind them are still reached. -> (turned, asked)."""
    from db import conversion, reaction_lane as rl
    from db import religion_mechanics as rm
    turned = asked = 0
    when = datetime.date.fromordinal(int(day))
    for cid in souls:
        if limit is not None and (turned + asked) >= limit:
            break
        if m["kind"] == "convert_court" and (ruler == pid_player or rl.enriched(conn, cid)):
            got = conversion.ask(conn, m["officer_cid"], cid, "present", day=int(day))
            if _was_asked(got):
                asked += 1
            continue
        got = rm.convert_soul(conn, cid, faith, day=when, asker=m["officer_cid"], via="mission")
        if got.get("ok"):
            turned += 1
    return turned, asked


def _partial(conn, m, g, day, faith, ruler, pid_player=None):
    souls = _souls_for(conn, m, g, faith, ruler, day)
    if m["kind"] == "convert_county":
        n = min(len(souls), 1 + int(h01(f"conv|{m['id']}|few") * COUNTY_PARTIAL))
    else:
        n = min(len(souls), 1)
    if n <= 0:
        m["state"], m["result"] = "failed", "none would hear him"
        m["converted"] = 0
        return "failed"
    turned, asked = _turn(conn, m, souls, faith, ruler, pid_player, day, limit=n)
    m["asked"] = asked
    if turned <= 0 and asked <= 0:
        m["state"], m["result"] = "failed", "none would hear him"
        m["converted"] = 0
        return "failed"
    m["state"], m["result"] = "done", f"{turned} took the faith" if turned else "the question was put"
    m["converted"], m["partial"] = turned, True
    return "partial"


def _success(conn, state, m, g, day, pid_player, faith, ruler, p, r, margin):
    souls = _souls_for(conn, m, g, faith, ruler, day)
    if m["kind"] == "convert_county":
        share = COUNTY_SHARE[0] + (COUNTY_SHARE[1] - COUNTY_SHARE[0]) * margin
        n = min(COUNTY_CAP, len(souls), max(1, int(round(len(souls) * share))))
    else:
        n = min(len(souls), 1 + int(margin * (COURT_MAX - 1)))
    won = False
    if m["kind"] == "convert_court" and ruler and ruler != pid_player:
        # the rare top result: the ruler himself (never a Zealous one; never the Player,
        # whose conversion is his own act)
        traits = om._traits_of(conn, ruler)
        if r < p * RULER_WIN_FRAC * _ruler_mult(traits):
            won = True
    # the PLAYER's court: the visiting chaplain puts the question to the player himself, once per
    # mission (his answer is his chip - a refusal is held against a second ask for REFUSAL_HOLD_DAYS)
    ask_player = bool(m["kind"] == "convert_court" and pid_player and ruler == pid_player
                      and m["owner_pid"] != pid_player)
    if n <= 0 and not won and not ask_player:
        m["state"], m["result"] = "failed", "none would hear him"
        m["converted"] = 0
        return "failed"
    turned, asked = _turn(conn, m, souls, faith, ruler, pid_player, day, limit=n)
    if ask_player:
        from db import conversion
        got = conversion.ask(conn, m["officer_cid"], pid_player, "present", day=int(day))
        asked += 1 if _was_asked(got) else 0
    m["asked"] = asked
    n = turned
    m["state"], m["result"] = "done", f"{n} took the faith"
    m["converted"] = n
    if won:
        m["ruler_won"] = True
        m["result"] = f"{n} took the faith, and the lord himself"
        om._guard("ruler won", _win_ruler, conn, state, m, day, ruler, faith)
    return "done"


def queue_realm_follow(conn, state, ruler, faith, old, day, source_id):
    """Put 'does the realm follow its ruler?' to him as a pending decision (step_pending decides it,
    by realm_follows_p's keyed rule, after a keyed delay). `source_id` names what won him: a mission
    id here, a seed id from faith_seeds (the restless ruler who took his people's faith)."""
    cs = _cstate(state)
    lo, hi = REALM_DELAY
    cs["pending"].append({
        "id": f"rf_{source_id}", "ruler": ruler, "faith": faith, "old_faith": old,
        "mission": source_id, "won_day": int(day),
        "decide_day": int(day) + lo + int(h01(f"realmfollows|{source_id}|when")
                                          * (hi - lo + 1)),
    })


def _win_ruler(conn, state, m, day, ruler, faith):
    """The ruler takes the faith (the rite's effects on him: piety reset, the faith ire
    re-priced, the `converted` deed - religion_mechanics.convert_soul, the one door) and his
    realm's following is put to him as a pending decision."""
    from db import religion_mechanics as rm
    got = rm.convert_soul(conn, ruler, faith, day=datetime.date.fromordinal(int(day)),
                          asker=m["officer_cid"], via="mission")
    if not got.get("ok"):
        return
    old = got.get("old_faith") or ""
    queue_realm_follow(conn, state, ruler, faith, old, day, m["id"])
    on_faith_changed(conn, ruler, state=state, day=day)


def realm_follows_p(traits):
    """The keyed rule for 'does the realm follow its ruler?': a Zealous ruler never (he
    would not have been won); Cynical and Content ones more readily."""
    if "zealous" in traits:
        return 0.0
    p = REALM_FOLLOWS_BASE
    if "cynical" in traits:
        p += 0.30
    if "content" in traits:
        p += 0.15
    return min(0.95, p)


def step_pending(conn, state, day):
    """Decide every pending 'realm follows?' whose day has come (the ruler's own turn,
    by rule - see the module HOOK note). A ruler dead, or no longer of the faith, has no
    decision to make. Mutates `state`; the caller saves it."""
    cs = _cstate(state)
    keep, due = [], []
    for rec in cs["pending"]:
        (due if int(rec.get("decide_day") or 0) <= int(day) else keep).append(rec)
    cs["pending"] = keep
    for rec in due:
        ruler, faith = rec["ruler"], rec["faith"]
        entry = {"ruler": ruler, "faith": faith, "mission": rec.get("mission"),
                 "day": int(day), "by": "rule", "follows": False, "titles": []}
        if om._alive(conn, ruler) and lord_faith(conn, ruler) == faith:
            traits = om._traits_of(conn, ruler)
            if h01(f"realmfollows|{ruler}|{faith}|{rec.get('decide_day')}") \
                    < realm_follows_p(traits):
                from db import religion_mechanics as rm
                _HELD["state"] = state      # the door's own chaplain check must use THIS state
                try:
                    got = rm.declare_realm_faith(conn, ruler)
                finally:
                    _HELD["state"] = None
                entry["follows"] = bool(got.get("ok") and got.get("titles"))
                entry["titles"] = list(got.get("titles") or [])
                on_faith_changed(conn, ruler, state=state, day=day)
        cs["log"].append(entry)
    del cs["log"][:-PENDING_LOG_KEEP]


# ---------------------------------------------------------------------------
# Word on return (the player's own chaplain; fixed plain facts)
# ---------------------------------------------------------------------------

def _word(conn, m, g, day, ruler):
    from db import word
    lord, officer = m["owner_pid"], m["officer_cid"]
    name = om._title_name(g, m["target_tid"])
    n = int(m.get("converted") or 0)
    where = name if m["kind"] == "convert_county" else f"the court of {name}"
    if n > 0 and m.get("partial"):
        fact = f"Your chaplain is back from {where}; a few there took up your faith."
    elif n > 0:
        fact = (f"Your chaplain is back from {where}; {n} there took up your faith.")
    elif m.get("ruler_won"):
        fact = f"Your chaplain is back from {where}."
    elif int(m.get("asked") or 0) > 0:
        fact = f"Your chaplain is back from {where}; he put your faith to some there."
    else:
        fact = f"Your chaplain is back from {where}; none there would hear him."
    facts = [fact]
    if m.get("ruler_won"):
        facts.append(f"{word.tok(ruler)} himself has taken up your faith.")
    origin_id = (word.seat_of(conn, lord) or m.get("home_fort")
                 or om._fort_of(conn, officer) or "")
    word.send_word(
        conn, facts=facts,
        subjects=[s for s in (ruler, officer) if s and s != lord] or [officer],
        origin_id=origin_id, scope=word.HOUSEHOLD, kind="conversion",
        bearer=officer, at_minute=int(day) * 1440 + 600)


# ---------------------------------------------------------------------------
# The chaplain's seat follows the faith
# ---------------------------------------------------------------------------

def _chaplain_words():
    """Every title a chaplain's seat has carried under any faith (lower-case): the generic
    'chaplain' and each faith's chaplain / court-clergy title."""
    words = {"chaplain", "court chaplain"}
    for entry in catalog.CATALOG.values():
        t = (entry.get("clergy") or {}).get("court")
        if t:
            words.add(str(t).strip().lower())
    return words


def seated_chaplain(conn, ruler):
    """The soul who sits in `ruler`'s chaplain seat. seat_holder finds him by the role the seat
    carries NOW (the generic 'chaplain' or the current faith's chaplain title); a chaplain seated
    under the OLD faith carries the old faith's title, which seat_holder no longer matches, so he
    is looked up by the council record instead: sworn to this ruler (council_of) and carrying a
    chaplain title of ANY faith. -> cid or ''."""
    chap = om.seat_holder(conn, ruler, "chaplain")
    if chap:
        return chap
    words = _chaplain_words()
    for cid, roles in om._rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
                  "AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles ORDER BY c.id",
            {"p": ruler}):
        if any(str(r).strip().lower() in words for r in (roles or [])):
            return cid
    return ""


def _retitle_chaplain(conn, chap, title):
    """A chaplain who keeps his seat when the ruler's faith changed carries the OLD faith's court title
    (Court Priest, Court Imam...), which seat_holder no longer matches for the new faith - and
    ensure_council would mint a second chaplain beside him. Put the seat's current title on him in place
    of any other faith's chaplain title (a generic 'Chaplain' is left as it is)."""
    title = str(title or "").strip()
    if not title:
        return False
    row = om._one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": chap})
    roles = [str(r) for r in ((row[0] if row else None) or [])]
    words = _chaplain_words() - {"chaplain"}
    low = title.lower()
    kept = []
    for r in roles:
        rl = r.strip().lower()
        if rl in words and rl != low:
            continue
        kept.append(r)
    if low not in {r.strip().lower() for r in kept}:
        kept.append(title)
    if kept == roles:
        return False
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": chap, "r": kept})
    return True


def chaplain_check(conn, ruler, state=None, day=None):
    """Vacate a seated chaplain whom the seat's faith bars by sex. The seat's faith is
    council_engine._chaplain_faith (the state faith of the ruler's titles, else his own);
    its clergy restriction is 'Male' / 'Female' / none. The door is dismiss_officer without
    the insult (the lord did not dismiss him; his faith did). A chaplain away on a matter
    cannot be put out until he is home: the monthly sweep tries again.
    -> the vacated cid, or ''."""
    from db import council_engine as ce
    chap = seated_chaplain(conn, ruler)
    if not chap:
        return ""
    title, restriction = ce._chaplain_faith(conn, ruler)
    restriction = str(restriction or "").strip().lower()
    sex = _gender(conn, chap)
    if restriction not in ("male", "female") or not sex or sex == restriction:
        _retitle_chaplain(conn, chap, title)     # he stays, under the seat's NEW faith's title
        return ""
    r = ce.dismiss_officer(conn, ruler, "chaplain", cid=chap, insult=False,
                           grace=True, day=day, state=state)
    return chap if r.get("ok") else ""


def on_faith_changed(conn, cid, state=None, day=None):
    """A ruler's public faith changed (declare_faith, the realm following, the rite of
    reception, a conversion here). Guarded: a failure here never undoes the change."""
    try:
        if state is None:
            state = _HELD["state"]      # a daily_step holds the finance state: use it
        return chaplain_check(conn, cid, state=state, day=day)
    except Exception as exc:
        print(f"[conversion] chaplain check for {cid} skipped: {exc}")
        return ""


# ---------------------------------------------------------------------------
# The monthly pass: the safety-net sweep and the AI's own missions
# ---------------------------------------------------------------------------

def _council_rulers(conn):
    return sorted({r[0] for r in om._rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' "
              "AND NOT coalesce(c.is_dead, false) RETURN DISTINCT c.council_of")} - {""})


def month_step(conn, state, day, pid_player):
    """Once a month (officer_missions.daily_step's month block): every council's chaplain is
    checked against his seat's faith, then the AI's conversion missions are sent. -> started."""
    for ruler in _council_rulers(conn):
        om._guard("chaplain sweep", chaplain_check, conn, ruler, state, day)
    # the restless NPC ruler who takes his people's faith (faith_seeds C7): its own guard, its own cap
    from db import faith_seeds
    om._guard("restless rulers", faith_seeds.npc_month, conn, state, day, pid_player)
    return ai_missions(conn, state, day, pid_player)


def ai_missions(conn, state, day, pid_player):
    """The proselytizing faiths' rulers send their chaplains (the player's counties and
    court are among the targets). Its OWN cap (AI_CONV_CAP) and cursor
    (state['conversion']['ai_month']) - ai_month's cap and cursor are untouched. Keyed order,
    keyed dice, one matter per chaplain (the start gates)."""
    from db import dungeon, temperament
    mk = om._month_key(day)
    cs = _cstate(state)
    if int(cs.get("ai_month") or 0) >= mk:
        return 0
    cs["ai_month"] = mk
    g = om._graph(conn)
    held = set(g["holder"].values())
    rulers = [r for r in _council_rulers(conn) if r != pid_player and r in held]
    rulers.sort(key=lambda r: h01(f"aiconv|order|{r}|{mk}"))
    cache, started = {}, 0
    for ruler in rulers:
        if started >= AI_CONV_CAP:
            break
        if not may_proselytise(lord_faith(conn, ruler)):
            continue
        chap = om.seat_holder(conn, ruler, "chaplain")
        if not chap or om.active_of(state, chap) or not om.on_duty(state, chap, day) \
                or dungeon.edge_of(conn, chap):
            continue
        vals = temperament.values_of(conn, ruler, cache)
        p = AI_CONV_P * (1.0 + max(0, vals.get("zeal", 0)) / 100.0)
        if h01(f"aiconv|{ruler}|{mk}") >= p:
            continue
        top = om._top_title_of(g, ruler)
        if not top:
            continue
        options = []
        for kind in CONVERSION_KINDS:
            elig = om.eligible_targets(conn, ruler, kind, None, day, g=g, state=state)
            if kind == "convert_court":
                near = set(om._neighbours(g, ruler))
                if pid_player:
                    near.add(pid_player)          # the player's court is preached at too
                elig = [t for t in elig if t.get("ruler") in near]
            if elig:
                options.append((kind, elig))
        if not options:
            continue
        kind, elig = options[int(h01(f"aiconv|kind|{ruler}|{mk}") * len(options))]
        target = elig[int(h01(f"aiconv|tgt|{ruler}|{mk}") * len(elig))]["id"]
        res = om.start_mission(conn, ruler, top, kind, chap, target, day,
                               state=state, ai=True, g=g)
        if res.get("ok"):
            started += 1
    return started
