"""marriage_end.py - THE ONE DOOR every marriage ends through (marriage under strain, P1).

Plan: ~/.claude/plans/marriage-under-strain.md sections 5.1-5.4. Before this module a divorce was
`religion_mechanics.divorce` only, reached from the player's faith petition, and the dungeon's
captivity fate cut the bond by hand: coin moved by a raw SET, the dowry was never sent back, the alliance
died only at the month's end, the wife stayed on in the husband's keep, nothing was recorded as a deed.

  dissolve(conn, initiator, spouse, how)   a marriage ends. how = 'divorce' | 'repudiation' |
      'annulment' | 'khul' | 'captivity'. It swaps MARRIED_TO for FORMER_SPOUSE_OF (both ways),
      deletes any IS_LOVER between the pair, strips 'Consort', ends the alliance NOW, sends the dowry
      back (unless she is at fault or it is khul'), pays the personal settlement, moves the one who
      married in (the road home, db/seekers.py), writes the deed and a memory for each.
  put_aside(conn, patron, concubine)       a concubine is let go: CONCUBINE_OF out,
      FORMER_CONCUBINE_OF in (the village pass and the player's offer never take her back), a parting
      gift, the same road.
  was_put_aside_by(conn, woman, patron)    the re-take refusal.

THE MONEY LAW (user, 11-02): money never enters a purse until both parties know of it. Two souls at the
same place at the moment -> purse.transfer at once. Otherwise the coin is ESCROWED on a letter exactly as
plot_betray escrows a traitor's price: it leaves the payer's purse when the letter is sealed, rides with it
(letter field `divorce_escrow`), and lands when the letter ARRIVES at the one it is for; a recipient who
died in flight (the letter comes home), or is dead when it lands, is paid through his house's chest / his
estate; a letter stolen on the road refunds the payer; plot_betray.settle_held_escrows (called by
death_engine.kill) settles a delivered-but-unopened letter whose reader has died. Never a raw `SET c.gold`.
post_engine counts `divorce_escrow` mail as instrument mail (BETRAY_KEYS) so the road, the nook, the dead
recipient and the player's seal all treat it as it treats a betray payment.

NO TOAST, NO NOTICE: the news travels by eyes and the word (a deed with its knowers, a letter).

POST-COMMIT ONLY: deeds.record may run DDL, which auto-commits (Kuzu law 4): never call from inside a
transaction.
"""
import datetime
import json

KINDS = {"divorce": "divorce", "repudiation": "repudiation", "annulment": "annulment",
         "khul": "khul"}            # how -> deed kind (captivity: the dungeon's own deed tells it)
HOWS = tuple(KINDS) + ("captivity",)
HOW_WORDS = {"divorce": "put asunder by the get", "repudiation": "put away by repudiation",
             "annulment": "annulled by the holy house", "khul": "ended by khul'",
             "captivity": "cut by a captor's hand", "put_aside": "put aside"}
PARTING_GIFT_FRAC = 0.10            # a put-aside concubine's parting gift: a tenth of her patron's purse
HEAD_HIT_CLEAN = -20                # her house head's regard of the one who sent her home, she blameless
HEAD_HIT_FAULT = -5                 # ... she at fault
# the deeds that put a wife at fault, KNOWN to the husband: an affair (intimacy with another), and a
# plot / poison / assault against HIM
_FAULT_AGAINST_HIM = ("poison", "assault", "plot_begun", "conspired")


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


def _day_of(conn, day):
    """-> (date, ordinal)."""
    if day is None:
        from db import religion_mechanics as rm
        d = rm._today(conn)
    elif isinstance(day, datetime.datetime):
        d = day.date()
    elif isinstance(day, datetime.date):
        d = day
    else:
        d = datetime.date.fromordinal(int(day))
    return d, d.toordinal()


