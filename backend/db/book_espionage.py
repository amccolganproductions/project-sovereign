"""book_espionage.py - Silent chest theft, insider pilfering, rival book copying & carry leak risk.

State lives in GameState.statecraft_books (post-commit only, never Structure.blob — Kuzu Law #4/#10/#13).
Reuses existing deeds ('theft', 'embezzlement', 'sold_secret') with structured facts.
"""
import json
import zlib
from db import keys as K

_COL, _BOOK_BONUS = "statecraft_books", "statecraft_book"
_OWN_TYPES = frozenset({"ledger", "muster_roll"})
_LEDGER_KEYS = ("gold", "rn", "sm", "pr", "dt", "wb", "wa", "un")
_MUSTER_KEYS = ("mil", "rmil", "lv", "kn", "co")
_BAD_TRAITS = frozenset({"deceitful", "greedy", "grasping", "thief", "embezzler",
                         "schemer", "unscrupulous", "callous", "cruel", "ambitious"})
PILFER_WEEK_P, PILFER_ILLICIT_P = 0.06, 0.10
PILFER_MIN_FRAC, PILFER_SPAN_FRAC, PILFER_MAX_D, PILFER_FLOOR_D = 0.05, 0.07, 240, 120
P_BOOK_CUT, P_BANDIT_BOOK = 0.04, 0.55

def h01(key): return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0
def _norm_book_type(bt): return "muster_roll" if str(bt or "").strip().lower() in ("muster", "muster_roll") else "ledger"

def _load_books_state(conn):
    from db import outfit_store
    return K._blob((K._one(conn, f"MATCH (g:GameState) RETURN g.{_COL}") or [None])[0]) if outfit_store.has_column(conn, "GameState", _COL) else {}

def _save_books_state(conn, st):
    if not conn.__dict__.get("_sov_ddl_statecraft_books"):
        from db import outfit_store
        if not outfit_store.has_column(conn, "GameState", _COL):
            conn.execute(f"ALTER TABLE GameState ADD {_COL} STRING DEFAULT ''")
            conn.__dict__.pop("_sov_cols", None)
        conn.__dict__["_sov_ddl_statecraft_books"] = True
    conn.execute(f"MATCH (g:GameState) SET g.{_COL} = $s", {"s": json.dumps(st, separators=(",", ":"), sort_keys=True)})

def _title_name(conn, tid):
    r = K._one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": tid}) if tid else None
    return (r[0] if r and r[0] else "") or str(tid or "that realm")

def _transfer_book(conn, item_id, to_cid, blob, *, unlink_room=False):
    if unlink_room: conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": item_id})
    conn.execute("MATCH (c:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": item_id})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": to_cid, "i": item_id})
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": item_id, "b": json.dumps(blob)})

# --- 1. Silent chest theft & trail ---

def silent_chest_take(conn, title_id, thief_cid, pence, *, partial=True):
    """Deduct TitleNode.gold silently (NO LedgerNode, NO book_balance_d) & credit thief purse."""
    amt = int(pence or 0)
    trow = K._one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": title_id}) if (amt > 0 and title_id and thief_cid) else None
    if not trow or not K._one(conn, "MATCH (c:Character {id: $c}) RETURN c.id", {"c": thief_cid}): return 0
    have = max(0, int(trow[0] or 0))
    moved = min(have, amt) if partial else (amt if have >= amt else 0)
    if moved <= 0: return 0
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = CASE WHEN coalesce(t.gold, 0) - $d < 0 THEN 0 ELSE coalesce(t.gold, 0) - $d END", {"t": title_id, "d": moved})
    from db import purse
    purse.transfer(conn, None, (purse.CHAR, thief_cid), moved, "silent_chest_take")
    return moved

