"""
faith_policy.py - CONVERSION epic V1 (C1): the faith of a county is a POLICY its lord sets.

A lord's county whose folk keep another faith than his is handled as Tolerate / Encourage / Enforce
(plans/conversion.md sections 2 C1, 4, 5 - the binding ones):

  tolerate   the county keeps its own official faith; drift x1; no unrest from faith. The default of
             EVERY county at boot (absent record = tolerate, so no world needs a migration).
  encourage  the county's official faith (its Count title's STATE_RELIGION) becomes the lord's;
             drift x2; unrest +1 a month while the folk's plurality keeps another faith.
  enforce    the lord's faith by force (proselytizing faiths only; closed faiths cannot enforce):
             drift x5; a ONE-TIME +15 unrest shock (latched: Enforce ->
             Tolerate -> Enforce never shocks again) and +4 a month while the plurality differs;
             believers of the old faith FLEE to a neighbouring county that keeps it (headcount by
             manpower.migrate with its own carry key, AND the same share of the county's unbound
             commoner placeholder souls, whole households, moved to that county's town); the old
             faith gains fervor and the bordering rulers who keep it think less of the enforcer.

ONE STORE, no second system: GameState.religion_state (the JSON column the piety ledger and the
holy sites share), three namespaced keys -

  "faith_policy"          {count title id: record} - only counties that ever left tolerate or were
                          asked. record = {policy, old_faith, shocked (latch), since, by, county,
                          turned, pushed, last_month, soul_rem, ask}.
  "faith_tally"           {count title id: {"m": month number, "t": {faith id: souls}}} - the first
                          FOLK FAITH store: the monthly drift walk (religion_engine._conversion_month)
                          counts every named soul's faith per county and stores it here; a county never
                          counted is counted lazily on first read (folk_tally).
  "faith_policy_pending"  [{tid, day}] counties inherited while the player's succession screen is up;
                          asked after it (flush_pending).

WRITERS. Every function that mutates takes `rstate` (the daily pass's own dict - then nothing is
saved here, the pass saves it once) or None (this function loads, mutates and saves, OUTSIDE any Kuzu
transaction - the big-string law: a rolled-back STRING update over ~1.5 KB wedges the row). Saves go
through save_keys, which re-reads the column and overwrites only this module's keys, because
religion.reprice_faith writes the same column mid-pass and a stale dict would erase its ledger.

Nothing here writes a line any model reads. The matter's wording (db/matters.py) is fixed UI text.
"""
import math

from db import religion
from db import religion_catalog as catalog

POLICIES = ("tolerate", "encourage", "enforce")
DRIFT_MULT = {"tolerate": 1.0, "encourage": 2.0, "enforce": 5.0}
CLOSED_ENFORCE_REFUSAL = "Your faith does not force conversion by decree."
UNREST_ENCOURAGE_MONTH = 1       # a month while the folk's plurality keeps another faith
UNREST_ENFORCE_MONTH = 4
UNREST_ENFORCE_SHOCK = 15        # once, latched on the record
FERVOR_SHOCK = 5                 # the persecuted faith hardens
OPINION_SHOCK = -15              # bordering rulers of the persecuted faith, of the enforcer
OPINION_RULERS_MAX = 24
FAITH_FLIGHT_RATE = 0.01         # of the county's old-faith believers, a month, under Enforce

KEY = "faith_policy"
TALLY_KEY = "faith_tally"
PENDING_KEY = "faith_policy_pending"
_OWN_KEYS = (KEY, TALLY_KEY, PENDING_KEY)
PASS_KEYS = (KEY, TALLY_KEY)     # the keys the daily religion pass mutates in its own dict


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _rm():
    from db import religion_mechanics
    return religion_mechanics


def _rid(faith):
    return catalog.resolve_id(faith) if faith else ""


# ---------------------------------------------------------------------------
# the store
# ---------------------------------------------------------------------------

def load(conn):
    """The religion_state dict (a fresh read; {} when unset)."""
    return _rm()._religion_state(conn)


def save_keys(conn, rstate):
    """Persist THIS module's keys of `rstate` into the column, re-read first so a ledger another
    writer put there since `rstate` was loaded survives. Outside any transaction."""
    fresh = _rm()._religion_state(conn)
    for k in _OWN_KEYS:
        if k in rstate:
            fresh[k] = rstate[k]
    _rm()._save_religion_state(conn, fresh)


def _new_record():
    return {"policy": "tolerate", "old_faith": "", "shocked": False, "since": 0, "by": "",
            "county": "", "turned": False, "pushed": False, "last_month": "",
            "soul_rem": 0.0, "ask": None}


def record_of(rstate, tid):
    """The county's stored record, or None (absent = tolerate)."""
    return ((rstate or {}).get(KEY) or {}).get(tid)


def get_policy(conn, county_tid, rstate=None):
    """'tolerate' | 'encourage' | 'enforce'. A county never touched reads 'tolerate'."""
    st = rstate if rstate is not None else load(conn)
    rec = record_of(st, county_tid)
    pol = (rec or {}).get("policy") or "tolerate"
    return pol if pol in POLICIES else "tolerate"


