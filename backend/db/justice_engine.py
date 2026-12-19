"""
justice_engine.py — the case ledger (justice epic M0, "The Doom Book").

Every exposed wrong leaves a paper trail: a CaseNode, minted at ONE choke
point with a keyed id (case_<event_id>) so replay and catch-up converge on
the same roll. M0 mints cases UNDER the summary justice that already
happens (drama's exposure gaols, the sneak epic's caught-stealing) — the
ledger exists before anyone reads it. M1 grows the dooms; M3 the courts.

State rides GameState.justice_state (the finance_state pattern); the daily
sweep is cursor-guarded and replay-equivalent (N daily passes == one
N-day jump — the invariant every probe gates on).

Case spine: grievance -> accused -> bound_over -> tried -> settled | moot.
A grievance nobody presses for GRIEVANCE_LAPSE_DAYS becomes 'lapsed' (its deed
stays). A case whose accused dies (or was never identified) goes to 'moot' — the
court does not try ghosts or descriptions.

THE COURT LADDER (Crimes & Punishment C5a): the hundred is FOLDED into the
lord's weekly moot. court_for sends a COMMONER's crime to 'hall' (the moot
of the lord of the case's county - murder included, the right of the
gallows) and a NOBLE's to 'shire'. Hall cases are doomed ONLY at a moot
sitting: the lord's own (db/moot_session.py, a scene) or an NPC lord's (the
same keyed dice as arithmetic, from the daily pass). doom_at_sitting is the
one judging die. The shire pass is unchanged.
"""
import datetime
import json
import math
import zlib

from db import justice_model as jm
from db import pass_memo
from db import purse


# ---------------------------------------------------------------------------
# Schema (lazy, idempotent — the finance_engine._ALTERS pattern)
# ---------------------------------------------------------------------------

_ALTERS = [
    "ALTER TABLE GameState ADD justice_state STRING DEFAULT ''",
    # Court gaol terms are durable truth on the soul (M1): the drama
    # engine's event-window staging evaporates past its scan horizon, so
    # long terms need a column and a real release moment.
    "ALTER TABLE Character ADD gaoled_until_day INT64 DEFAULT 0",
    # M3: doomed guilty twice = oath-barred before the moot.
    "ALTER TABLE Character ADD oft_guilty INT64 DEFAULT 0",
    # M5: the wolf's head — anyone may kill an outlaw; the shire declares,
    # a pardon fee inlaws.
    "ALTER TABLE Character ADD outlawed BOOLEAN DEFAULT false",
    "ALTER TABLE Character ADD outlawed_day INT64 DEFAULT 0",
    # C9: the stocks open on the clock (db/punishments.py), in game minutes.
    "ALTER TABLE Character ADD stocks_until_min INT64 DEFAULT 0",
]

_NODE_CREATES = [
    # One node per CASE: id is deterministic ("case_<event_id>") so a
    # replayed exposure converges on the same case. detail = JSON (evidence
    # refs, the doom spoken, oath math later). court: hall (the lord's moot) | shire.
    "CREATE NODE TABLE CaseNode (id STRING, state STRING, crime STRING, "
    "accused_id STRING, accuser_id STRING, victim_id STRING, "
    "fort_id STRING, county_id STRING, court STRING, event_id STRING, "
    "minted_minute INT64, day INT64, detail STRING, PRIMARY KEY (id))",
    # Installment debts (M1): a ceorl cannot pay £10 at once. Serviced on
    # the month's first day by the justice sweep; deleted when cleared.
    "CREATE REL TABLE OWES_DEBT (FROM Character TO Character, "
    "pence INT64, case_id STRING, kind STRING, opened_day INT64)",
]

_configured = {"done": False}


def configure(conn):
    if conn.__dict__.get("_sov_ddl_justice_engine"):
        return
    ensure_schema(conn)
    _configured["done"] = True


# After _NODE_CREATES: columns on CaseNode itself. deed_id = the Deed the case
# is about (Crimes & Punishment C1, db/deeds.record_case); mint_case writes it
# in the CREATE map (Kuzu law 10), so it must exist wherever mint_case runs.
_CASE_ALTERS = [
    "ALTER TABLE CaseNode ADD deed_id STRING DEFAULT ''",
    # cases C5d: the lord's own case board (db/case_board.py), small JSON; never in `detail`
    "ALTER TABLE CaseNode ADD board STRING DEFAULT ''",
]


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_justice_engine"):
        return
    for stmt in _ALTERS + _NODE_CREATES + _CASE_ALTERS:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    conn.__dict__["_sov_ddl_justice_engine"] = True


# ---------------------------------------------------------------------------
# Small helpers (one-per-module h01 discipline)
# ---------------------------------------------------------------------------

def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _load_state(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.justice_state")
    try:
        return json.loads(row[0]) if row and row[0] else {}
    except Exception:
        return {}


def _save_state(conn, state):
    conn.execute("MATCH (g:GameState) SET g.justice_state = $s",
                 {"s": json.dumps(state)})


def county_of(conn, fort_id, room_id=""):
    """The county that contains this fort/settlement ('' when unplaced).
    When `fort_id` is empty and `room_id` is given (camp / column / deck /
    wild), resolves via location_chain.county_of_location."""
    if not fort_id:
        if room_id:
            from db import location_chain
            return location_chain.county_of_location(conn, room_id) or ""
        return ""
    row = _one(conn,
               "MATCH (county:LocationNode)-[:CONTAINS]->"
               "(f:LocationNode {id: $fid}) "
               "WHERE county.type = 'County' RETURN county.id",
               {"fid": fort_id})
    if row:
        return row[0]
    row = _one(conn,
               "MATCH (county:LocationNode)-[:CONTAINS]->"
               "(f:LocationNode {id: $fid}) RETURN county.id",
               {"fid": fort_id})
    return row[0] if row else ""


# ---------------------------------------------------------------------------
# The one mint choke point
# ---------------------------------------------------------------------------

def mint_case(conn, event_id, crime, accused_id, accuser_id="",
              victim_id="", fort_id="", county_id="", minted_minute=0,
              detail=None, court=None, state="grievance", deed_id=""):
    """Mint (or find) THE case for a crime event. Keyed id — a replayed
    exposure lands on the same node; check-before-create, never a dupe.
    An unidentified culprit (accused_id == '') mints straight to 'moot':
    the record stands, but no court dooms a description.
    state='inquiry' (CASES C1, open_inquiry): nobody is charged, `crime` may
    be an occurrence kind no court names, and the court is routed only when a
    suspect is charged (charge_from_inquiry)."""
    inquiry = state == "inquiry"
    spec = jm.spec_or_none(crime)
    if spec is None and not (inquiry and crime):
        print(f"[justice] refused to mint unknown crime '{crime}'")
        return None
    configure(conn)  # lazy — the ledger works on worlds that never booted
    if inquiry:
        court = ""
    elif not court or court == "hundred":
        # the ONE routing rule (the hundred is retired as a court)
        court = court_for(conn, accused_id, crime, deed_id=deed_id or "",
                          county_id=county_id or "")
    case_id = f"case_{event_id}"
    if _one(conn, "MATCH (k:CaseNode {id: $id}) RETURN k.id",
            {"id": case_id}):
        try:
            from db import deeds
            deeds.record_case(conn, case_id, crime, accused_id=accused_id or "",
                              victim_id=victim_id or "", fort_id=fort_id or "",
                              county_id=county_id or "", minute=minted_minute,
                              deed_id=deed_id or "")
        except Exception as exc:
            print(f"[deeds] case deed skipped: {exc}")
        return case_id
    if not accused_id and not inquiry:
        state = "moot"
    if deed_id:
        # crime-flow C1: ONE case per deed - a standing case on it (an inquiry, a grievance, a
        # lapsed or unanswered matter) is reused or promoted, never a `case_<event>` beside it.
        # A plot secret keeps one case per exposed doer; a case against someone else stands apart.
        kept = _case_on_deed(conn, deed_id, accused_id or "")
        if kept:
            _promote_onto(conn, kept, state, crime, accused_id, accuser_id, victim_id, court, detail)
            try:
                from db import deeds
                deeds.record_case(conn, kept["id"], crime, accused_id=accused_id or "",
                                  victim_id=victim_id or "", fort_id=fort_id or "",
                                  county_id=county_id or "", minute=minted_minute,
                                  deed_id=deed_id or "")
            except Exception as exc:
                print(f"[deeds] case deed skipped: {exc}")
            return kept["id"]
    conn.execute(
        "CREATE (k:CaseNode {id: $id, state: $state, crime: $crime, "
        "accused_id: $acc, accuser_id: $accuser, victim_id: $vic, "
        "fort_id: $fort, county_id: $county, court: $court, "
        "event_id: $ev, minted_minute: $m, day: $day, detail: $detail, "
        "deed_id: $deed})",
        {"id": case_id, "state": state, "crime": crime, "deed": deed_id or "",
         "acc": accused_id or "", "accuser": accuser_id or "",
         "vic": victim_id or "", "fort": fort_id or "",
         "county": county_id or "", "court": court,
         "ev": event_id, "m": int(minted_minute),
         "day": int(minted_minute) // 1440,
         "detail": json.dumps(detail or {})})
    try:
        from db import deeds
        deeds.record_case(conn, case_id, crime, accused_id=accused_id or "",
                          victim_id=victim_id or "", fort_id=fort_id or "",
                          county_id=county_id or "", minute=minted_minute,
                          deed_id=deed_id or "")
    except Exception as exc:
        print(f"[deeds] case deed skipped: {exc}")
    return case_id



def _case_on_deed(conn, deed_id, accused_id):
    """The standing case on a deed that a new mint should join (crime-flow C1), or None: not for a
    plot secret (one case per exposed doer), not one folded away, not one charging another soul."""
    try:
        from db import deeds
        d = deeds.get(conn, deed_id) or {}
        if (d.get("kind") or "") in deeds._PLOT_SECRET_KINDS:
            return None
    except Exception as exc:
        print(f"[justice] deed case lookup skipped: {exc}")
        return None
    for (kid,) in _rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id ORDER BY k.id",
                        {"d": deed_id}):
        kase = case_of(conn, kid)
        if not kase or (kase.get("detail_obj") or {}).get("merged_into"):
            continue
        # FR8a (review coverage 3): an inquiry that ended in acquittal reopens first, as open_inquiry
        # does (reopen_inquiry), so a new charge walks it on instead of landing on the settled row
        if kase.get("state") == "settled" and reopen_inquiry(conn, kid):
            kase = case_of(conn, kid) or kase
        # ...and one closed with no one charged (an inquiry closed "no fault") is STILL the deed's one
        # case (FR11c K4: never a second CaseNode beside it): _promote_onto walks it on in place
        if (kase.get("accused_id") or "") in ("", accused_id):
            return kase
    return None


def _no_fault_closed(kase):
    """An inquiry closed "no fault" with no one charged (settled, accused '', doom no_fault)."""
    det = (kase or {}).get("detail_obj") or {}
    return bool(kase) and kase.get("state") == "settled" and not (kase.get("accused_id") or "") and (
        det.get("doom") or {}).get("kind") == "no_fault"


def _archive_closure(det):
    """FR11c K4: a "no fault" closure walked on (a charge, a press, a reopened inquiry) is kept in
    detail.prior_closures and its doom / closed popped - the SAME case goes on (one case per deed)."""
    det.setdefault("prior_closures", []).append(
        {"doom": det.get("doom") or {}, "closed": det.get("closed") or {}})
    for k in ("doom", "doom_applied", "closed"):
        det.pop(k, None)


def _promote_onto(conn, kase, state, crime, accused_id, accuser_id, victim_id, court, detail):
    """Walk the deed's standing case on to the minted state when that is a step forward: an
    inquiry, a lapsed or an unanswered moot (no doom) takes a charge or a grievance; a grievance
    takes a charge. Its own detail (inquiry, lord_told, acquittals...) is kept; the new keys join."""
    det = kase.get("detail_obj") or {}
    cur = kase["state"]
    if state in ("inquiry", "moot"):
        return False
    if _no_fault_closed(kase):          # FR11c K4: the closed inquiry takes the charge in place
        _archive_closure(det)
        cur = "inquiry"
    elif det.get("doom"):
        return False
    if not (cur in ("inquiry", "lapsed", "moot") or (cur == "grievance" and state != "grievance")):
        return False
    for k, v in (detail or {}).items():
        det.setdefault(k, v)
    det.pop("closed", None)
    _set_case(conn, kase["id"], state=state, crime=crime, accused_id=accused_id or "",
              accuser_id=accuser_id or kase.get("accuser_id") or "",
              victim_id=victim_id or kase.get("victim_id") or "", court=court or "",
              detail=json.dumps(det))
    print(f"[justice] case {kase['id']} walks {cur} -> {state} (one case per deed)")
    return True

def case_of(conn, case_id):
    row = _one(conn,
               "MATCH (k:CaseNode {id: $id}) RETURN k.id, k.state, k.crime, "
               "k.accused_id, k.accuser_id, k.victim_id, k.fort_id, "
               "k.county_id, k.court, k.event_id, k.minted_minute, k.detail, "
               "coalesce(k.deed_id, '')",
               {"id": case_id})
    if not row:
        return None
    keys = ("id", "state", "crime", "accused_id", "accuser_id", "victim_id",
            "fort_id", "county_id", "court", "event_id", "minted_minute",
            "detail", "deed_id")
    case = dict(zip(keys, row))
    try:
        case["detail_obj"] = json.loads(case["detail"] or "{}") or {}
    except Exception:
        case["detail_obj"] = {}
    return case


# ---------------------------------------------------------------------------
# Told before tried (user, 2026-10-19): a case on the lord's ground is
# INVISIBLE to him — his docket, his Moot Roll, his sitting, the doom chips —
# until someone has told him of it. The page's daily word (db/daily_word.py)
# carries new cases to him; word.py marks them told when it is spoken or read.
# ---------------------------------------------------------------------------

# An untold case that has waited this long is doomed by the court that sits
# without him: the court does not hold a thief for ever on an unread word.
UNTOLD_GRACE_MIN = 14 * 1440


def _player_cid(conn):
    from db import word
    return word.player_id(conn) or ""


_told_armed = {}


def told_rule_armed(conn):
    """The rule holds from the world's seed on (daily_word.seed_told stamps
    every case open at that moment told, once). Before it every case counts
    as told - the same answer the seed gives - so a world, or a probe, the
    daily word has never run in keeps its old docket."""
    if _told_armed.get(id(conn)):
        return True
    try:
        from db import matters as mt
        armed = bool(mt.load_matters_state(conn).get("told_seeded"))
    except Exception as exc:
        print(f"[justice] told-rule test skipped: {exc}")
        return False
    if armed:
        _told_armed[id(conn)] = True
    return armed


def lord_told(conn, pid, case):
    """Has the lord heard of this case? He has when it is against him, when
    word of it reached him (detail.lord_told), or when he knows its deed by
    any road (deeds.via_of: saw it, was told, or pressed it himself). Being
    its victim, or the accuser a law names for him (finance_policy's unrest
    thefts), is NOT being told: a theft of his caught in another room waits
    for the word like any other."""
    if not case or not pid:
        return False
    if not told_rule_armed(conn):
        return True
    if case.get("accused_id") == pid:
        return True
    det = case.get("detail_obj")
    if det is None:
        try:
            det = json.loads(case.get("detail") or "{}") or {}
        except Exception:
            det = {}
    if det.get("lord_told"):
        return True
    did = case.get("deed_id") or ""
    if not did:
        row = _one(conn, "MATCH (k:CaseNode {id: $id}) RETURN k.deed_id",
                   {"id": case.get("id")})
        did = (row[0] if row else "") or ""
    if did:
        try:
            from db import deeds
            if deeds.via_of(conn, pid, did):
                return True
        except Exception as exc:
            print(f"[justice] lord_told deed test skipped: {exc}")
    return False


def mark_lord_told(conn, case_id, minute):
    """Word of this case has reached the lord (spoken, or a letter read)."""
    case = case_of(conn, case_id)
    if not case:
        return False
    det = case.get("detail_obj") or {}
    if det.get("lord_told"):
        return True
    det["lord_told"] = int(minute)
    case["detail_obj"] = det
    _save_case_detail(conn, case)
    print(f"[justice] the lord is told of case {case_id}")
    try:        # the docket shows a brought matter at once
        from db import matters
        matters.bump_epoch()
    except Exception as exc:
        print(f"[justice] docket epoch skipped: {exc}")
    return True


def chancellor_intake(conn, pid, now_min):
    """The lord's chancellor takes the hall cases that touch neither the lord,
    his kin nor his council (user, 2026-11-04: 'send it to the chancellor, let
    him deal with it, and if he thinks it's worthy of the moot, he can send it
    there'). For each open hall case in state 'accused' in a county the player
    holds, not told to the lord, none of whose people are of his close circle
    (bearer.close_circle): stamp detail.chancellor_took (the minute) and
    detail.chancellor_cid once. The page then does not carry it
    (daily_word.pass_), the Moot Roll lists it (lord_view_ok) and moot_split
    reads out the petty ones. ONLY hall/accused: shire (bound_over), church and
    grievance cases keep their old path. With no living chancellor seated nothing
    is stamped (the page carries them as before). Cheap and idempotent: it reads
    the ids and the detail text in one query and loads a case only when it may
    still need the stamp. Returns the number stamped."""
    if not pid:
        return 0
    try:
        from db import recognition
        counties = sorted(recognition.seat_counties(conn, pid) or ())
    except Exception as exc:
        print(f"[justice] chancellor intake: counties unread: {exc}")
        return 0
    counties = [c for c in counties if c]
    if not counties:
        return 0
    rows = [r for r in _rows(
        conn, "MATCH (k:CaseNode) WHERE k.court = 'hall' AND k.state = 'accused' "
              "AND k.county_id IN $c AND k.accused_id <> '' "
              "RETURN k.id, k.detail ORDER BY k.id", {"c": counties})
        if "chancellor_took" not in (r[1] or "")]
    if not rows:
        return 0
    try:
        from db import officer_missions
        chancellor = officer_missions.seat_holder(conn, pid, "chancellor")
    except Exception as exc:
        print(f"[justice] chancellor intake: seat unread: {exc}")
        return 0
    if not chancellor:
        return 0              # nobody to take it: the page carries it as today
    from db import bearer
    circle = bearer.close_circle(conn, pid)
    n = 0
    for kid, _det in rows:
        case = case_of(conn, kid)
        if not case or (case.get("detail_obj") or {}).get("chancellor_took"):
            continue
        if not _county_lord_is_player(conn, case.get("county_id")):
            continue
        if lord_told(conn, pid, case):
            continue
        cast = {case.get("accused_id"), case.get("accuser_id"),
                case.get("victim_id")} - {None, ""}
        # A MARKET crime names the lord as accuser and victim only because
        # the market's peace is his (market_crimes.MARKET_CRIMES): a stranger
        # forestalling at the fair is the chancellor's business, not a wrong
        # done to the lord (Argon on bf1104c).
        try:
            from db import market_crimes as _mc
            if case.get("crime") in _mc.MARKET_CRIMES \
                    and case.get("accused_id") != pid:
                cast.discard(pid)
        except Exception as exc:
            print(f"[justice] market-crime test skipped: {exc}")
        if cast & circle:
            continue
        det = case.get("detail_obj")
        if not isinstance(det, dict):
            det = {}
            case["detail_obj"] = det
        det["chancellor_took"] = int(now_min or 0) or 1
        det["chancellor_cid"] = chancellor
        _save_case_detail(conn, case)
        n += 1
        print(f"[justice] the chancellor takes case {case['id']}")
    return n


def _county_lord_is_player(conn, county_id):
    """True when the county's own lord is the player (False otherwise; a county
    that cannot be read answers False so nothing is taken from another's court)."""
    try:
        return bool(_county_lord(conn, county_id)[2])
    except Exception:
        return False


def lord_view_ok(conn, case, pid=None, now_min=None, grace_min=None):
    """The lord's-eye gate for one case of HIS ground. With grace_min, an
    untold case minted longer ago than that passes too (the court that sits
    without him)."""
    pid = pid if pid is not None else _player_cid(conn)
    if lord_told(conn, pid, case):
        return True
    det = (case or {}).get("detail_obj") or {}
    if det.get("chancellor_took"):
        return True        # it reaches the Moot Roll through his chancellor, not a walk-up
    if grace_min is not None and now_min is not None:
        return int(now_min) - int(case.get("minted_minute") or 0) >= grace_min
    return False


def open_cases(conn, fort_id=None, county_id=None, _where=None):
    """Cases still walking the spine (not settled, not moot). An 'inquiry'
    (nobody charged) is NOT listed: every court reader and the midnight
    _moot_sweep walk this list (CASES C1 gates 5-6); open_inquiries lists those."""
    where = _where or "k.state IN ['grievance', 'accused', 'bound_over', 'tried']"
    params = {}
    if fort_id:
        where += " AND k.fort_id = $fort"
        params["fort"] = fort_id
    if county_id:
        where += " AND k.county_id = $county"
        params["county"] = county_id
    out = []
    for row in _rows(conn,
                     f"MATCH (k:CaseNode) WHERE {where} RETURN k.id "
                     f"ORDER BY k.minted_minute, k.id", params):
        case = case_of(conn, row[0])
        if case:
            out.append(case)
    return out


def _set_case(conn, case_id, **props):
    sets = ", ".join(f"k.{k} = ${k}" for k in props)
    params = dict(props)
    params["id"] = case_id
    conn.execute(f"MATCH (k:CaseNode {{id: $id}}) SET {sets}", params)


def _save_case_detail(conn, case):
    _set_case(conn, case["id"], detail=json.dumps(case.get("detail_obj")
                                                  or {}))


# ---------------------------------------------------------------------------
# THE INQUIRY (CASES C1, plan §2.1 / §4f): a case opened on one occurrence
# (or a claim deed) with nobody charged. One occurrence = one case: the same
# CaseNode walks inquiry -> accused -> ... and an acquittal brings it back.
# detail['inquiry'] = {of: its own crime/kind, by: who opened it,
# investigator, minute}; detail['acquittals'] = [{cid, crime, doom, by, day}].
# ---------------------------------------------------------------------------

CHARGED_STATES = ("accused", "bound_over", "tried")
ACQUITTAL_KINDS = ("acquitted", "acquitted_by_oath", "ordeal_clean")
# what an inquiry keeps when a charge is withdrawn or acquitted (the rest -
# witnesses, oaths, summons - belonged to that charge); later phases add keys
INQUIRY_KEEP = ("inquiry", "acquittals", "prior_closures", "lord_told", "bind_paid", "thin_bound", "found",
                "ledger_ids", "asked", "cover",
                # an exposed lie and who cracked survive an acquittal's reopening (C5g-1 review):
                # a cracked maker is still a known liar when the matter is looked into again
                "exposed", "cracked",
                # a witness who agreed to swear (cases C5g-2a) stays sworn through a withdrawn charge
                "sworn",
                # the accused's retraction of a confession torture drew is rolled once, per accused
                # (C6c review): a reopened inquiry must not re-roll it
                "coerced_recant",
                # C8: the cold mark and the day the case was last worked outlive a reopening
                "touched", "cold_since",
                # Crime Depth §2B/§2D: cover-up, planting, burial & poison clues survive inquiry reopen
                "planted", "frame_exposed", "cover_lead", "bribed_officer", "trail_uncovered",
                "burial_judged", "burial_escalated", "sheriff_inquiry", "poison_clues")
CLOSE_STATES = {"no_fault": "settled", "culprit_dead": "moot",
                "withdrawn": "lapsed"}
# Binding over costs at once (§4f.7): the accused's and his kin's regard for
# whoever charged him, acquitted or not.
BIND_COST = {"accused": (-12, -10), "kin": (-6, -4)}   # (OPINION_OF, TRUST_OF)
BIND_KIN_CAP = 8


# What an investigator FOUND (cases C5a-1, plan 10d R4): compact entries
# {k: kind, c: cids (<=4), r: ref, by: the officer, d: day}, detail["found"], and the record's
# ledger ids detail["ledger_ids"] (kept from pruning). Kept small: a detail is one string in a
# Kuzu row and must stay far under the 1.5 KB wedge line.
FOUND_CAP = 10
FOUND_CIDS = 4
LEDGER_IDS_CAP = 6
DETAIL_MAX_BYTES = 1400


def _fit_detail(det):
    """Trim a case detail (in place) to <= DETAIL_MAX_BYTES: the lord's `asked` list goes first,
    oldest first, then the oldest non-suspect `found` (a detail is one Kuzu string and must stay far
    under the 1.5 KB wedge line). Pure. -> det."""
    def size():
        return len(json.dumps(det).encode("utf-8"))
    while size() > DETAIL_MAX_BYTES:
        if "poison_clues" in det:
            det.pop("poison_clues", None)
            continue
        if isinstance(det.get("asked"), list) and det["asked"]:
            det["asked"].pop(0)
            if not det["asked"]:
                det.pop("asked")
            continue
        found = det.get("found")
        if isinstance(found, list):
            i = next((n for n, f in enumerate(found)
                      if isinstance(f, dict) and f.get("k") != "suspect"), None)
            if i is not None:
                del found[i]
                if not found:
                    det.pop("found")
                continue
        break
    return det


def _found_key(f):
    # one conclusion per officer: a later suspect replaces his earlier one
    k = f.get("k")
    return ("suspect", f.get("by"), "") if k == "suspect" else (k, f.get("by"), f.get("r"))


def add_findings(conn, case_id, items, ledger_ids=()):
    """Fold findings into the case's detail (auto-commit; never call inside a transaction).
    Deduped by (kind, by, ref) - a re-found entry replaces the old; `found` capped FOUND_CAP and
    the whole detail kept <= DETAIL_MAX_BYTES by dropping the oldest non-suspect findings (then
    oldest ledger ids, then the oldest suspects). -> True when written."""
    case = case_of(conn, case_id) if case_id else None
    if not case:
        return False
    det = case.get("detail_obj") or {}
    found = [f for f in (det.get("found") or []) if isinstance(f, dict)]
    for it in items or ():
        e = {"k": str(it.get("k") or ""), "c": [str(c) for c in (it.get("c") or ())][:FOUND_CIDS],
             "r": str(it.get("r") or ""), "by": str(it.get("by") or ""), "d": int(it.get("d") or 0)}
        if it.get("t"):
            e["t"] = str(it["t"])[:40]
        if not e["k"]:
            continue
        key = _found_key(e)
        found = [f for f in found if _found_key(f) != key]
        found.append(e)
    leds = list(det.get("ledger_ids") or [])
    for i in ledger_ids or ():
        if i and i not in leds:
            leds.append(str(i))
    det["ledger_ids"] = leds[-LEDGER_IDS_CAP:]
    if not det["ledger_ids"]:
        det.pop("ledger_ids")
    _warm(det, max([int(it.get("d") or 0) for it in items or ()] + [0]) or None, conn)     # C8: a new finding warms a cold case

    def drop_oldest(pred):
        for i, f in enumerate(found):
            if pred(f):
                del found[i]
                return True
        return False

    def fits():
        det["found"] = found
        return len(json.dumps(det).encode("utf-8")) <= DETAIL_MAX_BYTES

    while len(found) > FOUND_CAP and (drop_oldest(lambda f: f["k"] != "suspect")
                                      or drop_oldest(lambda f: True)):
        pass
    while not fits():
        # the lord's asked list is the cheapest thing to lose (C5b): it goes first, oldest first
        if isinstance(det.get("asked"), list) and det["asked"]:
            det["asked"].pop(0)
            if not det["asked"]:
                det.pop("asked")
            continue
        if drop_oldest(lambda f: f["k"] != "suspect"):
            continue
        if det.get("ledger_ids"):
            det["ledger_ids"].pop(0)
            if not det["ledger_ids"]:
                det.pop("ledger_ids")
            continue
        if not drop_oldest(lambda f: True):
            break
    det["found"] = found
    if not found:
        det.pop("found")
    _set_case(conn, case_id, detail=json.dumps(det))
    return True


COLD_DAYS = 60       # CASES C8: an inquiry nobody has worked this long goes cold
GRIEVANCE_WARN_DAYS = 4     # deeds book P9: word comes this many days before a grievance lapses
COLD_WORD_DAYS = 14         # ...and word that an inquiry went cold is news for this long, then moot


def _warm(det, day=None, conn=None):
    """The case was touched today (a finding, a question, a new witness): stamp detail.touched and
    lift a cold mark. Mutates `det` only; the caller writes it."""
    if not day and conn is not None:
        try:
            from db import deeds
            day = int(deeds._now(conn)) // 1440
        except Exception:
            day = 0
    if day:
        det["touched"] = max(int(det.get("touched") or 0), int(day))
    det.pop("cold_since", None)


def _write_cold_detail(conn, case_id, det):
    """Write a detail touched by the cold/warm marks: fitted first, and SKIPPED (logged) when it
    would still exceed DETAIL_MAX_BYTES (a detail is one Kuzu string; the wedge line is 1.5 KB).
    -> True when written."""
    _fit_detail(det)
    raw = json.dumps(det)
    if len(raw.encode("utf-8")) > DETAIL_MAX_BYTES:
        print(f"[justice] cold/warm mark on {case_id} skipped: detail over {DETAIL_MAX_BYTES} bytes")
        return False
    _set_case(conn, case_id, detail=raw)
    return True


def warm_case(conn, case_id, day=None):
    """A new piece of knowledge reached the case (deeds.learn hook): lift its cold mark. Auto-commit,
    fail-soft. -> True when the mark was lifted."""
    case = case_of(conn, case_id) if case_id else None
    if not case or case["state"] != "inquiry":
        return False
    det = case.get("detail_obj") or {}
    if "cold_since" not in det:
        return False
    if day is None:
        from db import deeds
        day = int(deeds._now(conn)) // 1440
    _warm(det, day)
    return _write_cold_detail(conn, case_id, det)