def _name(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (r[0] if r and r[0] else "") or "someone"


def _pair(a, b):
    return "|".join(sorted((a, b)))


def _gender(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": cid})
    return (r[0] if r else "") or ""


def _alive(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(r) and not r[0]


def _place(conn, cid):
    """The fort / settlement a soul STANDS in now (LOCATED_IN walked up) - never his bed's roof, which does
    not move when he rides out. '' when he has no live anchor (on the road): the money law then treats the
    two as NOT in one place and escrows it on a letter."""
    try:
        from db import word
        row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                         "RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
        return (word.place_of(conn, row[0]) if row else "") or ""
    except Exception:
        return ""


def _now_min(conn, day_ord):
    try:
        from db import drama_engine as de
        now = int(de.now_abs(conn) or 0)
        if now > 0 and now // 1440 == int(day_ord):
            return now
    except Exception:
        pass
    return int(day_ord) * 1440 + 720


def was_put_aside_by(conn, woman, patron):
    """Did `patron` put `woman` aside once (FORMER_CONCUBINE_OF woman -> patron)? False on a world
    that has no such table yet."""
    if not woman or not patron:
        return False
    try:
        return bool(_one(conn, "MATCH (w:Character {id: $w})-[:FORMER_CONCUBINE_OF]->"
                               "(p:Character {id: $p}) RETURN w.id", {"w": woman, "p": patron}))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# fault: the wife is the DOER of a deed against him that he KNOWS
# ---------------------------------------------------------------------------

def _wife_at_fault(conn, wife, husband):
    """Is `wife` at fault in the eyes of `husband`: the doer (actor / partner) of a deed he KNOWS - an
    affair (an `intimacy` that does not name him), or a plot / poison / assault with HIM as the victim.
    Read from the deeds (INVOLVED_IN + KNOWS_DEED); nothing is stored."""
    from db import deeds
    kinds = ["intimacy"] + list(_FAULT_AGAINST_HIM)
    try:
        rows = _rows(conn, "MATCH (w:Character {id: $w})-[i:INVOLVED_IN]->(d:Deed)"
                           "<-[:KNOWS_DEED]-(h:Character {id: $h}) "
                           "WHERE d.kind IN $k RETURN d.id, d.kind, i.role ORDER BY d.id",
                     {"w": wife, "h": husband, "k": kinds})
    except Exception:
        return False
    for did, kind, role in rows:
        if role not in ("actor", "partner"):
            continue
        cast = deeds.involved(conn, did)
        if kind == "intimacy":
            if not any(c == husband for c, _r in cast):
                return True                           # she lay with another and he knows it
        elif any(c == husband and r == "victim" for c, r in cast):
            return True
    return False


# ---------------------------------------------------------------------------
# who leaves
# ---------------------------------------------------------------------------

def _leaver(conn, a, b, matrilineal):
    """The one of the pair who leaves, or None. The one who married IN (the wife; the husband when the
    match was matrilineal). A ruler or the player never moves (as at a wedding, matchmaking._arranged_mover):
    if the one who married in is fixed, the other - who came to the ruler's house - goes; two fixed
    souls live apart already. A pair of one sex has no married-in side: nobody is moved."""
    from db import matchmaking
    ga, gb = _gender(conn, a), _gender(conn, b)
    if not ga or not gb or ga == gb:
        return None
    fixed = matchmaking._rulers_and_player(conn)
    wife, husband = (a, b) if ga == "Female" else (b, a)
    married_in, anchor = (husband, wife) if matrilineal else (wife, husband)
    if married_in in fixed and anchor in fixed:
        return None
    if married_in in fixed:
        return anchor
    return married_in


# ---------------------------------------------------------------------------
# the old keep: cleanup before the road
# ---------------------------------------------------------------------------

def _strike_from_visits(conn, cid):
    """She is struck from every noble_travel visit's home_locs / beds / companions (else `_restore_home`
    brings her back to the room she left); a visit she LEADS and is lodged on is dropped, and the guest bed
    she holds at the host's keep is let go."""
    from db import knights, seekers
    visits = seekers._load_visits(conn)
    changed, keep = False, []
    for v in visits:
        if not isinstance(v, dict):
            keep.append(v)
            continue
        if v.get("leader") == cid and not seekers.is_seek_visit(v):
            try:
                knights._strip_from_room_owners(conn, v.get("dest"), cid)
            except Exception:
                pass
            changed = True
            continue                       # the visit's return trip is hers no more
        for key in ("home_locs", "beds"):
            if isinstance(v.get(key), dict) and cid in v[key]:
                v[key] = {k: x for k, x in v[key].items() if k != cid}
                changed = True
        if cid in (v.get("companions") or []):
            v["companions"] = [x for x in v["companions"] if x != cid]
            changed = True
        keep.append(v)
    if changed:
        seekers._save_visits(conn, keep)


def _pack_wardrobe(conn, cid):
    """Her MINTED wardrobe's garments carry `kept: <the room she left>`; she takes them with her: kept =
    CARRIED (on her person, the state a homeless soul's clothes are in), so the new roof's chest is where
    she unpacks them. The minimal re-home - no garment is left behind in a room that is no longer hers."""
    from db import dressing, outfit_store
    for iid, blob in dressing._owned_garments(conn, cid):
        kept = blob.get("kept")
        if kept in (None, "", outfit_store.WORN, outfit_store.CARRIED):
            continue
        blob["kept"], blob["carrier"] = outfit_store.CARRIED, None
        dressing._set_blob(conn, iid, blob)


def _keep_of(conn, cid):
    """The fort she LIVES in (her bed's roof, then her home), not the one she happens to stand in: a
    concubine visiting another court still has her chamber and her people at home."""
    from db import household_roles as hr
    try:
        from db import post_engine
        home = post_engine.place_of_char(conn, cid)
        row = hr._loc_row(conn, home) if home else None
        if row and row[1] in ("Fortification", "Fort"):
            return row[0]
    except Exception:
        pass
    return hr.fort_of(conn, cid) or ""


def _clear_old_keep(conn, cid, *, keep_bed=False):
    """Everything that ties `cid` to the keep she is leaving, short of her body: her name off the
    chamber's owner list (before she claims a new one, else castle_household_assign puts her back), her
    bed, her wardrobe, whoever served her (a lady-in-waiting / companion / squire re-pointed; her page /
    handmaid freed to the attendant law), her home (c.home_id, else the attendant law binds new people to
    her and the household roles re-seat her), the lady of the keep re-chosen, any noble_travel visit that
    would bring her back. `keep_bed`: a prisoner keeps her cell (the dungeon owns where she sleeps).
    -> the fort she leaves ('' if none)."""
    from db import household_roles as hr, knights
    fort = _keep_of(conn, cid)
    if fort:
        try:
            knights._strip_from_room_owners(conn, fort, cid)
        except Exception as exc:
            print(f"[marriage_end] chamber owner not struck: {exc}")
    if not keep_bed:
        conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = ''", {"c": cid})
    for step, fn in (("wardrobe", lambda: _pack_wardrobe(conn, cid)),
                     ("visits", lambda: _strike_from_visits(conn, cid)),
                     ("attendants", lambda: (hr.reassign(conn, cid, fort_id=fort or None),
                                             hr.pass_attendants(conn, cid, None))),
                     ("keep roles", lambda: hr.ensure_fort_household_roles(conn, fort, is_doctor=True)
                      if fort else None)):
        try:
            fn()
        except Exception as exc:
            print(f"[marriage_end] {step} of {cid} skipped: {exc}")
    return fort


def _leave_court_and_keep(conn, cid, d):
    """The leaver's council seat / envoy post and her ties to the keep go at the ending - a PRISONER too
    (a captive cannot sit a council or own a chamber); only her cell (bed) stays the dungeon's."""
    try:
        from db import matchmaking
        matchmaking._leave_old_court(conn, cid, d)
    except Exception as exc:
        print(f"[marriage_end] court seat not vacated: {exc}")
    _clear_old_keep(conn, cid, keep_bed=dungeon_held(conn, cid))


# ---------------------------------------------------------------------------
# the road
# ---------------------------------------------------------------------------

def _send_home(conn, leaver, stayer, why, day_ord, state=None):
    """Register the leaver with the seekers module (the road a dismissed knight takes): her kin home
    FIRST, then other courts, then a town. A PRISONER keeps her cell: only her home changes, to her blood
    house's seat, so dungeon.release sends her there. -> 'prisoner' | 'seekers' | 'none'."""
    from db import dungeon, portions, seekers
    if dungeon.edge_of(conn, leaver) is not None:
        try:
            from db import household_roles as hr
            head, _why = portions.blood_house_head_of(conn, leaver)
            hf = hr.fort_of(conn, head) if head else ""
            if hf:
                conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": leaver, "h": hf})
                # dungeon.release sends a freed prisoner to the home the DUNGEON recorded when it took
                # her (rec["home"]) and gives her back her old bed: both now name her own house
                st = dungeon.load_state(conn)
                rec = (st.get("p") or {}).get(leaver)
                if rec is not None:
                    rec["home"], rec["bed"] = hf, None
                    dungeon.save_state(conn, st)
        except Exception as exc:
            print(f"[marriage_end] prisoner's home not changed: {exc}")
        return "prisoner"
    from db import finance_engine as fe
    own = state is None
    st = fe._load_state(conn) if own else state
    rec = seekers.leave_service(conn, st, leaver, stayer, why, day_ord)
    if own and rec is not None:
        fe._save_state(conn, st)
    return "seekers" if rec is not None else "none"


# ---------------------------------------------------------------------------
# the money: now when both know, on a letter otherwise
# ---------------------------------------------------------------------------

def _terms_line(conn, sender, recipient, amount, what):
    """Only a letter that is to be READ by the lord carries words (an instrument's terms, not a voice)."""
    from db import post_engine
    pid = post_engine._player_id(conn)
    if pid and pid in (sender, recipient):
        return f"{amount} pence, {what}."
    return ""


def _escrow_letter(conn, sender, recipient, esc, now_min, seq, what):
    from db import post_engine
    body = _terms_line(conn, sender, recipient, esc["amount"], what)
    lid = post_engine.create_letter(conn, sender, recipient, body, intent="news", signed=True,
                                    origin="instrument", sent_minute=int(now_min) + int(seq))
    if not lid:
        return ""
    lt = post_engine.load_letter(conn, lid)
    if lt is None:
        return ""
    lt["divorce_escrow"] = esc
    post_engine.save_letter(conn, lt)
    return lid


def _pay(conn, *, kind, pair, a, b, src, dst, amount, sender, recipient, day_ord, what, seq=0):
    """Move `amount` (what the payer holds, if less) from endpoint `src` to `dst` by the money law.
    sender / recipient are the SOULS who must know (a title chest's holder, or the spouse): at the same
    known place -> at once; else escrowed on a letter between them. -> {"moved", "mode"}."""
    from db import purse
    amount = int(amount or 0)
    if amount <= 0 or src is None or dst is None:
        return {"moved": 0, "mode": "none"}
    key = f"mend|{pair}|{kind}"
    ps, pr = _place(conn, sender), _place(conn, recipient)
    if sender == recipient or (ps and pr and ps == pr):   # an unknown place is NOT the same place
        moved = int(purse.transfer(conn, src, dst, amount, what, partial=True, key=key,
                                   day_ord=day_ord) or 0)
        return {"moved": moved, "mode": "at once"}
    taken = int(purse.transfer(conn, src, None, amount, what, partial=True, key=key + "|esc",
                               day_ord=day_ord) or 0)
    if taken <= 0:
        return {"moved": 0, "mode": "none"}
    esc = {"amount": taken, "src": list(src), "dst": list(dst), "kind": kind, "key": key,
           "a": a, "b": b, "state": "held", "what": what}
    lid = _escrow_letter(conn, sender, recipient, esc, _now_min(conn, day_ord), seq, what)
    if not lid:
        # no post to carry it: the coin goes home and then to its owner at once (never stranded)
        purse.transfer(conn, None, src, taken, what + " (refund)", key=key + "|home", day_ord=day_ord)
        moved = int(purse.transfer(conn, src, dst, taken, what, partial=True, key=key + "|now",
                                   day_ord=day_ord) or 0)
        return {"moved": moved, "mode": "at once"}
    return {"moved": 0, "mode": "escrowed", "escrowed": taken, "letter": lid}


def _dissolved(conn, esc):
    """Did the thing the escrow was for happen? (An escrow is only ever sealed when it did; the check
    keeps a khul' / put-aside escrow whose bond still stands from paying out.)"""
    a, b = esc.get("a"), esc.get("b")
    kind = esc.get("kind")
    if not a or not b:
        return True
    if kind == "put_aside":
        return not _one(conn, "MATCH (k:Character {id: $k})-[:CONCUBINE_OF]->(p:Character {id: $p}) "
                              "RETURN k.id", {"k": a, "p": b})
    if kind in ("khul",):
        return not _one(conn, "MATCH (x:Character {id: $a})-[:MARRIED_TO]->(y:Character {id: $b}) "
                              "RETURN x.id", {"a": a, "b": b})
    return True


def _close_escrow(conn, letter, esc, now_min, *, to):
    """Close a held escrow ONCE (the flag is saved first: a replay finds it closed). to='dst' lands it
    at its destination (a dead destination pays that house through its chest / estate); to='src' refunds
    the payer - and a 'dst' whose bond still stands (a khul' / put-aside that dissolved nothing) is
    refunded too. -> pence landed at dst (0 on a refund)."""
    from db import post_engine, purse
    if esc.get("state") != "held":
        return 0
    if to == "dst" and not _dissolved(conn, esc):
        to = "src"
    esc["state"] = "landed" if to == "dst" else "refunded"
    letter["divorce_escrow"] = esc
    try:
        post_engine.save_letter(conn, letter)
    except Exception as exc:
        print(f"[marriage_end] escrow flag not saved: {exc}")
    day = int(now_min) // 1440
    amount = int(esc.get("amount") or 0)
    key = str(esc.get("key") or "mend")
    src, dst = tuple(esc.get("src") or ()), tuple(esc.get("dst") or ())
    landed = 0
    if to == "dst":
        landed = _land(conn, dst, amount, key + "|land", day, esc.get("what") or "A marriage ended",
                       str(letter.get("recipient_cid") or ""))
        amount -= landed
    if amount > 0 and src:
        # refunded, or the destination is gone: the payer takes the rest home
        # (through _land like the forward path: a payer who died while the letter was out is paid to his
        # estate by plot_betray._land_coin, never onto his corpse's purse)
        _land(conn, src, amount, key + "|home", day, "A marriage ended (refund)",
              str(letter.get("sender_cid") or ""))
    return landed


def escrow_in_flight(conn):
    """Pence a marriage's money letters hold right now (taken from the payer, not yet landed or refunded):
    coin_conservation_probe counts it with the purses, the chests and the other escrows."""
    from db import post_engine
    n = 0
    for l in post_engine.all_letters(conn):
        esc = l.get("divorce_escrow") or {}
        if esc and esc.get("state") == "held":
            n += int(esc.get("amount") or 0)
    return n


def _land(conn, dst, amount, key, day, what, recipient):
    """Put escrowed silver at `dst`: a title chest as it stands (whoever holds it now), a living
    soul's purse, a dead soul's coin by plot_betray._land_coin (his estate: kin, house head, county).
    Failing all, the named recipient's purse. -> pence landed."""
    from db import plot_betray, purse
    if not dst:
        return 0
    got = 0
    if dst[0] == "title":
        got = int(purse.transfer(conn, None, dst, amount, what, key=key, day_ord=day) or 0)
    elif dst[0] == "char":
        got = int(plot_betray._land_coin(conn, dst, amount, key, day) or 0)
    else:
        got = int(purse.transfer(conn, None, dst, amount, what, key=key, day_ord=day) or 0)
    if got < amount and recipient and recipient != (dst[1] if dst[0] == "char" else None):
        got += int(plot_betray._land_coin(conn, ("char", recipient), amount - got, key + "c", day) or 0)
    return got


def on_escrow_letter(conn, letter, cid, now_min):
    """plot_betray.on_letter_delivered's door for a `divorce_escrow` letter (post_engine hands every
    reader of betray-class mail there). The one it is FOR, reading or receiving it, is paid; a letter
    RETURNED to its sender (the recipient died) pays the dead one's house; a third reader finds nothing
    to take. -> {"event": ...} or None."""
    esc = letter.get("divorce_escrow") or {}
    if not esc or esc.get("state") != "held" or not cid:
        return None
    if letter.get("state") == "purloined":
        return None
    recipient = str(letter.get("recipient_cid") or "")
    if letter.get("returned"):
        n = _close_escrow(conn, letter, esc, now_min, to="dst")
        return {"event": "returned", "landed": n}
    if cid == recipient:
        n = _close_escrow(conn, letter, esc, now_min, to="dst")
        return {"event": "paid", "landed": n}
    return {"event": "snooped"}


def on_escrow_purloined(conn, letter, now_min):
    """A divorce escrow letter was seized off its road: the payer takes the coin home."""
    esc = letter.get("divorce_escrow") or {}
    if esc and esc.get("state") == "held":
        _close_escrow(conn, letter, esc, now_min, to="src")


def settle_held_escrows(conn, cid, now_min):
    """plot_betray.settle_held_escrows' door (death_engine.kill, plot_depose): a `divorce_escrow` letter
    that lies delivered but UNOPENED with a recipient who has just died is landed at its destination (his
    house's chest / his estate) - never left holding the coin. A living recipient reads it as an NPC.
    -> the number of letters settled."""
    from db import post_engine
    n = 0
    alive = _alive(conn, cid)
    for l in post_engine.all_letters(conn):
        esc = l.get("divorce_escrow") or {}
        if not esc or esc.get("state") != "held" or str(l.get("recipient_cid") or "") != cid:
            continue
        if l.get("state") not in ("delivered_hand", "collected", "delivered_room") or l.get("returned"):
            continue
        try:
            if alive:
                on_escrow_letter(conn, l, cid, now_min)
                post_engine.set_state(conn, l, "read", drop_room="")
            else:
                _close_escrow(conn, l, esc, now_min, to="dst")
            n += 1
        except Exception as exc:
            print(f"[marriage_end] held escrow of {l.get('id')} not settled: {exc}")
    return n


# ---------------------------------------------------------------------------
# the alliance, the regard, the memories, the deed
# ---------------------------------------------------------------------------

def _end_alliance(conn, a, b, day_ord, breaker):
    """The pact their marriage held ends NOW, not at the month's end (alliances._prune_dead): the stale
    consent is dropped and `alliance_broken` recorded, unless another bond still holds the two houses
    allied. The consents looked at are the one sealed beside THIS match (its `marriage` pair) and the
    one between the realms of their two ruling houses (feasts.ruling_house_of). -> True when one ended."""
    try:
        from db import alliances, feasts
        alliances.invalidate()
        cands = set()
        for key, con in sorted(alliances.load_state(conn)["consents"].items()):
            if {c for c in (con.get("marriage") or []) if c} == {a, b}:
                cands.add(key)
        ta = alliances.top_of(conn, feasts.ruling_house_of(conn, a) or a)
        tb = alliances.top_of(conn, feasts.ruling_house_of(conn, b) or b)
        if ta and tb:
            cands.add(alliances.pair_key(alliances.realm_key(conn, ta), alliances.realm_key(conn, tb)))
        ended = False
        for key in sorted(cands):
            st = alliances.load_state(conn)
            con = st["consents"].get(key)
            if not con or (con.get("against") and not con.get("marriage")):
                continue                              # none, or a war-pact (not a marriage's)
            pair = {c for c in (con.get("marriage") or []) if c}
            if pair and pair != {a, b}:
                continue                              # it rests on another match
            x, _s, y = key.partition("|")
            if alliances.allied(conn, x, y):
                continue                              # another bond keeps the houses allied
            st["consents"].pop(key, None)
            by = None
            try:
                bt = alliances.top_of(conn, breaker) if breaker else ""
                by = alliances.realm_key(conn, bt) if bt else None
            except Exception:
                by = None
            alliances._record_broken(st, key, int(day_ord),
                                     "the marriage that bound the houses ended", conn=conn,
                                     breaker=by)
            alliances.save_state(conn, st)
            ended = True
        alliances.invalidate()
        return ended
    except Exception as exc:
        print(f"[marriage_end] alliance not ended: {exc}")
        return False


def _remember(conn, cid, about, text, now_min, mid, deed_id="", initiator=""):
    """One long_term memory (the bite memory's shape: a stable id, HAS_MEMORY, ABOUT_CHARACTER).
    The PLAYER, when it is the OTHER party who ended it (`initiator` names who did), gets no memory
    here: he does not just know - the deed reaches him by eyes or the word (life_deeds PARTNER_AWAY_KINDS,
    marriage under strain P4); a memory written now would tell him at once."""
    try:
        if initiator and cid != initiator:
            from db import post_engine
            if cid == post_engine._player_id(conn):
                return
        if _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": mid}):
            return
        day = datetime.date.fromordinal(max(1, int(now_min) // 1440))
        conn.execute(
            "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, memory_type: 'long_term', "
            "current_date: $d, current_time: $t, importance: 9, emotional_resonance: 8, "
            "moments: '', deed_id: $dd})",
            {"id": mid, "s": (text or "").replace('"', "'")[:220], "d": day,
             "t": int(now_min) % 1440, "dd": deed_id or ""})
        conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                     "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": cid, "m": mid})
        if about:
            conn.execute("MATCH (m:MemoryNode {id: $m}), (a:Character {id: $a}) "
                         "CREATE (m)-[:ABOUT_CHARACTER]->(a)", {"m": mid, "a": about})
    except Exception as exc:
        print(f"[marriage_end] memory skipped: {exc}")


def _deed(conn, kind, actor, other, day_ord, knowers):
    """Mint the deed (life_deeds.mint: both are parties, the household and kin learn it)."""
    try:
        from db import life_deeds
        minute = day_ord * 1440 + 12 * 60
        return life_deeds.mint(
            conn, kind, actor, minute=minute,
            deed_id=f"deed_{kind}_{life_deeds._h(_pair(actor, other))}_{day_ord}",
            roles={other: "jilted"}, parties=[actor, other], knowers=knowers,
            place_id=life_deeds.location_of(conn, actor),
            allow_player=(actor, other))
    except Exception as exc:
        print(f"[marriage_end] {kind} deed skipped: {exc}")
        return None


def _knowers(conn, *souls):
    """Eyes and the word, not a broadcast: each party's close kin and the household of the fort they
    stand in (as life_deeds.betrothal_broken names its circle)."""
    from db import life_deeds
    out, seen = [], set()
    for s in souls:
        for c in life_deeds.kin_circle(conn, s) + life_deeds._fort_household(conn, s):
            if c and c not in seen and c not in souls:
                seen.add(c)
                out.append(c)
    return out


def _bump(conn, a, b, delta):
    from db import finance_engine as fe
    fe._bump_opinion(conn, a, b, delta)


# ---------------------------------------------------------------------------
# dissolve
# ---------------------------------------------------------------------------

def dissolve(conn, initiator, spouse, how, *, day=None, reason=None, settle_frac=None, state=None,
             settle_amount=None):
    """End the marriage of `initiator` and `spouse` (plan 5.1). `how` names the door (HOWS); `reason` is
    what FORMER_SPOUSE_OF records (default `how`; religion_mechanics.divorce passes its old words);
    `settle_frac` is the share of the initiator's own purse paid to the other (default
    religion_mechanics.DIVORCE_GOLD_FRAC; 0 for khul' and captivity). `state` is a finance state the
    caller holds (else loaded and saved here). `settle_amount`, when given, is the settlement in pence
    already fixed (marriage_player's escrowed divorce decree) and replaces the `settle_frac` reading of the
    purse. Doctrine is the CALLER's (religion_mechanics.divorce).
    -> {"ok", "reason", "leaver", "road", "money": {...}, "deed"}."""
    from db import religion_mechanics as rm
    if how not in HOWS:
        raise ValueError(f"unknown way to end a marriage: {how!r}")
    try:
        rm.ensure_schema(conn)                      # the dowry / matrilineal columns on an old world
    except Exception:
        pass
    if spouse not in rm.spouses_of(conn, initiator):
        return {"ok": False, "reason": "they are not wed"}
    d, day_ord = _day_of(conn, day)
    now_min = _now_min(conn, day_ord)
    pair = _pair(initiator, spouse)
    gender = {initiator: _gender(conn, initiator), spouse: _gender(conn, spouse)}

    # --- read everything the edges are about to take with them
    matrilineal = rm.marriage_is_matrilineal(conn, initiator, spouse)
    dowry, dow_from, dow_to = 0, "", ""
    try:
        for dw, df, dt in _rows(conn, "MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) "
                                      "RETURN coalesce(r.dowry, 0), coalesce(r.dowry_from, ''), "
                                      "coalesce(r.dowry_to, '') ORDER BY r.dowry DESC",
                                {"a": initiator, "b": spouse}):
            if int(dw) >= dowry:
                dowry, dow_from, dow_to = int(dw), str(df or ""), str(dt or "")
    except Exception:
        pass
    leaver = _leaver(conn, initiator, spouse, matrilineal) if how != "captivity" else None
    stayer = spouse if leaver == initiator else initiator
    head = ""
    try:
        from db import portions
        if leaver:
            head = portions.blood_house_head_of(conn, leaver)[0]
    except Exception:
        head = ""

    # --- the money, while they are face to face (before anyone moves)
    money = {"settlement": {"moved": 0, "mode": "none"}, "dowry": {"moved": 0, "mode": "none"}}
    if how not in ("khul", "captivity"):
        frac = rm.DIVORCE_GOLD_FRAC if settle_frac is None else float(settle_frac)
        gold = (rm._char(conn, initiator) or {}).get("gold", 0)
        settlement = max(0, int(gold * frac)) if settle_amount is None else max(0, int(settle_amount))
        if settlement:
            money["settlement"] = _pay(
                conn, kind="settlement", pair=pair, a=initiator, b=spouse, src=("char", initiator),
                dst=("char", spouse), amount=settlement, sender=initiator, recipient=spouse,
                day_ord=day_ord, what="A divorce settlement", seq=0)
    if dowry > 0 and how not in ("khul", "captivity"):
        # the dowry runs back from the house that RECEIVED it to the house that PAID it
        payer = next((c for c in (initiator, spouse)
                      if (gender[c] == "Male") == bool(matrilineal)), None)
        if payer is not None and gender[initiator] != gender[spouse]:
            receiver = spouse if payer == initiator else initiator
            if not _wife_at_fault(conn, payer, receiver):
                from db import alliances
                src = ("title", dow_to) if dow_to else ("char", receiver)
                dst = ("title", dow_from) if dow_from else ("char", payer)
                sender = (alliances.ruler_of(conn, dow_to) if dow_to else "") or receiver
                recipient = (alliances.ruler_of(conn, dow_from) if dow_from else "") or payer
                money["dowry"] = _pay(
                    conn, kind="dowry", pair=pair, a=receiver, b=payer, src=src, dst=dst,
                    amount=dowry, sender=sender, recipient=recipient, day_ord=day_ord,
                    what="A dowry returned on the ending of a marriage", seq=1)

    # --- the bond
    for a, b in ((initiator, spouse), (spouse, initiator)):
        conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) DELETE r",
                     {"a": a, "b": b})
        conn.execute("MATCH (a:Character {id: $a})-[r:IS_LOVER]->(b:Character {id: $b}) DELETE r",
                     {"a": a, "b": b})
        if not _one(conn, "MATCH (a:Character {id: $a})-[r:FORMER_SPOUSE_OF]->(b:Character {id: $b}) "
                          "RETURN r.since", {"a": a, "b": b}):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:FORMER_SPOUSE_OF {since: $d, reason: $r, matrilineal: $m}]->(b)",
                         {"a": a, "b": b, "d": d, "r": str(reason or how), "m": bool(matrilineal)})
    for c in (initiator, spouse):
        if not _one(conn, "MATCH (c:Character {id: $c})-[:MARRIED_TO]-(o:Character) RETURN o.id",
                    {"c": c}):
            r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": c})
            roles = list((r[0] if r else None) or [])
            if "Consort" in roles:
                conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                             {"c": c, "r": [x for x in roles if x != "Consort"]})

    # --- the alliance dies now
    _end_alliance(conn, initiator, spouse, day_ord, None if how == "captivity" else initiator)

    # --- the regard: the spouse of the one who ended it, and the house of the one sent home
    if how != "captivity":
        _bump(conn, spouse, initiator, rm.DIVORCE_OPINION_HIT)
        hit_parents = set()
        for parent in rm._parents_of(conn, spouse):
            prow = _one(conn, "MATCH (p:Character {id: $p}) RETURN coalesce(p.is_dead, false)", {"p": parent})
            if prow and not prow[0]:
                _bump(conn, parent, initiator, -15)
                hit_parents.add(parent)
        if leaver and leaver != initiator and head and head not in hit_parents and head != stayer:
            fault = _wife_at_fault(conn, leaver, stayer)
            _bump(conn, head, initiator, HEAD_HIT_FAULT if fault else HEAD_HIT_CLEAN)

    # --- the deed and the memories (a captor's cut is told by the dungeon's own deed)
    deed_id = None
    if how in KINDS:
        deed_id = _deed(conn, KINDS[how], initiator, spouse, day_ord,
                        _knowers(conn, initiator, spouse)
                        + ([head] if head and head not in (initiator, spouse) else []))
    word = HOW_WORDS[how]
    if how == "annulment":
        # bf1104c: the faith's own holy house, not 'the church' for every soul of every faith
        try:
            from db import religion as _rel, religion_mechanics as _rm
            _rid, _rn = _rel.religion_of(conn, initiator)
            word = "annulled by " + _rm.holy_house(_rid)
        except Exception:
            pass
    for me, other in ((initiator, spouse), (spouse, initiator)):
        who = _name(conn, other)
        if how == "captivity":
            text = f"My marriage to {who} was {word}."
        elif me == initiator:
            text = f"I put an end to my marriage with {who} ({word})."
        else:
            text = f"{who} put an end to our marriage ({word})."
        _remember(conn, me, other, text, now_min, f"mem_mend_{how}_{me}_{_pair(me, other)}_{day_ord}",
                  deed_id or "", initiator=initiator)

    # --- the move: the one who married in goes back to her own house
    road = "none"
    if leaver and how != "captivity":
        _leave_court_and_keep(conn, leaver, d)
        road = _send_home(conn, leaver, stayer, "divorced", day_ord, state)
    return {"ok": True, "reason": "", "leaver": leaver or "", "stayer": stayer if leaver else "",
            "road": road, "money": money, "deed": deed_id or "", "head": head,
            "dowry": {"amount": dowry, "from": dow_from, "to": dow_to}}


