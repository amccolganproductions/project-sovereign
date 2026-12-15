"""Keep plot recruitment (Epic C Phase C2 Part 1): context prep, scene directives,
act-committed outcomes, earshot leaks, mechanical understudy, and informer errands."""
from __future__ import annotations

from db import (
    ages, contact_engine, deed_witness, deeds, drama_engine, household_roles,
    idle_engine, idle_render, officer_missions, plots, temperament, word,
)

RECRUIT_ANSWERS = ("joined", "refused", "informed")
_RECRUIT_MOVER_TEMPLATE = (
    "Your plot is against {target_shown}{aim_words}.\n"
    "You want {asked_shown} for {why_needed}."
)
_RECRUIT_OTHER_TEMPLATE = "What they hint at is aimed at {target_shown}."
_REGARD_RELS = frozenset({"OPINION_OF", "TRUST_OF", "FEAR_OF"})
_SEARCH_FAIL = frozenset({"", "brood", "seek:away", "seek:not_here", "waiting"})


def _rows(conn, query: str, params: dict | None = None) -> list:
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query: str, params: dict | None = None):
    rows = _rows(conn, query, params)
    return rows[0] if rows else None


def _char_info(conn, cid: str) -> tuple[bool, list[str], str] | None:
    if not cid:
        return None
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), coalesce(c.roles, []), coalesce(c.name, '')", {"c": str(cid)})
    return (bool(row[0]), [str(x) for x in (row[1] or [])], str(row[2] or "")) if row else None


def _is_alive(conn, cid: str) -> bool:
    info = _char_info(conn, cid)
    return bool(info is not None and not info[0])


def _edge_score(conn, a_cid: str, b_cid: str, rel: str) -> int:
    if not a_cid or not b_cid or rel not in _REGARD_RELS:
        return 0
    row = _one(conn, f"MATCH (a:Character {{id: $a}})-[r:{rel}]->(b:Character {{id: $b}}) RETURN coalesce(r.score, 0) ORDER BY r.score DESC LIMIT 1", {"a": str(a_cid), "b": str(b_cid)})
    return int(row[0] or 0) if row else 0


def _trait_set(conn, cid: str) -> set[str]:
    if not cid:
        return set()
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.visible_traits, []), coalesce(c.hidden_traits, [])", {"c": str(cid)})
    return {n for seq in (row[0] or (), row[1] or ()) for raw in seq if (n := str(raw or "").split(" (", 1)[0].strip())} if row else set()


def prepare_recruit_ctx(conn, plot_id: str, recruiter_cid: str, asked_cid: str, now_min: int, *, player_id: str = "") -> dict | None:
    """Validate an active C2 plot recruitment and stamp pending_recruit."""
    if conn is None:
        return None
    from db import plot_keep
    pid, rec_s, asked_s = str(plot_id or ""), str(recruiter_cid or ""), str(asked_cid or "")
    plyr_s = str(player_id or word._player(conn) or "")
    if not pid or not rec_s or not asked_s or rec_s == asked_s:
        return None
    plot = plots.get_plot(conn, pid)
    if not plot or not plot_keep.is_c2_plot(plot) or plot.get("state") not in plots.ACTIVE_STATES:
        return None
    if asked_s == str(plot.get("target_id") or "") or (plyr_s and asked_s == plyr_s):
        return None
    rec_info, asked_info = _char_info(conn, rec_s), _char_info(conn, asked_s)
    if not rec_info or rec_info[0] or not asked_info or asked_info[0] or "Player" in asked_info[1]:
        return None
    age = contact_engine.ages_of(conn, [asked_s]).get(asked_s)
    if age is None or ages.is_minor(age):
        return None
    members = plots.members_of(conn, pid)
    if not any(m["cid"] == rec_s and m["role"] in ("leader", "recruit") for m in members) or any(m["cid"] == asked_s for m in members):
        return None
    det = dict(plot.get("detail_obj") or {})
    det["pending_recruit"] = {"cid": asked_s, "at": int(now_min or 0)}
    plots.save_detail(conn, pid, det)
    return {
        "plot_id": pid, "court_id": str(plot.get("court_id") or ""), "leader_id": str(plot.get("leader_id") or ""),
        "recruiter_id": rec_s, "asked_id": asked_s, "target_id": str(plot.get("target_id") or ""),
        "kind": str(plot.get("kind") or ""), "aim": str(plot.get("aim") or ""),
        "job": str(plot_keep.job_for_member(conn, asked_s, plot) or "hand"),
    }


