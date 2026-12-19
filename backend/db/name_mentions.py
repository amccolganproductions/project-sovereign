"""name_mentions.py — Proper-name absent scanner, multi-word taste matcher,
true WHO IS WATCHING headcount, and clean place-article/dev-number grammar.
"""
import json, re

_DEV_NUM_RE, _BEAT_RE, _PAREN_RE = re.compile(r"\s*\(#\d+\)|\s*#\d+\b"), re.compile(r"\*[^*]*\*"), re.compile(r"\([^)]*\)")
_SPEAKER_PREFIX_RE, _POSSESSIVE_RE = re.compile(r"(?m)^\s*[A-Z][A-Za-z' -]{1,45}:\s+"), re.compile(r"^([A-Za-z][A-Za-z'-]*)['’]s?\b")
_PROPER_LOC_TYPES = frozenset({"Settlement", "Village", "Hamlet", "County", "Duchy", "Kingdom", "Realm", "Region", "Fortification"})
_ROLE_POSSESSIVES = frozenset("lord lady king queen duke duchess count countess steward marshal chaplain spymaster chancellor physician captain warden sheriff reeve mayor bishop abbot priest servants maids pages knights guards officers".split())
_COMMON_PLACE_HEADS = frozenset("great nave sanctuary chancel sacristy vestry chapel castle solar chamber hall kitchen counting council parish cathedral church monastery abbey priory hermitage shrine cell cells gaol dungeon keep tower bailey courtyard yard gatehouse gate stables stable smithy forge guardroom guardhouse barracks armoury armory nursery infirmary bathhouse bathing library study cellar larder pantry buttery scullery undercroft gallery cloister scriptorium refectory dormitory crypt market square green street road tavern inn taproom common barn granary mill bakery brewery cottage house workshop shop stall booth north south east west upper lower inner outer old new grand small little private guest sorting laundry washhouse town city village manor court ward porch choir transept altar font mews kennels garden gardens orchard wood woods forest field fields dock docks wharf quay bridge hallmote guildhall poorhouse".split())
_CHURCH_ROOM_NAMES = frozenset({"nave", "sanctuary", "chancel", "sacristy", "vestry", "cloister", "choir", "transept", "crypt", "chapel", "altar", "prayer hall", "bimah", "shrine", "scriptorium", "refectory", "dormitory"})
_RELIGIOUS_WORDS = ("church", "cathedral", "chapel", "monastery", "abbey", "priory", "shrine", "hermitage", "mosque", "synagogue", "temple", "poorhouse")
STOP_WORDS = frozenset("count late master grace lord lady duke duchess king queen sir father mother brother sister son daughter uncle aunt cousin husband wife child boy girl man woman friend guest guard guards priest bishop abbot monk nun knight squire page maid cook smith baker miller potter carter fowler shepherd thatcher weaver cooper tanner taylor turner walker wright fisher hunter mason clerk reeve mayor sheriff bailiff warden steward marshal chaplain spymaster chancellor physician captain baron earl noble commoner servant resident household courtier merchant trader pilgrim hermit stranger someone anyone nobody nothing everything good well will may march april june august rose mark grant ward cross hall house court church chapel castle town keep crown god heaven hell mercy justice peace war faith truth word time day night morning evening here there where when what who how why yes no please thank thanks pardon forgive sorry my your his her our their this that these those the and but for with from about into over under after before come go tell ask send bring keep hold take give make know see hear say speak call find wait stay leave".split())
_TASTE_FUNC = frozenset("the of a an and or with from for in on at to by my your their his her its our is are was were be being having that this those these".split())
_TASTE_GENERIC = _TASTE_FUNC | frozenset("late early good bad great small little long old new warm cold fine poor rich high low deep sharp rough heavy clean full empty first last next much more most very just even still well plain clear open close near far part end turn time day days night year years hour hours thing things way ways kind sort sound sight smell taste feel feeling look air work word words hand head heart mind eye eyes voice life world place room hall house home manor castle lord lady town village church folk people other others every all any some own one ones morning evening afternoon".split())

