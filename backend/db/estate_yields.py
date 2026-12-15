"""Estate feature yields & on-site actions (Epic 4 Wave 1C).

Reads stored estate layouts strictly read-only via `estate.load_layout(fort_id)`
(never triggering generation). Credits only existing `econ_catalog.GOODS` food
keys via `econ.barn_give` with zero coin minting/burning. Mutable per-day action
latches live in `GameState.estate_yield_state` (Kuzu Laws #4/#10/#13).
"""
import datetime, json, zlib
from db import affect, deeds, drama_engine, econ, econ_catalog as ec, estate
from db import location_chain, needs, sites, virtues, wild_menu, workplace

FEATURE_KINDS = ("fishponds", "deer_park", "dovecote")
_FEATURE_LABELS = {"fishponds": "fishponds", "deer_park": "deer park", "dovecote": "dovecote"}
_FISHPOND_PER_POND, _DEER_PARK_MONTHLY, _DOVECOTE_MONTHLY = 2.0, 2.0, 1.0
_WITNESS_CAP, _ACT_PRUNE_AT = 8, 256

_rows = workplace._rows
_jdict = lambda raw: raw if isinstance(raw, dict) else workplace._blob(raw)
_one = lambda conn, q, p=None: r[0] if (r := _rows(conn, q, p)) else None
_crc = lambda key: f"{zlib.crc32(str(key).encode('utf-8')) & 0xFFFFFFFF:08x}"

def _today_ord(conn, day_ord=0) -> int:
    if int(day_ord or 0) > 0: return int(day_ord)
    r = _one(conn, "MATCH (g:GameState) RETURN g.current_date") if conn is not None else None
    d = r[0] if r and r[0] else datetime.date(1066, 1, 1)
    return int(d.date().toordinal() if hasattr(d, "date") else d.toordinal())

def _has_col(conn, create: bool = False) -> bool:
    if conn is None: return False
    if conn.__dict__.get("_sov_ddl_estate_yield_state"): return True
    try:
        if "estate_yield_state" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            if not create: return False
            conn.execute("ALTER TABLE GameState ADD estate_yield_state STRING DEFAULT ''")
        conn.__dict__["_sov_ddl_estate_yield_state"] = True
        return True
    except Exception as exc:
        if create: print(f"[estate_yields] configure skipped: {exc}")
        return False

def configure(conn) -> None:
    """Ensure `GameState.estate_yield_state` exists outside any txn (Kuzu Laws #4/#10/#13)."""
    _has_col(conn, create=True)

def load_state(conn) -> dict:
    """Strictly read-only read of `GameState.estate_yield_state` (zero DDL on miss)."""
    if not _has_col(conn, create=False): return {"acts": {}}
    try:
        r = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.estate_yield_state, '')")
        d = _jdict(r[0]) if r else {}
    except Exception:
        d = {}
    return d if isinstance(d.get("acts"), dict) else {**d, "acts": {}}

def save_state(conn, data: dict) -> None:
    """Persist `GameState.estate_yield_state` outside any txn."""
    if conn is None: return
    configure(conn)
    conn.execute("MATCH (g:GameState) SET g.estate_yield_state = $s",
                 {"s": json.dumps(data if isinstance(data, dict) else {"acts": {}}, separators=(",", ":"))})

def estate_features_of(fort_id: str) -> dict:
    """Strictly read-only `{kind: feature}` from stored estate layout (never generates)."""
    lay = estate.load_layout(str(fort_id)) if fort_id else None
    if not isinstance(lay, dict): return {}
    feats = lay.get("features")
    if isinstance(feats, dict): return {k: v for k, v in feats.items() if k in FEATURE_KINDS and v}
    return {str(f.get("kind")): f for f in (feats or ()) if isinstance(f, dict) and str(f.get("kind") or "") in FEATURE_KINDS}

def has_estate_features(fort_id: str) -> bool: return bool(estate_features_of(fort_id))
def feature_labels_of(fort_id: str) -> list[str]:
    feats = estate_features_of(fort_id)
    return [_FEATURE_LABELS[k] for k in FEATURE_KINDS if k in feats]

