"""
alliances - pacts between houses, and the calls to arms they carry (Realm
Statecraft wave 3, plans/realm-statecraft.md 3.2 and Argon F7/F8/F9/F14).

THE STORE. GameState.alliance_state (STRING, one JSON blob; THIS module is its
ONE writer):

    {"consents": {pair_key: {since, by, marriage: [cid, cid], against?: top}},
     "calls":    {call_id: {...}},
     "broken":   [{pair, day, why}]  (trimmed to BROKEN_KEEP),
     "sought":   {sender_top: {target, lords: [tops], day}}  (war-ambition P2),
     "ai_month": month_key, "month": month_key}

pair_key is the two TOP titles sorted and joined with '|'. A realm's TOP
title is the highest title its ruler holds (tier, then id) - the title a war
is made in. A consent is the PACT; whether it HOLDS is derived at read time:

    allied(ta, tb) = a consent exists
                     AND a live MARRIED_TO or BETROTHED_TO binds
                         kin.close_kin(ruler(ta)) to kin.close_kin(ruler(tb))
                     AND neither title is the other's de facto liege or vassal

so a death, a broken promise, a new ruler without the bond, or a conquest that
makes one the other's vassal simply ENDS it - no hook anywhere. (The monthly
sweep prunes the dead consents so a later marriage cannot revive an old pact
nobody renewed.) `allies_of(top)` and `allied` are cached per day; every write
here invalidates the cache.

THE WAR-PACT (war-ambition P2, Revision 1 item 2; ONE store). A consent may
carry "against": target_top - a pact made for the war its sender is preparing
(war_engine's ambition). It holds, in place of the marriage bond, while the
sender's ambition against that target stands (read from the saved war state,
once a day) or a war of the sender upon the target is live; when neither does
it lapses QUIETLY at the monthly prune - no alliance_broken deed, for no pact
was ever betrayed. `ai_month` offers them from an ambitious ruler at the stage
"friends" (one a month per ambition, outside the world-wide idle cap), to the
target's rivals and foes and, in a holy cause, to lords of his faith; the
lords sought are kept in the state ("sought"), which war_engine folds into the
ambition record. The pact is an ordinary ALLIANCE (for allied(), the brakes
and the prune) while it stands, but a call to arms reaches it only in a war
against the foe it was made against, whichever side struck first (_gate's code
"aim", promised_to). A call on it the lord lets lapse unanswered breaks it
(the silence was a refusal).

BRAKES (consent time): not with one's own de facto liege or vassal, not while
at war with each other, at most MAX_ALLIES (4) per realm. A war declared
between two allied houses ends their pact (on_declare).

INSTRUMENTS (diplomacy.register_kind; peace_terms.py is the worked example):
  alliance_offer / alliance_reply   needs a live bond; the acceptance formula
  call_to_arms / call_reply         the war's leader calls an ally
Every verdict is FIXED NARRATION (NO CANNED VOICE: never a soul's
first-person line, never the post engine's understudy). SEAM: payload['cover']
is where the shared model-written covering line (3.4) is filled in later; with
none, the letter is narration only. No prompt text lives here.

CALLS (F9). Gated at SENDING, ARRIVAL and ANSWER: the war still herald or
raging; the ally not already in a war (busy), not of the foe's realm (his
liege or vassal on the other side: the realm comes first, no break), no truce
with the foe. A conflicted ally (allied to BOTH leaders) sits out with no
break and no cost. An unconflicted refusal breaks the pact, the caller's
regard of the ally falls 20, so does every other ally of the caller's, and the
court tells it publicly ("X failed his ally"). A call still riding or
unanswered when the war ends is void (on_war_end; the daily sweep re-voids,
because a peace struck INSIDE a diplomacy arrival hook cannot save the
courier state its own caller is about to overwrite).

THE AI. `ai_calls` (called from war_engine._declare_war for the attacker and
war_engine._instrument_effect, after the ultimatum check, for the defender)
makes the AI leader call his two strongest unconflicted allies as courier
instruments - never inside a war transaction. `ai_month` offers at most ONE
alliance a month world-wide, to a ruler already bound by marriage.

JOINING is war_engine.join_side (COMMIT_ALLY across the ally's realm; the
leader keeps the orders and the terms). v1 limit: breaking a pact while the
ally's banners are in the field does not recall them - they ride home at
peace as every contribution does.
"""
import datetime
import json
import zlib

from db import diplomacy as dp
from db import kin
from db import pass_memo
from db import ruler_mind

MAX_ALLIES = 4
CALL_MAX_PER_SIDE = 2
BROKEN_KEEP = 40
BREAK_OPINION = -30          # the other house, when one breaks a pact
REFUSE_OPINION = -20         # the caller's, and every other ally's, of a refuser
AI_OFFER_P = 0.30            # base chance the month's offer is made at all
AI_CALL_MAX = 2              # allies an AI leader calls per side
OFFER_EXPIRE_DAYS = 90       # an alliance offer unanswered by the lord this long lapses
CALL_WAIT_DAYS = 45          # a call unanswered by the lord this long lapses
AI_WAR_MIN_P = 0.25          # an ambitious ruler does not send a war-pact offer his mark would likely refuse
AI_WAR_TRIES = 4             # candidates weighed for one ambition's offer in a month
AI_WAR_CANDIDATES = 12       # lords gathered (rivals, foes, the faithful) before the keyed ranking
_HOLY_CAUSES = ("cb_holy_war", "cb_excommunicated")
EXCOM_ALLIANCE_PENALTY = 0.25
_TIER_RANK = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}


def _we():
    from db import war_engine
    return war_engine


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _today(conn):
    return dp._today(conn)


def month_key(day):
    d = datetime.date.fromordinal(int(day))
    return d.year * 12 + d.month


def pair_key(ta, tb):
    return "|".join(sorted((ta, tb)))


# ---------------------------------------------------------------------- state

def _blank():
    return {"consents": {}, "calls": {}, "broken": [], "ai_month": 0, "month": 0,
            "word": [], "sought": {}}


def ensure_schema(conn):
    """DDL: never call it inside a transaction."""
    try:
        from db import schema
        schema.ensure_migrations(conn)
    except Exception:
        pass


@pass_memo.memo("alliances.state_raw", r"alliance_state")
def _state_raw(conn):
    """The raw alliance_state blob. Read once per daily pass between writes
    (db/pass_memo.py: any write naming alliance_state drops it): the war pass's
    monthly re-judge reads the store per ambition and per candidate. The JSON
    is parsed fresh by every load_state, so no caller shares a dict."""
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.alliance_state")
    except Exception:
        ensure_schema(conn)
        try:
            row = _one(conn, "MATCH (g:GameState) RETURN g.alliance_state")
        except Exception:
            row = None
    return (row[0] if row and row[0] else "") or ""


def load_state(conn):
    raw = _state_raw(conn)
    st = {}
    if raw:
        try:
            st = json.loads(raw)
        except Exception:
            st = {}
    if not isinstance(st, dict):
        st = {}
    base = _blank()
    for k, v in base.items():
        if not isinstance(st.get(k), type(v)):
            st[k] = v
    return st


def save_state(conn, st):
    st["broken"] = list(st.get("broken") or [])[-BROKEN_KEEP:]
    conn.execute("MATCH (g:GameState) SET g.alliance_state = $s",
                 {"s": json.dumps(st)})
    invalidate()


_CACHE = {"key": None, "lieges": None, "allied": {}, "allies": {}, "wst": None}


def invalidate():
    _CACHE["key"] = None
    _CACHE["lieges"] = None
    _CACHE["allied"] = {}
    _CACHE["allies"] = {}
    _CACHE["wst"] = None


def _cache(conn):
    key = (id(conn), _today(conn))
    if _CACHE["key"] != key:
        _CACHE.update({"key": key, "lieges": None, "allied": {}, "allies": {}, "wst": None})
    return _CACHE


def _war_state(conn):
    """The saved war state (its "ambitions" are what a war-pact rests on), read
    once a day. The daily pass saves it at its end, so a pact reads the
    ambitions as the last pass left them."""
    c = _cache(conn)
    if c["wst"] is None:
        try:
            c["wst"] = _we()._load_state(conn)
        except Exception:
            c["wst"] = {}
    return c["wst"]


def _ambition_live(conn, top, against, wst=None):
    """Does `top` nurse a war upon `against` (war_engine's ambition store)?
    `wst`: the in-memory war state of a caller inside the daily pass."""
    if not top or not against:
        return False
    if not isinstance(wst, dict):
        wst = _war_state(conn)
    a = (wst.get("ambitions") or {}).get(top)
    return bool(isinstance(a, dict) and a.get("target_top") == against)


def _war_between(conn, top, against):
    """A live war (herald or raging) between `top`'s banner and `against`'s,
    whichever struck first: a war-pact made for a war its sender meant to make
    stands as well when the target strikes him first."""
    we = _we()
    for w in we.active_wars(conn):
        if w["status"] not in ("herald", "raging"):
            continue
        atk, dfn = we.side_tops(w, "attacker"), we.side_tops(w, "defender")
        if (top in atk and against in dfn) or (against in atk and top in dfn):
            return True
    return False


def _pact_holds(conn, ta, tb, con, wst=None):
    """Does the consent `con` between `ta` and `tb` hold today? A live marriage
    bond, else - for a war-pact (it carries "against") - the ambition it was
    made for, or the war that ambition became."""
    if bond_between(conn, ta, tb):
        return True
    against = (con or {}).get("against")
    if not against:
        return False
    by = con.get("by") or ta
    return (_ambition_live(conn, by, against, wst)
            or _ambition_live(conn, against, by, wst)
            or _war_between(conn, by, against))


