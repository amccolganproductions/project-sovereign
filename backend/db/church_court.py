"""
church_court.py — the church's teeth (Crimes & Punishment C6).

WHAT THIS IS
------------
Where the county's faith keeps a church court (religion_catalog.church_forum:
Catholic, Orthodox, Sunni, Jewish), the COUNTY CHURCH HEAD (clergy_gen.
church_head_of — Archdeacon / Protopresbyter / Qadi / Av Beth Din) judges the
faith's own wrongs: adultery, fornication, incest, heresy, apostasy.
justice_engine.court_for sends such a case to court 'church' WHATEVER the
accused's station (the church judges lords and commoners alike; the player
too). Nothing else ever sits for 'church': the moot docket reads only 'hall',
the shire only 'bound_over'.

THE SITTING (arithmetic until C7 makes it a scene)
--------------------------------------------------
CHURCH_COURT_DAYS = (6,) — Sunday, after the mass hour (the moot is Friday,
the councils Monday and Wednesday). The daily pass (justice_engine.
migrate_and_moots, beside the moot's own npc_moots) calls church_sittings: for
each county that has a church head, every 'accused' church case minted before
the hour is doomed by church_doom. N daily passes == one N-day jump because
the pass IS the day loop. A county with no church head holds no sitting (its
cases wait; a pagan county never routes here at all).

THE DIE
-------
One keyed roll, h01(case|church), against jm.oath_clear_p — the SAME
arithmetic as the moot's: the accused's kin and neighbours canvassed for oaths
(a noble's oath weighs three), each eyewitness lowering the chance of
clearing, the head's regard for the accused shifting it. Below it: ACQUITTED.
Else guilty, and a second keyed roll picks the doom by the wrong's severity
and the head's own zeal (piety, the Zealous / Compassionate traits):

  penance          a fee to the church (CHURCH_PENANCE_D by severity), piety
                   up; the deed is absolved (absolved_by 'penance') once paid
  public_penance   as penance, and every soul of the parish learns the deed
                   via 'moot' — it is no longer a secret
  excommunicate    religion_mechanics.excommunicate; the deed is NOT absolved
                   until penance is paid (the petition 'penance' —
                   absolve_on_penance is its hook)

HERESY keeps religion_conflict's heresy_trial thread as the ACCUSATION process
(denounce, inquiry); its verdict step now mints a CaseNode here (charge_heresy)
and leaves the doom to the sitting, whose executor is religion_conflict.
apply_verdict (recant / fine / gaol / exile / the fire for commoners; a noble
is cut off, never burned — apply_verdict's own rule).

THE PLAYER. C0's cap holds: no die gaols or kills the player. An accused
player is never excommunicated or burned by this arithmetic — the harshest
doom he can draw is public penance (a scene he can attend, C7, may do more).

THE LIAISON. When a case touching the player's household or county is doomed,
the court chaplain (clergy_gen.liaison_of — the chaplain is the head's
LIAISON_OF) brings word to the lord by mouth through the word door, kind
'church_news', fixed narration facts. No chaplain at the lord's court: the
church head writes.
"""
import datetime
import json
import zlib

from db import justice_engine as je
from db import justice_model as jm

CHURCH_COURT_DAYS = (6,)          # Sunday (date.weekday())
CHURCH_COURT_HOUR = 11            # after the mass hour
EVENT_KIND = "church_news"        # the word door's kind for the liaison

# The fee to the church by the wrong's severity (pence; £1 = 240).
CHURCH_PENANCE_D = {1: 24, 2: 48, 3: 72, 4: 120, 5: 168, 6: 240,
                    7: 360, 8: 480, 9: 600}
PENANCE_PIETY = 6                 # a penance paid steadies the soul
PUBLIC_PENANCE_PIETY = 10         # a shaming humbles more
PARISH_CAP = 80                   # souls who hear a public penance read
KEEP_PENCE = 12                   # a shilling stays in the purse (as debts)

# The head's temper: weights of the guilty dooms (percent-ish), by severity
# and zeal. See _pick_doom.
EXCOMMUNICATE_FROM_SEVERITY = 3
ZEAL_PIETY_DIV = 100.0            # (piety - 50) / this
ZEAL_TRAIT = {"Zealous": 0.2, "Just": 0.05,
              "Compassionate": -0.2, "Forgiving": -0.2}

CHURCH_DOOMS = ("acquit", "penance", "public_penance", "excommunicate")