def _why_needed(job: str, aim: str, target_shown: str) -> str:
    if job == "food" and target_shown:
        return f"their hand near {target_shown}'s food and cup"
    if job in ("key", "lockpick"):
        return "their watch on a door"
    return "their voice at the council" if (job == "voice" and aim == "council") else "their help"


def recruit_scene_directives(conn, recruit_ctx: dict) -> dict[str, str]:
    """Per-viewer scene-stable directives for recruiter and asked soul."""
    if conn is None or not recruit_ctx:
        return {}
    pid = str(recruit_ctx.get("plot_id") or "")
    plot = plots.get_plot(conn, pid) if pid else None
    rec_s = str(recruit_ctx.get("recruiter_id") or (plot or {}).get("leader_id") or "")
    asked_s = str(recruit_ctx.get("asked_id") or "")
    target_s = str(recruit_ctx.get("target_id") or (plot or {}).get("target_id") or "")
    kind_s = str(recruit_ctx.get("kind") or (plot or {}).get("kind") or "")
    aim_s = str(recruit_ctx.get("aim") or (plot or {}).get("aim") or "")
    job_s = str(recruit_ctx.get("job") or "")
    if not job_s and plot and asked_s:
        from db import plot_keep
        job_s = str(plot_keep.job_for_member(conn, asked_s, plot) or "hand")
    if not target_s:
        return {}
    out: dict[str, str] = {}
    aim_words = idle_render._PLOT_AIM_3P.get(kind_s.lower(), "")
    if rec_s:
        nm_rec = deeds.viewer_namer(conn, rec_s)
        nm_rec.prefetch([target_s, asked_s])
        t_shown = idle_render._clean_shown(nm_rec(target_s))
        a_shown = idle_render._clean_shown(nm_rec(asked_s)) if asked_s else ""
        why = _why_needed(job_s, aim_s, t_shown)
        if t_shown and a_shown:
            out[rec_s] = _RECRUIT_MOVER_TEMPLATE.format(target_shown=t_shown, aim_words=aim_words, asked_shown=a_shown, why_needed=why)
        else:
            t_lines = _RECRUIT_MOVER_TEMPLATE.splitlines()
            kept = [t_lines[0].format(target_shown=t_shown, aim_words=aim_words)] if t_shown else []
            if a_shown and len(t_lines) > 1:
                kept.append(t_lines[1].format(asked_shown=a_shown, why_needed=why))
            if kept:
                out[rec_s] = "\n".join(kept)
    if asked_s:
        nm_ask = deeds.viewer_namer(conn, asked_s)
        nm_ask.prefetch([target_s])
        t_ask = idle_render._clean_shown(nm_ask(target_s))
        if t_ask:
            out[asked_s] = _RECRUIT_OTHER_TEMPLATE.format(target_shown=t_ask)
    return out


def pick_warn_cid(conn, plot: dict, fort_id: str) -> str:
    """Choose whom an informer warns: target at keep (or player), else spymaster/ruler."""
    if conn is None or not plot:
        return ""
    pid, fort_s, target_s = str(plot.get("id") or ""), str(fort_id or plot.get("court_id") or ""), str(plot.get("target_id") or "")
    plyr_s = str(word._player(conn) or "")
    conspirators = {str(plot.get("leader_id") or "")} | ({m["cid"] for m in plots.members_of(conn, pid)} if pid else set())
    if target_s and _is_alive(conn, target_s):
        if plyr_s and target_s == plyr_s:
            return target_s
        t_fort = household_roles.fort_of(conn, target_s)
        if not fort_s or t_fort is None or t_fort == fort_s:
            return target_s
    ruler_s = str(household_roles.lord_of_keep(conn, fort_s) or "") if fort_s else ""
    spy_s = str(officer_missions.seat_holder(conn, ruler_s, "spymaster") or "") if ruler_s else ""
    if spy_s and spy_s not in conspirators and _is_alive(conn, spy_s):
        return spy_s
    if ruler_s and ruler_s not in conspirators and _is_alive(conn, ruler_s):
        return ruler_s
    return target_s if (target_s and _is_alive(conn, target_s)) else ""