def _pact_aims_at(conn, ta, tb, con, foe_tops):
    """Does the consent `con` between `ta` and `tb` reach a war whose OTHER side
    is `foe_tops`? A marriage-bound pact is an ordinary alliance and reaches
    every war; a pure WAR-PACT (it carries "against", no bond behind it) was
    made for one foe and reaches only the war against him (Argon, war-ambition
    P2 review 10-26: a partner's quarrel with a third realm called the other
    into it, and refusing broke the pact and cost -20 opinion)."""
    against = (con or {}).get("against")
    if not against:
        return True
    if bond_between(conn, ta, tb):
        return True
    return against in foe_tops


# ----------------------------------------------------------- titles and souls

def lieges(conn):
    """{title: de facto liege}, read once a day."""
    c = _cache(conn)
    if c["lieges"] is None:
        c["lieges"] = {r[0]: r[1] for r in _rows(
            conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
                  "RETURN a.id, b.id")}
    return c["lieges"]


def _chain(lg, tid):
    out, seen = [], set()
    cur = tid
    while cur in lg and cur not in seen and len(seen) < 8:
        seen.add(cur)
        cur = lg[cur]
        out.append(cur)
    return out


def related(conn, ta, tb):
    """Is one title the other's de facto liege or vassal (at any depth)?"""
    lg = lieges(conn)
    return tb in _chain(lg, ta) or ta in _chain(lg, tb)


@pass_memo.memo("alliances.ruler_of", r"HOLDS_TITLE|is_dead")
def ruler_of(conn, tid):
    row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                     "WHERE coalesce(c.is_dead, false) = false "
                     "RETURN c.id ORDER BY c.id", {"t": tid})
    return row[0] if row else None


@pass_memo.memo("alliances.top_of", r"HOLDS_TITLE|\btier\b")
def top_of(conn, cid):
    """The highest title a soul holds (tier, then id), or ''."""
    best = None
    for tid, tier in _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                                 "(t:TitleNode) RETURN t.id, t.tier", {"c": cid}):
        key = (-_TIER_RANK.get(tier or "", 0), tid)
        if best is None or key < best[0]:
            best = (key, tid)
    return best[1] if best else ""


def realm_key(conn, tid):
    """The pact-key title of a realm named by ANY title it holds: the
    highest title its ruler holds. A war's leader title may be a duchy the
    king also holds; the pact is keyed by his crown."""
    r = ruler_of(conn, tid)
    return (top_of(conn, r) if r else "") or tid


def title_name(conn, tid):
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": tid})
    return _we()._strip(row[0]) if row and row[0] else (tid or "")


def _tier_of(conn, tid):
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": tid})
    return (row[0] if row else "") or ""


def _edge(conn, table, a, b):
    if not a or not b:
        return 0
    row = _one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                     f"(y:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b})
    try:
        return int(row[0]) if row and row[0] is not None else 0
    except (TypeError, ValueError):
        return 0


def _values(conn, cid):
    try:
        from db import temperament
        return temperament.values_of(conn, cid)
    except Exception:
        return {}


# ----------------------------------------------------------------- the bond

@pass_memo.memo("alliances.bond", r"HOLDS_TITLE|is_dead|IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|BETROTHED_TO")
def bond_between(conn, ta, tb):
    """The live marriage or promise binding the houses of two realms:
    {"a": cid, "b": cid, "kind": 'married'|'betrothed'} (a of ta's house, b of
    tb's), or None. Married is preferred."""
    ra, rb = ruler_of(conn, ta), ruler_of(conn, tb)
    if not ra or not rb or ra == rb:
        return None
    ka, kb = sorted(kin.close_kin(conn, ra)), sorted(kin.close_kin(conn, rb))
    for rel, kind in (("MARRIED_TO", "married"), ("BETROTHED_TO", "betrothed")):
        for x, y in _rows(
                conn, f"MATCH (a:Character)-[:{rel}]-(b:Character) "
                      f"WHERE a.id IN $A AND b.id IN $B "
                      f"RETURN a.id, b.id ORDER BY a.id, b.id",
                {"A": ka, "B": kb}):
            return {"a": x, "b": y, "kind": kind}
    return None


def allied(conn, ta, tb, ctx=None, wst=None):
    """Do these two realms stand allied TODAY (derived; see the module
    docstring)? `ctx` is accepted for callers that hold a WarContext and is
    not needed. `wst`: the war state a caller INSIDE the daily pass holds in
    memory (not yet saved): a war-pact reads its ambition from it, and the
    answer is neither read from nor written to the day's cache - that cache is
    keyed by the landing date, so on a multi-day jump it would carry one
    simulated day's answer to every other (a month played day by day must equal
    one jump)."""
    if not ta or not tb or ta == tb:
        return False
    key = pair_key(ta, tb)
    c = _cache(conn)
    if wst is None and key in c["allied"]:
        return c["allied"][key]
    ok = False
    con = load_state(conn)["consents"].get(key)
    if con is not None and not related(conn, ta, tb):
        ok = _pact_holds(conn, ta, tb, con, wst)
    if wst is None:
        c["allied"][key] = ok
    return ok


def allies_of(conn, top, wst=None):
    """The realm tops allied with `top` today, sorted. Cached per day (not
    when a caller hands its in-memory war state `wst`: see allied)."""
    c = _cache(conn)
    if wst is None and top in c["allies"]:
        return list(c["allies"][top])
    out = []
    for key in sorted(load_state(conn)["consents"]):
        a, _s, b = key.partition("|")
        if top not in (a, b):
            continue
        other = b if top == a else a
        if allied(conn, top, other, None, wst):
            out.append(other)
    if wst is None:
        c["allies"][top] = out
    return list(out)


def _at_war_pair(conn, ta, tb):
    """Are these two titles on opposite sides of a live war (leaders or
    allies)?"""
    we = _we()
    for w in we.active_wars(conn):
        a_side, d_side = we.side_tops(w, "attacker"), we.side_tops(w, "defender")
        if (ta in a_side and tb in d_side) or (ta in d_side and tb in a_side):
            return True
    return False


def consent_why(conn, ta, tb):
    """'' when a pact between these realms may be sealed now, else why not
    (the brakes)."""
    if not ta or not tb or ta == tb:
        return "a house cannot ally itself"
    if not ruler_of(conn, ta) or not ruler_of(conn, tb):
        return "one of the thrones stands empty"
    if related(conn, ta, tb):
        return "a sworn liege and his vassal need no pact"
    if _at_war_pair(conn, ta, tb):
        return "they are at war with each other"
    if allied(conn, ta, tb):
        return ""
    for t in (ta, tb):
        if len(allies_of(conn, t)) >= MAX_ALLIES:
            return "a realm may hold no more than four alliances"
    return ""


def consent(conn, ta, tb, day, marriage=None, deed=False, against=""):
    """Seal the pact between two realms (B1's match instrument and world gen
    call this lazily - keep the signature). Idempotent; the brakes apply.
    `marriage` records the pair [cid, cid] whose bond it rests on. `against`
    (war-ambition P2) makes it a WAR-PACT: it rests on the sender's ambition
    against that realm instead of a bond (see the module docstring). Returns
    True when the pact stands (written now or already), False when a brake
    refuses it. The bond itself is NOT required here (the instrument asks for
    it; world gen may seal the pact beside the marriage in either order) -
    validity is derived.
    `deed` (Past as Deeds D3, R9): mint `alliance_formed` when the pact is
    NEWLY sealed. LIVE callers only (the match instrument) - world-gen's
    founding consents are the Annals' (and run inside a generation
    transaction, where deeds.record is forbidden). No transaction is open at
    the live call."""
    # Callers may name any title of the realm (B1 names the highest each
    # ruler holds); the pact is keyed by the crown, as realm_key says.
    ta, tb = realm_key(conn, ta), realm_key(conn, tb)
    if consent_why(conn, ta, tb):
        return False
    st = load_state(conn)
    key = pair_key(ta, tb)
    if key not in st["consents"] or not allied(conn, ta, tb):
        st["consents"][key] = {"since": int(day), "by": ta,
                               "marriage": [m for m in (marriage or [])][:2]}
        if against:
            st["consents"][key]["against"] = against
        save_state(conn, st)
        if deed:
            try:
                from db import life_deeds
                life_deeds.alliance_formed(conn, ta, tb, int(day))
            except Exception as exc:
                print(f"[alliances] alliance deed skipped: {exc}")
    return True


def _record_broken(st, key, day, why, conn=None, breaker=None):
    """Note a pact's end in the state and (Past as Deeds D3, R9) mint
    `alliance_broken` once, whichever of the four lanes ended it. `conn` is
    passed by every caller; `breaker` is the title that broke it (None when
    the bond between the houses simply ended). No transaction is open at any
    caller."""
    st["broken"].append({"pair": key, "day": int(day), "why": str(why)})
    if conn is not None:
        try:
            a, _s, b = key.partition("|")
            from db import life_deeds
            life_deeds.alliance_broken(conn, a, b, int(day), why=str(why),
                                       breaker=breaker)
        except Exception as exc:
            print(f"[alliances] broken-pact deed skipped: {exc}")


def _bm_sits_out(conn, ally_cid, day_ord=None):
    if not ally_cid: return False
    try:
        from db import blackmail as _bm
        fn = getattr(_bm, "sits_out_alliance", None)
        if not callable(fn): return False
        try: return bool(fn(conn, ally_cid, day_ord=day_ord))
        except TypeError: return bool(fn(conn, ally_cid))
    except Exception: return False


