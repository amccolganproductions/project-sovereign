"""Epic C Phase C5 Part A - the PLAYER's own plots, invitations (in person, by letter, by word), answers, withdrawal,
the strike, and the invitation daily pass. NPCs invite the player and each other through the very same functions.

ONE DOOR (c5_common.md). This module is NOT a second plot engine:
  * every plot lives in PlotNode + IN_PLOT (plots.py); the invitation ledger is PlotNode.detail["invites"].
  * a plot the player leads carries detail {"c5_plot": True, "c2_plot": True}. The c2 mark is what makes the C2 engines
    drive it: plot_leaks.daily_pass ripens it and LEAKS it every day (so a player-led plot still leaks - ONE engine),
    plot_strike.strike_plot strikes it inside a keep, plot_recruit takes the in-person answers. court_plots (C4) steps only
    c4-marked plots and the legacy facade skips modern plots, so nothing here is stepped twice. This module steps NO plot:
    its daily_pass only lapses stale invitations.
  * joining / refusing / informing: plot_recruit.apply_recruit_answer (a supporter's pledge mirrors plot_keep.seek_support).
  * strikes: in a keep plot_strike.strike_plot; anywhere else court_plot_outcomes.resolve_strike through a sworn insider
    living at the target's castle, the outcome riding back as word (Speed of Word).
  * the invitation / reply / withdrawal / warning letters are real post_engine letters; a reply mints the responder's
    deed at seal time (known to him alone), IN_PLOT only when the leader READS it, never when it is lost, and the reader
    of an intercepted one learns the deed.

PROMPT TEXT - orchestrator owns wording: the only prose here are the plain factual sentences handed to word.send_word as
`facts` (data for the model, never shown as written); no spoken line is authored.
"""
from __future__ import annotations

import json
import zlib

from db import deeds, plots

SCHEME_AIMS: dict[str, tuple[str, ...]] = {
    "kill": ("poison", "blade"),
    "undermine": ("council", "dues", "slander", "skim"),
    # C8: the lord may move to unseat a ruler (plot_depose; which aims are open is plot_depose.eligible_depose_aims)
    "depose": ("rising", "council", "vassal"),
}
AIM_LABELS: dict[tuple[str, str], str] = {
    ("kill", "poison"): "Poison their cup",
    ("kill", "blade"): "Waylay with steel",
    ("undermine", "council"): "Turn their council",
    ("undermine", "dues"): "Hold back customary dues",
    ("undermine", "slander"): "Blacken their name",
    ("undermine", "skim"): "Skim their tallies",
    ("depose", "rising"): "Raise a claim to their seat",
    ("depose", "council"): "Turn their council against them",
    ("depose", "vassal"): "Lead their vassals out of fealty",
}
# the job keys are C2's (plot_keep.JOB_TAGS), so plot_strike / court_plot_outcomes read them unchanged
JOBS_FOR_AIM: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("kill", "poison"): (("food", "A hand at the board or kitchen"), ("hand", "A quiet hand")),
    ("kill", "blade"): (("blade", "A second blade"), ("key", "A key to the door"), ("hand", "A quiet hand")),
    ("undermine", "council"): (("voice", "A voice at their board"), ("hand", "A quiet hand")),
    ("undermine", "dues"): (("payer", "Tamper with the render"), ("hand", "A quiet hand")),
    ("undermine", "slander"): (("voice", "Carry word through the hall"), ("hand", "A quiet hand")),
    ("undermine", "skim"): (("hand", "Bleed the tallies"),),
    ("depose", "rising"): (("hand", "Stand with the claim"),),
    ("depose", "council"): (("hand", "Stand with the claim"),),
    ("depose", "vassal"): (("hand", "Stand with the claim"),),
}
INVITE_OPEN = ("riding", "awaiting", "reply_riding", "accepted", "refused", "reported")   # the soul is not asked again
LAPSE_AWAITING_DAYS = 21       # an unanswered invitation on the lord's desk / a soul's table lapses
LAPSE_RIDING_DAYS = 45         # a letter that never arrived
WEEKLY_INVITE_P = 0.35         # an NPC plot's weekly look at the player as a recruit (keyed, never random)
ROOF_REFUSAL = "They are under your own roof - sound them out face to face."

_rows, _one = plots._rows, plots._one


# ------------------------------------------------------------------------------------------------ small helpers
def _h01(key: str) -> float:
    return ((zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF) % 100_000) / 100_000.0


def _now(conn, now_min=None) -> int:
    if now_min is not None:
        return int(now_min)
    try:
        from db import drama_engine
        return int(drama_engine.now_abs(conn) or 0)
    except Exception:
        return 0


def _player(conn) -> str:
    try:
        from db import lieges
        return str(lieges.player_id(conn) or "")
    except Exception:
        return ""


def _is_player(conn, cid: str) -> bool:
    return bool(cid) and plots._is_player(conn, str(cid))


def _alive(conn, cid: str) -> bool:
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": str(cid or "")}) if cid else None
    return bool(row) and not bool(row[0])


def _age(conn, cid: str):
    try:
        from db import contact_engine
        return contact_engine.ages_of(conn, [cid]).get(cid)
    except Exception:
        return None


def court_of_soul(conn, cid: str) -> str:
    """The Fortification a soul stands in (household_roles.fort_of's climb), else ''."""
    try:
        from db import household_roles
        return str(household_roles.fort_of(conn, cid) or "") if cid else ""
    except Exception:
        return ""


def _room_of(conn, cid: str, locations: dict | None) -> str:
    if isinstance(locations, dict) and locations.get(cid):
        return str(locations[cid])
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id ASC LIMIT 1", {"c": cid})
    return str(row[0]) if row else ""


def _same_room(conn, a: str, b: str, locations: dict | None = None) -> bool:
    ra, rb = _room_of(conn, a, locations), _room_of(conn, b, locations)
    return bool(ra) and ra == rb


def _detail(plot: dict | None) -> dict:
    return dict((plot or {}).get("detail_obj") or {})


def is_c5_plot(plot: dict | None) -> bool:
    return bool(_detail(plot).get("c5_plot"))


def _bump_epoch() -> None:
    try:
        from db import matters
        matters.bump_epoch()
    except Exception:
        pass


def _update_invite(conn, plot_id: str, cid: str, **fields) -> dict:
    """Re-read the plot's detail, fold `fields` into invites[cid], save; returns the entry."""
    plot = plots.get_plot(conn, plot_id)
    if not plot:
        return {}
    det = _detail(plot)
    inv = det.setdefault("invites", {})
    ent = dict(inv.get(cid) or {"role": "supporter", "job": "", "via": "letter", "state": "riding", "invited_min": 0,
                                "answered_min": 0, "letter_id": "", "reply_letter_id": "", "reply_choice": "",
                                "reply_deed_id": ""})
    ent.update(fields)
    inv[cid] = ent
    plots.save_detail(conn, plot_id, det)
    return ent


def _name_card(conn, viewer: str, cid: str) -> dict:
    known = False
    try:
        from db import name_knowledge
        known = bool(cid) and name_knowledge.knows_name(conn, viewer, cid)
    except Exception:
        known = False
    name = ""
    if known:
        try:
            from db import diplomacy
            name = str(diplomacy.label_of(conn, viewer, cid) or "")
        except Exception:
            name = ""
    return {"id": cid, "name": name, "known": bool(known and name)}


def begun_deed_id(plot_id: str) -> str:
    return f"deed_plot_begun_{plot_id}"


# ------------------------------------------------------------------------------------------------ bands / metrics
def guard_of_target(conn, target_id: str) -> int:
    """How hard the target is to reach: the better of his own wits and his court's spymaster, Paranoid +4, Trusting -3."""
    from db import skills
    base = int(skills.skill_of(conn, target_id, "intrigue") or 8)
    try:
        from db import household_roles, officer_missions
        ruler = str(household_roles.lord_of_keep(conn, court_of_soul(conn, target_id)) or "")
        spy = str(officer_missions.seat_holder(conn, ruler, "spymaster") or "") if ruler else ""
        if spy:
            base = max(base, int(skills.skill_of(conn, spy, "intrigue") or 8))
    except Exception:
        pass
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits", {"c": target_id})
    traits = (set(row[0] or ()) | set(row[1] or ())) if row else set()
    return base + (4 if "Paranoid" in traits else 0) - (3 if "Trusting" in traits else 0)


def recalc_metrics(conn, plot_id: str) -> tuple[int, int]:
    """(strength, secrecy). Strength is C2's own formula (plot_keep.compute_strength_and_risk) - the one plot_leaks recomputes
    daily, so the two can never disagree; secrecy is what the plot has earned (supporters / refusals / leaks lower it elsewhere)."""
    plot = plots.get_plot(conn, plot_id)
    if not plot:
        return (0, 0)
    if plot.get("kind") == "depose":      # C8: one door, one engine per plot
        from db import plot_depose
        return (plot_depose.recompute_strength(conn, plot_id)[0], int(plot.get("secrecy") if plot.get("secrecy") is not None else plots.DEFAULT_SECRECY))
    from db import plot_keep
    strength = int(plot_keep.compute_strength_and_risk(conn, plot, plots.members_of(conn, plot_id)).get("strength") or 0)
    plots.step_plot(conn, plot_id, int(plot.get("last_step_min") or 0), strength=strength)
    return (strength, int(plot.get("secrecy") if plot.get("secrecy") is not None else plots.DEFAULT_SECRECY))


def odds_band(strength: int, guard: int) -> str:
    diff = int(strength) - int(guard)
    return "faint" if diff <= -8 else "doubtful" if diff <= -3 else "even" if diff <= 3 else "promising" if diff <= 9 else "strong"


def secrecy_band(secrecy: int) -> str:
    s = int(secrecy)
    return "tight" if s >= 75 else "guarded" if s >= 50 else "fraying" if s >= 25 else "leaky"


