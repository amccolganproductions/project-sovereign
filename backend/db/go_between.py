"""GO-BETWEENS AND SWORN WITNESSES (cases C5g-2a, plan 10j 3 and 5).

The player's two bought hands on a matter he has made or means to bring:
  * a GO-BETWEEN (`spread_for_me`): a bribery attempt on the soul addressed. Won, the coin moves
    (parley_turn's bribe path - never here), he learns the tale (told, source the payer), a
    `suborned` deed ties payer and go-between (the weak link; not a crime by itself - the law
    names no subornation), and a record in finance_state["go_betweens"] lets daily_step tell it to
    up to CAP_PER_DAY souls a day he knows, source HIM, until RUN_DAYS are out.
  * a SWORN WITNESS (`swear_to`): persuasion / bribery / intimidation on the soul addressed over an
    open case. Won, detail.sworn gains {cid, suborned, how, by} (one per witness per case); a witness
    who did not truly see it is offered, on what_saw, the very option an honest eyewitness gets (a `saw`
    naming the accused; testimony._menu reads detail.sworn[].suborned - no frozen cover story, so the
    lord cannot tell him from an honest eyewitness); bought or frightened leaves a `suborned` deed
    (a crime: perjury). Lost, a keyed chance the refusing witness HOLDS the attempt (he saw the player
    try; never a doer of it), so he may carry it to the lord or the court.
arm() validates before any roll or coin and returns {"ok": False, "reason", "line"} on a refusal.
The attempt rides the existing pipeline: main._deed_chips -> arm() builds the attempt token (with
`task`), parley_turn._run_challenge rolls it, and settle() applies the band. No second dice path.
"""
import json

CAP_PER_DAY = 2
RUN_DAYS = 10
SWORN_CAP = 6
KEEP_RECS = 8
SWEAR_MODES = ("persuasion", "bribery", "intimidation")
_HOW = {"persuasion": "asked", "bribery": "paid", "intimidation": "threatened"}
LOST_TELL_P = 0.35
WON = ("success", "partial_success")


def _h01(key):
    from db import justice_engine as je
    return je.h01(key)


def _rows(conn, q, p=None):
    from db import justice_engine as je
    return je._rows(conn, q, p or {})


def _holds(conn, cid, deed_id):
    """The via a soul holds a deed by, '' when he holds it not or only unknown / disbelieved."""
    from db import deeds
    wc = deeds.has_word_cols(conn)
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via"
                 + (", coalesce(r.belief, '')" if wc else ""), {"c": cid, "d": deed_id})
    if not rows:
        return ""
    via = rows[0][0] or ""
    if via in deeds.UNKNOWN_DOER_VIAS \
            or deeds.belief_of(via, rows[0][1] if wc else "") == "disbelieved":
        return ""
    return via


def _alleged(conn, deed_id, case=None, pid=""):
    """Whom the matter names: the case's accused when set, else (with `pid`, the lord) the first doer
    the Deeds book SHOWS him (matters._shown_doers - a tale and a true deed with the same telling name
    the same man; FR11c N3), else ''. Without `pid` (NPC-side callers) the old reading: the actor of
    a RUMOUR (ALLEGED_IN) only - never the real culprit of an unsolved crime."""
    from db import deeds
    from db import justice_engine as je
    # FR13 N6: for the lord, an unfaced by-face case names no one (accused_id is the true actor)
    acc = (je.accused_shown(case) if pid else (case or {}).get("accused_id") or "") if case else ""
    if acc:
        return acc
    if pid:
        from db import matters
        return next(iter(matters._shown_doers(conn, pid, deed_id)), "")
    d = deeds.get(conn, deed_id) if deed_id else None
    if not d or not d.get("rumour"):
        return ""
    return next((c for c, r in deeds.cast_of(conn, deed_id) if r == "actor"), "")


def _shown_cast(conn, pid, deed_id):
    """The deed's cast as the lord is shown it: the doers matters._shown_doers names him and the
    wronged (victim) - one reading for a tale and a true deed. Never a hidden role."""
    from db import deeds, matters, plots
    if not deed_id:
        return []
    shown = list(matters._shown_doers(conn, pid, deed_id))
    if deeds.via_of(conn, pid, deed_id):
        cast = plots.exposed_cast(deeds.get(conn, deed_id), deeds.cast_of(conn, deed_id))
        shown += [c for c, r in cast if r == "victim" and c]
    return [c for c in dict.fromkeys(shown) if c]