def _recall_war_allies(conn, ta, tb, day):
    """Pull an ally's banners cleanly from any active war shared with `ta`/`tb`."""
    we, ta, tb = _we(), realm_key(conn, ta), realm_key(conn, tb)
    if not ta or not tb or ta == tb: return 0
    pulled = 0
    for w in we.active_wars(conn):
        if w.get("status") not in ("herald", "raging"): continue
        hosts = None
        for side in ("attacker", "defender"):
            lead = realm_key(conn, w["attacker_title"] if side == "attacker" else w["defender_title"])
            als = we.war_allies(w, side)
            ally_t = tb if (lead == ta and tb in als) else (ta if (lead == tb and ta in als) else "")
            if not ally_t: continue
            hosts = we._hosts_of(conn, w["id"]) if hosts is None else hosts
            host = hosts.get(side) or {"side": side, "banners": 0, "contributions": "{}", "detail": "{}", "state": "disbanded"}
            rec = we.recall_host_titles(conn, w, host, [ally_t], as_ally=True, day_ord=day)
            pulled += int(rec.get("pulled") or 0)
            if rec.get("pulled", 0) > 0:
                try: we._mint_event(conn, w, f"ally_recalled_{ally_t}", int(day), f"With the pact ended, {title_name(conn, ally_t)} recalled his banners from the host.")
                except Exception: pass
    return pulled


def break_alliance(conn, ta, tb, day, by_tid=None):
    """Break the pact: removes consent, -30 opinion, and recalls any active-war ally banners."""
    if not allied(conn, ta, tb):
        return {"ok": False, "reason": "no alliance stands between you",
                "lines": []}
    by = by_tid if by_tid in (ta, tb) else ta
    other = tb if by == ta else ta
    st = load_state(conn)
    key = pair_key(ta, tb)
    st["consents"].pop(key, None)
    _record_broken(st, key, day,
                   f"broken by {title_name(conn, by)}", conn=conn, breaker=by)
    save_state(conn, st)
    _we()._bump_opinion(conn, ruler_of(conn, other), ruler_of(conn, by),
                        BREAK_OPINION)
    _recall_war_allies(conn, ta, tb, day)
    return {"ok": True, "lines": [
        f"The pact with {title_name(conn, other)} is broken. They will "
        f"remember who broke it."]}


def end_with_match(conn, ruler_a, ruler_b, pair, day, breaker_cid=None):
    """A sealed match BROKEN off (deed reactions P3: a ruler relented on an
    appeal after binding - db/contracts.py): the pact sealed beside it
    (matches._seal_promise -> consent(marriage=[ours, theirs])) rested on that
    very promise and ends with it - at once, not at the monthly prune, and
    even where another bond between the houses would keep the derived pact
    standing. Only a consent whose `marriage` IS this pair. The broken
    match's own deed carries the other house's grievance; this records the
    pact's end (alliance_broken, the breaker's realm). -> True when ended."""
    if not ruler_a or not ruler_b or not pair:
        return False
    ta, tb = top_of(conn, ruler_a), top_of(conn, ruler_b)
    if not ta or not tb:
        return False
    ta, tb = realm_key(conn, ta), realm_key(conn, tb)
    st = load_state(conn)
    key = pair_key(ta, tb)
    con = st["consents"].get(key)
    if not con or set(con.get("marriage") or []) != {c for c in pair if c}:
        return False
    st["consents"].pop(key, None)
    by = None
    if breaker_cid:
        bt = top_of(conn, breaker_cid)
        by = realm_key(conn, bt) if bt else None
    _record_broken(st, key, day, "the match it rested on was broken off",
                   conn=conn, breaker=by)
    save_state(conn, st)
    invalidate()
    _recall_war_allies(conn, ta, tb, day)
    return True


def on_declare(conn, war_id, atk, dfn, day):
    """A war between two allied houses ends their pact (no bond outlives
    blood spilt between the houses). Idempotent, cheap when no pact stands."""
    # A war now stands between these realms: every pact that rests on a war or
    # an ambition (_pact_holds) reads differently, so the day's cache goes
    # whether or not a pact between THEM stands (on a multi-day jump the cache
    # key is the landing date and would otherwise carry the old answers on).
    invalidate()
    st = load_state(conn)
    if not st["consents"]:
        return
    rk_a, rk_d = realm_key(conn, atk), realm_key(conn, dfn)
    key = pair_key(rk_a, rk_d)
    if key not in st["consents"]:
        return
    st["consents"].pop(key, None)
    _record_broken(st, key, day, "war between the houses", conn=conn,
                   breaker=rk_a)
    save_state(conn, st)
    _recall_war_allies(conn, rk_a, rk_d, day)


def _prune_dead(conn, st, day):
    """Drop the consents whose bond is gone, so a marriage made years later
    cannot revive a pact nobody renewed. Monthly. A WAR-PACT (no marriage
    behind it) whose ambition died without a war lapses quietly: no
    alliance_broken deed, for nothing was betrayed. The sought-lists of
    realms that nurse no war any more are cleared with them."""
    gone = []
    for key in sorted(st["consents"]):
        a, _s, b = key.partition("|")
        invalidate()
        if not allied(conn, a, b):
            gone.append(key)
    for key in gone:
        con = st["consents"].pop(key, None) or {}
        a, _s, b = key.partition("|")
        _recall_war_allies(conn, a, b, day)
        if con.get("against") and not con.get("marriage"):
            continue
        _record_broken(st, key, day, "the bond between the houses ended",
                       conn=conn)
    sought = st.get("sought") or {}
    for top in sorted(sought):
        rec = sought[top]
        if not isinstance(rec, dict) or not _ambition_live(conn, top, rec.get("target")):
            sought.pop(top, None)
    return gone


# ------------------------------------------------------- war facts and gates

def _war_live(conn, war_id):
    we = _we()
    w = next((x for x in we.active_wars(conn) if x["id"] == war_id), None)
    return w if w and w["status"] in ("herald", "raging") else None


def _gate(conn, war, side, ally_top, ctx):
    """(code, text): '' when the ally may be called into this war now. Codes:
    over, own, busy, realm, truce, aim."""
    we = _we()
    if not war or war["status"] not in ("herald", "raging"):
        return "over", "the war is already done"
    if we._det(war.get("detail")).get("private") and war.get("cb") != "cb_independence":
        return "private", "a private quarrel within one realm calls no foreign allies"
    foe = "defender" if side == "attacker" else "attacker"
    mine = we.side_tops(war, side)
    foes = we.side_tops(war, foe)
    if ally_top in mine or ally_top in foes:
        return "own", "he already stands in this war"
    if ally_top in we._tops_at_war(we.active_wars(conn)):
        return "busy", "he is at war himself"
    for f in foes:
        if related(conn, ally_top, f):
            return "realm", "his own realm stands on the other side"
    for f in foes:
        if ctx.truce_between(ally_top, f):
            return "truce", "a truce binds him to the foe"
    # A war-pact was made against one foe (_pact_aims_at): the caller's quarrel
    # with another realm is not its business, and refusing it breaks nothing.
    leader = war["attacker_title"] if side == "attacker" else war["defender_title"]
    lk = realm_key(conn, leader)
    con = load_state(conn)["consents"].get(pair_key(lk, ally_top))
    if con and not _pact_aims_at(conn, lk, ally_top, con, set(foes)):
        return "aim", "his pact with the caller was made against another foe"
    if _bm_sits_out(conn, ruler_of(conn, ally_top), getattr(ctx, "day_ord", None)):
        return "blackmail", "a sworn favour binds him to sit out this quarrel"
    return "", ""


def _conflicted(conn, war, ally_top):
    return (allied(conn, ally_top, realm_key(conn, war["attacker_title"]))
            and allied(conn, ally_top, realm_key(conn, war["defender_title"])))


def _strength_side(conn, ctx, war, side):
    we = _we()
    return sum(ctx.strength(t) for t in we.side_tops(war, side))


def _is_broke(conn, ctx, ally_top):
    """Cannot keep half his realm's banners fed for the war chest's sixty
    days (the declaration gate's own measure, at COMMIT_ALLY)."""
    we = _we()
    need = int(ctx.strength(ally_top) * we.COMMIT_ALLY / 100.0
               * we.WAR_CHEST_UPKEEP * we.WAR_CHEST_DAYS) + 1
    return ctx.gold(ally_top) < need


def call_p(conn, ctx, war, side, ally_top, caller_cid, ally_cid):
    """Ally's chance of answering a call, clamped to [0.05, 0.95]."""
    we = _we()
    foe = "defender" if side == "attacker" else "attacker"
    foe_cid = ruler_of(conn, war["defender_title"] if side == "attacker" else war["attacker_title"])
    v = _values(conn, ally_cid)
    p = (0.45 + 0.20 * v.get("honour", 0) / 100.0
         + 0.20 * _edge(conn, "OPINION_OF", ally_cid, caller_cid) / 100.0
         + 0.10 * _edge(conn, "TRUST_OF", ally_cid, caller_cid) / 100.0
         - (0.20 * _edge(conn, "OPINION_OF", ally_cid, foe_cid) / 100.0 if foe_cid else 0.0))
    if _strength_side(conn, ctx, war, side) >= _strength_side(conn, ctx, war, foe):
        p += 0.10
    busy = we._tops_at_war(we.active_wars(conn))
    if ally_top not in busy and ctx.realm_top(ally_top) in busy:
        p -= 0.35
    if _is_broke(conn, ctx, ally_top):
        p -= 0.15
    try:
        from db import manpower as _mp
        p -= 0.10 * min(3, int(_mp.missed_wage_months(conn, ally_top) or 0))
    except Exception:
        pass
    return max(0.05, min(0.95, p))


