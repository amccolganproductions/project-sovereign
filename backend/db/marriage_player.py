"""marriage_player.py - THE PLAYER'S SIDE OF A MARRIAGE UNDER STRAIN (marriage under strain, P4).

Plan: ~/.claude/plans/marriage-under-strain.md sections 5.1, 5.5, 5.6 ("Against the player" / "By the
player") and 6-P6 (declare a faith, a realm's faith). The doors already exist and are USED here, never
re-implemented: marriage_end.dissolve / put_aside, religion_mechanics.divorce (the facade with doctrine),
marriage_strain (the weekly decision, the pending requests, the keyed khul' rule), religion_mechanics.
declare_faith / declare_realm_faith.

THREE HALVES
  BY THE PLAYER - statecraft offer kinds (db/offers.py STATECRAFT_KINDS; eligibility mirrors the doctrine
    exactly, the chips come out of GET /api/offers like every offer):
      end_marriage         his spouse, face to face or by letter. ONLY where his faith needs no cleric:
                           doctrine 'easy' (either sex) or 'male_repudiation' (a husband). The 'mutual_get'
                           faiths and the Catholic annulment keep the cleric's faith_petition, unchanged.
                           The get is always granted, repudiation and the easy declaration need no consent.
      put_aside_concubine  his concubine (he is her patron). marriage_end.put_aside.
      ask_khul             a WIFE under 'male_repudiation' asks her blood family head (the one
                           marriage_strain.permission_giver names). The head's answer is HIS, a keyed rule
                           (marriage_strain.khul_yes_p): nobody reads her words. Yes -> dissolve('khul'); no
                           -> a refusal record that holds a year (marriage_strain.REFUSAL_HOLD_DAYS). If she is
                           her own head (or nobody is left), there is none to ask: the chip, offered on her
                           HUSBAND, ends it directly.
    declare_faith / declare_realm_faith are SELF acts (no one to offer to): see declare_faith_check and
    player_api's /api/player/faith/declare.
  AS DECIDER - a pending request marriage_strain leaves for the player (a kinswoman's khul' needs his leave
    as her blood head; a concubine asks to be released). The ASKING SOUL brings it: in his keep she walks
    up (a `khul_permission` / `concubine_leave` PETITION, the established walk-up -> the Asks/Matters route,
    chips Grant it / Refuse it -> answer_request); away from his keep a LETTER rides (instrument
    `marriage_ask`, answered from the Matters docket, narration fixed). The request's store stays
    marriage_strain's (religion_state); the petition is only the bringer (one store, not two systems).
  AGAINST THE PLAYER - when his spouse (or patron) ends it, life_deeds.PARTNER_AWAY_KINDS withholds the
    deed from him at mint and sends the word (the one who ended it tells him to his face in his keep, else
    a letter). No toast, no notice, no memory written for him before he is told (marriage_end._remember).

NOTHING HERE WRITES A LINE A SOUL SPEAKS OR A DIRECTIVE A MODEL READS. The strings are the offers' refusal
reasons, the chips' result lines and the letters' fixed narration (UI). The walk-up directives are the
`why` of the two petition kinds in db/petitions.py (empty, PROMPT (Opus)).

POST-COMMIT ONLY (marriage_end's rule): never call from inside a transaction.
"""
import datetime

from db import diplomacy as dp

KHUL_ASK = "khul_ask"            # the player (a wife) -> her blood head, by letter
KHUL_REPLY = "khul_reply"        # the head's answer back to her
MARRIAGE_ASK = "marriage_ask"    # an NPC -> the player (a khul' leave / a release), by letter
PETITION_OF = {"khul": "khul_permission", "release": "concubine_leave"}


# ---------------------------------------------------------------------------
# small plumbing
# ---------------------------------------------------------------------------

def _ms():
    from db import marriage_strain
    return marriage_strain


def _label(conn, pid, cid):
    return dp.label_of(conn, pid, cid)