def is_closed_faith(faith_id):
    """True when `faith_id` has conversion_stance == 'closed' (cannot force conversion by decree)."""
    rid = _rid(faith_id)
    return bool(rid) and str(catalog.doctrine(rid, "conversion_stance", "closed") or "closed") == "closed"


def allowed_policies(faith_id):
    """Policies a ruler of `faith_id` may set on a county: closed faiths omit 'enforce'."""
    return ("tolerate", "encourage") if is_closed_faith(faith_id) else POLICIES


def drift_mult(rstate, county_tid, faith_id=None):
    """The monthly drift multiplier toward the county's official faith.
    Closed faiths never receive the forced 'enforce' multiplier (capped at 'encourage')."""
    rec = record_of(rstate, county_tid)
    pol = (rec or {}).get("policy") or "tolerate"
    f = faith_id or (rec or {}).get("faith") or ""
    if pol == "enforce" and f and is_closed_faith(f):
        pol = "encourage"
    return DRIFT_MULT.get(pol, 1.0)


# ---------------------------------------------------------------------------
# small graph reads
# ---------------------------------------------------------------------------

def county_of_title(conn, tid):
    row = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                     "(l:LocationNode {type: 'County'}) RETURN l.id ORDER BY l.id", {"t": tid})
    return row[0] if row else ""


def title_of_county(conn, county_id):
    from db import econ_step
    return econ_step._county_titles_map(conn).get(county_id, "")


def is_count_title(conn, tid):
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": tid})
    return bool(row and row[0] == "Count")


def holder_of(conn, tid):
    row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                     "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
               {"t": tid})
    return row[0] if row else ""


def _is_player(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    return bool(row and "Player" in (row[0] or []))


def today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def official_faith(conn, tid):
    """The county's official faith (its Count title's STATE_RELIGION), canonical id, or ''."""
    return _rid(religion.state_religion_of_title(conn, tid))


def _county_name(conn, county_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.name", {"c": county_id})
    return (row[0] if row else "") or "the county"


def county_locs(conn, county_id):
    """The county node and everything under it, three CONTAINS hops down (County -> Fortification /
    Settlement -> Structure -> Room; the Kuzu law's limit; the form realm_knowledge.folk_faith uses)."""
    ids, frontier = {county_id}, [county_id]
    for _hop in range(3):
        kids = [r[0] for r in _rows(
            conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode) "
                  "WHERE p.id IN $ids RETURN DISTINCT l.id ORDER BY l.id", {"ids": frontier})]
        kids = [k for k in kids if k not in ids]
        if not kids:
            break
        ids.update(kids)
        frontier = kids
    return sorted(ids)


class LocCounty:
    """location id -> its county, from ONE read of the containment edges (the monthly walk builds it
    once per pass). A soul in a Room is three CONTAINS hops under his county at most."""

    def __init__(self, conn):
        from db import econ_step
        self.counties = set(econ_step._county_titles_map(conn))
        self.parents = {}
        for p, c in _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) RETURN p.id, c.id"):
            self.parents.setdefault(c, []).append(p)
        self._memo = {}

    def county_of(self, loc):
        if not loc:
            return None
        if loc in self._memo:
            return self._memo[loc]
        found = None
        level = [loc]
        for hop in range(4):                       # the node itself, then three parents up
            hit = sorted(x for x in level if x in self.counties)
            if hit:
                found = hit[0]
                break
            if hop == 3:
                break
            nxt = []
            for x in level:
                nxt.extend(self.parents.get(x, ()))
            level = nxt
            if not level:
                break
        self._memo[loc] = found
        return found


# ---------------------------------------------------------------------------
# the folk tally
# ---------------------------------------------------------------------------

def compute_tally(conn, county_id):
    """{faith id: living named souls (the player excepted) whose open faith it is}, counted directly
    from FOLLOWS_RELIGION under the county. The check the stored tally is held to."""
    ids = county_locs(conn, county_id)
    out = {}
    for (rid,) in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                  "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
                  "AND NOT 'Player' IN c.roles "
                  "MATCH (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.id", {"ids": ids}):
        f = _rid(rid)
        out[f] = out.get(f, 0) + 1
    return out


def store_tallies(rstate, tallies, county_to_tid, month):
    """The monthly pass's write: every county's count into rstate (the pass's own dict)."""
    store = rstate.setdefault(TALLY_KEY, {})
    for county, tid in county_to_tid.items():
        store[tid] = {"m": int(month), "t": dict(tallies.get(county) or {})}


def folk_tally(conn, county_tid, rstate=None):
    """The county's {faith: souls}: the stored monthly count, else (never counted) counted now and
    stored. `rstate` given -> stored into it, saved by its owner; None -> saved here."""
    own = rstate is None
    st = load(conn) if own else rstate
    ent = (st.get(TALLY_KEY) or {}).get(county_tid)
    if ent is not None:
        return dict(ent.get("t") or {})
    county = county_of_title(conn, county_tid)
    tally = compute_tally(conn, county) if county else {}
    st.setdefault(TALLY_KEY, {})[county_tid] = {"m": -1, "t": dict(tally)}
    if own:
        save_keys(conn, st)
    return tally


