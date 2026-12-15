"""
intrigue_api.py - HTTP surface of the Intrigue Book (Epic C phase C5, Part D).

The player acts by chips only: every endpoint is a button's door onto db/plot_schemes (one engine). A refusal is
{ok: False, reason}; nothing here reads a plot the player has not learned (the views in plot_schemes are fogged).

  GET  /api/intrigue/book                  -> plot_schemes.book_payload
  GET  /api/intrigue/target/{target_id}    -> plot_schemes.target_intrigue_view
  POST /api/intrigue/start         {target_id, kind, aim}
  POST /api/intrigue/invite_letter {plot_id, target_id, role, job?, body?}
  POST /api/intrigue/answer        {plot_id, choice, reply_body?}
  POST /api/intrigue/withdraw      {plot_id}
  POST /api/intrigue/strike        {plot_id}
  POST /api/intrigue/abandon       {plot_id}
"""
from fastapi import APIRouter
from pydantic import BaseModel

from db import diplomacy as dp, plot_schemes

router = APIRouter()
_conn = None


def configure(conn):
    global _conn
    _conn = conn


def _c():
    import war_api
    return war_api._conn or _conn


def _live_locations():
    """The live character_locations dict, or None when unpopulated (plot_schemes falls back to the store)."""
    try:
        import tick_engine
        getter = getattr(tick_engine, "_get_locations", None)
        locs = getter() if getter else None
        return locs or None
    except Exception:
        return None


class StartPlotBody(BaseModel):
    target_id: str = ""
    kind: str = ""
    aim: str = ""


class InviteLetterBody(BaseModel):
    plot_id: str = ""
    target_id: str = ""
    role: str = "supporter"
    job: str = ""
    body: str = ""


class AnswerInviteBody(BaseModel):
    plot_id: str = ""
    choice: str = ""
    reply_body: str = ""


class PlotIdBody(BaseModel):
    plot_id: str = ""


def _player(conn):
    return dp.player_id(conn) if conn is not None else None


def _guard(fn):
    """Run one engine call; a refusal or a slip is a reason, never a 500."""
    conn = _c()
    pid = _player(conn)
    if not pid:
        return {"ok": False, "reason": "There is no lord to act."}
    try:
        res = fn(conn, pid)
    except Exception as exc:
        print(f"[intrigue] {exc}")
        return {"ok": False, "reason": "That cannot be done now."}
    if isinstance(res, dict) and res.get("ok") is False and not res.get("reason"):
        res["reason"] = "That cannot be done now."
    return res


@router.get("/api/intrigue/book")
def api_intrigue_book():
    conn = _c()
    pid = _player(conn)
    if not pid:
        return {"ok": False, "reason": "There is no lord to act.", "buckets": {}, "spies": None}
    try:
        payload = plot_schemes.book_payload(conn, pid, locations=_live_locations())
    except Exception as exc:
        print(f"[intrigue] book skipped: {exc}")
        return {"ok": False, "reason": "The book cannot be opened now.", "buckets": {}, "spies": None}
    # C7: the Leverage bucket (book_payload leaves it empty) - the secrets he can press and the
    # demands that have actually REACHED him; never a secret an NPC merely holds.
    try:
        from db import blackmail
        held, on_you = blackmail.player_leverage_view(conn, pid), blackmail.demands_on_player_view(conn, pid)
        lev = payload.setdefault("buckets", {}).setdefault("leverage", {})
        lev["secrets_held"] = held.get("secrets", [])
        lev["demands_on_you"] = on_you.get("open", [])
        lev["you_hold"], lev["held_on_you"] = held, on_you
    except Exception as exc:
        print(f"[intrigue] leverage bucket skipped: {exc}")
    return payload


@router.get("/api/intrigue/leverage")
def api_intrigue_leverage():
    """The Leverage view alone: {you_hold: player_leverage_view, held_on_you: demands_on_player_view}."""
    conn = _c()
    pid = _player(conn)
    if not pid:
        return {"ok": False, "reason": "There is no lord to act.", "you_hold": {}, "held_on_you": {}}
    try:
        from db import blackmail
        return {"ok": True, "you_hold": blackmail.player_leverage_view(conn, pid),
                "held_on_you": blackmail.demands_on_player_view(conn, pid)}
    except Exception as exc:
        print(f"[intrigue] leverage skipped: {exc}")
        return {"ok": False, "reason": "The ledger cannot be opened now.", "you_hold": {}, "held_on_you": {}}


