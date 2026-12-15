"""
The Seat's Affairs — Phase A2b (Epic A, The Heir).

The dead man's personal things die with him (cleared in `heir_personal`); the
SEAT's affairs — what he did as lord of his titles — pass to whoever now holds
the title they belong to. When that holder is the new player (`new_pid`), they
become the player's; when the title went to an NPC (e.g. the player chose to
play another ruler of his house), they become that NPC's (AI) affairs.

`rekey(conn, old_pid, new_pid)` is idempotent and safe to run again when
`heir.choose()` switches the player to another candidate.
"""
import json

from db import diplomacy as dp
from db import dungeon
from db import finance_engine as fe
from db import justice_engine as je
from db import moot_session as ms
from db import outfit_store
from db import war_engine as we
from db import war_field as wf

_TIER_RANK = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def _seat_context(conn, old_pid, new_pid):
    """Build title->holder resolution and dead-man fallback for `rekey`.

    On initial death (`first=True`), `old_pid` is the dead man. On `choose()`
    (`first=False`), `old_pid` may be the previous candidate while the original
    dead ruler sits in `GameState.succession['old_pid']`. Any record still
    pointing at `old_pid` or the original dead ruler is re-keyed to the current
    living holder of its title (or `fallback_holder` when untitled).
    """
    dead_pids = set()
    succ_old = ""
    if outfit_store.has_column(conn, "GameState", "succession"):
        row = _one(conn, "MATCH (g:GameState) RETURN g.succession")
        if row and row[0]:
            try:
                s = json.loads(row[0])
                if isinstance(s, dict) and s.get("old_pid"):
                    succ_old = str(s["old_pid"])
                    dead_pids.add(succ_old)
            except (TypeError, ValueError):
                pass

    # If `old_pid` is dead in the graph, or if no pending succession names a
    # different `old_pid`, treat `old_pid` itself as the dead ruler whose
    # records must never stay pointed at `old_pid`.
    old_row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
        {"c": old_pid},
    )
    old_is_dead = bool(old_row[0]) if old_row else True
    if old_is_dead or not succ_old or succ_old == old_pid:
        dead_pids.add(old_pid)

    # Living title holders across the realm. Exclude `dead_pids` so even a
    # synthetic test that calls `rekey(conn, old_pid, new_pid)` before removing
    # `old_pid`'s HOLDS_TITLE edge never leaves a record on `old_pid`.
    title_holder = {}
    title_tier = {}
    held_by = {}
    for tid, cid, tier in _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN t.id, c.id, coalesce(t.tier, 'Count') "
        "ORDER BY t.id, c.id",
    ):
        title_tier[tid] = tier or "Count"
        if cid in dead_pids:
            continue
        if tid not in title_holder or cid == new_pid:
            title_holder[tid] = cid
        held_by.setdefault(cid, []).append((tid, tier or "Count"))

    # Also read the latest death event for any dead ruler in `dead_pids` so
    # titles recorded in `e.detail['titles']` map to their successor even if a
    # title had no other fallback, and so we know the dead man's primary seat
    # holder when a record carries no title_id.
    event_title_succ = {}
    primary_succ = ""
    if outfit_store.has_table(conn, "EventNode"):
        for dpid in sorted(dead_pids):
            erow = _one(
                conn,
                "MATCH (e:EventNode) "
                "WHERE e.subject_id = $c AND e.template_key STARTS WITH 'death_' "
                "RETURN coalesce(e.target_id, ''), coalesce(e.detail, '') "
                "ORDER BY e.abs_minute DESC, e.id LIMIT 1",
                {"c": dpid},
            )
            if not erow:
                continue
            target_id, raw_det = erow[0], erow[1]
            try:
                det = json.loads(raw_det) if raw_det else {}
            except (TypeError, ValueError):
                det = {}
            if isinstance(det, dict):
                for item in det.get("titles") or []:
                    if not isinstance(item, dict):
                        continue
                    tid = item.get("id") or ""
                    succ = item.get("successor_id") or ""
                    if tid and succ and succ not in dead_pids:
                        event_title_succ.setdefault(tid, succ)
                        if not primary_succ:
                            primary_succ = title_holder.get(tid) or succ
            if not primary_succ and target_id and target_id not in dead_pids:
                primary_succ = target_id

    fallback_holder = primary_succ or new_pid

    def holder_of(tid, prev_owner=""):
        if tid:
            h = title_holder.get(tid) or event_title_succ.get(tid)
            if h and h not in dead_pids:
                return h
        if prev_owner and prev_owner not in dead_pids:
            # On `choose()`, `prev_owner` is the previous living candidate; if
            # he still holds a top title, his untitled seat affairs stay his.
            titles = held_by.get(prev_owner) or []
            if titles:
                return prev_owner
        return fallback_holder

    def top_title_of(cid):
        titles = held_by.get(cid) or []
        if not titles:
            return ""
        best = max(titles, key=lambda item: (_TIER_RANK.get(item[1], 0), item[0]))
        return best[0]

    new_titles = {tid for tid, _tier in (held_by.get(new_pid) or [])}
    return {
        "dead_pids": dead_pids,
        "title_holder": title_holder,
        "holder_of": holder_of,
        "top_title_of": top_title_of,
        "fallback_holder": fallback_holder,
        "new_titles": new_titles,
    }


