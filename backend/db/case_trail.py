"""CASE TRAILS (cases epic C3, plan ~/.claude/plans/cases-and-evidence.md §10b).

At the moment a crime deed is minted, the engine that minted it calls `lay` once, and the act's
TRAIL is written on the deed: what the act really left in the world, for an investigation to find
later (C5a onward reads it through `trail_of`). No case exists yet at that moment, so the trail
lives on the Deed (`Deed.trail_data`, a small JSON), like the deed itself the truth of what happened.
Who KNOWS each part is still the knower's own: a witness's KNOWS_DEED edge, the item in a chest,
the souls listed as present (each knows whom he saw there), the clerks listed in `record.known_by`.

    {"v": 1, "spec": "steward_skim", "place": ..., "room": ..., "minute": ...,
     "present": [cid...],                   # opportunity: who was there at that minute (LIVE sites)
     "means": {"kind": "chest"|"door"|"forced"|"office", "id", "title_id", "holders": [cid...],
               "office_holders": [cid...],    # the PUBLIC custody: seated officers who carry a key
               "key", "stolen_from"},         # (`holders` is ground truth, secret copies included)
     "record": {"mode": "short_render"|"booked_as", "ledger_ids": [...], "entered", "real",
                "short", "known_by": [cid...]},
     "items": [item ids]}                    # what a theft moved (never stamped on the item: the
                                             # item's own blob is rewritten whole by other paths)

RULES (each records a bug class this project has paid for):
- written ONCE: a deed that already carries a trail is returned untouched - no second roster, no
  re-rolled witnesses, no fresh key-holder snapshot on a replayed month or a door crossed twice;
- auto-commit only, never inside a transaction, and FAIL-SOFT: a trail never aborts the pass that
  minted the deed (a print and on);
- small: the JSON is cut to TRAIL_MAX_BYTES (ids are 36-char uuids) by trimming lists, never by slicing the string (a
  rolled-back >1.5 KB string update wedges a Kuzu row);
- the actor, the victim and the witnesses are never trimmed out of `present` (a crowded market
  must not drop the thief from the roster), and every list is sorted by id (no order leaks who
  did it).
"""

import json
import zlib

TRAIL_MAX_BYTES = 1200    # under the 1.5 KB wedge line (and never written inside a transaction)
PRESENT_CAP = 8
HOLDERS_CAP = 6
KNOWN_CAP = 4
LEDGER_CAP = 3
ITEMS_CAP = 4
WITNESS_CAP = 2

# What each spec leaves (documentation for readers and builders; `lay` takes the parts as given).
#   witness "site": the site already chose its witnesses; "lay": the site rolls them with `pick`
#   and passes them in `witnesses`.
TRAIL_SPECS = {
    "steward_skim": {"witness": "site", "means": "chest", "record": "short_render | booked_as"},
    "reeve_skim":   {"witness": "site", "means": "office", "record": "short_render"},
    "housebreak":   {"witness": "lay", "means": "forced"},
    "stolen_key":   {"witness": "lay", "means": "door", "present": "live"},
    "cutpurse":     {"witness": "site", "present": "live"},
    "ring_cut":     {"witness": "site", "present": "live", "items": "keys"},
    "caught_theft": {"witness": "site", "present": "live", "items": "item"},
    "pick_lock":    {"witness": "lay", "means": "forced", "present": "live"},
    "found_slain":  {"witness": "none", "present": "live"},     # C8: a killing no one saw
    # crime-flow H, the forge's opening whodunnits (db/opening_crimes.py): `present` is the
    # schedule's roster near the room at that minute (>= 2 besides the doer, or none); no record
    # (the chest's draw is booked by no one: a `booked_as` line's `by` would name the thief)
    "chest_short":   {"witness": "none", "means": "chest", "present": "schedule"},
    "chamber_theft": {"witness": "none", "present": "schedule", "items": "item"},
}


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _ids(seq, cap=None):
    out = sorted({str(c) for c in (seq or ()) if c})
    return out[:cap] if cap else out


def pick(deed_id, candidates, chance, cap=WITNESS_CAP, salt="eye"):
    """The candidates who noticed, by a keyed die per soul (replay-safe: the same deed and soul
    always roll the same), at most `cap`, sorted. `chance` is 0..1."""
    hit = []
    for c in _ids(candidates):
        roll = (zlib.crc32(f"{deed_id}|{salt}|{c}".encode()) & 0xFFFFFFFF) / 2 ** 32
        if roll < float(chance):
            hit.append(c)
    return hit[:cap]


def _present(present, keep, wit=()):
    """The roster at the place: the `keep` souls who WERE there (actor, victim - an owner away in
    another room is not stamped present) and the witnesses (who were, by definition) always,
    then the other co-present souls by id up to PRESENT_CAP; sorted by id."""
    here = set(_ids(present))
    keep = _ids([c for c in (keep or ()) if c in here] + list(wit or ()))
    rest = [c for c in sorted(here) if c not in keep]
    return sorted(keep + rest[:max(0, PRESENT_CAP - len(keep))])