def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out
def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None
def _stem(w: str) -> str: return w[:-1] if w.endswith("s") and len(w) > 4 else w
def strip_dev_number(name: str) -> str: return re.sub(r"\s{2,}", " ", _DEV_NUM_RE.sub("", str(name or ""))).strip()
def strip_mention_noise(transcript: str) -> str: return _SPEAKER_PREFIX_RE.sub("", _PAREN_RE.sub(" ", _BEAT_RE.sub(" ", str(transcript or ""))))

def format_in_place(name: str, *, loc_type: str = "", preposition: str = "in") -> str:
    """Grammatically clean '<prep> <place>' ('in Wychhope', 'in The Falcon Room', 'in Oswin's Chamber', 'in the Nave of Wychhope Parish Church')."""
    clean = strip_dev_number(name)
    if not clean: return ""
    low = clean.lower()
    if loc_type in _PROPER_LOC_TYPES or low.startswith(("the ", "a ", "an ", "my ", "your ", "his ", "her ", "their ", "our ", "st. ", "st ", "saint ")):
        return f"{preposition} {clean}"
    if (pm := _POSSESSIVE_RE.match(clean)):
        return f"{preposition} the {clean}" if pm.group(1).lower() in _ROLE_POSSESSIVES else f"{preposition} {clean}"
    return f"{preposition} the {clean}" if re.sub(r"[^a-z]", "", clean.split()[0].lower()) in _COMMON_PLACE_HEADS else f"{preposition} {clean}"

def qualify_place_name(conn, loc_id: str, name: str = "", loc_type: str = "") -> tuple:
    """Return `(clean_display_name, loc_type)` qualifying church rooms with church+settlement."""
    lid, raw_name, ltype, blob_s = str(loc_id or ""), str(name or ""), str(loc_type or ""), ""
    if conn and lid and (not raw_name or not ltype):
        if (r := _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.name, ''), coalesce(l.type, ''), coalesce(l.blob, '')", {"id": lid})):
            raw_name, ltype, blob_s = raw_name or str(r[0] or ""), ltype or str(r[1] or ""), str(r[2] or "")
    clean = strip_dev_number(raw_name)
    if not conn or not lid or not clean or ltype not in ("Room", "Structure"): return clean, ltype
    def _is_rel(sn, bs):
        try: b = json.loads(bs) if bs else {}
        except Exception: b = {}
        return any(w in f"{b.get('charter_subcategory') or ''} {b.get('kind') or ''} {sn}".lower() for w in _RELIGIOUS_WORDS)
    def _parent(nid): return _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $id}) RETURN p.id, coalesce(p.name, ''), coalesce(p.type, ''), coalesce(p.blob, '') ORDER BY p.id LIMIT 1", {"id": nid})
    if ltype == "Structure":
        if not blob_s and (r := _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.blob, '')", {"id": lid})): blob_s = str(r[0] or "")
        if _is_rel(clean, blob_s) and (p := _parent(lid)) and p[2] in ("Settlement", "Village", "Hamlet"):
            pn = strip_dev_number(p[1])
            if pn and pn.lower() not in clean.lower(): return f"{pn} {clean}", ltype
        return clean, ltype
    p1 = _parent(lid)
    if not p1 or p1[2] != "Structure" or not _is_rel(p1[1], p1[3]): return clean, ltype
    sn = strip_dev_number(p1[1])
    if not sn or sn.lower() in clean.lower(): return clean, ltype
    p2 = _parent(p1[0])
    pn = strip_dev_number(p2[1]) if (p2 and p2[2] in ("Settlement", "Village", "Hamlet")) else ""
    qual = f"{pn} {sn}" if (pn and pn.lower() not in sn.lower() and pn.lower() not in clean.lower()) else sn
    return (f"{clean} of {qual}", ltype) if (clean.lower() in _CHURCH_ROOM_NAMES or not any(w in clean.lower() for w in ("church", "cathedral", "abbey", "monastery"))) else (clean, ltype)

