"""THE CULPRIT COVERS HIS TRACKS (cases epic C7a part 1, plan ~/.claude/plans/cases-and-evidence.md 3.3a / 3.4).

A doer who learns the lord has opened a case on his deed does not sit still. Once a day (`daily`, a step of
the day pass) each such doer in the PLAYER'S counties may take ONE cover action, in order of need:

  (a) HUSH the most dangerous witness he can reach (threatened / paid / asked by his nature): a win writes
      the hush on the witness's KNOWS_DEED (blackmail._hush, as an idle bribe does) and, paid, moves real
      coin (purse.transfer); either way a `suborned` deed records it - a refusal leaves the witness holding
      it as a witness (he may report) and costs the doer regard;
  (b) HIDE the thing: an item of the deed's trail he owns is carried to a store / cellar / stable of the
      keep (ITEM_AT moved, blob hidden_by / hidden_day): his chamber no longer shows it, the hiding room does;
  (c) an ALIBI with an accomplice: a spouse / lover / friend / kin who loves him agrees to say he was with
      them elsewhere - detail.cover gains STRUCTURED entries testimony offers as plain claims (a lie the
      lord can break: the presence roll puts him at the deed).

KNOWING: he knows the case is open when it is charged, or he is in the inquiry circle, or an asked witness
who saw it is close to him (word got back). BUDGET: at most MAX_PER_DAY actions a day world-wide and one per
doer per DOER_GAP_DAYS (`detail.cover_done` {cid: day}); every roll is keyed on (case, doer, day), so a
replayed day lands the same. Fail-soft: a bad cover is skipped, never a crash in the day pass. NPC counties
keep today's flow (no case of theirs is read).
"""
import json
import zlib

MAX_PER_DAY = 3
AI_COVER_MAX_PER_DAY = 2
CATCHUP_MAX_DAYS = 30         # as blackmail.daily_pass: a longer gap skips the oldest days
FOND_MIN_OPINION = 20         # an asked intimate this fond of the doer warns him
DOER_GAP_DAYS = 7
PAID_MIN_GOLD = 20            # a purse that can buy a silence
PAID_RANGE = (10, 30)
ALIBI_MIN_OPINION = 40
OPEN_STATES = ("inquiry", "accused", "bound_over")
_HIDING = ("store", "storage", "cellar", "stable", "buttery", "pantry", "barn", "byre", "wardrobe",
           "garret", "strong room", "brewhouse", "loft")
_NOT_HIDING = ("sleeping", "common")
_BOLD = {"Brave", "Bold", "Wrathful", "Arrogant"}
_MEEK = {"Craven", "Shy", "Humble"}
_RANK = {"commoner": 0, "noble": 1, "ruler": 2}


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _h01(key):
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _soul(conn, cid):
    """{gold, traits, noble, dead, home} for one soul, or None."""
    r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0), c.visible_traits, "
                    "c.hidden_traits, coalesce(c.is_noble, false), coalesce(c.is_dead, false), c.roles",
              {"c": cid})
    if not r:
        return None
    r = r[0]
    return {"gold": int(r[0] or 0), "traits": set(r[1] or []) | set(r[2] or []), "noble": bool(r[3]),
            "dead": bool(r[4]), "roles": list(r[5] or [])}


def _score(conn, table, a, b):
    r = _rows(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) RETURN r.score",
              {"a": a, "b": b})
    return int(r[0][0] or 0) if r else 0


def _regard(conn, frm, to, delta):
    """OPINION_OF(frm -> to) moves by delta (the edge is made when absent)."""
    r = _rows(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) RETURN r.score",
              {"a": frm, "b": to})
    if r:
        conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) SET r.score = $s",
                     {"a": frm, "b": to, "s": int(r[0][0] or 0) + int(delta)})
    else:
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
                     {"a": frm, "b": to, "s": int(delta)})


