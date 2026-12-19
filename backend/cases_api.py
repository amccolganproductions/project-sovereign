"""CASES API (cases epic C5a-1): the lord's orders on an open inquiry.

    GET  /api/cases/{case_id}/investigators   the lord's living seated councillors, each with his
                                               seat, a FEELING band for the skill that fits the
                                               case (never a number, never a conflict) and whether
                                               he is already on it
    POST /api/cases/inquire {case_id, officer_cid}   start_inquiry

Wire-up (main.py, after justice_api): import cases_api; cases_api.configure(conn);
app.include_router(cases_api.router).
"""
from fastapi import APIRouter, HTTPException

router = APIRouter()
_conn = None


def configure(conn):
    global _conn
    _conn = conn


def _db():
    import sys
    import justice_api
    conn = _conn or justice_api._conn
    if conn is None:
        m = sys.modules.get("main")
        conn = getattr(m, "conn", None) if m is not None else None
    if conn is None:
        raise HTTPException(status_code=503, detail="World database not initialized")
    return conn


def _fitting_skill(conn, case):
    """The skill the case's work leans on: stewardship for money crimes, intrigue for the rest.
    FR11a N1: by the deed's KIND, never its hidden trail (a tale and a true deed grade alike)."""
    from db import testimony
    return "stewardship" if testimony.is_money_case(conn, case) else "intrigue"


def investigators(conn, pid, case_id):
    """-> [{cid, name, seat, skill, band, on_it}] (see the module docstring); [] for no such case."""
    from db import justice_engine as je, officer_missions as om, skills
    case = je.case_of(conn, case_id)
    if not case:
        return []
    sk = _fitting_skill(conn, case)
    state = om._fe()._load_state(conn)
    on_it = {m.get("officer_cid") for m in om._missions(state)
             if m.get("state") in om.ACTIVE and m.get("kind") == "inquire"
             and m.get("case_id") == case_id}
    toks = {s: om._seat_tokens(conn, pid, s) for s in om.SEATS}    # captain / chaplain titles too
    # crime-flow A1.5: never the accused, nor the doer the lord's own telling names (matters.
    # _shown_doers: tale or true deed alike, never the hidden doer), nor a prisoner
    barred = {je.accused_shown(case)}     # FR13 N6: never an unfaced by-face case's true actor
    try:
        from db import matters
        barred |= set(matters._shown_doers(conn, pid, je._deed_id_of(conn, case) or ""))
    except Exception as exc:
        print(f"[cases_api] investigators doer bar skipped: {exc}")
    try:
        barred |= {r[0] for r in om._rows(
            conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) WHERE coalesce(c.council_of, '') = $p "
                  "RETURN DISTINCT c.id", {"p": pid})}
    except Exception:
        pass
    rows = [(c, n, rs) for c, n, rs in om._rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p AND "
                  "coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles ORDER BY c.id",
            {"p": pid}) if c not in barred]
    if not rows:
        return []
    from db import familiarity
    from db.outfit_store import has_column
    cand_cids = [r[0] for r in rows]
    tiers = familiarity.tiers_for(conn, pid, cand_cids) if pid else {}
    need_fact = [c for c in cand_cids if pid and c != pid and tiers.get(c, 0) < 2]
    fact_known = ({r[0] for r in om._rows(
        conn, "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character) WHERE b.id IN $ids "
              "AND r.via <> 'claimed' AND r.key = $k RETURN DISTINCT b.id",
        {"a": pid, "ids": need_fact, "k": f"skill_{sk}"})} if need_fact else set())
    known_set = {c for c in cand_cids if pid and (c == pid or tiers.get(c, 0) >= 2 or c in fact_known)}
    have_col = skills._has_new_cols(conn) if sk in skills.NEW_SKILLS else has_column(conn, "Character", sk)
    sk_vals = ({r[0]: int(r[1]) for r in om._rows(
        conn, f"MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.{sk}, -1)",
        {"ids": sorted(known_set)}) if r[1] is not None and int(r[1]) >= 0} if known_set and have_col else {})
    out, reach = [], _reach_fn(conn, pid)
    for cid, name, roles in rows:
        have = {str(r).strip().lower() for r in (roles or [])}
        seat = next((s for s in om.SEATS if have & toks[s]), (roles or [""])[0] if roles else "")
        band = (skills.skill_word(sk, sk_vals[cid] if cid in sk_vals else skills.skill_of(conn, cid, sk))
                if cid in known_set else "untried")
        out.append({"cid": cid, "name": name or "", "seat": str(seat), "skill": sk, "band": band,
                    "on_it": cid in on_it, "reach": reach(cid)})
    return out


def _reach_fn(conn, pid):
    """crime-flow D3, ORDERS TRAVEL said BEFORE the click: how an order to a soul would go now -
    'here' (in the lord's room: spoken), 'keep' (elsewhere in the keep he is at home in: his page
    carries it), 'away' (a sealed letter). The order gate's own tests (matter_post.face_to_face,
    _at_home, the place); the page may still be unable to go, and the answer then says why.
    Fail-soft: '' (the page says nothing before the click)."""
    try:
        from db import matter_post as mp, post_engine as pe
        cache = {}
        place = pe.place_of_char(conn, pid) if mp._at_home(conn, pid) else ""
    except Exception as exc:
        print(f"[cases_api] order reach skipped: {exc}")
        return lambda _c: ""

    def reach(cid):
        try:
            if mp.face_to_face(conn, pid, cid, cache=cache):
                return "here"
            if place and cid not in mp._riders(conn, cache) and pe.place_of_char(conn, cid) == place:
                return "keep"
            return "away"
        except Exception:
            return ""
    return reach


KNOWN_STATES = ("inquiry", "accused", "bound_over", "tried")
# the states the case FILE opens for: KNOWN_STATES plus a grievance the lord knows (a wergild / grievance
# card on his docket). /api/cases/known keeps KNOWN_STATES - a grievance is not in "Cases you know of".
FILE_STATES = KNOWN_STATES + ("grievance",)
# FR6a (scenario g6): a SETTLED case stays on his file, read-only with its doom, when he knew it - by the same
# public-case rule as a charged one (told, accuser, accused, his circle, he holds the deed) or because he judged
# it himself (detail.judged_by). Never one he never knew. The file only: "Cases you know of" stays open cases.
FILE_STATES_SETTLED = FILE_STATES + ("settled", "moot")    # FR11a K7: moot = closed (the accused died)


def _holds_believed(conn, pid, deed_id):
    """Does the lord hold the deed? crime-flow C1: belief-blind - a deed he disbelieves is still his
    (his note gates nothing he may see). Name kept for its callers. Fail-soft: False."""
    if not deed_id:
        return False
    try:
        from db import deeds
        return bool(deeds._one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) "
                                     "RETURN d.id", {"c": pid, "d": deed_id}))
    except Exception:
        return False


_CASE_KEYS = ("id", "state", "crime", "accused_id", "accuser_id", "victim_id",
              "fort_id", "county_id", "court", "event_id", "minted_minute", "detail", "deed_id")
_CASE_COLS = ", ".join(f"k.{k}" for k in _CASE_KEYS[:-1]) + ", coalesce(k.deed_id, '')"


def _as_case(row):
    import json
    case = dict(zip(_CASE_KEYS, row))
    try:
        case["detail_obj"] = json.loads(case["detail"] or "{}") or {}
    except Exception:
        case["detail_obj"] = {}
    return case


def known_cases(conn, pid):
    """-> [{case_id, label, state}]: the open cases the lord knows of (told him, opened by him, or
    he holds the deed - justice_engine.lord_told), oldest first. `label` is the matter's words as the
    inquiry card states them (justice_api.matter_of), with the wronged soul when there is one.
    Fail-soft: a case that will not read is left out."""
    import justice_api
    from db import justice_engine as je, deeds, case_trail
    if not pid:
        return []
    out = []
    try:
        places, counties = justice_api._player_counties(pid, conn)
        spots = set(places) | set(counties)
        je._reopen_acquitted(conn)
        cases = [_as_case(r) for r in je._rows(
            conn, f"MATCH (k:CaseNode) WHERE k.state IN $st RETURN {_CASE_COLS} "
                  "ORDER BY k.minted_minute, k.id", {"st": list(KNOWN_STATES)})]
        namer = deeds.viewer_namer(conn, pid)
        vics = [c["victim_id"] for c in cases if c.get("victim_id") and c["victim_id"] != pid]
        if vics:
            namer.prefetch(vics)
        dids = sorted({c["deed_id"] for c in cases if c.get("deed_id")})
        held_deeds = ({r[0] for r in deeds._rows(
            conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) "
                  "WHERE d.id IN $ids RETURN DISTINCT d.id", {"c": pid, "ids": dids})}
            if dids else set())
    except Exception as exc:
        print(f"[cases_api] known cases skipped: {exc}")
        return []
    for cobj in cases:
        row = _known_row(conn, pid, cobj["id"], spots, namer, case=cobj, held_deeds=held_deeds)
        if row:
            out.append(row)
    return out


def _called_at_court(case_id, pid):
    """CASES C5i: is `case_id` the case CALLED at a live formal court sitting with a judge (the lord
    himself, or his appointed Justice with the lord looking on)? Fail-soft False."""
    try:
        import parley_session as ps
        if not ps.formal_is_court() or not ps.formal_judge():
            return False
        return bool(pid) and (ps.court_state() or {}).get("called") == case_id
    except Exception:
        return False


def inquiry_reached(pid, case):
    """The covert-inquiry gate: has this open inquiry reached the lord? His own, told to him
    (detail.lord_told), or he sits in its circle (case_trail._inquiry_circle). NOT je.lord_told:
    its deed-holding branch would show a culprit lord the inquiry into his own crime (case_trail:
    WHO LEARNS). Shared by _known_row and matters._inquiry_cards (crime-flow A1.2)."""
    from db import case_trail
    det = case.get("detail_obj") or {}
    return bool((det.get("inquiry") or {}).get("by") == pid or det.get("lord_told")
                or pid in case_trail._inquiry_circle(det))


def _known_row(conn, pid, cid_, spots, namer, states=KNOWN_STATES, *, case=None, held_deeds=None):
    """One open case as the lord knows it -> {case_id, label, state}, or None when he does not know
    it (the /known rule; shared with the case file so it checks ONE case, not the world). Fail-soft."""
    import justice_api
    from db import justice_engine as je, case_trail
    try:
        if case is None:
            case = je.case_of(conn, cid_)
        if not case or case["state"] not in states:
            return None
        det = case.get("detail_obj") or {}
        mine = (det.get("inquiry") or {}).get("by") == pid
        # CASES C5i: the case now called at his live moot (he judges it, or watches his Justice judge it)
        # is his to see whoever carried the word of it: he sits before it (the gates below are skipped;
        # the label still carries the victim)
        if case["state"] in ("settled", "moot") and not _called_at_court(cid_, pid):
            # FR8a C3: a SETTLED case is his only when he knows how it ended - justice_api.outcome_known
            # (word reached him, a party, its inquirer or circle, his own court's doom, or the judgement
            # deed he holds; any county) or he judged it. NEVER holding the crime deed: a covert inquiry
            # closed "no fault" must not show its end.
            if not (justice_api.outcome_known(conn, pid, case, spots) or det.get("judged_by") == pid):
                return None
        elif not _called_at_court(cid_, pid):
            # his own ground, or a matter he opened (as matters.py's inquiry list)
            if not mine and not (case.get("fort_id") in spots or case.get("county_id") in spots):
                return None
            if case["state"] == "inquiry":
                # covert: only one it has reached. NOT je.lord_told - its deed-holding branch
                # would show a culprit lord the inquiry into his own crime (case_trail: WHO LEARNS).
                if not inquiry_reached(pid, case):
                    return None
            elif case["state"] == "grievance":
                # NOT public and no one charged: holding the deed is not knowing the grievance
                # (a deed glimpsed as a stranger's would name its doer through the file; a
                # grievance against the lord himself is not his to read). Review 11-26.
                if not (det.get("lord_told") or case.get("accuser_id") == pid):
                    return None
            else:
                # charged (public): he holds the deed (whatever he believes), accuses, is
                # accused, is told, or sits in its circle
                _did = case.get("deed_id") or ""
                _held = (bool(_did) and _did in held_deeds) if held_deeds is not None \
                    else _holds_believed(conn, pid, _did)
                if not (det.get("lord_told") or case.get("accused_id") == pid
                        or det.get("judged_by") == pid
                        or case.get("accuser_id") == pid or pid in case_trail._inquiry_circle(det)
                        or _held):
                    return None
        label = justice_api.matter_of(case.get("crime") or "")
        vic = case.get("victim_id") or ""
        if vic and vic != pid:
            label += f", a wrong done to {namer(vic) or 'someone'}"
        if case["state"] == "inquiry" and det.get("cold_since"):
            label += " (gone cold)"          # C8: nobody has worked it in sixty days
        # deed_id (crime-flow): a known case's deed is one he holds (the case reached him through it);
        # the client and the scenario join a case to its deed by it
        return {"case_id": cid_, "label": label, "state": case["state"],
                "deed_id": str(case.get("deed_id") or "")}
    except Exception as exc:
        print(f"[cases_api] known case {cid_} skipped: {exc}")
        return None