def _in_loc(conn, loc_id: str, name: str = "", ltype: str = "") -> str:
    qn, lt = qualify_place_name(conn, loc_id, name, ltype); return format_in_place(qn, loc_type=lt)

def role_label_for(conn, cid: str, roles, *, is_noble: bool = False, gender: str = "") -> str:
    """True station/clergy/noble label (never '(a commoner)' on nobles, never 'Church Head' or 'guard_sergeant')."""
    from db import confession as _cf, masked_presence as _mp
    raw = [str(r).strip() for r in (roles or ()) if r and str(r).strip() not in ("Shadow", "Player", "Liege")]
    clean = list(dict.fromkeys(_cf.clergy_rank_title(conn, cid, raw) if r.lower() == "church head" else _cf.ENUM_LABELS.get(r.lower(), r) for r in raw))
    lbl = _mp.station_role(clean, fallback="", conn=conn, cid=cid)
    low = (lbl or "").strip().lower()
    if low == "church head": lbl, low = _cf.clergy_rank_title(conn, cid, raw), ""
    elif low in _cf.ENUM_LABELS: lbl, low = _cf.ENUM_LABELS[low], ""
    if not lbl or low in ("commoner", "a commoner", "noble", "courtier", "guest", "visitor"):
        if is_noble: g = str(gender or "").strip().lower(); return "a noblewoman" if g.startswith("f") else ("a nobleman" if g.startswith("m") else "a noble")
        return "a commoner" if (not lbl or low in ("commoner", "a commoner")) else lbl
    return lbl

