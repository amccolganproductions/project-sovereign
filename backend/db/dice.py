"""
dice.py — hazard at a tavern table (Living Inn epic, phase H).

The lord throws dice against a patron or the house's own staff, in a venue
room (db/venue_menu.venue_here), for a stake of his own silver against theirs.
No LLM, no `random`: every die is a crc32 of a game id and the throw's place in
it, so the same table at the same minute always falls the same way (a game
therefore bills the clock — DICE_MINUTES — and a second game in one and the
same minute is refused, or two games would be the same game).

THE GAME. Three throws each of two dice (2d6); the higher sum of the three
wins the stake; a tie is thrown once more (one 2d6 each) and, still level, is a
PUSH — no coin moves. The coin goes through purse.transfer between the two
characters, so both purses are bounded by the stake: it must be at least a
penny and no more than the lord holds NOR than the other holds. An opponent
with an empty purse DECLINES — nothing replenishes a patron's purse (by
decision), so a man who has lost it all simply has nothing to stake.

WHO MAY BE ASKED. An adult (db/ages.ADULT_AGE; an unknown age is not asked)
standing in the lord's own room of the venue — a patron or the house's staff —
who is NOT of his own household (his page, his travelling party, his spouse,
his children): the lord does not win silver off his own people.

LOADED DICE go through the COVERT lane, never db/challenge: the very notice
roll of the pickpocket and the plant (crime_actions: the MARK's keyed `felt`
roll — justice_model.pickpocket_notice_p, the mark's traits, the skulk, the
dark — then sneak_state.theft_witness_check, every bystander's glance), and
the same catch (sneak_state.catch_sneaker, kind "cheating": the caught event,
the witness's memory, the justice_model `theft` case). UNNOTICED, every die of
the lord's own is a pip higher, capped at six (LOAD_BONUS). NOTICED, the game is
called off at once: the stake is FORFEIT to the other player, and the existing
"caught crimes confront at once" pass (main._resolve_pending_crime_catch, the
very one /api/crime/pickpocket runs) puts it to the lord on the spot.

THE RECORD. The outcome enters the room as a plain factual beat — the same
channel an act's third-person line rides (/api/act: the parley transcript
`session_history`, `witnessed_history` for the souls in the talk, and
eyeshot.tell_the_room for everyone else who can see) — so the next soul to
speak can speak to it. The table's reaction is the model's, later.
"""
import zlib

from db import purse
from db import venue_menu

THROWS = 3                  # throws a side, each of two dice
LOAD_BONUS = 1              # pips a loaded die adds (capped at six)
DICE_MINUTES = 5            # a game is a few minutes' play: the clock moves
STAKE_MIN = 1               # pence
CRIME = "theft"             # justice_model.CRIMES key a found-out cheat is

# (player, opponent) -> the absolute minute of their last game. Live-only: it
# exists so two games can never be the same game when the clock did not move.
_RECENT = {}


def money(pence):
    return venue_menu.money(pence)


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# the throws — pure, keyed, deterministic
# ---------------------------------------------------------------------------

def game_id(player_cid, opponent_cid, now_min):
    """The game's identity: both souls and the absolute minute it was thrown."""
    return f"{player_cid}|{opponent_cid}|{int(now_min)}"


def _die(game, side, n, i):
    key = f"dice|{game}|{side}|{n}|{i}"
    return zlib.crc32(key.encode("utf-8")) % 6 + 1


def throw(game, side, n, load=0):
    """Throw number `n` (1-based) of one side ("you" | "them"): two dice, each
    pushed up by `load` pips and capped at six."""
    return [min(6, _die(game, side, n, i) + int(load)) for i in (0, 1)]


def play(game, loaded=False):
    """The whole game, pure. `loaded` loads the lord's dice ("you").

    -> {throws_you, throws_them (a list of [d1, d2] pairs — a fourth pair when
    the first three were level), total_you, total_them, rethrow, winner
    ("you" | "them" | "push")}."""
    load = LOAD_BONUS if loaded else 0
    you = [throw(game, "you", n, load) for n in range(1, THROWS + 1)]
    them = [throw(game, "them", n) for n in range(1, THROWS + 1)]
    t_you = sum(sum(t) for t in you)
    t_them = sum(sum(t) for t in them)
    rethrow = t_you == t_them
    if rethrow:
        you.append(throw(game, "you", THROWS + 1, load))
        them.append(throw(game, "them", THROWS + 1))
        t_you = sum(sum(t) for t in you)
        t_them = sum(sum(t) for t in them)
    winner = "you" if t_you > t_them else "them" if t_them > t_you else "push"
    return {"throws_you": you, "throws_them": them, "total_you": t_you,
            "total_them": t_them, "rethrow": rethrow, "winner": winner}