def _intimate(conn, a, b):
    """b is a's spouse / lover / friend / close kin."""
    from db import deeds
    try:
        if deeds._kin(conn, a, b):
            return True
        return b in deeds._nbrs_q(conn, "IS_LOVER", a) or b in deeds._nbrs_q(conn, "IS_FRIEND", a)
    except Exception:
        return False


def _save(conn, je, case_id, det):
    """Write the detail back: trimmed to DETAIL_MAX_BYTES; nothing is written if it will not fit."""
    je._fit_detail(det)
    raw = json.dumps(det)
    if len(raw.encode("utf-8")) > je.DETAIL_MAX_BYTES:
        return False
    je._set_case(conn, case_id, detail=raw)
    return True


# ------------------------------------------------------------------ who knows

def knows_open(conn, case, doer, deed_id, lord=""):
    """Does `doer` know the case on his deed is open? Charged, or in the inquiry circle, or an asked witness
    who saw it is close to him (word got back)."""
    from db import case_trail
    det = case.get("detail_obj") or {}
    if case.get("state") in ("accused", "bound_over"):
        return True
    if doer in case_trail._inquiry_circle(det):
        return True
    from db import dungeon
    pid = ctx_pid(conn)
    for w in det.get("asked") or ():     # any asked INTIMATE knows the inquiry (he need not have seen the deed)
        if not isinstance(w, str) or w in (doer, pid, case.get("accuser_id"), lord or ""):
            continue
        a = _soul(conn, w)
        if not a or a["dead"] or dungeon.prisoner_cids(conn, [w]):
            continue
        if _intimate(conn, doer, w) and _score(conn, "OPINION_OF", w, doer) >= FOND_MIN_OPINION:
            return True
    return False


# ------------------------------------------------------------------ the three covers

def _hush(conn, ctx, case, deed, doer, me, residents, d_ord, det):
    """(a) -> True when he acted (won or lost)."""
    from db import blackmail, deeds, go_between, purse
    did = case["deed_id"]
    if not deeds.has_word_cols(conn):
        return False
    asked = set(det.get("asked") or ())
    pid = ctx["pid"]
    cands = []
    for cid, pressed, hb, hh in _rows(
            conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) WHERE r.via = 'saw' "
                  "AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, coalesce(r.pressed, false), coalesce(r.hushed_by, ''), coalesce(r.hush_how, '') "
                  "ORDER BY c.id", {"d": did}):
        if cid in (doer, pid, ctx.get("lord") or "") or cid not in residents or (hb and hh in ("threatened", "asked", "paid")):
            continue
        if deeds.get(conn, f"deed_suborned_{deeds.h('hush|' + did + '|' + doer + '|' + cid + '|refused')}"):
            continue            # he refused this doer once on this deed: never re-approached
        if any(c == cid and r in deeds.DOER_ROLES for c, r in ctx["inv"]):
            continue
        cands.append((0 if cid in asked else 1, 0 if pressed else 1,
                      _h01(f"cover|hushpick|{case['id']}|{doer}|{cid}|{d_ord}"), cid))
    if not cands:
        return False
    wit = min(cands)[3]
    w = _soul(conn, wit)
    if not w or w["dead"]:
        return False
    me = {**me, "gold": purse.total_wealth(conn, doer)}     # purse AND strongbox: a rich man's coin sits in his box
    fear = _score(conn, "FEAR_OF", wit, doer) >= 40
    intimate = _intimate(conn, doer, wit)
    boldness = 70 if w["traits"] & _BOLD else (10 if w["traits"] & _MEEK else 40)
    higher = _RANK.get(_station(conn, doer), 0) > _RANK.get(_station(conn, wit), 0)
    if me["traits"] & {"Cruel", "Bold", "Brave"} or higher:
        how = "threatened"
        p = _clamp(0.55 - boldness / 300.0 + (0.10 if fear else 0.0), 0.1, 0.85)
    elif me["gold"] >= PAID_MIN_GOLD:
        how = "paid"
        p = 0.60 - (0.25 if "Honest" in w["traits"] else 0.0)
    else:
        how = "asked"
        p = 0.45 + (0.20 if intimate else 0.0)
    won = _h01(f"cover|hush|{case['id']}|{doer}|{wit}|{d_ord}") < p
    minute = int(d_ord) * 1440 + 600
    if won:
        if how == "paid":
            amt = min(me["gold"], PAID_RANGE[0] + int(_h01(f"cover|paid|{case['id']}|{doer}|{d_ord}")
                                                     * (PAID_RANGE[1] - PAID_RANGE[0] + 1)))
            if purse.draw_from_soul(conn, doer, amt, ("char", wit), "bribe", partial=False) <= 0:
                return False
        blackmail._hush(conn, wit, did, doer, how, d_ord)
        if how == "threatened":
            blackmail._set_fear_floor(conn, wit, doer, 50)
        go_between._suborned(conn, doer, wit, "hush", did, minute, case=case)
    else:
        go_between._suborned(conn, doer, wit, "hush", did, minute, case=case, witness=True)
        _regard(conn, wit, doer, -10)
    print(f"[cover_up] {doer} {'hushed' if won else 'failed to hush'} {wit} ({how}) on {case['id']}")
    return True