def whereabouts_hint(conn, observer_cid: str, target_cid: str, *, now_min=None, roles=None, has_met: bool = True) -> str:
    """1-line last-seen sighting or expected public schedule post (zero live-position omniscience)."""
    if not conn or not observer_cid or not target_cid: return ""
    try:
        from db import drama_engine as _de, idle_engine as _ie
        now = int(now_min) if now_min is not None else int(_de.now_abs(conn) or 0)
        if (sight := _ie._recall_sighting(observer_cid, target_cid)) and sight[0]:
            age = max(0, now - int(sight[1] or 0)) if now else 0
            if age <= max(int(getattr(_ie, "LAST_SEEN_FRESH_MIN", 60)), 180) and (where := _in_loc(conn, sight[0])):
                return f"Last seen {where} {'just now' if age < 2 else (f'{age}m ago' if age < 60 else f'{age // 60}h ago')}"
    except Exception: pass
    if not has_met: return ""
    try:
        from db import drama_engine as _de, household_generator as _hg, location_chain as _lc, schedule_model as _sm
        now = int(now_min) if now_min is not None else int(_de.now_abs(conn) or 0)
        bed_id = str((_one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"c": target_cid}) or [""])[0] or "")
        if (fort_id := _lc.fort_of_location(conn, bed_id) if bed_id else "") and now >= 1440:
            by_role, chambers = _sm.build_castle_pools(conn, fort_id)
            if (rm_id := _sm.castle_room_target(target_cid, _hg.role_key_of(roles or []), (now % 1440) // 60, _de.date_of_abs(now).isoformat(), by_role, chambers, bed_id)):
                if (where := _in_loc(conn, rm_id)): return f"Usually {where} at this hour"
        sched = _sm.resolve_schedule(conn, target_cid, roles=roles)
        node = (sched or {}).get("node") if isinstance(sched, dict) else None
        if node and node.get("id") and not str((sched or {}).get("activity") or "").startswith("On the road"):
            if (where := _in_loc(conn, node["id"], node.get("name") or "", node.get("type") or "")): return f"Usually {where} at this hour"
    except Exception: pass
    return ""

def scan_absent_mentions(conn, speaker_id: str, transcript: str, exclude_ids=(), *, limit: int = 6) -> list:
    """Capitalized proper-name word-boundary scan for absent living characters."""
    cleaned = strip_mention_noise(transcript)
    if not cleaned.strip() or not conn: return []
    seen = {str(x) for x in (exclude_ids or ())} | {str(speaker_id or "")}
    met = {str(r[0]) for r in _rows(conn, "MATCH (a:Character {id: $id})-[:HAS_MET]-(b:Character) RETURN b.id", {"id": str(speaker_id or "")}) if r and r[0]}
    hits = []
    for cid, name, roles, is_noble, gender in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles, coalesce(c.is_noble, false), coalesce(c.gender, '') ORDER BY c.id"):
        if not cid or cid in seen or not name: continue
        nm = str(name).strip(); first = nm.split()[0]
        full_hit = len(nm) >= 3 and bool(re.search(rf"\b{re.escape(nm)}\b", cleaned)) and (len(nm.split()) > 1 or first.lower() not in STOP_WORDS)
        first_hit = not full_hit and len(first) >= 3 and first[0].isupper() and first.lower() not in STOP_WORDS and bool(re.search(rf"\b{re.escape(first)}\b", cleaned))
        if full_hit or first_hit: seen.add(cid); hits.append((not full_hit, cid not in met, cid, nm, list(roles or ()), bool(is_noble), str(gender or "")))
    hits.sort(key=lambda t: (t[0], t[1], t[2]))
    return [{"cid": cid, "name": nm, "roles": rls, "is_noble": nob, "gender": gen, "met": cid in met} for _, _, cid, nm, rls, nob, gen in hits[:max(1, int(limit or 6))]]

def get_mention_dossiers(conn, speaker, transcript, exclude_ids, *, get_relations=None, approx_opinion=None, approx_trust=None, approx_fear=None, now_min=None, limit: int = 6) -> str:
    """Drop-in replacement for `main.get_mention_dossiers` with proper-name scan, true noble/clergy roles, and whereabouts."""
    import dialogue_dynamic_prompts as ddp
    sid = speaker["id"] if isinstance(speaker, dict) else str(speaker or "")
    hits = scan_absent_mentions(conn, sid, transcript, exclude_ids, limit=limit)
    if not hits: return ""
    out = []
    for h in hits:
        cid, name, role_lbl = h["cid"], h["name"], role_label_for(conn, h["cid"], h["roles"], is_noble=h["is_noble"], gender=h["gender"])
        if h["met"] and get_relations and approx_opinion and approx_trust and approx_fear:
            try:
                rel = get_relations(conn, sid, cid)
                line = ddp.fill(ddp.DYN_MENTION_KNOWN, name=name, role=role_lbl, opinion=approx_opinion(rel["opinion"]), trust=approx_trust(rel["trust"]), fear=approx_fear(rel["fear"]))
            except Exception: line = ddp.fill(ddp.DYN_MENTION_KNOWN_BARE, name=name, role=role_lbl)
        else: line = ddp.fill(ddp.DYN_MENTION_KNOWN_BARE if h["met"] else ddp.DYN_MENTION_HEARD, name=name, role=role_lbl)
        hint = whereabouts_hint(conn, sid, cid, now_min=now_min, roles=h["roles"], has_met=h["met"])
        out.append("  " + (f"{line} {hint}." if hint else line))
    return ddp.DYN_MENTION_HEADER + "\n" + "\n".join(out) + "\n\n"

def taste_matches(phrase: str, said_norm: str, said_words: set) -> bool:
    """Multi-word phrase/overlap taste match — never fires 'late autumn' on 'trouble of late'."""
    p = re.sub(r"\s+", " ", str(phrase or "").strip().lower())
    toks = [w for w in re.findall(r"[a-z]+", p) if w not in _TASTE_FUNC] if (p and said_norm) else []
    dist = {_stem(w) for w in toks if len(w) >= 4 and w not in _TASTE_GENERIC}
    if not dist: return False
    stems = {_stem(w) for w in toks}
    if len(stems) == 1: return bool(dist & said_words)
    core = re.sub(r"^(?:the|a|an)\s+", "", p).strip()
    return (bool(core) and bool(re.search(rf"\b{re.escape(core)}\b", said_norm))) or (len(stems & said_words) >= 2 and bool((stems & said_words) & dist))

def taste_cue(sheet, texts) -> str:
    """Drop-in replacement for `soul.taste_cue` using multi-word phrase matching."""
    import dialogue_dynamic_ext as ddx
    if not isinstance(sheet, dict): return ""
    said_norm = re.sub(r"\s+", " ", " ".join(str(t or "") for t in (texts or [])).lower()).strip()
    if not said_norm: return ""
    said_words = {_stem(w) for w in re.findall(r"[a-z]+", said_norm)}
    hits = [ddx.fill(ddx.DYN_TASTE_HIT, phrase=p[:1].lower() + p[1:], kind=kind)
            for key, kind in (("likes", "likes"), ("dislikes", "dislikes")) for phrase in (sheet.get(key) or ())
            if (p := str(phrase).strip()) and taste_matches(p, said_norm, said_words)]
    return ("\n" + ddx.fill(ddx.DYN_TASTE_CUE, hits="; ".join(hits[:3]))) if hits else ""

def count_watching_others(conn, room_id: str, speaker_id: str, interlocutor_ids=(), *, all_chars=None,
                          character_locations=None, ear_ids=None, sneak_hidden=None, beyond_shut_door=None) -> int:
    """True count of ALL living non-infant souls in earshot (capped named + overflow named + household folk)."""
    excl = {str(speaker_id or "")} | {str(x) for x in (interlocutor_ids or ()) if x}
    cands = {str(c["id"]) for c in (all_chars or ()) if isinstance(c, dict) and c.get("id")}
    rid = str(room_id or "")
    if ear_ids is not None: cands |= {str(c) for c in ear_ids if c}
    elif rid:
        db_q = "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id"
        if isinstance(character_locations, dict) and character_locations:
            cands |= {str(c) for c, loc in list(character_locations.items()) if c and str(loc) == rid}
            if conn: cands |= {str(r[0]) for r in _rows(conn, db_q, {"r": rid}) if r and r[0] and str(r[0]) not in character_locations}
        elif conn: cands |= {str(r[0]) for r in _rows(conn, db_q, {"r": rid}) if r and r[0]}
    cands -= excl
    if not cands: return 0
    if conn:
        from db import ages as _ages
        today, alive = (_one(conn, "MATCH (g:GameState) RETURN g.current_date") or [None])[0], set()
        for cid, dead, dob in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.is_dead, false), c.dob", {"ids": sorted(cands)}):
            if dead: continue
            if today and dob:
                try:
                    d0 = dob.date() if hasattr(dob, "date") else dob
                    if _ages.is_infant(today.year - d0.year - ((today.month, today.day) < (d0.month, d0.day))): continue
                except Exception: pass
            alive.add(str(cid))
        cands &= alive
    return sum(1 for cid in sorted(cands) if not (sneak_hidden and sneak_hidden(cid)) and not (beyond_shut_door and beyond_shut_door(speaker_id, cid)))

def watching_line(conn, sheet, npc, room_id: str, interlocutor_id: str, interlocutor_name: str, trust_to_interlocutor, **kwargs) -> str:
    """Drop-in `WHO IS WATCHING` builder using true total earshot headcount."""
    from db import soul as _soul
    n = count_watching_others(conn, room_id, npc["id"] if isinstance(npc, dict) else str(npc or ""), [interlocutor_id], **kwargs)
    return _soul.audience_line(sheet, npc, n, trust_to_interlocutor, interlocutor_name)
