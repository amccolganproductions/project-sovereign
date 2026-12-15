"""THE PLOT STATES of a v2 town (town-layout epic B2; logs/townlay/PLAN_B.md "AFTER ARGON
revB" #2): built | spare | empty | fallen | burnt, per building slot of the layout.

ONE STORE. Every slot exists in the layout's `buildings[]` from generation, with the state the
plan drew (built, or spare: a plot kept for growth). A state that has CHANGED since lives in the
Settlement / Village blob as `plot_states` -- {"<slot index>": {"state", "structure_id"}} -- and
nowhere else; the layout file is a cache it is synced into (`set_plot_state` writes both, and a
regenerated layout has the blob's states applied by town_layout.plan_v2). Slot indices are
stable: the layout is deterministic from the place's id and setting, so a world copy with no
layout file regenerates the same slots.

What the states mean to the server (generate_on_demand, world_api):
  spare / fallen / burnt  no door, never auto-materialised (town_layout.NO_DOOR_STATES);
  empty / fallen / burnt  the structure on it is never refilled with strangers
                          (town_layout.NO_REFILL_STATES).

v1 places have no plot states (their layouts carry no `plot_state`): every getter answers
empty for them and the setter refuses. The growth and decay pass that moves these states lives in db/town_growth.py (phase B6); a
state's record may carry `since` (the day ordinal it took the state: how long a house has stood
empty, a plot lain fallen or burnt).
"""
import json

from db import town_layout

BLOB_KEY = "plot_states"


def _node(conn, settlement_id):
    """(blob dict, type, name) of a place; LookupError when there is no such node."""
    res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.blob, s.type, s.name",
                       {"id": settlement_id})
    if not res.has_next():
        raise LookupError(f"Location {settlement_id} not found")
    raw, typ, name = res.get_next()
    try:
        b = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        b = {}
    return (b if isinstance(b, dict) else {}), typ, name


def _blob(conn, settlement_id):
    return _node(conn, settlement_id)[0]


def _guard():
    """tick_engine's Kuzu guard (an RLock: free on a thread that already holds it), the one
    town_character.of takes for its blob write; a no-op where the engine is not importable."""
    try:
        import tick_engine
        return tick_engine.kuzu_guard()
    except Exception:
        import contextlib
        return contextlib.nullcontext()


def _layout_for(conn, settlement_id, blob, layout=None, typ=None, name=None):
    """The place's v2 layout: the one handed in, else the cached file, else REDRAWN (the plan is
    pure and deterministic from the place's id and setting, so a world copy with no layout file
    has the same slots; nothing is saved, no lock is taken - no Kuzu, no global `random`).
    None when the place is not v2."""
    if town_layout.is_v2_layout(layout):
        return layout
    from db.generate_on_demand import load_cached_layout
    lay = load_cached_layout(settlement_id)
    if town_layout.is_v2_layout(lay):
        return lay
    if not town_layout.is_v2(blob):
        return None
    if typ is None:
        _b, typ, name = _node(conn, settlement_id)
    return town_layout.plan_v2(settlement_id, town_layout.kind_for(typ, blob, name or ""), blob)


def _slot_structure(conn, settlement_id, slot, _cache=None):
    """The Structure standing on a slot: its link, else the place's Structure laid at the slot's
    centre (every raise writes the slot's x, z as the structure's local_x, local_y:
    generate_on_demand._build_slot_nodes / _materialize_structures, the forge alike), else ''."""
    sid = str((slot or {}).get("structure_id") or "")
    if sid:
        return sid
    if _cache is None or "rows" not in _cache:
        res = conn.execute(
            "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
            "RETURN b.id, b.local_x, b.local_y ORDER BY b.id", {"id": settlement_id})
        rows = []
        while res.has_next():
            rows.append(res.get_next())
        if _cache is not None:
            _cache["rows"] = rows
    else:
        rows = _cache["rows"]
    try:
        x, z = float(slot["x"]), float(slot["z"])
    except (KeyError, TypeError, ValueError):
        return ""
    for bid, lx, ly in rows:
        if lx is not None and ly is not None and abs(float(lx) - x) < 0.05 and abs(float(ly) - z) < 0.05:
            return str(bid)
    return ""