@router.get("/api/cases/known")
def get_known_cases(suspects: int = 0):
    import justice_api
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid = justice_api._player_id()
    rows = known_cases(conn, pid)
    if not suspects:    # the plain list ("Ask about a matter…") stays cheap: no case file per row
        return {"ok": True, "cases": rows}
    for r in rows:      # cases C6a: the picker's suspects ride each row (one request); the case file's own list
        try:
            r["suspects"] = (case_file(conn, pid, r["case_id"]) or {}).get("suspects") or []
        except Exception as exc:
            print(f"[cases_api] known suspects skipped: {exc}")
            r["suspects"] = []
    return {"ok": True, "cases": rows}


@router.get("/api/cases/{case_id}/investigators")
def get_investigators(case_id: str):
    import justice_api
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid = justice_api._player_id()
    return {"case_id": case_id, "investigators": investigators(conn, pid, case_id)}


@router.get("/api/cases/{case_id}/topics")
def get_topics(case_id: str):
    """The topic questions this case's trail can answer (cases C5c): {ok, topics: [{id, label}]}."""
    from db import justice_engine as je, testimony
    conn = _db()
    try:
        return {"ok": True, "topics": testimony.topics_for(conn, je.case_of(conn, case_id))}
    except Exception as exc:
        print(f"[cases_api] topics skipped: {exc}")
        return {"ok": True, "topics": []}


@router.post("/api/cases/inquire")
def post_inquire(body: dict):
    import justice_api
    from db import matter_post, officer_missions as om
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid = justice_api._player_id()
    cid_s, off = str((body or {}).get("case_id") or "").strip(), str((body or {}).get("officer_cid") or "").strip()
    if not cid_s or not off or not pid: raise HTTPException(status_code=400, detail="no case or officer named")
    seen = matter_post._known_case(conn, pid, cid_s)
    if not seen: raise HTTPException(status_code=400, detail="no such case")
    if seen["state"] != "inquiry":
        raise HTTPException(status_code=400, detail="only an open inquiry can be looked into; this matter is already before a court or done")
    g = matter_post.order_gate(conn, pid, "inquire", {"case_id": cid_s, "officer_cid": off})
    if g is not None: return g
    res = om.start_inquiry(conn, pid, cid_s, off)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("reason") or "cannot look into that case")
    try:
        from db import case_trail as _ct_in, cover_up as _cu_in
        if _ct_in.trail_of(conn, seen.get("deed_id") or "").get("spec") == "found_slain":
            _cu_in.assign_investigator(conn, pid, cid_s, off, now_min=_now(), deferred=True)
    except Exception as exc:
        print(f"[cases_api] found_slain investigator hook skipped: {exc}")
    matter_post.clear_order_failure(conn, matter_post.order_key("inquire", {"case_id": cid_s}))
    return {"ok": True, "mission_id": res["mission_id"], "due_day": res["due_day"],
            "case_id": res["case_id"], "officer_cid": res["officer_cid"], "line": res.get("line") or ""}



def settled_shown(conn, pid, d):
    """FR11a N16: is deed `d` settled (absolved / a doom that stands) AS THE LORD SEES IT? A settlement
    made by a case hidden from him (justice_api.case_view: a covert inquiry, a doom he was never told
    of) is no settlement to him - the Deeds sheet, the docket and open_case must not betray it."""
    from db import deeds
    if not d or not (d.get("absolved") or deeds.punished(d)):
        return False
    try:
        import justice_api
        raw = justice_api._case_of_deed(conn, d.get("id") or "")
        return not (raw and justice_api.case_view(conn, pid, raw)[1])
    except Exception as exc:
        print(f"[cases_api] settled view skipped: {exc}")
        return True


def open_case(conn, pid, deed_id, minute=None):
    """crime-flow C1 (C_contract): "Open a case" on a crime the lord holds, belief-blind, his own
    lands only. The lord leads it (detail.inquiry.by = pid, no investigator: sending someone is the
    separate /api/cases/inquire). A standing case on the deed is reused or promoted by
    je.open_inquiry (never a second case); a charged one is returned as it stands; a settled one
    refuses with its id. The case is marked told to him (it is his).
    -> {ok, case_id, reason, existing}"""
    import justice_api
    from db import justice_engine as je, deeds
    did = str(deed_id or "").strip()
    out = {"ok": False, "case_id": "", "reason": "", "existing": False}
    if not pid or not did:
        return {**out, "reason": "There is no such matter."}
    held = deeds._one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                            "RETURN d.id, coalesce(r.via, '')", {"c": pid, "d": did})
    d = deeds.get(conn, did) if held else None
    if not d:
        return {**out, "reason": "You know of no such matter."}
    # FR2 [11]: not his own true deed, and not a crime already settled (an acquittal may reopen)
    if held[1] == "did" and not d.get("rumour"):
        return {**out, "reason": "You cannot open a case on your own deed."}
    if settled_shown(conn, pid, d):     # FR11a N16: never a settlement made out of his sight
        return {**out, "reason": "That matter is already settled."}
    if not deeds.effective_crime_key(d):
        return {**out, "reason": "That is no crime the law can look into."}
    places, counties = justice_api._player_counties(pid, conn)
    spots = set(places) | set(counties)
    if not (d.get("fort_id") in spots or d.get("county_id") in spots):
        return {**out, "reason": "It lies outside your lands."}
    minute = int(deeds._now(conn) if minute is None else minute)
    # FR13 N8: a covert NPC inquiry on it he was never told of is CLAIMED as his, as a fresh one
    # would be (the refusal / the old accuser must not tell him someone was already on it)
    pre = justice_api._case_of_deed(conn, did)
    covert = bool(pre) and pre.get("state") == "inquiry" and not inquiry_reached(pid, pre)
    res = je.open_inquiry(conn, did, "", opened_by=pid, minute=minute)
    kid = res.get("case_id") or ""
    if not res.get("ok"):
        kase = je.case_of(conn, kid) if kid else None
        if (kase and kase["state"] in ("settled", "moot")
                and justice_api.case_view(conn, pid, kase)[1]):
            # FR13 N8: settled / moot by a court out of his sight - reopened in place as HIS inquiry
            # (one case per deed), so "Open a case" answers the same whether or not it was settled
            _claim_case(conn, pid, kase, minute, archive=True)
            res = {"ok": True, "case_id": kid, "existing": False}    # as a fresh case reads to him
        elif not kase or kase["state"] not in KNOWN_STATES:
            # settled, folded away or beyond the doom of men: no case to open, and never a second one.
            # FR11a K4: a refusal names no case id, and a case hidden from him (a covert NPC "no fault"
            # closure, a doom never told him) gets the plain refusal, never the court's own reason
            hid = bool(kase) and justice_api.case_view(conn, pid, kase)[1]
            return {**out, "reason": "No case can be opened on it." if hid else
                    (res.get("reason") or "No case can be opened on it.").capitalize().rstrip(".") + "."}
        else:
            res = {"ok": True, "case_id": kid, "existing": True}      # charged: it stands, it is his to follow
    elif covert and kid == pre.get("id"):
        kase = je.case_of(conn, kid)
        if kase and kase.get("state") == "inquiry":
            _claim_case(conn, pid, kase, minute, archive=False)
            res = {**res, "existing": False}                         # as a fresh case reads to him
    je.mark_lord_told(conn, kid, minute or 1)
    return {"ok": True, "case_id": kid, "reason": "", "existing": bool(res.get("existing"))}


def _claim_case(conn, pid, kase, minute, archive):
    """FR13 N8: make the deed's one case the lord's own inquiry in place - inquiry.by and accuser_id the
    lord, the old accuser kept as detail.covert_accuser; `archive`: a settled / moot one's closure is
    archived (je._archive_closure) and it walks back to 'inquiry'."""
    import json
    from db import justice_engine as je
    det = kase.get("detail_obj") or {}
    old = kase.get("accuser_id") or ""
    if old and old != pid:
        det["covert_accuser"] = old
    if archive:
        je._archive_closure(det)
        det.pop("closed", None)
    inq = det.get("inquiry") or {}
    det["inquiry"] = {"of": inq.get("of") or kase.get("crime") or "", "by": pid,
                      "investigator": inq.get("investigator") or "", "minute": int(minute or 0),
                      "investigators": list(inq.get("investigators") or [])}
    props = {"accuser_id": pid, "detail": json.dumps(det)}
    if archive:
        props.update(state="inquiry", accused_id="", court="")
    je._set_case(conn, kase["id"], **props)


@router.post("/api/cases/open")
def post_open_case(body: dict):
    """Open a case on a crime he holds in his lands (crime-flow C1): cases_api.open_case."""
    import justice_api
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid = justice_api._player_id()
    return open_case(conn, pid, str((body or {}).get("deed_id") or ""))

# ---------------------------------------------------------------- search a chamber (cases C6b)

def _search_ctx():
    """(conn, pid, here): the lord and the room he stands in (as the other endpoints read it)."""
    import sys
    import justice_api
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid = justice_api._player_id()
    m = sys.modules.get("main")
    here = str((getattr(m, "character_locations", None) or {}).get(pid) or "")
    return conn, pid, here


def _search_payload(conn, pid, res):
    """The listing the client draws: things by owner (names as the lord knows them), the box, findings."""
    from db import deeds
    namer = deeds.viewer_namer(conn, pid)
    namer.prefetch(list(res.get("owners") or []))

    def nm(c):
        return namer(c) or "someone"
    items = [{"id": e["id"], "name": e["name"], "kind": e["kind"], "owner": e["owner"],
              "owner_name": nm(e["owner"]), "tied": bool(e.get("tied")), "gist": e.get("gist") or ""}
             for e in res.get("items") or ()]
    box = res.get("box")
    row = _rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": res.get("room_id") or ""})
    return {"ok": True, "room_id": res.get("room_id") or "", "room_name": (row[0][0] if row else "") or "",
            "case_id": res.get("case_id") or "", "owners": [{"id": o, "name": nm(o)} for o in res.get("owners") or ()],
            "items": items,
            "box": ({"owner": box["owner"], "owner_name": nm(box["owner"]), "coin": box["coin"],
                     "coin_words": _coin_words(box["coin"])} if box else None),
            "found": [f["k"] for f in res.get("found") or ()]}


def _coin_words(pence):
    from db import finance_model as fm
    return fm.fmt_lsd(int(pence)) if int(pence or 0) > 0 else "nothing"


def _refused(res):
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("reason") or "that cannot be done")
    return res


