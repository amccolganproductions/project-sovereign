"""
statecraft_api.py — the realm statecraft endpoints (plans/realm-statecraft.md,
Chips section 3 and 1.6 Server).

GET  /api/statecraft/pending  — the lord's pending answers (diplomacy.pending_for)
POST /api/statecraft/act      — ONE dispatcher; later phases extend ACTIONS
GET  /api/letters/book        — threads, pending answers, on the road

The act response is military_act's envelope: {ok, reason?, lines}. Names are
only as the lord knows them (name_knowledge); no figures about rulers.
"""
from typing import List, Optional

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()
_conn = None   # fallback only: the live handle is war_api's


def configure(conn):
    global _conn
    _conn = conn


def _live():
    import war_api
    return war_api._conn or _conn


def _fail(reason):
    return {"ok": False, "reason": reason, "error": reason, "lines": []}


def _regency_refusal(conn, pid=None):
    """If the player is under regency, return the plain refusal reason; else None."""
    from db import diplomacy, regency
    pid = pid or diplomacy.player_id(conn)
    if not pid or not regency.under_regency(conn, pid):
        return None
    info = regency.regent_of(conn, pid) or {}
    if info.get("reason") == "captive":
        return "The regent holds the seal while you are held."
    return "The regent holds the seal until you come of age."


# ------------------------------------------------------------------- actions

class ActBody(BaseModel):
    action: str
    inst_id: Optional[str] = None
    choice: Optional[str] = None
    # The lord's own line beneath his seal, riding with an answer (user,
    # 2026-10-19: "attach a note ... like a chip in the parley window").
    note: Optional[str] = None
    war_id: Optional[str] = None
    basket: Optional[List[str]] = None
    # host_order (1.4): the order's kind, its fort (advance) and stance
    kind: Optional[str] = None
    target_loc: Optional[str] = None
    stance: Optional[str] = None
    approach: Optional[str] = None      # P11b: "town" | "outer_gate" (a joined castle above a walled town)
    # the council's matters (2.2): start_mission / recall_mission
    officer_cid: Optional[str] = None
    target_tid: Optional[str] = None
    mission_id: Optional[str] = None
    # resident envoys (2.2): post_envoy / recall_envoy
    envoy_cid: Optional[str] = None
    envoy_id: Optional[str] = None
    # hire and fire the council (2.5): appoint_candidates / appoint / dismiss
    seat: Optional[str] = None
    cid: Optional[str] = None
    # arranged marriages (3.1): propose_match / match_candidates (target_tid
    # names the house; the lord's kin are named by cid)
    ours_cid: Optional[str] = None
    theirs_cid: Optional[str] = None
    matrilineal: Optional[bool] = None
    alliance: Optional[bool] = None
    via: Optional[str] = None
    # the dowry named in a match offer (scarcity P4, v2.10 #4): pence, or None for
    # none named (the composer shows pairs[].dowry.suggested_d)
    dowry_d: Optional[int] = None
    # alliances and calls to arms (wave 3, 3.2): offer_alliance /
    # call_to_arms / break_alliance
    ally_tid: Optional[str] = None
    side: Optional[str] = None
    # envoy tasks (C6 W2): set_envoy_task / continue_envoy_task - `task` is one
    # of the six keys; `task_target` the courtier (befriend_courtier) or captive
    # (ransom_captive); ours_cid / theirs_cid the pair for sound_out_match;
    # `gift_d` pence and `gift_from` "title" (the realm chest) | "purse" (his
    # privy purse) for carry_gifts - the player chooses each time
    task: Optional[str] = None
    task_target: Optional[str] = None
    gift_d: Optional[int] = None
    gift_from: Optional[str] = None
    continue_task: Optional[bool] = None
    kin_cid: Optional[str] = None
    # the spymaster's staff (C6a; db/spy_staff.py): `cid` names the soul for
    # appoint_spy / place_spy_agent (or the rostered agent's id in `agent_id`),
    # `target_tid` the court, `task` one of spy_staff.TASKS, `task_target` the
    # soul a task is aimed at (`task_sub` its sub-choice), `informer_id` the
    # informer to dismiss. `mode` / `task` / `task_target` also ride
    # ask_kin_abroad (db/kin_abroad.py).
    agent_id: Optional[str] = None
    informer_id: Optional[str] = None
    task_sub: Optional[str] = None
    mode: Optional[str] = None


def _own_captive_demand(conn, inst_id):
    """True when a captive ADULT lord answers his own ransom/price demand."""
    if not inst_id: return False
    from db import diplomacy, regency
    pid = diplomacy.player_id(conn)
    if not pid or (regency.regent_of(conn, pid) or {}).get("reason") != "captive":
        return False
    inst = (diplomacy.load_state(conn).get("instruments") or {}).get(inst_id) or {}
    return inst.get("kind") in ("ransom_demand", "price_demand") and (inst.get("payload") or {}).get("cid") == pid


def _act_answer(conn, body):
    refusal = _regency_refusal(conn)
    if refusal and not _own_captive_demand(conn, body.inst_id):
        return _fail(refusal)
    from db import diplomacy
    if not body.inst_id or not body.choice:
        return _fail("an answer names the instrument and the choice")
    return diplomacy.answer(conn, body.inst_id, body.choice,
                            note=(body.note or ""))


def _act_peace_terms(conn, body):
    """The composer's read: terms with prices, the demand (sentence + number),
    the courier's ETA. Rides POST like every act."""
    from db import peace_terms
    if not body.war_id:
        return _fail("name the war")
    return peace_terms.compose(conn, body.war_id)


def _act_offer_peace(conn, body):
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import peace_terms
    if not body.war_id:
        return _fail("name the war")
    return peace_terms.offer(conn, body.war_id, list(body.basket or []))


def _act_host_order(conn, body):
    """Orders to the lord's host (1.4). Presence is read HERE (host_orders:
    rider_fog.viewer_county, journey-aware): at the host's side the word is
    law today; elsewhere the order rides by courier and takes effect on the
    rider's arrival day. The ledger only ever reads that written date."""
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import host_orders
    if not body.war_id or not body.kind:
        return _fail("name the war and the order")
    return host_orders.issue(conn, body.war_id, body.kind,
                             target_loc=body.target_loc or None,
                             stance=body.stance or None,
                             approach=body.approach or None)


def _act_take_command(conn, body):
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import host_orders
    if not body.war_id:
        return _fail("name the war")
    return host_orders.take_command(conn, body.war_id)


def _lord_and_seal(conn):
    from db import war_engine as we
    pid, top, _k = we._player_war_title(conn)
    return pid, top


def _act_start_mission(conn, body):
    """Set a councillor on a matter (2.2). The officer defaults to the seat
    the kind belongs to."""
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import officer_missions as om, diplomacy, matter_post as mp
    pid, top = _lord_and_seal(conn)
    if not pid:
        return _fail("no player soul")
    if not body.kind or not body.target_tid:
        return _fail("name the matter and its target")
    if body.kind not in om.MISSION_KINDS:
        return _fail("there is no such matter to set a man to")
    officer = body.officer_cid or om.officer_of(conn, pid, body.kind)
    if officer and officer != pid and (g := mp.order_gate_env(conn, pid, "council_mission", {"mkey": f"{body.kind}:{body.target_tid}", "officer_cid": officer, "kind": body.kind, "target_tid": body.target_tid})) is not None:
        return g
    r = om.start_mission(conn, pid, top, body.kind, officer, body.target_tid,
                         diplomacy._today(conn))
    line = r.get("line") or ""
    return {"ok": bool(r.get("ok")), "reason": r.get("reason", ""),
            "lines": [line] if line else [], "mission_id": r.get("id")}