# Fixed NARRATION for the lord's word (nobody speaks it; the word door hands
# these facts to the model as DATA, the player never reads them as written).
_PHRASE = {
    "acquitted": "cleared of it",
    "penance": "penance to the holy house",
    "public_penance": "public penance before the whole congregation, so that it is "
                      "no longer a secret",
    "excommunicate": "cast out of the faith until penance is paid",
    "heresy_recant": "made to renounce the hidden faith",
    "heresy_fine": "fined for the hidden faith",
    "heresy_gaol": "the cells, for the hidden faith",
    "heresy_exile": "driven out for the hidden faith",
    "heresy_execution": "the fire",
    "heresy_excommunicate": "cast out of the faith",
    "heresy_cleared": "cleared of it",
    "granted": "the petition granted",
    "refused": "the petition refused",
}

_WITCH_PHRASE = {
    "acquitted": "cleared of the charge of witchcraft",
    "penance": "penance to the holy house for suspected witchcraft",
    "public_penance": "public penance before the whole congregation for suspected witchcraft",
    "excommunicate": "cast out of the faith for witchcraft until penance is paid",
    "heresy_recant": "made to abjure all witchcraft and forbidden craft",
    "heresy_fine": "fined for dealings in witchcraft",
    "heresy_gaol": "the cells, for witchcraft and forbidden craft",
    "heresy_exile": "driven out of the parish for witchcraft",
    "heresy_execution": "the fire, for witchcraft",
    "heresy_excommunicate": "cast out of the faith for witchcraft",
    "heresy_cleared": "cleared of the charge of witchcraft",
}


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


_rows = je._rows
_one = je._one


# ---------------------------------------------------------------------------
# the calendar
# ---------------------------------------------------------------------------

def is_church_day(day_ord):
    """Does the church court sit on this day? (Sunday.)"""
    return datetime.date.fromordinal(int(day_ord)).weekday() \
        in CHURCH_COURT_DAYS


def next_church_day(day_ord):
    """The first sitting day on or after `day_ord`."""
    for d in range(int(day_ord), int(day_ord) + 8):
        if is_church_day(d):
            return d
    return int(day_ord)


def sitting_minute(d_ord):
    return int(d_ord) * 1440 + CHURCH_COURT_HOUR * 60


def penance_fee(severity):
    sev = max(1, min(9, int(severity or 1)))
    return CHURCH_PENANCE_D[sev]


# ---------------------------------------------------------------------------
# whose court, and where
# ---------------------------------------------------------------------------

def head_of(conn, county_id):
    """The county church head's character id, or None (no church court
    there, not stamped, or dead)."""
    if not county_id:
        return None
    try:
        from db import clergy_gen
        return clergy_gen.church_head_of(conn, county_id)
    except Exception as exc:
        print(f"[church] head unread: {exc}")
        return None


def seat_of(conn, county_id):
    """{head_id, settlement_id, structure_id, kind} — where the head sits:
    the county town's Church (the Cathedral in a city), else the settlement
    itself while its structures are unbuilt. None when there is no head."""
    head = head_of(conn, county_id)
    if not head:
        return None
    try:
        from db import clergy_gen
        town = clergy_gen._county_town(conn, county_id)
        if not town:
            return {"head_id": head, "settlement_id": "", "structure_id": "",
                    "kind": ""}
        sid, _name, kind = town
        sub = "Cathedral" if kind == "City" else "Church"
        ids = clergy_gen._structures_of(conn, sid).get(sub, [])
        return {"head_id": head, "settlement_id": sid,
                "structure_id": ids[0] if ids else "", "kind": kind}
    except Exception as exc:
        print(f"[church] seat unread: {exc}")
        return {"head_id": head, "settlement_id": "", "structure_id": "",
                "kind": ""}


def church_docket(conn, county_id, before_minute=None):
    """The county's church docket: open court-'church' cases against a named
    soul, most grave first, then oldest. `before_minute` keeps a case minted
    after a sitting out of it (replay-equivalence)."""
    if not county_id:
        return []
    params = {"c": county_id}
    where = ("k.court = 'church' AND k.county_id = $c "
             "AND k.accused_id <> '' AND k.state IN ['accused']")
    if before_minute is not None:
        where += " AND k.minted_minute < $before"
        params["before"] = int(before_minute)
    out = []
    for (cid,) in _rows(conn, f"MATCH (k:CaseNode) WHERE {where} "
                              f"RETURN k.id ORDER BY k.id", params):
        case = je.case_of(conn, cid)
        if case and not (case.get("detail_obj") or {}).get("doom_applied"):
            out.append(case)
    out.sort(key=lambda k: (-int(jm.classify(k["crime"])["severity"]),
                            int(k.get("minted_minute") or 0), k["id"]))
    return out


# ---------------------------------------------------------------------------
# the sitting (the daily pass's)
# ---------------------------------------------------------------------------

