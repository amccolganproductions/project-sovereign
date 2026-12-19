"""monastery_life.py — Isolated Monastery revival & Hermitage spiritual life."""
import datetime, json, uuid, zlib
from db import (affect, ages, books, commissions, death_engine, deeds, kin,
                location_chain, needs, purse, religion, religion_catalog, station_jobs, workplace)

SCRIPTORIUM_WORK_DAY_MIN, SCRIPTORIUM_MAX_OPEN, SCRIPTORIUM_TIMEOUT_DAYS = 540, 4, 14
HOSPITALITY_ENERGY, HOSPITALITY_EASE, HOSPITALITY_STRESS = 35, 20, -8
HERMITAGE_ACTS = ("counsel", "confession", "blessing", "alms")
_CHRISTIAN_ONLY_BOOKS = frozenset({"book_psalter", "book_gospels"})
_MONASTERY_TAGS = frozenset({"isolated monastery", "monastery", "abbey", "priory"})
_HERMITAGE_TAGS = frozenset({"hermitage"})
_RULER_ROLES = frozenset({"Ruler", "Count", "Duke", "King", "Emperor"})
_VOW_ROLES = frozenset({"monk", "nun", "abbot", "hegumen", "dervish", "perfect", "perfecta", "gydja", "udagan",
                        "mokosh priestess", "sister", "elder sister", "madrasa master", "rosh yeshiva",
                        "scholar", "grove keeper", "elder kam", "blót-master", "hermit"})

def _err(reason, **extra): return {"ok": False, "reason": reason, **extra}
def _rows(conn, q, p=None): return workplace._rows(conn, q, p)
def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None

def _now(conn, day_ord=0):
    cur = station_jobs._now_min(conn)
    if day_ord and int(day_ord) > 0:
        d = int(day_ord)
        return (cur if cur // 1440 == d else d * 1440 + 540), d
    return cur, (cur // 1440 if cur > 0 else 0)

def _struct_of(conn, node_id):
    if not node_id: return None, "", {}
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, coalesce(l.name, ''), l.blob", {"id": str(node_id)})
    if not row: return None, "", {}
    if row[0] == "Structure": return str(node_id), str(row[1]), workplace._blob(row[2])
    if row[0] == "Room":
        up = _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) WHERE s.type = 'Structure' "
                        "RETURN s.id, coalesce(s.name, ''), s.blob ORDER BY s.id LIMIT 1", {"id": str(node_id)})
        if up: return str(up[0]), str(up[1]), workplace._blob(up[2])
    return None, "", {}

def _match_site(conn, node_id, tags, words, plan_val=""):
    sid, name, blob = _struct_of(conn, node_id)
    if not sid: return None, "", {}
    sub, kind = str(blob.get("charter_subcategory") or "").strip().lower(), str(blob.get("kind") or "").strip().lower()
    if sub in tags or kind in tags or (plan_val and blob.get("religious_plan") == plan_val):
        return sid, name, blob
    if not sub and not kind and any(w in name.lower() for w in words):
        return sid, name, blob
    return None, "", {}

def _is_monastery(conn, nid): return _match_site(conn, nid, _MONASTERY_TAGS, ("monastery", "abbey", "priory"), "monastery")
def _is_hermitage(conn, nid): return _match_site(conn, nid, _HERMITAGE_TAGS, ("hermitage",))

def _has_latch_col(conn, create=False):
    if conn is None: return False
    if conn.__dict__.get("_sov_ddl_monastery_latch"): return True
    try:
        if "monastery_latch" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            if not create: return False
            conn.execute("ALTER TABLE GameState ADD monastery_latch STRING DEFAULT ''")
        conn.__dict__["_sov_ddl_monastery_latch"] = True; return True
    except Exception: return False

def configure(conn): _has_latch_col(conn, create=True)

def _latch_hit(conn, key, d_ord):
    if not _has_latch_col(conn, create=False) or not d_ord: return False
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.monastery_latch, '')")
    return int((workplace._blob(row[0] if row else "")).get(key) or 0) == int(d_ord)