def _rekey_missions(conn, old_pid, new_pid, ctx):
    """Officer missions (`GameState.finance_state['missions']`):
    `owner_pid == old_pid` -> current holder of `m['title_id']`, with `ai`
    True when that holder is not `new_pid` (and False when it is `new_pid`)."""
    if not outfit_store.has_column(conn, "GameState", "finance_state"):
        fe.ensure_schema(conn)
    state = fe._load_state(conn)
    missions = state.get("missions")
    if not isinstance(missions, list) or not missions:
        return

    dead_pids = ctx["dead_pids"]
    holder_of = ctx["holder_of"]
    dirty = False

    for m in missions:
        if not isinstance(m, dict):
            continue
        owner = m.get("owner_pid") or ""
        tid = m.get("title_id") or ""
        if owner == old_pid or owner in dead_pids:
            holder = holder_of(tid, prev_owner=owner)
            want_ai = bool(holder != new_pid)
            if m.get("owner_pid") != holder or bool(m.get("ai")) != want_ai:
                m["owner_pid"] = holder
                m["ai"] = want_ai
                dirty = True
        elif owner == new_pid:
            # If `choose()` switched to `new_pid` after an earlier rekey marked
            # `new_pid`'s seat missions as `ai=True`, they are now the player's.
            holder = holder_of(tid, prev_owner=owner) if tid else new_pid
            want_ai = bool(holder != new_pid)
            if m.get("owner_pid") != holder or bool(m.get("ai")) != want_ai:
                m["owner_pid"] = holder
                m["ai"] = want_ai
                dirty = True

    if dirty:
        fe._save_state(conn, state)


