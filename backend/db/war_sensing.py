"""
war_sensing.py - War ambition P3 + Spec §6.3: monthly road/border sensing,
NPC counter-preparation, and AI-to-player war warnings.

POST-COMMIT monthly pass from finance_engine.py (month-stamped in
finance_state["war_sensing_mk"], keyed h01 - deterministic & replay-safe).
"""
import datetime
import json
import zlib

THREAT_DAYS, ROAD_LOG_WINDOW_D = 90, 35
BORDER_BASE_P, BORDER_SIGNS_W, BORDER_INT_SLOPE = 0.25, 0.45, 0.015
ROAD_BASE_P, ROAD_SIGNS_W, THREAT_SIGNS_MIN_RATIO = 0.22, 0.35, 0.70
_SIGN_W = (("companies", 0.25), ("drill", 0.20), ("envoys", 0.15), ("arms_bought", 0.10), ("chest", 0.05))
_OFFICERS = ("spymaster", "marshal", "steward")


def h01(key):
    return (zlib.crc32(key.encode("utf-8")) % 100_000) / 100_000.0


def _mk(day_ord):
    d = datetime.date.fromordinal(max(1, int(day_ord)))
    return d.year * 12 + d.month


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _visible_signs(amb):
    return sorted(k for k, v in ((amb or {}).get("signs") or {}).items() if v and v != "none")


def _sign_strength(amb, signs):
    s, sset = (0.40 if (amb or {}).get("stage") == "ready" else 0.0), set(signs)
    return min(1.0, s + sum(w for k, w in _SIGN_W if k in sset))


def _county_of_loc(loc_id, par, ty):
    cur, seen = loc_id, set()
    for _ in range(8):
        if not cur or cur in seen:
            return ""
        if ty.get(cur) == "County":
            return cur
        seen.add(cur)
        cur = par.get(cur)
    return ""


def _cty_owners(sv):
    out = {}
    for loc, tid in sv.loc_title.items():
        s = {x for x in (sv.realm_top(tid), (sv.top_title(sv.holder.get(tid)) if sv.holder.get(tid) else "")) if x}
        if s:
            out[loc] = s
    return out


def _border_map(conn, sv):
    from db import war_engine as we, word
    bs, lt, cty_own, out = we._borders_all(conn), word.loc_tree(conn), _cty_owners(sv), {}
    ty = lt[2] if lt is not None else {}
    if bs is None:
        bs = {}
        for a, b in _rows(conn, "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) WHERE x.type = 'County' AND y.type = 'County' RETURN x.id, y.id"):
            bs.setdefault(a, set()).add(b)
    for loc, tops in cty_own.items():
        for nb in bs.get(loc, ()):
            if not ty or ty.get(nb) == "County":
                for nt in cty_own.get(nb, ()):
                    for top in tops:
                        if nt != top:
                            out.setdefault(top, set()).add(nt)
    return out


def _route_links(conn, state, sv, d_ord):
    from db import word
    lt = word.loc_tree(conn)
    par, ty = (lt[1], lt[2]) if lt is not None else ({}, {})
    cty_own = _cty_owners(sv)
    links = {}

    def _add(o_loc, d_loc, kind):
        oc = o_loc if o_loc in cty_own else _county_of_loc(o_loc, par, ty)
        dc = d_loc if d_loc in cty_own else _county_of_loc(d_loc, par, ty)
        for ot in cty_own.get(oc, ()):
            for dt in cty_own.get(dc, ()):
                if ot != dt:
                    links.setdefault(ot, {}).setdefault(dt, kind)

    for e in (state.get("train_log") or []):
        if isinstance(e, dict) and e.get("kind") == "arrived" and int(d_ord) - int(e.get("day") or 0) <= ROAD_LOG_WINDOW_D:
            _add(e.get("origin_county") or "", e.get("dest_county") or "", "merchant")
    try:
        rows = _rows(conn, "MATCH (g:GameState) RETURN coalesce(g.journeys, '')")
        js = json.loads(rows[0][0]) if rows and rows[0] and rows[0][0] else []
    except Exception:
        js = []
    for j in (js if isinstance(js, list) else []):
        k = str(j.get("kind") or "") if isinstance(j, dict) else ""
        if k in ("merchant_run", "merchant_return", "pilgrimage_run", "pilgrimage_return"):
            _add(j.get("origin_county") or j.get("from") or "", j.get("dest_county") or j.get("to") or "",
                 "pilgrim" if "pilgrim" in k else "merchant")
    return links