def _station(conn, cid):
    try:
        from db import blackmail
        return blackmail._station(conn, cid)
    except Exception:
        return "commoner"


def _hiding_rooms(conn, fort, doer, tr):
    """Rooms of the keep fit to hide a thing in: not his own chamber, not the deed's place, and no one's
    chamber at all (no living sleeper, no chest or strongbox owner): a hidden thing never frames a sleeper."""
    from db import captain, search
    tree = sorted(captain._fort_tree_nodes(conn, fort))
    if not tree:
        return []
    own = {r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id",
                               {"c": doer})}
    bad = own | {tr.get("room") or "", tr.get("place") or ""}
    out = []
    for rid, name in _rows(conn, "MATCH (r:LocationNode) WHERE r.id IN $i AND r.type = 'Room' "
                                 "RETURN r.id, r.name ORDER BY r.id", {"i": tree}):
        n = str(name or "").lower()
        if rid not in bad and any(k in n for k in _HIDING) and not any(k in n for k in _NOT_HIDING) \
                and not search.owners_of(conn, rid):
            out.append(rid)
    return out


def _present_in(conn, fort, cid):
    """Is the soul standing somewhere in the keep's own rooms now?"""
    from db import captain
    tree = sorted(captain._fort_tree_nodes(conn, fort))
    return bool(tree) and bool(_rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(r:LocationNode) "
                                           "WHERE r.id IN $i RETURN r.id", {"c": cid, "i": tree}))