@router.post("/api/cases/search")
def post_search(body: dict):
    """{room_id?, case_id?}: the lord searches the chamber he stands in -> the listing (see
    _search_payload); findings tied to the case and the strongbox's coin are on the case at once."""
    from db import search
    conn, pid, here = _search_ctx()
    room = str((body or {}).get("room_id") or here)
    return _search_payload(conn, pid, _refused(search.lord_search(
        conn, pid, room, here, str((body or {}).get("case_id") or ""))))


@router.post("/api/cases/{case_id}/evidence")
def post_evidence(case_id: str, body: dict):
    """{item_id, room_id?}: put a found thing (item / garment / letter) on the case."""
    from db import search
    conn, pid, here = _search_ctx()
    res = _refused(search.put_on_case(conn, pid, case_id, str((body or {}).get("item_id") or ""),
                                      str((body or {}).get("room_id") or here), here))
    return {"ok": True, "kind": res["finding"]["k"], "line": "You set it down on the matter."}


@router.post("/api/cases/search/take")
def post_search_take(body: dict):
    """{item_id, case_id?, room_id?}: seize a found thing (it is yours, stamped with the case)."""
    from db import search
    conn, pid, here = _search_ctx()
    res = _refused(search.seize(conn, pid, str((body or {}).get("case_id") or ""),
                                str((body or {}).get("item_id") or ""),
                                str((body or {}).get("room_id") or here), here))
    _nm = str(res.get('name') or 'it')
    _nm = (_nm[:1].lower() + _nm[1:]) if _nm.split(' ', 1)[0] in ('A', 'An', 'The') else _nm   # 'You take a letter.'
    return {"ok": True, "item_id": res["item_id"], "line": f"You take {_nm}."}


@router.post("/api/cases/search/letter")
def post_search_letter(body: dict):
    """{letter_id, room_id?}: a found letter's body, read as its owner would; its state is untouched."""
    from db import search
    conn, pid, here = _search_ctx()
    return _refused(search.letter_view(conn, pid, str((body or {}).get("letter_id") or ""),
                                       str((body or {}).get("room_id") or here), here))


@router.post("/api/cases/search/order")
def post_search_order(body: dict):
    """{officer_cid, target_cid, case_id?}: send the marshal or spymaster to search a soul's chamber."""
    from db import matter_post, officer_missions as om
    conn, pid, _here = _search_ctx()
    b = body or {}
    off, tgt, cid_s = str(b.get("officer_cid") or "").strip(), str(b.get("target_cid") or "").strip(), str(b.get("case_id") or "").strip()
    if not pid or not off or not tgt: raise HTTPException(status_code=400, detail="no officer or soul named")
    if off == tgt: raise HTTPException(status_code=400, detail="he cannot search his own chamber")
    if tgt == pid: raise HTTPException(status_code=400, detail="that chamber is not in your keep to search")
    if cid_s and not matter_post._known_case(conn, pid, cid_s): raise HTTPException(status_code=400, detail="no such case")
    try:        # the client asks for the marshal first: at home, when he cannot go (abroad, in the cells, on an errand,
        # riding home, already carrying one of the lord's orders) and the other searching seat is held by a free soul,
        # that officer goes instead; away from home no swap (swapping would tell him the marshal is abroad)
        if matter_post._at_home(conn, pid) and any(om.seat_holder(conn, pid, s) == off for s in om.SEARCH_SEATS):
            away, st, riding, day = (matter_post._away_fn(conn, None, pid), om._fe()._load_state(conn),
                                     matter_post.live_riding_orders(conn), int(om._today(conn)))
            def _free(c):
                return (bool(c) and c not in (tgt, pid) and not away(c) and not matter_post._in_cells(conn, c)
                        and not om.active_of(st, c) and om.on_duty(st, c, day)
                        and not matter_post._mission_busy(riding, c))
            if not _free(off):
                alt = next((c for c in (om.seat_holder(conn, pid, s) for s in om.SEARCH_SEATS) if c != off and _free(c)), "")
                # only to an officer who stands before him: a note to the other one would name him, and so tell
                # where the first is not (OPEN_ITEMS, orders travel); without the swap the gate says plainly why
                if alt and matter_post.face_to_face(conn, pid, alt): off = alt
    except Exception as exc:
        print(f"[cases_api] search officer fallback skipped: {exc}")
    g = matter_post.order_gate(conn, pid, "search", {"officer_cid": off, "target_cid": tgt, **({"case_id": cid_s} if cid_s else {})})
    if g is not None: return g
    res = om.start_search(conn, pid, off, tgt, cid_s)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("reason") or "cannot send him to search")
    matter_post.clear_order_failure(conn, matter_post.order_key("search", {"target_cid": tgt}))
    return {"ok": True, "mission_id": res["mission_id"], "due_day": res["due_day"], "line": res.get("line") or ""}


# ---------------------------------------------------------------- the case file (cases C5e-1)

_STANDING = {"inquiry": "Being looked into, no one charged", "accused": "Charged",
             "bound_over": "Bound over for trial", "tried": "Tried",
             "grievance": "A wrong done, not yet pressed", "settled": "Settled"}
# a prepared cover lifts its topic's lack exactly as an honest answer does (it must never show itself
# through `lacking`): topic -> the claim kind it stands in for
_COVER_LIFTS = {"what_saw": "saw", "whereabouts": "at", "who_with": "with", "keys": "keys",
                "the_record": "record"}
_LACK_WORDS = {
    "means": "No one has yet said who held the keys.",
    "opportunity": "No one has yet said who was there at the hour.",
    "record": "The roll has not yet been read.",
    "witness": "No one has yet said what they saw.",
}
# Proof tally on case_file (WP-A A3): counted strictly from what the lord holds.
_FIRST_HAND_VIAS = frozenset({"saw", "did", "confessed"})
_NO_DOER_VIAS = frozenset({"saw_unknown", "told_unknown", "pieced_unknown"})
# claims that are no proof AGAINST anyone: silence, denial, and an alibi ('elsewhere')
_NON_PROOF_CLAIMS = frozenset({"dont_know", "refuse", "deny", "elsewhere"})
# Delivered finding kinds that count as physical / documentary records (rolls, ledgers, found things).
_RECORD_FINDINGS = frozenset({"record", "keys", "item", "box", "letter", "letters", "witchcraft", "hidden_tally"})
_FINDING_SORTS = {"item": ("search", "inquire"), "box": ("search", "inquire"),
                  "letter": ("search",), "watch": ("watch",), "letters": ("letters",)}


def _due_words(due, today):
    left = int(due or 0) - int(today or 0)
    return "any day now" if left <= 0 else ("tomorrow" if left == 1 else f"in about {left} days")


def _report_received(conn, m):
    """Did the lord receive this done inquiry's report? The mission carries the report word's id
    (om._resolve_inquire stamps `word_id`): received = that word's state is 'delivered'. A mission
    with no word id (an older save, or no word went) has nothing to wait for."""
    wid = m.get("word_id") or ""
    if not wid:
        return True
    try:
        from db import word
        return ((word._load(conn, wid) or {}).get("word") or {}).get("state") == "delivered"
    except Exception:
        return False


def _finding_named(f, namer, conn=None):
    """A found entry {k, c, r, by, d, t?} as the claim's refs_named (same keys as testimony's)."""
    def nm(c):
        return namer(c) or "someone"
    k, cs, r, t = f.get("k"), f.get("c") or [], f.get("r") or "", f.get("t") or ""
    named = {}
    if k in ("present", "keys", "origin", "origin_lost"):     # origin*: a tale traced (C5g-2b)
        named["who"] = ", ".join(nm(c) for c in cs)
    elif k in ("suspect", "unmask"):
        named["doer"] = ", ".join(nm(c) for c in cs)
    elif k == "witness":
        named["doer"] = ", ".join(nm(c) for c in cs)
    elif k == "record" and r:
        named["record"] = r
    if k in ("witness", "witness_unknown", "silent", "unmask") and r:
        named["source"] = nm(r)
    if k in ("item", "box", "letter"):             # a search or inquiry find: who / item / coin / gist
        if cs:
            named["who"] = nm(cs[0])
        if conn is not None:
            named.update(_search_refs(conn, k, r))
    if k in ("witchcraft", "hidden_tally", "laundry", "quarrel", "poison_lead") and cs:
        named["who"] = ", ".join(nm(c) for c in cs)
    if k in ("witchcraft", "hidden_tally") and t:
        named["item"] = t
    if k == "poison_lead" and r:
        named["record"] = r
    if k == "witness_unknown" and t:
        named["descriptor"] = t
    if k == "watch":        # C6b: c = who he was with, r = the places, t = the watched soul
        named["watched"] = nm(t) if t else "them"
        named["places"] = r
        named["with"] = ", ".join(nm(c) for c in cs)
    elif k == "letters":    # C6b: c = [the watched], r = how many were read
        named["watched"] = nm(cs[0]) if cs else "them"
        named["n"] = r
    return named