def _spymaster_intrigues(conn, holders):
    if not holders:
        return {}
    out = {}
    for lord, cid, roles in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') IN $ids "
                  "AND coalesce(c.is_dead, false) = false "
                  "RETURN c.council_of, c.id, c.roles ORDER BY c.council_of, c.id",
            {"ids": sorted(set(holders))}):
        if lord not in out and any(str(r).strip().lower() == "spymaster" for r in (roles or [])):
            out[lord] = cid
    if not out:
        return {}
    from db import skills
    return {lord: int(skills.skill_of(conn, cid, "intrigue") or 0) for lord, cid in out.items()}


def _player_bearer(conn, pid):
    from db import carriers, officer_missions as om
    for role in _OFFICERS:
        cid = om.seat_holder(conn, pid, role)
        if cid and cid != pid and carriers._can_bear(conn, cid):
            return cid, role
    return "", ""


def _road_fact(att_name, level, via_kind, stage):
    src = ("Border folk" if via_kind == "border" else "Pilgrims on the road" if via_kind == "pilgrim" else "Merchants out of that market")
    if level == "signs":
        tail = "look nearly ready to take the field" if stage == "ready" else "are drilling men and buying arms"
        return f"{src} bring word that the men of {att_name} {tail}, though no one names whom they mean to fight."
    return f"{src} whisper that {att_name} is quietly making ready for war, aim unknown."


def _deliver_sensed(conn, vcid, att_top, att_name, level, stage, signs, d_ord, pid, via_kind, seat_fort=""):
    from db import carriers, realm_knowledge as rk
    cur = rk.intent_of(conn, vcid, att_top, d_ord)
    if cur and rk._INTENT_RANK.get(cur["level"], 0) >= rk._INTENT_RANK[level] and int(cur.get("age") or 0) < 25:
        return 0
    if vcid != pid:
        rk.record_intent(conn, vcid, att_top, level, reached_day=d_ord, seen_day=d_ord,
                         stage=stage if level == "signs" else "", signs=signs if level == "signs" else (),
                         source="road", carrier_cid="")
        return 1
    if any(it.get("kind") == "road_rumour" and it.get("subject_top") == att_top
           and it.get("state") in ("riding", "staged", "letter")
           for it in carriers.items(conn, viewer_cid=pid)):
        return 0
    off_cid, off_role = _player_bearer(conn, pid)
    if not off_cid:
        return 0
    pl = {"intent": {"level": level, "attacker_top": att_top, "stage": stage if level == "signs" else "",
                     "signs": list(signs) if level == "signs" else []},
          "facts": [_road_fact(att_name, level, via_kind, stage)], "sender_relation": off_role}
    item = carriers.dispatch_report(conn, kind="road_rumour", source_kind="road", source_cid=off_cid,
                                    viewer_cid=pid, recipient_cid=off_cid, from_fort=seat_fort,
                                    to_fort=seat_fort, sent_day=int(d_ord), payload=pl, subject_top=att_top)
    return 1 if isinstance(item, dict) and item.get("id") else 0