def church_sittings(conn, d_ord, events=None, *, today_ord=None, state=None):
    """Every county church head's sitting on `d_ord`, as ARITHMETIC. Pure of
    (world-now, d_ord): N daily passes == one N-day jump. Returns the number
    of cases doomed."""
    from db import church_session as cs
    doomed = int(cs.held_due(conn, d_ord, events, state) or 0) if state is not None else 0
    if not is_church_day(d_ord):
        return doomed
    at_abs = sitting_minute(d_ord)
    hold = state is not None and today_ord is not None and int(d_ord) >= int(today_ord)
    counties = [r[0] for r in _rows(
        conn, "MATCH (k:CaseNode) WHERE k.court = 'church' "
              "AND k.accused_id <> '' AND k.county_id <> '' "
              "AND k.state IN ['accused'] AND k.minted_minute < $before "
              "RETURN DISTINCT k.county_id ORDER BY k.county_id",
        {"before": at_abs})]
    for county in counties:
        head = head_of(conn, county)
        if not head:
            continue                    # no church head, no sitting
        from db import faith_policy
        if not faith_policy.church_court_sits(conn, county):
            continue                    # CONVERSION V1: the old faith's court is moot under Encourage / Enforce
        for case in church_docket(conn, county, before_minute=at_abs):
            if (case.get("crime") == "apostasy"
                    and not (case.get("detail_obj") or {}).get("sacrilege")
                    and not faith_policy.apostasy_heard(conn, county, case.get("accused_id"))):
                continue
            if hold and cs.player_stake(conn, case):
                cs.hold_case(state, d_ord, case["id"])
                continue
            res = church_doom(conn, case, head, d_ord, events)
            if res.get("kind"):
                doomed += 1
    return doomed


# ---------------------------------------------------------------------------
# the die
# ---------------------------------------------------------------------------

def _is_player(conn, cid):
    return je._is_player_cid(conn, cid)


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.is_dead, false)", {"id": cid})
    return bool(row) and not bool(row[0])


def _zeal(conn, head_id):
    """The head's temper, about -0.4 .. +0.6: his piety above the common run
    plus the traits that make a man harsh or kind."""
    from db import deeds
    traits, piety, _noble = deeds._traits(conn, head_id)
    z = (int(piety) - 50) / ZEAL_PIETY_DIV
    for t, w in ZEAL_TRAIT.items():
        if t in traits:
            z += w
    return z


def _odds(conn, case, head_id, clear_bonus=0.0):
    """(p_clear, sworn, weight, seen) — the moot's own arithmetic read for
    the church: the oaths by weight, the eyewitnesses, the head's regard."""
    spec = jm.classify(case["crime"])
    needed = int(spec["oaths"])
    detail = case.get("detail_obj") or {}
    accused = case["accused_id"]
    sworn, weight = [], 0.0
    if not je._oath_barred(conn, case):
        sworn = list(detail.get("oaths_sworn") or [])
        refused = set(detail.get("oaths_refused") or [])
        weight = sum(je._oath_weight(conn, c) for c in sworn)
        pend = [c for c in je.oath_candidates(conn, case)
                if c not in sworn and c not in refused]
        octx = je._oath_ctx(conn, case, pend) if pend and weight < needed * 1.5 else None
        for cid in pend:
            if weight >= needed * 1.5:
                break
            swears, _p = je.oath_answer(conn, case, cid, _ctx=octx)
            if swears:
                sworn.append(cid)
                weight += je._oath_weight(conn, cid)
    seen = 0.0
    try:
        # the prosecution's proof, weighed as the moot weighs it (C5g-1)
        seen = je.prosecution_weight(conn, case)
    except Exception as exc:
        print(f"[church] evidence unread: {exc}")
    regard = 0
    try:
        from db import challenge as ch
        regard = int(ch._rel(conn, head_id, accused, only=("opinion",))["opinion"] or 0)
    except Exception as exc:
        print(f"[church] head's regard unread: {exc}")
    # a hearsay-only matter clears at least HEARSAY_CLEAR_FLOOR (cases C5g-1, the same rule as the moot)
    base = jm.oath_clear_p(weight, needed, seen, regard)
    if clear_bonus:
        base = max(0.05, min(0.95, base + float(clear_bonus)))
    return je.clear_floor(conn, case, base), sworn, weight, seen


def legal_dooms_for(conn, case, attended=False):
    """Valid church-court outcomes (C0 cap when player unattended; petition hook)."""
    case = je.case_of(conn, case) if isinstance(case, str) else case
    if not case:
        return ()
    if (case.get("detail_obj") or {}).get("case_kind") in ("annulment", "dispensation"):
        return ("granted", "refused")
    accused, is_pl = case.get("accused_id") or "", _is_player(conn, case.get("accused_id") or "")
    if case.get("crime") != "heresy":
        base = ("acquitted", "penance", "public_penance")
        return base if (is_pl and not attended) else base + ("excommunicate",)
    if is_pl:
        return ("acquitted", "heresy_recant", "penance", "public_penance") + (("excommunicate",) if attended else ())
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_noble, false)", {"id": accused})
    opts = ("acquitted", "heresy_recant", "heresy_fine", "heresy_gaol",
            "heresy_exile", "heresy_excommunicate", "penance", "public_penance", "excommunicate")
    return opts if (row and row[0]) else opts + ("heresy_execution",)