def _search_refs(conn, k, r):
    """What a search find shows: the item's name / the strongbox's coin in words / the letter's gist."""
    if k == "box":
        return {"coin": _coin_words(int(r) if str(r).isdigit() else 0)}
    row = _rows(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.name, i.blob", {"i": r})
    if not row:
        return {"item": "a thing"} if k == "item" else {"gist": ""}
    if k == "item":
        name = row[0][0] or "a thing"
        try:     # a garment's name is its period noun, not the stored placeholder
            import json as _j
            from db import dressing, outfit_store
            b = _j.loads(row[0][1] or "{}")
            if isinstance(b, dict) and outfit_store.is_garment(b):
                name = dressing.card(dict(b.get("values") or {})).get("name") or name
        except Exception:
            pass
        return {"item": name}
    from db import search
    return {"gist": search._letter_gist(search._blob(row[0][1])) or ""}


def _officer_belief(conn, officer, deed_id):
    """What the officer who reported a testimony made of the witness: 'believed' | 'heard' |
    'disbelieved', read from HIS OWN edge on the testified deed. '' when no officer brought it,
    or his edge says 'certain' (testimony taken before the lean was kept: not known)."""
    if not officer or not deed_id:
        return ""
    try:
        from db import deeds
        bel = deeds.belief_held(conn, officer, deed_id)
    except Exception as exc:
        print(f"[cases_api] officer belief unread: {exc}")
        return ""
    return bel if bel in ("believed", "heard", "disbelieved") else ""


def case_file(conn, pid, case_id):
    """GET /api/cases/{id}/file (plan 10h.3): ONLY what the lord holds of the case - the deed as he
    knows it, the testimony he heard (testified deeds on this case that he holds), the findings of
    inquiries that are DONE - what he still lacks, the leads afoot, and the inquiry card's choices.
    Never the answer. None when he does not know the case (the /known rule)."""
    import json
    import justice_api
    from db import justice_engine as je, deeds, case_trail, testimony, officer_missions as om, case_board
    case = je.case_of(conn, case_id) if case_id else None
    if not case:
        return None
    namer = deeds.viewer_namer(conn, pid)
    places_, counties_ = justice_api._player_counties(pid, conn)
    known = _known_row(conn, pid, case_id, set(places_) | set(counties_), namer, FILE_STATES_SETTLED)
    if not known:
        return None
    det = case.get("detail_obj") or {}
    charged = case["state"] != "inquiry"        # an open inquiry names no one yet
    if je.face_pending(case):
        charged = False                         # FR13 N6: a by-face case whose doer is not yet found names no one (any state)
    ids = [c for c in (case.get("accused_id"), case.get("accuser_id")) if c and charged]
    namer.prefetch(ids)
    acc, ter = case.get("accused_id") or "", case.get("accuser_id") or ""
    head = {"id": case_id, "state": case["state"], "label": known["label"],
            "standing": _STANDING.get(case["state"], case["state"]),
            # the lord himself is "you" on his own page ("Against you", "brought by you")
            "accused_name": ("you" if acc == pid else namer(acc) or "") if charged and acc else "",
            "accuser_name": ("you" if ter == pid else namer(ter) or "") if charged and ter else ""}
    if not charged and ter and ter != pid:      # an inquiry someone else brought shows who (never the accused)
        head["accuser_name"] = namer(ter) or "someone"
    shire_day = _shire_day_words(conn, case)
    if shire_day:                               # by the accused's station, never his guilt
        head["standing"] = f"Bound over to the shire court, which sits on {shire_day}"
    elif case.get("state") == "accused" and case.get("court") == "church":
        head["standing"] = CHURCH_STANDING      # a sin: neither his moot nor the shire
    deed = {"text": "", "when": ""}
    if case.get("deed_id"):
        try:
            import deeds_api
            sh = deeds_api.detail(conn, pid, case["deed_id"])
            deed = {"text": sh["text"], "when": sh.get("date") or ""}
        except Exception as exc:
            print(f"[cases_api] case file deed skipped: {exc}")
            if _called_at_court(case_id, pid):
                # CASES C5i: before the court the charge is read out, whoever carried the word of it to him
                try:
                    _dd = deeds.get(conn, case["deed_id"]) or {}
                    deed = {"text": deeds.render_charge(conn, _dd, viewer=pid) if _dd else "", "when": ""}
                except Exception as exc2:
                    print(f"[cases_api] court charge skipped: {exc2}")
    items = []
    said, topics_done = set(), set()
    try:    # CASES C7b: an officer's report has reached him -> the testimony he heard is taught to the lord, once
        _st_t = om._fe()._load_state(conn)
        _dirty = False
        for _mt in om._missions(_st_t):
            if (_mt.get("kind") == "inquire" and _mt.get("case_id") == case_id and _mt.get("owner_pid") == pid
                    and _mt.get("state") == "done" and not _mt.get("taught") and _mt.get("board")
                    and _report_received(conn, _mt)):
                om.teach_lord_heard(conn, _mt, pid, deeds._now(conn))
                _dirty = True
        if _dirty:
            om._fe()._save_state(conn, _st_t)
    except Exception as exc:
        print(f"[cases_api] heard testimony teach skipped: {exc}")
    # testimony: testified deeds on this case that he HOLDS (a heard line, never a secret one)
    _wc_t = deeds.has_word_cols(conn)
    rows = deeds._rows(
        conn, "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed) "
              "WHERE d.kind = 'testified' AND d.ref_id = $k "
              "RETURN d.id, d.minute, d.facts, coalesce(r.via, '')"
              + (", coalesce(r.source, '')" if _wc_t else ", ''") + " ORDER BY d.minute, d.id",
        {"p": pid, "k": case_id})
    told_by_ = {r[0]: r[4] for r in rows if r[3] == "told" and r[4]}     # an officer's report: hearsay
    actors = {}
    if rows:
        for did, c in deeds._rows(
                conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) WHERE d.id IN $ids "
                      "AND r.role = 'actor' RETURN d.id, c.id ORDER BY d.id, c.id",
                {"ids": [r[0] for r in rows]}):
            actors.setdefault(did, c)
        namer.prefetch(list(actors.values()))
    parsed = [(did, minute, [f for f in (facts or "").split(",") if f]) for did, minute, facts, _v, _s in rows]
    cids_ = {v for _d, _m, fs in parsed for f in fs for k, _s, v in (f.partition(":"),)
             if k in ("who", "doer", "source") and v}
    spots_ = {v for _d, _m, fs in parsed for f in fs for k, _s, v in (f.partition(":"),) if k == "at" and v}
    namer.prefetch(sorted(cids_ | set(told_by_.values())))
    place_names = ({lid: nm_ for lid, nm_ in deeds._rows(
        conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.name", {"ids": sorted(spots_)})}
        if spots_ else {})
    proof_fh, proof_hs, proof_rec = 0, 0, 0
    _cdid = case.get("deed_id") or ""
    if _cdid:
        try:
            _erow = deeds._one(
                conn, "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                      "RETURN coalesce(r.via, ''), coalesce(r.belief, '')",
                {"p": pid, "d": _cdid})
            # what he holds of the deed is proof only if it names a doer (review 11-26).
            # crime-flow C1: his disbelief is his own note - it gates nothing he may count
            if _erow and _erow[0] and _erow[0] not in _NO_DOER_VIAS:
                if _erow[0] in _FIRST_HAND_VIAS:
                    proof_fh += 1
                else:
                    proof_hs += 1
        except Exception as exc:
            print(f"[cases_api] case file deed proof skipped: {exc}")
    heard = []
    for did, minute, fs in parsed:
        topic, kind, named = testimony.refs_named_from_facts(
            conn, pid, fs, namer=namer, places=place_names)
        if kind == "saw":
            proof_fh += 1
        elif kind and kind not in _NON_PROOF_CLAIMS:
            proof_hs += 1
        by = actors.get(did, "")
        heard += [v for f in fs for k, _s, v in (f.partition(":"),) if k in ("who", "doer")]
        if kind in ("confess", "at") and by:
            heard.append(by)        # the speaker of a confess / an at is placed in the matter
        said.add(kind)
        topics_done.add(topic)
        if kind == "cover":
            said.add(_COVER_LIFTS.get(topic, ""))   # a cover lifts the lack as an honest answer does
        items.append({"kind": "testimony", "key": case_board.item_key_t(did), "by": by,
                      "by_known": bool(by and namer.knows(by)), "by_name": (namer(by) if by else "") or "someone",
                      "day": int(minute or 0) // 1440, "claim": {"kind": kind, "refs_named": named},
                      "coerced": "coerced:1" in fs,
                      "told_by": told_by_.get(did, ""),      # the officer who brought it (hearsay), else ""
                      "told_by_name": (namer(told_by_[did]) if told_by_.get(did) else ""),
                      # P5.7: what the officer who REPORTED it made of the witness (his own edge; the
                      # lean of trust and nature, never the truth). Only on a line he brought himself.
                      "officer_belief": _officer_belief(conn, told_by_.get(did, ""), did)})   # C6c-1: "owned to it under torture" (true or false alike)
    # findings: detail.found, from inquiries whose mission is DONE (the report was carried)
    state = om._fe()._load_state(conn)
    ms = [m for m in om._missions(state) if m.get("kind") in ("inquire", "search", "watch", "read_letters")
          and m.get("case_id") == case_id and m.get("owner_pid") == pid]
    running = [m for m in ms if m.get("state") in om.ACTIVE]
    # PER MISSION (C6b): a finding shows once ITS mission's report reached him - officer + sort of work, and
    # never one dated on/after the start of a later mission of the same sort that has not been delivered
    _sort = {"search": "search", "watch": "watch", "read_letters": "letters"}
    _dlv, _pend = [], []
    for m in ms:
        key = (m.get("officer_cid"), _sort.get(m.get("kind"), "inquire"), int(m.get("started_day") or 0))
        if m.get("state") == "done" and _report_received(conn, m):
            _dlv.append(key)
        elif m.get("state") in om.ACTIVE or m.get("state") == "done":
            _pend.append(key)

    def delivered(f):
        o, sorts, d = f.get("by") or "", _FINDING_SORTS.get(f.get("k"), ("inquire",)), int(f.get("d") or 0)
        return any(x[0] == o and x[1] in sorts and x[2] <= d for x in _dlv) \
            and not any(x[0] == o and x[1] in sorts and x[2] <= d for x in _pend)
    found = [f for f in det.get("found") or [] if isinstance(f, dict) and f.get("k")]
    namer.prefetch([c for f in found for c in (f.get("c") or [])] + [f.get("by") or "" for f in found]
                   + [f.get("r") or "" for f in found if f.get("k") in ("witness", "witness_unknown", "silent", "unmask")]
                   + [f.get("t") or "" for f in found if f.get("k") == "watch"])
    fkinds, shown = set(), []
    for f in found:
        if f["k"] == "unmask" or (not delivered(f) and f.get("by") != pid):
            continue    # (his OWN search's find, by the lord, shows at once - C6b) unmask is an internal scoring clue, never voiced; a report not yet DELIVERED is not his
        fkinds.add(f["k"])
        shown.append(f)
        if f["k"] in _RECORD_FINDINGS and not (
                f["k"] == "letters" and str(f.get("r") or "").strip() == "0"):
            proof_rec += 1
        items.append({"kind": "finding", "key": case_board.item_key_f(f), "by": f.get("by") or "",
                      "by_known": bool(f.get("by") and namer.knows(f.get("by"))), "by_name": "You" if f.get("by") == pid else (namer(f.get("by") or "") or "an officer"),
                      "day": int(f.get("d") or 0),
                      "claim": {"kind": f["k"], "refs_named": _finding_named(f, namer, conn)}})
    items.sort(key=lambda i: i["day"])
    # what he lacks, per the crime's KIND (FR11a N1: never the hidden trail - a tale lacks what a true deed does)
    money = testimony.is_money_case(conn, case)
    lacking = []

    def lack(key):
        lacking.append({"key": key, "words": _LACK_WORDS[key]})
    if money and "keys" not in fkinds and "keys" not in said:
        lack("means")
    if "present" not in fkinds and not said & {"at", "elsewhere", "with"}:
        lack("opportunity")
    if money and "record" not in fkinds and "record" not in said:
        lack("record")
    if not (said & {"saw", "saw_unknown"}) and not (fkinds & {"witness", "witness_unknown", "unmask"}):
        lack("witness")
    # leads: inquiries afoot, questions not yet put
    today = om._today(conn)
    # a search / watch / letters lead says whose (his own order on that soul): the client names it and holds
    # the same order on that soul shut while it runs (a search keeps target_cid, a watch / letters `watched`)
    _tgt = [(m.get("target_cid") or m.get("watched") or "") if m.get("kind") in ("search", "watch", "read_letters")
            else "" for m in running]
    namer.prefetch([t for t in _tgt if t])
    leads = [{"kind": "inquiry" if m.get("kind") == "inquire" else m.get("kind"), "officer_name": namer(m.get("officer_cid") or "") or "an officer",
              "due_words": _due_words(m.get("due_day"), today),
              "target_cid": t, "target_name": (namer(t) or "") if t else ""}
             for m, t in zip(running, _tgt)]
    leads += [{"kind": "ask", "topic": t["id"], "label": t["label"]}
              for t in testimony.topics_for(conn, case) if t["id"] not in topics_done]
    choices = []
    try:
        from db import matters
        ctx = {"today": today, "title_id": (matters.lord_title(conn, pid) or {}).get("id", "")}
        for card in matters._inquiry_cards(conn, pid, ctx, namer, set(), only_case=case_id):
            if card["id"] == f"case:{case_id}":
                choices = [{"id": c["id"], "label": c["label"],
                            "motion": {"kind": c.get("kind") or "", "args": c.get("args") or {}}}
                           for c in card.get("_decree_choices") or ()]
    except Exception as exc:
        print(f"[cases_api] case file choices skipped: {exc}")
    # CASES C5i: oaths are PUBLIC at a live court; at any time the lord knows the witnesses HE arranged
    _live = _called_at_court(case_id, pid)
    _sw = [x.get("cid") for x in det.get("sworn") or () if isinstance(x, dict) and x.get("cid")]
    _own = [x.get("cid") for x in det.get("sworn") or ()
            if isinstance(x, dict) and x.get("cid") and x.get("by") == pid]
    oath = {"sworn": list(_sw if _live else _own),
            "cracked": ([c for c in det.get("cracked") or () if c] if _live else [])}
    _susp = _suspects(conn, pid, case, shown, namer, charged, heard)
    ridings, orders_failed = [], []     # his orders about THIS case on the road / that did not land (a per-soul one carries the soul's `cid`)
    try:
        from db import matter_post
        _ob = matter_post.order_book(conn, pid, namer, int(matter_post._mt()._clock(conn)[0]))
        ridings, orders_failed = list(_ob["case_r"].get(case_id, [])), list(_ob["case_f"].get(case_id, []))
        for _s in _susp:        # an order given from the PERSON's file (no case id) is keyed by its soul: it shows here too
            for _src, _dst in (("soul_r", ridings), ("soul_f", orders_failed)):
                for _o in _ob[_src].get(str(_s.get("cid") or ""), []):
                    if not any(x.get("kind") == _o.get("kind") and x.get("cid") == _s["cid"] for x in _dst):
                        _dst.append({**_o, "cid": _s["cid"]})
    except Exception as exc:
        print(f"[cases_api] case file orders skipped: {exc}")
    try:
        judge = judge_box(conn, pid, case, namer)
    except Exception as exc:
        print(f"[cases_api] case file judge skipped: {exc}")
        judge = None
    # crime-flow D3/D8: the page's People, its audit, and whether it is his to withdraw / close
    st_ = case["state"]
    mine_inq = st_ == "inquiry" and (ter == pid or (det.get("inquiry") or {}).get("by") == pid)
    can_wd = mine_inq or (st_ in ("accused", "bound_over") and ter == pid and not det.get("doom_applied")
                          and not det.get("doom") and not je._sitting_holds(conn, case_id))
    try:
        people = _people(conn, pid, case, charged, _susp, items, running, namer)
    except Exception as exc:
        print(f"[cases_api] case file people skipped: {exc}")
        people = []
    try:
        audit = _audit_box(conn, pid, case, _susp, namer)
    except Exception as exc:
        print(f"[cases_api] case file audit skipped: {exc}")
        audit = None
    if st_ in ("settled", "moot"):    # FR6a: read-only - its doom shown, nothing left to do on it (K7: moot too)
        _dm = det.get("doom") or {}
        head["doom"] = str(_dm.get("kind") or "")
        try:        # its doom said plainly (the read-out's own fixed words), shown as where it stands
            from db import moot_session as _ms_st
            head["standing"] = (f"Settled: {_ms_st.doom_phrase(_dm)}"
                                if st_ == "settled" or (_dm.get("kind") or "") in _ms_st._DOOM_PHRASE
                                else "Closed: beyond the doom of men")
        except Exception as exc:
            print(f"[cases_api] settled doom words skipped: {exc}")
        choices, judge, audit, can_wd = [], None, None, False
        lacking, leads = [], []         # FR8a C3: nothing left to find on it either
        # FR13 E2: an inquiry closed "no fault" may be looked into again (open_case reopens it in place)
        head["reopenable"] = bool(je._no_fault_closed(case))
        head["deed_id"] = case.get("deed_id") or ""
    pardonable, pardon_lbl, _pkind = pardon_status(conn, pid, case)
    head["pardonable_staged"] = bool(pardonable)
    head["pardon_label"] = pardon_lbl
    return {"ok": True, "case": head, "deed": deed, "items": items, "lacking": lacking, "oath": oath,
            "leads": leads, "choices": choices, "board": case_board.board_of(conn, case_id),
            "suspects": _susp,
            "proof": {"first_hand": proof_fh, "hearsay": proof_hs, "records": proof_rec},
            "ridings": ridings, "orders_failed": orders_failed, "judge": judge,
            "people": people, "audit": audit, "can_withdraw": bool(can_wd), "lord_cid": pid or ""}


def _people(conn, pid, case, charged, susp, items, running, namer):
    """crime-flow D3: everyone in the case AS HE KNOWS THEM, once, with their parts -> [{cid, name,
    known, roles}]: its suspects (the accused once charged), the accuser and the wronged the file
    already names, the souls who told him of the deed (his own KNOWS_DEED sources: deeds_api.
    spoke_of_it), the speakers of testimony he heard and the officers who reported it, and his
    officers at work on it. Never the deed's true cast or knowers; never himself; past the suspects
    only souls he knows (the namer's test)."""
    import deeds_api
    roles = {}

    def add(c, r):
        if c and c != pid and r not in roles.setdefault(c, []):
            roles[c].append(r)
    acc, ter = case.get("accused_id") or "", case.get("accuser_id") or ""
    for s in susp:
        add(s.get("cid"), "accused" if charged and s.get("cid") == acc else "suspect")
    add(ter, "accuser")
    add(case.get("victim_id") or "", "wronged")
    for w in deeds_api.spoke_of_it(conn, pid, case.get("deed_id") or "", namer):
        add(w["cid"], "told")
    for it in items:
        if it.get("kind") == "testimony":
            add(it.get("by") or "", "testified")
            add(it.get("told_by") or "", "reported")
    for m in running:
        add(m.get("officer_cid") or "", "investigating")
    shown = {s.get("cid"): s for s in susp}
    namer.prefetch(list(roles))
    out = []
    for c, rs in roles.items():
        known = bool(shown[c].get("known")) if c in shown else bool(namer.knows(c))
        if c not in shown and not known:
            continue
        out.append({"cid": c, "name": (shown.get(c) or {}).get("name") or namer(c) or "someone",
                    "known": known, "roles": rs})
    return out[:16]


def audit_title(conn, pid, d):
    """FR11a N4: the title an audit on money crime `d` goes over - '' when none. Any embezzlement or theft
    in his lands, resolved from the deed's keep (council_session.fiscal_title: that keep's board), NEVER
    from ref_id: a tale carries none, a true deed does, and the button must not tell them apart."""
    from db import council_session as cs
    import justice_api
    if not d or d.get("kind") not in ("embezzlement", "theft"):
        return ""
    places, counties = justice_api._player_counties(pid, conn)
    if not ({d.get("fort_id"), d.get("county_id"), d.get("place_id")} - {None, ""}) & (set(places) | set(counties)):
        return ""
    fort = d.get("fort_id") or (d.get("place_id") if d.get("place_id") in places else "") or None
    if fort is None and d.get("county_id") and d["county_id"] in set(counties):
        # FR13 E8: a crime known only by its county goes over THAT county's Count title (its capital),
        # not the lord's own seat's
        try:
            from db import deeds as _dd_at
            row = _dd_at._one(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode {id: $l}) "
                                    "WHERE t.tier = 'Count' RETURN t.id ORDER BY t.id LIMIT 1",
                              {"l": d["county_id"]})
            if row and row[0]:
                return str(row[0])
        except Exception as exc:
            print(f"[cases_api] audit county title skipped: {exc}")
    return str((cs.fiscal_title(conn, fort, pid) or {}).get("id") or "")


def _audit_box(conn, pid, case, susp, namer):
    """crime-flow D3: "Order an audit" on a money crime - an embezzlement from one of his own
    treasuries (audit_title: by its kind and keep). No route ties an audit to a case: it goes over that
    title's whole rolls (finance_audit.start_audit), and the page says so. The auditor is the
    economy book's (finance_sweep._auditors: the chancellor first), never a soul in question.
    -> {title_id, auditor_cid, auditor_name, due_day (0 = none running)} or None."""
    from db import deeds, finance_sweep, officer_missions as om
    d = deeds.get(conn, case.get("deed_id") or "") if case.get("deed_id") else None
    tid = audit_title(conn, pid, d)     # FR11a N4: by the deed's kind and keep, never ref_id
    if not tid:
        return None
    running = (om._fe()._load_state(conn).get("audit") or {}).get(tid) or {}
    bar = {s.get("cid") for s in susp}
    aud = next((a for a in finance_sweep._auditors(conn, pid) if a["cid"] not in bar), None)
    # FR8a C6: ORDERS TRAVEL said before the click (reach), and an audit order already on the road
    # (order:audit:<title_id>, any auditor) shuts the act and says so (riding: to whom)
    reach, riding = "", ""
    try:
        from db import matter_post as mp
        if aud:
            reach = _reach_fn(conn, pid)(aud["cid"])
        rec = mp._riding_rec(mp.all_riding_orders(conn), mp.order_key("audit", {"title_id": tid}))
        if rec is not None:
            riding = namer(str(rec.get("to") or "")) or "your officer"
    except Exception as exc:
        print(f"[cases_api] audit order reach skipped: {exc}")
    return {"title_id": tid, "auditor_cid": aud["cid"] if aud else "",
            "auditor_name": (namer(aud["cid"]) or aud["name"]) if aud else "",
            "due_day": int(running.get("due_day") or 0), "reach": reach, "riding": riding}


def _would_judge(conn, pid, case):
    """(fort, who dooms this hall case at his moot as things stand): his justice, else - the lord
    judging - his chancellor in the chair (the one who reads the lesser matters and dooms what he left)."""
    from db import moot_session as ms
    fort = ms.seat_fort_of_county(conn, case.get("county_id") or "")
    if not fort:
        return "", ""
    would = ms.judge_of(conn, fort) or ""
    if would == pid:
        would = (ms.chair_of(conn, fort) or {}).get("cid") or ""
    return fort, would


def _before_live_court(case_id):
    """Is this case on the docket of the court in session now (the lord's live moot or town court)?
    Not justice_engine._sitting_holds: that holds from the CALL, and on moot morning, between the call
    and the convene, the lord may still give a case away (the stand-in is then sent for: post_judge)."""
    try:
        import parley_session as ps
        if not case_id or not ps.formal_is_court():
            return False
        return case_id in ((ps.court_state() or {}).get("case_ids") or ())
    except Exception as exc:
        print(f"[cases_api] the live court unread: {exc}")
        return False


def _send_for_stand_in(conn, case, cid):
    """A stand-in named AFTER the moot was called (moot morning): the call's cast had him not, so he is
    filed in it (keep_the_hall_clear must not turn him out) and sent for, as a by-face doer named in the
    hall is (moot_session.summon_identified). Only for a case the sitting HEARS: a read case is doomed
    in one beat, nobody need walk for it."""
    try:
        from db import drama_engine as de, moot_session as ms
        fort = ms.seat_fort_of_county(conn, case.get("county_id") or "")
        now_min = int(de.now_abs(conn))
        s = ms.gathering(conn, fort, now_min) if fort else None
        det = (s or {}).get("detail") or {}
        if det.get("called") and case.get("id") in (det.get("heard") or []):
            ms.summon_identified(conn, s["id"], cid, now_min)
    except Exception as exc:
        print(f"[cases_api] the stand-in was not sent for: {exc}")


def judge_box(conn, pid, case, namer):
    """WP-JUSTICE (11-29), NO MAN JUDGES HIS OWN CAUSE: on a hall case of the lord's own moot whose doomer
    would be its accused, or one he has already given away -> {own_cause, given, offers, lord_sits}:
    `given` the officer judging it in his stead ({cid, name, seat}), `offers` the officers he may give it
    to (moot_session.stand_in_ok: never the accused, never a party). None otherwise, and under a regency
    (the rule stands down there)."""
    from db import justice_engine as je, moot_session as ms
    # crime-flow FR2 (PLAN §7 R5): an INQUIRY whose suspect, as the lord knows him, holds a seat of
    # his (the steward of the skim) carries the same choice from the day it is opened
    inq = case.get("state") == "inquiry"
    if not pid or (not inq and (case.get("state") != "accused" or (case.get("court") or "") != "hall")):
        return None
    if not je._county_lord_is_player(conn, case.get("county_id")):
        return None
    try:
        from db import regency
        if regency.under_regency(conn, pid):
            return None
    except Exception:
        pass
    if _before_live_court(case.get("id") or ""):
        return None         # it is being heard now: who judges it is settled for this sitting
    fort, would = _would_judge(conn, pid, case)
    det = case.get("detail_obj") or {}
    sub = det.get("judge_for_case") or ""
    seats = dict(ms.stand_in_seats(conn, pid))
    given = sub if sub and ms.stand_in_ok(conn, case, sub, pid) else ""
    own = bool(would) and would == je.accused_shown(case)     # FR13 N6
    sus = set()
    if inq:
        from db import matters
        from db.opening_hook import _seated_council_ids
        sus = set(matters._shown_doers(conn, pid, case.get("deed_id") or "")) - {pid}
        own = bool(sus & (set(_seated_council_ids(conn, pid)) | set(seats)))
    if not own and not given:
        return None
    offers = [c for c in seats if c != given and c not in sus and ms.stand_in_ok(conn, case, c, pid)]
    namer.prefetch(offers + ([given] if given else []))
    row = lambda c: {"cid": c, "name": namer(c) or "someone", "seat": seats.get(c, "")}  # noqa: E731
    return {"own_cause": own, "given": row(given) if given else None, "offers": [row(c) for c in offers],
            "lord_sits": bool(fort and ms.lord_judges(conn, fort))}


@router.post("/api/cases/{case_id}/judge")
def post_judge(case_id: str, body: dict):
    """WP-JUSTICE: {cid} -> the lord GIVES THIS ONE CASE to that officer to judge in his stead (his justice
    keeps his office); cid '' takes it back. Giving it again names the new one. -> {ok, judge}."""
    import justice_api
    from db import deeds, justice_engine as je, moot_session as ms
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid = justice_api._player_id()
    cid = str((body if isinstance(body, dict) else {}).get("cid") or "").strip()
    if case_file(conn, pid, case_id) is None:
        raise HTTPException(status_code=404, detail="not a case you know")
    case = je.case_of(conn, case_id)
    if (case or {}).get("state") in ("settled", "moot"):     # FR6a (K7: moot too): a settled case opens read-only; it is not given
        raise HTTPException(status_code=409, detail="That matter is settled.")
    namer = deeds.viewer_namer(conn, pid)
    if _before_live_court(case_id):
        raise HTTPException(status_code=409, detail="The matter is already before the court.")
    jb = judge_box(conn, pid, case, namer)
    if jb is None:
        raise HTTPException(status_code=409, detail="That case is not yours to give.")
    det = dict(case.get("detail_obj") or {})
    if cid:
        # FR8a C1: only someone the page offers (judge_box: never a suspect he names on an open inquiry)
        _ok_c = {o["cid"] for o in jb.get("offers") or []} | {(jb.get("given") or {}).get("cid") or ""}
        if cid not in _ok_c or not ms.stand_in_ok(conn, case, cid, pid):
            raise HTTPException(status_code=409, detail="They may not judge this case.")
        det["judge_for_case"] = cid
        # it no longer waits on him: the sitting's rise must not pass it over (moot_session.rise);
        # kept in `given_held` so Take it back holds it for him again
        if det.pop("hear_next", None):
            det["given_held"] = 1
    else:
        det.pop("judge_for_case", None)
        # TAKEN BACK: a case that was held for him (its own accused would doom it) waits on him again -
        # its Before You card stays (matters: own_cause_told + hear_next) and it is heard first
        if det.pop("given_held", None) or det.get("own_cause_told"):
            det["hear_next"] = True
    je.save_case_detail(conn, case_id, det)
    if cid:
        _send_for_stand_in(conn, case, cid)
    try:
        from db import matters
        matters.bump_epoch()
    except Exception as exc:
        print(f"[cases_api] epoch bump skipped: {exc}")
    return {"ok": True, "judge": judge_box(conn, pid, je.case_of(conn, case_id), namer)}


def _suspects(conn, pid, case, found, namer, charged, heard=()):
    """The souls the lord may mark on his board -> [{cid, name, known}], from what he has LEARNED: the
    accused (once charged), the doer the lord's own telling of the deed names (tale or true alike), the souls
    named in testimony he heard (`heard`: the doer of a saw, the speaker of a confess or an at, the who of
    a with / keys) and in delivered present / keys / suspect / witness findings. Never the victim or
    himself. `known` = he knows the soul by name / face (the namer's knows)."""
    from db import deeds
    ids = [case.get("accused_id") or ""] if charged else []
    try:
        # crime-flow A1.4: the doer the lord's own telling names (matters._shown_doers: the Deeds
        # book's rule), tale and true deed alike; none when his telling hides the doer. A branch on
        # d.rumour here was an oracle (suspects for a tale, none for a real crime).
        from db import matters
        ids += matters._shown_doers(conn, pid, case.get("deed_id") or "")
    except Exception as exc:
        print(f"[cases_api] suspects cast skipped: {exc}")
    ids += [c for c in heard if c]
    for f in found:
        fk = f.get("k")
        if fk == "watch":
            wt = f.get("t") or f.get("who") or f.get("target") or ""
            if wt:
                ids.append(wt)
            ids += list(f.get("c") or [])
        elif fk in ("suspect", "witness", "present", "keys", "item", "witchcraft", "hidden_tally", "box", "laundry", "quarrel", "poison_lead"):   # FR11a N12: never unmask
            ids += list(f.get("c") or [])
    victims = {case.get("victim_id") or ""}
    try:
        victims.add((deeds.get(conn, case.get("deed_id") or "") or {}).get("victim_id") or "")
    except Exception:
        pass
    ids = [c for c in dict.fromkeys(ids) if c and c != pid and c not in victims][:8]
    namer.prefetch(ids)
    return [{"cid": c, "name": namer(c) or "someone", "known": bool(namer.knows(c))} for c in ids]


@router.post("/api/cases/{case_id}/board")
def post_board(case_id: str, body: dict):
    """The lord's own board ops (cases C5d): tag / link / unlink / mark -> {ok, board}."""
    import justice_api
    from db import case_board
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    out = case_file(conn, justice_api._player_id(), case_id)
    if out is None:
        raise HTTPException(status_code=404, detail="not a case you know")
    if (out.get("case") or {}).get("state") in ("settled", "moot"):     # FR8a C3 (K7: moot too): a settled file is read-only
        raise HTTPException(status_code=409, detail="That matter is settled.")
    try:
        board = case_board.apply_op(conn, case_id, body, {i["key"] for i in out["items"]},
                                    {s["cid"] for s in out["suspects"]})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "board": board}