def ripeness_view(plot: dict, now_min: int) -> dict:
    rem = max(0, int(plot.get("ripe_min") or 0) - int(now_min))
    ripe = plot.get("state") == "ripe" or rem == 0
    return {"ripe": ripe, "band": "ready" if ripe else ("soon" if rem <= 2 * 1440 else "days yet")}


def job_fits(conn, cid: str, plot: dict, job: str) -> bool:
    if job == "hand":
        return True
    from db import plot_keep
    return str(plot_keep.job_for_member(conn, cid, plot) or "hand") == job


def _job_keys(kind: str, aim: str) -> list[str]:
    return [k for k, _ in JOBS_FOR_AIM.get((kind, aim), ())]


# ------------------------------------------------------------------------------------------------ start / abandon
def _busy_leader(conn, leader_id: str) -> bool:
    """Leads a plot that is brewing, ripe or mid-strike ('struck' is neither active nor ended)."""
    return any(p.get("state") in plots.ACTIVE_STATES or p.get("state") == "struck"
               for p in plots.plots_of(conn, leader_id, roles=("leader",), active_only=False))


def _holds_title(conn, cid: str) -> bool:
    return bool(_one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id ASC LIMIT 1", {"c": cid}))


def can_start_plot(conn, leader_id: str, target_id: str, kind: str, aim: str) -> dict:
    if aim not in SCHEME_AIMS.get(kind, ()):
        return {"ok": False, "reason": "That is not a scheme you can lay."}
    if not leader_id or not target_id or leader_id == target_id:
        return {"ok": False, "reason": "You cannot scheme against yourself."}
    if not _alive(conn, leader_id) or not _alive(conn, target_id):
        return {"ok": False, "reason": "They are beyond your scheming."}
    if _busy_leader(conn, leader_id):
        return {"ok": False, "reason": "You already lead an active scheme."}
    from db import ages
    la, ta = _age(conn, leader_id), _age(conn, target_id)
    if la is None or la < ages.ADULT_AGE:
        return {"ok": False, "reason": "You are too young to scheme."}
    if ta is None:
        return {"ok": False, "reason": "You know too little of them."}
    if kind == "kill" and ta < (12 if aim == "blade" else ages.INFANT_AGE):
        return {"ok": False, "reason": "No scheme will touch a child."}
    if kind == "undermine" and ta < ages.ADULT_AGE:
        return {"ok": False, "reason": "A child holds no seat to undermine."}
    if _is_player(conn, leader_id):
        try:
            from db import name_knowledge
            if not name_knowledge.knows_name(conn, leader_id, target_id):
                return {"ok": False, "reason": "You do not yet know their name."}
        except Exception:
            pass
    if kind == "depose" and not _depose_entry(conn, leader_id, target_id, aim):
        return {"ok": False, "reason": "You have no claim or standing to unseat them that way."}
    if kind == "undermine" and aim == "council":
        seated = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": target_id})
        if not ((seated and seated[0]) or _holds_title(conn, target_id)):
            return {"ok": False, "reason": "They hold no seat on a council."}
    if kind == "undermine" and aim == "skim" and not _holds_title(conn, target_id):
        return {"ok": False, "reason": "They keep no tallies of their own."}
    if kind == "undermine" and aim == "dues":
        from db import lieges
        if target_id not in (str(lieges.liege_of(conn, leader_id) or ""),) and leader_id != str(lieges.liege_of(conn, target_id) or ""):
            return {"ok": False, "reason": "Only a lord and his vassal owe each other a render."}
    return {"ok": True, "reason": ""}


def plot_options_for_target(conn, leader_id: str, target_id: str) -> list[dict]:
    out = []
    for kind, aims in SCHEME_AIMS.items():
        for aim in aims:
            res = can_start_plot(conn, leader_id, target_id, kind, aim)
            out.append({"kind": kind, "aim": aim, "label": AIM_LABELS[(kind, aim)], "ok": res["ok"], "reason": res["reason"]})
    return out


def start_plot(conn, leader_id: str, target_id: str, kind: str, aim: str, *, now_min: int | None = None,
               why: str = "player_willed") -> dict:
    """The lord lays a scheme (chips: target, grade, aim). Ripe in a few days when he and his quarry share a keep
    (plot_keep's pace), else three weekly steps (court_plots' pace)."""
    res = can_start_plot(conn, leader_id, target_id, kind, aim)
    if not res["ok"]:
        return {"ok": False, "reason": res["reason"]}
    from db import plot_keep
    now_i = _now(conn, now_min)
    target_court, leader_court = court_of_soul(conn, target_id), court_of_soul(conn, leader_id)
    same_keep = bool(target_court) and target_court == leader_court
    if kind == "depose":
        return _start_depose(conn, leader_id, target_id, aim, now_i, same_keep, leader_court, why)
    ripe_min = now_i + (plots.DEFAULT_RIPE_DAYS_KEEP * 1440 if same_keep else 21 * 1440)
    pid = plots.mint_id(kind, aim, leader_id, target_id, now_i)
    seq = 0
    while plots.get_plot(conn, pid) is not None:      # a same-minute start -> abandon -> start must not return the dead plot
        seq += 1
        pid = plots.mint_id(kind, aim, f"{leader_id}|{seq}", target_id, now_i)
    stub = {"kind": kind, "aim": aim, "leader_id": leader_id, "target_id": target_id, "court_id": target_court,
            "secrecy": plots.DEFAULT_SECRECY}
    leader_job = plot_keep.job_for_member(conn, leader_id, stub)
    init = plot_keep.compute_strength_and_risk(conn, stub, [{"cid": leader_id, "role": "leader", "job": leader_job}])["strength"]
    made = plots.create_plot(
        conn, kind=kind, aim=aim, leader_id=leader_id, target_id=target_id, court_id=target_court, started_min=now_i,
        ripe_min=ripe_min, strength=init, leader_job=leader_job, plot_id=pid, place_id=leader_court,
        detail={"c5_plot": True, "c2_plot": True, "why": why, "invites": {}, "refused": [], "leaks": 0}, record_deed=True)
    if not made:
        return {"ok": False, "reason": "You already lead an active scheme."}
    _bump_epoch()
    return {"ok": True, "plot_id": made}


def _depose_entry(conn, leader_id: str, target_id: str, aim: str) -> dict | None:
    """The first open way for the leader to unseat the target by `aim` (plot_depose.eligible_depose_aims: his own claim
    first, then a claimant he backs). None when that aim is closed to him."""
    from db import plot_depose
    try:
        day = _now(conn) // 1440
        return next((e for e in plot_depose.eligible_depose_aims(conn, leader_id, target_id, day) if e.get("aim") == aim),
                    None)
    except Exception as exc:
        print(f"[schemes] depose aims skipped: {exc}")
        return None


def _start_depose(conn, leader_id, target_id, aim, now_i, same_keep, leader_court, why) -> dict:
    """The lord's depose plot is made by plot_depose (one engine), then marked as HIS (c5) and a c2 plot, never c4: the
    weekly court pass skips c2 plots, so nothing strikes it but his own chip (execute_strike routes depose)."""
    from db import plot_depose
    e = _depose_entry(conn, leader_id, target_id, aim)
    if not e:
        return {"ok": False, "reason": "You have no claim or standing to unseat them that way."}
    pid = plot_depose.begin_depose(conn, leader_id, target_id, aim=aim, title_id=e["title_id"],
                                   claimant_cid=e.get("claimant_cid") or "", now_min=now_i, in_keep=same_keep,
                                   place_id=leader_court)
    if not pid:
        return {"ok": False, "reason": "You already lead an active scheme."}
    plot = plots.get_plot(conn, pid) or {}
    det = dict(_detail(plot))
    det.pop("c4_plot", None)
    det.update({"c5_plot": True, "c2_plot": True, "why": why, "invites": {}, "refused": [], "leaks": 0})
    plots.save_detail(conn, pid, det)
    _bump_epoch()
    return {"ok": True, "plot_id": pid}


def _retire_unwritten(conn, ent: dict) -> None:
    """A lapsed invitation's letter still queued UNWRITTEN (no model to draft it) is retired, so it neither clogs the post's
    active-letter count nor rides later for a plot that is over."""
    lid = str(ent.get("letter_id") or "")
    if not lid:
        return
    try:
        from db import post_engine
        lt = post_engine.load_letter(conn, lid)
        if lt is not None and lt.get("state") == "queued" and post_engine.unwritten(conn, lt):
            post_engine.set_state(conn, lt, "ignored")
    except Exception as exc:
        print(f"[plot_schemes] unwritten letter not retired: {exc}")


def abandon_plot(conn, leader_id: str, plot_id: str, *, now_min: int | None = None) -> dict:
    plot = plots.get_plot(conn, plot_id)
    if not plot or plot.get("leader_id") != leader_id or plot.get("state") not in plots.ACTIVE_STATES:
        return {"ok": False, "reason": "That is not a scheme you lead."}
    now_i = _now(conn, now_min)
    det = _detail(plot)
    for ent in (det.get("invites") or {}).values():
        if ent.get("state") in ("riding", "awaiting"):
            if ent["state"] == "riding":
                _retire_unwritten(conn, ent)
            ent["state"] = "lapsed"
    for k in ("armed_night_ambush", "armed_at_min", "pending_recruit"):
        det.pop(k, None)
    plots.save_detail(conn, plot_id, det)
    plots.set_state(conn, plot_id, "abandoned", now_min=now_i)
    _bump_epoch()
    return {"ok": True}


# ------------------------------------------------------------------------------------------------ withdrawing
def withdraw_from_plot(conn, member_id: str, plot_id: str, *, channel: str = "auto", now_min: int | None = None) -> dict:
    """A recruit or supporter steps back. His conspired / pledged deed STAYS on record. Beside the leader (same keep) the
    IN_PLOT edge leaves at once; far off, a letter rides and the edge leaves when the leader reads it. A member whose
    acceptance is still riding (no edge yet) is simply recorded as withdrawn, so the earlier courier adds nobody."""
    plot = plots.get_plot(conn, plot_id)
    if not plot or plot.get("state") not in plots.ACTIVE_STATES:
        return {"ok": False, "reason": "That scheme is over."}
    leader = str(plot.get("leader_id") or "")
    if not member_id or member_id == leader:
        return {"ok": False, "reason": "A leader abandons his scheme; he does not withdraw."}
    now_i = _now(conn, now_min)
    member = next((m for m in plots.members_of(conn, plot_id) if m["cid"] == member_id), None)
    inv = (_detail(plot).get("invites") or {}).get(member_id) or {}
    if member is None and inv.get("state") != "reply_riding":
        return {"ok": False, "reason": "You are not in that scheme."}
    if ((_detail(plot).get("withdrawals") or {}).get(member_id) or {}).get("state") == "riding":
        return {"ok": False, "reason": "Your withdrawal is already on the road."}
    # a member whose acceptance is still riding withdraws by a real letter too: nothing crosses the realm instantly
    # (_settle_reply adds nobody for a 'withdrawn' invite, whichever courier arrives first)
    face = member is not None and (channel == "face" or (channel == "auto" and (court_of_soul(conn, member_id) == court_of_soul(conn, leader)
                                                                               and bool(court_of_soul(conn, member_id)))))
    if face:
        plots.remove_member(conn, plot_id, member_id)
        _update_invite(conn, plot_id, member_id, state="withdrawn", answered_min=now_i)
        recalc_metrics(conn, plot_id)
        _bump_epoch()
        return {"ok": True, "channel": "face"}
    lid = _mint_letter(conn, member_id, leader, "", origin=("player" if _is_player(conn, member_id) else "instrument"),
                       extra={"plot_reply": {"plot_id": plot_id, "responder_id": member_id, "choice": "withdraw",
                                             "role": "", "job": "", "deed_id": ""}, "deed_ids": []})
    if not lid:
        return {"ok": False, "reason": "No letter can be sealed today."}
    det = _detail(plots.get_plot(conn, plot_id))
    det.setdefault("withdrawals", {})[member_id] = {"state": "riding", "letter_id": lid, "sent_min": now_i}
    plots.save_detail(conn, plot_id, det)
    _bump_epoch()
    return {"ok": True, "channel": "letter", "letter_id": lid}


# ------------------------------------------------------------------------------------------------ letters
def _mint_letter(conn, sender: str, recipient: str, body: str, *, origin: str, extra: dict, intent: str = "proposal") -> str:
    """One real post_engine letter carrying plot keys in its blob (create_letter has no deed_ids parameter)."""
    try:
        from db import post_engine
        lid = post_engine.create_letter(conn, sender, recipient, body or "", intent=intent, origin=origin)
        if not lid:
            return ""
        lt = post_engine.load_letter(conn, lid)
        if lt is None:
            return ""
        lt.update(extra)
        post_engine.save_letter(conn, lt)
        return str(lid)
    except Exception as exc:
        print(f"[plot_schemes] letter not sealed: {exc}")
        return ""


def eligible_asks_for_soul(conn, asker_id: str, soul_id: str) -> dict | None:
    """What the asker's active led plot lets him put to this soul, else None."""
    led = [p for p in plots.plots_of(conn, asker_id, roles=("leader",), active_only=True)]
    if not led or not soul_id or soul_id == asker_id:
        return None
    plot = led[0]
    if soul_id == plot["target_id"] or not _alive(conn, soul_id):
        return None
    try:
        from db import plot_keep as _pk_ps
        if _pk_ps.gaoled_ids(conn, [asker_id, soul_id]):
            return None
    except Exception:
        pass
    from db import ages
    age = _age(conn, soul_id)
    if age is None or age < ages.ADULT_AGE:
        return None
    if any(m["cid"] == soul_id for m in plots.members_of(conn, plot["id"])):
        return None
    if (_detail(plot).get("invites") or {}).get(soul_id, {}).get("state") in INVITE_OPEN:
        return None
    if soul_id in [str(x) for x in (_detail(plot).get("refused") or [])]:
        return None
    key = (plot["kind"], plot["aim"])
    return {"plot_id": plot["id"], "kind": plot["kind"], "aim": plot["aim"], "aim_label": AIM_LABELS.get(key, ""),
            "target_id": plot["target_id"], "target_name": _name_card(conn, asker_id, plot["target_id"])["name"],
            "can_recruit": True, "can_seek_support": True,
            "jobs": [{"key": k, "label": lbl, "fit": job_fits(conn, soul_id, plot, k)} for k, lbl in JOBS_FOR_AIM.get(key, ())]}


def validate_parley_ask(conn, asker_id: str, soul_id: str, plot_id: str, role: str, job: str = "") -> dict:
    ask = eligible_asks_for_soul(conn, asker_id, soul_id)
    if ask is None or ask["plot_id"] != plot_id:
        return {"ok": False, "reason": "They are not for this scheme."}
    if role not in ("recruit", "supporter"):
        return {"ok": False, "reason": "Recruit or ask for backing."}
    if role == "recruit" and job not in _job_keys(ask["kind"], ask["aim"]):
        return {"ok": False, "reason": "That is not a task this scheme has."}
    return {"ok": True, "plot": plots.get_plot(conn, plot_id), "role": role, "job": job if role == "recruit" else ""}


def _learn_quiet(conn, cid: str, did: str, via: str, minute: int, source: str = "") -> None:
    try:
        deeds.learn(conn, cid, did, via, minute, feel=False, queue=False, source=source)
    except Exception as exc:
        print(f"[plot_schemes] learn skipped: {exc}")


def _pledge(conn, plot: dict, soul_id: str, now_i: int, place_id: str) -> bool:
    """plot_keep.seek_support's accept branch (the soul has already chosen; no second roll)."""
    pid = plot["id"]
    sec = int(plot["secrecy"] if plot.get("secrecy") is not None else plots.DEFAULT_SECRECY)
    if not plots.add_member(conn, pid, soul_id, "supporter", job="", since_min=now_i, place_id=place_id, record_deed=True):
        return False
    plots.step_plot(conn, pid, now_i, secrecy=max(0, sec - 4))
    recalc_metrics(conn, pid)
    return True


def _answer_via_c2(conn, plot: dict, asker_id: str, soul_id: str, answer: str, now_i: int, place_id: str, job: str = "",
                   locations: dict | None = None) -> dict | None:
    """The C2 door (prepare_recruit_ctx + apply_recruit_answer); None when C2 will not take it (the asked is the player)."""
    from db import plot_recruit
    ctx = plot_recruit.prepare_recruit_ctx(conn, plot["id"], asker_id, soul_id, now_i, player_id=_player(conn))
    if ctx is None:
        return None
    if job:
        ctx["job"] = job
    res = plot_recruit.apply_recruit_answer(conn, ctx, answer, now_i, room_id=place_id, locations=locations,
                                            player_id=_player(conn))
    cur = plots.get_plot(conn, plot["id"])
    det = _detail(cur)
    if det.pop("pending_recruit", None) is not None:
        plots.save_detail(conn, plot["id"], det)
    return res


def apply_parley_verdict(conn, plot_id: str, asker_id: str, soul_id: str, role: str, verdict: str, *, job: str = "",
                         now_min: int = 0, place_id: str = "", earshot_cids=(), locations: dict | None = None) -> dict:
    """The soul's OWN answer (reply_to_offer: accept | decline | report) to a face-to-face proposition. Accept as a recruit
    or a supporter / refuse / inform go through C2's door; the ledger entry says it was done in person."""
    v = verdict if verdict in ("accept", "decline", "report") else "decline"
    plot = plots.get_plot(conn, plot_id)
    if plot is None or plot.get("state") not in plots.ACTIVE_STATES:
        return {"ok": False, "reason": "plot no longer active"}
    if role not in ("recruit", "supporter"):
        return {"ok": False, "reason": "bad role"}
    now_i = int(now_min or _now(conn))
    job_s = job if role == "recruit" else ""
    begun = begun_deed_id(plot_id)
    if v == "accept":
        res = _answer_via_c2(conn, plot, asker_id, soul_id, "joined", now_i, place_id, job_s, locations) if role == "recruit" else None
        if role == "recruit" and res is None:
            plots.add_member(conn, plot_id, soul_id, "recruit", job=job_s or "hand", since_min=now_i, place_id=place_id, record_deed=True)
            recalc_metrics(conn, plot_id)
        elif role == "supporter":
            _pledge(conn, plot, soul_id, now_i, place_id)
        state, choice = "accepted", ("join" if role == "recruit" else "back")
    else:
        ans = "refused" if v == "decline" else "informed"
        res = _answer_via_c2(conn, plot, asker_id, soul_id, ans, now_i, place_id, "", locations)
        if res is None:     # the asked is the player: C2's door is for souls
            det = _detail(plots.get_plot(conn, plot_id))
            det["refused"] = list(dict.fromkeys([*(det.get("refused") or []), soul_id]))
            plots.save_detail(conn, plot_id, det)
            if v == "report":
                dispatch_plot_warning(conn, plot_id, soul_id, now_i, place_id=place_id)
        elif role == "supporter":
            cur = plots.get_plot(conn, plot_id) or plot
            plots.step_plot(conn, plot_id, now_i, secrecy=max(0, int(cur.get("secrecy") or 0) - 6))
        state, choice = ("refused", "refuse") if v == "decline" else ("reported", "report")
    _update_invite(conn, plot_id, soul_id, role=role, job=job_s, via="parley", state=state, invited_min=now_i,
                   answered_min=now_i, reply_choice=choice)
    for bcid in earshot_cids or ():
        if bcid and bcid not in (asker_id, soul_id):
            _learn_quiet(conn, bcid, begun, "saw", now_i, source=asker_id)
            if v == "accept":
                _learn_quiet(conn, bcid, f"deed_{'conspired' if role == 'recruit' else 'pledged'}_{plot_id}_{soul_id}", "saw", now_i)
    _bump_epoch()
    return {"ok": True, "verdict": v, "role": role, "job": job_s}


def dispatch_plot_warning(conn, plot_id: str, informer_cid: str, now_min: int, place_id: str = "") -> str:
    """An informer's warning, at the speed of word. An NPC informer: C2's door (pick_warn_cid + record_informed +
    arm_informer_walk, its walk or its word). The player informing: told on the spot if the warned stands in his keep,
    else a real letter rides (plot_warning) and the target learns when it is opened."""
    plot = plots.get_plot(conn, plot_id)
    if plot is None:
        return "none"
    from db import plot_recruit
    court = str(plot.get("court_id") or "")
    warn = plot_recruit.pick_warn_cid(conn, plot, court)
    if warn == informer_cid:        # a lord who informs on a plot in his own keep warns no one but the quarry
        tgt = str(plot.get("target_id") or "")
        warn = tgt if (tgt and tgt != informer_cid and _alive(conn, tgt)) else ""
    if not warn:
        return "none"
    player_informs = _is_player(conn, informer_cid)
    same_court = bool(court_of_soul(conn, informer_cid)) and court_of_soul(conn, informer_cid) == court_of_soul(conn, warn)
    inf_did = plots.record_informed(conn, plot_id, informer_cid, warn, minute=now_min, place_id=place_id,
                                    teach_recipient=bool(player_informs and same_court))
    if not player_informs:
        res = plot_recruit.arm_informer_walk(conn, court, informer_cid, warn, plot_id, now_min, player_id=_player(conn))
        if res != "waiting" or _is_player(conn, warn):
            return res
        # no walk can start (an off-screen court): the warning travels like any other news - a sealed packet to another
        # castle, or, within one, the warned man simply hears it
        if same_court:
            _learn_quiet(conn, warn, begun_deed_id(plot_id), "told", now_min)
            _expose_via_court(conn, plot_id, now_min)
            return "told"
    elif same_court:
        if not _is_player(conn, warn):
            _expose_via_court(conn, plot_id, now_min)       # the warned lord's counterplay is C3's, not a bare state flip
        return "told"
    ids = [begun_deed_id(plot_id)] + ([inf_did] if inf_did else [])
    lid = _mint_letter(conn, informer_cid, warn, "", origin=("player" if player_informs else "instrument"), intent="news",
                       extra={"deed_ids": ids, "plot_warning": {"plot_id": plot_id, "informer_id": informer_cid}})
    return "letter" if lid else "none"


def _expose_via_court(conn, plot_id: str, now_min: int) -> None:
    """A warned NPC ruler/spymaster/target has the plot: ONE DOOR - court_plot_outcomes.resolve_exposure (his learning, then
    dungeon.npc_ruler_counterplay's press / arrest / confront). That engine never drives a c2 plot, so for the one call the
    plot is lent to it unmarked (as execute_strike lends it for the strike)."""
    plot = plots.get_plot(conn, plot_id)
    if not plot or plot.get("state") not in plots.ACTIVE_STATES:
        return
    from db import court_plot_outcomes
    day_ord = int(now_min) // 1440
    det = _detail(plot)
    stripped = {k: v for k, v in det.items() if k != "c2_plot"}
    plots.save_detail(conn, plot_id, stripped)
    try:
        court_plot_outcomes.resolve_exposure(conn, {**plot, "detail_obj": stripped}, plots.members_of(conn, plot_id),
                                             _court_ctx(conn, plot, day_ord), day_ord)
    except Exception as exc:
        print(f"[plot_schemes] exposure skipped: {exc}")
    finally:
        cur = _detail(plots.get_plot(conn, plot_id))
        cur["c2_plot"] = True
        plots.save_detail(conn, plot_id, cur)


def send_letter_invite(conn, leader_id: str, invitee_id: str, plot_id: str, role: str, *, job: str = "", body: str = "",
                       now_min: int | None = None) -> dict:
    """An invitation LETTER (the Part B hooks make it ride). It is invisible to everyone until its seal is broken."""
    ask = eligible_asks_for_soul(conn, leader_id, invitee_id)
    if ask is None or ask["plot_id"] != plot_id or role not in ("recruit", "supporter"):
        return {"ok": False, "reason": "They are not for this scheme."}
    if role == "recruit" and job not in _job_keys(ask["kind"], ask["aim"]):
        job = "hand"
    now_i = _now(conn, now_min)
    player_sends = _is_player(conn, leader_id)
    if player_sends:
        home = court_of_soul(conn, leader_id)
        if home and home == court_of_soul(conn, invitee_id):
            return {"ok": False, "reason": ROOF_REFUSAL}         # round 4: a soul under his roof decides by the model, face to face
        if not (body or "").strip():
            return {"ok": False, "reason": "Say something in the letter."}
        if len(body.strip()) > 600:
            return {"ok": False, "reason": "The letter runs too long."}
    lid = _mint_letter(conn, leader_id, invitee_id, (body or "").strip(), origin=("player" if player_sends else "instrument"),
                       extra={"deed_ids": [begun_deed_id(plot_id)], "plot_invite_ids": [plot_id]})
    if not lid:
        return {"ok": False, "reason": "No letter can be sealed today."}
    _update_invite(conn, plot_id, invitee_id, role=role, job=job if role == "recruit" else "", via="letter", state="riding",
                   invited_min=now_i, answered_min=0, letter_id=lid, reply_letter_id="", reply_choice="", reply_deed_id="")
    return {"ok": True, "letter_id": lid}


_KNOCK_FACT = "{leader} has a proposal to put to you in confidence, concerning {target}."   # PROMPT TEXT - orchestrator owns wording


def issue_npc_invitation(conn, plot_id: str, invitee_id: str, role: str, *, job: str = "", now_min: int | None = None) -> dict:
    """Parity door: an NPC plot leader invites the player OR another NPC. Same keep: a walk-up knock for the player, an
    immediate rule-decided answer between two off-screen NPCs; another castle: a letter."""
    plot = plots.get_plot(conn, plot_id)
    if plot is None or plot.get("state") not in plots.ACTIVE_STATES:
        return {"ok": False, "reason": "plot no longer active"}
    leader_id, now_i = str(plot["leader_id"]), _now(conn, now_min)
    ask = eligible_asks_for_soul(conn, leader_id, invitee_id)
    if ask is None or ask["plot_id"] != plot_id:
        return {"ok": False, "reason": "not eligible"}
    job = job if (role == "recruit" and job in _job_keys(plot["kind"], plot["aim"])) else ("hand" if role == "recruit" else "")
    mine, theirs = court_of_soul(conn, leader_id), court_of_soul(conn, invitee_id)
    if mine and mine == theirs:
        if _is_player(conn, invitee_id):
            _update_invite(conn, plot_id, invitee_id, role=role, job=job, via="knock", state="riding", invited_min=now_i)
            try:
                from db import word
                kw = dict(facts=[_KNOCK_FACT.format(leader=word.tok(leader_id), target=word.tok(plot["target_id"]))],
                          subjects=[leader_id], origin_id=mine, scope=word.HOUSEHOLD, kind="plot_invite", bearer=leader_id,
                          at_minute=now_i, urgent=True, deed_id=begun_deed_id(plot_id))
                import inspect
                if "plot_invite_ids" in inspect.signature(word.send_word).parameters:
                    kw["plot_invite_ids"] = [plot_id]
                ev = word.send_word(conn, **kw)
            except Exception as exc:
                print(f"[plot_schemes] knock word skipped: {exc}")
                ev = None
            return {"ok": True, "via": "knock", "event": ev}
        verdict = decide_invite_offscreen(conn, plot, invitee_id, role, job, day_ord=now_i // 1440)
        res = apply_parley_verdict(conn, plot_id, leader_id, invitee_id, role, verdict, job=job, now_min=now_i, place_id=mine)
        return {**res, "via": "hall", "verdict": verdict}
    return send_letter_invite(conn, leader_id, invitee_id, plot_id, role, job=job, now_min=now_i)


def decide_invite_offscreen(conn, plot: dict, invitee_id: str, role: str, job: str = "", *, day_ord: int = 0) -> str:
    """accept | decline | report for a soul nobody plays (C2's own voiceless understudy, so the answer is the one rule a keep
    uses, not a new one). Keyed on the plot, never a die."""
    from db import plot_keep, plot_recruit
    ctx = {"plot_id": plot["id"], "recruiter_id": plot["leader_id"], "asked_id": invitee_id, "target_id": plot["target_id"],
           "kind": plot["kind"], "aim": plot["aim"], "court_id": plot.get("court_id") or ""}
    mech = plot_recruit.resolve_recruit_mechanical(conn, ctx, 0, commit=False)
    if role == "recruit":
        return {"joined": "accept", "informed": "report"}.get(str(mech.get("answer")), "decline")
    if plot_keep._resolve_support_accept(conn, plot, plot["leader_id"], invitee_id):
        return "accept"
    return "report" if float(mech.get("tell_score") or 0.0) >= 20.0 else "decline"


def answer_invitation(conn, plot_id: str, responder_id: str, choice: str, *, channel: str = "auto", reply_body: str = "",
                      now_min: int | None = None) -> dict:
    """join | back | refuse | report to an invitation that has been READ. Face to face the leader learns at once; by letter the
    reply is sealed now (the responder's deed is minted, known to him alone) and rides; IN_PLOT waits on the leader's reading."""
    plot = plots.get_plot(conn, plot_id)
    if choice not in ("join", "back", "refuse", "report"):
        return {"ok": False, "reason": "bad choice"}
    if plot is None or plot.get("state") not in plots.ACTIVE_STATES:
        return {"ok": False, "reason": "That scheme is over."}
    inv = (_detail(plot).get("invites") or {}).get(responder_id)
    if not inv or inv.get("state") != "awaiting":
        return {"ok": False, "reason": "There is nothing to answer."}
    leader, now_i = str(plot["leader_id"]), _now(conn, now_min)
    role = "recruit" if choice == "join" else ("supporter" if choice == "back" else str(inv.get("role") or "supporter"))
    if choice == "join" and inv.get("role") != "recruit":
        return {"ok": False, "reason": "Only quiet backing was asked of you."}
    job = (str(inv.get("job") or "") or "hand") if role == "recruit" else ""
    if channel == "auto":
        channel = "face" if _same_room(conn, responder_id, leader) else "letter"
    if channel == "face":
        res = apply_parley_verdict(conn, plot_id, leader, responder_id, role,
                                   {"join": "accept", "back": "accept", "refuse": "decline", "report": "report"}[choice],
                                   job=job, now_min=now_i, place_id=_room_of(conn, responder_id, None))
        return {**res, "channel": "face"}
    if choice == "report":
        _update_invite(conn, plot_id, responder_id, state="reported", reply_choice="report", answered_min=now_i)
        dispatch_plot_warning(conn, plot_id, responder_id, now_i)
        _bump_epoch()
        return {"ok": True, "channel": "letter", "state": "reported"}
    did = ""
    extra: dict = {"deed_ids": []}
    if choice in ("join", "back"):
        kind = "conspired" if role == "recruit" else "pledged"
        did = f"deed_{kind}_{plot_id}_{responder_id}"
        deeds.record(conn, kind, leader if kind == "conspired" else responder_id,
                     partner_ids=[responder_id] if kind == "conspired" else [leader], victim_id=plot["target_id"],
                     fort_id=str(plot.get("court_id") or ""), minute=now_i, ref_id=plot_id, deed_id=did, teach_doers=False)
        _learn_quiet(conn, responder_id, did, "did", now_i)
        extra["deed_ids"] = [did]
    extra["plot_reply"] = {"plot_id": plot_id, "responder_id": responder_id, "choice": choice,
                           "role": role if choice != "refuse" else "", "job": job if choice != "refuse" else "", "deed_id": did}
    rlid = _mint_letter(conn, responder_id, leader, (reply_body or "").strip()[:600],
                        origin=("player" if _is_player(conn, responder_id) else "instrument"), extra=extra)
    if not rlid:
        return {"ok": False, "reason": "No letter can be sealed today."}
    _update_invite(conn, plot_id, responder_id, state="reply_riding", reply_letter_id=rlid, reply_choice=choice,
                   reply_deed_id=did, answered_min=now_i)
    _bump_epoch()
    return {"ok": True, "channel": "letter", "state": "reply_riding", "letter_id": rlid, "deed_id": did}


def on_word_delivered(conn, plot_id: str, recipient_cid: str, now_min: int) -> None:
    """A knock invitation reached the player (the bearer walked up): it now awaits his answer."""
    plot = plots.get_plot(conn, plot_id)
    if plot is None or plot.get("state") not in plots.ACTIVE_STATES:
        return
    inv = (_detail(plot).get("invites") or {}).get(recipient_cid)
    if inv and inv.get("state") == "riding":
        _update_invite(conn, plot_id, recipient_cid, state="awaiting")
        _learn_quiet(conn, recipient_cid, begun_deed_id(plot_id), "told", now_min, source=str(plot.get("leader_id") or ""))
        _bump_epoch()


def _settle(conn, letter: dict, who: str, now_min: int) -> None:
    if not letter or not who or letter.get("recipient_cid") != who:
        return
    for pid in letter.get("plot_invite_ids") or ():
        plot = plots.get_plot(conn, pid)
        inv = ((_detail(plot).get("invites") or {}).get(who)) if plot else None
        if not plot or plot.get("state") not in plots.ACTIVE_STATES or not inv or inv.get("state") != "riding":
            continue
        _update_invite(conn, pid, who, state="awaiting")
        _learn_quiet(conn, who, begun_deed_id(pid), "letter", now_min)        # no source: the inviting leader is no informer
        if _is_player(conn, who):
            _bump_epoch()
            continue
        verdict = decide_invite_offscreen(conn, plot, who, str(inv.get("role") or "supporter"), str(inv.get("job") or ""),
                                          day_ord=now_min // 1440)
        ch = {"accept": ("join" if inv.get("role") == "recruit" else "back"), "decline": "refuse", "report": "report"}[verdict]
        answer_invitation(conn, pid, who, ch, channel="letter", now_min=now_min)
    rep = letter.get("plot_reply")
    if isinstance(rep, dict):
        _settle_reply(conn, letter, rep, who, now_min)
    warn = letter.get("plot_warning")
    if isinstance(warn, dict) and warn.get("plot_id"):
        plot = plots.get_plot(conn, str(warn["plot_id"]))
        if plot and plot.get("state") in plots.ACTIVE_STATES and not _is_player(conn, who):
            for did in letter.get("deed_ids") or ():
                _learn_quiet(conn, who, did, "letter", now_min)
            _expose_via_court(conn, plot["id"], now_min)      # his counterplay is C3's (press / arrest / confront)


def _settle_reply(conn, letter: dict, rep: dict, who: str, now_min: int) -> None:
    pid, responder = str(rep.get("plot_id") or ""), str(rep.get("responder_id") or "")
    plot = plots.get_plot(conn, pid)
    if plot is None or not responder:
        return
    did, choice = str(rep.get("deed_id") or ""), str(rep.get("choice") or "")
    inv = (_detail(plot).get("invites") or {}).get(responder) or {}
    if did:
        _learn_quiet(conn, who, did, "letter", now_min)       # the leader reads the deed; no source, so no 'informer' brand
    if plot.get("state") not in plots.ACTIVE_STATES:
        return
    if choice in ("join", "back"):
        if inv.get("state") == "withdrawn":
            return                                            # he took it back before this courier arrived
        if plots.add_member(conn, pid, responder, str(rep.get("role") or "supporter"), job=str(rep.get("job") or ""),
                            since_min=now_min, record_deed=False):
            if rep.get("role") == "recruit" and did:
                for m in plots.members_of(conn, pid):
                    if m["cid"] not in (responder, who):
                        _learn_quiet(conn, m["cid"], did, "told", now_min)
            elif rep.get("role") == "supporter":
                plots.step_plot(conn, pid, now_min, secrecy=max(0, int(plot.get("secrecy") or 0) - 4))
            _update_invite(conn, pid, responder, state="accepted")
            recalc_metrics(conn, pid)
    elif choice == "refuse":
        det = _detail(plots.get_plot(conn, pid))
        det["refused"] = list(dict.fromkeys([*(det.get("refused") or []), responder]))
        plots.save_detail(conn, pid, det)
        _update_invite(conn, pid, responder, state="refused")
    elif choice == "withdraw":
        plots.remove_member(conn, pid, responder)
        det = _detail(plots.get_plot(conn, pid))
        det.setdefault("withdrawals", {}).setdefault(responder, {})["state"] = "done"
        plots.save_detail(conn, pid, det)
        _update_invite(conn, pid, responder, state="withdrawn")
        recalc_metrics(conn, pid)
    _bump_epoch()


def on_letter_delivered(conn, letter: dict, recipient_cid: str, now_min: int) -> None:
    """NPC recipients settle here (post_engine._made_known_to); the player settles on READING (on_letter_read)."""
    if not _is_player(conn, recipient_cid):
        _settle(conn, letter, recipient_cid, int(now_min))


def on_letter_read(conn, letter: dict, reader_cid: str, now_min: int) -> None:
    if _is_player(conn, reader_cid):
        _settle(conn, letter, reader_cid, int(now_min))


def _spymaster_find_word(conn, spy: str, did: str, place: str, now_min: int):
    """The lord's own spymaster found a plot letter: his word rides the carrier door as officer_missions' investigate finds do
    (kind spymaster_find, so deeds._maybe_record_lord_informed does not brand the spymaster an informer)."""
    try:
        from db import deed_witness, word
        deed = deeds.get(conn, did)
        if not deed:
            return None
        exposed = plots.exposed_doers_of_deed(conn, deed)
        clause = deed_witness.describe(deed, conn, exposed)
        return word.send_word(conn, facts=[f"{word.tok(spy)} has found out that {clause}."], subjects=[spy] + list(exposed),
                              origin_id=place, scope=word.HOUSEHOLD, kind="spymaster_find", bearer=spy, urgent=True,
                              at_minute=now_min, deed_id=did, belief={did: "certain"})
    except Exception as exc:
        print(f"[plot_schemes] spymaster find word skipped: {exc}")
        return None


def check_plot_mail_road_hazard(conn, letter: dict, dest_place: str, now_min: int, day_ord: int, events=None) -> str:
    """'' | 'lost' | 'purloined'. Only plot mail is touched (so desk_post_probe stays as it was). A lost letter never
    makes IN_PLOT; an intercepted reply leaves IN_PLOT uncreated and teaches the READER the deed it carries."""
    if not (letter.get("plot_invite_ids") or letter.get("plot_reply") or letter.get("plot_warning")):
        return ""
    from db import post_engine
    sender, recip = str(letter.get("sender_cid") or ""), str(letter.get("recipient_cid") or "")
    loss_p = 0.02
    try:
        from db import war_engine
        if hasattr(war_engine, "place_besieged") and war_engine.place_besieged(conn, dest_place):
            loss_p = 0.20
    except Exception:
        pass
    if _h01(f"plot_mail_loss|{letter['id']}|{day_ord}") < loss_p:
        post_engine.set_state(conn, letter, "lost")
        rep = letter.get("plot_reply") or {}
        pairs = [(pid, recip) for pid in letter.get("plot_invite_ids") or ()]
        if rep.get("choice") in ("join", "back", "refuse"):
            pairs.append((str(rep.get("plot_id") or ""), sender))
        for pid, who in pairs:
            if pid and plots.get_plot(conn, pid):
                _update_invite(conn, pid, who, state="lost")
        if rep.get("choice") == "withdraw" and plots.get_plot(conn, str(rep.get("plot_id") or "")):
            wd_pid = str(rep["plot_id"])      # a lost withdrawal is never read: the sender may send another
            det = _detail(plots.get_plot(conn, wd_pid))
            if (det.get("withdrawals") or {}).get(sender):
                det["withdrawals"][sender]["state"] = "lost"
                plots.save_detail(conn, wd_pid, det)
        return "lost"
    try:
        from db import finance_engine, household_roles, officer_missions, skills
        lord = str(household_roles.lord_of_keep(conn, dest_place) or "")
        spy = str(officer_missions.seat_holder(conn, lord, "spymaster") or "") if lord else ""
        if lord and lord not in (sender, recip) and spy and spy not in (sender, recip) \
                and officer_missions.at_home_watching(finance_engine._load_state(conn) or {}, spy, day=day_ord):
            pid = str((letter.get("plot_invite_ids") or [""])[0] or (letter.get("plot_reply") or {}).get("plot_id") or "")
            plot = plots.get_plot(conn, pid) if pid else None
            secrecy = int((plot or {}).get("secrecy") if (plot or {}).get("secrecy") is not None else 50)
            p_int = max(0.02, min(0.35, 0.06 + (int(skills.skill_of(conn, spy, "intrigue") or 8) - 10) * 0.015 + (50 - secrecy) * 0.002))
            if _h01(f"plot_mail_int|{letter['id']}|{day_ord}") < p_int:
                post_engine.set_state(conn, letter, "purloined", purloined_by=spy)
                for did in letter.get("deed_ids") or ():
                    _learn_quiet(conn, spy, did, "letter", now_min)
                    if lord == spy:
                        continue
                    if _is_player(conn, lord):
                        # the player's spymaster brings his find to him as word (the carrier door): he learns it when
                        # the spymaster reaches him, never at the instant of interception; the letter stays with the spy
                        _spymaster_find_word(conn, spy, did, dest_place, now_min)
                    else:
                        _learn_quiet(conn, lord, did, "told", now_min, source=spy)
                return "purloined"
    except Exception as exc:
        print(f"[plot_schemes] interception check skipped: {exc}")
    return ""


# ------------------------------------------------------------------------------------------------ the strike
_STRIKE_FACT = "{hand} has done as the lord's plot asked against {target}: {outcome}."   # Opus text 11-01
_OUTCOME_WORDS = {"poisoned": "the poison went into the cup", "poison_failed": "the poison never reached the cup",
                  "blade_killed": "the blade found its mark", "blade_failed": "the blade missed its mark",
                  # every outcome court_plot_outcomes.resolve_strike returns (a failure is never told as success)
                  "council_dismissed": "the councillor is cast out of his seat", "council_failed": "the council would not be turned",
                  "withhold_dues": "the dues are held back", "dues_failed": "the dues could not be held back",
                  "slander_true": "the true tale is abroad", "slander_planted": "the false tale is abroad",
                  "slander_failed": "the tale found no ear", "skimmed": "the chest is being bled",
                  # C8 depose (Opus text 11-01)
                  "rising_war": "the banners are raised against them", "coup": "the seat has changed hands",
                  "coup_failed": "the seat was not taken", "ultimatum": "the council has laid its demand before them",
                  "council_yield": "the council had its way", "council_defied": "the council was defied",
                  "vassal_break": "the vassals have broken from them",
                  "skim_failed": "the hand was nearly caught at the tallies and took nothing",
                  "abandoned": "it could not be carried out and has been dropped"}


def _insiders(conn, plot: dict, members: list[dict]) -> list[dict]:
    court = str(plot.get("court_id") or "")
    out = []
    for m in members:
        if m.get("role") == "recruit" and m.get("cid") and _alive(conn, m["cid"]) and court_of_soul(conn, m["cid"]) == court:
            out.append(m)
    return out


def can_strike(conn, actor_id: str, plot_id: str, *, now_min: int | None = None, locations: dict | None = None) -> dict:
    plot = plots.get_plot(conn, plot_id)
    if not plot or plot.get("leader_id") != actor_id:
        return {"ok": False, "reason": "That is not your scheme."}
    if plot.get("state") not in plots.ACTIVE_STATES:
        return {"ok": False, "reason": "That scheme is over."}
    now_i = _now(conn, now_min)
    if plot.get("state") == "brewing":
        if now_i < int(plot.get("ripe_min") or 0):
            return {"ok": False, "reason": "The scheme is not yet ripe."}
        plots.step_plot(conn, plot_id, now_i)               # idempotent ripening; plot_leaks does the same each day
        plot = plots.get_plot(conn, plot_id)
    if not _alive(conn, str(plot.get("target_id") or "")):
        return {"ok": False, "reason": "Your quarry is beyond you."}
    members = plots.members_of(conn, plot_id)
    court = str(plot.get("court_id") or "")
    skim = (plot.get("kind"), plot.get("aim")) == ("undermine", "skim")
    if skim and court and court_of_soul(conn, actor_id) == court:
        # plot_strike (C2's five keep aims) has no skim; the tallies are bled through court_plot_outcomes' own
        # _strike_skim, the leader's own hand being the hand when he stands in the keep
        return {"ok": True, "reason": "", "mode": "remote", "hand_cid": actor_id, "present": True}
    if court and court_of_soul(conn, actor_id) == court and _is_c2(plot) and not skim:
        from db import plot_strike
        ok, why = plot_strike.can_strike_now(conn, court, plot, members, locations, actor_id, now_i)
        return {"ok": bool(ok), "reason": "" if ok else why, "mode": "keep", "why": why}
    if (plot.get("kind"), plot.get("aim")) == ("undermine", "council"):
        seated = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": str(plot.get("target_id") or "")})
        if not (seated and seated[0]):
            # a landed ruler sits on no council of his own: his board is only swayed from within his walls (council_bloc)
            return {"ok": False, "reason": "Their board can only be turned from within their walls.", "mode": "remote"}
    if plot.get("kind") == "depose":
        # C8: a depose plot is struck by plot_depose (war, council, coup) - the leader's word needs no hand in the walls
        return {"ok": True, "reason": "", "mode": "remote", "hand_cid": actor_id}
    hands = _insiders(conn, plot, members)
    if not hands:
        return {"ok": False, "reason": "You must be within their walls, or have a sworn hand inside them.", "mode": "remote"}
    return {"ok": True, "reason": "", "mode": "remote", "hand_cid": str(hands[0]["cid"])}


def _is_c2(plot: dict) -> bool:
    return bool(_detail(plot).get("c2_plot"))


def _court_ctx(conn, plot: dict, day_ord: int) -> dict:
    court = str(plot.get("court_id") or "")
    ctx = {"court_id": court, "county_id": "", "ruler_cid": "", "ruler_top_tid": "", "watch": 0}
    try:
        from db import household_roles, justice_engine, officer_missions, skills
        ruler = str(household_roles.lord_of_keep(conn, court) or "")
        ctx["ruler_cid"] = ruler
        from db import lieges
        ctx["ruler_top_tid"] = str(lieges.top_title(conn, str(plot.get("target_id") or "") or ruler)
                                   or lieges.top_title(conn, ruler) or "")
        ctx["county_id"] = str(justice_engine.county_of(conn, court) or "")
        spy = str(officer_missions.seat_holder(conn, ruler, "spymaster") or "") if ruler else ""
        member_ids = {m["cid"] for m in plots.members_of(conn, plot["id"])}
        watch = int(skills.skill_of(conn, str(plot.get("target_id") or ""), "intrigue") or 8) * 65 // 100
        if spy and spy not in member_ids:
            from db import finance_engine
            if officer_missions.at_home_watching(finance_engine._load_state(conn) or {}, spy, day=day_ord):
                watch = int(int(skills.skill_of(conn, spy, "intrigue") or 8) * 1.15)
        ctx["watch"] = watch
    except Exception as exc:
        print(f"[plot_schemes] court ctx partial: {exc}")
    return ctx


def execute_strike(conn, actor_id: str, plot_id: str, *, now_min: int | None = None, locations: dict | None = None,
                   events_out: list | None = None) -> dict:
    """Strike when ripe. In the target's keep: plot_strike.strike_plot (door law, night ambush, the lot). Elsewhere: through
    a sworn insider living at the target's castle, court_plot_outcomes.resolve_strike; the outcome rides back to the leader
    as word at the speed of word (he is taught nothing at once)."""
    gate = can_strike(conn, actor_id, plot_id, now_min=now_min, locations=locations)
    if not gate["ok"]:
        return gate
    now_i = _now(conn, now_min)
    plot = plots.get_plot(conn, plot_id)
    court = str(plot.get("court_id") or "")
    if gate.get("mode") == "keep":
        from db import plot_strike
        res = plot_strike.strike_plot(conn, court, plot_id, now_i, locations=locations, player_id=_player(conn), events_out=events_out)
        if res.get("ok") and str(res.get("outcome") or "") != "armed_night":    # a refused or merely-armed strike is no strike
            _record_strike(conn, plot_id, actor_id, str(res.get("outcome") or ""), now_i)
        _bump_epoch()
        return {**res, "mode": "keep"}
    from db import court_plot_outcomes
    day_ord = now_i // 1440
    members = plots.members_of(conn, plot_id)
    det = _detail(plot)
    stripped = {k: v for k, v in det.items() if k != "c2_plot"}
    # court_plot_outcomes never drives a c2 plot; for the one call it answers, the plot is lent to it unmarked
    plots.save_detail(conn, plot_id, stripped)
    try:
        res = court_plot_outcomes.resolve_strike(conn, {**plot, "detail_obj": stripped}, members,
                                                  _court_ctx(conn, plot, day_ord), day_ord)
    finally:
        cur = _detail(plots.get_plot(conn, plot_id))
        cur["c2_plot"] = True
        plots.save_detail(conn, plot_id, cur)
    present = bool(gate.get("present"))        # the leader's own hand, standing in the keep: he sees it at once
    abandoned = (not res.get("ok")) and str(res.get("state") or "") == "abandoned"
    if not res.get("ok") and not (abandoned and not present):
        return {"ok": False, "reason": str(res.get("reason") or "deferred"), "mode": "remote", "deferred": bool(res.get("deferred"))}
    hand = str(res.get("poisoner_cid") or (res.get("attackers") or [gate.get("hand_cid", "")])[0] or gate.get("hand_cid", ""))
    outcome = "abandoned" if abandoned else str(res.get("outcome") or "")
    word_ev = _send_outcome_word(conn, plot, hand, outcome, now_i) if (_is_player(conn, actor_id) and not present) else None
    _record_strike(conn, plot_id, hand, outcome, now_i, deed_id=str(res.get("deed_id") or ""), word_ev=str(word_ev or ""))
    _bump_epoch()
    if word_ev:     # speed of word: the hand's account rides back; the leader is told nothing at once
        return {"ok": True, "mode": "remote", "hand_cid": hand, "word": True}
    return {"ok": True, "mode": "remote", "outcome": outcome, "state": str(res.get("state") or ""),
            "hand_cid": hand, "word": False, "exposed": bool(res.get("exposed"))}


def _record_strike(conn, plot_id: str, hand: str, outcome: str, now_i: int, deed_id: str = "", word_ev: str = "") -> None:
    det = _detail(plots.get_plot(conn, plot_id))
    det["strike"] = {"struck_min": now_i, "hand_cid": hand, "outcome": outcome, "deed_id": deed_id}
    if word_ev:
        det["strike"]["word_ev"] = word_ev
    plots.save_detail(conn, plot_id, det)


def outcome_awaits_word(conn, plot: dict) -> bool:
    """True while a remote strike's account (the hand's word) has not yet reached the leader: the plot is his to see only as
    'struck, word awaited' until then."""
    ev = str((_detail(plot).get("strike") or {}).get("word_ev") or "")
    if not ev:
        return False
    try:
        from db import word
        w = (word._load(conn, ev) or {}).get("word") or {}
        return str(w.get("state") or "") != "delivered"
    except Exception:
        return False


def _send_outcome_word(conn, plot: dict, hand: str, outcome: str, now_i: int):
    try:
        from db import word
        said = _OUTCOME_WORDS.get(outcome) or ("it failed" if outcome.endswith("failed") else "it was carried through")
        return word.send_word(conn, facts=[_STRIKE_FACT.format(hand=word.tok(hand), target=word.tok(plot["target_id"]),
                                                             outcome=said)],
                              subjects=[hand, plot["target_id"]], origin_id=str(plot.get("court_id") or ""), scope="far",
                              kind="plot_outcome", sender=hand, at_minute=now_i, urgent=True)
    except Exception as exc:
        print(f"[plot_schemes] outcome word skipped: {exc}")
        return None


# ------------------------------------------------------------------------------------------------ the daily pass
def ensure_schema(conn) -> None:
    """The day cursor (GameState.plot_schemes_day). DDL: never inside a transaction. Part D should also list it in
    schema.ensure_migrations for old worlds; this adds it idempotently otherwise."""
    if conn is None or conn.__dict__.get("_sov_ddl_plot_schemes"):
        return
    try:
        conn.execute("ALTER TABLE GameState ADD plot_schemes_day INT64 DEFAULT 0")
    except Exception:
        pass
    conn.__dict__["_sov_ddl_plot_schemes"] = True


def seed_state(conn, day_ord: int) -> None:
    ensure_schema(conn)
    conn.execute("MATCH (g:GameState) SET g.plot_schemes_day = $d", {"d": int(day_ord)})


def daily_pass(conn, day_ord: int, events: list | None = None) -> dict:
    """Replay each missed day (cursor GameState.plot_schemes_day, 120 days at most): lapse stale invitations; each weekly
    day an NPC-led plot that needs hands may invite the PLAYER (NPC-NPC recruiting is C2/C4's own and is not repeated here).
    Steps no plot: ripening and leaking of a player's plot are plot_leaks' (the c2 mark)."""
    ensure_schema(conn)
    stats = {"days": 0, "lapsed": 0, "invited": 0}
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.plot_schemes_day, 0)")
    if row is None:
        return stats
    last, today = int(row[0] or 0), int(day_ord)
    if last >= today:
        return stats
    start = max(last + 1, today - 119) if last > 0 else today
    for d in range(start, today + 1):
        try:
            stats["lapsed"] += _lapse_pass(conn, d)
            if d % 7 == 0:
                stats["invited"] += _weekly_invites(conn, d)
        except Exception as exc:
            import traceback
            print(f"[plot_schemes] day {d} skipped: {exc}")
            traceback.print_exc()
        conn.execute("MATCH (g:GameState) SET g.plot_schemes_day = $d", {"d": d})
        stats["days"] += 1
    return stats


def _active_rows(conn, states) -> list[dict]:
    return [plots._row_to_plot(r) for r in _rows(
        conn, f"MATCH (p:PlotNode) WHERE p.state IN $s RETURN {plots._PLOT_COLS} ORDER BY p.started_min ASC, p.id ASC",
        {"s": list(states)})]


def _lapse_pass(conn, day: int) -> int:
    """One batched read of every plot with an open invitation; lapse the stale and those of a finished plot."""
    n = 0
    for p in _active_rows(conn, plots.ALL_STATES):
        det = _detail(p)
        inv = det.get("invites") or {}
        if not any(e.get("state") in ("riding", "awaiting") for e in inv.values()):
            continue
        live = p.get("state") in plots.ACTIVE_STATES
        changed = False
        for ent in inv.values():
            st = ent.get("state")
            age = day - int(ent.get("invited_min") or 0) // 1440
            if (st == "awaiting" and (not live or age >= LAPSE_AWAITING_DAYS)) or (st == "riding" and (not live or age >= LAPSE_RIDING_DAYS)):
                if st == "riding":
                    _retire_unwritten(conn, ent)
                ent["state"], n, changed = "lapsed", n + 1, True
        if changed:
            plots.save_detail(conn, p["id"], det)
    if n:
        _bump_epoch()
    return n


def _weekly_invites(conn, day: int) -> int:
    pid = _player(conn)
    if not pid or not _alive(conn, pid):
        return 0
    cands = [p for p in _active_rows(conn, plots.ACTIVE_STATES)
             if p["leader_id"] not in ("", pid) and p["target_id"] not in ("", pid) and not is_c5_plot(p)
             and ((_detail(p).get("c2_plot") or _detail(p).get("c4_plot")))]
    if not cands:
        return 0
    members = plots.members_bulk(conn, [p["id"] for p in cands])
    from db import lieges
    my_liege = str(lieges.liege_of(conn, pid) or "")
    rows = _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.council_of, '') ORDER BY c.id ASC",
                 {"ids": sorted({p["target_id"] for p in cands})})
    council_of = {str(r[0]): str(r[1]) for r in rows}
    n = 0
    for p in cands:
        if any(m["cid"] == pid for m in members.get(p["id"], ())):
            continue
        if pid in (_detail(p).get("invites") or {}):
            continue                                            # asked once; a plot never pesters
        tgt = p["target_id"]
        leverage = (council_of.get(tgt) == pid or tgt == my_liege or str(lieges.liege_of(conn, tgt) or "") == pid
                    or bool(_one(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) RETURN a.id ORDER BY a.id ASC LIMIT 1",
                                 {"a": pid, "b": tgt})))
        if not leverage or _h01(f"plot_inv_wk|{p['id']}|{day}") >= WEEKLY_INVITE_P:
            continue
        if not (_edge_exists(conn, p["leader_id"], pid)):
            continue                                            # the leader must know him
        res = issue_npc_invitation(conn, p["id"], pid, "supporter", now_min=day * 1440 + 9 * 60)
        n += 1 if res.get("ok") else 0
    return n