def _act_recall_mission(conn, body):
    """Recall by post (2.2): instant only while he is in the lord's county;
    a second recall is refused."""
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import officer_missions as om, diplomacy, matter_post as mp
    pid, _top = _lord_and_seal(conn)
    if not pid:
        return _fail("no player soul")
    if not body.mission_id:
        return _fail("name the matter")
    m = next((x for x in om._missions(om._fe()._load_state(conn)) if x.get("id") == body.mission_id and x.get("owner_pid") == pid and x.get("state") == "running"), None)
    if m and m.get("officer_cid") and not mp._away_fn(conn, None, pid)(m["officer_cid"]) and (g := mp.order_gate_env(conn, pid, "council_mission", {"mkey": f"recall:{body.mission_id}", "officer_cid": m["officer_cid"], "mission_id": body.mission_id})) is not None:
        return g
    r = om.cancel_mission(conn, pid, body.mission_id, diplomacy._today(conn))
    return {"ok": bool(r.get("ok")), "reason": r.get("reason", ""),
            "lines": list(r.get("lines") or []),
            "instant": r.get("instant"), "arrive_day": r.get("arrive_day")}


def _act_post_envoy(conn, body):
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    if not body.envoy_cid or not body.target_tid:
        return _fail("name the envoy and the court")
    return diplomacy.post_envoy(conn, pid, body.envoy_cid, body.target_tid)


def _act_recall_envoy(conn, body):
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    if not body.envoy_id:
        return _fail("name the envoy")
    return diplomacy.recall_envoy(conn, pid, body.envoy_id)


def _envoy_arg(body):
    arg = {}
    if body.gift_d is not None:
        arg["gift_d"] = int(body.gift_d)
    if body.gift_from in ("title", "purse"):
        arg["gift_from"] = body.gift_from
    if body.ours_cid:
        arg["ours"] = body.ours_cid
    if body.theirs_cid:
        arg["theirs"] = body.theirs_cid
    return arg


def _act_set_envoy_task(conn, body):
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    if not body.envoy_id or not body.task:
        return _fail("name the envoy and the task")
    return diplomacy.set_envoy_task(conn, pid, body.envoy_id, body.task,
                                    target_cid=body.task_target or "",
                                    arg=_envoy_arg(body))


def _act_continue_envoy_task(conn, body):
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    if not body.envoy_id or body.continue_task is None:
        return _fail("name the envoy and your answer")
    return diplomacy.continue_envoy_task(
        conn, pid, body.envoy_id, bool(body.continue_task),
        next_task=body.task or "improve_relations",
        target_cid=body.task_target or "", arg=_envoy_arg(body))


def _act_envoy_tasks_menu(conn, body):
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    return {"ok": True, "lines": [], **diplomacy.envoy_tasks_menu(conn, pid)}


def _act_accept_envoy_suggestion(conn, body):
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    return diplomacy.accept_envoy_suggestion(conn, pid)


def _act_decline_envoy_suggestion(conn, body):
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    return diplomacy.decline_envoy_suggestion(conn, pid)


def _spy_gate(conn):
    """(pid, refusal-dict | None) for a spy-staff write act."""
    refusal = _regency_refusal(conn)
    if refusal:
        return None, _fail(refusal)
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    if not pid:
        return None, _fail("no player soul")
    return pid, None


def _act_spy_staff_view(conn, body):
    """A read (open under a regency): the book's spies page."""
    from db import diplomacy, spy_staff
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    return {"ok": True, "lines": [], **spy_staff.book_view(conn, pid)}


def _act_appoint_spy(conn, body):
    pid, bad = _spy_gate(conn)
    if bad:
        return bad
    from db import spy_staff
    if not body.cid:
        return _fail("name the soul")
    return spy_staff.appoint_to_roster(conn, pid, body.cid)


def _act_place_spy_agent(conn, body):
    pid, bad = _spy_gate(conn)
    if bad:
        return bad
    from db import spy_staff
    key = body.agent_id or body.cid
    if not key or not body.target_tid:
        return _fail("name the agent and the court")
    return spy_staff.place_agent(conn, pid, key, body.target_tid, body.task or "watch",
                                 task_target_cid=body.task_target or "",
                                 task_sub=body.task_sub or "")


def _act_order_spy_agent(conn, body):
    pid, bad = _spy_gate(conn)
    if bad:
        return bad
    from db import spy_staff
    if not body.agent_id or not body.task:
        return _fail("name the agent and the task")
    return spy_staff.order_agent(conn, pid, body.agent_id, body.task,
                                 task_target_cid=body.task_target or "",
                                 task_sub=body.task_sub or "")


def _act_stand_down_spy(conn, body):
    pid, bad = _spy_gate(conn)
    if bad:
        return bad
    from db import spy_staff
    if not body.agent_id:
        return _fail("name the agent")
    return spy_staff.stand_down_agent(conn, pid, body.agent_id)


def _act_recruit_informer(conn, body):
    pid, bad = _spy_gate(conn)
    if bad:
        return bad
    from db import spy_staff
    if not body.target_tid:
        return _fail("name the court")
    return spy_staff.recruit_informer(conn, pid, body.target_tid)


def _act_dismiss_informer(conn, body):
    pid, bad = _spy_gate(conn)
    if bad:
        return bad
    from db import spy_staff
    if not body.informer_id:
        return _fail("name the informer")
    return spy_staff.dismiss_informer(conn, pid, body.informer_id)


def _act_ask_kin_abroad(conn, body):
    """Forwarder to db/kin_abroad.ask_kin_abroad(conn, by_cid, kin_cid, mode, *,
    task, target_cid, arg) - guarded: that module is another builder's."""
    pid, bad = _spy_gate(conn)
    if bad:
        return bad
    try:
        from db import kin_abroad
    except Exception:
        return _fail("no word can reach them yet")
    fn = getattr(kin_abroad, "ask_kin_abroad", None)
    if fn is None:
        return _fail("no word can reach them yet")
    if not body.kin_cid or not body.mode:
        return _fail("name your kinsman and what you ask")
    return fn(conn, pid, body.kin_cid, body.mode, task=body.task or "",
              target_cid=body.task_target or "", arg=_envoy_arg(body))


def _act_kin_abroad_list(conn, body):
    """Read: his kin in other houses and theirs in his court (db/kin_abroad.kin_abroad_list)."""
    from db import diplomacy, kin_abroad
    pid = diplomacy.player_id(conn)         # a read: no regency refusal
    if not pid:
        return _fail("no player soul")
    return {"ok": True, **(kin_abroad.kin_abroad_list(conn, pid) or {})}


def _act_continue_kin_task(conn, body):
    """Answer a kinsman's 'shall I press on?' (db/kin_abroad.continue_kin_task)."""
    pid, bad = _spy_gate(conn)
    if bad:
        return bad
    if not body.kin_cid or body.continue_task is None:
        return _fail("name your kinsman and your answer")
    from db import kin_abroad
    return kin_abroad.continue_kin_task(conn, pid, body.kin_cid, bool(body.continue_task),
                                        next_task=body.task or "improve_relations",
                                        target_cid=body.task_target or "", arg=_envoy_arg(body))


def _act_appoint_candidates(conn, body):
    """The Appoint list for a seat (2.5): a read that rides POST like
    peace_terms. Skills only as the dossier shows them."""
    from db import council_engine, diplomacy
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    if not body.seat:
        return _fail("name the seat")
    r = council_engine.appoint_candidates(conn, pid, body.seat)
    r["ok"] = True
    return r


def _act_appoint(conn, body):
    """Seat a soul on the lord's council (2.5); one who sits elsewhere swaps."""
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import council_engine, diplomacy, matter_post as mp
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    if not body.seat or not body.cid:
        return _fail("name the seat and the soul")
    seat = str(body.seat or "").lower()
    if seat not in council_engine.SEATS:
        return _fail("there is no such seat")
    if seat == "captain":
        in_pool, _swap, why_not = council_engine.candidate_ok(conn, pid, seat, body.cid)
        if not in_pool:
            return _fail("that soul may not sit on your council")
        if why_not:
            return _fail(why_not)
    else:
        from db import finance_engine as fe, officer_missions as om
        day = council_engine._today_ord(conn)
        state = fe._load_state(conn)
        old = om.seat_holder(conn, pid, seat)
        if old == body.cid:
            return _fail("that soul sits there already")
        in_pool, _swap, why_not = council_engine.candidate_ok(conn, pid, seat, body.cid, day=day, state=state)
        if not in_pool:
            return _fail("that soul may not sit on your council")
        if why_not:
            return _fail(why_not)
        if old and council_engine.abroad_why(state, old, day):
            return _fail(f"your {seat} is away about your matter; the seat waits until its holder is home")
    if body.cid != pid and (g := mp.order_gate_env(conn, pid, "council_seat", {"seat": body.seat, "cid": body.cid})) is not None:
        return g
    return council_engine.appoint(conn, pid, body.seat, body.cid)