# ---------------------------------------------------------------------------
# who may be asked
# ---------------------------------------------------------------------------

def own_household(conn, player_cid):
    """The lord's own people, whom he may not throw against: his page, the
    companions and guards of his journey (and the last trip's), his spouse and
    his children. Cids only."""
    out = set(venue_menu.party_of_player(conn))
    try:
        from db.household_generator import page_of
        page = page_of(conn, player_cid)
        if page:
            out.add(page)
    except Exception as exc:
        print(f"[dice] page lookup skipped: {exc}")
    try:
        out |= {r[0] for r in _rows(
            conn, "MATCH (a:Character {id: $p})-[:MARRIED_TO]-(b:Character) "
                  "RETURN b.id ORDER BY b.id", {"p": player_cid})}
        out |= {r[0] for r in _rows(
            conn, "MATCH (k:Character)-[:IS_CHILD_OF]->(p:Character {id: $p}) "
                  "RETURN k.id ORDER BY k.id", {"p": player_cid})}
    except Exception as exc:
        print(f"[dice] kin lookup skipped: {exc}")
    out.discard(player_cid)
    return {c for c in out if c}


def _shown(conn, player_cid, cid):
    """The name the lord knows `cid` by (names are knowledge)."""
    try:
        from db import door_locks
        return door_locks._shown_name(conn, player_cid, cid)
    except Exception:
        return "them"


def _refused(reason, **extra):
    out = {"ok": False, "reason": reason, "throws_you": [], "throws_them": [],
           "winner": None, "moved": 0, "net": 0, "caught": None,
           "noticed": False, "declined": False, "loaded": False}
    out.update(extra)
    return out


def table_check(conn, player_cid, opponent_cid, stake, locations):
    """Can this game be played? -> (ctx, None) or (None, refusal). `ctx` =
    {room_id, sid, prof, opp: {cid, name, gold, traits}, mine, theirs}."""
    try:
        stake = int(stake)
    except (TypeError, ValueError):
        return None, _refused("A stake is a whole number of pence.")
    if stake < STAKE_MIN:
        return None, _refused("A stake is at least a penny.")
    locs = locations or {}

    def room_of(cid):
        """The live map first; the LOCATED_IN edge when the tick engine has
        none (the edge is the player's anchor, a room or the building)."""
        if locs:
            return locs.get(cid)
        rows = _rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                           "(l:LocationNode) RETURN l.id ORDER BY l.id",
                     {"c": cid})
        return rows[0][0] if rows else None

    room = room_of(player_cid)
    sid, prof = venue_menu.venue_here(conn, room)
    if not sid:
        return None, _refused("There is no table here to throw at.")
    if not opponent_cid or opponent_cid == player_cid:
        return None, _refused("There is no one to throw against.")
    rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.roles, "
                       "coalesce(c.is_dead, false)", {"id": opponent_cid})
    if not rows or rows[0][2] or "Player" in (rows[0][1] or []):
        return None, _refused("There is no one to throw against.")
    if room_of(opponent_cid) != room:
        return None, _refused("They are not at the table with you.")
    name = _shown(conn, player_cid, opponent_cid)
    try:
        from db import ages
        from db import contact_engine
        age = contact_engine.ages_of(conn, [opponent_cid]).get(opponent_cid)
    except Exception as exc:
        print(f"[dice] age check failed closed: {exc}")
        age = None
    if age is None or age < ages.ADULT_AGE:
        return None, _refused(f"{name} is not one to throw dice with.")
    if opponent_cid in own_household(conn, player_cid):
        return None, _refused("You do not throw dice against your own people.")
    mine = purse.balance(conn, (purse.CHAR, player_cid))
    theirs = purse.balance(conn, (purse.CHAR, opponent_cid))
    cap = min(mine, theirs)
    if theirs <= 0:
        return None, _refused(f"{name} has nothing left to stake.",
                              declined=True, max_stake=0)
    if stake > theirs:
        return None, _refused(f"{name} cannot cover a stake of {money(stake)}.",
                              declined=True, max_stake=cap)
    if stake > mine:
        return None, _refused(f"Your purse cannot cover a stake of {money(stake)}.",
                              max_stake=cap)
    return {"room_id": room, "sid": sid, "prof": prof, "name": name,
            "mine": mine, "theirs": theirs,
            "opp": {"cid": opponent_cid, "name": name}}, None


# ---------------------------------------------------------------------------
# the covert lane: a loaded die found out
# ---------------------------------------------------------------------------