def _excom_penalty(conn, sender_cid, rec_cid):
    """Excommunication acceptance penalty for pious same-faith rulers."""
    if not sender_cid or not rec_cid: return 0.0
    try:
        from db import outfit_store, religion, religion_catalog as _rc, religion_mechanics as _rm
        if not outfit_store.has_column(conn, "Character", "excommunicated"): return 0.0
        sr = _one(conn, "MATCH (c:Character {id: $s}) RETURN coalesce(c.excommunicated, false)", {"s": sender_cid})
        if not sr or not bool(sr[0]): return 0.0
        sf, rf = religion.religion_of(conn, sender_cid)[0], religion.religion_of(conn, rec_cid)[0]
        if not sf or not rf or _rc.resolve_id(sf) != _rc.resolve_id(rf): return 0.0
        rr = _one(conn, "MATCH (c:Character {id: $r}) RETURN coalesce(c.piety, 0), coalesce(c.visible_traits, []), coalesce(c.values, [])", {"r": rec_cid})
        piety, vis, vals = rr if rr else (0, [], [])
        vis_s, val_s = set(vis or ()), set(vals or ())
        if "Cynical" not in vis_s and ("Zealous" in (vis_s | val_s) or int(piety or 0) >= 50 or _rm.is_faith_clergy(conn, rec_cid, rf)):
            return EXCOM_ALLIANCE_PENALTY
    except Exception: pass
    return 0.0


def alliance_p(conn, sender_cid, rec_cid, ta, tb, day, via="letter", against=""):
    """The receiver's chance of accepting an alliance (3.2, exactly as
    written): 0.35 + 0.30 opinion/100 + 0.10 trust/100 + 0.10 honour/100 +
    0.05 sociability/100 + 0.10 if they share a rival or an enemy at war -
    0.15 if the sender is at war now (he would be called at once) + the
    embassy bonus (or 0.10 through a resident envoy). A WAR-PACT (`against`)
    shares its foe when the receiver is that realm's rival or enemy too."""
    v = _values(conn, rec_cid)
    p = 0.35 + 0.30 * _edge(conn, "OPINION_OF", rec_cid, sender_cid) / 100.0 \
        + 0.10 * _edge(conn, "TRUST_OF", rec_cid, sender_cid) / 100.0 \
        + 0.10 * v.get("honour", 0) / 100.0 \
        + 0.05 * v.get("sociability", 0) / 100.0
    if _shares_foe(conn, sender_cid, rec_cid, ta, tb) \
            or (against and _foe_of_target(conn, rec_cid, against)):
        p += 0.10
    if ta in _we()._tops_at_war(_we().active_wars(conn)):
        p -= 0.15
    p += dp.embassy_bonus(conn, sender_cid, tb, day)
    if via == "envoy":
        p += 0.10
    # C6b: a sounding by an envoy (or a kinswoman abroad) of this very alliance
    try:
        p += dp.sounded_bonus(conn, "alliance", f"{ta}|{tb}", day)
    except Exception:
        pass
    p -= _excom_penalty(conn, sender_cid, rec_cid)
    return p


def _foes_of(conn, top):
    we = _we()
    out = set()
    for w in we.active_wars(conn):
        for side, foe in (("attacker", "defender"), ("defender", "attacker")):
            if top in we.side_tops(w, side):
                out.update(we.side_tops(w, foe))
    return out


def _shares_foe(conn, cid_a, cid_b, ta, tb):
    ra = {r[0] for r in _rows(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-"
                                    "(r:Character) RETURN DISTINCT r.id", {"a": cid_a})}
    rb = {r[0] for r in _rows(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-"
                                    "(r:Character) RETURN DISTINCT r.id", {"a": cid_b})}
    if ra & rb:
        return True
    return bool(_foes_of(conn, ta) & _foes_of(conn, tb))


def _foe_of_target(conn, cid, target):
    """Is the soul `cid` a rival of the ruler of `target`, or is his realm at
    war with it? (The foe a war-pact's two houses share.)"""
    rt = ruler_of(conn, target)
    if rt and _rows(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) "
                          "RETURN a.id", {"a": cid, "b": rt}):
        return True
    top = top_of(conn, cid)
    return bool(top) and target in _foes_of(conn, top)


# ----------------------------------------------------------------- narration

def _nm(conn, cid):
    return dp.label_of(conn, dp.player_id(conn), cid)


def _war_names(conn, war_id):
    from db import peace_terms
    w = peace_terms._war_any(conn, war_id)
    if not w:
        return "a war", "", ""
    n = peace_terms._names(w)
    return f"the war of {n['attacker']} upon {n['defender']}", n["attacker"], n["defender"]


def _war_cause(conn, war_id):
    """The war's cause as the heralds name it ('' when unknown)."""
    from db import peace_terms
    w = peace_terms._war_any(conn, war_id)
    if not w:
        return ""
    return str(_we()._det(w["detail"]).get("cb_name") or "")


def _cover(p):
    c = str((p or {}).get("cover") or "").strip()
    return f" {c}" if c else ""


def _narrate_alliance_offer(conn, inst):
    p = inst.get("payload") or {}
    a, b = _nm(conn, inst["from_cid"]), _nm(conn, inst["to_cid"])
    if p.get("against"):
        return (f"{a} offers {b} an alliance of their two houses against "
                f"{title_name(conn, p['against'])}." + _cover(p))
    return (f"{a} offers {b} an alliance of their two houses, the bond "
            f"between them its pledge." + _cover(p))


def _narrate_alliance_reply(conn, inst):
    p = inst.get("payload") or {}
    a = _nm(conn, inst["from_cid"])
    out = p.get("outcome")
    if out == "accepted":
        text = f"{a} has accepted; the two houses stand allied."
    elif out == "void":
        text = f"The offer of alliance no longer stood when it reached {a}."
    else:
        text = f"{a} has refused the alliance."
    return text + _cover(p)


def _narrate_call(conn, inst):
    p = inst.get("payload") or {}
    a, b = _nm(conn, inst["from_cid"]), _nm(conn, inst["to_cid"])
    wl, atk, dfn = _war_names(conn, p.get("war_id", ""))
    side = p.get("side")
    cause_for = atk if side == "attacker" else dfn
    cause = _war_cause(conn, p.get("war_id", ""))
    return (f"In {wl}{', over ' + cause if cause else ''}, {a} calls {b} to "
            f"arms on the side of {cause_for or 'his house'}." + _cover(p))


def _narrate_call_reply(conn, inst):
    p = inst.get("payload") or {}
    a = _nm(conn, inst["from_cid"])
    out = p.get("outcome")
    if out == "joined":
        text = f"{a} has answered the call; his banners join the host."
    elif out == "sat_out":
        text = (f"{a} is allied to both houses and stands aside, breaking "
                f"faith with neither.")
    elif out == "cannot":
        text = f"{a} cannot answer the call; the pact stands."
    elif out == "realm":
        text = (f"{a} cannot take the field against his own realm; the pact "
                f"stands.")
    elif out == "void":
        text = f"The war was done before the call reached {a}."
    else:
        text = f"{a} has refused the call; the pact is broken."
    return text + _cover(p)


# ------------------------------------------------------- reply envelopes

def _spawn_reply(kind, inst, outcome, extra=None):
    """The reply rides back only to a LORD who sent the instrument: an AI
    caller learns nothing by letter (its state is the ledger)."""
    pl = {"outcome": outcome, "cover": ""}
    pl.update(extra or {})
    return {"spawn": {"kind": kind, "from_cid": inst["to_cid"],
                      "to_cid": inst["from_cid"],
                      "from_title": inst.get("to_title", ""),
                      "to_title": inst.get("from_title", ""),
                      "payload": pl, "reply_of": inst["id"]}}


def _settle(inst, state, answer, day):
    inst["state"] = state
    inst["answer"] = answer
    inst["answered_day"] = int(day)


# ------------------------------------------------------- the alliance offer

def offer_why(conn, ta, tb, against=""):
    """'' when `ta` may offer `tb` an alliance now, else the reason. A marriage
    bond is the usual ground; a WAR-PACT (`against`) takes in its place a live
    ambition of `ta` upon that realm (war_engine's store)."""
    if not ta or not tb:
        return "name the house"
    if allied(conn, ta, tb):
        return "you are already allied"
    why = consent_why(conn, ta, tb)
    if why:
        return why
    if against:
        if against in (ta, tb):
            return "a house cannot ally against itself"
        if not (_ambition_live(conn, ta, against) or _ambition_live(conn, against, ta)):
            return "no war is in the making"
        return ""
    if not bond_between(conn, ta, tb):
        return "no marriage binds your houses"
    return ""


def _riding_offer(conn, from_cid, to_cid):
    st = dp.load_state(conn)
    for i in st["instruments"].values():
        if i.get("kind") == "alliance_offer" and i.get("state") in ("riding", "arrived") \
                and {i.get("from_cid"), i.get("to_cid")} == {from_cid, to_cid}:
            return i
    return None


def send_offer(conn, sender_cid, ta, tb, day, *, via="letter", immediate=False,
               ai=False, against=""):
    """Seal and send an alliance_offer from the ruler of `ta` to the ruler of
    `tb`. `against`: a war-pact upon that realm (no marriage behind it).
    {"ok", "reason"?, "arrive_day", "inst_id", "lines"}."""
    why = offer_why(conn, ta, tb, against)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    rec = ruler_of(conn, tb)
    if _riding_offer(conn, sender_cid, rec):
        return {"ok": False, "reason": "an offer between you is already on the road",
                "lines": []}
    bond = bond_between(conn, ta, tb)
    pid = dp.player_id(conn)
    payload = {"ta": ta, "tb": tb, "ask": bool(rec == pid), "via": via,
               "marriage": [bond["a"], bond["b"]] if bond else [], "cover": ""}
    if against:
        payload["against"] = against
    sent = dp.send(conn, "alliance_offer", sender_cid, rec, payload, int(day),
                   from_title=ta, to_title=tb, immediate=immediate)
    dp.after_commit(conn, sent["letters"])
    n = int(sent["arrive_day"]) - int(day)
    return {"ok": True, "sent": True, "arrive_day": int(sent["arrive_day"]),
            "inst_id": sent["id"],
            "lines": [] if ai else [
                "Your offer is sealed and the herald rides, and should reach "
                f"them in {n} day{'s' if n != 1 else ''}." if n else
                "Your offer is put into their hands."]}


