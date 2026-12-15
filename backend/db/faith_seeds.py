"""
faith_seeds.py - CONVERSION epic V4a: the ways a faith is planted where nobody sent a preacher.

Three seeds (plans/conversion.md sections 5 "Edge cases" and 6 - the binding ones):

  C6  THE MOON STIRS. The Sisters of the Moon (rel_matriarchal) stay CLOSED (no NPC proselytising),
      but they stir on their own: a small keyed yearly chance per county that ONE commoner takes
      them, secretly or openly (keyed). Higher in pagan lands and in a county that borders an existing
      Moon pocket. Never a ruler, a noble, a councillor, clergy or a Zealous soul (conversion_missions.
      county_souls is the filter), never a child. No deed and no line anywhere: the player learns it
      only from the faith map and the Rulers window's folk lines, which read the tally.
      THE RATE: MOON_YEAR_P = 3 % a county a year. x2 pagan land, x3 beside a Moon pocket (x6 both).
      On a ~100-county world with ~40 pagan counties and a few pockets that is 4-6 stirrings a year.
      (The probe prints the exact expectation for the world it runs on.) The monthly walk draws
      p / 12 a county: the keyed die is f"moonstir|{county}|{month}", so a replay gives the same year.

  C7  (NPC half) THE RESTLESS RULER TAKES HIS PEOPLE'S FAITH. A Cynical or Content NPC ruler (a
      Zealous one never) with a held county whose unrest band is grumbling or worse, while that
      county's folk majority (faith_policy.folk_majority) keeps a faith not his, may take that faith:
      keyed die a month (CYNICAL_P / CONTENT_P), at most CONVERT_CAP a month world-wide and once a
      year each. The conversion goes through religion_mechanics.convert_soul (V3's door: the
      `converted` deed), then his realm may follow by the SAME keyed rule V2 uses for a won ruler
      (conversion_missions.queue_realm_follow -> step_pending). The word of it travels by a bearer
      (word.send_word scope 'far'): only a lord with a tie to the ruler hears, never a toast.

  O1  TEMPLES AS SEEDS. A lord may FOUND a chapel of his faith in a county he holds whose folk keep
      another. Refused for a secret_only faith (atheism has no temples), for a county whose folk keep
      his own faith, for a county that already has one. It costs rm.ENDOWMENTS['chapel'].coin_d, paid by
      feasts.pay_out from the house's chest INTO the county's church purse (purse.CHURCH) - the same
      pattern religion_mechanics.endow uses; no coin is made or burnt. THE RECORD lives in the one
      religion_state column (religion_state['faith_chapels'], {Count title id: {faith, founder, day,
      paid, county}}) - not in faith_policy's per-county policy record, because a chapel outlives a
      policy reset (faith_policy.reset drops the record on a peace-term conversion; the chapel stays) and
      a tolerate county has no record at all. It is NOT a pass key (the daily religion pass never
      mutates it, so religion_engine.daily_pass's overwrite-only-PASS_KEYS save keeps it). The monthly
      walk (religion_engine._conversion_month) gives each non-Zealous soul of THAT county who keeps
      another faith an EXTRA drift toward the chapel's faith of CHAPEL_DRIFT_X x DRIFT_P_MONTH, whatever
      the county's policy and with no unrest. A chapel is a thing of the land: if the founder loses the
      county it stays and keeps drawing souls (a lord who takes the county inherits a rival's seed).
      NPC rule: a Zealous ruler of a proselytizing faith may found one in a held county of another
      faith (npc_found_chapel, called from npc_sinks._ruler_month), rare and keyed.

Nothing here writes a line any model reads. Fixed UI narration only.
"""
import datetime

from db import religion
from db import religion_catalog as catalog
from db import faith_policy as fp

MOON = "rel_matriarchal"
MOON_YEAR_P = 0.03               # a county a year
MOON_PAGAN_X = 2.0
MOON_BORDER_X = 3.0
MOON_SECRET_P = 0.60             # of the stirrings, a quiet one in a land that is not pagan
MOON_SECRET_P_PAGAN = 0.30       # ...and in pagan land, where the old ways are not hunted
MOON_CANDIDATES = 12             # the keyed head of the county's eligible souls looked at

CYNICAL_P = 0.05                 # a restless ruler's monthly chance to take his people's faith
CONTENT_P = 0.03
CONVERT_CAP = 3                  # world-wide a month
CONVERT_COOLDOWN = 360           # days before the same ruler may do it again
FOLK_MIN = 10                    # souls counted before a "folk majority" means anything