def _sync_npc_threats(conn, state, sv, d_ord, pid):
    from db import alliances, realm_knowledge as rk, war_engine as we
    by_v = (rk._load(conn).get("p") or {})
    if not by_v:
        return 0
    ctx, rmem, n = None, state.setdefault("ruler_ai", {}).setdefault("rulers", {}), 0
    for tid in sorted(sv.tier_name):
        cid = sv.holder.get(tid) or ""
        if not cid or cid == pid or sv.top_title(cid) != tid or not ((by_v.get(cid) or {}).get("i") or {}):
            continue
        alarm = False
        for ent in rk.intents_against(conn, cid, tid, d_ord, sv=sv):
            att = ent.get("attacker_top") or ""
            if not att or att == tid:
                continue
            if ent.get("level") == "sure" and ent.get("target_top") == tid:
                alarm = True
                break
            if ent.get("level") == "signs" and not (alliances.allied(conn, tid, att) or alliances.bond_between(conn, tid, att)):
                if ent.get("stage") == "ready":
                    alarm = True
                    break
                ctx = ctx or we.WarContext(conn, int(d_ord))
                if ctx.strength(att) >= THREAT_SIGNS_MIN_RATIO * max(1, ctx.strength(tid)):
                    alarm = True
                    break
        if alarm and int(rmem.setdefault(tid, {}).get("threat_until") or 0) < int(d_ord) + THREAT_DAYS:
            rmem[tid]["threat_until"] = int(d_ord) + THREAT_DAYS
            n += 1
    return n


def _ai_warn_player(conn, state, sv, borders, spy_int, d_ord, mk, pid):
    """Spec §6.3: bordering AI rulers sensing player war prep send war_warning."""
    from db import alliances, diplomacy as dp, officer_missions as om, war_engine as we, war_warning as ww
    _p, my_top, _k = we._player_war_title(conn) if pid else ("", "", "")
    if not my_top:
        return 0
    mil = (state.get("military") or {}).get(my_top) or {}
    arming = str(mil.get("drill") or "none") != "none" or any(int(c.get("size") or 0) > 0 for c in (mil.get("companies") or []) if isinstance(c, dict))
    claims = {r[0] for r in _rows(conn, "MATCH (c:Character {id: $p})-[r:CLAIM_ON]->(t:TitleNode) WHERE coalesce(r.kind, '') IN ['fabricated', 'forged'] RETURN t.id", {"p": pid})}
    if (not arming and not claims) or any(i.get("kind") == ww.KIND and i.get("to_cid") == pid and i.get("state") in ("riding", "arrived") for i in (dp.load_state(conn).get("instruments") or {}).values()):
        return 0
    wars = we.active_wars(conn)
    for nb in sorted(borders.get(my_top, set())):
        ai_cid = sv.holder.get(nb) or ""
        if not ai_cid or ai_cid == pid or sv.realm_top(nb) == sv.realm_top(my_top) or alliances.allied(conn, nb, my_top) or alliances.bond_between(conn, nb, my_top):
            continue
        if any(w.get("status") in ("herald", "raging") and {nb, my_top} <= {w.get("attacker_title"), w.get("defender_title")} for w in wars) or we._truce_between(conn, nb, my_top, d_ord) or ww._warning_out_for(conn, ai_cid, pid, d_ord):
            continue
        has_cl = bool(claims & (set(sv.subtree(nb)) | {nb}))
        if not (has_cl or (arming and om.rel(conn, ai_cid, pid, "opinion") <= -20)):
            continue
        if h01(f"ai_warn_p|{nb}|{my_top}|{mk}") < min(0.75, 0.25 + 0.02 * spy_int.get(ai_cid, 0) + (0.20 if has_cl else 0.0)):
            return 1 if ww.send_ai_warning(conn, ai_cid, nb, pid, my_top, d_ord, reason="claim" if has_cl else "arming").get("ok") else 0
    return 0


