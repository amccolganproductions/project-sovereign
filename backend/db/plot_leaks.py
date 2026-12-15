"""Epic C Phase C2: daily secrecy, ripeness, leak, and informer pass for keep plots."""
from __future__ import annotations

_TIER_RANK = {"Emperor": 5, "King": 4, "Duke": 3, "Count": 2, "Baron": 1}
_BASE_HAZARD = {"leader": 0.008, "recruit": 0.018, "supporter": 0.025}
_ACTIVE_PLOTS_Q = (
    "MATCH (p:PlotNode) WHERE p.state IN ['brewing', 'ripe'] "
    "RETURN p.id, coalesce(p.kind, ''), coalesce(p.aim, ''), coalesce(p.target_id, ''), "
    "coalesce(p.leader_id, ''), coalesce(p.court_id, ''), coalesce(p.state, ''), "
    "coalesce(p.started_min, 0), coalesce(p.ripe_min, 0), coalesce(p.last_step_min, 0), "
    "coalesce(p.strength, 0), coalesce(p.secrecy, 0), coalesce(p.detail, '{}') ORDER BY p.id ASC"
)


def _rows(conn, query: str, params: dict | None = None) -> list:
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query: str, params: dict | None = None) -> list | None:
    res = conn.execute(query, params or {})
    return res.get_next() if res.has_next() else None


def _live_locations() -> dict | None:
    try:
        import mainref
        m = mainref.live_main()
        locs = getattr(m, "character_locations", None) if m is not None else None
        return locs if isinstance(locs, dict) else None
    except Exception:
        return None


def _active_plot_rows(conn) -> list:
    if conn is None:
        return []
    try:
        return _rows(conn, _ACTIVE_PLOTS_Q)
    except Exception:
        return []


def _batched_fort_lords(conn, fort_ids: list[str], player_id: str) -> dict[str, str]:
    if not fort_ids:
        return {}
    best: dict[str, tuple[int, str]] = {}
    for query in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode), (c)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE f.id IN $fids AND NOT coalesce(c.is_dead, false) "
        "RETURN f.id, c.id, coalesce(t.tier, '') ORDER BY f.id ASC, c.id ASC",
        "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)"
        "-[:HOLDS_TITLE]->(t:TitleNode) WHERE f.id IN $fids AND b.type = 'Structure' "
        "AND NOT coalesce(c.is_dead, false) RETURN f.id, c.id, coalesce(t.tier, '') ORDER BY f.id ASC, c.id ASC",
    ):
        for fid, cid, tier in _rows(conn, query, {"fids": fort_ids}):
            fid_s, cid_s = str(fid or ""), str(cid or "")
            if not fid_s or not cid_s:
                continue
            rank = _TIER_RANK.get(str(tier or ""), 0)
            cur = best.get(fid_s)
            if cur is None or rank > cur[0] or (rank == cur[0] and cid_s < cur[1]):
                best[fid_s] = (rank, cid_s)
    out = {fid: rec[1] for fid, rec in best.items()}
    if player_id and any(fid not in out for fid in fort_ids):
        from db import word
        seat = str(word.seat_of(conn, player_id) or "")
        if seat and seat in fort_ids and seat not in out:
            out[seat] = player_id
    return out