CHAPELS_KEY = "faith_chapels"
CHAPEL_DRIFT_X = 1.0             # EXTRA drift: x1 of DRIFT_P_MONTH, on top of the county's policy
NPC_CHAPEL_P = 0.004             # a month's die per NPC ruler; then Zealous + proselytizing + a county to seed


def h01(key):
    return religion.h01(key)


def _rows(conn, q, p=None):
    return fp._rows(conn, q, p)


def _rid(f):
    return fp._rid(f)


def _traits(conn, cid):
    from db import officer_missions as om
    return om._traits_of(conn, cid)


# ---------------------------------------------------------------------------
# C6 - the Moon stirs
# ---------------------------------------------------------------------------

def moon_chance(pagan, border):
    """The yearly chance for one county."""
    return MOON_YEAR_P * (MOON_PAGAN_X if pagan else 1.0) * (MOON_BORDER_X if border else 1.0)


def moon_max_month():
    return moon_chance(True, True) / 12.0


def moon_stirs(conn, tallies, county_to_tid, month, borders=None):
    """The monthly walk's tail (religion_engine._conversion_month, BEFORE the tallies are stored):
    for each county a keyed die; a hit turns ONE eligible commoner to the Moon, secretly or openly.
    `tallies` {county: {faith: souls}} is this month's count - read for the pockets, and corrected in
    place for an open taking, so the stored tally agrees with the graph. -> [(county, cid, secret)]."""
    if MOON not in catalog.CATALOG:
        return []
    if borders is None:
        from db import econ_step
        borders = econ_step._county_borders(conn)
    pmax = moon_max_month()
    out = []
    for county in sorted(county_to_tid):
        u = h01(f"moonstir|{county}|{month}")
        if u >= pmax:
            continue                                   # cheap: the common case reads nothing
        tid = county_to_tid[county]
        official = fp.official_faith(conn, tid)
        pagan = bool(official) and (catalog.get(official) or {}).get("group") == "pagan"
        border = any((tallies.get(nb) or {}).get(MOON, 0) > 0 for nb in sorted(borders.get(county) or ()))
        if u >= moon_chance(pagan, border) / 12.0:
            continue
        cid = _moon_pick(conn, county, month)
        if not cid:
            continue
        sp = MOON_SECRET_P_PAGAN if pagan else MOON_SECRET_P
        secret = h01(f"moonstir|secret|{cid}|{month}") < sp
        old = religion.religion_of(conn, cid)[0] or ""
        if secret:
            conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                         "CREATE (c)-[:SECRETLY_FOLLOWS]->(r)", {"c": cid, "r": MOON})
        else:
            religion.follow(conn, cid, MOON)
            religion.reprice_faith(conn, cid, old, MOON)      # a public change: the knowers re-price
            tl = tallies.setdefault(county, {})
            o = _rid(old)
            if tl.get(o):
                tl[o] -= 1
                if tl[o] <= 0:
                    tl.pop(o, None)
            tl[MOON] = tl.get(MOON, 0) + 1
        out.append((county, cid, secret))
    return out


def _moon_pick(conn, county, month):
    """The first eligible soul in the keyed order: a commoner (conversion_missions.county_souls -
    no title, noble, councillor, clergy, Player or Zealous soul, not already of the Moon), an adult,
    who keeps no secret faith already (a stirring never overwrites one)."""
    from db import conversion_missions as cm
    cands = cm.county_souls(conn, county, MOON, f"moonstir|{month}")[:MOON_CANDIDATES]
    if not cands:
        return ""
    today = datetime.date.fromordinal(int(month) * 30)
    adult = {}
    for cid, dob in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob ORDER BY c.id",
                          {"ids": cands}):
        adult[cid] = dob is None or (today - dob).days >= cm.MIN_AGE * 365
    hidden = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:SECRETLY_FOLLOWS]->(:ReligionNode) WHERE c.id IN $ids "
              "RETURN DISTINCT c.id ORDER BY c.id", {"ids": cands})}
    for cid in cands:
        if adult.get(cid) and cid not in hidden:
            return cid
    return ""


# ---------------------------------------------------------------------------
# C7 - the restless NPC ruler takes his people's faith
# ---------------------------------------------------------------------------

