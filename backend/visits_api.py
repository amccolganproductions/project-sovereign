"""
Visits endpoints (visits & letters epic, phase 3a) - the lord starts a visit.

  GET  /api/visits/options?cid=   what the composer may offer with this soul:
                                  per way (invite / ask) the earliest day, the
                                  purposes that fit, the stay range, or why not
  POST /api/visits/invite         the lord HOSTS: he asks `cid` to come to him
  POST /api/visits/ask            the lord is the GUEST: he asks to come to `cid`
  POST /api/visits/invite_here    face to face: a soul standing with the lord is
  POST /api/visits/ask_here       asked, no letter; he answers AT ONCE (data only)
  GET  /api/visits/mine           the lord's live visits, fogged (only the ones
                                  he knows: an unread proposal to him is absent,
                                  one he made shows 'awaiting' until the answer
                                  letter is read)

A proposal is a visit 'proposed' (db/visits.py) AND a letter from the lord
(post_api.send_letter, so the dark room, the needs-edited hand, the greeting
and closing all apply). The soul it is written to answers on DELIVERY
(visits.on_letter) and his reply letter is written by the model. All the rules
live in db/visits.py; nothing here decides anything.

Wire-up (main.py):
    try:
        import visits_api
        visits_api.configure(conn)
        app.include_router(visits_api.router)
    except Exception as e:
        print(f"[visits] api mount skipped: {e}")
"""
import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from db import visits

router = APIRouter()

_conn = None


def configure(conn):
    global _conn
    _conn = conn


def _player_id():
    pid = visits.player_id(_conn)
    if not pid:
        raise HTTPException(status_code=404, detail="No player character")
    return pid


def _iso(day):
    try:
        return datetime.date.fromordinal(int(day)).isoformat()
    except Exception:
        return ""


def _fail(code, reason=""):
    return {"ok": False, "code": code, "reason": reason or visits.reason_text(code)}


class ProposalRequest(BaseModel):
    cid: str
    arrive_day: int            # the day ORDINAL (the same count GET /api/visits/options returns)
    stay_days: int = visits.DEFAULT_STAY_DAYS
    purpose: str = "friendship"
    # the lord's own words (optional): empty = a plain first-person line of
    # facts stands for it, his to have edited in the composer
    body: str = ""
    greeting: str = ""
    closing: str = ""


def _default_line(mode, arrive_day, stay_days):
    when = visits.date_words(arrive_day)
    if mode == "invite":
        return f"I ask you to come to me on {when}, and to stay {stay_days} days."
    return f"I ask leave to come to you on {when}, and to stay {stay_days} days."


def _propose(req, mode):
    pid = _player_id()
    cid = req.cid
    if cid == pid:
        return _fail("self")
    try:
        from db import name_knowledge
        if not name_knowledge.knows_name(_conn, pid, cid):
            return _fail("unknown", "You do not know that name.")
    except Exception:
        pass     # an old world without name knowledge: every face is a name
    guest, host = (cid, pid) if mode == "invite" else (pid, cid)
    vid, code = visits.create_proposal(_conn, guest, host, pid, req.purpose,
                                       req.arrive_day, req.stay_days)
    if not vid:
        return _fail(code)
    import post_api
    body = (req.body or "").strip() or _default_line(mode, req.arrive_day, req.stay_days)
    try:
        res = post_api.send_letter(post_api.SendRequest(
            recipient_cid=cid, body=body, intent="request",
            greeting=req.greeting, closing=req.closing, visit_id=vid))
    except HTTPException as exc:
        # the letter would not seal (a dark room, an empty page): no visit
        # was proposed - nothing is left standing
        visits.cancel(_conn, vid, "not_sent")
        return _fail("send_failed", str(exc.detail))
    except Exception as exc:
        print(f"[visits] proposal letter failed: {exc}")
        visits.cancel(_conn, vid, "not_sent")
        return _fail("send_failed", "The letter would not seal.")
    v = visits.get(_conn, vid) or {}
    return {"ok": True, "visit_id": vid, "letter_id": res.get("letter_id") or "",
            "narration": res.get("narration") or "",
            "mode": mode, "state": v.get("state") or "proposed",
            "arrive_day": int(v.get("arrive_day") or req.arrive_day),
            "depart_day": int(v.get("depart_day") or 0)}


@router.post("/api/visits/invite")
def visits_invite(req: ProposalRequest):
    return _propose(req, "invite")


@router.post("/api/visits/ask")
def visits_ask(req: ProposalRequest):
    return _propose(req, "ask")