def warn_lord_by_word(conn, fort_id: str, informer_cid: str, plot_id: str, now_min: int) -> str:
    """The informer's warning to the lord as WORD (word.send_word, bearer = the informer): carried to him in person
    while he is home, by letter when he is away. Used when no walk can reach him - and when her walk gave up.
    -> 'word' | 'waiting'."""
    from db import plot_keep
    fort_s, inf_s, pid, now_i = str(fort_id or ""), str(informer_cid), str(plot_id), int(now_min or 0)
    begun_id = plot_keep.begun_deed_id(pid)
    # FR13 E3: idempotent per (plot, informer) - the lord already holds the warning, or her word
    # bearing it is still on its way: no second word (the function's 'word' answer, as when sent)
    try:
        lord = str(word._player(conn) or "")
        if lord and deeds.via_of(conn, lord, begun_id):
            return "word"
        for _ev, _det, _w in word._open_items(conn):
            if str(_w.get("deed_id") or "") == begun_id and str(_w.get("bearer") or "") == inf_s:
                return "word"
    except Exception as exc:
        print(f"[plot] informer word dedupe skipped: {exc}")
    deed = deeds.get(conn, begun_id)
    doers = deed_witness.doers_of(conn, begun_id) if deed else []
    if not doers:
        p_row = plots.get_plot(conn, pid)
        doers = [str(p_row["leader_id"])] if (p_row and p_row.get("leader_id")) else []
    clause = deed_witness.describe(deed, conn, doers) if deed else f"{word.tok(doers[0]) if doers else 'someone'} plotted in secret"
    facts = [f"{word.tok(inf_s)} has come forward to say that {clause}."]
    subjects = [inf_s] + [d for d in doers if d and d != inf_s]
    ev_id = word.send_word(conn, facts=facts, subjects=subjects, origin_id=fort_s, scope="auto", kind="deed_report",
                           bearer=inf_s, sender=inf_s, at_minute=now_i, deed_id=begun_id,
                           urgent=True)   # a plot warning knocks at once, as the spymaster's find does (C3)
    return "word" if ev_id else "waiting"


def arm_informer_walk(
    conn, fort_id: str, informer_cid: str, warn_cid: str, plot_id: str, now_min: int,
    *, locations: dict | None = None, player_id: str = "",
) -> str:
    """Deliver a plot warning at Speed of Word: 'told' | 'word' | 'errand' | 'waiting'.
    The lord is never taught here: he hears it from the informer (errand, or her word by word.send_word)."""
    if conn is None or not informer_cid or not warn_cid or not plot_id:
        return "waiting"
    from db import plot_keep
    fort_s, inf_s, warn_s, pid = str(fort_id or ""), str(informer_cid), str(warn_cid), str(plot_id)
    now_i, plyr_s = int(now_min or 0), str(player_id or word._player(conn) or "")
    begun_id = plot_keep.begun_deed_id(pid)
    live_locs = locations if isinstance(locations, dict) else None
    inf_room, warn_room = str((live_locs or {}).get(inf_s) or ""), str((live_locs or {}).get(warn_s) or "")

    if inf_room and inf_room == warn_room and warn_s != plyr_s:
        plots.record_informed(conn, pid, inf_s, warn_s, minute=now_i, place_id=inf_room, teach_recipient=True)
        return "told"
    to_lord = bool(plyr_s and warn_s == plyr_s)

    def _word() -> str:
        return warn_lord_by_word(conn, fort_s, inf_s, pid, now_i)

    if to_lord and (not fort_s or str(word.lord_place(conn, plyr_s, live_locs) or "") != fort_s):
        return _word()
    begin_fn = getattr(idle_engine, "begin_inform_errand", None)
    if callable(begin_fn):
        res = begin_fn(conn, fort_s, inf_s, warn_s, begun_id, now_i, locations=live_locs, player_id=plyr_s)
        if str(res or "") not in _SEARCH_FAIL:
            return "errand"
        return _word() if to_lord else "waiting"
    if live_locs is not None and inf_room:
        inf_info, warn_info = _char_info(conn, inf_s), _char_info(conn, warn_s)
        inf_name, warn_name = (inf_info[2] if inf_info else "") or inf_s, (warn_info[2] if warn_info else "") or warn_s
        tgt = {"is_player": True, "cid": plyr_s, "name": "the lord"} if (plyr_s and warn_s == plyr_s) else {"cid": warn_s, "name": warn_name}
        dec = {"opening": None, "tell_deed": begun_id, "tell_from": inf_s, "why": "urgent word of treachery in the house"}
        roster = idle_engine._roster_hint(conn, fort_s) if fort_s else []
        search_min = (drama_engine.now_abs(conn) or now_i) if now_i < 300_000_000 else now_i
        res = idle_engine._begin_search(conn, fort_s, inf_s, inf_name, tgt, dec, live_locs, roster, plyr_s, None, search_min, tone="errand", goal_intent="gossip")
        if str(res or "") not in _SEARCH_FAIL:
            return "errand"
    return _word() if to_lord else "waiting"


