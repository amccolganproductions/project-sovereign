"""Letters API (letters epic M2) — compose at the desk, read what you hold.

Three player endpoints over the post_engine substrate:

    GET  /api/letter/recipients   who you can address (names you KNOW)
    POST /api/letter/send         seal a letter; it queues at the local nook
    GET  /api/letter/{id}         read a letter you hold or stand before

Reading is gated on possession or presence (OWNS_ITEM, or ITEM_AT your
current room) — which means snooped and stolen letters read exactly like
your own. Names inside the response are masked by KNOWS_NAME, and a signed
letter TEACHES the reader the sender's name, snoopers included.

Dev hooks (probes): POST /api/dev/send_letter, GET /api/dev/post_state.
"""
import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()

_conn = None
_get_room = None  # (cid) -> live room id, from main's character_locations

INTENTS = ("news", "request", "warning", "affection", "summons", "proposal")


def configure(conn, get_room=None):
    global _conn, _get_room
    _conn = conn
    if get_room is not None:
        _get_room = get_room


def _pe():
    from db import post_engine
    return post_engine


def _player_id():
    row = _pe()._one(_conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                            "RETURN c.id ORDER BY c.id LIMIT 1")
    if not row:
        raise HTTPException(status_code=404, detail="No player in this world")
    return row[0]


def _label(viewer, cid):
    """A name if the viewer knows it; an honest veil if not."""
    pe = _pe()
    if not cid:
        return "no one"
    try:
        from db import name_knowledge
        if not name_knowledge.knows_name(_conn, viewer, cid):
            return "a name unknown to you"
    except Exception:
        pass
    return pe._name_of(_conn, cid)


def _too_dark(pid):
    """True when the player's own room is darker than `dim` (the room
    lighting epic: a letter needs light to be read or written). No reading
    at all — outdoors, no live main — gates nothing."""
    try:
        import mainref
        M = mainref.live_main()
        if M is None or not hasattr(M, "player_light_level"):
            return False
        level = M.player_light_level(pid)
        if not level:
            return False
        from db import light_state
        return not light_state.at_least(level, "dim")
    except Exception:
        return False


