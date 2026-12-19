"""CASES C6c part 2: a SUMMONS for a soul beyond the lord's reach, and the three wrongs of power.

A soul the lord cannot have seized from where he stands (dungeon.can_arrest says "beyond your
reach") is summoned: a sealed letter from the lord (instrument_cover.mint_sealed, the clerk's fixed
DYN_SUMMONS_FORM) and a record in finance_state["summons"]:
    {id, cid, case_id, letter_id, sent_day, due_day, state, arrived_day?, home?}
state: sent -> came | defied (refused, or the due day passed uncollected) | undelivered (the letter
came back or was lost) | closed (he died or was taken) ; came -> home.
Daily (daily_step, called by finance_sweep.daily): once the letter is collected the soul writes
DYN_SUMMONED_MEMORY and DECIDES by a keyed die (REFUSE_*): a doer of the case's deed who is Bold or
Deceitful and thinks ill of the lord refuses at 0.7; anyone else only at 0.1. He COMES (placed at
the lord's keep as the moot places outsiders, three days, then sent home unless held) or REFUSES;
a refusal, or an uncollected summons on its due day, is the deed `defied_summons`.

Also here: `mint_wrong`, the one door for `unjust_arrest` (dungeon.arrest), `unlawful_search`
(search.lord_search, officer_missions._resolve_search), and `search_lawful`, the rule for a search.
Fail-soft throughout: a wrong that cannot be recorded never breaks the act itself."""
import zlib

DAYS = 5
STAY_DAYS = 3
REFUSE_GUILTY = 0.7           # a guilty, bold or deceitful soul who thinks ill of the lord
REFUSE_OTHER = 0.1            # fear of the law
REFUSE_OPINION = 20           # "thinks ill": his opinion of the lord is below this
SEARCH_OPINION, SEARCH_TRUST = -8, -6          # the owner of an unlawfully searched chamber
SEARCH_KIN_OPINION, SEARCH_KIN_TRUST = -4, -2  # and his close kin (up to SEARCH_KIN_MAX)
SEARCH_KIN_MAX = 8
_GOT = ("collected", "read", "replied", "ignored", "delivered_hand")   # a letter left unopened in a room is not received
_GONE = ("purloined", "lost")
_DONE = ("refused", "defied", "home", "closed", "undelivered")
_NO_ROLE = ("victim", "beneficiary", "subject", "child")


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _d():
    from db import dungeon
    return dungeon


def _fe():
    from db import finance_engine
    return finance_engine


def _name(conn, cid):
    return _d()._name(conn, cid) or "someone"


# ------------------------------------------------------------------ the wrongs of power

def _present(conn, room, locations=None):
    if not room:
        return []
    try:
        locations = _d()._live_locations() if locations is None else locations
        if isinstance(locations, dict) and locations:
            return sorted(c for c, r in locations.items() if r == room)
        return [r[0] for r in _d()._rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $l}) "
                  "WHERE NOT coalesce(c.is_dead, false) RETURN c.id ORDER BY c.id", {"l": room})]
    except Exception:
        return []


def mint_wrong(conn, kind, actor, victim, ref_id="", room="", minute=None, locations=None):
    """Record `unjust_arrest` / `unlawful_search` once per (actor, victim, ref, day): known at once to
    the actor (did), the victim (told) and the souls present in `room` (saw). -> (deed_id, fresh)."""
    from db import deeds
    d = _d()
    minute = int(minute if minute is not None else d._now_min(conn))
    day = minute // 1440
    # one unlawful_search per (lord, owner, room, day) whatever the case id; the case stays in ref_id
    key = room if kind == "unlawful_search" else ref_id
    did = f"deed_{kind}_{deeds.h(f'{kind}|{actor}|{victim}|{key}|{day}')}"
    fresh = not deeds.get(conn, did)
    present = [c for c in _present(conn, room, locations) if c not in (actor, victim)]
    got = deeds.record(conn, kind, actor, victim_id=victim, minute=minute, ref_id=ref_id or "",
                       crime_key="", deed_id=did, place_id=room or "", witnesses=present)
    did = got or did
    if fresh and victim:
        deeds.learn(conn, victim, did, "told", minute)
    return did, fresh