def apply_recruit_answer(
    conn, recruit_ctx: dict, answer: str, now_min: int,
    *, room_id: str = "", locations: dict | None = None, player_id: str = "",
) -> dict:
    """Commit joined | refused | informed idempotently on detail_obj['pending_recruit']."""
    ans = str(answer or "").strip().lower()
    if conn is None or not recruit_ctx or ans not in RECRUIT_ANSWERS:
        return {"ok": False, "reason": "bad_answer"}
    from db import plot_keep
    pid, asked_s = str(recruit_ctx.get("plot_id") or ""), str(recruit_ctx.get("asked_id") or "")
    plot = plots.get_plot(conn, pid)
    if not plot or not asked_s:
        return {"ok": False, "reason": "no_plot"}
    det = dict(plot.get("detail_obj") or {})
    pend = det.get("pending_recruit")
    pend_for_asked = isinstance(pend, dict) and str(pend.get("cid") or "") == asked_s
    if pend_for_asked and pend.get("answer") in RECRUIT_ANSWERS:
        return {"ok": True, "answer": str(pend["answer"]), "plot_id": pid, "asked_id": asked_s, "already_applied": True}
    if not (pend_for_asked and not pend.get("answer")):
        if any(m["cid"] == asked_s and m["role"] in ("leader", "recruit") for m in plots.members_of(conn, pid)):
            return {"ok": True, "answer": "joined", "plot_id": pid, "asked_id": asked_s, "already_applied": True}
        if asked_s in [str(x) for x in (det.get("refused") or [])]:
            return {"ok": True, "answer": ans, "plot_id": pid, "asked_id": asked_s, "already_applied": True}

    now_i, rec_s = int(now_min or 0), str(recruit_ctx.get("recruiter_id") or plot.get("leader_id") or "")
    fort_s = str(plot.get("court_id") or recruit_ctx.get("court_id") or "")
    room_s = str(room_id or ((locations or {}).get(asked_s) if isinstance(locations, dict) else "") or "")
    plyr_s = str(player_id or word._player(conn) or "")
    at_i = int(pend.get("at") if (pend_for_asked and pend.get("at") is not None) else now_i)
    begun_id = plot_keep.begun_deed_id(pid)

    if ans == "joined":
        job = str(recruit_ctx.get("job") or "") or str(plot_keep.job_for_member(conn, asked_s, plot) or "hand")
        plots.add_member(conn, pid, asked_s, "recruit", job=job, since_min=now_i, place_id=room_s, record_deed=True)
        new_strength = int((plot_keep.compute_strength_and_risk(conn, plot, plots.members_of(conn, pid)).get("strength")) or 0)
        plots.step_plot(conn, pid, now_i, strength=new_strength)
        det["pending_recruit"] = {"cid": asked_s, "at": at_i, "answer": "joined"}
        plots.save_detail(conn, pid, det)
        return {"ok": True, "answer": "joined", "plot_id": pid, "asked_id": asked_s, "strength": new_strength}

    ref_list = [str(x) for x in (det.get("refused") or []) if x]
    if asked_s not in ref_list:
        ref_list.append(asked_s)
    det["refused"] = ref_list
    det["pending_recruit"] = {"cid": asked_s, "at": at_i, "answer": ans}
    plots.save_detail(conn, pid, det)
    deeds.learn(conn, asked_s, begun_id, "told", now_i, queue=False, source=rec_s, belief="believed")
    if ans == "refused":
        return {"ok": True, "answer": "refused", "plot_id": pid, "asked_id": asked_s}
    warn_cid = pick_warn_cid(conn, plot, fort_s)
    plots.record_informed(conn, pid, asked_s, warn_cid, minute=now_i, place_id=room_s, teach_recipient=False)
    via_way = arm_informer_walk(conn, fort_s, asked_s, warn_cid, pid, now_i, locations=locations, player_id=plyr_s) if warn_cid else "waiting"
    return {"ok": True, "answer": "informed", "plot_id": pid, "asked_id": asked_s, "warn_cid": warn_cid, "delivery": via_way}