def _pick_doom(case, severity, zeal):
    """Which guilty doom: a keyed roll over weights that harden with the
    wrong's severity and the head's zeal. Pure."""
    sev = int(severity)
    ex = max(0.0, 5.0 * (sev - EXCOMMUNICATE_FROM_SEVERITY) + 25.0 * zeal)
    pub = max(0.0, 15.0 + 5.0 * sev + 20.0 * zeal)
    pen = max(10.0, 100.0 - ex - pub)
    roll = h01(f"{case['id']}|church_doom") * (pen + pub + ex)
    if roll < pen:
        return "penance"
    if roll < pen + pub:
        return "public_penance"
    return "excommunicate"


def church_doom(conn, case, head_id, d_ord, events=None, *, attended=False,
                forced_doom=None, clear_bonus=0.0):
    """THE CHURCH'S ONE JUDGING DIE. The head dooms an 'accused' church case:
    acquitted, penance, public penance or excommunication (heresy: the
    inquisition's own verdict, religion_conflict.apply_verdict, once the oaths
    fail). Idempotent per case. Returns the doom written on the case, with
    ok=True: {'kind', ...}; a case not before the court returns
    {'ok': False, 'kind': '', 'reason': ...}."""
    if isinstance(case, str):
        case = je.case_of(conn, case)
    if not case or case["state"] not in je.DOCKET_STATES \
            or case.get("court") != "church":
        return {"ok": False, "kind": "",
                "reason": "the matter is not before the church court"}
    detail = case.get("detail_obj") or {}
    if detail.get("doom_applied"):
        return {"ok": False, "kind": "", "reason": "the doom is already given"}
    accused = case["accused_id"]
    if not accused:
        return {"ok": False, "kind": "", "reason": "no soul stands accused"}
    if not _alive(conn, accused):
        je._set_case(conn, case["id"], state="moot")   # beyond the doom of men
        return {"ok": False, "kind": "moot",
                "reason": "the accused is beyond the doom of men"}
    if not head_id:
        return {"ok": False, "kind": "", "reason": "no church head sits"}
    spec = jm.classify(case["crime"])
    sev = int(spec["severity"])
    is_player = _is_player(conn, accused)
    if attended:
        case["_quiet"] = True
    if not forced_doom and detail.get("case_kind") in ("annulment", "dispensation"):
        forced_doom = "granted" if h01(f"{case['id']}|church") < max(0.05, min(0.95, 0.5 + float(clear_bonus or 0.0))) else "refused"
    if forced_doom and forced_doom in legal_dooms_for(conn, case, attended=attended):
        sworn = list(detail.get("oaths_sworn") or [])
        if forced_doom in ("acquitted", "granted", "refused"):
            extra = {"sworn": sworn, "forced": True}
            if forced_doom == "granted" and detail.get("case_kind") == "annulment":
                _pet, _sp = str(detail.get("petitioner_id") or accused), str(detail.get("spouse_id") or case.get("victim_id") or "")
                if _pet and _sp:
                    from db import marriage_end, religion_mechanics as _rm
                    if _sp in _rm.spouses_of(conn, _pet):
                        _ares = marriage_end.dissolve(conn, _pet, _sp, "annulment", day=datetime.date.fromordinal(int(d_ord)), reason="annulment")
                        if not _ares.get("ok"): return {"ok": False, "kind": "", "reason": _ares.get("reason") or "annulment failed"}
                        extra["annulment"] = {"petitioner": _pet, "spouse": _sp, "deed": _ares.get("deed") or ""}
            _settle(conn, case, head_id, forced_doom, d_ord, extra, absolved=False)
            if forced_doom == "acquitted" and case["crime"] == "heresy": _mark_thread(conn, case, "heresy_cleared")
            _word(conn, case, head_id, d_ord, forced_doom)
            return dict(_doom_of(conn, case), ok=True)
        je.record_perjury(conn, case, sworn, d_ord)
        if forced_doom.startswith("heresy_"):
            return _heresy_doom(conn, case, head_id, d_ord, sworn, forced_verdict=forced_doom)
        return (_excommunicate(conn, case, head_id, d_ord, sworn) if forced_doom == "excommunicate"
                else _penance(conn, case, head_id, d_ord, sworn, sev, public=(forced_doom == "public_penance")))

    # the oath on the stand: a knowing liar may crack (C5g-1)
    je.waver_at_hearing(conn, case, d_ord, minute=sitting_minute(d_ord),
                        judge_id=head_id)
    if je.retracted(conn, case):        # the accuser took back his word: nothing stands
        det = case.get("detail_obj") or {}
        det["exposed"] = True
        case["detail_obj"] = det
        _settle(conn, case, head_id, "acquitted", d_ord, {"retracted": True},
                absolved=False)
        if not attended:
            je._court_word(conn, case, case.get("county_id") or "", d_ord, je.RETRACTED_WORD)
        return dict(_doom_of(conn, case), ok=True)
    p, sworn, weight, seen = _odds(conn, case, head_id, clear_bonus=clear_bonus)
    if h01(f"{case['id']}|church") < p:
        _settle(conn, case, head_id, "acquitted", d_ord,
                {"sworn": sworn, "weight": weight, "seen": seen,
                 "p_clear": round(p, 3)}, absolved=False)
        if case["crime"] == "heresy":
            _mark_thread(conn, case, "heresy_cleared")
        _word(conn, case, head_id, d_ord, "acquitted")
        return dict(_doom_of(conn, case), ok=True)

    # guilty: the helpers who swore for the accused swore falsely (C4)
    je.record_perjury(conn, case, sworn, d_ord)
    if case["crime"] == "heresy" and not is_player:
        return _heresy_doom(conn, case, head_id, d_ord, sworn)
    doom = _pick_doom(case, sev, _zeal(conn, head_id) - float(clear_bonus or 0.0))
    if is_player and not attended and (doom == "excommunicate" or case["crime"] == "heresy"):
        # C0: no die breaks the player - no excommunication, no fire; a
        # heresy found on him is answered before the whole parish
        doom = "public_penance"
    if doom == "excommunicate":
        return _excommunicate(conn, case, head_id, d_ord, sworn)
    return _penance(conn, case, head_id, d_ord, sworn, sev,
                    public=(doom == "public_penance"))


