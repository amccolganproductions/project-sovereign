"""
case_attempts.py - NPCs make the CASE ATTEMPTS the lord can make (cases C7c).

A soul with a stake in an open matter (its accuser, the one wronged or his close kin, an officer looking into it)
may, beside a soul at hand, try to get what that soul knows of it (pry / bribe / threaten), or - an accuser of a
charged case - get a witness to swear before the court (ask / bribe / threaten). The MODEL chooses the attempt from
a fenced menu (offered only with such a reason; validated server-side, an unoffered one broods); the DICE decide it
(challenge.roll_challenge, NPC to NPC, never on the player). Budgeted per keep per day.

PROMPT TEXT below is the orchestrator's (Opus). The logic is the builder's.
"""

# The idle decision's FURTHER CHOICES lines. {how} from HOW_INFO / HOW_SWEAR; {matter} the matter's words as the
# soul knows it; {accused} as the soul knows him; {motive} from MOTIVE_WORDS.
CASE_INFO_CHOICE_TEXT = (
    "- case_attempt: {how} {target_name} for what they know of {matter} (name {target_name} as target). If it "
    "works they tell you what they know; if it fails they think the worse of you. Answers {motive}.")

CASE_SWEAR_CHOICE_TEXT = (
    "- case_attempt: {how} {target_name} to swear before the court against {accused} in the matter of {matter} "
    "(name {target_name} as target). If it works they will swear to it; if it fails they think the worse of you. "
    "Answers {motive}.")

# how the attempt is made (the ctype it rolls as is the key)
HOW_INFO = {"bribery": "press coin on", "intimidation": "lean on", "extraction": "sound out"}
HOW_SWEAR = {"persuasion": "ask", "bribery": "press coin on", "intimidation": "lean on"}

# why the soul would (prompt-adjacent words; the key is the soul's stake in the matter)
MOTIVE_WORDS = {
    "accuser": "your wish to see it answered",
    "wronged": "the wrong done to you",
    "kin": "the wrong done to your kin",
    "officer": "the charge your lord laid on you",
}


# ---------------------------------------------------------------------------------------------------------------------
# THE LOGIC (below the prompt constants; no wording of its own - every line the model reads is above)
# ---------------------------------------------------------------------------------------------------------------------
PER_KEEP_DAY = 2          # case attempts a keep sees in a game day
DONE_CAP = 150            # (actor|target|case) keys kept (one per triple ever; the oldest forgotten past the cap)
BRIBE_MIN = 12            # a purse below this offers no bribery
INFO_PAY = 12
SWEAR_PAY = 18
SIDE_STATES = ("inquiry", "grievance", "accused", "bound_over")
CHARGED = ("accused", "bound_over")
REGARD_HIT = -8


def _rows(conn, q, p=None):
    from db import justice_engine as je
    return je._rows(conn, q, p or {})


def _state_get(conn):
    from db import finance_engine as fe
    return (fe._load_state(conn) or {}).get("case_attempts") or {}


def budget_ok(conn, keep, key, now_min, rec=None):
    """The keep has an attempt left today and this (actor|target|case) was never tried (key '' = the keep's
    day only). Fail-closed. `rec` = the budget record, loaded once by a caller that asks many times."""
    try:
        if rec is None:
            rec = _state_get(conn)
        day = int(now_min) // 1440
        if key and key in (rec.get("done") or ()):
            return False
        used = int((rec.get("keeps") or {}).get(str(keep), 0)) if int(rec.get("day", -1)) == day else 0
        return used < PER_KEEP_DAY
    except Exception:
        return False


def _spend(conn, keep, key, now_min):
    """Record the attempt (a small record in the finance state; written outside any transaction). Past the cap,
    the keys of CLOSED cases go first, then the oldest."""
    from db import finance_engine as fe
    st = fe._load_state(conn)
    rec = st.get("case_attempts") or {}
    day = int(now_min) // 1440
    keeps = dict(rec.get("keeps") or {}) if int(rec.get("day", -1)) == day else {}
    keeps[str(keep)] = int(keeps.get(str(keep), 0)) + 1
    done = list(rec.get("done") or ())
    if key not in done:
        done.append(key)
    if len(done) > DONE_CAP:
        ids = sorted({str(k).split("|")[-1] for k in done})
        live = {r[0] for r in _rows(conn, "MATCH (k:CaseNode) WHERE k.id IN $ids AND k.state IN $st RETURN k.id",
                                    {"ids": ids, "st": list(SIDE_STATES)})}
        done = [k for k in done if str(k).split("|")[-1] in live] or done
    st["case_attempts"] = {"day": day, "keeps": keeps, "done": done[-DONE_CAP:]}
    fe._save_state(conn, st)