def restless_faith(conn, ruler, fin_state, rstate=None):
    """(faith, [county title ids]) the ruler's restless counties' folk majority keeps, or ('', []).
    A county counts when its unrest band is grumbling or worse (council_intel's band, never a number
    shown) AND the folk (at least FOLK_MIN counted) mostly keep a faith other than his. The faith is
    the one most such counties keep (ties by id)."""
    from db import conversion, council_intel
    mine = _rid(religion.religion_of(conn, ruler)[0])
    unrest = (fin_state or {}).get("unrest") or {}
    votes, where = {}, {}
    for _loc, tid in conversion.held_counties(conn, ruler):
        if council_intel.band_index(unrest.get(tid), council_intel.UNREST_FLOORS) < 1:
            continue
        tally = fp.folk_tally(conn, tid, rstate)
        if sum(tally.values()) < FOLK_MIN:
            continue
        maj = fp.strict_majority(tally)
        if not maj or _rid(maj) == mine:
            continue
        votes[_rid(maj)] = votes.get(_rid(maj), 0) + 1
        where.setdefault(_rid(maj), []).append(tid)
    if not votes:
        return "", []
    best = sorted(votes, key=lambda f: (-votes[f], f))[0]
    return best, where[best]


def ruler_p(traits):
    """The monthly die of a restless ruler: Zealous never; Cynical more than Content; any other 0."""
    t = {str(x).strip().lower() for x in (traits or ())}
    if "zealous" in t:
        return 0.0
    if "cynical" in t:
        return CYNICAL_P
    if "content" in t:
        return CONTENT_P
    return 0.0


def npc_month(conn, state, day, pid_player):
    """Once a month (conversion_missions.month_step, `state` = the finance state its caller holds and
    saves): every NPC Count-holder who is Cynical or Content, has a restless county whose folk keep
    another faith, rolls the keyed die; a hit takes the people's faith through convert_soul and queues
    the realm's following (V2's rule). -> [(ruler, faith)] converted."""
    from db import conversion_missions as cm
    from db import religion_mechanics as rm
    mk = int(day) // 30
    cs = cm._cstate(state)
    last = cs.setdefault("seeds_last", {})
    rstate = fp.load(conn)                       # a read-only memo: folk_tally may fill it, nobody saves it
    rulers = [r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) "
              "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
              "RETURN DISTINCT c.id ORDER BY c.id")]
    rulers.sort(key=lambda r: h01(f"restlessconv|order|{r}|{mk}"))
    done = []
    for ruler in rulers:
        if len(done) >= CONVERT_CAP:
            break
        if int(day) - int(last.get(ruler) or -10**6) < CONVERT_COOLDOWN:
            continue
        p = ruler_p(_traits(conn, ruler))
        if p <= 0 or h01(f"restlessconv|{ruler}|{mk}") >= p:
            continue                              # (the die first: the folk tally is read only for a hit)
        faith, tids = restless_faith(conn, ruler, state, rstate)
        if not faith:
            continue
        old = _rid(religion.religion_of(conn, ruler)[0])
        got = rm.convert_soul(conn, ruler, faith, day=datetime.date.fromordinal(int(day)), via="people")
        if not got.get("ok"):
            continue
        last[ruler] = int(day)
        cm.queue_realm_follow(conn, state, ruler, faith, old, day, f"seed_{ruler}_{int(day)}")
        cm.on_faith_changed(conn, ruler, state=state, day=day)
        _word(conn, ruler, got.get("deed"), day)
        done.append((ruler, faith))
    return done


def _word(conn, ruler, deed_id, day):
    """The news of a ruler's conversion goes by a bearer to whoever has a tie to him (word.send_word,
    scope 'far'): a lord with no tie to him hears nothing. Fixed plain facts; never a toast."""
    try:
        from db import word
        word.send_word(
            conn, facts=[f"{word.tok(ruler)} has taken up the faith of the people of the land."],
            subjects=[ruler], origin_id=word.seat_of(conn, ruler) or "", scope=word.FAR,
            kind="conversion", deed_id=deed_id, at_minute=int(day) * 1440 + 600)
    except Exception as exc:
        print(f"[faith_seeds] word of {ruler}'s conversion skipped: {exc}")


# ---------------------------------------------------------------------------
# O1 - temples as seeds
# ---------------------------------------------------------------------------

def chapels(rstate):
    return (rstate or {}).get(CHAPELS_KEY) or {}


def chapel_of(rstate, tid):
    """The county's chapel record {faith, founder, day, paid, county}, or None."""
    return chapels(rstate).get(tid)


def chapel_cost():
    from db import religion_mechanics as rm
    return int(rm.ENDOWMENTS["chapel"]["coin_d"])