def lay_chest_theft_trail(conn, deed_id, title_id, thief_cid, lord_cid, day_ord, *, fort_id="", forced=False, key_id="", stolen_from=""):
    """Lay case_trail on a silent chest theft deed and roll counting-room witnesses."""
    if not deed_id: return {}
    from db import case_trail, deeds, deed_witness, finance_audit as fa, treasury_chest as tc
    minute, room = int(day_ord) * 1440 + 120, fa.chest_room(conn, title_id)
    fort = fort_id or str((tc._chest(conn, title_id) or {}).get("fort_id") or "")
    means = {**fa.chest_means(conn, title_id, lord_cid), **({k: v for k, v in (("forced", True if forced else ""), ("key", key_id), ("stolen_from", stolen_from)) if v})}
    seen = fa.witnesses_for(conn, deed_id, fort, exclude={thief_cid, lord_cid})
    for w in seen:
        if deeds.learn(conn, w, deed_id, "saw", minute, queue=False):
            try: deed_witness.resolve(conn, w, deed_id, minute)
            except Exception as exc: print(f"[book_espionage] witness {w} skipped: {exc}")
    wits = []
    if forced and not seen and fort:
        try:
            from db import household_roles as hr
            wits = [(w, "saw_unknown") for w in case_trail.pick(deed_id, [c for c in hr._fort_resident_ids(conn, fort) if c not in (thief_cid, lord_cid)], 0.20, cap=1, salt="chest_glimpse")]
        except Exception: pass
    return case_trail.lay(conn, deed_id, "chest_short", place=fort, room=room, minute=minute, means=means, witnesses=wits)

# --- 2. Rare insider / stolen-key chest pilfering ---

def _can_pilfer(conn, cid, pid, tid, is_off, is_stw, fstate):
    from db import finance_audit as fa, temperament
    snap = ((fstate or {}).get("steward") or {}).get(tid) or {}
    if (is_stw and snap.get("honest_cid") == cid and snap.get("honest") is True) or ((is_stw or is_off) and fa.honest_of(conn, cid, fa._h01, pid)):
        return False
    traits = fa._traits_of(conn, cid)
    bad = bool(traits & _BAD_TRAITS)
    if "honest" in traits and not bad: return False
    vals = temperament.values_of(conn, cid) or {}
    return bad or int(vals.get("greed") or 0) >= 20 or int(vals.get("honour") or 0) <= -15

def step_insider_pilfer(conn, day_ord):
    """Weekly idempotent pass: dishonest chest key-holders silently pilfer silver off TitleNode.gold."""
    from db import carriers, deeds, finance_audit as fa, finance_engine as fe, knights, officer_missions as om, treasury_chest as tc
    day_ord, wk, st = int(day_ord), int(day_ord) // 7, _load_books_state(conn)
    if isinstance(st.get("insider_pilfer"), dict) and int(st["insider_pilfer"].get("last_week", -1)) >= wk:
        return {"pilfered": [], "skipped": "already_run"}
    pid = knights.player_id(conn)
    if not pid: return {"pilfered": []}
    q_tid, stw_cid, fstate, pilfered = fa.quiet_seat(conn, day_ord)[0], om.seat_holder(conn, pid, "steward") or "", fe._load_state(conn), []
    for tid, raw_gold in K._rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, coalesce(t.gold, 0) ORDER BY t.id", {"p": pid}):
        have = int(raw_gold or 0)
        chest = tc._chest(conn, tid) if (not q_tid or tid != q_tid) and have > PILFER_FLOOR_D else None
        if not chest: continue
        cid_c, door, epoch, cands = tc.chest_id(tid), K._door(tc.chest_id(tid), tid), tc._epoch(chest), {}
        for h, kid, _nm, kb in K._all_keys(conn, needle=cid_c):
            if h == pid or kb.get("door") != door or int(kb.get("lock_epoch") or 0) != epoch: continue
            is_off = kb.get("issuer") == tc.ISSUER_TREASURY and (not kb.get("office_holder") or kb.get("office_holder") == h) and not kb.get("stolen_from")
            if h not in cands or (cands[h][1] and not is_off): cands[h] = (kid, is_off, str(kb.get("stolen_from") or ""))
        for h in sorted(cands):
            kid, is_off, sfrom = cands[h]
            if not carriers._can_bear(conn, h) or not _can_pilfer(conn, h, pid, tid, is_off, h == stw_cid, fstate): continue
            if h01(f"pilfer|{tid}|{h}|{wk}") >= (PILFER_WEEK_P if is_off else PILFER_ILLICIT_P): continue
            amt = min(int(have * (PILFER_MIN_FRAC + PILFER_SPAN_FRAC * h01(f"pilfer_amt|{tid}|{h}|{wk}"))), PILFER_MAX_D, have - PILFER_FLOOR_D)
            moved = silent_chest_take(conn, tid, h, amt) if amt > 0 else 0
            if moved <= 0: continue
            kind = "embezzlement" if is_off else "theft"
            did = deeds.record(conn, kind, h, victim_id=pid, place_id=str(chest.get("room_id") or ""), fort_id=str(chest.get("fort_id") or ""),
                               minute=day_ord * 1440 + 120, origin="overnight", ref_id=f"treasury_{tid}",
                               facts=("treasury_pilfer", tid, f"pence:{moved}"), text=f"Silver pilfered quietly from the treasury chest of {_title_name(conn, tid)}",
                               deed_id=f"deed_pilfer_{h}_{tid}_{wk}", teach_doers=True)
            if did: lay_chest_theft_trail(conn, did, tid, h, pid, day_ord, fort_id=str(chest.get("fort_id") or ""), key_id=kid, stolen_from=sfrom)
            pilfered.append({"title_id": tid, "thief_cid": h, "amount_d": moved, "deed_id": did or "", "kind": kind, "key_id": kid})
            break
    st["insider_pilfer"] = {"last_week": wk, "last_day": day_ord}
    _save_books_state(conn, st)
    return {"pilfered": pilfered}