def _plurality(tally):
    if not tally:
        return None
    return sorted(tally, key=lambda f: (-tally[f], f))[0]


def holds_majority(tally, faith):
    """True when `faith` is kept by MORE THAN HALF of the tally (strict: exactly half is not a majority)."""
    total = sum((tally or {}).values())
    return bool(faith and total > 0 and (tally or {}).get(_rid(faith), 0) * 2 > total)


def strict_majority(tally):
    """The faith more than half of the folk keep, or None (a county split three ways, or down the
    middle, has none - the plurality leads, but a plurality is not a majority)."""
    f = _plurality(tally)
    return f if f and holds_majority(tally, f) else None


def folk_majority(conn, county_tid, rstate=None):
    """The faith MORE THAN HALF of the county's folk keep, or None (an empty county, or none holds a
    strict majority). The ruling of conversion (take_people_faith, the NPC restless_faith) and of the
    chapel check: a plurality is not enough (conversion.md section 2 C1)."""
    return strict_majority(folk_tally(conn, county_tid, rstate))


# ---------------------------------------------------------------------------
# unrest, fervor, opinion
# ---------------------------------------------------------------------------

def _bump_unrest(conn, tid, delta, fin_state=None):
    """Add `delta` to the Count title's unrest, 0..100: the same dict finance_policy.apply_flags and
    econ_step.month_people write (finance_state['unrest'][title id])."""
    if fin_state is not None:
        un = fin_state.setdefault("unrest", {})
        un[tid] = max(0, min(100, int(un.get(tid) or 0) + int(delta)))
        return
    from db import finance_engine as fe
    st = fe._load_state(conn)
    un = st.setdefault("unrest", {})
    un[tid] = max(0, min(100, int(un.get(tid) or 0) + int(delta)))
    fe._save_state(conn, st)


def _bordering_rulers(conn, enforcer):
    """Living non-player holders of the Count titles of counties that BORDER a county the enforcer
    holds, deduped by id, at most OPINION_RULERS_MAX."""
    from db import econ_step
    tmap = econ_step._county_titles_map(conn)          # county -> title
    borders = econ_step._county_borders(conn)
    holders = {}
    for tid, cid in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) "
                  "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                  "RETURN t.id, c.id ORDER BY t.id, c.id"):
        holders.setdefault(tid, cid)
    mine = {co for co, t in tmap.items() if holders.get(t) == enforcer}
    if not mine:
        return []
    near = set()
    for co in mine:
        near.update(borders.get(co) or ())
    out = []
    for co in sorted(near - mine):
        rc = holders.get(tmap.get(co) or "")
        if rc and rc != enforcer and rc not in out:
            out.append(rc)
    return out[:OPINION_RULERS_MAX]


def _persecution_pushback(conn, enforcer, old_faith):
    """The persecuted faith hardens (+FERVOR_SHOCK) and the bordering rulers who keep it think less
    of the enforcer (OPINION_SHOCK through the one clamped OPINION_OF writer). Called once per shock."""
    if not old_faith:
        return 0
    from db import religion_engine
    religion_engine.bump_fervor(conn, old_faith, FERVOR_SHOCK, "persecuted")
    n = 0
    for rc in _bordering_rulers(conn, enforcer):
        if _rid(religion.religion_of(conn, rc)[0]) == _rid(old_faith):
            _rm()._bump_edge(conn, rc, enforcer, "OPINION_OF", OPINION_SHOCK)
            n += 1
    return n


# ---------------------------------------------------------------------------
# the church of a county
# ---------------------------------------------------------------------------

def refit_church(conn, county_id, rstate=None):
    """Make the county's church match its official faith: a church head or city bishop of ANOTHER
    faith loses the office (the roles, the chaplains' liaison edges to him - he stays a plain
    placeholder soul of his faith), then clergy_gen.ensure_church_clergy stamps the new faith's
    (nothing where it keeps no church forum). Idempotent; outside any transaction."""
    from db import clergy_gen
    cfaith = _rid(religion.county_faith(conn, county_id))
    stripped = 0
    town = clergy_gen._county_town(conn, county_id)
    offices = [(clergy_gen.church_head_of(conn, county_id), clergy_gen.HEAD_ROLE)]
    if town:
        offices.append((clergy_gen.bishop_of(conn, town[0]), clergy_gen.BISHOP_ROLE))
    for cid, role in offices:
        if not cid:
            continue
        his_faith = _rid(religion.religion_of(conn, cid)[0])
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
        have = list((row[0] if row else None) or [])
        want_title = (catalog.church_head_title(cfaith) if role == clergy_gen.HEAD_ROLE
                      else catalog.bishop_title(cfaith))
        if his_faith == cfaith and (not want_title or want_title in have):
            continue                       # the right faith AND the right title: he keeps the office
        # (a head who himself drifted to the new faith still wears the OLD faith's title, and S2 needs
        # the title to match the faith: he too is released and the new faith's head is stamped)
        offices_titles = {catalog.church_head_title(r) for r in catalog.CATALOG} | \
                         {catalog.bishop_title(r) for r in catalog.CATALOG}
        roles = [r for r in have if r != role and r not in offices_titles]
        if "Resident" not in roles:
            roles.append("Resident")
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cid, "r": roles})
        conn.execute("MATCH (a:Character)-[e:LIAISON_OF]->(h:Character {id: $h}) DELETE e", {"h": cid})
        stripped += 1
    clergy_gen.ensure_church_clergy(conn, rstate)
    return stripped