@router.get("/api/cases/{case_id}/file")
def get_case_file(case_id: str):
    import justice_api
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    out = case_file(conn, justice_api._player_id(), case_id)
    if out is None:
        raise HTTPException(status_code=404, detail="not a case you know")
    return out


# ---------------------------------------------------------------- the lord's own claims (cases C5g-2a)

def _rows(conn, q, p=None):
    from db import justice_engine as je
    return je._rows(conn, q, p or {})


def _now(conn):
    from db import deeds
    return deeds._now(conn)


def claims_of(conn, pid):
    """-> [{deed_id, label, told: [{cid, name}], case_id?}]: the tales the lord made (rumour deeds he
    holds by 'did'), with the souls he has told (their source is he) and the matter opened on it."""
    import justice_api
    from db import council_session as cs, deeds
    with cs.read_memo():
        deed_rows = [deeds._as_deed(r) for r in _rows(
            conn, f"MATCH (c:Character {{id: $p}})-[r:KNOWS_DEED]->(d:Deed) WHERE r.via = 'did' "
                  f"AND d.rumour = true RETURN {deeds._DEED_COLS} ORDER BY d.id", {"p": pid})]
        if not deed_rows:
            return []
        dids = [d["id"] for d in deed_rows]
        namer, wc, now = deeds.viewer_namer(conn, pid), deeds.has_word_cols(conn), _now(conn)
        try:
            places, counties = justice_api._player_counties(pid, conn)
            spots = set(places) | set(counties)
        except Exception as exc:
            print(f"[cases_api] claims: counties skipped: {exc}")
            spots = set()
        try:
            from db import matter_post
            rides = matter_post.all_riding_orders(conn)
        except Exception as exc:
            print(f"[cases_api] claims: riding orders skipped: {exc}")
            matter_post, rides = None, {}
        told_by_did, cases_by_did, case_cache = {}, {}, {}
        if wc:
            for did, cid in _rows(
                    conn, "MATCH (k:Character)-[r:KNOWS_DEED]->(d:Deed) WHERE d.id IN $ids "
                          "AND r.source = $p RETURN d.id, k.id ORDER BY d.id, k.id", {"ids": dids, "p": pid}):
                told_by_did.setdefault(did, []).append(cid)
        for r in _rows(
                conn, f"MATCH (k:CaseNode) WHERE k.deed_id IN $ids RETURN {_CASE_COLS} "
                      "ORDER BY k.deed_id, k.id", {"ids": dids}):
            cobj = _as_case(r)
            cases_by_did.setdefault(cobj["deed_id"], []).append(cobj["id"])
            case_cache[cobj["id"]] = cobj
        p_ids = [c for ts in told_by_did.values() for c in ts[:12]] + [
            c["victim_id"] for c in case_cache.values() if c.get("victim_id") and c["victim_id"] != pid]
        if p_ids and hasattr(namer, "prefetch"):
            namer.prefetch(p_ids)
        held_deeds, out = set(dids), []
        for deed in deed_rows:
            did = deed["id"]
            told = told_by_did.get(did, [])
            row = {"deed_id": did, "label": justice_api.deed_sentence(conn, deed, pid, now) or "",
                   "told": [{"cid": c, "name": namer(c) or "someone",
                             "known": bool(namer.knows(c))} for c in told[:12]]}
            for kid in cases_by_did.get(did, ()):
                tid = _standing_case(conn, kid, cache=case_cache)
                cobj = case_cache.get(tid) if tid else None
                hd = held_deeds if (cobj and cobj.get("deed_id") in held_deeds) else None
                if tid and _known_row(conn, pid, tid, spots, namer, case=cobj, held_deeds=hd):
                    row["case_id"] = tid
                    break
            if matter_post is not None:
                try:
                    row["riding"] = matter_post.bring_riding(conn, pid, did, rides, namer)
                except Exception as exc:
                    print(f"[cases_api] claims: riding of {did} skipped: {exc}")
            out.append(row)
        return out