def _date_of_minute(minute):
    try:
        d = datetime.date.fromordinal(max(1, int(minute) // 1440))
        return d.strftime("%d %B %Y")
    except Exception:
        return ""


def _pen_town(pid):
    """The town whose post house the lord stands in (his letter departs from it), or None."""
    try:
        from db import post_house
        return post_house.pen_town(_conn, pid, _get_room(pid) if _get_room else None)
    except Exception as exc:
        print(f"[post-house] pen town skipped: {exc}")
        return None


def _stand_place(pid):
    """The place the lord stands in when he is not on the road and not in a post house: a guest in another keep.
    None when he is at his seat, on the road, or unplaced (the letter then leaves from his seat as it always did)."""
    try:
        from db import word, matter_post
        if pid in matter_post._riders(_conn):      # on the road; a party HALTED in a town stands in it (journey state at_stop)
            return None
        here = word.lord_place(_conn, pid)
        return here if here and here != word.seat_of(_conn, pid) else None
    except Exception as exc:
        print(f"[post] stand place skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# Recipients — the names you can put on a letter
# ---------------------------------------------------------------------------

_PLACE_TYPE_SET = frozenset(("Fortification", "Settlement", "Village"))


def _places_of_chars(conn, pe, cids):
    """Bulk post_engine.place_of_char (bed roof, else anchor or 1-2 CONTAINS hops)."""
    if not cids:
        return {}
    pt = pe._PLACE_TYPES
    places = {}
    for cid, pid_ in pe._rows(
            conn, f"MATCH (p:LocationNode)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"
                  f"(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) WHERE c.id IN $ids AND p.type IN {pt} "
                  "RETURN c.id, p.id ORDER BY c.id, p.id", {"ids": cids}):
        places.setdefault(cid, pid_)
    rem = [c for c in cids if c not in places]
    if not rem:
        return places
    anchors = {}
    for cid, xid, xtype in pe._rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(x:LocationNode) WHERE c.id IN $ids "
                  "RETURN c.id, x.id, x.type ORDER BY c.id, x.id", {"ids": rem}):
        anchors.setdefault(cid, (xid, xtype))
    need = []
    for cid, (xid, xtype) in anchors.items():
        if xtype in _PLACE_TYPE_SET:
            places[cid] = xid
        else:
            need.append(xid)
    need = sorted(set(need))
    if need:
        up = {}
        for hops in ("-[:CONTAINS]->", "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"):
            todo = [x for x in need if x not in up]
            if not todo:
                break
            for xid, pid_ in pe._rows(
                    conn, f"MATCH (p:LocationNode){hops}(x:LocationNode) WHERE x.id IN $ids "
                          f"AND p.type IN {pt} RETURN x.id, p.id ORDER BY x.id, p.id", {"ids": todo}):
                up.setdefault(xid, pid_)
        for cid, (xid, _t) in anchors.items():
            if cid not in places and xid in up:
                places[cid] = up[xid]
    return places


@router.get("/api/letter/recipients")
def letter_recipients(from_stand: int = 0):
    """from_stand=1: the composer carries an ORDER or a matter's answer, which rides from the keep he stands in as a
    guest (_stand_place) - its ride times are reckoned from there. Without it, the plain-letter rule below."""
    pe = _pe()
    pid = _player_id()
    known = None
    try:
        from db import name_knowledge
        known = name_knowledge.named_set(_conn, pid)
    except Exception:
        known = None
    if known is None:  # pre-feature world: every face met is a name known
        known = {r[0] for r in pe._rows(
            _conn, "MATCH (p:Character {id: $p})-[:HAS_MET]-(c:Character) "
                   "RETURN DISTINCT c.id", {"p": pid})}
    out = []
    # How long a letter to each place takes: reckoned once per DISTINCT place
    # (the route is the costly part), from where the lord's pen is.
    _eta, _eta_from, _eta_now = {}, None, 0
    try:
        # from the post house he stands in, else his seat: the rule a PLAIN letter departs by (send_letter). An
        # order or a matter's answer sealed as a guest in another keep rides from THAT keep (_stand_place), and
        # this list cannot know which the composer will carry, so its ride time for those reads from the seat
        # (OPEN_ITEMS, orders travel; post_house_probe W4 holds the plain rule) - unless the composer says so (from_stand).
        _eta_from = (_pen_town(pid) or (_stand_place(pid) if from_stand else None)      # send_letter's origin_place
                     or pe.place_of_char(_conn, pid))
        _eta_now = pe._now_abs(_conn)
    except Exception as exc:
        print(f"[post] letter eta origin skipped: {exc}")
    from db import lieges as _lieges
    from db.masked_presence import station_role as _sr
    _tiers = _lieges.top_tiers_of(_conn, known)
    # bf1107 F-LETTER-2 (user 11-06 'letters take ~5 s'): ONE query for every known soul's
    # name / dead flag / roles instead of one per soul, plus bulk place & LocationNode reads.
    _rows_by_id = {}
    if known:
        try:
            for _r in pe._rows(
                    _conn, "MATCH (c:Character) WHERE c.id IN $ids "
                           "RETURN c.id, c.name, coalesce(c.is_dead, false), c.roles",
                    {"ids": sorted(known)}):
                _rows_by_id[_r[0]] = (_r[1], _r[2], _r[3])
        except Exception as exc:
            print(f"[post] recipients batch read skipped: {exc}")
    cands = []
    for cid in sorted(known):
        if cid == pid:
            continue
        row = _rows_by_id.get(cid)
        if row is None and not _rows_by_id:
            row = pe._one(_conn,
                          "MATCH (c:Character {id: $id}) "
                          "RETURN c.name, coalesce(c.is_dead, false), c.roles",
                          {"id": cid})
        if not row or row[1]:
            continue
        name = row[0] or ""
        if not name or (len(name) == 36 and name.count("-") == 4):
            continue  # unnamed placeholder shells take no letters
        cands.append((cid, name, row[2]))
    places = _places_of_chars(_conn, pe, [c[0] for c in cands])
    dist_places = sorted({p for p in places.values() if p})
    _place_name = ({r[0]: r[1] for r in pe._rows(
        _conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.name",
        {"ids": dist_places})} if dist_places else {})
    for cid, name, raw_roles in cands:
        place = places.get(cid)
        hint = _place_name.get(place, "") if place else ""
        roles = [str(r) for r in (raw_roles or [])
                 if str(r) not in ("Resident", "Household")]
        days = None
        if _eta_from and place:
            if place not in _eta:
                try:
                    _eta[place] = pe.estimate_days(_conn, _eta_from, place,
                                                   _eta_now)
                except Exception as exc:
                    print(f"[post] letter eta skipped: {exc}")
                    _eta[place] = None
            days = _eta[place]
        out.append({"cid": cid, "name": name, "hint": hint,
                    "role": _sr(roles, "", title_tier=_tiers.get(cid)),
                    "travel_days": days})
    return {"recipients": out}


# ---------------------------------------------------------------------------
# Send
# ---------------------------------------------------------------------------

class SendRequest(BaseModel):
    recipient_cid: str
    body: str
    intent: str = "news"
    # The letter's own opening and closing lines, in the lord's hand
    # (db/letter_form.py); the date and his name are set down by the clerk.
    greeting: str = ""
    closing: str = ""
    # Deeds the letter MAKES KNOWN (at most DEED_IDS_MAX): each must be one
    # the lord may tell (justice_api.tellable_deeds). The recipient learns
    # them when the letter reaches them; whoever reads it learns them too.
    deed_ids: list[str] = []
    # Match CONTRACTS the letter tells its recipient of (deed reactions P3,
    # db/contracts.py): each must be the lord's own match with the recipient
    # an untold soul of his side. Told when it reaches them; they answer,
    # and the answer rides back.
    contract_ids: list[str] = []
    # C8 (the traitor's letter, db/plot_betray.py): the lord selling what he
    # knows of a rival / his liege to `recipient_cid` ({target_cid, price_d?}),
    # or answering a traitor's offer that reached him ({letter_id, answer:
    # pay | spurn | expose}). A depose plot's invitations and replies are NOT
    # here: they ride C5's plot letters (/api/intrigue/invite_letter, /answer).
    betray_offer: dict | None = None
    betray_answer: dict | None = None
    # THE LORD'S ANSWERS TO MATTERS (bug inbox 11-04, db/matter_post.py):
    # [{matter_id, verb, choice?, args?}], at most matter_post.MAX_ANSWERS,
    # every one to THIS recipient. A deferred answer takes effect when the
    # letter reaches them; a kind with its own letter (blackmail, a plot
    # invitation, a spy's or envoy's order) acts now and these words ride in
    # it. With answers attached the page may be left empty (the plain line
    # of each answer stands for it).
    matters: list[dict] = []
    # THE LORD'S JUSTICE ORDERS BY LETTER (P8a, db/matter_post.py): [{key?, kind, args}]
    orders: list[dict] = []
    # A VISIT THE LORD PROPOSES (visits epic, backend/visits_api.py): the id of
    # the visit this letter carries. Delivered to the soul it is written to, it
    # is answered there and then (visits.on_letter).
    visit_id: str = ""
    in_reply_to: str = ""


class AnswerGateRequest(BaseModel):
    source: str
    ref_id: str
    choice: str = ""
    target_cid: str = ""
    args: dict = {}


@router.post("/api/letter/answer_gate")
def letter_answer_gate(req: AnswerGateRequest):
    from db import matter_post
    pid = _player_id()
    return matter_post.answer_gate(_conn, pid, req.source, req.ref_id, req.choice, req.target_cid, req.args) if pid else {"ok": False, "reason": "There is no lord to act."}


DEED_IDS_MAX = 3


def _plot_betray():
    """db.plot_betray, or None until it exists (a betrayal needs its engine)."""
    try:
        from db import plot_betray
        return plot_betray
    except ImportError:
        return None


@router.get("/api/letters/tellable")
def letters_tellable(to_cid: str = ""):
    """The deeds the lord may make known by letter: [{deed_id, text, doers,
    matter, fresh}], newest first. With `to_cid` (the letter's addressee) the
    listener filter applies: a deed the addressee did, suffered, is in the cast
    of, or already knows is left out (report 20261103-234112)."""
    import justice_api
    try:
        members = [to_cid] if to_cid else None
        return {"deeds": justice_api.tellable_deeds(_conn, _player_id(), members)}
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[tell] letter listing skipped: {exc}")
        return {"deeds": []}


_NUM_WORDS = ("no time", "a day", "two days", "three days", "four days",
              "five days", "six days", "seven days", "eight days", "nine days",
              "ten days", "eleven days", "twelve days")


def _days_words(n):
    n = max(1, int(n))
    return _NUM_WORDS[n] if n < len(_NUM_WORDS) else f"{n} days"


@router.post("/api/letter/send")
def send_letter(req: SendRequest):
    pe = _pe()
    pid = _player_id()
    captive_exempt = False
    if pid:
        try:
            from db import dungeon as _dg_pa
            if _dg_pa.edge_of(_conn, pid):
                from db import matter_post as _mp_cap
                no_extra = not (req.betray_answer or req.betray_offer or req.orders or req.deed_ids or req.contract_ids or req.visit_id)
                captive_exempt = no_extra and _mp_cap.is_captive_reply(_conn, pid, req.recipient_cid, list(req.matters or []))
                if not captive_exempt:
                    raise HTTPException(
                        status_code=423,
                        detail="Your correspondence is censored while held captive; use the Captivity card to smuggle a letter.")
        except HTTPException:
            raise
        except Exception:
            pass
    body = (req.body or "").strip()
    if req.betray_answer:
        # Answering a traitor's offer is a chip, not a composed page: plot_betray
        # moves the silver / forwards the proof and seals whatever rides.
        pb = _plot_betray()
        fn = getattr(pb, "answer_betray_offer", None)
        if fn is None:
            raise HTTPException(status_code=400, detail="You cannot do that now")
        res = fn(_conn, pid, str(req.betray_answer.get("letter_id") or ""),
                 str(req.betray_answer.get("answer") or ""), body,
                 pe._now_abs(_conn), str(req.betray_answer.get("purse") or "privy"))
        if not (res or {}).get("ok"):
            raise HTTPException(status_code=400, detail=(res or {}).get(
                "reason") or "You cannot do that now")
        return {"status": "ok", **res}
    # THE ANSWERS IT CARRIES (db/matter_post.py): each must stand on an open
    # matter not already on the road and go to this recipient, or the whole
    # letter is refused (a stale pick must not seal as something else).
    matter_rows = []
    if req.matters:
        from db import matter_post
        try:
            ok_m, why_m, matter_rows = matter_post.check_answers(
                _conn, pid, req.recipient_cid, list(req.matters))
        except Exception as exc:
            print(f"[matter-post] answers unchecked, refused: {exc}")
            ok_m, why_m = False, "That answer cannot be sealed."
        if not ok_m:
            raise HTTPException(status_code=400, detail=why_m)
    order_rows = []
    if req.orders:
        from db import matter_post
        try: ok_o, why_o, order_rows = matter_post.check_orders(_conn, pid, req.recipient_cid, list(req.orders))
        except Exception as exc:
            print(f"[matter-post] orders unchecked, refused: {exc}")
            ok_o, why_o = False, "That order cannot be sealed."
        if not ok_o: raise HTTPException(status_code=400, detail=why_o)
    if not body and (matter_rows or order_rows):
        body = " ".join(r["prefill"] for r in (matter_rows + order_rows))
    if req.visit_id:
        from db import visits as _visits
        if not _visits.can_carry(_conn, req.visit_id, pid, req.recipient_cid):
            raise HTTPException(status_code=400,
                                detail="That visit is not yours to propose now")
    if not body:
        raise HTTPException(status_code=400, detail="An empty page seals nothing")
    if len(body) > pe.BODY_MAX:
        raise HTTPException(status_code=400,
                            detail=f"A letter bears at most {pe.BODY_MAX} characters")
    intent = req.intent if req.intent in INTENTS else "news"
    # THE DEEDS IT MAKES KNOWN: each must be one the lord may tell, or the
    # whole letter is refused (a stale pick must not seal as something else).
    deed_ids = []
    for did in (req.deed_ids or []):
        if did and did not in deed_ids:
            deed_ids.append(did)
    if len(deed_ids) > DEED_IDS_MAX:
        raise HTTPException(status_code=400, detail="You cannot make that known")
    if deed_ids:
        import justice_api
        try:
            ok_ids = {r["deed_id"]
                      for r in justice_api.tellable_deeds(_conn, pid)}
        except Exception as exc:
            print(f"[tell] letter deeds unchecked, refused: {exc}")
            ok_ids = set()
        if any(d not in ok_ids for d in deed_ids):
            raise HTTPException(status_code=400,
                                detail="You cannot make that known")
    contract_ids = []
    for iid in (req.contract_ids or []):
        if iid and iid not in contract_ids:
            contract_ids.append(iid)
    if contract_ids:
        from db import contracts
        for iid in contract_ids:
            try:
                ok_c, why_c = contracts.letter_ok(_conn, pid, req.recipient_cid, iid)
            except Exception as exc:
                print(f"[post] the letter's match unchecked, refused: {exc}")
                ok_c, why_c = False, "You cannot tell them of that by letter"
            if not ok_c:
                raise HTTPException(status_code=400, detail=why_c)
    row = pe._one(_conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.is_dead, false)",
                  {"id": req.recipient_cid})
    if row is None:
        raise HTTPException(status_code=404, detail="No such soul")
    if row[0]:
        raise HTTPException(status_code=400, detail="The dead read no letters")
    # A pen needs light (room lighting epic). A 409 with the world's line:
    # the composer stays open with the letter in it, and shows the refusal.
    if _too_dark(pid):
        raise HTTPException(status_code=409, detail="It is too dark to write.")

    # THE HAND THAT HOLDS THE PEN (the needs epic, phase 4). A letter written
    # drunk, sleepless, starving or frayed is not the letter that was meant —
    # and the edit happens BEFORE create_letter, so the words that are stored,
    # carried, read and snooped are the words that were really set down. The
    # recipient is the only soul "present" at a desk. line_editor never raises
    # and returns the typed body on any failure.
    edited = False
    try:
        import line_editor as _le_post
        import mainref
        _M = mainref.live_main()
        _prow = pe._one(_conn, "MATCH (c:Character {id: $id}) RETURN "
                               "coalesce(c.stress, 0), c.visible_traits, "
                               "c.hidden_traits", {"id": pid})
        _ed_player = {"id": pid,
                      "stress": (_prow[0] if _prow else 0) or 0,
                      "visible_traits": list((_prow[1] if _prow else None) or []),
                      "hidden_traits": list((_prow[2] if _prow else None) or [])}
        _to_nm = pe._name_of(_conn, req.recipient_cid)
        _ed_post = _le_post.edit_if_needed(
            _conn, getattr(_M, "ai_client", None), _ed_player, body,
            pe._now_abs(_conn), channel="letter",
            present=[_to_nm] if _to_nm else [])
        # Half again the original is inside the editor's own cap but can
        # still cross the page's — a letter that would not fit is no letter.
        if _ed_post.get("changed") and len(_ed_post["line"]) <= pe.BODY_MAX:
            body = _ed_post["line"]
            edited = True
            print("[editor] letter body changed")
        elif _ed_post.get("changed"):
            print("[editor] letter rewrite overran the page; kept as written")
    except Exception as _edx:
        print(f"[editor] letter skipped: {_edx}")

    # Answers whose kind seals its OWN letter act now, these words riding in
    # it; with nothing else to carry, no second (ordinary) letter is minted.
    self_rows = [r for r in matter_rows if r.get("route") == "self"]
    self_own = [r for r in self_rows if not r.get("mint_letter")]
    self_ride = [r for r in self_rows if r.get("mint_letter")]
    deferred_rows = [r for r in matter_rows if r.get("route") == "deferred"]
    if self_own and not self_ride and not deferred_rows and not order_rows and not deed_ids and not contract_ids \
            and not req.betray_offer:
        from db import matter_post
        results = matter_post.act_self(_conn, pid, self_own, body)
        if not any(r["ok"] for r in results):
            raise HTTPException(status_code=400, detail=(
                results[0]["reason"] if results and results[0]["reason"]
                else "That answer cannot be sealed."))
        lines = [ln for r in results for ln in r["lines"]]
        return {"status": "ok", "letter_id": "", "body": body, "edited": edited,
                "narration": " ".join(lines) or
                "You seal your answer and leave it for the post.",
                "matter_results": results}

    # THE POST HOUSE AS A PLACE (Living Towns): sealed while he stands in a town's post house, the
    # letter departs from THAT town (db/post_house.py); anywhere else it leaves from his seat.
    pen_town = _pen_town(pid)
    # A letter that carries ORDERS or matter answers, sealed while he is a guest in another keep, rides from THAT keep
    # (it left from his seat and landed in no time at the officer's bed). Ordinary letters are left as they were.
    origin_place = pen_town or (_stand_place(pid) if (order_rows or matter_rows) else None)
    reply_to = str(req.in_reply_to or "") or next((str(r.get("in_reply_to") or "") for r in matter_rows if r.get("in_reply_to")), "")
    lid = pe.create_letter(_conn, pid, req.recipient_cid, body, intent=intent,
                           signed=True, origin="player", from_place=origin_place,
                           reply_to=reply_to, allow_captive=captive_exempt)
    if not lid:
        raise HTTPException(status_code=500, detail="The letter would not seal")
    letter = pe.load_letter(_conn, lid)
    try:
        from db import letter_form
        g = " ".join((req.greeting or "").split())[:letter_form.GREETING_MAX]
        c = " ".join((req.closing or "").split())[:letter_form.CLOSING_MAX]
        if letter is not None and (g or c):
            letter_form.apply_parts(letter, g, c)
            pe.save_letter(_conn, letter)
    except Exception as exc:
        print(f"[post] the letter's greeting/closing skipped: {exc}")
    # SEALED FIRST (before the visit, deeds, contracts and a betray offer take their marks on the letter): if the
    # order cannot be written, nothing else has been done for a letter that is withdrawn.
    if order_rows and letter is not None:
        from db import matter_post
        try:
            matter_post.seal_orders(_conn, letter, order_rows, pe._now_abs(_conn))
        except Exception as exc:
            # the record of the order could not be written: the letter must not ride as if it carried it
            # (the client would show the order on its way). Withdrawn, as a refused betray offer is.
            print(f"[matter-post] orders not sealed on {lid}: {exc}")
            try: pe.set_state(_conn, letter, "ignored")
            except Exception as exc2: print(f"[matter-post] unsealed letter {lid} not withdrawn: {exc2}")
            try: matter_post.on_letter_lost(_conn, letter, "ignored")      # nothing may point at a letter that was never sent
            except Exception as exc3: print(f"[matter-post] unsealed letter {lid} cleanup skipped: {exc3}")
            raise HTTPException(status_code=500, detail="The order could not be sealed, and nothing was sent.")
        letter = pe.load_letter(_conn, lid) or letter
    if req.visit_id and letter is not None:
        try:
            letter["visit_id"] = req.visit_id
            pe.save_letter(_conn, letter)
            from db import visits as _visits_sl
            _v = _visits_sl.get(_conn, req.visit_id)
            if _v is not None:
                _v["letter"] = lid
                _visits_sl._write(_conn, _v)
        except Exception as exc:
            print(f"[post] the letter's visit_id skipped: {exc}")
    if deed_ids and letter is not None:
        try:
            letter["deed_ids"] = deed_ids
            pe.save_letter(_conn, letter)
        except Exception as exc:
            print(f"[post] the letter's deed_ids skipped: {exc}")
        try:
            from db import blackmail      # C7: writing a deed he swore silence on is breaking it
            for _did in deed_ids:
                blackmail.on_silence_broken(_conn, pid, _did, pe._now_abs(_conn))
        except Exception as exc:
            print(f"[post] silence-broken check skipped: {exc}")
    if contract_ids and letter is not None:
        try:
            letter["contract_ids"] = contract_ids
            pe.save_letter(_conn, letter)
            # word of the match now RIDES to them: the match waits on this
            # letter (it does not bind under the rider), and no second
            # telling goes after it (db/contracts.py in_flight)
            from db import contracts
            for iid in contract_ids:
                contracts.mark_in_flight(_conn, iid, req.recipient_cid,
                                         f"letter:{lid}", by=pid)
        except Exception as exc:
            print(f"[post] the letter's contract_ids skipped: {exc}")
    if req.betray_offer and letter is not None:
        # The lord sells what he knows: plot_betray mints the sold_secret deed,
        # attaches the offer and the proof to the letter, and keeps the plot.
        pb = _plot_betray()
        fn = getattr(pb, "attach_player_betray_offer", None)
        res = fn(_conn, letter, req.betray_offer, pid, pe._now_abs(_conn)) \
            if fn else None
        if not (res or {}).get("ok"):
            print(f"[post] betray offer not attached: {res}")
            pe.set_state(_conn, letter, "ignored")
            if order_rows:
                from db import matter_post as _mp_b
                _mp_b.on_letter_lost(_conn, letter, "ignored")
            raise HTTPException(status_code=400, detail=(res or {}).get(
                "reason") or "You cannot sell that now")
        # attach_desk_offer saved the letter BY ID: re-read it, or the later
        # eta save below would write back this stale copy and drop the offer
        letter = pe.load_letter(_conn, lid) or letter
    matter_results = []
    if matter_rows and letter is not None:
        # sealed: a deferred answer rides and takes effect when the letter
        # reaches them; a self-sealing kind acts now with these words riding on `lid`
        from db import matter_post
        try:
            matter_post.seal_deferred(_conn, letter, deferred_rows, pe._now_abs(_conn))
        except Exception as exc:
            print(f"[matter-post] answers not sealed on {lid}: {exc}")
        if self_rows:
            matter_results = matter_post.act_self(_conn, pid, self_rows, body, reply_letter_id=lid)
            no_side = not (deferred_rows or order_rows or deed_ids or contract_ids or req.visit_id or req.betray_offer)
            if self_ride and not any(r["ok"] for r in matter_results) and no_side:
                pe.set_state(_conn, letter, "ignored")
                raise HTTPException(status_code=400, detail=(matter_results[0]["reason"] if matter_results and matter_results[0]["reason"] else "That answer cannot be sealed."))
            ok_ride = [r for r in self_ride if r["matter_id"] in {x["matter_id"] for x in matter_results if x["ok"]}]
            if ok_ride:
                letter = pe.load_letter(_conn, lid) or letter
                cur_ma = list(letter.get("matter_answers") or [])
                for r in ok_ride:
                    cur_ma.append({"matter_id": r["matter_id"], "verb": r["verb"], "choice": r["choice"], "line": r["line"], "landed": True})
                    if r.get("inst_id") and not letter.get("instrument_id"):
                        letter["instrument_id"], letter["instrument_choice"] = r["inst_id"], r["choice"]
                letter["matter_answers"] = cur_ma; pe.save_letter(_conn, letter)
        # (matter_post stamps the letter BY ID too: re-read before the eta save below)
        letter = pe.load_letter(_conn, lid) or letter
    # A letter written and sealed is a thing set out and finished — the
    # purpose bar's own definition. Sealed, not merely opened: this runs only
    # after create_letter has really stored it.
    try:
        from db import needs as _needs_l
        from db import drama_engine as _de_l
        _needs_l.fill(_conn, pid, _de_l.now_abs(_conn),
                      why="a letter sealed", purpose=10)
    except Exception as _e_lp:
        print(f"[needs] letter purpose skipped: {_e_lp}")
    afar = letter.get("to_place") and \
        letter.get("to_place") != letter.get("from_place")
    narration = ("You seal the letter and leave it for the post; "
                 "a rider will carry it when the mail goes out."
                 if afar else
                 "You seal the letter and leave it for the post.")
    if pen_town:
        # sealed in a town's post house (Living Towns): it leaves from there, and a rider may be hired
        # at that counter to carry it at once
        narration = (narration.replace("leave it for the post", "leave it at the post house")
                     + (" Ask at the counter if you would have a rider take it at once."
                        if afar else ""))
    if afar:
        try:
            _d = pe.estimate_days(_conn, letter.get("from_place"),
                                  letter.get("to_place"), pe._now_abs(_conn))
            if _d is not None:
                letter["eta_day"] = pe._now_abs(_conn) // 1440 + _d
                pe.save_letter(_conn, letter)
                # bf1107 F-LETTER-1 (user 11-06 'is it 5 days one way?'): the figure is ONE WAY
                narration += (" It should reach them in about %s; any answer has the same road"
                              " to ride back." % _days_words(_d))
        except Exception as exc:
            print(f"[post] letter eta skipped: {exc}")
    if contract_ids and letter is not None and letter.get("contract_ids"):
        # say what rode with it: a told match was otherwise invisible (user 11-03)
        narration += (" It tells them of the match; their answer will ride back."
                      if len(contract_ids) == 1 else
                      " It tells them of the matches; their answers will ride back.")
    if letter is not None and letter.get("matter_answers"):
        _ans = [a for a in letter["matter_answers"] if isinstance(a, dict) and not a.get("order")]
        _ord = [a for a in letter["matter_answers"] if isinstance(a, dict) and a.get("order")]
        if _ans and _ord:
            narration += " It carries your answers and orders; they stand when it reaches them."
        elif _ord:
            narration += (" It carries your order; it stands when it reaches them." if len(_ord) == 1
                          else " It carries your orders; they stand when it reaches them.")
        elif _ans:
            narration += (" It carries your answer; it stands when it reaches them." if len(_ans) == 1
                          else " It carries your answers; they stand when it reaches them.")
    out = {"status": "ok", "letter_id": lid, "body": body, "edited": edited, "narration": narration}
    if matter_results:
        out["matter_results"] = matter_results
        for r in matter_results:
            for k in ("succession", "game_over", "moved"):
                if r.get(k) is not None: out[k] = r[k]
    return out


# ---------------------------------------------------------------------------
# The writing desk (2026-10-19): a lord's mail at his own seat lies there
# ---------------------------------------------------------------------------

@router.get("/api/letters/desk")
def letters_desk():
    pe = _pe()
    pid = _player_id()
    info = pe.unread_for(_conn, pid)
    return {"room_id": pe.desk_room_of(_conn, pid),
            "on_desk": info["on_desk"], "unread": info["unread"],
            "carried_count": len(pe.carried_letters(_conn, pid)),
            "carry_cap": pe.CARRIED_LETTER_CAP}


class GatherDeskBody(BaseModel):
    desk_id: str = ""
    letter_ids: list[str] = []


class StoreDeskBody(BaseModel):
    letter_ids: list[str] = []
    desk_id: str = ""
    folder: str = ""


class TakeFromDeskBody(BaseModel):
    letter_id: str
    desk_id: str = ""


class OrganizeLettersBody(BaseModel):
    letter_ids: list[str] = []
    folder: str


def _desk_left_count(pe, pid, here, desk_id):
    desk_id = (desk_id or "").rsplit(":", 1)[0]
    return sum(
        1 for l in pe.all_letters(_conn)
        if l.get("state") not in ("queued", "in_transit", "lost", "ignored")
        and (not desk_id or (l.get("desk_id") or "") in ("", desk_id))
        and (l.get("sender_cid") == pid or pe._delivery_target(l) == pid or l.get("state") == "purloined")
        and (pe._one(_conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r:LocationNode) RETURN r.id",
                     {"i": l["id"]}) or [None])[0] == here
    )