def resolve_recruit_mechanical(
    conn, recruit_ctx: dict, now_min: int,
    *, room_id: str = "", locations: dict | None = None, player_id: str = "", commit: bool = True,
) -> dict:
    """Deterministic voiceless understudy for recruitment (SOVEREIGN_NO_LLM / placeholders)."""
    if conn is None or not recruit_ctx:
        return {"ok": False, "reason": "no_ctx"}
    pid, asked_s = str(recruit_ctx.get("plot_id") or ""), str(recruit_ctx.get("asked_id") or "")
    plot = plots.get_plot(conn, pid) if pid else None
    rec_s = str(recruit_ctx.get("recruiter_id") or (plot or {}).get("leader_id") or "")
    target_s = str(recruit_ctx.get("target_id") or (plot or {}).get("target_id") or "")
    kind_s = str(recruit_ctx.get("kind") or (plot or {}).get("kind") or "")

    op_rec, op_tgt = _edge_score(conn, asked_s, rec_s, "OPINION_OF"), _edge_score(conn, asked_s, target_s, "OPINION_OF")
    tr_rec = _edge_score(conn, asked_s, rec_s, "TRUST_OF")
    fr_rec, fr_tgt = _edge_score(conn, asked_s, rec_s, "FEAR_OF"), _edge_score(conn, asked_s, target_s, "FEAR_OF")
    traits = _trait_set(conn, asked_s)
    honour = int(temperament.values_of(conn, asked_s).get("honour", 0))

    join_score = (
        0.55 * op_rec - 0.70 * op_tgt + 0.30 * tr_rec + 0.25 * fr_rec - 0.35 * fr_tgt
        + (14.0 if {"Deceitful", "Ambitious"} & traits else 0.0)
        - (16.0 if "Honest" in traits else 0.0)
        - (14.0 if {"Loyal", "Just"} & traits else 0.0)
        - (18.0 if "Craven" in traits else 0.0)
        - (28.0 if (kind_s == "kill" and "Compassionate" in traits) else 0.0)
        + (-15.0 if honour >= 25 else (12.0 if honour <= -20 else 0.0))
    )
    tell_score = (
        0.65 * op_tgt - 0.45 * op_rec - 0.50 * fr_rec
        + (18.0 if "Honest" in traits else 0.0) + (15.0 if "Just" in traits else 0.0)
        - (20.0 if "Craven" in traits else 0.0)
    )
    ans = "joined" if join_score >= 22.0 else ("informed" if tell_score >= 20.0 else "refused")
    scores = {"join_score": round(join_score, 2), "tell_score": round(tell_score, 2)}
    if not commit:
        return {"ok": True, "answer": ans, "plot_id": pid, "asked_id": asked_s, **scores}
    res = apply_recruit_answer(conn, recruit_ctx, ans, now_min, room_id=room_id, locations=locations, player_id=player_id)
    return {**res, **scores}