class HereRequest(BaseModel):
    """A visit put face to face to a soul standing with the lord (no letter)."""
    cid: str
    arrive_day: int            # the day ORDINAL (as GET /api/visits/options returns)
    stay_days: int = visits.DEFAULT_STAY_DAYS
    purpose: str = "friendship"


def _here(req, mode):
    pid = _player_id()
    if req.cid and req.cid != pid:
        try:
            from db import name_knowledge
            if not name_knowledge.knows_name(_conn, pid, req.cid):
                return _fail("unknown", "You do not know that name.")
        except Exception:
            pass     # an old world without name knowledge: every face is a name
    res = visits.propose_in_person(_conn, pid, req.cid, mode, req.purpose,
                                   req.arrive_day, req.stay_days)
    if not res.get("ok"):
        return res
    nm = res["who"]["name"] or "They"
    when = visits.date_words(res["arrive_day"])
    if res["answer"] == "yes":
        res["narration"] = (f"{nm} will come to you on {when}." if mode == "invite"
                            else f"{nm} will receive you on {when}.")
    elif res["answer"] == "another_time":
        res["narration"] = f"{nm} cannot do that day, and proposes {when} instead."
    else:
        res["narration"] = (f"{nm} will not come." if mode == "invite"
                            else f"{nm} will not have you.")
    res["arrive_iso"] = _iso(res["arrive_day"])
    res["depart_iso"] = _iso(res["depart_day"])
    return res


@router.post("/api/visits/invite_here")
def visits_invite_here(req: HereRequest):
    """The lord HOSTS: he asks a soul standing with him to come to him. No
    letter. The soul answers at once (answer: yes | no | another_time); the
    parley voices it (the reply's words are the model's, told these facts)."""
    return _here(req, "invite")


@router.post("/api/visits/ask_here")
def visits_ask_here(req: HereRequest):
    """The lord is the GUEST: he asks a soul standing with him leave to come
    to his keep. As invite_here."""
    return _here(req, "ask")


@router.get("/api/visits/options")
def visits_options(cid: str, here: bool = False):
    pid = _player_id()
    out = visits.options(_conn, pid, cid, in_person=bool(here))
    for m in out["modes"].values():
        m["earliest_arrive_iso"] = _iso(m.get("earliest_arrive_day"))
    out["today_iso"] = _iso(out["today"])
    return out


@router.get("/api/visits/mine")
def visits_mine():
    pid = _player_id()
    rows = visits.mine(_conn, pid)
    for r in rows:
        r["arrive_iso"] = _iso(r["arrive_day"])
        r["depart_iso"] = _iso(r["depart_day"])
    return {"visits": rows, "today": visits._today(_conn)}


# ===========================================================================
# PHASE 4 - the stay
# ===========================================================================
#
#  GET  /api/visits/cost?cid=&stay_days=   what hosting this guest for so long
#                                          would cost, and whether larder and
#                                          purse can bear it (the composer warns)
#  GET  /api/visits/stays                  the guests staying under the lord's roof
#  POST /api/visits/{id}/extend            {days}            -> the guest's answer
#  POST /api/visits/{id}/shorten           {days, reason}    -> the guest's answer
#  POST /api/visits/{id}/guest_ask_answer  {answer: yes|no}  -> a guest's ask, answered
#  POST /api/visits/{id}/farewell          the lord's "Farewell" chip
#  POST /api/visits/{id}/ride_with         the lord's "Ride with them" chip
#  GET  /api/visits/gate                   unbidden parties at his gate
#  POST /api/visits/{id}/let_in | /bar     what he does about them
#
# All the rules live in db/visits.py. A guest's line, when his model wrote one,
# rides back as `line`; with no model the server decides and `line` is "".

class ExtendRequest(BaseModel):
    days: int


class ShortenRequest(BaseModel):
    days: int
    reason: str = "none"      # one of visits.STAY_REASONS: war, plague, famine, death, duty, none


class AskAnswerRequest(BaseModel):
    answer: str = ""          # "yes" | "no"
    yes: bool | None = None   # or a plain bool


def _my_visit(visit_id, states=("staying", "leaving")):
    """The visit, if it is the lord's to act on (he is the host)."""
    pid = _player_id()
    v = visits.get(_conn, visit_id)
    if not v or v.get("host") != pid:
        raise HTTPException(status_code=404, detail="No such guest")
    if states and v["state"] not in states:
        raise HTTPException(status_code=409, detail="That guest is not staying")
    return pid, v