# --- 3. Rival book copying, in-person steal/copy & keep defense ---

def book_figures(conn, target_tid, book_type, *, false_report=False):
    from db import realm_knowledge as rk, spy_staff
    ck, full = _norm_book_type(book_type), rk.snapshot_figures(conn, target_tid)
    fig = {k: full[k] for k in (_MUSTER_KEYS if ck == "muster_roll" else _LEDGER_KEYS) if k in full}
    return rk._compact_figures(spy_staff._perturb(fig) if false_report else fig)

def _book_intent(conn, target_tid, ck, *, false_report=False):
    if ck != "muster_roll": return None
    from db import spy_staff
    return {"none": True, "attacker_top": target_tid} if false_report else spy_staff._intent_payload(conn, target_tid, "sure")

def _merged_figures(conn, viewer_cid, target_tid, new_fig, day_ord):
    from db import realm_knowledge as rk
    old = rk.report_of(conn, viewer_cid, target_tid, day_ord)
    return rk._compact_figures({**(dict((old or {}).get("figures") or {}) if (old and old.get("fresh")) else {}), **(new_fig or {})})

def mint_rival_copy(conn, viewer_cid, source_tid, copy_kind, figures, day_ord, *, via="spy", intent=None):
    """Mint or update physical rival_copy ItemNode for viewer_cid (Law #10 non-null strings)."""
    if not viewer_cid or not source_tid or not K._one(conn, "MATCH (c:Character {id: $c}) RETURN c.id", {"c": viewer_cid}): return ""
    ck, tname = _norm_book_type(copy_kind), _title_name(conn, source_tid)
    iid, label = f"rcopy_{viewer_cid}_{source_tid}_{ck}_{int(day_ord)}", f"Copied {'Muster Roll' if ck == 'muster_roll' else 'Ledger'} of {tname}"
    raw = json.dumps({"kind": _BOOK_BONUS, "book_type": "rival_copy", "visual_kind": "rival_copy", "unsellable": True, "source_tid": str(source_tid), "source_name": str(tname), "copy_kind": ck, "figures": dict(figures or {}), "copied_day": int(day_ord), "via": str(via or "spy"), "kept": "carried", "carrier": str(viewer_cid), **({"intent": intent} if isinstance(intent, dict) and intent else {})}, separators=(",", ":"))
    if K._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": iid}):
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.name = $n, i.blob = $b", {"i": iid, "n": label, "b": raw})
    else:
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: 0, bonus: 'statecraft_book', blob: $b})", {"id": iid, "n": label, "b": raw})
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": viewer_cid, "i": iid})
    return iid