def on_unjust_arrest(conn, captor, target, deed_id="", minute=None, locations=None, room=""):
    """dungeon.arrest, when the arrest is not lawful. The ARREST_TYRANNY regard already applied: the
    deed's own reaction is neutral, so nothing is moved twice. -> the deed id."""
    d = _d()
    # the witnesses are the souls where the TARGET stood (dungeon.arrest reads it before the capture moves him)
    room = room or (locations or {}).get(target) or d._loc_of(conn, target) or ""
    return mint_wrong(conn, "unjust_arrest", captor, target, deed_id, room, minute, locations)[0]


def _known_ids(conn, lord, case_id=""):
    """The cases the lord KNOWS (cases_api.known_cases), the named one first, then newest first."""
    import cases_api
    known = sorted({c["case_id"] for c in cases_api.known_cases(conn, lord)},
                   key=lambda i: (len(i), i), reverse=True)[:60]
    return ([case_id] if case_id in known else []) + [i for i in known if i != case_id]


def _suspect_of(conn, lord, owners, case_id):
    """Is an owner a suspect on a case the lord holds? FR11a N12: exactly the case file's suspects
    (cases_api.case_file: delivered findings only, never the internal unmask), so a search's lawfulness
    never names a culprit the file does not."""
    import cases_api
    ids = _known_ids(conn, lord, case_id)
    for cid_ in ids:
        sus = (cases_api.case_file(conn, lord, cid_) or {}).get("suspects") or []
        if any(s["cid"] in owners for s in sus):
            return True
    return False


def search_lawful(conn, lord, owners, case_id="", tied=False):
    """A search is lawful when something tied to the case was found, or an owner is the accused of an
    open case, or a suspect in a case the lord holds. Fail-soft: a read that fails is lawful."""
    try:
        if tied or not owners:
            return True
        import cases_api
        owners = list(owners)
        known = _known_ids(conn, lord)
        if known:
            # FR13 N6: an unfaced by-face case's accused_id is the true actor - it makes no search lawful
            from db import justice_engine as je
            for (kid,) in d_rows(conn, owners, cases_api.KNOWN_STATES, known):
                if je.accused_shown(je.case_of(conn, kid)):
                    return True
        return _suspect_of(conn, lord, set(owners), case_id)
    except Exception as exc:
        print(f"[summons] search lawfulness unread ({exc}): taken as lawful")
        return True


def d_rows(conn, owners, states, ids):
    return _d()._rows(conn, "MATCH (k:CaseNode) WHERE k.accused_id IN $o AND k.state IN $s "
                            "AND k.id IN $i RETURN k.id ORDER BY k.id",
                      {"o": owners, "s": list(states), "i": list(ids)})


_COUNCILLOR_ROLES = frozenset({"steward", "marshal", "chancellor", "spymaster", "chaplain", "court chaplain", "castle chaplain", "constable", "justiciar", "justice", "seneschal", "chamberlain"})
_SERVANT_ROLES = frozenset({"page", "handmaid", "servant", "hall servant", "chambermaid", "maid", "nursemaid", "wet-nurse", "laundress", "cook", "under-cook", "kitchen boy", "butler", "pantler", "baker", "brewer", "groom", "stablemaster", "kennelman", "porter", "courier", "scullion", "valet", "footman"})


