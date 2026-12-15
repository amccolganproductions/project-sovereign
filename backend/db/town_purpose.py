"""town_purpose.py - A TOWN DUTY FILLS THE LORD'S PURPOSE (inn-arrival W9b).

Purpose is the work of a station, and the council motion already fills it (main.py: 'a motion put
to the table', purpose=15). The same is true of the lord's duties in his towns: sitting with the
reeve on the month's render day, giving a doom from the chair of a town court, passing a public
judgement (the stocks, the lash), ruling at a village hallmote. Each calls `fill_for_lord` once.

THE LORD ACTING ONLY. `cid` must be the player's own character, and not under regency: a stand-in
holding the keep, an NPC presider, a reeve's rule when the lord was away fill nothing.

THE LATCH. Once per (game day, settlement, kind), persisted in `GameState.justice_state["town_purpose"]`
= {"day": d_ord, "done": ["<settlement>|<kind>", ...]} (the same blob render_day / justice_engine
keep their state in; the list is dropped when the day turns). A save and a reload cannot refill it,
and a day's sixth ruling at the same hallmote is the same day's work. A module memo answers the
repeat asks of a render-day tick (one per pulse) without a state read.
"""

PURPOSE_FILL = 15           # the council motion's own figure
STATE_KEY = "town_purpose"
KINDS = ("render", "court", "justice", "hallmote")

_MEMO = {"day": None, "keys": set()}


def reset_memo():
    _MEMO["day"] = None
    _MEMO["keys"] = set()


def _lord_acting(conn, cid):
    """True when `cid` is the player and holds his own seat (no regent)."""
    if not cid:
        return False
    try:
        import player_needs
        if player_needs.player_cid(conn) != cid:
            return False
    except Exception as exc:
        print(f"[town-purpose] player read skipped: {exc}")
        return False
    try:
        from db import regency
        if regency.under_regency(conn, cid):
            return False
    except Exception:
        pass
    return True


def fill_for_lord(conn, kind, settlement_id, cid, now_min, why=""):
    """Fill the lord's purpose once per (day, settlement, kind). -> True when it filled now.
    Never raises."""
    try:
        if kind not in KINDS or not settlement_id:
            return False
        d_ord = int(now_min) // 1440
        key = f"{settlement_id}|{kind}"
        if _MEMO["day"] == d_ord and key in _MEMO["keys"]:
            return False
        if not _lord_acting(conn, cid):
            return False
        from db import justice_engine as je
        state = je._load_state(conn)
        rec = state.get(STATE_KEY)
        if not isinstance(rec, dict) or int(rec.get("day", -1)) != d_ord:
            rec = {"day": d_ord, "done": []}
        done = list(rec.get("done") or [])
        if _MEMO["day"] != d_ord:
            _MEMO["day"] = d_ord
            _MEMO["keys"] = set()
        _MEMO["keys"].update(done)
        if key in done:
            return False
        done.append(key)
        rec["done"] = done
        state[STATE_KEY] = rec
        je._save_state(conn, state)
        _MEMO["keys"].add(key)
        from db import needs
        needs.fill(conn, cid, int(now_min), why=why or f"a town duty ({kind})", purpose=PURPOSE_FILL)
        return True
    except Exception as exc:
        print(f"[town-purpose] {kind} fill skipped: {exc}")
        return False
