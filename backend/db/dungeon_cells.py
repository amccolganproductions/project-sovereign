"""dungeon_cells.py — Living Cells: daily prisoner-gaoler interactions, cellmate
gossip, and player-as-captive cell actions (OI-4859).
"""
import json
from db import deed_catalog, deeds, dungeon, post_engine, purse, vampire, vampire_balance, word

CELL_ACT_CD, NPC_BRIBE_CD, PLAYER_BRIBE_CD, CRIED_CAP = 3, 14, 7, 5
SMUGGLE_COST, ESCAPE_BRIBE_COST, BELIEF_BASE = 120, 240, 30
SEVERE_KINDS, BITE_MARK_KEY = ("bite", "prisoner_tortured", "murder", "poison"), "mark:bite"
_STAFF_ORDER = ("guard", "guard_sergeant", "hall_servant", "chambermaid", "porter", "butler", "pantler", "cook", "under_cook")

def _span_on() -> bool:
    try: from db import needs; return bool(getattr(needs, "SPAN_SUSPEND", False))
    except Exception: return False

def _pub(kind: str) -> str: return str(sp.publicity or "") if (sp := deed_catalog.CATALOG.get(kind or "")) else ""
def _doers(conn, did: str) -> list: return [c for c, r in deeds.cast_of(conn, did) if r in ("actor", "partner", "turner", "plotter")]
def _last(rec: dict, key: str) -> int: return int(rec[key]) if rec.get(key) else -10 ** 6
def _mark_cried(rec: dict, *keys: str): rec["cried"] = list(dict.fromkeys([*(rec.get("cried") or ()), *(k for k in keys if k)]))[-CRIED_CAP:]
def _vamp_own_bite(cid: str, d: dict, is_vamp: bool) -> bool:
    return bool(is_vamp and d.get("kind") == "bite" and d.get("victim_id") == cid)

def _char_info(conn, cid: str, now_min: int = 0):
    row = dungeon._one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits, coalesce(c.is_noble, false), c.temp_traits", {"c": cid})
    if not row: return set(), False, False, "", False
    raw = row[3]
    if isinstance(raw, str):
        try: raw = json.loads(raw) if raw else []
        except (TypeError, ValueError): raw = []
    now_i, found, by_cid = int(now_min or 0), False, ""
    for t in (raw if isinstance(raw, list) else ()):
        if isinstance(t, dict) and t.get("trait") in vampire_balance.BITE_MARKS and t.get("source") == vampire_balance.BITE_SOURCE:
            try:
                if int(t.get("until_min") or 0) > now_i: found, by_cid = True, str(t["cond"].get("by") if isinstance(t.get("cond"), dict) and t["cond"].get("by") else by_cid)
            except (TypeError, ValueError): pass
    return set((row[0] or []) + (row[1] or [])), bool(row[2]), found, by_cid, vampire.is_vampire(row[1])

def _fort_staff(conn, fort: str):
    if not fort: return {}, set()
    try:
        from db.household_generator import role_key_of; from db.roster import fort_roster
        by_role, ids = {}, set()
        for r in sorted(fort_roster(conn, fort, deep=True), key=lambda x: x["id"]):
            ids.add(r["id"])
            if rk := role_key_of(list(r.get("roles") or [])): by_role.setdefault(rk, []).append(r["id"])
        return by_role, ids
    except Exception: return {}, set()

def _gaoler_or_guard(conn, fort: str, by_role: dict, excl: set) -> str:
    if fort and (g := dungeon._gaoler_of(conn, fort)) and g not in excl and dungeon._alive(conn, g): return g
    return next((c for rk in ("gaoler", "guard", "guard_sergeant", "porter") for c in (by_role.get(rk) or ()) if c not in excl and dungeon._alive(conn, c)), "")

def _nearby(by_role: dict, excl: set, limit: int = 2) -> list:
    return list(dict.fromkeys(c for rk in _STAFF_ORDER for c in (by_role.get(rk) or ()) if c not in excl))[:limit]

def _officers(conn, captor: str, fort: str, by_role: dict, *, for_bite: bool = False, excl: set = frozenset()) -> list:
    rks = ("guard_sergeant", "steward", "chaplain") if for_bite else ("guard_sergeant", "steward")
    offs = ("marshal", "steward", "chaplain") if for_bite else ("marshal", "steward")
    cands = [c for rk in rks for c in (by_role.get(rk) or ())] + ([o for r in offs if (o := dungeon._officer(conn, captor, r))] if captor else [])
    if fort and (stw := word.steward_of(conn, fort)): cands.append(stw)
    return list(dict.fromkeys(c for c in cands if c and c not in excl and dungeon._alive(conn, c)))