def _doom_of(conn, case):
    fresh = je.case_of(conn, case["id"])
    return (fresh["detail_obj"].get("doom") or {}) if fresh else {}


def _settle(conn, case, head_id, kind, d_ord, extra, absolved=False,
            absolved_by=""):
    """The case settled and the deed's outcome written — _settle's shape
    without its cell business (a church doom neither opens nor shuts a
    gaol door). A pressed TALE the church acquits runs the moot's own
    acquittal hook (C5g-1, §10f 4)."""
    detail = case.get("detail_obj") or {}
    detail["doom_applied"] = True
    doom = {"kind": kind, "by": "church", "day": int(d_ord),
            "head": head_id}
    doom.update(extra or {})
    detail["doom"] = doom
    case["detail_obj"] = detail
    je._set_case(conn, case["id"], state="settled",
                 detail=json.dumps(detail))
    did = ""
    try:
        from db import deeds
        did = je._deed_id_of(conn, case)
        if did:
            deeds.set_outcome(conn, did, kind, absolved=absolved,
                              absolved_by=absolved_by)
    except Exception as exc:
        print(f"[church] case outcome skipped: {exc}")
    try:
        # THE PUBLIC RECORD (as justice_engine._record_far_judgement): minted teaching no one, so nobody
        # reacts here; the lord holds it when the doom's word reaches him (_word / _court_word carry its id)
        if head_id and head_id != je._player_cid(conn):
            from db import ai_courts, town_court
            dm = bool(getattr(je._DAILY_MOOT, "on", False))
            at_min = sitting_minute(d_ord)
            jdid = (town_court.record_judgement(
                conn, case, kind, head_id, at_min, ["court:church"], teach_doers=False,
                fort_id=case.get("fort_id") or "", county_id=case.get("county_id") or "")
                if (not dm or ai_courts.should_record_far_judgement(conn, case)) else "")
            if jdid:
                case["_judgement_deed"] = jdid
                if dm:
                    ai_courts.npc_moot_witnesses(conn, case, head_id, jdid, at_min)
    except Exception as exc:
        print(f"[church] judgement not recorded ({case.get('id')}): {exc}")
    if kind in je.ACQUITTAL_KINDS:
        je._on_case_acquitted(conn, case, did, d_ord, minute=sitting_minute(d_ord), judge_id=head_id)
    try:
        from db import town_court as _tc_vm
        _tc_vm.write_verdict_memories(conn, case, kind, head_id, sitting_minute(d_ord), court_label="church court", deed_id=case.get("_judgement_deed") or did)
    except Exception as exc: print(f"[church] verdict memories skipped ({case.get('id')}): {exc}")