def offer(conn, ally_tid, via="letter", immediate=False):
    """The player's offer of alliance to the realm of `ally_tid`."""
    we = _we()
    pid, top, _k = we._player_war_title(conn)
    if not pid or not top:
        return {"ok": False, "reason": "you hold no banner", "lines": []}
    return send_offer(conn, pid, top, realm_key(conn, ally_tid), _today(conn),
                      via=via, immediate=immediate)


def _remember_answer(conn, inst, rec, ok):
    """The ruler who answered an alliance offer remembers what he decided (ruler_mind: only when
    it touches the lord's realm or a soul the lord knows). Never raises."""
    try:
        p = inst.get("payload") or {}
        sender = inst.get("from_cid")
        ruler_mind.reconcile("alliance_offer", inst.get("id", ""), "accept" if ok else "refuse")
        ruler_mind.note(
            conn, rec, "alliance_offer",
            f"{ruler_mind._name(conn, rec)} {'accepted' if ok else 'refused'} the alliance "
            f"offered by {ruler_mind._name(conn, sender)} of {title_name(conn, p.get('ta', ''))}"
            f" with {title_name(conn, p.get('tb', ''))}",
            others=[sender], ref=inst.get("id", ""))
    except Exception as exc:
        print(f"[alliances] answer not remembered: {exc}")


def _arrive_offer(conn, inst, day):
    p = inst.get("payload") or {}
    ta, tb = p.get("ta", ""), p.get("tb", "")
    pid = dp.player_id(conn)
    # Face to face the answer is given on the spot (the caller reads the
    # verdict); a reply letter days later would duplicate it. A letter or an
    # envoy's word still has to ride home.
    sender_player = (inst.get("from_cid") == pid
                     and p.get("via", "letter") != "present")
    against = p.get("against", "")
    why = offer_why(conn, ta, tb, against)
    if why:
        # The bond died (or the war it was for was given up), a brake came
        # down, or the pact already stands on the road: the offer is moot.
        _settle(inst, "void", "void", day)
        inst["void_why"] = why
        return [_spawn_reply("alliance_reply", inst, "void")] if sender_player else []
    if p.get("ask"):
        return []                       # waits on the lord's Accept / Refuse
    rec = inst["to_cid"]
    pr = alliance_p(conn, inst["from_cid"], rec, ta, tb, day, p.get("via", "letter"),
                    against=against)
    ok = h01(f"alliance|{inst['id']}") < pr
    # under the lord's eyes (he sits in this ruler's castle) the ruler's MODEL chooses between
    # the two answers; elsewhere the die stands (ruler_mind, user 11-05)
    m = ruler_mind.choose_binary(
        conn, rec, "alliance_offer", ok, pr,
        {"from": ruler_mind.regard_facts(conn, rec, inst["from_cid"]),
         "his_house": title_name(conn, ta), "your_house": title_name(conn, tb),
         "against": title_name(conn, against) if against else "",
         "pact_of_marriage": bool(p.get("marriage")), "via": p.get("via", "letter"),
         "odds_of_accepting": round(float(pr), 3)}, ref=inst["id"],
        accept_label="accept the alliance", refuse_label="refuse it")
    if m.get("held"):
        return [{"hold": True}]         # the ruler's model is being asked off the tick: next pass
    ok = m["accept"]
    if ok:
        ok = consent(conn, ta, tb, day, p.get("marriage") or [], deed=True,
                     against=against)
    _remember_answer(conn, inst, rec, ok)
    _settle(inst, "answered", "accepted" if ok else "refused", day)
    return [_spawn_reply("alliance_reply", inst, "accepted" if ok else "refused")] \
        if sender_player else []


def _offer_answers(inst):
    if (inst.get("payload") or {}).get("ask"):
        return [{"id": "accept", "label": "Accept the alliance"},
                {"id": "refuse", "label": "Refuse it"}]
    return []


def _answer_offer(conn, inst, choice, day):
    p = inst.get("payload") or {}
    if choice == "refuse":
        return [{"line": "You refuse the alliance."}]
    ta, tb = p.get("ta", ""), p.get("tb", "")
    against = p.get("against", "")
    why = offer_why(conn, ta, tb, against)
    if why:
        return [{"line": f"The offer no longer stands: {why}."}]
    if not consent(conn, ta, tb, int(day), p.get("marriage") or [], deed=True,
                   against=against):
        return [{"line": "The clerks could not seal the pact."}]
    return [{"line": f"The pact is sealed; your house and {title_name(conn, ta)} "
                     f"stand allied."}]


dp.register_kind("alliance_offer", arrive=_arrive_offer, answers=_offer_answers,
                 on_answer=_answer_offer, narrate=_narrate_alliance_offer)
dp.register_kind("alliance_reply", narrate=_narrate_alliance_reply)


# --------------------------------------------------------------- the calls

def _call_id(war_id, side, ally_top, st):
    seq = 0
    while True:
        cid = f"call_{zlib.crc32(f'{war_id}|{side}|{ally_top}|{seq}'.encode()):08x}"
        if cid not in st["calls"]:
            return cid
        seq += 1


def _live_calls(st, war_id, side=None, ally_top=None):
    return [c for c in st["calls"].values()
            if c.get("war_id") == war_id and c.get("state") in ("riding", "asked")
            and (side is None or c.get("side") == side)
            and (ally_top is None or c.get("ally_top") == ally_top)]


def call_why(conn, war, side, ally_top, ctx=None, st=None, wst=None):
    """'' when the leader of `side` may call `ally_top` now (send-time gates:
    the war live, the pact standing, the ally free and of no foreign realm,
    no truce, no call already out, the side's two calls not yet used). `wst`:
    the war pass's in-memory war state (see allied)."""
    we = _we()
    if not war or war["status"] not in ("herald", "raging"):
        return "the war is already done"
    leader = war["attacker_title"] if side == "attacker" else war["defender_title"]
    if not allied(conn, realm_key(conn, leader), ally_top, None, wst):
        return "no alliance stands between you"
    st = st or load_state(conn)
    if _live_calls(st, war["id"], None, ally_top):
        return "that call is still on the road"
    used = len(_live_calls(st, war["id"], side)) + len(we.war_allies(war, side))
    if used >= CALL_MAX_PER_SIDE:
        return "two allies already answer your side"
    ctx = ctx or we.WarContext(conn, _today(conn))
    code, text = _gate(conn, war, side, ally_top, ctx)
    return text if code else ""


def send_call(conn, war_id, side, ally_top, day, *, caller_cid=None,
              immediate=False, ai=False, wst=None):
    """Seal and send a call_to_arms from the leader of `side` to the ally's
    ruler. The call's ledger entry is written BEFORE the send (an immediate
    call arrives inside send and reads it)."""
    war = _war_live(conn, war_id)
    if not war:
        return {"ok": False, "reason": "no such war still stands", "lines": []}
    leader = war["attacker_title"] if side == "attacker" else war["defender_title"]
    ally_top = realm_key(conn, ally_top)
    caller = caller_cid or ruler_of(conn, leader)
    ally_r = ruler_of(conn, ally_top)
    if not caller or not ally_r:
        return {"ok": False, "reason": "there is no one to send to", "lines": []}
    st = load_state(conn)
    ctx = _we().WarContext(conn, int(day))
    why = call_why(conn, war, side, ally_top, ctx, st, wst)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    pid = dp.player_id(conn)
    cid = _call_id(war_id, side, ally_top, st)
    st["calls"][cid] = {"id": cid, "war_id": war_id, "side": side,
                        "caller_top": realm_key(conn, leader), "ally_top": ally_top,
                        "inst_id": "", "day": int(day), "state": "riding",
                        "ai": bool(ai)}
    save_state(conn, st)
    payload = {"call_id": cid, "war_id": war_id, "side": side,
               "caller_tid": leader, "ally_tid": ally_top,
               "ask": bool(ally_r == pid), "cover": ""}
    try:
        sent = dp.send(conn, "call_to_arms", caller, ally_r, payload, int(day),
                       from_title=leader, to_title=ally_top, immediate=immediate)
    except Exception as exc:
        st = load_state(conn)
        st["calls"].pop(cid, None)
        save_state(conn, st)
        print(f"[alliances] call not sent: {exc}")
        return {"ok": False, "reason": "the herald could not ride", "lines": []}
    st = load_state(conn)
    if cid in st["calls"]:
        st["calls"][cid]["inst_id"] = sent["id"]
        save_state(conn, st)
    dp.after_commit(conn, sent["letters"])
    n = int(sent["arrive_day"]) - int(day)
    return {"ok": True, "sent": True, "arrive_day": int(sent["arrive_day"]),
            "inst_id": sent["id"], "call_id": cid,
            "lines": [] if ai else [
                "The call is sealed and the herald rides, and should reach "
                f"{title_name(conn, ally_top)} in {n} day{'s' if n != 1 else ''}."
                if n else "Your call is put into their hands."]}


def call_ally(conn, war_id, ally_tid, side=None, immediate=False):
    """The player, as the leader of a side in a live war, calls an ally."""
    we = _we()
    war = _war_live(conn, war_id)
    if not war:
        return {"ok": False, "reason": "no such war still stands", "lines": []}
    mine = we._player_belligerent(conn, war)
    if not mine:
        return {"ok": False, "reason": "this war is not yours to call allies into",
                "lines": []}
    if side and side != mine:
        return {"ok": False, "reason": "you can only call for your own side",
                "lines": []}
    pid = dp.player_id(conn)
    return send_call(conn, war_id, mine, ally_tid, _today(conn),
                     caller_cid=pid, immediate=immediate)