def _latch_set(conn, key, d_ord):
    if conn is None or not d_ord: return
    configure(conn)
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.monastery_latch, '')")
    st = {k: v for k, v in workplace._blob(row[0] if row else "").items() if int(v or 0) >= int(d_ord) - 2}
    st[key] = int(d_ord)
    conn.execute("MATCH (g:GameState) SET g.monastery_latch = $s", {"s": json.dumps(st, separators=(",", ":"))})

def _is_present(conn, pid, sid, locations=None):
    loc = str(locations.get(str(pid)) or "") if isinstance(locations, dict) and locations.get(str(pid)) else ""
    if not loc:
        row = _one(conn, "MATCH (c:Character {id: $pid})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                   {"pid": str(pid)})
        loc = str(row[0]) if row else ""
    if not loc: return False
    if loc == str(sid): return True
    return str(sid) in {n for n, _ in location_chain._chain(conn, loc)}

def _is_captive_or_minor(conn, cid, d_ord):
    cols = {r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *")}
    gexpr = "coalesce(c.gaoled_until_day, 0)" if "gaoled_until_day" in cols else "0"
    row = _one(conn, f"MATCH (c:Character {{id: $id}}) RETURN c.dob, {gexpr}", {"id": str(cid)})
    if not row: return "That kinsman cannot be found."
    if int(row[1] or 0) > int(d_ord or 0): return "An imprisoned kinsman cannot be sent to monastic vows."
    try:
        if any("PRISONER_OF" in [str(x) for x in r] for r in _rows(conn, "CALL show_tables() RETURN *")):
            if _one(conn, "MATCH (c:Character {id: $id})-[:PRISONER_OF]->(:Character) RETURN c.id ORDER BY c.id LIMIT 1", {"id": str(cid)}):
                return "A captive kinsman cannot be sent to monastic vows."
    except Exception: pass
    if row[0]:
        dob = row[0].date() if hasattr(row[0], "date") else row[0]
        today = datetime.date.fromordinal(max(1, int(d_ord or 1)))
        age = max(0, today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day)))
        if ages.is_minor(age): return "A minor cannot take monastic vows."
    return ""

def _site_faith(conn, sid, county_id=""):
    for w in workplace.workers_or_located(conn, sid):
        if "Player" not in (w.get("roles") or ()):
            rid, _ = religion.religion_of(conn, w["id"])
            if rid: return religion_catalog.resolve_id(rid)
    cid = county_id or (location_chain.county_of_location(conn, sid) or "")
    crid = religion.county_faith(conn, cid) if cid else None
    return religion_catalog.resolve_id(crid) if crid else "rel_catholic"

def _living_hermit(conn, sid):
    workers = [w for w in workplace.workers_or_located(conn, sid) if "Player" not in (w.get("roles") or ())]
    for w in workers:
        if any("hermit" in str(r).lower() for r in (w.get("roles") or ())): return w
    clergy = {t.lower() for t in religion_catalog.all_clergy_titles()}
    return next((w for w in workers if any(str(r).lower() in clergy for r in (w.get("roles") or ()))),
                workers[0] if workers else None)

def _pay_church(conn, pid, sid, amount, reason, d_ord):
    county_id = location_chain.county_of_location(conn, sid) or ""
    if not county_id: return "", 0, "This house belongs to no county purse."
    if purse.balance(conn, (purse.CHAR, pid)) < amount: return county_id, 0, "Your purse cannot meet the sum."
    moved = purse.transfer(conn, (purse.CHAR, pid), (purse.CHURCH, county_id), amount, reason, day_ord=d_ord)
    return (county_id, moved, "") if moved == amount else (county_id, 0, "The church purse could not receive it.")

def _refund_church(conn, owner, county_id, paid, reason, d_ord):
    if paid <= 0 or not owner or not county_id: return 0
    return purse.transfer(conn, (purse.CHURCH, county_id), (purse.CHAR, owner), paid, reason, day_ord=d_ord, partial=True)