def church_court_sits(conn, county_id, rstate=None):
    """False while a county under ENCOURAGE / ENFORCE still has the OLD faith's church head: that
    court is moot (the lord rules) until the county turns and the lord's faith has its own. Tolerate
    (and every county never touched) is exactly as before."""
    tid = title_of_county(conn, county_id)
    rec = record_of(rstate if rstate is not None else load(conn), tid) if tid else None
    if not rec or (rec.get("policy") or "tolerate") == "tolerate":
        return True
    from db import clergy_gen
    if not rec.get("turned"):
        return False                     # the lord presses another faith: the old court is moot, the new faith's not yet seated
    head = clergy_gen.church_head_of(conn, county_id)
    if not head:
        return True
    return _rid(religion.religion_of(conn, head)[0]) == _rid(religion.county_faith(conn, county_id))


def apostasy_heard(conn, county_id, accused_id, rstate=None):
    """An 'apostasy' case runs under Tolerate; under Encourage / Enforce only against one who has
    gone AWAY from the lord's faith to a third (not one of the old faith the lord is pressing)."""
    tid = title_of_county(conn, county_id)
    rec = record_of(rstate if rstate is not None else load(conn), tid) if tid else None
    if not rec or (rec.get("policy") or "tolerate") == "tolerate":
        return True
    f = _rid(religion.religion_of(conn, accused_id)[0])
    return bool(f) and f != official_faith(conn, tid) and f != _rid(rec.get("old_faith"))


# ---------------------------------------------------------------------------
# setting the policy
# ---------------------------------------------------------------------------

def set_policy(conn, county_tid, policy, by_cid, day, rstate=None, fin_state=None):
    """The one door a county's policy changes through. `by_cid` must hold the Count title.
    Encourage / Enforce make the county's official faith the lord's (religion.set_state_faith) and
    remember the faith it kept (old_faith); Enforce also lands the ONE-TIME shock if the folk's
    plurality keeps another faith (the latch: Enforce -> Tolerate -> Enforce never re-shocks); Tolerate
    from a harsher policy restores the folk plurality's faith (old_faith when nothing is counted) and
    re-fits the church. A lord of the county's own faith has no question: the record changes, nothing
    else moves. -> {ok, reason, policy, shock, official}."""
    def no(reason):
        return {"ok": False, "reason": reason, "policy": get_policy(conn, county_tid, rstate),
                "shock": False, "official": official_faith(conn, county_tid)}

    if policy not in POLICIES:
        return no("There is no such way to treat a county.")
    if not is_count_title(conn, county_tid):
        return no("That is not a county's title.")
    if not by_cid or holder_of(conn, county_tid) != by_cid:
        return no("That county is not yours to command.")
    lord_faith = _rid(religion.religion_of(conn, by_cid)[0])
    if not lord_faith:
        return no("A lord without a faith has none to press.")
    if policy == "enforce" and is_closed_faith(lord_faith):
        return no(CLOSED_ENFORCE_REFUSAL)
    own = rstate is None
    st = load(conn) if own else rstate
    recs = st.setdefault(KEY, {})
    rec = recs.get(county_tid) or _new_record()
    county = rec.get("county") or county_of_title(conn, county_tid)
    cur = rec.get("policy") or "tolerate"
    official = official_faith(conn, county_tid)
    shock = False

    if policy in ("encourage", "enforce"):
        if cur == "tolerate" and not (official == lord_faith and rec.get("old_faith")):
            # (official == lord's faith with an old_faith on record: a realm declaration already
            # remembered the faith the county kept - never overwrite it with the lord's own)
            rec["old_faith"] = official
        if lord_faith != official:
            if not religion.set_state_faith(conn, county_tid, lord_faith):
                return no("That faith cannot be made the county's.")
            official = lord_faith
        if policy == "enforce" and not rec.get("shocked"):
            tally0 = folk_tally(conn, county_tid, st)
            if tally0 and not holds_majority(tally0, lord_faith):
                rec["shocked"] = True
                shock = True
    elif cur != "tolerate":
        target = _plurality(folk_tally(conn, county_tid, st)) or rec.get("old_faith") or official
        if target and _rid(target) != official:
            if religion.set_state_faith(conn, county_tid, target):
                official = _rid(target)
        rec["turned"] = False

    rec.update(policy=policy, since=int(day or 0), by=by_cid, county=county, faith=lord_faith, ask=None)
    recs[county_tid] = rec
    if shock:
        _bump_unrest(conn, county_tid, UNREST_ENFORCE_SHOCK, fin_state)
        if not rec.get("pushed"):
            _persecution_pushback(conn, by_cid, rec.get("old_faith"))
            rec["pushed"] = True
    if own:
        save_keys(conn, st)
    if policy == "tolerate" and cur != "tolerate" and county:
        refit_church(conn, county, st)       # after the save: it reads the graph, not the store
    return {"ok": True, "reason": "", "policy": policy, "shock": shock, "official": official}


