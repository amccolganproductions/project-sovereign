"""Batched Steward & Marshal proposals, 3-tier physical delivery, and ruler veto (Kuzu Law #13, #10)."""
import json, zlib
STEWARD_OPS = frozenset({"set_tax", "policy", "work_start", "work_abandon", "tallage", "survey", "barn_sell", "cart_buy", "cart_sell", "cog_sell", "portion_set", "castellan", "wedding_tier"})
MARSHAL_OPS = frozenset({"knight_duty", "knight_muster", "knight_watch", "knight_let_go", "knight_raise", "knight_send_for", "drill", "tier_retinue", "workforce_aim", "company_raise", "company_disband"})
_OP_DELTA = {"cart_buy": (480, -10, ()), "cart_sell": (-180, 0, ()), "cog_sell": (-180, 0, ()), "barn_sell": (-180, 0, ()), "tallage": (0, 0, ("tallage",)),
             "company_disband": (0, 200, ("cuts_force",)), "knight_let_go": (0, 60, ("cuts_force", "drops_hall")), "knight_send_for": (0, -60, ()), "knight_raise": (0, -60, ())}
_POL_D = {("table", "lean"): (90, "cuts_table"), ("table", "lordly"): (-220, ""), ("table", "grand"): (-220, ""), ("table", "lavish"): (-220, ""),
          ("alms", "none"): (40, "cuts_alms"), ("alms", "open"): (-100, ""), ("alms", "generous"): (-100, ""), ("repairs", "deferred"): (50, ""), ("repairs", "full"): (-90, "")}
def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out
def ensure_schema(conn):
    if conn is None or conn.__dict__.get("_sov_ddl_order_post"): return
    try:
        if "order_post" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}: conn.execute("ALTER TABLE GameState ADD order_post STRING DEFAULT ''")
    except Exception as exc: print(f"[proposals] ddl skipped: {exc}")
    conn.__dict__["_sov_ddl_order_post"] = True
def _load_store(conn):
    ensure_schema(conn)
    try: r = _rows(conn, "MATCH (g:GameState) RETURN g.order_post"); return d if isinstance((d := (json.loads(r[0][0]) if r and r[0][0] else {})), dict) else {}
    except Exception: return {}
def load_batches(conn): return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)} if isinstance((raw := _load_store(conn).get("officer_batches")), dict) else {}
def save_batches(conn, batches):
    store = _load_store(conn)
    if len(batches) > 32: batches = {k: batches[k] for k in sorted(batches, key=lambda k: int(batches[k].get("created_min") or 0))[-32:]}
    store["officer_batches"] = batches; conn.execute("MATCH (g:GameState) SET g.order_post = $s", {"s": json.dumps(store, separators=(",", ":"))})
