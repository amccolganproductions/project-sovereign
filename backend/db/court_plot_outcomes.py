"""C4 Part 2 - what an off-screen court plot DOES when it strikes, and what follows when it is found out.

Called by court_plots (Part 1) for plots in courts the player is not in. Every outcome goes through the
engine the player's realm uses, never a second rule:

  kill/poison        conditions.add (the treatable poison C1 made; the court physician's chance is
                     conditions.treat, run daily by court_plots._daily_offscreen_poison_care)
  kill/blade         fight.quick (death_engine.kill, succession and the tie-gated death word come with it)
  undermine/council  council_engine.dismiss_officer (+ appoint of the plotter when he qualifies)
  undermine/dues     the plot_withheld_dues store C2 built (plot_strike.sync_withheld_dues_state), ruling c4.0 A
  undermine/slander  a true shameful deed told to court talkers, else a planted rumour + the slander deed
  undermine/skim     purse.transfer from the title chest (coin conserved)
  exposure           the ruler LEARNS the plot deeds and dungeon.npc_ruler_counterplay decides press or arrest

Speed of Word: no HUD or journal line is ever written for a stranger. `events_out` is accepted for the
interface but never fed - fight.quick gets a private list. A non-lethal plot against the player reaches him
only by word (plot_strike._send_word_safe: a bearer, a letter), at the speed of word.
A c2 plot (the player's keep, LLM-decided) is never driven from here.
"""
from __future__ import annotations

import json

from db import (arms, conditions, council_engine, deeds, dungeon, finance_engine, fight, justice_engine,
                lieges, officer_missions, plot_strike, plots, purse, roster, rumours, temperament)
from db.off_screen_engine import h01

C4_MARK = "c4_plot"
_LIE_TRAITS = frozenset({"Deceitful", "Schemer", "Arbitrary"})
_BOLD_TRAITS = frozenset({"Brave", "Murderer", "Wrathful"})
_TALK_KINDS = ("intimacy", "theft", "embezzlement", "murder", "poison", "bribery", "perjury", "usury", "concealment")

_rows, _one = plots._rows, plots._one


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _edge(strength: int, watch: int, base: float, per: float, lo: float, hi: float) -> float:
    return _clamp(base + (int(strength) - int(watch)) / per, lo, hi)


def _is_player(conn, cid: str) -> bool:
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": str(cid)}) if cid else None
    return bool(row and "Player" in (row[0] or []))


def _live(conn, members: list[dict], roles, day_ord: int) -> list[dict]:
    """Members of `roles` who are alive, not the player and not in a cell, leader first (members' own order)."""
    cand = [m for m in (members or []) if m.get("cid") and m.get("role") in roles]
    ids = [str(m["cid"]) for m in cand]
    jailed = plot_strike._imprisoned_set(conn, ids, int(day_ord)) if ids else set()
    return [m for m in cand if str(m["cid"]) not in jailed and plot_strike._is_alive(conn, str(m["cid"]))
            and not _is_player(conn, str(m["cid"]))]


def _merge_detail(conn, pid: str, **kw) -> None:
    """Fold keys into the plot's detail (re-read: the caller's dict may be stale), compact, never a big blob."""
    cur = plots.get_plot(conn, pid)
    if not cur:
        return
    det = dict(cur.get("detail_obj") or {})
    det.update(kw)
    plots.save_detail(conn, pid, det)


def _finish(conn, pid: str, state: str, minute: int, **detail) -> None:
    if detail:
        _merge_detail(conn, pid, **detail)
    plots.set_state(conn, pid, state, now_min=int(minute))


def _bump_opinion(conn, frm: str, to: str, delta: int) -> None:
    if not frm or not to or frm == to or _is_player(conn, frm):
        return
    try:
        from db import drama_engine
        drama_engine._bump_edge(conn, frm, to, "OPINION_OF", int(delta))
    except Exception as exc:
        print(f"[court_plot] opinion bump skipped: {exc}")