# ---------------------------------------------------------------------------
# the dooms
# ---------------------------------------------------------------------------

def _penance(conn, case, head_id, d_ord, sworn, severity, public):
    """The fee to the church, piety up, the deed absolved once paid in full;
    a public penance is read out to the whole parish besides."""
    accused = case["accused_id"]
    fee = penance_fee(severity)
    have = je._gold_of(conn, accused) or 0
    paid = min(have, fee)
    owed = fee - paid
    if paid:
        je._add_gold(conn, accused, -paid)
        je._add_gold(conn, head_id, paid)
    if owed:
        je._owe(conn, accused, head_id, owed, case["id"], "penance", d_ord)
    try:
        from db import religion
        religion.grant_piety(conn, accused,
                             PUBLIC_PENANCE_PIETY if public
                             else PENANCE_PIETY, "penance")
    except Exception as exc:
        print(f"[church] piety skipped: {exc}")
    kind = "public_penance" if public else "penance"
    learned = 0
    if public:
        learned = _read_to_parish(conn, case, head_id, d_ord)
    _settle(conn, case, head_id, kind, d_ord,
            {"paid": paid, "owed": owed, "fee": fee, "parish": learned,
             "sworn": sworn},
            absolved=(owed == 0), absolved_by="penance" if owed == 0 else "")
    if not public:
        _head_hears(conn, case, head_id, d_ord)
    _word(conn, case, head_id, d_ord, kind)
    return dict(_doom_of(conn, case), ok=True)


def _excommunicate(conn, case, head_id, d_ord, sworn):
    from db import religion_mechanics
    accused = case["accused_id"]
    religion_mechanics.excommunicate(conn, accused, d_ord)
    _head_hears(conn, case, head_id, d_ord)
    _settle(conn, case, head_id, "excommunicate", d_ord, {"sworn": sworn},
            absolved=False)
    _word(conn, case, head_id, d_ord, "excommunicate")
    return dict(_doom_of(conn, case), ok=True)


def _heresy_doom(conn, case, head_id, d_ord, sworn, forced_verdict=None):
    """Heresy found: the inquisition's verdict executes — recant / fine /
    gaol / exile / the fire (a noble is cut off, never burned)."""
    from db import religion_conflict
    detail = case.get("detail_obj") or {}
    th = None
    if detail.get("thread_id"):
        th = je._load_carrier(conn, detail["thread_id"])
    if not th:
        th = {"id": f"th_{case['id']}", "subject_id": case["accused_id"],
              "target_id": case.get("accuser_id") or "",
              "template_key": "heresy_trial", "detail_obj": {}}
    fort_id = case.get("fort_id") or detail.get("fort_id") or ""
    end_min = sitting_minute(d_ord)
    if forced_verdict and forced_verdict.startswith("heresy_"):
        v, accused = forced_verdict[7:], case["accused_id"]
        if v in ("recant", "exile", "excommunicate"):
            conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->(:ReligionNode) DELETE r", {"c": accused})
        from db import drama_engine as de, religion, religion_mechanics as rm
        if v == "recant":
            religion.grant_piety(conn, accused, rm.RECANT_PIETY, "recant"); religion.recant_faith(conn, accused)
        elif v == "fine":
            from db import purse
            have = purse.balance(conn, (purse.CHAR, accused))
            fine = min(have, max(1, int(have * religion_conflict.HERESY_FINE_FRAC))) if have else 0
            if fine:
                purse.transfer(conn, (purse.CHAR, accused), (purse.CHAR, head_id), fine, "heresy_fine")
        elif v == "gaol":
            de.apply_gaol(conn, fort_id, th, accused, end_min, None, days=religion_conflict.HERESY_GAOL_DAYS)
        elif v == "exile":
            de.apply_exile(conn, fort_id, accused, end_min)
        elif v == "excommunicate":
            rm.excommunicate(conn, accused, d_ord)
        elif v == "execution":
            from db import death_engine
            if death_engine.kill(conn, accused, "heresy", at_minute=end_min) is None:
                de.apply_gaol(conn, fort_id, th, accused, end_min, None, days=religion_conflict.HERESY_GAOL_DAYS); v = "gaol"
        kind = f"heresy_{v}"; _mark_thread(conn, case, kind)
    else:
        religion_conflict.apply_verdict(conn, fort_id, th, end_min, None)
        outcome = ((th.get("detail_obj") or {}).get("flags") or {}).get("outcome") or ""
        kind = outcome if outcome.startswith("heresy_") else "heresy_moot"
    _settle(conn, case, head_id, kind, d_ord,
            {"verdict": kind[len("heresy_"):], "sworn": sworn},
            absolved=(kind == "heresy_recant"),
            absolved_by="recant" if kind == "heresy_recant" else "")
    _word(conn, case, head_id, d_ord, kind)
    return dict(_doom_of(conn, case), ok=True)