@router.post("/api/letters/gather_desk")
def letters_gather_desk(body: GatherDeskBody | None = None):
    pe, pid = _pe(), _player_id()
    desk, here = pe.desk_room_of(_conn, pid), (_get_room(pid) if _get_room else None)
    desk_id, lids = (body.desk_id if body else ""), ((body.letter_ids or None) if body else None)
    at_desk = bool(pe.desk_in_room(_conn, here, desk_id)) if desk_id else bool((desk and here == desk) or pe.desk_in_room(_conn, here, ""))
    if not here or not at_desk:
        return {"ok": False, "reason": "not_at_desk", "gathered": [], "count": 0}
    carried0 = len(pe.carried_letters(_conn, pid))
    ids = pe.gather_desk(_conn, pid, pe._now_abs(_conn), room_id=here, desk_id=desk_id or None, letter_ids=lids)
    left, carried1 = _desk_left_count(pe, pid, here, desk_id), len(pe.carried_letters(_conn, pid))
    if not ids and carried0 >= pe.CARRIED_LETTER_CAP and left > 0:
        return {"ok": False, "reason": "satchel_full", "gathered": [], "count": 0, "left_on_desk": left,
                "carried": carried1, "cap": pe.CARRIED_LETTER_CAP,
                "message": f"Your satchel already holds {pe.CARRIED_LETTER_CAP} letters — store some at a desk before taking more."}
    partial = bool(left and carried1 >= pe.CARRIED_LETTER_CAP)
    return {"ok": True, "gathered": ids, "count": len(ids), "left_on_desk": left, "partial": partial,
            "carried": carried1, "cap": pe.CARRIED_LETTER_CAP,
            **({"message": f"Took {len(ids)}; {left} left on the desk (satchel holds at most {pe.CARRIED_LETTER_CAP})."} if partial else {})}