def _loaded_notice(conn, player_cid, opponent_cid, room_id, locations, now_min,
                   events):
    """Was the loading noticed? The pickpocket's own roll, exactly: the MARK's
    keyed `felt` (crime_actions' h01 over a 15-minute bucket against
    justice_model.pickpocket_notice_p), and failing that every bystander's glance
    (sneak_state.theft_witness_check). Distinct seed keys from the pickpocket's
    ("dice-felt|"), so the two crimes never share a die. A catch is minted for
    the lord as a theft ("cheating": the caught event, the witness's memory, the
    `theft` case) and queues the confrontation. -> the caught event id or None."""
    from db import crime_actions as _ca
    from db import justice_model as _jm
    from db import sneak_state as _sn
    mark = _ca._char(conn, opponent_cid)
    if not mark:
        return None
    fort_id = _ca._fort_of_room(conn, room_id)
    import world_clock
    at_night = world_clock.is_dark_at(int(now_min))
    sneaking = False
    try:
        sneaking = _sn.is_sneaking(conn, player_cid)
    except Exception:
        pass
    felt = _ca.h01(f"dice-felt|{player_cid}|{opponent_cid}|"
                   f"{_ca._bucket(now_min)}") < _jm.pickpocket_notice_p(
                       mark["traits"], sneaking, at_night)
    caught_ev = None
    item_id = f"purse_{opponent_cid}"
    if felt:
        observer = {"cid": opponent_cid, "name": mark["name"]}
        if _ca._mark_is_shape(player_cid, opponent_cid):
            observer["shown_name"] = "Someone"
        try:
            caught_ev, _rec = _sn.catch_sneaker(
                conn, fort_id, player_cid, "someone", observer, room_id,
                now_min, events, kind="cheating", item_id=item_id,
                locations=locations)
        except Exception as exc:
            print(f"[dice] mark-notice mint skipped: {exc}")
    if not caught_ev:
        try:
            caught_ev = _sn.theft_witness_check(
                conn, fort_id, locations, player_cid, room_id, item_id,
                now_min, events, kind="cheating")
        except Exception as exc:
            print(f"[dice] bystander glance skipped: {exc}")
    return caught_ev


def _observer_of_catch(player_cid):
    """Who noticed, read off the queued catch (None when none is queued for
    this hand). Read-only: the confrontation pass pops it."""
    try:
        from db import sneak_state as _sn
        rec = _sn.peek_pending_challenge()
        if rec and rec.get("sneaker") == player_cid:
            return rec.get("observer")
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# the game
# ---------------------------------------------------------------------------

def hazard(conn, player_cid, opponent_cid, stake, loaded=False, *,
           locations=None, now_min=None):
    """Play one game at the table the lord stands at. Moves the coin; does NOT
    bill the clock, record the line or confront (finish() does, so a probe can
    drive the game alone).

    -> {ok, reason, throws_you, throws_them, total_you, total_them, rethrow,
        winner ("you" | "them" | "push" | None when refused), stake,
        moved (pence that changed hands, unsigned), net (signed from the lord's
        side), loaded (the dice were loaded), noticed (found out), caught (None
        here — finish() fills it with the confrontation), declined (the other
        refused to stake), max_stake, opponent {cid, name}, room_id, narration,
        history_line}.
    A refusal has ok False, a `reason`, and moved nothing."""
    ctx, bad = table_check(conn, player_cid, opponent_cid, stake, locations)
    if bad:
        return bad
    if now_min is None:
        from db import drama_engine
        now_min = drama_engine.now_abs(conn)
    now_min = int(now_min)
    stake = int(stake)
    pair = (player_cid, opponent_cid)
    if _RECENT.get(pair) == now_min:
        return _refused("The dice are still rattling; give the table a moment.")
    _RECENT[pair] = now_min

    rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                 {"id": player_cid})
    who = (rows[0][0] if rows else None) or "Someone"
    opp_name = (_rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                      {"id": opponent_cid}) or [[None]])[0][0] or "someone"
    name = ctx["name"]
    out = {"ok": True, "reason": None, "stake": stake, "caught": None,
           "declined": False, "loaded": bool(loaded), "noticed": False,
           "opponent": ctx["opp"], "room_id": ctx["room_id"],
           "caught_event_id": None}

    caught_ev = None
    if loaded:
        scratch = []        # the catch's feed line is cheating-flavoured; unused
        caught_ev = _loaded_notice(conn, player_cid, opponent_cid,
                                   ctx["room_id"], locations, now_min, scratch)
    if caught_ev:
        # The dice are found out: the game is called off, the stake forfeit to
        # the other player. The confrontation is finish()'s.
        moved = purse.transfer(conn, (purse.CHAR, player_cid),
                               (purse.CHAR, opponent_cid), stake,
                               "a forfeit at dice")
        seen_by = _observer_of_catch(player_cid) or opponent_cid
        by_name = name if seen_by == opponent_cid else _shown(
            conn, player_cid, seen_by)
        by_true = opp_name if seen_by == opponent_cid else (
            (_rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                   {"id": seen_by}) or [[None]])[0][0] or "someone")
        out.update({
            "throws_you": [], "throws_them": [], "winner": "them",
            "noticed": True, "moved": int(moved), "net": -int(moved),
            "caught_event_id": caught_ev, "forfeit": True,
            "reason": "The loaded dice were found out; the stake is forfeit.",
            "narration": (f"{by_name} catches you with loaded dice. "
                          f"Your stake of {money(stake)} is forfeit."),
            "history_line": f"*{by_true} catches {who} with loaded dice at "
                            "the table.*"})
        return out

    g = play(game_id(player_cid, opponent_cid, now_min), loaded)
    out.update(g)
    moved = 0
    if g["winner"] == "you":
        moved = purse.transfer(conn, (purse.CHAR, opponent_cid),
                               (purse.CHAR, player_cid), stake,
                               "won at dice")
    elif g["winner"] == "them":
        moved = purse.transfer(conn, (purse.CHAR, player_cid),
                               (purse.CHAR, opponent_cid), stake,
                               "lost at dice")
    moved = int(moved)
    out["moved"] = moved
    out["net"] = moved if g["winner"] == "you" else -moved if g["winner"] == "them" else 0
    if g["winner"] == "you":
        out["narration"] = f"You won {money(moved)} from {name} at dice."
        out["history_line"] = f"*{who} wins {money(moved)} from {opp_name} at dice.*"
    elif g["winner"] == "them":
        out["narration"] = f"You lost {money(moved)} to {name} at dice."
        out["history_line"] = f"*{who} loses {money(moved)} to {opp_name} at dice.*"
    else:
        out["narration"] = (f"You and {name} throw level at dice; "
                            "no coin changes hands.")
        out["history_line"] = (f"*{who} and {opp_name} throw level at dice; "
                               "no coin changes hands.*")
    return out