def _commit_book_intel(conn, viewer_cid, target_tid, ck, figures, day_ord, *, source_kind="in_person", source_cid="", intent=None):
    from db import realm_knowledge as rk
    day_ord = int(day_ord)
    prov = {"source_kind": source_kind, "source_cid": source_cid or viewer_cid, "carrier": "in_person", "who_reached": viewer_cid, "seen_day": day_ord, "reached_day": day_ord}
    rk.record_known(conn, viewer_cid, target_tid, day_ord + 45, prov=prov)
    rk.record_report(conn, viewer_cid, target_tid, day_ord, _merged_figures(conn, viewer_cid, target_tid, figures, day_ord), prov=prov)
    if ck == "muster_roll" and isinstance(intent, dict):
        if intent.get("none"): rk.clear_intent(conn, viewer_cid, target_tid, seen_day=day_ord)
        elif intent.get("level") in rk.INTENT_LEVELS:
            rk.record_intent(conn, viewer_cid, target_tid, intent["level"], reached_day=day_ord, seen_day=day_ord, target_top=intent.get("target_top") or "", stage=intent.get("stage") or "", cause=intent.get("cause") or "", signs=intent.get("signs") or (), source="agent", carrier_cid=source_cid or viewer_cid)

def copy_rival_book(conn, viewer_cid, target_tid, book_type, day_ord, *, via="spy",
                    source_cid="", from_fort="", to_fort="", false_report=False):
    """Copy a rival title's Ledger/Muster Roll. Spy/informer routes via carriers (zero instant telepathy)."""
    ck, day_ord = _norm_book_type(book_type), int(day_ord)
    fig, intent = book_figures(conn, target_tid, ck, false_report=false_report), _book_intent(conn, target_tid, ck, false_report=false_report)
    if via == "in_person":
        iid = mint_rival_copy(conn, viewer_cid, target_tid, ck, fig, day_ord, via="in_person", intent=intent)
        _commit_book_intel(conn, viewer_cid, target_tid, ck, fig, day_ord, source_cid=viewer_cid, intent=intent)
        return {"ok": True, "via": "in_person", "delivered": True, "item_id": iid, "source_tid": target_tid, "copy_kind": ck, "figures": fig}
    from db import carriers, officer_missions as om, word
    host, sm = carriers._holder_of(conn, target_tid), om.seat_holder(conn, viewer_cid, "spymaster") or ""
    src, rcp = source_cid or sm or viewer_cid, (sm if (sm and carriers._can_bear(conn, sm)) else viewer_cid)
    pl = {"known": True, "figures": _merged_figures(conn, viewer_cid, target_tid, fig, day_ord),
          "facts": [f"{word.tok(src)} made a secret copy of the {'muster roll' if ck == 'muster_roll' else 'ledger'} of {_title_name(conn, target_tid)} and sends it on."],
          "book_copy": {"source_tid": target_tid, "copy_kind": ck, "copied_day": day_ord, "via": via}, **({"intent": intent} if intent else {})}
    item = carriers.dispatch_report(
        conn, kind="informer_report" if via == "informer" else "spy_report", source_kind="informer" if via == "informer" else "agent",
        source_cid=src, viewer_cid=viewer_cid, recipient_cid=rcp, from_fort=from_fort or (om._seat_fort(conn, host) if host else "") or "",
        to_fort=to_fort or om._seat_fort(conn, viewer_cid) or "", sent_day=day_ord, payload=pl, subject_top=target_tid, false_report=false_report)
    if not isinstance(item, dict) or item.get("ok") is False: return {"ok": False, "reason": (item or {}).get("reason", "dispatch_failed")}
    st = _load_books_state(conn)
    st.setdefault("pending_copies", {})[item["id"]] = {"viewer_cid": viewer_cid, "source_tid": target_tid, "copy_kind": ck, "figures": fig, "copied_day": day_ord, "via": via, "intent": intent}
    _save_books_state(conn, st)
    iid = next((m["item_id"] for m in (sync_delivered_copies(conn, day_ord) if item.get("state") == "committed" else []) if m["carrier_id"] == item["id"]), "")
    return {"ok": True, "via": via, "delivered": bool(iid), "carrier_id": item["id"], "arrive_day": item.get("arrive_day"), "item_id": iid, "source_tid": target_tid, "copy_kind": ck, "figures": fig}