def reset(conn, county_tid, rstate=None):
    """A peace term converted the county's realm (war_engine convert_state_religion): the policy
    record is dropped (a conquered faith is nobody's policy), the tally stays."""
    own = rstate is None
    st = load(conn) if own else rstate
    if (st.get(KEY) or {}).pop(county_tid, None) is not None and own:
        save_keys(conn, st)
        return True
    return False


def note_state_change(conn, county_tid, old_official, rstate=None):
    """A ruler's declaration of his own faith (religion_mechanics.declare_realm_faith) made a county's
    official faith his, which is not a policy - the record stays tolerate - but the faith the county
    kept is remembered (old_faith) so a later Encourage / Enforce knows whom it presses and the panel
    does not call a county 'of the lord's faith' while its folk keep another."""
    if not county_tid or not old_official or not is_count_title(conn, county_tid):
        return False
    own = rstate is None
    st = load(conn) if own else rstate
    recs = st.setdefault(KEY, {})
    rec = recs.get(county_tid) or _new_record()
    if (rec.get("policy") or "tolerate") != "tolerate":
        return False
    rec["old_faith"] = _rid(old_official)
    rec["county"] = rec.get("county") or county_of_title(conn, county_tid)
    recs[county_tid] = rec
    if own:
        save_keys(conn, st)
    return True


# ---------------------------------------------------------------------------
# newly won land
# ---------------------------------------------------------------------------