def _act_dismiss(conn, body):
    """Put a councillor out of his seat (2.5): the one door the council's
    motion also uses. The seat stands empty for the grace."""
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import council_engine, diplomacy, matter_post as mp, officer_missions as om
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    if not body.seat:
        return _fail("name the seat")
    if (hcid := (om.seat_holder(conn, pid, body.seat) or "")) and hcid != pid and (g := mp.order_gate_env(conn, pid, "council_seat", {"seat": body.seat, "cid": hcid, "dismiss": "1"})) is not None:
        return g
    r = council_engine.dismiss_officer(conn, pid, body.seat)
    if not r.get("ok") and r.get("reason") == "no_officer":
        r["reason"] = "no one sits there"
    return r


def _match_receiver(conn, body):
    """The ruler of the house a match is addressed to (target_tid), or None."""
    from db import war_engine as we
    if not body.target_tid:
        return None
    return we.WarContext(conn, 0).ruler_of(body.target_tid)


def _my_envoy(conn, pid, to_ruler):
    """The lord's own envoy sitting at the court of `to_ruler`, as the match
    form's via choice: {cid, name, at_court} or None."""
    from db import alliances, diplomacy
    top = alliances.top_of(conn, to_ruler) if to_ruler else ""
    today = diplomacy._today(conn)
    for e in diplomacy.envoys_of(conn, pid):
        if e.get("state") != "posted":
            continue
        if e.get("to_cid") == to_ruler or (top and e.get("to_top") == top):
            return {"cid": e.get("cid") or "",
                    "name": diplomacy.label_of(conn, pid, e.get("cid")),
                    "at_court": today >= int(e.get("arrive_day") or 0)}
    return None


def _act_match_candidates(conn, body):
    """The match composer's read (3.1): our unwed close kin with ages; for a
    chosen house (target_tid) its unwed close kin, each pair's verdict or
    reason and the odds in words, and the courier's ETA. Wave 3 (3.4) adds
    the lord's envoy at that court (the form's 'by our envoy') and the
    house's name."""
    from db import alliances, diplomacy, matches
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    to = _match_receiver(conn, body) if body.target_tid else None
    if body.target_tid and not to:
        return _fail("no one holds that title")
    if to and to == pid:
        return _fail("a match is made with another house")
    r = matches.candidates(conn, pid, to)
    if to:
        r["envoy"] = _my_envoy(conn, pid, to)
        r["ruler"] = {"cid": to, "name": diplomacy.label_of(conn, pid, to)}
        r["house"] = alliances.title_name(conn, body.target_tid)
    return r


def _act_match_odds(conn, body):
    """The odds as WORDS for one chosen pair with the form's boxes as they
    stand (matrilineal, an alliance asked, the way it is carried) - the
    candidates read prices a plain letter only."""
    from db import diplomacy, matches
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    to = _match_receiver(conn, body)
    if not to or not body.ours_cid or not body.theirs_cid:
        return _fail("name the house and the two to be promised")
    via = body.via if body.via in matches.VIAS else "letter"
    r = matches.odds(conn, pid, to, body.ours_cid, body.theirs_cid,
                     matrilineal=bool(body.matrilineal),
                     alliance=bool(body.alliance), via=via, dowry_d=body.dowry_d)
    r = dict(r)
    r["pair_ok"] = bool(r.get("ok"))
    r["ok"] = True
    r.setdefault("lines", [])
    return r


def _match_verdict_lines(conn, pid, r, ours, theirs, allied):
    """FIXED NARRATION for a proposal that arrived at once (by our envoy, or
    face to face): what the house answered, never a soul's own words. The
    covering line, when the shared prompt lands, rides the reply letter."""
    from db import diplomacy
    v = r.get("verdict") or ""
    a = "your own hand" if ours == pid else diplomacy.label_of(conn, pid, ours)
    b = diplomacy.label_of(conn, pid, theirs)
    if v == "accepted" and r.get("sealed") is False:
        # a contract (deed reactions P3): accepted, but it binds only when
        # every answer is in - one told of it still has theirs to give
        line = (f"The match of {a} and {b} is accepted; it binds once every "
                f"answer is in.")
        if allied:
            line += " The two houses are to stand as allies."
        return [line]
    if v == "accepted":
        line = f"The match is accepted: {a} and {b} are promised."
        if allied:
            line += " The two houses are to stand as allies."
        return [line]
    if v == "refused":
        return ["The match is refused."]
    if v == "void":
        return ["The match cannot stand as things are now."]
    if v == "" and r.get("contract_state") == "open":
        # the house is deciding (deed reactions P2/P3, the mind lane): the
        # verdict is not struck on the spot - its reply will come by post
        return [f"The match of {a} and {b} is before the house; its answer "
                f"is awaited."]
    return []


def _act_propose_match(conn, body):
    """Seal a proposal of marriage (3.1): ours_cid is any of his unwed close
    kin (himself included), theirs_cid one of theirs; by letter, by his envoy
    or face to face (via)."""
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import diplomacy, matches
    pid = diplomacy.player_id(conn)
    if not pid:
        return _fail("no player soul")
    to = _match_receiver(conn, body)
    if not to:
        return _fail("name the house to ask")
    if not body.ours_cid or not body.theirs_cid:
        return _fail("name the two to be promised")
    r = matches.offer(
        conn, pid, to,
        {"ours": body.ours_cid, "theirs": body.theirs_cid,
         "matrilineal": bool(body.matrilineal), "alliance": bool(body.alliance),
         "dowry_d": body.dowry_d},
        diplomacy._today(conn), via=body.via or "letter")
    r.setdefault("lines", [])
    if r.get("ok") and r.get("verdict") is not None and not r["lines"]:
        r["lines"] = _match_verdict_lines(conn, pid, r, body.ours_cid,
                                          body.theirs_cid, bool(r.get("allied")))
    return r


def _act_alliance_terms(conn, body):
    """The alliance form's read: may it be offered (the reason if not), the
    bond it rests on, the odds in WORDS at the tier knowledge allows, and the
    courier's ETA."""
    from db import alliances, diplomacy, officer_missions as om
    from db import realm_knowledge as rk, war_engine as we
    pid, top, _k = we._player_war_title(conn)
    if not pid or not top:
        return {"ok": True, "why": "you hold no banner of your own", "lines": []}
    if not body.ally_tid:
        return _fail("name the house")
    ta, tb = alliances.realm_key(conn, top), alliances.realm_key(conn, body.ally_tid)
    rec = alliances.ruler_of(conn, tb)
    out = {"ok": True, "lines": [], "ta": ta, "tb": tb,
           "house": alliances.title_name(conn, tb),
           "why": alliances.offer_why(conn, ta, tb), "bond": None,
           "odds": None, "eta_line": "",
           "envoy": _my_envoy(conn, pid, rec) if rec else None}
    bond = alliances.bond_between(conn, ta, tb)
    if bond:
        from db import contact_engine
        kind = bond["kind"]
        if kind == "betrothed" and contact_engine.romance_barred(conn, bond["a"], bond["b"]):
            kind = "promised"          # the minor fence's word for a child's promise
        out["bond"] = {"a": "you" if bond["a"] == pid else diplomacy.label_of(conn, pid, bond["a"]),
                       "b": diplomacy.label_of(conn, pid, bond["b"]),
                       "kind": kind}
    if rec and not out["why"]:
        day = diplomacy._today(conn)
        via = body.via if body.via in ("letter", "envoy", "present") else "letter"
        if rk.figures_tier(conn, pid, rec, day) == rk.UNKNOWN:
            out["odds"] = "you cannot judge their mind"
        else:
            p = alliances.alliance_p(conn, pid, rec, ta, tb, day, via)
            out["odds"] = om.odds_word(max(0.0, min(1.0, p)))
        eta = diplomacy.courier_days(conn, diplomacy.where_is(conn, pid),
                                     diplomacy.where_is(conn, rec))
        out["eta_line"] = (f"A rider needs about {eta} day{'s' if eta != 1 else ''} "
                           f"to reach them." if eta else "")
    return out