def ai_calls(conn, war, side, day, wst=None):
    """The AI leader of `side` calls his (at most two) strongest UNCONFLICTED
    allies. Skipped for the lord's own war (he calls from the war card) and
    when no pact exists anywhere (the common case: one tiny read). `wst`: the
    war pass's in-memory war state, so the pacts read the ambitions as this
    very pass holds them (the saved copy is the last day's, or the last
    jump's)."""
    st = load_state(conn)
    if not st["consents"]:
        return []
    we = _we()
    if we._det((war or {}).get("detail")).get("private") and (war or {}).get("cb") != "cb_independence":
        return []
    leader = war["attacker_title"] if side == "attacker" else war["defender_title"]
    foe_leader = war["defender_title"] if side == "attacker" else war["attacker_title"]
    ruler = ruler_of(conn, leader)
    if not ruler:
        return []
    if ruler == dp.player_id(conn):
        # the lord calls from the war card - unless he is a child, whose REGENT calls the
        # pact's allies as an AI leader does (regency_rule)
        try:
            from db import regency_rule
            if not regency_rule.rules(conn, ruler):
                return []
        except Exception as exc:
            print(f"[alliances] regency read skipped: {exc}")
            return []
    foe_key = realm_key(conn, foe_leader)
    cands = [a for a in allies_of(conn, realm_key(conn, leader), wst)
             if a != foe_key and not allied(conn, a, foe_key, None, wst)]
    if not cands:
        return []
    ctx = we.WarContext(conn, int(day))
    cands.sort(key=lambda a: (-ctx.strength(a), a))
    sent = []
    for a in cands:
        if len(sent) >= AI_CALL_MAX:
            break
        r = send_call(conn, war["id"], side, a, int(day), ai=True, wst=wst)
        if r.get("ok"):
            sent.append(r.get("inst_id"))
    return sent


def _apply_refusal(conn, call, war, day):
    """An unconflicted ally refused his caller: the pact is broken, the
    caller's regard of him -20, every other ally of the caller's -20, and the
    court tells it. Returns the public line."""
    we = _we()
    caller_top, ally_top = call["caller_top"], call["ally_top"]
    others = [t for t in allies_of(conn, caller_top) if t != ally_top]
    st = load_state(conn)
    key = pair_key(caller_top, ally_top)
    st["consents"].pop(key, None)
    _record_broken(st, key, day, "refused the call to arms", conn=conn,
                   breaker=ally_top)
    save_state(conn, st)
    ally_r = ruler_of(conn, ally_top)
    for t in [caller_top] + others:
        r = ruler_of(conn, t)
        if r and ally_r and r != ally_r:
            we._bump_opinion(conn, r, ally_r, REFUSE_OPINION)
    line = (f"{title_name(conn, ally_top)} failed his ally "
            f"{title_name(conn, caller_top)} in the hour of need.")
    if war:
        try:
            we._mint_event(conn, war, f"ally_failed_{ally_top}", int(day), line)
        except Exception as exc:
            print(f"[alliances] tiding skipped: {exc}")
    return line


def _mark(conn, call_id, state, day):
    st = load_state(conn)
    c = st["calls"].get(call_id)
    if c is not None:
        c["state"] = state
        c["done_day"] = int(day)
        save_state(conn, st)


def _arrive_call(conn, inst, day):
    p = inst.get("payload") or {}
    we = _we()
    pid = dp.player_id(conn)
    caller_player = inst.get("from_cid") == pid
    call_id = p.get("call_id", "")
    st = load_state(conn)
    call = st["calls"].get(call_id)
    war = _war_live(conn, p.get("war_id", ""))
    reply = (lambda out: [_spawn_reply("call_reply", inst, out, {"war_id": p.get("war_id")})]
             if caller_player else [])
    if not war or not call:
        _settle(inst, "void", "void", day)
        if call:
            _mark(conn, call_id, "void", day)
        return reply("void")
    side, ally_top = p["side"], p["ally_tid"]
    ctx = we.WarContext(conn, int(day))
    if _conflicted(conn, war, ally_top):
        out = "sat_out"
    else:
        code, _t = _gate(conn, war, side, ally_top, ctx)
        out = {"": "", "own": "cannot", "busy": "cannot", "truce": "cannot",
               "aim": "cannot", "private": "cannot", "blackmail": "cannot",
               "realm": "realm", "over": "void"}.get(code, "cannot")
    if out:
        _settle(inst, "void" if p.get("ask") else "answered", out, day)
        _mark(conn, call_id, out, day)
        return reply(out)
    if p.get("ask"):
        _mark(conn, call_id, "asked", day)
        # The Word W7a: the call reaches him as diplomacy's own letter (the
        # one door, dp._mint: urgent nook, cover line), carrying the war's
        # declared_war deed - he learns of the war on READING it.
        if inst.get("to_cid") == pid and pid:
            try:
                from db import war_deeds
                decl_did = (war_deeds.ensure_declaration(conn, war, ctx=ctx)
                            or war_deeds.deed_id_of(war["id"]))
                return [{"sender": inst["from_cid"], "recipient": pid,
                         "body": dp.narrate(conn, inst), "intent": "news",
                         "instrument_id": inst["id"], "deliver": "in",
                         "deed_ids": [decl_did] if decl_did else []}]
            except Exception as exc:
                print(f"[alliances] call letter deed attach skipped: {exc}")
        return []                      # waits on the lord's Join / Refuse
    caller_cid, ally_cid = inst["from_cid"], inst["to_cid"]
    pr = call_p(conn, ctx, war, side, ally_top, caller_cid, ally_cid)
    if h01(f"call|{inst['id']}") < pr:
        r = we.join_side(conn, war, side, ally_top, int(day))
        out = "joined" if r.get("ok") else "cannot"
    else:
        _apply_refusal(conn, call, war, day)
        out = "refused"
    _settle(inst, "answered", out, day)
    _mark(conn, call_id, out, day)
    return reply(out)


def _call_answers(inst):
    if (inst.get("payload") or {}).get("ask"):
        return [{"id": "join", "label": "Join the host"},
                {"id": "refuse", "label": "Refuse the call"}]
    return []


def _answer_call(conn, inst, choice, day):
    p = inst.get("payload") or {}
    we = _we()
    call_id = p.get("call_id", "")
    call = load_state(conn)["calls"].get(call_id)
    war = _war_live(conn, p.get("war_id", ""))
    if not war or not call:
        if call:
            _mark(conn, call_id, "void", day)
        return [{"line": "The war is already done; the call comes too late."}]
    side, ally_top = p["side"], p["ally_tid"]
    if _conflicted(conn, war, ally_top):
        # allied to BOTH leaders since the call landed (the arrival gate
        # checked it then): he stands aside, no break, whichever he chose
        _mark(conn, call_id, "sat_out", day)
        return [{"line": "You are allied to both houses and stand aside, "
                         "breaking faith with neither."}]
    if choice == "refuse":
        _apply_refusal(conn, call, war, day)
        _mark(conn, call_id, "refused", day)
        return [{"line": "You refuse the call. The pact is broken, and your "
                         "name will be spoken of it."}]
    ctx = we.WarContext(conn, int(day))
    code, text = _gate(conn, war, side, ally_top, ctx)
    if code:
        _mark(conn, call_id, "void", day)
        return [{"line": f"You cannot answer it: {text}."}]
    r = we.join_side(conn, war, side, ally_top, int(day))
    if not r.get("ok"):
        return [{"line": f"You cannot answer it: {r.get('reason', 'the clerks failed')}."}]
    _mark(conn, call_id, "joined", day)
    return [{"line": "Your banners ride to the host. You fight as an ally; the "
                     "orders and the terms are your friend's."}]


dp.register_kind("call_to_arms", arrive=_arrive_call, answers=_call_answers,
                 on_answer=_answer_call, narrate=_narrate_call)
dp.register_kind("call_reply", narrate=_narrate_call_reply)


# ----------------------------------------------------------- the war's end

def on_war_end(conn, war_id, day):
    """Void every call of this war still riding or awaiting an answer. The
    ledger entry goes first; the instrument is voided best-effort (a peace
    struck inside a diplomacy arrival hook gets re-voided by the daily sweep)."""
    st = load_state(conn)
    open_calls = [c for c in st["calls"].values()
                  if c.get("war_id") == war_id
                  and c.get("state") in ("riding", "asked")]
    if not open_calls:
        return 0
    for c in open_calls:
        c["state"] = "void"
        c["done_day"] = int(day)
    save_state(conn, st)
    for c in open_calls:
        if c.get("inst_id"):
            try:
                dp.void(conn, c["inst_id"], "the war ended")
            except Exception as exc:
                print(f"[alliances] void {c['inst_id']} skipped: {exc}")
    return len(open_calls)


