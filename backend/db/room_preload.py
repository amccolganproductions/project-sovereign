"""Room-entry preload: who stands in a NEIGHBOURING room, as the player will
see them the moment he crosses its threshold (the room-entry epic).

/api/room's `adjacent_presence` rows carry, per same-storey neighbour, a
`preload` list built here. The client places every one of them at its final
transform the instant the leg's travel returns — instead of waiting for the
walk to finish, settle and re-read the room — so nobody pops in, spins from
north or sinks into a chair after the lord is already standing among them.

THE LAWS IT KEEPS
- READ-ONLY. Nothing here writes the world: the pose book is read through
  body_truth.resolve_room(write=False), which PEEKS (pose_book.peek) instead
  of evicting/rebinding with a save. The binding is the same deterministic
  answer the room's own read will persist on entry (pass 2 of
  pose_book.resolve_room is sorted and ranked), so the preload and the
  reconcile agree.
- THE SAME MASKS AS THE ROSTER. A name is shown only when met AND named
  (KNOWS_NAME); otherwise the stranger descriptor; a body (`figure`) only for
  the met — never a figure the HAS_MET rule withholds. Placeholder staff use
  the one door for livery labels (masked_presence). A dark or unseen far
  side reduces everyone to a shape, and a shape not yet identified to the
  dark label (fail closed: the player's carried light may lift the room on
  entry, and then the reconcile names them).
- NOT HIS OWN PARTY. Followers, leaders, attendants and parley members walk
  with the lord and are placed by the follow logic; they are left out.
- Capped (PRELOAD_CAP), and memoised per (room, clock minute, book, who is
  there, what the player knows) so a burst of reads within one minute pays
  once.
"""
import datetime
import hashlib
import inspect
import json

PRELOAD_CAP = 24

_MEMO = {}
_MEMO_MAX = 64


def _age(today, dob):
    if not (today and dob):
        return 30
    try:
        d = dob if isinstance(dob, datetime.date) else \
            datetime.date.fromisoformat(str(dob)[:10])
        return today.year - d.year - ((today.month, today.day) < (d.month, d.day))
    except Exception:
        return 30


def _make_sched_ctx(conn, player_id, people, titled, clock, journeys, tree, now_min):
    """Lightweight room-local CircleReadCtx: batches only this room's souls."""
    from db.bulk_reads import CircleReadCtx, _rows
    from db.schedule_model import _fort_of, _settlement_of

    class _RoomCtx(CircleReadCtx):
        def node_dict(self, loc_id):
            if loc_id and loc_id not in self.loc:
                r = _rows(self.conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y", {"id": loc_id})
                self.loc[loc_id] = tuple(r[0]) if r else None
            return super().node_dict(loc_id)

        def bed_of(self, cid):
            if not self._sl_done and self.flags:
                self._sl_done = True
                for c, lid, nm, lt, lx, ly in _rows(self.conn, "MATCH (c:Character)-[:SLEEPS_AT]->(l:LocationNode) WHERE c.id IN $ids "
                                                    "RETURN c.id, l.id, l.name, l.type, l.x, l.y", {"ids": list(self.flags)}):
                    self.loc.setdefault(lid, (lid, nm, lt, lx, ly)); self.sleeps.setdefault(c, lid)
            return super().bed_of(cid)

        def faith_of(self, cid):
            if cid in self.flags and not self._fa_done:
                self._fa_done = True
                for c, rid in _rows(self.conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(rl:ReligionNode) WHERE c.id IN $ids "
                                    "RETURN c.id, rl.id", {"ids": list(self.flags)}):
                    self.faith.setdefault(c, rid)
            return super().faith_of(cid)

        def _walk(self, node, types, hops, memo, fb):
            nid = node["id"] if node else None
            if not nid or nid in memo:
                return memo.get(nid)
            if self._tree is None:
                memo[nid] = fb(self.conn, node)
                return memo[nid]
            p_of, _, t_of = self._tree
            cur, found = nid, None
            for _ in range(hops):
                if not cur or cur not in t_of:
                    break
                if t_of[cur] in types:
                    found = self.node_dict(cur); break
                cur = (p_of.get(cur) or (None,))[0]
            memo[nid] = found
            return found

        fort_of = lambda self, node: self._walk(node, ("Fortification",), 4, self._fm, _fort_of)
        settlement_of = lambda self, node: self._walk(node, ("Settlement", "Village", "Fortification", "Hamlet", "County"), 6, self._sm, _settlement_of)

    ctx = _RoomCtx(conn, player_id)
    ctx.flags = {p["id"]: (False, p.get("is_noble"), p.get("dob"), p.get("gender"), p.get("roles") or []) for p in people}
    try:
        for c, lid, nm, lt, lx, ly in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $ids "
                                            "RETURN c.id, l.id, l.name, l.type, l.x, l.y", {"ids": list(ctx.flags)}):
            ctx.loc.setdefault(lid, (lid, nm, lt, lx, ly)); ctx.located.setdefault(c, lid)
    except Exception:
        pass
    ctx.titled, ctx.clock, ctx.journeys, ctx._now_abs = set(titled), clock, journeys, now_min
    ctx._tree, ctx._sl_done, ctx._fa_done, ctx._fm, ctx._sm = tree, False, False, {}, {}
    return ctx