def _edge_exists(conn, a: str, b: str) -> bool:
    return bool(_one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) RETURN x.id ORDER BY x.id ASC LIMIT 1",
                     {"a": a, "b": b}))


# ------------------------------------------------------------------------------------------------ views (fog-strict)
def _plot_ref(conn, viewer: str, p: dict) -> dict:
    key = (p.get("kind"), p.get("aim"))
    return {"id": p["id"], "kind": p.get("kind"), "aim": p.get("aim"), "aim_label": AIM_LABELS.get(key, ""),
            "state": p.get("state"), "target": _name_card(conn, viewer, str(p.get("target_id") or "")),
            "court": {"id": p.get("court_id") or ""}}


def _known_members(conn, viewer: str, p: dict, deed_ids) -> list[dict]:
    """Only souls whose plot deeds the viewer holds - never plots.members_of raw."""
    pid, out, seen = p["id"], [], set()
    roles = {m["cid"]: m for m in plots.members_of(conn, pid)}
    for did in deed_ids:
        if did == begun_deed_id(pid):
            cid, role = str(p.get("leader_id") or ""), "leader"
        elif did.startswith(f"deed_conspired_{pid}_"):
            cid, role = did[len(f"deed_conspired_{pid}_"):], "recruit"
        elif did.startswith(f"deed_pledged_{pid}_"):
            cid, role = did[len(f"deed_pledged_{pid}_"):], "supporter"
        else:
            continue
        if cid and cid not in seen:
            seen.add(cid)
            out.append({**_name_card(conn, viewer, cid), "cid": cid, "role": role, "job": (roles.get(cid) or {}).get("job", "")})
    return out