def _rekey_diplomacy(conn, old_pid, new_pid, ctx):
    """Envoys (`diplomacy_state['envoys']`, `by == old_pid`) and realm
    instruments (`to_cid == old_pid` / `from_cid == old_pid`): pass to the
    current holder of their seat title (`by_top` / `to_title` / `from_title`),
    and sync `pending` + `payload['ask']` for the new player."""
    if not outfit_store.has_column(conn, "GameState", "diplomacy_state"):
        dp.ensure_schema(conn)
    st = dp.load_state(conn)
    dead_pids = ctx["dead_pids"]
    holder_of = ctx["holder_of"]
    dirty = False

    # 1. Envoys (`by == old_pid`, and `to_cid == old_pid` when a foreign envoy
    # sits at the dead man's court).
    envoys = st.get("envoys")
    if isinstance(envoys, dict):
        for e in envoys.values():
            if not isinstance(e, dict):
                continue
            by = e.get("by") or ""
            if by == old_pid or by in dead_pids:
                holder = holder_of(e.get("by_top") or "", prev_owner=by)
                if e.get("by") != holder:
                    e["by"] = holder
                    dirty = True
            to_cid = e.get("to_cid") or ""
            if to_cid == old_pid or to_cid in dead_pids:
                tholder = holder_of(e.get("to_top") or "", prev_owner=to_cid)
                if e.get("to_cid") != tholder:
                    e["to_cid"] = tholder
                    dirty = True

    # 2. Realm instruments (`to_cid == old_pid` / `from_cid == old_pid`).
    instruments = st.get("instruments")
    pending = st.get("pending")
    if not isinstance(pending, list):
        pending = []
        st["pending"] = pending

    if isinstance(instruments, dict):
        for iid, inst in instruments.items():
            if not isinstance(inst, dict):
                continue
            payload = inst.get("payload")
            if not isinstance(payload, dict):
                payload = {}

            to_cid = inst.get("to_cid") or ""
            if to_cid == old_pid or to_cid in dead_pids:
                to_tid = (
                    inst.get("to_title")
                    or payload.get("target_top")
                    or payload.get("payer_top")
                    or ""
                )
                holder = holder_of(to_tid, prev_owner=to_cid)
                if inst.get("to_cid") != holder:
                    inst["to_cid"] = holder
                    dirty = True

            from_cid = inst.get("from_cid") or ""
            if from_cid == old_pid or from_cid in dead_pids:
                from_tid = (
                    inst.get("from_title")
                    or payload.get("sender_top")
                    or payload.get("captor_top")
                    or ""
                )
                fholder = holder_of(from_tid, prev_owner=from_cid)
                if inst.get("from_cid") != fholder:
                    inst["from_cid"] = fholder
                    dirty = True

            # Sync player-facing `ask` flag and `pending` queue whenever an
            # instrument now belongs to `new_pid` or moved away from `old_pid`.
            now_to = inst.get("to_cid") or ""
            if now_to == new_pid:
                if "ask" in payload and not payload.get("ask"):
                    payload["ask"] = True
                    dirty = True
                if (
                    inst.get("state") == "arrived"
                    and dp.answers_of(inst)
                    and iid not in pending
                ):
                    pending.append(iid)
                    dirty = True
            else:
                if iid in pending:
                    pending.remove(iid)
                    dirty = True
                if "ask" in payload and payload.get("ask") and (
                    to_cid == old_pid or to_cid in dead_pids
                ):
                    payload["ask"] = False
                    dirty = True

    if dirty:
        dp.save_state(conn, st)


def _rekey_prisoners_and_heir_status(conn, old_pid, new_pid, ctx):
    """Re-key the dead man's prisoners (`dungeon_state['p']` with
    `captor == old_pid`) to the holder of the captor seat, and clear any
    father's prisoner / gaoled / outlawed / banished state on `new_pid`."""
    st = dungeon.load_state(conn)
    dead_pids = ctx["dead_pids"]
    holder_of = ctx["holder_of"]
    new_titles = set(ctx["new_titles"])
    dirty = False

    # 1. Re-key `dungeon_state['p']` entries with `captor == old_pid` to the
    # holder of the captor seat (`rec['top']` or the PRISONER_OF target title).
    prisoners = st.get("p")
    if isinstance(prisoners, dict):
        for pcid, rec in list(prisoners.items()):
            if not isinstance(rec, dict):
                continue
            captor = rec.get("captor") or ""
            top = rec.get("top") or ""
            if not top:
                edge = dungeon.edge_of(conn, pcid)
                if edge:
                    top = edge[0]
            if captor == old_pid or captor in dead_pids:
                holder = holder_of(top, prev_owner=captor)
                if rec.get("captor") != holder:
                    rec["captor"] = holder
                    dirty = True
            elif top and top in new_titles and captor != new_pid:
                # On `choose()`, if `new_pid` now holds `top`, `new_pid` is the captor.
                rec["captor"] = new_pid
                dirty = True

    # Also re-key any in-flight prisoner escorts (`dungeon_state['esc']`) and
    # banishment records (`dungeon_state['banished']`) whose `captor`/`by`
    # still points at `old_pid`.
    esc = st.get("esc")
    if isinstance(esc, dict):
        for e in esc.values():
            if not isinstance(e, dict):
                continue
            ecaptor = e.get("captor") or ""
            if ecaptor == old_pid or ecaptor in dead_pids:
                holder = holder_of(e.get("top") or "", prev_owner=ecaptor)
                if e.get("captor") != holder:
                    e["captor"] = holder
                    dirty = True

    banished = st.get("banished")
    if isinstance(banished, dict):
        # Clear `dungeon_state['banished'][new_pid]` for the heir.
        if new_pid in banished:
            banished.pop(new_pid, None)
            dirty = True
        for bcid, b in list(banished.items()):
            if not isinstance(b, dict):
                continue
            by = b.get("by") or ""
            if by == old_pid or by in dead_pids:
                holder = holder_of("", prev_owner=by)
                if b.get("by") != holder:
                    b["by"] = holder
                    dirty = True

    if dirty:
        dungeon.save_state(conn, st)

    # 2. Clear any PRISONER_OF from `new_pid` to a title `new_pid` now holds
    # (or where `new_pid`'s captor seat is now `new_pid`).
    edge = dungeon.edge_of(conn, new_pid)
    st_now = dungeon.load_state(conn)
    rec_new = (st_now.get("p") or {}).get(new_pid)
    edge_top = edge[0] if edge else ((rec_new or {}).get("top") or "")
    held_own_seat = bool(
        (edge_top and (edge_top in new_titles or holder_of(edge_top) == new_pid))
        or (isinstance(rec_new, dict) and rec_new.get("captor") == new_pid)
    )
    if held_own_seat:
        bed = (rec_new or {}).get("bed") if isinstance(rec_new, dict) else None
        place = (rec_new or {}).get("place") if isinstance(rec_new, dict) else None
        dungeon.release(conn, new_pid, "inherited", send_home=False)
        if place == "house" and bed:
            dungeon._set_bed(conn, new_pid, bed)

    # 3. Clear `gaoled_until_day` and `outlawed` (plus `outlawed_day`) on `new_pid`.
    if not outfit_store.has_column(conn, "Character", "gaoled_until_day") or not outfit_store.has_column(
        conn, "Character", "outlawed"
    ):
        je.ensure_schema(conn)
    grow = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false), "
        "coalesce(c.outlawed_day, 0)",
        {"c": new_pid},
    )
    if grow:
        gaoled_until = int(grow[0] or 0)
        is_outlawed = bool(grow[1])
        outlawed_day = int(grow[2] or 0)
        if gaoled_until != 0 or is_outlawed or outlawed_day != 0:
            conn.execute(
                "MATCH (c:Character {id: $c}) "
                "SET c.gaoled_until_day = 0, c.outlawed = false, c.outlawed_day = 0",
                {"c": new_pid},
            )
        if gaoled_until > 0:
            je._let_out_of_cell(conn, new_pid, _today(conn))