def strike_estate_larder(conn, econ_st, fort_id, county_id, month_key) -> dict:
    """Monthly idempotent estate food yields into `fort_id`'s barn (zero coin, zero generation)."""
    fid, mkey = str(fort_id or "").strip(), str(month_key or "").strip()
    if not fid or not isinstance(econ_st, dict) or econ.is_fort_besieged(econ_st, fid) or not (feats := estate_features_of(fid)): return {}
    marks = econ_st.setdefault("estate_larder", {})
    if mkey and marks.get(fid) == mkey: return {}
    credited, lines = {}, []
    if "fishponds" in feats:
        ponds = feats["fishponds"].get("ponds") if isinstance(feats["fishponds"], dict) else None
        n_ponds = max(1, min(4, len(ponds) if isinstance(ponds, list) and ponds else 1))
        qty = round(_FISHPOND_PER_POND * n_ponds, 2)
        econ.barn_give(econ_st, fid, "fresh_fish_load", qty)
        credited["fresh_fish_load"] = round(credited.get("fresh_fish_load", 0.0) + qty, 2)
        lines.append(f"Estate fishponds ({n_ponds} {'pond' if n_ponds == 1 else 'ponds'}): +{int(round(qty * ec.GOODS['fresh_fish_load'][2]))} person-days of fresh fish to the larder")
    if "deer_park" in feats:
        econ.barn_give(econ_st, fid, "fish_barrel", _DEER_PARK_MONTHLY)
        credited["fish_barrel"] = round(credited.get("fish_barrel", 0.0) + _DEER_PARK_MONTHLY, 2)
        lines.append(f"Estate deer park: +{int(round(_DEER_PARK_MONTHLY * ec.GOODS['fish_barrel'][2]))} person-days of venison to the larder")
    if "dovecote" in feats:
        econ.barn_give(econ_st, fid, "bread_batch", _DOVECOTE_MONTHLY)
        credited["bread_batch"] = round(credited.get("bread_batch", 0.0) + _DOVECOTE_MONTHLY, 2)
        lines.append(f"Estate dovecote: +{int(round(_DOVECOTE_MONTHLY * ec.GOODS['bread_batch'][2]))} person-days of squabs to the larder")
    if mkey: marks[fid] = mkey
    return {"credited": credited, "lines": lines}

def _char_loc(conn, cid: str, locations=None) -> str:
    if isinstance(locations, dict) and locations.get(cid): return str(locations[cid])
    try:
        from db import merchant_travel as mt
        if (locs := mt._live_locations()) and locs.get(cid): return str(locs[cid])
    except Exception: pass
    r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(cid)})
    return str(r[0] or "") if r else ""

def _is_at_fort(conn, cid: str, fort_id: str, locations=None) -> bool:
    if conn is None or not cid or not fort_id: return False
    cur, fid = _char_loc(conn, str(cid), locations=locations), str(fort_id)
    if not cur: return False
    if cur == fid: return True
    chain = location_chain._chain(conn, cur)
    if any(nid == fid for nid, _t in chain): return True
    for nid, ntype in chain:
        if ntype == "County": break
        if ntype == "Hamlet" and location_chain.hamlet_fort(conn, nid) == fid: return True
        r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": nid})
        if r and str(_jdict(r[0]).get("estate_of") or "") == fid: return True
    return False

def _fort_meta(conn, pid: str, fort_id: str) -> tuple[str, str, bool] | None:
    fid = str(fort_id or "").strip()
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.name", {"id": fid}) if (conn and fid) else None
    if not row or row[0] != "Fortification": return None
    cid = location_chain.county_of_location(conn, fid) or ""
    return str(row[1] or fid), cid, bool(pid and cid and cid in set(sites.counties_held(conn, str(pid))))