def letter_invite_cards(conn, letter: dict, viewer_id: str) -> list[dict]:
    """Chip cards for a READ plot letter (never call this for an unread one)."""
    if not letter or letter.get("recipient_cid") != viewer_id:
        return []
    cards = []
    for pid in letter.get("plot_invite_ids") or ():
        plot = plots.get_plot(conn, pid)
        inv = ((_detail(plot).get("invites") or {}).get(viewer_id)) if plot else None
        if not plot or not inv or inv.get("state") not in ("awaiting", "reply_riding"):
            continue
        role = str(inv.get("role") or "supporter")
        label = dict(JOBS_FOR_AIM.get((plot["kind"], plot["aim"]), ())).get(str(inv.get("job") or ""), "")
        if inv["state"] == "awaiting" and plot.get("state") in plots.ACTIVE_STATES:
            choices = ([{"id": "join", "label": "Join", "enabled": True, "why_not": ""}] if role == "recruit" else []) + [
                {"id": "back", "label": "Back it", "enabled": True, "why_not": ""},
                {"id": "refuse", "label": "Refuse", "enabled": True, "why_not": ""},
                {"id": "report", "label": "Inform on them", "enabled": True, "why_not": ""}]
        else:
            choices = []
        cards.append({"plot_id": pid, "leader": _name_card(conn, viewer_id, str(plot["leader_id"])),
                      "target": _name_card(conn, viewer_id, str(plot["target_id"])), "kind": plot["kind"], "aim": plot["aim"],
                      "aim_label": AIM_LABELS.get((plot["kind"], plot["aim"]), ""), "offered_role": role,
                      "offered_job": str(inv.get("job") or ""), "offered_job_label": label, "state": inv["state"], "choices": choices})
    return cards