def _mark_thread(conn, case, outcome):
    """Tidy the inquisition thread's own record when the church clears."""
    try:
        from db import drama_engine as de
        tid = (case.get("detail_obj") or {}).get("thread_id")
        th = je._load_carrier(conn, tid) if tid else None
        if th:
            th["detail_obj"].setdefault("flags", {})["outcome"] = outcome
            de._save_detail(conn, th)
    except Exception as exc:
        print(f"[church] thread not tidied: {exc}")


def absolve_on_penance(conn, cid):
    """The petition 'penance' lifted this soul's excommunication: the church
    deeds that drew it are answered now. Returns how many were absolved."""
    from db import deeds
    n = 0
    for row in _rows(
            conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                  "WHERE r.role = 'actor' AND d.punishment = 'excommunicate' "
                  "AND d.absolved = false RETURN DISTINCT d.id ORDER BY d.id",
            {"c": cid}):
        deeds.set_outcome(conn, row[0], "excommunicate", absolved=True,
                          absolved_by="penance")
        n += 1
    return n


# ---------------------------------------------------------------------------
# who learns
# ---------------------------------------------------------------------------

def _head_hears(conn, case, head_id, d_ord):
    """The head knows what he judged (confessed, not read out: a private
    penance stays a secret)."""
    try:
        from db import deeds
        did = je._deed_id_of(conn, case)
        if did:
            # esteem only: the head judges the sinner by his own values
            # (esteem-flags); the court's other lanes move the rest
            deeds.learn(conn, head_id, did, "confessed",
                        sitting_minute(d_ord), feel="esteem", queue=False)
    except Exception as exc:
        print(f"[church] head not told: {exc}")


def parish_of(conn, county_id):
    """The souls of the county town's parish, by id, capped: those standing
    in the settlement, its buildings and their rooms. Deterministic."""
    try:
        from db import clergy_gen
        town = clergy_gen._county_town(conn, county_id)
    except Exception:
        town = None
    if not town:
        return []
    sid = town[0]
    ids = set()
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $s}) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id",
        "MATCH (:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id",
        "MATCH (:LocationNode {id: $s})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id",
    ):
        try:
            ids.update(r[0] for r in _rows(conn, q, {"s": sid}))
        except Exception as exc:
            print(f"[church] parish unread: {exc}")
    return sorted(ids)[:PARISH_CAP]


def _read_to_parish(conn, case, head_id, d_ord):
    """A public penance: the deed is read out, so every soul of the parish
    learns it via 'moot' — it is no longer a secret. Returns how many
    learned it NEW."""
    from db import deeds
    did = je._deed_id_of(conn, case)
    if not did:
        return 0
    minute = sitting_minute(d_ord)
    deeds.learn(conn, head_id, did, "moot", minute, feel="esteem",
                queue=False)
    audience = [cid for cid in parish_of(conn, case.get("county_id") or "")
                if cid and cid != case["accused_id"]]
    return deeds.learn_batch(conn, audience, did, "moot", minute, queue=False)


# ---------------------------------------------------------------------------
# heresy: the accusation process hands its verdict to the sitting
# ---------------------------------------------------------------------------

def charge_heresy(conn, fort_id, th, end_min):
    """The heresy_trial thread's verdict step: where the county keeps a church
    court AND has a head to sit, mint the CaseNode (crime heresy, court
    church, accused, the deed a 'concealment' whose ref_id is the hidden
    faith) and leave the doom to the Sunday sitting. Returns the case id, or
    None when the church cannot take the matter (the old verdict stands)."""
    try:
        from db import deeds
        county = je.county_of(conn, fort_id) if fort_id else ""
        if not county or not head_of(conn, county):
            return None
        accused = th.get("subject_id") or ""
        if not accused or not _alive(conn, accused):
            return None
        hidden = _one(conn, "MATCH (c:Character {id: $c})-[:SECRETLY_FOLLOWS]"
                            "->(r:ReligionNode) RETURN r.id ORDER BY r.id",
                      {"c": accused})
        if not hidden:
            return None            # nothing hidden left to try
        accuser = th.get("target_id") or ""
        did = deeds.record(
            conn, "concealment", accused, fort_id=fort_id, county_id=county,
            minute=int(end_min), facts=["heresy"], ref_id=hidden[0],
            deed_id=f"deed_heresy_{deeds.h(th['id'])}")
        if not did:
            return None
        d = deeds.get(conn, did)
        if not d or d.get("crime_key") != "heresy":
            return None            # the county's law does not name it
        case_id = je.mint_case(
            conn, f"heresy_{th['id']}", "heresy", accused,
            accuser_id=accuser, fort_id=fort_id, county_id=county,
            minted_minute=int(end_min), court="church", state="accused",
            detail={"thread_id": th["id"], "fort_id": fort_id,
                    "faith": hidden[0]},
            deed_id=did)
        if case_id and accuser:
            # the accuser brought the proof: known, and pressed
            deeds.learn(conn, accuser, did, "evidence", int(end_min),
                        feel="esteem", queue=False)
            deeds.set_pressed(conn, accuser, did)
        if case_id:
            try:
                from db import church_session; church_session.on_pressed(conn, case_id)
            except Exception as exc:
                print(f"[church] heresy summons skipped: {exc}")
        return case_id
    except Exception as exc:
        print(f"[church] heresy not charged: {exc}")
        return None