def states_of_blob(blob):
    """{slot index: {"state", "structure_id"}} from a blob (ints for keys)."""
    raw = (blob or {}).get(BLOB_KEY) if isinstance(blob, dict) else None
    out = {}
    for k, v in (raw or {}).items():
        try:
            i = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, str):
            v = {"state": v, "structure_id": ""}
        if isinstance(v, dict) and v.get("state") in town_layout.PLOT_STATES:
            rec = {"state": v["state"], "structure_id": str(v.get("structure_id") or "")}
            try:
                if v.get("since") is not None:
                    rec["since"] = int(v["since"])
            except (TypeError, ValueError):
                pass
            if v.get("work_key"):
                rec["work_key"] = str(v["work_key"])
            if v.get("build_stage") is not None:
                try:
                    rec["build_stage"] = max(0, min(3, int(v["build_stage"])))
                except (TypeError, ValueError):
                    pass
            out[i] = rec
    return out


# THE TOWN WALL (P10). The Settlement blob's `wall_level` (0 none, 1 ditch and palisade, 2 stone wall and
# gates) is the store of what a Town has raised; a Town drawn walled starts at its layout's kind and a City
# at 2 without the key. The layout's `walls` record (P4b: the dormant line, `built` False) is only the cache.
WALL_KEY = "wall_level"
WALL_KINDS = {1: "ditch", 2: "wall"}


def blob_wall_level(blob):
    """The blob's own wall_level (0-2), or None when it holds none (a town never ordered a wall)."""
    v = (blob or {}).get(WALL_KEY) if isinstance(blob, dict) else None
    try:
        return max(0, min(2, int(v))) if v is not None else None
    except (TypeError, ValueError):
        return None


def wall_level(blob, layout=None, city=False):
    """A place's wall level: the blob's, else what it was born with (a City 2; a Town whose layout draws
    its walls built: its kind, ditch 1 / wall 2; an unwalled Town 0). A City is 2 with no layout at all (an
    unvisited one: `city`, or its blob's kind); a Town's `layout` None reads as unwalled."""
    own = blob_wall_level(blob)
    if own is not None:
        return own
    w = layout.get("walls") if isinstance(layout, dict) else None
    if (city or (isinstance(blob, dict) and blob.get("kind") == "City")
            or (isinstance(layout, dict) and layout.get("kind") == "City")):
        return 2
    if w and w.get("built", True) is not False:
        return 1 if w.get("kind") == "ditch" else 2
    return 0


def _apply_wall(layout, blob):
    lvl = blob_wall_level(blob)
    w = layout.get("walls")
    if not lvl or not isinstance(w, dict):
        return
    w["built"] = True
    w["kind"] = WALL_KINDS[lvl]


def raise_wall(conn, settlement_id):
    """One Town's wall rises a level (the finished town_walls work): the blob's wall_level, then the
    cached layout file. Returns the new level. Level 1 -> 2 is the deepen; 2 stays 2. Under the same guard
    and with the same re-read as set_plot_states; never inside an open transaction (a big STRING SET)."""
    from db import generate_on_demand as god
    blob0, typ, name = _node(conn, settlement_id)
    if typ == "Village":
        raise ValueError(f"{settlement_id} is a Village: it has no wall to raise")
    lay0 = god.load_cached_layout(settlement_id)
    if not town_layout.is_v2_layout(lay0):
        lay0 = _layout_for(conn, settlement_id, blob0, None, typ, name) if town_layout.is_v2(blob0) else None
    with _guard():
        blob = _blob(conn, settlement_id)
        new = min(2, wall_level(blob, lay0) + 1)
        blob[WALL_KEY] = new
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                     {"id": settlement_id, "b": json.dumps(blob)})
        file_lay = god.load_cached_layout(settlement_id)
        if town_layout.is_v2_layout(file_lay):
            apply(file_lay, blob)
            god.save_layout(settlement_id, file_lay)
            # (PLAN_CT2 T4b) the castle view the town payload draws from this file is read afresh (it is keyed by the
            # file's stamp, and the payload is built per request): nothing to re-plan, and never in a transaction
            god._CASTLE_FEAT.pop(settlement_id, None)
    return new