def _cold_sweep(conn, d_ord, today_ord=None):
    """CASES C8: stamp detail.cold_since on an inquiry with no mission on it and no finding, testimony
    or question newer than COLD_DAYS (the newest of touched / found d / minted); lift it when touched.
    One bulk read of the inquiries; a running mission keeps its case warm. `today_ord`: the day the
    catch-up ends on (a going-cold found long ago in a jump sends no word: it is old news)."""
    inquiries = _rows(
        conn, "MATCH (k:CaseNode) WHERE k.state = 'inquiry' "
              "RETURN k.id, coalesce(k.minted_minute, 0), coalesce(k.detail, '') ORDER BY k.id")
    if not inquiries:
        return
    from db import officer_missions as om
    state = om._fe()._load_state(conn)
    running = {m.get("case_id") for m in om._missions(state)
               if m.get("state") in om.ACTIVE and m.get("case_id")}
    changed = False
    for cid, minted, raw in inquiries:
        try:
            det = json.loads(raw or "{}") or {}
            if not isinstance(det, dict):
                continue
            last = max([int(minted or 0) // 1440, int(det.get("touched") or 0)]
                       + [int(f.get("d") or 0) for f in (det.get("found") or ()) if isinstance(f, dict)])
            if cid in running:
                if "cold_since" in det or int(det.get("touched") or 0) < int(d_ord):
                    det.pop("cold_since", None)
                    det["touched"] = int(d_ord)
                    if _write_cold_detail(conn, cid, det):
                        changed = True
            elif "cold_since" in det:
                if last > int(det["cold_since"] or 0):
                    det.pop("cold_since", None)
                    if _write_cold_detail(conn, cid, det):
                        changed = True
            elif int(d_ord) - last >= COLD_DAYS:
                det["cold_since"] = int(d_ord)
                if _write_cold_detail(conn, cid, det):
                    changed = True
                    try:
                        if today_ord is None or int(today_ord) - int(d_ord) <= COLD_WORD_DAYS:
                            _word_inquiry_cold(conn, cid, det, d_ord)
                    except Exception as exc:
                        print(f"[justice] cold word skipped: {exc}")
        except Exception as exc:
            print(f"[justice] cold sweep skipped {cid}: {exc}")
    if changed:
        try:
            from db import matters
            matters.bump_epoch()
        except Exception:
            pass


def _case_what(case):
    crime = str(case.get("crime") or "").strip()
    w = (jm.case_word(crime) if jm.spec_or_none(crime)
         else (crime.replace("_", " ") or "matter"))
    return w if w.lower().startswith(("a ", "an ", "the ")) else f"the {w}"


def _lord_knows_accused(conn, pid, case):
    """May a word about this CASE, naming its accused, be brought to the lord? Only when he was told of
    the case (`detail.lord_told`) or brought it himself - the rule cases_api._known_row keeps for a
    grievance. Narrower than lord_told on purpose (Neon + Carbon, 11-26): lord_told is true whenever he
    holds the DEED, even with an unknown doer, and holding a deed is not knowing that someone has a
    grievance over it before the court."""
    det = case.get("detail_obj") or {}
    return bool(det.get("lord_told")) or (bool(pid) and case.get("accuser_id") == pid)


def word_own_cause(conn, case, judge_cid):
    """Deeds book: a judge who is the ACCUSED of a case did not doom it (moot_session._hold_own_cause).
    The lord is sent word ONCE that it waits on him, by an officer who is not that judge - but only of
    a case whose accused he already knows (no word otherwise: it waits, and the daily word may yet tell
    him of the case)."""
    pid = _player_cid(conn)
    if not pid or not case or judge_cid == pid:
        return
    if not _county_lord_is_player(conn, case.get("county_id")):
        return
    if not _lord_knows_accused(conn, pid, case):
        return
    from db import officer_missions as om
    bearer = ""
    for role in ("steward", "marshal", "spymaster", "chancellor"):
        cand = om.seat_holder(conn, pid, role)
        if cand and cand not in (pid, judge_cid) and not _dead(conn, cand):
            bearer = cand
            break
    if not bearer:
        return
    import dialogue_dynamic_ext as ddx
    from db import word
    sent = ddx.fill(ddx.DYN_OWN_CAUSE_HELD, accused=word.tok(judge_cid), what=_case_what(case))
    origin = (word.seat_of(conn, pid) or om._fort_of(conn, bearer)
              or case.get("fort_id") or case.get("county_id") or "")
    # at_minute: the word's id is hashed from kind, subjects, time and sentence. Without a time, a SECOND
    # case against the same judge over the same kind of wrong reused the first word and was never told.
    from db import drama_engine as de
    word.send_word(conn, facts=[sent], subjects=[judge_cid], origin_id=origin,
                   scope=word.HOUSEHOLD, kind="own_cause_held", bearer=bearer,
                   at_minute=int(de.now_abs(conn) or 0) or None)


def _word_inquiry_cold(conn, case_id, det, d_ord=None):
    pid = _player_cid(conn)
    if not pid:
        return
    case = case_of(conn, case_id)
    if not case or case.get("state") != "inquiry":
        return
    det = det if isinstance(det, dict) else (case.get("detail_obj") or {})
    inq_by = (det.get("inquiry") or {}).get("by")
    if not (inq_by == pid
            or (det.get("lord_told")
                and _county_lord_is_player(conn, case.get("county_id")))):
        return
    victim = case.get("victim_id") or ""
    from db import officer_missions as om
    bearer = ""
    for role in ("spymaster", "steward"):
        cand = om.seat_holder(conn, pid, role)
        if cand and cand not in (pid, victim) and not _dead(conn, cand):
            bearer = cand
            break
    if not bearer:
        return
    import dialogue_dynamic_ext as ddx
    from db import word
    what = _case_what(case)
    if victim and victim != pid:
        sent = ddx.fill(ddx.DYN_INQUIRY_WENT_COLD_VICTIM,
                        what=what, victim=word.tok(victim))
    else:
        sent = ddx.fill(ddx.DYN_INQUIRY_WENT_COLD, what=what)
    origin = (word.seat_of(conn, pid) or om._fort_of(conn, bearer)
              or case.get("fort_id") or case.get("county_id") or "")
    word.send_word(conn, facts=[sent],
                   subjects=[victim] if victim and victim != pid else [],
                   origin_id=origin, scope=word.HOUSEHOLD,
                   kind="inquiry_cold", bearer=bearer,
                   at_minute=(int(d_ord) * 1440 if d_ord is not None else None),    # its own id per day
                   until=((int(d_ord) + COLD_WORD_DAYS) * 1440 if d_ord is not None else None))


def _no(reason, case_id=""):
    return {"ok": False, "reason": reason, "case_id": case_id}


ASKED_CAP = 12


def note_asked(conn, case_id, cid):
    """The lord asked this soul what he knows of the case (cases C5b): he joins detail.asked
    (capped ASKED_CAP, deduped), so case_trail shows him the matter. Auto-commit; never call inside
    a transaction. The detail stays <= DETAIL_MAX_BYTES (the oldest asked drop first; if it still
    will not fit nothing is written). -> True when he is on the list."""
    case = case_of(conn, case_id) if case_id and cid else None
    if not case:
        return False
    det = case.get("detail_obj") or {}
    asked = [str(a) for a in (det.get("asked") or []) if isinstance(a, str) and a != cid]
    asked.append(str(cid))
    asked = asked[-ASKED_CAP:]
    _warm(det, None, conn)              # C8: a question asked warms a cold case
    while True:
        det["asked"] = asked
        if len(json.dumps(det).encode("utf-8")) <= DETAIL_MAX_BYTES:
            break
        if len(asked) <= 1:
            return False
        asked = asked[1:]
    _set_case(conn, case_id, detail=json.dumps(det))
    return True


def open_inquiries(conn, fort_id=None, county_id=None):
    """The open inquiries (nobody charged), oldest first."""
    try:
        _reopen_acquitted(conn)      # a same-day acquittal is an inquiry again
    except Exception as exc:
        print(f"[justice] inquiry reopen skipped: {exc}")
    return open_cases(conn, fort_id, county_id, _where="k.state = 'inquiry'")


def _dead(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN coalesce(c.is_dead, false)", {"c": cid})
    return row is None or bool(row[0])


def open_case_for(conn, accused_id, crime, county_id="", exclude=""):
    """THE charged case standing against this soul on this charge in this
    county, or '' (§4f.2 dedupe: rumour ids are day-salted, so two tellings
    of one tale would otherwise open two cases)."""
    if not accused_id or not crime:
        return ""
    row = _one(conn, "MATCH (k:CaseNode) WHERE k.accused_id = $a AND k.crime = $c "
                     "AND k.county_id = $co AND k.state IN $st AND k.id <> $x "
                     "RETURN k.id ORDER BY k.minted_minute, k.id",
               {"a": accused_id, "c": crime, "co": county_id or "",
                "st": list(CHARGED_STATES), "x": exclude or ""})
    return row[0] if row else ""


def acquitted_of(conn, accused_id, crime, county_id=""):
    """Was this soul acquitted of this charge in this county - a settled
    acquittal, or one a reopened inquiry keeps (§4f.8: not re-tried without
    new evidence)?"""
    if not accused_id or not crime:
        return False
    for st, acc, kcrime, det_s in _rows(
            conn, "MATCH (k:CaseNode) WHERE k.county_id = $co AND "
                  "(k.accused_id = $a OR k.detail CONTAINS $a) "
                  "RETURN k.state, k.accused_id, k.crime, k.detail ORDER BY k.id",
            {"a": accused_id, "co": county_id or ""}):
        try:
            det = json.loads(det_s or "{}") or {}
        except (TypeError, ValueError):
            continue
        if st == "settled" and acc == accused_id and kcrime == crime and \
                (det.get("doom") or {}).get("kind") in ACQUITTAL_KINDS:
            return True
        if any(a.get("cid") == accused_id and a.get("crime") == crime
               for a in det.get("acquittals") or () if isinstance(a, dict)):
            return True
    return False


def _back_to_inquiry(conn, case, acquittal=None):
    """The charge is gone (withdrawn, or acquitted): the same case is an
    open inquiry again - nobody charged, no court, its own crime back."""
    det = case.get("detail_obj") or {}
    keep = {k: det[k] for k in INQUIRY_KEEP if k in det}
    inq = keep.get("inquiry") or {}
    if acquittal:
        keep["acquittals"] = list(keep.get("acquittals") or []) + [acquittal]
    _set_case(conn, case["id"], state="inquiry", accused_id="", court="",
              crime=inq.get("of") or case["crime"],
              accuser_id=inq.get("by") or "", detail=json.dumps(keep))
    if acquittal:
        # the deed is not "cleared by the court" while the inquiry lives, and
        # its former accuser may accuse another suspect (press is undone)
        did = case.get("deed_id") or ""
        if did:
            try:
                from db import deeds
                deeds.set_outcome(conn, did, "", absolved=False, absolved_by="")
                if case.get("accuser_id"):
                    deeds.unpress(conn, case["accuser_id"], did)
            except Exception as exc:
                print(f"[justice] reopened inquiry's deed not cleared: {exc}")


def reopen_inquiry(conn, case_id):
    """§2.1 gate 7: a charge born of an inquiry that ended in ACQUITTAL
    reopens the inquiry (the acquittal kept in detail.acquittals) instead of
    ending the matter. The daily pass sweeps these; the inquiry verbs call it
    first so the lord need not wait for midnight. Anything else: no-op."""
    case = case_of(conn, case_id) if case_id else None
    det = (case or {}).get("detail_obj") or {}
    doom = det.get("doom") or {}
    if not case or case["state"] != "settled" or not det.get("inquiry") \
            or doom.get("kind") not in ACQUITTAL_KINDS:
        return False
    _back_to_inquiry(conn, case, {
        "cid": case["accused_id"], "crime": case["crime"],
        "doom": doom.get("kind"), "by": doom.get("by") or "",
        "day": int(doom.get("day") or int(doom.get("minute") or 0) // 1440),
        "minute": int(doom.get("minute") or 0)})
    print(f"[justice] acquittal reopens inquiry {case_id}")
    return True


def _reopen_acquitted(conn):
    n = 0
    for (kid,) in _rows(conn, "MATCH (k:CaseNode) WHERE k.state = 'settled' "
                              "AND k.detail CONTAINS '\"inquiry\"' AND "
                              "(k.detail CONTAINS '\"kind\": \"acquitted' OR "
                              "k.detail CONTAINS '\"kind\": \"ordeal_clean\"') "
                              "RETURN k.id ORDER BY k.id"):
        n += int(reopen_inquiry(conn, kid))
    return n


def open_inquiry(conn, occurrence_or_claim_deed_id, investigator_cid="",
                 opened_by="", minute=None):
    """Open THE inquiry into a deed (an occurrence, a crime, a claim). The
    deed's standing case is reused, never doubled: an inquiry already open
    is returned (its investigator updated when one is named); an unpressed
    grievance, a lapsed case or an unanswered 'moot' becomes the inquiry; a
    charged or settled case refuses. -> {'ok','case_id','reason','existing'}"""
    from db import deeds
    did = occurrence_or_claim_deed_id or ""
    deed = deeds.get(conn, did) if did else None
    if not deed:
        return _no("no such deed")
    configure(conn)
    minute = int(deeds._now(conn) if minute is None else minute)
    crime = deeds.effective_crime_key(deed, fallback_kind=True)
    if not crime:
        return _no("the inquiry could not be opened")
    # every officer who takes the case stays in `investigators` (the latest is also `investigator`)
    inq = {"of": crime, "by": opened_by or "",
           "investigator": investigator_cid or "", "minute": minute,
           "investigators": [investigator_cid] if investigator_cid else []}
    row = _one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                     "RETURN k.id ORDER BY k.id", {"d": did})
    if row:
        reopen_inquiry(conn, row[0])      # an acquittal is an inquiry again, now
        kase = case_of(conn, row[0])
        det = kase.get("detail_obj") or {}
        if det.get("merged_into"):
            return _no("the matter was folded into another", kase["id"])
        if kase["state"] == "moot" and (
                kase.get("accused_id")
                or (det.get("closed") or {}).get("disposition") == "culprit_dead"):
            return _no("the culprit is beyond the doom of men", kase["id"])
        if kase["state"] == "inquiry":
            held = det.setdefault("inquiry", {})
            circle = list(held.get("investigators") or [])
            if held.get("investigator") and held["investigator"] not in circle:
                circle.insert(0, held["investigator"])        # an inquiry opened before the list
            if investigator_cid and investigator_cid not in circle:
                circle.append(investigator_cid)
            _was_cold = bool(investigator_cid) and "cold_since" in det
            if _was_cold:
                _warm(det, None, conn)      # C8: a man set on it warms it at once
            if investigator_cid and (held.get("investigator") != investigator_cid
                                     or held.get("investigators") != circle):
                held["investigator"] = investigator_cid
                held["investigators"] = circle
                _save_case_detail(conn, kase)
            elif _was_cold:
                _write_cold_detail(conn, kase["id"], det)
            return {"ok": True, "case_id": kase["id"], "reason": "", "existing": True}
        if _no_fault_closed(kase):
            # FR11c K4: an inquiry closed "no fault" is reopened - the same case, in place. One he
            # never heard ended (a covert NPC closure) must open like any other, or the refusal tells him;
            # one he knows was closed he may reopen too (new word came, or he thinks better of it).
            # FR13 E2: ANY opener (an auditor, a tale-bringer, an officer) - one case per deed - and
            # the officers who worked it before stay on its investigators
            _archive_closure(det)
            kase["state"] = "lapsed"
            old_inq = det.get("inquiry") or {}
            circle = list(old_inq.get("investigators") or [])
            if old_inq.get("investigator") and old_inq["investigator"] not in circle:
                circle.insert(0, old_inq["investigator"])
            for c in inq["investigators"]:
                if c not in circle:
                    circle.append(c)
            inq["investigators"] = circle
            if not inq["investigator"] and circle:
                inq["investigator"] = circle[-1]
        if kase["state"] not in ("grievance", "lapsed", "moot") or det.get("doom"):
            return _no("the matter already stands before a court, or is done",
                       kase["id"])
        det.pop("closed", None)
        det["inquiry"] = inq
        _warm(det, None, conn)              # C8: a reopened matter is worked from today
        if opened_by and _is_player_cid(conn, opened_by):
            det.setdefault("lord_told", minute or 1)
        _set_case(conn, kase["id"], state="inquiry", accused_id="", court="",
                  crime=crime, accuser_id=opened_by or "", detail=json.dumps(det))
        return {"ok": True, "case_id": kase["id"], "reason": "", "existing": True}
    det = {"inquiry": inq}
    if opened_by and _is_player_cid(conn, opened_by):
        det["lord_told"] = minute or 1
    case_id = mint_case(conn, f"inquiry_{did}", crime, "", accuser_id=opened_by,
                        victim_id=deed.get("victim_id") or "",
                        fort_id=deed.get("fort_id") or "",
                        county_id=deed.get("county_id") or "",
                        minted_minute=minute, detail=det, state="inquiry",
                        deed_id=did)
    if not case_id:
        return _no("the inquiry could not be opened")
    print(f"[justice] inquiry {case_id} opened by {opened_by or 'nobody'}")
    return {"ok": True, "case_id": case_id, "reason": "", "existing": False}


def _binding_cost(conn, accused, accuser):
    """§4f.7: being charged costs the accused's and his living kin's regard
    for the accuser at once (the existing opinion door, drama_engine._bump_edge).
    The player's own heart is never moved by rule. -> the cids moved."""
    if not accused or not accuser or accused == accuser:
        return []
    from db import drama_engine as de, kin
    kin_ids = set(kin.close_kin(conn, accused, include_self=False))
    kin_ids |= {r[0] for r in _rows(
        conn, "MATCH (x:Character {id: $c})-[:MARRIED_TO]-(y:Character) "
              "RETURN y.id", {"c": accused})}
    live = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
              "coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": sorted(kin_ids | {accused})})}
    who = [(accused, "accused")] + [
        (k, "kin") for k in sorted(kin_ids & live - {accuser, accused})][:BIND_KIN_CAP]
    out = []
    for cid, side in who:
        if cid not in live or _is_player_cid(conn, cid):
            continue
        op, tr = BIND_COST[side]
        try:
            de._bump_edge(conn, cid, accuser, "OPINION_OF", op)
            de._bump_edge(conn, cid, accuser, "TRUST_OF", tr)
            out.append(cid)
        except Exception as exc:
            print(f"[justice] binding cost for {cid} skipped: {exc}")
    return out


def pay_binding(conn, case_id, accused, accuser):
    """_binding_cost, paid ONCE per (accused, accuser) on a case (the latch in
    detail.bind_paid survives a withdraw and a re-charge). Never raises."""
    try:
        case = case_of(conn, case_id) if case_id else None
        if not case or not accused or not accuser:
            return []
        det = case.get("detail_obj") or {}
        key = f"{accused}|{accuser}"
        if key in (det.get("bind_paid") or []):
            return []
        det["bind_paid"] = list(det.get("bind_paid") or []) + [key]
        _set_case(conn, case_id, detail=json.dumps(det))
        return _binding_cost(conn, accused, accuser)
    except Exception as exc:
        print(f"[justice] binding cost for {case_id} skipped: {exc}")
        return []


def fold_into(conn, src_id, dup_id, witnesses=None, charged=False):
    """§4f.2: a matter folded into the case already standing is closed, not
    left open beside it: lapsed, detail.merged_into, its witnesses carried
    over to the standing case. `charged`: the src may stand CHARGED - a
    pressed TALE folding into the REAL case on the same charge (C5g-1, §10f
    6); a settled case never folds. Never raises."""
    try:
        from db import deeds
        src = case_of(conn, src_id) if src_id else None
        dup = case_of(conn, dup_id) if dup_id else None
        if not src or not dup or src_id == dup_id or src["state"] == "settled" \
                or (src["state"] in CHARGED_STATES and not charged):
            return
        # a charged tale already doomed, or called to a sitting, is before a court: it never folds
        if src["state"] in CHARGED_STATES and (
                (src.get("detail_obj") or {}).get("doom_applied") or _sitting_holds(conn, src_id)):
            return
        sdet = src.get("detail_obj") or {}
        ddet = dup.get("detail_obj") or {}
        deeds._merge_witnesses(ddet, list(sdet.get("witnesses") or []) + list(witnesses or []))
        if charged:
            # the tale's canvassing and binding-over stand on the real case (no second BIND_COST)
            for k in ("bind_paid", "thin_bound", "oaths_sworn", "oaths_refused"):
                if sdet.get(k):
                    ddet[k] = list(dict.fromkeys(list(ddet.get(k) or []) + list(sdet[k])))
        _fit_detail(ddet)
        _set_case(conn, dup_id, detail=json.dumps(ddet))
        sdet["merged_into"] = dup_id
        sdet["closed"] = {"disposition": "merged", "merged_into": dup_id}
        _set_case(conn, src_id, state="lapsed", detail=json.dumps(sdet))
    except Exception as exc:
        print(f"[justice] fold of {src_id} into {dup_id} skipped: {exc}")


# cases C5h (plan 10m 3): a lord who binds a man over on TALK ALONE is remembered by the man's kin,
# once per case (the same opinion door and kin set as BIND_COST; the player's own heart never moves).
BIND_THIN_COST = (-8, -6)          # (OPINION_OF, TRUST_OF) of the lord, on the accused's kin
_SMALL_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
                "eleven", "twelve")


def _num_words(n):
    n = int(n)
    return _SMALL_WORDS[n] if 0 <= n < len(_SMALL_WORDS) else str(n)


def case_proof_parts(conn, pid, case, accused=""):
    """What bears a charge out, from what the LORD `pid` holds and nothing else (never the hidden
    truth): {saw: distinct souls who told him they saw it (his testified `saw` claims, with the
    named `accused` as doer when given) plus the firsthand holders matters.press_witnesses names,
    less the accused, the dead and the cracked; a sworn soul counts once, as sworn. sworn: sworn
    witnesses not cracked, less the accused. found: findings HE holds (his own search, or an
    officer's report that reached him - the rule cases_api.case_file uses) of kind witness /
    record / keys / item. own: he saw it, or holds the proof, himself}. `case` may be a stub
    {id, deed_id, detail_obj}."""
    case = case or {}
    det = case.get("detail_obj") or {}
    out = {"saw": 0, "sworn": 0, "found": 0, "own": False}
    try:
        from db import deed_witness
        cid_ = case.get("id") or ""
        cracked = set(det.get("cracked") or ())
        sworn = {s_.get("cid") for s_ in det.get("sworn") or ()
                 if isinstance(s_, dict) and s_.get("cid") and s_.get("cid") not in cracked
                 and s_.get("cid") != accused}
        saw = set()
        if cid_ and pid:
            rows = _rows(conn, "MATCH (p:Character {id: $p})-[:KNOWS_DEED]->(d:Deed) "
                               "WHERE d.kind = 'testified' AND d.ref_id = $k "
                               "RETURN d.id, d.facts ORDER BY d.id", {"p": pid, "k": cid_})
            all_claims = {did: [f for f in (fs or "").split(",") if f] for did, fs in rows}
            claim = {did: fs for did, fs in all_claims.items()
                     if any(f in ("claim:saw", "claim:saw_unknown") for f in fs)
                     and (not accused or f"doer:{accused}" in fs)}
            if claim:
                for did, c in _rows(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                                          "WHERE d.id IN $ids AND r.role = 'actor' "
                                          "RETURN d.id, c.id ORDER BY d.id, c.id",
                                    {"ids": sorted(claim)}):
                    saw.add(c)
            vol_conf = [did for did, fs in all_claims.items()
                        if "claim:confess" in fs and "coerced:1" not in fs]
            if vol_conf:
                for _did, c in _rows(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                                           "WHERE d.id IN $ids AND r.role = 'actor' "
                                           "RETURN d.id, c.id ORDER BY d.id, c.id",
                                     {"ids": sorted(vol_conf)}):
                    if c and (not accused or c == accused) and c not in cracked:
                        out["own"] = True
        did = case.get("deed_id") or ""
        if did and pid:
            try:        # the firsthand holders the table's press line names (the two lines agree)
                from db import matters
                for w in matters.press_witnesses(conn, pid, did, accused_id=accused or "", case=case or None):
                    if w.get("standing") in ("saw", "evidence"):
                        saw.add(w["cid"])
            except Exception as exc:
                print(f"[justice] firsthand holders unread: {exc}")
            row = _one(conn, "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                             "RETURN coalesce(r.via, '')", {"p": pid, "d": did})
            if row and row[0] in ("saw", "evidence", "confessed"):
                out["own"] = True
        saw -= cracked | sworn | {accused, pid, ""}
        saw = {c for c in saw if deed_witness.is_alive(conn, c)}
        out["saw"], out["sworn"] = len(saw), len(sworn)
        _proof_find_kinds = ("witness", "record", "keys", "item", "box", "witchcraft", "hidden_tally")
        _tied_kinds = ("item", "record", "box", "witchcraft", "hidden_tally")
        found = []
        for f in det.get("found") or ():
            if not isinstance(f, dict) or f.get("k") not in _proof_find_kinds:
                continue
            by = str(f.get("by") or "")
            if by and by in cracked:
                continue
            fk = f.get("k")
            ref = str(f.get("r") or "").strip()
            if fk == "box" and (not ref or (ref.isdigit() and int(ref) <= 0)):
                continue
            cids = [str(x) for x in (f.get("c") or ()) if x]
            if fk in _tied_kinds and accused and accused not in cids:
                continue
            found.append(f)
        if found and cid_ and pid:
            got = set()
            try:
                import cases_api
                from db import officer_missions as om
                got = {m.get("officer_cid") for m in om._missions(om._fe()._load_state(conn))
                       if m.get("kind") in ("inquire", "search") and m.get("case_id") == cid_
                       and m.get("owner_pid") == pid and m.get("state") == "done"
                       and cases_api._report_received(conn, m)}
            except Exception as exc:
                print(f"[justice] delivered reports unread: {exc}")
            found = [f for f in found if f.get("by") in got or f.get("by") == pid]
        else:
            found = []
        out["found"] = len(found)
    except Exception as exc:
        print(f"[justice] case proof unread: {exc}")
    return out


def proof_line(conn, pid, case, accused=""):
    """The council's table fact on what bears a charge out ('' when the lord holds the proof
    himself); every sentence is a constant of dialogue_dynamic_ext."""
    import dialogue_dynamic_ext as ddx
    p = case_proof_parts(conn, pid, case, accused)
    if p["own"]:
        return ""
    parts = []
    if p["saw"]:
        parts.append(ddx.DYN_TABLE_PROOF_SAW_ONE if p["saw"] == 1 else ddx.DYN_TABLE_PROOF_SAW.format(n=_num_words(p["saw"])))
    if p["sworn"]:
        parts.append(ddx.DYN_TABLE_PROOF_SWORN.format(n=_num_words(p["sworn"])))
    if p["found"]:
        parts.append(ddx.DYN_TABLE_PROOF_FOUND)
    if not parts:
        parts = [ddx.DYN_TABLE_PROOF_TALK]
    joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return ddx.DYN_TABLE_PRESS_PROOF.format(proof=joined)


def _bind_thin_cost(conn, case_id, accused, lord, minute):
    """The player binds a man over on talk alone: his living kin think the less of the lord, once
    per (case, accused) (latch detail.thin_bound, a list) -> the cids moved."""
    case = case_of(conn, case_id) if case_id else None
    if not case or not accused or not lord or not _is_player_cid(conn, lord):
        return []
    det = case.get("detail_obj") or {}
    if accused in (det.get("thin_bound") or []):
        return []          # once per (case, accused): withdraw + re-charge costs nothing twice
    p = case_proof_parts(conn, lord, case, accused)
    if p["own"] or p["saw"] or p["sworn"] or p["found"]:
        return []
    det["thin_bound"] = list(det.get("thin_bound") or []) + [accused]
    _set_case(conn, case_id, detail=json.dumps(det))
    from db import drama_engine as de, kin, memory_gen
    kin_ids = set(kin.close_kin(conn, accused, include_self=False))
    kin_ids |= {r[0] for r in _rows(
        conn, "MATCH (x:Character {id: $c})-[:MARRIED_TO]-(y:Character) RETURN y.id", {"c": accused})}
    ids = sorted(kin_ids - {accused, lord})
    live = [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
              "RETURN c.id ORDER BY c.id", {"ids": ids})] if ids else []
    arow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": accused})
    name = (arow[0] if arow and arow[0] else "") or "the accused"
    import dialogue_dynamic_ext as ddx
    out = []
    for cid in live[:BIND_KIN_CAP]:
        if _is_player_cid(conn, cid):
            continue
        try:
            de._bump_edge(conn, cid, lord, "OPINION_OF", BIND_THIN_COST[0])
            de._bump_edge(conn, cid, lord, "TRUST_OF", BIND_THIN_COST[1])
            memory_gen.write_moment(conn, cid, ddx.DYN_BIND_THIN_MEMORY.format(accused=name), 6,
                                    int(minute or 0), about_id=lord)
            out.append(cid)
        except Exception as exc:
            print(f"[justice] thin-bind cost for {cid} skipped: {exc}")
    return out


def bind_over(conn, case_id, accused, accuser, minute=None, bound_by=None):
    """Everything a binding over does, once per case: pay_binding (the accused's and kin's regard of
    the accuser), MINT the case's one `bound_over` deed (deterministic id; the accused holds it as
    his own, the accuser saw it; the household carries it by word_spread), and the thin-bind cost
    when the player bound him on talk. `bound_by` (default the accuser): who bound him - taught the
    mark too, and the only soul the thin cost can fall on ('' = a council vote: no one). The deed id
    is per (case, accused), so a second suspect on a reopened inquiry gets his own mark.
    Never raises. -> the bound_over deed id or ''."""
    if bound_by is None:
        bound_by = accuser
    pay_binding(conn, case_id, accused, accuser)
    did = ""
    try:
        from db import deeds
        case = case_of(conn, case_id) if case_id else None
        if case and accused:
            if minute is None:
                minute = deeds._now(conn)
            did = deeds.record(
                conn, "bound_over", accused, fort_id=case.get("fort_id") or "",
                county_id=case.get("county_id") or "", minute=int(minute or 0),
                ref_id=case_id, crime_key="", origin="play",
                deed_id=f"deed_bound_{case_id}_{zlib.crc32(accused.encode()):08x}",
                facts=[f"crime:{case.get('crime') or ''}",
                       f"court:{case.get('court') or ''}"]) or ""
            if did:
                deeds.learn_batch(
                    conn, [c for c in (accuser, bound_by) if c and c != accused],
                    did, "saw", int(minute or 0), queue=False)
        if bound_by:
            _bind_thin_cost(conn, case_id, accused, bound_by, minute)
        if case and case.get("court") == "church" and case.get("state") == "accused":
            try:
                from db import church_session
                church_session.on_pressed(conn, case_id)
            except Exception as exc:
                print(f"[justice] church summons skipped for {case_id}: {exc}")
    except Exception as exc:
        print(f"[justice] bound-over mark for {case_id} skipped: {exc}")
    return did