# --- Scriptorium (station_jobs hook) ----------------------------------------

def queue_scriptorium_copy(conn, pid, sid, book_key, day_ord=0, *, locations=None):
    """Commission a manuscript copy at a monastery scriptorium."""
    msid, mname, _ = _is_monastery(conn, sid)
    if not msid: return _err("Not a monastery.")
    if not _is_present(conn, pid, msid, locations=locations): return _err("You must stand at the monastery to commission a copy.")
    if book_key not in commissions.BOOK_KINDS: return _err("Unknown manuscript title.")
    now_min, d_ord = _now(conn, day_ord)
    if not station_jobs.eligible_workers(conn, msid, "scriptorium", now_min, locations=None):
        return _err("No living monastic scribes stand in the scriptorium.")
    if len(station_jobs.station_view(conn, msid, kind="scriptorium", now_min=now_min).get("items") or ()) >= SCRIPTORIUM_MAX_OPEN:
        return _err("The scriptorium's desks are full.")
    price = commissions.book_price(book_key)
    days, work_min = commissions.book_days(price), commissions.book_days(price) * SCRIPTORIUM_WORK_DAY_MIN
    county_id, moved, fail = _pay_church(conn, pid, msid, price, f"scriptorium copy: {book_key}", d_ord)
    if fail: return _err(fail)
    title = commissions.BOOK_KINDS[book_key]["noun"]
    job = station_jobs.enqueue(conn, msid, "scriptorium", owner_cid=pid, work_min=work_min, now_min=now_min,
                               meta={"book_key": book_key, "title": title, "paid": moved, "county_id": county_id,
                                     "monastery_id": msid, "day_ord": d_ord})
    if not job:
        _refund_church(conn, pid, county_id, moved, "scriptorium queue full", d_ord)
        return _err("The scriptorium's desks are full.")
    return {"ok": True, "job_id": job["id"], "station_key": station_jobs.queue_key(msid, "scriptorium"),
            "monastery_id": msid, "monastery": mname, "book_key": book_key, "title": title,
            "paid": moved, "days": days, "work_min": work_min}

def cancel_scriptorium_copy(conn, pid, sid, job_id=None, *, copy_id=None):
    """Cancel a queued scriptorium copy and refund the full fee."""
    jid = job_id or copy_id
    if not jid: return _err("No copy order specified.")
    msid = _struct_of(conn, sid)[0] or sid
    st = station_jobs.station_view(conn, msid, kind="scriptorium")
    found = next((j for j in (st.get("items") or ()) if j.get("id") == jid), None)
    if not found: return _err("No matching scriptorium order.")
    owner = str(found.get("owner_cid") or "")
    if pid and owner and owner != str(pid): return _err("That order belongs to another soul.")
    popped = station_jobs.cancel_job(conn, msid, job_id=jid, kind="scriptorium")
    if not popped: return _err("No matching scriptorium order.")
    meta = popped.get("meta") or {}
    county_id = str(meta.get("county_id") or "") or (location_chain.county_of_location(conn, msid) or "")
    refunded = _refund_church(conn, owner, county_id, int(meta.get("paid") or 0), "scriptorium copy cancelled", _now(conn)[1])
    return {"ok": True, "job_id": jid, "refunded": refunded, "book_key": str(meta.get("book_key") or "")}