def _talkers(conn, court_id: str, exclude: set, day_ord: int, pid: str, n_lo: int, n_hi: int) -> list[str]:
    """Living adults housed in the court, not in the plot, not the player - the talk a rumour starts in.
    Only the court's own roster: an off-screen plot never reaches into strangers elsewhere."""
    pool: list[str] = []
    if court_id:
        for rec in roster.fort_roster(conn, court_id, include_dead=False, deep=True):
            c = str(rec.get("id") or "")
            if c and c not in exclude and (plot_strike._char_info(conn, c) or {}).get("adult") \
                    and not _is_player(conn, c):
                pool.append(c)
    pool = sorted(set(pool), key=lambda c: (h01(f"cplot_talk|{pid}|{day_ord}|{c}"), c))
    want = n_lo + int(h01(f"cplot_talkn|{pid}|{day_ord}") * (n_hi - n_lo + 1))
    return pool[:min(want, n_hi)]


# --------------------------------------------------------------------------------------------------
# STRIKE
# --------------------------------------------------------------------------------------------------

def resolve_strike(conn, plot: dict, members: list[dict], court_ctx: dict, day_ord: int,
                   events_out: list | None = None) -> dict:
    """A ripe court plot strikes. Returns {"ok", "outcome", "state", "plot_id", ...}; `ok` False with
    `deferred` True means nothing happened and the plot stays as it was (Part 1 may try again later).
    `events_out` is deliberately untouched (no line for a stranger's doings)."""
    pid, kind, aim = str(plot["id"]), str(plot["kind"]), str(plot["aim"])
    leader_id, target_id = str(plot["leader_id"]), str(plot["target_id"])
    court_id, day_ord = str(plot.get("court_id") or court_ctx.get("court_id") or ""), int(day_ord)
    ruler_cid = str(court_ctx.get("ruler_cid") or "")
    strength, watch = int(plot.get("strength") or 0), int(court_ctx.get("watch") or 0)
    strike_min = day_ord * 1440 + 21 * 60
    base = {"ok": False, "plot_id": pid, "kind": kind, "aim": aim}
    if (plot.get("detail_obj") or {}).get("c2_plot"):
        return {**base, "reason": "c2_plot", "deferred": True}
    if str(plot.get("state") or "") not in ("ripe", "brewing"):
        return {**base, "reason": "not_active", "deferred": True}
    if not target_id or not plot_strike._is_alive(conn, target_id):
        plots.set_state(conn, pid, "abandoned", now_min=strike_min)
        return {**base, "reason": "target_gone", "state": "abandoned"}
    if kind in plot_strike.NEW_KINDS:
        # C8: depose / betray are struck by their own engine (a coup or ultimatum on the player is that engine's to judge)
        return {**base, **plot_strike.strike_new_kind(conn, plot, strike_min)}
    target_is_player = _is_player(conn, target_id)
    if target_is_player and (kind, aim) not in (("undermine", "dues"), ("undermine", "slander")):
        # user ruling 11-01: nothing lethal, and nothing but dues or slander, is ever done to the player by rule
        plots.set_state(conn, pid, "abandoned", now_min=strike_min)
        return {**base, "reason": "player_barred", "state": "abandoned"}

    if (kind, aim) == ("kill", "poison"):
        return _strike_poison(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base)
    if (kind, aim) == ("kill", "blade"):
        return _strike_blade(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base)
    if (kind, aim) == ("undermine", "council"):
        return _strike_council(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base)
    if (kind, aim) == ("undermine", "dues"):
        return _strike_dues(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base)
    if (kind, aim) == ("undermine", "slander"):
        return _strike_slander(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base)
    if (kind, aim) == ("undermine", "skim"):
        return _strike_skim(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base)
    return {**base, "reason": "unsupported_plot", "deferred": True}


def _expose_tail(conn, plot, members, court_ctx, day_ord, **kw) -> dict:
    return resolve_exposure(conn, plot, members, court_ctx, day_ord, after_strike=True, **kw)