@router.post("/api/letters/store_desk")
def letters_store_desk(body: StoreDeskBody):
    pid = _player_id()
    return _pe().store_desk(_conn, pid, _get_room(pid) if _get_room else None, body.desk_id, body.letter_ids, body.folder or None)


@router.post("/api/letters/take_from_desk")
def letters_take_from_desk(body: TakeFromDeskBody):
    pe, pid = _pe(), _player_id()
    here = _get_room(pid) if _get_room else None
    if not here or not pe.desk_in_room(_conn, here, body.desk_id):
        return {"ok": False, "reason": "not_at_desk"}
    ok_cap, carried, cap = pe.can_carry_letter(_conn, pid)
    if not ok_cap:
        return {"ok": False, "reason": "satchel_full", "carried": carried, "cap": cap,
                "message": f"Your satchel already holds {cap} letters — store some at a desk before taking another."}
    ids = pe.gather_desk(_conn, pid, pe._now_abs(_conn), room_id=here, desk_id=body.desk_id or None, letter_ids=[body.letter_id])
    if not ids:
        return {"ok": False, "reason": "not_on_desk", "carried": carried, "cap": cap}
    return {"ok": True, "letter_id": ids[0], "carried": len(pe.carried_letters(_conn, pid)), "cap": cap}


@router.post("/api/letters/organize")
def letters_organize(body: OrganizeLettersBody):
    pid = _player_id()
    return _pe().organize_letters(_conn, pid, _get_room(pid) if _get_room else None, body.letter_ids, body.folder)