def _day_ord(conn, day=None):
    if day is None:
        return dp._today(conn)
    if isinstance(day, datetime.datetime):
        return day.date().toordinal()
    if isinstance(day, datetime.date):
        return day.toordinal()
    return int(day)


def _regent_guard(conn, pid):
    """A lord under regency (a minor) puts no bond to an end."""
    try:
        from db import regency
        if regency.under_regency(conn, pid):
            return "you are under regency; your regent holds your seal"
    except Exception as exc:
        print(f"[marriage_player] regency unread: {exc}")
    return None


def _doctrine(conn, cid):
    from db import religion, religion_catalog as catalog
    rid, _name = religion.religion_of(conn, cid)
    return catalog.doctrine(rid or "rel_catholic", "divorce", "none")


# ---------------------------------------------------------------------------
# end_marriage: his spouse, where his faith needs no cleric
# ---------------------------------------------------------------------------

def end_marriage_check(conn, pid, target):
    """(why_not | None, detail) - may the player end his marriage to `target` himself, no cleric? Mirrors
    religion_mechanics.petition_why_not('divorce') and the doctrine table of marriage_strain.door, minus the
    clergy: 'easy' either sex, 'male_repudiation' a husband (5 piety); the get and the annulment stay the
    cleric's."""
    from db import religion_mechanics as rm
    ms = _ms()
    why = _regent_guard(conn, pid)
    if why:
        return why, {}
    if target not in rm.spouses_of(conn, pid):
        return "they are not wed to you", {}
    if decree_between(conn, pid, target):
        return DECREE_HELD, {"decree_pending": True}
    kind = _doctrine(conn, pid)
    from db import religion as _rel
    _rid, _rn = _rel.religion_of(conn, pid)
    if kind == "easy":
        how, cost = "divorce", ms.GET_PIETY["easy"]
    elif kind == "male_repudiation":
        if ms._gender(conn, pid) != "Male":
            return "the word of repudiation is not hers to speak; a wife seeks khul'", {}
        how, cost = "repudiation", ms.GET_PIETY["male_repudiation"]
    elif kind == "mutual_get":
        return f"the get is given before a cleric of your faith: petition the {rm.clergy_word(_rid)}", {}
    elif kind == "clergy_annulment":
        return f"only {rm.holy_house(_rid).replace('church', 'Church')} may unmake this: petition it", {}
    else:
        return "your faith holds marriage indissoluble", {}
    if ms._traits_piety(conn, pid)[1] < cost:
        return f"your standing with {rm.holy_house(_rid)} is too thin", {}
    return None, {"how": how, "piety": cost, "spouse": target, "kind": kind}


def end_marriage(conn, pid, target, day=None, channel="parley"):
    """SAY IT: the decree is STAGED, not executed (bf1103b-D, user 2026-11-03: the divorce was too easy and
    had no fanfare). The faith's door is checked as always, the piety the word costs is paid ONCE, and the
    settlement (the money law's share of his purse) is computed and ESCROWED now, so emptying his purse
    during the fuse changes nothing. The marriage STANDS for every reader until the herald has cried it
    (decree_pass, CRY_FUSE_MIN game minutes on): only then marriage_end.dissolve runs. She cannot refuse
    (her faith's door needs no consent); face to face she is given the floor to react in her own voice
    (the one-shot cue main.py reads through pop_decree_cue). -> an offers result dict, status 'staged'."""
    why, det = end_marriage_check(conn, pid, target)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    from db import deeds, purse, religion, religion_mechanics as rm
    d = _day_ord(conn, day)
    if det["piety"]:
        religion.grant_piety(conn, pid, -det["piety"], "marriage_end_" + det["how"])
    frac = 0.10 if det.get("kind") == "easy" else rm.DIVORCE_GOLD_FRAC
    gold = (rm._char(conn, pid) or {}).get("gold", 0)
    settlement = max(0, int(gold * frac))
    now = max(int(deeds._now(conn) or 0), 0)
    key = f"decree|{pid}|{target}|{now}"
    taken = 0
    if settlement:
        taken = int(purse.transfer(conn, ("char", pid), None, settlement,
                                   "A divorce settlement, held for the cry",
                                   partial=True, key=key + "|hold", day_ord=d) or 0)
    face = str(channel or "parley").strip().lower() in ("parley", "talk", "present")
    rec = {"initiator": pid, "spouse": target, "how": det["how"], "reason": det.get("kind") or det["how"],
           "settlement": taken, "escrow_key": key, "staged_at": now, "cry_at": now + CRY_FUSE_MIN,
           "cue": bool(face), "status": "pending"}
    _put_decree(conn, rec)
    nm = _label(conn, pid, target)
    word = "repudiation" if det["how"] == "repudiation" else "divorce"
    line = f"You speak the word of {word} to {nm}. It is decided; it stands once the herald has cried it."
    return {"ok": True, "status": "staged", "how": det["how"], "cry_at": rec["cry_at"], "lines": [line]}