def _strike_poison(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base) -> dict:
    pid, leader_id, target_id = base["plot_id"], str(plot["leader_id"]), str(plot["target_id"])
    court_id = str(plot.get("court_id") or "")
    active = _live(conn, members, ("leader", "recruit"), day_ord)
    if not active:
        plots.set_state(conn, pid, "abandoned", now_min=strike_min)
        return {**base, "reason": "no_hand", "state": "abandoned"}
    if plot_strike._is_poisoned(conn, target_id):
        return {**base, "reason": "already_poisoned", "deferred": True}
    from db import court_plots   # a recruit's job is C2's tag (food) or, on older rings, his household role (cook, butler...)
    cup_jobs = {"food", "cup", "physic"} | set(court_plots._POISON_FOOD_ROLES)
    hand = next((m for m in active if m.get("role") == "recruit" and str(m.get("job") or "") in cup_jobs), None)
    hand_cid = str((hand or {}).get("cid") or leader_id)
    if hand_cid not in {str(m["cid"]) for m in active}:
        hand_cid = str(active[0]["cid"])
    p_deliver = _edge(strength, watch, 0.45, 95.0, 0.15, 0.88)
    if h01(f"cplot_strike|{pid}|{day_ord}") >= p_deliver:
        # the cup was spilled, the taster balked, the nerve failed
        plots.set_state(conn, pid, "failed", now_min=strike_min)
        out = {**base, "ok": True, "outcome": "poison_failed", "state": "failed", "exposed": False}
        if h01(f"cplot_fail_exp|{pid}|{day_ord}") < 0.45:
            out["exposed"] = bool(_expose_tail(conn, plot, members, court_ctx, day_ord).get("ok"))
        return out
    doom_day = day_ord + 4 + int(h01(f"cplot_doom|{pid}") * 3)
    cond = conditions.add(conn, target_id, "poison", 4, strike_min, source="sickness",
                          detail="a sudden, violent sickness", by=hand_cid, hp_cost=50, doom_day=doom_day)
    partners = [str(m["cid"]) for m in active if str(m["cid"]) != hand_cid]
    did = deeds.record(conn, "poison", hand_cid, partner_ids=partners, victim_id=target_id, place_id=court_id,
                       fort_id=court_id, minute=strike_min, ref_id=pid, deed_id=f"deed_poison_{pid}", teach_doers=False)
    plot_strike._teach_plotters(conn, [str(m["cid"]) for m in active], target_id, did, strike_min)
    _finish(conn, pid, "succeeded", strike_min, poison_deed_id=str(did or ""), doom_day=int(doom_day),
            poisoner_cid=hand_cid, struck_min=strike_min)
    out = {**base, "ok": True, "outcome": "poisoned", "state": "succeeded", "poisoner_cid": hand_cid,
           "deed_id": str(did or ""), "doom_day": int(doom_day), "cond": bool(cond), "exposed": False}
    p_caught = _edge(watch, int(plot.get("secrecy") or 0), 0.22, 110.0, 0.05, 0.55)
    if h01(f"cplot_caught|{pid}|{day_ord}") < p_caught:
        out["exposed"] = bool(_expose_tail(conn, plot, members, court_ctx, day_ord).get("ok"))
    return out


def _strike_blade(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base) -> dict:
    pid, leader_id, target_id = base["plot_id"], str(plot["leader_id"]), str(plot["target_id"])
    court_id = str(plot.get("court_id") or "")
    live = {str(m["cid"]) for m in _live(conn, members, ("leader", "recruit"), day_ord)}
    attackers = [c for c in plot_strike._blade_attackers(conn, court_id, leader_id, members, None, strike_min)
                 if c in live][:2]
    attackers = [c for c in attackers if c != target_id]
    if not attackers:
        return {**base, "reason": "no_attackers", "deferred": True}
    weapons = {a: ("knife" if (w := arms.weapon_of(conn, a)) in ("fists", "bite", "") else w) for a in attackers}
    p_ambush = _edge(strength, watch, 0.42, 100.0, 0.15, 0.85)
    surprise = "a" if h01(f"cplot_ambush|{pid}|{day_ord}") < p_ambush else ""
    aims = {a: "kill" for a in attackers} | {target_id: "defend"}
    # CRITICAL ORDER: 'struck' BEFORE the fight - plots.on_character_death abandons any plot still brewing/ripe
    # when its target dies, and that would erase the outcome before it is read.
    prev_state = str(plot.get("state") or "ripe")
    plots.set_state(conn, pid, "struck", now_min=strike_min)
    try:
        # room_id "": an off-screen castle is no single room. Naming the Fortification as the room would seat every
        # resident and guard of the keep at the ambush and teach them all the murder; with no room a 1-2 man surprise
        # is the fight it should be, and exposure is governed by the seen-roll below.
        res = fight.quick(conn, attackers, [target_id], kind="steel", room_id="", now_min=strike_min,
                          aims=aims, weapons=weapons, surprise=surprise, events_out=[], locations={})   # a PRIVATE list: no HUD line
    except Exception as exc:
        res = {"ok": False, "reason": f"fight_error:{exc}"}
    if not res or not res.get("ok"):
        plots.set_state(conn, pid, prev_state, now_min=strike_min)
        return {**base, "reason": str((res or {}).get("reason") or "fight_failed"), "deferred": True}
    dead = bool(((res.get("fighters") or {}).get(target_id) or {}).get("dead")) or not plot_strike._is_alive(conn, target_id)
    out = {**base, "ok": True, "attackers": attackers, "dead": dead, "surprise": surprise, "exposed": False}
    if dead:
        _finish(conn, pid, "succeeded", strike_min, struck_min=strike_min, attackers=attackers)
        out.update(outcome="blade_killed", state="succeeded")
        seen = _edge(watch, int(plot.get("secrecy") or 0), 0.35, 100.0, 0.15, 0.75)
        if surprise == "" or h01(f"cplot_blade_seen|{pid}|{day_ord}") < seen:
            out["exposed"] = bool(_expose_tail(conn, plot, members, court_ctx, day_ord, crime_override="murder").get("ok"))
    else:
        _finish(conn, pid, "failed", strike_min, struck_min=strike_min, attackers=attackers)
        out.update(outcome="blade_failed", state="failed")
        # the target saw steel drawn against him: this is always out
        out["exposed"] = bool(_expose_tail(conn, plot, members, court_ctx, day_ord, crime_override="assault").get("ok"))
    return out