def apply(layout, blob):
    """The blob's plot states onto a v2 layout dict (its buildings[] and plots[]), in place.
    A v1 layout, or a blob with none, is left alone. Returns the layout. The blob's `wall_level` (P10)
    turns a dormant wall line built, and nothing else of the layout moves."""
    if not town_layout.is_v2_layout(layout):
        return layout
    _apply_wall(layout, blob)
    states = states_of_blob(blob)
    if not states:
        return layout
    blds = layout.get("buildings") or []
    for i, rec in states.items():
        if 0 <= i < len(blds):
            b = blds[i]
            b["plot_state"] = rec["state"]
            if rec["state"] in ("built", "building", "abandoned") and b.get("work_name"):
                # a work slot (P4b) whose work is rising, halted, or finished
                for k in ("name", "label", "district", "shape"):
                    if b.get("work_" + k) is not None:
                        b[k] = b["work_" + k]
            if rec.get("work_key"):
                b["work_key"] = rec["work_key"]
            if rec["state"] in ("building", "abandoned") and rec.get("build_stage") is not None:
                b["build_stage"] = rec["build_stage"]
            else:
                b.pop("build_stage", None)
    for p in layout.get("plots") or []:
        bi = p.get("building")
        if bi is not None and bi in states:
            p["state"] = states[bi]["state"]
    return layout


def get_plot_states(conn, settlement_id):
    """{slot index: state} of every slot whose state the blob holds (the changed ones)."""
    return {i: r["state"] for i, r in states_of_blob(_blob(conn, settlement_id)).items()}


def plot_state(conn, settlement_id, index, layout=None):
    """One slot's state: the blob's when it holds one, else the layout's (built / spare)."""
    rec = states_of_blob(_blob(conn, settlement_id)).get(int(index))
    if rec:
        return rec["state"]
    if layout is None:
        from db.generate_on_demand import load_cached_layout
        layout = load_cached_layout(settlement_id) or {}
    blds = layout.get("buildings") or []
    return town_layout.slot_state(blds[index]) if 0 <= index < len(blds) else None


def set_plot_state(conn, settlement_id, index, state, layout=None, since=None,
                   work_key=None, build_stage=None):
    """Set one slot's state: the blob first (the store), then the cached layout file, when
    there is one (the cache). A v1 place, an unknown state or a slot out of range raises
    ValueError. Returns the state set. `since`: the day ordinal the slot took the state
    (town_growth), kept on the record. `layout`: the caller's layout dict of the place, when it
    holds one (it is then updated in place too, and it is what the index is checked against).
    Optional `work_key` / `build_stage` (0..3) travel with `"building"` and `"abandoned"` plots.

    THE INDEX IS ALWAYS CHECKED and the slot's structure always found, file or no file (fix
    round L3): with no layout on disk the plan is redrawn (pure; nothing saved) and the structure
    on the slot is its link or the one laid at its centre (_slot_structure).

    UNDER THE KUZU GUARD (fix round L8): the read-modify-write of the place's blob runs under
    tick_engine.kuzu_guard - the guard town_character.of takes for its own blob write - and the
    blob is RE-READ inside it, just before the SET, so a concurrent writer of the same blob (the
    town's character, another plot) is never overwritten with a stale copy.

    NEVER CALL THIS INSIDE AN OPEN TRANSACTION. Its SET is a big STRING update (the whole blob);
    rolled back with a transaction it wedges the row (Kuzu: a rollback of a >1.5 KB string update),
    and its layout-file write cannot be rolled back at all. A caller inside a transaction - e.g.
    code inside generate_on_demand._materialize_structures' BEGIN..COMMIT, which raise_town reaches
    under world_api._generation_lock - collects its (index, state) pairs and calls this after its
    COMMIT (or after raise_town returns)."""
    entry = {"state": state, "work_key": work_key, "build_stage": build_stage} if (work_key is not None or build_stage is not None) else state
    set_plot_states(conn, settlement_id, {index: entry}, since=since, layout=layout)
    return state