def _hh_rumour(conn, did: str, staff_ids: set, excl: set, is_bite: bool) -> bool:
    if not (pool := sorted(staff_ids - excl)): return False
    bf = " AND coalesce(r.belief, '') <> 'disbelieved'" if deeds.has_word_cols(conn) else ""
    q = (f"MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {{id: $d}}) WHERE c.id IN $ids{bf} RETURN c.id ORDER BY c.id LIMIT 1"
         if did else f"MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) WHERE c.id IN $ids AND d.kind = 'bite'{bf} RETURN c.id ORDER BY c.id LIMIT 1")
    return bool((did or is_bite) and dungeon._one(conn, q, {"d": did, "ids": pool} if did else {"ids": pool}))

def cry_out_belief_score(*, has_bite_mark: bool, corroborated: bool, hh_rumour: bool, gaoler_op: int,
                         gaoler_traits: set, prisoner_noble: bool, prisoner_traits: set, is_occult: bool) -> int:
    s = (BELIEF_BASE + (35 if has_bite_mark else 0) + (20 if corroborated else 0) + (15 if hh_rumour else 0)
         + (-25 if gaoler_op >= 30 else (20 if gaoler_op <= -20 else 0)) + (15 if "Trusting" in gaoler_traits else 0)
         - (20 if (gaoler_traits & {"Cynical", "Callous"}) else 0) + (10 if (is_occult and "Zealous" in gaoler_traits) else 0)
         + (10 if prisoner_noble else 0) + (10 if "Honest" in prisoner_traits else 0) - (25 if (prisoner_traits & {"Lunatic", "Deceitful"}) else 0))
    return max(0, min(100, int(s)))

def _bribe_prob(g_tr: set, op_captor: int, greed: int, *, guarded: bool = False) -> float:
    p = 0.35 + int(greed or 0) / 400.0 - int(op_captor or 0) / 200.0
    p += sum(d for t, d in (("Greedy", 0.35), ("Deceitful", 0.30), ("Arbitrary", 0.15), ("Honest", -0.35), ("Loyal", -0.30), ("Just", -0.20)) if t in g_tr)
    return max(0.0, min(1.0, p * (0.5 if guarded else 1.0)))

def _pick_cry(conn, cid: str, known: list, cried: set, has_mark: bool, mark_by: str, hh_ids: set, *, is_vamp=None):
    if is_vamp is None: is_vamp = vampire.is_vampire_cid(conn, cid)
    cands = sorted(
        (-((2 if d["kind"] == "bite" else 1) + (2 if d.get("victim_id") == cid else 0) + (2 if any(x in hh_ids for x in ds) else 0)), d["id"], d, ds)
        for d in known if d.get("id") and d["id"] not in cried and d.get("kind") in SEVERE_KINDS
        and not _vamp_own_bite(cid, d, is_vamp) and cid not in (ds := _doers(conn, d["id"])))
    if cands:
        d, ds = cands[0][2], cands[0][3]
        return d, d.get("kind") == "bite", (d.get("via") or "") in deeds.UNKNOWN_DOER_VIAS, ds
    return (None, True, True, [mark_by] if mark_by else []) if (has_mark and not is_vamp and BITE_MARK_KEY not in cried) else (None, False, False, [])

def _smuggle_rcpt(conn, cid: str, rec: dict, captor: str) -> str:
    row = dungeon._one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": cid})
    cands = [dungeon.ruler_of_title(conn, rec.get("liege") or ""), *sorted(dungeon._kin_ids(conn, cid)), (row[0] if row and row[0] else "")]
    return next((x for x in cands if x and x not in (cid, captor) and dungeon._alive(conn, x) and not dungeon.edge_of(conn, x)), "")

def _smuggle_letter(conn, sender: str, rcpt: str, captor: str, fort: str, now_min: int, known: list, has_mark: bool, explicit_did: str = ""):
    sname, cname = dungeon._name(conn, sender), (dungeon._name(conn, captor) if captor else "their captor")
    frow = dungeon._one(conn, "MATCH (l:LocationNode {id: $f}) RETURN l.name", {"f": fort}) if fort else None
    where = (frow[0] if frow and frow[0] else "") or "their captor's keep"
    attach = ([explicit_did] if (explicit_did and deeds.via_of(conn, sender, explicit_did) not in ("", *deeds.UNKNOWN_DOER_VIAS)) else []) + [
        d["id"] for d in known if d.get("id") and d.get("via") not in deeds.UNKNOWN_DOER_VIAS
        and (d.get("kind") in SEVERE_KINDS or _pub(d.get("kind")) in ("private", "secret")) and sender not in _doers(conn, d["id"])]
    attach = list(dict.fromkeys(attach))[:3]
    extra = ([f"{sname} bears fresh fang marks at the throat from an unseen attacker in the dark."] if (has_mark and not attach)
             else [f"{sname} reports grave wrongs committed inside {where}."] if attach else [])
    facts = [f"{sname} is held prisoner by {cname} at {where} and writes in secret past the guards to beg aid or ransom.", *extra]
    lid = post_engine.create_letter(conn, sender, rcpt, "", intent="news", origin="smuggled", sent_minute=now_min,
                                    from_place=fort or None, draft={"purpose": "smuggled_plea", "facts": facts})
    if lid and attach and (ltr := post_engine.load_letter(conn, lid)) is not None: ltr["deed_ids"] = attach; post_engine.save_letter(conn, ltr)
    return lid