def _rekey_justice(conn, old_pid, new_pid, ctx):
    """`Character.justice_of == old_pid`: pass to the new holder of the seat;
    if the new player was himself the appointed justice, clear it."""
    if not outfit_store.has_column(conn, "Character", "justice_of"):
        ms.ensure_schema(conn)

    # If the new player was himself an appointed justice (for `old_pid` or any
    # ruler), clear his `justice_of` — a ruler cannot be his own justice.
    conn.execute(
        "MATCH (c:Character {id: $p}) "
        "WHERE coalesce(c.justice_of, '') <> '' "
        "SET c.justice_of = ''",
        {"p": new_pid},
    )

    dead_pids = ctx["dead_pids"]
    holder_of = ctx["holder_of"]
    targets = sorted(dead_pids | {old_pid})

    rows = _rows(
        conn,
        "MATCH (c:Character) "
        "WHERE c.justice_of IN $old "
        "RETURN c.id, c.justice_of "
        "ORDER BY c.id",
        {"old": targets},
    )
    for cid, prev_ruler in rows:
        target_holder = holder_of("", prev_owner=prev_ruler)
        if not target_holder or cid == target_holder or cid == new_pid or target_holder in dead_pids:
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.justice_of = ''",
                {"c": cid},
            )
        else:
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.justice_of = $h",
                {"c": cid, "h": target_holder},
            )