def _seat_of(conn, ruler_cid: str, cid: str) -> str:
    for s in council_engine.SEATS:
        if officer_missions.seat_holder(conn, ruler_cid, s) == cid:
            return s
    return ""


def _strike_council(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base) -> dict:
    pid, leader_id, target_id = base["plot_id"], str(plot["leader_id"]), str(plot["target_id"])
    ruler_cid = str(court_ctx.get("ruler_cid") or "")
    if not ruler_cid or _is_player(conn, ruler_cid):
        plots.set_state(conn, pid, "abandoned", now_min=strike_min)
        return {**base, "reason": "no_npc_ruler", "state": "abandoned"}
    seat = _seat_of(conn, ruler_cid, target_id)
    if not seat:
        plots.set_state(conn, pid, "abandoned", now_min=strike_min)
        return {**base, "reason": "target_holds_no_seat", "state": "abandoned"}
    if h01(f"cplot_council|{pid}|{day_ord}") >= _edge(strength, watch, 0.45, 90.0, 0.20, 0.85):
        plots.set_state(conn, pid, "failed", now_min=strike_min)
        out = {**base, "ok": True, "outcome": "council_failed", "state": "failed", "exposed": False}
        if h01(f"cplot_council_seen|{pid}|{day_ord}") < 0.35:   # the ruler sees through the intrigue
            out["exposed"] = bool(_expose_tail(conn, plot, members, court_ctx, day_ord).get("ok"))
        return out
    res = council_engine.dismiss_officer(conn, ruler_cid, seat, cid=target_id, insult=True, grace=False, day=day_ord)
    if not res.get("ok"):   # e.g. the officer is away on a matter: nothing happened, try again later
        return {**base, "reason": str(res.get("reason") or "dismiss_refused"), "deferred": True}
    out = {**base, "ok": True, "outcome": "council_dismissed", "state": "succeeded", "seat": seat,
           "seated_leader": False, "exposed": False}
    if leader_id and not _is_player(conn, leader_id) and not _seat_of(conn, ruler_cid, leader_id):
        try:   # best effort: the leader takes the seat when the ruler could seat him; else ruler_ai.council_swaps fills it
            cands = council_engine.appoint_candidates(conn, ruler_cid, seat, day=day_ord, cap=200)
            if any(c.get("cid") == leader_id and not c.get("why_not") for c in (cands.get("candidates") or ())):
                out["seated_leader"] = bool(council_engine.appoint(conn, ruler_cid, seat, leader_id, day=day_ord).get("ok"))
        except Exception as exc:
            print(f"[court_plot] leader not seated: {exc}")
    _finish(conn, pid, "succeeded", strike_min, struck_min=strike_min)
    return out