def resolve_officer(conn, pid, officer):
    from db import officer_missions as om, skills
    seat, role = ("marshal", "Marshal") if officer == "marshal" else ("steward", "Steward")
    if not (cid := (om.seat_holder(conn, pid, seat) or "")) or cid == pid: return None
    if not (r := _rows(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false RETURN c.name, c.visible_traits, c.hidden_traits ORDER BY c.id LIMIT 1", {"c": cid})): return None
    return {"cid": cid, "name": r[0][0] or role, "role": role, "officer": seat, "skill": int(skills.skill_of(conn, cid, "martial" if seat == "marshal" else "stewardship") or 0),
            "traits": {str(t).strip().lower() for t in (list(r[0][1] or []) + list(r[0][2] or [])) if t}}
def _summary_of(ops): return "; ".join(x for o in ops if isinstance(o, dict) for x in (str(o.get("label") or o.get("kind") or "").strip(),) if x) or "your proposed orders"
def _mk_batch(bid, officer, cid, name, role, tid, ops, reply, status, now_m):
    return {"batch_id": bid, "officer": officer, "officer_cid": cid, "officer_name": name, "officer_role": role, "title_id": tid, "ops": ops, "summary": _summary_of(ops), "reply": reply, "status": status, "created_min": int(now_m)}
def _project_and_judge(conn, pid, officer, title_id, ops, info):
    from db import captain, finance_engine as fe, finance_military as fmil, finance_model as fm, finance_works as fw, knights as kn, lieges
    tid = title_id or lieges.top_title(conn, pid) or ""
    trow = _rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0), coalesce(t.tier, 'Count') ORDER BY t.id LIMIT 1", {"t": tid}) if tid else []
    treasury_d, tier_t, st = (int(trow[0][0]) if trow else 0), (str(trow[0][1]) if trow else "Count"), fe._load_state(conn)
    accts = [a for a in (st.get("accounts") or []) if isinstance(a, dict) and a.get("title_id") == tid and a.get("kind") == "month"]
    net_d, upfront_d, delta_m, flags = (int(accts[0].get("net_d", 120)) if accts else 120), 0, 0, set()
    for op in ops:
        k, a = str(op.get("kind") or ""), dict(op.get("args") or {})
        if k in _OP_DELTA: u, dm, fl = _OP_DELTA[k]; upfront_d += u; delta_m += dm; flags.update(fl)
        elif k == "set_tax":
            rt = str(a.get("rate") or ""); delta_m += (-180 if rt == "light" else 180 if rt == "harsh" else 0)
            if rt == "harsh": flags.add("harsh_tax")
        elif k == "policy":
            for pk, pv in dict(a.get("changes") or {x: v for x, v in a.items() if x != "title_id"}).items():
                dm, fl = _POL_D.get((pk, str(pv)), (0, "")); delta_m += dm; flags.update((fl,) if fl else ())
        elif k == "work_start":
            w = fw.WORKS.get(str(a.get("key") or "")) or {}; inst = int(w.get("cost", 720)) // max(1, round(int(w.get("weeks", 8)) / 4.33)); upfront_d += inst; delta_m -= inst
        elif k == "portion_set":
            lv = str(a.get("level") if a.get("level") is not None else a.get("setting", ""))
            if lv in ("cut", "pin", "0"): delta_m += 40; flags.add("cuts_perks")
            elif lv == "generous": delta_m -= 80
        elif k == "wedding_tier":
            upfront_d += (600 if a.get("tier") in ("grand", "lavish") else 0); flags.update(("cuts_perks",) if a.get("tier") == "modest" else ())
        elif k == "knight_watch" and str(a.get("level") or "").lower() == "lax": flags.add("lax_watch")
        elif k == "drill":
            dr = str(a.get("drill") or "none"); delta_m -= int(fmil.DRILL_COST_M.get(dr, 0)); flags.update(("lax_drill",) if dr == "none" else ())
        elif k == "tier_retinue":
            ot = str(a.get("title_id") or tid)
            raw_p = a.get("pct") if a.get("pct") is not None else a.get("tier_retinue_pct")
            np = fmil._snap_tier_retinue_pct(raw_p)
            if np is not None:
                cp = fmil.tier_retinue_pct_of(st, ot)
                ot_tier = tier_t if ot == tid else ((_rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.tier, 'Count') ORDER BY t.id LIMIT 1", {"t": ot}) or [["Count"]])[0][0])
                delta_m += fmil.tier_retinue_cost_month(conn, st, ot, ot_tier, pct=cp) - fmil.tier_retinue_cost_month(conn, st, ot, ot_tier, pct=np)
                if np < cp: flags.add("cuts_force")
        elif k == "company_raise":
            ck = str(a.get("kind") or str(a.get("company_id") or "").split(":")[0] or "spears"); delta_m -= int((fmil.COMPANY_KINDS.get(ck) or {"wage": 200})["wage"])
        elif k == "knight_duty" and a.get("duty") in ("patrol", "escort"): flags.add("drops_hall")
    after_d, proj_net = treasury_d - upfront_d, net_d + delta_m
    runway = 0.0 if after_d < 0 else (round(after_d / float(abs(proj_net)), 1) if proj_net < 0 else 99.0)
    unrest_max = max([int(v or 0) for v in (st.get("unrest") or {}).values()] or [0])
    if officer == "marshal":
        hall_now = sum(1 for r in (kn.roster(conn, tid, state=st) if tid else []) if r.get("duty") == "hall")
        out_c = sum(1 for o in ops if o.get("kind") == "knight_let_go" or (o.get("kind") == "knight_duty" and (o.get("args") or {}).get("duty") in ("patrol", "escort")))
        hall_after = max(0, hall_now - out_c + sum(1 for o in ops if o.get("kind") == "knight_duty" and (o.get("args") or {}).get("duty") == "hall"))
        if hall_now > 0 and hall_after == 0: flags.add("stripped_hall")
        proj = f"Hall holds {hall_now} knights ({(captain.captain_summary(conn, title_id=tid, state=st) or {}).get('watch') or 'steady'} watch, {fm.fmt_lsd(treasury_d)} coffers). Orders leave {hall_after} in hall and monthly net {fm.fmt_lsd(proj_net)}."
    else:
        rw = "an immediate shortfall" if after_d < 0 else (f"{runway} months runway" if runway < 24 else "sound cover")
        proj = f"Coffers hold {fm.fmt_lsd(treasury_d)} (net {fm.fmt_lsd(net_d)}/mo). Orders shift net to {fm.fmt_lsd(proj_net)}/mo with {rw}."
    tr, sk = info["traits"], info["skill"]
    if officer == "steward" and (tr & {"greedy", "corrupt", "gluttonous"}) and (flags & {"cuts_table", "cuts_perks"}): return "push_back", "Pinching the hall's board and portions starves our household dignity; spare the table.", proj
    if officer == "steward" and (tr & {"pious", "zealous"}) and "cuts_alms" in flags: return "push_back", "Shutting the alms-box turns Heaven's face from this house; leave the poor their share.", proj
    if officer == "marshal" and (tr & {"craven", "cautious", "paranoid"}) and (flags & {"lax_watch", "stripped_hall", "cuts_force", "drops_hall"}): return "push_back", "Thinning our home guard leaves the keep's throat bare; keep blades on the wall.", proj
    if officer == "marshal" and (tr & {"bold", "wrathful"}) and (flags & {"lax_drill", "cuts_force"}): return "push_back", "Slacking drill and standing men down blunts our spears; keep the host sharp.", proj
    risk = (f"The chest holds {fm.fmt_lsd(treasury_d)} against {fm.fmt_lsd(upfront_d)} upfront." if after_d < 0 else f"At {fm.fmt_lsd(proj_net)} a month our coffers empty in {runway} months." if proj_net < 0 and runway < 4.0 else
            f"This opens a heavy {fm.fmt_lsd(abs(proj_net))} monthly drain." if proj_net <= -240 else "The shires already grumble; squeezing them harder risks open riot." if (flags & {"harsh_tax", "tallage"}) and unrest_max >= 45 else
            "Sending every sworn knight away leaves your own hall unguarded." if "stripped_hall" in flags else "A lax watch invites night-creepers through the postern." if "lax_watch" in flags and officer == "marshal" else "")
    h = zlib.crc32(f"{info['cid']}:{tid}:{_summary_of(ops)}".encode()) % 100
    if sk < 8: return ("accept", "The tallies look stout enough to my eye; I shall set it down as you bid.", proj) if risk else (("push_back", "My reckoning on the rolls is uneasy and I fear this may strain us.", proj) if h < 30 else ("accept", "Consider it written into the rolls.", proj))
    if sk >= 13: return ("push_back", f"{risk} I advise holding off until our balance improves.", proj) if risk else ("accept", "The reckoning holds sound; I shall carry it out at once.", proj)
    if after_d < 0 or (proj_net < 0 and runway < 2.5) or "stripped_hall" in flags or (risk and not (tr & {"bold", "greedy", "corrupt"}) and h >= 35): return "push_back", f"{risk} Better we weigh the cost twice before sealing it.", proj
    return "accept", "Very well; I will see your orders entered.", proj
def evaluate_batch(conn, pid, officer, title_id, ops, info=None):
    from db import post_engine
    info = info or resolve_officer(conn, pid, officer) or {"cid": "", "name": officer.title(), "role": officer.title(), "officer": officer, "skill": 10, "traits": set()}
    dec, reply, proj = _project_and_judge(conn, pid, officer, title_id, ops, info)
    if (client := (None if post_engine.no_llm() else post_engine.model_client())) is not None:
        try:
            from llm_util import extract_json_block
            sys_p = f"You are {info['name']}, {info['role']} in a 1066 court (traits: {', '.join(sorted(info['traits'])[:4]) or 'plain-spoken'}). Answer your lord's proposed orders as raw JSON with keys decision (accept or push_back) and reply (one or two crisp sentences, no stage directions)."
            resp = client.chat.completions.create(model="default", messages=[{"role": "system", "content": sys_p}, {"role": "user", "content": f"Orders: {_summary_of(ops)}. {proj} Your assessment leans to {dec}: {reply}"}],
                                                  response_format={"type": "json_object"}, max_tokens=130, temperature=0.4, extra_body={"thinking_budget_tokens": 0})
            got = json.loads(extract_json_block(resp.choices[0].message.content or "{}") or "{}")
            if got.get("decision") in ("accept", "push_back") and str(got.get("reply") or "").strip(): return got["decision"], str(got["reply"]).strip()[:280], proj
        except Exception as exc: print(f"[proposals] llm fallback: {exc}")
    return dec, reply, proj
def apply_ops(conn, pid, title_id, ops):
    import knights_api, military_api
    from db import captain, carts, castellans, cogs, econ, feasts, finance_engine as fe, finance_military as fmil, finance_policy as fp, finance_sweep as fsw, finance_works as fw, lieges, manpower, portions, war_engine as we
    if knights_api._c() is None: knights_api.configure(conn)
    base_tid, applied, first_err, wdate = (title_id or lieges.top_title(conn, pid) or ""), 0, "", econ.world_date(conn)[1]
    direct = {"set_tax": lambda t, a: fe.set_tax(conn, pid, t, str(a.get("rate") or "customary")), "work_start": lambda t, a: fw.start_work(conn, pid, t, str(a.get("county_id") or ""), str(a.get("key") or ""), place_id=a.get("place_id") or None, paid_by=str(a.get("paid_by") or "lord")),
              "work_abandon": lambda t, a: fw.abandon_work(conn, pid, t, str(a.get("county_id") or "")), "tallage": lambda t, a: fsw.apply_decision(conn, fe, pid, t, {"kind": "tallage", "args": {"county_id": a.get("county_id") or ""}}, by="decree"),
              "survey": lambda t, a: fp.order_survey(conn, pid, t, str(a.get("county_id") or "")), "barn_sell": lambda t, a: castellans.sell_from_barn(conn, pid, str(a.get("fort_id") or ""), str(a.get("good") or ""), float(a.get("qty") if a.get("qty") is not None else (a.get("units") or 0)), wdate),
              "cart_buy": lambda t, a: carts.buy(conn, pid, t), "cart_sell": lambda t, a: carts.sell(conn, pid, t, str(a.get("cart_id") or "")), "cog_sell": lambda t, a: cogs.sell(conn, pid, t, str(a.get("cog_id") or "")),
              "knight_watch": lambda t, a: captain.set_watch(conn, t, str(a.get("level") or "").strip().lower()), "drill": lambda t, a: fmil.set_drill(conn, pid, t, str(a.get("drill") or "none")), "tier_retinue": lambda t, a: fmil.set_tier_retinue(conn, pid, t, a.get("pct") if a.get("pct") is not None else a.get("tier_retinue_pct")), "company_disband": lambda t, a: fmil.disband_company(conn, pid, t, str(a.get("company_id") or ""))}
    for op in ops:
        k, a = str(op.get("kind") or ""), dict(op.get("args") or {})
        tid, res = str(a.get("title_id") or base_tid), {"ok": False, "reason": f"unknown op {k}"}
        if k in direct: res = direct[k](tid, a)
        elif k == "policy":
            ch = dict(a.get("changes") or {x: v for x, v in a.items() if x != "title_id" and v is not None})
            if (tx := ch.pop("tax", None)) is not None: res = fe.set_tax(conn, pid, tid, str(tx))
            if ch: res = fp.set_policy(conn, pid, tid, **ch)
        elif k in ("portion_set", "castellan", "wedding_tier"):
            st = fe._load_state(conn)
            if k == "portion_set": res = portions.set_setting(conn, st, pid, str(a.get("cid") or ""), a.get("level") if a.get("level") is not None else a.get("setting", "customary"), wdate)
            elif k == "castellan": res = castellans.appoint(conn, st, pid, str(a.get("fort_id") or ""), str(a.get("cid") or ""), wdate)
            else: ok, why = feasts.set_wedding_tier(conn, pid, st, str(a.get("a") or a.get("a_cid") or ""), str(a.get("b") or a.get("b_cid") or ""), str(a.get("tier") or "")); res = {"ok": bool(ok), "reason": why or ""}
            if res.get("ok"): fe._save_state(conn, st)
        elif k in ("knight_duty", "knight_let_go", "knight_raise", "knight_send_for"): res = knights_api.post_knights_act(knights_api.KnightsActBody(action=k[7:], cid=a.get("cid"), duty=a.get("duty")))
        elif k == "knight_muster":
            cur, mcid = list(we.muster_ids_of(conn, title_id=tid)), str(a.get("cid") or "")
            mids = [str(x) for x in a["muster_ids"] if x] if isinstance(a.get("muster_ids"), list) else (([x for x in cur if x != mcid] + ([mcid] if a.get("ride") else [])) if mcid else cur)
            res = we.set_muster_ids(conn, mids, title_id=tid)
        elif k == "workforce_aim":
            cid_c, pool, mst = str(a.get("county_id") or ""), str(a.get("role") or a.get("pool") or ""), manpower.load_state(conn)
            aim = a.get("aim") if a.get("aim") is not None else (a.get("pct") if a.get("pct") is not None else float(manpower.ensure_people(conn, mst, cid_c)["target"].get(pool, 25.0)) + float(a.get("delta") or 0))
            if (ok_t := manpower.set_target(conn, mst, cid_c, pool, float(aim)) is not None): manpower.save_state(conn, mst); military_api._refresh_caps(conn)
            res = {"ok": ok_t, "reason": "" if ok_t else "no such calling"}
        elif k == "company_raise":
            rc = str(a.get("company_id") or ""); ck, loc = str(a.get("kind") or (rc.split(":", 1)[0] if ":" in rc else rc) or "spears"), str(a.get("home_loc") or (rc.split(":", 1)[1] if ":" in rc else ""))
            if not loc: opts = military_api._hire_options(conn, tid, fe._load_state(conn), kinds=(ck,)); loc = opts[0]["home_loc"] if opts else ""
            res = fmil.hire_company(conn, pid, tid, ck, loc, fw._today_ord(conn))
        if res.get("ok"): applied += 1
        elif not first_err: first_err = str(res.get("reason") or res.get("error") or f"{k} failed")
    return applied, first_err
def _settle_eval(conn, pid, bid, officer, cid, name, role, tid, ops, info, now_m):
    dec, reply, _p = evaluate_batch(conn, pid, officer, tid, ops, info); batches = load_batches(conn)
    if dec == "accept":
        applied, err = apply_ops(conn, pid, tid, ops)
        if batches.pop(bid, None) is not None: save_batches(conn, batches)
        return ("error", err, applied, None) if (not applied and err) else ("accepted", reply, applied, None)
    batch = _mk_batch(bid, officer, cid, name, role, tid, ops, reply, "pushed_back", now_m)
    batches[bid] = batch; save_batches(conn, batches); return "pushed_back", reply, 0, batch
def propose_batch(conn, pid, officer, title_id, ops):
    from db import errand_engine, lieges, matter_post as mp, post_engine as pe
    allowed = MARSHAL_OPS if officer == "marshal" else STEWARD_OPS
    clean_ops = [{"kind": str(o.get("kind") or ""), "label": str(o.get("label") or o.get("kind") or ""), "args": dict(o.get("args") or {})} for o in (ops or []) if isinstance(o, dict) and o.get("kind") in allowed]
    if not clean_ops: return {"ok": False, "reason": "No valid orders in proposal."}
    if (blk := mp.order_block(conn, pid)): return {"ok": False, "reason": blk}
    if not (info := resolve_officer(conn, pid, officer)): return {"ok": False, "reason": f"You have no {officer} seated to take those orders."}
    tid, now_m, summary = (title_id or lieges.top_title(conn, pid) or ""), int(pe._now_abs(conn)), _summary_of(clean_ops)
    bid, cid, name, role = f"ob_{officer[:3]}_{zlib.crc32(f'{pid}:{tid}:{now_m}:{summary}'.encode()) & 0xFFFFFFFF:08x}", info["cid"], info["name"], info["role"]
    if mp.face_to_face(conn, pid, cid):
        st, msg, applied, batch = _settle_eval(conn, pid, bid, officer, cid, name, role, tid, clean_ops, info, now_m)
        if st == "error": return {"ok": False, "reason": msg}
        out = {"ok": True, "delivery": "in_room", "status": st, "officer_cid": cid, "officer_name": name, "officer_role": role, "reply": msg}
        return {**out, "applied": applied} if st == "accepted" else {**out, "batch": batch}
    rid, page_why, key, c_args = mp._riders(conn), "", f"order:officer_batch:{bid}", {"batch_id": bid, "officer": officer, "title_id": tid, "ops_json": json.dumps(clean_ops, separators=(",", ":"))}
    if pid not in rid and cid not in rid and not mp._away_fn(conn, None, pid)(cid) and mp._at_home(conn, pid) and pe.place_of_char(conn, pid) == pe.place_of_char(conn, cid):
        if errand_engine._conn is None: errand_engine.configure(conn)
        cc, page_why = errand_engine.page_for_order(cid)
        if cc is not None:
            rec = errand_engine.start_order(cc, cid, {"key": key, "kind": "officer_batch", "batch_id": bid, "args": c_args})
            orecs = mp.riding_orders(conn); orecs[key] = {"kind": "officer_batch", "args": c_args, "letter_id": mp.PAGE_LID + rec["id"], "to": cid, "to_name": name, "sealed_min": int(cc["now_min"])}
            mp._save_omap(conn, mp.ORDER_KEY, orecs, mp.RECORDS_BOUND, "sealed_min")
            line = f"Your page carries your orders to {name}."; batch = _mk_batch(bid, officer, cid, name, role, tid, clean_ops, line, "in_transit", now_m)
            batches = load_batches(conn); batches[bid] = batch; save_batches(conn, batches)
            return {"ok": True, "delivery": "by_page", "route": "by_page", "reason": "by_page", "status": "in_transit", "officer_cid": cid, "officer_name": name, "officer_role": role, "reply": line, "line": line, "batch": batch}
    if pid in rid or not mp._has_post(conn, pid): return {"ok": False, "reason": mp._ON_THE_ROAD if pid in rid else mp._NO_POST_HERE}
    return {"ok": False, "reason": "by_letter", "route": "by_letter", "delivery": "by_letter", "why": page_why, "letter_to": {"cid": cid, "name": name, "role": role},
            "prefill": f"Carry out these orders: {summary}.", "prefill_subject": f"Orders for the {role}", "order": {"key": key, "kind": "officer_batch", "batch_id": bid, "officer": officer, "title_id": tid, "ops": clean_ops, "args": c_args}}
def settle_arrived_batch(conn, pid, reader_cid, args, now_min, letter=None):
    from db import post_engine as pe
    bid, officer, tid = str(args.get("batch_id") or ""), str(args.get("officer") or "steward"), str(args.get("title_id") or "")
    try: ops = (load_batches(conn).get(bid) or {}).get("ops") or json.loads(args.get("ops_json") or "[]")
    except Exception: ops = []
    if not ops: return {"ok": False, "reason": "No orders found in batch."}
    info = resolve_officer(conn, pid, officer)
    name, role = ((info or {}).get("name") or pe._name_of(conn, reader_cid) or officer.title()), ((info or {}).get("role") or officer.title())
    st, msg, _ap, _b = _settle_eval(conn, pid, bid, officer, reader_cid, name, role, tid, ops, info, now_min or pe._now_abs(conn))
    if letter is not None: lmsg = f"I could not carry that out: {msg}" if st == "error" else msg; pe.create_reply(conn, letter, lmsg) or pe.create_letter(conn, reader_cid, pid, lmsg)
    return {"ok": False, "reason": msg} if st == "error" else {"ok": True, "status": st, "reply": msg}
def overrule_batch(conn, pid, batch_id):
    from db import drama_engine as de
    batches = load_batches(conn)
    if not (batch := batches.pop(str(batch_id or ""), None)): return {"ok": False, "reason": "No such pending proposal."}
    save_batches(conn, batches); applied, err = apply_ops(conn, pid, batch.get("title_id") or "", batch.get("ops") or [])
    if (ocid := str(batch.get("officer_cid") or "")) and ocid != pid:
        try: de._bump_edge(conn, ocid, pid, "OPINION_OF", -3)
        except Exception: pass
    return {"ok": False, "reason": err} if (not applied and err) else {"ok": True, "status": "overruled", "officer_name": batch.get("officer_name") or "", "reply": "Your word is final; the orders stand.", "applied": applied}
def withdraw_batch(conn, pid, batch_id):
    from db import matter_post as mp
    bid, batches, orecs = str(batch_id or ""), load_batches(conn), mp.riding_orders(conn)
    batches.pop(bid, None); save_batches(conn, batches)
    if orecs.pop(f"order:officer_batch:{bid}", None) is not None: mp._save_omap(conn, mp.ORDER_KEY, orecs, mp.RECORDS_BOUND, "sealed_min")
    return {"ok": True, "status": "withdrawn"}
def list_pending(conn, pid, officer=None):
    return {"ok": True, "batches": sorted((b for b in load_batches(conn).values() if not officer or b.get("officer") == officer), key=lambda b: int(b.get("created_min") or 0))}