def close_recruit_scene(
    conn, recruit_ctx: dict, now_min: int,
    *, voiced: bool = True, room_id: str = "", lines=(), line_low=(),
    line_ears=(), line_heard=(), line_stage=(), locations: dict | None = None, player_id: str = "",
) -> dict:
    """Run earshot leak check, apply fallback if unanswered, and clear pending_recruit."""
    if conn is None or not recruit_ctx:
        return {"ok": False, "reason": "no_ctx"}
    from db import plot_keep
    pid, asked_s = str(recruit_ctx.get("plot_id") or ""), str(recruit_ctx.get("asked_id") or "")
    plot = plots.get_plot(conn, pid)
    if not plot or not asked_s:
        return {"ok": False, "reason": "no_plot"}
    now_i, rec_s = int(now_min or 0), str(recruit_ctx.get("recruiter_id") or plot.get("leader_id") or "")
    plyr_s = str(player_id or word._player(conn) or "")
    begun_id = plot_keep.begun_deed_id(pid)
    skip_ears = {rec_s, asked_s, plyr_s} | {m["cid"] for m in plots.members_of(conn, pid)}
    leaked: list[str] = []

    if len(lines) >= 2:
        for i in range(1, len(lines)):
            if bool(line_stage[i] if i < len(line_stage) else False) or bool(line_low[i] if i < len(line_low) else False):
                continue
            for raw_b in (line_ears[i] if i < len(line_ears) else ()) or ():
                b_cid = str(raw_b.get("cid") if isinstance(raw_b, dict) else raw_b or "")
                if b_cid and b_cid not in skip_ears:
                    deeds.learn(conn, b_cid, begun_id, "saw", now_i, queue=True, source=rec_s)
                    if b_cid not in leaked:
                        leaked.append(b_cid)
            if plyr_s and plyr_s not in (rec_s, asked_s) and bool(line_heard[i] if i < len(line_heard) else False):
                deeds.learn(conn, plyr_s, begun_id, "saw", now_i, queue=False, source=rec_s)
                if plyr_s not in leaked:
                    leaked.append(plyr_s)

    plot_now = plots.get_plot(conn, pid) or plot
    pend = (plot_now.get("detail_obj") or {}).get("pending_recruit")
    committed = str(pend["answer"]) if (isinstance(pend, dict) and str(pend.get("cid") or "") == asked_s and pend.get("answer") in RECRUIT_ANSWERS) else ""
    if committed:
        res = {"ok": True, "answer": committed, "plot_id": pid, "asked_id": asked_s}
    elif voiced:
        res = apply_recruit_answer(conn, recruit_ctx, "refused", now_i, room_id=room_id, locations=locations, player_id=plyr_s)
    else:
        res = resolve_recruit_mechanical(conn, recruit_ctx, now_i, room_id=room_id, locations=locations, player_id=plyr_s, commit=True)

    plot_end = plots.get_plot(conn, pid)
    if plot_end and "pending_recruit" in (plot_end.get("detail_obj") or {}):
        det_end = dict(plot_end["detail_obj"])
        det_end.pop("pending_recruit", None)
        plots.save_detail(conn, pid, det_end)
    return {**res, "leaked": leaked}


def defer_unspent_recruit(conn, recruit_ctx: dict, now_min: int) -> None:
    """Clear pending_recruit without marking asked_id refused when a scene aborts early."""
    _ = now_min
    if conn is None or not recruit_ctx:
        return
    pid, asked_s = str(recruit_ctx.get("plot_id") or ""), str(recruit_ctx.get("asked_id") or "")
    plot = plots.get_plot(conn, pid)
    if not plot:
        return
    det = dict(plot.get("detail_obj") or {})
    pend = det.get("pending_recruit")
    if isinstance(pend, dict) and (not asked_s or str(pend.get("cid") or "") == asked_s):
        det.pop("pending_recruit", None)
        plots.save_detail(conn, pid, det)