def _standing_case(conn, case_id, cache=None):
    """The standing (KNOWN_STATES) case this one is, following detail.merged_into; else ''."""
    from db import justice_engine as je
    seen = set()
    cid_ = case_id
    while cid_ and cid_ not in seen and len(seen) < 6:
        seen.add(cid_)
        case = cache.get(cid_) if cache is not None else None
        if case is None:
            case = je.case_of(conn, cid_)
            if cache is not None and case is not None:
                cache[cid_] = case
        if not case:
            return ""
        nxt = (case.get("detail_obj") or {}).get("merged_into")
        if nxt:
            cid_ = nxt
            continue
        return cid_ if case["state"] in KNOWN_STATES else ""
    return ""


def _knows_soul(conn, pid, cid):
    return bool(_rows(conn, "MATCH (:Character {id: $p})-[:KNOWS_NAME]->(:Character {id: $w}) RETURN 1",
                      {"p": pid, "w": cid})
                or _rows(conn, "MATCH (:Character {id: $p})-[:HAS_MET]-(:Character {id: $w}) RETURN 1",
                         {"p": pid, "w": cid}))


@router.get("/api/claims")
def get_claims():
    import justice_api
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    return {"ok": True, "claims": claims_of(conn, justice_api._player_id())}


@router.post("/api/claims")
def post_claim(body: dict):
    """A new matter, made but not told (the plant chip's own validation): {who, kind, partner?}."""
    import sys
    import justice_api
    from db import deed_catalog, rumours
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid = justice_api._player_id()
    who = str((body or {}).get("who") or "").strip()
    part = str((body or {}).get("partner") or "").strip()
    kind = str((body or {}).get("kind") or "").strip()
    if not who or who == pid or not _knows_soul(conn, pid, who):
        raise HTTPException(status_code=400, detail="you know no one by that name")
    if part and part != pid and not _knows_soul(conn, pid, part):
        raise HTTPException(status_code=400, detail="you know no one by that name")
    if not kind or kind not in deed_catalog.CATALOG:
        raise HTTPException(status_code=400, detail="there is no such tale to tell")
    alleged = [(who, "actor")]
    if part and part != who:
        alleged.append((part, rumours.second_role_of(kind)))
    m = sys.modules.get("main")
    place = str((getattr(m, "character_locations", None) or {}).get(pid) or "")
    rid = rumours.plant(conn, pid, kind, alleged, minute=_now(conn), place_id=place)
    if not rid:
        raise HTTPException(status_code=400, detail="that tale cannot be made")
    row = next((c for c in claims_of(conn, pid) if c["deed_id"] == rid), None)
    return {"ok": True, "deed_id": rid, "label": (row or {}).get("label") or ""}