def _deed_acquitted(conn, deed_id, accused_id, crime):
    """FR11c N7: was `accused_id` acquitted of `crime` on a case on THIS deed (any of its rows)? The
    bar on re-trial is per matter, read the same for a tale and a true deed (the county-wide
    acquitted_of read only for tales told the lord which deeds were tales)."""
    for (kid,) in _rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": deed_id}):
        k = case_of(conn, kid) or {}
        det = k.get("detail_obj") or {}
        if k.get("state") == "settled" and k.get("accused_id") == accused_id and k.get("crime") == crime and \
                (det.get("doom") or {}).get("kind") in ACQUITTAL_KINDS:
            return True
        if any(a.get("cid") == accused_id and a.get("crime") == crime
               for a in det.get("acquittals") or () if isinstance(a, dict)):
            return True
    return False


def charge_from_inquiry(conn, case_id, accused_cid, crime, accuser_cid="",
                        new_evidence=False, bound_by=None):
    """inquiry -> accused: a suspect is CHARGED. The court is routed now
    (gate 4: the shire's is 'bound_over'), the binding-over cost is paid, and
    the edge rules hold (§4f.8): no accusing yourself, no trial of the dead, a
    crime the law names, an accused whose own faith holds it no sin is never
    charged against_nature, and an acquittal of this charge bars it unless
    `new_evidence`. A charge he already stands under in this county is
    returned instead (existing=True). A withdrawn (lapsed) inquiry may be
    charged afresh. -> {'ok','case_id','reason','court','crime','existing'}"""
    from db import deeds
    reopen_inquiry(conn, case_id)
    case = case_of(conn, case_id) if case_id else None
    if not case:
        return _no("no such matter")
    det = case.get("detail_obj") or {}
    inq = det.get("inquiry") or {}
    if not inq or case["accused_id"] or case["state"] not in ("inquiry", "lapsed") \
            or det.get("merged_into"):
        return _no("the matter is not under inquiry", case_id)
    if not accused_cid:
        return _no("no soul is named", case_id)
    if jm.spec_or_none(crime) is None:
        return _no("it is no crime the law can name", case_id)
    accuser = accuser_cid or inq.get("by") or case.get("accuser_id") or ""
    if accuser and accuser == accused_cid:
        return _no("no soul accuses himself: a confession is another matter", case_id)
    if _dead(conn, accused_cid):
        return _no("he is beyond the doom of men", case_id)
    if crime == "against_nature" and deeds.against_nature_exempt_soul(conn, accused_cid):
        crime = "fornication"     # his faith holds it no sin: his unwed bed is the county's fornication
    county = case.get("county_id") or ""
    did = case.get("deed_id") or ""
    deed = deeds.get(conn, did) if did else None
    if not new_evidence and (
            any(a.get("cid") == accused_cid and a.get("crime") == crime
                for a in det.get("acquittals") or () if isinstance(a, dict))
            or (did and _deed_acquitted(conn, did, accused_cid, crime))):
        return _no("he was acquitted of it; no court hears it again without "
                   "new evidence", case_id)
    dup = open_case_for(conn, accused_cid, crime, county, exclude=case_id)
    # FR11c N7: no `rumour` branch - a duplicate charge folds into the standing case whether either
    # is a tale or a true deed (which survived would tell the lord which was true)
    tale = ""
    if dup:
        fold_into(conn, case_id, dup)
        return {"ok": True, "case_id": dup, "existing": True, "crime": crime,
                "court": (case_of(conn, dup) or {}).get("court") or "",
                "reason": "he already stands accused of it"}
    # the deed routes the court only when it IS this charge (an adultery
    # deed's church forum must not carry a theft charge to the church)
    court = court_for(conn, accused_cid, crime,
                      deed_id=did if (deed or {}).get("crime_key") == crime else "",
                      county_id=county)
    det.pop("closed", None)          # a withdrawn inquiry charged afresh
    _set_case(conn, case_id, state="bound_over" if court == "shire" else "accused",
              accused_id=accused_cid, accuser_id=accuser, crime=crime, court=court,
              detail=json.dumps(det))
    bind_over(conn, case_id, accused_cid, accuser, bound_by=bound_by)
    if tale:
        fold_into(conn, tale, case_id, charged=True)
    if court == "shire":
        try:
            from db import shire_session
            shire_session.on_pressed(conn, case_id, accuser)
        except Exception as exc:
            print(f"[justice] the shire was not told of {case_id}: {exc}")
    elif court == "church":
        try:
            from db import church_session
            church_session.on_pressed(conn, case_id)
        except Exception as exc:
            print(f"[justice] the church was not told of {case_id}: {exc}")
    print(f"[justice] inquiry {case_id}: {accused_cid} charged with {crime} ({court})")
    return {"ok": True, "case_id": case_id, "existing": False, "crime": crime,
            "court": court, "reason": ""}


def close_inquiry(conn, case_id, disposition, reason="", by="", minute=None,
                  culprit_cid=""):
    """Close an open inquiry with nobody charged: 'no_fault' (settled; the
    `reason` kept), 'culprit_dead' (moot: the dead are beyond the doom of men;
    `culprit_cid`, when named, must be dead) or 'withdrawn' (lapsed). The deed
    stays on record. -> {'ok','case_id','reason'}"""
    reopen_inquiry(conn, case_id)
    case = case_of(conn, case_id) if case_id else None
    if not case or case["state"] != "inquiry":
        return _no("the matter is not under inquiry", case_id or "")
    state = CLOSE_STATES.get(disposition)
    if not state:
        return _no("no such disposition", case_id)
    culprit_cid = culprit_cid if disposition == "culprit_dead" else ""
    if culprit_cid and not _dead(conn, culprit_cid):
        return _no("he yet lives: charge him, or close it otherwise", case_id)
    if minute is None:
        from db import deeds
        minute = deeds._now(conn)
    minute = int(minute or 0)
    det = case.get("detail_obj") or {}
    det["closed"] = {"disposition": disposition, "reason": str(reason or ""),
                     "by": by or "", "minute": minute, "culprit": culprit_cid or ""}
    props = {"state": state}
    if disposition == "no_fault":
        det["doom_applied"] = True
        det["doom"] = {"kind": "no_fault", "by": "inquiry",
                       "day": minute // 1440, "minute": minute}
    elif disposition == "withdrawn":
        props["accuser_id"] = ""
    elif culprit_cid:
        props["accused_id"] = culprit_cid
    props["detail"] = json.dumps(det)
    _set_case(conn, case_id, **props)
    print(f"[justice] inquiry {case_id} closed: {disposition}")
    return {"ok": True, "case_id": case_id, "reason": ""}


# ---------------------------------------------------------------------------
# Mint hooks — called from the crimes that already happen
# ---------------------------------------------------------------------------

_EXPOSURE_CRIMES = {"embezzlement": "embezzlement", "poison_plot": "poison"}


def exposure_crime(conn, th):
    """What a surfaced thread charges as. Poison exposed AFTER the victim
    died is MURDER (M4) — the truth was stored on the thread all along."""
    crime = _EXPOSURE_CRIMES.get(th.get("template_key"))
    if crime == "poison" and th.get("target_id"):
        row = _one(conn, "MATCH (c:Character {id: $c}) "
                         "RETURN coalesce(c.is_dead, false)",
                   {"c": th["target_id"]})
        if row and bool(row[0]):
            return "murder"
    return crime


def mint_from_thread_exposure(conn, fort_id, th, exposure_min, summary_doom,
                              room_id=""):
    """Drama's exposure block caught someone (M0: it still punishes on the
    spot — summary justice). Record the wrong AND the doom already spoken:
    the case lands 'settled', with the doom in detail. M1 turns this into
    process (the case waits for the lord instead)."""
    crime = exposure_crime(conn, th)
    if not crime:
        return None
    if jm.spec_or_none(crime) is None:
        print(f"[justice] refused to mint unknown crime '{crime}'")
        return None
    # A poison plot that already fired recorded its deed (drama_engine,
    # deed_poison_<thread>): the case links THAT deed, never a second one.
    deed_id = ""
    if th.get("template_key") == "poison_plot":
        did = f"deed_poison_{th['id']}"
        if _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.id", {"d": did}):
            deed_id = did
    return mint_case(
        conn, th["id"], crime, deed_id=deed_id,
        accused_id=th.get("subject_id") or "",
        accuser_id="", victim_id=th.get("target_id") or "",
        fort_id=fort_id or "",
        county_id=county_of(conn, fort_id, room_id=room_id),
        minted_minute=exposure_min,
        detail={"doom": summary_doom or {}, "summary": True},
        court="hall", state="settled")


def mint_from_caught(conn, event_id, sneaker_cid, observer_cid, fort_id,
                     now_min, identified, item_id="", crime="theft",
                     deed_id="", room_id=""):
    """A seen taking (sneak epic's caught_stealing) becomes a theft case.
    Unidentified culprit -> the case mints against nobody ('moot'): the
    record stands, the description cannot be doomed."""
    if jm.spec_or_none(crime) is None:
        print(f"[justice] refused to mint unknown crime '{crime}'")
        return None
    victim = ""
    if item_id and str(item_id).startswith("purse_"):
        # the pickpocket's and the dice's taking: the purse IS its owner
        # (no ItemNode exists for it — the live test found these cases had
        # no victim and so no one to pay the bot to)
        victim = str(item_id)[len("purse_"):]
        if victim == sneaker_cid:
            victim = ""
    elif item_id:
        row = _one(conn,
                   "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                   "WHERE c.id <> $thief RETURN c.id ORDER BY c.id LIMIT 1",
                   {"i": item_id, "thief": sneaker_cid})
        victim = row[0] if row else ""
    # The court is the ACCUSED's (court_for): a commoner's theft is the moot
    # of the lord of the county it was done in, a noble's goes to the shire.
    return mint_case(
        conn, event_id, crime,
        accused_id=sneaker_cid if identified else "",
        accuser_id=observer_cid or "", victim_id=victim,
        fort_id=fort_id or "",
        county_id=county_of(conn, fort_id, room_id=room_id),
        minted_minute=now_min, court=None,
        detail={"item_id": item_id or "", "identified": bool(identified)},
        deed_id=deed_id or "")


# ---------------------------------------------------------------------------
# Soke — whose law runs here (presence-free: catch-up must never depend on
# where anyone is standing)
# ---------------------------------------------------------------------------

def player_holds_soke(conn, fort_id):
    """Is this fort the SEAT of a title the player holds? Sake and soke:
    the lord's own land, the lord's own court. Resolved by title, never by
    presence — a travelling lord still holds his soke."""
    if not fort_id:
        return False
    for cap, fort in _rows(
            conn,
            "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
            "-[:CAPITAL_LOCATION]->(cap:LocationNode) "
            "WHERE 'Player' IN p.roles "
            "OPTIONAL MATCH (cap)-[:CONTAINS]->"
            "(f:LocationNode {type: 'Fortification'}) "
            "RETURN cap.id, f.id"):
        if fort_id in (cap, fort):
            return True
    return False


def _soke_lord(conn, fort_id):
    """(lord_cid, title_id, is_player) for the fort's seat title — the
    wite's rightful pocket. Falls back to the drama engine's resident lord
    when no title is seated here."""
    row = _one(conn,
               "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
               "-[:CAPITAL_LOCATION]->(cap:LocationNode) "
               "OPTIONAL MATCH (cap)-[:CONTAINS]->"
               "(f:LocationNode {type: 'Fortification'}) "
               "WITH h, t, cap, f "
               "WHERE cap.id = $fid OR f.id = $fid "
               "RETURN h.id, t.id, 'Player' IN h.roles "
               "ORDER BY t.id LIMIT 1", {"fid": fort_id})
    if row:
        return row[0], row[1], bool(row[2])
    try:
        from db import drama_engine as de
        lord = de._fort_lord(conn, fort_id)
        if lord:
            return lord["cid"], None, False
    except Exception:
        pass
    return None, None, False


# ---------------------------------------------------------------------------
# Money movements (pence; the finance epic's base unit)
# ---------------------------------------------------------------------------

def _gold_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.gold, 0)", {"id": cid})
    if not row:
        return None
    # a soul's strongbox answers a fine too (cases C2b-2): a rich man with a short purse is not poor
    from db import purse
    return int(row[0]) + purse.balance(conn, (purse.BOX, cid))


def _add_gold(conn, cid, delta):
    if int(delta) < 0:
        from db import purse
        if purse.balance(conn, (purse.BOX, cid)) > 0:      # purse first, then the box
            purse.draw_from_soul(conn, cid, -int(delta), None, "a fine or fee paid")
            return
    conn.execute("MATCH (c:Character {id: $id}) "
                 "SET c.gold = coalesce(c.gold, 0) + $d",
                 {"id": cid, "d": int(delta)})


def _pay_chest(conn, payer, holder_cid, pence, key, d_ord, label):
    """Justice income reaches a titleholder's CHEST, the one store the ruler AI reads
    (ruler_ai pools title chests; a purse is invisible to it, so a lord whose purse
    swelled with wites still retrenched and borrowed). ONE purse.transfer, payer ->
    the holder's TOP title (lieges.top_title), keyed so a replayed doom strikes one
    ledger line. A holder with no title row (or a chest that cannot take it) gets the
    unmoved part in his own purse - never to nowhere. Returns the pence paid out."""
    pence = int(pence)
    if pence <= 0 or not holder_cid:
        return 0
    moved = 0
    try:
        from db import lieges
        top = lieges.top_title(conn, holder_cid)
    except Exception:
        top = None
    if top:
        moved = _fine_to_title(conn, top, pence, key, d_ord, label, payer=payer)
    rest = pence - moved
    if rest > 0:
        _add_gold(conn, payer, -rest)
        _add_gold(conn, holder_cid, rest)
    return pence


def _owe(conn, debtor, creditor, pence, case_id, kind, d_ord):
    """The unpaid remainder becomes an installment debt (check-before-
    create: a replayed doom never doubles it)."""
    if pence <= 0 or not debtor or not creditor:
        return
    if _one(conn, "MATCH (a:Character {id: $a})-[r:OWES_DEBT]->"
                  "(b:Character {id: $b}) WHERE r.case_id = $k RETURN r.pence",
            {"a": debtor, "b": creditor, "k": case_id}):
        return
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:OWES_DEBT {pence: $p, case_id: $k, "
                 "kind: $kind, opened_day: $d}]->(b)",
                 {"a": debtor, "b": creditor, "p": int(pence),
                  "k": case_id, "kind": kind, "d": int(d_ord)})


def pay_judgment(conn, debtor, creditor, case_id, pence):
    """Pay down an installment debt (a bot, wite, wergild remainder or penance
    struck by _owe) face to face - the player's `repay` chip at the creditor.
    ONE transfer, debtor -> creditor, through the purse door; the OWES_DEBT
    edge falls by what moved and goes at nothing. A debtor whose purse cannot
    cover the sum moves nothing (no partial: the chip said how much).
    A lord's LOAN is not this (kind 'loan:*': finance_loans.repay).
    -> {ok, reason, paid, owed_d, cleared}."""
    row = _one(conn, "MATCH (a:Character {id: $a})-[r:OWES_DEBT]->"
                     "(b:Character {id: $b}) WHERE r.case_id = $k "
                     "RETURN r.pence, r.kind", {"a": debtor, "b": creditor,
                                                "k": case_id})
    if not row or int(row[0] or 0) <= 0 or str(row[1] or "").startswith("loan:"):
        return {"ok": False, "reason": "no such debt", "paid": 0,
                "owed_d": 0, "cleared": False}
    owed = int(row[0])
    try:
        pay = min(int(pence), owed)
    except (TypeError, ValueError):
        pay = 0
    if pay <= 0:
        return {"ok": False, "reason": "no such sum", "paid": 0,
                "owed_d": owed, "cleared": False}
    moved = purse.transfer(conn, ("char", debtor), ("char", creditor), pay,
                           f"{row[1] or 'debt'} paid", partial=False)
    if moved <= 0:
        return {"ok": False, "reason": "the purse cannot cover it",
                "paid": 0, "owed_d": owed, "cleared": False}
    left = owed - moved
    if left > 0:
        conn.execute("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->"
                     "(b:Character {id: $b}) WHERE r.case_id = $k "
                     "SET r.pence = $p",
                     {"a": debtor, "b": creditor, "k": case_id, "p": left})
    else:
        conn.execute("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->"
                     "(b:Character {id: $b}) WHERE r.case_id = $k DELETE r",
                     {"a": debtor, "b": creditor, "k": case_id})
    return {"ok": True, "reason": "", "paid": moved, "owed_d": max(0, left),
            "cleared": left <= 0}


def _fine_to_title(conn, title_id, pence, case_id, d_ord, label, payer=None):
    """A wite into the player's coffers is a LEDGER fact, not loose coin —
    deterministic id, so a replayed doom strikes one account.

    `payer` is the culprit's character id: the fine is ONE transfer, culprit ->
    title, of what he holds up to `pence` (coin-conservation 2026-10-25 - the
    culprit was once debited by a separate write and the title credited from
    nowhere). A replayed doom finds its ledger key struck and moves nothing,
    so it no longer debits the culprit twice either. payer=None is the legacy
    credit from the world, kept only for the tithing's fine (crime_actions),
    whose surety-payers are unmodelled commoners. Returns the pence moved."""
    # The caller's label is the ledger line; the case id keys it, so a
    # replayed doom strikes one account (finances II: one coin primitive).
    return purse.transfer(conn, ("char", payer) if payer else None,
                          ("title", title_id), pence, label or "fine",
                          partial=bool(payer), key=case_id, day_ord=d_ord)


# ---------------------------------------------------------------------------
# The dooms — ONE choke point, spoken by lord or steward alike
# ---------------------------------------------------------------------------

def _load_carrier(conn, event_id):
    try:
        from db import drama_actions
        return drama_actions._load_event(conn, event_id)
    except Exception:
        return None


def apply_doom(conn, case, doom, by="lord", at_abs=0, events_out=None):
    """Speak a doom over an open case. Same mechanics whether the player
    chose it (his moot, from the judge's chair) or a keyed die did — the
    ledger never knows whose mouth spoke. Idempotent per case.

    The dooms (jm.DOOMS): bot, wite, gaol, pardon, bind_over (alias
    send_to_shire: the matter goes to the shire's docket), and the moot's
    own - acquit (cleared; the deed is marked acquitted), wergild (the
    blood-price to the eldest kin, the rest as debt) and hang (the rope,
    through the one kill gate - since Epic A the player too, his death
    passing play to his heir)."""
    if isinstance(case, str):
        case = case_of(conn, case)
    if doom == "pardon" and case:
        # C9 / OI-1070: a waiting rope or staged stocks/pillory/flogging may still be pardoned.
        from db import punishments
        if punishments.is_condemned(case):
            return punishments.pardon_condemned(conn, case, by=by,
                                                at_abs=at_abs)
        if punishments.is_pardonable_staged(conn, case, now_min=at_abs or None):
            return punishments.pardon_staged(conn, case, by=by,
                                             at_abs=at_abs)
    # The SHIRE (C7) dooms the matters bound over to it; every other court's
    # docket is the moot's 'accused'.
    shire_ok = by == "shire" and bool(case) and case["state"] == "bound_over"
    if not case or (case["state"] not in ("grievance", "accused")
                    and not shire_ok):
        return {"ok": False, "reason": "the matter is not before the court"}
    detail = case.get("detail_obj") or {}
    if detail.get("doom_applied"):
        return {"ok": False, "reason": "the doom is already given"}
    spec = jm.classify(case["crime"])
    accused, victim = case["accused_id"], case["victim_id"]
    if not accused:
        return {"ok": False, "reason": "no soul stands accused"}
    fort_id = case["fort_id"]
    d_ord = max(1, int(at_abs) // 1440)
    word = jm.case_word(case["crime"])
    lord_cid, lord_title, lord_is_player = _soke_lord(
        conn, fort_id or case.get("county_id") or "")
    if doom == "send_to_shire":
        doom = "bind_over"
    if doom == "dismiss":
        doom = "acquit"
    # (C5g-1, §10f 1: a pressed TALE is doomed like any matter - the chair's
    # chip decides it; its acquittal runs _on_rumour_acquitted below)
    if doom not in jm.DOOMS:
        return {"ok": False, "reason": "no such doom"}
    if doom in ("stocks", "flog", "brand", "banish"):
        # C9: the STATION RULE and the player guard, whoever asks (the chip
        # menu is a courtesy; this is the law)
        from db import punishments
        refusal = punishments.station_refusal(conn, case, doom)
        if refusal:
            return {"ok": False, "reason": refusal}
    if doom in ("bot", "wite", "gaol", "wergild", "hang", "stocks", "flog",
                "brand", "banish"):
        # a doom spoken over the accused is a finding against them: every
        # helper who swore for them swore falsely (C4) - a deed each
        record_perjury(conn, case, None, d_ord)

    paid = owed = days = 0
    staged_ev = ""
    new_state = "settled"
    if by != "shire" and doom not in ("acquit", "pardon", "bind_over"):
        # who spoke the doom, for _wrong_glad / _judge_of: the player when by='lord',
        # else the soke lord (the shire's court is judged by its sheriff, _judge_of)
        _jb = (_player_cid(conn) if by == "lord" else "") or lord_cid
        if _jb:
            detail["judged_by"] = _jb
            case["detail_obj"] = detail

    if doom == "hang":
        # (Living Towns P6: the SHIRE's rope is a public hanging too, at the
        # next dawn on its county town's green, when the county has a town)
        _shire_green = False
        if by == "shire":
            from db import punishments as _pun_sg
            _shire_green = bool(_pun_sg._town_of(
                conn, _pun_sg._county_for(conn, case, accused)))
        if (by == "lord" or _shire_green) and not _is_player_cid(conn, accused):
            # C9: the PLAYER'S rope is a public hanging at the next dawn on
            # the green (the arithmetic courts' stays immediate, _execute)
            from db import punishments
            cres = punishments.condemn(conn, case, d_ord, at_abs, by,
                                       events_out)
            if cres.get("ok"):
                # no _wrong_glad here: the rope waits for its dawn and the
                # lord may still pardon - the resentment lands when the
                # hanging does (punishments._after_hanging)
                _bump_regard(conn, accused, lord_cid, doom)
                return {"ok": True, "doom": "hang", "kind": "condemned",
                        "paid": 0, "owed": 0, "days": int(cres["days"]),
                        "word": word, "dawn": int(cres["dawn"])}
        res = _execute(conn, case, case.get("county_id") or "", d_ord,
                       events_out, by)
        _bump_regard(conn, accused, lord_cid, doom)
        return {"ok": True, "doom": "hang", "kind": res.get("kind", ""),
                "paid": 0, "owed": 0, "days": int(res.get("days") or 0),
                "word": word}
    elif doom == "wergild":
        paid, owed, _kin = _wergild_doom(conn, case, d_ord)
        days = 0
    elif doom == "acquit":
        pass
    elif doom == "bot":
        amount = int(spec["bot"])
        payee = victim or lord_cid
        have = _gold_of(conn, accused) or 0
        paid = min(have, amount)
        owed = amount - paid
        if paid and payee:
            _add_gold(conn, accused, -paid)
            _add_gold(conn, payee, paid)
        if owed and payee:
            _owe(conn, accused, payee, owed, case["id"], "bot", d_ord)
    elif doom == "wite":
        amount = int(spec["wite"])
        have = _gold_of(conn, accused) or 0
        paid = min(have, amount)
        owed = amount - paid
        if paid:
            if lord_is_player and lord_title:
                # ONE transfer, culprit -> the lord's treasury
                _fine_to_title(conn, lord_title, paid, case["id"], d_ord,
                               f"wite — the matter of the {word}", payer=accused)
            else:
                _add_gold(conn, accused, -paid)
                if lord_cid:
                    _add_gold(conn, lord_cid, paid)
        if owed and lord_cid:
            _owe(conn, accused, lord_cid, owed, case["id"], "wite", d_ord)
    elif doom == "gaol":
        days = 3 + int(h01(f"{case['id']}|term") * 5)  # 3..7 nights
        if spec["class"] == jm.GRAVE_CLASS:
            days = 14 + int(h01(f"{case['id']}|term") * 15)  # 14..28
        carrier = _load_carrier(conn, case["event_id"])
        if carrier and fort_id:
            try:
                from db import drama_engine as de
                de.apply_gaol(conn, fort_id, carrier, accused, at_abs,
                              None, days=days)
                de.apply_dismissal(conn, fort_id, accused, at_abs,
                                   f"doom|{case['id']}", move_home=False)
            except Exception as exc:
                print(f"[justice] gaol staging skipped: {exc}")
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.gaoled_until_day = $d",
                     {"id": accused, "d": d_ord + days})
    elif doom in ("stocks", "flog", "brand", "banish"):
        from db import punishments
        eff = punishments.apply_effect(conn, case, doom, d_ord, at_abs, by)
        if not eff.get("ok"):
            return {"ok": False,
                    "reason": eff.get("reason") or "the doom cannot be given"}
        staged_ev = eff.get("staged") or ""
    elif doom == "bind_over":
        new_state = "bound_over"
    elif doom == "pardon":
        pass
    else:
        return {"ok": False, "reason": "no such doom"}

    _bump_regard(conn, accused, lord_cid, doom)

    detail["doom_applied"] = True
    kind = {"acquit": "acquitted"}.get(doom, doom)
    detail["doom"] = {"kind": kind, "by": by, "paid": int(paid),
                      "owed": int(owed), "days": int(days),
                      "minute": int(at_abs)}
    if staged_ev:
        detail["doom"]["staged"] = staged_ev
    case["detail_obj"] = detail
    if new_state == "bound_over":
        # bound over to the SHIRE (the hundred is folded into the moot):
        # the shire pass picks the matter up on its quarter day.
        _set_case(conn, case["id"], state=new_state, court="shire",
                  detail=json.dumps(detail))
        bind_over(conn, case["id"], accused, case.get("accuser_id") or "",
                  at_abs or None, bound_by="")   # the noble's mark (idempotent per case; 0 = now)
    else:
        _set_case(conn, case["id"], state=new_state,
                  detail=json.dumps(detail))
        # The pre-trial hold ends with the doom, as in _settle (a gaol doom
        # set its own term above). Without this a thief doomed to the stocks
        # from the chair kept gaoled_until_day ~38 days on and stayed in the
        # cell (live test #2, 2026-10-11). let_out is a no-op for anyone not
        # behind a locked door, so the stocks' own placement stands.
        if doom != "gaol":
            conn.execute("MATCH (c:Character {id: $id}) "
                         "SET c.gaoled_until_day = 0", {"id": accused})
            _let_out_of_cell(conn, accused, d_ord)
        if doom == "acquit":
            release_case_prisoner(conn, case, d_ord)       # C6c-1: a PRISONER_OF hold for THIS case
        try:
            from db import deeds
            _did = case.get("deed_id")
            if not _did:
                _row = _one(conn,
                            "MATCH (k:CaseNode {id: $id}) RETURN k.deed_id",
                            {"id": case["id"]})
                _did = _row[0] if _row else ""
            if _did:
                _abs, _by = deeds.outcome_of_doom(kind, detail.get("doom") or {})
                deeds.set_outcome(conn, _did, kind, absolved=_abs,
                                  absolved_by=_by)
        except Exception as exc:
            print(f"[deeds] case outcome skipped: {exc}")
        # a guilty doom wrongs the deed's beneficiaries (A3.5); a pardon,
        # acquittal or bind-over is not in GUILTY_DOOMS and moves nothing
        _wrong_glad(conn, case["id"], doom, by)
        _strip_convicted_reeve(conn, case, doom, d_ord)
        if by == "shire":
            _record_far_judgement(conn, case, kind, d_ord, by)    # the shire's doom on the public record
        if doom == "acquit":
            _on_case_acquitted(conn, case, "", d_ord,
                               minute=int(at_abs or 0) or None, judge_id=lord_cid)
        if doom == "pardon":
            # A pardoned fugitive in sanctuary: the cry against him ends with the
            # pardon, and with no other case or outlawry standing the clock ends
            # too (the very test crime_actions.sanctuary_pass clears it by) -
            # else the Matters docket keeps a sanctuary card whose one verb is
            # dead until the next day pass.
            from db import crime_actions as _ca
            _ca.clear_hue(accused)
            if _ca.sanctuary_since(conn, accused) > 0 and not is_outlawed(conn, accused):
                _other = _one(
                    conn, "MATCH (k:CaseNode) WHERE k.accused_id = $a AND k.id <> $k "
                          "AND k.state IN ['grievance', 'accused', 'bound_over', 'tried'] "
                          "RETURN k.id ORDER BY k.id", {"a": accused, "k": case["id"]})
                if not _other:
                    _ca._set_sanctuary(conn, accused, 0)
    return {"ok": True, "doom": doom, "paid": int(paid), "owed": int(owed),
            "days": int(days), "word": word}


def _bump_regard(conn, accused, lord_cid, doom):
    """The hall WATCHES justice: the doomed fear, the pardoned warm."""
    try:
        from db import drama_engine as de
        if lord_cid and lord_cid != accused:
            if doom in ("gaol", "hang", "stocks", "flog", "brand", "banish"):
                de._bump_edge(conn, accused, lord_cid, "FEAR_OF", 20)
            elif doom == "pardon":
                de._bump_edge(conn, accused, lord_cid, "OPINION_OF", 15)
        de.bump_pin_epoch()
    except Exception:
        pass