def _gold(conn, cid):
    r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
    return int(r[0][0] or 0) if r else 0


def _refuse(reason, line=""):
    return {"ok": False, "reason": reason, "line": line}


def _bad_target(conn, pid, target_cid):
    """The target is the player, dead or in gaol (arm's shared door)."""
    from db import dungeon, justice_engine as je
    return target_cid == pid or je._dead(conn, target_cid) or bool(dungeon.edge_of(conn, target_cid))


def arm(conn, pid, target_cid, tok):
    """Validate a spread_for_me / swear_to chip -> {"ok", "attempt"} | {"ok": False, "reason", "line"}.
    EVERY check runs before any roll or coin (a refused chip costs nothing); `line` is the fixed
    narration main shows. The attempt is the ordinary token plus `task` (settled by settle())."""
    from db import justice_engine as je, deeds
    verb = str(tok.get("verb") or "").strip().lower()
    if not target_cid or target_cid == pid:
        return _refuse("no one to put it to")
    try:
        amount = max(0, int(tok.get("amount") or 0))
    except (TypeError, ValueError):
        amount = 0
    if verb == "spread_for_me":
        did = str(tok.get("deed_id") or "").strip()
        if not did or not _holds(conn, pid, did):
            return _refuse("you hold no such tale")
        if amount < 1:
            return _refuse("an empty promise buys no tongue")
        # FR11c N3: only the cast the lord is SHOWN (doers per the Deeds book, and the wronged) - never
        # a hidden beneficiary / turner / ringleader, whose refusal here would name him for nothing
        cast = set(_shown_cast(conn, pid, did))
        if _bad_target(conn, pid, target_cid) or target_cid in cast:
            return _refuse("he would not carry that tale", "*They cannot carry that.*")
        day = int(deeds._now(conn)) // 1440
        from db import finance_engine as fe
        if any(r.get("cid") == target_cid and r.get("deed_id") == did and int(r.get("until_day") or 0) >= day
               for r in fe._load_state(conn).get("go_betweens") or ()):
            return _refuse("already carrying it", "*They are already carrying it for you.*")
        if not [c for c in _knows(conn, target_cid) if c not in cast and c not in (target_cid, pid)]:
            return _refuse("he knows no one to tell", "*They know no one to tell it to.*")
        if _gold(conn, pid) < amount:
            return _refuse("purse too thin", "*Your purse cannot cover what you offer.*")
        return {"ok": True, "attempt": {
            "target_cid": target_cid, "ctype": "bribery", "stake": "favour", "amount": amount,
            "task": {"kind": "spread", "deed_id": did}}}
    if verb == "swear_to":
        cid_ = str(tok.get("case_id") or "").strip()
        mode = str(tok.get("mode") or "").strip().lower()
        case = je.case_of(conn, cid_) if cid_ else None
        if mode not in SWEAR_MODES or not case \
                or case.get("state") not in ("inquiry", "accused", "bound_over"):
            return _refuse("there is no open matter to swear to")
        import cases_api
        if cid_ not in {k["case_id"] for k in cases_api.known_cases(conn, pid)}:
            return _refuse("there is no open matter to swear to")
        did = je._deed_id_of(conn, case)
        if not _alleged(conn, did, case, pid):
            return _refuse("no one is named", "*There is no one named in it to swear against.*")
        cast = {je.accused_shown(case), case.get("accuser_id"), case.get("victim_id")}   # FR13 N6
        if did:     # FR11c N3: the shown cast, tale or true deed alike (no `rumour` branch)
            cast |= set(_shown_cast(conn, pid, did))
        if _bad_target(conn, pid, target_cid) or target_cid in cast:
            return _refuse("that soul cannot swear to it", "*They cannot swear to that.*")
        det = case.get("detail_obj") or {}
        if any(isinstance(x, dict) and x.get("cid") == target_cid for x in det.get("sworn") or ()):
            return _refuse("already sworn", "*They have already agreed to swear.*")
        from db import case_board
        if target_cid in (det.get("cracked") or ()) or case_board.cracked(conn, target_cid, cid_, "what_saw"):
            return _refuse("he has been broken on it", "*They cannot swear to that.*")
        if mode == "bribery" and amount < 1:
            return _refuse("an empty promise buys no oath")
        if mode == "bribery" and _gold(conn, pid) < amount:
            return _refuse("purse too thin", "*Your purse cannot cover what you offer.*")
        saw = _holds(conn, target_cid, did) == "saw" if did else False       # the hidden truth: server only
        # NO ORACLE: the roll reads only what the lord KNOWS - a `saw` testimony of this man on this case
        told = any(a == target_cid and "claim:saw" in f
                   for _d, a, f in case_board._testimony_rows(conn, pid, cid_))
        return {"ok": True, "attempt": {
            "target_cid": target_cid, "ctype": mode, "stake": "small" if told else "against",
            "amount": amount if mode == "bribery" else 0,
            "task": {"kind": "swear", "case_id": cid_, "saw": bool(saw)}}}
    return _refuse("unknown chip")


