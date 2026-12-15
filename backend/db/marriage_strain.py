"""marriage_strain.py - WHO ENDS A MARRIAGE, AND WHEN (marriage under strain, P3).

Plan: ~/.claude/plans/marriage-under-strain.md sections 5.2 (the NPC half), 5.5 and 5.6, and the user's
binding decisions (section 7).  Why a module of its own and not more of marriage_end.py: marriage_end is
THE DOOR (how a marriage ends: the bond, the money, the move); this is the DECISION that walks a soul to
the door.  Keeping them apart leaves the door untouched for P4 (the player's chips go to the same door).

THE LAW OF THIS MODULE
  * strain(a, b) is READ, never stored: a's regard of b (OPINION_OF and TRUST_OF) and the grievances a
    KNOWS of b (a KNOWS_DEED row, b the doer, a an aggrieved victim) - plus a jealous wife's grievance at
    a co-wife / concubine taken after her.
  * ELIGIBLE = BOTH hatred (opinion <= HATE_OPINION AND trust <= HATE_TRUST) AND at least one grievance.
    A merely COLD marriage stays together (user, 11-02). There is NO target rate: however many marriages
    that is, that is how many end.
  * OFF SCREEN a keyed weekly die (BASE_P, shaped by the soul's traits and, for a ruler, by the pact and
    the dowry he would hand back) walks an eligible soul to the door of HIS OWN faith:
        clergy_annulment (Catholic)  40 piety + the church's 5 pounds, no grounds; a soul who cannot pay
                                     ENDURES, a Zealous one never seeks it
        mutual_get / easy            always (piety paid as the player's petition pays it, never refused)
        male_repudiation (Sunni)     a husband repudiates; a WIFE seeks khul' (below)
    The ending itself is religion_mechanics.divorce (the facade) / marriage_end.dissolve / put_aside.
  * KHUL' needs NO consent from the husband, but the permission of her BLOOD family head (portions.
    blood_house_head_of) - who may refuse over the dowry she forfeits. His answer is a keyed rule. A
    titleholder wife is her own head; a free adult kinsman stands in for a head who is a prisoner; a
    child head answers through his regent; with nobody left she decides alone. When the one to answer is
    the PLAYER nothing is decided for him: a pending request is left in religion_state (P4 builds his
    chip and calls answer_request). A refusal HOLDS for REFUSAL_HOLD_DAYS (a die rolled every week would
    wear any refusal down).
  * The PLAYER is never the deciding soul here (he decides by chips, P4); but an NPC spouse of the
    player may end the marriage - the deed dissolve mints carries the news (NO toast, no notice).
  * IN THE KEEP an enriched soul in the player's bubble is asked by reaction_lane kind 'marriage': the
    weekly die decides WHEN the question comes up, and the soul's own model turn answers it (end it /
    endure); the rules answer (end it) stands when no model answers. Nothing here decides an outcome by a
    model reading someone's words.

POST-COMMIT ONLY (marriage_end's rule): never call from inside a transaction.
"""
import datetime
import zlib

WEEK_LEN = 7
WEEK_DAY = 5                      # day_ord % 7 == WEEK_DAY (the pairing pass keeps == 3, the village 11 % 30)

# HATRED. The scale is -100..100. plot_keep reads opinion <= -40 as a GRUDGE (prio 35) and <= -35 as the old
# 'marriage' poison motive; deeds._opinion_band calls <= -50 'against'. One learned affair costs the
# betrayed -30 opinion / -25 trust (-40 once exposed), a plot or poisoning -30 / -25 (+20 fear). So
# opinion <= -40 is the grudge line, and trust <= -25 is "one real betrayal's worth of lost trust": a
# marriage that began warm needs a grievance AND some further sourness to cross both, while a spouse who
# was always cold never does without a wrong done them.
HATE_OPINION = -40
HATE_TRUST = -25