def npc_choice(conn, cid):
    """The rule an NPC ruler follows for a county of another faith: Zealous -> enforce (for
    proselytizing faiths; closed faiths cap at encourage); Cynical or Content -> tolerate; else
    encourage. No dice."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits", {"c": cid})
    traits = set((row[0] or []) if row else []) | set((row[1] or []) if row else [])
    if "Zealous" in traits:
        lord_faith = _rid(religion.religion_of(conn, cid)[0])
        return "encourage" if is_closed_faith(lord_faith) else "enforce"
    if "Cynical" in traits or "Content" in traits:
        return "tolerate"
    return "encourage"


def on_new_holder(conn, tid, cid, day, rstate=None, fin_state=None):
    """A Count title has a new holder (conquest, cession, depose, inheritance). Where the county's
    official faith differs from his: an NPC decides by rule (set_policy); the PLAYER leaves it on
    tolerate and an ask is left on the record for the docket (matters._adapt_faith_policy). A
    previous holder's Encourage / Enforce that the new holder cannot carry on (another faith) falls
    back to tolerate with the official faith untouched, and the latch resets - a fresh persecution
    would be a fresh shock. -> 'none' | 'asked' | the policy set."""
    if not cid or not tid or not is_count_title(conn, tid):
        return "none"
    official = official_faith(conn, tid)
    lord_faith = _rid(religion.religion_of(conn, cid)[0])
    own = rstate is None
    st = load(conn) if own else rstate
    recs = st.setdefault(KEY, {})
    rec = recs.get(tid)
    prev_pol = (rec or {}).get("policy") or "tolerate"
    # the official faith may be the PREVIOUS holder's, not the folk's: his un-turned Encourage /
    # Enforce set it over a folk that keeps another faith, and an atheist lord's declaration (or
    # seizure) set atheism. Handing the county to a new holder must first put the folk's faith back
    # (the plurality counted, else the faith it kept), or tolerate would leave it stuck on his.
    restored = False
    if lord_faith and official and ((prev_pol != "tolerate" and not (rec or {}).get("turned"))
                                    or official == "rel_atheism"):
        folk_f = _rid(_plurality(folk_tally(conn, tid, st)) or (rec or {}).get("old_faith") or official)
        if folk_f and folk_f != official and religion.set_state_faith(conn, tid, folk_f):
            official = folk_f
            restored = True
    if not lord_faith or not official or lord_faith == official:
        if rec and prev_pol != "tolerate" and lord_faith and not restored:
            rec["by"] = cid                     # the policy goes on under the heir who keeps the same faith
        elif rec and restored:
            rec.update(policy="tolerate", turned=False, shocked=False, pushed=False)
        if rec and rec.get("ask"):
            rec["ask"] = None
        if own and (rec or restored):
            save_keys(conn, st)
        if restored:
            county0 = (rec or {}).get("county") or county_of_title(conn, tid)
            if county0:
                refit_church(conn, county0, st)
        return "none"
    rec = rec or _new_record()
    rec.update(policy="tolerate", turned=False, shocked=False, pushed=False, ask=None,
               county=rec.get("county") or county_of_title(conn, tid))
    recs[tid] = rec
    if restored:
        if own:
            save_keys(conn, st)
        if rec.get("county"):
            refit_church(conn, rec["county"], st)
    if _is_player(conn, cid):
        rec["ask"] = {"day": int(day or 0), "holder": cid}
        if own:
            save_keys(conn, st)
        return "asked"
    pol = npc_choice(conn, cid)
    if own:
        save_keys(conn, st)
    r = set_policy(conn, tid, pol, cid, day, rstate=None if own else st, fin_state=fin_state)
    return pol if r.get("ok") else "none"


def on_succession(conn, successions, day_ord, new_player_cid=None):
    """POST-COMMIT beside swearing.on_succession in death_engine.kill: every Count title that
    passed gets on_new_holder - DEFERRED (queued) while the player's succession screen is up or the
    heir is the player, and asked when heir.on_succeeded / ack flush the queue (flush_pending)."""
    from db import heir
    waiting = None
    st = None
    for s in successions or []:
        if s.get("tier") != "Count" or not s.get("successor_id"):
            continue
        tid, cid = s["title_id"], s["successor_id"]
        if waiting is None:
            waiting = bool(heir.pending(conn))
        if waiting or s.get("player_inherited") or cid == new_player_cid:
            if st is None:
                st = load(conn)
            q = st.setdefault(PENDING_KEY, [])
            if not any(e.get("tid") == tid for e in q):
                q.append({"tid": tid, "day": int(day_ord or 0)})
        else:
            on_new_holder(conn, tid, cid, day_ord)
    if st is not None:
        save_keys(conn, st)


def flush_pending(conn, force=False):
    """Ask / decide the queued inherited counties - by whoever holds each NOW (the passed-over heir
    is an NPC again). Held back while a succession screen is pending unless `force`
    (heir.on_succeeded after a pick, heir.ack, the monthly net). -> counties handled."""
    from db import heir
    if not force and heir.pending(conn):
        return 0
    st = load(conn)
    q = st.get(PENDING_KEY) or []
    if not q:
        return 0
    st[PENDING_KEY] = []
    save_keys(conn, st)
    n = 0
    for e in q:
        holder = holder_of(conn, e.get("tid"))
        if holder:
            on_new_holder(conn, e["tid"], holder, e.get("day") or 0)
            n += 1
    return n


def open_asks(conn, pid):
    """The player's unanswered newly-won-land questions, still true: he holds the title, the faith
    still differs, the policy is still tolerate. [{title_id, county_id, county, day, official,
    official_name}] by title id."""
    out = []
    st = load(conn)
    for tid, rec in sorted((st.get(KEY) or {}).items()):
        ask = rec.get("ask")
        if not ask:
            continue
        if ask.get("holder") != pid or holder_of(conn, tid) != pid or (rec.get("policy") or "tolerate") != "tolerate":
            continue
        official = official_faith(conn, tid)
        if not official or official == _rid(religion.religion_of(conn, pid)[0]):
            continue
        county = rec.get("county") or county_of_title(conn, tid)
        out.append({"title_id": tid, "county_id": county, "county": _county_name(conn, county),
                    "day": int(ask.get("day") or 0), "official": official,
                    "official_name": (catalog.get(official) or {}).get("name") or official,
                    "allowed_policies": list(allowed_policies(_rid(religion.religion_of(conn, pid)[0])))})
    return out


def list_for(conn, pid):
    """GET /api/faith_policy: the player's own counties and how each is treated. His own counties
    are his to know well, so the folk's faith is shown as shares. -> {counties: [...]}."""
    from db import council_intel
    st = load(conn)
    fin = None
    try:
        from db import finance_engine as fe
        fin = fe._load_state(conn)
    except Exception as exc:
        print(f"[faith_policy] finance state unread: {exc}")
    lord_faith = _rid(religion.religion_of(conn, pid)[0])
    out = []
    for tid, name in _rows(
            conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) "
                  "RETURN t.id, t.name ORDER BY t.id", {"c": pid}):
        county = (record_of(st, tid) or {}).get("county") or county_of_title(conn, tid)
        official = official_faith(conn, tid)
        tally = folk_tally(conn, tid, st)
        n = sum(tally.values())
        maj = _plurality(tally)
        rec = record_of(st, tid) or {}
        from db import faith_seeds                      # O1: the chapel that stands here, and may one be raised
        chapel = faith_seeds.chapel_of(st, tid)
        why_not, _cf = faith_seeds.chapel_check(conn, pid, tid, st)
        out.append({
            "chapel": ({"faith": chapel["faith"],
                        "faith_name": (catalog.get(chapel["faith"]) or {}).get("name") or chapel["faith"],
                        "day": int(chapel.get("day") or 0)} if chapel else None),
            "chapel_why_not": why_not or "", "chapel_cost_d": faith_seeds.chapel_cost(),
            "title_id": tid, "county_id": county, "county": _county_name(conn, county),
            "policy": get_policy(conn, tid, st),
            "allowed_policies": list(allowed_policies(lord_faith)),
            "enforce_why_not": CLOSED_ENFORCE_REFUSAL if is_closed_faith(lord_faith) else "",
            "official": official, "official_name": (catalog.get(official) or {}).get("name") or official,
            "old_faith": rec.get("old_faith") or "",
            "folk": [{"faith": f, "name": (catalog.get(f) or {}).get("name") or f,
                      "share": (tally[f] / n if n else 0.0)}
                     for f in sorted(tally, key=lambda x: (-tally[x], x))],
            "majority": maj or "",
            "same_faith": bool(lord_faith and official == lord_faith and (not tally or holds_majority(tally, lord_faith))),
            "asked": bool(rec.get("ask")),
            "shocked": bool(rec.get("shocked")),
            "unrest_band": council_intel.unrest_band(int(((fin or {}).get("unrest") or {}).get(tid) or 0)),
        })
    return {"counties": out}