# ---------------------------------------------------------------------------
# the decree store, the cry, the cue
# ---------------------------------------------------------------------------

DECREE_KEY = "divorce_decrees"       # religion_state[DECREE_KEY] = {"<initiator>|<spouse>": record}
DECREE_HELD = "the herald has it"
CRY_FUSE_MIN = 180                   # game minutes between the word and the cry
CUE_WINDOW_MIN = 60                  # her reaction cue goes stale this long after the word
DECREE_KEEP_DAYS = 30


def _decree_id(a, b):
    return f"{a}|{b}"


def decrees(conn):
    """{id: record}: every decree on file (pending ones decide; settled ones are kept a month)."""
    from db import religion_mechanics as rm
    return dict(rm._religion_state(conn).get(DECREE_KEY) or {})


def _put_decree(conn, rec):
    from db import religion_mechanics as rm
    st = rm._religion_state(conn)
    book = dict(st.get(DECREE_KEY) or {})
    cut = int(rec.get("staged_at") or 0) - DECREE_KEEP_DAYS * 1440
    for k in [k for k, r in book.items() if r.get("status") != "pending" and int(r.get("staged_at") or 0) < cut]:
        book.pop(k, None)
    book[_decree_id(rec["initiator"], rec["spouse"])] = rec
    st[DECREE_KEY] = book
    rm._save_religion_state(conn, st)


def decree_between(conn, a, b):
    """The PENDING decree between two souls, either way round, else None."""
    book = decrees(conn)
    for k in (_decree_id(a, b), _decree_id(b, a)):
        rec = book.get(k)
        if rec and rec.get("status") == "pending":
            return rec
    return None


def pending_decrees(conn):
    return [r for _k, r in sorted(decrees(conn).items()) if r.get("status") == "pending"]


def _alive(conn, cid):
    r = _ms()._one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(r) and not r[0]


def cancel_decree(conn, rec, why, now_min=None):
    """The decree falls (a spouse died, or the marriage was ended another way): the escrow goes back to the
    initiator - to his purse, or his estate if he is dead - and the record is closed."""
    from db import marriage_end
    amount = int(rec.get("settlement") or 0)
    now = int(now_min or 0) or int(rec.get("cry_at") or 0)
    if amount > 0:
        marriage_end._land(conn, ("char", rec["initiator"]), amount,
                           str(rec.get("escrow_key") or "decree") + "|home", now // 1440,
                           "A divorce settlement (refund)", "")
    _put_decree(conn, dict(rec, settlement=0, void_why=why, status="void"))