def _hide(conn, case, doer, tr, d_ord, residents=()):
    """(b) -> True when he hid a thing. Only a doer resident in this keep and standing in it carries a thing
    into it."""
    from db import search
    items = [str(i) for i in (tr.get("items") or ())]
    if not items or not case.get("fort_id") or doer not in residents or not _present_in(conn, case["fort_id"], doer):
        return False
    rooms = _hiding_rooms(conn, case["fort_id"], doer, tr)
    if not rooms:
        return False
    for iid in sorted(items):
        r = _rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                        "RETURN coalesce(i.bonus, ''), coalesce(i.blob, '')", {"c": doer, "i": iid})
        if not r or iid.startswith("ltr_") or r[0][0] in search._NOT_THINGS:
            continue
        blob = search._blob(r[0][1])
        if blob.get("hidden_by") or search._is_garment(blob) or blob.get("seized"):
            continue
        room = rooms[int(_h01(f"cover|hide|{case['id']}|{doer}|{iid}|{d_ord}") * len(rooms)) % len(rooms)]
        blob["hidden_by"] = doer
        blob["hidden_day"] = int(d_ord)
        conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": iid})
        conn.execute("MATCH (i:ItemNode {id: $i}), (l:LocationNode {id: $l}) CREATE (i)-[:ITEM_AT]->(l)",
                     {"i": iid, "l": room})
        # a hidden thing has no owner to name: his OWNS_ITEM goes (the item keeps its stolen_deed / trail tie;
        # blob hidden_by stays as the hidden truth, never shown)
        conn.execute("MATCH (:Character {id: $c})-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"c": doer, "i": iid})
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": json.dumps(blob)})
        print(f"[cover_up] {doer} hid {iid} in {room} ({case['id']})")
        return True
    return False


def _vetted(conn, case, det, inv, residents, doer, d_ord, pid, lord=""):
    """Who may be asked to swear an alibi: a living free adult resident who is no victim / accuser /
    investigator / sworn witness / holder of the deed by sight / co-doer / accomplice already. One bulk
    OPINION_OF read -> [(cid, opinion)]."""
    from db import case_trail, dungeon, rumours
    did = case["deed_id"]
    res = sorted(c for c in residents if c not in (doer, pid, lord))
    if not res:
        return []
    out = {r[0]: int(r[1] or 0) for r in _rows(
        conn, "MATCH (c:Character)-[r:OPINION_OF]->(d:Character {id: $d}) WHERE c.id IN $res AND r.score >= $m "
              "RETURN c.id, r.score ORDER BY c.id", {"d": doer, "res": res, "m": ALIBI_MIN_OPINION})}
    bar = {case.get("victim_id") or "", case.get("accuser_id") or ""} | case_trail._inquiry_circle(det)
    bar |= {c for c, r in inv if r in deeds_roles()} | {c for c, r in inv if r == "victim"}
    for e in det.get("cover") or ():
        if isinstance(e, dict):
            bar |= {str(e.get("by") or "")} | {str(x) for x in (e.get("who") or ())}
    bar |= {r[0] for r in _rows(conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                                      "WHERE k.via IN ['saw', 'saw_unknown'] RETURN c.id", {"d": did})}
    held = dungeon.prisoner_cids(conn, list(out)) if out else set()
    keep = []
    for cid, op in sorted(out.items()):
        if cid in bar or cid in held or not _intimate(conn, doer, cid):
            continue
        row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), c.dob, c.roles", {"c": cid})
        if not row or row[0][0] or "Player" in (row[0][2] or []) \
                or not rumours.is_adult(row[0][1], int(d_ord) * 1440 + 600):
            continue
        keep.append((cid, op))
    return keep


def deeds_roles():
    from db import deeds
    return deeds.DOER_ROLES


def _alibi(conn, case, doer, tr, residents, d_ord, det, pid="", inv=(), lord=""):
    """(c) -> True when he asked someone (accepted or refused); the entries are written into `det`."""
    from db import go_between
    present = set(tr.get("present") or ())
    if doer not in present or any(isinstance(e, dict) and e.get("by") == doer for e in det.get("cover") or ()):
        return False
    cands = [(_h01(f"cover|alibipick|{case['id']}|{doer}|{cid}|{d_ord}"), cid, op)
             for cid, op in _vetted(conn, case, det, inv, residents, doer, d_ord, pid, lord) if cid not in present]
    if not cands:
        return False
    _k, acc, op = min(cands)
    a = _soul(conn, acc)
    if not a or a["dead"]:
        return False
    place = next((r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                                            "RETURN r.id ORDER BY r.id", {"c": acc})), "")
    bad = {tr.get("room") or "", tr.get("place") or ""}
    if not place or place in bad:        # else the hall of the keep (or fort_id on unmaterialized NPC keeps)
        from db import captain
        fort = case.get("fort_id") or ""
        tree = sorted(captain._fort_tree_nodes(conn, fort))
        halls = [r[0] for r in _rows(conn, "MATCH (r:LocationNode) WHERE r.id IN $i AND r.type = 'Room' "
                                           "AND r.name IN ['Hall', 'Great Hall'] RETURN r.id ORDER BY r.id", {"i": tree})] if tree else []
        place = next((h for h in halls if h not in bad), "") or (fort if fort and (fort not in bad or not halls) else "")
    if not place:
        return False
    p = _clamp(0.4 + op / 200.0 - (0.3 if "Honest" in a["traits"] else 0.0)
               + (0.1 if "Deceitful" in a["traits"] else 0.0), 0.05, 0.85)
    if _h01(f"cover|alibi|{case['id']}|{doer}|{acc}|{d_ord}") < p:
        cov = [e for e in det.get("cover") or () if isinstance(e, dict)]
        cov += [{"by": doer, "topic": "whereabouts", "claim": "elsewhere", "place": place},
                {"by": doer, "topic": "who_with", "claim": "with", "who": [acc]},
                {"by": acc, "topic": "whereabouts", "claim": "elsewhere", "place": place},   # his menu matches his alibi line
                {"by": acc, "topic": "who_with", "claim": "with", "who": [doer]}]
        det["cover"] = cov
        go_between._suborned(conn, doer, acc, "alibi", case["deed_id"], int(d_ord) * 1440 + 600, case=case)
        print(f"[cover_up] {doer} and {acc} agreed an alibi on {case['id']}")
    else:
        _regard(conn, doer, acc, -5)
        print(f"[cover_up] {acc} refused {doer}'s alibi on {case['id']}")
    return True