def _deliver_cry(conn, cid: str, captor: str, pid: str, fort: str, gaoler: str, by_role: dict,
                 score: int, deed, is_bite: bool, unk: bool, real_doers: list, day_ord: int, now_min: int):
    alarmed, did, accused = score >= 70, (deed["id"] if deed else ""), ("" if unk else (real_doers[0] if real_doers else ""))
    excl = {cid, pid, captor, gaoler} | ({accused} if accused else set())
    peers, offs = _nearby(by_role, excl, limit=2), (_officers(conn, captor, fort, by_role, for_bite=is_bite, excl=excl) if alarmed else [])
    if did:
        for h in dict.fromkeys(x for x in [gaoler, *peers, *offs] if x and x not in {cid, captor, accused}):
            deeds.learn(conn, h, did, "told_unknown" if unk else "told", now_min, source=cid, belief="heard", queue=False)
    else:
        from db import crime_actions
        mem = f"{dungeon._name(conn, cid)} cried out in the cells bearing fresh fang marks at the throat, swearing something bled them in the dark."
        for h in dict.fromkeys(x for x in [gaoler, *(offs if alarmed else peers[:1])] if x and x not in {cid, pid, captor}):
            crime_actions._bite_memory(conn, h, cid, f"mem_cell_marks_{h}_{cid}_{day_ord}", mem, day_ord * 1440 + 480)
    if captor == pid and pid and (pid not in real_doers) and not _span_on():
        fact, subjs = ((f"In the cells, {word.tok(cid)} cries out accusing {word.tok(accused)} of {deed.get('kind', 'a crime').replace('_', ' ')}.", [s for s in (accused, cid) if s and s != pid])
                       if (did and not unk and accused) else
                       (f"In the cells, {word.tok(cid)} cries out showing fresh fang marks at the throat, unable to name who crept down in the dark.", [cid]) if is_bite
                       else (f"In the cells, {word.tok(cid)} cries out of a hidden crime in the keep.", [cid]))
        word.send_word(conn, facts=[fact], subjects=subjs, origin_id=fort, scope=word.HOUSEHOLD, kind="cell_whisper", bearer=gaoler or None,
                       at_minute=now_min, urgent=alarmed, deed_id=(did if (did and not unk) else None), belief=({did: "heard"} if (did and not unk) else None))

def _refuse_bribe(conn, cid: str, guard: str, captor: str, pid: str, fort: str, rec: dict, day_ord: int, now_min: int):
    b_did = deeds.record(conn, "bribery", cid, victim_id=guard, place_id=rec.get("room") or "", fort_id=fort,
                         minute=now_min, deed_id=f"deed_bribery_{deeds.h(f'{cid}|{guard}|{day_ord}')}")
    if captor and guard != captor: dungeon._bump(conn, guard, captor, "OPINION_OF", 2)
    if captor == pid and pid and not _span_on():
        word.send_word(conn, facts=[f"In the keep, {word.tok(cid)} tried to bribe {word.tok(guard)} with silver and was refused."],
                       subjects=[cid, guard], origin_id=fort, scope=word.HOUSEHOLD, kind="bribe_reported", bearer=guard, at_minute=now_min, deed_id=b_did)
    elif captor and captor != pid and b_did:
        deeds.learn(conn, captor, b_did, "told", now_min, source=guard, belief="believed", queue=False)