def _believing_knowers(conn, deed_id: str) -> set[str]:
    from db import deeds
    if not deeds.has_word_cols(conn):
        return {str(c) for c, _v, _pr in deeds.knowers(conn, deed_id) if c}
    rows = _rows(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id, coalesce(r.via, ''), coalesce(r.belief, '') ORDER BY c.id ASC", {"d": deed_id})
    return {str(r[0]) for r in rows if r[0] and deeds.belief_of(str(r[1] or ""), str(r[2] or "")) != "disbelieved"}


def _leak_hazard(role: str, traits: set[str], intr: int, op: int, watch_mult: float) -> float:
    p = _BASE_HAZARD.get(role, 0.018)
    for hit, mult in (
        ("Deceitful" in traits, 0.45),
        ("Patient" in traits or "Temperate" in traits, 0.80),
        ("Honest" in traits, 1.85),
        ("Drunkard" in traits, 2.25),
        ("Gregarious" in traits or "Trusting" in traits, 1.35),
        (intr >= 12, 0.70),
        (intr <= 4, 1.25),
        (op >= 50, 3.00),
        (25 <= op < 50, 1.80),
    ):
        if hit:
            p *= mult
    return min(0.45, p * watch_mult)


def _pick_listener(pool: list[str], member_cids: set[str], cur_knowers: set[str], spy_cid: str, spy_home: bool, player_id: str, roll_key: str) -> str:
    from db import drama_engine
    spy_ok = bool(spy_cid and spy_home and spy_cid not in member_cids and spy_cid != player_id)
    base = [c for c in pool if c and c not in member_cids and c != player_id and c != spy_cid]
    fresh_base, fresh_spy = [c for c in base if c not in cur_knowers], (spy_ok and spy_cid not in cur_knowers)
    weighted = (([spy_cid] * 3 if fresh_spy else []) + fresh_base) if (fresh_base or fresh_spy) else (([spy_cid] * 3 if spy_ok else []) + base)
    return weighted[int(drama_engine.h01(roll_key) * len(weighted)) % len(weighted)] if weighted else ""


def daily_pass(conn, day_ord: int, events: list | None = None) -> dict:
    """Replay daily ripeness, secrecy, leak, and informer rolls up to day_ord."""
    _ = events
    raw_rows = _active_plot_rows(conn)
    if not raw_rows:
        return {"checked": 0, "ripened": 0, "leaks": 0}

    from db import plot_keep, plots
    c2_plots = [p for p in (plots._row_to_plot(r) for r in raw_rows) if plot_keep.is_c2_plot(p)]
    if not c2_plots:
        return {"checked": 0, "ripened": 0, "leaks": 0}

    plots._mark_seen(conn, "_sov_has_plot_schema")
    day_i = int(day_ord)
    due: list[tuple[dict, list[int]]] = []
    for p in c2_plots:
        det = p.get("detail_obj") or {}
        started_day = int(p.get("started_min") or 0) // 1440
        raw_last = det.get("last_leak_day")
        if raw_last is not None:
            prev_day = int(raw_last)
            if prev_day >= day_i:
                continue
            days = list(range(max(prev_day + 1, started_day), day_i + 1)) or [day_i]
        else:
            if day_i < started_day:
                continue
            days = list(range(started_day + 1, day_i + 1)) if 0 < (day_i - started_day) <= 90 else [day_i]
        due.append((p, days))
    if not due:
        return {"checked": 0, "ripened": 0, "leaks": 0}

    from db import deeds, drama_engine, finance_engine, officer_missions
    from db import outfit_store, plot_recruit, roster, skills, word

    members_by_pid = plots.members_bulk(conn, [p["id"] for p, _ in due])
    prow = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
    player_id = str(prow[0] or "") if prow else ""

    fort_ids = sorted({p["court_id"] for p, _ in due if p.get("court_id")})
    rulers_by_fort = _batched_fort_lords(conn, fort_ids, player_id)
    spy_by_fort: dict[str, str] = {}
    spy_held: dict[str, bool] = {}
    for fid in fort_ids:
        ruler = rulers_by_fort.get(fid, "")
        spy = str(officer_missions.seat_holder(conn, ruler, "spymaster") or "") if ruler else ""
        spy_by_fort[fid] = spy
        if spy and spy not in spy_held:
            spy_held[spy] = False
    for g in plot_keep.gaoled_ids(conn, list(spy_held)):
        spy_held[g] = True
    fin_state = finance_engine._load_state(conn) if any(spy_by_fort.values()) else {}

    all_cids: set[str] = {s for s in spy_by_fort.values() if s}
    member_ids: set[str] = set()
    target_ids: set[str] = set()
    for p, _ in due:
        for cid_k, bag in ((p["target_id"], target_ids), (p["leader_id"], None)):
            if cid_k:
                all_cids.add(cid_k)
                if bag is not None:
                    bag.add(cid_k)
        for m in members_by_pid.get(p["id"], ()):
            if m["cid"]:
                all_cids.add(m["cid"])
                member_ids.add(m["cid"])

    char_info: dict[str, dict] = {}
    if all_cids:
        intr_expr = "coalesce(c.intrigue, -1)" if outfit_store.has_column(conn, "Character", "intrigue") else "-1"
        for r in _rows(
            conn,
            f"MATCH (c:Character) WHERE c.id IN $ids "
            f"RETURN c.id, c.roles, c.visible_traits, c.hidden_traits, c.physical_traits, "
            f"coalesce(c.is_dead, false), coalesce(c.is_noble, false), {intr_expr}, coalesce(c.military_strength, 0) ORDER BY c.id ASC",
            {"ids": sorted(all_cids)},
        ):
            cid_s, roles = str(r[0] or ""), list(r[1] or [])
            vis, hid, phys = list(r[2] or []), list(r[3] or []), list(r[4] or [])
            intr = int(r[7] if r[7] is not None else -1)
            if intr < 0:
                intr = skills._derive("intrigue", cid_s, vis + hid + phys, roles, bool(r[6]))
            char_info[cid_s] = {"traits": {str(t) for t in (vis + hid) if t}, "is_dead": bool(r[5]), "intrigue": intr, "military": int(r[8] or 0)}

    opinions: dict[tuple[str, str], int] = {}
    if member_ids and target_ids:
        for r in _rows(
            conn,
            "MATCH (a:Character)-[rel:OPINION_OF]->(b:Character) WHERE a.id IN $m_ids AND b.id IN $t_ids "
            "RETURN a.id, b.id, coalesce(rel.score, 0) ORDER BY a.id ASC, b.id ASC",
            {"m_ids": sorted(member_ids), "t_ids": sorted(target_ids)},
        ):
            opinions[(str(r[0] or ""), str(r[1] or ""))] = int(r[2] or 0)

    roster_cache: dict[str, list[str]] = {}
    live_locs = _live_locations()
    checked = ripened = total_leaks = 0

    for p, days in due:
        checked += 1
        pid, court_id, target_id = p["id"], p["court_id"], p["target_id"]
        members = list(members_by_pid.get(pid, ()))
        member_cids = {m["cid"] for m in members if m.get("cid")}
        cur_state, ripe_min, secrecy = p["state"], int(p.get("ripe_min") or 0), int(p.get("secrecy") or 0)
        ldr_rec = char_info.get(p["leader_id"]) or {}
        # C8 kinds keep their own engine's strength (plot_depose.recompute_strength / plot_betray); this pass
        # only leaks and ripens them
        _own_strength = p.get("kind") in ("depose", "betray")
        strength = (int(p.get("strength") or 0) if _own_strength else
                    plot_keep.strength_from_stats(p, members, ldr_rec.get("intrigue", 0), ldr_rec.get("military", 0)))
        det = dict(p.get("detail_obj") or {})
        ruler_cid, spy_cid = rulers_by_fort.get(court_id, ""), spy_by_fort.get(court_id, "")
        spy_rec = char_info.get(spy_cid) or {}
        spy_intr = int(spy_rec.get("intrigue", 0))
        spy_alive = bool(spy_cid and not spy_rec.get("is_dead", False) and not spy_held.get(spy_cid, False))
        begun_id = plot_keep.begun_deed_id(pid)
        plot_leaks, exposed, walked, last_stepped_min = 0, False, False, -1

        for d in days:
            now_min = d * 1440 + 8 * 60
            if cur_state == "brewing" and ripe_min > 0 and now_min >= ripe_min:
                cur_state = p["state"] = "ripe"
                ripened += 1
                plots.step_plot(conn, pid, now_min, strength=strength, secrecy=secrecy)
                last_stepped_min = now_min

            spy_home = bool(spy_alive and officer_missions.at_home_watching(fin_state, spy_cid, day=d))   # a court sweep keeps him home (C3)
            watch_mult = 0.55 if (spy_cid and spy_cid in member_cids) else ((1.0 + 0.05 * spy_intr) if (spy_cid and spy_home) else 0.85)

            for m in list(members):
                mcid, role = m.get("cid") or "", m.get("role") or ""
                c_rec = char_info.get(mcid)
                if not mcid or role not in _BASE_HAZARD or not c_rec or c_rec["is_dead"]:
                    continue
                op = opinions.get((mcid, target_id), 0)
                if drama_engine.h01(f"c2_leak|{pid}|{mcid}|{d}") >= _leak_hazard(role, c_rec["traits"], c_rec["intrigue"], op, watch_mult):
                    continue

                plot_leaks += 1
                total_leaks += 1
                secrecy = max(0, secrecy - (22 if role == "recruit" else 16))
                if op >= 50 and role != "leader" and mcid != p["leader_id"]:
                    plots.remove_member(conn, pid, mcid)
                    members = [x for x in members if x.get("cid") != mcid]
                    member_cids.discard(mcid)
                    refused = list(det.get("refused") or [])
                    if mcid not in refused:
                        refused.append(mcid)
                    det["refused"] = refused
                    if not _own_strength:
                        strength = plot_keep.strength_from_stats(p, members, ldr_rec.get("intrigue", 0), ldr_rec.get("military", 0))
                    plots.step_plot(conn, pid, now_min, strength=strength, secrecy=secrecy)
                    last_stepped_min = now_min
                    warn_cid = plot_recruit.pick_warn_cid(conn, p, court_id)
                    if warn_cid:
                        plots.record_informed(conn, pid, mcid, warn_cid, minute=now_min, teach_recipient=False)
                    plot_recruit.arm_informer_walk(conn, court_id, mcid, warn_cid, pid, now_min, locations=live_locs, player_id=player_id)
                    walked = True
                else:
                    plots.step_plot(conn, pid, now_min, strength=strength, secrecy=secrecy)
                    last_stepped_min = now_min
                    if court_id and court_id not in roster_cache:
                        roster_cache[court_id] = sorted(
                            str(r["id"]) for r in roster.fort_roster(conn, court_id, include_dead=False, exclude_player=True) if r.get("id")
                        )
                    cur_knowers = _believing_knowers(conn, begun_id)
                    listener_cid = _pick_listener(
                        roster_cache.get(court_id, []), member_cids, cur_knowers,
                        spy_cid, spy_home, player_id, f"c2_listener|{pid}|{mcid}|{d}",
                    )
                    if listener_cid:
                        already_knew = listener_cid in cur_knowers
                        deeds.learn(conn, listener_cid, begun_id, "told", now_min, queue=False, source=mcid)
                        if not already_knew and listener_cid == spy_cid and ruler_cid == player_id and player_id:
                            fact = f"{word.tok(spy_cid)} has uncovered word of a secret plot led by {word.tok(p['leader_id'])} against {word.tok(target_id)}."
                            subjs = [s for s in (spy_cid, p["leader_id"], target_id) if s and s != player_id]
                            word.send_word(
                                conn, facts=[fact], subjects=subjs, origin_id=court_id, scope="auto",
                                kind="deed_report", bearer=spy_cid, sender=spy_cid, at_minute=now_min, deed_id=begun_id,
                                urgent=True,   # a plot warning knocks at once (C3)
                            )

                knower_cids = _believing_knowers(conn, begun_id)
                if secrecy <= 0 or (target_id in knower_cids and len(knower_cids - member_cids) >= 2):
                    plots.set_state(conn, pid, "exposed", now_min=now_min)
                    exposed = True
                    break
            if exposed:
                break

        end_min = days[-1] * 1440 + 8 * 60
        if not exposed and last_stepped_min != end_min:
            plots.step_plot(conn, pid, end_min, strength=strength, secrecy=secrecy)
        if walked:
            merged = dict((plots.get_plot(conn, pid) or {}).get("detail_obj") or {})
            if det.get("refused"):
                merged["refused"] = list(dict.fromkeys([*(merged.get("refused") or []), *det["refused"]]))
            det = merged
        det["last_leak_day"] = day_i
        if plot_leaks:
            det["leaks"] = int(det.get("leaks") or 0) + plot_leaks
        plots.save_detail(conn, pid, det)

    return {"checked": checked, "ripened": ripened, "leaks": total_leaks}