# ---------------------------------------------------------------------------
# The post house as a place (Living Towns, db/post_house.py): all gated on his LIVE room
# ---------------------------------------------------------------------------

class HireRiderBody(BaseModel):
    letter_id: str = ""


def _gold_of(pid):
    row = _pe()._one(_conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)", {"id": pid})
    return int(row[0]) if row else 0


@router.get("/api/post_house/state")
def post_house_state():
    """What the post house he stands in offers: {here, open, reason, town, waiting, outbox, purse}."""
    from db import post_house
    pid = _player_id()
    return post_house.state_for(_conn, pid, _get_room(pid) if _get_room else None)


@router.post("/api/post_house/collect")
def post_house_collect():
    """The postmaster hands over the letters waiting for the lord at his seat."""
    from db import post_house
    pid = _player_id()
    r = post_house.collect(_conn, pid, _get_room(pid) if _get_room else None)
    return {**r, "unread": _pe().unread_for(_conn, pid)["unread"]}


@router.post("/api/post_house/hire_rider")
def post_house_hire_rider(body: HireRiderBody):
    """A rider at once for one letter lying in this house's nook; the fee to the postmaster."""
    from db import post_house
    pid = _player_id()
    r = post_house.hire_rider(_conn, pid, _get_room(pid) if _get_room else None, body.letter_id)
    return {**r, "coin": _gold_of(pid)}


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------