def dooms_for(case, conn=None):
    """The doom menu for a case before the judge - the verbs the chips are
    named for (drama_actions._DOOM_VERBS). Period-shaped: blood is answered
    in wergild or the rope; the lesser wrongs in bot and wite; any matter
    may be cleared (acquit), pardoned, or bound over to the shire - the
    court the judge will not doom under his own roof.

    C9: with a `conn` the STATION is known, and a COMMONER may also be put in
    the stocks, flogged (a wrong the post answers) or branded (a thief twice
    guilty); a noble never (fines, the cell, banishment). Banishment is any
    station's - never the player's. Without a conn only banishment is added
    (the station is unknown, so no soul is offered the body's dooms)."""
    from db import punishments
    corporal, banish = punishments.menu_for(conn, case)
    spec = jm.classify(case["crime"])
    if spec["class"] == "blood":
        return ["doom_wergild", "doom_gaol", "doom_hang", *banish, "pardon",
                "acquit", "send_to_shire"]
    if spec["class"] == jm.GRAVE_CLASS:
        # a wrong against a child has no price: the cell, the rope, banishment
        # (C9), or nothing
        return ["doom_gaol", "doom_hang", *banish, "pardon", "acquit",
                "send_to_shire"]
    if spec["class"] == jm.CHURCH_CLASS:
        # the moot hears a church wrong only where the county faith keeps no
        # church court (incest, the one the law still names there); the
        # church court's own dooms are db/church_court.py's (C6). A fine, the
        # cell, banishment, or nothing.
        return ["doom_wite", "doom_gaol", *banish, "pardon", "acquit",
                "send_to_shire"]
    if case["crime"] == "embezzlement":
        return ["doom_wite", "doom_gaol", *banish, "pardon", "acquit",
                "send_to_shire"]
    if case["crime"] == "debt_default":
        return ["doom_bot", "doom_wite", *banish, "pardon", "acquit",
                "send_to_shire"]
    if case["crime"] in ("forestalling", "false_measure", "smuggling"):
        return ["doom_bot", "doom_wite", *corporal, "doom_gaol", *banish,
                "pardon", "acquit", "send_to_shire"]
    return ["doom_bot", "doom_wite", *corporal, "doom_gaol", *banish,
            "pardon", "acquit", "send_to_shire"]


def _wergild_doom(conn, case, d_ord):
    """The blood-price spoken: paid from the purse to the eldest kin, what
    the purse cannot bear standing as debt. Returns (paid, owed, kin).
    With no kin to take it nothing moves (the price has no payee)."""
    accused = case["accused_id"]
    detail = case.get("detail_obj") or {}
    wergild = int(detail.get("wergild") or jm.WERGILD["ceorl"])
    kin = detail.get("kin") or eldest_kin(conn, case["victim_id"]) or ""
    if not kin:
        return 0, 0, ""
    have = _gold_of(conn, accused) or 0
    paid = min(have, wergild)
    owed = wergild - paid
    if paid:
        _add_gold(conn, accused, -paid)
        _add_gold(conn, kin, paid)
    if owed:
        _owe(conn, accused, kin, owed, case["id"], "wergild", d_ord)
    return paid, owed, kin


def eldest_kin(conn, cid):
    """The victim's eldest living kin — who demands the blood-price.
    One-hop blood and marriage, eldest first, deterministic."""
    rows = _rows(conn,
                 "MATCH (x:Character {id: $c})-"
                 "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(y:Character) "
                 "WHERE coalesce(y.is_dead, false) = false "
                 "RETURN DISTINCT y.id, y.dob ORDER BY y.dob, y.id",
                 {"c": cid})
    return rows[0][0] if rows else None


def mint_murder_case(conn, death_ev_id, killer_cid, victim_cid, fort_id,
                     now_min, accuser="", kin=None, deed_id="", room_id=""):
    """A slaying enters the roll (M4). A NAMED killer answers in wergild:
    a NOBLE before the shire (bound straight over, the demand seeded - pay
    within a fortnight or stand to the iron); a COMMONER before the lord's
    moot of the county (the right of the gallows - Crimes & Punishment C5a),
    where the case waits on the docket. An unknown killer is a wrong the
    county remembers against nobody.

    kin: pass the kin read BEFORE the kill when you have it — the death
    itself severs marriages (widowhood), so a post-mortem walk misses
    the widow."""
    if jm.spec_or_none("murder") is None:
        print("[justice] refused to mint unknown crime 'murder'")
        return None
    victim_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN "
                            "coalesce(c.is_noble, false)",
                      {"c": victim_cid})
    wergild = jm.wergild_of("commoner",
                            is_noble=bool(victim_row and victim_row[0]))
    kin = kin if kin is not None else (eldest_kin(conn, victim_cid) or "")
    d_ord = max(1, int(now_min) // 1440)
    detail = {"wergild": int(wergild),
              "healsfang": int(wergild * jm.HEALSFANG_FRAC),
              "kin": kin, "due_day": d_ord + jm.WERGILD_ANSWER_D}
    did = deed_id
    if not did:
        try:
            from db import deeds
            did = deeds.death_id(victim_cid)
        except Exception:
            did = f"deed_death_{victim_cid}"
    case_id = mint_case(
        conn, death_ev_id, "murder",
        accused_id=killer_cid or "", accuser_id=accuser or kin,
        victim_id=victim_cid, fort_id=fort_id or "",
        county_id=county_of(conn, fort_id, room_id=room_id),
        minted_minute=now_min, detail=detail, court=None,
        state="grievance", deed_id=did or "")
    case = case_of(conn, case_id)
    if case and case["state"] == "grievance" and killer_cid:
        # the shire's docket is BOUND cases; the moot's is the accused
        _set_case(conn, case_id,
                  state="bound_over" if case["court"] == "shire"
                  else "accused")
        if case["court"] == "shire":
            bind_over(conn, case_id, killer_cid, case.get("accuser_id") or "",
                      now_min, bound_by="")
    return case_id


def pay_wergild(conn, case, payer_id, at_abs=0):
    """The blood-price, paid: healsfang and all, to the eldest kin —
    what the purse cannot bear stands as debt. The matter is settled;
    no court will hear it again."""
    if isinstance(case, str):
        case = case_of(conn, case)
    if not case or case["state"] not in ("grievance", "accused",
                                         "bound_over"):
        return {"ok": False, "reason": "the matter is not open to payment"}
    detail = case.get("detail_obj") or {}
    wergild = int(detail.get("wergild") or jm.WERGILD["ceorl"])
    kin = detail.get("kin") or ""
    if not kin:
        return {"ok": False, "reason": "no kin stands to take the price"}
    d_ord = max(1, int(at_abs) // 1440)
    have = _gold_of(conn, payer_id) or 0
    paid = min(have, wergild)
    owed = wergild - paid
    if paid:
        _add_gold(conn, payer_id, -paid)
        _add_gold(conn, kin, paid)
    if owed:
        _owe(conn, payer_id, kin, owed, case["id"], "wergild", d_ord)
    detail["doom_applied"] = True
    detail["doom"] = {"kind": "wergild_paid", "by": "kin", "paid": paid,
                      "owed": owed, "minute": int(at_abs)}
    _set_case(conn, case["id"], state="settled",
              detail=json.dumps(detail))
    return {"ok": True, "paid": paid, "owed": owed, "wergild": wergild}


def deny_wergild(conn, case, at_abs=0):
    """Refuse the kin's demand: the matter stands for the court (the shire
    for a noble, the lord's moot for a commoner) — and a denied kin may
    take the old road instead (the feud, keyed)."""
    if isinstance(case, str):
        case = case_of(conn, case)
    if not case or case["state"] not in ("grievance", "accused",
                                         "bound_over"):
        return {"ok": False, "reason": "the matter is not open to denial"}
    detail = case.get("detail_obj") or {}
    detail["wergild_denied"] = True
    case["detail_obj"] = detail
    _save_case_detail(conn, case)
    if case["state"] == "grievance":
        # the shire's docket is BOUND cases; the moot's is the accused
        _set_case(conn, case["id"],
                  state="bound_over" if case["court"] == "shire"
                  else "accused")
        if case["court"] == "shire" and case.get("accused_id"):
            bind_over(conn, case["id"], case["accused_id"],
                      case.get("accuser_id") or "", at_abs or None, bound_by="")
    feud = False
    if h01(f"{case['id']}|feud") < jm.FEUD_ON_DENIAL_P:
        feud = True
        try:
            from db import drama_engine as de
            kin = detail.get("kin") or ""
            if kin and case.get("fort_id"):
                krow = _one(conn, "MATCH (c:Character {id: $c}) "
                                  "RETURN c.name", {"c": kin})
                arow = _one(conn, "MATCH (c:Character {id: $c}) "
                                  "RETURN c.name",
                            {"c": case["accused_id"]})
                today = datetime.date.fromordinal(
                    max(1, int(at_abs) // 1440))
                de.create_willed_thread(
                    conn, case["fort_id"], "feud",
                    {"cid": kin, "name": (krow or ["them"])[0]},
                    {"cid": case["accused_id"],
                     "name": (arow or ["them"])[0]}, today)
        except Exception as exc:
            print(f"[justice] feud thread skipped: {exc}")
            feud = False
    return {"ok": True, "bound": True, "feud": feud}


def player_bound_case(conn, player_id):
    """The player's own matter before the shire (he is always noble, so
    his crimes are the shire's), if he stands accused — the canvass and
    wergild verbs' anchor (M3/M4)."""
    row = _one(conn,
               "MATCH (k:CaseNode) WHERE k.state = 'bound_over' "
               "AND k.court = 'shire' "
               "AND k.accused_id = $p "
               "RETURN k.id ORDER BY k.minted_minute LIMIT 1",
               {"p": player_id})
    return case_of(conn, row[0]) if row else None


def canvass_oath(conn, case, helper_cid):
    """The player asks face to face. THE SAME keyed roll the court would
    make — canvassing buys certainty and reach, never a different world.
    The answer is recorded on the case either way."""
    if isinstance(case, str):
        case = case_of(conn, case)
    if not case or case["state"] != "bound_over":
        return {"ok": False, "reason": "the matter is not before the court"}
    detail = case.get("detail_obj") or {}
    sworn = list(detail.get("oaths_sworn") or [])
    refused = list(detail.get("oaths_refused") or [])
    if helper_cid in sworn:
        return {"ok": True, "swears": True, "already": True,
                "needed": oaths_needed(case),
                "sworn": len(sworn)}
    if helper_cid in refused:
        return {"ok": True, "swears": False, "already": True,
                "needed": oaths_needed(case),
                "sworn": len(sworn)}
    if helper_cid in (case.get("accuser_id"), case.get("victim_id")):
        return {"ok": False, "reason": "they are party to the matter"}
    try:
        from db import ages as _ages_co, drama_engine as _de_co, household_roles as _hr_co
        _hrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob", {"id": helper_cid})
        if _hrow and _hrow[0] is not None:
            if _ages_co.is_minor(_hr_co._age_on(_hrow[0], _de_co.date_of_abs(_de_co.now_abs(conn)))):
                return {"ok": False, "reason": "too young to swear an oath"}
    except Exception:
        pass
    swears, p = oath_answer(conn, case, helper_cid)
    if swears:
        sworn.append(helper_cid)
        detail["oaths_sworn"] = sworn
    else:
        refused.append(helper_cid)
        detail["oaths_refused"] = refused
    case["detail_obj"] = detail
    _save_case_detail(conn, case)
    return {"ok": True, "swears": bool(swears), "already": False,
            "needed": oaths_needed(case),
            "sworn": len(sworn)}


def open_hall_case(conn, npc_id, fort_id):
    """The oldest case awaiting the lord's word against this soul, in this
    fort — the chip gate and the act gate share it."""
    if not (npc_id and fort_id):
        return None
    pid = None
    for case in open_cases(conn, fort_id=fort_id):
        # Only a PRESSED case (Crimes & Punishment C3): an unpressed
        # grievance is nobody's charge, so the lord cannot doom it face to
        # face any more than the moot can hear it.
        if (case["accused_id"] == npc_id and case["court"] == "hall"
                and case["state"] in DOCKET_STATES):
            # ...nor a case he has not been told of (2026-10-19).
            pid = pid if pid is not None else _player_cid(conn)
            if not lord_told(conn, pid, case):
                continue
            return case
    return None


def _journal(events_out, line):
    if events_out is not None:
        events_out.append(line)


# ---------------------------------------------------------------------------
# Word of the courts (2026-09-23) — no toasts. The Moot Roll keeps every
# record; the lord HEARS of a doom only by mouth (his own soke: the steward
# or reeve comes to him) or by the court's letter (elsewhere, and only when
# the matter touches his own people). db/word.py is the door.
# ---------------------------------------------------------------------------

def _tok(cid):
    from db import word
    return word.tok(cid)


def _is_player_cid(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN 'Player' IN c.roles",
               {"id": cid}) if cid else None
    return bool(row and row[0])


def _home_word(conn, fort_id, d_ord, fact, subjects, kind, steward=False):
    """Word of a matter in the lord's own soke, by mouth at his seat."""
    try:
        from db import word
        place = word.place_of(conn, fort_id) or fort_id
        word.send_word(conn, facts=[fact], subjects=subjects,
                       origin_id=place, scope=word.HOUSEHOLD, kind=kind,
                       bearer=word.steward_of(conn, place) if steward else None,
                       at_minute=int(d_ord) * 1440 + 11 * 60)
    except Exception as exc:
        print(f"[justice] word of the {kind} skipped: {exc}")


import threading as _threading_q
_QUIET = _threading_q.local()       # CASES C5i: set while a doom the lord WATCHED is reached (no steward's word)
_DAILY_MOOT = _threading_q.local()  # Pillar 5: set inside migrate_and_moots (AFK-1129 pruning + capped witnesses)


def _court_word(conn, case, county_id, d_ord, fact):
    """A court's doom, told to the lord ONLY when it concerns his people —
    the accused or the wronged under his roof, or the matter raised in his
    own soke. His own county's court: his steward brings it. Another lord's:
    that court's lord writes (the post carries it)."""
    if getattr(_QUIET, "on", False):
        return None             # the lord sat there and saw it done
    try:
        from db import word
        from db import post_engine
        pid = word._player(conn)
        if not pid:
            return None
        seat = word.seat_of(conn, pid)
        if not seat:
            return None
        people = [c for c in (case.get("accused_id"), case.get("victim_id"))
                  if c]
        mine = bool(case.get("fort_id")) and \
            word.place_of(conn, case["fort_id"]) == seat
        if pid in people:
            mine = True     # a doom over (or a wrong to) the lord himself always reaches him, wherever it was spoken
        for c in people:
            if not mine and c != pid and post_engine.place_of_char(conn, c) == seat:
                mine = True
        if not mine:
            return None     # the Moot Roll keeps it; the lord hears nothing
        lord_cid, _t, lord_is_player, _l = (
            _county_lord(conn, county_id) if county_id
            else (None, None, False, None))
        at = int(d_ord) * 1440 + 12 * 60
        # the doom's public record (_record_far_judgement): told, the lord holds it (dossier "On record")
        jdid = case.get("_judgement_deed") or None
        if lord_is_player or not lord_cid:
            return word.send_word(conn, facts=[fact], subjects=people,
                                  origin_id=seat, scope=word.HOUSEHOLD,
                                  kind="court", at_minute=at,
                                  bearer=word.steward_of(conn, seat), deed_id=jdid)
        return word.send_word(conn, facts=[fact], subjects=people,
                              origin_id=county_id, scope=word.FAR,
                              kind="court", sender=lord_cid, at_minute=at, deed_id=jdid)
    except Exception as exc:
        print(f"[justice] word of the court skipped: {exc}")
        return None


def _release_word(conn, cid, d_ord):
    """A term served in the lord's own cells: word of it by mouth."""
    try:
        from db import word
        from db import post_engine
        pid = word._player(conn)
        seat = word.seat_of(conn, pid) if pid else None
        if not seat or cid == pid or post_engine.place_of_char(conn, cid) != seat:
            return None
        return word.send_word(conn, facts=[f"{word.tok(cid)} has served the "
                                           f"term and walks out of the cells."],
                              subjects=[cid], origin_id=seat,
                              scope=word.HOUSEHOLD, kind="gaol_release",
                              at_minute=int(d_ord) * 1440 + 9 * 60)
    except Exception as exc:
        print(f"[justice] word of the release skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# The daily sweep (cursor-guarded, replay-equivalent)
# ---------------------------------------------------------------------------

def daily_pass(conn, today_ord, events):
    """Advance the cursor: sweep dead defendants to 'moot' (M0), let the
    steward doom what the lord ignores (M1), open cell doors whose terms
    have run (M1), and service the month's debts (M1). Every branch is a
    pure function of (world-now, d_ord) — N daily passes == one N-day
    jump."""
    configure(conn)
    state = _load_state(conn)
    cursor = int(state.get("day") or 0)
    if cursor >= today_ord:
        return
    if cursor == 0 or today_ord - cursor > jm.CATCHUP_MAX_DAYS:
        cursor = (today_ord - 1 if cursor == 0
                  else today_ord - jm.CATCHUP_MAX_DAYS)
    for d_ord in range(cursor + 1, today_ord + 1):
        _day_pass(conn, d_ord, today_ord, events, state)
    state["day"] = today_ord
    _save_state(conn, state)


def _word_grievance_lapsing(conn, case_id, d_ord):
    pid = _player_cid(conn)
    if not pid:
        return
    case = case_of(conn, case_id)
    if not case or case.get("state") != "grievance":
        return
    accused = case.get("accused_id") or ""
    if not accused or accused == pid:
        return
    if not _county_lord_is_player(conn, case.get("county_id")):
        return
    if not _lord_knows_accused(conn, pid, case):     # the word NAMES the accused: he must already know him
        return
    det = case.get("detail_obj")
    if not isinstance(det, dict):
        det = {}
    if "lapse_warned" in det:
        return
    accuser = case.get("accuser_id") or ""
    from db import officer_missions as om
    bearer = ""
    for role in ("chancellor", "steward"):
        cand = om.seat_holder(conn, pid, role)
        if cand and cand not in (pid, accused, accuser) and not _dead(conn, cand):
            bearer = cand
            break
    if not bearer:
        return
    import dialogue_dynamic_ext as ddx
    from db import word
    what = _case_what(case)
    if accuser and accuser != pid:
        sent = ddx.fill(ddx.DYN_GRIEVANCE_LAPSING, accuser=word.tok(accuser),
                        accused=word.tok(accused), what=what)
    else:
        sent = ddx.fill(ddx.DYN_GRIEVANCE_LAPSING_NOACC,
                        accused=word.tok(accused), what=what)
    det["lapse_warned"] = int(d_ord)
    if not _write_cold_detail(conn, case_id, det):
        return
    origin = (word.seat_of(conn, pid) or om._fort_of(conn, bearer)
              or case.get("fort_id") or case.get("county_id") or "")
    subjects = [accused] + ([accuser] if accuser and accuser not in (accused, pid) else [])
    # moot once the grievance has lapsed: a warning never arrives after the thing it warns of
    word.send_word(conn, facts=[sent], subjects=subjects, origin_id=origin,
                   scope=word.HOUSEHOLD, kind="grievance_lapsing", bearer=bearer,
                   at_minute=int(d_ord) * 1440,     # its own id per day (see word_own_cause)
                   until=(int(d_ord) + GRIEVANCE_WARN_DAYS + 1) * 1440)


def _lapse_grievances(conn, d_ord, today_ord=None):
    """An unpressed grievance older than jm.GRIEVANCE_LAPSE_DAYS lapses: the
    deed stays on record, nobody brought it to court. Pure of (world,
    d_ord) - N daily passes == one N-day jump. Returns how many lapsed."""
    n = 0
    warn_age = jm.GRIEVANCE_LAPSE_DAYS - GRIEVANCE_WARN_DAYS
    for cid, minted_min in _rows(
            conn, "MATCH (k:CaseNode) WHERE k.state = 'grievance' "
                  "RETURN k.id, coalesce(k.minted_minute, 0) ORDER BY k.id"):
        minted_day = int(minted_min or 0) // 1440
        age = int(d_ord) - minted_day
        if age > jm.GRIEVANCE_LAPSE_DAYS:
            _set_case(conn, cid, state="lapsed")
            n += 1
        elif age == warn_age and (
                today_ord is None
                or int(today_ord) - minted_day <= jm.GRIEVANCE_LAPSE_DAYS):
            try:
                _word_grievance_lapsing(conn, cid, d_ord)
            except Exception as exc:
                print(f"[justice] lapse word skipped: {exc}")
    return n


def _day_pass(conn, d_ord, today_ord, events, state):
    _moot_sweep(conn)
    try:
        _reopen_acquitted(conn)      # CASES C1 gate 7: an acquittal reopens its inquiry
    except Exception as exc:
        print(f"[justice] inquiry reopen skipped: {exc}")
    try:
        _lapse_grievances(conn, d_ord, today_ord=today_ord)
    except Exception as exc:
        print(f"[justice] grievance lapse skipped: {exc}")
    try:
        _cold_sweep(conn, d_ord, today_ord=today_ord)    # CASES C8: an unworked inquiry goes cold
    except Exception as exc:
        print(f"[justice] cold sweep skipped: {exc}")
    try:
        from db import ai_courts
        _ai_cos = ai_courts.capped_ai_courts(conn)
        if _ai_cos:
            ai_courts.npc_bring_tale_daily(conn, d_ord, _ai_cos)
            ai_courts.npc_inquiries_daily(conn, d_ord, _ai_cos)
    except Exception as exc:
        print(f"[justice] capped AI courts pass skipped: {exc}")
    doomed = int(migrate_and_moots(conn, d_ord, events, today_ord=today_ord,
                                   state=state) or 0)
    doomed += int(_shire_pass(conn, d_ord, events, today_ord=today_ord, state=state) or 0)
    if doomed:
        try:
            _reopen_acquitted(conn)      # ...and the acquittals this very day's courts spoke
        except Exception as exc:
            print(f"[justice] inquiry reopen skipped: {exc}")
    try:
        from db import shire_session
        shire_session.day_pass(state, d_ord)
    except Exception as exc:
        print(f"[justice] shire housekeeping skipped: {exc}")
    # C9: the stocks open and the dawn's ropes are done BEFORE the cells'
    # doors (a condemned soul must not be "released" the morning he hangs)
    try:
        from db import punishments
        punishments.day_pass(conn, d_ord, events)
    except Exception as exc:
        print(f"[justice] punishments pass skipped: {exc}")
    _gaol_delivery(conn, d_ord, events)
    _gaol_release(conn, d_ord, events)
    if datetime.date.fromordinal(d_ord).day == 1:
        _service_debts(conn, d_ord, events)


def _gaol_delivery(conn, d_ord, events):
    """Gaol is a waiting room, never the punishment (M6): nobody rots
    uncharged past GAOL_PRETRIAL_MAX_D — the reeve opens the door and the
    matter waits for its moot at liberty."""
    rows = _rows(
        conn,
        "MATCH (k:CaseNode) WHERE k.state = 'bound_over' "
        "RETURN k.id, k.accused_id, coalesce(k.minted_minute, 0), "
        "k.fort_id, k.crime ORDER BY k.minted_minute, k.id")
    due = [r for r in rows
           if r[1] and d_ord - int(r[2] or 0) // 1440 > jm.GAOL_PRETRIAL_MAX_D]
    if not due:
        return
    gaol_until = {
        cid: int(u or 0) for cid, u in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "RETURN c.id, coalesce(c.gaoled_until_day, 0)",
            {"ids": sorted({r[1] for r in due})})}
    for _kid, acc, _minted, fort_id, crime in due:
        if gaol_until.get(acc, 0) > d_ord:
            gaol_until[acc] = 0
            conn.execute("MATCH (c:Character {id: $id}) "
                         "SET c.gaoled_until_day = 0", {"id": acc})
            _let_out_of_cell(conn, acc, d_ord)
            # By mouth (2026-09-23), and only from the lord's own cells.
            if player_holds_soke(conn, fort_id):
                from db import word as _word
                _home_word(conn, fort_id, d_ord,
                           f"{_word.tok(acc)} was held too "
                           f"long uncharged; the reeve has opened the cell "
                           f"door, and the matter of the "
                           f"{jm.case_word(crime)} waits for its "
                           f"moot at liberty.",
                           [acc], "gaol_delivery")


# ---------------------------------------------------------------------------
# The court ladder and the lord's moot (Crimes & Punishment C5a).
#
# The hundred (M3) is FOLDED into the weekly moot: its procedure and dice -
# compurgation (oath-helpers swear for the accused), the evidence, oft-guilty,
# the bot/wite split, the rope - are the moot's, rolled at a SITTING. Every
# roll is keyed on (case, soul): the player's face-to-face canvass and the
# court's own canvass land on the SAME answer, so canvassing buys knowledge
# and reach, never a different world. The shire (below) keeps the ordeal.
# ---------------------------------------------------------------------------

def _is_noble(conn, cid):
    """Noble by blood (Character.is_noble), by a held title, or by being the
    player (who is always noble: main ~19711, player_api ~179). A soul the
    graph does not know is a commoner."""
    if not cid:
        return False
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.is_noble, false), 'Player' IN c.roles",
               {"id": cid})
    if not row:
        return False
    if bool(row[0]) or bool(row[1]):
        return True
    return bool(_one(conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->"
                           "(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1",
                     {"id": cid}))


def _church_court_holds(conn, crime, deed_id="", county_id=""):
    """Does the CHURCH hear this wrong? Yes when the deed itself was named a
    church wrong by the county's law (deeds.law_of -> forum 'church'), or when
    the crime's row is of the 'church' class and the county faith keeps a
    church court (deeds.county_law). A faith with no church court leaves the
    wrong - incest, the only one the law still names there - to the secular
    courts."""
    try:
        from db import deeds
        deed = deeds.get(conn, deed_id) if deed_id else None
        if deed:
            if (deed.get("forum") or "") == "church":
                return True
            county_id = county_id or deed.get("county_id") or ""
        spec = jm.spec_or_none(crime or (deed or {}).get("crime_key") or "")
        if spec and spec.get("class") == jm.CHURCH_CLASS and county_id:
            return bool(deeds.county_law(conn, county_id)[1])
    except Exception as exc:
        print(f"[justice] church forum unread: {exc}")
    return False


def court_for(conn, accused_id, crime=None, deed_id="", county_id=""):
    """THE ONE ROUTING RULE. A church wrong (the deed's forum, or a 'church'
    class crime in a county whose faith keeps a church court - Crimes &
    Punishment C4) goes to the CHURCH court whatever the station; the county
    church head sits for it on Sundays (db/church_court.py, C6). Otherwise a noble
    answers to the shire (a court of peers, bigger than the ruler - the
    player included: accusations against the lord go to his liege's court); a
    commoner to the lord's moot of the county the wrong was done in ('hall' -
    the string is kept to avoid churn; the hundred is retired as a court,
    murder included: the right of the gallows)."""
    if _church_court_holds(conn, crime, deed_id, county_id):
        return "church"
    return "shire" if _is_noble(conn, accused_id) else "hall"


# Cases the moot may hear: ONLY the pressed (Crimes & Punishment C3). A catch
# mints a 'grievance' - the wrong is on record and nobody has brought it to
# court; a witness's or victim's press (deeds.press), a hue raised in the act
# (crime_actions.raise_hue), a murder found (mint_murder_case), a drama
# exposure on the lord's soke (_soke_defers) and a seizure all move it to
# 'accused'. An unpressed grievance lapses (_lapse_grievances).
DOCKET_STATES = ("accused",)


def migrate_hundred_cases(conn):
    """One-time, idempotent (daily pass): any open case still in the retired
    court 'hundred' is re-routed by court_for. A case that lands in the
    moot's 'hall' becomes 'accused' (it was 'bound_over' for a hundred that
    will never sit); one that lands in the 'shire' keeps its state for the
    shire pass. Returns how many were moved."""
    cd = getattr(conn, "__dict__", None)
    if pass_memo.is_active() and cd is not None and cd.get("_sov_hundred_clean"):
        return 0
    moved = 0
    for (cid,) in _rows(
            conn, "MATCH (k:CaseNode) WHERE k.court = 'hundred' "
                  "AND k.state IN ['grievance', 'accused', 'bound_over', "
                  "'tried'] RETURN k.id ORDER BY k.id"):
        case = case_of(conn, cid)
        if not case:
            continue
        court = court_for(conn, case["accused_id"], case["crime"])
        if court == "hall":
            _set_case(conn, cid, court="hall", state="accused")
        else:
            _set_case(conn, cid, court="shire")
        moved += 1
    if moved == 0 and pass_memo.is_active() and cd is not None:
        cd["_sov_hundred_clean"] = True
    return moved


def charge_names_doer(conn, case):
    """Does this case's charge rest on a deed that NAMES its accused, as the accuser knows it?
    (deeds book review, 11-26.) Until a suspect could be charged from an inquiry, the accused was
    always the deed's own doer, so a court could read the deed out. Now the lord may charge
    whoever he has settled on: the case's deed may name ANOTHER soul (a culprit he never found),
    or nobody he knows. Reading that deed out to the hall would hand everyone the real culprit,
    and would tell the lord whether he judged rightly. So the deed is taught to a court's audience
    only when (a) the accused is among its doers as the deed stands for those who hold it
    (deeds.cast_of: a tale's alleged, a true deed's own), and (b) for a charge born of an inquiry,
    the accuser himself holds the deed with its doer known. Both tests read what the ACCUSER
    knows, never whether the charge is true: a tale and a true deed answer alike."""
    try:
        from db import deeds
        accused = case.get("accused_id") or ""
        did = _deed_id_of(conn, case)
        if not accused or not did:
            return False
        det = case.get("detail_obj") or {}
        accuser = case.get("accuser_id") or ""
        if det.get("inquiry") and accuser and deeds.via_of(conn, accuser, did) in (
                "", "saw_unknown", "told_unknown", "pieced_unknown"):
            return False
        deed = deeds.get(conn, did)
        if not deed:
            return False
        return any(c == accused and r in deeds.DOER_ROLES
                   for c, r in deeds.cast_of(conn, deed))
    except Exception as exc:
        print(f"[justice] charge_names_doer skipped: {exc}")
        return False


def _deed_id_of(conn, case):
    did = case.get("deed_id")
    if did:
        return did
    row = _one(conn, "MATCH (k:CaseNode {id: $id}) RETURN k.deed_id",
               {"id": case["id"]})
    return row[0] if row and row[0] else ""


def _glad_swears(conn, case, deed_id, cid):
    """A beneficiary of the deed on trial swears for the accused WITHOUT A
    ROLL only on a friend's terms (matters epic A3.9): he is not the
    victim's kin or spouse, he thinks no ill of the accused, and he is not
    merely glad of the VICTIM's harm - a rival of the victim (GLAD_RULES
    'victim_rivals') swears without a roll only if he knows the deed.
    Before GLAD_RULES every beneficiary was a gift-taker or a war claimant,
    so the old 'every beneficiary swears at 1.0' held by construction; with
    an heir glad of a murder it would have him swear for his father's
    killer. The SUPPORTS design's gift-taker (the steward feeding the
    chaplain, who swears to the man without knowing where the coin came
    from) still swears. One who fails these is an ordinary candidate (the
    keyed roll)."""
    try:
        from db import deeds
        victim = case.get("victim_id") or ""
        if victim and (cid == victim or deeds._kin(conn, cid, victim)):
            return False
        accused = case.get("accused_id") or ""
        if accused and deeds._score(conn, cid, accused, "OPINION_OF") < 0:
            return False
        if victim and deeds._rivals(conn, cid, victim):
            return bool(_one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->"
                                   "(d:Deed {id: $d}) RETURN d.id",
                             {"c": cid, "d": deed_id}))
        return True
    except Exception as exc:
        print(f"[justice] glad oath test skipped: {exc}")
        return False


def moot_docket(conn, county_id, before_minute=None, lord_view=False,
                grace_min=None, now_min=None):
    """The county's moot docket: open 'hall' cases against a named soul, in
    that county, sorted by (a case the lord marked 'hear it next week'
    first, severity desc, minted_minute asc, id). heard = docket[:
    MOOT_HEARD_PER_SITTING]; read = the rest. `before_minute` keeps a case
    minted after a sitting out of it (replay-equivalence for NPC moots).
    `lord_view`: in a county the PLAYER holds, only cases he has been told
    of (lord_view_ok; `grace_min`/`now_min` let a long-untold one through).
    A no-op in any other lord's county."""
    if not county_id:
        return []
    if lord_view:
        try:
            lord_view = bool(_county_lord(conn, county_id)[2])
        except Exception as exc:
            print(f"[justice] docket lord test skipped: {exc}")
            lord_view = False
    if lord_view:
        pid = _player_cid(conn)
        # cases pressed since the page's last look (overnight, or after its word
        # of the day) are the chancellor's before the Roll or the 00:05 seeding
        # reads the docket
        if now_min is not None:
            _intake_min = now_min
        else:
            try:
                from db import drama_engine as _de_in
                _intake_min = _de_in.now_abs(conn)
            except Exception:
                _intake_min = before_minute or 0
        chancellor_intake(conn, pid, _intake_min)
        return [k for k in moot_docket(conn, county_id, before_minute)
                if lord_view_ok(conn, k, pid, now_min, grace_min)]
    params = {"c": county_id}
    where = ("k.court = 'hall' AND k.county_id = $c AND k.accused_id <> '' "
             "AND k.state IN ['accused']")
    if before_minute is not None:
        where += " AND k.minted_minute < $before"
        params["before"] = int(before_minute)
    out = []
    for (cid,) in _rows(conn, f"MATCH (k:CaseNode) WHERE {where} "
                              f"RETURN k.id ORDER BY k.id", params):
        case = case_of(conn, cid)
        if case and not (case.get("detail_obj") or {}).get("doom_applied"):
            out.append(case)
    out.sort(key=lambda k: (
        0 if (k.get("detail_obj") or {}).get("hear_next") else 1,
        -int(jm.classify(k["crime"])["severity"]),
        int(k.get("minted_minute") or 0), k["id"]))
    return out


def moot_split(docket):
    """(heard, read): the most severe MOOT_HEARD_PER_SITTING before the
    judge, the rest read out and doomed by the Chancellor. A case the lord's
    chancellor has taken (detail.chancellor_took) whose crime is below
    jm.CHANCELLOR_FORWARD_SEVERITY is never heard (one at or above it ranks like
    any other): the chancellor reads and dooms it - unless the lord himself
    marked it 'hear it at the moot' (detail.hear_next, the Moot Roll's click)."""
    n = jm.MOOT_HEARD_PER_SITTING
    rest = []
    for k in docket:
        det = k.get("detail_obj") or {}
        if (det.get("chancellor_took") and not det.get("hear_next")
                and int(jm.classify(k["crime"])["severity"])
                < jm.CHANCELLOR_FORWARD_SEVERITY):
            continue
        rest.append(k)
    heard = list(rest[:n])
    kept = {id(k) for k in heard}
    return heard, [k for k in docket if id(k) not in kept]


def _kin_neighbors(g, a):
    out = set(g.pc.get(a, ()))
    out.update(g.pp.get(a, ()))
    out.update(g.cc.get(a, ()))
    out.update(g.cp.get(a, ()))
    out.update(g.mar.get(a, ()))
    return out


def _is_kin(conn, a, b):
    if pass_memo.is_active():
        from db import kin
        g = kin.graph(conn)
        return (b in g.pc.get(a, ()) or b in g.pp.get(a, ())
                or b in g.cc.get(a, ()) or b in g.cp.get(a, ())
                or b in g.mar.get(a, ()))
    return bool(_one(conn,
                     "MATCH (x:Character {id: $a})-"
                     "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-"
                     "(y:Character {id: $b}) RETURN y.id LIMIT 1",
                     {"a": a, "b": b}))


def oath_candidates(conn, case):
    """Who might swear with the accused: kin first (blood leans in), then
    fellow souls of the accused's own fort/settlement. Deterministic order,
    capped — the court's reach is finite; the player's is not."""
    accused = case["accused_id"]
    skip = {accused, case.get("accuser_id") or "", case.get("victim_id") or ""}
    if pass_memo.is_active():
        from db import kin as _kin
        g = _kin.graph(conn)
        kin_ids = sorted(_kin_neighbors(g, accused) - g.dead)
    else:
        kin_ids = [r[0] for r in _rows(
            conn, "MATCH (x:Character {id: $a})-"
                  "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(y:Character) "
                  "WHERE coalesce(y.is_dead, false) = false "
                  "RETURN DISTINCT y.id ORDER BY y.id", {"a": accused})]
    near = []
    home = _one(conn, "MATCH (c:Character {id: $a})-[:LOCATED_IN]->"
                      "(l:LocationNode) RETURN l.id", {"a": accused})
    if home:
        near = [r[0] for r in _rows(
            conn, "MATCH (y:Character)-[:LOCATED_IN]->"
                  "(l:LocationNode {id: $l}) "
                  "WHERE coalesce(y.is_dead, false) = false "
                  "AND y.id <> $a RETURN y.id ORDER BY y.id LIMIT 30",
            {"l": home[0], "a": accused})]
    # SUPPORTS (1.8): the glad swear first - beneficiaries of the deed on
    # trial who are in the court's reach (kin or near) lead the canvass.
    glad = set()
    try:
        did = _deed_id_of(conn, case)
        if did:
            from db import supports
            glad = {c for c in supports.living_beneficiaries(conn, did)
                    if _glad_swears(conn, case, did, c)}
    except Exception as exc:
        print(f"[justice] glad canvass skipped: {exc}")
        glad = set()
    pool = kin_ids + near
    pool = [c for c in pool if c in glad] + [c for c in pool if c not in glad]
    cand_ids = list(dict.fromkeys(c for c in pool if c and c not in skip))
    minor_ids = set()
    if cand_ids:
        try:
            from db import ages as _ages, drama_engine as _de, household_roles as _hr
            today = _de.date_of_abs(_de.now_abs(conn))
            for _cid, _dob in _rows(
                    conn, "MATCH (c:Character) WHERE c.id IN $ids "
                          "RETURN c.id, c.dob", {"ids": cand_ids}):
                _age = _hr._age_on(_dob, today) if _dob is not None else None
                if _ages.is_minor(_age):
                    minor_ids.add(_cid)
        except Exception as exc:
            print(f"[justice] oath age filter skipped: {exc}")
    out = [cid for cid in cand_ids if cid not in minor_ids][:jm.OATH_CANDIDATE_CAP]
    return out


def _oath_ctx(conn, case, helpers):
    """Preload deed beneficiaries, kin set, and (OPINION_OF, TRUST_OF, FEAR_OF)
    in bulk for a case's oath canvass."""
    accused = case["accused_id"]
    accuser = case.get("accuser_id") or ""
    did = _deed_id_of(conn, case)
    bens = set()
    if did:
        try:
            from db import supports
            bens = set(supports.living_beneficiaries(conn, did))
        except Exception as exc:
            print(f"[justice] supporters unread: {exc}")
    hlist = sorted({c for c in (helpers or ()) if c})
    if pass_memo.is_active():
        from db import kin as _kin
        kin_set = _kin_neighbors(_kin.graph(conn), accused)
    elif hlist and accused:
        kin_set = {r[0] for r in _rows(
            conn, "MATCH (x:Character {id: $a})-"
                  "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(y:Character) "
                  "WHERE y.id IN $ids RETURN DISTINCT y.id",
            {"a": accused, "ids": hlist})}
    else:
        kin_set = set()
    op, tr, fear = {}, {}, {}
    if hlist and accused:
        targets = [accused] + ([accuser] if accuser and accuser != accused else [])
        try:
            for a, b, lbl, sc in _rows(
                    conn,
                    "MATCH (a:Character)-[e:OPINION_OF|TRUST_OF|FEAR_OF]->(b:Character) "
                    "WHERE a.id IN $ids AND b.id IN $t "
                    "RETURN a.id, b.id, label(e), e.score",
                    {"ids": hlist, "t": targets}):
                v = sc or 0
                if b == accused:
                    if lbl == "OPINION_OF":
                        op.setdefault(a, v)
                    elif lbl == "TRUST_OF":
                        tr.setdefault(a, v)
                if accuser and b == accuser and lbl == "FEAR_OF":
                    fear.setdefault(a, v)
        except Exception:
            op = tr = fear = None
    return {"did": did, "bens": bens, "kin": kin_set,
            "op": op, "tr": tr, "fear": fear}


def oath_answer(conn, case, helper_cid, _ctx=None):
    """THE oath roll for (case, helper) — keyed once, same answer whether
    the court canvasses or the player asks face to face."""
    from db import challenge as ch
    accused = case["accused_id"]
    # SUPPORTS (1.8): a living beneficiary of the deed on trial swears for
    # the accused - no roll - unless he is Honest (he will not perjure).
    # Never the wronged: the accuser and victim are not asked at all.
    if helper_cid not in (case.get("accuser_id"), case.get("victim_id")):
        try:
            did = _ctx["did"] if _ctx is not None else _deed_id_of(conn, case)
            if did:
                from db import supports
                in_bens = (helper_cid in _ctx["bens"] if _ctx is not None
                           else helper_cid in supports.living_beneficiaries(conn, did))
                if in_bens and _glad_swears(conn, case, did, helper_cid):
                    if supports.is_honest(conn, helper_cid):
                        return False, 0.0
                    return True, 1.0
        except Exception as exc:
            print(f"[justice] supporters unread: {exc}")
    if _ctx is not None and _ctx["op"] is not None:
        op = _ctx["op"].get(helper_cid, 0)
        tr = _ctx["tr"].get(helper_cid, 0)
        fear = _ctx["fear"].get(helper_cid, 0) if case.get("accuser_id") else 0
    else:
        rel = ch._rel(conn, helper_cid, accused, only=("opinion", "trust"))
        op, tr = rel["opinion"], rel["trust"]
        fear = (ch._rel(conn, helper_cid, case["accuser_id"], only=("fear",))["fear"]
                if case.get("accuser_id") else 0)
    is_k = (helper_cid in _ctx["kin"] if _ctx is not None
            else _is_kin(conn, helper_cid, accused))
    p = jm.oath_swear_p(op, tr, fear, is_k, is_household=False)
    return h01(f"{case['id']}|oath|{helper_cid}") < p, p


def _oath_barred(conn, case):
    """Red-hand catches (an identified eyewitness at the deed) and the
    oft-guilty cannot swear their way out — the iron for them."""
    det = case.get("detail_obj") or {}
    if det.get("identified") or det.get("red_hand"):
        return True
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.oft_guilty, 0)",
               {"id": case["accused_id"]})
    return bool(row) and int(row[0]) >= jm.OFT_GUILTY_BAR