# ---------------------------------------------------------------------------
# the record, the clock, the confrontation
# ---------------------------------------------------------------------------

def record(conn, M, player_cid, room_id, line, now_min, locations=None):
    """Put the factual beat where the next soul to speak can read it: the
    parley transcript and the witness book of everyone in the talk (exactly
    /api/act's own two writes), and eyeshot.tell_the_room for the rest of those
    who can see. Returns True when written (False headless, no live main)."""
    if M is None or not line:
        return False
    try:
        rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                     {"id": player_cid})
        pname = (rows[0][0] if rows else None) or "Someone"
        M.session_history.append((pname, line))
        for cid in list(M.active_parley_members):
            if cid != player_cid:
                M.witnessed_history.setdefault(cid, []).append((pname, line))
        from db import eyeshot
        eyeshot.tell_the_room(conn, M, room_id, player_cid, pname, line,
                              locations or {}, int(now_min))
        return True
    except Exception as exc:
        print(f"[dice] record skipped: {exc}")
        return False


def finish(conn, M, player_cid, res, *, locations=None):
    """After a played game (res from hazard, ok True): record the beat, bill
    DICE_MINUTES to the clock, and — when the dice were found out — run the
    confrontation pass NOW, as /api/crime/pickpocket does. Fills `caught` (the
    EntryEvent or None), `recorded`, `minutes` and the clock fields in place and
    returns `res`. `M` is the live main module (None headless: nothing is
    recorded or confronted, a queued catch is left for /api/room)."""
    if not res.get("ok"):
        return res
    from db import drama_engine
    now = drama_engine.now_abs(conn)
    res["recorded"] = record(conn, M, player_cid, res.get("room_id"),
                             res.get("history_line"), now, locations)
    in_parley = False
    try:
        rows = _rows(conn, "MATCH (g:GameState) RETURN g.current_mode")
        in_parley = bool(rows) and rows[0][0] == "parley"
    except Exception:
        pass
    import act_engine
    fin = act_engine._finish(conn, M, "dice", res.get("narration"),
                             res.get("history_line"), DICE_MINUTES, in_parley)
    res["minutes"] = DICE_MINUTES
    res["current_date"] = fin.get("date")
    res["current_time"] = fin.get("time")
    res["events"] = fin.get("events") or []
    if res.get("noticed") and M is not None:
        try:
            res["caught"] = M._resolve_pending_crime_catch(
                conn, player_cid, res.get("room_id"), join_open_talk=True)
        except Exception as exc:
            print(f"[dice] confrontation skipped: {exc}")
    return res