def _council_refusal(conn, deed_id):
    """'' or why the council cannot look into this tale (asked before a letter is offered, and on arrival)."""
    from db import deeds, justice_model as jm
    _d = deeds.get(conn, deed_id) or {}
    _crime = deeds.effective_crime_key(_d)
    if not _crime or jm.spec_or_none(_crime) is None:    # as charge_from_inquiry's spec check
        return "That tale names no crime the law can look into."
    return ""


def bring_to_council(conn, pid, deed_id, now=None):
    """His claim opened as an inquiry on his council's docket (post_bring at home; the 'council' order on arrival).
    -> {ok, case_id} | {ok: False, reason}."""
    from db import matters, justice_engine as je
    why = _council_refusal(conn, deed_id)
    if why: return {"ok": False, "reason": why}
    res = je.open_inquiry(conn, deed_id, "", opened_by=pid, minute=_now(conn) if now is None else now)
    if not res.get("ok"):
        return {"ok": False, "reason": res.get("reason") or "it cannot be looked into"}
    matters.bump_epoch()      # the inquiry is on the council docket at once (as accuse does)
    return {"ok": True, "case_id": res["case_id"]}


@router.post("/api/claims/{deed_id}/bring")
def post_bring(deed_id: str, body: dict):
    """Bring his own claim before his council (an inquiry) or the court (accuse the one it names)."""
    import justice_api
    from db import go_between, justice_engine as je
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid = justice_api._player_id()
    forum = str((body or {}).get("forum") or "").strip().lower()
    if not any(c["deed_id"] == deed_id for c in claims_of(conn, pid)):
        raise HTTPException(status_code=404, detail="not a claim of yours")
    from db import matter_post
    blk = matter_post.order_block(conn, pid)       # a regent holds his seal, or he is in the cells: nothing goes out
    if blk: raise HTTPException(status_code=409, detail=blk)
    now = _now(conn)
    if forum in ("council", "court"):
        # a bringing of this claim (to either forum) already rides: it is not brought twice (Carbon rev1)
        ride = matter_post.bring_riding(conn, pid, deed_id)
        if ride: raise HTTPException(status_code=409, detail=f"Your word on that is already on its way to {ride['to_name']}.")
    if forum == "council":
        why = _council_refusal(conn, deed_id)
        if why: raise HTTPException(status_code=400, detail=why)
        # away: on the road, or standing somewhere known that is not his own hall (a lord whose room is not
        # known at all - between scenes - is not sent to the post, as _has_post reads him)
        if pid in matter_post._riders(conn) or (matter_post._room_of(conn, pid)
                                                 and not matter_post._at_home(conn, pid)):
            # ORDERS TRAVEL: from abroad his council hears it when his officer's letter reaches it
            g = matter_post.order_gate(conn, pid, "council", {"deed_id": deed_id})
            if g is not None: return g
        res = bring_to_council(conn, pid, deed_id, now)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("reason") or "it cannot be looked into")
        matter_post.clear_order_failure(conn, matter_post.order_key("council", {"deed_id": deed_id}))
        return {"ok": True, "case_id": res["case_id"], "line": "You lay the matter before your council."}
    if forum == "court":
        doer = go_between._alleged(conn, deed_id, pid=pid)   # FR11: the doer HIS book shows (never the rumour flag)
        # ORDERS TRAVEL: laying it before the court is an order, carried as the deeds book's accusal is
        g = matter_post.order_gate(conn, pid, "accuse", {"deed_id": deed_id, "doer_id": doer}) if doer else None
        if g is not None: return g
        res = justice_api.accuse(conn, pid, doer, deed_id, now)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("reason") or "it cannot be laid before a court")
        matter_post.clear_order_failure(conn, matter_post.order_key("accuse", {"deed_id": deed_id, "doer_id": doer}))
        return {"ok": True, "case_id": res["case_id"],
                "line": f"You lay the matter before {(res.get('court_phrase') or 'the court').replace('his ', 'your ', 1)}."}
    raise HTTPException(status_code=400, detail="forum must be council or court")


# ---------------------------------------------------------------- watch + letters (cases C6b)

def _soul_order(body, starter):
    import justice_api
    from db import matter_post, officer_missions as om
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid = justice_api._player_id()
    w, cid_s = str((body or {}).get("cid") or "").strip(), str((body or {}).get("case_id") or "").strip()
    kind = "watch" if starter == "start_watch" else "read_letters"
    if not pid or not w: raise HTTPException(status_code=400, detail="no one is named")
    spy = om.seat_holder(conn, pid, "spymaster")
    if w == pid or (spy and w == spy): raise HTTPException(status_code=400, detail="that is not a soul your spymaster can watch")
    row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": w})
    if not row or row[0][0]: raise HTTPException(status_code=400, detail="that soul is not among the living")
    if cid_s and not matter_post._known_case(conn, pid, cid_s): raise HTTPException(status_code=400, detail="no such case")
    g = matter_post.order_gate(conn, pid, kind, {"cid": w, **({"case_id": cid_s} if cid_s else {})})
    if g is not None: return g
    res = getattr(om, starter)(conn, pid, w, case_id=cid_s)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("reason") or "cannot set that going")
    matter_post.clear_order_failure(conn, matter_post.order_key(kind, {"cid": w}))
    return {"ok": True, "mission_id": res["mission_id"], "due_day": res["due_day"],
            "case_id": res["case_id"], "officer_cid": res["officer_cid"], "line": res.get("line") or ""}


@router.post("/api/cases/watch")
def post_watch(body: dict):
    """The spymaster watches a soul three days; {cid, case_id?}. The report comes by word."""
    return _soul_order(body, "start_watch")


@router.post("/api/cases/read_letters")
def post_read_letters(body: dict):
    """The spymaster has a soul's letters copied to the lord for five days; {cid, case_id?}."""
    return _soul_order(body, "start_read_letters")


# ---------------------------------------------------------------- the summons (cases C6c)

@router.post("/api/cases/summon")
def post_summon(body: dict):
    """The lord summons a soul beyond his arrest reach to answer in a case he knows; {cid, case_id}.
    A sealed letter goes to him; he comes within five days or defies it (db/summons.py)."""
    import justice_api
    from db import summons
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid = justice_api._player_id()
    res = summons.summon(conn, pid, str((body or {}).get("cid") or ""), str((body or {}).get("case_id") or ""))
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("reason") or "he cannot be summoned")
    return {"ok": True, "summons_id": res["summons_id"], "letter_id": res["letter_id"],
            "due_day": res["due_day"], "line": "Your summons is sealed and sent."}


# ---------------------------------------------------------------- charging a suspect (WP-A)

_CHARGE_ALREADY_ACCUSED = "Withdraw the charge to accuse another."
_NON_EVIDENCE_FINDINGS = frozenset({"unmask", "no_trail", "silent"})


def _pre_doom(conn, case_id):
    """Capture an un-reopened acquittal's doom minute before reopen_inquiry drops detail.doom."""
    from db import justice_engine as je
    pre = je.case_of(conn, case_id) if case_id else None
    if pre and pre.get("state") == "settled":
        d0 = (pre.get("detail_obj") or {}).get("doom")
        if isinstance(d0, dict):
            return dict(d0, accused_id=pre.get("accused_id") or "", crime=pre.get("crime") or "")
    return None


def _acquittal_cutoff(conn, case, accused_cid, crime, pre_doom=None):
    """Latest acquittal cutoff minute for (accused_cid, crime) on this case, or None if never
    acquitted here. justice_engine.reopen_inquiry stores only `day` (dropping doom.minute); when
    only `day` is present, end of that day is used so pre-trial same-day evidence never passes."""
    from db import deeds, justice_engine as je
    if not case or not accused_cid or not crime:
        return None
    eff_crime = ("fornication" if crime == "against_nature"
                 and deeds.against_nature_exempt_soul(conn, accused_cid) else crime)
    det = case.get("detail_obj") or {}
    pre_min = None
    if isinstance(pre_doom, dict) and pre_doom.get("kind") in je.ACQUITTAL_KINDS:
        if (pre_doom.get("accused_id") == accused_cid and pre_doom.get("crime") == eff_crime
                and int(pre_doom.get("minute") or 0) > 0):
            pre_min = int(pre_doom["minute"])
    acqs = [a for a in (det.get("acquittals") or ())
            if isinstance(a, dict) and a.get("cid") == accused_cid and a.get("crime") == eff_crime]
    cut = None
    for idx, a in enumerate(acqs):
        if a.get("minute") is not None and int(a.get("minute") or 0) > 0:
            t = int(a["minute"])
        elif pre_min is not None and idx == len(acqs) - 1 and int(a.get("day") or 0) == pre_min // 1440:
            t = pre_min
        else:
            t = (int(a.get("day") or 0) + 1) * 1440 - 1
        cut = t if cut is None or t > cut else cut
    if cut is None and pre_min is not None:
        cut = pre_min
    return cut


def has_new_evidence(conn, pid, case, accused_cid, crime, pre_doom=None):
    """WP-A A4: True when the lord learned a testified deed on this case, or had a finding
    DELIVERED (the minute its report word reached him, drama_engine.event_seen; never finding `d`),
    at a minute strictly later than the acquittal's recorded minute."""
    from db import deeds, officer_missions as om
    if not case or not pid or not accused_cid or not crime:
        return False
    cut = _acquittal_cutoff(conn, case, accused_cid, crime, pre_doom=pre_doom)
    if cut is None:
        return False
    case_id = case.get("id") or ""
    if not case_id:
        return False
    try:
        t_rows = deeds._rows(
            conn, "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed) "
                  "WHERE d.kind = 'testified' AND d.ref_id = $k "
                  "RETURN coalesce(r.minute, 0) ORDER BY d.id",
            {"p": pid, "k": case_id})
        if any(int(r[0] or 0) > cut for r in t_rows):
            return True
    except Exception as exc:
        print(f"[cases_api] new_evidence testimony read skipped: {exc}")
    try:
        det = case.get("detail_obj") or {}
        found = [f for f in det.get("found") or () if isinstance(f, dict) and f.get("k")]
        state = om._fe()._load_state(conn)
        ms = [m for m in om._missions(state)
              if m.get("kind") in ("inquire", "search", "watch", "read_letters")
              and m.get("case_id") == case_id and m.get("owner_pid") == pid]
        _sort = {"search": "search", "watch": "watch", "read_letters": "letters"}
        pend = [(m.get("officer_cid"), _sort.get(m.get("kind"), "inquire"),
                 int(m.get("started_day") or 0))
                for m in ms if m.get("state") in om.ACTIVE
                or (m.get("state") == "done" and not _report_received(conn, m))]
        for m in ms:
            wid = m.get("word_id") or ""
            if m.get("state") != "done" or not wid or not _report_received(conn, m):
                continue
            mk = (m.get("officer_cid"), _sort.get(m.get("kind"), "inquire"),
                  int(m.get("started_day") or 0))
            has_f = any(
                f["k"] not in _NON_EVIDENCE_FINDINGS
                and not (f["k"] == "suspect" and not f.get("c"))
                and not (f["k"] == "letters" and str(f.get("r") or "").strip() == "0")
                and (f.get("by") or "") == mk[0]
                and mk[1] in _FINDING_SORTS.get(f["k"], ("inquire",))
                and mk[2] <= int(f.get("d") or 0)
                and not any(x[0] == mk[0] and x[1] in _FINDING_SORTS.get(f["k"], ("inquire",)) and x[2] <= int(f.get("d") or 0)
                            for x in pend)
                for f in found)
            if not has_f:
                continue
            # when the report's word reached him: the event's own bookkeeping, read through its
            # one helper (rumour_retire_probe: no module but drama_engine names that relationship)
            from db import drama_engine as _de_ne
            seen = _de_ne.event_seen(conn, pid, wid, detail=True)
            if seen and int(seen.get("learned_minute") or 0) > cut:
                return True
    except Exception as exc:
        print(f"[cases_api] new_evidence report read skipped: {exc}")
    return False