def _ordeal(conn, case):
    """The hot iron. Piety steadies the hand; a hot church reads guilt."""
    prow = _one(conn, "MATCH (c:Character {id: $id}) "
                      "RETURN coalesce(c.piety, 50)",
                {"id": case["accused_id"]})
    piety = int(prow[0]) if prow else 50
    fervor = 50
    try:
        from db import religion
        from db import religion_catalog as rcat
        faith = religion.fort_faith(conn, case["fort_id"]) if \
            case.get("fort_id") else None
        if faith:
            fervor = religion._fervor_of(conn, rcat.resolve_id(faith))
    except Exception:
        pass
    p = jm.ordeal_clean_p(piety, fervor)
    return h01(f"{case['id']}|ordeal") < p, p


@pass_memo.memo(
    "justice.county_lord",
    r"HOLDS_TITLE|CAPITAL_LOCATION|CONTAINS|TitleNode|DE_FACTO_VASSAL_OF|independent_since|roles|is_dead",
)
def _county_lord(conn, county_id):
    """(lord_cid, title_id, is_player, liege_holder_cid) for the county's
    own title — the wite splits between them."""
    row = _one(conn,
               "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
               "-[:CAPITAL_LOCATION]->(cap:LocationNode)"
               "<-[:CONTAINS]-(county:LocationNode {id: $c}) "
               "RETURN h.id, t.id, 'Player' IN h.roles "
               "ORDER BY t.id LIMIT 1", {"c": county_id})
    if not row:
        row = _one(conn,
                   "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
                   "-[:CAPITAL_LOCATION]->(cap:LocationNode {id: $c}) "
                   "RETURN h.id, t.id, 'Player' IN h.roles "
                   "ORDER BY t.id LIMIT 1", {"c": county_id})
    if not row:
        return None, None, False, None
    from db import lieges
    # the LIVING holder of the county title's liege (none if it won its
    # independence)
    liege = lieges.holder_of(conn, lieges.title_liege(conn, row[1]))
    return row[0], row[1], bool(row[2]), liege


# A doom that WRONGS the deed's beneficiaries (matters epic A3.5): only a
# GUILTY doom. A pardon, an acquittal, a bind-over, an abjuration move nothing.
GUILTY_DOOMS = frozenset({
    "guilty", "guilty_wergild", "executed", "condemned", "outlawed",
    "bot", "wite", "wergild", "gaol", "hang", "stocks", "flog", "brand",
    "banish"})
GLAD_WRONGED_CAP = 8          # at most this many beneficiaries resent one doom


def _judge_of(conn, case, by=""):
    """Who doomed the case: the judge stamped on it (`judged_by`, set by
    apply_doom and doom_at_sitting), else the shire's sheriff for the shire,
    else the county's lord, else the soke lord of the fort. '' when nobody."""
    detail = case.get("detail_obj") or {}
    if detail.get("judged_by"):
        return detail["judged_by"]
    county = case.get("county_id") or ""
    if by == "shire":
        # the shire's judge of record is its sheriff, never the county lord
        # (that would blame the player for a doom of the shire)
        if not county:
            return ""
        try:
            from db import shire_session
            return shire_session.sheriff_of(conn, county, create=True) or ""
        except Exception as exc:
            print(f"[justice] sheriff unread for {county}: {exc}")
            return ""
    lord = _county_lord(conn, county)[0] if county else None
    if not lord and case.get("fort_id"):
        lord = _soke_lord(conn, case["fort_id"])[0]
    return lord or ""


def _wrong_glad(conn, case_id, doom, by=""):
    """A GUILTY doom wrongs the deed's beneficiaries (matters epic A3.5): each
    LIVING beneficiary (from deeds.cast_of — true or alleged alike, guarded by
    charge_names_doer) who HEARD/KNOWS the doom (hall/audience/case/judgement)
    and holds the deed (not disbelieved) takes DISMISS_STAKE_PTS['supporter']
    of OPINION_OF the judge. Skipped: the victim's kin and spouse (not sorry),
    the accused, the judge, the player. At most GLAD_WRONGED_CAP a doom; once
    per (case, beneficiary) - the case detail's `glad_wronged` list is the
    marker, read FRESH so a replayed doom can never double it. Runs after the
    doom is written, outside any transaction. -> the cids who resented it."""
    if doom not in GUILTY_DOOMS:
        return []
    try:
        case = case_of(conn, case_id)
        if not case:
            return []
        did = _deed_id_of(conn, case)
        if not did or not charge_names_doer(conn, case):
            return []
        judge = _judge_of(conn, case, by)
        if not judge:
            return []
        from db import deeds, supports, council_engine, punishments, herald
        from db import drama_engine as de
        detail = case.get("detail_obj") or {}
        done = list(detail.get("glad_wronged") or [])
        victim = case.get("victim_id") or ""
        accused = case.get("accused_id") or ""
        pts = int(council_engine.DISMISS_STAKE_PTS["supporter"])
        # User's rule (WP-TRUTH): read only souls who heard/know the doom and
        # beneficiaries from cast_of (never truth-only INVOLVED_IN globally).
        # FIX-A: not punishments.case_audience - its deeds.seen_by scan reaches every
        # eyewitness world-wide, who never heard this doom (the beneficiary alive check
        # is made below)
        heard_doom = {c for c in (case.get("accuser_id"), victim) if c}
        try:
            _cl = _county_lord(conn, case.get("county_id") or "")[0]
            if _cl:
                heard_doom.add(_cl)
        except Exception:
            pass
        for w in detail.get("witnesses") or ():
            if isinstance(w, dict) and w.get("cid"):
                heard_doom.add(w["cid"])
        for s in detail.get("sworn") or ():
            if isinstance(s, dict) and s.get("cid"):
                heard_doom.add(s["cid"])
        for c in detail.get("oaths_sworn") or ():
            if c:
                heard_doom.add(c)
        fort = case.get("fort_id") or ""
        if fort:
            heard_doom.update(herald.souls_in(conn, herald.place_nodes(conn, fort)))
        for (jc,) in _rows(
                conn, "MATCH (c:Character)-[:KNOWS_DEED]->(jd:Deed {kind: 'judgement'}) "
                      "WHERE jd.ref_id = $k RETURN c.id", {"k": case_id}):
            if jc:
                heard_doom.add(jc)
        bens = sorted({c for c, r in deeds.cast_of(conn, did)
                       if r == "beneficiary" and supports._alive(conn, c)})
        wc = deeds.has_word_cols(conn)
        out = []
        for b in bens:
            if len(out) >= GLAD_WRONGED_CAP:
                break
            if b in done or b in (judge, accused, victim):
                continue
            if _is_player_cid(conn, b):
                continue
            if b not in heard_doom:
                continue
            if victim and deeds._kin(conn, b, victim):
                continue
            via_b = deeds.via_of(conn, b, did)
            if not via_b:
                continue
            if wc and deeds.belief_of(via_b, deeds.belief_held(conn, b, did)) == "disbelieved":
                continue
            # Only the accused's FRIENDS are sorry he is doomed - the same test
            # the oath rail uses (a rival glad of the victim's harm is not).
            if not _glad_swears(conn, case, did, b):
                continue
            de._bump_edge(conn, b, judge, "OPINION_OF", pts)
            out.append(b)
        if out:
            detail["glad_wronged"] = done + out
            _set_case(conn, case_id, detail=json.dumps(detail))
        return out
    except Exception as exc:
        print(f"[justice] glad wronged by the doom skipped: {exc}")
        return []


def _crooked_judge(conn, case, judge_id):
    """True when the judge is crooked in this case (matters epic A3.6): the
    SAME rule finance_audit uses on its auditor (supports.audit_support) -
    he is himself a living beneficiary of the deed on trial, or he OWES one
    (opinion of him >= supports.OWES_SCORE, or kin). The accused is never
    counted, and neither are the victim's own kin: the heir of a murdered man
    is glad of the death but wronged by it, and owing him is no reason to
    spare the killer. The player never sits through this (he dooms by chip)."""
    if not judge_id or _is_player_cid(conn, judge_id):
        return False
    try:
        did = _deed_id_of(conn, case)
        if not did or not charge_names_doer(conn, case):
            return False
        from db import deeds, supports
        accused = case.get("accused_id") or ""
        victim = case.get("victim_id") or ""
        bens = set()
        for b in sorted({c for c, r in deeds.cast_of(conn, did)
                         if r == "beneficiary" and supports._alive(conn, c)}):
            if b == accused or b == victim:
                continue
            if victim and deeds._kin(conn, b, victim):
                continue
            # Only beneficiaries who would stand by the ACCUSED bend a judge -
            # the oath rail's own friend test (Argon W1: a victim's rival is
            # glad of the deed, not a friend of the doer).
            if not _glad_swears(conn, case, did, b):
                continue
            bens.add(b)
        if judge_id in bens:
            return True
        return any(supports._opinion(conn, judge_id, b) >= supports.OWES_SCORE
                   or supports._is_kin(conn, judge_id, b)
                   for b in sorted(bens))
    except Exception as exc:
        print(f"[justice] crooked judge test skipped: {exc}")
        return False


def _is_rumour_case(conn, case):
    """True when `case` is a pressed rumour (marked `detail.rumour_deed` or
    linked to a Deed with `rumour = true`)."""
    if not case:
        return False
    detail = case.get("detail_obj") or {}
    if detail.get("rumour_deed"):
        return True
    try:
        from db import deeds
        did = _deed_id_of(conn, case)
        if did:
            d = deeds.get(conn, did)
            if d and d.get("rumour"):
                return True
    except Exception:
        pass
    return False


def _on_case_acquitted(conn, case, did, d_ord, minute=None, judge_id=None):
    """ANY case ACQUITTED, by any court - the moot (_settle, apply_doom),
    the shire, the church (church_court._settle) - user's rule (WP-TRUTH):
    true deeds and tales play identically. Every non-player soul in the
    court's audience whose edge is hearsay (`via not in ('did', 'saw',
    'saw_unknown', 'confessed', 'evidence', 'worldgen')`) and neither 'certain'
    nor already 'disbelieved' moves to 'heard' (undecided
    / doubting in BELIEF_W); eyewitnesses keep their own eyes, and the player
    keeps his own mark. Slander is minted ONLY against a witness caught
    cracking on the stand (`detail.cracked` - observable courtroom retraction,
    never hidden truth `rumour_origin`/`rumour_by`/`exposed`), identically for
    true deeds and tales. Never raises. -> the first slander id."""
    try:
        from db import deeds, punishments
        if not did:
            did = _deed_id_of(conn, case)
        if not did:
            return ""
        deed = deeds.get(conn, did)
        if minute is None or int(minute) <= 0:
            minute = int(d_ord) * 1440 + 600
        minute = int(minute)
        extra = [judge_id] if judge_id else ()
        aud = list(punishments.case_audience(conn, case, extra=extra))
        accused = case.get("accused_id") or ""
        if accused and accused not in aud:
            aud.append(accused)
        if charge_names_doer(conn, case):
            punishments._learn_all(conn, case, aud, minute, deed_id=did)
            # Only those who HEARD the verdict doubt it - a soul three counties
            # off has not heard the court (no omniscience). Never overwrite the
            # player's own mark, an eyewitness's own eyes, or a prior disbelief.
            for cid in sorted(c for c in set(aud) if c):
                if _is_player_cid(conn, cid):
                    continue
                via_c = deeds.via_of(conn, cid, did)
                # FIX-A: a confession heard, evidence in hand or the world's own past is
                # certainty of her own, like her eyes - an acquittal never downgrades it
                if not via_c or via_c in ("did", "saw", "saw_unknown", "confessed",
                                          "evidence", "worldgen"):
                    continue
                cur_bel = deeds.belief_of(via_c, deeds.belief_held(conn, cid, did))
                if cur_bel not in ("disbelieved", "certain"):
                    deeds.set_belief(conn, cid, did, "heard", minute=minute)
        fresh = case_of(conn, case["id"]) or {}
        det = fresh.get("detail_obj") or {}
        cracked = [c for c in (det.get("cracked")
                               or (case.get("detail_obj") or {}).get("cracked")
                               or ()) if c and c != accused]
        if not cracked or not accused:
            return ""
        slander_id = ""
        for liar in cracked:
            sid = f"deed_slander_{deeds.h(f'slander|{did}|{liar}|{accused}')}"
            rec_id = deeds.record(
                conn, "slander", liar, victim_id=accused,
                place_id=(deed or {}).get("place_id") or "",
                fort_id=(deed or {}).get("fort_id") or case.get("fort_id") or "",
                county_id=(deed or {}).get("county_id") or case.get("county_id") or "",
                minute=minute, ref_id=did, deed_id=sid) or ""
            if rec_id:
                if not slander_id:
                    slander_id = rec_id
                # the wronged man and the court saw the witness crack on the stand
                hearers = [cid for cid in aud if cid and cid != liar]
                if hearers:
                    try:
                        deeds.learn_batch(conn, hearers, rec_id, "saw", minute, queue=False)
                    except Exception as exc:
                        print(f"[justice] slander word skipped: {exc}")
        if slander_id and isinstance(det.get("doom"), dict):
            det["doom"]["slander_id"] = slander_id
            _set_case(conn, case["id"], detail=json.dumps(_fit_detail(det)))
            case["detail_obj"] = det
        return slander_id
    except Exception as exc:
        print(f"[justice] acquittal side-effects skipped: {exc}")
        return ""


_on_rumour_acquitted = _on_case_acquitted


def _strip_convicted_reeve(conn, case, doom, d_ord):
    """Bug #19: a settlement/village reeve or mayor convicted of embezzlement
    loses office immediately and is replaced so they cannot keep skimming."""
    if doom not in GUILTY_DOOMS or (case or {}).get("crime") != "embezzlement":
        return []
    accused = (case or {}).get("accused_id") or ""
    if not accused:
        return []
    try:
        from db import reeves, reeve_choosing
        sids = reeves.heads_of(conn, accused)
        if not sids:
            return []
        replaced = []
        for sid in sids:
            conn.execute(
                "MATCH (c:Character {id: $c})-[h:HEADS]->(l:LocationNode {id: $s}) DELETE h",
                {"c": accused, "s": sid},
            )
            reeves._sync_office_roles(conn, accused)
            pick = reeve_choosing.candidates(conn, sid, {accused}, d_ord)
            if pick:
                new_cid = reeves.set_reeve(conn, sid, pick[0][0], kind="reeve", day_ord=d_ord)
            else:
                new_cid = reeves.ensure_reeve(conn, sid)
            replaced.append((sid, new_cid or ""))
        reeves.reset_notables_memo()
        return replaced
    except Exception as exc:
        print(f"[justice] reeve removal skipped ({accused}): {exc}")
        return []


def _settle(conn, case, doom, d_ord, extra=None, by="moot"):
    # C5g-1 (§10f 1): any case is settled as the court found it - proof decides,
    # and a wrong verdict stands; EVERY acquittal runs _on_case_acquitted below
    is_rumour = _is_rumour_case(conn, case)
    detail = case.get("detail_obj") or {}
    if is_rumour:
        detail["rumour_deed"] = True
    detail["doom_applied"] = True
    d = {"kind": doom, "by": by, "day": int(d_ord)}
    d.update(extra or {})
    detail["doom"] = d
    _set_case(conn, case["id"], state="settled", detail=json.dumps(detail))
    _did = ""
    try:
        from db import deeds
        _did = case.get("deed_id")
        if not _did:
            _row = _one(conn, "MATCH (k:CaseNode {id: $id}) RETURN k.deed_id",
                        {"id": case["id"]})
            _did = _row[0] if _row else ""
        if _did:
            _abs, _by = deeds.outcome_of_doom(doom, extra or {})
            deeds.set_outcome(conn, _did, doom, absolved=_abs, absolved_by=_by)
    except Exception as exc:
        print(f"[deeds] case outcome skipped: {exc}")
    if doom in ACQUITTAL_KINDS:
        case["detail_obj"] = detail
        _on_case_acquitted(
            conn, case, _did, d_ord, minute=(extra or {}).get("minute"),
            judge_id=(extra or {}).get("judge_id") or detail.get("judged_by"))
    # the pre-trial hold ends with the doom (a gaol doom re-sets its own)
    conn.execute("MATCH (c:Character {id: $id}) "
                 "SET c.gaoled_until_day = 0", {"id": case["accused_id"]})
    if doom != "gaol":
        _let_out_of_cell(conn, case["accused_id"], d_ord)
    if doom in ACQUITTAL_KINDS:
        release_case_prisoner(conn, case, d_ord)
    _wrong_glad(conn, case["id"], doom, by)
    _strip_convicted_reeve(conn, case, doom, d_ord)
    _record_far_judgement(conn, case, doom, d_ord, by, extra)


def _record_far_judgement(conn, case, doom, d_ord, by, extra=None):
    """THE PUBLIC RECORD of a court the lord does not sit in (11-29): the shire, or another lord's moot.
    Minted with no witnesses and no doer taught - nobody learns it here, so nobody reacts (no drift
    across a world of AI moots); the lord knows it only when word of the doom reaches him, as
    _court_word carries its id (case['_judgement_deed']). His own county's moot and any doom he WATCHED
    (_QUIET) record their own judgement from the chair (town_court.witness_judgement), never here."""
    if getattr(_QUIET, "on", False):
        return ""
    try:
        county = case.get("county_id") or ""
        detail = case.get("detail_obj") or {}
        if by == "shire":
            court = ["court:shire"]
            actor = detail.get("judged_by") or ""
            if not actor and county:
                from db import shire_session
                actor = shire_session.sheriff_of(conn, county, create=True) or ""    # as shire_doom_guilty stamps him
        else:
            lord, _t, lord_is_player, _l = (_county_lord(conn, county) if county
                                            else (None, None, False, None))
            if lord_is_player or not county:
                return ""
            # court:keep rides second: an NPC lord's moot IS a keep's hall (the deed's own line)
            court = ["court:npc_moot", "court:keep"]
            actor = detail.get("judged_by") or (extra or {}).get("judge_id") or lord or ""
        pid = _player_cid(conn)
        if not actor or actor == pid:
            return ""           # never a doom on the lord's name he did not speak
        daily_moot = bool(getattr(_DAILY_MOOT, "on", False))
        if daily_moot and by != "shire":
            from db import ai_courts
            if not ai_courts.should_record_far_judgement(conn, case):
                return ""       # AFK-1129: skip distant non-capped commoner judgement DeedNodes
        from db import town_court
        at_min = int(d_ord) * 1440 + 12 * 60
        did = town_court.record_judgement(
            conn, case, doom, actor, at_min, court,
            teach_doers=False, fort_id=case.get("fort_id") or "", county_id=county) or ""
        if did:
            case["_judgement_deed"] = did
            if daily_moot and by != "shire":
                from db import ai_courts
                ai_courts.npc_moot_witnesses(conn, case, actor, did, at_min)
        return did
    except Exception as exc:
        print(f"[justice] far judgement not recorded ({case.get('id')}): {exc}")
        return ""