def _strike_dues(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base) -> dict:
    """Withheld dues = C2's one store: fin_state['plot_withheld_dues'][lord_top][f'title:{vassal_title}'] (ruling c4.0 A),
    synced from the plot's detail by plot_strike.sync_withheld_dues_state. The LORD is the plot's target."""
    from db import plot_keep
    pid, leader_id, lord = base["plot_id"], str(plot["leader_id"]), str(plot["target_id"])
    if h01(f"cplot_dues|{pid}|{day_ord}") >= _edge(strength, watch, 0.50, 95.0, 0.25, 0.88):
        plots.set_state(conn, pid, "failed", now_min=strike_min)
        out = {**base, "ok": True, "outcome": "dues_failed", "state": "failed", "exposed": False}
        return out
    until_day = day_ord + int(plot_keep.WITHHELD_DUES_DAYS)
    _finish(conn, pid, "succeeded", strike_min, dues_active_until_day=int(until_day), struck_min=strike_min)
    try:   # fiscal defiance: pressure on the lord's realm (a nudge risings steps back toward its own target), his regard
        top = str(lieges.top_title(conn, lord) or "")
        st = finance_engine._load_state(conn)
        rec = ((st or {}).get("pressure") or {}).get(top) if top else None
        if isinstance(rec, dict):
            rec["v"] = round(float(rec.get("v") or 0.0) + 4.0, 2)
            finance_engine._save_state(conn, st)
    except Exception as exc:
        print(f"[court_plot] dues pressure skipped: {exc}")
    _bump_opinion(conn, lord, leader_id, -15)
    try:
        plot_strike.sync_withheld_dues_state(conn, day_ord)
    except Exception as exc:
        print(f"[court_plot] withheld dues sync skipped: {exc}")
    pid_player = plot_strike._resolve_player_id(conn)
    if pid_player and lord == pid_player:   # by WORD: a bearer, a letter - never a banner
        plot_strike._send_word_safe(conn, ["{t0} has sent less than is owed of the customary dues."], [leader_id],
                                    origin_id=str(plot.get("court_id") or ""), kind="dues_shortfall",
                                    bearer=officer_missions.seat_holder(conn, pid_player, "steward"), at_minute=strike_min)
    return {**base, "ok": True, "outcome": "withhold_dues", "state": "succeeded",
            "dues_active_until_day": int(until_day), "exposed": False}