def _sweep_void(conn, day):
    """Void the instruments of voided calls (idempotent), and any call whose
    war is no longer live."""
    st = load_state(conn)
    # the diplomacy blob is read only when some call still has business with it
    live = [c for c in st["calls"].values()
            if c.get("state") in ("riding", "asked")
            or (c.get("state") in ("void", "lapsed") and c.get("inst_id")
                and not c.get("swept"))]
    dstate = dp.load_state(conn) if live else None
    changed = False
    n = 0
    war_pact_lapsed = []        # calls on a pure war-pact the lord let lie: his silence is a refusal
    for c in sorted(st["calls"].values(), key=lambda x: x["id"]):
        if c.get("state") in ("riding", "asked") and not _war_live(conn, c["war_id"]):
            c["state"] = "void"
            c["done_day"] = int(day)
            changed = True
        elif c.get("state") == "asked" \
                and int(day) - int(c.get("done_day") or day) > CALL_WAIT_DAYS:
            # The lord let the call lie unanswered: it lapses. Silence costs
            # the regard of the caller a little (the summons' own law), and
            # the pact stands - he did not refuse. EXCEPT a pure war-pact
            # (Argon, war-ambition P2 review 10-26): it was made for this very
            # war, so a lord who accepts it and lets the call lapse would keep
            # the pact for nothing - his silence is a refusal and breaks it
            # (below, once this sweep's state is saved).
            c["state"] = "lapsed"
            c["done_day"] = int(day)
            changed = True
            cr, ar = ruler_of(conn, c["caller_top"]), ruler_of(conn, c["ally_top"])
            con = st["consents"].get(pair_key(c["caller_top"], c["ally_top"]))
            pure_pact = bool(con and con.get("against")
                             and not bond_between(conn, c["caller_top"], c["ally_top"]))
            if pure_pact:
                war_pact_lapsed.append(dict(c))
            elif cr and ar and cr != ar:
                _we()._bump_opinion(conn, cr, ar, _we().SILENT_OPINION)
            # The lord is told, once (the state flips to lapsed above, so a
            # repeated sweep never reaches this branch again).
            who = _nm(conn, cr) if cr else title_name(conn, c["caller_top"])
            st.setdefault("word", []).append(
                f"{who}'s call to arms lapsed unanswered; "
                + ("the pact is broken." if pure_pact else "he will not forget it."))
        if c.get("state") in ("void", "lapsed") and c.get("inst_id") \
                and not c.get("swept") and dstate is not None:
            inst = dstate["instruments"].get(c["inst_id"])
            if inst and inst.get("state") in ("riding", "arrived"):
                if dp.void(conn, c["inst_id"],
                           "the call lapsed" if c["state"] == "lapsed"
                           else "the war ended"):
                    n += 1
            c["swept"] = True
            changed = True
    if changed:
        save_state(conn, st)
    for call in war_pact_lapsed:
        # _apply_refusal loads and saves the state itself: after the save above
        _apply_refusal(conn, call, _war_live(conn, call["war_id"]), day)
    # forget the calls long finished (the diplomacy blob prunes its own)
    cutoff = int(day) - 180
    stale = [k for k, c in st["calls"].items()
             if c.get("state") not in ("riding", "asked")
             and int(c.get("done_day") or c.get("day") or 0) < cutoff]
    if stale:
        st = load_state(conn)
        for k in stale:
            st["calls"].pop(k, None)
        save_state(conn, st)
    return n


# ----------------------------------------------------------------- the month

def _house_map(conn):
    """({cid: realm_top}, [realm_top]) for the realms alliances run between:
    every King, Duke and Emperor ruler and the lord himself."""
    rulers = {}
    for tid, cid in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "WHERE t.tier IN ['Emperor', 'King', 'Duke', 'Count'] "
                  "AND coalesce(c.is_dead, false) = false RETURN t.id, c.id"):
        rulers[cid] = True
    pid = dp.player_id(conn)
    if pid:
        rulers[pid] = True
    house, tops = {}, []
    for cid in sorted(rulers):
        top = top_of(conn, cid)
        if not top or top in tops:
            continue
        tops.append(top)
        for k in sorted(kin.close_kin(conn, cid)):
            house.setdefault(k, top)
    return house, sorted(tops)


def bound_pairs(conn):
    """[(ta, tb, bond)] realm pairs whose houses a live marriage or promise
    binds, sorted - the candidates an AI alliance offer may be made between."""
    house, tops = _house_map(conn)
    if not house:
        return []
    ids = sorted(house)
    seen = {}
    for rel, kind in (("MARRIED_TO", "married"), ("BETROTHED_TO", "betrothed")):
        for x, y in _rows(
                conn, f"MATCH (a:Character)-[:{rel}]-(b:Character) "
                      f"WHERE a.id IN $I AND b.id IN $I RETURN a.id, b.id "
                      f"ORDER BY a.id, b.id", {"I": ids}):
            ha, hb = house.get(x), house.get(y)
            if not ha or not hb or ha == hb:
                continue
            key = pair_key(ha, hb)
            if key not in seen:
                a_cid, b_cid = (x, y) if ha < hb else (y, x)
                seen[key] = (min(ha, hb), max(ha, hb),
                             {"a": a_cid, "b": b_cid, "kind": kind})
    return [seen[k] for k in sorted(seen)]


def ai_month(conn, day):
    """At most ONE alliance offer a month, world-wide, between rulers already
    bound by marriage (AI -> AI, AI -> the lord; never FROM the lord). Keyed
    dice, the month cursor is stored FIRST so a replay sends nothing twice.
    Returns the instrument id sent, or None. Beside it (war-ambition P2) every
    ruler nursing a war at the stage "friends" may send ONE war-pact offer
    this month, outside that cap and that rule (ai_war_offers)."""
    st = load_state(conn)
    mk = month_key(day)
    if int(st.get("ai_month") or 0) >= mk:
        return None
    st["ai_month"] = mk
    save_state(conn, st)
    sent = _ai_idle_offer(conn, st, mk, day)
    try:
        ai_war_offers(conn, day, mk)
    except Exception as exc:
        print(f"[alliances] war-pact offers skipped: {exc}")
    return sent


def sought_of(conn, top, target):
    """The lords (realm tops) `top` has sought a war-pact of against `target`
    this ambition, as the state records them; [] when none or for another
    target. war_engine folds it into the ambition record's `sought`."""
    rec = (load_state(conn).get("sought") or {}).get(top)
    if isinstance(rec, dict) and rec.get("target") == target:
        return [str(x) for x in rec.get("lords") or []]
    return []


def promised_to(conn, top, foe, wst=None):
    """The realm tops that stand allied to `top` and may answer a call against
    `foe` - unconflicted (not also allied to the foe), not of the foe's realm.
    war_engine's monthly re-judge counts them (war_engine.promised_allies).
    `wst`: the caller's in-memory war state, so a pact resting on an ambition
    born this very pass reads true. A pure war-pact promises only against the
    realm it was made against (_pact_aims_at)."""
    out = []
    st = load_state(conn)
    for key in sorted(st["consents"]):
        a, _s, b = key.partition("|")
        if top not in (a, b):
            continue
        other = b if top == a else a
        if other == foe or related(conn, top, other) or related(conn, other, foe):
            continue
        if not _pact_holds(conn, top, other, st["consents"][key], wst):
            continue
        if not _pact_aims_at(conn, top, other, st["consents"][key], {foe}):
            continue                         # a war-pact made against another realm promises nothing against this one
        if allied(conn, other, foe, None, wst):
            continue                         # allied to both: he sits out
        out.append(other)
    return out


def _war_pact_candidates(conn, top, target, cause, s_cid, mk):
    """The lords an ambitious `top` may seek a war-pact of against `target`:
    the target's rivals, the target's enemies at war and - in a holy cause -
    the lords of his own faith. Realm tops, keyed order, at most
    AI_WAR_CANDIDATES."""
    rt = ruler_of(conn, target)
    cids = set()
    if rt:
        cids.update(r[0] for r in _rows(
            conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character) "
                  "WHERE coalesce(b.is_dead, false) = false RETURN DISTINCT b.id", {"a": rt}))
    tops = set(_foes_of(conn, target))
    holy = set()
    if cause in _HOLY_CAUSES and s_cid:
        row = _one(conn, "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                         "RETURN r.id ORDER BY r.id", {"c": s_cid})
        if row:
            holy.update(r[0] for r in _rows(
                conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode {id: $r}) "
                      "MATCH (c)-[:HOLDS_TITLE]->(t:TitleNode) "
                      "WHERE t.tier IN ['Emperor', 'King', 'Duke', 'Count'] "
                      "AND coalesce(c.is_dead, false) = false RETURN DISTINCT c.id",
                {"r": row[0]}))
    lg = lieges(conn)
    for cid in sorted(cids | holy):
        t = top_of(conn, cid)
        if t:
            k = realm_key(conn, t)
            # world-titles: an INDEPENDENT count (no de facto liege) is a
            # realm of his own and a candidate; a sworn count is not one
            # (the holy-faith query above now reads Count holders, so a
            # sworn one must be dropped here, as it never was a candidate).
            if cid in holy and cid not in cids and _tier_of(conn, k) == "Count" and k in lg:
                continue
            tops.add(k)
    tops.discard(top)
    tops.discard(target)
    tops = {t for t in tops if not related(conn, t, target)}    # no pact against his own liege or vassal
    ranked = sorted(tops, key=lambda t: (h01(f"aiwar|cand|{top}|{target}|{t}|{mk}"), t))
    return ranked[:AI_WAR_CANDIDATES]