def _apply_gaol_dismissal(conn, case, accused, d_ord):
    """When a gaol doom is given at the moot or shire, dismiss any
    household office and bed (identical to apply_doom's hall gaol doom),
    keeping convicted felons out of household office."""
    fort_id = case.get("fort_id") or ""
    if not fort_id:
        try:
            from db import post_engine as _pe
            fort_id = _pe.place_of_char(conn, accused) or ""
        except Exception:
            fort_id = ""
    try:
        from db import drama_engine as de
        de.apply_dismissal(conn, fort_id, accused, int(d_ord) * 1440,
                           f"doom|{case['id']}", move_home=False)
    except Exception as exc:
        print(f"[justice] gaol dismissal skipped: {exc}")


def _court_label(court):
    """What a court is called in the word sent to the lord."""
    return "shire" if court == "shire" else "moot"


def _the_court(court):
    return "the shire" if court == "shire" else "the lord's moot"


def _execute(conn, case, county_id, d_ord, events, by):
    """The rope (M6) - rare by design - through the ONE kill gate, with the
    cell as fallback when the gate defers. A court may now hang the player
    even if he did not attend: succession exists since Epic A (The Heir);
    a death passes play to the heir, so the doom stands as pronounced.
    Settles the case and returns the doom that was written on it."""
    accused = case["accused_id"]
    word = jm.case_word(case["crime"])
    court_name = _the_court(by)
    # A court may now hang the player even if he did not attend (Epic A,
    # The Heir): succession exists; a death passes play to the heir.
    executed = False
    try:
        from db.death_engine import kill
        r = kill(conn, accused, "execution", at_minute=d_ord * 1440 + 660)
        executed = r is not None and not r.get("deferred")
    except Exception as exc:
        print(f"[justice] execution fell to the cell: {exc}")
    if executed:
        _settle(conn, case, "executed", d_ord, by=by)
        _court_word(conn, case, county_id, d_ord,
                    f"{court_name.capitalize()} spoke the last doom over "
                    f"{_tok(accused)} in the matter of the {word}: the "
                    f"rope, and unhallowed ground.")
        # A hanging quiets the county's roads by one outlaw's worth
        # (finances II, D4) — the rope, not the banishment, is the deterrent.
        if county_id:
            try:
                from db import finance_engine as _fe_hx
                from db import finance_roads as _fr_hx
                _fstate = _fe_hx._load_state(conn)
                _fr_hx.note_ambush_won(_fstate, county_id)
                _fe_hx._save_state(conn, _fstate)
            except Exception as exc:
                print(f"[justice] roads note skipped: {exc}")
        return (case_of(conn, case["id"])["detail_obj"].get("doom") or {})
    # the gate deferred or failed: the cell holds them for the rope
    days = 7
    conn.execute("MATCH (c:Character {id: $id}) "
                 "SET c.gaoled_until_day = $d",
                 {"id": accused, "d": d_ord + days})
    _apply_gaol_dismissal(conn, case, accused, d_ord)
    _settle(conn, case, "condemned", d_ord, {"days": days}, by=by)
    _court_word(conn, case, county_id, d_ord,
                f"The last doom is spoken over {_tok(accused)} in the "
                f"matter of the {word}; the cells hold them for the rope.")
    return (case_of(conn, case["id"])["detail_obj"].get("doom") or {})


def record_perjury(conn, case, sworn, d_ord):
    """Crimes & Punishment C4: every soul who SWORE as an oath-helper for an
    accused the court has now found guilty (or doomed) swore falsely. Each
    gets a 'perjury' deed (actor the helper, victim the accuser, the accuser
    knowing it) - a deed, NO case: it is pressed like any other. Idempotent
    per (case, helper). The accused and the accuser can never be their own
    helpers. Returns the deed ids recorded.
    User's rule (WP-TRUTH): a guilty doom plays identically right or wrong, so
    a tale's conviction records perjury on oath-helpers just like a true deed."""
    out = []
    try:
        from db import deeds
        detail = case.get("detail_obj") or {}
        helpers = list(dict.fromkeys(
            list(sworn or ()) + list(detail.get("oaths_sworn") or ())))
        accuser = case.get("accuser_id") or ""
        skip = {case.get("accused_id") or "", accuser,
                case.get("victim_id") or ""}
        minute = int(d_ord) * 1440 + jm.MOOT_HOUR * 60
        accused = case.get("accused_id") or ""
        for helper in helpers:
            if not helper or helper in skip:
                continue
            # The accused is the one soul who certainly GAINED by the false
            # oath, and he stood in the court while it was sworn: the deed's
            # beneficiary and a knower (matters epic A3.2). He is never its
            # doer - `skip` above keeps him off the perjurers.
            did = deeds.record(
                conn, "perjury", helper, victim_id=accuser,
                fort_id=case.get("fort_id") or "",
                county_id=case.get("county_id") or "", minute=minute,
                facts=["oath"], ref_id=case["id"],
                witnesses=[w for w in (accuser, accused) if w],
                beneficiary_ids=[accused] if accused else [],
                deed_id=f"deed_perjury_{deeds.h(case['id'] + '|' + helper)}")
            if did:
                out.append(did)
    except Exception as exc:
        print(f"[deeds] perjury deeds skipped: {exc}")
    return out


def _doom_guilty(conn, case, county_id, d_ord, events, court="moot",
                 sworn=None, judge_id=None, light=False):
    """THE GUILTY HALF of a judgment - the doom by class, ONE body for the
    moot's die (doom_at_sitting) and the shire's iron (_try_case): oft-guilty
    +1; the rope for the thrice-guilty red hand and the murderer who refused
    the blood-price; blood answered in wergild to the eldest kin; theft in
    bot to the wronged and a wite split two parts to the lord, one to the
    king's reeve; the red hand earns a term besides. C0's player guard,
    as Epic A left it: the player may hang where anyone would (his death
    passes play to his heir), but no die gaols him - a term is skipped,
    and the GRAVE class's long cell becomes outlawry.
    Returns the doom written on the case."""
    accused = case["accused_id"]
    word = jm.case_word(case["crime"])
    spec = jm.classify(case["crime"])
    court_name = _the_court(court)
    if judge_id:
        # who spoke it, for _wrong_glad / _judge_of: _settle writes the
        # case's own detail, so the stamp rides with the doom
        if case.get("detail_obj") is None:
            case["detail_obj"] = {}
        case["detail_obj"]["judged_by"] = judge_id

    conn.execute("MATCH (c:Character {id: $id}) "
                 "SET c.oft_guilty = coalesce(c.oft_guilty, 0) + 1",
                 {"id": accused})
    # the helpers who swore for the guilty swore falsely (C4): a deed each
    record_perjury(conn, case, sworn, d_ord)

    # the rope (M6) - rare by design: a red-hand murderer who REFUSED the
    # blood-price, or the thrice-guilty red-hand thief.
    detail0 = case.get("detail_obj") or {}
    red_hand = bool(detail0.get("identified") or detail0.get("red_hand"))
    ogrow = _one(conn, "MATCH (c:Character {id: $id}) "
                       "RETURN coalesce(c.oft_guilty, 0)", {"id": accused})
    guilt_count = int(ogrow[0]) if ogrow else 1
    hangs = red_hand and (
        (spec["class"] == "blood" and detail0.get("wergild_denied"))
        or (spec["class"] != "blood"
            and guilt_count >= jm.FELONY_OFT_GUILTY))
    # A CROOKED judge (doom_at_sitting, matters A3.6) leans LIGHT: no rope,
    # no lash or brand, no red-hand term, no wite - the lightest the menu
    # allows for the class (wergild for blood, the short cell for a wrong
    # against a child, bot alone for the rest).
    if light:
        hangs = False
    if hangs:
        return _execute(conn, case, county_id, d_ord, events, court)

    # The player pays bot, wite and wergild like anyone, but no court he did
    # not attend puts him in a cell (Crimes & Punishment C0) - the terms
    # below are skipped for him, nothing else.
    spare_cell = _is_player_cid(conn, accused)

    # GRAVE (a wrong against a child, C4): no bot, no wite. The cell for a
    # long term; the player - whom no die may gaol - is outlawed in its
    # place. NOT the rope: since Epic A a court may hang him, so routing him
    # through _execute here would hang him where anyone else gets a cell.
    # (The thrice-guilty red hand has already hanged above.)
    if spec["class"] == jm.GRAVE_CLASS:
        if spare_cell:
            declare_outlaw(conn, accused, d_ord, events, county_id=county_id)
            _settle(conn, case, "outlawed", d_ord, by=court)
            _court_word(conn, case, county_id, d_ord,
                        f"{court_name.capitalize()} has spoken the old words "
                        f"over {_tok(accused)}: let them bear the wolf's "
                        f"head; any hand may take them.")
            return (case_of(conn, case["id"])["detail_obj"].get("doom") or {})
        days = 14 + int(h01(f"{case['id']}|gterm") * 15)  # 14..28
        if light:
            days = 14
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.gaoled_until_day = $d",
                     {"id": accused, "d": d_ord + days})
        _apply_gaol_dismissal(conn, case, accused, d_ord)
        _settle(conn, case, "guilty", d_ord,
                {"bot_paid": 0, "wite_paid": 0, "days": days, "owed": 0},
                by=court)
        _court_word(conn, case, county_id, d_ord,
                    f"{court_name.capitalize()} found against "
                    f"{_tok(accused)} in the matter of the {word}: the "
                    f"cells, and long.")
        return (case_of(conn, case["id"])["detail_obj"].get("doom") or {})

    # blood: the doom IS the wergild - to the eldest kin, what the purse
    # cannot bear standing as debt; a red hand earns a term.
    if spec["class"] == "blood":
        paid, owed, _kin = _wergild_doom(conn, case, d_ord)
        days = 0
        if red_hand and not spare_cell and not light:
            days = 5 + int(h01(f"{case['id']}|sterm") * 9)
            conn.execute("MATCH (c:Character {id: $id}) "
                         "SET c.gaoled_until_day = $d",
                         {"id": accused, "d": d_ord + days})
            _apply_gaol_dismissal(conn, case, accused, d_ord)
        _settle(conn, case, "guilty_wergild", d_ord,
                {"paid": paid, "owed": owed, "days": days}, by=court)
        _court_word(conn, case, county_id, d_ord,
                    f"{court_name.capitalize()} found against "
                    f"{_tok(accused)} in the matter of the {word}: the "
                    f"blood-price in full"
                    f"{', and the cells besides' if days else ''}.")
        return (case_of(conn, case["id"])["detail_obj"].get("doom") or {})

    # C9, punishments that mark: a COMMONER's petty wrong may draw the stocks,
    # a graver the lash, a thief twice guilty the brand - one keyed die
    # (punishments.corporal_pick), in place of the fine. Nobles and the
    # player draw none (the station rule); the rope above is as it was.
    try:
        from db import punishments
        corp = None if light else punishments.corporal_pick(
            conn, case, spec, guilt_count - 1)
        if corp:
            spoken = punishments.speak(conn, case, corp, county_id, d_ord,
                                       events, court)
            if spoken:
                return spoken
    except Exception as exc:
        print(f"[justice] corporal doom skipped: {exc}")

    # guilty: bot to the wronged, the wite split two parts to the lord and
    # one to the king's reeve; the red hand earns a term besides.
    bot, wite = int(spec["bot"]), int(spec["wite"])
    if light:
        wite = 0
    have = _gold_of(conn, accused) or 0
    bot_paid = min(have, bot)
    payee = case["victim_id"] or ""
    if bot_paid and payee:
        _add_gold(conn, accused, -bot_paid)
        _add_gold(conn, payee, bot_paid)
    elif not payee:
        bot_paid = 0
    bot_owed = (bot - bot_paid) if payee else 0
    if bot_owed > 0:
        _owe(conn, accused, payee, bot_owed, case["id"], "bot", d_ord)

    have = _gold_of(conn, accused) or 0
    wite_paid = min(have, wite)
    lord_cid, lord_title, lord_is_player, liege_cid = \
        _county_lord(conn, county_id)
    if not lord_cid:
        wite_paid = 0
    if wite_paid and lord_cid:
        lord_share = int(wite_paid * jm.WITE_SPLIT_LORD) \
            if liege_cid else wite_paid
        king_share = wite_paid - lord_share
        wlabel = f"the {_court_label(court)}'s wite - the {word}"
        if lord_is_player and lord_title:
            # ONE transfer, culprit -> the lord's treasury
            _fine_to_title(conn, lord_title, lord_share, case["id"], d_ord,
                           wlabel, payer=accused)
        else:
            # an NPC lord's wite fills his CHEST as the player's does (the ruler AI
            # reads chests, never purses): one keyed transfer, culprit -> top title
            _pay_chest(conn, accused, lord_cid, lord_share, case["id"], d_ord,
                       wlabel)
        if king_share and liege_cid:
            # the king's part: culprit -> the liege's top title chest
            _pay_chest(conn, accused, liege_cid, king_share,
                       f"{case['id']}|k", d_ord, wlabel)
        elif king_share:
            _add_gold(conn, accused, -king_share)
    wite_owed = (wite - wite_paid) if lord_cid else 0
    if wite_owed > 0:
        _owe(conn, accused, lord_cid, wite_owed, f"{case['id']}|w",
             "wite", d_ord)

    days = 0
    if red_hand and not spare_cell and not light \
            and case["crime"] not in ("debt_default", "forestalling",
                                      "false_measure"):
        days = 3 + int(h01(f"{case['id']}|hterm") * 5)
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.gaoled_until_day = $d",
                     {"id": accused, "d": d_ord + days})
        _apply_gaol_dismissal(conn, case, accused, d_ord)
    _settle(conn, case, "guilty", d_ord,
            {"bot_paid": bot_paid, "wite_paid": wite_paid, "days": days,
             "owed": bot_owed + wite_owed}, by=court)
    _court_word(conn, case, county_id, d_ord,
                f"{court_name.capitalize()} found against {_tok(accused)} "
                f"in the matter of the {word}: bot, wite, and "
                f"{'the cells besides' if days else 'no more'}.")
    return (case_of(conn, case["id"])["detail_obj"].get("doom") or {})


def _try_case(conn, case, county_id, d_ord, events, court="shire"):
    """The SHIRE's trial (arithmetic, until the shire scene lands in C7):
    compurgation by count, then the ordeal, then _doom_guilty. (The moot's
    own die is doom_at_sitting.) A pressed tale is tried like any matter
    (C5g-1); a knowing liar among its witnesses may crack first."""
    accused = case["accused_id"]
    word = jm.case_word(case["crime"])
    spec = jm.classify(case["crime"])
    if spec["class"] == "blood" and court != "shire":
        return  # blood waits for the shire (M4)
    waver_at_hearing(conn, case, d_ord, minute=int(d_ord) * 1440 + 60 * (
        jm.SHIRE_HOUR if court == "shire" else jm.MOOT_HOUR))
    if retracted(conn, case):        # the accuser took back his word: nothing stands
        _retraction_acquit(conn, case, d_ord, by=court)
        return

    sworn = list((case.get("detail_obj") or {}).get("oaths_sworn") or [])
    refused = set((case.get("detail_obj") or {}).get("oaths_refused") or [])
    barred = _oath_barred(conn, case)
    if not barred:
        needed = oaths_needed(case)
        if hearsay_only(conn, case):
            # a claim nobody claims to have seen is sworn away by half the oaths (cases C5g-1)
            needed = max(1, (needed + 1) // 2)
        pend = [c for c in oath_candidates(conn, case)
                if c not in sworn and c not in refused]
        octx = _oath_ctx(conn, case, pend) if pend and len(sworn) < needed else None
        for cid in pend:
            if len(sworn) >= needed:
                break
            swears, _p = oath_answer(conn, case, cid, _ctx=octx)
            if swears:
                sworn.append(cid)
        if len(sworn) >= needed:
            _settle(conn, case, "acquitted_by_oath", d_ord,
                    {"sworn": sworn}, by=court)
            _court_word(conn, case, county_id, d_ord,
                        f"Before the {court}, {len(sworn)} stood and swore "
                        f"for {_tok(accused)}: the matter of the {word} is "
                        f"sworn away.")
            return

    clean, _p = _ordeal(conn, case)
    if not clean and hearsay_only(conn, case):
        # a claim nobody claims to have seen reaches the iron only short of oaths: it clears as
        # often as at the moot (cases C5g-1)
        clean = h01(f"{case['id']}|ordeal") < clear_floor(conn, case, _p)
    if clean:
        _settle(conn, case, "ordeal_clean", d_ord, by=court)
        _court_word(conn, case, county_id, d_ord,
                    f"{_tok(accused)} carried the iron and the hand healed "
                    f"clean: the {court} acquitted them in the matter of the "
                    f"{word}.")
        return

    if court == "shire":
        shire_doom_guilty(conn, case, county_id, d_ord, events, sworn=sworn)
    else:
        _doom_guilty(conn, case, county_id, d_ord, events, court,
                     sworn=sworn)


def shire_doom_guilty(conn, case, county_id, d_ord, events, sworn=None):
    """_doom_guilty for the SHIRE's court (matters A3.6): the sheriff is the
    judge of record, and a crooked one (glad of the deed, or owing one who
    is) leans the doom light and leaves the marker on the case. The player's
    own doom is never touched: when he is the accused the sheriff is stamped
    but never leans light."""
    sheriff = ""
    try:
        from db import shire_session
        sheriff = shire_session.sheriff_of(conn, county_id, create=True) or ""
    except Exception as exc:
        print(f"[justice] sheriff unread for {county_id}: {exc}")
    light = False
    if sheriff and not _is_player_cid(conn, case.get("accused_id") or ""):
        light = _crooked_judge(conn, case, sheriff)
    if light:
        print(f"[justice] crooked judge {sheriff} on {case['id']}")
        if case.get("detail_obj") is None:
            case["detail_obj"] = {}
        case["detail_obj"]["crooked_judge"] = sheriff
    doom = _doom_guilty(conn, case, county_id, d_ord, events, "shire",
                        sworn=sworn, judge_id=sheriff or None, light=light)
    if light:
        fresh = case_of(conn, case["id"])
        if fresh and (fresh.get("detail_obj") or {}).get(
                "crooked_judge") != sheriff:
            fdet = fresh.get("detail_obj") or {}
            fdet["crooked_judge"] = sheriff
            _set_case(conn, case["id"], detail=json.dumps(fdet))
    return doom


def release_from_gaol(conn, cid, now_day):
    """Public door for _let_out_of_cell + _release_word (the cell opened,
    word of it by mouth)."""
    _let_out_of_cell(conn, cid, now_day)
    _release_word(conn, cid, now_day)


def save_case_detail(conn, case_id, detail):
    """Public door for _save_case_detail: write `detail` (a dict) on the case."""
    _save_case_detail(conn, {"id": case_id, "detail_obj": detail})


# ---------------------------------------------------------------------------
# A case pressed against a FACE (user, 2026-10-11)
# ---------------------------------------------------------------------------
# A witness who saw a stranger do it presses it against the face (deeds.press,
# detail.by_face). The court cannot summon a face (moot_session.cast_of skips
# the accused); at the hearing the witness IDENTIFIES him if he stands in the
# hall, else the matter is put off to the next moot, and after
# FACE_PUT_OFF_MAX put-offs it lapses. A face-only charge is weaker: the
# accused needs one fewer oath-helper (oaths_needed).

FACE_PUT_OFF_MAX = 3


def oaths_needed(case):
    """Compurgation helpers the accused needs: the crime's count, one fewer
    when the charge is by face alone (never below 1)."""
    n = int(jm.classify(case["crime"])["oaths"])
    if (case.get("detail_obj") or {}).get("by_face"):
        n = max(1, n - 1)
    return n


def face_pending(case):
    """True when this is a by-face case whose doer has not yet been
    identified at a hearing."""
    det = case.get("detail_obj") or {}
    return bool(det.get("by_face")) and not det.get("face_identified")


def accused_shown(case):
    """FR13 N6: the accused as the PLAYER may know him - '' while a by-face case's doer is
    unidentified (accused_id already holds the true actor; the hearing reads that, pages never)."""
    if not case or face_pending(case):
        return ""
    return case.get("accused_id") or ""


def _under_place(conn, room, place_id, max_hops=8):
    """Is `room` the place itself or under it (walking CONTAINS up)?"""
    cur = room
    for _hop in range(max_hops):
        if not cur:
            return False
        if cur == place_id:
            return True
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode "
                        "{id: $id}) RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up[0] if up else None
    return False


def doer_in_fort(conn, case, locations=None, settlement_id=""):
    """Is the accused standing under the roof of the case's fort right now
    (the arithmetic moot has no hall to look along; the live one passes the
    hall itself to face_hearing)?

    `settlement_id` is the TOWN COURT's: a town has no Fortification roof
    (fort_of_room is None in every street and building of it), so there he is
    found when he stands anywhere under the sitting's own settlement."""
    acc = case.get("accused_id") or ""
    if not acc:
        return False
    try:
        from db import moot_session
        from db import idle_engine as ie
        locs = moot_session._locations() if locations is None else locations
        room = (locs or {}).get(acc)
        if not room:
            row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                             "(l:LocationNode) RETURN l.id ORDER BY l.id",
                       {"c": acc})
            room = row[0] if row else ""
        if settlement_id:
            return bool(room) and _under_place(conn, room, settlement_id)
        return bool(room) and ie.fort_of_room(conn, room) == \
            (case.get("fort_id") or "")
    except Exception as exc:
        print(f"[justice] face presence unread: {exc}")
        return False


def face_hearing(conn, case, doer_present, now_min):
    """The call of a by-face case. Returns {'state': ...}:
      'na'         not a pending by-face case - nothing changes
      'identified' the doer stands in the hall: the witness (the accuser)
                   learns his name (via 'moot'), knows the deed by SIGHT now,
                   by_face stays on the case for the oath rule
      'put_off'    he is not there: marked hear-it-next-week, counted
      'lapsed'     the FACE_PUT_OFF_MAX-th put-off: the case lapses (the
                   grievance's own 'lapsed' state; the deed stays on record)
    The case dict is refreshed in place."""
    if isinstance(case, str):
        case = case_of(conn, case)
    if not case or not face_pending(case):
        return {"state": "na"}
    det = case.get("detail_obj") or {}
    accuser = case.get("accuser_id") or ""
    accused = case.get("accused_id") or ""
    if doer_present:
        det["face_identified"] = True
        det.pop("hear_next", None)
        if accuser and accused:
            try:
                from db import name_knowledge as nk
                nk.ensure_knows_name(conn, accuser, accused, "moot",
                                     int(now_min))
            except Exception as exc:
                print(f"[justice] the face was not named: {exc}")
            try:
                from db import deeds
                did = _deed_id_of(conn, case)
                if did and deeds.via_of(conn, accuser, did) in ("saw_unknown", "told_unknown"):
                    deeds.set_via(conn, accuser, did, "saw")
            except Exception as exc:
                print(f"[justice] the face's deed not upgraded: {exc}")
        out = {"state": "identified", "witness": accuser, "accused": accused}
    else:
        n = int(det.get("face_put_offs") or 0) + 1
        det["face_put_offs"] = n
        det["hear_next"] = True
        out = {"state": "put_off", "witness": accuser, "accused": accused,
               "put_offs": n}
        if n >= FACE_PUT_OFF_MAX:
            det["face_lapsed"] = True
            _set_case(conn, case["id"], state="lapsed")
            out["state"] = "lapsed"
    case["detail_obj"] = det
    _save_case_detail(conn, case)
    return out


def _oath_weight(conn, cid):
    """What an oath-helper's word weighs: a noble's oath is worth three
    commoners' (jm.NOBLE_OATH_WEIGHT) - a WEIGHT on the die, never a
    verdict."""
    return float(jm.NOBLE_OATH_WEIGHT if _is_noble(conn, cid) else 1)


def proof_of(conn, case):
    """What the court has before it on a case, ONE reader for the moot's die
    (doom_at_sitting) and the shire's doomsmen (shire_session): the oaths and
    the evidence.

    1. Oaths: the court canvasses the accused's kin and neighbours (the SAME
       keyed oath_answer the player's face-to-face ask lands on); a noble's
       oath weighs NOBLE_OATH_WEIGHT, a commoner's 1. The red hand and the
       oft-guilty are oath-barred (weight 0).
    2. Evidence: the prosecution's witnesses, weighed by standing and
       credibility with diminishing returns (prosecution_weight, C5g-1).

    Returns (sworn[], weight, seen)."""
    detail = case.get("detail_obj") or {}
    needed = oaths_needed(case)
    accused = case["accused_id"]
    sworn, weight = [], 0.0
    if not _oath_barred(conn, case):
        sworn = list(detail.get("oaths_sworn") or [])
        refused = set(detail.get("oaths_refused") or [])
        weight = sum(_oath_weight(conn, c) for c in sworn)
        pend = [c for c in oath_candidates(conn, case)
                if c not in sworn and c not in refused]
        octx = _oath_ctx(conn, case, pend) if pend and weight < needed * 1.5 else None
        for cid in pend:
            if weight >= needed * 1.5:
                break                      # more would change nothing
            swears, _p = oath_answer(conn, case, cid, _ctx=octx)
            if swears:
                sworn.append(cid)
                weight += _oath_weight(conn, cid)
    seen = prosecution_weight(conn, case)
    return sworn, weight, seen


# C5g-1 (§10f 2): THE PROSECUTION'S PROOF, weighed. Each witness's base (saw /
# evidence / a tale's maker 1, 'was told' HEARSAY_WEIGHT) times his credibility
# (doomed twice: OFT_GUILTY_CRED; a false oath of his that another knows - a
# perjury or false_witness deed: LIAR_CRED). FIRSTHAND proof (base 1) is LINEAR,
# as it was before C5g-1, so three honest eyewitnesses still hang a murderer;
# HEARSAY alone is curved HEARSAY_CAP * (1 - exp(-raw / HEARSAY_CAP)): a crowd of
# gossips never equals one eyewitness.
HEARSAY_CAP = 1.0
OFT_GUILTY_CRED = 0.5
LIAR_CRED = 0.25
LIAR_KINDS = ("perjury", "false_witness")


HEARSAY_CLEAR_FLOOR = 0.90      # a hearsay-only matter clears at least this often (cases C5g-1): ~1 in 10 sticks
_FIRSTHAND_CLAIMS = ("saw", "did", "evidence", "confessed")
_HEARSAY_VIAS = ("told", "letter", "moot", "pieced", "told_unknown", "pieced_unknown")
PHYSICAL_FIND_KINDS = frozenset({"item", "record", "box", "witchcraft", "hidden_tally"})
PHYSICAL_FIND_WEIGHT = 1.0
PHYSICAL_FIND_CAP = 3.0


def _pending_finding_missions(conn, case):
    """Pending / undelivered (officer_cid, sort, started_day) tuples for this case (fail-soft [])."""
    cid_ = case.get("id") or ""
    if conn is None or not cid_:
        return []
    try:
        import cases_api
        from db import officer_missions as om
        _sort = {"search": "search", "watch": "watch", "read_letters": "letters"}
        pend = []
        for m in om._missions(om._fe()._load_state(conn)):
            if m.get("kind") in ("inquire", "search") and m.get("case_id") == cid_:
                if m.get("state") in om.ACTIVE or (m.get("state") == "done" and not cases_api._report_received(conn, m)):
                    pend.append((str(m.get("officer_cid") or ""), _sort.get(m.get("kind"), "inquire"),
                                 int(m.get("started_day") or 0)))
        return pend
    except Exception:
        return []


def tied_physical_findings(case, conn=None):
    """Tied physical findings in `detail.found` (`item`, `record`, `box`, `witchcraft`,
    `hidden_tally`) bearing on the case's accused: non-cracked finder, non-zero coin on a `box`,
    tied to `accused` (when set), deduped by `(kind, ref)`. When `conn` is supplied, excludes
    findings whose officer's matching report is still pending/undelivered. Pure, zero-oracle."""
    if not isinstance(case, dict):
        return []
    det = case.get("detail_obj") or {}
    accused = case.get("accused_id") or ""
    cracked = set(det.get("cracked") or ())
    pend = _pending_finding_missions(conn, case) if conn is not None else []
    _sorts = {"item": ("search", "inquire"), "box": ("search", "inquire")}
    out, seen = [], set()
    for f in det.get("found") or ():
        if not isinstance(f, dict):
            continue
        k = str(f.get("k") or "")
        if k not in PHYSICAL_FIND_KINDS:
            continue
        by = str(f.get("by") or "")
        if by and by in cracked:
            continue
        if pend and by:
            fd, ks = int(f.get("d") or 0), _sorts.get(k, ("inquire",))
            if any(p[0] == by and p[1] in ks and p[2] <= fd for p in pend):
                continue
        cids = [str(x) for x in (f.get("c") or ()) if x]
        if accused and accused not in cids:
            continue
        ref = str(f.get("r") or "").strip()
        if k == "box" and (not ref or (ref.isdigit() and int(ref) <= 0)):
            continue
        key = (k, ref if ref else tuple(sorted(cids)))
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


def physical_proof_weight(case, conn=None):
    """Linear weight from tied physical findings in `detail.found`, capped at PHYSICAL_FIND_CAP."""
    return min(PHYSICAL_FIND_CAP, float(len(tied_physical_findings(case, conn=conn))) * PHYSICAL_FIND_WEIGHT)