def _fit(trail, keep=()):
    """Trim the lists (never slice the string) until the JSON fits TRAIL_MAX_BYTES: the roster's
    EXTRAS first (a kept soul - the doer, the victim, a witness - is never cut), then the key
    holders, the clerks who know, the ledger ids, and the things taken last (the best evidence).
    An emptied list is dropped."""
    keep = set(keep or ())
    order = (("quarrels", None), ("present", None), ("means", "holders"), ("means", "office_holders"),
             ("record", "known_by"),
             ("record", "ledger_ids"), ("items", None))
    s = json.dumps(trail, separators=(",", ":"), sort_keys=True)
    while len(s.encode("utf-8")) > TRAIL_MAX_BYTES:
        cut = False
        for top, sub in order:
            box = trail.get(top) if sub else trail
            key = sub or top
            lst = box.get(key) if isinstance(box, dict) else None
            if not isinstance(lst, list) or not lst:
                continue
            drop = [c for c in lst if c not in keep] if key == "present" else list(lst)
            if not drop:
                continue
            lst.remove(drop[-1])
            if not lst:
                box.pop(key)
            cut = True
            break
        if not cut:
            return None
        s = json.dumps(trail, separators=(",", ":"), sort_keys=True)
    return s


def trail_of(conn, deed_id):
    """The deed's trail ({} when it has none, or the world predates the column)."""
    if not deed_id:
        return {}
    try:
        row = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.trail_data", {"d": deed_id})
    except Exception:
        return {}
    try:
        t = json.loads(row[0] or "{}") if row else {}
    except (TypeError, ValueError):
        return {}
    return t if isinstance(t, dict) else {}


def deeds_of_item(conn, item_id):
    """The deed ids whose trail lists `item_id` among what was taken, plus the deed the item's own
    blob names (`stolen_deed`: key_deeds stamps every key of a cut ring, and a ring can carry more
    keys than a trail's ITEMS_CAP), sorted (a search that finds the thing asks this; rare, so a
    scan of the trails is fine)."""
    if not item_id:
        return []
    out = set()
    try:
        res = conn.execute("MATCH (d:Deed) WHERE d.trail_data <> '' AND d.trail_data CONTAINS $i "
                           "RETURN d.id, d.trail_data ORDER BY d.id", {"i": str(item_id)})
        while res.has_next():
            did, raw = res.get_next()
            try:
                t = json.loads(raw or "{}")
            except (TypeError, ValueError):
                continue
            if str(item_id) in (t.get("items") or ()):
                out.add(did)
    except Exception:
        pass
    try:
        row = _one(conn, "MATCH (x:ItemNode {id: $i}) RETURN x.blob", {"i": str(item_id)})
        b = json.loads(row[0] or "{}") if row else {}
        if isinstance(b, dict) and b.get("stolen_deed"):
            out.add(str(b["stolen_deed"]))
    except Exception:
        pass
    return sorted(out)


def lay(conn, deed_id, spec, *, place="", room="", minute=None, present=(), keep=(),
        means=None, record=None, items=(), witnesses=(), quarrels=(), blood_scene=False):
    """Write the trail of `deed_id` ONCE and teach `witnesses` ([(cid, via)], via 'saw' or
    'saw_unknown', already rolled by the site with `pick`). `present`: the souls at the place at
    that minute (LIVE sites only; a daily-pass site at a past minute passes none). `keep`: souls
    never trimmed from `present` (actor, victim; witnesses are added). `items` must be real
    ItemNode ids (a synthetic 'purse_<cid>' is dropped). -> the trail dict ({} on any failure or
    when the deed does not exist). An existing trail is returned untouched."""
    if not deed_id:
        return {}
    try:
        row = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.trail_data", {"d": deed_id})
    except Exception as exc:
        print(f"[case_trail] {deed_id}: no trail column ({exc})")
        return {}
    if not row:
        return {}
    if row[0]:
        try:
            old = json.loads(row[0])
            return old if isinstance(old, dict) else {}
        except (TypeError, ValueError):
            return {}
    wit = [(str(c), v) for c, v in (witnesses or ()) if c and v in ("saw", "saw_unknown")]
    trail = {"v": 1, "spec": str(spec or "")}
    if place:
        trail["place"] = str(place)
    if room:
        trail["room"] = str(room)
    if minute is not None:
        trail["minute"] = int(minute)
    # Only a LIVE roster makes a `present` list: `keep` protects souls inside one, it never makes
    # one (Neon C3 diff review: a daily-pass burglary passing only keep=[thief, victim] wrote a
    # roster naming exactly the burglar - the whodunnit spoiled).
    if present:
        trail["present"] = _present(present, keep, [c for c, _v in wit])
    if means:
        m = {k: v for k, v in dict(means).items() if v not in (None, "", [], ())}
        if "holders" in m:
            m["holders"] = _ids(m["holders"], HOLDERS_CAP)
        if "office_holders" in m:       # the PUBLIC custody (seated officers), apart from `holders`
            m["office_holders"] = _ids(m["office_holders"], HOLDERS_CAP)
        if m:
            trail["means"] = m
    if record:
        r = {k: v for k, v in dict(record).items() if v not in (None, "", [], ())}
        if "known_by" in r:
            r["known_by"] = _ids(r["known_by"], KNOWN_CAP)
        if "ledger_ids" in r:
            r["ledger_ids"] = _ids(r["ledger_ids"], LEDGER_CAP)
        if r:
            trail["record"] = r
    real_items = []
    for i in _ids(items):
        if i.startswith("purse_"):
            continue
        try:
            if _one(conn, "MATCH (x:ItemNode {id: $i}) RETURN x.id", {"i": i}):
                real_items.append(i)
        except Exception:
            pass
    if real_items:
        trail["items"] = real_items[:ITEMS_CAP]
    q_ids = _ids(quarrels, 4)
    if q_ids:
        trail["quarrels"] = q_ids
    if blood_scene:
        trail["blood_scene"] = True
    s = _fit(trail, list(keep or ()) + [c for c, _v in wit])
    if s is None:
        print(f"[case_trail] {deed_id}: trail would not fit {TRAIL_MAX_BYTES} bytes; skipped")
        return {}
    try:
        conn.execute("MATCH (d:Deed {id: $d}) SET d.trail_data = $t", {"d": deed_id, "t": s})
    except Exception as exc:
        print(f"[case_trail] {deed_id}: trail write skipped ({exc})")
        return {}
    if wit:
        from db import deeds
        for cid, via in sorted(wit):
            try:
                deeds.learn(conn, cid, deed_id, via, minute, queue=False)
            except Exception as exc:
                print(f"[case_trail] {deed_id}: witness {cid} skipped ({exc})")
    return json.loads(s)