@router.get("/api/visits/cost")
def visits_cost(cid: str, stay_days: int = visits.DEFAULT_STAY_DAYS):
    pid = _player_id()
    out = visits.expected_cost(_conn, cid, pid, stay_days)
    out["cid"] = cid
    return out


@router.get("/api/visits/stays")
def visits_stays():
    """The lord's guests under his roof (staying or leaving), with what the
    chips need: the ask a guest has put to him, whether he has come to take
    his leave, whether he offers the road home, the ledger as the lord's own
    steward would know it."""
    pid = _player_id()
    today = visits._today(_conn)
    rows = []
    for v in visits.live_for(_conn, pid):
        if v.get("host") != pid or v["state"] not in ("staying", "leaving") or v.get("gate"):
            continue
        f = visits.facts_of(_conn, v["id"])
        ask = visits.pending_ask(_conn, v["id"])
        rows.append({
            "id": v["id"], "cid": v["guest"], "name": visits._name(_conn, v["guest"]),
            "purpose": v.get("purpose"), "state": v["state"],
            "arrive_day": int(v.get("arrive_day") or 0),
            "depart_day": int(v.get("depart_day") or 0),
            "depart_iso": _iso(v.get("depart_day")),
            "days_left": max(0, int(v.get("depart_day") or 0) - today),
            "ask": ask,
            "farewell": ({"sought": bool(f.get("farewell_sought")),
                          "ride_offer": visits.ride_offer(_conn, v["id"])}
                         if v["state"] == "leaving" else None),
            "ledger": {"audiences": int(f.get("audiences") or 0),
                       "feasts": len(f.get("feasts") or []),
                       "gifts": len(f.get("gifts") or []),
                       "shortfall_days": int(f.get("shortfall_days") or 0),
                       "hosted_coin": int(f.get("hosted_coin") or 0),
                       "hosted_pd": int(f.get("hosted_pd") or 0)},
            "reasons": list(visits.STAY_REASONS),
        })
    return {"stays": rows, "today": today}


@router.post("/api/visits/{visit_id}/extend")
def visits_extend(visit_id: str, req: ExtendRequest):
    _my_visit(visit_id)
    return visits.extend_stay(_conn, visit_id, req.days)


@router.post("/api/visits/{visit_id}/shorten")
def visits_shorten(visit_id: str, req: ShortenRequest):
    _my_visit(visit_id)
    return visits.shorten_stay(_conn, visit_id, req.days, req.reason)


@router.post("/api/visits/{visit_id}/guest_ask_answer")
def visits_guest_ask_answer(visit_id: str, req: AskAnswerRequest):
    _my_visit(visit_id)
    yes = req.yes if req.yes is not None else (req.answer or "").strip().lower() in ("yes", "y", "true")
    return visits.answer_guest_ask(_conn, visit_id, bool(yes))


@router.post("/api/visits/{visit_id}/farewell")
def visits_farewell(visit_id: str):
    _my_visit(visit_id, states=("leaving",))
    ok = visits.farewell(_conn, visit_id)
    return {"ok": bool(ok), "narration": "You take your leave of one another." if ok else ""}


@router.post("/api/visits/{visit_id}/ride_with")
def visits_ride_with(visit_id: str):
    _my_visit(visit_id, states=("leaving",))
    inv = visits.ride_with(_conn, visit_id)
    if not inv:
        return {"ok": False, "code": "no_offer"}
    out = {"ok": True, "invite": inv, "planned": False}
    try:
        import travel_api
        res = travel_api.travel_invite_answer(travel_api.InviteAnswer(accept=True))
        out["planned"] = bool(res.get("accepted"))
        out["message"] = res.get("message") or ""
    except HTTPException as exc:
        # the road could not be planned: the invitation stands on the HUD to be
        # answered again; the goodbye is said and he waits for first light
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        out["message"] = detail.get("message") or str(exc.detail)
    except Exception as exc:
        print(f"[visits] ride plan failed: {exc}")
    return out


@router.get("/api/visits/gate")
def visits_gate():
    pid = _player_id()
    return {"gate": visits.at_gate(_conn, pid), "today": visits._today(_conn)}


@router.post("/api/visits/{visit_id}/let_in")
def visits_let_in(visit_id: str):
    _my_visit(visit_id, states=("staying",))
    return visits.let_in(_conn, visit_id)


@router.post("/api/visits/{visit_id}/bar")
def visits_bar(visit_id: str):
    _my_visit(visit_id, states=("staying",))
    return visits.bar(_conn, visit_id)