def lord_owns_case(case, pid):
    """True when `case` is the lord's own: he is its accuser, or he opened its inquiry. A case a
    covert inquiry by another soul holds is NOT his (it must answer exactly as a missing one)."""
    if not case or not pid:
        return False
    return case.get("accuser_id") == pid or ((case.get("detail_obj") or {}).get("inquiry") or {}).get("by") == pid


def charge_case(conn, pid, case_id, accused_cid, crime=""):
    """WP-A A1: charge a named soul from an open inquiry the lord knows.
    -> {'ok': True, 'case_id', 'state'} or {'ok': False, 'status': 400|404|409, 'reason'}."""
    import justice_api
    from db import deeds, justice_engine as je, justice_model as jm
    case_id = str(case_id or "").strip()
    accused_cid = str(accused_cid or "").strip()
    crime_arg = str(crime or "").strip()
    pre_doom = _pre_doom(conn, case_id)
    namer = deeds.viewer_namer(conn, pid)
    places_, counties_ = justice_api._player_counties(pid, conn)
    # KNOWLEDGE BEFORE ANY WRITE (orchestrator audit): the swarm's build reopened
    # a settled case before asking whether the lord knows it, so a request naming
    # a case he was never told of changed it. An acquitted inquiry is his to
    # charge again only when he knows it (justice_api.case_view: a settled case
    # he was told of); nothing is reopened until every refusal below has passed.
    case = je.case_of(conn, case_id) if case_id else None
    seen, _hidden = justice_api.case_view(
        conn, pid, case, set(places_) | set(counties_), namer) if case else (None, False)
    if not seen and lord_owns_case(case, pid):
        # An inquiry the lord opened (or a charge he laid) and then WITHDREW is 'lapsed', a state
        # case_view does not pass; it is still his to charge afresh (je.charge_from_inquiry).
        seen = case
    if not seen:
        return {"ok": False, "status": 404, "reason": "not a case you know"}
    settled = case.get("state") == "settled"
    if not settled and case.get("accused_id"):
        return {"ok": False, "status": 409, "reason": _CHARGE_ALREADY_ACCUSED}
    if not accused_cid:
        return {"ok": False, "status": 400, "reason": "No soul is named."}
    if accused_cid == pid:
        return {"ok": False, "status": 409, "reason": "No soul accuses himself."}
    if not namer.knows(accused_cid):
        return {"ok": False, "status": 409, "reason": "You know no one by that name."}
    if je._dead(conn, accused_cid):
        return {"ok": False, "status": 409, "reason": "He is beyond the doom of men."}
    use_crime = crime_arg or (case.get("crime") or "")
    if not use_crime or jm.spec_or_none(use_crime) is None:
        return {"ok": False, "status": 400, "reason": "That names no crime the law can try."}
    if settled:
        # an acquitted inquiry is reopened only now, every refusal passed
        if not je.reopen_inquiry(conn, case_id):
            return {"ok": False, "status": 409, "reason": "That matter is done."}
        case = je.case_of(conn, case_id) or case
        if case.get("accused_id"):
            return {"ok": False, "status": 409, "reason": _CHARGE_ALREADY_ACCUSED}
    new_ev = has_new_evidence(conn, pid, case, accused_cid, use_crime, pre_doom=pre_doom)
    res = je.charge_from_inquiry(conn, case_id, accused_cid, use_crime,
                                 accuser_cid=pid, new_evidence=new_ev)
    if not res.get("ok"):
        return {"ok": False, "status": 409, "reason": res.get("reason") or "That charge cannot be laid."}
    out_id = res.get("case_id") or case_id
    updated = je.case_of(conn, out_id) or {}
    try:
        from db import matters
        matters.bump_epoch()
    except Exception as exc:
        print(f"[cases_api] epoch bump skipped: {exc}")
    return {"ok": True, "case_id": out_id, "state": updated.get("state") or ""}


@router.post("/api/cases/{case_id}/charge")
def post_charge(case_id: str, body: dict):
    """WP-A A1: {accused_cid, crime?} -> charge a named soul on an open inquiry -> {ok, case_id, state}."""
    import justice_api
    from db import deeds, justice_engine as je, justice_model as jm, matter_post
    conn = _db()
    justice_api.configure(conn) if justice_api._conn is None else None
    pid, b = justice_api._player_id(), (body if isinstance(body, dict) else {})
    cid_s, acc, cr = str(case_id or "").strip(), str(b.get("accused_cid") or "").strip(), str(b.get("crime") or "").strip()
    namer = deeds.viewer_namer(conn, pid)
    seen = matter_post._known_case(conn, pid, cid_s, namer, own_inquiry=True)
    if not seen: raise HTTPException(status_code=404, detail="not a case you know")
    if seen.get("state") != "settled" and seen.get("accused_id"): raise HTTPException(status_code=409, detail=_CHARGE_ALREADY_ACCUSED)
    if not acc: raise HTTPException(status_code=400, detail="No soul is named.")
    if acc == pid: raise HTTPException(status_code=409, detail="No soul accuses himself.")
    if not namer.knows(acc): raise HTTPException(status_code=409, detail="You know no one by that name.")
    if je._dead(conn, acc): raise HTTPException(status_code=409, detail="He is beyond the doom of men.")
    use_crime = cr or (seen.get("crime") or "")
    if not use_crime or jm.spec_or_none(use_crime) is None: raise HTTPException(status_code=400, detail="That names no crime the law can try.")
    g = matter_post.order_gate(conn, pid, "charge", {"case_id": cid_s, "accused_cid": acc, **({"crime": cr} if cr else {})})
    if g is not None: return g
    res = charge_case(conn, pid, cid_s, acc, cr)
    if not res.get("ok"):
        raise HTTPException(status_code=int(res.get("status") or 409),
                            detail=res.get("reason") or "That charge cannot be laid.")
    matter_post.clear_order_failure(conn, matter_post.order_key("charge", {"case_id": cid_s}))
    out = {"ok": True, "case_id": res["case_id"], "state": res["state"]}
    if res["state"] == "bound_over":        # the shire: its quarter day named (fixed narration)
        day = _shire_day_words(conn, je.case_of(conn, res["case_id"]) or {})
        if day:
            out["line"] = f"Bound over to the shire court, which sits on {day}."
    elif res["state"] == "accused" and (je.case_of(conn, res["case_id"]) or {}).get("court") == "church":
        out["line"] = CHURCH_STANDING + "."
    return out


# A charge on a sin goes to the church court (justice_engine.court_for), whose consistory sits on
# Sundays (church_court): the case file and the charge line say so (12-02).
CHURCH_STANDING = "Referred to the church court, which sits on Sundays"


def _shire_day_words(conn, case):
    """'Lady Day, 25 March' for a case bound over to the shire, else ''."""
    if case.get("state") != "bound_over" or case.get("court") != "shire":
        return ""
    try:
        from db import shire_session as ss
        return ss.sitting_words(conn, None, case.get("county_id") or "",
                                stake=ss.player_stake(conn, case), case_id=case.get("id") or "")
    except Exception as exc:
        print(f"[cases_api] the shire's day was not read: {exc}")
        return ""


# ---------------------------------------------------------------- staged punishment pardon (Epic 2.5)

def pardon_label_for(prop_kind):
    from db import drama_actions as da
    return da._PARDON_LABELS.get(str(prop_kind or ""), da._PARDON_LABELS["hang"])


def _pardon_probe_case(conn, case, now_min=None):
    """Inspect a settled case for an active/scheduled pardonable punishment -> dict or None."""
    if not case or case.get("state") != "settled":
        return None
    from db import punishments as pun, public_justice as pj
    det, accused = case.get("detail_obj") or {}, case.get("accused_id") or ""
    doom = det.get("doom") or {}
    dkind = doom.get("kind") or ""
    if dkind not in ("condemned", "stocks", "flog") or not accused or not pun._alive(conn, accused):
        return None
    if pun.is_condemned(case):
        ex = det.get("execution") or {}
        ev = pun._exec_row(conn, ex.get("event_id") or pun.exec_event_id(case["id"]))
        if not ev or ev["state"] != "scheduled":
            return None
        ed = ev["detail"]
        return {"kind": "hang", "prop_kind": "hang", "county_id": ed.get("county_id") or case.get("county_id") or "",
                "judge_id": ed.get("judge_id") or ex.get("judge_id") or det.get("judged_by") or ""}
    if pun.is_pardonable_staged(conn, case, now_min=now_min):
        ev = pun._exec_row(conn, doom.get("staged") or pun.staged_event_id(case["id"]))
        ed = (ev or {}).get("detail") or {}
        return {"kind": dkind, "county_id": ed.get("county_id") or case.get("county_id") or "",
                "prop_kind": ed.get("prop_kind") or pj.prop_kind_for(dkind, case.get("crime") or ed.get("crime") or ""),
                "judge_id": ed.get("judge_id") or det.get("judged_by") or ""}
    return None


def pardon_status(conn, pid, case, now_min=None):
    """(pardonable_staged: bool, pardon_label: str, prop_kind: str) for `pid` on `case`."""
    if conn and pid and case:
        try:
            from db import punishments as pun
            info = _pardon_probe_case(conn, case, now_min=now_min)
            if info and pun.may_pardon(conn, pid, judge_id=info["judge_id"], county_id=info["county_id"], case=case):
                return True, pardon_label_for(info["prop_kind"]), info["prop_kind"]
        except Exception as exc:
            print(f"[cases_api] pardon status skipped: {exc}")
    return False, "", ""


def pardon_case(conn, pid, case_id, now_min=None):
    """Verify authority + pardonable staged/condemned state and apply lord's pardon cleanly."""
    from db import drama_engine as de, justice_engine as je, punishments as pun
    cid_s = str(case_id or "").strip()
    case = je.case_of(conn, cid_s) if cid_s else None
    if not case:
        return {"ok": False, "status": 404, "reason": "No such case."}
    at = int(now_min) if now_min else int(de.now_abs(conn))
    info = _pardon_probe_case(conn, case, now_min=at)
    if not info:
        return {"ok": False, "status": 400, "reason": "That punishment can no longer be pardoned."}
    if not pun.may_pardon(conn, pid, judge_id=info["judge_id"], county_id=info["county_id"], case=case):
        return {"ok": False, "status": 403, "reason": "You have no authority to pardon this sentence."}
    res = je.apply_doom(conn, cid_s, "pardon", by="lord", at_abs=at)
    if not res.get("ok"):
        return {"ok": False, "status": 400, "reason": res.get("reason") or "That punishment cannot be pardoned."}
    acc = case.get("accused_id") or ""
    if info["kind"] in ("hang", "stocks", "flog") and acc:
        try:
            from db import dungeon
            rec = ((dungeon.load_state(conn).get("p") or {}).get(acc) or {}) if dungeon.edge_of(conn, acc) else {}
            did = je._deed_id_of(conn, case)
            if rec and ((did and rec.get("deed_id") == did) or rec.get("case") == cid_s):
                dungeon.release(conn, acc, "pardoned", max(1, at // 1440))
        except Exception as exc:
            print(f"[cases_api] condemned dungeon release skipped: {exc}")
    try:
        from db import matters; matters.bump_epoch()
    except Exception:
        pass
    nm = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": acc}) if acc else []
    return {"ok": True, "case_id": cid_s, "doom": "pardon", "kind": info["prop_kind"],
            "line": f"You pardon {(nm[0][0] if nm and nm[0] else '') or 'the prisoner'}."}


@router.post("/api/cases/{case_id}/pardon")
def post_case_pardon(case_id: str):
    import justice_api
    conn = _db()
    if justice_api._conn is None:
        justice_api.configure(conn)
    res = pardon_case(conn, justice_api._player_id(), case_id)
    if not res.get("ok"):
        raise HTTPException(status_code=int(res.get("status") or 400),
                            detail=res.get("reason") or "That punishment cannot be pardoned.")
    return res