def hearsay_only(conn, case):
    """True only on POSITIVE hearsay provenance (cases C5g-1): False when the case is identified /
    red-handed, carries tied physical findings, or when any un-cracked soul - the accuser, the
    player, a prosecution witness - holds the deed by a firsthand via (saw / did / evidence /
    confessed; on a RUMOUR the maker's 'did' is his claim to know it, until he cracks; on a real
    deed 'did' is the culprit and counts for nothing); True when the accuser or some witness holds
    it by a hearsay via, or a 'was told' witness stands; else (a crown- or system-minted case with
    no provenance) False. The court is truth-blind: it reads how the claim is KNOWN. oft_guilty
    does not change this."""
    try:
        det = case.get("detail_obj") or {}
        if det.get("identified") or det.get("red_hand"):
            return False
        if tied_physical_findings(case, conn=conn):
            return False
        if any(b >= 1.0 for _c, b, _cr in prosecution_witnesses(conn, case)):
            return False
        did = _deed_id_of(conn, case)
        if not did:
            return False
        from db import deeds
        cracked = set(det.get("cracked") or ())
        accused = case.get("accused_id") or ""
        acc = case.get("accuser_id") or ""
        rumour = _is_rumour_case(conn, case)
        held = {c: via for c, via, _p in deeds.knowers(conn, did)}
        wit = {w.get("cid"): w.get("standing") for w in det.get("witnesses") or []
               if isinstance(w, dict) and w.get("cid")}
        souls = {acc, _player_cid(conn) or ""} | set(wit)
        hearsay = False
        for c in sorted(x for x in souls if x and x != accused and x not in cracked):
            via = held.get(c, "")
            if via in _FIRSTHAND_CLAIMS and (via != "did" or rumour):
                return False
            if via in _HEARSAY_VIAS and (c == acc or c in wit):
                hearsay = True
            if wit.get(c) == "was told":
                hearsay = True
        return hearsay
    except Exception as exc:
        print(f"[justice] hearsay test skipped: {exc}")
        return False


def clear_floor(conn, case, p):
    """The chance to clear, raised to HEARSAY_CLEAR_FLOOR for a hearsay-only matter (the moot and the
    church; the shire's doomsmen use SHIRE_HEARSAY_VOTER_FLOOR, shire_session.tally)."""
    return max(float(p), HEARSAY_CLEAR_FLOOR) if hearsay_only(conn, case) else float(p)


RETRACTED_WORD = "The accuser took back his word before the court: the matter is dismissed."


def retracted(conn, case):
    """True when the ACCUSER has cracked on the stand (detail.cracked) and no un-cracked prosecution
    witness with firsthand standing remains: the matter has nothing left to stand on, and every
    court acquits it (and the case is exposed)."""
    try:
        det = case.get("detail_obj") or {}
        acc = case.get("accuser_id") or ""
        if not acc or acc not in (det.get("cracked") or ()):
            return False
        return not any(b >= 1.0 for _c, b, _cr in prosecution_witnesses(conn, case))
    except Exception as exc:
        print(f"[justice] retraction test skipped: {exc}")
        return False


def _retraction_acquit(conn, case, d_ord, by="moot"):
    """The accuser took back his word (see retracted): acquit, exposed, with the fixed court word.
    Auto-commit. -> the doom written."""
    det = case.get("detail_obj") or {}
    det["exposed"] = True
    case["detail_obj"] = det
    _settle(conn, case, "acquitted", d_ord, {"retracted": True}, by=by)
    _court_word(conn, case, case.get("county_id") or "", d_ord, RETRACTED_WORD)
    return dict((case_of(conn, case["id"])["detail_obj"].get("doom") or {}), ok=True)


def confessed_hearers(conn, case):
    """CASES C5i + Crime Depth 2E: the living souls who heard the ACCUSED confess the case's deed
    voluntarily (KNOWS_DEED via 'confessed', source = the accused, or a non-coerced `testified`
    claim:confess deed on this case) - never the accused himself; DOES include the lord, accuser,
    and officers so voluntary confessions heard by them count as proof. Fail-soft []."""
    try:
        accused = case.get("accused_id") or ""
        did = _deed_id_of(conn, case)
        kid = case.get("id") or ""
        if not accused or (not did and not kid):
            return []
        hearers = set()
        if did:
            for (c,) in _rows(
                conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                      "WHERE r.via = 'confessed' AND r.source = $a AND coalesce(c.is_dead, false) = false "
                      "RETURN DISTINCT c.id ORDER BY c.id", {"d": did, "a": accused}):
                if c and c != accused:
                    hearers.add(c)
        if kid:
            trows = _rows(
                conn, "MATCH (a:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
                      "WHERE d.kind = 'testified' AND d.ref_id = $k AND r.role = 'actor' "
                      "RETURN d.id, d.facts ORDER BY d.id", {"a": accused, "k": kid})
            vol_ids = [td for td, fs in trows
                       if "claim:confess" in str(fs or "").split(",")
                       and "coerced:1" not in str(fs or "").split(",")]
            if vol_ids:
                for (c,) in _rows(
                    conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed) "
                          "WHERE d.id IN $ids AND coalesce(c.is_dead, false) = false "
                          "RETURN DISTINCT c.id ORDER BY c.id", {"ids": sorted(vol_ids)}):
                    if c and c != accused:
                        hearers.add(c)
        return sorted(hearers)
    except Exception as exc:
        print(f"[justice] confessions unread: {exc}")
        return []


VOLUNTARY_CONFESSION_WEIGHT = 1.5    # Crime Depth 2E: voluntary confession heard by lord/officer/hall
COERCED_CONFESSION_WEIGHT = 0.5      # CASES C6c-1: a confession torture drew out weighs half a witness
COERCED_RECANT_P = 0.5


def coerced_confession(conn, case):
    """CASES C6c-1: True when every confession the accused made on this case carries the `coerced` fact
    (torture drew it out - true or false alike); one freely made in open court makes it a plain
    confession. Fail-soft False."""
    try:
        accused, cid_ = case.get("accused_id") or "", case.get("id") or ""
        if not accused or not cid_:
            return False
        rows = [str(r[0] or "") for r in _rows(
            conn, "MATCH (c:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) WHERE d.kind = 'testified' "
                  "AND d.ref_id = $k AND r.role = 'actor' RETURN d.facts ORDER BY d.id",
            {"a": accused, "k": cid_})]
        conf = [f.split(",") for f in rows if "claim:confess" in f.split(",")]
        return bool(conf) and all("coerced:1" in fs for fs in conf)
    except Exception as exc:
        print(f"[justice] coerced confession unread: {exc}")
        return False


def _recanted(case):
    """detail.coerced_recant is a per-accused map {cid: 'yes' | 'no'}; a legacy bare 'yes' counts."""
    rc = (case.get("detail_obj") or {}).get("coerced_recant")
    if isinstance(rc, dict):
        return rc.get(case.get("accused_id") or "") == "yes"
    return rc == "yes"


def coerced_weight(conn, case):
    """What a heard confession is worth on this case: 1.0, or (coerced) 0.5, or 0.0 once the accused
    took it back at his hearing (detail.coerced_recant)."""
    if not coerced_confession(conn, case):
        return 1.0
    if _recanted(case):
        return 0.0
    return COERCED_CONFESSION_WEIGHT


def prosecution_witnesses(conn, case):
    """[(cid, base, credibility)] - the souls eyewitness_count and
    hearsay_weight count (the same rules: saw, the accused excepted; evidence
    and 'was told', living, not the accused / accuser / player; a 'was told'
    witness who now holds it by sight or proof counts once, whole; on a RUMOUR a
    listed witness who is the tale's maker - his 'did' - counts whole: he claims
    to know it), minus any witness who cracked on the stand (detail.cracked).
    Three bulk reads per case, never one per witness."""
    det = case.get("detail_obj") or {}
    accused = case.get("accused_id") or ""
    skip = {accused, case.get("accuser_id") or "", _player_cid(conn) or ""}
    did = _deed_id_of(conn, case)
    base, live_only, held = {}, set(), {}
    listed = {w.get("cid") for w in det.get("witnesses") or [] if isinstance(w, dict)}
    if did:
        from db import deeds
        rumour = _is_rumour_case(conn, case)
        for c, via, _p in deeds.knowers(conn, did):
            held[c] = via
            if via == "saw" and c != accused:
                base[c] = 1.0
            elif via == "evidence" and c not in skip:
                base.setdefault(c, 1.0)
                live_only.add(c)
            elif via == "did" and rumour and c in listed and c not in skip:
                base.setdefault(c, 1.0)       # the tale's maker, standing for it
                live_only.add(c)
    for w in det.get("witnesses") or []:
        c = w.get("cid") if isinstance(w, dict) else ""
        if c and w.get("standing") == "was told" and c not in skip \
                and held.get(c) not in ("saw", "evidence") and c not in base:
            base[c] = HEARSAY_WEIGHT
            live_only.add(c)
    for s in det.get("sworn") or ():       # cases C5g-2a: a sworn witness stands firsthand (till he cracks)
        c = s.get("cid") if isinstance(s, dict) else ""
        if c and c not in skip:
            base[c] = 1.0
            live_only.add(c)
    for c in det.get("cracked") or ():
        base.pop(c, None)
    cw = coerced_weight(conn, case)                # C6c-1: a confession under torture weighs half (0 once recanted)
    if coerced_confession(conn, case):
        # HALF A WITNESS, REALLY (C6c review): the accused's own testified confess record, read
        # straight: one entry per case, weight 0.5, nothing once he has taken it back
        if cw > 0 and accused:
            base["coerced:" + accused] = cw
    else:
        # CASES C5i + Crime Depth 2E: a voluntary confession heard by the lord, an officer, or a
        # witness weighs 1.5x (never zeroed by `skip` on _player_cid / accuser_id)
        for c in confessed_hearers(conn, case):
            if c and c != accused:
                base[c] = max(base.get(c, 0.0), VOLUNTARY_CONFESSION_WEIGHT)
                live_only.add(c)
    for c in det.get("cracked") or ():
        base.pop(c, None)
    if not base:
        return []
    ids = sorted(base)
    rows = {r[0]: (bool(r[1]), int(r[2] or 0)) for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, "
              "coalesce(c.is_dead, false), coalesce(c.oft_guilty, 0)", {"ids": ids})}
    liars = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[i:INVOLVED_IN]->(d:Deed)<-[:KNOWS_DEED]-(k:Character) "
              "WHERE c.id IN $ids AND i.role = 'actor' AND d.kind IN $kinds "
              "AND k.id <> c.id RETURN DISTINCT c.id",
        {"ids": ids, "kinds": list(LIAR_KINDS)})}
    out = []
    for c in ids:
        dead, oft = rows.get(c, (True, 0))
        if c in live_only and (c not in rows or dead):
            continue
        cred = (OFT_GUILTY_CRED if oft >= 2 else 1.0) * (LIAR_CRED if c in liars else 1.0)
        out.append((c, base[c], cred))
    return out


def prosecution_weight(conn, case):
    """What the prosecution's witnesses and tied physical findings weigh on the die (proof_of's
    `seen`, church_court's odds, shire_session.tally): firsthand (base >= 1) witnesses sum LINEAR
    x credibility, plus tied physical findings in detail.found (1.0 each, capped at
    PHYSICAL_FIND_CAP); hearsay alone is curved to HEARSAY_CAP."""
    fh = physical_proof_weight(case, conn=conn)
    hs = 0.0
    for _c, b, cr in prosecution_witnesses(conn, case):
        if b >= 1.0:
            fh += b * cr
        else:
            hs += b * cr
    return round(fh + HEARSAY_CAP * (1.0 - math.exp(-hs / HEARSAY_CAP)), 4)


# C5g-1 (§10f 3): ON THE STAND. A KNOWING LIAR among the prosecution - the tale's
# own maker (rumour_by) standing as its accuser or a witness; C5g-2 adds sworn
# witnesses marked suborned (detail.sworn) - swears before the court, and the
# oath may crack him: one keyed roll per (case, witness), piety and honesty
# against boldness and a liar's nature. Never the player (he acts by chips).
WAVER_BASE = 0.30
WAVER_DIV = 250.0
WAVER_TRAITS = {"Deceitful": -0.15, "Honest": 0.15}
WAVER_FLOOR, WAVER_CEIL = 0.05, 0.8
CRACKED_CAP = 6


def waver_p(conn, cid):
    """The chance a knowing liar cracks on his oath."""
    from db import deeds, temperament
    traits, piety, _noble = deeds._traits(conn, cid)
    bold = int(temperament.values_of(conn, cid).get("boldness") or 0)
    p = WAVER_BASE + int(piety) / WAVER_DIV - bold / WAVER_DIV
    p += sum(w for t, w in WAVER_TRAITS.items() if t in traits)
    return max(WAVER_FLOOR, min(WAVER_CEIL, p))


def knowing_liars(conn, case):
    """The prosecution's souls who KNOW their word false (see WAVER_BASE): the makers of an INVENTED
    or PLANTED tale (rumour_origin) - the non-alleged 'did' holders among its accuser and witnesses;
    never a garbled teller, never a soul who only believes the tale."""
    det = case.get("detail_obj") or {}
    out = []
    if _is_rumour_case(conn, case):
        from db import deeds
        did = _deed_id_of(conn, case)
        deed = (deeds.get(conn, did) or {}) if did else {}
        if did and str(deed.get("rumour_origin") or "").strip() in ("invented", "planted"):
            stands = {case.get("accuser_id") or ""} | {
                w.get("cid") for w in det.get("witnesses") or [] if isinstance(w, dict)}
            out += [c for c, via, _p in deeds.knowers(conn, did)
                    if via == "did" and c in stands]
    out += [s.get("cid") for s in det.get("sworn") or ()
            if isinstance(s, dict) and s.get("suborned") and s.get("cid")]
    skip = {case.get("accused_id") or "", _player_cid(conn) or ""}
    return [c for c in dict.fromkeys(out) if c not in skip and not _dead(conn, c)]


BUYER_NAMED_P = 0.5       # a bought witness who breaks on the stand names who bought him this often (keyed)


def name_the_buyer(conn, case, witness, hearers, minute=None):
    """CASES C5i: a SUBORNED sworn witness who breaks before the court may name his buyer - a keyed
    BUYER_NAMED_P on (case, witness), so a re-run names the same man or none. The hall learns the
    `suborned` deed go_between wrote (via 'saw': they HEARD it said); perhaps the lord himself is the
    buyer. No text is minted: the deed is simply known. -> True when he named him. Fail-soft."""
    try:
        s = next((x for x in (case.get("detail_obj") or {}).get("sworn") or ()
                  if isinstance(x, dict) and x.get("cid") == witness and x.get("suborned")), None)
        if not s or not s.get("by"):
            return False
        if h01(f"{case['id']}|buyer|{witness}") >= BUYER_NAMED_P:
            return False
        from db import deeds
        did = f"deed_suborned_{deeds.h('swear|' + case['id'] + '|' + s['by'] + '|' + witness)}"
        if not deeds.get(conn, did):
            return False        # persuaded, not paid or frightened: no deed ties him to a buyer
        now = int(minute) if minute else deeds._now(conn)
        hearers_clean = sorted({str(c) for c in hearers or () if c and c != witness})
        if hearers_clean:
            deeds.learn_batch(conn, hearers_clean, did, "saw", minute=now, queue=False)
        return True
    except Exception as exc:
        print(f"[justice] buyer unnamed: {exc}")
        return False


def waver_at_hearing(conn, case, d_ord, minute=None, judge_id="", audience=(), words_out=None):
    """THE HEARING'S OATH (doom_at_sitting, the shire's sitting and iron, the
    church court): each knowing liar rolls to crack. A cracked witness unsays
    his word - his weight leaves the proof (detail.cracked), a `false_witness`
    deed (he the doer, the accused its victim; crime perjury) is recorded with
    the court's audience and the accused as its eyewitnesses, and the case is
    EXPOSED (detail.exposed: an acquittal now mints the maker's slander).
    Keyed and idempotent: a re-run sitting cracks the same men. Updates
    case['detail_obj'] in place; auto-commit (never inside a transaction).
    `words_out` (a list): each crack's court word (the fixed line it also sends the lord, name slots
    as word.tok) is appended, for a hearing the lord sits at (CASES C5i).
    -> the cids who have cracked on this case."""
    det = case.get("detail_obj") or {}
    cracked = [c for c in det.get("cracked") or () if c]
    if det.get("doom_applied"):
        return cracked
    _recant_at_hearing(conn, case, d_ord, minute, words_out)
    new = [c for c in knowing_liars(conn, case) if c not in cracked
           and h01(f"{case['id']}|waver|{c}") < waver_p(conn, c)]
    if not new:
        return cracked
    from db import deeds, punishments
    minute = int(minute or int(d_ord) * 1440 + jm.MOOT_HOUR * 60)
    accused = case.get("accused_id") or ""
    aud = punishments.case_audience(
        conn, case, extra=([judge_id] if judge_id else []) + list(audience or ()))
    for cid in new:
        # the player is NOT excluded: he is the accused, or presides (deed_witness guards him)
        eyes = [c for c in list(aud) + [accused] if c and c != cid]
        deeds.record(conn, "false_witness", cid, victim_id=accused,
                     fort_id=case.get("fort_id") or "",
                     county_id=case.get("county_id") or "", minute=minute,
                     facts=["oath"], ref_id=case["id"], witnesses=eyes,
                     deed_id=f"deed_false_witness_{deeds.h(case['id'] + '|' + cid)}")
        print(f"[justice] {cid} cracked on the stand in {case['id']}")
        try:
            # the court's own word of it, as every verdict has (narration, carried by the court word)
            _crack = (f"Before the court, {_tok(cid)} faltered on the oath and took back "
                      f"what was sworn against {_tok(accused)}.")
            if words_out is not None:
                words_out.append(_crack)        # the lord is IN the hall: he hears it now, no steward's word
            else:
                _court_word(conn, case, case.get("county_id") or "", d_ord, _crack)
        except Exception as exc:
            print(f"[justice] crack word skipped: {exc}")
        name_the_buyer(conn, case, cid, eyes, minute)
    det["cracked"] = (cracked + new)[-CRACKED_CAP:]
    det["exposed"] = True
    case["detail_obj"] = _fit_detail(det)
    _save_case_detail(conn, case)
    return det["cracked"]


def _recant_at_hearing(conn, case, d_ord, minute=None, words_out=None):
    """CASES C6c-1: the accused takes back a confession torture drew out, on a keyed 0.5 rolled ONCE
    (detail.coerced_recant 'yes' / 'no' records it, so a re-run sitting never re-rolls). Recanted =
    the confession has no weight (coerced_weight). Updates case['detail_obj']; fail-soft."""
    try:
        det = case.get("detail_obj") or {}
        accused = case.get("accused_id") or ""
        rc = det.get("coerced_recant")
        rc = dict(rc) if isinstance(rc, dict) else ({accused: rc} if rc else {})
        if rc.get(accused) or not coerced_confession(conn, case):
            return False
        yes = h01(f"{case['id']}|coerced_recant|{accused}") < COERCED_RECANT_P
        rc[accused] = "yes" if yes else "no"
        det["coerced_recant"] = rc
        case["detail_obj"] = _fit_detail(det)
        _save_case_detail(conn, case)
        if yes:
            import dialogue_dynamic_ext as ddx
            line = ddx.DYN_COERCED_RECANT.format(name=_tok(accused))
            if words_out is not None:
                words_out.append(line)
            else:
                _court_word(conn, case, case.get("county_id") or "", d_ord, line)
        return yes
    except Exception as exc:
        print(f"[justice] recantation skipped: {exc}")
        return False


def release_case_prisoner(conn, case, d_ord):
    """CASES C6c-1: an ACQUITTAL frees a PRISONER_OF hold whose recorded cause was THIS case (the
    deed it was held for, or the case itself); a hold for anything else stands. Fail-soft."""
    try:
        from db import dungeon
        cid = case.get("accused_id") or ""
        if not cid or not dungeon.edge_of(conn, cid):
            return False
        rec = (dungeon.load_state(conn).get("p") or {}).get(cid) or {}
        did = _deed_id_of(conn, case)
        # a man seized with no deed cause (tyranny) and cleared on a case he was charged on or put
        # to the question on goes free too: his hold was never anything but that matter
        tyrant = (rec.get("cause") or "") == "tyranny" and not rec.get("deed_id") and not rec.get("war")
        if not ((did and rec.get("deed_id") == did) or rec.get("case") == case["id"] or tyrant):
            return False
        dungeon.release(conn, cid, "acquitted", int(d_ord))
        return True
    except Exception as exc:
        print(f"[justice] prisoner not released: {exc}")
        return False


def mark_exposed(conn, deed_id):
    """The lie behind a tale is EXPOSED off the stand (a look_into debunked it,
    officer_missions): every open case on it carries detail.exposed, so its
    acquittal brands the maker a slanderer (_on_rumour_acquitted). Auto-commit;
    never inside a transaction. -> the case ids marked."""
    out = []
    for kid, st, det_s in _rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                                      "RETURN k.id, k.state, k.detail ORDER BY k.id",
                                {"d": deed_id or ""}):
        try:
            det = json.loads(det_s or "{}") or {}
        except (TypeError, ValueError):
            continue
        if st in ("settled", "lapsed", "moot") or det.get("exposed"):
            continue
        det["exposed"] = True
        _set_case(conn, kid, detail=json.dumps(_fit_detail(det)))
        out.append(kid)
    return out


# A witness who was only TOLD (the word the lord's press named - bug inbox
# 10-30) weighs half an eyewitness on the die; he never clears the lord's
# thin-proof doom (eyewitness_count stays whole souls who saw or hold proof).
HEARSAY_WEIGHT = 0.5


def hearsay_weight(conn, case):
    """HEARSAY_WEIGHT per living 'was told' witness the press laid on the case
    (detail['witnesses']), the accused, the accuser and the player excepted -
    and anyone who holds it by sight or proof NOW (an audit finished, a
    witness pieced it together since the press): eyewitness_count already
    counts that soul in full, and it must not count twice."""
    n = 0
    skip = {case.get("accused_id") or "", case.get("accuser_id") or "",
            _player_cid(conn) or ""}
    did = _deed_id_of(conn, case)
    from db import deeds as _dd_hw
    for w in (case.get("detail_obj") or {}).get("witnesses") or []:
        if not isinstance(w, dict) or w.get("standing") != "was told":
            continue
        cid = w.get("cid") or ""
        if not cid or cid in skip:
            continue
        if did and _dd_hw.via_of(conn, cid, did) in ("saw", "evidence"):
            continue
        row = _one(conn, "MATCH (c:Character {id: $c}) "
                         "RETURN coalesce(c.is_dead, false)", {"c": cid})
        if row and not row[0]:
            n += 1
    return HEARSAY_WEIGHT * n


def eyewitness_count(conn, case):
    """Eyewitnesses to the case's deed (deeds.seen_by, the accused excepted)
    and the souls who hold the PROOF of it (KNOWS_DEED via 'evidence' - an
    audit's finding is proof, user 10-30: the living, not the accused, not
    the accuser, not the player, whose own evidence is his charge, not a
    witness to it) - proof_of's third count, split out so the lord's
    thin-proof doom reads the SAME number (2026-10-12)."""
    seen = 0
    try:
        from db import deeds
        did = _deed_id_of(conn, case)
        if did:
            seen = len([c for c in deeds.seen_by(conn, did)
                        if c != case["accused_id"]])
            skip = {case.get("accused_id") or "", case.get("accuser_id") or "",
                    _player_cid(conn) or ""}
            for c, via, _p in deeds.knowers(conn, did):
                if via != "evidence" or c in skip:
                    continue
                row = _one(conn, "MATCH (x:Character {id: $c}) "
                                 "RETURN coalesce(x.is_dead, false)", {"c": c})
                if row and not row[0]:
                    seen += 1
            # cases C5g-2a: a living, uncracked SWORN witness stands as an eyewitness (as
            # prosecution_witnesses counts him), so thin_proof_doom agrees with it
            det = case.get("detail_obj") or {}
            have = set(deeds.seen_by(conn, did)) | {c for c, v, _p in deeds.knowers(conn, did)
                                                    if v == "evidence"}
            for s in det.get("sworn") or ():
                c = s.get("cid") if isinstance(s, dict) else ""
                if not c or c in skip or c in have or c in (det.get("cracked") or ()):
                    continue
                row = _one(conn, "MATCH (x:Character {id: $c}) "
                                 "RETURN coalesce(x.is_dead, false)", {"c": c})
                if row and not row[0]:
                    seen += 1
            # CASES C5i: the souls who heard the accused confess count (as prosecution_witnesses does)
            have |= {s.get("cid") for s in det.get("sworn") or () if isinstance(s, dict)}
            for c in ([] if coerced_confession(conn, case) else confessed_hearers(conn, case)):
                if c not in have and c not in (det.get("cracked") or ()):
                    seen += 1
    except Exception as exc:
        print(f"[justice] evidence unread: {exc}")
    return seen


# THE LORD PRESSES HIS OWN CASE (user, 2026-10-12) + Crime Depth 2E thin-proof blowback.
# Never a hard block (tyrant play stays viable): sentencing without firsthand, physical, or
# confession proof costs bounded audience opinion/trust and bumps county unrest on harsh dooms.
THIN_PROOF_OPINION = -5
THIN_PROOF_TRUST = -4
THIN_PROOF_HARSH_OPINION = -8
THIN_PROOF_HARSH_TRUST = -6
THIN_PROOF_HARSH_DOOMS = frozenset({"hang", "flog", "stocks", "brand", "banish", "gaol"})
THIN_PROOF_UNREST = 4
THIN_PROOF_HANG_UNREST = 6
THIN_PROOF_AUDIENCE_CAP = 12
THIN_PROOF_MEMORY = ("I watched the lord doom {accused} on a charge he laid "
                     "himself, with no one who saw it.")
THIN_PROOF_MEMORY_OTHER = ("I watched the lord doom {accused} before the hall "
                           "with no real proof to bear the charge out.")
# a doom that PUNISHES; acquittal, pardon and the bind-over cost him nothing
THIN_PROOF_EXEMPT = ("acquit", "pardon", "bind_over", "send_to_shire",
                     "hear_next")


