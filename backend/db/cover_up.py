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
_PRINCIPLED, _PLIABLE = {"Honest", "Just"}, {"Deceitful", "Greedy", "Craven", "Loyal"}
_CONSTABLE_ROLES = {"constable", "marshal", "justice", "sheriff", "guard sergeant", "guard_sergeant"}
_COUNCIL_ROLES = {"steward", "marshal", "chancellor", "spymaster", "chaplain", "constable", "justice"}
_VIOLENT_CRIMES = {"murder", "poison", "bite", "assault"}
_SHIRE_WRIT_FORM = "By the Sheriff's writ: the inquiry into the death of {victim} is taken into the shire's hand. You are summoned to answer before the doomsmen at {town} on {day}."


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
                if not is_ai and det0.get("planted") and not det0.get("frame_exposed"):
                    check_frame_exposure(conn, case_id, now_min=int(d_ord) * 1440 + 600)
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


# ------------------------------------------------------------------ player cover-up counterplay

def _now_min(conn, now_min=None):
    from db import deeds
    return int(now_min if now_min is not None else (deeds._now(conn) or 0))

def _live_ids(conn, tiers, excl=(), cap=16):
    seen, ordered = {str(x) for x in (excl or ()) if x} | {""}, []
    for grp in tiers:
        for c in sorted({str(x) for x in (grp or ()) if x}):
            if c not in seen: seen.add(c); ordered.append(c)
    if not ordered: return []
    alive = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"ids": ordered})}
    return [c for c in ordered if c in alive][:cap]

def _councillors_of(conn, lord_cid):
    return [r[0] for r in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $l AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"l": lord_cid}) if r[0] and r[0] != lord_cid] if lord_cid else []

