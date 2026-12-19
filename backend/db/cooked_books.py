"""Physical Hidden True Tally vs. cooked Table Ledger (Epic 2.5 S2)."""
import json

from db import finance_model as fm
from db import keys as K

BOOK_KIND, TALLY_TYPE, MAX_ENTRIES, DISCOVERED_CAP = "statecraft_book", "hidden_tally", 24, 8


def tally_id(tid, steward_cid):
    return f"tally_{tid}_{steward_cid}"


def _name_of(conn, table, nid):
    row = K._one(conn, f"MATCH (n:{table} {{id: $id}}) RETURN n.name ORDER BY n.id LIMIT 1", {"id": str(nid)})
    return str(row[0] or nid) if row else str(nid)


def _books_col(conn):
    try:
        from db import outfit_store
        return bool(outfit_store.has_column(conn, "GameState", "statecraft_books"))
    except Exception:
        return False


def _load_books_state(conn):
    if not _books_col(conn): return None
    row = K._one(conn, "MATCH (g:GameState) RETURN g.statecraft_books ORDER BY g.id LIMIT 1")
    return K._blob(row[0]) if row else {}


def _save_books_state(conn, state):
    if not _books_col(conn): return False
    conn.execute("MATCH (g:GameState) SET g.statecraft_books = $s", {"s": json.dumps(state)})
    return True


def _record_discovery(conn, kind, tid, day_ord, amount_d, note):
    st = _load_books_state(conn)
    if st is None: return False
    day_i = int(day_ord)
    ent = {"kind": str(kind), "tid": str(tid), "day": day_i, "amount_d": int(amount_d or 0), "note": str(note or "")}
    rec = [e for e in (st.get("discovered_recent") or [])
           if isinstance(e, dict) and not (e.get("kind") == ent["kind"] and e.get("tid") == ent["tid"]
                                           and int(e.get("day") or 0) == day_i)]
    rec.append(ent)
    st["discovered_recent"] = rec[-DISCOVERED_CAP:]
    return _save_books_state(conn, st)


def _tally_room(conn, tid, steward_cid, fort_id=""):
    """Steward's chamber (`SLEEPS_AT`), else counting room or steward_room."""
    if steward_cid:
        row = K._one(conn, "MATCH (c:Character {id: $s})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"s": str(steward_cid)})
        if row and row[0]: return str(row[0])
    fid = str(fort_id or "")
    if not fid and tid:
        try:
            from db import knights
            fid = str(knights.seat_fort_of(conn, tid) or "")
        except Exception:
            fid = ""
        if not fid:
            cap = K._one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"t": str(tid)})
            fid = str(cap[0]) if cap and cap[0] else ""
    try:
        from db import finance_audit as fa, treasury_chest as tc
        if fid:
            croom = fa._counting_room(conn, fid)
            if croom and croom != fid: return str(croom)
            r = tc._room_for(conn, fid)
            if r: return str(r)
        return str((tc._chest(conn, tid) or {}).get("room_id") or "")
    except Exception:
        return ""