BASE_P = 0.20                     # the weekly die: ~5 weeks to a decision on average, never the first tick
RESIST = ("Content", "Loyal")     # real traits (traits.json): each halves the odds once
RESIST_MULT = 0.5
PRESS = ("Vengeful", "Wrathful")
PRESS_MULT = 1.5
RULER_PACT_MULT = 0.5             # a ruler weighs the alliance the match holds ...
RULER_DOWRY_MULT = 0.7            # ... and the dowry he would have to hand back
JEALOUS_TRAITS = ()             # RETIRED (jealousy J2): the co-wife grievance reads jealousy_heat.heat, not a trait
HARD_TRAITS = ("Ambitious", "Callous", "Sadistic")   # plot_keep: the souls who still poison where a road is open
GET_PIETY = {"male_repudiation": 5, "mutual_get": 10, "easy": 0}   # = religion_mechanics.petition's costs
REFUSAL_HOLD_DAYS = 365
DOWRY_FULL = 2400                 # a dowry of 10 pounds weighs the most against khul' (the manor price)
REQ_KEY = "marriage_requests"     # religion_state[REQ_KEY] = {request id: record}
REQ_KEEP_DAYS = 3 * 365

# the deeds a soul can be wronged by, the doer being the spouse. Real kinds (deed_catalog.py).
AFFAIR_KIND = "intimacy"
WRONG_KINDS = ("plot_begun", "conspired", "pledged", "poison", "assault", "kin_informant")
AGGRIEVED_STANCES = ("aggrieved", "against")


# ---------------------------------------------------------------------------
# small plumbing
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _pair(a, b):
    return "|".join(sorted((a, b)))


def _score(conn, a, b, table):
    from db import deeds
    return deeds._score(conn, a, b, table)


def _traits_piety(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits, "
                     "coalesce(c.piety, 50)", {"c": cid})
    if not row:
        return set(), 50
    return set((row[0] or []) + (row[1] or [])), int(row[2])


def _gender(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": cid})
    return (row[0] if row else "") or ""


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not row[0]


def _adult(conn, cid):
    from db import ages, deeds
    age = deeds.age_now(conn, cid)
    return age is not None and age >= ages.ADULT_AGE


def _held(conn, cid):
    from db import dungeon
    return dungeon.edge_of(conn, cid) is not None


def _free_adult(conn, cid):
    return bool(cid) and _alive(conn, cid) and _adult(conn, cid) and not _held(conn, cid)


def _player(conn):
    from db import lieges
    return lieges.player_id(conn) or ""


def _date(day_ord):
    return datetime.date.fromordinal(int(day_ord))


def _lawful_partners(conn, cid):
    """Whom `cid` may lie with without it being an affair: a spouse, an own concubine, an own patron
    (plural unions are lawful - P0)."""
    from db import religion_mechanics as rm
    out = set(rm.spouses_of(conn, cid)) | set(rm.concubines_of(conn, cid))
    patron = rm.patron_of(conn, cid)
    if patron:
        out.add(patron)
    return out


def _bond_alive(conn, ini, other, kind):
    """Does the bond the decision is about still stand? kind: 'marriage' | 'patron_puts' (ini the patron)
    | 'concubine_asks' (ini the concubine)."""
    if kind == "marriage":
        return bool(_one(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]->(b:Character {id: $b}) RETURN a.id",
                         {"a": ini, "b": other}))
    pat, con = (ini, other) if kind == "patron_puts" else (other, ini)
    return bool(_one(conn, "MATCH (k:Character {id: $k})-[:CONCUBINE_OF]->(p:Character {id: $p}) RETURN k.id",
                     {"k": con, "p": pat}))


# ---------------------------------------------------------------------------
# strain: READ, never stored
# ---------------------------------------------------------------------------