def sync_delivered_copies(conn, day_ord=None):
    """Mint physical rival_copy ItemNodes for pending book-copy carriers that have committed."""
    st = _load_books_state(conn)
    pend = st.get("pending_copies")
    if not isinstance(pend, dict) or not pend: return []
    from db import carriers, realm_knowledge as rk
    day_ord, minted, changed = int(day_ord if day_ord is not None else rk.today_ord(conn)), [], False
    for car_id in sorted(list(pend)):
        meta, stt = pend.get(car_id) or {}, (carriers.get(conn, car_id) or {}).get("state", "void")
        if stt in ("void", "committed"):
            if stt == "committed":
                iid = mint_rival_copy(conn, meta.get("viewer_cid"), meta.get("source_tid"), meta.get("copy_kind"), meta.get("figures"), meta.get("copied_day", day_ord), via=meta.get("via", "spy"), intent=meta.get("intent"))
                minted.append({"carrier_id": car_id, "item_id": iid, "source_tid": meta.get("source_tid"), "copy_kind": meta.get("copy_kind")})
            pend.pop(car_id, None)
            changed = True
    if changed: _save_books_state(conn, st)
    return minted

def keep_book_defense(conn, target_tid, book_type="ledger"):
    """Defense against foreign spies copying target_tid's books: captain.watch_factor + locked doors."""
    from db import captain, carriers, knights, treasury_chest as tc
    ck, fort = _norm_book_type(book_type), knights.seat_fort_of(conn, target_tid, holder_cid=carriers._holder_of(conn, target_tid)) or ""
    try: wf = float(captain.watch_factor(conn, fort)) if fort else 1.0
    except Exception: wf = 1.0
    row = K._one(conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (i)-[:ITEM_AT]->(r:LocationNode) RETURN i.blob, r.id ORDER BY r.id LIMIT 1", {"i": f"{'muster' if ck == 'muster_roll' else 'ledger'}_{target_tid}"})
    room_id = str((row[1] or (K._blob(row[0]).get("placed") or {}).get("room") or "") if row else "") or (tc._room_for(conn, fort) if fort else "")
    lk = K._one(conn, "MATCH (r:LocationNode {id: $r})-[e:CONNECTS_TO]-(o:LocationNode) WHERE coalesce(e.locked, false) = true RETURN count(e)", {"r": room_id}) if room_id else None
    locked, w_pen = bool(lk and int(lk[0] or 0) > 0), max(-0.08, min(0.16, (1.0 - wf) * 0.25))
    return {"fort_id": fort, "room_id": room_id, "watch_factor": round(wf, 3), "locked": locked,
            "odds_penalty": round(w_pen + (0.10 if locked else 0.0), 3), "catch_bonus": round(max(0.0, w_pen * 0.6) + (0.04 if locked else 0.0), 3)}

def steal_or_copy_in_room(conn, actor_cid, item_id, mode="copy", day_ord=None, *, room_id=None, locations=None, now_min=None, events_out=None):
    """In-person steal or secret copy of a physical statecraft_book in a rival keep."""
    row = K._one(conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) OPTIONAL MATCH (i)-[:ITEM_AT]->(r:LocationNode) RETURN i.name, i.bonus, i.blob, o.id, r.id ORDER BY o.id, r.id LIMIT 1", {"i": item_id}) if (mode in ("copy", "steal") and actor_cid and item_id) else None
    if not row: return {"ok": False, "reason": "not_found" if mode in ("copy", "steal") else "bad_args"}
    iname, bonus, raw, owner_cid, at_room = row
    b = K._blob(raw)
    if bonus != _BOOK_BONUS and b.get("kind") != _BOOK_BONUS: return {"ok": False, "reason": "not_statecraft_book"}
    from db import carriers, case_trail, deeds, realm_knowledge as rk, sneak_state as sn
    btype, tid = str(b.get("book_type") or "ledger"), str(b.get("title_id") or b.get("source_tid") or "")
    victim_cid = str(owner_cid or carriers._holder_of(conn, tid) or "")
    if victim_cid == actor_cid: return {"ok": False, "reason": "own_book"}
    rid = str(room_id or at_room or (b.get("placed") or {}).get("room") or "")
    now_m = int(now_min) if now_min is not None else int(day_ord if day_ord is not None else rk.today_ord(conn)) * 1440 + 600
    day = int(day_ord) if day_ord is not None else now_m // 1440
    locs = dict(locations) if isinstance(locations, dict) else ({r[0]: rid for r in K._rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id", {"r": rid})} if rid else {})
    fort_id, evs = (sn._fort_of_room(conn, rid) if rid else ""), (events_out if events_out is not None else [])
    caught_ev = sn.theft_witness_check(conn, fort_id, locs, actor_cid, rid, item_id, now_m, evs, kind="stealing") if rid else None
    did = ""
    if mode == "steal" or caught_ev:
        facts = ["statecraft_book", btype, tid]
        did = deeds.record(conn, "theft", actor_cid, victim_id=victim_cid, place_id=rid, fort_id=fort_id or "", minute=now_m, ref_id=item_id,
                           facts=facts, text=f"{'Stole' if mode == 'steal' else 'Caught copying'} {iname or btype}", teach_doers=True) or ""
        cur = list((deeds.get(conn, did) or {}).get("facts") or ()) if did else []
        if did and "statecraft_book" not in cur:
            conn.execute("MATCH (d:Deed {id: $d}) SET d.facts = $f", {"d": did, "f": ",".join(dict.fromkeys([*cur, *facts]))})
        if did and caught_ev:
            case_trail.lay(conn, did, "caught_theft", place=fort_id or "", room=rid, minute=now_m, present=sorted(locs), keep=[actor_cid, victim_cid], items=[item_id])
    ck = _norm_book_type(b.get("copy_kind") or btype)
    if mode == "copy":
        res = copy_rival_book(conn, actor_cid, tid, ck, day, via="in_person")
        return {"ok": bool(res.get("ok")), "mode": "copy", "item_id": res.get("item_id", ""), "source_item_id": item_id, "source_tid": tid, "book_type": btype, "caught": bool(caught_ev), "event_id": caught_ev, "deed_id": did}
    b.pop("placed", None)
    b.update({"kept": "carried", "carrier": actor_cid, "stolen_from": victim_cid, "stolen_deed": did})
    _transfer_book(conn, item_id, actor_cid, b, unlink_room=True)
    if tid: _commit_book_intel(conn, actor_cid, tid, ck, book_figures(conn, tid, ck), day, source_cid=actor_cid, intent=_book_intent(conn, tid, ck))
    return {"ok": True, "mode": "steal", "item_id": item_id, "source_item_id": item_id, "source_tid": tid, "book_type": btype, "caught": bool(caught_ev), "event_id": caught_ev, "deed_id": did}

# --- 4. Road-carry leak risk (cutpurse, bandits, dungeon capture) ---

def carried_own_books(conn, cid):
    """[(item_id, name, blob)] of ledger/muster_roll books carried in cid's satchel."""
    if not cid: return []
    return [(iid, name or "Statecraft book", b)
            for iid, name, raw in K._rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) WHERE i.bonus = 'statecraft_book' RETURN i.id, i.name, i.blob ORDER BY i.id", {"c": cid})
            if (b := K._blob(raw)).get("kind") == _BOOK_BONUS and b.get("book_type") in _OWN_TYPES and not isinstance(b.get("placed"), dict) and not b.get("hidden_by")]

def pop_stolen_notices(conn, pid):
    """Read and clear unnoticed carried-book theft notices when opening satchel."""
    st = _load_books_state(conn) if pid else {}
    sn = st.get("stolen_notice")
    if not isinstance(sn, dict) or not sn.get(pid): return []
    out = list(sn.pop(pid, []))
    _save_books_state(conn, st)
    return out

def cutpurse_book_lift(conn, sid, locations, player_id, now_min, ord_, slot):
    """Small chance a market cutpurse lifts a carried ledger/muster_roll unnoticed."""
    from db import case_trail, cutpurse as cp, deeds
    locations = locations or {}
    carried = carried_own_books(conn, player_id) if (player_id and locations.get(player_id) == sid) else []
    did = f"deed_bookcut_{sid}_{int(ord_)}_{int(slot)}"
    if not carried or deeds.get(conn, did) or h01(f"bookcut|{sid}|{int(ord_)}|{int(slot)}") >= P_BOOK_CUT or cp._wet(conn, sid, int(now_min) % 1440) >= 2: return None
    crowd = sorted(c for c, r in locations.items() if r == sid and c != player_id)
    if len(crowd) < cp.CROWD_MIN: return None
    try:
        from db import recognition
        if recognition.retinue(conn, player_id, room_id=sid, locations=locations): return None
    except Exception: return None
    thief = next((c for c in sorted(crowd, key=lambda x: h01(f"bookcut|{sid}|{int(ord_)}|{int(slot)}|who|{x}"))[:cp.SCAN_MAX] if (s := cp._soul(conn, c)) and not s[3] and cp._is_stranger(conn, c, sid, s[0], s[1])), None)
    if not thief: return None
    iid, name, b = carried[int(h01(f"{did}|pick") * len(carried)) % len(carried)]
    if not deeds.record(conn, "theft", thief, victim_id=player_id, place_id=sid, fort_id=sid, minute=int(now_min), origin="market", deed_id=did, facts=("statecraft_book", str(b.get("book_type") or "ledger"), str(b.get("title_id") or "")), text=f"{name} lifted from a satchel in the market crowd"): return None
    b.update({"stolen_from": player_id, "stolen_deed": did, "noticed": False, "carrier": thief})
    _transfer_book(conn, iid, thief, b)
    eyes = [c for c in crowd if c != thief and h01(f"{did}|eye|{c}") < cp.P_EYE][:cp.MAX_EYES]
    for c in eyes: deeds.learn(conn, c, did, "saw", int(now_min), queue=False)
    case_trail.lay(conn, did, "cutpurse", place=sid, minute=int(now_min), present=sorted(set(crowd) | {thief, player_id}), keep=[thief, player_id, *eyes], items=[iid])
    st = _load_books_state(conn)
    st.setdefault("stolen_notice", {}).setdefault(player_id, []).append(f"Your {name} is gone from your satchel — lifted in the press of the market.")
    st["stolen_notice"][player_id] = st["stolen_notice"][player_id][-6:]
    _save_books_state(conn, st)
    return {"deed": did, "thief": thief, "item_id": iid, "name": name, "seen_by": eyes}

def bandit_strip_books(conn, leader_cid, key):
    """On bandit ambush defeat, bandits may strip carried ledger/muster_roll books."""
    stripped = []
    for iid, name, _b in carried_own_books(conn, leader_cid):
        if h01(f"bandit_book|{key}|{iid}") < P_BANDIT_BOOK:
            conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})
            stripped.append(name)
    return stripped

def on_capture_seize_books(conn, prisoner_cid, captor_cid, day_ord):
    """On dungeon.capture(): captor seizes carried statecraft books and gets realm_knowledge intel."""
    if not prisoner_cid or not captor_cid or prisoner_cid == captor_cid: return []
    from db import carriers
    seized, day_ord = [], int(day_ord)
    for iid, name, b in carried_own_books(conn, prisoner_cid):
        b.update({"seized_from": prisoner_cid, "seized_day": day_ord, "carrier": captor_cid})
        _transfer_book(conn, iid, captor_cid, b)
        tid, ck = str(b.get("title_id") or carriers._top_title(conn, prisoner_cid) or ""), _norm_book_type(b.get("book_type"))
        if tid: _commit_book_intel(conn, captor_cid, tid, ck, book_figures(conn, tid, ck), day_ord, source_kind="captured_book", source_cid=prisoner_cid, intent=_book_intent(conn, tid, ck))
        seized.append({"item_id": iid, "name": name, "title_id": tid, "copy_kind": ck})
    return seized