def record_hidden_tally(conn, tid, steward_cid, month_key, real_d, reported_d, skim_d, day_ord, *,
                        fort_id="", alibi="", alibi_text="", kind="render_skim", office="steward", entry_key=""):
    """Idempotently mint or append `tally_<tid>_<officer_cid>` (capped to 24 entries)."""
    skim_i = int(skim_d or 0)
    if not tid or not steward_cid or skim_i <= 0: return None
    real_i = int(real_d) if real_d is not None else skim_i
    rep_i = int(reported_d) if reported_d is not None else max(0, real_i - skim_i)
    day_i, mkey, iid = int(day_ord or 0), str(month_key or ""), tally_id(tid, steward_cid)
    kind_s, off_s, ekey_s = str(kind or "render_skim"), str(office or "steward"), str(entry_key or "")
    entry = {"month": mkey, "real_d": real_i, "reported_d": rep_i, "skim_d": skim_i,
             "day_ord": day_i, "kind": kind_s, "office": off_s}
    if ekey_s:
        entry["entry_key"] = ekey_s
    if alibi:
        entry["alibi"], entry["alibi_text"] = str(alibi), str(alibi_text or "")
    row = K._one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.blob ORDER BY i.id LIMIT 1", {"id": iid})
    if row:
        blob = K._blob(row[0])
        blob.update({"kind": BOOK_KIND, "book_type": TALLY_TYPE, "visual_kind": TALLY_TYPE,
                     "unsellable": True, "title_id": str(tid), "steward_cid": str(steward_cid),
                     "office": off_s})
        def _same_slot(e):
            if not (mkey and str(e.get("month") or "") == mkey and str(e.get("kind") or "render_skim") == kind_s):
                return False
            if kind_s == "purse_skim":
                return int(e.get("day_ord") or 0) == day_i and str(e.get("entry_key") or "") == ekey_s
            return True
        entries = [e for e in (blob.get("entries") or []) if isinstance(e, dict) and not _same_slot(e)]
        entries.append(entry)
        entries.sort(key=lambda e: (str(e.get("month") or ""), int(e.get("day_ord") or 0), str(e.get("kind") or ""), str(e.get("entry_key") or "")))
        blob["entries"] = entries[-MAX_ENTRIES:]
        if not blob.get("seized") and not blob.get("uncovered_by"):
            has_loc = (K._one(conn, "MATCH (i:ItemNode {id: $id})-[:ITEM_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"id": iid})
                       or K._one(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $id}) RETURN c.id ORDER BY c.id LIMIT 1", {"id": iid}))
            if not has_loc:
                rid = _tally_room(conn, tid, steward_cid, fort_id=fort_id)
                if rid:
                    conn.execute("MATCH (i:ItemNode {id: $i}), (r:LocationNode {id: $r}) CREATE (i)-[:ITEM_AT]->(r)", {"i": iid, "r": rid})
                    blob["room_id"] = rid
            blob["hidden_by"] = str(steward_cid)
        conn.execute("MATCH (i:ItemNode {id: $id}) SET i.blob = $b", {"id": iid, "b": json.dumps(blob)})
    else:
        room_id = _tally_room(conn, tid, steward_cid, fort_id=fort_id)
        blob = {"kind": BOOK_KIND, "book_type": TALLY_TYPE, "visual_kind": TALLY_TYPE,
                "unsellable": True, "title_id": str(tid), "steward_cid": str(steward_cid),
                "office": off_s, "hidden_by": str(steward_cid), "room_id": str(room_id), "entries": [entry]}
        # Kuzu Law #10: every STRING column written non-null on CREATE.
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: 0, bonus: 'statecraft_book', blob: $b})",
                     {"id": iid, "n": f"Private tally of {_name_of(conn, 'TitleNode', tid)}", "b": json.dumps(blob)})
        if room_id:
            conn.execute("MATCH (i:ItemNode {id: $i}), (r:LocationNode {id: $r}) CREATE (i)-[:ITEM_AT]->(r)", {"i": iid, "r": room_id})
    return {"item_id": iid, "room_id": str(blob.get("room_id") or ""),
            "entries": len(blob["entries"]), "hidden": bool(blob.get("hidden_by"))}


def compare_tally(conn, item_id):
    """Structured Reported vs. True diff rows for the inspection modal."""
    row = K._one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.name, i.blob ORDER BY i.id LIMIT 1", {"id": str(item_id or "")})
    blob = K._blob(row[1]) if row else {}
    if not row or blob.get("book_type") != TALLY_TYPE: return None
    tid, scid = str(blob.get("title_id") or ""), str(blob.get("steward_cid") or "")
    rows_out, tot_real, tot_rep, tot_skim = [], 0, 0, 0
    for e in (blob.get("entries") or []):
        if not isinstance(e, dict): continue
        r_d, rep_d = int(e.get("real_d") or 0), int(e.get("reported_d") or 0)
        sk_d = int(e.get("skim_d") or max(0, r_d - rep_d))
        tot_real += r_d; tot_rep += rep_d; tot_skim += sk_d
        row_d = {"month": str(e.get("month") or ""), "real_d": r_d,
                 "reported_d": rep_d, "skim_d": sk_d, "day_ord": int(e.get("day_ord") or 0),
                 "kind": str(e.get("kind") or "render_skim"), "office": str(e.get("office") or "steward")}
        if e.get("alibi"):
            row_d["alibi"], row_d["alibi_text"] = str(e["alibi"]), str(e.get("alibi_text") or "")
        rows_out.append(row_d)
    return {"item_id": str(item_id), "name": str(row[0] or ""), "title_id": tid,
            "title_name": _name_of(conn, "TitleNode", tid) if tid else "",
            "steward_cid": scid, "steward_name": _name_of(conn, "Character", scid) if scid else "",
            "hidden": bool(blob.get("hidden_by")), "uncovered_day": blob.get("uncovered_day"),
            "uncovered_by": str(blob.get("uncovered_by") or ""),
            "total_real_d": tot_real, "total_reported_d": tot_rep, "total_skim_d": tot_skim, "rows": rows_out}


