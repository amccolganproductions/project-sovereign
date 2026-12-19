"""witch_law.py — Faith-split witchcraft law, lethal maleficia & zero-oracle inquiries (W1C).

Zero-oracle invariant: NEVER inspects Character.hidden_traits or ItemNode.blob['planted_by'].
All esteem moves route strictly through virtues.judge() (never writing ESTEEM_OF directly).
All rolls use deterministic zlib.crc32 keys; every LIMIT carries an ORDER BY.
"""
import json
import zlib

from db import church_court, deeds, justice_engine as je, rumours, search as _search, virtues

LETHAL_MALEFICIA_KINDS = frozenset({"slow_poison", "hex_poppet"})
UNEXPLAINED_DEATHS = frozenset({
    "poison", "illness", "childbirth", "stillbirth", "wasting", "fever", "plague", "witch_hex",
})
_SUSPECT_ROLES = frozenset({
    "herbalist", "wise woman", "midwife", "healer", "apothecary",
    "outsider", "wanderer", "stranger", "pedlar", "vagabond",
})
_HERB_WORDS = ("herb", "charm", "simple", "poppet", "nightshade", "grave moss")
_OPEN_STATES = ("inquiry", "accused", "bound_over", "tried")
WITCH_SURFACE_COOLDOWN_DAYS = 42   # ~6 weeks minimum gap per county (never spam)
WITCH_SURFACE_BASE_P = 0.025       # gentle daily chance when observable triggers align
WITCH_SURFACE_MAX_P = 0.08
_rows, _one = je._rows, je._one


def _h01(key: str) -> float:
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


def _alive(conn, cid: str) -> bool:
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid}) if cid else None
    return bool(row) and not bool(row[0])