def grievances(conn, a, b):
    """The wrongs `a` KNOWS `b` did them: [{"deed", "kind"}]. A KNOWS_DEED row of a, b in the deed as its doer
    (actor / partner), a holding the view of an aggrieved party (stance 'aggrieved', or 'against' for the
    betrayed of an affair). Rumour is not knowledge (an alleged cast is ALLEGED_IN, not INVOLVED_IN) and a
    deed a disbelieves is no grievance. An affair counts only when it does not name a and the other party
    is not b's own spouse / concubine / patron (lawful). The world-gen backfill carries no stance and so
    counts for nothing: a grievance is something that CAME TO LIGHT in play."""
    from db import deeds
    kinds = [AFFAIR_KIND] + list(WRONG_KINDS)
    stance_col = "coalesce(k.stance, '')" if deeds.has_stance_cols(conn) else "'aggrieved'"
    belief_col = "coalesce(k.belief, '')" if deeds.has_word_cols(conn) else "''"
    rows = _rows(conn, "MATCH (b:Character {id: $b})-[i:INVOLVED_IN]->(d:Deed)<-[k:KNOWS_DEED]-"
                       "(a:Character {id: $a}) WHERE d.kind IN $k AND i.role IN $roles "
                       f"RETURN d.id, d.kind, {stance_col}, {belief_col} ORDER BY d.id",
                 {"a": a, "b": b, "k": kinds, "roles": ["actor", "partner"]})
    rows = [r for r in rows if r[2] in AGGRIEVED_STANCES and r[3] != "disbelieved"]
    if not rows:
        return []
    cast = deeds.involved_bulk(conn, [r[0] for r in rows])
    lawful = _lawful_partners(conn, b)
    out = []
    for did, kind, _st, _bel in rows:
        members = cast.get(did) or []
        if kind == AFFAIR_KIND:
            if any(c == a for c, _r in members):
                continue                              # a is the other lover: no wrong done to a
            partners = [c for c, r in members if c != b and r in ("actor", "partner")]
            if partners and all(c in lawful for c in partners):
                continue                              # lawful plural union, not adultery
            out.append({"deed": did, "kind": kind})
        elif any(c == a and r == "victim" for c, r in members):
            out.append({"deed": did, "kind": kind})
    return out


def jealous_grievances(conn, a, b):
    """A jealous wife's grievance: `a` is married to `b` and `b` TOOK a co-wife or a concubine after her
    (MARRIED_TO.wed / CONCUBINE_OF.since later than a's own wedding). Only where her jealousy HEAT about `b`
    stands at jealousy_heat.GRIEVANCE_HEAT (the disposition's curve over what she holds: the co-wife taken is
    itself heat evidence) - no longer a trait."""
    from db import jealousy_heat
    if not _one(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]->(b:Character {id: $b}) RETURN a.id",
                {"a": a, "b": b}):
        return []
    today = jealousy_heat._today_ord(conn)
    if not jealousy_heat._standing_evidence(conn, a, b, today):
        return []
    h = jealousy_heat.heat(conn, a, b, today=today)
    if h["heat"] < jealousy_heat.GRIEVANCE_HEAT:
        return []
    return [{"deed": "", "kind": e["kind"], "other": e["rival"]}
            for e in h["evidence"] if e["source"] == "bond"]