def _sitting_holds(conn, case_id):
    """True when a scheduled sitting has been CALLED with this case in its heard / read list."""
    for (edet,) in _rows(
            conn, "MATCH (e:EventNode) WHERE e.state = 'scheduled' "
                  "AND e.detail CONTAINS $k RETURN e.detail ORDER BY e.id",
            {"k": case_id}):
        try:
            sdet = json.loads(edet or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(sdet, dict) and sdet.get("called") and case_id in (
                (sdet.get("heard") or []) + (sdet.get("read") or [])):
            return True
    return False


def withdraw_press(conn, case_id, pid):
    """An accuser (the lord or any NPC: `pid` is whoever pressed it) takes
    back a case HE pressed, before it is heard: the case lapses (the deed
    stays on record, as an unpressed grievance's does) and his press is
    undone. A charge born of an INQUIRY goes back to the open inquiry (CASES
    C1); withdrawing the inquiry itself closes it 'withdrawn'.
    -> {'ok': bool, 'reason': str}. Refused when the case is not his, is not
    'inquiry'/'accused'/'bound_over', is doomed, or its sitting has been
    called (the matter is already before a court)."""
    case = case_of(conn, case_id) if case_id else None
    if not case:
        return {"ok": False, "reason": "no such matter"}
    # crime-flow D8: an inquiry `pid` opened (detail.inquiry.by) is his to withdraw as well
    mine_inq = case["state"] == "inquiry" and ((case.get("detail_obj") or {}).get("inquiry") or {}).get("by") == pid
    if not pid or (case.get("accuser_id") != pid and not mine_inq):
        return {"ok": False, "reason": "that matter is not yours"}
    if case["state"] == "inquiry":
        return close_inquiry(conn, case_id, "withdrawn", by=pid)
    if case["state"] not in ("accused", "bound_over"):
        return {"ok": False, "reason": "the matter is no longer open to "
                                       "withdraw"}
    detail = case.get("detail_obj") or {}
    if detail.get("doom_applied") or detail.get("doom"):
        return {"ok": False, "reason": "the matter is already doomed"}
    # a sitting that has been CALLED holds it: it is being heard (or read)
    if _sitting_holds(conn, case_id):
        return {"ok": False, "reason": "the matter is already before "
                                       "the court"}
    if detail.get("inquiry"):
        _back_to_inquiry(conn, case)
    else:
        _set_case(conn, case_id, state="lapsed", accuser_id="")
    did = _deed_id_of(conn, case)
    if did:
        try:
            from db import deeds
            deeds.unpress(conn, pid, did)
        except Exception as exc:
            print(f"[justice] unpress {did} skipped: {exc}")
    return {"ok": True, "reason": ""}


def _hall_proof_count(conn, case, present_ids, lord_id=""):
    """Proof the HALL actually heard / holds (user's rule, WP-TRUTH): counts
    uncracked living sworn witnesses on the case, non-coerced confessed hearers
    in `present_ids`, testified first-hand claims heard by the hall, and living
    souls in `present_ids` who hold the case's deed via 'saw' or 'evidence'
    (never an off-screen eyewitness miles away). eyewitness_count() stays
    intact for its other callers."""
    proven = set()
    try:
        present = {c for c in (present_ids or ()) if c}
        accused = case.get("accused_id") or ""
        accuser = case.get("accuser_id") or ""
        skip = {accused, accuser, lord_id or "", _player_cid(conn) or ""}
        det = case.get("detail_obj") or {}
        cracked = set(det.get("cracked") or ())
        did = _deed_id_of(conn, case)
        kid = case.get("id") or ""

        def _alive_cid(c):
            if not c:
                return False
            row = _one(conn, "MATCH (x:Character {id: $c}) "
                             "RETURN coalesce(x.is_dead, false)", {"c": c})
            return bool(row) and not bool(row[0])

        # 1) uncracked living sworn witnesses on the case
        for s in det.get("sworn") or ():
            c = s.get("cid") if isinstance(s, dict) else ""
            if c and c not in skip and c not in cracked and _alive_cid(c):
                proven.add(c)
        # 2) non-coerced confessed hearers present in the hall
        if not coerced_confession(conn, case):
            for c in confessed_hearers(conn, case):
                if c in present and c not in cracked:
                    proven.add(c)
        # 3) testified first-hand claims on the case heard by the hall
        hall_ears = sorted(present - {lord_id or "", accused})
        if kid:
            for tdid, actor_c, fs_s in _rows(
                    conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                          "WHERE d.kind = 'testified' AND d.ref_id = $k "
                          "AND r.role = 'actor' "
                          "RETURN d.id, c.id, d.facts ORDER BY d.id, c.id",
                    {"k": kid}):
                if not actor_c or actor_c in cracked or not _alive_cid(actor_c):
                    continue
                fs = [f for f in (fs_s or "").split(",") if f]
                # FIX-A: "I saw it, not who" is proof against this accused only once the
                # witness has put the face to him in the hall (by-face, identified)
                _saw_claims = (("claim:saw", "claim:saw_unknown")
                               if det.get("by_face") and det.get("face_identified")
                               else ("claim:saw",))
                is_saw = (any(f in _saw_claims for f in fs)
                          and actor_c not in skip
                          and (not accused or f"doer:{accused}" in fs
                               or not any(f.startswith("doer:") for f in fs)))
                is_conf = ("claim:confess" in fs and "coerced:1" not in fs
                           and actor_c == accused)
                if not (is_saw or is_conf):
                    continue
                if actor_c in present or (hall_ears and _one(
                        conn, "MATCH (h:Character)-[:KNOWS_DEED]->(d:Deed {id: $d}) "
                              "WHERE h.id IN $ids RETURN h.id",
                        {"d": tdid, "ids": hall_ears})):
                    proven.add(actor_c)
        # 4) living souls present in the hall who hold the deed via 'saw' or 'evidence' -
        # only when the charge names the deed's doer: one who saw ANOTHER do it is no
        # proof against this accused (FIX-A)
        if did and present and charge_names_doer(conn, case):
            for (c,) in _rows(
                    conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                          "WHERE c.id IN $ids AND r.via IN ['saw', 'evidence'] "
                          "AND coalesce(c.is_dead, false) = false RETURN c.id",
                    {"d": did, "ids": sorted(present)}):
                if c and c not in skip and c not in cracked:
                    proven.add(c)
        # 5) tied physical findings presented in the hall (or held by the lord)
        for i, _f in enumerate(tied_physical_findings(case)):
            _fby = str(_f.get("by") or "")
            if not _fby or _fby == lord_id or _fby in present:
                proven.add(f"found:{i}")
    except Exception as exc:
        print(f"[justice] hall proof unread: {exc}")
    return len(proven)


def is_thin_proof(conn, pid, case, accused="", present_ids=None):
    """True when `case` has zero firsthand witness, physical evidence, or voluntary confession
    proof from what the lord `pid` holds (and, when given, what the hall holds). Zero-oracle."""
    if not case:
        return False
    det = case.get("detail_obj") or {}
    if det.get("identified") or det.get("red_hand"):
        return False
    acc = accused or case.get("accused_id") or ""
    p = case_proof_parts(conn, pid, case, acc)
    if p["own"] or p["saw"] or p["sworn"] or p["found"]:
        return False
    if present_ids and _hall_proof_count(conn, case, present_ids, lord_id=pid) > 0:
        return False
    return True


def _bump_county_unrest(conn, county_id, delta):
    """Add `delta` to the county's Count title unrest in finance_state['unrest'] (0..100).
    Fail-soft; returns (title_id, new_unrest) or ('', 0)."""
    if not county_id or not delta:
        return "", 0
    try:
        from db import econ_step, finance_engine as fe
        tid = (econ_step._county_titles_map(conn) or {}).get(county_id) or ""
        if not tid:
            _l, tid, _ip, _lg = _county_lord(conn, county_id)
            tid = tid or ""
        if not tid:
            return "", 0
        st = fe._load_state(conn)
        un = st.setdefault("unrest", {})
        val = max(0, min(100, int(un.get(tid) or 0) + int(delta)))
        un[tid] = val
        fe._save_state(conn, st)
        return tid, val
    except Exception as exc:
        print(f"[justice] county unrest bump skipped ({county_id}): {exc}")
        return "", 0


def thin_proof_doom(conn, case, doom, lord_id, present_ids, now_min, *, any_accuser=False):
    """The hall judges the judge: a punishing doom spoken by the lord with no hard proof
    (is_thin_proof) costs him bounded OPINION_OF + TRUST_OF with the court audience, writes a
    memory, and bumps county unrest on harsh dooms (`hang`/`flog`/`stocks`/`brand`/`banish`/`gaol`).
    Esteem moves exclusively via `judgement` deed's `"thin_proof"` fact -> `virtues.judge()`.
    Acquittals, pardons, bind-overs, and proven dooms cost nothing. -> cids affected."""
    if isinstance(case, str):
        case = case_of(conn, case)
    if not case or not lord_id or doom in THIN_PROOF_EXEMPT:
        return []
    own_press = (case.get("accuser_id") == lord_id)
    if not any_accuser and not own_press:
        return []
    if not is_thin_proof(conn, lord_id, case, present_ids=present_ids):
        return []
    fresh = case_of(conn, case["id"]) if case.get("id") else None
    det = dict((fresh or case).get("detail_obj") or {})
    harsh = doom in THIN_PROOF_HARSH_DOOMS
    already_unrest = bool(det.get("thin_proof_unrest"))
    det["thin_proof_doom"] = True
    if harsh and not already_unrest:
        unrest_d = THIN_PROOF_HANG_UNREST if doom == "hang" else THIN_PROOF_UNREST
        county_id = (case.get("county_id") or
                     (county_of(conn, case.get("fort_id") or "") if case.get("fort_id") else ""))
        tid, _nv = _bump_county_unrest(conn, county_id, unrest_d)
        if tid:
            det["thin_proof_unrest"] = unrest_d
    case["detail_obj"] = det
    if case.get("id"):
        try:
            _save_case_detail(conn, case)
        except Exception as exc:
            print(f"[justice] thin-proof detail save skipped: {exc}")
    from db import drama_engine as de, memory_gen
    accused = case["accused_id"]
    # the doom is spoken aloud in the hall: the court names the accused
    # (their TRUE name, not a stranger's descriptor)
    arow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                {"c": accused})
    accused_name = (arow[0] if arow and arow[0] else "") or "the accused"
    op_d = THIN_PROOF_HARSH_OPINION if harsh else THIN_PROOF_OPINION
    tr_d = THIN_PROOF_HARSH_TRUST if harsh else THIN_PROOF_TRUST
    mem_tpl = THIN_PROOF_MEMORY if own_press else THIN_PROOF_MEMORY_OTHER
    out = []
    for cid in sorted(set(present_ids or ())):
        if len(out) >= THIN_PROOF_AUDIENCE_CAP:
            break
        if cid in (lord_id, accused) or not cid:
            continue
        row = _one(conn, "MATCH (c:Character {id: $c}) "
                         "RETURN coalesce(c.is_dead, false)", {"c": cid})
        if not row or row[0]:
            continue
        try:
            de._bump_edge(conn, cid, lord_id, "OPINION_OF", op_d)
            de._bump_edge(conn, cid, lord_id, "TRUST_OF", tr_d)
            memory_gen.write_moment(
                conn, cid, mem_tpl.format(accused=accused_name), 6,
                int(now_min), about_id=lord_id)
            out.append(cid)
        except Exception as exc:
            print(f"[justice] thin-proof regard for {cid} skipped: {exc}")
    return out


def doom_at_sitting(conn, case, judge_id, d_ord, events, court="hall", quiet=False):
    """`quiet` (CASES C5i): the lord watched this doom reached, so no steward's word of it follows.
    THE MOOT'S ONE JUDGING DIE (replaces the steward's timer and the
    hundred's trial). Used when no judge speaks the doom himself: an NPC
    lord's moot, a read-out matter, a sitting the lord never attends, a
    heard case the Chancellor dooms at the rise. The player-judge path
    dooms by chip (apply_doom) and never calls this.

    1. Oaths: the court canvasses the accused's kin and neighbours (the
       SAME keyed oath_answer the player's face-to-face ask lands on); a
       noble's oath weighs NOBLE_OATH_WEIGHT, a commoner's 1. The red hand
       and the oft-guilty are oath-barred (weight 0).
    2. Evidence: each eyewitness to the deed (deeds.seen_by, the accused
       excepted) lowers the chance of clearing.
    3. The judge's regard: an NPC judge's opinion of the accused shifts it.
    4. One keyed roll, h01(case|sitting), against jm.oath_clear_p: below it
       the accused is ACQUITTED (never automatic, never above 0.85); else
       GUILTY and _doom_guilty speaks the doom by class.

    Returns the doom written on the case ({'kind': 'acquitted' | 'guilty' |
    'guilty_wergild' | 'executed' | 'condemned' | 'outlawed', ...}); a case
    not before the court returns {'ok': False, 'kind': '', 'reason': ...}.
    Every doom writes the deed's outcome (_settle)."""
    if quiet:
        _QUIET.on = True
        try:
            return doom_at_sitting(conn, case, judge_id, d_ord, events, court, quiet=False)
        finally:
            _QUIET.on = False
    if isinstance(case, str):
        case = case_of(conn, case)
    if not case or case["state"] not in DOCKET_STATES:
        return {"ok": False, "kind": "",
                "reason": "the matter is not before the court"}
    detail = case.get("detail_obj") or {}
    if detail.get("doom_applied"):
        return {"ok": False, "kind": "", "reason": "the doom is already given"}
    accused = case["accused_id"]
    if not accused:
        return {"ok": False, "kind": "", "reason": "no soul stands accused"}
    drow = _one(conn, "MATCH (c:Character {id: $id}) "
                      "RETURN coalesce(c.is_dead, false)", {"id": accused})
    if drow is None or bool(drow[0]):
        _set_case(conn, case["id"], state="moot")   # beyond the doom of men
        return {"ok": False, "kind": "moot",
                "reason": "the accused is beyond the doom of men"}
    # (C5g-1, §10f 1: a pressed TALE is judged by the same die - proof decides)
    # A case pressed against a FACE is dooms-ready only once the witness has
    # put the name to him: the arithmetic moot looks for him under the fort's
    # roof; absent, the matter is put off (three times, then it lapses).
    if face_pending(case):
        fh = face_hearing(conn, case, doer_in_fort(conn, case),
                          d_ord * 1440 + 600)
        if fh["state"] in ("put_off", "lapsed"):
            return {"ok": False, "kind": "", "face": fh["state"],
                    "reason": "the accused face was not in the hall"}
    county_id = case.get("county_id") or ""
    word = jm.case_word(case["crime"])
    spec = jm.classify(case["crime"])
    needed = oaths_needed(case)

    # 0. the oath on the stand: a knowing liar may crack (C5g-1)
    waver_at_hearing(conn, case, d_ord, judge_id=judge_id or "")
    if retracted(conn, case):        # the accuser took back his word: nothing stands
        return _retraction_acquit(conn, case, d_ord, by="moot")

    # 1+2. the oaths, by weight, and the evidence: who SAW it
    sworn, weight, seen = proof_of(conn, case)

    # 3. the judge's regard (an NPC judge only; the player dooms by chip)
    regard = 0
    if judge_id and not _is_player_cid(conn, judge_id):
        try:
            from db import challenge as ch
            regard = int(ch._rel(conn, judge_id, accused, only=("opinion",))["opinion"] or 0)
        except Exception as exc:
            print(f"[justice] judge's regard unread: {exc}")

    # 4. the one keyed roll
    p = clear_floor(conn, case, jm.oath_clear_p(weight, needed, seen, regard))
    # CASES C5i: he who confessed in open court is not oath-cleared (his word, heard, is proof)
    # (C6c-1: a confession drawn out by torture does not bar the oath - the court weighs it lightly)
    if (coerced_confession(conn, case) or not confessed_hearers(conn, case)) \
            and h01(f"{case['id']}|sitting") < p:
        _settle(conn, case, "acquitted", d_ord,
                {"sworn": sworn, "weight": weight, "seen": seen,
                 "p_clear": round(p, 3)}, by="moot")
        _court_word(conn, case, county_id, d_ord,
                    (f"Before the lord's moot, {len(sworn)} stood and swore "
                     f"for {_tok(accused)}, and the court cleared them in "
                     f"the matter of the {word}." if sworn else
                     f"The lord's moot cleared {_tok(accused)} in the "
                     f"matter of the {word}."))
        return dict((case_of(conn, case["id"])["detail_obj"].get("doom")
                     or {}), ok=True)
    # A3.6: a judge who is glad of the deed himself, or owes one who is,
    # leans the doom LIGHT - and the fact is left on the case for a later
    # audit or witness to find. The player's own judgement is never touched
    # (_crooked_judge is False for him; he dooms by chip).
    light = _crooked_judge(conn, case, judge_id)
    if light:
        print(f"[justice] crooked judge {judge_id} on {case['id']}")
        if case.get("detail_obj") is None:
            case["detail_obj"] = {}
        case["detail_obj"]["crooked_judge"] = judge_id
    doom = _doom_guilty(conn, case, county_id, d_ord, events, "moot",
                        sworn=sworn, judge_id=judge_id, light=light)
    if light:
        # the marker must survive whichever path wrote the doom
        fresh = case_of(conn, case["id"])
        if fresh and (fresh.get("detail_obj") or {}).get(
                "crooked_judge") != judge_id:
            fdet = fresh.get("detail_obj") or {}
            fdet["crooked_judge"] = judge_id
            _set_case(conn, case["id"], detail=json.dumps(fdet))
    return dict(doom, ok=True)


def migrate_and_moots(conn, d_ord, events, today_ord=None, state=None):
    """The daily pass's court business: the one-time re-routing of the
    retired hundred's cases, then every NPC lord's moot that sits today, then
    the church court (db/church_court.py) on its Sunday. Returns doomed count."""
    doomed = 0
    try:
        migrate_hundred_cases(conn)
    except Exception as exc:
        print(f"[justice] hundred migration skipped: {exc}")
    _DAILY_MOOT.on = True
    try:
        try:
            from db import moot_session
            doomed += int(moot_session.npc_moots(conn, d_ord, events) or 0)
        except Exception as exc:
            doomed += 1
            print(f"[justice] NPC moots skipped: {exc}")
        # the church court sits on its own day (C6): every county church head's
        # docket, as arithmetic, beside the moot's (player-stake Sunday cases held
        # for attendance when today_ord/state are passed)
        try:
            from db import church_court
            doomed += int(church_court.church_sittings(
                conn, d_ord, events, today_ord=today_ord, state=state) or 0)
        except Exception as exc:
            doomed += 1
            print(f"[justice] church sittings skipped: {exc}")
    finally:
        _DAILY_MOOT.on = False
    return doomed


SHIRE_HELD_KEY = "shire_held"
CHURCH_HELD_KEY = "church_held"


def _shire_held_due(conn, d_ord, events, state):
    """THE SHIRE'S HELD MATTERS (C7). On a quarter day a matter the lord has a
    stake in is not doomed at the day's first pass - he may yet ride to the
    county town and attend the sitting (shire_session). If the day goes by
    without him the matter is doomed by the same iron, here, on the first pass
    after its day, as of ITS day: N daily passes == one N-day jump."""
    doomed = 0
    held = state.get(SHIRE_HELD_KEY) or {}
    for key in sorted(held, key=int):
        q = int(key)
        if q >= int(d_ord):
            continue                       # its day has not gone by
        for case_id in held.pop(key) or []:
            case = case_of(conn, case_id)
            if (not case or case["state"] != "bound_over"
                    or (case.get("detail_obj") or {}).get("doom_applied")):
                continue                   # the sitting dooms it already
            _try_case(conn, case, case.get("county_id") or "", q, events,
                      court="shire")
            doomed += 1
    state[SHIRE_HELD_KEY] = held
    return doomed


def _shire_pass(conn, d_ord, events, today_ord=None, state=None):
    """The shire moot: blood and the great matters, on the quarter days
    (M4). One sitting hears every county's bound blood cases — and first
    (M5) declares the wolf's head over every soul who ran from the law.

    `today_ord` / `state` (the daily pass passes them): when the quarter day
    is TODAY, the matters the lord has a stake in are HELD for the sitting he
    may attend (shire_session.player_stake) rather than doomed at midnight.
    Without them (a probe's direct call) nothing is held."""
    doomed = 0
    if state is not None:
        doomed += _shire_held_due(conn, d_ord, events, state)
    if not jm.is_shire_day(d_ord):
        return doomed
    docket = []
    for row in _rows(conn,
                     "MATCH (k:CaseNode) WHERE k.state = 'bound_over' "
                     "RETURN k.id ORDER BY k.minted_minute, k.id"):
        case = case_of(conn, row[0])
        if case:
            docket.append(case)
    # outlawry first: the absconded do not get a hearing, they get the writ
    for case in list(docket):
        if (case.get("detail_obj") or {}).get("absconded") \
                and case["accused_id"]:
            declare_outlaw(conn, case["accused_id"], d_ord, events,
                           county_id=case.get("county_id"))
            detail = case["detail_obj"]
            detail["doom_applied"] = True
            detail["doom"] = {"kind": "outlawed", "by": "shire",
                              "day": int(d_ord)}
            _set_case(conn, case["id"], state="settled",
                      detail=json.dumps(detail))
            _wrong_glad(conn, case["id"], "outlawed", "shire")
            docket.remove(case)
            doomed += 1
    blood = [c for c in docket if c["court"] == "shire"]
    if state is not None and today_ord is not None \
            and int(d_ord) >= int(today_ord):
        try:
            from db import shire_session
            keep = [c for c in blood if shire_session.player_stake(conn, c)]
        except Exception as exc:
            print(f"[justice] shire stake unread: {exc}")
            keep = []
        if keep:
            held = state.setdefault(SHIRE_HELD_KEY, {})
            ids = set(held.get(str(d_ord)) or []) | {c["id"] for c in keep}
            held[str(d_ord)] = sorted(ids)
            blood = [c for c in blood if c not in keep]
    # No line (2026-09-23): the Moot Roll keeps the sitting's record.
    for case in blood:
        _try_case(conn, case, case.get("county_id") or "", d_ord, events,
                  court="shire")
        doomed += 1
    return doomed


# ---------------------------------------------------------------------------
# The wolf's head (M5) — outside the law, outside the peace
# ---------------------------------------------------------------------------

def is_outlawed(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.outlawed, false)", {"id": cid})
    return bool(row and row[0])


def declare_outlaw(conn, cid, d_ord, events, county_id=None):
    """The shire speaks the old words: let him bear the wolf's head.
    Chattels confiscate (split like the wite); the soul is severed from
    hearth and bed and parked in the wilds — a LEDGER soul, not a walker
    (the fort bubble owes nothing for the parked)."""
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, "
                     "coalesce(c.gold, 0), coalesce(c.outlawed, false), "
                     "'Player' IN c.roles", {"id": cid})
    if not row or bool(row[2]):
        return False
    name, gold, _o, is_player = row[0] or "a soul", int(row[1]), row[2], \
        bool(row[3])
    # Where they lived, read BEFORE hearth and bed are severed below: the
    # word of the writ goes home to the lord only if they were his people.
    home_place = None
    try:
        from db import post_engine as _pe_ol
        home_place = _pe_ol.place_of_char(conn, cid)
    except Exception:
        pass
    county = county_id
    if not county and home_place:
        county = county_of(conn, home_place)
    if not county:
        home = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                          "(l:LocationNode) RETURN l.id", {"id": cid})
        if home:
            county = county_of(conn, home[0])
            if not county:
                # CONTAINS nests: walk up one hop to enclosing fort/settlement
                up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                                "(l:LocationNode {id: $id}) RETURN p.id "
                                "ORDER BY p.id LIMIT 1", {"id": home[0]})
                if up:
                    county = county_of(conn, up[0])
    conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = true, "
                 "c.outlawed_day = $d", {"id": cid, "d": int(d_ord)})
    # chattels confiscate — the player keeps his purse (his forfeiture is
    # the standing hunt; stripping a playable character bricks the fun)
    if gold > 0 and not is_player:
        lord_cid, lord_title, lord_is_player, liege_cid = \
            (None, None, False, None)
        if county:
            lord_cid, lord_title, lord_is_player, liege_cid = \
                _county_lord(conn, county)
        if lord_cid:
            lord_share = int(gold * jm.OUTLAW_LORD_FRAC) if liege_cid \
                else gold
            king_share = gold - lord_share
            if lord_is_player and lord_title:
                # ONE transfer, outlaw -> the lord's treasury (before his purse is emptied)
                moved = _fine_to_title(conn, lord_title, lord_share,
                                       f"outlaw_{cid}_{d_ord}", d_ord,
                                       f"chattels of the outlaw {name}",
                                       payer=cid)
                if moved < lord_share:
                    # the chest could not take it (no such title row): the
                    # shortfall goes to the lord's own purse, never to nowhere
                    # (scarcity v2.15 D: the corpse's purse is zeroed below)
                    _add_gold(conn, lord_cid, lord_share - moved)
            else:
                # an NPC lord's chattels fill his chest (outlaw -> top title)
                _pay_chest(conn, cid, lord_cid, lord_share,
                           f"outlaw_{cid}_{d_ord}", d_ord,
                           f"chattels of the outlaw {name}")
            if king_share and liege_cid:
                # the king's part: outlaw -> the liege's top title (the zeroing
                # below takes only what these two transfers left)
                _pay_chest(conn, cid, liege_cid, king_share,
                           f"outlaw_{cid}_{d_ord}|k", d_ord,
                           f"chattels of the outlaw {name}")
        else:
            # No living lord of that county (a vacant seat, an unmapped
            # place): the chattels ESCHEAT to the county's title chest -
            # the purse below is zeroed, so coin must never go to nobody
            # (scarcity v2.15 D, user rule 10-25: no coin destroyed).
            from db import death_engine as _de_ol
            esc = _de_ol._escheat_title(
                conn, [p for p in (county, home_place) if p])
            if esc:
                _fine_to_title(conn, esc, gold, f"outlaw_{cid}_{d_ord}", d_ord,
                               f"chattels of the outlaw {name}", payer=cid)
        conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 0",
                     {"id": cid})
    if not is_player:
        # Prefer a hideout inside the outlaw's own county so outlaws do not
        # all gather at the first global hideout in the realm. Walk CONTAINS
        # (which nests down from County through settlements/landmarks, unlike
        # LOCATED_IN which does not nest). Fall back to the global pick when
        # the county has no hideout. ORDER BY l.id ensures deterministic
        # selection on both queries (Kuzu returns arbitrary insertion order
        # without ORDER BY).
        wild = None
        if county:
            wild = _one(conn, "MATCH (cty:LocationNode {id: $cid})-[:CONTAINS]->"
                              "(l:LocationNode) WHERE l.type = 'Structure' AND l.name CONTAINS 'Hideout' "
                              "AND NOT l.id ENDS WITH '_scene' RETURN l.id ORDER BY l.id LIMIT 1",
                        {"cid": county})
            if not wild:
                wild = _one(conn, "MATCH (cty:LocationNode {id: $cid})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"
                                  "(l:LocationNode) WHERE l.type = 'Structure' AND l.name CONTAINS 'Hideout' "
                                  "AND NOT l.id ENDS WITH '_scene' RETURN l.id ORDER BY l.id LIMIT 1",
                            {"cid": county})
        if not wild:
            wild = _one(conn, "MATCH (l:LocationNode) WHERE l.type = 'Structure' AND l.name CONTAINS "
                              "'Hideout' AND NOT l.id ENDS WITH '_scene' RETURN l.id ORDER BY l.id LIMIT 1")
        if wild:
            try:
                from db import outlaw_sites as _os_je
                _os_je.relocate_outlaw_to_hideout(conn, cid, wild[0])
            except Exception:
                conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": cid})
                conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"id": cid})
                conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                             {"id": cid, "l": wild[0]})
        else:
            conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": cid})
            conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"id": cid})
    if not is_player:
        _court_word(conn, {"fort_id": home_place or "", "accused_id": cid,
                           "victim_id": ""},
                    county,
                    d_ord,
                    f"The shire has spoken the old words over {_tok(cid)}: "
                    f"let them bear the wolf's head; any hand may take them.")
    return True


def inlaw(conn, cid, payer_id, d_ord, events=None):
    """The king's peace, bought back: the fee to the county lord, the
    writ lifted."""
    if not is_outlawed(conn, cid):
        return {"ok": False, "reason": "no writ stands against them"}
    have = _gold_of(conn, payer_id) or 0
    if have < jm.INLAW_FEE:
        return {"ok": False, "reason": "the fee is beyond the purse"}
    home = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                      "(l:LocationNode) RETURN l.id", {"id": payer_id})
    lord_cid = None
    paid_to_title = False
    if home:
        county = county_of(conn, home[0])
        if county:
            lord_cid, lord_title, lord_is_player, _l = \
                _county_lord(conn, county)
            if lord_is_player and lord_title:
                # ONE transfer, the payer -> the lord's treasury (he holds the fee, checked above)
                _fine_to_title(conn, lord_title, jm.INLAW_FEE,
                               f"inlaw_{cid}_{d_ord}", d_ord,
                               "an inlaw fee — the king's peace, bought",
                               payer=payer_id)
                lord_cid = None
                paid_to_title = True
    if not paid_to_title:
        _add_gold(conn, payer_id, -jm.INLAW_FEE)
    if lord_cid:
        _add_gold(conn, lord_cid, jm.INLAW_FEE)
    conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = false, "
                 "c.outlawed_day = 0", {"id": cid})
    # No toast (2026-09-23). A writ the lord's own purse lifted he knows of;
    # another's, the court writes of only if the soul was his people.
    if not _is_player_cid(conn, payer_id):
        home = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                          "(l:LocationNode) RETURN l.id", {"id": cid})
        _court_word(conn, {"fort_id": (home[0] if home else ""),
                           "accused_id": cid, "victim_id": ""},
                    county_of(conn, home[0]) if home else None, d_ord,
                    f"The writ against {_tok(cid)} is lifted; the king's "
                    f"peace covers them again.")
    return {"ok": True, "fee": jm.INLAW_FEE}


def pick_outlaw(conn, salt):
    """A named outlaw for the road's flavor (M5) — keyed, so the same
    ambush names the same wolf's head on every replay."""
    rows = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.outlawed, "
                       "false) AND coalesce(c.is_dead, false) = false "
                       "RETURN c.id, c.name ORDER BY c.id")
    if not rows:
        return None, None
    r = rows[int(h01(f"outlaw|{salt}") * len(rows)) % len(rows)]
    return r[0], r[1]


def _let_out_of_cell(conn, cid, d_ord):
    """The door law (doors epic WP2): the cell's lock is what holds a soul
    once the staging lets go, so a release must bring them out — or the freed
    would stay shut in for ever. door_locks.let_out ESCORTS this one soul out
    through the locked door into the room beyond and leaves the lock turned
    (doors review 2026-09-28: it no longer unlocks the cell for everyone); a
    no-op for anyone not in a locked room."""
    try:
        from db import door_locks
        door_locks.let_out(conn, cid, int(d_ord) * 1440, by="gaoler")
    except Exception as exc:
        print(f"[justice] let out skipped for {cid}: {exc}")


def _gaol_release(conn, d_ord, events):
    """Terms end. The event-window staging stops matching on its own; the
    column is the durable truth and this is its one release moment."""
    for cid, name in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.gaoled_until_day, 0) "
                  "> 0 AND c.gaoled_until_day <= $d RETURN c.id, c.name",
            {"d": d_ord}):
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.gaoled_until_day = 0", {"id": cid})
        _let_out_of_cell(conn, cid, d_ord)
        # By mouth (2026-09-23), and only from the lord's own cells.
        _release_word(conn, cid, d_ord)


def _service_debts(conn, d_ord, events):
    """The month's first day: every debtor pays what his purse can bear
    (deterministic — no dice); a cleared debt is deleted and remembered. A debtor whose
    petition for respite the lord granted (petitions, matters_state["debt_respite"]) pays
    that lord nothing until the respite ends."""
    try:
        from db import matters as _mt
        respite = _mt.load_matters_state(conn).get("debt_respite") or {}
    except Exception as exc:
        print(f"[justice] debt respites unread: {exc}")
        respite = {}
    for a, b, pence, case_id, kind in _rows(
            conn, "MATCH (x:Character)-[r:OWES_DEBT]->(y:Character) "
                  "RETURN x.id, y.id, r.pence, r.case_id, r.kind"):
        if str(kind or "").startswith("loan:"):
            continue    # a lord's loan: finance_loans services it in the month's waterfall
        _r = respite.get(a)
        if isinstance(_r, dict) and _r.get("to") == b and int(_r.get("until") or 0) > int(d_ord):
            continue    # granted respite: nothing is taken this month
        pence = int(pence or 0)
        if pence <= 0:
            conn.execute("MATCH (x:Character {id: $a})-[r:OWES_DEBT]->"
                         "(y:Character {id: $b}) WHERE r.case_id = $k "
                         "DELETE r", {"a": a, "b": b, "k": case_id})
            continue
        have = _gold_of(conn, a) or 0
        keep = 12  # a shilling stays in the purse — nobody starves for bot
        pay = min(pence, max(0, have - keep))
        if pay <= 0:
            continue
        if str(kind or "") == "wite":
            # a lord's justice income: the instalment fills his chest
            _pay_chest(conn, a, b, pay, f"{case_id}|inst|{d_ord}", d_ord,
                       "wite instalment")
        else:
            _add_gold(conn, a, -pay)
            _add_gold(conn, b, pay)
        left = pence - pay
        if left > 0:
            conn.execute("MATCH (x:Character {id: $a})-[r:OWES_DEBT]->"
                         "(y:Character {id: $b}) WHERE r.case_id = $k "
                         "SET r.pence = $p",
                         {"a": a, "b": b, "k": case_id, "p": left})
        else:
            conn.execute("MATCH (x:Character {id: $a})-[r:OWES_DEBT]->"
                         "(y:Character {id: $b}) WHERE r.case_id = $k "
                         "DELETE r", {"a": a, "b": b, "k": case_id})
            # No line (2026-09-23): a debt paid between others is nothing
            # the lord sees.


def _moot_sweep(conn):
    """The dead are beyond the doom of men. (open_cases never lists an
    'inquiry': with nobody charged it is not swept to moot - CASES C1 gate 5.)"""
    rows = _rows(
        conn,
        "MATCH (k:CaseNode) WHERE k.state IN ['grievance', 'accused', 'bound_over', 'tried'] "
        "RETURN k.id, k.accused_id ORDER BY k.minted_minute, k.id")
    if not rows:
        return
    acc_ids = sorted({acc for _kid, acc in rows if acc})
    alive_set = ({r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids "
              "AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": acc_ids})} if acc_ids else set())
    for kid, acc in rows:
        if not acc or acc not in alive_set:
            _set_case(conn, kid, state="moot")