def on_scriptorium_done(conn, job, worker, now_min, events_out=None):
    """station_jobs completion hook: mint standard ItemNode book for owner."""
    meta = job.get("meta") or {}
    book_key, owner_cid = str(meta.get("book_key") or ""), str(job.get("owner_cid") or "")
    if book_key not in commissions.BOOK_KINDS or not owner_cid: return _err("spoiled scriptorium job")
    msid, title = str(meta.get("monastery_id") or ""), commissions.BOOK_KINDS[book_key]["noun"]
    item_id = f"item_{uuid.uuid4().hex[:12]}"
    blob = {"kind": "book", "book_key": book_key, "prov": {"scriptorium": msid, "day": int(now_min or 0) // 1440}}
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                 {"id": item_id, "n": title, "v": commissions.book_price(book_key), "b": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"p": owner_cid, "i": item_id})
    ev = {"kind": "scriptorium_done", "job_id": str(job.get("id") or ""), "item_id": item_id,
          "owner_cid": owner_cid, "book_key": book_key, "title": title, "monastery_id": msid}
    if isinstance(events_out, list): events_out.append(ev)
    return {"ok": True, **ev}

def on_scriptorium_stall(conn, job, now_min, events_out=None, *, force_refund=False):
    """station_jobs stall hook: refund and cancel once stalled past timeout."""
    now = int(now_min or 0)
    if not force_refund and (now - int(job.get("stalled_min") or now)) < SCRIPTORIUM_TIMEOUT_DAYS * 1440:
        return {"ok": True, "timed_out": False, "refunded": 0}
    meta = job.get("meta") or {}
    msid, jid = str(meta.get("monastery_id") or ""), str(job.get("id") or "")
    popped = station_jobs.cancel_job(conn, msid or None, job_id=jid, kind="scriptorium")
    if not popped: return {"ok": True, "timed_out": False, "refunded": 0}
    owner = str(popped.get("owner_cid") or "")
    county_id = str(meta.get("county_id") or "") or (location_chain.county_of_location(conn, msid) or "")
    refunded = _refund_church(conn, owner, county_id, int(meta.get("paid") or 0), "scriptorium stall refund", now // 1440)
    ev = {"kind": "scriptorium_refund", "job_id": jid, "owner_cid": owner,
          "book_key": str(meta.get("book_key") or ""), "refunded": refunded, "monastery_id": msid}
    if isinstance(events_out, list): events_out.append(ev)
    return {"ok": True, "timed_out": True, **ev}

# --- Library study & Hospitality --------------------------------------------

def library_books(conn, sid):
    """2-3 deterministic faith-appropriate volumes housed in a monastery library."""
    msid, _, _ = _is_monastery(conn, sid)
    if not msid: return []
    group = (religion_catalog.get(_site_faith(conn, msid)) or {}).get("group")
    n = 2 + (zlib.crc32(f"lib_n|{msid}".encode()) % 2)
    hkey = lambda k: zlib.crc32(f"lib|{msid}|{k}".encode())
    secular = sorted((k for k in commissions.BOOK_KINDS if k not in _CHRISTIAN_ONLY_BOOKS), key=hkey)
    picked = ([sorted(_CHRISTIAN_ONLY_BOOKS, key=hkey)[0]] + secular[: n - 1]) if group == "christian" else secular[:n]
    return [{"book_key": k, "name": commissions.BOOK_KINDS[k]["noun"], "gloss": commissions.BOOK_KINDS[k]["gloss"],
             "skill": books.skill_of_book(k), "sittings": books.sittings_for(k)} for k in picked]

def study_in_library(conn, pid, sid, book_key, day_ord=0, *, locations=None):
    """Study one sitting at a monastery volume, sharing books._complete's once-per-title latch."""
    msid, _, _ = _is_monastery(conn, sid)
    if not msid: return _err("Not a monastery.")
    if not _is_present(conn, pid, msid, locations=locations): return _err("You must stand within the monastery to use its library.")
    shelf = {b["book_key"]: b for b in library_books(conn, msid)}
    if book_key not in shelf: return _err("That volume is not held in this library.")
    if book_key in books.books_read_of(conn, pid):
        return _err("You have read this through; it has nothing more to teach you.", state="read")
    st, total = books._state(conn), books.sittings_for(book_key)
    done = min(total, int(books.progress_of(conn, pid).get(book_key, 0)) + 1)
    lesson = books._complete(conn, st, pid, book_key, None, done, stamp=False)
    books._save(conn, st)
    books._note_herbal_study(conn, pid, book_key)
    return {"ok": True, "monastery_id": msid, "book_key": book_key, "name": shelf[book_key]["name"],
            "sitting": done, "sittings": total, "finished": done >= total, "lesson": lesson}

def monastery_hospitality(conn, pid, sid, *, alms_d=0, day_ord=0, locations=None):
    """Dormitory rest and refectory meal with optional voluntary alms (once per day per monastery)."""
    msid, mname, _ = _is_monastery(conn, sid)
    if not msid: return _err("Not a monastery.")
    if not _is_present(conn, pid, msid, locations=locations): return _err("You must be at the monastery to accept its hospitality.")
    alms = int(alms_d or 0)
    if alms < 0: return _err("Alms cannot be negative.")
    now_min, d_ord = _now(conn, day_ord)
    lkey = f"hosp|{pid}|{msid}"
    if _latch_hit(conn, lkey, d_ord): return _err("You have already taken the monastery's hospitality today.", already=True)
    moved, piety_gain = 0, 0
    if alms > 0:
        _, moved, fail = _pay_church(conn, pid, msid, alms, "monastery hospitality alms", d_ord)
        if fail: return _err(fail)
        piety_gain = min(8, max(1, alms // 12))
        religion.grant_piety(conn, pid, piety_gain, reason="monastery hospitality alms")
    needs.fill(conn, pid, now_min, why="monastery hospitality", tag="hospitality",
               energy=HOSPITALITY_ENERGY, ease=HOSPITALITY_EASE)
    affect.feel(conn, pid, stress=HOSPITALITY_STRESS, now_min=now_min, why="monastery hospitality", tag="hospitality")
    _latch_set(conn, lkey, d_ord)
    return {"ok": True, "monastery_id": msid, "monastery": mname, "alms_paid": moved, "piety_delta": piety_gain,
            "energy_delta": HOSPITALITY_ENERGY, "ease_delta": HOSPITALITY_EASE, "stress_delta": HOSPITALITY_STRESS}

# --- Send-Kin-to-Vows -------------------------------------------------------

def send_kin_to_vows(conn, pid, kin_cid, monastery_sid, day_ord=0, *, locations=None, llm_verdict=None, schedule_only=False):
    """Commit willing close unmarried adult free kin to monastic vows via consent + vows_rite."""
    msid, mname, _ = _is_monastery(conn, monastery_sid)
    if not msid: return _err("Not a monastery.")
    if not _is_present(conn, pid, msid, locations=locations): return _err("You must stand at the monastery to commit kin to vows.")
    if not kin_cid or str(kin_cid) == str(pid): return _err("Choose a living kinsman.")
    _, d_ord = _now(conn, day_ord)
    if str(kin_cid) not in kin.close_kin(conn, pid, include_self=False): return _err("Only close kin may be sent to vows.")
    krow = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.gender, ''), c.roles", {"id": str(kin_cid)})
    if not krow or "Player" in (krow[1] or ()): return _err("The player cannot be sent to vows.")
    m_faith = _site_faith(conn, msid, location_chain.county_of_location(conn, msid) or "")
    if religion_catalog.resolve_id(religion.religion_of(conn, kin_cid)[0] or "") != m_faith or religion_catalog.resolve_id(religion.religion_of(conn, pid)[0] or "") != m_faith:
        return _err("Wrong faith for this religious house.")
    from db import religious_vows as rv
    ok_v, why_v = rv.can_take_vows(conn, str(kin_cid), faith=m_faith, day=d_ord)
    if not ok_v: return _err(why_v)
    for _tid, law in _rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, coalesce(t.succession_law, 'primogeniture') ORDER BY t.id", {"p": str(pid)}):
        if death_engine.line_of_succession(conn, str(pid), law) == [str(kin_cid)]: return _err("Cannot send your sole heir to vows.")
    prop = rv.propose_vows(conn, str(pid), str(kin_cid), house_id=msid, via="monastery", llm_verdict=llm_verdict, day=d_ord)
    if not prop.get("ok") or not prop.get("accepted"): return _err(prop.get("reason") or "They refused to take monastic vows.", accepted=False)
    vow_role = rv.vow_role_for(m_faith, krow[0])
    cel = bool(((religion_catalog.get(m_faith) or {}).get("clergy") or {}).get("celibate"))
    if schedule_only:
        return {"ok": True, "accepted": True, "kin_cid": str(kin_cid), "monastery_id": msid, "monastery": mname, "role": vow_role, "celibate": cel, "event_id": prop["event_id"], "rite_day": prop["rite_day"], "deed_id": ""}
    res = rv.resolve_vows_rite(conn, prop["event_id"], attended=True, day=d_ord)
    return ({"ok": True, "accepted": True, "kin_cid": str(kin_cid), "monastery_id": msid, "monastery": mname, "role": res.get("role") or vow_role, "celibate": cel, "event_id": prop["event_id"], "rite_day": prop["rite_day"], "deed_id": res.get("deed_id") or ""}
            if res.get("ok") else _err(res.get("reason") or "Could not complete vows rite."))

# --- Hermitage acts & Wave 2 state views ------------------------------------

def hermitage_act(conn, pid, sid, act, *, alms_d=0, day_ord=0, deed_id=None, locations=None):
    """Spiritual acts at a wild Hermitage: counsel, confession, blessing, alms (per-day piety latch)."""
    hsid, hname, _ = _is_hermitage(conn, sid)
    if not hsid: return _err("Not a hermitage.")
    if not _is_present(conn, pid, hsid, locations=locations): return _err("You must stand at the hermitage.")
    if act not in HERMITAGE_ACTS: return _err("Unknown hermitage act.")
    now_min, d_ord = _now(conn, day_ord)
    hermit = _living_hermit(conn, hsid)
    if act == "alms":
        alms = int(alms_d or 0)
        if alms <= 0: return _err("Offer at least a penny in alms.")
        _, moved, fail = _pay_church(conn, pid, hsid, alms, "hermitage alms", d_ord)
        if fail: return _err(fail)
        akey = f"herm|{pid}|{hsid}|alms"
        first_today = not _latch_hit(conn, akey, d_ord)
        piety_d = min(12, max(2, alms // 8)) if first_today else 0
        if first_today:
            religion.grant_piety(conn, pid, piety_d, reason="hermitage alms")
            affect.feel(conn, pid, stress=-4, now_min=now_min, why="hermitage alms", tag="hermitage")
            _latch_set(conn, akey, d_ord)
        return {"ok": True, "act": act, "hermitage_id": hsid, "vacant": hermit is None, "alms_paid": moved,
                "hermit_id": hermit["id"] if hermit else None, "piety_delta": piety_d, "stress_delta": -4 if first_today else 0}
    lkey = f"herm|{pid}|{hsid}|{act}"
    if _latch_hit(conn, lkey, d_ord): return _err(f"You have already sought {act} at this hermitage today.", already=True)
    if hermit is None:
        if act != "blessing": return _err("The hermitage stands vacant; no hermit lives here.", vacant=True)
        religion.grant_piety(conn, pid, 2, reason="vacant hermitage prayer")
        affect.feel(conn, pid, stress=-5, now_min=now_min, why="hermitage shrine prayer", tag="hermitage")
        _latch_set(conn, lkey, d_ord)
        return {"ok": True, "act": act, "hermitage_id": hsid, "vacant": True, "hermit_id": None,
                "piety_delta": 2, "stress_delta": -5, "note": "quiet prayer at a vacant shrine"}
    piety_d, stress_d = {"counsel": (2, -12), "blessing": (5, -6), "confession": (4, -10)}[act]
    absolved_id, conf_note = None, ""
    if act == "confession":
        deeds.configure(conn)
        did = str(deed_id) if deed_id else None
        if not did:
            drow = _one(conn, "MATCH (c:Character {id: $p})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed) WHERE coalesce(d.absolved, false) = false AND coalesce(d.rumour, false) = false AND coalesce(d.severity, 0) <= 2 AND coalesce(d.forum, '') = 'church' RETURN d.id ORDER BY d.minute, d.id LIMIT 1", {"p": str(pid)})
            did = str(drow[0]) if drow else None
        if did:
            try:
                from db import confession as _cf
            except ImportError:
                _cf = None
            if _cf is not None:
                _sr = _cf.start_confession(conn, str(pid), hermit["id"], did, room_id=hsid, whispering=True, day=d_ord)
                if _sr.get("ok"):
                    _ar = _cf.answer_penance(conn, str(pid), hermit["id"], did, True, day=d_ord)
                    if not _ar.get("ok"):
                        _cf.answer_penance(conn, str(pid), hermit["id"], did, False, day=d_ord)
                        return _err(_cf.humanize_reason(_ar.get("reason"), "Could not complete hermitage penance."))
                    if _ar.get("absolved"): absolved_id = did
                    elif _ar.get("fast_end_day"): conf_note = _cf.format_fast_lines(hermit.get("name"), "", _ar["fast_end_day"])["note"]
                elif _sr.get("reason") in ("deed_not_eligible", "not_doer", "captive_barred"):
                    return _err(_cf.humanize_reason(_sr.get("reason"), "That sin cannot be confessed here."))
                elif _sr.get("reason") == "faith_no_confession":
                    _dchk, _, _derr = _cf._check_doer_deed(conn, str(pid), did)
                    if not _derr and int((_dchk or {}).get("severity") or 0) <= 2:
                        deeds.set_outcome(conn, did, "penance", absolved=True, absolved_by=hermit["id"])
                        absolved_id = did
            else:
                deeds.set_outcome(conn, did, "penance", absolved=True, absolved_by=hermit["id"])
                absolved_id = did
    religion.grant_piety(conn, pid, piety_d, reason=f"hermitage {act}")
    affect.feel(conn, pid, stress=stress_d, now_min=now_min, why=f"hermitage {act}", tag="hermitage")
    _latch_set(conn, lkey, d_ord)
    res_h = {"ok": True, "act": act, "hermitage_id": hsid, "hermitage": hname, "vacant": False,
             "hermit_id": hermit["id"], "piety_delta": piety_d, "stress_delta": stress_d, "absolved_deed_id": absolved_id}
    if conf_note: res_h["note"] = conf_note
    return res_h

def monastery_state_view(conn, pid, sid, *, locations=None):
    msid, mname, _ = _is_monastery(conn, sid)
    if not msid: return _err("Not a monastery.")
    now_min, _ = _now(conn)
    read, prog = books.books_read_of(conn, pid), books.progress_of(conn, pid)
    lib = [dict(b, done=b["sittings"] if b["book_key"] in read else int(prog.get(b["book_key"], 0)),
                state="read" if b["book_key"] in read else ("started" if prog.get(b["book_key"]) else "unread"))
           for b in library_books(conn, msid)]
    workers = [w for w in workplace.workers_or_located(conn, msid) if "Player" not in (w.get("roles") or ())]
    cat = [{"book_key": k, "title": v["noun"], "price": commissions.book_price(k),
            "days": commissions.book_days(commissions.book_price(k))} for k, v in commissions.BOOK_KINDS.items()]
    return {"ok": True, "monastery_id": msid, "name": mname, "faith": _site_faith(conn, msid),
            "present": _is_present(conn, pid, msid, locations=locations), "workers": workers, "library": lib, "catalog": cat,
            "scriptorium": station_jobs.station_view(conn, msid, kind="scriptorium", now_min=now_min)}

def hermitage_state_view(conn, pid, sid, *, locations=None):
    hsid, hname, _ = _is_hermitage(conn, sid)
    if not hsid: return _err("Not a hermitage.")
    hermit = _living_hermit(conn, hsid)
    return {"ok": True, "hermitage_id": hsid, "name": hname, "faith": _site_faith(conn, hsid),
            "present": _is_present(conn, pid, hsid, locations=locations), "vacant": hermit is None, "hermit": hermit, "acts": list(HERMITAGE_ACTS)}

def register_hooks(): station_jobs.register_hook("scriptorium", on_complete=on_scriptorium_done, on_stall=on_scriptorium_stall)
register_hooks()