def _say(out, winner, verdict):
    """Carry the fixed verdict line to the turn the way _settle_hush does."""
    if out is None:
        return
    if out:
        out[-1].setdefault("events", []).append(verdict)
    else:
        out.append({"killed": False, "cid": winner.get("id"), "name": winner.get("name"),
                    "events": [verdict], "contact": None})


def _suborned(conn, payer, bought, what, ref, minute, case=None, witness=False):
    """The weak link. witness=True (a LOST ask): the player is the only doer; the refuser merely SAW
    the attempt (witnesses=, via 'saw'), so he may report it and is no partner in it."""
    from db import deeds
    fort = (case or {}).get("fort_id") or ""
    county = (case or {}).get("county_id") or ""
    if not county:
        try:
            county = deeds._home_county(conn, payer) or ""
        except Exception:
            county = ""
    kw = {"witnesses": [bought]} if witness else {"partner_ids": [bought]}
    return deeds.record(conn, "suborned", payer, facts=[f"for:{what}"] + (["refused"] if witness else []), ref_id=ref, minute=int(minute),
                        fort_id=fort, county_id=county,
                        deed_id=f"deed_suborned_{deeds.h(what + '|' + ref + '|' + payer + '|' + bought + ('|refused' if witness else ''))}", **kw)


def settle(conn, actor, winner, cls, band, task, *, now_min, moved=0, out=None):
    """Apply a won / lost attempt's task. `moved` = the pence the bribe path moved. -> the verdict line."""
    won = band in WON and (cls["ctype"] != "bribery" or int(moved or 0) > 0)
    kind = (task or {}).get("kind")
    pid, cid = actor["id"], winner["id"]
    line = ""
    if kind == "spread":
        did = task["deed_id"]
        if won:
            from db import deeds, finance_engine as fe
            deeds.learn(conn, cid, did, "told", int(now_min), source=pid)
            _suborned(conn, pid, cid, "spread", did, now_min)
            st = fe._load_state(conn)
            recs = st.setdefault("go_betweens", [])
            recs.append({"cid": cid, "deed_id": did, "payer": pid, "last_day": int(now_min) // 1440,
                         "until_day": int(now_min) // 1440 + RUN_DAYS, "told": []})
            st["go_betweens"] = recs[-KEEP_RECS:]
            fe._save_state(conn, st)
            line = "*They take the coin, and will carry your tale.*"
        else:
            line = "*They will not be your tongue.*"
    elif kind == "swear":
        line = _settle_swear(conn, pid, cid, cls, won, task, int(now_min))
    if line:
        _say(out, winner, line)
    return line


def _settle_swear(conn, pid, cid, cls, won, task, minute):
    from db import justice_engine as je
    mode = cls["ctype"]
    case = je.case_of(conn, task["case_id"])
    if not case or case.get("state") not in ("inquiry", "accused", "bound_over"):
        return ""
    did = je._deed_id_of(conn, case)
    liar = not task.get("saw")
    if not won:
        if liar and mode in ("bribery", "intimidation") and _h01(
                f"swearlost|{case['id']}|{cid}|{minute // 1440}") < LOST_TELL_P:
            _suborned(conn, pid, cid, "swear", case["id"], minute, case, witness=True)   # he SAW it: he may tell
        return "*They will not swear to it.*"
    det = case.get("detail_obj") or {}
    sworn = [s for s in det.get("sworn") or () if isinstance(s, dict)]
    if any(s.get("cid") == cid for s in sworn):
        return "*They have already agreed to swear.*"
    sworn.append({"cid": cid, "suborned": liar, "how": _HOW.get(mode, "asked"), "by": pid})
    det["sworn"] = sworn[-SWORN_CAP:]
    je._fit_detail(det)
    while len(json.dumps(det).encode("utf-8")) > je.DETAIL_MAX_BYTES and len(det["sworn"]) > 1:
        det["sworn"].pop(0)                        # the oldest oath goes first
    case["detail_obj"] = det
    je._save_case_detail(conn, case)
    if mode in ("bribery", "intimidation"):
        _suborned(conn, pid, cid, "swear", case["id"], minute, case)
    return "*They will swear to it.*"


def _knows(conn, cid):
    ids = {r[0] for r in _rows(conn, "MATCH (:Character {id: $c})-[:KNOWS_NAME]->(b:Character) "
                                     "WHERE coalesce(b.is_dead, false) = false RETURN b.id ORDER BY b.id",
                               {"c": cid})}
    ids |= {r[0] for r in _rows(conn, "MATCH (:Character {id: $c})-[:HAS_MET]-(b:Character) "
                                      "WHERE coalesce(b.is_dead, false) = false RETURN b.id ORDER BY b.id",
                                {"c": cid})}
    return sorted(ids)


def _settled(conn, did, via_cid):
    """Souls who need no more telling of `did`: hold it at believed / certain, or already list `via_cid`
    among their sources (a SECOND go-between still corroborates a heard tale: deeds.learn's repeat path)."""
    from db import deeds
    wc = deeds.has_word_cols(conn)
    rows = _rows(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id, r.via"
                 + (", coalesce(r.belief, ''), coalesce(r.source, ''), coalesce(r.sources, '')" if wc else "")
                 + " ORDER BY c.id", {"d": did})
    out = set()
    for r in rows:
        bel = deeds.belief_of(r[1] or "", r[2] if wc else "")
        srcs = {x for x in ((r[4] if wc else "") or "").split(",") if x} | ({r[3]} if wc and r[3] else set())
        if bel in ("believed", "certain") or via_cid in srcs:
            out.add(r[0])
    return out


def _flush_names(conn, teller, learners, cast_rows, now_m):
    """As justice_api.tell: the hearers learn the names of the cast the TELLER knows."""
    try:
        from db import word_spread, deeds
        namer = deeds.viewer_namer(conn, teller)
        known = [(c, r) for c, r in cast_rows if c and namer.knows(c)]
        if not known:
            return
        ids = sorted({c for c, _r in known})
        kn = set()
        res = conn.execute("MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
                           "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id", {"a": learners, "b": ids})
        while res.has_next():
            ka, kb = res.get_next()
            if ka and kb:
                kn.add((ka, kb))
        todo = []
        for c in learners:
            word_spread._queue_cast_names(c, known, kn, todo)
        word_spread._flush_names(conn, todo, int(now_m))
    except Exception as exc:
        print(f"[go_between] names skipped: {exc}")


def daily_step(conn, state, day_ord, out=None):
    """Each go-between tells the tale to up to CAP_PER_DAY souls he knows (keyed order, living, never
    the tale's cast, the payer or himself; never one who already believes it or already had it from
    him - a heard tale told by a second go-between is corroborated), source HIM. Stops when he is dead,
    held or the days are out. Mutates `state` (the caller saves it)."""
    from db import deeds, dungeon, justice_engine as je, plots
    day = int(day_ord)
    keep = []
    for rec in state.get("go_betweens") or ():
        cid, did = rec.get("cid"), rec.get("deed_id")
        if not cid or not did or day > int(rec.get("until_day") or 0) or je._dead(conn, cid) \
                or dungeon.edge_of(conn, cid):
            continue
        keep.append(rec)
        if day <= int(rec.get("last_day") or 0):
            continue
        rec["last_day"] = day
        cast = deeds.cast_of(conn, did)
        skip = {cid, rec.get("payer")} | {c for c, _r in cast} | _settled(conn, did, cid)
        cands = sorted((c for c in _knows(conn, cid) if c not in skip),
                       key=lambda c: deeds.h(f"gobetween|{cid}|{did}|{day}|{c}"))
        told = cands[:CAP_PER_DAY]
        for c in told:
            deeds.learn(conn, c, did, "told", day * 1440 + 720, source=cid)   # new, or a repeat from a new source
        if told:
            rec["told"] = (list(rec.get("told") or ()) + told)[-8:]
            _flush_names(conn, cid, told, plots.exposed_cast(deeds.get(conn, did), cast), day * 1440 + 720)
    state["go_betweens"] = keep