def _act_offer_alliance(conn, body):
    """Offer an alliance to the realm of `ally_tid` (3.2): needs a live bond
    between the houses; rides the courier as an instrument - or is put into
    their hands at once by our envoy at their court, or face to face (3.4:
    via 'envoy' / 'present'), the verdict read out as narration."""
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import alliances, diplomacy
    if not body.ally_tid:
        return _fail("name the house")
    via = body.via if body.via in ("letter", "envoy", "present") else "letter"
    if via == "envoy":
        rec = alliances.ruler_of(conn, alliances.realm_key(conn, body.ally_tid))
        env = _my_envoy(conn, diplomacy.player_id(conn), rec) if rec else None
        if not env or not env.get("at_court"):
            return _fail("you have no envoy at their court")
    r = alliances.offer(conn, body.ally_tid, via=via,
                        immediate=via in ("envoy", "present"))
    if r.get("ok") and via in ("envoy", "present") and r.get("inst_id"):
        inst = diplomacy.load_state(conn)["instruments"].get(r["inst_id"]) or {}
        v = inst.get("answer") or ""
        r["verdict"] = v
        house = alliances.title_name(conn, alliances.realm_key(conn, body.ally_tid))
        if v == "accepted":
            r["lines"] = [f"The pact is accepted: your house and {house} stand allied."]
        elif v == "refused":
            r["lines"] = ["The offer of alliance is refused."]
        elif v == "void":
            r["lines"] = ["The offer of alliance cannot stand as things are now."]
    return r


def _act_call_options(conn, body):
    """The call form's read (3.4): every live war the lord LEADS and every
    ally of his, with the reason a call cannot go ('' = it may), and the calls
    already out (riding, or awaiting an answer)."""
    from db import alliances, diplomacy, war_engine as we
    pid, top, _k = we._player_war_title(conn)
    out = {"ok": True, "lines": [], "wars": [], "allies": [], "out": []}
    if not pid or not top:
        return out
    my_key = alliances.realm_key(conn, top)
    ctx = we.WarContext(conn, diplomacy._today(conn))
    st = alliances.load_state(conn)
    wars = []
    for w in we.active_wars(conn):
        side = we._player_belligerent(conn, w)
        if not side:
            continue
        foe = w["defender_title"] if side == "attacker" else w["attacker_title"]
        wars.append((w, side))
        out["wars"].append({
            "war_id": w["id"], "side": side,
            "line": (f"Your war upon {alliances.title_name(conn, foe)}"
                     if side == "attacker" else
                     f"Your defence against {alliances.title_name(conn, foe)}")})
    for a in alliances.allies_of(conn, my_key):
        why = {w["id"]: alliances.call_why(conn, w, side, a, ctx, st)
               for w, side in wars}
        out["allies"].append({"tid": a, "name": alliances.title_name(conn, a),
                              "why": why})
    for c in sorted(st.get("calls", {}).values(), key=lambda c: (c.get("day", 0), c["id"])):
        if c.get("state") in ("riding", "asked") and c.get("caller_top") == my_key:
            out["out"].append({"war_id": c.get("war_id"), "ally_tid": c.get("ally_top"),
                               "name": alliances.title_name(conn, c.get("ally_top")),
                               "state": c.get("state")})
    return out


def _act_kin_match(conn, body):
    """The dossier's read (3.4): may a match be sought for this soul (the
    lord's own unwed close kin, past the cradle, none abroad for them), and
    the promise he or she stands under, in the minor fence's words. A READ:
    under regency the promise still shows; only the seeking is closed."""
    from db import ages, contact_engine, diplomacy, kin, matches
    from db import religion_mechanics as rm
    pid = diplomacy.player_id(conn)
    cid = body.cid
    out = {"ok": True, "lines": [], "seek": False, "seek_why": "", "promise": None}
    if not pid or not cid:
        return out
    try:
        other = rm.betrothed_of(conn, cid)
    except Exception:
        other = None             # BETROTHED_TO is lazy on a never-booted world
    if other:
        public = (cid in kin.close_kin(conn, pid) or other in kin.close_kin(conn, pid)
                  or _of_a_ruling_house(conn, cid) or _of_a_ruling_house(conn, other))
        if public:
            word = ("Promised by the houses to"
                    if contact_engine.romance_barred(conn, cid, other) else "Betrothed to")
            out["promise"] = {"cid": other, "word": word,
                              "name": ("you" if other == pid
                                       else diplomacy.label_of(conn, pid, other))}
    if cid not in kin.close_kin(conn, pid) or other:
        return out
    if rm.spouses_of(conn, cid):
        return out
    c = rm._char(conn, cid) or {}
    if not c or c.get("dead"):
        return out
    import datetime
    age = rm._age(c, datetime.date.fromordinal(diplomacy._today(conn))) if c.get("dob") else None
    if age is None or age < ages.INFANT_AGE:
        return out
    if cid in matches.souls_in_flight(conn):
        out["seek_why"] = "a proposal for them is already abroad"
        return out
    refusal = _regency_refusal(conn)
    if refusal:
        out["seek_why"] = refusal
        return out
    out["seek"] = True
    return out


def _of_a_ruling_house(conn, cid):
    """Is this soul close kin of anyone who holds a title (a ruling house's
    matches are heraldry)? One read."""
    from db import diplomacy, kin
    ids = sorted(kin.close_kin(conn, cid))
    if not ids:
        return False
    return bool(diplomacy._rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id IN $ids "
              "RETURN c.id ORDER BY c.id LIMIT 1", {"ids": ids}))


def _act_call_to_arms(conn, body):
    """Call an ally into one of the lord's wars (3.2, F9: gated at sending,
    arrival and answer)."""
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import alliances
    if not body.war_id or not body.ally_tid:
        return _fail("name the war and the ally")
    return alliances.call_ally(conn, body.war_id, body.ally_tid,
                               side=body.side or None)


def _act_break_alliance(conn, body):
    """Break a pact (a deed: the other house -30, no spread)."""
    refusal = _regency_refusal(conn)
    if refusal:
        return _fail(refusal)
    from db import alliances, diplomacy, war_engine as we
    pid, top, _k = we._player_war_title(conn)
    if not pid or not top:
        return _fail("you hold no banner")
    if not body.ally_tid:
        return _fail("name the house")
    return alliances.break_alliance(
        conn, alliances.realm_key(conn, top),
        alliances.realm_key(conn, body.ally_tid), diplomacy._today(conn),
        by_tid=alliances.realm_key(conn, top))


def _act_warning_terms(conn, body):
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    if not pid or not body.target_tid:
        return _fail("no player soul" if not pid else "name the realm to warn")
    try:
        from db import war_warning
    except ImportError:
        return _fail("warnings cannot be sent yet")
    return war_warning.warning_terms(conn, pid, body.target_tid, diplomacy._today(conn))


def _act_send_warning(conn, body):
    if (refusal := _regency_refusal(conn)):
        return _fail(refusal)
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    if not pid or not body.target_tid:
        return _fail("no player soul" if not pid else "name the realm to warn")
    try:
        from db import war_warning
    except ImportError:
        return _fail("warnings cannot be sent yet")
    r = dict(war_warning.send_warning(conn, pid, body.target_tid, body.via or "letter",
                                      diplomacy._today(conn), note=(body.note or "")))
    if r.get("msg") and not r.get("lines"): r["lines"] = [r["msg"]]
    if not r.get("ok") and not r.get("reason"): r["reason"] = r.get("msg") or "the warning could not be sent"
    return r


def _act_demand_kings_peace(conn, body):
    if (refusal := _regency_refusal(conn)):
        return _fail(refusal)
    from db import diplomacy, war_engine as we
    pid = diplomacy.player_id(conn)
    if not pid or not body.war_id:
        return _fail("no player soul" if not pid else "name the war")
    fn = getattr(we, "demand_kings_peace", None)
    if fn is None:
        return _fail("the King's Peace cannot be commanded yet")
    r = dict(fn(conn, pid, body.war_id, body.via or "letter", diplomacy._today(conn), note=(body.note or "")))
    if r.get("msg") and not r.get("lines"): r["lines"] = [r["msg"]]
    if not r.get("ok") and not r.get("reason"): r["reason"] = r.get("msg") or "the command could not be sent"
    return r