@router.get("/api/letter/{letter_id}")
def read_letter(letter_id: str, desk_id: str = ""):
    pe = _pe()
    pid = _player_id()
    # A covering note the model has finished (the steward's on his account,
    # a line beneath a seal) is laid on its letter before it is read - the
    # post round that drains them runs only every two game hours.
    try:
        from db import instrument_cover
        instrument_cover.drain(_conn)
    except Exception as exc:
        print(f"[post] covering notes skipped: {exc}")
    letter = pe.load_letter(_conn, letter_id)
    if letter is None:
        raise HTTPException(status_code=404, detail="No such letter")

    holds_row = pe._one(_conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->"
                               "(i:ItemNode {id: $i}) RETURN i.id",
                        {"c": pid, "i": letter_id})
    holds = bool(holds_row) and not isinstance(letter.get("placed"), dict)
    at_row = pe._one(_conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->"
                            "(r:LocationNode) RETURN r.id", {"i": letter_id})
    here = _get_room(pid) if _get_room else None
    placed_room = str(letter["placed"].get("room") or "") if isinstance(letter.get("placed"), dict) else ""
    in_room = bool(here and ((at_row and at_row[0] == here) or placed_room == here))
    if not holds and at_row and here and at_row[0] == here and desk_id and letter.get("desk_id"):
        base = desk_id.rsplit(":", 1)[0] if ":" in desk_id else desk_id
        if letter["desk_id"] not in (desk_id, base):
            raise HTTPException(status_code=403, detail="That letter lies in another desk.")
    if not holds and not in_room:
        try:
            if (at_row and pe._delivery_target(letter) == pid
                    and letter.get("state") == "delivered_room"
                    and at_row[0] == pe.desk_room_of(_conn, pid)):
                # The Span's "Read it" wakes the lord with the desk's letters
                # before him wherever he stands: reading is allowed then.
                span_open = False
                try:
                    from db import span_engine
                    span_open = bool(span_engine.is_open(_conn))
                except Exception as exc:
                    print(f"[post] span check skipped: {exc}")
                if not span_open:
                    raise HTTPException(status_code=409, detail={
                        "reason": "on_desk", "room_id": at_row[0]})
                holds = True
        except HTTPException:
            raise
        except Exception as exc:
            print(f"[post] desk check skipped: {exc}")
        if not holds:
            raise HTTPException(status_code=403,
                                detail="The letter is not before you")

    # A letter whose writer has not yet put pen to it (a letter home or a
    # secret note the model is still writing) has nothing to read: narration,
    # not a voice, and nothing below marks it read.
    if pe.unwritten(_conn, letter):
        return {"id": letter_id, "refused": True,
                "narration": "The page is still blank."}

    # Words need light (room lighting epic). A refusal in the world's voice
    # rather than an error, and BEFORE anything below marks it read or
    # teaches the signature: a letter held in the dark is not a letter read.
    if _too_dark(pid):
        return {"id": letter_id, "refused": True,
                "narration": "It is too dark to read."}

    now = pe._now_abs(_conn)
    # A signed hand teaches its name — snoopers learn like anyone.
    if letter.get("signed"):
        try:
            from db import name_knowledge
            name_knowledge.ensure_knows_name(
                _conn, pid, letter["sender_cid"], "letter", now)
        except Exception:
            pass

    mine = pid in (letter.get("recipient_cid"), letter.get("sender_cid"))
    # WHOEVER READS IT LEARNS WHAT IT MAKES KNOWN: a stolen or snooped letter
    # teaches its reader (the lord's own letters teach him nothing new).
    if letter.get("deed_ids") and letter.get("sender_cid") != pid:
        try:
            from db import deeds as _deeds_rd
            for _did in letter["deed_ids"]:
                _deeds_rd.learn(_conn, pid, _did, "letter", now)
        except Exception as exc:
            print(f"[post] deeds made known by the letter skipped: {exc}")
    if letter.get("recipient_cid") != pid and letter.get("sender_cid") != pid             and letter.get("word_events"):
        # a SNOOPED / stolen carrier letter teaches its reader what it carries
        # (the report is not committed to the lord: carriers.commit_carrier)
        try:
            from db import carriers as _car_sn
            _car_sn.on_letter_read(_conn, letter, pid, now)
        except Exception as exc:
            print(f"[post] snooped carrier letter skipped: {exc}")
    if pe._delivery_target(letter) == pid and letter.get("state") in (
            "queued", "in_transit", "delivered_hand", "delivered_room",
            "collected"):
        pe.set_state(_conn, letter, "read", read_minute=now)
        # Opening the letter is the word reaching him: every docket card held
        # on it (an officer's digest, a petition, a writ) joins the docket now.
        try:
            from db import bearer as _bearer_rd
            _bearer_rd.release_letter(_conn, letter_id)
        except Exception as exc:
            print(f"[post] delivery holds not released: {exc}")
        # A letter from the other end of a visit: opening it is how the lord
        # learns how the visit stands (visits.mine shows nothing sooner).
        if letter.get("sender_cid") != pid:
            try:
                from db import visits as _visits_rd
                _visits_rd.on_letter_read(_conn, letter, pid, now)
            except Exception as exc:
                print(f"[post] visit not noted on reading: {exc}")
        try:
            import player_api
            player_api._write_player_memory(
                pid, f"Read a letter from {_label(pid, letter['sender_cid'])}.",
                about_id=letter["sender_cid"],
                dedup_key=f"ltr_read_{letter_id}")
        except Exception:
            pass
        # A news letter (db/word.py) carries its events: read, they are known.
        try:
            from db import word as _word_rd
            _word_rd.on_letter_read(_conn, letter, pid, now)
        except Exception as exc:
            print(f"[post] news pins on reading skipped: {exc}")
        # A CARRIER LETTER (C6: a spy's, envoy's or kinsman's report): opening it
        # is the moment the lord KNOWS what it carries (carriers, the one pipeline).
        if letter.get("sender_cid") != pid and letter.get("word_events"):
            try:
                from db import carriers as _car_rd
                _car_rd.on_letter_read(_conn, letter, pid, now)
            except Exception as exc:
                print(f"[post] carrier report on reading skipped: {exc}")
        # A PLOT LETTER (C5): breaking the seal is the only thing that teaches
        # the plot and makes an invitation answerable; a reply's member joins
        # only now, as the leader reads it (plot_schemes, the one door).
        if pe.is_plot_mail(letter):
            try:
                from db import plot_schemes
                plot_schemes.on_letter_read(_conn, letter, pid, now)
            except Exception as exc:
                print(f"[post] plot letter on reading skipped: {exc}")
        # THE CHAIR'S MINUTES carry no word_events (council_cover.send): reading
        # them is how the lord hears the table's advice (bug inbox 10-21 eve)
        if (letter.get("form") or {}).get("kind") == "minutes":
            try:
                from db import council_recs as _cr_rd
                _cr_rd.mark_delivered(_conn)
            except Exception as exc:
                print(f"[post] council advice not marked heard: {exc}")
    # A MATCH MADE FOR THE LORD, told by letter (deed reactions P3): read,
    # he is told of it (contracts.on_letter - the one door; it acts only
    # for the letter's own addressee) and it waits on his answer.
    if letter.get("contract_ids") and letter.get("recipient_cid") == pid \
            and letter.get("sender_cid") != pid:
        try:
            letter.setdefault("id", letter_id)
            from db import contracts
            contracts.on_letter(_conn, letter, pid, now)
        except Exception as exc:
            print(f"[post] the match the letter carries skipped: {exc}")

    # A BLACKMAIL letter (C7): breaking the seal is the moment a demand reaches
    # the lord (it joins his docket only now), an answer lands for the
    # blackmailer, and a snooper learns the secret it names and the extortion
    # (blackmail.on_letter guards each case by sender / addressee).
    bm_view = None
    if pe.is_blackmail_mail(letter):
        try:
            from db import blackmail
            letter.setdefault("id", letter_id)
            blackmail.on_letter(_conn, letter, pid, now)
            bm_view = blackmail.letter_view(_conn, letter, pid)
        except Exception as exc:
            print(f"[post] blackmail letter on reading skipped: {exc}")

    # A TRAITOR'S OFFER (C8): until it is paid for, the proof stays sealed.
    betray_view = None
    if pe.is_betray_mail(letter):
        # Breaking the seal is the moment the sold secret / the payment reaches the lord (plot_betray, the one
        # door): the buyer learns what it carries, the seller's coin lands, a snooper finds the traitor out, and
        # a returned letter settles the plot. NPC readers are settled by post_engine; the lord reads here.
        try:
            from db import plot_betray
            letter.setdefault("id", letter_id)
            plot_betray.on_letter_delivered(_conn, letter, pid, now)
        except Exception as exc:
            print(f"[post] betray letter on reading skipped: {exc}")
    bo = letter.get("betray_offer")
    if isinstance(bo, dict) and letter.get("recipient_cid") == pid:
        betray_view = {k: v for k, v in bo.items()
                       if not (bo.get("preview_only")
                               and k in ("intel_snap", "secret_deed_ids"))}
    # THE MATTERS IT CARRIES (bug inbox 11-04, report 001904): an officer's
    # digest or a petition by letter names the matters it brought; those still
    # open are answered from here by letter (db/matter_post.py). And the lord's
    # own letter shows the answers it carries and whether they landed.
    letter_matters, matter_answers, letter_orders = [], [], []
    try:
        from db import matter_post
        if letter.get("matter_ids") and letter.get("recipient_cid") == pid:
            letter_matters = matter_post.matters_on_letter(_conn, pid, letter)
        if letter.get("sender_cid") == pid:
            matter_answers = [dict(a) for a in (letter.get("matter_answers") or [])
                              if isinstance(a, dict)]
            letter_orders = [dict(a) for a in matter_answers if a.get("order")]
    except Exception as exc:
        print(f"[matter-post] letter matters skipped: {exc}")
    plot_invites = []
    if pe.is_plot_mail(letter) and letter.get("recipient_cid") == pid:
        try:
            from db import plot_schemes
            plot_invites = plot_schemes.letter_invite_cards(_conn, letter, pid)
        except Exception as exc:
            print(f"[post] plot invite cards skipped: {exc}")

    return {
        "id": letter_id,
        # chip cards for a READ plot invitation ([] for every other letter):
        # {plot_id, leader, target, kind, aim, aim_label, offered_role,
        #  offered_job, offered_job_label, state, choices:[{id,label,...}]}
        "plot_invites": plot_invites,
        # the open matters this letter brought ([] otherwise): {id, line, lede,
        # kind, source, source_label, due_day, verbs, letter_to, on_road}
        "matters": letter_matters,
        # the lord's own letter: the answers it carries ({matter_id, verb,
        # choice, line, landed?, failed?}), [] otherwise
        "matter_answers": matter_answers,
        "orders": letter_orders,
        # a blackmail demand's chip card / an answer's terms, ABSENT otherwise
        # (blackmail.letter_view: kind demand | demand_sent | reply)
        **({"blackmail": bm_view} if bm_view else {}),
        # a traitor's offer of secrets for coin (chips: pay | spurn | expose,
        # posted back as betray_answer), ABSENT otherwise
        **({"betray_offer": betray_view} if betray_view else {}),
        "body": letter.get("body", ""),
        "sender": _label(pid, letter.get("sender_cid")),
        "recipient": _label(pid, letter.get("recipient_cid")),
        "signed": bool(letter.get("signed")),
        "intent": letter.get("intent", "news"),
        "state": letter.get("state"),
        "returned": bool(letter.get("returned")),
        "yours": mine,
        # a copy of a letter between two other souls, made by the lord's agent
        # (db/spy_staff.py): nothing to answer, nobody to reply to
        "intercepted": bool(letter.get("intercepted")),
        "date": _date_of_minute(letter.get("sent_minute", 0)),
        # The letter's shape (db/letter_form.py): the writer's greeting and
        # closing, where it was written, the account's form.
        **_letter_parts_payload(letter),
        # What it sets down to make known, in the reader's own names (a
        # stolen letter shows it too).
        "made_known": _made_known_payload(letter, pid),
        # how the reader took the lord's own letter (post_engine.felt_payload): felt (debug
        # numbers), felt_line, felt_tone; ABSENT when nothing was applied
        **_felt_payload(letter, pid),
        # The seal (heraldry plan D4): the writer's house arms, only for a
        # SIGNED letter (or his own) whose writer the reader can name. An
        # unsigned letter's wax tells nothing. ABSENT, never null, otherwise.
        **_sender_arms_payload(letter, pid),
    }