def _rekey_war_state(conn, new_pid):
    """Clear `'field'` / `'field_prep'` for the dead man; sync `'captivity'`
    to `new_pid`'s own foreign `PRISONER_OF` (or none if he is free)."""
    if not outfit_store.has_column(conn, "GameState", "war_state"):
        we.ensure_schema(conn)
    st = we._load_state(conn)
    dirty = False

    sess = st.get("field")
    if sess is not None:
        if isinstance(sess, dict) and sess.get("stash"):
            wf._unstash_cast(conn, sess)
        st.pop("field", None)
        dirty = True

    if "field_prep" in st:
        st.pop("field_prep", None)
        dirty = True

    # The dead lord's open leaguer scene (an escalade he was leading) closes
    # the way war_leaguer._finalize_stale closes a stale one: done, and the
    # siege ledger lands any unplayed escalade itself (Argon R1).
    lg = st.get("leaguer")
    if isinstance(lg, dict) and not lg.get("done"):
        lg["done"] = True
        dirty = True

    # Sync `'captivity'` to `new_pid`'s own foreign PRISONER_OF (any domestic
    # PRISONER_OF to a title `new_pid` now holds was already released above).
    edge = dungeon.edge_of(conn, new_pid)
    if edge:
        captor_top, war_id, since_day, _ransom = edge
        since = int(since_day or _today(conn))
        want_cap = {
            "war_id": war_id or "",
            "captor_top": captor_top,
            "since_day": since,
            "until_day": since + wf.CAPTIVITY_RELEASE_DAYS,
        }
        if st.get("captivity") != want_cap:
            st["captivity"] = want_cap
            dirty = True
    else:
        if "captivity" in st:
            st.pop("captivity", None)
            dirty = True

    if dirty:
        we._save_state(conn, st)


def _rekey_sites(conn, old_pid, new_pid, ctx):
    """P5 fix H9: inheritance is not conquest (R5 forbids only conquest). The heir keeps the sites his
    father's prospectors found in the counties the heir now holds (`finance_state["known_sites"]`),
    and a prospect still out in such a county reports to whoever now holds its title. A county
    that went elsewhere (or was taken in war before the death) passes nothing."""
    from db import prospect, sites
    state = fe._load_state(conn)
    dead = set(ctx["dead_pids"]) | {old_pid}
    dirty = False
    for cid, rec in sorted((state.get(prospect.PROSPECTS_KEY) or {}).items()):
        lord = str((rec or {}).get("lord_cid") or "") if isinstance(rec, dict) else ""
        if lord in dead:
            h = ctx["holder_of"](rec.get("title_id") or "", prev_owner=lord)
            if h and h not in dead and prospect._holds_county(conn, h, cid):
                rec["lord_cid"] = h
                dirty = True
    by_lord = state.get(sites.KNOWN_KEY) if isinstance(state.get(sites.KNOWN_KEY), dict) else {}
    found = sorted({str(s) for d in dead for s in (by_lord.get(d) or ()) if s})
    if found:
        held = {r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode)-[:CAPITAL_LOCATION]->"
                  "(l:LocationNode {type: 'County'}) RETURN l.id ORDER BY l.id", {"c": new_pid})}
        county_of = {r[0]: r[1] for r in _rows(
            conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(m:LocationNode) "
                  "WHERE m.id IN $ids RETURN m.id, c.id ORDER BY m.id", {"ids": found})}
        county_of.update({r[0]: r[1] for r in _rows(
            conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"
                  "(s:LocationNode) WHERE s.id IN $ids RETURN s.id, c.id ORDER BY s.id", {"ids": found})})
        for sid in found:
            if county_of.get(sid) in held and sites.learn(state, new_pid, sid):
                dirty = True
    if dirty:
        fe._save_state(conn, state)
    sites.forget_player(conn)          # the player's id is cached on the conn: he is the heir now


def rekey(conn, old_pid, new_pid):
    """Pass the dead lord's seat affairs (`old_pid`) to the current holders of
    the titles they belong to, and sync player-facing state for `new_pid`."""
    if not old_pid or not new_pid:
        return
    ctx = _seat_context(conn, old_pid, new_pid)
    _rekey_missions(conn, old_pid, new_pid, ctx)
    _rekey_diplomacy(conn, old_pid, new_pid, ctx)
    _rekey_prisoners_and_heir_status(conn, old_pid, new_pid, ctx)
    _rekey_justice(conn, old_pid, new_pid, ctx)
    _rekey_war_state(conn, new_pid)
    try:
        _rekey_sites(conn, old_pid, new_pid, ctx)
    except Exception as exc:
        print(f"[heir] sites rekey skipped: {exc}")
    try:
        from db import errand_journey
        errand_journey.rekey_owner(conn, old_pid, new_pid, dead_pids=ctx["dead_pids"])
    except Exception as exc:
        print(f"[heir] errand rekey skipped: {exc}")