def _fort_of_char(conn, cid: str) -> str:
    for rel in (("SLEEPS_AT", "LOCATED_IN") if cid else ()):
        try:
            row = _one(conn, f"MATCH (c:Character {{id: $c}})-[:{rel}]->(l:LocationNode) "
                             f"RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
            fid = deeds._fort_of_place(conn, row[0]) if (row and row[0]) else ""
            if fid:
                return fid
        except Exception:
            pass
    return ""


def _fort_in_county(conn, county_id: str) -> str:
    if not county_id:
        return ""
    for pat in ("(:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode)",
                "(:LocationNode {id: $c})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(f:LocationNode)"):
        row = _one(conn, f"MATCH {pat} WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                   {"c": county_id})
        if row and row[0]:
            return str(row[0])
    return ""


def county_witch_law(conn, county_id: str) -> str:
    """'strict' where the county's faith keeps a church court, else 'tolerant'."""
    _rid, strict = deeds.county_law(conn, county_id)
    return "strict" if strict else "tolerant"


def judge_witch_witness(conn, knower_cid: str, actor_cid: str, kind: str, facts=(),
                        deed_id: str = "", *, firsthand: bool = True, wronged: bool = False) -> dict:
    """Route a witness's esteem judgement strictly through virtues.judge()."""
    shows, betrays = virtues.deed_virtues_for(kind, facts)
    w = virtues.W_FIRSTHAND if firsthand else virtues.W_SECONDHAND
    if deeds.FAMILY_SEVERITY.get(deeds.KINDS.get(kind, ("", ""))[0], 0) >= virtues.SEVERITY_BOOST_AT:
        w *= virtues.SEVERITY_BOOST
    return virtues.judge(conn, knower_cid, actor_cid, shows, betrays, w,
                         why=f"{kind} deed", deed_id=deed_id, wronged=wronged)


def record_witch_deed(conn, kind: str, actor_cid: str, *, partner_cid: str = "",
                      victim_cid: str = "", witnesses=(), room_id: str = "",
                      county_id: str = "", facts=(), now_min: int = 0, lethal: bool = False):
    """Unified door for witchcraft deeds: records via deeds.record and routes esteem via virtues.judge()."""
    if not kind or not actor_cid:
        return None
    fl = [str(f) for f in (facts or ()) if f]
    if lethal and "lethal" not in fl:
        fl.append("lethal")
    fort_id = deeds._fort_of_place(conn, room_id) if room_id else _fort_of_char(conn, actor_cid)
    cid_c = (str(county_id or "") or (deeds.county_of_place(conn, room_id or fort_id) if (room_id or fort_id) else "")
             or deeds._home_county(conn, actor_cid) or "")
    wits = tuple(dict.fromkeys(str(w) for w in (witnesses or ())
                               if w and str(w) not in (str(actor_cid), str(partner_cid or ""))))
    did = deeds.record(
        conn, kind, actor_cid, partner_ids=(str(partner_cid),) if partner_cid else (),
        victim_id=str(victim_cid or ""), place_id=str(room_id or ""), fort_id=fort_id,
        county_id=cid_c, minute=int(now_min) if now_min else None, facts=fl, witnesses=wits,
    )
    if did and wits:
        for w in wits:
            judge_witch_witness(conn, w, actor_cid, kind, fl, did,
                                firsthand=True, wronged=(bool(victim_cid) and w == str(victim_cid)))
    return did


def _inspect_maleficia_items(conn, evidence_item_ids):
    """Return (valid_items, lethal_kinds) from physical ItemNodes — zero oracle on maker/planted_by."""
    ids = list(dict.fromkeys(str(x) for x in (evidence_item_ids or ()) if x))
    if not ids:
        return [], set()
    valid, lethal = [], set()
    for iid, name, bonus, raw in _rows(
            conn, "MATCH (i:ItemNode) WHERE i.id IN $ids "
                  "RETURN i.id, i.name, coalesce(i.bonus, ''), i.blob ORDER BY i.id", {"ids": ids}):
        wk = _search.witch_evidence_kind(name, _search._blob(raw), bonus)
        if wk:
            valid.append((iid, name or wk.replace("_", " ")))
            if wk in LETHAL_MALEFICIA_KINDS:
                lethal.add(wk)
    return valid, lethal


def file_lethal_maleficia(conn, accuser_cid: str, suspect_cid: str, victim_cid: str,
                          county_id: str, evidence_item_ids, now_min: int = 0) -> dict:
    """Open a secular `poison` charge (full secular penalties for commoners OR nobles) when
    physical evidence links suspect to fatal slow_poison or hex_poppet, PLUS a church_court
    `heresy` case in strict-faith counties (preserving C0 player & noble bare-heresy rules)."""
    if not suspect_cid or not victim_cid or not _alive(conn, suspect_cid):
        return {"ok": False, "reason": "invalid or dead suspect", "secular_case_id": None,
                "church_case_id": None, "deed_id": None}
    valid_items, lethal_kinds = _inspect_maleficia_items(conn, evidence_item_ids)
    if not lethal_kinds:
        return {"ok": False, "reason": "no lethal maleficia evidence", "secular_case_id": None,
                "church_case_id": None, "deed_id": None}
    cid_c = (str(county_id or "") or deeds._home_county(conn, victim_cid)
             or deeds._home_county(conn, suspect_cid) or "")
    fort_id = _fort_of_char(conn, suspect_cid) or _fort_of_char(conn, victim_cid) or _fort_in_county(conn, cid_c)
    minute = int(now_min or 0) or deeds._now(conn)
    d_ord, law, ev_ids = max(1, minute // 1440), county_witch_law(conn, cid_c), [i for i, _n in valid_items]
    tag = deeds.h(f"{suspect_cid}|{victim_cid}|{minute}")
    sec_did = deeds.record(
        conn, "poison", suspect_cid, victim_id=victim_cid, fort_id=fort_id, county_id=cid_c,
        minute=minute, facts=["maleficia", "lethal", *sorted(lethal_kinds)],
        crime_key="poison", forum="secular", deed_id=f"deed_maleficia_{tag}",
    )
    if sec_did and accuser_cid and accuser_cid != suspect_cid:
        deeds.learn(conn, accuser_cid, sec_did, "evidence", minute, feel="esteem", queue=False)
        deeds.set_pressed(conn, accuser_cid, sec_did)
    sec_court = je.court_for(conn, suspect_cid, "poison", deed_id=sec_did or "", county_id=cid_c)
    if sec_court == "church":
        sec_court = "shire" if je._is_noble(conn, suspect_cid) else "hall"
    sec_case_id = je.mint_case(
        conn, f"maleficia_sec_{tag}", "poison", suspect_cid, accuser_id=accuser_cid or "",
        victim_id=victim_cid, fort_id=fort_id, county_id=cid_c, minted_minute=minute,
        detail={"witchcraft": True, "maleficia": True, "lethal": True, "fort_id": fort_id,
                "evidence_items": ev_ids, "causes": sorted(lethal_kinds)},
        court=sec_court, state="bound_over" if sec_court == "shire" else "accused", deed_id=sec_did or "",
    )
    findings = [{"k": "witchcraft", "c": [suspect_cid], "r": i, "by": accuser_cid or "", "d": d_ord, "t": n}
                for i, n in valid_items]
    if sec_case_id:
        je.add_findings(conn, sec_case_id, findings)
        if sec_court == "shire":
            je.bind_over(conn, sec_case_id, suspect_cid, accuser_cid or "", minute, bound_by="")
    church_case_id, ch_did = None, None
    if law == "strict" and church_court.head_of(conn, cid_c):
        ch_did = deeds.record(
            conn, "witch_hex" if "hex_poppet" in lethal_kinds else "witch_craft",
            suspect_cid, victim_id=victim_cid, fort_id=fort_id, county_id=cid_c,
            minute=minute, facts=["witch", "dark", "maleficia"], crime_key="heresy",
            forum="church", deed_id=f"deed_maleficia_ch_{tag}",
        )
        if ch_did and accuser_cid and accuser_cid != suspect_cid:
            deeds.learn(conn, accuser_cid, ch_did, "evidence", minute, feel="esteem", queue=False)
            deeds.set_pressed(conn, accuser_cid, ch_did)
        church_case_id = je.mint_case(
            conn, f"maleficia_ch_{tag}", "heresy", suspect_cid, accuser_id=accuser_cid or "",
            victim_id=victim_cid, fort_id=fort_id, county_id=cid_c, minted_minute=minute,
            detail={"witchcraft": True, "maleficia": True, "lethal": True, "fort_id": fort_id,
                    "evidence_items": ev_ids, "secular_case_id": sec_case_id or ""},
            court="church", state="accused", deed_id=ch_did or "",
        )
        if church_case_id:
            je.add_findings(conn, church_case_id, findings)
    return {"ok": bool(sec_case_id), "law": law, "secular_case_id": sec_case_id, "secular_court": sec_court,
            "church_case_id": church_case_id, "deed_id": sec_did, "church_deed_id": ch_did}


def _has_open_poison_case(conn, suspect_cid: str, victim_cid: str) -> bool:
    try:
        return bool(_one(conn, "MATCH (k:CaseNode) WHERE k.crime = 'poison' AND k.accused_id = $s "
                               "AND k.victim_id = $v AND k.state IN $st RETURN k.id ORDER BY k.id LIMIT 1",
                         {"s": suspect_cid, "v": victim_cid, "st": list(_OPEN_STATES)}))
    except Exception:
        return False


def _witnessed_maleficia_links(conn, victim_cid: str):
    """Living (suspect_cid, witness_cid) pairs from non-rumour KNOWS_DEED on `victim_cid` (zero-oracle)."""
    out, seen = [], set()
    try:
        rows = _rows(conn,
                     "MATCH (w:Character)-[k:KNOWS_DEED]->(d:Deed)<-[rv:INVOLVED_IN {role: 'victim'}]-(v:Character {id: $v}) "
                     "MATCH (a:Character)-[ra:INVOLVED_IN {role: 'actor'}]->(d) "
                     "WHERE coalesce(d.rumour, false) = false "
                     "AND d.kind IN ['witch_hex', 'witch_craft', 'witch_patronage', 'poison'] "
                     "AND coalesce(k.via, '') IN ['saw', 'evidence'] "
                     "AND coalesce(a.is_dead, false) = false AND coalesce(w.is_dead, false) = false "
                     "AND a.id <> $v AND w.id <> a.id "
                     "RETURN a.id, w.id ORDER BY d.minute DESC, a.id, w.id",
                     {"v": str(victim_cid)})
    except Exception:
        rows = []
    for sus, wit in rows:
        pair = (str(sus), str(wit))
        if pair not in seen:
            seen.add(pair); out.append(pair)
    return out


def maybe_escalate_lethal_maleficia(conn, county_id: str, fort_id: str, victim_cid: str,
                                    death_cause: str, d_ord: int, now_min: int, *, rooms=()):
    """Zero-oracle lethal maleficia escalation on unexplained/poison death (tolerant OR strict counties).
    Uses ONLY physical slow_poison/hex_poppet items & recorded witness deeds — NEVER reads hidden_traits,
    planted_by, maker, or witch_state."""
    if not victim_cid or str(death_cause or "").strip().lower() not in UNEXPLAINED_DEATHS:
        return None
    room_lethal, seen_ev = [], set()
    for rid in dict.fromkeys(str(r) for r in (rooms or ()) if r):
        for e in _search.find_witch_evidence(conn, room_id=rid):
            if e.get("witch_kind") in LETHAL_MALEFICIA_KINDS and e["id"] not in seen_ev:
                seen_ev.add(e["id"]); room_lethal.append(e)
    residents = _county_residents(conn, county_id, fort_id) if (county_id or fort_id) else []
    holders = {}
    for m in residents:
        cid = m["id"]
        if cid == victim_cid:
            continue
        ev = [e for e in _search.find_witch_evidence(conn, person_cid=cid, include_chamber=True)
              if e.get("witch_kind") in LETHAL_MALEFICIA_KINDS]
        if ev:
            holders[cid] = ev
    wit_links = _witnessed_maleficia_links(conn, victim_cid)
    suspect, accuser, ev_ids = "", "", []
    for sus, wit in wit_links:
        ev = [e["id"] for e in room_lethal] + [e["id"] for e in (holders.get(sus) or ())]
        if not ev:
            ev = [e["id"] for e in _search.find_witch_evidence(conn, person_cid=sus, include_chamber=True)
                  if e.get("witch_kind") in LETHAL_MALEFICIA_KINDS]
        if ev and not _has_open_poison_case(conn, sus, victim_cid):
            suspect, accuser, ev_ids = sus, wit, list(dict.fromkeys(ev))
            break
    if not suspect and holders:
        ranked = sorted(holders.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        for sus, ev in ranked:
            if _has_open_poison_case(conn, sus, victim_cid):
                continue
            acc = [m for m in residents if m["id"] not in (sus, victim_cid) and (
                any(r in ("chaplain", "priest", "steward", "captain", "marshal", "bailiff") for r in m["roles"])
                or "Zealous" in m["vis"])] or [m for m in residents if m["id"] not in (sus, victim_cid)]
            acc.sort(key=lambda m: (0 if ("steward" in m["roles"] or "captain" in m["roles"]) else (1 if "chaplain" in m["roles"] else 2), m["id"]))
            suspect = sus
            accuser = acc[0]["id"] if acc else ""
            ev_ids = list(dict.fromkeys([e["id"] for e in ev] + [e["id"] for e in room_lethal]))
            break
    if not suspect or not ev_ids:
        return None
    return file_lethal_maleficia(conn, accuser, suspect, victim_cid, county_id, ev_ids, now_min)


def open_witch_inquiry(conn, accuser_cid: str, suspect_cid: str, victim_cid: str, county_id: str,
                       fort_id: str, cause: str, evidence_items, d_ord: int, now_min: int):
    """Open a witch/heresy inquiry with identical structure for real and false suspicions."""
    minute = int(now_min or 0) or deeds._now(conn)
    tag = deeds.h(f"witch_inq|{county_id}|{suspect_cid}|{victim_cid}|{int(d_ord)}")
    alleged = [(suspect_cid, "actor")] + ([(victim_cid, "victim")] if victim_cid else [])
    did = rumours.mint(
        conn, "witch_craft", alleged, origin="suspected", by=accuser_cid or "", minute=minute,
        fort_id=fort_id or "", facts=["witch", "dark", f"cause:{cause}" if cause else "suspicion"],
    )
    ev_ids = [e["id"] for e in (evidence_items or ())]
    if did and accuser_cid and accuser_cid != suspect_cid:
        deeds.learn(conn, accuser_cid, did, "evidence" if ev_ids else "pieced_unknown",
                    minute, feel=False, queue=False)
    det = {"witchcraft": True, "fort_id": fort_id or "", "cause": str(cause or ""), "evidence_items": ev_ids,
           "inquiry": {"of": "heresy", "by": accuser_cid or "", "investigator": "",
                       "minute": minute, "investigators": []}}
    case_id = je.mint_case(
        conn, f"witch_inq_{tag}", "heresy", suspect_cid, accuser_id=accuser_cid or "",
        victim_id=victim_cid or "", fort_id=fort_id or "", county_id=county_id or "",
        minted_minute=minute, detail=det, court="", state="inquiry", deed_id=did or "",
    )
    if not case_id:
        return None
    if evidence_items:
        je.add_findings(conn, case_id, [
            {"k": "witchcraft", "c": [suspect_cid], "r": e["id"], "by": accuser_cid or "",
             "d": int(d_ord), "t": e.get("name") or "witching goods"} for e in evidence_items
        ])
    return {"ok": True, "case_id": case_id, "deed_id": did, "accused_id": suspect_cid,
            "accuser_id": accuser_cid or "", "victim_id": victim_cid or "", "crime": "heresy",
            "court": "", "state": "inquiry", "county_id": county_id or "", "evidence_items": ev_ids}


def _county_residents(conn, county_id: str, fort_id: str):
    """Living local souls (observable columns ONLY — NEVER reads hidden_traits)."""
    cids = set()
    hop_qs = (
        "MATCH (c:Character)-[:LOCATED_IN|SLEEPS_AT]->(l:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id",
        "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode)<-[:LOCATED_IN|SLEEPS_AT]-(c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id",
        "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN|SLEEPS_AT]-(c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id",
        "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN|SLEEPS_AT]-(c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id",
    )
    for root in [r for r in (fort_id, county_id) if r]:
        for q in hop_qs:
            cids.update(r[0] for r in _rows(conn, q, {"r": root}) if r[0])
        if cids:
            break
    if not cids:
        return []
    return [{"id": cid, "roles": [str(x).lower() for x in (roles or ())],
             "vis": set(vis or ()), "faith": str(faith or "")}
            for cid, roles, vis, faith in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                      "OPTIONAL MATCH (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                      "RETURN c.id, c.roles, c.visible_traits, coalesce(r.id, '') ORDER BY c.id",
                {"ids": sorted(cids)})]


def _carries_herbs(conn, cid: str) -> bool:
    return any(any(w in str(nm or "").lower() for w in _HERB_WORDS) for (nm,) in _rows(
        conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) RETURN coalesce(i.name, '') ORDER BY i.id",
        {"c": cid}))


def _score_observable_suspects(conn, county_id: str, residents, skip_ids=()):
    """Zero-oracle scoring of local suspects by observable items, roles, herbs, faith & visible traits."""
    county_faith, skip, scored = deeds.county_law(conn, county_id)[0], set(skip_ids or ()) | {church_court.head_of(conn, county_id) or ""}, []
    for m in residents:
        cid = m["id"]
        if cid in skip: continue
        ev = _search.find_witch_evidence(conn, person_cid=cid, include_chamber=True)
        if "player" in m["roles"] and not ev: continue
        sc = (60 if ev else 0) + (30 if any(r in _SUSPECT_ROLES for r in m["roles"]) else 0)
        sc += (18 if (not ev and _carries_herbs(conn, cid)) else 0) + (
            15 if ((m["faith"] and county_faith and m["faith"] != county_faith) or (m["vis"] & {"Reclusive", "Shy"})) else 0)
        if sc > 0: scored.append((sc, cid, ev))
    return scored


def _pick_accuser(residents, skip_ids):
    skip = set(skip_ids or ())
    acc = [m for m in residents if m["id"] not in skip and ("chaplain" in m["roles"] or "priest" in m["roles"] or "Zealous" in m["vis"])] or [
        m for m in residents if m["id"] not in skip]
    acc.sort(key=lambda m: (0 if "chaplain" in m["roles"] else (1 if "Zealous" in m["vis"] else 2), m["id"]))
    return acc[0] if acc else None


def maybe_false_accusation(conn, county_id: str, fort_id: str, victim_cid: str,
                           death_cause: str, d_ord: int, now_min: int):
    """After an unexplained death in a strict-faith county, deterministic roll may open a
    zero-oracle witchcraft inquiry against an observable herbalist, midwife, outsider, or
    holder of herbs/charms/planted poppets. NEVER inspects Character.hidden_traits."""
    if not county_id or county_witch_law(conn, county_id) != "strict":
        return None
    cause = str(death_cause or "").strip().lower()
    if cause not in UNEXPLAINED_DEATHS:
        return None
    residents = _county_residents(conn, county_id, fort_id)
    scored = _score_observable_suspects(conn, county_id, residents, skip_ids=(victim_cid,)) if residents else []
    if not scored:
        return None
    scored.sort(key=lambda t: (-t[0], _h01(f"witch_pick|{county_id}|{victim_cid}|{int(d_ord)}|{t[1]}"), t[1]))
    _top, suspect, ev = scored[0]
    accuser = _pick_accuser(residents, (suspect, victim_cid))
    if not accuser:
        return None
    p = min(0.78, 0.22 + (0.35 if ev else 0.0) + (0.12 if "Zealous" in accuser["vis"] else 0.0))
    if _h01(f"witch_false|{county_id}|{fort_id}|{victim_cid}|{int(d_ord)}") >= p:
        return None
    return open_witch_inquiry(conn, accuser["id"], suspect, victim_cid, county_id,
                              fort_id or _fort_of_char(conn, suspect), cause, ev, d_ord, now_min)


def active_inquiry_in_county(conn, county_id: str) -> bool:
    """True when an open heresy or witchcraft inquiry/case is active in `county_id`."""
    if not county_id:
        return False
    try:
        rows = _rows(conn, "MATCH (k:CaseNode) WHERE k.county_id = $c AND k.state IN $st "
                           "RETURN k.crime, coalesce(k.detail, '') ORDER BY k.id",
                     {"c": county_id, "st": list(_OPEN_STATES)})
    except Exception:
        return False
    for crime, raw_det in rows:
        if str(crime or "") == "heresy":
            return True
        try:
            det = json.loads(raw_det or "{}")
            if isinstance(det, dict) and (det.get("witchcraft") or det.get("maleficia")):
                return True
        except Exception:
            pass
    return False


def maybe_surface_local_rumor(conn, county_id: str, d_ord: int, now_min: int, *, state=None):
    """Gently surface a local witchcraft rumor/inquiry in a strict-faith county when observable
    conditions align (physical witch goods, full moon, dearth, or sickness). Zero-oracle."""
    if not county_id or county_witch_law(conn, county_id) != "strict" or active_inquiry_in_county(conn, county_id):
        return None
    d_i = int(d_ord or 0)
    try:
        from db import finance_audit
        if finance_audit.in_quiet_week(d_i): return None
    except Exception: pass
    from db import witch_craft as wc
    st = state if isinstance(state, dict) else wc.load_witch_state(conn)
    surf = st.setdefault("surfaced", {})
    if int(surf.get(county_id) or 0) > 0 and d_i - int(surf.get(county_id) or 0) < WITCH_SURFACE_COOLDOWN_DAYS:
        return None
    fort_id = _fort_in_county(conn, county_id)
    residents = _county_residents(conn, county_id, fort_id)
    if len(residents) < 2: return None
    full_moon, hungry, sick = wc.is_full_moon(conn, d_i), False, False
    try:
        from db import econ
        hungry = str((((econ.load(conn) or {}).get("counties") or {}).get(county_id) or {}).get("band") or "").lower() in ("lean", "dearth", "famine")
    except Exception: pass
    try:
        sick = bool(_one(conn, "MATCH (c:Character) WHERE c.id IN $ids AND (coalesce(c.sick_until_day, 0) > $d "
                               "OR coalesce(c.temp_traits, '') CONTAINS '\"Ill\"') RETURN c.id ORDER BY c.id LIMIT 1",
                         {"ids": [m["id"] for m in residents], "d": d_i}))
    except Exception: pass
    scored = _score_observable_suspects(conn, county_id, residents)
    has_ev = any(ev for _sc, _c, ev in scored)
    if not scored or not (has_ev or full_moon or hungry or sick): return None
    p = min(WITCH_SURFACE_MAX_P, WITCH_SURFACE_BASE_P + (0.04 if has_ev else 0.0)
            + (0.015 if full_moon else 0.0) + (0.01 if (hungry or sick) else 0.0))
    if _h01(f"witch_surface|{county_id}|{d_i}") >= p: return None
    scored.sort(key=lambda t: (-t[0], _h01(f"witch_surf_pick|{county_id}|{d_i}|{t[1]}"), t[1]))
    _top, suspect, ev = scored[0]
    accuser = _pick_accuser(residents, (suspect,))
    if not accuser: return None
    cause = "witch_goods" if ev else ("sickness" if sick else ("blight" if hungry else "moon_omen"))
    eff_fort = fort_id or _fort_of_char(conn, suspect)
    res = open_witch_inquiry(conn, accuser["id"], suspect, "", county_id, eff_fort, cause, ev, d_i, now_min)
    if not (res and res.get("ok")): return None
    surf[county_id] = d_i
    if state is None: wc.save_witch_state(conn, st)
    try:
        from db import word
        word.send_word(conn, subjects=[accuser["id"], suspect], origin_id=eff_fort or county_id, scope="auto",
                       kind="witch_rumor", sender=accuser["id"], at_minute=int(now_min or 0) or deeds._now(conn),
                       case_ids=[res["case_id"]],
                       facts=[f"{word.tok(accuser['id'])} brought word of dark whispers in the county, "
                              f"naming {word.tok(suspect)} under suspicion of witchcraft."])
    except Exception as exc: print(f"[witch_law] rumor word skipped ({county_id}): {exc}")
    return res