def chapel_check(conn, cid, tid, rstate=None):
    """(why_not | None, faith): may `cid` found a chapel in the Count title `tid`? Pure read."""
    st = rstate if rstate is not None else fp.load(conn)
    if not tid or not fp.is_count_title(conn, tid):
        return "that is no county", ""
    if fp.holder_of(conn, tid) != cid:
        return "you do not hold that county", ""
    faith = _rid(religion.religion_of(conn, cid)[0])
    if not faith:
        return "you keep no faith", ""
    if (catalog.get(faith) or {}).get("secret_only"):
        return "a faith kept in the dark raises no temples", faith
    tally = fp.folk_tally(conn, tid, st)
    if not tally:
        return "no folk live there", faith
    if fp.holds_majority(tally, faith):
        return "its folk already keep your faith", faith
    if chapel_of(st, tid):
        return "a chapel already stands there", faith
    return None, faith


def found_chapel(conn, cid, tid, *, day, econ_st, h=None, rstate=None):
    """Found a chapel of `cid`'s faith in his county `tid`. The coin leaves his chest INTO the county's
    church purse (feasts.pay_out, the endow pattern) - all or nothing; the record is written to
    religion_state['faith_chapels']. OUTSIDE any Kuzu transaction (the big-string law). The caller saves
    `econ_st` (the church purse lives there). -> {ok, reason, coin_d, county, faith, faith_name, lines};
    ok:false carries a reason a player can read ('chest' when the house cannot pay)."""
    from db import feasts, purse
    why, faith = chapel_check(conn, cid, tid, rstate)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    county = fp.county_of_title(conn, tid)
    if not county or county not in (econ_st.get("counties") or {}):
        return {"ok": False, "reason": "the land keeps no ledger to pay a mason from", "lines": []}
    cost = chapel_cost()
    h = h or feasts.house_of(conn, cid)
    day = int(day)
    paid = feasts.pay_out(conn, h, cost, "a chapel raised for the folk", f"seedchapel|{cid}|{tid}|{day}", day,
                          to=(purse.CHURCH, county), econ_st=econ_st)
    if paid < cost:
        return {"ok": False, "reason": "chest", "lines": []}
    from db import religion_mechanics as rm
    st = rm._religion_state(conn)                 # a fresh read: the monthly pass writes this column too
    st.setdefault(CHAPELS_KEY, {})[tid] = {"faith": faith, "founder": cid, "day": day,
                                           "paid": int(paid), "county": county}
    rm._save_religion_state(conn, st)
    name = (catalog.get(faith) or {}).get("name") or faith
    chapel = (catalog.get(faith) or {}).get("castle_chapel") or "chapel"
    return {"ok": True, "reason": "", "coin_d": int(paid), "county": county, "faith": faith,
            "faith_name": name, "lines": [f"A {chapel} of the {name} is raised in the county."]}


def found_chapel_player(conn, pid, tid):
    """The player's door (POST /api/faith_chapel): loads the econ state, founds, saves it."""
    from db import econ
    st = econ.load(conn)
    day = fp.today_ord(conn)
    r = found_chapel(conn, pid, tid, day=day, econ_st=st)
    if r.get("ok"):
        econ.save(conn, st)
    return r


def npc_found_chapel(conn, state, d_ord, holder, h, spendable, econ_st):
    """A Zealous NPC ruler of a proselytizing faith seeds a held county of another faith (rare: the
    caller's keyed die NPC_CHAPEL_P a month passes first). One chapel, within half his spendable
    coin. -> 1 if one was founded else 0."""
    from db import conversion_missions as cm
    from db import feasts
    if "zealous" not in _traits(conn, holder):
        return 0
    faith = _rid(religion.religion_of(conn, holder)[0])
    if not faith or not cm.may_proselytise(faith) or chapel_cost() > 0.5 * spendable:
        return 0
    rstate = fp.load(conn)
    for tid, _co in sorted(h.get("counties") or []):
        why, _f = chapel_check(conn, holder, tid, rstate)
        if why:
            continue
        r = found_chapel(conn, holder, tid, day=d_ord, econ_st=econ_st, h=h, rstate=rstate)
        if r.get("ok"):
            feasts._log(state, d_ord, "chapel", ruler=holder, top=h["top"], gift="seed_chapel",
                        coin_d=r["coin_d"], faith=faith)
            return 1
        return 0
    return 0


def chapel_faith_for(rstate, tid):
    """The faith whose chapel stands in this county, or ''. The monthly walk's lookup."""
    rec = chapel_of(rstate, tid)
    return _rid(rec.get("faith")) if rec else ""