def uncover_tally(conn, item_id, finder_cid, day_ord=None, *, cutoff_days=None, move_to_finder=False, open_case=True):
    """Reveal a hidden tally, teach skim deeds as `evidence`, open/link an inquiry,
    log a `hidden_tally` discovery, and return the `compare_tally` diff."""
    from db import deeds, finance_audit as fa
    iid = str(item_id or "")
    row = K._one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.name, i.blob ORDER BY i.id LIMIT 1", {"id": iid})
    blob = K._blob(row[1]) if row else {}
    if not row or blob.get("book_type") != TALLY_TYPE: return None
    day = int(day_ord) if day_ord is not None else fa._today_ord(conn)
    minute, was_hidden = day * 1440 + 600, bool(blob.get("hidden_by"))
    blob.pop("hidden_by", None); blob.setdefault("uncovered_day", day)
    if finder_cid: blob.setdefault("uncovered_by", str(finder_cid))
    conn.execute("MATCH (i:ItemNode {id: $id}) SET i.blob = $b", {"id": iid, "b": json.dumps(blob)})
    if move_to_finder and finder_cid:
        conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": iid})
        conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": iid})
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": str(finder_cid), "i": iid})
    tid, scid = str(blob.get("title_id") or ""), str(blob.get("steward_cid") or "")
    cutoff_min = max(0, (day - int(cutoff_days)) * 1440) if cutoff_days is not None else 0
    taught, case_id = [], ""
    if tid and scid:
        deeds_found = fa.skim_deeds_of(conn, scid, tid, cutoff_min, ref_prefix=None)
        if finder_cid and str(finder_cid) != scid:
            for did, _p in deeds_found:
                had = deeds.via_of(conn, finder_cid, did)
                if not had:
                    deeds.learn(conn, finder_cid, did, "evidence", minute, queue=False); taught.append(did)
                elif had not in ("saw", "did", "evidence"):
                    deeds.set_via(conn, finder_cid, did, "evidence"); taught.append(did)
        if open_case and deeds_found:
            dids = [d for d, _ in deeds_found]
            try:
                from db import justice_engine as je
                je.configure(conn)
                ex = K._one(conn, "MATCH (k:CaseNode) WHERE k.deed_id IN $dids AND k.state IN ['inquiry', 'accused', 'bound_over'] "
                                  "RETURN k.id ORDER BY k.minted_minute DESC, k.id LIMIT 1", {"dids": dids})
                if ex and ex[0]:
                    case_id = str(ex[0])
                else:
                    inq = je.open_inquiry(conn, dids[-1], investigator_cid=str(finder_cid or ""),
                                          opened_by=str(finder_cid or ""), minute=minute)
                    case_id = str(inq["case_id"]) if (inq or {}).get("ok") and inq.get("case_id") else ""
                if case_id:
                    je.add_findings(conn, case_id, [{"k": "item", "c": [scid], "r": iid, "by": str(finder_cid or ""), "d": day}])
            except Exception as exc:
                print(f"[cooked_books] inquiry link skipped ({iid}): {exc}")
    diff = compare_tally(conn, iid)
    if diff:
        _record_discovery(conn, "hidden_tally", tid, day, diff["total_skim_d"],
                          f"Uncovered private tally for {diff['title_name']} ({fm.fmt_lsd(diff['total_skim_d'])} skimmed).")
        diff.update({"taught_deeds": taught, "case_id": case_id, "was_hidden": was_hidden})
    return diff


def reconcile_audit_shortfall(conn, tid, day_ord):
    """On a successful audit, reconcile any concealed chest shortfall in GameState.statecraft_books."""
    st = _load_books_state(conn)
    ent = (st.get("book_bal") or {}).get(str(tid)) if (isinstance(st, dict) and tid) else None
    if not isinstance(ent, dict): return None
    from db import statecraft_books as sb
    concealed_d = int(ent.get("concealed_d") or 0)
    res = sb.reconcile_on_audit(conn, str(tid), day_ord=int(day_ord))
    shortfall = int(res.get("shortfall_d") or 0)
    if shortfall <= 0 and concealed_d <= 0: return None
    return {"title_id": str(tid), "actual_d": int(res.get("actual_d") or 0),
            "book_d_before": int(res.get("book_d_before") or 0),
            "shortfall_d": shortfall, "concealed_d": concealed_d}