@router.get("/api/intrigue/target/{target_id}")
def api_intrigue_target(target_id: str):
    return _guard(lambda c, pid: plot_schemes.target_intrigue_view(c, pid, target_id))


@router.post("/api/intrigue/start")
def api_intrigue_start(body: StartPlotBody):
    return _guard(lambda c, pid: plot_schemes.start_plot(c, pid, body.target_id, body.kind, body.aim))


@router.post("/api/intrigue/invite_letter")
def api_intrigue_invite_letter(body: InviteLetterBody):
    return _guard(lambda c, pid: plot_schemes.send_letter_invite(
        c, pid, body.target_id, body.plot_id, body.role, job=body.job, body=(body.body or "")[:600]))


@router.post("/api/intrigue/answer")
def api_intrigue_answer(body: AnswerInviteBody):
    def _ans(c, pid):
        from db import plots
        plot = plots.get_plot(c, body.plot_id)
        res = plot_schemes.answer_invitation(c, body.plot_id, pid, body.choice,
                                             reply_body=(body.reply_body or "")[:600])
        if isinstance(res, dict) and res.get("ok") and res.get("channel") == "face":
            # C8: a depose plot put to him face to face - its leader hears the answer on his next turn
            try:
                import sys
                import parley_turn
                m = sys.modules.get("main")
                if m is not None:
                    parley_turn.note_depose_answer(
                        parley_turn._session_for(m, {"id": pid}), plot, body.choice)
            except Exception as exc:
                print(f"[intrigue] depose answer note skipped: {exc}")
        return res
    return _guard(_ans)


@router.post("/api/intrigue/withdraw")
def api_intrigue_withdraw(body: PlotIdBody):
    return _guard(lambda c, pid: plot_schemes.withdraw_from_plot(c, pid, body.plot_id))


@router.post("/api/intrigue/strike")
def api_intrigue_strike(body: PlotIdBody):
    return _guard(lambda c, pid: plot_schemes.execute_strike(c, pid, body.plot_id, locations=_live_locations()))


@router.post("/api/intrigue/abandon")
def api_intrigue_abandon(body: PlotIdBody):
    return _guard(lambda c, pid: plot_schemes.abandon_plot(c, pid, body.plot_id))


# ---------------------------------------------------------------------------
# C7: blackmail by letter (the lord's own demand, and his answer to one that reached him)
# ---------------------------------------------------------------------------

class LetterDemandBody(BaseModel):
    recipient_cid: str = ""
    deed_id: str = ""
    demand: str = ""            # coin | silence | vote | favour
    amount: int = 0
    silence_deed_id: str = ""
    title_id: str = ""
    motion_key: str = ""
    vote_side: str = "for"
    plot_id: str = ""


class LetterAnswerBody(BaseModel):
    choice: str = ""            # comply | refuse


@router.get("/api/letters/leverage")
def api_letters_leverage(recipient_cid: str = ""):
    """The secrets the lord holds on `recipient_cid` and what he may demand for each (the letter
    composer's 'Demand for silence' picker): {ok, deeds: [deed + options]}."""
    conn = _c()
    pid = _player(conn)
    if not pid or not recipient_cid:
        return {"ok": True, "deeds": []}
    try:
        from db import blackmail
        rows = [dict(d, options=blackmail.demand_options(conn, pid, recipient_cid, d["deed_id"]))
                for d in blackmail.blackmailable_deeds(conn, pid, recipient_cid) if not d.get("active_demand_id")]
        return {"ok": True, "deeds": rows}
    except Exception as exc:
        print(f"[blackmail] letter leverage skipped: {exc}")
        return {"ok": True, "deeds": []}