# Later phases add entries: proposals.
ACTIONS = {"answer": _act_answer, "peace_terms": _act_peace_terms,
           "offer_peace": _act_offer_peace, "host_order": _act_host_order,
           "take_command": _act_take_command,
           "start_mission": _act_start_mission,
           "recall_mission": _act_recall_mission,
           "post_envoy": _act_post_envoy,
           "recall_envoy": _act_recall_envoy,
           "set_envoy_task": _act_set_envoy_task,
           "continue_envoy_task": _act_continue_envoy_task,
           "envoy_tasks_menu": _act_envoy_tasks_menu,
           "accept_envoy_suggestion": _act_accept_envoy_suggestion,
           "decline_envoy_suggestion": _act_decline_envoy_suggestion,
           "spy_staff_view": _act_spy_staff_view,
           "appoint_spy": _act_appoint_spy,
           "place_spy_agent": _act_place_spy_agent,
           "order_spy_agent": _act_order_spy_agent,
           "stand_down_spy": _act_stand_down_spy,
           "recruit_informer": _act_recruit_informer,
           "dismiss_informer": _act_dismiss_informer,
           "ask_kin_abroad": _act_ask_kin_abroad,
           "kin_abroad_list": _act_kin_abroad_list,
           "continue_kin_task": _act_continue_kin_task,
           "appoint_candidates": _act_appoint_candidates,
           "appoint": _act_appoint,
           "dismiss": _act_dismiss,
           "propose_match": _act_propose_match,
           "match_candidates": _act_match_candidates,
           "match_odds": _act_match_odds,
           "alliance_terms": _act_alliance_terms,
           "call_options": _act_call_options,
           "kin_match": _act_kin_match,
           "offer_alliance": _act_offer_alliance,
           "call_to_arms": _act_call_to_arms,
           "break_alliance": _act_break_alliance,
           "warning_terms": _act_warning_terms,
           "send_warning": _act_send_warning,
           "demand_kings_peace": _act_demand_kings_peace}


def do_act(conn, body):
    fn = ACTIONS.get(body.action)
    if fn is None:
        return _fail("no such act")
    # No regency gate here: each act that CHANGES the realm refuses inside its
    # own handler; the reads (candidates, odds, options, draft terms) stay open
    # so a child lord can still look at his windows.
    r = fn(conn, body)
    if r.get("ok"):
        # an answer closes an instrument, an offer opens one: the docket's
        # pulse count must not be stale after the lord's own act
        try:
            from db import matters
            matters.bump_epoch()
        except Exception as exc:
            print(f"[matters] epoch bump skipped: {exc}")
    r.setdefault("lines", [])
    if not r.get("ok") and "error" not in r:
        r["error"] = r.get("reason", "")
    return r


@router.post("/api/statecraft/act")
def statecraft_act(body: ActBody):
    conn = _live()
    if conn is None:
        return _fail("no world")
    try:
        return do_act(conn, body)
    except Exception as exc:
        print(f"[statecraft] act {body.action} error: {exc}")
        return _fail("the clerks dropped the ledger")


# ---------------------------------------------------------------------- sinks
# Feasts, weddings and endowments (scarcity P4; db/feasts.py, religion_mechanics.endow).
# The lord sees every cost BEFORE he commits: the options routes quote all four tiers
# (coin, bought luxuries, food from the seat store, what the chest and the store
# can meet, the rank's expected tier, the diminishing multiplier) and the hold routes
# refuse what cannot be met, naming the highest tier that can. Narration only.

class FeastBody(BaseModel):
    tier: str                              # modest | customary | grand | lavish
    occasion: Optional[str] = "feast"      # feast | holy_day | victory | knighting | guest
    guest_cid: Optional[str] = None        # the honoured guest (occasion 'guest')
    confirm_dearth: Optional[bool] = False  # a feast over a hungry county asks first


class WeddingTierBody(BaseModel):
    a_cid: str
    b_cid: str
    tier: str                              # a tier, or '' to leave it to the day


class EndowBody(BaseModel):
    kind: str                              # bell | chapel | glebe


def _sinks_ctx(conn):
    """(pid, finance_state, econ_state, today_ord) for a sinks route, or None."""
    from db import diplomacy, econ, finance_engine as fe
    pid = diplomacy.player_id(conn)
    if not pid:
        return None
    return pid, fe._load_state(conn), econ.load(conn), diplomacy._today(conn)


def _sinks_save(conn, fin, econ_st):
    from db import econ, finance_engine as fe
    econ.save(conn, econ_st)
    fe._save_state(conn, fin)
    try:
        from db import matters
        matters.bump_epoch()
    except Exception as exc:
        print(f"[matters] epoch bump skipped: {exc}")


@router.get("/api/feasts/options")
def feasts_options(occasion: str = "feast"):
    """The feast menu: all four tiers quoted for the lord's table (coin_d, bought_d,
    total_d, food_pd, heads_hall, heads_open, ok / reason 'chest' | 'store', below /
    above the rank's expected tier, mult = the diminishing multiplier, dearth =
    hungry demesne counties), the highest tier he can hold (max_tier), the rank's
    expected tier, how many feasts he held in the last 90 days (recent) and his chest."""
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world"}
    try:
        from db import feasts
        ctx = _sinks_ctx(conn)
        if not ctx:
            return {"ok": False, "reason": "no player soul"}
        pid, fin, econ_st, day = ctx
        h = feasts.house_of(conn, pid)
        occ = occasion if occasion in feasts.OCCASIONS else "feast"
        out = feasts.options(conn, h, occ, econ_st=econ_st, fin_state=fin, day=day)
        out.update(ok=True, occasion=occ, tiers=list(feasts.TIERS), rank=h["rank"],
                   occasions=list(feasts.PICKER_OCCASIONS))
        return out
    except Exception as exc:
        print(f"[statecraft] feasts options error: {exc}")
        return {"ok": False, "reason": "the clerks lost the larder book"}


@router.post("/api/feasts/hold")
def feasts_hold(body: FeastBody):
    """Hold a feast of `tier`. Refused with reason 'chest' | 'store' (and max_tier, the
    highest that can be held), 'dearth' (needs_confirm: ask again with confirm_dearth),
    or 'already_today'. On success: {ok, tier, coin_d, bought_d, food_pd, mult, opinion
    (what each guest gained), dearth, deed_id, lines}."""
    conn = _live()
    if conn is None:
        return _fail("no world")
    try:
        refusal = _regency_refusal(conn)
        if refusal:
            return _fail(refusal)
        from db import feasts
        ctx = _sinks_ctx(conn)
        if not ctx:
            return _fail("no player soul")
        pid, fin, econ_st, day = ctx
        if body.tier not in feasts.TIERS:
            return _fail("no such tier")
        occ = body.occasion if body.occasion in feasts.OCCASIONS else "feast"
        r = feasts.hold(conn, pid, body.tier, occ, day=day, econ_st=econ_st, fin_state=fin,
                        honoured=body.guest_cid or "", confirm_dearth=bool(body.confirm_dearth))
        r.pop("quote", None)
        if r.get("ok"):
            from db import finance_sweep as fsw
            for ln in r.get("lines") or []:
                fsw.push_tiding(fin, ln)
            _sinks_save(conn, fin, econ_st)
        r.setdefault("lines", [])
        return r
    except Exception as exc:
        print(f"[statecraft] feast error: {exc}")
        return _fail("the clerks dropped the ledger")