def _strike_slander(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base) -> dict:
    pid, leader_id, target_id = base["plot_id"], str(plot["leader_id"]), str(plot["target_id"])
    court_id = str(plot.get("court_id") or "")
    if h01(f"cplot_slander|{pid}|{day_ord}") >= _edge(strength, watch, 0.52, 95.0, 0.25, 0.90):
        plots.set_state(conn, pid, "failed", now_min=strike_min)
        out = {**base, "ok": True, "outcome": "slander_failed", "state": "failed", "exposed": False}
        if h01(f"cplot_slander_seen|{pid}|{day_ord}") < 0.40:
            out["exposed"] = bool(_expose_tail(conn, plot, members, court_ctx, day_ord).get("ok"))
        return out
    plotters = [str(m["cid"]) for m in _live(conn, members, ("leader", "recruit"), day_ord)]
    all_members = {str(m["cid"]) for m in members if m.get("cid")}
    # a TRUE shameful deed one of the plotters KNOWS (never an omniscient read of the target's secrets)
    best = None
    for pc in plotters:
        for d in deeds.known_by(conn, pc, limit=None):
            did = str(d.get("id") or "")
            if (did and not d.get("rumour") and not d.get("absolved") and deeds.is_shameful(d)
                    and any(c == target_id and r in ("actor", "partner") for c, r in deeds.involved(conn, did))
                    and not any(v == "moot" for _, v, _ in deeds.knowers(conn, did))):
                key = (-int(d.get("severity") or 0), -int(d.get("minute") or 0), did)
                if best is None or key < best[0]:
                    best = (key, did)
    if best:
        talkers = _talkers(conn, court_id, all_members | {target_id}, day_ord, pid, 2, 4)
        for t in talkers:
            deeds.learn(conn, t, best[1], "told", strike_min, source=leader_id, queue=False)
        _finish(conn, pid, "succeeded", strike_min, slander_deed_id=best[1], slander_true=True, struck_min=strike_min)
        return {**base, "ok": True, "outcome": "slander_true", "state": "succeeded", "deed_id": best[1],
                "talkers": talkers, "exposed": False}
    l_info = plot_strike._char_info(conn, leader_id) or {"vis": [], "hid": []}
    if int(temperament.values_of(conn, leader_id).get("honour", 0) or 0) > -15 and not ((set(l_info["vis"]) | set(l_info["hid"])) & _LIE_TRAITS):
        plots.set_state(conn, pid, "abandoned", now_min=strike_min)   # an honest man will not invent a lie
        return {**base, "reason": "honour_forbids_lie", "state": "abandoned"}
    inv = list(rumours._inventable_kinds() or ["theft", "slander", "embezzlement"])
    r_kind = inv[int(h01(f"cplot_rkind|{pid}") * len(inv)) % len(inv)]
    rid = rumours.mint(conn, r_kind, [(target_id, "actor")], origin="planted", by=leader_id,
                       minute=strike_min, place_id=court_id, fort_id=court_id)
    for pc in (plotters if rid else ()):
        deeds.learn(conn, pc, rid, "did", strike_min, feel=False, queue=False)
    talkers = _talkers(conn, court_id, all_members | {target_id}, day_ord, pid, 1, 3)
    for t in (talkers if rid else ()):
        deeds.learn(conn, t, rid, "told", strike_min, source=leader_id, queue=False)
    sdid = deeds.record(conn, "slander", leader_id, partner_ids=[c for c in plotters if c != leader_id],
                        victim_id=target_id, place_id=court_id, fort_id=court_id, minute=strike_min, ref_id=pid,
                        deed_id=f"deed_slander_{pid}", teach_doers=False)
    plot_strike._teach_plotters(conn, plotters, target_id, sdid, strike_min)
    _finish(conn, pid, "succeeded", strike_min, rumour_deed_id=str(rid or ""), slander_deed_id=str(sdid or ""),
            slander_true=False, struck_min=strike_min)
    return {**base, "ok": True, "outcome": "slander_planted", "state": "succeeded", "rumour_id": str(rid or ""),
            "deed_id": str(sdid or ""), "talkers": talkers, "exposed": False}


def _strike_skim(conn, plot, members, court_ctx, day_ord, strength, watch, strike_min, base) -> dict:
    pid, leader_id = base["plot_id"], str(plot["leader_id"])
    court_id, ruler_cid = str(plot.get("court_id") or ""), str(court_ctx.get("ruler_cid") or "")
    top_tid, county_id = str(court_ctx.get("ruler_top_tid") or ""), str(court_ctx.get("county_id") or "")
    chest = int(purse.balance(conn, ("title", top_tid))) if top_tid else 0
    if chest < 24:
        plots.set_state(conn, pid, "abandoned", now_min=strike_min)   # nothing in the chest to take
        return {**base, "reason": "chest_empty", "state": "abandoned"}
    if h01(f"cplot_skim|{pid}|{day_ord}") >= _edge(strength, watch, 0.48, 95.0, 0.20, 0.85):
        plots.set_state(conn, pid, "failed", now_min=strike_min)
        out = {**base, "ok": True, "outcome": "skim_failed", "state": "failed", "exposed": False}
        if h01(f"cplot_skim_fail_exp|{pid}|{day_ord}") < 0.50:
            out["exposed"] = bool(_expose_tail(conn, plot, members, court_ctx, day_ord, crime_override="embezzlement").get("ok"))
        return out
    take = min(max(24, int(chest * 0.08)), 360)
    moved = int(purse.transfer(conn, ("title", top_tid), ("char", leader_id), take, "shortfall in the household accounts",
                               key=f"cplot_skim_{pid}_{day_ord}", day_ord=day_ord) or 0)   # coin moves, none is made or lost
    if moved <= 0:
        return {**base, "reason": "transfer_refused", "deferred": True}
    if county_id:
        row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.blob", {"i": county_id})
        try:
            blob = json.loads(row[0]) if row and row[0] else None
            if isinstance(blob, dict):
                blob["corruption"] = int(_clamp(int(blob.get("corruption") or 0) + 8, 0, 100))
                if "corruption_x" in blob:
                    blob["corruption_x"] = round(float(_clamp(float(blob["corruption_x"]) + 8.0, 0.0, 100.0)), 2)
                conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": county_id, "b": json.dumps(blob)})
        except Exception as exc:
            print(f"[court_plot] corruption bump skipped: {exc}")
    did = deeds.record(conn, "embezzlement", leader_id, victim_id=ruler_cid, place_id=court_id, fort_id=court_id,
                       minute=strike_min, ref_id=pid, deed_id=f"deed_skim_{pid}")
    _finish(conn, pid, "succeeded", strike_min, skim_deed_id=str(did or ""), skimmed=moved, struck_min=strike_min)
    out = {**base, "ok": True, "outcome": "skimmed", "state": "succeeded", "skimmed": moved,
           "deed_id": str(did or ""), "exposed": False}
    if h01(f"cplot_skim_audit|{pid}|{day_ord}") < 0.20:   # the audit catches it
        out["exposed"] = bool(_expose_tail(conn, plot, members, court_ctx, day_ord, crime_override="embezzlement").get("ok"))
    return out