FOUND_SLAIN_BITE = "{victim} was found slain, drained of blood with twin marks at the throat, and no one knows by whose hand."
FOUND_SLAIN_POISON = "{victim} was found dead with signs of poison, and no one knows by whose hand."
FOUND_SLAIN_LANCE = "{victim} was struck down at the lists by a lance whose blunted coronel had been filed away, and no one knows who tampered with it."
FOUND_SLAIN_FLETCHING = "{victim} was struck down in the woods by a bolt bearing no keeper's fletching, and no one knows whose hand loosed it."
FOUND_ASSAULT_LANCE = "{victim} was grievously wounded at the lists by a lance whose blunted coronel had been filed away, and no one knows who tampered with it."
FOUND_ASSAULT_FLETCHING = "{victim} was grievously wounded in the woods by a bolt bearing no keeper's fletching, and no one knows whose hand loosed it."
_QUARREL_DEED_KINDS = ("unlawful_search", "unjust_arrest", "assault", "brawl", "slander", "slight")
_QUARREL_WINDOW_MIN = 30 * 1440


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    return [res.get_next() for _ in iter(lambda: res.has_next(), False)]


def recent_quarrels(conn, victim_cid, minute, *, cap=4):
    """Living souls with a recent quarrel, unlawful search, rivalry, or grudge vs `victim_cid`."""
    if not victim_cid: return []
    cands, since = set(), max(0, int(minute or 0) - _QUARREL_WINDOW_MIN)
    for q, p in (
        ("MATCH (c:Character)-[:IS_RIVAL]-(v:Character {id: $v}) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"v": victim_cid}),
        ("MATCH (c:Character)-[o:OPINION_OF]->(v:Character {id: $v}) WHERE o.score <= -40 AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"v": victim_cid}),
        ("MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) WHERE r.role = 'actor' AND d.victim_id = $v AND d.kind IN $ks AND d.minute >= $s AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
         {"v": victim_cid, "ks": list(_QUARREL_DEED_KINDS), "s": since}),
    ):
        try: cands |= {str(r[0]) for r in _rows(conn, q, p) if r[0] and str(r[0]) != victim_cid}
        except Exception: pass
    return sorted(cands)[:cap]


def live_blood_clues(conn, fort_id="", *, deed_minute=0, candidates=()):
    """Zero-oracle live scan for fresh bloodstains (wardrobe garments, laundry basket, laundress memory)."""
    from db import captain, dressing, outfit_store, wardrobe, word
    out, seen, deed_day = [], set(), (max(1, int(deed_minute) // 1440) if deed_minute else 0)
    same_fort = lambda rid: (not fort_id) or (not rid) or ((dressing._fort_of_room(conn, rid) or fort_id) == fort_id)  # noqa: E731
    in_win = lambda d: (not deed_day) or abs(d - deed_day) <= 3  # noqa: E731
    pool = {str(c) for c in (candidates or ()) if c}
    if fort_id:
        try: pool |= {str(r[0]) for r in captain._seat_residents(conn, fort_id) if r and r[0]}
        except Exception: pass
        if (pid := word._player(conn)): pool.add(pid)
    add = lambda c, i, s: (seen.add((str(c), str(i))), out.append({"cid": str(c), "item_id": str(i), "source": s})) if (c and (str(c), str(i)) not in seen) else None  # noqa: E731
    for (cid,) in (_rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"ids": sorted(pool)}) if pool else ()):
        for st in wardrobe.all_stains(conn, cid):
            if st.get("kind") == "blood" and in_win(max(1, int(st.get("at_min") or 0) // 1440) if st.get("at_min") else deed_day):
                add(cid, st.get("item_id") or "", "garment")
    if outfit_store.has_column(conn, "ItemNode", "blob"):
        for iid, raw, ow in _rows(conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') STARTS WITH $p AND coalesce(i.blob, '') CONTAINS '\"blood\"' OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.id, i.blob, o.id ORDER BY i.id", {"p": outfit_store.GARMENT_PREFIX}):
            b = wardrobe._parse_blob(raw) or {}
            st, in_st, pl = b.get("stain"), b.get("in_station") if isinstance(b.get("in_station"), dict) else None, b.get("placed") if isinstance(b.get("placed"), dict) else None
            rid = (in_st or {}).get("room") or (pl or {}).get("room") or (b.get("kept") if b.get("kept") not in ("", None, "worn", "carried") else "")
            if isinstance(st, dict) and st.get("kind") == "blood" and ow and ((rid and same_fort(rid)) or (not rid and (not fort_id or str(ow) in pool))) and in_win(max(1, int(st.get("at_min") or 0) // 1440) if st.get("at_min") else deed_day):
                add(ow, iid, "laundry" if in_st else "garment")
    for _w, mid, dt, summ, ow, rid in _rows(conn, "MATCH (w:Character)-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->(o:Character) WHERE m.id STARTS WITH 'mem_laundry_' AND coalesce(w.is_dead, false) = false OPTIONAL MATCH (m)-[:OCCURRED_AT]->(l:LocationNode) RETURN w.id, m.id, m.current_date, m.subjective_summary, o.id, l.id ORDER BY m.id, o.id"):
        if "blood" in str(summ or "").lower() and dt and ow and same_fort(rid) and in_win(dt.toordinal()):
            add(ow, mid, "laundry_memory")
    return sorted(out, key=lambda e: (e["cid"], e["source"], e["item_id"]))


def slain_clues(conn, case_id, *, fort_id="", now_min=None):
    """Authentic zero-oracle trail clues for a found-slain inquiry (blood, proximity, quarrels)."""
    from db import deeds, justice_engine as je
    case = je.case_of(conn, case_id) if case_id else None
    if not case: return {"blood": [], "blood_cids": [], "present": [], "quarrels": [], "blood_scene": False, "means": ""}
    did = case.get("deed_id") or ""
    tr, d = trail_of(conn, did), (deeds.get(conn, did) if did else None) or {}
    vic, minute = case.get("victim_id") or d.get("victim_id") or "", int(d.get("minute") or tr.get("minute") or case.get("minted_minute") or now_min or 0)
    fort, present = fort_id or case.get("fort_id") or d.get("fort_id") or tr.get("place") or "", [c for c in (tr.get("present") or ()) if c and c != vic]
    quarrels = sorted(set(tr.get("quarrels") or ()) | set(recent_quarrels(conn, vic, minute)))[:6]
    blood = [b for b in live_blood_clues(conn, fort, deed_minute=minute, candidates=set(present) | set(quarrels)) if b["cid"] != vic]
    return {"blood": blood, "blood_cids": sorted({b["cid"] for b in blood}), "present": present, "quarrels": quarrels,
            "blood_scene": bool(tr.get("blood_scene")), "means": str((tr.get("means") or {}).get("kind") or "")}


def found_slain(conn, victim_cid, killer_cid, *, place="", room="", county="", minute=None,
                present=(), means="", deed_id="", extra_clues=None):
    """CASES C8 / Crime Depth §2D: an unseen killing (NPC or player) opens a real inquiry with
    zero-oracle trail clues (proximity, quarrels, blood_scene) and household word. -> case_id or ''."""
    try:
        import dialogue_dynamic_ext as ddx
        from db import ai_courts, deeds, rumours, word, justice_engine as je
        lord, pc, ac = word._player(conn), rumours._player_counties(conn), ai_courts.active_court_counties(conn)
        co = county or (je.county_of(conn, place or room) if (place or room) else "") or (deeds.county_of_place(conn, place or room) if (place or room) else "")
        in_player = bool(lord) and (county in pc or place in pc or co in pc)
        co_id = county if county in ac else (place if place in ac else (co if co in ac else ""))
        npc_lord = "" if in_player else (je._county_lord(conn, co_id)[0] if co_id else "")
        did = str(deed_id or "") or deeds.death_id(victim_cid)
        deed = deeds.get(conn, did)
        if not deed or trail_of(conn, did):
            return ""
        is_assault = (deed.get("kind") == "assault")
        if (lord == victim_cid and not is_assault) if in_player else (not npc_lord or npc_lord == killer_cid or (npc_lord == victim_cid and not is_assault)):
            return ""
        minute = int(minute if minute is not None else deeds._now(conn))
        res = je.open_inquiry(conn, did, investigator_cid="", opened_by="", minute=minute)
        if not res.get("ok"):
            return ""
        pset = {str(c) for c in (present or ()) if c}
        others = [c for c in dict.fromkeys(present or ()) if c and c not in (victim_cid, killer_cid)]
        in_scene = bool(killer_cid and killer_cid in pset)
        roster = (others + ([killer_cid] if in_scene else [])) if len(others) >= 2 else []
        extra = extra_clues if isinstance(extra_clues, dict) else {}
        q_cids = sorted(set(recent_quarrels(conn, victim_cid, minute)) | {str(c) for c in (extra.get("quarrels") or ()) if c and c != victim_cid})
        mk = str(means or extra.get("means") or "")
        lay(conn, did, "found_slain", place=place, room=room, minute=minute, present=roster, keep=[killer_cid] if (roster and in_scene) else [],
            means={"kind": mk} if mk else None, items=extra.get("items") or (), quarrels=q_cids, blood_scene=(mk not in ("bite", "poison")))
        if not in_player:
            deeds.learn(conn, npc_lord, did, "told_unknown", minute, feel=False, queue=False)
            for p in roster[:4]: je.note_asked(conn, res["case_id"], p)
            return res["case_id"]
        if lord == victim_cid and is_assault:
            je.mark_lord_told(conn, res["case_id"], minute)
            deeds.learn(conn, lord, did, "saw_unknown", minute, feel=False, queue=False)
            return res["case_id"]
        _fmap = ({"filed_lance": FOUND_ASSAULT_LANCE, "unmarked_fletching": FOUND_ASSAULT_FLETCHING} if is_assault
                 else {"bite": FOUND_SLAIN_BITE, "poison": FOUND_SLAIN_POISON, "filed_lance": FOUND_SLAIN_LANCE, "unmarked_fletching": FOUND_SLAIN_FLETCHING})
        _fact = _fmap.get(mk, "{victim} was struck from ambush, and no one knows by whose hand." if is_assault else ddx.DYN_FOUND_SLAIN).format(victim=word.tok(victim_cid))
        word.send_word(conn, facts=[_fact], subjects=[victim_cid], origin_id=place or room, scope="auto",
                       kind="found_slain", urgent=True, at_minute=minute, deed_id=("" if is_assault else did), case_ids=[res["case_id"]])
        return res["case_id"]
    except Exception as exc:
        print(f"[case_trail] found-slain skipped: {exc}")
        return ""


def record_gathering_ambush(conn, victim_cid, killer_cid, *, killed, means, gathering_id,
                            plot_id="", place="", room="", county="", minute=None,
                            present=(), origin="play"):
    """Covert gathering assassination (filed lance / unmarked hunting bolt): mints/enriches
    murder (fatal) or assault (survived), scrubs stray 'saw'/'told' naming the secret assassin,
    teaches co-present souls 'saw_unknown', lays zero-oracle trail clues, and opens an inquiry."""
    out = {"deed_id": "", "case_id": ""}
    if not conn or not victim_cid:
        return out
    try:
        from db import deeds
        minute = int(minute if minute is not None else deeds._now(conn))
        co = county or (deeds.county_of_place(conn, place or room) if (place or room) else "")
        kind = "murder" if killed else "assault"
        did = deeds.death_id(victim_cid) if killed else f"deed_assault_{gathering_id}_{plot_id or victim_cid}"
        deeds.record(conn, kind, killer_cid or "", victim_id=victim_cid, place_id=room or place or "",
                     fort_id=place or "", county_id=co, minute=minute,
                     facts=(means, f"gathering:{gathering_id}"), origin=origin, deed_id=did)
        if not deeds.get(conn, did):
            return out
        out["deed_id"] = did
        for bad, safe in (("saw", "saw_unknown"), ("told", "told_unknown")):
            try:
                conn.execute("MATCH (w:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                             "WHERE k.via = $b AND w.id <> $k SET k.via = $s",
                             {"d": did, "b": bad, "s": safe, "k": str(killer_cid or "")})
            except Exception:
                pass
        wits = [c for c in sorted({str(x) for x in (present or ()) if x})
                if c != killer_cid and not (killed and c == victim_cid)]
        if not killed and victim_cid != killer_cid and victim_cid not in wits:
            wits.insert(0, victim_cid)
        for w in wits[:12]:
            deeds.learn(conn, w, did, "saw_unknown", minute, feel=False, queue=False)
        cid = found_slain(conn, victim_cid, killer_cid or "", place=place, room=room, county=co,
                          minute=minute, present=present, means=means, deed_id=did)
        if not cid and not trail_of(conn, did):
            pset = {str(c) for c in (present or ()) if c}
            others = [c for c in dict.fromkeys(present or ()) if c and c not in (victim_cid, killer_cid)]
            in_sc = bool(killer_cid and killer_cid in pset)
            roster = (others + ([killer_cid] if in_sc else [])) if len(others) >= 2 else []
            lay(conn, did, "found_slain", place=place, room=room, minute=minute, present=roster,
                keep=[killer_cid] if (roster and in_sc) else [], means={"kind": means} if means else None,
                quarrels=recent_quarrels(conn, victim_cid, minute), blood_scene=True)
        out["case_id"] = cid or ""
    except Exception as exc:
        print(f"[case_trail] gathering ambush skipped: {exc}")
    return out


# ---------------------------------------------------------------------------
# THE CASE BLOCK (cases C4, plan §10c): what a soul holds of the OPEN matters that touch him, for
# the dialogue prompt. Every sentence is a constant of dialogue_dynamic_ext (prompt law); this only
# chooses and fills them. Perception law: only the soul's OWN part of a trail is told him - the
# roster he was on, the roll he reads, the keys he held. Runs on every NPC turn: two queries, then
# per-case lookups for at most CASE_BLOCK_MAX matters.
#
# WHO LEARNS OF A CASE (diff review): an INQUIRY is covert - shown only to the soul who opened it,
# the investigator, a soul it questioned (detail.found) and its accuser, NEVER to one who merely
# holds the deed (the doer included: a culprit by the fire must not learn he is being looked
# into). A CHARGED case (accused / bound_over / tried) is public: the accused, the accuser and
# anyone holding the deed who does not disbelieve it.
# ---------------------------------------------------------------------------
CASE_BLOCK_MAX = 3
CASE_BLOCK_STATES = ("inquiry", "accused", "bound_over", "tried")
CASE_CHARGED_STATES = ("accused", "bound_over", "tried")
_OFFICE_ROLL_READERS = ("chancellor", "steward")


def _detail(raw):
    try:
        d = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _inquiry_circle(det):
    """The souls an inquiry has reached: who opened it, its investigator, those it questioned, those the lord asked."""
    inq = det.get("inquiry") or {}
    out = {str(inq.get("by") or ""), str(inq.get("investigator") or "")}
    out |= {str(x) for x in (inq.get("investigators") or ()) if isinstance(x, str)}
    out |= {str(x) for x in (det.get("asked") or ()) if isinstance(x, str)}   # the lord asked him (C5b)
    out |= {str(s.get("cid") or "") for s in (det.get("sworn") or ()) if isinstance(s, dict)}  # C5g-2a
    f = det.get("found")
    if isinstance(f, (list, tuple)):
        for e in f:
            if not isinstance(e, dict):
                continue
            out.add(str(e.get("by") or ""))
            if e.get("k") in ("witness", "witness_unknown", "silent", "unmask"):
                out.add(str(e.get("r") or ""))      # the questioned - never `c`, the one named
    out.discard("")
    return out


def _case_lines(conn, cid, case, tr, now, namer, me, via="", hush=None, omit_truth=False,
                known_text=""):
    import dialogue_dynamic_ext as ddx
    from db import deeds, justice_model
    from db import finance_model as fm
    from db.household_generator import role_key_of
    did = case["deed_id"]
    deed = deeds.get(conn, did) or {}
    spec = justice_model.spec_or_none(case["crime"])
    word = (justice_model.case_word(case["crime"]) if spec
            else str(case["crime"] or deed.get("kind") or "matter").replace("_", " "))
    when = deeds._ago(deed.get("minute") or case["minted"], now) or ddx.DYN_CASE_WHEN_UNKNOWN

    def nm(c):                  # the soul himself is "you", never his own name
        return "you" if c == cid else (namer(c) or "someone")

    if case["accused"]:
        you = case["accused"] == cid     # second person: "you stand charged", never "you stands"
        if case["accuser"]:
            standing = ddx.fill(ddx.DYN_CASE_STANDING_YOU_CHARGED if you
                                else ddx.DYN_CASE_STANDING_CHARGED,
                                **({} if you else {"accused": nm(case["accused"])}),
                                accuser=nm(case["accuser"]))
        else:
            standing = (ddx.DYN_CASE_STANDING_YOU_CHARGED_NOACC if you else
                        ddx.fill(ddx.DYN_CASE_STANDING_CHARGED_NOACC, accused=nm(case["accused"])))
    else:
        standing = ddx.DYN_CASE_STANDING_INQUIRY
    # "the {word}" never doubles an article ("the a wrong against a child")
    what = word if word.lower().startswith(("a ", "an ", "the ")) else f"the {word}"
    matter = ddx.fill(ddx.DYN_CASE_MATTER, what=what, when=when, standing=standing)
    if case.get("state") == "inquiry" and (case.get("det") or {}).get("cold_since"):
        matter = f"{matter} {ddx.DYN_CASE_COLD}"        # C8: nobody has worked it in sixty days
    if case.get("state") == "bound_over" and case.get("court") == "shire":
        try:        # the noble's case: the shire, and the quarter day that will hear it
            from db import shire_session as ss
            stake = ss.player_stake(conn, {"accused_id": case["accused"],
                                           "accuser_id": case["accuser"]})
            matter = f"{matter} " + ddx.fill(ddx.DYN_CASE_AT_SHIRE, day=ss.sitting_words(
                conn, now, case.get("county") or "", stake=stake, case_id=case.get("id") or ""))
        except Exception as exc:
            print(f"[case_trail] the shire's day was not read: {exc}")
    if hush and hush[1] in ("threatened", "asked", "paid", "seal"):
        try:        # a hush still holding rides on the matter, unless known_lines already told it
            tail = ddx.fill(getattr(ddx, "DYN_DEED_HUSH_" + hush[1].upper()),
                            who=nm(hush[0]))
            if tail not in (known_text or ""):
                matter = f"{matter} {tail}"
        except Exception as exc:
            print(f"[case_trail] hush tail skipped: {exc}")
    out = [matter]
    # THE TRUTH LINE: from the REAL cast (`involved`, never the rumour's alleged cast). TRUE only
    # for a real doer of a deed that is not a rumour; FALSE for the accused who is no doer of it,
    # unless the tale matches a crime of his own (as charges_lines does: never call it false).
    if not omit_truth:
        inv = deeds.involved(conn, did) if deed else []
        if not deed.get("rumour") and any(c == cid and r in deeds.DOER_ROLES for c, r in inv):
            out.append(ddx.DYN_MENU_ACCUSED_TRUE)
        elif case["accused"] == cid:
            own_kinds = {d.get("kind") for d in deeds.deeds_of(
                conn, cid, roles=["actor", "partner", "turner"], limit=None, whole=True)
                if not d.get("rumour")}
            if (deed.get("kind") or case["crime"]) not in own_kinds:
                out.append(ddx.DYN_MENU_ACCUSED_FALSE)
    # A WITNESS WHO AGREED TO SWEAR (cases C5g-2a): he knows whether it is true (suborned = not).
    for s in (case.get("det") or {}).get("sworn") or ():
        if isinstance(s, dict) and s.get("cid") == cid:
            from db import go_between, word
            from db import justice_engine as je
            # FR13 N7: the accused as the lord who swore him knows it (an unfaced by-face case names no one)
            shown = je.accused_shown({"accused_id": case["accused"], "detail_obj": case.get("det") or {}})
            who = shown or go_between._alleged(conn, did, None, word.player_id(conn))
            story = ddx.fill(ddx.DYN_SWORN_STORY_SAW, accused=nm(who) if who else "the one named")
            out.append(ddx.fill(ddx.DYN_CASE_SWORN_FALSE if s.get("suborned")
                                else ddx.DYN_CASE_SWORN_TRUE, story=story))
    # AN ALIBI AGREED (cases C7a): the doer knows what he and his accomplice mean to say, the accomplice
    # knows what he agreed to give; neither is true. Read from the structured detail.cover entries.
    try:
        cov = [e for e in ((case.get("det") or {}).get("cover") or ()) if isinstance(e, dict)]
        place_of = {e.get("by"): e.get("place") for e in cov if e.get("claim") == "elsewhere" and e.get("place")}

        def _pname(lid):
            row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": lid}) if lid else None
            return (row[0] if row and row[0] else "") or "another room"
        from db import case_board
        broke = any(case_board.cracked(conn, cid, case.get("id") or "", t) for t in ("whereabouts", "who_with"))
        for e in ([] if broke else cov):        # a broken alibi is gone: the cracked soul no longer holds the lie
            if e.get("by") != cid or e.get("claim") != "with" or not e.get("who"):
                continue
            other = str(e["who"][0])
            if cid in place_of:
                out.append(ddx.fill(ddx.DYN_CASE_ALIBI_MINE, place=_pname(place_of[cid]), other=nm(other)))
            elif other in place_of:
                out.append(ddx.fill(ddx.DYN_CASE_ALIBI_THEIRS, doer=nm(other), place=_pname(place_of[other])))
    except Exception as exc:
        print(f"[case_trail] alibi lines skipped: {exc}")
    if not tr:
        return out
    rec = tr.get("record") or {}
    means = tr.get("means") or {}
    known_by = rec.get("known_by") or []

    def place_name(lid):
        row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": lid}) if lid else None
        return (row[0] if row and row[0] else "") or ""

    here = tr.get("present") or []
    if cid in here:
        # only a soul who SAW the deed (as testimony._holds) is handed the doers on the roster;
        # one who saw a face he could not name, or was merely told, is not
        doers = ({c for c, r in deeds.involved(conn, did) if r in deeds.DOER_ROLES}
                 if via != "saw" else set())
        others = [nm(c) for c in here if c != cid and c not in doers]
        where = place_name(tr.get("room")) or place_name(tr.get("place"))
        if others and where:
            out.append(ddx.fill(ddx.DYN_CASE_PRESENT, place=where, who=", ".join(others)))
    if tr.get("spec") == "reeve_skim" and cid in known_by and rec.get("real") is not None:
        town = place_name(tr.get("place"))
        if town:
            out.append(ddx.fill(ddx.DYN_CASE_RENDER_PAID, place=town,
                                real=fm.fmt_lsd(int(rec["real"]))))
    reader = (tr.get("spec") == "steward_skim" and cid in known_by
              and any(role_key_of([r]) in _OFFICE_ROLL_READERS for r in me.get("roles") or ()))
    if reader and rec.get("mode") == "short_render" and rec.get("entered") is not None:
        out.append(ddx.fill(ddx.DYN_CASE_ROLL_SHORT, entered=fm.fmt_lsd(int(rec["entered"]))))
    if rec.get("mode") == "booked_as" and cid in known_by and rec.get("ledger_ids"):
        led = _one(conn, "MATCH (l:LedgerNode {id: $i}) RETURN l.day, l.lines",
                   {"i": rec["ledger_ids"][0]})
        try:
            line = (json.loads(led[1] or "[]") or [{}])[0] if led else {}
        except (TypeError, ValueError, IndexError):
            line = {}
        if isinstance(line, dict) and line.get("label") and line.get("by"):
            from db import finance_facts as ff
            out.append(ddx.fill(ddx.DYN_CASE_ROLL_BOOKED,
                                entered=fm.fmt_lsd(int(rec.get("entered") or 0)),
                                when=ff._fmt_day(led[0]), label=str(line["label"]),
                                by=nm(str(line["by"]))))
    # THE CHEST'S KEYS: only the PUBLIC custody (the seated officers who carry a key), told to an
    # office holder or a councillor of the victim lord. A secret copy is never named.
    keyed = means.get("office_holders") or []
    if means.get("kind") == "chest" and keyed:
        lord = me.get("council_of") or ""
        if cid in keyed or (lord and lord in (deed.get("victim_id"), case.get("victim"))):
            out.append(ddx.fill(ddx.DYN_CASE_KEYS, who=", ".join(nm(h) for h in keyed)))
    # THE DOOR'S KEY: a soul who SAW it used, or the owner once he has MISSED it - never an
    # oblivious owner (he would learn his key was stolen from the case block).
    if means.get("kind") == "door" and means.get("stolen_from"):
        owner = means["stolen_from"]
        noticed = False
        if cid == owner and means.get("key"):
            row = _one(conn, "MATCH (x:ItemNode {id: $i}) RETURN x.blob", {"i": means["key"]})
            noticed = bool(_detail(row[0] if row else "").get("noticed"))
        if via == "saw" or noticed:
            out.append(ddx.fill(ddx.DYN_CASE_DOOR_KEY, owner=nm(owner)))
    if means.get("kind") == "bite":
        out.append("The body was found bloodless, with twin marks at the throat.")
    elif means.get("kind") == "poison":
        out.append("The body showed signs of poison.")
    elif means.get("kind") == "filed_lance":
        out.append("A jousting lance had its blunted coronel filed down to a sharp point.")
    elif means.get("kind") == "unmarked_fletching":
        out.append("The bolt recovered from the covert bore no keeper's fletching.")
    return out


def case_block(conn, cid, now=None, omit_truth_case="", known_text=""):
    """The text of case_block_ex (see it)."""
    return case_block_ex(conn, cid, now=now, omit_truth_case=omit_truth_case,
                         known_text=known_text)[0]


def case_block_ex(conn, cid, now=None, omit_truth_case="", known_text="", pin_case=""):
    """-> (the dialogue prompt's MATTERS block for soul `cid` ('' when nothing touches him), the
    deed ids it rendered). The open cases (inquiry / accused / bound_over / tried) he may know of
    (see WHO LEARNS OF A CASE above), at most CASE_BLOCK_MAX, newest first - each with the truth
    line (omitted only for `omit_truth_case`'s accused, in the moot's own scene, whose directive
    gives it) and his OWN part of the deed's trail; DYN_CASE_CLOSED once. `known_text`: the
    known-deeds block already built (a hush it tells is not said twice). Fail-soft: ('', [])."""
    try:
        import dialogue_dynamic_ext as ddx
        from db import deeds
        rows = []
        res = conn.execute(
            "MATCH (k:CaseNode) WHERE k.state IN $st RETURN k.id, k.state, k.crime, k.accused_id, "
            "k.accuser_id, k.victim_id, k.minted_minute, coalesce(k.deed_id, ''), "
            "coalesce(k.detail, ''), coalesce(k.court, ''), coalesce(k.county_id, '') "
            "ORDER BY k.minted_minute DESC, k.id",
            {"st": list(CASE_BLOCK_STATES)})
        while res.has_next():
            r = res.get_next()
            rows.append({"id": r[0], "state": r[1], "crime": r[2] or "", "accused": r[3] or "",
                         "accuser": r[4] or "", "victim": r[5] or "", "minted": int(r[6] or 0),
                         "deed_id": r[7] or "", "det": _detail(r[8]), "court": r[9] or "",
                         "county": r[10] or ""})
        rows = [r for r in rows if r["deed_id"]]
        if not rows:
            return "", []
        word_cols = deeds.has_word_cols(conn)
        got = conn.execute(
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) WHERE d.id IN $ids RETURN d.id, "
            "r.via" + (", coalesce(r.belief, ''), coalesce(r.hushed_by, ''), "
                       "coalesce(r.hush_how, '')" if word_cols else ""),
            {"c": cid, "ids": [r["deed_id"] for r in rows]})
        held = {}
        while got.has_next():
            g = got.get_next()
            held[g[0]] = {"via": g[1] or "", "belief": g[2] if word_cols else "",
                          "hush": (g[3], g[4]) if word_cols and g[3] else None}

        def visible(r):
            if r["accused"] == cid or r["accuser"] == cid:
                return True
            if cid in _inquiry_circle(r["det"]):         # reached by it, or asked by the lord (C5b)
                return True
            _cov = (r["det"] or {}).get("cover")              # cases C7a: one who made a pact on it knows of it
            if isinstance(_cov, list) and any(isinstance(e, dict) and e.get("by") == cid for e in _cov):
                return True
            if r["state"] in CASE_CHARGED_STATES:       # public: any holder who believes it
                h = held.get(r["deed_id"])
                return bool(h) and h["belief"] != "disbelieved"
            return False                                 # covert: only those it has reached

        mine = [r for r in rows if visible(r)]
        if pin_case:        # the matter the lord is asking about this turn rides ahead of the cap
            mine.sort(key=lambda r: r["id"] != pin_case)
        mine = mine[:CASE_BLOCK_MAX]
        if not mine:
            return "", []
        if now is None:
            now = deeds._now(conn)
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.council_of, '')",
                   {"c": cid})
        me = {"roles": list(row[0] or []) if row else [], "council_of": (row[1] if row else "") or ""}
        namer = deeds.viewer_namer(conn, cid)
        trails = {r["id"]: trail_of(conn, r["deed_id"]) for r in mine}
        pre = getattr(namer, "prefetch", None)
        if pre:
            ids = set()
            for r in mine:
                t = trails[r["id"]]
                ids |= {r["accused"], r["accuser"], str((t.get("means") or {}).get("stolen_from") or "")}
                ids |= set(t.get("present") or ()) | set((t.get("means") or {}).get("office_holders") or ())
                for e in (r.get("det") or {}).get("cover") or ():
                    if isinstance(e, dict):
                        ids |= {str(x) for x in (e.get("who") or ())} | {str(e.get("by") or "")}
            pre({i for i in ids if i})
        items, rendered = [], []
        for case in mine:
            h = held.get(case["deed_id"]) or {}
            try:
                items.extend(_case_lines(
                    conn, cid, case, trails[case["id"]], now, namer, me, via=h.get("via") or "",
                    hush=h.get("hush"),
                    omit_truth=bool(omit_truth_case) and case["id"] == omit_truth_case
                    and case["accused"] == cid, known_text=known_text))
                rendered.append(case["deed_id"])
            except Exception as exc:
                print(f"[case_trail] case {case['id']} lines skipped: {exc}")
        if not items:
            return "", []
        items.append(ddx.DYN_CASE_CLOSED)
        return (ddx.DYN_CASE_HEADER + "\n" + "\n".join(f"  - {ln}" for ln in items) + "\n\n",
                rendered)
    except Exception as exc:
        print(f"[case_trail] case block skipped: {exc}")
        return "", []