def _npc_bribe(conn, st: dict, cid: str, rec: dict, guard: str, g_tr: set, g_op: int, captor: str, pid: str,
               fort: str, day_ord: int, now_min: int, kn: list, has_mark: bool, summary: dict, *, house_only: bool):
    offer = "smuggle" if (house_only or purse.balance(conn, (purse.CHAR, cid)) < ESCAPE_BRIBE_COST) else "escape"
    rcpt = _smuggle_rcpt(conn, cid, rec, captor) if offer == "smuggle" else ""
    if offer == "smuggle" and not rcpt: return st
    cost, rec["cell_act"], rec["bribe_day"] = (ESCAPE_BRIBE_COST if offer == "escape" else SMUGGLE_COST), day_ord, day_ord
    if dungeon.h01(f"{'house' if house_only else 'cell'}_bribe|{cid}|{day_ord}") < _bribe_prob(
            g_tr, g_op, int(dungeon._values(conn, guard).get("greed") or 0), guarded=bool(house_only and rec.get("guarded"))):
        if purse.transfer(conn, (purse.CHAR, cid), (purse.CHAR, guard), cost, why="cell_bribe") >= cost:
            deeds.record(conn, "bribe_taken", guard, partner_ids=[cid], place_id=rec.get("room") or "", fort_id=fort,
                         minute=now_min, deed_id=f"deed_bribe_taken_{deeds.h(f'{guard}|{cid}|{day_ord}')}")
            summary["bribed"] += 1
            if offer == "escape":
                rec["bribe_boost"] = day_ord
                if dungeon.h01(f"bribe_esc|{cid}|{day_ord}") < 0.25:
                    dungeon.save_state(conn, st); dungeon.escape(conn, cid, day_ord, method="bribe", gaoler=guard, noisy=False)
                    return dungeon.load_state(conn)
            else: summary["smuggled"] += int(bool(_smuggle_letter(conn, cid, rcpt, captor, fort, now_min, kn, has_mark)))
    else: _refuse_bribe(conn, cid, guard, captor, pid, fort, rec, day_ord, now_min)
    return st