def _hold(conn, cid, did):
    """(via, belief, source, sources) of the soul's KNOWS_DEED on the deed, or None."""
    from db import deeds
    wc = deeds.has_word_cols(conn)
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via"
                 + (", coalesce(r.belief, ''), coalesce(r.source, ''), coalesce(r.sources, '')" if wc else ""),
                 {"c": cid, "d": did})
    if not rows:
        return None
    r = rows[0]
    return (r[0] or "", deeds.belief_of(r[0] or "", r[1] if wc else ""), (r[2] if wc else "") or "",
            (r[3] if wc else "") or "")


def _holds_any(conn, cid, did):
    """The via a soul holds the deed by when he knows it HAPPENED (a *_unknown or a heard hold counts; a
    disbelieved one does not), else ''."""
    h = _hold(conn, cid, did)
    return h[0] if h and h[1] != "disbelieved" else ""


def _holds_doer(conn, cid, did):
    """The via a soul holds the deed by when he knows WHO (believed / certain, not *_unknown), else ''."""
    h = _hold(conn, cid, did)
    if not h or h[0] in ("saw_unknown", "told_unknown", "pieced_unknown"):
        return ""
    return h[0] if h[1] in ("believed", "certain") else ""


def _told_by(conn, cid, did, case_id):
    """The souls who TOLD this actor of the deed (his sources) or whose `saw` testimony he heard. What the
    actor himself knows; never a look at what the teller truly holds."""
    from db import case_board
    out = set()
    h = _hold(conn, cid, did) if did else None
    if h:
        out |= {x for x in h[3].split(",") if x} | ({h[2]} if h[2] else set())
    try:
        out |= {a for _d, a, f in case_board._testimony_rows(conn, cid, case_id) if "claim:saw" in f}
    except Exception:
        pass
    return out


def _stake(conn, cid, case, did, kin):
    """Why this soul cares about this case: 'accuser' | 'wronged' | 'kin' | 'officer' | '' (none)."""
    if case.get("accused_id") == cid:
        return ""
    if case.get("accuser_id") == cid:
        return "accuser"
    if case.get("victim_id") and case.get("victim_id") in kin and did and _holds_any(conn, cid, did):
        return "wronged" if case["victim_id"] == cid else "kin"
    inq = (case.get("detail_obj") or {}).get("inquiry") or {}          # ASSIGNED to it, not merely questioned
    if cid in {inq.get("investigator"), inq.get("by"), *(inq.get("investigators") or ())}:
        return "officer"
    return ""


def _clean(conn, cids):
    """Of these souls, those alive and not a prisoner."""
    from db import dungeon
    cids = sorted({c for c in cids if c})
    if not cids:
        return set()
    dead = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = true "
                                      "RETURN c.id", {"ids": cids})}
    return {c for c in cids if c not in dead and not dungeon.edge_of(conn, c)}


def offers(conn, cid, ctx, now_min):
    """At most ONE offer for this soul this round -> [{"target_cid", "target_name", "kind": "info"|"swear",
    "ctype", "how", "case_id", "matter", "accused", "motive", "key"}]. Never raises; a throw offers nothing."""
    try:
        return _offers(conn, cid, ctx or {}, now_min)
    except Exception as exc:
        print(f"[case_attempt] offers skipped for {cid}: {exc}")
        return []