def _primary_owner(conn, owners, minute=None):
    """Rank co-owners deterministically: adult (>=16) > minor, noble/councillor >
    commoner > servant/page, oldest first, cid tie-break."""
    owners = sorted({str(o) for o in (owners or ()) if o})
    if len(owners) <= 1: return owners[0] if owners else ""
    import datetime
    today = datetime.date.fromordinal(max(1, int(minute) // 1440 if minute is not None else _d().today_ord(conn)))
    info = {}
    try:
        for cid, dob, is_noble, roles, council_of, serves_cid in _d()._rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob, coalesce(c.is_noble, false), coalesce(c.roles, []), coalesce(c.council_of, ''), coalesce(c.serves_cid, '') ORDER BY c.id", {"ids": owners}):
            age = dob_ord = None
            if dob is not None:
                dob_d = dob.date() if hasattr(dob, "date") else dob
                try:
                    age = today.year - dob_d.year - ((today.month, today.day) < (dob_d.month, dob_d.day))
                    dob_ord = dob_d.toordinal()
                except Exception: age = dob_ord = None
            rlow = {str(r).strip().lower() for r in (roles or ()) if r}
            is_high = bool(is_noble) or bool(str(council_of or "").strip()) or bool(rlow & _COUNCILLOR_ROLES)
            is_serv = (not is_high) and (bool(str(serves_cid or "").strip()) or bool(rlow & _SERVANT_ROLES))
            info[str(cid)] = (age, dob_ord, 0 if is_high else (2 if is_serv else 1))
    except Exception as exc:
        print(f"[summons] primary owner lookup skipped: {exc}")
        return owners[0]
    return min(owners, key=lambda c: (1 if (info.get(c, (None, None, 1))[0] is not None and info[c][0] < 16) else 0,
                                      info.get(c, (None, None, 1))[2],
                                      (0, info[c][1]) if info.get(c, (None, None, 1))[1] is not None else (1, 0), c))


def on_search(conn, lord, owners, case_id="", tied=False, room="", minute=None, locations=None):
    """After a lord's or an officer's search: an unlawful one is the deed `unlawful_search`, and the
    owner and his close kin lose regard of the lord ONCE (the deed id is per day: a re-search the same
    day is the same wrong). -> the deed id or ''."""
    try:
        owners = [o for o in (owners or []) if o and o != lord]
        if search_lawful(conn, lord, owners, case_id, tied):
            return ""
        owner = _primary_owner(conn, owners, minute=minute)
        did, fresh = mint_wrong(conn, "unlawful_search", lord, owner, case_id, room, minute, locations)
        if fresh:
            from db.drama_engine import _bump_edge
            from db import kin
            _bump_edge(conn, owner, lord, "OPINION_OF", SEARCH_OPINION)
            _bump_edge(conn, owner, lord, "TRUST_OF", SEARCH_TRUST)
            for k in sorted(kin.close_kin(conn, owner, include_self=False) - {lord, owner})[:SEARCH_KIN_MAX]:
                _bump_edge(conn, k, lord, "OPINION_OF", SEARCH_KIN_OPINION)
                _bump_edge(conn, k, lord, "TRUST_OF", SEARCH_KIN_TRUST)
        return did
    except Exception as exc:
        print(f"[summons] unlawful search not recorded: {exc}")
        return ""


# ------------------------------------------------------------------ the summons

def _records(state):
    return state.setdefault("summons", [])


def under_jurisdiction(conn, lord, cid, own_forts):
    """A soul the lord may summon: a vassal in his own chain, a resident / subject of his own counties
    or household - never a peer or higher lord, a landed lord of another realm, or another lord's
    household or court. Fail-closed (False)."""
    try:
        from db import lieges, deeds
        d = _d()
        if d._top_tier(conn, cid) >= d._top_tier(conn, lord) > 0 and lieges.top_title(conn, cid):
            return False
        if lieges.top_title(conn, cid):
            x = cid
            for _hop in range(6):
                x = lieges.liege_of(conn, x)
                if not x:
                    return False
                if x == lord:
                    return True
            return False
        ruler = lieges.ruler_of_subject(conn, cid)
        if ruler:
            return ruler == lord
        counties = {deeds.county_of_place(conn, f) for f in own_forts} - {""}
        return deeds._home_county(conn, cid) in counties
    except Exception as exc:
        print(f"[summons] jurisdiction unread ({exc}): not summoned")
        return False


def summon(conn, pid, cid, case_id, state=None, locations=None):
    """The lord summons `cid`, beyond his reach, to answer in `case_id`. -> {"ok", "reason", "letter_id",
    "due_day", "summons_id"}."""
    def no(reason):
        return {"ok": False, "reason": reason, "letter_id": "", "due_day": 0, "summons_id": ""}
    import cases_api
    import justice_api
    from db import justice_engine as je, instrument_cover
    import dialogue_dynamic_ext as ddx
    d = _d()
    cid, case_id = str(cid or "").strip(), str(case_id or "").strip()
    if not pid or not cid or cid == pid:
        return no("no one to summon")
    case = je.case_of(conn, case_id) if case_id else None
    if not case or case_id not in {c["case_id"] for c in cases_api.known_cases(conn, pid)}:
        return no("There is no such case that you know of.")
    locations = d._live_locations() if locations is None else locations
    gate = d.can_arrest(conn, pid, cid, locations=locations)
    if gate.get("ok"):
        return no("They are within your reach; have them seized or questioned where they stand.")
    if not gate.get("court_only"):
        return no(gate.get("reason") or "they cannot be summoned")
    top = d._captor_top(conn, pid)
    own = {f for f in (d._we()._county_fort(conn, t) for t in d._titles_of(conn, pid) + [top]) if f}
    if d._fort_of_here(conn, cid, locations) in own:
        return no("They are within your own walls; have them seized or questioned where they stand.")
    if not under_jurisdiction(conn, pid, cid, own):
        return no("They are not yours to summon.")
    own_save = state is None
    st = _fe()._load_state(conn) if own_save else state
    if any(r.get("cid") == cid and r.get("state") in ("sent", "came") for r in _records(st)):
        return no("They have been summoned already.")
    if any(r.get("cid") == cid and r.get("case_id") == case_id and r.get("state") in ("defied", "refused")
           for r in _records(st)):
        return no("They have defied your summons in this matter; have them seized.")
    fort = d._we()._county_fort(conn, top) if top else ""
    row = d._one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": fort}) if fort else None
    day = d.today_ord(conn)
    schedule = ddx.fill(ddx.DYN_SUMMONS_FORM, name=_name(conn, cid), keep=(row[0] if row and row[0] else "my keep"),
                        days="five", matter=justice_api.matter_of(case.get("crime")))
    lid = instrument_cover.mint_sealed(conn, "case_summons", pid, cid, schedule, intent="court_summons",
                                       drama_ev=case_id)
    if not lid:
        return no("the post would not carry it")
    sid = f"sum_{case_id[-8:]}_{cid[-8:]}_{day}"
    _records(st).append({"id": sid, "cid": cid, "case_id": case_id, "letter_id": lid, "sent_day": day,
                         "due_day": day + DAYS, "state": "sent"})
    if own_save:
        _fe()._save_state(conn, st)
    try:                                  # cases C8: a case worked is no longer cold
        from db import justice_engine as _je_w
        _je_w.warm_case(conn, case_id, day=day)
    except Exception as exc:
        print(f"[summons] warm skipped: {exc}")
    return {"ok": True, "reason": "", "letter_id": lid, "due_day": day + DAYS, "summons_id": sid}


def _delivery(conn, lid):
    """'got' (collected / read), 'gone' (came back, purloined or lost), or ''."""
    from db import post_engine as pe
    try:
        letter = pe.load_letter(conn, lid) or {}
        if letter.get("returned") or (letter.get("state") or "") in _GONE:
            return "gone"
        return "got" if (letter.get("state") or "") in _GOT else ""
    except Exception:
        return ""


def _refuses(conn, rec, lord):
    """The keyed rule (keyed on the summons id)."""
    from db import deeds, justice_engine as je, finance_audit
    from db import testimony
    cid = rec["cid"]
    guilty = False
    try:
        case = je.case_of(conn, rec["case_id"]) or {}
        truth = (case.get("detail_obj") or {}).get("cause_deed_id") or case.get("deed_id") or ""
        # a REAL doer (never a rumour's alleged cast), or one charged and so knowing it
        guilty = (case.get("accused_id") == cid and case.get("state") != "inquiry") \
            or testimony._is_doer(conn, cid, truth)
    except Exception as exc:
        print(f"[summons] doer unread: {exc}")
    tr = finance_audit._traits_of(conn, cid)
    ill = _d()._score(conn, cid, lord, "OPINION_OF") < REFUSE_OPINION
    p = REFUSE_GUILTY if (guilty and ({"bold", "deceitful"} & tr) and ill) else REFUSE_OTHER
    return h01(f"summons|{rec['case_id']}|{cid}") < p


def _defied(conn, rec, lord, minute):
    from db import deeds
    rec["state"] = "defied"
    did = f"deed_defied_summons_{deeds.h('defied|' + rec['id'])}"
    got = deeds.record(conn, "defied_summons", rec["cid"], victim_id=lord, minute=minute,
                       ref_id=rec["case_id"], crime_key="", deed_id=did)
    deeds.learn(conn, lord, got or did, "told", minute)


def _lords_keep(conn, lord):
    d = _d()
    top = d._captor_top(conn, lord)
    return d._we()._county_fort(conn, top) if top else ""


def _place_at_keep(conn, rec, fort, minute):
    """He COMES: set at the keep's gate on the live map (as the moot sets its outsiders) AND
    written LOCATED_IN there (as noble_travel._place writes a visitor), so a save or a span does not
    lose him; a thin soul is warmed as the moot warms its cast. His old room is kept to send him home."""
    from db import moot_session
    d = _d()
    cid = rec["cid"]
    rec["home"] = d._loc_of(conn, cid) or ""
    locs = d._live_locations()
    mr = moot_session.moot_room(conn, fort) if fort else None
    room = mr[0] if mr else ""
    gate = (moot_session.gate_room(conn, room)[0] if room else None) or room
    if locs is not None:
        rec["live_home"] = locs.get(cid) or ""
        moot_session.place_outsiders(conn, fort, [{"cid": cid, "name": _name(conn, cid)}], room or "", minute, locs)
    if gate:
        d._set_loc(conn, cid, gate)
    moot_session._warm_cast(conn, [cid])


def _send_home(conn, rec, fort, minute):
    from db import moot_session
    d = _d()
    cid = rec["cid"]
    locs = d._live_locations()
    if locs is not None and cid in locs:
        moot_session.send_home(conn, fort, {cid: rec.get("live_home") or rec.get("home") or ""}, minute, locs)
    d._set_loc(conn, cid, rec.get("home") or "")


def daily_step(conn, state, day_ord):
    """Called by finance_sweep.daily (state is saved by the caller). -> None."""
    if not any(r.get("state") in ("sent", "came") for r in state.get("summons") or ()):
        return                                    # nothing in flight: no imports, no queries
    from db import memory_gen, justice_engine as je
    import justice_api
    from db import officer_missions as om, dungeon
    import dialogue_dynamic_ext as ddx
    day = int(day_ord)
    minute = day * 1440 + 600
    lord = om._player_id(conn)
    for rec in _records(state):
        try:
            if rec.get("state") not in ("sent", "came"):
                continue
            if not dungeon._alive(conn, rec["cid"]):
                rec["state"] = "closed"           # he died: no memory, no placing, no defied deed
                continue
            if rec.get("state") == "came":
                if day >= int(rec.get("arrived_day") or day) + STAY_DAYS:
                    rec["state"] = "home"
                    if not dungeon.edge_of(conn, rec["cid"]):
                        _send_home(conn, rec, _lords_keep(conn, lord), minute)
                continue
            if dungeon.edge_of(conn, rec["cid"]):
                rec["state"] = "closed"           # taken (a captive answers to his captor)
                continue
            got = _delivery(conn, rec["letter_id"])
            if got == "gone":
                rec["state"] = "undelivered"
                om._push_tiding(state, f"Your summons to {_name(conn, rec['cid'])} never reached them.")
            elif got == "got":
                case = je.case_of(conn, rec["case_id"]) or {}
                memory_gen.write_moment(conn, rec["cid"], ddx.fill(
                    ddx.DYN_SUMMONED_MEMORY, matter=justice_api.matter_of(case.get("crime"))), 6, minute,
                    about_id=lord)
                if _refuses(conn, rec, lord):
                    _defied(conn, rec, lord, minute)
                    line = f"{_name(conn, rec['cid'])} has refused your summons."
                else:
                    try:
                        _place_at_keep(conn, rec, _lords_keep(conn, lord), minute)
                    except Exception as exc:
                        print(f"[summons] {rec['cid']} not placed at the keep: {exc}")
                    rec["state"], rec["arrived_day"] = "came", day
                    line = f"{_name(conn, rec['cid'])} has come to answer your summons."
                om._push_tiding(state, line)
            elif day > int(rec["due_day"]):
                _defied(conn, rec, lord, minute)
                om._push_tiding(state, f"{_name(conn, rec['cid'])} never answered your summons.")
        except Exception as exc:
            print(f"[summons] {rec.get('id')} skipped: {exc}")
    done = [r for r in _records(state) if r.get("state") in _DONE]
    if len(done) > 40:
        drop = {r["id"] for r in done[:len(done) - 40]}
        state["summons"] = [r for r in _records(state) if r["id"] not in drop]