def _sender_arms_payload(letter, pid):
    # Signed, or the lord's OWN letter. Not merely one addressed to him: an
    # unsigned letter to the lord must not name its writer by his wax.
    sender = letter.get("sender_cid")
    if not sender or not (letter.get("signed") or sender == pid):
        return {}
    # The wax shows its device whether or not the reader knows whose it is
    # (heraldry: a seal is seen, not told); only the arms are sent, never
    # the house's name.
    try:
        from db import heraldry_store
        got = heraldry_store.arms_of_characters(_conn, [sender]).get(sender)
        return {"sender_arms": got["arms"]} if got else {}
    except Exception as exc:
        print(f"[post] seal arms skipped: {exc}")
        return {}


def _felt_payload(letter, pid):
    try:
        return _pe().felt_payload(_conn, letter, pid)
    except Exception as exc:
        print(f"[post] felt line skipped: {exc}")
        return {}


def _made_known_payload(letter, pid):
    try:
        return _pe().made_known_lines(_conn, letter, pid)
    except Exception as exc:
        print(f"[post] made-known lines skipped: {exc}")
        return []


def _letter_parts_payload(letter):
    try:
        from db import letter_form
        return letter_form.parts_payload(_conn, letter)
    except Exception as exc:
        print(f"[post] letter parts skipped: {exc}")
        return {}