def _offers(conn, cid, ctx, now_min):
    from db import case_board, contact_engine, deeds, go_between, justice_engine as je, kin as kin_mod
    keep = ctx.get("fort_id")
    if not cid or not keep or ctx.get("held") or ctx.get("town_bubble"):
        return []
    pid = ctx.get("player_id")
    beside = [p for p in (ctx.get("co_present") or ())
              if isinstance(p, dict) and p.get("cid") and p["cid"] != cid and p["cid"] != pid
              and not p.get("is_player") and not p.get("stranger") and not p.get("asleep")]
    if not beside or ctx.get("age") is None or int(ctx["age"]) < 16:
        return []
    rec = _state_get(conn)                                              # the budget, read once
    if not budget_ok(conn, keep, "", now_min, rec):
        return []
    kin = sorted(kin_mod.close_kin(conn, cid, include_self=True))
    # who has a stake, in ONE query: the accuser, the victim's kin, a soul named in the inquiry's detail
    rows = _rows(conn, "MATCH (k:CaseNode) WHERE k.state IN $st AND (k.accuser_id = $c OR k.victim_id IN $kin "
                       "OR (k.fort_id = $f AND k.detail CONTAINS $c)) RETURN k.id ORDER BY k.minted_minute, k.id",
                 {"st": list(SIDE_STATES), "c": cid, "kin": kin, "f": keep})
    if not rows:
        return []
    ages = contact_engine.ages_of(conn, [p["cid"] for p in beside])
    ok = _clean(conn, [p["cid"] for p in beside])
    beside = sorted((p for p in beside if ages.get(p["cid"]) is not None and ages[p["cid"]] >= 16
                     and p["cid"] in ok), key=lambda p: p["cid"])
    if not beside:
        return []
    traits = set(ctx.get("trait_names") or ())
    g = deeds._one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0), coalesce(c.is_noble, false)",
                   {"c": cid})
    gold, noble = (int(g[0] or 0), bool(g[1])) if g else (0, False)
    swear_pick, info_pick = None, None
    for (case_id,) in rows[:40]:
        case = je.case_of(conn, case_id)
        if not case:
            continue
        did = je._deed_id_of(conn, case)
        motive = _stake(conn, cid, case, did, set(kin))
        if not motive:
            continue
        doers = {case.get("accused_id")}                  # only the doers HE knows of
        if did and _holds_doer(conn, cid, did):
            doers |= {c for c, r in deeds.cast_of(conn, did) if r in ("actor", "partner")}
        if did:
            doers.add(go_between._alleged(conn, did, case))
        pool = [p for p in beside if p["cid"] not in doers]
        base = {"case_id": case["id"], "motive": motive}
        det = case.get("detail_obj") or {}
        sworn = {s.get("cid") for s in det.get("sworn") or () if isinstance(s, dict)}
        # SWEAR: a charged case's accuser
        if (case.get("state") in CHARGED and case.get("accuser_id") == cid and not swear_pick
                and len(sworn) < go_between.SWORN_CAP):
            told = _told_by(conn, cid, did, case["id"])
            cracked = set(det.get("cracked") or ())
            for p in pool:
                key = f"{cid}|{p['cid']}|{case['id']}"
                if (p["cid"] in sworn or p["cid"] in cracked or p["cid"] == case.get("victim_id")
                        or not budget_ok(conn, keep, key, now_min, rec)
                        or case_board.cracked(conn, p["cid"], case["id"], "what_saw")):
                    continue
                if p["cid"] in told:
                    swear_pick = dict(base, kind="swear", ctype="persuasion", target=p, key=key)
                    break
                if "Deceitful" in traits and not swear_pick:
                    swear_pick = dict(base, kind="swear", target=p, key=key,
                                      ctype="bribery" if gold >= SWEAR_PAY else "intimidation")
        # INFO: pry for what he knows of the matter
        if not info_pick and did:
            for p in pool:
                key = f"{cid}|{p['cid']}|{case['id']}"
                if not budget_ok(conn, keep, key, now_min, rec):
                    continue
                t = deeds._one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, false)",
                               {"c": p["cid"]})
                higher = noble and not (t and t[0])
                ct = ("bribery" if gold >= BRIBE_MIN and "Honest" not in traits
                      else "intimidation" if (traits & {"Cruel", "Bold"} or higher) else "extraction")
                info_pick = dict(base, kind="info", ctype=ct, target=p, key=key)
                break
    pick = swear_pick or info_pick
    if not pick:
        return []
    case = je.case_of(conn, pick["case_id"])
    import justice_api
    namer = deeds.viewer_namer(conn, cid)
    acc = case.get("accused_id")
    how = (HOW_SWEAR if pick["kind"] == "swear" else HOW_INFO)[pick["ctype"]]
    return [{"target_cid": pick["target"]["cid"], "target_name": pick["target"].get("name") or "someone",
             "kind": pick["kind"], "ctype": pick["ctype"], "how": how, "case_id": pick["case_id"],
             "matter": justice_api.matter_of(case.get("crime")),
             "accused": (namer(acc) if acc and namer.knows(acc) else "the accused"),
             "motive": MOTIVE_WORDS[pick["motive"]], "key": pick["key"]}]