def strain(conn, a, b):
    """How much `a` has against `b`. READ, never stored. -> {"opinion", "trust", "hatred", "grievances",
    "eligible", "score"}. hatred = opinion <= HATE_OPINION AND trust <= HATE_TRUST; eligible = hatred AND at
    least one grievance (coldness alone never qualifies); score = how far past the hatred lines plus 10 a
    grievance - it only ORDERS the deciders (the more strained soul moves first)."""
    op = _score(conn, a, b, "OPINION_OF")
    tr = _score(conn, a, b, "TRUST_OF")
    hatred = op <= HATE_OPINION and tr <= HATE_TRUST
    gr = grievances(conn, a, b) if hatred else []
    if hatred:
        gr = gr + jealous_grievances(conn, a, b)
    return {"opinion": op, "trust": tr, "hatred": hatred, "grievances": gr,
            "eligible": bool(hatred and gr),
            "score": (-(op + tr) // 2) + 10 * len(gr)}


# ---------------------------------------------------------------------------
# the doors of the faiths
# ---------------------------------------------------------------------------

def door(conn, ini, other):
    """Which door `ini`'s OWN faith opens to him against `other` NOW. -> {"open", "how", "kind", "piety",
    "gold", "why"}; how = 'divorce' | 'repudiation' | 'annulment' | 'khul' | None. A Catholic needs the
    piety and the coin (else he endures) and a Zealous one never seeks it; the get and the easy
    declaration are always open; the Sunni husband repudiates and the Sunni wife seeks khul'."""
    from db import religion, religion_catalog as catalog, religion_mechanics as rm
    rid, _name = religion.religion_of(conn, ini)
    kind = catalog.doctrine(rid or "rel_catholic", "divorce", "none")
    traits, piety = _traits_piety(conn, ini)
    gold = (rm._char(conn, ini) or {}).get("gold", 0)
    res = {"open": False, "how": None, "kind": kind, "piety": 0, "gold": 0, "why": ""}
    if kind == "clergy_annulment":
        if "Zealous" in traits:
            res["why"] = f"a zealot of {rm.holy_house(rid)} does not seek its annulment"
        elif piety < rm.ANNUL_COST:
            res["why"] = "too little piety"
        elif gold < rm.ANNUL_GOLD:
            res["why"] = f"cannot pay {rm.holy_house(rid)}"
        else:
            res.update(open=True, how="annulment", piety=rm.ANNUL_COST, gold=rm.ANNUL_GOLD)
    elif kind == "male_repudiation":
        if _gender(conn, ini) == "Male":
            res.update(open=True, how="repudiation", piety=GET_PIETY[kind])
        else:
            res.update(open=True, how="khul")
    elif kind in ("mutual_get", "easy"):
        res.update(open=True, how="divorce", piety=GET_PIETY[kind])
    else:
        res["why"] = "their faith holds marriage indissoluble"
    return res


def _pact_rests(conn, a, b):
    try:
        from db import alliances
        return any({c for c in (con.get("marriage") or []) if c} == {a, b}
                   for con in alliances.load_state(conn)["consents"].values())
    except Exception:
        return False


def _dowry_of(conn, a, b):
    row = _one(conn, "MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) "
                     "RETURN coalesce(r.dowry, 0) ORDER BY r.dowry DESC", {"a": a, "b": b})
    return int(row[0]) if row else 0


def weekly_p(conn, ini, other, kind="marriage"):
    """The odds the weekly die is rolled against. BASE_P; Content / Loyal halve it, Vengeful / Wrathful
    raise it by half again; a RULER weighs the pact the match holds and the dowry he would hand back."""
    from db import lieges, religion_mechanics as rm
    traits, _piety = _traits_piety(conn, ini)
    p = BASE_P
    if traits & set(RESIST):
        p *= RESIST_MULT
    if traits & set(PRESS):
        p *= PRESS_MULT
    if kind == "marriage" and lieges.is_ruler(conn, ini):
        if _pact_rests(conn, ini, other):
            p *= RULER_PACT_MULT
        if _dowry_of(conn, ini, other) > 0:
            matri = rm.marriage_is_matrilineal(conn, ini, other)
            groom = other if (_gender(conn, ini) == "Male") == bool(matri) else ini
            if groom == ini:                          # the dowry runs back from HIS house
                p *= RULER_DOWRY_MULT
    return max(0.0, min(1.0, p))


# ---------------------------------------------------------------------------
# khul': whose permission, and his answer
# ---------------------------------------------------------------------------

def permission_giver(conn, wife, husband=""):
    """(cid, role) of the one whose permission the khul' of `wife` needs. role: 'self' (she is a
    titleholder: her own head), 'head' (her blood family head), 'regent' (the head is a child: his
    regent), 'kin' (the head is a prisoner / not free: the nearest free adult blood kin, never her own
    descendant), 'alone' (nobody is left: she decides alone)."""
    from db import portions, regency, ages, deeds
    head, _why = portions.blood_house_head_of(conn, wife)
    if head == wife:
        return wife, "self"
    if head and _free_adult(conn, head):
        return head, "head"
    if head and _alive(conn, head) and ages.is_minor(deeds.age_now(conn, head)):
        reg = regency.regent_of(conn, head)
        rc = (reg or {}).get("regent_cid") or ""
        if rc and rc not in (wife, husband) and _free_adult(conn, rc):
            return rc, "regent"
    g = portions._graph(conn)
    if g is not None:
        up, down = portions._updown(g)
        found = portions.line_of(up, down, wife)
        for kin, (k, j) in sorted(found.items(), key=lambda kv: (kv[1][0] + kv[1][1], kv[0])):
            if k == 0 or kin in g.dead or kin in (head, husband, wife):
                continue
            if _free_adult(conn, kin):
                return kin, "kin"
    return wife, "alone"


def khul_yes_p(conn, giver, wife, husband):
    """The odds that `giver` permits the khul'. He weighs his regard for her against his regard for the
    husband's house (OPINION_OF, -100..100, so +-0.5 at the extremes), the dowry the house would otherwise
    have back (up to -0.4) and the pact the match holds (-0.15)."""
    ow = _score(conn, giver, wife, "OPINION_OF")
    oh = _score(conn, giver, husband, "OPINION_OF")
    p = 0.5 + (ow - oh) / 200.0
    p -= 0.4 * min(1.0, _dowry_of(conn, wife, husband) / float(DOWRY_FULL))
    if _pact_rests(conn, wife, husband):
        p -= 0.15
    return max(0.05, min(0.95, p))


def release_yes_p(conn, patron, concubine):
    """The odds a patron lets a concubine go: his regard for her, and the children she bore him."""
    op = _score(conn, patron, concubine, "OPINION_OF")
    kids = _rows(conn, "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(c:Character)<-[:IS_PARENT_OF]-"
                       "(k:Character {id: $k}) RETURN DISTINCT c.id", {"p": patron, "k": concubine})
    return max(0.05, min(0.95, 0.5 - op / 200.0 - 0.15 * min(3, len(kids))))


def road_open(conn, soul, spouse):
    """Is a divorce road OPEN to `soul` against `spouse` now - his faith's door would grant it (plot_keep:
    the 'marriage' poison motive is dropped where one is). For a wife seeking khul' it is open when she is
    her own head, or the one to give permission would say yes (p >= 0.5)."""
    d = door(conn, soul, spouse)
    if not d["open"]:
        return False
    if d["how"] != "khul":
        return True
    giver, role = permission_giver(conn, soul, spouse)
    if role in ("self", "alone"):
        return True
    return khul_yes_p(conn, giver, soul, spouse) >= 0.5


# ---------------------------------------------------------------------------
# pending requests (the player is the one to answer: P4 builds his chip)
# ---------------------------------------------------------------------------

def _load_state(conn):
    from db import religion_mechanics as rm
    return rm._religion_state(conn)


def requests(conn):
    """{request id: record}: every khul' / release request on file."""
    return dict(_load_state(conn).get(REQ_KEY) or {})


def pending_for(conn, decider):
    """The requests waiting on `decider` (the player, P4): [record]."""
    return [r for _i, r in sorted(requests(conn).items())
            if r.get("status") == "pending" and r.get("decider") == decider]


def _req_id(kind, asker, other):
    return f"{kind}|{asker}|{other}"


def _put_request(conn, rec, day_ord):
    from db import religion_mechanics as rm
    st = rm._religion_state(conn)
    book = dict(st.get(REQ_KEY) or {})
    for rid in [i for i, r in book.items() if int(r.get("day", 0)) < int(day_ord) - REQ_KEEP_DAYS]:
        book.pop(rid, None)
    book[_req_id(rec["kind"], rec["asker"], rec["other"])] = rec
    st[REQ_KEY] = book
    rm._save_religion_state(conn, st)


def _drop_request(conn, kind, asker, other):
    from db import religion_mechanics as rm
    st = rm._religion_state(conn)
    book = dict(st.get(REQ_KEY) or {})
    if book.pop(_req_id(kind, asker, other), None) is not None:
        st[REQ_KEY] = book
        rm._save_religion_state(conn, st)


def answer_request(conn, req_id, yes, day_ord):
    """The player's answer to a request put to him (P4 calls this from his chip). yes -> the khul' /
    the release goes through the door; no -> the refusal holds. -> carry_out's answer shape."""
    rec = requests(conn).get(req_id)
    if not rec or rec.get("status") != "pending":
        return {"result": "none"}
    return _settle(conn, rec, bool(yes), int(day_ord))


def _settle(conn, rec, yes, day_ord):
    """A request answered (by an NPC rule or by the player): grant it, or file the refusal."""
    from db import marriage_end
    kind, asker, other = rec["kind"], rec["asker"], rec["other"]
    if not yes:
        rec = dict(rec, status="refused", day=int(day_ord))
        _put_request(conn, rec, day_ord)
        return {"result": "refused", "decider": rec["decider"]}
    _drop_request(conn, kind, asker, other)
    if kind == "khul":
        if not _bond_alive(conn, asker, other, "marriage"):
            return {"result": "none"}
        res = marriage_end.dissolve(conn, asker, other, "khul", day=_date(day_ord), reason="khul")
    else:
        if not _bond_alive(conn, other, asker, "patron_puts"):
            return {"result": "none"}
        res = marriage_end.put_aside(conn, other, asker, day=_date(day_ord), by_request=True)
    return {"result": "ended" if res.get("ok") else "none", "how": "khul" if kind == "khul" else "put_aside",
            "ended": res}


def _ask(conn, kind, asker, other, decider, yes_p, day_ord, wk):
    """Put the request to its decider. A refusal on file holds REFUSAL_HOLD_DAYS; a pending one waits;
    the PLAYER as decider is never answered for - a pending record is left."""
    old = requests(conn).get(_req_id(kind, asker, other))
    if old:
        if old.get("status") == "pending":
            return {"result": "pending", "decider": old.get("decider")}
        if old.get("status") == "refused" and int(day_ord) - int(old.get("day", 0)) < REFUSAL_HOLD_DAYS:
            return {"result": "refused", "decider": old.get("decider"), "held": True}
    rec = {"kind": kind, "asker": asker, "other": other, "decider": decider, "day": int(day_ord),
           "status": "pending"}
    if decider == _player(conn):
        _put_request(conn, rec, day_ord)
        try:
            # P4: the ask reaches him - she walks up in his keep, else a letter rides (never a toast)
            from db import marriage_player
            marriage_player.bring(conn, rec, day_ord)
        except Exception as exc:
            print(f"[marriage_strain] request not brought to the lord: {exc}")
        return {"result": "pending", "decider": decider}
    yes = _h01(f"mreq|{kind}|{decider}|{asker}|{other}|{wk}") < yes_p
    return _settle(conn, rec, yes, day_ord)


# ---------------------------------------------------------------------------
# the decision and its execution
# ---------------------------------------------------------------------------

def eligible_now(conn, ini, other, kind):
    """The bond stands, both live, the decider a free adult who is not the player, nobody in a cell, and
    strain says eligible. -> the strain dict, or None."""
    if not _bond_alive(conn, ini, other, kind):
        return None
    if ini == _player(conn) or not _free_adult(conn, ini) or not _alive(conn, other) or _held(conn, other):
        return None
    e = strain(conn, ini, other)
    return e if e["eligible"] else None


def carry_out(conn, ini, other, kind, day_ord, wk):
    """`ini` ends it (the die has hit and the soul has chosen): through his faith's door for a marriage, by
    put_aside for a patron, by a request to the patron for a concubine. Re-checks eligibility and the door
    at this moment. -> {"result": 'ended' | 'pending' | 'refused' | 'endures' | 'none', "how", ...}."""
    from db import marriage_end, religion, religion_mechanics as rm
    if eligible_now(conn, ini, other, kind) is None:
        return {"result": "none"}
    if kind == "patron_puts":
        res = marriage_end.put_aside(conn, ini, other, day=_date(day_ord))
        return {"result": "ended" if res.get("ok") else "none", "how": "put_aside", "ended": res}
    if kind == "concubine_asks":
        return _ask(conn, "release", ini, other, other, release_yes_p(conn, other, ini), day_ord, wk)
    d = door(conn, ini, other)
    if not d["open"]:
        return {"result": "endures", "why": d["why"]}
    if d["how"] == "khul":
        giver, role = permission_giver(conn, ini, other)
        if role in ("self", "alone"):
            res = marriage_end.dissolve(conn, ini, other, "khul", day=_date(day_ord), reason="khul")
            return {"result": "ended" if res.get("ok") else "none", "how": "khul", "role": role, "ended": res}
        got = _ask(conn, "khul", ini, other, giver, khul_yes_p(conn, giver, ini, other), day_ord, wk)
        got["role"] = role
        return got
    # the get / repudiation / annulment: pay as the player's petition pays, then the facade
    if d["gold"]:
        rm._pay_county(conn, ini, d["gold"], "annulment")
    if d["piety"]:
        religion.grant_piety(conn, ini, -d["piety"], "marriage_end_" + d["how"])
    ok, why = rm.divorce(conn, ini, other, at_day=_date(day_ord), via_annulment=(d["how"] == "annulment"))
    return {"result": "ended" if ok else "none", "how": d["how"], "reason": why}


def _hated(conn):
    """ONE query per bond kind: the directed (ini, other, kind) whose opinion already sits at the hatred
    line. The trust line and the grievances are read only for these (a handful)."""
    out = []
    for q, kind in (
            ("MATCH (a:Character)-[:MARRIED_TO]->(b:Character), (a)-[o:OPINION_OF]->(b) "
             "WHERE o.score <= $t AND coalesce(a.is_dead, false) = false "
             "AND coalesce(b.is_dead, false) = false RETURN DISTINCT a.id, b.id ORDER BY a.id, b.id",
             "marriage"),
            ("MATCH (k:Character)-[:CONCUBINE_OF]->(p:Character), (p)-[o:OPINION_OF]->(k) "
             "WHERE o.score <= $t AND coalesce(k.is_dead, false) = false "
             "AND coalesce(p.is_dead, false) = false RETURN DISTINCT p.id, k.id ORDER BY p.id, k.id",
             "patron_puts"),
            ("MATCH (k:Character)-[:CONCUBINE_OF]->(p:Character), (k)-[o:OPINION_OF]->(p) "
             "WHERE o.score <= $t AND coalesce(k.is_dead, false) = false "
             "AND coalesce(p.is_dead, false) = false RETURN DISTINCT k.id, p.id ORDER BY k.id, p.id",
             "concubine_asks")):
        for a, b in _rows(conn, q, {"t": HATE_OPINION}):
            out.append((a, b, kind))
    return out


def in_bubble(conn, cid):
    """Does `cid` stand in the player's live keep (the model's mind lane answers for him there)?"""
    try:
        from db import blackmail
        bubble = blackmail._bubble()
        return bool(bubble) and blackmail._live_place(conn, cid) == bubble
    except Exception:
        return False


def _asks_the_soul(conn, ini):
    from db import reaction_lane as rl
    return bool(rl.MARRIAGE_SYSTEM) and rl.model_available() and rl.enriched(conn, ini) \
        and in_bubble(conn, ini)


def weekly(conn, day_ord, events=None, state=None):
    """The weekly pass (lifecycle_engine step 4b, on day_ord % 7 == WEEK_DAY). For every directed pair
    whose hatred and known grievance make the soul eligible, a keyed die (pair + week) at weekly_p; a hit
    walks him to his faith's door (carry_out), or, for an enriched soul in the player's keep, queues the
    mind lane's 'marriage' question (the rules answer - end it - stands when no model answers).
    Cheap: one query per bond kind, then reads for the few souls past the opinion line.
    -> {"ended": [...], "queued": [...], "pending": [...], "refused": [...], "endured": n}."""
    out = {"ended": [], "queued": [], "pending": [], "refused": [], "endured": 0}
    if int(day_ord) % WEEK_LEN != WEEK_DAY:
        return out
    wk = int(day_ord) // WEEK_LEN
    cands = []
    for ini, other, kind in _hated(conn):
        e = eligible_now(conn, ini, other, kind)
        if e is not None:
            cands.append((-e["score"], ini, other, kind))
    cands.sort()
    for _neg, ini, other, kind in cands:
        if not _bond_alive(conn, ini, other, kind):
            continue                                   # an earlier decider of this pair already ended it
        if _h01(f"mstrain|{kind}|{_pair(ini, other)}|{ini}|{wk}") >= weekly_p(conn, ini, other, kind):
            continue
        if _asks_the_soul(conn, ini):
            from db import reaction_lane as rl
            if rl.request(conn, ini, "marriage",
                          {"soul": ini, "other": other, "kind": kind, "week": wk}, int(day_ord) * 1440 + 720):
                out["queued"].append((ini, other, kind))
                continue
        got = carry_out(conn, ini, other, kind, day_ord, wk)
        res = got.get("result")
        if res == "ended":
            out["ended"].append((ini, other, kind, got.get("how")))
        elif res == "pending":
            out["pending"].append((ini, other, kind))
        elif res == "refused":
            out["refused"].append((ini, other, kind))
        elif res == "endures":
            out["endured"] += 1
    return out