def daily_step(conn, day_ord: int, events=None) -> dict:
    """Daily living-cells pass: cellmate gossip + prisoner-gaoler actions."""
    day_ord, summary = int(day_ord), {"cried": 0, "leaked": 0, "bribed": 0, "smuggled": 0, "gossiped": 0}
    st = dungeon.load_state(conn)
    if int(st.get("cell_day") or 0) >= day_ord: return summary
    st["cell_day"] = day_ord
    pid, now_min = dungeon.player_id(conn) or "", dungeon._now_min(conn)
    edged = {r[0] for r in dungeon._rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) WHERE NOT coalesce(c.is_dead, false) RETURN c.id")}
    active = [c for c in sorted(edged) if c != pid and isinstance(st["p"].get(c), dict)]
    if not active: dungeon.save_state(conn, st); return summary
    sc, kc, ic, cc, rooms, corrob = {}, {}, {}, {}, {}, {}
    staff = lambda f: sc.setdefault(f, _fort_staff(conn, f))
    known = lambda c: kc.setdefault(c, deeds.known_by(conn, c, limit=None))
    info = lambda c: ic.setdefault(c, _char_info(conn, c, now_min))
    counc = lambda cap: cc.setdefault(cap, {r[0] for r in dungeon._rows(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p AND NOT coalesce(c.is_dead, false) RETURN c.id", {"p": cap})} if cap else set())
    for cid in active:
        if (r := st["p"][cid]).get("place") == "cell" and r.get("fort") and r.get("room"):
            rooms.setdefault((r["fort"], r["room"]), []).append(cid)
    for (fort, _rm), grp in sorted(rooms.items()):
        if len(grp) < 2: continue
        cap0 = st["p"][grp[0]].get("captor") or dungeon.captor_of(conn, grp[0])
        hh = staff(fort)[1] | counc(cap0) | ({cap0} - {""})
        for a in grp:
            a_vamp = info(a)[4]
            share = sorted((d["id"], d.get("via") or "") for d in known(a)
                           if d.get("id") and (d.get("kind") in SEVERE_KINDS or _pub(d.get("kind")) in ("private", "secret"))
                           and not _vamp_own_bite(a, d, a_vamp) and a not in (ds := _doers(conn, d["id"]))
                           and (any(x in hh for x in ds) or d.get("victim_id") == a or d.get("fort_id") == fort))
            for b in grp:
                if b == a: continue
                sent = 0
                for did, avia in share:
                    if not deeds.via_of(conn, b, did) and deeds.learn(conn, b, did, "told_unknown" if avia in deeds.UNKNOWN_DOER_VIAS else "told", now_min, source=a, belief="heard", queue=False):
                        summary["gossiped"] += 1; kc.pop(b, None); sent += 1
                        if sent >= 2: break
    for cid in active:
        if not (fort := st["p"][cid].get("fort") or ""): continue
        c_vamp = info(cid)[4]
        seen_c = set(st["p"][cid].get("cried") or ()) | ({BITE_MARK_KEY} if (info(cid)[2] and not c_vamp) else set())
        for d in known(cid):
            if d.get("kind") in SEVERE_KINDS and d.get("id") and not _vamp_own_bite(cid, d, c_vamp):
                seen_c |= {d["id"], *([BITE_MARK_KEY] if d["kind"] == "bite" else [])}
        bag = corrob.setdefault(fort, {})
        for k in seen_c: bag[k] = bag.get(k, 0) + 1
    for cid in active:
        rec = st["p"].get(cid)
        if not isinstance(rec, dict) or day_ord - _last(rec, "cell_act") < CELL_ACT_CD: continue
        place, fort, captor = rec.get("place") or "seat", rec.get("fort") or "", rec.get("captor") or dungeon.captor_of(conn, cid)
        if place not in ("cell", "house") or not fort: continue
        by_role, f_ids = staff(fort)
        hh_ids, (p_tr, p_nob, has_mark, mark_by, p_vamp), kn = f_ids | counc(captor) | ({captor} - {""}), info(cid), known(cid)
        if p_vamp: has_mark, kn = False, [d for d in kn if not _vamp_own_bite(cid, d, True)]
        if place == "house":
            if day_ord - _last(rec, "bribe_day") >= NPC_BRIBE_CD and purse.balance(conn, (purse.CHAR, cid)) >= SMUGGLE_COST:
                griev = dungeon._score(conn, cid, captor, "OPINION_OF") <= -20 or any(
                    (d.get("kind") in SEVERE_KINDS or _pub(d.get("kind")) in ("private", "secret")) and any(x in hh_ids for x in _doers(conn, d.get("id") or "")) for d in kn)
                guard = (_nearby(by_role, {cid, pid, captor}, limit=1) or [_gaoler_or_guard(conn, fort, by_role, {cid, pid, captor})])[0]
                if griev and guard:
                    st = _npc_bribe(conn, st, cid, rec, guard, info(guard)[0], dungeon._score(conn, guard, captor, "OPINION_OF"), captor, pid, fort, day_ord, now_min, kn, has_mark, summary, house_only=True)
            continue
        if not (gaoler := _gaoler_or_guard(conn, fort, by_role, {cid, pid, captor})): continue
        g_tr, g_op = info(gaoler)[0], dungeon._score(conn, gaoler, captor, "OPINION_OF")
        deed, is_bite, unk, rdoers = _pick_cry(conn, cid, kn, set(rec.get("cried") or ()), has_mark, mark_by, hh_ids, is_vamp=p_vamp)
        if deed is not None or is_bite:
            did, c_key = (deed["id"] if deed else ""), (deed["id"] if deed else BITE_MARK_KEY)
            is_occ = bool(is_bite or (deed and any(w in str(deed.get("ref_id") or "").lower() for w in ("witch", "vampire"))))
            score = cry_out_belief_score(has_bite_mark=bool(has_mark and is_bite), corroborated=(corrob.get(fort, {}).get(c_key, 0) >= 2),
                                         hh_rumour=_hh_rumour(conn, did, f_ids, {cid, pid, captor, gaoler}, is_bite),
                                         gaoler_op=g_op, gaoler_traits=g_tr, prisoner_noble=p_nob, prisoner_traits=p_tr, is_occult=is_occ)
            rec["cell_act"] = day_ord
            _mark_cried(rec, c_key, BITE_MARK_KEY if (did and is_bite and has_mark) else "")
            if score < 35: dungeon._bump(conn, cid, gaoler, "OPINION_OF", -5)
            else: _deliver_cry(conn, cid, captor, pid, fort, gaoler, by_role, score, deed, is_bite, unk, rdoers, day_ord, now_min); summary["cried"] += 1
            continue
        if dungeon._score(conn, cid, captor, "OPINION_OF") <= -20:
            leaks = sorted((d["id"], d.get("via") or "", ds) for d in kn if d.get("id") and _pub(d.get("kind")) in ("private", "secret")
                           and cid not in (ds := _doers(conn, d["id"])) and any(x in hh_ids for x in ds) and not deeds.via_of(conn, gaoler, d["id"]))
            if leaks and dungeon.h01(f"cell_leak|{cid}|{day_ord}") < (0.25 + (0.15 if (p_tr & {"Vengeful", "Deceitful"}) else 0.0)):
                did, dvia, ds = leaks[0]
                for tgt in [gaoler, *_nearby(by_role, {cid, pid, captor, gaoler, *ds}, limit=1)]:
                    deeds.learn(conn, tgt, did, "told_unknown" if dvia in deeds.UNKNOWN_DOER_VIAS else "told", now_min, source=cid, belief="heard", queue=False)
                rec["cell_act"] = day_ord; summary["leaked"] += 1; continue
        if day_ord - _last(rec, "bribe_day") >= NPC_BRIBE_CD and purse.balance(conn, (purse.CHAR, cid)) >= SMUGGLE_COST:
            st = _npc_bribe(conn, st, cid, rec, gaoler, g_tr, g_op, captor, pid, fort, day_ord, now_min, kn, has_mark, summary, house_only=False)
    dungeon.save_state(conn, st)
    return summary

def _smuggle_targets(conn, pid: str, captor: str) -> list:
    from db import diplomacy as dp
    seen, out = {pid, captor}, []
    add = lambda c, rel: (c and c not in seen and dungeon._alive(conn, c) and not dungeon.edge_of(conn, c)
                          and (seen.add(c) or out.append({"cid": c, "name": dp.label_of(conn, pid, c) or dungeon._name(conn, c), "rel": rel})))
    for s in dungeon._spouses(conn, pid): add(s, "Spouse")
    for k in sorted(dungeon._kin_ids(conn, pid)): add(k, "Kin")
    for (tid,) in dungeon._rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(:TitleNode)-[:DE_FACTO_VASSAL_OF]->(u:TitleNode) RETURN DISTINCT u.id ORDER BY u.id", {"p": pid}): add(dungeon.ruler_of_title(conn, tid), "Liege")
    for cid, roles in dungeon._rows(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p AND NOT coalesce(c.is_dead, false) RETURN c.id, c.roles ORDER BY c.id", {"p": pid}): add(cid, next((str(r) for r in (roles or []) if str(r) not in ("Resident", "Household", "Player")), "Council"))
    for (cid,) in dungeon._rows(conn, "MATCH (a:Character {id: $p})-[:IS_FRIEND]-(b:Character) WHERE NOT coalesce(b.is_dead, false) RETURN DISTINCT b.id ORDER BY b.id", {"p": pid}): add(cid, "Ally")
    return out[:8]

def player_cell_actions(conn, pid: str) -> dict:
    if conn is None or not pid or not dungeon.held(conn, pid):
        return {"can_cry_out": False, "cry_why": "You are not held captive.", "can_smuggle": False, "smuggle_cost_d": SMUGGLE_COST,
                "smuggle_why": "You are not held captive.", "smuggle_targets": [], "can_bribe_escape": False, "escape_cost_d": ESCAPE_BRIBE_COST, "escape_why": "You are not held captive."}
    rec, today, now_min = dungeon.rec_of(conn, pid, adopt=False), dungeon.today_ord(conn), dungeon._now_min(conn)
    captor, fort = rec.get("captor") or dungeon.captor_of(conn, pid), rec.get("fort") or ""
    cry_cd, bribe_cd = max(0, CELL_ACT_CD - (today - _last(rec, "cell_act"))), max(0, PLAYER_BRIBE_CD - (today - _last(rec, "bribe_day")))
    _pt, _pn, has_mark, mark_by, _pv = _char_info(conn, pid, now_min)
    deed, is_bite, _u, _d = _pick_cry(conn, pid, deeds.known_by(conn, pid, limit=None), set(rec.get("cried") or ()),
                                      has_mark, mark_by, (_fort_staff(conn, fort)[1] if fort else set()) | ({captor} if captor else set()), is_vamp=False)
    can_cry, targets, bal = (cry_cd == 0 and (deed is not None or is_bite)), _smuggle_targets(conn, pid, captor), purse.balance(conn, (purse.CHAR, pid))
    cd = lambda n, w: f"Wait {n} more day{'s' if n != 1 else ''} before {w}."
    return {
        "can_cry_out": can_cry, "cry_why": cd(cry_cd, "calling the guards") if cry_cd else ("" if can_cry else "You have no crime or fresh mark to cry out against your captor."),
        "can_smuggle": bribe_cd == 0 and bal >= SMUGGLE_COST and bool(targets), "smuggle_cost_d": SMUGGLE_COST,
        "smuggle_why": cd(bribe_cd, "bribing a guard") if bribe_cd else (f"Requires {dungeon._lsd(SMUGGLE_COST)} in your personal purse." if bal < SMUGGLE_COST else ("No free kin, liege, or councillor to write to." if not targets else "")),
        "smuggle_targets": targets, "can_bribe_escape": bribe_cd == 0 and bal >= ESCAPE_BRIBE_COST, "escape_cost_d": ESCAPE_BRIBE_COST,
        "escape_why": cd(bribe_cd, "bribing a guard") if bribe_cd else (f"Requires {dungeon._lsd(ESCAPE_BRIBE_COST)} in your personal purse." if bal < ESCAPE_BRIBE_COST else ""),
    }

def player_captive_act(conn, pid: str, action: str, *, target_cid: str = "", deed_id: str = "") -> dict:
    ans = lambda ok, out, line, esc=False: {"ok": ok, "action": action, "escaped": esc, "outcome": out, "line": line, "why_not": "" if ok else line}
    if conn is None or not pid or not dungeon.held(conn, pid): return ans(False, "blocked", "You are not held captive.")
    if action not in ("cry_out", "bribe_letter", "bribe_escape"): return ans(False, "blocked", "Unknown captive action.")
    st = dungeon.load_state(conn)
    if pid not in st["p"]: dungeon.rec_of(conn, pid, adopt=True); st = dungeon.load_state(conn)
    rec, today, now_min, e = st["p"][pid], dungeon.today_ord(conn), dungeon._now_min(conn), dungeon.edge_of(conn, pid)
    ctop, captor, fort, place = rec.get("top") or (e[0] if e else ""), rec.get("captor") or dungeon.captor_of(conn, pid), rec.get("fort") or "", rec.get("place") or "seat"
    by_role, f_ids = _fort_staff(conn, fort) if fort else ({}, set())
    gaoler = _gaoler_or_guard(conn, fort, by_role, {pid, captor}) if fort else ""
    if gaoler: g_tr, g_op, g_gr = _char_info(conn, gaoler)[0], dungeon._score(conn, gaoler, captor, "OPINION_OF"), int(dungeon._values(conn, gaoler).get("greed") or 0)
    else:
        vr = dungeon.h01(f"vguard|{ctop}|{today}")
        g_tr, g_op, g_gr = ({"Greedy"} if vr < 0.25 else {"Honest"} if vr > 0.75 else set()), int((dungeon.h01(f"vguard_op|{ctop}|{today}") - 0.5) * 60), int((dungeon.h01(f"vguard_gr|{ctop}|{today}") - 0.3) * 60)
    p_tr, p_nob, has_mark, mark_by, _pv = _char_info(conn, pid, now_min)
    kn = deeds.known_by(conn, pid, limit=None)
    if action == "cry_out":
        if today - _last(rec, "cell_act") < CELL_ACT_CD: return ans(False, "cooldown", "You must wait before calling the guards again.")
        deed = deeds.get(conn, deed_id) if (deed_id and deeds.via_of(conn, pid, deed_id) and pid not in _doers(conn, deed_id)) else None
        deed, is_bite, unk, rdoers = ((deed, deed.get("kind") == "bite", deeds.via_of(conn, pid, deed_id) in deeds.UNKNOWN_DOER_VIAS, _doers(conn, deed_id))
                                      if deed else _pick_cry(conn, pid, kn, set(rec.get("cried") or ()), has_mark, mark_by, f_ids | ({captor} if captor else set()), is_vamp=False))
        if deed is None and not is_bite: return ans(False, "blocked", "You have no crime or fresh mark to cry out against your captor.")
        did = deed["id"] if deed else ""
        is_occ = bool(is_bite or (deed and any(w in str(deed.get("ref_id") or "").lower() for w in ("witch", "vampire"))))
        score = cry_out_belief_score(has_bite_mark=bool(has_mark and is_bite), corroborated=False, hh_rumour=_hh_rumour(conn, did, f_ids, {pid, captor, gaoler}, is_bite),
                                     gaoler_op=g_op, gaoler_traits=g_tr, prisoner_noble=p_nob, prisoner_traits=p_tr, is_occult=is_occ)
        rec["cell_act"] = today; _mark_cried(rec, did or BITE_MARK_KEY, BITE_MARK_KEY if (did and is_bite and has_mark) else ""); dungeon.save_state(conn, st)
        if score < 35:
            if gaoler: dungeon._bump(conn, gaoler, pid, "OPINION_OF", -5)
            return ans(True, "dismissed", "The guard scoffs through the grate and bids you hold your tongue.")
        if fort and gaoler: _deliver_cry(conn, pid, captor, "", fort, gaoler, by_role, score, deed, is_bite, unk, rdoers, today, now_min)
        elif captor and score >= 70:
            offs = [r[0] for r in dungeon._rows(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $cap AND NOT coalesce(c.is_dead, false) RETURN c.id ORDER BY c.id LIMIT 3", {"cap": captor}) if r[0] not in (pid, captor)]
            if did:
                for ocid in offs: deeds.learn(conn, ocid, did, "told_unknown" if unk else "told", now_min, source=pid, belief="heard", queue=False)
            elif is_bite:
                from db import crime_actions
                mem = f"{dungeon._name(conn, pid)} cried out from captivity bearing fresh fang marks at the throat, naming no attacker."
                for ocid in offs[:2]: crime_actions._bite_memory(conn, ocid, pid, f"mem_cell_marks_{ocid}_{pid}_{today}", mem, today * 1440 + 480)
        return ans(True, "alarmed" if score >= 70 else "whisper", "Your cries alarm the watch; word carries quickly to the keep's officers." if score >= 70 else "Your outcry troubles the watch; muted whispers begin to pass along the corridor.")
    if today - _last(rec, "bribe_day") < PLAYER_BRIBE_CD: return ans(False, "cooldown", "You must wait before approaching the guards with silver again.")
    cost = SMUGGLE_COST if action == "bribe_letter" else ESCAPE_BRIBE_COST
    if purse.balance(conn, (purse.CHAR, pid)) < cost: return ans(False, "blocked", f"Requires {dungeon._lsd(cost)} in your personal purse.")
    rcpt = (target_cid or (t[0]["cid"] if (t := _smuggle_targets(conn, pid, captor)) else "")) if action == "bribe_letter" else ""
    if action == "bribe_letter" and (not rcpt or rcpt in (pid, captor) or not dungeon._alive(conn, rcpt)):
        return ans(False, "blocked", "Choose a living recipient outside your captor's hand.")
    rec["bribe_day"] = rec["cell_act"] = today; dungeon.save_state(conn, st)
    if dungeon.h01(f"pl_{action}|{pid}|{today}|{target_cid}") < _bribe_prob(g_tr, g_op, g_gr, guarded=bool(place == "house" and rec.get("guarded"))):
        if purse.transfer(conn, (purse.CHAR, pid), (purse.CHAR, gaoler) if gaoler else None, cost, why=f"player_{action}") < cost:
            return ans(False, "blocked", "Insufficient coin in your personal purse.")
        if gaoler:
            deeds.record(conn, "bribe_taken", gaoler, partner_ids=[pid], place_id=rec.get("room") or "", fort_id=fort,
                         minute=now_min, deed_id=f"deed_bribe_taken_{deeds.h(f'{gaoler}|{pid}|{today}')}")
        if action == "bribe_letter":
            _smuggle_letter(conn, pid, rcpt, captor, fort, now_min, kn, has_mark, explicit_did=deed_id)
            return ans(True, "smuggled", f"The guard pockets {dungeon._lsd(cost)} and slips your plea past the gate to {dungeon._name(conn, rcpt)}.")
        if place in ("chamber", "house") and captor:
            if p_did := deeds.record(conn, "parole_broken", pid, victim_id=captor, place_id=rec.get("room") or "", fort_id=fort,
                                     minute=now_min, crime_key="", deed_id=f"deed_parole_broken_{deeds.h(f'{pid}|{captor}|{today}')}"):
                deeds.learn(conn, captor, p_did, "told", now_min, source=gaoler or "", belief="believed", queue=False)
        _release_escaped_player(conn, pid, today)
        return ans(True, "escaped", f"Your silver ({dungeon._lsd(cost)}) draws the bolt. Under cover of dark you slip clear of your captor's walls.", esc=True)
    if gaoler: _refuse_bribe(conn, pid, gaoler, captor, "", fort, rec, today, now_min)
    if captor: dungeon._bump(conn, captor, pid, "OPINION_OF", -10 if action == "bribe_escape" else -5)
    if action == "bribe_escape" and place in ("chamber", "house"):
        _demote_player_to_cell(conn, pid, fort)
        return ans(True, "refused_celled", "The guard refuses your silver and informs your captor; your chamber is revoked and you are thrown into the cells.")
    return ans(True, "refused", "The guard refuses your silver and reports the attempt to your captor.")

def _release_escaped_player(conn, pid: str, today: int):
    we = dungeon._we()
    had_cap = bool((we._load_state(conn) or {}).get("captivity"))
    dungeon.release(conn, pid, "escaped", today, send_home=False)
    if had_cap: dungeon._pay_off_player(conn, today)
    else:
        try:
            from player_api import primary_seat; from db import heir_travel
            if (sid := primary_seat(conn, pid)[0]) and (f := we._county_fort(conn, sid)): heir_travel.place_player_headless(conn, pid, f, reason="escaped from captivity")
        except Exception: pass
    if dungeon.edge_of(conn, pid): dungeon.release(conn, pid, "escaped", today, send_home=False)
    try: from db import matters; matters.bump_epoch()
    except Exception: pass

def _demote_player_to_cell(conn, pid: str, fort: str):
    st = dungeon.load_state(conn)
    if not isinstance(rec := st["p"].get(pid), dict): return
    rec["place"] = "cell"; rec.pop("guarded", None)
    if fort and dungeon._keep_structure(conn, fort):
        from db import crime_actions
        live = dungeon._live_locations()
        occ = {**(live or {}), **{c: p["room"] for c, p in (st.get("p") or {}).items() if c != pid and p.get("fort") == fort and p.get("room")}}
        if cell := crime_actions.pick_cell(conn, fort, pid, occ):
            try:
                from db import heir_travel
                placed = heir_travel.place_player_headless(conn, pid, cell[0], locations=live, reason="moved to cell")
                if isinstance(live, dict): live[pid] = placed
                rec["room"] = str(placed or cell[0])
            except Exception: dungeon._set_loc(conn, pid, cell[0]); rec["room"] = cell[0]
    dungeon.save_state(conn, st)