# ---------------------------------------------------------------------------
# the liaison's word
# ---------------------------------------------------------------------------

def _touches_lord(conn, case, pid, seat):
    """Is the case against a soul of the player's household or county?"""
    from db import post_engine
    accused = case.get("accused_id") or ""
    if accused == pid:
        return True
    if case.get("county_id") and seat \
            and je.county_of(conn, seat) == case["county_id"]:
        return True
    try:
        return bool(accused and seat
                    and post_engine.place_of_char(conn, accused) == seat)
    except Exception:
        return False


def _is_witch_case(conn, case):
    """True when `case` or its deed carries witchcraft / maleficia facts."""
    det = (case or {}).get("detail_obj") or {}
    if det.get("witchcraft") or det.get("maleficia"):
        return True
    if str(det.get("faith") or "").strip().lower() == "witch":
        return True
    if any(str(f).strip().lower().startswith("witch") or str(f).strip().lower() == "maleficia"
           for f in (det.get("facts") or ())):
        return True
    did = (case or {}).get("deed_id") or ""
    if did:
        try:
            from db import deeds
            d = deeds.get(conn, did) or {}
            k = str(d.get("kind") or "")
            ref = str(d.get("ref_id") or "").strip().lower()
            fs = {str(x).strip().lower() for x in (d.get("facts") or ())}
            if k.startswith("witch_") or ref == "witch" or "witch" in fs or "maleficia" in fs:
                return True
        except Exception:
            pass
    return False


def _word(conn, case, head_id, d_ord, kind):
    """The court chaplain (the head's liaison at the lord's court) brings
    word of the doom to the lord by mouth. Fixed facts; no chaplain at his
    court and the head writes. Returns the word event id or None."""
    if (case or {}).get("_quiet"):
        return None
    try:
        from db import clergy_gen
        from db import word
        pid = word._player(conn)
        if not pid:
            return None
        seat = word.seat_of(conn, pid)
        if not seat or not _touches_lord(conn, case, pid, seat):
            return None
        accused = case["accused_id"]
        is_witch = _is_witch_case(conn, case)
        det = case.get("detail_obj") or {}
        ck = str(det.get("case_kind") or "")
        phrase = ("the marriage annulled" if ck == "annulment" and kind == "granted"
                  else ((_WITCH_PHRASE.get(kind) if is_witch else None)
                        or _PHRASE.get(kind, "the matter settled")))
        crime = ("annulment" if ck == "annulment"
                 else (("witchcraft and maleficia" if det.get("maleficia") else "witchcraft")
                       if is_witch else jm.case_word(case["crime"])))
        fact = (f"The court of the faith sat on the Sunday, "
                f"{word.tok(head_id)} judging: {word.tok(accused)} "
                f"stood in the matter of {crime}, and was doomed - {phrase}.")
        at = int(d_ord) * 1440 + 13 * 60
        chaplain = None
        for c in clergy_gen.chaplains_of(conn, head_id):
            row = _one(conn, "MATCH (x:Character {id: $c}) "
                             "RETURN x.council_of, "
                             "coalesce(x.is_dead, false)", {"c": c})
            if row and row[0] == pid and not row[1]:
                chaplain = c
                break
        jdid = case.get("_judgement_deed") or None      # the doom's public record (_settle): told, he holds it
        if chaplain:
            return word.send_word(
                conn, facts=[fact], subjects=[accused], origin_id=seat,
                scope=word.HOUSEHOLD, kind=EVENT_KIND, bearer=chaplain,
                at_minute=at, deed_id=jdid)
        return word.send_word(
            conn, facts=[fact], subjects=[accused],
            origin_id=case.get("county_id") or seat, scope=word.FAR,
            kind=EVENT_KIND, sender=head_id, at_minute=at, deed_id=jdid)
    except Exception as exc:
        print(f"[church] word of the doom skipped: {exc}")
        return None