# --------------------------------------------------------------------------------------------------
# EXPOSURE
# --------------------------------------------------------------------------------------------------

def resolve_exposure(conn, plot: dict, members: list[dict], court_ctx: dict, day_ord: int,
                     informer_cid: str = "", after_strike: bool = False, crime_override: str = "",
                     events_out: list | None = None) -> dict:
    """The plot is found out. The ruler LEARNS its deeds (leader's beginning, each recruit's pact, a supporter's
    pledge only on a roll - backers have partial deniability) and dungeon.npc_ruler_counterplay decides, by its
    own keyed rule, whether he presses a charge, seizes the man, or only confronts. No second rule is made here.
    Where the player holds the court's soke, the charge goes to HIS docket (justice_engine.mint_case) instead.
    A plot against the player teaches him nothing: he is not taught by a rule, only by word."""
    pid, court_id, day_ord = str(plot["id"]), str(plot.get("court_id") or court_ctx.get("court_id") or ""), int(day_ord)
    ruler_cid, target_id = str(court_ctx.get("ruler_cid") or ""), str(plot.get("target_id") or "")
    # a found-out plot is found in the afternoon; one that struck at 21:00 is found after the blow, never before it
    exp_min = day_ord * 1440 + ((21 * 60 + 15) if after_strike else (15 * 60))
    if ruler_cid and not plot_strike._is_alive(conn, ruler_cid):
        # the strike killed the court's ruler: the successor who now holds the court is the one who learns and answers
        try:
            from db import household_roles
            ruler_cid = str(household_roles.lord_of_keep(conn, court_id) or "")
        except Exception:
            ruler_cid = ""
    out = {"ok": True, "plot_id": pid, "learned": [], "acted": [], "cases": []}
    cur = plots.get_plot(conn, pid)
    if not cur:
        return {"ok": False, "plot_id": pid, "reason": "no_plot"}
    if (cur.get("detail_obj") or {}).get("c2_plot"):
        return {"ok": False, "plot_id": pid, "reason": "c2_plot"}
    prior_state = str(cur.get("state") or "")
    if after_strike:
        _merge_detail(conn, pid, exposed_day=day_ord)   # succeeded/failed stays: the deed is done, and now known
    else:
        det = dict(cur.get("detail_obj") or {})
        det["exposed_day"] = day_ord
        plots._expose_plot(conn, cur, det, exp_min)      # secrecy 0, state 'exposed', its beats stale
    if informer_cid:
        plots.record_informed(conn, pid, str(informer_cid), ruler_cid or target_id, minute=exp_min, place_id=court_id)

    # which deeds the ruler learns: the ring's, outer-most only by roll
    mem = [m for m in (members or plots.members_of(conn, pid)) if m.get("cid")]
    deed_ids = [f"deed_plot_begun_{pid}"]
    for m in mem:
        c, role = str(m["cid"]), m.get("role")
        if role == "recruit":
            deed_ids.append(f"deed_conspired_{pid}_{c}")
        elif role == "supporter" and h01(f"cplot_sup_exp|{pid}|{c}") < 0.50:
            deed_ids.append(f"deed_pledged_{pid}_{c}")
    deed_ids = [d for d in deed_ids if deeds.get(conn, d) is not None]
    strike_deed = str((cur.get("detail_obj") or {}).get("poison_deed_id") or (cur.get("detail_obj") or {}).get("skim_deed_id") or "")
    if after_strike and strike_deed and deeds.get(conn, strike_deed) is not None:
        deed_ids.append(strike_deed)   # the crime itself, so the ruler knows what was done

    if justice_engine.player_holds_soke(conn, court_id):
        # the player's own soke: the charge goes to HIS docket; no NPC lord arrests here
        crime = crime_override or "treason"
        county_id = str(court_ctx.get("county_id") or justice_engine.county_of(conn, court_id) or "")
        for m in mem:
            c, role = str(m["cid"]), m.get("role")
            if role == "supporter" and f"deed_pledged_{pid}_{c}" not in deed_ids:
                continue
            if c == ruler_cid or _is_player(conn, c) or not plot_strike._is_alive(conn, c):
                continue
            did = (f"deed_plot_begun_{pid}" if role == "leader" else
                   f"deed_conspired_{pid}_{c}" if role == "recruit" else f"deed_pledged_{pid}_{c}")
            case = justice_engine.mint_case(conn, f"cplot_{pid}_{c}", crime, c, accuser_id=ruler_cid or str(informer_cid),
                                            victim_id=target_id, fort_id=court_id, county_id=county_id,
                                            minted_minute=exp_min, detail={"note": f"conspiracy ({plot.get('aim')})"},
                                            state="accused", deed_id=did if deeds.get(conn, did) else "")
            if case:
                # a NOBLE conspirator answers at the shire (court_for): bound over, with the
                # mark, never stranded 'accused' off both dockets (12-02)
                _k = justice_engine.case_of(conn, case) or {}
                if _k.get("court") == "shire" and _k.get("state") == "accused":
                    justice_engine._set_case(conn, case, state="bound_over")
                    justice_engine.bind_over(conn, case, c, _k.get("accuser_id") or "",
                                             exp_min or None, bound_by="")
                out["cases"].append(case)
        return out

    teachers = [t for t in (ruler_cid, target_id) if t and not _is_player(conn, t)]   # Speed of Word: never the player
    for t in dict.fromkeys(teachers):
        for d in deed_ids:
            if deeds.learn(conn, t, d, "told", exp_min, queue=False):
                out["learned"].append((t, d))
    # Who answers it: the court's ruler - unless he IS the plotter (a vassal plotting against his liege from his own
    # castle), in which case the wronged liege does (npc_ruler_counterplay presses at court when out of his reach).
    if ruler_cid == str(plot.get("leader_id") or ""):
        ruler_cid = target_id if (target_id and not _is_player(conn, target_id)) else ""
    if ruler_cid and not _is_player(conn, ruler_cid) and ruler_cid != str(plot.get("leader_id") or ""):
        # counterplay decides press / arrest / confront for each exposed doer. A recruit's pact names the leader too,
        # so the leader's own beginning is only put when no pact exists (else he would be confronted once per deed).
        pacts = [d for d in deed_ids if d.startswith("deed_conspired_")]
        pledges = [d for d in deed_ids if d.startswith("deed_pledged_")]
        if after_strike and strike_deed and strike_deed in deed_ids:
            # the blow is answered as the crime it was (the poisoning, the skimming), not as a capital treason
            todo = [strike_deed]
        else:
            todo = (pacts or [f"deed_plot_begun_{pid}"]) + pledges
        dealt: set[str] = set()   # one answer per soul: the leader is on every pact, and must not be pressed once per pact
        for d in todo:
            try:
                res = dungeon.npc_ruler_counterplay(conn, ruler_cid, d, day=day_ord, minute=exp_min,
                                                    exclude=tuple(dealt))
                out["acted"].extend(res.get("acted") or [])
                dealt |= {str(a.get("cid") or "") for a in (res.get("acted") or [])}
            except Exception as exc:
                print(f"[court_plot] counterplay skipped: {exc}")
    if after_strike:   # the dungeon's door marks a plot 'exposed'; a plot that already struck keeps what it did
        now = plots.get_plot(conn, pid)
        if now and now.get("state") != prior_state:
            plots.set_state(conn, pid, prior_state, now_min=exp_min)
    return out