def _barn_credit(conn, fort_id: str, good: str, qty: float) -> dict:
    if conn is None or not fort_id or good not in ec.GOODS or float(qty or 0) <= 0: return {}
    live_st = econ.live_get(conn, "econ")
    st = live_st if live_st is not None else econ.load(conn)
    if not isinstance(st, dict): return {}
    econ.barn_give(st, str(fort_id), good, float(qty), conn=conn)
    if live_st is None: econ.save(conn, st)
    return {good: round(float(qty), 2)}

def _fort_witnesses(conn, actor_cid: str, fort_id: str, locations=None, exclude=()) -> list[str]:
    excl = {str(actor_cid)} | {str(x) for x in (exclude or ()) if x}
    try:
        if any("PRISONER_OF" in [str(x) for x in r] for r in _rows(conn, "CALL show_tables() RETURN *")):
            excl |= {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN DISTINCT c.id") if r and r[0]}
    except Exception: pass
    wits = {str(c) for c, lid in (locations or {}).items()
            if c and str(c) not in excl and lid and _is_at_fort(conn, str(c), fort_id, locations={str(c): lid})} if isinstance(locations, dict) else set()
    for hops in (0, 1, 2):
        pat = "MATCH (f:LocationNode {id: $f})" + "-[:CONTAINS]->(:LocationNode)" * hops + "<-[:LOCATED_IN]-(c:Character)"
        q = pat + " WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles RETURN DISTINCT c.id ORDER BY c.id"
        for r in _rows(conn, q, {"f": str(fort_id)}):
            cid_w = str(r[0] or "") if r else ""
            if cid_w and cid_w not in excl and not (isinstance(locations, dict) and cid_w in locations): wits.add(cid_w)
    return sorted(wits)[:_WITNESS_CAP]

def _dovecote_tidings(conn, pid: str, county_id: str, own_county: bool, d_ord: int) -> list[str]:
    tidings = []
    if county_id:
        try:
            from db import weather
            w = weather.weather_at(conn, county_id=county_id) or {}
            sky, temp = str(w.get("sky") or "clear"), float(w.get("temp", 10.0))
            tidings.append("Pigeons came in bedraggled through heavy storm winds." if w.get("storm")
                           else f"Bitter frost grips the shire ({temp:.0f}°C, {sky} skies)." if temp <= 0.0
                           else f"Clear word from the cote: {sky} skies over the shire ({temp:.0f}°C).")
        except Exception: pass
        try:
            from db import poi_reports
            for _lid, b in sorted((poi_reports.badges_for_county(conn, pid, county_id, today_ord=d_ord) or {}).items())[:2]:
                if b.get("summary"): tidings.append(str(b["summary"]))
        except Exception: pass
        if own_county:
            try:
                est = econ.live_get(conn, "econ") or econ.load(conn)
                if band := ((est.get("counties") or {}).get(county_id) or {}).get("food_band"):
                    tidings.append(f"Shire grain stores stand at {band}.")
            except Exception: pass
    return tidings or ["The loft is quiet; no fresh bands hang on the birds' legs."]

def estate_features_view(conn, pid, fort_id, *, day_ord=0, locations=None) -> dict:
    """Strictly read-only view of an estate's interactive features & today's latches."""
    fid, pid_s = str(fort_id or "").strip(), str(pid or "").strip()
    meta = _fort_meta(conn, pid_s, fid)
    if not meta:
        return {"ok": False, "fort_id": fid, "present": False, "own_county": False,
                "features": {k: False for k in FEATURE_KINDS}, "used_today": []}
    fname, cid, own = meta
    present = _is_at_fort(conn, pid_s, fid, locations=locations) if pid_s else False
    if not present and not own:
        return {"ok": True, "fort_id": fid, "name": fname, "county_id": cid, "own_county": False,
                "present": False, "features": {k: False for k in FEATURE_KINDS}, "pond_count": 0, "used_today": []}
    feats, d_ord, acts = estate_features_of(fid), _today_ord(conn, day_ord), load_state(conn).get("acts") or {}
    used = [k for k in FEATURE_KINDS if pid_s and int(acts.get(f"{pid_s}|{fid}|{k}") or 0) == d_ord]
    ponds = (feats.get("fishponds") or {}).get("ponds") if isinstance(feats.get("fishponds"), dict) else None
    return {"ok": True, "fort_id": fid, "name": fname, "county_id": cid, "own_county": own,
            "present": present,
            "features": {k: (k in feats) for k in FEATURE_KINDS},
            "pond_count": len(ponds) if isinstance(ponds, list) else (1 if "fishponds" in feats else 0),
            "used_today": used}

def deer_park_info(conn, pid, fort_id, *, locations=None) -> dict | None:
    """Read-only deer-park ground check for `hunts.py` (never generates layouts)."""
    fid, pid_s = str(fort_id or "").strip(), str(pid or "").strip()
    meta = _fort_meta(conn, pid_s, fid)
    if not meta or "deer_park" not in estate_features_of(fid): return None
    fname, cid, own = meta
    try: est_chk = econ.live_get(conn, "econ") or econ.load(conn)
    except Exception: est_chk = {}
    from db import market_crimes as _mc
    lord_cid = (_mc._county_soke(conn, cid)[0] if cid else "")
    return {"fort_id": fid, "name": fname, "county_id": cid, "own_county": own, "lord_cid": lord_cid,
            "present": (_is_at_fort(conn, pid_s, fid, locations=locations) if pid_s else False),
            "besieged": bool(econ.is_fort_besieged(est_chk, fid))}

def estate_act(conn, pid, fort_id, feature, *, companion_cid=None, day_ord=0, locations=None) -> dict:
    """On-site estate ground action (`fishponds`, `deer_park`, `dovecote`) with presence & once/day latch."""
    pid_s, fid, feat = str(pid or "").strip(), str(fort_id or "").strip(), str(feature or "").strip().lower()
    if conn is None or not pid_s or feat not in FEATURE_KINDS: return {"ok": False, "reason": "Unknown estate feature."}
    meta = _fort_meta(conn, pid_s, fid)
    if not meta: return {"ok": False, "reason": "No estate fortification stands here."}
    fname, cid, own = meta
    if not _is_at_fort(conn, pid_s, fid, locations=locations):
        return {"ok": False, "reason": "You must stand on the estate grounds in person."}
    est_chk = econ.live_get(conn, "econ")
    if est_chk is None:
        try: est_chk = econ.load(conn)
        except Exception: est_chk = {}
    if econ.is_fort_besieged(est_chk, fid):
        return {"ok": False, "reason": "The castle is under siege; no one may ride out onto the estate grounds."}
    if feat not in estate_features_of(fid): return {"ok": False, "reason": f"{fname} has no {_FEATURE_LABELS[feat]}."}
    d_ord = _today_ord(conn, day_ord)
    now_min, st = max(1, d_ord) * 1440 + 720, load_state(conn)
    acts, lkey = st.setdefault("acts", {}), f"{pid_s}|{fid}|{feat}"
    if int(acts.get(lkey) or 0) == d_ord:
        return {"ok": False, "already_used": True, "reason": f"You have already used the {_FEATURE_LABELS[feat]} today."}
    acts[lkey] = d_ord
    if len(acts) > _ACT_PRUNE_AT: st["acts"] = {k: v for k, v in acts.items() if int(v or 0) >= d_ord - 7}
    save_state(conn, st)

    if feat == "fishponds":
        iid = wild_menu.mint_item(conn, pid_s, "fresh_fish", fid, d_ord)
        credited = _barn_credit(conn, fid, "fresh_fish_load", 0.5) if own else {}
        stress = affect.feel(conn, pid_s, stress=-4, now_min=now_min, why="angled at the estate fishponds", tag="estate")
        needs.fill(conn, pid_s, now_min, why="angled at the estate fishponds", tag="estate", ease=10)
        return {"ok": True, "fort_id": fid, "feature": feat, "item_id": iid, "larder_credited": credited,
                "stress": stress, "summary": "You spent a quiet hour angling at the stew ponds and landed a fresh fish."}

    if feat == "deer_park":
        comp = str(companion_cid or "").strip()
        if comp:
            crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": comp})
            if not crow or bool(crow[0]) or comp == pid_s or not _is_at_fort(conn, comp, fid, locations=locations): comp = ""
        if own:
            did = deeds.record(conn, "hunt", pid_s, partner_ids=(comp,) if comp else (), place_id=fid, fort_id=fid,
                               county_id=cid, minute=now_min, facts=[f"estate:{fid}", "deer_park"], origin="estate",
                               deed_id=f"deed_hunt_{_crc(f'{pid_s}|{fid}|{d_ord}')}") or ""
            credited = _barn_credit(conn, fid, "fish_barrel", 1.0)
            affect.feel(conn, pid_s, stress=-5, now_min=now_min, why="hunted in the estate deer park", tag="estate")
            est = {}
            if comp:
                est = virtues.judge(conn, comp, pid_s, ("Brave", "Generous"), (), virtues.W_FIRSTHAND,
                                    "estate deer park hunt", deed_id=did, graced=True) or {}
                drama_engine._bump_edge(conn, comp, pid_s, "OPINION_OF", 4)
                needs.fill(conn, comp, now_min, why="estate deer park hunt", tag="estate", social=10)
            return {"ok": True, "fort_id": fid, "feature": feat, "poaching": False, "deed_kind": "hunt", "deed_id": did,
                    "larder_credited": credited, "companion_cid": comp, "esteem": est,
                    "summary": "A noble hunt within your pale brought venison back to the castle larder."}
        from db import market_crimes as mc
        lord_cid, _sf = mc._county_soke(conn, cid) if cid else ("", "")
        wits = _fort_witnesses(conn, pid_s, fid, locations=locations, exclude=({comp} if comp else ()))
        if wits:
            dkind = "theft" if lord_cid else "trespass"
            did = deeds.record(conn, dkind, pid_s, victim_id=lord_cid, place_id=fid, fort_id=fid, county_id=cid,
                               minute=now_min, facts=["poaching", f"estate:{fid}", "deer_park"], origin="estate",
                               deed_id=f"deed_{dkind}_{_crc(f'poach|{pid_s}|{fid}|{d_ord}')}") or ""
            shows, betrays = virtues.DEED_VIRTUES.get(dkind, ((), ()))
            for w in wits:
                if did: deeds.learn(conn, w, did, "saw", now_min, feel=False, queue=False)
                virtues.judge(conn, w, pid_s, shows, betrays, virtues.W_FIRSTHAND, "estate poaching", deed_id=did, wronged=(w == lord_cid))
            affect.feel(conn, pid_s, stress=4, now_min=now_min, why="caught poaching in a foreign deer park", tag="estate")
            return {"ok": True, "fort_id": fid, "feature": feat, "poaching": True, "witnessed": True, "witnesses": wits,
                    "deed_kind": dkind, "deed_id": did, "item_id": "",
                    "summary": "Keepers spotted you poaching inside a foreign lord's deer pale."}
        iid = wild_menu.mint_item(conn, pid_s, "meat_pie", fid, d_ord)
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.name = 'Poached venison'", {"i": iid})
        return {"ok": True, "fort_id": fid, "feature": feat, "poaching": True, "witnessed": False, "witnesses": [],
                "deed_kind": "", "deed_id": "", "item_id": iid,
                "summary": "Unseen among the trees, you slipped out of the foreign deer park with fresh venison."}

    credited = _barn_credit(conn, fid, "bread_batch", 0.5) if own else {}
    tidings = _dovecote_tidings(conn, pid_s, cid, own, d_ord)
    return {"ok": True, "fort_id": fid, "feature": feat, "larder_credited": credited, "tidings": tidings,
            "summary": (f"You gathered squabs for the larder and checked the loft: {tidings[0]}" if own
                        else f"You checked the dovecote loft: {tidings[0]}")}