def ai_war_offers(conn, day, mk):
    """War-ambition P2, Revision 1 item 2: each ruler whose ambition stands at
    the stage "friends" sends ONE war-pact offer a month (a keyed chance by his
    sociability and ambition) to a lord the target is a foe to, judged by the
    ordinary acceptance rule plus the shared foe; the lord is written into
    `sought`. Not behind the idle offer's cap, not behind its marriage rule.
    Returns the number sent."""
    invalidate()                                 # the ambitions as the war pass last saved them
    wst = _war_state(conn)
    ambs = wst.get("ambitions") or {}
    pid = dp.player_id(conn)
    ward = _ward_rule(conn)
    jobs = [(top, amb.get("target_top") or "", amb.get("cause") or "")
            for top, amb in sorted(ambs.items())
            if isinstance(amb, dict) and amb.get("stage") == "friends" and amb.get("target_top")]
    seen_top = {j[0] for j in jobs}
    # Pillar 4: defensive war-pacts for realms with a fresh sensed_threat.
    try:
        from db import finance_engine as _fe_a, realm_knowledge as _rk_a
        rmap = ((_fe_a._load_state(conn).get("ruler_ai") or {}).get("rulers") or {})
        for top in sorted(rmap):
            if top in seen_top or int((rmap[top] or {}).get("threat_until") or 0) <= int(day):
                continue
            sc = ruler_of(conn, top)
            if not sc or (sc == pid and not ward):
                continue
            for ent in _rk_a.intents_against(conn, sc, top, day=int(day)):
                atk = ent.get("attacker_top") or ""
                if ent.get("level") == "sure" and atk and atk != top and not related(conn, top, atk):
                    jobs.append((top, atk, ""))
                    seen_top.add(top)
                    break
    except Exception as exc:
        print(f"[alliances] defensive pact scan skipped: {exc}")
    if not jobs:
        return 0
    n = 0
    for top, target, cause in jobs:
        s_cid = ruler_of(conn, top)
        if not target or not s_cid or (s_cid == pid and not ward):
            continue
        # a child lord's realm: his REGENT's temper and regard seek the friends (regency_rule)
        dcd = ward["regent_cid"] if ward and s_cid == pid else s_cid
        v = _values(conn, dcd)
        p = max(0.1, min(0.95, 0.5 + (v.get("sociability", 0) + v.get("ambition", 0)) / 400.0))
        if h01(f"aiwar|send|{top}|{target}|{mk}") >= p:
            continue
        have = set(sought_of(conn, top, target))
        tries = 0
        for x in _war_pact_candidates(conn, top, target, cause, s_cid, mk):
            if x in have:
                continue
            if tries >= AI_WAR_TRIES:
                break
            if offer_why(conn, top, x, target):
                continue
            r_cid = ruler_of(conn, x)
            if not r_cid:
                continue
            tries += 1
            if alliance_p(conn, dcd, r_cid, top, x, int(day), "letter",
                          against=target) < AI_WAR_MIN_P:
                continue
            r = send_offer(conn, s_cid, top, x, int(day), via="letter", ai=True,
                           against=target)
            if not r.get("ok"):
                continue
            if dcd != s_cid:
                _regent_line(conn, dcd, f"sought a pact with {title_name(conn, x)} against "
                                        f"{title_name(conn, target)}")
            else:
                ruler_mind.note(
                    conn, dcd, "alliance_offered",
                    f"{ruler_mind._name(conn, dcd)} sought a pact with {title_name(conn, x)} "
                    f"against {title_name(conn, target)}", others=[r_cid])
            st = load_state(conn)
            rec = st.setdefault("sought", {}).get(top)
            if not isinstance(rec, dict) or rec.get("target") != target:
                rec = st["sought"][top] = {"target": target, "lords": [], "day": int(day)}
            rec["lords"] = sorted(set(rec.get("lords") or []) | {x})
            save_state(conn, st)
            n += 1
            break
    return n


def _ai_idle_offer(conn, st, mk, day):
    """The idle offer of ai_month (see there): one, world-wide, between rulers
    already bound by marriage."""
    pid = dp.player_id(conn)
    ward = _ward_rule(conn)
    # a child lord's realm is an AI realm to this pass: its REGENT's temper stands for the lord's
    pid_ = None if ward else pid
    dec = (lambda c: ward["regent_cid"] if ward and c == pid else c)
    pairs = [p for p in bound_pairs(conn) if pair_key(p[0], p[1]) not in st["consents"]]
    pairs.sort(key=lambda p: (h01(f"aiall|{p[0]}|{p[1]}|{mk}"), p[0], p[1]))
    for ta, tb, bond in pairs:
        ra, rb = ruler_of(conn, ta), ruler_of(conn, tb)
        if not ra or not rb:
            continue
        if ra == rb:
            continue
        # the sender: never the lord (his regent stands for a child); else the more sociable and ambitious
        if ra == pid_:
            s_top, r_top = tb, ta
        elif rb == pid_:
            s_top, r_top = ta, tb
        else:
            va, vb = _values(conn, dec(ra)), _values(conn, dec(rb))
            sa = va.get("sociability", 0) + va.get("ambition", 0)
            sb = vb.get("sociability", 0) + vb.get("ambition", 0)
            s_top, r_top = (ta, tb) if (sa, ta) >= (sb, tb) else (tb, ta)
        s_cid, r_cid = ruler_of(conn, s_top), ruler_of(conn, r_top)
        v = _values(conn, dec(s_cid))
        p = AI_OFFER_P * (1.0 + (v.get("sociability", 0) + v.get("ambition", 0)) / 400.0)
        if h01(f"aiall|send|{s_top}|{r_top}|{mk}") >= p:
            continue
        if offer_why(conn, s_top, r_top):
            continue
        r = send_offer(conn, s_cid, s_top, r_top, int(day), via="letter", ai=True)
        if r.get("ok"):
            if ward and s_cid == pid:
                _regent_line(conn, dec(s_cid), "offered an alliance to "
                                               f"{title_name(conn, r_top)}")
            elif s_cid != pid:
                ruler_mind.note(
                    conn, s_cid, "alliance_offered",
                    f"{ruler_mind._name(conn, s_cid)} offered an alliance to "
                    f"{title_name(conn, r_top)}", others=[r_cid])
            return r.get("inst_id")
    return None


def _ward_rule(conn):
    """{ruler_cid, regent_cid} while the lord is a child under a regent (regency_rule), else None."""
    try:
        from db import regency_rule
        return regency_rule.rules(conn)
    except Exception as exc:
        print(f"[alliances] regency read skipped: {exc}")
        return None


def _regent_line(conn, regent_cid, line):
    try:
        from db import regency_rule
        regency_rule.note_initiative(conn, regent_cid, line)
    except Exception as exc:
        print(f"[alliances] regent's line skipped: {exc}")


def _expire_offers(conn, day):
    """An alliance offer asked of the lord lapses after OFFER_EXPIRE_DAYS
    (the shape of matches._expire_asks). Voided once (dp.void answers False
    for an instrument no longer live) and the lord is told once. Ransom
    demands never lapse - the captor holds (dungeon)."""
    st = dp.load_state(conn)
    stale = [iid for iid, i in sorted(st["instruments"].items())
             if i.get("kind") == "alliance_offer" and i.get("state") == "arrived"
             and (i.get("payload") or {}).get("ask")
             and int(day) - int(i.get("arrived_day") or 0) > OFFER_EXPIRE_DAYS]
    lines = []
    for iid in stale:
        if dp.void(conn, iid, "unanswered"):
            lines.append(f"{_nm(conn, st['instruments'][iid].get('from_cid'))}'s "
                         f"offer of alliance lapsed unanswered.")
    if lines:
        a = load_state(conn)
        a["word"].extend(lines)
        save_state(conn, a)
    return len(lines)


def take_word(conn):
    """Hand over (and clear) the lapse lines waiting to be told to the lord.
    The finance sweep's state is saved by its caller after the modules run, so
    this module cannot write the lord's tidings itself; matches.daily_step
    (which is handed that state) collects them."""
    st = load_state(conn)
    lines = [str(x) for x in st.get("word") or []]
    if lines:
        st["word"] = []
        save_state(conn, st)
    return lines


def daily(conn, day):
    """The daily consumer (finance_sweep.daily): the instruments of calls whose
    war ended are voided, and on the first day of a new month the dead pacts
    are pruned and the AI may offer one alliance."""
    day = int(day)
    try:
        _sweep_void(conn, day)
    except Exception as exc:
        print(f"[alliances] void sweep skipped: {exc}")
    try:
        _expire_offers(conn, day)
    except Exception as exc:
        print(f"[alliances] offer expiry skipped: {exc}")
    st = load_state(conn)
    if st["consents"]:
        try:
            invalidate()
            we = _we()
            for w in we.active_wars(conn):
                for side in (("attacker", "defender") if w.get("status") in ("herald", "raging") else ()):
                    lead = realm_key(conn, w["attacker_title"] if side == "attacker" else w["defender_title"])
                    for a in we.war_allies(w, side):
                        if pair_key(lead, a) in st["consents"] and not allied(conn, lead, a):
                            _recall_war_allies(conn, lead, a, day)
        except Exception as exc: print(f"[alliances] mid-war bond recall skipped: {exc}")
    mk = month_key(day)
    if int(st.get("month") or 0) >= mk:
        return
    first = not st.get("month")
    st["month"] = mk
    if not first:
        try:
            _prune_dead(conn, st, day)
        except Exception as exc:
            print(f"[alliances] prune skipped: {exc}")
    save_state(conn, st)
    if not first:
        try:
            ai_month(conn, day)
        except Exception as exc:
            print(f"[alliances] AI month skipped: {exc}")


# ------------------------------------------------------------ the window's read

def rows_for(conn, top):
    """[{ally_top, bond}] the realm's standing alliances (derived), sorted."""
    out = []
    for a in allies_of(conn, top):
        out.append({"ally_top": a, "bond": bond_between(conn, top, a)})
    return out


def can_call(conn, ally_top):
    """(bool, why) - may the lord call `ally_top` into one of his wars now?
    True when some live war of his has a side he leads whose call gates pass."""
    we = _we()
    pid, top, _k = we._player_war_title(conn)
    if not top or not allied(conn, top, ally_top):
        return False, "no alliance stands"
    ctx = we.WarContext(conn, _today(conn))
    why = "you have no war to call him into"
    for w in we.active_wars(conn):
        side = we._player_belligerent(conn, w)
        if not side:
            continue
        why = call_why(conn, w, side, ally_top, ctx)
        if not why:
            return True, ""
    return False, why