@router.get("/api/letters/matters_for/{cid}")
def letters_matters_for(cid: str):
    """The open matters the lord may answer in a letter to `cid` (bug inbox
    11-04, the composer's 'Matters to answer'), not those already on the road:
    {matters: [{id, line, lede, kind, source, source_label, due_day, verbs,
    letter_to}]}. Statecraft is not here: it is answered in its own letter."""
    try:
        from db import matter_post
        return {"matters": matter_post.matters_for(_conn, _player_id(), cid)}
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[matter-post] matters for {cid} skipped: {exc}")
        return {"matters": []}


# ---------------------------------------------------------------------------
# Dev hooks — probes drive the pipeline without a desk or a mouse
# ---------------------------------------------------------------------------

class DevSendRequest(BaseModel):
    recipient_cid: str
    body: str = "A test of the post."
    intent: str = "news"
    sender_cid: str = ""
    origin: str = "player"


@router.post("/api/dev/send_letter")
def dev_send_letter(req: DevSendRequest):
    pe = _pe()
    sender = req.sender_cid or _player_id()
    lid = pe.create_letter(_conn, sender, req.recipient_cid, req.body,
                           intent=req.intent, signed=True, origin=req.origin)
    return {"letter_id": lid,
            "letter": pe.load_letter(_conn, lid) if lid else None}


@router.get("/api/dev/post_state")
def dev_post_state():
    pe = _pe()
    return {"letters": pe.all_letters(_conn),
            "state": pe._load_state(_conn)}


# ---------------------------------------------------------------------------
# C8 UI: the traitor's letters, read-only (db/betray_views.py). One block, kept
# apart from the send/read routes above so the C8 review fixes merge cleanly.
# ---------------------------------------------------------------------------

@router.get("/api/letters/sellable")
def letters_sellable(recipient_cid: str = ""):
    """What the lord could sell, by letter, to `recipient_cid` (a living landed
    ruler): [{target_cid, target_name, secrets, intel, price_d}]. [] when there
    is nothing to sell - the composer then shows no toggle."""
    if not recipient_cid:
        return {"targets": []}
    try:
        from db import betray_views
        return {"targets": betray_views.sell_options(_conn, _player_id(), recipient_cid)}
    except Exception as exc:
        print(f"[post] sellable listing skipped: {exc}")
        return {"targets": []}


@router.get("/api/letters/betray_views")
def letters_betray_views():
    """{views: {letter_id: card}} for every traitor's offer the lord has opened:
    the price, whose secrets, whether it still stands, and which purse can pay
    (betray_views.offer_letter_view)."""
    try:
        from db import betray_views
        return {"views": betray_views.offer_views(_conn, _player_id())}
    except Exception as exc:
        print(f"[post] betray views skipped: {exc}")
        return {"views": {}}