def book_payload(conn, viewer_id: str, locations: dict | None = None) -> dict:
    """The Intrigue Book's buckets. An inbound invitation shows only once its seal is broken ('awaiting'); a riding or
    unread one is nowhere. An uncovered plot against the viewer is in no bucket at all."""
    now_i = _now(conn)
    b: dict = {k: [] for k in ("running", "backing", "against_you", "known_elsewhere", "invitations", "ended")}
    b["leverage"] = {"secrets_held": [], "demands_on_you": []}       # C7 fills these
    mine = plots.plots_of(conn, viewer_id, active_only=False)
    for p in mine:
        role = p.get("my_role")
        # the leader's strike is under way ('struck' is neither active nor ended) or its account is still on the road:
        # he sees a scheme he has loosed and is waiting to hear of (speed of word)
        loosed = role == "leader" and (p["state"] == "struck" or (p["state"] in plots.TERMINAL_STATES and outcome_awaits_word(conn, p)))
        if p["state"] not in plots.ACTIVE_STATES and not loosed:
            if p["state"] in plots.TERMINAL_STATES:
                b["ended"].append({**_plot_ref(conn, viewer_id, p), "my_role": role})
            continue
        if role == "leader":
            det, mem = _detail(p), plots.members_of(conn, p["id"])
            guard = guard_of_target(conn, p["target_id"])
            if p.get("kind") == "depose":     # C8: the odds a depose plot shows come from its own engine (strength AND guard)
                from db import plot_depose
                strength_v, guard = plot_depose.recompute_strength(conn, p["id"])
                p = {**p, "strength": strength_v}
            gate = ({"ok": False, "reason": "The blow is struck; word of it is awaited."} if loosed
                    else can_strike(conn, viewer_id, p["id"], now_min=now_i, locations=locations))
            b["running"].append({**_plot_ref(conn, viewer_id, p), **({"state": "struck"} if loosed else {}), "odds_band": odds_band(int(p.get("strength") or 0), guard),
                                 "secrecy_band": secrecy_band(int(p.get("secrecy") or 0)), "ripeness": ripeness_view(p, now_i),
                                 "members": [{**_name_card(conn, viewer_id, m["cid"]), "cid": m["cid"], "role": m["role"], "job": m["job"]} for m in mem],
                                 "pending_invites": [{**_name_card(conn, viewer_id, c), "cid": c, "role": e.get("role"), "via": e.get("via"),
                                                      "state": e.get("state")} for c, e in sorted((det.get("invites") or {}).items())
                                                     if e.get("state") in ("riding", "awaiting", "reply_riding")],
                                 "can_strike": bool(gate.get("ok")), "strike_why_not": "" if gate.get("ok") else str(gate.get("reason") or ""),
                                 "can_abandon": not loosed})
        else:
            riding = ((_detail(p).get("withdrawals") or {}).get(viewer_id) or {}).get("state") == "riding"
            b["backing"].append({**_plot_ref(conn, viewer_id, p), "my_role": role, "my_job": p.get("my_job"),
                                 "membership_state": "withdrawal_riding" if riding else "member",
                                 "leader": _name_card(conn, viewer_id, str(p["leader_id"])), "can_withdraw": not riding})
    for p in plots.plots_known_by(conn, viewer_id, active_only=True):
        if p.get("my_role"):
            continue
        ref = {**_plot_ref(conn, viewer_id, p), "known_members": _known_members(conn, viewer_id, p, p.get("deed_ids") or ()),
               "deed_ids": list(p.get("deed_ids") or ())}
        (b["against_you"] if p.get("target_id") == viewer_id else b["known_elsewhere"]).append(ref)
    for p in _active_rows(conn, plots.ACTIVE_STATES):
        inv = (_detail(p).get("invites") or {}).get(viewer_id)
        if not inv:
            continue
        if inv.get("state") == "awaiting":
            b["invitations"].append({"plot_id": p["id"], "matter_id": f"plot_invite:{p['id']}", "kind": p["kind"], "aim": p["aim"],
                                     "aim_label": AIM_LABELS.get((p["kind"], p["aim"]), ""), "leader": _name_card(conn, viewer_id, p["leader_id"]),
                                     "target": _name_card(conn, viewer_id, p["target_id"]), "offered_role": inv.get("role"),
                                     "offered_job": inv.get("job"), "via": inv.get("via"), "letter_id": inv.get("letter_id", "")})
        elif inv.get("state") == "reply_riding" and inv.get("reply_choice") in ("join", "back"):     # a refusal rides, but backs nothing
            b["backing"].append({**_plot_ref(conn, viewer_id, p), "my_role": ("recruit" if inv.get("reply_choice") == "join" else "supporter"),
                                 "membership_state": "reply_riding",
                                 "leader": _name_card(conn, viewer_id, p["leader_id"]),
                                 "can_withdraw": ((_detail(p).get("withdrawals") or {}).get(viewer_id) or {}).get("state") != "riding"})
    spy = ""
    try:
        from db import officer_missions, skills
        spy = str(officer_missions.seat_holder(conn, viewer_id, "spymaster") or "")
        spies = {"spymaster": ({**_name_card(conn, viewer_id, spy), "skill_word": skills.skill_word("intrigue", int(skills.skill_of(conn, spy, "intrigue") or 8))}
                               if spy else None), "agents": [], "informers": []}
    except Exception:
        spies = {"spymaster": None, "agents": [], "informers": []}
    return {"ok": True, "buckets": b, "spies": spies}