def _is_noble_or_councillor(conn, cid):
    r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, false), coalesce(c.council_of, ''), c.roles", {"c": cid}) if cid else []
    return bool(r and (r[0][0] or r[0][1] or any(str(x).strip().lower() in _COUNCIL_ROLES for x in (r[0][2] or ()))
                       or _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode) RETURN 1 AS x ORDER BY x LIMIT 1", {"c": cid})))

def _judge_cover(conn, witnesses, actor, deed_id, shows, betrays, why, wronged, minute, via, op_w, tr_w, op_o, tr_o):
    from db import deeds, drama_engine as de, virtues
    for w in witnesses:
        if deed_id: deeds.learn(conn, w, deed_id, via, minute, feel=False, queue=False)
        virtues.judge(conn, w, actor, shows, betrays, virtues.W_FIRSTHAND, why, deed_id=deed_id, wronged=(w in wronged))
        de._bump_edge(conn, w, actor, "OPINION_OF", op_w if w in wronged else op_o)
        de._bump_edge(conn, w, actor, "TRUST_OF", tr_w if w in wronged else tr_o)
    return list(witnesses)

def investigator_stance(conn, officer_cid, lord_cid, case_id=""):
    if not officer_cid or officer_cid == lord_cid: return {"stance": "self", "constable": False}
    s = _soul(conn, officer_cid)
    if not s or s["dead"]: return {"stance": "honest", "constable": False}
    constable = any(str(r).strip().lower() in _CONSTABLE_ROLES for r in s["roles"])
    op, fear = _score(conn, "OPINION_OF", officer_cid, lord_cid), _score(conn, "FEAR_OF", officer_cid, lord_cid)
    principled = bool(s["traits"] & _PRINCIPLED) and not bool(s["traits"] & {"Deceitful", "Greedy", "Craven"})
    pliable = (not principled) and (bool(s["traits"] & _PLIABLE) or op >= 40 or fear >= 45 or _intimate(conn, officer_cid, lord_cid))
    return {"stance": "honest" if (principled or (constable and not pliable) or (not pliable and op < 15)) else "pliable", "constable": constable}

def _top_suspect(items, excl):
    sc = {}
    for it in items:
        for c in it["c"]:
            if c and c not in excl: sc[c] = sc.get(c, 0) + (2 if it["k"] == "laundry" else 1)
    mx = max(sc.values()) if sc else 0
    best = sorted(c for c, v in sc.items() if v == mx) if mx >= 2 else []
    return best[0] if len(best) == 1 else ""

def _is_deed_actor(conn, deed_id, cid):
    from db import deeds
    return bool(deed_id and cid and any(c == cid and r in deeds.DOER_ROLES for c, r in deeds.involved(conn, deed_id)))

def assign_investigator(conn, lord_cid, case_id, officer_cid="", *, now_min=None, deferred=False):
    from db import case_trail, deeds, justice_engine as je
    case = je.case_of(conn, case_id) if case_id else None
    if not case or case.get("state") != "inquiry": return {"ok": False, "reason": "the matter is not under inquiry"}
    did, minute = case.get("deed_id") or "", _now_min(conn, now_min)
    day_ord, inv_cid = max(1, minute // 1440), str(officer_cid or lord_cid)
    je.open_inquiry(conn, did, investigator_cid=inv_cid, opened_by=lord_cid, minute=minute)
    st = investigator_stance(conn, inv_cid, lord_cid, case_id)["stance"]
    if deferred and st != "self":
        det = (je.case_of(conn, case_id) or case).get("detail_obj") or {}
        det["cover_lead"] = {"by": inv_cid, "stance": st, "day": day_ord, "deferred": True}
        _save(conn, je, case_id, det)
        return {"ok": True, "stance": st, "case_id": case_id, "findings": [], "suspect": "",
                "uncovered_lord": False, "suppressed": False, "deferred": True}
    clues = case_trail.slain_clues(conn, case_id, fort_id=case.get("fort_id") or "", now_min=minute) if st != "self" else {}
    vic = case.get("victim_id") or ""
    raw = [] if st == "self" else (
        ([{"k": "laundry", "c": list(clues["blood_cids"]), "r": clues["blood"][0]["item_id"], "by": inv_cid, "d": day_ord}] if clues["blood_cids"] else []) +
        ([{"k": "present", "c": list(clues["present"]), "r": "", "by": inv_cid, "d": day_ord}] if clues["present"] else []) +
        ([{"k": "quarrel", "c": list(clues["quarrels"]), "r": "", "by": inv_cid, "d": day_ord}] if clues["quarrels"] else []))
    honest_sus = _top_suspect(raw, {inv_cid, vic}) if raw else ""
    lord_hit = bool(st != "self" and (lord_cid in clues["blood_cids"] or lord_cid in clues["quarrels"] or honest_sus == lord_cid))
    lord_actor = _is_deed_actor(conn, did, lord_cid)
    findings, suspect, uncovered, suppressed = [], "", False, False
    if st == "pliable":
        findings = [{**it, "c": cs} for it in raw if (cs := ([c for c in it["c"] if c != lord_cid] if it["k"] in ("laundry", "quarrel") else it["c"]))]
        if findings: je.add_findings(conn, case_id, findings)
        suspect, suppressed = _top_suspect(findings, {inv_cid, vic, lord_cid}), lord_hit
        if suppressed and did:
            deeds.record(conn, "complicity", inv_cid, beneficiary_ids=[lord_cid], fort_id=case.get("fort_id") or "", county_id=case.get("county_id") or "",
                         minute=minute, ref_id=did, crime_key=(case.get("crime") or "murder"), origin="play", deed_id=f"deed_complicity_{deeds.h(f'{case_id}|{inv_cid}|{lord_cid}')}")
    elif st == "honest":
        findings, suspect = raw, honest_sus
        if findings: je.add_findings(conn, case_id, findings)
        uncovered = bool(honest_sus == lord_cid or (lord_cid in clues["blood_cids"] and len(clues["blood_cids"]) == 1))
        if uncovered and did and lord_actor:
            deeds.learn(conn, inv_cid, did, "evidence", minute, feel=True, queue=False)
    det = (je.case_of(conn, case_id) or case).get("detail_obj") or {}
    det["cover_lead"] = {"by": inv_cid, "stance": st, "day": day_ord, **({"suppressed": suppressed} if st == "pliable" else ({"suspect": suspect} if st == "honest" else {}))}
    if uncovered and lord_actor: det["trail_uncovered"] = True
    _save(conn, je, case_id, det)
    return {"ok": True, "stance": st, "case_id": case_id, "findings": findings, "suspect": suspect, "uncovered_lord": bool(uncovered and lord_actor), "suppressed": suppressed}

def apply_inquire_resolution(conn, lord_cid, case, officer_cid, clues, doers, day_ord, minute):
    """Evaluate live found_slain blood/quarrel clues and pliable-officer suppression at mission
    resolution time (never Day-0), so mid-inquiry disposal works and pliable suppression stays in sync."""
    from db import case_trail, deeds
    cid_, did, vic = case["id"], case.get("deed_id") or "", case.get("victim_id") or ""
    det0 = case.get("detail_obj") or {}
    lead = det0.get("cover_lead") if isinstance(det0.get("cover_lead"), dict) else {}
    st = (lead.get("stance") if lead.get("by") == officer_cid else "") or investigator_stance(conn, officer_cid, lord_cid, cid_)["stance"]
    sclues = case_trail.slain_clues(conn, cid_, fort_id=case.get("fort_id") or "", now_min=minute)
    out = [dict(c, c=list(c.get("c") or ())) for c in (clues or ())]
    if sclues["blood_cids"]:
        ex_l = next((c for c in out if c.get("k") == "laundry"), None)
        if ex_l:
            ex_l["c"] = list(dict.fromkeys(list(ex_l["c"]) + list(sclues["blood_cids"])))[:4]
        else:
            out.append({"k": "laundry", "c": list(sclues["blood_cids"]), "r": sclues["blood"][0]["item_id"], "direct": False})
    if sclues["quarrels"] and not any(c.get("k") == "quarrel" for c in out):
        out.append({"k": "quarrel", "c": list(sclues["quarrels"]), "r": "", "direct": False})
    lord_actor = _is_deed_actor(conn, did, lord_cid)
    if st == "pliable":
        suppressed, kept = False, []
        for c in out:
            k, cs = c.get("k"), list(c.get("c") or ())
            if c.get("direct") and lord_cid in cs:
                suppressed = True
                continue
            if k in ("laundry", "quarrel", "item", "box", "witchcraft", "hidden_tally", "poison_lead") or (k == "present" and c.get("r") == "alibi"):
                if lord_cid in cs:
                    suppressed = True
                    cs = [x for x in cs if x != lord_cid]
                    if not cs: continue
                    c = {**c, "c": cs}
            kept.append(c)
        if suppressed and did:
            deeds.record(conn, "complicity", officer_cid, beneficiary_ids=[lord_cid], fort_id=case.get("fort_id") or "", county_id=case.get("county_id") or "",
                         minute=minute, ref_id=did, crime_key=(case.get("crime") or "murder"), origin="play", deed_id=f"deed_complicity_{deeds.h(f'{cid_}|{officer_cid}|{lord_cid}')}")
        return kept, {"stance": "pliable", "suppressed": suppressed, "uncovered": False, "bend_lord": suppressed}
    honest_sus = _top_suspect([c for c in out if c.get("k") in ("laundry", "present", "quarrel")], {officer_cid, vic})
    uncovered = bool(lord_actor and (honest_sus == lord_cid or (lord_cid in sclues["blood_cids"] and len(sclues["blood_cids"]) == 1)))
    if uncovered and did:
        deeds.learn(conn, officer_cid, did, "evidence", minute, feel=True, queue=False)
    return out, {"stance": "honest", "suspect": honest_sus, "suppressed": False, "uncovered": uncovered, "bend_lord": False}

def save_inquire_resolution(conn, case_id, officer_cid, day_ord, info):
    """Persist cover_lead/trail_uncovered on fresh CaseNode.detail after je.add_findings."""
    from db import justice_engine as je
    fresh = je.case_of(conn, case_id)
    if not fresh or not isinstance(info, dict): return
    det = dict(fresh.get("detail_obj") or {})
    st = info.get("stance") or "honest"
    det["cover_lead"] = {"by": officer_cid, "stance": st, "day": int(day_ord),
                         **({"suppressed": bool(info.get("suppressed"))} if st == "pliable" else {"suspect": str(info.get("suspect") or "")})}
    if info.get("uncovered"): det["trail_uncovered"] = True
    _save(conn, je, case_id, det)

def plant_evidence(conn, planter_cid, target_cid, case_id, item_id, *, room_id="", now_min=None, locations=None):
    from db import deeds, justice_engine as je, room_items as RI, search, strongbox
    if not planter_cid or not target_cid or planter_cid == target_cid or not item_id: return {"ok": False, "reason": "bad_args"}
    tgt, case = _soul(conn, target_cid), (je.case_of(conn, case_id) if case_id else None)
    if not tgt or tgt["dead"] or not case or case.get("state") not in OPEN_STATES: return {"ok": False, "reason": "unavailable"}
    row = _rows(conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (ow:Character)-[:OWNS_ITEM]->(i) RETURN coalesce(i.bonus, ''), coalesce(i.blob, ''), ow.id ORDER BY ow.id LIMIT 1", {"i": item_id})
    blob, rid = (search._blob(row[0][1]) if row else {}), (room_id or strongbox.sleeping_room(conn, target_cid) or "")
    if not row or str(item_id).startswith("ltr_") or row[0][0] in search._NOT_THINGS or blob.get("seized") or not rid: return {"ok": False, "reason": "cannot plant that item"}
    minute = _now_min(conn, now_min)
    day_ord, is_garm = max(1, minute // 1440), search._is_garment(blob)
    if isinstance(blob.get("in_station"), dict): RI._cancel_station_job(conn, blob, item_id)
    if is_garm: RI._strip_worn(conn, row[0][2] or planter_cid, {item_id}, rid)
    for k in ("in_station", "placed", "hidden_by"): blob.pop(k, None)
    blob.update(planted_by=planter_cid, planted_day=day_ord, planted_case=case_id, kept=rid, carrier=None)
    if not is_garm and case.get("deed_id"): blob.setdefault("stolen_deed", case["deed_id"])
    conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": item_id})
    conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": item_id})
    conn.execute("MATCH (i:ItemNode {id: $i}), (l:LocationNode {id: $l}) CREATE (i)-[:ITEM_AT]->(l)", {"i": item_id, "l": rid})
    if is_garm: conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": target_cid, "i": item_id})
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": item_id, "b": RI._dump_blob(blob)})
    plant_did = deeds.record(conn, "slander", planter_cid, victim_id=target_cid, place_id=rid, fort_id=case.get("fort_id") or "", county_id=case.get("county_id") or "",
                             minute=minute, ref_id=case_id, origin="play", facts=["planted", f"item:{item_id}"],
                             deed_id=f"deed_plant_{deeds.h(f'{case_id}|{planter_cid}|{target_cid}|{item_id}')}") or ""
    seen_by = [c for c, loc in (sorted(locations.items()) if (locations and plant_did) else ())
               if loc == rid and c not in (planter_cid, target_cid) and (_soul(conn, c) or {}).get("dead") is False
               and _h01(f"plant|see|{case_id}|{item_id}|{c}|{day_ord}") < 0.45 and (deeds.learn(conn, c, plant_did, "saw", minute, queue=False) or True)]
    det = case.get("detail_obj") or {}
    det["planted"] = [e for e in (det.get("planted") or ()) if isinstance(e, dict)][-2:] + [{"item": item_id, "target": target_cid, "by": planter_cid, "deed": plant_did, "day": day_ord}]
    _save(conn, je, case_id, det)
    return {"ok": True, "item_id": item_id, "room_id": rid, "deed_id": plant_did, "seen_by": seen_by}

def frame_scapegoat(conn, lord_cid, scapegoat_cid, case_id, *, item_id="", room_id="", charge=True, now_min=None, locations=None):
    from db import justice_engine as je
    minute, planted = _now_min(conn, now_min), None
    if item_id:
        planted = plant_evidence(conn, lord_cid, scapegoat_cid, case_id, item_id, room_id=room_id, now_min=minute, locations=locations)
        if not planted.get("ok"): return planted
        je.add_findings(conn, case_id, [{"k": "item", "c": [scapegoat_cid], "r": item_id, "by": lord_cid, "d": max(1, minute // 1440)}])
    if not charge: return {"ok": True, "case_id": case_id, "planted": planted, "charged": False}
    import cases_api
    res = cases_api.charge_case(conn, lord_cid, case_id, scapegoat_cid)
    return {**res, "planted": planted, "charged": bool(res.get("ok"))}

def check_frame_exposure(conn, case_id, *, now_min=None):
    from db import case_trail, justice_engine as je, virtues
    case = je.case_of(conn, case_id) if case_id else None
    det = (case or {}).get("detail_obj") or {}
    planted = [e for e in (det.get("planted") or ()) if isinstance(e, dict)]
    if not case or not planted or det.get("frame_exposed"): return {"ok": True, "exposed": False, "judged": []}
    cracked, dids = [str(c) for c in (det.get("cracked") or ()) if c], [e["deed"] for e in planted if e.get("deed")]
    saw = [r[0] for r in _rows(conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed) WHERE d.id IN $ids AND k.via = 'saw' AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"ids": dids})] if dids else []
    if not cracked and not saw: return {"ok": True, "exposed": False, "judged": []}
    minute, p0 = _now_min(conn, now_min), planted[-1]
    planter, scapegoat, plant_did = p0.get("by") or "", p0.get("target") or "", p0.get("deed") or ""
    live = _live_ids(conn, ([scapegoat], cracked, saw, case_trail._inquiry_circle(det), _councillors_of(conn, planter)), {planter}, 16)
    shows, betrays = virtues.deed_virtues_for("suborned")
    judged = _judge_cover(conn, live, planter, plant_did, shows, betrays, "frame_exposed", {scapegoat}, minute, "evidence", -20, -25, -10, -12)
    det["frame_exposed"] = max(1, minute // 1440)
    _save(conn, je, case_id, det)
    return {"ok": True, "exposed": True, "judged": judged, "deed_id": plant_did}

def dispose_bloody_garment(conn, cid, item_id, method, *, room_id="", fort_id="", now_min=None, locations=None):
    from db import laundry_engine as le, outfit_catalogue as OC, outfit_store, room_items as RI, station_jobs as sj, wardrobe
    m = str(method or "").strip().lower()
    if m not in ("laundry", "wash", "burn") or not cid or not item_id: return {"ok": False, "reason": "bad_args"}
    row = _rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.blob", {"c": cid, "i": item_id})
    b = wardrobe._parse_blob(row[0][0]) if row else None
    if not b or not outfit_store.is_garment(b): return {"ok": False, "reason": "not_owned" if not row else "not_a_garment"}
    minute = _now_min(conn, now_min)
    if m == "laundry":
        sroom = room_id or (sj.resolve_station_room(conn, fort_id, "laundry") if fort_id else "")
        if not sroom: return {"ok": False, "reason": "no_laundry_station"}
        cur = (sj._load_all(conn).get(str(sroom)) or {}).get("items") or []
        if str(item_id) not in {str(x.get("item_id") or "") for x in cur} and len(cur) >= sj.QUEUE_CAP:
            return {"ok": False, "reason": "The laundry basket is full."}
        prev_st = b.get("in_station") if isinstance(b.get("in_station"), dict) else None
        if prev_st and str(prev_st.get("room") or "") not in ("", str(sroom)):
            RI._cancel_station_job(conn, b, item_id)
        conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": item_id})
        return le.drop_in_laundry(conn, cid, sroom, [item_id], minute)
    if m == "wash" and room_id and not wardrobe.room_has_water(conn, room_id): return {"ok": False, "reason": "no_water"}
    if m == "burn":
        if room_id and not wardrobe.room_has_hearth(conn, room_id): return {"ok": False, "reason": "no_hearth"}
        if b.get("kept") == outfit_store.WORN and b.get("carrier") not in (None, "", cid):
            return {"ok": False, "reason": "worn_by_another"}
        vals = b.get("values") or {}
        if (OC.CATALOGUE.get(vals.get("g")) or {}).get("essential"):
            clothed = sum(1 for ob in wardrobe._owned_blobs(conn, cid).values()
                          if (ob.get("values") or {}).get("slot") not in wardrobe._NON_GARMENT_SLOTS)
            if clothed <= 1: return {"ok": False, "reason": "sole_garment"}
    if isinstance(b.get("in_station"), dict) or isinstance(b.get("placed"), dict) or (m == "burn" and b.get("kept") not in (outfit_store.WORN, outfit_store.CARRIED)):
        if isinstance(b.get("in_station"), dict): RI._cancel_station_job(conn, b, item_id)
        b.pop("in_station", None); b.pop("placed", None); b["kept"], b["carrier"] = outfit_store.CARRIED, cid
        conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": item_id})
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": item_id, "b": RI._dump_blob(b)})
    return le.self_wash_garments(conn, cid, [item_id], room_id, minute, locations=locations) if m == "wash" else wardrobe.burn_garment(conn, cid, item_id, minute)

def _escalate_burial(conn, lord_cid, case, det, county, bury_did, minute, day_ord, judged):
    from db import deeds, instrument_cover, justice_engine as je, lieges, shire_session as ss, virtues, word
    case_id, did, vic = case["id"], case.get("deed_id") or "", case.get("victim_id") or ""
    sheriff, liege = (ss.sheriff_of(conn, county, create=True) if county else None), (lieges.liege_of(conn, lord_cid) if lord_cid else None)
    if liege and liege != lord_cid and liege not in judged:
        deeds.learn(conn, liege, bury_did, "letter", minute, feel=False, queue=False)
        virtues.judge(conn, liege, lord_cid, (), ("Honest", "Just"), virtues.W_SECONDHAND, "buried_inquiry", deed_id=bury_did)
        judged.append(liege)
    auth = sheriff or liege or ""
    for k in ("doom", "doom_applied", "closed"): det.pop(k, None)
    det.update(burial_judged=day_ord, burial_escalated=True, sheriff_inquiry={"by": auth, "liege": liege or "", "day": day_ord, "reason": "hasty_burial"})
    lord_actor = _is_deed_actor(conn, did, lord_cid)
    hard = lord_actor and (bool(det.get("trail_uncovered")) or bool(did and _rows(conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) WHERE k.via IN ['saw', 'evidence'] AND c.id <> $l AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1", {"d": did, "l": lord_cid})))
    letter_id = None
    if hard and auth:
        je._set_case(conn, case_id, state="bound_over", court="shire", accused_id=lord_cid, accuser_id=auth, detail=json.dumps(det))
        letter_id = (ss.on_pressed(conn, case_id, auth) or {}).get("letter")
    else:
        det.setdefault("inquiry", {})["investigator"] = auth
        je._set_case(conn, case_id, state="inquiry", court="shire", accused_id="", accuser_id=auth, detail=json.dumps(det))
        if auth:
            town = ((ss.hall_of(conn, county) if county else None) or {}).get("town_name") or "the county town"
            dtxt = ss.sitting_words(conn, minute, county or "", case_id=case_id) or "the next sitting"
            vr = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": vic}) if vic else []
            letter_id = instrument_cover.mint_sealed(conn, "shire_summons", auth, lord_cid, _SHIRE_WRIT_FORM.format(victim=(vr[0][0] if vr and vr[0][0] else "a noble of the house"), town=town, day=dtxt), intent="court_summons", drama_ev=case_id)
            try: word.send_word(conn, facts=[f"The sheriff has reopened the inquiry into {word.tok(vic)}'s death and summoned you before the shire at {town}."], subjects=[c for c in (vic, auth) if c], origin_id=case.get("fort_id") or county or "", scope=word.HOUSEHOLD, kind="sheriff_inquiry", urgent=True, at_minute=minute, case_ids=[case_id])
            except Exception as exc: print(f"[cover_up] sheriff word skipped: {exc}")
    return {"authority": auth, "sheriff": sheriff or "", "liege": liege or "", "bound_over": bool(hard and auth), "letter_id": letter_id}

def on_inquiry_buried(conn, lord_cid, case_id, *, disposition="no_fault", now_min=None):
    from db import case_trail, deeds, justice_engine as je, kin
    case = je.case_of(conn, case_id) if (disposition == "no_fault" and lord_cid and case_id) else None
    det = (case or {}).get("detail_obj") or {}
    if not case or det.get("burial_judged"): return {"ok": True, "judged": [], "escalated": False, "lines": []}
    minute = _now_min(conn, now_min)
    day_ord, did, vic = max(1, minute // 1440), case.get("deed_id") or "", case.get("victim_id") or ""
    fort, county = case.get("fort_id") or "", case.get("county_id") or je.county_of(conn, case.get("fort_id") or "")
    clues = case_trail.slain_clues(conn, case_id, fort_id=fort, now_min=minute)
    found_c = any(isinstance(f, dict) and f.get("k") in ("witness", "witness_unknown", "laundry", "item", "record", "quarrel", "suspect") and f.get("c") for f in (det.get("found") or ()))
    has_unres = bool(clues["blood"] or clues["quarrels"] or clues["present"] or det.get("trail_uncovered") or found_c)
    is_viol = str(case.get("crime") or "").lower() in _VIOLENT_CRIMES or (case_trail.trail_of(conn, did).get("spec") == "found_slain")
    if not (is_viol or has_unres): return {"ok": True, "judged": [], "escalated": False, "lines": []}
    bury_did = deeds.record(conn, "concealment", lord_cid, victim_id=vic, fort_id=fort, county_id=county, minute=minute, ref_id=case_id, crime_key="", origin="play", facts=["buried_inquiry", f"crime:{case.get('crime') or ''}"], deed_id=f"deed_bury_{case_id}_{day_ord}") or ""
    vkin = set(kin.close_kin(conn, vic, include_self=False)) if vic else set()
    live = _live_ids(conn, (vkin, case_trail._inquiry_circle(det), _councillors_of(conn, lord_cid)), {lord_cid, vic}, 16)
    judged = _judge_cover(conn, live, lord_cid, bury_did, (), ("Honest", "Just"), "buried_inquiry", vkin, minute, "told", -14, -15, -8, -10)
    lines = ["Whispers follow the hurried burial of the inquiry."] if judged else []
    escalated, esc_info = False, None
    if is_viol and _is_noble_or_councillor(conn, vic) and has_unres:
        esc_info, escalated = _escalate_burial(conn, lord_cid, case, det, county, bury_did, minute, day_ord, judged), True
        lines.append("Word of the buried inquiry reaches the shire; the sheriff intervenes.")
    else:
        det["burial_judged"] = day_ord
        _save(conn, je, case_id, det)
    return {"ok": True, "deed_id": bury_did, "judged": judged, "escalated": escalated, "escalation": esc_info, "lines": lines}

def bury_inquiry(conn, lord_cid, case_id, reason="", *, now_min=None):
    from db import justice_engine as je
    minute = _now_min(conn, now_min)
    res = je.close_inquiry(conn, case_id, "no_fault", reason=reason, by=lord_cid, minute=minute)
    return {**res, **on_inquiry_buried(conn, lord_cid, case_id, disposition="no_fault", now_min=minute)} if res.get("ok") else res