def decree_pass(conn, now_min=None):
    """Run every decree whose fuse is out (each minute pulse, and the daily pass for a time skip). A spouse
    dead, or the bond already gone, voids it with a refund; otherwise the marriage is dissolved on the
    ESCROWED settlement and the herald (or a stand-in) cries it. -> number cried."""
    from db import deeds
    now = int(now_min if now_min is not None else deeds._now(conn))
    cried = 0
    for rec in pending_decrees(conn):
        if now < int(rec.get("cry_at") or 0):
            if not (_alive(conn, rec["initiator"]) and _alive(conn, rec["spouse"])):
                cancel_decree(conn, rec, "death", now)       # a death in the fuse: the escrow is not left held
            continue
        try:
            cried += 1 if _cry_decree(conn, rec, now) else 0
        except Exception as exc:
            print(f"[marriage_player] decree {rec.get('initiator')}|{rec.get('spouse')} not cried: {exc}")
    return cried


def _cry_decree(conn, rec, now):
    from db import herald, marriage_end, purse, religion_mechanics as rm
    ini, sp = rec["initiator"], rec["spouse"]
    if not _alive(conn, ini) or not _alive(conn, sp):
        cancel_decree(conn, rec, "death", now)             # death is handled as a death: they were still wed
        return False
    if sp not in rm.spouses_of(conn, ini):
        cancel_decree(conn, rec, "ended", now)             # another door already ended it
        return False
    amount = int(rec.get("settlement") or 0)
    day = max(1, int(now) // 1440)
    key = str(rec.get("escrow_key") or "decree")
    if amount > 0:                                         # the held coin comes home, then the money law pays it
        purse.transfer(conn, None, ("char", ini), amount, "A divorce settlement (the cry)",
                       key=key + "|cry", day_ord=day)
    res = marriage_end.dissolve(conn, ini, sp, rec["how"], day=datetime.date.fromordinal(day),
                                reason=rec.get("reason") or rec["how"], settle_amount=amount)
    if not res.get("ok"):
        if amount > 0:                                     # could not cut the bond: keep the coin held
            purse.transfer(conn, ("char", ini), None, amount, "A divorce settlement, held for the cry",
                           partial=True, key=key + "|rehold", day_ord=day)
        print(f"[marriage_player] decree dissolve refused: {res.get('reason')}")
        return False
    _put_decree(conn, dict(rec, status="cried", cue=False))
    if res.get("deed"):
        try:
            herald.cry_decree(conn, ini, res["deed"], now)
        except Exception as exc:
            print(f"[marriage_player] decree cry failed (the marriage is ended all the same): {exc}")
    return True


def when_words(cry_at, now):
    """The cry's time in plain words for her, from the minute it is due and the minute it is now."""
    cry_at, now = int(cry_at), int(now)
    if cry_at - now <= 360:
        return "in a few hours"
    hour = (cry_at % 1440) // 60
    same_day = cry_at // 1440 == now // 1440
    part = "morning" if hour < 12 else ("afternoon" if hour < 17 else "evening")
    return ("this " + part) if same_day else ("tomorrow " + part)


def pop_decree_cue(conn, spouse, now_min=None):
    """ONE-SHOT: the cue for HER next turn (main.py's dialogue prompt). Returns {initiator, how, when} for a
    pending decree against `spouse` whose cue is unspent and fresh, and spends it; else None."""
    from db import deeds
    now = int(now_min if now_min is not None else deeds._now(conn))
    for rec in pending_decrees(conn):
        if rec.get("spouse") != spouse or not rec.get("cue"):
            continue
        if now - int(rec.get("staged_at") or 0) > CUE_WINDOW_MIN:
            continue
        _put_decree(conn, dict(rec, cue=False))
        return {"initiator": rec["initiator"], "how": rec.get("how") or "",
                "when": when_words(rec.get("cry_at") or now, now)}
    return None


# ---------------------------------------------------------------------------
# put_aside_concubine
# ---------------------------------------------------------------------------

def put_aside_check(conn, pid, target):
    ms = _ms()
    why = _regent_guard(conn, pid)
    if why:
        return why, {}
    if not ms._bond_alive(conn, pid, target, "patron_puts"):
        return "she is not your concubine", {}
    return None, {"concubine": target}


def put_aside(conn, pid, target, day=None):
    why, _det = put_aside_check(conn, pid, target)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    from db import marriage_end
    d = _day_ord(conn, day)
    res = marriage_end.put_aside(conn, pid, target, day=datetime.date.fromordinal(d))
    if not res.get("ok"):
        return {"ok": False, "reason": res.get("reason") or "it could not be done", "lines": []}
    return {"ok": True, "status": "done", "lines": [f"You put {_label(conn, pid, target)} aside."]}


# ---------------------------------------------------------------------------
# ask_khul: a wife player asks her blood family head
# ---------------------------------------------------------------------------

def _hold_on_file(conn, wife, husband, day_ord):
    """Day on which a refusal on file lets her ask again, else 0."""
    ms = _ms()
    rec = ms.requests(conn).get(ms._req_id("khul", wife, husband))
    if rec and rec.get("status") == "refused":
        until = int(rec.get("day", 0)) + ms.REFUSAL_HOLD_DAYS
        if int(day_ord) < until:
            return until
    return 0


def ask_khul_check(conn, pid, target, day=None):
    """(why_not | None, detail). The chip is offered on the ONE whose leave she needs
    (marriage_strain.permission_giver: her head, his regent, the nearest free adult kin) - or on her
    HUSBAND when there is none to ask (she is her own head, or nobody is left): then it ends it directly.
    detail: {husband, giver, role, direct}."""
    from db import religion_mechanics as rm
    ms = _ms()
    why = _regent_guard(conn, pid)
    if why:
        return why, {}
    if ms._gender(conn, pid) != "Female":
        return "only a wife may seek khul'", {}
    if _doctrine(conn, pid) != "male_repudiation":
        return "khul' is the wife's door in the faiths of repudiation", {}
    husbands = rm.spouses_of(conn, pid)
    if not husbands:
        return "you have no husband", {}
    d = _day_ord(conn, day)
    why = "they are not the one whose leave you need"
    for h in husbands:
        giver, role = ms.permission_giver(conn, pid, h)
        direct = role in ("self", "alone")
        if (direct and target == h) or (not direct and target == giver):
            until = _hold_on_file(conn, pid, h, d)
            if until:
                return "your house refused you; you may ask again after " + \
                       datetime.date.fromordinal(until).strftime("%d %B %Y").lstrip("0"), {}
            return None, {"husband": h, "giver": giver if not direct else "", "role": role,
                          "direct": direct}
    return why, {}


def ask_khul(conn, pid, target, channel="parley", day=None):
    """Face to face the head answers at once (his keyed rule); by letter the ask rides and the answer
    rides back (KHUL_ASK / KHUL_REPLY). Direct (no one to ask): the khul' is hers."""
    why, det = ask_khul_check(conn, pid, target, day)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    ms = _ms()
    from db import marriage_end
    d = _day_ord(conn, day)
    husband, giver = det["husband"], det["giver"]
    nm_h = _label(conn, pid, husband)
    if det["direct"]:
        res = marriage_end.dissolve(conn, pid, husband, "khul", day=datetime.date.fromordinal(d),
                                    reason="khul")
        if not res.get("ok"):
            return {"ok": False, "reason": res.get("reason") or "it could not be done", "lines": []}
        return {"ok": True, "status": "done", "how": "khul",
                "lines": [f"You are quit of {nm_h} by khul'."]}
    if str(channel or "parley").strip().lower() in ("letter",):
        payload = {"wife": pid, "husband": husband, "giver": giver}
        sent = dp.send(conn, KHUL_ASK, pid, giver, payload, d)
        dp.after_commit(conn, sent.get("letters") or [])
        n = max(0, int(sent["arrive_day"]) - d)
        return {"ok": True, "status": "sent", "sent": True, "inst_id": sent["id"],
                "arrive_day": int(sent["arrive_day"]),
                "lines": [f"Your ask is sealed and the courier rides; it should reach "
                          f"{_label(conn, pid, giver)} in {n} day{'s' if n != 1 else ''}."]}
    got = ms._ask(conn, "khul", pid, husband, giver, ms.khul_yes_p(conn, giver, pid, husband), d, d // 7)
    return _khul_result(conn, pid, giver, husband, got)


def _khul_result(conn, pid, giver, husband, got):
    res = got.get("result")
    gname = _label(conn, pid, giver)
    if res == "ended":
        return {"ok": True, "status": "done", "how": "khul", "outcome": "granted",
                "lines": [f"{gname} gives leave. You are quit of {_label(conn, pid, husband)} by khul'."]}
    if res == "refused":
        return {"ok": True, "status": "refused", "outcome": "refused",
                "lines": [f"{gname} will not give leave. You may ask again in a year."]}
    return {"ok": False, "reason": "it could not be done", "lines": []}


# ---------------------------------------------------------------------------
# declare_faith / declare_realm_faith: SELF acts (no one to offer to)
# ---------------------------------------------------------------------------

def declare_faith_check(conn, pid):
    """(why_not | None, detail) - he professes openly the faith he keeps in secret. Said aloud, to those
    present: a self act (player_api's /api/player/faith/declare), not an offer to one soul. Once declared the
    secret is gone, so the chip is not offered again; the way back is the rite of reception
    (petition 'convert') with clergy near."""
    from db import religion, religion_catalog as catalog
    secret = religion.secret_religion_of(conn, pid)
    if not secret:
        return "you keep no faith in secret", {}
    rid = catalog.resolve_id(secret)
    return None, {"faith": rid, "faith_name": (catalog.CATALOG.get(rid) or {}).get("name", rid)}


def declare_realm_faith_check(conn, pid):
    """(why_not | None, detail) - a ruler who publicly follows a faith other than his realm's state faith
    makes it the realm's. detail: {faith, faith_name, titles: [titles not yet of it]}."""
    from db import religion, religion_catalog as catalog
    rid, _n = religion.religion_of(conn, pid)
    if not rid:
        return "you profess no faith", {}
    rid = catalog.resolve_id(rid)
    held = [r[0] for r in _ms()._rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id",
        {"c": pid})]
    if not held:
        return "you hold no realm", {}
    differ = [t for t in held if religion.state_religion_of_title(conn, t) != rid]
    if not differ:
        return "your realm already keeps your faith", {}
    return None, {"faith": rid, "faith_name": (catalog.CATALOG.get(rid) or {}).get("name", rid),
                  "titles": differ}


def declare_faith(conn, pid, day=None):
    why, det = declare_faith_check(conn, pid)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    from db import religion_mechanics as rm
    got = rm.declare_faith(conn, pid, day=(datetime.date.fromordinal(_day_ord(conn, day))
                                           if day is not None else None))
    if not got.get("ok"):
        return {"ok": False, "reason": got.get("reason") or "it could not be done", "lines": []}
    got = dict(got)
    got["lines"] = [f"You profess {det['faith_name']} openly."]
    return got


def declare_realm_faith(conn, pid):
    why, det = declare_realm_faith_check(conn, pid)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    from db import religion_mechanics as rm
    got = rm.declare_realm_faith(conn, pid)
    if not got.get("ok"):
        return {"ok": False, "reason": got.get("reason") or "it could not be done", "lines": []}
    if not got.get("titles"):
        return {"ok": False, "reason": "your realm already keeps your faith", "lines": []}
    got = dict(got)
    got["lines"] = [f"{det['faith_name']} is now the faith of your realm."]
    return got


def self_acts(conn, pid):
    """What the faith card offers the player as a SELF act now: {act: {"ok", "reason", ...detail}}."""
    out = {}
    from db import conversion, faith_spread
    for name, fn in (("declare_faith", declare_faith_check), ("declare_realm_faith", declare_realm_faith_check),
                     # CONVERSION V3 / C7: offered when the folk majority of his counties keeps another faith
                     ("take_people_faith", conversion.take_people_faith_check),
                     # CONVERSION V4b / O3: offered when a county he holds keeps unbelief and has a church to seize
                     ("seize_church", faith_spread.seize_check)):
        why, det = fn(conn, pid)
        out[name] = dict(det, ok=why is None, reason=why or "")
    return out


# ---------------------------------------------------------------------------
# the player as DECIDER: the asking soul brings the request
# ---------------------------------------------------------------------------

def bring(conn, rec, day_ord):
    """marriage_strain._ask left `rec` pending on the player. The asking soul brings it: in his keep she
    walks up (a petition - the established walk-up, the Asks -> Matters route); anywhere else, or when no
    petition could mint (the cap, her rest), a LETTER rides. -> 'petition' | 'letter' | ''."""
    from db import petitions, post_engine
    ms = _ms()
    pid = ms._player(conn)
    asker = rec["asker"]
    rid = ms._req_id(rec["kind"], asker, rec["other"])
    if not pid or not ms._alive(conn, asker):
        return ""
    via = ""
    try:
        fort = petitions._household_fort(conn, pid)
        if fort and post_engine.place_of_char(conn, asker) == fort:
            husband = rec["other"] if rec["kind"] == "khul" else ""
            made = petitions.open_petition(
                conn, PETITION_OF[rec["kind"]], asker, int(day_ord), pid=pid,
                matter=_label(conn, pid, husband) if husband else "",
                target_cid=husband, target_name=_label(conn, pid, husband) if husband else "",
                extra={"req_id": rid})
            if made:
                via = "petition"
    except Exception as exc:
        print(f"[marriage_player] petition not minted for {rid}: {exc}")
    if not via:
        payload = {"req_id": rid, "kind": rec["kind"], "asker": asker, "other": rec["other"]}
        sent = dp.send(conn, MARRIAGE_ASK, asker, pid, payload, int(day_ord))
        dp.after_commit(conn, sent.get("letters") or [])
        via = "letter"
    ms._put_request(conn, dict(rec, via=via), day_ord)
    return via


def request_pending(conn, req_id):
    rec = _ms().requests(conn).get(req_id)
    return rec if rec and rec.get("status") == "pending" else None


def petition_valid(conn, p):
    """petitions.still_valid for the two marriage kinds: the request still pends and its bond still stands."""
    ms = _ms()
    rec = request_pending(conn, p.get("req_id", ""))
    if not rec:
        return False, "That is settled already."
    bond_ok = (ms._bond_alive(conn, rec["asker"], rec["other"], "marriage") if rec["kind"] == "khul"
               else ms._bond_alive(conn, rec["other"], rec["asker"], "patron_puts"))
    if not bond_ok:
        return False, "That is settled already."
    return True, ""


def petition_lapsed(conn, p):
    """The lord let it lapse unanswered: the request is withdrawn (no refusal on file), she may ask again."""
    rec = _ms().requests(conn).get(p.get("req_id", ""))
    if rec and rec.get("status") == "pending":
        _ms()._drop_request(conn, rec["kind"], rec["asker"], rec["other"])


def settle_petition(conn, p, yes, day_ord):
    """The lord's grant / refuse on the walk-up's petition -> marriage_strain.answer_request."""
    ms = _ms()
    rec = request_pending(conn, p.get("req_id", ""))
    if not rec:
        return {"result": "none", "line": ""}
    pid = ms._player(conn)
    got = ms.answer_request(conn, p["req_id"], yes, day_ord)
    got["line"] = answer_line(conn, pid, rec, yes, got)
    return got


def answer_line(conn, pid, rec, yes, got):
    """The fixed narration of what the lord's word did."""
    who = _label(conn, pid, rec["asker"])
    if rec["kind"] == "khul":
        if yes and got.get("result") == "ended":
            return f"You gave your leave. {who} is quit of {_label(conn, pid, rec['other'])} by khul'."
        return f"You refused your leave; {who} remains wed."
    if yes and got.get("result") == "ended":
        return f"You released {who} from your keeping."
    return f"You kept {who} in your keeping."


# --- the letter that carries the ask to the player

def _ask_answers(inst):
    if (inst.get("payload") or {}).get("kind") == "khul":
        return [{"id": "grant", "label": "Give your leave"}, {"id": "refuse", "label": "Refuse it"}]
    return [{"id": "grant", "label": "Let her go"}, {"id": "refuse", "label": "Keep her"}]


def _narrate_ask(conn, inst):
    p = inst.get("payload") or {}
    pid = dp.player_id(conn)
    who = _label(conn, pid, p.get("asker"))
    if p.get("kind") == "khul":
        return (f"{who} writes to you, the head of her house: she asks your leave to be quit of "
                f"{_label(conn, pid, p.get('other'))}.")
    return f"{who} writes that she would leave your keeping, and asks to be released."


def _arrive_ask(conn, inst, day):
    """A request answered or withdrawn while the letter rode is moot: no pending, no letter."""
    if not request_pending(conn, (inst.get("payload") or {}).get("req_id", "")):
        inst["state"] = "void"
    return []


def _answer_ask(conn, inst, choice, day):
    ms = _ms()
    p = inst.get("payload") or {}
    rec = request_pending(conn, p.get("req_id", ""))
    if not rec:
        return [{"line": "It is settled already."}]
    yes = choice == "grant"
    got = ms.answer_request(conn, p["req_id"], yes, int(day))
    return [{"line": answer_line(conn, ms._player(conn), rec, yes, got)}]


# --- the letter that carries the player-wife's ask to her head, and his answer back

def _narrate_khul_ask(conn, inst):
    p = inst.get("payload") or {}
    pid = dp.player_id(conn)
    return (f"{_label(conn, pid, p.get('wife'))} asks {_label(conn, pid, p.get('giver'))}'s leave to be quit "
            f"of {_label(conn, pid, p.get('husband'))} by khul'.")


def _narrate_khul_reply(conn, inst):
    p = inst.get("payload") or {}
    pid = dp.player_id(conn)
    who = _label(conn, pid, inst.get("from_cid"))
    out = p.get("outcome")
    if out == "ended":
        return (f"{who} gives leave. Your marriage to {_label(conn, pid, p.get('husband'))} is ended by "
                f"khul'.")
    if out == "void":
        return f"Your ask reached {who} too late."
    return f"{who} will not give leave. You may ask again in a year."


def _arrive_khul_ask(conn, inst, day):
    """The head reads it: his keyed rule answers (marriage_strain._ask), the khul' is carried out through
    the door on yes, a refusal is filed on no - and the answer rides back."""
    ms = _ms()
    p = inst.get("payload") or {}
    wife, husband, giver = p.get("wife", ""), p.get("husband", ""), p.get("giver", "")
    spawn = lambda out: [{"spawn": {"kind": KHUL_REPLY, "from_cid": giver, "to_cid": wife,
                                    "payload": {"outcome": out, "husband": husband},
                                    "reply_of": inst["id"]}}]
    if not (ms._alive(conn, wife) and ms._alive(conn, giver) and ms._bond_alive(conn, wife, husband, "marriage")):
        inst["state"] = "void"
        p["outcome"] = "void"
        return spawn("void")
    got = ms._ask(conn, "khul", wife, husband, giver, ms.khul_yes_p(conn, giver, wife, husband),
                  int(day), int(day) // 7)
    out = "ended" if got.get("result") == "ended" else "refused"
    p["outcome"] = out
    return spawn(out)


def register_kinds():
    dp.register_kind(KHUL_ASK, arrive=_arrive_khul_ask, narrate=_narrate_khul_ask)
    dp.register_kind(KHUL_REPLY, narrate=_narrate_khul_reply)
    dp.register_kind(MARRIAGE_ASK, arrive=_arrive_ask, answers=_ask_answers, on_answer=_answer_ask,
                     narrate=_narrate_ask)


register_kinds()