def dungeon_held(conn, cid):
    from db import dungeon
    return dungeon.edge_of(conn, cid) is not None


# ---------------------------------------------------------------------------
# put aside a concubine
# ---------------------------------------------------------------------------

def put_aside(conn, patron, concubine, *, day=None, state=None, by_request=False):
    """The patron lets a concubine go (plan 5.2): CONCUBINE_OF out, FORMER_CONCUBINE_OF in (so
    matchmaking.concubine_pass and offer_eligibility never re-take her), 'Concubine' stripped, a parting
    gift by the money law, the road home (a prisoner keeps her cell), the deed and a memory for each. Her
    children stay `concubine_born` with the father's house. `by_request`: she ASKED to go and he granted
    it - that is no jilting, so no `concubine_put_aside` deed (it would betray his Loyal and make her
    aggrieved) and no 'put me aside' memory; the money, the road and the bond's end are the same.
    -> {"ok", "reason", ...}."""
    from db import religion_mechanics as rm
    try:
        rm.ensure_schema(conn)
    except Exception:
        pass
    if not _one(conn, "MATCH (k:Character {id: $k})-[:CONCUBINE_OF]->(p:Character {id: $p}) RETURN k.id",
                {"k": concubine, "p": patron}):
        return {"ok": False, "reason": "she is not his concubine"}
    d, day_ord = _day_of(conn, day)
    now_min = _now_min(conn, day_ord)
    pair = _pair(patron, concubine)

    money = {"moved": 0, "mode": "none"}
    gift = max(0, int(((rm._char(conn, patron) or {}).get("gold", 0)) * PARTING_GIFT_FRAC))
    if gift:
        money = _pay(conn, kind="put_aside", pair=pair, a=concubine, b=patron, src=("char", patron),
                     dst=("char", concubine), amount=gift, sender=patron, recipient=concubine,
                     day_ord=day_ord, what="A parting gift", seq=0)

    conn.execute("MATCH (k:Character {id: $k})-[r:CONCUBINE_OF]->(p:Character {id: $p}) DELETE r",
                 {"k": concubine, "p": patron})
    if not was_put_aside_by(conn, concubine, patron):
        conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                     "CREATE (k)-[:FORMER_CONCUBINE_OF {since: $d}]->(p)",
                     {"k": concubine, "p": patron, "d": d})
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": concubine})
    roles = list((r[0] if r else None) or [])
    if "Concubine" in roles and not _one(conn, "MATCH (c:Character {id: $c})-[:CONCUBINE_OF]->(o:Character) "
                                               "RETURN o.id", {"c": concubine}):
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                     {"c": concubine, "r": [x for x in roles if x != "Concubine"]})

    head = ""
    try:
        from db import portions
        head = portions.blood_house_head_of(conn, concubine)[0]
    except Exception:
        head = ""
    # (a concubine is a lover: a put-aside one is no longer, as dissolve() clears the spouses' flag)
    for a, b in ((patron, concubine), (concubine, patron)):
        conn.execute("MATCH (a:Character {id: $a})-[r:IS_LOVER]->(b:Character {id: $b}) DELETE r",
                     {"a": a, "b": b})
    deed_id = None if by_request else _deed(conn, "concubine_put_aside", patron, concubine, day_ord,
                                            _knowers(conn, patron, concubine))
    word = HOW_WORDS["put_aside"]
    for me, other in (() if by_request else ((patron, concubine), (concubine, patron))):
        who = _name(conn, other)
        text = (f"I put {who} aside ({word})." if me == patron
                else f"{who} put me aside ({word}).")
        _remember(conn, me, other, text, now_min, f"mem_mend_put_aside_{me}_{pair}_{day_ord}", deed_id or "",
                  initiator=patron)

    _leave_court_and_keep(conn, concubine, d)
    road = _send_home(conn, concubine, patron, "put_aside", day_ord, state)
    return {"ok": True, "reason": "", "leaver": concubine, "road": road, "money": money,
            "deed": deed_id or "", "head": head}