# ---------------------------------------------------------------------------
# the monthly passes
# ---------------------------------------------------------------------------

def after_conversion_month(conn, rstate, month):
    """religion_engine._conversion_month's tail (the pass's own `rstate`, tallies already stored):
    a county under Encourage / Enforce whose folk plurality has turned to its official faith has
    TURNED - the old church head and bishop lose their offices and the new faith's are stamped. The
    queue of inherited counties is asked once no succession screen is up."""
    turned = []
    for tid, rec in sorted((rstate.get(KEY) or {}).items()):
        if (rec.get("policy") or "tolerate") == "tolerate" or rec.get("turned"):
            continue
        ent = (rstate.get(TALLY_KEY) or {}).get(tid)
        official = official_faith(conn, tid)
        if rec.get("policy") == "enforce" and official and is_closed_faith(official):
            rec["policy"] = "encourage"
            rec["faith"] = official
        if official and holds_majority((ent or {}).get("t") or {}, official) and official != _rid(rec.get("old_faith")):
            rec["turned"] = True
            turned.append(rec.get("county") or county_of_title(conn, tid))
    return turned


def month_effects(conn, econ, mst, fin_state, d, mp_res=None):
    """The finance month (finance_sweep._people_month, after econ_step.month_people): for every county
    under Encourage / Enforce while the folk's plurality keeps a faith other than the official one -
    unrest +1 / +4 on the Count title (finance_state['unrest']), and under Enforce the old faith's
    believers flee (flight()). Idempotent per month per county. -> {"unrest": {tid: delta},
    "fled": {county: people}}."""
    if load(conn).get(PENDING_KEY):
        flush_pending(conn)              # the net: a screen that never acked must not hold a county's question
    st = load(conn)
    recs = st.get(KEY) or {}
    out = {"unrest": {}, "fled": {}}
    if not recs:
        return out
    month_key = d.strftime("%Y-%m") if hasattr(d, "strftime") else str(d)[:7]
    changed = False
    for tid in sorted(recs):
        rec = recs[tid]
        pol = rec.get("policy") or "tolerate"
        if pol == "tolerate" or rec.get("last_month") == month_key:
            continue
        rec["last_month"] = month_key
        changed = True
        official = official_faith(conn, tid)
        tally = folk_tally(conn, tid, st)
        if not (tally and official and not holds_majority(tally, official)):
            continue                     # (the lord's faith holds more than half: nothing to press)
        delta = UNREST_ENFORCE_MONTH if pol == "enforce" else UNREST_ENCOURAGE_MONTH
        _bump_unrest(conn, tid, delta, fin_state)
        out["unrest"][tid] = delta
        if pol == "enforce":
            county = rec.get("county") or county_of_title(conn, tid)
            moved = flight(conn, econ, mst, rec, county, tally, d,
                           famine_moved=int(((mp_res or {}).get("migrated") or {}).get(county) or 0))
            if moved:
                out["fled"][county] = moved
    if changed:
        save_keys(conn, st)
    return out


# ---------------------------------------------------------------------------
# flight under Enforce
# ---------------------------------------------------------------------------

def _hop1(conn, mp_counties, econ_counties, cid):
    """The famine path's neighbours (econ_step.month_people._hop1): bordering counties, plus a market
    one road hop away."""
    from db import econ_step
    near = set(econ_step._county_borders(conn).get(cid) or ())
    try:
        from db import merchant_travel
        hops = (merchant_travel.hop_table(conn) or {}).get("hops") or {}
        near.update(nb for nb, dist in (hops.get(cid) or {}).items() if dist == 1)
    except Exception:
        pass
    return [nb for nb in sorted(near)
            if nb != cid and isinstance(mp_counties.get(nb), dict) and isinstance(econ_counties.get(nb), dict)]


