"""Sightings across a reload: idle_engine._last_seen <-> GameState.last_seen.

Who last saw whom, and where, is belief held in memory (idle_engine
_note_sighting / _recall_sighting). The game clock is saved with the world, so
a quit and a load is not time passing — yet the belief was wiped, and a soul
who had just stood beside the lord hunted him by the rota alone (Nesta, live
play 10-07). The pre-save hook writes it; boot reads it back.

Only FRESH sightings are kept: anything older than LAST_SEEN_FRESH_MIN is no
longer a fix anyway (_believe_room ignores it), so it is not worth the bytes.
"""
import json


def snapshot(now_min):
    """The fresh part of the belief store as a JSON string ('' when empty).
    Never None: a NULL string column is Kuzu's corruption trap."""
    from db import idle_engine as ie
    out = {}
    for obs, store in list(ie._last_seen.items()):
        kept = {seen: [room, int(t)] for seen, (room, t) in list(store.items())
                if room and now_min - int(t) <= ie.LAST_SEEN_FRESH_MIN}
        if kept:
            out[obs] = kept
    return json.dumps(out, separators=(",", ":")) if out else ""


def restore(blob):
    """Fill the belief store from a saved blob. Malformed rows are skipped,
    never raised; returns how many sightings came back."""
    from db import idle_engine as ie
    ie._departure_prev.clear()   # a load is not time passing: no departures
    ie._town_prev.clear()        # ...nor in a town
    ie._pending_knocks.clear()   # a knock at a door is not carried across a load
    if not blob:
        return 0
    try:
        data = json.loads(blob)
    except Exception:
        return 0
    if not isinstance(data, dict):
        return 0
    n = 0
    for obs, store in data.items():
        if not isinstance(obs, str) or not isinstance(store, dict):
            continue
        for seen, row in store.items():
            if not isinstance(seen, str) or not isinstance(row, list) \
                    or len(row) != 2 or not isinstance(row[0], str) \
                    or not isinstance(row[1], int):
                continue
            ie._note_sighting(obs, seen, row[0], row[1])
            n += 1
    return n


def forget_player(conn=None, old_pid=None):
    """Invalidate the dead lord's sightings in memory and on GameState.last_seen."""
    from db import idle_engine as ie
    with ie._PUMP_LOCK:
        if old_pid:
            ie._last_seen.pop(old_pid, None)
            for store in ie._last_seen.values():
                store.pop(old_pid, None)
            ie._departure_prev.pop(old_pid, None)
            for _tp in ie._town_prev.values():
                _tp.get("rooms", {}).pop(old_pid, None)
        else:
            ie._last_seen.clear()
            ie._departure_prev.clear()
            ie._town_prev.clear()
    if conn is not None:
        try:
            conn.execute("MATCH (g:GameState) SET g.last_seen = ''")
        except Exception:
            pass


invalidate = forget_player