@router.post("/api/letters/blackmail")
def api_letters_blackmail(body: LetterDemandBody):
    """The lord writes his price: validate, stand the demand 'in_flight', seal the SIGNED demand letter
    (terms are the instrument's, never his voice). -> {ok, bm_id, letter_id} | {ok: False, reason}."""
    conn = _c()
    pid = _player(conn)
    if not pid:
        return {"ok": False, "reason": "There is no lord to act."}
    from post_api import _too_dark
    if _too_dark(pid):
        return {"ok": False, "reason": "It is too dark to write."}
    try:
        from db import blackmail, post_engine
        spec = {"deed_id": body.deed_id, "demand": body.demand, "amount": body.amount,
                "silence_deed_id": body.silence_deed_id, "title_id": body.title_id,
                "motion_key": body.motion_key, "vote_side": body.vote_side, "plot_id": body.plot_id}
        ok, why = blackmail.validate_letter_demand(conn, pid, body.recipient_cid, spec)
        if not ok:
            return {"ok": False, "reason": why}
        now_min = post_engine._now_abs(conn)
        res = blackmail.open_demand_from_spec(conn, pid, body.recipient_cid, spec, via="letter",
                                              now_min=now_min, status="in_flight")
        if not res.get("ok"):
            return {"ok": False, "reason": res.get("reason") or "That cannot be done now."}
        rec = res["demand"]
        lid = blackmail.send_demand_letter(conn, rec, now_min)
        if not lid:
            blackmail._store(conn, rec, status="lapsed")
            return {"ok": False, "reason": "The letter would not seal."}
        return {"ok": True, "bm_id": rec["id"], "letter_id": lid,
                "narration": "You seal the letter and leave it for the post."}
    except Exception as exc:
        print(f"[blackmail] letter demand failed: {exc}")
        return {"ok": False, "reason": "That cannot be done now."}


@router.post("/api/letter/{letter_id}/blackmail_answer")
def api_letter_blackmail_answer(letter_id: str, body: LetterAnswerBody):
    """Comply / refuse a demand that reached the lord by letter (the reply rides back; nothing lands
    before the courier). -> blackmail.settle_response's {ok, status, reply_letter_id, narration}."""
    conn = _c()
    pid = _player(conn)
    if not pid:
        return {"ok": False, "reason": "There is no lord to act."}
    from post_api import _too_dark
    if _too_dark(pid):
        return {"ok": False, "reason": "It is too dark to write."}
    try:
        from db import blackmail, post_engine
        lt = post_engine.load_letter(conn, letter_id)
        bm_id = (lt or {}).get("blackmail_demand") or ""
        rec = blackmail.get_demand(conn, bm_id) if bm_id else None
        if not rec or rec.get("to_cid") != pid:
            return {"ok": False, "reason": "There is nothing to answer."}
        return blackmail.settle_response(conn, bm_id, (body.choice or "").strip().lower(),
                                         post_engine._now_abs(conn))
    except Exception as exc:
        print(f"[blackmail] letter answer failed: {exc}")
        return {"ok": False, "reason": "That cannot be done now."}


class CallFavourBody(BaseModel):
    debtor_cid: str = ""        # the soul who owes the lord a favour (blackmail_state favours)
    plot_id: str = ""           # ... to call in for: a supporter of this plot of the lord's
    title_id: str = ""          # ... or: a council vote on this motion
    motion_key: str = ""
    vote_side: str = "for"      # for | against
    favour_kind: str = ""       # refuse_muster | sit_out_alliance | open_gate
    war_id: str = ""
    fort_id: str = ""
    ally_tid: str = ""


@router.post("/api/intrigue/call_favour")
def api_intrigue_call_favour(body: CallFavourBody):
    """Call in a favour a soul owes the lord (ruling c7.2 A): bind his council vote on a motion, make
    him a supporter of the lord's plot, or call in a war favour. No second toll; the favour is spent."""
    conn = _c()
    pid = _player(conn)
    if not pid:
        return {"ok": False, "reason": "There is no lord to act."}
    try:
        from db import blackmail, post_engine
        return blackmail.redeem_favour(conn, pid, body.debtor_cid, now_min=post_engine._now_abs(conn),
                                       title_id=body.title_id, motion_key=body.motion_key,
                                       vote_side=body.vote_side, plot_id=body.plot_id,
                                       favour_kind=body.favour_kind, war_id=body.war_id,
                                       fort_id=body.fort_id, ally_tid=body.ally_tid)
    except Exception as exc:
        print(f"[blackmail] call favour failed: {exc}")
        return {"ok": False, "reason": "That cannot be done now."}