def choice_line(o):
    """The FURTHER CHOICES line for one offer (the constants above, filled)."""
    tmpl = CASE_SWEAR_CHOICE_TEXT if o.get("kind") == "swear" else CASE_INFO_CHOICE_TEXT
    return tmpl.format(how=o["how"], target_name=o["target_name"], matter=o["matter"],
                       accused=o.get("accused") or "the accused", motive=o["motive"])


def _card(conn, c):
    r = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name, coalesce(c.gold, 0), c.visible_traits, "
                    "c.hidden_traits, c.roles", {"id": c})
    r = r[0] if r else None
    return {"id": c, "name": r[0] if r else c, "gold": int((r[1] if r else 0) or 0),
            "visible_traits": list((r[2] if r else None) or []), "hidden_traits": list((r[3] if r else None) or []),
            "roles": list((r[4] if r else None) or [])}


def execute(conn, cid, ctx, offer, now_min, locations=None):
    """Resolve one offer the decision picked ({target_cid, case_id, kind, ctype}): re-offered EXACTLY against the
    world and the budget NOW (else 'brood'), then the dice (challenge.roll_challenge, NPC to NPC, apply=False).
    -> an applied tag; 'brood' when it comes to nothing."""
    from db import challenge as ch, deeds, drama_engine, go_between, purse, justice_engine as je
    offer = offer or {}
    live = next((o for o in offers(conn, cid, ctx, now_min)
                 if o["target_cid"] == offer.get("target_cid") and o["case_id"] == offer.get("case_id")
                 and o["kind"] == offer.get("kind") and o["ctype"] == offer.get("ctype")), None)
    keep = ctx.get("fort_id")
    if not live or not budget_ok(conn, keep, live["key"], now_min):
        return "brood"
    tid, ctype, kind = live["target_cid"], live["ctype"], live["kind"]
    if locations is not None and (not locations.get(cid) or locations.get(cid) != locations.get(tid)):
        return "brood"
    if {cid, tid} - _clean(conn, [cid, tid]):
        return "brood"
    actor, target = _card(conn, cid), _card(conn, tid)
    amount = min(actor["gold"], SWEAR_PAY if kind == "swear" else INFO_PAY) if ctype == "bribery" else 0
    if ctype == "bribery" and (amount <= 0 or (kind == "swear" and amount < SWEAR_PAY)):
        return "brood"
    case = je.case_of(conn, live["case_id"])
    if not case or case.get("state") not in SIDE_STATES:
        return "brood"
    did = je._deed_id_of(conn, case)
    _spend(conn, keep, live["key"], now_min)          # spent on the try, win or lose
    cls = ch.attempt_verdict(ctype, "info" if kind == "info" else
                             ("small" if ctype == "persuasion" else "against")) or {}
    rctx = {"now_abs": now_min, "salt": f"{live['case_id']}|{live['key']}", "apply": False}
    if ctype == "bribery":
        rctx["bribe_amount"] = amount
    roll = ch.roll_challenge(conn, actor, target, ctype, cls.get("tier") or "hard", ctx=rctx)
    band = roll.get("band")
    full, part = band == "success", band == "partial_success"
    print(f"[case_attempt] {actor['name']} -> {target['name']} ({kind}/{ctype}): roll {roll.get('roll')} "
          f"vs dc {roll.get('dc')} -> {band}")
    if ctype == "bribery" and (full or part):
        pay = amount if (full or kind == "swear") else max(1, amount // 2)        # a partial INFO pays half; no coin on a failed roll
        if purse.transfer(conn, ("char", cid), ("char", tid), pay, "bribe", partial=False) <= 0:
            full = part = False                                                    # escrow: all of it or none
    won = full or part
    if kind == "info":
        if won and did and _holds_any(conn, tid, did):
            # the doer's name only when he holds it past *_unknown and the roll fully won; else the clue alone
            deeds.learn(conn, cid, did, "told" if (full and _holds_doer(conn, tid, did)) else "told_unknown",
                        int(now_min), source=tid)
    else:
        saw = _holds_doer(conn, tid, did) == "saw" if did else False
        go_between._settle_swear(conn, cid, tid, {"ctype": ctype}, won, {"kind": "swear",
                                 "case_id": live["case_id"], "saw": saw}, int(now_min))
    if not won:
        drama_engine._bump_edge(conn, tid, cid, "OPINION_OF", REGARD_HIT)
    return "case_attempt:" + ("ok" if full else "partial" if part else "refused")