def flight(conn, econ, mst, rec, county, tally, d, famine_moved=0):
    """The old faith's believers leave an ENFORCED county for a bordering county whose official faith
    is that faith. Headcount by manpower.migrate (own carry key faith_flight_rem on the county's
    people record), capped so the month's whole flight is max(famine flight, faith flight): the
    faith flight tops up only what the famine flight did not already move. The same share of the
    county's unbound commoner placeholder souls of that faith move too (relocate_households). No
    neighbour keeps the faith -> nobody flees. -> people moved by this call."""
    from db import econ_step, manpower
    old = _rid(rec.get("old_faith"))
    total_t = sum(tally.values())
    old_n = tally.get(old, 0)
    mp_counties = (mst or {}).get("counties") or {}
    econ_counties = (econ or {}).get("counties") or {}
    p_src = mp_counties.get(county)
    if not old or old_n <= 0 or total_t <= 0 or not isinstance(p_src, dict):
        return 0
    people = int(p_src.get("total") or 0)
    share = old_n / float(total_t)
    x = FAITH_FLIGHT_RATE * people * share + float(p_src.get("faith_flight_rem") or 0.0)
    want = int(math.floor(x + 1e-9))
    p_src["faith_flight_rem"] = round(x - want, 6)
    extra = max(0, want - int(famine_moved))
    if extra <= 0:
        return 0
    dests = []
    for nb in _hop1(conn, mp_counties, econ_counties, county):
        if _rid(religion.county_faith(conn, nb)) != old:
            continue
        room = econ_step._food_room(econ_counties[nb], mp_counties[nb], d)
        if room > 0:
            dests.append((-room, nb))
    if not dests:
        p_src["faith_flight_rem"] = 0.0        # nowhere that keeps the faith: they stay
        return 0
    _neg, best = sorted(dests)[0]
    moved = manpower.migrate(mst, county, best, extra, room=-_neg)
    if moved:
        month = d.toordinal() // 30 if hasattr(d, "toordinal") else 0
        relocate_households(conn, econ, county, best, old, moved,
                            people_old=people * share, rec=rec, month=month)
    return moved


def _relocate(conn, cid, town):
    """A commoner's move: the bed let go, home and LOCATED_IN to the town (the writes
    seekers._settle makes for a soul who settles in a town)."""
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": town})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": town})
    try:
        # a v2 town keeps the register of its UNHOUSED (db/town_growth): the pass takes them into its
        # empty houses by family, and the rest camp on the green. A v1 place keeps none.
        from db import town_growth
        town_growth.note_unhoused(conn, town, [cid])
    except Exception as exc:
        print(f"[faith_policy] unhoused register skipped for {cid}: {exc}")


def relocate_households(conn, econ, src_county, dst_county, old_faith, moved_people, people_old, rec, month):
    """Move the souls that stand for `moved_people` of the county's `people_old` believers: whole
    households (the leader, the spouse and children under the same roof) of UNBOUND commoner
    placeholders of `old_faith` - never nobles, council, church heads, bishops, rulers, staff or a
    bound industry master (a soul whose roles are anything but plain 'Resident' is none of these
    souls). They land in the destination county's town. Chosen by a keyed die, the carry in
    rec['soul_rem']. -> souls moved."""
    from db import clergy_gen
    town = clergy_gen._county_town(conn, dst_county)
    if not town or moved_people <= 0:
        return 0
    masters = {str(ind.get("master_cid") or "")
               for c in ((econ or {}).get("counties") or {}).values() if isinstance(c, dict)
               for ind in (c.get("industries") or []) if isinstance(ind, dict) and ind.get("master_cid")}
    cand = {}
    for cid, roles, loc, rid in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids "
                  "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                  "AND coalesce(c.is_noble, false) = false AND coalesce(c.council_of, '') = '' "
                  "MATCH (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN c.id, c.roles, l.id, r.id",
            {"ids": county_locs(conn, src_county)}):
        if _rid(rid) != _rid(old_faith) or cid in masters:
            continue
        if not set(roles or []) <= {"Resident"}:
            continue
        cand[cid] = loc
    if not cand:
        return 0
    ids = sorted(cand)
    kids = {}
    is_kid = set()
    for p, k in _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character) "
                            "WHERE p.id IN $ids AND k.id IN $ids RETURN p.id, k.id ORDER BY p.id, k.id",
                      {"ids": ids}):
        if cand[p] == cand[k]:
            kids.setdefault(p, []).append(k)
            is_kid.add(k)
    spouse = {}
    for a, b in _rows(conn, "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) "
                            "WHERE a.id IN $ids AND b.id IN $ids RETURN a.id, b.id ORDER BY a.id, b.id",
                      {"ids": ids}):
        if cand[a] == cand[b]:
            spouse.setdefault(a, b)
    x = (moved_people / max(1.0, float(people_old))) * len(cand) + float(rec.get("soul_rem") or 0.0)
    want = int(math.floor(x + 1e-9))
    done = set()
    n = 0
    for lead in sorted((c for c in ids if c not in is_kid), key=lambda c: (religion.h01(f"flee|{c}|{month}"), c)):
        if n >= want:
            break
        if lead in done:
            continue
        house = [lead]
        mate = spouse.get(lead)
        if mate and mate not in done and mate not in is_kid:
            house.append(mate)
        for parent in list(house):
            house.extend(k for k in kids.get(parent, ()) if k not in done and k not in house)
        for cid in house:
            _relocate(conn, cid, town[0])
            done.add(cid)
        n += len(house)
    rec["soul_rem"] = round(max(0.0, x - n), 6)
    return n