def month_pass(conn, state, econ, d_ord, *, force=False):
    """Post-commit monthly sensing pass (war-ambition P3 + §6.3)."""
    d_ord, mk = int(d_ord), _mk(d_ord)
    if not force and int(state.get("war_sensing_mk") or 0) >= mk:
        return {"skipped": True, "sensed_npc": 0, "staged_player": 0, "threats_set": 0, "ai_warnings": 0}
    state["war_sensing_mk"] = mk
    from db import realm_knowledge as rk, war_engine as we, word
    ambs = (we._load_state(conn).get("ambitions") or {})
    has_i = any(bool((s or {}).get("i")) for s in (rk._load(conn).get("p") or {}).values())
    pid = rk.player_id(conn) or ""
    if not (ambs or has_i or pid):
        return {"skipped": False, "sensed_npc": 0, "staged_player": 0, "threats_set": 0, "ai_warnings": 0}
    sv = rk.Survey(conn, pid, d_ord, graph_only=True)
    borders = _border_map(conn, sv)
    sensed_npc = staged_player = 0
    spy_int = {}
    if ambs:
        routes = _route_links(conn, state, sv, d_ord)
        cands = {t for a in ambs for t in (borders.get(a, set()) | set(routes.get(a, ())) | {(ambs[a] or {}).get("target_top") or ""}) if t}
        spy_int = _spymaster_intrigues(conn, [sv.holder.get(t) for t in cands if sv.holder.get(t)])
        tnames = {r[0]: (r[1] or r[0]) for r in _rows(conn, "MATCH (t:TitleNode) WHERE t.id IN $ids RETURN t.id, t.name", {"ids": sorted(ambs)})}
        p_seat = word.seat_of(conn, pid) if pid else ""
        for att in sorted(ambs):
            amb = ambs[att]
            signs = _visible_signs(amb) if isinstance(amb, dict) else []
            strength = _sign_strength(amb, signs) if isinstance(amb, dict) else 0.0
            if strength <= 0.0:
                continue
            stage = "ready" if str(amb.get("stage") or "") == "ready" else "gathering"
            loud = bool(set(signs) & {"drill", "companies", "envoys"}) or stage == "ready"
            aname, bset, rmap = tnames.get(att, att), borders.get(att, set()), routes.get(att, {})
            tgt = str(amb.get("target_top") or "")
            vpool = (bset | set(rmap.keys()) | ({tgt} if (tgt and strength >= 0.45) else set())) - {att}
            for vtop in sorted(vpool):
                vcid = sv.holder.get(vtop) or ""
                if not vcid:
                    continue
                is_b, is_t, intr = vtop in bset, tgt == vtop, spy_int.get(vcid, 0)
                if is_b:
                    p = min(0.88, BORDER_BASE_P + BORDER_SIGNS_W * strength + BORDER_INT_SLOPE * intr + (0.15 if is_t else 0.0))
                    if h01(f"sense|border|{att}|{vtop}|{mk}") >= p:
                        continue
                    lvl, via = ("signs" if loud else "rumour"), "border"
                else:
                    p = min(0.75, ROAD_BASE_P + ROAD_SIGNS_W * strength + 0.01 * intr + (0.10 if is_t else 0.0))
                    if h01(f"sense|road|{att}|{vtop}|{mk}") >= p:
                        continue
                    lvl, via = ("signs" if (stage == "ready" and "companies" in signs) else "rumour"), rmap.get(vtop, "merchant")
                got = _deliver_sensed(conn, vcid, att, aname, lvl, stage, signs, d_ord, pid, via, seat_fort=p_seat if vcid == pid else "")
                staged_player += got if vcid == pid else 0
                sensed_npc += 0 if vcid == pid else got
    if pid:
        _p, _mt, _k = we._player_war_title(conn)
        if _mt and borders.get(_mt):
            missing = [h for t in borders[_mt] if (h := sv.holder.get(t)) and h not in spy_int]
            if missing:
                spy_int.update(_spymaster_intrigues(conn, missing))
    ai_w = _ai_warn_player(conn, state, sv, borders, spy_int, d_ord, mk, pid) if pid else 0
    return {"skipped": False, "sensed_npc": sensed_npc, "staged_player": staged_player,
            "threats_set": _sync_npc_threats(conn, state, sv, d_ord, pid) if (has_i or sensed_npc) else 0, "ai_warnings": ai_w}