def target_intrigue_view(conn, viewer_id: str, target_id: str) -> dict:
    busy = next((p["id"] for p in plots.plots_of(conn, viewer_id, roles=("leader",), active_only=False)
                 if p.get("state") in plots.ACTIVE_STATES or p.get("state") == "struck"), None)    # as _busy_leader reads it
    options = plot_options_for_target(conn, viewer_id, target_id)
    rec = None
    ask = eligible_asks_for_soul(conn, viewer_id, target_id)
    if ask is not None:
        home = court_of_soul(conn, viewer_id)
        rec = {**ask, "can_invite_by_letter": not (home and home == court_of_soul(conn, target_id))}
    return {"ok": True, "target_id": target_id, "can_start": busy is None and any(o["ok"] for o in options),
            "busy_plot_id": busy, "options": options, "recruiting_for": rec,
            "active_plots": [],
            # C8 UI: the depose group is shown (closed, with its why) only for a soul who holds a seat
            "holds_seat": _holds_title(conn, target_id)}


def known_plots_at_court(conn, viewer_id: str, title_id: str, holder_id, sv=None) -> list[dict]:
    court = court_of_soul(conn, holder_id) if holder_id else ""
    out = []
    for p in plots.plots_known_by(conn, viewer_id, active_only=True, include_led=True):
        if court and str(p.get("court_id") or "") == court:
            out.append({**_plot_ref(conn, viewer_id, p), "known_members": _known_members(conn, viewer_id, p, p.get("deed_ids") or ())})
    return out


def dossier_intrigue_badges(conn, viewer_id: str, subject_id: str) -> dict | None:
    led = plots.plots_of(conn, viewer_id, roles=("leader",), active_only=True)
    mem = []
    for p in plots.plots_of(conn, subject_id, active_only=True):
        if not any(m["cid"] == viewer_id for m in plots.members_of(conn, p["id"])):
            continue
        # fog: the leader knows his ring; any other member sees only the leader and the members whose deed he KNOWS
        if viewer_id != p["leader_id"] and subject_id != p["leader_id"]:
            seen = {c for did in (f"deed_conspired_{p['id']}_{subject_id}", f"deed_pledged_{p['id']}_{subject_id}")
                    for c, _via, _pr in deeds.knowers(conn, did)}
            if viewer_id not in seen:
                continue
        mem.append(p["id"])
    targeted = [p["id"] for p in led if p["target_id"] == subject_id]
    if not mem and not targeted:
        return None
    return {"in_my_plots": mem, "targeted_by_my_plot": targeted[0] if targeted else ""}