def preload_for_room(conn, M, player_id, room_id, *, sn_fort_id=None,
                     sn_now=frozenset(), exclude=frozenset(), dark=False,
                     now_min=None, cap=PRELOAD_CAP, sn_map=None,
                     named_ids=None, today=None, book_raw=None,
                     sv_pairs=None, anc_cache=None):
    """[{id, name, met, named, is_noble, station, figure, activity, posture,
    sneaking, pose_with, pose, silhouette, unidentified, in_attendance?}]
    for `room_id`. `M` is main. Never raises."""
    try:
        return _preload(conn, M, player_id, room_id, sn_fort_id=sn_fort_id, sn_now=sn_now,
                        exclude=exclude, dark=dark, now_min=now_min, cap=cap, sn_map=sn_map,
                        named_ids=named_ids, today=today, book_raw=book_raw,
                        sv_pairs=sv_pairs, anc_cache=anc_cache)
    except Exception as exc:
        print(f"[room] preload of {room_id} skipped: {exc}")
        return []


def _preload(conn, M, player_id, room_id, *, sn_fort_id, sn_now, exclude,
             dark, now_min, cap, sn_map=None, named_ids=None, today=None,
             book_raw=None, sv_pairs=None, anc_cache=None):
    locs = M.character_locations
    here = sorted(c for c, r in list(locs.items())
                  if r == room_id and c != player_id and c not in exclude)
    if not here:
        return []
    if now_min is None:
        from db import drama_engine as _de
        now_min = _de.now_abs(conn)
    if book_raw is None:
        from db import pose_book as _pb
        try:
            book_raw = _pb._load(conn)
        except Exception:
            book_raw = {}
    try:
        unseen_now = frozenset(M._unseen_mod().unseen_cids())
    except Exception:
        unseen_now = frozenset()
    from db import name_knowledge as _nk, sneak_state as _ss
    try:
        from db import infant_care as _ic_sig
        _carried_map = _ic_sig.all_carried(conn)
    except Exception:
        _carried_map = {}
    if named_ids is None:
        named_ids = _nk.named_set(conn, player_id)
    sig = hashlib.blake2b(repr((
        sorted((k, sorted(v.items()) if isinstance(v, dict) else v)
               for k, v in book_raw.items() if isinstance(v, dict)
               and v.get("room") == room_id),
        sorted(named_ids or ()), sorted(sn_now), sorted(unseen_now),
        sorted(exclude), bool(dark), sorted(_carried_map.items()),
    )).encode("utf-8"), digest_size=12).hexdigest()
    key = (room_id, player_id, now_min, tuple(here), sig)
    hit = _MEMO.get(key)
    if hit is not None:
        return [dict(e) for e in hit]
    if sn_map is None:
        try: sn_map = _ss.sneaking_now(conn, sn_fort_id)
        except Exception: sn_map = {}

    def _is_hidden(cid):
        try: return _ss.hidden_from(conn, player_id, cid, sn_fort_id, sneaks=sn_map)
        except Exception: return False

    # ---- named souls (the roster's fetch_characters set) -------------------
    from db.char_query import CHAR_RETURN, char_row_to_dict
    from db.ages import is_infant
    res = conn.execute(
        f"MATCH (c:Character) WHERE c.id IN $ids "
        f"AND coalesce(c.is_placeholder, false) = false "
        f"AND coalesce(c.is_dead, false) = false RETURN {CHAR_RETURN}",
        {"ids": here})
    recs = []
    while res.has_next():
        recs.append(char_row_to_dict(res.get_next()))
    g_time, journeys = (now_min % 1440), []
    if today is None or recs:
        try:
            gs = conn.execute("MATCH (g:GameState) RETURN g.current_date, g.current_time, g.journeys")
            if gs.has_next():
                gd, gt, gj = gs.get_next()
                today = gd if today is None else today
                g_time = gt if gt is not None else g_time
                journeys = json.loads(gj) if gj else []
        except Exception:
            if today is None:
                dres = conn.execute("MATCH (g:GameState) RETURN g.current_date")
                today = dres.get_next()[0] if dres.has_next() else None
    people = []
    for rec in recs:
        if "Player" in (rec.get("roles") or []):
            continue
        age = _age(today, rec.get("dob"))
        if is_infant(age):
            continue   # a babe is a cradle prop, placed by the room's own read
        if _is_hidden(rec["id"]):
            continue
        rec["age"] = age
        people.append(rec)
    ids = [p["id"] for p in people]
    met_ids = fam_ids = set()
    titles = {}
    if ids:
        from db import bulk_reads as _br
        try:
            met_ids = _br.met_set(conn, player_id, ids)
            fam_ids = _br.family_set(conn, player_id, ids)
        except Exception:
            met_ids, fam_ids = set(), set()
        # Titles only feed the stranger's descriptor ("A countess"): read
        # them only for the souls who will wear one, in one query (the
        # roster's enrichment_maps pays four for all of them).
        strangers = [i for i in ids if i not in met_ids and i not in fam_ids
                     or (named_ids is not None and i not in named_ids
                         and i not in fam_ids)]
        if strangers:
            try:
                tres = conn.execute(
                    "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                    "WHERE c.id IN $ids RETURN c.id, t.name", {"ids": strangers})
                while tres.has_next():
                    tc, tn = tres.get_next()
                    titles.setdefault(tc, []).append(tn)
            except Exception:
                titles = {}

    # Who RULES comes from HOLDS_TITLE (one batch), not from stamped roles.
    tiers = {}
    if ids:
        try:
            from db import lieges as _lieges
            tiers = _lieges.top_tiers_of(conn, ids)
        except Exception as _e_tt:
            print(f"[station] room preload top-tier batch failed: {_e_tt}")

    from db import schedule_model as _sm
    from db import posture as _posture
    from db import outfit_store as _outfit
    from db import idle_engine as _ie
    from db.masked_presence import station_role as _station_role
    day_date = None
    try:
        from db import drama_engine as _de2
        day_date = _de2.date_of_abs(now_min)
    except Exception:
        day_date = None
    try:
        from db import word as _word
        tree = _word.loc_tree(conn)
    except Exception:
        tree = None
    clock = getattr(_sm._CLOCK_TLS, "at", None) or (today, g_time)
    sched_ctx = _make_sched_ctx(conn, player_id, people, tiers, clock, journeys, tree, now_min) if ids else None
    anc = anc_cache if anc_cache is not None else {}

    def _anc_of(live):
        if live not in anc:
            if tree is not None:
                p_of, s, cur = tree[0], set(), live
                while cur and cur not in s and len(s) < 8:
                    s.add(cur); cur = (p_of.get(cur) or (None,))[0]
                anc[live] = s
            else:
                anc[live] = set(M.move_engine.ancestry(live))
        return anc[live]

    def _on_post(cid, sched):
        live = locs.get(cid) if (sched and sched.get("node")) else None
        nid = sched["node"]["id"] if live else None
        return bool(nid) and (nid == live or nid in _anc_of(live))

    _cta_fn = M.castle_time_activity
    try:
        _cta_p = inspect.signature(_cta_fn).parameters
        _cta_kw = set(_cta_p) | ({"anc_set", "home", "now_min"} if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in _cta_p.values()) else set())
    except Exception:
        _cta_kw = set()

    out = []
    for p in people:
        cid = p["id"]
        try:
            sched = _sm.resolve_schedule(conn, cid, roles=p.get("roles"), ctx=sched_ctx)
            act = sched["activity"] if (sched and _on_post(cid, sched)) else None
            try:
                _ckw = {}
                if "anc_set" in _cta_kw: _ckw["anc_set"] = _anc_of(locs[cid]) if locs.get(cid) else set()
                if "home" in _cta_kw: _ckw["home"] = sched_ctx.home_of(cid) if sched_ctx else None
                if "now_min" in _cta_kw: _ckw["now_min"] = now_min
                act = _cta_fn(conn, cid, p.get("roles"), day_date, (now_min % 1440) // 60, **_ckw) or act
            except Exception:
                pass
        except Exception:
            act = None
        has_met = cid in met_ids
        is_family = cid in fam_ids
        named = (has_met or is_family or bool(p.get("is_noble"))) \
            if named_ids is None else (is_family or cid in named_ids)
        met = has_met or is_family
        if met and named:
            shown = p["name"]
        else:
            shown = _nk.stranger_descriptor(
                p.get("roles"), p.get("gender"), p.get("age"),
                is_noble=bool(p.get("is_noble")),
                titles=list(titles.get(cid) or []))
            _rp_roles = p.get("roles") or []
            _rp_fb = ("Courtier" if p.get("is_noble")
                      else ("Household" if "Household" in _rp_roles else "Commoner"))
            role_desc = f"{p['name']} ({_station_role(_rp_roles, _rp_fb)})"
            if shown == "A stranger" and role_desc:
                role_l = role_desc.strip()
                if p["name"] and p["name"].lower() in role_l.lower():
                    inner = role_l[role_l.rfind("(") + 1: role_l.rfind(")")] \
                        if "(" in role_l else ""
                    role_l = inner.strip() or "stranger"
                role_l = role_l.lower()
                art = "An" if role_l[:1] in "aeiou" else "A"
                shown = f"{art} {role_l}"
        # Every soul is a body, met or not (bug inbox 10-20: an unmet child
        # with no figure was drawn adult-sized).
        try:
            figure = M.physique_mod.figure_of(
                M.physique_mod.get_physique(p.get("physique")),
                p.get("gender"), p.get("age", 30),
                list(p.get("physical_traits") or []))
        except Exception:
            figure = None
        out.append({
            "id": cid, "name": shown, "met": met, "named": named,
            "is_noble": bool(p.get("is_noble")),
            "station": _outfit.station_kind(p.get("is_noble"),
                                            p.get("roles") or [], tiers.get(cid)),
            "figure": figure,
            "body": M.body_bake.body_for(conn, cid, 2) if met else None,
            "activity": act,
            "posture": _posture.stance_for_activity(act),
            "sneaking": cid in sn_now,
            "pose_with": _ie.pose_of(cid),
        })

    # ---- placeholder staff: the one livery-label door ----------------------
    try:
        from db import masked_presence as _mp
        from tick_engine import ROOM_CAP as _ROOM_CAP

        def _hidden(c):
            return c in exclude or _is_hidden(c)
        masked_entries = []
        for m in _mp.masked_in_room(conn, room_id, locs, sneak_hidden=_hidden,
                                    limit=_ROOM_CAP):
            entry = {
                "id": m["cid"], "name": m["label"], "met": False,
                "named": False, "is_noble": False,
                "station": _outfit.station_kind(False, [m["role"]], None),
                "figure": None, "activity": m["activity"],
                "posture": m["stance"], "sneaking": m["cid"] in sn_now,
                "pose_with": None,
            }
            if named_ids and m["cid"] in named_ids:
                entry["named"] = True
                try:
                    mres = conn.execute(
                        "MATCH (a:Character {id: $aid})-[r:HAS_MET]-"
                        "(b:Character {id: $bid}) RETURN r LIMIT 1",
                        {"aid": player_id, "bid": m["cid"]})
                    if mres.has_next():
                        nm = conn.execute(
                            "MATCH (c:Character {id: $id}) RETURN c.name, "
                            "c.dob, c.gender, c.physical_traits, "
                            "coalesce(c.physique, '')", {"id": m["cid"]})
                        if nm.has_next():
                            row = nm.get_next()
                            entry["name"] = row[0] or entry["name"]
                            entry["met"] = True
                            entry["figure"] = M.physique_mod.figure_of(
                                M.physique_mod.get_physique(row[4]), row[2],
                                _age(today, row[1]), list(row[3] or []))
                            entry["body"] = M.body_bake.body_for(conn, m["cid"], 2)
                except Exception:
                    pass
            masked_entries.append(entry)
        _mp.attach_masked_figures(conn, masked_entries,
                                  day_ord=today.toordinal() if today else None)
        out.extend(masked_entries)
    except Exception as exc:
        print(f"[room] preload placeholders of {room_id} skipped: {exc}")

    out = out[:cap]
    # IN ATTENDANCE, exactly as the room's own read marks it (main's valet
    # block): a servant whose lord stands in the same room during the
    # waking service. The client corner-places such shadows — leave it out
    # and every lady's handmaid was placed at a bench by the threshold and
    # blinked to a corner by the room's read.
    try:
        from db import valet_engine as _ve
        if sv_pairs is None:
            sv_pairs = _ve.serves_pairs(conn)
        if sv_pairs and _ve.duty_hour_at(now_min):
            here_ids = {e["id"] for e in out} | {player_id}
            for e in out:
                lord = sv_pairs.get(e["id"])
                if lord and lord in here_ids:
                    e["in_attendance"] = True
    except Exception:
        pass
    if not out:
        _remember(key, out)
        return out
    if _carried_map:
        try:
            _by_car = {car: bid for bid, car in _carried_map.items()}
            _b_ids = sorted({_by_car[e["id"]] for e in out if e["id"] in _by_car})
            _b_names = {}
            if _b_ids:
                _br = conn.execute(
                    "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name",
                    {"ids": _b_ids})
                while _br.has_next():
                    _bi, _bn = _br.get_next()
                    _b_names[_bi] = _bn or "Babe"
            for e in out:
                _bid = _by_car.get(e["id"])
                if _bid:
                    e["carrying_infant_id"] = _bid
                    e["carrying_infant_name"] = _b_names.get(_bid, "Babe")
        except Exception:
            pass

    # ---- the binding: the room resolved as a room, READ-ONLY ---------------
    acts = {e["id"]: e.get("activity") for e in out}
    acts[player_id] = None   # as the room's own read will hold him: free
    try:
        from db import body_truth as _bt
        # Pages in attendance stand in the corner, as the room's own read
        # books them (body_truth.attending_of): a shape he cannot name in the
        # dark is no attendant there (its flags are masked), so none here.
        masked = set()
        for e in out:
            if dark or e["id"] in unseen_now:
                try:
                    if not M._identified(player_id, e["id"]):
                        masked.add(e["id"])
                except Exception:
                    masked.add(e["id"])
        attending = _bt.default_attending(
            conn, list(acts.keys()), acts, [player_id], now_min,
            masked=masked)
        truths, _bound = _bt.resolve_room(
            conn, room_id, list(acts.keys()), now_min, M=M,
            activity_of=acts, write=False, player_ids=[player_id],
            attending=attending)
        for e in out:
            e["pose"] = _bt.wire_pose(truths.get(e["id"]))
            # The stance KIND follows the body truth, as /api/room's does
            # (main.get_room_details; bug inbox 10-31): no 'seat' with
            # nothing to sit on. Only a stance the schedule named.
            _tp = (truths.get(e["id"]) or {}).get("posture")
            if e.get("posture") and _tp:
                e["posture"] = _tp
    except Exception as exc:
        print(f"[room] preload binding of {room_id} skipped: {exc}")
        for e in out:
            e["pose"] = None

    # ---- sight: a dark or unseen far side shows shapes ---------------------
    for e in out:
        unseen = e["id"] in unseen_now
        if not (dark or unseen):
            e["silhouette"] = False
            e["unidentified"] = False
            continue
        e["silhouette"] = True
        e["station"] = None
        ident = False
        try:
            ident = bool(M._identified(player_id, e["id"]))
        except Exception:
            ident = False
        e["unidentified"] = not ident
        if not ident:
            e.update({"name": M.DARK_FIGURE_LABEL, "met": False,
                      "named": False, "is_noble": False,
                      "in_attendance": False})
    from db import presence_payload as _pp
    for e in out:
        e["activity"] = _pp.visible_activity(e.get("activity"), bool(e.get("met")))
    _remember(key, out)
    return [dict(e) for e in out]


def preload_infants_for_room(conn, room_id, locations, now_min, today=None,
                             *, truths=None, assets=None):
    """READ-ONLY infant payload for `room_id` (same wire shape as /api/room `infants`)."""
    if not conn or not room_id:
        return []
    from db import body_truth as _bt, infant_care as _ic
    from db.ages import is_infant
    if today is None:
        r = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        if r.has_next():
            today = r.get_next()[0]
    if hasattr(today, "hour"):
        today = today.date()
    carried_map = _ic.all_carried(conn)
    locs = locations or {}
    cands = {cid for cid, loc in locs.items() if loc == room_id}
    for iid, car in carried_map.items():
        if locs.get(car) == room_id:
            cands.add(iid)
    if not cands:
        return []
    inf_rows = []
    res = conn.execute(
        "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.dob, c.gender, coalesce(c.physique, ''), "
        "coalesce(c.is_noble, false) ORDER BY c.id", {"ids": sorted(cands)})
    while res.has_next():
        cid, name, dob, gender, phys, is_n = res.get_next()
        age = _age(today, dob) if dob else None
        if age is not None and is_infant(age):
            inf_rows.append((cid, name, age, gender, phys, bool(is_n)))
    if not inf_rows:
        return []
    inf_ids = [r[0] for r in inf_rows]
    beds, mothers = {}, {}
    res = conn.execute(
        "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
        "WHERE c.id IN $ids RETURN c.id, r.id ORDER BY c.id, r.id", {"ids": inf_ids})
    while res.has_next():
        c_i, r_i = res.get_next()
        beds.setdefault(c_i, r_i)
    for q in (
        "MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character) "
        "WHERE c.id IN $ids AND m.gender = 'Female' RETURN c.id, m.id ORDER BY c.id, m.id",
        "MATCH (c:Character)-[:IS_CHILD_OF]->(m:Character) "
        "WHERE c.id IN $ids AND m.gender = 'Female' RETURN c.id, m.id ORDER BY c.id, m.id",
    ):
        res = conn.execute(q, {"ids": inf_ids})
        while res.has_next():
            c_i, m_i = res.get_next()
            mothers.setdefault(c_i, m_i)
    day_ord = today.toordinal() if today else (int(now_min or 0) // 1440)
    mod = int(now_min or 0) % 1440
    infs = []
    for cid, name, age, gender, phys, is_n in inf_rows:
        vis = _ic.infant_visual_palette(cid, is_n, phys, gender or "")
        infs.append({
            "id": cid, "name": name or "Babe", "age": int(age),
            "gender": gender or "Male", "sleeps_at": beds.get(cid),
            "mother_id": mothers.get(cid), "station_id": None,
            "carrier_id": carried_map.get(cid),
            "mood": _ic.infant_mood(conn, cid, day_ord, mod),
            "is_noble": is_n, **vis,
        })
    places = _bt.infant_places(conn, room_id, infs, truths or {}, now_min,
                               assets=assets, write=False)
    for b in infs:
        b["station_id"] = places.get(b["id"])
    return infs


def _remember(key, out):
    if len(_MEMO) >= _MEMO_MAX:
        _MEMO.clear()
    _MEMO[key] = [dict(e) for e in out]