def ctx_pid(conn):
    try:
        from db import word
        return word._player(conn) or ""
    except Exception:
        return ""


# ------------------------------------------------------------------ the daily scan

def daily(conn, d_ord):
    """The cover actions of every day not yet done (a cursor + the day's count in the finance state, as
    blackmail.daily_pass keeps its own) -> how many were taken. Never raises."""
    total = 0
    try:
        from db import finance_engine as fe
        d_ord = int(d_ord)
        st = fe._load_state(conn)
        cu = dict(st.get("cover_up") or {})
        saved_cu = dict(cu)
        cursor = int(cu.get("cursor_day") or 0)
        if cursor >= d_ord:
            return 0
        if cursor == 0 or d_ord - cursor > CATCHUP_MAX_DAYS:
            cursor = d_ord - 1 if cursor == 0 else d_ord - CATCHUP_MAX_DAYS
        for today in range(cursor + 1, d_ord + 1):
            same = int(cu.get("day") or 0) == today
            done0 = int(cu.get("done") or 0) if same else 0
            done_ai0 = (int(cu["done_ai"] or 0) if "done_ai" in cu else (AI_COVER_MAX_PER_DAY if done0 >= MAX_PER_DAY else 0)) if same else 0
            if done0 >= MAX_PER_DAY and done_ai0 >= AI_COVER_MAX_PER_DAY:
                cu, cursor = {"cursor_day": today, "day": today, "done": done0, "done_ai": done_ai0}, today
                continue

            def _mark(np, na, _t=today, _c=cursor):
                st["cover_up"] = {"cursor_day": _c, "day": _t, "done": int(np), "done_ai": int(na)}
                fe._save_state(conn, st)
            np, na, has_open = _day(conn, today, done0, _mark, _report_open=True, done_ai0=done_ai0)
            cu, cursor = {"cursor_day": today, "day": today, "done": done0 + np, "done_ai": done_ai0 + na}, today
            total += np + na
            if not has_open:
                cu = {"cursor_day": d_ord, "day": d_ord, "done": done0 + np if today == d_ord else 0, "done_ai": done_ai0 + na if today == d_ord else 0}
                break
        if cu != saved_cu and (total > 0 or int(saved_cu.get("cursor_day") or 0) != int(cu.get("cursor_day") or 0)):
            st["cover_up"] = cu
            fe._save_state(conn, st)
    except Exception as exc:
        print(f"[cover_up] daily skipped: {exc}")
    return total


def _day(conn, d_ord, done0=0, mark=None, _report_open=False, done_ai0=0):
    from db import ai_courts, rumours
    dp, op = _day_bucket(conn, sorted(rumours._player_counties(conn)), d_ord, int(done0), MAX_PER_DAY,
                         (lambda n: mark(n, int(done_ai0))) if mark else None, False)
    da, oa = _day_bucket(conn, sorted(ai_courts.capped_ai_courts(conn)), d_ord, int(done_ai0), AI_COVER_MAX_PER_DAY,
                         (lambda n: mark(int(done0) + dp, n)) if mark else None, True)
    return (dp, da, op or oa) if _report_open else (dp + da)