def set_plot_states(conn, settlement_id, changes, since=None, layout=None):
    """Set several slots at once, {slot index: state | dict}: ONE blob write and ONE layout save."""
    norm = {int(i): ((v.get("state"), v) if isinstance(v, dict) else (v, {})) for i, v in (changes or {}).items()}
    for st, _m in norm.values():
        if st not in town_layout.PLOT_STATES:
            raise ValueError(f"unknown plot state {st!r}")
    blob0, typ, name = _node(conn, settlement_id)
    if not town_layout.is_v2(blob0):
        raise ValueError(f"{settlement_id} is a v1 place: it has no plots")
    if not norm:
        return {}
    from db import castle_fit
    if castle_fit.pending_fort(conn, settlement_id, blob0):
        # (PLAN_FIT F0-3) its plan is provisional until its castle is fitted: no index recorded from it
        raise ValueError(f"{settlement_id}: seat town not fitted yet")
    from db import generate_on_demand as god
    # the plan is redrawn (no file) BEFORE the guard is taken: it is pure and can take a second
    drawn = None if (town_layout.is_v2_layout(layout) or god.load_cached_layout(settlement_id)) \
        else _layout_for(conn, settlement_id, blob0, None, typ, name)
    with _guard():
        file_lay = god.load_cached_layout(settlement_id)
        if not town_layout.is_v2_layout(file_lay):
            file_lay = None
        lay = layout if town_layout.is_v2_layout(layout) else file_lay
        if lay is None:
            lay = drawn or _layout_for(conn, settlement_id, blob0, None, typ, name)
        blds = (lay or {}).get("buildings") or []
        for index in norm:
            if not (0 <= index < len(blds)):
                raise ValueError(f"slot {index} out of range (0..{len(blds) - 1})")
        blob = _blob(conn, settlement_id)         # re-read inside the guard, just before the SET
        raw = dict(blob.get(BLOB_KEY) or {})
        for index, (state, meta) in norm.items():
            prev = raw.get(str(index))
            sid = _slot_structure(conn, settlement_id, blds[index])
            if not sid:
                # a link the blob already holds survives a layout that has lost it (a regenerated file)
                sid = str(prev.get("structure_id") or "") if isinstance(prev, dict) else ""
            rec = {"state": state, "structure_id": sid}
            if since is not None:
                rec["since"] = int(since)
            if state in ("building", "abandoned"):
                wk = meta.get("work_key") if meta.get("work_key") is not None else (prev.get("work_key") if isinstance(prev, dict) else None)
                bs = meta.get("build_stage") if meta.get("build_stage") is not None else (prev.get("build_stage") if isinstance(prev, dict) else None)
                if wk:
                    rec["work_key"] = str(wk)
                if bs is not None:
                    rec["build_stage"] = max(0, min(3, int(bs)))
            elif state == "built" and meta.get("work_key"):
                rec["work_key"] = str(meta["work_key"])
            raw[str(index)] = rec
        blob[BLOB_KEY] = raw
        # an UPDATE of the blob (never a CREATE: Kuzu law 10 is about inserts); auto-committed,
        # outside any transaction (a rolled-back big STRING update wedges the row)
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                     {"id": settlement_id, "b": json.dumps(blob)})
        if town_layout.is_v2_layout(layout):
            apply(layout, blob)
        if file_lay is not None:
            # the cache: only a file that exists is rewritten (a redrawn plan is not saved here -
            # the lazy path writes a layout with its heightmap, town_layout.draw)
            apply(file_lay, blob)
            god.save_layout(settlement_id, file_lay)
    return {i: st for i, (st, _m) in norm.items()}


def _structures_in(conn, settlement_id, wanted, blob=None, layout=None):
    """Structure ids of the place standing on a slot whose (changed) state is in `wanted`. One
    blob read; nothing more for a v1 place or a blob with no plot states. A state recorded with
    no structure id (set before the slot was raised) is resolved through the layout - the one
    handed in, the cached file, or the plan redrawn (_layout_for) - never silently dropped."""
    if blob is None:
        try:
            blob = _blob(conn, settlement_id)
        except LookupError:
            return set()
    states = states_of_blob(blob)
    out = set()
    need_layout = []
    for i, rec in states.items():
        if rec["state"] not in wanted:
            continue
        if rec["structure_id"]:
            out.add(rec["structure_id"])
        else:
            need_layout.append(i)
    if need_layout:
        lay = _layout_for(conn, settlement_id, blob, layout)
        blds = (lay or {}).get("buildings") or []
        cache = {}
        for i in need_layout:
            if 0 <= i < len(blds):
                sid = _slot_structure(conn, settlement_id, blds[i], cache)
                if sid:
                    out.add(sid)
            else:
                print(f"[town_plots] {settlement_id}: a plot state on slot {i}, which the layout "
                      f"({len(blds)} slots) does not have")
    return out


def unrefillable(conn, settlement_id, blob=None, layout=None):
    """Structure ids of the place standing on an empty, fallen or burnt slot (never refilled).
    Empty for a v1 place and for a place whose blob holds no plot states (one blob read).
    `layout`: the caller's layout dict when it has one (a raise that has not saved it yet)."""
    return _structures_in(conn, settlement_id, town_layout.NO_REFILL_STATES, blob, layout)


def closed_structures(conn, settlement_id, blob=None, layout=None):
    """Structure ids of the place standing on a spare, fallen or burnt slot: nothing there to
    enter, sleep in or meet in (an inn, a hall, a stables that burnt). Empty for a v1 place."""
    return _structures_in(conn, settlement_id, town_layout.NO_DOOR_STATES, blob, layout)