@router.get("/api/wedding/terms")
def wedding_terms():
    """The betrothals the lord's house is party to: wed_day, days_to, dowry_d, payer /
    payee, you_pay / you_host, tier (his choice or ''), frozen, and for a wedding
    he hosts: default_tier (what an unchosen wedding is kept at), dowry_chest_ok and
    the four tiers quoted (options)."""
    conn = _live()
    if conn is None:
        return {"ok": False, "terms": []}
    try:
        from db import feasts
        ctx = _sinks_ctx(conn)
        if not ctx:
            return {"ok": False, "terms": []}
        pid, fin, econ_st, day = ctx
        return {"ok": True, "terms": feasts.wedding_terms(conn, pid, fin, econ_st, day),
                "tiers": list(feasts.TIERS)}
    except Exception as exc:
        print(f"[statecraft] wedding terms error: {exc}")
        return {"ok": False, "terms": [], "reason": "the clerks lost the roll"}


@router.post("/api/wedding/tier")
def wedding_tier(body: WeddingTierBody):
    """Set (or clear with '') the tier of a wedding the lord hosts, before the day."""
    conn = _live()
    if conn is None:
        return _fail("no world")
    try:
        refusal = _regency_refusal(conn)
        if refusal:
            return _fail(refusal)
        from db import feasts, finance_engine as fe
        ctx = _sinks_ctx(conn)
        if not ctx:
            return _fail("no player soul")
        pid, fin, econ_st, day = ctx
        ok, why = feasts.set_wedding_tier(conn, pid, fin, body.a_cid, body.b_cid, body.tier)
        if not ok:
            return _fail(why)
        fe._save_state(conn, fin)
        return {"ok": True, "tier": body.tier, "lines": []}
    except Exception as exc:
        print(f"[statecraft] wedding tier error: {exc}")
        return _fail("the clerks dropped the ledger")


@router.get("/api/endowments/options")
def endowments_options():
    """The church endowments: kinds [{kind, coin_d, stone, timber, piety, clergy, ok,
    reason 'given_this_year' | 'chest' | 'store'}], chest_d, given_year."""
    conn = _live()
    if conn is None:
        return {"ok": False, "kinds": []}
    try:
        from db import religion_mechanics as rm
        ctx = _sinks_ctx(conn)
        if not ctx:
            return {"ok": False, "kinds": []}
        pid, fin, econ_st, day = ctx
        out = rm.endowment_options(conn, pid, day=day, econ_st=econ_st, fin_state=fin)
        out["ok"] = True
        return out
    except Exception as exc:
        print(f"[statecraft] endowment options error: {exc}")
        return {"ok": False, "kinds": []}


@router.post("/api/endowments/give")
def endowments_give(body: EndowBody):
    """Give the church a bell, a chapel or a glebe (one per title a year)."""
    conn = _live()
    if conn is None:
        return _fail("no world")
    try:
        refusal = _regency_refusal(conn)
        if refusal:
            return _fail(refusal)
        from db import religion_mechanics as rm
        ctx = _sinks_ctx(conn)
        if not ctx:
            return _fail("no player soul")
        pid, fin, econ_st, day = ctx
        r = rm.endow(conn, pid, body.kind, day=day, econ_st=econ_st, fin_state=fin)
        if r.get("ok"):
            from db import finance_sweep as fsw
            for ln in r.get("lines") or []:
                fsw.push_tiding(fin, ln)
            _sinks_save(conn, fin, econ_st)
        r.setdefault("lines", [])
        return r
    except Exception as exc:
        print(f"[statecraft] endowment error: {exc}")
        return _fail("the clerks dropped the ledger")


# ---------------------------------------------------------------------- reads

def build_council_book(conn):
    from db import council_inspections as ci, diplomacy, officer_missions as om
    pid = diplomacy.player_id(conn)
    if not pid:
        return {"seats": []}
    book = om.council_book(conn, pid)
    day = book.get("day")
    for s in book.get("seats") or ():
        cid = (s.get("holder") or {}).get("cid") or ""
        if "away_status" not in s:
            s["away_status"] = ci.away_status_for(conn, pid, cid, day=day) if cid else ""
    return book


@router.get("/api/council/book")
def council_book():
    """The Council window (2.2): each seat's holder, skill (word + number),
    regard of the lord, current task, days left, odds word, standing duty,
    and the matters he could be sent on with why_not."""
    conn = _live()
    if conn is None:
        return {"seats": []}
    try:
        return build_council_book(conn)
    except Exception as exc:
        print(f"[statecraft] council book error: {exc}")
        return {"seats": [], "error": "the clerks lost the roll"}


@router.get("/api/statecraft/pending")
def statecraft_pending():
    conn = _live()
    if conn is None:
        return {"pending": []}
    from db import diplomacy
    pid = diplomacy.player_id(conn)
    return {"pending": diplomacy.pending_for(conn, pid, known_only=True) if pid else []}


_HELD = ("delivered_hand", "delivered_room", "collected", "read", "replied")
_UNREAD = ("delivered_hand", "delivered_room", "collected")


def _title_of(conn, cid):
    """(name, id) of the highest title `cid` holds; ('', '') for none."""
    from db import diplomacy
    row = diplomacy._rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN t.name, t.tier, t.id", {"c": cid})
    rank = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}
    row.sort(key=lambda r: (-rank.get(r[1] or "", 0), r[2]))
    return ((row[0][0] or ""), (row[0][2] or "")) if row else ("", "")


def _title_label(conn, cid):
    return _title_of(conn, cid)[0]


def _matters_on_letter_from(conn, pid, letter, by_id, by_rec, route_cache):
    """matter_post.matters_on_letter over a pre-built docket (hoisted per call)."""
    from db import matter_post as mp
    ids = [str(x) for x in (letter.get("matter_ids") or []) if x]
    if not ids or by_id is None:
        return []
    minutes = (letter.get("form") or {}).get("kind") == "minutes"
    out = []
    for mid in ids:
        m = by_id.get(mid) or by_rec.get(mid)
        if m is None:
            continue
        base = {"id": m["id"], "line": m.get("line") or "", "lede": m.get("lede") or "",
                "kind": m.get("kind") or "", "source": m.get("source") or "",
                "source_label": m.get("source_label") or "",
                "due_day": int(m.get("due_day") or 0)}
        if minutes:
            if not m.get("council_rec"):
                continue
            out.append({**base, "verbs": [v for v in m.get("verbs") or [] if v["id"] in mp._REC_VERBS],
                        "letter_to": None, "on_road": m.get("on_road")})
            continue
        dv = next((v["id"] for v in m.get("verbs") or [] if v["id"] not in mp.HOUSEKEEPING), "")
        how, to = (mp.route(conn, pid, m, dv, None, route_cache, ignore_room=True) if dv
                   else ("direct", ""))
        row = mp._row(conn, pid, m, to, how) if to else {
            **base, "letter_to": None,
            "verbs": [v for v in m.get("verbs") or [] if v["id"] not in mp.HOUSEKEEPING
                      or (m.get("council_rec") and v["id"] in mp._REC_VERBS)]}
        row["on_road"] = m.get("on_road")
        out.append(row)
    return out


def build_letters_book(conn, scope=None, desk_id=None, here_room=None):
    from db import council_session as cs, diplomacy
    pid = diplomacy.player_id(conn)
    if not pid:
        return {"threads": [], "pending": [], "on_the_road": [], "me": None}
    # Finished covering notes land before the book is drawn (post_api's
    # read does the same; the post round drains them only every two hours).
    try:
        from db import instrument_cover
        instrument_cover.drain(conn)
    except Exception as exc:
        print(f"[letters] covering notes skipped: {exc}")
    with cs.read_memo():
        return _build_letters_book(conn, pid, scope=scope, desk_id=desk_id, here_room=here_room)