def _day_bucket(conn, counties, d_ord, done0, cap, mark, is_ai):
    done, has_open = int(done0), False
    try:
        from db import deeds, justice_engine as je, captain, dungeon
        if not counties: return (0, False)
        rows = _rows(
            conn, "MATCH (k:CaseNode) WHERE k.state IN $st AND k.county_id IN $co "
                  "RETURN k.id, coalesce(k.deed_id, ''), coalesce(k.fort_id, ''), "
                  "k.state, coalesce(k.detail, ''), coalesce(k.county_id, '') ORDER BY k.minted_minute, k.id",
            {"st": list(OPEN_STATES), "co": counties})
        if not rows: return (0, False)
        has_open = True
        pid = ctx_pid(conn)
        residents, lords = {}, {}
        for case_id, deed_id, fort_id, _cstate, raw_det, co_id in rows:
            if done >= cap:
                break
            try:
                if not deed_id:
                    continue
                try:
                    det0 = json.loads(raw_det or "{}") or {}
                    if not isinstance(det0, dict):
                        det0 = {}
                except Exception:
                    det0 = {}
                if det0.get("cold_since"):
                    continue            # CASES C8: a cold case stirs no cover-up until it warms
                deed = deeds.get(conn, deed_id)
                if not deed or deed.get("rumour"):
                    continue
                inv = deeds.involved(conn, deed_id)
                cd0 = det0.get("cover_done") or {}
                doers = [c for c in sorted({c for c, r in inv if r in deeds.DOER_ROLES and c != pid})
                         if d_ord - int(cd0.get(c, -10 ** 9)) >= DOER_GAP_DAYS]
                if not doers:
                    continue
                case = je.case_of(conn, case_id)
                if not case or not case.get("deed_id"):
                    continue
                fort = case.get("fort_id") or fort_id or ""
                det = case.get("detail_obj") or {}
                lord = lords.setdefault(co_id, je._county_lord(conn, co_id)[0] if co_id else "") if is_ai else ""
                for doer in doers:
                    if done >= cap:
                        break
                    if d_ord - int((det.get("cover_done") or {}).get(doer, -10 ** 9)) < DOER_GAP_DAYS:
                        continue
                    me = _soul(conn, doer)
                    if not me or me["dead"] or "Player" in me["roles"] or dungeon.prisoner_cids(conn, [doer]):
                        continue
                    if not knows_open(conn, case, doer, case["deed_id"], lord=lord):
                        continue
                    if fort not in residents:
                        residents[fort] = {r[0] for r in captain._seat_residents(conn, fort)} if fort else set()
                    ctx = {"pid": pid, "inv": inv, "lord": lord}
                    tr = {}
                    try:
                        from db import case_trail
                        tr = case_trail.trail_of(conn, case["deed_id"])
                    except Exception:
                        pass
                    acted = (_hush(conn, ctx, case, deed, doer, me, residents[fort], d_ord, det)
                             or _hide(conn, case, doer, tr, d_ord, residents[fort])
                             or _alibi(conn, case, doer, tr, residents[fort], d_ord, det, pid, inv, lord))
                    if acted:
                        det["cover_done"] = {**{k: v for k, v in (det.get("cover_done") or {}).items()
                                                if d_ord - int(v) < DOER_GAP_DAYS}, doer: int(d_ord)}
                        if not _save(conn, je, case_id, det):
                            print(f"[cover_up] detail of {case_id} would not fit; the record was not kept")
                        done += 1
                        if mark:
                            mark(done)
                        case = je.case_of(conn, case_id) or case
                        det = case.get("detail_obj") or {}
            except Exception as exc:
                print(f"[cover_up] case {case_id} skipped: {exc}")
    except Exception as exc:
        print(f"[cover_up] day skipped: {exc}")
    return (done - int(done0), has_open)