def _build_letters_book(conn, pid, scope=None, desk_id=None, here_room=None):
    from urllib.parse import quote
    from db import diplomacy, post_engine as pe
    today = diplomacy._today(conn)
    scope = (scope or "").strip() or None
    if scope == "all":
        scope = None
    try:
        inst_map = diplomacy.load_state(conn).get("instruments", {})
    except Exception:
        inst_map = {}
    try:
        desk_room = pe.desk_room_of(conn, pid)
    except Exception as exc:
        print(f"[letters] desk lookup skipped: {exc}")
        desk_room = None
    if scope in ("desk", "satchel") and here_room is None:
        try:
            import post_api
            here_room = post_api._get_room(pid) if post_api._get_room else None
        except Exception:
            here_room = None
    carried_ids = {lid for lid, _ in pe.carried_letters(conn, pid)}
    resolved_desk = pe.desk_in_room(conn, here_room, desk_id or "") if (scope == "desk" and here_room) else None
    desk_here_ids = set()
    if scope == "desk" and here_room and resolved_desk:
        for lid, raw in diplomacy._rows(
                conn, "MATCH (i:ItemNode)-[:ITEM_AT]->(r:LocationNode {id: $r}) "
                      "WHERE i.id STARTS WITH 'ltr_' RETURN i.id, coalesce(i.blob, '')", {"r": here_room}):
            b = pe._parse_blob(raw)
            if b is not None and (b.get("desk_id") or "") in ("", resolved_desk):
                desk_here_ids.add(lid)
    at_own_desk = bool(scope == "desk" and resolved_desk and desk_room and here_room == desk_room)
    vis = []
    for l in sorted(pe.all_letters(conn), key=lambda x: (x.get("sent_minute", 0), x["id"])):
        mine_out, mine_in = l.get("sender_cid") == pid, l.get("recipient_cid") == pid
        if not (mine_out or mine_in) or (mine_in and not mine_out and l.get("state") not in _HELD):
            continue
        if scope == "satchel" and l["id"] not in carried_ids:
            continue
        if scope == "desk" and l["id"] not in carried_ids and l["id"] not in desk_here_ids \
                and not (at_own_desk and mine_out):
            continue
        other = l["recipient_cid"] if mine_out else l["sender_cid"]
        sealed_plot = bool(mine_in and l.get("state") in _UNREAD
                           and (pe.is_plot_mail(l) or pe.is_blackmail_mail(l)
                                or pe.is_betray_mail(l)))
        vis.append((l, mine_out, mine_in, other, sealed_plot))
    riding = diplomacy.riding_from(conn, pid)
    thread_cids = sorted({other for _l, _mo, _mi, other, _sp in vis if other})
    label_cids = sorted(set(thread_cids) | {i.get("to_cid") for i in riding if i.get("to_cid")} | {pid})
    try:
        from db import name_knowledge
        named = name_knowledge.named_set(conn, pid)
    except Exception:
        named = None
    names, names_ok = {}, False
    if label_cids:
        try:
            names = {r[0]: (r[1] or "") for r in diplomacy._rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name", {"ids": label_cids})}
            names_ok = True
        except Exception as exc:
            print(f"[statecraft] names query error: {exc}")

    def _knows_cid(c):
        return bool(pid and c) and (c == pid or named is None or c in named)

    def _label_cid(c):
        if not c:
            return "no one"
        if pid and c != pid and not _knows_cid(c):
            return "a name unknown to you"
        return (names.get(c) if names_ok else diplomacy._name(conn, c)) or "a name unknown to you"

    ruler_cids, top_titles, met_cids = set(), {}, set()
    if thread_cids:
        _rank, _trows = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}, {}
        try:
            for c_id, t_name, t_tier, t_id in diplomacy._rows(
                    conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                          "WHERE c.id IN $ids RETURN c.id, t.name, t.tier, t.id",
                    {"ids": thread_cids}):
                ruler_cids.add(c_id)
                _trows.setdefault(c_id, []).append((t_name, t_tier, t_id))
            for c_id, rows_ in _trows.items():
                rows_.sort(key=lambda r: (-_rank.get(r[1] or "", 0), r[2]))
                top_titles[c_id] = (rows_[0][0] or "", rows_[0][2] or "")
        except Exception as exc:
            print(f"[statecraft] ruler query error: {exc}")
            ruler_cids, top_titles = set(), {}
        try:
            met_cids = {r[0] for r in diplomacy._rows(
                conn, "MATCH (p:Character {id: $pid})-[:HAS_MET]->(c:Character) "
                      "WHERE c.id IN $ids RETURN DISTINCT c.id",
                {"pid": pid, "ids": thread_cids})}
        except Exception as exc:
            print(f"[statecraft] met query error: {exc}")
    from_places = sorted({l.get("from_place") for l, _mo, mine_in, _ot, sp in vis
                          if not l.get("instrument_id") and not sp
                          and not (mine_in and l.get("state") in _UNREAD)
                          and l.get("from_place")})
    place_names = {}
    if from_places:
        try:
            place_names = {r[0]: (r[1] or "") for r in diplomacy._rows(
                conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.name",
                {"ids": from_places})}
        except Exception as exc:
            print(f"[letters] written-at skipped: {exc}")
    summ_info = None
    if any(str(l.get("instrument_id") or "").startswith(diplomacy.SUMMONS_PREFIX) for l, *_ in vis):
        try:
            from db import war_engine as _we_bk; summ_info = _we_bk.summons_state(conn, known_only=False)
        except Exception as exc: print(f"[letters] summons lookup skipped: {exc}")
    threads, road = {}, []
    docket_built, docket_by_id, docket_by_rec, route_cache = False, None, None, {}
    for l, mine_out, mine_in, other, sealed_plot in vis:
        is_inst_doc = bool(l.get("instrument_id") and l.get("origin") == "instrument")
        if mine_out and l.get("state") in ("queued", "in_transit") \
                and not is_inst_doc:
            _eta = l.get("eta_day")   # stamped at sealing (post_api.send_letter)
            _eta = int(_eta) if _eta else None
            road.append({"kind": "letter",
                         "to_name": _label_cid(other),
                         "arrive_day": _eta,
                         "days_left": max(0, _eta - today) if _eta else None})
        th = threads.get(other)
        if th is None:
            known = _knows_cid(other)
            t_name, t_id = top_titles.get(other, ("", "")) if known else ("", "")
            th = threads[other] = {
                "cid": other,
                "name": _label_cid(other),
                "title_name": t_name,
                # the title whose seal his papers bear (heraldry P3)
                "title_id": t_id,
                "portrait": (f"/api/character/{quote(other)}/portrait"
                             if known and ((other in met_cids) or other == pid) else None),
                "is_ruler": other in ruler_cids, "unread": 0, "letters": []}
        is_unread = bool(mine_in and l.get("state") in _UNREAD)
        sealed_mask = bool(is_unread or sealed_plot)
        entry = {"id": l["id"], "dir": "out" if mine_out else "in",
                 "day": int(l.get("sent_minute", 0)) // 1440,
                 "intent": "news" if sealed_mask else l.get("intent", "news"),
                 "state": l.get("state") or "", "unread": is_unread, "sealed": is_unread,
                 "signed": bool(l.get("signed", True))}
        if is_inst_doc:
            iid = str(l["instrument_id"]); entry["instrument_id"] = iid
            is_summ = iid.startswith(diplomacy.SUMMONS_PREFIX)
            inst = inst_map.get(iid)
            s_m = summ_info if (is_summ and summ_info and diplomacy.SUMMONS_PREFIX + summ_info.get("war_id", "") == iid) else None
            if inst: entry["from_title_id"] = inst.get("from_title") or ""
            elif s_m: entry["from_title_id"] = s_m.get("from_title_id") or ""
            if sealed_mask:
                entry.update({"narration": "", "kind": None, "subject": "", "answer": None, "inst_state": None})
            else:
                entry["narration"] = l.get("body", "")
                if inst:
                    entry.update({"kind": inst.get("kind"), "answer": inst.get("answer"), "inst_state": inst.get("state")})
                elif is_summ:
                    entry.update({"kind": "summons", "subject": "Summons to muster",
                                  "answer": (s_m.get("answer") or None) if s_m else None,
                                  "inst_state": ("answered" if (s_m and s_m.get("answer")) else ("arrived" if s_m else None))})
                else:
                    entry.update({"kind": None, "answer": None, "inst_state": None})
                if l.get("instrument_choice"): entry["answer"] = l.get("instrument_choice")
        else:
            src_l = {} if sealed_mask else l
            entry.update({"body": "" if sealed_mask else l.get("body", ""), "greeting": src_l.get("greeting") or "",
                          "closing": src_l.get("closing") or "", "written_at": place_names.get(src_l.get("from_place") or "", ""),
                          "form": src_l.get("form") or None, "body_is_form": bool(src_l.get("body_is_form")),
                          "subject": "" if sealed_mask else (l.get("subject") or "")})
            if not sealed_mask and l.get("instrument_id"):
                entry["reply_instrument_id"] = str(l["instrument_id"])
                if l.get("instrument_choice"): entry["instrument_choice"] = str(l["instrument_choice"])
        # What the letter MAKES KNOWN (deed_ids): never revealed while still sealed.
        if l.get("deed_ids") and not sealed_mask:
            try:
                entry["made_known"] = pe.made_known_lines(conn, l, pid)
            except Exception as exc:
                print(f"[letters] made-known skipped for {l.get('id')}: {exc}")
        if is_inst_doc and not sealed_mask and not str(entry.get("narration") or "").strip():
            _fb_nar = ""
            if inst:
                try:
                    _fb_nar = str(diplomacy.narrate(conn, inst) or "").strip()
                except Exception:
                    _fb_nar = ""
            if not _fb_nar:
                _fb_nar = str(l.get("gist") or "").strip()
            if not _fb_nar and entry.get("made_known"):
                _fb_nar = " ".join(str(x) for x in entry["made_known"] if x).strip()
            if not _fb_nar:
                _k_lbl = str(entry.get("kind") or "").replace("_", " ").strip()
                _fb_nar = (f"Word arrives under seal ({_k_lbl})."
                           if _k_lbl else "Word arrives under seal.")
            entry["narration"] = _fb_nar
        # A READ plot invitation carries its chip cards, as post_api.read_letter
        # returns them (C5); an unopened one carries nothing - the seal is unbroken.
        if mine_in and l.get("state") not in _UNREAD and pe.is_plot_mail(l):
            try:
                from db import plot_schemes
                entry["plot_invites"] = plot_schemes.letter_invite_cards(conn, l, pid)
            except Exception as exc:
                print(f"[letters] plot invite cards skipped for {l.get('id')}: {exc}")
        # A READ blackmail letter carries its card, as post_api.read_letter returns
        # it (C7, blackmail.letter_view: the demand's terms and whether it is still
        # open to answer; his own demand's state; an answer's terms) - so the
        # Comply / Refuse pair is there when the book is opened again. A sealed one
        # carries nothing. Read-only: on_letter is never called from here.
        if pe.is_blackmail_mail(l) and (mine_out or (mine_in and l.get("state") not in _UNREAD)):
            try:
                from db import blackmail
                bm_view = blackmail.letter_view(conn, l, pid)
                if bm_view:
                    entry["blackmail"] = bm_view
            except Exception as exc:
                print(f"[letters] blackmail card skipped for {l.get('id')}: {exc}")
        # A READ traitor's offer carries its chip card, as post_api.read_letter returns it (C8): the proof stays
        # stripped while it is only a preview, and whether it is still open to answer. A sealed one carries nothing.
        if mine_in and l.get("state") not in _UNREAD and isinstance(l.get("betray_offer"), dict):
            bo = l["betray_offer"]
            entry["betray_offer"] = {k: v for k, v in bo.items()
                                     if not (bo.get("preview_only") and k in ("intel_snap", "secret_deed_ids"))}
            # ONE predicate with the letter card (r2): betray_views.offer_letter_view's status, never a copy of it -
            # the paid proof packet (price 0), a dead seller's offer and a closed plot are never open to answer.
            _bo_open = False
            try:
                from db import betray_views
                _ov = betray_views.offer_letter_view(conn, l, pid)
                _bo_open = bool(_ov and _ov.get("status") == "open" and not l.get("betray_answered"))
            except Exception as exc:
                print(f"[letters] betray offer open skipped for {l.get('id')}: {exc}")
            entry["betray_offer"]["open"] = _bo_open
        # THE MATTERS A READ LETTER CARRIES (bf1104): build docket at most once per book call.
        if mine_in and l.get("state") not in _UNREAD and l.get("matter_ids"):
            try:
                m_ids = [str(x) for x in (l.get("matter_ids") or []) if x]
                if m_ids and not docket_built:
                    docket_built = True
                    try:
                        from db import matter_post
                        ms = matter_post._mt().build(conn, pid, write=False, skip=("military",))[0]
                        docket_by_id = {m["id"]: m for m in ms}
                        docket_by_rec = {f"council:{(m.get('ref') or {}).get('rec_key')}": m for m in ms
                                         if (m.get("ref") or {}).get("rec_key")}
                    except Exception as exc:
                        print(f"[letters] letter matters docket skipped: {exc}")
                entry["matters"] = (_matters_on_letter_from(
                    conn, pid, l, docket_by_id, docket_by_rec, route_cache) if m_ids else [])
            except Exception as exc:
                print(f"[letters] letter matters skipped for {l.get('id')}: {exc}")
        # How the reader took the lord's own letter (felt = debug numbers, felt_line, felt_tone)
        if mine_out and l.get("felt"):
            try:
                entry.update(pe.felt_payload(conn, l, pid))
            except Exception as exc:
                print(f"[letters] felt line skipped for {l.get('id')}: {exc}")
        if mine_out and l.get("matter_answers"):
            entry["matter_answers"] = [dict(a) for a in l["matter_answers"] if isinstance(a, dict)]
        # Where an unread letter of his lies (2026-10-19): on his desk, to be
        # opened there - the window says so rather than failing to open it.
        # A letter read where it lies stays on the desk until taken (its
        # drop_room is cleared only by gathering it).
        if ((scope == "desk" and l["id"] in desk_here_ids)
                or (scope != "desk" and mine_in and l.get("state") in ("delivered_room", "read")
                    and desk_room and l.get("drop_room") == desk_room)):
            entry["on_desk"] = True
        entry["carried"] = l["id"] in carried_ids
        entry["folder"] = l.get("folder") or "incoming"
        entry["desk_id"] = l.get("desk_id") or ""
        th["letters"].append(entry)
        if mine_in and l.get("state") in _UNREAD:
            th["unread"] += 1
    if scope != "satchel" and (scope != "desk" or at_own_desk):
        for inst in riding:
            arrive = int(inst["arrive_day"])
            road.append({"kind": inst["kind"],
                         "to_name": _label_cid(inst["to_cid"]),
                         "arrive_day": arrive, "days_left": max(0, arrive - today)})
    else:
        road = []
    out = sorted(threads.values(),
                 key=lambda t: (-(t["letters"][-1]["day"] if t["letters"] else 0),
                                t["cid"]))
    pend = diplomacy.pending_for(conn, pid, known_only=True)
    if scope == "satchel":
        pend = [p for p in pend if p.get("letter_id") in carried_ids]
    elif scope == "desk" and not at_own_desk:
        vis_ids = carried_ids | desk_here_ids
        pend = [p for p in pend if not p.get("letter_id") or p.get("letter_id") in vis_ids]
    res = {"threads": out, "pending": pend,
           "on_the_road": road,
           # the lord himself: his own outgoing letters bear his seal
           "me": pid,
           # ...and his name beneath them (report 20261103-235028: 'your name and seal are
           # set beneath', and no name was)
           "me_name": names.get(pid, "") if names_ok else _me_name(conn, pid)}
    if scope in ("desk", "satchel"):
        res.update({"scope": scope, "here_room_id": here_room or "",
                    "desk_id": resolved_desk or "", "at_own_desk": at_own_desk,
                    "carried_count": len(carried_ids), "carry_cap": pe.CARRIED_LETTER_CAP})
    return res


def _me_name(conn, pid):
    try:
        from db import diplomacy
        row = diplomacy._rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": pid})
        return (row[0][0] or "") if row else ""
    except Exception as exc:
        print(f"[letters] me_name skipped: {exc}")
        return ""


@router.get("/api/letters/book")
def letters_book(scope: str = "", desk_id: str = ""):
    conn = _live()
    if conn is None:
        return {"threads": [], "pending": [], "on_the_road": [], "me": None}
    try:
        return build_letters_book(conn, scope=scope or None, desk_id=desk_id or None)
    except Exception as exc:
        print(f"[statecraft] letters book error: {exc}")
        return {"threads": [], "pending": [], "on_the_road": [], "me": None}
